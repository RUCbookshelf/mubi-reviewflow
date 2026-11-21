"""Read adjudicated history locks for HTTP consumers without route-module coupling."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import Protocol

from fastapi import HTTPException

from coscreen import review_workflow as store
from coscreen.screening_arbitration import ArbitrationAttestationStoreUnavailable
from coscreen.team_history_guard import adjudicated_history_keys_on


class _TaskIdentity(Protocol):
    task_id: str


class HistoryReadContext(Protocol):
    """The persisted identity and store needed by the read service."""

    task_kind: str
    info: _TaskIdentity
    collaboration_db: Path


def adjudicated_history_by_stage(
    ctx: HistoryReadContext, stages: Iterable[str],
) -> dict[str, frozenset[str]]:
    """Read the exact item/stage locks enforced by the team history write guard."""
    stages = {"screen", "fulltext"}.intersection(stages)
    if ctx.task_kind != "team" or not stages:
        return {}
    try:
        with closing(store.connect(ctx.collaboration_db, read_only=True)) as conn:
            # Both stages use one snapshot, without migrations or store changes.
            conn.execute("BEGIN")
            return {stage: adjudicated_history_keys_on(
                conn, task_id=ctx.info.task_id, stage=stage) for stage in stages}
    except sqlite3.ProgrammingError:
        raise
    except (ArbitrationAttestationStoreUnavailable, sqlite3.DatabaseError, OSError) as exc:
        raise HTTPException(503, {
            "error_code": "team.flow.unavailable",
            "message_key": "team.flow.unavailable",
            "params": {"reason": "collab_unreadable"},
            "message": "任务团队读取暂时不可用，请稍后重试。",
        }) from exc
