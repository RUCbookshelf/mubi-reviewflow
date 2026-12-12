"""正文图形的同快照导出（IRL-1 B4b-1 / 契约 §3「正文图形 … 增加可选 snapshot_id」）。

此前后端没有独立的图形出口——PRISMA 流程图只作为稿件内联图出现（SVG 写进
Markdown/LaTeX/docx），验收 P08 却要求「从同一快照导出 SVG/PDF/PNG」并能与
稿件、Table 1、任务包对账。本模块补一个**只读**的图形出口：

* ``GET T/figures/prisma-flow?format=svg|png|pdf[&mode=reviewer|team][&snapshot_id=…]
  [&layout=compact|extended][&lang=…]``
* 版式与语言（可选）：``layout`` 缺省 ``compact``（四框图）；``extended`` 为扩展
  版式（逐来源、逐理由行）。``lang`` 是用户显式选的图语言，经
  ``manuscript_builder.resolve_figure_language`` 落到 ``en`` / ``zh-CN``；
  不可用的语言回退英文、**不报错**。PNG 和 PDF 由后端转换，机器上没有能画出
  汉字的字体时中文同样回退英文（SVG 由浏览器绘制，不受影响）。响应头
  ``X-ReviewFlow-Figure-Language``
  （实际绘制的语言）、``X-ReviewFlow-Figure-Layout``（回显请求）、
  ``X-ReviewFlow-Figure-Language-Fallback: true``（仅回退时）。SVG 响应在
  ``<svg …>`` 起始标签后带一个 ``<metadata id="reviewflow-figure">`` JSON
  （任务、实际版本、状态、模式、版式、语言）；PNG/PDF 仍转换不带它的 SVG。
* 计数来源（B4b-1 整改 R1）：**只从对账格 ``cells`` 取**，与指标页逐格一致——
  identified = ``records_identified.{db_registry,other_sources,unclassified}`` 之和；
  screened/excluded/sought/not_retrieved/assessed/excluded_fulltext 各自两分支之和；
  included = ``included_reports.all`` / ``included_studies.all``。任一格 ``null``
  → 图里「—」，**绝不画 0**。旧 ``fields`` 仍用于旧接口，但图形不再读它。
* 模式（R1）：与 ``GET prisma-metrics`` 同一套 ``mode`` 约定；``mode=team`` 且
  任务是团队任务时，读门（属主或裁决角色）**先于任何 404/409**，快照按该模式
  读取（team 快照只能配 mode=team）。
* 草稿（R1 / P06）：不指定快照且 ``review_status != "current"`` 时，图里带一行
  可见草稿说明，响应头带 ``X-ReviewFlow-Review-Status``；指定已冻结快照不带。
* 响应头 ``X-ReviewFlow-Snapshot-Id`` 回显**实际使用**的版本（当前派生且与
  最近冻结逐格一致时也有 id；否则不下发该头，如实表示「当前派生」）；
  指定旧版无权/缺失/不可重现 → 404 / 409 ``snapshot_expired``，绝不回退。

不写库、不联网；PNG/PDF 和稿件共用同一份 SVG。图形转换在 Windows 使用
svglib 和 ReportLab，在 Linux 和 macOS 使用 CairoSVG；图里的中文、日文、韩文
用随应用带来的字体画（``coscreen/svg_render.py``），开关
``BUNDLED_FIGURE_FONTS`` 关掉时才去找机器上装的字体。
"""
from __future__ import annotations

import io
import json
import logging
import sqlite3
import sys
from contextlib import closing
from typing import Literal
from xml.sax.saxutils import escape as _xml_escape

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response

from coscreen import manuscript_builder
from coscreen import review_prisma_snapshots as snapshots
from coscreen import review_workflow as workflow

logger = logging.getLogger(__name__)

#: 图形出口支持的格式（契约 §3 + 验收 P08）。
FIGURE_FORMATS = ("svg", "png", "pdf")

#: SVG 响应里紧跟 ``<svg …>`` 起始标签的元数据元素：这张图是哪个任务、哪个
#: 版本、哪种模式 / 版式 / 语言画的（JSON，纯 ASCII）。PNG/PDF 与稿件内联图
#: 仍转换不带它的 SVG。
FIGURE_METADATA_ID = "reviewflow-figure"

_MEDIA = {"svg": "image/svg+xml; charset=utf-8",
          "png": "image/png",
          "pdf": "application/pdf"}


def _svg_to_pdf(svg: str) -> bytes:
    """SVG → PDF，使用与 PNG 转换相同的平台依赖。"""
    try:
        svg_bytes = svg.encode("utf-8")
        if sys.platform != "win32":
            import cairosvg
            from coscreen.svg_render import with_installed_family
            return cairosvg.svg2pdf(bytestring=with_installed_family(svg_bytes))

        from reportlab.graphics import renderPDF
        from svglib.svglib import svg2rlg
        from coscreen.svg_render import with_figure_font
        drawing = svg2rlg(io.BytesIO(with_figure_font(svg_bytes)))
        if drawing is None or drawing.width <= 0:
            raise ValueError("SVG 没有可绘制内容")
        return renderPDF.drawToString(drawing)
    except Exception as exc:  # noqa: BLE001 - 转换失败按 503 如实降级
        raise manuscript_builder.ManuscriptError(f"SVG→PDF 转换失败：{exc}") from exc


def _cell_value(cells: dict, cell_id: str):
    cell = cells.get(cell_id)
    return None if cell is None else cell.get("value")


