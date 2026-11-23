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
from typing import Any, Iterable, Mapping

from coscreen import search_strategy as _core
from coscreen.dedup import _first_author_token, _identity_doi, normalize_title_candidate

__all__ = [
    "BENCHMARK_PURPOSES", "COMPLETENESS_VALUES", "EVIDENCE_KINDS",
    "INDEX_STATUSES", "MATCH_STATES", "MAX_BENCHMARK_ITEMS",
    "QualityError", "article_identity", "canonical_json", "compute_summary",
    "content_sha256", "create_benchmark_set", "create_run", "decode_cursor",
    "encode_cursor", "entry_identity", "evaluate_item", "export_run_items",
    "extract_pmid", "get_benchmark_set", "get_run", "list_benchmark_sets",
    "list_run_items", "list_runs", "normalize_pmid", "quality_tables_ready",
    "store_schema_version", "update_benchmark_set", "update_run_item",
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


def _raw_pmid_candidates(article: Any) -> Iterable[object]:
    raw = getattr(article, "raw", None)
    if isinstance(raw, Mapping):
        for key in ("pmid", "PMID", "AN", "ID", "accession_number"):
            if key in raw:
                yield raw[key]
    yield getattr(article, "zotero_key", "")
    yield getattr(article, "url", "")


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


def _evaluate_candidate(item: Mapping[str, Any],
                        record: Mapping[str, Any]) -> tuple[str, str] | None:
    """单条 (基准条目, 导出记录) 的判定；返回 ``(match_state, reason_code)``。

    判定顺序按设计 §5.3，但把**类型冲突**提到弱匹配之前：同题但一学位论文
    一期刊记录必须先报 ``type_conflict``（任务书 §1「跨类型/冲突不得被自动视为
    同一报告」，验收也要求该 reason_code），不能被「标题+作者+年份」弱匹配
    先行吞掉。这是对设计表格行序的显式澄清，语义不变。
    """
    pmid_a, pmid_b = item["pmid"], record["pmid"]
    doi_a, doi_b = item["doi"], record["doi"]
    title_equal = bool(item["title"]) and item["title"] == record["title"]

    if pmid_a and pmid_b and pmid_a == pmid_b:
        return "matched", "pmid_equal"
    if doi_a and doi_b and doi_a == doi_b:
        return "matched", "doi_equal"
    if (item["ref"] and record["ref"]
            and item["ref"] == record["ref"]):
        return "matched", "report_id_equal"
    if pmid_a and pmid_b and pmid_a != pmid_b:
        return "ambiguous", "pmid_conflict"
    if title_equal and _thesis_conflict(item["item_type"], record["item_type"]):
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
                {"ref": entry[2]["ref"], "doi": entry[2]["doi"],
                 "pmid": entry[2]["pmid"], "title": entry[2]["raw_title"]}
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
                {"ref": entry[2]["ref"], "doi": entry[2]["doi"],
                 "pmid": entry[2]["pmid"], "title": entry[2]["raw_title"]}
                for entry in ambiguous][:10],
            "evidence": {"candidate_count": len(ambiguous)},
        }
    return {"match_state": "not_matched",
            "reason_code": "no_identifier_match",
            "candidate_refs": [], "evidence": {}}


# ---------------------------------------------------------------------------
# 计数与表达（设计 §5.5）
# ---------------------------------------------------------------------------

