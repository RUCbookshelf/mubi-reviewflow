"""表生成 API（2.1.5 W7）——研究特征表（Table 1）与证据概览表（SoF）。

两个只读端点（文件流导出；``?detail=1`` 返回装配明细 JSON，供前端只读预览）：

- ``POST /api/tasks/{task_id}/tables/characteristics``：Table 1（CSV / docx）；
- ``POST /api/tasks/{task_id}/tables/sof``：Summary of Findings（CSV / docx）。

权威设计：``out/release_plan/drafts/design_2.1.5_tables.md`` v1.0。

实现约束（与设计 §一/§二 一致）：

- **Table 1 不新算任何数字**：行/列/值全部取自
  :func:`coscreen.export.coding_matrix_table`（编码矩阵 CSV 的同一事实源），
  本模块只做「纳入过滤 + 字段勾选/排序 + 排版」；
- **SoF 是装配器**：效应估计与 CI 复用 ``coscreen.review_analysis.synthesize``
  的合成结果，展示口径复用 ``custom_backend.synthesis_report`` 的
  ``_analysis_estimate`` / ``_display_value`` / ``_number``；研究局限性来自
  评价模块的 GRADE 输入聚合（与 ``GET /api/tasks/{id}/appraisal/grade-input``
  同一规则：多人评价取最严重档）；四构件降级建议原样调用
  ``coscreen.grade_assessor.suggest_*``（不四舍五入、不改写理由）；
- **缺数据格留空 + 脚注（未评价），绝不臆造、绝不填 0**；
- **带 ``rob_tool`` 的 SoF 与 grade-input 同一权限闸**：研究局限性列跨全员
  个人库聚合评价档位，故仅任务属主或 ``consensus:write`` 裁决员可读
  （``_consensus_gate`` 直接复用宿主同一判定函数）；普通成员 403
  ``tables.rob_requires_consensus`` 且响应不含任何档位。不带 ``rob_tool`` 的
  SoF 与 Table 1 仍对全部可见成员开放、不含评价数据；
- **判定写回（2.1.5-sof，用户 2026-11-10 裁定提前到 2.1.5）**：
  ``PUT /api/tasks/{id}/tables/sof/judgment`` 把某结局四元组的 GRADE 判定
  （四构件 + 总体置信度，手工或采纳当时建议）定稿到任务协作库的
  ``sof_judgments`` 表（``coscreen.sof_judgments``，``CREATE TABLE IF NOT
  EXISTS`` 幂等可加）。写权限与 grade-input 完全同一判定（同一
  ``_consensus_gate``，只换词条 ``tables.judgment_requires_consensus``，
  不造第二份权限口径）；普通成员 403 且零写入。判定块只含定稿判定，
  **不含任何逐人评分**；已判定的行四构件与总体置信度以判定为准展示
  （标记「已判定」，自动建议仍在 ``detail`` 并列），judgment 块对全部
  可见成员开放（判定是定稿结论而非他人评分，裁定记入契约 §八）；
- **除此之外仍不写业务数据**：不新建任务/筛选员库、不写轨迹、不改任何
  既有行；筛选员库缺失时 ``ensure=False``（不懒建库）。如实披露：读路径
  复用既有的 ``coscreen.db._connect`` 连接工厂，对**已存在的旧库**它会执行
  幂等的自愈 DDL（与既有 ``/export/*`` 端点同口径）；本文件内除判定写回
  （经 ``coscreen.sof_judgments``）外没有任何 INSERT/UPDATE/DELETE；
- **零联网**：无网络、无定时、无后台任务；
- SQL 全部为常量字面量 + ``?`` 绑定（本模块直接执行的 SQL 只有既有
  ``coscreen.appraisal.load_records_for_tool`` 常量查询；判定读写全部走
  ``coscreen.sof_judgments`` 的内联字面量 + 绑定；本文件内无 SQL 拼装）。
"""

from __future__ import annotations

import csv
import io
import logging
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import Depends, HTTPException, Query, Response
from pydantic import BaseModel

logger = logging.getLogger(__name__)

from coscreen import appraisal as appraisal_core
from coscreen import coding as coding_mod
from coscreen import db as db_mod
from coscreen import grade_assessor as grade
from coscreen import included_reports as included_mod
from coscreen import publication_bias as publication_bias_mod
from coscreen import review_analysis as analysis_mod
from coscreen import review_corrections as corrections_mod
from coscreen import sof_judgments as sof_judgments_core
from coscreen import task_collaboration as collaboration_mod
from coscreen.export import coding_matrix_table
from custom_backend import library_unreadable
from custom_backend.team_http_errors import screener_library_busy_http
from custom_backend.synthesis_report import _analysis_estimate, _display_value, _number

#: Table 1 CSV 的固定前两列（与编码矩阵一致，见 export.CODING_MATRIX_HEAD_COLUMNS）。
TABLE1_HEAD = ("zotero_key", "title")

#: 研究维度列名（``study_dimension=True`` 时追加在字段列之后；与既有保留列
#: ``zotero_key``/``title`` 及用户可命名的维度名区分，不从用户命名空间取）。
TABLE1_STUDY_COLUMN = "study_ids"

#: SoF 列（中文表头，按此顺序输出）。
SOF_COLUMNS = (
    "结局（时间点）",
    "纳入研究数",
    "效应估计 (95% CI)",
    "研究局限性",
    "不一致性",
    "不精确性",
    "发表偏倚",
    "总体置信度",
)

#: GRADE 「研究局限性」档位 → ``suggest_rob_downgrade`` 的 overall 判定带。
#: 评价模块给出的是 GRADE 档位（low/serious/very_serious）；GRADE 建议器要的是
#: 工具原始 overall 判定。两者按既有口径对应（见 coscreen/appraisal.py
#: ``GRADE_ROB_MAP``：high→serious、critical→very_serious、low/some concerns 不降级），
#: 这里做的是**逆向的同带映射**，只用于把聚合档位喂给既有建议器。
_ROB_LEVEL_TO_JUDGEMENT = {"low": "low", "serious": "high", "very_serious": "critical"}

#: SoF「研究局限性」列的**风险档位**显示标签（评价模块 ``GRADE_RISK_LEVELS``
#: 三档）。这是风险语义（研究本身的偏倚风险有多严重），与 GRADE 降级级别标签
#: （``grade_assessor.DOWNGRADE_LABELS``：none/serious/… 的扣分步数语义，如
#: 「严重(-1)」）是两套量表，不得互用（终审 #01）：曾用降级标签表索引风险档位，
#: ``'low'`` 不在该表中导致全低风险数据三出口 500；serious/very_serious 两档
#: 恰好同名时显示的也是降级语义文案「严重(-1)」而非风险语义。
_RISK_LEVEL_LABELS = {"low": "低", "serious": "严重", "very_serious": "非常严重"}

_DEFAULT_INITIAL_DESIGN = "rct"
_DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class CharacteristicsIn(BaseModel):
    """Table 1 请求体（设计 §三：``{fields, inclusion, format, sort}``）。

    ``study_dimension``（B4b-1）：是否在行里加「研究」维度。缺省 ``false`` =
    旧列集合逐字不变（编码矩阵同构用例、字段勾选用例都钉着旧列序）；置
    ``true`` 时在字段列之后追加一列 ``study_ids``（报告→研究关联，逗号
    分隔、升序），让「一份报告挂多项研究」在 Table 1 里可见。
    """

    fields: list[str | int] | None = None
    inclusion: Literal["stage1_stage2", "stage1", "matrix"] = "stage1_stage2"
    format: Literal["csv", "docx"] = "csv"
    sort: Literal["import_order", "author_year"] = "import_order"
    study_dimension: bool = False


class SofIn(BaseModel):
    """SoF 请求体（设计 §三：``{outcomes?, format}`` + 合成/评价参数）。"""

    outcomes: list[str] | None = None
    format: Literal["csv", "docx"] = "csv"
    model: Literal["fixed", "random", "random_pm", "random_reml"] = "fixed"
    ci_method: Literal["normal", "hksj"] = "normal"
    rob_tool: str | None = None
    initial_design: Literal["rct", "observational", "diagnostic"] = _DEFAULT_INITIAL_DESIGN


#: 四构件档位枚举 = ``grade_assessor.DOWNGRADE_LABELS`` 键（沿既有构件命名
#: 与档位；间接性不在 SoF 四构件建议列中，判定写回同样不含它）。
_ComponentTier = Literal["none", "serious", "very_serious", "very_very_serious"]

#: 总体置信度枚举 = ``grade_assessor.GRADE_LEVELS`` 键（GRADE 四档）。
_OverallLevel = Literal["high", "moderate", "low", "very_low"]


class SofJudgmentComponents(BaseModel):
    """手工判定的四构件（档位枚举非法 → Pydantic 422，与本向导既有约定一致）。"""

    rob: _ComponentTier
    inconsistency: _ComponentTier
    imprecision: _ComponentTier
    publication_bias: _ComponentTier


