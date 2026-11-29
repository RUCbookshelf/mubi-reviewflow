"""Read-only full-text facts for an already authorized set of report keys.

This module does not establish a work domain or authorize a caller. Callers must
derive keys under the existing workflow read guard before invoking it. The
attachment table is read from the current actor's connection only.
"""
from __future__ import annotations

import sqlite3
import stat
from pathlib import Path
from typing import Iterable

from coscreen import review_workflow

_BATCH = 400


def _selected_rows(conn: sqlite3.Connection, kind: str, keys: list[str]) -> dict[str, str]:
    if kind == 'retrieval':
        table = 'review_report_retrieval'
        query_prefix = 'SELECT report_id,status FROM review_report_retrieval WHERE report_id IN ('
    elif kind == 'attachment':
        table = 'fulltexts'
        query_prefix = 'SELECT zotero_key,path FROM fulltexts WHERE zotero_key IN ('
    else:
        raise ValueError('Unknown full-text fact kind')
    if not review_workflow.has_table(conn, table):
        return {}
    result = {}
    for start in range(0, len(keys), _BATCH):
        batch = keys[start:start + _BATCH]
        placeholders = ','.join('?' for _ in batch)  # Only question marks; keys are bound.
        for key, value in conn.execute(query_prefix + placeholders + ')', batch):
            result[str(key)] = value
    return result


def _attachment_state(raw_path: str | None, task_root: Path) -> str:
    if raw_path is None:
        return 'missing'
    if not raw_path:
        return 'unavailable'
    try:
        resolved = Path(raw_path).resolve()
        resolved.relative_to(task_root.resolve())
        info = resolved.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 100 * 1024 * 1024:
            return 'unavailable'
        with resolved.open('rb') as stream:
            stream.read(1)
        return 'available'
    except FileNotFoundError:
        return 'missing'
    except (OSError, ValueError, RuntimeError):
        return 'unavailable'


def project_fulltext_facts(owner_conn: sqlite3.Connection,
                           actor_conn: sqlite3.Connection | None,
                           authorized_keys: Iterable[str],
                           task_root: Path) -> dict[str, dict]:
    """Project independent retrieval and actor-attachment axes, without writes.

    A missing retrieval row means null. A missing attachment row means missing;
    invalid, inaccessible, oversized, or outside-task paths are unavailable.
    If the actor connection is unavailable, the attachment axis is unavailable.
    SQLite read
    errors propagate to the caller, which must apply its normal 503 mapping.
    Keys must already have been authorized and source-scoped by the caller.
    """
    keys = list(dict.fromkeys(authorized_keys))
    if not keys:
        return {}
    retrieval = _selected_rows(owner_conn, 'retrieval', keys)
    attachments = (_selected_rows(actor_conn, 'attachment', keys)
                   if actor_conn is not None else {})
    return {key: {'retrieval_state': retrieval.get(key),
                  'attachment_state': (_attachment_state(attachments.get(key), task_root)
                                       if actor_conn is not None else 'unavailable')}
            for key in keys}
