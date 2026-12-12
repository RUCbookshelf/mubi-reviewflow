"""Read-side computation for the coding review console's read endpoints.

The console needs three read-only answers: whether the signed-in member may
open the console at all, one page of the per-item cell table, and the id list
of latest consensus records for the freeze dialog. All three read the same
tables, so this module reads each table once per request with a small fixed
number of statements and filters by item in Python - never one query per
cell.

No authorization and no routing live here: callers pass an already-authorized
shared store path plus the owner's field definitions. A store without the
coding tables yet (a new or non-team task) reads as empty and every item
reports ``not_started``.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from coscreen import coding_consensus

StrPath = str | Path

#: Cell states. For a single cell the first matching judgment wins with the
#: ``consensus`` branch (a saved consensus that still cites each coder's
#: latest record) decided before ``disagreement`` - a reconciled cell stays
#: reconciled even when the coders disagreed; ``stale`` covers the saved
#: consensus whose citations moved on. The console ranks a whole item's cells
#: for display in this order, which is separate from the judgment order.
ITEM_STATUS_PRIORITY = (
    "revision_mismatch", "disagreement", "stale",
    "pending_review", "not_started", "consensus",
)

#: Projection keys shared by the owner's current definitions and the
#: snapshot embedded in each record's source; dict equality of these keys
#: decides ``revision_mismatch`` (same projection as the storage layer).
FIELD_KEYS = ("id", "name", "dtype", "options", "multi_select", "unit")


def _open_read(path: StrPath) -> sqlite3.Connection:
    """One read-only connection for the whole request (tests count via this)."""
    return coding_consensus._connect_read(path)


def field_definitions(fields: list[dict] | None) -> dict[str, dict]:
    """Owner field definitions keyed by their string id (None counts as empty)."""
    return {str(field["id"]): {key: field[key] for key in FIELD_KEYS}
            for field in (fields or [])}


def read_cell_table(path: StrPath) -> dict[str, Any]:
    """Read the shared coding tables once and index them for Python filtering.

    Returns every cell's latest rater records, its latest consensus record,
    and the consensus citations, keyed by ``(item_key, field_key)``. A store
    that does not exist yet, or that has none of the coding tables, reads as
    empty instead of failing: the console shows an untouched task.
    """
    try:
        conn = _open_read(path)
    except FileNotFoundError:
        return {"coders": [], "raters": {}, "consensus": {}, "citations": {}}
    with closing(conn):
        if not (coding_consensus._table_exists(conn, "coding_rater_records")
                and coding_consensus._table_exists(conn, "coding_consensus_records")
                and coding_consensus._table_exists(conn, "coding_consensus_sources")):
            return {"coders": [], "raters": {}, "consensus": {}, "citations": {}}
        raters: dict[tuple[str, str], list[dict]] = {}
        for row in conn.execute(
            "SELECT id, item_key, field_key, rater_id, version, value_json,"
            " source_json, created_at FROM coding_rater_records r"
            " WHERE r.version = (SELECT MAX(x.version) FROM coding_rater_records x"
            " WHERE x.item_key = r.item_key AND x.field_key = r.field_key"
            " AND x.rater_id = r.rater_id)"
        ):
            raters.setdefault((row["item_key"], row["field_key"]), []).append({
                "record_id": int(row["id"]),
                "rater_id": row["rater_id"],
                "version": int(row["version"]),
                "value": json.loads(row["value_json"]),
                "value_key": json.dumps(json.loads(row["value_json"]),
                                        sort_keys=True, ensure_ascii=False),
                "field_snapshot": _field_snapshot(row["source_json"]),
                "created_at": row["created_at"],
            })
        consensus: dict[tuple[str, str], dict] = {}
        for row in conn.execute(
            "SELECT id, item_key, field_key, version, reconciler_id,"
            " value_json, rationale, source_json, created_at"
            " FROM coding_consensus_records c"
            " WHERE c.version = (SELECT MAX(x.version) FROM coding_consensus_records x"
            " WHERE x.item_key = c.item_key AND x.field_key = c.field_key)"
        ):
            consensus[(row["item_key"], row["field_key"])] = {
                "id": int(row["id"]),
                "version": int(row["version"]),
                "reconciler_id": row["reconciler_id"],
                "value": json.loads(row["value_json"]),
                "rationale": row["rationale"],
                "field_snapshot": _field_snapshot(row["source_json"]),
                "created_at": row["created_at"],
            }
        citations: dict[int, set[int]] = {}
        for row in conn.execute(
            "SELECT consensus_id, rater_record_id FROM coding_consensus_sources"
        ):
            citations.setdefault(int(row["consensus_id"]), set()).add(
                int(row["rater_record_id"]))
        coders = sorted({record["rater_id"]
                         for cell in raters.values() for record in cell})
        return {"coders": coders, "raters": raters,
                "consensus": consensus, "citations": citations}


def _field_snapshot(source_json: str) -> dict | None:
    """The embedded owner field definition, or None when it cannot be read.

    A source that no longer parses or that carries no ``_reviewflow_field``
    can never equal the current definition, so the cell reports
    ``revision_mismatch`` - the same answer the shared worklist gives.
    """
    try:
        source = json.loads(source_json)
    except ValueError:
        return None
    if isinstance(source, dict):
        snapshot = source.get("_reviewflow_field")
        return snapshot if isinstance(snapshot, dict) else None
    return None


def cell_status(*, raters: list[dict], consensus: dict | None,
                citations: dict[int, set[int]], definition: dict) -> str:
    """Judge one cell from what the tables already hold.

    Order follows the shared coding worklist (field changed, then the
    consensus branches, then coder values), with ``stale`` added: a saved
    consensus whose cited records are no longer each coder's latest one.
    """
    mismatch = any(record["field_snapshot"] != definition for record in raters)
    mismatch |= bool(consensus and consensus["field_snapshot"] != definition)
    if mismatch:
        return "revision_mismatch"
    if consensus is not None:
        current_ids = {record["record_id"] for record in raters}
        if citations.get(consensus["id"], set()) == current_ids:
            return "consensus"
        return "stale"
    if len({record["value_key"] for record in raters}) > 1:
        return "disagreement"
    return "pending_review" if raters else "not_started"


def _rater_rows(cell_raters: list[dict]) -> list[dict]:
    """Latest records of one cell, per coder sorted by account id, no source."""
    return [{"rater_id": record["rater_id"], "record_id": record["record_id"],
             "version": record["version"], "value": record["value"],
             "created_at": record["created_at"]}
            for record in sorted(cell_raters, key=lambda r: r["rater_id"])]


def build_items(queue_rows: list[dict], definitions: dict[str, dict],
                table: dict[str, Any],
                display_name: Callable[[object], str]) -> list[dict]:
    """Project the queue rows into the console's per-item cell table.

    Every queue row is classified (statuses must be known for the whole
    queue before a filtered page can be counted), so callers slice the page
    afterwards. ``unfilled_by_coder`` counts the task's fields without a
    latest record from that coder in this item.
    """
    items = []
    for row in queue_rows:
        item_key = row["zotero_key"]
        cells = []
        statuses = []
        unfilled = {coder: 0 for coder in table["coders"]}
        for field_key, definition in definitions.items():
            cell_raters = table["raters"].get((item_key, field_key), [])
            cell_consensus = table["consensus"].get((item_key, field_key))
            status = cell_status(raters=cell_raters, consensus=cell_consensus,
                                 citations=table["citations"],
                                 definition=definition)
            statuses.append(status)
            for coder in unfilled:
                if not any(record["rater_id"] == coder for record in cell_raters):
                    unfilled[coder] += 1
            consensus_row = None
            if cell_consensus is not None:
                consensus_row = {
                    "id": cell_consensus["id"],
                    "version": cell_consensus["version"],
                    "value": cell_consensus["value"],
                    "rationale": cell_consensus["rationale"],
                    "reconciler_id": cell_consensus["reconciler_id"],
                    "reconciler_name": display_name(cell_consensus["reconciler_id"]),
                    "rater_record_ids": sorted(
                        table["citations"].get(cell_consensus["id"], set())),
                    "created_at": cell_consensus["created_at"],
                }
            cells.append({
                "field_key": field_key,
                "name": definition["name"],
                "dtype": definition["dtype"],
                "options": definition["options"],
                "multi_select": definition["multi_select"],
                "unit": definition["unit"],
                "status": status,
                "raters": _rater_rows(cell_raters),
                "consensus": consensus_row,
            })
        items.append({
            "item_key": item_key,
            "title": row.get("title"),
            "year": row.get("year"),
            "status": next((state for state in ITEM_STATUS_PRIORITY
                            if state in statuses), "not_started"),
            "unfilled_by_coder": unfilled,
            "fields": cells,
        })
    return items


def latest_consensus_cells(queue_rows: list[dict], definitions: dict[str, dict],
                           table: dict[str, Any]) -> list[dict]:
    """One entry per cell that has a latest consensus, for the freeze dialog.

    Ids only, never values; ``is_stale`` flags a consensus whose cited coder
    records are no longer each coder's latest revision. Ordered by item key
    then field key.
    """
    cells = []
    for row in queue_rows:
        item_key = row["zotero_key"]
        for field_key in definitions:
            consensus = table["consensus"].get((item_key, field_key))
            if consensus is None:
                continue
            current_ids = {record["record_id"] for record in
                           table["raters"].get((item_key, field_key), [])}
            cells.append({
                "item_key": item_key,
                "field_key": field_key,
                "consensus_id": consensus["id"],
                "is_stale": table["citations"].get(
                    consensus["id"], set()) != current_ids,
            })
    cells.sort(key=lambda cell: (cell["item_key"], cell["field_key"]))
    return cells
