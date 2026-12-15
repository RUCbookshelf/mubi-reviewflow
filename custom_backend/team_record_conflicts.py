"""团队任务里「记录打架」的清点与批量处理（只给负责人）。

同一条文献（同一阶段）出现了两份都算数、互相矛盾的完成记录（记录编号不同），系统
不敢替人猜哪份对：这条文献对所有人既不算完成、也不能操作；其中一份所在的库没登记
时暂时没事，名单再变时可能出问题，而且那间库一直登记不上。缺的是负责人手里的
工具：先看清点，一篇一篇定「以哪份为准」，确认之后另一份作废（划掉留底，不是
撕掉）。这个模块就是清单和「确认之后作废」的服务器这一头：

- :func:`inventory_record_conflicts`：第一步「清点」，只读。回这个任务里所有
  「两份都算数、互相矛盾」的文献，一条一行：两份记录各在哪（公共柜 / 谁的库、
  在不在册）、哪一种、结论、什么时候写的、应筛几个人或裁决人；分「现在就卡 /
  暂时没事」两类；能给的给一个建议（裁决压过一致）；带这批记录的指纹（版本号）。
- :func:`resolve_record_conflicts`：第二步「确认」。负责人按清点的版本号提交
  每条文献保留哪份和一句必填的理由；版本号对不上（这期间有人动过）回 409、
  什么都不改。处理＝把没保留的那些作废（:func:`coscreen.team_terminal_facts.void_seal_on`，
  和「三档设置」那一步的作废是同一套办法：记录从表里退下来、全文留进回执），
  不删除；之后按正常的登记路子，下一次名单管理或保存时原来登记不上的库自然登记上。

判断口径和仓库外那份只读清点脚本一致：只有算数的记录参与（裁决都算数；一致记录看
当时应筛人数，按这个任务当前的档位），同一阶段同一文献、记录编号不同才是打架，
内容相同的副本（同一个编号）算同一份。清点只读那几张表，不改任何东西。

路由由 :func:`register_team_record_conflict_routes` 挂在 ``app`` 上（和别的修复
接口同一个注册办法）；开关 ``RECORD_CONFLICTS_SETTING`` 关着时两个接口都回
「不可用」。只在服务器模式的团队任务里；只有负责人能调。
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from coscreen import runtime_switches
from coscreen import task_collaboration as collaboration_mod
from coscreen import tasks as tasks_mod
from coscreen import team_terminal_registry as registry
from coscreen.team_flow_receipts import append_receipt_on
from coscreen.team_flow_types import TeamOperation
from coscreen.team_terminal_facts import (
    TerminalFactsUnavailable,
    list_seals_on,
    read_seal_on,
    sha256 as seal_sha256,
    void_seal_on,
)
from fastapi import Depends, HTTPException

from custom_backend import team_source_lifecycle as lifecycle

__all__ = [
    "RecordConflictsError",
    "inventory_record_conflicts",
    "resolve_record_conflicts",
    "register_team_record_conflict_routes",
]

logger = logging.getLogger(__name__)

#: 第一步（只读清点）和第二步（确认处理）的路径。
ROUTES_PATH = "/api/tasks/{task_id}/collaboration/repair/record-conflicts"
#: 回执里的操作名。
OPERATION = "team_management:record_conflicts"
#: 开窗用的哨兵键（和名单管理同一个载体，这里不写任何业务行）。
_SENTINEL_KEY = lifecycle._MANAGEMENT_SENTINEL_KEY  # noqa: SLF001 - 同包常量

# 拒绝时回给页面的那几句（英文；页面那一半的任务再登记各语言的译文）。
SAY_OFF = "The record-conflict tool is switched off here."
SAY_NOT_TEAM = "Record conflicts are handled in team tasks only."
SAY_REASON = "A reason is required for this decision."
SAY_VERSION = ("The records changed while you were reviewing the stocktake. "
               "Look at the stocktake once more.")
SAY_ITEM = "That record is not part of the stocktake you looked at."
SAY_KEEP = "Keep one of the records the stocktake lists for this reference."
SAY_KEEP_NONE = ("Keeping neither record is not supported yet; "
                 "keep one of the two.")
SAY_REGISTRY = "The list of record sources cannot be read right now. Try again later."
SAY_SEALS = "The completion records could not be read right now. Try again later."

_REGISTRY_ERRORS = (
    sqlite3.Error, OSError, ValueError,
    registry.TerminalRegistryStateError,
    registry.TerminalRegistryUnavailable,
    registry.TerminalRegistryPayloadInvalid,
)

#: 清点里一条文献的分类：现在就卡 / 暂时没事。
CLASS_STUCK = "stuck_now"
CLASS_DORMANT = "fine_for_now"


class RecordConflictsError(RuntimeError):
    """清点/处理被拒（typed；HTTP 层按 :attr:`code` 映射状态码）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"record conflicts refused: {code}: {detail}")
        self.code = code
        self.detail = detail


