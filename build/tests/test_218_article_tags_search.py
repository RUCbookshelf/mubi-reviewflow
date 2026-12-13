# -*- coding: utf-8 -*-
"""阅读页的搜索框能搜到标签名：``text`` 的命中是「字段或标签名」（真实接口）。

钉住的事实：

- ``POST /api/tasks/{task_id}/work-queue/{stage}/filter`` 的 ``text`` 现在是
  「题名/作者/期刊/年份/类型/DOI/来源里含这段文字，**或者**这篇文献打着某个
  名字里含这段文字的标签」——两件事是「或」，且与筛选条件、标签条件仍取「且」；
- 只比标签的显示名，不比组的名字；``contains`` / ``omits``（positive /
  negative）不变，还是只比文献的字段；
- 大小写、全角半角跟现有搜索对字段的那款规范化走（NFKC + 空白 + casefold），
  标签名的规范化就是标签后端建 ``normalized_name`` 的同一款；
- 可见性和列表行上的标签同一条规则：搜索的是调用方本人的标记，别人的标签
  搜不到（标记没有阶段维度，两个阶段的行贴的就是同一份本人的标记）；
- 已停用的标签：打在身上的标记仍然搜得到（行上也还显示着，只是灰的）；
- 按版本记住的和每次从头算的两条做法：带标签名的搜索结果一致；打上标签 /
  去掉标签之后两条路都跟着变（记住的那份照规则 7 换新，标签名的命中不额外
  作废它）；
- 没有标签组的任务、开关关着：回答和改动前逐字相同（与起点代码的同一请求
  逐字节比对，见 ``StartCodeParity``），并且不多发一条查标签的 SQL（语句计
  数钉住）。
"""
from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_article_tags_search_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Tags-Search-2026"

#: 标签名的词与题名的词故意不重叠，「或」的两边分得开。
TAG_WORDS = {"marked": "Tideline", "spare": "Driftwood", "third": "Lantern"}
GROUP_NAME = "Zeppelinology"

_TITLES = ("Search probe study of glass sponges", "Search probe trial of tidal marshes",
           "Search probe survey of night buses", "Search probe review of moss walls",
           "Search probe cohort of rooftop gardens", "Search probe analysis of harbor sounds",
           "Search probe census of lighthouse keepers", "Search probe pilot of rain barrels")


