"""Read aggregate progress for usernames already authorized by the caller."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable
from weakref import WeakValueDictionary

from coscreen import config, db as catalogue, runtime_switches, task_collaboration, tasks
from custom_backend import library_unreadable
from custom_backend.fulltext_retrieval import not_retrieved_keys, not_retrieved_keys_on

logger = logging.getLogger(__name__)


def _complete_coding_keys(actor_db: Path, owner_db: Path, queue: list[str]) -> set[str]:
    """``coding_evidence.complete_keys`` 会打开两间库（这个人的和属主的）。它读不出来时
    在异常上记一笔：团队进度据此分清是这个人的库坏了，还是属主库的那部分坏了。"""
    from coscreen.coding_evidence import complete_keys

    try:
        return complete_keys(actor_db, owner_db, queue)
    except sqlite3.DatabaseError as exc:
        exc.reads_two_libraries = True  # type: ignore[attr-defined]
        raise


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

    completed = len(_complete_coding_keys(actor_db, owner_db, queue))
    updated_at = conn.execute("SELECT MAX(updated_at) FROM coding_values").fetchone()[0]
    return {"completed": completed, "total": total, "updated_at": updated_at}


# ---------------------------------------------------------------------------
# 团队任务的队列资格口径（与工作队列/保存门同一按键通道）
# ---------------------------------------------------------------------------

#: 按队列资格计数的三个界面阶段。
_QUEUE_STAGES = ("screen", "fulltext", "coding")


@dataclass(frozen=True)
class _Domains:
    """一次算出来的全队工作域（都记成集合），连同算它时这个任务的流水和几样任务级的输入。"""

    domain: tuple[str, ...]               # 属主目录里此刻计入的文献，按目录序
    screen: frozenset[str]                # 初筛：成员现在可以处理的报告
    fulltext: frozenset[str]              # 复筛：成员现在可以处理的报告
    coding: frozenset[str]                # 编码：成员现在可以处理的报告
    completed: frozenset[str]             # 复筛：全队已完成的报告
    not_retrieved: frozenset[str]         # 复筛：全文未获取、不然会在工作域里的报告
    allowed: dict[str, frozenset[str]]    # 各阶段允许的来源（算它的时候的设置）
    done: int = 0                         # 算它（或上次更新它）时，这个任务已结束的写入次数
    outside: int = 0                      # 那时不在任何任务路径上的写入次数
    log: int = 0                          # 那时这个任务的写入流水的编号
    fingerprint: tuple | None = ()        # 算它时任务级的几样输入（见 _task_fingerprint）
    built: float = 0.0                    # 整个算出来那一刻（_now）；更新几条不改它

    def answer(self) -> dict[str, dict]:
        """与一次一次算出来的那份同形；每次给新的一份。"""
        return {
            "screen": {"keys": [key for key in self.domain if key in self.screen],
                       "completed": set()},
            "fulltext": {"keys": [key for key in self.domain if key in self.fulltext],
                         "completed": set(self.completed),
                         "not_retrieved": [key for key in self.domain
                                           if key in self.not_retrieved]},
            "coding": {"keys": [key for key in self.domain if key in self.coding],
                       "completed": set()},
        }


#: 记住的全队工作域 {任务: _Domains}。读写都在那个任务的锁里进行。
_DOMAINS: dict[str, _Domains] = {}
_DOMAINS_LIMIT = 32
#: 记住的结果有时限（coscreen.db._PROGRESS_REMEMBERED_FOR_SECONDS，和个人进度用的
#: 同一个），到时整个重算一遍。写入流水管得住本进程里的写入；管不住的是没经过它
#: 的改动（比如服务器开着的时候别的进程直接改了库），也管不住「只坏了后面某一页」
#: 的属主库：核对里读一行看不出来，那样的目录最迟到时由整个重算报错。


# Enter this gate before taking the task lock. Only progress readers queue for
# a full count. Do not retain a lock for every task ever opened.
_RECOUNTS = WeakValueDictionary()
_DOMAINS_GUARD = threading.Lock()


def _recount_lock(task_id):
    with _DOMAINS_GUARD:
        lock = _RECOUNTS.get(task_id)
        if lock is None:
            lock = threading.Lock()
            _RECOUNTS[task_id] = lock
        return lock


def _count_for_progress(runtime, info, task_id, user):
    from custom_backend import task_writes

    with _recount_lock(task_id):
        with runtime.lock(task_id):
            ctx = runtime.readonly_context(task_id, user)
            state = None
            if runtime_switches.TEAM_STATE_REMEMBERED:
                state = task_writes.state_of(task_id)
                remembered = _remembered_domains(runtime, info, task_id, user, ctx, state)
                if remembered is not None:
                    return remembered

        counted = _count_domains(runtime, info, task_id, user, ctx, state)
        if state is not None:
            with runtime.lock(task_id):
                # The receipt of a completed save can count its own change.
                # Never publish across a replacement log or an intervening
                # local or outside write.
                own = task_writes.current()
                if own is not None and own.task_id != task_id:
                    own = None
                others = state.active - {own.serial} if own else state.active
                # A save receipt has already applied its own vote. Other
                # readers cannot reuse it until outstanding writes finish:
                # _remembered_domains rechecks active writers and the log.
                receipt = own is not None and own.change and own.change[0]
                if (not others or receipt) and task_writes.state_of(task_id) == state:
                    _remember_domains(task_id, counted)
                    if own is not None and own.change:
                        task_writes.mark_applied(own)
        return counted.answer()


def _now() -> float:
    return time.monotonic()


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

    开关 ``TEAM_STATE_REMEMBERED`` 打开时，算出来的全队工作域记住（流水见
    ``custom_backend.task_writes``）：这个任务之后没有写入就直接再用；只有
    保存条目决定的写入时，只把这些条目重算一遍；别的写入之后整个重算。
    """
    from fastapi import HTTPException

    try:
        info = runtime.task_lookup(task_id)
        task_id = info.task_id
        if runtime_switches.TEAM_PROGRESS_UNLOCKED:
            return _count_for_progress(runtime, info, task_id, user)
        with runtime.lock(task_id):
            ctx = runtime.readonly_context(task_id, user)
            state = None
            if runtime_switches.TEAM_STATE_REMEMBERED:
                from custom_backend import task_writes

                state = task_writes.state_of(task_id)
                remembered = _remembered_domains(runtime, info, task_id, user, ctx, state)
                if remembered is not None:
                    return remembered
            counted = _count_domains(runtime, info, task_id, user, ctx, state)
            if state is not None:
                _remember_domains(task_id, counted)
                own = task_writes.current()
                if own is not None and own.task_id == task_id and own.change:
                    task_writes.mark_applied(own)    # 刚才算的这一遍已经含它
            return counted.answer()
    except task_collaboration.CollaborationStoreCorruptError:
        raise  # 永久损坏交全局处理器（desktop 409 修库指引 / server 503）
    except (HTTPException, sqlite3.Error, OSError, RuntimeError) as exc:
        logger.warning("queue-scoped progress unavailable for task %s: %s", task_id, exc)
        return None


