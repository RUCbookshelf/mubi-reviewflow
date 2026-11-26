"""检索质检 M1–M4 的纯计算与存储层（任务 3 / IRL-3，阶段 A=M1）。

职责边界（与 ``coscreen.search_strategy`` 的分工）：

- **本模块**：质检表读写、修订号与冲突检测、标识规范化、M1 匹配算法与
  判定矩阵（设计 §5）、计数与表达（设计 §5.5）。
- **``coscreen.search_strategy``**：仍拥有连接、schema 版本与策略/快照模型。
  质检表追加进该模块的 ``_SCHEMA``（``SCHEMA_VERSION`` 1→2），因此质检数据与
  策略修订/快照同库（``{task_dir}/search_strategies.sqlite3``）。

硬约束（设计 §5 / 任务书 §1）：

- M1 只经 ``coscreen.parsers.parse_file`` 解析到内存，**不经** ``coscreen.db``
  任何写入路径，也不调用 ``finalize_strategy``/``record_check``——活动筛选与
  PRISMA 数据零写入。
- 弱匹配（标题/作者/年份、类型冲突、元数据冲突）**只能**进 ``ambiguous``，
  绝不自动 ``matched``；人工改 ``matched`` 必须带 DOI/PMID/报告身份强证据，
  由服务端在此校验（D3-3）。
- 所有 SQL 为常量字面量 + ``?`` 参数绑定（无拼接/format/f-string）。
- 质检读路径必须容忍旧库（v1，质检表不存在）：表缺失返回空列表 +
  ``store_schema`` 标识，绝不抛错、绝不触发 DDL。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from coscreen import search_strategy as _core
from coscreen.dedup import _first_author_token, _identity_doi, normalize_title_candidate

__all__ = [
    "BENCHMARK_PURPOSES", "COMPLETENESS_VALUES", "EVIDENCE_KINDS",
    "INDEX_STATUSES", "MATCH_STATES", "MAX_BENCHMARK_ITEMS", "MAX_TERMS",
    "PRESS_CHECK_STATES", "PRESS_DIMENSION_LABELS", "PRESS_DIMENSIONS",
    "PRESS_MODES", "PRESS_STATUSES", "QualityError", "STOPWORDS_VERSION",
    "TERM_LANGUAGES", "TERM_NORMALIZATIONS", "appendix_receipt_lines",
    "article_identity", "benchmark_documents", "canonical_json",
    "compute_summary", "content_sha256", "create_benchmark_set",
    "create_press_review", "create_run", "create_term_run", "decode_cursor",
    "encode_cursor", "entry_identity", "evaluate_item", "export_press_reviews",
    "export_run_items", "extract_pmid", "extract_terms", "get_benchmark_set",
    "get_press_review", "get_run", "get_term_run", "list_benchmark_sets",
    "list_press_reviews", "list_run_items", "list_runs",
    "load_library_articles", "normalize_pmid", "normalize_term",
    "press_review_status", "quality_tables_ready", "store_schema_version",
    "update_benchmark_set", "update_press_review", "update_run_item",
    "validate_benchmark_items",
]

#: 基准集用途（任务书原文枚举）。
BENCHMARK_PURPOSES = ("term_development", "independent_validation")
#: 逐篇匹配状态（设计 §5.4）。
MATCH_STATES = ("matched", "not_matched", "ambiguous", "not_evaluable")
#: 逐篇适用性（运行内初始 unknown，人工确认后才有值）。
INDEX_STATUSES = ("confirmed_eligible", "confirmed_ineligible", "unknown")
#: 导出完整性声明。
COMPLETENESS_VALUES = ("complete", "partial", "count_only", "unknown")
#: 证据种类；前三种是「强身份证据」（D3-3 只认这三种改 matched）。
EVIDENCE_KINDS = ("doi", "pmid", "report_id", "attachment")
STRONG_EVIDENCE_KINDS = ("doi", "pmid", "report_id")

#: 单次请求基准条目上限（D3-8，与任务 1 单次命令上限一致）。
MAX_BENCHMARK_ITEMS = 1000
MAX_SET_NAME = 200
MAX_PROVENANCE = 500
MAX_ITEM_TITLE = 2000

_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_PMID_RE = re.compile(r"^[0-9]{1,9}$")
_PMID_PREFIXED_RE = re.compile(r"^PMID-?([0-9]{1,9})$")
_PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/([0-9]{1,9})")


class QualityError(ValueError):
    """质检业务错误（``code`` 供 API 映射为结构化 4xx，绝不 500）。"""

    def __init__(self, code: str, message: str = "", **params: Any) -> None:
        super().__init__(message or code)
        self.code = code
        self.params = params


# ---------------------------------------------------------------------------
# 规范化与身份键（设计 §5.2）
# ---------------------------------------------------------------------------

def canonical_json(value: Any) -> str:
    """稳定 JSON 文本（与 ``search_strategy._canonical`` 同口径的排序键口径）。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def content_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def normalize_pmid(value: object) -> str:
    """PMID 归一：去空白、去 ``PMID-`` 前缀、去前导零；非 1–9 位数字丢弃。"""
    text = str(value or "").strip()
    if not text:
        return ""
    match = _PMID_PREFIXED_RE.match(text)
    if match:
        text = match.group(1)
    if not _PMID_RE.match(text):
        return ""
    return str(int(text))


def extract_pmid(article: Any) -> str:
    """从 Article 提取 PMID（设计 §5.2 的取值序：raw → zotero_key → AN/ID → url）。

    ``Article`` 没有 pmid 字段；RIS 的 ``AN  - PMID-123`` 落在 ``raw`` 或
    ``zotero_key``（解析器把来源键提升为主键）。
    """
    raw = getattr(article, "raw", None)
    # 1) 显式 pmid 字段
    if isinstance(raw, Mapping):
        for key in ("pmid", "PMID"):
            found = normalize_pmid(raw.get(key))
            if found:
                return found
    # 2) zotero_key 形如 PMID-123
    found = normalize_pmid(getattr(article, "zotero_key", ""))
    if found:
        return found
    # 3) raw 的 AN/ID/accession_number
    if isinstance(raw, Mapping):
        for key in ("AN", "ID", "accession_number"):
            value = raw.get(key)
            if isinstance(value, (list, tuple)):
                value = next((item for item in value if str(item).strip()), "")
            found = normalize_pmid(value)
            if found:
                return found
    # 4) url 中的 PubMed 文章号
    match = _PMID_URL_RE.search(str(getattr(article, "url", "") or ""))
    if match:
        return normalize_pmid(match.group(1))
    return ""


def article_identity(article: Any) -> dict[str, Any]:
    """导出记录的比对身份（纯函数；期刊样式 DOI 视同缺失）。"""
    return {
        "pmid": extract_pmid(article),
        "doi": _identity_doi(getattr(article, "doi", "") or ""),
        "title": normalize_title_candidate(getattr(article, "title", "") or ""),
        "first_author": _first_author_token(getattr(article, "authors", "") or ""),
        "item_type": str(getattr(article, "item_type", "") or "").upper(),
        "year": getattr(article, "year", None),
        "ref": str(getattr(article, "zotero_key", "") or ""),
        "raw_title": str(getattr(article, "title", "") or ""),
    }


def entry_identity(entry: Mapping[str, Any]) -> dict[str, Any]:
    """基准条目的比对身份（与 :func:`article_identity` 同口径）。"""
    year = entry.get("year")
    try:
        year = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year = None
    return {
        "pmid": normalize_pmid(entry.get("pmid")),
        "doi": _identity_doi(str(entry.get("doi") or "")),
        "title": normalize_title_candidate(str(entry.get("title") or "")),
        "first_author": _first_author_token(str(entry.get("authors") or "")),
        "item_type": str(entry.get("item_type") or "").upper(),
        "year": year,
        "ref": str(entry.get("report_id") or ""),
        "raw_title": str(entry.get("title") or ""),
    }


