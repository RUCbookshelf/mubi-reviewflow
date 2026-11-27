"""Fail-closed review state for saved runs awaiting cross-library invalidation."""
from contextlib import closing, nullcontext
from pathlib import Path
import json
import sqlite3

from fastapi import HTTPException

from coscreen import (analysis_review_pending as pending, review_workflow as workflow,
                      task_collaboration, tasks)


def apply_review_uncertainty(app, task_id, user, library_path, payload):
    """Reconcile pending work, then read status under the task owner lock."""
    targets = payload['runs'] if 'runs' in payload else [payload]
    try:
        runtime = app.state.review_workflow
        info = runtime.task_lookup(task_id)
        canonical_id = info.task_id
        collaboration_path = task_collaboration.shared_store_path(info.dir)
        task_owner = task_collaboration.get_owner(collaboration_path, task_id=canonical_id)
        if task_owner is None:
            if not runtime.visible(info, user):
                raise HTTPException(403, 'Task access denied.')
            owner_path = Path(library_path)
        else:
            if not (task_owner['owner_user_id'] == user['user_id'] or
                    task_collaboration.is_participant(collaboration_path, user['user_id'], task_id=canonical_id)):
                raise HTTPException(403, 'Task access denied.')
            owner_path = info.dir / (tasks.slugify_screener(task_owner['owner_username']) + '.db')
        library = Path(library_path).name
        same = owner_path.resolve() == Path(library_path).resolve()
        with closing(workflow.connect(owner_path, read_only=True)) as conn:
            has_pending = bool(pending.pending_for_library(conn, library))
        if has_pending and not same:
            try:
                with closing(workflow.connect(owner_path)) as owner, closing(workflow.connect(library_path)) as member:
                    owner.execute('PRAGMA busy_timeout=100')
                    member.execute('PRAGMA busy_timeout=100')
                    pending.recover(owner, member, library, pending.apply_job)
            except (sqlite3.Error, OSError, ValueError):
                pass  # Recheck the durable pending work under the lock below.
        # Corrections and review confirmations use the same owner -> member
        # lock order; each response is linearized within this transaction.
        with closing(workflow.connect(owner_path)) as owner:
            owner.execute('PRAGMA busy_timeout=100')
            owner.execute('BEGIN IMMEDIATE')
            try:
                connection = nullcontext(owner) if same else closing(workflow.connect(library_path, read_only=True))
                with connection as member:
                    member.execute('PRAGMA busy_timeout=100')
                    from coscreen.analysis_storage import _run_review_status
                    state = pending.review_context(owner, library)
                    for run in targets:
                        if 'input_snapshot' in run:
                            snapshot = run['input_snapshot']
                        else:
                            row = member.execute('SELECT input_snapshot_json FROM analysis_runs WHERE run_id=?',
                                                 (run['run_id'],)).fetchone()
                            try:
                                snapshot = json.loads(row[0]) if row else None
                            except (TypeError, ValueError):
                                snapshot = None
                        uncertain = pending.review_uncertain(owner, library, {'input_snapshot': snapshot}, context=state)
                        if uncertain:
                            run['review_status_unknown'] = True
                            run['review_status'] = 'unknown'
                        else:
                            run.pop('review_status_unknown', None)
                            run.update(_run_review_status(member, run['run_id']))
                owner.commit()
            except Exception:
                owner.rollback()
                raise
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError):
        for run in targets:
            run['review_status_unknown'] = True
            run['review_status'] = 'unknown'
    return payload
