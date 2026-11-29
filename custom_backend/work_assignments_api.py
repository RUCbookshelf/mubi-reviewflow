"""Owner-managed assignment snapshots for team worklists.

Assignments organize work and never grant screening or coding permission.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from coscreen import review_corrections, review_workflow, task_collaboration, work_assignments


class AssignmentIn(BaseModel):
    recipient: int = Field(gt=0)
    stage: Literal['screen', 'fulltext', 'coding']
    scope_kind: Literal['sources', 'sample']
    source_ids: list[str] = Field(default_factory=list, max_length=1000)
    report_ids: list[str] = Field(default_factory=list, max_length=20000)
    expected_version: int | None = Field(default=None, ge=1)
    expected_catalog_revision: int | None = Field(default=None, ge=1)
    expected_report_ids: list[str] | None = Field(default=None, max_length=20000)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)


class RevokeIn(BaseModel):
    expected_revision: int = Field(ge=1)


def _domain(conn, stage, source_ids, report_ids, scope_kind):
    state = review_workflow.settings(None, conn=conn)
    policy = state['stages'][stage]
    sources = review_workflow.sources(None, conn=conn)
    permitted = {row['id'] for row in sources if row['active']}
    if policy['mode'] == 'paused':
        raise HTTPException(409, 'Stage is paused.')
    if policy['mode'] == 'selected':
        permitted &= set(policy['source_ids'])
    if scope_kind == 'sources' and (not source_ids or not set(source_ids) <= permitted or report_ids):
        raise HTTPException(400, 'Select active sources within the stage scope.')
    if scope_kind == 'sample' and (source_ids or not report_ids):
        raise HTTPException(400, 'Select report IDs for a sample assignment.')
    archived = review_corrections.archived_report_keys(conn)
    blocked = set()
    if review_workflow.has_table(conn, 'title_duplicate_members'):
        blocked = {r[0] for r in conn.execute("SELECT m.zotero_key FROM title_duplicate_members m JOIN title_duplicate_reviews r ON r.review_id=m.review_id WHERE m.imported_in_batch=1 AND r.status IN ('pending','undecided')")}
    links = review_workflow.source_links(None, conn=conn)
    eligible = {r[0] for r in conn.execute('SELECT zotero_key FROM articles WHERE is_duplicate_of IS NULL')
                if r[0] not in archived and r[0] not in blocked
                and set(links.get(r[0]) or {review_workflow.UNASSIGNED}) & permitted}
    if scope_kind == 'sources':
        selected = {key for key in eligible if set(links.get(key) or {review_workflow.UNASSIGNED}) & set(source_ids)}
    else:
        selected = set(report_ids)
        if not selected <= eligible:
            raise HTTPException(409, 'The sample contains unavailable or out-of-scope reports.')
    if not selected:
        raise HTTPException(400, 'No eligible reports in the selected scope.')
    return state, eligible, selected


def _fingerprint(body):
    data = body.model_dump()
    data.pop('request_id')
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _create_downstream(runtime, task_id, body, user, preview):
    """Use the team's retained write window for upstream eligibility and write."""
    from coscreen.team_flow_types import TeamOperation
    from custom_backend.team_screening_runtime import TeamFlowUnavailableError, team_chain_view
    from custom_backend.team_screening_write import retained_team_write_inputs

    ctx = runtime.context(task_id, user)
    if ctx.task_kind != 'team' or not ctx.can_manage or ctx.info.degraded:
        raise HTTPException(403, 'Only the verified team owner can manage assignments.')
    if not preview and (body.request_id is None or body.request_id != body.request_id.strip()):
        raise HTTPException(400, 'A request ID is required.')
    digest = _fingerprint(body)
    try:
        # Provisional domain is only used to build the witness plan. The entire
        # source domain is re-read after all relevant databases are reserved.
        with closing(task_collaboration._connect(ctx.collaboration_db)) as collab:
            collab.execute('BEGIN IMMEDIATE')
            owner = task_collaboration._owner(collab, task_id)
            if owner['owner_user_id'] != user['user_id']:
                raise HTTPException(403, 'Only the verified team owner can manage assignments.')
            with closing(review_workflow.connect(ctx.owner_db, read_only=True)) as conn:
                conn.execute('BEGIN')
                if not preview and review_workflow.has_table(conn, 'work_assignment_receipts'):
                    existing = conn.execute('SELECT fingerprint,result_json FROM work_assignment_receipts WHERE request_id=?', (body.request_id,)).fetchone()
                    if existing:
                        if existing[0] != digest:
                            raise HTTPException(409, {'code': 'request_receipt_conflict'})
                        return {**json.loads(existing[1]), 'idempotent': True}
                _, _, provisional = _domain(conn, body.stage, body.source_ids, body.report_ids, body.scope_kind)
        operation = TeamOperation(name='member_coding' if body.stage == 'coding' else 'member_vote', stage=body.stage)
        with retained_team_write_inputs(runtime, ctx.info, dict(user), target_kind='actor',
                                        operation=operation,
                                        item_keys=sorted(provisional)) as inputs:
            if (not inputs.ctx.can_manage or inputs.ctx.info.degraded or
                    inputs.actor_conn is not inputs.owner_conn or inputs.target_conn is not inputs.owner_conn):
                raise HTTPException(403, 'Only the verified team owner can manage assignments.')
            owner = task_collaboration._owner(inputs.collab_conn, task_id)
            if owner['owner_user_id'] != user['user_id']:
                raise HTTPException(403, 'Only the verified team owner can manage assignments.')
            role = task_collaboration._resolve_business_role_in_conn(inputs.collab_conn, owner['owner_user_id'], body.recipient)
            if (not role['participant'] or role['config'] != 'ok' or
                    (body.stage == 'coding' and role['role'] != 'coder') or
                    (body.stage == 'fulltext' and not role['required_screener'])):
                raise HTTPException(409, 'The recipient does not have the required current stage role.')
            state, eligible, selected = _domain(inputs.owner_conn, body.stage, body.source_ids, body.report_ids, body.scope_kind)
            if selected != provisional:
                raise HTTPException(409, {'code': 'workflow_version_conflict'})
            chain = team_chain_view(inputs.scope, 'coding' if body.stage == 'coding' else 'stage2', item_keys=sorted(selected))
            if chain.issues:
                raise HTTPException(503, 'Screening eligibility is temporarily unavailable.')
            cleared = {key for key in selected if chain.chain.get(key) is not None and chain.chain[key].cleared is True}
            if body.scope_kind == 'sample' and cleared != selected:
                raise HTTPException(409, 'The sample includes reports not eligible for this stage.')
            if not cleared:
                raise HTTPException(409, 'No reports are eligible for this stage.')
            if preview:
                return {'report_ids': sorted(cleared), 'total': len(cleared), 'version': state['version'], 'catalog_revision': state['catalog_revision']}
            work_assignments.initialize(inputs.target_conn)
            existing = inputs.target_conn.execute('SELECT fingerprint,result_json FROM work_assignment_receipts WHERE request_id=?', (body.request_id,)).fetchone()
            if existing:
                if existing[0] != digest:
                    raise HTTPException(409, {'code': 'request_receipt_conflict'})
                return {**json.loads(existing[1]), 'idempotent': True}
            if (state['version'] != body.expected_version or state['catalog_revision'] != body.expected_catalog_revision or
                    body.expected_report_ids is None or set(body.expected_report_ids) != cleared):
                raise HTTPException(409, {'code': 'workflow_version_conflict', 'version': state['version'], 'catalog_revision': state['catalog_revision']})
            result = work_assignments.assign(inputs.target_conn, actor=str(user['user_id']), recipient=str(body.recipient),
                stage=body.stage, scope_kind=body.scope_kind, source_ids=body.source_ids, report_ids=cleared, eligible_report_ids=eligible)
            result.update(request_id=body.request_id, idempotent=False)
            inputs.target_conn.execute('INSERT INTO work_assignment_receipts VALUES(?,?,?)',
                                       (body.request_id, digest, json.dumps(result, ensure_ascii=False)))
            return result
    except TeamFlowUnavailableError as exc:
        raise HTTPException(getattr(exc, 'status', 503), {'code': exc.code, 'message': 'Team eligibility is temporarily unavailable.'}) from exc
    except (OSError, sqlite3.DatabaseError) as exc:
        raise HTTPException(503, 'Assignment storage is temporarily unavailable.') from exc


