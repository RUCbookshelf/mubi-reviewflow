import sqlite3
from unittest.mock import patch

import pytest

from coscreen import analysis_review_pending as pending


def _job(conn):
    if not conn.in_transaction:
        conn.execute('BEGIN')
    pending.enqueue(conn, operation_id='op1', library='member.db', study_ids={'s1'},
                    report_ids={'r1'}, aliases={'old': 's1'}, source_revision=3,
                    reason='report_changed')


def test_job_rolls_back_with_owner_and_rejects_conflicting_replay():
    owner = sqlite3.connect(':memory:')
    pending.initialize_owner(owner)
    owner.commit()
    _job(owner)
    owner.rollback()
    assert pending.pending_for_library(owner, 'member.db') == []
    _job(owner)
    _job(owner)
    with pytest.raises(ValueError):
        pending.enqueue(owner, operation_id='op1', library='member.db', study_ids={'other'},
                        report_ids={'r1'}, aliases={'old': 's1'}, source_revision=3,
                        reason='report_changed')
    assert len(pending.pending_for_library(owner, 'member.db')) == 1


def test_crash_after_member_commit_does_not_reapply_and_preserves_review():
    owner, member = sqlite3.connect(':memory:'), sqlite3.connect(':memory:')
    pending.initialize_owner(owner)
    pending.initialize_member(member)
    member.execute('CREATE TABLE status(value TEXT)')
    member.execute("INSERT INTO status VALUES('current')")
    owner.commit(); member.commit()
    _job(owner)
    owner.commit()
    def mark(conn):
        conn.execute("UPDATE status SET value='requires_review'")
    member.execute('BEGIN')
    assert pending.apply_once(member, 'op1', mark)
    member.commit()  # simulated crash before owner marks the job completed
    member.execute("UPDATE status SET value='current'")  # later manual confirmation
    member.commit()
    member.execute('BEGIN')
    assert not pending.apply_once(member, 'op1', mark)
    assert member.execute('SELECT value FROM status').fetchone()[0] == 'current'
    owner.execute('BEGIN')
    pending.complete(owner, 'op1', 'member.db')
    pending.complete(owner, 'op1', 'member.db')
    assert pending.pending_for_library(owner, 'member.db') == []


def test_failed_application_rolls_back_applied_token():
    member = sqlite3.connect(':memory:')
    pending.initialize_member(member)
    member.commit()
    def fail(conn):
        raise RuntimeError('write failure')
    with pytest.raises(RuntimeError):
        with member:
            member.execute('BEGIN')
            pending.apply_once(member, 'op1', fail)
    assert member.execute('SELECT COUNT(*) FROM analysis_review_applied').fetchone()[0] == 0
    with member:
        member.execute('BEGIN')
        assert pending.apply_once(member, 'op1', lambda conn: None)


def test_missing_pending_table_does_not_mean_no_pending_work():
    with pytest.raises(sqlite3.OperationalError):
        pending.pending_for_library(sqlite3.connect(':memory:'), 'member.db')


def test_finalized_receipt_remains_original_after_recovery():
    owner = sqlite3.connect(':memory:')
    pending.initialize_owner(owner)
    owner.commit()
    owner.execute('BEGIN')
    first = {'marked': {}, 'unavailable': [{'library': 'member.db', 'code': 'library_locked'}]}
    assert pending.finalize_marking(owner, 'op1', first) == first
    owner.commit()
    owner.execute('BEGIN')
    assert pending.finalize_marking(owner, 'op1', {'marked': {'member.db': 1}, 'unavailable': []}) == first
    owner.commit()


def test_legacy_receipt_failure_without_journal_is_preserved():
    previous = {'marked': {'owner.db': 1},
                'unavailable': [{'library': 'old-member.db', 'code': 'library_locked'},
                                {'library': 'new-member.db', 'code': 'library_pending'}]}
    merged = pending.merge_marking_receipt(previous, [('new-member.db', 'completed', 2)], {})
    assert merged == {'marked': {'owner.db': 1, 'new-member.db': 2},
                      'unavailable': [{'library': 'old-member.db', 'code': 'library_locked'}]}


