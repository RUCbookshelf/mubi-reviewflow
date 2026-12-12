"""Optional task metrics adapter; the manual PRISMA generator stays independent.

P22（C11）：team 模式的 metrics/records 追加「当前团队投影」分支——经
``custom_backend.team_current_results.current_team_projection``（受保护按键
只读 scope + 统一 keyed views：每键 F1/可信当前意见/按键 attestation；
2026-11-15 裁定锚——完成条目保留完成时结论与名单，新名单只作用于未完成）。
旧路径零改动：reviewer 模式、personal/legacy 任务、按人 raw 导出、独立 CSV、
generic latest（``latest_decision_arbitration``）均按基线保留，不全局过滤任何
loader。``outcomes()`` 自 2.1.7 起读按条目汇总的记录行
（``decision_arbitration_rows``）。

B4a（IRL-1）：在**不改旧字段**的前提下把每个数字变成可对账的格：``cells``
（逐格 ``{cell_id,value,origin,certain,issue_codes,basis}``）、``issues``、
``review_status``（current / requires_review / incomplete）、``study_ids`` /
``report_ids``、``snapshot_id`` 与 ``context_version``；冻结快照走
``coscreen.review_prisma_snapshots``（迁移 16，只追加）。单元格一律由 ``fields``
的同一批事实派生（同一 ``first``/``second``/``active_keys``/``sought``），
未知写成 ``null`` 而不是 0；已归档报告（D1-72）不进任何「当前」数字。
"""
from __future__ import annotations

import json
import csv
import io
import sqlite3
from collections import Counter
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, Header, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from coscreen import review_imports, review_workflow as workflow, tasks, task_collaboration
from coscreen import review_prisma_snapshots as snapshots

#: 记录清单一次批量取多少条的两份副本（整批循环不能一条一条查）。
_COPY_BATCH = 2000


def decisions(path: Path, table: str) -> dict:
    if not path.is_file():
        return {}
    # review67 L-47（对齐 screening_arbitration/appraisal_agreement/
    # arbitration_session 对同一批 {slug}.db 的读口径）：busy_timeout 15s
    # 后的锁忙 OperationalError 与 IO 故障是「暂时不可读」→ 503 稍后重试，
    # 不再让 GET /prisma-metrics 整页 500；确无决策/永久损坏（无法解析的
    # 库）降级为空——与「该成员没有决策」同口径跳过该成员，不阻塞其余成员。
    try:
        with closing(workflow.connect(path, read_only=True)) as conn:
            if not workflow.has_table(conn, table):
                return {}
            # table 只来自本模块固定枚举（outcomes() 传入 decisions / stage2_decisions），
            # 两个分支各写一条字面量 SQL，不再把表名拼进语句。
            if table == 'stage2_decisions':
                rows = conn.execute('SELECT * FROM stage2_decisions')
            else:
                rows = conn.execute('SELECT * FROM decisions')
            return {r['zotero_key']: dict(r) for r in rows}
    except sqlite3.OperationalError as exc:
        if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
            raise HTTPException(
                503, '筛选员决策库暂时无法读取（可能正被其他操作占用），请稍后重试。') from exc
        # review67 round2（deepseek 复审 L-47）：现存文件打不开/disk I/O
        # error 同样是「暂时不可读」→503（对齐 screening_arbitration 的
        # M-08 口径）——此前静默 return {} 会把该成员当「无决策」少算。
        if 'unable to open' in str(exc).lower() or 'disk i/o' in str(exc).lower():
            raise HTTPException(
                503, '筛选员决策库暂时无法读取（存储暂时不可用），请稍后重试。') from exc
        return {}
    except OSError as exc:
        # IO 故障（磁盘/权限/网络盘抖动）同样是暂时不可读（同仲裁先例口径）。
        raise HTTPException(
            503, '筛选员决策库暂时无法读取（可能正被其他操作占用），请稍后重试。') from exc
    except sqlite3.DatabaseError:
        # 永久损坏/无法解析：跳过该成员（不阻塞其余筛选员）。
        return {}


def outcomes(ctx, stage: str, mode: str) -> tuple[dict, int]:
    table = 'decisions' if stage == 'stage1' else 'stage2_decisions'
    if mode == 'reviewer' or ctx.task_kind != 'team':
        return decisions(ctx.actor_db, table), 0
    # fix-r1 R3：team PRISMA 读按**当前有效单一角色**验证（coding:read_all→
    # reconciler；choice 生效后另一旧 grant 不再放行），不再消费 raw grant；
    # ctx.can_manage 的属主管理读例外保留。拒绝沿用既有 403 形状（读路径不抛
    # team.role.*）；下方 coder 名单/仲裁快照的终局派生不属本批（留后续）。
    if not ctx.can_manage and not task_collaboration.has_team_action_role(
            ctx.collaboration_db, user_id=ctx.user['user_id'],
            action='coding:read_all', task_id=ctx.info.task_id):
        raise HTTPException(403, 'Team PRISMA metrics require the task owner or Adjudicator.')
    from custom_backend import auth
    grants = task_collaboration.list_role_grants(ctx.collaboration_db, actor_user_id=ctx.owner['owner_user_id'], task_id=ctx.info.task_id)
    names = {account['username'] for g in grants if g['role'] == 'coder'
             if (account := auth.get_user_by_id(g['user_id']))}
    owner_votes = decisions(ctx.owner_db, table)
    if owner_votes:
        names.add(ctx.owner['owner_username'])
    votes = {name: decisions(ctx.info.dir / (tasks.slugify_screener(name) + '.db'), table) for name in sorted(names)}
    from coscreen.screening_arbitration import decision_arbitration_rows, record_voters
    # 每一条目取最新的一条已裁决记录行：后一份只含部分冲突的记录不遮蔽
    # 先前的裁决；票面时间与该行所属记录的时间比。
    saved_rows = decision_arbitration_rows(ctx.collaboration_db, stage)
    libraries = {name: tasks.slugify_screener(name) for name in votes}
    result, unresolved = {}, 0
    for key in set().union(*(set(v) for v in votes.values())) if votes else set():
        current = [v[key] for v in votes.values() if key in v]
        values = [r['decision'] for r in current]
        if len(votes) >= 2 and len(current) == len(votes) and len(set(values)) == 1:
            reasons = {r.get('exclusion_reason', '').strip() for r in current}
            result[key] = {'decision': values[0], 'exclusion_reason': next(iter(reasons)) if len(reasons) == 1 else ''}
            continue
        old = saved_rows.get(key)
        # An adjudication row is usable only for the unchanged live votes.
        # Records written by pages name voters by library file, the per-item
        # team flow by user name; both are compared as library files.
        voters = record_voters(old) if old else {}
        def unchanged_vote(name):
            live = votes[name].get(key)
            column = voters.get(libraries[name])
            if not live or not column:
                return False
            if any(str(old.get(f'{field}_{column}', '') or '') != str(live.get(field, '') or '')
                   for field in ('decision', 'exclusion_reason', 'notes')):
                return False
            try:
                # Legacy decision times are local, whereas adjudication times are UTC.
                current_time = datetime.fromisoformat(live.get('updated_at') or live['screened_at']).astimezone(timezone.utc)
                snapshot_time = datetime.fromisoformat(old['created_at'].replace('Z', '+00:00'))
                return current_time <= snapshot_time
            except (KeyError, TypeError, ValueError):
                return False
        # Export labels must identify exactly the current reviewers. Unverifiable
        # offline labels and stale snapshots require manual confirmation.
        unchanged = old and set(voters) == set(libraries.values()) and all(unchanged_vote(name) for name in votes)
        if unchanged and old.get('arbitration_status') == 'adjudicated' and old.get('final_decision'):
            result[key] = {'decision': old['final_decision'], 'exclusion_reason': ''}
        else:
            unresolved += 1
    return result, unresolved


def _storage_unavailable(exc: Exception) -> HTTPException:
    """S4（store 裸调收口）：sqlite 族故障 → 结构化 503（storage unavailable）。

    站点 128/129/162/170/191/301/303 此前不在任何 sqlite 感知 try 内，
    ``sqlite3.DatabaseError`` 逃逸全局兜底成通用 500。负载形状沿用
    ``_team_flow_http`` 的 error_code/message_key 家族并补 ``retryable``
    （锁忙/IO 抖动可稍后重试）。只读连接/查询不产生 IntegrityError，
    不存在与既有 4xx 语义交叠的路径。
    """
    return HTTPException(503, {
        "error_code": "prisma_metrics_storage_unavailable",
        "message_key": "prisma_metrics.storage_unavailable",
        "params": {},
        "retryable": True,
        "details": f"{type(exc).__name__}: {exc}",
        "message": "任务数据库暂时不可用（可能正被其他操作占用，或磁盘只读/已满），请稍后重试。"})


def _owner_active_keys(ctx) -> set | None:
    """P22：owner 域 canonical 活跃键（articles 表缺＝域无法确定 → None，
    不把未知当零——known_total 侧用 null 呈现）。"""
    try:
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            if not workflow.has_table(conn, 'articles'):
                return None
            return {r['zotero_key'] for r in conn.execute(
                'SELECT zotero_key FROM articles WHERE is_duplicate_of IS NULL')}
    except sqlite3.DatabaseError as exc:
        # S4：metric_records:284 的 try 只捕 TeamFlowUnavailableError——此处
        # 收敛 sqlite 族，不让坏库/锁忙逃逸成通用 500。
        raise _storage_unavailable(exc) from exc


def require_team_read(ctx) -> None:
    """team 模式读门（属主或 ``coding:read_all`` 角色）；拒绝 403 沿用既有形状。

    B4b-1 整改 R1：稿件 / 证据地图 / 图形出口也要读团队数字，必须与
    ``GET prisma-metrics?mode=team`` **同一判定**（不复制第二份权限判断）。
    """
    if not ctx.can_manage and not task_collaboration.has_team_action_role(
            ctx.collaboration_db, user_id=ctx.user['user_id'],
            action='coding:read_all', task_id=ctx.info.task_id):
        raise HTTPException(403, 'Team PRISMA metrics require the task owner or Adjudicator.')


def _team_current_projection_or_403(runtime, ctx, item_keys, *, owner_preview=None):
    """P22：team 模式当前团队投影（owner/Adjudicator 门与旧 outcomes 同形状
    403；受保护按键只读 scope，零持久化）。"""
    require_team_read(ctx)
    from custom_backend.team_current_results import current_team_projection
    return current_team_projection(
        runtime, ctx.info, ctx.user, item_keys=item_keys,
        owner_preview=(ctx.owner_db, owner_preview) if owner_preview is not None else None)


def _team_flow_http(exc):
    """N4（P22 复审）：TeamFlowUnavailableError → typed 503 HTTPException。

    负载形状照 review_workflow_api 既有映射（error_code/message_key/params/
    details/message）；未捕获时该 typed 错误会逃逸全局兜底成通用 500（legacy
    F2 未登记的团队任务 mode=team 即触发 completion_source_unresolved）。
    """
    return HTTPException(getattr(exc, "status", 503), {
        "error_code": getattr(exc, "code", "team.flow.unavailable"),
        "message_key": getattr(exc, "message_key", "team.flow.unavailable"),
        "params": getattr(exc, "params", {}),
        "details": str(exc), "message": str(exc)})


def _archived_owner_keys(ctx) -> set:
    """属主库的已归档报告键（D1-72）。读失败 = 未知 → 结构化 503（D1-32）。

    沿用 ``review_corrections.archived_report_keys_for`` 的既有读法（缺表/无库
    → 空集，其余读取障碍抛 ``ArchiveUnavailable``）；本函数只负责把该障碍译成
    与模块内其它 sqlite 故障同形的 503 信封，**绝不**静默当作「无归档」。
    """
    from coscreen import review_corrections as corrections
    try:
        return corrections.archived_report_keys_for(ctx.owner_db)
    except corrections.ArchiveUnavailable as exc:
        raise HTTPException(503, {
            "error_code": "prisma_metrics_archive_unavailable",
            "message_key": "prisma_metrics.storage_unavailable",
            "params": {}, "retryable": True,
            "details": f"{type(exc).__name__}: {exc}",
            "message": "任务数据库暂时不可用（归档状态无法确认），请稍后重试。"}) from exc


