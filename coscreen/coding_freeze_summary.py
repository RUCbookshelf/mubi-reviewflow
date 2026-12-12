"""Paged reads of coding freezes with per-version snapshot summaries.

The plain freeze list has to parse every version's whole snapshot only to
throw the records away. This module keeps the page query to the small
columns, counts the filtered total with its own fixed statement, and parses
the snapshot of each version on the page alone to count its records, items
and fields. All statements are fixed text; values travel as parameters.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

StrPath = str | Path

#: 冻结列表永远按「名字、第几版」排序，与存储层的普通列表读一致。
_PAGE_ALL_SQL = (
    "SELECT id,name,version,previous_freeze_id,frozen_by,created_at,content_sha256"
    " FROM coding_freezes ORDER BY name,version LIMIT ? OFFSET ?"
)
_PAGE_NAME_SQL = (
    "SELECT id,name,version,previous_freeze_id,frozen_by,created_at,content_sha256"
    " FROM coding_freezes WHERE name=? ORDER BY name,version LIMIT ? OFFSET ?"
)
_COUNT_ALL_SQL = "SELECT COUNT(*) FROM coding_freezes"
_COUNT_NAME_SQL = "SELECT COUNT(*) FROM coding_freezes WHERE name=?"
#: 大字段 records_json 不进翻页语句，只在算三个数时按编号单独读。
_SNAPSHOT_SQL = "SELECT records_json FROM coding_freezes WHERE id=?"
_TABLE_SQL = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='coding_freezes'"

#: 冻结名字的校验口径与存储层写路径一致：去掉首尾空白后 1 到 200 字。
FREEZE_NAME_LIMIT = 200

#: 一页的默认大小、上限和起点；查询参数越界的 422 由接口层的参数检查负责，
#: 这里只做直接调用时的同口径兜底。
DEFAULT_OFFSET = 0
DEFAULT_LIMIT = 50
MAX_LIMIT = 100


def list_freeze_summaries(
    db: StrPath,
    *,
    name: str | None = None,
    offset: int = DEFAULT_OFFSET,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """One page of frozen versions plus the filtered total before paging.

    Each row keeps the established freeze columns in their order and gains
    ``n_records`` (records in the snapshot), ``n_items`` (distinct item keys)
    and ``n_fields`` (distinct field keys). A store whose coding tables were
    never written answers with an empty page, like the plain list read.
    """
    if name is not None:
        name = _freeze_name(name)
    offset = _offset_value(offset)
    limit = _limit_value(limit)
    file = Path(db)
    if not file.is_file():
        raise FileNotFoundError(str(file))
    with closing(_connect_read(file)) as conn:
        if not _frozen_table_exists(conn):
            return {"freezes": [], "total": 0}
        if name is None:
            rows = conn.execute(_PAGE_ALL_SQL, (limit, offset)).fetchall()
            total = int(conn.execute(_COUNT_ALL_SQL).fetchone()[0])
        else:
            rows = conn.execute(_PAGE_NAME_SQL, (name, limit, offset)).fetchall()
            total = int(conn.execute(_COUNT_NAME_SQL, (name,)).fetchone()[0])
        freezes = [_summary_row(conn, row) for row in rows]
    return {"freezes": freezes, "total": total}


def _connect_read(file: Path) -> sqlite3.Connection:
    """Read-only connection; never runs DDL and never creates a file."""
    conn = sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _frozen_table_exists(conn: sqlite3.Connection) -> bool:
    return conn.execute(_TABLE_SQL).fetchone() is not None


def _summary_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    records = _snapshot_records(conn, int(row["id"]))
    item_keys = set()
    field_keys = set()
    for record in records:
        item_keys.add(record["item_key"])
        field_keys.add(record["field_key"])
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "version": int(row["version"]),
        "previous_freeze_id": row["previous_freeze_id"],
        "frozen_by": row["frozen_by"],
        "created_at": row["created_at"],
        "content_sha256": row["content_sha256"],
        "n_records": len(records),
        "n_items": len(item_keys),
        "n_fields": len(field_keys),
    }


def _snapshot_records(conn: sqlite3.Connection, freeze_id: int) -> list[dict[str, Any]]:
    row = conn.execute(_SNAPSHOT_SQL, (freeze_id,)).fetchone()
    if row is None:
        raise ValueError("coding freeze snapshot row is missing")
    return _parse_snapshot(row["records_json"])


def _parse_snapshot(raw: Any) -> list[dict[str, Any]]:
    """快照 JSON 的受控解析：库内数据损坏译成 ValueError，接口层据此回 400。"""
    try:
        records = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Stored coding freeze snapshot is not valid JSON; the coding store needs repair."
        ) from exc
    if not isinstance(records, list):
        raise ValueError(
            "Stored coding freeze snapshot must be a JSON array; the coding store needs repair."
        )
    for record in records:
        if not isinstance(record, dict) or "item_key" not in record or "field_key" not in record:
            raise ValueError(
                "Stored coding freeze snapshot must be a JSON array of records with"
                " item and field keys; the coding store needs repair."
            )
    return records


def _freeze_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("freeze name must be text")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > FREEZE_NAME_LIMIT:
        raise ValueError(f"freeze name must contain 1 to {FREEZE_NAME_LIMIT} characters")
    return cleaned


def _offset_value(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("offset must be a whole number")
    if value < 0:
        raise ValueError("offset must not be negative")
    return value


def _limit_value(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be a whole number")
    if value < 1 or value > MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    return value
