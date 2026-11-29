"""Personal labels over the authenticated screening projection."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import sqlite3
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from coscreen import personal_catalog, task_collaboration
from custom_backend.review_workflow_api import ScreeningFilterIn
from custom_backend.screening_filter_logic import matches, normalized, validate_terms
from custom_backend.screening_pagination import ExpiredCursor, paginate_projection
from custom_backend.screening_read_service import filter_work_queue
from custom_backend.team_screening_runtime import TeamFlowUnavailableError


class Selection(BaseModel):
    kind: Literal['page', 'all', 'selected']
    filter: ScreeningFilterIn
    report_ids: list[str] = Field(default_factory=list, max_length=20000)


class PreviewIn(BaseModel):
    selection: Selection
    label: str = Field(min_length=1, max_length=80)
    action: Literal['add', 'remove'] = 'add'


class CommitIn(BaseModel):
    selection: Selection
    preview_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)


def _scope(selection):
    return selection.model_dump(mode='json')


def _project(ctx, user, selection, rows, state):
    query = selection.filter
    if selection.kind != 'selected' and selection.report_ids:
        raise ValueError('Report IDs are only accepted for explicit selection.')
    if selection.kind != 'page' and (query.cursor or query.anchor_key):
        raise ValueError('A cursor or anchor is only valid for the current page.')
    kwargs = dict(scope_identity=[ctx.info.task_id, user['user_id'], 'screen', query.source_id, query.order, False],
        policy_version=state['version'], positive=query.query.positive, negative=query.query.negative,
        filters=query.filters, page_size=query.page_size, cursor=query.cursor, anchor_key=query.anchor_key,
        facet_query=query.facet_query, text=query.query.text, ranked_keys=query.ranked_keys)
    page = paginate_projection(rows, **kwargs)
    if query.anchor_key and page['anchor_state'] != 'matched':
        raise ExpiredCursor('The current page changed; refresh it before previewing.')
    positive, negative = validate_terms(query.query.positive), validate_terms(query.query.negative)
    matched = [row for row in rows if matches(row, positive=positive, negative=negative,
                filters=query.filters, text=normalized(query.query.text))]
    if query.ranked_keys:
        ranks = {key: rank for rank, key in enumerate(query.ranked_keys)}
        matched.sort(key=lambda row: ranks.get(row['key'], len(query.ranked_keys)))
    all_ids = [row['key'] for row in matched]
    if selection.kind == 'page':
        chosen = [row['key'] for row in page['items']]
    elif selection.kind == 'all':
        chosen = all_ids
    else:
        chosen = selection.report_ids
        if not set(chosen).issubset(all_ids):
            raise ValueError('The selection contains unavailable or unmatched reports.')
    if not chosen or len(chosen) > personal_catalog.MAX_REPORTS or len(chosen) != len(set(chosen)):
        raise ValueError('Select between 1 and 20000 unique reports.')
    revision = hashlib.sha256(json.dumps({'rows': rows, 'policy': state, 'selection': _scope(selection)},
        ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return chosen, revision


def register_personal_catalog_routes(app, require_user, runtime):
    def ensure_actor(task_id, user):
        info = runtime.task_lookup(task_id)
        with runtime.lock(info.task_id):
            ctx = runtime.context(info.task_id, user)
            if ctx.info.degraded or not task_collaboration.screening_allowed(ctx.collaboration_db, int(user['user_id']),
                    task_id=info.task_id, team=ctx.task_kind == 'team'):
                raise HTTPException(403, 'Personal screening labels are unavailable.')
            with closing(sqlite3.connect(ctx.actor_db, timeout=15)) as conn:
                personal_catalog.initialize(conn)
                conn.commit()

    def run(task_id, user, selection, action):
        query = selection.filter
        def inside(ctx, team_scope, rows, state):
            if ctx.info.degraded or not task_collaboration.screening_allowed(ctx.collaboration_db, int(user['user_id']),
                    task_id=ctx.info.task_id, team=ctx.task_kind == 'team'):
                raise HTTPException(403, 'Personal screening labels are unavailable.')
            ids, revision = _project(ctx, user, selection, rows, state)
            with closing(sqlite3.connect(ctx.actor_db, timeout=15)) as conn:
                conn.execute('BEGIN IMMEDIATE')
                result = action(conn, ctx, ids, revision)
                conn.commit()
                return result
        try:
            return filter_work_queue(runtime, task_id, user, 'screen', source_id=query.source_id,
                order=query.order, positive=query.query.positive, negative=query.query.negative,
                text=query.query.text, filters=query.filters, page_size=query.page_size, cursor=query.cursor,
                anchor_key=query.anchor_key, facet_query=query.facet_query, ranked_keys=query.ranked_keys,
                projection_hook=inside)
        except personal_catalog.CatalogConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ExpiredCursor as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (sqlite3.Error, OSError, TeamFlowUnavailableError) as exc:
            raise HTTPException(503, 'Personal label storage or screening scope is unavailable.') from exc

    @app.post('/api/tasks/{task_id}/personal-catalog/preview')
    def preview(task_id: str, body: PreviewIn, user: dict = Depends(require_user)):
        ensure_actor(task_id, user)
        return run(task_id, user, body.selection, lambda conn, ctx, ids, rev:
            personal_catalog.preview(conn, actor=str(user['user_id']), task=ctx.info.task_id,
                scope=_scope(body.selection), projection_revision=rev, report_ids=ids, label=body.label, action=body.action))

    @app.post('/api/tasks/{task_id}/personal-catalog/list')
    def labels(task_id: str, selection: Selection, user: dict = Depends(require_user)):
        ensure_actor(task_id, user)
        def read(conn, ctx, ids, revision):
            result = {key: [] for key in ids}
            for start in range(0, len(ids), 400):
                batch = ids[start:start + 400]
                marks = ','.join('?' for _ in batch)
                for report_id, label in conn.execute(
                        f'SELECT report_id,label FROM personal_report_labels WHERE report_id IN ({marks}) ORDER BY label', batch):
                    result[report_id].append(label)
            return {'labels': result, 'total': len(ids)}
        return run(task_id, user, selection, read)

    @app.post('/api/tasks/{task_id}/personal-catalog/commit')
    def commit(task_id: str, body: CommitIn, user: dict = Depends(require_user)):
        ensure_actor(task_id, user)
        return run(task_id, user, body.selection, lambda conn, ctx, ids, rev:
            personal_catalog.commit(conn, actor=str(user['user_id']), task=ctx.info.task_id,
                request_id=body.request_id, preview_id=body.preview_id, current_scope=_scope(body.selection),
                current_projection_revision=rev, current_report_ids=ids))

    @app.get('/api/tasks/{task_id}/personal-catalog/receipts/{request_id}')
    def receipt(task_id: str, request_id: str, user: dict = Depends(require_user)):
        info = runtime.task_lookup(task_id)
        with runtime.lock(info.task_id):
            ctx = runtime.readonly_context(info.task_id, user)
            if ctx.info.degraded or not task_collaboration.screening_allowed(ctx.collaboration_db, int(user['user_id']),
                    task_id=info.task_id, team=ctx.task_kind == 'team'):
                raise HTTPException(403, 'Personal screening labels are unavailable.')
            if not ctx.actor_db.is_file():
                raise HTTPException(404, 'Receipt not found.')
            try:
                with closing(sqlite3.connect(ctx.actor_db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_catalog_receipts'").fetchone():
                        raise HTTPException(404, 'Receipt not found.')
                    row=conn.execute('SELECT result_json FROM personal_catalog_receipts WHERE actor=? AND request_id=?',
                                     (str(user['user_id']), request_id)).fetchone()
                if row is None:
                    raise HTTPException(404, 'Receipt not found.')
                return {**json.loads(row[0]), 'idempotent': True}
            except sqlite3.Error as exc:
                raise HTTPException(503, 'Personal label storage is unavailable.') from exc
