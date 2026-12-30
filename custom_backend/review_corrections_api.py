"""导入更正协议层（IRL-1 B2）：预览、提交、收据、清理重试与人工补录。

查询能力（契约 §1 的 ``capabilities`` / ``occurrences``）自 B1 起由本模块
提供；B2 在此追加契约 §2 的写入统一协议：

* ``POST T/review-corrections/preview`` 与 ``GET .../preview/{id}/details``：
  只持久化短时预览，无业务状态写入；返回 ``context_version``、有效期与
  可提交原因（合法但不能提交时 ``200`` + ``can_commit:false``）。
* ``POST T/review-corrections/commit``：``{preview_id,context_version}`` +
  ``Idempotency-Key``；在既有 ``write_guard`` 内、``BEGIN IMMEDIATE`` 中重算
  读版本，不一致返回 ``409 stale_preview``。
* ``GET T/review-corrections/operations`` / ``/{operation_id}`` 与
  ``POST .../{operation_id}/retry-cleanup``：命令历史、恢复入口与文件清理
  重试（**无后台线程**；同步执行，失败如实入队）。
* ``POST T/review-corrections/recovery-occurrences``：人工补录的暂存题录，
  仅供拆出命令使用，不进有效识别与筛选。

权限：写命令按命令类别取门——任务级事实命令（``TASK_FACT_KINDS``：研究图
三条 + 报告状态两条）走 ``_require_study_write``（单人/legacy 要求属主
``ctx.can_manage``；团队要求 ``consensus:write`` 裁决角色且独立阶段全暂停），
其余命令与永久清理、原件删除仍只留给属主。``GET .../preview/{id}/details``
是只读端点，读门取**该预览所属命令的角色门**（D1-86）：作者本人 + 团队
任务级事实预览走 ``_require_study_role``（同一 ``authorize_team_action``
调用，**不含阶段门**），其它 kind 仍须属主。错误一律用本模块的
``detail.code``（契约 §2），不改旧端点的 409 形状。所有 SQL 都在
``review_corrections`` 的常量语句里。
"""
from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from coscreen import review_corrections as corrections
from coscreen import review_field_provenance as review_field_prov
from coscreen import review_identity, review_imports as store, review_workflow as workflow

CONTRACT_VERSION = 1

#: 写能力：每一项都对应一个**已注册**的写端点（能力位不得虚报）。
_WRITE_ACTIONS = ('preview_withdraw', 'preview_replace', 'preview_restore',
                  'preview_split_report', 'preview_purge_original',
                  'preview_purge_withdrawn', 'preview_edit_study_links',
                  'preview_merge_studies', 'preview_split_study',
                  'preview_set_retrieval', 'preview_set_report_disposition',
                  'preview_set_report_source',
                  'commit', 'retry_cleanup', 'recovery_occurrence',
                  'confirm_run_review')

#: 读能力：任何能打开任务的参与者都可读（成员/历史筛选员都能读自己的范围）。
_READ_ACTIONS = ('read_capabilities', 'read_occurrences',
                 'read_preview_details', 'read_operations',
                 'read_operation_detail')


class CommandBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: str = Field(min_length=1, max_length=32)
    scope: dict
    reason: dict | None = None
    options: dict | None = None


class CommitBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preview_id: str = Field(min_length=1, max_length=128)
    context_version: str = Field(min_length=1, max_length=256)


class RecoveryBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    report_id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=2000)
    authors: str = Field(min_length=1, max_length=2000)
    year: int | None = None
    item_type: str = Field(min_length=1, max_length=64)
    doi: str | None = Field(default=None, max_length=256)
    basis: str = Field(min_length=1, max_length=2000)
    #: 这次补录明确选择的任务来源；缺省 = 「未记录」（真实的未知，不猜）。
    source_id: str | None = Field(default=None, max_length=64)


class RunReviewBody(BaseModel):
    """运行复核确认（B3b-1）：``verdict`` 目前只支持 ``still_valid``。

    缺省说明文本如实写「人工确认（未附说明）」——不伪造成本轮说明（D1-27 同
    口径）。``note`` 为空/纯空白也归入「未附说明」。
    """
    model_config = ConfigDict(extra='forbid')
    verdict: str = Field(min_length=1, max_length=32)
    note: str | None = Field(default=None, max_length=2000)
    expected_marked_at: str | None = Field(default=None, min_length=1, max_length=80)


def _error(status: int, code: str, params: dict | None = None) -> HTTPException:
    return HTTPException(status, {'code': code, 'params': params or {}})


def _storage_error(exc) -> HTTPException:
    return HTTPException(503, {'error_code': 'storage_unavailable',
                               'message_key': 'import_review.storage_unavailable',
                               'params': {}, 'retryable': True})


def _encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _decode_cursor(value: str) -> dict:
    padding = '=' * (-len(value) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(value + padding))
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise _error(422, 'invalid_command', {'field': 'cursor'}) from exc
    if not isinstance(payload, dict) or 'v' not in payload:
        raise _error(422, 'invalid_command', {'field': 'cursor'})
    return payload


def _occurrence_after(payload: dict) -> list:
    """从游标解出稳定排序键；任何畸形输入一律 422（不得 500、不得错页）。"""
    try:
        file_index = int(payload['fi'])
        row_index = int(payload['ri'])
        occurrence_id = payload['oc']
    except (KeyError, TypeError, ValueError) as exc:
        raise _error(422, 'invalid_command', {'field': 'cursor'}) from exc
    if not isinstance(occurrence_id, str) or not occurrence_id:
        raise _error(422, 'invalid_command', {'field': 'cursor'})
    return [file_index, row_index, occurrence_id]


def _cursor_after(payload: dict) -> tuple[str, str]:
    """operations 游标：``(created_at, operation_id)``；畸形输入 422。"""
    try:
        created_at = payload['c']
        operation_id = payload['o']
    except (KeyError, TypeError) as exc:
        raise _error(422, 'invalid_command', {'field': 'cursor'}) from exc
    if (not isinstance(created_at, str) or not created_at
            or not isinstance(operation_id, str) or not operation_id):
        raise _error(422, 'invalid_command', {'field': 'cursor'})
    return created_at, operation_id


