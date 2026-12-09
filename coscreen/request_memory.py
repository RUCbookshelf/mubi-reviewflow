"""一次请求里，查过一次的东西不再查第二遍。

筛选类请求从头到尾会反复确认同几件事：这个任务在不在、它的目录是不是在
任务根目录里、它的属主是谁。过去每确认一次都要把路径解析一遍、把 task.json
读一遍、把协作库打开查一遍；保存一个决定，这三件事分别做了 46 次、10 次、
9 次，而它们在一次请求里不会变。

只在筛选类请求里记（``custom_backend.main.SharedConnectionsMiddleware`` 列出
的那批路由，与共用数据库连接的请求是同一批），请求结束就丢，不占任何文件。
记的东西分三种，各有各的把握：

- **路径的真实位置**：只记解析当时确实存在的路径。产品在一次请求里不改名、
  不搬动、不链接任何目录，存在的路径解析出来的真实位置就不会变；不存在的
  路径每次照旧解析，免得它刚建出来还按老结果算。
- **task.json 的内容**：连着文件的编号、大小、修改时间一起记，对不上就重读。
  写这个文件的程序一律是「写临时文件再整个替换」，换过的文件编号必然不同，
  所以谁改了它都瞒不过，别的进程改的也一样。这句话在本地 NTFS 上成立；
  exFAT、FAT、网络盘上文件编号可能重复使用、修改时间也粗，同一时间窗里
  等长的一次替换要到下一次请求才读到。
- **协作库里任务级的记录（属主）**：记到本进程往这个协作库里写东西为止
  （``coscreen.task_collaboration`` 里打开协作库写入的几个入口负责作废）。
  别的进程直接改库，这一种发现不了，到请求结束为止。

开关 ``TASK_FACTS_ONCE_PER_REQUEST``（``coscreen.runtime_switches``）关掉、
或者不在筛选类请求里时，这里不记任何东西，用它的函数照原来的做法做。
"""
from __future__ import annotations

import errno
import os
import pathlib
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Hashable, Iterator

from coscreen import runtime_switches

ENABLED = runtime_switches.TASK_FACTS_ONCE_PER_REQUEST


class _Nothing:
    """还没记过。"""


MISSING = _Nothing()


class _Memory:
    """一次请求记住的东西。"""

    __slots__ = ("paths", "files", "stores")

    def __init__(self) -> None:
        self.paths: dict[pathlib.Path, pathlib.Path] = {}          # 存在过的路径 → 真实位置
        self.files: dict[pathlib.Path, tuple[tuple, Any]] = {}     # 文件 → (文件身份, 内容)
        self.stores: dict[str, dict[Hashable, Any]] = {}            # 协作库 → {记下的那件事: 结果}


_CURRENT: ContextVar[_Memory | None] = ContextVar("request_memory", default=None)


@contextmanager
def remembering() -> Iterator[None]:
    """这一段代码（一次请求）里查过的东西记住；段结束时全部丢掉。"""
    token = _CURRENT.set(_Memory())
    try:
        yield
    finally:
        _CURRENT.reset(token)


def is_remembering() -> bool:
    """现在是否在记（也就是正在一个筛选类请求里）。"""
    return _CURRENT.get() is not None


def resolved(path: pathlib.Path) -> pathlib.Path:
    """``path.resolve()``；这次请求里已经解析过的存在的路径直接给上一次的结果。"""
    memory = _CURRENT.get()
    if memory is None:
        return path.resolve()
    found = memory.paths.get(path, MISSING)
    if found is not MISSING:
        return found
    try:
        value = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return path.resolve()       # 路径不存在（或是个绕圈的链接）：照原来的做法解析，不记
    memory.paths[path] = value
    return value


def _ignored_by_is_file(exc: OSError) -> bool:
    """``pathlib.Path.is_file`` 把哪些系统错误当作「文件不在」：用同一份名单。"""
    ignore = getattr(pathlib, "_ignore_error", None)
    if ignore is not None:
        return bool(ignore(exc))
    return exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP)


def file_content(path: pathlib.Path) -> tuple[Any, Any]:
    """读文件内容时用：返回 ``(文件身份, 记下的内容)``，没记过时内容是 ``MISSING``。

    文件身份是文件的编号、大小、修改时间；文件不存在或不是普通文件时返回
    ``(None, MISSING)``。别的系统错误照 ``Path.is_file`` 的做法原样抛出。
    """
    try:
        status = os.stat(path)
    except OSError as exc:
        if _ignored_by_is_file(exc):
            return None, MISSING
        raise
    if not pathlib.S_ISREG(status.st_mode):
        return None, MISSING
    identity = (status.st_ino, status.st_size, status.st_mtime_ns)
    memory = _CURRENT.get()
    if memory is None:
        return identity, MISSING
    found = memory.files.get(path, MISSING)
    if found is not MISSING and found[0] == identity:
        return identity, found[1]
    return identity, MISSING


def remember_file(path: pathlib.Path, identity: tuple, content: Any) -> None:
    """把刚读到的内容连同文件身份记下（只记普通文件的身份）。"""
    memory = _CURRENT.get()
    if memory is not None and identity is not None:
        memory.files[path] = (identity, content)


def _store_key(store: Any) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(store)))


def store_fact(store: Any, fact: Hashable, read: Callable[[], Any]) -> Any:
    """协作库 ``store`` 里的一件任务级的事实 ``fact``：这次请求读过就给上一次的结果。

    ``read`` 是原来的读法；只在它正常返回之后记。读的时候抛出的异常不记，
    下一次照旧去读。
    """
    memory = _CURRENT.get()
    if memory is None:
        return read()
    remembered = memory.stores.get(_store_key(store))
    if remembered is not None:
        found = remembered.get(fact, MISSING)
        if found is not MISSING:
            return found
    value = read()
    memory.stores.setdefault(_store_key(store), {})[fact] = value
    return value


def forget_store(store: Any) -> None:
    """本进程要往协作库 ``store`` 写东西了：这次请求读过的它里面的事实都不再算数。"""
    memory = _CURRENT.get()
    if memory is not None:
        memory.stores.pop(_store_key(store), None)
