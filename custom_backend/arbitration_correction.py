"""更正已生效裁决的只读地基：谁能更正的判断（下一步直接调用）。

本模块不写任何东西：裁决记录、完成记录、决定表一概不动。「更正」本身的
写入接口属于下一步的工作，它会直接调用这里的 ``correction_permission``
（谁能更正），输入输出合同见 docstring。

裁决员身份的判断与裁决会话入口同一道（arbitration_session_api.
_require_reconciler_entry）：任务角色状态 participants 里 config 为 ok
且 role 为 reconciler 的参与者才是本任务的裁决员，本模块不另写一套。
"""
from __future__ import annotations

from typing import Any, Mapping

__all__ = [
    "correction_permission",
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
