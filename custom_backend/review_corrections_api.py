"""导入更正协议层（IRL-1 B1）：只用既有受保护读路径与 occurrence 投影。

本阶段只提供两个查询能力（契约 §1）：

* ``GET T/review-corrections/capabilities``：契约版本、任务读版本、当前身份
  的可用动作与来路状态。
* ``GET T/import-batches/{batch_id}/occurrences``：按文件/行号稳定分页，
  游标绑定 ``context_version``，数据已变更返回 ``409 stale_cursor``。

命令族（预览/提交/撤回/替换/恢复/拆出/清理）属 B2，本模块不实现；能力位
如实声明为不可用。所有读写都经 ``ImportRuntime`` 已解析的 owner 库，不新增
``_screener_db``/``sync_shared_articles``/``sync_catalog`` 调用（三者 CRITICAL/
HIGH，零改动）。
"""
from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import closing

from fastapi import Depends, HTTPException, Query

from coscreen import review_identity, review_imports as store, review_workflow as workflow

CONTRACT_VERSION = 1

#: 本阶段真实可用的动作。B2 落地后会在此追加；不在能力表里的动作前端不得
#: 显示入口（契约 §1：actions 只代表权限和当前功能）。
_B1_ACTIONS = ('preview_withdraw', 'preview_replace', 'preview_restore',
               'preview_split_report', 'preview_purge_original',
               'preview_purge_withdrawn')


def _error(status: int, code: str, params: dict | None = None) -> HTTPException:
    return HTTPException(status, {'code': code, 'params': params or {}})


def _encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _decode_cursor(value: str) -> dict:
    padding = '=' * (-len(value) % 4)
    try:
        raw = base64.urlsafe_b64decode(value + padding)
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise _error(422, 'invalid_command', {'field': 'cursor'}) from exc
    if not isinstance(payload, dict) or 'b' not in payload or 'v' not in payload:
        raise _error(422, 'invalid_command', {'field': 'cursor'})
    return payload


def register_review_corrections_routes(app, require_user, task_lookup, **dependencies):
    """工厂：注册 B1 查询能力。``task_lookup`` 与其余依赖均为既有回调。"""

    def _context(task_id, user):
        runtime = app.state.review_workflow
        ctx = runtime.context(task_id, user)
        if ctx.owner is None:
            raise HTTPException(403, 'Import provenance requires verified task ownership.')
        with runtime.lock(ctx.info.task_id):
            try:
                store.migrate(ctx.owner_db)
            except sqlite3.DatabaseError as exc:
                raise HTTPException(503, {
                    'error_code': 'storage_unavailable',
                    'message_key': 'import_review.storage_unavailable',
                    'params': {}, 'retryable': True}) from exc
        return ctx

    @app.get('/api/tasks/{task_id}/review-corrections/capabilities')
    def capabilities(task_id: str, user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                provenance = review_identity.provenance_summary(conn)
                actions = {name: bool(ctx.can_manage and not ctx.info.degraded)
                           for name in _B1_ACTIONS}
                # B1 没有可提交命令：预览动作留空，前端按 can_commit=false 处理。
                actions['commit'] = False
                return {
                    'contract_version': CONTRACT_VERSION,
                    'context_version': review_identity.context_version(conn),
                    'task_read_only': bool(ctx.info.degraded),
                    'can_manage': bool(ctx.can_manage),
                    'actions': actions,
                    'provenance_status': provenance['status'],
                    'provenance': provenance,
                    'pending_identity_review': conn.execute(
                        'SELECT COUNT(*) FROM workflow_import_occurrences WHERE disposition=?',
                        ('awaiting_identity_review',)).fetchone()[0],
                }
        except sqlite3.DatabaseError as exc:
            raise HTTPException(503, {
                'error_code': 'storage_unavailable',
                'message_key': 'import_review.storage_unavailable',
                'params': {}, 'retryable': True}) from exc

    @app.get('/api/tasks/{task_id}/import-batches/{batch_id}/occurrences')
    def occurrences(task_id: str, batch_id: str,
                    file_id: str | None = Query(default=None, max_length=128),
                    disposition: str | None = Query(default=None),
                    q: str | None = Query(default=None, max_length=256),
                    limit: int = Query(default=50, ge=1, le=100),
                    cursor: str | None = Query(default=None),
                    user: dict = Depends(require_user)):
        if disposition is not None and disposition not in review_identity.DISPOSITIONS:
            raise _error(422, 'invalid_command', {'field': 'disposition'})
        ctx = _context(task_id, user)
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                if not conn.execute('SELECT 1 FROM workflow_import_batches WHERE id=?',
                                    (batch_id,)).fetchone():
                    raise _error(404, 'not_found', {'batch_id': batch_id})
                version = review_identity.context_version(conn)
                after = None
                if cursor:
                    payload = _decode_cursor(cursor)
                    # 游标绑定筛选条件与读版本：任何相关写入都使旧游标失效，
                    # 前端保留筛选并从第一页重读（契约 §1）。
                    if payload.get('v') != version or payload.get('b') != batch_id:
                        raise _error(409, 'stale_cursor', {'context_version': version})
                    expected = {'file_id': file_id, 'disposition': disposition, 'q': q}
                    if payload.get('f') != expected:
                        raise _error(409, 'stale_cursor', {'context_version': version,
                                                          'reason': 'filter_changed'})
                    after = [int(payload['fi']), int(payload['ri']), str(payload['oc'])]
                items = review_identity.occurrence_rows(
                    conn, batch_id, file_id=file_id, disposition=disposition, q=q,
                    limit=limit, after=after)
                # 多取一条判断是否还有下一页（稳定键：file_index,row_index,occurrence_id）。
                more = len(items) > 0 and _has_more(conn, batch_id, items[-1], file_id,
                                                    disposition, q)
                next_cursor = None
                if more:
                    last = items[-1]
                    next_cursor = _encode_cursor({
                        'b': batch_id, 'v': version,
                        'f': {'file_id': file_id, 'disposition': disposition, 'q': q},
                        'fi': last['_file_index'], 'ri': last['row_index'],
                        'oc': last['occurrence_id'],
                    })
                for item in items:
                    item.pop('_file_index', None)
                return {'context_version': version, 'items': items,
                        'next_cursor': next_cursor}
        except sqlite3.DatabaseError as exc:
            raise HTTPException(503, {
                'error_code': 'storage_unavailable',
                'message_key': 'import_review.storage_unavailable',
                'params': {}, 'retryable': True}) from exc


def _has_more(conn, batch_id, last_item, file_id, disposition, q) -> bool:
    """下一页探测：用同一排序键取 limit+1 条即知有无更多。

    ``occurrence_rows`` 的条数上限由调用方给出，因此这里按剩余量再查一次。
    """
    rows = review_identity.occurrence_rows(
        conn, batch_id, file_id=file_id, disposition=disposition, q=q,
        limit=1, after=[last_item['_file_index'], last_item['row_index'],
                        last_item['occurrence_id']])
    return bool(rows)
