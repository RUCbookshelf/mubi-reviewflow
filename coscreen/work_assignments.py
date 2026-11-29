"""Transaction-bound audit ledger for explicit report work assignments.

This module does not authenticate users or grant access to reports.  Callers must
resolve membership, stage permissions and eligible canonical report IDs inside
their protected task transaction before calling it.  It deliberately performs
no path-based database opens or commits.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable


class AssignmentError(ValueError):
    pass


def _connection(conn: sqlite3.Connection) -> None:
    if not isinstance(conn, sqlite3.Connection) or not conn.in_transaction:
        raise RuntimeError("assignment ledger requires an active caller transaction")


def initialize(conn: sqlite3.Connection) -> None:
    _connection(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS work_assignment_events (
        revision INTEGER PRIMARY KEY AUTOINCREMENT,
        assignment_id TEXT NOT NULL, event TEXT NOT NULL CHECK(event IN ('assign','revoke')),
        actor TEXT NOT NULL, recipient TEXT NOT NULL,
        stage TEXT NOT NULL CHECK(stage IN ('screen','fulltext','coding')),
        scope_kind TEXT NOT NULL CHECK(scope_kind IN ('sources','sample')),
        source_ids TEXT NOT NULL, report_ids TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS work_assignment_identity ON work_assignment_events(assignment_id,revision)")
    conn.execute("""CREATE TABLE IF NOT EXISTS work_assignment_receipts (
        request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result_json TEXT NOT NULL
    )""")


def _items(values: Iterable[str], name: str) -> list[str]:
    if isinstance(values, (str, bytes)):
        raise AssignmentError(f"{name} must be a collection")
    result = list(values)
    if not result or any(not isinstance(x, str) or not x.strip() or x != x.strip() for x in result):
        raise AssignmentError(f"{name} must contain nonempty IDs")
    return sorted(set(result))


def assign(conn: sqlite3.Connection, *, actor: str, recipient: str, stage: str,
           scope_kind: str, source_ids: Iterable[str], report_ids: Iterable[str],
           eligible_report_ids: Iterable[str]) -> dict:
    """Append a snapshot; caller supplies its already-authorized eligible set."""
    _connection(conn)
    if not isinstance(actor, str) or not actor.strip() or not isinstance(recipient, str) or not recipient.strip():
        raise AssignmentError("actor and recipient are required")
    if stage not in ("screen", "fulltext", "coding") or scope_kind not in ("sources", "sample"):
        raise AssignmentError("invalid stage or scope")
    reports = _items(report_ids, "report_ids")
    eligible = set(_items(eligible_report_ids, "eligible_report_ids"))
    if not set(reports) <= eligible:
        raise AssignmentError("reports must be authorized and eligible")
    sources = _items(source_ids, "source_ids") if scope_kind == "sources" else []
    if scope_kind == "sample" and list(source_ids):
        raise AssignmentError("sample assignments cannot include source IDs")
    assignment_id = uuid.uuid4().hex
    cursor = conn.execute("""INSERT INTO work_assignment_events
        (assignment_id,event,actor,recipient,stage,scope_kind,source_ids,report_ids)
        VALUES (?, 'assign', ?, ?, ?, ?, ?, ?)""",
        (assignment_id, actor, recipient, stage, scope_kind,
         json.dumps(sources, ensure_ascii=False), json.dumps(reports, ensure_ascii=False)))
    return {"assignment_id": assignment_id, "revision": cursor.lastrowid,
            "recipient": recipient, "stage": stage, "scope_kind": scope_kind,
            "source_ids": sources, "report_ids": reports}


def revoke(conn: sqlite3.Connection, *, actor: str, assignment_id: str,
           expected_revision: int) -> dict:
    _connection(conn)
    if not isinstance(actor, str) or not actor.strip():
        raise AssignmentError("actor is required")
    row = conn.execute("""SELECT revision,event,recipient,stage,scope_kind,source_ids,report_ids
        FROM work_assignment_events WHERE assignment_id=? ORDER BY revision DESC LIMIT 1""",
        (assignment_id,)).fetchone()
    if row is None or row[0] != expected_revision or row[1] != "assign":
        raise AssignmentError("assignment changed or does not exist")
    cursor = conn.execute("""INSERT INTO work_assignment_events
        (assignment_id,event,actor,recipient,stage,scope_kind,source_ids,report_ids)
        VALUES (?, 'revoke', ?, ?, ?, ?, ?, ?)""", (assignment_id, actor, *row[2:]))
    return {"assignment_id": assignment_id, "revision": cursor.lastrowid, "revoked": True}


def active_report_ids(conn: sqlite3.Connection, *, recipient: str, stage: str,
                      eligible_report_ids: Iterable[str]) -> set[str]:
    """Union snapshots, intersecting current eligibility to exclude withdrawals."""
    _connection(conn)
    eligible = set(eligible_report_ids)
    rows = conn.execute("""SELECT e.report_ids FROM work_assignment_events e
        WHERE e.recipient=? AND e.stage=? AND e.event='assign'
        AND NOT EXISTS (SELECT 1 FROM work_assignment_events n
                        WHERE n.assignment_id=e.assignment_id AND n.revision>e.revision)""",
        (recipient, stage))
    return {key for row in rows for key in json.loads(row[0]) if key in eligible}


def history(conn: sqlite3.Connection, *, recipient: str, stage: str) -> list[dict]:
    """Return events for one recipient and stage; authorization is the caller's job."""
    _connection(conn)
    rows = conn.execute("""SELECT revision,assignment_id,event,actor,recipient,stage,
        scope_kind,source_ids,report_ids,created_at FROM work_assignment_events
        WHERE recipient=? AND stage=? ORDER BY revision""", (recipient, stage))
    names = ('revision', 'assignment_id', 'event', 'actor', 'recipient', 'stage',
             'scope_kind', 'source_ids', 'report_ids', 'created_at')
    result = []
    for row in rows:
        item = dict(zip(names, row))
        item['source_ids'] = json.loads(item['source_ids'])
        item['report_ids'] = json.loads(item['report_ids'])
        result.append(item)
    return result
