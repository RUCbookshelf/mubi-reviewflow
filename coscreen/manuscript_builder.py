"""综述撰写器（Manuscript Builder）：从 ReviewFlow 数据生成 PRISMA 2020 合规
的综述稿件框架（衍生产品规格 §4）。

纯计算模块，零副作用：不连数据库、不起服务、不做任何网络请求、不读写文件
（产品哲学 §0.1 / §0.4）。python-docx 与 cairosvg 在渲染函数内延迟导入，
import 本模块只加载标准库。

生成方式是**规则驱动的模板句填充（非 LLM）**：每个章节声明其数据源
（``MANUSCRIPT_SECTIONS`` 的 content_source），由 API 层收集的纯 dict 数据
逐节渲染成 docx / latex / markdown 三种格式之一的稿件框架。
Discussion / Limitations / Conclusions 三节只留占位（MANUALLY_WRITTEN）。

方法学锚：
- PRISMA 2020 声明（Page et al. 2021, BMJ 372:n71, doi:10.1136/bmj.n71）；
- Cochrane Handbook ch.4（检索）与 ch.9–10（合成、发表偏倚）；
- I² 解读阈值 50%（Cochrane Handbook ch.10, section 10.10.1）；
- Egger 回归（Egger et al. 1997, BMJ 315:629–634）；
- 参考文献样式：AMA Manual of Style 11th ed.、ICMJE（Vancouver）、APA 7th。

数据契约（API 层负责收集，本模块只格式化）::

    data = {
      "task": {"task_id": str, "display_name": str},
      "protocol": dict | None,          # W5 protocol_designer 存 task.json 的方案
      "prisma": {"identified": int, "duplicates_removed": int,
                 "records_screened": int, "records_excluded": int,
                 "records_included": int, "stage2_assessed": int|None,
                 "stage2_included": int|None} | None,
      "articles": [article dict（title/authors/journal/year/doi，
                   可选 volume/issue/pages）],   # 非重复条目（参考文献 + 文献计量）
      "extraction": {"n_studies": int, "n_effects": int,
                     "measures": [str], "entry_methods": [str]} | None,
      "rob": {"n_assessments": int, "frameworks": {name: count},
              "overall_counts": {judgement: count}} | None,
      "syntheses": [ {"comparison", "outcome", "timepoint", "measure",
                      "model", "ci_method", "result": 合成结果 dict | None,
                      "error": str | None, "egger": dict | None,
                      "egger_note": str | None} ],
      "grade": {"n_assessments": int, "sof": SoF 表 dict | None} | None,
      "software": {"name": str, "version": str},
      "generated_at": str,
    }
"""

from __future__ import annotations

import base64
import json
import math
import re
from typing import Callable

__all__ = [
    "MANUSCRIPT_SECTIONS",
    "SECTION_INDEX",
    "PLACEHOLDER_SECTIONS",
    "MANUSCRIPT_OUTPUT_KINDS",
    "REFERENCE_STYLES",
    "PLACEHOLDER_NOTE",
    "ManuscriptError",
    "generate_methods_paragraph",
    "format_reference",
    "build_manuscript",
    "render_markdown",
    "render_latex",
    "render_docx",
    "forest_plot_svg",
    "prisma_flow_svg",
    "resolve_figure_language",
    "figure_language_drawable",
    "svg_to_png",
]

# ---------------------------------------------------------------------------
# 章节模板（规格 §4.2 逐字）
# ---------------------------------------------------------------------------

#: (section_key, section_title, content_source) —— 顺序即稿件顺序
MANUSCRIPT_SECTIONS = [
    ("title", "Title", "from_protocol"),
    ("abstract", "Abstract", "from_synthesis_summary"),
    ("introduction", "Introduction", "from_protocol_background"),
    ("methods_search", "Methods: Search Strategy", "from_protocol_search"),
    ("methods_screening", "Methods: Study Selection", "from_prisma_flow"),
    ("methods_data", "Methods: Data Extraction", "from_extraction_summary"),
    ("methods_risk", "Methods: Risk of Bias", "from_rob_summary"),
    ("methods_synthesis", "Methods: Synthesis", "from_analysis_parameters"),
    ("results_flow", "Results: Study Flow", "from_prisma_counts"),
    ("results_characteristics", "Results: Study Characteristics", "from_bibliometrics"),
    ("results_rob", "Results: Risk of Bias", "from_rob_results"),
    ("results_synthesis", "Results: Synthesis", "from_synthesis_results"),
    ("results_grade", "Results: GRADE", "from_grade_assessments"),
    ("results_heterogeneity", "Results: Heterogeneity", "from_i2_tau"),
    ("results_publication_bias", "Results: Publication Bias", "from_funnel_tests"),
    ("discussion", "Discussion", "MANUALLY_WRITTEN"),  # 不自动生成
    ("limitations", "Limitations", "MANUALLY_WRITTEN"),
    ("conclusions", "Conclusions", "MANUALLY_WRITTEN"),
    ("references", "References", "from_article_list"),
]

SECTION_INDEX: dict[str, tuple[str, str]] = {
    key: (title, source) for key, title, source in MANUSCRIPT_SECTIONS}

#: 仅留占位、不自动生成的章节（content_source == "MANUALLY_WRITTEN"）
PLACEHOLDER_SECTIONS = tuple(
    key for key, _, source in MANUSCRIPT_SECTIONS if source == "MANUALLY_WRITTEN")

#: 稿件输出文件种类。命名不用 ``*_FORMATS`` 后缀：tests/test_measure_registry.py 的
#: 反射扫描会把 coscreen/ 内含 ``_FORMATS`` 的常量行上的引号大写词元当作 measure 代码
#: （与 W6 的 DTA_ROUTING_CODE 同一约束）；本常量枚举导出文件类型，与 measure 注册表无关。
MANUSCRIPT_OUTPUT_KINDS = ("docx", "latex", "markdown")
REFERENCE_STYLES = ("ama", "vancouver", "apa")

PLACEHOLDER_NOTE = ("[This section is intentionally left blank and must be written "
                    "manually by the review authors. — 此节需作者手动撰写，不自动生成。]")

_MISSING_NOTE = "[{source}: data source not available in this task yet — fill in manually. — 数据源暂缺，请手动补写。]"


class ManuscriptError(ValueError):
    """稿件构建参数错误（未知章节键 / 未知样式等）。"""


# ---------------------------------------------------------------------------
# 数字与文本工具
# ---------------------------------------------------------------------------


def _num(value: float | int | None) -> str:
    """与 custom_backend.synthesis_report._number 同口径：4 位有效数字。"""
    return "—" if value is None else f"{float(value):.4g}"


def _esc(text: object) -> str:
    """XML/SVG 文本转义（& < >）。"""
    return (str(text)
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


# ---------------------------------------------------------------------------
# 方法学段落（规格 §4.2 generate_methods_paragraph，规则驱动非 LLM）
# ---------------------------------------------------------------------------

_MODEL_SENTENCES = {
    "fixed": "a fixed-effect (common-effect) model",
    "random": "a random-effects model",
    "random_pm": "a random-effects model",
    "random_reml": "a random-effects model",
}
#: 各随机效应模型默认的 τ² 估计法（与 coscreen.review_analysis.synthesize 一致）
_DEFAULT_TAU2 = {
    "random": "DerSimonian-Laird",
    "random_pm": "Paule-Mandel",
    "random_reml": "restricted maximum likelihood (REML)",
}
#: tau2_method 显式取值 → 全称
_TAU2_ALIASES = {
    "dl": "DerSimonian-Laird", "dersimonian-laird": "DerSimonian-Laird",
    "pm": "Paule-Mandel", "paule-mandel": "Paule-Mandel",
    "reml": "restricted maximum likelihood (REML)",
}
_PUBLICATION_BIAS_TESTS = {
    "egger": "Egger's regression test",
}


def generate_methods_paragraph(synthesis_params: dict) -> str:
    """从实际运行参数生成 Statistical analysis 方法段（模板句，非 LLM）。

    ``synthesis_params`` 读取的键（均带缺省）：

    - ``model``：``"fixed" | "random" | "random_pm" | "random_reml"``（必填）；
    - ``tau2_method``：可选显式 τ² 估计法（``"DL"|"PM"|"REML"``，大小写不敏感），
      缺省按模型推导（random=DL / random_pm=PM / random_reml=REML）；
    - ``ci_method``：``"normal" | "hksj"``（缺省 ``"normal"``）；
    - ``i2``（或 ``i2_percent``）：I² 百分比数值或 None（None 时省略 I² 句）；
    - ``heterogeneity_threshold``：实质性异质性阈值（百分比，缺省 50；
      None 时不生成阈值句）；
    - ``publication_bias_test``：``"egger"`` 或空（空 → 明确写"未做正式检验"）；
    - ``software_name`` / ``software_version``：缺省 ReviewFlow / 1.0。

    未知 model / ci_method / publication_bias_test 抛
    :class:`ManuscriptError`（收紧而非静默丢弃，与项目哲学一致）。

    示例输出（规格 §4.2）::

        Statistical analysis was performed using a random-effects model with
        DerSimonian-Laird tau-squared estimation. The pooled effect estimate was
        calculated as the inverse-variance weighted mean. HKSJ (Hartung-Knapp-
        Sidik-Jonkman) confidence intervals were used. Heterogeneity was
        assessed using the I-squared statistic (I² = 72.3%). Statistical
        heterogeneity was considered substantial when I² exceeded 50%.
        Publication bias was assessed using Egger's regression test. All
        analyses were conducted in ReviewFlow (version 1.0).
    """
    if not isinstance(synthesis_params, dict):
        raise ManuscriptError("synthesis_params 必须是 dict。")
    model = synthesis_params.get("model")
    if model not in _MODEL_SENTENCES:
        raise ManuscriptError(
            f"未知合成模型 {model!r}；合法取值：{sorted(_MODEL_SENTENCES)}。")
    ci_method = str(synthesis_params.get("ci_method") or "normal").lower()
    if ci_method not in {"normal", "hksj"}:
        raise ManuscriptError(f"未知置信区间方法 {ci_method!r}；合法取值：normal / hksj。")

    sentences: list[str] = []
    # 句 1：模型 + τ² 估计
    head = f"Statistical analysis was performed using {_MODEL_SENTENCES[model]}"
    if model != "fixed":
        tau2_method = synthesis_params.get("tau2_method")
        if tau2_method:
            full = _TAU2_ALIASES.get(str(tau2_method).lower())
            if full is None:
                raise ManuscriptError(
                    f"未知 tau2_method {tau2_method!r}；合法取值：DL / PM / REML。")
        else:
            full = _DEFAULT_TAU2[model]
        head += f" with {full} tau-squared estimation"
    sentences.append(head + ".")
    # 句 2：合并方式（逆方差加权均数——与 review_analysis.synthesize 一致）
    sentences.append("The pooled effect estimate was calculated as the "
                     "inverse-variance weighted mean.")
    # 句 3：置信区间
    sentences.append("HKSJ (Hartung-Knapp-Sidik-Jonkman) confidence intervals were used."
                     if ci_method == "hksj" else
                     "Normal approximation 95% confidence intervals were used.")
    # 句 4/5：异质性
    i2 = synthesis_params.get("i2", synthesis_params.get("i2_percent"))
    if i2 is not None:
        sentences.append("Heterogeneity was assessed using the I-squared statistic "
                         f"(I² = {float(i2):.1f}%).")
        threshold = synthesis_params.get("heterogeneity_threshold", 50.0)
        if threshold is not None:
            sentences.append("Statistical heterogeneity was considered substantial "
                             f"when I² exceeded {float(threshold):.0f}%.")
    # 句 6：发表偏倚
    test = synthesis_params.get("publication_bias_test")
    if test:
        name = _PUBLICATION_BIAS_TESTS.get(str(test).lower())
        if name is None:
            raise ManuscriptError(
                f"未知发表偏倚检验 {test!r}；合法取值：{sorted(_PUBLICATION_BIAS_TESTS)}。")
        sentences.append(f"Publication bias was assessed using {name}.")
    else:
        sentences.append("Publication bias was not assessed with a formal statistical test.")
    # 句 7：软件
    software_name = str(synthesis_params.get("software_name") or "ReviewFlow")
    software_version = str(synthesis_params.get("software_version") or "1.0")
    sentences.append(f"All analyses were conducted in {software_name} "
                     f"(version {software_version}).")
    return " ".join(sentences)


# ---------------------------------------------------------------------------
# 参考文献格式化（AMA / Vancouver(ICMJE) / APA 7）
# ---------------------------------------------------------------------------


def _author_list(article: dict) -> list[str]:
    """authors 字符串 → 作者列表（存储约定："; " 分隔，见 normalize_authors）。"""
    raw = str(article.get("authors") or "")
    return [part.strip() for part in raw.split(";") if part.strip()]


def _clean_doi(article: dict) -> str:
    """剥掉存储 DOI 可能带的 doi:/https://doi.org/ 前缀，返回裸 DOI。"""
    doi = str(article.get("doi") or "").strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix):].strip()
    return doi


