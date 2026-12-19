"""导入在后台做：请求只收文件，立刻回一个任务号；解析、查重、写库在后台做。

原来一次导入是一个请求从头做到尾，文件大的时候要几十秒到几分钟，服务器前面的
反向代理等不了这么久就把连接掐了。页面明说「用后台的方式」时现在这样走：

- 请求里只做两件事：照原来的规矩检查并收下文件（放到任务目录里，不放系统临时
  目录），把这次导入记下来排给后台。然后立刻回 ``202`` 和任务号。
- 后台一条线程按来的先后一次做一个，整个服务器一次也只做一个。同一个任务里不会
  有两次后台导入同时在做，后来的排队。
- 做的还是原来那条管线，结果和同步做法一样；出了错，记下的是同步请求本来会回的
  状态码和那句话。
- 每一次的状态写在任务目录的 ``import_jobs/<任务号>.json``：页面关掉再打开、
  服务器重启之后都看得到。没做完的（排队中、进行中）排前面。
- 服务器重启：上一个进程没做完的如实标成「已中断」。
- 删除任务：后台导入只在碰任务目录的那两段里占着它（收原件那一下、写库那一段），
  比对的那几分钟不占。删除任务先让它让开：正在占着就等一小会儿，等不到就回 409
  （和原来「任务有操作进行中」是一个规矩）；让开之后它不再碰这个目录，等删除那一下
  有了结果：没删成（回 409、任务还在）它接着做；删成了，做到写库那一步发现任务没了
  就停，标成「已中断」。不会把任务目录重新建出来。删除迟迟没有结果（超过一分钟）而
  任务目录还在：这次导入按「任务正在被删除，请稍后重试」报没做成，不说成任务被删。
- 写库前发现文献目录在比对期间变了（别的导入改的）：按最新的库重算一遍，只一次。
  导入历史里只留一行，而且只落定一次（被拒的那一下不把它写成失败；重算的那一遍接着
  用原来那一行，注明重算过）；任务目录里的记录把两遍都记全，清点、排查的时候还看得到第一遍。
- 这个人名下的导入不分任务都能查（:meth:`ImportJobs.notices`）：页面在任何任务上
  都能在上方显示「某个任务正在导入」。这个查询只看内存，不读任务目录。
- 服务器重启截断的那一次：它写过的导入历史那一行要是还写着「准备中」，照实写成没做完
  （:func:`settle_history`）。

开关 ``IMPORT_IN_BACKGROUND``（``coscreen.runtime_switches``）关掉时没人往这里排，
接口照原来的做法在请求里从头做到尾。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from coscreen import import_history, runtime_switches

logger = logging.getLogger(__name__)

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
INTERRUPTED = "interrupted"
UNFINISHED = (QUEUED, RUNNING)

#: 没做完的原因（状态是「已中断」时才有）。
SERVER_RESTARTED = "server_restarted"
TASK_DELETED = "task_deleted"

#: 任务目录里放后台导入的子目录：每一次一个状态文件 ``<任务号>.json``，收下的文件
#: 在同名的子目录里（做完就删：原件已经进了导入历史）。
FOLDER = "import_jobs"
#: 每个任务留多少次已经结束的后台导入（页面重新打开时找回结果用），更早的删掉。
#: 清理在新的一次开始之前做，所以连刚做完的那一次算上最多 21 条；页面每次只列 20 条。
_KEPT_ENDED = 20
#: 内存里记住多少次（读状态不用每次都读文件）。
_KEPT_IN_MEMORY = 256
#: 任务目录被告知要挪走（删除任务）时，后台导入最多等它多久出结果。删除那一下通常不到
#: 一秒；有读请求没做完、或者目录很大，也就几秒到几十秒。等过这么久目录还在，说明删除
#: 悬着没有结果、任务没有被删掉：这次导入按出错报（「任务正在被删除」），不按「任务被删」。
_ASIDE_PATIENCE = 60.0


class Interrupted(Exception):
    """这次导入没做完：不是出错，是任务目录要挪走或者已经不在了。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------
# 任务目录的占用登记：谁正在任务目录里干活，哪个任务目录被告知要挪走
# ---------------------------------------------------------------------------
_REGISTRY_LOCK = threading.Lock()
_HOLDING: dict[str, int] = {}       # 任务目录 -> 正在占着它的有几处
_ASIDE: set[str] = set()            # 被告知要挪走的任务目录
#: 这个进程正在做的（排队中或进行中）。启动时的扫描靠它认出哪些不是上一个进程留下的。
_LIVE: set[str] = set()


