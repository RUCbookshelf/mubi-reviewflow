"""Read aggregate progress for usernames already authorized by the caller."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Iterable

from coscreen import config, tasks


def _safe_task_dir(task_id: str, data_dir: str | Path) -> Path:
    if (not isinstance(task_id, str) or not task_id or len(task_id) > 200
            or any(ch in task_id for ch in "/\\\x00") or task_id in {".", ".."}):
        raise ValueError("invalid task identity")
    root = tasks.tasks_root(data_dir).resolve()
    directory = root / task_id
    try:
        resolved = directory.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ValueError("task path is unavailable") from exc
    info = tasks.find_task(task_id, data_dir)
    if (info is None or info.degraded or info.task_id != task_id
            or info.dir.resolve() != resolved or resolved.parent != root):
        raise ValueError("task registration is unavailable")
    return resolved


def _participant_names(usernames: Iterable[str]) -> list[str]:
    if isinstance(usernames, (str, bytes)):
        raise ValueError("usernames must be an iterable of authenticated usernames")
    names: list[str] = []
    seen: set[str] = set()
    for username in usernames:
        if (not isinstance(username, str) or not username or username != username.strip()
                or len(username) > 64
                or any(ord(ch) < 32 or ch in "/\\\x00" for ch in username)):
            raise ValueError("invalid authenticated username")
        if username not in seen:
            names.append(username)
            seen.add(username)
    return names


def _readonly_connection(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.execute("PRAGMA query_only=ON")
    return conn


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _screen_progress(conn: sqlite3.Connection, table: str, *,
                     exclude_keys: set[str] | None = None) -> dict[str, object]:
    """exclude_keys（T1-F/D1-72 活动视图口径）：已归档报告键，总数与已完成
    同时排除。缺省 None/空集 = 旧行为（执行的 SQL 逐字不变）。排除路径用同
    一 WHERE 的键化变体 + Python 过滤，不做字符串拼接 SQL；updated_at 只在
    未排除行上取 MAX（整行与活动视图口径自洽）。"""
    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    if not _has_table(conn, "articles"):
        return {"completed": 0, "total": 0, "updated_at": None}
    # table 只来自固定枚举（decisions / stage2_decisions）；scope 片段是否会追加
    # 也由固定条件决定，因此各分支各写一条字面量 SQL，不做字符串拼接。
    scoped = table == 'stage2_decisions' and _has_table(conn, 'decisions')
    if not excluded:
        if scoped:
            total = int(conn.execute(
                "SELECT COUNT(*) FROM articles a WHERE is_duplicate_of IS NULL "
                "AND EXISTS(SELECT 1 FROM decisions initial WHERE initial.zotero_key=a.zotero_key "
                "AND initial.decision IN ('include','maybe'))"
            ).fetchone()[0])
        else:
            total = int(conn.execute(
                "SELECT COUNT(*) FROM articles a WHERE is_duplicate_of IS NULL"
            ).fetchone()[0])
    elif scoped:
        keys = [row[0] for row in conn.execute(
            "SELECT a.zotero_key FROM articles a WHERE is_duplicate_of IS NULL "
            "AND EXISTS(SELECT 1 FROM decisions initial WHERE initial.zotero_key=a.zotero_key "
            "AND initial.decision IN ('include','maybe'))"
        ).fetchall()]
        total = sum(1 for key in keys if str(key) not in excluded)
    else:
        keys = [row[0] for row in conn.execute(
            "SELECT a.zotero_key FROM articles a WHERE is_duplicate_of IS NULL"
        ).fetchall()]
        total = sum(1 for key in keys if str(key) not in excluded)
    if not _has_table(conn, table):
        return {"completed": 0, "total": total, "updated_at": None}
    if not excluded:
        if scoped:
            completed, updated_at = conn.execute(
                "SELECT COUNT(*), MAX(d.updated_at) FROM stage2_decisions d "
                "JOIN articles a ON a.zotero_key=d.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND d.decision IN (?, ?, ?) "
                "AND EXISTS(SELECT 1 FROM decisions initial WHERE initial.zotero_key=a.zotero_key "
                "AND initial.decision IN ('include','maybe'))",
                tuple(config.DECISIONS),
            ).fetchone()
        elif table == 'stage2_decisions':
            completed, updated_at = conn.execute(
                "SELECT COUNT(*), MAX(d.updated_at) FROM stage2_decisions d "
                "JOIN articles a ON a.zotero_key=d.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND d.decision IN (?, ?, ?)",
                tuple(config.DECISIONS),
            ).fetchone()
        else:
            completed, updated_at = conn.execute(
                "SELECT COUNT(*), MAX(d.updated_at) FROM decisions d "
                "JOIN articles a ON a.zotero_key=d.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND d.decision IN (?, ?, ?)",
                tuple(config.DECISIONS),
            ).fetchone()
    else:
        if scoped:
            rows = conn.execute(
                "SELECT d.zotero_key, d.updated_at FROM stage2_decisions d "
                "JOIN articles a ON a.zotero_key=d.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND d.decision IN (?, ?, ?) "
                "AND EXISTS(SELECT 1 FROM decisions initial WHERE initial.zotero_key=a.zotero_key "
                "AND initial.decision IN ('include','maybe'))",
                tuple(config.DECISIONS),
            ).fetchall()
        elif table == 'stage2_decisions':
            rows = conn.execute(
                "SELECT d.zotero_key, d.updated_at FROM stage2_decisions d "
                "JOIN articles a ON a.zotero_key=d.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND d.decision IN (?, ?, ?)",
                tuple(config.DECISIONS),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT d.zotero_key, d.updated_at FROM decisions d "
                "JOIN articles a ON a.zotero_key=d.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND d.decision IN (?, ?, ?)",
                tuple(config.DECISIONS),
            ).fetchall()
        kept = [row for row in rows if str(row[0]) not in excluded]
        completed = len(kept)
        updated_at = max((row[1] for row in kept if row[1] is not None), default=None)
    return {"completed": int(completed), "total": total, "updated_at": updated_at}


def _coding_progress(conn: sqlite3.Connection, actor_db: Path, owner_db: Path, *,
                     exclude_keys: set[str] | None = None) -> dict[str, object]:
    if not all(_has_table(conn, name) for name in ("articles", "decisions")):
        return {"completed": 0, "total": 0, "updated_at": None}

    # Keep the same stage2-include, then stage1-include fallback as coding_progress().
    queue = []
    if _has_table(conn, "stage2_decisions"):
        queue = [row[0] for row in conn.execute(
            "SELECT s.zotero_key FROM stage2_decisions s "
            "LEFT JOIN articles a ON a.zotero_key=s.zotero_key "
            "WHERE s.decision='include' ORDER BY a.import_order, s.zotero_key"
        )]
    if not queue:
        queue = [row[0] for row in conn.execute(
            "SELECT d.zotero_key FROM decisions d "
            "LEFT JOIN articles a ON a.zotero_key=d.zotero_key "
            "WHERE d.decision='include' ORDER BY a.import_order, d.zotero_key"
        )]
        if _has_table(conn, 'stage2_decisions'):
            maybe = {r[0] for r in conn.execute("SELECT zotero_key FROM stage2_decisions WHERE decision='maybe'")}
            queue = [key for key in queue if key not in maybe]
    # T1-F/D1-72：已归档报告移出队列——total 与 completed 同时排除
    # （complete_keys 只统计队列内键，队列过滤即全覆盖）。空集 = 旧行为。
    if exclude_keys:
        excluded = {str(key) for key in exclude_keys}
        queue = [key for key in queue if str(key) not in excluded]
    total = len(queue)
    dimensions = ([row[0] for row in conn.execute("SELECT id FROM coding_dimensions")]
                  if _has_table(conn, "coding_dimensions") else [])
    has_values = _has_table(conn, "coding_values")
    if not dimensions or not queue or not has_values:
        updated_at = (conn.execute("SELECT MAX(updated_at) FROM coding_values").fetchone()[0]
                      if has_values else None)
        return {"completed": 0, "total": total, "updated_at": updated_at}

    from coscreen.coding_evidence import complete_keys
    completed = len(complete_keys(actor_db, owner_db, queue))
    updated_at = conn.execute("SELECT MAX(updated_at) FROM coding_values").fetchone()[0]
    return {"completed": completed, "total": total, "updated_at": updated_at}


def list_team_progress(
    task_id: str,
    authorized_usernames: Iterable[str],
    data_dir: str | Path = "data",
    *,
    owner_db: Path | None = None,
    collaboration_store: str | Path | None = None,
    arbitration_user_ids: dict[str, str | int] | None = None,
) -> list[dict[str, object]]:
    """List counts and timestamps for caller-authorized task users.

    The caller must resolve these usernames from authenticated task membership.
    Missing participant databases are reported as zero progress and are never
    created.

    Arbitration contract (frozen 2026-11-18): when ``collaboration_store`` is
    given, every row additionally carries an ``"arbitration"`` object
    ``{"stage1": ..., "stage2": ...}``; each stage holds ``{"completed": int,
    "total": int, "status": "open" | "completed" | None, "updated_at": str |
    None}`` — the arbitrator's latest session summary for that stage (total =
    that session's queue size: frozen for completed sessions, refreshed on the
    next open). Entries are looked up by the member's user id string via
    ``arbitration_user_ids`` (username -> user id; the collaboration store
    keeps no username<->user-id mapping, so the caller supplies its
    authenticated-membership mapping). Members without a mapping entry or
    without any session, and any missing store/table/read failure, all degrade
    to the two-stage zero object (completed 0 / total 0 / status None); only
    counts and session status are ever returned (never queue items, votes, or
    screener names). ``collaboration_store=None`` (default) keeps rows exactly
    on the previous contract: no ``"arbitration"`` key at all.
    """
    task_dir = _safe_task_dir(task_id, data_dir)
    # T1-F/D1-72：属主库归档键整批读一次（属主行与成员行同口径排除——标记
    # 只写属主库）。读失败抛 ArchiveUnavailable，由调用端点译成 503
    # storage_unavailable（D1-32，不静默当作无归档）。owner_db 未给（旧直接
    # 调用方）保持旧行为：不过滤。
    archived_keys: set[str] = set()
    if owner_db is not None:
        from coscreen import review_corrections
        archived_keys = review_corrections.archived_report_keys_for(owner_db)
    arbitration: dict[str, dict[str, dict]] = {}
    if collaboration_store is not None:
        from coscreen.arbitration_session import session_progress
        arbitration = session_progress(collaboration_store, task_id)
    result: list[dict[str, object]] = []
    for username in _participant_names(authorized_usernames):
        member_arbitration = None
        if collaboration_store is not None:
            member_arbitration = {
                "stage1": {"completed": 0, "total": 0,
                           "status": None, "updated_at": None},
                "stage2": {"completed": 0, "total": 0,
                           "status": None, "updated_at": None},
            }
            actor_id = (None if arbitration_user_ids is None
                        else arbitration_user_ids.get(username))
            if actor_id is not None:
                member_arbitration = arbitration.get(
                    str(actor_id), member_arbitration)
        slug = tasks.slugify_screener(username)
        path = task_dir / f"{slug}.db"
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(task_dir)
        except FileNotFoundError:
            row = {
                "username": username,
                "stage1": {"completed": 0, "total": 0, "updated_at": None},
                "stage2": {"completed": 0, "total": 0, "updated_at": None},
                "coding": {"completed": 0, "total": 0, "updated_at": None},
            }
            if member_arbitration is not None:
                row["arbitration"] = member_arbitration
            result.append(row)
            continue
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("participant database path is unavailable") from exc
        if not resolved.is_file():
            raise ValueError("participant database path is unavailable")
        if resolved.parent != task_dir or resolved.name != path.name:
            raise ValueError("participant database path is unavailable")
        with closing(_readonly_connection(resolved)) as conn:
            row = {
                "username": username,
                "stage1": _screen_progress(conn, "decisions",
                                           exclude_keys=archived_keys),
                "stage2": _screen_progress(conn, "stage2_decisions",
                                           exclude_keys=archived_keys),
                "coding": _coding_progress(conn, resolved, owner_db or resolved,
                                           exclude_keys=archived_keys),
            }
            if member_arbitration is not None:
                row["arbitration"] = member_arbitration
            result.append(row)
    return result
