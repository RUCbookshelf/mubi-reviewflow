"""正文图形的同快照导出（IRL-1 B4b-1 / 契约 §3「正文图形 … 增加可选 snapshot_id」）。

此前后端没有独立的图形出口——PRISMA 流程图只作为稿件内联图出现（SVG 写进
Markdown/LaTeX/docx），验收 P08 却要求「从同一快照导出 SVG/PDF/PNG」并能与
稿件、Table 1、任务包对账。本模块补一个**只读**的图形出口：

* ``GET T/figures/prisma-flow?format=svg|png|pdf[&snapshot_id=…]``：流程图；
* 计数来源：带 ``snapshot_id`` 时取该冻结快照的 ``fields``（与
  ``GET prisma-metrics?snapshot_id=`` 同一对象，绝不重算当前值）；不带时用
  ``prisma_task_metrics.summary`` 的当前派生（与指标页同源）。
* 响应头 ``X-ReviewFlow-Snapshot-Id`` 回显**实际使用**的版本（当前派生且与
  最近冻结逐格一致时也有 id；否则不下发该头，如实表示「当前派生」）；
  指定旧版无权/缺失/不可重现 → 404 / 409 ``snapshot_expired``，绝不回退。

不写库、不联网；PNG/PDF 转换沿用 ``coscreen.manuscript_builder`` 的同一
``svg_to_png``（Windows 用 svglib+reportlab 轮子），PDF 直接由同一 drawing
渲染，保证与稿件里的图逐字同源。
"""
from __future__ import annotations

import io
import logging
import sqlite3
from contextlib import closing

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response

from coscreen import manuscript_builder
from coscreen import review_prisma_snapshots as snapshots
from coscreen import review_workflow as workflow

logger = logging.getLogger(__name__)

#: 图形出口支持的格式（契约 §3 + 验收 P08）。
FIGURE_FORMATS = ("svg", "png", "pdf")

_MEDIA = {"svg": "image/svg+xml; charset=utf-8",
          "png": "image/png",
          "pdf": "application/pdf"}


def _svg_to_pdf(svg: str) -> bytes:
    """SVG → PDF（同一 svglib drawing，与 PNG 走同一条解析路径）。"""
    try:
        from reportlab.graphics import renderPDF
        from svglib.svglib import svg2rlg
        drawing = svg2rlg(io.BytesIO(svg.encode("utf-8")))
        if drawing is None or drawing.width <= 0:
            raise ValueError("SVG 没有可绘制内容")
        return renderPDF.drawToString(drawing)
    except Exception as exc:  # noqa: BLE001 - 转换失败按 503 如实降级
        raise manuscript_builder.ManuscriptError(f"SVG→PDF 转换失败：{exc}") from exc


def _prisma_counts_from_fields(fields: dict) -> dict:
    """冻结/当前 ``fields`` → ``prisma_flow_svg`` 的计数字典（同一批事实）。"""
    return {
        "identified": sum(row["n"] for row in fields.get("identified_rows_db") or [])
        + sum(row["n"] for row in fields.get("identified_rows_other") or []),
        "duplicates_removed": fields.get("duplicates_removed"),
        "records_screened": fields.get("records_screened"),
        "records_excluded": fields.get("records_excluded_screening"),
        "records_included": fields.get("reports_of_included_studies"),
        "stage2_assessed": fields.get("reports_assessed_db"),
        "stage2_included": fields.get("reports_of_included_studies"),
    }


def register_figure_routes(app, require_user, task_or_404, screener_db):
    """在 ``app`` 上注册正文图形出口（main.py 一行调用）。"""

    @app.get("/api/tasks/{task_id}/figures/prisma-flow")
    def prisma_flow_figure(task_id: str,
                           format: str = Query(default="svg",
                                               pattern="^(svg|png|pdf)$"),
                           snapshot_id: str | None = Query(default=None,
                                                           max_length=128),
                           user: dict = Depends(require_user)) -> Response:
        """PRISMA 流程图（SVG/PNG/PDF）；``snapshot_id`` 指定冻结版本。"""
        from custom_backend import main as main_mod
        from custom_backend import prisma_task_metrics as ptm

        info = task_or_404(task_id)
        ctx = app.state.review_workflow.context(task_id, user)
        used_snapshot_id = None
        if snapshot_id is not None:
            try:
                with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                    frozen = snapshots.load_snapshot(conn, snapshot_id)
            except sqlite3.DatabaseError as exc:
                logger.warning("图出口读快照失败（降级 503）：%r", exc)
                raise main_mod._bad(  # noqa: SLF001
                    main_mod.SCREENER_LIBRARY_UNAVAILABLE_MESSAGE, 503) from exc
            if frozen is None or frozen.get("mode") != "reviewer":
                raise HTTPException(404, {"error_code": "not_found",
                                          "message_key": "prisma_metrics.not_found",
                                          "params": {"snapshot_id": snapshot_id},
                                          "details": None,
                                          "message": "快照不存在或不属于本任务的当前导出模式。"})
            if not frozen.get("cells"):
                raise HTTPException(409, {
                    "error_code": "snapshot_expired",
                    "message_key": "prisma_metrics.snapshot_expired",
                    "params": {"snapshot_id": snapshot_id},
                    "retryable": False,
                    "message": "该快照已不可重现，请选择仍可读取的历史版本或重新预览。"})
            fields = frozen.get("fields") or {}
            counts = _prisma_counts_from_fields(fields)
            used_snapshot_id = snapshot_id
        else:
            try:
                payload = ptm.summary(ctx, "reviewer")
            except HTTPException:
                raise
            except sqlite3.DatabaseError as exc:
                logger.warning("图出口读指标失败（降级 503）：%r", exc)
                raise main_mod._bad(  # noqa: SLF001
                    main_mod.SCREENER_LIBRARY_UNAVAILABLE_MESSAGE, 503) from exc
            counts = _prisma_counts_from_fields(payload.get("fields") or {})
            used_snapshot_id = payload.get("snapshot_id")
        svg = manuscript_builder.prisma_flow_svg(counts)
        try:
            if format == "svg":
                body = svg.encode("utf-8")
            elif format == "png":
                body = manuscript_builder.svg_to_png(svg)
            else:
                body = _svg_to_pdf(svg)
        except manuscript_builder.ManuscriptError as exc:
            raise main_mod._bad(  # noqa: SLF001
                f"图形转换不可用：{exc}", 503) from exc
        headers = {"Cache-Control": "no-store"}
        if used_snapshot_id:
            headers["X-ReviewFlow-Snapshot-Id"] = str(used_snapshot_id)
        return Response(content=body, media_type=_MEDIA[format],
                        headers=headers)
