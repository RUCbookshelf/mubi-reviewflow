"""检索质检 M1–M4 的 HTTP 接线（任务 3 / IRL-3）。

工厂函数 ``register_search_quality_routes`` 由 ``custom_backend/main.py`` 以一行
注册；路由前缀 ``T = /api/tasks/{task_id}/search-strategy/quality``。

M1 基准回测（T3-A）：基准集 / 回测运行 / 逐篇人工核 / 导出。
M2 候选词（T3-B）：``POST T/terms``。
M3 语法校验（T3-B）：``POST T/lint`` + ``GET T/capabilities`` 的方言能力位。
M4 PRESS 复核（T3-B）：``GET/POST T/press-reviews``、``GET/PUT
T/press-reviews/{review_id}``、``GET T/appendix-quality`` 明细导出。

存储/算法在 ``coscreen.search_quality``（M1/M2/M4）与
``coscreen.search_query_lint``（M3）；连接与 schema 版本在
``coscreen.search_strategy``（质检表随 ``SCHEMA_VERSION=2`` 追加）。权限口径
与 ``search_strategy_api`` **完全一致**（读=任务可见、写=属主；legacy 任务
server 模式 409 ``legacy_owner_unset``、desktop 放行），错误信封同为
``{error_code, message_key, params}``，前缀 ``search_quality.``。

PRESS 例外（D3-2）：属主与持 grant 的任务参与者都可以写**自己的**回执；
作者只能提交自查，同行回执必须由另一个 ``user_id`` 提交；参与者不得改策略
或他人回执。

只读纪律：GET 一律 ``ensure_library(readonly=True)``（不建库、不跑 DDL）；旧库
（v1，质检表不存在）返回空列表 + ``store_schema`` 标识，绝不 500。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from coscreen import search_quality as quality
from coscreen import search_query_lint as lint
from coscreen import search_strategy as core
from coscreen import task_collaboration
from coscreen.parsers import ParseError, parse_file
from custom_backend.security import (
    TEXT_EXTENSIONS,
    UploadRejected,
    check_extension,
    check_text_bytes,
)

__all__ = ["register_search_quality_routes"]

logger = logging.getLogger(__name__)

CONTRACT_VERSION = 1
#: 运行逐篇分页上限（设计 §7.3 limits.run_items_page）。
RUN_ITEMS_PAGE_MAX = 100

#: 质检导入文件最大字节（与既有任务上传限制同值：security.MAX_UPLOAD_BYTES）。
_QUALITY_MAX_BYTES = 100 * 1024 * 1024


class BenchmarkSetIn(BaseModel):
    name: str = Field(min_length=1, max_length=quality.MAX_SET_NAME)
    purpose: str = Field(default="term_development")
    items: list[dict[str, Any]] = Field(default_factory=list)
    note: str = ""


class BenchmarkSetUpdateIn(BaseModel):
    expected_revision: int | None = None
    name: str | None = None
    purpose: str | None = None
    items: list[dict[str, Any]] | None = None
    note: str | None = None


class RunItemUpdateIn(BaseModel):
    expected_revision: int | None = None
    match_state: str | None = None
    index_status: str | None = None
    evidence: dict[str, Any] | None = None
    note: str | None = None


class TermsIn(BaseModel):
    #: ``{benchmark_sets:[{set_id,revision}], article_keys:[], manual_terms:[]}``
    sources: dict[str, Any] | None = None
    language: str = "en"
    normalization: str = "nfkc_casefold_space"
    params: dict[str, Any] | None = None
    include_independent_validation: bool = False
    controlled_vocabulary: list[dict[str, Any]] | None = None
    missing_run_id: int | None = None


class LintIn(BaseModel):
    query: str = ""
    dialect: str = ""
    target_dialect: str | None = None


class PressReviewIn(BaseModel):
    strategy_id: int
    strategy_version: int | None = None
    snapshot_id: int | None = None
    mode: str


class PressCheckIn(BaseModel):
    dimension: str
    state: str | None = None
    locator: dict[str, Any] | None = None
    comment: str | None = None
    response: str | None = None


class PressUpdateIn(BaseModel):
    expected_revision: int | None = None
    checks: list[PressCheckIn] = Field(default_factory=list)
    submit: bool = False


def register_search_quality_routes(
    app: Any,
    require_user: Callable[..., dict],
    task_lookup: Callable[[str], Any],
    task_visible: Callable[[Any, dict], bool] | None = None,
    server_mode: Callable[[], bool] | None = None,
) -> None:
    """在 ``app`` 上注册检索质检端点（main.py 注册区一行调用）。"""

    def _error(status: int, code: str, params: dict | None = None) -> HTTPException:
        return HTTPException(status, {
            "error_code": code,
            "message_key": "search_quality." + code,
            "params": params or {},
        })

    # ---- 任务/权限（与 search_strategy_api 同口径，勿分叉）----------------
    def _read_info(task_id: str, user: dict):
        info = task_lookup(task_id)
        if task_visible is not None and not task_visible(info, user):
            raise _error(403, "task_forbidden")
        return info

    def _is_manage(info: Any, user: dict) -> bool:
        owner = task_collaboration.get_owner(
            task_collaboration.shared_store_path(info.dir), task_id=info.task_id)
        if owner is None:
            return not (server_mode() if server_mode is not None else False)
        return owner["owner_user_id"] == user["user_id"]

    def _write_info(task_id: str, user: dict):
        info = _read_info(task_id, user)
        owner = task_collaboration.get_owner(
            task_collaboration.shared_store_path(info.dir), task_id=info.task_id)
        if owner is None:
            if server_mode is not None and server_mode():
                raise _error(409, "legacy_owner_unset")
            return info
        if owner["owner_user_id"] != user["user_id"]:
            raise _error(403, "write_forbidden")
        return info

    # ---- 存储 -----------------------------------------------------------
    def _library(task_id: str, user: dict, *, write: bool = False,
                 participant_write: bool = False):
        """打开策略库。

        ``write=True`` = 属主写；``participant_write=True`` = 属主或持 grant 的
        任务参与者写（仅 PRESS 回执，D3-2；参与者只能写**自己的**回执，
        该限制由路由层按 ``reviewer_user_id`` 判定）。
        """
        if write:
            info = _write_info(task_id, user)
        elif participant_write:
            # PRESS（D3-2）：属主与持 grant 的任务参与者都可写**自己的**
            # 回执；legacy 任务沿用 ``_write_info`` 同口径（server 模式
            # 409 ``legacy_owner_unset``、desktop 放行）。
            info = _read_info(task_id, user)
            owner = task_collaboration.get_owner(
                task_collaboration.shared_store_path(info.dir),
                task_id=info.task_id)
            if owner is None:
                if server_mode is not None and server_mode():
                    raise _error(409, "legacy_owner_unset")
            elif (owner["owner_user_id"] != user["user_id"]
                  and not _is_participant(info, user)):
                raise _error(403, "write_forbidden")
        else:
            info = _read_info(task_id, user)
        path = core.store_path(info.dir)
        try:
            path.resolve().relative_to(Path(info.dir).resolve())
        except (OSError, ValueError):
            raise _error(503, "storage_unavailable") from None
        try:
            return core.ensure_library(info.dir, readonly=not (write or participant_write))
        except core.SearchStrategyError as exc:
            raise _translate_error(exc) from None
        except sqlite3.OperationalError as exc:
            logger.warning("检索质检库打开失败（降级 503）：%s", exc)
            raise _error(503, "storage_unavailable") from None
        except sqlite3.DatabaseError:
            logger.exception("检索质检库损坏")
            raise _error(503, "storage_unavailable") from None

    def _translate_error(exc: core.SearchStrategyError) -> HTTPException:
        status = 503 if exc.code == "storage_unavailable" else 409 if exc.code in {
            "strategy_not_draft", "final_not_deletable",
            "no_final_strategies", "legacy_backup_failed",
        } else 404 if exc.code in {
            "strategy_not_found", "snapshot_not_found",
        } else 400
        return _error(status, exc.code, exc.params)

    def _run(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except quality.QualityError as exc:
            raise _quality_error(exc) from None
        except core.SearchStrategyError as exc:
            raise _translate_error(exc) from None
        except sqlite3.OperationalError as exc:
            logger.warning("检索质检库操作失败（降级 503）：%s", exc)
            raise _error(503, "storage_unavailable") from None
        except sqlite3.DatabaseError:
            logger.exception("检索质检库损坏")
            raise _error(503, "storage_unavailable") from None

    def _quality_error(exc: quality.QualityError) -> HTTPException:
        status = 503 if exc.code == "storage_unavailable" else 409 if exc.code in {
            "revision_conflict", "stale_cursor", "peer_requires_other_user",
            "strategy_version_mismatch",
        } else 403 if exc.code in {
            "not_review_owner",
        } else 404 if exc.code in {
            "benchmark_set_not_found", "quality_run_not_found", "item_not_found",
            "strategy_not_found", "snapshot_not_found", "press_review_not_found",
            "term_run_not_found",
        } else 400
        return _error(status, exc.code, exc.params)

    # ---- PRESS 参与者判定（D3-2：属主 + 持 grant 的参与者） -------------
    def _is_participant(info: Any, user: dict) -> bool:
        try:
            return task_collaboration.is_participant(
                task_collaboration.shared_store_path(info.dir),
                user["user_id"], task_id=info.task_id)
        except task_collaboration.OwnerUnavailableError as exc:
            logger.warning("任务参与者判定失败（降级 503）：%s", exc)
            raise _error(503, "storage_unavailable", {"reason": "owner_unavailable"}) from None

    def _author_identity(info: Any, strategy: dict[str, Any]) -> dict[str, Any]:
        """策略作者身份：``created_by`` 存 username，按账号表反查 user_id。

        查不到（既有库缺口：同名重建账号）时 ``user_id=0``，同行判定退化为
        「用户名不同」。两字段都回给客户端（D3-10 / 设计 §12.5）。
        """
        from custom_backend import auth as auth_mod

        username = str(strategy.get("created_by") or "")
        record = auth_mod.get_user(username) if username else None
        return {"user_id": int(record["id"]) if record else 0,
                "username": username}

    def _peer_possible(info: Any, user: dict) -> bool:
        """任务是否有 ≥2 个参与者（D3-2：单人任务 ``peer_review:false``）。

        - 无属主行（legacy/桌面）：单人任务，False；
        - 属主：以 grant 数为准（≥1 个成员才算有人可作同行）；
        - 持 grant 的成员：属主 + 本人已 ≥2 人，True；
        - 非参与者：False。
        """
        store = task_collaboration.shared_store_path(info.dir)
        try:
            owner = task_collaboration.get_owner(store, task_id=info.task_id)
        except task_collaboration.OwnerUnavailableError:
            return False
        if owner is None:
            return False
        owner_id = int(owner["owner_user_id"])
        if owner_id == int(user["user_id"]):
            try:
                grants = task_collaboration.list_role_grants(
                    store, actor_user_id=owner_id, task_id=info.task_id)
            except (PermissionError, task_collaboration.OwnerUnavailableError,
                    task_collaboration.CollaborationStoreCorruptError):
                return False
            return bool(grants)
        try:
            return task_collaboration.is_participant(
                store, int(user["user_id"]), task_id=info.task_id)
        except task_collaboration.OwnerUnavailableError:
            return False

    # ---- capabilities ---------------------------------------------------
    @app.get("/api/tasks/{task_id}/search-strategy/quality/capabilities")
    def quality_capabilities(task_id: str,
                             user: dict = Depends(require_user)) -> dict:
        """能力位（读=纯计算；``peer_review`` 需参与者判定，一次只读查询）。"""
        info = _read_info(task_id, user)
        can_write = _is_manage(info, user)
        # D3-2：同行复核需要「另一个参与者」；单人任务如实给 false。
        peer = _peer_possible(info, user)
        # 库 schema 版本（旧库/空库也能看到，前端据此判断「库未升级」）。
        store_schema = 0
        try:
            with closing(_library(task_id, user)) as conn:
                store_schema = quality.store_schema_version(conn)
        except HTTPException:
            store_schema = 0
        return {
            "contract_version": CONTRACT_VERSION,
            "store_schema": store_schema,
            "actions": {"read": True, "write": bool(can_write),
                        "peer_review": bool(peer)},
            "modules": {
                "m1_benchmark_runs": True,
                "m2_term_candidates": True,
                "m3_query_lint": True,
                "m4_press_review": True,
            },
            "dialects": [lint.capability_entry(name) for name in lint.DIALECTS],
            "parser_backend": "builtin",
            "upload": {"max_bytes": _QUALITY_MAX_BYTES,
                       "extensions": sorted(TEXT_EXTENSIONS), "max_files": 1},
            "limits": {"benchmark_items": quality.MAX_BENCHMARK_ITEMS,
                       "terms": quality.MAX_TERMS,
                       "run_items_page": RUN_ITEMS_PAGE_MAX,
                       "press_dimensions": len(quality.PRESS_DIMENSIONS)},
        }

    # ---- benchmark sets -------------------------------------------------
    @app.get("/api/tasks/{task_id}/search-strategy/quality/benchmark-sets")
    def quality_benchmark_sets_list(
        task_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        cursor: str | None = Query(default=None),
        purpose: str | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        """分页列出基准集（游标绑定筛选与数据快照；过期 → 409 stale_cursor）。"""
        with closing(_library(task_id, user)) as conn:
            return _run(quality.list_benchmark_sets, conn,
                        limit=limit, purpose=purpose, cursor=cursor)

    @app.post("/api/tasks/{task_id}/search-strategy/quality/benchmark-sets",
              status_code=201)
    def quality_benchmark_sets_create(task_id: str, body: BenchmarkSetIn,
                                     user: dict = Depends(require_user)) -> dict:
        with closing(_library(task_id, user, write=True)) as conn:
            created = _run(quality.create_benchmark_set, conn,
                           body.model_dump(), actor=user["username"])
            return created

    @app.get("/api/tasks/{task_id}/search-strategy/quality/benchmark-sets/{set_id}")
    def quality_benchmark_sets_get(
        task_id: str, set_id: int, revision: int | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        with closing(_library(task_id, user)) as conn:
            return _run(quality.get_benchmark_set, conn, set_id,
                        revision=revision)

    @app.put("/api/tasks/{task_id}/search-strategy/quality/benchmark-sets/{set_id}")
    def quality_benchmark_sets_update(task_id: str, set_id: int,
                                     body: BenchmarkSetUpdateIn,
                                     user: dict = Depends(require_user)) -> dict:
        data = body.model_dump(exclude_unset=True)
        with closing(_library(task_id, user, write=True)) as conn:
            return _run(quality.update_benchmark_set, conn, set_id, data,
                        actor=user["username"])

    # ---- runs -----------------------------------------------------------
    @app.post("/api/tasks/{task_id}/search-strategy/quality/runs",
              status_code=201)
    async def quality_runs_create(
        task_id: str,
        payload: str = Form(...),
        file: UploadFile | None = File(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        """创建回测运行：multipart ``payload``(JSON) + 可选 RIS/CSV 文件。

        文件只经 ``coscreen.parsers.parse_file`` 解析到内存，**不落任何
        筛选/PRISMA 写入路径**（设计 §5.6）。
        """
        info = _write_info(task_id, user)
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            raise _error(400, "benchmark_items_invalid", {"field": "payload"}) from None
        if not isinstance(data, dict):
            raise _error(400, "benchmark_items_invalid", {"field": "payload"})
        records: list[Any] = []
        warnings: list[str] = []
        if file is not None:
            data_bytes = await file.read()
            filename = file.filename or "upload"
            try:
                check_extension(filename, TEXT_EXTENSIONS)
                check_text_bytes(data_bytes)
            except UploadRejected as exc:
                # F-6：信封必须自洽——413（超限）给 export_too_large，415
                # （类型/编码不符）给 export_unreadable，message_key 恒为
                # "search_quality." + error_code。
                code = "export_too_large" if exc.status == 413 else "export_unreadable"
                raise HTTPException(exc.status, {
                    "error_code": code,
                    "message_key": "search_quality." + code,
                    "params": {"reason": str(exc)},
                }) from None
            import tempfile

            tmpdir = Path(tempfile.mkdtemp(prefix="rf_irl3_quality_"))
            try:
                target = tmpdir / Path(filename).name
                target.write_bytes(data_bytes)
                try:
                    records = parse_file(target)
                except ParseError as exc:
                    raise _error(400, "export_unreadable",
                                 {"reason": str(exc)}) from None
            finally:
                for leftover in tmpdir.glob("*"):
                    try:
                        leftover.unlink()
                    except OSError:
                        pass
                try:
                    tmpdir.rmdir()
                except OSError:
                    pass
            for article in records:
                raw = getattr(article, "raw", None)
                if isinstance(raw, dict):
                    for message in raw.get("_parse_warnings") or []:
                        if message not in warnings:
                            warnings.append(str(message))
            data["export_name"] = Path(filename).name
            import hashlib

            data["export_sha256"] = hashlib.sha256(data_bytes).hexdigest()
            data["export_bytes"] = len(data_bytes)
        with closing(_library(task_id, user, write=True)) as conn:
            created = _run(quality.create_run, conn, data, records=records,
                           parse_warnings=warnings, actor=user["username"])
        return {"quality_run_id": created["quality_run_id"],
                "strategy_ref": created["strategy_ref"],
                "set_ref": created["set_ref"],
                "summary": created["summary"],
                "revision": created["revision"],
                "issues": created["summary"].get("issues", [])}

    @app.get("/api/tasks/{task_id}/search-strategy/quality/runs")
    def quality_runs_list(
        task_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        cursor: str | None = Query(default=None),
        strategy_id: int | None = Query(default=None),
        set_id: int | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        """分页列出运行（游标绑定筛选与数据快照；过期 → 409 stale_cursor）。"""
        with closing(_library(task_id, user)) as conn:
            return _run(quality.list_runs, conn, limit=limit, cursor=cursor,
                        strategy_id=strategy_id, set_id=set_id)

    @app.get("/api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}")
    def quality_runs_get(
        task_id: str, quality_run_id: int,
        revision: int | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        with closing(_library(task_id, user)) as conn:
            return _run(quality.get_run, conn, quality_run_id, revision=revision)

    @app.get(
        "/api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}/items")
    def quality_runs_items(
        task_id: str, quality_run_id: int,
        limit: int = Query(default=50, ge=1, le=RUN_ITEMS_PAGE_MAX),
        cursor: str | None = Query(default=None),
        match_state: str | None = Query(default=None),
        index_status: str | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        with closing(_library(task_id, user)) as conn:
            return _run(quality.list_run_items, conn, quality_run_id,
                        limit=limit, cursor=cursor, match_state=match_state,
                        index_status=index_status)

    @app.put(
        "/api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}"
        "/items/{benchmark_item_id}")
    def quality_runs_item_update(
        task_id: str, quality_run_id: int, benchmark_item_id: str,
        body: RunItemUpdateIn, user: dict = Depends(require_user),
    ) -> dict:
        data = body.model_dump(exclude_unset=True)
        with closing(_library(task_id, user, write=True)) as conn:
            return _run(quality.update_run_item, conn, quality_run_id,
                        benchmark_item_id, data, actor=user["username"])

    @app.get(
        "/api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}/export")
    def quality_runs_export(
        task_id: str, quality_run_id: int,
        format: str = Query(default="csv"),
        user: dict = Depends(require_user),
    ) -> Response:
        with closing(_library(task_id, user)) as conn:
            text = _run(quality.export_run_items, conn, quality_run_id,
                        fmt=format)
        if format == "json":
            return Response(text, media_type="application/json; charset=utf-8")
        return Response(text, media_type="text/csv; charset=utf-8")

    # ---- M2 候选词（设计 §6） -------------------------------------------
    @app.post("/api/tasks/{task_id}/search-strategy/quality/terms")
    def quality_terms(task_id: str, body: TermsIn,
                      user: dict = Depends(require_user)) -> dict:
        """从显式选择的来源提取候选词（落库留痕；同输入同输出）。

        数据来源（D3-5）：当前用户**自己的**筛选员库 + 任务级基准集；默认
        排除 ``purpose=independent_validation`` 的集合，并在 ``excluded`` 里
        给出被排除的证据。
        """
        info = _write_info(task_id, user)
        sources = body.sources if isinstance(body.sources, dict) else {}
        requested_sets = sources.get("benchmark_sets") or []
        article_keys = [str(key) for key in (sources.get("article_keys") or [])]
        manual_terms = [str(term) for term in (sources.get("manual_terms") or [])]
        if not isinstance(requested_sets, list):
            raise _error(400, "benchmark_items_invalid",
                         {"field": "sources.benchmark_sets"})
        if not (requested_sets or article_keys or manual_terms
                or body.controlled_vocabulary
                or "article_keys" in sources):
            raise _error(400, "term_sources_required")

        params = body.params or {}
        documents: list[dict[str, Any]] = []
        used_sets: list[dict[str, Any]] = []
        excluded: dict[str, Any] = {}
        reused_holdout = False
        missing_refs: set[str] = set()
        missing_run = None
        with closing(_library(task_id, user)) as conn:
            # Read the selected set versions and the diagnostic run together.
            conn.execute("BEGIN")
            for entry in requested_sets:
                if not isinstance(entry, dict):
                    raise _error(400, "benchmark_items_invalid",
                                 {"field": "sources.benchmark_sets"})
                try:
                    set_id = quality._as_int(entry.get("set_id"),
                                             field="sources.benchmark_sets.set_id")
                    # revision 与 set_id 同判据同信封（D3-25/D3-36）。
                    revision = entry.get("revision")
                    revision = (quality._as_int(
                        revision, field="sources.benchmark_sets.revision")
                        if revision not in (None, "") else None)
                except quality.QualityError as exc:
                    raise _quality_error(exc) from None
                payload = _run(quality.get_benchmark_set, conn, set_id,
                               revision=revision)
                if payload["purpose"] == "independent_validation":
                    if not body.include_independent_validation:
                        # D3-5：默认排除独立验证集，并留下被排除的证据。
                        excluded.setdefault("sets", []).append(
                            {"set_id": set_id,
                             "revision": int(payload["revision"]),
                             "purpose": payload["purpose"]})
                        excluded["independent_validation_items"] = (
                            int(excluded.get("independent_validation_items", 0))
                            + int(payload["item_count"]))
                        continue
                    reused_holdout = True
                used_sets.append({"set_id": set_id,
                                  "revision": int(payload["revision"]),
                                  "item_count": int(payload["item_count"]),
                                  "purpose": payload["purpose"]})
                documents.extend(quality.benchmark_documents(payload["items"]))
            if body.missing_run_id is not None:
                diagnostic = _run(quality.get_run, conn, body.missing_run_id)
                ref = diagnostic["set_ref"]
                applied = (diagnostic["completeness"] != "count_only"
                           and any(item["set_id"] == ref["set_id"]
                                   and item["revision"] == ref["revision"]
                                   for item in used_sets))
                missing_run = {"run_id": body.missing_run_id,
                               "revision": diagnostic["revision"],
                               "applied": applied}
                if applied:
                    missing_refs = _run(quality.unretrieved_benchmark_refs,
                                        conn, body.missing_run_id)
        if excluded and "reason" not in excluded:
            excluded["reason"] = "default_holdout"
        if reused_holdout:
            excluded["development_set_reuse"] = True

        # 当前用户自己的筛选员库（只读；库缺失/空库 → 空集）。D3-5：只读
        # 本人库，绝不枚举他人库。
        if "article_keys" in sources:
            own_db = Path(info.dir) / f"{tasks_slug(user['username'])}.db"
            try:
                own_db.resolve().relative_to(Path(info.dir).resolve())
            except (OSError, ValueError):
                raise _error(503, "storage_unavailable") from None
            try:
                documents.extend(quality.load_library_articles(
                    own_db, keys=article_keys or None))
            except sqlite3.DatabaseError as exc:
                logger.warning("筛选员库读取失败（降级 503）：%s", exc)
                raise _error(503, "storage_unavailable") from None

        result = _run(quality.extract_terms, documents,
                      language=body.language, normalization=body.normalization,
                      min_document_count=params.get("min_document_count", 2),
                      max_terms=params.get("max_terms", quality.MAX_TERMS),
                      n_max=params.get("n_max", 3),
                      manual_terms=manual_terms,
                      controlled_vocabulary=body.controlled_vocabulary,
                      missing_refs=missing_refs)
        issues: list[dict[str, Any]] = []
        if excluded.get("development_set_reuse"):
            issues.append({"code": "search_quality.development_set_reused",
                           "params": {}})
        sources_used = {"benchmark_sets": used_sets,
                        "article_count": sum(doc["source"] == "article"
                                             for doc in documents),
                        "manual_terms": len(manual_terms)}
        if missing_run is not None:
            sources_used["missing_run"] = missing_run
        with closing(_library(task_id, user, write=True)) as conn:
            stored = _run(quality.create_term_run, conn, {
                "result": result,
                "sources_used": sources_used,
                "excluded": excluded,
            }, actor=user["username"])
        stored["issues"] = issues
        return stored

    @app.get("/api/tasks/{task_id}/search-strategy/quality/terms/{run_id}")
    def quality_terms_get(task_id: str, run_id: int,
                          user: dict = Depends(require_user)) -> dict:
        with closing(_library(task_id, user)) as conn:
            return _run(quality.get_term_run, conn, run_id)

    # ---- M3 语法校验（设计 §7） -----------------------------------------
    @app.post("/api/tasks/{task_id}/search-strategy/quality/lint")
    def quality_lint(task_id: str, body: LintIn,
                     user: dict = Depends(require_user)) -> dict:
        _read_info(task_id, user)
        query = str(body.query or "")
        if not query.strip():
            raise _error(400, "query_required")
        if len(query) > core.MAX_QUERY:
            raise _error(400, "query_required", {"max": core.MAX_QUERY})
        try:
            return lint.lint_query(query, body.dialect, body.target_dialect)
        except ValueError:
            raise _error(400, "dialect_invalid",
                         {"dialect": body.dialect,
                          "target_dialect": body.target_dialect,
                          "allowed": list(lint.DIALECTS)}) from None

    # ---- M4 PRESS 复核（设计 §8） ---------------------------------------
    @app.get("/api/tasks/{task_id}/search-strategy/quality/press-reviews")
    def quality_press_list(
        task_id: str,
        strategy_id: int | None = Query(default=None),
        version: int | None = Query(default=None),
        current: bool = Query(default=False),
        limit: int = Query(default=20, ge=1, le=100),
        cursor: str | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> dict:
        with closing(_library(task_id, user)) as conn:
            return _run(quality.list_press_reviews, conn, limit=limit,
                        cursor=cursor, strategy_id=strategy_id,
                        version=version, current=current)

    @app.post("/api/tasks/{task_id}/search-strategy/quality/press-reviews",
              status_code=201)
    def quality_press_create(task_id: str, body: PressReviewIn,
                             user: dict = Depends(require_user)) -> dict:
        """开始一次自查或同行复核（操作者与角色由服务端确定，D3-2）。"""
        info = _read_info(task_id, user)
        try:
            strategy_id = quality._sql_id(body.strategy_id,
                                          code="strategy_not_found",
                                          id=str(body.strategy_id))
        except quality.QualityError as exc:
            raise _quality_error(exc) from None
        with closing(_library(task_id, user, write=False)) as conn:
            strategy = _run(core.get_strategy, conn, strategy_id)
        author = _author_identity(info, strategy)
        mode = str(body.mode or "").strip().lower()
        reviewer_id = int(user["user_id"])
        same_person = (reviewer_id == author["user_id"]
                       or str(user["username"]) == author["username"])
        if mode == "self" and not same_person:
            raise _error(403, "self_review_requires_author",
                         {"author_username": author["username"]})
        if mode == "peer":
            if same_person:
                raise _error(409, "peer_requires_other_user",
                             {"author_username": author["username"]})
            if not _is_participant(info, user):
                raise _error(403, "write_forbidden")
        elif mode not in ("self", "peer"):
            raise _error(400, "press_mode_invalid", {"mode": mode})
        with closing(_library(task_id, user, participant_write=True)) as conn:
            review, created = _run(
                quality.create_press_review, conn,
                {"strategy_id": body.strategy_id,
                 "strategy_version": body.strategy_version,
                 "snapshot_id": body.snapshot_id, "mode": mode},
                author=author,
                reviewer={"user_id": reviewer_id,
                          "username": str(user["username"])})
        review["created"] = bool(created)
        return review

    @app.get(
        "/api/tasks/{task_id}/search-strategy/quality/press-reviews/{review_id}")
    def quality_press_get(task_id: str, review_id: int,
                          user: dict = Depends(require_user)) -> dict:
        with closing(_library(task_id, user)) as conn:
            return _run(quality.get_press_review, conn, review_id)

    @app.put(
        "/api/tasks/{task_id}/search-strategy/quality/press-reviews/{review_id}")
    def quality_press_update(task_id: str, review_id: int,
                             body: PressUpdateIn,
                             user: dict = Depends(require_user)) -> dict:
        """逐项写入状态（设计 §8.1 的两方权限）。

        - 评审人本人：可设置状态/定位/意见/回复并确认（同行与自查同口径）；
        - 策略作者：只能对**别人的**回执写 ``response``（对意见的回应），
          不能改状态/定位/意见、不能替别人确认；
        - 其余参与者：403 ``not_review_owner``。
        """
        _read_info(task_id, user)
        with closing(_library(task_id, user, write=False)) as conn:
            existing = _run(quality.get_press_review, conn, review_id)
        reviewer_id = int(existing["reviewer"]["user_id"])
        author_id = int(existing["author"]["user_id"])
        actor_id = int(user["user_id"])
        is_reviewer = actor_id == reviewer_id
        is_author = (actor_id == author_id
                     or str(user["username"]) == existing["author"]["username"])
        payload = body.model_dump(exclude_unset=True)
        if not is_reviewer:
            if not is_author:
                raise _error(403, "not_review_owner",
                             {"reviewer_user_id": reviewer_id})
            # 作者只能回应意见：不得改状态/定位/意见，不得提交或确认。
            if body.submit:
                raise _error(403, "not_review_owner",
                             {"reason": "author_cannot_submit"})
            for check in payload.get("checks") or []:
                if set(check) - {"dimension", "response"}:
                    raise _error(403, "not_review_owner",
                                 {"reason": "author_response_only",
                                  "dimension": check.get("dimension")})
        with closing(_library(task_id, user, participant_write=True)) as conn:
            return _run(quality.update_press_review, conn, review_id, payload,
                        actor={"user_id": actor_id,
                               "username": str(user["username"]),
                               "role": ("reviewer" if is_reviewer
                                        else "author")})

    @app.get(
        "/api/tasks/{task_id}/search-strategy/quality/appendix-quality")
    def quality_appendix_quality(
        task_id: str,
        format: str = Query(default="csv"),
        strategy_id: int | None = Query(default=None),
        version: int | None = Query(default=None),
        user: dict = Depends(require_user),
    ) -> Response:
        """PRESS 回执明细导出（附录正文只摘录，明细在此）。"""
        with closing(_library(task_id, user)) as conn:
            text = _run(quality.export_press_reviews, conn, fmt=format,
                        strategy_id=strategy_id, version=version)
        if format == "json":
            return Response(text, media_type="application/json; charset=utf-8")
        if format != "csv":
            raise _error(400, "export_format_invalid", {"format": format})
        return Response(text, media_type="text/csv; charset=utf-8")


def tasks_slug(username: str) -> str:
    """筛选员用户名 → 库文件 slug（与 ``tasks.slugify_screener`` 同一口径）。"""
    from coscreen import tasks as tasks_mod

    return tasks_mod.slugify_screener(username)