def _cleared(view, keys) -> frozenset[str]:
    return frozenset(key for key in keys
                     if key not in view.issues and key in view.chain
                     and view.chain[key].cleared is True)


def _archived_keys(runtime, ctx) -> set[str]:
    """属主库里已归档的报告。读不了就是读不了：照整个重算时一样报错，不当作没有归档。"""
    from coscreen import review_corrections as corrections

    try:
        return corrections.archived_report_keys_for(ctx.owner_db)
    except corrections.ArchiveUnavailable as exc:
        raise runtime._screener_library_503() from exc


def _unacquired_keys(ctx, domain) -> set[str]:
    """属主库里记为全文未获取的报告，只看 ``domain`` 里的。

    与 :func:`not_retrieved_keys` 给键的说法是同一份记录（未获取的通常只有几条，
    整份读出来再取交集，比把上万个键分批传进去便宜）；键也照它那样按文本比。
    读不了照旧报错。
    """
    if not domain or not ctx.owner_db.is_file():
        return set()
    return not_retrieved_keys(ctx.owner_db) & frozenset(str(key) for key in domain)


def _count_domains(runtime, info, task_id: str, user: dict, ctx, state=None) -> _Domains:
    """把全队工作域整个算一遍。``state`` 是开始算之前这个任务的流水（记住结果时才给）。"""
    from coscreen import review_workflow as workflow_store
    from coscreen.team_flow_types import TeamOperation
    from coscreen.team_history_guard import adjudicated_history_keys_on
    from custom_backend.team_keyed_reads import protected_keyed_read_scope
    from custom_backend.team_screening_runtime import (
        team_chain_view,
        team_stage_view,
    )

    archived = _archived_keys(runtime, ctx)
    domain = tuple(
        str(row["zotero_key"]) for row in runtime.article_rows(ctx.owner_db, compact=True)
        if row.get("is_duplicate_of") is None
        and str(row["zotero_key"]) not in archived)
    settings, sources = workflow_store.settings_and_sources(ctx.owner_db)
    allowed = {stage: frozenset(runtime._allowed_source_ids(settings["stages"][stage], sources))
               for stage in _QUEUE_STAGES}
    # 全文记为未获取的报告没有全文可判：同时离开复筛的工作域与已完成集
    # （总数与已完成一起缩小，不出现「剩余 N 而队列为空」），另记一份供
    # 界面显示「未获取 N」。这份记录每次读取都现读，改了下一次读取就重算。
    unacquired = _unacquired_keys(ctx, domain)
    counted = _Domains(
        domain=domain, screen=frozenset(), fulltext=frozenset(), coding=frozenset(),
        completed=frozenset(), not_retrieved=frozenset(), allowed=allowed,
        done=state.done if state is not None else 0,
        outside=state.outside if state is not None else 0,
        log=state.log if state is not None else 0,
        fingerprint=(_task_fingerprint(info, task_id, ctx, archived, unacquired)
                     if state is not None else ()),
        built=_now())
    if not domain:
        return counted
    operation = TeamOperation(name="work_items_read", stage="fulltext")
    read_scope = protected_keyed_read_scope
    if runtime_switches.TEAM_PROGRESS_UNLOCKED:
        from custom_backend.team_keyed_reads import progress_read_scope
        read_scope = progress_read_scope
    with read_scope(runtime, info, dict(user), operation=operation, item_keys=domain) as scope:
        canonical = set(scope.canonical_keys())
        fulltext_chain = team_chain_view(scope, "stage2", item_keys=domain)
        coding_chain = team_chain_view(scope, "coding", item_keys=domain)
        stage2_view = team_stage_view(scope, "stage2", item_keys=domain)
        completed = (set(stage2_view.completion)
                     | set(adjudicated_history_keys_on(
                         scope.collab_connection(), task_id=task_id,
                         stage="fulltext")))

    fulltext_cleared = _cleared(fulltext_chain, domain)
    links = workflow_store.source_links(ctx.owner_db)

    def within_policy(stage: str, keys) -> frozenset[str]:
        return frozenset(
            key for key in keys
            if set(links.get(key) or {workflow_store.UNASSIGNED}) & allowed[stage])

    return replace(
        counted,
        screen=within_policy("screen", (key for key in domain if key in canonical)),
        fulltext=within_policy("fulltext",
                               (key for key in fulltext_cleared if key not in unacquired)),
        completed=frozenset(key for key in completed if key not in unacquired),
        not_retrieved=within_policy(
            "fulltext", (key for key in fulltext_cleared if key in unacquired)),
        coding=within_policy("coding", _cleared(coding_chain, domain)),
    )


