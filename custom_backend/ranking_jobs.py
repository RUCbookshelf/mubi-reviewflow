"""排序模式的重排在后台算、按版本记住：重排的请求立即返回上一次算好的顺序。

原来每次重排的请求都把全部文献重新分词、重新训练，等它算完才返回（1 万条文献
约 9 秒，10 万条约 100 秒，主题聚类更久）。现在：

- 请求来了先看记住的结果是不是最新的一版（文献目录的版本、全部决定的摘要、
  排序设置都对得上）：是就直接给。不是就把这一版交给后台线程去算，请求自己
  立即返回——有上一次的结果就给上一次的（标明还在更新），没有就给一份空的
  （标明还没算好）。
- 后台一次只算一个。同一个人在同一个任务上连着要了几次，只算最后那一版；算的
  时候又来了请求、要的是别的版本，算出来的那一版如实记着是哪一版，接着按新要的
  那一版再算一次。算的时候没有新请求就不接着算：算出来的已经是开始算那一刻的
  数据，再算一遍还是它；还想要更新的，会再来要（不来要的话接着算就停不下来）。
- 算的时候出了错，也记下是哪一版的错。等着的那个请求照原样拿到这个错；之后
  svm 只有一类标签那种 400 是数据决定的，同样的一版再来问直接给同样的回答，
  其余的错（一时的事：库被占着）下一次请求再试一次。
- 页面可以稍后再来问（接口上带 ``wait=1``）：那个请求挂在那里等，算完就返回。
  主题聚类行数多的时候先给前面的那一段、再把整个顺序走完（走不完的分几次走）：
  只给了一段而后台还在走，算是还没好；这一段页面还没有，所以等着的请求先带着它
  回来，页面接着等，直到整个顺序。

算好的一版同时写进任务目录里的 ``al_rank_{slug}.json``：后端重启后上一次的顺序
还在，页面一打开就能按它显示。那份文件只认「对得上」的一版，对不上就当没有；
只走了前面一段的不当数（重新走）。写不进去（任务目录只读）就只放在内存里。
文件每个筛选员只有一份、只留最后算好的那套排序设置的那一份：换过设置的人，重启
后只有最后那套设置的顺序还在，别的设置重新算（结果一样，只是要等）。
任务目录要挪走之前（删除任务）先调 :func:`stand_aside`：正在写的那一下写完，
之后不再往里写。

内存里只留最近用过的若干个「任务 + 筛选员」；线程是守护线程，随进程结束。
开关 ``RANKING_IN_BACKGROUND``（``coscreen.runtime_switches``）关掉时没人调用
这里，接口照原来的做法现算。说不准是哪一版数据（库读不了）的请求也不来这里，
同样现算。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException

logger = logging.getLogger(__name__)

#: 最多记住多少个「任务 + 筛选员」；超了先忘掉最久没用、也没在算的。一份顺序在大的
#: 文献库上有几十万项，所以不多留。
_KEPT = 16

# 哪些任务目录正往里写排序结果、哪些任务目录被告知要挪走了。删除任务的流程不经过
# 这里的队列，所以记在模块里让它看。
_REGISTRY_LOCK = threading.Lock()
_WRITING: set[str] = set()
_ASIDE: set[str] = set()


def _folder_key(folder: os.PathLike | str) -> str:
    return os.path.normcase(str(folder))


def stand_aside(folder: os.PathLike | str, timeout: float) -> bool:
    """任务目录要挪走（删除任务、彻底删除）：等它的排序结果写完，之后不再往里写。

    写一份只要一下，所以等不了多久。返回是不是等到了（没等到就是还有文件正写着，
    这时候挪目录在 Windows 上会失败）。挪完了或者没挪成，调用方都要调
    :func:`resume`。
    """
    key = _folder_key(folder)
    with _REGISTRY_LOCK:
        _ASIDE.add(key)
    deadline = time.monotonic() + timeout
    while True:
        with _REGISTRY_LOCK:
            if key not in _WRITING:
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def resume(folder: os.PathLike | str, jobs: RankingJobs | None = None) -> None:
    """任务目录又可以用了（没删成，或者之后从回收站恢复）。

    目录已经不在了（删除成了、彻底删除了）：给这个任务记的排序结果都不要了
    （``jobs`` 给了的话，见 :meth:`RankingJobs.forget_folder`）。
    """
    key = _folder_key(folder)
    with _REGISTRY_LOCK:
        _ASIDE.discard(key)
    if jobs is not None and not os.path.isdir(folder):
        jobs.forget_folder(key)


def _again(error: HTTPException) -> HTTPException:
    """照着记下的那个错再做一个新的：同一个错对象抛的次数多了，会拖着每次的调用记录不放。"""
    return HTTPException(status_code=error.status_code, detail=error.detail, headers=error.headers)


#: 算到一半先给出去一部分（主题聚类先给前面的）。
Publish = Callable[[str, dict], None]
#: 现算一版：返回（这是哪一版，算出来的那部分）。哪一版说不准时第一项是 ``None``；
#: 任务目录要挪走了、这一回什么都没算出来时第二项是 ``None``（不算出错，手里有的照旧）。
#: 一次算不完的（主题聚类行数很多）再跟第三项「接着算」：也是这样一个函数，后台空下来
#: 再叫它，直到它不再给第三项。
More = Callable[[Publish], tuple]
Compute = Callable[[Publish], tuple]


@dataclass
class _State:
    """一个「任务 + 筛选员」：记住的那一版、算错的记录、后台手上的那一版。"""

    remembered: dict | None = None          # 算好的那一份（没有就是 None）
    version: str | None = None              # 它是哪一版
    whole: bool = True                      # 它是不是整个顺序（主题聚类先给前面的那一段）
    error: BaseException | None = None      # 最近一次算错的那个错
    failed: str | None = None               # 算错的是哪一版
    failures: int = 0                       # 后台一共算错了几次
    reported: int = 0                       # 其中有几次已经照原样给过请求了
    wanted: str | None = None               # 最近一次请求要的那一版
    compute: Compute | None = None
    store: Path | None = None
    identity: str | None = None              # 记住的那一份是按哪一套排序设置算的（:func:`settings_identity`）
    queued: bool = False                    # 已经排给后台
    running: bool = False                   # 后台正在算
    written: str | None = None                 # 最近写进文件的是哪一版
    published: int = 0                         # 后台一共给出了几份（整个的，或者前面的那一段）
    asked: int = 0                             # 一共收到过几次请求（每次 :meth:`RankingJobs.ask_noted` 加一）


def _final(error: BaseException) -> bool:
    """这个错是不是数据决定的（同样的一版再来还会这样）：接口上明确回绝的 4xx。"""
    return isinstance(error, HTTPException) and error.status_code < 500


class RankingJobs:
    """见模块说明。用法：:meth:`ask` 要一版排序，:meth:`ready` 问算完没有。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: OrderedDict[Hashable, _State] = OrderedDict()
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._active = 0                       # 后台此刻正在算几回（线程只有一条，所以是 0 或 1）

    # ------------------------------------------------------------------
    # 请求这一侧
    # ------------------------------------------------------------------

    def ask(self, key: Hashable, wanted: str, compute: Compute, store: Path | None = None,
            identity: str | None = None) -> tuple[dict | None, BaseException | None, bool]:
        """要 ``wanted`` 这一版的排序。

        返回 ``(现在就能给的那一份, 要给的错, 还用不用等)``。不用等：那一份是这一版
        算好的，或者 ``error`` 是这一版算出来的错（数据决定的错每回都给，一时的错只给
        等它的那个请求）。要等：把 ``compute`` 排给后台，手里有什么就给什么（上一次的
        结果，或者第一次时什么都没有），``error`` 是 ``None``。主题聚类只算出了前面的
        一段、后台还在往后走：那一段先给，照样要等。

        给出的接口错误（:class:`~fastapi.HTTPException`）每一次都是新做的一个，
        抛它就是了。
        """
        return self.ask_noted(key, wanted, compute, store, identity)[:3]

    def ask_noted(self, key: Hashable, wanted: str, compute: Compute,
                  store: Path | None = None, identity: str | None = None
                  ) -> tuple[dict | None, BaseException | None, bool, int]:
        """和 :meth:`ask` 一样，最后多给一项：到这份回答为止，后台一共给出过几份。

        等着的请求把这一项带回去给页面；页面下一次等着的时候再带着它来
        （:meth:`ready` 的 ``seen``）：后台又给出了一份页面还没有的，等着的请求就先把
        新的一份带回去，再接着等。

        ``identity`` 是这一套排序设置的指纹（:func:`settings_identity`）：文件里那一份
        是按别的设置算的，就不拿来当上一次的顺序。
        """
        with self._lock:
            state = self._states.get(key)
            if state is None:
                state = self._states[key] = _State()
                state.remembered, state.version = _loaded(store, identity)
                state.whole = state.remembered is None or bool(state.remembered.get("complete", True))
                state.identity = identity
            self._states.move_to_end(key)
            state.asked += 1
            self._forget_the_rest()
            continuing = (state.version == wanted and not state.whole
                          and (state.queued or state.running))
            if not continuing:
                # 同一版正在后台补全的时候，手上那个「接着算」留着，不换成从头算
                state.compute = compute
            state.wanted, state.store = wanted, store
            if state.failed == wanted:
                if _final(state.error):     # type: ignore[arg-type]
                    return state.remembered, _again(state.error), True, state.published    # type: ignore[arg-type]
                if state.reported < state.failures:
                    state.reported = state.failures    # 这个错是这一回请求等到的：照原样给
                    error = (state.error if not isinstance(state.error, HTTPException)
                             else _again(state.error))
                    return state.remembered, error, True, state.published
                state.failed, state.error = None, None   # 上一回已经给过了：这一次再试
                self._enqueue(state, key)
                return self._waiting(state)
            if state.version == wanted:
                if state.whole:
                    return state.remembered, None, True, state.published
                if state.queued or state.running:
                    return self._waiting(state)          # 只走到了前面一段，后台在补全
                # 补全中断了（后端重启过）：从头把它走完，先把手里这一段给出去
                self._enqueue(state, key)
                return self._waiting(state)
            self._enqueue(state, key)
            return self._waiting(state)

    @staticmethod
    def _waiting(state: _State) -> tuple[dict | None, BaseException | None, bool, int]:
        """「要等」的回答：手里有的先给出去，连同后台到这一刻给出过几份（见 :meth:`ask_noted`）。"""
        return state.remembered, None, False, state.published

    def ready(self, key: Hashable, wanted: str, seen: int | None = None,
              since: int | None = None) -> bool:
        """``wanted`` 这一版还用不用等（返回真的表示不用再等了，再问一次 :meth:`ask`）。

        主题聚类会先给前面的那一段、再给整个顺序：只给了一段而后台还在走，不算完。
        ``seen`` 是页面手上那一份的编号（:meth:`ask_noted` 给的）：后台又给出了一份，
        等着的请求就可以先带着新的一份回来。``since`` 是这个请求自己开头拿到的那份
        回答的编号：它等着的时候后台又给出了一份（主题聚类时就是前面的那一段），
        同样先回来——页面手上还没有带编号的那一份时靠的是它。
        后台已经不在为它忙着的时候也不用等：后面又来了新的请求、要的已经是别的版本，
        或者这一回什么都没算出来（任务目录要挪走了）——再等也不会有新东西，重新问
        一次，该排再排。
        """
        with self._lock:
            state = self._states.get(key)
            if state is None:
                return True
            if state.failed == wanted or state.wanted != wanted:
                return True
            if not (state.queued or state.running):
                return True
            if seen is not None and state.published != seen:
                return True        # 页面手上那一份已经旧了：先把新的给页面
            if since is not None and state.published != since:
                return True        # 这个请求等着的时候后台又给出了一份：先给页面
            return state.version == wanted and state.whole

    def idle(self) -> bool:
        """后台手上没有要算的。

        正在算的那一回也算上，哪怕它的记录已经删掉了（任务删掉了）：线程只有一条，
        它忙着的时候别的请求照样要等。
        """
        with self._lock:
            return not self._active and not any(state.queued for state in self._states.values())

    @staticmethod
    def settings_identity(settings: Mapping[str, object], profile: str | None, method: int) -> str:
        """一套排序设置的指纹（策略、种子、最少标注数、模型预设、算法代号）。

        记住的顺序按它分开：设置换了就是另一份，原来那一份不拿来当「上一次的顺序」
        先给页面；写进文件的那一份带着它，读的时候对不上（设置换了、算法换了）就当没有。
        """
        summary = (settings["strategy"], settings["seed"], settings["min_labeled"], profile, method)
        return hashlib.sha256(repr(summary).encode("utf-8")).hexdigest()

    def forget(self) -> None:
        """全忘掉（测试用）。"""
        with self._lock:
            self._states.clear()

    def forget_folder(self, folder: str) -> None:
        """这个任务目录删掉了：给它记的都不要了（``folder`` 是 :func:`_folder_key` 算出来的样子）。

        之后从回收站把目录放回来，排序从头来。后台手上还没算完的那一回照旧收尾，
        它写文件之前会先看目录在不在。
        """
        with self._lock:
            for key in [key for key, state in self._states.items()
                        if state.store is not None and _folder_key(state.store.parent) == folder]:
                del self._states[key]

    # ------------------------------------------------------------------
    # 后台这一侧
    # ------------------------------------------------------------------

    def _enqueue(self, state: _State, key: Hashable) -> None:
        # 正在算的那一回收尾时会看想要的那一版到手没有，没到手自己接着算，不用再排。
        if not state.queued and not state.running:
            state.queued = True
            self._queue.put(key)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, name="ranking-jobs", daemon=True)
            self._thread.start()

    def _forget_the_rest(self) -> None:
        while len(self._states) > _KEPT:
            for key, state in list(self._states.items()):    # 最久没用的在前面
                if not state.running and not state.queued:
                    del self._states[key]
                    break
            else:
                break

    def _work(self) -> None:
        while True:
            key = self._queue.get()
            try:
                with self._lock:
                    state = self._states.get(key)
                    if state is None:
                        continue
                    state.queued, state.running = False, True
                    self._active += 1
                    compute, requested, asked = state.compute, state.wanted, state.asked
                try:
                    error: BaseException | None = None
                    counted: str | None = None
                    part: dict | None = None
                    more = None
                    try:
                        if compute is not None:
                            counted, part, *rest = compute(
                                lambda version, part: self._publish(state, version, part))
                            more = rest[0] if rest else None
                            if part is not None:
                                # 那一部分是 None：这一回什么都没算出来（任务目录要挪走了），
                                # 手里有的照旧留着，也不算出错
                                self._publish(state, counted, part)
                    except BaseException as exc:  # noqa: BLE001 - 记下来，请求那边照原样再抛
                        error = exc
                    with self._lock:
                        settled = counted if error is None else requested   # 这一回算出来的（或者算错的）是哪一版
                        if error is not None:
                            state.error, state.failed = error, settled
                            state.failures += 1
                        state.running = False
                        if (more is not None and error is None
                                and settled is not None and state.wanted == settled):
                            # 这一版还没算完：排到队尾接着算，别的请求先来
                            state.compute = more
                            state.queued = True
                            self._queue.put(key)
                        # 算的时候又来了请求、要的是别的版本：接着算新要的那一版。算的时候没有
                        # 新请求就不接着算：这一回算的已经是开始算那一刻的数据，再算一遍还是它，
                        # 而想要的那一版永远对不上，接着算就停不下来。哪一版说不准（算出来是
                        # None）的也不接着算：说不准要到哪一版为止，等下一次请求来要。
                        elif (settled is not None and state.wanted != settled
                              and not state.queued and state.asked != asked):
                            state.queued = True
                            self._queue.put(key)
                finally:
                    with self._lock:
                        self._active -= 1
            except BaseException:  # noqa: BLE001 - 后台线程不能死
                logger.exception("ranking job crashed")
                with self._lock:
                    state = self._states.get(key)
                    if state is not None:
                        state.running, state.queued = False, False

    def _publish(self, state: _State, version: str | None, part: dict) -> None:
        """一版算好了（或者算到一半先给一部分）：记住它；整个顺序第一回还要写进文件。"""
        whole = bool(part.get("complete", True))
        with self._lock:
            state.remembered, state.version, state.error, state.whole = part, version, None, whole
            # 算成了一版：之前记下的「哪一版算错了」不再给任何人（再要那一版就重新算）
            state.failed = None
            state.published += 1
            first = whole and version != state.written
            if first:
                state.written = version
            store = state.store if first else None
        if store is not None:
            _saved(store, version, part, state.identity)


