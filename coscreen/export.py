"""决策导出 / 回导 / RIS 导出 —— CSV 契约见 SPEC.md §6，RIS 见 SPEC §6bis，
复筛导出（decisions2 / 高亮 Markdown）见 SPEC.md §14。

- 导出列固定为 DECISION_COLUMNS，按 import_order 排序，保证确定性；
- 导出的 zotero_key 与导入值逐一对应（主键原样输出）；
- "导出 → 重新导入" 必须无损还原决策（import_decisions_csv）；
- 回导兼容旧文件，忽略已停用的自由文本标签列和个人标记列；
- export_articles_ris 把按决策筛选后的文献写为标准 RIS（Zotero 可再导入）；
- 复筛扩展（SPEC §14，additive）：export_stage2_decisions 导出复筛决策 CSV
  （同初筛，附 DOI、Journal、Author(s)）、export_highlights_markdown 导出高亮笔记 Markdown、
  export_articles_ris 以 decision_source="stage2" 导出复筛纳入 RIS。
- 编码扩展（SPEC §15.3，additive）：export_coding_matrix 导出「文献 × 维度」
  矩阵 CSV、export_coding_long 导出长表 CSV、export_coding_notes_markdown
  导出备注/OCR Markdown；三者均为 utf-8-sig、按 import_order 排序、确定性。
- 标签扩展（additive）：export_decisions / export_stage2_decisions 接受可选的
  ``tag_export``（接口层读好算好的标签列：每个标签一列 0/1，最后一列合并写法），
  追加到基础列之后。默认不导出标签。
"""

from __future__ import annotations

import re
import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from coscreen.research_trace import TraceContext
from pathlib import Path

import pandas as pd

from coscreen import db as db_mod
from coscreen.fulltext import COLOR_LABELS, list_highlights, list_stage2_decisions
from coscreen.models import Article

StrPath = str | Path

#: review67 M-11（2026-11-12 评审 verified）：CSV 公式注入防护——对齐
#: tables_api._csv_cell / MM-05 仓内口径；以这些字符开头的字符串单元格
#: 前缀 ``'``，防 Excel/WPS 打开即按公式执行（=HYPERLINK / +cmd / -2@ 等）。
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_escape_cell(value):
    # review67 M-11 集成修订：带符号**数值字面量**（-0.5/+0.5/-1e-3）原样
    # 输出——与 tables_api._csv_cell / analysis_audit_report.cell 的既有
    # 口径对齐（r1/r2 评审裁定），否则同数据的导出与表格两出口数字分叉
    # （test_2_1_5_w7_tables 逐行对钉）；真正的公式（=…/+cmd/-2+1 这类
    # float 解析失败的带符号串）仍加 ' 前缀。
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_PREFIXES):
        stripped = value.lstrip()
        if stripped.startswith(("+", "-")):
            try:
                float(stripped)
            except ValueError:
                pass
            else:
                return value
        return "'" + value
    # 前导撇号本身也双写标记（对齐读侧 _csv_unescape_cell 的「剥一个撇」约定，
    # 保证合法撇号开头数据往返无损——否则读侧会把用户数据的前导撇误剥）。
    if isinstance(value, str) and value.startswith("'"):
        return "'" + value
    return value


def _csv_unescape_cell(value):
    """写侧转义的对称剥离（decisions.csv「导出→回导无损」约定；Excel 同名
    惯例：前导 ``'`` 表示被转义单元格）。

    review67 round2（deepseek 复审 M-11）：**只在剥后确实是转义形态时才剥**
    ——本产品的转义只产生于「公式前缀/前导撇」双写，其余前导撇是外部数据
    的合法字符（如标题 ``'Tis the season``）；无条件剥会静默改写外部 CSV。
    """
    if isinstance(value, str) and value.startswith("'"):
        rest = value[1:]
        if rest.startswith(_CSV_FORMULA_PREFIXES) or rest.startswith("'"):
            return rest
    return value


def _df_csv_safe(df: "pd.DataFrame") -> "pd.DataFrame":
    return df.apply(lambda col: col.map(_csv_escape_cell))

DECISION_COLUMNS = [
    "zotero_key",
    "title",
    "decision",
    "exclusion_reason",
    "notes",
    "screened_at",
    "DOI",
    "Journal",
    "Author(s)",
    "Imported source file(s)",
]


def _tag_export_plan(tag_export: dict | None) -> tuple[list[str], dict, str, dict]:
    """接口层带来的标签列（可选）：0/1 列名、每行的 0/1、合并列名、每行的合并写法。

    列的次序、名字和取值都由接口层算好（这里不读标签库），只负责把列接到
    基础列的后面。没带（默认 None）时四项全空：导出与不带标签的旧版
    逐字节相同。合并写法这类以 ``=``、``+``、``-``、``@`` 开头的数据格照
    ``_df_csv_safe`` 的既有防公式规矩转义（整张表都会过一遍，新列也在内）。
    """
    if not tag_export:
        return [], {}, "", {}
    return (list(tag_export.get("columns") or []),
            tag_export.get("cells") or {},
            str(tag_export.get("summary_column") or ""),
            tag_export.get("summary") or {})