def _volume_segment(article: dict) -> str:
    """卷(期):页 片段；任一缺失则只拼存在的部分（数据里没有就不编造）。"""
    volume = str(article.get("volume") or "").strip()
    issue = str(article.get("issue") or "").strip()
    pages = str(article.get("pages") or "").strip()
    head = f"{volume}({issue})" if volume and issue else volume or issue
    segment = head
    if head and pages:
        segment = f"{head}:{pages}"
    elif pages:
        segment = pages
    return segment


def format_reference(article: dict, style: str = "ama") -> str:
    """单篇文献 → 目标样式参考文献条目（作者串缺字段时诚实降级，不编造）。

    - ama：AMA 11th——作者（>6 人取前 3 + et al）。标题. 期刊. 年;卷(期):页. doi:x
    - vancouver：ICMJE——作者（>6 人取前 6 + et al）。标题. 期刊. 年;卷(期):页. doi:x
    - apa：APA 7——作者（≤20 全列，>20 前 19 + … + 末位；末位前用 &）. (年).
      标题. 期刊, 卷(期), 页. https://doi.org/x
    """
    style = str(style or "").lower()
    if style not in REFERENCE_STYLES:
        raise ManuscriptError(
            f"未知参考文献样式 {style!r}；合法取值：{list(REFERENCE_STYLES)}。")
    if not isinstance(article, dict):
        raise ManuscriptError("article 必须是 dict。")
    authors = _author_list(article)
    title = str(article.get("title") or "").strip() or "[Title not recorded]"
    journal = str(article.get("journal") or "").strip()
    year = article.get("year")
    doi = _clean_doi(article)
    volume_segment = _volume_segment(article)

    if style in {"ama", "vancouver"}:
        if not authors:
            author_text = "[Authors not recorded]"
        elif len(authors) > 6:
            keep = 3 if style == "ama" else 6  # AMA 11th：>6 取前 3；ICMJE：取前 6
            author_text = ", ".join(authors[:keep]) + ", et al"
        else:
            author_text = ", ".join(authors)
        parts = [author_text + ".", title + "."]
        if journal:
            if year:
                segment = (f"{journal}. {year};{volume_segment}." if volume_segment
                           else f"{journal}. {year}.")
            else:
                segment = f"{journal}.{(' ' + volume_segment + '.') if volume_segment else ''}"
            parts.append(segment)
        elif year:
            parts.append(f"{year}.")
        if doi:
            parts.append(f"doi:{doi}.")
        return " ".join(part for part in parts if part)
    # APA 7
    if not authors:
        author_text = "[Authors not recorded]"
    elif len(authors) > 20:
        author_text = ", ".join(authors[:19]) + ", ... " + authors[-1]
    else:
        author_text = ", ".join(authors[:-1]) + ", & " + authors[-1] if len(authors) > 1 \
            else authors[0]
    parts = [author_text + ("." if not author_text.endswith(".") else "")]
    if year:
        parts.append(f"({year}).")
    parts.append(title + ".")
    if journal:
        volume = str(article.get("volume") or "").strip()
        issue = str(article.get("issue") or "").strip()
        pages = str(article.get("pages") or "").strip()
        tail_parts = []
        if volume and issue:
            tail_parts.append(f"{volume}({issue})")
        elif volume or issue:
            tail_parts.append(volume or issue)
        if pages:
            tail_parts.append(pages)
        segment = journal + (", " + ", ".join(tail_parts) if tail_parts else "")
        parts.append(segment + ".")
    if doi:
        parts.append(f"https://doi.org/{doi}")
    return " ".join(part for part in parts if part)


# ---------------------------------------------------------------------------
# 图（纯字符串 SVG；PNG 转换延迟导入 cairosvg）
# ---------------------------------------------------------------------------

# 与 custom_backend.synthesis_report._LOG_SCALE_MEASURES / _POINT_ESTIMATES 同口径
_LOG_SCALE_MEASURES = {"RR", "OR", "HR", "RATE_RATIO"}
_POINT_ESTIMATES = {"MEAN", "LOGIT_PROP", "LOG_RATE"}


class _Svg:
    """极小 SVG 生成器（纯字符串拼接，确定性输出）。"""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
                      f'height="{height}" viewBox="0 0 {width} {height}">']

    def text(self, x: float, y: float, content: str, size: int = 12,
             anchor: str = "start", bold: bool = False, fill: str = "#1f364c") -> None:
        weight = ' font-weight="bold"' if bold else ""
        self.parts.append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="DejaVu Sans, Arial, sans-serif" '
            f'font-size="{size}" text-anchor="{anchor}" fill="{fill}"{weight}>'
            f'{_esc(content)}</text>')

    def line(self, x1: float, y1: float, x2: float, y2: float,
             stroke: str = "#2a6f97", width: float = 2.0, dash: str = "") -> None:
        extra = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                          f'stroke="{stroke}" stroke-width="{width}"{extra}/>')

    def rect(self, x: float, y: float, w: float, h: float,
             stroke: str = "#1f364c", fill: str = "#eef3f7") -> None:
        self.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
                          f'fill="{fill}" stroke="{stroke}" stroke-width="1.5" rx="4"/>')

    def circle(self, cx: float, cy: float, r: float, fill: str = "#2a6f97") -> None:
        self.parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}"/>')

    def polygon(self, points: list[tuple[float, float]], fill: str = "#1f364c") -> None:
        coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        self.parts.append(f'<polygon points="{coords}" fill="{fill}"/>')

    def render(self) -> str:
        return "\n".join([*self.parts, "</svg>"])


def _display_value(value: float, measure: str) -> float | None:
    """分析尺度 → 展示尺度（与 synthesis_report._display_value 同口径）。

    溢出/非有限展示值降级为 None（"—"），复用 coscreen/review_analysis.py
    display() 的既有降级契约：大 SE 的 log 类指标置信界可超出 exp 的可表示
    范围（>709.78），展示层降级而不是让稿件端点抛 OverflowError 500。
    ``_num(None)`` 渲染既有 "—" 占位，与池效应行同一呈现。"""
    try:
        if measure in _LOG_SCALE_MEASURES or measure in {"LOG_RATE", "LOG_ROM", "PAIRED_OR"}:
            out = math.exp(value)
        elif measure == "FISHER_Z":
            out = math.tanh(value)
        elif measure == "LOGIT_PROP":
            out = 1 / (1 + math.exp(-value)) if value >= 0 else \
                math.exp(value) / (1 + math.exp(value))
        else:
            out = value
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def forest_plot_svg(result: dict, title: str = "") -> str:
    """合成结果 → 森林图 SVG（纯字符串；分析尺度画线，右侧标注展示尺度值）。

    ``result`` 是 ``review_analysis.synthesize`` 的返回值（含 effects /
    pooled_analysis / ci_analysis_low / ci_analysis_high / measure）。
    """
    measure = result.get("measure", "")
    effects = [e for e in result.get("effects", [])
               if isinstance(e.get("estimate"), (int, float))
               and isinstance(e.get("se"), (int, float))]

    def center(effect: dict) -> float:
        return math.log(effect["estimate"]) if effect["measure"] in _LOG_SCALE_MEASURES \
            else effect["estimate"]

    values = []
    if result.get("measure") not in _POINT_ESTIMATES:
        values.append(0.0)
    for effect in effects:
        mid = center(effect)
        values.extend((mid - 1.96 * effect["se"], mid + 1.96 * effect["se"]))
    for key in ("pooled_analysis", "ci_analysis_low", "ci_analysis_high"):
        if isinstance(result.get(key), (int, float)):
            values.append(float(result[key]))
    if not values:
        low, high = -1.0, 1.0
    else:
        low, high = min(values), max(values)
        padding = (high - low) * 0.08 or max(abs(low), 1.0) * 0.08
        low, high = low - padding, high + padding

    row_h = 26.0
    top = 46.0
    width = 780
    plot_x0, plot_x1 = 240.0, 580.0
    height = int(top + row_h * (len(effects) + 1) + 42)
    svg = _Svg(width, height)
    svg.text(8, 24, title or f"Forest plot ({measure})", size=14, bold=True)

    def x_pos(value: float) -> float:
        return plot_x0 + (value - low) / (high - low) * (plot_x1 - plot_x0)

    header_y = top - 10
    svg.text(8, header_y, "Study", size=11, bold=True, fill="#6a7782")
    svg.text(plot_x1 + 8, header_y, "Estimate (95% CI)", size=11, bold=True,
             fill="#6a7782")
    if measure not in _POINT_ESTIMATES:
        ref = x_pos(0.0)
        svg.line(ref, top - 2, ref, height - 34, stroke="#9aa7b1", width=1.0, dash="4 3")
    for index, effect in enumerate(effects):
        y = top + row_h * index + row_h / 2
        mid = center(effect)
        lo = mid - 1.96 * effect["se"]
        hi = mid + 1.96 * effect["se"]
        label = str(effect.get("study_label") or effect.get("study_id") or "")
        svg.text(8, y + 4, label[:30], size=11)
        svg.line(x_pos(lo), y, x_pos(hi), y)
        svg.circle(x_pos(mid), y, 4)
        svg.text(plot_x1 + 8, y + 4,
                 f"{_num(_display_value(mid, effect['measure']))} "
                 f"({_num(_display_value(lo, effect['measure']))} to "
                 f"{_num(_display_value(hi, effect['measure']))})", size=10)
    pooled_y = top + row_h * len(effects) + row_h / 2
    if all(isinstance(result.get(key), (int, float))
           for key in ("pooled_analysis", "ci_analysis_low", "ci_analysis_high")):
        svg.text(8, pooled_y + 4, "Pooled", size=11, bold=True)
        svg.line(x_pos(result["ci_analysis_low"]), pooled_y,
                 x_pos(result["ci_analysis_high"]), pooled_y, stroke="#1f364c", width=3)
        svg.polygon([(x_pos(result["pooled_analysis"]), pooled_y - 7),
                     (x_pos(result["pooled_analysis"]) + 7, pooled_y),
                     (x_pos(result["pooled_analysis"]), pooled_y + 7),
                     (x_pos(result["pooled_analysis"]) - 7, pooled_y)])
        svg.text(plot_x1 + 8, pooled_y + 4,
                 f"{_num(result.get('pooled'))} "
                 f"({_num(result.get('ci_low'))} to {_num(result.get('ci_high'))})",
                 size=10, bold=True)
    svg.line(plot_x0, height - 26, plot_x1, height - 26, stroke="#6a7782", width=1)
    svg.text(plot_x0, height - 12, _num(low), size=9, fill="#6a7782")
    svg.text(plot_x1, height - 12, _num(high), size=9, anchor="end", fill="#6a7782")
    svg.text((plot_x0 + plot_x1) / 2, height - 12,
             "analysis scale" + ("" if measure in _POINT_ESTIMATES else "; dashed line = no effect"),
             size=9, anchor="middle", fill="#6a7782")
    return svg.render()


