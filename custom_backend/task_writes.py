"""本进程里“什么写了任务的数据”的流水：让按写入失效的记住结果知道该不该重算。

有些结果算起来要读遍任务里的各个库（比如团队任务的全队工作域），但只在有人
写了任务数据之后才会变。把它们记住、写过了再重算，保存就不必每次重算。

判断“写过了”不靠库文件的修改时间（预写日志在连接关闭、检查点时都会变，
读请求也会让它变），也不在库文件上留打开的连接（Windows 下被打开的文件不能
删除、改名，删除任务和从回收站恢复会失败）。产品里的写入只发生在两类地方，
各记一笔：

- **写请求**（POST/PUT/PATCH/DELETE）：请求进入时中间件开始记一笔，请求结束时
  流水前进一格。保存一个条目的决定的那类请求另外记下“改的是哪个阶段、哪个
  条目”，这样记住的结果可以只更新这一条，不必整个重算；只写了成员库的那类
  另外记一笔（:func:`note_member_library`），只看属主库的结果不必重算；
- **请求和后台任务里顺带做的写入**（比如打开裁决页时补签归档的条目）：做之前
  用 :func:`writing` 声明一段，这一段里调用的产品函数写进任务库的东西都算
  这一段的。

不在任何任务路径上的写请求（新建任务、从回收站恢复、导入任务包等）让所有任务
的记住结果作废。

流水只在内存里，进程重启从零开始；不打开、不占用任何文件。
"""
from __future__ import annotations

import threading
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import count

#: 每个任务最多留下多少条已结束的记录；记得比它还旧的结果只好重算一遍。
KEPT = 256

#: 最多记住多少个任务的流水；超了先忘掉没有写入在进行的。
_TASKS_LIMIT = 512

#: 一次写入里改了不止一个条目：说不清改了哪些。
UNKNOWN = ("", "")


@dataclass
class _Span:
    """一次写入：一个写请求，或者后台任务声明的一段。"""

    serial: int
    task_id: str | None = None     # 还没绑到任务上时为 None
    outside: bool = False          # 走到了处理代码，却不在任何任务路径上
    change: tuple[str, str] | None = None     # (阶段, 条目)：保存了一个条目的决定
    unknown: bool = False          # 写了任务数据，但说不清改了哪些条目
    untouched: bool = False        # 看着是写请求，其实什么也没写（比如重放已有的回执）
    applied: bool = False          # 这一次保存已经算进记住的结果里
    member_library: bool = False   # 只写了成员的库：属主库里的东西没动


@dataclass(frozen=True)
class _Finished:
    index: int                     # 它结束时流水走到的一格
    change: tuple[str, str] | None
    applied: bool
    member_library: bool = False


class _TaskLog:
    def __init__(self) -> None:
        self.done = 0                        # 已结束的写入次数
        self.active: dict[int, _Span] = {}   # 正在进行的写入
        self.finished: deque[_Finished] = deque(maxlen=KEPT)
        self.kept_from = 1                   # 从第几格起的记录还在
        self.identity = next(_NEXT)          # 任务太多时这份流水会被忘掉，重建的是另一份


@dataclass(frozen=True)
class WriteState:
    """某个任务的流水在这一刻的样子。"""

    outside: int                       # 不在任何任务路径上的写入次数（所有任务共用）
    done: int                          # 已结束的写入次数
    active: frozenset[int]             # 正在进行的写入
    finished: tuple[_Finished, ...]    # 还留着的已结束记录，按先后
    kept_from: int                     # 比它更早的记录已经不在了
    log: int                           # 这份流水的编号；被忘掉重建之后是另一个编号


_LOCK = threading.Lock()
_TASKS: dict[str, _TaskLog] = {}
_OUTSIDE = 0
_NEXT = count(1)

#: 当前所在的这一段写入（写请求，或后台任务声明的一段）；不在任何一段里时为 None。
_CURRENT: ContextVar[_Span | None] = ContextVar("task_write", default=None)


def _log_of(task_id: str) -> _TaskLog:
    log = _TASKS.get(task_id)
    if log is None:
        if len(_TASKS) >= _TASKS_LIMIT:
            # 任务太多时先忘掉一个没有写入在进行的；它的记住结果对不上流水会重算。
            idle = next((key for key, other in _TASKS.items() if not other.active), None)
            if idle is not None:
                del _TASKS[idle]
        log = _TaskLog()
        _TASKS[task_id] = log
    return log


