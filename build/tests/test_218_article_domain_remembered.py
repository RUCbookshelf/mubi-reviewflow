# -*- coding: utf-8 -*-
"""属主库里只跟文献目录有关的那一部分按目录版本记住（custom_backend.article_catalog）。

打开任务、看列表、保存后刷新计数，原来每次请求都把全部文献的紧凑行读出来、读整张来源关联表、
逐个来源数全库。现在这三样每个文献库记住最近的一版，用之前核对版本；本人的决定不记，每次从
决定表只读文献键和结论两列。

这里全部走真实接口，钉住：

- **结果相同**：开关开、关两种情况下，整条队列、只取计数、工作区概览、决定列表、列表筛选的回答
  逐字节相同——任务里有重复文献、已归档的报告、标题复核未结的、两个来源且复筛阶段限定了来源、
  暂时跳过的、全文未获取的；团队任务（两个人投过票）同样比一遍；
- **读的遍数**：第一次读把文献目录读一遍，之后的请求不再读；一次只读请求只核对一次版本；
  保存一条决定、看一次列表都不算文献目录变了；
- **本进程的写入**：保存决定、暂时跳过、导入一批文献、归档和取消归档、关掉标题复核、改阶段的来源范围
  之后，回答和关掉开关时相同；导入之后文献目录重读了一遍；版本核对看不出来的改动靠写入流水兜住；
- **外部直接改库**（用 sqlite3 直接改，不经产品代码）：标成重复、改标题复核的状态、改复核成员的
  标记、归档和取消归档、改一条来源关联、存一条决定——下一次请求读到新数据；
- 抬目录版本的触发器不全的库不记，每次照原来的做法读；
- 放得太久重算；记的库的个数和记的行数有上限；开关关着时什么都不记；
- 删除任务：记着的丢掉，库文件上没有留下打开的连接（文件能改名、任务目录能挪进回收站再挪回来）。

决定列表配标题的做法在 ``test_218_decision_titles``。

任务由 ``_open_reads_common`` 搭出来；直接读 SQLite 只用来取证和模拟外部改动。
"""
from __future__ import annotations

import gc
import importlib
import json
import os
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