def _tag_export_columns(tag_export: dict | None) -> list[str]:
    """整份文件的列清单：基础列原样在前，其后接标签的 0/1 列和合并列。"""
    tag_columns, _cells, summary_column, _summary = _tag_export_plan(tag_export)
    return DECISION_COLUMNS + tag_columns + ([summary_column] if summary_column else [])


def _article_export_metadata(article: Article | None) -> dict[str, str]:
    """Bibliographic fields are additive; missing metadata stays blank."""
    return {
        "DOI": (article.doi or "") if article else "",
        "Journal": (article.journal or "") if article else "",
        "Author(s)": (article.authors or "") if article else "",
    }


def _imported_source_files(db_path: StrPath) -> dict[str, str]:
    """Read actual activated filenames, including overlapping source records.

    Never infer a filename from a provider label. Legacy raw provenance is a
    fallback; missing provenance stays blank. No database writes or migrations.
    """
    names: dict[str, set[str]] = {}
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "workflow_source_records" in tables:
            for key, filename in conn.execute(
                "SELECT canonical_key,filename FROM workflow_source_records "
                "WHERE state='active' AND canonical_key IS NOT NULL"
            ):
                if filename:
                    names.setdefault(key, set()).add(filename)
        if "articles" in tables:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(articles)")}
            links = (dict(conn.execute("SELECT zotero_key,is_duplicate_of FROM articles"))
                     if "is_duplicate_of" in columns else {})
            for key, raw in conn.execute("SELECT zotero_key,raw_json FROM articles"):
                if key in names:
                    continue
                try:
                    data = json.loads(raw or "{}")
                except (TypeError, ValueError):
                    continue
                filename = data.get("source_file") if isinstance(data, dict) else None
                if isinstance(filename, str) and filename.strip():
                    names.setdefault(key, set()).add(filename)
            # Title-review decisions update the article links, not source rows.
            # Keep the original key's names for historical decisions and add
            # them to the live keeper only when the chain has a valid root.
            for key, filenames in list(names.items()):
                current, seen = key, set()
                while current in links and links[current] and current not in seen:
                    seen.add(current)
                    current = links[current]
                if current in links and current not in seen and current != key:
                    names.setdefault(current, set()).update(filenames)
    return {key: "; ".join(sorted(values, key=lambda value: (value.casefold(), value)))
            for key, values in names.items()}