def _task_fingerprint(info, task_id: str, ctx, archived: set[str], unacquired: set[str]) -> tuple | None:
    """任务级的几样输入：工作流设置、来源的启用情况、文献目录版本、库的结构版本、
    未结的标题复核、名册，再加属主库里已归档的报告、全文记为未获取的报告。

    保存一个条目的决定不会动它们（动它们的是别的写请求）。只更新被改的条目
    之前先对一次，对不上就整个重算。归档和未获取这两份每次都现读（调用方读好
    传进来）：读不了就照整个重算时一样报错，不拿记住的结果顶替；被人绕过产品
    改了，下一次读取就重算。

    返回 None 表示「这个库的文献目录不能靠版本号记住」：目录表读不了，或者抬
    目录版本的三个触发器没有都装在文献表上（被换成不抬版本的空触发器也算）。
    这样的库每次都整个重算，由重算去报它原来的错、读到此刻真实的文献。
    """
    from coscreen import review_workflow as workflow_store

    settings: tuple = ()
    sources: tuple = ()
    reviews: tuple = ()
    if ctx.owner_db.is_file():
        with closing(workflow_store.connect(ctx.owner_db, read_only=True)) as conn:
            # 文献目录每次看一眼（表在、列在、第一行读得动），和个人进度用同一条语句。
            # 看不了不在这里报错：交给整个重算，报它原来的错。
            try:
                conn.execute(catalogue._ARTICLE_READABLE_ON).fetchall()
                structure = catalogue._structure_version_on(conn)
            except sqlite3.Error:
                return None
            # 目录版本只在抬它的三个触发器都装在文献表上时作数（判据和个人进度、建库自检
            # 是同一个）：触发器不在的库，文献被绕过产品增删改，版本不会动，记住的
            # 工作域就对不上真实的文献。
            if catalogue._catalogue_revision_on(conn) is None:
                return None
            if workflow_store.has_table(conn, "workflow_state"):
                row = conn.execute("SELECT * FROM workflow_state WHERE singleton=1").fetchone()
                if row is not None:
                    names = set(row.keys())
                    # 结构版本也对一遍：目录触发器被删掉的那段时间里文献被人绕过产品改过，
                    # 之后触发器又装了回来，目录版本没有动，结构版本动了。
                    settings = (row["version"] if "version" in names else None,
                                row["catalog_revision"] if "catalog_revision" in names else None,
                                structure)
            if workflow_store.has_table(conn, "workflow_sources"):
                sources = tuple(tuple(row) for row in conn.execute(
                    "SELECT id, active FROM workflow_sources ORDER BY created_at,id"))
            if (workflow_store.has_table(conn, "title_duplicate_members")
                    and workflow_store.has_table(conn, "title_duplicate_reviews")):
                reviews = tuple(sorted(
                    f"{row[0]}\x00{row[1]}" for row in conn.execute(
                        "SELECT m.review_id, m.zotero_key FROM title_duplicate_members m "
                        "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
                        "WHERE m.imported_in_batch=1 AND r.status IN ('pending','undecided')")))
    roster = task_collaboration.active_screening_roster(
        task_collaboration.shared_store_path(info.dir), task_id=task_id) or []
    return (settings, sources, reviews, tuple(sorted(
        (entry.get("user_id"), str(entry.get("role")),
         bool(entry.get("required_screener")), bool(entry.get("conflict")))
        for entry in roster)), frozenset(archived), frozenset(unacquired))


