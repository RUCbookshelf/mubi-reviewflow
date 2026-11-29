import sqlite3
import unittest

from coscreen import work_assignments as ledger
from coscreen import review_workflow as workflow
from custom_backend.work_assignments_api import _domain
from fastapi import HTTPException


class WorkAssignmentLedgerTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('BEGIN')
        ledger.initialize(self.db)

    def tearDown(self):
        self.db.close()

    def add(self, reports, sources=('source-a',)):
        return ledger.assign(self.db, actor='owner', recipient='reviewer', stage='screen',
                             scope_kind='sources', source_ids=sources, report_ids=reports,
                             eligible_report_ids=['r1', 'r2'])

    def test_overlap_revoke_and_withdrawal(self):
        first = self.add(['r1', 'r2'])
        second = self.add(['r1'], sources=('source-b',))
        active = lambda eligible: ledger.active_report_ids(
            self.db, recipient='reviewer', stage='screen', eligible_report_ids=eligible)
        self.assertEqual(active(['r1', 'r2']), {'r1', 'r2'})
        self.assertEqual(active(['r2']), {'r2'})
        ledger.revoke(self.db, actor='owner', assignment_id=first['assignment_id'],
                      expected_revision=first['revision'])
        self.assertEqual(active(['r1', 'r2']), {'r1'})
        events = ledger.history(self.db, recipient='reviewer', stage='screen')
        self.assertEqual([event['event'] for event in events], ['assign', 'assign', 'revoke'])
        self.assertEqual(events[-1]['report_ids'], ['r1', 'r2'])
        self.assertEqual(events[-1]['actor'], 'owner')
        with self.assertRaises(ledger.AssignmentError):
            ledger.revoke(self.db, actor='owner', assignment_id=first['assignment_id'],
                          expected_revision=first['revision'])
        self.assertGreater(second['revision'], first['revision'])

    def test_unauthorized_and_wrong_scope_rejected(self):
        with self.assertRaises(ledger.AssignmentError):
            self.add(['r3'])
        with self.assertRaises(ledger.AssignmentError):
            ledger.assign(self.db, actor='owner', recipient='r', stage='coding',
                          scope_kind='sample', source_ids=['s'], report_ids=['r1'],
                          eligible_report_ids=['r1'])

    def test_requires_caller_transaction_and_rolls_back(self):
        self.db.rollback()
        with self.assertRaises(RuntimeError):
            ledger.initialize(self.db)
        self.assertIsNone(self.db.execute("SELECT name FROM sqlite_master WHERE name='work_assignment_events'").fetchone())


if __name__ == '__main__':
    unittest.main()


class DomainTests(unittest.TestCase):
    def test_domain_excludes_archived_and_duplicate_reports(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        conn.executescript('''
            CREATE TABLE articles(zotero_key TEXT, is_duplicate_of TEXT);
            INSERT INTO articles VALUES ('one',NULL),('two',NULL),('duplicate','one');
            CREATE TABLE review_correction_report_archive(report_id TEXT);
            INSERT INTO review_correction_report_archive VALUES ('two');
        ''')
        conn.execute('BEGIN')
        _, eligible, selected = _domain(conn, 'screen', [workflow.UNASSIGNED], [], 'sources')
        self.assertEqual(eligible, {'one'})
        self.assertEqual(selected, {'one'})
        with self.assertRaises(HTTPException) as error:
            _domain(conn, 'screen', [], ['two'], 'sample')
        self.assertEqual(error.exception.status_code, 409)