def export_decisions(db_path: StrPath, out_csv: StrPath, *, source_db: StrPath | None = None,
                     tag_export: dict | None = None) -> Path:
    """把 decisions 表导出为 CSV（按文献导入顺序）；返回写入路径。

    ``tag_export``（可选）是接口层算好的标签数据：``{"columns": [0/1 列名…],
    "cells": {文献键: {列名: 0|1}}, "summary_column": 合并列名,
    "summary": {文献键: 合并写法}}``——导出的是文献本人的标签，由接口层读好
    交进来，这里不读标签库，只把这些列接到基础列的后面。默认 None 时
    不加任何列，导出与旧版逐字节相同。
    """
    decisions = db_mod.list_decisions(db_path)  # 已按 import_order 排序
    articles = {a.zotero_key: a for a in db_mod.list_articles(db_path, include_duplicates=True)}
    sources = _imported_source_files(source_db or db_path)
    tag_columns, tag_cells, summary_column, tag_summary = _tag_export_plan(tag_export)
    df = pd.DataFrame(
        [
            {
                "zotero_key": d["zotero_key"],
                "title": articles[d["zotero_key"]].title if d["zotero_key"] in articles else "",
                "decision": d["decision"],
                "exclusion_reason": d.get("exclusion_reason", "") or "",
                "notes": d.get("notes", "") or "",
                "screened_at": d["screened_at"],
                **_article_export_metadata(articles.get(d["zotero_key"])),
                "Imported source file(s)": sources.get(d["zotero_key"], ""),
                **{column: tag_cells.get(d["zotero_key"], {}).get(column, 0)
                   for column in tag_columns},
                **({summary_column: tag_summary.get(d["zotero_key"], "")}
                   if summary_column else {}),
            }
            for d in decisions
        ],
        columns=_tag_export_columns(tag_export),
    )
    out = Path(out_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = _df_csv_safe(df)  # review67 M-11：公式注入转义（四导出同口径）
    df.to_csv(out, index=False, encoding="utf-8-sig")
    return out


def export_stage2_decisions(db_path: StrPath, out_csv: StrPath, *, source_db: StrPath | None = None,
                            tag_export: dict | None = None) -> Path:
    """把复筛决策（stage2_decisions，SPEC §14）导出为 CSV；列与初筛完全相同。

    按文献导入顺序排序（确定性）；返回写入路径。``tag_export`` 同
    :func:`export_decisions`（接口层算好的标签列，接到既有列后面；默认不加）。
    """
    decisions = list_stage2_decisions(db_path)  # 已按 import_order 排序
    sources = _imported_source_files(source_db or db_path)
    articles = {
        a.zotero_key: a
        for a in db_mod.list_articles(db_path, include_duplicates=True)
    }
    tag_columns, tag_cells, summary_column, tag_summary = _tag_export_plan(tag_export)
    df = pd.DataFrame(
        [
            {
                "zotero_key": d["zotero_key"],
                "title": articles[d["zotero_key"]].title if d["zotero_key"] in articles else "",
                "decision": d["decision"],
                "exclusion_reason": d.get("exclusion_reason", "") or "",
                "notes": d.get("notes", "") or "",
                "screened_at": d["screened_at"],
                **_article_export_metadata(articles.get(d["zotero_key"])),
                "Imported source file(s)": sources.get(d["zotero_key"], ""),
                **{column: tag_cells.get(d["zotero_key"], {}).get(column, 0)
                   for column in tag_columns},
                **({summary_column: tag_summary.get(d["zotero_key"], "")}
                   if summary_column else {}),
            }
            for d in decisions
        ],
        columns=_tag_export_columns(tag_export),
    )
    out = Path(out_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = _df_csv_safe(df)  # review67 M-11：公式注入转义（四导出同口径）
    df.to_csv(out, index=False, encoding="utf-8-sig")
    return out


def load_decisions_csv(path: StrPath) -> pd.DataFrame:
    """读取决策 CSV：校验必需列存在，decision 统一小写。"""
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    missing = [c for c in ("zotero_key", "decision") if c not in df.columns]
    if missing:
        raise ValueError(f"决策 CSV 缺少必需列: {missing}，实际列为 {list(df.columns)}")
    # review67 M-11：剥离本产品写侧的公式转义前缀（对称往返；Excel 同惯例）。
    df = df.drop(columns=["tags"], errors="ignore")
    df = df.apply(lambda col: col.map(_csv_unescape_cell))
    df["decision"] = df["decision"].str.strip().str.lower()
    return df


def import_decisions_csv(db_path: StrPath, csv_path: StrPath, *, trace_context: TraceContext | None = None) -> int:
    """把导出的决策 CSV 恢复进 decisions 表（按 zotero_key upsert，原子）。

    - 整批校验（decision 合法、zotero_key 已在 articles 表）通过后单事务
      批量写入，不留部分导入状态；
    - zotero_key 不在库时 ValueError（列出未知键，防止错库回导）；
    - 兼容含旧标签列的文件。回导仅恢复筛选决定，不修改个人标记。
    - 返回恢复的决策条数。
    """
    if trace_context is None:
        df = load_decisions_csv(csv_path)
        return db_mod.restore_decisions(db_path, df.to_dict("records"))
    import hashlib
    import io
    import uuid
    from dataclasses import replace

    # Hash and parse the same bytes; the trusted caller supplies task/actor identity.
    payload = Path(csv_path).read_bytes()
    df = load_decisions_csv(io.BytesIO(payload))
    context = replace(trace_context, source="import",
                      source_record_id="sha256:" + hashlib.sha256(payload).hexdigest(),
                      batch_id=trace_context.batch_id or str(uuid.uuid4()))
    return db_mod.restore_decisions(db_path, df.to_dict("records"), trace_context=context)


# ---------------------------------------------------------------------------
# RIS 导出（SPEC §6bis）：按决策筛选文献，写出 Zotero 可再导入的标准 RIS
# ---------------------------------------------------------------------------

#: Zotero item_type -> RIS TY 参考类型映射；未识别/缺失类型回退 JOUR。
_RIS_TYPE_MAP = {
    "journalArticle": "JOUR",
    "bookSection": "CHAP",
    "report": "RPRT",
    "thesis": "THES",
    "webpage": "ELEC",
}


def _ris_type(item_type: str) -> str:
    """Zotero item_type 映射为 RIS TY 类型；未识别/缺失回退 JOUR。"""
    return _RIS_TYPE_MAP.get((item_type or "").strip(), "JOUR")


def _ris_one_line(value: object) -> str:
    """把字段值规整为单行文本：RIS 一个标签一行，内部换行会撕裂记录。"""
    text = "" if value is None else str(value)
    return re.sub(r"\s*[\r\n]+\s*", " ", text).strip()


def _ris_split(value: str, sep: str) -> list[str]:
    """按分隔符切分多值字段（作者用";"、标签用","），去首尾空白、丢弃空段。"""
    return [seg.strip() for seg in re.split(sep, value or "") if seg.strip()]


def _ris_record(art: Article) -> list[str]:
    """一篇文献 -> RIS 记录的行列表（不含行尾符），以 ER 终止行收尾。

    字段顺序：TY/TI/AU（作者按";"切分，每段一行）/JO/PY/DO（非空才写）/
    AB（非空才写）/UR（非空才写）/KW（原始文献关键词，每项一行）/ID/ER。
    """
    lines = [
        f"TY  - {_ris_type(art.item_type)}",
        f"TI  - {_ris_one_line(art.title)}",
    ]
    lines += [f"AU  - {_ris_one_line(a)}" for a in _ris_split(art.authors, ";")]
    lines.append(f"JO  - {_ris_one_line(art.journal)}")
    lines.append(f"PY  - {_ris_one_line(art.year)}")
    if art.doi:
        lines.append(f"DO  - {_ris_one_line(art.doi)}")
    if art.abstract:
        lines.append(f"AB  - {_ris_one_line(art.abstract)}")
    if art.url:
        lines.append(f"UR  - {_ris_one_line(art.url)}")
    # RIS parsers preserve repeated KW fields as a list. Never use screening
    # decisions or the private tag catalogue as bibliographic metadata.
    raw = art.raw if isinstance(art.raw, dict) else {}
    for field in ("keywords", "KW", "Keywords", "Author Keywords"):
        keywords = raw.get(field)
        if isinstance(keywords, str):
            keywords = _ris_split(keywords, ";")
        if isinstance(keywords, (list, tuple)) and keywords:
            lines.extend(f"KW  - {_ris_one_line(word)}" for word in keywords
                         if isinstance(word, str) and word.strip())
            break
    lines.append(f"ID  - {_ris_one_line(art.zotero_key)}")
    lines.append("ER  - ")
    return lines


def export_articles_ris(
    db_path: StrPath,
    out_ris: StrPath,
    decision_filter: str = "include",
    decision_source: str = "stage1",
    exclude_keys: set[str] | None = None,
) -> Path:
    """把按决策筛选后的非重复文献导出为 RIS 文件；返回写入路径。

    - 只保留 decision == decision_filter 的文献；无决策的条目一律跳过；
    - decision_source（SPEC §14 additive）："stage1"（默认）读初筛 decisions
      表，"stage2" 读复筛 stage2_decisions 表；其他值 ValueError；
    - 顺序 = 文献导入顺序（import_order），两次调用字节级一致（确定性）；
    - UTF-8 无 BOM，CRLF 行尾（RIS 惯例）；记录间以一个空行分隔；
    - 空选择写空文件（RIS 无表头概念），同样返回路径。

    ``exclude_keys``（T1-F 二轮/D1-72 当前导出口径）：已归档报告键，缺省
    None = 旧行为。
    """
    if decision_source == "stage1":
        decisions = {d["zotero_key"]: d for d in db_mod.list_decisions(db_path)}
    elif decision_source == "stage2":
        decisions = {d["zotero_key"]: d for d in list_stage2_decisions(db_path)}
    else:
        raise ValueError(
            f"未知 decision_source: {decision_source!r}，必须为 'stage1' 或 'stage2'"
        )
    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    selected = [
        art
        for art in db_mod.list_articles(db_path)  # 非重复、按 import_order
        if decisions.get(art.zotero_key, {}).get("decision") == decision_filter
        and art.zotero_key not in excluded
    ]
    blocks = [
        "\r\n".join(
            _ris_record(art)
        )
        for art in selected
    ]
    text = "\r\n\r\n".join(blocks)
    if text:
        text += "\r\n"  # 末条 ER 行的收尾换行
    out = Path(out_ris)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="")
    return out


# ---------------------------------------------------------------------------
# 高亮笔记 Markdown 导出（SPEC §14）
# ---------------------------------------------------------------------------

#: Markdown 行内文本的换行折叠（v14·F4-39）：任意 CRLF/CR/LF → 单个空格。
#: 原实现只把 LF 换成空格，CRLF 文本导出后残留裸 \r（"alpha\r\nbeta" →
#: "alpha\r beta"），裸回车会让下游按行解析的列表结构错乱。口径与旧实现
#: 逐字相同（每个换行符换成一个空格，不吞相邻空白），只是把 CR 与 CRLF
#: 一并纳入。
_MARKDOWN_NEWLINE_RE = re.compile(r"\r\n|\r|\n")


def _markdown_inline(value: object) -> str:
    """把多行文本压成 Markdown 单行：每个换行符换成一个空格，其余原样。"""
    text = "" if value is None else str(value)
    return _MARKDOWN_NEWLINE_RE.sub(" ", text)


def export_highlights_markdown(db_path: StrPath, out_md: StrPath, *,
                               exclude_keys: set[str] | None = None) -> Path:
    """把高亮笔记导出为 Markdown；返回写入路径。

    结构：每篇有高亮的文献一个二级标题（按文献导入顺序），其下按页码升序
    分页罗列高亮（同页按创建顺序），每条含颜色标签、原文选段与可选笔记。
    内容不含时间戳等易变信息：同一数据库状态两次导出字节级一致（确定性）。
    """
    highlights = list_highlights(db_path)  # 全库，按 (page, id) 排序
    all_articles = db_mod.list_articles(db_path, include_duplicates=True)
    titles = {a.zotero_key: (a.title or "（无标题）") for a in all_articles}
    orders = {a.zotero_key: i for i, a in enumerate(all_articles)}

    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    by_key: dict[str, list] = {}
    for hl in highlights:
        if hl.zotero_key in excluded:  # T1-F 二轮/D1-72：归档报告不高亮导出
            continue
        by_key.setdefault(hl.zotero_key, []).append(hl)
    # 文献按导入顺序排列；无对应文献条目的高亮（理论不存在）垫底按键序
    ordered_keys = sorted(
        by_key,
        key=lambda k: (orders.get(k, len(orders)), k),
    )

    lines: list[str] = [
        "# 高亮笔记（全文复筛标注）",
        "",
        f"- 文献数：{len(ordered_keys)}；高亮数：{len(highlights)}",
    ]
    for key in ordered_keys:
        rows = by_key[key]
        lines.append("")
        lines.append(f"## {titles.get(key, '（无标题）')}")
        lines.append("")
        lines.append(f"- zotero_key：`{key}`")
        current_page = None
        for hl in rows:
            if hl.page != current_page:
                current_page = hl.page
                lines.append("")
                lines.append(f"### 第 {hl.page} 页")
                lines.append("")
            color_label = COLOR_LABELS.get(hl.color, hl.color)
            # v14·F4-39：CRLF 只归一 LF 时导出残留裸 \r（"alpha\r\nbeta" →
            # "alpha\r beta"），裸回车会让下游按行解析的列表结构错乱；与 RIS
            # 路径的 _ris_one_line 同口径把任意换行序列折叠为单个空格。
            lines.append(
                f"- 【{color_label}】{_markdown_inline(hl.text)}"
            )
            if (hl.note or "").strip():
                lines.append(f"  - 笔记：{_markdown_inline(hl.note.strip())}")
    text = "\n".join(lines)
    if highlights:
        text += "\n"

    out = Path(out_md)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# 编码导出（SPEC §15.3）：矩阵 CSV / 长表 CSV / 备注 Markdown
# ---------------------------------------------------------------------------

#: 编码矩阵 CSV 的前两列（其后每维度一列，列名 = 维度名）
CODING_MATRIX_HEAD_COLUMNS = ["zotero_key", "title"]

#: 矩阵表头里被文献元数据占用的列名；编码维度不得覆盖它们（v14·F4-35）
_MATRIX_RESERVED_COLUMNS = frozenset(CODING_MATRIX_HEAD_COLUMNS)

#: 编码长表 CSV 的固定列（SPEC §15.3）
CODING_LONG_COLUMNS = [
    "zotero_key",
    "title",
    "dimension",
    "value",
    "note_text",
    "images_sha256",
    "ocr_texts",
]

#: 多图字段的连接符（sha256 十六进制串不含 "|"，可无损还原）
_CODING_IMG_SEP = "|"

#: 多图 OCR 文本的连接符（OCR 文本可含换行，用空行分段便于阅读）
_CODING_OCR_SEP = "\n\n"


def _coding_layer():
    """延迟导入编码数据层 coscreen.coding（SPEC §15.1）。

    延迟导入（而非模块顶层）有两个理由：其一，编码层由并行任务实现，本模块
    在编码层缺席时仍可被导出页导入并给出友好提示，而不是 ImportError 崩溃；
    其二，导出页与 CLI 的既有路径（决策/RIS/高亮）不因此多一个模块依赖。
    """
    from coscreen import coding

    return coding


def _notes_index(db_path: StrPath) -> dict[tuple[int, str], dict]:
    """全库备注索引 ``{(dim_id, zotero_key): {"id": note_id, "text": 备注文字}}``。

    优先走编码数据层的 ``list_coding_notes``（SPEC §15.1 的读侧工具，一次查询
    取回全库备注）；数据层缺席（ImportError）或没有该读接口时，按 §15.1 的
    DDL 只读直查 coding_notes（表不存在时返回空索引，不建表）。

    v14·F4-36：库文件不存在时直接返回空索引——此前的回退分支用裸
    ``sqlite3.connect(path)`` 兜底，对不存在的路径会**新建**一个空库文件
    （读备注的导出反而写盘）；损坏的库也不再折叠成「没有备注」（那会让导出
    静默产出空备注、看起来像正常结果），改为中文 ``ValueError``。
    """
    if not Path(db_path).is_file():
        return {}
    try:
        coding = _coding_layer()
    except ImportError:
        coding = None
    reader = getattr(coding, "list_coding_notes", None) if coding is not None else None
    if callable(reader):
        try:
            return {
                (int(row["dimension_id"]), str(row["zotero_key"])): {
                    "id": int(row["id"]),
                    "text": row.get("text") or "",
                }
                for row in (reader(db_path) or [])
            }
        except sqlite3.DatabaseError:
            # 损坏/不可读的库：转到只读回退，由它给出明确中文错误（绝不把
            # 「读不了」折叠成「没有备注」）。
            pass

    try:
        # 只读 URI 打开：不建文件、不建表、不触发自愈迁移（docstring 契约）。
        with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro",
                                     uri=True)) as conn:
            rows = conn.execute(
                "SELECT id, dimension_id, zotero_key, text FROM coding_notes "
                "ORDER BY dimension_id, id"
            ).fetchall()
    except sqlite3.OperationalError as exc:  # 表不存在：视作没有备注
        if "no such table" in str(exc).lower():
            return {}
        raise ValueError(f"编码备注无法读取（数据库不可用）：{exc}") from exc
    except sqlite3.Error as exc:  # 损坏 / 非 sqlite 文件
        raise ValueError(f"编码备注无法读取（数据库不可用）：{exc}") from exc
    return {
        (int(dim_id), str(key)): {"id": int(note_id), "text": text or ""}
        for note_id, dim_id, key, text in rows
    }


