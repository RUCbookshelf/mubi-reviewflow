"""Append-only independent coding, consensus, and frozen consensus snapshots.

The caller supplies the SQLite file that defines the collaboration scope and the
authenticated actor ID. Existing single-coder coding tables are left untouched.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence
from typing import TYPE_CHECKING

StrPath = str | Path

if TYPE_CHECKING:
    from coscreen.research_trace import TraceContext

_SCHEMA = """
CREATE TABLE IF NOT EXISTS coding_rater_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_key TEXT NOT NULL,
  field_key TEXT NOT NULL,
  rater_id TEXT NOT NULL,
  version INTEGER NOT NULL CHECK(version > 0),
  supersedes_id INTEGER REFERENCES coding_rater_records(id),
  value_json TEXT NOT NULL,
  source_json TEXT NOT NULL,
  rationale TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(item_key, field_key, rater_id, version)
);
CREATE INDEX IF NOT EXISTS idx_coding_rater_records_cell
  ON coding_rater_records(item_key, field_key, rater_id, version);
CREATE TABLE IF NOT EXISTS coding_consensus_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_key TEXT NOT NULL,
  field_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK(version > 0),
  supersedes_id INTEGER REFERENCES coding_consensus_records(id),
  reconciler_id TEXT NOT NULL,
  value_json TEXT NOT NULL,
  source_json TEXT NOT NULL,
  rationale TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(item_key, field_key, version)
);
CREATE INDEX IF NOT EXISTS idx_coding_consensus_cell
  ON coding_consensus_records(item_key, field_key, version);