def _not_retrieved_metrics(ctx, archived, sought_keys) -> tuple[int | None, bool]:
    """``reports_not_retrieved_db`` 与 ``certain``（D1-13 / 任务书 §3.6）。

    ``sought_keys`` = 初筛 sought 集合（include/maybe）。已归档报告从拟获取集合
    排除（D1-72）；只有「全部拟获取报告都有检索记录」时 ``certain=True``。
    派生依赖迁移 15 的 ``review_report_retrieval``——表不存在/库打不开 → 如实
    返回 ``(None, False)``（从未记录，不伪零、不 500）。
    """
    scope = {str(key) for key in (sought_keys or ())} - set(archived or ())
    if not scope:
        return None, False
    with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
        if not workflow.has_table(conn, 'review_report_retrieval'):
            return None, False
        rows = conn.execute(
            'SELECT report_id,status FROM review_report_retrieval').fetchall()
    recorded = {str(row[0]): row[1] for row in rows if str(row[0]) in scope}
    if not recorded:
        return None, False
    value = sum(1 for status in recorded.values() if status == 'not_retrieved')
    return int(value), len(recorded) == len(scope)


def _not_retrieved_keys(retrieval_rows, sought_keys) -> set:
    """拟获取报告里，检索记录写明「未获取」的那些。

    这样的报告凭检索记录就算处理完毕：只计入「未获取」格，不需要自己的
    全文决定（拟获取 − 未获取 = 评估）。
    """
    return {str(row[0]) for row in retrieval_rows
            if str(row[1]) == 'not_retrieved' and str(row[0]) in sought_keys}


# ---------------------------------------------------------------------------
# B4a：逐格派生（cells / issues / review_status）
# ---------------------------------------------------------------------------

#: 手填格（P01 的人工填报项）：没有人工数据时为 ``null``，不得用网页命中数
#: 或导出行数静默填充。
MANUAL_CELLS = ('search_hits_reported', 'records_exported')

#: ``count_disposition`` 的三个去向格（撤回的来源行按处置落格，不留在暂存）。
COUNT_DISPOSITION_CELLS = {
    'import_error_outside_scope': 'records_removed_before_screening.import_error_outside_scope',
    'eligible_search_removed_before_screening':
        'records_removed_before_screening.eligible_search_removed_before_screening',
    'correction_after_screening': 'records_removed_before_screening.correction_after_screening',
}

#: D1-83：哪些处置的去向格**参与**「Σ识别 = Σ去重 + Σ去向格 + 活动报告数」的减法。
#: ``import_error_outside_scope`` 的行直接离开识别数（信息格，不参与减法）；另两种
#: 留在识别数、离开去重数、计入参与减法的去向格。前端据此算图，不靠猜。
SUBTRACTED_FROM_IDENTIFIED = {
    'import_error_outside_scope': False,
    'eligible_search_removed_before_screening': True,
    'correction_after_screening': True,
}

#: 冻结前必须「有数且确定」的格（未知时冻结被拒并列出阻碍）。
MANDATORY_CELLS = (
    'records_identified.db_registry',
    'records_identified.other_sources',
    'records_identified.unclassified',
    'duplicates_removed.db_registry',
    'records_screened.db_registry',
    'records_excluded_screening.db_registry',
    'records_staged.pending_activation',
    'reports_sought.db_registry',
    'reports_sought.other_sources',
    'reports_not_retrieved.db_registry',
    'reports_assessed.db_registry',
    'reports_assessed.other_sources',
    'reports_excluded_fulltext.db_registry',
    'included_reports.all',
    'included_studies.all',
)

#: 已归档报告计入的「当前」格都不得包含它（D1-72 / 任务书 §3.3c）。
_ARCHIVE_VIEW_CELL_PREFIXES = ('records_screened.', 'records_excluded_screening.',
                               'reports_sought.', 'reports_not_retrieved.',
                               'reports_assessed.', 'reports_excluded_fulltext.',
                               'included_reports.', 'included_studies.')

#: 用户可见文案（中文；用例钉住原文，``test_irl_no_mojibake`` 兜编码）。
MESSAGES = {
    'included_study_pending_confirmation': '归组待确认：有纳入报告尚未与研究关联。',
    'source_type_unknown': '来源类型未确认，识别数无法按分支拆分。',
    'provenance_incomplete': '部分记录缺少导入来源，识别数无法与原始题录对账。',
    'screening_incomplete': '筛选尚未完成，当前数字只能作为草稿。',
    'not_retrieved_not_recorded': '尚未记录任何检索结果，未获取数未知。',
    'parse_failed_unknown': '解析失败数不可计数，保持未知。',
    'manual_value_missing': '该项需要人工填报后才有数字。',
    'not_derived_by_caliber': '该分支未纳入当前计数口径。',
    'title_review_pending': '同名核验尚未完成：重新核验中的记录暂不计入当前筛选数字。',
}


def _issue(code: str, severity: str, **params) -> dict:
    payload = dict(params)
    if code in MESSAGES:
        payload.setdefault('message', MESSAGES[code])
    return {'code': code, 'severity': severity, 'params': payload}


def _cell(cell_id: str, value, origin: str, *, certain: bool = True,
          issue_codes=(), basis: str = '', items=None,
          subtracted_from_identified=None) -> dict:
    cell = {'cell_id': cell_id, 'value': value, 'origin': origin,
            'certain': bool(certain), 'issue_codes': list(issue_codes),
            'basis': basis}
    # D1-83：三个去向格各带 ``subtracted_from_identified``（前端据此算图）。
    if subtracted_from_identified is not None:
        cell['subtracted_from_identified'] = bool(subtracted_from_identified)
    if items is not None:
        cell['_items'] = list(items)
    return cell


def _public_cells(cells: list[dict]) -> list[dict]:
    """去掉内部清单键（``_items`` 只供冻结与记录端点使用）。"""
    return [{key: value for key, value in cell.items() if key != '_items'}
            for cell in cells]


def _record_items(rows, reason='') -> list[dict]:
    return [{'object_kind': 'record', 'object_id': row['id'],
             'reason': reason, 'counted': True} for row in rows]


def _key_items(keys, reason='', *, counted=True, kind='report') -> list[dict]:
    return [{'object_kind': kind, 'object_id': str(key), 'reason': reason,
             'counted': bool(counted)} for key in keys]


def _duplicate_records(db_rows, other_rows, root):
    """Allocate each root once, preferring database/register over other sources.

    Stable ordering makes the selected source-record identities reproducible;
    the rest are the exact records counted as removed in each branch.
    """
    seen = set()
    result = []
    for rows in (db_rows, other_rows):
        duplicates = []
        for row in sorted(rows, key=lambda r: (str(r.get('created_at') or ''), str(r['id']))):
            key = root(row['canonical_key'])
            if key in seen:
                duplicates.append({'object_kind': 'record', 'object_id': row['id'],
                                   'reason': 'duplicate_of:' + str(key), 'counted': True})
            else:
                seen.add(key)
        result.append(duplicates)
    return result


