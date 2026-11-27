"""Durable, transaction-scoped work for cross-library review invalidation.

The caller owns transactions and lock ordering. A pending record belongs in the
same owner transaction as the correction. Applying a job and recording its id
must share one member transaction. Acknowledgements and subsequent corrections
must be serialized against recovery by an owner write transaction.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


OWNER_SCHEMA = """CREATE TABLE IF NOT EXISTS analysis_review_pending (
    operation_id TEXT NOT NULL,
    library TEXT NOT NULL,
    study_ids_json TEXT NOT NULL,
    report_ids_json TEXT NOT NULL,
    aliases_json TEXT NOT NULL,
    source_revision INTEGER NOT NULL,
    reason TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending', 'completed')),
    marked_count INTEGER,
    PRIMARY KEY (operation_id, library)
)"""
MEMBER_SCHEMA = """CREATE TABLE IF NOT EXISTS analysis_review_applied (
    operation_id TEXT PRIMARY KEY,
    marked_count INTEGER NOT NULL DEFAULT 0
)"""
RECEIPT_SCHEMA = """CREATE TABLE IF NOT EXISTS analysis_review_final_receipts (
    operation_id TEXT PRIMARY KEY,
    marking_json TEXT NOT NULL
)"""
BOUNDARY_SCHEMA = """CREATE TABLE IF NOT EXISTS analysis_review_migration_boundary (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), catalog_revision INTEGER NOT NULL
)"""


def _require_transaction(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        raise RuntimeError('review invalidation requires an active transaction')


class StaleSourceRevision(ValueError):
    """A task correction committed after the run's source was read."""


