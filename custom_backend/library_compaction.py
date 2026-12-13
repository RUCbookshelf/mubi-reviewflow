"""任务库整理（压缩作业）的管理员：排一个作业在后台做、记状态和进度、两个接口。

压缩的本体（``coscreen.source_record_compaction``）、压缩前留原件
（``coscreen.source_record_backup``）、格式标记（``coscreen.source_record_format``）
都已各自交付，但产品里还没有任何地方调用它们。本模块就是那个「管理员」：有人说
「给这个任务整理一下任务库」，它在后台排一个作业，一步一步做——

1. **检查**：只读打开任务库，数要处理的记录——已激活、两列至少一列还有内容的。
   自动触发的作业只认**上次压缩以后新进来的**：上次整理到哪一刻、当时清不掉的还剩
   几条，都记在任务库里，留下的那几条再看也还是清不掉，不必每次打开都白跑一遍；
   条数和上次留下的对不上（删过、先暂存后激活的记录带着内容进来了）才整个再看。
   手动触发的作业永远看全部。要处理的是 0 → ``nothing_to_do`` 结束：不留原件、
   不整理碎片，库一个字节不动。
2. **大小**：``auto`` 触发、要处理的条数超过 :data:`AUTO_RECORD_LIMIT` →
   ``needs_manual`` 结束（等用户以后手动点）。``manual`` 不看这个数。
3. **原件**：``source_record_backup.make_backup``（目录里已有验证过的原件时不重拷）。
   结果 ``done`` 不是真 → ``failed``，原因照抄结果里的 ``reason``，不压缩。
4. **压缩**：``compact_source_records``，每提交完一块经进度回调更新进度。库被占着
   （``database is locked``）不算失败：隔几秒从上次停下的地方接着做，连着 6 次
   都锁着才 ``failed``（原因 ``library_busy``）。有人请它让路（:meth:`stand_aside` /
   :meth:`LibraryCompactionJobs.forget_task`）→ 停在块与块之间，状态 ``interrupted``，
   已经做完的块留着。压缩本体回 ``done=False``（比如磁盘在留完原件之后不够压缩）→
   ``failed``，原因照抄结果里的 ``reason``，**不**记「整理到哪一刻」、**不**写残留
   （不然以后自动整理会说没事可做，永远不会再来了）。
5. **核对**：``PRAGMA quick_check`` 不是 ``ok`` → ``failed``（原因
   ``integrity_check``，原件留着）。
6. **完成**：``done``，记下压缩结果里的各个数。

**自动触发的作业，库文件超过** :data:`AUTO_VACUUM_BYTES` **就不整理碎片**（整理
碎片会把整间库锁住一阵，别人的保存要等它做完；只清两列，空间以后手动整理时再还），
压缩结果里写明跳过了；手动触发的作业照旧整理。

- 作业记录只在内存里（按任务目录一份，只留最近几条），不往任务目录写任何状态
  文件；后端重启以后作业表是空的，没做完的作业不会自己续（靠「打开任务时重新
  检查」补上）。
- 全局一个后台守护线程，一次只做一个作业，别的排队；同一个任务同时最多一个
  作业（排队里或在做），又来一个请求不重复排。
- 和后台导入错开：构造时给一个可选的「这个任务现在有没有导入在做」的判断函数
  （按任务目录）；有导入在做 → 作业先不出队，等它做完。
- 对外的进度（接口和 :meth:`LibraryCompactionJobs.status` 给同一份）只有数、
  时间和状态码，**不带任何文献内容**；对不上/建不出来的记录也只给条数，编号
  留给服务端日志。
- ``coscreen.runtime_switches.COMPACT_LIBRARY_ON_OPEN`` 关着的时候排不了任何
  作业：排作业的入口什么都不做，两个接口都回 409 ``library_compaction_disabled``。

**接在产品里的四处**（接线人加的，都有测试）：

- **打开任务**（``custom_backend/main.py`` 的「进度」那个读接口里调
  :meth:`LibraryCompactionJobs.note_task_used`）：「打开」= 这个任务在本进程里第一次
  被读到，或者隔了 :data:`OPEN_GAP_SECONDS` 以上又来读。打开的时候：① 上一次压缩
  成功留下的原件——完成以后第一次打开只在任务库里记一笔，**再**打开才删（删之前
  先核对一遍现在的库过不过「任务库」判定——大小 > 0、``quick_check`` 是 ``ok``、
  来源记录表在，0 字节的空壳、只有别的表的小库都冒充不了；不过就留着）；② 排一个
  ``auto`` 作业（这个任务已经有作业在排队或在做就不排）。
- **导入**（``custom_backend/review_imports_api.py``，:meth:`LibraryCompactionJobs.begin_import`
  / :meth:`LibraryCompactionJobs.end_import`）：导入和整理不同时动一间库。导入开始前先
  扣住这个任务排队里的作业，再等**正在做**的作业做完——同步导入等几秒，后台导入等得久；
  等不完回 409 ``library_compaction_in_progress``，什么都不写。导入做完（没出错）再排
  一个 ``auto`` 作业：新导进来的记录还没压缩，这是最该整理的时候。
- **删除任务**（``custom_backend/main.py``）：先请作业在块与块之间停下来
  （:meth:`LibraryCompactionJobs.stand_aside`），停不下来按「任务有操作进行中」回 409；
  目录挪走以后 :meth:`LibraryCompactionJobs.forget_task`。
- **和后台导入错开**：判断函数由 ``custom_backend/main.py`` 交给管理员。

测试套件里这个开关默认是关的（``build/tests/conftest.py``）：作业会在测试建的库上
真的动手，和用例的断言、临时目录的清理抢时间；专门测它的用例自己打开。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import Depends, HTTPException

from coscreen import runtime_switches
from coscreen import meta_notes
from coscreen import source_record_backup
from coscreen import source_record_compaction
from coscreen.tasks import slugify_screener

logger = logging.getLogger(__name__)

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
NOTHING_TO_DO = "nothing_to_do"
NEEDS_MANUAL = "needs_manual"
FAILED = "failed"
INTERRUPTED = "interrupted"
IDLE = "idle"

#: 未结束的状态（占用着任务、不许重复排）。
UNFINISHED = (QUEUED, RUNNING)

#: 作业经过的阶段。
PHASES = ("check", "size", "backup", "compact", "verify")

#: ``auto`` 触发时「要处理的条数」超过这个数就不做（等用户手动点）；
#: 模块常量，测试里可以换小。
AUTO_RECORD_LIMIT = 50_000

#: ``auto`` 触发时库文件超过这么多字节就不整理碎片（整理碎片会把整间库锁住
#: 一阵，别人的保存要等它做完；只清两列，空间以后手动整理时再还）。
AUTO_VACUUM_BYTES = 400 * 1024 * 1024

#: 「打开任务」怎么算：同一个任务在这个后端进程里第一次被读到算一次；之后隔了这么多
#: 秒以上再被读到，算又打开了一次（页面开着没动、隔一阵回来接着做也算）。
OPEN_GAP_SECONDS = 600.0

#: 压缩本体报「库被占着」时：第一次加上重试，总共最多试这么多次。
_BUSY_ATTEMPTS = 6
#: 两次尝试之间隔几秒。
_BUSY_WAIT_SECONDS = 3.0

#: 每个任务目录在内存里留最近几个作业。
_KEPT_PER_TASK = 8
#: 排队里没轮到的作业再查一次「导入在做」的间隔秒数。
_BUSY_POLL_SECONDS = 0.1

#: 压缩成功以后记在任务库 ``meta`` 表里的两笔（``coscreen.meta_notes``）：整理到哪一刻
#: （那之后进来的记录才算新的）、当时清不掉的还剩几条。
_THROUGH_KEY = "source_record_compacted_through"
_RESIDUE_KEY = "source_record_residue"

#: 要处理的条数：两列至少一列还有内容的已激活记录一共几条、其中创建时刻在上次
#: 整理之后的有几条（查询里排除已经清空的，不读它们的大文本）。
_COUNT_ROWS = ("SELECT COUNT(*), COALESCE(SUM(created_at>?),0) "
               "FROM workflow_source_records "
               "WHERE state='active' AND (article_json<>'' OR original_json<>'')")
#: 压缩做完以后：全部记录里最晚的创建时刻、还带着内容的已激活记录有几条。
_AFTER_PASS = ("SELECT (SELECT MAX(created_at) FROM workflow_source_records), "
               "(SELECT COUNT(*) FROM workflow_source_records "
               "WHERE state='active' AND (article_json<>'' OR original_json<>''))")


class _StandAside(Exception):
    """有人请这个作业让路（删除任务的流程）：在块与块之间停下来。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _key(task_dir: os.PathLike | str) -> str:
    return os.path.normcase(str(task_dir))