class SofJudgmentIn(BaseModel):
    """判定写回请求体（契约 §八）。

    ``adopt_from_suggestion=true`` 时服务端**忽略**手工 ``components``/``overall``，
    取当前 grade_assessor 建议落盘（判定与快照都来自服务端现算，防客户端
    伪造建议）；两种来源都留痕（``source`` + ``adopted_snapshot``）。
    手工来源要求 ``components`` 与 ``overall`` 齐全（缺 → 400 结构化）。
    ``model``/``ci_method``/``rob_tool``/``initial_design`` 只在采纳时用于
    现算「当前建议」（与 SoF 向导同一套参数与缺省，前端应原样带回向导里
    选过的值）；手工写入不读分析库、可省略。
    """

    comparison: str
    outcome: str
    timepoint: str
    measure: str
    components: SofJudgmentComponents | None = None
    overall: _OverallLevel | None = None
    note: str = ""
    adopt_from_suggestion: bool = False
    model: Literal["fixed", "random", "random_pm", "random_reml"] = "fixed"
    ci_method: Literal["normal", "hksj"] = "normal"
    rob_tool: str | None = None
    initial_design: Literal["rct", "observational", "diagnostic"] = _DEFAULT_INITIAL_DESIGN


# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------

def _error(code: str, message_key: str, *, params: dict | None = None,
           status: int = 400) -> HTTPException:
    return HTTPException(status, {"error_code": code, "message_key": message_key,
                                  "params": params or {}})


def _consensus_gate(task_id: str, user: dict,
                    arbitration_store: Callable[[str, dict], Any] | None = None,
                    arbitration_read_store: Callable[[str, dict], Any] | None = None, *,
                    read: bool = False,
                    code: str = "tables_rob_requires_consensus",
                    message_key: str = "tables.rob_requires_consensus") -> None:
    """带 ``rob_tool`` 的 SoF 读与判定写回共用的权限闸（2.1.6 FLOW II-A 读写分离）。

    同一基础授权解析（属主/有效 reconciler），但**显式区分两个语义入口**
    （不靠 HTTP 动词/路径猜用途——POST /tables/sof 实际是导出读）：

    - ``read=True``（rob_tool 汇总/预览/导出、judgment 展示脱敏探测）走
      ``main._arbitration_read_store``：R-1 属主保留既有查看（无论其业务
      角色配置状态）；team 成员须当前有效 reconciler；成员拒绝沿既有
      403 结构化键（无档位），**不抛** team.role.*。
    - ``read=False``（PUT judgment 判定写回）走 ``main._arbitration_store``
      严格业务写门：team 属主须有效 reconciler（未配置/冲突给 team.role.*
      409/403）；读门例外绝不穿到写路径。

    裁决操作由注册方提供相应的读或写回调。缺少回调时拒绝裁决操作。
    """
    gate = arbitration_read_store if read else arbitration_store
    if gate is None:
        raise _error(code, message_key, status=403)

    try:
        gate(task_id, user)
    except HTTPException as exc:
        if exc.status_code == 403:
            raise _error(code, message_key, status=403) from exc
        raise


def _rob_tool_or_error(tool_id: str) -> dict:
    """``rob_tool`` 校验：与 ``appraisal_api._tool_or_error`` 同口径。

    已注册工具 → 定义；``link_only`` 工具没有条目模板（评价 §0，本就不会有
    评价记录）→ 400 ``tables.rob_tool_link_only``；其余 → 400
    ``tables.rob_tool_unknown``。
    """
    tool_def = appraisal_core.get_tool(tool_id)
    if tool_def is not None:
        return tool_def
    link_only = {entry["id"] for entry in appraisal_core.LINK_ONLY}
    if tool_id.strip() in link_only:
        raise _error("tables_rob_tool_link_only", "tables.rob_tool_link_only",
                     params={"tool": tool_id})
    raise _error("tables_rob_tool_unknown", "tables.rob_tool_unknown",
                 params={"tool": tool_id})


def _today() -> str:
    return date.today().isoformat()


def _csv_cell(value: Any) -> str:
    """CSV 单元格：沿用既有导出的公式注入防护（MM-05 同款，见 main.py）。

    **数值字面量（带符号也算：``-0.5`` / ``+0.5`` / `` -3`` / ``-1e-3``）原样输出**：
    编码矩阵 CSV 由 pandas 直出、不做转义，若这里改写成 ``'-0.5``，同数据的两个
    出口就会给出不同的数字（评审 r1 Core 项）。口径与
    ``custom_backend/analysis_audit_report.py:85-93`` 的 ``cell()`` 一致并扩展到
    正号：先剥符号再试解析数值，能解析的不加前缀；``=1+1`` / ``+cmd`` 这类
    真正的公式仍然加 ``'``（评审 r2 项：``+0.5`` 曾仍被转义）。
    """
    text = "" if value is None else str(value)
    stripped = text.lstrip()
    if not stripped.startswith(("=", "+", "-", "@", "\t", "\r")):
        return text
    if stripped.startswith(("+", "-")):
        try:
            float(stripped)
        except ValueError:
            pass
        else:
            return text
    return "'" + text


def _csv_bytes(header: list[str], rows: list[list[Any]],
               footnotes: list[str] | None = None) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow([_csv_cell(value) for value in header])
    for row in rows:
        writer.writerow([_csv_cell(value) for value in row])
    if footnotes:
        writer.writerow([])
        for note in footnotes:
            writer.writerow([_csv_cell("脚注"), _csv_cell(note)])
    return ("\ufeff" + stream.getvalue()).encode("utf-8")