def require_source_revision(conn: sqlite3.Connection, expected: int) -> None:
    """Fence run persistence while the caller holds the owner write lock."""
    _require_transaction(conn)
    if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
        raise ValueError('source revision must be a nonnegative integer')
    row = conn.execute('SELECT catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
    if row is None or row[0] != expected:
        raise StaleSourceRevision('task facts changed during analysis')


def persist_fenced(owner: sqlite3.Connection, member: sqlite3.Connection,
                   expected_revision: int, persist):
    """Persist on the member connection while fencing owner facts.

    ``persist`` uses the supplied connection and does not commit. When the run
    belongs to the owner, pass the same connection for both arguments.
    """
    if owner.in_transaction or member.in_transaction:
        raise RuntimeError('run persistence requires idle connections')
    same = owner is member
    try:
        owner.execute('BEGIN IMMEDIATE')
        require_source_revision(owner, expected_revision)
        if not same:
            member.execute('BEGIN IMMEDIATE')
        result = persist(member)
        if not same:
            member.commit()
        owner.commit()
        return result
    except Exception:
        member.rollback()
        if not same:
            owner.rollback()
        raise


@contextmanager
def run_connection(db_path, owner_path=None, source_revision=None):
    """Open one run write transaction, fencing task facts when supplied."""
    from coscreen import db
    if owner_path is None:
        with closing(db._connect(db_path)) as member, member:
            member.execute('BEGIN IMMEDIATE')
            yield member
        return
    same = Path(db_path).resolve() == Path(owner_path).resolve()
    with closing(db._connect(owner_path)) as owner:
        member = owner if same else db._connect(db_path)
        try:
            owner.execute('BEGIN IMMEDIATE')
            require_source_revision(owner, source_revision)
            if not same:
                member.execute('BEGIN IMMEDIATE')
            yield member
            if not same:
                member.commit()
            owner.commit()
        except Exception:
            member.rollback()
            if not same:
                owner.rollback()
            raise
        finally:
            if not same:
                member.close()


def initialize_owner(conn: sqlite3.Connection) -> None:
    conn.execute(OWNER_SCHEMA)
    conn.execute(RECEIPT_SCHEMA)
    conn.execute(BOUNDARY_SCHEMA)


def initialize_boundary(conn: sqlite3.Connection) -> None:
    conn.execute('INSERT OR IGNORE INTO analysis_review_migration_boundary '
                 'SELECT 1,catalog_revision FROM workflow_state WHERE singleton=1')


def initialize_member(conn: sqlite3.Connection) -> None:
    conn.execute(MEMBER_SCHEMA)


def enqueue(conn: sqlite3.Connection, *, operation_id: str, library: str,
            study_ids, report_ids, aliases: dict, source_revision: int, reason: str) -> None:
    """Record work without ever rewriting an already persisted job."""
    _require_transaction(conn)
    if isinstance(source_revision, bool) or not isinstance(source_revision, int) or source_revision < 0:
        raise ValueError('source revision must be a nonnegative integer')
    values = (operation_id, library, json.dumps(sorted(set(study_ids))),
              json.dumps(sorted(set(report_ids))), json.dumps(aliases, sort_keys=True),
              source_revision, reason)
    conn.execute("""INSERT INTO analysis_review_pending
        (operation_id,library,study_ids_json,report_ids_json,aliases_json,source_revision,reason,state)
        VALUES(?,?,?,?,?,?,?,'pending') ON CONFLICT(operation_id,library) DO NOTHING""", values)
    row = conn.execute("""SELECT operation_id,library,study_ids_json,report_ids_json,
        aliases_json,source_revision,reason FROM analysis_review_pending
        WHERE operation_id=? AND library=?""", values[:2]).fetchone()
    if tuple(row) != values:
        raise ValueError('pending review operation conflicts with existing job')


def pending_for_library(conn: sqlite3.Connection, library: str) -> list[dict]:
    """Read pending jobs in correction order; missing or damaged storage raises."""
    rows = conn.execute("""SELECT operation_id,study_ids_json,report_ids_json,
        aliases_json,source_revision,reason FROM analysis_review_pending
        WHERE library=? AND state='pending' ORDER BY rowid""", (library,)).fetchall()
    jobs = []
    for operation_id, studies, reports, aliases, source_revision, reason in rows:
        studies, reports, aliases = json.loads(studies), json.loads(reports), json.loads(aliases)
        if not isinstance(studies, list) or not isinstance(reports, list) or not isinstance(aliases, dict):
            raise ValueError('invalid pending review scope')
        jobs.append(dict(operation_id=operation_id, study_ids=studies, report_ids=reports,
                         aliases=aliases, source_revision=source_revision, reason=reason))
    return jobs


def review_context(conn: sqlite3.Connection, library: str) -> dict:
    """Read a library's pending jobs and historical uncertainty once."""
    jobs = pending_for_library(conn, library)
    rows = conn.execute("SELECT operation_id,review_marking_json FROM review_correction_operations "
                        "WHERE review_marking_json <> '{}' ").fetchall()
    legacy = False
    for operation_id, raw in rows:
        marking = json.loads(raw)
        if not isinstance(marking, dict):
            raise ValueError('invalid historical marking receipt')
        failures = marking.get('unavailable', [])
        if not isinstance(failures, list):
            raise ValueError('invalid historical marking failures')
        for item in failures:
            if not isinstance(item, dict):
                raise ValueError('invalid historical marking failure')
            if item.get('library') == library and conn.execute(
                    'SELECT 1 FROM analysis_review_pending WHERE operation_id=? AND library=?',
                    (operation_id, library)).fetchone() is None:
                legacy = True
    boundary = conn.execute('SELECT catalog_revision FROM analysis_review_migration_boundary '
                            'WHERE singleton=1').fetchone() if legacy else None
    return {'jobs': jobs, 'legacy': legacy, 'boundary': boundary[0] if boundary else None}


def review_uncertain(conn: sqlite3.Connection, library: str, run: dict | None = None, *, context=None) -> bool:
    """Unknown if work is pending or a legacy failure has no recoverable job."""
    state = context if context is not None else review_context(conn, library)
    if run is None:
        return bool(state['jobs'] or state['legacy'])
    snapshot = run.get('input_snapshot')
    if any(affected_by(job, snapshot) for job in state['jobs']):
        return True
    if state['legacy']:
        revision = snapshot.get('source_catalog_revision') if isinstance(snapshot, dict) else None
        return (state['boundary'] is None or isinstance(revision, bool) or not isinstance(revision, int)
                or revision < state['boundary'])
    return False


def finalize_marking(conn: sqlite3.Connection, operation_id: str, marking: dict) -> dict:
    """Freeze the first reported marking outcome, leaving retries observable separately."""
    _require_transaction(conn)
    if (not isinstance(marking, dict) or not isinstance(marking.get('marked'), dict)
            or not isinstance(marking.get('unavailable'), list)):
        raise ValueError('invalid review marking receipt')
    encoded = json.dumps(marking, sort_keys=True, ensure_ascii=False, allow_nan=False)
    conn.execute('INSERT OR IGNORE INTO analysis_review_final_receipts VALUES(?,?)',
                 (operation_id, encoded))
    row = conn.execute('SELECT marking_json FROM analysis_review_final_receipts WHERE operation_id=?',
                       (operation_id,)).fetchone()
    stored = json.loads(row[0])
    if not isinstance(stored, dict) or not isinstance(stored.get('marked'), dict) or not isinstance(stored.get('unavailable'), list):
        raise ValueError('invalid stored review marking receipt')
    return stored


def merge_marking_receipt(previous: dict, jobs, failures: dict) -> dict:
    """Preserve old failures that have no recoverable journal entry."""
    journaled = {item[0] for item in jobs}
    marking = {'marked': dict(previous.get('marked') or {}),
               'unavailable': [item for item in (previous.get('unavailable') or [])
                               if item.get('library') not in journaled]}
    for library, state, count in jobs:
        if state == 'completed':
            marking['marked'][library] = int(count or 0)
        else:
            marking['unavailable'].append({'library': library,
                                           'code': failures.get(library, 'library_pending')})
    return marking


def predates_correction(job: dict, input_snapshot: dict) -> bool:
    """Treat missing or malformed revision provenance conservatively."""
    revision = input_snapshot.get('source_catalog_revision') if isinstance(input_snapshot, dict) else None
    return (isinstance(revision, bool) or not isinstance(revision, int) or revision < 0
            or revision <= job['source_revision'])


def affected_by(job: dict, input_snapshot) -> bool:
    """Match frozen dependencies; missing identity is conservatively affected."""
    if not predates_correction(job, input_snapshot):
        return False
    if not isinstance(input_snapshot, dict) or not isinstance(input_snapshot.get('effects'), list):
        return True
    aliases = job['aliases']
    def resolve(value):
        seen = set()
        while value in aliases:
            if value in seen:
                return None
            seen.add(value)
            value = aliases[value]
        return value
    studies = {resolve(str(value)) for value in job['study_ids']}
    if None in studies:
        return True
    reports = set(job['report_ids'])
    if not input_snapshot['effects']:
        return True
    for effect in input_snapshot['effects']:
        if not isinstance(effect, dict):
            return True
        report, study = effect.get('source_key'), effect.get('study_id')
        if (reports and not report) or (studies and not study):
            return True
        resolved = resolve(str(study)) if study else None
        if study and resolved is None:
            return True
        if report in reports or resolved in studies:
            return True
    return False


def apply_job(conn: sqlite3.Connection, job: dict) -> None:
    """Mark affected saved runs without rewriting their snapshots or results."""
    from coscreen.review_corrections import _mark_runs_requires_review

    status_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                "AND name='analysis_run_review_status'").fetchone()
    if status_table is None:
        raise sqlite3.OperationalError('analysis review status table is unavailable')
    run_ids = []
    for run_id, raw in conn.execute('SELECT run_id,input_snapshot_json FROM analysis_runs'):
        try:
            snapshot = json.loads(raw)
        except (TypeError, ValueError, RecursionError):
            snapshot = None
        if affected_by(job, snapshot):
            run_ids.append(run_id)
    return _mark_runs_requires_review(conn, run_ids, operation_id=job['operation_id'], reason=job['reason'])