def _key(folder: os.PathLike | str) -> str:
    return os.path.normcase(str(folder))


def folder_of(task_dir: os.PathLike | str) -> Path:
    return Path(task_dir) / FOLDER


def state_path(task_dir: os.PathLike | str, job_id: str) -> Path:
    return folder_of(task_dir) / f"{job_id}.json"


def uploads_path(task_dir: os.PathLike | str, job_id: str) -> Path:
    return folder_of(task_dir) / job_id


def _is_job_id(value: object) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def stand_aside(task_dir: os.PathLike | str, timeout: float) -> bool:
    """任务目录要挪走（删除任务、彻底删除）：后台导入从现在起不再碰这个目录。

    正在占着它的等它放开（写库那一段）。返回是不是等到了；没等到就还有一段没写完，
    这时候不能挪目录，调用方按「任务有操作进行中」回绝。挪完了或者没挪成，调用方
    都要调 :func:`resume`。
    """
    key = _key(task_dir)
    with _REGISTRY_LOCK:
        _ASIDE.add(key)
    deadline = time.monotonic() + timeout
    while True:
        with _REGISTRY_LOCK:
            if key not in _HOLDING:
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def resume(task_dir: os.PathLike | str) -> None:
    """任务目录又可以用了（没挪成），或者已经挪走了。"""
    with _REGISTRY_LOCK:
        _ASIDE.discard(_key(task_dir))


def _release(key: str) -> None:
    with _REGISTRY_LOCK:
        left = _HOLDING.get(key, 0) - 1
        if left > 0:
            _HOLDING[key] = left
        else:
            _HOLDING.pop(key, None)


def _write(path: Path, record: dict) -> bool:
    """把一次导入的状态写进任务目录（写临时文件再整个替换）。

    目录被告知要挪走、或者已经不在了就不写；这里也从不建目录。写的那一下记在占用
    登记里，删除任务会等它写完。
    """
    key = _key(path.parent.parent)
    with _REGISTRY_LOCK:
        if key in _ASIDE or not path.parent.is_dir():
            return False
        _HOLDING[key] = _HOLDING.get(key, 0) + 1
    temp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    try:
        temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        # Windows 读者刚打开旧状态时可能拒绝替换。只重试同一份临时文件，合计最多等 70 毫秒。
        for attempt in range(4):
            try:
                temp.replace(path)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 3:
                    raise
                time.sleep(0.01 * 2 ** attempt)
        return True
    except (OSError, TypeError, ValueError):
        logger.warning("could not keep the state of import %s", path.stem, exc_info=True)
        return False
    finally:
        _release(key)
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _read(path: Path) -> dict | None:
    """读回一次导入的状态（没有、坏了、样子不对都当没有：一条坏记录不能让接口出错）。"""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("status") not in (QUEUED, RUNNING, DONE, FAILED, INTERRUPTED):
        return None
    return record


def _interrupt(record: dict, reason: str) -> dict:
    record.update(status=INTERRUPTED, reason=reason, finished_at=_now())
    return record


def _drop_uploads(task_dir: os.PathLike | str, record: dict) -> None:
    """一次已经结束的后台导入：收下的文件跟着删掉。

    做完了，原件已经进了导入历史；没做完（出错、中断），要重新导入，留下的这份没用。
    目录已经不在（任务删掉了）、或者正被告知要挪开，就什么都不做：删不掉的那份等这个
    任务再被读到的时候删（从回收站恢复回来就是这条路）。
    """
    if record["status"] in UNFINISHED:
        return
    with _REGISTRY_LOCK:
        told_to_move = _key(task_dir) in _ASIDE
    if told_to_move:
        return
    try:
        shutil.rmtree(uploads_path(task_dir, record["job_id"]), ignore_errors=True)
    except OSError:
        logger.warning("could not drop the uploaded files of import %s", record["job_id"], exc_info=True)


#: 服务器重启把一次导入拦腰截断时，写进导入历史那一行的话。
RESTART_NOTE = "服务器重启，这次导入没有做完；请重新导入。"


def settle_history(task_dir: Path, record: dict) -> bool:
    """没做完就停了的后台导入（服务器重启）：导入历史里它的那一行要是还写着「准备中」，
    照实写成没做完。已经落定的行不动（做完之后、记下来之前重启的那种，行里是做完了的
    结果）。返回改没改。"""
    history_id = record.get("history_id")
    if not history_id:
        return False
    note = {"status": "failed", "error": RESTART_NOTE, "interrupted": record.get("reason")}
    if record.get("attempt", 1) > 1:
        note["rechecked"] = dict(import_history.MATCHED_AGAIN)
    try:
        return import_history.settle_unfinished_import(
            import_history.task_history_path(task_dir), history_id, note)
    except Exception:  # noqa: BLE001 - 启动时的清理不能拦住服务器
        logger.warning("could not settle the history row of import %s", record["job_id"], exc_info=True)
        return False


