"""更正已生效裁决的地基：谁能更正的判断 + 后面阶段数据的清点 + 把更正写进去。

第一步是只读的：``correction_permission``（谁能更正）和
``correction_inventory``（清点 + 版本号），两处的输入输出合同见各自
docstring。第二步是写入：``run_adjudication_correction`` 在写窗口内调用
这两样，追加一条更正记录、让原来的完成记录让位、写回执；任何一步出错
整次不做。

裁决员身份的判断与裁决会话入口同一道（arbitration_session_api.
_require_reconciler_entry）：任务角色状态 participants 里 config 为 ok
且 role 为 reconciler 的参与者才是本任务的裁决员，本模块不另写一套。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any, Mapping

__all__ = [
    "correction_permission",
    "correction_roster_blocks",
    "correction_inventory",
    "correction_history_on",
    "run_adjudication_correction",
    "validate_correction_request",
    "permission_refusal",
    "require_correction_switch",
    "CorrectionRefused",
    "CORRECTION_RECORD_SCHEMA",
    "CORRECTION_RECEIPT_OPERATION",
    "CORRECTION_SWITCH_ERROR_CODE",
    "CORRECTION_SWITCH_MESSAGE_KEY",
    "NOT_IN_EFFECT_ERROR_CODE",
    "NOT_IN_EFFECT_MESSAGE_KEY",
    "STORE_UNAVAILABLE_ERROR_CODE",
    "STORE_UNAVAILABLE_MESSAGE_KEY",
    "VERSION_STALE_ERROR_CODE",
    "VERSION_STALE_MESSAGE_KEY",
    "DECISION_INVALID_ERROR_CODE",
    "DECISION_INVALID_MESSAGE_KEY",
    "REASON_REQUIRED_ERROR_CODE",
    "REASON_REQUIRED_MESSAGE_KEY",
    "SAME_DECISION_ERROR_CODE",
    "SAME_DECISION_MESSAGE_KEY",
    "BLOCKED_ERROR_CODE",
    "BLOCKED_MESSAGE_KEY",
    "SEALED_BY_RECONCILER_ERROR_CODE",
    "SEALED_BY_RECONCILER_MESSAGE_KEY",
]

#: 开关关掉时，清点接口和（下一步的）更正接口回同一个状态码和错误码：
#: 503 + 这一对（结构化形状与 _TeamArbitrationHttp 相同）。
CORRECTION_SWITCH_ERROR_CODE = "adjudication_correction_unavailable"
CORRECTION_SWITCH_MESSAGE_KEY = "team.adjudication_correction_unavailable"

#: 条目还没有生效的裁决：清点接口以 409 拒绝，原因代码写明这一步用改判。
NOT_IN_EFFECT_ERROR_CODE = "adjudication_not_in_effect_use_readjudication"
NOT_IN_EFFECT_MESSAGE_KEY = "team.adjudication_not_in_effect_use_readjudication"

#: 库或柜读不出来时按「不可用」拒绝（fail-closed：缺一间库的清点结果
#: 不能拿来决定更正）。
STORE_UNAVAILABLE_ERROR_CODE = "adjudication_correction_store_unavailable"
STORE_UNAVAILABLE_MESSAGE_KEY = "team.adjudication_correction_store_unavailable"

#: correction_permission 的原因代码。
REASON_NOT_PARTICIPANT = "not_participant"
REASON_NOT_RECONCILER = "not_reconciler"
REASON_SEALED_BY_RECONCILER = "sealed_by_reconciler"

#: 一篇文献在初筛/复筛裁决生效之后，各阶段留在**每间个人库**里的记录：
#: 表 -> 认出这篇文献的字段（出处见任务报告的清单；此处列的是读的口径）。
#: stage1（初筛）裁决之后，后面的阶段从复筛开始；stage2（复筛）裁决之后
#: 从全文开始，复筛判定不再属于「后面」。
_STAGE2_DECISIONS = "stage2_decisions"
_KEY_COLUMNS: dict[str, str] = {
    _STAGE2_DECISIONS: "zotero_key",
    "fulltexts": "zotero_key",
    "highlights": "zotero_key",
    "coding_values": "zotero_key",
    "coding_notes": "zotero_key",
    "appraisal_records": "article_key",
    "review_reports": "zotero_key",
    "review_effects": "source_key",
    "review_rob": "source_key",
}
_STAGE1_CATEGORIES: tuple[str, ...] = tuple(_KEY_COLUMNS)
_STAGE2_CATEGORIES: tuple[str, ...] = tuple(
    name for name in _KEY_COLUMNS if name != _STAGE2_DECISIONS)

#: 每张表里代表「最近改动」的时间列（没有时间列的表以行数和 rowid 参与
#: 版本指纹）；值为 None 的表不取时间。
_TIMESTAMP_COLUMNS: dict[str, str | None] = {
    _STAGE2_DECISIONS: "updated_at",
    "fulltexts": "added_at",
    "highlights": "created_at",
    "coding_values": "updated_at",
    "coding_notes": "updated_at",
    "appraisal_records": "updated_at",
    "review_reports": None,
    "review_effects": None,
    "review_rob": "updated_at",
}

#: 每张表一条固定字面量查询（表名和列名都不来自请求，登记表友好）：
#: (条数, 最新时间, 最大 rowid)。
_COUNT_SQL: dict[str, str] = {
    _STAGE2_DECISIONS: (
        # zotero_key 是主键。同一秒内原地改判时，时间和 rowid 都可能不变。
        "SELECT COUNT(*), MAX(updated_at), MAX(rowid),"
        " MAX(decision), MAX(exclusion_reason), MAX(notes)"
        " FROM stage2_decisions WHERE zotero_key = ?"),
    "fulltexts": (
        "SELECT COUNT(*), MAX(added_at), MAX(rowid)"
        " FROM fulltexts WHERE zotero_key = ?"),
    "highlights": (
        "SELECT COUNT(*), MAX(created_at), MAX(rowid)"
        " FROM highlights WHERE zotero_key = ?"),
    "coding_values": (
        "SELECT COUNT(*), MAX(updated_at), MAX(rowid)"
        " FROM coding_values WHERE zotero_key = ?"),
    "coding_notes": (
        "SELECT COUNT(*), MAX(updated_at), MAX(rowid)"
        " FROM coding_notes WHERE zotero_key = ?"),
    "appraisal_records": (
        "SELECT COUNT(*), MAX(updated_at), MAX(rowid)"
        " FROM appraisal_records WHERE article_key = ?"),
    "review_reports": (
        "SELECT COUNT(*), NULL, MAX(rowid)"
        " FROM review_reports WHERE zotero_key = ?"),
    "review_effects": (
        "SELECT COUNT(*), NULL, MAX(rowid)"
        " FROM review_effects WHERE source_key = ?"),
    "review_rob": (
        "SELECT COUNT(*), MAX(updated_at), MAX(rowid)"
        " FROM review_rob WHERE source_key = ?"),
}


def _participant_entry(role_state: Mapping, user_id: int):
    """任务角色状态里这位用户的一行（没有则 None）。"""
    for entry in role_state.get("participants") or []:
        if isinstance(entry, Mapping) and entry.get("user_id") == user_id:
            return entry
    return None


def _is_reconciler(entry) -> bool:
    """与 _require_reconciler_entry 同一道：config ok + 业务角色 reconciler。"""
    return (isinstance(entry, Mapping) and entry.get("config") == "ok"
            and entry.get("role") == "reconciler")


def _seal_kind(seal: Mapping) -> str | None:
    """记录的种类（裁决类是 ``adjudicated``）；形状不对时 None。"""
    payload = seal.get("payload")
    if not isinstance(payload, Mapping):
        return None
    kind = payload.get("kind")
    return kind if isinstance(kind, str) else None


def _seal_arbitrator_user_id(seal: Mapping) -> int | None:
    """让这条裁决生效的人；不是裁决类记录时 None。"""
    payload = seal.get("payload")
    if not isinstance(payload, Mapping):
        return None
    arbitration = payload.get("arbitration")
    if not isinstance(arbitration, Mapping):
        return None
    origin = arbitration.get("arbitrator_user_id")
    try:
        return int(origin)
    except (TypeError, ValueError):
        return None


def correction_permission(*, seal: Mapping, user_id: int,
                          role_state: Mapping,
                          resolve_name=None) -> dict[str, Any]:
    """谁能更正这条已生效的裁决（只判断，不写任何东西）。

    输入：

    - ``seal``：``read_seal_on`` 返回的那条已生效裁决记录；谁生效的取自
      ``payload.arbitration.arbitrator_user_id``。
    - ``user_id``：当前用户。
    - ``role_state``：``read_team_role_state_on`` 返回的任务角色状态
      （裁决员的判断与裁决会话入口同一道，见模块 docstring）。
    - ``resolve_name``：可选，``user_id -> 显示名``（宿主按现有角色显示
      规则注入：账号名 -> 名册名 -> 用户号）；只在「别人生效的」的原因
      参数里用到。

    输出：``{"allowed": bool, "reason": str | None, "params": dict}``。
    ``allowed`` 为真时 ``reason`` 是 None；为假时的原因代码：

    - ``not_participant``：当前用户不是本任务参与者（局外人）；
    - ``not_reconciler``：是参与者但不是本任务的裁决员（负责人不同时是
      裁决员、普通成员，都是这一条）；
    - ``sealed_by_reconciler``：这条裁决是别的现任裁决员生效的；``params``
      里带那位裁决员的显示名（``params["arbitrator"]``）。

    「生效的那位已经不是本任务的裁决员」时任一位现任裁决员都得到
    ``allowed=True``。
    """
    user_id = int(user_id)
    entry = _participant_entry(role_state, user_id)
    if entry is None:
        return {"allowed": False, "reason": REASON_NOT_PARTICIPANT,
                "params": {}}
    if not _is_reconciler(entry):
        return {"allowed": False, "reason": REASON_NOT_RECONCILER,
                "params": {}}
    origin_id = _seal_arbitrator_user_id(seal)
    if origin_id is None:
        # 不是裁决类的记录：调用方应先用清点接口的 in_effect 挡住；这里
        # 保守拒绝，绝不能放行。
        return {"allowed": False, "reason": REASON_NOT_RECONCILER,
                "params": {}}
    if origin_id == user_id:
        return {"allowed": True, "reason": None, "params": {}}
    origin_entry = _participant_entry(role_state, origin_id)
    if _is_reconciler(origin_entry):
        name = ""
        if resolve_name is not None:
            try:
                name = str(resolve_name(origin_id) or "")
            except Exception:  # noqa: BLE001 - 名字解析失败＝退回用户号
                name = ""
        return {"allowed": False, "reason": REASON_SEALED_BY_RECONCILER,
                "params": {"arbitrator": name or str(origin_id)}}
    return {"allowed": True, "reason": None, "params": {}}


def correction_roster_blocks(*, seal_payload: Mapping, user_id: int,
                             current_entry: Mapping | None) -> bool:
    """写路径的同一名册校验：这名裁决员现在能不能拼出新的裁决记录。

    ``run_adjudication_correction`` 在更正人不是原裁决名册里的裁决员时，把他
    现在的名册行换进去；换完之后应筛人集合对不上（当时是应筛人、现在是裁决
    员，或反过来）就拼不出合法的裁决记录、如实拒绝。清点接口用同一判断、
    同一错误码回 ``can_correct``，不让人先看到「可以更正」再被提交拒绝。

    - ``seal_payload``：生效裁决记录的 ``payload``（``roster``/``required_uids``
      就在原裁决里）。
    - ``current_entry``：更正人现在的活跃名册行（``active_screening_roster``
      的形状，``user_id``/``required_screener``）；不在名册时 None。
    """
    roster = [entry for entry in (seal_payload.get("roster") or [])
              if isinstance(entry, Mapping)]
    entry_of_corrector = next(
        (entry for entry in roster
         if entry.get("uid") == user_id), None)
    if entry_of_corrector is not None \
            and entry_of_corrector.get("role") == "reconciler":
        return False
    required_uids = sorted(int(uid) for uid in (seal_payload.get("required_uids")
                                                or []))
    kept = sorted(int(entry.get("uid")) for entry in roster
                  if entry.get("required_screener")
                  and entry.get("uid") != user_id)
    current_required = bool(current_entry) and bool(
        current_entry.get("required_screener"))
    new_required = sorted(kept + ([user_id] if current_required else []))
    return new_required != required_uids


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row is not None


def _counts_in_library(conn: sqlite3.Connection, *, item_key: str,
                       categories: tuple[str, ...]) -> dict[str, list]:
    """一间库里各类记录的 (条数, 最新时间, 最大 rowid)；表不存在＝全零。

    时间列不存在的旧库（理论上的旧文件）：按缺时间处理，条数照数。
    """
    out: dict[str, list] = {}
    for table in categories:
        if not _table_exists(conn, table):
            out[table] = [0, None, None]
            continue
        row = conn.execute(_COUNT_SQL[table], (item_key,)).fetchone()
        out[table] = [int(row[0] or 0),
                      None if row[1] is None else str(row[1]),
                      None if row[2] is None else int(row[2])]
        if table == _STAGE2_DECISIONS and row[0]:
            # 仅参与内部版本比较，对外的 downstream 仍只返回数量。
            out[table].extend(row[3:])
    return out


def _fingerprint(*, seal: Mapping, libraries: Mapping[str, dict]) -> str:
    """清点结果的版本号：这些数据的 SHA-256 指纹。

    纳入指纹的：这条裁决自己的身份（seal_id / content_sha256 /
    payload_sha256 / sealed_at）＋ 每间库里每类记录的条数、最新时间、
    最大 rowid，以及复筛决定、理由和备注。哪些变化会让它变：裁决记录被换掉或改写；任何一间库里
    这篇文献的任何一类记录新增、删除、换行（rowid 变）或时间列前进。
    """
    material = {
        "seal": [seal.get("seal_id"), seal.get("content_sha256"),
                 seal.get("payload_sha256"), seal.get("sealed_at")],
        "libraries": {
            name: {table: list(values)
                   for table, values in sorted(libraries[name].items())}
            for name in sorted(libraries)
        },
    }
    blob = json.dumps(material, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def correction_inventory(*, collab_conn: sqlite3.Connection,
                         library_connections: Mapping[str, sqlite3.Connection],
                         task_instance_id: str, stage: str, item_key: str,
                         ) -> dict[str, Any] | None:
    """一条已生效裁决的只读清点；没有生效的裁决时返回 None。

    输入：协作库只读连接 + 任务目录下各个人库的只读连接（文件名 ->
    连接；打不开的库由调用方先按「不可用」拒绝，不会传进来），
    task_instance_id、阶段（stage1/stage2）、条目键。

    输出（None ＝ 这条在协作柜和各人库里都不是已生效的裁决）：

    - ``seal``：原样给出读到的那条裁决记录（谁生效的、什么时候、结论、
      理由都在 ``payload`` / ``final_decision`` / ``sealed_at`` 里）；
    - ``downstream``：``[{table, column, total, libraries: {文件名: 条数}}]``，
      逐类条数（stage1 之后含复筛判定，stage2 之后不含）；
    - ``version``：上面 ``_fingerprint`` 的版本号，下一步更正时要带上。

    只读：全部查询都是 SELECT（库连接由调用方以只读方式打开）。
    """
    from coscreen.team_terminal_facts import read_seal_on
    categories = (_STAGE1_CATEGORIES if stage == "stage1"
                  else _STAGE2_CATEGORIES)
    seal = None
    try:
        candidate = read_seal_on(
            collab_conn, task_instance_id=task_instance_id, stage=stage,
            item_key=item_key)
    except sqlite3.Error:
        candidate = None
    if candidate is not None \
            and _seal_kind(candidate) == "adjudicated":
        seal = candidate
    if seal is None:
        # 协作柜里没有（旧数据边缘）：按文件名序在各人库里找同一条裁决类
        # 记录；载荷相同，谁生效的结论一致。找不到＝还没有生效的裁决。
        from coscreen.team_terminal_facts import TerminalFactsUnavailable
        for name in sorted(library_connections):
            try:
                candidate = read_seal_on(
                    library_connections[name],
                    task_instance_id=task_instance_id, stage=stage,
                    item_key=item_key)
            except sqlite3.Error:
                continue
            except TerminalFactsUnavailable as exc:
                if getattr(exc, "reason", "") == "connection_contract":
                    raise  # 借用合同违约是编程错误，不吞
                continue  # 读不出来＝这间库缺席（协作柜已读过）
            if candidate is not None \
                    and _seal_kind(candidate) == "adjudicated":
                seal = candidate
                break
    if seal is None:
        return None
    libraries: dict[str, dict] = {}
    for name, conn in library_connections.items():
        libraries[name] = _counts_in_library(
            conn, item_key=item_key, categories=categories)
    downstream = []
    for table in categories:
        per_library = {name: libraries[name][table][0]
                       for name in sorted(libraries)}
        downstream.append({
            "table": table,
            "column": _KEY_COLUMNS[table],
            "total": sum(per_library.values()),
            "libraries": per_library,
        })
    return {
        "seal": seal,
        "downstream": downstream,
        "version": _fingerprint(seal=seal, libraries=libraries),
    }


# ---------------------------------------------------------------------------
# 第二步：把更正写进去
# ---------------------------------------------------------------------------
#
# 更正记录存在回执里（``team_flow_receipts``，只增不改不删）：一张回执就是一条
# 更正记录。原来那条裁决的完成记录按仓库现成的「作废留痕」办法退下来——
# :func:`coscreen.team_terminal_facts.correct_seal_on` 用 REPLACE 让它让位
# （表上的只增不改不删触发器原样不动），它的全文连同「被哪一条更正记录
# 顶替、谁、为什么」进回执的证据。和「三档设置」那一步
# （:func:`custom_backend.team_source_lifecycle.write_settling_record`）、
# 记录打架的负责人裁定（:func:`custom_backend.team_record_conflicts.
# resolve_record_conflicts`）是同一个办法。

#: 更正记录在回执表里的操作名；阶段和条目写在记录正文里。
CORRECTION_RECEIPT_OPERATION = "team_arbitration:correction"
#: 更正记录正文的格式名。
CORRECTION_RECORD_SCHEMA = "team_adjudication_correction.v1"

#: 清点之后这篇文献的数据变了，或裁决记录本身换了：页面重新清点。
VERSION_STALE_ERROR_CODE = "adjudication_correction_version_stale"
VERSION_STALE_MESSAGE_KEY = "team.adjudication_correction_version_stale"
#: 新结论不是纳入 / 排除。
DECISION_INVALID_ERROR_CODE = "adjudication_correction_decision_invalid"
DECISION_INVALID_MESSAGE_KEY = "team.adjudication_correction_decision_invalid"
#: 理由去掉首尾空白后是空的。
REASON_REQUIRED_ERROR_CODE = "adjudication_correction_reason_required"
REASON_REQUIRED_MESSAGE_KEY = "team.adjudication_correction_reason_required"
#: 新结论和现在生效的一样。
SAME_DECISION_ERROR_CODE = "adjudication_correction_same_decision"
SAME_DECISION_MESSAGE_KEY = "team.adjudication_correction_same_decision"
#: 写不进去：公共柜或某间个人库里挡着另一份记录。整次更正不做。
BLOCKED_ERROR_CODE = "adjudication_correction_blocked"
BLOCKED_MESSAGE_KEY = "team.adjudication_correction_blocked"
#: 这条裁决是别的现任裁决员生效的；``params["arbitrator"]`` 是那位的名字。
SEALED_BY_RECONCILER_ERROR_CODE = "adjudication_correction_sealed_by_reconciler"
SEALED_BY_RECONCILER_MESSAGE_KEY = "team.adjudication_correction_sealed_by_reconciler"

#: correction_permission 的原因代码 -> 这个家族门口已有的 403（原文原句）。
_PERMISSION_REFUSAL = {
    REASON_NOT_PARTICIPANT: ("team_arbitration_not_participant",
                             "team.arbitration_not_participant",
                             "你不是该任务的参与者，无法执行团队逐条仲裁。"),
    REASON_NOT_RECONCILER: ("team_arbitration_not_reconciler",
                            "team.arbitration_not_reconciler",
                            "仅当前任务的有效仲裁员（reconciler）可执行团队逐条仲裁。"),
    REASON_SEALED_BY_RECONCILER: (
        SEALED_BY_RECONCILER_ERROR_CODE, SEALED_BY_RECONCILER_MESSAGE_KEY,
        "这条裁决是另一位现任仲裁员生效的，只能由他本人更正。"),
}

#: 列出这个任务实例的全部更正回执的四字段范围（只取范围列，正文仍经
#: read_receipt_on 校验后读出）；按追加顺序。
_CORRECTION_SCOPES_SQL = (
    "SELECT actor_user_id, request_id FROM main.team_flow_receipts"
    " WHERE task_instance_id=? AND operation=? ORDER BY rowid")


class CorrectionRefused(RuntimeError):
    """这次更正不能做（权限、版本、没生效、写不进去……），什么都不留。

    ``status`` / ``code`` / ``message_key`` / ``message`` / ``params`` 由路由
    原样映射成这个家族的结构化拒绝（与 ``_TeamArbitrationHttp`` 同形）。
    """

    def __init__(self, status: int, code: str, message_key: str, message: str,
                 params: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message_key = message_key
        self.message = message
        self.params = dict(params or {})


def require_correction_switch() -> None:
    """开关关掉时按「不可用」拒绝（503）；开着时什么都不做。

    清点接口和更正接口共用一个开关 ``ADJUDICATION_CORRECTION``，关掉时
    回同一个状态码和同一对错误码。
    """
    from coscreen import runtime_switches as _switches
    if not _switches.ADJUDICATION_CORRECTION:
        raise CorrectionRefused(
            503, CORRECTION_SWITCH_ERROR_CODE, CORRECTION_SWITCH_MESSAGE_KEY,
            "更正已生效裁决的功能当前不可用。")


def permission_refusal(verdict: Mapping) -> CorrectionRefused:
    """把 ``correction_permission`` 的「不能更正」变成这个家族的 403。

    原因代码原样对应：不是参与者 / 不是裁决员用门口已有的两对错误码
    （原文原句）；别的现任裁决员生效的用更正接口自己的一对，``params``
    里带那位的名字（页面显示用）。
    """
    code, message_key, message = _PERMISSION_REFUSAL.get(
        verdict.get("reason"), _PERMISSION_REFUSAL[REASON_NOT_RECONCILER])
    return CorrectionRefused(
        403, code, message_key, message, params=verdict.get("params") or {})


def validate_correction_request(*, decision, reason) -> tuple[str, str]:
    """新结论和理由的形状检查；不对就抛 :class:`CorrectionRefused`（400）。

    结论只收纳入 / 排除（规范化成 ``include`` / ``exclude``）；理由去掉首尾
    空白后不能是空的，原样保留中间的内容。
    """
    normalized = decision.strip().lower() if isinstance(decision, str) else ""
    if normalized not in ("include", "exclude"):
        raise CorrectionRefused(
            400, DECISION_INVALID_ERROR_CODE, DECISION_INVALID_MESSAGE_KEY,
            "更正后的结论只能是「纳入」或「排除」。",
            params={"decision": decision if isinstance(decision, str) else ""})
    text = reason.strip() if isinstance(reason, str) else ""
    if not text:
        raise CorrectionRefused(
            400, REASON_REQUIRED_ERROR_CODE, REASON_REQUIRED_MESSAGE_KEY,
            "更正已生效的裁决必须写明理由。")
    return normalized, text


def correction_history_on(conn: sqlite3.Connection, *, task_instance_id: str,
                          stage: str, item_key: str) -> list[dict[str, Any]]:
    """一条裁决的更正记录，按先后次序；没有更正过时是空表。

    连接合同同 :func:`correction_inventory`（Row + 已 BEGIN 的活动读事务）。
    每条回执都经 ``read_receipt_on`` 校验后读出；回执表还没建＝没有更正。
    """
    from coscreen import team_flow_receipts as _receipts
    try:
        _receipts._require_prepared(conn)  # noqa: SLF001 - 与公开读同一道准备检查
    except _receipts.TeamFlowReceiptUnavailable as exc:
        if getattr(exc, "reason", "") == "not_prepared":
            return []
        raise
    out: list[dict[str, Any]] = []
    scopes = conn.execute(
        _CORRECTION_SCOPES_SQL,
        (task_instance_id, CORRECTION_RECEIPT_OPERATION)).fetchall()
    for actor_user_id, request_id in scopes:
        record = _receipts.read_receipt_on(
            conn, task_instance_id=task_instance_id,
            actor_user_id=int(actor_user_id),
            operation=CORRECTION_RECEIPT_OPERATION, request_id=str(request_id))
        result = (record or {}).get("result")
        correction = result.get("correction") if isinstance(result, Mapping) else None
        if not isinstance(correction, Mapping):
            continue
        if correction.get("stage") != stage or correction.get("item_key") != item_key:
            continue
        # 更正记录的编号＝那张回执的编号（正文里不存自己的编号）。
        out.append(dict(correction,
                        correction_id=(record or {}).get("receipt_id")))
    return out


def _corrected_record_evidence(old: Mapping, *, holder: str, replaced_by: str,
                               reason: str, actor_uid: int, request_id: str,
                               corrected_at: str) -> dict[str, Any]:
    """一张让位给更正的记录留在回执里的证据：全文，加上被哪一条顶替、
    谁、什么时候、为什么（和三档设置、记录打架两处的作废证据同一套，
    多一个「已被更正」的标记）。"""
    payload = old["payload"]
    arbitration = payload.get("arbitration") or {}
    return {
        "seal_id": old["seal_id"],
        "kind": payload.get("kind"),
        "trigger": payload.get("trigger"),
        "stage": payload["stage"],
        "item_key": payload["item_key"],
        "final_decision": payload.get("final_decision"),
        "required_uids": list(payload.get("required_uids") or []),
        "sealed_at": old["sealed_at"],
        "origin": old["origin"],
        "content_sha256": old["content_sha256"],
        "payload_sha256": old["payload_sha256"],
        "payload": payload,
        "holders": [holder],
        "replaced_by": replaced_by,
        "status": "corrected",
        "reason": reason,
        "record_id": arbitration.get("record_id"),
        "attestation_id": arbitration.get("attestation_id"),
        "arbitrator_user_id": arbitration.get("arbitrator_user_id"),
        "correction_request_id": request_id,
        "actor_user_id": actor_uid,
        "voided_at": corrected_at,
    }


def _library_connections(inputs, library_paths) -> dict[str, sqlite3.Connection | None]:
    """窗口里各间个人库的保留连接（文件名 -> 连接；打不开的是 None）。"""
    out: dict[str, sqlite3.Connection | None] = {}
    for path in library_paths:
        try:
            out[path.name] = inputs._reserved.connection(path)  # noqa: SLF001 - 窗口通道
        except Exception:  # noqa: BLE001 - 一间打不开＝整体不可用，由调用方拒绝
            out[path.name] = None
    return out


def run_adjudication_correction(
    runtime, info, user, *, stage: str, item_key: str, decision: str,
    reason: str, version: str, request_id: str, request_sha256: str,
    resolve_name=None,
) -> Mapping[str, Any]:
    """更正协调器：核对、写记录、换完成记录、写回执，一次公共柜提交。

    全部在写窗口内完成（任务锁内、公共柜和各间个人库都留着），任何一步
    出错整次不做：窗口回滚公共柜，各人库在这一步之前没有写过任何东西。
    窗口内重验的次序：现任裁决员 -> 这条确实已生效 -> 谁生效的谁能更正
    -> 清点版本号 -> 公共柜和个人库里没有别的记录挡着。

    新结论照「生效」现在的做法走一遍：先写签核记录和签核证明
    （``append_decision_arbitration_attested``，票面和输入证明沿用原裁决的），
    再用同一个构造器写出新的裁决记录（``_adjudicated_seal_payload``），
    让原来那张让位（``correct_seal_on``），最后写回执——回执正文就是更正
    记录，证据里是原记录的全文。

    返回 ``{"outcome", "idempotent", "request_id", "correction", "receipt"}``。
    同一请求编号重放且内容相同＝幂等返回原记录；内容不同抛
    ``TeamFlowReceiptConflict``。正文都写完、窗口收尾失败＝``unknown``。
    """
    from pathlib import Path as _Path

    from coscreen.team_flow_receipts import (
        TeamFlowReceiptConflict,
        append_receipt_on,
        prepare_team_flow_receipts,
        read_receipt_on,
    )
    from coscreen.team_terminal_facts import (
        TerminalFactsUnavailable,
        append_seal_on,
        correct_seal_on,
        prepare_team_terminal_facts,
        read_seal_on,
    )
    from coscreen.screening_arbitration import (
        append_decision_arbitration_attested,
        prepare_arbitration_attestation_storage,
    )
    from coscreen.team_flow_types import TeamOperation
    from custom_backend import arbitration_session_api as session_api
    from custom_backend import team_source_lifecycle as lifecycle
    from custom_backend.team_flow_commit import (  # noqa: SLF001 - P13 helper 只读复用
        _roster_and_required,
    )
    from custom_backend.team_screening_write import retained_team_write_inputs

    user_id = int(user["user_id"])
    store_path = str(session_api._store_path_of(info))  # noqa: SLF001 - 家族内解析器
    library_paths = tuple(_Path(path) for path in info.db_files)
    # 建表在窗口之外（幂等），与提交时同一做法。
    prepare_arbitration_attestation_storage(store_path)
    prepare_team_terminal_facts(store_path)
    prepare_team_flow_receipts(store_path)
    window_inputs = None
    body_completed = False
    payload = None
    try:
        with retained_team_write_inputs(
                runtime, info, dict(user), target_kind="collab",
                operation=TeamOperation(
                    name=lifecycle._MANAGEMENT_OPERATION_NAME,  # noqa: SLF001 - 同包常量
                    stage=lifecycle._MANAGEMENT_OPERATION_STAGE),  # noqa: SLF001
                item_keys=(lifecycle._MANAGEMENT_SENTINEL_KEY,),  # noqa: SLF001
                extra_reserve_paths=library_paths) as inputs:
            window_inputs = inputs
            instance = inputs.plan.binding.task_instance_id
            state = inputs.scope.role_state()
            session_api._require_reconciler_entry(state, user_id)  # noqa: SLF001 - 同一道门
            existing = read_receipt_on(
                inputs.target_conn, task_instance_id=instance,
                actor_user_id=user_id, operation=CORRECTION_RECEIPT_OPERATION,
                request_id=request_id)
            if existing is not None:
                if existing["request_sha256"] != request_sha256:
                    raise TeamFlowReceiptConflict(
                        "receipt already exists for this scope"
                        " with different content")
                payload = {
                    "outcome": "committed", "idempotent": True,
                    "request_id": request_id,
                    "correction": dict(existing["result"]["correction"],
                                       correction_id=existing["receipt_id"]),
                    "receipt": existing,
                }
            else:
                missing = set(inputs.retirement_missing_paths)
                libraries = _library_connections(inputs, library_paths)
                unreadable = sorted(
                    [name for name, opened in libraries.items() if opened is None]
                    + [path.name for path in library_paths if path in missing])
                if unreadable:
                    raise CorrectionRefused(
                        503, STORE_UNAVAILABLE_ERROR_CODE,
                        STORE_UNAVAILABLE_MESSAGE_KEY,
                        "任务的个人库暂时读不出来，无法更正，请稍后重试。",
                        params={"libraries": unreadable})
                found = correction_inventory(
                    collab_conn=inputs.target_conn,
                    library_connections=libraries,
                    task_instance_id=instance, stage=stage, item_key=item_key)
                if found is None:
                    # 先判后示：没有生效的裁决＝拒绝、改用裁决会话，不带条目信息。
                    raise CorrectionRefused(
                        409, NOT_IN_EFFECT_ERROR_CODE, NOT_IN_EFFECT_MESSAGE_KEY,
                        "这一条还没有生效的裁决，请在裁决会话里重新裁决。",
                        params={"stage": stage, "zotero_key": item_key})
                seal = found["seal"]
                verdict = correction_permission(
                    seal=seal, user_id=user_id, role_state=state,
                    resolve_name=resolve_name)
                if not verdict["allowed"]:
                    raise permission_refusal(verdict)
                old_payload = seal["payload"]
                if old_payload["final_decision"] == decision:
                    raise CorrectionRefused(
                        400, SAME_DECISION_ERROR_CODE, SAME_DECISION_MESSAGE_KEY,
                        "新结论和现在生效的一样，不用更正。",
                        params={"decision": decision})
                if found["version"] != version:
                    raise CorrectionRefused(
                        409, VERSION_STALE_ERROR_CODE, VERSION_STALE_MESSAGE_KEY,
                        "清点之后这篇文献的数据或裁决记录变了，请重新清点再更正。",
                        params={"stage": stage, "zotero_key": item_key})

                # 哪些库里有这条裁决：公共柜没有记录就补写；有这条就换；
                # 挡着别的记录（另一张裁决记录、够数的意见一致记录）就整次不做。
                old_seal_id = seal["seal_id"]
                blockers: list[str] = []
                collab_held = read_seal_on(
                    inputs.target_conn, task_instance_id=instance,
                    stage=stage, item_key=item_key)
                if collab_held is not None \
                        and collab_held["seal_id"] != old_seal_id:
                    blockers.append("collab")
                holders: list[tuple[str, sqlite3.Connection]] = []
                for name in sorted(libraries):
                    try:
                        held = read_seal_on(
                            libraries[name], task_instance_id=instance,
                            stage=stage, item_key=item_key)
                    except TerminalFactsUnavailable as exc:
                        if getattr(exc, "reason", "") == "not_prepared":
                            continue  # 这间库没装完成记录表＝没有记录
                        raise CorrectionRefused(
                            503, STORE_UNAVAILABLE_ERROR_CODE,
                            STORE_UNAVAILABLE_MESSAGE_KEY,
                            "任务的个人库暂时读不出来，无法更正，请稍后重试。",
                            params={"libraries": [name]}) from exc
                    if held is None:
                        continue
                    if held["seal_id"] == old_seal_id:
                        holders.append((name, libraries[name]))
                    elif held["payload"].get("kind") == "adjudicated":
                        blockers.append(name)
                    # 意见一致记录不算挡路：裁决是最终的，它压过意见一致记录。
                if blockers:
                    raise CorrectionRefused(
                        409, BLOCKED_ERROR_CODE, BLOCKED_MESSAGE_KEY,
                        "公共柜或成员库里有另一份记录挡着这条裁决，这次没有更正。",
                        params={"libraries": sorted(blockers)})

                # 工件 1+2：签核记录 + 签核证明（票面、输入证明沿用原裁决的）。
                old_arbitration = old_payload["arbitration"]
                required_uids = list(old_payload["required_uids"])
                required = {entry["uid"]: entry["username"]
                            for entry in old_payload["roster"]
                            if entry["uid"] in set(required_uids)}
                # 签核记录的合并表按用户号字符串取票；裁决记录的构造器按
                # 整数用户号取票（与提交时各自拿到的形状相同）。
                opinion_rows = {
                    entry["uid"]: {
                        "decision": entry["decision"],
                        "exclusion_reason": entry["exclusion_reason"],
                        "notes": entry["notes"],
                        "library_id": entry["library_id"],
                        "revision": entry["revision"],
                        "raw_row": dict(entry["source_row"]),
                    }
                    for entry in old_payload["opinions"]}
                opinions_by_text = {str(uid): dict(row)
                                    for uid, row in opinion_rows.items()}
                resolutions = [{"zotero_key": item_key, "decision": decision,
                                "rationale": reason}]
                attested = append_decision_arbitration_attested(
                    inputs.target_conn, stage=stage,
                    merged=session_api._merged_frame(  # noqa: SLF001 - 家族内构造器
                        [item_key], {item_key: {"opinions": opinions_by_text}},
                        required),
                    resolutions=resolutions, arbitrator_id=user_id,
                    attestation_meta={
                        "task_id": inputs.plan.binding.task_id,
                        "round": None,
                        "required_names": [required[uid]
                                           for uid in sorted(required)],
                        "arbitrator_user_id": user_id,
                        "arbitrator_role": "reconciler",
                        "input_proof": {item_key: old_arbitration["input_proof"][item_key]},
                    })
                record_id = int(attested["record_id"])
                attestation_id = int(attested["attestation_id"])
                attested_at = attested["attestation"]["attested_at"]

                # 名册沿用原裁决的；更正人不在里面、或当时不是裁决员时，换成他
                # 现在的名册行。换了以后应筛人集合变了（当时是应筛人、现在是
                # 裁决员）就拼不出合法的记录：如实拒绝。
                roster = [dict(entry) for entry in old_payload["roster"]]
                entry_of_corrector = next(
                    (entry for entry in roster if entry["uid"] == user_id), None)
                if not (entry_of_corrector is not None
                        and entry_of_corrector["role"] == "reconciler"):
                    current_roster, _current_required = _roster_and_required(inputs)  # noqa: SLF001 - P13 helper 只读复用
                    current_entry = next(
                        (entry for entry in current_roster if entry["uid"] == user_id),
                        None)
                    roster = sorted(
                        [entry for entry in roster if entry["uid"] != user_id]
                        + ([dict(current_entry)] if current_entry else []),
                        key=lambda entry: entry["uid"])
                if [entry["uid"] for entry in roster if entry["required_screener"]] != required_uids:
                    raise CorrectionRefused(
                        409, BLOCKED_ERROR_CODE, BLOCKED_MESSAGE_KEY,
                        "裁决之后名册变了（更正人当时的应筛身份和现在不同），拼不出新的裁决记录，这次没有更正。",
                        params={"libraries": []})

                # 工件 3：新的裁决记录（和提交时同一个构造器、同一份票面）。
                new_payload = session_api._adjudicated_seal_payload(  # noqa: SLF001 - 同上
                    inputs=inputs, stage=stage, key=item_key,
                    ready_entry={"attestation": old_arbitration["input_proof"][item_key]},
                    required=required, roster=roster, required_uids=required_uids,
                    resolutions=resolutions, record_id=record_id,
                    attestation_id=attestation_id, attested_at=attested_at,
                    attestation=attested, request_id=request_id,
                    request_sha256=request_sha256, opinion_rows=opinion_rows,
                    arbitrator_user_id=user_id)

                # 工件 4：换完成记录。公共柜这一步先做但还没提交；各人库里
                # 同一条的副本接着换，也先不提交。
                stepped_down: list[tuple[str, dict[str, Any]]] = []
                if collab_held is not None:
                    stepped_down.append((
                        "collab",
                        correct_seal_on(inputs.target_conn, old_seal_id,
                                         new_payload, origin="collab")))
                else:
                    append_seal_on(inputs.target_conn, new_payload, origin="collab")
                new_seal = read_seal_on(
                    inputs.target_conn, task_instance_id=instance,
                    stage=stage, item_key=item_key)
                assert new_seal is not None  # 刚写入并读回核对过
                for name, conn in holders:
                    stepped_down.append((
                        name,
                        correct_seal_on(conn, old_seal_id, new_payload,
                                        origin="collab")))
                evidence = [
                    _corrected_record_evidence(
                        old, holder=holder, replaced_by=new_seal["seal_id"],
                        reason=reason, actor_uid=user_id, request_id=request_id,
                        corrected_at=attested_at)
                    for holder, old in stepped_down]

                # 工件 5：回执＝更正记录（正文）+ 原记录全文（证据）。
                correction = {
                    "schema": CORRECTION_RECORD_SCHEMA,
                    "stage": stage,
                    "item_key": item_key,
                    "from_decision": old_payload["final_decision"],
                    "decision": decision,
                    "reason": reason,
                    "corrected_by_user_id": user_id,
                    "corrected_at": attested_at,
                    "inventory_version": version,
                    "previous": {
                        "seal_id": old_seal_id,
                        "record_id": old_arbitration.get("record_id"),
                        "attestation_id": old_arbitration.get("attestation_id"),
                        "arbitrator_user_id": old_arbitration.get("arbitrator_user_id"),
                        "sealed_at": seal["sealed_at"],
                        "decision": old_payload["final_decision"],
                        "rationale": old_arbitration.get("rationale") or "",
                    },
                    "in_effect": {
                        "seal_id": new_seal["seal_id"],
                        "record_id": record_id,
                        "attestation_id": attestation_id,
                        "sealed_at": attested_at,
                    },
                    # 更正那一刻后面阶段已有的数据（逐类、逐库条数）：都是
                    # 更正之前录的。
                    "recorded_before": found["downstream"],
                }
                receipt = append_receipt_on(inputs.target_conn, {
                    "schema": "team_flow_receipt.v1",
                    "task_instance_id": instance,
                    "actor_user_id": user_id,
                    "operation": CORRECTION_RECEIPT_OPERATION,
                    "request_id": request_id,
                    "request_sha256": request_sha256,
                    "result": {
                        "request_id": request_id,
                        "operation": CORRECTION_RECEIPT_OPERATION,
                        "item_keys": [item_key],
                        "correction": correction,
                    },
                    "internal_evidence": {
                        "target_kind": "collab",
                        "correction": True,
                        "voided_seals": evidence,
                    },
                    "recorded_at": _utc_now_iso(),
                    "source_registration_id": None,
                    "source_generation": None,
                })
                correction = dict(correction, correction_id=receipt["receipt_id"])
                # 公共柜的每一步都成功了，才提交各人库里换掉的那几份（写窗
                # 收尾只提交公共柜，其余保留连接回滚）。
                for _name, conn in holders:
                    conn.commit()
                payload = {
                    "outcome": "committed", "idempotent": False,
                    "request_id": request_id,
                    "correction": correction,
                    "receipt": receipt,
                }
            body_completed = True
    except BaseException as exc:  # noqa: BLE001 - body 成功+退出失败=unknown
        if body_completed:
            cleanup = (window_inputs.cleanup_errors
                       if window_inputs is not None else ())
            return {
                "outcome": "unknown", "idempotent": False,
                "request_id": request_id, "correction": None, "receipt": None,
                "cleanup_errors": tuple(cleanup),
                "error": f"{type(exc).__name__}: {exc}",
            }
        raise
    cleanup = window_inputs.cleanup_errors if window_inputs is not None else ()
    payload["cleanup_errors"] = tuple(cleanup)
    return payload


def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