def _derive_cells(*, fields, db_rows, other_rows, active, catalog, articles,
                  active_keys, db_keys, other_keys, first, second, sought,
                  included, group_links, archived, not_retrieved,
                  not_retrieved_certain, ready, complete_provenance,
                  unidentified, staged_records, withdrawn_rows,
                  parsed_rows, parse_failed, parse_failed_complete,
                  retrieval_rows, flow_destination=None,
                  other_duplicate_count=None, duplicate_items=None,
                  other_duplicate_items=None) -> list[dict]:
    """由 ``fields`` 的同一批事实逐格派生（值必须与旧字段逐项相同）。

    ``fields`` 里的逐来源列表（``identified_rows_db`` 等）的每个 ``n`` 都已按
    来源计入对应分支格；``records_identified.unclassified`` 单独列出「来源类型
    未知 / 缺导入来源」的部分——未知显式，不折进数据库列。
    """
    cells: list[dict] = []
    flow_destination = flow_destination or {}
    # ---- 识别（按来源「行」计；未知类型单独成格，合计可对账）----
    db_total = sum(row['n'] for row in db_rows)
    other_total = sum(row['n'] for row in other_rows)
    unclassified_codes: list[str] = []
    if unidentified:
        unclassified_codes.append('source_type_unknown')
    if not complete_provenance:
        unclassified_codes.append('provenance_incomplete')
    cells.append(_cell(
        'records_identified.db_registry', int(db_total), 'derived',
        issue_codes=unclassified_codes,
        basis='来源类型为 database|register 的活跃导入行',
        items=_record_items([r for r in active if catalog.get(r['source_id'], {}).get('source_type')
                             in {'database', 'register'}],
                            'database_or_register')))
    cells.append(_cell(
        'records_identified.other_sources', int(other_total), 'derived',
        issue_codes=unclassified_codes,
        basis='其他来源类型的活跃导入行',
        items=_record_items([r for r in active
                             if catalog.get(r['source_id'], {}).get('source_type')
                             and catalog.get(r['source_id'], {}).get('source_type')
                             not in {'database', 'register'}], 'other_source')))
    # 「未分类」= 来源类型未知的活跃导入行（与上面两格同一「行」单位，三格
    # 之和 = 活跃导入行合计；未知显式列出，不折进数据库列也不伪零）。
    untyped_rows = [r for r in active
                    if not catalog.get(r['source_id'], {}).get('source_type')]
    unclassified_codes_here = ['source_type_unknown'] if untyped_rows else []
    if not complete_provenance:
        unclassified_codes_here.append('provenance_incomplete')
    cells.append(_cell(
        'records_identified.unclassified', int(len(untyped_rows)), 'derived',
        certain=not unclassified_codes_here, issue_codes=unclassified_codes_here,
        basis='来源类型未知的活跃导入行（尚未确认来源，无法分入数据库列）',
        items=_record_items(untyped_rows, 'source_type_unknown')))
    # ---- 去重 ----
    duplicates_db = fields['duplicates_removed']
    cells.append(_cell(
        'duplicates_removed.db_registry', duplicates_db,
        'derived' if duplicates_db is not None else 'unavailable',
        certain=duplicates_db is not None,
        issue_codes=[] if duplicates_db is not None else ['provenance_incomplete'],
        basis='按报告根键分组，数据库/注册库优先保留一条；其余来源行计为重复',
        items=duplicate_items or []))
    # D1-83：其他来源分支的去重基数也按「未撤回的识别行」算（与 db 分支同规则）。
    # 旧 ``duplicates_removed.other_sources`` 值恒 ``null``（旧 fields 没有该数），
    # 但为了算术自检可判，格内给出可算值；旧字段保持 ``None`` 不变。
    if other_duplicate_count is None:
        cells.append(_cell(
            'duplicates_removed.other_sources', None, 'unavailable', certain=False,
            issue_codes=['not_derived_by_caliber'],
            basis='其他来源分支未按重复行拆分（不伪零）'))
    else:
        cells.append(_cell(
            'duplicates_removed.other_sources', int(other_duplicate_count), 'derived',
            basis='按报告根键分组，已被数据库/注册库保留的报告在其他来源计为重复',
            items=other_duplicate_items or []))
    # ---- 暂存 / 撤回去向（§3.3b）----
    cells.append(_cell(
        'records_staged.pending_activation', int(len(staged_records)), 'derived',
        basis='仍待激活且未被撤回的源记录',
        items=[{'object_kind': 'record', 'object_id': row['id'],
                'reason': 'pending_activation', 'counted': True}
               for row in staged_records]))
    for disposition, cell_id in COUNT_DISPOSITION_CELLS.items():
        # D1-83：去向格只数「确实被移出筛选」的行——最后一行的来源被撤但报告
        # 保留活动、以及撤回时还停在暂存的行，都不进去向格（审计看 total）。
        rows = list(flow_destination.get(disposition) or [])
        cells.append(_cell(
            cell_id, int(len(rows)), 'derived',
            basis='撤回来源行按 count_disposition 的处置去向',
            subtracted_from_identified=SUBTRACTED_FROM_IDENTIFIED[disposition],
            items=[{'object_kind': 'occurrence', 'object_id': row['occurrence_id'],
                    'reason': disposition, 'counted': True} for row in rows]))
    # 撤回去向的合计（与暂存格互补：两者之和 == 导入过的原始题录行数）。
    cells.append(_cell(
        'records_withdrawn.total', int(len(withdrawn_rows)), 'derived',
        basis='已撤回或已清理的来源行合计',
        items=[{'object_kind': 'occurrence', 'object_id': row['occurrence_id'],
                'reason': row['disposition'], 'counted': True}
               for row in withdrawn_rows]))
    # ---- 题录筛选（已归档报告不计入当前数，D1-72）----
    first_live = {key: value for key, value in first.items() if key not in archived}
    screened_db = len(db_keys & set(first_live))
    excluded_db = sum(value['decision'] == 'exclude'
                      for key, value in first_live.items() if key in db_keys)
    cells.append(_cell(
        'records_screened.db_registry', int(screened_db), 'derived',
        basis='数据库/注册库列键域内已有初筛决定的题录（排除已归档报告）',
        items=_key_items(sorted(db_keys & set(first_live)), 'screened_db_registry')))
    cells.append(_cell(
        'records_screened.other_sources',
        int(len(other_keys & set(first_live))), 'derived',
        basis='其他来源题录中已有初筛决定的',
        items=_key_items(sorted(other_keys & set(first_live)), 'screened_other')))
    cells.append(_cell(
        'records_excluded_screening.db_registry', int(excluded_db), 'derived',
        basis='数据库/注册库列键域内初筛排除（排除已归档报告）',
        items=_key_items(sorted(key for key, value in first_live.items()
                                if key in db_keys and value['decision'] == 'exclude'),
                         'excluded_screening_db_registry')))
    cells.append(_cell(
        'records_excluded_screening.other_sources',
        int(sum(value['decision'] == 'exclude' for key, value in first_live.items()
                if key in other_keys)), 'derived',
        basis='其他来源题录中初筛排除的',
        items=_key_items(sorted(key for key, value in first_live.items()
                                if key in other_keys and value['decision'] == 'exclude'),
                         'excluded_screening_other')))
    # ---- 全文阶段 ----
    cells.append(_cell(
        'reports_sought.db_registry', int(fields['reports_sought_db']), 'derived',
        basis='初筛纳入/待定的数据库分支报告（排除已归档）',
        items=_key_items(sorted(sought & db_keys), 'sought_db_registry')))
    cells.append(_cell(
        'reports_sought.other_sources', int(fields['reports_sought_other']), 'derived',
        basis='初筛纳入/待定的其他来源报告（排除已归档）',
        items=_key_items(sorted(sought & other_keys), 'sought_other')))
    not_retrieved_items = [{'object_kind': 'report', 'object_id': key,
                            'reason': 'retrieval:not_retrieved', 'counted': True}
                           for key in sorted(_not_retrieved_keys(retrieval_rows, sought))]
    if not sought:
        # 没有拟获取报告：「未获取」不适用（不是未知）。旧字段仍是 null（D1-13
        # 「从未记录 → null」），格如实标 not applicable 并**不**阻断冻结。
        cells.append(_cell(
            'reports_not_retrieved.db_registry', None, 'unavailable',
            certain=False, issue_codes=['not_retrieved_not_applicable'],
            basis='没有拟获取报告，未获取数不适用'))
    else:
        cells.append(_cell(
            'reports_not_retrieved.db_registry', not_retrieved,
            'derived' if not_retrieved is not None else 'unavailable',
            certain=bool(not_retrieved_certain),
            issue_codes=[] if not_retrieved is not None else ['not_retrieved_not_recorded'],
            basis='拟获取报告中检索状态为 not_retrieved 的（迁移 15）',
            items=not_retrieved_items))
    cells.append(_cell(
        'reports_not_retrieved.other_sources', None, 'unavailable', certain=False,
        issue_codes=['not_retrieved_not_recorded'],
        basis='其他来源分支未派生未获取数（不伪零）'))
    cells.append(_cell(
        'reports_assessed.db_registry', int(fields['reports_assessed_db']), 'derived',
        basis='已完成全文评估的数据库分支报告（排除已归档）',
        items=_key_items(sorted(set(second) & db_keys), 'assessed_db_registry')))
    cells.append(_cell(
        'reports_assessed.other_sources', int(fields['reports_assessed_other']), 'derived',
        basis='已完成全文评估的其他来源报告（排除已归档）',
        items=_key_items(sorted(set(second) & other_keys), 'assessed_other')))
    excluded_fulltext_db = sorted(key for key, value in second.items()
                                  if key in db_keys and value['decision'] == 'exclude')
    cells.append(_cell(
        'reports_excluded_fulltext.db_registry', int(len(excluded_fulltext_db)),
        'derived', basis='全文阶段按协议排除的数据库分支报告（排除已归档）',
        items=_key_items(excluded_fulltext_db, 'excluded_fulltext_db_registry')))
    cells.append(_cell(
        'reports_excluded_fulltext.other_sources',
        int(sum(1 for key, value in second.items()
                if key in other_keys and value['decision'] == 'exclude')),
        'derived', basis='全文阶段按协议排除的其他来源报告（排除已归档）',
        items=_key_items(sorted(key for key, value in second.items()
                                if key in other_keys and value['decision'] == 'exclude'),
                         'excluded_fulltext_other')))
    # ---- 纳入（报告 / 研究，D1-43）----
    pending_grouping = sorted(key for key in included if key not in group_links)
    included_codes = (['included_study_pending_confirmation', '归组待确认']
                      if pending_grouping else [])
    cells.append(_cell(
        'included_reports.all', fields['reports_of_included_studies'],
        'derived' if fields['reports_of_included_studies'] is not None else 'unavailable',
        certain=fields['reports_of_included_studies'] is not None,
        issue_codes=included_codes,
        basis='全文阶段纳入的报告（排除已归档）',
        items=_key_items(sorted(included), 'included_report')))
    study_ids = sorted({study for key in included for study in group_links.get(key, ())})
    cells.append(_cell(
        'included_studies.all', fields['studies_included'],
        'derived' if fields['studies_included'] is not None else 'unavailable',
        certain=fields['studies_included'] is not None,
        issue_codes=included_codes,
        basis='经「报告 → 研究」关联派生的纳入研究（排除已归档）',
        items=_key_items(study_ids, 'included_study', kind='study')))
    # ---- P01：检索命中 / 导出 / 解析（未知保持 null，D1-24）----
    cells.append(_cell('search_hits_reported', None, 'unavailable', certain=False,
                       issue_codes=['manual_value_missing'],
                       basis='人工填报的检索命中数（未填报前为未知）'))
    cells.append(_cell('records_exported', None, 'unavailable', certain=False,
                       issue_codes=['manual_value_missing'],
                       basis='人工填报的导出行数（未填报前为未知）'))
    cells.append(_cell(
        'records_parsed', len(parsed_rows) if parsed_rows is not None else None,
        'derived' if parsed_rows is not None else 'unavailable',
        certain=parsed_rows is not None,
        issue_codes=[] if parsed_rows is not None else ['provenance_incomplete'],
        basis='导入时成功解析并落库的原始题录行',
        items=[{'object_kind': 'record', 'object_id': row['id'],
                'reason': 'parsed', 'counted': True}
               for row in parsed_rows or ()]))
    cells.append(_cell(
        'parse_failed', parse_failed,
        'derived' if (parse_failed is not None and parse_failed_complete) else 'unavailable',
        certain=parse_failed is not None and parse_failed_complete,
        issue_codes=[] if parse_failed is not None else ['parse_failed_unknown'],
        basis='批次记录的解析失败行数合计（解析器不可计数时为未知）'))
    return cells


def _difference_cell(cells: list[dict]) -> dict:
    """P01：经确认的导出与解析差异单列（任一未知即未知）。"""
    by_id = {cell['cell_id']: cell for cell in cells}
    exported = by_id.get('records_exported', {}).get('value')
    parsed = by_id.get('records_parsed', {}).get('value')
    if exported is None or parsed is None:
        return _cell('records_parsed.difference_from_exported', None,
                     'unavailable', certain=False,
                     issue_codes=['manual_value_missing'],
                     basis='导出与解析差异（两端都已知才给数）')
    return _cell('records_parsed.difference_from_exported', int(exported - parsed),
                 'derived', basis='导出 − 成功解析（负值表示解析多于导出）')


def _live_record_ids(originals, occurrences, withdrawn_extra=(), withdrawn_remove=()):
    """仍有非撤回 occurrence 的来源行 id（无 occurrence 的 legacy 直插行也算 live）。

    ``withdrawn_extra`` / ``withdrawn_remove`` 供预览模拟「提交后会怎样」。
    """
    drop = {str(item.get('occurrence_id')) for item in (withdrawn_extra or ())}
    restore = {str(item) for item in (withdrawn_remove or ())}
    dispositions: dict[str, list] = {}
    for occurrence in occurrences:
        occ_id = str(occurrence['occurrence_id'])
        record_id = str(occurrence['record_id'])
        state = str(occurrence['disposition'])
        if occ_id in drop:
            state = 'withdrawn'
        elif occ_id in restore:
            state = 'active'
        dispositions.setdefault(record_id, []).append(state)
    live: set = set()
    for row in originals:
        record_id = str(row['id'])
        states = dispositions.get(record_id)
        if not states:
            live.add(record_id)       # legacy 直插：无 occurrence，视为活动
        elif any(state not in ('withdrawn', 'purged') for state in states):
            live.add(record_id)
    return live


def _flow_rows(originals, withdrawn_rows, live_records, archived=frozenset(), root=None):
    """D1-83：一条已撤回 / 已清理的来源行在流程图算术里**只被计一次**。

    返回 ``{'identified_records', 'dedup_records', 'destination', 'retained_last'}``：

    * ``import_error_outside_scope`` 的行离开识别数（信息格，不参与减法）；
    * ``eligible_search_removed_before_screening`` / ``correction_after_screening``
      留在识别数、离开去重数、进入参与减法的去向格；
    * 例外一：某个仍留在活动集合里的报告在识别行里的**最后一行**被撤（用户显式
      ``retain_active``，且报告不在归档表）→ 留在识别数，但不进去向格；
    * 例外二：撤回时这一行还停在待激活（来源行 ``state`` 已置 withdrawn，从未进过
      识别行）→ 不进识别行、也不进去向格（审计看 ``records_withdrawn.total``）。

    ``live_records`` = 仍有非撤回 occurrence 的来源行 id；``archived`` = 归档报告键
    （含预览的 ``archive_add``）；``root`` = 文章键 → 报告根键（沿重复归属解析），
    缺省为恒等。「同一报告是否还有别的来源行」按**报告**判断，与更正预览 /
    提交解析记录→报告的口径一致：同名重复组的成员各有一条自己的来源行，撤回
    其中一条时报告通常还有其他成员的行，不是「最后一行」。
    """
    root = root or (lambda key: key)
    identified = {row['id'] for row in originals
                  if row['state'] == 'active' and row['canonical_key']}
    dedup = set(identified)
    destination: dict[str, list] = {key: [] for key in COUNT_DISPOSITION_CELLS}
    retained_last: list = []
    archived = {str(key) for key in (archived or ())}
    live = set(live_records)
    for row in withdrawn_rows:
        disposition = row.get('disposition_reason') or ''
        if row.get('record_state') != 'active':
            # 撤回时停在暂存（state 已置 withdrawn）或来源行缺失：从未进过识别行。
            continue
        record_id = row.get('record_id')
        key = row.get('record_key') or row.get('canonical_key')
        if not key or record_id not in identified:
            continue
        if disposition == 'import_error_outside_scope':
            identified.discard(record_id)
            dedup.discard(record_id)
            destination['import_error_outside_scope'].append(row)
            continue
        if disposition in ('eligible_search_removed_before_screening',
                           'correction_after_screening'):
            # 去重基数不再含这一行（规则表「去重数 不计」）。
            dedup.discard(record_id)
            report = str(root(key))
            other_live_row = any(
                other['state'] == 'active' and other['id'] in live
                and other['id'] != record_id and other['canonical_key']
                and str(root(other['canonical_key'])) == report
                for other in originals)
            if not other_live_row and report not in archived:
                # 报告组里已无别的活动来源行、且报告仍在活动集合：这一行是
                # 识别行里的最后一行，保留活动 → 不进去向格。
                retained_last.append(row)
                continue
            destination[disposition].append(row)
            continue
        # 其它/未知处置：保守地留在识别数、不进去向格（审计看 total）。
    return {'identified_records': identified, 'dedup_records': dedup,
            'destination': destination, 'retained_last': retained_last}