def read_coding_notes(db_path: StrPath, key: str) -> dict[int, dict]:
    """读取某文献的备注行：``{dim_id: {"id": note_id, "text": 备注文字}}``。

    供编码导出与编码工作台（ui/9）回显使用；读侧实现见 :func:`_notes_index`。
    """
    return {
        dim_id: row
        for (dim_id, note_key), row in _notes_index(db_path).items()
        if note_key == key
    }


def _coding_row_keys(
    db_path: StrPath, coding, notes: dict[tuple[int, str], dict],
    exclude_keys: set[str] | None = None,
    *, articles: list[Article] | None = None,
) -> list[str]:
    """编码导出的行键（文献）：编码队列 ∪ 已有编码数据的文献，按 import_order。

    SPEC §15.3 要求行序 = import_order；行集合取「编码队列」（工作台的编码
    范围，coding_queue 缺省读设置）与「已有编码值或备注的文献」的并集——
    队列外的历史数据不因队列模式切换而在导出中静默消失。

    v14·F4-38：行集合只排除**已确认**的重复条目（``is_duplicate_of`` 非空），
    不再经 ``list_articles`` 的缺省过滤连带排除「待人工复核的标题候选组」
    成员——候选组未裁决前该文献仍是独立研究，其编码值不得在 matrix/long/
    counts 三路导出里静默消失；裁决为 duplicate 后照旧排除（含其编码值）。

    ``exclude_keys``（T1-F/D1-72 活动视图口径）：已归档报告键——含其编码值、
    备注一并排除出当前导出（历史仍可读）。缺省 None/空集 = 旧行为。矩阵全量
    口径与 Table 1 的纳入过滤口径**都**生效（B4b-1 把 ``include_keys`` 分支
    的排除接上了；两份口径因此不会因归档而分叉）。
    """
    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    queue = set(coding.coding_queue(db_path))
    note_keys = {key for (_dim, key) in notes}
    valued_keys = set(coding.get_coding_values_all(db_path))  # 单连接全量，替代逐篇探测
    all_articles = (db_mod.list_articles(db_path, include_duplicates=True)
                    if articles is None else articles)
    confirmed_duplicates = _confirmed_duplicate_keys(db_path)
    keys: list[str] = []
    for art in all_articles:  # 已按 import_order 排序
        key = art.zotero_key
        if key in confirmed_duplicates or key in excluded:
            continue
        if key in queue or key in note_keys or key in valued_keys:
            keys.append(key)
    return keys


