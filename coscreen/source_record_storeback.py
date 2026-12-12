"""Store a source record's payload copies back into blank columns.

Every source record keeps two JSON payloads (the modifiable working copy and
the parser's original copy). Once a record has an article row, both can be
rebuilt from that row, so the columns may be blank; a rebuild always returns
what the article row holds *right now*. Any write path that changes those
fields (or renames the key a rebuild resolves through, or deletes the row)
must first store the copies back with their pre-change values, or the
import-time payloads are lost.

Two entry points, both read-only until they find a blank column:

- :func:`store_back_article_copies` — call before changing an article row's
  bibliographic fields, before renaming its key, or before deleting it. Every
  record whose rebuild reads that row (its ``canonical_key`` equals the key,
  or its ``staged_key`` equals the key while ``canonical_key`` is set) gets
  both copies stored back.
- :func:`store_back_original_copies` — call before overwriting a record's
  working copy. The original copy is derived from the working copy and the
  article row, so once the working copy changes it can no longer be rebuilt;
  it is stored back on its own.

Rules shared by both: columns that already hold content are left untouched
(never written twice); blank columns are filled through the shared read entry
(:func:`coscreen.review_imports.record_copies`) and serialized with the same
:func:`coscreen.review_imports.dumps` the import uses, so the stored text is
exactly what the entry returned before the change. The caller runs the store
back inside its own transaction, before its first write; a failure propagates
so no path continues with blank columns it could not fill.

Databases without the source-record table (plain screener libraries) have
nothing to protect: both functions return 0 without touching anything.
"""
from __future__ import annotations

import sqlite3

_HAS_SOURCE_RECORDS = (
    "SELECT 1 FROM sqlite_master WHERE type='table' "
    "AND name='workflow_source_records'")
#: Keys must already exist as article rows: a rebuild reads a row, and a key
#: without a row has no pre-change value to preserve.
_EXISTING_KEYS = (
    "SELECT DISTINCT a.zotero_key FROM articles a "
    "WHERE a.zotero_key IN (SELECT value FROM json_each(?))")
#: Records whose rebuild reads one of the given keys. All statements in this
#: module are fixed literals; every value goes through parameter binding.
_RECORDS_BY_KEYS = (
    "SELECT r.id, r.article_json, r.original_json FROM workflow_source_records r "
    "WHERE r.canonical_key IN (SELECT value FROM json_each(?)) "
    "OR (r.staged_key IN (SELECT value FROM json_each(?)) "
    "AND r.canonical_key IS NOT NULL)")
_RECORDS_BY_IDS = (
    "SELECT r.id, r.article_json, r.original_json FROM workflow_source_records r "
    "WHERE r.id IN (SELECT value FROM json_each(?))")
_FILL_ARTICLE_JSON = "UPDATE workflow_source_records SET article_json=? WHERE id=?"
_FILL_ORIGINAL_JSON = "UPDATE workflow_source_records SET original_json=? WHERE id=?"


def _fill_blank_copies(conn: sqlite3.Connection, store, rows, *,
                       working: bool) -> int:
    """Write the blank columns of ``rows`` from the entry; return columns filled.

    ``rows`` are ``(id, article_json, original_json)`` tuples. Records whose
    columns are all stored are skipped without a second query.
    """
    blank_working = [row[0] for row in rows if working and not row[1]]
    blank_original = [row[0] for row in rows if not row[2]]
    if not blank_working and not blank_original:
        return 0
    copies = store.record_copies(conn, list(dict.fromkeys(blank_working + blank_original)))
    written = 0
    if blank_working:
        conn.executemany(_FILL_ARTICLE_JSON,
                         [(store.dumps(copies[rid]['article_json']), rid)
                          for rid in blank_working])
        written += len(blank_working)
    if blank_original:
        conn.executemany(_FILL_ORIGINAL_JSON,
                         [(store.dumps(copies[rid]['original_json']), rid)
                          for rid in blank_original])
        written += len(blank_original)
    return written


def store_back_article_copies(conn: sqlite3.Connection, keys) -> int:
    """Store both copies back for the records that rebuild from ``keys``.

    ``keys`` are article keys a caller is about to refresh, rename or delete.
    Keys without an article row are ignored (nothing reads them yet). Only
    blank columns are written; returns the number of columns filled.
    """
    wanted = sorted({str(key) for key in keys if key})
    if not wanted or not conn.execute(_HAS_SOURCE_RECORDS).fetchone():
        return 0
    from coscreen import review_imports as store
    listed = store.dumps(wanted)
    existing = [row[0] for row in conn.execute(_EXISTING_KEYS, (listed,))]
    if not existing:
        return 0
    bound = store.dumps(existing)
    rows = conn.execute(_RECORDS_BY_KEYS, (bound, bound)).fetchall()
    return _fill_blank_copies(conn, store, rows, working=True)


def store_back_original_copies(conn: sqlite3.Connection, record_ids) -> int:
    """Store the original copy back for ``record_ids`` before their working
    copy changes. Only blank columns are written; returns columns filled.

    A record whose original column is blank and that has no article row cannot
    have its copy rebuilt; the entry raises and the caller's operation fails
    rather than continuing with an unfilled column.
    """
    wanted = list(dict.fromkeys(str(record_id) for record_id in record_ids if record_id))
    if not wanted or not conn.execute(_HAS_SOURCE_RECORDS).fetchone():
        return 0
    from coscreen import review_imports as store
    rows = conn.execute(_RECORDS_BY_IDS, (store.dumps(wanted),)).fetchall()
    return _fill_blank_copies(conn, store, rows, working=False)
