"""Read-only screening domain construction; no queue synchronization or writes."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import sqlite3

from fastapi import HTTPException
from coscreen import review_workflow as store
from coscreen import task_collaboration
from custom_backend.fulltext_read_facts import project_fulltext_facts
from custom_backend.screening_pagination import paginate_projection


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
    reasons = {}
    for key in keys:
        issue = view.issues.get(key)
        if issue is not None:
            reasons[key] = issue.reason
        elif key in view.completion or key in history:
            reasons[key] = 'stage_completed_read_only'
        else:
            reasons[key] = None
    return reasons


@contextmanager
def authorized_queue_projection(runtime, task_id, user, stage, source_id=None):
    """Yield the existing queue domain under the task's read guard.

    This is an internal work in progress, not an HTTP endpoint. Team results
    stay inside protected_keyed_read_scope; callers must finish reads before
    exiting. No catalog sync, queue-order hook, or random journal writer runs.
    """
    if stage not in ('screen', 'fulltext'):
        raise ValueError('Unsupported screening stage')
    info = runtime.task_lookup(task_id)
    with runtime.lock(info.task_id):
        ctx = runtime.readonly_context(info.task_id, user)
        def load_scope():
            rows, _ = runtime.eligible(ctx, 'screen')
            sources = store.sources(ctx.owner_db)
            allowed = set(runtime.allowed_sources(ctx, stage))
            if source_id is not None:
                if source_id not in {source['id'] for source in sources}:
                    raise HTTPException(400, 'Unknown source ID.')
                allowed &= {source_id}
            links = store.source_links(ctx.owner_db)
            return [row for row in rows if set(links.get(row['zotero_key']) or
                                              {store.UNASSIGNED}) & allowed]

        rows = load_scope()
        if ctx.task_kind != 'team':
            if stage == 'fulltext':
                screen = runtime.saved_rows(ctx.actor_db, 'screen')
                rows = [row for row in rows if screen.get(row['zotero_key'], {}).get('decision') == 'include']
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
                    rows = [row for row in rows if view.chain.get(row['zotero_key']) is not None
                            and view.chain[row['zotero_key']].cleared is True]
                yield ctx, rows, scope
            finally:
                ctx.team_read_scope = None


def filter_work_queue(runtime, task_id, user, stage, *, source_id=None,
                      order='import', positive=None, negative=None, filters=None,
                      page_size=60, cursor=None, anchor_key=None):
    """Read a page of the personal queue, without initializing or ranking it.

    Import order is deterministic. Random order reuses persisted positions;
    newly eligible keys are appended in import order without writing positions.
    The initial-screen ML rank remains the existing client-side overlay.
    """
    if order not in ('import', 'random'):
        raise ValueError('Unsupported queue order')
    try:
        with authorized_queue_projection(runtime, task_id, user, stage, source_id) as (ctx, domain, scope):
            keys = [row['zotero_key'] for row in domain]
            if not ctx.owner_db.is_file():
                return paginate_projection([], scope_identity=[ctx.info.task_id, user['user_id'], stage, source_id, order],
                    policy_version=0, positive=positive, negative=negative, filters=filters,
                    page_size=page_size, cursor=cursor, anchor_key=anchor_key)
            with closing(store.connect(ctx.owner_db, read_only=True)) as owner:
                metadata = {}
                for start in range(0, len(keys), 400):
                    batch = keys[start:start + 400]
                    marks = ','.join('?' for _ in batch)
                    for row in owner.execute('SELECT zotero_key,title,abstract,authors,journal,year,doi,item_type '
                                             f'FROM articles WHERE zotero_key IN ({marks})', batch):
                        metadata[row['zotero_key']] = dict(row)
                if len(metadata) != len(keys):
                    raise HTTPException(503, 'Screening metadata is unavailable; retry.')
                actor = store.connect(ctx.actor_db, read_only=True) if ctx.actor_db.is_file() else None
                try:
                    facts = (project_fulltext_facts(owner, actor, keys, ctx.info.dir)
                             if stage == 'fulltext' and actor is not None else {})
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
                    team_blocks = screening_write_blocks(ctx, scope, stage, keys, state) if scope is not None else {}
                    links = store.source_links(ctx.owner_db)
                    allowed = set(runtime.allowed_sources(ctx, stage))
                    if source_id is not None:
                        allowed &= {source_id}
                    names = {s['id']: s['name'] for s in store.sources(ctx.owner_db)}
                    permit = task_collaboration.screening_allowed(ctx.collaboration_db, int(user['user_id']),
                        task_id=ctx.info.task_id, team=ctx.task_kind == 'team')
                    rows = []
                    for position, key in enumerate(keys):
                        record = metadata[key]
                        raw_authors = record.get('authors') or ''
                        record['authors'] = [name.strip() for name in raw_authors.split(';') if name.strip()]
                        record['abstract_state'] = 'present' if (record.get('abstract') or '').strip() else 'missing'
                        decision = (own.get(key) or {}).get('decision')
                        status = [decision, 'processed'] if decision in ('include', 'exclude') else ['pending']
                        if key in skips and decision not in ('include', 'exclude'):
                            status.append('skipped')
                        if scope is not None:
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
                                'completed': (reason == 'stage_completed_read_only' if scope is not None
                                              else decision in ('include', 'exclude'))}
                        if decision == 'exclude' and saved.get(key, {}).get('decision') == decision:
                            item['exclusion_reason'] = saved[key].get('exclusion_reason') or ''
                        if stage == 'fulltext':
                            item.update(facts.get(key, {'retrieval_state': None, 'attachment_state': 'unavailable'}))
                        rows.append(item)
                    result = paginate_projection(rows, scope_identity=[ctx.info.task_id, user['user_id'], stage, source_id, order],
                        policy_version=state['version'], positive=positive, negative=negative, filters=filters,
                        page_size=page_size, cursor=cursor, anchor_key=anchor_key)
                    result['order_basis'] = ('persisted_random_then_import' if order == 'random' else 'import')
                    return result
                finally:
                    if actor is not None:
                        actor.close()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise runtime._screener_library_503() from exc
