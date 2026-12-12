# -*- coding: utf-8 -*-
"""文献列表的每一行带上本人的标签（分页的筛选接口）。

个人任务在默认（桌面）模式、团队任务在服务器模式下走真实接口。钉住：

- ``POST /api/tasks/{task_id}/work-queue/{stage}/filter`` 的每一行带 ``tags``：
  本人给这篇文献打的标签，按组在任务里的顺序、组里按标签的顺序排；每项带
  标签编号、组编号、组的显示名和导出名、标签显示名、停用状态和组自己的停用
  状态；没打的行是空清单；
- 盲性不变：团队里各人只看到自己的，别人的标签名在整份回应里搜不到；
- 开关关着、或任务里一个标签组都没建过：回答和没有这个功能时完全一样（行里
  没有这个键；带上开关的回答去掉这个键之后和关着的一模一样）；
- 读标记的语句数不随这一页的行数增长（60 行和 100 行一样）；
- 翻页、换筛选条件、存一条决定之后再看，行上的标签还对；游标签翻到的页和
  开关关着时去掉这个键之后一样；
- 停用标签组之后，已有的标记照常出现在行上（组的停用状态如实带着）；
- 「全文工作清单」那个接口不在范围内：行上没有这个键。

直接读 SQLite 只用来取证（决定表、标记表），从不写；唯一的例外是语句数那条
测试：它在任何筛选请求之前把合成的文献和标记直接写进任务自己的库（大批导入
的登记和第一次列表构建之间有既有的竞态，见报告）。
"""
from __future__ import annotations

import gc
import importlib
import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_article_tags_list_rows_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "List-Rows-2026"
FILTER = "/work-queue/screen/filter"

_TITLES = ("List rows study of alpine meadows", "List rows trial of cold water immersion",
           "List rows survey of night shift health", "List rows review of urban gardens",
           "List rows cohort of plant based diets", "List rows analysis of cycle lanes",
           "List rows study of tidal energy", "List rows trial of guided breathing")