def prisma_counts_from_cells(cells_payload, fields=None, issues=None) -> dict:
    """对账格 → 流程图的计数字典（B4b-1 R1：图形/稿件唯一计数来源）。

    ``cells_payload`` 是 ``[{cell_id, value, …}]``（``GET prisma-metrics`` /
    冻结快照的 ``cells``）。任一组成格为 ``null`` → 该数为 ``None``（图里画
    「—」）。**数值只读对账格，不读旧 ``fields``**：旧字段的识别数会漏掉来源
    类型未确认的行、已筛选数只含数据库分支。

    ``fields`` / ``issues``（可选，冻结快照的另两段载荷）只补充**非数值**的
    展示信息：逐来源识别行、排除理由行、格的适用性标记（``*_not_applicable``）
    与「纳入研究待归组」问题。不给时相关键为空值，图上不展示理由行。
    """
    cells = {str(cell.get("cell_id")): cell for cell in (cells_payload or [])}
    fields = fields if isinstance(fields, dict) else {}

    def value(cell_id):
        cell = cells.get(cell_id)
        return None if cell is None else cell.get("value")

    def codes(cell_id):
        return (cells.get(cell_id) or {}).get("issue_codes") or []

    def total(*cell_ids):
        running = 0
        for cell_id in cell_ids:
            item = value(cell_id)
            if item is None:
                return None
            running += int(item)
        return running

    identified = total("records_identified.db_registry",
                       "records_identified.other_sources",
                       "records_identified.unclassified")
    # S1（R2）：B4a R2（D1-83）后 ``duplicates_removed.other_sources`` 会给实数，
    # 指标页的去重合计是两分支之和；图必须同口径，否则多来源重复越多偏差越大。
    duplicates = total("duplicates_removed.db_registry",
                       "duplicates_removed.other_sources")
    assessed = total("reports_assessed.db_registry",
                     "reports_assessed.other_sources")
    unclassified = value("records_identified.unclassified") or 0
    not_retrieved_db = value("reports_not_retrieved.db_registry")
    if not_retrieved_db is not None:
        not_retrieved_state = "known"
    elif "not_retrieved_not_applicable" in codes("reports_not_retrieved.db_registry"):
        not_retrieved_state = "not_applicable"
    else:
        not_retrieved_state = "unknown"
    pending_report_count = next((int(issue.get("params", {}).get("count", 0))
                                 for issue in (issues or [])
                                 if issue.get("code") == "included_study_pending_confirmation"),
                                0)
    return {
        "identified": identified,
        "identified_after_duplicates": (
            None if identified is None or duplicates is None
            else int(identified) - int(duplicates)),
        "duplicates_removed": duplicates,
        "records_screened": total("records_screened.db_registry",
                                  "records_screened.other_sources"),
        "records_excluded": total("records_excluded_screening.db_registry",
                                  "records_excluded_screening.other_sources"),
        "reports_sought": total("reports_sought.db_registry",
                                "reports_sought.other_sources"),
        "reports_not_retrieved": not_retrieved_db,
        "reports_assessed": assessed,
        "reports_excluded_fulltext": total(
            "reports_excluded_fulltext.db_registry",
            "reports_excluded_fulltext.other_sources"),
        "records_included": value("included_reports.all"),
        "stage2_assessed": assessed,
        "stage2_included": value("included_reports.all"),
        "included_studies": value("included_studies.all"),
        "unconfirmed_source_types": int(unclassified) if unclassified else 0,
        # ---- 扩展键：逐路径数值与展示信息（流程图扩展版式用）----
        "identified_db": value("records_identified.db_registry"),
        "identified_other": value("records_identified.other_sources"),
        "identified_rows_db": [dict(row) for row in fields.get("identified_rows_db") or []],
        "identified_rows_other": [dict(row) for row in fields.get("identified_rows_other") or []],
        "duplicates_db": value("duplicates_removed.db_registry"),
        "duplicates_other": value("duplicates_removed.other_sources"),
        "screened_db": value("records_screened.db_registry"),
        "screened_other": value("records_screened.other_sources"),
        "excluded_screening_db": value("records_excluded_screening.db_registry"),
        "excluded_screening_other": value("records_excluded_screening.other_sources"),
        "screening_reasons": [dict(row) for row in fields.get("screening_exclusion_reasons") or []],
        "removed_before_screening": total(
            "records_removed_before_screening.eligible_search_removed_before_screening",
            "records_removed_before_screening.correction_after_screening"),
        "sought_db": value("reports_sought.db_registry"),
        "sought_other": value("reports_sought.other_sources"),
        "not_retrieved_db": not_retrieved_db,
        "not_retrieved_other": value("reports_not_retrieved.other_sources"),
        "not_retrieved_state": not_retrieved_state,
        "assessed_db": value("reports_assessed.db_registry"),
        "assessed_other": value("reports_assessed.other_sources"),
        "excluded_fulltext_db": value("reports_excluded_fulltext.db_registry"),
        "excluded_fulltext_other": value("reports_excluded_fulltext.other_sources"),
        "fulltext_reasons": ([dict(row) for row in fields.get("exclusion_reasons_db") or []]
                             + [dict(row) for row in fields.get("exclusion_reasons_other") or []]),
        "fields_provided": fields is not None,
        "has_studies_cell": "included_studies.all" in cells,
        "study_pending_issue": "included_study_pending_confirmation" in codes("included_studies.all"),
        "pending_report_count": pending_report_count,
    }


#: 版式：``compact``（四框主列 + 右侧排除框，默认）与 ``extended``（主列六框 +
#: 右侧四框，含逐来源与逐理由行）。
PRISMA_FLOW_LAYOUTS = ("compact", "extended")


#: Fixed label repertoire of the flow figure, per language. Selected with the
#: ``lang`` keyword argument of :func:`prisma_flow_svg`; the figure route takes
#: it from its ``lang`` query parameter and the manuscript from ``figure_lang``,
#: both through :func:`resolve_figure_language` (unavailable languages fall
#: back to English, and so does Chinese where the machine cannot draw it).
#: English keeps the wording the compact figure has always
#: used. The repertoire stays inside ASCII, CJK ideographs, CJK punctuation,
#: U+2014 (em dash = unknown) and U+00B7 (pathway separator); the typographic
#: minus U+2212 is deliberately avoided because it has no glyph in CJK fonts
#: on the raster conversion paths (ASCII hyphen instead).
_PRISMA_FLOW_LABELS = {
    "en": {
        "title": "PRISMA 2020 study flow",
        # ---- 紧凑版式专用的文字（其余键两种版式共用）----
        "summary_title": "Screening summary (identification pathways omitted)",
        "pathways_omitted": "Identification pathways are not shown. ",
        "identified_scoped": "Database/register records identified",
        "after_duplicates_scoped": "Database/register records after duplicates removed",
        "assessed_second_stage": "Reports assessed at second stage",
        "included_second_stage": "Reports included at second stage",
        "recorded_included": "Records recorded as included",
        "duplicates_scoped": "Database/register duplicates removed",
        "note_sep": " ",
        "identified_db": "Records identified from databases/registers",
        "identified_other": "Records identified from other sources",
        "identified": "Records identified",
        "pathways": "databases/registers {db} · other sources {other}",
        "n": "n = {n}",
        "after_duplicates": "Records after duplicates removed",
        "screened": "Records screened",
        "sought": "Reports sought for retrieval",
        "assessed": "Reports assessed for eligibility",
        "assessed_hint": "full-text reports = sought - not retrieved",
        "included_reports": "Reports included",
        "reports_hint": "reports of the included studies",
        "included_studies": "Studies included",
        "studies_hint": "distinct studies the reports are linked to",
        "included_stage1": "Records included at title/abstract screening",
        "map_many": "{reports} reports correspond to {studies} studies",
        "map_one": "each report corresponds to its own study",
        "duplicates": "Duplicate records removed",
        "removed_other": "Records removed before screening (other reasons)",
        "excluded_screening": "Records excluded at screening",
        "not_retrieved": "Reports not retrieved",
        "not_applicable": "not applicable: no report was sought",
        "not_recorded": "not recorded in this snapshot",
        "excluded_fulltext": "Reports excluded at second stage",
        "reasons_not_recorded": "exclusion reasons not recorded",
        "studies_not_recorded": "Studies included: not recorded in this snapshot.",
        "studies_pending": "Grouping pending: {count} included report(s) are not linked to a study yet.",
        "equation": "stored cells do not close {expr}: {left} vs {right}; the figure shows the stored values",
        "eq_sought": "reports sought = records screened - records excluded at screening",
        "eq_assessed": "reports assessed = reports sought - reports not retrieved",
        "eq_included": "reports included = reports assessed - reports excluded at second stage",
        "unconfirmed": "Includes {count} record(s) with unconfirmed source type.",
        "note": "Counts derived from this task's screening library; PRISMA 2020 "
                "(Page et al. 2021, BMJ 372:n71).",
        "draft": "DRAFT — counts not verified (review_status: {status}). "
                 "Freeze a PRISMA snapshot before citing this figure.",
    },
    "zh-CN": {
        "title": "PRISMA 2020 研究筛选流程图",
        "summary_title": "筛选摘要（未显示识别来源路径）",
        "pathways_omitted": "未显示识别来源路径。",
        "identified_scoped": "从数据库/注册库识别的记录",
        "after_duplicates_scoped": "数据库/注册库记录去除重复后",
        "assessed_second_stage": "第二阶段评估的报告",
        "included_second_stage": "第二阶段纳入的报告",
        "recorded_included": "记录为纳入的记录",
        "duplicates_scoped": "数据库/注册库的重复记录",
        "note_sep": "",
        "identified_db": "从数据库/注册库识别的记录",
        "identified_other": "从其他来源识别的记录",
        "identified": "识别的记录",
        "pathways": "数据库/注册库 {db} · 其他来源 {other}",
        "n": "n = {n}",
        "after_duplicates": "去除重复后的记录",
        "screened": "筛选的记录",
        "sought": "拟获取的报告",
        "assessed": "评估的报告",
        "assessed_hint": "全文报告数 = 拟获取 - 未取得全文",
        "included_reports": "纳入的报告",
        "reports_hint": "纳入研究的报告数",
        "included_studies": "纳入综述的研究",
        "studies_hint": "纳入报告归组后对应的研究数",
        "included_stage1": "题录/摘要筛选阶段纳入的记录",
        "map_many": "{reports} 份报告对应 {studies} 项研究",
        "map_one": "每份报告对应一项研究",
        "duplicates": "去除的重复记录",
        "removed_other": "筛选前因其他原因去除的记录",
        "excluded_screening": "初筛排除的记录",
        "not_retrieved": "未取得全文的报告",
        "not_applicable": "不适用：没有拟获取的报告",
        "not_recorded": "该快照未记录",
        "excluded_fulltext": "全文阶段排除的报告",
        "reasons_not_recorded": "未记录排除理由",
        "studies_not_recorded": "纳入研究数：该快照未记录。",
        "studies_pending": "归组待确认：{count} 份纳入报告尚未与研究关联。",
        "equation": "存储格不满足等式 {expr}：{left} ≠ {right}；图中按存储格原值显示。",
        "eq_sought": "拟获取 = 筛选的记录 - 初筛排除",
        "eq_assessed": "评估的报告 = 拟获取 - 未取得全文",
        "eq_included": "纳入的报告 = 评估的报告 - 全文阶段排除",
        "unconfirmed": "包含 {count} 条来源类型未确认的记录。",
        "note": "数字取自本任务的筛选库；PRISMA 2020（Page 等，2021，BMJ 372:n71）。",
        "draft": "草稿 — 数字未经核对（review_status: {status}）。"
                 "请在引用本图前冻结 PRISMA 快照。",
    },
}


def prisma_flow_svg(counts: dict, *, draft_status: str | None = None,
                    lang: str = "en", layout: str = "compact") -> str:
    """PRISMA 2020 研究筛选流程图 SVG（纯字符串）。

    ``layout`` 选版式（:data:`PRISMA_FLOW_LAYOUTS`，其他值抛 ``ValueError``）：

    * ``"compact"``（默认）：四框主列 + 右侧排除框，宽 800 px。``lang="en"``
      时与存档样图**逐字节相同**（``build/tests/fixtures/prisma-flow/``；
      底注在最后一个框之下，画布因此比框高出 14 px）。
    * ``"extended"``：主列六框——识别（含逐来源行与双路径拆分）→ 去重后 →
      筛选 → 拟获取 → 评估（下带「全文报告数 = 拟获取 - 未取得全文」小注）→ 纳入
      （报告数、研究数、映射行）；右侧四框——重复、初筛排除（含逐条理由与筛前
      移除）、未取得全文、全文阶段排除（含逐条理由）；底部注记。宽 1040 px，高随
      内容。

    ``counts`` 由 :func:`prisma_counts_from_cells` 从**对账格 cells** 派生
    （数值唯一来源；见 ``custom_backend.figure_exports``）。未知或不适用一律
    画破折号加注，**绝不折 0**；存储格的数照原值画——已知值之间不满足图内
    等式时在注记里说明，不改数。

    可选键见 :func:`prisma_counts_from_cells`。另有旧形态入参兼容：
    ``identification_complete`` 为 ``False`` 或带 ``identified_other`` 的稿件
    计数（识别来源未确认，或混有其他来源记录）：紧凑版式照画全部已知的数；
    扩展版式改画紧凑的筛选摘要版式。``stage2_assessed == 0`` 且无任何第二
    阶段键时扩展版式画无第二阶段的短版式（纳入框用题录/摘要标签）。

    ``draft_status``（R1 / P06）：非 ``None`` 时在底部加一行**可见**的草稿
    说明；已冻结快照由调用方传 ``None``。``lang``：``"en"``（默认）或
    ``"zh-CN"``，其他值抛 ``ValueError``；接口与稿件先用
    :func:`resolve_figure_language` 把用户给的语言落到这两者之一。
    """
    if layout not in PRISMA_FLOW_LAYOUTS:
        raise ValueError(
            f"unsupported figure layout: {layout!r}; expected one of "
            f"{list(PRISMA_FLOW_LAYOUTS)}")
    if layout == "compact":
        return _prisma_flow_svg_compact(counts, draft_status, lang)
    scoped = 'identification_complete' in counts
    if scoped and (not counts.get('identification_complete')
                   or counts.get('identified_other')):
        return _prisma_flow_svg_compact(counts, draft_status, lang)
    stage2_unknown = ("reports_sought" not in counts
                      and "sought_db" not in counts)
    if counts.get("stage2_assessed") == 0 and stage2_unknown:
        return _prisma_flow_svg_stage1(counts, draft_status, lang)
    return _prisma_flow_svg_extended(counts, draft_status, lang)