def prisma_counts_from_cells(cells_payload, fields=None, issues=None) -> dict:
    """对账格 → 流程图的计数字典（单一实现见 ``manuscript_builder``）。

    图形出口与稿件内联图必须用同一个派生：本函数只是转调，避免两份口径。
    """
    return manuscript_builder.prisma_counts_from_cells(cells_payload, fields, issues)


def figure_option_headers(language: str, layout: str, fell_back: bool) -> dict:
    """流程图选项的响应头：实际绘制的语言、回显的版式；回退头只在回退时出现。

    正文图形出口与稿件 generate / preview 共用这一组头。
    """
    headers = {"X-ReviewFlow-Figure-Language": language,
               "X-ReviewFlow-Figure-Layout": layout}
    if fell_back:
        headers["X-ReviewFlow-Figure-Language-Fallback"] = "true"
    return headers


def _svg_with_metadata(svg: str, **facts) -> str:
    """在 ``<svg …>`` 起始标签之后插入 :data:`FIGURE_METADATA_ID` 元素。"""
    payload = _xml_escape(json.dumps(facts, ensure_ascii=True, sort_keys=True))
    opened = svg.index(">") + 1
    return (f'{svg[:opened]}\n<metadata id="{FIGURE_METADATA_ID}">{payload}'
            f"</metadata>{svg[opened:]}")


def register_figure_routes(app, require_user, task_or_404, screener_db):
    """在 ``app`` 上注册正文图形出口（main.py 一行调用）。"""

    @app.get("/api/tasks/{task_id}/figures/prisma-flow")
    def prisma_flow_figure(task_id: str,
                           format: str = Query(default="svg",
                                               pattern="^(svg|png|pdf)$"),
                           mode: Literal["reviewer", "team"] = Query(
                               default="reviewer"),
                           snapshot_id: str | None = Query(default=None,
                                                           max_length=128),
                           layout: Literal["compact", "extended"] = "compact",
                           lang: str | None = Query(default=None, max_length=32),
                           user: dict = Depends(require_user)) -> Response:
        """PRISMA 流程图（SVG/PNG/PDF）；``snapshot_id`` 指定冻结版本。"""
        from custom_backend import main as main_mod
        from custom_backend import prisma_task_metrics as ptm

        info = task_or_404(task_id)
        ctx = app.state.review_workflow.context(task_id, user)
        # R1：团队读门**先于**任何 404/409（不许靠状态码差探测快照存在与否）。
        if mode == "team" and ctx.task_kind == "team":
            ptm.require_team_read(ctx)
        review_status = None
        if snapshot_id is not None:
            try:
                with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                    frozen = snapshots.load_snapshot(conn, snapshot_id)
            except sqlite3.DatabaseError as exc:
                logger.warning("图出口读快照失败（降级 503）：%r", exc)
                from custom_backend.team_http_errors import screener_library_busy_http
                raise screener_library_busy_http() from exc
            if frozen is None or frozen.get("mode") != mode:
                raise HTTPException(404, {"error_code": "not_found",
                                          "message_key": "prisma_metrics.not_found",
                                          "params": {"snapshot_id": snapshot_id},
                                          "details": None,
                                          "message": "快照不存在或不属于所请求的导出模式。"})
            if not frozen.get("cells"):
                raise HTTPException(409, {
                    "error_code": "snapshot_expired",
                    "message_key": "prisma_metrics.snapshot_expired",
                    "params": {"snapshot_id": snapshot_id},
                    "retryable": False,
                    "message": "该快照已不可重现，请选择仍可读取的历史版本或重新预览。"})
            counts = prisma_counts_from_cells(frozen.get("cells") or [],
                                              frozen.get("fields"),
                                              frozen.get("issues"))
            used_snapshot_id = snapshot_id
            review_status = frozen.get("review_status") or "current"
        else:
            # S3（R2）：与稿件 / 证据地图走同一个状态探针——三处对「状态取不到」
            # 的行为一致（都容忍并按 ``unknown`` 标草稿），不再让图形直接抛出。
            try:
                state = main_mod._current_output_state(  # noqa: SLF001
                    info, user, screener_db(info, user["username"]), mode=mode)
            except HTTPException:
                raise
            cells = state.get("cells")
            if cells is None:
                # 未知：不猜数——所有合计都是 null，图里画「—」并标草稿。
                counts = prisma_counts_from_cells([], state.get("fields"),
                                                  state.get("issues"))
            else:
                counts = prisma_counts_from_cells(cells, state.get("fields"),
                                                  state.get("issues"))
            used_snapshot_id = state.get("snapshot_id")
            review_status = state.get("review_status") or "unknown"
        draft = snapshot_id is None and review_status not in (None, "current")
        # 版式与语言：语言不可用时回退英文（不报错），由响应头如实说明。SVG 由
        # 浏览器绘制；PNG 和 PDF 由后端转换，机器上没有中文字体时中文也回退。
        language, fell_back = manuscript_builder.resolve_figure_language(
            lang, shown_by_browser=(format == "svg"))
        svg = manuscript_builder.prisma_flow_svg(
            counts, draft_status=review_status if draft else None,
            lang=language, layout=layout)
        try:
            if format == "svg":
                body = _svg_with_metadata(
                    svg, task_id=task_id, snapshot_id=used_snapshot_id,
                    review_status=review_status, mode=mode, layout=layout,
                    language=language).encode("utf-8")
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
        if review_status and snapshot_id is None:
            headers["X-ReviewFlow-Review-Status"] = str(review_status)
        headers.update(figure_option_headers(language, layout, fell_back))
        return Response(content=body, media_type=_MEDIA[format],
                        headers=headers)
