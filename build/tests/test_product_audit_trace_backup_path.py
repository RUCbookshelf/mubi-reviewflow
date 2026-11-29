import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from coscreen import research_trace


@pytest.mark.skipif(os.name != "nt", reason="Windows path length limit")
def test_trace_schema_backup_can_open_compact_path(tmp_path):
    parent = tmp_path / ("p" * max(1, 175 - len(str(tmp_path)) - 1))
    parent.mkdir()
    database = parent / ("member-" + "x" * 37 + ".db")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE retained (note TEXT)")
        connection.execute("INSERT INTO retained VALUES ('synthetic data')")
        connection.commit()
        research_trace.ensure_schema(connection)

    backup, = parent.glob(".rt-*.bak")
    assert len(str(backup)) < 260
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("SELECT note FROM retained").fetchone() == ("synthetic data",)


def test_trace_schema_backup_uses_short_sibling_temporary_file(tmp_path, monkeypatch):
    database = tmp_path / "member.db"
    original_mkstemp = research_trace.tempfile.mkstemp
    temporary_files = []

    def track_temporary_file(*args, **kwargs):
        fd, filename = original_mkstemp(*args, **kwargs)
        temporary_files.append(Path(filename))
        return fd, filename

    monkeypatch.setattr(research_trace.tempfile, "mkstemp", track_temporary_file)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE retained (note TEXT)")
        connection.execute("INSERT INTO retained VALUES ('synthetic data')")
        connection.commit()
        research_trace.ensure_schema(connection)

    temporary_file, = temporary_files
    assert temporary_file.parent == database.parent
    assert len(temporary_file.name) <= 30
    assert temporary_file.suffix == ".tmp"
    assert not temporary_file.exists()

    backup, = database.parent.glob(".member.db.research-trace-initial-v1-pre-migration-*.bak")
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("SELECT note FROM retained").fetchone() == ("synthetic data",)
        assert connection.execute("SELECT name FROM sqlite_master WHERE name = 'trace_store'").fetchone() is None


def test_trace_schema_backup_cleans_staging_if_permissions_fail(tmp_path, monkeypatch):
    database = tmp_path / "member.db"

    def fail_permissions(path, mode):
        raise PermissionError("synthetic staging permission failure")

    monkeypatch.setattr(research_trace.os, "chmod", fail_permissions)
    with closing(sqlite3.connect(database)) as connection:
        with pytest.raises(PermissionError, match="synthetic staging permission failure"):
            research_trace.ensure_schema(connection)
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'trace_store'"
        ).fetchone() is None

    assert not list(tmp_path.glob(".research-trace-*.tmp"))
    assert not list(tmp_path.glob("*.bak"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX filesystem byte limit")
def test_trace_schema_backup_fits_filesystem_name_limit(tmp_path):
    database = tmp_path / ("\u00e9" * 105 + ".db")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE retained (note TEXT)")
        connection.execute("INSERT INTO retained VALUES ('synthetic data')")
        connection.commit()
        research_trace.ensure_schema(connection)

    backup, = tmp_path.glob(".rt-*.bak")
    assert len(os.fsencode(backup.name)) <= os.pathconf(tmp_path, "PC_NAME_MAX")
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("SELECT note FROM retained").fetchone() == ("synthetic data",)
