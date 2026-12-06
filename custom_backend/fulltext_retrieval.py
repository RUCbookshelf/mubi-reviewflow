"""Reports whose full text is recorded as not retrieved (read-only lookups).

The retrieval status of a report is a task fact kept in the owner's library
(table ``review_report_retrieval``). A report recorded as ``not_retrieved``
has no full text to judge, so it leaves the full-text work: the decidable
queue, the "next" navigation and the pending counts leave it out, and full-text
decisions are refused while the record stands. The list of all reports still
shows it with its own status. Nothing here writes: the record is changed
through the existing retrieval correction, and every count is derived again
from the table on the next read.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from coscreen import review_workflow as store

#: Status value of a report recorded as not retrieved.
NOT_RETRIEVED = 'not_retrieved'
#: Queue / write-gate token for a report that has no full text to judge.
NOT_RETRIEVED_REASON = 'fulltext_not_retrieved'

#: Keys are bound per chunk; the list only repeats the placeholder.
_CHUNK = 400


class RetrievalUnavailable(RuntimeError):
    """The retrieval records could not be read (callers answer 503)."""


def not_retrieved_keys_on(conn: sqlite3.Connection,
                          keys: Iterable[str] | None = None) -> set[str]:
    """Keys of the reports recorded as not retrieved, optionally within ``keys``.

    A library without the table has no such record. ``keys`` are bound as
    parameters in fixed-size chunks.
    """
    if not store.has_table(conn, 'review_report_retrieval'):
        return set()
    if keys is None:
        return {str(row[0]) for row in conn.execute(
            "SELECT report_id FROM review_report_retrieval WHERE status='not_retrieved'")}
    wanted = [str(key) for key in keys]
    found: set[str] = set()
    for start in range(0, len(wanted), _CHUNK):
        batch = wanted[start:start + _CHUNK]
        marks = ','.join('?' for _ in batch)  # Only question marks; keys are bound.
        found.update(str(row[0]) for row in conn.execute(
            f"SELECT report_id FROM review_report_retrieval WHERE status='not_retrieved' "
            f"AND report_id IN ({marks})", batch))
    return found


def not_retrieved_keys(owner_db: Path, keys: Iterable[str] | None = None) -> set[str]:
    """:func:`not_retrieved_keys_on` on a read-only connection of the owner's library.

    Raises :class:`RetrievalUnavailable` when the records cannot be read; callers
    translate it, they never treat an unreadable library as "no such report".
    """
    if not owner_db.is_file():
        return set()
    try:
        with closing(store.connect(owner_db, read_only=True)) as conn:
            return not_retrieved_keys_on(conn, keys)
    except (OSError, sqlite3.DatabaseError) as exc:
        raise RetrievalUnavailable(str(exc)) from exc


def retrieval_edit_allowed(ctx, state: dict | None = None) -> bool:
    """Whether the user may change retrieval records of this task now.

    Solo tasks: the task owner (manager) of a task that is not read-only. Team
    tasks: only while all three stages are paused, by a member who may write the
    consensus — the record is a shared fact, so it is edited outside screening.
    """
    if ctx.info.degraded:
        return False
    if ctx.task_kind != 'team':
        return bool(ctx.can_manage)
    from coscreen import task_collaboration
    if state is None:
        state = store.settings(ctx.owner_db)
    return (all(state['stages'][stage]['mode'] == 'paused' for stage in ('screen', 'fulltext', 'coding'))
            and task_collaboration.has_team_action_role(ctx.collaboration_db,
                user_id=int(ctx.user['user_id']), action='consensus:write',
                task_id=ctx.info.task_id))