def register_review_corrections_routes(app, require_user, task_lookup, **dependencies):
    """工厂：注册更正命令的查询与写入协议。"""

    runtime = app.state.review_workflow

    def _context(task_id, user):
        ctx = runtime.context(task_id, user)
        if ctx.owner is None:
            raise HTTPException(403, 'Import provenance requires verified task ownership.')
        with runtime.lock(ctx.info.task_id):
            try:
                store.migrate(ctx.owner_db)
                corrections.migrate(ctx.owner_db)
            except sqlite3.DatabaseError as exc:
                raise _storage_error(exc) from exc
        return ctx

    def _history_path(ctx):
        return corrections_history_path(ctx.info.dir)

    @contextmanager
    def _review_write_connection(ctx, path, run_id):
        from coscreen import analysis_review_pending as pending
        owner_path = Path(ctx.owner_db)
        same = owner_path.resolve() == Path(path).resolve()
        with closing(workflow.connect(owner_path)) as owner:
            owner.execute('BEGIN IMMEDIATE')
            try:
                def check(conn):
                    row = conn.execute('SELECT input_snapshot_json FROM analysis_runs WHERE run_id=?',
                                       (run_id,)).fetchone()
                    try:
                        snapshot = json.loads(row[0]) if row else None
                    except (TypeError, ValueError):
                        snapshot = None
                    if pending.review_uncertain(owner, Path(path).name, {'input_snapshot': snapshot}):
                        raise _error(409, 'analysis_review_pending', {})
                if same:
                    check(owner)
                    yield owner
                else:
                    with closing(workflow.connect(path)) as member:
                        member.execute('BEGIN IMMEDIATE')
                        try:
                            check(member)
                            yield member
                            member.commit()
                        except Exception:
                            member.rollback()
                            raise
                owner.commit()
            except Exception:
                owner.rollback()
                raise

    def _finish_run_marking(ctx, operation_id):
        """Attempt journaled member work after the correction has committed."""
        from coscreen import analysis_review_pending as pending
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            finalized = conn.execute('SELECT marking_json FROM analysis_review_final_receipts WHERE operation_id=?',
                                     (operation_id,)).fetchone()
            if finalized:
                return
            libraries = [row[0] for row in conn.execute(
                'SELECT library FROM analysis_review_pending WHERE operation_id=? ORDER BY library',
                (operation_id,))]
        failures = {}
        for library in libraries:
            try:
                member_path = Path(ctx.info.dir) / library
                if member_path.name != library or not member_path.is_file():
                    failures[library] = 'library_unreadable'
                    continue
                with closing(workflow.connect(ctx.owner_db)) as owner, closing(workflow.connect(member_path)) as member:
                    owner.execute('PRAGMA busy_timeout=100')
                    member.execute('PRAGMA busy_timeout=100')
                    pending.recover(owner, member, library, pending.apply_job)
            except sqlite3.Error:
                failures[library] = 'library_locked'
            except (OSError, ValueError):
                failures[library] = 'library_unreadable'
        with closing(workflow.connect(ctx.owner_db)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT review_marking_json,issues_json,counts_json FROM '
                               'review_correction_operations WHERE operation_id=?', (operation_id,)).fetchone()
            if row is None:
                raise sqlite3.OperationalError('correction operation is unavailable')
            previous = json.loads(row[0] or '{}')
            jobs = conn.execute(
                    'SELECT library,state,marked_count FROM analysis_review_pending WHERE operation_id=?',
                    (operation_id,)).fetchall()
            marking = pending.merge_marking_receipt(previous, jobs, failures)
            marking = pending.finalize_marking(conn, operation_id, marking)
            issues = [issue for issue in json.loads(row[1] or '[]') if issue.get('code') != 'library_unavailable']
            issues.extend(corrections._marking_issues(marking))
            counts = json.loads(row[2] or '{}')
            counts['analysis_runs_incomplete'] = bool(marking['unavailable'])
            conn.execute('UPDATE review_correction_operations SET review_marking_json=?,issues_json=?,counts_json=? '
                         'WHERE operation_id=?', (json.dumps(marking), json.dumps(issues), json.dumps(counts), operation_id))

    def _context_version(conn, ctx):
        return corrections.context_version(conn, ctx.info.dir, ctx.owner_db)

    def _preview_cell_values(ctx, runtime):
        """预览的 `metric_changes` 按**读端点同口径**求值（整改 R1 建议 2）。

        团队任务须用 team 投影：属主个人 decisions 与团队结论是两套数，按
        personal 推算会让预览宣布的格与 `GET ?mode=team` 的 `cells` 不一致。
        导入更正与研究归组使用同一个求值器。
        """
        from custom_backend import prisma_task_metrics as metrics_mod
        mode = 'team' if ctx.task_kind == 'team' else 'reviewer'

        def evaluate(simulate):
            return metrics_mod.preview_cell_values(ctx, runtime, mode, simulate)
        return evaluate

    def _require_manage(ctx):
        if ctx.info.degraded:
            raise _error(409, 'task_read_only', {})
        if not ctx.can_manage:
            raise _error(403, 'forbidden', {})

    def _require_study_role(ctx, user):
        """任务级事实命令的**角色门**（不含阶段门；D1-86 从写门拆出）。

        与 :func:`_require_study_write` 用同一个 ``authorize_team_action`` 调用与
        同一份结构化 403 载荷——两处的角色判据因此不可能分叉。

        * 只读/降级任务 → ``409 task_read_only``；
        * 单人/legacy：属主（``ctx.can_manage``）否则 ``403 forbidden``；
        * 团队：须 ``consensus:write`` 裁决角色。
        """
        if ctx.info.degraded:
            raise _error(409, 'task_read_only', {})
        from coscreen import task_collaboration
        if ctx.task_kind == 'team':
            try:
                allowed = task_collaboration.authorize_team_action(
                    ctx.collaboration_db, user['user_id'], 'consensus:write',
                    task_id=ctx.info.task_id)
            except task_collaboration.TeamRoleGateError as exc:
                raise HTTPException(exc.status, {
                    'error_code': exc.code, 'message_key': exc.message_key,
                    'params': exc.params, 'details': str(exc),
                    'message': str(exc)}) from exc
            if not allowed:
                raise _error(403, 'forbidden', {})
        else:
            if not ctx.can_manage:
                raise _error(403, 'forbidden', {})

    def _require_study_write(ctx, user):
        """任务级事实命令的写门（B3b-1 / B3b-2 / D1-45 / D1-47）。

        B3b-2 的 ``set_retrieval``/``set_report_disposition`` 与研究图命令同一道门
        （任务级事实，不是筛选员的个人决定）：

        * 角色门见 :func:`_require_study_role`（降级 409 / 单人属主 / 团队
          ``consensus:write``）；
        * 团队任务还须独立阶段（screen/fulltext/coding）**全部暂停**，否则
          ``409 stage_locked``（契约码；旧端点的 ``stage_paused`` 不动）。

        阶段门是**写**的前提，只留在本函数：details 的读门只取角色门（D1-86）。
        """
        _require_study_role(ctx, user)
        if ctx.task_kind == 'team':
            policy = workflow.settings(ctx.owner_db)
            if any(policy['stages'][stage]['mode'] != 'paused'
                   for stage in ('screen', 'fulltext', 'coding')):
                raise _error(409, 'stage_locked', {})

    # ------------------------------------------------------------------
    # 写窗口
    # ------------------------------------------------------------------
    @contextmanager
    def _write_window(ctx, user, kind):
        """提交写窗口。

        非研究图命令沿用 B2 的 ``write_guard(task,'screen')``（属主 + 筛选职责
        闸门，语义零变）；研究图命令写共享图，团队下须**裁决角色且独立阶段
        全暂停**（``_require_study_write`` 已在提交前校验），但属主/成员都可能
        不是在编筛员——因此用 canonical task 锁包裹，事务内由调用方
        ``BEGIN IMMEDIATE``，不套用筛选职责闸门（否则团队裁决者会被
        ``screening_not_enabled`` 误拒）。事务内重新取 context 以防锁外竞态。
        """
        if kind not in corrections.TASK_FACT_KINDS:
            with runtime.write_guard(ctx.info.task_id, user, 'screen') as fresh:
                yield fresh
            return
        with runtime.lock(ctx.info.task_id):
            fresh = _context(ctx.info.task_id, user)
            _require_study_write(fresh, user)
            # 研究图写属主库：惰性复合布局升级（同 save_study 的 D1-51 的口径），
            # 失败译者结构化 503、绝不退回旧 SQL。
            from coscreen import review_report_links as link_mod
            try:
                with closing(workflow.connect(fresh.owner_db)) as conn:
                    link_mod.ensure_composite(conn, fresh.owner_db)
            except link_mod.ReviewReportsUpgradeError as exc:
                raise HTTPException(503, {
                    'error_code': 'storage_unavailable',
                    'message_key': 'import_review.storage_unavailable',
                    'params': {'reason': exc.code},
                    'retryable': exc.code != link_mod.REASON_LAYOUT_CONFLICT}) from exc
            yield fresh

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    @app.get('/api/tasks/{task_id}/review-corrections/capabilities')
    def capabilities(task_id: str, user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        try:
            task_fact_block = None
            try:
                _require_study_write(ctx, user)
            except HTTPException as exc:
                if exc.status_code not in (403, 409):
                    raise
                task_fact_block = exc.detail.get('error_code') or exc.detail.get('code') or 'forbidden'
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                provenance = review_identity.provenance_summary(conn)
                # 写能力：只对属主/导入管理身份开放，且任务非只读。
                writable = bool(ctx.can_manage and not ctx.info.degraded)
                # 读能力：本函数能走到这里即已通过任务可见性校验。
                readable = True
                read_actions = {name: readable for name in _READ_ACTIONS}
                write_actions = {name: writable for name in _WRITE_ACTIONS}
                # 兼容契约 §1 的单一 ``actions`` 映射：读能力按真实可读性给值，
                # 写能力按权限给值（两侧分开表达，S4）。
                actions = {**read_actions, **write_actions}
                # T1-G / D1-82 §4.5：字段级待核清单（去重的「报告 × 字段」）。
                field_review = review_field_prov.needs_review_summary(conn)
                return {
                    'contract_version': CONTRACT_VERSION,
                    'context_version': _context_version(conn, ctx)['token'],
                    'task_read_only': bool(ctx.info.degraded),
                    'can_manage': bool(ctx.can_manage),
                    'can_write_task_facts': task_fact_block is None,
                    'task_fact_block': task_fact_block,
                    'can_read': readable,
                    'can_write': writable,
                    'split_source_picker': writable,
                    'sample_scope_edit': task_fact_block is None,
                    'actions': actions,
                    'read_actions': read_actions,
                    'write_actions': write_actions,
                    'provenance_status': provenance['status'],
                    'provenance': provenance,
                    'pending_identity_review': conn.execute(
                        "SELECT COUNT(*) FROM workflow_import_occurrences o "
                        "WHERE o.disposition='awaiting_identity_review' AND NOT EXISTS("
                        "SELECT 1 FROM workflow_import_batches b WHERE b.id=o.batch_id "
                        "AND b.import_type='recovery')").fetchone()[0],
                    'fields_needs_review_count': field_review['fields_needs_review_count'],
                    'fields_needs_review': field_review['fields_needs_review'],
                    'fields_needs_review_truncated':
                        field_review['fields_needs_review_truncated'],
                    # 来源未记录的人工补录行所在的报告：产品内补记来源的入口。
                    'source_unrecorded': corrections.unrecorded_recovery_reports(conn),
                }
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    @app.get('/api/tasks/{task_id}/import-batches/{batch_id}/occurrences')
    def occurrences(task_id: str, batch_id: str,
                    file_id: str | None = Query(default=None, max_length=128),
                    disposition: str | None = Query(default=None),
                    q: str | None = Query(default=None, max_length=256),
                    include_metadata: bool = Query(default=False),
                    current_only: bool = Query(default=False),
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
                version = _context_version(conn, ctx)['token']
                filters = {'file_id': file_id, 'disposition': disposition, 'q': q}
                if current_only:
                    filters['current_only'] = True
                after = None
                if cursor:
                    payload = _decode_cursor(cursor)
                    if payload.get('v') != version or payload.get('b') != batch_id:
                        raise _error(409, 'stale_cursor', {'context_version': version})
                    if payload.get('f') != filters:
                        raise _error(409, 'stale_cursor', {'context_version': version,
                                                          'reason': 'filter_changed'})
                    after = _occurrence_after(payload)
                items = review_identity.occurrence_rows(
                    conn, batch_id, file_id=file_id, disposition=disposition, q=q,
                    limit=limit, after=after, current_only=current_only, include_metadata=include_metadata)
                more = len(items) > 0 and _has_more(conn, batch_id, items[-1], file_id,
                                                    disposition, q, current_only=current_only)
                next_cursor = None
                if more:
                    last = items[-1]
                    next_cursor = _encode_cursor({
                        'b': batch_id, 'v': version,
                        'f': filters,
                        'fi': last['_file_index'], 'ri': last['row_index'],
                        'oc': last['occurrence_id'],
                    })
                for item in items:
                    item.pop('_file_index', None)
                return {'context_version': version, 'items': items,
                        'next_cursor': next_cursor}
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    @app.get('/api/tasks/{task_id}/review-corrections/reports/{report_id}/split-sources')
    def split_sources(task_id: str, report_id: str,
                      limit: int = Query(default=50, ge=1, le=100),
                      cursor: str | None = Query(default=None),
                      user: dict = Depends(require_user)):
        """List eligible citation occurrences for a report and pending manual recoveries."""
        ctx = _context(task_id, user)
        _require_manage(ctx)
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                version = _context_version(conn, ctx)['token']
                after = ''
                if cursor:
                    payload = _decode_cursor(cursor)
                    if payload.get('v') != version or payload.get('r') != report_id:
                        raise _error(409, 'stale_cursor', {'context_version': version})
                    after = payload.get('o')
                    if not isinstance(after, str):
                        raise _error(422, 'invalid_command', {'field': 'cursor'})
                page = corrections.split_source_page(conn, report_id, after=after, limit=limit)
                next_id = page.pop('next_id')
                return {**page, 'context_version': version, 'next_cursor': (
                    _encode_cursor({'v': version, 'r': report_id, 'o': next_id}) if next_id else None)}
        except corrections.CommandError as exc:
            raise _error(exc.status, exc.code, exc.params) from exc
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    # ------------------------------------------------------------------
    # 预览
    # ------------------------------------------------------------------
    @app.post('/api/tasks/{task_id}/review-corrections/preview')
    def preview(task_id: str, body: CommandBody, user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        # 权限先于形状校验：未授权调用方拿 403/409，不泄露实体校验细节。
        if body.kind in corrections.TASK_FACT_KINDS:
            _require_study_write(ctx, user)
        else:
            _require_manage(ctx)
        try:
            command = corrections.normalize_command(body.model_dump())
        except corrections.CommandError as exc:
            raise _error(exc.status, exc.code, exc.params) from exc
        if command['kind'] in corrections.TASK_FACT_KINDS:
            # 预览前先做惰性复合布局升级：升级会改变库布局与摘要，若拖到提交
            # 才升级，旧预览的 context_version 会因升级本身被判 stale（自锁）。
            from coscreen import review_report_links as link_mod
            try:
                with closing(workflow.connect(ctx.owner_db)) as uconn:
                    link_mod.ensure_composite(uconn, ctx.owner_db)
            except link_mod.ReviewReportsUpgradeError as exc:
                raise HTTPException(503, {
                    'error_code': 'storage_unavailable',
                    'message_key': 'import_review.storage_unavailable',
                    'params': {'reason': exc.code},
                    'retryable': exc.code != link_mod.REASON_LAYOUT_CONFLICT}) from exc
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                initial = _context_version(conn, ctx) if command['kind'] == 'split_report' else None
                try:
                    plan = corrections.plan(
                        conn, command, task_dir=ctx.info.dir,
                        history_path=_history_path(ctx),
                        cell_values=_preview_cell_values(ctx, runtime))
                except corrections.CommandError as exc:
                    raise _error(exc.status, exc.code, exc.params) from exc
                version = _context_version(conn, ctx)
                if initial is not None and initial['token'] != version['token']:
                    raise _error(409, 'stale_preview', {'context_version': version['token']})
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc
        preview_id = 'p-' + corrections.uuid.uuid4().hex[:20]
        expires = datetime.now(timezone.utc) + timedelta(seconds=corrections.PREVIEW_TTL_SECONDS)
        details = list(plan.get('details') or [])
        effects = list(plan.get('effects') or [])
        # 大批范围只回少量例项（契约 §2）；完整 effects 经详情分页读取。
        non_field: list[tuple[str, str, str, str]] = []
        field_rows: list[tuple[str, str, str, str]] = []
        for effect in effects:
            row = (effect['object_kind'], effect['object_id'], effect['effect'],
                   effect.get('label') or '')
            (field_rows if effect['object_kind'] == 'field' else non_field).append(row)
        for detail in details:
            row = (detail['object_kind'], detail['object_id'],
                   detail['effect'], detail.get('label') or '')
            (field_rows if detail['object_kind'] == 'field' else non_field).append(row)
        # 撤回和恢复的报告、来源及字段明细均由已入库记录生成。每条来源
        # 还可能对应一条报告，不能用选择器的 ID 数量限制截断分页。
        if command['kind'] in ('withdraw', 'restore'):
            stored = non_field + field_rows
        else:
            stored = (non_field[:corrections.MAX_SCOPE]
                      + field_rows[:corrections.FIELD_DETAILS_LIMIT])
        field_changes = [dict(item) for item in (plan.get('field_changes') or [])]
        with closing(workflow.connect(ctx.owner_db)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            # T1-G / D1-82 §4.5：逐字段计划必须持久化到这次预览上（提交时照
            # 原样执行 + 保险丝复核），否则提交重算出的新计划会把「预览后改过
            # 的字段」静默按新值落库。
            corrections._ensure_preview_columns(conn)
            conn.execute(
                '''INSERT INTO review_correction_previews(preview_id,task_id,actor_id,kind,
                    command_json,request_sha256,context_version,base_version,
                    base_catalog_revision,expires_at,can_commit,issues_json,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (preview_id, str(ctx.info.task_id), str(user['user_id']), command['kind'],
                 json.dumps(command, ensure_ascii=False, sort_keys=True),
                 corrections.canonical_request(command), version['token'],
                 version['version'], version['catalog_revision'],
                 expires.isoformat(), int(bool(plan['can_commit'])),
                 json.dumps(plan.get('issues') or [], ensure_ascii=False),
                 corrections.now()))
            conn.execute('UPDATE review_correction_previews SET field_changes_json=? '
                         'WHERE preview_id=?',
                         (json.dumps(field_changes, ensure_ascii=False), preview_id))
            if plan.get('purge_plan'):
                # 永久清理对每份原件的处置与引用指纹：提交事务里逐文件重验。
                conn.execute('UPDATE review_correction_previews SET purge_plan_json=? '
                             'WHERE preview_id=?',
                             (json.dumps(plan['purge_plan'], ensure_ascii=False), preview_id))
            conn.executemany(
                'INSERT INTO review_correction_preview_details(preview_id,seq,object_kind,'
                'object_id,effect,label) VALUES(?,?,?,?,?,?)',
                [(preview_id, seq, kind, object_id, effect, label)
                 for seq, (kind, object_id, effect, label) in enumerate(stored, 1)])
        # N-P2：响应只内联前 50 条例项——只要**还有任何行**（无论是否超过存储
        # 上限），都必须给 details_next_cursor，前端不必盲调详情试探。
        total_rows = len(non_field) + len(field_rows)
        next_cursor = None
        if total_rows > 50:
            next_cursor = _encode_cursor({'p': preview_id, 'v': version['token'],
                                          'n': 50})
        return {
            'preview_id': preview_id,
            'context_version': version['token'],
            'expires_at': expires.isoformat(),
            'can_commit': bool(plan['can_commit']),
            'kind': command['kind'],
            'counts': plan.get('counts') or {},
            'effects': [{'object_kind': kind, 'object_id': object_id,
                         'effect': effect, 'label': label}
                        for kind, object_id, effect, label in stored[:50]],
            # 整改 R2 第 III 部分：``None`` = 无权读团队数字（不可用），如实给
            # ``null``；``[]`` = 确无变化（两者不得混淆）。
            'metric_changes': plan.get('metric_changes'),
            'issues': plan.get('issues') or [],
            'details_next_cursor': next_cursor,
            'details_total': total_rows,
            'details_truncated': total_rows > len(stored),
        }

    @app.get('/api/tasks/{task_id}/review-corrections/preview/{preview_id}/details')
    def preview_details(task_id: str, preview_id: str,
                        limit: int = Query(default=50, ge=1, le=100),
                        cursor: str | None = Query(default=None),
                        user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        # O-1（INT-D 收尾 R1）：降级任务 -> 409 先于取预览行，**对所有调用者**生效
        # （含读别人 / 不存在的预览）——恢复修前「降级任务一律先 409」的旧口径。
        if ctx.info.degraded:
            raise _error(409, 'task_read_only', {})
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                row = conn.execute(
                    'SELECT * FROM review_correction_previews WHERE preview_id=? AND task_id=?',
                    (preview_id, str(ctx.info.task_id))).fetchone()
                # D1-86：details 的读门 = 该预览所属命令的**角色门**，不含阶段门。
                # 先取预览行（不存在的预览对属主 404、对非属主 403——与修改前一致，
                # 不区分「不存在」与「不是作者」）。
                if row is None or str(row['actor_id']) != str(user['user_id']):
                    if ctx.can_manage:
                        raise _error(404, 'not_found', {'preview_id': preview_id})
                    raise _error(403, 'forbidden', {})
                # 是本作者的预览：降级任务 409；研究图 / 报告状态类在团队任务走
                # 与写门同一个角色判据（``consensus:write``）；其它 kind 仍须属主。
                if row['kind'] in corrections.TASK_FACT_KINDS:
                    _require_study_role(ctx, user)
                else:
                    _require_manage(ctx)
                _expired(row)
                after = 0
                if cursor:
                    payload = _decode_cursor(cursor)
                    if payload.get('p') != preview_id or payload.get('v') != row['context_version']:
                        raise _error(409, 'stale_cursor',
                                     {'context_version': row['context_version']})
                    try:
                        after = int(payload['n'])
                    except (KeyError, TypeError, ValueError) as exc:
                        raise _error(422, 'invalid_command',
                                     {'field': 'cursor'}) from exc
                items = [dict(item) for item in conn.execute(
                    '''SELECT seq,object_kind,object_id,effect,label
                       FROM review_correction_preview_details WHERE preview_id=? AND seq>?
                       ORDER BY seq LIMIT ?''', (preview_id, after, limit + 1))]
                more = len(items) > limit
                items = items[:limit]
                next_cursor = None
                if more:
                    next_cursor = _encode_cursor({'p': preview_id,
                                                  'v': row['context_version'],
                                                  'n': items[-1]['seq']})
                return {'preview_id': preview_id,
                        'context_version': row['context_version'],
                        'items': items, 'next_cursor': next_cursor}
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    # ------------------------------------------------------------------
    # 提交
    # ------------------------------------------------------------------
    @app.post('/api/tasks/{task_id}/review-corrections/commit')
    def commit(task_id: str, body: CommitBody, response: Response,
               idempotency_key: str | None = Header(default=None, alias='Idempotency-Key',
                                                    max_length=200),
               user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        command, preview_row = _load_preview(ctx, body, user)
        if command['kind'] in corrections.TASK_FACT_KINDS:
            _require_study_write(ctx, user)
        else:
            _require_manage(ctx)
        if not idempotency_key:
            raise _error(422, 'invalid_command', {'field': 'Idempotency-Key'})
        request_sha = preview_row['request_sha256']
        # 幂等：同主体、同任务、同键 → 同一规范请求返回既有回执。先于过期
        # 判定（断线重试不因预览已过期而拿不到原回执）。
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            existing = corrections.operation_by_key(conn, str(user['user_id']), idempotency_key)
        if existing is not None:
            if str(existing['task_id']) != str(ctx.info.task_id):
                raise _error(409, 'idempotency_conflict', {})
            if existing['request_sha256'] != request_sha:
                raise _error(409, 'idempotency_conflict', {})
            return _receipt_response(existing, response, ctx)
        if preview_row['operation_id']:
            # 该预览已用于另一条命令：任何新键都必须重新预览。
            raise _error(409, 'stale_preview',
                         {'context_version': preview_row['context_version']})
        _expired(preview_row)
        if not preview_row['can_commit']:
            issues = json.loads(preview_row['issues_json'] or '[]')
            raise _error(409, 'dependencies_changed', {'issues': issues})
        base_version = int(preview_row['base_version'])
        try:
            with _write_window(ctx, user, command['kind']) as fresh:
                with closing(workflow.connect(fresh.owner_db)) as conn, conn:
                    conn.execute('BEGIN IMMEDIATE')
                    # T1-G / D1-82 §4.5 保险丝先于版本比对：字段被改过时
                    # articles 的触发器也让 context_version 变了，先比版本只会
                    # 报笼统的 stale_preview。契约要求 machine-readable 的
                    # field_changed_since_preview，所以先取预览时的字段计划并
                    # 逐行核对前值（只有撤回 / 替换类命令有计划）。
                    corrections._ensure_preview_columns(conn)
                    planned = conn.execute(
                        'SELECT field_changes_json,purge_plan_json FROM review_correction_previews '
                        'WHERE preview_id=?', (body.preview_id,)).fetchone()
                    stored_changes = json.loads(planned[0] or '[]') if planned else []
                    previewed_purge = (json.loads(planned[1] or 'null')
                                       if planned else None) or None
                    if stored_changes:
                        try:
                            corrections.check_field_fuse(conn, stored_changes)
                        except corrections.CommandError as exc:
                            raise _error(exc.status, exc.code, exc.params) from exc
                    current = _context_version(conn, fresh)
                    if current['token'] != body.context_version or \
                            current['token'] != preview_row['context_version']:
                        raise _error(409, 'stale_preview',
                                     {'context_version': current['token']})
                    try:
                        # 提交路径不注入 cell_values：本次调用只复核 can_commit，
                        # 回执不返回 metric_changes；在写事务内再开读连接求格值
                        # 有锁争用风险，且没有消费者。
                        plan = corrections.plan(conn, command, task_dir=fresh.info.dir,
                                                history_path=_history_path(fresh))
                    except corrections.CommandError as exc:
                        raise _error(exc.status, exc.code, exc.params) from exc
                    if not plan['can_commit']:
                        raise _error(409, 'dependencies_changed',
                                     {'issues': plan.get('issues') or []})
                    # T1-G / D1-82 §4.5：字段层**用预览时落库的计划**，不用本次
                    # 重算的结果。重算只用于其它对象面（依赖/归档）的可用性判断。
                    plan = dict(plan)
                    plan['field_changes'] = stored_changes
                    plan['previewed_purge_plan'] = previewed_purge
                    operation_id, receipt = corrections.execute(
                        conn, command, plan, task_id=str(fresh.info.task_id),
                        actor_id=str(user['user_id']), owner_db=fresh.owner_db,
                        history_path=_history_path(fresh),
                        idempotency_key=idempotency_key,
                        request_sha256=request_sha,
                        context=current['token'])
                    runtime.bump_version(conn, expected_version=base_version, ctx=fresh)
                    workflow.bump_catalog_revision(fresh.owner_db, conn=conn)
                    # 预览保留到过期（同键重放要能复用同一规范请求），并记下
                    # 本次操作以便区分「同一命令重放」与「拿旧预览另起命令」。
                    conn.execute('UPDATE review_correction_previews SET operation_id=? '
                                 'WHERE preview_id=?', (operation_id, body.preview_id))
                if command['kind'] in corrections._MARKING_KINDS:
                    _finish_run_marking(ctx, operation_id)
                    with closing(workflow.connect(ctx.owner_db, read_only=True)) as refreshed:
                        receipt = corrections.receipt_payload(refreshed.execute(
                            'SELECT * FROM review_correction_operations WHERE operation_id=?',
                            (operation_id,)).fetchone())
                receipt = _finish_cleanup(ctx, operation_id, receipt, response)
                runtime.notify(fresh, 'review-correction-' + command['kind'])
                return receipt
        except HTTPException as exc:
            if isinstance(exc.detail, dict) and exc.detail.get('code') == 'workflow_version_conflict':
                raise _error(409, 'stale_preview',
                             {'context_version': body.context_version}) from exc
            raise
        except corrections.CommandError as exc:
            raise _error(exc.status, exc.code, exc.params) from exc
        except sqlite3.IntegrityError as exc:
            # 同键并发抢占（单进程锁外极小窗口）：按幂等冲突如实拒绝，不重做。
            raise _error(409, 'idempotency_conflict', {}) from exc
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    # ------------------------------------------------------------------
    # 运行复核确认（B3b-1）：requires_review → current
    # ------------------------------------------------------------------
    @app.post('/api/tasks/{task_id}/review-corrections/runs/{run_id}/review',
              responses={409: {'description': 'The run has unresolved review marking.'},
                         503: {'description': 'Review state is unavailable.'}})
    def confirm_run_review(task_id: str, run_id: str, body: RunReviewBody,
                           idempotency_key: str | None = Header(
                               default=None, alias='Idempotency-Key', max_length=200),
                           user: dict = Depends(require_user)):
        """人工确认某次分析运行「仍然有效」，状态回到 ``current``（D1-47）。

        重算走既有计算入口（新运行），本端点**不**重算、不改旧运行——
        只写运行所在库的 ``analysis_run_review_status``（记 cleared_by/cleared_at）。

        S-2：``Idempotency-Key`` 参与幂等。在 ``review_correction_operations`` 记
        一条 ``run_review`` 操作（任务+主体+键），同键重放走 ``operation_by_key``
        返回**首次**回执（``cleared_at`` 不被刷新）；不同键重复确认对已 ``current``
        的运行是幂等空操作——状态与 ``cleared_at`` 均不改，仅追加审计操作行。

        D1-87：运行先查**调用者自己的库**（``ctx.actor_db``），再查属主库。
        命中自己的库即放行（团队成员确认自己的私有运行；降级任务仍 409）；
        只命中属主库（成员确认共享运行）须 ``can_manage``，否则 403；都未命中
        属主 404、非属主 403。成员确认自己库里的运行时**只**写该库的
        ``analysis_run_review_status``，不往属主库写任何东西（也不迁移成员库），
        重复确认按同一状态行幂等（``cleared_at`` 不变）；属主路径逐字节不变。
        """
        if body.verdict != 'still_valid':
            raise _error(422, 'invalid_command', {'field': 'verdict'})
        if not idempotency_key:
            raise _error(422, 'invalid_command', {'field': 'Idempotency-Key'})
        ctx = _context(task_id, user)
        if ctx.info.degraded:
            raise _error(409, 'task_read_only', {})
        note = (body.note or '').strip() or '人工确认（未附说明）'
        actor_id = str(user['user_id'])
        request = {'run_id': run_id, 'verdict': body.verdict, 'note': note}
        if body.expected_marked_at is not None:
            request['expected_marked_at'] = body.expected_marked_at
        request_sha = corrections.canonical_request(request)

        def check_marker(previous):
            if body.expected_marked_at is not None and (
                previous is None or previous['marked_at'] != body.expected_marked_at
            ):
                raise _error(409, 'stale_preview', {'run_id': run_id})

        if not ctx.can_manage:
            # D1-87 成员路径：只处理调用者自己库里的运行（共享运行在属主库 → 403）。
            actor_db = Path(ctx.actor_db)

            def _has_run(path: Path) -> bool:
                if not path.is_file():
                    return False
                with closing(workflow.connect(path, read_only=True)) as probe:
                    if not workflow.has_table(probe, 'analysis_runs') or not \
                            workflow.has_table(probe, 'analysis_run_review_status'):
                        return False
                    return probe.execute('SELECT 1 FROM analysis_runs WHERE run_id=?',
                                         (run_id,)).fetchone() is not None

            try:
                if not _has_run(actor_db):
                    # 未命中自己的库：共享运行（只命中属主库）与完全不存在的运行
                    # 对成员同一条 403（与修改前一致，不泄露存在性）。
                    raise _error(403, 'forbidden', {})
                cleared_at = corrections.now()
                with _review_write_connection(ctx, actor_db, run_id) as conn:
                    previous = conn.execute(
                        'SELECT status,reason,cleared_at,cleared_by,marked_at FROM '
                        'analysis_run_review_status WHERE run_id=?',
                        (run_id,)).fetchone()
                    check_marker(previous)
                    already_current = (previous is not None
                                       and previous[0] == 'current'
                                       and (previous[2] or '') != '')
                    previous_reason = (previous[1] if previous else '') or ''
                    if already_current:
                        # 不同键重复确认：幂等空操作——不刷新 cleared_at/cleared_by。
                        cleared_at = previous[2]
                        cleared_by = (previous[3] or '') or actor_id
                    else:
                        cleared_by = actor_id
                        conn.execute(
                            '''INSERT INTO analysis_run_review_status(
                                 run_id,status,marked_at,reason,cleared_at,cleared_by,
                                 operation_id)
                               VALUES(?, 'current', '', '', ?, ?, '')
                               ON CONFLICT(run_id) DO UPDATE SET
                                 status='current', cleared_at=excluded.cleared_at,
                                 cleared_by=excluded.cleared_by''',
                            (run_id, cleared_at, cleared_by))
                # 成员路径不写属主库（也不迁移成员库）：回执形状与属主路径相同。
                return {
                    'run_id': run_id,
                    'review_status': 'current',
                    'cleared_at': cleared_at,
                    'cleared_by': cleared_by,
                    'note': note,
                    'previous_reason': previous_reason,
                }
            except sqlite3.DatabaseError as exc:
                raise _storage_error(exc) from exc
        # 幂等重放：同主体 + 同任务 + 同键 + 同规范请求 → 返回首次回执。
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            existing = corrections.operation_by_key(conn, actor_id, idempotency_key)
        if existing is not None:
            keys = existing.keys()
            if (str(existing['task_id']) != str(ctx.info.task_id)
                    or str(existing['kind']) != 'run_review'
                    or existing['request_sha256'] != request_sha):
                raise _error(409, 'idempotency_conflict', {})
            stored = json.loads(
                (existing['result_json'] if 'result_json' in keys else '{}') or '{}')
            return stored or {'run_id': run_id, 'review_status': 'current'}
        # 运行所在库按 owner/actor 两个候选查（共享运行在属主库的筛选库；成员
        # 私有运行在成员自己的库）。命中即处理，找不到 → 404。
        candidates = []
        for path in (ctx.owner_db, ctx.actor_db):
            if path is not None and Path(path) not in candidates:
                candidates.append(Path(path))
        try:
            for path in candidates:
                if not path.is_file():
                    continue
                with closing(workflow.connect(path, read_only=True)) as probe:
                    if not workflow.has_table(probe, 'analysis_runs') or not \
                            workflow.has_table(probe, 'analysis_run_review_status'):
                        continue
                    if probe.execute('SELECT 1 FROM analysis_runs WHERE run_id=?',
                                     (run_id,)).fetchone() is None:
                        continue
                cleared_at = corrections.now()
                with _review_write_connection(ctx, path, run_id) as conn:
                    previous = conn.execute(
                        'SELECT status,reason,cleared_at,marked_at FROM analysis_run_review_status '
                        'WHERE run_id=?', (run_id,)).fetchone()
                    check_marker(previous)
                    already_current = (previous is not None
                                       and previous[0] == 'current'
                                       and (previous[2] or '') != '')
                    previous_reason = (previous[1] if previous else '') or ''
                    if already_current:
                        # 不同键重复确认：幂等空操作——不刷新 cleared_at。
                        cleared_at = previous[2]
                    else:
                        conn.execute(
                            '''INSERT INTO analysis_run_review_status(
                                 run_id,status,marked_at,reason,cleared_at,cleared_by,
                                 operation_id)
                               VALUES(?, 'current', '', '', ?, ?, '')
                               ON CONFLICT(run_id) DO UPDATE SET
                                 status='current', cleared_at=excluded.cleared_at,
                                 cleared_by=excluded.cleared_by''',
                            (run_id, cleared_at, actor_id))
                receipt = {
                    'run_id': run_id,
                    'review_status': 'current',
                    'cleared_at': cleared_at,
                    'cleared_by': actor_id,
                    'note': note,
                    'previous_reason': previous_reason,
                }
                # 审计操作行（幂等键落库，供后续同键重放）。
                with closing(workflow.connect(ctx.owner_db)) as occ, occ:
                    occ.execute('BEGIN IMMEDIATE')
                    corrections.record_run_review_operation(
                        occ, task_id=str(ctx.info.task_id), actor_id=actor_id,
                        idempotency_key=idempotency_key, request_sha256=request_sha,
                        context=corrections.now(), run_id=run_id, receipt=receipt)
                return receipt
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc
        raise _error(404, 'not_found', {'run_id': run_id})

    # ------------------------------------------------------------------
    # 命令历史 / 清理重试
    # ------------------------------------------------------------------
    @app.get('/api/tasks/{task_id}/review-corrections/operations')
    def operations(task_id: str, batch_id: str | None = Query(default=None, max_length=128),
                   file_id: str | None = Query(default=None, max_length=128),
                   kind: str | None = Query(default=None, max_length=32),
                   limit: int = Query(default=50, ge=1, le=100),
                   cursor: str | None = Query(default=None),
                   user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        if kind is not None and kind not in corrections.KINDS:
            raise _error(422, 'invalid_command', {'field': 'kind'})
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                if file_id is not None:
                    meta = conn.execute(
                        'SELECT batch_id FROM workflow_import_file_meta WHERE file_id=?',
                        (file_id,)).fetchone()
                    if meta is None:
                        raise _error(404, 'not_found', {'file_id': file_id})
                    batch_id = meta[0]
                version = _context_version(conn, ctx)['token']
                after = None
                if cursor:
                    payload = _decode_cursor(cursor)
                    expected = {'batch_id': batch_id, 'kind': kind}
                    if payload.get('v') != version or payload.get('f') != expected:
                        raise _error(409, 'stale_cursor', {'context_version': version})
                    after = _cursor_after(payload)
                rows = conn.execute(
                    '''SELECT * FROM review_correction_operations
                       WHERE task_id=? AND (? IS NULL OR actor_id=?)
                         AND (? IS NULL OR kind=?)
                         AND (? IS NULL OR affected_batch_ids_json LIKE ?)
                         AND (? IS NULL OR (created_at,operation_id) < (?,?))
                       ORDER BY created_at DESC,operation_id DESC LIMIT ?''',
                    (str(ctx.info.task_id),
                     None if ctx.can_manage else str(user['user_id']),
                     None if ctx.can_manage else str(user['user_id']),
                     kind, kind,
                     batch_id, None if batch_id is None else '%"' + batch_id + '"%',
                     None if after is None else after[0],
                     after[0] if after else None,
                     after[1] if after else None,
                     limit + 1)).fetchall()
                more = len(rows) > limit
                rows = rows[:limit]
                states = corrections.restore_states(conn, rows)
                items = [_present_operation(conn, row, states[row['operation_id']])
                         for row in rows]
                next_cursor = None
                if more:
                    last = rows[-1]
                    next_cursor = _encode_cursor({
                        'v': version, 'f': {'batch_id': batch_id, 'kind': kind},
                        'c': last['created_at'], 'o': last['operation_id']})
                return {'items': items, 'next_cursor': next_cursor}
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    @app.get('/api/tasks/{task_id}/review-corrections/operations/{operation_id}')
    def operation_detail(task_id: str, operation_id: str, user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                row = conn.execute(
                    'SELECT * FROM review_correction_operations WHERE operation_id=? AND task_id=?',
                    (operation_id, str(ctx.info.task_id))).fetchone()
                if row is None:
                    raise _error(404, 'not_found', {'operation_id': operation_id})
                if not ctx.can_manage and str(row['actor_id']) != str(user['user_id']):
                    raise _error(404, 'not_found', {'operation_id': operation_id})
                return _present_operation(conn, row)
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    @app.post('/api/tasks/{task_id}/review-corrections/operations/{operation_id}/retry-cleanup')
    def retry_cleanup(task_id: str, operation_id: str, response: Response,
                      user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        _require_manage(ctx)
        try:
            with closing(workflow.connect(ctx.owner_db)) as conn, conn:
                conn.execute('BEGIN IMMEDIATE')
                row = conn.execute(
                    'SELECT * FROM review_correction_operations WHERE operation_id=? AND task_id=?',
                    (operation_id, str(ctx.info.task_id))).fetchone()
                if row is None:
                    raise _error(404, 'not_found', {'operation_id': operation_id})
                # 重验引用（不重做业务更正）：清理目标仍被占用 → 409 purge_blocked。
                blocked = _revalidate_cleanup(conn, operation_id)
                if blocked:
                    raise _error(409, 'purge_blocked', {
                        'targets': [item['target'] for item in blocked],
                        'in_use': {item['target']: item['in_use'] for item in blocked
                                   if item['in_use']}})
                receipt = corrections.update_operation_cleanup(conn, operation_id, {})
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc
        return _finish_cleanup(ctx, operation_id, receipt, response)

    # ------------------------------------------------------------------
    # 人工补录暂存题录
    # ------------------------------------------------------------------
    @app.post('/api/tasks/{task_id}/review-corrections/recovery-occurrences')
    def recovery_occurrences(task_id: str, body: RecoveryBody,
                             idempotency_key: str | None = Header(default=None, alias='Idempotency-Key',
                                                                  max_length=200),
                             user: dict = Depends(require_user)):
        ctx = _context(task_id, user)
        _require_manage(ctx)
        if not idempotency_key:
            raise _error(422, 'invalid_command', {'field': 'Idempotency-Key'})
        payload = {'report_id': body.report_id, 'title': body.title,
                   'authors': body.authors, 'year': body.year,
                   'item_type': body.item_type, 'doi': body.doi,
                   'basis': body.basis}
        # 不带来源的旧请求：规范请求与从前逐字节相同。
        if body.source_id:
            payload['source_id'] = body.source_id
        request_sha = corrections.canonical_request(payload)
        try:
            with runtime.write_guard(task_id, user, 'screen') as fresh:
                with closing(workflow.connect(fresh.owner_db)) as conn, conn:
                    conn.execute('BEGIN IMMEDIATE')
                    key_row = conn.execute(
                        'SELECT 1 FROM articles WHERE zotero_key=? AND is_duplicate_of IS NULL',
                        (body.report_id,)).fetchone()
                    if key_row is None:
                        raise _error(404, 'not_found', {'report_id': body.report_id})
                    if body.source_id:
                        # 与 /import 同一集合：来源必须属于本任务的来源表（含保留
                        # 占位）；其他任务的来源、无权来源都不在其中。
                        known = {row[0] for row in conn.execute('SELECT id FROM workflow_sources')}
                        if body.source_id not in known:
                            raise _error(400, 'unknown_source', {'field': 'source_id'})
                    existing = conn.execute(
                        '''SELECT request_sha256,occurrence_id,batch_id
                           FROM review_correction_recovery_keys
                           WHERE task_id=? AND actor_id=? AND idempotency_key=?''',
                        (str(fresh.info.task_id), str(user['user_id']),
                         idempotency_key)).fetchone()
                    if existing is not None:
                        if existing['request_sha256'] != request_sha:
                            raise _error(409, 'idempotency_conflict', {})
                        version = _context_version(conn, fresh)['token']
                        return {'occurrence_id': existing['occurrence_id'],
                                'batch_id': existing['batch_id'],
                                'context_version': version}
                    created = corrections.recovery_occurrence(
                        conn, actor_id=str(user['user_id']), report_id=body.report_id,
                        title=body.title, authors=body.authors, year=body.year,
                        item_type=body.item_type, doi=body.doi, basis=body.basis,
                        source_id=body.source_id)
                    conn.execute(
                        '''INSERT INTO review_correction_recovery_keys(
                            task_id,actor_id,idempotency_key,request_sha256,occurrence_id,
                            batch_id,created_at) VALUES(?,?,?,?,?,?,?)''',
                        (str(fresh.info.task_id), str(user['user_id']), idempotency_key,
                         request_sha, created['occurrence_id'], created['batch_id'],
                         corrections.now()))
                    version = _context_version(conn, fresh)['token']
                    workflow.bump_catalog_revision(fresh.owner_db, conn=conn)
                return {'occurrence_id': created['occurrence_id'],
                        'batch_id': created['batch_id'],
                        'context_version': version}
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _load_preview(ctx, body, user):
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                row = conn.execute(
                    'SELECT * FROM review_correction_previews WHERE preview_id=? AND task_id=?',
                    (body.preview_id, str(ctx.info.task_id))).fetchone()
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc
        if row is None or str(row['actor_id']) != str(user['user_id']):
            raise _error(404, 'not_found', {'preview_id': body.preview_id})
        if row['context_version'] != body.context_version:
            raise _error(409, 'stale_preview',
                         {'context_version': row['context_version']})
        command = json.loads(row['command_json'])
        return command, row

    def _expired(row):
        try:
            expires = datetime.fromisoformat(row['expires_at'])
        except (TypeError, ValueError):
            raise _error(409, 'preview_expired', {})
        if expires <= datetime.now(timezone.utc):
            raise _error(409, 'preview_expired', {})

    def _finish_cleanup(ctx, operation_id, receipt, response):
        """提交后同步执行文件清理（无后台线程）；失败如实入队。"""
        status = 'completed'
        try:
            with closing(workflow.connect(ctx.owner_db)) as conn, conn:
                conn.execute('BEGIN IMMEDIATE')
                outcome = corrections.run_cleanup(
                    conn, operation_id, history_path=_history_path(ctx),
                    owner_db=ctx.owner_db)
                status = outcome['status']
                if outcome['targets']:
                    receipt = dict(receipt)
                    receipt['status'] = status
                    receipt['cleanup_targets'] = outcome['targets']
        except sqlite3.OperationalError:
            # 清理库忙/不可写：命令已提交，如实报待处理；重试端点推进。
            status = 'cleanup_pending'
            receipt = dict(receipt, status='cleanup_pending')
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc
        if status == 'cleanup_pending':
            response.status_code = 202
        elif status == 'cleanup_failed':
            receipt = dict(receipt, status='cleanup_failed')
        else:
            receipt = dict(receipt, status='completed')
        return receipt

    def _receipt_response(row, response, ctx):
        try:
            if row['kind'] in corrections._MARKING_KINDS:
                _finish_run_marking(ctx, row['operation_id'])
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                row = conn.execute('SELECT * FROM review_correction_operations WHERE operation_id=?',
                                   (row['operation_id'],)).fetchone()
                receipt = _present_operation(conn, row)
        except sqlite3.DatabaseError as exc:
            raise _storage_error(exc) from exc
        if receipt['status'] == 'cleanup_pending':
            response.status_code = 202
        return receipt

    def _present_operation(conn, row, state=None):
        receipt = corrections.receipt_payload(row)
        # 可恢复性从最新操作与当前状态派生（写入时的快照会随后续恢复/再撤回失效）。
        state = state or corrections.restore_states(conn, [row])[row['operation_id']]
        receipt['restore_available'] = state['restore_available']
        receipt['restore_conflicts'] = state['restore_conflicts']
        pending = conn.execute(
            "SELECT COUNT(*) FROM review_correction_purge_queue WHERE operation_id=? "
            "AND state IN ('pending','failed')", (row['operation_id'],)).fetchone()[0]
        if pending and receipt['status'] == 'completed':
            # 重启/中断后如实显示待处理（不假装已完成）。
            receipt['status'] = 'cleanup_pending'
            receipt['cleanup_targets'] = [target['target_kind'] + ':' + target['target_id']
                                          for target in conn.execute(
                "SELECT target_kind,target_id FROM review_correction_purge_queue "
                "WHERE operation_id=? AND state IN ('pending','failed') ORDER BY seq",
                (row['operation_id'],))]
        return receipt

    def _revalidate_cleanup(conn, operation_id):
        """清理前重验引用（D1-39：同摘要不阻断）。

        返回受阻目标 ``[{target, reason, in_use}]``：历史行已定位不到，或
        永久清理的原件此刻仍被在用行引用（与清理执行同一判据）。
        """
        blocked = []
        row = conn.execute('SELECT kind FROM review_correction_operations WHERE operation_id=?',
                           (operation_id,)).fetchone()
        guarded = row is not None and row[0] == 'purge_withdrawn'
        for target in conn.execute(
                "SELECT target_kind,target_id FROM review_correction_purge_queue "
                "WHERE operation_id=? AND state IN ('pending','failed') ORDER BY seq",
                (operation_id,)):
            if target['target_kind'] != 'history_blob':
                continue
            history_id, file_index = target['target_id'].split(':', 1)
            row = conn.execute(
                'SELECT f.batch_id,f.file_index FROM workflow_import_files f '
                'JOIN workflow_import_batches b ON b.id=f.batch_id '
                'WHERE b.history_id=? AND f.file_index=?',
                (history_id, int(file_index))).fetchone()
            if row is None:
                blocked.append({'target': target['target_id'], 'reason': 'history_missing',
                                'in_use': 0})
            elif guarded:
                in_use = corrections.history_blob_in_use(conn, history_id, int(file_index))
                if in_use:
                    blocked.append({'target': target['target_id'], 'reason': 'shared_original',
                                    'in_use': in_use})
        return blocked


def corrections_history_path(task_dir) -> str:
    """独立原件库路径（与 main._import_history_db 同口径）。"""
    from pathlib import Path
    return str(Path(task_dir) / 'import_history.sqlite3')


def _has_more(conn, batch_id, last_item, file_id, disposition, q, *, current_only=False) -> bool:
    rows = review_identity.occurrence_rows(
        conn, batch_id, file_id=file_id, disposition=disposition, q=q,
        limit=1, current_only=current_only, after=[last_item['_file_index'], last_item['row_index'],
                        last_item['occurrence_id']])
    return bool(rows)
