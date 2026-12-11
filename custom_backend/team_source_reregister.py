"""团队任务里，一个人的库文件被换成另一间库以后，由负责人确认、按现在的文件重新登记。

背景（2.1.8）：团队任务的公共柜（协作库）里有一张来源清单，记着「谁的库是哪个文件、
文件里的编号是多少」。读队列、投票、名单管理都先核对这张清单：库文件里的编号和登记的
对不上，整个团队任务就停住（投票 409 ``source_identity_unresolved``、名单管理 409、
队列里每一行只读）。同一间库的副本盖回去、整个任务文件夹搬走都认得出，不会停；只有
放进来的确实是**另一间库**才会停。拦住是对的——不拦就可能把别人的库当成这个人的；
缺的是出口。这个模块就是那个出口，只给负责人用：

- :func:`list_library_mismatches`：清单上谁的库现在对不上。只算给团队面板那次请求用
  （每间库一次很小的只读查询），不进保存、取队列这些每次都走的路径。
- :func:`inspect_source`：第一步「看清点」，只读。回这是谁的库、原来登记的编号、现在
  文件的编号、文件能不能读、里面有没有和现有记录**矛盾**的完成记录。
- :func:`run_source_reregister`：第二步「确认」。原来那条登记退场（留归档证据），现在
  的文件按它的真实编号重新登记，写一张回执；同一个人还是同一个人，名单不变。

确认这一步的边界：

- 现在的文件里有矛盾的完成记录：不自动挑，拒绝并回清点结果，什么都不改。
- 现在的文件不在了或者读不出来：拒绝，附仓库里现成的那类恢复提示——不是这个出口管的情况。
- 重复点是安全的：已经重新登记过再点一次，回当前的状态，不再退场一次。
- 原来那个库文件已经不在了，它里面的记录没法枚举。退场证据如实记成「零证据、没法核对」，
  绝不伪造；公共柜里和别的成员库里本来就找得到的完成记录，重新登记以后照样找得到。

路由由 :func:`register_team_source_reregister_routes` 挂在 ``app`` 上（和别的修复接口
同一个注册办法，不往 main.py 里加函数）。
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from coscreen import task_collaboration as collaboration_mod
from coscreen import team_terminal_registry as registry
from coscreen.team_flow_receipts import append_receipt_on
from coscreen.team_terminal_facts import sha256 as seal_sha256
from fastapi import Depends, HTTPException

from custom_backend import team_source_lifecycle as lifecycle

__all__ = [
    "SourceReregisterError",
    "list_library_mismatches",
    "inspect_source",
    "run_source_reregister",
    "register_team_source_reregister_routes",
]

logger = logging.getLogger(__name__)

#: 原因：库文件换过。写进退场那一行、归档证据和回执。
REASON = "library_file_replaced"
#: 回执里的操作名。
OPERATION = "team_management:source_reregister"
#: 第一步（只读）和第二步（确认）的路径。
ROUTES_PATH = "/api/tasks/{task_id}/collaboration/repair/source-reregister"
#: 看清点的几种结果。
STATUSES = (
    "ready",            # 对不上，现在的文件能读、没有矛盾的记录：可以确认
    "blocked",          # 对不上，现在的文件里有矛盾的记录：拒绝
    "consistent",       # 登记和文件对得上：不需要重新登记（包括已经重新登记过）
    "not_registered",   # 这个人的库不在清单上（开关关着时负责人就是这样）：现在不需要
    "file_missing",     # 登记的那个文件不在了
    "file_unreadable",  # 文件在，读不出编号
    "unsupported",      # 别的核对问题（旧格式的登记等）：这个出口不管
)

# 拒绝时回给页面的那一句（英文；页面词典里登记了它各种语言的译文）。
SAY_NOT_NEEDED = "This library does not need to be re-registered now."
SAY_CLASH = ("This library holds completion records that clash with the existing ones. "
             "Deal with those records first.")
SAY_FILE = "The library file is missing or cannot be read; this entry cannot deal with it."
SAY_UNSUPPORTED = ("This library cannot be verified for another reason; "
                   "this entry cannot deal with it.")
SAY_CHANGED = "The library file changed again. Look at the stocktake once more."
SAY_REGISTRY = "The list of record sources cannot be read right now. Try again later."
SAY_NOT_OWNER = "Only the task owner can re-register a library."

_REGISTRY_ERRORS = (
    sqlite3.Error, OSError, registry.TerminalRegistryStateError,
    registry.TerminalRegistryUnavailable, registry.TerminalRegistryPayloadInvalid)


class SourceReregisterError(RuntimeError):
    """重新登记被拒（typed；HTTP 层按 :attr:`code` 映射成 409/400/403）。"""

    def __init__(self, code: str, detail: str = "", *, item_keys: tuple = (),
                 recovery: dict | None = None) -> None:
        super().__init__(f"source re-registration refused: {code}: {detail}")
        self.code = code
        self.detail = detail
        self.item_keys = tuple(item_keys)
        self.recovery = recovery


def _utc_now() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _collab_path(info: object) -> Path:
    return Path(collaboration_mod.shared_store_path(getattr(info, "dir")))


def _reader(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15.0)


def _registry(info: object) -> tuple[Path, str, list[dict]]:
    """协作库的路径、这个任务的协议编号、清单上全部有效登记；读不出来抛 typed 错。"""
    collab_path = _collab_path(info)
    try:
        with closing(_reader(collab_path)) as reader:
            reader.row_factory = sqlite3.Row
            reader.execute("BEGIN")
            protocol = registry.read_protocol_for_task_on(
                reader, task_id=getattr(info, "task_id"))
            if protocol is None:
                raise SourceReregisterError(
                    "source_reregister_not_needed", SAY_NOT_NEEDED)
            instance = protocol["task_instance_id"]
            records = registry.list_sources_on(
                reader, task_instance_id=instance, status="active")
    except SourceReregisterError:
        raise
    except _REGISTRY_ERRORS as exc:
        raise SourceReregisterError("source_registry_unavailable", SAY_REGISTRY) from exc
    return collab_path, instance, [dict(record) for record in records]


def _positive_user_id(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SourceReregisterError("invalid_target", "user_id must be a positive int")
    return value


def _actor_id(user: Mapping) -> int:
    user_id = user.get("user_id") if isinstance(user, Mapping) else None
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise SourceReregisterError("invalid_user", "authenticated user_id missing")
    return user_id


def _username(runtime: object, user_id: int) -> str:
    return lifecycle._accounts_username_for(runtime, user_id) or ""  # noqa: SLF001 - 同包的只读点查


def _stocktake(runtime: object, info: object, target_user_id: int) -> dict:
    """看清点：只读，什么都不改。结果里的 ``status`` 取值见 :data:`STATUSES`。"""
    username = _username(runtime, target_user_id)
    view: dict[str, Any] = {
        "user_id": target_user_id,
        "username": username,
        "registered_library_id": None,
        "registered_generation": None,
        "registered_registration_id": None,
        "current_library_id": None,
        "file_readable": False,
        "clashing_item_keys": [],
    }
    if not username:
        return {**view, "status": "not_registered"}
    collab_path, instance, records = _registry(info)
    record = next((item for item in records
                   if int(item["source_user_id"]) == target_user_id), None)
    if record is None:
        return {**view, "status": "not_registered"}
    view.update(
        registered_library_id=record["source_library_id"],
        registered_generation=int(record["generation"]),
        registered_registration_id=record["registration_id"])
    task_dir = Path(getattr(info, "dir"))
    path = lifecycle._member_path(info, username)  # noqa: SLF001 - 这个人现在的库文件
    try:
        lifecycle.resolve_source_identity(task_dir=task_dir, source=record)
    except lifecycle.SourceIdentityIssue as exc:
        issue = exc.reason
    else:
        return {**view, "status": "consistent"}
    if issue == "not_regular_file" or path is None or not path.is_file():
        return {**view, "status": "file_missing", "issue": issue}
    current_library_id = lifecycle._member_library_identity(path)  # noqa: SLF001 - 只读点查
    if current_library_id is None:
        return {**view, "status": "file_unreadable", "issue": issue}
    view.update(current_library_id=current_library_id, file_readable=True)
    if issue != "library_mismatch":
        return {**view, "status": "unsupported", "issue": issue}
    clashing = lifecycle._clashing_keys_outside_the_window(  # noqa: SLF001 - 现成的判断，不另写一套
        info, collab_path, instance=instance, path=path)
    return {**view,
            "status": "blocked" if clashing else "ready",
            "clashing_item_keys": [str(key) for key in clashing]}


def list_library_mismatches(runtime: object, info: object) -> list[dict]:
    """来源清单上，谁的库文件和登记的对不上（给团队面板那次请求用）。

    每一条：``user_id``、``username``、``issue``（核对没通过的原因）、登记的编号、
    现在文件的编号（读得出来才有）。清单读不出来当作没有——这只是一句提示，真正拦人的
    核对在别处，所以本函数不抛。
    """
    found: list[dict] = []
    try:
        _collab_path, _instance, records = _registry(info)
        task_dir = Path(getattr(info, "dir"))
        for record in records:
            try:
                lifecycle.resolve_source_identity(task_dir=task_dir, source=record)
            except lifecycle.SourceIdentityIssue as exc:
                issue = exc.reason
            else:
                continue
            user_id = int(record["source_user_id"])
            username = _username(runtime, user_id)
            path = lifecycle._member_path(info, username)  # noqa: SLF001
            found.append({
                "user_id": user_id,
                "username": username,
                "issue": issue,
                "registered_library_id": record["source_library_id"],
                "current_library_id": (
                    lifecycle._member_library_identity(path)  # noqa: SLF001 - 只读点查
                    if path is not None and path.is_file() else None),
            })
    except Exception:  # noqa: BLE001 - 提示算不出来就当没有；核对照旧在别处拦
        logger.debug("library mismatches could not be listed: task=%s",
                     getattr(info, "task_id", ""), exc_info=True)
    return found


def inspect_source(runtime: object, info: object, user: Mapping,
                   target_user_id: object) -> dict:
    """第一步「看清点」（只读）：负责人看这个人的库现在是什么情况。"""
    _actor_id(user)
    return _stocktake(runtime, info, _positive_user_id(target_user_id))


def _refusal(stock: dict) -> SourceReregisterError:
    """看清点的结果是不能确认时，对应的拒绝。"""
    status = stock["status"]
    if status == "blocked":
        return SourceReregisterError(
            "source_reregister_clash", SAY_CLASH,
            item_keys=tuple(stock["clashing_item_keys"]))
    if status == "file_missing":
        return SourceReregisterError(
            "source_file_missing", SAY_FILE,
            recovery=lifecycle.retirement_recovery_payload("member_library_missing"))
    if status == "file_unreadable":
        return SourceReregisterError(
            "source_file_unreadable", SAY_FILE,
            recovery=lifecycle.retirement_recovery_payload(
                "retirement_source_unverifiable"))
    if status == "not_registered":
        return SourceReregisterError("source_reregister_not_needed", SAY_NOT_NEEDED)
    return SourceReregisterError("source_reregister_unsupported", SAY_UNSUPPORTED)


def _archive_evidence(stock: dict) -> dict:
    """退场证据：原来那个库文件已经不在了，里面的记录没法枚举——如实记成零证据。"""
    return {
        "enumeration": f"{REASON}: the registered library file is gone, "
                       "its records cannot be enumerated",
        "registration_id": stock["registered_registration_id"],
        "generation": stock["registered_generation"],
        "seal_count": 0,
        "seals": [],
        "receipt_ids": [],
        "verified_per_copy": False,
        "forced": False,
        "reason": REASON,
        "registered_library_id": stock["registered_library_id"],
        "current_library_id": stock["current_library_id"],
    }


def _outcome(stock: dict, *, changed: bool, receipt: dict | None = None) -> dict:
    return {"outcome": "committed", "changed": changed, "idempotent": not changed,
            "status": stock["status"], "source": stock, "receipt": receipt}


def run_source_reregister(runtime: object, info: object, user: Mapping,
                          target_user_id: object) -> dict:
    """第二步「确认」：原登记退场，现在的文件按真实编号重新登记，写回执。

    在任务锁内、一个协作库事务里做完；中途任何失败整笔回滚。清单在看清点之后被别人
    改过（多半是另一个窗口刚确认过）：什么都不改，回当前的状态。
    """
    actor_id = _actor_id(user)
    target = _positive_user_id(target_user_id)
    with runtime.lock(info.task_id):
        stock = _stocktake(runtime, info, target)
        if stock["status"] == "consistent":
            return _outcome(stock, changed=False)
        if stock["status"] != "ready":
            raise _refusal(stock)
        collab_path, instance, _records = _registry(info)
        task_dir = Path(getattr(info, "dir"))
        path = lifecycle._member_path(info, stock["username"])  # noqa: SLF001
        request_id = uuid.uuid4().hex
        request_sha256 = seal_sha256({
            "operation": OPERATION, "target_user_id": target,
            "previous_registration_id": stock["registered_registration_id"],
            "current_library_id": stock["current_library_id"], "reason": REASON})
        writer = sqlite3.connect(str(collab_path), timeout=15.0)
        committed = False
        try:
            writer.row_factory = sqlite3.Row
            writer.execute("BEGIN IMMEDIATE")
            current = registry.active_source_on(
                writer, task_instance_id=instance, source_user_id=target)
            if (current is None
                    or current["registration_id"] != stock["registered_registration_id"]):
                # 清单变了：不碰任何东西，回现在的状态。
                writer.rollback()
                return _outcome(_stocktake(runtime, info, target), changed=False)
            now_library_id = lifecycle._member_library_identity(path)  # noqa: SLF001
            if now_library_id != stock["current_library_id"]:
                raise SourceReregisterError("source_reregister_changed", SAY_CHANGED)
            if now_library_id == current["source_library_id"]:
                writer.rollback()
                return _outcome(_stocktake(runtime, info, target), changed=False)
            evidence = _archive_evidence(stock)
            registry.retire_source_on(
                writer, registration_id=current["registration_id"],
                retired_reason=f"{REASON}:{request_id}",
                archive_watermark=seal_sha256(evidence))
            token = lifecycle.make_source_identity(
                task_dir=task_dir, source_path=path, source_user_id=target,
                source_library_id=now_library_id)
            record = registry.register_source_on(
                writer, task_instance_id=instance, source_user_id=target,
                source_library_id=now_library_id, source_path_identity=token)
            receipt = append_receipt_on(writer, {
                "schema": "team_flow_receipt.v1",
                "task_instance_id": instance,
                "actor_user_id": actor_id,
                "operation": OPERATION,
                "request_id": request_id,
                "request_sha256": request_sha256,
                "result": {
                    "request_id": request_id,
                    "operation": OPERATION,
                    "target_user_id": target,
                    "target_username": stock["username"],
                    "reason": REASON,
                    "previous_registration_id": current["registration_id"],
                    "previous_library_id": current["source_library_id"],
                    "registration_id": record["registration_id"],
                    "generation": int(record["generation"]),
                    "current_library_id": now_library_id,
                },
                "internal_evidence": {
                    "target_kind": "collab",
                    "repair": "source_reregister",
                    "confirmed_by_user_id": actor_id,
                    "archive_evidence": evidence,
                },
                "recorded_at": _utc_now(),
                "source_registration_id": None,
                "source_generation": None,
            })
            writer.commit()
            committed = True
        except BaseException:
            if not committed:
                try:
                    writer.rollback()
                except sqlite3.Error:
                    pass
            raise
        finally:
            try:
                writer.close()
            except sqlite3.Error:
                pass
        logger.warning(
            "Source library re-registered: task=%s actor=%s target=%s previous=%s current=%s",
            getattr(info, "task_id", ""), actor_id, target,
            current["source_library_id"], now_library_id)
        final = _stocktake(runtime, info, target)
        return _outcome(final, changed=True, receipt=receipt)


def register_team_source_reregister_routes(
    app: Any,
    require_user: Callable[..., dict],
    owner_store_gate: Callable[[str, dict], tuple],
    task_is_team: Callable[[object], bool],
) -> None:
    """在 ``app`` 上注册重新登记的两步接口（和别的修复接口同一个注册办法）。

    ``owner_store_gate`` 是协作管理入口共用的负责人闸门（服务器模式、任务在不在、负责人
    是谁），和邀请、授权那些接口同一道门，回 ``(任务信息, 协作库路径)``；``task_is_team``
    判断是不是团队任务。
    """

    def _http(exc: SourceReregisterError) -> HTTPException:
        if exc.code == "not_owner":
            return HTTPException(403, SAY_NOT_OWNER)
        if exc.code.startswith("invalid_"):
            return HTTPException(400, {"error_code": exc.code,
                                       "message_key": "team.repair." + exc.code,
                                       "message": str(exc)})
        retryable = exc.code == "source_registry_unavailable"
        body: dict[str, Any] = {
            "error_code": exc.code,
            "message_key": "team.repair." + exc.code,
            "message": exc.detail,
            "retryable": retryable,
        }
        if exc.item_keys:
            body["item_keys"] = list(exc.item_keys)
        if exc.recovery is not None:
            body["recovery"] = dict(exc.recovery)
        return HTTPException(503 if retryable else 409, body)

    def _entry(task_id: str, user: dict):
        """共用的几道门：别的协作接口那道负责人闸门，然后看是不是团队任务。"""
        info = owner_store_gate(task_id, user)[0]
        if not task_is_team(info):
            raise SourceReregisterError("source_reregister_not_needed", SAY_NOT_NEEDED)
        return info

    @app.get(ROUTES_PATH)
    def source_reregister_preview(task_id: str, user_id: int,
                                  user: dict = Depends(require_user)) -> dict:
        """第一步「看清点」（只读，只有负责人）：这个人的库现在是什么情况。"""
        try:
            info = _entry(task_id, dict(user))
            return inspect_source(app.state.review_workflow, info, dict(user), user_id)
        except SourceReregisterError as exc:
            raise _http(exc) from exc

    @app.post(ROUTES_PATH)
    def source_reregister_confirm(task_id: str, payload: dict,
                                  user: dict = Depends(require_user)) -> dict:
        """第二步「确认」（只有负责人）：原登记退场，现在的文件按真实编号重新登记。"""
        if not isinstance(payload, dict):
            raise HTTPException(400, {"error_code": "invalid_payload",
                                      "message": "body must be a JSON object"})
        try:
            info = _entry(task_id, dict(user))
            return run_source_reregister(
                app.state.review_workflow, info, dict(user), payload.get("user_id"))
        except SourceReregisterError as exc:
            raise _http(exc) from exc