def _flow_arithmetic(cells: list[dict], *, active_reports,
                     complete_provenance: bool, unidentified: bool) -> dict:
    """D1-83 的算术自检：Σ识别 = Σ去重 + Σ参与减法的去向格 + 活动报告数。

    返回 ``{'status': 'ok'|'mismatch'|'not_checkable', 'params': {...}}``。

    只在能判定时判：来路完整（``complete_provenance``）、来源类型都确认
    （``unidentified`` 为假）、相关格都有数且确定。判不了 → ``not_checkable``
    （info；**不改变冻结行为**）。
    """
    by_id = {cell['cell_id']: cell for cell in cells}
    identified_cells = ('records_identified.db_registry',
                        'records_identified.other_sources',
                        'records_identified.unclassified')
    dedup_cells = ('duplicates_removed.db_registry',
                   'duplicates_removed.other_sources')
    reasons = []
    if not complete_provenance:
        reasons.append('provenance_incomplete')
    if unidentified:
        reasons.append('source_type_unknown')
    if active_reports is None:
        reasons.append('active_reports_unknown')
    for cell_id in identified_cells + dedup_cells:
        cell = by_id.get(cell_id)
        if cell is None or cell.get('value') is None:
            reasons.append('cell_unknown:' + cell_id)
        elif not cell.get('certain'):
            reasons.append('cell_uncertain:' + cell_id)
    if reasons:
        return {'status': 'not_checkable', 'params': {'reasons': reasons}}
    identified = sum(by_id[cell_id]['value'] for cell_id in identified_cells)
    dedup = sum(by_id[cell_id]['value'] for cell_id in dedup_cells)
    subtracted = sum(
        by_id[cell_id]['value']
        for disposition, cell_id in COUNT_DISPOSITION_CELLS.items()
        if SUBTRACTED_FROM_IDENTIFIED[disposition])
    lhs = int(identified)
    rhs = int(dedup) + int(subtracted) + int(active_reports)
    params = {'identified': lhs, 'deduplicated': int(dedup),
              'removed_participating': int(subtracted),
              'active_reports': int(active_reports),
              'left': lhs, 'right': rhs}
    return {'status': 'ok' if lhs == rhs else 'mismatch', 'params': params}


def _cell_known(cell: dict | None) -> bool:
    """格是否「已知」（有数，或明确标为不适用——如没有拟获取报告时的未获取）。"""
    if cell is None:
        return False
    if cell.get('value') is not None:
        return True
    return 'not_retrieved_not_applicable' in (cell.get('issue_codes') or [])


def _review_status(cells: list[dict], *, pending: dict, ready: bool,
                   tentative: list[str], latest_matches: bool,
                   has_latest: bool) -> str:
    """任务书 §3.1 的判据（报告里给出同一张规则表）。

    1. 筛选没走完或有**待激活的暂存行**（含未核对数据只能算草稿——整改 R1
       1.1：导入后停在暂存、文章尚未激活时，当前数字随时会变）→
       ``incomplete``；
    2. 任何**必填格**为 ``null``（该给而给不出的未知）→ ``incomplete``；
    3. 有暂定/失效层（来源类型未知、来路不全、团队部分完成、检索覆盖不全、
       人工值缺失）→ ``requires_review``；
    4. 全部已知且确定，并与最近一次冻结逐格一致 → ``current``；
    5. 其余（从未冻结或冻结后数据变过）→ ``requires_review``。
    """
    if not ready or pending.get('unscreened') or pending.get('team_unresolved') \
            or pending.get('fulltext_unresolved') or pending.get('staged_records'):
        return 'incomplete'
    by_id = {cell['cell_id']: cell for cell in cells}
    for cell_id in MANDATORY_CELLS:
        if not _cell_known(by_id.get(cell_id)):
            return 'incomplete'
    if tentative:
        return 'requires_review'
    if has_latest and latest_matches:
        return 'current'
    return 'requires_review'


def _cells_fingerprint(cells: list[dict]) -> str:
    """逐格指纹（不含内部清单）：值与来源、确定性与问题码都参与。"""
    payload = [{'cell_id': cell['cell_id'], 'value': cell['value'],
                'origin': cell['origin'], 'certain': bool(cell['certain']),
                'issue_codes': list(cell['issue_codes']),
                'basis': cell.get('basis') or ''} for cell in cells]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'))


def _apply_manual(cells: list[dict], manual_cells) -> list[dict]:
    """把人工核准值叠加到格上（origin=reviewed_manual，保留依据与确认信息）。"""
    if not manual_cells:
        return cells
    by_id = {cell['cell_id']: cell for cell in cells}
    for item in manual_cells:
        cell = by_id.get(item['cell_id'])
        if cell is None:
            raise HTTPException(422, {'code': 'invalid_command',
                                      'params': {'field': 'manual_cells',
                                                 'cell_id': item['cell_id']}})
        cell['value'] = int(item['value'])
        cell['origin'] = 'reviewed_manual'
        cell['certain'] = True
        cell['issue_codes'] = []
        cell['basis'] = item['basis']
    return cells


def _latest_snapshot_cells(ctx, mode: str):
    """最近一次冻结（同模式）。

    整改 R1 建议 5：读取失败的纪律与本模块其它 owner 库读一致（D1-32 /
    ``_storage_unavailable``）——存储故障必须 503，不得悄悄当作「没有冻结」
    把 200 发出去。
    """
    try:
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            return snapshots.latest_snapshot(conn, mode)
    except sqlite3.DatabaseError as exc:
        raise _storage_unavailable(exc) from exc


def _latest_manual_cells(ctx, mode: str) -> list[dict]:
    """最近一次冻结里的人工核准格（读失败同样 → 503，见 ``_latest_snapshot_cells``）。"""
    latest = _latest_snapshot_cells(ctx, mode)
    if not latest:
        return []
    return [cell for cell in (latest.get('cells') or [])
            if cell.get('origin') == 'reviewed_manual']


def _split_preview_decisions(conn, table: str) -> dict:
    # The split projection reads the caller's private connection. Keep the
    # generic latest reader and its storage-failure behavior independent.
    if not workflow.has_table(conn, table):
        return {}
    rows = (conn.execute('SELECT * FROM stage2_decisions')
            if table == 'stage2_decisions' else conn.execute('SELECT * FROM decisions'))
    return {row['zotero_key']: dict(row) for row in rows}


def _archived_report_keys(conn) -> set[str]:
    """调用方连接里的归档报告键（与 ``archived_report_keys_for`` 读同一张表）。"""
    if not workflow.has_table(conn, 'review_correction_report_archive'):
        return set()
    return {row[0] for row in conn.execute(
        'SELECT report_id FROM review_correction_report_archive')}


def identification_provenance(owner_db: Path, *, include_pending: bool = False) -> dict:
    """Read the same source-record and report identity snapshot used by task metrics."""
    try:
        with closing(workflow.connect(owner_db, read_only=True)) as conn:
            conn.execute('BEGIN')
            articles = {r['zotero_key']: dict(r) for r in conn.execute('SELECT zotero_key,is_duplicate_of FROM articles')}
            def root(key):
                seen = set()
                while key in articles and articles[key]['is_duplicate_of'] and key not in seen:
                    seen.add(key); key = articles[key]['is_duplicate_of']
                return key
            active_keys = {k for k,a in articles.items() if a['is_duplicate_of'] is None}
            archived = _archived_report_keys(conn)
            originals = [dict(r) for r in conn.execute('SELECT source_id,canonical_key,state FROM workflow_source_records')] if workflow.has_table(conn, 'workflow_source_records') else []
            active = [r for r in originals if r['state'] == 'active' and r['canonical_key']]
            represented = {root(r['canonical_key']) for r in active}
            # 与 ``summary`` 同一条比较式：来路完整性只检查当前活动集合里的报告
            # （已归档报告保留历史、不再承担来路）。
            provenance_required = active_keys - archived
            complete_provenance = provenance_required <= represented and represented <= active_keys
            counts = Counter(r['source_id'] for r in active)
            catalog = {s['id']: s for s in workflow.sources(owner_db, conn=conn)}
            unidentified = any(not catalog.get(sid, {}).get('source_type') for sid in counts)
            db_rows, other_rows = [], []
            for sid,n in counts.items():
                source = catalog.get(sid, {})
                kind = source.get('source_type')
                if kind:
                    (db_rows if kind in {'database','register'} else other_rows).append({'source_type': kind, 'name': source['name'], 'n': n, 'source_id':sid})
            record_types = {}
            for r in active:
                record_types.setdefault(root(r['canonical_key']), set()).add(catalog.get(r['source_id'],{}).get('source_type'))
            # A report found in both pathways is counted in the database pathway once.
            other_keys = {k for k,types in record_types.items() if types and None not in types and not types & {'database','register'}}
            db_keys = active_keys - other_keys
            database_records = [r for r in active if catalog.get(r['source_id'],{}).get('source_type') in {'database','register'}]
            duplicate_count = len(database_records) - len({root(r['canonical_key']) for r in database_records}) if complete_provenance and not unidentified else None
            group_links = {r[0]: r[1] for r in conn.execute('SELECT zotero_key,study_id FROM review_reports')} if workflow.has_table(conn,'review_reports') else {}
            pending_titles = bool(conn.execute(
                "SELECT 1 FROM title_duplicate_reviews WHERE status IN ('pending','undecided') LIMIT 1"
            ).fetchone()) if include_pending and workflow.has_table(conn, 'title_duplicate_reviews') else False
    except sqlite3.DatabaseError as exc:
        # S4：task_metrics 端点无局部兜底——connect/has_table/只读查询的
        # sqlite 族故障收敛为 typed 503，不再逃逸全局通用 500。
        raise _storage_unavailable(exc) from exc
    return {'active_keys': active_keys, 'originals': originals,
            'complete_provenance': complete_provenance, 'unidentified': unidentified,
            'db_rows': db_rows, 'other_rows': other_rows, 'other_keys': other_keys,
            'db_keys': db_keys, 'duplicate_count': duplicate_count,
            'group_links': group_links, 'catalog': catalog, 'pending_titles': pending_titles}



