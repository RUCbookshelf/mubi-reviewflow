"""任务库来源记录的格式标记：这间库有不存副本的已激活记录。

新版本把已激活来源记录的两份大 JSON 副本清空，读的时候按文献行现建
（``review_imports.blank_activated_copies`` 在激活的那一刻写空、
``source_record_compaction`` 一块一块核对后清空）。老版本程序打开这样的库，
导入比对、导入复核页、更正命令取数、PRISMA 分来源明细导出四个功能会在
空串上失败。任务库可以被导成任务包再导进别的电脑，所以新格式的库要在
库里记一个标记；导出任务包时读它，把清单里的 ``min_reader`` 抬到
``MIN_READER``，老版本（读取器版本 2）导入这样的包就会在写任何东西之前
按它已有的逻辑明确拒收（409 ``package_requires_newer_reader``），而不是
悄悄导入然后四个功能报错。

标记存在任务库自己的 ``meta`` 键值表（``key TEXT PRIMARY KEY, value TEXT``）。
只升不降：库里已有的值比 ``MIN_READER`` 大就不动它；标记一旦写下就是事实，
不因任何开关回退而擦掉。老格式的库没有标记，导出的清单和以前一字不差。

所有 SQL 都是写死的字面量、值走参数绑定；``meta`` 表不在就什么都不做。
读写都用调用方给的连接（和调用方同一个事务），不另开连接。
"""

from __future__ import annotations

import sqlite3

#: 「来源记录不存副本」这种格式需要的任务包读取器版本。与
#: ``custom_backend.task_package_api.PACKAGE_READER_VERSION`` 相等
#: （有测试钉住两边一致）。
MIN_READER = 3

#: ``meta`` 表里标记用的键。
_MARKER_KEY = "source_record_min_reader"

_HAS_META_TABLE = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
_READ_MARKER = "SELECT value FROM meta WHERE key=?"
_WRITE_MARKER = "UPDATE meta SET value=? WHERE key=?"
_INSERT_MARKER = "INSERT INTO meta(key,value) VALUES(?,?)"


def stored_min_reader(conn: sqlite3.Connection) -> int | None:
    """读库里的格式标记；表不在、键不在、值不是整数 → ``None``。

    值坏了（不是整数）当作没有标记，调用方照老格式处理，绝不让
    导出/读取这条路上出错。
    """
    if conn.execute(_HAS_META_TABLE).fetchone() is None:
        return None
    row = conn.execute(_READ_MARKER, (_MARKER_KEY,)).fetchone()
    if row is None:
        return None
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return None


def mark_new_format(conn: sqlite3.Connection) -> None:
    """把标记抬到 ``MIN_READER``（只升不降；``meta`` 表不在就什么都不做）。

    用调用方的连接写，落在调用方自己的事务里；调用方回滚时标记一起回滚。
    """
    if conn.execute(_HAS_META_TABLE).fetchone() is None:
        return
    row = conn.execute(_READ_MARKER, (_MARKER_KEY,)).fetchone()
    if row is not None:
        try:
            if int(row[0]) >= MIN_READER:
                return
        except (TypeError, ValueError):
            pass
        conn.execute(_WRITE_MARKER, (str(MIN_READER), _MARKER_KEY))
    else:
        conn.execute(_INSERT_MARKER, (_MARKER_KEY, str(MIN_READER)))
