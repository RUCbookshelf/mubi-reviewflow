from contextlib import closing
import sqlite3

import pytest

from coscreen import local_storage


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