def apply_once(conn: sqlite3.Connection, operation_id: str, apply) -> bool:
    """Apply once inside a caller-owned member transaction; exceptions must roll it back."""
    _require_transaction(conn)
    inserted = conn.execute('INSERT OR IGNORE INTO analysis_review_applied(operation_id) VALUES(?)',
                            (operation_id,)).rowcount
    if not inserted:
        return False
    count = apply(conn)
    if count is not None:
        conn.execute('UPDATE analysis_review_applied SET marked_count=? WHERE operation_id=?',
                     (int(count), operation_id))
    return True


def complete(conn: sqlite3.Connection, operation_id: str, library: str, marked_count: int = 0) -> None:
    _require_transaction(conn)
    changed = conn.execute("""UPDATE analysis_review_pending SET state='completed',marked_count=?
        WHERE operation_id=? AND library=? AND state='pending'""", (marked_count, operation_id, library)).rowcount
    if not changed:
        row = conn.execute("SELECT state FROM analysis_review_pending WHERE operation_id=? AND library=?",
                           (operation_id, library)).fetchone()
        if row is None or row[0] != 'completed':
            raise ValueError('pending review job does not exist')


def recover(owner: sqlite3.Connection, member: sqlite3.Connection, library: str, apply) -> int:
    """Recover in FIFO order, committing the member before the owner acknowledgements.

    ``apply(member, job)`` must mark every affected historical run using the
    recorded source revision or conservatively mark ambiguous runs. Callers must
    use the same owner-then-member lock order for corrections, run creation and
    review confirmation. This function owns both transactions.
    """
    if owner is member or owner.in_transaction or member.in_transaction:
        raise RuntimeError('recovery requires two idle connections')
    try:
        owner.execute('BEGIN IMMEDIATE')
        jobs = pending_for_library(owner, library)
        if not jobs:
            owner.commit()
            return 0
        member.execute('BEGIN IMMEDIATE')
        initialize_member(member)
        for job in jobs:
            apply_once(member, job['operation_id'], lambda conn: apply(conn, job))
        member.commit()
        for job in jobs:
            count = member.execute('SELECT marked_count FROM analysis_review_applied WHERE operation_id=?',
                                   (job['operation_id'],)).fetchone()
            if count is None:
                raise sqlite3.OperationalError('member application record is unavailable')
            complete(owner, job['operation_id'], library, count[0])
        owner.commit()
        return len(jobs)
    except Exception:
        member.rollback()
        owner.rollback()
        raise
