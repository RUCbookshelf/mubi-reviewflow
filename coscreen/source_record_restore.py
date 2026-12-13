"""退回压缩之前的两条维护路：把清空的两份副本填回去，和拿原件整份替换回去。

压缩作业（``source_record_compaction``）会把已激活来源记录的 ``article_json``（工作副本）、
``original_json``（原始副本）清空，读的时候从文献行现建。万一要退回压缩之前，有两条路，
都是维护工具，不接接口、不上页面，今天没有地方调用：

- ``fill_back_copies``：不动别的，只把空着的两列按文献行现建出来、填回去。取数的连接
  条件和现建的办法都照压缩作业和入口的来；压缩时是一列一列清的，填回去也一列一列填，
  只填空着的那一列，原来就存着内容的列一个字节不动。分块（一块一条事务），能中断、
  能重跑：重跑时已经填好的两列都有内容，不在取数范围里。
- ``put_back_original``：拿压缩前留的原件把任务库整份替换回去（「服务器停着的时候手工
  替换」的工具化）。先试探原库没有别人在用，验过原件，把当前库挪到旁边留底，把原件
  **拷贝**一份到原库的位置（原件自己不动），拷完再验一次，不过就把留底挪回来。

两个函数都不删任何别的东西，只动上面点名的文件。不联网、不起线程；原件的位置约定
（同目录 ``<原库文件名>.pre-compaction``）由调用方决定，这里只用参数接收路径。
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from pathlib import Path

from coscreen import review_imports as imports
from coscreen import source_record_backup

#: 一块里要的行：已激活、**至少有一列是空串**的记录。连接条件照压缩作业那条
#: 一字不差（记录自己有文献行取自己那一行，没有才取它链过去的那一行）。
#: 已经填好的记录（两列都有内容）在查询里就排除了，重跑不会再动它们；
#: 暂存的记录不归这个工具管（它们的列本来就有内容），状态在这里就挡住了。
#: 按编号排序、从 ``last_id`` 之后接着取：填过的行不再满足条件，中断以后重跑
#: 正好从没做过的记录接着做。
_FILL_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "r.article_json, r.original_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM workflow_source_records r LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key) "
    "WHERE r.state='active' AND (r.article_json='' OR r.original_json='') AND r.id>? "
    "ORDER BY r.id LIMIT ?")

#: 填回一列的固定字面量语句（数据值走参数绑定）。
_FILL_COLUMN = {
    "article_json": "UPDATE workflow_source_records SET article_json=? WHERE id=?",
    "original_json": "UPDATE workflow_source_records SET original_json=? WHERE id=?",
}

#: 「填不回去」的三种原因（和压缩作业的「建不出来」同三种）。
NO_ARTICLE_ROW = "no_article_row"
UNREADABLE_RAW_JSON = "unreadable_raw_json"
REBUILD_ERROR = "rebuild_error"

#: 结果里各记前几个编号。
_ID_LIMIT = 10

#: 替换时当前库挪去留底的位置（固定、可推算）。
_KEPT_SUFFIX = ".before-put-back"

#: 体检用的两条 PRAGMA（写死，不拼字符串）；「任务库」判定在
#: ``source_record_backup.library_problem``（用 ``quick_check``）。
_PAGE_COUNT = "PRAGMA page_count"
_PAGE_SIZE = "PRAGMA page_size"


def _rebuild(row):
    """现建一份：回 ``(工作副本, 原始副本, 原因)``。

    文献行找不到、``raw_json`` 读不出来、现建时抛了别的错：这条填不回去，
    原因分开记（和压缩作业的「建不出来」同三种），这条不动、不中断。
    """
    if row["zotero_key"] is None:
        return None, None, NO_ARTICLE_ROW
    try:
        working, original = imports.rebuilt_copies(row, row)
    except ValueError:
        # rebuilt_copies 只在 raw_json 读不出来时抛 ValueError。
        return None, None, UNREADABLE_RAW_JSON
    except Exception:
        return None, None, REBUILD_ERROR
    return working, original, None


def fill_back_copies(db_path, *, chunk_size: int = 2000, max_chunks: int | None = None) -> dict:
    """把空着的两列按文献行现建出来、填回去。

    ``db_path`` 是任务库（属主库）文件路径。``chunk_size`` 是每块的记录条数
    （默认 2,000），一块一条 ``BEGIN IMMEDIATE`` 事务，块与块之间不占任何锁。
    ``max_chunks`` 给成整数时做满这么多块就停（结果里 ``stopped_early`` 是
    ``True``），中断续跑用。

    只看「已激活、且至少有一列是空串」的记录：暂存的不动；「原来就存着内容」
    的列一个字节不动；填的文本用入口的同一个序列化函数（``review_imports.dumps``）
    写回。填不回去的记录（文献行找不到、``raw_json`` 读不出来、现建抛错）原样
    不动、按原因数进结果、不中断；没料到的错（写库等）整块回滚、往上抛。

    结果字典能直接存成 JSON：``records_examined`` 看了多少条（至少一列空着的
    已激活记录）、``filled_article_json`` / ``filled_original_json`` 两列各填回
    多少、``unbuildable`` 填不回去多少条（``unbuildable_by_reason`` 按原因分、
    ``unbuildable_ids`` 各记前 10 个编号）、``chunks`` 分了几块、
    ``stopped_early`` 是否做满 ``max_chunks`` 停的、``elapsed_seconds`` 用了多久。
    """
    started = time.monotonic()
    db_path = Path(db_path)
    result = {"records_examined": 0, "filled_article_json": 0, "filled_original_json": 0,
              "unbuildable": 0, "unbuildable_by_reason": {}, "unbuildable_ids": {},
              "chunks": 0, "stopped_early": False}
    conn = sqlite3.connect(db_path, timeout=15, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=15000")
    try:
        last_id = ""
        last_chunk_full = False
        while max_chunks is None or result["chunks"] < max_chunks:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = conn.cursor()
                cursor.row_factory = sqlite3.Row
                rows = cursor.execute(_FILL_ROWS, (last_id, chunk_size)).fetchall()
                if not rows:
                    conn.execute("COMMIT")
                    break
                for row in rows:
                    rid = row["id"]
                    working, original, reason = _rebuild(row)
                    if reason is not None:
                        result["unbuildable"] += 1
                        result["unbuildable_by_reason"][reason] = (
                            result["unbuildable_by_reason"].get(reason, 0) + 1)
                        ids = result["unbuildable_ids"].setdefault(reason, [])
                        if len(ids) < _ID_LIMIT:
                            ids.append(rid)
                        continue
                    rebuilt = {"article_json": working, "original_json": original}
                    # 压缩时是一列一列清的，填回去也一列一列填：只填空着的那一列。
                    for column, blank in (("article_json", not row["article_json"]),
                                          ("original_json", not row["original_json"])):
                        if blank:
                            conn.execute(_FILL_COLUMN[column],
                                         (imports.dumps(rebuilt[column]), rid))
                            result["filled_%s" % column] += 1
                conn.execute("COMMIT")
            except BaseException:
                # 这一整块一条都不留：前面几条已执行的填回一起回滚。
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
            # 做满块数停下、而且最后一块还是满的：库里可能还有没填的记录。
            result["stopped_early"] = last_chunk_full
    finally:
        conn.close()
    result["elapsed_seconds"] = time.monotonic() - started
    return result


def _verify_file(path: Path) -> str | None:
    """一间库文件自己的体检：过「任务库」判定，页数乘页大小正好是文件自己的大小。

    第一条（大小 > 0、``quick_check`` 是 ``ok``、来源记录表在，和留原件、删原件
    用同一个 :func:`source_record_backup.library_problem`——0 字节的空文件、只有
    别的表的小库都进不来）挡住「不是这间任务库」的冒充货；第二条挡住「旁边还有
    没合并的 ``-wal``」的库：替换只拷主文件，会丢掉 ``-wal`` 里最后一段已提交的
    内容，这种文件在这里就当没通过。都过回 ``None``，哪条不过回一句写明原因的
    话（不抛错）。
    """
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        try:
            problem = source_record_backup.library_problem(conn, path.stat().st_size)
            if problem is not None:
                return problem
            page_count = conn.execute(_PAGE_COUNT).fetchone()[0]
            page_size = conn.execute(_PAGE_SIZE).fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return "%s: %s" % (type(exc).__name__, exc)
    actual = path.stat().st_size
    if actual != page_count * page_size:
        return ("size %d does not match page_count %d times page_size %d"
                % (actual, page_count, page_size))
    return None


def put_back_original(db_path, original) -> dict:
    """拿一份原件把任务库整份替换回去（原件自己留着，不挪走）。

    这是「服务器停着的时候手工替换」的工具化：调用方保证没有别的进程在用这个库，
    函数里先试探——对原库拿一次 ``BEGIN IMMEDIATE``，拿不到就回 ``done=False``、
    原因 ``library_in_use``，什么都不动；原库旁边残留的 ``-wal``、``-shm`` 说明
    上一个使用者没退干净，同样不动（原因同 ``library_in_use``）。

    先验原件（过「任务库」判定、页数乘页大小和文件自己的大小一致），验不过回
    ``done=False``、原因 ``original_unverified``，什么都不动。然后：已有的留底
    （``<原库文件名>.before-put-back``）不覆盖，先报 ``previous_copy_left`` 让人
    处理；把当前库挪去留底；把原件**拷贝**一份到原库的位置；拷完在新的原库位置
    上再验一次，不过就把留底挪回来、回 ``done=False``、原因 ``copy_unverified``。

    结果字典能直接存成 JSON：``done`` 换没换成；``reason`` 没换的原因；``detail``
    细节；成功时 ``kept_copy`` 是留底的路径文本、``bytes`` 是新原库位置上那份的
    大小，失败时这两个是 ``None``。
    """
    db_path = Path(db_path)
    original = Path(original)
    kept = db_path.with_name(db_path.name + _KEPT_SUFFIX)

    def refusal(reason: str, detail: str | None = None) -> dict:
        return {"done": False, "reason": reason, "detail": detail,
                "kept_copy": None, "bytes": None}

    if not db_path.is_file():
        raise FileNotFoundError("no library file at %s" % db_path.name)
    # 原库旁边残留的 -wal、-shm：挪走原库之前先确认不存在，存在就不做
    # （试探连接自己会把这些文件清掉，所以这一步放在试探前面）。
    leftovers = [name for name in ("-wal", "-shm")
                 if db_path.with_name(db_path.name + name).exists()]
    if leftovers:
        return refusal("library_in_use",
                       "leftover sidecar files: %s" % ", ".join(leftovers))
    # 先试探：对原库拿一次写锁，拿不到说明有别的进程在用，什么都不动。
    conn = sqlite3.connect(db_path, timeout=1, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=1000")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
    except sqlite3.Error as exc:
        return refusal("library_in_use", "%s: %s" % (type(exc).__name__, exc))
    finally:
        conn.close()
    # 先验原件：验不过什么都不动。
    detail = _verify_file(original)
    if detail is not None:
        return refusal("original_unverified", detail)
    # 留底的位置已经被占着：不覆盖，让人先处理。
    if kept.exists():
        return refusal("previous_copy_left",
                       "a kept copy already exists: %s" % kept.name)
    os.replace(db_path, kept)                      # 当前库挪去留底
    try:
        shutil.copyfile(original, db_path)         # 原件拷贝一份回来（原件自己不动）
    except OSError as exc:
        # 拷贝失败：留底挪回来，当作没做过。
        os.replace(kept, db_path)
        return refusal("copy_unverified", "%s: %s" % (type(exc).__name__, exc))
    detail = _verify_file(db_path)                 # 拷完在新位置上再验一次
    if detail is not None:
        # 不过就把留底挪回来：库里还是替换前那份，留底位置空出来。
        os.replace(kept, db_path)
        return refusal("copy_unverified", detail)
    return {"done": True, "reason": None, "detail": None,
            "kept_copy": str(kept), "bytes": db_path.stat().st_size}
