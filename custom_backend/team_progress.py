"""Read aggregate progress for usernames already authorized by the caller."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Iterable

from coscreen import config, task_collaboration, tasks
from custom_backend.fulltext_retrieval import not_retrieved_keys, not_retrieved_keys_on

logger = logging.getLogger(__name__)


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


def _pending_title_review_keys(conn: sqlite3.Connection) -> set[str]:
    """同名核验尚未裁决的组成员键——与初筛进度/队列同一可筛判据
    （``coscreen.db.get_progress``、``fulltext.stage2_queue``）。库内没有
    核验表（旧库/成员副本）时视为无待核验组，返回空集。"""
    if not (_has_table(conn, "title_duplicate_members")
            and _has_table(conn, "title_duplicate_reviews")):
        return set()
    return {str(row[0]) for row in conn.execute(
        "SELECT m.zotero_key FROM title_duplicate_members m "
        "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
        "WHERE m.imported_in_batch=1 AND r.status IN ('pending','undecided')")}


def _screen_progress(conn: sqlite3.Connection, table: str, *,
                     exclude_keys: set[str] | None = None) -> dict[str, object]:
    """exclude_keys（T1-F/D1-72 活动视图口径）：已归档报告键，总数与已完成
    同时排除。缺省 None/空集 = 旧行为（执行的 SQL 逐字不变）。排除路径用同
    一 WHERE 的键化变体 + Python 过滤，不做字符串拼接 SQL；updated_at 只在
    未排除行上取 MAX（整行与活动视图口径自洽）。

    同名核验待裁决的组成员与单人 ``/progress``、文章列表同一口径：尚不可筛
    → 总数与已完成同时不计（并入排除集，走同一条键化路径）。"""
    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    if not _has_table(conn, "articles"):
        return {"completed": 0, "total": 0, "updated_at": None}
    excluded |= _pending_title_review_keys(conn)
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


# ---------------------------------------------------------------------------
# 团队任务的队列资格口径（与工作队列/保存门同一按键通道）
# ---------------------------------------------------------------------------

#: 按队列资格计数的三个界面阶段。
_QUEUE_STAGES = ("screen", "fulltext", "coding")


def queue_stage_domains(runtime, task_id: str, user: dict) -> dict[str, dict] | None:
    """团队任务三个阶段的全队工作域（与 ``GET /work-queue/{stage}`` 同规则）。

    每个阶段给出 ``keys``（成员现在可以处理的报告，按属主目录序）；
    复筛另给出 ``completed``（全队已完成、成员不可再投的键）：

    - 初筛：属主目录的规范报告（非确认重复、不在待裁决的同名核验组、未归档）
      ∩ 该阶段来源策略允许的来源；
    - 复筛：初筛结果已定（封存见证，或当前名册的票）∩ 来源策略；
    - 编码：复筛终局纳入 ∩ 来源策略。

    事实在同一受保护按键作用域里读取——与工作队列、保存门是同一条通道，
    所以成员加入前已封存的报告对后加入成员同样计入。全程只读：用只读上下
    文取属主库路径，不懒建成员库、不同步成员目录（团队进度是纯读端点）。
    按键通道不可用（typed 团队读错误、协作库锁忙等）时返回 ``None``，调用方
    保留按成员库计数的既有读数，不因此让进度读取失败。
    """
    from fastapi import HTTPException

    from coscreen import review_corrections as corrections
    from coscreen import review_workflow as workflow_store
    from coscreen.team_flow_types import TeamOperation
    from coscreen.team_history_guard import adjudicated_history_keys_on
    from custom_backend.team_keyed_reads import protected_keyed_read_scope
    from custom_backend.team_screening_runtime import (
        team_chain_view,
        team_stage_view,
    )

    try:
        info = runtime.task_lookup(task_id)
        task_id = info.task_id
        with runtime.lock(task_id):
            ctx = runtime.readonly_context(task_id, user)
            try:
                archived = corrections.archived_report_keys_for(ctx.owner_db)
            except corrections.ArchiveUnavailable as exc:
                raise runtime._screener_library_503() from exc
            domain = tuple(
                str(row["zotero_key"]) for row in runtime.article_rows(ctx.owner_db, compact=True)
                if row.get("is_duplicate_of") is None
                and str(row["zotero_key"]) not in archived)
            settings, sources = workflow_store.settings_and_sources(ctx.owner_db)
            allowed = {stage: set(runtime._allowed_source_ids(settings["stages"][stage], sources))
                       for stage in _QUEUE_STAGES}
            links = workflow_store.source_links(ctx.owner_db)
            domains = {stage: {"keys": [], "completed": set()} for stage in _QUEUE_STAGES}
            if not domain:
                return domains
            operation = TeamOperation(name="work_items_read", stage="fulltext")
            with protected_keyed_read_scope(runtime, info, dict(user),
                                            operation=operation, item_keys=domain) as scope:
                canonical = set(scope.canonical_keys())
                fulltext_chain = team_chain_view(scope, "stage2", item_keys=domain)
                coding_chain = team_chain_view(scope, "coding", item_keys=domain)
                stage2_view = team_stage_view(scope, "stage2", item_keys=domain)
                completed = (set(stage2_view.completion)
                             | set(adjudicated_history_keys_on(
                                 scope.collab_connection(), task_id=task_id,
                                 stage="fulltext")))

            def cleared(view) -> list[str]:
                return [key for key in domain
                        if key not in view.issues
                        and key in view.chain
                        and view.chain[key].cleared is True]

            # 全文记为未获取的报告没有全文可判：同时离开复筛的工作域与已完成集
            # （总数与已完成一起缩小，不出现「剩余 N 而队列为空」），另记一份供
            # 界面显示「未获取 N」。记录改动后下一次读取自动重算。
            unacquired = (not_retrieved_keys(ctx.owner_db, domain)
                          if ctx.owner_db.is_file() else set())
            fulltext_cleared = cleared(fulltext_chain)
            pools = {"screen": [key for key in domain if key in canonical],
                     "fulltext": [key for key in fulltext_cleared if key not in unacquired],
                     "coding": cleared(coding_chain)}
            for stage, keys in pools.items():
                domains[stage]["keys"] = [
                    key for key in keys
                    if set(links.get(key) or {workflow_store.UNASSIGNED}) & allowed[stage]]
            domains["fulltext"]["completed"] = {key for key in completed
                                                if key not in unacquired}
            domains["fulltext"]["not_retrieved"] = [
                key for key in fulltext_cleared if key in unacquired
                and set(links.get(key) or {workflow_store.UNASSIGNED}) & allowed["fulltext"]]
            return domains
    except task_collaboration.CollaborationStoreCorruptError:
        raise  # 永久损坏交全局处理器（desktop 409 修库指引 / server 503）
    except (HTTPException, sqlite3.Error, OSError, RuntimeError) as exc:
        logger.warning("queue-scoped progress unavailable for task %s: %s", task_id, exc)
        return None


def work_roles(store: Path, task_id: str, user_id: int) -> tuple[bool, bool]:
    """成员当前的工作角色 ``(可筛选, 可编码)``——单一有效业务角色判定。

    coder 恒可筛选、可编码；reconciler 按「允许参与筛选」开关决定是否筛选，
    不可编码；未配置/冲突/不在名册 → 两者皆否。属主的管理身份不参与判定。
    """
    roster = task_collaboration.active_screening_roster(store, task_id=task_id) or []
    entry = next((row for row in roster if row.get("user_id") == user_id), None)
    if entry is None or entry.get("conflict"):
        return False, False
    coder = entry.get("role") == "coder"
    return bool(entry.get("required_screener") is True), coder


def _own_decisions(conn: sqlite3.Connection, table: str,
                   keys: set[str]) -> dict[str, tuple[str, object]]:
    """成员库内落在 ``keys`` 上的已保存决定 {键: (决定, 更新时间)}。
    table 只来自固定枚举（decisions / stage2_decisions），各写一条字面量 SQL。"""
    sql = ("SELECT zotero_key, decision, updated_at FROM decisions WHERE decision IN (?, ?, ?)"
           if table == "decisions" else
           "SELECT zotero_key, decision, updated_at FROM stage2_decisions WHERE decision IN (?, ?, ?)")
    return {str(row[0]): (row[1], row[2]) for row in conn.execute(sql, tuple(config.DECISIONS))
            if str(row[0]) in keys}


def _queue_coding_progress(conn: sqlite3.Connection, actor_db: Path, owner_db: Path,
                           queue: list[str]) -> dict[str, object]:
    """队列给定时的编码进度，与 ``coding.coding_progress(queue=...)`` 同四键；
    维度与已填值经调用方的只读连接读取（成员库读路径不取写锁）。"""
    from coscreen.coding_evidence import complete_keys

    dimensions = ([int(row[0]) for row in conn.execute("SELECT id FROM coding_dimensions")]
                  if _has_table(conn, "coding_dimensions") else [])
    filled: dict[int, set[str]] = {}
    if dimensions and queue and _has_table(conn, "coding_values"):
        wanted = set(queue)
        for dim_id, key in conn.execute(
                "SELECT dimension_id, zotero_key FROM coding_values "
                "WHERE TRIM(COALESCE(value, '')) <> ''"):
            if str(key) in wanted:
                filled.setdefault(int(dim_id), set()).add(str(key))
        coded = len(complete_keys(actor_db, owner_db, list(queue)))
    else:
        coded = 0
    return {"total": len(queue), "coded": coded, "remaining": len(queue) - coded,
            "per_dimension": {dim_id: len(filled.get(dim_id, ())) for dim_id in dimensions}}


def queue_scoped_counts(conn: sqlite3.Connection, actor_db: Path, owner_db: Path,
                        domains: dict[str, dict], *, screener: bool,
                        coder: bool) -> dict[str, dict]:
    """一名成员在团队工作域上的三阶段读数。

    - 初筛/复筛 ``completed``：成员本人已保存、且落在该阶段工作域内的决定数；
      复筛再加上全队已完成的报告（这些报告成员已无可投之票，不再算作
      剩余）。``by_decision`` 只统计本人决定（双盲：不读他人票）。
    - 编码：工作域内的完成篇数（与单人 ``coding_progress`` 同判据）。
    - 没有该阶段工作角色的成员没有该阶段的工作：0/0。
    """
    counts: dict[str, dict] = {}
    for stage, table in (("screen", "decisions"), ("fulltext", "stage2_decisions")):
        keys = set(domains[stage]["keys"]) if screener else set()
        own = _own_decisions(conn, table, keys) if keys else {}
        done = set(own)
        if stage == "fulltext":
            done |= set(domains[stage]["completed"]) & keys
        by_decision: dict[str, int] = {}
        for decision, _stamp in own.values():
            by_decision[decision] = by_decision.get(decision, 0) + 1
        counts[stage] = {
            "completed": len(done), "total": len(keys), "by_decision": by_decision,
            "updated_at": max((stamp for _decision, stamp in own.values()
                               if stamp is not None), default=None)}
        if stage == "fulltext":
            # 全文未获取的报告：不在工作域内，单独给出篇数供界面显示。
            counts[stage]["not_retrieved"] = (
                len(domains[stage].get("not_retrieved") or []) if screener else 0)
    queue = list(domains["coding"]["keys"]) if coder else []
    progress = _queue_coding_progress(conn, actor_db, owner_db or actor_db, queue)
    # ``completed`` 与筛选两段同名（团队进度行），``coded`` 与单人进度同形。
    progress["completed"] = progress["coded"]
    progress["updated_at"] = (conn.execute("SELECT MAX(updated_at) FROM coding_values").fetchone()[0]
                              if _has_table(conn, "coding_values") else None)
    counts["coding"] = progress
    return counts


def screening_stage_block(counts: dict) -> dict[str, int]:
    """队列口径读数 → 与单人进度同形的筛选块
    ``{total, screened, remaining, include, exclude, maybe}``。

    复筛块在任务里有全文未获取的报告时多一个 ``not_retrieved``（篇数，已在
    total 之外）；没有这类报告时形状不变。"""
    by_decision = counts["by_decision"]
    block = {"total": counts["total"], "screened": counts["completed"],
             "remaining": counts["total"] - counts["completed"],
             "include": by_decision.get("include", 0),
             "exclude": by_decision.get("exclude", 0),
             "maybe": by_decision.get("maybe", 0)}
    if counts.get("not_retrieved"):
        block["not_retrieved"] = counts["not_retrieved"]
    return block


def queue_member_progress(runtime, info, user: dict, *,
                          actor_db: Path) -> dict[str, dict] | None:
    """请求成员本人的三阶段队列口径读数（``/progress`` 与写回执共用）。

    仅团队任务适用；其他任务、或按键通道/角色/属主不可读时返回 ``None``，
    调用方沿用按成员库计数的既有读数（含它既有的失败面与 503 形状——属主
    解析等读取都在本函数的回退范围内，不新增端点外的首个失败点）。
    """
    from fastapi import HTTPException

    store = task_collaboration.shared_store_path(info.dir)
    try:
        if not runtime.is_team(info.task_id):
            return None
        domains = queue_stage_domains(runtime, info.task_id, user)
        if domains is None:
            return None
        screener, coder = work_roles(store, info.task_id, user["user_id"])
        owner = task_collaboration.get_owner(store, task_id=info.task_id)
        owner_db = (info.dir / f"{tasks.slugify_screener(owner['owner_username'])}.db"
                    if owner else None)
    except task_collaboration.CollaborationStoreCorruptError:
        raise
    except (HTTPException, RuntimeError, sqlite3.Error, OSError) as exc:
        logger.warning("queue-scoped member progress unavailable for task %s: %s",
                       info.task_id, exc)
        return None
    try:
        resolved = actor_db.resolve(strict=True)
        resolved.relative_to(info.dir)
    except (OSError, ValueError):
        return None
    with closing(_readonly_connection(resolved)) as conn:
        return queue_scoped_counts(conn, resolved, owner_db or resolved, domains,
                                   screener=screener, coder=coder)


def list_team_progress(
    task_id: str,
    authorized_usernames: Iterable[str],
    data_dir: str | Path = "data",
    *,
    owner_db: Path | None = None,
    collaboration_store: str | Path | None = None,
    arbitration_user_ids: dict[str, str | int] | None = None,
    queue_domains: dict[str, dict] | None = None,
) -> list[dict[str, object]]:
    """List counts and timestamps for caller-authorized task users.

    The caller must resolve these usernames from authenticated task membership.
    Missing participant databases are reported as zero progress and are never
    created.

    ``queue_domains``（团队任务）：:func:`queue_stage_domains` 给出的全队工作
    域。给定且 ``arbitration_user_ids``（username -> user id）可用时，各行的
    三段读数改按工作队列资格计数（:func:`queue_scoped_counts`：本人决定落在
    工作域内的篇数 + 该阶段工作角色），与 ``/progress``、写回执同一口径；
    缺省 ``None`` 或角色名册不可读时保持按成员库计数的既有读数。不传
    ``collaboration_store`` 的只读调用方（工作区总览）照样可用，行形状不变。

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
    # 全文记为未获取的报告同口径离开复筛的总数与已完成（属主库里的任务事实）。
    not_retrieved: set[str] = set()
    if owner_db is not None:
        from coscreen import review_corrections
        archived_keys = review_corrections.archived_report_keys_for(owner_db)
        if Path(owner_db).is_file():
            try:
                with closing(_readonly_connection(Path(owner_db))) as owner_conn:
                    not_retrieved = not_retrieved_keys_on(owner_conn)
            except sqlite3.Error as exc:
                logger.warning("retrieval records unreadable for task %s: %s", task_id, exc)
        # 待裁决同名核验组同样只在属主库裁决：成员库是目录副本，没有核验行。
        # 与归档键同一做法——按属主库读一次，属主行与成员行同口径排除；读
        # 失败与归档键同契约（ArchiveUnavailable，调用端点译 503）。
        if Path(owner_db).is_file():
            try:
                with closing(_readonly_connection(Path(owner_db))) as owner_conn:
                    archived_keys |= _pending_title_review_keys(owner_conn)
            except sqlite3.Error as exc:
                raise review_corrections.ArchiveUnavailable(
                    "pending title review keys unreadable: %s" % exc) from exc
    arbitration: dict[str, dict[str, dict]] = {}
    if collaboration_store is not None:
        from coscreen.arbitration_session import session_progress
        arbitration = session_progress(collaboration_store, task_id)
    # 团队任务队列口径：全队工作域已由调用方取得时，各成员按其当前工作角色在
    # 工作域上计数。角色名册不可读 → 整批回落到按成员库计数的既有读数。
    # 名册从调用方给的协作库读；没给（只读总览不附带仲裁汇总）则读任务目录
    # 下的协作库——arbitration_user_ids 只是成员的 username -> user id 映射。
    queue_roles: dict[str, tuple[bool, bool]] = {}
    if queue_domains is not None and arbitration_user_ids:
        roles_store = (Path(collaboration_store) if collaboration_store is not None
                       else task_collaboration.shared_store_path(task_dir))
        try:
            queue_roles = {
                username: work_roles(roles_store, task_id, int(user_id))
                for username, user_id in arbitration_user_ids.items()}
        except (task_collaboration.OwnerUnavailableError, sqlite3.Error, OSError) as exc:
            logger.warning("team work roles unavailable for task %s: %s", task_id, exc)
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
            if username in queue_roles:
                counts = queue_scoped_counts(conn, resolved, owner_db or resolved,
                                             queue_domains,
                                             screener=queue_roles[username][0],
                                             coder=queue_roles[username][1])
                stages = {row_stage: {"completed": counts[stage]["completed"],
                                      "total": counts[stage]["total"],
                                      "updated_at": counts[stage]["updated_at"]}
                          for row_stage, stage in (("stage1", "screen"),
                                                   ("stage2", "fulltext"),
                                                   ("coding", "coding"))}
            else:
                stages = {
                    "stage1": _screen_progress(conn, "decisions",
                                               exclude_keys=archived_keys),
                    "stage2": _screen_progress(conn, "stage2_decisions",
                                               exclude_keys=archived_keys | not_retrieved),
                    "coding": _coding_progress(conn, resolved, owner_db or resolved,
                                               exclude_keys=archived_keys),
                }
            row = {"username": username, **stages}
            if member_arbitration is not None:
                row["arbitration"] = member_arbitration
            result.append(row)
    return result
