"""更正已生效裁决的只读地基：谁能更正的判断 + 后面阶段数据的清点。

本模块不写任何东西：裁决记录、完成记录、决定表一概不动。「更正」本身的
写入接口属于下一步的工作，它会直接调用这里的
``correction_permission``（谁能更正）和 ``correction_inventory``（清点 +
版本号），两处的输入输出合同见各自 docstring。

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
    "correction_inventory",
    "CORRECTION_SWITCH_ERROR_CODE",
    "CORRECTION_SWITCH_MESSAGE_KEY",
    "NOT_IN_EFFECT_ERROR_CODE",
    "NOT_IN_EFFECT_MESSAGE_KEY",
    "STORE_UNAVAILABLE_ERROR_CODE",
    "STORE_UNAVAILABLE_MESSAGE_KEY",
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
        "SELECT COUNT(*), MAX(updated_at), MAX(rowid)"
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
    return out


def _fingerprint(*, seal: Mapping, libraries: Mapping[str, dict]) -> str:
    """清点结果的版本号：这些数据的 SHA-256 指纹。

    纳入指纹的：这条裁决自己的身份（seal_id / content_sha256 /
    payload_sha256 / sealed_at）＋ 每间库里每类记录的条数、最新时间、
    最大 rowid。哪些变化会让它变：裁决记录被换掉或改写；任何一间库里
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
