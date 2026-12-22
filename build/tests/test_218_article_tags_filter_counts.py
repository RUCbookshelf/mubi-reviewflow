# -*- coding: utf-8 -*-
"""分面里标签的计数：按组、按本人、按当前范围。

个人任务在默认（桌面）模式、团队任务在服务器模式下走真实接口。钉住：

- ``POST /api/tasks/{task_id}/work-queue/{stage}/filter`` 的回答里多一块
  ``tag_facets``：每个还在用的组一块（组编号、显示名、单选多选），组里还在用
  的每个标签各有多少条在当前范围内（0 条也列），加这个组里「未打标签」的行数；
  基数和别的分面相同（整个范围，跟筛选条件无关）；
- 计数只算请求的人自己的标记，别人的一个都不进来；打在停用标签上的标记不进
  任何一栏；停用的组整块不出现，停用的标签不列；
- 打上、去掉标签之后，下一次请求的计数就是新的（标记进了本人的版本，记住的
  那份自然换掉）；
- 任务里一个标签组都没建过：回答和没有这一块时一字不差；「全文工作清单」和
  复筛的列表不加这一块；
- 按版本记住的和每次从头算的两条路，这一块完全相同；
- 行上 ``tags`` 的形状照旧；记住的路线上贴标签不再读库，标记表一次请求只**读
  一遍**（语句上是「表在不在」的探测加一条整表读，共两条）：记住的热路一遍；
  刚变过之后的第一次两遍，多的一遍是记下来之前的复核——决定表本来也是这么
  复核的。去掉再打回同样的标记，内容回到原样，版本也回到原来那份（内容指纹
  的性质），回答照样正确，这条也钉住。
"""
from __future__ import annotations

import gc
import json
import os
import sys
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_article_tags_filter_counts_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app  # noqa: E402

PASSWORD = "Filter-Counts-2026"
FILTER = "/work-queue/screen/filter"