def figure_language_drawable(language: str) -> bool:
    """这台机器的图形转换能否画出该图形语言的全部文字。

    PNG、PDF 和 Word 里的图由后端转换：中文用随应用带来的中文字体（开关
    ``BUNDLED_FIGURE_FONTS`` 关掉时才找机器上的：Windows 用装了的中文字体文件，
    Linux 和 macOS 用装了的中日韩字体）。都没有时汉字会被画成空方框，返回
    False，调用方据此回退英文。

    这里只看这种语言固定的图文字；转换时 ``svg_render`` 按整张图里实际出现的
    字符再挑一次字体。图里只有 ASCII 的数和状态词是动态的，所以两者一致。
    """
    from coscreen import svg_render
    characters = "".join(sorted({char for label in _PRISMA_FLOW_LABELS.get(language, {}).values()
                                 for char in label if ord(char) > 127}))
    return svg_render.text_can_be_drawn(characters)


def resolve_figure_language(requested, shown_by_browser: bool = False) -> tuple[str, bool]:
    """用户给的图形语言 → ``(实际绘制的语言, 是否回退)``。

    ``None`` / 空串 → ``("en", False)``。匹配不分大小写，``_`` 视同 ``-``：
    ``en`` 或 ``en-*`` → 英文；``zh`` / ``zh-cn`` / ``zh-hans`` / ``zh-sg`` /
    ``zh-tw`` / ``zh-hant`` / ``zh-hk`` / ``zh-mo`` → ``"zh-CN"``（目前唯一的
    中文图文案）；其余一律 ``("en", True)``——调用方据此给回退提示，绝不报错。

    中文还要求这台机器画得出来（:func:`figure_language_drawable`）：没有可用的
    中文字体时同样回退英文。页面上的 SVG 由浏览器绘制、不经后端转换，调用方
    传 ``shown_by_browser=True`` 时不受此限。
    """
    if requested is None or requested == "":
        return "en", False
    tag = str(requested).replace("_", "-").lower()
    if tag == "en" or tag.startswith("en-"):
        return "en", False
    if tag in ("zh", "zh-cn", "zh-hans", "zh-sg", "zh-tw", "zh-hant",
               "zh-hk", "zh-mo"):
        if shown_by_browser or figure_language_drawable("zh-CN"):
            return "zh-CN", False
        return "en", True
    return "en", True


def _prisma_flow_labels(lang: str) -> dict:
    labels = _PRISMA_FLOW_LABELS.get(lang)
    if labels is None:
        raise ValueError(f"unsupported figure language: {lang!r}")
    return labels


def _prisma_flow_svg_compact(counts: dict, draft_status: str | None,
                             lang: str = "en") -> str:
    """紧凑版式：四框主列 + 右侧排除框（默认版式，行为与历史版本一致）。

    ``counts``：identified / duplicates_removed / records_screened /
    records_excluded / records_included（缺项按 ``—`` 标注，绝不折 0）。B4b-1
    整改 R1：这些数由调用方从**对账格 cells** 派生（见
    ``custom_backend.figure_exports.prisma_counts_from_cells``）；本函数只画。

    可选键：``identified_after_duplicates``（给了就直接用，避免再算一遍）、
    ``reports_sought`` / ``reports_not_retrieved`` / ``reports_assessed`` /
    ``reports_excluded_fulltext`` / ``included_studies`` /
    ``unconfirmed_source_types``。

    ``lang`` 只换文字（:data:`_PRISMA_FLOW_LABELS`），不改版式与数字。
    """
    labels = _prisma_flow_labels(lang)

    def n(key: str) -> str:
        value = counts.get(key)
        return "—" if value is None else str(int(value))

    scoped = 'identification_complete' in counts
    screening_only = scoped and (not counts.get('identification_complete')
                                 or bool(counts.get('identified_other')))
    verified_duplicates = (counts.get('verified_duplicates_removed') if scoped
                           else counts.get('duplicates_removed'))
    after_duplicates = (counts.get("identified_after_duplicates") if not scoped else None)
    if after_duplicates is None and counts.get("identified") is not None and verified_duplicates is not None:
        after_duplicates = int(counts["identified"]) - int(verified_duplicates)
    identification_rows = [
        (labels["identified_scoped"] if scoped else labels["identified"], n("identified")),
        (labels["after_duplicates_scoped"] if scoped else labels["after_duplicates"],
         str(int(after_duplicates)) if after_duplicates is not None else "—"),
    ]
    main_rows = ([] if screening_only else identification_rows) + [(labels["screened"], n("records_screened"))]
    if counts.get("stage2_assessed"):
        main_rows.extend([
            (labels["assessed_second_stage"], n("stage2_assessed")),
            (labels["included_second_stage"], n("stage2_included")),
        ])
    else:
        label = (labels["included_stage1"]
                 if counts.get("stage2_assessed") == 0 else labels["recorded_included"])
        main_rows.append((label, n("records_included")))
    side_rows = [
        (labels["duplicates_scoped"] if scoped else labels["duplicates"],
         "—" if verified_duplicates is None else str(int(verified_duplicates))),
        (labels["excluded_screening"], n("records_excluded")),
    ]
    if screening_only:
        side_rows = [side_rows[1]]
    box_w, box_h, gap = 340.0, 52.0, 46.0
    side_x, side_w = 470.0, 300.0
    width = 800
    # The canvas is 14 px taller than the boxes need, which puts the note below
    # the last box: on its old baseline it crossed the lower border of that box.
    height = int(box_h * len(main_rows) + gap * (len(main_rows) - 1) + 40
                 + (18 if draft_status else 0) + 14)
    svg = _Svg(width, height)
    svg.text(8, 24, labels["summary_title"] if screening_only
             else labels["title"], size=14, bold=True)
    for index, (label, value) in enumerate(main_rows):
        y = 34 + (box_h + gap) * index
        svg.rect(80, y, box_w, box_h)
        svg.text(80 + box_w / 2, y + 21, label, size=11, anchor="middle")
        svg.text(80 + box_w / 2, y + 39, f"n = {value}", size=12, anchor="middle", bold=True)
        if index:
            svg.line(80 + box_w / 2, y - gap, 80 + box_w / 2, y, stroke="#1f364c")
            svg.polygon([(80 + box_w / 2 - 5, y - 8), (80 + box_w / 2 + 5, y - 8),
                         (80 + box_w / 2, y)])
    # 右侧排除框：分别指向第 1→2 行（去重）与第 3→4 行（初筛排除）
    for (label, value), source_row in zip(side_rows, (0,) if screening_only else (0, 2)):
        y = 34 + (box_h + gap) * source_row + box_h / 2
        svg.rect(side_x, y - box_h / 2, side_w, box_h, fill="#f7f7f7")
        svg.text(side_x + side_w / 2, y - 4, label, size=11, anchor="middle")
        svg.text(side_x + side_w / 2, y + 15, f"n = {value}", size=12, anchor="middle", bold=True)
        svg.line(80 + box_w, y, side_x, y, stroke="#1f364c")
        svg.polygon([(side_x - 8, y - 5), (side_x - 8, y + 5), (side_x, y)])
    note = (labels["pathways_omitted"] if screening_only else "") + labels["note"]
    unconfirmed = counts.get("unconfirmed_source_types")
    if isinstance(unconfirmed, int) and unconfirmed > 0:
        note += labels["note_sep"] + labels["unconfirmed"].format(count=unconfirmed)
    footer_y = height - 26 if draft_status else height - 8
    svg.text(8, footer_y, note, size=9, fill="#6a7782")
    if draft_status:
        svg.text(8, height - 8, labels["draft"].format(status=draft_status),
                 size=10, bold=True, fill="#b3261e")
    return svg.render()


def _prisma_flow_line(text: str, size: int = 11, bold: bool = False) -> dict:
    return {"text": text, "size": size, "bold": bold}


def _prisma_flow_box(lines: list, *, fill: str = "#eef3f7",
                     width: float = 440.0, x: float = 40.0) -> dict:
    return {"lines": lines, "h": 18 * len(lines) + 14, "w": width, "x": x,
            "fill": fill}


def _prisma_flow_units(text: str) -> int:
    """文本的显示宽度单位：CJK/全角字形计 2，其余计 1。

    栅格化路径上 CJK 字形是全宽（10px 字号下宽 ≈ 字号本身），拉丁字形约为
    半宽，因此按单位而非字符数估宽才能同时约束中英文，避免长理由溢出侧框。
    """
    total = 0
    for ch in text:
        if ("\u2e80" <= ch <= "\u9fff" or "\uac00" <= ch <= "\ud7af"
                or "\uf900" <= ch <= "\ufaff" or "\ufe30" <= ch <= "\uffef"
                or ch == "\u2014"):
            total += 2
        else:
            total += 1
    return total


#: Lines may not end with one of these (it belongs to what follows), nor start
#: with one of the second set (it belongs to what precedes).
_OPENING = "（〈《「『【〔［([{'\""
_CLOSING = "）〉》」』】〕］)]},.;:?!%\u2019\u201d"


def _prisma_flow_wrap(text: str, max_units: int = 80, max_lines: int = 1) -> list[str]:
    """把文字折成至多 ``max_lines`` 行，每行不超过 ``max_units`` 个显示宽度单位。

    汉字之间、空格之后可以断行（拉丁单词和数字中间不断），行首不落 closing
    标点、行尾不留 opening 标点。折完还有剩余的，在最后一行末尾截断加省略号。
    """
    lines, rest = [], text.strip()
    while rest and len(lines) < max_lines:
        last = len(lines) == max_lines - 1
        room = max_units - 1 if last else max_units
        end = 0
        while end < len(rest) and _prisma_flow_units(rest[:end + 1]) <= room:
            end += 1
        if end == len(rest):
            lines.append(rest)
            break
        cut = _prisma_flow_break(rest, end)
        if last:
            # The rest does not fit: show as much as the line holds and say so.
            if " " in rest[:cut][int(cut * 0.6):]:
                cut = rest.rindex(" ", int(cut * 0.6), cut)
            lines.append(rest[:cut].rstrip() + "…")
            break
        lines.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    return lines or [""]


def _prisma_flow_break(text: str, end: int) -> int:
    """Where the line may end at or before ``end`` (the first character that
    does not fit): after a space, between two CJK characters, but not inside a
    Latin word or number and not before closing punctuation."""
    for index in range(end, 0, -1):
        before, after = text[index - 1], text[index]
        if after in _CLOSING or before in _OPENING:
            continue
        if before.isascii() and after.isascii() and before.isalnum() and after.isalnum():
            continue
        return index
    return end


def _prisma_flow_row(text: str, max_units: int = 80, max_lines: int = 1) -> list[dict]:
    """逐理由/逐来源行（10px）。超过 ``max_units`` 显示宽度的文字折成至多
    ``max_lines`` 行，再多就在末尾截断加省略号，避免溢出侧框。"""
    return [_prisma_flow_line(piece, 10)
            for piece in _prisma_flow_wrap(text, max_units, max_lines)]


