"""Regression checks for subscription cursor revisions and v1 storage."""
import hashlib
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from coscreen import search_strategy as core


def test_v1_readonly_then_writable_migration(tmp_path):
    path = core.store_path(tmp_path)
    old_schema = core._SCHEMA.split("-- IRL-3 检索质检", 1)[0].replace(
        "  cursor_revision INTEGER NOT NULL DEFAULT 0,\n", "")
    assert old_schema != core._SCHEMA
    with closing(sqlite3.connect(path, isolation_level=None)) as old:
        old.executescript(old_schema)
        old.executescript(core._IMMUTABLE_SQL)
        old.execute("INSERT INTO search_strategy_meta(key,value) VALUES('schema_version','1')")
        old.execute("INSERT INTO search_strategies(title,database,query_text,created_at,updated_at,last_run_date) VALUES(?,?,?,?,?,?)",
                    ("Saved", "pubmed", "a[tiab]", "2024", "2024", "2024-05-05"))
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with closing(core.ensure_library(tmp_path, readonly=True, migrate_legacy=False)) as read:
        assert core.get_strategy(read, 1)["last_run_date"] == "2024-05-05"
        assert "cursor_revision" not in {r[1] for r in read.execute("PRAGMA table_info(search_strategies)")}
        assert not read.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_quality_run_records'").fetchone()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    with closing(core.ensure_library(tmp_path, migrate_legacy=False)) as write:
        assert write.execute("SELECT value FROM search_strategy_meta WHERE key='schema_version'").fetchone()[0] == '3'
        assert write.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_quality_run_records'").fetchone()
        assert write.execute("SELECT cursor_revision FROM search_strategies WHERE id=1").fetchone()[0] == 0
        assert core.get_strategy(write, 1)["last_run_date"] == "2024-05-05"
        version = write.execute("PRAGMA schema_version").fetchone()[0]
    with closing(core.ensure_library(tmp_path, migrate_legacy=False)) as again:
        assert again.execute("PRAGMA schema_version").fetchone()[0] == version


def test_conditional_cursor_rejects_stale_and_preserves_unconditional_helper(tmp_path):
    with closing(core.ensure_library(tmp_path, migrate_legacy=False)) as conn:
        row = core.compat_upsert(conn, database="pubmed", query_string="a[tiab]",
                                 last_run_date="2024-05-05", total_hits_last=7)
        sid = row["strategy_id"]
        rev = conn.execute("SELECT cursor_revision FROM search_strategies WHERE id=?", (sid,)).fetchone()[0]
        core.update_draft(conn, sid, {"title": "new title", "query_text": "  a[tiab]  "})
        assert conn.execute("SELECT cursor_revision FROM search_strategies WHERE id=?", (sid,)).fetchone()[0] == rev
        assert core.get_strategy(conn, sid)["last_run_date"] == "2024-05-05"
        assert core.get_strategy(conn, sid)["hit_count"] == 7
        core.update_draft(conn, sid, {"query_text": "b[tiab]"}, now="2026-01-01T00:00:00")
        core.update_draft(conn, sid, {"query_text": "a[tiab]"}, now="2026-01-01T00:00:00")
        assert core.record_check(conn, sid, fetched=1, expected_revision=rev) is False
        current = core.get_strategy(conn, sid)
        assert current["last_run_date"] == "" and current["last_count"] is None and current["last_check_at"] == ""
        assert current["hit_count"] is None and current["hit_source"] == "" and current["hit_at"] == ""
        fresh = conn.execute("SELECT cursor_revision FROM search_strategies WHERE id=?", (sid,)).fetchone()[0]
        assert core.record_check(conn, sid, fetched=1, now="2026-01-02", expected_revision=fresh) is True
        assert core.record_check(conn, sid, fetched=2, now="2026-01-03", expected_revision=fresh) is False
        assert core.record_check(conn, sid, fetched=3, now="2026-01-04") is None
        assert core.get_strategy(conn, sid)["last_count"] == 3


def test_concurrent_v1_writable_opens_serialize_migration(tmp_path):
    path = core.store_path(tmp_path)
    old_schema = core._SCHEMA.split("-- IRL-3 检索质检", 1)[0].replace(
        "  cursor_revision INTEGER NOT NULL DEFAULT 0,\n", "")
    with closing(sqlite3.connect(path, isolation_level=None)) as old:
        old.executescript(old_schema)
        old.executescript(core._IMMUTABLE_SQL)
        old.execute("INSERT INTO search_strategy_meta(key,value) VALUES('schema_version','1')")
    start = threading.Barrier(2)

    def open_writable():
        start.wait(timeout=5)
        with closing(core.ensure_library(tmp_path, migrate_legacy=False)) as conn:
            return (conn.execute("SELECT value FROM search_strategy_meta WHERE key='schema_version'").fetchone()[0],
                    [row[1] for row in conn.execute("PRAGMA table_info(search_strategies)")])

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(open_writable) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert all(version == '3' and 'cursor_revision' in columns for version, columns in results)
