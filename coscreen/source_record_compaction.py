"""已激活来源记录两份副本的压缩作业：一块一块核对后清空，能中断、能重跑。

导入时 ``workflow_source_records`` 的 ``article_json``（工作副本）、``original_json``
（原始副本）各存了一份大 JSON；文献激活以后它们都能按文献行原样建回来
（见 ``review_imports.rebuilt_copies``）。本作业把一间任务库里**已激活**记录的
这两列，一块一块地清空：

- 每块取约 ``chunk_size`` 条**还有内容**的已激活记录，在一条 ``BEGIN IMMEDIATE``
  事务里核对、清空、提交；块和块之间不占写锁（别人存决定照常）。
- 核对按列进行：工作副本现建出来和存着的**逐字节**相同（入口写法 ``dumps``
  出来的原文一字不差）才清工作副本这一列，原始副本同理（两列里有一列对得上
  就清那一列，互不牵连）。
- 对不上（现建得出但和存着的字节不同——缩进、``ensure_ascii``、键序不同的旧
  文本也算）的记录原样留着，数出来、记下前几个编号。
- 建不出来（文献行找不到、``raw_json`` 读不出来、现建时抛了别的错）的记录
  同样原样留着，按原因分开放进结果，不中断作业。
- 已经清空的记录（两列都是空串）在取数的 ``WHERE`` 里就排除了，重跑不会再读
  它们的大文本，也不会再改它们——重跑零改动。
- 一块里抛了没料到的错（核对、写库任何一步）：整块回滚，前面已提交的块留着，
  错误往上抛，由调用方决定怎么办。
- 全部块做完以后整理一次碎片（VACUUM）；开工之前和整理之前各看一次磁盘剩余
  空间，不够就不做（或不整理）并在结果里写明；整理失败也不丢已经清空的成果。

这一份只是作业本体：什么时候跑、进度怎么给页面看、迁移前的备份、开关，
都不在这里。
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from pathlib import Path

from coscreen import review_imports as imports
from coscreen import source_record_format

logger = logging.getLogger(__name__)

#: 一块里要的行：本行的几列连文献行的十二列，连接条件和入口的
#: ``_ALL_COPY_ROWS`` 一字不差（记录自己有文献行就取自己那一行，没有才取
#: 它链过去的那一行）。只取已激活、两列还有内容的记录；已经清空的
#: （两列都是空串）在查询里就排除了，重跑不再读它们的大文本。
#: 按编号排序、从 ``last_id`` 之后接着取：清空过的行不再满足条件，
#: 中断以后重跑正好从没做过的记录接着做。
_CHUNK_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "r.article_json, r.original_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM workflow_source_records r LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key) "
    "WHERE r.state='active' AND (r.article_json<>'' OR r.original_json<>'') AND r.id>? "
    "ORDER BY r.id LIMIT ?")

#: 已激活记录里两列已经都空了的条数（一次数出来，不读大文本）。
_ALREADY_CLEARED_COUNT = (
    "SELECT COUNT(*) FROM workflow_source_records r "
    "WHERE r.state='active' AND r.article_json='' AND r.original_json=''")

#: 清空一列的两条固定字面量语句（数据值走参数绑定）。
_CLEAR_COLUMN = {
    "article_json": "UPDATE workflow_source_records SET article_json='' WHERE id=?",
    "original_json": "UPDATE workflow_source_records SET original_json='' WHERE id=?",
}

#: 「建不出来」的三种原因。
NO_ARTICLE_ROW = "no_article_row"
UNREADABLE_RAW_JSON = "unreadable_raw_json"
REBUILD_ERROR = "rebuild_error"

#: 结果里各记前几个编号。
_ID_LIMIT = 10


def _free_bytes(db_path: Path) -> int:
    """这间任务库所在的磁盘还剩多少字节。"""
    return shutil.disk_usage(str(db_path.anchor or db_path)).free


def _verify(row) -> tuple:
    """核对一块里的一行：现建两份副本，和存着的两列一列一列比**字节**。

    返回 ``(该清工作副本, 该清原始副本, 对不上, 建不出来的原因)``。只有列里
    存着文本才核对、才可能清空；对不上和建不出来都不清、也不抛错。「逐字节
    相同」按字面意思：存着的原文和入口写法（``dumps``）一字不差才清；解析得
    开、对象一样但字节不同的（缩进、``ensure_ascii``、键序不同的旧文本）当
    「对不上」原样留着。
    """
    clear_working = clear_original = False
    mismatched = False
    if row["zotero_key"] is None:
        return False, False, False, NO_ARTICLE_ROW
    try:
        working, original = imports.rebuilt_copies(row, row)
    except ValueError:
        # rebuilt_copies 只在 raw_json 读不出来时抛 ValueError。
        return False, False, False, UNREADABLE_RAW_JSON
    except Exception:
        return False, False, False, REBUILD_ERROR
    for name, rebuilt in (("article_json", working), ("original_json", original)):
        stored = row[name]
        if not stored:
            continue
        try:
            same = stored.encode("utf-8") == imports.dumps(rebuilt).encode("utf-8")
        except ValueError:
            # 现建出来序列化不了（比如带了 NaN）：当对不上处理，原样保留。
            same = False
        if name == "article_json":
            clear_working = same
        else:
            clear_original = same
        if not same:
            mismatched = True
    return clear_working, clear_original, mismatched, None


def compact_source_records(db_path, *, chunk_size: int = 2000, disk_free=None,
                           max_chunks: int | None = None, record_gate=None,
                           progress=None, vacuum: bool = True) -> dict:
    """压一间任务库：已激活记录的两份副本，核对得上一字不差才清空。

    ``db_path`` 是任务库（属主库）文件路径。``chunk_size`` 是每块的记录条数
    （默认 2,000）。``disk_free`` 是看磁盘剩余空间的可替换入口（无参函数，
    回剩余字节数）；不给就用 ``shutil.disk_usage``。开工之前要求剩余空间
    至少有旧库那么大，不够就不做、不报错，结果里 ``done`` 是 ``False``、
    ``reason`` 写明空间不够；整理碎片之前再看一次，不够就跳过整理、结果里
    写明。``max_chunks`` 给成整数时做满这么多块就停（结果里 ``stopped_early``
    是 ``True``），中断续跑用。``record_gate`` 是每条记录核对前调一次的钩子
    （参数是记录编号），它抛出的错算没料到的错：整块回滚、往上抛。

    ``progress`` 是进度回调：每提交完一块调一次，参数是到那一块为止的累计数
    （字典：``records_done`` 已处理的条数、``cleared_article_json`` /
    ``cleared_original_json`` 两列各清了多少）。回调抛出的错不影响作业：
    记一行日志（不带文献内容）继续。不传时行为和从前一字不差。
    ``vacuum=False`` 跳过最后那一步整理碎片，结果里 ``vacuum`` 写成
    ``{"done": False, "note": "skipped_by_caller", …}``（整理碎片会把整间库
    锁住一阵，调用方想自己挑时间整理时用）；不传时照常整理。

    结果里的数：``records_examined`` 看了多少条（还有内容的已激活记录）、
    ``already_cleared`` 开工时就已经清空的条数、``cleared_article_json`` /
    ``cleared_original_json`` 两列各清空多少条、``mismatched`` 对不上多少条
    （``mismatched_ids`` 记前几个编号）、``unbuildable`` 建不出来多少条
    （``unbuildable_by_reason`` 按原因分、``unbuildable_ids`` 各记前几个）、
    ``chunks`` 分了几块、``vacuum`` 整理碎片的经过、``elapsed_seconds`` 用了多久。
    """
    started = time.monotonic()
    db_path = Path(db_path)
    required = db_path.stat().st_size
    free = (disk_free or (lambda: _free_bytes(db_path)))()
    empty = {"records_examined": 0, "already_cleared": 0, "cleared_article_json": 0,
             "cleared_original_json": 0, "mismatched": 0, "mismatched_ids": [],
             "unbuildable": 0, "unbuildable_by_reason": {}, "unbuildable_ids": {},
             "chunks": 0, "stopped_early": False}
    if free < required:
        # 空间不够（至少要旧库那么大）：不做、不报错，结果里写明。
        return dict(empty, done=False, reason="insufficient_disk_space",
                    required_bytes=required, free_bytes=free, vacuum=None, elapsed_seconds=0.0)
    conn = sqlite3.connect(db_path, timeout=15, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=15000")
    result = dict(empty, done=True, reason=None, required_bytes=required, free_bytes=free)
    try:
        result["already_cleared"] = conn.execute(_ALREADY_CLEARED_COUNT).fetchone()[0]
        last_id = ""
        last_chunk_full = False
        while max_chunks is None or result["chunks"] < max_chunks:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = conn.cursor()
                cursor.row_factory = sqlite3.Row
                rows = cursor.execute(_CHUNK_ROWS, (last_id, chunk_size)).fetchall()
                if not rows:
                    conn.execute("COMMIT")
                    break
                cleared_before = (result["cleared_article_json"],
                                  result["cleared_original_json"])
                for row in rows:
                    rid = row["id"]
                    if record_gate is not None:
                        record_gate(rid)
                    clear_working, clear_original, mismatched, reason = _verify(row)
                    for column, clear in (("article_json", clear_working),
                                          ("original_json", clear_original)):
                        if clear:
                            conn.execute(_CLEAR_COLUMN[column], (rid,))
                            result["cleared_%s" % column] += 1
                    if mismatched:
                        result["mismatched"] += 1
                        if len(result["mismatched_ids"]) < _ID_LIMIT:
                            result["mismatched_ids"].append(rid)
                    if reason is not None:
                        result["unbuildable"] += 1
                        result["unbuildable_by_reason"][reason] = (
                            result["unbuildable_by_reason"].get(reason, 0) + 1)
                        ids = result["unbuildable_ids"].setdefault(reason, [])
                        if len(ids) < _ID_LIMIT:
                            ids.append(rid)
                if (result["cleared_article_json"],
                    result["cleared_original_json"]) != cleared_before:
                    # 这一块真的清空了至少一列：这间库从此有不存副本的已激活
                    # 记录，在同一事务里把格式标记抬上去（只升不降）。一块都
                    # 没清（对不上/建不出来的原样留着）就不标记，块回滚时
                    # 标记也一起回滚。
                    source_record_format.mark_new_format(conn)
                conn.execute("COMMIT")
                if progress is not None:
                    try:
                        progress({"records_done": result["records_examined"] + len(rows),
                                  "cleared_article_json": result["cleared_article_json"],
                                  "cleared_original_json": result["cleared_original_json"]})
                    except Exception:  # noqa: BLE001 - 进度回调不许影响作业
                        logger.warning("library compaction progress callback failed",
                                       exc_info=True)
            except BaseException:
                # 这一整块一条都不留：前面几条已执行的清空一起回滚，已提交的块不动。
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            result["chunks"] += 1
            result["records_examined"] += len(rows)
            last_id = rows[-1]["id"]
            last_chunk_full = len(rows) == chunk_size
        else:
            # 做满块数停下、而且最后一块还是满的：库里可能还有没做的记录。
            result["stopped_early"] = last_chunk_full
        result["vacuum"] = _vacuum(db_path, conn, disk_free) if vacuum else {
            "done": False, "note": "skipped_by_caller",
            "required_bytes": db_path.stat().st_size, "free_bytes": free}
    finally:
        conn.close()
    result["elapsed_seconds"] = time.monotonic() - started
    return result


def _vacuum(db_path: Path, conn: sqlite3.Connection, disk_free) -> dict:
    """全部块做完以后整理一次碎片。空间不够就跳过；失败不丢已清空的成果。"""
    required = db_path.stat().st_size
    free = (disk_free or (lambda: _free_bytes(db_path)))()
    if free < required:
        return {"done": False, "note": "insufficient_disk_space",
                "required_bytes": required, "free_bytes": free}
    try:
        conn.execute("VACUUM")
    except sqlite3.Error as exc:
        # 已经清空的块都各自提交过了，整理失败不丢成果。
        return {"done": False, "note": "vacuum_failed: %s" % exc,
                "required_bytes": required, "free_bytes": free}
    return {"done": True, "note": None, "required_bytes": required, "free_bytes": free}