def register_work_assignment_routes(app, require_user, runtime):
    @app.get('/api/tasks/{task_id}/work-assignments/mine/{stage}')
    def mine(task_id: str, stage: Literal['screen', 'fulltext', 'coding'], user: dict = Depends(require_user)):
        task_id = runtime.task_lookup(task_id).task_id
        with runtime.lock(task_id):
            ctx = runtime.context(task_id, user)
            if ctx.task_kind != 'team':
                raise HTTPException(400, 'Assignments require a team task.')
            # Ledger intersection occurs inside the same protected team read
            # scope as queue construction, before the response is assembled.
            queue = runtime._team_queue(task_id, user, stage, None, 'import', assignment_only=True)
            return {'queue': queue['queue'], 'total': queue['total'], 'policy_version': queue['policy_version']}

    @app.get('/api/tasks/{task_id}/work-assignments')
    def audit(task_id: str, recipient: int, stage: Literal['screen', 'fulltext', 'coding'], user: dict = Depends(require_user)):
        task_id = runtime.task_lookup(task_id).task_id
        with runtime.lock(task_id):
            ctx = runtime.context(task_id, user)
            if ctx.task_kind != 'team' or not ctx.can_manage:
                raise HTTPException(403, 'Only the verified team owner can audit assignments.')
            try:
                with closing(task_collaboration._connect(ctx.collaboration_db)) as collab:
                    collab.execute('BEGIN IMMEDIATE')
                    if task_collaboration._owner(collab, task_id)['owner_user_id'] != user['user_id']:
                        raise HTTPException(403, 'Only the verified team owner can audit assignments.')
                    with closing(review_workflow.connect(ctx.owner_db, read_only=True)) as conn:
                        conn.execute('BEGIN')
                        events = (work_assignments.history(conn, recipient=str(recipient), stage=stage)
                                  if review_workflow.has_table(conn, 'work_assignment_events') else [])
                    collab.rollback()
                    return {'events': events}
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(503, 'Assignment storage is temporarily unavailable.') from exc

    @app.post('/api/tasks/{task_id}/work-assignments', status_code=201)
    def create(task_id: str, body: AssignmentIn, preview: bool = False, user: dict = Depends(require_user)):
        task_id = runtime.task_lookup(task_id).task_id
        with runtime.lock(task_id):
            if body.stage in ('fulltext', 'coding'):
                return _create_downstream(runtime, task_id, body, user, preview)
            ctx = runtime.context(task_id, user)
            if ctx.task_kind != 'team' or not ctx.can_manage or ctx.info.degraded:
                raise HTTPException(403, 'Only the verified team owner can manage assignments.')
            try:
                with closing(task_collaboration._connect(ctx.collaboration_db)) as collab:
                    collab.execute('BEGIN IMMEDIATE')
                    owner = task_collaboration._owner(collab, task_id)
                    if owner['owner_user_id'] != user['user_id']:
                        raise HTTPException(403, 'Only the verified team owner can manage assignments.')
                    role = task_collaboration._resolve_business_role_in_conn(collab, owner['owner_user_id'], body.recipient)
                    if not role['participant'] or role['config'] != 'ok' or (body.stage == 'coding' and role['role'] != 'coder') or (body.stage != 'coding' and not role['required_screener']):
                        raise HTTPException(409, 'The recipient does not have the required current stage role.')
                    with closing(review_workflow.connect(ctx.owner_db)) as conn:
                        conn.execute('BEGIN IMMEDIATE')
                        if not preview:
                            if body.request_id is None or body.request_id != body.request_id.strip():
                                raise HTTPException(400, 'A request ID is required.')
                            work_assignments.initialize(conn)
                            request_data = body.model_dump()
                            request_data.pop('request_id')
                            digest = hashlib.sha256(json.dumps(request_data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                            existing = conn.execute('SELECT fingerprint,result_json FROM work_assignment_receipts WHERE request_id=?', (body.request_id,)).fetchone()
                            if existing:
                                if existing[0] != digest:
                                    raise HTTPException(409, {'code': 'request_receipt_conflict'})
                                return {**json.loads(existing[1]), 'idempotent': True}
                        state, eligible, selected = _domain(conn, body.stage, body.source_ids, body.report_ids, body.scope_kind)
                        if preview:
                            return {'report_ids': sorted(selected), 'total': len(selected), 'version': state['version'], 'catalog_revision': state['catalog_revision']}
                        if (state['version'] != body.expected_version or state['catalog_revision'] != body.expected_catalog_revision
                                or body.expected_report_ids is None or set(body.expected_report_ids) != selected):
                            raise HTTPException(409, {'code': 'workflow_version_conflict', 'version': state['version'], 'catalog_revision': state['catalog_revision']})
                        result = work_assignments.assign(conn, actor=str(user['user_id']), recipient=str(body.recipient), stage=body.stage, scope_kind=body.scope_kind, source_ids=body.source_ids, report_ids=selected, eligible_report_ids=eligible)
                        result['request_id'] = body.request_id
                        result['idempotent'] = False
                        conn.execute('INSERT INTO work_assignment_receipts VALUES(?,?,?)', (body.request_id, digest, json.dumps(result, ensure_ascii=False)))
                        conn.commit()
                    collab.rollback()
                    return result
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(503, 'Assignment storage is temporarily unavailable.') from exc

    @app.post('/api/tasks/{task_id}/work-assignments/{assignment_id}/revoke')
    def revoke(task_id: str, assignment_id: str, body: RevokeIn, user: dict = Depends(require_user)):
        task_id = runtime.task_lookup(task_id).task_id
        with runtime.lock(task_id):
            ctx = runtime.context(task_id, user)
            if ctx.task_kind != 'team' or not ctx.can_manage or ctx.info.degraded:
                raise HTTPException(403, 'Only the verified team owner can manage assignments.')
            try:
                with closing(task_collaboration._connect(ctx.collaboration_db)) as collab:
                    collab.execute('BEGIN IMMEDIATE')
                    if task_collaboration._owner(collab, task_id)['owner_user_id'] != user['user_id']:
                        raise HTTPException(403, 'Only the verified team owner can manage assignments.')
                    with closing(review_workflow.connect(ctx.owner_db)) as conn:
                        conn.execute('BEGIN IMMEDIATE')
                        work_assignments.initialize(conn)
                        try:
                            result = work_assignments.revoke(conn, actor=str(user['user_id']), assignment_id=assignment_id, expected_revision=body.expected_revision)
                        except work_assignments.AssignmentError as exc:
                            raise HTTPException(409, str(exc)) from exc
                        conn.commit()
                    collab.rollback()
                    return result
            except (OSError, sqlite3.DatabaseError) as exc:
                raise HTTPException(503, 'Assignment storage is temporarily unavailable.') from exc