_TITLES = ("Filter counts study of coastal dunes", "Filter counts trial of cold brew coffee",
           "Filter counts survey of overnight freight", "Filter counts review of rooftop solar",
           "Filter counts cohort of urban beekeeping", "Filter counts analysis of quiet zones")


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献（题目太像会被当成题录重复候选扣下，和这里无关）。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - FC{index:03d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Author, Counted", f"PY  - 202{index % 10}",
                  f"JO  - Journal of Filter Counts {index % 3}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ArticleTagFilterCountsTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c = (Actor(auth_mod.create_user(name, PASSWORD))
                                   for name in ("countsowner", "countsb", "countsc"))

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
        name = f"filter-counts-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "filter counts"})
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
        """负责人加两位筛选员。"""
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

    def put_marks(self, who, task_id, key, add=(), remove=()):
        response = self.call(who, "PUT", f"/api/tasks/{task_id}/article-tags/marks/{key}",
                             json_body={"add": list(add), "remove": list(remove)})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # -- 列表接口 --------------------------------------------------------------
    def filter_page(self, who, task_id, *, body=None, expect=200):
        response = self.call(who, "POST", f"/api/tasks/{task_id}{FILTER}",
                             json_body=body or {"page_size": 60})
        self.assertEqual(response.status_code, expect, response.text[:300])
        return response if expect != 200 else response.json()

    def counts_of(self, page, name):
        found = [group for group in page.get("tag_facets", []) if group["name"] == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def tagged_task(self, label, records=6):
        """个人任务：两组（一单一多），三篇打了标记，一篇的标记打在两个组里。"""
        task_id = self.new_task(label, records=records)
        design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                 tags=["RCT", "队列"], export_name="design")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点", "背景"])
        page = self.filter_page(self.owner, task_id)
        keys = [item["key"] for item in page["items"]]
        rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
        focus, background = use["tags"][0]["tag_id"], use["tags"][1]["tag_id"]
        self.put_marks(self.owner, task_id, keys[0], add=[rct, focus])
        self.put_marks(self.owner, task_id, keys[2], add=[cohort])
        self.put_marks(self.owner, task_id, keys[4], add=[focus, rct])
        return task_id, keys, design, use, (rct, cohort, focus, background)

    @staticmethod
    def without_cursors(page: dict) -> dict:
        """游标签两条路的格式不同，其余每一项都要对得上。"""
        return {k: v for k, v in page.items() if k not in ("previous_cursor", "next_cursor")}

    def request_with_statement_count(self, who, task_id, body=None):
        """发一次列表请求，返回 ``(碰到标记表的语句数, 回答)``。

        一遍读=两条语句（「表在不在」的探测加整表读）：热路 2 条；刚变过之后的
        第一次 4 条（指纹加复核）。
        """
        from coscreen import review_workflow as wf
        statements: list[str] = []
        original_connect = wf.connect

        def counting_connect(path, *args, **kwargs):
            conn = original_connect(path, *args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with mock.patch.object(wf, "connect", counting_connect):
            page = self.filter_page(who, task_id, body=body)
        return len([sql for sql in statements if "article_tag_marks" in sql]), page

    # =====================================================================
    # 每组每个标签的条数、未打标签、范围基数
    # =====================================================================
    def test_counts_per_group_and_scope_basis(self):
        with self._mode("desktop"):
            task_id, keys, design, use, (rct, cohort, focus, background) = (
                self.tagged_task("counts"))
            page = self.filter_page(self.owner, task_id)
            self.assertEqual(page["tag_facets"], [
                {"group_id": design["group_id"], "name": "研究设计", "selection": "multiple",
                 "tags": [{"tag_id": rct, "name": "RCT", "count": 2},
                          {"tag_id": cohort, "name": "队列", "count": 1}],
                 "untagged": 3},
                {"group_id": use["group_id"], "name": "用途", "selection": "multiple",
                 "tags": [{"tag_id": focus, "name": "重点", "count": 2},
                          {"tag_id": background, "name": "背景", "count": 0}],
                 "untagged": 4},
            ], "组按任务的顺序，组里按标签的顺序；0 条的也列；未打标签按这个组的标记算")
            # 只看未判定之后：列表窄了，计数还是整个范围的（和别的分面同一个基数）。
            self.decide(self.owner, task_id, keys[4])
            narrowed = self.filter_page(self.owner, task_id, body={
                "page_size": 60, "filters": {"status": ["pending"]}})
            self.assertLess(narrowed["total_matched"], narrowed["total_scope"])
            self.assertEqual(narrowed["tag_facets"], page["tag_facets"],
                             "基数是范围：打了标签但已判定的那条照样计进它的标签")
            plain = self.filter_page(self.owner, task_id)
            self.assertEqual(plain["tag_facets"], page["tag_facets"])
            # 请求里带了标签条件：第二小份起按条件筛，形状不对回结构化的 400
            # （build/tests/test_218_article_tags_filter.py 钉住全部形状）；空条件
            # 照旧和不带这个字段一字不差。
            with_tags = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                  json_body={"page_size": 60, "tags": [rct]})
            self.assertEqual(with_tags.status_code, 400, with_tags.text[:300])
            self.assertEqual(with_tags.json()["detail"]["error_code"], "article_tags_body_invalid")
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": {"groups": []}}), plain)
            # 建了组的任务，「全文工作清单」也不加这一块。
            worklist = self.call(self.owner, "POST",
                                 f"/api/tasks/{task_id}/fulltext-worklist/query",
                                 json_body={"page_size": 10}).json()
            self.assertNotIn("tag_facets", worklist, "建了组也不给工作清单加计数")

    def test_disabled_tags_and_groups_stay_out(self):
        with self._mode("desktop"):
            task_id, keys, design, use, (rct, cohort, focus, background) = (
                self.tagged_task("disabled"))
            # 0 条的还在用标签（背景）在上面的场景里已经列着；这里停用它。
            self.patch(self.owner, task_id, f"tags/{background}", {"active": False})
            page = self.filter_page(self.owner, task_id)
            self.assertEqual([tag["name"] for tag in self.counts_of(page, "用途")["tags"]],
                             ["重点"], "停用的标签不列")
            self.patch(self.owner, task_id, f"groups/{use['group_id']}", {"active": False})
            page = self.filter_page(self.owner, task_id)
            self.assertEqual([group["name"] for group in page["tag_facets"]], ["研究设计"],
                             "组停用之后整块不出现")
            # 打在停用标签上的标记不进任何一栏：队列停用后，打它的人算「未打标签」。
            self.put_marks(self.owner, task_id, keys[5], add=[cohort])
            self.patch(self.owner, task_id, f"tags/{cohort}", {"active": False})
            page = self.filter_page(self.owner, task_id)
            design_counts = self.counts_of(page, "研究设计")
            self.assertEqual([tag["name"] for tag in design_counts["tags"]], ["RCT"])
            self.assertEqual(design_counts["untagged"], 4, "只有停用标签的行算未打")
            # 恢复之后一切回来。
            self.patch(self.owner, task_id, f"tags/{cohort}", {"active": True})
            self.patch(self.owner, task_id, f"tags/{background}", {"active": True})
            self.patch(self.owner, task_id, f"groups/{use['group_id']}", {"active": True})
            page = self.filter_page(self.owner, task_id)
            self.assertEqual(self.counts_of(page, "研究设计")["tags"],
                             [{"tag_id": rct, "name": "RCT", "count": 2},
                              {"tag_id": cohort, "name": "队列", "count": 2}])
            self.assertEqual(self.counts_of(page, "用途")["tags"],
                             [{"tag_id": focus, "name": "重点", "count": 2},
                              {"tag_id": background, "name": "背景", "count": 0}])

    # =====================================================================
    # 盲性：各人的计数只算自己的标记
    # =====================================================================
    def test_team_counts_only_own_marks(self):
        task_id = self.team_of_two("team-counts")
        design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
        use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
        rct, cohort, focus = (design["tags"][0]["tag_id"], design["tags"][1]["tag_id"],
                              use["tags"][0]["tag_id"])
        keys = [item["key"] for item in self.filter_page(self.b, task_id)["items"]]
        self.put_marks(self.b, task_id, keys[0], add=[rct])
        self.put_marks(self.c, task_id, keys[0], add=[cohort, focus])
        self.put_marks(self.owner, task_id, keys[1], add=[rct])
        mine_b = self.filter_page(self.b, task_id)
        self.assertEqual(self.counts_of(mine_b, "研究设计"),
                         {"group_id": design["group_id"], "name": "研究设计",
                          "selection": "multiple",
                          "tags": [{"tag_id": rct, "name": "RCT", "count": 1},
                                   {"tag_id": cohort, "name": "队列", "count": 0}],
                          "untagged": 5}, "只有自己的标记")
        self.assertEqual(self.counts_of(mine_b, "用途")["tags"],
                         [{"tag_id": focus, "name": "重点", "count": 0}])
        mine_c = self.filter_page(self.c, task_id)
        self.assertEqual(self.counts_of(mine_c, "研究设计")["tags"],
                         [{"tag_id": rct, "name": "RCT", "count": 0},
                          {"tag_id": cohort, "name": "队列", "count": 1}])
        self.assertEqual(self.counts_of(mine_c, "用途")["tags"],
                         [{"tag_id": focus, "name": "重点", "count": 1}])
        mine_owner = self.filter_page(self.owner, task_id)
        self.assertEqual(self.counts_of(mine_owner, "研究设计")["tags"],
                         [{"tag_id": rct, "name": "RCT", "count": 1},
                          {"tag_id": cohort, "name": "队列", "count": 0}],
                         "负责人数自己打的，不多数成员的")
        # 别人的标记从带着标记的部分搜不到（计数块里的标签名是全任务共用的定义）。
        for page, others in ((mine_b, ("队列", "重点")), (mine_c, ("RCT",)),
                             (mine_owner, ("队列", "重点"))):
            visible = {k: v for k, v in page.items() if k != "tag_facets"}
            for name in others:
                self.assertNotIn(name, json.dumps(visible), name)
        statements, _page = self.request_with_statement_count(self.b, task_id)
        self.assertEqual(statements, 2, "记住的热路一遍读（探测加整表读）")

    # =====================================================================
    # 打上、去掉之后下一次请求就是新的
    # =====================================================================
    def test_removal_and_readdition_refresh_next_request(self):
        from custom_backend import list_projection
        with self._mode("desktop"):
            task_id, keys, _design, _use, (rct, cohort, _focus, _background) = (
                self.tagged_task("refresh"))
            _first, page = self.request_with_statement_count(self.owner, task_id)
            self.assertEqual(self.counts_of(page, "研究设计")["tags"][0]["count"], 2)
            self.assertTrue(list_projection.remembered(), "这份列表记下了")
            self.put_marks(self.owner, task_id, keys[0], remove=[rct])
            gone = self.filter_page(self.owner, task_id)
            self.assertEqual(self.counts_of(gone, "研究设计")["tags"][0]["count"], 1,
                             "去掉之后下一次请求就是新的")
            self.assertEqual(self.counts_of(gone, "研究设计")["untagged"], 4)
            # 打回去：内容回到最初那份，版本指纹也回到原来那份，回答照样正确。
            self.put_marks(self.owner, task_id, keys[0], add=[rct])
            statements, back = self.request_with_statement_count(self.owner, task_id)
            self.assertEqual(statements, 2, "内容回到原样：直接翻原来那份，一遍读")
            self.assertEqual(self.counts_of(back, "研究设计")["tags"][0]["count"], 2, "打回去又回来")
            self.assertEqual(self.counts_of(back, "研究设计")["untagged"], 3)
            # 全新的标记内容：第一次现算，下一次只取一遍指纹。第一次读三遍标签这一段：记下的那份对不上
            # （读一遍指纹，定义和标记各一条），现算时读出标记本身（又两条），记下来之前复核一遍（再两条）。
            self.put_marks(self.owner, task_id, keys[1], add=[cohort])
            statements, fresh = self.request_with_statement_count(self.owner, task_id)
            self.assertEqual(statements, 6, "刚变过之后的第一次：指纹、现算、复核各读一遍")
            self.assertEqual(self.counts_of(fresh, "研究设计")["tags"],
                             [{"tag_id": rct, "name": "RCT", "count": 2},
                              {"tag_id": cohort, "name": "队列", "count": 2}])
            self.assertEqual(self.counts_of(fresh, "研究设计")["untagged"], 2)
            statements, again = self.request_with_statement_count(self.owner, task_id)
            self.assertEqual(statements, 2, "记住的热路一遍读")
            self.assertEqual(again["tag_facets"], fresh["tag_facets"])
            self.assertTrue(list_projection.remembered(), "重建过的新份又记下了")

    # =====================================================================
    # 没建组一字不差；工作清单、复筛列表不加这一块
    # =====================================================================
    def test_no_groups_response_unchanged_and_worklist_clean(self):
        with self._mode("desktop"):
            bare = self.new_task("bare")
            page = self.filter_page(self.owner, bare)
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                switched_off = self.filter_page(self.owner, bare)
            self.assertEqual(page, switched_off,
                             "没建组：回答和开关关着的一字不差（怎么比的：开关对照）")
            self.assertNotIn("tag_facets", page)
            self.decide(self.owner, bare, page["items"][0]["key"])
            body = {"page_size": 10}
            worklist = self.call(self.owner, "POST",
                                 f"/api/tasks/{bare}/fulltext-worklist/query",
                                 json_body=body).json()
            fulltext = self.filter_page(self.owner, bare, body=body)
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                worklist_off = self.call(self.owner, "POST",
                                         f"/api/tasks/{bare}/fulltext-worklist/query",
                                         json_body=body).json()
                fulltext_off = self.filter_page(self.owner, bare, body=body)
            self.assertNotIn("tag_facets", worklist, "工作清单不加这一块")
            self.assertNotIn("tag_facets", fulltext, "复筛列表也不加没建组的任务")
            self.assertEqual(worklist, worklist_off)
            self.assertEqual(self.without_cursors(fulltext), self.without_cursors(fulltext_off))

    # =====================================================================
    # 两条路这一块一样；行上的形状照旧
    # =====================================================================
    def test_remembered_and_from_scratch_agree(self):
        with self._mode("desktop"):
            task_id, keys, _design, _use, _tags = self.tagged_task("paths")
            remembered = self.filter_page(self.owner, task_id)
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                from_scratch = self.filter_page(self.owner, task_id)
            self.assertEqual(self.without_cursors(from_scratch), self.without_cursors(remembered),
                             "游标签两条路的格式不同，其余每一项（含计数块）都一样")
            for row, other in zip(remembered["items"], from_scratch["items"]):
                self.assertEqual(row.get("tags"), other.get("tags"))

    def test_row_tags_shape_unchanged(self):
        with self._mode("desktop"):
            task_id, keys, design, use, (rct, _cohort, focus, _background) = (
                self.tagged_task("shape"))
            page = self.filter_page(self.owner, task_id)
            rows = {item["key"]: item for item in page["items"]}
            self.assertEqual(rows[keys[0]]["tags"], [
                {"tag_id": rct, "group_id": design["group_id"], "group_name": "研究设计",
                 "export_name": "design", "name": "RCT", "active": True, "group_active": True},
                {"tag_id": focus, "group_id": use["group_id"], "group_name": "用途",
                 "export_name": "用途", "name": "重点", "active": True, "group_active": True},
            ], "行上的标签形状照旧，和分面的计数各自独立")
            self.assertEqual(rows[keys[1]]["tags"], [])
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                from_scratch = self.filter_page(self.owner, task_id)
            rows = {item["key"]: item for item in from_scratch["items"]}
            self.assertEqual(rows[keys[0]]["tags"], page["items"][0]["tags"])
            statements, _page = self.request_with_statement_count(self.owner, task_id)
            self.assertEqual(statements, 2, "记住的热路一遍读")
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                statements, _page = self.request_with_statement_count(self.owner, task_id)
            self.assertEqual(statements, 2, "从头算的那条路也一遍读")


if __name__ == "__main__":
    unittest.main()