CREATE TABLE IF NOT EXISTS coding_consensus_sources (
  consensus_id INTEGER NOT NULL REFERENCES coding_consensus_records(id),
  rater_record_id INTEGER NOT NULL REFERENCES coding_rater_records(id),
  PRIMARY KEY(consensus_id, rater_record_id)
);
CREATE TRIGGER IF NOT EXISTS coding_rater_records_no_update
BEFORE UPDATE ON coding_rater_records BEGIN
  SELECT RAISE(ABORT, 'rater records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS coding_rater_records_no_delete
BEFORE DELETE ON coding_rater_records BEGIN
  SELECT RAISE(ABORT, 'rater records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS coding_consensus_records_no_update
BEFORE UPDATE ON coding_consensus_records BEGIN
  SELECT RAISE(ABORT, 'consensus records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS coding_consensus_records_no_delete
BEFORE DELETE ON coding_consensus_records BEGIN
  SELECT RAISE(ABORT, 'consensus records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS coding_consensus_sources_no_update
BEFORE UPDATE ON coding_consensus_sources BEGIN
  SELECT RAISE(ABORT, 'consensus sources are append-only');
END;
CREATE TRIGGER IF NOT EXISTS coding_consensus_sources_no_delete
BEFORE DELETE ON coding_consensus_sources BEGIN
  SELECT RAISE(ABORT, 'consensus sources are append-only');
END;
CREATE TABLE IF NOT EXISTS coding_freezes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  version INTEGER NOT NULL CHECK(version > 0),
  previous_freeze_id INTEGER REFERENCES coding_freezes(id),
  frozen_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  records_json TEXT NOT NULL,
  content_sha256 TEXT NOT NULL,
  UNIQUE(name, version)
);
CREATE TRIGGER IF NOT EXISTS coding_freezes_no_update
BEFORE UPDATE ON coding_freezes BEGIN
  SELECT RAISE(ABORT, 'coding freezes are immutable');
END;
CREATE TRIGGER IF NOT EXISTS coding_freezes_no_delete
BEFORE DELETE ON coding_freezes BEGIN
  SELECT RAISE(ABORT, 'coding freezes are immutable');
END;
"""

_CODING_TABLES = (
    "coding_rater_records", "coding_consensus_records", "coding_consensus_sources", "coding_freezes",
)
_CODING_SCHEMA_OBJECTS = (
    {("table", name) for name in _CODING_TABLES}
    | {("trigger", f"{name}_no_{verb}") for name in _CODING_TABLES for verb in ("update", "delete")}
    | {("index", "idx_coding_rater_records_cell"), ("index", "idx_coding_consensus_cell")}
)


def _connect(path: StrPath) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    return conn


def _connect_read(path: StrPath) -> sqlite3.Connection:
    """Read-only connection for the list/get paths (no DDL, never creates a file).

    r9 F3-9：五个只读函数原先复用带 ``executescript(_SCHEMA)`` 的写初始化
    :func:`_connect`——路径打错/文件丢失时会静默新建一个空库并返回"空结果"，
    把配置错误伪装成"无记录"；既有库每次读还重跑一遍 DDL。此处按同树姊妹
    模块 ``task_collaboration._connect(read_only=True)`` 的口径：缺文件抛
    ``FileNotFoundError``（而不是造库），URI ``mode=ro`` 打开，不执行任何
    DDL。表尚未建立（本任务从未写过共识数据）由调用方按"无记录"处理。
    """
    file = Path(path)
    if not file.is_file():
        raise FileNotFoundError(str(path))
    conn = sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


@contextmanager
def _write(path: StrPath) -> Iterator[sqlite3.Connection]:
    with closing(_connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def prepare_coding_consensus_storage(
    db: StrPath, *, existing_only: bool = False,
) -> None:
    """Prepare the schema before the write window without owning its transaction."""
    target = Path(db).resolve().as_uri() + "?mode=rw" if existing_only else db
    with closing(sqlite3.connect(target, timeout=30, uri=existing_only)) as conn:
        objects = set(conn.execute("SELECT type,name FROM sqlite_master"))
        if not _CODING_SCHEMA_OBJECTS.issubset(objects):
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:
                # executescript commits a pending transaction before running its text.
                conn.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)


@contextmanager
def _consensus_write_connection(db: StrPath, conn: sqlite3.Connection | None):
    """Reuse the caller transaction, or delegate unchanged standalone ownership to _write."""
    if conn is not None:
        from coscreen.db import _require_borrowed_write_conn
        _require_borrowed_write_conn(conn)
        if conn.row_factory is not sqlite3.Row:
            raise TypeError("borrowed consensus connection requires sqlite3.Row")
        main_file = next((row[2] for row in conn.execute("PRAGMA database_list")
                          if row[1] == "main"), None)
        if not main_file:
            raise ValueError("borrowed consensus connection requires a file-backed main database")
        expected = Path(db).resolve(strict=True)
        actual = Path(main_file).resolve(strict=True)
        if not actual.samefile(expected):
            raise ValueError("borrowed consensus connection must match the canonical main database target")
        yield conn
    else:
        with _write(db) as own:
            yield own


def _text(value: Any, name: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text")
    cleaned = value.strip()
    if (required and not cleaned) or len(cleaned) > limit:
        raise ValueError(f"{name} must contain 1 to {limit} characters")
    return cleaned


def _actor(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("actor ID must come from authenticated user identity")
    return _text(str(value), "actor ID", 200)


def _json(value: Any) -> str:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("value and source must be finite JSON data") from exc
    if len(encoded.encode("utf-8")) > 1_000_000:
        raise ValueError("value and source must be at most 1 MB")
    return encoded


#: 冻结快照（多条共识记录的聚合 JSON）的体积预算（r9 F3-12）。
#:
#: 旧实现把 freeze 快照也送去 :func:`_json` 的 1 MB 入参上限——而 ``_ids`` 与
#: 端点 ``FreezeIn.consensus_ids`` 都放行 10,000 条，每条 value/source 各自可
#: 达 1 MB：两条各 500 KB 的合法共识记录就能让冻结必然失败，且报错文案
#: "value and source must be at most 1 MB" 指向根本不存在的入参，误导用户。
#: 快照是**派生**载荷（由已入库记录序列化而来），与入参边界是两套约束，
#: 因此单给一个模块层预算：常规记录（每条几百字节）10,000 条也仅数 MB，
#: 远超上限只有"每条都接近 1 MB 满额"的极端组合；越界时报中文文案并指明
#: 是冻结快照，而不是伪造一条入参错误。
MAX_FREEZE_SNAPSHOT_BYTES = 128 * 1024 * 1024


def _snapshot_json(value: Any) -> str:
    """冻结快照的确定性序列化（预算见 :data:`MAX_FREEZE_SNAPSHOT_BYTES`）。"""
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("frozen consensus records must be finite JSON data") from exc
    size = len(encoded.encode("utf-8"))
    if size > MAX_FREEZE_SNAPSHOT_BYTES:
        raise ValueError(
            "The frozen consensus snapshot is too large "
            f"({size} bytes > {MAX_FREEZE_SNAPSHOT_BYTES} bytes). "
            "Freeze fewer consensus records at a time."
        )
    return encoded


def _source(value: Any) -> str:
    if not isinstance(value, dict) or not value:
        raise ValueError("source must be a non-empty object")
    return _json(value)


def _ids(values: Any, name: str) -> list[int]:
    if not isinstance(values, (list, tuple)) or not values or len(values) > 10_000:
        raise ValueError(f"{name} must contain 1 to 10000 record IDs")
    if any(type(value) is not int or value <= 0 for value in values):
        raise ValueError(f"{name} must contain positive integer IDs")
    result = list(values)
    if len(result) != len(set(result)):
        raise ValueError(f"{name} must contain unique IDs")
    return result


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _loads(raw: Any, *, what: str) -> Any:
    """落库 JSON 的受控解析（r9 F3-11）。

    库行被库外改写/部分拷贝损坏时 ``json.loads`` 抛 ``JSONDecodeError``——
    它是 ``ValueError`` 子类，但只要调用点不接就冒泡成端点 500。这里统一
    译成业务 ``ValueError``：API 的 ``except ValueError -> 400`` 对全部读写
    端点同口径生效（旧实现只有 get_freeze 端点漏接，与同文件其余 7 个端点
    口径分裂），且文案指明是哪一处库内数据损坏。
    """
    try:
        return json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Stored {what} is not valid JSON; the coding store needs repair."
        ) from exc


def _record(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "item_key": row["item_key"],
        "field_key": row["field_key"],
        "rater_id": row["rater_id"],
        "version": int(row["version"]),
        "supersedes_id": row["supersedes_id"],
        "value": _loads(row["value_json"], what="coder record value"),
        "source": _loads(row["source_json"], what="coder record source"),
        "rationale": row["rationale"],
        "created_at": row["created_at"],
    }


def append_rater_record(
    db: StrPath,
    *,
    item_key: str,
    field_key: str,
    rater_id: str | int,
    value: Any,
    source: dict[str, Any],
    rationale: str = "",
    trace_context: TraceContext | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Append a coder's version; `rater_id` must be supplied from server auth."""
    item_key = _text(item_key, "item_key", 300)
    field_key = _text(field_key, "field_key", 200)
    rater_id = _actor(rater_id)
    value_json, source_json = _json(value), _source(source)
    rationale = _text(rationale, "rationale", 4000, required=False)
    if trace_context is not None:
        trace_context = trace_context.normalized()
        if str(trace_context.actor_id) != rater_id:
            raise ValueError("trace actor must match the authenticated rater ID")
    borrowed = conn is not None
    with _consensus_write_connection(db, conn) as conn:
        if trace_context is not None:
            from coscreen.research_trace import begin_capture_transaction, begin_write_request

            if borrowed:
                begin_capture_transaction(conn, trace_context, "coding", prepared=True)
            replay, result = begin_write_request(
                conn, trace_context, stage="coding", operation="rater_record_save",
                subject_id=item_key,
                payload={"field_key": field_key, "value": json.loads(value_json),
                         "source": json.loads(source_json), "rationale": rationale},
            )
            if replay:
                return result
        previous = conn.execute(
            "SELECT * FROM coding_rater_records "
            "WHERE item_key=? AND field_key=? AND rater_id=? ORDER BY version DESC LIMIT 1",
            (item_key, field_key, rater_id),
        ).fetchone()
        # r9 F3-10：同内容幂等去重此前只在 trace 录制激活时生效
        # （``trace_context is not None`` 且 ``recording``）——trace 不可用/录制
        # 关闭/客户端未带 X-Request-ID 时，重试与双提交每次 version+1，向
        # append-only 审计链写入零差异"伪修订"并无界增长。去重本身是**业务
        # 幂等**（同一评分员对同一格重复提交完全相同内容应返回既有版本），
        # 不依赖审计是否开启：现在无条件生效。录制开启时的语义不变
        # （``finish_write_request`` 仍照旧落 replay 结果），仅把边界从
        # "仅录制时"扩到"总是"。
        if (
            previous is not None
            and previous["value_json"] == value_json
            and previous["source_json"] == source_json
            and previous["rationale"] == rationale
        ):
            result = _record(previous)
            if trace_context is not None:
                from coscreen.research_trace import finish_write_request

                finish_write_request(conn, trace_context, result)
            return result
        version = int(previous["version"]) + 1 if previous else 1
        cursor = conn.execute(
            "INSERT INTO coding_rater_records "
            "(item_key,field_key,rater_id,version,supersedes_id,value_json,source_json,rationale,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (item_key, field_key, rater_id, version, previous["id"] if previous else None,
             value_json, source_json, rationale, _now()),
        )
        row = conn.execute("SELECT * FROM coding_rater_records WHERE id=?", (cursor.lastrowid,)).fetchone()
        if trace_context is not None:
            from coscreen.research_trace import capture_event

            before = ({
                "value": json.loads(previous["value_json"]),
                "source": json.loads(previous["source_json"]),
                "rationale": previous["rationale"],
            } if previous else None)
            after = {
                "value": json.loads(value_json), "source": json.loads(source_json),
                "rationale": rationale,
            }
            event_context = replace(trace_context, source_revision_id=str(cursor.lastrowid))
            field = source.get("_reviewflow_field") or {"field_id": field_key}
            capture_event(
                conn, event_context, stage="coding",
                action="rater_record_created" if previous is None else "rater_record_changed",
                subject_id=item_key, before=before, after=after, field=field,
            )
        result = _record(row)
        if trace_context is not None:
            from coscreen.research_trace import finish_write_request

            finish_write_request(conn, trace_context, result)
        return result


def list_rater_records(
    db: StrPath, *, item_key: str, field_key: str, rater_id: str | int | None = None
) -> list[dict[str, Any]]:
    item_key = _text(item_key, "item_key", 300)
    field_key = _text(field_key, "field_key", 200)
    sql = "SELECT * FROM coding_rater_records WHERE item_key=? AND field_key=?"
    args: list[Any] = [item_key, field_key]
    if rater_id is not None:
        sql += " AND rater_id=?"
        args.append(_actor(rater_id))
    sql += " ORDER BY rater_id, version"
    with closing(_connect_read(db)) as conn:
        if not _table_exists(conn, "coding_rater_records"):
            return []
        return [_record(row) for row in conn.execute(sql, args).fetchall()]


def latest_rater_records_for_field(
    db: StrPath, *, field_key: str, rater_ids: tuple[str, str]
) -> list[dict[str, Any]]:
    """Return each selected coder's latest immutable revision for one field."""
    field_key = _text(field_key, "field_key", 200)
    # r9 F3-13：去空白归一化必须在**比较前**做。旧实现在原始值上判
    # rater_ids[0] == rater_ids[1]，"a " 与 "a"（请求体可带空白，非受信任
    # 身份）能通过守卫，归一后坍缩成同一评分员进入 SQL，下游一致率不报错
    # 而是静默给出 n_paired=0、一方全量 missing——把"选了同一个评分员"
    # 伪造成"两位评分员无重叠"。现先归一、再比较；归一后不同则原样返回，
    # 归一后相同按既有的 "select two different coders" 拒绝。
    if not isinstance(rater_ids, (list, tuple)) or len(rater_ids) != 2:
        raise ValueError("select two different coders")
    raters = tuple(_actor(value) for value in rater_ids)
    if raters[0] == raters[1]:
        raise ValueError("select two different coders")
    with closing(_connect_read(db)) as conn:
        if not _table_exists(conn, "coding_rater_records"):
            return []
        rows = conn.execute(
            "SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY item_key,rater_id "
            "ORDER BY version DESC) AS latest FROM coding_rater_records "
            "WHERE field_key=? AND rater_id IN (?,?)) WHERE latest=1 ORDER BY item_key,rater_id",
            (field_key, *raters),
        ).fetchall()
    return [_record(row) for row in rows]


def _consensus_record(conn: sqlite3.Connection, consensus_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM coding_consensus_records WHERE id=?", (consensus_id,)).fetchone()
    if row is None:
        return None
    payload = {
        "id": int(row["id"]),
        "item_key": row["item_key"],
        "field_key": row["field_key"],
        "version": int(row["version"]),
        "supersedes_id": row["supersedes_id"],
        "reconciler_id": row["reconciler_id"],
        "value": _loads(row["value_json"], what="consensus value"),
        "source": _loads(row["source_json"], what="consensus source"),
        "rationale": row["rationale"],
        "rater_record_ids": [r[0] for r in conn.execute(
            "SELECT rater_record_id FROM coding_consensus_sources WHERE consensus_id=? ORDER BY rater_record_id",
            (consensus_id,),
        )],
        "created_at": row["created_at"],
    }
    return payload


def append_consensus_record(
    db: StrPath,
    *,
    item_key: str,
    field_key: str,
    reconciler_id: str | int,
    value: Any,
    source: dict[str, Any],
    rationale: str,
    rater_record_ids: tuple[int, ...] | list[int] = (),
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Append a consensus entity linked to its independent inputs and rationale."""
    item_key = _text(item_key, "item_key", 300)
    field_key = _text(field_key, "field_key", 200)
    reconciler_id = _actor(reconciler_id)
    value_json, source_json = _json(value), _source(source)
    rationale = _text(rationale, "rationale", 4000)
    ids = _ids(rater_record_ids, "rater_record_ids") if rater_record_ids else []
    with _consensus_write_connection(db, conn) as conn:
        if ids:
            rows = conn.execute(
                "".join((
                    "SELECT id,item_key,field_key,rater_id,version FROM coding_rater_records ",
                    "WHERE id IN (", ",".join("?" for _ in ids), ")",
                )),
                ids,
            ).fetchall()
            if len(rows) != len(ids) or any(
                row["item_key"] != item_key or row["field_key"] != field_key for row in rows
            ):
                raise ValueError("consensus inputs must be existing coder records for the same item and field")
            # r9 F3-14：模块 docstring 承诺的 "independent inputs" 必须在存储层
            # 强制——旧实现只查存在性与 item/field 匹配，同一评分员的 v1+v2
            # （甚至已被取代的旧版）可同时作为"独立输入"落库并进入冻结快照。
            # 两条规则：(1) 每个评分员至多一条来源记录；(2) 每条必须是该
            # 评分员在该 (item, field) 上的**最新版**（supersedes 链尾）。
            raters = [row["rater_id"] for row in rows]
            if len(set(raters)) != len(raters):
                raise ValueError(
                    "consensus inputs must come from different coders"
                )
            stale = [
                row["id"] for row in rows
                if conn.execute(
                    "SELECT 1 FROM coding_rater_records "
                    "WHERE item_key=? AND field_key=? AND rater_id=? AND version>? LIMIT 1",
                    (item_key, field_key, row["rater_id"], int(row["version"])),
                ).fetchone() is not None
            ]
            if stale:
                raise ValueError(
                    "consensus inputs must be each coder's latest revision"
                )
        previous = conn.execute(
            "SELECT id,version FROM coding_consensus_records WHERE item_key=? AND field_key=? "
            "ORDER BY version DESC LIMIT 1",
            (item_key, field_key),
        ).fetchone()
        cursor = conn.execute(
            "INSERT INTO coding_consensus_records "
            "(item_key,field_key,version,supersedes_id,reconciler_id,value_json,source_json,rationale,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (item_key, field_key, int(previous["version"]) + 1 if previous else 1,
             previous["id"] if previous else None, reconciler_id, value_json, source_json, rationale, _now()),
        )
        consensus_id = int(cursor.lastrowid)
        conn.executemany(
            "INSERT INTO coding_consensus_sources(consensus_id,rater_record_id) VALUES (?,?)",
            ((consensus_id, record_id) for record_id in ids),
        )
        return _consensus_record(conn, consensus_id)


def list_consensus_records(
    db: StrPath, *, item_key: str, field_key: str
) -> list[dict[str, Any]]:
    item_key = _text(item_key, "item_key", 300)
    field_key = _text(field_key, "field_key", 200)
    with closing(_connect_read(db)) as conn:
        if not _table_exists(conn, "coding_consensus_records"):
            return []
        ids = conn.execute(
            "SELECT id FROM coding_consensus_records WHERE item_key=? AND field_key=? ORDER BY version",
            (item_key, field_key),
        ).fetchall()
        return [_consensus_record(conn, row[0]) for row in ids]


def freeze_consensus(
    db: StrPath,
    *,
    name: str,
    frozen_by: str | int,
    consensus_ids: tuple[int, ...] | list[int],
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Freeze explicit consensus record IDs as an immutable, named version."""
    name = _text(name, "freeze name", 200)
    frozen_by = _actor(frozen_by)
    ids = _ids(consensus_ids, "consensus_ids")
    with _consensus_write_connection(db, conn) as conn:
        rows = conn.execute(
            "".join((
                "SELECT id,item_key,field_key FROM coding_consensus_records WHERE id IN (",
                ",".join("?" for _ in ids), ")",
            )),
            ids,
        ).fetchall()
        if len(rows) != len(ids):
            raise ValueError("all selected consensus records must exist")
        cells = [(row["item_key"], row["field_key"]) for row in rows]
        if len(cells) != len(set(cells)):
            raise ValueError("select at most one consensus version per item and field")
        records = [_consensus_record(conn, record_id) for record_id in ids]
        records.sort(key=lambda record: (record["item_key"], record["field_key"]))
        records_json = _snapshot_json(records)
        digest = hashlib.sha256(records_json.encode("utf-8")).hexdigest()
        previous = conn.execute(
            "SELECT id,version FROM coding_freezes WHERE name=? ORDER BY version DESC LIMIT 1", (name,)
        ).fetchone()
        version = int(previous["version"]) + 1 if previous else 1
        cursor = conn.execute(
            "INSERT INTO coding_freezes "
            "(name,version,previous_freeze_id,frozen_by,created_at,records_json,content_sha256) "
            "VALUES (?,?,?,?,?,?,?)",
            (name, version, previous["id"] if previous else None, frozen_by, _now(), records_json, digest),
        )
        return _freeze_row(conn.execute("SELECT * FROM coding_freezes WHERE id=?", (cursor.lastrowid,)).fetchone())


def _freeze_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "version": int(row["version"]),
        "previous_freeze_id": row["previous_freeze_id"],
        "frozen_by": row["frozen_by"],
        "created_at": row["created_at"],
        "content_sha256": row["content_sha256"],
        "records": _loads(row["records_json"], what="coding freeze snapshot"),
    }


def get_freeze(db: StrPath, freeze_id: int) -> dict[str, Any] | None:
    with closing(_connect_read(db)) as conn:
        if not _table_exists(conn, "coding_freezes"):
            return None
        row = conn.execute("SELECT * FROM coding_freezes WHERE id=?", (int(freeze_id),)).fetchone()
        return None if row is None else _freeze_row(row)


def list_freezes(db: StrPath, *, name: str | None = None) -> list[dict[str, Any]]:
    sql, args = "SELECT * FROM coding_freezes", []
    if name is not None:
        sql += " WHERE name=?"
        args.append(_text(name, "freeze name", 200))
    sql += " ORDER BY name,version"
    with closing(_connect_read(db)) as conn:
        if not _table_exists(conn, "coding_freezes"):
            return []
        return [
            {key: value for key, value in _freeze_row(row).items() if key != "records"}
            for row in conn.execute(sql, args).fetchall()
        ]


# ---------------------------------------------------------------------------
# 取数的「读与转」：把各编码员当前填的值对到负责人字段上，算出要写的行、
# 跳过的格和被清空的格。纯函数：不写库、不调接口、不打印，同一份输入
# 永远得到同一份输出（输出按固定顺序排序）。
# ---------------------------------------------------------------------------

#: 来源固定成两把钥匙。不放时间、取数人等会变的信息：存储层判断「要不要
#: 新写一版」是拿新旧两条记录逐字比，来源里只要有一个会变的字段，每次取数
#: 就全是新版本。
SNAPSHOT_SOURCE_KIND = "personal_coding_snapshot"

#: ``_reviewflow_field`` 的投影键，与现有写入方（``_coding_field``）完全一致。
_SNAPSHOT_FIELD_KEYS = ("id", "name", "dtype", "options", "multi_select", "unit")

#: 跳过理由：编码员的维度对不上负责人的字段（选项改过、字段被删、一个
#: 字段对到多个维度），这一格不抄，核对台显示「字段改过，需重核」。
SNAPSHOT_SKIP_DEFINITION_CHANGED = "definition_changed"

#: 跳过理由：值不合负责人字段定义（选项不在列表里、数值不是有限数、
#: 序列化后超出存储层的 1 MB 上限），这一格不抄并报出来。
SNAPSHOT_SKIP_VALUE_INVALID = "value_invalid"

_INTEGER_TEXT = re.compile(r"[+-]?[0-9]+\Z")


def _snapshot_reviewflow_field(field: dict[str, Any]) -> dict[str, Any]:
    """负责人当时的字段定义快照（6 键投影，键序无关：落库按键名排序）。"""
    missing = [key for key in _SNAPSHOT_FIELD_KEYS if key not in field]
    if missing:
        raise ValueError(f"owner field definition is missing keys: {missing}")
    return {key: field[key] for key in _SNAPSHOT_FIELD_KEYS}


def _snapshot_coder_values(store: sqlite3.Connection | StrPath) -> dict[str, dict[int, str]]:
    """读一个编码员库的全部编码值：``{item_key: {dimension_id: text}}``。

    借来的连接上只跑 SELECT，不改 row_factory、不开事务、不关连接；
    路径则走产品现成的批量读取。
    """
    from coscreen import coding

    if isinstance(store, sqlite3.Connection):
        rows = store.execute(
            "SELECT zotero_key, dimension_id, value FROM coding_values").fetchall()
        values: dict[str, dict[int, str]] = {}
        for zotero_key, dimension_id, value in rows:
            values.setdefault(str(zotero_key), {})[int(dimension_id)] = value or ""
        return values
    if not store:
        raise ValueError("snapshot rater store must be a connection or a database path")
    return coding.get_coding_values_all(store)


def _snapshot_consensus_values(
    store: sqlite3.Connection | StrPath | None,
    rater_ids: Sequence[str],
) -> dict[tuple[str, str], Any]:
    """共识库里每格每位评分员的最新记录值：``{(item_key, field_key, rater_id): value}``。

    只读：路径用只读连接打开（缺文件/缺表按无记录处理），借来的连接上
    只跑 SELECT。
    """
    if store is None or not rater_ids:
        return {}
    # One fixed statement: the coders are filtered here rather than in an
    # IN list, so no part of the SQL is ever built at run time.
    sql = (
        "SELECT item_key, field_key, rater_id, value_json FROM ("
        "SELECT item_key, field_key, rater_id, value_json, version, "
        "ROW_NUMBER() OVER (PARTITION BY item_key, field_key, rater_id "
        "ORDER BY version DESC) AS latest "
        "FROM coding_rater_records"
        ") WHERE latest=1"
    )
    if isinstance(store, sqlite3.Connection):
        if not _table_exists(store, "coding_rater_records"):
            return {}
        rows = store.execute(sql).fetchall()
    else:
        if not Path(store).is_file():
            return {}
        with closing(_connect_read(store)) as conn:
            if not _table_exists(conn, "coding_rater_records"):
                return {}
            rows = conn.execute(sql).fetchall()
    wanted = {str(rater_id) for rater_id in rater_ids}
    result: dict[tuple[str, str, str], Any] = {}
    for item_key, field_key, rater_id, raw_value in rows:
        if str(rater_id) in wanted:
            result[(str(item_key), str(field_key), str(rater_id))] = _loads(
                raw_value, what="coder record value")
    return result


def _snapshot_has_value(value: Any) -> bool:
    """共识库记录里是否存着值：只把「未填」的标记当空，数值 0 也是值。"""
    return value is not None and value != "" and value != []


def _snapshot_convert_value(field: dict[str, Any], text: str) -> tuple[Any, str | None]:
    """编码员库里的文字值 -> 共识库要的规范形状；不合负责人定义时返回理由。"""
    dtype = field["dtype"]
    if dtype == "choice":
        options = list(field["options"])
        if field["multi_select"]:
            from coscreen import coding

            parts = text.split(coding.VALUE_SEPARATOR)
            if not parts or any(not part or part not in options for part in parts) \
                    or len(set(parts)) != len(parts):
                return None, SNAPSHOT_SKIP_VALUE_INVALID
            return list(parts), None
        if text not in options:
            return None, SNAPSHOT_SKIP_VALUE_INVALID
        return text, None
    if dtype == "numeric":
        try:
            number = float(text)
        except (TypeError, ValueError, OverflowError):
            return None, SNAPSHOT_SKIP_VALUE_INVALID
        if not math.isfinite(number):
            return None, SNAPSHOT_SKIP_VALUE_INVALID
        if _INTEGER_TEXT.match(text):
            return int(text), None
        return number, None
    return text, None


def plan_personal_coding_snapshot(
    item_keys: Sequence[str],
    raters: Sequence[dict[str, Any]],
    owner_fields: Sequence[dict[str, Any]],
    *,
    consensus_store: sqlite3.Connection | StrPath | None = None,
) -> dict[str, Any]:
    """读出各编码员当前填的值，算出抄进共识库要写的行和要跳过/报空的格。

    参数：

    - ``item_keys``：要取的文献键清单（保持一次去重，顺序不影响输出）。
    - ``raters``：每位编码员一条，``{"rater_id", "store", "dimension_mapping",
      "mapping_issues"}``。``store`` 是该编码员自己的库（连接或路径）；
      ``dimension_mapping`` 是「编码员的维度 id -> 负责人的字段编号」的对应
      关系（现成对应关系算出来的那份）；``mapping_issues`` 是同一来源的
      问题清单（``{"field_id", "reason"}``）。
    - ``owner_fields``：负责人的字段定义（``field_rows``/``list_dimensions``
      的形状；带 ``field_id`` 时以它为字段编号，否则用本地 ``id``）。
    - ``consensus_store``：共识库（连接或路径），只读——用来发现「编码员
      后来清空的格」；省略时 ``cleared`` 恒为空。

    输出三份清单（都按 ``(rater_id, item_key, field_key)`` 排序）：

    - ``rows``：要写的行，``{"item_key", "field_key", "rater_id", "value",
      "source", "rationale"}``，``source`` 固定两把钥匙，``rationale`` 恒空串；
    - ``skipped``：``{"item_key", "field_key", "rater_id", "reason"}``，
      理由见 :data:`SNAPSHOT_SKIP_DEFINITION_CHANGED` /
      :data:`SNAPSHOT_SKIP_VALUE_INVALID`；
    - ``cleared``：``{"item_key", "field_key", "rater_id"}``——共识库里原来
      有值、编码员库里现在空了的格。

    对不上优先于被清空：维度对不上的格一律进 ``skipped``，不做清空判定。
    只抄非空值：编码员没填的格既不进 ``rows``，也不进 ``cleared``（除非
    共识库里原来有值）。
    """
    keys: list[str] = []
    for raw_key in item_keys:
        key = str(raw_key)
        if not key:
            raise ValueError("item keys must be non-empty strings")
        if key not in keys:
            keys.append(key)
    fields_by_key: dict[str, dict[str, Any]] = {}
    for field in owner_fields:
        field_key = str(field.get("field_id") or field["id"])
        if field_key in fields_by_key:
            raise ValueError("owner fields must have unique field keys")
        fields_by_key[field_key] = field
    ordered_keys = sorted(fields_by_key)

    rater_ids: list[str] = []
    per_rater: list[tuple[str, dict[str, dict[int, str]], set[str], dict[int, str]]] = []
    for entry in raters:
        rater_id = str(entry["rater_id"])
        if not rater_id:
            raise ValueError("rater IDs must be non-empty strings")
        if rater_id in rater_ids:
            raise ValueError("rater IDs must be unique")
        rater_ids.append(rater_id)
        values = _snapshot_coder_values(entry["store"])
        mapping = entry.get("dimension_mapping") or {}
        dims_by_field: dict[str, list[int]] = {}
        for dimension_id, field_key in mapping.items():
            dims_by_field.setdefault(str(field_key), []).append(int(dimension_id))
        issue_fields = {str(issue["field_id"]) for issue in (entry.get("mapping_issues") or [])}
        per_rater.append((rater_id, values, issue_fields, dims_by_field))

    consensus_values = _snapshot_consensus_values(consensus_store, sorted(set(rater_ids)))

    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    cleared: list[dict[str, Any]] = []
    for rater_id, values, issue_fields, dims_by_field in per_rater:
        for field_key in ordered_keys:
            dims = dims_by_field.get(field_key, [])
            ambiguous = len(dims) > 1
            unmapped = not dims and field_key in issue_fields
            reviewflow_field = _snapshot_reviewflow_field(fields_by_key[field_key])
            source = {"kind": SNAPSHOT_SOURCE_KIND, "_reviewflow_field": reviewflow_field}
            for item_key in keys:
                if ambiguous or unmapped:
                    skipped.append({
                        "item_key": item_key, "field_key": field_key,
                        "rater_id": rater_id, "reason": SNAPSHOT_SKIP_DEFINITION_CHANGED,
                    })
                    continue
                if not dims:
                    # 编码员那边根本没有这个维度、对应关系来源也没报问题：
                    # 无从判断是没填还是字段缺失，不产任何一格。
                    continue
                text = values.get(item_key, {}).get(dims[0], "")
                if not text:
                    if _snapshot_has_value(consensus_values.get((item_key, field_key, rater_id))):
                        cleared.append({
                            "item_key": item_key, "field_key": field_key, "rater_id": rater_id,
                        })
                    continue
                value, reason = _snapshot_convert_value(fields_by_key[field_key], text)
                if reason is None:
                    try:
                        _json(value)
                        _json(source)
                    except ValueError:
                        reason = SNAPSHOT_SKIP_VALUE_INVALID
                if reason is not None:
                    skipped.append({
                        "item_key": item_key, "field_key": field_key,
                        "rater_id": rater_id, "reason": reason,
                    })
                    continue
                rows.append({
                    "item_key": item_key, "field_key": field_key, "rater_id": rater_id,
                    "value": value, "source": source, "rationale": "",
                })
    sort_key = lambda row: (row["rater_id"], row["item_key"], row["field_key"])  # noqa: E731
    rows.sort(key=sort_key)
    skipped.sort(key=lambda row: (row["rater_id"], row["item_key"], row["field_key"], row["reason"]))
    cleared.sort(key=sort_key)
    return {"rows": rows, "skipped": skipped, "cleared": cleared}