def summary(ctx, mode: str, runtime=None, *, with_items: bool = False,
            manual_cells=None, simulate=None, owner_preview=None) -> dict:
    """任务指标（旧 fields + B4a 的 cells/review_status/issues/ids）。

    ``simulate`` 只供**更正预览**模拟「提交后会怎样」（§3.3c：预览宣布的
    ``metric_changes`` 必须与提交后的格逐项一致），形如::

        {'archive_add': [...], 'archive_remove': [...],
         'withdrawn_add': [{occurrence_id, record_id, disposition_reason}],
         'withdrawn_remove': [occurrence_id, ...],
         'study_links_add': [(report_id, study_id), ...],
         'study_links_remove': [(report_id, study_id), ...],
         'study_links_remove_studies': [study_id, ...]}

    读端点从不传它。
    """
    try:
        owner_reader = (nullcontext(owner_preview) if owner_preview is not None
                        else closing(workflow.connect(ctx.owner_db, read_only=True)))
        with owner_reader as conn:
            articles = {r['zotero_key']: dict(r) for r in conn.execute('SELECT zotero_key,is_duplicate_of FROM articles')}
            def root(key):
                seen = set()
                while key in articles and articles[key]['is_duplicate_of'] and key not in seen:
                    seen.add(key); key = articles[key]['is_duplicate_of']
                return key
            active_keys = {k for k,a in articles.items() if a['is_duplicate_of'] is None}
            originals = [dict(r) for r in conn.execute('SELECT * FROM workflow_source_records')] if workflow.has_table(conn, 'workflow_source_records') else []
            # 重新核验（pending/undecided）中的同名组成员：与 /progress、初筛与
            # 复筛队列同一谓词——核验完成前不在当前可筛集合里。
            pending_group_keys: set = set()
            if workflow.has_table(conn, 'title_duplicate_members'):
                pending_group_keys = {row[0] for row in conn.execute(
                    '''SELECT DISTINCT m.zotero_key FROM title_duplicate_members m
                       JOIN title_duplicate_reviews r ON r.review_id=m.review_id
                       WHERE m.imported_in_batch=1
                       AND r.status IN ('pending','undecided')''')}
            # B4a：暂存/撤回去向（§3.3b）、解析行数与解析失败数（D1-24）、
            # 检索状态清单（D1-13）。逐条读成普通 dict/list，事务外只用纯数据。
            staged_records = []
            if workflow.has_table(conn, 'workflow_source_records'):
                staged_records = [dict(row) for row in conn.execute(
                    '''SELECT r.id,r.source_id,r.canonical_key FROM workflow_source_records r
                       WHERE r.state='staged' AND NOT EXISTS(
                         SELECT 1 FROM workflow_import_occurrences o
                         WHERE o.record_id=r.id AND o.disposition IN ('withdrawn','purged'))''')]
            withdrawn_rows = []
            all_occurrences: list = []
            if workflow.has_table(conn, 'workflow_import_occurrences'):
                # D1-83：撤回行的处置理由 + 来源行当时的 ``state``（已激活行被撤回
                # 后仍是 active；撤回时停在暂存的行被置 withdrawn——D1-29）。
                withdrawn_rows = [dict(row) for row in conn.execute(
                    '''SELECT o.occurrence_id,o.record_id,o.disposition,
                              o.disposition_reason,r.state AS record_state,
                              r.canonical_key AS record_key,r.source_id AS record_source
                       FROM workflow_import_occurrences o
                       LEFT JOIN workflow_source_records r ON r.id=o.record_id
                       WHERE o.disposition IN ('withdrawn','purged')
                       ORDER BY o.batch_id,o.file_index,o.row_index''')]
                all_occurrences = [dict(row) for row in conn.execute(
                    'SELECT occurrence_id,record_id,disposition '
                    'FROM workflow_import_occurrences')]
            # D1-83：识别行 / 去重基数的口径（在原始 active 行上按撤回处置过滤）。
            # 预览的 simulate 在同一次派生里模拟归档与撤回效果，保证预览宣布的格
            # 变化与提交后读到的一致。
            flow_withdrawn = list(withdrawn_rows)
            flow_archived = set(_archived_owner_keys(ctx))
            if simulate:
                flow_archived |= {str(key) for key in (simulate.get('archive_add') or ())}
                flow_archived -= {str(key) for key in (simulate.get('archive_remove') or ())}
                # 预览的 ``withdrawn_add`` 行只带 occurrence/record/disposition_reason；
                # 这里补齐来源行的 ``state`` / ``canonical_key``（模拟行在提交后仍
                # 是 active——「撤回时已在识别行」的判据就是来源行状态）。
                by_record = {str(row['id']): row for row in originals}
                for item in (simulate.get('withdrawn_add') or ()):
                    original = by_record.get(str(item.get('record_id'))) or {}
                    flow_withdrawn.append({
                        'occurrence_id': item.get('occurrence_id'),
                        'record_id': item.get('record_id'),
                        'disposition': 'withdrawn',
                        'disposition_reason': item.get('disposition_reason') or '',
                        'record_state': item.get('record_state') or original.get('state'),
                        'record_key': item.get('record_key') or original.get('canonical_key'),
                        'record_source': item.get('record_source') or original.get('source_id')})
                drop = {str(item) for item in (simulate.get('withdrawn_remove') or ())}
                flow_withdrawn = [row for row in flow_withdrawn
                                  if str(row['occurrence_id']) not in drop]
            live_records = _live_record_ids(
                originals, all_occurrences,
                withdrawn_extra=simulate.get('withdrawn_add') if simulate else (),
                withdrawn_remove=simulate.get('withdrawn_remove') if simulate else ())
            flow = _flow_rows(originals, flow_withdrawn, live_records,
                              archived=flow_archived, root=root)
            active = [r for r in originals if r['state'] == 'active' and r['canonical_key']
                      and r['id'] in flow['identified_records']]
            represented = {root(r['canonical_key']) for r in active}
            # 来路完整性只针对**当前活动集合**里的报告（D1-72：已归档报告不进任何
            # 「当前」数字）。唯一来源被撤回后归档的报告保留历史、不再承担来路；
            # 否则去重两格会一直未知、冻结被拦。真正无来路的活动报告仍会暴露。
            provenance_required = active_keys - flow_archived
            complete_provenance = (provenance_required <= represented
                                   and represented <= active_keys)
            counts = Counter(r['source_id'] for r in active)
            catalog = {s['id']: s for s in workflow.sources(ctx.owner_db)}
            unidentified = any(not catalog.get(sid, {}).get('source_type') for sid in counts)
            db_rows, other_rows = [], []
            for sid,n in counts.items():
                source = catalog.get(sid, {})
                kind = source.get('source_type')
                if kind:
                    (db_rows if kind in {'database','register'} else other_rows).append({'source_type': kind, 'name': source['name'], 'n': n, 'source_id':sid})
            record_types = {}
            for r in active:
                record_types.setdefault(root(r['canonical_key']), set()).add(catalog.get(r['source_id'],{}).get('source_type'))
            # A report found in both pathways is counted in the database pathway once.
            other_keys = {k for k,types in record_types.items() if types and None not in types and not types & {'database','register'}}
            db_keys = active_keys - other_keys
            database_records = [r for r in active if catalog.get(r['source_id'],{}).get('source_type') in {'database','register'}]
            dedup_base = [r for r in database_records if r['id'] in flow['dedup_records']]
            other_dedup_base = [r for r in active
                                if catalog.get(r['source_id'], {}).get('source_type')
                                and catalog.get(r['source_id'], {}).get('source_type')
                                not in {'database', 'register'}
                                and r['id'] in flow['dedup_records']]
            duplicate_items, other_duplicate_items = _duplicate_records(
                dedup_base, other_dedup_base, root)
            duplicate_count = len(duplicate_items) if complete_provenance and not unidentified else None
            other_duplicate_count = len(other_duplicate_items) if complete_provenance and not unidentified else None
            if duplicate_count is None:
                duplicate_items, other_duplicate_items = [], []
            # 一份报告可以挂多项研究（B3a 复合键）：必须按 multimap 聚合，
            # 原先的单值 dict 会静默只保留最后一个研究（DESIGN-B3 §A.1 #10）。
            group_links: dict[str, set[str]] = {}
            link_simulation = simulate or {}
            removed_studies = set(link_simulation.get('study_links_remove_studies', ()))
            removed_links = set(link_simulation.get('study_links_remove', ()))
            if workflow.has_table(conn, 'review_reports'):
                for key, study in conn.execute(
                        'SELECT zotero_key,study_id FROM review_reports ORDER BY study_id'):
                    if study not in removed_studies and (key, study) not in removed_links:
                        group_links.setdefault(key, set()).add(study)
            for key, study in link_simulation.get('study_links_add', ()):
                group_links.setdefault(key, set()).add(study)
            parsed_rows = [{'id': row[0]} for row in conn.execute(
                'SELECT id FROM workflow_source_records ORDER BY filename,row_index,id')] \
                if workflow.has_table(conn, 'workflow_source_records') else None
            parse_failed = None
            parse_failed_complete = False
            if workflow.has_table(conn, 'workflow_import_batch_meta'):
                meta = [row[0] for row in conn.execute(
                    'SELECT parse_failed_count FROM workflow_import_batch_meta')]
                if meta and all(value is not None for value in meta):
                    parse_failed = int(sum(meta))
                    parse_failed_complete = True
            retrieval_rows = []
            if workflow.has_table(conn, 'review_report_retrieval'):
                retrieval_rows = [tuple(row) for row in conn.execute(
                    'SELECT report_id,status FROM review_report_retrieval '
                    'ORDER BY report_id')]
    except sqlite3.DatabaseError as exc:
        # S4：task_metrics 端点无局部兜底——connect/has_table/只读查询的
        # sqlite 族故障收敛为 typed 503，不再逃逸全局通用 500。
        raise _storage_unavailable(exc) from exc
    # P22（C11）：team 模式改走当前团队投影（每键 F1/可信当前意见/按键
    # attestation；完成条目保留完成时结论，新名单只作用于未完成——
    # 2026-11-15 裁定锚）。runtime 缺席（旧直调方）回落原 outcomes 路径。
    team_projection = None
    if mode == 'team' and ctx.task_kind == 'team' and runtime is not None:
        from custom_backend.team_current_results import (
            outcomes_from_current_team)
        from custom_backend.team_screening_runtime import (
            TeamFlowUnavailableError)
        try:
            team_projection = _team_current_projection_or_403(
                runtime, ctx, tuple(sorted(active_keys)), owner_preview=owner_preview)
        except TeamFlowUnavailableError as exc:
            # N4：typed 503（如 legacy F2 未登记 → completion_source_
            # unresolved），不逃逸成通用 500。
            raise _team_flow_http(exc) from exc
        first, first_unresolved, second, second_unresolved = \
            outcomes_from_current_team(team_projection, domain=active_keys)
    elif owner_preview is not None and Path(ctx.actor_db).resolve() == Path(ctx.owner_db).resolve():
        first = _split_preview_decisions(owner_preview, 'decisions')
        second = _split_preview_decisions(owner_preview, 'stage2_decisions')
        first_unresolved = second_unresolved = 0
    else:
        first, first_unresolved = outcomes(ctx, 'stage1', mode)
        second, second_unresolved = outcomes(ctx, 'stage2', mode)
    first = {k:v for k,v in first.items() if k in active_keys}
    # 重新核验中的同名组成员不在当前可筛集合里：组上早先的初筛决定仍可审计，
    # 但不进入当前的已筛 / 拟获取 / 纳入数字（与 /progress 同口径）。
    first = {k:v for k,v in first.items() if k not in pending_group_keys}
    sought = {k for k,v in first.items() if v['decision'] in {'include','maybe'}}
    # D1-72 / 任务书 §3.6：已归档报告不在「拟获取」集合里。同一拟获取集合派生的
    # 旧字段一律随之排除（逐个列出）：reports_sought_db、reports_sought_other、
    # reports_assessed_db、reports_assessed_other、reports_not_retrieved_db（分母），
    # 以及由 second→included 派生的 reports_of_included_studies / studies_included。
    # 归档键读失败 → 503（D1-32），不静默放行。``flow_archived`` 已在上面按
    # simulate 叠加算好（同一次读取，不重复开库）。
    archived_owner = set(flow_archived)
    if simulate and simulate.get('withdrawn_add'):
        withdrawn_rows = list(withdrawn_rows) + list(simulate['withdrawn_add'])
    if simulate and simulate.get('withdrawn_remove'):
        drop = {str(item) for item in simulate['withdrawn_remove']}
        withdrawn_rows = [row for row in withdrawn_rows
                          if str(row['occurrence_id']) not in drop]
    sought -= archived_owner
    # 检索记录写明「未获取」的拟获取报告凭这条记录就算处理完毕：不评估、不
    # 计入全文排除与理由（即使早先的强制流程在它上面留过全文决定），只计入
    # 「未获取」格——拟获取 − 未获取 = 评估。
    not_retrieved_reports = _not_retrieved_keys(retrieval_rows, sought)
    second = {k:v for k,v in second.items()
              if k in sought and k not in not_retrieved_reports}
    included = {k for k,v in second.items() if v['decision']=='include'}
    full_pending = sum(v['decision']=='maybe' for v in second.values())
    # D1-72 / §3.3c：已归档报告不计入任何「当前」数字（初筛/排除/待评估……）。
    first_live = {k: v for k, v in first.items() if k not in archived_owner}
    active_live = active_keys - archived_owner - pending_group_keys
    pending_group_records = len(pending_group_keys & (active_keys - archived_owner))
    # 核验完成前含未核对数据，只能算草稿：不因这些记录「不计入待筛」而变成可冻结。
    ready = (not pending_group_records and len(first_live)==len(active_live)
             and not first_unresolved and not second_unresolved
             and not full_pending and (sought - not_retrieved_reports) <= set(second))
    warnings = []
    if not complete_provenance: warnings.append('Original import counts need confirmation for legacy records.')
    if unidentified: warnings.append('Confirm source types before applying identification counts.')
    if not ready: warnings.append('Screening is incomplete. Task metrics are a draft, not a final flow.')
    warnings.append('Retrieval failures cannot be inferred from reports awaiting assessment.')
    # D1-13 / B3b-2 §3.6：``reports_not_retrieved_db`` 由迁移 15 的检索状态派生。
    # 拟获取集合 = 初筛 sought 键（include/maybe）**排除已归档**（D1-72）。
    # 从未记录 → None（不伪零）；部分记录 → 计数 + certain=false；全部记录 →
    # 计数 + certain=true。派生失败（库只读打不开/缺表）按「从未记录」如实降级。
    not_retrieved, not_retrieved_certain = _not_retrieved_metrics(
        ctx, archived_owner, sought)
    if team_projection is not None:
        # P22：投影侧诊断如实上抛（来源坏/意见不全不伪空、不排除）。
        if team_projection['counts']['unavailable']:
            warnings.append('Some team completion sources are unreadable; affected records are reported, not excluded.')
        if team_projection['counts']['partial']:
            warnings.append('Some records are awaiting member votes (partial team completion, not a team conclusion).')
    fields = {'identified_rows_db': db_rows, 'identified_rows_other': other_rows,
              'sources_scope': 'db_reg_other' if other_rows else 'db_reg',
              'duplicates_removed': duplicate_count,
              # R6-F9（r8 复审回退 db-only）：records_screened/初筛排除按
              # **数据库/注册库列键域**（db_keys）计——该字段的第二消费方
              # 「任务指标导入表单」把这两个数填进 PRISMA 数据库列字段，
              # R2/R3 按数据库列勾稽；并入 other-only 键曾使导入表单直接
              # R2/R3 error（导出被阻断，实测 records_screened=2 vs
              # identified_rows_db=1）。任务页与 CLI 的跨口径对齐（CLI 计
              # 全部决策行）属产品仲裁项，见 r7 指示文档 F9 条目。
              'records_screened': len(db_keys & set(first_live)),
              'records_excluded_screening': sum(v['decision']=='exclude' for k,v in first_live.items() if k in db_keys),
              'reports_sought_db': len(sought & db_keys), 'reports_sought_other': len(sought & other_keys),
              'reports_assessed_db': len(set(second) & db_keys), 'reports_assessed_other': len(set(second) & other_keys),
              'reports_of_included_studies': len(included) if ready else None,
              'studies_included': len({sid for k in included for sid in group_links.get(k, ())}) if ready and included <= set(group_links) else None,
              'reports_not_retrieved_db': not_retrieved,
              'reports_not_retrieved_other': None}
    # D1-13 / B3b-2 §3.6：可判定的覆盖标志（B4 的 cells 据此给 certain）。
    payload_extra = {'reports_not_retrieved_certain': not_retrieved_certain}
    for field,rows,scope in [('screening_exclusion_reasons',first_live,db_keys),('exclusion_reasons_db',second,db_keys),('exclusion_reasons_other',second,other_keys)]:
        tally = Counter(v.get('exclusion_reason','').strip() for k,v in rows.items() if k in scope and v['decision']=='exclude')
        fields[field] = [{'reason':reason,'n':n} for reason,n in tally.items() if reason]
        if tally.get(''): warnings.append('Some exclusion reasons need confirmation.')
    if fields['studies_included'] is None: warnings.append('Enter a study count or confirm study grouping.')
    payload = {'fields': fields, 'warnings': list(dict.fromkeys(warnings)), 'task_kind':ctx.task_kind,
            'mode':mode, 'version':workflow.settings(ctx.owner_db)['version'], 'complete':ready,
            'pending':{'unscreened':len(active_live-set(first_live)),
                       'team_unresolved':first_unresolved+second_unresolved,
                       'fulltext_unresolved':full_pending,
                       'staged_records':len(staged_records),
                       'title_review_pending_records':pending_group_records},
            'sources':list(catalog.values()), 'coverage_complete':complete_provenance and not unidentified,
            **payload_extra}
    if team_projection is not None:
        # P22：当前团队投影计数（eligible/blocked 含 partial/unavailable/
        # known_total 锚；owner 域无法确定总数用 null——_owner_active_keys
        # 侧 None 时这里不会到达（summary 的 active_keys 恒可定））。
        payload['current_team'] = {
            'counts': team_projection['counts'],
            'roster_required': list(team_projection['roster']['required']),
            'completion_required_uids': list(
                team_projection['roster']['completion_required_uids'])}
    # ------------------------------------------------------------------
    # B4a：逐格 / 问题 / 状态 / 快照引用
    # ------------------------------------------------------------------
    cells = _derive_cells(
        fields=fields, db_rows=db_rows, other_rows=other_rows, active=active,
        catalog=catalog, articles=articles, active_keys=active_keys,
        db_keys=db_keys, other_keys=other_keys, first=first, second=second,
        sought=sought, included=included, group_links=group_links,
        archived=archived_owner, not_retrieved=not_retrieved,
        not_retrieved_certain=not_retrieved_certain, ready=ready,
        complete_provenance=complete_provenance, unidentified=unidentified,
        staged_records=staged_records, withdrawn_rows=withdrawn_rows,
        parsed_rows=parsed_rows, parse_failed=parse_failed,
        parse_failed_complete=parse_failed_complete,
        retrieval_rows=retrieval_rows,
        flow_destination=flow['destination'],
        other_duplicate_count=other_duplicate_count,
        duplicate_items=duplicate_items, other_duplicate_items=other_duplicate_items)
    # 人工核准：本次请求显式给出的 manual_cells 优先；否则沿用最近一次冻结
    # 里的人工值（可追溯：basis 记录了理由、确认人与所依据的 context_version）。
    if manual_cells is None:
        manual_cells = _latest_manual_cells(ctx, mode)
    if manual_cells:
        try:
            cells = _apply_manual(cells, manual_cells)
        except HTTPException:
            cells = cells
    cells.append(_difference_cell(cells))
    issues: list[dict] = []
    by_id = {cell['cell_id']: cell for cell in cells}
    if not ready:
        issues.append(_issue('screening_incomplete', 'block',
                             pending=payload['pending']))
    if pending_group_records:
        issues.append(_issue('title_review_pending', 'block',
                             records=pending_group_records))
    if unidentified:
        issues.append(_issue('source_type_unknown', 'warn',
                             sources=[row['source_id'] for row in active
                                      if not catalog.get(row['source_id'], {}).get('source_type')][:20]))
    if not complete_provenance:
        issues.append(_issue('provenance_incomplete', 'warn',
                             missing=sorted(provenance_required - represented)[:20]))
    pending_grouping = sorted(key for key in included if key not in group_links)
    if pending_grouping:
        issues.append(_issue('included_study_pending_confirmation', 'warn',
                             report_ids=pending_grouping[:20],
                             count=len(pending_grouping)))
    if not_retrieved is None:
        issues.append(_issue('not_retrieved_not_recorded', 'info',
                             sought=len(sought)))
    if parse_failed is None:
        issues.append(_issue('parse_failed_unknown', 'info'))
    for cell_id in MANUAL_CELLS:
        if by_id.get(cell_id, {}).get('value') is None:
            issues.append(_issue('manual_value_missing', 'info', cell_id=cell_id))
    if team_projection is not None:
        counts_team = team_projection['counts']
        if counts_team.get('unavailable'):
            issues.append(_issue('library_unavailable', 'warn',
                                 count=counts_team['unavailable']))
        if counts_team.get('partial'):
            issues.append(_issue('team_partial_completion', 'warn',
                                 count=counts_team['partial']))
    if not_retrieved is not None and not not_retrieved_certain:
        issues.append(_issue('retrieval_coverage_incomplete', 'warn',
                             scope=len(sought)))
    # D1-83 算术自检：Σ识别 = Σ去重 + Σ参与减法的去向格 + 活动报告数。
    # 活动报告数取**目录侧**的非重复、未归档文章数（独立于来源行，才有判别力）。
    # 活动报告数 = 识别行覆盖的非重复报告数，**排除已归档报告**（D1-72：归档
    # 报告离开活动集合，它的来源行按去向格计一次）。恒等式正常闭合；一旦同一
    # 行被重复计入（既留在去重基数、又进去向格）就破，正是 D1-83 要防的错误。
    flow_check = _flow_arithmetic(
        cells, active_reports=(
            len({root(r['canonical_key']) for r in active
                 if root(r['canonical_key']) not in archived_owner})
            if complete_provenance else None),
        complete_provenance=complete_provenance, unidentified=unidentified)
    payload['flow_arithmetic'] = {'status': flow_check['status'],
                                  **flow_check['params']}
    if flow_check['status'] == 'mismatch':
        issues.append(_issue('flow_arithmetic_mismatch', 'block',
                             **flow_check['params']))
    elif flow_check['status'] == 'not_checkable':
        issues.append(_issue('flow_arithmetic_not_checkable', 'info',
                             **flow_check['params']))
    tentative = []
    if unidentified or not complete_provenance:
        tentative.append('identification')
    if not_retrieved is not None and not not_retrieved_certain:
        tentative.append('retrieval')
    if team_projection is not None and (team_projection['counts'].get('partial')
                                       or team_projection['counts'].get('unavailable')):
        tentative.append('team')
    study_ids = sorted({sid for key in included
                        for sid in group_links.get(key, ())}) \
        if ready and included <= set(group_links) else None
    report_ids = sorted(included) if ready else None
    # 冻结后数据变过 → requires_review：与最近一次同模式冻结逐格比对。
    latest = _latest_snapshot_cells(ctx, mode)
    cells_public = _public_cells(cells)
    latest_matches = bool(latest) and (
        _cells_fingerprint(latest.get('cells') or []) == _cells_fingerprint(cells_public)
        and (latest.get('study_ids') or []) == (study_ids or [])
        and (latest.get('report_ids') or []) == (report_ids or []))
    review_status = _review_status(
        cells, pending=payload['pending'], ready=ready, tentative=tentative,
        latest_matches=latest_matches, has_latest=bool(latest))
    snapshot_id = latest.get('snapshot_id') if (latest and latest_matches) else None
    if review_status != 'current':
        # 「current」是冻结后的确认态；未冻结/有差异时快照引用如实为空。
        snapshot_id = None if review_status != 'current' else snapshot_id
    try:
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            token = _context_token(conn, ctx)
    except sqlite3.DatabaseError as exc:
        raise _storage_unavailable(exc) from exc
    payload['context_version'] = token
    payload['snapshot_id'] = snapshot_id
    payload['review_status'] = review_status
    payload['cells'] = _public_cells(cells)
    payload['issues'] = issues
    payload['study_ids'] = study_ids
    payload['report_ids'] = report_ids
    # B4b-1 R1 §5：纳入口径标记（前端据以区分草稿口径与快照口径）。
    from coscreen.included_reports import INCLUDED_SET_CALIBER
    payload['included_set_caliber'] = INCLUDED_SET_CALIBER
    if with_items:
        payload['_cell_items'] = {cell['cell_id']: list(cell.get('_items') or [])
                                  for cell in cells}
    return payload


