# -*- coding: utf-8 -*-
"""文献标签的后端核心：标签组和标签的定义，和每条文献本人的标签。

个人任务在默认（桌面）模式下走一遍，团队任务在服务器模式下走一遍，全部走真实接口
（建账号除外），每个场景断言接口的回法和库里的事实。另外钉住：

- 建组、改组、排序、加标签、改名、排序；自由选择；上限（第 21 个组、第 31 个标签被拒）；
  空名字、重复名字、非法导出名；
- 停用：停用后不能新打、已有的标记还在、导出名这类定义不变、恢复后又能打；
- 打 / 去标签；旧单选组保留已有标记；一次读多条；停用的 / 别的任务的 / 不存在的标签被拒且什么都不改；
- 权限：个人任务里别的账号动不了；团队任务里成员能打标签、改组是 403；负责人能改组；
- 互不可见：两个成员各打各的，任何读法都读不到对方的；负责人也读不到成员的；
- 守卫：流程暂停、只读、这条文献不属于这个任务时，打标签被拒，原因和保存决定被拒时一致；
- 打标签不碰决定表；纳入 / 排除照常；老的 ``decisions.tags`` 列一个字节没变；
- 轨迹：打、去各一条，内容对；录制关着时不记；
- 任务包：导出再导入，组和标签都在；删任务后表随库消失；
- 开关关掉：接口回「不可用」、不建表、已有数据不动。

直接读 SQLite 只用来从合成任务里取证（决定表、标签表、轨迹事件），从不写。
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

fixture = tempfile.TemporaryDirectory(prefix="rf_article_tags_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Article-Tags-2026"
ROOT = "/article-tags"

_TITLES = (
    "Telerehabilitation after knee replacement improves mobility",
    "Does coffee consumption protect against liver fibrosis?",
    "A pragmatic trial of text-message reminders for hypertension",
    "Yoga for chronic low back pain in office workers",
    "Urban green space and childhood asthma exacerbations",
    "Metformin in non-diabetic adults with fatty liver disease",
    "Peer support for first-episode psychosis: a cohort analysis",
    "Surgical versus conservative care for rotator cuff tears",
)
_JOURNALS = ("Journal of Rehabilitation", "Liver International", "Hypertension Reports",
             "Musculoskeletal Care", "Paediatric Pulmonology", "Endocrine Practice")


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献（题目太像会被当成题录重复候选扣下，和这里无关）。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SR{index:02d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Settled, Author", f"PY  - 202{index % 10}",
                  f"JO  - {_JOURNALS[(index - 1) % len(_JOURNALS)]}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def read_only(path: Path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def rows_of(path: Path, table: str) -> list[tuple]:
    """只读取证：一张表的全部行（整行，含时间戳）。文件或表不存在当作没有。"""
    if not path.is_file():
        return []
    try:
        with read_only(path) as conn:
            return [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
    except sqlite3.Error:
        return []


def tables_of(path: Path) -> set:
    if not path.is_file():
        return set()
    with read_only(path) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def code_of(response) -> object:
    """拒绝的原因：保存决定那边叫 ``code``，带开关的功能这边叫 ``error_code``
    （FastAPI 把它们包在 ``detail`` 里）。"""
    body = response.json()
    if isinstance(body, dict) and isinstance(body.get("detail"), dict):
        body = body["detail"]
    return body.get("code", body.get("error_code")) if isinstance(body, dict) else body


def undone_body(saved) -> dict:
    """把一次改动的回执变成「撤销刚才的修改」的请求体。"""
    undo = saved["undo"]
    return {"add": undo["add"], "remove": undo["remove"], "stage": undo["stage"]}


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ArticleTagTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.judge, cls.outsider = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("tagowner", "tagmemberb", "tagmemberc", "tagjudge", "tagoutsider"))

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

    # -- 页面上的动作，一个方法一个 ------------------------------------------
    def call(self, who, method, path, *, json_body=None, files=None, params=None):
        headers = {}
        if who is not None:
            headers["Authorization"] = "Bearer " + who.token
        if method.upper() != "GET":
            headers["X-Request-ID"] = str(uuid.uuid4())
        return self.client.request(method, path, json=json_body, files=files,
                                   params=params, headers=headers)

    def new_task(self, label, records=6) -> str:
        name = f"tags-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "article tags"})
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

    def team_of_three(self, label) -> str:
        """负责人加两位筛选员，三个人都筛。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="coder")
        self.invite(task_id, self.c)
        return task_id

    def queue(self, who, task_id, stage="screen") -> dict:
        opened = self.call(who, "GET", f"/api/tasks/{task_id}/workflow-settings")
        self.assertEqual(opened.status_code, 200, opened.text)
        response = self.call(who, "GET", f"/api/tasks/{task_id}/work-queue/{stage}",
                             params={"order": "import"})
        self.assertEqual(response.status_code, 200, (who.username, stage, response.text[:300]))
        body = response.json()
        return {"policy_version": body["policy_version"],
                "items": {item["key"]: item for item in body["queue"]}}

    def keys(self, who, task_id, count=4, stage="screen") -> list:
        return list(self.queue(who, task_id, stage)["items"])[:count]

    def decide(self, who, task_id, key, decision="include", policy=None, **extra):
        if policy is None:
            policy = self.queue(self.owner, task_id)["policy_version"]
        return self.call(who, "POST", f"/api/tasks/{task_id}/decisions",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": "Not relevant" if decision == "exclude" else "",
                                    "expected_policy_version": policy, **extra})

    def policy_version(self, task_id) -> int:
        """流程设置的当前版本（保存决定要带上它；改一次流程设置就变一次）。"""
        response = self.call(self.owner, "GET", f"/api/tasks/{task_id}/workflow-settings")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["version"]

    def paused_settings(self, task_id, mode):
        current = self.call(self.owner, "GET", f"/api/tasks/{task_id}/workflow-settings").json()
        stages = {name: {"mode": mode, "source_ids": []} for name in current["stages"]}
        response = self.call(self.owner, "PUT", f"/api/tasks/{task_id}/workflow-settings",
                             json_body={"expected_version": current["version"], "stages": stages,
                                        "evidence_required_field_ids": []})
        self.assertEqual(response.status_code, 200, response.text)

    # -- 标签接口 -------------------------------------------------------------
    def definitions(self, who, task_id, expect=200, **params):
        response = self.call(who, "GET", f"/api/tasks/{task_id}{ROOT}/definitions",
                             params=params or None)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    def make_group(self, who, task_id, name, selection="multiple", tags=(), export_name=None,
                   expect=201):
        response = self.call(who, "POST", f"/api/tasks/{task_id}{ROOT}/groups",
                             json_body={"name": name, "selection": selection,
                                        "export_name": export_name, "tags": list(tags)})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()["group"] if expect == 201 else response

    def make_tag(self, who, task_id, group_id, name, expect=201):
        response = self.call(who, "POST",
                             f"/api/tasks/{task_id}{ROOT}/groups/{group_id}/tags",
                             json_body={"name": name})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()["tag"] if expect == 201 else response

    def patch(self, who, task_id, path, body, expect=200):
        response = self.call(who, "PATCH", f"/api/tasks/{task_id}{ROOT}/{path}", json_body=body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    def reorder(self, who, task_id, path, ids_field, ids, expect=200):
        response = self.call(who, "POST", f"/api/tasks/{task_id}{ROOT}/{path}",
                             json_body={ids_field: ids})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    def put_marks(self, who, task_id, key, add=(), remove=(), stage=None, expect=200):
        body = {"add": list(add), "remove": list(remove)}
        if stage is not None:
            body["stage"] = stage
        response = self.call(who, "PUT", f"/api/tasks/{task_id}{ROOT}/marks/{key}", json_body=body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    def marks(self, who, task_id, key, expect=200, **params):
        response = self.call(who, "GET", f"/api/tasks/{task_id}{ROOT}/marks/{key}",
                             params=params or None)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    def lookup(self, who, task_id, keys, expect=200, **extra):
        response = self.call(who, "POST", f"/api/tasks/{task_id}{ROOT}/marks/keyed",
                             json_body={"zotero_keys": list(keys), **extra})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    @staticmethod
    def marked(marks_json) -> list:
        return sorted(tag["tag_id"] for tag in marks_json["tags"])

    @staticmethod
    def lookup_ids(payload, key) -> list:
        return sorted(tag["tag_id"] for tag in payload["marks"][key])

    # -- 取证（只读） ---------------------------------------------------------
    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def library(self, task_id, who) -> Path:
        return self.task_dir(task_id) / f"{tasks_mod.slugify_screener(who.username)}.db"

    def tag_events(self, task_id, who) -> list[tuple]:
        path = self.library(task_id, who)
        if not path.is_file() or "trace_events" not in tables_of(path):
            return []
        with read_only(path) as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT actor_id,stage,action,subject_id,before_json,after_json "
                "FROM trace_events WHERE action LIKE 'article_tag_%' ORDER BY sequence")]

    @contextmanager
    def corrupt_task_json(self, task_id):
        """真实的只读（降级）状态：task.json 损坏；finally 逐字节恢复。"""
        task_json = self.task_dir(task_id) / "task.json"
        original = task_json.read_bytes()
        task_json.write_bytes(b'{"tags-corrupt": not-json')
        try:
            yield
        finally:
            task_json.write_bytes(original)

    def assert_same_refusal(self, refused, decision, label):
        self.assertEqual((refused.status_code, code_of(refused)),
                         (decision.status_code, code_of(decision)),
                         (label, refused.text[:300], decision.text[:300]))

    # =====================================================================
    # 个人任务（默认模式）
    # =====================================================================
    def test_personal_owner_builds_groups_and_tags_and_orders_them(self):
        with self._mode("desktop"):
            task_id = self.new_task("build")
            design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                     tags=["RCT", "队列"], export_name="design")
            self.assertEqual(design["selection"], "multiple")
            self.assertEqual(design["export_name"], "design")
            self.assertEqual([tag["name"] for tag in design["tags"]], ["RCT", "队列"])
            use = self.make_group(self.owner, task_id, "用途 用处", tags=["重点"])
            self.assertEqual(use["selection"], "multiple")
            self.assertEqual(use["export_name"], "用途_用处", "没给导出名就用显示名")
            rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
            review = self.make_tag(self.owner, task_id, design["group_id"], "综述")["tag_id"]
            self.assertEqual(len(self.definitions(self.owner, task_id)["groups"][0]["tags"]), 3)

            renamed = self.patch(self.owner, task_id, f"groups/{design['group_id']}",
                                 {"name": "设计类型", "selection": "multiple",
                                  "export_name": "study_design"})["group"]
            self.assertEqual((renamed["name"], renamed["selection"], renamed["export_name"]),
                             ("设计类型", "multiple", "study_design"))
            self.assertEqual(len(renamed["tags"]), 3, "改组不动组里的标签")
            renamed_tag = self.patch(self.owner, task_id, f"tags/{cohort}",
                                     {"name": "  队列  研究 "})["tag"]
            self.assertEqual(renamed_tag["name"], "队列 研究")
            self.assertEqual(renamed_tag["group_id"], design["group_id"])

            ordered = self.reorder(self.owner, task_id,
                                   f"groups/{design['group_id']}/tags/reorder",
                                   "tag_ids", [review, cohort, rct])["group"]
            self.assertEqual([tag["tag_id"] for tag in ordered["tags"]], [review, cohort, rct])
            groups = self.reorder(self.owner, task_id, "groups/reorder", "group_ids",
                                  [use["group_id"], design["group_id"]])["groups"]
            self.assertEqual([group["group_id"] for group in groups],
                             [use["group_id"], design["group_id"]])
            listed = self.definitions(self.owner, task_id)
            self.assertTrue(listed["can_manage"])
            self.assertEqual([group["name"] for group in listed["groups"]], ["用途 用处", "设计类型"])
            self.assertEqual([group["export_name"] for group in listed["groups"]],
                             ["用途_用处", "study_design"])
            self.assertEqual([tag["tag_id"] for tag in listed["groups"][1]["tags"]],
                             [review, cohort, rct])
            # 排序不是现有条目的排列、改不存在的组、请求里带了不认识的字段：拒绝。
            self.reorder(self.owner, task_id, "groups/reorder", "group_ids",
                         [use["group_id"]], expect=400)
            self.patch(self.owner, task_id, "groups/no-such-group", {"name": "x"}, expect=404)
            self.patch(self.owner, task_id, f"tags/{rct}", {"nope": 1}, expect=400)
            self.patch(self.owner, task_id, f"tags/{rct}", {}, expect=400)

    def test_invalid_tag_definitions_leave_groups_and_tags_unchanged(self):
        for mode in ("desktop", "server"):
            with self._mode(mode):
                task_id = self.new_task("definitions")
                base = f"/api/tasks/{task_id}{ROOT}"
                limit = "字" * 2000
                created = self.call(self.owner, "POST", base + "/groups", json_body={
                    "name": "设计", "tags": ["对照", "观察"], "definitions": [limit, "  示例  "]})
                self.assertEqual(created.status_code, 201, created.text)
                before = self.definitions(self.owner, task_id, include_inactive=True)
                group = before["groups"][0]
                self.assertEqual([tag["definition"] for tag in group["tags"]], [limit, "示例"])
                add = f"/groups/{group['group_id']}/tags"
                edit = f"/tags/{group['tags'][0]['tag_id']}"
                for method, path, body in (
                    ("POST", "/groups", {"name": "来源", "tags": ["甲", "乙"],
                                         "definitions": ["有效", limit + "字"]}),
                    ("POST", add, {"name": "其他", "definition": 42}),
                    ("PATCH", edit, {"name": "已改名", "active": False, "definition": None}),
                ):
                    with self.subTest(mode=mode, method=method, path=path):
                        rejected = self.call(self.owner, method, base + path, json_body=body)
                        self.assertEqual(rejected.status_code, 400, rejected.text)
                        self.assertEqual(code_of(rejected), "article_tags_body_invalid")
                        detail = rejected.json().get("detail", rejected.json())
                        self.assertEqual(detail["message_key"], "article_tags.body_invalid")
                        self.assertEqual(self.definitions(self.owner, task_id, include_inactive=True), before)

                cleared = self.call(self.owner, "PATCH", base + edit, json_body={"definition": "  "})
                self.assertEqual(cleared.status_code, 200, cleared.text)
                tags = self.definitions(self.owner, task_id)["groups"][0]["tags"]
                self.assertNotIn("definition", tags[0])
                self.assertEqual(tags[1]["definition"], "示例")

    def test_personal_limits_and_bad_names_are_refused(self):
        with self._mode("desktop"):
            task_id = self.new_task("limits")
            first = self.make_group(self.owner, task_id, "Study Design", tags=["重点"])
            other = self.make_group(self.owner, task_id, "另一个组", export_name="Column_A")

            for bad in ("", "   ", "名" * 81, "坏\x00名字"):
                self.assertEqual(code_of(self.make_group(self.owner, task_id, bad, expect=400)),
                                 "article_tags_group_name_invalid", repr(bad))
            self.assertEqual(
                code_of(self.make_group(self.owner, task_id, "第三个组", selection="maybe", expect=400)),
                "article_tags_selection_invalid")
            self.assertEqual(
                code_of(self.make_group(self.owner, task_id, " study   DESIGN ", export_name="x1",
                                        expect=409)),
                "article_tags_group_name_taken", "只差大小和空白也算重名")
            self.assertEqual(
                code_of(self.make_group(self.owner, task_id, "新组", export_name="column_a", expect=409)),
                "article_tags_export_name_taken")
            for bad in ("有 空格", "带:冒号", "a;b", "", "引号\"x", "名" * 61):
                self.assertEqual(
                    code_of(self.make_group(self.owner, task_id, "导出名不合法", export_name=bad,
                                            expect=400)),
                    "article_tags_export_name_invalid", repr(bad))
            self.assertEqual(
                code_of(self.make_tag(self.owner, task_id, other["group_id"], "  ", expect=400)),
                "article_tags_tag_name_invalid")
            first_tag = self.make_tag(self.owner, task_id, other["group_id"], "重点")["tag_id"]
            second_tag = self.make_tag(self.owner, task_id, other["group_id"], "背景")["tag_id"]
            self.assertEqual(
                code_of(self.make_tag(self.owner, task_id, other["group_id"], "重点 ", expect=409)),
                "article_tags_tag_name_taken")
            self.assertEqual(
                code_of(self.patch(self.owner, task_id, f"tags/{second_tag}", {"name": "重点 "},
                                   expect=409)),
                "article_tags_tag_name_taken", "改名成组里已有的名字不行")
            self.patch(self.owner, task_id, f"tags/{first_tag}", {"name": " 重点 "})
            # 同一个标签名放在不同的组里可以（两个组里各有一个「重点」）。
            self.assertEqual([len(group["tags"]) for group in self.definitions(self.owner, task_id)["groups"]],
                             [1, 2])
            self.assertEqual(
                code_of(self.patch(self.owner, task_id, f"tags/{first_tag}", {"active": "no"},
                                   expect=400)),
                "article_tags_body_invalid")
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{ROOT}/groups",
                                json_body={"name": "x", "unexpected": 1})
            self.assertEqual((refused.status_code, code_of(refused)), (400, "article_tags_body_invalid"))
            refused = self.call(self.owner, "POST", f"/api/tasks/{task_id}{ROOT}/groups",
                                json_body={"name": "x", "tags": "不是一个列表"})
            self.assertEqual((refused.status_code, code_of(refused)), (400, "article_tags_body_invalid"))
            missing = self.call(self.owner, "GET", "/api/tasks/no-such-task-tag" + ROOT + "/definitions")
            self.assertEqual(missing.status_code, 404, missing.text)

            # 上限：第 21 个组、第 31 个标签被拒；一次建 31 个标签也被拒。
            full = self.make_group(self.owner, task_id, "放满的组")
            for index in range(3, 20):
                self.make_group(self.owner, task_id, f"组 {index:02d}")
            refused = self.make_group(self.owner, task_id, "第 21 个组", expect=400)
            self.assertEqual(code_of(refused), "article_tags_group_limit")
            for index in range(30):
                self.make_tag(self.owner, task_id, full["group_id"], f"标签 {index:02d}")
            refused = self.make_tag(self.owner, task_id, full["group_id"], "第 31 个标签", expect=400)
            self.assertEqual(code_of(refused), "article_tags_tag_limit")
            refused = self.make_group(self.owner, task_id, "放不下的组", tags=[f"t{i}" for i in range(31)],
                                      expect=400)
            self.assertEqual(code_of(refused), "article_tags_tag_limit")
            listed = self.definitions(self.owner, task_id)["groups"]
            self.assertEqual(len(listed), 20)
            self.assertEqual([len(group["tags"]) for group in listed[:3]], [1, 2, 30])
            self.make_tag(self.owner, task_id, first["group_id"], "第一个组的第二个标签")

            # 名额只算没停用的：停用一个组、一个标签之后各能再建一个；名额已经满的时候把停用的
            # 重新启用被拒；停用的仍占着名字。
            last = self.definitions(self.owner, task_id)["groups"][-1]["group_id"]
            self.patch(self.owner, task_id, f"groups/{last}", {"active": False})
            self.assertEqual(
                code_of(self.make_group(self.owner, task_id, "组 19", expect=409)),
                "article_tags_group_name_taken", "停用的组还占着名字")
            self.make_group(self.owner, task_id, "第 21 个组")
            self.assertEqual(len(self.definitions(self.owner, task_id)["groups"]), 21)
            self.assertEqual(
                code_of(self.patch(self.owner, task_id, f"groups/{last}", {"active": True}, expect=400)),
                "article_tags_group_limit", "没停用的组已经 20 个，停用的那个启用不了")
            full_tags = self.definitions(self.owner, task_id)["groups"][2]["tags"]
            gone = full_tags[-1]["tag_id"]
            self.patch(self.owner, task_id, f"tags/{gone}", {"active": False})
            self.assertEqual(
                code_of(self.make_tag(self.owner, task_id, full["group_id"], full_tags[-1]["name"], expect=409)),
                "article_tags_tag_name_taken", "停用的标签还占着名字")
            extra = self.make_tag(self.owner, task_id, full["group_id"], "第 31 个标签")
            self.assertEqual(extra["position"], 30, "新标签排在最后")
            self.assertEqual(
                code_of(self.patch(self.owner, task_id, f"tags/{gone}", {"active": True}, expect=400)),
                "article_tags_tag_limit", "没停用的标签已经 30 个，停用的那个启用不了")

    def test_personal_someone_else_cannot_see_or_change(self):
        with self._mode("desktop"):
            task_id = self.new_task("other-account")
            group = self.make_group(self.owner, task_id, "研究设计", tags=["RCT"])
            tag = group["tags"][0]["tag_id"]
            key = self.keys(self.owner, task_id, 1)[0]
            self.put_marks(self.owner, task_id, key, add=[tag])
            self.definitions(self.outsider, task_id, expect=403)
            self.marks(self.outsider, task_id, key, expect=403)
            self.lookup(self.outsider, task_id, [key], expect=403)
            self.make_group(self.outsider, task_id, "别人建的组", expect=403)
            self.patch(self.outsider, task_id, f"groups/{group['group_id']}", {"name": "别人改的"},
                       expect=403)
            self.patch(self.outsider, task_id, f"tags/{tag}", {"active": False}, expect=403)
            self.make_tag(self.outsider, task_id, group["group_id"], "别人加的标签", expect=403)
            self.put_marks(self.outsider, task_id, key, add=[tag], expect=403)
            self.assertEqual([group["name"] for group in self.definitions(self.owner, task_id)["groups"]],
                             ["研究设计"])
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), [tag])

    def test_personal_add_remove_and_undo(self):
        with self._mode("desktop"):
            task_id = self.new_task("add-remove")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
            use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
            rct, key_tag = design["tags"][0]["tag_id"], use["tags"][0]["tag_id"]
            key = self.keys(self.owner, task_id, 1)[0]
            self.assertEqual(self.marks(self.owner, task_id, key)["tags"], [])
            saved = self.put_marks(self.owner, task_id, key, add=[rct, key_tag])
            self.assertEqual(saved["before"], {"tag_ids": []})
            self.assertEqual(saved["after"], {"tag_ids": [rct, key_tag]})
            self.assertEqual([change["action"] for change in saved["changes"]], ["added", "added"])
            self.assertEqual(saved["tags"][rct]["name"], "RCT")
            self.assertEqual(saved["tags"][rct]["group_name"], "研究设计")
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([rct, key_tag]))
            self.assertEqual(self.lookup_ids(self.lookup(self.owner, task_id, [key]), key),
                             sorted([rct, key_tag]))

            removed = self.put_marks(self.owner, task_id, key, remove=[rct])
            self.assertEqual([change["action"] for change in removed["changes"]], ["removed"])
            self.assertFalse(removed["changes"][0]["automatic"])
            self.assertEqual(removed["undo"], {"stage": "screen", "add": [rct], "remove": []})
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), [key_tag])
            # 撤销刚才的修改：把回执里的 undo 原样发回去。
            undone = self.put_marks(self.owner, task_id, key, **undone_body(removed))
            self.assertEqual(sorted(undone["after"]["tag_ids"]), sorted(removed["before"]["tag_ids"]))
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([rct, key_tag]))
            # 已经打上的再打一次、没打上的再去一次：什么都不变。
            same = self.put_marks(self.owner, task_id, key, add=[rct], remove=[design["tags"][1]["tag_id"]])
            self.assertEqual(same["changes"], [])
            self.assertEqual(same["before"], same["after"])
            conflict = self.call(self.owner, "PUT", f"/api/tasks/{task_id}{ROOT}/marks/{key}",
                                 json_body={"add": [rct], "remove": [rct]})
            self.assertEqual(conflict.status_code, 400, conflict.text)
            self.assertEqual(conflict.json()["detail"]["message_key"], "article_tags.mark_conflict")
            self.lookup(self.owner, task_id, [], expect=400)
            self.lookup(self.owner, task_id, [f"k{i}" for i in range(201)], expect=400)
            self.lookup(self.owner, task_id, [key, key], expect=200)

    def test_personal_marks_in_legacy_single_group_are_independent(self):
        with self._mode("desktop"):
            task_id = self.new_task("single")
            design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                     tags=["RCT", "队列", "综述"])
            use = self.make_group(self.owner, task_id, "用途", tags=["重点", "背景"])
            rct, cohort, review = (tag["tag_id"] for tag in design["tags"])
            key, other = self.keys(self.owner, task_id, 2)
            self.put_marks(self.owner, task_id, key, add=[rct])
            # Simulate a library created before free selection, with a saved mark.
            with sqlite3.connect(self.library(task_id, self.owner)) as conn:
                conn.execute("UPDATE article_tag_groups SET selection='single' WHERE group_id=?",
                             (design["group_id"],))
            legacy = self.definitions(self.owner, task_id)["groups"][0]
            self.assertEqual(legacy["selection"], "multiple")
            saved = self.put_marks(self.owner, task_id, key, add=[cohort])
            self.assertEqual([change["action"] for change in saved["changes"]], ["added"])
            self.assertEqual(saved["after"], {"tag_ids": [rct, cohort]})
            self.put_marks(self.owner, task_id, key, add=[rct, review])
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([rct, cohort, review]))
            self.put_marks(self.owner, task_id, key, remove=[rct, cohort, review])
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), [])
            self.put_marks(self.owner, task_id, key, add=[cohort])
            both = self.put_marks(self.owner, task_id, other, add=[tag["tag_id"] for tag in use["tags"]])
            self.assertEqual(sorted(both["after"]["tag_ids"]), sorted(tag["tag_id"] for tag in use["tags"]))
            # 不同的组互不影响。
            self.put_marks(self.owner, task_id, other, add=[review])
            self.assertEqual(sorted(self.marked(self.marks(self.owner, task_id, other))),
                             sorted([tag["tag_id"] for tag in use["tags"]] + [review]))
            # 更新组设置也保留已有标记。
            self.patch(self.owner, task_id, f"groups/{design['group_id']}", {"selection": "multiple"})
            self.put_marks(self.owner, task_id, key, add=[review])
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([cohort, review]))

    def test_personal_deactivated_tag_cannot_be_added_and_comes_back(self):
        with self._mode("desktop"):
            task_id = self.new_task("deactivate")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"], export_name="design")
            use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
            rct, cohort = (tag["tag_id"] for tag in design["tags"])
            key_tag = use["tags"][0]["tag_id"]
            key = self.keys(self.owner, task_id, 1)[0]
            self.put_marks(self.owner, task_id, key, add=[rct, key_tag])
            off = self.patch(self.owner, task_id, f"tags/{cohort}", {"active": False})["tag"]
            self.assertFalse(off["active"])
            self.assertEqual((off["name"], off["group_id"]), ("队列", design["group_id"]))
            refused = self.put_marks(self.owner, task_id, key, add=[cohort], expect=400)
            self.assertEqual(code_of(refused), "article_tags_tag_unavailable")
            self.assertEqual(refused.json()["detail"]["params"], {"tag_ids": [cohort]})
            # 已有的标记还在；定义（名字、导出名）没变。
            still = self.marks(self.owner, task_id, key)
            self.assertEqual(self.marked(still), sorted([rct, key_tag]))
            self.assertEqual([tag["name"] for tag in still["tags"]], ["RCT", "重点"])
            listed = self.definitions(self.owner, task_id)["groups"]
            self.assertFalse(listed[0]["tags"][1]["active"])
            self.assertEqual([(group["name"], group["export_name"], [tag["name"] for tag in group["tags"]])
                              for group in listed],
                             [("研究设计", "design", ["RCT", "队列"]), ("用途", "用途", ["重点"])])
            hidden = self.definitions(self.owner, task_id, include_inactive="false")["groups"]
            self.assertEqual([tag["name"] for tag in hidden[0]["tags"]], ["RCT"])
            self.assertEqual(
                code_of(self.make_tag(self.owner, task_id, design["group_id"], "队列", expect=409)),
                "article_tags_tag_name_taken", "停用的标签还占着名字")
            # 整个组停用：组里能打的标签也不能新打；已有的标记照旧，恢复后又能打。
            self.patch(self.owner, task_id, f"groups/{use['group_id']}", {"active": False})
            refused = self.put_marks(self.owner, task_id, key, add=[key_tag], remove=[rct], expect=400)
            self.assertEqual(code_of(refused), "article_tags_tag_unavailable")
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([rct, key_tag]))
            self.assertEqual([group["name"] for group in self.definitions(self.owner, task_id,
                                                                           include_inactive="false")["groups"]],
                             ["研究设计"])
            self.patch(self.owner, task_id, f"groups/{use['group_id']}", {"active": True})
            self.patch(self.owner, task_id, f"tags/{cohort}", {"active": True})
            self.put_marks(self.owner, task_id, key, add=[cohort], remove=[rct])
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([cohort, key_tag]))

    def test_personal_unknown_or_foreign_tags_change_nothing(self):
        with self._mode("desktop"):
            task_id = self.new_task("foreign-a")
            other_task = self.new_task("foreign-b")
            here = self.make_group(self.owner, task_id, "用途", tags=["重点", "背景"])
            there = self.make_group(self.owner, other_task, "用途", tags=["重点"])
            key = self.keys(self.owner, task_id, 1)[0]
            self.put_marks(self.owner, task_id, key, add=[here["tags"][0]["tag_id"]])
            before = self.marks(self.owner, task_id, key)["tags"]
            rows = rows_of(self.library(task_id, self.owner), "article_tag_marks")
            foreign = there["tags"][0]["tag_id"]
            for bad in ([foreign], ["no-such-tag"], [here["tags"][1]["tag_id"], foreign]):
                refused = self.put_marks(self.owner, task_id, key, add=bad, expect=400)
                self.assertEqual(code_of(refused), "article_tags_tag_unavailable")
                self.assertEqual(self.marks(self.owner, task_id, key)["tags"], before)
            self.assertEqual(rows_of(self.library(task_id, self.owner), "article_tag_marks"), rows)
            self.assertEqual(len(self.tag_events(task_id, self.owner)), 1, "被拒的请求不记轨迹")
            self.assertEqual(self.marks(self.owner, other_task, key)["tags"], [],
                             "别的任务里同一个文献键没有标记")

    def test_personal_guards_match_saving_a_decision(self):
        with self._mode("desktop"):
            task_id = self.new_task("guards")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT"])
            rct = design["tags"][0]["tag_id"]
            key = self.keys(self.owner, task_id, 1)[0]
            add = {"add": [rct]}
            # 流程暂停。
            self.paused_settings(task_id, "paused")
            policy = self.policy_version(task_id)
            refused = self.put_marks(self.owner, task_id, key, expect=409, **add)
            self.assert_same_refusal(refused, self.decide(self.owner, task_id, key, policy=policy), "暂停")
            self.assertEqual(code_of(refused), "stage_paused")
            self.paused_settings(task_id, "all")
            policy = self.policy_version(task_id)
            # 这条文献不属于这个任务。
            refused = self.put_marks(self.owner, task_id, "NOT-IN-THIS-TASK-000", expect=409, **add)
            decision = self.decide(self.owner, task_id, "NOT-IN-THIS-TASK-000", policy=policy)
            self.assert_same_refusal(refused, decision, "不属于这个任务")
            self.assertEqual(code_of(refused), "article_not_eligible")
            # 任务只读。
            with self.corrupt_task_json(task_id):
                refused = self.put_marks(self.owner, task_id, key, expect=409, **add)
                decision = self.decide(self.owner, task_id, key, policy=policy)
                self.assert_same_refusal(refused, decision, "只读")
                self.assertEqual(code_of(refused), "task_read_only")
                self.assertEqual(code_of(self.make_group(self.owner, task_id, "只读时建的组", expect=409)),
                                 "task_read_only")
            self.assertEqual(self.marks(self.owner, task_id, key)["tags"], [])
            self.assertEqual(self.put_marks(self.owner, task_id, key, **add)["after"], {"tag_ids": [rct]})
            self.put_marks(self.owner, task_id, key, add=[rct], stage="coding", expect=400)

    def test_personal_tags_leave_decisions_alone(self):
        with self._mode("desktop"):
            task_id = self.new_task("decisions")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
            rct, cohort = (tag["tag_id"] for tag in design["tags"])
            first, second, third, fourth = self.keys(self.owner, task_id, 4)
            # 旧客户端提交自由文本时不影响决定，旧列保持空白。
            self.assertEqual(self.decide(self.owner, task_id, first, tags="old, free text").status_code, 200)
            self.assertEqual(self.decide(self.owner, task_id, second, decision="exclude").status_code, 200)
            path = self.library(task_id, self.owner)
            before = rows_of(path, "decisions")
            self.assertEqual(len(before), 2)
            self.put_marks(self.owner, task_id, first, add=[rct, cohort])
            self.put_marks(self.owner, task_id, first, remove=[rct])
            self.put_marks(self.owner, task_id, second, add=[rct])
            self.assertEqual(rows_of(path, "decisions"), before, "打了标签之后决定表一个字节没变")
            with read_only(path) as conn:
                columns = [column[1] for column in conn.execute("PRAGMA table_info(decisions)")]
            self.assertIn("tags", columns)
            self.assertEqual(dict(zip(columns, before[0]))["tags"], "")
            # 没有标签也能正常纳入 / 排除；带标签的也能。
            self.assertEqual(self.decide(self.owner, task_id, third).status_code, 200)
            self.assertEqual(self.decide(self.owner, task_id, fourth, decision="exclude").status_code, 200)
            self.put_marks(self.owner, task_id, third, add=[rct])
            self.assertEqual(self.decide(self.owner, task_id, third, decision="exclude").status_code, 200)

    def test_legacy_tags_are_ignored_across_decision_routes(self):
        with self._mode("desktop"):
            task_id = self.new_task("old-decision-tags")
            key = self.keys(self.owner, task_id, 1)[0]
            base = f"/api/tasks/{task_id}"
            for stage, suffix in (("screen", "/decisions"), ("fulltext", "/stage2/decisions")):
                body = {"zotero_key": key, "decision": "include", "notes": "keep",
                        "tags": "obsolete", "expected_policy_version": self.policy_version(task_id)}
                saved = self.call(self.owner, "POST", base + suffix, json_body=body)
                self.assertEqual(saved.status_code, 200, saved.text)
                batch = self.call(self.owner, "POST", base + suffix + "/batch", json_body={
                    "items": [{"body": body, "request_id": str(uuid.uuid4())}]})
                self.assertEqual(batch.status_code, 200, batch.text)
                self.assertTrue(batch.json()["results"][0]["saved"], batch.text)
                listed = self.call(self.owner, "GET", base + suffix)
                item = self.call(self.owner, "GET", base + f"/work-items/{stage}/{key}")
                preview = self.call(self.owner, "POST", base + "/batch-decision-preview",
                                    json_body={"stage": stage, "keys": [key]})
                for response in (listed, item, preview):
                    self.assertEqual(response.status_code, 200, response.text)
                for row in (listed.json()["decisions"][0], item.json()["saved"],
                            preview.json()["items"][0]):
                    self.assertNotIn("tags", row)
                    self.assertEqual(row["notes"], "keep")
            with read_only(self.library(task_id, self.owner)) as conn:
                self.assertEqual(conn.execute("SELECT tags FROM decisions").fetchone()[0], "")
                self.assertEqual(conn.execute("SELECT tags FROM stage2_decisions").fetchone()[0], "")

    def test_personal_trace_records_add_and_remove_and_stops_when_off(self):
        with self._mode("desktop"):
            task_id = self.new_task("trace")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
            rct, cohort = (tag["tag_id"] for tag in design["tags"])
            key = self.keys(self.owner, task_id, 1)[0]
            settings = self.call(self.owner, "GET", f"/api/tasks/{task_id}/trace/settings")
            self.assertEqual(settings.status_code, 200, settings.text[:300])
            self.put_marks(self.owner, task_id, key, add=[rct, cohort])
            # 轨迹页最上面两个数认打标签：这篇只打了标签、没做过决定，也算「已处理」和「发生修改」。
            overview = self.call(self.owner, "GET", f"/api/tasks/{task_id}/trace/summary")
            self.assertEqual(overview.status_code, 200, overview.text[:300])
            self.assertEqual((overview.json()["unique_subject_count"],
                              overview.json()["modified_subject_count"]), (1, 1))
            self.put_marks(self.owner, task_id, key, remove=[rct])
            events = self.tag_events(task_id, self.owner)
            self.assertEqual([(event[1], event[2], event[3]) for event in events],
                             [("screen", "article_tag_added", key),
                              ("screen", "article_tag_added", key),
                              ("screen", "article_tag_removed", key)])
            self.assertEqual({event[0] for event in events}, {str(self.owner.user_id)}, "记的是本人")
            self.assertEqual(json.loads(events[0][5]),
                             {"tag_id": rct, "group_id": design["group_id"], "group_name": "研究设计",
                              "name": "RCT", "active": True})
            self.assertIsNone(events[0][4])
            self.assertEqual(json.loads(events[2][4])["tag_id"], rct)
            self.assertIsNone(events[2][5])
            # 一个库自己算的那份也一样：两条打、一条去都进这一阶段的计数。
            from coscreen import research_trace

            with read_only(self.library(task_id, self.owner)) as conn:
                alone = research_trace.summary(conn, task_id, self.owner.user_id)
            self.assertEqual((alone["unique_subject_count"], alone["modified_subject_count"],
                              alone["by_stage"]["screen"]["event_count"]), (1, 1, 3))
            # 录制关掉：照常打标签，但不记。
            off = self.call(self.owner, "PUT", f"/api/tasks/{task_id}/trace/settings",
                            json_body={"status": "off", "stages": ["screen", "fulltext", "coding"],
                                       "expected_version": settings.json()["version"]})
            self.assertEqual(off.status_code, 200, off.text)
            self.put_marks(self.owner, task_id, key, add=[rct])
            self.assertEqual(len(self.tag_events(task_id, self.owner)), 3)
            self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), sorted([rct, cohort]))
            # 只在录制期间被去过标签、没被打过的文献，也算「发生修改」：去和打一样算。
            other = self.keys(self.owner, task_id, 2)[1]
            self.put_marks(self.owner, task_id, other, add=[cohort])
            self.assertEqual(len(self.tag_events(task_id, self.owner)), 3)
            current = self.call(self.owner, "GET", f"/api/tasks/{task_id}/trace/settings").json()["version"]
            resumed = self.call(self.owner, "PUT", f"/api/tasks/{task_id}/trace/settings",
                                json_body={"status": "recording", "stages": ["screen", "fulltext", "coding"],
                                           "expected_version": current})
            self.assertEqual(resumed.status_code, 200, resumed.text)
            self.put_marks(self.owner, task_id, other, remove=[cohort])
            self.assertEqual([event[2] for event in self.tag_events(task_id, self.owner)][3:],
                             ["article_tag_removed"])
            overview = self.call(self.owner, "GET", f"/api/tasks/{task_id}/trace/summary")
            self.assertEqual(overview.status_code, 200, overview.text[:300])
            self.assertEqual(overview.json()["modified_subject_count"],
                             overview.json()["unique_subject_count"])
            with read_only(self.library(task_id, self.owner)) as conn:
                alone = research_trace.summary(conn, task_id, self.owner.user_id)
            self.assertEqual(alone["modified_subject_count"], alone["unique_subject_count"])

    def test_personal_lookup_many_keys(self):
        with self._mode("desktop"):
            task_id = self.new_task("lookup")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
            rct, cohort = (tag["tag_id"] for tag in design["tags"])
            keys = self.keys(self.owner, task_id, 4)
            self.put_marks(self.owner, task_id, keys[0], add=[rct])
            self.put_marks(self.owner, task_id, keys[2], add=[cohort, rct])
            payload = self.lookup(self.owner, task_id, keys)
            self.assertEqual(sorted(payload["marks"]), sorted(keys))
            self.assertEqual([self.lookup_ids(payload, key) for key in keys],
                             [[rct], [], sorted([cohort, rct]), []])
            self.assertEqual(payload["marks"][keys[0]][0]["name"], "RCT")
            self.assertEqual(payload["marks"][keys[2]][1]["group_name"], "研究设计")
            self.assertNotIn("definitions", payload, "标记的回应里不带整份定义")

    def test_switch_off_means_unavailable_and_untouched(self):
        with self._mode("desktop"):
            task_id = self.new_task("switch")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT"])
            key = self.keys(self.owner, task_id, 1)[0]
            rct = design["tags"][0]["tag_id"]
            self.put_marks(self.owner, task_id, key, add=[rct])
            path = self.library(task_id, self.owner)
            tables = ("article_tag_groups", "article_tags", "article_tag_marks")
            before = {table: rows_of(path, table) for table in tables}
            fresh = self.new_task("switch-off-fresh")
            fresh_key = self.keys(self.owner, fresh, 1)[0]
            fresh_library = self.library(fresh, self.owner)
            before_fresh = tables_of(fresh_library)
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                calls = [
                    ("GET", f"/tasks/{task_id}{ROOT}/definitions", None),
                    ("GET", f"/tasks/{task_id}{ROOT}/marks/{key}", None),
                    ("POST", f"/tasks/{task_id}{ROOT}/marks/keyed", {"zotero_keys": [key]}),
                    ("POST", f"/tasks/{task_id}{ROOT}/groups", {"name": "关着时建的组"}),
                    ("PATCH", f"/tasks/{task_id}{ROOT}/groups/{design['group_id']}", {"name": "关着时改名"}),
                    ("POST", f"/tasks/{task_id}{ROOT}/groups/reorder", {"group_ids": [design["group_id"]]}),
                    ("POST", f"/tasks/{task_id}{ROOT}/groups/{design['group_id']}/tags", {"name": "新标签"}),
                    ("POST", f"/tasks/{task_id}{ROOT}/groups/{design['group_id']}/tags/reorder", {"tag_ids": [rct]}),
                    ("PATCH", f"/tasks/{task_id}{ROOT}/tags/{rct}", {"active": False}),
                    ("PUT", f"/tasks/{task_id}{ROOT}/marks/{key}", {"add": [], "remove": [rct]}),
                    ("PUT", f"/tasks/{fresh}{ROOT}/marks/{fresh_key}", {"add": [rct]}),
                    ("POST", f"/tasks/{fresh}{ROOT}/groups", {"name": "新任务里的组"}),
                ]
                for method, path_, body in calls:
                    response = self.call(self.owner, method, "/api" + path_, json_body=body)
                    self.assertEqual(response.status_code, 404, (method, path_, response.text))
                    self.assertEqual(code_of(response), "article_tags_disabled", response.text)
            self.assertEqual({table: rows_of(path, table) for table in tables}, before, "已有数据不动")
            self.assertEqual(tables_of(fresh_library), before_fresh, "开关关着时不建表")
            self.assertFalse([name for name in before_fresh if name.startswith("article_tag_")])
            self.assertEqual(self.put_marks(self.owner, task_id, key, remove=[rct])["before"],
                             {"tag_ids": [rct]})

    def test_package_carries_groups_and_tags_and_delete_removes_them(self):
        task_id = self.new_task("package")
        design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                 tags=["RCT", "队列"], export_name="design")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
        self.patch(self.owner, task_id, f"tags/{design['tags'][1]['tag_id']}", {"active": False})
        keys = self.keys(self.owner, task_id, 2)
        self.put_marks(self.owner, task_id, keys[0],
                       add=[design["tags"][0]["tag_id"], use["tags"][0]["tag_id"]])
        handed = self.call(self.owner, "POST", f"/api/tasks/{task_id}/package/export",
                           json_body={"include_pdfs": False})
        self.assertEqual(handed.status_code, 200, handed.content[:150])
        restored = self.call(self.owner, "POST", "/api/tasks/import-package",
                             files={"package": ("transfer.zip", handed.content, "application/zip")})
        self.assertEqual(restored.status_code, 200, restored.text[:300])
        target = restored.json()["task_id"]
        self.assertEqual(self.definitions(self.owner, target)["groups"],
                         self.definitions(self.owner, task_id)["groups"])
        self.assertEqual(self.marks(self.owner, target, keys[0])["tags"], [])
        with mock.patch.dict(os.environ, {"REVIEWFLOW_ALLOW_FULL_BACKUP": "on"}):
            exported = self.call(self.owner, "POST", f"/api/tasks/{task_id}/package/export",
                                 json_body={"include_pdfs": False, "package_type": "backup",
                                            "confirm_private_data": True})
        self.assertEqual(exported.status_code, 200, exported.text[:300])
        imported = self.call(self.owner, "POST", "/api/tasks/import-package",
                             files={"package": ("pkg.zip", exported.content, "application/zip")})
        self.assertEqual(imported.status_code, 200, imported.text[:300])
        new_id = imported.json()["task_id"]
        self.assertNotEqual(new_id, task_id)
        self.assertEqual(self.definitions(self.owner, new_id)["groups"],
                         self.definitions(self.owner, task_id)["groups"])
        new_keys = self.keys(self.owner, new_id, 2)
        self.assertEqual(new_keys, keys)
        self.assertEqual(sorted(tag["tag_id"] for tag in self.marks(self.owner, new_id, new_keys[0])["tags"]),
                         sorted([design["tags"][0]["tag_id"], use["tags"][0]["tag_id"]]))
        # 删任务：库（连同标签表）跟着没了。
        task_dir = self.task_dir(task_id)
        self.assertTrue({"article_tag_groups", "article_tags", "article_tag_marks"}
                        <= tables_of(self.library(task_id, self.owner)))
        removed = self.call(self.owner, "DELETE", f"/api/tasks/{task_id}",
                            params={"purge": "true", "confirm": task_id})
        self.assertEqual(removed.status_code, 200, removed.text[:300])
        self.assertFalse(task_dir.exists())
        self.assertIsNone(tasks_mod.find_task(task_id, DATA_DIR))

    # =====================================================================
    # 团队任务（服务器模式）
    # =====================================================================
    def test_team_members_tag_and_only_the_owner_manages_groups(self):
        task_id = self.team_of_three("permissions")
        self.invite(task_id, self.judge, role="reconciler", business="reconciler")
        design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
        rct, cohort = (tag["tag_id"] for tag in design["tags"])
        group_id = design["group_id"]
        key = self.keys(self.b, task_id, 1)[0]
        # 成员能打标签。
        self.assertEqual(self.put_marks(self.b, task_id, key, add=[rct])["after"], {"tag_ids": [rct]})
        self.assertFalse(self.definitions(self.b, task_id)["can_manage"])
        self.assertFalse(self.definitions(self.judge, task_id)["can_manage"])
        self.assertTrue(self.definitions(self.owner, task_id)["can_manage"])
        # 成员和不筛的裁决员不能动组：每一条改组的路都是 403，什么都没变。
        before = self.definitions(self.owner, task_id)["groups"]
        for who in (self.b, self.judge):
            self.make_group(who, task_id, "成员建的组", expect=403)
            self.patch(who, task_id, f"groups/{group_id}", {"name": "成员改的名"}, expect=403)
            self.patch(who, task_id, f"groups/{group_id}", {"active": False}, expect=403)
            self.patch(who, task_id, f"tags/{rct}", {"active": False}, expect=403)
            self.make_tag(who, task_id, group_id, "成员加的标签", expect=403)
            self.reorder(who, task_id, "groups/reorder", "group_ids", [group_id], expect=403)
            self.reorder(who, task_id, f"groups/{group_id}/tags/reorder", "tag_ids", [cohort, rct],
                         expect=403)
        self.assertEqual(self.definitions(self.owner, task_id)["groups"], before)
        self.assertEqual(len(rows_of(self.library(task_id, self.owner), "article_tag_groups")), 1)
        # 负责人能改组；改完成员读到的是同一份定义。
        self.patch(self.owner, task_id, f"groups/{group_id}", {"name": "设计类型"})
        self.assertEqual(self.marks(self.b, task_id, key)["tags"][0]["group_name"], "设计类型")
        self.assertEqual(self.make_group(self.owner, task_id, "用途", tags=["重点"])["name"], "用途")
        self.put_marks(self.b, task_id, key, remove=[rct])
        self.assertEqual(self.marks(self.b, task_id, key)["tags"], [])
        # 不是这个任务的人：什么都做不了。
        self.put_marks(self.outsider, task_id, key, add=[rct], expect=403)
        self.marks(self.outsider, task_id, key, expect=403)
        self.make_group(self.outsider, task_id, "外人建的组", expect=403)

    def test_team_nobody_sees_another_members_tags(self):
        task_id = self.team_of_three("invisible")
        design = self.make_group(self.owner, task_id, "用途",
                                 tags=["ZetaOnlyForB", "OmegaOnlyForC", "SharedTag"])
        by_name = {tag["name"]: tag["tag_id"] for tag in design["tags"]}
        key, other = self.keys(self.b, task_id, 2)
        self.put_marks(self.b, task_id, key, add=[by_name["ZetaOnlyForB"]])
        self.put_marks(self.c, task_id, key, add=[by_name["OmegaOnlyForC"], by_name["SharedTag"]])
        self.put_marks(self.c, task_id, other, add=[by_name["OmegaOnlyForC"]])
        self.put_marks(self.owner, task_id, key, add=[by_name["SharedTag"]])
        self.put_marks(self.owner, task_id, other, add=[by_name["ZetaOnlyForB"]])
        # 每个人各种读法读到的整份响应里，都搜不到只有别人用了的标签；查询参数里带着
        # 别人的名字来读（screener）一律 403，请求体里夹带别人的名字一律 400。
        reads = {
            self.b: [lambda who: self.marks(who, task_id, key),
                     lambda who: self.lookup(who, task_id, [key, other]),
                     lambda who: self.marks(who, task_id, key, screener=self.c.username, expect=403),
                     lambda who: self.marks(who, task_id, other, screener=self.owner.username, expect=403)],
            self.c: [lambda who: self.marks(who, task_id, key),
                     lambda who: self.lookup(who, task_id, [key, other]),
                     lambda who: self.marks(who, task_id, key, screener=self.b.username, expect=403),
                     lambda who: self.marks(who, task_id, key, user_id=self.b.user_id)],
            self.owner: [lambda who: self.marks(who, task_id, key),
                         lambda who: self.lookup(who, task_id, [key, other]),
                         lambda who: self.marks(who, task_id, key, screener=self.b.username, expect=403),
                         lambda who: self.marks(who, task_id, key, screener=self.c.username, expect=403),
                         lambda who: self.lookup(who, task_id, [key, other], screener=self.c.username,
                                                 expect=400)],
        }
        used = {self.b: {"ZetaOnlyForB"}, self.c: {"OmegaOnlyForC", "SharedTag"},
                self.owner: {"ZetaOnlyForB", "SharedTag"}}
        for who, calls in reads.items():
            for read in calls:
                response = read(who)
                text = response.text if hasattr(response, "text") else json.dumps(response, ensure_ascii=False)
                for name in {"ZetaOnlyForB", "OmegaOnlyForC"} - used[who]:
                    self.assertNotIn(name, text, (who.username, "读到了别人的标签"))
        # 每个人只看到自己打的那份。
        self.assertEqual(self.marked(self.marks(self.c, task_id, key)),
                         sorted([by_name["OmegaOnlyForC"], by_name["SharedTag"]]))
        self.assertEqual(self.marked(self.marks(self.owner, task_id, key)), [by_name["SharedTag"]])
        self.assertEqual(self.lookup_ids(self.lookup(self.owner, task_id, [key, other]), other),
                         [by_name["ZetaOnlyForB"]])
        self.assertNotIn("OmegaOnlyForC", json.dumps(self.lookup(self.b, task_id, [key, other])))
        self.assertNotIn("ZetaOnlyForB", json.dumps(self.lookup(self.c, task_id, [key, other])))
        self.assertEqual(self.lookup(self.c, task_id, [key], username=self.b.username, expect=400).status_code,
                         400)
        # 轨迹也各记各的。
        self.assertEqual({event[0] for event in self.tag_events(task_id, self.b)}, {str(self.b.user_id)})
        self.assertEqual({event[0] for event in self.tag_events(task_id, self.c)}, {str(self.c.user_id)})
        self.assertEqual({event[0] for event in self.tag_events(task_id, self.owner)},
                         {str(self.owner.user_id)})
        self.assertEqual(sorted(row[1] for row in rows_of(self.library(task_id, self.owner), "article_tag_marks")),
                         sorted([by_name["SharedTag"], by_name["ZetaOnlyForB"]]))

    def test_team_guards_match_saving_a_decision(self):
        task_id = self.team_of_three("guards")
        self.invite(task_id, self.judge, role="reconciler", business="reconciler")
        design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT"])
        rct = design["tags"][0]["tag_id"]
        key = self.keys(self.b, task_id, 1)[0]
        add = {"add": [rct]}
        # 流程暂停：成员打标签被拒，原因和成员保存决定被拒时一样。
        self.paused_settings(task_id, "paused")
        policy = self.policy_version(task_id)
        refused = self.put_marks(self.b, task_id, key, expect=409, **add)
        self.assert_same_refusal(refused, self.decide(self.b, task_id, key, policy=policy), "暂停")
        self.assertEqual(code_of(refused), "stage_paused")
        self.paused_settings(task_id, "all")
        policy = self.policy_version(task_id)
        # 这条文献不属于这个任务。
        refused = self.put_marks(self.b, task_id, "NOT-IN-THIS-TASK-000", expect=400, **add)
        decision = self.decide(self.b, task_id, "NOT-IN-THIS-TASK-000", policy=policy)
        self.assert_same_refusal(refused, decision, "不属于这个任务")
        # 不筛的裁决员：和保存决定一样被拒。
        refused = self.put_marks(self.judge, task_id, key, expect=403, **add)
        self.assert_same_refusal(refused, self.decide(self.judge, task_id, key, policy=policy), "不筛的裁决员")
        # 任务只读。
        with self.corrupt_task_json(task_id):
            refused = self.put_marks(self.b, task_id, key, expect=409, **add)
            decision = self.decide(self.b, task_id, key, policy=policy)
            self.assert_same_refusal(refused, decision, "只读")
            self.assertEqual(code_of(refused), "task_read_only")
            self.assertEqual(code_of(self.make_group(self.owner, task_id, "只读时建的组", expect=409)),
                             "task_read_only")
        self.assertEqual(self.marks(self.b, task_id, key)["tags"], [])
        self.assertEqual(self.put_marks(self.b, task_id, key, **add)["after"], {"tag_ids": [rct]})
        self.assertEqual(self.marks(self.owner, task_id, key)["tags"], [], "负责人的库里没有成员的标记")
        self.assertEqual(rows_of(self.library(task_id, self.owner), "article_tag_marks"), [])


if __name__ == "__main__":
    unittest.main()