def _finish(span: _Span) -> None:
    """一次写入结束：绑在任务上的记进那个任务的流水，其余让所有结果作废。"""
    global _OUTSIDE
    with _LOCK:
        if span.task_id is None:
            if span.outside:
                _OUTSIDE += 1
            return
        log = _log_of(span.task_id)
        log.active.pop(span.serial, None)
        if span.untouched and not span.unknown and span.change is None:
            return      # 记了「什么也没写」，之后也没有再记下写过什么
        log.done += 1
        full = len(log.finished) == KEPT
        log.finished.append(_Finished(log.done, span.change, span.applied, span.member_library))
        if full:
            log.kept_from = log.finished[0].index


def begin() -> _Span:
    """一个写请求开始（中间件调用）。"""
    return _Span(serial=next(_NEXT))


def hold(span: _Span):
    """让这一段里跑的产品代码能找到它（:func:`note_saved` 用）。返回值交给 :func:`release`。"""
    return _CURRENT.set(span)


def release(token) -> None:
    _CURRENT.reset(token)


def bind(span: _Span, task_id: str) -> None:
    """这个写请求是针对某个任务的：从现在起算作那个任务的一次写入。"""
    with _LOCK:
        span.task_id = task_id
        _log_of(task_id).active[span.serial] = span


def outside(span: _Span) -> None:
    """这个写请求走到了处理代码，却不在任何任务路径上。"""
    span.outside = True


def end(span: _Span) -> None:
    """一个写请求结束（中间件调用，成功失败都算）。"""
    _finish(span)


@contextmanager
def writing(task_id: str | None = None):
    """后台任务声明一段写入：这一段里写进 ``task_id`` 的东西都算这一次。

    不给 ``task_id`` 表示说不清写的是哪个任务，段结束后所有任务的结果作废。
    段里调用的产品函数保存了条目的决定时（:func:`note_saved`），同样记下。
    """
    span = _Span(serial=next(_NEXT), task_id=task_id)
    if task_id is None:
        span.outside = True
    else:
        with _LOCK:
            _log_of(task_id).active[span.serial] = span
    token = _CURRENT.set(span)
    try:
        yield span
    finally:
        _CURRENT.reset(token)
        _finish(span)


def current() -> _Span | None:
    """当前所在的这一段写入；不在写请求、也不在声明的段里时为 None。"""
    return _CURRENT.get()


def note_saved(stage: str, key: str) -> None:
    """当前这一段写入保存了条目 ``key`` 在阶段 ``stage`` 的决定，别的条目没动。

    同一段里保存第二个条目，或先调过 :func:`note_unknown`，就说不清改了什么。
    """
    span = _CURRENT.get()
    if span is None or span.task_id is None:
        return
    with _LOCK:
        if span.unknown or span.change is not None:
            span.change = UNKNOWN
        else:
            span.change = (stage, key)


def note_unknown() -> None:
    """当前这一段写入写了任务数据，但说不清改了哪些条目。"""
    span = _CURRENT.get()
    if span is None or span.task_id is None:
        return
    with _LOCK:
        span.unknown = True


def note_untouched() -> None:
    """当前这个写请求其实什么也没写（比如重放已有的回执）：流水不为它前进。

    可以在请求一进来就记（只读的路由中途抛错也算没写）；之后同一个请求里又记下了
    写入（:func:`note_saved`、:func:`note_unknown`），照算一次写入。
    """
    span = _CURRENT.get()
    if span is None or span.task_id is None:
        return
    with _LOCK:
        if span.change is None and not span.unknown:
            span.untouched = True


def note_member_library() -> None:
    """当前这一段写入只写了成员的库（比如把属主的文献目录同步进成员的库），属主库没动。

    只看属主库的记住结果（custom_backend.article_catalog）不必为这一次重算；流水照常
    前进，看各成员库的结果照旧重算。
    """
    span = _CURRENT.get()
    if span is None or span.task_id is None:
        return
    with _LOCK:
        span.member_library = True


def mark_applied(span: _Span) -> None:
    """这一段保存的条目已经算进记住的结果里，结束后不必再算一遍。"""
    with _LOCK:
        span.applied = True


def state_of(task_id: str) -> WriteState:
    """某个任务的流水在这一刻的样子。"""
    with _LOCK:
        log = _TASKS.get(task_id)
        if log is None:
            return WriteState(_OUTSIDE, 0, frozenset(), (), 1, 0)
        return WriteState(_OUTSIDE, log.done, frozenset(log.active),
                          tuple(log.finished), log.kept_from, log.identity)