def preview_cell_values(ctx, runtime, mode: str, simulate=None):
    """更正预览用：按**读端点的同一口径**（mode + runtime）算 ``{cell_id: 值}``。

    整改 R1 建议 2：团队任务里预览不能按 personal 口径推算（属主个人 decisions
    与团队投影是两套数），否则预览宣布的 ``metric_changes`` 与 team 模式的
    ``cells`` 不一致。调用方（预览端点）把本函数作为 ``cell_values`` 传给
    ``review_corrections.plan``。

    整改 R2 第 III 部分：**统一收窄异常**——
    * 存储故障（``sqlite3.DatabaseError``，本模块已在 ``summary`` 里译成 503 的
      ``HTTPException``）与团队投影不可用（``TeamFlowUnavailableError`` → 503）
      原样抛出，与读端点同一个状态码（D1-32：读失败不静默放行；不重试就伪装成
      「没有变化」是错的）；
    * 只有「当前身份无权读团队数字」（403）降级为 ``None``——预览仍 200，
      ``metric_changes: null``，另加一条 `metric_changes_unavailable` issue；
    * 编程错误直接冒到 500，不被吞（禁止 ``except Exception``）。

    返回 ``None`` = 不可用；``{}`` = 可读但没有格（调用方按「确无变化」处理）。
    """
    try:
        split = (simulate or {}).get('split_report')
        if split is None:
            payload = summary(ctx, mode, runtime=runtime, simulate=simulate)
        else:
            from coscreen.review_corrections import split_preview_library
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as source, \
                    closing(sqlite3.connect(':memory:')) as preview:
                split_preview_library(source, preview, split, ctx.owner_db, str(ctx.user['user_id']))
                payload = summary(ctx, mode, runtime=runtime, owner_preview=preview)
    except HTTPException as exc:
        # 403 = 当前身份无权读团队数字（既有读门）→ 降级，不算存储故障。
        if exc.status_code == 403:
            return None
        raise                     # 503 等存储故障 → 原样抛（与读端点同码）
    return {cell['cell_id']: cell['value'] for cell in payload.get('cells') or []}


