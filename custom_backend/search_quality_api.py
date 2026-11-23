"""检索质检 M1–M4 的 HTTP 接线（任务 3 / IRL-3，阶段 A=M1）。

工厂函数 ``register_search_quality_routes`` 由 ``custom_backend/main.py`` 以一行
注册；路由前缀 ``T = /api/tasks/{task_id}/search-strategy/quality``。

本阶段（T3-A）实现 M1 基准回测的九个端点与能力位；M2 候选词 / M3 语法校验 /
M4 PRESS 仅预留表结构与能力位（D3-2/4/5/7 属 T3-B）。

存储/算法在 ``coscreen.search_quality``；连接与 schema 版本在
``coscreen.search_strategy``（质检表随 ``SCHEMA_VERSION=2`` 追加）。权限口径
与 ``search_strategy_api`` **完全一致**（读=任务可见、写=属主；legacy 任务
server 模式 409 ``legacy_owner_unset``、desktop 放行），错误信封同为
``{error_code, message_key, params}``，前缀 ``search_quality.``。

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

from fastapi import Body, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from coscreen import search_quality as quality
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
    def _library(task_id: str, user: dict, *, write: bool = False):
        info = _write_info(task_id, user) if write else _read_info(task_id, user)
        path = core.store_path(info.dir)
        try:
            path.resolve().relative_to(Path(info.dir).resolve())
        except (OSError, ValueError):
            raise _error(503, "storage_unavailable") from None
        try:
            return core.ensure_library(info.dir, readonly=not write)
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
            "revision_conflict", "stale_cursor",
        } else 404 if exc.code in {
            "benchmark_set_not_found", "quality_run_not_found", "item_not_found",
            "strategy_not_found", "snapshot_not_found",
        } else 400
        return _error(status, exc.code, exc.params)

    # ---- capabilities ---------------------------------------------------
    @app.get("/api/tasks/{task_id}/search-strategy/quality/capabilities")
    def quality_capabilities(task_id: str,
                             user: dict = Depends(require_user)) -> dict:
        """能力位（纯计算，零 IO）：M1 全量、M2–M4 预留、上传限制。"""
        info = _read_info(task_id, user)
        can_write = _is_manage(info, user)
        return {
            "contract_version": CONTRACT_VERSION,
            "actions": {"read": True, "write": bool(can_write),
                        "peer_review": False},
            "modules": {
                "m1_benchmark_runs": True,
                "m2_term_candidates": False,
                "m3_query_lint": False,
                "m4_press_review": False,
            },
            "dialects": [
                {"dialect": "pubmed", "lint": {"full_parse": False,
                                               "checks": []},
                 "translate_to": [], "translate_limits": []},
                {"dialect": "wos", "lint": {"full_parse": False, "checks": []},
                 "translate_to": [], "translate_limits": []},
                {"dialect": "eric", "lint": {"full_parse": False, "checks": []},
                 "translate_to": [], "translate_limits": []},
                {"dialect": "ebscohost", "lint": {"full_parse": False,
                                                  "checks": []},
                 "translate_to": [], "translate_limits": []},
            ],
            "parser_backend": "builtin",
            "upload": {"max_bytes": _QUALITY_MAX_BYTES,
                       "extensions": sorted(TEXT_EXTENSIONS), "max_files": 1},
            "limits": {"benchmark_items": quality.MAX_BENCHMARK_ITEMS,
                       "terms": 200, "run_items_page": RUN_ITEMS_PAGE_MAX},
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
        offset = 0
        if cursor:
            try:
                offset = int(cursor)
            except (TypeError, ValueError):
                raise _error(409, "stale_cursor", {"reason": "malformed"}) from None
        with closing(_library(task_id, user)) as conn:
            return _run(quality.list_benchmark_sets, conn,
                        limit=limit, purpose=purpose, offset=offset)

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
                raise HTTPException(exc.status, {
                    "error_code": "export_unreadable" if exc.status == 415
                    else "run_upload_required",
                    "message_key": "search_quality.export_unreadable",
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
        offset = 0
        if cursor:
            try:
                offset = int(cursor)
            except (TypeError, ValueError):
                raise _error(409, "stale_cursor", {"reason": "malformed"}) from None
        with closing(_library(task_id, user)) as conn:
            return _run(quality.list_runs, conn, limit=limit, offset=offset,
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