def _prisma_flow_draw(main: list, side: dict, notes: list,
                      draft_status: str | None, labels: dict) -> str:
    """主列 + 侧框 + 底注的共用绘制（宽 1040，高随内容；箭头与连线）。"""
    top, gap_min = 44.0, 52.0
    gaps = [max(gap_min, (side[i]["h"] + 14 if i in side else 0))
            for i in range(len(main) - 1)]
    footer = 16 * len(notes) + (34 if draft_status else 12)
    height = int(top + sum(item["h"] for item in main) + sum(gaps) + footer)
    svg = _Svg(1040, height)
    svg.text(40, 24, labels["title"], size=14, bold=True)
    tops, y = [], top
    for index, item in enumerate(main):
        tops.append(y)
        svg.rect(item["x"], y, item["w"], item["h"], fill=item["fill"])
        for offset, entry in enumerate(item["lines"]):
            svg.text(item["x"] + item["w"] / 2, y + 18 + 18 * offset, entry["text"],
                     size=entry["size"], anchor="middle", bold=entry["bold"])
        if index:
            prev = tops[index - 1]
            svg.line(item["x"] + item["w"] / 2, prev + main[index - 1]["h"],
                     item["x"] + item["w"] / 2, y, stroke="#1f364c")
            svg.polygon([(item["x"] + item["w"] / 2 - 5, y - 8),
                         (item["x"] + item["w"] / 2 + 5, y - 8),
                         (item["x"] + item["w"] / 2, y)])
        y += item["h"] + (gaps[index] if index < len(gaps) else 0)
    for index, item in side.items():
        upper, lower = tops[index] + main[index]["h"], tops[index + 1]
        mid = (upper + lower) / 2
        svg.rect(item["x"], mid - item["h"] / 2, item["w"], item["h"], fill=item["fill"])
        for offset, entry in enumerate(item["lines"]):
            svg.text(item["x"] + item["w"] / 2, mid - item["h"] / 2 + 18 + 18 * offset,
                     entry["text"], size=entry["size"], anchor="middle", bold=entry["bold"])
        svg.line(main[index]["x"] + main[index]["w"], mid, item["x"], mid,
                 stroke="#1f364c")
        svg.polygon([(item["x"] - 8, mid - 5), (item["x"] - 8, mid + 5), (item["x"], mid)])
    note_y = height - footer + 16
    for note in notes:
        svg.text(40, note_y, note, size=9, fill="#6a7782")
        note_y += 16
    if draft_status:
        svg.text(40, height - 10, labels["draft"].format(status=draft_status),
                 size=10, bold=True, fill="#b3261e")
    return svg.render()


def _prisma_flow_svg_stage1(counts: dict, draft_status: str | None,
                            lang: str) -> str:
    """无第二阶段的短版式：识别 → 去重后 → 筛选 → 纳入（题录/摘要标签）。"""
    labels = _prisma_flow_labels(lang)

    def num(value):
        return "—" if value is None else str(int(value))

    after = counts.get("identified_after_duplicates")
    if (after is None and counts.get("identified") is not None
            and counts.get("duplicates_removed") is not None):
        after = int(counts["identified"]) - int(counts["duplicates_removed"])
    main = [
        _prisma_flow_box([_prisma_flow_line(labels["identified"]),
                          _prisma_flow_line(labels["n"].format(n=num(counts.get("identified"))), 12, True)]),
        _prisma_flow_box([_prisma_flow_line(labels["after_duplicates"]),
                          _prisma_flow_line(labels["n"].format(n=num(after)), 12, True)]),
        _prisma_flow_box([_prisma_flow_line(labels["screened"]),
                          _prisma_flow_line(labels["n"].format(n=num(counts.get("records_screened"))), 12, True)]),
        _prisma_flow_box([_prisma_flow_line(labels["included_stage1"]),
                          _prisma_flow_line(labels["n"].format(n=num(counts.get("records_included"))), 12, True)]),
    ]
    side = {
        0: _prisma_flow_box(
            [_prisma_flow_line(labels["duplicates"]),
             _prisma_flow_line(labels["n"].format(n=num(counts.get("duplicates_removed"))), 12, True)],
            fill="#f7f7f7", width=460.0, x=540.0),
        2: _prisma_flow_box(
            [_prisma_flow_line(labels["excluded_screening"]),
             _prisma_flow_line(labels["n"].format(n=num(counts.get("records_excluded"))), 12, True),
             _prisma_flow_line(labels["removed_other"]),
             _prisma_flow_line(labels["n"].format(n=num(counts.get("removed_before_screening"))), 12, True)],
            fill="#f7f7f7", width=460.0, x=540.0),
    }
    return _prisma_flow_draw(main, side, [labels["note"]], draft_status, labels)


def _prisma_flow_mapping(labels: dict, reports, studies) -> str:
    """「2 份报告对应 1 项研究」这一行；英文的名词和动词跟着单复数走。"""
    text = labels["map_many"].format(reports=int(reports), studies=int(studies))
    if int(reports) == 1:
        text = text.replace("1 reports correspond", "1 report corresponds")
    return text.replace("1 studies", "1 study") if int(studies) == 1 else text


def _prisma_flow_svg_extended(counts: dict, draft_status: str | None,
                              lang: str) -> str:
    """扩展版式：主列六框 + 右侧四框 + 底注（存储格数值照画，未知画破折号）。"""
    labels = _prisma_flow_labels(lang)
    dash = "—"
    # 旧形态稿件计数（无对账格）的第二阶段键名不同：同语义键补齐，格口径
    # （reports_* / records_included）优先，绝不覆盖已知的数。
    if counts.get("reports_assessed") is None:
        counts = {**counts, "reports_assessed": counts.get("stage2_assessed")}
    if counts.get("records_included") is None:
        counts = {**counts, "records_included": counts.get("stage2_included")}

    def num(value):
        return dash if value is None else str(int(value))

    def pathways(db, other):
        if (other or 0) == 0:
            return []
        return [_prisma_flow_line(labels["pathways"].format(db=num(db), other=num(other)), 10)]

    def reason_rows(rows):
        # A long exclusion reason gets two lines; only a longer one is cut.
        return [line for row in rows or []
                for line in _prisma_flow_row(f"{row.get('reason', '')}: n = {num(row.get('n'))}",
                                             max_lines=2)]

    # ---- 主列 ------------------------------------------------------------
    identified_rows = counts.get("identified_rows_db") or []
    other_rows = counts.get("identified_rows_other") or []
    first = [_prisma_flow_line(labels["identified_db"] if identified_rows
                               else labels["identified"])]
    for row in identified_rows:
        first.extend(_prisma_flow_row(f"{row.get('name', '')}: n = {num(row.get('n'))}"))
    if other_rows:
        first.append(_prisma_flow_line(labels["identified_other"]))
        for row in other_rows:
            first.extend(_prisma_flow_row(f"{row.get('name', '')}: n = {num(row.get('n'))}"))
    if (counts.get("identified_other") or 0) != 0 or other_rows:
        first.append(_prisma_flow_line(labels["pathways"].format(
            db=num(counts.get("identified_db")),
            other=num(counts.get("identified_other"))), 10))
    first.append(_prisma_flow_line(labels["n"].format(n=num(counts.get("identified"))), 12, True))
    after_duplicates = counts.get("identified_after_duplicates")
    if (after_duplicates is None and counts.get("identified") is not None):
        removed = counts.get("verified_duplicates_removed")
        if removed is None:
            removed = counts.get("duplicates_removed")
        if removed is not None:
            after_duplicates = int(counts["identified"]) - int(removed)
    main = [
        _prisma_flow_box(first),
        _prisma_flow_box([_prisma_flow_line(labels["after_duplicates"]),
                          _prisma_flow_line(labels["n"].format(n=num(after_duplicates)), 12, True)]),
        _prisma_flow_box([_prisma_flow_line(labels["screened"]),
                          *pathways(counts.get("screened_db"), counts.get("screened_other")),
                          _prisma_flow_line(labels["n"].format(n=num(counts.get("records_screened"))), 12, True)]),
        _prisma_flow_box([_prisma_flow_line(labels["sought"]),
                          *pathways(counts.get("sought_db"), counts.get("sought_other")),
                          _prisma_flow_line(labels["n"].format(n=num(counts.get("reports_sought"))), 12, True)]),
        _prisma_flow_box([_prisma_flow_line(labels["assessed"]),
                          *pathways(counts.get("assessed_db"), counts.get("assessed_other")),
                          _prisma_flow_line(labels["n"].format(n=num(counts.get("reports_assessed"))), 12, True),
                          _prisma_flow_line(labels["assessed_hint"], 9)]),
    ]
    reports = counts.get("records_included")
    studies = counts.get("included_studies")
    last = [_prisma_flow_line(labels["included_reports"]),
            _prisma_flow_line(labels["n"].format(n=num(reports)), 12, True),
            _prisma_flow_line(labels["reports_hint"], 9),
            _prisma_flow_line(labels["included_studies"]),
            _prisma_flow_line(labels["n"].format(n=num(studies)), 12, True),
            _prisma_flow_line(labels["studies_hint"], 9)]
    if reports and studies is not None:
        last.append(_prisma_flow_line(
            _prisma_flow_mapping(labels, reports, studies)
            if int(reports) != int(studies) else labels["map_one"], 10))
    main.append(_prisma_flow_box(last))

    # ---- 右侧四框 --------------------------------------------------------
    not_retrieved_state = counts.get("not_retrieved_state")
    not_retrieved = [_prisma_flow_line(labels["not_retrieved"]),
                     *pathways(counts.get("not_retrieved_db"), counts.get("not_retrieved_other")),
                     _prisma_flow_line(labels["n"].format(
                         n=num(counts.get("not_retrieved_db"))
                         if not_retrieved_state == "known" else dash), 12, True)]
    if not_retrieved_state == "not_applicable":
        not_retrieved.append(_prisma_flow_line(labels["not_applicable"], 9))
    elif not_retrieved_state == "unknown":
        not_retrieved.append(_prisma_flow_line(labels["not_recorded"], 9))
    screening_excluded = counts.get("records_excluded")
    screening_lines = [_prisma_flow_line(labels["excluded_screening"]),
                       *pathways(counts.get("excluded_screening_db"), counts.get("excluded_screening_other")),
                       _prisma_flow_line(labels["n"].format(n=num(screening_excluded)), 12, True)]
    screening_lines += reason_rows(counts.get("screening_reasons"))
    if (screening_excluded or 0) > 0 and not counts.get("screening_reasons") \
            and counts.get("fields_provided"):
        screening_lines.append(_prisma_flow_line(labels["reasons_not_recorded"], 10))
    screening_lines.append(_prisma_flow_line(labels["removed_other"]))
    screening_lines.append(_prisma_flow_line(
        labels["n"].format(n=num(counts.get("removed_before_screening"))), 12, True))
    fulltext_excluded = counts.get("reports_excluded_fulltext")
    fulltext_lines = [_prisma_flow_line(labels["excluded_fulltext"]),
                      *pathways(counts.get("excluded_fulltext_db"), counts.get("excluded_fulltext_other")),
                      _prisma_flow_line(labels["n"].format(n=num(fulltext_excluded)), 12, True)]
    fulltext_lines += reason_rows(counts.get("fulltext_reasons"))
    if (fulltext_excluded or 0) > 0 and not counts.get("fulltext_reasons") \
            and counts.get("fields_provided"):
        fulltext_lines.append(_prisma_flow_line(labels["reasons_not_recorded"], 10))
    side = {
        0: _prisma_flow_box(
            [_prisma_flow_line(labels["duplicates"]),
             *pathways(counts.get("duplicates_db"), counts.get("duplicates_other")),
             _prisma_flow_line(labels["n"].format(n=num(counts.get("duplicates_removed"))), 12, True)],
            fill="#f7f7f7", width=460.0, x=540.0),
        2: _prisma_flow_box(screening_lines, fill="#f7f7f7", width=460.0, x=540.0),
        3: _prisma_flow_box(not_retrieved, fill="#f7f7f7", width=460.0, x=540.0),
        4: _prisma_flow_box(fulltext_lines, fill="#f7f7f7", width=460.0, x=540.0),
    }

    # ---- 底注：等式闭合检查 + 状态注记 -----------------------------------
    notes = []
    sought = counts.get("reports_sought")
    screened = counts.get("records_screened")
    excluded_screening = counts.get("records_excluded")
    assessed = counts.get("reports_assessed")
    excluded_fulltext = counts.get("reports_excluded_fulltext")
    nr_db, nr_other = counts.get("not_retrieved_db"), counts.get("not_retrieved_other")
    not_retrieved = None if nr_db is None or nr_other is None \
        else int(nr_db) + int(nr_other)
    if (None not in (sought, screened, excluded_screening)
            and sought != int(screened) - int(excluded_screening)):
        notes.append(labels["equation"].format(
            expr=labels["eq_sought"],
            left=str(int(screened) - int(excluded_screening)), right=str(int(sought))))
    if (None not in (sought, not_retrieved, assessed)
            and assessed != sought - not_retrieved):
        notes.append(labels["equation"].format(
            expr=labels["eq_assessed"],
            left=str(int(sought) - int(not_retrieved)), right=str(int(assessed))))
    if (None not in (assessed, excluded_fulltext, reports)
            and reports != int(assessed) - int(excluded_fulltext)):
        notes.append(labels["equation"].format(
            expr=labels["eq_included"],
            left=str(int(assessed) - int(excluded_fulltext)), right=str(int(reports))))
    if counts.get("has_studies_cell") is False:
        notes.append(labels["studies_not_recorded"])
    elif counts.get("study_pending_issue"):
        notes.append(labels["studies_pending"].format(
            count=counts.get("pending_report_count") or 0))
    unconfirmed = counts.get("unconfirmed_source_types")
    if isinstance(unconfirmed, int) and unconfirmed > 0:
        notes.append(labels["unconfirmed"].format(count=unconfirmed))
    notes.append(labels["note"])
    return _prisma_flow_draw(main, side, notes, draft_status, labels)