def _file_response(data: bytes, media_type: str, filename: str) -> Response:
    # 文件名只含 ASCII（task_id 与固定前缀），无需 RFC 5987 编码。
    return Response(content=data, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _display_len(value: Any) -> int:
    """表格列宽估算用显示宽度：CJK/全角记 2，其余记 1。"""
    return sum(2 if ord(char) > 0x2E7F else 1 for char in str(value))


def _surname(author: str) -> str:
    """单条作者串 → 姓：``"Smith, John"`` → Smith；``"Smith J"`` → Smith；
    无空格的姓名（如 ``"王小明"``）整体保留。"""
    author = author.strip()
    if "," in author:
        return author.split(",", 1)[0].strip() or author
    tokens = author.split()
    return tokens[0] if len(tokens) > 1 else author


def _author_label(article: Any) -> str:
    """作者-年份列规范：首作者姓氏 + 有**多位**作者时 ``et al.`` + ``(年份)``。

    存储形态来自 ``normalize_authors``（RIS/Zotero 以 ``"; "`` 连接），常见两种：
    ``"Smith, John; Doe, Jane"``（姓, 名）与 ``"Smith J; Doe A"``（姓 名首字母）。
    单作者（``"Smith, John"`` / ``"Lee K"``）**不加** ``et al.``；评审 r1 项。
    缺失作者时回退题名，题名也缺则回退 zotero_key（绝不写空占位）。
    """
    authors = (getattr(article, "authors", "") or "").strip() if article else ""
    year = getattr(article, "year", None) if article else None
    if authors:
        parts = [part.strip() for part in authors.replace("，", ";").split(";")
                 if part.strip()]
        # 分号是唯一作者分隔符（normalize_authors 以 "; " 连接）；逗号在单作者串里
        # 是「姓, 名」分隔，因此**不**按逗号拆分。已知局限：没有分号的
        # "Smith John, Doe Jane" 会被当成单作者（rare；见契约 §2.3）。
        if not parts:
            parts = [authors]
        label = _surname(parts[0])
        if len(parts) > 1:
            label = f"{label} et al."
    else:
        title = (getattr(article, "title", "") or "").strip()
        label = title or (getattr(article, "zotero_key", "") if article else "")
    return f"{label} ({year})" if year else label


def _grade_signal_text(level: str, signal: dict) -> str:
    """``suggest_*`` 返回值的原样渲染：档位标签 + ``键=值``（值不四舍五入）。"""
    parts = [f"{key}={value}" for key, value in signal.items() if key != "available"]
    return f"{grade.DOWNGRADE_LABELS[level]}｜" + "; ".join(parts)


# ---------------------------------------------------------------------------
# Table 1 装配
# ---------------------------------------------------------------------------

def _resolve_fields(dimensions: list[dict], fields: list[str | int] | None) -> list[dict]:
    if not fields:
        return list(dimensions)
    by_id = {int(dim["id"]): dim for dim in dimensions}
    by_name = {str(dim["name"]): dim for dim in dimensions}
    selected: list[dict] = []
    seen: set[int] = set()
    for raw in fields:
        dim = None
        if isinstance(raw, int):
            dim = by_id.get(raw)
        else:
            text = str(raw).strip()
            # 终审 #09：``str.isdigit()`` 对 Unicode 数字（上标 '²' 等）为 True
            # 但 ``int()`` 只认 ASCII/全角十进制数字——'²'.isdigit() 走 id 分支
            # 直接 ValueError → 全局 500。改为 try 解析：可解析（含全角 '２'）
            # 按值查 id，不可解析（'²'/'2²'）落到名字匹配，未命中一律
            # 400 tables_field_unknown（与未知中文字段同形）。
            try:
                dim = by_id.get(int(text)) if text.isdigit() else None
            except ValueError:
                dim = None
            if dim is None:
                dim = by_name.get(text)
        if dim is None:
            raise _error("tables_field_unknown", "tables.field_unknown",
                         params={"field": str(raw)})
        if int(dim["id"]) not in seen:
            seen.add(int(dim["id"]))
            selected.append(dim)
    return selected


def _table1_payload(db_path: Path, body: CharacteristicsIn, *,
                   archived_keys: set[str] | None = None,
                   study_links: dict[str, list[str]] | None = None,
                   identity_db: Path | None = None) -> dict:
    """Table 1 数据（列/行/分组/作者-年份），供三种出口共用。

    ``archived_keys``（D1-72 / B4b-1）：查看者属主库里的已归档报告键，传给
    ``coding_matrix_table(exclude_keys=…)``——Table 1 的纳入过滤分支此前没接线
    这个排除，归档报告（含其编码值）会残留在当前表里。缺省 ``None`` = 库级
    旧行为（不排除），供既有直调用例保持不变。

    ``study_links``（B4b-1 研究维度）：``{report_id: [study_id, …]}``。给了且
    ``body.study_dimension`` 为真时，字段列之后追加 ``study_ids`` 列（逗号
    分隔、升序）；缺省 ``None`` 不加该列（与旧列集合逐字一致）。
    """
    study_dimension = bool(getattr(body, "study_dimension", False)) and study_links is not None
    if not Path(db_path).is_file():
        # 无库时方案里没有任何维度：给了字段名就一定是未知字段（评审 r1 项：
        # 原实现在这里提前返回，`fields=["不存在的字段"]` 会错误地回到 200）。
        if body.fields:
            raise _error("tables_field_unknown", "tables.field_unknown",
                         params={"field": str(body.fields[0]), "available": []})
        columns = ["zotero_key", "title"]
        if study_dimension:
            columns = [*columns, TABLE1_STUDY_COLUMN]
        return {"columns": columns, "dimensions": [], "rows": [],
                "author_year": {}, "inclusion": body.inclusion, "sort": body.sort}
    include_keys = None
    if body.inclusion == "stage1":
        include_keys = included_mod.included_report_ids(
            db_path, archived_keys, identity_db=identity_db, mode="stage1")
    elif body.inclusion == "stage1_stage2":
        include_keys = included_mod.included_report_ids(
            db_path, archived_keys, identity_db=identity_db)
    elif body.inclusion == "matrix":
        # 矩阵全量口径同样排除已归档报告（D1-72）。归档键为 None 时保持旧行为。
        pass
    article_rows = db_mod.list_articles(db_path, include_duplicates=True)
    table = coding_matrix_table(db_path, include_keys=include_keys,
                                exclude_keys=archived_keys or None,
                                confirmed_duplicate_keys=set() if include_keys is not None else None,
                                articles=article_rows)
    selected = _resolve_fields(table["dimensions"], body.fields)
    columns = list(TABLE1_HEAD) + [dim["column"] for dim in selected]
    if study_dimension:
        columns = [*columns, TABLE1_STUDY_COLUMN]
    rows = []
    for source in table["rows"]:
        row = {column: source.get(column, "") or "" for column in columns}
        if study_dimension:
            row[TABLE1_STUDY_COLUMN] = ",".join(
                sorted(str(study) for study in (study_links or {}).get(
                    source["zotero_key"], ())))
        rows.append(row)
    articles = {article.zotero_key: article for article in article_rows}
    author_year = {row["zotero_key"]: _author_label(articles.get(row["zotero_key"]))
                   for row in rows}
    if body.sort == "author_year":
        order = {key: index for index, key in enumerate(articles)}
        rows.sort(key=lambda row: (
            author_year.get(row["zotero_key"], "").casefold(),
            (getattr(articles.get(row["zotero_key"]), "year", None) or 0),
            order.get(row["zotero_key"], len(order)),
        ))
    payload = {"columns": columns, "dimensions": selected, "rows": rows,
               "author_year": author_year,
               "inclusion": body.inclusion, "sort": body.sort}
    if study_dimension:
        payload["study_dimension"] = True
    return payload


def _table1_notes() -> list[str]:
    return [f"自动生成于 {_today()}，字段以任务模板为准。",
            "空格表示该文献未提取该字段（不填 0、不臆造）。"]


def _table1_csv(payload: dict) -> bytes:
    """Table 1 CSV = 与编码矩阵同构的纯表格（无脚注行：表注只进 docx）。"""
    rows = [[row.get(column, "") for column in payload["columns"]] for row in payload["rows"]]
    return _csv_bytes(payload["columns"], rows)


def _table1_docx(payload: dict) -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("研究特征表（Table 1）", 0)
    dimensions = payload["dimensions"]
    header = ["作者-年份"] + [dim["column"] for dim in dimensions]
    groups = ["文献"] + [(dim.get("section") or "其他字段") for dim in dimensions]
    author_year = payload.get("author_year") or {}
    rows = [[author_year.get(row["zotero_key"], row.get("title") or row["zotero_key"])]
            + [row.get(dim["column"], "") for dim in dimensions]
            for row in payload["rows"]]
    _add_table(document, header, groups, rows)
    for note in _table1_notes():
        document.add_paragraph(note)
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


# ---------------------------------------------------------------------------
# docx 排版（表头分组行 / 列宽自适应）
# ---------------------------------------------------------------------------

def _add_table(document, header: list[str], groups: list[str],
               rows: list[list[str]]) -> None:
    """写一张带「分区表头行 + 列名行 + 数据行」的表格。

    ``groups`` 与列一一对应；连续相同分区合并为一个跨列表头单元格。
    列宽按内容显示宽度自适应到页面可用宽度。
    """
    from docx.enum.section import WD_ORIENT
    from docx.shared import Emu

    section = document.sections[0]
    if len(header) > 6:  # 宽表转横向
        width, height = section.page_width, section.page_height
        if width < height:
            section.orientation = WD_ORIENT.LANDSCAPE
            section.page_width, section.page_height = height, width
    table = document.add_table(rows=0, cols=len(header))
    table.style = "Table Grid"
    table.autofit = False

    if any(group and group != groups[0] for group in groups):
        group_row = table.add_row()
        start = 0
        for index in range(1, len(groups) + 1):
            if index == len(groups) or groups[index] != groups[start]:
                cell = group_row.cells[start]
                if index - start > 1:
                    cell = cell.merge(group_row.cells[index - 1])
                cell.text = groups[start]
                for run in cell.paragraphs[0].runs:
                    run.bold = True
                start = index

    header_row = table.add_row()
    for cell, label in zip(header_row.cells, header):
        cell.text = label
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for row in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            cell.text = "" if value is None else str(value)

    available = section.page_width - section.left_margin - section.right_margin
    widths = [max([_display_len(header[index])] + [max(1, _display_len(row[index]))
                                                  for row in rows]) for index in range(len(header))]
    widths = [max(4, min(28, width)) for width in widths]
    total = sum(widths)
    for index, weight in enumerate(widths):
        width = Emu(int(available * weight / total))
        for row in table.rows:
            row.cells[index].width = width


# ---------------------------------------------------------------------------
# SoF 装配
# ---------------------------------------------------------------------------

def _appraisal_levels(info: Any, tool_id: str) -> dict:
    """AGREE 到 ``GET /appraisal/grade-input`` 的同一聚合：多人评价取最严重档。

    只读扫描任务目录下的个人筛选员库；暂时不可读的库计数跳过（不把「读不到」
    当成「没有评价」，脚注会写明跳过数量）。
    """
    ranks = {level: index for index, level in enumerate(appraisal_core.GRADE_RISK_LEVELS)}
    ratings: dict[str, list[str | None]] = {}
    skipped = 0
    for path in sorted((Path(item) for item in info.db_files),
                       key=lambda item: (item.name.casefold(), str(item))):
        if path.suffix.casefold() != ".db" or path.name.casefold() == "collaboration.db":
            continue
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
                try:
                    records = appraisal_core.load_records_for_tool(conn, tool_id)
                except sqlite3.OperationalError as exc:
                    if "no such table" in str(exc).lower():
                        continue
                    raise
        except (sqlite3.Error, OSError):
            skipped += 1
            continue
        for record in records:
            try:
                rating = appraisal_core.study_rating_for_grade(tool_id, record.get("overall"))
            except ValueError:
                rating = {"risk_of_bias": None}
            ratings.setdefault(str(record["article_key"]), []).append(rating.get("risk_of_bias"))
    levels: dict[str, str] = {}
    for key, values in ratings.items():
        usable = [value for value in values if value in ranks]
        if usable:
            levels[key] = max(usable, key=lambda value: ranks[value])
    return {"levels": levels, "record_keys": set(ratings),
            "ungradable_keys": {key for key, values in ratings.items()
                                if any(value not in ranks for value in values)},
            "skipped": skipped}


def _linked_sof_reports(db_path: Path) -> dict[str, set[str]] | None:
    """Read report identities from the selected analysis library, without migration."""
    try:
        with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            rows = conn.execute("SELECT study_id,zotero_key FROM review_reports").fetchall()
    except sqlite3.ProgrammingError:
        raise
    except (sqlite3.Error, OSError):
        return None
    linked: dict[str, set[str]] = {}
    for study_id, report_key in rows:
        linked.setdefault(str(study_id), set()).add(str(report_key))
    return linked


def _related_sof_report_notice(label: str, studies: set[str], selected: dict,
                               linked: dict[str, set[str]] | None,
                               rob: dict) -> tuple[dict, list[str]]:
    """Describe related records without changing the source-based aggregation."""
    other_keys: set[str] = set()
    mapping_incomplete = linked is None
    if linked is not None:
        for study in studies:
            report_keys = linked.get(study)
            if report_keys is None:
                mapping_incomplete = True
                continue
            source = selected.get(study)
            other_keys.update(report_keys - ({str(source['source_key'])}
                                            if source and source.get('source_key') else set()))
    records = other_keys & rob['record_keys']
    usable = records & rob['levels'].keys()
    ungradable = records & rob['ungradable_keys']
    incomplete = mapping_incomplete or bool(rob['skipped'])
    detail = {
        'status': 'present' if records else ('unknown' if incomplete else 'none'),
        'has_gradable_record': bool(usable),
        'has_ungradable_record': bool(ungradable),
        'incomplete': incomplete,
    }
    notes = []
    if records:
        if any(study not in selected for study in studies):
            note = (f"「{label}」同一研究的关联报告有评价记录；"
                    "存在未能确定已选效应来源的研究，请核对汇总与适用性。")
        else:
            note = (f"「{label}」同一研究的关联报告有评价记录，"
                    "未自动纳入本行汇总，请核对适用性。")
        if ungradable:
            note += "其中有记录尚不能转换为风险档位。"
        notes.append(note)
    if incomplete:
        notes.append(f"「{label}」关联报告或评价库未能完整读取，相关评价可能未显示。")
    return detail, notes


def _effect_strata(db_path: Path) -> dict[tuple[str, str, str, str], list[dict]]:
    """该库**全部效应行**（含未选变体）按 (comparison, outcome, timepoint, measure)
    分层。

    分层的研究数与研究局限性分母取该分层下全部效应行按 ``study_id`` 去重
    （终审 #55）：只有未选变体（selected=0，经整包导入等路径可达）的研究不能
    从分母里消失，整层未选的结局行也不能被整行吞掉——效应格按「选择异常」
    留空并脚注披露，但表内数字仍要如实反映分层里的研究。
    """
    strata: dict[tuple[str, str, str, str], list[dict]] = {}
    for effect in analysis_mod.list_effects(str(db_path)):
        key = (effect["comparison"], effect["outcome"], effect["timepoint"], effect["measure"])
        strata.setdefault(key, []).append(effect)
    return strata


def _effect_cell(db_path: Path, key: tuple[str, str, str, str], rows: list[dict],
                 body: SofIn,
                 relations: dict | None = None) -> tuple[str, str, dict]:
    """返回 (单元格文本, 未评价原因（空串=有值）, 明细)。"""
    comparison, outcome, timepoint, measure = key
    detail: dict[str, Any] = {"measure": measure, "n_studies": len(rows)}
    if not rows:
        return "", "无已选结果（该分层存在变体但未选定，或选择异常）", detail
    if len(rows) >= 2:
        try:
            result = analysis_mod.synthesize(db_path, comparison, outcome, timepoint,
                                             measure, body.model, body.ci_method,
                                             relation_index=relations)
        except ValueError as exc:
            detail["synthesis_error"] = str(exc)
            return "", str(exc), detail
        detail.update({
            "pooled": result["pooled"], "ci_low": result["ci_low"], "ci_high": result["ci_high"],
            "pooled_analysis": result["pooled_analysis"],
            "ci_analysis_low": result["ci_analysis_low"],
            "ci_analysis_high": result["ci_analysis_high"],
            "i2_percent": result["i2_percent"], "q_p": result["q_p"], "tau2": result["tau2"],
            "model": result["model"], "ci_method": result["ci_method"],
            "result": result,
        })
        return (f"{measure} {_number(result['pooled'])} "
                f"(95% CI {_number(result['ci_low'])} to {_number(result['ci_high'])})",
                "", detail)
    # 单项研究：展示该研究自身估计与 95% CI（与 synthesis_report 研究行同口径），
    # 不冒充合并结果（脚注注明「未合并」）。
    effect = rows[0]
    center = _analysis_estimate(effect)
    low, high = center - 1.96 * effect["se"], center + 1.96 * effect["se"]
    detail.update({
        "pooled": _display_value(center, measure),
        "ci_low": _display_value(low, measure),
        "ci_high": _display_value(high, measure),
        "single_study": True,
    })
    return (f"{measure} {_number(_display_value(center, measure))} "
            f"(95% CI {_number(_display_value(low, measure))} "
            f"to {_number(_display_value(high, measure))})", "", detail)


def _publication_bias_signal(rows: list[dict], measure: str, n_studies: int) -> tuple:
    from coscreen import publication_bias as publication_bias_mod

    try:
        diagnosis = publication_bias_mod.diagnose_publication_bias(
            [{"study_id": row["study_id"], "estimate": row["estimate"], "se": row["se"],
              "measure": measure} for row in rows],
            measure, "rank_correlation")
    except ValueError as exc:
        return "none", {"available": False, "reason": str(exc)}
    return grade.suggest_publication_bias_downgrade(
        {"p_value": diagnosis["p_value"], "n_studies": n_studies})


def _imprecision_signal(result: dict, measure: str) -> dict:
    """不精确性建议输入：**展示尺度** CI + 展示尺度无效值（终审 #46）。

    与 ``GET /analysis/grade/auto-suggest`` 同口径：比值类（OR/RR/HR…）的展示
    尺度是自然尺度、无效值 1；logit 比例是概率尺度、无效值 0.5；差值类无效值
    0——即分析尺度无效值 0 经展示变换（严格单调）得到的像。「CI 是否跨无效值」
    在单调变换下不变，与分析尺度（null=0）判定完全等价；而「同号上下限比>10」
    这类宽度比值只有在展示尺度上才是尺度不变的量：分析（log）尺度下限逼近 0
    时比值急剧放大，OR 1.449（CI 1.05–2.00）会被误判极宽、OR 20–400 反而漏判。
    展示界溢出（``ci_low/ci_high`` 为 None，如 exp 超出可表示范围）时退回分析
    尺度 CI + 无效值 0（跨线判定不变，宽度比按可表示的分析尺度计）。
    """
    null_value = _display_value(0.0, measure)
    if null_value is None or not isinstance(null_value, (int, float)):
        null_value = 0.0
    if result.get("ci_low") is not None and result.get("ci_high") is not None:
        return {"ci_low": result["ci_low"], "ci_high": result["ci_high"],
                "null_value": null_value}
    return {"ci_low": result["ci_analysis_low"], "ci_high": result["ci_analysis_high"],
            "null_value": 0.0}


def _sof_rows(db_path: Path, info: Any, body: SofIn,
              judgments: dict[tuple[str, str, str, str], dict] | None = None,
              relations: dict | None = None
              ) -> tuple[list[dict], list[str], dict]:
    """装配 SoF 行；返回 (rows, 全局脚注, 参数回显)。

    ``judgments`` = 任务协作库里的定稿判定（``{四元组: 判定块}``，端点侧
    载入）。已判定的行四构件与总体置信度以判定为准展示（标记「已判定」，
    自动建议仍在 ``detail.grade`` 并列）；无判定的行维持现状（建议/留空
    口径不变，``judgment`` 块 = None）。
    """
    notes: list[str] = []
    params = {"model": body.model, "ci_method": body.ci_method,
              "rob_tool": body.rob_tool, "initial_design": body.initial_design,
              "outcomes": body.outcomes}
    if not Path(db_path).is_file():
        notes.append(f"自动生成于 {_today()}。")
        notes.append("效应：未评价（该任务还没有分析库）。")
        return [], notes, params

    strata = _effect_strata(db_path)
    if not strata:
        notes.append(f"自动生成于 {_today()}。")
        notes.append("效应：未评价（还没有已保存的分析条目）。")
        return [], notes, params

    available_outcomes = sorted({key[1] for key in strata}, key=str.casefold)
    if body.outcomes:
        wanted = [str(item).strip() for item in body.outcomes if str(item).strip()]
        unknown = [item for item in wanted if item not in available_outcomes]
        if unknown:
            raise _error("tables_outcome_unknown", "tables.outcome_unknown",
                         params={"outcomes": unknown, "available": available_outcomes})
        strata = {key: value for key, value in strata.items() if key[1] in set(wanted)}

    rob = (_appraisal_levels(info, body.rob_tool) if body.rob_tool
           else {"levels": {}, "skipped": 0})
    linked = _linked_sof_reports(db_path) if body.rob_tool else None
    rows: list[dict] = []
    for key in sorted(strata, key=lambda item: (item[1].casefold(), item[2], item[0], item[3])):
        comparison, outcome, timepoint, measure = key
        group = strata[key]
        try:
            selected = analysis_mod.selected_effects(db_path, comparison, outcome,
                                                     timepoint, measure,
                                                     relation_index=relations)
        except analysis_mod.DependentSynthesisInputs:
            # D1-66：守卫命中 → 该格走既有降级路径留空并标待复核，不 409 整表。
            selected = []
            selection_error = ("待复核：同一样本的报告被挂在不同研究"
                               "（dependent_inputs_undeclared）")
        except ValueError as exc:  # 变体未选定 / 设计重叠：如实留空，不 500
            selected = []
            selection_error = str(exc)
        else:
            selection_error = ""
        guard_hit = selection_error.startswith("待复核")
        effect_text, effect_reason, effect_detail = _effect_cell(db_path, key, selected,
                                                                 body, relations)
        result = effect_detail.get("result") or {}
        label = f"{outcome}（{timepoint}）· {measure}"
        row_notes: list[str] = []
        empty_cells: list[str] = []
        # 纳入研究数 = 该分层里的独立研究数（即使「已选」结果缺失/选择异常，
        # 研究数仍取自实际分层——不能把有数据的格子写成 0，评审 r1 项）。
        n_studies = len({str(item["study_id"]) for item in group})
        effect_detail["n_studies"] = n_studies

        # 研究局限性：档位聚合 + GRADE rob 建议（两者都为空则如实留空）。
        # 来源按**研究**去重、取该分层全部效应行（终审 #55）：优先该研究已选定
        # 的变体，未选/选择异常时取其任一变体（同一研究的变体共享来源文献）。
        # 只看已选行会让仅有未选变体的研究从分母与档位汇总里消失。
        selected_by_study = {str(row["study_id"]): row for row in selected}
        source_keys: list[str] = []
        seen_studies: set[str] = set()
        for row in group:
            study = str(row["study_id"])
            if study in seen_studies:
                continue
            seen_studies.add(study)
            chosen = selected_by_study.get(study) or row
            if chosen.get("source_key"):
                source_keys.append(str(chosen["source_key"]))
        counts: dict[str, int] = {}
        for source_key in source_keys:
            level = rob["levels"].get(str(source_key))
            if level:
                counts[level] = counts.get(level, 0) + 1
        if counts:
            ranks = {level: index for index, level in
                     enumerate(appraisal_core.GRADE_RISK_LEVELS)}
            worst = max(counts, key=lambda level: ranks[level])
            judgement_counts: dict[str, int] = {}
            for level, count in counts.items():
                judgement = _ROB_LEVEL_TO_JUDGEMENT[level]
                judgement_counts[judgement] = judgement_counts.get(judgement, 0) + count
            level, signal = grade.suggest_rob_downgrade({"overall_counts": judgement_counts})
            n_rated = sum(counts.values())
            # 分母用**本行全部研究**：只给已评价者的比例会让读者误以为全覆盖
            # （评审 r1 项：4 项研究只 1 项有评价时曾写「1/1」）。
            # 风险档位标签用专门的风险量表（_RISK_LEVEL_LABELS），旧实现误用
            # 降级级别标签表索引风险档位：'low' 缺档 → 全低风险数据 500，
            # serious/very_serious 同名时显示降级语义文案「严重(-1)」（终审 #01）。
            rob_cell = (f"{_RISK_LEVEL_LABELS[worst]}（{counts[worst]}/{n_studies} 项研究）"
                        f"｜{_grade_signal_text(level, signal)}")
            rob_detail = {"counts": counts, "judgement_counts": judgement_counts,
                          "worst": worst, "n_rated": n_rated, "n_studies": n_studies,
                          "suggestion": {"level": level, "signal": signal},
                          "tool": body.rob_tool, "skipped_libraries": rob["skipped"]}
            if n_rated < n_studies:
                row_notes.append(
                    f"「{label}」研究局限性：{n_studies - n_rated}/{n_studies} 项研究"
                    f"没有可用于汇总的来源评价，降级建议只按已评价的 {n_rated} 项研究汇总。")
        else:
            rob_cell = ""
            level, signal = grade.suggest_rob_downgrade(None)
            rob_detail = {"counts": {}, "n_rated": 0, "n_studies": n_studies,
                          "suggestion": {"level": level, "signal": signal},
                          "tool": body.rob_tool, "skipped_libraries": rob["skipped"]}
            empty_cells.append("rob")
            reason = ("未评价（未选择评价工具）" if not body.rob_tool
                      else "未评价（当前来源无可用于汇总的评价）")
            row_notes.append(f"「{label}」研究局限性：{reason}。")

        suggestions: dict[str, dict] = {"rob": {"level": level, "signal": signal}}
        if result:
            inconsistency = grade.suggest_inconsistency_downgrade(
                {"i2_percent": result["i2_percent"], "q_p": result["q_p"]})
            # 不精确性用**展示尺度** CI + 展示尺度无效值（与 auto-suggest 同口径，
            # 终审 #46：分析/log 尺度的上下限比不是尺度不变量，比值类结局会被
            # 系统性误判/漏判 ci_too_wide）。
            imprecision = grade.suggest_imprecision_downgrade(
                _imprecision_signal(result, measure))
            publication_bias = _publication_bias_signal(selected, measure, len(selected))
        else:
            inconsistency = grade.suggest_inconsistency_downgrade(None)
            imprecision = grade.suggest_imprecision_downgrade(None)
            publication_bias = grade.suggest_publication_bias_downgrade(None)

        cells: dict[str, str] = {}
        for name, (level_value, signal_value) in (
                ("inconsistency", inconsistency),
                ("imprecision", imprecision),
                ("publication_bias", publication_bias)):
            suggestions[name] = {"level": level_value, "signal": signal_value}
            if signal_value.get("available"):
                cells[name] = _grade_signal_text(level_value, signal_value)
            else:
                cells[name] = ""
                empty_cells.append(name)
                row_notes.append(f"「{label}」{_FACTOR_LABELS[name]}："
                                 f"未评价（{signal_value.get('reason', '无可用数据')}）。")

        if effect_text:
            cells["effect"] = effect_text
        else:
            cells["effect"] = ""
            empty_cells.append("effect")
            row_notes.append(f"「{label}」效应估计：未评价（{effect_reason or '无可用数据'}）。")
        if effect_detail.get("single_study"):
            row_notes.append(f"「{label}」仅 1 项研究：展示该研究自身估计与 95% CI，未做合并。")

        # 总体置信度只在**有合并结果**（≥2 项研究、synthesize 成功）时计算：
        # - 没有效应数据（P4/P5）时四构件基本全空，按「无降级」算「高」是臆造；
        # - 单项研究行虽有估计值、但没有合成，I²/CI/发表偏倚都无从评估，同样
        #   不能拿「全构件无降级」凑出「高」（评审 r2 阻断项，探针 Q3）。
        counted_as_none = [
            _FACTOR_LABELS[name]
            for name in ("rob", "inconsistency", "imprecision", "publication_bias")
            if not suggestions[name]["signal"].get("available")
        ]
        if not result:
            certainty = ""
            quality_detail: dict[str, Any] = {
                "skipped": "no_synthesis" if effect_text else "no_effect"}
            empty_cells.append("certainty")
            reason = ("未评价（无效应数据）" if not effect_text
                      else "未评价（仅 1 项研究，未做 GRADE 合成评价）")
            row_notes.append(f"「{label}」总体置信度：{reason}。")
        else:
            try:
                quality = grade.final_quality(body.initial_design, {
                    "rob": suggestions["rob"]["level"],
                    "inconsistency": suggestions["inconsistency"]["level"],
                    "indirectness": "none",
                    "imprecision": suggestions["imprecision"]["level"],
                    "publication_bias": suggestions["publication_bias"]["level"],
                })
            except ValueError as exc:
                certainty = ""
                quality_detail = {"error": str(exc)}
                empty_cells.append("certainty")
                row_notes.append(f"「{label}」总体置信度：未评价（{exc}）。")
            else:
                certainty = (f"{grade.GRADE_LEVELS[quality['final_quality']]} "
                             f"{grade.CERTAINTY_SYMBOLS[quality['final_quality']]}")
                quality_detail = quality
                if counted_as_none:
                    row_notes.append(
                        f"「{label}」总体置信度：{'、'.join(counted_as_none)}未评价，"
                        "按「无降级」计入（不臆造降级档位）。")

        rows.append({
            "label": label,
            "outcome": outcome,
            "timepoint": timepoint,
            "comparison": comparison,
            "measure": measure,
            "n_studies": n_studies,
            "cells": {"label": label, "n_studies": str(n_studies), "effect": cells["effect"],
                      "rob": rob_cell, "inconsistency": cells["inconsistency"],
                      "imprecision": cells["imprecision"],
                      "publication_bias": cells["publication_bias"],
                      "certainty": certainty},
            "empty_cells": empty_cells,
            "footnotes": row_notes,
            "detail": {"synthesis": effect_detail, "rob": rob_detail,
                       "grade": {"initial_design": body.initial_design,
                                 "suggestions": suggestions, "quality": quality_detail}},
        })
        if guard_hit:  # D1-71：受影响行不以正常数据出现（效应格已置空）并带原因码
            rows[-1]["review_required"] = True
            rows[-1]["review_reason_code"] = "dependent_inputs_undeclared"
        if selection_error:
            rows[-1]["footnotes"].append(
                f"「{label}」效应选择异常：{selection_error}（未合并）。")
        judgment = (judgments or {}).get(key)
        rows[-1]["judgment"] = judgment
        if judgment:
            _apply_judgment_to_row(rows[-1], judgment)
        if body.rob_tool:
            related, related_notes = _related_sof_report_notice(
                label, seen_studies, selected_by_study, linked, rob)
            rows[-1]['detail']['rob']['related_reports'] = related
            rows[-1]['footnotes'].extend(related_notes)

    global_notes = [f"自动生成于 {_today()}。",
                    "效应估计为已保存研究效应的合并结果（模型/区间见参数）；"
                    "空单元格表示无可用数据，不填 0、不臆造。",
                    "降级建议由 grade_assessor 自动生成，仅供研究者参考；"
                    "研究者可通过判定写回端点把建议或手工判定定稿（留痕）。",
                    "间接性无法从数据自动推导，未评价，按无降级计入总体置信度。"]
    if judgments and any(row.get("judgment") for row in rows):
        global_notes.append(
            "标记「已判定」的行：四构件与总体置信度以定稿判定为准展示，"
            "自动建议保留在明细中并列。")
    if body.initial_design == _DEFAULT_INITIAL_DESIGN:
        global_notes.append("研究设计未另行指定：总体置信度按 RCT（初始质量=高）计算；"
                            "可在向导中选择 observational / diagnostic 重算。")
    if body.rob_tool:
        global_notes.append(f"研究局限性来自评价模块 GRADE 输入聚合（工具：{body.rob_tool}），"
                            "多人评价取最严重档。")
        if rob["skipped"]:
            global_notes.append(f"评价库暂时不可读，已跳过 {rob['skipped']} 个库。")
    else:
        global_notes.append("未提供 rob_tool：研究局限性按「未评价」留空。")
    return rows, global_notes, params


_FACTOR_LABELS = {"rob": "研究局限性", "inconsistency": "不一致性",
                  "imprecision": "不精确性", "publication_bias": "发表偏倚"}

#: 已判定行脚注过滤用的列语（五列的中文列名 = _FACTOR_LABELS 值 + 总体置信度）。
_JUDGED_COLUMN_LABELS = frozenset(_FACTOR_LABELS.values()) | {"总体置信度"}


def _redact_judgment_block(block: dict) -> dict:
    """对无 ``consensus:write`` 的读者裁剪判定块里的聚合推导证据（I-19）。

    裁定边界（契约 §8.4）：judgment 块本身（四构件档位/总体/note/来源/
    decided_by/decided_at/prev）是**定稿结论**，全员可见不变；但
    ``adopted_snapshot`` 里的 ``components.*.signal``（rob 聚合计数
    high_risk_studies、rule 码、p 值等推导依据）与 ``n_studies``（写入者库的
    研究集规模）与 ``GET /appraisal/grade-input`` 闸内的聚合证据同源——对非
    属主/裁决员读者**裁掉**，只留各构件 ``level`` 与 overall/initial_design/
    params，并加 ``evidence_redacted: true`` 标记供前端区分。``prev`` 块同理
    （上一版可能也是采纳来源）。PUT 响应（写入者本人已过闸）不裁剪。
    """
    def _redact_snapshot(snapshot):
        if not isinstance(snapshot, dict):
            return snapshot
        return {
            "components": {name: {"level": piece.get("level")}
                           for name, piece in (snapshot.get("components") or {}).items()
                           if isinstance(piece, dict)},
            "overall": snapshot.get("overall"),
            "initial_design": snapshot.get("initial_design"),
            "params": snapshot.get("params"),
            "evidence_redacted": True,
        }

    redacted = dict(block)
    if redacted.get("adopted_snapshot") is not None:
        redacted["adopted_snapshot"] = _redact_snapshot(redacted["adopted_snapshot"])
    if redacted.get("prev"):
        redacted["prev"] = _redact_judgment_block(redacted["prev"])
    return redacted


def _apply_judgment_to_row(row: dict, judgment: dict) -> None:
    """已判定的行：四构件与总体置信度以判定为准展示（标记「已判定」）。

    - 四构件格 = 判定档位标签（``DOWNGRADE_LABELS``）+「（已判定）」；研究
      局限性格不再拼评价聚合/建议串（定稿优先；聚合计数与建议保留在
      ``detail.rob`` / ``detail.grade`` 里并列可查）；
    - 总体置信度格 = 判定档（``GRADE_LEVELS`` + 圆点符号）+「（已判定）」；
    - ``empty_cells`` 只保留效应类留空（四构件/置信度已有定稿值，不再算
      「未评价」空格）；GRADES 列的「未评价/按无降级计入」脚注被判定脚注
      取代（显示值已不是建议，旧脚注会自相矛盾）。
    """
    label = row["label"]
    components = judgment["components"]
    for name in ("rob", "inconsistency", "imprecision", "publication_bias"):
        row["cells"][name] = f"{grade.DOWNGRADE_LABELS[components[name]]}（已判定）"
    overall = judgment["overall"]
    row["cells"]["certainty"] = (f"{grade.GRADE_LEVELS[overall]} "
                                 f"{grade.CERTAINTY_SYMBOLS[overall]}（已判定）")
    row["empty_cells"] = [cell for cell in row["empty_cells"] if cell == "effect"]
    source_text = "采纳自动建议" if judgment["source"] == "adopted" else "人工判定"
    row["footnotes"] = [
        note for note in row["footnotes"]
        if not (note.startswith(f"「{label}」")
                and any(word in note for word in _JUDGED_COLUMN_LABELS))
    ]
    row["footnotes"].append(
        f"「{label}」已判定（{source_text}）：四构件与总体置信度以判定为准，"
        "自动建议保留在明细中并列展示。")


def _sof_matrix(rows: list[dict]) -> list[list[str]]:
    return [[row["cells"][key] for key in
             ("label", "n_studies", "effect", "rob", "inconsistency", "imprecision",
              "publication_bias", "certainty")] for row in rows]


def _sof_csv(rows: list[dict], notes: list[str]) -> bytes:
    return _csv_bytes(list(SOF_COLUMNS), _sof_matrix(rows), notes)


def _sof_docx(rows: list[dict], notes: list[str]) -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("证据概览表（Summary of Findings）", 0)
    groups = (["结局与效应"] * 3) + (["GRADE 降级构件"] * 4) + ["总体置信度"]
    _add_table(document, list(SOF_COLUMNS), groups, _sof_matrix(rows))
    for note in notes:
        document.add_paragraph(note, style="List Bullet")
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

def register_tables_routes(
    app: Any,
    require_user: Callable[..., dict],
    task_or_404: Callable[[str], Any],
    task_visible: Callable[[Any, dict], bool],
    screener_db: Callable[..., Path],
    library_unavailable_message: str,
    arbitration_store: Callable[[str, dict], Any] | None = None,
    arbitration_read_store: Callable[[str, dict], Any] | None = None,
    guard_relations: Callable[[Any, Path], dict | None] | None = None,
) -> None:
    """在 ``app`` 上注册 W7 两个表生成端点 + 判定写回端点（main.py 一行调用）。

    ``library_unavailable_message`` = ``main.SCREENER_LIBRARY_UNAVAILABLE_MESSAGE``
    （终审 #05，注册参数保留兼容）：个人库被外部进程持锁/暂时不可读时各
    端点 503 的形状由 ``team_http_errors`` 的统一出口给出，那句话就是该
    既有十语言词条、逐字不变，与仲裁/一致性端点同一口径（判定库的读写
    失败也走同一 503）。

    ``arbitration_store`` = ``main._arbitration_store``（收尾清债 C1）：带
    ``rob_tool`` 的 SoF 与判定写回共用权限闸的宿主判定函数，注册期注入
    （见 ``_consensus_gate`` 文档）；``None`` 时闸内退回请求期导入兜底。
    """

    def _info(task_id: str, user: dict) -> Any:
        info = task_or_404(task_id)
        if not task_visible(info, user):
            raise _error("tables_task_forbidden", "tables.task_forbidden", status=403)
        return info

    def _library_unavailable() -> HTTPException:
        """库被占用/损坏（sqlite 异常）→ 503 稍后重试（终审 #05）。

        读路径绝不落全局 500 兜底；形状由统一出口函数给出（原因代码 +
        那句原话 + 词典键 + 可重试），那句话逐字不变（前端 T() 直渲染）。
        复审 r2：仅覆盖 OperationalError（locked/busy）与损坏类 DatabaseError；
        ``sqlite3.ProgrammingError``（调用写法缺陷）由调用点显式上抛，不吞。
        """
        return screener_library_busy_http()

    def _map_library_db_error(scope: str, exc: sqlite3.DatabaseError) -> HTTPException:
        """sqlite 异常 → 503（带日志）；ProgrammingError（缺陷）原样上抛。

        口径对齐仲裁先例（coscreen/screening_arbitration.py:498/:520：
        ``except sqlite3.ProgrammingError: raise`` 再捕父类降级）——锁忙/
        损坏是运行环境问题（503 可重试），绑定/写法错误是代码缺陷，必须
        冒泡可见，不得冒充「库不可用」。
        """
        if isinstance(exc, sqlite3.ProgrammingError):
            raise exc
        logger.warning("W7 表生成读库失败（%s，降级 503）：%r", scope, exc)
        return _library_unavailable()

    def _load_judgments(info: Any) -> dict[tuple[str, str, str, str], dict]:
        """任务协作库里的定稿判定；判定库不可用 → 503（与读库同口径）。"""
        store = collaboration_mod.shared_store_path(info.dir)
        try:
            return sof_judgments_core.load_judgments(store)
        except sof_judgments_core.SofJudgmentStoreUnavailable as exc:
            logger.warning("判定库读取失败（降级 503）：%s", exc)
            raise _library_unavailable() from exc

    def _may_read_consensus_evidence(task_id: str, user: dict) -> bool:
        """该读者是否可读 grade-input 闸内的聚合证据（属主/裁决员）。

        复用同一 ``_consensus_gate``（同一判定函数，不造第二份口径）：403 =
        无权；其余（409 legacy/503）按既有语义透出，不在这里吞。
        """
        try:
            _consensus_gate(task_id, user, arbitration_store, arbitration_read_store,
                            read=True)
        except HTTPException as exc:
            if exc.status_code == 403:
                return False
            raise
        return True

    @app.post("/api/tasks/{task_id}/tables/characteristics")
    def tables_characteristics(task_id: str, body: CharacteristicsIn,
                               screener: str | None = Query(default=None),
                               detail: int = Query(default=0),
                               user: dict = Depends(require_user)):
        info = _info(task_id, user)
        # 只读：ensure=False，库不存在时不懒建（零写入；缺库 = 空表）
        db_path = screener_db(info, screener or user["username"], ensure=False)
        # 库文件读不出来（空文件、坏文件、缺表）：照实说「文件坏了，恢复原库」，
        # 不把它当成「一条记录都没有」算出一张表，更不把坏文件补成空库（与
        # tables_sof 同一口径）。问的人自己的库与属主库都在入口处拒绝；文件
        # 不在了、被占用、开关关着、桌面模式都不在这里拦，按下面的原路走。
        refusal = library_unreadable.own_library_refusal(Path(db_path))
        if refusal is not None:
            raise refusal
        owner = collaboration_mod.get_owner(
            collaboration_mod.shared_store_path(info.dir), task_id=info.task_id)
        if owner is not None:
            owner_refusal = library_unreadable.own_library_refusal(
                Path(screener_db(info, str(owner["owner_username"]), ensure=False)))
            if owner_refusal is not None:
                raise owner_refusal
        # 表里还带着其他成员：谁的库读不出来都在入口照实拒绝（同一句、同一族），
        # 不把谁的坏库当成「一条记录都没有」算进表里，更不在聚合路上把坏文件
        # 补成空库。问的人自己和属主的那两道在上面，已经拦过了。
        for other_path in (getattr(info, "db_files", None) or []):
            if Path(other_path) == Path(db_path):
                continue
            other_refusal = library_unreadable.own_library_refusal(Path(other_path))
            if other_refusal is not None:
                raise other_refusal
        # D1-72 / B4b-1：当前 Table 1 排除已归档报告（含其编码值）。归档键从
        # 属主库读（团队成员视角亦然）；读失败 = 未知 → 503 storage_unavailable，
        # 绝不当作「没有归档」。历史上不可确认的库（缺表）→ 空集（旧任务无归档语义）。
        try:
            owner = collaboration_mod.get_owner(
                collaboration_mod.shared_store_path(info.dir), task_id=info.task_id)
            identity_db = (screener_db(info, str(owner['owner_username']), ensure=False)
                           if owner else db_path)
            archived_keys = corrections_mod.archived_report_keys_for(Path(identity_db))
        except (corrections_mod.ArchiveUnavailable,
                collaboration_mod.OwnerUnavailableError) as exc:
            logger.warning("Table 1 归档键读取失败（降级 503）：%r", exc)
            raise _library_unavailable() from exc
        try:
            study_links = (
                included_mod.report_study_map(Path(db_path))
                if getattr(body, "study_dimension", False) else None)
        except sqlite3.DatabaseError as exc:
            raise _map_library_db_error("characteristics-studies", exc) from exc
        try:
            payload = _table1_payload(Path(db_path), body,
                                      archived_keys=archived_keys,
                                      study_links=study_links, identity_db=Path(identity_db))
        except sqlite3.DatabaseError as exc:
            # 终审 #05：外部工具持锁（OperationalError locked/busy）或库损坏
            # 不再落全局 500——契约 §四「库被占用」承诺 503 稍后重试。
            raise _map_library_db_error("characteristics", exc) from exc
        if detail:
            study_dimension = bool(payload.get("study_dimension"))
            body_out = {
                "table": "characteristics",
                "generated_at": _today(),
                "inclusion": payload["inclusion"],
                "sort": payload["sort"],
                "columns": [{"id": dim["id"], "name": dim["name"],
                             "column": dim["column"], "section": dim["section"]}
                            for dim in payload["dimensions"]],
                "rows": [],
                "n_rows": len(payload["rows"]),
                "notes": _table1_notes(),
            }
            for row in payload["rows"]:
                item = {"zotero_key": row["zotero_key"], "title": row.get("title", ""),
                        "authors_year": payload["author_year"].get(
                            row["zotero_key"], ""),
                        "values": {dim["column"]: row.get(dim["column"], "") or ""
                                   for dim in payload["dimensions"]}}
                if study_dimension:
                    item["study_ids"] = row.get(TABLE1_STUDY_COLUMN, "")
                body_out["rows"].append(item)
            # 研究维度是可选追加键：未请求时响应键集合与旧版逐字一致。
            if study_dimension:
                body_out["study_dimension"] = True
            return body_out
        if body.format == "docx":
            return _file_response(_table1_docx(payload), _DOCX_MEDIA,
                                  f"table1-{task_id}.docx")
        return _file_response(_table1_csv(payload), "text/csv; charset=utf-8",
                              f"table1-{task_id}.csv")

    @app.post("/api/tasks/{task_id}/tables/sof")
    def tables_sof(task_id: str, body: SofIn,
                   screener: str | None = Query(default=None),
                   detail: int = Query(default=0),
                   user: dict = Depends(require_user)):
        info = _info(task_id, user)
        if body.rob_tool:
            # 研究局限性列聚合全员评价档位：权限与 grade-input 完全同一判定，
            # 不通过时在校验工具之前就 403（响应中不含任何档位）。
            _consensus_gate(task_id, user, arbitration_store, arbitration_read_store,
                            read=True)
            # 后续聚合/回显一律用注册表返回的**规范 id**（终审 #08）：get_tool
            # 内部 strip 使带首尾空白的 rob_tool 通过校验，但评价聚合按 tool_id
            # 精确匹配，未规范化的原串会命中 0 条 → 研究局限性全空、总体置信度
            # 被静默上调为「高」。规范 id 与 grade-input 侧同一取值。
            body.rob_tool = _rob_tool_or_error(body.rob_tool)["id"]
        db_path = screener_db(info, screener or user["username"], ensure=False)
        # 库文件读不出来（空文件、坏文件、缺表）：照实说「文件坏了，恢复原库」，
        # 不把它当成「这个人一条记录都没有」导出一张少内容的表，也不再落服务器
        # 错误；这次导出不往坏文件里写一个字节。文件不在了、被占用、开关关着、
        # 桌面模式都不在这里拦，按下面的原路走。
        refusal = library_unreadable.own_library_refusal(Path(db_path))
        if refusal is not None:
            raise refusal
        if guard_relations is not None:
            # 团队任务里成员视角的关系来源固定是属主库（guard_relations 读它）：
            # 属主库读不出来时同样照实拒绝，不让它的坏文件落成服务器错误。
            owner = collaboration_mod.get_owner(
                collaboration_mod.shared_store_path(info.dir), task_id=info.task_id)
            if owner is not None:
                owner_refusal = library_unreadable.own_library_refusal(
                    Path(screener_db(info, str(owner["owner_username"]), ensure=False)))
                if owner_refusal is not None:
                    raise owner_refusal
        judgments = _load_judgments(info)
        if judgments and any(
                block.get("adopted_snapshot") is not None
                or (isinstance(block.get("prev"), dict)
                    and block["prev"].get("adopted_snapshot") is not None)
                for block in judgments.values()):
            # 只有带采纳快照（当前或 prev 里）的判定才携带 grade-input 闸内的
            # 聚合证据；无 consensus:write 的读者按 I-19 裁剪快照（判定块本身
            # 仍可见）。
            if not _may_read_consensus_evidence(task_id, user):
                judgments = {key_: _redact_judgment_block(block)
                             for key_, block in judgments.items()}
        relations = guard_relations(info, Path(db_path)) if guard_relations else None
        try:
            rows, notes, params = _sof_rows(Path(db_path), info, body, judgments,
                                            relations=relations)
        except sqlite3.DatabaseError as exc:
            # 终审 #05：与 Table 1 同口径——库被持锁/损坏 → 503，不落全局 500。
            raise _map_library_db_error("sof", exc) from exc
        if detail:
            return {
                "table": "sof",
                "generated_at": _today(),
                "params": params,
                "columns": list(SOF_COLUMNS),
                "rows": rows,
                "footnotes": notes + [note for row in rows for note in row["footnotes"]],
            }
        all_notes = notes + [note for row in rows for note in row["footnotes"]]
        if body.format == "docx":
            return _file_response(_sof_docx(rows, all_notes), _DOCX_MEDIA,
                                  f"sof-{task_id}.docx")
        return _file_response(_sof_csv(rows, all_notes), "text/csv; charset=utf-8",
                              f"sof-{task_id}.csv")

    @app.put("/api/tasks/{task_id}/tables/sof/judgment")
    def tables_sof_judgment(task_id: str, body: SofJudgmentIn,
                            screener: str | None = Query(default=None),
                            user: dict = Depends(require_user)):
        """判定写回（契约 §八）：把一个结局四元组的 GRADE 判定定稿并留痕。

        权限 = 属主/裁决员（``consensus:write``），与 grade-input 完全同一
        判定函数（``_consensus_gate``，仅换词条）；权限闸在**任何建表/写入
        之前**——普通成员 403 时协作库零写入。四元组必须存在于当前筛选员
        分析库的效应分层（与 SoF 行同源），未知 → 400 结构化。
        ``adopt_from_suggestion=true`` 时忽略手工 components/overall，取
        服务端现算的当前建议（判定与快照同源落盘，防客户端伪造建议、防
        建议事后变化说不清）。
        """
        info = _info(task_id, user)
        _consensus_gate(task_id, user, arbitration_store,
                        code="tables_judgment_requires_consensus",
                        message_key="tables.judgment_requires_consensus")

        db_path = screener_db(info, screener or user["username"], ensure=False)
        key = (str(body.comparison).strip(), str(body.outcome).strip(),
               str(body.timepoint).strip(), str(body.measure).strip())
        try:
            strata = _effect_strata(Path(db_path)) if Path(db_path).is_file() else {}
        except sqlite3.DatabaseError as exc:
            # 个人库被持锁/损坏 → 503（评审阻断项）：与 Table 1 / SoF 读端点
            # 同一口径，绝不落全局 500。
            raise _map_library_db_error("sof-judgment", exc) from exc
        if not all(key) or key not in strata:
            raise _error(
                "tables_judgment_outcome_unknown", "tables.judgment_outcome_unknown",
                params={"comparison": key[0], "outcome": key[1],
                        "timepoint": key[2], "measure": key[3],
                        "available": [list(item) for item in sorted(
                            strata, key=lambda k: (k[1].casefold(), k[2], k[0], k[3]))]})

        if body.adopt_from_suggestion:
            # 采纳路径要现算建议：rob 构件建议依赖评价聚合，工具校验与规范
            # id 归一同 SoF 读取（终审 #08 口径）。手工判定不读评价聚合，
            # 请求里带的 rob_tool 一律忽略（评审低项：不因无关工具 400）。
            rob_tool = _rob_tool_or_error(body.rob_tool)["id"] if body.rob_tool else None
            sof_body = SofIn(outcomes=[key[1]], model=body.model,
                             ci_method=body.ci_method, rob_tool=rob_tool,
                             initial_design=body.initial_design)
            adopt_relations = guard_relations(info, Path(db_path)) if guard_relations else None
            try:  # D1-70：采纳路径同样评估守卫判据——命中即结构化 409（无可采纳）
                analysis_mod.selected_effects(Path(db_path), key[0], key[1], key[2],
                                              key[3], relation_index=adopt_relations)
            except analysis_mod.DependentSynthesisInputs:
                raise
            except sqlite3.DatabaseError as exc:
                raise _map_library_db_error("sof-judgment-adopt", exc) from exc
            try:
                rows, _notes, _params = _sof_rows(Path(db_path), info, sof_body,
                                                  relations=adopt_relations)
            except sqlite3.DatabaseError as exc:
                raise _map_library_db_error("sof-judgment-adopt", exc) from exc
            row = next((item for item in rows
                      if (item["comparison"], item["outcome"], item["timepoint"],
                          item["measure"]) == key), None)
            if row is None:  # 已按 strata 校验过；此分支只是防御性兜底
                raise _error("tables_judgment_outcome_unknown",
                             "tables.judgment_outcome_unknown",
                             params={"comparison": key[0], "outcome": key[1],
                                     "timepoint": key[2], "measure": key[3],
                                     "available": []})
            suggestions = row["detail"]["grade"]["suggestions"]
            quality = row["detail"]["grade"]["quality"]
            if "final_quality" not in quality:
                # 无合成结果（单项研究/无效应数据/合成被拒）时 SoF 本就拒绝
                # 给出总体置信度建议；采纳不能按「全构件无降级」凑出「高」。
                raise _error(
                    "tables_judgment_adopt_unavailable",
                    "tables.judgment_adopt_unavailable",
                    params={"reason": quality.get("skipped")
                            or quality.get("error") or "no_synthesis"})
            components = {name: suggestions[name]["level"]
                          for name in sof_judgments_core.COMPONENTS}
            overall = quality["final_quality"]
            snapshot = {
                "components": {name: {"level": suggestions[name]["level"],
                                      "signal": suggestions[name]["signal"]}
                               for name in sof_judgments_core.COMPONENTS},
                "overall": overall,
                "initial_design": body.initial_design,
                "n_studies": row["n_studies"],
                "params": {"model": body.model, "ci_method": body.ci_method,
                           "rob_tool": rob_tool,
                           "initial_design": body.initial_design},
            }
            source = "adopted"
        else:
            if body.components is None or body.overall is None:
                raise _error("tables_judgment_missing_fields",
                             "tables.judgment_missing_fields",
                             params={"missing": [name for name in ("components",
                                                                   "overall")
                                                 if getattr(body, name) is None]})
            components = body.components.model_dump()
            overall = body.overall
            snapshot = None
            source = "manual"

        store = collaboration_mod.shared_store_path(info.dir)
        try:
            block, replaced = sof_judgments_core.save_judgment(
                store, comparison=key[0], outcome=key[1], timepoint=key[2],
                measure=key[3], components=components, overall=overall,
                note=str(body.note or ""), source=source,
                adopted_snapshot=snapshot, decided_by=int(user["user_id"]))
        except sof_judgments_core.SofJudgmentStoreUnavailable as exc:
            logger.warning("判定写入失败（降级 503）：%s", exc)
            raise _library_unavailable() from exc
        return {"table": "sof_judgment", "judgment": block, "replaced": replaced}
