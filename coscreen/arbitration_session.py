"""逐条盲裁决会话：冲突集的存储、逐条裁决、先判后示与完成快照。

产品设计定稿（2026-11-08，七条）在本模块的落点：

1. **先判后示** —— :func:`open_session` 重建的队列只含文献元数据与
   ``pending`` / ``decided`` 状态；队列载荷绝不包含任何筛选员姓名或单篇
   决定。:func:`decide` 之后才通过 reveal 返回该条的原始投票。开关
   ``ARBITRATION_PAGE_LIST_DATA`` 打开时条目多带作者、类型（文献自己的
   题录）和**裁决员本人**的结论与时间，同样不含任何筛选员的内容。
2. **仲裁不提供「暂不确定」** —— 逐条裁决复用 ``screening_arbitration``
   的 r18 两道闸（:func:`coscreen.screening_arbitration.validate_arbitration_decision`）：
   二选一（include/exclude）+ 排除必须附非空理由；拒绝时不落任何裁决。
3. **理由同盲** —— 裁决理由与裁决值同等对待：完成前只回给裁决者本人
   （reveal 载荷），不进入队列，也不回显给任何筛选员。
4. **κ 留汇总层** —— 一致率 / Light's κ / 两两 κ 只在会话汇总里以**匿名
   配对标签**（``pair_1``…）出现，不指向任何个人，也不逐篇展开。
5. **档案保全员决定** —— 完成时把会话快照交给既有
   :func:`coscreen.screening_arbitration.append_decision_arbitration`，
   记录格式与 r12/r18 完全相同（含全员原始决策列），本模块不另造格式。
6. **stage2 连全文** —— ``stage2`` 队列条目额外带 ``fulltext_available``，
   按**当前裁决者**的个人库 ``fulltexts`` 表（且 PDF 文件仍存在）判定；
   这与既有 ``GET /api/tasks/{id}/fulltext/{key}``（默认读当前用户库）的
   可见性一致，前端据该标记决定是否渲染「打开全文」。
7. **断点续作** —— ``open_session`` 可重复调用：已裁决条目与理由原样保留，
   只按当前冲突集刷新元数据与队列；已完成会话在冲突集里没有新条目时冻结
   返回，绝不重置。开关打开之前（或关着时）归档的会话在冻结返回之前只给
   条目补作者、类型（:func:`_backfill_list_detail`），不重新打开：归档后
   已不再是冲突的条目、它的裁决和汇总计数都原样留着。归档后又出现新冲突
   （例如队长开放了新的来源）时会话重新打开：既有裁决留在队列里，新冲突
   以待裁决入队，再次完成时归档成新的完整记录。已裁决条目的票面在裁决
   之后变了（:func:`votes_changed`）
   时同样回到待裁决。团队任务里，已在团队流程里生效的条目
   （``sealed_items``）视同已解决：别人生效的条目不进本裁决员的队列，
   归档时 API 层可在票面核对之后、写记录之前把结论送进团队流程
   （:func:`finish` 的 ``seal`` 回调）。

存储（挂任务协作库，全部 ``CREATE TABLE IF NOT EXISTS``，幂等；旧版代码
不读取这两张表，自然忽略）：

- ``arbitration_session``：``(task_id, stage, arbitrator_id)`` 单例，
  ``status`` / ``summary_json`` / ``snapshot_id`` / 时间戳；
- ``arbitration_decision``：``(task_id, stage, arbitrator_id, zotero_key)``
  主键，``decision`` / ``reason`` / ``decided_at`` / ``revealed`` 以及仅供
  队列与 reveal 使用的 ``metadata_json`` / ``votes_json``（``metadata_json``
  里的 ``list_data`` 是「作者、类型已补全」的版本号）。

铁律：本模块只写任务协作库（``store_path``），对筛选员个人库一律
``mode=ro`` 只读；SQL 全部为模块内固定字面量 + ``?`` 参数绑定（无任何
拼接/format/f-string），失败优雅降级为结构化错误（HTTP 层映射 4xx/503）。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from coscreen import runtime_switches
from coscreen.config import DECISIONS
from coscreen.screening_arbitration import (
    SCREENER_READ_TIMEOUT,
    append_decision_arbitration,
    decision_arbitration_rows,
    get_decision_arbitration,
    load_screener_decision_packages,
    merge_decision_packages,
    validate_arbitration_decision,
)
from coscreen.stats import light_kappa, pairwise_kappa, summarize_multi
from coscreen.tasks import resolve_fulltext_raw

StrPath = str | Path

STAGES = ("stage1", "stage2")
SESSION_OPEN = "open"
SESSION_COMPLETED = "completed"

#: 会话写在任务协作库上的 busy 超时（秒）。
STORE_TIMEOUT = 15

MAX_TASK_ID = 200
MAX_ACTOR = 128
MAX_KEY = 300

#: SQLite 只读 URI 的固定查询后缀（连接参数，不是 SQL 文本）。
_READ_ONLY_QUERY = "?mode=ro"

_SESSION_SCHEMA = """
CREATE TABLE IF NOT EXISTS arbitration_session (
  task_id TEXT NOT NULL,
  stage TEXT NOT NULL CHECK(stage IN ('stage1', 'stage2')),
  arbitrator_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('open', 'completed')),
  summary_json TEXT NOT NULL DEFAULT '{}',
  snapshot_id INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  completed_at TEXT,
  PRIMARY KEY (task_id, stage, arbitrator_id)
);
CREATE TABLE IF NOT EXISTS arbitration_decision (
  task_id TEXT NOT NULL,
  stage TEXT NOT NULL CHECK(stage IN ('stage1', 'stage2')),
  arbitrator_id TEXT NOT NULL,
  zotero_key TEXT NOT NULL,
  decision TEXT CHECK(decision IS NULL OR decision IN ('include', 'exclude')),
  reason TEXT NOT NULL DEFAULT '',
  decided_at TEXT,
  revealed INTEGER NOT NULL DEFAULT 0 CHECK(revealed IN (0, 1)),
  metadata_json TEXT NOT NULL DEFAULT '{}',
  votes_json TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY (task_id, stage, arbitrator_id, zotero_key)
);
"""

#: 文献元数据联查（任务文献目录 = 各筛选员库里的 ``articles`` 表；
#: 固定字面量 + 绑定键，绝不拼装）。旧库可能没有 ``import_order`` 列，
#: 用 PRAGMA 探测后走无该列的固定字面量变体。最后两列（作者、类型）是
#: 文献自己的题录，给裁决页的列表和筛选用。
_ARTICLE_SQL = (
    "SELECT title, journal, year, doi, abstract, import_order, authors, item_type "
    "FROM articles WHERE zotero_key=?"
)
_ARTICLE_SQL_LEGACY = (
    "SELECT title, journal, year, doi, abstract, authors, item_type "
    "FROM articles WHERE zotero_key=?"
)

#: 条目元数据里的「列表数据版本」：作者、类型写全了记 1。开关打开之前（或
#: 关着时）写下的行没有它，写的那次目录没读全的行也不记——下次打开再补
#: （:func:`_backfill_list_detail`）。看的是这个版本号，不是有没有 authors 键。
LIST_DATA_KEY = "list_data"
LIST_DATA_VERSION = 1


# ---------------------------------------------------------------------------
# 结构化错误（HTTP 层按 code/message_key/params 原样输出）
# ---------------------------------------------------------------------------

class ArbitrationSessionRejected(ValueError):
    """会话操作不满足状态机/契约；携带稳定 ``code`` 与 ``message_key``。"""

    code = "arbitration_session_invalid"
    message_key = "team.arbitration_session_invalid"
    status = 409

    def __init__(self, message: str, *, params: dict[str, Any] | None = None,
                 details: str | None = None) -> None:
        super().__init__(message)
        self.params = dict(params or {})
        self.details = details or message


class ArbitrationSessionNotOpen(ArbitrationSessionRejected):
    """尚未调用 open 建立会话（或会话行不存在）。"""

    code = "arbitration_session_not_open"
    message_key = "team.arbitration_session_not_open"


class ArbitrationSessionCompleted(ArbitrationSessionRejected):
    """会话已完成，不能继续裁决。"""

    code = "arbitration_session_completed"
    message_key = "team.arbitration_session_completed"


class ArbitrationSessionItemNotFound(ArbitrationSessionRejected):
    """该 zotero_key 不在本次会话的冲突集中。"""

    code = "arbitration_session_item_not_found"
    message_key = "team.arbitration_session_item_not_found"
    status = 404


class ArbitrationSessionRevealNotReady(ArbitrationSessionRejected):
    """先判后示：该条尚未裁决，不提供任何筛选员原始决定。"""

    code = "arbitration_session_reveal_not_ready"
    message_key = "team.arbitration_session_reveal_not_ready"


class ArbitrationSessionIncomplete(ArbitrationSessionRejected):
    """finish 时仍有冲突未裁决。"""

    code = "arbitration_session_incomplete"
    message_key = "team.arbitration_session_incomplete"


class ArbitrationSessionVotesChanged(ArbitrationSessionRejected):
    """已裁决条目的票面在裁决之后变了：条目已回到待裁决，需重新裁决。"""

    code = "arbitration_votes_changed"
    message_key = "team.arbitration_votes_changed"


class ArbitrationSessionItemFinalized(ArbitrationSessionRejected):
    """该条目的仲裁已在团队流程里生效（已有完成见证），不能再裁决。"""

    code = "arbitration_item_finalized"
    message_key = "team.arbitration_item_finalized"


class ArbitrationStoreUnavailable(RuntimeError):
    """任务协作库暂时不可读/不可写（锁忙、IO 故障、文件损坏）。

    与「会话不存在」严格区分：HTTP 层映射 503 稍后重试，绝不 500，也绝不
    把读不到当成「没有会话」而产出空队列。
    """

    code = "arbitration_session_store_unavailable"
    message_key = "team.arbitration_session_store_unavailable"


def _read_only_connection(path: Path) -> sqlite3.Connection:
    """只读打开既有文献目录；不建库、不执行任何写入。"""
    return sqlite3.connect(path.resolve().as_uri() + _READ_ONLY_QUERY, uri=True,
                           timeout=SCREENER_READ_TIMEOUT)


# ---------------------------------------------------------------------------
# 校验与工具
# ---------------------------------------------------------------------------

def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _year(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _task_id(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("task_id 必须为文本")
    task = value.strip()
    if not task or len(task) > MAX_TASK_ID or any(ch in task for ch in "/\\\x00"):
        raise ValueError("task_id 必须为 1 到 200 个安全字符")
    return task


def _stage(value: Any) -> str:
    if value not in STAGES:
        raise ValueError("stage 必须为 stage1 或 stage2")
    return value


def _actor(value: Any) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ValueError("arbitrator_id 必须来自已认证用户")
    actor = str(value).strip()
    if not actor or len(actor) > MAX_ACTOR:
        raise ValueError("arbitrator_id 必须为 1 到 128 个字符")
    return actor


def _key(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_KEY or value != value.strip():
        raise ValueError("zotero_key 必须为 1 到 300 个非空白字符")
    return value


def _json_loads(raw: Any, default: Any) -> Any:
    try:
        return json.loads(raw) if raw else default
    except (TypeError, ValueError):
        return default


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def list_detail_on() -> bool:
    """裁决页的列表数据开关（``ARBITRATION_PAGE_LIST_DATA``）；每次用时读。

    关掉时会话的条目、团队进度和改动之前一字不差。
    """
    return runtime_switches.ARBITRATION_PAGE_LIST_DATA


# ---------------------------------------------------------------------------
# 连接与表
# ---------------------------------------------------------------------------

def _store_connection(path: Path) -> sqlite3.Connection:
    """打开任务协作库；任何底层失败都收敛为 503 语义的模块错误。"""
    try:
        conn = sqlite3.connect(path, timeout=STORE_TIMEOUT)
        conn.row_factory = sqlite3.Row
        return conn
    except (sqlite3.Error, OSError) as exc:  # pragma: no cover - connect 阶段极少失败
        raise ArbitrationStoreUnavailable(
            f"仲裁会话存储不可用：{path.name}") from exc


def _ensure_schema(conn: sqlite3.Connection) -> None:
    try:
        conn.executescript(_SESSION_SCHEMA)
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("仲裁会话存储表初始化失败。") from exc


def _session_row(conn: sqlite3.Connection, task: str, stage: str,
                 actor: str) -> sqlite3.Row | None:
    try:
        return conn.execute(
            "SELECT * FROM arbitration_session "
            "WHERE task_id=? AND stage=? AND arbitrator_id=?",
            (task, stage, actor),
        ).fetchone()
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("仲裁会话读取失败。") from exc


def _decision_rows(conn: sqlite3.Connection, task: str, stage: str,
                   actor: str) -> list[sqlite3.Row]:
    try:
        return conn.execute(
            "SELECT * FROM arbitration_decision "
            "WHERE task_id=? AND stage=? AND arbitrator_id=? ORDER BY zotero_key",
            (task, stage, actor),
        ).fetchall()
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("仲裁会话条目读取失败。") from exc


# ---------------------------------------------------------------------------
# 文献元数据（任务文献目录联查）
# ---------------------------------------------------------------------------

def _catalog_paths(catalog_db: StrPath | None, db_files: Iterable[StrPath]) -> list[Path]:
    """目录来源顺序：属主库优先，其余按文件名确定性排序并去重。"""
    ordered: list[Path] = []
    if catalog_db is not None:
        ordered.append(Path(catalog_db))
    ordered.extend(sorted((Path(raw) for raw in db_files),
                          key=lambda path: (path.name.casefold(), str(path))))
    result: list[Path] = []
    seen: set[str] = set()
    for path in ordered:
        if path.suffix.casefold() != ".db" or not path.is_file():
            continue
        try:
            identity = str(path.resolve())
        except OSError:
            continue
        if identity in seen:
            continue
        seen.add(identity)
        result.append(path)
    return result


def _has_import_order(conn: sqlite3.Connection) -> bool:
    try:
        return any(row[1] == "import_order"
                   for row in conn.execute("PRAGMA table_info(articles)").fetchall())
    except sqlite3.Error:
        return False


def _load_article_metadata(
    db_files: Iterable[StrPath], catalog_db: StrPath | None, keys: list[str],
    *, catalog_read: dict[str, bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """按编号联查文献元数据；任一目录不可读只降级为该目录无数据。

    队列是阅读卡的数据来源（题录 + 摘要），必须绝不因为某个筛选员库被
    持锁而 500：元数据缺失时字段留空，冲突集本身仍由
    :func:`load_screener_decision_packages` 的 503 口径把关。

    传入 ``catalog_read`` 时顺手记下这次目录有没有读全（``"complete"``）：
    一份目录都没有，或有一份读不出来，都是 False。补作者、类型的那一步
    据此决定这次查到的空值算不算定论。
    """
    found: dict[str, dict[str, Any]] = {}
    if not keys:
        return found
    paths = _catalog_paths(catalog_db, db_files)
    if catalog_read is not None:
        catalog_read["complete"] = bool(paths)
    wanted = list(dict.fromkeys(keys))
    for path in paths:
        remaining = [key for key in wanted if key not in found]
        if not remaining:
            break
        try:
            with closing(_read_only_connection(path)) as conn:
                sql = _ARTICLE_SQL if _has_import_order(conn) else _ARTICLE_SQL_LEGACY
                for key in remaining:
                    row = conn.execute(sql, (key,)).fetchone()
                    if row is None:
                        continue
                    if len(row) == 8:
                        title, journal, year, doi, abstract, order, authors, kind = row
                    else:  # 旧库无 import_order：保持稳定排序（按 zotero_key）
                        title, journal, year, doi, abstract, authors, kind = row
                        order = None
                    entry = {
                        "title": _text(title),
                        "journal": _text(journal),
                        "year": _year(year),
                        "doi": _text(doi),
                        "abstract": _text(abstract),
                        "order": _year(order),
                    }
                    if list_detail_on():
                        entry["authors"] = _text(authors)
                        entry["item_type"] = _text(kind)
                    found[key] = entry
        except (sqlite3.Error, OSError):
            if catalog_read is not None:
                catalog_read["complete"] = False
            continue
    return found


def _load_fulltext_keys(db_path: StrPath | None) -> set[str]:
    """stage2 阅读卡「连全文」：裁决者库里有 fulltexts 行且 PDF 仍存在才算可用。

    只读当前裁决者的个人库，与既有 ``GET /fulltext/{key}``（默认 ``screener``
    = 当前用户）的可见范围一致，避免队列标记「可用」但点开 404。

    2.1.5 收尾清债 C3：包含性校验与该端点同口径（终审 #39 r3 收窄后其
    合法根 = **仅任务目录**）。``fulltexts.path`` 是库内数据（自造/恶意
    导入行可控），只查 ``is_file`` 会把任务目录外的任意存在文件标成
    「可用」（点开即 404，且向队列观察者泄露任意路径存在性）。合法根取
    筛选员库所在目录——API 层传入的 ``fulltext_db`` 即 ``info.dir/<slug>.db``
    （custom_backend/arbitration_session_api.py），父目录就是任务目录；
    与 task_package 导出侧 ``_fulltext_allowed_roots`` 同一判定。
    """
    if db_path is None:
        return set()
    path = Path(db_path)
    if not path.is_file():
        return set()
    task_root = path.parent.resolve()
    available: set[str] = set()
    try:
        with closing(_read_only_connection(path)) as conn:
            rows = conn.execute("SELECT zotero_key, path FROM fulltexts").fetchall()
    except (sqlite3.Error, OSError):
        return set()
    for key, pdf_path in rows:
        if pdf_path and resolve_fulltext_raw(str(pdf_path), path, task_root.parent.parent,
                                             allowed_roots=(task_root,)) is not None:
            available.add(str(key))
    return available


# ---------------------------------------------------------------------------
# 汇总（只聚合，不指向单篇个人）
# ---------------------------------------------------------------------------

def _aggregate_summary(merged: Any, names: list[str]) -> dict[str, Any]:
    """一致率与 κ 只留在汇总层；两两配对以匿名 ``pair_N`` 标签呈现。

    绝不输出 ``participation``（含姓名）或任何逐篇字段——队列载荷的先判
    后示约束同样适用于汇总。
    """
    summary = summarize_multi(merged)
    labels = {name: merged[f"decision_{name}"].fillna("").tolist() for name in names}
    pairs = pairwise_kappa(labels)
    light = light_kappa(labels)
    return {
        "n_articles": int(len(merged)),
        "n_agree": int(summary.n_agree),
        "n_conflict": int(summary.n_conflict),
        "agreement_rate": round(float(summary.agreement_rate), 4),
        "light_kappa": None if light is None else round(float(light), 4),
        "pairwise_kappa": [
            {
                "pair": f"pair_{index}",
                "kappa": round(float(result.kappa), 4),
                "n": int(result.n),
                "interpretation": result.interpretation,
            }
            for index, result in enumerate(pairs.values(), start=1)
        ],
    }


# ---------------------------------------------------------------------------
# 载荷
# ---------------------------------------------------------------------------

def _queue_items(rows: list[sqlite3.Row], stage: str) -> list[dict[str, Any]]:
    decorated: list[tuple[bool, int, str, dict[str, Any]]] = []
    for row in rows:
        meta = _json_loads(row["metadata_json"], {})
        if not isinstance(meta, dict):
            meta = {}
        item: dict[str, Any] = {
            "zotero_key": row["zotero_key"],
            "title": _text(meta.get("title")),
            "journal": _text(meta.get("journal")),
            "year": meta.get("year") if isinstance(meta.get("year"), int) else None,
            "doi": _text(meta.get("doi")),
            "abstract": _text(meta.get("abstract")),
            "status": "decided" if row["decision"] else "pending",
        }
        if stage == "stage2":
            item["fulltext_available"] = bool(meta.get("fulltext_available"))
        if list_detail_on():
            # 作者、类型是文献自己的题录；结论、时间和理由是这位裁决员本人的（本模块
            # 的队列行只按本人的会话取，筛选员的选择、理由、笔记、标签不在这里）。
            item["authors"] = _text(meta.get("authors"))
            item["item_type"] = _text(meta.get("item_type"))
            if row["decision"]:
                item["decision"] = str(row["decision"])
                item["decided_at"] = row["decided_at"]
                item["reason"] = _text(row["reason"])
        order = meta.get("order")
        missing_order = not isinstance(order, int)
        decorated.append((missing_order, order if isinstance(order, int) else 0,
                          row["zotero_key"], item))
    decorated.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in decorated]


def _session_payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    task, stage, actor = row["task_id"], row["stage"], row["arbitrator_id"]
    items = _queue_items(_decision_rows(conn, task, stage, actor), stage)
    decided = sum(1 for item in items if item["status"] == "decided")
    stored = _json_loads(row["summary_json"], {})
    if not isinstance(stored, dict):
        stored = {}
    summary = dict(stored)
    summary.update({
        "total": len(items),
        "decided": decided,
        "remaining": len(items) - decided,
    })
    return {
        "stage": stage,
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
        "snapshot_id": row["snapshot_id"],
        "summary": summary,
        "items": items,
    }


def _reveal_payload(row: sqlite3.Row) -> dict[str, Any]:
    votes = _json_loads(row["votes_json"], [])
    if not isinstance(votes, list):
        votes = []
    # 盲到底（包 E，2026-11-20 用户裁定）：裁决未决（无结论或未揭示）的
    # 条目，reveal 载荷层不携带任何筛选员排除理由——votes_json 里的票面
    # 理由只在条目已决/揭示后才随载荷外发。现有两处调用（decide 传入刚
    # 裁决行、reveal 有先判后示守卫）都只会送已决行，故已决路径逐字段
    # 原样；本剥离是传输层加固：即使未来新增调用方或守卫被放宽，未决
    # 条目也绝不外发理由。存储零变化——votes_json 原样保留在库里。
    if not (row["decision"] and row["revealed"]):
        votes = [
            {key: value for key, value in vote.items() if key != "reason"}
            if isinstance(vote, dict) else vote
            for vote in votes
        ]
    return {
        "zotero_key": row["zotero_key"],
        "decision": row["decision"],
        "reason": row["reason"],
        "decided_at": row["decided_at"],
        "screeners": votes,
    }


# ---------------------------------------------------------------------------
# 团队进度汇总（只读）
# ---------------------------------------------------------------------------

def session_progress(
    store_path: StrPath, task_id: str, *, in_workflow: bool = False,
) -> dict[str, dict[str, dict]]:
    """按裁决员汇总各阶段会话进度（只读聚合，绝不建库建表）。

    团队进度口径（2026-11-18 冻结裁定）：

    - ``total`` = 该裁决员该阶段最近一次会话的队列规模
      （``arbitration_decision`` 行数；completed 会话冻结数字、open 会话
      下次 open 时刷新，此处不做实时冲突集重算）；
    - ``completed`` = ``decision`` 非空的条数；
    - ``status`` / ``updated_at`` 来自 ``arbitration_session`` 行；从未
      开会话的裁决员不产生键（调用方按零值对象渲染）；
    - 只输出计数与会话状态，绝不输出队列条目、votes 或筛选员姓名；
    - 复用本模块 ``mode=ro`` 只读连接与表名字面量；库缺失、表不存在或
      任何读失败都返回空 ``dict``（缺表/缺库 = 零进度，绝不写入）。

    返回 ``{str(arbitrator_user_id): {"stage1": {...}, "stage2": {...}}}``，
    每个阶段为 ``{"completed": int, "total": int,
    "status": "open" | "completed" | None, "updated_at": str | None}``。

    开关 ``ARBITRATION_PAGE_LIST_DATA`` 打开、调用方又说明这是团队任务
    （``in_workflow``）时，每个阶段多一个 ``not_in_effect``：这位裁决员在
    这一阶段**已归档**、但团队流程里还没有同一结论的生效见证、而且**现在
    仍是冲突**的条数，和裁决页页脚「暂未生效」同一个口径（没归档的不算，
    成员后来投成一致的也不算）。个人任务没有这个键，原有的数不变。归档
    记录解析过的结果按裁决员记住（开关 ``ARBITRATION_ARCHIVE_ROWS_
    REMEMBERED``，见 :func:`_archived_adjudicated_keys`），这位裁决员的归
    档记录多了一条、或最新那条的内容变了，才重新解析。
    """
    path = Path(store_path)
    if not path.is_file():
        return {}
    not_in_effect: dict[tuple[str, str], int] = {}
    counted = False
    try:
        with closing(_read_only_connection(path)) as conn:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name IN ('arbitration_session', 'arbitration_decision')",
            ).fetchall()
            if len(tables) != 2:
                return {}
            sessions = conn.execute(
                "SELECT stage, arbitrator_id, status, updated_at"
                " FROM arbitration_session WHERE task_id=?",
                (task_id,),
            ).fetchall()
            decisions = conn.execute(
                "SELECT stage, arbitrator_id, COUNT(*),"
                " SUM(CASE WHEN decision IS NOT NULL THEN 1 ELSE 0 END)"
                " FROM arbitration_decision WHERE task_id=?"
                " GROUP BY stage, arbitrator_id",
                (task_id,),
            ).fetchall()
            if in_workflow and list_detail_on():
                try:
                    not_in_effect = _not_in_effect_on(conn, path, task_id)
                    counted = True
                except (sqlite3.Error, OSError, ValueError):
                    counted = False  # 这个数读不出来就不给，原有的数照常
    except FileNotFoundError:
        return {}
    except (sqlite3.Error, OSError):
        return {}
    progress: dict[str, dict[str, dict]] = {}
    for stage, actor, total, completed in decisions:
        progress.setdefault(str(actor), {})[str(stage)] = {
            "completed": int(completed or 0),
            "total": int(total or 0),
            "status": None,
            "updated_at": None,
        }
    for stage, actor, status, updated_at in sessions:
        item = progress.setdefault(str(actor), {}).setdefault(
            str(stage),
            {"completed": 0, "total": 0, "status": None, "updated_at": None})
        item["status"] = status
        item["updated_at"] = updated_at
    for stages in progress.values():
        for stage_name in STAGES:
            if stage_name not in stages:
                stages[stage_name] = {
                    "completed": 0,
                    "total": 0,
                    "status": None,
                    "updated_at": None,
                }
    if counted:
        for actor, stages in progress.items():
            for stage_name, item in stages.items():
                item["not_in_effect"] = not_in_effect.get((actor, stage_name), 0)
    return progress


def _team_instance_on(conn: sqlite3.Connection) -> str:
    """协作库里登记的团队流程实例；没登记（或表还没建）返回空串，不抛错。"""
    try:
        row = conn.execute(
            "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0]) if row is not None else ""


#: 这位裁决员在本任务里裁决过的条目（阶段、裁决员、条目键、本人的结论）。
_DECIDED_ROWS_SQL = (
    "SELECT stage, arbitrator_id, zotero_key, decision FROM arbitration_decision "
    "WHERE task_id=? AND decision IS NOT NULL"
)

#: 团队流程里的生效见证：裁决类（adjudicated）的封存记录，口径与接口层读生效条目
#: （``_sealed_items_ro``）相同。
_EFFECTIVE_SEALS_SQL = (
    "SELECT stage, item_key, final_decision FROM main.team_terminal_seals "
    "WHERE task_instance_id=? AND kind='adjudicated'"
)

#: 归档记录解析过的结果（``_archived_adjudicated_keys``）：每位裁决员每个阶段归档
#: 记录里「已裁决」的条目键。团队进度每 15 秒读一次，大任务的记录每次都重新
#: 解析很贵。键 = 协作库、阶段、裁决员，加上这位裁决员在这一阶段记录表的条数、
#: 最大编号和最新那条记录的内容指纹：记录表只增不改（触发器禁止 UPDATE/DELETE），
#: 这三个数不变，记录就没变——有人绕过触发器手工改了最新那条记录的内容，指纹
#: 变了，下一次就会重新数。不看库文件的修改时间：同一个库里别的写入（回执、
#: 生效见证）会让它变，而记录其实没变。开关 ``ARBITRATION_ARCHIVE_ROWS_
#: REMEMBERED`` 关掉时不用。
_ARCHIVED_ROWS: dict[tuple[str, str, str, int, int, str], frozenset[str]] = {}
_ARCHIVED_ROWS_LOCK = threading.Lock()
_ARCHIVED_ROWS_LIMIT = 512
_RECORD_COUNTS_SQL = (
    "SELECT COUNT(*), COALESCE(MAX(id), 0),"
    " (SELECT records_json FROM screening_arbitrations"
    " WHERE stage=? AND arbitrator_id=? ORDER BY id DESC LIMIT 1)"
    " FROM screening_arbitrations WHERE stage=? AND arbitrator_id=?"
)


def _adjudicated_keys(path: Path, stage: str, actor: str) -> frozenset[str]:
    """这位裁决员在这一阶段的归档记录里「已裁决」的条目键（与页脚同一个读法）。"""
    rows = decision_arbitration_rows(path, stage, arbitrator_id=actor)
    return frozenset(key for key, row in rows.items()
                     if row.get("arbitration_status") == "adjudicated")


def _archived_adjudicated_keys(conn: sqlite3.Connection, path: Path,
                               stage: str, actor: str) -> frozenset[str]:
    """同上；开关打开时按记录表的条数和最大编号记住解析过的结果。

    记录表里有记录、却一条都没读出来，不作数（可能只是这一下没读到），不记；
    记住了的话这个数会一直错到下一次归档。
    """
    if not runtime_switches.ARBITRATION_ARCHIVE_ROWS_REMEMBERED:
        return _adjudicated_keys(path, stage, actor)
    try:
        count, newest, payload = conn.execute(
            _RECORD_COUNTS_SQL, (stage, actor, stage, actor)).fetchone()
    except sqlite3.Error:
        return _adjudicated_keys(path, stage, actor)  # 记录表还没建：没有可记的
    digest = ""
    if isinstance(payload, (bytes, str)):
        raw = payload.encode("utf-8") if isinstance(payload, str) else payload
        digest = hashlib.sha256(raw).hexdigest()
    key = (str(path), stage, actor, int(count), int(newest), digest)
    with _ARCHIVED_ROWS_LOCK:
        remembered = _ARCHIVED_ROWS.get(key)
    if remembered is not None:
        return remembered
    keys = _adjudicated_keys(path, stage, actor)
    if keys or not count:
        with _ARCHIVED_ROWS_LOCK:
            if key not in _ARCHIVED_ROWS and len(_ARCHIVED_ROWS) >= _ARCHIVED_ROWS_LIMIT:
                del _ARCHIVED_ROWS[next(iter(_ARCHIVED_ROWS))]  # 记得最久的先忘
            _ARCHIVED_ROWS[key] = keys
    return keys


#: 「现在仍是冲突」的按票窄读（:func:`_still_conflict_keys`）：只读「已归档、
#: 还没生效」的那几条，按文献键读票，不把整个阶段的合并冲突表重算一遍。
#: 占位符个数写死（一块 500 个 ``?``，键不足一块时用空键补齐，多出来的空键
#: 匹配不到任何行），SQL 保持模块铁律的字面量形态。顺带读票账本
#: （``team_vote_revisions``）的版本号，账本没装的库退回票面文本当版本；
#: 判定结果按这些版本记住（键 = 阶段、条目、各库版本），票没变就不重查。
#: 成员库暂时读不出（锁忙、IO、缺表）、包数不在 2–9 或票面非法（装载器/
#: 合并器会拒绝）时，按页脚同口径宁多勿漏：全都算仍是冲突。
_CONFLICT_VERDICTS: dict[tuple, bool] = {}
_CONFLICT_VERDICTS_LOCK = threading.Lock()
_CONFLICT_VERDICTS_LIMIT = 4096
_KEYED_VOTES_CHUNK = 500
_KEYED_VOTES_SQL = {
    "stage1": (
        "SELECT d.zotero_key, d.decision, r.revision"
        " FROM decisions d LEFT JOIN team_vote_revisions r"
        " ON r.stage=? AND r.item_key=d.zotero_key"
        " WHERE d.zotero_key IN ("
        "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ")"),
    "stage2": (
        "SELECT d.zotero_key, d.decision, r.revision"
        " FROM stage2_decisions d LEFT JOIN team_vote_revisions r"
        " ON r.stage=? AND r.item_key=d.zotero_key"
        " WHERE d.zotero_key IN ("
        "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ")"),
}

_KEYED_DECISIONS_SQL = {
    "stage1": (
        "SELECT zotero_key, decision FROM decisions"
        " WHERE zotero_key IN ("
        "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ")"),
    "stage2": (
        "SELECT zotero_key, decision FROM stage2_decisions"
        " WHERE zotero_key IN ("
        "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ",?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        ")"),
}

_STAGE_HAS_ROWS_SQL = {
    "stage1": "SELECT EXISTS(SELECT 1 FROM decisions)",
    "stage2": "SELECT EXISTS(SELECT 1 FROM stage2_decisions)",
}


def _member_libraries(store_dir: Path) -> list[Path]:
    """任务目录下现存的筛选员库（与 ``TaskInfo.db_files`` 同一清单，只读）。"""
    if not store_dir.is_dir():
        return []
    return sorted(
        (path for path in store_dir.glob("*.db")
         if path.is_file() and path.name != "collaboration.db"),
        key=lambda path: (path.name.casefold(), str(path)))


def _vote_text(value) -> str:
    """票面文本按合并表同款规范化：转文本、去首尾、小写；非文本当空票。"""
    return value.strip().lower() if isinstance(value, str) else ""


def _read_member_votes(conn: sqlite3.Connection, stage: str,
                       keys: list[str]) -> dict[str, tuple]:
    """这位成员在这几条文献上的票面与版本：``{键: (版本, 票面)}``。

    版本取票账本（``team_vote_revisions``）的 revision；账本没装的库退回
    票面文本本身当版本。键不足一块时用空键补齐占位符；返回值只保留请求
    过的键。暂时读不出（锁忙 / IO / 缺表）抛 :class:`sqlite3.OperationalError`
    由调用方按「宁多勿漏」处理。
    """
    wanted = set(keys)
    rows: dict[str, tuple] = {}
    for begin in range(0, len(keys), _KEYED_VOTES_CHUNK):
        chunk = keys[begin:begin + _KEYED_VOTES_CHUNK]
        padded = chunk + [""] * (_KEYED_VOTES_CHUNK - len(chunk))
        try:
            fetched = conn.execute(
                _KEYED_VOTES_SQL[stage], [stage] + padded).fetchall()
            with_revision = True
        except sqlite3.OperationalError as exc:
            if "team_vote_revisions" not in str(exc).lower():
                raise
            # 账本没装：退回只读票面（两列），版本用票面文本本身。
            fetched = conn.execute(
                _KEYED_DECISIONS_SQL[stage], padded).fetchall()
            with_revision = False
        for row in fetched:
            key = str(row[0])
            if key in wanted:
                if with_revision:
                    decision, revision = row[1], row[2]
                else:
                    decision, revision = row[1], None
                if revision is not None:
                    version = int(revision)
                else:
                    version = "text:" + (decision if isinstance(decision, str) else "")
                rows[key] = (version, decision)
    return rows


def _conflict_verdict(votes: tuple) -> bool:
    """同一文献各位成员的票面是否仍是冲突（与合并表 ``status`` 同判定）。

    ``votes`` 是 ``((库名, 版本, 规范化票面), …)``：至少两位成员有非空票面、
    且非空票面不全相同才算冲突（``merge_decisions_multi`` 的
    ``n_screened>=2 且 n_distinct>1``；不足两位有票是 incomplete，不是冲突）。
    """
    decisions = {decision for _, _, decision in votes if decision}
    return len(decisions) >= 2


def _still_conflict_keys(store_dir: Path,
                         wanted: Mapping[str, set]) -> dict[str, set] | None:
    """``wanted`` 里每个阶段「现在仍是冲突」的条目；读不出时 ``None``（全算）。

    只查 ``wanted`` 的那几条（按文献键读票，不重算整个阶段的合并冲突表）：
    每位成员库每阶段一条存在性探针（该库在这个阶段有没有票——装载器口径下
    的「包」），再按块读这些键的票面与版本。包数不在 2–9（装载器会拒绝合
    并）、票面有非法值（合并会拒绝）、或任一成员库暂时读不出时返回 ``None``，
    调用方把「已归档、还没生效」的条目全算上，和页脚读不出成员库时的做法
    一致。库永久损坏按「该库没有决策」跳过（装载器同口径）。
    """
    stages = [stage for stage in wanted if stage in _KEYED_VOTES_SQL]
    if len(stages) != len(wanted):
        return None
    votes: dict[tuple[str, str], list] = {}
    for stage in stages:
        keys = sorted(wanted[stage])
        packages = 0
        for library in _member_libraries(store_dir):
            try:
                conn = _read_only_connection(library)
            except (sqlite3.Error, OSError):
                return None  # 库暂时读不出：宁多勿漏
            try:
                with closing(conn):
                    if conn.execute(_STAGE_HAS_ROWS_SQL[stage]).fetchone()[0]:
                        packages += 1
                        found = _read_member_votes(conn, stage, keys)
                    else:
                        found = {}
            except sqlite3.OperationalError:
                return None  # 锁忙 / IO / 缺表：宁多勿漏
            except sqlite3.DatabaseError:
                continue  # 永久损坏：该库没有决策（与装载器同口径）
            for key, (version, decision) in found.items():
                text = _vote_text(decision)
                if text and text not in DECISIONS:
                    return None  # 合并器会拒绝的票面：宁多勿漏
                votes.setdefault((stage, key), []).append(
                    (library.stem, version, text))
        if not 2 <= packages <= 9:
            return None
    still: dict[str, set] = {}
    with _CONFLICT_VERDICTS_LOCK:
        for (stage, key), entries in votes.items():
            fingerprint = tuple(sorted(entries))
            verdict = _CONFLICT_VERDICTS.get((stage, key, fingerprint))
            if verdict is None:
                verdict = _conflict_verdict(fingerprint)
                if len(_CONFLICT_VERDICTS) >= _CONFLICT_VERDICTS_LIMIT:
                    del _CONFLICT_VERDICTS[next(iter(_CONFLICT_VERDICTS))]
                _CONFLICT_VERDICTS[(stage, key, fingerprint)] = verdict
            if verdict:
                still.setdefault(stage, set()).add(key)
    return still


def _not_in_effect_on(conn: sqlite3.Connection, path: Path,
                      task: str) -> dict[tuple[str, str], int]:
    """每个裁决员每个阶段「已归档、但还没生效」的条数。

    和裁决页页脚的「暂未生效」同一个口径（``seal_archived_items``）：这位裁决员
    裁决过、在归档记录里是「已裁决」（adjudicated）的条目，团队流程里还没有
    同一结论的生效见证，而且**现在仍是冲突**——成员后来投成一致的条目不再
    需要裁决，两边都不算。没归档的不算。「仍是冲突」只对那几条已归档还没
    生效的条目按文献键读票查（:func:`_still_conflict_keys`，结果按票版本
    记住）；成员库读不出时宁多勿漏：已归档还没生效的都算上（页脚同口径）。

    任务没登记团队流程、协作库里还没有生效见证表（或读不出来）时，已归档的
    都算还没生效。
    """
    decided: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for stage, actor, key, decision in conn.execute(_DECIDED_ROWS_SQL, (task,)).fetchall():
        decided.setdefault((str(stage), str(actor)), []).append((str(key), str(decision)))
    if not decided:
        return {}
    effective: dict[tuple[str, str], str] = {}
    instance = _team_instance_on(conn)
    if instance:
        try:
            effective = {(str(stage), str(key)): str(final)
                         for stage, key, final in conn.execute(
                             _EFFECTIVE_SEALS_SQL, (instance,)).fetchall()}
        except sqlite3.Error:
            effective = {}
    candidates: dict[tuple[str, str], list[tuple[str, str]]] = {}
    wanted: dict[str, set] = {}
    for (stage, actor), entries in decided.items():
        archived = _archived_adjudicated_keys(conn, path, stage, actor)
        keep = [(key, decision) for key, decision in entries
                if key in archived
                and effective.get((stage, key)) != decision]
        if keep:
            candidates[(stage, actor)] = keep
            wanted.setdefault(stage, set()).update(key for key, _ in keep)
    if not candidates:
        return {}
    still = _still_conflict_keys(path.parent, wanted)
    counts: dict[tuple[str, str], int] = {}
    for (stage, actor), keep in candidates.items():
        count = sum(1 for key, _ in keep
                    if still is None or key in still.get(stage, ()))
        if count:
            counts[(actor, stage)] = count
    return counts


# ---------------------------------------------------------------------------
# open
# ---------------------------------------------------------------------------

def _conflict_items(merged: Any, names: list[str]) -> list[tuple[str, list[dict[str, Any]]]]:
    """把合并表的 conflict 行转成 (key, votes) 列表（按合并表确定性顺序）。"""
    entries: list[tuple[str, list[dict[str, Any]]]] = []
    for _, row in merged.iterrows():
        if row["status"] != "conflict":
            continue
        key = str(row["zotero_key"])
        votes = [
            {
                "name": name,
                "decision": _text(row.get(f"decision_{name}")),
                "reason": _text(row.get(f"exclusion_reason_{name}")),
            }
            for name in names
        ]
        entries.append((key, votes))
    return entries


def votes_changed(before: Any, after: Any) -> bool:
    """同一冲突条目的两份票面（:func:`_conflict_items` 的形状）是否变了。

    只看两份票面里都有票的筛选员——后来才加入、后来才投票的成员不算变化
    （原有成员的票没变，裁决员又是盲裁决）。结论或排除理由不同，或某位有
    票的筛选员在新票面里没了票，都算变化。
    """
    def with_votes(votes: Any) -> dict[str, Mapping[str, Any]]:
        return {
            _text(vote.get("name")): vote
            for vote in (votes if isinstance(votes, list) else [])
            if isinstance(vote, Mapping) and vote.get("name") and _text(vote.get("decision"))
        }

    old, new = with_votes(before), with_votes(after)
    for name, vote in old.items():
        current = new.get(name)
        if current is None:
            return True
        if (_text(vote.get("decision")) != _text(current.get("decision"))
                or _text(vote.get("reason")) != _text(current.get("reason"))):
            return True
    return False


def _requeued_keys(keys: Iterable[str], rows: Mapping[str, sqlite3.Row],
                   live_votes: Mapping[str, Any], sealed: Mapping[str, Any]) -> list[str]:
    """队列里“已裁决、但票面在裁决之后变了”的条目（已生效的条目不重排）。"""
    return [key for key in keys
            if key not in sealed and (row := rows.get(key)) is not None and row["decision"]
            and votes_changed(_json_loads(row["votes_json"], []), live_votes.get(key, []))]


def _keys_without_list_detail(rows: Mapping[str, sqlite3.Row]) -> list[str]:
    """开关打开时，还没记列表数据版本的条目。

    开关打开之前（或关着时）写下的行，以及写的那次目录没读全的行。开关
    关着时没有这样的条目。
    """
    if not list_detail_on():
        return []
    keys: list[str] = []
    for key, row in rows.items():
        meta = _json_loads(row["metadata_json"], {})
        if not isinstance(meta, dict) or meta.get(LIST_DATA_KEY) != LIST_DATA_VERSION:
            keys.append(key)
    return keys


def _backfill_list_detail(conn: sqlite3.Connection, db_files: Iterable[StrPath],
                          catalog_db: StrPath | None, task: str, stage: str,
                          actor: str, rows: Mapping[str, sqlite3.Row]) -> None:
    """给冻结返回的会话补作者、类型，别的一概不动。

    已归档的会话原样返回（:func:`open_session`），所以补这两列不能走完整的
    打开流程：那条路按现在的冲突集重建队列，归档后不再是冲突的条目会连同
    它的裁决行一起删掉。这里只读文献目录，按条改 ``metadata_json`` 这一个
    字段；裁决、理由、时间、揭示状态和会话行（状态、汇总、快照编号）都不
    碰，条目、顺序和汇总也就不变。

    目录这次没读全就什么都不写，版本号也不记，下次打开再补；目录读全了、
    只是确实没有这篇文献，才记下空值。两个请求同时打开同一份旧会话时，
    写入依次进行，内容相同。写不进去也照原样返回，下次再补。
    """
    if not _keys_without_list_detail(rows):
        return
    catalog_read: dict[str, bool] = {}
    metadata = _load_article_metadata(
        db_files, catalog_db, list(rows), catalog_read=catalog_read)
    if not catalog_read.get("complete"):
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
        session = _session_row(conn, task, stage, actor)
        if session is None or session["status"] != SESSION_COMPLETED:
            # 另一个请求刚让会话重新打开了：那次完整打开会自己把条目写全。
            conn.rollback()
            return
        # 事务内重读：并发下别的请求可能刚补过，或者刚改过条目。
        for row in _decision_rows(conn, task, stage, actor):
            meta = _json_loads(row["metadata_json"], {})
            if not isinstance(meta, dict):
                meta = {}
            if meta.get(LIST_DATA_KEY) == LIST_DATA_VERSION:
                continue
            found = metadata.get(str(row["zotero_key"])) or {}
            meta["authors"] = _text(found.get("authors"))
            meta["item_type"] = _text(found.get("item_type"))
            meta[LIST_DATA_KEY] = LIST_DATA_VERSION
            conn.execute(
                "UPDATE arbitration_decision SET metadata_json=? "
                "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                (_canonical_json(meta), task, stage, actor, row["zotero_key"]),
            )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()


def conflict_keys(db_files: Iterable[StrPath], stage: str) -> set[str]:
    """当前仍是冲突的条目（与 :func:`open_session` 同一加载器和合并器；只读）。"""
    stage_name = _stage(stage)
    named = load_screener_decision_packages(db_files, stage=stage_name)
    merged = merge_decision_packages(named)
    return {key for key, _ in _conflict_items(merged, list(named))}


def decided_items(store_path: StrPath, *, task_id: str, stage: str,
                  arbitrator_id: str | int) -> dict[str, dict[str, Any]]:
    """本裁决员在该阶段已裁决的条目：结论、理由与裁决时看到的票面（只读）。"""
    task, stage_name, actor = _task_id(task_id), _stage(stage), _actor(arbitrator_id)
    path = Path(store_path)
    if not path.is_file():
        return {}
    with closing(_read_only_connection(path)) as conn:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT zotero_key, decision, reason, votes_json FROM arbitration_decision "
                "WHERE task_id=? AND stage=? AND arbitrator_id=? AND decision IS NOT NULL "
                "ORDER BY zotero_key",
                (task, stage_name, actor),
            ).fetchall()
        except sqlite3.OperationalError:
            return {}  # 表未建＝尚无裁决
        except sqlite3.Error as exc:
            raise ArbitrationStoreUnavailable("仲裁裁决读取失败。") from exc
    return {
        str(row["zotero_key"]): {
            "decision": str(row["decision"]),
            "reason": _text(row["reason"]),
            "votes": _json_loads(row["votes_json"], []),
        }
        for row in rows
    }


def open_session(
    store_path: StrPath,
    *,
    task_id: str,
    stage: str,
    db_files: Iterable[StrPath],
    arbitrator_id: str | int,
    catalog_db: StrPath | None = None,
    fulltext_db: StrPath | None = None,
    sealed_items: Mapping[str, Mapping[str, Any]] | None = None,
    open_result: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """建立（或恢复）逐条裁决会话并返回队列；重复调用不丢已裁决进度。

    冲突集每次都由 :func:`load_screener_decision_packages` +
    :func:`merge_decision_packages` 从任务目录现取（服务器模式全员决策，
    503 锁忙口径与双盲守卫由 API 层在调用前执行）。已完成会话在冲突集里
    没有会话之外的条目时冻结返回，不改动任何既有裁决；出现了新冲突
    （例如归档后队长又开放了新的来源）则重新打开——既有裁决与理由原样
    保留，新冲突以待裁决入队，下次 :func:`finish` 归档成新的完整记录。

    ``sealed_items`` 是 ``{zotero_key: {"decision", "reason"}}``：本阶段已在
    团队流程里生效（已有完成见证）的条目，由 API 层查得后传入，个人任务
    不传。已被别人生效的条目不进本裁决员的队列，本会话里与之不同的旧裁决
    一并清掉；本裁决员自己裁决并已生效的条目留在队列里（API 层据此标
    ``finalized``）。

    票面核对：已裁决条目当前的票与它上次打开时看到的不同
    （:func:`votes_changed`），该条回到待裁决并刷新票面。已归档的会话
    因此也会重新打开。

    ``open_result`` 只给调用方标记原样返回的进行中会话，不进入响应。
    """
    if open_result is not None:
        open_result["unchanged"] = False
    task = _task_id(task_id)
    stage = _stage(stage)
    actor = _actor(arbitrator_id)
    sealed = dict(sealed_items or {})
    path = Path(store_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ArbitrationStoreUnavailable("仲裁会话存储目录不可写。") from exc

    # 冲突集重建：每次都现取，已归档会话也不例外（否则归档后新出现的冲突
    # 进不了队列）。锁忙/IO 故障按 503 上抛，绝不落成缺员冲突集。
    named = load_screener_decision_packages(db_files, stage=stage)
    merged = merge_decision_packages(named)
    names = list(named)
    entries = _conflict_items(merged, names)
    live_votes = {key: votes for key, votes in entries}

    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        existing = _session_row(conn, task, stage, actor)
        stored = ({row["zotero_key"]: row
                   for row in _decision_rows(conn, task, stage, actor)}
                  if existing is not None else {})
        own = {key: row for key, row in stored.items() if row["decision"]}
        # 队列 = 尚未生效的冲突 + 本裁决员自己裁决并已生效的条目。
        keys = [
            key for key, _ in entries
            if key not in sealed
            or (key in own and _text(own[key]["decision"]) == _text(sealed[key].get("decision")))
        ]
        if existing is not None and existing["status"] == SESSION_COMPLETED:
            # 归档后只是冲突变少（有的条目不再是冲突）不算新情况，照旧冻结。
            # 要重新打开或清理的只有：尚未生效的新冲突、票面变过的裁决，以及
            # 已被别的裁决员生效的旧结论（清出队列）。
            taken_by_others = {key for key in stored if key in sealed and key not in keys}
            if (not set(keys) - set(own) and not taken_by_others
                    and not _requeued_keys(keys, stored, live_votes, sealed)):
                # 开关打开时，开关关着时归档的会话在这里补上作者、类型；不重新
                # 打开，归档后的条目、裁决和汇总都不变。
                _backfill_list_detail(conn, db_files, catalog_db, task, stage, actor, stored)
                return _session_payload(conn, _session_row(conn, task, stage, actor) or existing)

    catalog_read: dict[str, bool] = {}
    metadata = _load_article_metadata(db_files, catalog_db, keys, catalog_read=catalog_read)
    # 作者、类型连同版本号一起记，归档后才知道这条补过了；目录这次没读全
    # 的不记（查到的空值不是定论），以后再补。
    list_data = list_detail_on() and catalog_read.get("complete", False)
    fulltext = _load_fulltext_keys(fulltext_db) if stage == "stage2" else set()
    summary = _aggregate_summary(merged, names)
    now = _now()

    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        try:
            conn.execute("BEGIN IMMEDIATE")
            current = _session_row(conn, task, stage, actor)
            stored = {row["zotero_key"]: row
                      for row in _decision_rows(conn, task, stage, actor)}
            current_keys = set(keys)
            requeued = set(_requeued_keys(keys, stored, live_votes, sealed))
            summary_json = _canonical_json(summary)

            # 比对和落库用同一套编码。票面、题录或顺序变了，哪怕队列长度不变也要写。
            def queue_values(key, votes):
                meta = dict(metadata.get(key) or {})
                meta["fulltext_available"] = key in fulltext
                if list_data:
                    # 目录里找不到的文献也记下这两列（留空）：目录是读全了的。
                    meta.setdefault("authors", "")
                    meta.setdefault("item_type", "")
                    meta[LIST_DATA_KEY] = LIST_DATA_VERSION
                return _canonical_json(meta), _canonical_json(votes)

            if (runtime_switches.ARBITRATION_OPEN_UNCHANGED
                    and current is not None and current["status"] == SESSION_OPEN
                    and current["summary_json"] == summary_json and not requeued
                    and current_keys == stored.keys()
                    and all((stored[key]["metadata_json"], stored[key]["votes_json"])
                            == queue_values(key, live_votes[key]) for key in keys)):
                payload = _session_payload(conn, current)
                conn.rollback()
                if open_result is not None:
                    open_result["unchanged"] = True
                return payload

            for key, row in stored.items():
                if key not in current_keys:
                    conn.execute(
                        "DELETE FROM arbitration_decision "
                        "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                        (task, stage, actor, key),
                    )
            decided_keys = {key for key, row in stored.items()
                            if row["decision"] and key in current_keys}
            if current is None:
                conn.execute(
                    "INSERT INTO arbitration_session "
                    "(task_id,stage,arbitrator_id,status,summary_json,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (task, stage, actor, SESSION_OPEN, summary_json, now, now),
                )
            elif current["status"] == SESSION_OPEN:
                conn.execute(
                    "UPDATE arbitration_session SET summary_json=?, updated_at=? "
                    "WHERE task_id=? AND stage=? AND arbitrator_id=?",
                    (summary_json, now, task, stage, actor),
                )
            elif (set(keys) - decided_keys) - set(sealed) or requeued:
                # 已归档会话出现了尚未生效的新冲突，或有已裁决条目因票面变化
                # 回到待裁决：回到进行中。按事务内的队列复核一次，并发下刚被
                # 另一请求归档的会话不会被误重开。
                conn.execute(
                    "UPDATE arbitration_session SET status=?, summary_json=?, "
                    "snapshot_id=NULL, completed_at=NULL, updated_at=? "
                    "WHERE task_id=? AND stage=? AND arbitrator_id=?",
                    (SESSION_OPEN, summary_json, now, task, stage, actor),
                )

            # 按当前冲突集重建队列：既有裁决（decision 非空）与理由原样保留，
            # 只刷新元数据/投票快照；不在队列中的旧条目清理（阶段已暂停，
            # 正常不会发生；若发生，该条已不是冲突或已被别人生效，留着只会
            # 污染进度）。票面变过的已裁决条目回到待裁决。
            for key, votes in entries:
                if key not in current_keys:
                    continue
                metadata_json, votes_json = queue_values(key, votes)
                conn.execute(
                    "INSERT INTO arbitration_decision "
                    "(task_id,stage,arbitrator_id,zotero_key,metadata_json,votes_json) "
                    "VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(task_id,stage,arbitrator_id,zotero_key) DO UPDATE SET "
                    "metadata_json=excluded.metadata_json, votes_json=excluded.votes_json",
                    (task, stage, actor, key, metadata_json, votes_json),
                )
                if key in requeued:
                    conn.execute(
                        "UPDATE arbitration_decision "
                        "SET decision=NULL, reason='', decided_at=NULL, revealed=0 "
                        "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                        (task, stage, actor, key),
                    )
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise ArbitrationStoreUnavailable("仲裁会话写入失败。") from exc
        except Exception:
            conn.rollback()
            raise

        row = _session_row(conn, task, stage, actor)
        assert row is not None  # 事务内必定已插入
        return _session_payload(conn, row)


# ---------------------------------------------------------------------------
# decide / reveal
# ---------------------------------------------------------------------------

class PersonalDraftChanged(ArbitrationSessionRejected):
    code = "arbitration_personal_changed"


def personal_entries(store_path: StrPath, *, task_id: str, stage: str,
                     arbitrator_id: str | int) -> dict[str, dict]:
    """Private working notes are never part of a queue, reveal or archive."""
    with closing(_read_only_connection(Path(store_path))) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='arbitration_personal'").fetchone():
            return {}
        rows = conn.execute(
            "SELECT p.zotero_key,p.choice,p.reason,p.evidence,p.note,p.version "
            "FROM arbitration_personal p JOIN arbitration_decision d "
            "USING(task_id, stage, arbitrator_id, zotero_key) "
            "WHERE p.task_id=? AND p.stage=? AND p.arbitrator_id=?",
            (_task_id(task_id), _stage(stage), _actor(arbitrator_id)))
        return {key: dict(choice=choice, reason=reason, evidence=evidence,
                          note=note, version=version)
                for key, choice, reason, evidence, note, version in rows}


def _check_personal_version(conn: sqlite3.Connection, identity: tuple, expected: int):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS arbitration_personal ("
        "task_id TEXT NOT NULL,stage TEXT NOT NULL,arbitrator_id TEXT NOT NULL,"
        "zotero_key TEXT NOT NULL,choice TEXT NOT NULL,reason TEXT NOT NULL,"
        "evidence TEXT NOT NULL,note TEXT NOT NULL,version INTEGER NOT NULL,"
        "PRIMARY KEY(task_id,stage,arbitrator_id,zotero_key))")
    prior = conn.execute(
        "SELECT version FROM arbitration_personal WHERE task_id=? AND stage=? "
        "AND arbitrator_id=? AND zotero_key=?", identity).fetchone()
    if (prior[0] if prior else 0) != expected:
        raise PersonalDraftChanged("个人草稿已在其他窗口更新，请重新加载。")


def save_personal(store_path: StrPath, *, task_id: str, stage: str,
                  arbitrator_id: str | int, zotero_key: str, version: int,
                  choice: str, reason: str, evidence: str, note: str) -> dict:
    identity = (_task_id(task_id), _stage(stage), _actor(arbitrator_id), _key(zotero_key))
    with closing(_store_connection(Path(store_path))) as conn, conn:
        _ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            "SELECT 1 FROM arbitration_decision WHERE task_id=? AND stage=? "
            "AND arbitrator_id=? AND zotero_key=?", identity
        ).fetchone():
            raise ArbitrationSessionItemNotFound("该文献不在本次仲裁冲突集中。")
        _check_personal_version(conn, identity, version)
        conn.execute(
            "INSERT OR REPLACE INTO arbitration_personal "
            "(task_id,stage,arbitrator_id,zotero_key,choice,reason,evidence,note,version) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (*identity, choice, reason, evidence, note, version + 1))
        return {"version": version + 1}


def decide(
    store_path: StrPath,
    *,
    task_id: str,
    stage: str,
    arbitrator_id: str | int,
    zotero_key: str,
    decision: Any,
    reason: Any = "",
    item_only: bool = False,
    personal_version: int | None = None,
) -> dict[str, Any]:
    """裁决单条冲突（r18 两道闸先行），返回该条的 reveal 载荷。

    拒绝（maybe / 排除无理由）在写库前抛出，会话与条目保持原状；成功后才把
    ``revealed`` 置 1，此后 :func:`reveal` 才可返回筛选员原始决定。

    默认回整份会话（老页面拿它替换自己手里的那份）。``item_only`` 为真时
    不带队列：其余顶层字段照旧，``item`` 换成这一条更新后的样子（队列里
    的那一条），``reveal`` 不变。
    """
    task = _task_id(task_id)
    stage = _stage(stage)
    actor = _actor(arbitrator_id)
    key = _key(zotero_key)
    # r18 两道闸：与 CSV / server-save 汇总提交共用同一函数，拒绝文案与
    # error_code 逐字一致（复用，不重写）。
    normalized, rationale = validate_arbitration_decision(decision, reason, zotero_key=key)

    path = Path(store_path)
    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        try:
            conn.execute("BEGIN IMMEDIATE")
            session = _session_row(conn, task, stage, actor)
            if session is None:
                raise ArbitrationSessionNotOpen("仲裁会话尚未开始，请先加载冲突集。")
            if session["status"] == SESSION_COMPLETED:
                raise ArbitrationSessionCompleted("该仲裁会话已完成，不能继续裁决。")
            item = conn.execute(
                "SELECT * FROM arbitration_decision "
                "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                (task, stage, actor, key),
            ).fetchone()
            if item is None:
                raise ArbitrationSessionItemNotFound(
                    "该文献不在本次仲裁冲突集中。", params={"zotero_key": key})
            if personal_version is not None:
                identity = (task, stage, actor, key)
                _check_personal_version(conn, identity, personal_version)
                conn.execute(
                    "UPDATE arbitration_personal SET choice='',reason='',version=version+1 "
                    "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                    identity)
            now = _now()
            conn.execute(
                "UPDATE arbitration_decision SET decision=?, reason=?, decided_at=?, revealed=1 "
                "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                (normalized, rationale, now, task, stage, actor, key),
            )
            conn.execute(
                "UPDATE arbitration_session SET updated_at=? "
                "WHERE task_id=? AND stage=? AND arbitrator_id=?",
                (now, task, stage, actor),
            )
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise ArbitrationStoreUnavailable("仲裁裁决写入失败。") from exc
        except Exception:
            conn.rollback()
            raise

        session = _session_row(conn, task, stage, actor)
        decided_row = conn.execute(
            "SELECT * FROM arbitration_decision "
            "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
            (task, stage, actor, key),
        ).fetchone()
        payload = _session_payload(conn, session)  # type: ignore[arg-type]
        payload["item"] = {"zotero_key": key, "status": "decided"}
        payload["reveal"] = _reveal_payload(decided_row)  # type: ignore[arg-type]
        if item_only:
            payload["item"] = next(
                (entry for entry in payload["items"] if entry["zotero_key"] == key),
                payload["item"])
            payload.pop("items")
        return payload


def reveal(
    store_path: StrPath,
    *,
    task_id: str,
    stage: str,
    arbitrator_id: str | int,
    zotero_key: str,
) -> dict[str, Any]:
    """已裁决条目的 reveal 载荷；未裁决条目绝不返回任何筛选员决定。"""
    task = _task_id(task_id)
    stage = _stage(stage)
    actor = _actor(arbitrator_id)
    key = _key(zotero_key)

    path = Path(store_path)
    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        session = _session_row(conn, task, stage, actor)
        if session is None:
            raise ArbitrationSessionNotOpen("仲裁会话尚未开始，请先加载冲突集。")
        row = conn.execute(
            "SELECT * FROM arbitration_decision "
            "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
            (task, stage, actor, key),
        ).fetchone()
        if row is None:
            raise ArbitrationSessionItemNotFound(
                "该文献不在本次仲裁冲突集中。", params={"zotero_key": key})
        if not row["decision"] or not row["revealed"]:
            raise ArbitrationSessionRevealNotReady(
                "该文献尚未裁决，裁决后才能查看各筛选员的原始决定。",
                params={"zotero_key": key})
        return _reveal_payload(row)


# ---------------------------------------------------------------------------
# finish
# ---------------------------------------------------------------------------

def finish(
    store_path: StrPath,
    *,
    task_id: str,
    stage: str,
    db_files: Iterable[StrPath],
    arbitrator_id: str | int,
    sealed_items: Mapping[str, Mapping[str, Any]] | None = None,
    seal: Callable[[dict[str, tuple[str, str]]], Mapping[str, Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """全部冲突裁决后，把会话快照进既有 append-only 仲裁记录并置 completed。

    格式与 ``append_decision_arbitration`` 完全一致（含全员原始决策列）。
    未完成时抛 :class:`ArbitrationSessionIncomplete`（结构化 409，携带剩余
    条数），绝不落半成品记录。重复 finish 幂等返回同一条快照。

    票面核对：已裁决条目当前的票与它上次打开时看到的不同
    （:func:`votes_changed`），该条回到待裁决并抛
    :class:`ArbitrationSessionVotesChanged`（结构化 409），不写记录。

    ``sealed_items``（``{zotero_key: {"decision", "reason"}}``）是本阶段已在
    团队流程里生效的条目：视同已解决，记录里这些条目带生效结论。``seal``
    是 API 层的可选回调，在票面核对之后、写记录之前调用：入参是本会话
    已裁决的条目 ``{zotero_key: (decision, reason)}``，返回补签之后全部已
    生效条目的 ``{zotero_key: {"decision", "reason"}}``。个人任务两者都不传。
    """
    task = _task_id(task_id)
    stage = _stage(stage)
    actor = _actor(arbitrator_id)
    path = Path(store_path)
    sealed = dict(sealed_items or {})

    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        session = _session_row(conn, task, stage, actor)
        if session is None:
            raise ArbitrationSessionNotOpen("仲裁会话尚未开始，请先加载冲突集。")
        if session["status"] == SESSION_COMPLETED:
            return _completed_payload(conn, session, path)

    # 现取合并表：与 open 同一加载器/合并器，保证记录格式与 r12/r18 一致。
    named = load_screener_decision_packages(db_files, stage=stage)
    merged = merge_decision_packages(named)
    live_votes = {key: votes for key, votes in _conflict_items(merged, list(named))}
    conflict_keys = list(live_votes)

    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        try:
            conn.execute("BEGIN IMMEDIATE")
            session = _session_row(conn, task, stage, actor)
            if session is None:
                raise ArbitrationSessionNotOpen("仲裁会话尚未开始，请先加载冲突集。")
            if session["status"] == SESSION_COMPLETED:
                conn.rollback()
                return _completed_payload(conn, session, path)
            stored = {row["zotero_key"]: row
                      for row in _decision_rows(conn, task, stage, actor)}
            requeued = _requeued_keys(sorted(stored), stored, live_votes, sealed)
            for key in requeued:
                conn.execute(
                    "UPDATE arbitration_decision "
                    "SET decision=NULL, reason='', decided_at=NULL, revealed=0, votes_json=? "
                    "WHERE task_id=? AND stage=? AND arbitrator_id=? AND zotero_key=?",
                    (_canonical_json(live_votes.get(key, [])), task, stage, actor, key),
                )
            decided = {
                key: (str(row["decision"]), _text(row["reason"]))
                for key, row in stored.items()
                if row["decision"] and key not in requeued
            }
            missing = [key for key in conflict_keys if key not in decided and key not in sealed]
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise ArbitrationStoreUnavailable("仲裁会话写入失败。") from exc
        except Exception:
            conn.rollback()
            raise
    if requeued:
        raise ArbitrationSessionVotesChanged(
            "有 {n} 条冲突的筛选意见在裁决期间发生了变化，已重新排队，请重新裁决。",
            params={"n": len(requeued), "requeued": len(requeued),
                    "remaining": len(missing) + len(requeued)},
        )
    if missing:
        raise ArbitrationSessionIncomplete(
            f"仍有 {len(missing)} 条冲突未裁决，完成后才能生成仲裁记录。",
            params={"remaining": len(missing), "total": len(conflict_keys)},
        )

    if seal is not None:
        # 票面核对之后、写记录之前补签：完整记录最后写，编号最大的一份就是完整的。
        sealed = {**sealed, **dict(seal(dict(decided)) or {})}

    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        session = _session_row(conn, task, stage, actor)
        if session is None:
            raise ArbitrationSessionNotOpen("仲裁会话尚未开始，请先加载冲突集。")
        if session["status"] == SESSION_COMPLETED:
            return _completed_payload(conn, session, path)
        # 补签期间可能又有新的裁决：重读一遍，记录与会话里的裁决保持一致。
        decided = {
            row["zotero_key"]: (str(row["decision"]), _text(row["reason"]))
            for row in _decision_rows(conn, task, stage, actor)
            if row["decision"]
        }
    missing = [key for key in conflict_keys if key not in decided and key not in sealed]
    if missing:
        raise ArbitrationSessionIncomplete(
            f"仍有 {len(missing)} 条冲突未裁决，完成后才能生成仲裁记录。",
            params={"remaining": len(missing), "total": len(conflict_keys)},
        )
    resolutions = [
        {"zotero_key": key, "decision": decided[key][0], "rationale": decided[key][1]}
        if key in decided else
        {"zotero_key": key, "decision": _text(sealed[key].get("decision")),
         "rationale": _text(sealed[key].get("reason"))}
        for key in conflict_keys
    ]

    # append-only 记录（自带事务）：绝不与本模块的 BEGIN IMMEDIATE 嵌套。
    # 存储锁忙/IO 故障按 503 语义上抛（与筛选员库锁忙同口径），绝不把
    # 底层英文错误当 400 文案透出。
    try:
        record = append_decision_arbitration(
            path, stage=stage, merged=merged, resolutions=resolutions,
            arbitrator_id=actor,
        )
    except (sqlite3.Error, OSError) as exc:
        raise ArbitrationStoreUnavailable("仲裁记录写入失败，请稍后重试。") from exc

    now = _now()
    with closing(_store_connection(path)) as conn:
        _ensure_schema(conn)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "UPDATE arbitration_session SET status=?, completed_at=?, snapshot_id=?, updated_at=? "
                "WHERE task_id=? AND stage=? AND arbitrator_id=? AND status=?",
                (SESSION_COMPLETED, now, int(record["id"]), now, task, stage, actor,
                 SESSION_OPEN),
            )
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise ArbitrationStoreUnavailable("仲裁会话完成状态写入失败。") from exc
        except Exception:
            conn.rollback()
            raise
        session = _session_row(conn, task, stage, actor)
        if session is not None and cursor.rowcount == 0 and session["status"] == SESSION_COMPLETED:
            # 并发 finish：另一请求已把同一快照置完成；返回其记录（幂等）。
            return _completed_payload(conn, session, path)
        assert session is not None
        payload = _session_payload(conn, session)
        payload["record"] = record
        payload["already_completed"] = False
        return payload


def _completed_payload(conn: sqlite3.Connection, session: sqlite3.Row,
                       path: Path) -> dict[str, Any]:
    payload = _session_payload(conn, session)
    snapshot_id = session["snapshot_id"]
    record = get_decision_arbitration(path, int(snapshot_id)) if snapshot_id else None
    if record is None:
        raise ArbitrationSessionCompleted(
            "仲裁会话已完成，但快照记录不可读；请联系任务属主检查协作库。",
            params={"snapshot_id": snapshot_id})
    payload["record"] = record
    payload["already_completed"] = True
    return payload


# ===========================================================================
# P19　team 逐条仲裁分支（C10 合同；独立命名空间，generic 会话零迁移零改写）
# ===========================================================================
#
# 与 legacy 分支的关系（P19 需求 1）：
#
# - 新 team 分支使用独立表（``team_arbitration_session`` /
#   ``team_arbitration_decision``），绝不读写 legacy ``arbitration_session``
#   行；generic CSV/旧 bulk 暂停规则保留在 legacy 分支，不受本节影响；
# - 全部 ``*_on`` 接口遵 C02 借用连接契约：真 ``sqlite3.Connection``、
#   调用方已开启事务（P10 写窗的 collab 屏障事务）、不在本模块内
#   BEGIN/commit/rollback/close、不反向 import backend；
# - ``open_team_session_on``/``decide_team_item_on``/``finish_team_keys_on``
#   管理 session 行；``reveal_team_item_on`` 只读；
# - 每键版本（C10）＝ ``task_id/task_instance_id/stage/item_key/
#   actor_user_id + 该键输入 proof 摘要 + decision_revision + finished``
#   的 canonical SHA。proof 摘要绑定 task/instance/stage/round、required
#   UID 集合与每 UID 的 library/revision/完整意见摘要——B 键票变只改 B 键
#   摘要（不废 A）；A 键未完成输入变化使 A 的准备中结论 stale（409
#   refresh_required）；已 finished 键的 proof 冻结在该键 decision 行，
#   已有 F1 永不因此作废；
# - 缺/旧 ``expected_key_version`` 一律
#   :class:`ArbitrationTeamRefreshRequired`（409 ``arbitration_refresh_required``）。

_TEAM_SESSION_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS team_arbitration_session ("
    " task_instance_id TEXT NOT NULL,"
    " stage TEXT NOT NULL CHECK(stage IN ('stage1', 'stage2')),"
    " session_id TEXT NOT NULL,"
    " actor_user_id INTEGER NOT NULL CHECK(actor_user_id > 0),"
    " task_id TEXT NOT NULL,"
    " round_id TEXT,"
    " status TEXT NOT NULL CHECK(status IN ('open', 'partial', 'completed')),"
    " record_id INTEGER,"
    " attestation_id INTEGER,"
    " created_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL,"
    " completed_at TEXT,"
    " PRIMARY KEY (task_instance_id, stage, session_id))",
    "CREATE TABLE IF NOT EXISTS team_arbitration_decision ("
    " session_id TEXT NOT NULL,"
    " zotero_key TEXT NOT NULL,"
    " decision TEXT CHECK(decision IS NULL OR decision IN ('include', 'exclude')),"
    " reason TEXT NOT NULL DEFAULT '',"
    " decision_revision INTEGER NOT NULL DEFAULT 0"
    " CHECK(typeof(decision_revision)='integer' AND decision_revision >= 0),"
    " decided_at TEXT,"
    " revealed INTEGER NOT NULL DEFAULT 0 CHECK(revealed IN (0, 1)),"
    " finished INTEGER NOT NULL DEFAULT 0 CHECK(finished IN (0, 1)),"
    " finished_at TEXT,"
    " record_id INTEGER,"
    " attestation_id INTEGER,"
    " proof_json TEXT NOT NULL DEFAULT '{}',"
    " PRIMARY KEY (session_id, zotero_key))",
    "CREATE INDEX IF NOT EXISTS team_arbitration_session_actor"
    " ON team_arbitration_session(task_instance_id, stage, actor_user_id)",
)

TEAM_SESSION_TABLES = ("team_arbitration_session", "team_arbitration_decision")


class ArbitrationTeamRefreshRequired(ArbitrationSessionRejected):
    """缺/旧 expected_key_version：前端刷新后重发，不能绑旧页面判断。"""

    code = "arbitration_refresh_required"
    message_key = "team.arbitration_refresh_required"
    status = 409


class ArbitrationTeamKeyFinished(ArbitrationSessionRejected):
    """该键已在先前 finish 提交中完成（已有 F1），不能再裁决。"""

    code = "team_arbitration_key_finished"
    message_key = "team.arbitration_key_finished"
    status = 409


class ArbitrationTeamSessionCompleted(ArbitrationSessionRejected):
    """team 会话已全部完成。"""

    code = "team_arbitration_session_completed"
    message_key = "team.arbitration_session_completed"


def prepare_team_session_storage(store_path: StrPath) -> None:
    """C05 显式准备生命周期：幂等建立 team 会话两张表（独立连接、自提交）。

    由 backend 协调器在**进入 P10 写窗之前**调用（窗口内连接由 B1 屏障
    持有，不得另开连接做 DDL）；GET 路径绝不调用本函数（只读 preview 不
    隐式 DDL/写入）。
    """
    path = Path(store_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ArbitrationStoreUnavailable("团队仲裁会话存储目录不可写。") from exc
    try:
        with closing(sqlite3.connect(path, timeout=STORE_TIMEOUT)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for statement in _TEAM_SESSION_SCHEMA:
                conn.execute(statement)
            conn.commit()
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("团队仲裁会话存储表初始化失败。") from exc


def _ensure_team_tables_on(conn: sqlite3.Connection) -> None:
    """借用连接上的幂等 DDL（表已存在时零行变更；新库首用建表）。"""
    if not isinstance(conn, sqlite3.Connection):
        raise ArbitrationSessionRejected("team 仲裁接口需要既有协作库连接。")
    try:
        for statement in _TEAM_SESSION_SCHEMA:
            conn.execute(statement)
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("团队仲裁会话表初始化失败。") from exc


def _sha256_hex(value: Any) -> str:
    import hashlib
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def team_proof_digest(*, task_instance_id: str, stage: str, item_key: str,
                      proof_entry: Mapping[str, Any]) -> str:
    """逐键 proof 摘要：绑 task/instance/stage/round、required UID 集合、
    每 UID 的 library/revision 与完整意见摘要（decision/理由/notes）。

    绝不以整批 merge SHA 充当逐键版本——B 键意见变化只影响 B 键摘要。"""
    return _sha256_hex({
        "task_instance_id": task_instance_id,
        "stage": stage,
        "item_key": item_key,
        "round_id": proof_entry.get("round_id"),
        "required_uids": list(proof_entry.get("required_uids") or []),
        "attestation": proof_entry.get("attestation") or {},
        "opinions": proof_entry.get("opinions") or {},
    })


def team_key_version(*, task_id: str, task_instance_id: str, stage: str,
                     item_key: str, actor_user_id: int,
                     proof_entry: Mapping[str, Any],
                     decision_revision: int, finished: bool) -> str:
    """C10 每键版本：canonical SHA（task/instance/stage/key/actor、输入
    proof、该键 decision_revision、finished 标志）。未创建 preview 的
    ``decision_revision=0``。"""
    digest = team_proof_digest(
        task_instance_id=task_instance_id, stage=stage, item_key=item_key,
        proof_entry=proof_entry)
    return _sha256_hex({
        "task_id": task_id,
        "task_instance_id": task_instance_id,
        "stage": stage,
        "item_key": item_key,
        "actor_user_id": int(actor_user_id),
        "proof_sha256": digest,
        "decision_revision": int(decision_revision),
        "finished": bool(finished),
    })


def _team_session_row(conn: sqlite3.Connection, instance: str, stage: str,
                      actor: int) -> sqlite3.Row | None:
    """该裁决员当前（未 completed 的）team 会话行；completed 会话不复用。"""
    try:
        return conn.execute(
            "SELECT * FROM team_arbitration_session"
            " WHERE task_instance_id=? AND stage=? AND actor_user_id=?"
            " AND status != 'completed' ORDER BY created_at DESC LIMIT 1",
            (instance, stage, actor),
        ).fetchone()
    except sqlite3.OperationalError:
        return None  # 表未建＝尚无会话（GET 只读路径绝不建表）
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("team 仲裁会话读取失败。") from exc


def _team_decision_row(conn: sqlite3.Connection, session_id: str,
                       key: str) -> sqlite3.Row | None:
    try:
        return conn.execute(
            "SELECT * FROM team_arbitration_decision"
            " WHERE session_id=? AND zotero_key=?",
            (session_id, key),
        ).fetchone()
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("team 仲裁条目读取失败。") from exc


def _team_key_state(conn: sqlite3.Connection, session_id: str,
                    key: str) -> tuple[int, bool]:
    row = _team_decision_row(conn, session_id, key)
    if row is None:
        return 0, False
    return int(row["decision_revision"] or 0), bool(row["finished"])


def _team_proof_entry(raw: Any, key: str) -> dict[str, Any]:
    entry = _json_loads(raw, {})
    if not isinstance(entry, dict) or not entry:
        raise ArbitrationSessionRejected(
            "该键缺少输入 proof。", params={"zotero_key": key})
    return entry


def _team_version_for(conn: sqlite3.Connection, session: Mapping[str, Any],
                      key: str, proof_entry: Mapping[str, Any],
                      frozen: bool) -> str:
    """计算键版本：frozen（已 finish 键）用行内冻结 proof；否则用当前 proof。"""
    revision, finished = _team_key_state(conn, session["session_id"], key)
    effective = proof_entry
    if frozen:
        row = _team_decision_row(conn, session["session_id"], key)
        effective = _team_proof_entry(row["proof_json"] if row else "{}", key)
    return team_key_version(
        task_id=session["task_id"],
        task_instance_id=session["task_instance_id"],
        stage=session["stage"], item_key=key,
        actor_user_id=int(session["actor_user_id"]),
        proof_entry=effective, decision_revision=revision,
        finished=finished)


def _validate_team_proofs(item_keys: list[str],
                          input_proofs: Mapping[str, Any]) -> dict[str, dict]:
    keys = set(item_keys)
    proofs = dict(input_proofs or {})
    unknown = sorted(set(proofs) - keys)
    missing = sorted(keys - set(proofs))
    if unknown or missing:
        raise ArbitrationSessionRejected(
            "item_keys 与 input_proofs 键域不一致。",
            params={"unknown": unknown[:5], "missing": missing[:5]})
    normalized: dict[str, dict] = {}
    for key in item_keys:
        entry = proofs[key]
        if not isinstance(entry, Mapping):
            raise ArbitrationSessionRejected(
                "每键 proof 必须为对象。", params={"zotero_key": key})
        required = entry.get("required_uids")
        attestation = entry.get("attestation")
        opinions = entry.get("opinions")
        if (not isinstance(required, list) or not required
                or not isinstance(attestation, Mapping)
                or not isinstance(opinions, Mapping)):
            raise ArbitrationSessionRejected(
                "每键 proof 缺 required_uids/attestation/opinions。",
                params={"zotero_key": key})
        normalized[key] = {
            "round_id": entry.get("round_id"),
            "required_uids": [int(uid) for uid in required],
            "attestation": {str(uid): dict(value)
                            for uid, value in attestation.items()},
            "opinions": {str(uid): dict(value)
                         for uid, value in opinions.items()},
        }
    return normalized


def _team_session_payload(conn: sqlite3.Connection, session: sqlite3.Row,
                          current_proofs: Mapping[str, Mapping[str, Any]] | None,
                          ) -> dict[str, Any]:
    """team 会话载荷：finished/pending 键 + 每键版本（当前或冻结 proof）。"""
    instance, stage = session["task_instance_id"], session["stage"]
    session_id = session["session_id"]
    try:
        rows = conn.execute(
            "SELECT * FROM team_arbitration_decision WHERE session_id=?"
            " ORDER BY zotero_key", (session_id,)).fetchall()
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("team 仲裁条目读取失败。") from exc
    items: list[dict[str, Any]] = []
    finished_keys: list[str] = []
    pending_keys: list[str] = []
    for row in rows:
        key = row["zotero_key"]
        frozen = bool(row["finished"])
        proof_entry = _team_proof_entry(row["proof_json"], key)
        version = team_key_version(
            task_id=session["task_id"], task_instance_id=instance,
            stage=stage, item_key=key,
            actor_user_id=int(session["actor_user_id"]),
            proof_entry=proof_entry,
            decision_revision=int(row["decision_revision"] or 0),
            finished=frozen)
        items.append({
            "zotero_key": key,
            "status": ("finished" if frozen
                       else "decided" if row["decision"] else "pending"),
            "decision": row["decision"],
            "key_version": version,
        })
        if frozen:
            finished_keys.append(key)
        else:
            # 剩余 pending＝一切未完成键（含未裁决——它们仍可准备/裁决）。
            pending_keys.append(key)
    return {
        "session_id": session_id,
        "task_instance_id": instance,
        "stage": stage,
        "status": session["status"],
        "record_id": session["record_id"],
        "attestation_id": session["attestation_id"],
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "completed_at": session["completed_at"],
        "items": items,
        "finished_keys": finished_keys,
        "pending_keys": pending_keys,
    }


def open_team_session_on(conn: sqlite3.Connection, *,
                         task_id: str,
                         task_instance_id: str,
                         stage: str,
                         round_id: str | None,
                         actor_user_id: int,
                         item_keys: Iterable[str],
                         input_proofs: Mapping[str, Mapping[str, object]],
                         ) -> dict[str, Any]:
    """建立/恢复 team 逐条仲裁会话（借用连接；幂等刷新 proof，不丢进度）。

    - 该裁决员存在未 completed 会话 → 复用（断点续作）：未完成键的
      ``proof_json`` 刷新为当前输入（decided 结论保留，版本随之变化），
      finished 键行**原样不动**（已有 F1 永不作废）；
    - 无会话 → 新建（``session_id`` = 服务端 UUID 字符串）；
    - 不在当前就绪键域中的未完成旧键删除（已非冲突/未就绪，留着只会
      污染 pending 域）；finished 键永不删除。
    """
    task = _task_id(task_id)
    _stage(stage)
    if isinstance(actor_user_id, bool) or type(actor_user_id) is not int \
            or actor_user_id <= 0:
        raise ArbitrationSessionRejected("actor_user_id 必须为正整数。")
    keys = list(dict.fromkeys(_key(key) for key in item_keys))
    proofs = _validate_team_proofs(keys, input_proofs)
    _ensure_team_tables_on(conn)

    existing = _team_session_row(conn, task_instance_id, stage, actor_user_id)
    now = _now()
    if existing is None:
        session_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO team_arbitration_session"
            " (task_instance_id,stage,session_id,actor_user_id,task_id,"
            "  round_id,status,record_id,attestation_id,created_at,"
            "  updated_at,completed_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_instance_id, stage, session_id, actor_user_id, task,
             round_id, "open", None, None, now, now, None))
    else:
        session_id = existing["session_id"]

    current = set(keys)
    try:
        rows = conn.execute(
            "SELECT zotero_key, finished FROM team_arbitration_decision"
            " WHERE session_id=?", (session_id,)).fetchall()
    except sqlite3.Error as exc:
        raise ArbitrationStoreUnavailable("team 仲裁条目读取失败。") from exc
    for row in rows:
        if not row["finished"] and row["zotero_key"] not in current:
            conn.execute(
                "DELETE FROM team_arbitration_decision"
                " WHERE session_id=? AND zotero_key=?",
                (session_id, row["zotero_key"]))
    for key in keys:
        stored = _team_decision_row(conn, session_id, key)
        if stored is not None and stored["finished"]:
            continue  # 冻结键：proof/结论/版本原样保留
        conn.execute(
            "INSERT INTO team_arbitration_decision"
            " (session_id,zotero_key,proof_json) VALUES(?,?,?)"
            " ON CONFLICT(session_id,zotero_key) DO UPDATE SET"
            " proof_json=excluded.proof_json",
            (session_id, key, _canonical_json(proofs[key])))
    conn.execute(
        "UPDATE team_arbitration_session SET updated_at=?, round_id=?, task_id=?"
        " WHERE task_instance_id=? AND stage=? AND session_id=?",
        (now, round_id, task, task_instance_id, stage, session_id))
    session = conn.execute(
        "SELECT * FROM team_arbitration_session"
        " WHERE task_instance_id=? AND stage=? AND session_id=?",
        (task_instance_id, stage, session_id)).fetchone()
    return _team_session_payload(conn, session, proofs)


def decide_team_item_on(conn: sqlite3.Connection, *,
                        task_instance_id: str,
                        stage: str,
                        actor_user_id: int,
                        session_id: str,
                        item_key: str,
                        decision: Any,
                        reason: Any = "",
                        expected_key_version: str,
                        ) -> dict[str, Any]:
    """裁决单键（r18 两道闸先行；版本不符 409 refresh_required）。

    ``decision_revision`` 原子推进（0→1→2…）；finished 键拒绝（已有 F1）。
    拒绝（maybe/排除无理由/版本不符）在写库前抛出，会话与条目保持原状。
    """
    _stage(stage)
    if not isinstance(session_id, str) or not session_id:
        raise ArbitrationSessionNotOpen("team 仲裁会话尚未开始。")
    key = _key(item_key)
    if not isinstance(expected_key_version, str) or not expected_key_version:
        raise ArbitrationTeamRefreshRequired(
            "缺少 expected_key_version，请刷新后重发。",
            params={"zotero_key": key})
    normalized, rationale = validate_arbitration_decision(
        decision, reason, zotero_key=key)

    _ensure_team_tables_on(conn)
    session = conn.execute(
        "SELECT * FROM team_arbitration_session WHERE session_id=?",
        (session_id,)).fetchone()
    if session is None or session["task_instance_id"] != task_instance_id \
            or session["stage"] != stage \
            or int(session["actor_user_id"]) != actor_user_id:
        raise ArbitrationSessionNotOpen("team 仲裁会话尚未开始。")
    row = _team_decision_row(conn, session_id, key)
    if row is None:
        raise ArbitrationSessionItemNotFound(
            "该文献不在本次 team 仲裁就绪集中。",
            params={"zotero_key": key})
    if row["finished"]:
        raise ArbitrationTeamKeyFinished(
            "该键已完成仲裁提交（已有 F1），不能再裁决。",
            params={"zotero_key": key})
    proof_entry = _team_proof_entry(row["proof_json"], key)
    current_version = team_key_version(
        task_id=session["task_id"], task_instance_id=task_instance_id,
        stage=stage, item_key=key, actor_user_id=actor_user_id,
        proof_entry=proof_entry,
        decision_revision=int(row["decision_revision"] or 0), finished=False)
    if expected_key_version != current_version:
        raise ArbitrationTeamRefreshRequired(
            "该键输入已变化（或页面版本过旧），请刷新后重发。",
            params={"zotero_key": key})

    now = _now()
    revision = int(row["decision_revision"] or 0) + 1
    conn.execute(
        "UPDATE team_arbitration_decision"
        " SET decision=?, reason=?, decided_at=?, revealed=1,"
        "     decision_revision=?"
        " WHERE session_id=? AND zotero_key=? AND finished=0",
        (normalized, rationale, now, revision, session_id, key))
    conn.execute(
        "UPDATE team_arbitration_session SET updated_at=? WHERE session_id=?",
        (now, session_id))
    new_version = team_key_version(
        task_id=session["task_id"], task_instance_id=task_instance_id,
        stage=stage, item_key=key, actor_user_id=actor_user_id,
        proof_entry=proof_entry, decision_revision=revision, finished=False)
    return {
        "session_id": session_id,
        "zotero_key": key,
        "decision": normalized,
        "reason": rationale,
        "decided_at": now,
        "key_version": new_version,
    }


def reveal_team_item_on(conn: sqlite3.Connection, *,
                        task_instance_id: str,
                        stage: str,
                        actor_user_id: int,
                        session_id: str,
                        item_key: str,
                        expected_key_version: str,
                        ) -> dict[str, Any]:
    """只读 reveal：已裁决键返回该键裁决结论；未裁决绝不返回任何人票。

    载荷只含**本键**（reveal A 不含 B 未完成人票）；筛选员原始票面由
    backend 从同一受保护 ready 快照附加（本模块不持有成员库）。
    无已存会话/条目时不建任何行——由 backend 直接从快照应答。
    """
    _stage(stage)
    key = _key(item_key)
    if not isinstance(session_id, str) or not session_id:
        raise ArbitrationSessionNotOpen("team 仲裁会话尚未开始。")
    if not isinstance(expected_key_version, str) or not expected_key_version:
        raise ArbitrationTeamRefreshRequired(
            "缺少 expected_key_version，请刷新后重发。",
            params={"zotero_key": key})
    try:
        session = conn.execute(
            "SELECT * FROM team_arbitration_session WHERE session_id=?",
            (session_id,)).fetchone()
    except sqlite3.OperationalError:
        raise ArbitrationSessionNotOpen("team 仲裁会话尚未开始。")
    if session is None or session["task_instance_id"] != task_instance_id \
            or session["stage"] != stage \
            or int(session["actor_user_id"]) != actor_user_id:
        raise ArbitrationSessionNotOpen("team 仲裁会话尚未开始。")
    row = _team_decision_row(conn, session_id, key)
    if row is None:
        raise ArbitrationSessionItemNotFound(
            "该文献不在本次 team 仲裁会话中。",
            params={"zotero_key": key})
    if not row["decision"] or not row["revealed"]:
        raise ArbitrationSessionRevealNotReady(
            "该文献尚未裁决，裁决后才能查看各筛选员的原始决定。",
            params={"zotero_key": key})
    proof_entry = _team_proof_entry(row["proof_json"], key)
    version = team_key_version(
        task_id=session["task_id"], task_instance_id=task_instance_id,
        stage=stage, item_key=key, actor_user_id=actor_user_id,
        proof_entry=proof_entry,
        decision_revision=int(row["decision_revision"] or 0),
        finished=bool(row["finished"]))
    if expected_key_version != version:
        raise ArbitrationTeamRefreshRequired(
            "该键输入已变化（或页面版本过旧），请刷新后重发。",
            params={"zotero_key": key})
    return {
        "session_id": session_id,
        "zotero_key": key,
        "decision": row["decision"],
        "reason": row["reason"],
        "decided_at": row["decided_at"],
        "key_version": version,
        "finished": bool(row["finished"]),
    }


def finish_team_keys_on(conn: sqlite3.Connection, *,
                        task_instance_id: str,
                        stage: str,
                        actor_user_id: int,
                        session_id: str,
                        item_keys: Iterable[str],
                        expected_key_versions: Mapping[str, str],
                        record_id: int,
                        attestation_id: int,
                        ) -> dict[str, Any]:
    """把本会话中已裁决且仍就绪的指定键标记完成（五工件之一，同 collab 提交）。

    - 逐键核 ``expected_key_versions``（不豁免：任一缺/旧 → 409
      refresh_required，列出全部不匹配键，绝不落半笔）；
    - 只接受已裁决、未 finished 的键；全批校验通过才写；
    - 部分结束后其余键仍可准备（status='partial'）；无剩余未完成键则
      'completed'；
    - ``record_id``/``attestation_id`` 为同事务内 P05 attested append 的
      真实 ID，写入会话与各键行（幂等重试由宿主 receipt 层短路，本函数
      重复调用同一批键时按已完成处理并原样返回）。
    """
    _stage(stage)
    if (isinstance(record_id, bool) or type(record_id) is not int
            or record_id <= 0):
        raise ArbitrationSessionRejected("record_id 必须为正整数。")
    if (isinstance(attestation_id, bool) or type(attestation_id) is not int
            or attestation_id <= 0):
        raise ArbitrationSessionRejected("attestation_id 必须为正整数。")
    keys = list(dict.fromkeys(_key(key) for key in item_keys))
    if not keys:
        raise ArbitrationSessionRejected(
            "finish 拒绝空键集：至少提交一个已就绪且有决议的键。")
    versions = dict(expected_key_versions or {})
    _ensure_team_tables_on(conn)
    session = conn.execute(
        "SELECT * FROM team_arbitration_session WHERE session_id=?",
        (session_id,)).fetchone()
    if session is None or session["task_instance_id"] != task_instance_id \
            or session["stage"] != stage \
            or int(session["actor_user_id"]) != actor_user_id:
        raise ArbitrationSessionNotOpen("team 仲裁会话尚未开始。")

    now = _now()
    already: list[str] = []
    stale: list[str] = []
    undecided: list[str] = []
    rows: dict[str, sqlite3.Row] = {}
    for key in keys:
        row = _team_decision_row(conn, session_id, key)
        if row is None:
            raise ArbitrationSessionItemNotFound(
                "该文献不在本次 team 仲裁会话中。",
                params={"zotero_key": key})
        if row["finished"]:
            already.append(key)
            continue
        if not row["decision"]:
            undecided.append(key)
            continue
        proof_entry = _team_proof_entry(row["proof_json"], key)
        current_version = team_key_version(
            task_id=session["task_id"], task_instance_id=task_instance_id,
            stage=stage, item_key=key, actor_user_id=actor_user_id,
            proof_entry=proof_entry,
            decision_revision=int(row["decision_revision"] or 0),
            finished=False)
        if versions.get(key) != current_version:
            stale.append(key)
        rows[key] = row
    if undecided:
        raise ArbitrationSessionIncomplete(
            "仍有未裁决键混入 finish 请求。",
            params={"undecided": undecided})
    if stale:
        raise ArbitrationTeamRefreshRequired(
            "部分键输入已变化（或页面版本过旧），请刷新后重发。",
            params={"stale_keys": sorted(stale)})

    for key in keys:
        if key in already:
            continue
        conn.execute(
            "UPDATE team_arbitration_decision"
            " SET finished=1, finished_at=?, record_id=?, attestation_id=?"
            " WHERE session_id=? AND zotero_key=? AND finished=0",
            (now, record_id, attestation_id, session_id, key))
    remaining = conn.execute(
        "SELECT COUNT(*) FROM team_arbitration_decision"
        " WHERE session_id=? AND finished=0", (session_id,)).fetchone()[0]
    status = "completed" if not remaining else "partial"
    conn.execute(
        "UPDATE team_arbitration_session"
        " SET status=?, record_id=?, attestation_id=?, updated_at=?,"
        "     completed_at=CASE WHEN ?='completed' THEN ? ELSE completed_at END"
        " WHERE session_id=?",
        (status, record_id, attestation_id, now, status, now, session_id))
    session = conn.execute(
        "SELECT * FROM team_arbitration_session WHERE session_id=?",
        (session_id,)).fetchone()
    payload = _team_session_payload(conn, session, None)
    payload["already_finished_keys"] = already
    return payload


def team_session_overview_on(conn: sqlite3.Connection, *,
                             task_instance_id: str,
                             stage: str,
                             actor_user_id: int,
                             ) -> dict[str, Any] | None:
    """GET 只读 helper：该裁决员当前 team 会话载荷；无会话/无表返回 None。

    绝不建表、绝不写入（GET 只读 preview；表缺失＝尚无会话）。"""
    _stage(stage)
    try:
        row = _team_session_row(conn, task_instance_id, stage, actor_user_id)
        if row is None:
            return None
        return _team_session_payload(conn, row, None)
    except sqlite3.OperationalError:
        return None