def _confirmed_duplicate_keys(db_path: StrPath) -> set[str]:
    """已确认的重复条目键（``articles.is_duplicate_of`` 非空）。

    只读直查（不建表、不迁移）；库文件缺失时视作没有重复条目。直查失败
    （表不存在/库不可读）时退回 ``list_articles`` 的两口径差集，保证**绝不**
    把已确认重复当成正常行导出。
    """
    if not Path(db_path).is_file():
        return set()
    try:
        with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro",
                                     uri=True)) as conn:
            return {row[0] for row in conn.execute(
                "SELECT zotero_key FROM articles WHERE is_duplicate_of IS NOT NULL"
            )}
    except sqlite3.Error:
        all_keys = {a.zotero_key
                    for a in db_mod.list_articles(db_path, include_duplicates=True)}
        unique_keys = {a.zotero_key for a in db_mod.list_articles(db_path)}
        return all_keys - unique_keys


def _coding_images_index(db_path: StrPath, coding) -> dict[int, list[dict]]:
    """note_id -> 图片列表：单连接全量取回（list_note_images(None)），按 id 升序。"""
    index: dict[int, list[dict]] = {}
    for image in coding.list_note_images(db_path) or []:
        index.setdefault(int(image["note_id"]), []).append(image)
    for images in index.values():
        images.sort(key=lambda img: int(img.get("id", 0)))
    return index