def _context_token(conn, ctx) -> str | None:
    """沿用更正命令的同一个不透明读版本（只读；不另造）。

    旧直调方（``SimpleNamespace(owner_db=…, actor_db=…, task_kind=…,
    can_manage=…)``，如既有口径回归用例）没有 ``info``：此时无任务目录可算
    读版本，如实给 ``null``（不伪造版本、也不 500）。
    """
    from coscreen import review_corrections as corrections
    info = getattr(ctx, 'info', None)
    task_dir = getattr(info, 'dir', None)
    if task_dir is None:
        return None
    return corrections.context_version(conn, task_dir, ctx.owner_db)['token']


def _reconcilable(payload: dict) -> bool:
    """可冻结：没有 ``block`` 级问题、没有待激活暂存行、必填格都有数且确定。"""
    if any(issue['severity'] == 'block' for issue in payload.get('issues') or []):
        return False
    # 整改 R1 1.1：筛选完成后新导入的行停在待激活时不得冻结——批次一激活，
    # 当前全部格都会变（含未核对数据只能算草稿）。
    if (payload.get('pending') or {}).get('staged_records'):
        return False
    by_id = {cell['cell_id']: cell for cell in payload.get('cells') or []}
    for cell_id in MANDATORY_CELLS:
        if not _cell_known(by_id.get(cell_id)):
            return False
        if not by_id[cell_id]['certain'] and by_id[cell_id]['value'] is not None:
            return False
    return True


def _blockers(payload: dict) -> list[dict]:
    """冻结被拒时的待处理事项（逐项可机读）。"""
    by_id = {cell['cell_id']: cell for cell in payload.get('cells') or []}
    blockers = [{'code': issue['code'], 'severity': issue['severity'],
                 'params': issue.get('params') or {}}
                for issue in payload.get('issues') or []
                if issue['severity'] in ('block', 'warn')]
    # 整改 R1 1.1：待激活暂存行单列一条 block（带条数），与格级阻碍区分。
    staged = (payload.get('pending') or {}).get('staged_records') or 0
    if staged:
        blockers.append({'code': 'staged_records_pending', 'severity': 'block',
                         'params': {'staged_records': int(staged)}})
    for cell_id in MANDATORY_CELLS:
        cell = by_id.get(cell_id)
        if not _cell_known(cell):
            blockers.append({'code': 'cell_unknown', 'severity': 'block',
                             'params': {'cell_id': cell_id}})
            continue
        if not cell['certain'] and cell['value'] is not None:
            blockers.append({'code': 'cell_uncertain', 'severity': 'warn',
                             'params': {'cell_id': cell_id,
                                        'issue_codes': cell['issue_codes']}})
    return blockers


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------

class SnapshotBody(BaseModel):
    """冻结请求（契约 §1 ``POST prisma-metrics/snapshots``）。"""
    model_config = ConfigDict(extra='forbid')
    context_version: str = Field(min_length=1, max_length=256)
    mode: Literal['reviewer', 'team'] = 'reviewer'
    manual_cells: list[dict] = Field(default_factory=list, max_length=200)


class ManualCell(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cell_id: str = Field(min_length=1, max_length=64)
    value: int = Field(ge=0)
    basis: str = Field(min_length=1, max_length=2000)


def _validate_manual_cells(items) -> list[dict]:
    cleaned = []
    for raw in items or []:
        try:
            cell = ManualCell(**raw)
        except Exception as exc:  # pydantic ValidationError → 422
            raise HTTPException(422, {'code': 'invalid_command',
                                      'params': {'field': 'manual_cells'}}) from exc
        cleaned.append(cell.model_dump())
    return cleaned


def _encode_cursor(payload: dict) -> str:
    import base64
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _decode_cursor(value: str) -> dict:
    import base64
    padding = '=' * (-len(value) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(value + padding))
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise HTTPException(422, {'code': 'invalid_command',
                                  'params': {'field': 'cursor'}}) from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, {'code': 'invalid_command',
                                  'params': {'field': 'cursor'}})
    return payload


def _query_value(value, kind, default):
    """直调端点（不经 FastAPI 解析）时把 ``Query(...)`` 占位还原为缺省值。

    既有回归用例直接调用 endpoint 函数（零 HTTP 层），未传的参数拿到的是
    FastAPI 的 ``Query`` 对象而不是它的缺省值；这里统一还原，避免把占位对象
    当成「指定了该参数」。
    """
    return value if isinstance(value, kind) else default


