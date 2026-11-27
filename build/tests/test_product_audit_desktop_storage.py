"""Recovery of a prepared desktop data-folder migration."""

from contextlib import closing
import sqlite3
import subprocess
import sys

import pytest

from coscreen import local_storage
from coscreen.data_directory_lease import hold_data_directory


@pytest.mark.parametrize("source_state", ["unchanged", "changed", "unavailable"])
@pytest.mark.parametrize("control_inside_source", [False, True])
def test_recovery_keeps_newer_source_data(tmp_path, monkeypatch, source_state, control_inside_source):
    source = tmp_path / "old research library"
    destination = tmp_path / "new research library"
    source.mkdir()
    control = source if control_inside_source else tmp_path / "settings"
    monkeypatch.setenv(local_storage.CONFIG_ENV, str(control / "local-storage.json"))
    monkeypatch.delenv(local_storage.DATA_ENV, raising=False)
    db_name = "task.sqlite3"
    with closing(sqlite3.connect(source / db_name)) as db, db:
        db.execute("CREATE TABLE decisions (value TEXT NOT NULL)")
        db.execute("INSERT INTO decisions VALUES ('include')")
    local_storage.schedule_migration(source, str(destination))

    write_config = local_storage._write_config

    def fail_configuration_switch(value):
        if value["current_path"] == str(destination):
            raise OSError("Simulated interruption writing the active path")
        write_config(value)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(local_storage, "_write_config", fail_configuration_switch)
        assert local_storage.initialize_data_dir(source) == source
    prepared_db = (destination / db_name).read_bytes()
    assert local_storage.state(source, enabled=True)["migration_pending"]

    if source_state == "changed":
        with closing(sqlite3.connect(source / db_name)) as db, db:
            db.execute("INSERT INTO decisions VALUES ('exclude')")
        assert local_storage.initialize_data_dir(source) == source
        status = local_storage.state(source, enabled=True)
        assert status["migration_pending"]
        assert "source data folder changed" in status["last_error"]
        with closing(sqlite3.connect(source / db_name)) as db:
            assert db.execute("SELECT value FROM decisions ORDER BY rowid").fetchall() == [
                ("include",), ("exclude",),
            ]
    elif source_state == "unavailable":
        if control_inside_source:
            # Keep the control files available while the research file is missing.
            (source / db_name).rename(tmp_path / db_name)
            assert local_storage.initialize_data_dir(source) == source
            status = local_storage.state(source, enabled=True)
            assert "source data folder changed" in status["last_error"]
        else:
            source.rename(tmp_path / "offline library")
            with pytest.raises(RuntimeError, match="configured data folder is unavailable"):
                local_storage.initialize_data_dir(source)
            status = local_storage.state(source, enabled=True)
            assert "source data folder is unavailable" in status["last_error"]
        assert status["migration_pending"]
    else:
        assert local_storage.initialize_data_dir(source) == destination
        status = local_storage.state(destination, enabled=True)
        assert not status["migration_pending"]
        assert status["backup_path"] == str(source)
        assert local_storage.cleanup_backup(confirm=True)["backup_path"] is None
        assert not (source / db_name).exists()
    assert (destination / db_name).read_bytes() == prepared_db


@pytest.mark.parametrize("prepared", [False, True])
def test_migration_waits_for_the_backend_using_the_source(tmp_path, monkeypatch, prepared):
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    (source / "research.ris").write_text("TY  - JOUR\nER  - \n", encoding="utf-8")
    monkeypatch.setenv(local_storage.CONFIG_ENV, str(tmp_path / "settings" / "storage.json"))
    local_storage.schedule_migration(source, str(destination))

    def interrupted(*args):
        raise OSError("Simulated interruption after publishing the prepared library")

    if prepared:
        with monkeypatch.context() as patch:
            patch.setattr(local_storage, "_commit_migration", interrupted)
            assert local_storage.initialize_data_dir(source) == source

    with hold_data_directory(source):
        subprocess.run(
            [sys.executable, "-B", "-c", "from pathlib import Path; import sys; "
             "from coscreen import local_storage; source = Path(sys.argv[1]); "
             "assert local_storage.initialize_data_dir(source) == source; "
             "assert 'already in use' in local_storage.state(source, enabled=True)['last_error']",
             str(source)], check=True, timeout=20,
        )
        assert local_storage.state(source, enabled=True)["migration_pending"]
        assert destination.exists() == prepared
    assert local_storage.initialize_data_dir(source) == destination


