"""Transactional personal report labels; caller must enforce access and scope.

The caller holds the authoritative task/team read barrier through projection
revalidation and this module's commit. Neither this module nor a preview token
grants task access. Store labels and receipts in the actor's own database.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

MAX_REPORTS = 20000


class CatalogConflict(ValueError):
    pass


def strip_from_package_snapshot(path: Path):
    """Remove private labels and receipts from a disposable export copy only."""
    conn = sqlite3.connect(path)
    try:
        names = ('personal_report_labels', 'personal_catalog_previews', 'personal_catalog_receipts')
        present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not present.intersection(names):
            return
        conn.execute('PRAGMA secure_delete=ON')
        for name in names:
            if name in present:
                conn.execute(f'DROP TABLE {name}')  # Names are a fixed internal allowlist.
        conn.commit()
        conn.execute('VACUUM')
    finally:
        conn.close()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def initialize(conn: sqlite3.Connection):
    """Prepare outside the protected business transaction; never use executescript."""
    conn.execute('CREATE TABLE IF NOT EXISTS personal_report_labels (report_id TEXT NOT NULL, label TEXT NOT NULL, PRIMARY KEY(report_id,label))')
    conn.execute("CREATE TABLE IF NOT EXISTS personal_catalog_previews (preview_id TEXT PRIMARY KEY, actor TEXT NOT NULL, task TEXT NOT NULL, scope_json TEXT NOT NULL, projection_revision TEXT NOT NULL, report_ids_json TEXT NOT NULL, label TEXT NOT NULL, label_revision TEXT NOT NULL, expires_at INTEGER NOT NULL, action TEXT NOT NULL DEFAULT 'add')")
    if 'action' not in {row[1] for row in conn.execute('PRAGMA table_info(personal_catalog_previews)')}:
        conn.execute("ALTER TABLE personal_catalog_previews ADD COLUMN action TEXT NOT NULL DEFAULT 'add'")
    conn.execute('CREATE TABLE IF NOT EXISTS personal_catalog_receipts (actor TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, result_json TEXT NOT NULL, PRIMARY KEY(actor,request_id))')


def _label(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 80 or any(ord(c) < 32 for c in value):
        raise ValueError('Invalid label.')
    return value


def _ids(report_ids):
    ids = list(report_ids)
    if not 1 <= len(ids) <= MAX_REPORTS or any(not isinstance(i, str) or not i or len(i) > 300 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('Invalid or duplicate report IDs.')
    return ids


def label_revision(conn: sqlite3.Connection, ids: list[str], label: str) -> str:
    found = []
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        placeholders = ','.join('?' for _ in chunk)
        found.extend(row[0] for row in conn.execute(
            f'SELECT report_id FROM personal_report_labels WHERE label=? AND report_id IN ({placeholders})', [label, *chunk]))
    return hashlib.sha256(_json(sorted(found)).encode()).hexdigest()


def preview(conn: sqlite3.Connection, *, actor: str, task: str, scope: dict,
            projection_revision: str, report_ids: list[str], label: str, action: str = 'add',
            now: int | None = None) -> dict:
    """Record an exact authorized set, selected by the caller's queue projection."""
    if not conn.in_transaction:
        raise ValueError('An active transaction is required.')
    ids, label = _ids(report_ids), _label(label)
    if not actor or not task or not isinstance(scope, dict) or scope.get('kind') not in ('page', 'all', 'selected') or not projection_revision or action not in ('add', 'remove'):
        raise ValueError('Invalid context.')
    preview_id = uuid.uuid4().hex
    expiry = (int(time.time()) if now is None else now) + 3600
    baseline = label_revision(conn, ids, label)
    conn.execute('INSERT INTO personal_catalog_previews VALUES (?,?,?,?,?,?,?,?,?,?)',
                 (preview_id, actor, task, _json(scope), projection_revision, _json(ids), label, baseline, expiry, action))
    return {'preview_id': preview_id, 'scope': scope, 'report_ids': ids, 'total': len(ids), 'label': label, 'action': action, 'expires_at': expiry}


def commit(conn: sqlite3.Connection, *, actor: str, task: str, request_id: str,
           preview_id: str, current_scope: dict, current_projection_revision: str,
           current_report_ids: list[str], now: int | None = None) -> dict:
    """Apply the preview and its durable receipt in one caller transaction.

    Reauthorization is mandatory even for receipt replay. The caller supplies a
    freshly recalculated full scope revision and exact target IDs while holding
    its permission barrier; both are compared before any new mutation.
    """
    if not conn.in_transaction:
        raise ValueError('An active transaction is required.')
    if not isinstance(request_id, str) or not request_id or request_id != request_id.strip() or len(request_id) > 128:
        raise ValueError('Invalid request ID.')
    fingerprint = hashlib.sha256(_json([task, preview_id, current_scope]).encode()).hexdigest()
    old = conn.execute('SELECT fingerprint,result_json FROM personal_catalog_receipts WHERE actor=? AND request_id=?', (actor, request_id)).fetchone()
    if old:
        if old[0] != fingerprint:
            raise CatalogConflict('Request ID already used for another preview.')
        return {**json.loads(old[1]), 'idempotent': True}
    row = conn.execute('SELECT scope_json,projection_revision,report_ids_json,label,label_revision,expires_at,action FROM personal_catalog_previews WHERE preview_id=? AND actor=? AND task=?', (preview_id, actor, task)).fetchone()
    if row is None:
        raise CatalogConflict('Preview is unavailable.')
    scope_json, revision, ids_json, label, baseline, expiry, action = row
    ids = json.loads(ids_json)
    if (expiry <= (int(time.time()) if now is None else now) or scope_json != _json(current_scope)
            or revision != current_projection_revision or ids != _ids(current_report_ids)
            or baseline != label_revision(conn, ids, label)):
        raise CatalogConflict('Preview changed or expired; preview again.')
    outcomes = []
    for report_id in ids:
        if action == 'remove':
            cursor = conn.execute('DELETE FROM personal_report_labels WHERE report_id=? AND label=?', (report_id, label))
            status = 'removed' if cursor.rowcount else 'already_absent'
        else:
            cursor = conn.execute('INSERT OR IGNORE INTO personal_report_labels VALUES (?,?)', (report_id, label))
            status = 'added' if cursor.rowcount else 'already_present'
        outcomes.append({'report_id': report_id, 'status': status})
    result = {'preview_id': preview_id, 'request_id': request_id, 'label': label, 'action': action, 'results': outcomes, 'total': len(outcomes)}
    conn.execute('INSERT INTO personal_catalog_receipts VALUES (?,?,?,?)', (actor, request_id, fingerprint, _json(result)))
    return {**result, 'idempotent': False}
