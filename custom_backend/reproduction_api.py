"""保存运行的复算交接端点（R 脚本预览与复算包下载）。

两个只读端点：

- ``GET /api/tasks/{task_id}/analysis/runs/{run_id}/reproduction?language=r``
- ``GET /api/tasks/{task_id}/analysis/runs/{run_id}/reproduction/bundle``

鉴权与任务/成员隔离完全沿用既有运行端点（``require_user`` →
``_task_visible_to`` → ``_task_or_404`` → ``_screener_db``），因此同一任务的
不同成员天然落在各自的 ``{slug}.db`` 文件，跨成员 ``run_id`` 查不到 → 404，
不泄露存在性。端点本身不写任何表（首期不记录下载审计：写入会引入新的
并发与迁移面，而交接文档没有要求）。

生成逻辑全部在纯函数模块 ``coscreen.reproduction``；本模块只做取数、错误
信封与响应头。ZIP 由独立打包器 ``coscreen.reproduction_bundle`` 构建——不复
用 ``audit_response``（CRITICAL，且无字节上限）。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Any, Callable

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response

from coscreen import db, review_workflow
from coscreen.analysis_storage import list_analysis_runs, list_complex_run_inputs, load_analysis_run
from coscreen.reproduction import (
    ReproductionError,
    ReproductionTooLarge,
    build_plan,
)
from coscreen.reproduction_bundle import (
    MAX_BUNDLE_BYTES,
    BundleTooLarge,
    build_bundle,
    bundle_sha256,
)

__all__ = ["register_reproduction_routes", "MAX_BUNDLE_BYTES"]

#: 错误信封的 message_key 命名空间（与 ``analysis.*`` 既有约定一致）。
_KEY_PREFIX = "analysis.reproduction."


def _error(status: int, code: str, message: str, params: dict | None = None) -> HTTPException:
    return HTTPException(status, {
        "error_code": code,
        "message_key": _KEY_PREFIX + code,
        "params": params or {},
        "details": message,
        "message": message,
    })


def _not_found() -> HTTPException:
    return HTTPException(404, {"error_code": "analysis_run_not_found",
                               "message_key": "analysis.run_not_found", "params": {},
                               "details": None, "message": "analysis run not found"})


def _load_run(task_id: str, run_id: str, user: dict, task_or_404, screener_db, app=None) -> dict:
    path = screener_db(task_or_404(task_id), user["username"])
    with closing(db._connect(path)) as conn:
        run = load_analysis_run(conn, run_id)
    if run is None:
        raise _not_found()
    if app is not None:
        from custom_backend.analysis_review_guard import apply_review_uncertainty
        apply_review_uncertainty(app, task_id, user, path, run)
    return run


def _plan(task_id: str, run: dict, language: str) -> dict:
    try:
        # Timestamp the manifest with the saved run to keep re-exports stable.
        return build_plan(run, language=language, task_id=task_id,
                          generated_at=run.get("created_at"))
    except ReproductionTooLarge as exc:
        raise _error(413, exc.code, str(exc), exc.params) from exc
    except ReproductionError as exc:
        raise _error(exc.status, exc.code, str(exc), exc.params) from exc


def register_reproduction_routes(app, require_user: Callable[..., dict],
                                 task_or_404: Callable[[str], Any],
                                 screener_db: Callable[[Any, str], Any]) -> None:
    """在 ``app`` 上注册复算预览与下载端点（只读）。"""

    @app.get("/api/tasks/{task_id}/analysis/runs")
    def analysis_run_history(task_id: str, response: Response,
                             limit: int = Query(default=20, ge=1, le=50),
                             before: int | None = Query(default=None, gt=0, le=2**63 - 1),
                             user: dict = Depends(require_user)) -> dict:
        """List saved runs from the same user library used by replay."""
        response.headers["Cache-Control"] = "no-store"
        path = screener_db(task_or_404(task_id), user["username"], ensure=False)
        try:
            if path.is_file():
                with closing(review_workflow.connect(path, read_only=True)) as conn:
                    history = list_analysis_runs(conn, limit, before)
                from custom_backend.analysis_review_guard import apply_review_uncertainty
                return apply_review_uncertainty(app, task_id, user, path, history)
        except (sqlite3.DatabaseError, OSError) as exc:
            raise _error(503, "analysis_run_history_unavailable", "Analysis history is unavailable") from exc
        return {"runs": [], "next_before": None}

    @app.get("/api/tasks/{task_id}/analysis/complex-run-inputs")
    def analysis_complex_run_inputs(task_id: str, comparison: str, measure: str,
                                    response: Response,
                                    user: dict = Depends(require_user)) -> dict:
        """Read selected effects with their displayed version and cluster assignment."""
        response.headers["Cache-Control"] = "no-store"
        path = screener_db(task_or_404(task_id), user["username"])
        with closing(db._connect(path)) as conn:
            effects = list_complex_run_inputs(conn, comparison, measure)
        return {"effects": effects}

    @app.get("/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction")
    def analysis_run_reproduction(task_id: str, run_id: str, language: str = "r",
                                  user: dict = Depends(require_user)) -> Any:
        run = _load_run(task_id, run_id, user, task_or_404, screener_db, app)
        plan = _plan(task_id, run, language)
        payload = {
            "language": plan["language"],
            "support_level": plan["support_level"],
            "support_reasons": plan["support_reasons"],
            "script": plan["script"],
            "script_version": plan["script_version"],
            "run_id": plan["run_id"],
            "snapshot_hash": plan["snapshot_hash"],
            "created_at": plan["created_at"],
            "software_version": plan["software_version"],
            "analysis": plan["analysis"],
            "limitations": plan["limitations"],
            "files": plan["files"],
            "can_download": plan["can_download"],
            "verification": plan["verification"],
            # 这次运行引用的编码冻结（与包内 specification.json 的 provenance 相同）。
            "provenance": plan["provenance"],
            # D2-29：复核状态附加字段（与 manifest / specification 同值）。
            "review_status": plan["review"]["review_status"],
            "review_reason": plan["review"]["review_reason"],
            "review_marked_at": plan["review"]["review_marked_at"],
            "input_pending_review": plan["review"]["input_pending_review"],
            **({"review_status_unknown": True}
               if plan["review"].get("review_status_unknown") else {}),
            "rebuild": {
                "script_version": plan["rebuild_script_version"],
                "available": plan["rebuild_script_version"] is not None,
                "rows": plan["rebuild_rows"],
            },
        }
        return Response(
            content=json.dumps(payload, ensure_ascii=False,
                               allow_nan=False).encode("utf-8"),
            media_type="application/json",
            headers={"Cache-Control": "no-store"})

    @app.get("/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction/bundle")
    def analysis_run_reproduction_bundle(task_id: str, run_id: str, language: str = "r",
                                         user: dict = Depends(require_user)) -> Response:
        run = _load_run(task_id, run_id, user, task_or_404, screener_db, app)
        plan = _plan(task_id, run, language)
        try:
            payload = build_bundle(plan["bundle_files"], limit_bytes=MAX_BUNDLE_BYTES)
        except BundleTooLarge as exc:
            raise _error(413, "analysis_reproduction_too_large", str(exc),
                         {"limit_bytes": exc.limit_bytes,
                          "total_bytes": exc.total_bytes}) from exc
        return Response(
            content=payload,
            media_type="application/zip",
            headers={
                "Content-Disposition":
                    f'attachment; filename="reviewflow-reproduction-{run_id}.zip"',
                "Cache-Control": "no-store",
                "Content-Length": str(len(payload)),
                "X-Reproduction-Run-Id": str(run_id),
                "X-Reproduction-Snapshot-Sha256": plan["snapshot_hash"] or "",
                "X-Package-Sha256": bundle_sha256(payload),
                "X-Reproduction-Support-Level": plan["support_level"],
            })
