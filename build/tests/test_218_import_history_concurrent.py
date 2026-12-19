"""The first two readers of a history may both see the old schema."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from coscreen import import_history as history


class BusyJournal(sqlite3.Connection):
    attempts = 0
    busy_until = 1
    code = sqlite3.SQLITE_BUSY

    def execute(self, sql, *args):
        if sql == "PRAGMA journal_mode=WAL":
            self.attempts += 1
            if self.attempts <= self.busy_until:
                problem = sqlite3.OperationalError("journal refused")
                problem.sqlite_errorcode = self.code
                raise problem
        return super().execute(sql, *args)


class HistoryOpenTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "history.db"
        self.scope = {"task_id": "books", "screener": "reader"}

    def old_history(self):
        original = ("paper.ris", b"TY  - JOUR\r\nER  - \r\n")
        key = history.save_import(self.db, **self.scope, import_type="single",
                                  stats={"count": 1}, files=[original])
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("ALTER TABLE import_files DROP COLUMN archive_state")
        return dict(self.scope, import_id=key, file_index=0), original

    def test_the_first_two_readers_both_see_the_previous_original(self):
        request, original = self.old_history()
        real_connect = sqlite3.connect
        second = []
        db = self.db

        class OpenTogether(sqlite3.Connection):
            def execute(self, sql, *args):
                cursor = super().execute(sql, *args)
                if "table_info(import_files)" in sql and not self.in_transaction and not second:
                    # One reader has just seen the previous schema. Let a real second
                    # connection finish upgrading it before the first one continues.
                    rows = cursor.fetchall()
                    with mock.patch.object(sqlite3, "connect", new=real_connect):
                        second.append(history.get_import_file(db, **request))
                    return iter(rows)
                return cursor

        def connect(*args, **kwargs):
            conn = real_connect(*args, factory=OpenTogether, **kwargs)
            self.addCleanup(conn.close)
            return conn

        with mock.patch.object(sqlite3, "connect", new=connect):
            first = history.get_import_file(db, **request)
        self.assertEqual((first, second), (original, [original]))
        with closing(real_connect(db)) as conn:
            self.assertEqual(conn.execute("SELECT archive_state FROM import_files").fetchall(),
                             [("available",)])
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_a_new_history_has_the_archive_column_before_any_reader_checks_it(self):
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ALTER_TABLE
                            else sqlite3.SQLITE_OK)
        with mock.patch.object(sqlite3, "connect", return_value=conn):
            self.assertEqual(history.list_imports(self.db, **self.scope), ([], None))
        with closing(sqlite3.connect(self.db)) as check:
            columns = [row[1] for row in check.execute("PRAGMA table_info(import_files)")]
            self.assertEqual(columns.count("archive_state"), 1)

    def test_opening_a_migrated_history_does_not_need_the_writer(self):
        self.assertEqual(history.list_imports(self.db, **self.scope), ([], None))
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.assertEqual(history.list_imports(self.db, **self.scope), ([], None))

    def test_an_unrelated_migration_error_is_reported_and_the_connection_is_closed(self):
        request, original = self.old_history()
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ALTER_TABLE
                            else sqlite3.SQLITE_OK)
        with mock.patch.object(sqlite3, "connect", return_value=conn):
            with self.assertRaises(sqlite3.DatabaseError):
                history.list_imports(self.db, **self.scope)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
        self.assertEqual(history.get_import_file(self.db, **request), original)

    def test_first_readers_retry_a_busy_journal_change(self):
        conn = sqlite3.connect(self.db, factory=BusyJournal)
        self.addCleanup(conn.close)
        with mock.patch.object(sqlite3, "connect", return_value=conn):
            self.assertEqual(history.list_imports(self.db, **self.scope), ([], None))
        self.assertEqual(conn.attempts, 2)
        with closing(sqlite3.connect(self.db)) as check:
            self.assertEqual(check.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_the_journal_does_not_retry_an_unrelated_error(self):
        conn = sqlite3.connect(self.db, factory=BusyJournal)
        self.addCleanup(conn.close)
        conn.code = sqlite3.SQLITE_READONLY
        with mock.patch.object(sqlite3, "connect", return_value=conn):
            with self.assertRaisesRegex(sqlite3.OperationalError, "journal refused"):
                history.list_imports(self.db, **self.scope)
        self.assertEqual(conn.attempts, 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_a_busy_journal_keeps_the_wait_bounded_and_releases_the_connection(self):
        conn = sqlite3.connect(self.db, factory=BusyJournal)
        self.addCleanup(conn.close)
        conn.busy_until = 20
        with mock.patch.object(sqlite3, "connect", return_value=conn):
            with self.assertRaisesRegex(sqlite3.OperationalError, "journal refused"):
                history.list_imports(self.db, **self.scope)
        self.assertGreater(conn.attempts, 1)
        self.assertLessEqual(conn.attempts, 4)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
