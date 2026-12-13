"""任务库 ``meta`` 键值表里的小标记：读几行、写几行，不建库、不抛错、最多等一小会儿。

任务库（``coscreen.db`` 建的 ``meta(key, value)`` 表）除了它自己的设置，还记着几样
「顺手记一笔」的事：压缩之前留的原件留到什么时候（``coscreen.source_record_backup``）、
上次整理到哪一条、清不掉的还剩几条（``custom_backend.library_compaction``）。这些
都是打开任务时在后台顺手做的，所以有三条规矩：

- **只打开已经有的库文件**：库文件不在就是这个任务还没有库，什么都不做，更不会顺手
  建一个空库出来；
- **库正被别人写着就等一小会儿**（:data:`WAIT_SECONDS`），等不到就当作没记上，下一次
  再来——别让读进度的请求跟着等；
- **不抛错**：表不在（很老的库）、读不了、写不进，都回「没有」或者 ``False``，要不要
  记一行日志由调用方决定。

所有语句都是写死的字面量，值走参数绑定。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

#: 库被别人占着时最多等这么几秒。
WAIT_SECONDS = 2.0

_HAS_META_TABLE = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
_READ = "SELECT value FROM meta WHERE key=?"
_UPSERT = ("INSERT INTO meta(key,value) VALUES(?,?) "
           "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
_DELETE = "DELETE FROM meta WHERE key=?"
_BEGIN = "BEGIN IMMEDIATE"
_COMMIT = "COMMIT"
_ROLLBACK = "ROLLBACK"


def read_notes(db_path, *keys: str) -> dict:
    """读几个键的值，回 ``{键: 值}``。

    文件不在、表不在、读不了、键没有，值都是 ``None``。读到一半读不了了，已经读到
    的照给。
    """
    values = dict.fromkeys(keys)
    db_path = Path(db_path)
    if not db_path.is_file():
        return values
    try:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True,
                               timeout=WAIT_SECONDS)
    except sqlite3.Error:
        return values
    try:
        if conn.execute(_HAS_META_TABLE).fetchone() is None:
            return values
        for key in keys:
            row = conn.execute(_READ, (key,)).fetchone()
            if row is not None:
                values[key] = row[0]
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return values


def write_notes(db_path, values: dict) -> bool:
    """一次写几个键，整批要么都写上、要么都不写；值给 ``None`` 是把那一行删掉。

    文件不在、表不在、写不进（库被别人占着、只读）都回 ``False``，库里一个字节不变。
    """
    db_path = Path(db_path)
    if not values or not db_path.is_file():
        return False
    try:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=rw", uri=True,
                               timeout=WAIT_SECONDS, isolation_level=None)
    except sqlite3.Error:
        return False
    try:
        if conn.execute(_HAS_META_TABLE).fetchone() is None:
            return False
        conn.execute(_BEGIN)
        try:
            for key, value in values.items():
                if value is None:
                    conn.execute(_DELETE, (key,))
                else:
                    conn.execute(_UPSERT, (key, str(value)))
        except BaseException:
            conn.execute(_ROLLBACK)
            raise
        conn.execute(_COMMIT)
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return True