def svg_to_png(svg: str, output_width: int = 1560) -> bytes:
    """SVG → PNG（cairosvg 延迟导入；不可用/失败抛 ManuscriptError 由调用方降级）。"""
    try:
        from coscreen.svg_render import svg_to_png as render
        return render(svg.encode("utf-8"), output_width)
    except Exception as exc:
        raise ManuscriptError(f"SVG→PNG 转换失败：{exc}") from exc


# ---------------------------------------------------------------------------
# 章节内容生成（content_source → 构建器）
# ---------------------------------------------------------------------------


def _missing(source: str) -> dict:
    return {"paragraphs": [_MISSING_NOTE.format(source=source)], "preformatted": [],
            "table": None, "figure": None, "placeholder": False}


def _ok(paragraphs: list[str], preformatted: list[str] | None = None,
        table: dict | None = None, figure: dict | None = None) -> dict:
    return {"paragraphs": [p for p in paragraphs if p],
            "preformatted": preformatted or [], "table": table,
            "figure": figure, "placeholder": False}


def _placeholder() -> dict:
    return {"paragraphs": [PLACEHOLDER_NOTE], "preformatted": [], "table": None,
            "figure": None, "placeholder": True}


def _protocol(data: dict) -> dict | None:
    protocol = data.get("protocol")
    return protocol if isinstance(protocol, dict) else None


def _section_title(data: dict) -> dict:
    protocol = _protocol(data)
    task = data.get("task") or {}
    text = (protocol or {}).get("title") or task.get("display_name") or "[Untitled review]"
    return _ok([str(text)])


def _section_abstract(data: dict) -> dict:
    syntheses = [s for s in data.get("syntheses") or [] if isinstance(s, dict)]
    done = [s for s in syntheses if s.get("result")]
    if not done:
        return _missing("from_synthesis_summary")
    lines = []
    for item in done:
        result = item["result"]
        lines.append(
            f"{item['outcome']} ({item['timepoint'] or 'no time point'}, "
            f"{item['measure']}, k = {result.get('n_studies')}): "
            f"pooled {_num(result.get('pooled'))} "
            f"(95% CI {_num(result.get('ci_low'))} to {_num(result.get('ci_high'))}).")
    intro = (f"Background and objectives: see the protocol and introduction. "
             f"Methods: {len(done)} synthesis stratum/strata were pooled by "
             f"inverse-variance meta-analysis in "
             f"{(data.get('software') or {}).get('name', 'ReviewFlow')}. Results: ")
    return _ok([intro + " ".join(lines)])


def _section_introduction(data: dict) -> dict:
    protocol = _protocol(data)
    if not protocol:
        return _missing("from_protocol_background")
    paragraphs = []
    question = str(protocol.get("research_question") or "").strip()
    if question:
        paragraphs.append(f"The research question was: {question}")
    pico = protocol.get("pico")
    if isinstance(pico, list) and pico:
        parts = []
        for element in pico:
            if not isinstance(element, dict):
                continue
            value = str(element.get("value") or "").strip()
            if not value and not (element.get("synonyms") or element.get("mesh_terms")):
                continue
            label = str(element.get("label") or element.get("key") or "").strip()
            parts.append(f"{label or 'element'}: {value or '(terms only)'}")
        if parts:
            paragraphs.append("The review question was structured by PICO — " +
                              "; ".join(parts) + ".")
    if not paragraphs:
        return _missing("from_protocol_background")
    paragraphs.append(
        "[Expand with background and rationale from the protocol — fill in manually.]")
    return _ok(paragraphs)


def _section_methods_search(data: dict) -> dict:
    protocol = _protocol(data)
    strategies = (protocol or {}).get("search_strategies")
    if not (isinstance(strategies, list) and strategies):
        return _missing("from_protocol_search")
    paragraphs = [
        "The protocol records the following search strategies:",
        "[Report the databases, platforms, dates and final queries actually searched "
        "by the review authors — fill in manually.]"]
    preformatted = []
    for strategy in strategies:
        if not isinstance(strategy, dict):
            continue
        database = str(strategy.get("database") or "unknown").capitalize()
        query = str(strategy.get("query_string") or "").strip()
        lines = query.count("\n") + 1 if query else 0
        preformatted.append(f"-- {database} ({lines} line(s)) --\n{query or '(empty)'}")
    if not preformatted:
        return _missing("from_protocol_search")
    return _ok(paragraphs, preformatted=preformatted)


def _prisma_counts(data: dict) -> dict | None:
    """稿件用的流程计数：**优先从对账格 ``prisma_cells`` 派生**（B4b-1 R1）。

    旧调用方只给 ``data["prisma"]``（旧字段派生）时按原样用，保持既有直接
    调用用例（``build_manuscript({"prisma": counts})``）不变；``_collect_manuscript_data``
    两者都给，此时**格口径胜出**——否则图形/正文的已筛选数会漏掉其他来源。
    """
    cells = data.get("prisma_cells")
    if isinstance(cells, list) and cells:
        # ``prisma_fields`` / ``prisma_issues``（冻结快照或当前状态的另两段载荷）
        # 只补充展示信息（逐来源行、排除理由行）；数值仍只读对账格。
        return prisma_counts_from_cells(cells, data.get("prisma_fields"),
                                        data.get("prisma_issues"))
    if "prisma_cells" in data:
        # S3（R2）fail-closed：调用方**给过** cells 但为空（状态/逐格取不到）时
        # 不得回退旧 ``fields`` 口径——否则正文数字与图/指标页不一致，且不带草稿
        # 标注。旧调用方完全不传 ``prisma_cells`` 键（只给 ``prisma``）时照旧。
        return None
    counts = data.get("prisma")
    return counts if isinstance(counts, dict) else None


def _draft_note(data: dict) -> str | None:
    """未核对时的草稿说明（R1 / P06）；无 ``review_status`` 或已 current → None。"""
    status = data.get("review_status")
    if status in (None, "current"):
        return None
    return (f"DRAFT — counts not verified (review_status: {status}). "
            "Freeze a PRISMA snapshot before citing these numbers.")


def _section_methods_screening(data: dict) -> dict:
    counts = _prisma_counts(data)
    if not counts:
        # S3（R2）fail-closed：取不到逐格时正文留占位，但仍标草稿（状态未知
        # 不能被读成「已核对」）。
        section = _missing("from_prisma_flow")
        draft = _draft_note(data)
        if draft:
            section["paragraphs"] = [draft, *section["paragraphs"]]
        return section

    def shown(key: str) -> str:
        """未知（``null``）在正文里写 unknown，绝不折 0（R1）。"""
        value = counts.get(key)
        return "an unknown number of" if value is None else str(int(value))

    scoped = 'identification_complete' in counts
    if scoped and not counts['identification_complete']:
        sentences = ["Identification and duplicate counts require source confirmation."]
    elif scoped:
        sentences = [f"Database and register searching identified {counts['identified']} records.",
                     f"{counts['verified_duplicates_removed']} database/register duplicate records were removed before screening."]
        if counts.get('identified_other'):
            sentences.append(f"Other sources identified {counts['identified_other']} records.")
    else:
        sentences = [f"Database searching identified {shown('identified')} records.",
                     f"{shown('duplicates_removed')} duplicate records were removed before screening."]
    sentences.extend([
        f"{shown('records_screened')} records were screened on title and "
        f"abstract, of which {shown('records_excluded')} were excluded."])
    if counts.get('personal_decisions'):
        sentences.append("Screening counts reflect the current reviewer's decisions.")
    if counts.get('screening_incomplete'):
        sentences.append("Screening is incomplete; these counts are provisional.")
    stage2_assessed = counts.get("stage2_assessed")
    if stage2_assessed:
        sentences.append(
            f"{int(stage2_assessed)} reports were assessed at the second screening stage; "
            f"{shown('stage2_included')} were included.")
    elif stage2_assessed == 0:
        sentences.append(
            f"{shown('records_included')} records were included at "
            "title/abstract screening; no second-stage decisions were recorded.")
    else:
        sentences.append(
            f"{shown('records_included')} records were recorded as included; "
            "the assessment stage was not supplied.")
    paragraphs = [" ".join(sentences)]
    draft = _draft_note(data)
    if draft:
        paragraphs.insert(0, draft)
    paragraphs.append(
        "[Describe the screening process, dual screening and arbitration as "
        "actually performed — fill in manually.]")
    return _ok(paragraphs)


def _section_methods_data(data: dict) -> dict:
    extraction = data.get("extraction")
    if not (isinstance(extraction, dict) and extraction.get("n_effects")):
        return _missing("from_extraction_summary")
    measures = sorted({str(m) for m in extraction.get("measures") or [] if m})
    entry_methods = sorted({str(m) for m in extraction.get("entry_methods") or [] if m})
    sentences = [
        f"Data extraction was performed with ReviewFlow structured extraction templates; "
        f"{int(extraction.get('n_effects') or 0)} effect estimates were extracted across "
        f"{int(extraction.get('n_studies') or 0)} studies."]
    if measures:
        sentences.append(f"Effect measures used: {', '.join(measures)}.")
    if entry_methods:
        sentences.append(f"Entry methods used: {', '.join(entry_methods)}.")
    return _ok([" ".join(sentences),
                "[Describe extracted variables, pilot testing and disagreement "
                "resolution — fill in manually.]"])


_ROB_FRAMEWORK_NAMES = {
    "RoB 2": "the Cochrane Risk of Bias 2 (RoB 2) tool",
    "ROBINS-I": "the Risk Of Bias In Non-randomized Studies - of Interventions "
                "(ROBINS-I) tool",
    "QUADAS-2": "the Quality Assessment of Diagnostic Accuracy Studies 2 (QUADAS-2) tool",
}


def _rob_summary(data: dict) -> dict | None:
    rob = data.get("rob")
    return rob if isinstance(rob, dict) else None


def _section_methods_rob(data: dict) -> dict:
    rob = _rob_summary(data)
    if not rob or not rob.get("n_assessments"):
        return _missing("from_rob_summary")
    frameworks = rob.get("frameworks") or {}
    if frameworks:
        described = ", ".join(
            f"{_ROB_FRAMEWORK_NAMES.get(name, name)} ({count} assessment(s))"
            for name, count in sorted(frameworks.items()))
        sentence = f"Risk of bias was assessed using {described}."
    else:
        sentence = "Risk of bias was assessed within ReviewFlow."
    return _ok([sentence,
                f"In total {int(rob.get('n_assessments') or 0)} risk-of-bias assessments "
                "were recorded.",
                "[Describe domain-level judgements and the overall judgement rule — "
                "fill in manually.]"])


def _section_methods_synthesis(data: dict) -> dict:
    syntheses = [s for s in data.get("syntheses") or [] if isinstance(s, dict)]
    if not syntheses:
        return _missing("from_analysis_parameters")
    software = data.get("software") or {}
    paragraphs = []
    distinct = {(s.get("model"), s.get("ci_method")) for s in syntheses}
    for item in syntheses:
        result = item.get("result") or {}
        params = {
            "model": item.get("model"),
            "ci_method": item.get("ci_method"),
            "i2": result.get("i2_percent"),
            "publication_bias_test": "egger" if item.get("egger") else None,
            "software_name": software.get("name", "ReviewFlow"),
            "software_version": software.get("version", "1.0"),
        }
        paragraph = generate_methods_paragraph(params)
        if len(distinct) > 1 or len(syntheses) > 1:
            label = (f"{item.get('comparison')} / {item.get('outcome')}"
                     f"{' (' + item['timepoint'] + ')' if item.get('timepoint') else ''}")
            paragraph = f"For {label}: {paragraph}"
        paragraphs.append(paragraph)
    paragraphs.append(
        "[Report sensitivity analyses (leave-one-out, HKSJ), subgroups and "
        "meta-regression as actually performed — fill in manually.]")
    return _ok(paragraphs)


def _count(count, singular: str, plural: str | None = None) -> str:
    """``"3 reports"`` / ``"1 report"`` / ``"an unknown number of reports"``."""
    if count is None:
        return "an unknown number of " + (plural or singular + "s")
    return f"{int(count)} " + (singular if int(count) == 1 else (plural or singular + "s"))