def _is_locked(exc: sqlite3.OperationalError) -> bool:
    return "database is locked" in str(exc).lower()


def _interrupt(record: dict, code: str) -> None:
    """把一条还没做完的作业记成「停了」；``code`` 是停下的原因（调用方拿着锁）。"""
    record.update(state=INTERRUPTED, phase=None, finished_at=_now(),
                  error={"code": code, "detail": None})


def in_progress_error() -> HTTPException:
    """409 ``library_compaction_in_progress``：接口和导入的闸门共用这一句。"""
    return HTTPException(409, {"error_code": "library_compaction_in_progress",
                               "message_key": "library_compaction_in_progress",
                               "params": {}})


def owner_db_path(info, user) -> Path:
    """这个任务的属主库：团队任务归负责人，个人任务归本人（按 slug 落在任务目录里）。

    来源记录只存在属主库里。**不**经过 ``runtime.screener_db`` / ``_screener_db``
    （它们会新建库）。
    """
    from coscreen import task_collaboration

    collab = task_collaboration.shared_store_path(info.dir)
    owner = task_collaboration.get_owner(collab, task_id=info.task_id)
    name = str(owner["owner_username"]) if owner is not None else user["username"]
    return info.dir / (slugify_screener(name) + ".db")


def _view(record: dict | None) -> dict:
    """接口和查看函数给同一份：只有数、时间、状态码，不带任何文献内容。"""
    if record is None:
        return {"state": IDLE}
    keys = ("state", "phase", "trigger", "records_total", "records_done",
            "cleared_article_json", "cleared_original_json", "mismatched",
            "unbuildable", "backup_kept", "vacuum", "started_at", "finished_at",
            "error")
    return {key: record.get(key) for key in keys}