def _utc_now() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _collab_path(info: object) -> Path:
    return Path(collaboration_mod.shared_store_path(getattr(info, "dir")))


def _reader(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True,
                           timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")
    return conn


def _actor_id(user: Mapping) -> int:
    user_id = user.get("user_id") if isinstance(user, Mapping) else None
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise RecordConflictsError("invalid_user", "authenticated user_id missing")
    return user_id


def _username(runtime: object, user_id: int) -> str:
    return lifecycle._accounts_username_for(runtime, user_id) or ""  # noqa: SLF001 - 同包只读点查


def _protocol_and_sources(collab_path: Path, task_id: str) -> tuple[str, dict, list[dict]]:
    """协作库里这个任务的协议行和清单上全部有效登记；读不出来抛 typed 错。"""
    try:
        with closing(_reader(collab_path)) as reader:
            protocol = registry.read_protocol_for_task_on(reader, task_id=task_id)
            if protocol is None:
                raise RecordConflictsError("record_conflicts_not_needed", SAY_NOT_TEAM)
            instance = protocol["task_instance_id"]
            records = registry.list_sources_on(reader, task_instance_id=instance,
                                               status="active")
    except RecordConflictsError:
        raise
    except _REGISTRY_ERRORS as exc:
        raise RecordConflictsError("record_conflicts_unavailable", SAY_REGISTRY) from exc
    return instance, dict(protocol), [dict(record) for record in records]


def _participant_usernames(runtime: object, collab_path: Path,
                           protocol: Mapping) -> dict[str, str]:
    """库文件名（slug）→ 用户名：属主 + 名单上每一位持有角色的成员。"""
    uid_names: dict[int, str] = {}
    try:
        owner_id = int(protocol["owner_user_id"])
    except (KeyError, TypeError, ValueError):
        owner_id = None
    if owner_id is not None:
        name = _username(runtime, owner_id)
        if name:
            uid_names[owner_id] = name
    try:
        with closing(_reader(collab_path)) as reader:
            rows = reader.execute(
                "SELECT DISTINCT user_id FROM collaboration_role_grants").fetchall()
    except sqlite3.Error:
        rows = []
    for row in rows:
        name = _username(runtime, int(row["user_id"]))
        if name:
            uid_names[int(row["user_id"])] = name
    return {tasks_mod.slugify_screener(name): name for name in uid_names.values()}


def _settled_records(path: Path, instance: str, rule: str,
                     notes: list[dict]) -> list[dict]:
    """``path`` 这间库里算数的完成记录；读不出来的库记一笔、当作没有记录。"""
    try:
        with closing(_reader(path)) as reader:
            return [record for record in
                    list_seals_on(reader, task_instance_id=instance)
                    if lifecycle.seal_settles(record, rule)]
    except TerminalFactsUnavailable as exc:
        if exc.reason != "not_prepared":
            notes.append({"library": path.name, "issue": exc.reason})
            logger.warning("Completion records could not be read: library=%s: %s",
                           path.name, exc)
        return []
    except (sqlite3.Error, OSError, ValueError) as exc:
        notes.append({"library": path.name, "issue": "unreadable"})
        logger.warning("Completion records could not be read: library=%s: %s",
                       path.name, exc)
        return []


def _libraries(runtime: object, info: object, collab_path: Path, instance: str,
               sources: list[dict], slugs: Mapping[str, str], rule: str,
               notes: list[dict]) -> list[dict]:
    """这个任务里的每一间库：公共柜＋目录里的每一间个人库。"""
    task_dir = Path(getattr(info, "dir"))
    registered_slugs = set()
    for source in sources:
        name = _username(runtime, int(source["source_user_id"]))
        if name:
            registered_slugs.add(tasks_mod.slugify_screener(name))
    libraries = [{"path": collab_path, "holder": None, "username": None,
                  "registered": True}]
    seen = {collab_path.name}
    for path in sorted(task_dir.glob("*.db")):
        if path.name in seen or path.name == collab_path.name:
            continue
        seen.add(path.name)
        username = slugs.get(path.stem)
        libraries.append({
            "path": path,
            "holder": path.stem,
            "username": username,
            "registered": path.stem in registered_slugs,
        })
    for library in libraries:
        library["records"] = _settled_records(library["path"], instance, rule, notes)
    return [library for library in libraries if library["records"]]


def _article_facts(info: object, keys: list[str]) -> dict[str, dict]:
    """文献的题名和年份：任务目录里文献库的文献表，只读三列。读不出来当没有。"""
    facts: dict[str, dict] = {}
    wanted = {key for key in keys if key}
    if not wanted:
        return facts
    task_dir = Path(getattr(info, "dir"))
    for path in sorted(task_dir.glob("*.db")):
        if path.name == "collaboration.db":
            continue
        try:
            with closing(sqlite3.connect(
                    path.resolve().as_uri() + "?mode=ro", uri=True,
                    timeout=5.0)) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT zotero_key,title,year FROM articles").fetchall()
        except sqlite3.Error:
            continue
        for row in rows:
            if row["zotero_key"] in wanted and row["zotero_key"] not in facts:
                facts[row["zotero_key"]] = {
                    "title": row["title"] or "",
                    "year": row["year"],
                }
        if len(facts) == len(wanted):
            break
    return facts


def _advice_of(parties: list[dict]) -> dict | None:
    """建议（只是建议，要负责人确认）：一份裁决、一份一致 → 以裁决为准。
    两份都是裁决、或都是一致：负责人必须选，不给建议。"""
    kinds = {party["record"]["payload"]["kind"] for party in parties}
    if kinds != {"adjudicated", "unanimous"}:
        return None
    for party in parties:
        if party["record"]["payload"]["kind"] == "adjudicated":
            return {"keep": party["record"]["seal_id"]}
    return None


def _stocktake(runtime: object, info: object) -> dict:
    """清点：只读。回所有「两份都算数、互相矛盾」的文献和这批记录的指纹。"""
    task_id = getattr(info, "task_id", "")
    collab_path = _collab_path(info)
    instance, protocol, sources = _protocol_and_sources(collab_path, task_id)
    rule = lifecycle.settled_rule_of(info)
    slugs = _participant_usernames(runtime, collab_path, protocol)
    notes: list[dict] = []
    libraries = _libraries(runtime, info, collab_path, instance, sources, slugs,
                           rule, notes)

    grouped: dict[tuple[str, str], dict[str, dict]] = {}
    for library in libraries:
        for record in library["records"]:
            payload = record["payload"]
            target = (payload["stage"], payload["item_key"])
            parties = grouped.setdefault(target, {})
            party = parties.setdefault(record["seal_id"], {
                "record": record, "holders": []})
            party["holders"].append({
                "library": "collab" if library["holder"] is None else library["holder"],
                "username": library["username"],
                "registered": library["registered"],
            })
    rows: list[dict] = []
    fingerprint: list[list] = []
    for target in sorted(grouped):
        parties = [grouped[target][seal_id] for seal_id in sorted(grouped[target])]
        if len(parties) < 2:
            continue
        visible = [holder for party in parties for holder in party["holders"]
                   if holder["library"] == "collab" or holder["registered"]]
        stage, key = target
        rows.append({
            "stage": stage,
            "item_key": key,
            "title": "",
            "year": None,
            "class": CLASS_STUCK if len(visible) == sum(
                len(party["holders"]) for party in parties) else CLASS_DORMANT,
            "advice": _advice_of(parties),
            "records": [{
                "seal_id": party["record"]["seal_id"],
                "kind": party["record"]["payload"]["kind"],
                "final_decision": party["record"]["payload"]["final_decision"],
                "sealed_at": party["record"]["payload"]["sealed_at"],
                "required": (sorted(set(party["record"]["payload"].get("required_uids")
                                        or []))
                             if party["record"]["payload"]["kind"] == "unanimous"
                             else None),
                "arbitrator_user_id": (
                    (party["record"]["payload"].get("arbitration") or {})
                    .get("arbitrator_user_id")
                    if party["record"]["payload"]["kind"] == "adjudicated" else None),
                "holders": party["holders"],
            } for party in parties],
        })
        fingerprint.append([stage, key,
                            sorted(party["record"]["seal_id"] for party in parties)])
    titles = _article_facts(info, [row["item_key"] for row in rows])
    for row in rows:
        facts = titles.get(row["item_key"]) or {}
        row["title"] = facts.get("title", "")
        row["year"] = facts.get("year")
    return {
        "version": seal_sha256(fingerprint),
        "items": rows,
        "notes": notes,
    }


def inventory_record_conflicts(runtime: object, info: object, user: Mapping) -> dict:
    """第一步「清点」（只读）：负责人看这个任务里哪些文献记录打架。"""
    _actor_id(user)
    return _stocktake(runtime, info)


def _void_evidence(old: Mapping, *, kept_seal_id: str, holders: list[str],
                   reason: str, actor_uid: int, request_id: str) -> dict:
    """一张被作废的记录留在回执里的证据：全文，加上谁、什么时候、因为哪一次
    批量处理、保留了哪一份、为什么（和「三档设置」那一步的作废证据同一套）。"""
    payload = old["payload"]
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
        "holders": holders,
        "replaced_by": kept_seal_id,
        "reason": reason,
        "batch_request_id": request_id,
        "actor_user_id": actor_uid,
        "voided_at": _utc_now(),
    }