def interrupted_by_restart(tasks_root: os.PathLike | str) -> int:
    """服务器启动时调用一次：上一个进程没做完的后台导入如实标成「已中断」。

    这个进程正在做的不动。收下的文件跟着删掉：这次导入没有完成，要重新导入。
    返回标了几次。这里出的任何错都只记日志，不能让服务器起不来。

    已经结束的那些也顺手看一眼：收下的文件本该做完就删，个别路子上漏下的（任务删掉
    以后又从回收站恢复回来）在这里删掉。
    """
    marked = 0
    try:
        task_dirs = [entry for entry in Path(tasks_root).iterdir() if entry.is_dir()]
    except OSError:
        return 0
    for task_dir in task_dirs:
        try:
            paths = sorted(folder_of(task_dir).glob("*.json"))
        except OSError:
            continue
        for path in paths:
            try:
                record = _read(path)
                if not record or record["job_id"] in _LIVE:
                    continue
                if record["status"] in UNFINISHED:
                    if not _write(path, _interrupt(record, SERVER_RESTARTED)):
                        continue
                    marked += 1
                    settle_history(task_dir, record)
                _drop_uploads(task_dir, record)
            except Exception:  # noqa: BLE001 - 启动时的清理不能拦住服务器
                logger.exception("could not mark the interrupted import %s", path)
    return marked


# ---------------------------------------------------------------------------
# 交给导入管线的那三个钩子
# ---------------------------------------------------------------------------
_BINDING = threading.local()


class FolderHooks:
    """``ImportRuntime.process`` 要碰任务目录的时候调用。

    只有后台线程里做的那一次导入才真的做事：哪一次导入正在这个线程里做，记在
    线程自己那里（:meth:`ImportJobs._run` 干活之前放进去）。同步的导入在别的线程
    里，这里查不到，三个钩子就什么都不做。
    """

    def hold(self, _task_id: str) -> None:
        running = getattr(_BINDING, "job", None)
        if running is not None:
            running.hold()

    def release(self, _task_id: str) -> None:
        running = getattr(_BINDING, "job", None)
        if running is not None:
            running.release()

    def available(self, _task_id: str) -> bool:
        running = getattr(_BINDING, "job", None)
        return running.available() if running is not None else True

    def history_saved(self, history_id: str) -> None:
        """管线把这次导入的原件记进了导入历史（带来那一行的编号）。"""
        running = getattr(_BINDING, "job", None)
        if running is not None:
            running.history_saved(history_id)

    def history_id(self) -> str | None:
        """这一遍用的导入历史那一行（同步导入、别的入口都是 ``None``）。"""
        running = getattr(_BINDING, "job", None)
        return running.history_id if running is not None else None


class _Running:
    """后台线程正在做的一次导入：管线通过它知道自己什么时候占着任务目录。"""

    def __init__(self, jobs: "ImportJobs", record: dict, task_dir: Path) -> None:
        self.jobs, self.record, self.task_dir = jobs, record, Path(task_dir)
        self._held = False
        self._lost = False                              # 已经按「任务被删」放弃了
        self.history_id: str | None = None

    def _enter(self, take: bool) -> bool:
        """任务目录能不能碰（``take`` 时顺手占上）。正被告知要挪开，就等那一下有了结果。

        删除任务被回绝（目录挪不动、还有读请求没做完）：任务还在原处，这次导入等一下
        接着做。目录真的挪走了、这次导入已经被标成停了（删除成功之后就是这么标的）：
        不能碰，以后也不再等。等了很久删除还没有结果（超过 :data:`_ASIDE_PATIENCE`）而
        任务目录还在：任务没有被删掉，不能按「任务被删」算；抛出「任务正在被删除」，
        这次导入照出错报，之后也不再等。
        """
        key = _key(self.task_dir)
        give_up = time.monotonic() + _ASIDE_PATIENCE
        while True:
            with _REGISTRY_LOCK:
                if key not in _ASIDE:
                    if not self.task_dir.is_dir():
                        return False
                    if take:
                        _HOLDING[key] = _HOLDING.get(key, 0) + 1
                    return True
            if self._lost:
                return False
            if self.jobs.status_of(self.record["job_id"]) != RUNNING:
                self._lost = True
                return False
            if time.monotonic() >= give_up:
                self._lost = True
                if self.task_dir.is_dir():
                    # 和删除进行中时别的请求得到的回话是同一句（见 main.TaskLockMiddleware）。
                    raise HTTPException(409, "任务正在被删除，请稍后重试。")
                return False
            time.sleep(0.01)

    def hold(self) -> None:
        """从现在起要碰任务目录了。目录挪走了、这次导入已经停了，才不碰。"""
        if self._held:
            return
        if not self._enter(take=True):
            raise Interrupted(TASK_DELETED)
        self._held = True

    def release(self) -> None:
        """这一段做完了，放开任务目录。没有占着就什么都不做。"""
        if self._held:
            self._held = False
            _release(_key(self.task_dir))

    def available(self) -> bool:
        """任务目录能不能碰：正被告知要挪开，就等那一下有了结果再回答。"""
        return self._enter(take=False)

    def history_saved(self, history_id: str) -> None:
        """这一遍把原件记进了导入历史的哪一行：重算的那一遍要接着用这一行。也记在这次
        导入的记录里（马上写下来）：服务器中途重启的话，启动的时候靠它找到那一行。"""
        self.history_id = history_id
        self.record["history_id"] = history_id
        self.jobs._save(self.task_dir, dict(self.record))