class LibraryCompactionJobs:
    """见模块说明。用法：:meth:`schedule` 排一个作业，:meth:`status` 读进度。"""

    def __init__(self, *, busy_check: Callable[[Path], bool] | None = None,
                 backup_free: Callable[[], int] | None = None,
                 compact_chunk_size: int | None = None) -> None:
        self._lock = threading.RLock()
        self._history: dict[str, deque] = {}
        self._pending: deque[str] = deque()
        self._thread: threading.Thread | None = None
        self._busy_check = busy_check
        self._backup_free = backup_free
        self._chunk_size = compact_chunk_size
        self._last_used: dict[str, float] = {}     # 任务号 -> 上一次「打开」的时刻
        self._holds: dict[str, int] = {}           # 任务号 -> 正在进行的导入个数

    # ------------------------------------------------------------------
    # 排队与查询
    # ------------------------------------------------------------------
    def schedule(self, task_dir: Path, *, db_path: Path, task_id: str,
                 trigger: str, auto_limit: int = AUTO_RECORD_LIMIT) -> dict | None:
        """排一个作业。开关关着、或者这个任务已有一个没做完的作业 → ``None``。

        ``trigger`` 是 ``auto``（打开任务的时候、导入做完的时候）或 ``manual``（接口上
        手动点）；``auto_limit`` 只对 ``auto`` 生效（测试里换小）。返回这次作业
        的对外视图；调用方在排不上时回 409 ``library_compaction_in_progress``。
        """
        if not runtime_switches.COMPACT_LIBRARY_ON_OPEN:
            return None
        key = _key(task_dir)
        record = {
            "job_id": uuid.uuid4().hex, "task_id": task_id, "trigger": trigger,
            "state": QUEUED, "phase": None, "records_total": None, "records_done": 0,
            "cleared_article_json": 0, "cleared_original_json": 0, "mismatched": 0,
            "unbuildable": 0, "backup_kept": False, "vacuum": None,
            "started_at": None, "finished_at": None, "error": None,
            "_key": key, "_db_path": str(Path(db_path)), "_auto_limit": int(auto_limit),
            "_aside": False,
        }
        with self._lock:
            history = self._history.setdefault(key, deque(maxlen=_KEPT_PER_TASK))
            if history and history[-1]["state"] in UNFINISHED:
                return None
            history.append(record)
            self._pending.append(key)
            snapshot = _view(record)
            self._ensure_thread()
        return snapshot

    def status(self, task_dir: os.PathLike | str) -> dict:
        """最近一个作业的进度；这个任务（本次后端运行期间）没有作业 → ``idle``。"""
        with self._lock:
            history = self._history.get(_key(task_dir))
            record = history[-1] if history else None
        return _view(record)

    def busy(self, task_dir: os.PathLike | str) -> bool:
        """这个任务有没有没做完的作业（排队里或在做）。"""
        with self._lock:
            history = self._history.get(_key(task_dir))
            record = history[-1] if history else None
            return record is not None and record["state"] in UNFINISHED

    def wait_until_idle(self, timeout: float = 60.0) -> bool:
        """所有的作业都结束了（测试用：等一件事做完；排队里的也算没做完）。"""
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                idle = not any(record["state"] in UNFINISHED
                               for record in self._all_records())
            if idle:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def outcomes(self) -> dict:
        """每个任务最近一次作业的 ``(state, error)``（测试用），按任务目录键。"""
        with self._lock:
            return {key: (history[-1]["state"], history[-1].get("error"))
                    for key, history in self._history.items()}

    def history_of(self, task_dir: os.PathLike | str) -> list:
        """这个任务在内存里的全部作业记录（测试用：断言「只有一个」）。"""
        with self._lock:
            history = self._history.get(_key(task_dir))
            return list(history) if history else []

    def _all_records(self):
        for history in self._history.values():
            yield from history

    # ------------------------------------------------------------------
    # 让路（删除任务的流程调用）
    # ------------------------------------------------------------------
    def stand_aside(self, task_dir: os.PathLike | str, timeout: float) -> bool:
        """请这个任务正在做的作业在块与块之间停下来，等到它停了或超时。

        回了 ``True`` 以后这个模块保证不再碰这个目录（作业已停在 ``interrupted``
        或者本来就没有）。停下时已经做完的块留着（压缩本体一块一个事务）。
        还在排队里的作业没轮到就不用说停：当场记成 ``interrupted``，不用等。
        """
        record = self._latest(task_dir)
        if record is None or record["state"] not in UNFINISHED:
            return True
        with self._lock:
            record["_aside"] = True
            if record["state"] == QUEUED:
                _interrupt(record, "delete_requested")
                return True
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                if record["state"] not in UNFINISHED:
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def forget_task(self, task_dir: os.PathLike | str) -> None:
        """任务目录挪走了：这个任务的作业别再做，记成 ``interrupted``。

        还在排队里的直接标成停了（轮到时直接跳过）；正在做的由块与块之间的
        检查发现，做完的块留着。不写任何文件。
        """
        record = self._latest(task_dir)
        if record is None or record["state"] not in UNFINISHED:
            return
        with self._lock:
            record["_aside"] = True
            if record["state"] == QUEUED:
                _interrupt(record, "task_deleted")

    def _latest(self, task_dir: os.PathLike | str) -> dict | None:
        with self._lock:
            history = self._history.get(_key(task_dir))
            return history[-1] if history else None

    # ------------------------------------------------------------------
    # 接在产品里：打开任务、导入
    # ------------------------------------------------------------------
    def note_task_used(self, info, user) -> None:
        """页面读了「进度」= 有人在看这个任务（``main.py`` 的进度接口每个请求调一次）。

        第一次读到、或者距上一次「打开」隔了 :data:`OPEN_GAP_SECONDS` 以上才算一次
        「打开」。打开时做两件事（见模块说明）：处理上一次压缩留下的原件，排一个
        ``auto`` 作业。这个任务有作业在排队或在做、或者正有导入在动这间库，这次
        就什么都不做（导入做完的时候它自己会排一个作业）。任何一步出错都只记
        日志：读进度不能因为它失败。
        """
        if not runtime_switches.COMPACT_LIBRARY_ON_OPEN:
            return
        task_id = info.task_id
        now = time.monotonic()
        with self._lock:
            last = self._last_used.get(task_id)
            if last is not None and now - last < OPEN_GAP_SECONDS:
                return
            self._last_used[task_id] = now
        try:
            if (self.busy(info.dir) or self._held_for_import(task_id)
                    or self._import_running(info.dir)):
                return
            db_path = owner_db_path(info, user)
            if not self._settle_kept_backup(db_path):
                return  # 库核对不过：这次不去动这间库
            self.schedule(info.dir, db_path=db_path, task_id=task_id, trigger="auto")
        except Exception:  # noqa: BLE001
            logger.warning("library compaction: could not check a task on open",
                           exc_info=True)

    def _settle_kept_backup(self, db_path: Path) -> bool:
        """上一次压缩留下的原件：完成以后第一次打开只记一笔，再打开才删。

        删之前先核对现在的库过不过「任务库」判定（大小 > 0、``quick_check`` 是
        ``ok``、来源记录表在——和留原件、放回原件用同一个
        :func:`source_record_backup.file_problem`：0 字节的空壳、只有别的表的小库
        都冒充不了，尤其 0 字节加残留 ``-wal`` 还能读出记账、像是要走删这一步的
        样子）；不过就留着，记账不动，下次打开再试。原件已经不在了（用户自己
        删的）就把那一笔记账撤掉。回 ``False`` = 库核对不过。
        """
        backup = source_record_backup
        state = backup.kept_note(db_path)
        if state is None:
            return True
        if not backup.backup_path(db_path).is_file():
            backup.forget_note(db_path)
            return True
        if state == backup.BACKUP_KEPT:
            backup.note(db_path, backup.BACKUP_OPENED)
            return True
        problem = backup.file_problem(db_path)
        if problem is not None:
            logger.warning("library compaction: keeping the backup, the library "
                           "did not pass the check (%s)", problem)
            return False
        backup.remove_backup(db_path)
        backup.forget_note(db_path)
        return True

    def begin_import(self, task_id: str, patience: float) -> None:
        """导入开始动这间库之前调（会等，放线程里）：导入和整理不同时动一间库。

        先扣住这个任务排队里的作业（:meth:`hold`），再等**正在做**的作业做完，最多
        ``patience`` 秒。等不完抛 409 ``library_compaction_in_progress``，扣住的那份
        已放开，导入什么都不写。成了以后导入做完必须调 :meth:`end_import`。
        """
        self.hold(task_id)
        try:
            if not self.wait_while_running(task_id, patience):
                raise in_progress_error()
        except BaseException:
            self.release(task_id)
            raise

    def end_import(self, info, user, imported: bool) -> None:
        """导入做完了（成没成都要调）：放开 :meth:`begin_import` 扣住的那份。

        ``imported`` 是真（这次导入没出错）就给这个任务排一个 ``auto`` 作业：新导
        进来的记录还没压缩。出错只记日志，不影响导入自己的结果。
        """
        self.release(info.task_id)
        if not imported:
            return
        try:
            db_path = owner_db_path(info, user)
            self.schedule(info.dir, db_path=db_path, task_id=info.task_id,
                          trigger="auto")
        except Exception:  # noqa: BLE001
            logger.warning("library compaction: could not schedule after an import",
                           exc_info=True)

    def hold(self, task_id: str) -> None:
        """有一次导入开始动这个任务的库了：它排队里的作业先不出队（见 :meth:`release`）。"""
        with self._lock:
            self._holds[task_id] = self._holds.get(task_id, 0) + 1

    def release(self, task_id: str) -> None:
        """:meth:`hold` 的另一半：这个任务的导入少了一个，扣着的作业没了就放行。"""
        with self._lock:
            left = self._holds.get(task_id, 0) - 1
            if left > 0:
                self._holds[task_id] = left
            else:
                self._holds.pop(task_id, None)

    def _held_for_import(self, task_id: str) -> bool:
        return self._holds.get(task_id, 0) > 0

    def _import_running(self, task_dir) -> bool:
        """后台导入在做（判断函数说；函数出错按「不挡」算，只记日志）。"""
        check = self._busy_check
        if check is None:
            return False
        try:
            return bool(check(Path(task_dir)))
        except Exception:  # noqa: BLE001
            logger.warning("library compaction busy-check failed; not holding back",
                           exc_info=True)
            return False

    def wait_while_running(self, task_id: str, patience: float) -> bool:
        """等这个任务**正在做**的作业做完，最多 ``patience`` 秒。

        做完了、或者本来就没有在做的 → ``True``；到点还在做 → ``False``。排队里的
        不算：它们被 :meth:`hold` 扣着，不会在导入中间冒出来。
        """
        deadline = time.monotonic() + patience
        while True:
            with self._lock:
                running = any(record["task_id"] == task_id and record["state"] == RUNNING
                              for record in self._all_records())
            if not running:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)

    # ------------------------------------------------------------------
    # 后台这一侧
    # ------------------------------------------------------------------
    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, name="library-compaction",
                                            daemon=True)
            self._thread.start()

    def _work(self) -> None:
        while True:
            with self._lock:
                key = self._pending[0] if self._pending else None
                record = self._history.get(key)[-1] if key is not None else None
            if record is None or record["state"] != QUEUED:
                if key is not None:
                    # 这个键最新的一条已经不是排队中的（被 forget_task 标停了）：
                    # 从队列里去掉，不看目录。
                    with self._lock:
                        if self._pending and self._pending[0] == key:
                            self._pending.popleft()
                time.sleep(_BUSY_POLL_SECONDS)
                continue
            if self._held_back(record):
                # 这个作业要等导入做完：让到队尾去，别挡着别的任务的作业。
                with self._lock:
                    if self._pending and self._pending[0] == key:
                        self._pending.rotate(-1)
                time.sleep(_BUSY_POLL_SECONDS)
                continue
            with self._lock:
                if self._pending and self._pending[0] == key:
                    self._pending.popleft()
            try:
                self._run(record)
            except BaseException:  # noqa: BLE001 - 后台线程不能死
                logger.exception("library compaction job crashed")
                with self._lock:
                    if record["state"] in UNFINISHED:
                        record.update(state=FAILED, phase=None, finished_at=_now(),
                                      error={"code": "compaction_failed", "detail": None})

    def _held_back(self, record: dict) -> bool:
        """导入在做 → 这个作业先不出队：同步导入由 :meth:`hold` 说，后台导入由判断
        函数说（函数出错按「不挡」算，只记日志）。"""
        if self._held_for_import(record["task_id"]):
            return True
        return self._import_running(record["_key"])

    def _run(self, record: dict) -> None:
        db_path = Path(record["_db_path"])
        with self._lock:
            if record["state"] != QUEUED:
                # 排在队里的时候被请开了（删除任务）：不再启动。
                return
            record.update(state=RUNNING, phase="check", started_at=_now())

        # 1. 检查：只读数一数要处理的条数。没有就结束，库一个字节不动。
        records_total = self._count_pending_records(
            db_path, everything=record["trigger"] == "manual")
        with self._lock:
            record["records_total"] = records_total
            if records_total == 0:
                record.update(state=NOTHING_TO_DO, phase=None, finished_at=_now())
                return

        # 2. 大小：auto 触发、要处理的条数超了 → 等用户手动点。
        with self._lock:
            record["phase"] = "size"
            if record["trigger"] == "auto" and records_total > record["_auto_limit"]:
                record.update(state=NEEDS_MANUAL, phase=None, finished_at=_now())
                return

        # 3. 原件：留不成就不压缩。
        with self._lock:
            record["phase"] = "backup"
        backup = source_record_backup.make_backup(db_path, free=self._backup_free)
        with self._lock:
            record["backup_kept"] = bool(backup.get("done"))
            if not backup.get("done"):
                record.update(state=FAILED, phase=None, finished_at=_now(), error={
                    "code": backup.get("reason") or "backup_failed",
                    "detail": backup.get("detail")})
                return

        # 4. 压缩：库被占着就隔几秒接着做；有人请它让路就停在块与块之间。
        #    自动触发的大库不整理碎片（整理会把整间库锁住一阵），结果里写明。
        with self._lock:
            record["phase"] = "compact"
            skip_vacuum = (record["trigger"] == "auto"
                           and db_path.stat().st_size > AUTO_VACUUM_BYTES)
        try:
            result = self._compact_with_retries(record, db_path, skip_vacuum)
        except _StandAside:
            # 让路的钩子把作业停在了块与块之间：状态已在上面标成 interrupted。
            return
        except sqlite3.OperationalError as exc:
            # 整理碎片前的空间检查等：按 compaction 的失败口径记下来。
            with self._lock:
                record.update(state=FAILED, phase=None, finished_at=_now(), error={
                    "code": "library_busy" if _is_locked(exc) else "compaction_failed",
                    "detail": str(exc)})
            return
        if not result.get("done"):
            # 压缩本体什么都没做成（比如磁盘在留完原件之后不够压缩了）：按失败
            # 结束、原因照抄；不记「整理到哪一刻」、不写残留——不然下一次自动
            # 整理会看到「没有更新的记录」说没事可做，从此再也不会来。
            with self._lock:
                record.update(state=FAILED, phase=None, finished_at=_now(), error={
                    "code": result.get("reason") or "compaction_failed",
                    "detail": None})
            return
        with self._lock:
            record["records_done"] = int(result.get("records_examined", 0))
            record["cleared_article_json"] = int(result.get("cleared_article_json", 0))
            record["cleared_original_json"] = int(result.get("cleared_original_json", 0))
            record["mismatched"] = int(result.get("mismatched", 0))
            record["unbuildable"] = int(result.get("unbuildable", 0))
            record["vacuum"] = result.get("vacuum")

        # 5. 核对：quick_check 不是 ok → 失败（原件留着）。
        with self._lock:
            record["phase"] = "verify"
        check = self._quick_check(db_path)
        if check != "ok":
            with self._lock:
                record.update(state=FAILED, phase=None, finished_at=_now(),
                              error={"code": "integrity_check", "detail": check})
            return

        # 6. 完成。原件留着就先在任务库里记一笔（什么时候删见 note_task_used），记完了
        #    才标 done：标了 done，等的人（删除任务）就当这个作业不再碰这间库。记不上
        #    （很老的库没有那张表）不算压缩失败——原件照留，不自动删。
        if record["backup_kept"]:
            try:
                if not source_record_backup.note(db_path, source_record_backup.BACKUP_KEPT):
                    logger.warning("library compaction: could not note the kept backup")
            except Exception:  # noqa: BLE001
                logger.warning("library compaction: could not note the kept backup",
                               exc_info=True)
        self._note_the_pass(db_path)
        with self._lock:
            record.update(state=DONE, phase=None, finished_at=_now())

    def _count_pending_records(self, db_path: Path, everything: bool = False) -> int:
        """要处理的条数；没有就是 0。

        ``everything``（手动触发）数全部还带着内容的已激活记录。自动触发只认上次
        压缩以后新进来的（见模块说明第 1 步）：任务库里记着上次整理到哪一刻、当时
        清不掉的还剩几条——条数和记的一样、也没有更新的记录，就是 0。
        只读打开，不建库；读不了（表不在的空壳库、坏库）按 0 条算。
        """
        through = residue = None
        if not everything:
            notes = meta_notes.read_notes(db_path, _THROUGH_KEY, _RESIDUE_KEY)
            through, residue = notes[_THROUGH_KEY], notes[_RESIDUE_KEY]
        try:
            conn = sqlite3.connect(
                Path(db_path).resolve().as_uri() + "?mode=ro", uri=True,
                timeout=15)
            try:
                total, newer = conn.execute(_COUNT_ROWS, (through or "",)).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return 0
        total = int(total)
        if everything or total == 0 or through is None or residue is None:
            return total
        try:
            left = int(residue)
        except ValueError:
            return total
        if total == left and int(newer) == 0:
            return 0
        return total

    def _note_the_pass(self, db_path: Path) -> None:
        """压缩做完了：记下整理到哪一刻、清不掉的还剩几条（下次的检查据此少看）。

        记不上（很老的库没有那张表）不算失败：下次的检查整个再看一遍就是。
        """
        try:
            conn = sqlite3.connect(
                Path(db_path).resolve().as_uri() + "?mode=ro", uri=True,
                timeout=15)
            try:
                newest, left = conn.execute(_AFTER_PASS).fetchone()
            finally:
                conn.close()
            written = meta_notes.write_notes(db_path, {_THROUGH_KEY: newest or "",
                                                       _RESIDUE_KEY: int(left)})
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.warning("library compaction: could not note where the pass ended (%s)", exc)
            return
        if not written:
            logger.warning("library compaction: could not note where the pass ended")

    def _compact_with_retries(self, record: dict, db_path: Path,
                              skip_vacuum: bool) -> dict:
        """跑压缩本体；库被占着隔几秒接着做（压缩自己会从停下的地方继续）。

        连着 :data:`_BUSY_ATTEMPTS` 次都锁着才按 ``library_busy`` 失败。有人请它
        让路（:meth:`stand_aside` / :meth:`forget_task`）时钩子在块与块之间把
        作业停掉（做完的块留着），这里把「停了」如实往上传。
        """

        def progress(counts: dict) -> None:
            with self._lock:
                record["records_done"] = int(counts.get("records_done",
                                                        record["records_done"]))
                record["cleared_article_json"] = int(counts.get(
                    "cleared_article_json", record["cleared_article_json"]))
                record["cleared_original_json"] = int(counts.get(
                    "cleared_original_json", record["cleared_original_json"]))

        def gate(_record_id: str) -> None:
            if record.get("_aside"):
                raise _StandAside

        last_error: sqlite3.OperationalError | None = None
        for attempt in range(_BUSY_ATTEMPTS):
            try:
                if self._chunk_size is not None:
                    return source_record_compaction.compact_source_records(
                        db_path, chunk_size=self._chunk_size, record_gate=gate,
                        progress=progress, vacuum=not skip_vacuum)
                return source_record_compaction.compact_source_records(
                    db_path, record_gate=gate, progress=progress, vacuum=not skip_vacuum)
            except _StandAside:
                with self._lock:
                    record.update(state=INTERRUPTED, phase=None, finished_at=_now())
                raise
            except sqlite3.OperationalError as exc:
                if not _is_locked(exc):
                    raise
                last_error = exc
                logger.warning("library compaction hit a busy library (attempt %s)",
                               attempt + 1)
                time.sleep(_BUSY_WAIT_SECONDS)
        raise last_error if last_error is not None else sqlite3.OperationalError(
            "database is locked")

    def _quick_check(self, db_path: Path) -> str:
        """``PRAGMA quick_check`` 的第一行（``ok`` 或损坏描述）。"""
        conn = sqlite3.connect(
            Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        try:
            return str(conn.execute("PRAGMA quick_check").fetchone()[0])
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
def register_library_compaction_routes(app, require_user, *, jobs: LibraryCompactionJobs,
                                       task_or_404, require_task_owner,
                                       task_visible_to) -> None:
    """两个接口（照 ``register_import_job_routes`` 的写法；``main.py`` 里注册）：

    - ``GET /api/tasks/{task_id}/library-compaction``：能看见这个任务的人都能读；
      给最近一个作业的进度，没有 → ``{"state": "idle"}``。
    - ``POST /api/tasks/{task_id}/library-compaction``：手动触发一次（权限照
      ``PUT /api/tasks/{task_id}`` 的属主闸门，不另造一套）。已有没做完的作业 →
      409 ``library_compaction_in_progress``。

    开关 ``COMPACT_LIBRARY_ON_OPEN`` 关着：两个接口都 409
    ``library_compaction_disabled``。
    """

    def _disabled() -> HTTPException:
        return HTTPException(409, {"error_code": "library_compaction_disabled",
                                   "message_key": "library_compaction_disabled",
                                   "params": {}})

    @app.get("/api/tasks/{task_id}/library-compaction")
    def library_compaction_status(task_id: str, user: dict = Depends(require_user)) -> dict:
        if not runtime_switches.COMPACT_LIBRARY_ON_OPEN:
            raise _disabled()
        info = task_or_404(task_id)
        if not task_visible_to(info, user):
            raise HTTPException(403, "Task access denied.")
        return jobs.status(info.dir)

    @app.post("/api/tasks/{task_id}/library-compaction")
    def library_compaction_start(task_id: str, user: dict = Depends(require_user)) -> dict:
        if not runtime_switches.COMPACT_LIBRARY_ON_OPEN:
            raise _disabled()
        info = require_task_owner(task_id, user)
        if jobs.busy(info.dir):
            raise in_progress_error()
        record = jobs.schedule(
            info.dir, db_path=owner_db_path(info, user), task_id=info.task_id,
            trigger="manual")
        if record is None:
            raise in_progress_error()
        return record
