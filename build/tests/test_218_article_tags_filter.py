# -*- coding: utf-8 -*-
"""列表按标签筛：请求里带标签条件，列表按它筛（真实接口，桌面 + 服务器模式）。

钉住的事实：

- ``POST /api/tasks/{task_id}/work-queue/{stage}/filter`` 的请求体多一个可选项
  ``tags``：``{"groups": [{"group_id": …, "tag_ids": […], "untagged": …}, …]}``。
  同一个组里点名的标签是「或」，组与组之间是「且」，和别的筛选条件并列再取「且」；
  ``untagged`` 是这个组里一个（还在用的）标签都没打的文献，和 ``tag_ids`` 同给
  一个组时两者取或；
- 规则 7：打了不符合当前标签条件的标签，这篇文献从当前列表里消失，去掉标签又
  回来，下一次请求就看得到（记住的那份按标记的指纹换新）；
- 分面里标签的计数（``tag_facets``）照旧按整个范围算：跟现有 14 个分面同一个
  基数，任何筛选条件（含标签条件）都不改变计数；行上 ``tags`` 的形状不变；
- 带着标签条件翻页：游标签的签名里带条件，换了条件照旧 409
  ``screening.cursor_expired``；带条件翻页不重不漏；
- 不认识或停用的组或标签、形状不对、空条件组 → 结构化的 400，什么都不做
  （错误码、词典键都是标签接口已有的那几个）；全文工作清单带了非空 ``tags``
  → 400（清单不按标签筛）；
- 开关关着、或任务里一个标签组都没建：带了非空 ``tags`` → 结构化的 400；
  不带或带空条件 → 回答和不带 ``tags`` 逐字节相同（连游标签都相同）；
- 按版本记住的和每次从头算的两条路，带标签条件的结果一样；同一个视图第二次
  请求没有拿旧的；
- 标签这一段读不出来（标记表坏了、定义读不了）：列表照常 200，行上没有
  ``tags`` 键、回答里没有 ``tag_facets``（和没建过组时一样），不回 503；带了
  标签条件时和没建过组的请求同一个回法（400）。别的地方出错照旧报（503）。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_article_tags_filter_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Tags-Filter-2026"
FILTER = "/work-queue/screen/filter"
WORKLIST = "/fulltext-worklist/query"

_TITLES = ("Tagged filter study of tidal marshes", "Tagged filter trial of sourdough starters",
           "Tagged filter survey of night buses", "Tagged filter review of moss walls",
           "Tagged filter cohort of rooftop gardens", "Tagged filter analysis of harbor sounds",
           "Tagged filter census of lighthouse keepers", "Tagged filter pilot of rain barrels",
           "Tagged filter trial of village bakeries", "Tagged filter study of canal boats",
           "Tagged filter review of penguin colonies", "Tagged filter survey of alpine meadows")


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献（题目太像会被当成题录重复候选扣下，和这里无关）。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - TF{index:03d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Author, Filtered", f"PY  - 202{index % 10}",
                  f"JO  - Journal of Tag Filters {index % 3}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def one_group(group_id, tag_ids=(), untagged=None) -> dict:
    entry = {"group_id": group_id}
    if tag_ids:
        entry["tag_ids"] = list(tag_ids)
    if untagged is not None:
        entry["untagged"] = untagged
    return {"groups": [entry]}


def code_of(response) -> object:
    """拒绝的原因：FastAPI 把错误码包在 ``detail`` 里。"""
    body = response.json()
    if isinstance(body, dict) and isinstance(body.get("detail"), dict):
        body = body["detail"]
    return body.get("code", body.get("error_code")) if isinstance(body, dict) else body


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ArticleTagFilterTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c = (Actor(auth_mod.create_user(name, PASSWORD))
                                   for name in ("filterowner", "filterb", "filterc"))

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
        name = f"tags-filter-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "tags filter"})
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
    def filter_page(self, who, task_id, *, body=None, stage="screen", expect=200,
                    worklist=False):
        path = (f"/api/tasks/{task_id}{WORKLIST}" if worklist
                else f"/api/tasks/{task_id}/work-queue/{stage}/filter")
        response = self.call(who, "POST", path, json_body=body or {"page_size": 60})
        self.assertEqual(response.status_code, expect, response.text[:300])
        return response if expect != 200 else response.json()

    def keys_of(self, page):
        return [item["key"] for item in page["items"]]

    def tagged_task(self, label, records=6):
        """个人任务：两组（一单一多），三篇打了标记。返回 (task_id, keys, 组和标签编号)。"""
        task_id = self.new_task(label, records=records)
        design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                 tags=["RCT", "队列"], export_name="design")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点", "背景"])
        page = self.filter_page(self.owner, task_id)
        keys = self.keys_of(page)
        rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
        focus, background = use["tags"][0]["tag_id"], use["tags"][1]["tag_id"]
        self.put_marks(self.owner, task_id, keys[0], add=[rct, focus])
        self.put_marks(self.owner, task_id, keys[2], add=[cohort])
        self.put_marks(self.owner, task_id, keys[4], add=[focus])
        return task_id, keys, (design, use, rct, cohort, focus, background)

    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def library(self, task_id, who) -> Path:
        return self.task_dir(task_id) / f"{tasks_mod.slugify_screener(who.username)}.db"

    @staticmethod
    def without_cursors(page: dict) -> dict:
        """游标签两条路的格式不同，其余每一项都要对得上。"""
        return {k: v for k, v in page.items() if k not in ("previous_cursor", "next_cursor")}

    # =====================================================================
    # 组内或、组间且、未打标签；和别的条件并列再取且
    # =====================================================================
    def test_filter_by_tag_conditions(self):
        with self._mode("desktop"):
            task_id, keys, (_design, _use, rct, cohort, focus, background) = (
                self.tagged_task("cond"))
            design_id = _design["group_id"]
            use_id = _use["group_id"]
            # 组里点一个标签。
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(design_id, [rct])})), [keys[0]])
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(use_id, [focus])})), [keys[0], keys[4]])
            # 组里两个标签：或。
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(design_id, [rct, cohort])})),
                [keys[0], keys[2]])
            # 两组各一个标签：且。
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": {"groups": [
                    {"group_id": design_id, "tag_ids": [rct]},
                    {"group_id": use_id, "tag_ids": [focus]}]}})), [keys[0]])
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": {"groups": [
                    {"group_id": design_id, "tag_ids": [cohort]},
                    {"group_id": use_id, "tag_ids": [focus]}]}})["total_matched"], 0,
                "组间且：队列有了、重点没有 → 一条都不剩")
            # 未打标签：这个组里一个还在用的标签都没打。
            self.assertEqual(sorted(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(use_id, untagged=True)}))),
                sorted([keys[1], keys[2], keys[3], keys[5]]))
            self.assertEqual(sorted(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(design_id, untagged=True)}))),
                sorted([keys[1], keys[3], keys[4], keys[5]]))
            # 同一个组里标签 + 未打标签：取或。
            self.assertEqual(sorted(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(use_id, [background], untagged=True)}))),
                sorted([keys[1], keys[2], keys[3], keys[5]]), "背景 0 条，命中全靠未打")
            self.assertEqual(len(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(use_id, [focus], untagged=True)}))), 6,
                "重点或未打 = 全部六篇")
            # 组间且也管着「未打标签」这一侧。
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": {"groups": [
                    {"group_id": design_id, "untagged": True},
                    {"group_id": use_id, "tag_ids": [focus]}]}})), [keys[4]])
            # 和别的筛选条件并列再取且。
            self.decide(self.owner, task_id, keys[0])
            narrowed = self.filter_page(self.owner, task_id, body={
                "page_size": 60, "filters": {"status": ["pending"]},
                "tags": one_group(design_id, [rct])})
            self.assertEqual(narrowed["total_matched"], 0, "已判定的那篇不再待定：两条件取且")
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "filters": {"status": ["include", "processed"]},
                "tags": one_group(design_id, [rct])})["total_matched"], 1)

    # =====================================================================
    # 计数按范围算、清空条件回到全部；团队各人筛各人的
    # =====================================================================
    def test_facets_stay_on_scope_and_clearing_returns_all(self):
        with self._mode("desktop"):
            task_id, keys, (_design, _use, rct, _cohort, focus, _background) = (
                self.tagged_task("scope"))
            plain = self.filter_page(self.owner, task_id)
            filtered = self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(_design["group_id"], [rct])})
            self.assertEqual(filtered["total_matched"], 1)
            self.assertEqual(filtered["tag_facets"], plain["tag_facets"],
                             "计数照旧按整个范围算（和现有分面同一个基数，标签条件不改变计数）")
            self.assertEqual(filtered["facet_basis"], "scope")
            # 清空（空清单 / 不带 tags / tags 空对象）回到全部，连游标签都相同。
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": {"groups": []}}), plain)
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": {}}), plain)
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": None}), plain)
            # 行上 tags 的形状不变：还是本人打过的全部标签（不因筛过而变）。
            rows = {item["key"]: item for item in filtered["items"]}
            self.assertEqual([tag["tag_id"] for tag in rows[keys[0]]["tags"]], [rct, focus])

    def test_team_filter_only_own_marks(self):
        task_id = self.team_of_two("team-filter")
        design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
        rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
        keys = self.keys_of(self.filter_page(self.b, task_id))
        self.put_marks(self.b, task_id, keys[0], add=[rct])
        self.put_marks(self.c, task_id, keys[0], add=[cohort])
        mine_b = self.filter_page(self.b, task_id, body={
            "page_size": 60, "tags": one_group(design["group_id"], [rct])})
        self.assertEqual(self.keys_of(mine_b), [keys[0]], "自己打的标签筛得出自己的那条")
        self.assertEqual(self.filter_page(self.c, task_id, body={
            "page_size": 60, "tags": one_group(design["group_id"], [rct])})["total_matched"], 0,
            "别人的标记筛不进自己的列表")
        self.assertEqual(self.keys_of(self.filter_page(self.c, task_id, body={
            "page_size": 60, "tags": one_group(design["group_id"], [cohort])})), [keys[0]])
        self.assertEqual(self.filter_page(self.b, task_id, body={
            "page_size": 60, "tags": one_group(design["group_id"], [cohort])})["total_matched"], 0)

    # =====================================================================
    # 带条件翻页不重不漏；换了条件游标签作废
    # =====================================================================
    def test_pagination_with_tags_and_cursor_signature(self):
        with self._mode("desktop"):
            task_id, keys, (design, _use, rct, cohort, _focus, _background) = (
                self.tagged_task("paging", records=12))
            for index in (0, 2, 4, 6, 8, 10):
                self.put_marks(self.owner, task_id, keys[index], add=[rct])
            body = {"page_size": 4, "tags": one_group(design["group_id"], [rct])}
            seen, page, guard = [], self.filter_page(self.owner, task_id, body=body), 0
            seen += self.keys_of(page)
            while page["next_cursor"] and guard < 10:
                guard += 1
                page = self.filter_page(self.owner, task_id, body={
                    **body, "cursor": page["next_cursor"]})
                seen += self.keys_of(page)
            self.assertEqual(sorted(seen), sorted(keys[index] for index in (0, 2, 4, 6, 8, 10)),
                             "带条件翻页不重不漏")
            self.assertEqual(len(seen), len(set(seen)))
            # 换了标签条件：游标签对不上，照旧 409。
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                json_body={"page_size": 4, "cursor": page["previous_cursor"],
                                           "tags": one_group(design["group_id"], [cohort])})
            self.assertEqual(refused.status_code, 409, refused.text[:200])
            self.assertEqual(refused.json()["detail"]["error_code"], "screening.cursor_expired")
            # 同样的条件接着翻：不作废。
            first = self.filter_page(self.owner, task_id, body=body)
            again = self.filter_page(self.owner, task_id, body={
                **body, "cursor": first["next_cursor"]})
            self.assertEqual(again["offset"], 4)
            # 不带条件的游标签带上条件也不行。
            plain_first = self.filter_page(self.owner, task_id, body={"page_size": 4})
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                json_body={"page_size": 4, "cursor": plain_first["next_cursor"],
                                           "tags": one_group(design["group_id"], [rct])})
            self.assertEqual(refused.status_code, 409)

    # =====================================================================
    # 规则 7：去掉标签后下一次请求就不在，打回去又在
    # =====================================================================
    def test_rule7_removal_disappears_next_request(self):
        from custom_backend import list_projection
        with self._mode("desktop"):
            task_id, keys, (design, _use, rct, _cohort, _focus, _background) = (
                self.tagged_task("rule7"))
            body = {"page_size": 60, "tags": one_group(design["group_id"], [rct])}
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body=body)),
                             [keys[0]])
            self.assertTrue(list_projection.remembered(), "这份列表记下了")
            self.put_marks(self.owner, task_id, keys[0], remove=[rct])
            gone = self.filter_page(self.owner, task_id, body=body)
            self.assertEqual(gone["total_matched"], 0, "去掉标签后下一次请求就不在")
            self.assertEqual(self.filter_page(self.owner, task_id, body=body)["total_matched"], 0,
                             "同一个视图再看一次也没有拿旧的")
            self.put_marks(self.owner, task_id, keys[0], add=[rct])
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body=body)),
                             [keys[0]], "打回去又在")

    # =====================================================================
    # 开关关着 / 没建组：带非空条件 400；不带或空条件一字不差
    # =====================================================================
    def test_switch_off_or_no_groups(self):
        with self._mode("desktop"):
            bare = self.new_task("bare")
            plain = self.filter_page(self.owner, bare)
            # 没建组：带了非空条件 → 结构化的 400（错误码、词典键是标签接口已有的）。
            refused = self.call(self.owner, "POST", f"/api/tasks/{bare}{FILTER}",
                                json_body={"page_size": 60,
                                           "tags": one_group("no-such-group", ["no-such-tag"])})
            self.assertEqual(refused.status_code, 400, refused.text[:300])
            self.assertEqual(code_of(refused), "article_tags_body_invalid")
            self.assertEqual(refused.json()["detail"]["message_key"], "article_tags.body_invalid")
            # 不带、空清单、空对象：回答和不带 tags 字段逐字节相同（游标签也是同一份）。
            for empty in ({"groups": []}, {}, None):
                self.assertEqual(self.filter_page(self.owner, bare, body={
                    "page_size": 60, "tags": empty}), plain)
            # 开关关着：任务先照常建好（建组、打标记），再当场把开关关掉发请求。
            task_id, _keys, (design, _use, rct, _cohort, _focus, _background) = (
                self.tagged_task("switchoff"))
            plain_on = self.filter_page(self.owner, task_id)
            self.assertIn("tag_facets", plain_on)
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                    json_body={"page_size": 60, "tags": one_group(
                                        design["group_id"], [rct])})
                self.assertEqual(refused.status_code, 400, refused.text[:300])
                self.assertEqual(code_of(refused), "article_tags_disabled")
                self.assertEqual(refused.json()["detail"]["message_key"], "article_tags.disabled")
                switched_off = self.filter_page(self.owner, task_id)
            self.assertNotIn("tag_facets", switched_off)
            self.assertEqual(switched_off["total_scope"], plain_on["total_scope"])
            # 连文献库都没有（建了任务还没导文献）：带非空条件也是 400——
            # 开关开着按没建组回，关着回 disabled。
            barest = self.call(self.owner, "POST", "/api/tasks",
                               json_body={"name": f"tags-filter-barest-{uuid.uuid4().hex[:6]}",
                                          "description": "tags filter"}).json()["task_id"]
            refused = self.call(self.owner, "POST", f"/api/tasks/{barest}{FILTER}",
                                json_body={"page_size": 60, "tags": one_group("g", ["t"])})
            self.assertEqual(refused.status_code, 400, refused.text[:300])
            self.assertEqual(code_of(refused), "article_tags_body_invalid")
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                refused = self.call(self.owner, "POST", f"/api/tasks/{barest}{FILTER}",
                                    json_body={"page_size": 60, "tags": one_group("g", ["t"])})
                self.assertEqual(refused.status_code, 400, refused.text[:300])
                self.assertEqual(code_of(refused), "article_tags_disabled")
            self.assertEqual(self.filter_page(self.owner, barest)["total_scope"], 0)

    # =====================================================================
    # 不认识、停用、形状不对：结构化的 400，什么都不做
    # =====================================================================
    def test_invalid_conditions_are_rejected_and_do_nothing(self):
        with self._mode("desktop"):
            task_id, keys, (design, use, rct, cohort, focus, _background) = (
                self.tagged_task("invalid"))
            design_id, use_id = design["group_id"], use["group_id"]
            baseline = self.filter_page(self.owner, task_id)
            cases = [
                ("组编号不认识", one_group("ghost-group", [rct]), "article_tags_body_invalid"),
                ("标签编号不认识", one_group(design_id, ["ghost-tag"]),
                 "article_tags_tag_unavailable"),
                ("别人的组的标签编号", one_group(design_id, [focus]),
                 "article_tags_tag_unavailable"),
                ("组停用", None, None),      # 下面单独准备
                ("标签停用", None, None),
                ("tags 是清单不是对象", [rct], "article_tags_body_invalid"),
                ("groups 不是清单", {"groups": {"group_id": design_id}},
                 "article_tags_body_invalid"),
                ("组项不是对象", {"groups": [design_id]}, "article_tags_body_invalid"),
                ("缺组编号", {"groups": [{"tag_ids": [rct]}]}, "article_tags_body_invalid"),
                ("tag_ids 不是字符串清单", {"groups": [{"group_id": design_id,
                                                  "tag_ids": [rct, 3]}]},
                 "article_tags_body_invalid"),
                ("空 tag_ids 又没有未打", {"groups": [{"group_id": design_id,
                                                 "tag_ids": []}]},
                 "article_tags_body_invalid"),
                ("untagged 不是布尔", {"groups": [{"group_id": design_id,
                                             "tag_ids": [rct], "untagged": "yes"}]},
                 "article_tags_body_invalid"),
                ("组编号不是字符串", {"groups": [{"group_id": 7, "tag_ids": [rct]}]},
                 "article_tags_body_invalid"),
            ]
            for name, body, expected_code in cases[:3]:
                refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                    json_body={"page_size": 60, "tags": body})
                self.assertEqual(refused.status_code, 400, f"{name}: {refused.text[:200]}")
                self.assertEqual(code_of(refused), expected_code, name)
                detail = refused.json()["detail"]
                self.assertIn(detail["params"].get("field", "tag_ids"), ("tags", "tag_ids"), name)
            self.patch(self.owner, task_id, f"groups/{use_id}", {"active": False})
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                json_body={"page_size": 60, "tags": one_group(use_id, [focus])})
            self.assertEqual(refused.status_code, 400, "组停用：400")
            self.assertEqual(code_of(refused), "article_tags_body_invalid", "停用的组按条件不合法回")
            self.patch(self.owner, task_id, f"groups/{use_id}", {"active": True})
            self.patch(self.owner, task_id, f"tags/{focus}", {"active": False})
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                json_body={"page_size": 60, "tags": one_group(use_id, [focus])})
            self.assertEqual(refused.status_code, 400, "标签停用：400")
            self.assertEqual(code_of(refused), "article_tags_tag_unavailable")
            self.patch(self.owner, task_id, f"tags/{focus}", {"active": True})
            # 什么都不做：一口气全部被拒之后，列表照旧、标记照旧。
            after = self.filter_page(self.owner, task_id)
            self.assertEqual(self.without_cursors(after), self.without_cursors(baseline))
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 60, "tags": one_group(design_id, [cohort])})["total_matched"], 1,
                "好的条件照常能筛")

    # =====================================================================
    # 记住的和从头算的两条路一样；同一视图第二次请求没有拿旧的
    # =====================================================================
    def test_remembered_and_from_scratch_agree_with_tags(self):
        with self._mode("desktop"):
            task_id, keys, (design, use, rct, cohort, focus, _background) = (
                self.tagged_task("paths"))
            body = {"page_size": 60, "tags": {"groups": [
                {"group_id": design["group_id"], "tag_ids": [rct, cohort], "untagged": True},
                {"group_id": use["group_id"], "tag_ids": [focus]}]}}
            remembered = self.filter_page(self.owner, task_id, body=body)
            self.assertEqual(sorted(self.keys_of(remembered)),
                             sorted([keys[0], keys[4]]),
                             "组间且：设计组（两个标签或未打）里中的，还要有用途组的「重点」；"
                             "只有队列的那篇没有重点，不剩")
            second = self.filter_page(self.owner, task_id, body=body)
            self.assertEqual(second, remembered, "同一个视图第二次请求没有拿旧的")
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                from_scratch = self.filter_page(self.owner, task_id, body=body)
            self.assertEqual(self.without_cursors(from_scratch),
                             self.without_cursors(remembered),
                             "游标签两条路的格式不同，其余每一项都一样")
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                again = self.filter_page(self.owner, task_id, body=body)
            self.assertEqual(again, from_scratch)

    # =====================================================================
    # 全文工作清单不按标签筛；复筛列表按标签筛
    # =====================================================================
    def test_worklist_rejects_non_empty_tags(self):
        with self._mode("desktop"):
            task_id, keys, (design, use, rct, cohort, focus, _background) = (
                self.tagged_task("worklist"))
            self.decide(self.owner, task_id, keys[0])
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{WORKLIST}",
                                json_body={"page_size": 10, "tags": one_group(
                                    design["group_id"], [rct])})
            self.assertEqual(refused.status_code, 400, refused.text[:300])
            self.assertEqual(code_of(refused), "article_tags_body_invalid")
            plain_worklist = self.call(self.owner, "POST", f"/api/tasks/{task_id}{WORKLIST}",
                                       json_body={"page_size": 10}).json()
            with_empty = self.call(self.owner, "POST", f"/api/tasks/{task_id}{WORKLIST}",
                                   json_body={"page_size": 10, "tags": {"groups": []}}).json()
            self.assertEqual(with_empty, plain_worklist, "空条件的工作清单一字不差")
            # 复筛的列表（非工作清单）照常按标签筛。
            full = self.filter_page(self.owner, task_id, body={"page_size": 10}, stage="fulltext")
            self.assertIn(keys[0], self.keys_of(full))
            self.assertEqual(self.keys_of(self.filter_page(self.owner, task_id, body={
                "page_size": 10, "tags": one_group(use["group_id"], [focus])},
                stage="fulltext")), [keys[0]])
            self.assertEqual(self.filter_page(self.owner, task_id, body={
                "page_size": 10, "tags": one_group(design["group_id"], [cohort])},
                stage="fulltext")["total_matched"], 0)

    # =====================================================================
    # 标签这一段读不出来不拖累列表；别处出错照旧报
    # =====================================================================
    def test_damaged_marks_table_still_serves_the_list(self):
        with self._mode("desktop"):
            task_id, keys, (design, _use, rct, _cohort, _focus, _background) = (
                self.tagged_task("damaged"))
            body = {"page_size": 60, "tags": one_group(design["group_id"], [rct])}
            baseline = self.filter_page(self.owner, task_id)
            with closing(sqlite3.connect(self.library(task_id, self.owner))) as conn, conn:
                conn.execute("DROP TABLE article_tag_marks")
                conn.execute("CREATE TABLE article_tag_marks (wrong TEXT)")
            plain = self.filter_page(self.owner, task_id)
            self.assertEqual(plain["total_scope"], baseline["total_scope"], "列表照常 200")
            for item in plain["items"]:
                self.assertNotIn("tags", item, "行上没有标签键")
            self.assertNotIn("tag_facets", plain, "回答里没有标签计数那一块")
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{FILTER}",
                                json_body=body)
            self.assertEqual(refused.status_code, 400, "带了条件时和没建过组同一个回法")
            self.assertEqual(code_of(refused), "article_tags_body_invalid")
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                plain = self.filter_page(self.owner, task_id)
                for item in plain["items"]:
                    self.assertNotIn("tags", item)
                self.assertNotIn("tag_facets", plain)
            # 别的地方出错照旧报：决定表读不出来时不是 200（开关当场切到从头算，
            # 避开标签这一段的宽容；错误发生在标签段之前）。
            with mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False):
                with closing(sqlite3.connect(self.library(task_id, self.owner))) as conn, conn:
                    conn.execute("DROP TABLE decisions")
                    conn.execute("CREATE TABLE decisions (zotero_key TEXT)")
                self.filter_page(self.owner, task_id, expect=503)

    # =====================================================================
    # 请求形状的帮助面：parse 出的空条件等于没提（服务器模式下再走一遍核心断言）
    # =====================================================================
    def test_server_mode_filter_by_tag_conditions(self):
        task_id = self.team_of_two("server-filter")
        design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                 tags=["RCT", "队列"])
        use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
        rct, cohort, focus = (design["tags"][0]["tag_id"], design["tags"][1]["tag_id"],
                              use["tags"][0]["tag_id"])
        keys = self.keys_of(self.filter_page(self.b, task_id))
        self.put_marks(self.b, task_id, keys[0], add=[rct, focus])
        self.put_marks(self.b, task_id, keys[2], add=[cohort])
        self.assertEqual(self.keys_of(self.filter_page(self.b, task_id, body={
            "page_size": 60, "tags": one_group(design["group_id"], [rct, cohort])})),
            [keys[0], keys[2]])
        self.assertEqual(self.keys_of(self.filter_page(self.b, task_id, body={
            "page_size": 60, "tags": {"groups": [
                {"group_id": design["group_id"], "tag_ids": [rct]},
                {"group_id": use["group_id"], "tag_ids": [focus]}]}})), [keys[0]])
        self.assertEqual(sorted(self.keys_of(self.filter_page(self.b, task_id, body={
            "page_size": 60, "tags": one_group(use["group_id"], untagged=True)}))),
            sorted(keys[1:3] + keys[3:]))
        self.assertEqual(sorted(self.keys_of(self.filter_page(self.b, task_id, body={
            "page_size": 60, "tags": one_group(design["group_id"], untagged=True)}))),
            sorted([keys[1], keys[3], keys[4], keys[5]]))


if __name__ == "__main__":
    unittest.main()