def test_apply_requires_explicit_transaction_even_in_autocommit_mode():
    member = sqlite3.connect(':memory:', isolation_level=None)
    pending.initialize_member(member)
    with pytest.raises(RuntimeError, match='active transaction'):
        pending.apply_once(member, 'op1', lambda conn: None)


def test_recovery_after_owner_failure_is_idempotent_and_fifo():
    owner, member = sqlite3.connect(':memory:'), sqlite3.connect(':memory:')
    pending.initialize_owner(owner)
    pending.initialize_member(member)
    member.execute('CREATE TABLE events(value TEXT)')
    owner.commit()
    member.commit()
    _job(owner)
    pending.enqueue(owner, operation_id='op2', library='member.db', study_ids={'s1'},
                    report_ids={'r1'}, aliases={}, source_revision=4, reason='later')
    owner.commit()
    def apply(conn, job):
        conn.execute('INSERT INTO events VALUES(?)', (job['operation_id'],))
    with patch.object(pending, 'complete', side_effect=RuntimeError('owner failure')):
        with pytest.raises(RuntimeError, match='owner failure'):
            pending.recover(owner, member, 'member.db', apply)
    assert member.execute('SELECT value FROM events ORDER BY rowid').fetchall() == [('op1',), ('op2',)]
    assert len(pending.pending_for_library(owner, 'member.db')) == 2
    assert pending.recover(owner, member, 'member.db', apply) == 2
    assert member.execute('SELECT value FROM events ORDER BY rowid').fetchall() == [('op1',), ('op2',)]
    assert pending.pending_for_library(owner, 'member.db') == []


def test_revision_fence_distinguishes_old_fresh_and_unknown_input():
    job = {'source_revision': 3}
    assert pending.predates_correction(job, {'source_catalog_revision': 3})
    assert not pending.predates_correction(job, {'source_catalog_revision': 4})
    assert pending.predates_correction(job, {})
    assert pending.predates_correction(job, {'source_catalog_revision': True})


def test_frozen_scope_matching_preserves_fresh_and_unrelated_runs():
    job = {'source_revision': 3, 'study_ids': ['s1'], 'report_ids': ['r1'],
           'aliases': {'old': 's1'}}
    def snapshot(revision, report='r2', study='s2'):
        return {'source_catalog_revision': revision,
                'effects': [{'source_key': report, 'study_id': study}]}
    assert pending.affected_by(job, snapshot(3, study='old'))
    assert not pending.affected_by(job, snapshot(4, report='r1', study='s1'))
    assert not pending.affected_by(job, snapshot(3))
    assert pending.affected_by(job, snapshot(3, study=None))
    assert pending.affected_by(job, {'effects': []})
    assert pending.affected_by(job, None)


def test_legacy_failure_does_not_poison_post_migration_runs():
    owner = sqlite3.connect(':memory:')
    owner.execute('CREATE TABLE workflow_state(singleton INTEGER PRIMARY KEY,catalog_revision INTEGER)')
    owner.execute('INSERT INTO workflow_state VALUES(1,7)')
    owner.execute('CREATE TABLE review_correction_operations(operation_id TEXT,review_marking_json TEXT)')
    owner.execute('INSERT INTO review_correction_operations VALUES(?,?)',
                  ('old-op', '{"unavailable":[{"library":"member.db","code":"library_locked"}]}'))
    pending.initialize_owner(owner)
    pending.initialize_boundary(owner)
    assert pending.review_uncertain(owner, 'member.db', {'input_snapshot': {}})
    assert pending.review_uncertain(owner, 'member.db', {'input_snapshot': {'source_catalog_revision': 6}})
    assert not pending.review_uncertain(owner, 'member.db', {'input_snapshot': {'source_catalog_revision': 7}})


