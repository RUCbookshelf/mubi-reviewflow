"""Task API routes for persistent independent coding and consensus.

The host must supply a task-scoped shared DB path and an authorization callback.
The existing per-user screener DB is not a shared consensus store.

2.1.6 P17：team 任务的 rater/consensus/freeze 写改经 P15
``app.state.review_workflow.mutate`` 真实 team 门（coder 走
``coding_rater_submit``=collab 目标；reconciler 走
``coding_consensus_append``/``coding_consensus_freeze``=collab 目标，权限仍
是原 ``coding:submit``/``consensus:write``/``consensus:freeze`` action，不加
个人写 policy——C08 addendum 口径）。writer 在保留窗口内收到绑定的
``ctx.write_inputs``，存储写经 ``conn=inputs.collab_conn``（与检查/提交目标
同一对象，绝不重连）；freeze 的全部 consensus ID 在同一把 collab 保留连接上
解析真实键域，整批通过才写，单窗口整批提交（不逐键开短窗放锁再写）。
personal/legacy 任务保持原 write_guard/guarded_consensus_write 路径零变化。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from typing import Any, Callable, Literal

from fastapi import Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from coscreen import coding_consensus
from coscreen.coding_agreement import summarize_agreement


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


#: 编码共识端点的请求体大小上限（2MB；字段本身有 max_length，此处挡无界
#: value/source/ID 列表的整包放大）。
MAX_CONSENSUS_BODY_BYTES = 2 * 1024 * 1024


async def _body_within_limit(request: Request) -> None:
    # 先按 Content-Length 提前拒绝超限请求；头部缺失/非法（chunked 传输）
    # 时回退到读取实体后的精确校验（MM2-03/MM4-04：缺头曾完全不设卡——
    # 同一 3MB 体，带 Content-Length 时 413、chunked 时放行）。口径与
    # report_evidence_api.size_guard 一致。
    header = request.headers.get("content-length")
    if header:
        try:
            length = int(header)
        except ValueError:
            length = None
        if length is not None and length > MAX_CONSENSUS_BODY_BYTES:
            raise HTTPException(413, "Request body exceeds the coding consensus limit (2 MB).")
    if len(await request.body()) > MAX_CONSENSUS_BODY_BYTES:
        raise HTTPException(413, "Request body exceeds the coding consensus limit (2 MB).")


class RaterRecordIn(_Input):
    expected_policy_version: int | None = Field(default=None, ge=1)
    item_key: str = Field(min_length=1, max_length=300)
    field_key: str = Field(min_length=1, max_length=200)
    value: Any
    source: dict[str, Any]
    rationale: str = Field(default="", max_length=4000)


class ConsensusRecordIn(RaterRecordIn):
    rationale: str = Field(min_length=1, max_length=4000)
    rater_record_ids: list[int] = Field(default_factory=list, max_length=10000)


class FreezeIn(_Input):
    name: str = Field(min_length=1, max_length=200)
    consensus_ids: list[int] = Field(min_length=1, max_length=10000)


class AgreementIn(_Input):
    field_key: str = Field(min_length=1, max_length=200)
    rater_ids: tuple[str, str]
    absolute_tolerance: Any = None


# ---------------------------------------------------------------------------
# P17 team 写路径辅助（模块级，供三个写端点共用；legacy 路径零变化）
# ---------------------------------------------------------------------------
def _team_runtime(app: Any):
    """P15 ``WorkflowRuntime`` 惰性解析（宿主注册 ``app.state`` 后即生效）。"""
    return getattr(app.state, "review_workflow", None)


def _is_team_task(runtime: Any, task_id: str) -> bool:
    """team 判定只认可信派生（P15 ``is_team``）；解析失败退回 legacy 路径。"""
    try:
        return bool(runtime.is_team(task_id))
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 —— 无协作库/旧宿主：保持 legacy 行为
        return False


def _team_request_id(prefix: str) -> str:
    return f"{prefix}:{uuid.uuid4().hex}"


def _client_request_id(x_request_id: str | None) -> str | None:
    """Canonicalize the request number the page sent, or pass absence through.

    The page numbers every write with a UUID and repeats that number when it
    retries. A malformed number is refused before anything else is examined,
    with the same sentence the single-decision routes use: a number the
    server can never recognize would silently lose the receipt guarantee
    that makes a retry safe.
    """
    if not isinstance(x_request_id, str):
        # Over HTTP the value is always a string or None; tests that call the
        # captured route handlers directly see the Header default marker
        # object instead, which counts as "no header sent".
        return None
    try:
        return str(uuid.UUID(x_request_id))
    except (ValueError, AttributeError) as exc:
        raise HTTPException(400, "X-Request-ID must be a UUID.") from exc


def _request_id(x_request_id: str | None, prefix: str) -> str:
    """Use the page's request number when present, else mint one as before.

    Repeating a number on a retry lands on the receipt of the first attempt:
    the team write path replays the original result instead of adding another
    version or consensus record, and the same number with different content
    is refused by that same receipt check. A caller that sends no number
    keeps the old behaviour: every request is a new one.
    """
    return x_request_id if x_request_id is not None else _team_request_id(prefix)


#: ``coscreen.coding_consensus.append_consensus_record`` refuses a consensus
#: save whose cited coder records are no longer each coder's latest revision;
#: this exact sentence is the stable signal the storage layer raises.
CONSENSUS_INPUTS_STALE_SIGNAL = (
    "consensus inputs must be each coder's latest revision")

#: The sentence the route itself answers with; the page dictionary registers
#: it verbatim under the ``coding.consensus_inputs_stale`` key.
CONSENSUS_INPUTS_STALE_MESSAGE = (
    "编码员的值已更新，请刷新这一格后再保存核对结果。")


def _stale_inputs_http(item_key: str, field_key: str) -> HTTPException:
    """A consensus save cites a coder record that is no longer the latest one.

    Nothing was written. The coder's value moved under the review, so the
    retry that can succeed is "refresh the cell, then save again": the route
    answers 409 with a dedicated code so the page can tell this state
    conflict apart from a malformed request (400).
    """
    return HTTPException(409, {
        "error_code": "coding_consensus_inputs_stale",
        "message_key": "coding.consensus_inputs_stale",
        "params": {"item_key": item_key, "field_key": field_key},
        "details": CONSENSUS_INPUTS_STALE_SIGNAL,
        "message": CONSENSUS_INPUTS_STALE_MESSAGE,
    })


def _team_request_sha256(payload: dict) -> str:
    """幂等摘要（canonical JSON→SHA-256；仅作 receipt 一致性键，非业务校验）。"""
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _team_unknown_outcome_http(envelope: Any) -> HTTPException:
    """S2：``outcome != 'committed'`` 的 mutate 信封 → 显式结构化 409。

    unknown（提交结果不可判定，可能已提交）绝不能以 200+null 吞掉：统一按
    团队结构化错误惯例给出 typed 载荷 + 可重试提示——幂等 receipt 保证用
    **相同 request_id** 重试要么拿到原结果、要么确认提交，无双写。
    """
    request_id = envelope.get("request_id") if isinstance(envelope, dict) else None
    details = (envelope.get("error") if isinstance(envelope, dict) else None
               ) or "commit outcome could not be determined"
    return HTTPException(409, {
        "code": "team_flow_unknown_outcome",
        "message_key": "team.flow.unknown_outcome",
        "params": {"request_id": request_id},
        "details": details,
        "message": "提交结果暂不可判定（可能已提交）；请使用相同请求编号重试以确认结果。",
        "retryable": True,
    })


def _team_writer_result(envelope: Any, response=None) -> Any:
    """从 mutate 信封取回 writer 原结果（幂等重放同形），保持业务返回兼容。

    非 committed outcome（unknown）显式上抛 :func:`_team_unknown_outcome_http`
    （S2），绝不返回 null。
    P24/S3：传入 FastAPI ``Response`` 时把 P15 信封头（X-Request-Id /
    X-Receipt-Id / X-Idempotent-Replay）透传到真实 HTTP 响应——P17 四操作
    （rater/consensus/freeze/appraisal）的回执头接线义务，仅 committed 才附。
    """
    if not isinstance(envelope, dict) or envelope.get("outcome") != "committed":
        raise _team_unknown_outcome_http(envelope)
    if response is not None:
        headers = envelope.get("headers")
        if isinstance(headers, dict):
            for name, value in headers.items():
                response.headers[name] = str(value)
    result = envelope.get("result")
    if isinstance(result, dict) and "writer" in result:
        return result["writer"]
    return result


def _team_drift_http(task_id: str, exc: Exception) -> HTTPException:
    """S4：模式漂移字面信号 → 结构化可重试 409（对齐 P15 形状）。

    team 判定与写窗之间的竞态（协作库正被重配/属主变更/读失败）会以
    ``ValueError`` 冲出 mutate 边界——零写 fail-closed 但形状裸（500）。
    参照 ``_team_write_blocked_http`` 的载荷模式映射为 ``task_mode_changed``
    （与 P15 预飘移同码）+ 重试提示；幂等 receipt 使重试安全。unknown
    结果不经此路径（S2 单独显式上抛），确定性 typed 错误也不经此路径
    （见 :func:`_team_typed_unavailable_http`）。
    """
    return HTTPException(409, {
        "code": "task_mode_changed",
        "message_key": "team.flow.task_mode_changed",
        "params": {"task_id": task_id},
        "details": f"{type(exc).__name__}: {exc}",
        "message": "任务协作模式已变化，请重试本次操作。",
        "retryable": True,
    })


def _is_team_drift_signal(exc: Exception) -> bool:
    """P15-D1 口径：只有开窗处两条稳定字面信号才算可重试漂移。

    ``team_screening_write.retained_team_write_inputs`` 在 yield 前抛出
    的「不是 team 任务」系 ValueError（writer 从未运行、零业务写）＝
    is_team 判定与开窗之间的任务模式漂移，重试会按当前可信状态重新
    路由；其余 ValueError（键形状/域外键等请求自身错误）同请求重试
    永不成功，不在此列。
    """
    if not isinstance(exc, ValueError):
        return False
    message = str(exc)
    return ("requires a team task" in message
            or "canonical task lookup returned no task_id" in message)


def _team_typed_unavailable_http(exc: Exception) -> HTTPException | None:
    """typed 团队错误 → 结构化响应（P15-D1/P17 同族）。

    包 M（承包 J 复审观察②）：``TeamFlowReceiptUnavailable("not_prepared")``
    是确定性存储未准备错误，旧兜底把它标成 409 ``task_mode_changed`` +
    ``retryable: true``，客户端重试永不成功。这里如实映射：
    - ``TeamFlowReceiptUnavailable`` → 非可重试 409（``error_code``/
      ``message_key`` 同族，``retryable: false``，params 带 reason）。
      与 appraisal 路由族同口径：未准备属于预期前置条件未满足，同请求
      重试永不成功（只有宿主先跑准备生命周期才可能恢复）。
    - ``TeamFlowUnavailableError`` → P15 ``_mutate_team`` 同款 typed 503
      载荷（status/error_code/message_key/params/details/message 取自
      异常；该类语义是「暂时不可读，稍后重试」，与 P15/P17 一致不投
      ``retryable`` 键）。
    返回 None＝非本层可判定的异常，调用方按既有全局处理（绝不伪造 409）。
    """
    from coscreen.team_flow_receipts import TeamFlowReceiptUnavailable
    from custom_backend.team_screening_runtime import TeamFlowUnavailableError

    if isinstance(exc, TeamFlowReceiptUnavailable):
        if getattr(exc, "reason", None) == "connection_contract":
            return None  # 借用合同违约＝编程错误，如实上抛不伪装业务态
        return HTTPException(409, {
            "error_code": "team_flow_receipt_unavailable",
            "message_key": "team.flow.receipt_unavailable",
            "params": {"reason": getattr(exc, "reason", "unreadable")},
            "details": str(exc),
            "message": "团队回执存储未就绪或不可用，重试同一请求不会成功。",
            "retryable": False,
        })
    if isinstance(exc, TeamFlowUnavailableError):
        return HTTPException(getattr(exc, "status", 503), {
            "error_code": getattr(exc, "code", "team.flow.unavailable"),
            "message_key": getattr(exc, "message_key",
                                   "team.flow.unavailable"),
            "params": getattr(exc, "params", {}),
            "details": str(exc),
            "message": str(exc),
        })
    return None


def _prepare_team_coding_storage(path) -> None:
    """Prepare the authorized target before the retained transaction borrows it."""
    from custom_backend.team_screening_runtime import TeamFlowUnavailableError

    try:
        coding_consensus.prepare_coding_consensus_storage(path, existing_only=True)
    except (sqlite3.DatabaseError, OSError) as exc:
        unavailable = TeamFlowUnavailableError(
            "collab_unreadable", detail="Cannot prepare the team's coding storage.")
        raise _team_typed_unavailable_http(unavailable) from exc


def _freeze_item_keys_prewindow(path, consensus_ids) -> tuple[str, ...]:
    """freeze 的纯读预解析（窗口外，只读连接）：consensus ID → 条目键域。

    仅用于把键域交给 P15 ``mutate``（require_team_write 整批检查的请求键）；
    权威解析在写窗内经 :func:`_resolve_freeze_keys_on_collab` 于**同一把
    collab 保留连接**上重做并比对。任何 ID 不存在/表未准备 → 与存储层同文
    拒绝（400，零写入）。
    """
    ids = [int(value) for value in consensus_ids]
    try:
        with closing(coding_consensus._connect_read(path)) as conn:
            if not coding_consensus._table_exists(conn, "coding_consensus_records"):
                raise ValueError("all selected consensus records must exist")
            found = {}
            for artifact_id in ids:  # 常量 SQL 主键点查：全参数绑定，零拼接
                row = conn.execute(
                    "SELECT item_key FROM coding_consensus_records WHERE id=?",
                    (artifact_id,)).fetchone()
                if row is not None:
                    found[artifact_id] = row["item_key"]
    except FileNotFoundError as exc:
        raise ValueError("all selected consensus records must exist") from exc
    if any(artifact_id not in found for artifact_id in ids):
        raise ValueError("all selected consensus records must exist")
    return tuple(dict.fromkeys(found[artifact_id] for artifact_id in ids))


def _resolve_freeze_keys_on_collab(
    collab_conn, operation, consensus_ids, request_keys,
) -> tuple[str, ...]:
    """写窗内权威解析：全部 consensus ID 的真实键域（P11 footprint）。

    在与检查/提交同一把 collab 保留连接上逐 ID 解析并求并集；任一 ID 不能
    确认完整 footprint（缺行/结构未准备/键不合法）→ 整批拒绝（与存储层同
    文 400），零写入——绝不当空集放行，也不逐键放锁。
    """
    from custom_backend.team_write_footprints import mutation_footprint_on

    resolved: list[str] = []
    for artifact_id in (int(value) for value in consensus_ids):
        try:
            footprint = mutation_footprint_on(
                collab_conn, operation=operation, artifact_id=artifact_id,
                request_keys=request_keys)
        except Exception as exc:  # noqa: BLE001 —— 无法解析＝不能安全执行
            raise ValueError(
                "all selected consensus records must exist") from exc
        if not footprint.complete:
            raise ValueError("all selected consensus records must exist")
        resolved.extend(cell.item_key for cell in footprint.cells)
    return tuple(dict.fromkeys(resolved))


def _display_name(username_of: Callable[[int], str] | None, user_id: object) -> str:
    """Account name for display, or the plain ID when no name can be had.

    Coder, reconciler and freezer are stored as account IDs. The name is a
    courtesy for the reader, so an account that no longer exists or an account
    store that cannot be read must never fail the whole answer: the ID is shown
    instead.
    """
    text = str(user_id)
    if username_of is not None and text.isdecimal():
        try:
            name = str(username_of(int(text)) or "").strip()
        except Exception:  # noqa: BLE001 —— a missing name is not a failed read
            name = ""
        if name:
            return name
    return text


def register_coding_consensus_routes(
    app: Any,
    require_user: Callable[..., dict],
    task_or_404: Callable[[str], Any],
    store_path: Callable[[Any], str],
    authorize_task: Callable[[Any, dict, str], bool],
    validate_target: Callable[[Any, str, str], bool],
    bad: Callable[[Any], HTTPException],
    validate_value: Callable[[Any, str, Any], dict | None] | None = None,
    get_field: Callable[[Any, str], dict | None] | None = None,
    trace_context_factory: Callable[..., Any] | None = None,
    username_of: Callable[[int], str] | None = None,
    list_fields: Callable[[Any], list[dict]] | None = None,
    member_store: Callable[[Any, str], str] | None = None,
) -> None:
    """Register routes; `authorize_task` must return True or the request is denied.

    Actions are `coding:submit`, `coding:read_all`, `consensus:write`,
    `consensus:read`, and `consensus:freeze`. `store_path` must return the
    shared task DB selected by the host. `validate_target` checks that the item
    and stable field key belong to the task. Actor IDs always come from `require_user`.
    `username_of` resolves an account ID to the name shown beside its records,
    and `list_fields` returns the task owner's coding field definitions; the
    review and freeze-list reads use them, the write routes do not.
    `member_store` gives the path of one member's own library for the task;
    the coder snapshot read uses it and creates nothing.
    """

    def context(
        task_id: str, user: dict, action: str,
        item_key: str | None = None, field_key: str | None = None,
    ):
        info = task_or_404(task_id)
        if authorize_task(info, user, action) is not True:
            raise HTTPException(403, "Task access denied.")
        if item_key is not None and field_key is not None and validate_target(info, item_key, field_key) is not True:
            raise HTTPException(400, "Coding item or field does not belong to this task.")
        if "user_id" not in user:
            raise HTTPException(401, "Authenticated user ID is missing.")
        return info, store_path(info), user["user_id"]

    def guarded_consensus_write(task_id: str, info, user: dict, action: str, write: Callable[[], Any]):
        """consensus/freeze 写路径的授权复查（U4-P5，对齐 rater 路径 write_guard 模式）。

        撤销端点（roles DELETE）在同一把 ``review_workflow.lock`` 内完成撤销；
        本路径在写前于同一把锁内复查 ``authorize_task``，使“授权读 -> 写入”
        与“撤销”串行化：context() 首次授权读之后被撤销的角色，写入被 403 拒绝。
        存储函数（append_consensus_record/freeze_consensus）自持连接并自行
        BEGIN IMMEDIATE，外层再持独立写事务会与存储写自锁，故按 rater 记录
        路径的同款进程内任务锁 + 锁内复查实现。
        """
        with app.state.review_workflow.lock(info.task_id):
            # R6-C3/#35（复审扫尾）：锁键用规范 task_id——尾点别名路径
            # （'T.'）曾与规范撤销（锁 'T'）分键不互斥，U4-P5 的角色撤销
            # TOCTOU 在别名路径重新打开。
            if authorize_task(info, user, action) is not True:
                raise HTTPException(403, "Task access denied.")
            return write()

    @app.post("/api/tasks/{task_id}/coding/records", status_code=201, dependencies=[Depends(_body_within_limit)])
    def append_rater_record(task_id: str, body: RaterRecordIn,
                          user: dict = Depends(require_user),
                          response: Response = None,
                          x_request_id: str | None = Header(default=None, max_length=128)):
        client_request_id = _client_request_id(x_request_id)
        info, path, actor_id = context(task_id, user, "coding:submit", body.item_key, body.field_key)
        # 2.1.6 P17：team 任务经 P15 mutate 真实 team 门（coder 业务，
        # coding_rater_submit=collab 目标，policy 门与旧 write_guard 同源）。
        runtime = _team_runtime(app)
        if runtime is not None and _is_team_task(runtime, task_id):
            try:
                return _rater_via_team(runtime, task_id, user, info, path,
                                       actor_id, body, response, client_request_id)
            except ValueError as exc:
                raise bad(str(exc)) from exc
        try:
            with app.state.review_workflow.write_guard(task_id, user, "coding", body.item_key,
                                                       body.expected_policy_version, canonical_only=True) as ctx:
                if validate_target(info, body.item_key, body.field_key) is not True:
                    raise HTTPException(400, 'Coding item or field does not belong to this task.')
                field = validate_value(info, body.field_key, body.value) if validate_value else None
                if validate_value and not isinstance(field, dict):
                    raise HTTPException(400, 'Value does not match the canonical coding field.')
                evidence = app.state.review_workflow.evidence_state(ctx, body.item_key)
                if not evidence['evidence_complete']:
                    raise HTTPException(409, {'code': 'coding_evidence_required',
                        'missing_evidence': evidence['missing_evidence'], 'mapping_issues': evidence['mapping_issues'],
                        'workflow_settings': app.state.review_workflow.settings(ctx)})
                return coding_consensus.append_rater_record(
                    path, item_key=body.item_key, field_key=body.field_key, rater_id=actor_id,
                    value=body.value, source={**body.source, "_reviewflow_field": field} if field else body.source,
                    rationale=body.rationale,
                    trace_context=trace_context_factory(info, user) if trace_context_factory else None,
                )
        except ValueError as exc:
            raise bad(str(exc)) from exc

    def _rater_via_team(runtime, task_id: str, user: dict, info, path, actor_id, body,
                        response=None, client_request_id=None):
        """team rater 写：单窗口（member 检查→writer→receipt）+ 保留 collab 连接。"""
        from coscreen.team_flow_types import TeamOperation

        operation = TeamOperation(name="coding_rater_submit", stage="coding",
                                  expected_version=body.expected_policy_version)
        _prepare_team_coding_storage(path)

        def writer(ctx):
            inputs = ctx.write_inputs
            if validate_target(info, body.item_key, body.field_key) is not True:
                raise HTTPException(400, 'Coding item or field does not belong to this task.')
            field = validate_value(info, body.field_key, body.value) if validate_value else None
            if validate_value and not isinstance(field, dict):
                raise HTTPException(400, 'Value does not match the canonical coding field.')
            evidence = runtime.evidence_state(ctx, body.item_key)
            if not evidence['evidence_complete']:
                raise HTTPException(409, {'code': 'coding_evidence_required',
                    'missing_evidence': evidence['missing_evidence'], 'mapping_issues': evidence['mapping_issues'],
                    'workflow_settings': runtime.settings(ctx)})
            trace = trace_context_factory(info, user) if trace_context_factory else None
            if trace is not None:
                from coscreen.research_trace import is_recording

                # The Trace settings endpoint controls the shared owner store. An
                # existing collaboration recorder must also be active for this actor.
                if not (is_recording(inputs.owner_conn, trace, "coding")
                        and is_recording(inputs.collab_conn, trace, "coding")):
                    trace = None
            return coding_consensus.append_rater_record(
                path, item_key=body.item_key, field_key=body.field_key, rater_id=actor_id,
                value=body.value, source={**body.source, "_reviewflow_field": field} if field else body.source,
                rationale=body.rationale,
                trace_context=trace,
                conn=inputs.collab_conn)  # 与检查/提交目标同一保留连接，不重连

        try:
            envelope = runtime.mutate(
                task_id, user, operation=operation, item_keys=(body.item_key,),
                request_id=_request_id(client_request_id, "rater"),
                request_sha256=_team_request_sha256(
                    {"item_key": body.item_key, "field_key": body.field_key,
                     "value": body.value, "source": body.source,
                     "rationale": body.rationale,
                     "expected_policy_version": body.expected_policy_version}),
                writer=writer)
        except HTTPException:
            raise  # P12/P15 结构化拒绝原样透传
        except ValueError as exc:
            # P15-D1 收窄（包 M）：只有开窗处两条漂移字面信号映射 409；
            # 其余 ValueError 是请求自身确定性错误，由路由层映射 400
            # （同请求重试永不成功，绝不标可重试 409 诱使徒劳重试）。
            if _is_team_drift_signal(exc):
                raise _team_drift_http(task_id, exc) from exc
            raise
        except Exception as exc:  # noqa: BLE001 —— typed 确定性 503；其余不兜底
            mapped = _team_typed_unavailable_http(exc)
            if mapped is None:
                raise
            raise mapped from exc
        return _team_writer_result(envelope, response)

    @app.get("/api/tasks/{task_id}/coding/records")
    def list_rater_records(
        task_id: str, item_key: str, field_key: str, rater_id: str | None = None,
        user: dict = Depends(require_user),
    ):
        info, path, _ = context(task_id, user, "coding:read_all", item_key, field_key)
        try:
            return {"records": coding_consensus.list_rater_records(
                path, item_key=item_key, field_key=field_key, rater_id=rater_id
            )}
        except ValueError as exc:
            raise bad(str(exc)) from exc

    # ------------------------------------------------------------------
    # Review console: fetch every coder's current values (one click).
    # Selection, ID translation and window batching live in
    # coscreen.coding_review_snapshot; this section only wires them into
    # the team write windows and answers the page.
    # ------------------------------------------------------------------
    from coscreen.coding_review_snapshot import ReviewSnapshotIn
    # The route below annotates its body with the model imported above.
    # Annotations are strings here, and the request parser resolves them
    # against module globals only — never against this function's locals —
    # so the name is published into module globals before the registration.
    globals()["ReviewSnapshotIn"] = ReviewSnapshotIn

    #: 回话里两句专用拒绝的中文句（词典按这一句登记）。
    REVIEW_TEAM_ONLY_MESSAGE = "编码核对只在团队任务里提供。"
    REVIEW_NO_CODERS_MESSAGE = "团队里还没有编码员，没有可以取的编码。"

    def _review_team_only_http() -> HTTPException:
        """Coding review needs a team task; a personal task is refused dry."""
        return HTTPException(400, {
            "error_code": "coding_review_team_only",
            "message_key": "coding.review_team_only",
            "params": {},
            "details": "Coding review is only available in team tasks.",
            "message": REVIEW_TEAM_ONLY_MESSAGE,
        })

    def _review_no_coders_http() -> HTTPException:
        """No fetchable coder in the team: nothing to copy, refuse dry."""
        return HTTPException(400, {
            "error_code": "coding_review_no_coders",
            "message_key": "coding.review_no_coders",
            "params": {},
            "details": "The team has no coders yet, so there are no coding values to fetch.",
            "message": REVIEW_NO_CODERS_MESSAGE,
        })

    @app.post("/api/tasks/{task_id}/coding/review/snapshot",
              dependencies=[Depends(_body_within_limit)])
    def review_snapshot(task_id: str, body: ReviewSnapshotIn,
                        user: dict = Depends(require_user),
                        response: Response = None,
                        x_request_id: str | None = Header(default=None, max_length=128)):
        """Copy each coder's currently saved values into the consensus store.

        Pick the participants whose effective role is coder, read each
        one's own library, and append every filled cell as that coder's
        latest revision in the shared store. Unchanged cells are never
        written again; cells the coder later cleared are only reported.
        Items go into team write windows of at most 100 in queue order; a
        refused window writes nothing of its own, earlier windows stay,
        and refusals after the first window carry the fetch progress.
        Records carry the owner library's numeric field IDs: the mapping
        speaks stable IDs, so it is translated before planning.
        """
        import time

        from coscreen import task_collaboration
        from coscreen.coding_review_snapshot import (
            plan_snapshot, select_coder_ids, split_windows)

        started = time.perf_counter()
        client_request_id = _client_request_id(x_request_id)
        info, path, actor_id = context(task_id, user, "consensus:write")
        runtime = _team_runtime(app)
        if runtime is None or not _is_team_task(runtime, task_id):
            raise _review_team_only_http()

        coders, member_skips = select_coder_ids(
            task_collaboration.list_participant_ids(
                path, actor_user_id=actor_id, task_id=task_id),
            task_collaboration.resolve_business_role, store=path, task_id=task_id)
        if not coders:
            raise _review_no_coders_http()

        if body.item_keys is not None:
            keys = list(dict.fromkeys(body.item_keys))
            if any(not key for key in keys):
                raise HTTPException(400, "item_keys entries must be non-empty strings.")
        else:
            # The same queue source as the worklist; a rejection is passed
            # through unchanged.
            queue = runtime.queue(task_id, user, "coding")
            keys = [str(row["zotero_key"]) for row in queue["queue"]]
        if not keys:
            # An empty coding queue: nothing is fetched, no write window at all.
            return {
                "coders": [{"rater_id": rater_id,
                            "name": _display_name(username_of, rater_id)}
                           for rater_id in coders],
                "updated": 0, "unchanged": 0, "skipped": [],
                "skipped_members": member_skips, "cleared": [],
                "took_ms": int((time.perf_counter() - started) * 1000),
            }

        # Where each member's own library lives. Paths are only computed,
        # never created: a member who never opened the task has no file.
        owner = task_collaboration.get_owner(path, task_id=task_id)
        owner_username = str(owner.get("owner_username") or "") if owner else ""
        owner_store = (member_store(info, owner_username)
                       if owner_username and member_store else None)
        coder_stores: dict[str, str | None] = {}
        for rater_id in coders:
            username = None
            if username_of is not None:
                try:
                    username = username_of(int(rater_id))
                except Exception:  # noqa: BLE001 — a missing name is not a failed fetch
                    username = None
            coder_stores[rater_id] = (
                member_store(info, str(username))
                if username and member_store else None)

        planned = plan_snapshot(
            item_keys=keys, coder_ids=coders, coder_stores=coder_stores,
            owner_store=owner_store,
            owner_fields=list_fields(info) if list_fields else [],
            consensus_store=path)
        rows = planned["rows"]
        total_items = len(keys)
        done_items = 0
        updated = 0
        unchanged = 0
        windows: list[tuple[list[str], list[dict]]] = []
        for batch in split_windows(keys):
            batch_set = set(batch)
            batch_rows = [row for row in rows if row["item_key"] in batch_set]
            if batch_rows:
                windows.append((batch, batch_rows))
        if not windows:
            return {
                "coders": [{"rater_id": rater_id,
                            "name": _display_name(username_of, rater_id)}
                           for rater_id in planned["coders"]],
                "updated": 0, "unchanged": 0, "skipped": planned["skipped"],
                "skipped_members": member_skips + planned["skipped_members"],
                "cleared": planned["cleared"],
                "took_ms": int((time.perf_counter() - started) * 1000),
            }

        from coscreen.team_flow_types import TeamOperation

        operation = TeamOperation(name="coding_rater_snapshot", stage="coding")
        _prepare_team_coding_storage(path)

        def refuse(exc: HTTPException, index: int) -> HTTPException:
            """The first window refuses unchanged; later ones add progress."""
            if index == 0:
                return exc
            detail = exc.detail
            progress = {"snapshot_done_items": done_items,
                        "snapshot_remaining_items": total_items - done_items}
            if isinstance(detail, dict):
                detail = {**detail, **progress}
            else:
                detail = {"message": str(detail), **progress}
            return HTTPException(exc.status_code, detail)

        for index, (batch, batch_rows) in enumerate(windows):
            # The page's request number marks the first window so a retry
            # lands on its receipt; later windows are their own requests.
            window_id = (_request_id(client_request_id, "snapshot") if index == 0
                         else _team_request_id("snapshot"))

            def writer(ctx, batch_rows=batch_rows):
                conn = ctx.write_inputs.collab_conn
                highest = int(conn.execute(
                    "SELECT COALESCE(MAX(id), 0) FROM coding_rater_records"
                ).fetchone()[0])
                fresh = 0
                for row in batch_rows:
                    record = coding_consensus.append_rater_record(
                        path, item_key=row["item_key"], field_key=row["field_key"],
                        rater_id=row["rater_id"], value=row["value"],
                        source=row["source"], rationale=row["rationale"],
                        conn=conn)
                    if int(record["id"]) > highest:
                        fresh += 1
                return {"updated": fresh, "unchanged": len(batch_rows) - fresh}

            try:
                envelope = runtime.mutate(
                    task_id, user, operation=operation, item_keys=tuple(batch),
                    request_id=window_id,
                    request_sha256=_team_request_sha256({"item_keys": batch}),
                    writer=writer)
                counts = _team_writer_result(envelope, response)
            except HTTPException as exc:
                raise refuse(exc, index) from exc
            except ValueError as exc:
                # Only the two window-drift literals are a retryable mode
                # change (409); any other ValueError is a deterministic
                # refusal (400). Both keep earlier windows' progress.
                if _is_team_drift_signal(exc):
                    raise refuse(_team_drift_http(task_id, exc), index) from exc
                raise refuse(bad(str(exc)), index) from exc
            except Exception as exc:  # noqa: BLE001 — typed deterministic unavailability
                mapped = _team_typed_unavailable_http(exc)
                if mapped is None:
                    raise
                raise refuse(mapped, index) from exc
            updated += int(counts["updated"])
            unchanged += int(counts["unchanged"])
            done_items += len(batch)

        return {
            "coders": [{"rater_id": rater_id,
                        "name": _display_name(username_of, rater_id)}
                       for rater_id in planned["coders"]],
            "updated": updated,
            "unchanged": unchanged,
            "skipped": planned["skipped"],
            "skipped_members": member_skips + planned["skipped_members"],
            "cleared": planned["cleared"],
            "took_ms": int((time.perf_counter() - started) * 1000),
        }

    @app.post("/api/tasks/{task_id}/coding/agreement", dependencies=[Depends(_body_within_limit)])
    def agreement(task_id: str, body: AgreementIn, user: dict = Depends(require_user)):
        info, path, _ = context(task_id, user, "coding:read_all")
        field = get_field(info, body.field_key) if get_field else None
        if field is None:
            raise HTTPException(400, "Coding field does not belong to this task.")
        field_type = ("multiselect" if field["multi_select"] else "categorical") \
            if field["dtype"] == "choice" else field["dtype"]
        try:
            records = coding_consensus.latest_rater_records_for_field(
                path, field_key=body.field_key, rater_ids=body.rater_ids)
            if any(record["source"].get("_reviewflow_field") != field for record in records):
                raise HTTPException(409, {"error_code": "coding_field_revision_mismatch",
                                          "message_key": "coding.field_revision_mismatch", "params": {},
                                          "details": "Coding field changed; select revisions under one field definition.",
                                          "message": "Coding field changed; select revisions under one field definition."})
            result = summarize_agreement(
                records, body.rater_ids, field_type,
                absolute_tolerance=body.absolute_tolerance,
            )
            return {"field": field, **result}
        except ValueError as exc:
            raise bad(str(exc)) from exc

    @app.get("/api/tasks/{task_id}/coding/review/agreement")
    def review_agreement(task_id: str, user: dict = Depends(require_user)):
        """Agreement for every coder pair on every owner field, in one read.

        Same read permissions as the shared worklist: both ``coding:read_all``
        and ``consensus:read`` must pass. The computation lives in
        ``coscreen.coding_review_agreement``; the single-pair write route above
        keeps its behaviour untouched.
        """
        from coscreen.coding_review_agreement import build_pairs

        info, path, _ = context(task_id, user, "coding:read_all")
        if authorize_task(info, user, "consensus:read") is not True:
            raise HTTPException(403, "Task access denied.")
        fields = list_fields(info) if list_fields else []
        try:
            return {"pairs": build_pairs(path, fields)}
        except ValueError as exc:
            raise bad(str(exc)) from exc

    @app.post("/api/tasks/{task_id}/coding/consensus", status_code=201, dependencies=[Depends(_body_within_limit)])
    def append_consensus(task_id: str, body: ConsensusRecordIn,
                      user: dict = Depends(require_user),
                      response: Response = None,
                      x_request_id: str | None = Header(default=None, max_length=128)):
        client_request_id = _client_request_id(x_request_id)
        info, path, actor_id = context(task_id, user, "consensus:write", body.item_key, body.field_key)
        field = validate_value(info, body.field_key, body.value) if validate_value else None
        if validate_value and not isinstance(field, dict):
            raise HTTPException(400, "Value does not match the canonical coding field.")
        # 2.1.6 P17：team 任务经 P15 mutate 真实 team 门（reconciler 业务，
        # coding_consensus_append=collab 目标；仍按原 consensus:write action
        # 权限，不擅加个人写 policy——C08 addendum）。
        runtime = _team_runtime(app)
        if runtime is not None and _is_team_task(runtime, task_id):
            from coscreen.team_flow_types import TeamOperation

            operation = TeamOperation(name="coding_consensus_append",
                                      stage="coding")
            _prepare_team_coding_storage(path)

            def writer(ctx):
                inputs = ctx.write_inputs
                return coding_consensus.append_consensus_record(
                    path, item_key=body.item_key, field_key=body.field_key,
                    reconciler_id=actor_id, value=body.value,
                    source={**body.source, "_reviewflow_field": field} if field else body.source,
                    rationale=body.rationale, rater_record_ids=body.rater_record_ids,
                    conn=inputs.collab_conn,  # 与检查/提交目标同一保留连接
                )

            try:
                envelope = runtime.mutate(
                    task_id, user, operation=operation, item_keys=(body.item_key,),
                    request_id=_request_id(client_request_id, "consensus"),
                    request_sha256=_team_request_sha256(
                        {"item_key": body.item_key, "field_key": body.field_key,
                         "value": body.value, "source": body.source,
                         "rationale": body.rationale,
                         "rater_record_ids": list(body.rater_record_ids)}),
                    writer=writer)
                return _team_writer_result(envelope, response)
            except HTTPException:
                raise  # P12/P15/S2 结构化拒绝原样透传
            except ValueError as exc:
                # P15-D1 收窄（包 M）：漂移字面信号 → 409 可重试；
                # writer/存储业务拒绝保持 400（同请求重试永不成功）。
                # 来源过期例外：编码员的新版本让已决定的格子作废，
                # 属状态冲突而非请求写错，映射 409 专用码（零写入）。
                if _is_team_drift_signal(exc):
                    raise _team_drift_http(task_id, exc) from exc
                if str(exc) == CONSENSUS_INPUTS_STALE_SIGNAL:
                    raise _stale_inputs_http(body.item_key, body.field_key) from exc
                raise bad(str(exc)) from exc
            except Exception as exc:  # noqa: BLE001 —— typed 确定性 503；其余不兜底
                mapped = _team_typed_unavailable_http(exc)
                if mapped is None:
                    raise
                raise mapped from exc
        try:
            # U4-P5：写前在任务锁内复查授权，撤销后落地被拒。
            return guarded_consensus_write(
                task_id, info, user, "consensus:write",
                lambda: coding_consensus.append_consensus_record(
                    path, item_key=body.item_key, field_key=body.field_key,
                    reconciler_id=actor_id, value=body.value,
                    source={**body.source, "_reviewflow_field": field} if field else body.source,
                    rationale=body.rationale, rater_record_ids=body.rater_record_ids,
                ))
        except ValueError as exc:
            if str(exc) == CONSENSUS_INPUTS_STALE_SIGNAL:
                raise _stale_inputs_http(body.item_key, body.field_key) from exc
            raise bad(str(exc)) from exc

    # 批量写核对结果（一键采纳）：请求体模型与回话句子在自己的小模块里。
    # 本文件注解按 PEP 563 存成字符串，FastAPI 解析时只看本模块的全局
    # 命名空间；上面的 import 只绑了局部名，对解析不可见，须发布进 globals()，
    # 否则 body 会被当成必需的 query 参数（批量接口一律 422）。
    from coscreen import coding_review_batch
    globals()["coding_review_batch"] = coding_review_batch

    @app.post("/api/tasks/{task_id}/coding/consensus/batch", status_code=201,
              dependencies=[Depends(_body_within_limit)])
    def append_consensus_batch(task_id: str, body: coding_review_batch.BatchConsensusIn,
                              user: dict = Depends(require_user),
                              response: Response = None,
                              x_request_id: str | None = Header(default=None, max_length=128)):
        """Record review results for many cells in one all-or-nothing batch.

        Same permission and team gate as the single-cell save. Cells are
        checked one by one before the write window opens, so a malformed
        batch is refused with the failing cell and nothing is written;
        inside the window any storage refusal rolls the whole batch back.
        """
        from coscreen.team_flow_types import TeamOperation

        client_request_id = _client_request_id(x_request_id)
        info, path, actor_id = context(task_id, user, "consensus:write")
        runtime = _team_runtime(app)
        if runtime is None or not _is_team_task(runtime, task_id):
            raise coding_review_batch.team_only_http(task_id)
        # 开窗前逐格检查：查到第一格不对就回，回话带上那一格，共享库零写入。
        rationales: list[str] = []
        fields: list[dict | None] = []
        seen: set[tuple[str, str]] = set()
        for index, cell in enumerate(body.cells):
            payload = coding_review_batch.cell_payload(index, cell)
            if (cell.item_key, cell.field_key) in seen:
                raise HTTPException(400, {"error": coding_review_batch.DUPLICATE_CELL_MESSAGE,
                                          "cell": payload})
            seen.add((cell.item_key, cell.field_key))
            if validate_target(info, cell.item_key, cell.field_key) is not True:
                raise HTTPException(400, {"error": coding_review_batch.TARGET_MESSAGE,
                                          "cell": payload})
            field = validate_value(info, cell.field_key, cell.value) if validate_value else None
            if validate_value and not isinstance(field, dict):
                raise HTTPException(400, {"error": coding_review_batch.VALUE_MESSAGE,
                                          "cell": payload})
            rationale = coding_review_batch.cell_rationale(cell, body.reason)
            if not rationale.strip():
                raise HTTPException(400, {"error": coding_review_batch.RATIONALE_MESSAGE,
                                          "cell": payload})
            rationales.append(rationale)
            fields.append(field)
        operation = TeamOperation(name="coding_consensus_append",
                                  stage="coding")
        _prepare_team_coding_storage(path)
        current = {"index": 0}

        def writer(ctx):
            inputs = ctx.write_inputs
            written = []
            # 请求顺序逐格写；任何一格被拒，异常冲出写窗口整批回滚。
            for index, cell in enumerate(body.cells):
                current["index"] = index
                written.append(coding_consensus.append_consensus_record(
                    path, item_key=cell.item_key, field_key=cell.field_key,
                    reconciler_id=actor_id, value=cell.value,
                    source={**cell.source, "_reviewflow_field": fields[index]} if fields[index] else cell.source,
                    rationale=rationales[index], rater_record_ids=cell.rater_record_ids,
                    conn=inputs.collab_conn,  # 与检查/提交目标同一保留连接
                ))
            # 写窗口要求回 Mapping；回执按原结果重放。
            return {"cells": written}

        try:
            envelope = runtime.mutate(
                task_id, user, operation=operation,
                item_keys=tuple(dict.fromkeys(cell.item_key for cell in body.cells)),
                request_id=_request_id(client_request_id, "consensus-batch"),
                request_sha256=_team_request_sha256(
                    coding_review_batch.batch_receipt_payload(body)),
                writer=writer)
        except HTTPException:
            raise  # P12/P15/S2 结构化拒绝原样透传
        except ValueError as exc:
            # 与单格写核对结果同口径：漂移字面信号 → 409 可重试；引用过期
            # → 409 专用码并带上出错的那一格（整批已回滚，零写入）；其余
            # ValueError 是存储层对某一格的拒绝 → 400 带那一格。
            if _is_team_drift_signal(exc):
                raise _team_drift_http(task_id, exc) from exc
            failed = body.cells[current["index"]]
            payload = coding_review_batch.cell_payload(current["index"], failed)
            if str(exc) == CONSENSUS_INPUTS_STALE_SIGNAL:
                stale = _stale_inputs_http(failed.item_key, failed.field_key)
                raise HTTPException(409, {**stale.detail, "cell": payload}) from exc
            raise HTTPException(400, {"error": str(exc), "cell": payload}) from exc
        except Exception as exc:  # noqa: BLE001 —— typed 确定性 503；其余不兜底
            mapped = _team_typed_unavailable_http(exc)
            if mapped is None:
                raise
            raise mapped from exc
        writer_result = _team_writer_result(envelope, response)
        records = writer_result.get("cells", []) if isinstance(writer_result, dict) else []
        return {
            "written": len(records),
            "cells": [{"item_key": record["item_key"], "field_key": record["field_key"],
                       "consensus_id": record["id"]} for record in records],
        }

    @app.get("/api/tasks/{task_id}/coding/consensus")
    def list_consensus(task_id: str, item_key: str, field_key: str, user: dict = Depends(require_user)):
        info, path, _ = context(task_id, user, "consensus:read", item_key, field_key)
        try:
            return {"records": coding_consensus.list_consensus_records(
                path, item_key=item_key, field_key=field_key
            )}
        except ValueError as exc:
            raise bad(str(exc)) from exc

    @app.post("/api/tasks/{task_id}/coding/freezes", status_code=201, dependencies=[Depends(_body_within_limit)])
    def freeze(task_id: str, body: FreezeIn,
              user: dict = Depends(require_user),
              response: Response = None,
              x_request_id: str | None = Header(default=None, max_length=128)):
        client_request_id = _client_request_id(x_request_id)
        info, path, actor_id = context(task_id, user, "consensus:freeze")
        # 2.1.6 P17：team 任务经 P15 mutate 真实 team 门（reconciler 业务，
        # coding_consensus_freeze=collab 目标）。freeze 的全部 consensus ID
        # 先在只读连接预解析出真实键域交给整批检查；写窗内在同一把 collab
        # 保留连接上权威重解析并比对——**整批通过才写**，单窗口整批提交，
        # 绝不逐键开短窗放锁再写（P17 需求 2）。
        runtime = _team_runtime(app)
        if runtime is not None and _is_team_task(runtime, task_id):
            from coscreen.team_flow_types import TeamOperation

            operation = TeamOperation(name="coding_consensus_freeze",
                                      stage="coding")

            def writer(ctx):
                inputs = ctx.write_inputs
                resolved = _resolve_freeze_keys_on_collab(
                    inputs.collab_conn, operation, body.consensus_ids, keys)
                if resolved != keys:
                    # 预解析与写窗内权威解析漂移：fail-closed，整批拒绝重试。
                    raise HTTPException(409, {
                        "code": "coding_freeze_key_drift",
                        "message_key": "coding.freeze_key_drift",
                        "params": {"request_keys": list(keys),
                                   "resolved_keys": list(resolved)},
                        "details": "Consensus key domain changed; retry the freeze.",
                        "message": "Consensus key domain changed; retry the freeze."})
                return coding_consensus.freeze_consensus(
                    path, name=body.name, frozen_by=actor_id,
                    consensus_ids=body.consensus_ids,
                    conn=inputs.collab_conn,  # 与检查/提交目标同一保留连接
                )

            try:
                keys = _freeze_item_keys_prewindow(path, body.consensus_ids)
                envelope = runtime.mutate(
                    task_id, user, operation=operation, item_keys=keys,
                    request_id=_request_id(client_request_id, "freeze"),
                    request_sha256=_team_request_sha256(
                        {"name": body.name,
                         "consensus_ids": list(body.consensus_ids)}),
                    writer=writer)
                return _team_writer_result(envelope, response)
            except HTTPException:
                raise  # P12/P15/S2 结构化拒绝原样透传
            except ValueError as exc:
                # P15-D1 收窄（包 M）：漂移字面信号 → 409 可重试；
                # ID 不可解析等业务拒绝保持 400（同请求重试永不成功）。
                if _is_team_drift_signal(exc):
                    raise _team_drift_http(task_id, exc) from exc
                raise bad(str(exc)) from exc
            except Exception as exc:  # noqa: BLE001 —— typed 确定性 503；其余不兜底
                mapped = _team_typed_unavailable_http(exc)
                if mapped is None:
                    raise
                raise mapped from exc
        try:
            # U4-P5：写前在任务锁内复查授权，撤销后冻结被拒。
            return guarded_consensus_write(
                task_id, info, user, "consensus:freeze",
                lambda: coding_consensus.freeze_consensus(
                    path, name=body.name, frozen_by=actor_id, consensus_ids=body.consensus_ids
                ))
        except ValueError as exc:
            raise bad(str(exc)) from exc

    @app.get("/api/tasks/{task_id}/coding/freezes")
    def list_freezes(task_id: str, name: str | None = None,
                     offset: int = Query(default=0, ge=0),
                     limit: int = Query(default=50, ge=1, le=100),
                     user: dict = Depends(require_user)):
        # 列表一次取一页；每行的三个摘要数由分页读模块只解析这一页的快照得出。
        from coscreen import coding_freeze_summary

        info, path, _ = context(task_id, user, "consensus:read")
        try:
            page = coding_freeze_summary.list_freeze_summaries(
                path, name=name, offset=offset, limit=limit)
        except ValueError as exc:
            raise bad(str(exc)) from exc
        freezes = []
        for row in page["freezes"]:
            row["frozen_by_display"] = _display_name(username_of, row["frozen_by"])
            freezes.append(row)
        return {"freezes": freezes, "total": page["total"]}

    # 必须登记在单版详情之前，否则路径里的 compare 会被当成版本编号吞掉。
    @app.get("/api/tasks/{task_id}/coding/freezes/compare")
    def compare_freezes(task_id: str, base: int, head: int, user: dict = Depends(require_user)):
        info, path, _ = context(task_id, user, "consensus:read")
        from coscreen import coding_freeze_compare

        try:
            base_record = coding_consensus.get_freeze(path, base)
            head_record = coding_consensus.get_freeze(path, head)
        except ValueError as exc:
            raise bad(str(exc)) from exc
        if base_record is None or head_record is None:
            raise HTTPException(404, "Coding freeze not found.")
        payload = coding_freeze_compare.compare_freeze_snapshots(base_record, head_record)
        for side in (payload["base"], payload["head"]):
            side["frozen_by_display"] = _display_name(username_of, side["frozen_by"])
        return payload

    @app.get("/api/tasks/{task_id}/coding/freezes/{freeze_id}")
    def get_freeze(task_id: str, freeze_id: int, user: dict = Depends(require_user)):
        info, path, _ = context(task_id, user, "consensus:read")
        try:
            freeze_record = coding_consensus.get_freeze(path, freeze_id)
        except ValueError as exc:
            raise bad(str(exc)) from exc
        if freeze_record is None:
            raise HTTPException(404, "Coding freeze not found.")
        return freeze_record

    # ---------------------------------------------------------------------------
    # 编码核对台的三个只读接口（读和算的逻辑在 coscreen.coding_review_cells）
    # ---------------------------------------------------------------------------
    from coscreen import coding_review_cells

    def _review_read_context(task_id: str, user: dict):
        """Shared gate of the review-console reads: both read actions or 403."""
        info, path, _ = context(task_id, user, "coding:read_all")
        if authorize_task(info, user, "consensus:read") is not True:
            raise HTTPException(403, "Task access denied.")
        return info, path

    @app.get("/api/tasks/{task_id}/coding/review/access")
    def coding_review_access(task_id: str, user: dict = Depends(require_user)):
        """Entry verdict for the review console, judged fresh on every call."""
        from coscreen import task_collaboration as collaboration

        info = task_or_404(task_id)
        actions = ("coding:read_all", "consensus:read", "coding:submit",
                   "consensus:write", "consensus:freeze")
        allowed = {action: authorize_task(info, user, action) is True
                   for action in actions}
        if not any(allowed.values()):
            raise HTTPException(403, "Task access denied.")
        if "user_id" not in user:
            raise HTTPException(401, "Authenticated user ID is missing.")
        path = store_path(info)
        team = _is_team_task(_team_runtime(app), task_id)
        resolution = collaboration.resolve_business_role(
            path, user_id=user["user_id"], task_id=info.task_id)
        if team:
            try:
                can_reference = collaboration.authorize_team_action(
                    path, user["user_id"], "consensus:read",
                    task_id=info.task_id) is True
            except collaboration.TeamRoleGateError:
                can_reference = False
            role = resolution.get("role")
        else:
            can_reference = allowed["consensus:read"]
            role = None
        return {
            "team": team,
            "can_open": allowed["coding:read_all"] and allowed["consensus:read"],
            "can_write": allowed["consensus:write"],
            "can_freeze": allowed["consensus:freeze"],
            "can_reference_in_analysis": can_reference,
            "is_owner": resolution.get("is_owner") is True,
            "role": role,
        }

    @app.get("/api/tasks/{task_id}/coding/review/cells")
    def coding_review_cells_page(
        task_id: str,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
        status: Literal[
            "revision_mismatch", "disagreement", "stale",
            "pending_review", "not_started", "consensus"] | None = None,
        source_id: str | None = None,
        q: str | None = None,
        user: dict = Depends(require_user),
    ):
        """One page of the per-item cell table for the review console.

        ``q``（可省略）按题名包含过滤：去掉首尾空白后非空才生效，不分大小写、
        题名为空的文献不算命中；过滤顺序是先状态和来源、再题名、最后分页，
        ``total`` 是搜到的篇数。不带或空白时和从前完全一样。
        """
        info, path = _review_read_context(task_id, user)
        definitions = coding_review_cells.field_definitions(list_fields(info))
        runtime = _team_runtime(app)
        queue = runtime.queue(task_id, user, "coding", source_id=source_id)
        table = coding_review_cells.read_cell_table(path)
        items = coding_review_cells.build_items(
            queue["queue"], definitions, table,
            lambda actor_id: _display_name(username_of, actor_id))
        matching = [item for item in items
                    if status is None or item["status"] == status]
        needle = (q or "").strip()
        if needle:
            lowered = needle.lower()
            matching = [item for item in matching
                        if item.get("title") and lowered in item["title"].lower()]
        total = len(items) if (status is None and not needle) else len(matching)
        return {"coders": [{"rater_id": coder, "name": _display_name(username_of, coder)}
                           for coder in table["coders"]],
                "total": total, "offset": offset, "limit": limit,
                "paused": queue["paused"], "policy_version": queue["policy_version"],
                "items": matching[offset:offset + limit]}

    @app.get("/api/tasks/{task_id}/coding/review/keys")
    def coding_review_keys(task_id: str, user: dict = Depends(require_user)):
        """The whole coding queue as bare item keys and titles.

        Same queue source as the snapshot's whole-queue branch
        (``runtime.queue(task_id, user, "coding")``); no cell table is read.
        """
        info, path = _review_read_context(task_id, user)
        runtime = _team_runtime(app)
        queue = runtime.queue(task_id, user, "coding")
        return {"items": [{"item_key": str(row["zotero_key"]),
                           "title": row.get("title") or ""}
                          for row in queue["queue"]]}

    @app.get("/api/tasks/{task_id}/coding/review/latest-consensus")
    def coding_review_latest_consensus(task_id: str, user: dict = Depends(require_user)):
        """Latest consensus id per cell, for the freeze dialog's count."""
        info, path = _review_read_context(task_id, user)
        runtime = _team_runtime(app)
        queue = runtime.queue(task_id, user, "coding", source_id=None)
        table = coding_review_cells.read_cell_table(path)
        cells = coding_review_cells.latest_consensus_cells(
            queue["queue"],
            coding_review_cells.field_definitions(list_fields(info)),
            table)
        return {"total_cells": len(cells), "cells": cells}