def compute_summary(items: list[Mapping[str, Any]], *,
                    completeness: str,
                    counted_total: int | None = None) -> dict[str, Any]:
    """按逐篇最新行重算 summary（平铺任务书要求的四键）。

    口径（设计 §5.5）：``matched/not_matched/ambiguous/not_evaluable`` 只在
    **已确认适用**（``confirmed_eligible``）的分母内计数；``ineligible`` 与
    ``unknown`` 是另外两个独立桶，四者合起来覆盖全部条目。因此 10 项夹具
    得到 ``matched=7 + not_matched=1 + ineligible=1 + unknown=1 = 10``。
    """
    eligible_rows = [row for row in items
                     if row["index_status"] == "confirmed_eligible"]
    matched = sum(1 for row in eligible_rows if row["match_state"] == "matched")
    ambiguous = sum(1 for row in items if row["match_state"] == "ambiguous")
    eligible_ambiguous = sum(1 for row in eligible_rows
                             if row["match_state"] == "ambiguous")
    not_matched = sum(1 for row in eligible_rows
                      if row["match_state"] == "not_matched")
    not_evaluable = sum(1 for row in eligible_rows
                        if row["match_state"] == "not_evaluable")
    ineligible = sum(1 for row in items
                     if row["index_status"] == "confirmed_ineligible")
    unknown = sum(1 for row in items if row["index_status"] == "unknown")
    eligible = sum(1 for row in eligible_rows
                   if row["match_state"] != "not_evaluable")
    # pending 按设计 §5.5 原文：unknown 行 + ambiguous 行 + 已适用但不可评估。
    pending = unknown + ambiguous + not_evaluable

    issues: list[dict[str, Any]] = []
    if completeness == "count_only":
        hit_ratio = None
        ratio_kind = "unavailable"
    else:
        ratio_kind = "confirmed" if completeness == "complete" else "lower_bound"
        hit_ratio = ({"numerator": matched, "denominator": eligible,
                      "text": f"{matched}/{eligible}"} if eligible else None)
    result_set_incomplete = completeness != "complete"
    if result_set_incomplete and completeness != "count_only":
        issues.append({"code": "search_quality.result_set_incomplete",
                       "params": {"completeness": completeness}})
    if not_evaluable:
        issues.append({"code": "search_quality.evidence_insufficient",
                       "params": {}})
    return {
        "matched": matched,
        "eligible": eligible,
        "pending": pending,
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
        try:
            year = int(year)
        except (TypeError, ValueError):
            raise QualityError("benchmark_items_invalid", field="year",
                               ordinal=ordinal) from None
    else:
        year = None
    authors = str(entry.get("authors") or "").strip()
    item_type = str(entry.get("item_type") or "").strip().upper()
    item_id = str(entry.get("benchmark_item_id") or "").strip()
    return {
        "benchmark_item_id": item_id,
        "ordinal": int(entry.get("ordinal") or ordinal),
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
    try:
        revision = int(value)
    except (TypeError, ValueError):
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
    return result


def list_benchmark_sets(conn: sqlite3.Connection, *, limit: int = 20,
                        purpose: str | None = None,
                        offset: int = 0) -> dict[str, Any]:
    """分页列出基准集（头表行 + 当前修订条目数）。

    常量 SQL + 三元过滤（``? IS NULL OR purpose = ?``），无动态拼接。
    """
    if not quality_tables_ready(conn):
        return {"items": [], "next_cursor": None, "store_schema":
                store_schema_version(conn)}
    purpose_filter = purpose or None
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
            "next_cursor": str(int(offset) + int(limit)) if has_more else None,
            "store_schema": store_schema_version(conn)}


def update_benchmark_set(conn: sqlite3.Connection, set_id: int,
                         data: Mapping[str, Any], *,
                         actor: str, now: str | None = None) -> dict[str, Any]:
    """以 ``expected_revision`` 乐观并发生成新修订（旧修订不可变保留）。"""
    _require_ready_write(conn)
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


def _clean_executed_at(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not _DATE_RE.match(text):
        raise QualityError("executed_at_invalid", field="executed_at")
    return text


def _run_row(row: sqlite3.Row, summary: dict[str, Any] | None) -> dict[str, Any]:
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
        "summary": summary if summary is not None else _json_or(
            row["summary_json"], {}),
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
    """
    _require_ready_write(conn)
    now = now or _core._now()
    try:
        strategy = _core.get_strategy(conn, int(data.get("strategy_id") or 0))
    except _core.SearchStrategyError as exc:
        raise QualityError(exc.code, **exc.params) from None
    set_id = int(data.get("set_id") or 0)
    set_revision = data.get("set_revision")
    set_revision = int(set_revision) if set_revision not in (None, "") else None
    benchmark = get_benchmark_set(conn, set_id, revision=set_revision)
    database = _clean_database(data.get("database"))
    executed_at = _clean_executed_at(data.get("executed_at"))
    completeness = _clean_completeness(data.get("completeness"))
    counted_total = data.get("counted_total")
    if counted_total not in (None, ""):
        if isinstance(counted_total, bool):
            raise QualityError("counted_total_required")
        try:
            counted_total = int(counted_total)
        except (TypeError, ValueError):
            raise QualityError("counted_total_required") from None
        if counted_total < 0:
            raise QualityError("counted_total_required")
    else:
        counted_total = None

    warnings = [str(item) for item in (parse_warnings or [])]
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
        if completeness == "complete" and warnings:
            # 解析器已证明文件被截断：绝不把它当完整结果集。
            completeness = "partial"
            warnings.append("declared_complete_but_truncated")

    limits = data.get("limits")
    if limits is None:
        limits = {}
    if not isinstance(limits, Mapping):
        raise QualityError("benchmark_items_invalid", field="limits")
    strategy_snapshot = strategy.get("snapshot_id")
    if data.get("snapshot_id") not in (None, ""):
        snapshot_id = int(data["snapshot_id"])
        try:
            _core.get_snapshot(conn, snapshot_id)
        except _core.SearchStrategyError as exc:
            raise QualityError(exc.code, **exc.params) from None
    else:
        snapshot_id = strategy_snapshot

    identities = [article_identity(article) for article in (records or [])]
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
        completeness=completeness, counted_total=counted_total)
    export_name = str(data.get("export_name") or "")
    export_sha256 = str(data.get("export_sha256") or "")
    export_bytes = int(data.get("export_bytes") or 0)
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
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    return get_run(conn, run_id)


def get_run(conn: sqlite3.Connection, run_id: int, *,
            revision: int | None = None) -> dict[str, Any]:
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
    return result


def list_runs(conn: sqlite3.Connection, *, limit: int = 20,
              offset: int = 0, strategy_id: int | None = None,
              set_id: int | None = None) -> dict[str, Any]:
    """分页列出运行（常量 SQL + 三元过滤，无动态拼接）。"""
    if not quality_tables_ready(conn):
        return {"items": [], "next_cursor": None,
                "store_schema": store_schema_version(conn)}
    strategy_filter = int(strategy_id) if strategy_id is not None else None
    set_filter = int(set_id) if set_id is not None else None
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
            "next_cursor": str(int(offset) + int(limit)) if has_more else None,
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


def _filter_signature(match_state: str | None,
                      index_status: str | None) -> str:
    return f"{match_state or ''}|{index_status or ''}"


def list_run_items(conn: sqlite3.Connection, run_id: int, *,
                   limit: int = 50, cursor: str | None = None,
                   match_state: str | None = None,
                   index_status: str | None = None) -> dict[str, Any]:
    """分页读取逐篇最新行；游标绑定运行修订与筛选条件（过期 → stale_cursor）。"""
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
        if int(payload.get("run_id", -1)) != int(run_id):
            raise QualityError("stale_cursor", reason="run")
        if int(payload.get("revision", -1)) != current_revision:
            raise QualityError("stale_cursor", reason="revision")
        if str(payload.get("filters", "")) != _filter_signature(
                match_state, index_status):
            raise QualityError("stale_cursor", reason="filters")
        offset = int(payload.get("offset", 0))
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


def _evidence_values(item_row: Mapping[str, Any]) -> set[str]:
    values: set[str] = set()
    if item_row.get("report_id"):
        values.add(f"report_id:{item_row['report_id']}")
    for ref in item_row.get("candidate_refs") or []:
        if not isinstance(ref, Mapping):
            continue
        if ref.get("ref"):
            values.add(f"report_id:{ref['ref']}")
        if ref.get("doi"):
            values.add(f"doi:{ref['doi']}")
        if ref.get("pmid"):
            values.add(f"pmid:{normalize_pmid(ref['pmid'])}")
    return values


def _benchmark_evidence_values(conn: sqlite3.Connection, run_id: int,
                               benchmark_item_id: str) -> set[str]:
    """该运行所固定的基准集修订里，这条条目自身的 DOI/PMID/报告身份。

    人工把 ``ambiguous`` 改成 ``matched`` 时，用户提供的强证据既可来自已
    候选的导出记录，也可来自基准条目本身（例如条目只带 DOI、导出只带
    PMID 而两者已人工核对为同一文献）。两者都属「服务端可验证身份」。
    """
    row = conn.execute(
        "SELECT r.set_id AS set_id, r.set_revision AS set_revision,"
        " b.items_json AS items_json FROM search_quality_runs r"
        " JOIN search_quality_benchmark_set_revisions b"
        "   ON b.set_id = r.set_id AND b.revision = r.set_revision"
        " WHERE r.id = ?", (int(run_id),)).fetchone()
    if row is None:
        return set()
    try:
        items = json.loads(row["items_json"] or "[]")
    except ValueError:
        return set()
    values: set[str] = set()
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("benchmark_item_id") or "") != str(benchmark_item_id):
            continue
        if entry.get("report_id"):
            values.add(f"report_id:{entry['report_id']}")
        identity_doi = _identity_doi(str(entry.get("doi") or ""))
        if identity_doi:
            values.add(f"doi:{identity_doi}")
        identity_pmid = normalize_pmid(entry.get("pmid"))
        if identity_pmid:
            values.add(f"pmid:{identity_pmid}")
    return values


def _validate_evidence(evidence: object, item_row: Mapping[str, Any], *,
                       known: set[str] | None = None,
                       requires_strong: bool) -> dict[str, Any]:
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
    if kind == "pmid":
        normalized = normalize_pmid(value)
        if not normalized:
            raise QualityError("evidence_required", kind=kind)
    elif kind == "doi":
        normalized = _identity_doi(str(value))
        if not normalized:
            # 期刊样式 DOI / 空串不能作身份证据。
            raise QualityError("evidence_required", kind=kind,
                               reason="identifier_invalid")
    else:
        normalized = str(value).strip()
    if requires_strong and known is not None:
        pool = {entry.split(":", 1)[1] for entry in known
                if entry.startswith(f"{kind}:")}
        if not pool or normalized not in pool:
            # 服务端校验用户声称的身份确实属于该条目或已候选记录（D3-3）。
            raise QualityError("evidence_required", kind=kind,
                               reason="identifier_mismatch")
    return dict(evidence)


def update_run_item(conn: sqlite3.Connection, run_id: int,
                    benchmark_item_id: str, data: Mapping[str, Any], *,
                    actor: str, now: str | None = None) -> dict[str, Any]:
    """人工补核一条（append-only 新 revision，重算并保留旧 summary）。"""
    _require_ready_write(conn)
    now = now or _core._now()
    expected = _require_revision(data.get("expected_revision"))
    run = conn.execute(
        "SELECT id, revision, completeness, counted_total FROM"
        " search_quality_runs WHERE id = ?", (int(run_id),)).fetchone()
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
        known = (_evidence_values(current_dict)
                 | _benchmark_evidence_values(conn, run_id, str(benchmark_item_id)))
        evidence = _validate_evidence(
            evidence or {}, current_dict, known=known,
            requires_strong=bool(requires_strong))
    else:
        evidence = current_dict.get("evidence") or {}

    new_revision = int(current["revision"]) + 1
    with _core._WRITE_LOCK:
        _core._begin(conn)
        try:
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
                counted_total=run["counted_total"])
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
            _core._commit(conn)
        except Exception:
            _core._rollback(conn)
            raise
    updated = conn.execute(
        "SELECT * FROM search_quality_run_items WHERE run_id = ?"
        " AND benchmark_item_id = ? ORDER BY revision DESC LIMIT 1",
        (int(run_id), str(benchmark_item_id))).fetchone()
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