fixture = tempfile.TemporaryDirectory(prefix="rf_article_domain_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from custom_backend import task_writes  # noqa: E402

import _open_reads_common as common  # noqa: E402

#: 「文献目录按版本记住」的开关；关着（总开关关着时也是）断言新做法的用例跳过。
NEW_WAY = runtime_switches.ARTICLE_DOMAIN_REMEMBERED

STAGES = ("screen", "fulltext", "coding")
NOTHING_READ = {"rows": 0, "sources": 0, "links": 0}
READ_ONCE = {"rows": 1, "sources": 1, "links": 1}
UPDATE_TRIGGER = ("CREATE TRIGGER IF NOT EXISTS workflow_catalog_update AFTER UPDATE ON articles "
                  "BEGIN UPDATE workflow_state SET catalog_revision=catalog_revision+1 WHERE singleton=1; END")


def needs_new_way(method):
    return unittest.skipUnless(NEW_WAY, "记住文献目录这个开关关着：走原来的做法")(method)


class RememberedCatalogTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        from custom_backend import article_catalog, main as main_mod

        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.article_catalog = article_catalog
        cls.main_mod = main_mod
        cls.builder = common.Builder(cls.client)
        cls.personal = common.PersonalTask(cls.builder, label="remembered")
        cls.team = common.TeamTask(cls.builder)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        shutil.rmtree(cls.main_mod.DATA_DIR / ".trash", ignore_errors=True)
        fixture.cleanup()

    def setUp(self):
        self.article_catalog._DOMAINS.clear()
        self.addCleanup(self.article_catalog._DOMAINS.clear)

    # -- 读法与比法 -----------------------------------------------------------
    def remembered(self, enabled):
        return mock.patch.object(runtime_switches, "ARTICLE_DOMAIN_REMEMBERED", enabled)

    def answers(self, who, base, source_id=None):
        return common.answers(self.client, who, base, source_id, counts=True)

    def assert_same(self, label, who, base, source_id=None):
        """开关开着和关着，每个读取接口的回答逐字节相同；返回开着时的回答（已解析）。"""
        with self.remembered(True):
            with_on = self.answers(who, base, source_id)
        with self.remembered(False):
            with_off = self.answers(who, base, source_id)
        self.assertEqual(sorted(with_on), sorted(with_off))
        for name in sorted(with_on):
            self.assertEqual(with_on[name][0], 200, f"{label} / {name}: {with_on[name][1][:400]}")
            self.assertEqual(with_on[name], with_off[name], f"{label} / {name}")
        return {name: json.loads(body) for name, (_status, body) in with_on.items()}

    def queue_keys(self, task=None, who=None, stage="screen", base=None):
        task = task or self.personal
        base = base or task.base
        response = self.client.get(f"{base}/work-queue/{stage}", headers=(who or task.owner).headers)
        self.assertEqual(response.status_code, 200, response.text[:400])
        return {item["key"] for item in response.json()["queue"]}

    def pending_of(self, answers):
        """一组回答里初筛队列上还没有决定的文献（整条队列里已决定的也列着，要看决定）。"""
        queue, decisions = answers["queue screen"], answers["decisions screen"]
        self.assertEqual((queue[0], decisions[0]), (200, 200), (queue[1][:400], decisions[1][:400]))
        decided = {row["zotero_key"] for row in json.loads(decisions[1])["decisions"]}
        return {item["key"] for item in json.loads(queue[1])["queue"]} - decided

    def pending_count(self, answers):
        """一组回答里只取计数（初筛）报的待定数。"""
        counts = answers["counts screen"]
        self.assertEqual(counts[0], 200, counts[1][:400])
        return json.loads(counts[1])["pending"]

    def pending_keys(self):
        """个人任务初筛队列里还没有决定的文献。"""
        response = self.client.get(f"{self.personal.base}/decisions", headers=self.personal.owner.headers)
        self.assertEqual(response.status_code, 200, response.text)
        decided = {row["zotero_key"] for row in response.json()["decisions"]}
        return self.queue_keys() - decided

    @contextmanager
    def counting(self):
        """这一段里，全部文献的紧凑行、来源清单、来源关联各被读了几遍。"""
        api = importlib.import_module("custom_backend.review_workflow_api")
        store = importlib.import_module("coscreen.review_workflow")
        counted = dict(NOTHING_READ)
        real_rows, real_sources, real_links = (api.WorkflowRuntime.article_rows, store.sources, store.source_links)

        def rows(*args, **kwargs):
            counted["rows"] += 1
            return real_rows(*args, **kwargs)

        def sources(*args, **kwargs):
            counted["sources"] += 1
            return real_sources(*args, **kwargs)

        def links(*args, **kwargs):
            counted["links"] += 1
            return real_links(*args, **kwargs)

        with mock.patch.object(api.WorkflowRuntime, "article_rows", staticmethod(rows)), \
                mock.patch.object(store, "sources", sources), \
                mock.patch.object(store, "source_links", links):
            yield counted

    def undo(self, library, *statements):
        """用完把库改回去。"""
        self.addCleanup(common.edit, library, *statements)

    def review_of(self, key):
        return self.builder.review_of(self.personal.library, key)

    def fresh_task(self, label, records):
        """一个新账号的新任务，只导入过一批文献：之后的导入直接生效。"""
        owner = self.builder.actor(label)
        _task_id, base, library = self.builder.new_task(owner, label)
        self.builder.import_reports(owner, base, "plain.ris", records)
        return owner, base, library

    # -- 结果相同 -------------------------------------------------------------
    def test_personal_answers_are_byte_for_byte_the_same_with_and_without_remembering(self):
        """任务里有重复、已归档、标题复核未结、两个来源且复筛限定了来源、跳过的、全文未获取的。"""
        answers = self.assert_same("personal task", self.personal.owner, self.personal.base, self.personal.source_a)
        screen = {item["key"] for item in answers["queue screen"]["queue"]}
        self.assertEqual(screen, {"S1", "S2", "S3", "S4", "U1", "L1", "B1", "B2", "B3"})
        self.assertEqual({item["key"] for item in answers["queue fulltext"]["queue"]}, {"S3"})
        self.assertEqual([item["key"] for item in answers["queue fulltext"]["not_retrieved"]], ["S1"])
        self.assertEqual(answers["counts screen"], {name: value for name, value in answers["queue screen"].items()
                                                   if name != "queue"})
        self.assertTrue(answers["list screen"]["items"])
        self.assertTrue(answers["list screen text"]["items"])
        self.assertGreater(answers["list screen"]["total_scope"], answers["list screen one source"]["total_scope"])

    def test_team_answers_are_byte_for_byte_the_same_for_both_members(self):
        for who in (self.team.owner, self.team.member):
            answers = self.assert_same(f"team task / {who.username}", who, self.team.base)
            self.assertEqual(answers["counts screen"], {name: value for name, value in answers["queue screen"].items()
                                                       if name != "queue"})
            self.assertEqual(answers["counts screen"]["scope_progress"]["completed"], 3)   # 两个人都投过票的三条

    # -- 读的遍数 -------------------------------------------------------------
    @needs_new_way
    def test_the_catalogue_is_read_once_and_then_not_again(self):
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(True):
            with self.counting() as first:
                before = self.answers(owner, base, self.personal.source_a)
            self.assertEqual(first, READ_ONCE)
            with self.counting() as again:
                after = self.answers(owner, base, self.personal.source_a)
            self.assertEqual(again, NOTHING_READ)
        self.assertEqual(before, after)
        self.assertEqual(len(self.article_catalog.remembered()), 1)

    @needs_new_way
    def test_one_read_request_checks_the_catalogue_version_once(self):
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(True):
            self.answers(owner, base)
            with mock.patch.object(self.article_catalog, "_stamp", wraps=self.article_catalog._stamp) as checked:
                for stage in STAGES:
                    for query in ("", "?view=counts"):
                        response = self.client.get(f"{base}/work-queue/{stage}{query}", headers=owner.headers)
                        self.assertEqual(response.status_code, 200, response.text[:300])
            self.assertEqual(checked.call_count, len(STAGES) * 2)

    @needs_new_way
    def test_a_decision_save_does_not_read_the_catalogue_again(self):
        owner, base = self.personal.owner, self.personal.base
        self.assertIn("B3", self.pending_keys())
        self.undo(self.personal.library, ("DELETE FROM decisions WHERE zotero_key=?", ("B3",)))
        with self.remembered(True):
            before = self.answers(owner, base)
            with self.counting() as counted:
                saved = self.builder.decide(owner, base, "B3", "exclude")
                after = self.answers(owner, base)
            self.assertEqual(counted["rows"], 0)
            # 保存之后这一次请求：不在待定里，待定数少一个（不只比开关开 / 关）。
            self.assertNotIn("B3", self.pending_of(after))
            self.assertEqual(self.pending_count(after), self.pending_count(before) - 1)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertNotIn("B3", self.pending_keys())
        self.assert_same("after a decision saved through the request path", owner, base)

    @needs_new_way
    def test_skipping_a_report_does_not_read_the_catalogue_again(self):
        owner, base = self.personal.owner, self.personal.base
        self.assertIn("B3", self.pending_keys())
        with self.remembered(True):
            before = json.loads(self.answers(owner, base)["counts screen"][1])
            with self.counting() as counted:
                skipped = self.builder.skip(owner, base, "B3")
                after = self.answers(owner, base)
            self.assertEqual(counted["rows"], 0)
        self.assertEqual(skipped.status_code, 200, skipped.text)
        self.undo(self.personal.library, ("DELETE FROM workflow_skip_order WHERE zotero_key=?", ("B3",)))
        self.assertEqual(json.loads(after["counts screen"][1])["skipped_pending"],
                         before["skipped_pending"] + 1)
        self.assert_same("after a report was skipped", owner, base)

    @needs_new_way
    def test_read_only_post_routes_do_not_count_as_writes(self):
        """列表筛选（看一遍再看了不少遍）、按键读取条目：这些 POST 只读，记住的文献目录不作废。"""
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(True):
            self.answers(owner, base)
            with self.counting() as counted:
                self.answers(owner, base)
                keyed = self.client.post(f"{base}/work-items/screen/keyed", json={"zotero_keys": ["S1", "B1"]},
                                         headers=owner.headers)
            self.assertEqual(counted, NOTHING_READ)
        self.assertEqual(keyed.status_code, 200, keyed.text[:300])

    @needs_new_way
    def test_a_failed_read_only_post_is_not_a_write_either(self):
        """列表筛选中途被拒（游标过期、来源不认识）：这次请求什么也没写，记住的文献目录不作废。"""
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(True):
            self.answers(owner, base)
            with self.counting() as counted:
                refused = []
                for stage in ("screen", "fulltext"):
                    response = self.client.post(f"{base}/work-queue/{stage}/filter",
                                                json=common.filter_body(cursor="not-a-cursor"), headers=owner.headers)
                    refused.append((response.status_code, response.text[:80]))
                    path = ("fulltext-worklist/query" if stage == "fulltext"
                            else f"work-queue/{stage}/filter")
                    response = self.client.post(f"{base}/{path}", json=common.filter_body(source_id="no-such-source"),
                                                headers=owner.headers)
                    refused.append((response.status_code, response.text[:80]))
                self.answers(owner, base)
            self.assertEqual(counted, NOTHING_READ)
        self.assertTrue(all(status in (400, 409, 422) for status, _text in refused), refused)

    @needs_new_way
    def test_a_member_opening_the_article_list_keeps_the_remembered_owner_catalogue(self):
        """成员看「全部文献」时，服务器把属主的文献目录同步进他的库：只动了成员的库，属主的没变。
        记住的属主目录因此不作废：之后的读取用的还是原来那一份（不是丢掉重读、重建出来的）。
        全队工作范围看的是各成员的库，这一次写入之后照设计整个重算一次，不在这里断言。"""
        member, base = self.team.member, self.team.base
        catalogue = self.article_catalog
        key = catalogue._library_key(self.team.library)
        with self.remembered(True):
            before = self.answers(member, base)
            remembered = catalogue._DOMAINS.get(key)
            self.assertIsNotNone(remembered, "成员读过任务之后，属主的文献目录应该记住了")
            for _ in range(3):
                listed = self.client.get(f"{base}/articles", headers=member.headers)
                self.assertEqual(listed.status_code, 200, listed.text[:300])
            after = self.answers(member, base)
            self.assertIs(catalogue._DOMAINS.get(key), remembered)
        self.assertEqual(after, before)
        self.assertTrue(json.loads(listed.text)["articles"])

    def member_catalog_revision(self):
        """成员库里文献目录的修订号（直接读库，只用来取证）。"""
        from coscreen import tasks as tasks_mod
        member_db = self.team.library.with_name(
            f"{tasks_mod.slugify_screener(self.team.member.username)}.db")
        with closing(sqlite3.connect(member_db, timeout=15)) as conn:
            return conn.execute("SELECT catalog_revision FROM workflow_state WHERE singleton=1").fetchone()[0]

    def open_article_list_as_the_member(self):
        listed = self.client.get(f"{self.team.base}/articles", headers=self.team.member.headers)
        self.assertEqual(listed.status_code, 200, listed.text[:300])
        return listed

    def test_opening_the_article_list_does_not_rewrite_an_unchanged_owner_catalogue(self):
        """决定列表带着目录修订号时：成员打开「全部文献」，属主的文献目录没变就不重写成员的库
        （成员库的目录修订号不动，也不算一次写入）；属主的目录改了，成员下一次打开时同步进来，
        修订号动这一次，再打开又不动。"""
        with mock.patch.object(runtime_switches, "DECISIONS_VERSION", True):
            self.open_article_list_as_the_member()
            settled, done = self.member_catalog_revision(), task_writes.state_of(self.team.task_id).done
            for _ in range(3):
                listed = self.open_article_list_as_the_member()
            self.assertTrue(json.loads(listed.text)["articles"])
            self.assertEqual(self.member_catalog_revision(), settled)
            self.assertEqual(task_writes.state_of(self.team.task_id).done, done)
            # 属主库里的一条文献被改了：这里不经产品直接改库，值不变，目录的修订号也会加一。
            common.edit(self.team.library,
                        ("UPDATE articles SET url=url WHERE zotero_key=(SELECT zotero_key FROM articles LIMIT 1)", ()))
            self.open_article_list_as_the_member()
            changed = self.member_catalog_revision()
            self.assertGreater(changed, settled)
            self.assertEqual(task_writes.state_of(self.team.task_id).done, done + 1)
            self.open_article_list_as_the_member()
            self.assertEqual(self.member_catalog_revision(), changed)

    def test_with_the_switch_off_opening_the_article_list_still_rewrites_the_catalogue(self):
        """开关关着照原来的做法：成员每打开一次「全部文献」，属主的文献目录都重写进成员的库。"""
        with mock.patch.object(runtime_switches, "DECISIONS_VERSION", False):
            self.open_article_list_as_the_member()
            before = self.member_catalog_revision()
            self.open_article_list_as_the_member()
            self.assertGreater(self.member_catalog_revision(), before)

    def test_an_empty_owner_catalogue_synced_for_the_first_time_counts_as_a_write(self):
        """负责人的目录是空的、成员第一次打开「全部文献」：这一遍真建了成员的库、写了
        同步标记（同步回 0 行，不是回「跳过」），流水要照算一次写入；再打开一次同步
        才是真的跳过，流水不动。"""
        owner, member = self.builder.actor("emptyowner"), self.builder.actor("emptymember")
        task_id, base, _library = self.builder.new_task(owner, "emptycatalogue")
        self.builder.invite(owner, base, member, owner_business="coder")
        with mock.patch.object(runtime_switches, "DECISIONS_VERSION", True):
            before = task_writes.state_of(task_id).done
            listed = self.client.get(f"{base}/articles", headers=member.headers)
            self.assertEqual(listed.status_code, 200, listed.text[:400])
            self.assertEqual(task_writes.state_of(task_id).done, before + 1)
            again = self.client.get(f"{base}/articles", headers=member.headers)
            self.assertEqual(again.status_code, 200, again.text[:400])
            self.assertEqual(task_writes.state_of(task_id).done, before + 1)

    def test_an_owner_library_without_the_catalogue_revision_column_still_syncs(self):
        """旧库的 workflow_state 缺 catalog_revision 这一列：修订号当读不出来（那边抛的
        是 IndexError），照旧交给原来的同步，成员打开「全部文献」不得报错。"""
        owner, member = self.builder.actor("legacyowner"), self.builder.actor("legacymember")
        task_id, base, library = self.builder.new_task(owner, "legacycatalogue")
        self.builder.import_reports(owner, base, "plain.ris", common.SECOND)
        self.builder.invite(owner, base, member, owner_business="coder")
        common.edit(library,
                    ("DROP TRIGGER workflow_catalog_insert", ()),
                    ("DROP TRIGGER workflow_catalog_update", ()),
                    ("DROP TRIGGER workflow_catalog_delete", ()),
                    ("CREATE TABLE workflow_state_kept AS SELECT singleton,version,team_latched,"
                     "stages_json,evidence_json FROM workflow_state", ()),
                    ("DROP TABLE workflow_state", ()),
                    ("ALTER TABLE workflow_state_kept RENAME TO workflow_state", ()))
        from coscreen import review_workflow as store
        with self.assertRaises(IndexError):
            store.catalog_revision(library)            # 手工搭的这种库：读修订号就是 IndexError
        with mock.patch.object(runtime_switches, "DECISIONS_VERSION", True):
            listed = self.client.get(f"{base}/articles", headers=member.headers)
        self.assertEqual(listed.status_code, 200, listed.text[:400])
        self.assertTrue(json.loads(listed.text)["articles"])

    @needs_new_way
    def test_an_import_reads_the_catalogue_again(self):
        owner, base, _library = self.fresh_task("imported", common.SECOND)
        with self.remembered(True):
            self.assertEqual(self.queue_keys(base=base, who=owner), {"B1", "B2", "B3"})
            with self.counting() as counted:
                self.builder.import_reports(owner, base, "more.ris", common.LATER)
                self.queue_keys(base=base, who=owner)
            self.assertEqual((counted["rows"], counted["links"]), (1, 1))   # 导入之后文献目录重读了一遍
        self.assertEqual(self.queue_keys(base=base, who=owner), {"B1", "B2", "B3", "X1"})
        self.assert_same("after an import", owner, base)

    # -- 本进程的写入 ---------------------------------------------------------
    def test_archiving_and_restoring_through_the_product(self):
        owner, base = self.personal.owner, self.personal.base
        self.assert_same("before restoring an archived report", owner, base)
        self.builder.restore(owner, base, self.personal.archived_operation)
        after = self.assert_same("after restoring an archived report", owner, base)
        self.assertIn("N1", {item["key"] for item in after["queue screen"]["queue"]})
        self.personal.archived_operation = self.builder.archive(owner, base, "N1")
        again = self.assert_same("after archiving it again", owner, base)
        self.assertNotIn("N1", {item["key"] for item in again["queue screen"]["queue"]})

    def test_closing_a_title_review_through_the_product(self):
        owner, base = self.personal.owner, self.personal.base
        review = self.review_of("T2")
        common.edit(self.personal.library, ("UPDATE title_duplicate_reviews SET status='pending' WHERE review_id=?", (review,)),
                    ("UPDATE title_duplicate_members SET imported_in_batch=1 WHERE review_id=?", (review,)))
        self.undo(self.personal.library, ("UPDATE title_duplicate_reviews SET status='pending' WHERE review_id=?", (review,)),
                  ("UPDATE title_duplicate_members SET imported_in_batch=1 WHERE review_id=?", (review,)))
        self.assertNotIn("T1", self.queue_keys())
        self.builder.settle_title_review(owner, base, review, "not_duplicate")
        after = self.assert_same("after closing a title review", owner, base)
        self.assertTrue({"T1", "T2"} <= {item["key"] for item in after["queue screen"]["queue"]})

    def test_changing_the_source_scope_of_a_stage_through_the_product(self):
        owner, base = self.personal.owner, self.personal.base
        self.builder.save_stages(owner, base, lambda stages: stages["fulltext"].update(
            mode="selected", source_ids=[self.personal.source_a]))
        self.assertNotIn("B1", self.queue_keys(stage="fulltext"))
        self.builder.save_stages(owner, base, lambda stages: stages["fulltext"].update(mode="all", source_ids=[]))
        self.addCleanup(self.builder.save_stages, owner, base, lambda stages: stages["fulltext"].update(
            mode="selected", source_ids=[self.personal.source_a]))
        after = self.assert_same("after the source scope of a stage changed", owner, base)
        self.assertIn("B1", {item["key"] for item in after["queue fulltext"]["queue"]})

    # -- 外部直接改库 ---------------------------------------------------------
    def test_a_report_marked_as_duplicate_behind_the_product_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.assert_same("before the change", owner, base)
        common.edit(self.personal.library, ("UPDATE articles SET is_duplicate_of='S1' WHERE zotero_key='B3'",))
        self.undo(self.personal.library, ("UPDATE articles SET is_duplicate_of=NULL WHERE zotero_key='B3'",))
        after = self.assert_same("after a report was marked as a duplicate behind the product", owner, base)
        self.assertNotIn("B3", {item["key"] for item in after["queue screen"]["queue"]})

    def test_a_title_review_decided_behind_the_product_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.assert_same("before the change", owner, base)
        review = self.review_of("T2")
        common.edit(self.personal.library, ("UPDATE title_duplicate_reviews SET status='not_duplicate' WHERE review_id=?", (review,)))
        self.undo(self.personal.library, ("UPDATE title_duplicate_reviews SET status='pending' WHERE review_id=?", (review,)))
        after = self.assert_same("after a title review was decided behind the product", owner, base)
        self.assertTrue({"T1", "T2"} <= {item["key"] for item in after["queue screen"]["queue"]})

    def test_a_review_member_flag_changed_behind_the_product_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.assert_same("before the change", owner, base)
        common.edit(self.personal.library,
                    ("UPDATE title_duplicate_members SET imported_in_batch=0 WHERE zotero_key='T1'",),
                    ("INSERT INTO title_duplicate_reviews (review_id,normalized_title,status,members_json,created_at,updated_at) "
                     "VALUES ('outside-review','peer support for first episode psychosis','pending','[]','2026-01-01','2026-01-01')",),
                    ("INSERT INTO title_duplicate_members (review_id,zotero_key,imported_in_batch) VALUES ('outside-review','B1',1)",))
        self.undo(self.personal.library,
                  ("UPDATE title_duplicate_members SET imported_in_batch=1 WHERE zotero_key='T1'",),
                  ("DELETE FROM title_duplicate_members WHERE review_id='outside-review'",),
                  ("DELETE FROM title_duplicate_reviews WHERE review_id='outside-review'",))
        after = self.assert_same("after review member flags were changed behind the product", owner, base)
        keys = {item["key"] for item in after["queue screen"]["queue"]}
        self.assertEqual(keys & {"T1", "T2", "B1"}, {"T1"})

    def test_an_archive_made_and_removed_behind_the_product_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.assert_same("before the change", owner, base)
        library = self.personal.library
        common.edit(library, ("INSERT INTO review_correction_report_archive (report_id,operation_id,basis,archived_at) "
                              "VALUES ('B2','made-outside-the-product','','2026-01-01T00:00:00')",),
                    ("DELETE FROM review_correction_report_archive WHERE report_id='N1'",))
        self.undo(library, ("DELETE FROM review_correction_report_archive WHERE report_id='B2'",),
                  ("INSERT INTO review_correction_report_archive (report_id,operation_id,basis,archived_at) "
                   "VALUES ('N1',?,'',?)", (self.personal.archived_operation, "2026-01-01T00:00:00")))
        after = self.assert_same("after an archive was made and another removed behind the product", owner, base)
        keys = {item["key"] for item in after["queue screen"]["queue"]}
        self.assertIn("N1", keys)
        self.assertNotIn("B2", keys)

    def test_a_source_link_changed_behind_the_product_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.builder.save_stages(owner, base, lambda stages: stages["fulltext"].update(
            mode="selected", source_ids=[self.personal.source_a]))
        self.assert_same("before the change", owner, base)
        common.edit(self.personal.library, ("UPDATE workflow_article_sources SET source_id=? WHERE zotero_key='B1'",
                                            (self.personal.source_a,)))
        self.undo(self.personal.library, ("UPDATE workflow_article_sources SET source_id=? WHERE zotero_key='B1'",
                                          (self.personal.source_b,)))
        after = self.assert_same("after a source link was changed behind the product", owner, base)
        self.assertIn("B1", {item["key"] for item in after["queue fulltext"]["queue"]})

    def test_a_decision_stored_behind_the_request_path_is_seen_next_time(self):
        """决定不记：请求路径之外存进来的决定，下一次请求就读到。"""
        owner, base = self.personal.owner, self.personal.base
        self.assertIn("S4", self.pending_keys())
        self.undo(self.personal.library, ("DELETE FROM decisions WHERE zotero_key=?", ("S4",)))
        with self.remembered(True):
            before = self.answers(owner, base)       # 先让文献目录记住
            importlib.import_module("coscreen.db").save_decision(self.personal.library, "S4", "exclude", "outside")
            after = self.answers(owner, base)
        with self.remembered(False):
            with_off = self.answers(owner, base)
        self.assertEqual(after, with_off)
        # 不靠「开着和关着相同」来判：存进去的决定这一次请求就要看到。
        self.assertIn("S4", self.pending_of(before))
        self.assertNotIn("S4", self.pending_of(after))
        self.assertEqual(self.pending_count(after), self.pending_count(before) - 1)

    @needs_new_way
    def test_a_write_this_process_made_is_seen_even_when_the_version_cannot_show_it(self):
        """版本核对看不出来的改动（两条文献互换来源，各来源的条数不变）靠写入流水兜住：
        这个任务上声明过一段写入，之后文献目录整个重算。"""
        owner, base = self.personal.owner, self.personal.base
        self.builder.save_stages(owner, base, lambda stages: stages["fulltext"].update(
            mode="selected", source_ids=[self.personal.source_a]))
        with self.remembered(True):
            self.assertNotIn("B1", self.queue_keys(stage="fulltext"))
            self.answers(owner, base)               # 文献目录记住了
            with task_writes.writing(self.personal.task_id):
                common.edit(self.personal.library,
                            ("UPDATE workflow_article_sources SET source_id=? WHERE zotero_key='B1'", (self.personal.source_a,)),
                            ("UPDATE workflow_article_sources SET source_id=? WHERE zotero_key='S2'", (self.personal.source_b,)))
            with_on = self.answers(owner, base)
        self.undo(self.personal.library,
                  ("UPDATE workflow_article_sources SET source_id=? WHERE zotero_key='B1'", (self.personal.source_b,)),
                  ("UPDATE workflow_article_sources SET source_id=? WHERE zotero_key='S2'", (self.personal.source_a,)))
        with self.remembered(False):
            with_off = self.answers(owner, base)
        self.assertEqual(with_on, with_off)
        self.assertIn("B1", {item["key"] for item in json.loads(with_on["queue fulltext"][1])["queue"]})

    def test_a_library_whose_catalogue_version_cannot_be_trusted_is_read_every_time(self):
        owner, base, library = self.fresh_task("untracked", common.LATER)
        common.edit(library, ("DROP TRIGGER workflow_catalog_update",))

        def put_back():
            common.edit(library, (UPDATE_TRIGGER,))

        self.addCleanup(put_back)
        with self.remembered(True):
            with self.counting() as first:
                before = self.answers(owner, base)
            with self.counting() as again:
                after = self.answers(owner, base)
        self.assertEqual(first, again)
        self.assertGreater(first["rows"], 0)
        self.assertEqual(before, after)
        self.assertEqual([key for key in self.article_catalog.remembered() if "untracked" in key], [])
        self.assert_same("library without the catalogue trigger", owner, base)

    # -- 记多久、记多少 -------------------------------------------------------
    @needs_new_way
    def test_what_is_remembered_is_counted_again_when_it_is_old(self):
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(True):
            self.answers(owner, base)
            for domain in self.article_catalog._DOMAINS.values():
                domain.built -= self.article_catalog._REMEMBERED_FOR_SECONDS + 1
            with self.counting() as counted:
                self.answers(owner, base)
            self.assertEqual(counted, READ_ONCE)

    @needs_new_way
    def test_only_a_few_libraries_are_remembered_and_only_so_many_rows(self):
        tasks = []
        for index in range(3):
            owner = self.builder.actor(f"small{index}")
            tasks.append((owner, self.builder.new_task(owner, f"small{index}")))
        for owner, (_task_id, base, _library) in tasks:
            self.builder.import_reports(owner, base, "plain.ris", common.SECOND)
        with self.remembered(True), mock.patch.object(self.article_catalog, "_KEPT", 2):
            for owner, (_task_id, base, _library) in tasks:
                self.assertEqual(len(self.queue_keys(base=base, who=owner)), 3)
            self.assertEqual(len(self.article_catalog.remembered()), 2)
            self.assertEqual(len(self.queue_keys(base=tasks[0][1][1], who=tasks[0][0])), 3)
            self.assertEqual(len(self.article_catalog.remembered()), 2)
        owner = self.builder.actor("manyrows")
        _task_id, base, _library = self.builder.new_task(owner, "manyrows")
        self.builder.import_reports(owner, base, "many.ris", common.TEAM + common.SECOND)
        with self.remembered(True), mock.patch.object(self.article_catalog, "_ROWS_LIMIT", 5):
            self.assertEqual(len(self.queue_keys(base=base, who=owner)), len(common.TEAM) + len(common.SECOND) - 2)
            self.assertEqual(self.article_catalog.remembered(), [])
        self.assert_same("small libraries", tasks[0][0], tasks[0][1][1])

    @needs_new_way
    def test_with_the_switch_off_nothing_is_remembered(self):
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(False), self.counting() as counted:
            self.answers(owner, base)
        self.assertGreater(counted["rows"], 0)
        self.assertEqual(self.article_catalog.remembered(), [])

    # -- 删除任务 -------------------------------------------------------------
    @needs_new_way
    def test_a_deleted_task_drops_what_was_remembered_and_leaves_no_open_file(self):
        owner, base, library = self.fresh_task("deleted", common.LATER)
        with self.remembered(True):
            before = self.client.get(base + "/work-queue/screen", headers=owner.headers)
            self.assertEqual(before.status_code, 200, before.text)
            moved = library.with_name(library.name + ".moved")
            os.replace(library, moved)          # 没有打开的连接：文件能改名
            os.replace(moved, library)
            self.assertEqual(len(self.article_catalog.remembered()), 1)
        response = self.client.delete(base, headers=owner.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.article_catalog.remembered(), [])
        trash = self.main_mod.DATA_DIR / ".trash" / response.json()["trash"]
        self.assertTrue(trash.is_dir())
        os.rename(trash, library.parent)     # 从回收站放回来
        with self.remembered(True):
            after = self.client.get(base + "/work-queue/screen", headers=owner.headers)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.content, before.content)
        self.assertEqual(len(self.article_catalog.remembered()), 1)

    @needs_new_way
    def test_reading_while_another_thread_imports_never_fails(self):
        owner, base, _library = self.fresh_task("threaded", common.SECOND)
        problems, seen = [], []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    for query in ("", "?view=counts"):
                        response = self.client.get(f"{base}/work-queue/screen{query}", headers=owner.headers)
                        seen.append(response.status_code)
                except Exception as exc:  # noqa: BLE001 - 任何异常都算失败
                    problems.append(repr(exc))
                    return

        with self.remembered(True):
            threads = [threading.Thread(target=reader, daemon=True) for _ in range(3)]
            for thread in threads:
                thread.start()
            try:
                for index in (2, 3, 4):
                    self.builder.import_reports(owner, base, f"later{index}.ris", (
                        (f"X{index}", common.LATER_TITLES[index - 1], f"10.1/x{index}"),))
                    time.sleep(0.05)
            finally:
                stop.set()
                for thread in threads:
                    thread.join(timeout=30)
        self.assertEqual(problems, [])
        self.assertTrue(seen)
        self.assertEqual(set(seen), {200})
        self.assertEqual(self.queue_keys(base=base, who=owner), {"B1", "B2", "B3", "X2", "X3", "X4"})
        self.assert_same("after imports made while other threads were reading", owner, base)


if __name__ == "__main__":
    unittest.main()