def test_migration_keeps_committed_sqlite_wal_rows(tmp_path, monkeypatch):
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    monkeypatch.setenv(local_storage.CONFIG_ENV, str(tmp_path / "settings" / "storage.json"))

    database = source / "decisions.db"
    subprocess.run(
        [sys.executable, "-B", "-c", "import os, sqlite3, sys; "
         "db = sqlite3.connect(sys.argv[1]); db.execute('PRAGMA journal_mode=WAL'); "
         "db.execute('CREATE TABLE decisions(value TEXT NOT NULL)'); "
         "db.execute(\"INSERT INTO decisions VALUES ('include')\"); db.commit(); os._exit(0)",
         str(database)], check=True, timeout=20,
    )
    wal = database.with_name(database.name + "-wal")
    committed = wal.read_bytes()
    assert committed

    local_storage.schedule_migration(source, str(destination))
    active = local_storage.initialize_data_dir(source)
    assert active == destination, local_storage.state(source, enabled=True)["last_error"]
    with closing(sqlite3.connect(destination / database.name)) as db:
        assert db.execute("SELECT value FROM decisions").fetchall() == [("include",)]
    assert wal.read_bytes() == committed


def test_migration_rebases_application_relative_fulltext(tmp_path, monkeypatch):
    from coscreen.tasks import resolve_fulltext_raw

    source = tmp_path / "data"
    destination = tmp_path / "relocated"
    monkeypatch.setenv(local_storage.CONFIG_ENV, str(tmp_path / "settings.json"))
    monkeypatch.delenv(local_storage.DATA_ENV, raising=False)
    task = source / "tasks/t1"
    pdf = task / "pdfs/paper.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-test")
    with closing(sqlite3.connect(task / "library.db")) as db, db:
        db.execute("CREATE TABLE fulltexts (path TEXT NOT NULL)")
        db.executemany("INSERT INTO fulltexts VALUES (?)", [
            ("data/tasks/t1/pdfs/paper.pdf",), ("pdfs/paper.pdf",),
        ])

    local_storage.schedule_migration(source, str(destination))
    assert local_storage.initialize_data_dir(source) == destination
    new_task = destination / "tasks/t1"
    new_db = new_task / "library.db"
    with closing(sqlite3.connect(new_db)) as db:
        rows = [row[0] for row in db.execute("SELECT path FROM fulltexts ORDER BY rowid")]
    assert rows == [str(new_task / "pdfs/paper.pdf"), "pdfs/paper.pdf"]
    for raw in rows:
        resolved = resolve_fulltext_raw(raw, new_db, destination, allowed_roots=(new_task,))
        assert resolved == new_task / "pdfs/paper.pdf"
        assert resolved.read_bytes() == b"%PDF-test"


def test_backup_cleanup_can_resume_after_file_is_released(tmp_path, monkeypatch):
    source, destination = tmp_path / "old", tmp_path / "new"
    source.mkdir()
    monkeypatch.setenv(local_storage.CONFIG_ENV, str(tmp_path / "settings.json"))
    monkeypatch.delenv(local_storage.DATA_ENV, raising=False)
    first, second = source / "first.txt", source / "second.txt"
    first.write_text("first")
    second.write_text("second")
    local_storage.schedule_migration(source, str(destination))
    assert local_storage.initialize_data_dir(source) == destination

    unlink = type(second).unlink

    def fail_second(path, *args, **kwargs):
        if path == second:
            raise PermissionError("synthetic file in use")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as blocked:
        blocked.setattr(type(second), "unlink", fail_second)
        with pytest.raises(ValueError, match="retry cleanup"):
            local_storage.cleanup_backup(confirm=True)
    assert not first.exists()
    assert second.read_text() == "second"

    second.write_text("edited")
    with pytest.raises(ValueError, match="migration manifest"):
        local_storage.cleanup_backup(confirm=True)
    assert second.read_text() == "edited"
    second.write_text("second")
    assert local_storage.cleanup_backup(confirm=True)["backup_path"] is None
    assert not first.exists() and not second.exists()
    assert (destination / "first.txt").read_text() == "first"
    assert (destination / "second.txt").read_text() == "second"
