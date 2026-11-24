import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from coscreen import research_trace


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows path-length behavior")


def _source_at_depth(tmp_path, target_parent_length):
    base = tmp_path / "data"
    remaining = target_parent_length - len(str(base)) - 1
    assert 1 <= remaining <= 240
    parent = base / ("x" * remaining)
    parent.mkdir(parents=True)
    database = parent / "researcherexample.test.db"
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("CREATE TABLE retained (note TEXT)")
        conn.execute("INSERT INTO retained VALUES ('synthetic')")
        conn.commit()
    return database


@pytest.mark.parametrize("parent_length", [168, 207])
def test_windows_long_backup_is_readable_and_preserves_migration(tmp_path, monkeypatch, parent_length):
    database = _source_at_depth(tmp_path, parent_length)
    original = research_trace._backup_before_schema_migration
    backups = []

    def capture(conn, migration_id):
        path = original(conn, migration_id)
        backups.append(Path(path))
        return path

    monkeypatch.setattr(research_trace, "_backup_before_schema_migration", capture)
    with closing(sqlite3.connect(database)) as conn:
        research_trace.ensure_schema(conn)
        assert conn.execute("SELECT note FROM retained").fetchone() == ("synthetic",)
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='trace_store'").fetchone()

    backup, = backups
    assert backup.parent == database.parent
    assert len(str(backup).encode("utf-16-le")) // 2 < 260
    assert backup.exists()
    if parent_length == 168:
        assert backup.name.startswith(f".{database.name}.research-trace-initial-v1-pre-migration-")
    else:
        assert backup.name.startswith(".rt-")
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("SELECT note FROM retained").fetchone() == ("synthetic",)
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='trace_store'").fetchone() is None
    assert not list(database.parent.glob(".research-trace-*.tmp"))


def test_failed_fallback_cleans_temporary_and_does_not_migrate(tmp_path, monkeypatch):
    database = _source_at_depth(tmp_path, 168)
    original = research_trace.os.replace
    calls = []

    def fail_second(source, destination):
        calls.append((source, destination))
        if len(calls) == 1:
            return original(source, destination)
        raise PermissionError("synthetic publication failure")

    monkeypatch.setattr(research_trace.os, "replace", fail_second)
    with closing(sqlite3.connect(database)) as conn:
        with pytest.raises(PermissionError, match="synthetic publication failure"):
            research_trace.ensure_schema(conn)
        assert conn.execute("SELECT note FROM retained").fetchone() == ("synthetic",)
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='trace_store'").fetchone() is None
    assert len(calls) == 2
    assert not list(database.parent.glob(".research-trace-*.tmp"))
    assert not list(database.parent.glob("*.bak"))


def test_windows_budget_counts_non_bmp_directory_characters(tmp_path):
    base = tmp_path / "data"
    emoji = "😀" * 6
    padding = 156 - len(str(base)) - 1 - len(emoji)
    assert padding > 0
    parent = base / ("x" * padding + emoji)
    parent.mkdir(parents=True)
    database = parent / "researcherexample.test.db"
    example = parent / (f".{database.name}.research-trace-initial-v1-pre-migration-"
                        "20261124T233248666323Z-12345678.bak")
    assert len(str(example)) < 260
    assert len(str(example).encode("utf-16-le")) // 2 >= 260
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("CREATE TABLE retained (note TEXT)")
        conn.execute("INSERT INTO retained VALUES ('synthetic')")
        conn.commit()
        backup = Path(research_trace._backup_before_schema_migration(conn, "initial-v1"))
    assert backup.parent == parent and backup.exists()
    assert len(str(backup).encode("utf-16-le")) // 2 < 260
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT note FROM retained").fetchone() == ("synthetic",)