def _holder_connection(inputs: object, path: Path):
    return inputs._reserved.connection(path)  # noqa: SLF001 - documented window channel


def _kept_record(inputs: object, info: object, instance: str,
                 holders: list[dict], seal_id: str) -> dict:
    """保留的那份记录的全文：从它的任一间库里现读（公共柜优先）。"""
    ordered = sorted(holders, key=lambda holder: 0 if holder["library"] == "collab" else 1)
    errors: list[str] = []
    for holder in ordered:
        if holder["library"] == "collab":
            conn = inputs.target_conn
        else:
            path = Path(getattr(info, "dir")) / f"{holder['library']}.db"
            conn = _holder_connection(inputs, path) if path.is_file() else None
        if conn is None:
            continue
        try:
            for record in list_seals_on(conn, task_instance_id=instance):
                if record["seal_id"] == seal_id:
                    return record
            errors.append(f"{holder['library']}: not found")
        except (TerminalFactsUnavailable, sqlite3.Error, OSError, ValueError) as exc:
            errors.append(f"{holder['library']}: {exc}")
    raise RecordConflictsError(
        "record_conflicts_unavailable",
        f"{SAY_SEALS} ({'; '.join(errors) or 'no holder'})")


def _decisions_of(payload: Mapping, stock: dict) -> list[dict]:
    """请求里的处理清单，逐条核对：文献在清点里、保留的编号是清点里的那份。"""
    decisions = payload.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        raise RecordConflictsError("invalid_decisions", "decisions must be a non-empty list")
    rows = {(row["stage"], row["item_key"]): row for row in stock["items"]}
    prepared: list[dict] = []
    for item in decisions:
        if not isinstance(item, Mapping):
            raise RecordConflictsError("invalid_decisions", "each decision must be an object")
        stage = item.get("stage")
        key = item.get("item_key")
        keep = item.get("keep")
        row = rows.get((stage, key)) if isinstance(stage, str) and isinstance(key, str) else None
        if row is None:
            raise RecordConflictsError("record_conflicts_unknown_item",
                                       f"{SAY_ITEM} ({stage}, {key})")
        if keep is None:
            raise RecordConflictsError("record_conflicts_keep_none", SAY_KEEP_NONE)
        seal_ids = {record["seal_id"] for record in row["records"]}
        if keep not in seal_ids:
            raise RecordConflictsError("invalid_keep", SAY_KEEP)
        prepared.append({"row": row, "keep": keep})
    return prepared