def _coding_notes_and_images(
    dim_id: int,
    key: str,
    notes: dict[tuple[int, str], dict],
    images_by_note: dict[int, list[dict]],
) -> tuple[str, list[dict]]:
    """(备注文字, 图片列表)；图片来自批量索引，顺序按图片 id，保证导出确定性。"""
    row = notes.get((int(dim_id), key))
    if not row:
        return "", []
    return row.get("text", "") or "", images_by_note.get(int(row["id"]), [])


def _coding_titles(db_path: StrPath, *, articles: list[Article] | None = None) -> dict[str, str]:
    """zotero_key -> 标题（含重复文献列的兜底映射，缺标题回退键本身）。"""
    return {
        a.zotero_key: (a.title or a.zotero_key)
        for a in (db_mod.list_articles(db_path, include_duplicates=True)
                  if articles is None else articles)
    }


def _coding_matrix_columns(dims: list[dict]) -> list[tuple[dict, str]]:
    """矩阵导出列：``[(维度, 列名)]``；与文献元数据列同名的维度加限定后缀。

    维度名由用户自定（§15.1 只保证维度之间唯一），可以恰好叫 ``title`` 或
    ``zotero_key``。若直接把维度名当列名，``DataFrame(columns=...)`` 会产出
    两个同名表头，行字典里后写者覆盖先写者——CSV 出现重复列且真实题名丢失
    （v14·F4-35）。这里给冲突列加 ``" [维度]"`` 限定后缀，并保证后缀后的列名
    仍全局唯一（后缀本身也可能撞上别的维度名）。
    """
    taken = set(_MATRIX_RESERVED_COLUMNS)
    out: list[tuple[dict, str]] = []
    for dim in dims:
        name = str(dim["name"])
        if name in taken:
            name = f"{name} [维度]"
            while name in taken:
                name = f"{name}_"
        taken.add(name)
        out.append((dim, name))
    return out


