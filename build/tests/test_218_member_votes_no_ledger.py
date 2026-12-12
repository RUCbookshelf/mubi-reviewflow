"""The keyed read of one member's votes in a library that has no vote ledger.

``_read_member_votes`` takes the version of a vote from the vote ledger table. A member
library that predates the ledger has no such table; the read then falls back to the vote
text alone and uses the text itself as the version. These tests build both shapes of a
library by hand and call the read directly.

Run one file (it takes the global test lock itself):
  REVIEWFLOW_MODE=server bash tools/run_one_args.sh <work tree> \
      build/tests/test_218_member_votes_no_ledger.py <evidence folder>
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from coscreen import arbitration_session, team_vote_ledger

LIBRARY = (
    "CREATE TABLE decisions (zotero_key TEXT PRIMARY KEY, decision TEXT);"
    "CREATE TABLE stage2_decisions (zotero_key TEXT PRIMARY KEY, decision TEXT);"
    "INSERT INTO decisions VALUES ('A', 'include'), ('B', 'exclude');"
    "INSERT INTO stage2_decisions VALUES ('A', 'maybe');"
)


class MemberVotesWithoutLedgerTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="rf_member_votes_")
        self.addCleanup(self.folder.cleanup)
        self.conn = sqlite3.connect(str(Path(self.folder.name) / "member.db"))
        self.addCleanup(self.conn.close)
        self.conn.executescript(LIBRARY)
        self.conn.commit()

    def test_without_the_ledger_the_vote_text_is_the_version(self):
        expected = {
            "stage1": {"A": ("text:include", "include"), "B": ("text:exclude", "exclude")},
            "stage2": {"A": ("text:maybe", "maybe")},
        }
        for stage, votes in expected.items():
            with self.subTest(stage=stage):
                self.assertEqual(
                    arbitration_session._read_member_votes(self.conn, stage, ["A", "B", "C"]), votes)

    def test_with_the_ledger_the_revision_is_the_version(self):
        self.conn.executescript(team_vote_ledger._REVISIONS_DDL)
        self.conn.execute(
            "INSERT INTO team_vote_revisions (stage, item_key, revision)"
            " VALUES ('stage1', 'A', 3)")
        self.conn.commit()
        self.assertEqual(
            arbitration_session._read_member_votes(self.conn, "stage1", ["A", "B"]),
            {"A": (3, "include"), "B": ("text:exclude", "exclude")})

    def test_an_unrelated_missing_table_is_not_swallowed(self):
        self.conn.execute("DROP TABLE stage2_decisions")
        self.conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            arbitration_session._read_member_votes(self.conn, "stage2", ["A"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