def test_recovery_marks_older_and_ambiguous_but_not_fresh_or_unrelated():
    owner, member = sqlite3.connect(':memory:'), sqlite3.connect(':memory:')
    pending.initialize_owner(owner)
    pending.initialize_member(member)
    member.execute('CREATE TABLE analysis_runs(run_id TEXT, input_snapshot_json TEXT)')
    member.execute('''CREATE TABLE analysis_run_review_status(
        run_id TEXT PRIMARY KEY,status TEXT,marked_at TEXT,reason TEXT,
        cleared_at TEXT,cleared_by TEXT,operation_id TEXT)''')
    rows = [
        ('old', '{"source_catalog_revision":3,"effects":[{"source_key":"r1","study_id":"s1"}]}'),
        ('fresh', '{"source_catalog_revision":4,"effects":[{"source_key":"r1","study_id":"s1"}]}'),
        ('unrelated', '{"source_catalog_revision":3,"effects":[{"source_key":"r2","study_id":"s2"}]}'),
        ('damaged', '{'),
    ]
    member.executemany('INSERT INTO analysis_runs VALUES(?,?)', rows)
    member.commit()
    owner.commit()
    _job(owner)
    owner.commit()
    assert pending.recover(owner, member, 'member.db', pending.apply_job) == 1
    assert {row[0] for row in member.execute('SELECT run_id FROM analysis_run_review_status')} == {'old', 'damaged'}


def test_revision_fence_rejects_pre_correction_input_and_accepts_fresh_input():
    owner = sqlite3.connect(':memory:')
    owner.execute('CREATE TABLE workflow_state(singleton INTEGER PRIMARY KEY,catalog_revision INTEGER)')
    owner.execute('INSERT INTO workflow_state VALUES(1,3)')
    owner.commit()
    source_revision = owner.execute('SELECT catalog_revision FROM workflow_state').fetchone()[0]
    owner.execute('UPDATE workflow_state SET catalog_revision=4')
    owner.commit()  # a correction commits after the analysis read its input
    owner.execute('BEGIN IMMEDIATE')
    with pytest.raises(pending.StaleSourceRevision):
        pending.require_source_revision(owner, source_revision)
    owner.rollback()
    owner.execute('BEGIN IMMEDIATE')
    pending.require_source_revision(owner, 4)
    owner.rollback()


def test_run_started_before_correction_cannot_persist_after_it():
    uri = 'file:review-fence-test?mode=memory&cache=shared'
    analysis = sqlite3.connect(uri, uri=True)
    correction = sqlite3.connect(uri, uri=True)
    analysis.execute('CREATE TABLE workflow_state(singleton INTEGER PRIMARY KEY,catalog_revision INTEGER)')
    analysis.execute('CREATE TABLE saved_runs(id TEXT)')
    analysis.execute('INSERT INTO workflow_state VALUES(1,3)')
    analysis.commit()
    source_revision = analysis.execute('SELECT catalog_revision FROM workflow_state').fetchone()[0]
    correction.execute('BEGIN IMMEDIATE')
    correction.execute('UPDATE workflow_state SET catalog_revision=4')
    correction.commit()
    analysis.execute('BEGIN IMMEDIATE')
    with pytest.raises(pending.StaleSourceRevision):
        pending.require_source_revision(analysis, source_revision)
        analysis.execute("INSERT INTO saved_runs VALUES('stale')")
    analysis.rollback()
    analysis.execute('BEGIN IMMEDIATE')
    pending.require_source_revision(analysis, 4)
    analysis.execute("INSERT INTO saved_runs VALUES('fresh')")
    analysis.commit()
    assert analysis.execute('SELECT id FROM saved_runs').fetchall() == [('fresh',)]
    analysis.close()
    correction.close()


@pytest.mark.parametrize('same_library', [True, False])
def test_fenced_persistence_uses_one_connection_for_owner_library(same_library):
    owner = sqlite3.connect(':memory:')
    member = owner if same_library else sqlite3.connect(':memory:')
    owner.execute('CREATE TABLE workflow_state(singleton INTEGER PRIMARY KEY,catalog_revision INTEGER)')
    owner.execute('INSERT INTO workflow_state VALUES(1,7)')
    member.execute('CREATE TABLE saved_runs(id TEXT)')
    owner.commit()
    member.commit()
    def insert(conn):
        conn.execute("INSERT INTO saved_runs VALUES('run')")
        return 'run'
    assert pending.persist_fenced(owner, member, 7, insert) == 'run'
    assert member.execute('SELECT id FROM saved_runs').fetchall() == [('run',)]
    with pytest.raises(pending.StaleSourceRevision):
        pending.persist_fenced(owner, member, 6, insert)
    assert member.execute('SELECT COUNT(*) FROM saved_runs').fetchone()[0] == 1
