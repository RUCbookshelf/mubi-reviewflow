"""Retire free-text decision tags without touching bibliographic or coding metadata."""
from __future__ import annotations

import json
import sqlite3


def clean_event(event: dict) -> dict:
    """Project only the retired part of a screening event, including prior imports."""
    if event.get("stage") not in ("screen", "fulltext"):
        return event
    cleaned = event.copy()
    for key in ("before", "after"):
        value = event.get(key)
        if isinstance(value, dict) and "tags" in value and isinstance(value["tags"], (str, type(None))):
            cleaned[key] = {k: v for k, v in value.items() if k != "tags"}
    if isinstance(event.get("origin"), dict):
        cleaned["origin"] = clean_event(event["origin"])
    return cleaned


def clean_private_history(conn: sqlite3.Connection, *, dry_run: bool = False) -> int:
    """Clean a member library in the caller's transaction. Never edit sealed votes here."""
    try:
        return _clean_history(conn, dry_run)
    except (ValueError, TypeError, AttributeError, RecursionError) as exc:
        # Fail closed and leave the caller's transaction free to roll back.
        raise sqlite3.DatabaseError("Invalid legacy tag history") from exc


def _clean_history(conn: sqlite3.Connection, dry_run: bool) -> int:
    from coscreen import research_trace, screening_rounds

    if not conn.in_transaction:
        raise RuntimeError("A tag migration requires an active transaction")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    changed = 0
    for table in ("personal_report_labels", "personal_catalog_previews", "personal_catalog_receipts"):
        if table in tables:
            if dry_run:
                return 1
            conn.execute(f"DROP TABLE {table}")
            changed += 1
    if "workflow_screen_rounds" in tables:
        for row_id, raw in conn.execute("SELECT id, snapshot_json FROM workflow_screen_rounds"):
            baseline = json.loads(raw)
            updates = {}
            for key, text in baseline.items():
                item = json.loads(text)
                if item.get("tags"):
                    updates[key] = screening_rounds.fingerprint(item)
            if updates:
                if dry_run:
                    return 1
                baseline.update(updates)
                conn.execute("UPDATE workflow_screen_rounds SET snapshot_json=? WHERE id=?",
                             (json.dumps(baseline, ensure_ascii=False), row_id))
                changed += 1
    if "trace_events" in tables:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(trace_events)")}
        origin_column = "origin_json" if "origin_json" in columns else "NULL"
        rows = conn.execute(
            f"SELECT sequence,stage,before_json,after_json,{origin_column} FROM trace_events "
            "WHERE stage IN ('screen','fulltext') AND "
            f"(instr(before_json, ?) OR instr(after_json, ?) OR instr({origin_column}, ?))",
            ('"tags"',) * 3)
        for seq, stage, before, after, origin in rows:
            record = {"stage": stage, "before": json.loads(before) if before else None,
                      "after": json.loads(after) if after else None,
                      "origin": json.loads(origin) if origin else None}
            clean = clean_event(record)
            if clean == record:
                continue
            if clean["origin"] == record["origin"] and not any(
                    isinstance(record[k], dict) and record[k].get("tags") for k in ("before", "after")):
                continue
            if dry_run:
                return 1
            for key, column in (("before", "before_json"), ("after", "after_json")):
                if clean[key] != record[key]:
                    conn.execute(f"UPDATE trace_events SET {column}=? WHERE sequence=?",
                                 (research_trace._json(clean[key]), seq))
            if clean["origin"] != record["origin"]:
                conn.execute("UPDATE trace_events SET origin_json=?, origin_sha256=? WHERE sequence=?",
                             (research_trace._json(clean["origin"], limit=research_trace._MAX_ORIGIN_JSON_BYTES),
                              research_trace.origin_event_sha256(clean["origin"]), seq))
            changed += 1
    return changed