def _retrieval_sentence(counts: dict) -> str | None:
    """One sentence with the reports sought, not retrieved and assessed.

    PRISMA 2020 names the three counts between screening and the full-text
    assessment. It is left out for counts that do not come with the number of
    reports sought (the figure shapes of older manuscripts).
    """
    sought = counts.get("reports_sought")
    if sought is None:
        return None
    not_retrieved = counts.get("reports_not_retrieved")
    assessed = counts.get("reports_assessed")
    if assessed is None:
        assessed = counts.get("stage2_assessed")
    missing = ""
    if not_retrieved is not None:
        missing = (f", {int(not_retrieved)} of which "
                   f"{'was' if int(not_retrieved) == 1 else 'were'} not retrieved")
    return (f"{_count(sought, 'report').capitalize()} "
            f"{'was' if int(sought) == 1 else 'were'} sought for retrieval{missing}, "
            f"and {_count(assessed, 'report')} "
            f"{'was' if assessed == 1 else 'were'} assessed for eligibility.")


def _section_results_flow(data: dict) -> dict:
    counts = _prisma_counts(data)
    if not counts:
        # S3（R2）：同上——占位 + 草稿说明，不回退旧口径出数。
        section = _missing("from_prisma_counts")
        draft = _draft_note(data)
        if draft:
            section["paragraphs"] = [draft, *section["paragraphs"]]
        return section

    def cell_value(key: str):
        """表格格：未知写空串（不填 0、不臆造，沿用既有表格约定）。"""
        value = counts.get(key)
        return "" if value is None else int(value)

    scoped = 'identification_complete' in counts
    def display(value):
        return "—" if value is None else int(value)
    identified = counts.get('identified') if scoped else counts.get('identified')
    duplicates = counts.get('verified_duplicates_removed') if scoped else counts.get('duplicates_removed')
    rows = [["Database/register records identified" if scoped else "Records identified", display(identified)],
            ["Database/register duplicate records removed" if scoped else "Duplicate records removed", display(duplicates)],
            ["Records screened", cell_value("records_screened")],
            ["Records excluded at screening", cell_value("records_excluded")],
            ["Records included", cell_value("records_included")]]
    if scoped:
        rows.insert(2, ["Other-source records identified", display(counts.get('identified_other'))])
    if counts.get("stage2_assessed") is not None:
        rows.append(["Reports assessed at second stage",
                     cell_value("stage2_assessed")])
        rows.append(["Reports included at second stage",
                     cell_value("stage2_included")])
    table = {"columns": ["Stage", "Records"], "rows": rows}
    figure = None
    if scoped or counts.get("identified") is not None:
        # 图形选项随数据传入：``figure_layout``（默认紧凑）与 ``figure_lang``
        # （不可用的语言回退英文，不报错）。表格与正文不受影响。
        layout = data.get("figure_layout") or "compact"
        if layout not in PRISMA_FLOW_LAYOUTS:
            raise ManuscriptError(
                f"未知流程图版式 {layout!r}；合法取值：{list(PRISMA_FLOW_LAYOUTS)}。")
        language, _fell_back = resolve_figure_language(data.get("figure_lang"))
        svg = prisma_flow_svg(
            counts,
            draft_status=(data.get("review_status")
                          if data.get("review_status") not in (None, "current") else None),
            lang=language, layout=layout)
        figure = {"name": "prisma-flow", "alt": ("Screening summary diagram" if scoped
                  and (not counts.get('identification_complete') or counts.get('identified_other'))
                  else "PRISMA 2020 study flow diagram"),
                  "svg": svg}
    paragraphs = ["The study flow is summarised below."]
    sentence = _retrieval_sentence(counts)
    if sentence:
        # The reasons for exclusion stay in the figure; the three counts are
        # named here because the figure omits them in its compact layout.
        paragraphs.append(sentence)
    if counts.get('personal_decisions'):
        paragraphs.append("Screening counts reflect the current reviewer's decisions.")
    if counts.get('screening_incomplete'):
        paragraphs.append("Screening is incomplete; these counts are provisional.")
    if scoped and (not counts.get('identification_complete') or counts.get('identified_other')):
        paragraphs.append("The figure shows screening only; identification pathways are not shown.")
    draft = _draft_note(data)
    if draft:
        paragraphs.insert(0, draft)
    return _ok(paragraphs, table=table, figure=figure)


