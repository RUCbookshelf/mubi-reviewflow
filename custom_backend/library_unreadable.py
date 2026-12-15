"""库文件读不出来（不是有效的库文件、损坏、缺表、空文件）时怎么认、怎么答。

两处用到：

- 团队进度、工作区总览：哪个人的库读不出来，这个人给一行零进度并带上标记
  ``library_state``，别人的照常（``custom_backend.team_progress``）。
- 成员自己打开自己的库：认得出是文件坏了，就说「文件坏了，恢复原库」，
  不说「可能正被占用，稍后重试」（``main._screener_db``、
  ``review_workflow_api._saved_decisions``、文献列表）。

只认得清的几种：不是数据库（``file is not a database``）、文件损坏
（``malformed``）、要读的表没有（``no such table``）、文件是空的。被别的
操作占着（``database is locked``）和认不出的都不归这里，还是原来那句。

开关 ``UNREADABLE_LIBRARIES_ANSWERED`` 关着（或总开关关着）时这里什么都不
做，各处还是原来的做法；成员自己那几句还要在服务器模式下才有。
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from coscreen import runtime_switches
from custom_backend.team_http_errors import SCREENER_LIBRARY_UNREADABLE_MESSAGE

#: 成员自己的库文件读不出来时 503 的原因代码（与「资料库缺失」同形）。
LIBRARY_UNREADABLE_CODE = "screening_library_unreadable"

#: 团队进度每一行上 ``library_state`` 的两个取值：库文件不在了 / 读不出来。
FILE_MISSING = "file_missing"
FILE_UNREADABLE = "file_unreadable"

#: SQLite 说文件本身坏了时的几种原话。
_DAMAGED = ("file is not a database", "malformed", "no such table")


def switched_on() -> bool:
    return runtime_switches.UNREADABLE_LIBRARIES_ANSWERED


def member_answer_on() -> bool:
    """成员自己那几句：还要在服务器模式下才有（桌面模式和改前一样）。"""
    return switched_on() and os.environ.get("REVIEWFLOW_MODE", "desktop") == "server"


def damaged(exc: BaseException | None) -> bool:
    """这个异常是不是「库文件本身坏了」。被包过一层的（比如
    ``coding evidence storage unavailable (...): file is not a database``）
    看它里面原来那一个。"""
    for _ in range(4):
        if exc is None or not isinstance(exc, sqlite3.DatabaseError):
            return False
        text = str(exc).lower()
        if any(mark in text for mark in _DAMAGED):
            return True
        exc = exc.__cause__
    return False


def empty_file(path: Path) -> bool:
    """库文件在，可是空的：主文件 0 字节，写日志里也没有东西。"""
    try:
        if path.stat().st_size:
            return False
        log = path.with_name(path.name + "-wal")
        return not log.is_file() or log.stat().st_size == 0
    except OSError:
        return False


def unreadable_on(conn: sqlite3.Connection) -> bool:
    """这条只读连接背后的库里没有文献目录表，或者一读就报「文件坏了」。"""
    try:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", ("articles",)
        ).fetchone() is None
    except sqlite3.DatabaseError as exc:
        return damaged(exc)


def unreadable_file(path: Path) -> bool:
    """这个库文件现在读不出来（空文件、打不开、没有文献目录表）。只读；
    文件不在了不算，由调用方按「不在了」处理。"""
    if not path.is_file():
        return False
    if empty_file(path):
        return True
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            conn.execute("PRAGMA query_only=ON")
            return unreadable_on(conn)
    except sqlite3.DatabaseError as exc:
        return damaged(exc)
    except OSError:
        return False


def member_refusal(exc: BaseException | None = None):
    """成员自己的库文件读不出来时那句 503；不是这种情况（开关关着、桌面模式、
    认不出是文件坏了）给 ``None``，调用方照原来的做法。"""
    if not member_answer_on() or not damaged(exc):
        return None
    return unreadable_http()


def empty_file_refusal(path: Path):
    """同上，针对「文件在、可是空的」：不先认出来，下一步会把它当成新库补齐表，
    这个人看上去就像一条记录都没有。"""
    if not member_answer_on() or not empty_file(path):
        return None
    return unreadable_http()


def own_library_refusal(path: Path):
    """这个人的库文件现在读不出来（空文件、坏文件、缺表）时那句 503；文件不在了、
    读得出来、开关关着、桌面模式都给 ``None``。"""
    if not member_answer_on() or not unreadable_file(path):
        return None
    return unreadable_http()


def unreadable_http(params: dict | None = None):
    """「库文件读不出来」那句 503（原因代码 + 那句话，与「资料库缺失」同形）。
    调用方已经认清楚是文件坏了才用；这里不看开关。``params`` 是可选的附加
    参数（比如 ``{"libraries": [...]}`` 说明是谁的库）；不给就不加这个键，
    原有的回答形状一个键不多。"""
    from fastapi import HTTPException

    detail = {"error_code": LIBRARY_UNREADABLE_CODE,
              "message": SCREENER_LIBRARY_UNREADABLE_MESSAGE}
    if params:
        detail["params"] = dict(params)
    return HTTPException(503, detail)