def coding_matrix_table(db_path: StrPath, *,
                        include_keys: set[str] | list[str] | None = None,
                        exclude_keys: set[str] | None = None,
                        confirmed_duplicate_keys: set[str] | None = None,
                        articles: list[Article] | None = None) -> dict:
    """编码矩阵的列与行（**单一事实源**：矩阵 CSV 与 2.1.5 W7 Table 1 共用）。

    返回 ``{"columns": [...], "rows": [{列名: 值}], "dimensions": [...]}``：
    列 = ``zotero_key`` / ``title`` + 每个维度一列（同名维度加 ``" [维度]"``
    后缀，见 :func:`_coding_matrix_columns`）；``dimensions`` 逐列给出维度
    id / 名称 / 列名 / 分区（section），供 Table 1 的分组表头与预览使用。

    ``include_keys`` 给定时只保留这些文献（Table 1 的纳入过滤：初筛/复筛纳入
    键），仍按 import_order 排序，**已确认重复条目一律排除**（与矩阵口径一致），
    未编码但已纳入的文献保留为空行（Table 1 的「已纳入、未提取」行）；
    ``None``（缺省）= 矩阵全量口径（与 :func:`export_coding_matrix` 完全一致）。

    ``confirmed_duplicate_keys`` 可为已由属主身份目录过滤的纳入键传入空集，
    避免成员库尚未同步的旧重复标记再次排除有效报告；缺省仍读当前库。

    ``articles`` 可复用调用方从当前筛选员库按导入顺序读取的完整题录（含重复）。

    ``exclude_keys``（T1-F/D1-72）在**两种口径下都生效**：矩阵全量
    （``include_keys`` 缺省）与 Table 1 的纳入过滤（``include_keys`` 给定）
    都排除已归档报告——B4b-1 把纳入过滤分支的排除接上了（此前只有全量分支
    传递它，Table 1 因此仍会把归档报告的编码值带出来）。
    """
    coding = _coding_layer()
    dims = coding.list_dimensions(db_path)  # 已按 (section, position, id) 排序
    notes = _notes_index(db_path)
    if articles is None:
        articles = db_mod.list_articles(db_path, include_duplicates=True)
    titles = _coding_titles(db_path, articles=articles)
    values_all = coding.get_coding_values_all(db_path)  # 单连接批量（P2-10）
    dim_columns = _coding_matrix_columns(dims)
    columns = CODING_MATRIX_HEAD_COLUMNS + [column for _dim, column in dim_columns]
    if include_keys is None:
        row_keys = _coding_row_keys(db_path, coding, notes, exclude_keys, articles=articles)
    else:
        wanted = {str(key) for key in include_keys}
        excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
        confirmed = (_confirmed_duplicate_keys(db_path) if confirmed_duplicate_keys is None
                     else confirmed_duplicate_keys)
        row_keys = [article.zotero_key
                    for article in articles
                    if article.zotero_key in wanted
                    and article.zotero_key not in confirmed
                    and article.zotero_key not in excluded]
    rows = []
    for key in row_keys:
        values = values_all.get(key, {})
        row = {"zotero_key": key, "title": titles.get(key, "")}
        for dim, column in dim_columns:
            row[column] = values.get(int(dim["id"]), "") or ""
        rows.append(row)
    return {
        "columns": columns,
        "rows": rows,
        "dimensions": [
            {
                "id": int(dim["id"]),
                "name": str(dim["name"]),
                "column": column,
                "section": str(dim.get("section") or ""),
                "dtype": str(dim.get("dtype") or ""),
            }
            for dim, column in dim_columns
        ],
    }


