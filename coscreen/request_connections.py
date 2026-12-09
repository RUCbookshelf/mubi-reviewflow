"""一次请求内共用的数据库连接。

筛选类请求由许多小查询组成，过去每个查询各自打开库文件、执行、再关闭：
保存一个决定要打开 42 个连接。对共用连接的请求（见 ``custom_backend.main``
的路由表与中间件），调用方关闭连接时连接被留下，交给同一请求里下一个以
同样方式打开同一文件的调用方；响应一开始返回，整组连接立即关闭。请求之间
不保留任何连接，文件照旧可以删除、改名、替换。

留下的连接一次只交给一个调用方，交出去时与新建的连接同样干净：没有未
结束的事务（有就回滚，与真正关闭连接的效果相同）、行与文本的工厂仍是打开
时的设置、没有附加的数据库和临时表、连接设置与打开时一致、没有在上面登记
SQL 函数。任何一条不满足的连接不再交出，随请求组一起关闭。发现不了的一样：
上一位调用方没读完就放手的游标——产品里没有这样用的地方，关掉的连接本来也
读不了它。

关闭时只读连接先关、读写连接最后关：只读连接不会把预写日志并回库文件，
最后关的必须是读写连接，库文件在磁盘上才是完整的。

一条连接在同一时刻只由一方处理：在调用方手里、正在交还（恢复和检查）、
停在请求组里，三者必居其一。请求组只关停在它里面的连接；正在交还的由交还
的一方在锁内决定去留。所以请求提前结束（比如客户端断开）时另一方还在交还
连接，也不会出现两边同时碰同一条连接。

三个集中开连接的入口（筛选员库、工作流库、协作库）各做两步：``take`` 取
不到留下的连接才照旧新建，新建设置做完后交给 ``keep`` 登记。
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from coscreen import runtime_switches

# 连接会交给别的线程使用：需要允许线程间共享连接的 SQLite 构建。
ENABLED = runtime_switches.SHARED_CONNECTIONS and sqlite3.threadsafety == 3

# 调用方为自己的结果行可能设置的属性。
_FACTORIES = ("row_factory", "text_factory", "isolation_level")
# 产品里有些语句会为某一次操作改动连接设置；改过就影响之后的每一个调用方。
_SETTINGS = (
    "PRAGMA foreign_keys",
    "PRAGMA query_only",
    "PRAGMA ignore_check_constraints",
    "PRAGMA writable_schema",
    "PRAGMA recursive_triggers",
    "PRAGMA trusted_schema",
    "PRAGMA secure_delete",
    "PRAGMA journal_mode",
    "PRAGMA synchronous",
    "PRAGMA busy_timeout",
)


def _fingerprint(connection: sqlite3.Connection) -> tuple:
    """连接的设置，以打开它的入口做完设置之后的值为准。"""
    values = tuple(getattr(connection, name) for name in _FACTORIES)
    for statement in _SETTINGS:
        values += (connection.execute(statement).fetchone()[0],)
    return values


def _as_new(connection: KeptConnection) -> bool:
    """把连接恢复到「新建」的状态；恢复不了的说明调用方改过它。"""
    try:
        if connection.in_transaction:
            connection.rollback()
        if _fingerprint(connection) != connection._settings:
            return False
        schemas = {row[1] for row in connection.execute("PRAGMA database_list")}
        if schemas - {"main", "temp"}:
            return False
        return connection.execute("SELECT 1 FROM sqlite_temp_master LIMIT 1").fetchone() is None
    except sqlite3.Error:
        return False


def _close(connection: KeptConnection) -> None:
    connection._state = "closed"
    sqlite3.Connection.close(connection)


def _read_only_first(connection: KeptConnection) -> bool:
    """打开方式的名称以 ``-read`` 结尾的是只读连接。"""
    return not (connection._key or ("",))[0].endswith("-read")


class KeptConnection(sqlite3.Connection):
    """``close()`` 把连接交还给请求；不属于任何请求时才真正关闭。"""

    #: new → leased → returning → idle ⇄ leased → closed；dropped＝交还了但不再交出。
    _state = "new"
    _request: _ConnectionSet | None = None
    _key: tuple[str, str] | None = None
    _settings: tuple = ()
    _reusable = True

    def close(self) -> None:
        if self._state == "leased":
            self._state = "returning"   # 调用方已放手；之后再 close 什么也不做
            self._request.hand_back(self)
        elif self._state == "new":
            _close(self)

    # 在连接上登记函数、改上限或打开二进制块，等于为之后的每一个调用方改了它。
    def _not_reusable(self, name: str, *args: Any, **kwargs: Any) -> Any:
        self._reusable = False
        return getattr(super(), name)(*args, **kwargs)

    def create_function(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("create_function", *args, **kwargs)

    def create_aggregate(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("create_aggregate", *args, **kwargs)

    def create_collation(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("create_collation", *args, **kwargs)

    def create_window_function(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("create_window_function", *args, **kwargs)

    def enable_load_extension(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("enable_load_extension", *args, **kwargs)

    def setlimit(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("setlimit", *args, **kwargs)

    def blobopen(self, *args: Any, **kwargs: Any) -> Any:
        return self._not_reusable("blobopen", *args, **kwargs)


class _ConnectionSet:
    """一次请求留下的全部连接。"""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._idle: dict[tuple[str, str], list[KeptConnection]] = {}
        self._open: set[KeptConnection] = set()
        self._closed = False

    def take(self, key: tuple[str, str]) -> KeptConnection | None:
        with self._guard:
            waiting = self._idle.get(key)
            if self._closed or not waiting:
                return None
            connection = waiting.pop()
            if not waiting:
                del self._idle[key]
            connection._state = "leased"
            return connection

    def keep(self, key: tuple[str, str], connection: KeptConnection) -> KeptConnection:
        try:
            connection._settings = _fingerprint(connection)
        except (sqlite3.Error, TypeError, IndexError):
            return connection          # 分辨不出设置（坏库、锁忙）：照旧用完即关
        connection._request, connection._key = self, key
        with self._guard:
            if self._closed:
                return connection
            connection._state = "leased"
            self._open.add(connection)
        return connection

    def hand_back(self, connection: KeptConnection) -> None:
        """调用方放手的连接：恢复成新建时的样子，留给同一请求的下一位调用方。"""
        with self._guard:
            if self._closed:
                _close(connection)     # 请求已结束：此刻没有别人会碰这条连接
                return
        try:
            reusable = connection._reusable and _as_new(connection)
        except Exception:              # 任何没料到的情况都按「不再交出」处理，关闭不得打断调用方
            reusable = False
        if reusable:
            try:
                connection.set_trace_callback(None)
                connection.set_progress_handler(None, 0)
                connection.set_authorizer(None)
            except Exception:
                reusable = False
        # 恢复和检查期间请求可能已经结束：这期间连接是「正在交还」，请求组不会
        # 碰它，由这里在锁内决定它是留下还是关闭——一条连接只关一次。
        with self._guard:
            if self._closed:
                _close(connection)
            elif reusable:
                connection._state = "idle"
                self._idle.setdefault(connection._key, []).append(connection)
            else:
                connection._state = "dropped"    # 不再交出：留在请求组里，随请求组一起关

    def close(self) -> None:
        """还在调用方手里、或正在交还的连接，等它们交还时再关。"""
        with self._guard:
            self._closed = True
            opening, self._open = self._open, set()
            self._idle.clear()
            # 只读连接从不清空、也不删除预写日志；读写连接必须最后关：库文件在
            # 磁盘上才是完整的（备份、任务包拷贝的正是这个文件）。
            for connection in sorted(opening, key=_read_only_first):
                if connection._state in ("idle", "dropped"):
                    _close(connection)


_REQUEST: ContextVar[_ConnectionSet | None] = ContextVar("request_connections", default=None)
_KEPT_OPTIONS: dict[str, Any] = {"factory": KeptConnection, "check_same_thread": False}


def _key(kind: str, path: Any) -> tuple[str, str]:
    return kind, os.path.normcase(os.path.abspath(os.fspath(path)))


def connect_options() -> dict[str, Any]:
    """``sqlite3.connect`` 的关键字参数：共用连接的请求里新建的是可留下的连接。"""
    return _KEPT_OPTIONS if ENABLED and _REQUEST.get() is not None else {}


def take(kind: str, path: Any) -> sqlite3.Connection | None:
    """同一请求里留下的、以 ``kind`` 方式打开 ``path`` 的连接；没有则 None。"""
    request = _REQUEST.get() if ENABLED else None
    if request is None:
        return None
    return request.take(_key(kind, path))


def keep(kind: str, path: Any, connection: sqlite3.Connection) -> sqlite3.Connection:
    """登记入口刚建好、调用方马上要用的连接。"""
    request = _REQUEST.get() if ENABLED else None
    if request is None or not isinstance(connection, KeptConnection):
        return connection
    return request.keep(_key(kind, path), connection)


@contextmanager
def shared_connections() -> Iterator[None]:
    """这一段代码（一次请求）内连接共用；段结束时全部关闭。"""
    request = _ConnectionSet()
    token = _REQUEST.set(request)
    try:
        yield
    finally:
        _REQUEST.reset(token)
        request.close()


def release() -> None:
    """响应开始返回：连接全部关闭，此后新建的连接只是普通连接。"""
    request = _REQUEST.get()
    if request is not None:
        request.close()
        _REQUEST.set(None)
