"""排序模式的重排在后台算、按版本记住：请求立即返回，结果和原来在请求里现算的逐位相同。

原来 ``GET /al/rank`` 每次把全部文献重新分词、重新训练，等算完才返回。现在决定变了
以后在后台重算，请求立即返回上一次算好的顺序（第一次时是一份空的，标明还在算）；
带 ``wait=1``（默认）的请求等着最新的那一版，最多等 25 秒。本文件钉住：

- 等到的结果与关掉两个开关、在请求里现算的结果相同（每种模型预设、每种查询策略、
  主题聚类；分数逐位相同）；两个开关的四种组合答案一致；
- ``wait=0`` 立即返回并如实标明 ``pending``：第一次是空的一份，之后给上一次的顺序；
  等太久（25 秒）也如实说还没好；
- 最新的一版不再重算；后端重启（内存里的记住结果清掉）后沿用写进任务目录的那份；
  任务目录写不进去时答案只放在内存里；
- 排序设置变了、决定变了、文献变了，都会重算；
- 算错了照原来的样子回答（svm 只有一类标签的 400、任务不存在的 404、不是本人的 403），
  数据决定的错同样的一版不再重算，一时的错下一次请求再试；
- 算的时候又来请求不重复排；算的时候又来了请求、要的是别的版本，接着按新要的算；
  没有新请求就不接着算（不会停不下来）；设置换了，按原来的设置要的那一回不算，
  读完设置之后才换的记在它用到的那套设置名下；
- 主题聚类行数多的时候先给前面的那一段，后台把它走完（走不完的分几次走，
  分几次走和一遍走完的顺序一样）；这一段一到，等着的请求先带着它回来；
- 某一版算错之后另一版算成了，再要失败的那一版时重新算；任务删掉了，给它记的
  排序结果不要了（从回收站放回来排序照常）。

排队的规矩本身（:class:`custom_backend.ranking_jobs.RankingJobs`）另用假的「算一版」
单独钉一遍，不经过接口。
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_ranking_jobs_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import review_workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen import topic_order  # noqa: E402
from coscreen.al.features import TfidfVectorizer  # noqa: E402
from coscreen.al.kept_words import FolderSetAside, KeptWords, kept_words_path  # noqa: E402
from coscreen.models import Article  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend import ranking_jobs as ranking_jobs_mod  # noqa: E402
from custom_backend.main import app  # noqa: E402
from custom_backend.ranking_jobs import RankingJobs  # noqa: E402

WORDS = ("trial", "patients", "effect", "study", "learning", "teaching", "students",
         "review", "meta", "analysis", "school", "teachers", "语言", "教学", "学生",
         "教师", "实验", "研究", "效果", "课堂")
PROFILES = (None, "legacy", "tuned", "svm", "cjk")
STRATEGIES = ("max", "uncertainty", "mixed")
NEW_IN_THE_ANSWER = ("pending", "complete", "sequence")   # 老路的回答里没有这三项


def _articles(size: int, seed: int = 1, first: int = 0) -> list[Article]:
    rng = random.Random(seed)
    articles = []
    for index in range(first, first + size):
        articles.append(Article(
            zotero_key=f"K{index:03d}",
            title=" ".join(rng.choice(WORDS) for _ in range(rng.randint(2, 8))),
            abstract=" ".join(rng.choice(WORDS) for _ in range(rng.randint(10, 40))),
            authors=rng.choice(("", "smith j, lee k")), journal=rng.choice(("", "jama"))))
    return articles


def _keys(payload: dict) -> list[str]:
    return [item["zotero_key"] for item in payload["order"]]


class RankingInBackgroundTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        try:
            user = auth_mod.create_user("rankjobs@example.test", "Rank-Jobs-Test-2026")
        except auth_mod.AuthError:
            user = auth_mod.get_user("rankjobs@example.test")
        cls.username = user["username"]
        cls.user = {"username": cls.username}
        cls.auth = {"Authorization": "Bearer " +
                    auth_mod.create_access_token(user["id"], user["username"])}
        cls.created: list[str] = []

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        self.tasks: list[str] = []

    def tearDown(self):
        self._wait_until_idle()
        main_mod.ranking_jobs.forget()
        for task_id in self.tasks:
            self.client.delete(f"/api/tasks/{task_id}", headers=self.auth)

    # ---- 夹具 ----

    def _task(self, name: str, articles: list[Article], labelled: int = 20,
              only: str | None = None) -> str:
        response = self.client.post("/api/tasks", json={"name": name}, headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        self.tasks.append(task_id)
        db = self._db(task_id)
        # 页面上判一条文献走的那套流程会给库装上工作流程的结构，其中有「文献改了就抬
        # 版本号」的触发器——排序靠它认出「文献变了」。这里直接写库，先照样装上
        # （没装的库见下面 test_a_library_without_the_triggers 一条）。
        review_workflow.migrate(db)
        db_mod.upsert_articles(db, articles, [])
        for index in range(labelled):
            db_mod.save_decision(db, f"K{index:03d}", only or ("include" if index % 2 else "exclude"),
                                 "", "", [])
        return task_id

    def _db(self, task_id: str) -> Path:
        info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
        return main_mod._screener_db(info, self.username)

    def _settings(self, task_id: str, **values):
        response = self.client.put(f"/api/tasks/{task_id}/al/settings", json=values,
                                   headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _profile(self, task_id: str, profile: str) -> None:
        response = self.client.put(f"/api/tasks/{task_id}/al/profile", json={"profile": profile},
                                   headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)

    def _get(self, task_id: str, query: str = "", screener: str | None = None):
        parts = [query] if query else []
        if screener is not None:
            parts.insert(0, "screener=" + screener)
        suffix = ("?" + "&".join(parts)) if parts else ""
        return self.client.get(f"/api/tasks/{task_id}/al/rank{suffix}", headers=self.auth)

    def _counted_in_the_request(self, task_id: str) -> dict:
        """老路：两个开关都关，在请求里现算。"""
        with mock.patch.object(runtime_switches, "RANKING_IN_BACKGROUND", False), \
                mock.patch.object(runtime_switches, "RANKING_FROM_KEPT_WORDS", False):
            return main_mod._al_rank_now(task_id, None, self.user)

    def _answer(self, payload: dict) -> dict:
        """回答里老路也有的那部分。"""
        return {key: value for key, value in payload.items() if key not in NEW_IN_THE_ANSWER}

    @contextmanager
    def _slow_ranking(self, seconds: float):
        """让每一版排序先等这么久再算。"""
        original = main_mod._al_rank_compute

        def slow(task, screener, user, publish, identity=None):
            time.sleep(seconds)
            return original(task, screener, user, publish, identity=identity)

        with mock.patch.object(main_mod, "_al_rank_compute", slow):
            yield

    def _wait_until_idle(self) -> None:
        deadline = time.monotonic() + 30.0
        while not main_mod.ranking_jobs.idle() and time.monotonic() < deadline:
            time.sleep(0.02)

    # ---- 结果相同 ----

    def test_the_answer_is_what_counting_in_the_request_gives(self) -> None:
        for profile in PROFILES:
            task_id = self._task(f"rank-jobs-same-{profile}", _articles(120))
            if profile is not None:
                self._profile(task_id, profile)
            for strategy in STRATEGIES:
                with self.subTest(profile=profile, strategy=strategy):
                    self._settings(task_id, strategy=strategy)
                    payload = self._get(task_id).json()
                    self.assertNotIn("pending", payload)
                    expected = self._counted_in_the_request(task_id)
                    self.assertTrue(payload["available"], payload)
                    self.assertEqual(self._answer(payload), self._answer(expected))

    def test_the_cluster_order_is_what_counting_in_the_request_gives(self) -> None:
        task_id = self._task("rank-jobs-cluster", _articles(90), labelled=6)
        for seed in (42, 7):
            with self.subTest(seed=seed):
                self._settings(task_id, strategy="cluster", seed=seed)
                payload = self._get(task_id).json()
                self.assertTrue(payload["available"], payload)
                self.assertIs(payload["complete"], True)
                self.assertEqual(self._answer(payload),
                                 self._answer(self._counted_in_the_request(task_id)))

    def test_every_combination_of_the_two_switches_gives_the_same_answer(self) -> None:
        task_id = self._task("rank-jobs-switches", _articles(100))
        self._settings(task_id, strategy="mixed")
        answers = {}
        for background in (False, True):
            for kept in (False, True):
                main_mod.ranking_jobs.forget()
                with mock.patch.object(runtime_switches, "RANKING_IN_BACKGROUND", background), \
                        mock.patch.object(runtime_switches, "RANKING_FROM_KEPT_WORDS", kept):
                    response = self._get(task_id)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn("pending", response.json())
                answers[(background, kept)] = json.dumps(response.json(), sort_keys=True)
        self.assertEqual(len(set(answers.values())), 1, answers)

    # ---- 立即返回 ----

    def test_without_waiting_the_request_returns_at_once_and_says_so(self) -> None:
        task_id = self._task("rank-jobs-now", _articles(150))
        with self._slow_ranking(1.0):
            started = time.perf_counter()
            first = self._get(task_id, "wait=0").json()
            self.assertLess(time.perf_counter() - started, 0.6)
            self.assertTrue(first["pending"])
            self.assertFalse(first["available"])
            self.assertEqual(first["order"], [])
            waited = self._get(task_id).json()
        self.assertNotIn("pending", waited)
        self.assertTrue(waited["available"])
        self.assertEqual(self._answer(waited), self._answer(self._counted_in_the_request(task_id)))

    def test_while_the_new_one_is_being_counted_the_previous_order_is_given(self) -> None:
        task_id = self._task("rank-jobs-stale", _articles(150))
        before = self._get(task_id).json()
        self.assertTrue(before["available"])
        db_mod.save_decision(self._db(task_id), "K140", "include", "", "", [])
        with self._slow_ranking(1.0):
            started = time.perf_counter()
            stale = self._get(task_id, "wait=0").json()
            self.assertLess(time.perf_counter() - started, 0.6)
        self.assertTrue(stale["pending"])
        self.assertTrue(stale["available"])
        self.assertEqual(self._answer(stale), self._answer(before))
        after = self._get(task_id).json()
        self.assertNotIn("pending", after)
        self.assertEqual(self._answer(after), self._answer(self._counted_in_the_request(task_id)))

    def test_waiting_gives_up_after_a_while_and_says_it_is_still_pending(self) -> None:
        """等了一会儿排序还没好，就先回「还在算」。排序按住不放：请求回来的时候它还没算完，
        回答里说的是「还在算」。不量墙上时钟（机器忙的时候 0.8 秒也会超）。"""
        task_id = self._task("rank-jobs-give-up", _articles(60))
        release = threading.Event()
        original = main_mod._al_rank_compute

        def held_ranking(task, screener, user, publish, identity=None):
            release.wait(5)             # 测试放开了才真算；一直不放，5 秒后兜底
            return original(task, screener, user, publish, identity=identity)

        with mock.patch.object(main_mod, "_al_rank_compute", held_ranking), \
                mock.patch.object(main_mod, "_AL_RANK_WAIT_SECONDS", 0.3):
            payload = self._get(task_id).json()
            # 要是服务器其实等到了排序算完才回话，那只能是上面 5 秒的兜底到点了。
            self.assertTrue(payload.get("pending") and not payload.get("available"), payload)
            release.set()
        self._wait_until_idle()
        self.assertNotIn("pending", self._get(task_id, "wait=0").json())

    # ---- 记住 ----

    def test_the_latest_one_is_not_counted_again(self) -> None:
        task_id = self._task("rank-jobs-kept", _articles(120))
        first = self._get(task_id).json()
        with mock.patch.object(main_mod.ActiveLearningRanker, "rank", autospec=True,
                               side_effect=AssertionError("最新的一版又重算了")):
            again = self._get(task_id).json()
            at_once = self._get(task_id, "wait=0").json()
        self.assertEqual(self._answer(again), self._answer(first))
        self.assertEqual(at_once, again)

    def test_the_remembered_order_is_kept_in_the_task_folder_and_used_after_a_restart(self) -> None:
        task_id = self._task("rank-jobs-file", _articles(120))
        first = self._get(task_id).json()
        info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
        kept = info.dir / f"al_rank_{tasks_mod.slugify_screener(self.username)}.json"
        self.assertTrue(kept.is_file())
        self.assertIs(json.loads(kept.read_text(encoding="utf-8"))["order"]["available"], True)
        self.assertTrue(kept_words_path(info.dir).is_file())
        main_mod.ranking_jobs.forget()             # 内存里的记住结果没了（后端重启之后就是这样）
        with mock.patch.object(main_mod.ActiveLearningRanker, "rank", autospec=True,
                               side_effect=AssertionError("文件里有最新的一版，不该重算")):
            after = self._get(task_id, "wait=0").json()
        self.assertEqual(self._answer(after), self._answer(first))

    def test_after_a_restart_an_older_order_is_given_first_and_the_new_one_afterwards(self) -> None:
        task_id = self._task("rank-jobs-restart", _articles(120))
        before = self._get(task_id).json()
        db_mod.save_decision(self._db(task_id), "K119", "exclude", "", "", [])   # 数据变了
        main_mod.ranking_jobs.forget()
        stale = self._get(task_id, "wait=0").json()
        self.assertTrue(stale["pending"])
        self.assertEqual(self._answer(stale)["order"], self._answer(before)["order"])
        after = self._get(task_id).json()
        self.assertNotIn("pending", after)
        self.assertEqual(self._answer(after), self._answer(self._counted_in_the_request(task_id)))

    def test_after_the_settings_changed_the_order_of_the_old_settings_is_not_given_first(self) -> None:
        """换了排序策略：按原来的策略算的那一份不再先给页面——内存里记着的、文件里留着的
        都一样；页面先按导入顺序显示，等新的那一份。"""
        with self._slow_ranking(1.5):
            in_memory = self._task("rank-jobs-other-settings", _articles(120))
            self._get(in_memory, "wait=0")
            self._wait_until_idle()
            self._settings(in_memory, strategy="cluster")
            changed = self._get(in_memory, "wait=0").json()
            self.assertEqual((changed["available"], changed["pending"], changed["strategy"]),
                             (False, True, "cluster"))
            on_disk = self._task("rank-jobs-other-settings-file", _articles(120))
            self._get(on_disk, "wait=0")
            self._wait_until_idle()
            self._settings(on_disk, strategy="cluster")
            main_mod.ranking_jobs.forget()         # 文件里还是按原来的策略算的那一份
            changed = self._get(on_disk, "wait=0").json()
            self.assertEqual((changed["available"], changed["pending"], changed["strategy"]),
                             (False, True, "cluster"))
        self._wait_until_idle()

    def test_a_folder_that_cannot_be_written_keeps_the_answer_in_memory(self) -> None:
        task_id = self._task("rank-jobs-readonly", _articles(60))
        # 任务目录只读：连临时文件都建不出来
        unwritable = mock.Mock(mkstemp=mock.Mock(side_effect=OSError("任务目录只读")))
        with mock.patch.object(ranking_jobs_mod, "tempfile", unwritable):
            first = self._get(task_id).json()
        self.assertTrue(first["available"])
        again = self._get(task_id, "wait=0").json()
        self.assertEqual(self._answer(again), self._answer(first))

    # ---- 什么时候重算 ----

    def test_a_changed_setting_is_counted_again(self) -> None:
        task_id = self._task("rank-jobs-setting", _articles(120))
        self._settings(task_id, strategy="mixed", seed=1)
        self._get(task_id)
        with mock.patch.object(main_mod.ActiveLearningRanker, "rank", autospec=True,
                               wraps=main_mod.ActiveLearningRanker.rank) as ranking:
            self._get(task_id)
            self.assertEqual(ranking.call_count, 0)
            self._settings(task_id, seed=2)
            changed = self._get(task_id).json()
            self.assertEqual(ranking.call_count, 1)
        self.assertEqual(self._answer(changed), self._answer(self._counted_in_the_request(task_id)))

    def _wait_a_little_until_idle(self) -> None:
        """最多等 5 秒：后台停不下来（一遍遍地算）的时候，不用等满半分钟就知道。"""
        deadline = time.monotonic() + 5.0
        while not main_mod.ranking_jobs.idle() and time.monotonic() < deadline:
            time.sleep(0.02)

    def test_settings_changed_before_the_background_counts_do_not_make_it_count_forever(self) -> None:
        """请求发出之后、后台读设置之前，排序设置换了：按原来的设置要的那一回不算——算出来
        的是新设置的顺序，记不到原来的设置名下；也不一遍遍重算（原来会停不下来：占满一个
        处理器核，别的排序全排在它后面，直到重启）。之后按新设置的请求照常。"""
        task_id = self._task("rank-jobs-settings-midway", _articles(120))
        self._settings(task_id, strategy="mixed", seed=1)
        original = main_mod._al_rank_compute
        asked, go_on = threading.Event(), threading.Event()
        calls = []

        def pausing(task, screener, user, publish, identity=None):
            calls.append(1)
            if len(calls) == 1:
                asked.set()            # 后台拿到这一回了，还没读设置
                go_on.wait(10.0)
            return original(task, screener, user, publish, identity=identity)

        with mock.patch.object(main_mod, "_al_rank_compute", pausing):
            self._get(task_id, "wait=0")
            self.assertTrue(asked.wait(10.0))
            self._settings(task_id, seed=2)        # 设置换了
            go_on.set()
            self._wait_a_little_until_idle()
            self.assertEqual(len(calls), 1, "设置换了：这一回不算，也不一遍遍地重算")
            changed = self._get(task_id).json()
            self.assertEqual(len(calls), 2)
            self.assertNotIn("pending", changed)
            self.assertEqual(self._answer(changed), self._answer(self._counted_in_the_request(task_id)))
            # 换回原来的设置：先给的也不是按别的设置算的那一份（那一回什么都没算）
            self._settings(task_id, seed=1)
            back = self._get(task_id, "wait=0").json()
            self.assertEqual((back["available"], back["pending"], back["seed"]), (False, True, 1))
        self.assertEqual(self._answer(self._get(task_id).json()),
                         self._answer(self._counted_in_the_request(task_id)))

    def test_data_that_changes_before_the_background_reads_it_is_not_counted_again_and_again(self) -> None:
        """请求发出之后、后台读数据之前存了一条决定：算出来的已经是最新的一版，如实记着；
        没有人再来要就不用再算（再算一遍还是它）。之后来要，马上给。"""
        task_id = self._task("rank-jobs-changed-before", _articles(120))
        original = main_mod._al_rank_compute
        asked, go_on = threading.Event(), threading.Event()
        calls = []

        def pausing(task, screener, user, publish, identity=None):
            calls.append(1)
            if len(calls) == 1:
                asked.set()
                go_on.wait(10.0)
            return original(task, screener, user, publish, identity=identity)

        with mock.patch.object(main_mod, "_al_rank_compute", pausing):
            self._get(task_id, "wait=0")
            self.assertTrue(asked.wait(10.0))
            db_mod.save_decision(self._db(task_id), "K119", "exclude", "", "", [])
            go_on.set()
            self._wait_a_little_until_idle()
            self.assertEqual(len(calls), 1)
            latest = self._get(task_id).json()
        self.assertNotIn("pending", latest)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self._answer(latest), self._answer(self._counted_in_the_request(task_id)))

    def test_a_count_asked_for_under_settings_that_are_gone_counts_nothing(self) -> None:
        """按某套设置要的那一回，轮到它算的时候设置已经换了：什么都不算、什么都不记——
        不把新设置的顺序记到原来的设置名下（记进去的话，重启后回到原来的设置，
        页面会先按别的设置的顺序显示）。"""
        task_id = self._task("rank-jobs-settings-gone", _articles(120))
        self._settings(task_id, strategy="mixed", seed=1)
        info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
        settings = main_mod._load_al_settings(info, self.username)
        profile = main_mod._al_profile_of(info, self.username, settings)
        gone = main_mod.ranking_jobs.settings_identity({**settings, "seed": 99}, profile, main_mod._AL_RANK_METHOD)
        published = []
        with mock.patch.object(main_mod, "_al_rank_order",
                               side_effect=AssertionError("设置已经换了，不该按原来的设置再算")):
            self.assertEqual(
                main_mod._al_rank_compute(task_id, None, self.user,
                                          lambda version, part: published.append(version), gone),
                (None, None))
        self.assertEqual(published, [])

    def test_settings_changed_after_they_were_read_are_filed_under_the_settings_the_count_used(self) -> None:
        """后台已经读了设置、还没读数据的时候设置换了：这一回是按它读到的那套设置算的，就记在
        那套设置名下——文件上的标签和里面的内容是同一套设置，重启后回到这套设置时先给的就是
        它。新设置的顺序另有请求去算，不混进来。"""
        task_id = self._task("rank-jobs-settings-after-read", _articles(120))
        self._settings(task_id, strategy="mixed", seed=1)
        original = main_mod._al_rank_words
        changed = []

        def changing(info):
            if not changed:
                changed.append(1)
                self._settings(task_id, seed=2)        # 读完设置之后、读数据之前
            return original(info)

        def kept_file() -> dict:
            info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
            store = info.dir / f"al_rank_{tasks_mod.slugify_screener(self.username)}.json"
            return json.loads(store.read_text(encoding="utf-8"))

        def identity_of(seed: int) -> str:
            info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
            settings = main_mod._load_al_settings(info, self.username)
            profile = main_mod._al_profile_of(info, self.username, settings)
            return main_mod.ranking_jobs.settings_identity(
                {**settings, "seed": seed}, profile, main_mod._AL_RANK_METHOD)

        with mock.patch.object(main_mod, "_al_rank_words", changing):
            first = self._get(task_id, "wait=0").json()
            self._wait_until_idle()
        self.assertEqual(changed, [1])
        filed = kept_file()
        self.assertEqual((filed["settings"], filed["order"]["seed"]),
                         (identity_of(1), 1), "记在它用到的那套设置名下")
        later = self._get(task_id).json()
        self.assertNotIn("pending", later)
        self.assertEqual((later["seed"], self._answer(later)),
                         (2, self._answer(self._counted_in_the_request(task_id))))
        filed = kept_file()
        self.assertEqual((filed["settings"], filed["order"]["seed"]), (identity_of(2), 2))

    def test_after_only_the_seed_changed_the_order_of_the_old_seed_is_not_given_first(self) -> None:
        """只换了种子：按原来的种子算的那一份不先给页面（它也是另一套排序设置）。"""
        task_id = self._task("rank-jobs-other-seed", _articles(120))
        self._settings(task_id, strategy="mixed", seed=1)
        before = self._get(task_id).json()
        self.assertNotIn("pending", before)
        self._settings(task_id, seed=2)
        with self._slow_ranking(1.5):
            changed = self._get(task_id, "wait=0").json()
            self.assertEqual((changed["available"], changed["pending"], changed["seed"]), (False, True, 2))
        self.assertEqual(self._answer(self._get(task_id).json()),
                         self._answer(self._counted_in_the_request(task_id)))

    def test_new_articles_are_counted_again_and_their_words_are_kept(self) -> None:
        task_id = self._task("rank-jobs-articles", _articles(60))
        before = self._get(task_id).json()
        with mock.patch.object(main_mod.ActiveLearningRanker, "rank", autospec=True,
                               side_effect=AssertionError("文献没变，不该重算")):
            self.assertEqual(self._answer(self._get(task_id, "wait=0").json()), self._answer(before))
        db_mod.upsert_articles(self._db(task_id), _articles(20, seed=5, first=60), [])
        after = self._get(task_id).json()
        self.assertEqual(len(after["order"]), len(before["order"]) + 20)
        self.assertEqual(self._answer(after), self._answer(self._counted_in_the_request(task_id)))

    def test_records_waiting_for_a_title_review_are_ranked_once_it_says_they_are_different(self) -> None:
        """未结的标题复核里的文献不参与排序；复核判成「不是重复」它们才进来。这一下不改
        文献、不抬文献目录的版本，排序也要认出来重算。"""
        task_id = self._task("rank-jobs-title-review", _articles(40))
        db = self._db(task_id)
        db_mod.upsert_articles(db, _articles(4, seed=3, first=100), [], title_review_groups=[{
            "normalized_title": "same title", "members": [
                {"zotero_key": "K100", "imported_in_batch": True},
                {"zotero_key": "K101", "imported_in_batch": True}]}])
        before = self._get(task_id).json()
        self.assertEqual(len(_keys(before)), 22)          # 20 条没判定 + K102、K103
        self.assertNotIn("K100", _keys(before))
        with closing(sqlite3.connect(db)) as conn:
            review = conn.execute("SELECT review_id FROM title_duplicate_reviews").fetchone()[0]
        with mock.patch.object(main_mod, "_al_rank_compute",
                               wraps=main_mod._al_rank_compute) as computing:
            self.assertTrue(db_mod.decide_title_duplicate_review(
                db, review, "not_duplicate", decided_by=self.username))
            after = self._get(task_id).json()
            self.assertEqual(computing.call_count, 1, "复核定了，排序要重算")
        self.assertIn("K100", _keys(after))
        self.assertEqual(len(_keys(after)), 24)
        self.assertEqual(self._answer(after), self._answer(self._counted_in_the_request(task_id)))

    def test_a_library_that_cannot_say_which_version_it_is_is_counted_in_the_request(self) -> None:
        """库上没有「文献改了就抬版本号」的触发器（没经过页面流程的库）：说不准这是哪一版
        数据，没法在后台算、按版本记住——照原来的做法在请求里现算，回答和原来一模一样。"""
        response = self.client.post("/api/tasks", json={"name": "rank-jobs-no-triggers"},
                                    headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        self.tasks.append(task_id)
        db = self._db(task_id)
        db_mod.upsert_articles(db, _articles(60), [])
        for index in range(20):
            db_mod.save_decision(db, f"K{index:03d}", "include" if index % 2 else "exclude", "", "", [])
        with closing(sqlite3.connect(db)) as conn:
            self.assertIsNone(db_mod.catalogue_stamp_on(conn))
        with mock.patch.object(main_mod, "_al_rank_compute",
                               side_effect=AssertionError("说不准是哪一版，不排给后台")):
            payload = self._get(task_id).json()
        self.assertNotIn("pending", payload)
        self.assertEqual(self._answer(payload), self._answer(self._counted_in_the_request(task_id)))

    def test_not_enough_labels_is_answered_without_counting(self) -> None:
        task_id = self._task("rank-jobs-few", _articles(30), labelled=1)
        with mock.patch.object(main_mod, "_al_rank_compute",
                               side_effect=AssertionError("标签不够就不用算")):
            payload = self._get(task_id, "wait=0").json()
        self.assertFalse(payload["available"])
        self.assertEqual(payload["reason"], "not_enough_labels")
        self.assertEqual(payload["n_labeled"], 1)

    # ---- 错误照旧 ----

    def test_an_error_that_the_data_decides_is_answered_the_old_way_and_not_counted_again(self) -> None:
        task_id = self._task("rank-jobs-error", _articles(40), labelled=20, only="include")
        self._profile(task_id, "svm")
        with mock.patch.object(runtime_switches, "RANKING_IN_BACKGROUND", False):
            old = self._get(task_id)
        self.assertEqual(old.status_code, 400, old.text)
        with mock.patch.object(main_mod, "_al_rank_compute",
                               wraps=main_mod._al_rank_compute) as computing:
            first = self._get(task_id)
            self.assertEqual(first.status_code, 400, first.text)
            self._wait_until_idle()
            again = self._get(task_id, "wait=0")
            self.assertEqual(computing.call_count, 1)
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(again.json(), old.json())
        db_mod.save_decision(self._db(task_id), "K020", "exclude", "", "", [])   # 补上另一类标签
        recovered = self._get(task_id)
        self.assertEqual(recovered.status_code, 200, recovered.text)
        self.assertEqual(self._answer(recovered.json()),
                         self._answer(self._counted_in_the_request(task_id)))

    def test_a_missing_task_and_someone_elses_ranking_are_refused_as_before(self) -> None:
        self.assertEqual(self.client.get("/api/tasks/no-such-task-000/al/rank?wait=0",
                                         headers=self.auth).status_code, 404)
        task_id = self._task("rank-jobs-foreign", _articles(30))
        self.assertEqual(self._get(task_id, "wait=0", screener="someone-else").status_code, 403)

    def test_a_failing_count_is_answered_the_old_way_and_tried_on_the_next_request(self) -> None:
        task_id = self._task("rank-jobs-failure", _articles(60))
        attempts = []

        def failing(task, screener, user, publish, identity=None):
            attempts.append(1)
            raise RuntimeError("一时的事")

        with mock.patch.object(main_mod, "_al_rank_compute", failing):
            first = self._get(task_id)
            self.assertEqual(first.status_code, 500, first.text)
            self.assertEqual(len(attempts), 1)
            second = self._get(task_id)           # 下一次请求再试一次，还是不行：照原样给
            self.assertEqual(second.status_code, 500, second.text)
            self._wait_until_idle()
            self.assertEqual(len(attempts), 2)
        good = self._get(task_id)                 # 再下一次：这回好了
        self.assertEqual(good.status_code, 200, good.text)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self._answer(good.json()), self._answer(self._counted_in_the_request(task_id)))

    def test_a_failing_count_is_tried_again_by_the_next_waiting_request(self) -> None:
        task_id = self._task("rank-jobs-flaky", _articles(60))
        attempts = []
        original = main_mod._al_rank_compute

        def flaky(task, screener, user, publish, identity=None):
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("一时的事")
            return original(task, screener, user, publish, identity=identity)

        with mock.patch.object(main_mod, "_al_rank_compute", flaky):
            first = self._get(task_id)            # 等着的这个请求：拿到错
            self.assertEqual(first.status_code, 500, first.text)
            second = self._get(task_id)           # 下一个请求等重试，这次好了
            self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(len(attempts), 2)

    def test_the_task_can_be_deleted_while_its_words_are_being_counted(self) -> None:
        """算排序的线程往任务目录里写分词结果：删除任务的时候它让开，目录挪得动，
        也不会把删掉的目录重新建出来。"""
        task_id = self._task("rank-jobs-deleting", _articles(400))
        info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
        tokenize = TfidfVectorizer._tokenize

        def slow(vectorizer, text):
            time.sleep(0.004)                     # 400 篇要分 1 秒多
            return tokenize(vectorizer, text)

        with mock.patch.object(TfidfVectorizer, "_tokenize", slow):
            self._get(task_id, "wait=0")
            time.sleep(0.3)                       # 正在分词
            response = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.tasks.remove(task_id)
        self._wait_until_idle()
        self.assertFalse(info.dir.exists(), "删掉的目录不能被重新建出来")
        # 文件已经不用了，别的任务照常
        other = self._task("rank-jobs-after-deleting", _articles(60))
        self.assertTrue(self._get(other).json()["available"])

    def test_the_task_can_be_deleted_while_its_order_is_being_written(self) -> None:
        """后台正把一版排序写进任务目录的时候删除任务：等它写完再挪目录。"""
        task_id = self._task("rank-jobs-deleting-while-writing", _articles(60))
        dump = json.dump
        writing = threading.Event()

        def slow_dump(document, stream, **options):
            writing.set()
            time.sleep(0.5)                     # 这一下文件正开着
            return dump(document, stream, **options)

        with mock.patch.object(ranking_jobs_mod, "json",
                               mock.Mock(dump=slow_dump, load=json.load)):
            self._get(task_id, "wait=0")
            self.assertTrue(writing.wait(10), "后台没有把排序写进任务目录")
            response = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.tasks.remove(task_id)
        self._wait_until_idle()

    def test_the_task_can_be_deleted_while_its_word_counts_file_is_open(self) -> None:
        """后台正往任务目录里写分词结果（文件开着）的时候删除任务：等它写完关了再挪目录。"""
        task_id = self._task("rank-jobs-deleting-while-writing-words", _articles(60))
        info = tasks_mod.find_task(task_id, str(main_mod.DATA_DIR))
        opened, finish = threading.Event(), threading.Event()
        answers = []

        def writing():
            with KeptWords(kept_words_path(info.dir))._open():
                opened.set()
                finish.wait(10.0)

        holder = threading.Thread(target=writing)
        holder.start()
        self.addCleanup(finish.set)
        self.assertTrue(opened.wait(10.0))
        deleting = threading.Thread(target=lambda: answers.append(
            self.client.delete(f"/api/tasks/{task_id}", headers=self.auth)))
        deleting.start()
        time.sleep(0.5)
        self.assertTrue(deleting.is_alive(), "文件还开着，删除要等一等")
        finish.set()
        holder.join(10.0)
        deleting.join(30.0)
        self.assertEqual(answers[0].status_code, 200, answers[0].text)
        self.tasks.remove(task_id)
        self.assertFalse(info.dir.exists())

    def test_a_waiting_request_ends_at_once_when_the_task_is_being_deleted(self) -> None:
        """页面等新排序的那个请求最多等 25 秒，算一个在途的读请求。删除任务时它得马上
        结束——不然删除要等它，等满 5 秒就回绝。"""
        task_id = self._task("rank-jobs-deleting-while-waiting", _articles(60))
        answers = []

        def ask():
            answers.append(self._get(task_id))

        with self._slow_ranking(8.0):
            asking = threading.Thread(target=ask)
            asking.start()
            time.sleep(0.3)                      # 那个请求已经在等新的一版
            started = time.monotonic()
            response = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth)
            self.assertLess(time.monotonic() - started, 3.0, "不用等那个等着的请求")
            asking.join(30.0)
        self.assertEqual(response.status_code, 200, response.text)
        self.tasks.remove(task_id)
        self.assertEqual(answers[0].status_code, 200, answers[0].text)
        self.assertTrue(answers[0].json()["pending"])
        self._wait_until_idle()

    def test_a_count_stopped_because_the_task_folder_is_being_moved_is_not_an_error(self) -> None:
        """删除任务的时候后台正算的那一回不算了：不算出错，等着的请求不用干等，
        下一次请求照常算。"""
        task_id = self._task("rank-jobs-set-aside", _articles(60))
        with mock.patch.object(main_mod, "_al_rank_order",
                               side_effect=FolderSetAside("任务目录要挪走了")) as counting:
            started = time.monotonic()
            first = self._get(task_id)
            self.assertLess(time.monotonic() - started, 10, "没有东西可等，不该等满时限")
            self.assertTrue(first.json()["pending"])
            self._wait_until_idle()
            # 这一回不算出错；等着的请求发现没有东西可等，又排了一次（照样算不出来）
            self.assertGreaterEqual(counting.call_count, 1)
        good = self._get(task_id)
        self.assertEqual(good.status_code, 200, good.text)
        self.assertEqual(self._answer(good.json()), self._answer(self._counted_in_the_request(task_id)))

    def test_counting_in_the_request_while_the_task_folder_is_being_moved_is_refused_as_deleting(
            self) -> None:
        """在请求里现算的时候任务目录要挪走：和任务正在删除时一个说法（409）。"""
        task_id = self._task("rank-jobs-set-aside-here", _articles(60))
        with mock.patch.object(runtime_switches, "RANKING_IN_BACKGROUND", False), \
                mock.patch.object(main_mod, "_al_rank_order",
                                  side_effect=FolderSetAside("任务目录要挪走了")):
            response = self._get(task_id)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"], "任务正在被删除，请稍后重试。")

    def test_a_task_brought_back_from_the_trash_is_ranked_as_if_it_was_never_deleted(self) -> None:
        """删除的那一刻后台还没轮到算它的排序：等轮到时任务已经不在了。之后把任务目录从
        回收站放回来（删掉的目录可以手工找回），排序照常——不会一直回「任务不存在」。"""
        queued = self._task("rank-jobs-queued", _articles(80))
        blocking = self._task("rank-jobs-blocking", _articles(80))
        folder = tasks_mod.find_task(queued, str(main_mod.DATA_DIR)).dir
        with self._slow_ranking(0.6):
            self._get(blocking, "wait=0")           # 后台先忙着算另一个任务
            self.assertTrue(self._get(queued, "wait=0").json()["pending"])   # 这个任务排在其后
            removed = self.client.delete(f"/api/tasks/{queued}", headers=self.auth)
        self.assertEqual(removed.status_code, 200, removed.text)
        self._wait_until_idle()
        moved = Path(str(main_mod.DATA_DIR)) / tasks_mod.TRASH_DIRNAME / removed.json()["trash"]
        shutil.move(str(moved), str(folder))
        brought_back = self._get(queued)
        self.assertEqual(brought_back.status_code, 200, brought_back.text)
        self.assertTrue(brought_back.json()["available"])
        self.assertEqual(self._answer(brought_back.json()),
                         self._answer(self._counted_in_the_request(queued)))

    # ---- 后台排一次 ----

    def test_requests_during_a_count_do_not_count_twice(self) -> None:
        task_id = self._task("rank-jobs-once", _articles(120))
        with mock.patch.object(main_mod, "_al_rank_compute",
                               wraps=main_mod._al_rank_compute) as computing:
            with self._slow_ranking(0.6):
                self._get(task_id, "wait=0")
                self._get(task_id, "wait=0")
                self._get(task_id, "wait=0")
                self._get(task_id)
            self._wait_until_idle()
            self.assertEqual(computing.call_count, 1)
        self.assertEqual(self._answer(self._get(task_id, "wait=0").json()),
                         self._answer(self._counted_in_the_request(task_id)))

    def test_data_that_changes_during_a_count_is_counted_next_without_another_request(self) -> None:
        task_id = self._task("rank-jobs-moving", _articles(120))
        original = main_mod._al_rank_compute
        counted, go_on = threading.Event(), threading.Event()
        calls = []

        def pausing(task, screener, user, publish, identity=None):
            calls.append(1)
            result = original(task, screener, user, publish, identity=identity)
            if len(calls) == 1:
                counted.set()            # 这一版的数据读完了，先不收尾
                go_on.wait(10.0)
            return result

        answers = []

        def ask():
            answers.append(self._get(task_id))

        with mock.patch.object(main_mod, "_al_rank_compute", pausing):
            self._get(task_id, "wait=0")
            self.assertTrue(counted.wait(10.0))
            db_mod.save_decision(self._db(task_id), "K119", "exclude", "", "", [])   # 算的时候存了一条
            asking = threading.Thread(target=ask)
            asking.start()
            time.sleep(0.3)              # 那个请求已经到了服务器，在等新的那一版
            go_on.set()
            asking.join(30.0)
            self._wait_until_idle()
        self.assertEqual(len(calls), 2)
        # 等着的请求可能先带着上一版回来（后台又给出了一份就先回，见 RankingJobs.ready 的
        # 说明）：机器慢的时候接着算的那一版还没好。那就再问，问到的必须是最新的那一版。
        for _ in range(3):
            if "pending" not in answers[-1].json():
                break
            answers.append(self._get(task_id))
        self.assertEqual(answers[-1].status_code, 200, answers[-1].text)
        self.assertNotIn("pending", answers[-1].json())
        self.assertEqual(self._answer(answers[-1].json()),
                         self._answer(self._counted_in_the_request(task_id)))

    # ---- 主题聚类：先给前面的，后台把它走完 ----

    @staticmethod
    @contextmanager
    def _walking(per_call: int):
        """把「行数多」的门槛压低，让遍历每次只走这么多步（行数多的时候才分几次走）。"""
        go = topic_order.Walking.go

        def in_steps(walking, matrix, steps=None, seconds=None, at_least=0):
            return go(walking, matrix, steps=per_call)

        with mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", 50), \
                mock.patch.object(topic_order.Walking, "go", in_steps):
            yield

    def _published(self):
        """记下后台先给出来的那几段：``(哪一版, 那一部分)``。"""
        published = []
        return published, lambda version, part: published.append((version, part))

    def test_a_short_cluster_order_is_counted_in_one_go(self) -> None:
        task_id = self._task("rank-jobs-cluster-short", _articles(200), labelled=4)
        self._settings(task_id, strategy="cluster")
        published, note = self._published()
        version, whole = main_mod._al_rank_compute(task_id, None, self.user, note)
        self.assertEqual(published, [])                      # 行数不多：不用先给
        self.assertIs(whole["complete"], True)
        self.assertEqual(_keys(whole), _keys(self._counted_in_the_request(task_id)))

    def test_a_long_cluster_order_gives_the_front_first_and_the_whole_order_afterwards(self) -> None:
        task_id = self._task("rank-jobs-cluster-front", _articles(200), labelled=4)
        self._settings(task_id, strategy="cluster")
        published, note = self._published()
        with mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", 50):
            version, whole = main_mod._al_rank_compute(task_id, None, self.user, note)
            expected = _keys(self._counted_in_the_request(task_id))
        front = published[0][1]
        self.assertEqual((published[0][0], front["complete"], whole["complete"]),
                         (version, False, True))
        # 前面那一段也是一份完整的顺序：走到的前面按聚类排，后面还没走的先按导入顺序排着
        self.assertEqual(sorted(_keys(front)), sorted(_keys(whole)))
        self.assertEqual(_keys(front)[:main_mod._CLUSTER_HEAD + 1],
                         _keys(whole)[:main_mod._CLUSTER_HEAD + 1])
        self.assertEqual(_keys(whole), expected)

    def test_a_long_cluster_walk_is_finished_by_follow_up_counts_and_stays_the_same_order(self) -> None:
        task_id = self._task("rank-jobs-cluster-cut", _articles(200), labelled=4)
        self._settings(task_id, strategy="cluster")
        published, note = self._published()
        with self._walking(5):
            counted = main_mod._al_rank_compute(task_id, None, self.user, note)
            walked, parts, lengths = 1 + 5 + 5, [counted[1]], [1 + 5 + 5]   # 先给的走了 5 步，接着又 5 步
            while len(counted) == 3:
                self.assertIs(counted[1]["complete"], False)
                counted = counted[2](note)
                walked += 5
                parts.append(counted[1])
                lengths.append(walked)
            expected = _keys(self._counted_in_the_request(task_id))
        self.assertIs(counted[1]["complete"], True)
        self.assertEqual(_keys(counted[1]), expected)     # 分几次走，和一遍走完一样
        for part, length in zip(parts, lengths):
            length = min(length, len(expected))
            self.assertEqual(_keys(part)[:length], expected[:length])
            self.assertEqual(sorted(_keys(part)), sorted(expected))

    def test_a_waiting_request_for_a_long_cluster_order_brings_the_front_first(self) -> None:
        """行数多的主题聚类：等着的请求不用等到整个顺序——前面的那一段一到就带着它回来
        （标明还在算、带着这一份的编号），页面带着编号接着等。"""
        task_id = self._task("rank-jobs-cluster-wait", _articles(200), labelled=4)
        self._settings(task_id, strategy="cluster")
        expected = _keys(self._counted_in_the_request(task_id))
        walking, released, asked = topic_order.Walking.go, threading.Event(), threading.Event()
        compute = main_mod._al_rank_compute

        def delayed(task, screener, user, publish, identity=None):
            asked.wait(10.0)        # 等第一个请求拿到了回答再开始算：前面那一段一定在那之后才到
            return compute(task, screener, user, publish, identity=identity)

        def in_steps(walking_object, matrix, steps=None, seconds=None, at_least=0):
            result = walking(walking_object, matrix, steps=steps if steps is not None else 20)
            if steps is None:
                released.wait(10.0)        # 前面那一段给出去之后先停住
            return result

        def waited(query):
            started = time.perf_counter()
            return self._get(task_id, query).json(), time.perf_counter() - started

        try:
            with mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", 50), \
                    mock.patch.object(topic_order.Walking, "go", in_steps), \
                    mock.patch.object(main_mod, "_al_rank_compute", delayed), \
                    mock.patch.object(main_mod, "_AL_RANK_WAIT_SECONDS", 6.0):
                nothing, _ = waited("wait=0")
                self.assertEqual((nothing["pending"], nothing["available"], nothing["sequence"]),
                                 (True, False, 0))
                asked.set()
                front, seconds = waited("wait=1&seen=0")
                self.assertLess(seconds, 3.0, "前面的那一段到了，等着的请求不该等满时限才回来")
                # 页面已经有了这一份：带着它的编号再等，后台停着没往下走，等到时限也只拿回这一份
                again, seconds = waited("wait=1&seen=" + str(front["sequence"]))
                self.assertGreaterEqual(seconds, 5.5)
                self.assertEqual(_keys(again), _keys(front))
                # 页面手上什么都没有（更旧的编号）：这一份已经在，不用等，马上给
                at_once, seconds = waited("wait=1&seen=0")
                self.assertLess(seconds, 3.0)
                self.assertEqual(_keys(at_once), _keys(front))
        finally:
            released.set()
        self.assertIs(front["pending"], True)
        self.assertIs(front["complete"], False)
        self.assertEqual(sorted(_keys(front)), sorted(expected))
        self.assertEqual(_keys(front)[:main_mod._CLUSTER_HEAD + 1],
                         expected[:main_mod._CLUSTER_HEAD + 1])
        self._wait_until_idle()
        whole = self._get(task_id).json()
        self.assertNotIn("pending", whole)
        self.assertNotIn("sequence", whole)
        self.assertIs(whole["complete"], True)
        self.assertEqual(_keys(whole), expected)

    def test_the_first_waiting_request_gets_the_front_without_a_copy_number(self) -> None:
        """页面第一次等着的时候手上没有任何一份，请求不带编号：前面的那一段一到就带着它
        回来，不等整个顺序、也不等时限（每判几条就重新排一次，回回都是这样的第一次）。"""
        task_id = self._task("rank-jobs-cluster-first", _articles(200), labelled=4)
        self._settings(task_id, strategy="cluster")
        expected = _keys(self._counted_in_the_request(task_id))
        walking, released = topic_order.Walking.go, threading.Event()
        compute = main_mod._al_rank_compute

        def at_once(task, screener, user, publish, identity=None):
            return compute(task, screener, user, publish, identity=identity)

        def in_steps(walking_object, matrix, steps=None, seconds=None, at_least=0):
            result = walking(walking_object, matrix, steps=steps if steps is not None else 20)
            if steps is None:
                released.wait(10.0)        # 前面那一段给出去之后先停住
            return result

        def waited(query):
            started = time.perf_counter()
            return self._get(task_id, query).json(), time.perf_counter() - started

        try:
            with mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", 50), \
                    mock.patch.object(topic_order.Walking, "go", in_steps), \
                    mock.patch.object(main_mod, "_al_rank_compute", at_once), \
                    mock.patch.object(main_mod, "_AL_RANK_WAIT_SECONDS", 6.0):
                front, seconds = waited("wait=1")
                self.assertLess(seconds, 3.0, "前面的那一段到了，不带编号的请求也不该等满时限")
                # 页面现在有了这一份：带着它的编号再等，后台停着没往下走，等到时限也只拿回这一份
                again, seconds = waited("wait=1&seen=" + str(front["sequence"]))
                self.assertGreaterEqual(seconds, 5.5)
                self.assertEqual(_keys(again), _keys(front))
        finally:
            released.set()
        self.assertIs(front["pending"], True)
        self.assertIs(front["complete"], False)
        self.assertEqual(sorted(_keys(front)), sorted(expected))
        self.assertEqual(_keys(front)[:main_mod._CLUSTER_HEAD + 1],
                         expected[:main_mod._CLUSTER_HEAD + 1])
        self._wait_until_idle()
        whole = self._get(task_id).json()
        self.assertNotIn("pending", whole)
        self.assertEqual(_keys(whole), expected)


class RankingJobsAloneTest(unittest.TestCase):
    """排队的规矩本身：不经过接口，用一个假的「算一版」。"""

    def _wait_until_idle(self, jobs: RankingJobs) -> None:
        deadline = time.monotonic() + 30.0
        while not jobs.idle() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(jobs.idle(), "后台还在算")

    def _pausing_compute(self, answers, calls, counted, go_on):
        """假的算法：第几回算就给第几个结果；第一回算完先停住，等放行再收尾。"""
        def compute(publish):
            calls.append(1)
            if len(calls) == 1:
                counted.set()
                go_on.wait(10.0)
            return answers[min(len(calls), len(answers)) - 1]
        return compute

    def test_a_newer_version_asked_for_while_counting_is_counted_next_without_another_request(self) -> None:
        jobs = RankingJobs()
        counted, go_on = threading.Event(), threading.Event()
        calls = []
        compute = self._pausing_compute([("v1", {"order": [1]}), ("v2", {"order": [2]})],
                                        calls, counted, go_on)
        self.assertEqual(jobs.ask("k", "v1", compute), (None, None, False))
        self.assertTrue(counted.wait(10.0))
        jobs.ask("k", "v2", compute)            # 算的时候要的已经是另一版
        go_on.set()
        self._wait_until_idle(jobs)
        self.assertEqual(len(calls), 2)
        self.assertEqual(jobs.ask("k", "v2", compute), ({"order": [2]}, None, True))

    def test_a_version_that_nobody_asked_for_is_not_counted_again_and_again(self) -> None:
        """要的是 v1，开始算的时候数据已经是 v2：算出来的 v2 如实记着，但不再自己接着算。
        没有人来要的话，想要的那一版（v1）永远不是算出来的那一版（v2），接着算就停不下来：
        占满一个处理器核，别的排序全排在它后面。"""
        jobs = RankingJobs()
        calls = []

        def compute(publish):
            calls.append(1)
            if len(calls) > 3:
                raise AssertionError("没有人再来要，不该一遍遍地算")
            return "v2", {"order": [2]}

        self.assertEqual(jobs.ask("k", "v1", compute), (None, None, False))
        self._wait_until_idle(jobs)
        time.sleep(0.3)
        self.assertEqual(len(calls), 1)
        self.assertEqual(jobs.ask("k", "v2", compute), ({"order": [2]}, None, True))   # 这一份就是 v2 的
        self.assertEqual(len(calls), 1)

    def test_a_count_that_cannot_say_which_version_it_counted_is_not_repeated(self) -> None:
        jobs = RankingJobs()
        calls = []

        def compute(publish):
            calls.append(1)
            if len(calls) > 3:
                raise AssertionError("说不准算的是哪一版，不该自己一遍遍地算")
            return None, {"order": [1]}        # 算的时候库读不了，说不准这是哪一版

        self.assertEqual(jobs.ask("k", "v1", compute), (None, None, False))
        self._wait_until_idle(jobs)
        time.sleep(0.3)
        self.assertEqual(len(calls), 1)
        # 下一次请求照样要它算：算不说是哪一版，就再算，手里那一份先给
        remembered, error, fresh = jobs.ask("k", "v1", compute)
        self.assertEqual((remembered, error, fresh), ({"order": [1]}, None, False))
        self._wait_until_idle(jobs)
        self.assertEqual(len(calls), 2)

    def test_a_count_that_comes_back_with_nothing_keeps_what_is_there_and_is_not_an_error(self) -> None:
        """算到一半任务目录要挪走：这一回什么都没算出来——手里有的照旧，不算出错，
        下一次要同一版再排一次。"""
        jobs = RankingJobs()
        calls = []
        answers = [({"order": ["old"]}, "v1"), (None, "v2"), ({"order": ["new"]}, "v2")]

        def compute(publish):
            counted, version = answers[min(len(calls), 2)]
            calls.append(1)
            return version, counted

        jobs.ask("k", "v1", compute)
        self._wait_until_idle(jobs)
        self.assertEqual(jobs.ask("k", "v2", compute), ({"order": ["old"]}, None, False))
        self._wait_until_idle(jobs)
        self.assertTrue(jobs.ready("k", "v2"))    # 没有东西可等了
        self.assertEqual(len(calls), 2)
        self.assertEqual(jobs.ask("k", "v2", compute), ({"order": ["old"]}, None, False))
        self._wait_until_idle(jobs)
        self.assertEqual(jobs.ask("k", "v2", compute), ({"order": ["new"]}, None, True))
        self.assertEqual(len(calls), 3)

    def test_nothing_is_written_into_a_task_folder_that_is_being_moved(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="rf_218_ranking_aside_")
        self.addCleanup(folder.cleanup)
        store = Path(folder.name) / "al_rank_a.json"
        part = {"available": True, "order": []}
        self.assertTrue(ranking_jobs_mod.stand_aside(Path(folder.name), 1.0))
        ranking_jobs_mod._saved(store, "v1", part)
        self.assertEqual(list(Path(folder.name).iterdir()), [])
        ranking_jobs_mod.resume(Path(folder.name))
        ranking_jobs_mod._saved(store, "v1", part)
        self.assertEqual(json.loads(store.read_text(encoding="utf-8")),
                         {"version": "v1", "order": part, "settings": None})

    def test_a_final_error_is_given_every_time_and_as_a_new_object(self) -> None:
        jobs = RankingJobs()
        calls = []
        refusal = HTTPException(status_code=400, detail={"message": "只有一类标签"})

        def refusing(publish):
            calls.append(1)
            raise refusal

        self.assertEqual(jobs.ask("k", "v1", refusing), (None, None, False))
        self._wait_until_idle(jobs)
        first = jobs.ask("k", "v1", refusing)
        second = jobs.ask("k", "v1", refusing)
        self.assertEqual((first[2], second[2]), (True, True))
        self.assertEqual((first[1].status_code, first[1].detail), (400, {"message": "只有一类标签"}))
        self.assertIsNot(first[1], refusal)
        self.assertIsNot(second[1], first[1])
        self.assertEqual(len(calls), 1)

    def test_a_failure_is_given_to_one_request_and_tried_again_by_the_next(self) -> None:
        jobs = RankingJobs()
        calls = []

        def failing(publish):
            calls.append(1)
            raise RuntimeError("一时的事")

        self.assertEqual(jobs.ask("k", "v1", failing), (None, None, False))
        self._wait_until_idle(jobs)
        remembered, error, fresh = jobs.ask("k", "v1", failing)
        self.assertEqual((remembered, fresh), (None, True))
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual(jobs.ask("k", "v1", failing), (None, None, False))   # 下一次再试
        self._wait_until_idle(jobs)
        self.assertEqual(len(calls), 2)
        self.assertIsInstance(jobs.ask("k", "v1", failing)[1], RuntimeError)

    def test_a_version_that_failed_is_counted_again_after_another_version_succeeded(self) -> None:
        """某一版算错了（数据决定的错），之后另一版算成了：再要失败的那一版时重新算它、
        照原样给它的错——不能把别的版本的顺序当成它的给出去。"""
        jobs = RankingJobs()
        calls = []

        def compute(version):
            def run(publish):
                calls.append(version)
                if version == "a":
                    raise HTTPException(status_code=400, detail={"message": "只有一类标签"})
                return version, {"order": [version]}
            return run

        jobs.ask("k", "a", compute("a"))
        self._wait_until_idle(jobs)
        jobs.ask("k", "b", compute("b"))
        self._wait_until_idle(jobs)
        remembered, error, fresh = jobs.ask("k", "a", compute("a"))
        self.assertEqual((remembered, error, fresh), ({"order": ["b"]}, None, False))
        self._wait_until_idle(jobs)
        self.assertEqual(calls, ["a", "b", "a"])
        again = jobs.ask("k", "a", compute("a"))
        self.assertEqual((again[1].status_code, again[2]), (400, True))
        self.assertEqual(len(calls), 3)

    def test_resuming_a_folder_that_is_gone_drops_what_was_remembered_for_it(self) -> None:
        """任务目录删掉了：给它记的都不要了（之后从回收站放回来，排序从头来）。目录还在
        （没删成）的话，记着的照旧。"""
        whole = {"order": [{"zotero_key": "K1", "score": 0.5}], "available": True, "n_labeled": 7,
                 "strategy": "max", "seed": 1}

        def compute(publish):
            return "v1", whole

        with tempfile.TemporaryDirectory(prefix="rf_218_ranking_gone_") as parent:
            gone, kept = Path(parent) / "gone", Path(parent) / "kept"
            jobs = RankingJobs()
            for folder in (gone, kept):
                folder.mkdir()
                jobs.ask(folder.name, "v1", compute, folder / "al_rank_someone.json")
            self._wait_until_idle(jobs)
            (kept / "al_rank_someone.json").unlink()      # 留着的这一份只在内存里：文件删了也还得在
            ranking_jobs_mod.stand_aside(gone, 1.0)
            ranking_jobs_mod.stand_aside(kept, 1.0)
            shutil.rmtree(gone)
            ranking_jobs_mod.resume(gone, jobs)
            ranking_jobs_mod.resume(kept, jobs)
            self.assertEqual(jobs.ask(gone.name, "v1", compute, gone / "al_rank_someone.json"),
                             (None, None, False))
            self.assertEqual(jobs.ask(kept.name, "v1", compute, kept / "al_rank_someone.json"),
                             (whole, None, True))
            self._wait_until_idle(jobs)

    def test_the_background_is_not_idle_while_it_finishes_a_count_whose_task_is_gone(self) -> None:
        """任务删掉了、记录也丢了：后台手上那一回还没算完。线程只有一条，这时候不算闲着。"""
        with tempfile.TemporaryDirectory(prefix="rf_218_ranking_busy_") as folder:
            jobs = RankingJobs()
            counted, go_on = threading.Event(), threading.Event()

            def compute(publish):
                counted.set()
                go_on.wait(10.0)
                return "v1", {"order": [1]}

            jobs.ask("k", "v1", compute, Path(folder) / "al_rank_someone.json")
            self.assertTrue(counted.wait(10.0))
            ranking_jobs_mod.stand_aside(Path(folder), 1.0)
            jobs.forget_folder(ranking_jobs_mod._folder_key(Path(folder)))
            self.assertFalse(jobs.idle())
            go_on.set()
            self._wait_until_idle(jobs)
            self.assertTrue(jobs.idle())

    def test_the_front_part_does_not_count_as_the_whole_order(self) -> None:
        jobs = RankingJobs()
        counted, go_on = threading.Event(), threading.Event()
        calls = []

        def compute(publish):
            calls.append(1)
            publish("v1", {"order": [1, 2], "complete": False})
            counted.set()
            go_on.wait(10.0)
            return "v1", {"order": [2, 1], "complete": True}

        self.assertEqual(jobs.ask("k", "v1", compute), (None, None, False))
        self.assertTrue(counted.wait(10.0))
        self.assertTrue(jobs.ready("k", "v1", 0))     # 前面那一段到了：拿着旧编号等着的请求可以先把它带回去
        remembered, _, fresh, seen = jobs.ask_noted("k", "v1", compute)
        self.assertEqual((remembered["order"], remembered["complete"], fresh, seen), ([1, 2], False, False, 1))
        self.assertFalse(jobs.ready("k", "v1", seen))  # 这一段页面有了，整个顺序还没有：接着等
        self.assertFalse(jobs.ready("k", "v1"))        # 不带编号的请求等到整个顺序
        go_on.set()
        self._wait_until_idle(jobs)
        self.assertTrue(jobs.ready("k", "v1", seen))
        self.assertEqual(jobs.ask("k", "v1", compute), ({"order": [2, 1], "complete": True}, None, True))

    def test_a_part_that_nobody_is_completing_is_started_again_by_the_next_request(self) -> None:
        jobs = RankingJobs()
        calls = []

        def interrupted(publish):
            calls.append(1)
            return "v1", {"order": [1, 2], "complete": False}     # 走到一半停了，没有人接着走

        def finished(publish):
            calls.append(1)
            return "v1", {"order": [2, 1], "complete": True}

        jobs.ask("k", "v1", interrupted)
        self._wait_until_idle(jobs)
        self.assertTrue(jobs.ready("k", "v1"))            # 没有人在补全：不用等
        remembered, error, fresh = jobs.ask("k", "v1", finished)
        self.assertEqual((remembered, error, fresh), ({"order": [1, 2], "complete": False}, None, False))
        self._wait_until_idle(jobs)
        self.assertEqual(len(calls), 2)                    # 下一次请求让它从头把这一版走完
        self.assertEqual(jobs.ask("k", "v1", finished), ({"order": [2, 1], "complete": True}, None, True))

    def test_work_that_is_not_finished_is_continued_at_the_back_of_the_queue(self) -> None:
        jobs = RankingJobs()
        calls = []

        def compute(publish):
            calls.append("start")
            publish("v", {"order": [1], "complete": False})
            return "v", {"order": [1], "complete": False}, more

        def more(publish):
            calls.append("more")
            return "v", {"order": [1, 2], "complete": True}

        self.assertEqual(jobs.ask("k", "v", compute), (None, None, False))
        self._wait_until_idle(jobs)
        self.assertEqual(calls, ["start", "more"])
        self.assertEqual(jobs.ask("k", "v", compute), ({"order": [1, 2], "complete": True}, None, True))

    def test_a_part_that_is_still_being_completed_is_given_but_waited_for(self) -> None:
        jobs = RankingJobs()
        gate = threading.Event()

        def compute(publish):
            publish("v", {"order": [1], "complete": False})
            return "v", {"order": [1], "complete": False}, more

        def more(publish):
            gate.wait(10.0)
            return "v", {"order": [1, 2], "complete": True}

        def from_the_start(publish):
            raise AssertionError("同一版还在补全，不该换成从头再算")

        jobs.ask("k", "v", compute)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and jobs.ask("k", "v", compute)[0] is None:
            time.sleep(0.01)                               # 等前面那一段给出去
        self.assertFalse(jobs.ready("k", "v"))
        remembered, error, fresh = jobs.ask("k", "v", from_the_start)
        self.assertEqual((remembered, error, fresh), ({"order": [1], "complete": False}, None, False))
        self.assertFalse(jobs.ready("k", "v"))
        gate.set()
        self._wait_until_idle(jobs)
        self.assertEqual(jobs.ask("k", "v", from_the_start), ({"order": [1, 2], "complete": True}, None, True))
        self.assertTrue(jobs.ready("k", "v"))

    def test_one_count_at_a_time_and_the_rest_in_the_order_asked(self) -> None:
        jobs = RankingJobs()
        counted, go_on = threading.Event(), threading.Event()
        first, second = [], []

        def slow(publish):
            first.append(1)
            counted.set()
            go_on.wait(10.0)
            return "a", {"order": []}

        def quick(publish):
            second.append(1)
            return "b", {"order": []}

        jobs.ask("first", "a", slow)
        self.assertTrue(counted.wait(10.0))
        jobs.ask("second", "b", quick)
        time.sleep(0.2)
        self.assertEqual((len(first), len(second)), (1, 0))
        go_on.set()
        self._wait_until_idle(jobs)
        self.assertEqual((len(first), len(second)), (1, 1))

    def test_the_answer_is_written_once_per_version_and_read_back(self) -> None:
        jobs = RankingJobs()
        whole = {"order": [{"zotero_key": "K1", "score": 0.5}, {"zotero_key": "K2", "score": None}],
                 "available": True, "n_labeled": 7, "strategy": "max", "seed": 1}
        with tempfile.TemporaryDirectory(prefix="rf_218_ranking_file_") as folder:
            store = Path(folder) / "al_rank_someone.json"
            with mock.patch.object(ranking_jobs_mod, "_saved", wraps=ranking_jobs_mod._saved) as writing:
                jobs.ask("k", "v1", lambda publish: ("v1", whole), store)
                self._wait_until_idle(jobs)
                jobs.ask("k", "v1", lambda publish: ("v1", whole), store)
            self.assertEqual(writing.call_count, 1)
            self.assertEqual(ranking_jobs_mod._loaded(store), (whole, "v1"))
            store.write_text("{not json", encoding="utf-8")
            self.assertEqual(ranking_jobs_mod._loaded(store), (None, None))
            store.write_text(json.dumps({"version": "v9", "order": {"available": False, "order": []}}),
                             encoding="utf-8")
            self.assertEqual(ranking_jobs_mod._loaded(store), (None, None))    # 没有算好的那份不当数
            # 样子不对的（顺序里不是一条条文献、少了字段、字段类型不对）同样当没有：
            # 不能让它进了回答，让这个人的每次排序请求都出错
            without_labels = {key: value for key, value in whole.items() if key != "n_labeled"}
            for broken in ({**whole, "order": ["K1"]}, without_labels, {**whole, "seed": "1"}, ["K1"]):
                store.write_text(json.dumps({"version": "v9", "order": broken}), encoding="utf-8")
                self.assertEqual(ranking_jobs_mod._loaded(store), (None, None), broken)

    def test_the_whole_order_of_a_version_is_written_once_even_if_the_background_gives_it_twice(self) -> None:
        """后台把同一版的整个顺序给了两回（算的时候先给一次，收尾又给一次）：文件只写一回。"""
        jobs = RankingJobs()
        whole = {"order": [{"zotero_key": "K1", "score": 0.5}], "available": True, "n_labeled": 7,
                 "strategy": "max", "seed": 1}

        def twice(publish):
            publish("v1", whole)
            return "v1", whole

        with tempfile.TemporaryDirectory(prefix="rf_218_ranking_file_") as folder:
            with mock.patch.object(ranking_jobs_mod, "_saved", wraps=ranking_jobs_mod._saved) as writing:
                jobs.ask("k", "v1", twice, Path(folder) / "al_rank_someone.json")
                self._wait_until_idle(jobs)
            self.assertEqual(writing.call_count, 1)

    def test_a_kept_order_counted_under_other_settings_is_not_given_as_the_previous_one(self) -> None:
        """排序设置换了就是另一套：按原来的设置算的那一份不读回来、也不先给页面。"""
        jobs = RankingJobs()
        whole = {"order": [{"zotero_key": "K1", "score": 0.5}], "available": True, "n_labeled": 7,
                 "strategy": "max", "seed": 1}
        with tempfile.TemporaryDirectory(prefix="rf_218_ranking_file_") as folder:
            store = Path(folder) / "al_rank_someone.json"
            jobs.ask("k", "v1", lambda publish: ("v1", whole), store, "settings-a")
            self._wait_until_idle(jobs)
            self.assertEqual(ranking_jobs_mod._loaded(store, "settings-a"), (whole, "v1"))
            self.assertEqual(ranking_jobs_mod._loaded(store, "settings-b"), (None, None))
            self.assertEqual(ranking_jobs_mod._loaded(store), (whole, "v1"))    # 不问是哪套设置的不查这一层
            counted, go_on = threading.Event(), threading.Event()
            calls = []

            def waiting(publish):
                calls.append(1)
                counted.set()
                go_on.wait(10.0)
                return "v1", whole

            restarted = RankingJobs()
            try:
                self.assertEqual(restarted.ask_noted("k", "v1", waiting, store, "settings-b"),
                                 (None, None, False, 0))
                self.assertTrue(counted.wait(10.0))
            finally:
                go_on.set()
            self._wait_until_idle(restarted)
            self.assertEqual(len(calls), 1)
            self.assertEqual(
                RankingJobs().ask("k", "v1", lambda publish: ("v1", whole), store, "settings-b"),
                (whole, None, True))

    def test_a_request_that_carries_an_older_or_a_newer_copy_number(self) -> None:
        """页面带着的编号比后台给过的旧：马上回（先把页面缺的那一份给它）；和后台给过的一样：
        等下一份；和后台给过的对不上——比它新也好（页面从别处拿到过更大的编号）——也马上回，
        给它一份、让页面换回后台认得的编号；什么都没带：等整个顺序。"""
        jobs = RankingJobs()
        whole = {"order": [{"zotero_key": "K1", "score": 0.5}], "available": True, "n_labeled": 7,
                 "strategy": "max", "seed": 1}
        counted, go_on = threading.Event(), threading.Event()

        def waiting(publish):
            counted.set()
            go_on.wait(10.0)
            return "v1", whole

        try:
            self.assertEqual(jobs.ask_noted("k", "v1", waiting), (None, None, False, 0))
            self.assertTrue(counted.wait(10.0))
            self.assertFalse(jobs.ready("k", "v1"))
            self.assertFalse(jobs.ready("k", "v1", 0, 0))
            self.assertTrue(jobs.ready("k", "v1", 5, 0))
        finally:
            go_on.set()
        self._wait_until_idle(jobs)
        self.assertTrue(jobs.ready("k", "v1", 1, 1))                     # 整个顺序好了，不用等
        counted, go_on = threading.Event(), threading.Event()

        def waiting_again(publish):
            counted.set()
            go_on.wait(10.0)
            return "v2", whole

        try:
            self.assertEqual(jobs.ask_noted("k", "v2", waiting_again)[1:], (None, False, 1))
            self.assertTrue(counted.wait(10.0))
            self.assertTrue(jobs.ready("k", "v2", 0, 0))
            self.assertFalse(jobs.ready("k", "v2", 1, 1))
            self.assertTrue(jobs.ready("k", "v2", 9, 9))
        finally:
            go_on.set()
        self._wait_until_idle(jobs)


if __name__ == "__main__":
    unittest.main()
