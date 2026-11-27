"""Bounded task-package representation of the task's search state."""
from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from coscreen import search_strategy

FEATURE = "search_state"
DB_MEMBER = "search/search_strategies.sqlite3"
STATE_MEMBER = "search/living_review.json"
BACKUP_MEMBER = "search/living_review.json.bak"
MEMBERS = {DB_MEMBER, STATE_MEMBER, BACKUP_MEMBER}
MAX_STATE_BYTES = 8 * 1024 * 1024
_CONFIG = re.compile(r"(?:password|passwd|secret|token|credential|authorization|cookie|session|api.?key|access.?key|endpoint|base.?url)", re.I)
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


def _bounded_walk(value, *, check_configuration: bool) -> None:
    pending = [(value, 0)]
    visited = 0
    while pending:
        item, depth = pending.pop()
        visited += 1
        if depth > 128 or visited > 200_000:
            raise ValueError("search_state_too_complex")
        if isinstance(item, dict):
            for key, child in item.items():
                if check_configuration and _CONFIG.search(key):
                    raise ValueError("search_state_configuration_unsupported")
                pending.append((child, depth + 1))
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
        elif check_configuration and isinstance(item, str) and _JWT.search(item):
            raise ValueError("search_state_configuration_unsupported")


def validate_state(raw: bytes, parse_json) -> None:
    value = parse_json(raw)
    if not isinstance(value, dict) or not set(value).issubset({"search_records", "history", "eric_scan"}):
        raise ValueError("search_state_fields_unsupported")
    _bounded_walk(value, check_configuration=True)
    if "search_records" in value and not isinstance(value["search_records"], list):
        raise ValueError("search_state_invalid")
    if "history" in value and not isinstance(value["history"], list):
        raise ValueError("search_state_invalid")
    if "eric_scan" in value and not isinstance(value["eric_scan"], dict):
        raise ValueError("search_state_invalid")
    if any(not isinstance(record, (dict, str)) for record in value.get("search_records", [])):
        raise ValueError("search_state_invalid")
    if any(not isinstance(entry, dict) for entry in value.get("history", [])):
        raise ValueError("search_state_invalid")


def _schema_objects(*, legacy: bool, upgraded: bool) -> dict:
    schema = search_strategy._SCHEMA
    if legacy:
        schema = schema.replace("  cursor_revision INTEGER NOT NULL DEFAULT 0,\n", "")
    with closing(sqlite3.connect(":memory:")) as expected:
        expected.executescript(schema)
        expected.executescript(search_strategy._IMMUTABLE_SQL)
        if upgraded:
            expected.execute("ALTER TABLE search_strategies ADD COLUMN cursor_revision INTEGER NOT NULL DEFAULT 0")
        return {(kind, name): " ".join(sql.split()) for kind, name, sql in expected.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}


def validate_database(path: Path, parse_json) -> None:
    """Accept known v1, v2 and v3 schemas without modifying the database."""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("search_database_invalid")
            marker = db.execute("SELECT value FROM search_strategy_meta WHERE key='schema_version'").fetchone()
            if marker is None or marker[0] not in ("1", "2", "3"):
                raise ValueError("search_database_schema_unsupported")
            actual = {(kind, name): " ".join((sql or "").split()) for kind, name, sql in db.execute(
                "SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
            # v1 predates both cursor_revision and the quality tables. v2
            # existed both with and without the initial quality extension; v3
            # additionally contains search_quality_run_records. Compare full
            # sqlite_master definitions for every recognized layout.
            def without_quality(objects):
                return {key: value for key, value in objects.items()
                        if not key[1].startswith("search_quality_")}

            def without_run_records(objects):
                return {key: value for key, value in objects.items()
                        if key[1] not in {"search_quality_run_records",
                                          "search_quality_run_records_idx"}}

            legacy = _schema_objects(legacy=True, upgraded=False)
            current = _schema_objects(legacy=False, upgraded=False)
            upgraded = _schema_objects(legacy=True, upgraded=True)
            if marker[0] == "1":
                candidates = [without_quality(legacy)]
            elif marker[0] == "2":
                candidates = [without_quality(current), without_quality(upgraded),
                              without_run_records(current), without_run_records(upgraded)]
            else:
                candidates = [current, upgraded]
            if actual not in candidates:
                raise ValueError("search_database_schema_unsupported")
            if db.execute("SELECT 1 FROM search_strategies s LEFT JOIN search_strategy_snapshots p ON p.id=s.snapshot_id WHERE s.snapshot_id IS NOT NULL AND p.id IS NULL LIMIT 1").fetchone():
                raise ValueError("search_snapshot_reference_invalid")
            if db.execute("SELECT COUNT(*) FROM search_strategy_snapshots WHERE is_current=1").fetchone()[0] > 1:
                raise ValueError("search_current_snapshot_invalid")
            if db.execute("SELECT 1 FROM search_strategy_snapshots WHERE is_current NOT IN (0,1) LIMIT 1").fetchone():
                raise ValueError("search_current_snapshot_invalid")
            for pico_json, strategies_json, counts_json, digest in db.execute(
                    "SELECT pico_json,strategies_json,counts_json,content_sha256 FROM search_strategy_snapshots"):
                try:
                    pico = parse_json(pico_json)
                    strategies = parse_json(strategies_json)
                    counts = parse_json(counts_json)
                    if not isinstance(pico, list) or not isinstance(strategies, list) or not isinstance(counts, dict):
                        raise ValueError("search_snapshot_invalid")
                    for value in (pico, strategies, counts):
                        _bounded_walk(value, check_configuration=False)
                    canonical = search_strategy._canonical(pico, strategies).encode("utf-8")
                except (ValueError, TypeError, UnicodeEncodeError, RecursionError) as exc:
                    raise ValueError("search_snapshot_invalid") from exc
                if hashlib.sha256(canonical).hexdigest() != digest:
                    raise ValueError("search_snapshot_checksum_mismatch")
    except sqlite3.DatabaseError as exc:
        raise ValueError("search_database_invalid") from exc


def backup_status(database: Path | None, backup: bytes | None) -> str:
    if database is None:
        return "available" if backup is not None else "not_required"
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT backup_sha256 FROM search_strategy_migrations WHERE backup_sha256 <> '' ORDER BY id DESC LIMIT 1").fetchone()
    except sqlite3.DatabaseError as exc:
        raise ValueError("search_database_invalid") from exc
    if row is None:
        return "available" if backup is not None else "not_required"
    if backup is None:
        return "missing"
    if hashlib.sha256(backup).hexdigest() != row[0]:
        raise ValueError("search_backup_checksum_mismatch")
    return "available"
