"""Read-only screening domain construction; no queue synchronization or writes."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import logging
import sqlite3

from fastapi import HTTPException
from coscreen import review_workflow as store
from coscreen import runtime_switches
from coscreen import task_collaboration
from custom_backend.fulltext_read_facts import project_fulltext_facts
from custom_backend.fulltext_retrieval import (
    NOT_RETRIEVED,
    NOT_RETRIEVED_REASON,
    RetrievalUnavailable,
    not_retrieved_keys,
    retrieval_edit_allowed,
)
from custom_backend.screening_pagination import paginate_projection

logger = logging.getLogger(__name__)


def _tags_section_unreadable(exc: Exception) -> None:
    """标签这一段读不出来：记进日志，列表照常回答（行上没有标签、分面里没有
    标签计数那一块，和没建过标签组时一样）。别的地方出错照旧报。"""
    logger.warning("article tag section unreadable; serving the list without tags: %r",
                   exc)


def screening_write_blocks(ctx, scope, stage, keys, state):
    """Batch the remaining team write gates for an already scoped domain."""
    from coscreen.team_history_guard import adjudicated_history_keys_on
    from custom_backend.team_screening_runtime import team_stage_view
    if ctx.info.degraded:
        return {key: 'task_read_only' for key in keys}
    if state['stages'][stage]['mode'] == 'paused':
        return {key: 'stage_paused' for key in keys}
    if not keys:
        return {}
    view = team_stage_view(scope, 'stage1' if stage == 'screen' else 'stage2',
                           item_keys=tuple(keys))
    history = adjudicated_history_keys_on(scope.collab_connection(),
                                         task_id=scope.task_id, stage=stage)
    unacquired = (not_retrieved_keys(ctx.owner_db, keys) if stage == 'fulltext'
                  else set())
    reasons = {}
    for key in keys:
        issue = view.issues.get(key)
        if issue is not None:
            reasons[key] = issue.reason
        elif key in unacquired:
            # Same order as the save gate: no full text to judge comes before
            # the stage-completed lock.
            reasons[key] = NOT_RETRIEVED_REASON
        elif key in view.completion or key in history:
            reasons[key] = 'stage_completed_read_only'
        else:
            reasons[key] = None
    return reasons


@contextmanager
def authorized_queue_projection(runtime, task_id, user, stage, source_id=None, *,
                                include_not_retrieved=False, keep_not_retrieved=False):
    """Yield the existing queue domain under the task's read guard.

    Team results stay inside protected_keyed_read_scope; callers must finish
    reads before exiting. Reports recorded as not retrieved are not part of the
    full-text work, so they leave the domain. ``keep_not_retrieved`` keeps them
    in the full-text domain (the list of all reports shows them with their own
    status); ``include_not_retrieved`` additionally adds the not-retrieved
    reports of the screening scope to it (the retrieval worklist). Neither
    grants them screening write access. No catalog sync, queue-order hook, or
    random journal writer runs.
    """
    if stage not in ('screen', 'fulltext'):
        raise ValueError('Unsupported screening stage')
    info = runtime.task_lookup(task_id)
    with runtime.lock(info.task_id):
        ctx = runtime.readonly_context(info.task_id, user)
        def load_scope():
            rows, _ = runtime.eligible(ctx, 'screen')
            # 来源清单和来源关联只跟文献目录有关：记住的能用就用记住的
            # （custom_backend.article_catalog，用之前核对过版本）。
            domain = runtime.catalog_domain(ctx)
            sources = domain.sources if domain is not None else store.sources(ctx.owner_db)
            allowed = set(runtime.allowed_sources(ctx, stage))
            if source_id is not None:
                if source_id not in {source['id'] for source in sources}:
                    raise HTTPException(400, 'Unknown source ID.')
                allowed &= {source_id}
            links = (domain.links if domain is not None
                     else store.source_links(ctx.owner_db))
            return [row for row in rows if set(links.get(row['zotero_key']) or
                                              {store.UNASSIGNED}) & allowed]

        rows = load_scope()
        def not_retrieved(scoped_keys):
            if stage != 'fulltext':
                return set()
            try:
                return not_retrieved_keys(ctx.owner_db, scoped_keys)
            except RetrievalUnavailable as exc:
                raise runtime._screener_library_503() from exc

        if ctx.task_kind != 'team':
            if stage == 'fulltext':
                screen = runtime.saved_rows(ctx.actor_db, 'screen')
                unacquired = not_retrieved([row['zotero_key'] for row in rows])
                rows = [row for row in rows
                        if (row['zotero_key'] in unacquired and include_not_retrieved)
                        or screen.get(row['zotero_key'], {}).get('decision') == 'include']
                if not keep_not_retrieved:
                    rows = [row for row in rows if row['zotero_key'] not in unacquired]
            yield ctx, rows, None
            return
        if not rows:
            yield ctx, [], None
            return
        from coscreen.team_flow_types import TeamOperation
        from custom_backend.team_keyed_reads import protected_keyed_read_scope
        from custom_backend.team_screening_runtime import team_chain_view

        keys = tuple(row['zotero_key'] for row in rows)
        with protected_keyed_read_scope(runtime, info, dict(user),
                operation=TeamOperation(name='work_items_read', stage=stage),
                item_keys=keys) as scope:
            ctx.team_read_scope = scope
            try:
                # Recheck source and lifecycle scope after acquiring the team
                # barrier. Never widen a precomputed keyed plan silently.
                rows = load_scope()
                if not {row['zotero_key'] for row in rows}.issubset(keys):
                    raise HTTPException(409, 'Screening scope changed; retry.')
                canonical = set(scope.canonical_keys())
                rows = [row for row in rows if row['zotero_key'] in canonical]
                if stage == 'fulltext':
                    view = team_chain_view(scope, 'stage2', item_keys=keys)
                    if view.issues:
                        raise HTTPException(503, 'Team screening eligibility is unavailable; retry.')
                    unacquired = not_retrieved([row['zotero_key'] for row in rows])
                    rows = [row for row in rows if
                            (row['zotero_key'] in unacquired and include_not_retrieved) or
                            (view.chain.get(row['zotero_key']) is not None and
                             view.chain[row['zotero_key']].cleared is True)]
                    if not keep_not_retrieved:
                        rows = [row for row in rows if row['zotero_key'] not in unacquired]
                yield ctx, rows, scope
            finally:
                ctx.team_read_scope = None


def filter_work_queue(runtime, task_id, user, stage, *, source_id=None,
                      order='import', positive=None, negative=None, filters=None,
                      page_size=60, cursor=None, anchor_key=None, facet_query=None, worklist=False, text='',
                      ranked_keys=(), projection_hook=None, tags=None):
    """Read a page of the personal queue, without initializing or ranking it.

    Import order is deterministic. Random order reuses persisted positions;
    newly eligible keys are appended in import order without writing positions.
    The initial-screen ML rank remains the existing client-side overlay.

    ``tags`` 是请求里的标签条件（形状见 custom_backend.article_tags_api.parse_tag_conditions）：
    同一个组里点名的标签是「或」，组与组之间是「且」，和别的筛选条件并列再取「且」。
    不带或带了空条件时和没有这个字段完全一样；「全文工作清单」不按标签筛，
    带了非空条件直接回结构化的 400。
    """
    from custom_backend import article_tags_api
    tag_conditions = article_tags_api.parse_tag_conditions(tags)
    if tag_conditions and worklist:
        raise article_tags_api.tag_filter_error("body")
    if order not in ('import', 'random'):
        raise ValueError('Unsupported queue order')
    try:
        if worklist and stage != 'fulltext':
            raise ValueError('Fulltext worklist requires fulltext stage')
        if (runtime_switches.LIST_PROJECTION_REMEMBERED and projection_hook is None):
            # 开关开着、调用方不要全部的行：按版本记住的做法（custom_backend.list_projection）。
            # 带 projection_hook 的调用方要原来的行和原来的游标签，照旧走下面的做法。
            from custom_backend import list_projection
            return list_projection.filter_work_queue(
                runtime, task_id, user, stage, source_id=source_id, order=order, positive=positive,
                negative=negative, filters=filters, page_size=page_size, cursor=cursor,
                anchor_key=anchor_key, facet_query=facet_query, worklist=worklist, text=text,
                ranked_keys=ranked_keys, tags=tag_conditions)
        # The list of all reports keeps the not-retrieved full-text reports and
        # shows them with their own status; the decidable queue never has them.
        with authorized_queue_projection(runtime, task_id, user, stage, source_id,
                                         include_not_retrieved=worklist,
                                         keep_not_retrieved=stage == 'fulltext') as (ctx, domain, scope):
            keys = [row['zotero_key'] for row in domain]
            if not ctx.owner_db.is_file():
                if projection_hook is not None:
                    raise ValueError('No reports in the screening scope.')
                if tag_conditions:
                    # 连文献库都没有：更谈不上标签组，和没建组的请求同一个回法。
                    article_tags_api.validate_tag_conditions(tag_conditions, [])
                empty = paginate_projection([], scope_identity=[ctx.info.task_id, user['user_id'], stage, source_id, order, worklist],
                    policy_version=0, positive=positive, negative=negative, filters=filters,
                    page_size=page_size, cursor=cursor, anchor_key=anchor_key, facet_query=facet_query, text=text)
                if worklist:
                    empty.update(scope='fulltext_worklist', fulltext_summary={
                        'total': 0, 'retrieval': {}, 'attachment': {}, 'needs_attention': 0})
                return empty
            with closing(store.connect(ctx.owner_db, read_only=True)) as owner:
                metadata = {}
                for start in range(0, len(keys), 400):
                    batch = keys[start:start + 400]
                    marks = ','.join('?' for _ in batch)  # Only question marks; keys are bound.
                    for row in owner.execute('SELECT zotero_key,title,abstract,authors,journal,year,doi,item_type '
                                             f'FROM articles WHERE zotero_key IN ({marks})', batch):
                        metadata[row['zotero_key']] = dict(row)
                if len(metadata) != len(keys):
                    raise HTTPException(503, 'Screening metadata is unavailable; retry.')
                actor = store.connect(ctx.actor_db, read_only=True) if ctx.actor_db.is_file() else None
                try:
                    facts = (project_fulltext_facts(owner, actor, keys, ctx.info.dir)
                             if stage == 'fulltext' else {})
                    saved = runtime.saved_rows(ctx.actor_db, stage)
                    own = runtime._own_vote_rows(ctx, scope, stage, keys) if scope is not None else saved
                    skips = runtime.skip_order(ctx, ctx.info.task_id, user, stage)
                    if order == 'random' and actor is not None and store.has_table(actor, 'workflow_random_order'):
                        journal_scope = json.dumps({'stage': stage, 'source_id': source_id}, sort_keys=True)
                        positions = {row[0]: row[1] for row in actor.execute(
                            'SELECT zotero_key,position FROM workflow_random_order WHERE actor_id=? AND task_id=? AND scope=?',
                            (str(user['user_id']), ctx.info.task_id, journal_scope))}
                        original = {key: i for i, key in enumerate(keys)}
                        keys.sort(key=lambda key: (0, positions[key], original[key]) if key in positions else (1, original[key], 0))
                    if skips:
                        keys.sort(key=lambda key: (1, skips[key]) if key in skips else (0, 0))
                    state = store.settings(ctx.owner_db)
                    try:
                        unacquired = (not_retrieved_keys(ctx.owner_db, keys)
                                      if stage == 'fulltext' else set())
                    except RetrievalUnavailable as exc:
                        raise runtime._screener_library_503() from exc
                    queue_keys = set(keys) - unacquired
                    if unacquired:
                        # In the list of all reports the not-retrieved ones follow the
                        # work and the skipped reports.
                        keys.sort(key=lambda key: key in unacquired)
                    if worklist:
                        if scope is not None:
                            from custom_backend.team_screening_runtime import team_chain_view
                            chain = team_chain_view(scope, 'stage2', item_keys=tuple(keys))
                            if chain.issues:
                                raise HTTPException(503, 'Team screening eligibility is unavailable; retry.')
                            queue_keys = {key for key in keys if key not in unacquired
                                          and chain.chain.get(key) is not None
                                          and chain.chain[key].cleared is True}
                        else:
                            initial = runtime.saved_rows(ctx.actor_db, 'screen')
                            queue_keys = {key for key in keys if key not in unacquired
                                          and initial.get(key, {}).get('decision') == 'include'}
                    team_blocks = screening_write_blocks(ctx, scope, stage, list(queue_keys), state) if scope is not None else {}
                    # Whether retrieval records may be edited now (permission only).
                    can_edit_retrieval = (retrieval_edit_allowed(ctx, state)
                                          if stage == 'fulltext' else False)
                    # 来源清单和来源关联只跟文献目录有关：记住的能用就用记住的
                    # （custom_backend.article_catalog，用之前核对过版本）。
                    domain = runtime.catalog_domain(ctx)
                    links = (domain.links if domain is not None
                             else store.source_links(ctx.owner_db))
                    allowed = set(runtime.allowed_sources(ctx, stage))
                    if source_id is not None:
                        allowed &= {source_id}
                    names = {s['id']: s['name'] for s in (
                        domain.sources if domain is not None else store.sources(ctx.owner_db))}
                    permit = task_collaboration.screening_allowed(ctx.collaboration_db, int(user['user_id']),
                        task_id=ctx.info.task_id, team=ctx.task_kind == 'team')
                    rows = []
                    for position, key in enumerate(keys):
                        record = metadata[key]
                        raw_authors = record.get('authors') or ''
                        record['authors'] = [name.strip() for name in raw_authors.split(';') if name.strip()]
                        record['abstract_state'] = 'present' if (record.get('abstract') or '').strip() else 'missing'
                        decision = (own.get(key) or {}).get('decision')
                        if key in unacquired:
                            status = [NOT_RETRIEVED]
                        else:
                            status = [decision, 'processed'] if decision in ('include', 'exclude') else ['pending']
                            if key in skips and decision not in ('include', 'exclude'):
                                status.append('skipped')
                        if key in unacquired:
                            reason = NOT_RETRIEVED_REASON
                        elif key not in queue_keys:
                            reason = 'article_not_eligible'
                        elif scope is not None:
                            reason = team_blocks[key]
                        elif ctx.info.degraded:
                            reason = 'task_read_only'
                        elif state['stages'][stage]['mode'] == 'paused':
                            reason = 'stage_paused'
                        else:
                            # Canonical, active, upstream and source gates have
                            # already been applied to this solo domain in bulk.
                            reason = None
                        item = {**record, 'key': key, 'status': status, 'position': position,
                                'source': [names.get(sid, sid) for sid in sorted(set(links.get(key) or {store.UNASSIGNED}) & allowed)],
                                'writable': bool(permit and reason is None),
                                'reason': reason if reason else (None if permit else 'screening_not_enabled'),
                                'completed': (False if key in unacquired else
                                              reason == 'stage_completed_read_only' if scope is not None
                                              else decision in ('include', 'exclude'))}
                        if decision == 'exclude' and saved.get(key, {}).get('decision') == decision:
                            item['exclusion_reason'] = saved[key].get('exclusion_reason') or ''
                        if key in unacquired and decision in ('include', 'exclude'):
                            # A decision left before the report was marked stays in the
                            # history; the list shows it and says that it is not counted.
                            item.update(decision=decision, decision_counted=False)
                        if stage == 'fulltext':
                            item.update(facts.get(key, {'retrieval_state': None, 'attachment_state': 'unavailable'}))
                            if worklist or key in unacquired:
                                item.update(can_screen=item['writable'], can_edit_retrieval=bool(can_edit_retrieval),
                                            can_open_pdf=(item['attachment_state'] == 'available' and 1 <= len(key) <= 300
                                                          and not any(c in key for c in ('/', '\\', '\x00'))))
                        rows.append(item)
                    if projection_hook is not None:
                        return projection_hook(ctx, scope, rows, state)
                    # 这一条是分页的文献列表：标签这一段在分页之前一次读出（定义在
                    # 属主的库、标记在本人的库），分面里的标签计数、行上的标签和
                    # 按标签筛共用这一份。没建过标签组、开关关着、或全文工作清单：
                    # 什么都不加。标签这一段读不出来（表坏了、库读不了）不拖累
                    # 列表：当没建过组，错误记进日志；别的地方出错照旧报。
                    from custom_backend import article_tags_api
                    tag_view = None
                    definitions, facet_groups = [], []
                    if not worklist:
                        try:
                            defs_stamp, definitions, facet_groups = (
                                article_tags_api.definitions_snapshot(ctx.owner_db))
                        except (sqlite3.Error, OSError) as exc:
                            _tags_section_unreadable(exc)
                            defs_stamp, definitions, facet_groups = None, [], []
                        if defs_stamp is not None:
                            try:
                                _marks_stamp, marks_by_key = article_tags_api.marks_snapshot(
                                    conn=actor, db_path=None if actor is not None else ctx.actor_db)
                            except (sqlite3.Error, OSError) as exc:
                                _tags_section_unreadable(exc)
                                marks_by_key = None
                            if marks_by_key is not None:
                                tag_view = (definitions, facet_groups, marks_by_key)
                    if tag_conditions:
                        # 带了标签条件：对着定义核对编号。开关关着、没建组、不认识的
                        # 或停用的组或标签、或标签这一段读不出来 → 结构化的 400，
                        # 和别的非法筛选条件同一个回法（状态码、错误码、词典键）。
                        validated = article_tags_api.validate_tag_conditions(
                            tag_conditions, definitions)
                        if tag_view is None:
                            raise article_tags_api.tag_filter_error("body")
                    else:
                        validated = None
                    # 搜索的「或」里靠标签名的一边：定义和本人标记上面已经一次读出
                    # （分面计数、行贴标签共用），这里只算名字命中的编号和文献键，
                    # 不再读库。没建过组、开关关着、全文工作清单、标签段读不出来、
                    # 或没输文字：不算，行为和改动前逐字相同。
                    text_tag_keys = (article_tags_api.keys_matching_tag_name(
                        text, tag_view[0], tag_view[2]) if text and tag_view is not None else None)
                    result = paginate_projection(rows, scope_identity=[ctx.info.task_id, user['user_id'], stage, source_id, order, worklist],
                        policy_version=state['version'], positive=positive, negative=negative, filters=filters,
                        page_size=page_size, cursor=cursor, anchor_key=anchor_key, facet_query=facet_query,
                        text=text, ranked_keys=ranked_keys, tag_conditions=validated,
                        tag_marks=tag_view[2] if validated else None, text_tag_keys=text_tag_keys)
                    result['order_basis'] = ('client_rank_then_queue' if ranked_keys else
                                             'persisted_random_then_import' if order == 'random' else 'import')
                    if not worklist:
                        if tag_view is not None:
                            definitions, facet_groups, marks_by_key = tag_view
                            block = article_tags_api.tag_counts_block(facet_groups, marks_by_key, keys)
                            if block:
                                result['tag_facets'] = block
                            article_tags_api.attach_article_tags_to_rows(
                                ctx.owner_db, ctx.actor_db, result['items'],
                                definitions=definitions, marks_by_key=marks_by_key)
                        else:
                            # 没建过标签组：行上的贴法照旧，这里先告诉它不用读定义了
                            #（它本来也会空手而回）。
                            article_tags_api.attach_article_tags_to_rows(
                                ctx.owner_db, ctx.actor_db, result['items'], definitions=[])
                    if worklist:
                        from collections import Counter
                        retrieval = Counter(item['retrieval_state'] or 'unrecorded' for item in rows)
                        attachment = Counter(item['attachment_state'] for item in rows)
                        result['scope'] = 'fulltext_worklist'
                        result['fulltext_summary'] = {
                            'total': len(rows), 'retrieval': dict(retrieval), 'attachment': dict(attachment),
                            'needs_attention': sum(item['retrieval_state'] != 'retrieved' or
                                                   item['attachment_state'] != 'available' for item in rows)}
                    return result
                finally:
                    if actor is not None:
                        actor.close()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise runtime._screener_library_503() from exc


def aggregate_fulltext_worklist(runtime, task_id, user, source_id=None):
    """Read only facts and counts under the list's exact authorization guard."""
    from collections import Counter
    try:
        with authorized_queue_projection(runtime, task_id, user, 'fulltext', source_id,
                                         include_not_retrieved=True,
                                         keep_not_retrieved=True) as (ctx, domain, _scope):
            keys = [row['zotero_key'] for row in domain]
            state = store.settings(ctx.owner_db)
            if not keys:
                return {'scope': 'fulltext_worklist', 'policy_version': state['version'],
                        'total': 0, 'retrieval': {}, 'attachment': {}, 'needs_attention': 0}
            with closing(store.connect(ctx.owner_db, read_only=True)) as owner:
                actor = store.connect(ctx.actor_db, read_only=True) if ctx.actor_db.is_file() else None
                try:
                    facts = project_fulltext_facts(owner, actor, keys, ctx.info.dir).values()
                    retrieval = Counter()
                    attachment = Counter()
                    attention = 0
                    for item in facts:
                        retrieval[item['retrieval_state'] or 'unrecorded'] += 1
                        attachment[item['attachment_state']] += 1
                        attention += item['retrieval_state'] != 'retrieved' or item['attachment_state'] != 'available'
                    return {'scope': 'fulltext_worklist', 'policy_version': state['version'],
                            'total': len(keys), 'retrieval': dict(retrieval), 'attachment': dict(attachment),
                            'needs_attention': attention}
                finally:
                    if actor is not None:
                        actor.close()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise runtime._screener_library_503() from exc