# ---------------------------------------------------------------------------
# 记录
# ---------------------------------------------------------------------------
def new_record(task_id: str, user: dict, *, task_name: str = "", progress_id: str | None,
               batch: bool, hold_for_replacement: bool) -> dict:
    """一次新的后台导入：已收下文件、排着队。``progress_id`` 是页面带来的那个进度编号。

    ``attempts`` 一遍一项：第一遍被拒（目录变了）还是照常做完，都在任务目录的记录里
    留着；``attempt`` 是现在跑到第几遍。
    """
    return {"job_id": str(uuid.uuid4()), "task_id": task_id, "user_id": str(user["user_id"]),
            "task_name": task_name or task_id,
            "progress_id": progress_id or None, "status": QUEUED, "phase": QUEUED, "percent": 0,
            "created_at": _now(), "started_at": None, "finished_at": None,
            "files": [], "batch": bool(batch), "hold_for_replacement": bool(hold_for_replacement),
            "attempt": 1, "attempts": [], "result": None, "error": None, "reason": None}


def _stored(record: dict) -> dict:
    """写进文件的那一份：不带只在内存里用的东西。是谁的原样留着（重启之后还只给那个人看）。"""
    return {key: value for key, value in record.items() if not key.startswith("_")}


def _dump(record: dict) -> dict:
    """交给接口的那一份：不带只在内存里用的东西，也不带是谁的。"""
    return {key: value for key, value in record.items()
            if not key.startswith("_") and key != "user_id"}


def view(record: dict, progress: dict | None = None) -> dict:
    """接口回给页面的那一份。进行中的那一次带上原来那几个进度打点。

    百分比只升不降：写库前发现目录变了、重算一遍的时候，进度停在原地不退回去。
    """
    shown = _dump(record)
    if shown["status"] != RUNNING:
        return shown
    phase, percent = record["phase"], int(record["percent"])
    if progress and progress.get("task_id") == record["task_id"]:
        phase = progress.get("phase") or phase
        percent = max(percent, int(progress.get("percent") or 0))
        for key in ("completed", "total"):
            if key in progress:
                shown[key] = progress[key]
    if record["attempt"] > 1 and phase != "complete":
        phase = "recheck"
    shown["phase"], shown["percent"] = phase, max(0, min(100, percent))
    return shown


def notice_view(record: dict) -> dict:
    """给「这个人名下的导入」那个查询用的：不带导入报告和逐遍的明细，页面只画一行字。"""
    shown = view(record)
    shown.pop("result", None)
    shown.pop("attempts", None)
    return shown


def error_of(app, exc: BaseException, path: str) -> tuple[int, object]:
    """出了错：同步的请求本来会怎么回（状态码和回的那份内容），这里照原样算出来。

    用的是应用自己登记的出错处理函数，和同步请求走的是同一批：接口上回绝的
    状态码和那句话、上传检查的 413 / 415、其余的错一律 500 和通用文案。
    """
    handler = None
    for cls in type(exc).__mro__:
        found = app.exception_handlers.get(cls)
        if found is not None:
            handler = found
            break
    if handler is None:
        return 500, {"detail": "Internal Server Error"}
    request = Request({"type": "http", "method": "POST", "path": path, "query_string": b"",
                       "headers": [], "scheme": "http", "server": ("127.0.0.1", 80),
                       "client": ("127.0.0.1", 0)})
    response = asyncio.run(handler(request, exc))
    try:
        body = json.loads(response.body)
    except ValueError:
        body = {"detail": response.body.decode("utf-8", "replace")}
    return response.status_code, body


