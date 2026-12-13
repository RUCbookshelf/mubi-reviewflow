"""任务库压缩之前留一份验证过的原件：看磁盘够不够、不够就不留，够就留一份并自己验一遍。

压缩作业（``source_record_compaction``）会把已激活来源记录的两份大 JSON 清空，清空之后
只能靠「从文献行现建」读回来，所以动手之前要在任务目录里留一份**和原库一字不差的原件**：
万一压缩把某条记录建不回来，或者要退回压缩之前，拿这份原件替换回去就行。本模块只管
「留原件」这一件事，什么时候留由调用方（接压缩作业的那一份）决定：

- 空间不够就不留、也不报错，结果里写明；
- 够就先拷到临时名，自己验一遍（过 :func:`library_problem` 的「任务库」判定、
  页数和原库一致，可选钩子也点头），验证通过才改成正式名；验证不过就把临时文件
  删掉、当作没留；
- 这个目录里已经有一份验证过的原件时，直接返回它，绝不重新拷——第一份才是压缩之前的
  原件，压缩做了一半以后再拷，拷到的就不是原件了。0 字节的空文件、只有别的表的
  小库（``quick_check`` 都回 ``ok``）冒充不了原件：当「没有」，重新拷一份真的。

拷贝用 SQLite 自己的备份接口（``sqlite3.Connection.backup``，在只读连接上调），不直接
拷文件：原库可能带着还没合并回去的 ``-wal`` 文件，直接拷文件会漏掉最后一段已提交的内容。
留原件这件事全程不联网、不起线程、不改原库的一个字节。结果字典里的键都是整数、字符串、
布尔和 ``None``，能直接存成 JSON 记进作业记录。

文件末尾另有三样「记账」用的小函数（:func:`kept_note`、:func:`note`、:func:`forget_note`）：
原件留下来了、用户压缩成功以后又打开过这个任务，各往任务库自己的 ``meta`` 键值表里记一行，
「什么时候自动删原件」据此决定。它们是本模块里唯一会往库里写的地方，只在那两步各写一行。
"""

from __future__ import annotations

import datetime
import os
import shutil
import sqlite3
import time
from pathlib import Path

from coscreen import meta_notes

#: 原件的固定后缀：和原库同一个目录，名字是 ``<原库文件名>.pre-compaction``。
_SUFFIX = ".pre-compaction"

#: 拷贝用的临时后缀：验证通过之前一直叫 ``<原库文件名>.pre-compaction.tmp``。
_TEMP_SUFFIX = ".tmp"

#: 验证用的两条 PRAGMA（写死，不拼字符串）。
_QUICK_CHECK = "PRAGMA quick_check"
_PAGE_COUNT = "PRAGMA page_count"

#: 「这是一间任务库」判定里的第三条：来源记录表必须在（写死，不拼字符串）。
_HAS_RECORDS_TABLE = ("SELECT 1 FROM sqlite_master WHERE type='table' "
                      "AND name='workflow_source_records'")


def backup_path(db_path) -> Path:
    """这份原件的位置：和原库同一个目录，名字固定 ``<原库文件名>.pre-compaction``。"""
    return Path(db_path).with_name(Path(db_path).name + _SUFFIX)


def _temp_path(db_path: Path) -> Path:
    """拷贝用的临时名：验证通过之前一直叫这个名字。"""
    path = backup_path(db_path)
    return path.with_name(path.name + _TEMP_SUFFIX)


def _read_only(db_path: Path) -> sqlite3.Connection:
    """只读连接（URI 口径和 ``workflow.connect(read_only=True)`` 相同）。"""
    return sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)


def _file_size(path: Path) -> int:
    """一个文件的字节数；不在就 0。"""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def required_space(db_path) -> int:
    """留这份原件需要多少空闲磁盘：原库现在的大小。

    ``-wal``、``-shm`` 比原库大的时候取大的（未合并的 ``-wal`` 里的已提交内容
    也会拷进原件）。``shutil.disk_usage`` 的剩余字节数不少于这个数才算够。
    """
    db_path = Path(db_path)
    return max(_file_size(db_path),
               _file_size(db_path.with_name(db_path.name + "-wal")),
               _file_size(db_path.with_name(db_path.name + "-shm")))


def _free_bytes(db_path: Path) -> int:
    """这间任务库所在的磁盘还剩多少字节。"""
    return shutil.disk_usage(str(db_path.anchor or db_path)).free