def _remember_domains(task_id: str, counted: _Domains) -> None:
    """把算好的全队工作域连同它带的流水记下来。"""
    with _DOMAINS_GUARD:
        if task_id not in _DOMAINS and len(_DOMAINS) >= _DOMAINS_LIMIT:
            del _DOMAINS[next(iter(_DOMAINS))]       # 记得最久的先忘，用到时再算一遍
        _DOMAINS[task_id] = counted


def _remembered_domains(runtime, info, task_id: str, user: dict, ctx, state) -> dict[str, dict] | None:
    """记住的全队工作域：能用就给一份；只差几次保存就更新；该整个重算时返回 None。"""
    from custom_backend import task_writes

    remembered = _DOMAINS.get(task_id)
    if (remembered is None or state.log != remembered.log
            or state.outside != remembered.outside):
        return None
    if _now() - remembered.built > catalogue._PROGRESS_REMEMBERED_FOR_SECONDS:
        return None    # 记得太久了：没经过流水的改动也该被看到，整个重算一遍
    own = task_writes.current()
    own_here = own is not None and own.task_id == task_id and not own.untouched
    if own_here and (own.change is None or not own.change[0]):
        return None        # 这次请求写了什么说不清，或者还没保存过条目
    writing = set(state.active)
    if own is not None and own.task_id == task_id:
        writing.discard(own.serial)
    if writing:
        return None        # 还有别的写入在进行：说不清它写完了没有
    changes: list[tuple[str, str]] = []
    if state.done > remembered.done:
        if remembered.done + 1 < state.kept_from:
            return None    # 中间的记录已经不在了
        for item in state.finished:
            if item.index <= remembered.done or item.applied:
                continue
            if item.change is None or not item.change[0]:
                return None        # 不是一次保存：整个重算
            changes.append(item.change)
    if own_here and not own.applied:
        changes.append(own.change)
    # 任务级的几样输入每次都对一遍（几个小查询）：文献目录、标题复核、设置、
    # 来源、名册、归档的报告、未获取的报告里任何一样变了，就算不出自写请求
    # 也重算。归档和未获取的报告是必须读到的东西：读不了就报错，不给记住的
    # 结果。文献目录的版本靠不住的库（读不了、触发器没有都装在文献表上）没有
    # 可对的核对值：每次都整个重算。
    fingerprint = _task_fingerprint(info, task_id, ctx, _archived_keys(runtime, ctx),
                                    _unacquired_keys(ctx, remembered.domain))
    if fingerprint is None or fingerprint != remembered.fingerprint:
        return None
    if not changes:
        return remembered.answer()
    try:
        updated = _updated_domains(runtime, info, task_id, user, ctx, remembered, changes)
    except Exception as exc:  # noqa: BLE001 —— 更新不了就整个重算；重算也失败照旧报错
        logger.warning("remembered team state cannot be updated for task %s: %r", task_id, exc)
        return None
    updated = replace(updated, done=state.done, outside=state.outside)
    _remember_domains(task_id, updated)
    if own_here:
        task_writes.mark_applied(own)
    return updated.answer()


