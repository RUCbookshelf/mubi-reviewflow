"""逐条盲裁决会话 HTTP 契约（2.1.5 B1）。

端点（全部服务器模式；桌面模式 404）：

- ``GET  /api/tasks/{task_id}/screening-arbitrations/session?stage=``
  打开/恢复会话并返回逐篇队列 + 汇总（先判后示：队列不含任何筛选员姓名
  或其单篇决定）；
- ``POST /api/tasks/{task_id}/screening-arbitrations/session/item``
  裁决单条（r18 两道闸：include/exclude 二选一、exclude 必须附理由），
  返回整份会话和该条的 reveal（各筛选员原决定 + 理由；开关 ``ARTICLE_TAGS``
  开着时每位筛选员再带上他自己打的标签，只在已裁决的条目上）；请求体带
  ``item_only: true`` 时只回这一条更新后的样子、reveal 和汇总；
- ``GET  /api/tasks/{task_id}/screening-arbitrations/session/reveal?stage=&zotero_key=``
  读取已裁决条目的 reveal；未裁决返回结构化 409；
- ``POST /api/tasks/{task_id}/screening-arbitrations/session/finish``
  全部冲突裁决后落 append-only 仲裁记录；未完成返回结构化 409。

守卫复用（不重写）：权限/legacy 409 用 ``_arbitration_store``，双盲 409 用
``_arbitration_double_blind_guard``，成员库锁忙 503 用
``SCREENER_LIBRARY_UNAVAILABLE_MESSAGE``——与 r12/r14 既有
``/screening-arbitrations/server-merge`` 完全同一函数。CSV 上传仲裁与桌面
模式维持现有表格流程不动（本模块只服务服务器模式的逐篇会话）。

路由顺序：main.py 的 ``GET /screening-arbitrations/{record_id}`` 通配路由
注册早于本模块；``/session`` 是单段路径会被它吞成 422。注册末尾把本模块
的路由提升到该通配路由之前（只在 ``app.router.routes`` 内移动，不改任何
既有路由），否则 ``GET .../session`` 永远到不了这里。
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any, Literal, Mapping

from fastapi import Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from coscreen import arbitration_session as session_mod
from coscreen import runtime_switches
from coscreen import tasks as tasks_mod
from coscreen.screening_arbitration import (
    ArbitrationDecisionRejected,
    IdenticalDecisionPackages,
    ScreenerLibraryUnavailableError,
    decision_arbitration_rows,
)
from custom_backend import task_writes
from custom_backend.article_tags_api import read_marks_of_screener
from custom_backend.team_source_lifecycle import (
    DEFAULT_SETTLED_RULE,
    settled_rule_of,
    with_void_evidence,
    write_settling_record,
)

logger = logging.getLogger(__name__)

_SESSION_PATH = "/api/tasks/{task_id}/screening-arbitrations/session"
_RECORD_ROUTE_PATH = "/api/tasks/{task_id}/screening-arbitrations/{record_id}"


class SessionDecideIn(BaseModel):
    """单条裁决请求体。

    ``decision`` 故意不加 pattern/min_length：r18 的两道闸必须对
    空值/maybe/任意值给出稳定 400（``arbitration_decision_invalid``），
    而不是 FastAPI 的 422（与 CSV / server-save 的拒绝形状同口径）。
    """

    stage: Literal["stage1", "stage2"]
    zotero_key: str = Field(min_length=1, max_length=300)
    decision: str | None = Field(default="")
    reason: str | None = Field(default=None, max_length=100_000)
    #: 页面明说「只回这一条」时不带队列。老页面不带这个字段，照旧拿到整份会话。
    item_only: bool = False


class SessionStageIn(BaseModel):
    stage: Literal["stage1", "stage2"]


def _hoist_session_routes(app) -> None:
    """把本模块路由移到 ``/screening-arbitrations/{record_id}`` 之前。

    Starlette 按注册顺序取首个匹配；``{record_id}`` 的路径正则接受任意
    单段文本，晚注册的 ``/session`` 会被它抢走（422 int 解析失败）。
    这里只做顺序调整：既有路由对象、路径、处理函数一律不改。
    """
    routes = app.router.routes
    ours = [route for route in routes
            if getattr(route, "path", "").startswith(_SESSION_PATH)]
    if not ours:
        return
    wildcard = next((index for index, route in enumerate(routes)
                     if getattr(route, "path", "") == _RECORD_ROUTE_PATH), None)
    if wildcard is None:
        return
    if min(routes.index(route) for route in ours) < wildcard:
        return  # 已经在本模块自定义顺序里（或重复调用），无需再动。
    for route in ours:
        routes.remove(route)
    wildcard = next(index for index, route in enumerate(routes)
                    if getattr(route, "path", "") == _RECORD_ROUTE_PATH)
    routes[wildcard:wildcard] = ours


def register_arbitration_session_routes(
    app,
    require_user,
    task_lookup,
    arbitration_store,
    double_blind_guard,
    owner_db_for,
    server_mode,
    bad,
    unavailable_message,
) -> None:
    """注册逐条盲裁决会话端点（权限/双盲/503 全部复用既有守卫）。"""

    def _context(task_id: str, user: dict):
        if not server_mode():
            raise bad("团队协作仅在服务器模式下开放。", 404)
        store = arbitration_store(task_id, user)   # 403 / legacy 409
        double_blind_guard(task_id, user)          # 双盲 409（无成员内容）
        return task_lookup(task_id), store

    def _session_error(exc: Exception) -> HTTPException:
        """会话层异常 -> 结构化 HTTP（拒绝不落盘、503 不 500）。"""
        if isinstance(exc, ScreenerLibraryUnavailableError):
            return bad(unavailable_message, 503)
        if isinstance(exc, ArbitrationDecisionRejected):
            # r18 两道闸：与 `_arbitration_resolution_error` 同形。
            return HTTPException(400, {
                "error_code": exc.code,
                "message_key": exc.message_key,
                "params": exc.params,
                "details": exc.details,
                "message": str(exc),
            })
        if isinstance(exc, IdenticalDecisionPackages) \
                and runtime_switches.ARBITRATION_MERGE_PAGE_DATA:
            # 两份决策包一模一样（同一份文件算两个人的票）：与合并页同一款
            # 结构化 400；开关关着照旧只有一句话。
            return HTTPException(400, {
                "error_code": exc.code,
                "message_key": exc.message_key,
                "params": exc.params,
                "details": exc.details,
                "message": str(exc),
            })
        if isinstance(exc, session_mod.ArbitrationStoreUnavailable):
            return HTTPException(503, {
                "error_code": exc.code,
                "message_key": exc.message_key,
                "params": {},
                "details": str(exc),
                "message": "仲裁会话存储暂时不可用，请稍后重试。",
            })
        if isinstance(exc, session_mod.ArbitrationSessionRejected):
            return HTTPException(exc.status, {
                "error_code": exc.code,
                "message_key": exc.message_key,
                "params": exc.params,
                "details": exc.details,
                "message": str(exc),
            })
        return bad(str(exc))

    def _with_screener_tags(reveal: dict, info) -> dict:
        """「原筛选决定」里每一位筛选员带上他自己打的标签。

        reveal 只在裁决员本人已做出结论的条目上出现（未裁决的条目一律 409，
        队列里只有裁决员本人的结论），所以标签只可能落在这份已有的票面上，
        和筛选员本人的决定、理由并列；一位筛选员一条标签都没打时是空列表。
        停用的标签照常返回（已有的标记）。开关 ``ARTICLE_TAGS`` 关着时原样
        返回，不带标签的键。某位筛选员的库暂时读不了：照这一族对成员库忙的
        同一个口径回 503。筛选、队列、列表和合并仲裁页的读法不走这里。
        """
        if not runtime_switches.ARTICLE_TAGS:
            return reveal
        votes = reveal.get("screeners")
        if not isinstance(votes, list) or not votes:
            return reveal
        key = reveal.get("zotero_key")
        if not key:
            return reveal
        paths = {Path(path).stem: Path(path) for path in info.db_files}

        def named(vote: Any) -> str | None:
            name = vote.get("name") if isinstance(vote, dict) else None
            return name if isinstance(name, str) and name else None

        try:
            marks = {name: read_marks_of_screener(
                         owner_db_for(info),
                         paths.get(name) or info.dir / f"{name}.db", [key])
                     for name in {named(vote) for vote in votes} if name}
        except (sqlite3.Error, OSError) as exc:
            raise bad(unavailable_message, 503) from exc
        for vote in votes:
            name = named(vote)
            if name:
                vote["tags"] = marks.get(name, {}).get(key, [])
        return reveal

    @app.get(_SESSION_PATH)
    def get_arbitration_session(
        task_id: str,
        stage: Literal["stage1", "stage2"] = "stage1",
        user: dict = Depends(require_user),
    ) -> dict:
        """打开/恢复逐条裁决会话（队列零泄露；已完成会话没有新冲突时冻结返回）。

        团队任务：已被别的裁决员生效的条目不进队列，本裁决员已生效的条目
        标 ``finalized``；归档过但还没在团队流程里生效的裁决在这里补签
        （``seal_archived_items``），结果放进返回值的 ``workflow``。
        """
        info, store = _context(task_id, user)
        try:
            team = _page_team(app, info)
            sealed = _sealed_items_ro(store, stage) if team else None
            payload = session_mod.open_session(
                store,
                task_id=info.task_id,
                stage=stage,
                db_files=info.db_files,
                arbitrator_id=user["user_id"],
                catalog_db=owner_db_for(info),
                # stage2「连全文」只看当前裁决者自己的库——与既有 fulltext
                # 端点（默认 screener=当前用户）可见范围一致，标记不会骗人。
                fulltext_db=info.dir / f"{tasks_mod.slugify_screener(user['username'])}.db",
                sealed_items=sealed)
            if team is not None:
                # 补签会往团队流程里写封存记录：这是一次写入。声明出来，记住的
                # 全队工作域（custom_backend.team_progress）才知道该重算。
                with task_writes.writing(info.task_id):
                    payload["workflow"] = seal_archived_items(
                        team["runtime_getter"](info), info, user, stage=stage, store=store,
                        sealed=sealed, db_files=info.db_files,
                        decided=session_mod.decided_items(
                            store, task_id=info.task_id, stage=stage,
                            arbitrator_id=user["user_id"]))
                _mark_finalized(payload,
                                set(sealed) | set(payload["workflow"]["sealed"]))
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 —— 统一结构化映射，绝不 500
            raise _session_error(exc) from exc
        return payload

    @app.post(_SESSION_PATH + "/item")
    def decide_arbitration_session_item(
        task_id: str,
        body: SessionDecideIn,
        user: dict = Depends(require_user),
    ) -> dict:
        """裁决单条冲突；成功后才返回该条的 reveal（先判后示）。

        请求体带 ``item_only: true``（且开关开着）时只回这一条更新后的样子和
        汇总，不带队列；其余情况回整份会话。
        """
        info, store = _context(task_id, user)
        try:
            team = _page_team(app, info)
            if team is not None and body.zotero_key in _sealed_items_ro(store, body.stage):
                raise session_mod.ArbitrationSessionItemFinalized("该条目的仲裁已生效，不能改判。")
            payload = session_mod.decide(
                store,
                task_id=info.task_id,
                stage=body.stage,
                arbitrator_id=user["user_id"],
                zotero_key=body.zotero_key,
                decision=body.decision,
                reason=body.reason,
                item_only=session_mod.list_detail_on() and body.item_only,
            )
            if isinstance(payload.get("reveal"), dict):
                payload["reveal"] = _with_screener_tags(payload["reveal"], info)
            return payload
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _session_error(exc) from exc

    @app.get(_SESSION_PATH + "/reveal")
    def get_arbitration_session_reveal(
        task_id: str,
        stage: Literal["stage1", "stage2"] = "stage1",
        zotero_key: str = Query(min_length=1, max_length=300),
        user: dict = Depends(require_user),
    ) -> dict:
        """已裁决条目的 reveal；未裁决一律不返回任何筛选员决定。"""
        info, store = _context(task_id, user)
        try:
            payload = session_mod.reveal(
                store,
                task_id=info.task_id,
                stage=stage,
                arbitrator_id=user["user_id"],
                zotero_key=zotero_key,
            )
            return _with_screener_tags(payload, info)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _session_error(exc) from exc

    @app.post(_SESSION_PATH + "/finish")
    def finish_arbitration_session(
        task_id: str,
        body: SessionStageIn,
        user: dict = Depends(require_user),
    ) -> dict:
        """全部冲突已裁决后落 append-only 记录；未完成 -> 结构化 409。

        团队任务：票面核对之后、写记录之前把本会话已裁决的条目补签进团队
        流程（``seal_page_decisions``），补签结果放进返回值的 ``workflow``，
        生效的条目标 ``finalized``。个人任务两者都没有。
        """
        info, store = _context(task_id, user)
        try:
            team = _page_team(app, info)
            sealed = _sealed_items_ro(store, body.stage) if team else None
            stored = (session_mod.decided_items(
                store, task_id=info.task_id, stage=body.stage,
                arbitrator_id=user["user_id"]) if team else {})
            reports: list = []

            def seal(decided):
                result = seal_page_decisions(
                    team["runtime_getter"](info), info, user, stage=body.stage,
                    store=store, decided=dict(decided), sealed=sealed,
                    page_votes={key: (stored.get(key) or {}).get("votes")
                                for key in decided})
                reports.append(result)
                return {key: sealed.get(key)
                        or {"decision": decided[key][0], "reason": decided[key][1]}
                        for key in result["sealed"]}

            payload = session_mod.finish(
                store,
                task_id=info.task_id,
                stage=body.stage,
                db_files=info.db_files,
                arbitrator_id=user["user_id"],
                sealed_items=sealed,
                seal=seal if team is not None else None)
            if team is not None:
                payload["workflow"] = (reports[0] if reports
                                       else _with_pending_groups(_workflow_report()))
                _mark_finalized(payload,
                                set(sealed) | set(payload["workflow"]["sealed"]))
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _session_error(exc) from exc
        return payload

    _hoist_session_routes(app)


def screening_not_paused_error(message: str, not_paused: list[str],
                               can_pause: bool, bad) -> HTTPException:
    """筛选没全部暂停时的拒绝（main 的 ``_arbitration_double_blind_guard`` 用）。

    开关关着：和以前一样只有一句引导文案。打开：同一句话照旧放在 ``message``
    里（页面按原文翻译），另外说清还差哪些阶段（``params.stages``，阶段名和
    流程设置里的相同）、谁能暂停（``params.who_can_pause``，固定是任务属主
    ``owner``：流程设置只有属主能改）、当前账号能不能自己去暂停
    （``params.can_pause``）。不带任何成员的判定。
    """
    if not session_mod.list_detail_on():
        return bad(message, 409)
    return HTTPException(409, {
        "error_code": "arbitration_screening_not_paused",
        "params": {"stages": list(not_paused), "who_can_pause": "owner",
                   "can_pause": bool(can_pause)},
        "details": message,
        "message": message,
    })


# ===========================================================================
# P19　team 逐条仲裁（C10 作者侧）：显式协调 helper + 新 team 路由
# ===========================================================================
#
# - 新 team 路由挂 ``/api/tasks/{task_id}/team-arbitration/...``，独立于
#   legacy ``/screening-arbitrations``；**不经过** ``_arbitration_store``
#   （全 stage loader/2–9 包门/legacy paused 规则留在 generic 旧路径不删）；
#   desktop team 同样可达（不做 server_mode 门）；
# - 每次 session create/decide/reveal/finish 都重验 current access +
#   reconciler 授权 + 每键全员完成分歧/两阶段上游资格；
# - GET 只读 preview（不隐式 open/DDL/写入）；首次合法 decide POST 在同一
#   collab 事务内 open 后 decide；
# - finish 五工件（generic+attestation+F1+session+receipt）在同一次 B1
#   collab commit（锚 ``committed_targets == ['collab']``——不允许 generic
#   先提交后再另开 session 事务）；
# - 缺/旧 expected_key_version -> 409 arbitration_refresh_required。

_TEAM_BASE = "/api/tasks/{task_id}/team-arbitration"
_TEAM_OPERATION_NAME = "team_arbitration"

#: ledger/仲裁阶段 -> 窗口 operation 的 UI 阶段词表（P10 F1 适配器固定表：
#: screen/fulltext/coding/appraisal——本包不改 team_keyed_inputs，故在协调器
#: 内映射，业务载荷仍用 stage1/stage2 词汇）。
_TEAM_OPERATION_STAGE = {"stage1": "screen", "stage2": "fulltext"}


class _TeamArbitrationHttp(HTTPException):
    """team 仲裁结构化拒绝（稳定 code/message_key/params）。"""

    def __init__(self, status: int, code: str, message_key: str, message: str,
                 params: dict | None = None) -> None:
        super().__init__(status, {
            "error_code": code, "message_key": message_key,
            "params": dict(params or {}), "details": message, "message": message,
        })


def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _team_decide_receipt_op(stage: str) -> str:
    return f"team_arbitration:decide:{stage}"


def _team_finish_receipt_op(stage: str) -> str:
    return f"team_arbitration:finish:{stage}"


def _require_reconciler_entry(state, user_id: int) -> dict:
    """操作者授权重验（每次请求）：单一有效业务角色 reconciler（含属主）。"""
    if not isinstance(state, Mapping) \
            or state.get("classification") != "owner_match":
        raise _TeamArbitrationHttp(
            503, "team_arbitration_state_unavailable",
            "team.arbitration_state_unavailable",
            "团队协作状态暂时无法确认，请稍后重试。")
    for entry in state.get("participants") or []:
        if not isinstance(entry, Mapping) or entry.get("user_id") != user_id:
            continue
        if entry.get("config") == "ok" and entry.get("role") == "reconciler":
            return dict(entry)
        raise _TeamArbitrationHttp(
            403, "team_arbitration_not_reconciler",
            "team.arbitration_not_reconciler",
            "仅当前任务的有效仲裁员（reconciler）可执行团队逐条仲裁。")
    raise _TeamArbitrationHttp(
        403, "team_arbitration_not_participant",
        "team.arbitration_not_participant",
        "你不是该任务的参与者，无法执行团队逐条仲裁。")


def _required_member_entries(state) -> list[dict]:
    """required_screener 参与者（config ok）——``_required_members`` 的同一份名单。"""
    members = []
    for entry in state.get("participants") or []:
        if not isinstance(entry, Mapping):
            continue
        if entry.get("config") == "ok" and entry.get("required_screener") is True:
            members.append(dict(entry))
    return members


def _required_members(state) -> list[dict]:
    """required_screener 参与者（config ok）；<2 人不成可仲裁分歧。"""
    members = _required_member_entries(state)
    if len(members) < 2:
        raise _TeamArbitrationHttp(
            409, "team_arbitration_roster_unavailable",
            "team.arbitration_roster_unavailable",
            "当前名册不足两名已配置必需筛选人，无法产生可仲裁分歧。")
    return members


#: 同一 (stage, key) 的 F1 记录身份四元组（与 team_keyed_inputs.
#: _same_seal_record 同口径：四字段全同 = 同一 seal 的幂等重复持有）。
_SEAL_IDENTITY_FIELDS = ("seal_id", "content_sha256", "payload_sha256",
                         "sealed_at")


def _stage1_seal_across_holders(member_connections, collab_conn, *,
                                task_instance_id: str, item_key: str,
                                rule: str = DEFAULT_SETTLED_RULE):
    """stage1 上游 seal 的跨 holder 发现（HIGH#1 B3，2026-11-20 裁定 1）。

    last_vote unanimous seal 常态落在**最后投票者成员库**（origin
    'actor'），仅查 collab 会漏——对 collab（权威域）+ 全部 required
    成员连接补扫 F1：

    - 返回 dict：首个一致命中的 seal 记录（幂等重复按四字段判同，保留
      确定序首个）＝上游 settled；
    - 返回 ``"conflict"``：同 (stage1, key) 出现互斥 seal（数据完整性
      信号，调用方按不 ready 处理，绝不猜活票）；
    - 返回 ``None``：全部可读 holder 均无 seal（干净负发现）。

    一个人的一致记录（旧数据里才有，见 team_source_lifecycle.seal_settles）不算数：
    它不让上游算「已定」，也不和别的记录构成「对不上」——和读取计划同一口径。
    按哪一个档位算（``rule``）由调用方按这个任务当前的设置给；默认那一档就是
    上面这句。最松的那一档下旧的一人记录和后来更完整的记录同时算数：也不算
    「对不上」，同意的人多的那份说了算（team_source_lifecycle.fuller_agreement_beats）。

    单 holder F1 不可读（无表/暂时不可用）＝该 holder 无见证可采，跳过
    ——与票面路径"不可读＝缺席"的既有口径一致；该成员的缺席已由 votes
    路径 fail-closed 表达。
    """
    from coscreen.team_terminal_facts import (
        TerminalFactsUnavailable,
        read_seal_on,
    )
    from custom_backend.team_source_lifecycle import (
        adjudication_supersedes,
        fuller_agreement_beats,
        seal_settles,
    )
    holders = [collab_conn]
    holders.extend(member_connections[uid]
                   for uid in sorted(member_connections)
                   if member_connections.get(uid) is not None)
    found = None
    clashed = False
    for conn in holders:
        try:
            record = read_seal_on(
                conn, task_instance_id=task_instance_id,
                stage="stage1", item_key=item_key)
        except TerminalFactsUnavailable:
            continue
        if record is None or not seal_settles(record, rule):
            continue
        if found is None:
            found = dict(record)
            continue
        if any(record[field] != found[field]
               for field in _SEAL_IDENTITY_FIELDS):
            if adjudication_supersedes(found, record):
                continue  # 裁决是最终的：旧的意见一致记录不算「对不上」
            if adjudication_supersedes(record, found):
                found = dict(record)
                clashed = False
                continue
            if fuller_agreement_beats(found, record, rule):
                continue  # 最松的那一档：同意的人少的那份不算「对不上」
            if fuller_agreement_beats(record, found, rule):
                found = dict(record)  # 同意的人多的那份说了算
                clashed = False
                continue
            # 同样够数、内容不同：后面的库里没有再出现更完整的一份，才是冲突。
            clashed = True
    return "conflict" if clashed else found


def _enumerate_ready_snapshot(member_connections, required, collab_conn, *,
                              stage: str, task_instance_id: str,
                              rule: str = DEFAULT_SETTLED_RULE) -> dict:
    """受保护 ready 快照：required 成员 fresh 票面 -> 冲突键 + 每键 proof。

    ready ＝ 全员完成分歧（required 全投且意见不一）＋（stage2 时）上游
    stage1 已定（持久 seal 或当前全员一致）＋ 本阶段尚无 F1 seal。任一
    required 连接不可得＝该成员缺席→键未就绪（fail-closed，绝不伪造 proof）。
    「已定」「尚无记录」都按 ``rule`` 这一档算（调用方按这个任务当前的设置给）。
    """
    from coscreen.team_vote_ledger import vote_snapshot_keys_on
    from coscreen.team_terminal_facts import (
        TerminalFactsUnavailable,
        read_seal_on,
    )
    from custom_backend.team_source_lifecycle import seal_settles

    universe: set = set()
    votes: dict = {}
    proofs_raw: dict = {}
    stages = (stage, "stage1") if stage == "stage2" else (stage,)
    for ledger_stage in stages:
        stage_universe: set = set()
        table = "decisions" if ledger_stage == "stage1" else "stage2_decisions"
        listing_sql = ("SELECT DISTINCT zotero_key FROM decisions"
                       if ledger_stage == "stage1"
                       else "SELECT DISTINCT zotero_key FROM stage2_decisions")
        for uid in required:
            conn = member_connections.get(uid)
            if conn is None:
                continue
            try:
                for row in conn.execute(listing_sql):
                    stage_universe.add(str(row[0]))
            except Exception:  # noqa: BLE001 - 单成员库不可读＝缺席
                continue
        # 每位成员一次读完整个阶段。读票函数每次调用都带一遍全库校验，
        # 逐键调用时耗时随文献数按平方增长（5,000 条 × 3 人约 46 秒）。
        snapshots: dict = {}
        ordered_keys = sorted(stage_universe)
        for uid in required:
            conn = member_connections.get(uid)
            if conn is None:
                continue
            try:
                snapshots[uid] = vote_snapshot_keys_on(conn, ledger_stage, ordered_keys)
            except Exception:  # noqa: BLE001 - ledger typed 失败＝不可确认
                continue
        for key in ordered_keys:
            per_uid: dict = {}
            per_proof: dict = {}
            for uid in required:
                conn = member_connections.get(uid)
                snapshot = snapshots.get(uid)
                if conn is None or snapshot is None:
                    per_uid[uid] = {}
                    continue
                row = snapshot.rows.get(key)
                if row is None or key in snapshot.issues:
                    per_uid[uid] = {}
                    continue
                per_uid[uid] = {
                    "decision": str(row.get("decision") or ""),
                    "exclusion_reason": str(row.get("exclusion_reason") or ""),
                    "notes": str(row.get("notes") or ""),
                    "library_id": snapshot.library_id,
                    "revision": int(row.get("revision") or 0),
                    "raw_row": dict(row),
                }
                per_proof[uid] = {
                    "library_id": snapshot.library_id,
                    "revision": int(row.get("revision") or 0),
                }
            votes[ledger_stage + ":" + key] = per_uid
            proofs_raw[ledger_stage + ":" + key] = per_proof
            if ledger_stage == stage:
                universe.add(key)

    ready: dict = {}
    blocked: dict = {}
    for key in sorted(universe):
        per_uid = votes[stage + ":" + key]
        decisions = {uid: entry.get("decision") for uid, entry in per_uid.items()
                     if entry.get("decision") in ("include", "exclude")}
        if len(decisions) != len(required):
            blocked[key] = "pending_screening"
            continue
        if len(set(decisions.values())) == 1:
            blocked[key] = "no_conflict"
            continue
        if stage == "stage2":
            upstream = votes.get("stage1:" + key, {})
            upstream_decisions = {
                uid: entry.get("decision")
                for uid, entry in upstream.items()
                if entry.get("decision") in ("include", "exclude")}
            upstream_settled = (
                len(upstream_decisions) == len(required)
                and len(set(upstream_decisions.values())) == 1)
            if not upstream_settled:
                # HIGH#1 B3（2026-11-20 裁定 1）：上游 stage1 seal 跨
                # holder 补扫（collab + required 成员库）——任一一致命中
                # 即 settled，互斥 seal 冲突则不 ready。
                upstream_seal = _stage1_seal_across_holders(
                    member_connections, collab_conn,
                    task_instance_id=task_instance_id, item_key=key, rule=rule)
                if upstream_seal == "conflict":
                    blocked[key] = "upstream_conflict"
                    continue
                if upstream_seal is None:
                    blocked[key] = "upstream_pending"
                    continue
        try:
            final_seal = read_seal_on(collab_conn,
                                      task_instance_id=task_instance_id,
                                      stage=stage, item_key=key)
        except TerminalFactsUnavailable:
            final_seal = None
        if final_seal is not None and seal_settles(final_seal, rule):
            # 公共柜里按当前档位不够数的记录（默认那一档下是一个人的一致记录）不算「已定」：
            # 这条文献还能再裁，不算 already_final。
            blocked[key] = "already_final"
            continue
        ready[key] = {
            "round_id": None,
            "required_uids": sorted(required),
            "attestation": {str(uid): proofs_raw[stage + ":" + key][uid]
                            for uid in sorted(required)},
            "opinions": {str(uid): {
                "decision": per_uid[uid]["decision"],
                "exclusion_reason": per_uid[uid]["exclusion_reason"],
                "notes": per_uid[uid]["notes"],
            } for uid in sorted(required)},
        }
    return {"ready": ready, "blocked": blocked, "votes": votes}


def _team_http_for(exc: Exception, unavailable_message: str, bad) -> HTTPException:
    """team 仲裁 typed 异常 -> 结构化 HTTP（拒绝不落盘、typed 不 500）。

    P1 异常收口（survey §3.1/§5.2）：本适配器修复前对 receipts/F1/registry
    族一律 ``bad(str(exc), 503)`` 纯文本兜底——状态码非 500 但不是 typed
    口径（确定性未准备被标"稍后重试"、无 ``error_code``、裸异常串）。现换接
    ``custom_backend.team_http_errors`` 统一映射：确定性未准备=409 不可重试、
    ``unreadable``=503 可重试、``connection_contract`` 原样上抛（交既有全局
    fail-closed），并保留本模块既有 typed 分支（仲裁存储/令牌形状）。
    """
    from coscreen.screening_arbitration import (
        ArbitrationDecisionRejected,
        ScreenerLibraryUnavailableError,
    )
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, ScreenerLibraryUnavailableError):
        # 不在本包范围（个人库不可读的标准 503 词条，响应形状保持原样）。
        return bad(unavailable_message, 503)
    if isinstance(exc, ArbitrationDecisionRejected):
        return HTTPException(400, {
            "error_code": exc.code, "message_key": exc.message_key,
            "params": exc.params, "details": exc.details, "message": str(exc),
        })
    if isinstance(exc, session_mod.ArbitrationStoreUnavailable):
        return HTTPException(503, {
            "error_code": exc.code, "message_key": exc.message_key,
            "params": {}, "details": str(exc),
            "message": "团队仲裁存储暂时不可用，请稍后重试。",
        })
    if isinstance(exc, session_mod.ArbitrationSessionRejected):
        return HTTPException(exc.status, {
            "error_code": exc.code, "message_key": exc.message_key,
            "params": exc.params, "details": exc.details, "message": str(exc),
        })
    from coscreen.team_flow_receipts import TeamFlowReceiptConflict
    if isinstance(exc, TeamFlowReceiptConflict):
        # 修轮（复审备注 b）：与成员写/管理侧同形——信封同时给出
        # ``error_code`` 与 ``code`` 两键（同族三处对齐，不再一处缺 code）。
        return HTTPException(409, {
            "error_code": "request_receipt_conflict",
            "code": "request_receipt_conflict",
            "message_key": "team.flow.request_receipt_conflict",
            "params": {}, "details": str(exc),
            "message": "团队仲裁请求回执冲突：请更换请求编号重试。",
            "retryable": False,
        })
    from custom_backend.team_screening_write import TeamFlowUnavailableError
    if isinstance(exc, TeamFlowUnavailableError):
        return HTTPException(getattr(exc, "status", 503), {
            "error_code": getattr(exc, "code", "team.flow.unavailable"),
            "message_key": getattr(exc, "message_key",
                                   "team.flow.unavailable"),
            "params": getattr(exc, "params", {}),
            "details": str(exc), "message": str(exc),
        })
    # P1 并集族：receipts/F1/registry/ledger/management（确定性 409 / 暂时
    # 503 / connection_contract 原样上抛）。返回 None＝本层不可判定 → 交
    # 既有兜底（绝不伪造业务错误）；typed 契约违约（connection_contract）
    # 属编程错误，原样上抛交全局 fail-closed，不伪装成 503 业务态。
    from custom_backend.team_http_errors import (
        CONTRACT_OF_BREACH_REASON,
        typed_team_http,
    )
    if getattr(exc, "reason", None) == CONTRACT_OF_BREACH_REASON:
        raise exc  # 编程违约：原样上抛（P15-D1 口径；两适配器同判）
    mapped = typed_team_http(exc)
    if mapped is not None:
        return mapped
    return bad(str(exc), 503)


def _unknown_outcome(request_id: str, exc: Exception, cleanup=()) -> dict:
    """P13/P18 惯例：body 全部成功、窗口退出失败 -> unknown（绝不重放）。"""
    return {
        "outcome": "unknown", "idempotent": False, "request_id": request_id,
        "result": None, "receipt": None, "seals": (),
        "cleanup_errors": tuple(cleanup),
        "error": f"{type(exc).__name__}: {exc}",
    }


def _window_member_connections(inputs, required):
    """窗口内 required 成员保留连接（只从 P10 保留映射取，绝不自开）。"""
    from pathlib import Path as _Path
    from coscreen import tasks as _tasks
    task_dir = getattr(inputs.ctx.info, "dir", None)
    if task_dir is None:
        return {uid: None for uid in required}
    out = {}
    for uid, username in required.items():
        path = _Path(task_dir) / f"{_tasks.slugify_screener(username)}.db"
        try:
            out[uid] = inputs._reserved.connection(path)  # noqa: SLF001 - P10 保留窗口通道
        except Exception:  # noqa: BLE001 - 未保留＝缺席（fail-closed）
            out[uid] = None
    return out


def _ro_member_connections(store_dir, required):
    """GET preview 的只读成员连接（mode=ro + BEGIN + Row，满足 C02 借用合同）。"""
    import sqlite3 as _sqlite3
    from pathlib import Path as _Path
    from coscreen import tasks as _tasks
    out: dict = {}
    for uid, username in required.items():
        path = _Path(store_dir) / f"{_tasks.slugify_screener(username)}.db"
        if not path.is_file():
            out[uid] = None
            continue
        try:
            conn = _sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
            conn.row_factory = _sqlite3.Row
            conn.execute("BEGIN")
            out[uid] = conn
        except Exception:  # noqa: BLE001
            out[uid] = None

    def _close():
        for conn in out.values():
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
    return out, _close


def _ro_collab(store):
    """只读协作库连接（D1）：显式 BEGIN 开活动读事务——read_seal_on 的
    借用合同（team_terminal_facts._require_on_conn）要求活动事务+Row；
    缺 BEGIN 会令 seal 检查恒抛 TerminalFactsUnavailable 被吞为"无 seal"
    （fail-open：finished 键被重列 ready / stage2 持久 seal 分支恒死）。
    调用方 close 即回滚（只读事务，零写入）。"""
    import sqlite3 as _sqlite3
    conn = _sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=15)
    conn.row_factory = _sqlite3.Row
    conn.execute("BEGIN")
    return conn


def _instance_id_ro(store) -> str:
    import sqlite3 as _sqlite3
    from contextlib import closing as _closing
    try:
        with _closing(_sqlite3.connect(
                f"file:{store}?mode=ro", uri=True, timeout=15)) as conn:
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " LIMIT 1").fetchone()
            return str(row[0]) if row is not None else ""
    except Exception:  # noqa: BLE001 - 表未建＝无实例绑定
        return ""


def _role_display_name(uid: int, *, username_of, roster, participants) -> str:
    """名字按现有角色显示规则：账号名 -> 名册名 -> 参与者名 -> 号。"""
    name = ""
    if username_of is not None:
        try:
            name = str(username_of(uid) or "")
        except Exception:  # noqa: BLE001 - 账号解析失败＝缺席
            name = ""
    if not name:
        name = str(((roster or {}).get(uid) or {}).get("username") or "")
    if not name:
        for entry in participants or []:
            if isinstance(entry, Mapping) and entry.get("user_id") == uid:
                name = str(entry.get("username") or "")
                break
    return name or str(uid)


def _correction_inventory_ro(store, info, *, stage: str, zotero_key: str,
                             unavailable_message, bad):
    """两条更正接口共用的只读清点：返回 ``(清点结果, 更正记录)``。

    清点结果就是 ``correction_inventory`` 的返回（None＝这条没有生效的
    裁决）；更正记录是这条裁决历次的更正，按先后次序。各间个人库以只读
    方式打开；有一间读不出来就按「不可用」拒绝（503）：缺一间库的清点
    不能拿来决定更正。
    """
    from custom_backend import arbitration_correction as _correction
    import sqlite3 as _sqlite3
    instance = _instance_id_ro(store)
    library_connections: dict = {}
    for path in info.db_files:
        lib_conn = None
        try:
            lib_conn = _sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
            # read_seal_on 的借用合同：活动事务 + Row（见 _ro_collab）。
            lib_conn.row_factory = _sqlite3.Row
            lib_conn.execute("BEGIN")
            library_connections[path.name] = lib_conn
        except Exception:  # noqa: BLE001 - 一间读不出来就整体不可用
            if lib_conn is not None:
                try:
                    lib_conn.close()
                except Exception:  # noqa: BLE001
                    pass
            library_connections[path.name] = None
    unreadable = [name for name, opened in library_connections.items()
                  if opened is None]

    def _close_all() -> None:
        for opened in library_connections.values():
            if opened is not None:
                try:
                    opened.close()
                except Exception:  # noqa: BLE001
                    pass

    try:
        if unreadable:
            raise _TeamArbitrationHttp(
                503, _correction.STORE_UNAVAILABLE_ERROR_CODE,
                _correction.STORE_UNAVAILABLE_MESSAGE_KEY,
                "任务的个人库暂时读不出来，无法清点，请稍后重试。",
                params={"libraries": sorted(unreadable)})
        collab_ro = _ro_collab(store)
        try:
            found = _correction.correction_inventory(
                collab_conn=collab_ro,
                library_connections=library_connections,
                task_instance_id=instance, stage=stage,
                item_key=zotero_key)
            history: list = []
            if found is not None:
                history = _correction.correction_history_on(
                    collab_ro, task_instance_id=instance, stage=stage,
                    item_key=zotero_key)
        finally:
            collab_ro.close()
    except HTTPException:
        _close_all()
        raise
    except Exception as exc:  # noqa: BLE001 - 只读路径统一映射
        _close_all()
        raise _team_http_for(exc, unavailable_message, bad) from exc
    _close_all()
    return found, history


def _correction_view(record: Mapping, resolve_name) -> dict:
    """一条更正记录给页面的形状：回执正文原样，另带更正人的显示名。"""
    view = dict(record)
    by = record.get("corrected_by_user_id")
    view["corrected_by"] = resolve_name(int(by)) if by else ""
    return view


def _correction_flow(runtime, info, user, zotero_key: str) -> dict:
    """更正之后这篇文献走到哪了：初筛、复筛两个阶段各自的状态。

    和页面的逐条工作项接口是同一个后端（``keyed_work_items``），只带
    这条文献在各阶段的状态（``status``：待筛 / 待裁决 / 最终纳入 / 最终
    排除），不带任何票面。读不出来时如实给 None：更正已经提交，不因为
    这一步读失败而让页面以为没更正。

    初筛现在不是「最终纳入」时，复筛一栏回 ``status: None`` 和
    ``blocked``：按仓库的链规矩（``team_screening_eligibility`` 模块说明的
    「跨阶段链」），复筛要求初筛当前是最终纳入——复筛那里已有的票和结论
    原样留着，但这篇不再在复筛的队列里。
    """
    out: dict = {}
    for name in ("screen", "fulltext"):
        try:
            view = runtime.keyed_work_items(
                info.task_id, dict(user), name, [zotero_key])
            item = (view.get("items_by_key") or {}).get(zotero_key)
            error = (view.get("item_errors") or {}).get(zotero_key)
        except Exception:  # noqa: BLE001 - 读不出来如实说
            out[name] = None
            continue
        if isinstance(item, Mapping):
            status = item.get("stage_status") or {}
            out[name] = {"status": status.get("status"),
                         "decided_by": status.get("decided_by")}
        elif isinstance(error, Mapping):
            out[name] = {"status": None, "blocked": error.get("reason")}
        else:
            out[name] = None
    screen, fulltext = out.get("screen"), out.get("fulltext")
    if (isinstance(screen, Mapping) and isinstance(fulltext, Mapping)
            and screen.get("status") is not None
            and screen.get("status") != "final_include"
            and fulltext.get("status") is not None):
        out["fulltext"] = {"status": None, "blocked": "upstream_not_included"}
    return out


def _stored_revision(store, session_id: str, key: str) -> int:
    import sqlite3 as _sqlite3
    from contextlib import closing as _closing
    try:
        with _closing(_sqlite3.connect(
                f"file:{store}?mode=ro", uri=True, timeout=15)) as conn:
            row = conn.execute(
                "SELECT decision_revision FROM team_arbitration_decision"
                " WHERE session_id=? AND zotero_key=?",
                (session_id, key)).fetchone()
            return int(row[0]) if row is not None else 0
    except Exception:  # noqa: BLE001
        return 0


def _store_path_of(info):
    """协作库路径（注册时注入的 collaboration_store 解析器）。"""
    resolver = _STORE_PATH_RESOLVER.get("collaboration_store")
    if resolver is None:
        raise RuntimeError("team arbitration routes are not registered")
    return resolver(info)


_STORE_PATH_RESOLVER: dict = {}


def _session_decided_keys_ro(store_path, stage: str, user_id: int) -> tuple:
    """兼容路径的窗口外只读候选（真实集合在窗口内重解）。"""
    import sqlite3 as _sqlite3
    from contextlib import closing as _closing
    try:
        with _closing(_sqlite3.connect(
                f"file:{store_path}?mode=ro", uri=True, timeout=15)) as conn:
            session = conn.execute(
                "SELECT session_id FROM team_arbitration_session"
                " WHERE stage=? AND actor_user_id=?"
                " AND status != 'completed'"
                " ORDER BY created_at DESC LIMIT 1",
                (stage, user_id)).fetchone()
            if session is None:
                return ()
            rows = conn.execute(
                "SELECT zotero_key FROM team_arbitration_decision"
                " WHERE session_id=? AND finished=0 AND decision IS NOT NULL"
                " ORDER BY zotero_key", (session[0],)).fetchall()
            return tuple(str(row[0]) for row in rows)
    except Exception:  # noqa: BLE001 - 表未建/不可读＝无可提交键
        return ()


def _decided_reason_on(conn, session_id: str, key: str) -> str:
    row = conn.execute(
        "SELECT reason FROM team_arbitration_decision"
        " WHERE session_id=? AND zotero_key=?", (session_id, key)).fetchone()
    return str(row[0]) if row is not None and row[0] else ""


def _team_screeners_payload(required, votes, *, item_decided: bool) -> list[dict]:
    """盲到底（包 E，2026-11-20 用户裁定）——载荷层条件剥离筛选员理由。

    仅**已决/揭示**条目的载荷可携带各筛选员的排除理由（``reason``）；
    裁决未决（pending）条目连 ``reason`` 键都不发（缺席，非空串遮盖）。
    界面本就未渲染未决条目的理由——本 helper 保证**传输层**结构性缺席，
    不依赖 ``reveal_team_item_on``/``decide_team_item_on`` 的上游先判后示
    守卫：即使未来守卫被放宽或新增调用方，未决条目也无法把理由发到浏览器。

    ``votes`` 兼容两种键域：ready 快照 ``opinions`` 的 ``str(uid)`` 与
    ``_enumerate_ready_snapshot`` 票面的 ``int(uid)``。已决路径逐字段保持
    原形状（name/decision/reason 三键齐全，值原样）。
    """
    screeners: list[dict] = []
    for uid in sorted(required):
        entry = votes.get(uid)
        if entry is None:
            entry = votes.get(str(uid))
        entry = entry if isinstance(entry, Mapping) else {}
        screener = {"name": required[uid],
                    "decision": str(entry.get("decision") or "")}
        if item_decided:
            screener["reason"] = str(entry.get("exclusion_reason") or "")
        screeners.append(screener)
    return screeners


def _merged_frame(finish_keys, ready, required):
    """构造 P05 兼容 merged（仅本次 finish 键的 conflict 行；固定列名）。"""
    import pandas as pd
    names = [required[uid] for uid in sorted(required)]
    columns = {"zotero_key": [], "status": [], "n_screened": []}
    for name in names:
        columns[f"decision_{name}"] = []
        columns[f"exclusion_reason_{name}"] = []
    by_name = {required[uid]: uid for uid in sorted(required)}
    for key in finish_keys:
        entry = ready[key]
        columns["zotero_key"].append(key)
        columns["status"].append("conflict")
        columns["n_screened"].append(float(len(names)))
        for name in names:
            opinion = entry["opinions"][str(by_name[name])]
            columns[f"decision_{name}"].append(opinion["decision"])
            columns[f"exclusion_reason_{name}"].append(
                opinion["exclusion_reason"])
    return pd.DataFrame(columns)


def _adjudicated_seal_payload(*, inputs, stage, key, ready_entry, required,
                              roster, required_uids, resolutions,
                              record_id, attestation_id, attested_at,
                              attestation, request_id, request_sha256,
                              opinion_rows, arbitrator_user_id) -> dict:
    """F1 adjudicated seal v1 载荷（按 team_terminal_facts 校验合同构造）。"""
    from custom_backend.team_flow_commit import (  # noqa: SLF001 - P13 公式复用
        _opinion_from_row,
        _owner_username,
        _task_block,
    )
    rationale = next((item["rationale"] for item in resolutions
                      if item["zotero_key"] == key), "")
    final_decision = next(item["decision"] for item in resolutions
                          if item["zotero_key"] == key)
    opinions = []
    for uid in required_uids:
        entry = opinion_rows.get(uid) or {}
        raw = entry.get("raw_row") or {}
        row = {
            "decision": entry.get("decision") or "",
            "exclusion_reason": entry.get("exclusion_reason") or "",
            "notes": entry.get("notes") or "",
            "tags": raw.get("tags") or "",
            "screened_at": raw.get("screened_at"),
            "updated_at": raw.get("updated_at"),
            # ledger revision（票面行内）：_opinion_from_row 由此取 revision。
            "revision": entry.get("revision") or raw.get("revision") or 1,
        }
        opinions.append(_opinion_from_row(
            uid, entry.get("library_id") or "", row))
    return {
        "schema": "team_terminal_seal.v1",
        "task": _task_block(inputs, inputs.plan.binding, _owner_username(inputs)),
        "stage": stage,
        "item_key": key,
        "round_id": None,
        "kind": "adjudicated",
        "trigger": "arbitration",
        "final_decision": final_decision,
        "roster": roster,
        "required_uids": list(required_uids),
        "opinions": opinions,
        "arbitration": {
            "arbitrator_user_id": int(arbitrator_user_id),
            "arbitrator_role": "reconciler",
            "record_id": record_id,
            "attestation_id": attestation_id,
            "attested_at": attested_at,
            "resolutions_digest":
                attestation["attestation"]["resolutions_digest"],
            "result_sha256": attestation["record"]["result_sha256"],
            "attest_sha256": attestation["attestation"]["attest_sha256"],
            "rationale": rationale,
            "input_proof": {key: ready_entry["attestation"]},
        },
        "protocol": {"source_registration_id": None, "roster_revision": None},
        "source_request": {
            "operation": "arbitration_finish",
            "request_id": request_id,
            "request_sha256": request_sha256,
        },
        "sealed_at": attested_at,
    }


def run_team_arbitration_decide(
    runtime, info, user, *, stage: str, item_key: str, decision, reason,
    expected_key_version: str, request_id: str, request_sha256: str,
) -> Mapping:
    """decide 协调器：同一次 collab commit 内 open（首建/恢复）后 decide。"""
    from coscreen.team_flow_types import TeamOperation
    from coscreen.team_flow_receipts import append_receipt_on, read_receipt_on
    from custom_backend.team_screening_write import retained_team_write_inputs
    from custom_backend.team_flow_commit import (  # noqa: SLF001 - P13 helper 只读复用
        _roster_and_required,
        _usernames,
    )

    user_id = int(user["user_id"])
    op_key = _team_decide_receipt_op(stage)
    session_mod.prepare_team_session_storage(str(_store_path_of(info)))
    window_inputs = None
    body_completed = False
    payload = None
    try:
        with retained_team_write_inputs(
                runtime, info, dict(user), target_kind="collab",
                operation=TeamOperation(
                    name=_TEAM_OPERATION_NAME,
                    stage=_TEAM_OPERATION_STAGE[stage]),
                item_keys=(item_key,)) as inputs:
            window_inputs = inputs
            instance = inputs.plan.binding.task_instance_id
            existing = read_receipt_on(
                inputs.target_conn, task_instance_id=instance,
                actor_user_id=user_id, operation=op_key, request_id=request_id)
            if existing is not None:
                if existing["request_sha256"] != request_sha256:
                    from coscreen.team_flow_receipts import TeamFlowReceiptConflict
                    raise TeamFlowReceiptConflict(
                        "receipt already exists for this scope"
                        " with different content")
                # 幂等重放与首提交同形状（P16 member_mutate 解信封惯例）：
                # 回执 result.writer 即原业务载荷。
                prior = existing["result"]
                prior_writer = (prior.get("writer")
                                if isinstance(prior, Mapping) else None)
                payload = {
                    "outcome": "committed", "idempotent": True,
                    "request_id": request_id,
                    "result": prior_writer if prior_writer is not None
                    else prior,
                    "receipt": existing, "seals": (),
                }
            else:
                state = inputs.scope.role_state()
                _require_reconciler_entry(state, user_id)
                usernames = _usernames(inputs)
                roster, required_uids = _roster_and_required(inputs)
                required = {uid: usernames.get(uid, "")
                            for uid in required_uids}
                conns = _window_member_connections(inputs, required)
                snapshot = _enumerate_ready_snapshot(
                    conns, required, inputs.collab_conn,
                    stage=stage, task_instance_id=instance,
                    rule=settled_rule_of(inputs.ctx.info))
                ready = snapshot["ready"]
                if item_key not in ready:
                    raise _TeamArbitrationHttp(
                        409, "team_arbitration_key_not_ready",
                        "team.arbitration_key_not_ready",
                        "该文献当前不在团队仲裁就绪集"
                        "（全员完成分歧+上游资格）中。",
                        params={"zotero_key": item_key,
                                "reason": snapshot["blocked"].get(
                                    item_key, "not_conflict")})
                open_payload = session_mod.open_team_session_on(
                    inputs.target_conn,
                    task_id=inputs.plan.binding.task_id,
                    task_instance_id=instance, stage=stage, round_id=None,
                    actor_user_id=user_id, item_keys=sorted(ready),
                    input_proofs=ready)
                session_id = open_payload["session_id"]
                decide_payload = session_mod.decide_team_item_on(
                    inputs.target_conn, task_instance_id=instance, stage=stage,
                    actor_user_id=user_id, session_id=session_id,
                    item_key=item_key, decision=decision, reason=reason,
                    expected_key_version=expected_key_version)
                entry = ready[item_key]
                decide_payload["reveal"] = {
                    "zotero_key": item_key,
                    "decision": decide_payload["decision"],
                    "reason": decide_payload["reason"],
                    "decided_at": decide_payload["decided_at"],
                    # decide 刚成功＝该键已决；已决路径照常带完整人票理由
                    # （盲到底剥离只作用于未决条目——见 helper 契约）。
                    "screeners": _team_screeners_payload(
                        required, entry["opinions"], item_decided=True),
                }
                decide_payload["session"] = open_payload
                receipt = append_receipt_on(inputs.target_conn, {
                    "schema": "team_flow_receipt.v1",
                    "task_instance_id": instance,
                    "actor_user_id": user_id,
                    "operation": op_key,
                    "request_id": request_id,
                    "request_sha256": request_sha256,
                    "result": {
                        "request_id": request_id, "operation": op_key,
                        "item_keys": [item_key],
                        # D2：writer=完整业务载荷——幂等重放与首提交
                        # 逐字段同形（P16 双路径统一惯例）。
                        "writer": decide_payload,
                        "seals": [],
                    },
                    "internal_evidence": {
                        "target_kind": "collab", "idempotent": False},
                    "recorded_at": _utc_now_iso(),
                    "source_registration_id": None, "source_generation": None,
                })
                payload = {
                    "outcome": "committed", "idempotent": False,
                    "request_id": request_id, "result": decide_payload,
                    "receipt": receipt, "seals": (),
                }
            body_completed = True
    except BaseException as exc:  # noqa: BLE001 - body 成功+退出失败=unknown
        if body_completed:
            cleanup = (window_inputs.cleanup_errors
                       if window_inputs is not None else ())
            return _unknown_outcome(request_id, exc, cleanup)
        raise
    cleanup = window_inputs.cleanup_errors if window_inputs is not None else ()
    payload["cleanup_errors"] = tuple(cleanup)
    return payload


def run_team_arbitration_finish(
    runtime, info, user, *, stage: str, item_keys, expected_key_versions,
    request_id: str, request_sha256: str,
) -> Mapping:
    """finish 协调器：五工件一次 collab commit（generic+attestation+F1+
    session+receipt）。

    ``item_keys`` 为 None＝旧 UI 兼容：服务端取「本会话已决定且仍就绪」的
    键（仍就绪＝当前快照仍为 ready 冲突——版本不豁免）；空集拒绝（409）。
    绝不允许 generic 先提交后再另开 session 事务——全部 append 都在同一
    P10 collab 屏障事务内，由窗口做唯一目标 commit。
    """
    from coscreen.team_flow_types import TeamOperation
    from coscreen.team_flow_receipts import (
        append_receipt_on,
        prepare_team_flow_receipts,
        read_receipt_on,
    )
    from coscreen.team_terminal_facts import (
        append_seal_on,
        prepare_team_terminal_facts,
    )
    from coscreen.screening_arbitration import (
        append_decision_arbitration_attested,
        prepare_arbitration_attestation_storage,
    )
    from custom_backend.team_screening_write import retained_team_write_inputs
    from custom_backend.team_flow_commit import (  # noqa: SLF001 - P13 helper 只读复用
        _roster_and_required,
        _task_block,
        _usernames,
    )

    user_id = int(user["user_id"])
    op_key = _team_finish_receipt_op(stage)
    store_path = str(_store_path_of(info))
    # C05 显式准备（窗口外、幂等）：team 会话表+attestation+F1+receipts。
    session_mod.prepare_team_session_storage(store_path)
    prepare_arbitration_attestation_storage(store_path)
    prepare_team_terminal_facts(store_path)
    prepare_team_flow_receipts(store_path)

    window_keys = tuple(dict.fromkeys(item_keys)) if item_keys is not None else None
    if window_keys is None:
        window_keys = _session_decided_keys_ro(store_path, stage, user_id)
        if not window_keys:
            raise _TeamArbitrationHttp(
                409, "team_arbitration_finish_empty",
                "team.arbitration_finish_empty",
                "本会话没有可提交的已决定且仍就绪的键（空集拒绝）。")

    window_inputs = None
    body_completed = False
    payload = None
    try:
        with retained_team_write_inputs(
                runtime, info, dict(user), target_kind="collab",
                operation=TeamOperation(
                    name=_TEAM_OPERATION_NAME,
                    stage=_TEAM_OPERATION_STAGE[stage]),
                item_keys=window_keys) as inputs:
            window_inputs = inputs
            instance = inputs.plan.binding.task_instance_id
            existing = read_receipt_on(
                inputs.target_conn, task_instance_id=instance,
                actor_user_id=user_id, operation=op_key, request_id=request_id)
            if existing is not None:
                if existing["request_sha256"] != request_sha256:
                    from coscreen.team_flow_receipts import TeamFlowReceiptConflict
                    raise TeamFlowReceiptConflict(
                        "receipt already exists for this scope"
                        " with different content")
                # 幂等重放与首提交同形状（P16 member_mutate 解信封惯例）：
                # 回执 result.writer 即原业务载荷。
                prior = existing["result"]
                prior_writer = (prior.get("writer")
                                if isinstance(prior, Mapping) else None)
                payload = {
                    "outcome": "committed", "idempotent": True,
                    "request_id": request_id,
                    "result": prior_writer if prior_writer is not None
                    else prior,
                    "receipt": existing, "seals": (),
                }
            else:
                state = inputs.scope.role_state()
                _require_reconciler_entry(state, user_id)
                usernames = _usernames(inputs)
                roster, required_uids = _roster_and_required(inputs)
                required = {uid: usernames.get(uid, "")
                            for uid in required_uids}
                conns = _window_member_connections(inputs, required)
                snapshot = _enumerate_ready_snapshot(
                    conns, required, inputs.collab_conn,
                    stage=stage, task_instance_id=instance,
                    rule=settled_rule_of(inputs.ctx.info))
                ready = snapshot["ready"]

                current_session = session_mod.team_session_overview_on(
                    inputs.target_conn, task_instance_id=instance,
                    stage=stage, actor_user_id=user_id)
                if current_session is None:
                    raise session_mod.ArbitrationSessionNotOpen(
                        "team 仲裁会话尚未开始，请先裁决至少一条冲突。")
                session_id = current_session["session_id"]
                decided_rows = {item["zotero_key"]: item
                                for item in current_session["items"]}

                if item_keys is None:
                    finish_keys = [key for key in current_session["pending_keys"]
                                   if key in ready]
                else:
                    finish_keys = list(window_keys)
                    unknown = [key for key in window_keys
                               if key not in decided_rows]
                    if unknown:
                        raise session_mod.ArbitrationSessionItemNotFound(
                            "部分键不在本会话中。",
                            params={"zotero_key": unknown[0]})
                not_ready = [key for key in finish_keys if key not in ready]
                if not_ready:
                    raise _TeamArbitrationHttp(
                        409, "team_arbitration_key_not_ready",
                        "team.arbitration_key_not_ready",
                        "部分键当前不在就绪集（全员完成分歧+上游资格）中，"
                        "请刷新后重发。",
                        params={"stale_keys": sorted(not_ready),
                                "reasons": {key: snapshot["blocked"].get(
                                    key, "not_conflict")
                                    for key in sorted(not_ready)}})
                if not finish_keys:
                    raise _TeamArbitrationHttp(
                        409, "team_arbitration_finish_empty",
                        "team.arbitration_finish_empty",
                        "没有既已决定又仍就绪的键可提交（空集拒绝）。")
                undecided = [key for key in finish_keys
                             if decided_rows[key]["status"] == "pending"]
                if undecided:
                    raise session_mod.ArbitrationSessionIncomplete(
                        "仍有未裁决键混入 finish 请求。",
                        params={"undecided": undecided})

                open_payload = session_mod.open_team_session_on(
                    inputs.target_conn,
                    task_id=inputs.plan.binding.task_id,
                    task_instance_id=instance, stage=stage, round_id=None,
                    actor_user_id=user_id, item_keys=sorted(ready),
                    input_proofs=ready)
                stored_versions = {item["zotero_key"]: item["key_version"]
                                   for item in open_payload["items"]}
                if expected_key_versions is not None:
                    expected = dict(expected_key_versions)
                else:
                    expected = {key: stored_versions.get(key, "")
                                for key in finish_keys}

                # 工件 1+2：generic record + attestation（P05 attested append，
                # 同一借用事务；merged 只含本次 finish 键的 conflict 行）。
                merged = _merged_frame(finish_keys, ready, required)
                resolutions = [
                    {"zotero_key": key,
                     "decision": decided_rows[key]["decision"],
                     "rationale": _decided_reason_on(
                         inputs.target_conn, session_id, key)}
                    for key in finish_keys]
                attestation_proof = {
                    key: ready[key]["attestation"] for key in finish_keys}
                attested = append_decision_arbitration_attested(
                    inputs.target_conn, stage=stage, merged=merged,
                    resolutions=resolutions, arbitrator_id=user_id,
                    attestation_meta={
                        "task_id": inputs.plan.binding.task_id,
                        "round": None,
                        "required_names": [required[uid]
                                           for uid in sorted(required)],
                        "arbitrator_user_id": user_id,
                        "arbitrator_role": "reconciler",
                        "input_proof": attestation_proof,
                    })
                record_id = int(attested["record_id"])
                attestation_id = int(attested["attestation_id"])
                attested_at = attested["attestation"]["attested_at"]

                # 工件 3：F1 adjudicated seal（每键一枚；sealed_at=attested_at）。
                sealed_summary = []
                voided_summary: list = []
                for key in finish_keys:
                    payload_seal = _adjudicated_seal_payload(
                        inputs=inputs, stage=stage, key=key,
                        ready_entry=ready[key], required=required,
                        roster=roster, required_uids=required_uids,
                        resolutions=resolutions, record_id=record_id,
                        attestation_id=attestation_id, attested_at=attested_at,
                        attestation=attested, request_id=request_id,
                        request_sha256=request_sha256,
                        opinion_rows=snapshot["votes"][stage + ":" + key],
                        arbitrator_user_id=user_id)
                    # 公共柜里这张文献要是只有一张按当前档位不够数的意见一致记录，
                    # 它挡着裁决记录：作废它，裁决记录顶上（证据进回执）。挡着的
                    # 是够数的记录或另一张裁决记录时照旧冲突，不在这里处理。
                    record, voided_here = write_settling_record(
                        inputs.target_conn, payload_seal, origin="collab",
                        rule=settled_rule_of(inputs.ctx.info), actor_uid=user_id)
                    if record is None:
                        record = append_seal_on(inputs.target_conn, payload_seal,
                                                origin="collab")
                    voided_summary.extend(voided_here)
                    sealed_summary.append({
                        "kind": "adjudicated", "trigger": "arbitration",
                        "stage": stage, "item_key": key,
                        "seal_id": record["seal_id"],
                    })

                # 工件 4：session finished_keys/状态（同事务）。
                finish_payload = session_mod.finish_team_keys_on(
                    inputs.target_conn, task_instance_id=instance,
                    stage=stage, actor_user_id=user_id, session_id=session_id,
                    item_keys=finish_keys, expected_key_versions=expected,
                    record_id=record_id, attestation_id=attestation_id)

                # 首提交业务载荷（D2：回执 writer 与重放 result 同此对象）。
                result_payload_body = {
                    "session_id": session_id, "stage": stage,
                    "finished_keys": list(finish_keys),
                    "pending_keys": finish_payload["pending_keys"],
                    "record_id": record_id,
                    "attestation_id": attestation_id,
                    "session": finish_payload,
                }

                # 工件 5：receipt（同事务收尾）。
                receipt = append_receipt_on(inputs.target_conn, {
                    "schema": "team_flow_receipt.v1",
                    "task_instance_id": instance,
                    "actor_user_id": user_id,
                    "operation": op_key,
                    "request_id": request_id,
                    "request_sha256": request_sha256,
                    "result": {
                        "request_id": request_id, "operation": op_key,
                        "item_keys": list(finish_keys),
                        # D2：writer=完整业务载荷（含 pending_keys）——
                        # 幂等重放与首提交逐字段同形。
                        "writer": result_payload_body,
                        "seals": sealed_summary,
                    },
                    "internal_evidence": with_void_evidence({
                        "target_kind": "collab", "idempotent": False},
                        voided_summary),
                    "recorded_at": _utc_now_iso(),
                    "source_registration_id": None, "source_generation": None,
                })
                payload = {
                    "outcome": "committed", "idempotent": False,
                    "request_id": request_id,
                    "result": result_payload_body,
                    "receipt": receipt,
                    "seals": tuple(sealed_summary),
                }
            body_completed = True
    except BaseException as exc:  # noqa: BLE001 - body 成功+退出失败=unknown
        if body_completed:
            cleanup = (window_inputs.cleanup_errors
                       if window_inputs is not None else ())
            return _unknown_outcome(request_id, exc, cleanup)
        raise
    cleanup = window_inputs.cleanup_errors if window_inputs is not None else ()
    payload["cleanup_errors"] = tuple(cleanup)
    return payload


# ===========================================================================
# 页面裁决补签（2.1.7）：页面上的结论走同一条逐条签核出口
# ===========================================================================
#
# - 页面会话（legacy ``arbitration_session``）只是裁决员的工作区。归档与保存
#   时由这里把“已裁决、尚未生效”的条目送进上面的逐条协调函数：写窗口一 =
#   open + decide（窗口内核对页面看到的票面），写窗口二 = 未改动的
#   ``run_team_arbitration_finish``（签核记录 + 完成见证 + 回执一次提交）。
#   两个窗口之间不持锁；其间票面若变，提交整体拒绝，已写入的结论留在逐条
#   会话里等下次续做，不会出现“签了一半”的条目。
# - 补签出错不阻塞归档/保存：错误进 ``workflow.error``，下次打开裁决页重试；
#   只有“条目已被别人生效且结论不同”上抛 409。
# - 团队依赖（是否团队任务、流程运行时）跟着 app 实例走，存在
#   ``app.state.team_arbitration_page``，由 ``register_team_arbitration_routes``
#   写入（legacy 路由注册时拿不到它们）。不放模块级全局：同一进程里再加载
#   一份后端时，全局会被后加载的那份覆盖，先加载的 app 就用到了别人的函数。


class _SealOutcomeUnknown(RuntimeError):
    """补签的提交窗口返回 unknown：按“尚未生效、下次重试”处理。"""


def _page_team(app, info):
    """团队任务返回这个 app 的页面补签依赖；个人任务（或未注册 team 路由）为 None。"""
    team = getattr(app.state, "team_arbitration_page", None)
    if team is None or not team["is_team_task"](info):
        return None
    return team


def _sealed_items_ro(store, stage: str) -> dict[str, dict[str, str]]:
    """本阶段已有“裁决”完成见证的条目 -> 生效结论与理由（只读）。

    任务未登记团队流程、协作库里还没有完成见证表时返回空。
    """
    from coscreen.team_terminal_facts import TerminalFactsUnavailable, list_seals_on

    instance = _instance_id_ro(store)
    if not instance:
        return {}
    try:
        conn = _ro_collab(store)
    except sqlite3.Error:
        return {}
    try:
        seals = list_seals_on(conn, task_instance_id=instance, stage=stage)
    except (TerminalFactsUnavailable, sqlite3.Error, ValueError):
        return {}
    finally:
        conn.close()
    effective: dict[str, dict[str, str]] = {}
    for seal in seals:
        payload = seal.get("payload") or {}
        if payload.get("kind") == "adjudicated" and payload.get("final_decision"):
            effective[str(payload.get("item_key"))] = {
                "decision": str(payload["final_decision"]),
                "reason": str((payload.get("arbitration") or {}).get("rationale") or ""),
            }
    return effective


def _role_state_ro(store, task_id: str):
    from coscreen import task_collaboration as _collab

    conn = _ro_collab(store)
    try:
        return _collab.read_team_role_state_on(conn, task_id=task_id)
    finally:
        conn.close()


def team_flow_readiness_ro(store, task_id: str) -> dict:
    """「够不够裁决的前提」里流程这半边的只读检查。

    「暂未生效」给出 ``task_not_registered`` 等原因用的同一套判断：登记看
    任务实例绑定（没有 = 未登记），人数看配置完好的必需筛选成员。返回
    ``{"registered", "required_ok", "state_unavailable"}``；协作库暂时读不得
    时 ``state_unavailable`` 为真、人数记 0（检查接口只报告，不说「够」）。
    """
    if not _instance_id_ro(store):
        return {"registered": False, "required_ok": 0, "state_unavailable": False}
    try:
        state = _role_state_ro(store, task_id)
    except Exception:  # noqa: BLE001 - 协作库暂不可读，照「暂未生效」的口径
        return {"registered": True, "required_ok": 0, "state_unavailable": True}
    return {"registered": True,
            "required_ok": len(_required_member_entries(state)),
            "state_unavailable": False}


def _page_votes_differ(page_votes, opinions, required) -> bool:
    """页面看到的票面与写窗口内读到的票面是否不一致（同 votes_changed 口径）。

    只比必需筛选成员：团队流程只以他们的票为准，名册以外的人留下的票不在
    窗口的读取范围内，也不影响签核（否则那些票会被当成“票被删了”，条目
    永远生效不了）。两边的筛选员都换成库文件名再比。页面只带了结论时
    （合并仲裁页的服务器保存，``reason`` 为 None）只比结论。
    """
    if not page_votes:
        return False
    roster = {tasks_mod.slugify_screener(str(name)) for name in required.values()}
    shown = []
    for vote in page_votes:
        if not isinstance(vote, Mapping):
            continue
        name = tasks_mod.slugify_screener(str(vote.get("name")))
        if name in roster:
            shown.append({"name": name,
                          "decision": str(vote.get("decision") or ""),
                          "reason": None if vote.get("reason") is None else str(vote.get("reason"))})
    live = []
    for uid, name in required.items():
        entry = opinions.get(uid)
        if entry is None:
            entry = opinions.get(str(uid))
        entry = entry if isinstance(entry, Mapping) else {}
        live.append({"name": tasks_mod.slugify_screener(name),
                     "decision": entry.get("decision") or "",
                     "reason": entry.get("exclusion_reason") or ""})
    if any(vote["reason"] is None for vote in shown):
        for vote in shown + live:
            vote["reason"] = ""
    return session_mod.votes_changed(shown, live)


def _keys_outside_the_workflow(runtime, info, user, stage: str, keys) -> set[str]:
    """团队流程不跟踪的条目：重复记录、题录待复核、已不在任务里的记录。

    这些条目的裁决不可能在流程里生效，而写窗口遇到它们会整批拒绝，所以
    进窗口之前先排除。读不到时按“没有这样的条目”处理，由写窗口照常把关。
    """
    try:
        view = runtime.keyed_work_items(
            info.task_id, dict(user), _TEAM_OPERATION_STAGE[stage], keys)
    except Exception:  # noqa: BLE001 - 读不到就不排除
        return set()
    errors = view.get("item_errors") if isinstance(view, Mapping) else None
    return {str(key) for key, error in (errors or {}).items()
            if isinstance(error, Mapping) and error.get("reason") == "key_not_in_domain"}


def _not_ready_reasons(exc: Exception) -> dict[str, str] | None:
    """提交窗口“部分条目不再就绪”拒绝里的逐条原因；不是这种拒绝时为 None。"""
    detail = getattr(exc, "detail", None)
    if not (isinstance(detail, Mapping)
            and detail.get("error_code") == "team_arbitration_key_not_ready"):
        return None
    reasons = detail.get("params", {}).get("reasons")
    return dict(reasons) if isinstance(reasons, Mapping) else {}


def run_team_arbitration_seal(
    runtime, info, user, *, stage: str, decisions: Mapping[str, tuple[str, str]],
    page_votes: Mapping[str, Any] | None, request_id: str, request_sha256: str,
) -> dict:
    """把页面上已经做出的裁决批量送进逐条签核流程（两个先后进行的写窗口）。

    ``decided`` 形状为 ``{zotero_key: (decision, reason)}``。第一个窗口按逐条
    流程同一份就绪快照取“当前可签核”的条目，写入逐条会话并逐条裁决；页面
    看到的票面（``page_votes``）与窗口内读到的票面不一致的条目不签。第二个
    窗口由 :func:`run_team_arbitration_finish` 完成。

    返回 ``{"sealed": [...], "pending": {zotero_key: reason}}``。团队流程不
    跟踪的条目（``not_in_workflow``）和窗口一之后不再可签核的条目（例如被
    别的裁决员先生效；原因取提交窗口给出的那条）记进 ``pending``，不上抛；
    :func:`seal_page_decisions` 会再对照生效结论判一次。其它出错原样上抛，
    由它决定是否阻塞归档。
    """
    from coscreen.team_flow_types import TeamOperation
    from custom_backend.team_flow_commit import _roster_and_required, _usernames
    from custom_backend.team_screening_write import retained_team_write_inputs

    user_id = int(user["user_id"])
    pending: dict[str, str] = {}
    outside = _keys_outside_the_workflow(runtime, info, user, stage, sorted(decisions))
    for key in sorted(outside):
        pending[key] = "not_in_workflow"
    decisions = {key: value for key, value in decisions.items() if key not in outside}
    if not decisions:
        return {"sealed": [], "pending": pending}
    # 与单条裁决同一做法：建表在窗口之外（幂等）。
    session_mod.prepare_team_session_storage(str(_store_path_of(info)))
    versions: dict[str, str] = {}
    sealable: list[str] = []
    with retained_team_write_inputs(
            runtime, info, dict(user), target_kind="collab",
            operation=TeamOperation(name=_TEAM_OPERATION_NAME,
                                    stage=_TEAM_OPERATION_STAGE[stage]),
            item_keys=sorted(decisions)) as inputs:
        state = inputs.scope.role_state()
        _require_reconciler_entry(state, user_id)
        usernames = _usernames(inputs)
        _roster, required_uids = _roster_and_required(inputs)
        required = {uid: usernames.get(uid, "") for uid in required_uids}
        instance = inputs.plan.binding.task_instance_id
        snapshot = _enumerate_ready_snapshot(
            _window_member_connections(inputs, required), required, inputs.collab_conn,
            stage=stage, task_instance_id=instance,
            rule=settled_rule_of(inputs.ctx.info))
        ready, blocked = snapshot["ready"], snapshot["blocked"]
        for key in sorted(decisions):
            if key not in ready:
                pending[key] = blocked.get(key, "not_conflict")
            elif _page_votes_differ((page_votes or {}).get(key), ready[key]["opinions"],
                                    required):
                pending[key] = "votes_changed"
            else:
                sealable.append(key)
        if sealable:
            # 会话按整个就绪集打开（与单条裁决、提交相同）：只传要签的条目会
            # 把这位裁决员其它还没提交的结论从会话里清掉。
            opened = session_mod.open_team_session_on(
                inputs.target_conn,
                task_id=inputs.plan.binding.task_id,
                task_instance_id=instance, stage=stage, round_id=None,
                actor_user_id=user_id, item_keys=sorted(ready),
                input_proofs=ready)
            current = {item["zotero_key"]: item["key_version"] for item in opened["items"]}
            for key in sealable:
                decision, reason = decisions[key]
                versions[key] = session_mod.decide_team_item_on(
                    inputs.target_conn, task_instance_id=instance, stage=stage,
                    actor_user_id=user_id, session_id=opened["session_id"],
                    item_key=key, decision=decision, reason=reason,
                    expected_key_version=current[key])["key_version"]
    if not sealable:
        return {"sealed": [], "pending": pending}
    try:
        outcome = run_team_arbitration_finish(
            runtime, info, user, stage=stage, item_keys=sealable,
            expected_key_versions=versions, request_id=request_id,
            request_sha256=request_sha256)
    except Exception as exc:  # noqa: BLE001 - 只接“部分条目不再就绪”，其余上抛
        reasons = _not_ready_reasons(exc)
        if reasons is None:
            raise
        # 提交是整批全成或全不成：窗口一之后不再可签核的条目（例如被别的
        # 裁决员先生效）会连累整批，这里逐条记下原因，交给调用方按原因处理。
        for key in sealable:
            pending[key] = reasons.get(key, "not_ready")
        return {"sealed": [], "pending": pending}
    if outcome.get("outcome") != "committed":
        raise _SealOutcomeUnknown("the sealing commit could not be confirmed")
    finished = list(outcome["result"]["finished_keys"])
    for key in sealable:
        if key not in finished:
            pending[key] = "not_ready"
    return {"sealed": finished, "pending": pending}


def _seal_error_code(exc: Exception) -> str:
    """补签出错的归类代码（只给页面提示用，不含任何票面）。"""
    if isinstance(exc, _SealOutcomeUnknown):
        return "team_flow_unknown_outcome"
    detail = getattr(exc, "detail", None)
    if not (isinstance(detail, Mapping) and detail.get("error_code")):
        try:
            mapped = _team_http_for(
                exc, str(exc), lambda message, status=503: HTTPException(status, str(message)))
        except Exception:  # noqa: BLE001 - 归类失败也不能阻塞归档
            return "seal_failed"
        detail = getattr(mapped, "detail", None)
    code = detail.get("error_code") if isinstance(detail, Mapping) else None
    return str(code) if code else "seal_failed"


def _finalized_conflict(keys) -> _TeamArbitrationHttp:
    return _TeamArbitrationHttp(
        409, "arbitration_item_finalized", "team.arbitration_item_finalized",
        "该条目的仲裁已生效，不能改判。", params={"zotero_keys": sorted(keys)})


#: 就绪检查的结论里不用裁决员再处理的几种：已生效（另有归并）、已不再是
#: 冲突、团队流程不跟踪的条目（重复记录、题录待复核、已不在任务里）。
_NOT_PENDING = frozenset({"already_final", "no_conflict", "not_conflict", "not_in_workflow"})


def _pending_groups(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    """暂未生效的条目按原因分组，每组带条目键；原因就是 ``pending`` 里的原因代码。

    ``unavailable`` 这一组另带报告里的 ``unavailable`` 代码（``code``），其余组的
    ``code`` 为空。组按原因代码排序，组内的条目键也排好序。各组条目数之和等于
    ``pending`` 的条数。
    """
    grouped: dict[str, list[str]] = {}
    for key, reason in (report.get("pending") or {}).items():
        grouped.setdefault(str(reason), []).append(str(key))
    code = report.get("unavailable")
    return [
        {"reason": reason,
         "code": str(code) if reason == "unavailable" and code else None,
         "keys": sorted(keys)}
        for reason, keys in sorted(grouped.items())
    ]


def _with_pending_groups(report: dict) -> dict:
    """开关打开时给补签报告加上 ``pending_groups``；``pending`` 原样保留。"""
    if session_mod.list_detail_on():
        report["pending_groups"] = _pending_groups(report)
    return report


def seal_page_decisions(runtime, info, user, *, stage, store, decided, sealed,
                        page_votes=None) -> dict:
    """把页面上已做出的裁决补签进团队流程；只有与已生效结论冲突才抛错。

    ``decided``：``{zotero_key: (decision, reason)}``；``sealed``：调用前已经
    生效的条目 ``{zotero_key: {"decision", "reason"}}``。返回
    ``{"sealed": [...], "pending": {zotero_key: reason}, "error": code,
    "unavailable": code}``。

    - 条目已被别的裁决员生效且结论不同：抛 409 ``arbitration_item_finalized``；
      结论相同视为已生效。
    - 前置条件不满足（团队流程未登记、必需筛选成员不足两人、当前账号不是
      仲裁员）记 ``unavailable``；其它出错记 ``error``。两者都不上抛，调用方
      照常归档，下次打开裁决页时重试。

    开关 ``ARBITRATION_PAGE_LIST_DATA`` 打开时多一个 ``pending_groups``：
    ``pending`` 按原因分组，每组 ``{"reason", "code", "keys"}``（见
    :func:`_pending_groups`），页脚的条数仍从 ``pending`` 数出来。
    """
    return _with_pending_groups(_seal_page_decisions(
        runtime, info, user, stage=stage, store=store, decided=decided,
        sealed=sealed, page_votes=page_votes))


def _seal_page_decisions(runtime, info, user, *, stage, store, decided, sealed,
                         page_votes=None) -> dict:
    from custom_backend.workspace_undo_api import member_request_fingerprint

    user_id = int(user["user_id"])
    report = _workflow_report()
    to_seal: dict[str, tuple[str, str]] = {}
    conflicting: list[str] = []
    for key, decision in sorted(decided.items()):
        effective = sealed.get(key)
        if effective is None:
            to_seal[key] = decision
        elif effective.get("decision") == decision[0]:
            report["sealed"].append(key)
        else:
            conflicting.append(key)
    if conflicting:
        raise _finalized_conflict(conflicting)
    if not to_seal:
        return report
    # 前置条件不满足时这些条目也还没生效：列进 pending，页脚才会提示。
    deferred = {key: "unavailable" for key in sorted(to_seal)}
    try:
        if not _instance_id_ro(store):
            report["unavailable"] = "task_not_registered"
            report["pending"] = deferred
            return report
        state = _role_state_ro(store, info.task_id)
        _require_reconciler_entry(state, user_id)
        _required_members(state)
    except _TeamArbitrationHttp as exc:
        report["unavailable"] = str(exc.detail.get("error_code"))
        report["pending"] = deferred
        return report
    except Exception:  # noqa: BLE001 - 协作库暂不可读
        report["unavailable"] = "team_arbitration_state_unavailable"
        report["pending"] = deferred
        return report
    request_id, request_sha256 = member_request_fingerprint(None, {
        "task_id": info.task_id, "stage": stage,
        "route": "team-arbitration-page-seal", "item_keys": sorted(to_seal)})
    try:
        result = run_team_arbitration_seal(
            runtime, info, user, stage=stage, decisions=to_seal,
            page_votes={key: (page_votes or {}).get(key) for key in to_seal},
            request_id=request_id, request_sha256=request_sha256)
    except Exception as exc:  # noqa: BLE001 - 补签出错不阻塞归档
        report["error"] = _seal_error_code(exc)
        report["pending"] = {key: "not_sealed" for key in sorted(to_seal)}
        logger.warning(
            "page arbitration sealing deferred: task=%s stage=%s actor=%s items=%s: %r",
            info.task_id, stage, user_id, sorted(to_seal), exc)
    else:
        # 已被别人生效的、已不再是冲突的、团队流程不跟踪的条目，都不用裁决员再处理。
        report["pending"] = {key: reason for key, reason in result["pending"].items()
                             if reason not in _NOT_PENDING}
        report["sealed"] = sorted(report["sealed"] + list(result["sealed"]))
    _align_with_seals(report, to_seal, store, stage)
    return report


def _align_with_seals(report: dict, to_seal, store, stage: str) -> None:
    """对照此刻的生效结论收尾。

    读完成见证到提交之间，别的裁决员可能把同一条目生效了；提交窗口对这种
    条目的拒绝原因并不固定，所以不看原因，直接对照现在的生效结论：结论
    相同算已生效，结论不同则拒绝归档，不留与流程相反的记录。
    """
    effective = _sealed_items_ro(store, stage)
    elsewhere = [key for key in sorted(to_seal) if key in effective]
    clash = [key for key in elsewhere
             if effective[key].get("decision") != to_seal[key][0]]
    if clash:
        raise _finalized_conflict(clash)
    for key in elsewhere:
        report["pending"].pop(key, None)
    report["sealed"] = sorted(set(report["sealed"]) | set(elsewhere))


def _workflow_report() -> dict:
    return {"sealed": [], "pending": {}, "error": None, "unavailable": None}


def seal_archived_items(runtime, info, user, *, stage, store, sealed, decided,
                        db_files=()) -> dict:
    """打开裁决页时的补签：只处理归档过、还没生效、现在仍是冲突的条目。

    ``decided`` 是本裁决员在该阶段已裁决的条目（``decided_items`` 的形状）。
    还没归档的裁决仍然可以改判，这里不签；成员后来投成一致的条目不再需要
    裁决，也不签、不提示。没有待补签的条目时直接返回，不做就绪检查。补签
    出错同样只写进返回值，不影响页面打开。返回值与 :func:`seal_page_decisions`
    同形（开关打开时带 ``pending_groups``）。
    """
    return _with_pending_groups(_seal_archived_items(
        runtime, info, user, stage=stage, store=store, sealed=sealed,
        decided=decided, db_files=db_files))


def _seal_archived_items(runtime, info, user, *, stage, store, sealed, decided,
                         db_files=()) -> dict:
    try:
        archived = decision_arbitration_rows(
            store, stage, arbitrator_id=str(user["user_id"]))
    except Exception as exc:  # noqa: BLE001 - 补签出错不影响页面打开
        logger.warning("page arbitration archive lookup failed: task=%s stage=%s: %r",
                       info.task_id, stage, exc)
        report = _workflow_report()
        report["error"] = "seal_failed"
        # 读不到归档记录，分不出哪些已经归档：把还没生效的已裁决条目都列为
        # 待处理，页脚才会提示（宁多勿漏）。
        report["pending"] = {key: "not_sealed" for key in sorted(decided) if key not in sealed}
        return report
    to_seal = {key: (item["decision"], item["reason"])
               for key, item in decided.items()
               if key not in sealed
               and (archived.get(key) or {}).get("arbitration_status") == "adjudicated"}
    if not to_seal:
        return _workflow_report()
    try:
        still_conflicts = session_mod.conflict_keys(db_files, stage)
    except Exception as exc:  # noqa: BLE001 - 成员库暂不可读：下次打开再试
        logger.warning("page arbitration conflict lookup failed: task=%s stage=%s: %r",
                       info.task_id, stage, exc)
        report = _workflow_report()
        report["error"] = _seal_error_code(exc)
        report["pending"] = {key: "not_sealed" for key in sorted(to_seal)}
        return report
    to_seal = {key: value for key, value in to_seal.items() if key in still_conflicts}
    if not to_seal:
        return _workflow_report()
    return seal_page_decisions(
        runtime, info, user, stage=stage, store=store, decided=to_seal, sealed=sealed,
        page_votes={key: item["votes"] for key, item in decided.items() if key in to_seal})


def _mark_finalized(payload: dict, keys) -> None:
    """队列里已生效的条目标上 finalized（只有标记，不含任何票面）。"""
    for item in payload.get("items") or []:
        if item.get("status") == "decided" and str(item.get("zotero_key")) in keys:
            item["finalized"] = True


def seal_saved_arbitration(app, info, user, *, stage: str, store, merged, resolutions,
                           votes_seen=None):
    """合并仲裁页保存时的补签；调用方先补签、后写这一页自己的记录。

    ``app`` 是处理这次保存的应用实例：补签要用的团队依赖跟着它走。
    ``votes_seen`` 是页面渲染每一条时看到的票面，服务器来源保存时随请求
    带上：``{zotero_key: {筛选员: 结论}}``，每一票也可以写成
    ``{decision, reason}``（合并仲裁页只显示结论，所以只比结论）。空字符串
    表示页面画出时这位筛选员还没有票；读不出结论的一票按“票面变了”处理。
    没有带或形状不对时（CSV 上传）``merged`` 就是裁决员看到的表。个人任务
    返回 None。
    """
    team = _page_team(app, info)
    if team is None:
        return None
    from coscreen.screening_arbitration import (
        resolve_decision_conflicts,
        validate_arbitration_decision,
    )

    # 与写记录同一套校验先走一遍：结论不合法时什么都不会生效。
    resolve_decision_conflicts(merged, list(resolutions))
    decided = {
        str(item["zotero_key"]): validate_arbitration_decision(
            item.get("decision"), item.get("rationale", ""),
            zotero_key=str(item["zotero_key"]))
        for item in resolutions}
    names = [column[len("decision_"):] for column in merged.columns
             if column.startswith("decision_")]

    def cell(value) -> str:
        return "" if value is None or value != value else str(value)

    # 空字符串是“页面画出时这位筛选员还没有票”，不算变化。读不出结论的一票
    # （对象里没有可用的 decision，或值不是字符串）则带着下面这段文字参加比较：
    # 实时票不可能是这个值，这一条只会被判成“票面变了”，不会悄悄退出比较。
    unreadable = "\x00"

    def vote_seen(name, value) -> dict:
        if isinstance(value, Mapping):
            decision = cell(value.get("decision")) or unreadable
            reason = value.get("reason")
            return {"name": str(name), "decision": decision,
                    "reason": None if reason is None else cell(reason)}
        if isinstance(value, str):
            return {"name": str(name), "decision": value, "reason": None}
        return {"name": str(name), "decision": unreadable, "reason": None}

    keys = merged["zotero_key"].astype(str)
    shown_votes = votes_seen if isinstance(votes_seen, Mapping) else {}
    page_votes: dict[str, list] = {}
    for key in decided:
        shown = shown_votes.get(key)
        if isinstance(shown, Mapping):
            page_votes[key] = [vote_seen(name, value) for name, value in shown.items()]
            continue
        rows = merged[keys == key]
        if not rows.empty:
            row = rows.iloc[0]
            page_votes[key] = [{"name": name, "decision": cell(row.get(f"decision_{name}")),
                                "reason": cell(row.get(f"exclusion_reason_{name}"))}
                               for name in names]
    return seal_page_decisions(
        team["runtime_getter"](info), info, user, stage=stage, store=store,
        decided=decided, sealed=_sealed_items_ro(store, stage),
        page_votes=page_votes or None)


class TeamDecideIn(BaseModel):
    stage: Literal["stage1", "stage2"]
    zotero_key: str = Field(min_length=1, max_length=300)
    decision: str | None = Field(default="")
    reason: str | None = Field(default=None, max_length=100_000)
    expected_key_version: str = Field(min_length=0, max_length=128)


class TeamFinishIn(BaseModel):
    stage: Literal["stage1", "stage2"]
    item_keys: list[str] | None = Field(default=None)
    expected_key_versions: dict[str, str] | None = Field(default=None)


class TeamCorrectionIn(BaseModel):
    """更正一条已生效裁决的请求体。

    ``decision`` 故意不加 Literal：纳入 / 排除之外的值要回稳定的 400
    （``adjudication_correction_decision_invalid``），不是 FastAPI 的 422
    （与单条裁决请求体同口径）。``reason`` 必填（去掉首尾空白后不能是
    空），长度上限与仲裁说明相同。``version`` 是清点时拿到的版本号。
    """

    stage: Literal["stage1", "stage2"]
    zotero_key: str = Field(min_length=1, max_length=300)
    decision: str = Field(default="")
    reason: str | None = Field(default=None, max_length=4000)
    version: str = Field(default="", max_length=128)


def register_team_arbitration_routes(
    app,
    require_user,
    task_lookup,
    collaboration_store,
    is_team_task,
    bad,
    unavailable_message,
    runtime_getter=None,
    username_of=None,
) -> None:
    """注册 team 逐条仲裁端点（P19；独立守卫；不动 legacy 注册）。

    ``username_of(uid)`` 由宿主注入（accounts/users.db 只读解析）——
    active_screening_roster/role_state 均不带 username（调用方 enrich 契约），
    成员库路径 ``<slug(username)>.db`` 依赖它解析。"""
    from custom_backend.workspace_undo_api import member_request_fingerprint
    _STORE_PATH_RESOLVER["collaboration_store"] = collaboration_store
    # 页面会话（legacy 路由）归档时的补签要用这几样依赖；legacy 路由注册在
    # 先、拿不到它们，所以在这里补上。跟着这个 app 走，不放模块级全局：
    # 同一进程里再加载一份后端时，各用各的（见 _page_team）。
    app.state.team_arbitration_page = {
        "is_team_task": is_team_task,
        "runtime_getter": runtime_getter or (lambda _info: app.state.review_workflow)}

    def _context(task_id: str, user: dict):
        info = task_lookup(task_id)
        if not is_team_task(info):
            raise bad("团队逐条仲裁仅对 team 任务开放。", 404)
        return info

    def _runtime(info):
        return (runtime_getter or (lambda _info: app.state.review_workflow))(info)

    def _authorized_ro(info, user):
        from coscreen import task_collaboration as _collab
        store = collaboration_store(info)
        conn = _ro_collab(store)
        try:
            state = _collab.read_team_role_state_on(conn, task_id=info.task_id)
        finally:
            conn.close()
        _require_reconciler_entry(state, int(user["user_id"]))
        roster = _collab.active_screening_roster(store, task_id=info.task_id) or []
        by_uid = {int(entry.get("user_id") or 0): entry for entry in roster}
        required = {}
        for entry in _required_members(state):
            uid = int(entry["user_id"])
            name = ""
            if username_of is not None:
                try:
                    name = str(username_of(uid) or "")
                except Exception:  # noqa: BLE001 - 账号解析失败＝缺席
                    name = ""
            if not name:
                name = str((by_uid.get(uid) or {}).get("username")
                           or entry.get("username") or "")
            required[uid] = name or str(uid)
        return required

    @app.get(_TEAM_BASE + "/session")
    def get_team_arbitration_session(
        task_id: str,
        stage: Literal["stage1", "stage2"] = "stage1",
        user: dict = Depends(require_user),
    ) -> dict:
        """只读 ready preview：per-key 版本 + finished/pending；不隐式 open。"""
        from contextlib import closing as _closing
        info = _context(task_id, user)
        store = collaboration_store(info)
        required = _authorized_ro(info, user)
        instance = _instance_id_ro(store)
        conns, close_all = _ro_member_connections(info.dir, required)
        try:
            collab_ro = _ro_collab(store)
            try:
                snapshot = _enumerate_ready_snapshot(
                    conns, required, collab_ro,
                    stage=stage, task_instance_id=instance,
                    rule=settled_rule_of(info))
                overview = session_mod.team_session_overview_on(
                    collab_ro, task_instance_id=instance, stage=stage,
                    actor_user_id=int(user["user_id"]))
            finally:
                collab_ro.close()
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - 只读路径统一映射
            close_all()
            raise _team_http_for(exc, unavailable_message, bad) from exc
        close_all()
        ready = snapshot["ready"]
        blocked = snapshot["blocked"]
        decided_status = {item["zotero_key"]: item["status"]
                          for item in (overview or {}).get("items", [])}
        keys: dict = {}
        for key in sorted(set(ready) | set(blocked)):
            if key in ready:
                revision = 0
                if overview is not None \
                        and decided_status.get(key) == "decided":
                    revision = _stored_revision(
                        store, overview["session_id"], key)
                keys[key] = {
                    "ready": True,
                    "status": decided_status.get(key, "pending"),
                    "key_version": session_mod.team_key_version(
                        task_id=info.task_id, task_instance_id=instance,
                        stage=stage, item_key=key,
                        actor_user_id=int(user["user_id"]),
                        proof_entry=ready[key],
                        decision_revision=revision, finished=False),
                }
            else:
                keys[key] = {"ready": False, "reason": blocked[key]}
        return {
            "task_id": info.task_id,
            "stage": stage,
            "session_id": (overview or {}).get("session_id"),
            "status": (overview or {}).get("status"),
            "ready_keys": sorted(ready),
            "blocked": {key: blocked[key] for key in sorted(blocked)},
            "finished_keys": (overview or {}).get("finished_keys", []),
            "pending_keys": (overview or {}).get("pending_keys", []),
            "keys": keys,
        }

    @app.post(_TEAM_BASE + "/session/item")
    def decide_team_arbitration_item(
        task_id: str,
        body: TeamDecideIn,
        x_request_id: str | None = Header(default=None, max_length=128),
        user: dict = Depends(require_user),
    ) -> dict:
        """首次合法 decide POST 在同次 collab 事务 open 后 decide。"""
        info = _context(task_id, user)
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "stage": body.stage,
                           "route": "team-arbitration-decide",
                           "zotero_key": body.zotero_key,
                           "decision": body.decision, "reason": body.reason,
                           "expected_key_version": body.expected_key_version})
        try:
            outcome = run_team_arbitration_decide(
                _runtime(info), info, user, stage=body.stage,
                item_key=body.zotero_key, decision=body.decision,
                reason=body.reason,
                expected_key_version=body.expected_key_version,
                request_id=payload_id, request_sha256=payload_sha)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一结构化映射
            raise _team_http_for(exc, unavailable_message, bad) from exc
        if outcome.get("outcome") == "unknown":
            raise _TeamArbitrationHttp(
                409, "team_flow_unknown_outcome",
                "team.flow.unknown_outcome",
                "提交结果不可判定（commit 阶段故障）；请勿重放写请求，"
                "刷新会话状态后再继续。",
                params={"request_id": payload_id})
        return outcome["result"]

    @app.get(_TEAM_BASE + "/session/reveal")
    def get_team_arbitration_reveal(
        task_id: str,
        stage: Literal["stage1", "stage2"] = "stage1",
        zotero_key: str = Query(min_length=1, max_length=300),
        expected_key_version: str = Query(min_length=0, max_length=128),
        session_id: str | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        """reveal：只读；已裁决才返回该键结论+人票（只含本键，先判后示）。"""
        info = _context(task_id, user)
        store = collaboration_store(info)
        required = _authorized_ro(info, user)
        instance = _instance_id_ro(store)
        conns, close_all = _ro_member_connections(info.dir, required)
        try:
            collab_ro = _ro_collab(store)
            try:
                snapshot = _enumerate_ready_snapshot(
                    conns, required, collab_ro,
                    stage=stage, task_instance_id=instance,
                    rule=settled_rule_of(info))
                votes = snapshot["votes"].get(stage + ":" + zotero_key, {})
                if not session_id:
                    raise session_mod.ArbitrationSessionRevealNotReady(
                        "该文献尚未裁决，裁决后才能查看各筛选员的原始决定。",
                        params={"zotero_key": zotero_key})
                base = session_mod.reveal_team_item_on(
                    collab_ro, task_instance_id=instance, stage=stage,
                    actor_user_id=int(user["user_id"]),
                    session_id=session_id, item_key=zotero_key,
                    expected_key_version=expected_key_version)
            finally:
                collab_ro.close()
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - 只读路径同样统一映射
            close_all()
            raise _team_http_for(exc, unavailable_message, bad) from exc
        close_all()
        # 盲到底（包 E）：screeners 附件本身按条目状态条件携带理由——
        # reveal_team_item_on 已保证走到这里的键必然已决（item_decided
        # 恒真），此处再设一道载荷层闸：未决条目结构性缺席 reason。
        base["screeners"] = _team_screeners_payload(
            required, votes, item_decided=bool(base.get("decision")))
        return base

    @app.get(_TEAM_BASE + "/correction-inventory")
    def get_team_arbitration_correction_inventory(
        task_id: str,
        stage: Literal["stage1", "stage2"] = "stage1",
        zotero_key: str = Query(min_length=1, max_length=300),
        user: dict = Depends(require_user),
    ) -> dict:
        """更正已生效裁决的只读清点（第一步，不写任何东西）。

        对一条已生效的裁决回：原来谁、什么时候、怎么裁的；这篇文献在
        后面的阶段已经留下的数据逐类条数；现在有没有资格更正（没有的话
        原因代码，与 correction_permission 同一套）；版本号（更正时要带上，
        清点之后数据变了就更正被拒）。还没生效的条目一律 409 改判拒绝，
        任何返回不带出它的任何信息。开关关掉＝「不可用」（503，与下一步
        更正接口同一个错误码）。
        """
        from coscreen import runtime_switches as _switches
        from custom_backend import arbitration_correction as _correction
        if not _switches.ADJUDICATION_CORRECTION:
            raise _TeamArbitrationHttp(
                503, _correction.CORRECTION_SWITCH_ERROR_CODE,
                _correction.CORRECTION_SWITCH_MESSAGE_KEY,
                "更正已生效裁决的功能当前不可用。")
        info = _context(task_id, user)
        store = collaboration_store(info)
        from coscreen import task_collaboration as _collab
        conn = _ro_collab(store)
        try:
            state = _collab.read_team_role_state_on(
                conn, task_id=info.task_id)
        finally:
            conn.close()
        user_id = int(user["user_id"])
        participants = state.get("participants") or []
        # 只有本任务的现任裁决员能看（与裁决会话入口同一道门：不是裁决员的
        # 403，负责人不同时是裁决员也一样）。
        _require_reconciler_entry(state, user_id)
        roster = _collab.active_screening_roster(
            store, task_id=info.task_id) or []
        by_uid = {int(entry.get("user_id") or 0): entry for entry in roster}

        def _resolve_name(uid: int) -> str:
            """名字按现有角色显示规则：账号名 -> 名册名 -> 参与者名 -> 号。"""
            return _role_display_name(
                uid, username_of=username_of, roster=by_uid,
                participants=participants)

        instance = _instance_id_ro(store)
        try:
            found, history = _correction_inventory_ro(
                store, info, stage=stage, zotero_key=zotero_key,
                unavailable_message=unavailable_message, bad=bad)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - 只读路径统一映射
            raise _team_http_for(exc, unavailable_message, bad) from exc
        if found is None:
            # 先判后示：没有生效的裁决＝拒绝改用裁决会话，不带任何条目信息。
            raise _TeamArbitrationHttp(
                409, _correction.NOT_IN_EFFECT_ERROR_CODE,
                _correction.NOT_IN_EFFECT_MESSAGE_KEY,
                "这一条还没有生效的裁决，请在裁决会话里重新裁决。",
                params={"stage": stage, "zotero_key": zotero_key})
        seal = found["seal"]
        payload = seal.get("payload") or {}
        arbitration = (payload.get("arbitration")
                       if isinstance(payload, Mapping) else None) or {}
        origin_id = arbitration.get("arbitrator_user_id")
        verdict = _correction.correction_permission(
            seal=seal, user_id=user_id, role_state=state,
            resolve_name=_resolve_name)
        # 现在生效的这条是更正出来的：后面阶段的数据里，更正那一刻已经在的
        # 那些是「更正之前录的」（逐类、逐库条数，取自最后一条更正记录）。
        corrected = bool(history) and (
            (history[-1].get("in_effect") or {}).get("seal_id")
            == seal.get("seal_id"))
        recorded_before = {}
        if corrected:
            recorded_before = {
                row.get("table"): dict(row.get("libraries") or {})
                for row in (history[-1].get("recorded_before") or [])
                if isinstance(row, Mapping)}
        return {
            "task_id": info.task_id,
            "stage": stage,
            "zotero_key": zotero_key,
            "adjudication": {
                "decision": payload.get("final_decision"),
                "reason": arbitration.get("rationale") or "",
                "sealed_at": seal.get("sealed_at"),
                "arbitrator_user_id": origin_id,
                "arbitrator": (_resolve_name(int(origin_id))
                               if origin_id is not None else ""),
                "record_id": arbitration.get("record_id"),
                "seal_id": seal.get("seal_id"),
            },
            "downstream": [
                dict(row, before_correction=dict(
                    recorded_before.get(row.get("table"), {})))
                for row in found["downstream"]],
            "corrected": corrected,
            "corrections": [
                _correction_view(entry, _resolve_name) for entry in history],
            "can_correct": verdict,
            "version": found["version"],
        }

    @app.post(_TEAM_BASE + "/correction")
    def correct_team_arbitration(
        task_id: str,
        body: TeamCorrectionIn,
        x_request_id: str | None = Header(default=None, max_length=128),
        user: dict = Depends(require_user),
    ) -> dict:
        """更正一条已生效的裁决：追加一条更正记录，新结论生效。

        谁能更正与清点接口同一套（现任裁决员；谁生效的谁才能更正，那位
        已不是裁决员时任一位现任裁决员）。原裁决的完成记录让位、全文留在
        回执里（标成已被更正、指向这条更正记录）；新结论照「生效」现在的
        做法再走一遍。写不进去时整次不做、不留半截。

        先判后示：只对「已经生效」的条目；没生效的 409 提示改用裁决会话，
        任何返回不带出它的信息。清点之后数据变了（版本号对不上）409，
        页面重新清点。开关关掉＝「不可用」（503，与清点接口同一个错误码）。
        """
        from coscreen import task_collaboration as _collab
        from custom_backend import arbitration_correction as _correction
        info = _context(task_id, user)
        store = collaboration_store(info)
        user_id = int(user["user_id"])
        try:
            _correction.require_correction_switch()
            decision, reason = _correction.validate_correction_request(
                decision=body.decision, reason=body.reason)
            state = _role_state_ro(store, info.task_id)
            participants = state.get("participants") or []
            # 门与这个家族同一道：不是本任务现任裁决员的 403。
            _require_reconciler_entry(state, user_id)
            roster = _collab.active_screening_roster(
                store, task_id=info.task_id) or []
            by_uid = {int(entry.get("user_id") or 0): entry for entry in roster}

            def _resolve_name(uid: int) -> str:
                return _role_display_name(
                    uid, username_of=username_of, roster=by_uid,
                    participants=participants)

            found, _history = _correction_inventory_ro(
                store, info, stage=body.stage, zotero_key=body.zotero_key,
                unavailable_message=unavailable_message, bad=bad)
            if found is None:
                # 先判后示：没有生效的裁决＝拒绝、改用裁决会话，不带条目信息。
                raise _TeamArbitrationHttp(
                    409, _correction.NOT_IN_EFFECT_ERROR_CODE,
                    _correction.NOT_IN_EFFECT_MESSAGE_KEY,
                    "这一条还没有生效的裁决，请在裁决会话里重新裁决。",
                    params={"stage": body.stage, "zotero_key": body.zotero_key})
            verdict = _correction.correction_permission(
                seal=found["seal"], user_id=user_id, role_state=state,
                resolve_name=_resolve_name)
            if not verdict["allowed"]:
                raise _correction.permission_refusal(verdict)
            payload_id, payload_sha = member_request_fingerprint(
                x_request_id, {"task_id": info.task_id, "stage": body.stage,
                               "route": "team-arbitration-correction",
                               "zotero_key": body.zotero_key,
                               "decision": decision, "reason": reason,
                               "version": body.version})
            outcome = _correction.run_adjudication_correction(
                _runtime(info), info, user, stage=body.stage,
                item_key=body.zotero_key, decision=decision, reason=reason,
                version=body.version, request_id=payload_id,
                request_sha256=payload_sha, resolve_name=_resolve_name)
        except _correction.CorrectionRefused as exc:
            raise _TeamArbitrationHttp(
                exc.status, exc.code, exc.message_key, exc.message,
                exc.params) from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一结构化映射
            raise _team_http_for(exc, unavailable_message, bad) from exc
        if outcome.get("outcome") == "unknown":
            raise _TeamArbitrationHttp(
                409, "team_flow_unknown_outcome",
                "team.flow.unknown_outcome",
                "提交结果不可判定（commit 阶段故障）；请勿重放写请求，"
                "刷新会话状态后再继续。",
                params={"request_id": payload_id})
        response: dict = {
            "task_id": info.task_id,
            "stage": body.stage,
            "zotero_key": body.zotero_key,
            "idempotent": bool(outcome.get("idempotent")),
            "request_id": outcome["request_id"],
            "correction": _correction_view(outcome["correction"], _resolve_name),
            "in_effect": None,
            "downstream": [],
            "flow": _correction_flow(_runtime(info), info, user, body.zotero_key),
        }
        # 更正之后的样子：重新清点一遍（现在的生效状态、后面的数据）。
        try:
            found, _history = _correction_inventory_ro(
                store, info, stage=body.stage, zotero_key=body.zotero_key,
                unavailable_message=unavailable_message, bad=bad)
        except HTTPException:
            found = None
        if found is not None:
            payload = found["seal"].get("payload") or {}
            arbitration = payload.get("arbitration") or {}
            recorded = (outcome["correction"].get("recorded_before") or [])
            before = {row.get("table"): dict(row.get("libraries") or {})
                      for row in recorded}
            response["in_effect"] = {
                "decision": payload.get("final_decision"),
                "reason": arbitration.get("rationale") or "",
                "sealed_at": found["seal"].get("sealed_at"),
                "arbitrator_user_id": arbitration.get("arbitrator_user_id"),
                "arbitrator": _resolve_name(
                    int(arbitration.get("arbitrator_user_id") or 0)),
                "record_id": arbitration.get("record_id"),
                "seal_id": found["seal"].get("seal_id"),
            }
            response["downstream"] = [
                dict(row, before_correction=dict(
                    before.get(row.get("table"), {})))
                for row in found["downstream"]]
        return response

    @app.post(_TEAM_BASE + "/session/finish")
    def finish_team_arbitration_keys(
        task_id: str,
        body: TeamFinishIn,
        x_request_id: str | None = Header(default=None, max_length=128),
        user: dict = Depends(require_user),
    ) -> dict:
        """五工件（generic+attestation+F1+session+receipt）一次 collab commit。"""
        info = _context(task_id, user)
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "stage": body.stage,
                           "route": "team-arbitration-finish",
                           "item_keys": body.item_keys,
                           "expected_key_versions": body.expected_key_versions})
        try:
            outcome = run_team_arbitration_finish(
                _runtime(info), info, user, stage=body.stage,
                item_keys=body.item_keys,
                expected_key_versions=body.expected_key_versions,
                request_id=payload_id, request_sha256=payload_sha)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _team_http_for(exc, unavailable_message, bad) from exc
        if outcome.get("outcome") == "unknown":
            raise _TeamArbitrationHttp(
                409, "team_flow_unknown_outcome",
                "team.flow.unknown_outcome",
                "提交结果不可判定（commit 阶段故障）；请勿重放写请求，"
                "刷新会话状态后再继续。",
                params={"request_id": payload_id})
        return outcome["result"]