_JOURNALS = ("Alpine Ecology", "Cold Water Reports", "Night Shift Letters",
             "Urban Gardens Weekly", "Plant Based Diets", "Cycle Lane Studies")


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献（题目太像会被当成题录重复候选扣下，和这里无关）。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SR{index:03d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Author, Listed", f"PY  - 202{index % 10}",
                  f"JO  - {_JOURNALS[(index - 1) % len(_JOURNALS)]}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ArticleTagListRowsTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.outsider = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("listrowsowner", "listrowsb", "listrowsc", "listrowsout"))

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()
        fixture.cleanup()

    @contextmanager
    def _mode(self, value):
        saved = os.environ.get("REVIEWFLOW_MODE")
        os.environ["REVIEWFLOW_MODE"] = value
        try:
            yield
        finally:
            os.environ["REVIEWFLOW_MODE"] = saved

    # -- 页面上的动作 ----------------------------------------------------------
    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def new_task(self, label, records=6) -> str:
        name = f"list-rows-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "list rows"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def open(self, who, task_id):
        listed = self.call(who, "GET", "/api/tasks", params={"include_archived": "true"})
        self.assertEqual(listed.status_code, 200, listed.text)
        return self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")

    def set_business_role(self, task_id, member, role):
        response = self.call(self.owner, "PUT",
                             f"/api/tasks/{task_id}/collaboration/business-role/{member.user_id}",
                             json_body={"business_role": role})
        self.assertEqual(response.status_code, 200, response.text)

    def invite(self, task_id, member, *, role="coder", business="coder", owner_business=None):
        response = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                             json_body={"username": member.username, "role": role})
        self.assertEqual(response.status_code, 201, response.text)
        if owner_business is not None:
            self.set_business_role(task_id, self.owner, owner_business)
        self.set_business_role(task_id, member, business)
        opened = self.open(member, task_id)
        if role == "coder":
            self.assertEqual(opened.status_code, 200, opened.text)

    def team_of_two(self, label) -> str:
        """负责人加两位筛选员，三个人都筛。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="coder")
        self.invite(task_id, self.c)
        return task_id

    def decide(self, who, task_id, key, decision="include"):
        policy = self.call(self.owner, "GET",
                           f"/api/tasks/{task_id}/workflow-settings").json()["version"]
        saved = self.call(who, "POST", f"/api/tasks/{task_id}/decisions",
                          json_body={"zotero_key": key, "decision": decision,
                                     "reason": "Not relevant" if decision == "exclude" else "",
                                     "expected_policy_version": policy})
        self.assertEqual(saved.status_code, 200, saved.text)
        return saved

    # -- 标签接口 --------------------------------------------------------------
    def make_group(self, who, task_id, name, selection="multiple", tags=(), export_name=None):
        response = self.call(who, "POST", f"/api/tasks/{task_id}/article-tags/groups",
                             json_body={"name": name, "selection": selection,
                                        "export_name": export_name, "tags": list(tags)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["group"]

    def patch(self, who, task_id, path, body):
        response = self.call(who, "PATCH", f"/api/tasks/{task_id}/article-tags/{path}",
                             json_body=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def put_marks(self, who, task_id, key, add=()):
        response = self.call(who, "PUT", f"/api/tasks/{task_id}/article-tags/marks/{key}",
                             json_body={"add": list(add), "remove": []})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # -- 列表接口 --------------------------------------------------------------
    def filter_page(self, who, task_id, *, body=None, expect=200):
        response = self.call(who, "POST", f"/api/tasks/{task_id}{FILTER}",
                             json_body=body or {"page_size": 60})
        self.assertEqual(response.status_code, expect, response.text[:300])
        return response if expect != 200 else response.json()

    def badges_of(self, page, key):
        found = [item for item in page["items"] if item["key"] == key]
        self.assertEqual(len(found), 1, key)
        return found[0].get("tags")

    @staticmethod
    def stripped(page: dict) -> dict:
        """把每一行的 ``tags`` 键去掉之后的样子（和没有这个功能时逐项相同）。"""
        return {**page, "items": [{k: v for k, v in item.items() if k != "tags"}
                                  for item in page["items"]]}

    @staticmethod
    def own_marks_view(page: dict) -> dict:
        """只看带着标记的部分：行上的 ``tags`` 和分面计数（计数块里的标签名是全
        任务共用的定义，人人可见；块里的数只算本人的标记，别人的标记只可能从
        行上漏出来）。别人的标签名从这里搜不到才算盲性没破。"""
        bare = {k: v for k, v in page.items() if k != "tag_facets"}
        return ArticleTagListRowsTests.stripped(bare)

    # -- 场景 ------------------------------------------------------------------
    def tagged_task(self, label, records=6):
        """个人任务：两组（一个改过导出名），打标记，一个打过的标签停用。"""
        task_id = self.new_task(label, records=records)
        design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                 tags=["RCT", "队列"], export_name="design")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点", "背景"])
        self.patch(self.owner, task_id, f"groups/{design['group_id']}",
                   {"export_name": "study_design"})
        page = self.filter_page(self.owner, task_id)
        keys = [item["key"] for item in page["items"]]
        rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
        focus = use["tags"][0]["tag_id"]
        self.put_marks(self.owner, task_id, keys[0], add=[rct, focus])
        self.put_marks(self.owner, task_id, keys[2], add=[cohort])
        # 故意按和定义相反的先后打（用途在前）：行上的顺序仍按定义走。
        self.put_marks(self.owner, task_id, keys[4], add=[focus, rct])
        self.patch(self.owner, task_id, f"tags/{cohort}", {"active": False})
        return task_id, keys, design, use

    # =====================================================================
    # 行上的标签
    # =====================================================================
    def test_rows_carry_the_caller_own_tags(self):
        with self._mode("desktop"):
            task_id, keys, _design, _use = self.tagged_task("rows")
            page = self.filter_page(self.owner, task_id)
            self.assertEqual(self.badges_of(page, keys[0]), [
                {"tag_id": mock.ANY, "group_id": mock.ANY, "group_name": "研究设计",
                 "export_name": "study_design", "name": "RCT", "active": True,
                 "group_active": True},
                {"tag_id": mock.ANY, "group_id": mock.ANY, "group_name": "用途",
                 "export_name": "用途", "name": "重点", "active": True,
                 "group_active": True},
            ], "按组的顺序、组里按标签的顺序；导出名用改过的")
            self.assertEqual(self.badges_of(page, keys[2]), [
                {"tag_id": mock.ANY, "group_id": mock.ANY, "group_name": "研究设计",
                 "export_name": "study_design", "name": "队列", "active": False,
                 "group_active": True},
            ], "停用的标签照常出现，停用状态如实带着")
            self.assertEqual(self.badges_of(page, keys[1]), [], "没打的行是空清单")
            self.assertEqual(self.badges_of(page, keys[3]), [])
            self.assertEqual([b["name"] for b in self.badges_of(page, keys[4])],
                             ["RCT", "重点"], "打的时候反着打，行上仍按定义的顺序")
            # 精确的编号也要对得上（不是随便哪个标签）。
            design = self.make_group(self.owner, task_id, "编号组", tags=["编号一"])
            self.put_marks(self.owner, task_id, keys[1], add=[design["tags"][0]["tag_id"]])
            again = self.filter_page(self.owner, task_id)
            self.assertEqual(self.badges_of(again, keys[1])[0]["tag_id"],
                             design["tags"][0]["tag_id"])
            self.assertEqual(self.badges_of(again, keys[1])[0]["group_id"],
                             design["group_id"])

    def test_rows_survive_paging_filter_changes_and_decisions(self):
        with self._mode("desktop"):
            task_id, keys, _design, _use = self.tagged_task("paging", records=8)
            first = self.filter_page(self.owner, task_id, body={"page_size": 3})
            self.assertEqual([item["key"] for item in first["items"]], keys[:3])
            self.assertEqual(len(self.badges_of(first, keys[0])), 2)
            second = self.filter_page(self.owner, task_id,
                                      body={"page_size": 3, "cursor": first["next_cursor"]})
            self.assertEqual([item["key"] for item in second["items"]], keys[3:6])
            self.assertEqual(self.badges_of(second, keys[3]), [], "游标签翻页时每一行都带")
            # 换筛选条件：同一批行，标签照旧。
            narrowed = self.filter_page(self.owner, task_id,
                                        body={"page_size": 5, "query": {"text": "meadows"}})
            for item in narrowed["items"]:
                self.assertIn("tags", item)
            # 存一条决定之后再看：记住的列表重建，行上的标签还在。
            self.decide(self.owner, task_id, keys[1])
            after = self.filter_page(self.owner, task_id, body={"page_size": 5})
            self.assertEqual([item["key"] for item in after["items"]], keys[:5])
            self.assertEqual(len(self.badges_of(after, keys[0])), 2)
            self.assertEqual(self.badges_of(after, keys[2]),
                             [{"tag_id": mock.ANY, "group_id": mock.ANY,
                               "group_name": "研究设计", "export_name": "study_design",
                               "name": "队列", "active": False, "group_active": True}])

    def test_deactivated_group_keeps_marks_on_rows(self):
        with self._mode("desktop"):
            task_id = self.new_task("group-off")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
            rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
            keys = [item["key"] for item in self.filter_page(self.owner, task_id)["items"]]
            self.put_marks(self.owner, task_id, keys[0], add=[rct])
            self.put_marks(self.owner, task_id, keys[1], add=[cohort])
            self.patch(self.owner, task_id, f"groups/{design['group_id']}", {"active": False})
            page = self.filter_page(self.owner, task_id)
            self.assertEqual([(b["name"], b["active"], b["group_active"])
                              for b in self.badges_of(page, keys[0])], [("RCT", True, False)])
            self.assertEqual([(b["name"], b["active"], b["group_active"])
                              for b in self.badges_of(page, keys[1])],
                             [("队列", True, False)], "组停用后已有的标记照常在行上")
            self.patch(self.owner, task_id, f"groups/{design['group_id']}", {"active": True})
            again = self.filter_page(self.owner, task_id)
            self.assertEqual([(b["name"], b["active"], b["group_active"])
                              for b in self.badges_of(again, keys[0])], [("RCT", True, True)])

    # =====================================================================
    # 盲性：各人只见自己的
    # =====================================================================
    def test_team_members_see_only_their_own_tags(self):
        task_id = self.team_of_two("team-rows")
        design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
        use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
        rct, cohort, focus = (design["tags"][0]["tag_id"], design["tags"][1]["tag_id"],
                              use["tags"][0]["tag_id"])
        keys = [item["key"] for item in self.filter_page(self.b, task_id)["items"]]
        self.decide(self.b, task_id, keys[0])
        self.decide(self.c, task_id, keys[0])
        self.put_marks(self.b, task_id, keys[0], add=[rct])
        self.put_marks(self.c, task_id, keys[0], add=[focus, cohort])
        mine = self.filter_page(self.b, task_id)
        self.assertEqual([b["name"] for b in self.badges_of(mine, keys[0])], ["RCT"])
        theirs = self.filter_page(self.c, task_id)
        self.assertEqual([b["name"] for b in self.badges_of(theirs, keys[0])], ["队列", "重点"],
                         "各人只看到自己的，顺序也各按定义")
        self.assertNotIn("重点", json.dumps(self.own_marks_view(mine)), "回应里搜不到别人的标记")
        self.assertNotIn("RCT", json.dumps(self.own_marks_view(theirs)))
        owners = self.filter_page(self.owner, task_id)
        self.assertEqual(self.badges_of(owners, keys[0]), [], "负责人看到的也只有自己的")
        self.filter_page(self.outsider, task_id, expect=403)

    # =====================================================================
    # 开关关着 / 没建标签组：一字不差
    # =====================================================================
    def test_switch_off_or_no_groups_leaves_rows_untouched(self):
        with self._mode("desktop"):
            task_id, keys, _design, _use = self.tagged_task("switch-off")
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                switched_off = self.filter_page(self.owner, task_id)
            plain = self.filter_page(self.owner, task_id)
            for item in switched_off["items"]:
                self.assertNotIn("tags", item, "开关关着：行里没有这个键")
            self.assertNotIn("tag_facets", switched_off, "开关关着：回答里也没有计数这一块")
            self.assertEqual(self.own_marks_view(plain), switched_off,
                             "带上开关的回答去掉标签的键之后，和关着的一模一样")
            # 没建标签组的任务：开关开着也不加键。
            bare = self.new_task("no-groups")
            bare_page = self.filter_page(self.owner, bare)
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                bare_off = self.filter_page(self.owner, bare)
            for item in bare_page["items"]:
                self.assertNotIn("tags", item)
            self.assertNotIn("tag_facets", bare_page)
            self.assertEqual(bare_page, bare_off)

    def test_fulltext_worklist_rows_stay_without_tags(self):
        with self._mode("desktop"):
            task_id, keys, _design, _use = self.tagged_task("worklist")
            self.decide(self.owner, task_id, keys[0])
            response = self.call(self.owner, "POST",
                                 f"/api/tasks/{task_id}/fulltext-worklist/query",
                                 json_body={"page_size": 10})
            self.assertEqual(response.status_code, 200, response.text[:300])
            page = response.json()
            self.assertTrue(page["items"], "工作清单里有已纳入的文献")
            for item in page["items"]:
                self.assertNotIn("tags", item, "工作清单不在这次的范围内：行上没有键")

    # =====================================================================
    # 一页读几次
    # =====================================================================
    def test_marks_are_read_once_per_page_not_per_row(self):
        """一页 60 行和一页 100 行，读标记表的语句数相同（不随行数增长）。

        大批导入的登记和第一次列表构建之间存在既有的竞态（起点上同样如此，
        见报告），所以这里的十万级取数不用接口导入：任务壳走接口，文献和标记
        在任何筛选请求之前直接写进它自己的库（本文件里唯一一处直接写）。
        """
        with self._mode("desktop"):
            name = f"list-rows-count-{uuid.uuid4().hex[:6]}"
            response = self.call(self.owner, "POST", "/api/tasks",
                                 json_body={"name": name, "description": "list rows"})
            self.assertEqual(response.status_code, 201, response.text)
            task_id = response.json()["task_id"]
            import sqlite3  # noqa: F401  # 只为下面 with closing 的连接

            from coscreen import db as db_mod
            from coscreen import tasks as tasks_mod
            from coscreen.models import Article
            from custom_backend.article_tags_api import prepare_article_tag_storage

            info = tasks_mod.find_task(task_id, DATA_DIR)
            db = info.dir / f"{tasks_mod.slugify_screener(self.owner.username)}.db"
            db_mod.init_db(db)
            db_mod.upsert_articles(db, [
                Article(zotero_key=f"SR{index:03d}", item_type="journalArticle",
                        title=f"Count test article {index:03d} on a synthetic topic",
                        authors="Author, Counted", journal="J", year=2024,
                        source_format="ris")
                for index in range(1, 121)], [])
            prepare_article_tag_storage(db)
            now = "2026-12-11T00:00:00Z"
            with db_mod._connect(db) as conn:
                conn.execute("INSERT INTO article_tag_groups VALUES('g0','研究设计',"
                             "'研究设计','multiple','design','design',0,1,?,?)", (now, now))
                conn.execute("INSERT INTO article_tags VALUES('t_rct','g0','RCT','rct',"
                             "0,1,?,?)", (now, now))
                conn.executemany("INSERT INTO article_tag_marks VALUES(?,?,?,?)",
                                 [(f"SR{index:03d}", "t_rct", now, now)
                                  for index in (1, 2, 3)])
            first = self.filter_page(self.owner, task_id)
            self.assertEqual(len(first["items"]), 60, "第一页 60 行")
            self.assertTrue([item for item in first["items"] if item.get("tags")],
                            "标记过的行真的带出了标签")
            wf = importlib.import_module("coscreen.review_workflow")
            original_connect = wf.connect
            statements: list[str] = []

            def counting_connect(path, *args, **kwargs):
                conn = original_connect(path, *args, **kwargs)
                conn.set_trace_callback(statements.append)
                return conn

            def count_for(page_size: int) -> int:
                statements.clear()
                with mock.patch.object(wf, "connect", counting_connect):
                    self.filter_page(self.owner, task_id, body={"page_size": page_size})
                return len([sql for sql in statements if "article_tag_marks" in sql])

            small, large = count_for(60), count_for(100)
            self.assertEqual(small, large, "读标记的语句数不随行数增长")
            self.assertGreaterEqual(small, 1, "真的读到了标记（计数不能是空转）")
            self.assertLessEqual(small, 3, (small, large))


if __name__ == "__main__":
    unittest.main()