def ris(count: int) -> bytes:
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SP{index:03d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Author, Probed", f"PY  - 202{index % 10}",
                  f"JO  - Journal of Search Probes {index % 3}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ArticleTagsSearchTests(unittest.TestCase):
    """共用架子；用例都在子类里，好让两批用户名不撞车。"""
    maxDiff = None
    prefix = "search"

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b = (Actor(auth_mod.create_user(f"{cls.prefix}-{name}", PASSWORD))
                            for name in ("owner", "peer"))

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

    def remembered_off(self):
        return mock.patch.object(runtime_switches, "LIST_PROJECTION_REMEMBERED", False)

    def tags_off(self):
        return mock.patch.object(runtime_switches, "ARTICLE_TAGS", False)

    # -- 页面上的动作 ----------------------------------------------------------
    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def new_task(self, label, records=8) -> str:
        name = f"tags-search-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "tags search"})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        imported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/import",
                             files={"file": (name + ".ris", ris(records), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        return task_id

    def make_group(self, who, task_id, name, tags=(), selection="multiple"):
        response = self.call(who, "POST", f"/api/tasks/{task_id}/article-tags/groups",
                             json_body={"name": name, "selection": selection,
                                        "tags": list(tags)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["group"]

    def disable_tag(self, who, task_id, tag_id):
        response = self.call(who, "PATCH", f"/api/tasks/{task_id}/article-tags/tags/{tag_id}",
                             json_body={"active": False})
        self.assertEqual(response.status_code, 200, response.text)

    def put_marks(self, who, task_id, key, add=(), remove=(), stage="screen"):
        response = self.call(who, "PUT", f"/api/tasks/{task_id}/article-tags/marks/{key}",
                             json_body={"add": list(add), "remove": list(remove),
                                        "stage": stage})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def decide_include(self, who, task_id, key):
        policy = self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings").json()["version"]
        saved = self.call(who, "POST", f"/api/tasks/{task_id}/decisions",
                          json_body={"zotero_key": key, "decision": "include",
                                     "reason": "", "expected_policy_version": policy})
        self.assertEqual(saved.status_code, 200, saved.text)

    def search(self, who, task_id, text, *, stage="screen", body_extra=None, expect=200):
        extra = dict(body_extra or {})
        query = {"text": text}
        for term_key in ("positive", "negative"):
            if term_key in extra:
                query[term_key] = extra.pop(term_key)
        body = {"page_size": 60, "query": query}
        body.update(extra)
        response = self.call(who, "POST",
                             f"/api/tasks/{task_id}/work-queue/{stage}/filter", json_body=body)
        self.assertEqual(response.status_code, expect, response.text[:300])
        return response if expect != 200 else response.json()

    def keys_of(self, page):
        return [item["key"] for item in page["items"]]

    def without_cursors(self, page: dict) -> dict:
        """游标签的签名里带着任务编号，两条做法（和两棵树）之间本来就是各一份。"""
        return {k: v for k, v in page.items() if k not in ("previous_cursor", "next_cursor")}

    def both_paths(self, who, task_id, text, *, stage="screen", body_extra=None):
        """同一请求在两条做法上各跑一遍：记住的（默认）和从头算的（开关临时关）。"""
        remembered = self.search(who, task_id, text, stage=stage, body_extra=body_extra)
        with self.remembered_off():
            fresh = self.search(who, task_id, text, stage=stage, body_extra=body_extra)
        self.assertEqual(self.without_cursors(fresh), self.without_cursors(remembered),
                         "两条做法的回答（除游标签格式）逐项一致")
        return remembered

    def tagged_task(self, label, records=8):
        """个人任务：一个组（Zeppelinology）三个标签；keys[0] 打 Tideline、keys[2] 打
        Driftwood。题名的词（sponges/marshes/buses…）和标签名的词故意不重叠。"""
        task_id = self.new_task(label, records=records)
        group = self.make_group(self.owner, task_id, GROUP_NAME, tags=list(TAG_WORDS.values()))
        ids = {word: tag["tag_id"] for tag, word in zip(group["tags"], TAG_WORDS.keys())}
        keys = self.keys_of(self.search(self.owner, task_id, ""))
        self.assertEqual(len(keys), records, "播种的文献都在")
        self.put_marks(self.owner, task_id, keys[0], add=[ids["marked"]])
        self.put_marks(self.owner, task_id, keys[2], add=[ids["spare"]])
        return task_id, keys, group, ids


class SearchBasics(ArticleTagsSearchTests):
    """个人任务（桌面模式）上的搜索语义。"""
    prefix = "tagssearch-basic"

    # 1. 按标签名搜得到打了这个标签的文献；两条做法一致；大小写全半角照旧
    def test_search_by_tag_name_finds_marked_articles_on_both_paths(self):
        with self._mode("desktop"):
            task_id, keys, _group, ids = self.tagged_task("basic")
            for word, expected in ((TAG_WORDS["marked"], [keys[0]]),
                                   (TAG_WORDS["spare"], [keys[2]])):
                page = self.both_paths(self.owner, task_id, word)
                self.assertEqual(self.keys_of(page), expected,
                                 "只有打着这个名字的文献搜得到")
            # 大小写、全角半角：跟现有搜索对字段的那款规范化走。
            self.assertEqual(self.keys_of(self.search(
                self.owner, task_id, TAG_WORDS["marked"].lower())), [keys[0]])
            wide = "".join(chr(ord(ch) - ord("A") + ord("Ａ"))
                           for ch in TAG_WORDS["marked"].upper())
            self.assertEqual(self.keys_of(self.search(self.owner, task_id, wide)), [keys[0]])

    # 2. 题名含这段文字的文献和标签名含这段文字的文献并集
    def test_search_union_of_title_and_tag_name(self):
        with self._mode("desktop"):
            task_id, keys, _group, _ids = self.tagged_task("union")
            marsh = self.make_group(self.owner, task_id, "Marshwords", tags=["Marshes"])
            self.put_marks(self.owner, task_id, keys[5],
                           add=[marsh["tags"][0]["tag_id"]])
            page = self.both_paths(self.owner, task_id, "marshes")
            self.assertEqual(sorted(self.keys_of(page)), sorted([keys[1], keys[5]]),
                             "题名含 marshes 的和打了名字含 marshes 的标签的，两篇都搜得到"
                             "（两条做法一致）")
            # 只命中一边的词照旧；两边都不含的一个不剩。
            self.assertEqual(self.keys_of(self.search(self.owner, task_id, TAG_WORDS["marked"])),
                             [keys[0]])
            self.assertEqual(self.keys_of(self.search(self.owner, task_id, "sponges")), [keys[0]])
            self.assertEqual(self.search(self.owner, task_id, "nothingxyz")["total_matched"], 0)

    # 4. 已停用的标签：标记仍然搜得到（两条做法；行上也还显示着，只是灰的）
    def test_disabled_tag_marks_still_searchable(self):
        with self._mode("desktop"):
            task_id, keys, _group, ids = self.tagged_task("disabled")
            page = self.both_paths(self.owner, task_id, TAG_WORDS["marked"])
            self.assertEqual(self.keys_of(page), [keys[0]])
            self.disable_tag(self.owner, task_id, ids["marked"])
            page = self.both_paths(self.owner, task_id, TAG_WORDS["marked"])
            self.assertEqual(self.keys_of(page), [keys[0]], "停用的标签，打着的仍搜得到")
            rows = self.search(self.owner, task_id, "")["items"]
            shown = [item for item in rows if item["key"] == keys[0]]
            self.assertTrue(shown and any(
                tag["name"] == TAG_WORDS["marked"] and not tag["active"]
                for tag in shown[0].get("tags") or []), "行上还显示着（灰的）")

    # 5./6. 没有标签组、开关关着：不多发一条查标签的 SQL
    def test_no_extra_sql_when_there_is_no_tag_side(self):
        from coscreen import review_workflow as wf
        plain = self.new_task("plain")
        tagged, _keys, _group, _ids = self.tagged_task("withgroups")
        original_connect = wf.connect
        statements: list[str] = []

        def counting_connect(path, *args, **kwargs):
            conn = original_connect(path, *args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        def count_for(task_id, text):
            statements.clear()
            with mock.patch.object(wf, "connect", counting_connect):
                self.search(self.owner, task_id, text)
            return len(statements)

        with self._mode("desktop"):
            # 没建组的任务：搜一个词、搜另一个词、不搜——语句数一样。
            self.search(self.owner, plain, "warmup")
            counts = [count_for(plain, word) for word in ("sponges", "marshes", "")]
            self.assertEqual(len(set(counts)), 1, f"没建组时语句数不增：{counts}")
            # 没建组、记住的关掉（从头算的路）：一样。
            with self.remembered_off():
                self.search(self.owner, plain, "warmup")
                counts = [count_for(plain, word) for word in ("sponges", "marshes", "")]
                self.assertEqual(len(set(counts)), 1, f"从头算的路语句数也不增：{counts}")
            # 建了组、开关关着：标签这一段整个不在，语句数不增。
            with self.tags_off():
                self.search(self.owner, tagged, "warmup")
                counts = [count_for(tagged, word) for word in (TAG_WORDS["marked"], "sponges", "")]
                self.assertEqual(len(set(counts)), 1, f"开关关着语句数不增：{counts}")
            # 建了组、开着：搜索加的这一步不读库（定义和标记份里已有），语句数照样不增。
            self.search(self.owner, tagged, "warmup")
            counts = [count_for(tagged, word) for word in (TAG_WORDS["marked"], "sponges", "")]
            self.assertEqual(len(set(counts)), 1, f"建了组语句数也不增：{counts}")

    # 7. contains / omits 不比标签名
    def test_contains_and_omits_stay_field_only(self):
        with self._mode("desktop"):
            task_id, keys, _group, ids = self.tagged_task("union2")
            marsh = self.make_group(self.owner, task_id, "Marshwords", tags=["Marshes"])
            self.put_marks(self.owner, task_id, keys[5],
                           add=[marsh["tags"][0]["tag_id"]])
            # keys[1] 的题名里有 marshes，也打上 Tideline：它是「标签命中 + positive
            # 合」的那篇；keys[0] 标签命中但题名里没有 marshes——positive 把它排掉。
            self.put_marks(self.owner, task_id, keys[1], add=[ids["marked"]])
            page = self.search(self.owner, task_id, "",
                               body_extra={"positive": [TAG_WORDS["marked"]]})
            self.assertEqual(self.keys_of(page), [], "positive 只比字段：tag-only 的不进来")
            page = self.both_paths(self.owner, task_id, TAG_WORDS["marked"],
                                   body_extra={"positive": ["marshes"]})
            self.assertEqual(self.keys_of(page), [keys[1]],
                             "标签命中还要过 positive：只有题名含 marshes 的那篇留下")
            page = self.both_paths(self.owner, task_id, TAG_WORDS["marked"],
                                   body_extra={"negative": ["sponges"]})
            self.assertEqual(self.keys_of(page), [keys[1]],
                             "negative 命中 keys[0] 的题名 → 它被排掉；keys[1] 照旧")
            page = self.search(self.owner, task_id, TAG_WORDS["marked"],
                               body_extra={"positive": ["sponges"]})
            self.assertEqual(self.keys_of(page), [keys[0]],
                             "text 的「或」里有标签名；positive 仍要字段里有")

    # 8. text 和筛选条件、标签条件是「且」
    def test_text_ands_with_filters_and_tag_conditions(self):
        with self._mode("desktop"):
            task_id, keys, group, ids = self.tagged_task("anded")
            self.decide_include(self.owner, task_id, keys[0])
            page = self.search(self.owner, task_id, TAG_WORDS["marked"],
                               body_extra={"filters": {"status": ["pending"]}})
            self.assertNotIn(keys[0], self.keys_of(page), "筛选条件把已判定的排掉")
            page = self.search(self.owner, task_id, TAG_WORDS["marked"], body_extra={
                "tags": {"groups": [{"group_id": group["group_id"],
                                     "tag_ids": [ids["spare"]]}]}})
            self.assertEqual(self.keys_of(page), [], "text 命中但标签条件不合 → 不剩")
            page = self.search(self.owner, task_id, TAG_WORDS["marked"], body_extra={
                "tags": {"groups": [{"group_id": group["group_id"],
                                     "tag_ids": [ids["marked"]]}]}})
            self.assertEqual(self.keys_of(page), [keys[0]], "text 命中且标签条件也合 → 剩下")

    # 9. 组的名字不算
    def test_group_name_is_not_searched(self):
        with self._mode("desktop"):
            task_id, keys, _group, _ids = self.tagged_task("groupname")
            self.assertEqual(self.search(self.owner, task_id, GROUP_NAME)["total_matched"], 0,
                             "组的名字不参与搜索")
            self.assertEqual(self.search(self.owner, task_id, "zeppelin")["total_matched"], 0)
            self.assertEqual(self.keys_of(self.search(self.owner, task_id, TAG_WORDS["spare"])),
                             [keys[2]], "标签自己的名字照旧搜得到")

    # 10. 打上 / 去掉：两条路都跟着变
    def test_mark_and_unmark_flip_the_search_on_both_paths(self):
        with self._mode("desktop"):
            task_id, keys, _group, ids = self.tagged_task("flip")
            word = TAG_WORDS["third"]
            self.assertEqual(self.keys_of(self.both_paths(self.owner, task_id, word)), [],
                             "还没打：搜不到")
            self.put_marks(self.owner, task_id, keys[6], add=[ids["third"]])
            self.assertEqual(self.keys_of(self.both_paths(self.owner, task_id, word)), [keys[6]],
                             "打上：两条路都搜得到（记住的那份照规则 7 换新）")
            self.put_marks(self.owner, task_id, keys[6], remove=[ids["third"]])
            self.assertEqual(self.keys_of(self.both_paths(self.owner, task_id, word)), [],
                             "去掉：两条路都搜不到")


class TeamAndStartCode(ArticleTagsSearchTests):
    """团队模式（服务器）的可见性 + 与起点代码的逐字节比对。"""
    prefix = "tagssearch-team"

    # 3./11. 可见性和列表行同一条规则：本人的标记、别人的搜不到
    def test_visibility_follows_the_list_rows_rule(self):
        task_id = self.new_task("visible")
        self.assertEqual(self.call(self.owner, "GET", "/api/tasks",
                                   params={"include_archived": "true"}).status_code, 200)
        self.assertEqual(self.call(self.owner, "GET",
                                   f"/api/tasks/{task_id}/team-progress").status_code, 200)
        invited = self.call(self.owner, "POST", f"/api/tasks/{task_id}/collaboration/invite",
                            json_body={"username": self.b.username, "role": "coder"})
        self.assertEqual(invited.status_code, 201, invited.text)
        role = self.call(self.owner, "PUT",
                         f"/api/tasks/{task_id}/collaboration/business-role/{self.b.user_id}",
                         json_body={"business_role": "coder"})
        self.assertEqual(role.status_code, 200, role.text)
        role_owner = self.call(self.owner, "PUT",
                               f"/api/tasks/{task_id}/collaboration/business-role/{self.owner.user_id}",
                               json_body={"business_role": "coder"})
        self.assertEqual(role_owner.status_code, 200, role_owner.text)
        self.assertEqual(self.call(self.b, "GET",
                                   f"/api/tasks/{task_id}/team-progress").status_code, 200)
        group = self.make_group(self.owner, task_id, GROUP_NAME, tags=list(TAG_WORDS.values()))
        ids = {word: tag["tag_id"] for tag, word in zip(group["tags"], TAG_WORDS.keys())}
        keys = self.keys_of(self.search(self.b, task_id, ""))
        self.put_marks(self.b, task_id, keys[4], add=[ids["third"]])
        # 负责人在两个阶段都搜不到 b 的标签：标记跟着人走（和行上一样，行上只有
        # 本人自己的标记）。
        for stage in ("screen", "fulltext"):
            self.assertEqual(self.keys_of(self.search(self.owner, task_id,
                                                      TAG_WORDS["third"], stage=stage)), [],
                             "别人的标签搜不到（" + stage + "）")
        # b 自己搜得到。复筛的范围只含初筛达成一致的文献：两位筛选员都纳入，
        # 复筛列表里才有它——标记还是各自本人的那份。
        self.decide_include(self.b, task_id, keys[4])
        self.assertEqual(self.keys_of(self.search(self.b, task_id, TAG_WORDS["third"])),
                         [keys[4]])
        self.decide_include(self.owner, task_id, keys[4])
        self.assertEqual(self.keys_of(self.search(self.b, task_id, TAG_WORDS["third"],
                                                  stage="fulltext")), [keys[4]],
                         "初筛一致进了复筛：b 的标签在复筛的搜索里照旧搜得到（自己的标记）")
        self.assertEqual(self.keys_of(self.search(self.owner, task_id, TAG_WORDS["third"],
                                                  stage="fulltext")), [],
                         "复筛里负责人照样搜不到 b 的标签")
        rows = self.search(self.b, task_id, "")["items"]
        carried = [item["key"] for item in rows if item.get("tags")]
        self.assertEqual(carried, [keys[4]], "行上贴的标记就是搜索能搜到的那一份")

    def test_no_groups_matches_the_start_code(self):
        startcode = os.environ.get("TAGSSEARCH_STARTCODE")
        if not startcode:
            self.skipTest("TAGSSEARCH_STARTCODE 未给：起点比对由证据脚本单独跑")
        evidence = Path(os.environ.get("TAGSSEARCH_EVIDENCE", tempfile.gettempdir()))
        evidence.mkdir(parents=True, exist_ok=True)
        runner = evidence / "startcode_probe.py"
        runner.write_text(_PROBE_SOURCE, encoding="utf-8")
        outputs = {}
        for label, tree in (("new", str(Path(__file__).resolve().parents[2])),
                            ("old", startcode)):
            out = evidence / f"probe-{label}.json"
            done = subprocess.run([sys.executable, str(runner), tree, str(out)],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=600)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            outputs[label] = out.read_bytes()
        self.assertEqual(outputs["new"], outputs["old"],
                         "没有标签组的搜索回答和起点逐字节相同（游标签除外）")


_PROBE_SOURCE = '''
import json, os, sys, uuid, tempfile
tree, out = sys.argv[1], sys.argv[2]
fixture = tempfile.mkdtemp(prefix="rf_tags_search_probe_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture
os.environ["REVIEWFLOW_MODE"] = "server"
sys.path.insert(0, tree)
from fastapi.testclient import TestClient
from custom_backend import auth as auth_mod
from custom_backend.main import app, DATA_DIR
client = TestClient(app)
client.__enter__()
user = auth_mod.create_user("tags-search-probe", "Tags-Search-2026")
headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
made = client.post("/api/tasks", json={"name": "tags-search-probe", "description": "probe"},
                   headers=headers).json()
task_id = made["task_id"]
ris = ("TY  - JOUR\\nID  - SP001\\nTI  - Search probe study of glass sponges\\n"
       "AU  - Author, Probed\\nPY  - 2024\\nJO  - Journal of Search Probes\\nER  - \\n")
client.post(f"/api/tasks/{task_id}/import", files={"file": ("probe.ris", ris.encode(), "text/plain")},
            headers={**headers, "X-Request-ID": str(uuid.uuid4())})
page = client.post(f"/api/tasks/{task_id}/work-queue/screen/filter",
                   json={"page_size": 60, "text": "sponges"}, headers=headers).json()
for key in ("previous_cursor", "next_cursor"):
    page.pop(key, None)
with open(out, "wb") as handle:
    handle.write(json.dumps(page, ensure_ascii=False, sort_keys=True).encode("utf-8"))
client.__exit__(None, None, None)
'''


if __name__ == "__main__":
    unittest.main()
