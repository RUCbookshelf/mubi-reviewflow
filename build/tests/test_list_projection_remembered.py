# -*- coding: utf-8 -*-
"""文献列表的筛选按版本记住（custom_backend.list_projection）。

原来列表接口每来一个请求都把范围内的全部文献连摘要读出来、逐条拼行、逐行判筛选条件
（每次重新规范化搜索字段）、数 14 个分面、把全部行拼起来算摘要当游标签。现在文献里只跟
目录有关的那部分按目录版本记住，列表的行和分面的计数按（目录版本、本人的决定版本）记住，
游标签改成版本签名。开关关掉是原来的做法。

这里全部走真实接口，钉住：

- **结果相同**：开关开、关两种情况下，初筛列表、复筛列表、全文获取清单的回答除了游标签那一串
  之外逐字节相同——筛选条件、关键词组、搜索词、分面搜索、锚点、排序名单、随机顺序、来源范围、
  参数不对时的报错都覆盖；个人任务和团队任务（两个成员加负责人）都比；第二次（从记住的里翻出来）
  也相同；桌面模式下相同；
- **游标签能用**：沿着开关开着时给的游标签一页页翻到底再翻回来，各页的键和关掉开关时翻到的
  完全一样；数据变了游标签就过期（409），报错和原来相同；旧格式的游标签照旧过期；
- **改了就能看见**：本人存一条决定、改一条、撤销，暂时跳过和跳过的顺序，导入、归档、改设置、
  标题复核，负责人改名单和角色，别人绕开产品直接改决定表、跳过顺序表、随机顺序表——下一次
  请求读到新数据（不只是「开着和关着相同」，另外直接断言看到的就是新数据）；
- **读的遍数**：同一个视图再看一次，范围内的文献和本人的决定都不读；
- **内存有上限**：最多记几份列表、多少行，多久没用重算；删除任务后丢掉，库文件能改名；
- **开关关着**：什么都不记，游标签还是原来的格式；总开关（``REVIEWFLOW_FAST_PATHS=off``）和这个开关自己的环境变量都关得掉它；
- **一个任务两个账号**：各自的决定版本互不串。

任务由 ``_open_reads_common`` 搭出来；直接读 SQLite 只用来取证和模拟外部改动。
"""
from __future__ import annotations

import base64
import gc
import importlib
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_list_projection_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402

import _open_reads_common as common  # noqa: E402

#: 「文献列表的筛选按版本记住」的开关；关着（总开关关着时也是）断言新做法的用例跳过。
NEW_WAY = runtime_switches.LIST_PROJECTION_REMEMBERED

SCREEN, FULLTEXT, WORKLIST = "/work-queue/screen/filter", "/work-queue/fulltext/filter", "/fulltext-worklist/query"


def needs_new_way(method):
    return unittest.skipUnless(NEW_WAY, "按版本记住文献列表这个开关关着：走原来的做法")(method)


def body(**extra):
    return common.filter_body(**extra)


def read(name, path, **extra):
    return name, ("POST", path, body(**extra))


def reads(source_id=None):
    """一串列表请求：筛选条件、关键词组、搜索词、分面搜索、锚点、排序名单、随机顺序、来源范围、报错。"""
    out = [
        read("screen first page", SCREEN),
        read("screen small page", SCREEN, page_size=3),
        read("screen status filter", SCREEN, filters={"status": ["pending"]}),
        read("screen processed filter", SCREEN, filters={"status": ["processed"]}),
        read("screen skipped filter", SCREEN, filters={"status": ["skipped"]}),
        read("screen three filters", SCREEN,
             filters={"year": [2024], "abstract_state": ["missing"], "item_type": ["JOUR"]}),
        read("screen filter nothing matches", SCREEN, filters={"year": [1999]}),
        read("screen filters that cannot match together", SCREEN, filters={"status": ["pending"], "year": [1999]}),
        read("screen empty filter group", SCREEN, filters={"year": []}),
        read("screen source filter", SCREEN, filters={"source": ["first.ris"]}),
        read("screen journal filter", SCREEN, filters={"journal": ["Journal of OPEN Reads"]}),
        read("screen author filter", SCREEN, filters={"authors": ["author, OPEN"]}),
        read("screen doi filter", SCREEN, filters={"doi": ["10.1/S1"]}),
        read("screen doi presence", SCREEN, filters={"doi_presence": ["present"]}),
        read("screen exclusion reason", SCREEN, filters={"exclusion_reason": ["Not relevant"]}),
        read("screen fields nobody has", SCREEN, filters={"language": ["en"], "keywords": ["x"]}),
        read("screen keyword group", SCREEN, query={"positive": ["aspirin", "coffee"], "negative": [], "text": ""}),
        read("screen phrase", SCREEN, query={"positive": ["knee replacement"], "negative": [], "text": ""}),
        read("screen word boundary", SCREEN, query={"positive": ["urb"], "negative": [], "text": ""}),
        read("screen whole word", SCREEN, query={"positive": ["replacement"], "negative": [], "text": ""}),
        read("screen negative group", SCREEN, query={"positive": [], "negative": ["aspirin"], "text": ""}),
        read("screen text", SCREEN, query={"positive": [], "negative": [], "text": "URBAN green"}),
        read("screen text in doi", SCREEN, query={"positive": [], "negative": [], "text": "10.1/u"}),
        read("screen cjk text", SCREEN, query={"positive": [], "negative": [], "text": "中文"}),
        read("screen filter and text", SCREEN, filters={"status": ["processed"]},
             query={"positive": [], "negative": [], "text": "metformin"}),
        read("screen facet search", SCREEN, facet_query={"authors": "OPEN", "year": "20"}),
        read("screen anchor matched", SCREEN, anchor_key="S3"),
        read("screen anchor on a later page", SCREEN, page_size=2, anchor_key="B3"),
        read("screen anchor filtered out", SCREEN, filters={"status": ["pending"]}, anchor_key="S1"),
        read("screen anchor absent", SCREEN, anchor_key="NOPE"),
        read("screen ranked", SCREEN, ranked_keys=["S4", "S3", "S1"]),
        read("screen ranked and filtered", SCREEN, filters={"status": ["pending", "processed"]},
             ranked_keys=["B2", "B1"]),
        read("screen random order", SCREEN, order="random"),
        read("fulltext first page", FULLTEXT),
        read("fulltext status filter", FULLTEXT, filters={"status": ["processed"]}),
        read("fulltext retrieval filter", FULLTEXT, filters={"retrieval_state": ["not_retrieved"]}),
        read("fulltext attachment filter", FULLTEXT, filters={"attachment_state": ["missing"]}),
        read("fulltext not counted", FULLTEXT, filters={"status": ["pending"]}, page_size=1),
        read("worklist first page", WORKLIST),
        read("worklist retrieval filter", WORKLIST, filters={"retrieval_state": ["not_retrieved"]}),
        read("worklist text", WORKLIST, query={"positive": [], "negative": [], "text": "aspirin"}),
        read("worklist small page", WORKLIST, page_size=1),
        read("bad page size", SCREEN, page_size=0),
        read("bad filter field", SCREEN, filters={"nope": ["x"]}),
        read("bad filter value", SCREEN, filters={"year": [True]}),
        read("bad facet search", SCREEN, facet_query={"nope": "x"}),
        read("bad keyword", SCREEN, query={"positive": ["  "], "negative": [], "text": ""}),
        read("cursor and anchor together", SCREEN, cursor="e30", anchor_key="S1"),
        read("unknown source", SCREEN, source_id="00000000-0000-0000-0000-000000000099"),
    ]
    if source_id:
        out.append(read("screen one source", SCREEN, source_id=source_id))
        out.append(read("screen one source ranked", SCREEN, source_id=source_id, ranked_keys=["S2", "S1"]))
    return out


class ListProjectionTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        from custom_backend import list_projection, main as main_mod

        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.list_projection = list_projection
        cls.main_mod = main_mod
        cls.builder = common.Builder(cls.client)
        cls.personal = common.PersonalTask(cls.builder, label="listkept")
        cls.team = common.TeamTask(cls.builder)
        cls.second = cls.builder.actor("listsecond")
        cls.builder.invite(cls.team.owner, cls.team.base, cls.second, business="coder")
        cls.builder.open(cls.second, cls.team.task_id)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        shutil.rmtree(cls.main_mod.DATA_DIR / ".trash", ignore_errors=True)
        fixture.cleanup()

    def setUp(self):
        self.list_projection._PROJECTIONS.clear()
        self.list_projection._CATALOGUES.clear()
        self.addCleanup(self.list_projection._PROJECTIONS.clear)
        self.addCleanup(self.list_projection._CATALOGUES.clear)

    # -- 读法与比法 -----------------------------------------------------------
    def remembered(self, enabled):
        return mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", enabled)

    @contextmanager
    def mode(self, value):
        saved = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = value
        try:
            yield
        finally:
            os.environ["REVIEWFLOW_MODE"] = saved

    def ask(self, who, base, item):
        _name, (method, path, payload) = item
        response = self.client.request(method, base + path, json=payload, headers=who.headers)
        return response.status_code, response.text

    @staticmethod
    def without_cursors(text):
        return re.sub(r'"(previous_cursor|next_cursor)":\s*"[^"]*"', r'"\1":"cursor"', text)

    def same(self, label, who, base, items):
        """开着时问两遍（第一遍现算并记下，第二遍从记住的里翻），再关着问一遍：三遍的回答除了游标签
        那一串之外逐字节相同。返回关着时的回答 [{名字: (状态码, 回答)}] 和第二遍开着的回答。"""
        with self.remembered(True):
            first = [self.ask(who, base, item) for item in items]
            again = [self.ask(who, base, item) for item in items]
        with self.remembered(False):
            off = [self.ask(who, base, item) for item in items]
        for (name, _read), one, two, plain in zip(items, first, again, off):
            where = f"{label} / {name}"
            self.assertEqual(one[0], plain[0], (where, one[1][:400]))
            self.assertEqual(self.without_cursors(one[1]), self.without_cursors(plain[1]), where)
            self.assertEqual(one, two, where + " / 从记住的里翻出来的第二遍")
            for field in ("previous_cursor", "next_cursor"):
                self.assertEqual(json.loads(one[1]).get(field, 0) is None,
                                 json.loads(plain[1]).get(field, 0) is None, f"{where} / {field}")
        plain_answers = {name: (status, json.loads(text)) for (name, _read), (status, text) in zip(items, off)}
        kept_answers = {name: json.loads(text) for (name, _read), (_status, text) in zip(items, again)}
        return plain_answers, kept_answers

    def walk(self, enabled, who, base, path, payload):
        """沿着游标签一页页翻到底，再沿着上一页的游标签翻回来。返回去和回来各页的 (键, 回答)。"""
        with self.remembered(enabled):
            pages, cursor = [], None
            while True:
                response = self.client.post(base + path, json={**payload, "cursor": cursor}, headers=who.headers)
                self.assertEqual(response.status_code, 200, response.text[:400])
                pages.append(response.json())
                cursor = pages[-1]["next_cursor"]
                if cursor is None:
                    break
            back, cursor = [], pages[-1]["previous_cursor"]
            while cursor:
                response = self.client.post(base + path, json={**payload, "cursor": cursor}, headers=who.headers)
                self.assertEqual(response.status_code, 200, response.text[:400])
                back.append(response.json())
                cursor = back[-1]["previous_cursor"]
        return ([(page["items"][0]["key"] if page["items"] else None, self.without_cursors(json.dumps(page, ensure_ascii=False))) for page in pages],
                [(page["items"][0]["key"] if page["items"] else None, page["offset"]) for page in back])

    @staticmethod
    def page_of(answers, name="screen first page"):
        """一组回答里的一页：``(状态码, 回答)`` 或者只有回答都行。"""
        entry = answers[name]
        return entry[1] if isinstance(entry, tuple) else entry

    def item_of(self, answers, name="screen first page", key=None):
        page = self.page_of(answers, name)
        rows = page["items"]
        return next(row for row in rows if key is None or row["key"] == key) if key else rows

    def keys_of(self, answers, name="screen first page"):
        page = self.page_of(answers, name)
        return [row["key"] for row in page["items"]], page["total_scope"]

    def fresh_task(self, label, records=common.FIRST):
        """一个新账号的新任务，只导入过一批文献。"""
        owner = self.builder.actor(label)
        _task_id, base, library = self.builder.new_task(owner, label)
        self.builder.import_reports(owner, base, "plain.ris", records)
        return owner, base, library

    def undo(self, library, *statements):
        """用完把库改回去。"""
        self.addCleanup(common.edit, library, *statements)

    @contextmanager
    def counting(self, *names):
        """这一段里，列范围的读取、本人决定的读取、从文献表读文献各发生了几次。"""
        api = importlib.import_module("custom_backend.review_workflow_api")
        service = importlib.import_module("custom_backend.screening_read_service")
        counted = dict.fromkeys(("scope", "saved", "skips", "catalogue"), 0)
        for name in names:
            assert name in counted, name
        real = {"scope": service.authorized_queue_projection, "saved": api.WorkflowRuntime.saved_rows,
                "skips": api.WorkflowRuntime.skip_order, "catalogue": self.list_projection._read_catalogue}

        def wrap(name):
            def wrapped(*args, **kwargs):
                counted[name] += 1
                return real[name](*args, **kwargs)
            return wrapped

        with mock.patch.object(service, "authorized_queue_projection", wrap("scope")), \
                mock.patch.object(api.WorkflowRuntime, "saved_rows", staticmethod(wrap("saved"))), \
                mock.patch.object(api.WorkflowRuntime, "skip_order", wrap("skips")), \
                mock.patch.object(self.list_projection, "_read_catalogue", wrap("catalogue")):
            yield counted

    # -- 结果相同 -------------------------------------------------------------
    def test_personal_answers_are_the_same_with_and_without_remembering(self):
        plain, kept = self.same("个人任务", self.personal.owner, self.personal.base,
                                reads(self.personal.source_a))
        self.assertEqual(self.keys_of(plain)[1], 9)
        self.assertEqual(len(self.item_of(plain)), 9)
        self.assertEqual(plain["screen first page"][1]["items"], kept["screen first page"]["items"])
        self.assertEqual([row["key"] for row in self.item_of(plain, "screen keyword group")], ["S1", "S2"])
        self.assertEqual([row["key"] for row in self.item_of(plain, "screen whole word")], ["S1"])
        self.assertEqual(self.item_of(plain, "screen word boundary"), [])
        self.assertEqual((plain["screen anchor on a later page"][1]["offset"],
                          plain["screen anchor on a later page"][1]["anchor_state"]), (6, "matched"))
        self.assertEqual(plain["bad page size"][0], 422)
        self.assertEqual(plain["unknown source"][0], 400)
        self.assertEqual(plain["cursor and anchor together"][0], 422)
        self.assertTrue(plain["fulltext first page"][1]["items"])
        self.assertTrue(plain["worklist first page"][1]["items"])
        self.assertEqual(plain["worklist first page"][1]["scope"], "fulltext_worklist")

    def test_team_answers_are_the_same_for_the_owner_and_two_members(self):
        for who in (self.team.owner, self.team.member, self.second):
            plain, _kept = self.same(f"团队任务 / {who.username}", who, self.team.base, reads())
            self.assertGreaterEqual(self.keys_of(plain)[1], 6)
            self.assertEqual(self.item_of(plain, key="K1")["completed"], True)      # 两个人都投过票的那条
            self.assertEqual(self.item_of(plain, key="K4")["completed"], False)     # 只有负责人投过票的那条
            self.assertEqual(self.item_of(plain, "fulltext first page", key="K2")["completed"], True)

    def test_answers_are_the_same_in_desktop_mode(self):
        with self.mode("desktop"):
            plain, _kept = self.same("桌面模式", self.personal.owner, self.personal.base, reads(self.personal.source_a))
        self.assertEqual(self.keys_of(plain)[1], 9)
        self.assertGreaterEqual(len(self.list_projection.remembered()), 1)

    def test_following_the_cursors_reaches_the_same_pages(self):
        owner, base = self.personal.owner, self.personal.base
        for label, path, payload in (
                ("screen three a page", SCREEN, body(page_size=3)),
                ("screen filtered", SCREEN, body(page_size=2, filters={"status": ["pending", "processed"]})),
                ("screen searched", SCREEN, body(page_size=1, query={"positive": [], "negative": [], "text": "a"})),
                ("screen ranked", SCREEN, body(page_size=2, ranked_keys=["B3", "S4", "S2", "S1"])),
                ("fulltext", FULLTEXT, body(page_size=1)),
                ("worklist", WORKLIST, body(page_size=1)),
                ("one source", SCREEN, body(page_size=2, source_id=self.personal.source_a)),
        ):
            with self.subTest(label):
                with_on = self.walk(True, owner, base, path, payload)
                with_off = self.walk(False, owner, base, path, payload)
                self.assertEqual(with_on, with_off)
                self.assertGreaterEqual(len(with_on[0]), 2)

    def test_team_cursors_reach_the_same_pages_for_every_member(self):
        for who in (self.team.owner, self.team.member, self.second):
            for path in (SCREEN, FULLTEXT, WORKLIST):
                with self.subTest(member=who.username, path=path):
                    self.assertEqual(self.walk(True, who, self.team.base, path, body(page_size=2)),
                                     self.walk(False, who, self.team.base, path, body(page_size=2)))

    def test_cursor_of_another_filter_or_an_old_cursor_is_expired(self):
        owner, base = self.personal.owner, self.personal.base

        def several_pages(**extra):
            """换了的这个视图匹配的行是不是多于一页（有下一页的游标签）。"""
            return self.client.post(base + SCREEN, json=body(page_size=3, **extra), headers=owner.headers).json().get("next_cursor")

        with self.remembered(True):
            page = self.client.post(base + SCREEN, json=body(page_size=3), headers=owner.headers).json()
            # 匹配的行要多于一页：不然游标签里的偏移在这个视图里落在范围之外，409 就不是「签名对不上」造成的。
            filtered = {"status": ["pending", "processed"]}
            searched = next((word for word in ("in", "a", "e", "t") if several_pages(
                query={"positive": [], "negative": [], "text": word})), None)
            self.assertTrue(several_pages(filters=filtered), "the filtered view has only one page")
            self.assertIsNotNone(searched, "no search word matches more than one page")
            other = self.client.post(base + SCREEN, json=body(page_size=3, filters=filtered, cursor=page["next_cursor"]),
                                     headers=owner.headers)
            other_page = self.client.post(base + SCREEN, json=body(page_size=2, cursor=page["next_cursor"]),
                                          headers=owner.headers)
            other_text = self.client.post(base + SCREEN, json=body(page_size=3, cursor=page["next_cursor"],
                                                                   query={"positive": [], "negative": [], "text": searched}),
                                          headers=owner.headers)
            together = self.client.post(base + SCREEN, json=body(page_size=3, cursor=page["next_cursor"],
                                                                 anchor_key="S1"), headers=owner.headers)
            good = self.client.post(base + SCREEN, json=body(page_size=3, cursor=page["next_cursor"]), headers=owner.headers)
        with self.remembered(False):
            plain = self.client.post(base + SCREEN, json=body(page_size=3, cursor=page["next_cursor"]), headers=owner.headers)
            old = self.client.post(base + SCREEN, json=body(page_size=3), headers=owner.headers).json()
        with self.remembered(True):
            old_format = self.client.post(base + SCREEN, json=body(page_size=3, cursor=old["next_cursor"]),
                                          headers=owner.headers)
        expired = {'detail': {'error_code': 'screening.cursor_expired',
                              'message': 'Cursor expired or invalid; restart the query.'}}
        for response in (other, other_page, other_text):      # 筛选条件、每页条数、搜索词都在游标签里：换了就对不上
            self.assertEqual((response.status_code, response.json()), (409, expired), response.text)
        self.assertEqual(together.status_code, 422)
        self.assertEqual(good.status_code, 200)
        self.assertEqual(good.json()["offset"], 3)
        self.assertEqual((plain.status_code, plain.json()), (409, expired))      # 开着时给的游标签，关掉就不认
        self.assertEqual((old_format.status_code, old_format.json()), (409, expired))   # 旧格式的游标签照旧过期

    def test_a_cursor_stops_working_when_the_data_changes(self):
        owner, base, _library = self.fresh_task("listcursor")
        for enabled, key, decision in ((False, "S1", "include"), (True, "S3", "include")):
            with self.remembered(enabled):
                page = self.client.post(base + SCREEN, json=body(page_size=3), headers=owner.headers).json()
                response = self.builder.decide(owner, base, key, decision)
                self.assertEqual(response.status_code, 200, response.text)
                after = self.client.post(base + SCREEN, json=body(page_size=3, cursor=page["next_cursor"]),
                                         headers=owner.headers)
            self.assertEqual(after.status_code, 409, after.text)
            self.assertEqual(after.json()['detail']['error_code'], 'screening.cursor_expired')

    # -- 读的遍数 -------------------------------------------------------------
    @needs_new_way
    def test_the_same_view_again_reads_neither_the_reports_nor_the_decisions(self):
        owner, base = self.personal.owner, self.personal.base
        item = read("first", SCREEN)
        with self.remembered(True):
            with self.counting("scope", "saved", "skips", "catalogue") as first:
                one = self.ask(owner, base, item)
            with self.counting("scope", "saved", "skips", "catalogue") as again:
                two = self.ask(owner, base, item)
            with self.counting("scope", "saved", "skips", "catalogue") as other:
                changed = self.ask(owner, base, read("filtered", SCREEN, filters={"status": ["pending"]}))
        self.assertEqual(one, two)
        self.assertEqual(first, {"scope": 1, "saved": 1, "skips": 1, "catalogue": 1})
        self.assertEqual(again, {"scope": 0, "saved": 0, "skips": 0, "catalogue": 0})
        self.assertEqual(other, {"scope": 0, "saved": 0, "skips": 0, "catalogue": 0})
        self.assertEqual(json.loads(changed[1])["total_matched"], 2)

    @needs_new_way
    def test_saving_a_decision_rebuilds_the_list_but_not_the_reports(self):
        owner, base = self.personal.owner, self.personal.base
        item = read("first", SCREEN)
        with self.remembered(True):
            self.ask(owner, base, item)
            with self.counting("scope", "catalogue") as after_save:
                response = self.builder.decide(owner, base, "B3", "include")
                self.assertEqual(response.status_code, 200, response.text)
                page = self.ask(owner, base, item)
        self.undo(self.personal.library, ("DELETE FROM decisions WHERE zotero_key='B3'",))
        self.assertEqual((after_save["scope"], after_save["catalogue"]), (1, 0))
        self.assertEqual(json.loads(page[1])["total_matched"], 9)
        self.assertEqual(next(row for row in json.loads(page[1])["items"] if row["key"] == "B3")["status"],
                         ["include", "processed"])

    # -- 改了就能看见（个人任务） ---------------------------------------------
    def seen(self, label=""):
        """开着问一遍（之前已经有一份记着的）、关着问一遍：两边相同。返回开着的回答。"""
        before, kept = self.same(label, self.personal.owner, self.personal.base, reads(self.personal.source_a))
        return before, kept

    def test_a_decision_saved_changed_and_undone_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.seen("存决定之前")
        response = self.builder.decide(owner, base, "B3", "include")
        self.assertEqual(response.status_code, 200, response.text)
        before, kept = self.seen("存了一条决定")
        self.assertEqual(self.item_of(kept, key="B3")["status"], ["include", "processed"])
        self.assertEqual(self.item_of(kept, key="B3")["completed"], True)
        self.assertNotIn("B3", [row["key"] for row in self.item_of(before, "screen status filter")])
        changed = self.builder.decide(owner, base, "B3", "exclude", reason="Changed the mind")
        if changed.status_code != 200:       # 产品不让改已经存过的决定：那就算绕开产品改的一条
            common.edit(self.personal.library, ("UPDATE decisions SET decision='exclude',"
                                                 "exclusion_reason='Changed the mind' WHERE zotero_key='B3'",))
        before, kept = self.seen("改了一条决定")
        # 排除理由不下发在行里（只在分面的计数里出现，筛选时能用）。
        self.assertEqual(next(row for row in self.item_of(kept, key="B3")["status"]), "exclude")
        self.assertIn({"value": "Changed the mind", "count": 1},
                      kept["screen first page"]["facets"]["exclusion_reason"]["values"])
        self.assertNotIn({"value": "Not relevant", "count": 5}, kept["screen first page"]["facets"]["exclusion_reason"]["values"])
        common.edit(self.personal.library, ("DELETE FROM decisions WHERE zotero_key='B3'",))
        before, kept = self.seen("撤销了一条决定")
        self.assertEqual(self.item_of(kept, key="B3")["status"], ["pending"])
        self.assertEqual(kept["screen first page"]["facets"]["exclusion_reason"]["values"],
                         [{"value": "", "count": 5}, {"value": "Not relevant", "count": 4}])
        self.assertIn("B3", [row["key"] for row in self.item_of(before, "screen status filter")])

    def test_a_decision_written_behind_the_product_is_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.seen("外部改库之前")
        common.edit(self.personal.library, ("UPDATE decisions SET decision='include' WHERE zotero_key='S2'",))
        self.undo(self.personal.library, ("UPDATE decisions SET decision='exclude' WHERE zotero_key='S2'",))
        before, kept = self.seen("外部把一条排除改成了纳入")
        self.assertEqual(self.item_of(kept, key="S2")["status"], ["include", "processed"])
        self.assertEqual([row["key"] for row in self.item_of(before, "screen exclusion reason")], ["U1", "L1", "B2"])
        common.edit(self.personal.library,
                    ("UPDATE decisions SET exclusion_reason='Changed behind the product' WHERE zotero_key='U1'",))
        self.undo(self.personal.library, ("UPDATE decisions SET exclusion_reason='Not relevant' WHERE zotero_key='U1'",))
        before, kept = self.seen("外部改了一条排除理由")
        self.assertIn({"value": "Changed behind the product", "count": 1},
                      kept["screen first page"]["facets"]["exclusion_reason"]["values"])
        self.assertEqual([row["key"] for row in self.item_of(before, "screen exclusion reason")], ["L1", "B2"])
        common.edit(self.personal.library, ("INSERT INTO decisions(zotero_key,decision,exclusion_reason,screened_at,updated_at) "
                                            "VALUES('B3','exclude','From outside','2026-12-11T00:00:00','2026-12-11T00:00:00')",))
        self.undo(self.personal.library, ("DELETE FROM decisions WHERE zotero_key='B3'",))
        before, kept = self.seen("外部存了一条决定")
        self.assertEqual(self.item_of(kept, key="B3")["status"], ["exclude", "processed"])
        common.edit(self.personal.library, ("DELETE FROM decisions WHERE zotero_key='B3'",))
        before, kept = self.seen("外部撤了一条决定")
        self.assertEqual(self.item_of(kept, key="B3")["status"], ["pending"])

    def test_skips_and_their_order_are_seen_next_time(self):
        owner, base = self.personal.owner, self.personal.base
        self.seen("跳过之前")
        response = self.builder.skip(owner, base, "B3")
        self.assertEqual(response.status_code, 200, response.text)
        before, kept = self.seen("暂时跳过了一条")
        self.assertEqual([row["key"] for row in self.item_of(kept)][-2:], ["S4", "B3"])
        self.assertEqual(self.item_of(kept, key="B3")["status"], ["pending", "skipped"])
        with closing_connect(self.personal.library) as conn:
            first, later = conn.execute("SELECT zotero_key,skip_seq FROM workflow_skip_order ORDER BY skip_seq").fetchall()
        self.assertEqual([row[0] for row in (first, later)], ["S4", "B3"])
        common.edit(self.personal.library, ("UPDATE workflow_skip_order SET skip_seq=? WHERE zotero_key='S4'", (later[1] + 1,)))
        before, kept = self.seen("外部换了跳过的先后")
        self.assertEqual([row["key"] for row in self.item_of(kept)][-2:], ["B3", "S4"])
        common.edit(self.personal.library, ("UPDATE workflow_skip_order SET skip_seq=? WHERE zotero_key='S4'", (first[1],)),
                    ("DELETE FROM workflow_skip_order WHERE zotero_key='B3'",))

    def test_a_random_order_written_behind_the_product_is_seen_next_time(self):
        owner, base, library = self.fresh_task("listorder")
        response = self.client.post(base + "/work-queue/screen/shuffle", headers=owner.headers)
        self.assertEqual(response.status_code, 200, response.text[:400])
        item = read("random", SCREEN, order="random")
        with self.remembered(True):
            self.ask(owner, base, item)
            plain = self.ask(owner, base, item)
            common.edit(library, ("UPDATE workflow_random_order SET position=-1 WHERE zotero_key='S3'",))
            moved = self.ask(owner, base, item)
        self.assertEqual(plain[0], 200, plain[1][:400])
        self.assertEqual([row["key"] for row in json.loads(moved[1])["items"]][0], "S3")
        with self.remembered(False):
            fresh = self.ask(owner, base, item)
        self.assertEqual(moved[0], fresh[0])
        self.assertEqual(self.without_cursors(moved[1]), self.without_cursors(fresh[1]))

    def test_an_import_an_archive_and_settings_are_seen_next_time(self):
        owner, base, library = self.fresh_task("listchanges")
        item = read("first", SCREEN, page_size=100)
        with self.remembered(True):
            self.ask(owner, base, item)
            self.builder.import_reports(owner, base, "later.ris", common.LATER)
            imported = json.loads(self.ask(owner, base, item)[1])
            self.assertEqual([row["key"] for row in imported["items"]][-1], "X1")
            operation = self.builder.archive(owner, base, "S2")
            archived = json.loads(self.ask(owner, base, item)[1])
            self.assertNotIn("S2", [row["key"] for row in archived["items"]])
            self.builder.restore(owner, base, operation)
            restored = json.loads(self.ask(owner, base, item)[1])
            self.assertIn("S2", [row["key"] for row in restored["items"]])
            self.builder.save_stages(owner, base, lambda stages: stages["screen"].update(mode="paused"))
            paused = json.loads(self.ask(owner, base, item)[1])
            self.assertEqual({(row["writable"], row["reason"]) for row in paused["items"]}, {(False, "stage_paused")})
        self.builder.save_stages(owner, base, lambda stages: stages["screen"].update(mode="all"))
        with self.remembered(True):
            resumed = self.ask(owner, base, item)
        with self.remembered(False):
            plain = self.ask(owner, base, item)
        self.assertEqual(resumed, plain)
        self.assertTrue(all(row["writable"] for row in json.loads(resumed[1])["items"]))

    def test_closing_a_title_review_is_seen_next_time(self):
        owner, base, library = self.fresh_task("listreview")
        item = read("first", SCREEN)
        with self.remembered(True):
            self.assertNotIn("T1", [row["key"] for row in json.loads(self.ask(owner, base, item)[1])["items"]])
            self.builder.settle_title_review(owner, base, self.builder.review_of(library, "T2"), "not_duplicate")
            after = self.ask(owner, base, item)
        self.assertTrue({"T1", "T2"} <= {row["key"] for row in json.loads(after[1])["items"]})
        with self.remembered(False):
            self.assertEqual(self.without_cursors(after[1]), self.without_cursors(self.ask(owner, base, item)[1]))

    def test_a_retrieval_record_changed_through_the_product_is_seen_next_time(self):
        owner, base, _library = self.fresh_task("listretrieval")
        self.builder.decide(owner, base, "S1", "include")
        items = (read("fulltext", FULLTEXT), read("worklist", WORKLIST))
        with self.remembered(True):
            before = [json.loads(self.ask(owner, base, item)[1]) for item in items]
            self.builder.set_retrieval(owner, base, "S1")
            after = [self.ask(owner, base, item) for item in items]
        with self.remembered(False):
            plain = [self.ask(owner, base, item) for item in items]
        for mine, fresh, earlier in zip(after, plain, before):
            self.assertEqual(mine[0], 200, mine[1][:400])
            self.assertEqual(self.without_cursors(mine[1]), self.without_cursors(fresh[1]))
            page = json.loads(mine[1])
            self.assertEqual(next(row for row in page["items"] if row["key"] == "S1")["retrieval_state"], "not_retrieved")
            self.assertEqual(next(row for row in earlier["items"] if row["key"] == "S1")["retrieval_state"], None)

    # -- 改了就能看见（团队任务） ---------------------------------------------
    def team_seen(self, who):
        return self.same(f"团队任务 / {who.username}", who, self.team.base, reads())

    def test_another_members_vote_is_seen_next_time(self):
        owner, member = self.team.owner, self.team.member
        self.team_seen(owner)
        self.team_seen(member)
        response = self.builder.decide(member, self.team.base, "K5", "include")
        self.assertEqual(response.status_code, 200, response.text)
        _plain, owner_kept = self.team_seen(owner)
        _plain, member_kept = self.team_seen(member)
        self.assertEqual(self.item_of(owner_kept, key="K5")["status"], ["pending"])
        self.assertEqual(self.item_of(member_kept, key="K5")["status"], ["include", "processed"])
        self.assertEqual(self.item_of(member_kept, key="K5")["completed"], False)
        for who in (self.second, owner):        # 另外两个人也投了：三个人一致，这条才算定下来
            response = self.builder.decide(who, self.team.base, "K5", "include")
            self.assertEqual(response.status_code, 200, response.text)
        _plain, member_kept = self.team_seen(member)
        self.assertEqual(self.item_of(member_kept, key="K5")["completed"], True)      # 别人的票变了，这边跟着变
        self.assertEqual(self.item_of(member_kept, key="K5")["reason"], "stage_completed_read_only")
        self.assertEqual(self.item_of(member_kept, key="K5")["writable"], False)

    def test_the_roster_and_the_roles_changed_by_the_owner_are_seen_next_time(self):
        member, second = self.team.member, self.second
        owner, base = self.team.owner, self.team.base
        self.team_seen(member)
        self.team_seen(second)
        third = self.builder.actor("listthird")
        self.builder.invite(owner, base, third, business="coder")
        self.builder.open(third, self.team.task_id)
        _plain, member_kept = self.team_seen(member)
        self.assertEqual(self.item_of(member_kept, key="K6")["writable"], True)
        self.assertEqual(self.item_of(member_kept, key="K6")["status"], ["pending"])
        # 这位成员选定的角色是筛选员；负责人收走筛选员的授权、只留调解员：还能看，但不能筛了。
        granted = self.client.post(f"{base}/collaboration/invite", json={"username": second.username, "role": "reconciler"},
                                   headers=owner.headers)
        self.assertLess(granted.status_code, 400, granted.text)
        revoked = self.client.delete(f"{base}/collaboration/roles/{second.user_id}/coder", headers=owner.headers)
        self.assertLess(revoked.status_code, 400, revoked.text)
        plain, second_kept = self.team_seen(second)
        status = plain["screen first page"][0]
        self.assertIn(status, (200, 403), str(plain["screen first page"][1])[:400])
        if status == 200:                     # 还能看：但没有筛选的权限了（已经定下来的那几条照旧说「只读」）
            rows = self.item_of(second_kept)
            undecided = [row for row in rows if not row["completed"]]
            self.assertTrue(undecided)
            self.assertTrue(all((row["writable"], row["reason"]) == (False, "screening_not_enabled") for row in undecided),
                            str(undecided[:2])[:600])
            self.assertTrue(all(not row["writable"] for row in rows))
            self.assertTrue(all(not row["can_screen"] for row in self.item_of(second_kept, "worklist first page")))
        self.builder.open(third, self.team.task_id)
        _plain, third_kept = self.team_seen(third)
        self.assertEqual(self.item_of(third_kept, key="K6")["writable"], True)

    # -- 内存有上限 -----------------------------------------------------------
    @needs_new_way
    def test_a_deleted_task_drops_what_was_remembered_and_leaves_no_open_file(self):
        owner, base, library = self.fresh_task("listdeleted", common.LATER)
        item = read("first", SCREEN)
        with self.remembered(True):
            before = self.ask(owner, base, item)
            self.assertEqual(before[0], 200, before[1][:400])
            self.assertEqual(len(self.list_projection.remembered()), 1)
            moved = library.with_name(library.name + ".moved")
            os.replace(library, moved)          # 没有打开的连接：文件能改名
            os.replace(moved, library)
            self.assertEqual(len(self.list_projection.remembered_libraries()), 1)
        response = self.client.delete(base, headers=owner.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.list_projection.remembered(), [])
        self.assertEqual(self.list_projection.remembered_libraries(), [])
        trash = self.main_mod.DATA_DIR / ".trash" / response.json()["trash"]
        os.rename(trash, library.parent)        # 从回收站放回来
        with self.remembered(True):
            after = self.ask(owner, base, item)
        self.assertEqual(after[0], 200, after[1][:400])
        self.assertEqual(self.without_cursors(after[1]), self.without_cursors(before[1]))

    @needs_new_way
    def test_the_number_of_lists_and_of_rows_are_limited(self):
        owner, base = self.personal.owner, self.personal.base
        item = read("first", SCREEN)
        with self.remembered(True):
            with mock.patch.object(self.list_projection, "_LISTS_LIMIT", 1):
                self.ask(owner, base, item)
                self.assertEqual(len(self.list_projection.remembered()), 1)
                self.ask(owner, base, read("fulltext", FULLTEXT))
                self.assertEqual(len(self.list_projection.remembered()), 1)      # 最久没用的那一份让位
                self.assertEqual(self.list_projection.remembered()[0][2], "fulltext")
                real = self.list_projection._projection
                built = []
                with mock.patch.object(self.list_projection, "_projection",
                                       lambda *a, **k: built.append(1) or real(*a, **k)):
                    self.ask(owner, base, read("fulltext", FULLTEXT))
                self.assertEqual(built, [])                                   # 留下的那一份还能用
            self.setUp()
            with mock.patch.object(self.list_projection, "_ROWS_LIMIT", 5):
                self.ask(owner, base, item)
                self.assertEqual(self.list_projection.remembered(), [])          # 比上限大的列表不记
                page = json.loads(self.ask(owner, base, item)[1])
            self.assertEqual(page["total_scope"], 9)
            self.ask(owner, base, item)
            self.assertEqual(len(self.list_projection.remembered()), 1)

    @needs_new_way
    def test_what_was_remembered_too_long_ago_is_rebuilt(self):
        owner, base = self.personal.owner, self.personal.base
        item = read("first", SCREEN)
        real = self.list_projection._projection
        built = []
        counting = mock.patch.object(self.list_projection, "_projection",
                                     lambda *a, **k: built.append(1) or real(*a, **k))
        with self.remembered(True), counting:
            # 时限设成负数：记下的那一份一落下就已经过了点。设成 0 的话，「现在」和「到点」可能落在
            # 时钟的同一个刻度里（到点的判断是「现在 > 到点」），于是碰巧不算过期。
            with mock.patch.object(self.list_projection, "_REMEMBERED_FOR_SECONDS", -1.0):
                self.ask(owner, base, item)
                self.ask(owner, base, item)
            self.assertEqual(len(built), 2)       # 到了点的哪一份都不再用：两次都重算了
            self.ask(owner, base, item)
            self.assertEqual(len(built), 3)
            self.ask(owner, base, item)           # 这一份还没到点：不再重算
            self.assertEqual(len(built), 3)

    def test_with_the_switch_off_nothing_is_remembered_and_cursors_keep_their_old_format(self):
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(False):
            one = self.ask(owner, base, read("first", SCREEN, page_size=3))
            two = self.ask(owner, base, read("first", SCREEN, page_size=3))
        self.assertEqual(one, two)
        self.assertEqual(self.list_projection.remembered(), [])
        self.assertEqual(self.list_projection.remembered_libraries(), [])
        cursor = json.loads(one[1])["next_cursor"]
        payload = json.loads(base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_"))
        self.assertEqual(payload["v"], 1)

    def test_the_master_switch_and_the_switch_variable_turn_it_off(self):
        names = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_LIST_PROJECTION_REMEMBERED")
        saved = {name: os.environ.get(name) for name in names}
        before = runtime_switches.LIST_PROJECTION_REMEMBERED
        try:
            for master, own, expected in (("off", None, False), ("on", "off", False), (None, None, True), ("on", "on", True)):
                with self.subTest(master=master, own=own):
                    for name, value in zip(names, (master, own)):
                        if value is None:
                            os.environ.pop(name, None)
                        else:
                            os.environ[name] = value
                    importlib.reload(runtime_switches)
                    self.assertIs(runtime_switches.LIST_PROJECTION_REMEMBERED, expected)
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            importlib.reload(runtime_switches)
        self.assertIs(runtime_switches.LIST_PROJECTION_REMEMBERED, before)

    @needs_new_way
    def test_cursors_of_the_new_format_say_so(self):
        owner, base = self.personal.owner, self.personal.base
        with self.remembered(True):
            page = json.loads(self.ask(owner, base, read("first", SCREEN, page_size=3))[1])
        cursor = page["next_cursor"]
        payload = json.loads(base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_"))
        self.assertEqual(payload["v"], 2)
        self.assertEqual(payload["o"], 3)

    # -- 一个任务两个账号 -----------------------------------------------------
    @needs_new_way
    def test_two_accounts_keep_their_own_decision_versions_apart(self):
        owner, member = self.team.owner, self.team.member
        item = read("first", SCREEN)
        with self.remembered(True):
            self.ask(owner, self.team.base, item)
            self.ask(member, self.team.base, item)
            accounts = {entry[1] for entry in self.list_projection.remembered()}
            self.assertEqual(accounts, {owner.user_id, member.user_id})
            response = self.builder.decide(member, self.team.base, "K6", "exclude")
            self.assertEqual(response.status_code, 200, response.text)
            mine = json.loads(self.ask(member, self.team.base, item)[1])
            theirs = json.loads(self.ask(owner, self.team.base, item)[1])
        self.assertEqual(next(row for row in mine["items"] if row["key"] == "K6")["status"], ["exclude", "processed"])
        self.assertEqual(next(row for row in theirs["items"] if row["key"] == "K6")["status"], ["pending"])
        with self.remembered(False):
            plain_member = self.ask(member, self.team.base, item)
            plain_owner = self.ask(owner, self.team.base, item)
        self.assertEqual(next(row for row in json.loads(plain_member[1])["items"] if row["key"] == "K6")["status"],
                         ["exclude", "processed"])
        self.assertEqual(next(row for row in json.loads(plain_owner[1])["items"] if row["key"] == "K6")["status"],
                         ["pending"])


@contextmanager
def closing_connect(library):
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(library, timeout=15)) as conn:
        yield conn


if __name__ == "__main__":
    unittest.main()