def export_coding_matrix(db_path: StrPath, out_csv: StrPath, *,
                         exclude_keys: set[str] | None = None) -> Path:
    """编码矩阵 CSV（SPEC §15.3）：行 = 文献、列 = 维度；返回写入路径。

    - 首两列 zotero_key / title，其后每个维度一列（列名 = 维度名，与保留列
      同名时加 " [维度]" 后缀，见 :func:`_coding_matrix_columns`）；
    - 多选维度的值按 "|" 连接（数据层即以该形式存储，原样输出）；
    - 行序 = 文献 import_order（见 _coding_row_keys）；空值写空串；
    - utf-8-sig（Excel 直接打开中文不乱码）；同一数据库状态两次导出字节级一致。

    ``exclude_keys``（T1-F/D1-72）：已归档报告键，缺省 None = 旧行为。
    """
    table = coding_matrix_table(db_path, exclude_keys=exclude_keys)  # 单一事实源（2.1.5 W7 Table 1 同一函数）
    df = pd.DataFrame(table["rows"], columns=table["columns"])
    # review67 round2（deepseek 复审 M-11）：**表头**（含用户命名的维度名）
    # 与数据格同口径转义——_df_csv_safe 只处理数据格，=HYPERLINK 式维度名
    # 曾原样落表头（报告点名的注入面）。
    df.columns = [_csv_escape_cell(str(column)) for column in df.columns]
    out = Path(out_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = _df_csv_safe(df)  # review67 M-11：公式注入转义（四导出同口径）
    df.to_csv(out, index=False, encoding="utf-8-sig")
    return out


def export_coding_long(db_path: StrPath, out_csv: StrPath, *,
                       exclude_keys: set[str] | None = None) -> Path:
    """编码长表 CSV（SPEC §15.3）：每「文献 × 维度」一行；返回写入路径。

    列固定为 CODING_LONG_COLUMNS（zotero_key / title / dimension / value /
    note_text / images_sha256 / ocr_texts）：即矩阵的 melt 形式，未填写的
    维度也有空行（保持行长 = 文献数 × 维度数，便于 SPSS/R 直接长宽变换）。
    多图时 images_sha256 以 "|" 连接、ocr_texts 以空行连接（按图片 id 升序）。
    """
    coding = _coding_layer()
    dims = coding.list_dimensions(db_path)
    notes = _notes_index(db_path)
    titles = _coding_titles(db_path)
    values_all = coding.get_coding_values_all(db_path)  # 单连接批量（P2-10）
    images_by_note = _coding_images_index(db_path, coding)
    rows = []
    for key in _coding_row_keys(db_path, coding, notes, exclude_keys):
        values = values_all.get(key, {})
        for dim in dims:
            dim_id = int(dim["id"])
            note_text, images = _coding_notes_and_images(dim_id, key, notes, images_by_note)
            rows.append(
                {
                    "zotero_key": key,
                    "title": titles.get(key, ""),
                    "dimension": dim["name"],
                    "value": values.get(dim_id, "") or "",
                    "note_text": note_text,
                    "images_sha256": _CODING_IMG_SEP.join(
                        (img.get("sha256", "") or "") for img in images
                    ),
                    "ocr_texts": _CODING_OCR_SEP.join(
                        (img.get("ocr_text", "") or "").strip()
                        for img in images
                        if (img.get("ocr_text", "") or "").strip()
                    ),
                }
            )
    df = pd.DataFrame(rows, columns=CODING_LONG_COLUMNS)
    out = Path(out_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = _df_csv_safe(df)  # review67 M-11：公式注入转义（四导出同口径）
    df.to_csv(out, index=False, encoding="utf-8-sig")
    return out


def export_coding_notes_markdown(db_path: StrPath, out_md: StrPath, *,
                                 exclude_keys: set[str] | None = None) -> Path:
    """编码备注 Markdown（SPEC §15.3）：按文献分节，含备注文字与图片 OCR 文本。

    结构：有备注（文字或图片）的文献一个二级标题（按 import_order），其下
    按 (section, position, id) 序罗列有内容的维度（三级标题 = 维度名），每条
    含备注文字与逐图「文件名 / sha256 / 识别状态 / OCR 文本」。不含时间戳等
    易变信息：同一数据库状态两次导出字节级一致（确定性）。
    """
    coding = _coding_layer()
    dims = coding.list_dimensions(db_path)
    all_notes = _notes_index(db_path)
    titles = _coding_titles(db_path)
    images_by_note = _coding_images_index(db_path, coding)

    sections: list[tuple[str, list[str]]] = []
    n_notes = 0
    n_images = 0
    for key in _coding_row_keys(db_path, coding, all_notes, exclude_keys):
        blocks: list[str] = []
        for dim in dims:
            # D-05-01：此前以 5 个位置实参调 4 形参函数（db_path/coding 挤占
            # dim_id/key 槽位且必 TypeError）——按 _coding_notes_and_images 的
            # 实际签名（dim_id, key, notes, images_by_note）修正，图片索引与
            # export_coding_long 同款批量取回。
            note_text, images = _coding_notes_and_images(
                int(dim["id"]), key, all_notes, images_by_note
            )
            if not note_text.strip() and not images:
                continue  # 该维度无任何备注内容：不产生小节
            n_notes += 1
            n_images += len(images)
            block = ["", f"### {dim['name']}", ""]
            if (dim.get("unit") or "").strip():
                block.append(f"- 单位：{dim['unit']}")
                block.append("")
            block.append(note_text.strip() or "（无备注文字）")
            for i, img in enumerate(images, start=1):
                block.append("")
                block.append(
                    f"**图片 {i}**｜`{Path(img.get('path', '') or '').name}`"
                    f"｜sha256 `{img.get('sha256', '') or ''}`"
                    f"｜识别状态：{img.get('ocr_status', '') or 'pending'}"
                )
                block.append("")
                block.append((img.get("ocr_text", "") or "").strip() or "（无 OCR 文本）")
            blocks.extend(block)
        if blocks:
            sections.append((key, blocks))

    lines: list[str] = [
        "# 编码备注（数据提取阶段）",
        "",
        f"- 文献数：{len(sections)}；维度备注数：{n_notes}；图片数：{n_images}",
    ]
    for key, blocks in sections:
        lines.append("")
        lines.append(f"## {titles.get(key, key)}")
        lines.append("")
        lines.append(f"- zotero_key：`{key}`")
        lines.extend(blocks)
    text = "\n".join(lines)
    if sections:
        text += "\n"

    out = Path(out_md)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


def coding_export_counts(db_path: StrPath, *,
                         exclude_keys: set[str] | None = None) -> dict:
    """编码导出规模：``{"dimensions": 维度数, "studies": 矩阵行数}``。

    供导出页（ui/4）判断空态与生成下载文案；不写文件、不修改数据库。
    ``exclude_keys``（T1-F/D1-72）：已归档报告键，缺省 None = 旧行为。
    """
    coding = _coding_layer()
    return {
        "dimensions": len(coding.list_dimensions(db_path)),
        "studies": len(_coding_row_keys(db_path, coding, _notes_index(db_path),
                                        exclude_keys)),
    }