def resolve_record_conflicts(runtime: object, info: object, user: Mapping,
                             payload: Mapping) -> dict:
    """第二步「确认」：按清点的版本号，把没保留的那些作废，写一张回执。

    在任务锁内、保留各间涉事库的写窗里做完；版本号对不上、或哪份记录在清点之后
    又动过：409，什么都不改。作废＝:func:`coscreen.team_terminal_facts.void_seal_on`
    （同一套作废办法：记录从表里退下来、全文留进回执），不删除。原来登记不上的库
    不在这里补登记：下一次名单管理或保存时按正常的登记路子登记上。
    """
    actor_id = _actor_id(user)
    if not isinstance(payload, Mapping):
        raise RecordConflictsError("invalid_payload", "body must be a JSON object")
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise RecordConflictsError("invalid_reason", SAY_REASON)
    version = payload.get("version")
    if not isinstance(version, str) or not version:
        raise RecordConflictsError("invalid_version", "version is required")
    request_id = uuid.uuid4().hex
    collab_path = _collab_path(info)
    instance, protocol, sources = _protocol_and_sources(collab_path, getattr(info, "task_id", ""))
    from custom_backend.team_screening_write import retained_team_write_inputs

    stock = _stocktake(runtime, info)
    if stock["version"] != version:
        raise RecordConflictsError("record_conflicts_version", SAY_VERSION)
    prepared = _decisions_of(payload, stock)

    void_targets: dict[Path, list] = {}
    for item in prepared:
        row = item["row"]
        for record in row["records"]:
            if record["seal_id"] == item["keep"]:
                continue
            for holder in record["holders"]:
                if holder["library"] == "collab":
                    path = collab_path
                else:
                    path = Path(getattr(info, "dir")) / f"{holder['library']}.db"
                void_targets.setdefault(path, []).append({
                    "seal_id": record["seal_id"],
                    "stage": row["stage"],
                    "item_key": row["item_key"],
                    "keep": item["keep"],
                    "keep_holders": next(r["holders"] for r in row["records"]
                                         if r["seal_id"] == item["keep"]),
                })

    extra_paths = {path for path in void_targets if path != collab_path}
    for item in prepared:                       # 保留的那份也要在窗里读得到
        for holder in next(record["holders"] for record in item["row"]["records"]
                           if record["seal_id"] == item["keep"]):
            if holder["library"] != "collab":
                extra_paths.add(Path(getattr(info, "dir")) / f"{holder['library']}.db")
    extra_paths = sorted(extra_paths)
    voided: list[dict] = []
    member_conns: list = []
    kept_rows = [{ "stage": item["row"]["stage"], "item_key": item["row"]["item_key"],
                   "seal_id": item["keep"]} for item in prepared]
    result_payload: dict | None = None
    window_inputs = None
    body_completed = False
    try:
        with retained_team_write_inputs(
                runtime, info, dict(user), target_kind="collab",
                operation=TeamOperation(name=lifecycle._MANAGEMENT_OPERATION_NAME,  # noqa: SLF001 - 同包常量
                                        stage=lifecycle._MANAGEMENT_OPERATION_STAGE),  # noqa: SLF001
                item_keys=(_SENTINEL_KEY,),
                extra_reserve_paths=extra_paths) as inputs:
            window_inputs = inputs
            instance = inputs.plan.binding.task_instance_id
            owner_id = lifecycle._owner_of(inputs)  # noqa: SLF001 - 同包判定
            if actor_id != owner_id:
                raise RecordConflictsError("not_owner", "only the task owner may resolve record conflicts")
            for path, targets in sorted(void_targets.items()):
                conn = inputs.target_conn if path == collab_path else _holder_connection(inputs, path)
                if conn is None:
                    raise RecordConflictsError(
                        "record_conflicts_unavailable",
                        f"{SAY_SEALS} ({path.name} is not reserved)")
                for target in targets:
                    current = read_seal_on(conn, task_instance_id=instance,
                                           stage=target["stage"], item_key=target["item_key"])
                    if current is None or current["seal_id"] != target["seal_id"]:
                        raise RecordConflictsError("record_conflicts_version", SAY_VERSION)
            for path, targets in sorted(void_targets.items()):
                conn = inputs.target_conn if path == collab_path else _holder_connection(inputs, path)
                for target in targets:
                    keep_record = _kept_record(inputs, info, instance,
                                               target["keep_holders"], target["keep"])
                    old = void_seal_on(conn, target["seal_id"], keep_record,
                                       archived_at=_utc_now())
                    holder_name = "collab" if path == collab_path else path.stem
                    voided.append(_void_evidence(
                        old, kept_seal_id=target["keep"], holders=[holder_name],
                        reason=reason.strip(), actor_uid=actor_id, request_id=request_id))
                if path != collab_path:
                    member_conns.append(conn)
            # 回执先写上（还没提交）：回执里有被作废记录的全文，是这条记录唯一
            # 的留痕，写它失败时必须什么都不落盘——写窗收尾把各间库回滚得和
            # 动手之前一个字节一样。回执写好之后作废才留在成员库里（窗仍锁着
            # 这些库，不与别人交错），公共柜最后由写窗收尾提交。
            receipt = append_receipt_on(inputs.target_conn, {
                "schema": "team_flow_receipt.v1",
                "task_instance_id": instance,
                "actor_user_id": actor_id,
                "operation": OPERATION,
                "request_id": request_id,
                "request_sha256": seal_sha256({
                    "operation": OPERATION, "version": version,
                    "kept": kept_rows, "reason": reason.strip()}),
                "result": {
                    "request_id": request_id,
                    "operation": OPERATION,
                    "stocktake_version": version,
                    "reason": reason.strip(),
                    "kept": kept_rows,
                    "voided_count": len(voided),
                },
                "internal_evidence": {
                    "target_kind": "collab",
                    "repair": "record_conflicts",
                    "confirmed_by_user_id": actor_id,
                    "voided_seals": voided,
                },
                "recorded_at": _utc_now(),
                "source_registration_id": None,
                "source_generation": None,
            })
            for conn in member_conns:
                conn.commit()
            result_payload = {
                "outcome": "committed",
                "changed": True,
                "request_id": request_id,
                "stocktake_version": version,
                "kept": kept_rows,
                "voided_count": len(voided),
                "receipt": receipt,
            }
            body_completed = True
    except BaseException as exc:  # noqa: BLE001 - 区分 body 失败与 commit 不可判定
        if body_completed:
            unknown_cleanup = (window_inputs.cleanup_errors
                               if window_inputs is not None else ())
            return {
                "outcome": "unknown", "changed": False,
                "request_id": request_id, "receipt": None,
                "cleanup_errors": tuple(unknown_cleanup),
                "error": f"{type(exc).__name__}: {exc}",
            }
        raise
    cleanup = window_inputs.cleanup_errors if window_inputs is not None else ()
    result_payload["cleanup_errors"] = tuple(cleanup)
    logger.warning(
        "Record conflicts resolved: task=%s actor=%s kept=%s voided=%s",
        getattr(info, "task_id", ""), actor_id, len(kept_rows), len(voided))
    return result_payload