def register_prisma_task_metrics(app, require_user):
    runtime = app.state.review_workflow

    def _context(task_id, user, *, ctx=None):
        if ctx is None:
            ctx = runtime.context(task_id, user)
        with runtime.lock(ctx.info.task_id):
            try:
                # Initialise the shared import and receipt schemas before
                # issuing a context token used later by freeze.
                from coscreen import review_imports, review_corrections
                review_imports.migrate(ctx.owner_db)
                review_corrections.migrate(ctx.owner_db)
                snapshots.migrate(ctx.owner_db)
            except sqlite3.DatabaseError as exc:
                raise _storage_unavailable(exc) from exc
        return ctx

    def _require_freeze(ctx, user):
        """冻结权限：属主或相应裁决权；只读/降级 → 409 ``task_read_only``。"""
        if ctx.info.degraded:
            raise HTTPException(409, {'code': 'task_read_only', 'params': {}})
        from coscreen import task_collaboration as collab
        if ctx.task_kind == 'team':
            try:
                allowed = collab.authorize_team_action(
                    ctx.collaboration_db, user['user_id'], 'consensus:write',
                    task_id=ctx.info.task_id)
            except collab.TeamRoleGateError as exc:
                raise HTTPException(exc.status, {
                    'error_code': exc.code, 'message_key': exc.message_key,
                    'params': exc.params, 'details': str(exc),
                    'message': str(exc)}) from exc
            if not allowed:
                raise HTTPException(403, {'code': 'forbidden', 'params': {}})
            policy = workflow.settings(ctx.owner_db)
            if any(policy['stages'][stage]['mode'] != 'paused'
                   for stage in ('screen', 'fulltext', 'coding')):
                raise HTTPException(409, {'code': 'stage_locked', 'params': {}})
        elif not ctx.can_manage:
            raise HTTPException(403, {'code': 'forbidden', 'params': {}})

    @app.get('/api/tasks/{task_id}/prisma-metrics/records')
    def metric_records(task_id: str, mode: Literal['reviewer','team']='reviewer',
                       snapshot_id: str | None = Query(default=None, max_length=128),
                       cell_id: str | None = Query(default=None, max_length=64),
                       limit: int = Query(default=50, ge=1, le=100),
                       cursor: str | None = Query(default=None),
                       user: dict=Depends(require_user)):
        """记录清单：``cell_id`` 时按快照/当前派生分页（JSON）；否则是 CSV 导出。

        D1-88：CSV 导出不支持指定快照——冻结快照只存了每格的记录清单，没有
        CSV 的来源信息与当前结论等列。不带 ``cell_id`` 却给了 ``snapshot_id``
        时返回 422（``invalid_command`` / ``csv_export_not_available_for_snapshot``），
        绝不静默退回当前数据；冻结快照的记录请用带 ``cell_id`` 的 JSON 分页读取。
        """
        runtime=app.state.review_workflow
        # R6-C3（复审扫尾）：锁键用规范 task_id（尾点别名不得分键）
        task_id=runtime.task_lookup(task_id).task_id
        # 既有回归用例直调本函数（零 HTTP 层）：未传参数拿到 Query 占位对象，
        # 统一还原为缺省值（缺省即 CSV 模式、无快照、无游标）。
        snapshot_id = _query_value(snapshot_id, str, None)
        cell_id = _query_value(cell_id, str, None)
        limit = _query_value(limit, int, 50)
        cursor = _query_value(cursor, str, None)
        with runtime.lock(task_id):
            ctx=runtime.context(task_id,user)
            # B4a：``cell_id`` 给定时走 JSON 分页（冻结快照或当前派生的清单）；
            # 否则保持既有 CSV 导出模式（逐字节不变）。
            if cell_id is not None:
                return _records_json(runtime, ctx, user, mode=mode,
                                     cell_id=cell_id, snapshot_id=snapshot_id,
                                     limit=limit, cursor=cursor)
            if snapshot_id is not None:
                # D1-88：CSV 导出（不带 ``cell_id``）不支持指定快照——冻结快照
                # 只存了每格的记录清单，没有 CSV 的十二列，无法按快照重放。
                # 不得静默退回当前数据：明确 422。团队任务先过团队读门（无权
                # 读者仍 403，且不泄露快照是否存在）；本判断不依赖快照存在性。
                if mode == 'team' and ctx.task_kind == 'team':
                    require_team_read(ctx)
                raise HTTPException(422, {
                    'code': 'invalid_command',
                    'params': {'field': 'snapshot_id',
                               'reason': 'csv_export_not_available_for_snapshot'}})
            if mode == 'team' and ctx.task_kind == 'team':
                # P22：records 的 team 投影（初始/全文两列=当前团队结论；
                # 来源坏键空结论＋unavailable 计数，不伪空排除）。N4：
                # typed 错误（含 F2 未登记）→503，不逃逸通用 500。
                from custom_backend.team_screening_runtime import (
                    TeamFlowUnavailableError)
                try:
                    domain = _owner_active_keys(ctx)
                    projection = _team_current_projection_or_403(
                        runtime, ctx,
                        tuple(sorted(domain)) if domain is not None else ())
                except TeamFlowUnavailableError as exc:
                    raise _team_flow_http(exc) from exc
                from custom_backend.team_current_results import (
                    outcomes_from_current_team)
                first, _, second, _ = outcomes_from_current_team(
                    projection, domain=domain)
            else:
                first,_=outcomes(ctx,'stage1',mode)
                second,_=outcomes(ctx,'stage2',mode)
            catalog={s['id']:s for s in workflow.sources(ctx.owner_db)}
            output=io.StringIO(newline='');writer=csv.writer(output)
            writer.writerow(['source_record_id','source_id','source_name','source_type','filename','row_index','state',
                             'canonical_key','original_title','initial_outcome','fulltext_outcome','metric_mode'])
            try:
                with closing(workflow.connect(ctx.owner_db,read_only=True)) as conn:
                    articles={r[0]:r[1] for r in conn.execute('SELECT zotero_key,is_duplicate_of FROM articles')}
                    rows=conn.execute('SELECT * FROM workflow_source_records ORDER BY filename,row_index,id') if workflow.has_table(conn,'workflow_source_records') else []
                    # 原始副本走统一入口（review_imports.record_copies）：列里有内容就
                    # 用列里的，列是空串就按文献行现建。整批记录先把行投影出来（不把
                    # 两个大 JSON 文本攥在手里），再分批取副本，语句数不随条数增长。
                    projected=[]
                    for row in rows:
                        key=row['canonical_key'];seen=set()
                        while key in articles and articles[key] and key not in seen:
                            seen.add(key);key=articles[key]
                        projected.append((row['id'],key,row['source_id'],row['filename'],row['row_index'],row['state']))
                    for start in range(0,len(projected),_COPY_BATCH):
                        chunk=projected[start:start+_COPY_BATCH]
                        # 只要原始副本：另一份不读出库、不解析（结果逐字节不变）。
                        copies=review_imports.record_copies(conn,[item[0] for item in chunk],only='original_json')
                        for record_id,key,source_id,filename,row_index,state in chunk:
                            original=copies[record_id]['original_json'];source=catalog.get(source_id,{})
                            values=[record_id,source_id,source.get('name',''),source.get('source_type',''),filename,row_index,state,key or '',
                                    original.get('title',''),first.get(key,{}).get('decision',''),second.get(key,{}).get('decision',''),mode]
                            # Treat source-supplied strings as text in spreadsheet applications.
                            writer.writerow(["'"+value if isinstance(value,str) and value.startswith(('=','+','-','@','\t','\r')) else value for value in values])
            except sqlite3.DatabaseError as exc:
                # S4：records 端点 connect/has_table/只读查询 sqlite 族 → 503。
                raise _storage_unavailable(exc) from exc
            return Response('\ufeff'+output.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="prisma-task-records.csv"','Cache-Control':'no-store'})

    def _records_json(runtime, ctx, user, *, mode, cell_id, snapshot_id, limit, cursor):
        """``GET prisma-metrics/records?cell_id=``：某格计入了哪些对象。

        整改 R1 建议 3：团队读门先于任何快照存在性判定——无权用户不得借
        404 与 403 的差异探测某个 ``snapshot_id`` 是否存在。
        """
        if mode == 'team' and ctx.task_kind == 'team':
            _require_team_read(ctx)
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                if snapshot_id is not None:
                    frozen = snapshots.load_snapshot(conn, snapshot_id)
                    if frozen is None:
                        raise HTTPException(404, {'code': 'not_found',
                                                  'params': {'snapshot_id': snapshot_id}})
                    if frozen.get('mode') != mode:
                        raise HTTPException(404, {'code': 'not_found',
                                                  'params': {'snapshot_id': snapshot_id}})
                    if not frozen.get('cells'):
                        raise HTTPException(409, {'code': 'snapshot_expired',
                                                  'params': {'snapshot_id': snapshot_id}})
                token = _context_token(conn, ctx)
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc
        if snapshot_id is not None:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                cells = [cell['cell_id'] for cell in frozen.get('cells') or []]
                if cell_id not in cells:
                    raise HTTPException(404, {'code': 'not_found',
                                              'params': {'cell_id': cell_id}})
                after_seq = _cursor_seq(cursor, token, mode, cell_id, snapshot_id)
                items, next_seq = snapshots.records_for_cell(
                    conn, snapshot_id, cell_id, after_seq=after_seq, limit=limit)
            next_cursor = None
            if next_seq is not None:
                next_cursor = _encode_cursor({
                    'v': token, 'm': mode, 'c': cell_id, 's': snapshot_id,
                    'n': next_seq})
            return {'snapshot_id': snapshot_id, 'items': items,
                    'next_cursor': next_cursor}
        # 当前（未冻结）派生：按同一批事实现算清单；游标绑定 context_version。
        payload = summary(ctx, mode, runtime=runtime, with_items=True)
        items_by_cell = payload.pop('_cell_items', {})
        if cell_id not in {cell['cell_id'] for cell in payload['cells']}:
            raise HTTPException(404, {'code': 'not_found',
                                      'params': {'cell_id': cell_id}})
        after_seq = _cursor_seq(cursor, token, mode, cell_id, None)
        all_items = items_by_cell.get(cell_id) or []
        window = all_items[after_seq:after_seq + limit]
        next_cursor = None
        if after_seq + limit < len(all_items):
            next_cursor = _encode_cursor({
                'v': token, 'm': mode, 'c': cell_id, 's': None,
                'n': after_seq + limit})
        return {'snapshot_id': None,
                'items': [_public_record_item(item) for item in window],
                'next_cursor': next_cursor}

    def _public_record_item(item: dict) -> dict:
        return {'cell_id': item.get('cell_id', ''),
                'object_kind': item['object_kind'],
                'object_id': item['object_id'],
                'record_id': item['object_id'] if item['object_kind'] == 'record' else None,
                'occurrence_id': item['object_id'] if item['object_kind'] == 'occurrence' else None,
                'report_id': item['object_id'] if item['object_kind'] == 'report' else None,
                'study_id': item['object_id'] if item['object_kind'] == 'study' else None,
                'reason': item.get('reason') or '',
                'counted': bool(item.get('counted', 1))}

    def _cursor_seq(cursor, token, mode, cell_id, snapshot_id) -> int:
        if not cursor:
            return 0
        payload = _decode_cursor(cursor)
        if (payload.get('v') != token or payload.get('m') != mode
                or payload.get('c') != cell_id
                or payload.get('s') != snapshot_id):
            raise HTTPException(409, {'code': 'stale_cursor',
                                      'params': {'context_version': token}})
        try:
            return int(payload['n'])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, {'code': 'invalid_command',
                                      'params': {'field': 'cursor'}}) from exc

    def _require_team_read(ctx):
        # B4b-1 R1：复用模块级同一判定（不复制权限判断）。
        require_team_read(ctx)

    @app.get('/api/tasks/{task_id}/prisma-metrics')
    def task_metrics(task_id: str, mode: Literal['reviewer','team']='reviewer',
                     snapshot_id: str | None = Query(default=None, max_length=128),
                     user: dict=Depends(require_user)):
        runtime=app.state.review_workflow
        # R6-C3（复审扫尾）：锁键用规范 task_id（尾点别名不得分键）
        task_id=runtime.task_lookup(task_id).task_id
        snapshot_id = _query_value(snapshot_id, str, None)
        with runtime.lock(task_id):
            ctx=runtime.context(task_id,user)
            # Legacy and degraded tasks retain their existing read-only path;
            # they cannot freeze a new snapshot.
            if ctx.owner is not None and not ctx.info.degraded:
                ctx=_context(task_id,user,ctx=ctx)
            if snapshot_id is not None:
                return _frozen_metrics(ctx, user, mode, snapshot_id)
            return summary(ctx,mode,runtime=runtime)

    def _frozen_metrics(ctx, user, mode, snapshot_id):
        """``GET ?snapshot_id=``：只读该快照，绝不悄悄换成当前版本。"""
        if mode == 'team' and ctx.task_kind == 'team':
            _require_team_read(ctx)
        try:
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                frozen = snapshots.load_snapshot(conn, snapshot_id)
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc
        if frozen is None:
            raise HTTPException(404, {'code': 'not_found',
                                      'params': {'snapshot_id': snapshot_id}})
        if frozen.get('mode') != mode:
            raise HTTPException(404, {'code': 'not_found',
                                      'params': {'snapshot_id': snapshot_id}})
        if not frozen.get('cells'):
            # 快照行缺逐格（残缺/不可重现）：明确告诉调用方换一版，不换当前值。
            raise HTTPException(409, {'code': 'snapshot_expired',
                                      'params': {'snapshot_id': snapshot_id}})
        frozen['snapshot_id'] = snapshot_id
        return frozen

    @app.post('/api/tasks/{task_id}/prisma-metrics/snapshots')
    def freeze_snapshot(task_id: str, body: SnapshotBody,
                        response: Response,
                        idempotency_key: str | None = Header(
                            default=None, alias='Idempotency-Key', max_length=200),
                        user: dict = Depends(require_user)):
        runtime = app.state.review_workflow
        task_id = runtime.task_lookup(task_id).task_id
        if not idempotency_key:
            raise HTTPException(422, {'code': 'invalid_command',
                                      'params': {'field': 'Idempotency-Key'}})
        from coscreen import review_corrections as corrections
        manual = _validate_manual_cells(body.manual_cells)
        for item in manual:
            if item['cell_id'] not in MANUAL_CELLS and item['cell_id'] not in MANDATORY_CELLS:
                raise HTTPException(422, {'code': 'invalid_command',
                                          'params': {'field': 'manual_cells',
                                                     'cell_id': item['cell_id']}})
        request_sha = corrections.canonical_request(
            {'context_version': body.context_version, 'mode': body.mode,
             'manual_cells': manual})
        ctx = _context(task_id, user)
        _require_freeze(ctx, user)
        # 幂等重放：同一主体 + 同键 + 同规范请求 → 同一快照对象。
        with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
            existing = corrections.operation_by_key(
                conn, str(user['user_id']), idempotency_key)
        if existing is not None:
            if (str(existing['task_id']) != str(ctx.info.task_id)
                    or str(existing['kind']) != 'prisma_snapshot'
                    or existing['request_sha256'] != request_sha):
                raise HTTPException(409, {'code': 'idempotency_conflict',
                                          'params': {}})
            keys = existing.keys()
            stored = json.loads((existing['result_json'] if 'result_json' in keys
                                 else '{}') or '{}')
            return stored or {'snapshot_id': None}
        # 写窗口：与更正命令同一把 canonical 任务锁（不套用筛选职责闸门——
        # 团队裁决者可能不是在编筛员；权限已由 ``_require_freeze`` 校验）。
        with runtime.lock(task_id):
            fresh = _context(task_id, user)
            _require_freeze(fresh, user)
            try:
                with closing(workflow.connect(fresh.owner_db)) as conn, conn:
                    conn.execute('BEGIN IMMEDIATE')
                    current = _context_token(conn, fresh)
                    if current != body.context_version:
                        raise HTTPException(409, {'code': 'stale_preview',
                                                  'params': {'context_version': current}})
                    payload = summary(fresh, body.mode, runtime=runtime,
                                      with_items=True, manual_cells=manual)
                    if payload['context_version'] != body.context_version:
                        raise HTTPException(409, {
                            'code': 'stale_preview',
                            'params': {'context_version': payload['context_version']}})
                    if not _reconcilable(payload):
                        raise HTTPException(409, {
                            'code': 'snapshot_requires_review',
                            'params': {'blockers': _blockers(payload),
                                       'review_status': payload['review_status']}})
                    snapshot_id = snapshots.new_snapshot_id()
                    frozen = {key: value for key, value in payload.items()
                              if key != '_cell_items'}
                    frozen['snapshot_id'] = snapshot_id
                    frozen['review_status'] = 'current'
                    # 冻结写入要带每格的清单（落 prisma_snapshot_records）；
                    # 回执与回读给公开形状（cells 不含内部 _items）。
                    internal = [{**cell,
                                 '_items': list((payload.get('_cell_items') or {})
                                                .get(cell['cell_id']) or [])}
                                for cell in frozen['cells']]
                    try:
                        snapshots.insert_snapshot(
                            conn, snapshot_id=snapshot_id,
                            context_version=body.context_version,
                            mode=body.mode, review_status='current',
                            metrics={**frozen, 'cells': internal},
                            created_by=str(user['user_id']))
                        corrections.record_operation_result(
                            conn, task_id=str(fresh.info.task_id),
                            actor_id=str(user['user_id']), kind='prisma_snapshot',
                            idempotency_key=idempotency_key,
                            request_sha256=request_sha,
                            context=body.context_version,
                            counts={'cells': len(frozen['cells'])},
                            receipt=frozen, invalidate=('prisma',))
                    except sqlite3.IntegrityError as exc:
                        raise HTTPException(409, {
                            'code': 'idempotency_conflict', 'params': {}}) from exc
                return frozen
            except sqlite3.DatabaseError as exc:
                raise _storage_unavailable(exc) from exc