def _year_compatible(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return True  # 单侧缺年份按元数据补全口径兼容
    return int(a) == int(b)


def _thesis_conflict(a: str, b: str) -> bool:
    """一侧学位论文、一侧非学位论文（期刊等）的类型冲突。"""
    if not a or not b:
        return False
    return (a == "THES") != (b == "THES")


# ---------------------------------------------------------------------------
# M1 匹配算法（设计 §5.3）
# ---------------------------------------------------------------------------

#: 候选证据优先级（数字越小越强）。matched 只有 1/3/5。
_PRIORITY_MATCHED = {"pmid_equal": 1, "doi_equal": 3, "report_id_equal": 5}

#: 标识相异的判定码：带这些判定的候选记录**永不可**人工确认为 matched
#: （D3-29）——它们恰恰是「这条记录不是该条目」的证据。
_CONFLICT_VERDICTS = frozenset({"pmid_conflict", "doi_conflict",
                                "type_conflict"})


def _candidate_ref_entry(item: Mapping[str, Any],
                         record: Mapping[str, Any],
                         verdict: str) -> dict[str, Any]:
    """候选记录的对外形态：身份四元组 + 该条 (条目, 记录) 的判定。

    ``verdict`` 是 ``_evaluate_candidate`` 对这一对算出的判定码；标识冲突时
    附带冲突类别与两侧值，供 400 ``identifier_conflict`` 指明冲突的标识与值
    （D3-29）。
    """
    ref = {"ref": record["ref"], "doi": record["doi"],
           "pmid": record["pmid"], "title": record["raw_title"],
           "verdict": verdict}
    if verdict in _CONFLICT_VERDICTS:
        field = {"pmid_conflict": "pmid", "doi_conflict": "doi",
                 "type_conflict": "item_type"}[verdict]
        ref["conflict_field"] = field
        ref["conflict_value"] = record.get(field)
        ref["entry_value"] = item.get(field)
    return ref


def _evaluate_candidate(item: Mapping[str, Any],
                        record: Mapping[str, Any]) -> tuple[str, str] | None:
    """单条 (基准条目, 导出记录) 的判定；返回 ``(match_state, reason_code)``。

    判定顺序按设计 §5.3，但把**类型冲突**提到所有强标识之前：跨类型（学位
    论文 vs 期刊等）**一律不得自动视为同一报告**（任务书 §1、设计 §5.3 硬约束；
    T3-C 整改 F-5）。即使 DOI/PMID 完全相同也只进 ``ambiguous`` +
    ``type_conflict``——同一标识下的学位论文与期刊是两份报告，不能靠标识相等
    自动合并。
    """
    pmid_a, pmid_b = item["pmid"], record["pmid"]
    doi_a, doi_b = item["doi"], record["doi"]
    title_equal = bool(item["title"]) and item["title"] == record["title"]
    same_pmid = bool(pmid_a) and pmid_a == pmid_b
    same_doi = bool(doi_a) and doi_a == doi_b
    same_ref = (bool(item["ref"]) and item["ref"] == record["ref"])
    type_conflict = _thesis_conflict(item["item_type"], record["item_type"])

    if same_pmid or same_doi or same_ref:
        # 跨类型即使标识完全相同也不算同一报告（F-5）。
        if type_conflict:
            return "ambiguous", "type_conflict"
        if same_pmid:
            return "matched", "pmid_equal"
        if same_doi:
            return "matched", "doi_equal"
        return "matched", "report_id_equal"
    if pmid_a and pmid_b and pmid_a != pmid_b:
        return "ambiguous", "pmid_conflict"
    if type_conflict and title_equal:
        return "ambiguous", "type_conflict"
    if title_equal and doi_a and doi_b and doi_a != doi_b:
        return "ambiguous", "doi_conflict"
    if title_equal:
        author_ok = (not item["first_author"] or not record["first_author"]
                     or item["first_author"] == record["first_author"])
        if author_ok and _year_compatible(item["year"], record["year"]):
            return "ambiguous", "title_author_year_match"
        return "ambiguous", "metadata_conflict"
    return None


def evaluate_item(item: Mapping[str, Any],
                  records: list[Mapping[str, Any]]) -> dict[str, Any]:
    """逐条判定（确定性、短路优先级）。

    返回 ``{match_state, reason_code, candidate_refs, evidence}``。同一基准
    条目命中多条导出记录时取最高优先级证据，``evidence.duplicate_records``
    记命中的记录数（重复来源用例）。
    """
    item_id = entry_identity(item)
    matched: list[tuple[int, str, Mapping[str, Any]]] = []
    ambiguous: list[tuple[int, str, Mapping[str, Any]]] = []
    for record in records:
        verdict = _evaluate_candidate(item_id, record)
        if verdict is None:
            continue
        state, reason = verdict
        if state == "matched":
            matched.append((_PRIORITY_MATCHED[reason], reason, record))
        else:
            # 弱匹配优先级：pmid_conflict(2) > doi_conflict(4) > type(7)
            # > metadata(8) > title_author_year(6)。数值越小越先报。
            order = {"pmid_conflict": 2, "doi_conflict": 4, "type_conflict": 7,
                     "metadata_conflict": 8, "title_author_year_match": 6}
            ambiguous.append((order[reason], reason, record))
    if matched:
        matched.sort(key=lambda entry: entry[0])
        priority, reason, record = matched[0]
        return {
            "match_state": "matched",
            "reason_code": reason,
            "candidate_refs": [
                _candidate_ref_entry(item_id, entry[2], entry[1])
                for entry in matched],
            "evidence": {"duplicate_records": len(matched),
                         "candidate_count": len(matched)},
        }
    if ambiguous:
        ambiguous.sort(key=lambda entry: entry[0])
        _priority, reason, record = ambiguous[0]
        return {
            "match_state": "ambiguous",
            "reason_code": reason,
            "candidate_refs": [
                _candidate_ref_entry(item_id, entry[2], entry[1])
                for entry in ambiguous][:10],
            "evidence": {"candidate_count": len(ambiguous)},
        }
    return {"match_state": "not_matched",
            "reason_code": "no_identifier_match",
            "candidate_refs": [], "evidence": {}}


# ---------------------------------------------------------------------------
# 计数与表达（设计 §5.5）
# ---------------------------------------------------------------------------

def _retrieval_ratio(matched: int, denominator: int) -> dict[str, Any] | None:
    if not denominator:
        return None
    return {"numerator": matched, "denominator": denominator,
            "text": f"{matched}/{denominator}"}


def compute_summary(items: list[Mapping[str, Any]], *,
                    completeness: str,
                    counted_total: int | None = None,
                    parse_warnings: Iterable[str] | None = None,
                    ) -> dict[str, Any]:
    """按逐篇最新行重算 summary（平铺任务书要求的四键）。

    口径（设计 §5.5）：``matched/not_matched/ambiguous/not_evaluable`` 只在
    **已确认适用**（``confirmed_eligible``）的分母内计数；``ineligible`` 与
    ``unknown`` 是另外两个独立桶，四者合起来覆盖全部条目。因此 10 项夹具
    得到 ``matched=7 + not_matched=1 + ineligible=1 + unknown=1 = 10``。

    ``parse_warnings`` 只作**如实附带**（T3-C 整改 F-2）：与截断无关的解析
    告警（例如来源键降级）不会改变 ``completeness``/``ratio_kind``，只有
    截断类告警才由 ``create_run`` 把声明完整的导出降为 ``partial``。
    """
    eligible_rows = [row for row in items
                     if row["index_status"] == "confirmed_eligible"]
    matched = sum(1 for row in eligible_rows if row["match_state"] == "matched")
    ambiguous = sum(1 for row in items if row["match_state"] == "ambiguous")
    not_matched = sum(1 for row in eligible_rows
                      if row["match_state"] == "not_matched")
    not_evaluable = sum(1 for row in eligible_rows
                        if row["match_state"] == "not_evaluable")
    ineligible = sum(1 for row in items
                     if row["index_status"] == "confirmed_ineligible")
    unknown = sum(1 for row in items if row["index_status"] == "unknown")
    eligible = sum(1 for row in eligible_rows
                   if row["match_state"] != "not_evaluable")
    # pending 按设计 §5.5 原文（D3-12 保持）：unknown 行 + ambiguous 行 +
    # 已适用但不可评估。``index_status=unknown`` 与 ``ambiguous`` 可能落在
    # 同一行（同一条目既待确认适用又是弱匹配），因此 ``pending`` 是「需人工
    # 处理的桶数之和」，可能大于条目数——另给 ``pending_distinct``（去重条目
    # 数）供前端显示「待核 N 项」时与条目总数对齐。
    pending = unknown + ambiguous + not_evaluable
    pending_distinct = sum(
        1 for row in items
        if row["index_status"] == "unknown"
        or row["match_state"] == "ambiguous"
        or (row["index_status"] == "confirmed_eligible"
            and row["match_state"] == "not_evaluable"))

    issues: list[dict[str, Any]] = []
    if completeness == "count_only":
        hit_ratio = None
        ratio_kind = "unavailable"
    else:
        ratio_kind = "confirmed" if completeness == "complete" else "lower_bound"
        # In a partial export, absent eligible references could still have
        # been retrieved. Include them in the denominator of the lower bound.
        denominator = eligible if completeness == "complete" else len(eligible_rows)
        hit_ratio = _retrieval_ratio(matched, denominator)
    result_set_incomplete = completeness != "complete"
    if result_set_incomplete and completeness != "count_only":
        issues.append({"code": "search_quality.result_set_incomplete",
                       "params": {"completeness": completeness}})
    if not_evaluable:
        issues.append({"code": "search_quality.evidence_insufficient",
                       "params": {}})
    # F-2：非截断解析告警如实附带，但**不**改变完整性判定与 ratio_kind。
    warning_list = [str(item) for item in (parse_warnings or []) if str(item)]
    if warning_list:
        issues.append({"code": "search_quality.parse_warning",
                       "params": {"count": len(warning_list),
                                  "messages": warning_list}})
    return {
        "matched": matched,
        "eligible": eligible,
        "pending": pending,
        "pending_distinct": pending_distinct,
        "unknown": unknown,
        "not_matched": not_matched,
        "ambiguous": ambiguous,
        "not_evaluable": not_evaluable,
        "ineligible": ineligible,
        "hit_ratio": hit_ratio,
        "ratio_kind": ratio_kind,
        "result_set_incomplete": result_set_incomplete,
        "completeness": completeness,
        "counted_total": counted_total,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# 库就绪探测（旧库 = 质检表不存在）
# ---------------------------------------------------------------------------

def store_schema_version(conn: sqlite3.Connection) -> int:
    """策略库 marker（v1 旧库返回 1；缺 meta 表/无法读返回 0）。"""
    try:
        row = conn.execute(
            "SELECT value FROM search_strategy_meta WHERE key = ?",
            (_core._SCHEMA_MARKER_KEY,)).fetchone()
    except sqlite3.OperationalError:
        return 0
    if row is None:
        return 0
    try:
        return int(str(row["value"]))
    except (TypeError, ValueError):
        return 0


def quality_tables_ready(conn: sqlite3.Connection) -> bool:
    """质检表是否已建（v1 旧库为 False；只读探测，绝不建表）。"""
    try:
        conn.execute(
            "SELECT 1 FROM search_quality_benchmark_sets LIMIT 1").fetchone()
        return True
    except sqlite3.OperationalError:
        return False


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

def _clean_name(value: object) -> str:
    name = " ".join(str(value or "").split())
    if not name:
        raise QualityError("benchmark_items_invalid", field="name")
    if len(name) > MAX_SET_NAME:
        raise QualityError("benchmark_items_invalid", field="name",
                           max=MAX_SET_NAME)
    return name


#: SQLite INTEGER 的可绑定范围（超出会抛 ``OverflowError`` → 500）。
_SQLITE_INT_MIN = -(2 ** 63)
_SQLITE_INT_MAX = 2 ** 63 - 1

#: 数值入参只认 **ASCII 整数字面量**（可选正负号 + [0-9]+，D3-25/裁定）。
#: ``str.isdigit()`` 会把上标数字（``'²'``，``int()`` 直接抛 ``ValueError``
#: → 500）与全角/阿拉伯-印度数字（静默接受非 ASCII 形态）都当数字，
#: 不得用作合法性判据。
_ASCII_INT_RE = re.compile(r"[+-]?[0-9]+")

#: 入参数字的位数上限（D3-36）。SQLite INTEGER 最多 19 位（2^63-1），超过
#: 18 位必然超出可绑定范围；Python 3.12 的 ``int()`` 对 >4300 位的字符串
#: 抛 ``ValueError``（裸转换 → 500）。判据阶段先挡住位数，转换再包
#: ``try/except``，``_as_int`` 与 ``_sql_id`` 同一口径。
_MAX_INT_DIGITS = 18


def _ascii_int_or_none(text: str) -> int | None:
    """ASCII 整数字面量 → 整数；位数超限或形态不符 → None（D3-36）。"""
    if len(text.lstrip("+-")) > _MAX_INT_DIGITS:
        return None
    if not _ASCII_INT_RE.fullmatch(text):
        return None
    try:
        return int(text)
    except ValueError:
        # 判据已挡住超长串（4300 位上限），这里只是防御。
        return None


def _as_int(value: object, *, field: str,
            code: str = "benchmark_items_invalid",
            reason: str = "malformed") -> int:
    """把入参/游标值转成整数；非整数一律结构化 4xx（T3-C 整改 F-3，D3-25）。

    ``bool`` 不是整数（``True`` 会被 ``int()`` 静默接受）；浮点（``1.5``）
    不属于整数入参；字符串必须是 ASCII 整数字面量（``[+-]?[0-9]+``，且
    ≤18 位，D3-36）；超出 SQLite INTEGER 范围的数值（绑定到 SQL 会
    ``OverflowError`` → 500）同样按非法值处理。失败抛
    ``QualityError(code, field=..., reason=...)``，由 API 层映射为 400
    （请求体）或 409（游标）。
    """
    if value is None or value == "" or isinstance(value, bool):
        raise QualityError(code, field=field, reason=reason)
    if isinstance(value, int):
        result = value
    elif isinstance(value, str):
        result = _ascii_int_or_none(value.strip())
        if result is None:
            raise QualityError(code, field=field, reason=reason)
    else:
        raise QualityError(code, field=field, reason=reason)
    if result < _SQLITE_INT_MIN or result > _SQLITE_INT_MAX:
        raise QualityError(code, field=field, reason="out_of_range")
    return result


def _sql_id(value: object, *, code: str, **params: Any) -> int:
    """路径/查询串里的整数 id 收敛到 SQLite INTEGER 范围（D3-25/D3-36）。

    超出 64 位范围的整数是**语法合法但不可能存在的实体**：直接按对应端点
    的「不存在」错误返回 4xx，而不是把它绑定进 SQL 触发 ``OverflowError``
    → 500。``bool``、超长/非 ASCII 整数字面量的字符串（:func:`_as_int`
    同一判据，D3-36）与其他非整数同样按不存在处理。
    """
    if isinstance(value, bool):
        raise QualityError(code, **params)
    if isinstance(value, str) and _ascii_int_or_none(value.strip()) is None:
        raise QualityError(code, **params)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise QualityError(code, **params) from None
    if number < _SQLITE_INT_MIN or number > _SQLITE_INT_MAX:
        raise QualityError(code, **params)
    return number


def _clean_purpose(value: object) -> str:
    purpose = str(value or "").strip()
    if purpose not in BENCHMARK_PURPOSES:
        raise QualityError("purpose_invalid", purpose=purpose)
    return purpose


def _clean_item(entry: object, ordinal: int) -> dict[str, Any]:
    if not isinstance(entry, Mapping):
        raise QualityError("benchmark_items_invalid", field="items",
                           ordinal=ordinal)
    title = " ".join(str(entry.get("title") or "").split())
    if len(title) > MAX_ITEM_TITLE:
        raise QualityError("benchmark_items_invalid", field="title",
                           max=MAX_ITEM_TITLE, ordinal=ordinal)
    provenance = str(entry.get("provenance") or "")
    if len(provenance) > MAX_PROVENANCE:
        raise QualityError("benchmark_items_invalid", field="provenance",
                           max=MAX_PROVENANCE, ordinal=ordinal)
    expected = str(entry.get("expected_eligibility") or "unknown").strip().lower()
    if expected not in ("eligible", "ineligible", "unknown"):
        raise QualityError("benchmark_items_invalid",
                           field="expected_eligibility", ordinal=ordinal)
    pmid = normalize_pmid(entry.get("pmid"))
    doi = str(entry.get("doi") or "").strip()
    report_id = str(entry.get("report_id") or "").strip()
    if not (pmid or doi or report_id or title):
        raise QualityError("benchmark_items_invalid", field="identifiers",
                           ordinal=ordinal)
    year = entry.get("year")
    if year not in (None, ""):
        # D3-25：bool/浮点/超范围数值一律结构化 400（绝不 500、绝不静默截断）。
        year = _as_int(year, field="year")
    else:
        year = None
    authors = str(entry.get("authors") or "").strip()
    item_type = str(entry.get("item_type") or "").strip().upper()
    item_id = str(entry.get("benchmark_item_id") or "").strip()
    raw_ordinal = entry.get("ordinal")
    return {
        "benchmark_item_id": item_id,
        "ordinal": (_as_int(raw_ordinal, field="ordinal")
                    if raw_ordinal not in (None, "", 0) else ordinal),
        "report_id": report_id,
        "doi": doi,
        "pmid": pmid,
        "title": title,
        "authors": authors,
        "year": year,
        "item_type": item_type,
        "provenance": provenance,
        "expected_eligibility": expected,
    }


def validate_benchmark_items(items: object, *,
                             set_id: int | None = None,
                             previous: list[Mapping[str, Any]] | None = None,
                             ) -> list[dict[str, Any]]:
    """校验并补齐条目（≤1000；稳定 ID ``bi-<set_id>-<ordinal>``）。"""
    if not isinstance(items, list) or not items:
        raise QualityError("benchmark_items_invalid", field="items")
    if len(items) > MAX_BENCHMARK_ITEMS:
        raise QualityError("benchmark_items_too_many", max=MAX_BENCHMARK_ITEMS,
                           requested=len(items))
    prior = {entry["benchmark_item_id"]: entry for entry in (previous or [])
             if entry.get("benchmark_item_id")}
    next_ordinal = max((int(entry.get("ordinal") or 0) for entry in
                        (previous or [])), default=0) + 1
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, entry in enumerate(items, start=1):
        item = _clean_item(entry, index)
        item_id = item["benchmark_item_id"]
        if item_id and item_id in prior:
            if item_id in seen:
                raise QualityError("benchmark_items_invalid",
                                   field="benchmark_item_id", value=item_id)
            item["ordinal"] = int(prior[item_id]["ordinal"])
        elif item_id and item_id in seen:
            raise QualityError("benchmark_items_invalid",
                               field="benchmark_item_id", value=item_id)
        else:
            item["ordinal"] = next_ordinal
            next_ordinal += 1
            # 只有拿到真实 set_id 才生成稳定 ID（首次校验 set_id=None 时留空，
            # 由 create 在建头表后二次校验回填）。
            if set_id is not None and not item_id:
                item["benchmark_item_id"] = f"bi-{set_id}-{item['ordinal']}"
        seen.add(item["benchmark_item_id"])
        cleaned.append(item)
    cleaned.sort(key=lambda row: int(row["ordinal"]))
    return cleaned


# ---------------------------------------------------------------------------
# 基准集（头表 + 不可变修订表）
# ---------------------------------------------------------------------------

def _require_ready_write(conn: sqlite3.Connection) -> None:
    if not quality_tables_ready(conn):
        raise QualityError("storage_unavailable", reason="store_not_upgraded")


def _require_revision(value: object, *, field: str = "expected_revision") -> int:
    if value is None or value == "":
        raise QualityError("expected_revision_required", field=field)
    if isinstance(value, bool):
        raise QualityError("expected_revision_required", field=field)
    # D3-25：浮点/数组/字典/超范围同样是非法修订号，绝不 500。
    try:
        revision = _as_int(value, field=field,
                           code="expected_revision_required")
    except QualityError:
        raise QualityError("expected_revision_required", field=field) from None
    if revision < 1:
        raise QualityError("expected_revision_required", field=field)
    return revision


def _set_header_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "set_id": int(row["id"]),
        "name": row["name"],
        "purpose": row["purpose"],
        "current_revision": int(row["current_revision"]),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _set_revision_row(row: sqlite3.Row, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "set_id": int(row["set_id"]),
        "revision": int(row["revision"]),
        "name": row["name"],
        "purpose": row["purpose"],
        "items": items,
        "item_count": int(row["item_count"]),
        "content_sha256": row["content_sha256"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
    }


def create_benchmark_set(conn: sqlite3.Connection, data: Mapping[str, Any], *,
                         actor: str, now: str | None = None) -> dict[str, Any]:
    """新建基准集（revision=1，条目由服务端分配稳定 ID）。"""
    _require_ready_write(conn)
    now = now or _core._now()
    name = _clean_name(data.get("name"))
    purpose = _clean_purpose(data.get("purpose"))
    items = validate_benchmark_items(data.get("items"))
    items_json = canonical_json(items)
    digest = content_sha256(items)
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            cursor = conn.execute(
                "INSERT INTO search_quality_benchmark_sets"
                " (name, purpose, current_revision, created_by, created_at,"
                " updated_at) VALUES (?, ?, 1, ?, ?, ?)",
                (name, purpose, actor, now, now))
            set_id = int(cursor.lastrowid)
            # 稳定 ID 依赖 set_id —— 建头表后回填一次并重算摘要。
            items = validate_benchmark_items(items, set_id=set_id)
            items_json = canonical_json(items)
            digest = content_sha256(items)
            conn.execute(
                "INSERT INTO search_quality_benchmark_set_revisions"
                " (set_id, revision, name, purpose, items_json, item_count,"
                " content_sha256, created_by, created_at)"
                " VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?)",
                (set_id, name, purpose, items_json, len(items), digest,
                 actor, now))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    return get_benchmark_set(conn, set_id)


def get_benchmark_set(conn: sqlite3.Connection, set_id: int, *,
                      revision: int | None = None) -> dict[str, Any]:
    set_id = _sql_id(set_id, code="benchmark_set_not_found", set_id=str(set_id))
    if not quality_tables_ready(conn):
        raise QualityError("benchmark_set_not_found", set_id=int(set_id))
    header = conn.execute(
        "SELECT id, name, purpose, current_revision, created_by, created_at,"
        " updated_at FROM search_quality_benchmark_sets WHERE id = ?",
        (int(set_id),)).fetchone()
    if header is None:
        raise QualityError("benchmark_set_not_found", set_id=int(set_id))
    wanted = int(revision) if revision is not None else int(
        header["current_revision"])
    row = conn.execute(
        "SELECT set_id, revision, name, purpose, items_json, item_count,"
        " content_sha256, created_by, created_at"
        " FROM search_quality_benchmark_set_revisions"
        " WHERE set_id = ? AND revision = ?",
        (int(set_id), wanted)).fetchone()
    if row is None:
        raise QualityError("benchmark_set_not_found", set_id=int(set_id),
                           revision=wanted)
    try:
        items = json.loads(row["items_json"] or "[]")
    except ValueError:
        items = []
    result = _set_revision_row(row, items)
    result["current_revision"] = int(header["current_revision"])
    result["available_revisions"] = [
        int(entry["revision"]) for entry in conn.execute(
            "SELECT revision FROM search_quality_benchmark_set_revisions"
            " WHERE set_id = ? ORDER BY revision", (int(set_id),))]
    # N6/D3-27：detail 端点与列表端点/能力位同一形状，前端不必分叉判断。
    result["store_schema"] = store_schema_version(conn)
    return result


def _sets_snapshot(conn: sqlite3.Connection, purpose: str | None) -> str:
    """基准集列表的分页快照坐标（T3-C 整改 F-4：游标绑定数据状态）。

    取全部匹配行的 ``(id, current_revision, updated_at)`` 摘要：新增/删除集合
    或任一集合被修订（``current_revision`` 前进）都会让它变，旧游标随即 409
    ``stale_cursor``——分页既不会漏项也不会重项。用修订号而非时间戳做键，
    避免同一秒内的两次更新因时间戳分辨率相同而漏检。
    """
    rows = conn.execute(
        "SELECT id, current_revision, updated_at"
        " FROM search_quality_benchmark_sets"
        " WHERE (? IS NULL OR purpose = ?) ORDER BY id",
        (purpose, purpose)).fetchall()
    return content_sha256([[int(row["id"]), int(row["current_revision"]),
                            str(row["updated_at"])] for row in rows])


def list_benchmark_sets(conn: sqlite3.Connection, *, limit: int = 20,
                        purpose: str | None = None,
                        offset: int = 0,
                        cursor: str | None = None) -> dict[str, Any]:
    """分页列出基准集（头表行 + 当前修订条目数）。

    常量 SQL + 三元过滤（``? IS NULL OR purpose = ?``），无动态拼接。游标绑定
    ``(kind, filters, snapshot, offset)``：集合被新增/修订后旧游标 409
    ``stale_cursor``（T3-C 整改 F-4，与 ``runs/{id}/items`` 同一套解法）。
    """
    if not quality_tables_ready(conn):
        return {"items": [], "next_cursor": None, "store_schema":
                store_schema_version(conn)}
    purpose_filter = purpose or None
    snapshot = _sets_snapshot(conn, purpose_filter)
    offset = _paged_offset(cursor, kind="benchmark_sets",
                           filters=f"purpose:{purpose_filter or ''}",
                           snapshot=snapshot)
    rows = conn.execute(
        "SELECT id, name, purpose, current_revision, created_by, created_at,"
        " updated_at FROM search_quality_benchmark_sets"
        " WHERE (? IS NULL OR purpose = ?)"
        " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
        (purpose_filter, purpose_filter, int(limit) + 1,
         int(offset))).fetchall()
    has_more = len(rows) > int(limit)
    rows = rows[:int(limit)]
    items = []
    for row in rows:
        header = _set_header_row(row)
        count = conn.execute(
            "SELECT item_count FROM search_quality_benchmark_set_revisions"
            " WHERE set_id = ? AND revision = ?",
            (int(row["id"]), int(row["current_revision"]))).fetchone()
        header["item_count"] = int(count["item_count"]) if count else 0
        items.append(header)
    return {"items": items,
            "next_cursor": (
                encode_cursor({"kind": "benchmark_sets",
                               "filters": f"purpose:{purpose_filter or ''}",
                               "snapshot": snapshot,
                               "offset": int(offset) + int(limit)})
                if has_more else None),
            "store_schema": store_schema_version(conn)}


def update_benchmark_set(conn: sqlite3.Connection, set_id: int,
                         data: Mapping[str, Any], *,
                         actor: str, now: str | None = None) -> dict[str, Any]:
    """以 ``expected_revision`` 乐观并发生成新修订（旧修订不可变保留）。"""
    _require_ready_write(conn)
    set_id = _sql_id(set_id, code="benchmark_set_not_found", set_id=str(set_id))
    now = now or _core._now()
    expected = _require_revision(data.get("expected_revision"))
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            header = conn.execute(
                "SELECT id, name, purpose, current_revision FROM"
                " search_quality_benchmark_sets WHERE id = ?",
                (int(set_id),)).fetchone()
            if header is None:
                raise QualityError("benchmark_set_not_found", set_id=int(set_id))
            actual = int(header["current_revision"])
            if expected != actual:
                raise QualityError("revision_conflict",
                                   expected_revision=expected,
                                   actual_revision=actual)
            current = get_benchmark_set(conn, set_id)
            name = (_clean_name(data["name"]) if "name" in data
                    else str(current["name"]))
            purpose = (_clean_purpose(data["purpose"]) if "purpose" in data
                       else str(current["purpose"]))
            items = (validate_benchmark_items(
                data["items"], set_id=int(set_id), previous=current["items"])
                if "items" in data else current["items"])
            items_json = canonical_json(items)
            digest = content_sha256(items)
            new_revision = actual + 1
            conn.execute(
                "INSERT INTO search_quality_benchmark_set_revisions"
                " (set_id, revision, name, purpose, items_json, item_count,"
                " content_sha256, created_by, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(set_id), new_revision, name, purpose, items_json,
                 len(items), digest, actor, now))
            conn.execute(
                "UPDATE search_quality_benchmark_sets SET name = ?, purpose = ?,"
                " current_revision = ?, updated_at = ? WHERE id = ?",
                (name, purpose, new_revision, now, int(set_id)))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    return get_benchmark_set(conn, set_id)


# ---------------------------------------------------------------------------
# 运行（头表 + 逐篇 append-only + 修订 summary）
# ---------------------------------------------------------------------------

def _clean_completeness(value: object) -> str:
    completeness = str(value or "").strip().lower()
    if completeness not in COMPLETENESS_VALUES:
        raise QualityError("completeness_invalid", completeness=completeness)
    return completeness


def _clean_database(value: object) -> str:
    database = str(value or "").strip().lower()
    if database not in _core.DATABASES:
        raise QualityError("database_invalid", database=database)
    return database


#: 截断/丢记录类解析告警的特征串（``coscreen/parsers/ris_parser.py`` 的两种
#: 文件级告警）。只有命中这些的告警才允许把声明完整的导出降为 ``partial``；
#: 其余告警（来源键降级、身份补全、编码回退）只是信息，不改变完整性判定。
_TRUNCATION_WARNING_MARKERS = ("缺少结束标签 ER", "出现新的 TY 标签")


def _is_truncation_warning(message: str) -> bool:
    """该解析告警是否证明结果集被截断/丢记录（T3-C 整改 F-2）。"""
    text = str(message or "")
    return any(marker in text for marker in _TRUNCATION_WARNING_MARKERS)


def _clean_executed_at(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not _DATE_RE.match(text):
        raise QualityError("executed_at_invalid", field="executed_at")
    return text


def _run_row(row: sqlite3.Row, summary: dict[str, Any] | None) -> dict[str, Any]:
    summary = summary if summary is not None else _json_or(row["summary_json"], {})
    if summary.get("ratio_kind") == "lower_bound":
        # Older saved summaries already recorded both denominator components.
        # Correct the derived value on read without rewriting their evidence.
        denominator = summary.get("eligible", 0) + summary.get("not_evaluable", 0)
        summary = {**summary, "hit_ratio": _retrieval_ratio(summary.get("matched", 0), denominator)}
    return {
        "quality_run_id": int(row["id"]),
        "strategy_ref": {"strategy_id": int(row["strategy_id"]),
                         "version": int(row["strategy_version"]),
                         "snapshot_id": row["strategy_snapshot_id"]},
        "query_sha256": row["query_sha256"],
        "query_copy": row["query_copy"],
        "set_ref": {"set_id": int(row["set_id"]),
                    "revision": int(row["set_revision"])},
        "database": row["database"],
        "executed_at": row["executed_at"],
        "limits": _json_or(row["limits_json"], {}),
        "export": {"name": row["export_name"],
                   "sha256": row["export_sha256"],
                   "bytes": int(row["export_bytes"])},
        "completeness": row["completeness"],
        "counted_total": row["counted_total"],
        "search_run_id": row["search_run_id"],
        "summary": summary,
        "revision": int(row["revision"]),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _json_or(text: object, fallback: Any) -> Any:
    try:
        value = json.loads(str(text or ""))
    except (TypeError, ValueError):
        return fallback
    return value if value is not None else fallback


def _latest_item_rows(conn: sqlite3.Connection,
                      run_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT i.* FROM search_quality_run_items i"
        " JOIN (SELECT benchmark_item_id AS bid, MAX(revision) AS max_rev"
        "       FROM search_quality_run_items WHERE run_id = ?"
        "       GROUP BY benchmark_item_id) latest"
        "   ON latest.bid = i.benchmark_item_id AND latest.max_rev = i.revision"
        " WHERE i.run_id = ? ORDER BY i.benchmark_item_id",
        (int(run_id), int(run_id))).fetchall()


def _item_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "benchmark_item_id": row["benchmark_item_id"],
        "match_state": row["match_state"],
        "index_status": row["index_status"],
        "report_id": row["report_id"],
        "candidate_refs": _json_or(row["candidate_refs_json"], []),
        "evidence": _json_or(row["evidence_json"], {}),
        "reason_code": row["reason_code"],
        "resolved_by": row["resolved_by"],
        "resolved_at": row["resolved_at"],
        "revision": int(row["revision"]),
    }


def create_run(conn: sqlite3.Connection, data: Mapping[str, Any], *,
               records: list[Any] | None = None,
               parse_warnings: list[str] | None = None,
               actor: str, now: str | None = None) -> dict[str, Any]:
    """创建一次回测运行并逐条判定（``records`` 为 parse_file 的内存产物）。

    ``completeness=count_only`` 时无逐篇结果：全部 ``not_evaluable`` +
    ``result_set_not_provided``，``counted_total`` 必填（D3-6）。

    T3-C 整改：
    - F-3：``strategy_id``/``set_id``/``set_revision``/``snapshot_id`` 非整数
      一律结构化 4xx（绝不 500）；
    - F-2：只有**截断/丢记录**类解析告警才把声明完整的导出降为 ``partial``，
      其余告警原样附在 summary 里但不改变完整性判定；
    - D3-16：把本次解析结果集的记录身份写进 ``search_quality_run_records``，
      供人工改 ``matched`` 时做服务端复核（基准条目自身标识不入池）。
    """
    _require_ready_write(conn)
    now = now or _core._now()
    try:
        strategy = _core.get_strategy(
            conn, _as_int(data.get("strategy_id"), field="strategy_id"))
    except _core.SearchStrategyError as exc:
        raise QualityError(exc.code, **exc.params) from None
    set_id = _as_int(data.get("set_id"), field="set_id")
    set_revision = data.get("set_revision")
    set_revision = (_as_int(set_revision, field="set_revision")
                    if set_revision not in (None, "") else None)
    benchmark = get_benchmark_set(conn, set_id, revision=set_revision)
    database = _clean_database(data.get("database"))
    executed_at = _clean_executed_at(data.get("executed_at"))
    completeness = _clean_completeness(data.get("completeness"))
    counted_total = data.get("counted_total")
    if counted_total not in (None, ""):
        # D3-25：只有非负整数可用；bool/浮点/数组/字典/超范围 → 结构化 400。
        counted_total = _as_int(counted_total, field="counted_total",
                                code="counted_total_required")
        if counted_total < 0:
            raise QualityError("counted_total_required", field="counted_total")
    else:
        counted_total = None

    warnings = [str(item) for item in (parse_warnings or [])]
    # F-2：只有「截断/丢记录」类告警才降级完整性；其余（来源键降级、编码
    # 回退、身份补全等）如实附带，绝不把声明完整的导出误判为 partial。
    truncation = [item for item in warnings if _is_truncation_warning(item)]
    if completeness == "count_only":
        if counted_total is None:
            raise QualityError("counted_total_required")
        if records:
            raise QualityError("export_format_invalid",
                               reason="count_only_with_export")
    else:
        if not records:
            raise QualityError("run_upload_required")
        if counted_total is not None and completeness == "complete":
            # 有逐篇结果时 counted_total 不参与比例，仅作展示，保留。
            pass
        if completeness == "complete" and truncation:
            # 解析器已证明文件被截断：绝不把它当完整结果集。
            completeness = "partial"

    limits = data.get("limits")
    if limits is None:
        limits = {}
    if not isinstance(limits, Mapping):
        raise QualityError("benchmark_items_invalid", field="limits")
    strategy_snapshot = strategy.get("snapshot_id")
    if data.get("snapshot_id") not in (None, ""):
        snapshot_id = _as_int(data.get("snapshot_id"), field="snapshot_id")
        try:
            _core.get_snapshot(conn, snapshot_id)
        except _core.SearchStrategyError as exc:
            raise QualityError(exc.code, **exc.params) from None
    else:
        snapshot_id = strategy_snapshot

    identities = [article_identity(article) for article in (records or [])]
    # D3-16：解析结果集的记录身份（去重后）随运行落库，作为人工改 matched
    # 时唯一合法的强证据池。
    result_records: dict[str, dict[str, str]] = {}
    for identity in identities:
        ref = identity.get("ref") or ""
        if not ref:
            continue
        result_records.setdefault(ref, {"doi": identity.get("doi") or "",
                                        "pmid": identity.get("pmid") or ""})
    evaluated: list[dict[str, Any]] = []
    for entry in benchmark["items"]:
        if completeness == "count_only":
            verdict = {"match_state": "not_evaluable",
                       "reason_code": "result_set_not_provided",
                       "candidate_refs": [], "evidence": {}}
        else:
            verdict = evaluate_item(entry, identities)
            if (completeness != "complete"
                    and verdict["match_state"] == "not_matched"):
                # 部分导出中未出现无法证明未命中（设计 §5.5）。
                verdict = {"match_state": "not_evaluable",
                           "reason_code": "result_set_incomplete",
                           "candidate_refs": [], "evidence": {}}
        evaluated.append({
            "benchmark_item_id": entry["benchmark_item_id"],
            "report_id": entry.get("report_id", ""),
            "match_state": verdict["match_state"],
            "index_status": "unknown",
            "reason_code": verdict["reason_code"],
            "candidate_refs": verdict["candidate_refs"],
            "evidence": verdict["evidence"],
        })

    summary = compute_summary(
        [{"match_state": row["match_state"], "index_status": row["index_status"]}
         for row in evaluated],
        completeness=completeness, counted_total=counted_total,
        parse_warnings=warnings)
    export_name = str(data.get("export_name") or "")
    export_sha256 = str(data.get("export_sha256") or "")
    # D3-25：非整数的 export_bytes 必须是结构化 400，绝不 TypeError → 500。
    export_bytes = (0 if data.get("export_bytes") in (None, "") else
                    _as_int(data.get("export_bytes"), field="export_bytes"))
    if export_bytes < 0:
        raise QualityError("benchmark_items_invalid", field="export_bytes")
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            cursor = conn.execute(
                "INSERT INTO search_quality_runs"
                " (strategy_id, strategy_version, strategy_snapshot_id,"
                " query_sha256, query_copy, set_id, set_revision, database,"
                " executed_at, limits_json, export_name, export_sha256,"
                " export_bytes, completeness, counted_total, search_run_id,"
                " summary_json, revision, created_by, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL,"
                " ?, 1, ?, ?, ?)",
                (int(strategy["id"]), int(strategy["version"]), snapshot_id,
                 hashlib.sha256(str(strategy["query_text"]).encode("utf-8")
                                ).hexdigest(),
                 str(strategy["query_text"]), set_id,
                 int(benchmark["revision"]), database, executed_at,
                 canonical_json(dict(limits)), export_name, export_sha256,
                 export_bytes, completeness, counted_total,
                 canonical_json(summary), actor, now, now))
            run_id = int(cursor.lastrowid)
            for row in evaluated:
                conn.execute(
                    "INSERT INTO search_quality_run_items"
                    " (run_id, benchmark_item_id, revision, match_state,"
                    " index_status, report_id, candidate_refs_json,"
                    " evidence_json, reason_code, resolved_by, resolved_at,"
                    " created_at) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, '', ?, ?)",
                    (run_id, row["benchmark_item_id"], row["match_state"],
                     row["index_status"], row["report_id"],
                     canonical_json(row["candidate_refs"]),
                     canonical_json(row["evidence"]), row["reason_code"],
                     now, now))
            conn.execute(
                "INSERT INTO search_quality_run_summaries"
                " (run_id, revision, summary_json, created_by, created_at)"
                " VALUES (?, 1, ?, ?, ?)",
                (run_id, canonical_json(summary), actor, now))
            for ref in sorted(result_records):
                conn.execute(
                    "INSERT OR REPLACE INTO search_quality_run_records"
                    " (run_id, record_ref, doi, pmid) VALUES (?, ?, ?, ?)",
                    (run_id, ref, result_records[ref]["doi"],
                     result_records[ref]["pmid"]))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    return get_run(conn, run_id)


def get_run(conn: sqlite3.Connection, run_id: int, *,
            revision: int | None = None) -> dict[str, Any]:
    run_id = _sql_id(run_id, code="quality_run_not_found",
                     run_id=str(run_id))
    if not quality_tables_ready(conn):
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    row = conn.execute(
        "SELECT * FROM search_quality_runs WHERE id = ?", (int(run_id),)
    ).fetchone()
    if row is None:
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    wanted = int(revision) if revision is not None else int(row["revision"])
    summary_row = conn.execute(
        "SELECT summary_json FROM search_quality_run_summaries"
        " WHERE run_id = ? AND revision = ?", (int(run_id), wanted)).fetchone()
    if summary_row is None and wanted == int(row["revision"]):
        summary = _json_or(row["summary_json"], {})
    elif summary_row is not None:
        summary = _json_or(summary_row["summary_json"], {})
    else:
        raise QualityError("quality_run_not_found", run_id=int(run_id),
                           revision=wanted)
    result = _run_row(row, summary)
    result["revision"] = wanted
    result["available_revisions"] = [
        int(entry["revision"]) for entry in conn.execute(
            "SELECT revision FROM search_quality_run_summaries"
            " WHERE run_id = ? ORDER BY revision", (int(run_id),))]
    # N6/D3-27：detail 与列表/能力位同一形状。
    result["store_schema"] = store_schema_version(conn)
    return result


def _runs_snapshot(conn: sqlite3.Connection, strategy_id: int | None,
                   set_id: int | None) -> str:
    """运行列表的分页快照坐标（T3-C 整改 F-4）。

    取全部匹配行的 ``(id, revision)`` 摘要：新增运行或任一运行被人工修订
    （``revision`` 前进）都会让它变，旧游标随即 409。
    """
    rows = conn.execute(
        "SELECT id, revision FROM search_quality_runs"
        " WHERE (? IS NULL OR strategy_id = ?)"
        "   AND (? IS NULL OR set_id = ?) ORDER BY id",
        (strategy_id, strategy_id, set_id, set_id)).fetchall()
    return content_sha256([[int(row["id"]), int(row["revision"])]
                           for row in rows])


def list_runs(conn: sqlite3.Connection, *, limit: int = 20,
              offset: int = 0, strategy_id: int | None = None,
              set_id: int | None = None,
              cursor: str | None = None) -> dict[str, Any]:
    """分页列出运行（常量 SQL + 三元过滤，无动态拼接）。

    游标绑定 ``(kind, filters, snapshot, offset)``；运行被新增/修订后旧游标
    409 ``stale_cursor``（T3-C 整改 F-4）。
    """
    if not quality_tables_ready(conn):
        return {"items": [], "next_cursor": None,
                "store_schema": store_schema_version(conn)}
    strategy_filter = (_sql_id(strategy_id, code="benchmark_items_invalid",
                               field="strategy_id")
                       if strategy_id is not None else None)
    set_filter = (_sql_id(set_id, code="benchmark_items_invalid",
                          field="set_id") if set_id is not None else None)
    signature = f"strategy:{strategy_filter}|set:{set_filter}"
    snapshot = _runs_snapshot(conn, strategy_filter, set_filter)
    offset = _paged_offset(cursor, kind="runs", filters=signature,
                           snapshot=snapshot)
    rows = conn.execute(
        "SELECT * FROM search_quality_runs"
        " WHERE (? IS NULL OR strategy_id = ?)"
        "   AND (? IS NULL OR set_id = ?)"
        " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (strategy_filter, strategy_filter, set_filter, set_filter,
         int(limit) + 1, int(offset))).fetchall()
    has_more = len(rows) > int(limit)
    rows = rows[:int(limit)]
    return {"items": [_run_row(row, None) for row in rows],
            "next_cursor": (
                encode_cursor({"kind": "runs", "filters": signature,
                               "snapshot": snapshot,
                               "offset": int(offset) + int(limit)})
                if has_more else None),
            "store_schema": store_schema_version(conn)}


def encode_cursor(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(value: str) -> dict[str, Any]:
    padded = value + "=" * (-len(value) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, TypeError):
        raise QualityError("stale_cursor", reason="malformed") from None
    if not isinstance(payload, dict):
        raise QualityError("stale_cursor", reason="malformed")
    return payload


def _paged_offset(cursor: str | None, *, kind: str, filters: str,
                  snapshot: str) -> int:
    """解出列表分页偏移；游标绑定 ``(kind, filters, snapshot)``（F-4）。

    任一部分不匹配 → 409 ``stale_cursor``（带 ``reason``），``offset`` 非整
    数同样 → 409（F-3，绝不 500）。负偏移不再静默钳 0（D3-27/N5）：它不是
    服务端签发的游标值，一律 409 ``stale_cursor`` + ``reason=offset``。
    """
    if not cursor:
        return 0
    payload = decode_cursor(cursor)
    if payload.get("kind") != kind:
        raise QualityError("stale_cursor", reason="kind")
    if str(payload.get("filters") or "") != filters:
        raise QualityError("stale_cursor", reason="filters")
    if str(payload.get("snapshot") or "") != snapshot:
        raise QualityError("stale_cursor", reason="revision")
    offset = _as_int(payload.get("offset"), field="offset",
                     code="stale_cursor")
    if offset < 0:
        raise QualityError("stale_cursor", reason="offset")
    return offset


def _filter_signature(match_state: str | None,
                      index_status: str | None) -> str:
    return f"{match_state or ''}|{index_status or ''}"


def list_run_items(conn: sqlite3.Connection, run_id: int, *,
                   limit: int = 50, cursor: str | None = None,
                   match_state: str | None = None,
                   index_status: str | None = None) -> dict[str, Any]:
    """分页读取逐篇最新行；游标绑定运行修订与筛选条件（过期 → stale_cursor）。"""
    run_id = _sql_id(run_id, code="quality_run_not_found",
                     run_id=str(run_id))
    if not quality_tables_ready(conn):
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    run = conn.execute(
        "SELECT id, revision FROM search_quality_runs WHERE id = ?",
        (int(run_id),)).fetchone()
    if run is None:
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    current_revision = int(run["revision"])
    offset = 0
    if cursor:
        payload = decode_cursor(cursor)
        if payload.get("kind") != "run_items":
            raise QualityError("stale_cursor", reason="kind")
        # F-3：游标里的 run_id/revision/offset 一律按整数严格解析（非整数 → 409）。
        if _as_int(payload.get("run_id"), field="run_id",
                   code="stale_cursor") != int(run_id):
            raise QualityError("stale_cursor", reason="run")
        if _as_int(payload.get("revision"), field="revision",
                   code="stale_cursor") != current_revision:
            raise QualityError("stale_cursor", reason="revision")
        if str(payload.get("filters", "")) != _filter_signature(
                match_state, index_status):
            raise QualityError("stale_cursor", reason="filters")
        offset = _as_int(payload.get("offset", 0), field="offset",
                         code="stale_cursor")
        if offset < 0:
            raise QualityError("stale_cursor", reason="offset")
    rows = _latest_item_rows(conn, run_id)
    if match_state:
        rows = [row for row in rows if row["match_state"] == match_state]
    if index_status:
        rows = [row for row in rows if row["index_status"] == index_status]
    page = rows[offset:offset + int(limit)]
    next_cursor = None
    if offset + int(limit) < len(rows):
        next_cursor = encode_cursor({
            "kind": "run_items", "run_id": int(run_id),
            "revision": current_revision,
            "filters": _filter_signature(match_state, index_status),
            "offset": offset + int(limit)})
    return {"items": [_item_dict(row) for row in page],
            "next_cursor": next_cursor, "revision": current_revision,
            "total": len(rows), "store_schema": store_schema_version(conn)}


def unretrieved_benchmark_refs(conn: sqlite3.Connection, run_id: int) -> set[str]:
    """Read all confirmed misses for the diagnostic run in the caller's snapshot."""
    return {row["benchmark_item_id"] for row in _latest_item_rows(conn, run_id)
            if row["match_state"] == "not_matched"}


def _evidence_values(item_row: Mapping[str, Any]) -> set[str]:
    """该条目**已候选**的导出记录身份（不含基准条目自身字段）。

    ``run_items.report_id`` 是基准条目自带的报告号，**不能**入池——否则
    条目可以「用自己的标识自证已找回」（T3-C 整改 F-1，D3-16）。
    """
    values: set[str] = set()
    for ref in item_row.get("candidate_refs") or []:
        if not isinstance(ref, Mapping):
            continue
        values |= _record_identity_keys(ref.get("ref"), ref.get("doi"),
                                        ref.get("pmid"))
    return values


def _normalize_report_ref(value: object) -> str:
    """报告引用/来源键的比较形式：折叠空白 + casefold（仅形态归一）。"""
    return " ".join(str(value or "").split()).casefold()


def _record_identity_keys(ref: object, doi: object,
                          pmid: object) -> set[str]:
    """一条记录的身份键集合（``kind:normalized``，三类标识同口径）。"""
    values: set[str] = set()
    ref_key = _normalize_report_ref(ref)
    if ref_key:
        values.add(f"report_id:{ref_key}")
    doi_key = _identity_doi(str(doi or ""))
    if doi_key:
        values.add(f"doi:{doi_key}")
    pmid_key = normalize_pmid(pmid)
    if pmid_key:
        values.add(f"pmid:{pmid_key}")
    return values


def _result_record_values(conn: sqlite3.Connection, run_id: int) -> set[str]:
    """本次运行解析结果集里的**全部记录**身份（强证据的必要条件之一）。

    这些行在建运行时由解析产物写入；基准条目自身的 DOI/PMID 永远不会进来，
    所以「把自己的 DOI 再填一遍」无法把 ``not_matched`` 抬成 ``matched``。
    D3-26：它只说明「这条记录确实在本次结果集里」，还必须与条目**自身**的
    标识对得上（见 :func:`_entry_own_values`）才算强证据。
    """
    try:
        rows = conn.execute(
            "SELECT record_ref, doi, pmid FROM search_quality_run_records"
            " WHERE run_id = ?", (int(run_id),)).fetchall()
    except sqlite3.OperationalError:
        return set()
    values: set[str] = set()
    for row in rows:
        values |= _record_identity_keys(row["record_ref"], row["doi"],
                                        row["pmid"])
    return values


def _entry_own_values(entry: Mapping[str, Any] | None,
                      item_row: Mapping[str, Any]) -> set[str]:
    """基准条目**自身**的标识集合（D3-26 强证据的同一性基准）。

    条目 doi/pmid/report_id 三者都按与证据同一套规范化口径转键；条目缺全部
    标识时集合为空——此时只能走「候选确认」路径，不允许任何外部记录自证。
    """
    values: set[str] = set()
    if isinstance(entry, Mapping):
        values |= _record_identity_keys(entry.get("report_id"),
                                        entry.get("doi"),
                                        entry.get("pmid"))
    else:
        # 基准集读不到（旧库/数据被外部改写）：只剩运行行里保存的报告号。
        values |= _record_identity_keys(item_row.get("report_id"), "", "")
    return values


def _normalize_evidence(kind: str, value: object) -> str:
    """证据值按种类规范化（与条目/记录身份同一口径，D3-26）。"""
    if kind == "pmid":
        return normalize_pmid(value)
    if kind == "doi":
        return _identity_doi(str(value))
    return _normalize_report_ref(value)


def _category_conflict(keys: set[str], own: set[str]) -> tuple | None:
    """两侧标识集合间的类别冲突：``(类别, 记录值, 条目值)``；无冲突返回 None。

    只看 DOI / PMID / 报告引用三类；某类两边都有但规范化值不同即冲突
    （D3-29 的「没有任何类别冲突」）。
    """
    for prefix in ("doi", "pmid", "report_id"):
        tag = prefix + ":"
        record_values = sorted(k[len(tag):] for k in keys
                               if k.startswith(tag))
        entry_values = sorted(k[len(tag):] for k in own if k.startswith(tag))
        if record_values and entry_values and not (
                set(record_values) & set(entry_values)):
            return prefix, record_values[0], entry_values[0]
    return None


def _candidate_confirmable(refs: object, key: str,
                           own: set[str]) -> tuple[bool, tuple | None]:
    """D3-29/D3-35：同一证据 key 命中的候选记录可否确认为 ``matched``。

    同一 ``key``（同一条标识，如同一报告号/DOI/PMID）可能对应**多条**候选
    记录——必须**全部**可确认才放行；任一带冲突即拒（400 指出冲突的那条，
    D3-35）。返回 ``(可确认, 冲突详情)``；冲突详情为
    ``(判定码, 类别, 记录值, 条目值)``（供 400 ``identifier_conflict`` 指明
    冲突的标识与值），无冲突时为 None。

    单条记录（:func:`_ref_confirmable`）：

    - 带 ``pmid_conflict``/``doi_conflict``/``type_conflict`` 判定的记录
      **永不可确认**（它们恰是「标识相异」的证据）；
    - 与条目有类别相等且无任何类别冲突（路径 i）→ 可确认；
    - 无冲突标识且弱匹配成立（``title_author_year_match``，路径 ii）→ 可确认；
    - 弱匹配不成立（``metadata_conflict``）或无逐条判定（外来数据，无法
      验证弱匹配）→ 不可确认、按无关记录拒绝（不设未验证的人工断言）。
    """
    found = False
    for ref in refs if isinstance(refs, list) else []:
        if not isinstance(ref, Mapping):
            continue
        keys = _record_identity_keys(ref.get("ref"), ref.get("doi"),
                                     ref.get("pmid"))
        if key not in keys:
            continue
        found = True
        ok, detail = _ref_confirmable(ref, keys, own)
        if not ok:
            return False, detail
    if not found:
        return False, None
    return True, None


def _ref_confirmable(ref: Mapping[str, Any], keys: set[str],
                     own: set[str]) -> tuple[bool, tuple | None]:
    """单条候选记录与条目自身是否同一性相容（D3-29）。"""
    verdict = str(ref.get("verdict") or "")
    if verdict in _CONFLICT_VERDICTS:
        if ref.get("conflict_field") is not None:
            detail = (verdict, str(ref["conflict_field"]),
                      ref.get("conflict_value"), ref.get("entry_value"))
        else:
            category = _category_conflict(keys, own)
            detail = ((verdict,) + category if category
                      else (verdict, verdict, None, None))
        return False, detail
    if keys & own:
        detail = _category_conflict(keys, own)
        if detail is None:
            return True, None           # 路径 i：类别相等且无任何冲突
        # 有类别冲突 → 拒绝（指出冲突的标识与值）
        return False, ("identifier_conflict",) + detail
    if verdict == "title_author_year_match":
        return True, None               # 路径 ii：无冲突 + 弱匹配成立
    return False, None


def _validate_evidence(evidence: object, item_row: Mapping[str, Any], *,
                       candidates: set[str] | None = None,
                       candidate_refs: list | None = None,
                       results: set[str] | None = None,
                       own: set[str] | None = None,
                       requires_strong: bool) -> dict[str, Any]:
    """校验人工证据；``requires_strong`` 时只认 D3-26/D3-29 的两条路。

    ① **候选确认**：证据标识属于该条目由服务端算出的候选记录，且该候选
    与条目自身同一性相容（D3-29：标识冲突的候选永不可确认）。
    ② **强证据**：证据标识等于该条目**自身**的标识之一，且本次运行结果集
    中确有记录带该标识。
    只命中别的记录、与条目自身标识对不上 → 400 ``evidence_required`` +
    ``params.reason=identifier_mismatch``；命中的候选带标识冲突 →
    ``params.reason=identifier_conflict``（指出冲突的标识与值），计数不变。
    """
    if not isinstance(evidence, Mapping) or not evidence:
        raise QualityError("evidence_required")
    kind = str(evidence.get("kind") or "").strip().lower()
    value = evidence.get("value")
    if kind not in EVIDENCE_KINDS:
        raise QualityError("evidence_required", kind=kind,
                           allowed=list(EVIDENCE_KINDS))
    if requires_strong and kind not in STRONG_EVIDENCE_KINDS:
        raise QualityError("evidence_required", kind=kind,
                           allowed=list(STRONG_EVIDENCE_KINDS))
    if not str(value or "").strip():
        raise QualityError("evidence_required", kind=kind)
    if kind == "attachment":
        return dict(evidence)
    normalized = _normalize_evidence(kind, value)
    if not normalized:
        # 期刊样式 DOI / 空串 / 非法 PMID 不能作身份证据。
        raise QualityError("evidence_required", kind=kind,
                           reason="identifier_invalid")
    if requires_strong:
        key = f"{kind}:{normalized}"
        candidates = candidates or set()
        results = results or set()
        own = own or set()
        if key in candidates:
            confirmable, detail = _candidate_confirmable(
                candidate_refs, key, own)
            if confirmable:
                return dict(evidence)      # ① 候选确认（D3-29 相容）
            if detail is not None:
                # 标识冲突：先修正基准集条目的标识（新修订），再重建运行。
                raise QualityError(
                    "evidence_required", kind=kind,
                    reason="identifier_conflict", conflict=detail[0],
                    field=detail[1], value=detail[2],
                    entry_value=detail[3],
                    guidance="fix_entry_identifiers")
            raise QualityError("evidence_required", kind=kind,
                               reason="identifier_mismatch",
                               guidance="identifier_not_entry_own")
        if key in own and key in results:
            return dict(evidence)          # ② 条目自身标识 + 结果集确有该标识
        guidance = ("entry_missing_identifier" if not own
                    else "identifier_not_in_result_set" if key in own
                    else "identifier_not_entry_own")
        raise QualityError("evidence_required", kind=kind,
                           reason="identifier_mismatch", guidance=guidance)
    return dict(evidence)


def _entry_own_values_for(conn: sqlite3.Connection, run: Mapping[str, Any],
                          item_row: Mapping[str, Any]) -> set[str]:
    """读回该运行所用基准集修订里**这一条**条目，取其自身标识（D3-26）。

    读不到（集修订被删/外部改写）时退回运行行里保存的报告号；再失败就是
    空集——服务端无法据数据验证同一性，只能拒绝（不设未验证状态）。
    """
    item_id = str(item_row.get("benchmark_item_id") or "")
    try:
        payload = get_benchmark_set(
            conn, int(run["set_id"]), revision=int(run["set_revision"]))
    except (QualityError, KeyError, TypeError, ValueError):
        payload = None
    if isinstance(payload, Mapping):
        for entry in payload.get("items") or []:
            if (isinstance(entry, Mapping)
                    and str(entry.get("benchmark_item_id") or "") == item_id):
                return _entry_own_values(entry, item_row)
    return _entry_own_values(None, item_row)


def update_run_item(conn: sqlite3.Connection, run_id: int,
                    benchmark_item_id: str, data: Mapping[str, Any], *,
                    actor: str, now: str | None = None) -> dict[str, Any]:
    """人工补核一条（append-only 新 revision，重算并保留旧 summary）。"""
    _require_ready_write(conn)
    run_id = _sql_id(run_id, code="quality_run_not_found",
                     run_id=str(run_id))
    now = now or _core._now()
    expected = _require_revision(data.get("expected_revision"))
    run = conn.execute(
        "SELECT id, revision, completeness, counted_total, set_id,"
        " set_revision FROM search_quality_runs WHERE id = ?",
        (int(run_id),)).fetchone()
    if run is None:
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    current = conn.execute(
        "SELECT * FROM search_quality_run_items WHERE run_id = ?"
        " AND benchmark_item_id = ? ORDER BY revision DESC LIMIT 1",
        (int(run_id), str(benchmark_item_id))).fetchone()
    if current is None:
        raise QualityError("item_not_found",
                           benchmark_item_id=str(benchmark_item_id))
    if expected != int(current["revision"]):
        raise QualityError("revision_conflict", expected_revision=expected,
                           actual_revision=int(current["revision"]))
    current_dict = _item_dict(current)
    match_state = str(data.get("match_state") or current["match_state"]).strip().lower()
    if match_state not in MATCH_STATES:
        raise QualityError("benchmark_items_invalid", field="match_state",
                           value=match_state)
    index_status = str(
        data.get("index_status") or current["index_status"]).strip().lower()
    if index_status not in INDEX_STATUSES:
        raise QualityError("benchmark_items_invalid", field="index_status",
                           value=index_status)
    evidence = data.get("evidence")
    requires_strong = (match_state == "matched"
                       and current["match_state"] != "matched")
    needs_any = (index_status != current["index_status"]
                 and index_status in ("confirmed_eligible",
                                      "confirmed_ineligible"))
    if requires_strong or needs_any or evidence is not None:
        # D3-26：强证据只认两条路——①证据标识属于该条目由服务端算出的
        # 候选记录；②证据标识等于条目**自身**标识且本次结果集确有记录带该
        # 标识。只命中无关记录不再能抬高分子。
        evidence = _validate_evidence(
            evidence or {}, current_dict,
            candidates=_evidence_values(current_dict),
            candidate_refs=current_dict.get("candidate_refs") or [],
            results=_result_record_values(conn, run_id),
            own=_entry_own_values_for(conn, run, current_dict),
            requires_strong=bool(requires_strong))
    else:
        evidence = current_dict.get("evidence") or {}

    new_revision = int(current["revision"]) + 1
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            # Recheck under the writer transaction. Two reviewers can open the
            # same item, and different items still share the run revision.
            actual = conn.execute(
                "SELECT MAX(revision) FROM search_quality_run_items"
                " WHERE run_id = ? AND benchmark_item_id = ?",
                (int(run_id), str(benchmark_item_id))).fetchone()[0]
            if actual != expected:
                raise QualityError("revision_conflict", expected_revision=expected,
                                   actual_revision=actual)
            run = conn.execute(
                "SELECT revision, completeness, counted_total, summary_json"
                " FROM search_quality_runs WHERE id = ?", (int(run_id),)).fetchone()
            previous = _json_or(run["summary_json"], {})
            parse_warnings = [
                message for issue in previous.get("issues", [])
                if issue.get("code") == "search_quality.parse_warning"
                for message in issue.get("params", {}).get("messages", [])
            ]
            conn.execute(
                "INSERT INTO search_quality_run_items"
                " (run_id, benchmark_item_id, revision, match_state,"
                " index_status, report_id, candidate_refs_json, evidence_json,"
                " reason_code, resolved_by, resolved_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(run_id), str(benchmark_item_id), new_revision,
                 match_state, index_status, current["report_id"],
                 current["candidate_refs_json"], canonical_json(evidence),
                 str(data.get("reason_code") or current["reason_code"]),
                 actor, now, now))
            rows = _latest_item_rows(conn, run_id)
            summary = compute_summary(
                [{"match_state": row["match_state"],
                  "index_status": row["index_status"]} for row in rows],
                completeness=str(run["completeness"]),
                counted_total=run["counted_total"], parse_warnings=parse_warnings)
            run_revision = int(run["revision"]) + 1
            conn.execute(
                "INSERT INTO search_quality_run_summaries"
                " (run_id, revision, summary_json, created_by, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (int(run_id), run_revision, canonical_json(summary), actor, now))
            conn.execute(
                "UPDATE search_quality_runs SET revision = ?, summary_json = ?,"
                " updated_at = ? WHERE id = ?",
                (run_revision, canonical_json(summary), now, int(run_id)))
            updated = next(row for row in rows if row["benchmark_item_id"] == str(benchmark_item_id))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    return {"item": _item_dict(updated), "summary": summary,
            "revision": run_revision}


_CSV_COLUMNS = ("benchmark_item_id", "match_state", "index_status", "report_id",
                "reason_code", "evidence_kind", "evidence_value", "candidates",
                "revision")


def _csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def export_run_items(conn: sqlite3.Connection, run_id: int,
                     fmt: str = "csv") -> str:
    """导出全量逐篇结论（CSV 带 BOM + 公式注入防护；json 为结构化数组）。"""
    run_id = _sql_id(run_id, code="quality_run_not_found",
                     run_id=str(run_id))
    if not quality_tables_ready(conn):
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    run = conn.execute("SELECT id FROM search_quality_runs WHERE id = ?",
                       (int(run_id),)).fetchone()
    if run is None:
        raise QualityError("quality_run_not_found", run_id=int(run_id))
    if fmt not in ("csv", "json"):
        raise QualityError("export_format_invalid", format=fmt)
    items = [_item_dict(row) for row in _latest_item_rows(conn, run_id)]
    if fmt == "json":
        return json.dumps({"quality_run_id": int(run_id), "items": items},
                          ensure_ascii=False, sort_keys=True, indent=2)
    import csv
    import io

    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(list(_CSV_COLUMNS))
    for item in items:
        evidence = item.get("evidence") or {}
        candidates = item.get("candidate_refs") or []
        writer.writerow([_csv_safe(value) for value in (
            item["benchmark_item_id"], item["match_state"],
            item["index_status"], item["report_id"], item["reason_code"],
            evidence.get("kind", ""), evidence.get("value", ""),
            ";".join(str(ref.get("ref") or ref.get("doi") or "")
                     for ref in candidates if isinstance(ref, Mapping)),
            item["revision"])])
    return "\ufeff" + out.getvalue()

# ---------------------------------------------------------------------------
# M2 本地候选词（设计 §6）
# ---------------------------------------------------------------------------

#: 支持的语言（``en`` 词/n-gram；``zh`` CJK 字符 n-gram）。
TERM_LANGUAGES = ("en", "zh")
#: 支持的规范化口径（只有一种，显式入参以便将来演进不静默变更结果）。
TERM_NORMALIZATIONS = ("nfkc_casefold_space",)
#: 内置停用词表版本（同版本同输出；改动必须升版本号）。
STOPWORDS_VERSION = 1

MAX_TERMS = 200
MAX_TERM_LEN = 120
MAX_SNIPPET = 160
MAX_HITS = 5

#: 英文停用词（保守小表：只去掉纯功能词，保留领域词）。
_EN_STOPWORDS = frozenset("""
a about above after again against all am an and any are as at be because been
before being below between both but by can cannot could did do does doing down
during each few for from further had has have having he her here hers herself
him himself his how i if in into is it its itself just me more most my myself no
nor not now of off on once only or other our ours ourselves out over own same she
should so some such than that the their theirs them themselves then there these
they this those through to too under until up very was we were what when where
which while who whom why will with would you your yours yourself yourselves
also may might must shall via per among within without upon whose
""".split())
#: 中文停用词。
_ZH_STOPWORDS = frozenset("""
的 了 和 与 及 或 在 是 对 为 中 上 下 之 其 这 那 有 无 不 也 就 都 而 等 从 到
我们 他们 她们 它们 一个 一种 一些 可以 以及 但是 因为 所以 如果 通过 进行
研究 结果 方法 目的 结论 分析 影响 关联 相关
""".split())

_EN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9'\u2019\-]*")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_ABBR_DEF_RE = re.compile(
    r"(?P<phrase>[A-Za-z][A-Za-z0-9'\u2019\-]*(?:\s+[A-Za-z0-9'\u2019\-]+){0,6})"
    r"\s*\((?P<abbr>[A-Z]{2,6})\)")
_CAPS_TOKEN_RE = re.compile(r"^[A-Z]{2,6}$")

#: 六维中文名（附录回执段使用）。
PRESS_DIMENSION_LABELS = {
    "question_translation": "问题转译",
    "boolean_proximity": "布尔与邻近算符",
    "subject_terms": "主题词",
    "free_text": "自由词",
    "spelling_syntax_lines": "拼写/语法/行号",
    "limits_filters": "限制与过滤器",
}


def normalize_term(text: object) -> str:
    """NFKC + casefold + 连字符/下划线归空格 + 折叠空白（``en`` 口径）。"""
    import unicodedata

    value = unicodedata.normalize("NFKC", str(text or ""))
    value = value.casefold()
    value = re.sub(r"[\u2010-\u2015\u2212_\-]+", " ", value)
    return " ".join(value.split())


def _snippet(text: str, start: int, end: int) -> str:
    left = max(0, start - 60)
    right = min(len(text), end + 60)
    snippet = " ".join(text[left:right].split())
    if len(snippet) > MAX_SNIPPET:
        snippet = snippet[:MAX_SNIPPET]
    return snippet


def _field_texts(document: Mapping[str, Any]) -> list[tuple[str, str]]:
    """文档 → ``[(字段名, 文本)]``；关键词字段单独成项。"""
    parts: list[tuple[str, str]] = []
    for field in ("title", "abstract"):
        value = str(document.get(field) or "").strip()
        if value:
            parts.append((field, value))
    keywords = document.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [keywords]
    for index, keyword in enumerate(keywords):
        value = str(keyword or "").strip()
        if value:
            parts.append((f"keyword[{index}]", value))
    return parts


def _en_ngrams(text: str, n_max: int,
               ) -> list[tuple[str, int, int, list[str]]]:
    """英文 n-gram：``(normalized, start, end, [原拼写...])``。

    连字符/空格差异在规范化阶段合并，原拼写逐次保留（``self-regulated``
    与 ``self regulated`` 归一到同一 ``normalized``，两种拼写都进 variants）。
    """
    tokens = [(match.group(0), match.start(), match.end())
              for match in _EN_TOKEN_RE.finditer(text)]
    found: list[tuple[str, int, int, list[str]]] = []
    for size in range(1, n_max + 1):
        for index in range(0, len(tokens) - size + 1):
            window = tokens[index:index + size]
            words = [normalize_term(token[0]) for token in window]
            if any(not word for word in words):
                continue
            normalized = " ".join(words)
            if size == 1 and normalized in _EN_STOPWORDS:
                continue
            if size > 1 and (words[0] in _EN_STOPWORDS
                             or words[-1] in _EN_STOPWORDS):
                # 首尾是功能词的 n-gram（``and covid 19``）不是有意义的候选。
                continue
            if size > 1 and all(word in _EN_STOPWORDS for word in words):
                continue
            if len(normalized) > MAX_TERM_LEN:
                continue
            found.append((normalized, window[0][1], window[-1][2],
                          [token[0] for token in window]))
    return found


def _zh_ngrams(text: str) -> list[tuple[str, int, int, list[str]]]:
    """CJK 字符 n-gram（2–6 字），按连续汉字段切分。"""
    found: list[tuple[str, int, int, list[str]]] = []
    for run_match in _CJK_RUN_RE.finditer(text):
        value = run_match.group(0)
        base = run_match.start()
        for size in range(2, 7):
            for index in range(0, len(value) - size + 1):
                gram = value[index:index + size]
                if gram in _ZH_STOPWORDS:
                    continue
                found.append((gram, base + index, base + index + size, [gram]))
    return found


def _abbreviation_definitions(text: str) -> dict[str, str]:
    """``多词短语 (ABC)`` → ``{ABC: normalized_phrase}``（设计 §6.1）。

    真实散文里定义式前面常带冠词/介词（``The role of self-regulated learning
    (SRL)``）：先剥离前导停用词；若仍超过 4 个词，再从**末尾**取最多 4 个
    连续实词（缩写全称几乎总是紧贴括号的那一段）。不这样做会把整句前 7 个
    任意词当成「全称」，它不在候选 n-gram 表里，缩写永远合并不上（T3-C
    整改 F2）。

    定义式内部的功能词（``Effects **of** cognitive load``）**不改写**在这里：
    保留完整短语可避免 ``quality of life``/``theory of planned behavior`` 这
    类合法全称被截坏；内部停用词造成的失配在合并阶段由
    :func:`_resolve_definition` 以尾段回退解决（D3-28/N7）。
    """
    definitions: dict[str, str] = {}
    for match in _ABBR_DEF_RE.finditer(text):
        words = normalize_term(match.group("phrase")).split()
        while words and words[0] in _EN_STOPWORDS:
            words.pop(0)
        if not words:
            continue
        # D3-28/N7：定义式内部的停用词（``effects **of** cognitive load``）
        # 也剥离——取最后一个功能词之后的尾段。只有在尾段仍有 ≥2 个实词时
        # 才这样收窄，避免把 ``quality of life`` 这类合法含 of 的固定全称
        # 截成单个 ``life``。
        for index in range(len(words) - 1, 0, -1):
            if words[index] in _EN_STOPWORDS:
                tail = words[index + 1:]
                if len(tail) >= 2:
                    words = tail
                break
        if len(words) > 4:
            # 从末尾向前取连续实词，遇停用词即止（最多 4 个）。
            tail = []
            for word in reversed(words):
                if word in _EN_STOPWORDS or len(tail) >= 4:
                    break
                tail.append(word)
            words = list(reversed(tail))
        if not words or len(words) > 4:
            continue
        phrase = " ".join(words)
        abbr = match.group("abbr")
        if not phrase or phrase in _EN_STOPWORDS:
            continue
        definitions.setdefault(abbr, phrase)
    return definitions


def extract_terms(
    documents: list[Mapping[str, Any]],
    *,
    language: str = "en",
    normalization: str = "nfkc_casefold_space",
    min_document_count: int = 2,
    max_terms: int = MAX_TERMS,
    n_max: int = 3,
    manual_terms: list[str] | None = None,
    controlled_vocabulary: list[Mapping[str, Any]] | None = None,
    missing_refs: set[str] | None = None,
) -> dict[str, Any]:
    """从文档集合提取候选词（确定性；同输入同输出）。

    ``documents`` 每项：``{source, ref, title, abstract, keywords}``。
    ``missing_refs`` 是已知漏项的基准条目引用集合；命中这些条目的候选额外
    列出 ``missing_hits`` 证据（设计 §6.1 漏项诊断）。

    计数口径严格区分：``document_count`` = 出现该词（含变体）的**不同报告
    数**；``occurrence_count`` = 所有选定字段中的**总出现次数**。
    """
    if language not in TERM_LANGUAGES:
        raise QualityError("term_language_invalid", language=language)
    if normalization not in TERM_NORMALIZATIONS:
        raise QualityError("term_normalization_invalid",
                           normalization=normalization)
    # D3-25：数值参数一律严格整数（bool/浮点/数组/字典 → 结构化 400，
    # 绝不 500、绝不静默截断）。
    min_document_count = _as_int(min_document_count, field="min_document_count",
                                 code="term_params_invalid")
    max_terms = _as_int(max_terms, field="max_terms", code="term_params_invalid")
    n_max = _as_int(n_max, field="n_max", code="term_params_invalid")
    if min_document_count < 1 or max_terms < 1 or not 1 <= n_max <= 6:
        raise QualityError("term_params_invalid")
    if max_terms > MAX_TERMS:
        raise QualityError("term_params_invalid", max_terms=MAX_TERMS)

    entries: dict[str, dict[str, Any]] = {}
    order = 0
    abbreviations: dict[str, set[str]] = {}

    def _ensure(normalized: str, spelling: str) -> dict[str, Any]:
        nonlocal order
        entry = entries.get(normalized)
        if entry is None:
            entry = {"normalized": normalized, "spellings": [],
                     "documents": set(), "occurrences": 0, "hits": [],
                     "missing": [], "missing_total": 0, "first_seen": order}
            entries[normalized] = entry
            order += 1
        if spelling and spelling not in entry["spellings"]:
            entry["spellings"].append(spelling)
        return entry

    # 先扫缩写定义：定义里出现的短语是候选的「主拼写」参考。
    for document in documents:
        for _field, text in _field_texts(document):
            for abbr, phrase in _abbreviation_definitions(text).items():
                abbreviations.setdefault(phrase, set()).add(abbr)

    for document in documents:
        ref = str(document.get("ref") or "")
        source = str(document.get("source") or "")
        identity = (source, ref or id(document))
        for field, text in _field_texts(document):
            tokens = (_zh_ngrams(text) if language == "zh"
                      else _en_ngrams(text, n_max))
            for normalized, start, end, spellings in tokens:
                spelling = " ".join(spellings)
                entry = _ensure(normalized, spelling)
                entry["occurrences"] += 1
                entry["documents"].add(identity)
                if len(entry["hits"]) < MAX_HITS:
                    entry["hits"].append({
                        "source": source, "ref": ref, "field": field,
                        "snippet": _snippet(text, start, end),
                    })
                if source == "benchmark" and missing_refs and ref in missing_refs:
                    entry["missing_total"] += 1
                    if len(entry["missing"]) < MAX_HITS:
                        entry["missing"].append({"ref": ref,
                                                 "snippet": _snippet(text, start, end)})

    # 独立出现的全大写缩写：并作首字母匹配短语候选的变体。
    # 遍历顺序必须确定（T3-C 整改 F1：``set`` 迭代序受哈希种子影响，同一语料
    # 重启进程会得到不同的 ``variants`` 顺序）。
    #
    # 定义式里的「全称」是散文片段（``the role of self regulated learning``）：
    # 在候选表里按**最长后缀**匹配（``self regulated learning``），这样缩写
    # 才能真正并到短语候选上（T3-C 整改 F2）。D3-28/N7：全称内部的停用词
    # （``effects of cognitive load``）也参与回退——先试「剥掉内部停用词的
    # 实词序列」，再试「最后一个停用词之后的尾段」，最后才退到最长后缀，
    # 这样 ``cognitive load`` 不必依赖外部最长后缀恰好命中。
    def _definition_variants(phrase: str) -> list[str]:
        words = phrase.split()
        variants: list[str] = []
        content = " ".join(word for word in words
                           if word not in _EN_STOPWORDS).strip()
        if content and content != phrase:
            variants.append(content)
        for index in range(len(words) - 1, -1, -1):
            if words[index] in _EN_STOPWORDS:
                tail = " ".join(words[index + 1:]).strip()
                if tail and tail not in variants:
                    variants.append(tail)
                break
        for size in range(min(4, len(words) - 1), 0, -1):
            candidate = " ".join(words[-size:])
            if candidate not in variants:
                variants.append(candidate)
        return variants

    def _resolve_phrase(phrase: str) -> str:
        if phrase in entries:
            return phrase
        for candidate in _definition_variants(phrase):
            if candidate in entries:
                return candidate
        return ""

    phrase_for_abbr: dict[str, str] = {}
    for phrase in sorted(abbreviations):
        target_phrase = _resolve_phrase(phrase)
        if not target_phrase:
            continue
        for abbr in sorted(abbreviations[phrase]):
            phrase_for_abbr[abbr] = target_phrase
            if abbr not in entries[target_phrase]["spellings"]:
                entries[target_phrase]["spellings"].append(abbr)
    for normalized, entry in list(entries.items()):
        if " " in normalized:
            continue
        spellings = [value for value in entry["spellings"] if value]
        if not spellings or not all(_CAPS_TOKEN_RE.match(value)
                                    for value in spellings):
            continue
        target = phrase_for_abbr.get(spellings[0])
        target_entry = entries.get(target or "")
        if target_entry is None or target_entry is entry:
            continue
        target_entry["occurrences"] += entry["occurrences"]
        target_entry["documents"] |= entry["documents"]
        for hit in entry["hits"]:
            if len(target_entry["hits"]) < MAX_HITS:
                target_entry["hits"].append(hit)
        target_entry["missing"] = (target_entry["missing"] + entry["missing"])[:MAX_HITS]
        target_entry["missing_total"] += entry["missing_total"]
        entries.pop(normalized, None)

    for term in manual_terms or []:
        text = str(term).strip()
        if not text:
            continue
        entry = _ensure(normalize_term(text), text)
        entry["manual"] = True

    controlled: dict[str, dict[str, Any]] = {}
    for item in controlled_vocabulary or []:
        if not isinstance(item, Mapping):
            continue
        term = str(item.get("term") or "").strip()
        if not term:
            continue
        vocabulary = str(item.get("vocabulary") or "").strip().lower()
        if vocabulary not in ("mesh", "eric", "manual"):
            vocabulary = "manual"
        verified = bool(item.get("verified"))
        key = normalize_term(term)
        if not key:
            continue
        existing = controlled.get(key)
        if existing is None:
            controlled[key] = {
                "controlled_source": vocabulary,
                # 无法验证的受控词一律 pending——绝不冒充已验证（设计 §6.1）。
                "verification": "verified" if verified else "pending",
            }
        else:
            if vocabulary != existing["controlled_source"]:
                existing["controlled_source"] += "," + vocabulary
            existing["verification"] = (
                "verified" if existing["verification"] == "verified" and verified
                else "pending")
        # 受控词本身也是候选来源之一（手工提供的表/描述词可能未在题录里出现）。
        entry = _ensure(key, term)
        entry["manual"] = True
        entry["controlled"] = True

    terms: list[dict[str, Any]] = []
    for normalized, entry in entries.items():
        document_count = len(entry["documents"])
        if not entry.get("manual") and document_count < min_document_count:
            continue
        spelling = entry["spellings"][0] if entry["spellings"] else normalized
        # 变体顺序必须与哈希种子无关（F1）：排序后输出，``term`` 仍取首个拼写。
        variants = sorted({value for value in entry["spellings"]
                           if value and value != spelling})
        vocab = controlled.get(normalized) or {}
        terms.append({
            "term": spelling,
            "normalized": normalized,
            "document_count": document_count,
            "occurrence_count": entry["occurrences"],
            "variants": variants,
            "abbreviation": (" " in normalized
                             and any(_CAPS_TOKEN_RE.match(value)
                                     for value in entry["spellings"])),
            "controlled_source": vocab.get("controlled_source", ""),
            "verification": vocab.get("verification", "unverified"),
            "source_hits": entry["hits"][:MAX_HITS],
            "missing_hits": entry["missing"][:MAX_HITS],
            # 证据列表按设计只保留前 5 条，另给总命中数（避免前端误以为「只有 5 条」）。
            "source_hits_total": entry["occurrences"],
            "missing_hits_total": entry["missing_total"],
            "first_seen": entry["first_seen"],
        })
    # 全序排序：出现报告数 → 出现次数 → 规范化词 → 首次出现位置。
    terms.sort(key=lambda row: (-row["document_count"], -row["occurrence_count"],
                                row["normalized"], row["first_seen"]))
    terms = terms[:max_terms]
    for ordinal, row in enumerate(terms):
        row["ordinal"] = ordinal
        row.pop("first_seen", None)
    return {
        "terms": terms,
        "params": {"language": language, "normalization": normalization,
                   "min_document_count": min_document_count,
                   "max_terms": max_terms, "n_max": n_max,
                   "stopwords_version": STOPWORDS_VERSION},
    }


def _candidate_row(row: sqlite3.Row) -> dict[str, Any]:
    variants = _json_or(row["variants_json"], [])
    abbreviation = False
    spellings = variants
    source_total = None
    missing_total = None
    if isinstance(variants, Mapping):
        spellings = list(variants.get("spellings") or [])
        abbreviation = bool(variants.get("abbreviation"))
        source_total = variants.get("source_hits_total")
        missing_total = variants.get("missing_hits_total")
    source_hits = _json_or(row["source_hits_json"], [])
    missing_hits = _json_or(row["missing_hits_json"], [])
    return {
        "ordinal": int(row["ordinal"]),
        "term": row["term"],
        "normalized": row["normalized"],
        "document_count": int(row["document_count"]),
        "occurrence_count": int(row["occurrence_count"]),
        "variants": spellings,
        "abbreviation": abbreviation,
        "controlled_source": row["controlled_source"],
        "verification": row["verification"],
        # 证据列表按设计只保留前 5 条，``*_total`` 给出总命中数（B 的建议）。
        "source_hits": source_hits,
        "missing_hits": missing_hits,
        "source_hits_total": max(int(row["occurrence_count"]),
                                 int(source_total or 0), len(source_hits)),
        "missing_hits_total": (int(missing_total)
                               if missing_total is not None
                               else len(missing_hits)),
    }


def create_term_run(conn: sqlite3.Connection, data: Mapping[str, Any], *,
                    actor: str, now: str | None = None) -> dict[str, Any]:
    """落库一次候选词运行（``data`` 含 ``result``/``sources_used``/``excluded``）。"""
    _require_ready_write(conn)
    now = now or _core._now()
    result = data["result"]
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            cursor = conn.execute(
                "INSERT INTO search_quality_term_runs"
                " (sources_json, params_json, excluded_json, created_by,"
                " created_at) VALUES (?, ?, ?, ?, ?)",
                (canonical_json(dict(data.get("sources_used") or {})),
                 canonical_json(dict(result["params"])),
                 canonical_json(dict(data.get("excluded") or {})), actor, now))
            run_id = int(cursor.lastrowid)
            for row in result["terms"]:
                conn.execute(
                    "INSERT INTO search_quality_term_candidates"
                    " (run_id, ordinal, term, normalized, document_count,"
                    " occurrence_count, variants_json, source_hits_json,"
                    " missing_hits_json, controlled_source, verification)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, int(row["ordinal"]), row["term"],
                     row["normalized"], int(row["document_count"]),
                     int(row["occurrence_count"]),
                     canonical_json({"spellings": row["variants"],
                                     "abbreviation": row["abbreviation"],
                                     "source_hits_total":
                                         int(row.get("source_hits_total")
                                             or len(row["source_hits"])),
                                     "missing_hits_total":
                                         int(row.get("missing_hits_total")
                                             or len(row["missing_hits"]))}),
                     canonical_json(row["source_hits"]),
                     canonical_json(row["missing_hits"]),
                     row["controlled_source"], row["verification"]))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    return get_term_run(conn, run_id)


def get_term_run(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    run_id = _sql_id(run_id, code="term_run_not_found", run_id=str(run_id))
    if not quality_tables_ready(conn):
        raise QualityError("term_run_not_found", run_id=int(run_id))
    row = conn.execute(
        "SELECT * FROM search_quality_term_runs WHERE id = ?",
        (int(run_id),)).fetchone()
    if row is None:
        raise QualityError("term_run_not_found", run_id=int(run_id))
    candidates = [_candidate_row(item) for item in conn.execute(
        "SELECT * FROM search_quality_term_candidates WHERE run_id = ?"
        " ORDER BY ordinal", (int(run_id),))]
    return {
        "run_id": int(row["id"]),
        "sources_used": _json_or(row["sources_json"], {}),
        "params": _json_or(row["params_json"], {}),
        "excluded": _json_or(row["excluded_json"], {}),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "terms": candidates,
    }


def _raw_keywords(raw: Mapping[str, Any]) -> list[str]:
    keywords: list[str] = []
    for field in ("KW", "JK", "keyword", "keywords", "DE"):
        value = raw.get(field)
        if isinstance(value, (list, tuple)):
            keywords.extend(str(item) for item in value if str(item))
        elif value:
            keywords.append(str(value))
    return keywords


def load_library_articles(db_path: str | Path,
                          keys: Iterable[str] | None = None,
                          ) -> list[dict[str, Any]]:
    """只读加载**当前用户自己的**筛选员库题录（D3-5：不读他人库）。

    库文件不存在返回空列表；``no such table``（尚未筛选的空库）同样按空集
    处理；真正的数据库损坏向上抛，由 API 层映射 503。
    """
    path = Path(db_path)
    if not path.is_file():
        return []
    wanted = {str(key) for key in (keys or []) if str(key)}
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True,
                           timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT zotero_key, title, abstract, raw_json FROM articles"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()
    articles: list[dict[str, Any]] = []
    for row in rows:
        key = str(row["zotero_key"] or "")
        if wanted and key not in wanted:
            continue
        try:
            raw = json.loads(row["raw_json"] or "{}")
        except ValueError:
            raw = {}
        articles.append({
            "source": "article", "ref": key,
            "title": str(row["title"] or ""),
            "abstract": str(row["abstract"] or ""),
            "keywords": _raw_keywords(raw if isinstance(raw, Mapping) else {}),
        })
    return articles


def benchmark_documents(entries: Iterable[Mapping[str, Any]],
                        source: str = "benchmark") -> list[dict[str, Any]]:
    """基准条目 → 挖词文档（题名 + 来历；基准条目无摘要字段）。"""
    documents: list[dict[str, Any]] = []
    for entry in entries:
        documents.append({
            "source": source,
            "ref": str(entry.get("benchmark_item_id") or ""),
            "title": str(entry.get("title") or ""),
            "abstract": "",
            "keywords": [],
        })
    return documents

# ---------------------------------------------------------------------------
# M4 PRESS 复核（设计 §8）
# ---------------------------------------------------------------------------

#: 六维固定顺序（``checks`` 的维度键）。
PRESS_DIMENSIONS = ("question_translation", "boolean_proximity", "subject_terms",
                    "free_text", "spelling_syntax_lines", "limits_filters")
#: 单项状态。
PRESS_CHECK_STATES = ("not_started", "in_progress", "comment", "confirmed",
                      "not_applicable")
#: 回执状态。
PRESS_STATUSES = ("draft", "submitted", "confirmed", "superseded")
#: 自查 / 同行。
PRESS_MODES = ("self", "peer")
_PRESS_DONE_STATES = ("confirmed", "not_applicable")


def _blank_checks() -> list[dict[str, Any]]:
    return [{
        "dimension": dimension,
        "state": "not_started",
        "locator": {"kind": "line", "start_line": None, "end_line": None,
                    "concept_key": ""},
        "comment": "",
        "response": "",
        # D3-2/D3-13：回复的归属（"author"/"reviewer"/"self"）。评审人不得
        # 覆盖作者写的回复（T3-C 整改 F3）。
        "response_by": "",
        "confirmed_by": "",
        "confirmed_at": "",
        "revision": 0,
    } for dimension in PRESS_DIMENSIONS]


def press_review_status(checks: Iterable[Mapping[str, Any]]) -> str:
    """六维 → 回执状态（``draft`` / ``submitted`` / ``confirmed``）。

    只有 ``confirmed`` 与 ``not_applicable`` 计入「已完成」；``comment`` 表示
    有未解决意见（待修改），因此整条回执不能是 ``confirmed``。
    """
    states = [str((check or {}).get("state") or "not_started")
              for check in checks]
    if not states:
        return "draft"
    if any(state == "comment" for state in states):
        return "submitted" if all(state != "not_started" for state in states) \
            else "draft"
    if all(state in _PRESS_DONE_STATES for state in states):
        return "confirmed"
    if all(state != "not_started" for state in states):
        return "submitted"
    return "draft"


def _clean_locator(value: object) -> dict[str, Any]:
    locator = value if isinstance(value, Mapping) else {}
    kind = str(locator.get("kind") or "line")
    if kind not in ("line", "concept_block"):
        raise QualityError("check_locator_invalid", kind=kind)
    result: dict[str, Any] = {"kind": kind, "concept_key":
                              str(locator.get("concept_key") or "").strip()}
    for name in ("start_line", "end_line"):
        item = locator.get(name)
        if item in (None, ""):
            result[name] = None
            continue
        if isinstance(item, bool):
            raise QualityError("check_locator_invalid", field=name)
        try:
            number = int(item)
        except (TypeError, ValueError):
            raise QualityError("check_locator_invalid", field=name) from None
        if number < 1:
            raise QualityError("check_locator_invalid", field=name)
        result[name] = number
    if (result["start_line"] is not None and result["end_line"] is not None
            and result["end_line"] < result["start_line"]):
        raise QualityError("check_locator_invalid", field="end_line")
    return result


def _clean_checks(value: object,
                  previous: list[Mapping[str, Any]],
                  *, role: str = "") -> list[dict[str, Any]]:
    """按维度合并入参；未提及的维度保留既有状态。

    ``role`` 是服务端判定的操作者角色（``reviewer``/``author``/``self``）：
    - 写 ``response`` 时记录归属 ``response_by``（D3-2/D3-13）；
    - **评审人不得覆盖作者写的回复**（``reason="response_owned_by_author"``，
      T3-C 整改 F3）；作者写回复只允许作者/自查角色。
    """
    current = {str(check["dimension"]): dict(check) for check in previous}
    # 旧记录没有 ``response_by``：按既有非空回执回填为作者，避免历史数据
    # 里作者写的回复被评审人静默改写。
    for entry in current.values():
        if "response_by" not in entry:
            entry["response_by"] = ("author"
                                    if str(entry.get("response") or "").strip()
                                    else "")
    if not isinstance(value, list):
        raise QualityError("check_dimension_invalid", field="checks")
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping):
            raise QualityError("check_dimension_invalid", field="checks")
        dimension = str(item.get("dimension") or "").strip()
        if dimension not in PRESS_DIMENSIONS:
            raise QualityError("check_dimension_invalid", dimension=dimension)
        if dimension in seen:
            raise QualityError("check_dimension_invalid", dimension=dimension,
                               reason="duplicate")
        seen.add(dimension)
        entry = current[dimension]
        if "state" in item:
            state = str(item.get("state") or "").strip()
            if state not in PRESS_CHECK_STATES:
                raise QualityError("check_state_invalid", dimension=dimension,
                                   state=state)
            entry["state"] = state
        if "locator" in item:
            entry["locator"] = _clean_locator(item.get("locator"))
        if "comment" in item:
            entry["comment"] = str(item.get("comment") or "")
        if "response" in item:
            new_response = str(item.get("response") or "")
            owner = str(entry.get("response_by") or "")
            changed = new_response != entry.get("response")
            # 归属口径：自查里同一个人的两种角色等价（self ≈ reviewer）。
            effective_role = "reviewer" if role in ("reviewer", "self") else role
            effective_owner = ("reviewer" if owner in ("reviewer", "self")
                               else owner)
            # 任何人不得覆盖**别人**写的回复（D3-2/D3-13；评审人尤其不得
            # 抹掉作者的答复，T3-C 整改 F3）。作者可改写自己的回复。
            if (changed and effective_owner
                    and effective_owner != effective_role):
                raise QualityError(
                    "not_review_owner", dimension=dimension,
                    reason=("response_owned_by_author"
                            if effective_owner == "author"
                            else "response_owned_by_reviewer"))
            if changed:
                entry["response"] = new_response
                entry["response_by"] = (role or owner) if new_response else ""
    return [current[dimension] for dimension in PRESS_DIMENSIONS]


def _strategy_for_review(conn: sqlite3.Connection,
                         strategy_id: int) -> dict[str, Any]:
    strategy_id = _sql_id(strategy_id, code="strategy_not_found",
                          id=str(strategy_id))
    try:
        return _core.get_strategy(conn, int(strategy_id))
    except _core.SearchStrategyError as exc:
        raise QualityError(exc.code, **exc.params) from None


def _strategy_superseded(conn: sqlite3.Connection, strategy_id: int,
                         version: int) -> bool:
    """策略链上是否存在更高版本（存在 → 旧回执对当前版失效，但可回看）。"""
    seen = {int(strategy_id)}
    frontier = [int(strategy_id)]
    while frontier:
        current = frontier.pop()
        rows = conn.execute(
            "SELECT id, version FROM search_strategies WHERE prev_id = ?",
            (current,)).fetchall()
        for row in rows:
            row_id = int(row["id"])
            if row_id in seen:
                continue
            seen.add(row_id)
            if int(row["version"]) > int(version):
                return True
            frontier.append(row_id)
    return False


def _press_event_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "event_id": int(row["id"]),
        "action": row["action"],
        "actor": {"user_id": int(row["actor_user_id"]),
                  "username": row["actor_username"], "role": row["actor_role"]},
        "before": _json_or(row["before_json"], {}),
        "after": _json_or(row["after_json"], {}),
        "created_at": row["created_at"],
    }