def _timestamp(seconds: float) -> str:
    """文件修改时间存成能看懂的 UTC 字符串（要记进作业记录里）。"""
    moment = datetime.datetime.fromtimestamp(seconds, tz=datetime.timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def library_problem(conn: sqlite3.Connection, size: int) -> str | None:
    """这间库过不过「真的是一间任务库」的判定；都过回 ``None``，哪条不过回一句
    写明原因的话（不抛错，``conn`` 上查不出错由调用方的 ``except`` 接住）。

    三条：**文件大小 > 0**（0 字节的空文件 ``quick_check`` 也回 ``ok``，不是好库）；
    ``quick_check`` 是 ``ok``；``sqlite_master`` 里有 ``workflow_source_records``
    表（只有别的表的小库不是这间任务库）。看原件（:func:`backup_info`）、验拷贝
    （``make_backup`` 的 ``_verify_copy``）、放回原件（``source_record_restore`` 的
    ``_verify_file``）、删原件之前（``library_compaction`` 的
    ``_settle_kept_backup``）用的都是这一个函数——判定只写这一遍。
    """
    if size <= 0:
        return "the library file is empty"
    rows = conn.execute(_QUICK_CHECK).fetchall()
    if len(rows) != 1 or rows[0][0] != "ok":
        return "quick_check: " + "; ".join(str(row[0]) for row in rows[:5])
    if conn.execute(_HAS_RECORDS_TABLE).fetchone() is None:
        return "the library has no workflow_source_records table"
    return None


def file_problem(db_path) -> str | None:
    """:func:`library_problem` 的文件口径：自己开只读连接；打不开也算不过。"""
    path = Path(db_path)
    size = _file_size(path)
    try:
        conn = _read_only(path)
        try:
            return library_problem(conn, size)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return "%s: %s" % (type(exc).__name__, exc)


def backup_info(db_path) -> dict | None:
    """已经有一份验证过的原件时返回它的大小和时间；没有给 ``None``。

    「验证过」指过 :func:`library_problem` 的判定（大小 > 0、``quick_check``
    通过、来源记录表在——0 字节的空文件、只有别的表的小库都当「没有」）。
    故意**不**和原库比页数：压缩之后原库变小，页数本来就会不同，比不上就当
    原件不在，下一次就会把压缩之后拷的东西当成原件盖上去——那正是要挡住的事。
    """
    path = backup_path(db_path)
    if not path.is_file():
        return None
    if file_problem(path) is not None:
        # 冒充不了原件（0 字节、无关小库、打不开）：当「没有」，下一次
        # make_backup 会重新拷一份真的。
        return None
    stat = path.stat()
    return {"bytes": stat.st_size, "modified": _timestamp(stat.st_mtime)}


def _discard(path: Path) -> None:
    """把临时文件删掉（删不掉也不掩盖真正的失败，下一次拷会用 ``os.replace`` 盖掉它）。"""
    try:
        path.unlink()
    except OSError:
        pass


def _verify_copy(conn: sqlite3.Connection, path: Path, page_count: int, verify_hook) -> str | None:
    """自己验一遍临时文件：过「任务库」判定、页数和原库一致、再听可选钩子的。

    三样都过才算验证过（回 ``None``）；哪样不过都回一句写明原因的话，不抛错。
    ``verify_hook`` 在前面两样都过了之后才调（无参），它抛出的错算验证不过，
    测试用它来造「验不过」。
    """
    problem = library_problem(conn, _file_size(path))
    if problem is not None:
        return problem
    copied = conn.execute(_PAGE_COUNT).fetchone()[0]
    if copied != page_count:
        return "page_count %d does not match the library (%d)" % (copied, page_count)
    if verify_hook is not None:
        try:
            verify_hook()
        except Exception as exc:  # 钩子抛什么错都算验证不过，只记进 detail。
            return "verify_hook: %s: %s" % (type(exc).__name__, exc)
    return None


def make_backup(db_path, *, free=None, verify_hook=None) -> dict:
    """压缩之前留一份原件；已经有一份验证过的就原样返回它。

    ``db_path`` 是任务库文件路径。``free`` 是看磁盘剩余空间的可替换入口（无参函数，
    回剩余字节数），不给就用 ``shutil.disk_usage``；剩余空间少于 ``required_space``
    就不做、不报错，原库一个字节不动。``verify_hook`` 是验证的最后一步（无参），
    它抛出的错算验证不过。

    失败都不抛错，调用方拿结果里的 ``done`` 和 ``reason`` 决定要不要压缩。结果字典
    能直接存成 JSON，每个键的意思：``done`` 留没留；``already_there`` 是不是目录里
    本来就有一份验证过的原件（这时 ``done`` 是 ``True`` 但一个字节没写）；``reason``
    没留的原因——``insufficient_disk_space`` 空间不够、``backup_unverified`` 自己验
    不过、``backup_failed`` 拷贝本身失败（原库打不开、磁盘写不进等），留成了是
    ``None``；``detail`` 没留的细节；``bytes`` / ``modified`` 原件的大小和最后修改
    时间（UTC）；``required_bytes`` / ``free_bytes`` 当时的空间要求和剩余空间；
    ``elapsed_seconds`` 用了多久。
    """
    started = time.monotonic()
    db_path = Path(db_path)
    required = required_space(db_path)
    free_bytes = (free or (lambda: _free_bytes(db_path)))()
    result = {"done": False, "already_there": False, "reason": None, "detail": None,
              "bytes": None, "modified": None, "required_bytes": required,
              "free_bytes": free_bytes}

    existing = backup_info(db_path)
    if existing is not None:
        # 已经有一份验证过的原件：直接返回它，绝不重新拷。原件在，一个字节都不用写，
        # 空间够不够与它无关，所以这一步排在空间检查前面。
        return dict(result, done=True, already_there=True,
                    bytes=existing["bytes"], modified=existing["modified"],
                    elapsed_seconds=time.monotonic() - started)
    if free_bytes < required:
        # 空间不够（至少要原库那么大）：不做、不报错，结果里写明。
        return dict(result, reason="insufficient_disk_space",
                    elapsed_seconds=time.monotonic() - started)

    final = backup_path(db_path)
    tmp = _temp_path(db_path)
    try:
        source = _read_only(db_path)
        try:
            page_count = source.execute(_PAGE_COUNT).fetchone()[0]
            dest = sqlite3.connect(str(tmp), timeout=15)
            try:
                source.backup(dest)
                detail = _verify_copy(dest, tmp, page_count, verify_hook)
            finally:
                dest.close()
        finally:
            source.close()
    except (sqlite3.Error, OSError) as exc:
        # 拷贝本身失败（原库打不开、临时文件写不进等）：把没拷完的临时文件清掉，
        # 当作没留、不抛错——调用方据此不做压缩。
        _discard(tmp)
        return dict(result, reason="backup_failed",
                    detail="%s: %s" % (type(exc).__name__, exc),
                    elapsed_seconds=time.monotonic() - started)
    if detail is not None:
        # 验证不过：删掉临时文件，当作没留，结果里写明（不抛错）。
        _discard(tmp)
        return dict(result, reason="backup_unverified", detail=detail,
                    elapsed_seconds=time.monotonic() - started)
    os.replace(tmp, final)
    stat = final.stat()
    return dict(result, done=True, bytes=stat.st_size, modified=_timestamp(stat.st_mtime),
                elapsed_seconds=time.monotonic() - started)


def remove_backup(db_path) -> bool:
    """删掉这份原件：在就删、回 ``True``；不在回 ``False``。

    只删正式名这一个文件，别的文件一概不碰——临时文件、``-wal``、``-shm``、原库都不动。
    """
    try:
        backup_path(db_path).unlink()
    except FileNotFoundError:
        return False
    return True


# ---------------------------------------------------------------------------
# 原件的记账：压缩成功以后原件留到什么时候
# ---------------------------------------------------------------------------
#: 记在任务库自己的 ``meta`` 键值表里（``coscreen/db.py`` 建表），一个键一行值：
#: ``kept`` = 压缩成功、原件留着；``opened`` = 压缩成功以后用户已经正常打开过一次
#: 这个任务。表不在（很老、还没被这一版打开过的库）就记不下——那样原件照留，
#: 不自动删。
BACKUP_KEPT = "kept"
BACKUP_OPENED = "opened"
_NOTE_KEY = "source_record_backup"


def kept_note(db_path) -> str | None:
    """原件的记账（``kept`` / ``opened``）；没记过、表不在、库读不了都回 ``None``。"""
    return meta_notes.read_notes(db_path, _NOTE_KEY)[_NOTE_KEY]


def note(db_path, value: str) -> bool:
    """记一笔（``kept`` 或 ``opened``）。表不在、写不进去都回 ``False``，不抛错。"""
    return meta_notes.write_notes(db_path, {_NOTE_KEY: value})


def forget_note(db_path) -> None:
    """把记账那一行删掉（原件删掉以后）。删不成也不抛错。"""
    meta_notes.write_notes(db_path, {_NOTE_KEY: None})