def _saved(store: Path, version: str | None, part: dict, identity: str | None = None) -> None:
    """把算好的一版写进任务目录（写临时文件再整个替换；写不进去就算了）。

    不建目录：算的时候任务被删了，目录没有了，这一版就不用留了。任务目录要挪走了
    也不写（:func:`stand_aside`）；正写着的那一下记在 ``_WRITING`` 里，删除任务的
    流程等它写完。
    """
    key = _folder_key(store.parent)
    with _REGISTRY_LOCK:
        if key in _ASIDE:
            return
        _WRITING.add(key)
    try:
        if not store.parent.is_dir():
            return
        try:
            fd, name = tempfile.mkstemp(prefix=store.name + "-", suffix=".tmp", dir=store.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump({"version": version, "order": part, "settings": identity}, stream,
                              ensure_ascii=False)
                os.replace(name, store)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
        except OSError:
            logger.warning("could not keep the ranking in %s", store, exc_info=True)
    finally:
        with _REGISTRY_LOCK:
            _WRITING.discard(key)


def _whole(part: object) -> bool:
    """文件里那一份的样子对不对。不对就当没有：一条坏记录不能让这个人的每次排序请求都出错。"""
    if not isinstance(part, dict) or not part.get("available"):
        return False
    labelled, seed = part.get("n_labeled"), part.get("seed")
    if not isinstance(labelled, int) or isinstance(labelled, bool):
        return False
    if not isinstance(part.get("strategy"), str) or not isinstance(seed, int) or isinstance(seed, bool):
        return False
    order = part.get("order")
    if not isinstance(order, list):
        return False
    return all(isinstance(item, dict) and isinstance(item.get("zotero_key"), str)
               and (item.get("score") is None or isinstance(item.get("score"), (int, float))
                    and not isinstance(item.get("score"), bool))
               for item in order)


def _loaded(store: Path | None, identity: str | None = None) -> tuple[dict | None, str | None]:
    """上一次写下的那一版（文件坏了、格式不对、按别的排序设置算的，都当没有）。"""
    if store is None or not store.is_file():
        return None, None
    try:
        with open(store, encoding="utf-8") as stream:
            kept = json.load(stream)
        version, part = kept["version"], kept["order"]
        if not isinstance(version, str) or not isinstance(part, dict):
            return None, None
        if identity is not None and kept.get("settings") != identity:
            return None, None
        if part.get("complete") is False or not _whole(part):
            return None, None
        return part, version
    except (OSError, ValueError, KeyError, TypeError):
        return None, None