def _review_row(conn: sqlite3.Connection, row: sqlite3.Row,
                *, events: bool = False) -> dict[str, Any]:
    checks = _json_or(row["checks_json"], [])
    if not isinstance(checks, list) or len(checks) != len(PRESS_DIMENSIONS):
        checks = _blank_checks()
    superseded = _strategy_superseded(conn, int(row["strategy_id"]),
                                      int(row["strategy_version"]))
    stored_status = str(row["status"])
    review = {
        "review_id": int(row["id"]),
        "strategy_ref": {"strategy_id": int(row["strategy_id"]),
                         "version": int(row["strategy_version"]),
                         "snapshot_id": row["strategy_snapshot_id"]},
        "mode": row["mode"],
        "status": "superseded" if superseded else stored_status,
        "stored_status": stored_status,
        "author": {"user_id": int(row["author_user_id"]),
                   "username": row["author_username"]},
        "reviewer": {"user_id": int(row["reviewer_user_id"]),
                     "username": row["reviewer_username"]},
        "checks": checks,
        "progress": {
            "done": sum(1 for check in checks
                        if check.get("state") in _PRESS_DONE_STATES),
            "total": len(checks),
            "changes_requested": sum(1 for check in checks
                                     if check.get("state") == "comment"),
        },
        "revision": int(row["revision"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if events:
        try:
            strategy = _strategy_for_review(conn, int(row["strategy_id"]))
        except QualityError as exc:
            if exc.code != "strategy_not_found":
                raise
            strategy = None
        review["strategy"] = ({"title": strategy["title"],
                               "database": strategy["database"],
                               "query_text": strategy["query_text"]}
                              if strategy is not None else None)
        rows = conn.execute(
            "SELECT * FROM search_quality_press_events WHERE review_id = ?"
            " ORDER BY id", (int(row["id"]),)).fetchall()
        review["events"] = [_press_event_row(item) for item in rows]
        review["events_count"] = len(rows)
        # N6/D3-27：detail 端点（events=True）与列表/能力位同一形状；列表
        # 视图本就不含详情，保持原样以免列表每行都读 meta。
        review["store_schema"] = store_schema_version(conn)
    return review


def create_press_review(conn: sqlite3.Connection, data: Mapping[str, Any], *,
                        author: Mapping[str, Any], reviewer: Mapping[str, Any],
                        now: str | None = None,
                        ) -> tuple[dict[str, Any], bool]:
    """新建回执；同一 ``(strategy, version, reviewer, mode)`` 幂等返回既有行。

    作者与评审人身份都由调用方（API 层，服务端解析 JWT/策略行）给出，**不**
    接受客户端自报。返回 ``(review, created)``。
    """
    _require_ready_write(conn)
    now = now or _core._now()
    strategy_id = _as_int(data.get("strategy_id"), field="strategy_id")
    strategy_id = _sql_id(strategy_id, code="strategy_not_found",
                          id=str(strategy_id))
    mode = str(data.get("mode") or "").strip().lower()
    if mode not in PRESS_MODES:
        raise QualityError("press_mode_invalid", mode=mode)

    reviewer_id = int(reviewer["user_id"])
    checks = _blank_checks()
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            strategy = _strategy_for_review(conn, strategy_id)
            version = int(strategy["version"])
            expected = data.get("strategy_version")
            if expected not in (None, "") and _as_int(expected, field="strategy_version") != version:
                raise QualityError("strategy_version_mismatch", strategy_id=strategy_id,
                                   version=expected, actual_version=version)
            snapshot_id = strategy.get("snapshot_id")
            requested_snapshot = data.get("snapshot_id")
            if (requested_snapshot not in (None, "")
                    and _as_int(requested_snapshot, field="snapshot_id") != snapshot_id):
                raise QualityError("press_snapshot_mismatch")
            existing = conn.execute(
                "SELECT * FROM search_quality_press_reviews"
                " WHERE strategy_id = ? AND strategy_version = ?"
                " AND reviewer_user_id = ? AND mode = ?",
                (strategy_id, version, reviewer_id, mode)).fetchone()
            if existing is not None:
                _core._commit(conn)
                return _review_row(conn, existing, events=True), False
            cursor = conn.execute(
                "INSERT INTO search_quality_press_reviews"
                " (strategy_id, strategy_version, strategy_snapshot_id,"
                " author_user_id, author_username, mode, reviewer_user_id,"
                " reviewer_username, status, checks_json, revision,"
                " created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, 1, ?, ?)",
                (strategy_id, version, snapshot_id,
                 int(author.get("user_id") or 0),
                 str(author.get("username") or ""), mode, reviewer_id,
                 str(reviewer.get("username") or ""), canonical_json(checks),
                 now, now))
            review_id = int(cursor.lastrowid)
            conn.execute(
                "INSERT INTO search_quality_press_events"
                " (review_id, action, actor_user_id, actor_username, actor_role,"
                " before_json, after_json, created_at)"
                " VALUES (?, 'create', ?, ?, ?, '{}', ?, ?)",
                (review_id, reviewer_id, str(reviewer.get("username") or ""),
                 mode, canonical_json({"checks": checks}), now))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    row = conn.execute("SELECT * FROM search_quality_press_reviews"
                       " WHERE id = ?", (review_id,)).fetchone()
    return _review_row(conn, row, events=True), True


def get_press_review(conn: sqlite3.Connection, review_id: int) -> dict[str, Any]:
    review_id = _sql_id(review_id, code="press_review_not_found",
                        review_id=str(review_id))
    if not quality_tables_ready(conn):
        raise QualityError("press_review_not_found", review_id=int(review_id))
    row = conn.execute(
        "SELECT * FROM search_quality_press_reviews WHERE id = ?",
        (int(review_id),)).fetchone()
    if row is None:
        raise QualityError("press_review_not_found", review_id=int(review_id))
    return _review_row(conn, row, events=True)


def _current_final_pairs(conn: sqlite3.Connection) -> set[tuple[int, int]]:
    """逐库当前定稿行 ``{(strategy_id, version)}``（``_final_rows`` 已按序）。"""
    try:
        rows = _core._final_rows(conn)
    except sqlite3.Error:
        return set()
    pairs: set[tuple[int, int]] = set()
    seen: set[str] = set()
    for row in rows:  # database, version DESC, id DESC
        database = str(row["database"])
        if database in seen:
            continue
        seen.add(database)
        pairs.add((int(row["id"]), int(row["version"])))
    return pairs


def list_press_reviews(conn: sqlite3.Connection, *, limit: int = 20,
                       offset: int = 0, strategy_id: int | None = None,
                       version: int | None = None,
                       current: bool = False,
                       cursor: str | None = None) -> dict[str, Any]:
    """列出回执（含已 ``superseded`` 的旧记录；列表视图不返回全量 checks）。

    游标绑定 ``(kind, filters, snapshot, offset)``，回执被写入/修订后旧游标
    409 ``stale_cursor``（与基准集/运行列表同一套解法）。
    """
    if not quality_tables_ready(conn):
        return {"items": [], "next_cursor": None, "total": 0,
                "store_schema": store_schema_version(conn)}
    strategy_filter = (_sql_id(strategy_id, code="benchmark_items_invalid",
                               field="strategy_id")
                       if strategy_id is not None else None)
    version_filter = (_sql_id(version, code="benchmark_items_invalid",
                              field="version")
                      if version is not None else None)
    rows = conn.execute(
        "SELECT * FROM search_quality_press_reviews"
        " WHERE (? IS NULL OR strategy_id = ?)"
        "   AND (? IS NULL OR strategy_version = ?)"
        " ORDER BY updated_at DESC, id DESC",
        (strategy_filter, strategy_filter, version_filter,
         version_filter)).fetchall()
    if current:
        pairs = _current_final_pairs(conn)
        rows = [row for row in rows
                if (int(row["strategy_id"]), int(row["strategy_version"]))
                in pairs]
    total = len(rows)
    signature = (f"strategy:{strategy_filter}|version:{version_filter}"
                 f"|current:{bool(current)}")
    # 快照坐标：去重后的 (行数, 最新更新时刻)。任何回执写入都会推进
    # ``updated_at``，因此旧游标必然失配。
    snapshot = content_sha256([[int(row["id"]), int(row["revision"])]
                               for row in rows])
    offset = _paged_offset(cursor, kind="press_reviews", filters=signature,
                           snapshot=snapshot) if cursor else 0
    page = rows[int(offset):int(offset) + int(limit) + 1]
    has_more = len(page) > int(limit)
    items = []
    for row in page[:int(limit)]:
        review = _review_row(conn, row)
        review.pop("checks", None)
        items.append(review)
    return {"items": items,
            "next_cursor": (
                encode_cursor({"kind": "press_reviews", "filters": signature,
                               "snapshot": snapshot,
                               "offset": int(offset) + int(limit)})
                if has_more else None),
            "total": total, "store_schema": store_schema_version(conn)}


def update_press_review(conn: sqlite3.Connection, review_id: int,
                        data: Mapping[str, Any], *, actor: Mapping[str, Any],
                        now: str | None = None) -> dict[str, Any]:
    """按 ``expected_revision`` 写入逐项状态；每处变化留一条前后态事件。

    操作者与角色由调用方（API 层）从 JWT 与回执本身确定，本函数只记录。
    """
    _require_ready_write(conn)
    review_id = _sql_id(review_id, code="press_review_not_found",
                        review_id=str(review_id))
    now = now or _core._now()
    expected = _require_revision(data.get("expected_revision"))
    row = conn.execute(
        "SELECT * FROM search_quality_press_reviews WHERE id = ?",
        (int(review_id),)).fetchone()
    if row is None:
        raise QualityError("press_review_not_found", review_id=int(review_id))
    if expected != int(row["revision"]):
        raise QualityError("revision_conflict", expected_revision=expected,
                           actual_revision=int(row["revision"]))
    before_checks = _json_or(row["checks_json"], [])
    if not isinstance(before_checks, list) or not before_checks:
        before_checks = _blank_checks()
    actor_role = str(actor.get("role") or "")
    # D3-2/D3-13：字段级分权由 ``_clean_checks`` 按角色执行（评审人不得覆盖
    # 作者的回复）；作者/自查写回复时归属记为 author。
    check_role = ("author" if actor_role == "author"
                  else "self" if str(row["mode"]) == "self"
                  else "reviewer")
    after_checks = _clean_checks(data.get("checks") or [], before_checks,
                                 role=check_role)
    submit = bool(data.get("submit"))

    actor_username = str(actor.get("username") or "")
    events: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for before, after in zip(before_checks, after_checks):
        dimension = after["dimension"]
        changes = {key: [before.get(key), after.get(key)]
                   for key in ("state", "locator", "comment", "response")
                   if before.get(key) != after.get(key)}
        if not changes:
            continue
        if "state" in changes and after["state"] == "confirmed":
            action = "confirm"
            after["confirmed_by"] = actor_username
            after["confirmed_at"] = now
        elif "response" in changes:
            action = "respond"
        elif "comment" in changes:
            action = "add_comment"
        else:
            action = "set_check"
        if "state" in changes and after["state"] != "confirmed":
            after["confirmed_by"] = ""
            after["confirmed_at"] = ""
        after["revision"] = int(before.get("revision") or 0) + 1
        events.append((action, {"dimension": dimension, "check": before},
                       {"dimension": dimension, "changes": changes,
                        "check": after}))

    status = press_review_status(after_checks)
    if submit and status == "draft":
        # 显式提交但六维仍有未开始项：不伪造 ``submitted``，按 draft 保存。
        raise QualityError("press_submit_incomplete",
                           remaining=[check["dimension"] for check in after_checks
                                      if check.get("state") == "not_started"])
    if submit:
        events.append(("submit", {"status": row["status"]},
                       {"status": status}))
    if not events:
        # 无任何变化的空写：不推进 revision（否则并发控制失去意义）。
        return _review_row(conn, row, events=True)

    new_revision = int(row["revision"]) + 1
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
            attempted = conn.execute(
                "UPDATE search_quality_press_reviews SET checks_json = ?,"
                " status = ?, revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (canonical_json(after_checks), status, new_revision, now,
                 int(review_id), expected))
            if attempted.rowcount != 1:
                current_revision = conn.execute(
                    "SELECT revision FROM search_quality_press_reviews WHERE id = ?",
                    (int(review_id),)).fetchone()
                if current_revision is None:
                    raise QualityError("press_review_not_found", review_id=review_id)
                raise QualityError("revision_conflict", expected_revision=expected,
                                   actual_revision=int(current_revision["revision"]))
            for action, before, after in events:
                conn.execute(
                    "INSERT INTO search_quality_press_events"
                    " (review_id, action, actor_user_id, actor_username,"
                    " actor_role, before_json, after_json, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (int(review_id), action, int(actor.get("user_id") or 0),
                     actor_username, actor_role, canonical_json(before),
                     canonical_json(after), now))
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    updated = conn.execute(
        "SELECT * FROM search_quality_press_reviews WHERE id = ?",
        (int(review_id),)).fetchone()
    return _review_row(conn, updated, events=True)


def appendix_receipt_lines(conn: sqlite3.Connection, strategy_id: int,
                           version: int) -> list[str]:
    """某策略版本的复核回执段（无回执 → 空列表，附录逐字节不变）。

    旧库（v1，无质检表）上 ``sqlite3.OperationalError`` 视为零回执——绝不
    让老任务导出从 200 变 503（设计 §8.4 旧库守卫）。
    """
    try:
        rows = conn.execute(
            "SELECT * FROM search_quality_press_reviews"
            " WHERE strategy_id = ? AND strategy_version = ?"
            " ORDER BY mode DESC, id", (int(strategy_id), int(version))
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    if not rows:
        return []
    label = {"self": "自查", "peer": "同行"}
    lines: list[str] = [f"### 复核回执（版本 {int(version)}）"]
    unfinished: list[str] = []
    for row in rows:
        checks = _json_or(row["checks_json"], [])
        if not isinstance(checks, list) or not checks:
            checks = _blank_checks()
        done = sum(1 for check in checks
                   if check.get("state") in _PRESS_DONE_STATES)
        changes = sum(1 for check in checks
                      if check.get("state") == "comment")
        who = label.get(str(row["mode"]), str(row["mode"]))
        if str(row["mode"]) == "peer":
            who = f"同行（评审人：{row['reviewer_username']}）"
        status = ("已完成" if done == len(checks)
                  else f"{done}/{len(checks)} 已完成")
        extra = f"，{changes} 项待修改" if changes else ""
        lines.append(f"- {who}：{status}{extra}")
        for check in checks:
            if check.get("state") in _PRESS_DONE_STATES:
                continue
            name = PRESS_DIMENSION_LABELS.get(str(check.get("dimension")),
                                              str(check.get("dimension")))
            locator = check.get("locator") or {}
            where = ""
            if locator.get("kind") == "line" and locator.get("start_line"):
                where = f"（第 {locator['start_line']} 行）"
            elif locator.get("kind") == "concept_block":
                concept = str(locator.get("concept_key") or "")
                where = f"（概念块 {concept}）" if concept else "（概念块）"
            item = f"{name}{where}"
            if item not in unfinished:
                unfinished.append(item)
    if unfinished:
        lines.append("- 未完成项：" + "；".join(unfinished))
    lines.append("")
    return lines

_PRESS_CSV_COLUMNS = ("review_id", "strategy_id", "strategy_version", "mode",
                      "status", "reviewer", "dimension", "state", "locator",
                      "comment", "response", "confirmed_by", "confirmed_at",
                      "revision")


def export_press_reviews(conn: sqlite3.Connection, *, fmt: str = "csv",
                         strategy_id: int | None = None,
                         version: int | None = None) -> str:
    """回执明细导出（CSV 带 BOM + 公式注入防护；json 为结构化数组）。"""
    import csv
    import io

    rows: list[sqlite3.Row] = []
    if quality_tables_ready(conn):
        strategy_filter = (_sql_id(strategy_id, code="benchmark_items_invalid",
                                   field="strategy_id")
                           if strategy_id is not None else None)
        version_filter = (_sql_id(version, code="benchmark_items_invalid",
                                  field="version")
                          if version is not None else None)
        rows = conn.execute(
            "SELECT * FROM search_quality_press_reviews"
            " WHERE (? IS NULL OR strategy_id = ?)"
            "   AND (? IS NULL OR strategy_version = ?)"
            " ORDER BY strategy_id, strategy_version, id",
            (strategy_filter, strategy_filter, version_filter,
             version_filter)).fetchall()
    if fmt == "json":
        return json.dumps(
            {"reviews": [_review_row(conn, row) for row in rows]},
            ensure_ascii=False, sort_keys=True, indent=2)
    if fmt != "csv":
        raise QualityError("export_format_invalid", format=fmt)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(list(_PRESS_CSV_COLUMNS))
    for row in rows:
        review = _review_row(conn, row)
        for check in review["checks"]:
            locator = check.get("locator") or {}
            where = ""
            if locator.get("kind") == "line" and locator.get("start_line"):
                where = (f"line:{locator['start_line']}-"
                         f"{locator.get('end_line')}")
            elif locator.get("kind") == "concept_block":
                where = f"concept:{locator.get('concept_key') or ''}"
            writer.writerow([_csv_safe(value) for value in (
                review["review_id"], review["strategy_ref"]["strategy_id"],
                review["strategy_ref"]["version"], review["mode"],
                review["status"], review["reviewer"]["username"],
                check.get("dimension"), check.get("state"), where,
                check.get("comment"), check.get("response"),
                check.get("confirmed_by"), check.get("confirmed_at"),
                review["revision"])])
    return "\ufeff" + out.getvalue()
