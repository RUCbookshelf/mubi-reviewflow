"""文献目录里只跟目录有关的那一部分，按目录版本记住；打开任务、看列表、保存后刷新计数不再随文献库变慢。

原来每次请求都把属主库里全部文献的紧凑行读出来，去掉重复的、已归档的、标题复核未结的，
再读整张来源关联表，再逐个来源数全库算出来源清单。文献到了几万、十万条，这几样每样要
几百毫秒到一秒多，而且一次请求里要做好几遍（工作队列两三遍，工作区概览七八遍）。

这几样只跟文献目录有关，谁来看都一样，只在文献目录变了之后才会变。现在每个文献库记住
最近算好的那一版：

- **记住的是什么**：不是重复、没归档、标题复核没拦住的文献的紧凑行（按导入顺序）、每条
  文献的来源、带计数的来源清单。**不记任何人的决定**：决定每次请求从决定表读，只读文献
  键和结论两列。
- **靠什么核对**：用之前在一个只读事务里读出这个库此刻的「版本」，和记住的那一版比，
  对不上就重算。版本是：库文件的编号、文献目录版本和库的结构版本（抬目录版本的触发器
  没有都装在文献表上的库，目录版本靠不住，这样的库不记）、标题复核未结而拦住的文献、
  已归档的报告、来源清单和来源明细的原始行、阶段设置、来源关联按来源的条数与总行数、
  来源原始记录的条数。所以外部工具直接改了库文件（把一条文献标成重复、改标题复核的
  状态、改复核成员的标记、归档或取消归档、增删来源关联），下一次请求就读到新数据。
  看不出来的是「原地改一条来源原始记录」「两条文献互换来源、条数不变」这两种：靠下面
  两条兜住。
- **本进程写过了**：照 ``custom_backend.task_writes`` 的流水。这个任务上只要有过一次不是
  「保存了一个条目的决定」的写入（导入、改设置、归档……），整个重算；保存条目的决定
  不改文献目录，记住的照旧可用；别的写入还在进行时不用记住的；不在任何任务路径上的
  写入让所有任务的重算。
- **不放太久**：记住的结果最长用 10 分钟（和个人进度、团队工作域是同一个时限），到时
  重算一遍。
- **内存有上限**：每个文献库只留最新的一版；记的库的个数、记的文献行总数都有上限，
  超了先忘掉最久没用过的。
- **不占文件**：核对和重算各用自己的只读连接，用完就关，不留打开的连接。任务删掉了、
  挪走了，给它记的丢掉（:func:`forget_folder`）；库文件不在了，下一次用到时丢掉。
- 请求线程和后台线程（排序、导入）会同时读：表有一把锁；记下的东西发出去之后不再改。

同一个只读请求里，一次请求只核对一次：核对过的那一版记在这次请求的上下文上，之后再要
就不再读库，除非写入流水动了。带着写入的请求（写请求、后台写入段）每次都重新核对，
自己刚写进去的东西下一次读就看得到。

开关 ``ARTICLE_DOMAIN_REMEMBERED``（``coscreen.runtime_switches``）关掉时没人调用这里，
照原来的做法每次读。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

from coscreen import db as db_mod
from coscreen import review_workflow as store
from custom_backend import task_writes

#: 最多记住多少个文献库；超了先忘掉最久没用过的那一个。
_KEPT = 8
#: 记住的紧凑行总数不超过这个数（一行连题目、作者、期刊大约几百字节）。超了先忘掉最久
#: 没用过的库；单独一个库就超了的，不记，每次照原来的做法读。
_ROWS_LIMIT = 300_000
#: 记住的结果最多用这么久，到时重算一遍：和个人进度、团队工作域是同一个时限。
_REMEMBERED_FOR_SECONDS = db_mod._PROGRESS_REMEMBERED_FOR_SECONDS

#: 标题复核未结、把文献拦在队列之外的那几条（和工作队列用的是同一条语句）。
_OPEN_REVIEW_BLOCKED = (
    "SELECT m.zotero_key FROM title_duplicate_members m "
    "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
    "WHERE m.imported_in_batch=1 AND r.status IN ('pending','undecided')")
_ARCHIVED = "SELECT report_id FROM review_correction_report_archive"
_SOURCE_HEADS = "SELECT id,name,active,created_at FROM workflow_sources ORDER BY created_at,id"
_SOURCE_DETAILS = "SELECT * FROM workflow_source_details ORDER BY source_id"
_STAGE_POLICY = "SELECT stages_json FROM workflow_state WHERE singleton=1"
_LINKS_PER_SOURCE = "SELECT source_id,COUNT(*) FROM workflow_article_sources GROUP BY source_id"
_LINKS_SHAPE = "SELECT COUNT(*),COALESCE(MAX(rowid),0) FROM workflow_article_sources"
_RECORDS_SHAPE = "SELECT COUNT(*),COALESCE(MAX(rowid),0) FROM workflow_source_records"

_LOCK = threading.Lock()
_DOMAINS: OrderedDict[str, "Domain"] = OrderedDict()


class Domain:
    """一个文献库在一版目录下的那部分。

    发出去之后除了 ``done`` 都不再改。``rows`` 里的行、``links``、``sources`` 是共用的，
    用的人只读。
    """

    __slots__ = ("rows", "links", "sources", "stamp", "log", "outside", "done", "built")

    def __init__(self, rows, links, sources, stamp) -> None:
        self.rows = rows                  # tuple[dict, ...]：紧凑行，按导入顺序
        self.links = links                # dict[str, frozenset[str]]：文献键 → 来源编号
        self.sources = sources            # tuple[dict, ...]：带计数的来源清单
        self.stamp = stamp                # 它是哪一版
        self.log = 0                      # 记下它（或上次核对它）时这个任务的写入流水
        self.outside = 0
        self.done = 0
        self.built = time.monotonic()

    def row_list(self) -> list[dict]:
        """紧凑行的一份列表：调用方怎么用这份列表都不影响记住的那份。"""
        return list(self.rows)


def _library_key(db: os.PathLike | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(db)))


def _tables(conn: sqlite3.Connection) -> frozenset[str]:
    return frozenset(row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))


def _stamp(db: Path) -> tuple | None:
    """这个库此刻的版本。库文件不在、目录版本靠不住、读不出来时返回 None（调用方照原来的做法读）。"""
    if not db.is_file():
        return None
    try:
        status = os.stat(db)
        with closing(store.connect(db, read_only=True)) as conn, conn:
            conn.execute("BEGIN")
            catalogue = db_mod.catalogue_stamp_on(conn)
            if catalogue is None:
                return None
            tables = _tables(conn)
            blocked = (frozenset(row[0] for row in conn.execute(_OPEN_REVIEW_BLOCKED))
                       if "title_duplicate_members" in tables else frozenset())
            archived = (frozenset(row[0] for row in conn.execute(_ARCHIVED))
                        if "review_correction_report_archive" in tables else frozenset())
            if "workflow_sources" not in tables:
                sources = None
            else:
                sources = (
                    tuple(tuple(row) for row in conn.execute(_SOURCE_HEADS)),
                    tuple(tuple(row) for row in conn.execute(_SOURCE_DETAILS))
                    if "workflow_source_details" in tables else (),
                    conn.execute(_STAGE_POLICY).fetchone()[0],
                    (tuple(tuple(row) for row in conn.execute(_LINKS_PER_SOURCE)),
                     tuple(conn.execute(_LINKS_SHAPE).fetchone()))
                    if "workflow_article_sources" in tables else None,
                    tuple(conn.execute(_RECORDS_SHAPE).fetchone())
                    if "workflow_source_records" in tables else None)
            return (status.st_dev, status.st_ino), catalogue, blocked, archived, sources
    except (OSError, sqlite3.Error, TypeError, ValueError, IndexError):
        return None


def _frozen_links(links: dict[str, set[str]]) -> dict[str, frozenset[str]]:
    """来源关联换成改不了的样子；来源相同的多条文献共用同一个集合对象。"""
    result: dict[str, frozenset[str]] = {}
    shared: dict[tuple, frozenset[str]] = {}
    for key, value in links.items():
        mark = tuple(sorted(value))
        result[key] = shared.setdefault(mark, frozenset(mark))
    return result


def _usable(domain: Domain, state: task_writes.WriteState, own, task_id: str) -> bool:
    """写入流水看下来，记住的这一版还能不能用。"""
    if domain.log != state.log or domain.outside != state.outside or domain.done > state.done:
        return False
    if time.monotonic() - domain.built > _REMEMBERED_FOR_SECONDS:
        return False
    active = set(state.active)
    if own is not None and own.task_id == task_id:
        active.discard(own.serial)
    if active:
        return False        # 还有别的写入在进行：说不清它写完了没有
    if state.done > domain.done:
        if domain.done + 1 < state.kept_from:
            return False    # 中间的记录已经不在了
        for item in state.finished:
            if item.index > domain.done and not item.member_library and (item.change is None or not item.change[0]):
                return False        # 不是一次「保存了一个条目的决定」：整个重算（只写了成员库的不算）
    return True


def _remember_holder(holder, domain: Domain) -> None:
    if holder is None:
        return
    try:
        holder._article_catalog = domain
    except AttributeError:
        pass        # 这种上下文不带记东西的地方：那这一次请求里多核对几次


def catalog(owner_db: Path, task_id: str, build, holder=None) -> Domain | None:
    """属主库 ``owner_db`` 里只跟文献目录有关的那一部分：记住的能用就给记住的，不能就重算。

    ``build`` 是原来的读法，返回 ``(紧凑行, 来源关联, 来源清单)``，读不了时照原来那样报错。
    这个库的目录版本靠不住时返回 None，调用方照原来的做法自己读。
    """
    key = _library_key(owner_db)
    if not owner_db.is_file():
        forget(key)
        return None
    own = task_writes.current()
    writing = own is not None and own.task_id == task_id
    state = task_writes.state_of(task_id)
    with _LOCK:
        found = _DOMAINS.get(key)
        if found is not None:
            if _usable(found, state, own, task_id):
                _DOMAINS.move_to_end(key)
            else:
                del _DOMAINS[key]
                found = None
    if (found is not None and not writing
            and getattr(holder, "_article_catalog", None) is found):
        return found        # 这次请求里刚核对过，流水也没有不让用的变化
    stamp = _stamp(owner_db)
    if stamp is None:
        forget(key)
        return None
    if found is not None and found.stamp == stamp:
        with _LOCK:
            if _DOMAINS.get(key) is found:
                found.done = state.done      # 中间只有保存条目的决定：流水往前走到这里
        _remember_holder(holder, found)
        return found
    rows, links, sources = build()
    fresh = Domain(tuple(rows), _frozen_links(links), tuple(sources), stamp)
    if _stamp(owner_db) != stamp:
        return fresh        # 读的过程中库变了：这一份只给这一次用，不记
    fresh.log, fresh.outside, fresh.done = state.log, state.outside, state.done
    with _LOCK:
        _DOMAINS.pop(key, None)                  # 一个库只留最新的一版
        held = sum(len(domain.rows) for domain in _DOMAINS.values())
        while _DOMAINS and (len(_DOMAINS) >= _KEPT or held + len(fresh.rows) > _ROWS_LIMIT):
            held -= len(_DOMAINS.popitem(last=False)[1].rows)
        if len(fresh.rows) > _ROWS_LIMIT:
            return fresh        # 太大的库不记
        _DOMAINS[key] = fresh
    _remember_holder(holder, fresh)
    return fresh


def forget(key: str) -> None:
    """这个库不记了（库文件已经不在了）。"""
    with _LOCK:
        _DOMAINS.pop(key, None)


def forget_folder(folder: os.PathLike | str) -> int:
    """任务目录挪走了（删除任务、彻底删除）：给它记的文献目录都不要了。返回丢掉了几份。"""
    prefix = _library_key(folder) + os.sep
    with _LOCK:
        gone = [key for key in _DOMAINS if key.startswith(prefix)]
        for key in gone:
            del _DOMAINS[key]
    return len(gone)


def remembered() -> list[str]:
    """现在记着哪些文献库（测试看内存上限用）。"""
    with _LOCK:
        return list(_DOMAINS)
