"""Connection initialization must release its handle before propagating failure."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coscreen import db


class CatalogueConnectionOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="rf-audit-catalogue-")
        self.addCleanup(self.scratch.cleanup)
        self.path = Path(self.scratch.name) / "catalogue.db"

    def capture_connections(self):
        opened = []
        original = sqlite3.connect

        def capture(*args, **kwargs):
            connection = original(*args, **kwargs)
            opened.append(connection)
            return connection

        return opened, patch("coscreen.db.sqlite3.connect", side_effect=capture)

    def test_corrupt_file_releases_handle_while_exception_is_retained(self):
        self.path.write_bytes(b"corrupt database fixture")
        opened, intercepted = self.capture_connections()
        with intercepted, self.assertRaises(sqlite3.DatabaseError) as failure:
            db._connect(self.path)
        self.assertIsNotNone(failure.exception)
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")
        # Retaining the exception keeps its traceback live. This must still work
        # on Windows, where any remaining connection prevents file replacement.
        self.path.unlink()

    def test_migration_failure_closes_connection_and_preserves_original_error(self):
        db.init_db(self.path)
        opened, intercepted = self.capture_connections()
        error = RuntimeError("migration failure")
        db._MIGRATED_SCHEMAS.pop(self.path.resolve(), None)
        with intercepted, patch("coscreen.db._ensure_tags_column", side_effect=error):
            with self.assertRaises(RuntimeError) as failure:
                db._connect(self.path)
        self.assertIs(failure.exception, error)
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")

    def test_success_returns_a_live_connection_owned_by_the_caller(self):
        db.init_db(self.path)
        connection = db._connect(self.path)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0], 0)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