def _median_label(years: list[int]) -> str:
    """排序后年份列表的中位数文案（review67 L-26）。

    偶数个年份取中间两数均值（两数之和为奇数时形如 ``2001.5``）；
    奇数个年份仍是正中那一年。只用于成句展示，不参与任何数值计算。
    """
    mid = len(years) // 2
    if len(years) % 2:
        return str(years[mid])
    total = years[mid - 1] + years[mid]
    return str(total // 2) if total % 2 == 0 else f"{total / 2:.1f}"


def _section_results_characteristics(data: dict) -> dict:
    """研究特征：**只用纳入集合**（B4b-1 / D1-11）。

    优先取 ``included_articles``（纳入报告，已排除已归档报告）；旧调用方只给
    ``articles`` 时按原样读（保持既有直接调用用例不变）。句首的数字与「纳入」
    语义一致：这是纳入研究/报告的特征描述，不是检索到的题录数。
    """
    source = data.get("included_articles")
    if source is None:
        source = data.get("articles")
    articles = [a for a in source or [] if isinstance(a, dict)]
    if not articles:
        return _missing("from_bibliometrics")
    years = sorted(int(a["year"]) for a in articles
                   if isinstance(a.get("year"), int) or
                   (isinstance(a.get("year"), str) and str(a["year"]).isdigit()))
    journals: dict[str, int] = {}
    for article in articles:
        journal = str(article.get("journal") or "").strip()
        if journal:
            journals[journal] = journals.get(journal, 0) + 1
    # 纳入集合的条数即纳入报告数（B4b-1 行为变更）：旧文案「unique records …
    # review library」描述的是库内题录，与本节「纳入研究特征」的标题不符，且
    # 曾让读者把检索题录数误当纳入数。改述为纳入报告数。
    sentences = [f"{len(articles)} included report(s) were described in this review."]
    if years:
        # review67 L-26：偶数个年份取中间两数均值——此前直接取上中位
        # （years[len//2]）会让稿件统计句的 median 偏差一年。
        sentences.append(f"Publication years ranged from {years[0]} to {years[-1]} "
                         f"(median {_median_label(years)}).")
    rows = [[journal, count] for journal, count in
            sorted(journals.items(), key=lambda kv: (-kv[1], kv[0]))[:10]]
    table = {"columns": ["Journal", "Records"], "rows": rows} if rows else None
    if journals:
        top = ", ".join(f"{name} ({count})" for name, count in rows[:5])
        sentences.append(f"Most frequent journals: {top}.")
    paragraphs = [" ".join(sentences),
                  "[Add the study characteristics table of included studies — "
                  "fill in manually.]"]
    return _ok(paragraphs, table=table)


def _rob_overall_counts(rob: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for judgement, count in (rob.get("overall_counts") or {}).items():
        try:
            counts[str(judgement)] = int(count)
        except (TypeError, ValueError):
            continue
    return counts


def _section_results_rob(data: dict) -> dict:
    rob = _rob_summary(data)
    if not rob or not rob.get("n_assessments"):
        return _missing("from_rob_results")
    counts = _rob_overall_counts(rob)
    if not counts:
        return _ok(["Risk-of-bias assessments were recorded but no overall judgements "
                    "could be aggregated."])
    rows = [[judgement, count] for judgement, count in
            sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    table = {"columns": ["Overall risk-of-bias judgement", "Assessments"], "rows": rows}
    summary = ", ".join(f"{judgement}: {count}" for judgement, count in rows)
    return _ok([f"Overall risk-of-bias judgements across the latest assessment per "
                f"study — {summary}."], table=table)


def _section_results_synthesis(data: dict) -> dict:
    syntheses = [s for s in data.get("syntheses") or [] if isinstance(s, dict)]
    if not syntheses:
        return _missing("from_synthesis_results")
    paragraphs = []
    table_rows = []
    figures = []
    for item in syntheses:
        label = (f"{item.get('comparison')} / {item.get('outcome')}"
                 f"{' (' + item['timepoint'] + ')' if item.get('timepoint') else ''}")
        result = item.get("result")
        if not result:
            error = item.get("error") or "result unavailable"
            paragraphs.append(f"{label}: synthesis not performed ({error}).")
            table_rows.append([label, item.get("measure", ""), "—", "—", "—"])
            continue
        paragraphs.append(
            f"{label}: pooled {item.get('measure')} = {_num(result.get('pooled'))} "
            f"(95% CI {_num(result.get('ci_low'))} to {_num(result.get('ci_high'))}; "
            f"k = {result.get('n_studies')}; {result.get('model')} model, "
            f"{result.get('method')}).")
        table_rows.append([label, item.get("measure", ""),
                           _num(result.get("pooled")),
                           f"{_num(result.get('ci_low'))} to {_num(result.get('ci_high'))}",
                           result.get("n_studies")])
        figures.append({"name": f"forest-{len(figures) + 1}",
                        "alt": f"Forest plot for {label}",
                        "svg": forest_plot_svg(result, title=label)})
    table = {"columns": ["Comparison / outcome", "Measure", "Pooled estimate",
                         "95% CI", "Studies"],
             "rows": table_rows}
    # 多个森林图：取第一幅作为本节图（其余作为附加段落注记，渲染层逐幅输出）
    section = _ok(paragraphs, table=table, figure=figures[0] if figures else None)
    section["extra_figures"] = figures[1:]  # type: ignore[typeddict-unknown-key]
    return section


def _section_results_grade(data: dict) -> dict:
    grade = data.get("grade")
    if not (isinstance(grade, dict) and grade.get("n_assessments")):
        return _missing("from_grade_assessments")
    sof = grade.get("sof")
    if not (isinstance(sof, dict) and sof.get("rows")):
        return _ok([f"{int(grade['n_assessments'])} GRADE assessments were saved; "
                    "the Summary of Findings table could not be rebuilt from them."])
    table = {"columns": [str(c) for c in sof.get("columns") or []],
             "rows": [[str(cell) for cell in row] for row in sof["rows"]]}
    return _ok(["The certainty of the evidence was rated with GRADE; the Summary of "
                "Findings table follows."], table=table)


def _section_results_heterogeneity(data: dict) -> dict:
    syntheses = [s for s in data.get("syntheses") or []
                 if isinstance(s, dict) and s.get("result")]
    if not syntheses:
        return _missing("from_i2_tau")
    rows = []
    paragraphs = []
    for item in syntheses:
        result = item["result"]
        label = f"{item.get('comparison')} / {item.get('outcome')}"
        if item.get("timepoint"):
            label += f" ({item['timepoint']})"
        tau2 = result.get("tau2")
        rows.append([label, f"{_num(result.get('i2_percent'))}%", _num(tau2),
                     _num(result.get("q")), result.get("q_df"),
                     _num(result.get("q_p"))])
        sentence = (f"{label}: I² = {_num(result.get('i2_percent'))}%")
        if tau2 is not None:
            sentence += f", τ² = {_num(tau2)}"
        sentence += f", Q({result.get('q_df')}) = {_num(result.get('q'))}, " \
                    f"p = {_num(result.get('q_p'))}."
        paragraphs.append(sentence)
    table = {"columns": ["Comparison / outcome", "I²", "τ²", "Q", "df", "p"],
             "rows": rows}
    return _ok(paragraphs, table=table)


def _section_results_publication_bias(data: dict) -> dict:
    syntheses = [s for s in data.get("syntheses") or [] if isinstance(s, dict)]
    if not syntheses:
        return _missing("from_funnel_tests")
    paragraphs = []
    for item in syntheses:
        label = f"{item.get('comparison')} / {item.get('outcome')}"
        if item.get("timepoint"):
            label += f" ({item['timepoint']})"
        egger = item.get("egger")
        if isinstance(egger, dict) and egger.get("egger_p") is not None:
            paragraphs.append(
                f"{label}: Egger's regression intercept = "
                f"{_num(egger.get('egger_intercept'))} "
                f"(p = {_num(egger.get('egger_p'))}, k = {egger.get('n_studies')}). "
                "Asymmetry indicates a small-study effect, not proof of publication bias.")
        else:
            note = item.get("egger_note") or \
                "Egger's test requires at least ten independent studies"
            paragraphs.append(f"{label}: not assessed ({note}).")
    return _ok(paragraphs)


def _section_references(data: dict) -> dict:
    articles = [a for a in data.get("articles") or [] if isinstance(a, dict)]
    if not articles:
        return _missing("from_article_list")
    entries = []
    for index, article in enumerate(articles, start=1):
        entries.append(f"{index}. {format_reference(article, data.get('__reference_style__', 'ama'))}")
    note = (f"[{len(articles)} reference(s) generated from the task's unique records "
            "using the selected citation style; verify every entry against the source "
            "before submission.]")
    return _ok([*entries, note])


_SECTION_BUILDERS: dict[str, Callable[[dict], dict]] = {
    "from_protocol": _section_title,
    "from_synthesis_summary": _section_abstract,
    "from_protocol_background": _section_introduction,
    "from_protocol_search": _section_methods_search,
    "from_prisma_flow": _section_methods_screening,
    "from_extraction_summary": _section_methods_data,
    "from_rob_summary": _section_methods_rob,
    "from_analysis_parameters": _section_methods_synthesis,
    "from_prisma_counts": _section_results_flow,
    "from_bibliometrics": _section_results_characteristics,
    "from_rob_results": _section_results_rob,
    "from_synthesis_results": _section_results_synthesis,
    "from_grade_assessments": _section_results_grade,
    "from_i2_tau": _section_results_heterogeneity,
    "from_funnel_tests": _section_results_publication_bias,
    "from_article_list": _section_references,
}


def build_manuscript(data: dict, sections: list[str] | tuple[str, ...] = ("all",),
                     include_figures: bool = True,
                     reference_style: str = "ama") -> dict:
    """按章节模板把收集好的数据渲染为结构化稿件（纯 dict，供三种渲染器使用）。

    - ``sections``：``["all"]`` 或 section_key 列表（顺序仍按 MANUSCRIPT_SECTIONS，
      未知键抛 :class:`ManuscriptError`）；
    - ``include_figures``：False 时剔除所有 figure（段落与表格保留）；
    - ``reference_style``：ama / vancouver / apa（非法抛 ManuscriptError）。

    返回 ``{"meta": {...}, "sections": [{"key","title","source","paragraphs",
    "preformatted","table","figure","extra_figures","placeholder"}, ...]}``。
    """
    if not isinstance(data, dict):
        raise ManuscriptError("data 必须是 dict。")
    reference_style = str(reference_style or "").lower()
    if reference_style not in REFERENCE_STYLES:
        raise ManuscriptError(
            f"未知参考文献样式 {reference_style!r}；合法取值：{list(REFERENCE_STYLES)}。")
    if not isinstance(sections, (list, tuple)) or not sections:
        raise ManuscriptError("sections 必须是非空列表（['all'] 或 section_key 列表）。")
    keys = list(sections)
    if keys == ["all"]:
        selected = [key for key, _, _ in MANUSCRIPT_SECTIONS]
    else:
        known = set(SECTION_INDEX)
        unknown = [key for key in keys if key not in known]
        if unknown:
            raise ManuscriptError(
                f"未知章节键 {unknown}；合法取值：{sorted(known)}（或 ['all']）。")
        selected = [key for key, _, _ in MANUSCRIPT_SECTIONS if key in set(keys)]

    payload = dict(data)
    payload["__reference_style__"] = reference_style
    built = []
    for key in selected:
        title, source = SECTION_INDEX[key]
        if source == "MANUALLY_WRITTEN":
            content = _placeholder()
        else:
            content = _SECTION_BUILDERS[source](payload)
        if not include_figures:
            content["figure"] = None
            content["extra_figures"] = []
        content.setdefault("extra_figures", [])
        built.append({"key": key, "title": title, "source": source, **content})
    software = data.get("software") or {}
    meta = {
        "reference_style": reference_style,
        "include_figures": bool(include_figures),
        "software": f"{software.get('name', 'ReviewFlow')} "
                    f"{software.get('version', '1.0')}",
        "generated_at": str(data.get("generated_at") or ""),
        "n_sections": len(built),
        "models": sorted({str(s.get("model")) for s in data.get("syntheses") or []
                          if isinstance(s, dict)} - {""}),
    }
    return {"meta": meta, "sections": built}


# ---------------------------------------------------------------------------
# 渲染器：markdown / latex / docx
# ---------------------------------------------------------------------------


def _figure_markdown(figure: dict) -> str:
    encoded = base64.b64encode(figure["svg"].encode("utf-8")).decode("ascii")
    return (f'\n<img alt="{_esc(figure.get("alt", figure.get("name", "figure")))}" '
            f'src="data:image/svg+xml;base64,{encoded}" width="780"/>\n')


def _table_markdown(table: dict) -> str:
    columns = [str(c).replace("|", "\\|") for c in table.get("columns") or []]
    if not columns:
        return ""
    lines = ["| " + " | ".join(columns) + " |",
             "| " + " | ".join("---" for _ in columns) + " |"]
    for row in table.get("rows") or []:
        lines.append("| " + " | ".join(
            str(cell).replace("|", "\\|").replace("\n", " ") for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(manuscript: dict) -> str:
    """结构化稿件 → Markdown（预览端点与 markdown 导出共用）。"""
    sections = manuscript.get("sections") or []
    lines: list[str] = []
    for index, section in enumerate(sections):
        title = section["title"]
        if section["key"] == "title":
            lines.append(f"# {section['paragraphs'][0] if section['paragraphs'] else 'Untitled'}")
            lines.append("")
            continue
        lines.append(f"## {title}")
        lines.append("")
        for paragraph in section.get("paragraphs") or []:
            lines.append(paragraph)
            lines.append("")
        for block in section.get("preformatted") or []:
            lines.append("```text")
            lines.extend(block.splitlines())
            lines.append("```")
            lines.append("")
        if section.get("table"):
            rendered = _table_markdown(section["table"])
            if rendered:
                lines.append(rendered)
                lines.append("")
        for figure in [section.get("figure"), *(section.get("extra_figures") or [])]:
            if figure:
                lines.append(_figure_markdown(figure))
    lines.append("---")
    meta = manuscript.get("meta") or {}
    lines.append(f"*Generated by {meta.get('software', 'ReviewFlow')} on "
                 f"{meta.get('generated_at') or 'n/a'}; reference style: "
                 f"{meta.get('reference_style', 'ama')}.*")
    return "\n".join(lines).strip() + "\n"


_LATEX_ESCAPES = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
                  "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
                  "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def _latex_escape(text: str) -> str:
    return "".join(_LATEX_ESCAPES.get(ch, ch) for ch in str(text))


#: verbatim 环境结束标记（含空白变体 ``\\end {verbatim}`` 等——按注入形态
#: 一并处理，宁枉勿纵；review67 L-27）。preformatted 块承载成员可编辑的
#: 检索策略查询串，标记原样内插会提前终止环境、其后内容按 LaTeX 正文执行。
_VERBATIM_END_RE = re.compile(r"\\end\s*\{\s*verbatim\s*\}")


def _verbatim_latex(block: str) -> list[str]:
    """把一个 preformatted 块排进若干个 verbatim 环境（review67 L-27）。

    内容含 ``\\end{verbatim}`` 时按标记切开、逐段放进独立环境：注入的
    结束标记退化为环境边界，其后内容仍留在 verbatim 内按字面排版，
    不会被编译器当正文执行（标记本身不再逐字显示，属病态输入下的
    防御语义——正常查询串不含该标记，输出与原实现逐字相同）。
    """
    parts = _VERBATIM_END_RE.split(str(block))
    lines: list[str] = []
    for index, part in enumerate(parts):
        if index:
            lines.extend([r"\end{verbatim}", r"\begin{verbatim}"])
        lines.append(part)
    lines.extend([r"\end{verbatim}"])
    return [r"\begin{verbatim}", *lines]


def _table_latex(table: dict) -> str:
    columns = table.get("columns") or []
    if not columns:
        return ""
    spec = "l" + "r" * (len(columns) - 1)
    lines = [r"\begin{tabular}{" + spec + "}", r"\toprule",
             " & ".join(_latex_escape(c) for c in columns) + r" \\",
             r"\midrule"]
    for row in table.get("rows") or []:
        lines.append(" & ".join(_latex_escape(cell) for cell in row) + r" \\")
    lines.extend([r"\bottomrule", r"\end{tabular}"])
    return "\n".join(lines)


def render_latex(manuscript: dict) -> str:
    """结构化稿件 → 单文件 LaTeX（图表以注释占位：LaTeX 无法内联二进制图像）。"""
    sections = manuscript.get("sections") or []
    body: list[str] = []
    title_block: list[str] = []
    for section in sections:
        if section["key"] == "title":
            title = section["paragraphs"][0] if section["paragraphs"] else "Untitled"
            title_block.append(r"\title{" + _latex_escape(title) + "}")
            title_block.append(r"\author{ReviewFlow manuscript framework}")
            title_block.append(r"\date{" + _latex_escape((manuscript.get("meta") or {})
                                                  .get("generated_at") or "") + "}")
            continue
        body.append("")
        body.append(r"\section{" + _latex_escape(section["title"]) + "}")
        for paragraph in section.get("paragraphs") or []:
            body.append("")
            body.append(_latex_escape(paragraph) if not section.get("placeholder")
                        else r"\textit{" + _latex_escape(paragraph) + "}")
        for block in section.get("preformatted") or []:
            # review67 L-27：preformatted 内容经 _verbatim_latex 防注入切分，
            # 不再原样内插（查询串含 \end{verbatim} 时会逃逸出 verbatim）。
            body.extend(["", *_verbatim_latex(block)])
        if section.get("table"):
            rendered = _table_latex(section["table"])
            if rendered:
                body.extend(["", rendered])
        for figure in [section.get("figure"), *(section.get("extra_figures") or [])]:
            if figure:
                body.extend(["",
                             f"% figure: {figure.get('name')} ({figure.get('alt')}) — "
                             "export the SVG/PNG and include with \\includegraphics"])
    preamble = [
        r"% Generated by ReviewFlow manuscript builder (offline, rule-based).",
        r"% Compile with xelatex/lualatex for full Unicode (I², τ², CJK).",
        r"\documentclass[11pt]{article}",
        r"\usepackage{booktabs}",
        r"\usepackage{graphicx}",
        r"\usepackage{longtable}",
        r"\usepackage[hmargin=1in]{geometry}",
    ]
    return "\n".join([*preamble, *title_block, r"\begin{document}", r"\maketitle",
                      *body, r"\end{document}", ""])


def render_docx(manuscript: dict) -> bytes:
    """结构化稿件 → Word 文档字节（python-docx；复用 synthesis_report 的导出形态）。

    图表嵌入：SVG 经 cairosvg 转 PNG 后 add_picture；cairosvg 不可用或转换失败时
    降级为斜体文字注记（单点故障不阻断稿件生成）。
    """
    from docx import Document
    from docx.shared import Inches, Pt
    from io import BytesIO

    document = Document()
    document.sections[0].top_margin = Inches(0.8)
    document.sections[0].bottom_margin = Inches(0.8)
    for section in manuscript.get("sections") or []:
        if section["key"] == "title":
            title = section["paragraphs"][0] if section["paragraphs"] else "Untitled"
            document.add_heading(title, 0)
            continue
        document.add_heading(section["title"], level=1)
        for paragraph in section.get("paragraphs") or []:
            added = document.add_paragraph(paragraph)
            if section.get("placeholder"):
                for run in added.runs:
                    run.italic = True
        for block in section.get("preformatted") or []:
            added = document.add_paragraph(block)
            for run in added.runs:
                run.font.name = "Consolas"
                run.font.size = Pt(8)
        table = section.get("table")
        if table and table.get("columns"):
            docx_table = document.add_table(rows=1, cols=len(table["columns"]))
            docx_table.style = "Table Grid"
            for index, column in enumerate(table["columns"]):
                docx_table.rows[0].cells[index].text = str(column)
            for row in table.get("rows") or []:
                cells = docx_table.add_row().cells
                for index, cell in enumerate(row):
                    cells[index].text = str(cell)
        for figure in [section.get("figure"), *(section.get("extra_figures") or [])]:
            if not figure:
                continue
            try:
                png = svg_to_png(figure["svg"])
                document.add_picture(BytesIO(png), width=Inches(6.3))
            except ManuscriptError as exc:
                note = document.add_paragraph(
                    f"[Figure '{figure.get('name')}' could not be embedded: {exc}. "
                    "The data table above carries the same information.]")
                for run in note.runs:
                    run.italic = True
    meta = manuscript.get("meta") or {}
    footer = document.add_paragraph(
        f"Generated by {meta.get('software', 'ReviewFlow')} on "
        f"{meta.get('generated_at') or 'n/a'}; reference style: "
        f"{meta.get('reference_style', 'ama')}.")
    for run in footer.runs:
        run.font.size = Pt(8)
    out = BytesIO()
    document.save(out)
    return out.getvalue()


def manuscript_to_json(manuscript: dict) -> str:
    """结构化稿件 → JSON 字符串（调试/测试辅助；SVG 内联其中）。"""
    return json.dumps(manuscript, ensure_ascii=False, indent=2)