def _updated_domains(runtime, info, task_id: str, user: dict, ctx,
                     remembered: _Domains, changes: list[tuple[str, str]]) -> _Domains:
    """这些保存各改了一个条目：只把这些条目重算一遍，其余照记住的。"""
    from coscreen import review_workflow as workflow_store
    from coscreen.team_flow_types import TeamOperation
    from coscreen.team_history_guard import adjudicated_history_keys_on
    from custom_backend.team_keyed_reads import protected_keyed_read_scope
    from custom_backend.team_screening_runtime import (
        team_chain_view,
        team_stage_view,
    )

    keys = tuple(key for key in dict.fromkeys(key for _stage, key in changes)
                 if key in remembered.domain)
    if not keys:
        return remembered
    operation = TeamOperation(name="work_items_read", stage="fulltext")
    with protected_keyed_read_scope(runtime, info, dict(user),
                                    operation=operation, item_keys=keys) as scope:
        fulltext_chain = team_chain_view(scope, "stage2", item_keys=keys)
        coding_chain = team_chain_view(scope, "coding", item_keys=keys)
        stage2_view = team_stage_view(scope, "stage2", item_keys=keys)
        completed = (set(stage2_view.completion)
                     | set(adjudicated_history_keys_on(
                         scope.collab_connection(), task_id=task_id,
                         stage="fulltext")))
    unacquired = (not_retrieved_keys(ctx.owner_db, keys)
                  if ctx.owner_db.is_file() else set())
    links = workflow_store.source_links_for_keys(ctx.owner_db, keys)

    def in_policy(stage: str, key: str) -> bool:
        return bool(set(links.get(key) or {workflow_store.UNASSIGNED})
                    & remembered.allowed[stage])

    fulltext_cleared = _cleared(fulltext_chain, keys)
    coding_cleared = _cleared(coding_chain, keys)
    fulltext, not_retrieved, completed_now, coding = (
        set(remembered.fulltext), set(remembered.not_retrieved),
        set(remembered.completed), set(remembered.coding))
    for key in keys:
        reaches_fulltext = key in fulltext_cleared and in_policy("fulltext", key)
        fulltext.discard(key)
        not_retrieved.discard(key)
        completed_now.discard(key)
        coding.discard(key)
        if reaches_fulltext:
            (not_retrieved if key in unacquired else fulltext).add(key)
        if key in completed and key not in unacquired:
            completed_now.add(key)
        if key in coding_cleared and in_policy("coding", key):
            coding.add(key)
    return replace(remembered, fulltext=frozenset(fulltext),
                   not_retrieved=frozenset(not_retrieved),
                   completed=frozenset(completed_now), coding=frozenset(coding))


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
        coded = len(_complete_coding_keys(actor_db, owner_db, queue))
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
    arbitration_in_workflow: bool = False,
    answer_unreadable: bool = False,
) -> list[dict[str, object]]:
    """List counts and timestamps for caller-authorized task users.

    The caller must resolve these usernames from authenticated task membership.
    Missing participant databases are reported as zero progress and are never
    created.

    With switch ``UNREADABLE_LIBRARIES_ANSWERED`` on and ``answer_unreadable``
    given (the caller says this is a team task), a participant whose library
    file exists but cannot be read (not a database, damaged, tables missing, an
    empty file) gets that same zero-progress row instead of failing the whole
    answer, and rows for missing or unreadable files carry
    ``"library_state": "file_missing" | "file_unreadable"``. Readable
    participants are counted as before. Locked or unrecognised read errors still
    propagate. Without it, or with the switch off, no row has a
    ``library_state`` key.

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

    ``arbitration_in_workflow`` (a team task whose arbitration takes effect in
    the team workflow): with the list-data switch on, each arbitration stage
    also carries ``"not_in_effect"`` — how many of the arbitrator's archived
    decisions have no effective seal of the same conclusion in the workflow yet
    (the count the arbitration page's footer shows; decisions that are not
    archived yet are not counted). Left out (default) or switched off, the rows
    stay on the contract above.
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
                # 读不了就是读不了（和个人进度 /progress 一样）：不把「读不到」当成
                # 「没有」，照归档键的契约交给调用端点译成 503。
                raise review_corrections.ArchiveUnavailable(
                    "retrieval records unreadable: %s" % exc) from exc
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
        from coscreen import arbitration_session as session
        arbitration = session.session_progress(collaboration_store, task_id,
                                               in_workflow=arbitration_in_workflow)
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
    # 开关 ``UNREADABLE_LIBRARIES_ANSWERED``：团队任务里库文件读不出来的成员也照常回答
    # （零进度 + 标记）。个人任务不带这个标记，和原来一样。
    answered = answer_unreadable and library_unreadable.switched_on()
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
            if (member_arbitration is not None and arbitration_in_workflow
                    and session.list_detail_on()):
                # An arbitrator without a session yet gets the count on the zero object too.
                for stage in member_arbitration.values():
                    stage.setdefault("not_in_effect", 0)
        slug = tasks.slugify_screener(username)
        path = task_dir / f"{slug}.db"
        zero = {
            "username": username,
            "stage1": {"completed": 0, "total": 0, "updated_at": None},
            "stage2": {"completed": 0, "total": 0, "updated_at": None},
            "coding": {"completed": 0, "total": 0, "updated_at": None},
        }
        if member_arbitration is not None:
            zero["arbitration"] = member_arbitration
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(task_dir)
        except FileNotFoundError:
            # 文件不在了：零进度，和以前一样；开关打开时多一个标记。
            if answered:
                zero["library_state"] = library_unreadable.FILE_MISSING
            result.append(zero)
            continue
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("participant database path is unavailable") from exc
        if not resolved.is_file():
            raise ValueError("participant database path is unavailable")
        if resolved.parent != task_dir or resolved.name != path.name:
            raise ValueError("participant database path is unavailable")
        # 文件在、读不出来（不是数据库、损坏、缺表、空文件）：同样零进度并标记，
        # 不拖垮整个回答。只认「文件本身坏了」；被占用和认不出的照旧往上抛。
        unreadable = False
        try:
            with closing(_readonly_connection(resolved)) as conn:
                unreadable = answered and library_unreadable.unreadable_on(conn)
                if not unreadable:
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
        except sqlite3.DatabaseError as exc:
            # 编码那一处会同时读这个人的库和属主库：先看这个人的文件是不是真的读不出来。
            unreadable = answered and library_unreadable.damaged(exc) and (
                not getattr(exc, "reads_two_libraries", False)
                or library_unreadable.unreadable_file(resolved))
            if not unreadable:
                raise
        if unreadable:
            zero["library_state"] = library_unreadable.FILE_UNREADABLE
            result.append(zero)
            continue
        row = {"username": username, **stages}
        if member_arbitration is not None:
            row["arbitration"] = member_arbitration
        result.append(row)
    return result