class ImportJobs:
    """见模块说明。用法：:meth:`start` 排一次导入，:meth:`get` / :meth:`recent` 读。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: OrderedDict[str, dict] = OrderedDict()    # 任务号 -> 记录（最近用过的）
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._busy = 0                                       # 排着队和正在做的合在一起
        self._app = None                                     # 算出错的话要用（登记接口时给）

    def status_of(self, job_id: str) -> str | None:
        with self._lock:
            record = self._jobs.get(job_id)
            return record["status"] if record is not None else None

    def stand_aside(self, task_dir: os.PathLike | str, timeout: float) -> bool:
        """:func:`stand_aside`（删除任务的流程调用，见模块里的说明）。"""
        return stand_aside(task_dir, timeout)

    def resume(self, task_dir: os.PathLike | str) -> None:
        """:func:`resume`。"""
        resume(task_dir)

    # ------------------------------------------------------------------
    # 请求这一侧
    # ------------------------------------------------------------------
    def start(self, task_dir: Path, record: dict, work: Callable[[_Running], dict]) -> None:
        """文件已经收好：记下这次导入，排给后台。``work`` 在后台线程里做解析到写库。

        只有这里会建 ``import_jobs`` 目录（请求还在处理中，删除任务这时候进不来）；
        之后的写入都不建目录。
        """
        job_id = record["job_id"]
        record["_task_dir"], record["_work"] = str(task_dir), work
        folder_of(task_dir).mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._jobs[job_id] = record
            self._busy += 1
            _LIVE.add(job_id)
            copy = dict(record)
        self._save(task_dir, copy)
        self._prune(task_dir, keep=job_id)
        with self._lock:
            self._queue.put(job_id)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="import-jobs", daemon=True)
                self._thread.start()

    def get(self, task_dir: Path, job_id: str) -> dict | None:
        """一次导入的记录（内存里有就用内存里的，没有再读文件）。没有就是 ``None``。

        导入号是别的任务的（同一个人在两个任务里各导过一次，拿 A 的号到 B 的
        地址上来查）：内存里有也不算这个任务的，和没有一样。

        文件里写着没做完、可这个进程并没有在做它：那是上一个进程留下的（服务器重启
        过），如实当成「已中断」。

        读到一次已经结束的，顺手把它收下的文件删掉（做完就删；个别路子上漏下的，比如
        任务删掉以后又从回收站恢复回来，在这里补上）。
        """
        if not _is_job_id(job_id):
            return None
        with self._lock:
            record = self._jobs.get(job_id)
            if record is not None:
                if record.get("_task_dir") != str(task_dir):
                    return None
                self._jobs.move_to_end(job_id)
        if record is not None:
            _drop_uploads(task_dir, record)
            return record
        record = _read(state_path(task_dir, job_id))
        if record is None:
            return None
        with self._lock:
            self._remember(record, task_dir)
            live = record["job_id"] in _LIVE
        if not live:
            if record["status"] in UNFINISHED:
                self._save(task_dir, _interrupt(record, SERVER_RESTARTED))
                settle_history(task_dir, record)
            _drop_uploads(task_dir, record)
        return record

    def recent(self, task_dir: Path, *, user_id: str | None = None, limit: int = 20) -> list[dict]:
        """这个任务最近的后台导入：没做完的排前面（先来的在前），其余新的在前。

        ``user_id`` 给了就只看这个人的。
        """
        try:
            names = sorted(path.stem for path in folder_of(task_dir).glob("*.json"))
        except OSError:
            names = []
        rows = [record for name in names
                if (record := self.get(task_dir, name)) is not None
                and (user_id is None or record.get("user_id") == user_id)]
        unfinished = sorted((row for row in rows if row["status"] in UNFINISHED),
                            key=lambda row: row["created_at"])
        ended = sorted((row for row in rows if row["status"] not in UNFINISHED),
                       key=lambda row: row["created_at"], reverse=True)
        return unfinished[:limit] + ended[:max(0, limit - len(unfinished))]

    def retry_started(self, task_dir: Path, record: dict, progress: dict | None,
                      error: dict | None = None) -> None:
        """写库前发现目录变了，按最新的库重算一遍：记一笔，进度停在原地不退回去。

        ``error`` 是第一遍被拒时同步请求本来会回的状态码和那句话：任务目录里的记录
        把两遍都记全（给人看的导入历史只留一行，见 :mod:`custom_backend.review_imports_api`）。
        """
        now = _now()
        with self._lock:
            record["attempt"] += 1
            record["phase"] = "recheck"
            if progress:
                record["percent"] = max(record["percent"], int(progress.get("percent") or 0))
            if record["attempts"]:
                record["attempts"][-1].update(finished_at=now, outcome="catalogue_changed", error=error)
            record["attempts"].append({"attempt": record["attempt"], "started_at": now,
                                       "finished_at": None, "outcome": None, "error": None})
            copy = dict(record)
        self._save(task_dir, copy)

    def note(self, job_id: str | None, phase: str, percent: int) -> None:
        """管线报告进度（进度打点每回都叫一声）。哪条线程报的都算数：按导入编号找到内存里
        进行中的那一条记下（后台线程在做的那次、收文件时请求线程报的那几笔，一样记），
        别的任务的页面不读文件也看得到它进行到哪了。百分比只升不降。"""
        if not job_id:
            return
        with self._lock:
            record = next((row for row in self._jobs.values()
                           if row["status"] == RUNNING and row.get("progress_id") == job_id), None)
            if record is not None:
                record["phase"], record["percent"] = phase, max(record["percent"], int(percent))

    def notices(self, user_id: str, *, since: str | None = None, limit: int = 50) -> list[dict]:
        """这个人名下的后台导入，不分任务：排队中和进行中的；给了 ``since``（一个时刻）
        再加上那之后做完或失败的。没做完的排前面。

        只看内存里记着的那些（这个进程经手的），不读任务目录：没有导入在进行的时候
        这个查询很轻。上一个进程留下的这里没有，打开那个任务的导入页时才看得到。
        """
        with self._lock:
            mine = [notice_view(record) for record in self._jobs.values()
                    if record.get("user_id") == user_id and (
                        record["status"] in UNFINISHED
                        or (since is not None and record["status"] in (DONE, FAILED)
                            and (record.get("finished_at") or "") >= since))]
        unfinished = sorted((row for row in mine if row["status"] in UNFINISHED),
                            key=lambda row: row["created_at"])
        ended = sorted((row for row in mine if row["status"] not in UNFINISHED),
                       key=lambda row: row.get("finished_at") or "", reverse=True)
        return unfinished[:limit] + ended[:max(0, limit - len(unfinished))]

    def working_on_history(self, task_id: str, history_id: str) -> bool:
        """这个任务的导入历史里这一行，正有一次后台导入在往里写（还没落定）。"""
        with self._lock:
            return any(record["status"] == RUNNING and record.get("task_id") == task_id
                       and record.get("history_id") == history_id
                       for record in self._jobs.values())

    def unfinished_for(self, task_dir: os.PathLike | str) -> bool:
        """这个任务有没有后台导入没做完（排队里或在做）。只看内存里记着的，不读文件。

        压缩作业用它错开（``custom_backend.library_compaction``）：导入在做，作业先不出队。
        """
        wanted = os.path.normcase(str(task_dir))
        with self._lock:
            return any(record["status"] in UNFINISHED
                       and os.path.normcase(str(record.get("_task_dir"))) == wanted
                       for record in self._jobs.values())

    def forget_task(self, task_dir: Path) -> None:
        """任务目录挪走了：这个任务没做完的后台导入标成「已中断」，记在内存里的不要了。

        目录已经不在了，所以不写文件。后台手上还没轮到的那一次轮到时直接跳过；正在
        比对的那一次做到写库之前发现这次导入已经停了，也就停了。
        """
        with self._lock:
            for record in self._jobs.values():
                if record.get("_task_dir") == str(task_dir) and record["status"] in UNFINISHED:
                    _interrupt(record, TASK_DELETED)

    def outcome_of(self, job_id: str) -> tuple[str, str | None] | None:
        """这一次的状态和原因（测试用）。内存里没有就是 ``None``。"""
        with self._lock:
            record = self._jobs.get(job_id)
            return (record["status"], record.get("reason")) if record is not None else None

    def forget(self, job_id: str) -> None:
        """当作重启过了：内存里不记得这一次，也不算这个进程正在做（测试用；文件里写着的还在）。"""
        with self._lock:
            self._jobs.pop(job_id, None)
            _LIVE.discard(job_id)

    def idle(self) -> bool:
        """后台手上没有要做的（测试用：等一件事做完）。"""
        with self._lock:
            return self._busy == 0

    def wait_until_idle(self, timeout: float = 60.0) -> bool:
        deadline = time.monotonic() + timeout
        while not self.idle():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def _remember(self, record: dict, task_dir: Path) -> None:
        record["_task_dir"] = str(task_dir)
        with self._lock:
            self._jobs[record["job_id"]] = record
            self._jobs.move_to_end(record["job_id"])
            while len(self._jobs) > _KEPT_IN_MEMORY:
                self._jobs.popitem(last=False)

    def _save(self, task_dir: Path, record: dict) -> None:
        _write(state_path(task_dir, record["job_id"]), _stored(record))

    def _prune(self, task_dir: Path, *, keep: str) -> None:
        """已经结束的只留最近那几次，更早的状态文件删掉。"""
        ended = [row for row in self.recent(task_dir, limit=10 ** 6)
                 if row["status"] not in UNFINISHED and row["job_id"] != keep]
        for record in ended[_KEPT_ENDED:]:
            try:
                state_path(task_dir, record["job_id"]).unlink()
            except OSError:
                logger.warning("could not drop the state of import %s", record["job_id"], exc_info=True)
            with self._lock:
                self._jobs.pop(record["job_id"], None)

    # ------------------------------------------------------------------
    # 后台这一侧
    # ------------------------------------------------------------------
    def _work(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._run(job_id)
            except BaseException:  # noqa: BLE001 - 后台线程不能死
                logger.exception("background import crashed")

    def _run(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None or record["status"] != QUEUED:
                self._busy = max(0, self._busy - 1)
                return
            record.update(status=RUNNING, phase="parse", percent=2, started_at=_now())
            record["attempts"] = [{"attempt": 1, "started_at": record["started_at"],
                                   "finished_at": None, "outcome": None, "error": None}]
            task_dir, work = Path(record["_task_dir"]), record["_work"]
            copy = dict(record)
        try:
            self._save(task_dir, copy)
            running = _Running(self, record, task_dir)
            _BINDING.job = running
            try:
                if not running.available():
                    raise Interrupted(TASK_DELETED)
                result = jsonable_encoder(work(running))
                with self._lock:
                    record.update(status=DONE, phase="complete", percent=100, result=result,
                                  finished_at=_now())
            except Interrupted as exc:
                with self._lock:
                    _interrupt(record, exc.reason)
            except BaseException as exc:  # noqa: BLE001 - 记下来，页面照原样看到
                self._failed(record, exc)
            finally:
                _BINDING.job = None
        finally:
            with self._lock:
                if record["attempts"]:
                    record["attempts"][-1].update(finished_at=record["finished_at"],
                                                  outcome=record["status"])
                copy = dict(record)
                self._busy = max(0, self._busy - 1)
                _LIVE.discard(job_id)
        self._save(task_dir, copy)
        _drop_uploads(task_dir, copy)

    def _failed(self, record: dict, exc: BaseException) -> None:
        """出错了：记下同步的请求本来会回的状态码和那句话（算不出来就按 500 算）。"""
        # 先移走目录，稍后才由 forget_task 登记中断。解析器可能已经把找不到文件转成别的错误。
        folder = Path(record["_task_dir"])

        def _task_moved() -> bool:
            # 只申请了删除还不能算中断。不要等删除方，也不同时持有两把锁。
            with _REGISTRY_LOCK:
                return _key(folder) in _ASIDE and not folder.is_dir()

        moved = _task_moved()
        with self._lock:
            if record["status"] == INTERRUPTED:
                return
            if moved:
                _interrupt(record, TASK_DELETED)
                return
        try:
            status, body = error_of(self._app, exc, f"/api/tasks/{record['task_id']}/import")
        except Exception:  # noqa: BLE001
            logger.exception("could not describe the failure of import %s", record["job_id"], exc_info=True)
            status, body = 500, {"detail": "服务暂时无法完成请求，请稍后重试。"}
        # 生成错误说明期间也可能移走目录，写入失败之前再查一次。
        moved = _task_moved()
        with self._lock:
            if record["status"] == INTERRUPTED:
                return
            if moved:
                _interrupt(record, TASK_DELETED)
                return
            record.update(status=FAILED, phase="error", percent=100,
                          error={"status": status, "body": body}, finished_at=_now())


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
def register_import_job_routes(app, require_user, *, jobs: ImportJobs, runtime, receive_upload,
                               parse_stored, task_or_404, progress_path) -> None:
    """后台导入的接口：``POST /import``、``/import-batch`` 带 ``in_background`` 时进来的
    那个入口（挂在 ``app.state.start_background_import``），查一次和查最近几次的两个路由。

    ``progress_path`` 指到原来那几个进度打点写的文件（``main._import_progress_path``）。
    """
    jobs._app = app

    def progress_of(job_id):
        if not job_id:
            return None
        try:
            return json.loads(progress_path(job_id).read_text(encoding="utf-8"))
        except (HTTPException, OSError, ValueError, TypeError):
            return None

    async def start(task_id, user, files, *, batch, source_ids, job_id, screener,
                    search_run_id=None, hold_for_replacement=False) -> JSONResponse:
        """后台做法的前一半，在请求里做：检查、收下文件、排队，然后立刻回话。"""
        info = task_or_404(task_id)
        record = new_record(info.task_id, user, task_name=getattr(info, "display_name", "") or info.task_id,
                            progress_id=job_id, batch=batch, hold_for_replacement=hold_for_replacement)
        uploads = uploads_path(info.dir, record["job_id"])
        uploads.mkdir(parents=True)
        try:
            received = await runtime.receive(info.task_id, user, files, batch=batch, source_ids=source_ids,
                                             job_id=record["progress_id"], screener=screener, folder=uploads,
                                             receive_upload=receive_upload)
        except BaseException:
            shutil.rmtree(uploads, ignore_errors=True)
            raise
        record["files"] = [{"name": item["name"], "size": item["size"]} for item in received]

        def before_retry(refused) -> None:
            try:
                status, body = error_of(app, refused, f"/api/tasks/{info.task_id}/import")
            except Exception:  # noqa: BLE001 - 记不下第一遍的话也不能让重算做不成
                logger.exception("could not describe the refused attempt of import %s", record["job_id"])
                status, body = 500, {"detail": "Internal Server Error"}
            jobs.retry_started(info.dir, record, progress_of(record["progress_id"]),
                               error={"status": status, "body": body})

        jobs.start(info.dir, record, lambda running: runtime.run_stored(
            info.task_id, user, received, batch=batch, job_id=record["progress_id"], screener=screener,
            search_run_id=search_run_id, hold_for_replacement=hold_for_replacement,
            parse_stored=parse_stored, before_retry=before_retry))
        # 页面切换任务可能中止读取正文。响应头也带上服务器分配的编号。
        return JSONResponse(
            status_code=202,
            headers={"X-ReviewFlow-Import-Job-Id": record["job_id"]},
            content={
                "job_id": record["job_id"], "status": record["status"],
                "status_url": f"/api/tasks/{info.task_id}/import-jobs/{record['job_id']}",
            },
        )

    app.state.start_background_import = start

    @app.get("/api/import-jobs")
    def import_job_notices(since: str | None = Query(default=None, max_length=40),
                           user: dict = Depends(require_user)) -> dict:
        """这个人名下的后台导入，不分任务：排队中和进行中的，加上 ``since``（一个时刻）
        之后做完或失败的。页面在任何任务上都靠它在上方显示「某个任务正在导入」。

        只看内存，不读任务目录；开关关着时什么都不回。
        """
        if not runtime_switches.IMPORT_IN_BACKGROUND:
            return {"jobs": []}
        return {"jobs": jobs.notices(str(user["user_id"]), since=since)}

    @app.get("/api/tasks/{task_id}/import-jobs")
    def import_jobs(task_id: str, limit: int = Query(20, ge=1, le=100),
                    user: dict = Depends(require_user)) -> dict:
        """最近的后台导入：没做完的排前面。页面重新打开时靠它找回进行中的那一次，
        进行中的那一次带上它此刻的进度（不然页面先画出开始时的 2%，再跳回去）。"""
        info = task_or_404(task_id)
        return {"jobs": [view(record, progress_of(record.get("progress_id"))) for record in
                         jobs.recent(info.dir, user_id=str(user["user_id"]), limit=limit)]}

    @app.get("/api/tasks/{task_id}/import-jobs/{job_id}")
    def import_job(task_id: str, job_id: str, user: dict = Depends(require_user)) -> dict:
        """一次后台导入的状态、进度和结果（只给发起它的那个人看）。

        任务删掉以后这里是 404「任务不存在」（登录检查先查任务在不在）：页面跟着看
        的时候拿到它，就说「任务被删除时这次导入停了」。
        """
        info = task_or_404(task_id)
        record = jobs.get(info.dir, job_id)
        if record is None or record.get("user_id") != str(user["user_id"]):
            raise HTTPException(404, "找不到这次导入。")
        return view(record, progress_of(record.get("progress_id")))
