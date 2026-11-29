"""An existing pre-ledger owner database must be migrated before registration."""
import sqlite3

from coscreen import db, tasks
from coscreen.team_vote_ledger import library_identity_header_on
from custom_backend.task_package_api import _import_team_provenance


def test_legacy_owner_database_is_migrated_before_protocol_registration(tmp_path):
    owner = "legacyowner"
    owner_db = tmp_path / f"{tasks.slugify_screener(owner)}.db"
    with sqlite3.connect(owner_db) as conn:
        conn.executescript(db._SCHEMA)
        conn.execute("INSERT INTO articles (zotero_key, title) VALUES (?, ?)",
                     ("SYN1", "Synthetic article"))
    with sqlite3.connect(tmp_path / "collaboration.db"):
        pass

    result = _import_team_provenance(tmp_path, "legacy-task", 1, owner)
    assert result["registered"] is True
    with sqlite3.connect(owner_db) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        identity = library_identity_header_on(conn).library_id
        assert conn.execute("SELECT title FROM articles WHERE zotero_key = 'SYN1'").fetchone()[0] == "Synthetic article"
    with sqlite3.connect(tmp_path / "collaboration.db") as conn:
        assert conn.execute("SELECT owner_library_id FROM team_task_protocol").fetchone()[0] == identity