def register_team_record_conflict_routes(
    app: Any,
    require_user: Callable[..., dict],
    owner_store_gate: Callable[[str, dict], tuple],
    task_is_team: Callable[[object], bool],
) -> None:
    """在 ``app`` 上注册记录打架的两步接口（和别的修复接口同一个注册办法）。

    ``owner_store_gate`` 是协作管理入口共用的负责人闸门，回 ``(任务信息, 协作库
    路径)``；``task_is_team`` 判断是不是团队任务。开关 ``RECORD_CONFLICTS_SETTING``
    关着时两个接口都回 404「不可用」。
    """

    def _http(exc: RecordConflictsError) -> HTTPException:
        if exc.code == "not_owner":
            return HTTPException(403, {"error_code": exc.code, "message": exc.detail})
        if exc.code == "record_conflicts_off":
            return HTTPException(404, {"error_code": exc.code,
                                       "message_key": "team.repair." + exc.code,
                                       "message": exc.detail})
        if exc.code == "record_conflicts_version":
            return HTTPException(409, {"error_code": exc.code,
                                       "message_key": "team.repair." + exc.code,
                                       "message": exc.detail})
        if exc.code == "record_conflicts_unavailable":
            return HTTPException(503, {"error_code": exc.code,
                                       "message_key": "team.repair." + exc.code,
                                       "message": exc.detail, "retryable": True})
        if exc.code.startswith("invalid_") or exc.code in (
                "record_conflicts_unknown_item", "record_conflicts_keep_none"):
            return HTTPException(400, {"error_code": exc.code,
                                       "message_key": "team.repair." + exc.code,
                                       "message": exc.detail})
        return HTTPException(409, {"error_code": exc.code,
                                   "message_key": "team.repair." + exc.code,
                                   "message": exc.detail})

    def _entry(task_id: str, user: dict):
        if not runtime_switches.RECORD_CONFLICTS_SETTING:
            raise RecordConflictsError("record_conflicts_off", SAY_OFF)
        info = owner_store_gate(task_id, user)[0]
        if not task_is_team(info):
            raise RecordConflictsError("record_conflicts_not_needed", SAY_NOT_TEAM)
        return info

    @app.get(ROUTES_PATH)
    def record_conflicts_stocktake(task_id: str,
                                   user: dict = Depends(require_user)) -> dict:
        """第一步「清点」（只读，只有负责人）：哪些文献的记录打架。"""
        try:
            info = _entry(task_id, dict(user))
            return inventory_record_conflicts(
                app.state.review_workflow, info, dict(user))
        except RecordConflictsError as exc:
            raise _http(exc) from exc

    @app.post(ROUTES_PATH)
    def record_conflicts_resolve(task_id: str, payload: dict,
                                 user: dict = Depends(require_user)) -> dict:
        """第二步「确认」（只有负责人）：按清点的版本号把没保留的那些作废。"""
        if not isinstance(payload, dict):
            raise HTTPException(400, {"error_code": "invalid_payload",
                                      "message": "body must be a JSON object"})
        try:
            info = _entry(task_id, dict(user))
            return resolve_record_conflicts(
                app.state.review_workflow, info, dict(user), payload)
        except RecordConflictsError as exc:
            raise _http(exc) from exc
