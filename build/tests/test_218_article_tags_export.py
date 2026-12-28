# -*- coding: utf-8 -*-
"""导出决定带上本人的标签：初筛 / 复筛两个导出接口的「带上标签」选项。

个人任务在默认（桌面）模式、团队任务在服务器模式下走真实接口。钉住：

- 不带参数：仅导出筛选结果和题录信息；带上
  参数但开关关着、或任务里一个标签组都没建过：同样一字节不变；
- 带上参数（开关开着、任务里有标签组）：基础列原样在前，其后每个标签一列
  0/1（列名 ``标签_<组的导出名>_<标签的显示名>``，顺序 = 组序 × 组内标签序），
  最后一列（列名 ``标签``）是「组名:标签名；…」的合并写法（用页面显示名）；
- 停用：停用且本人还有文献带着的标签保留列，停用且一个标记都没有的不出列；
  没做决定的文献不在文件里；
- 团队任务：各成员导出各自的决定和自己的标记；别人的标记既不出现在取值里，
  停用后也不出列（整份回应里搜不到只有别人用过的停用标签名）；负责人不带
  参数时不变；
- 导回来：带标签列的 CSV 走合并上传和决策回导都成功，决定照常，标签列被
  忽略，任何人的标记一个不变；
- 列名 / 合并写法以 ``=`` 这类公式符开头时照既有防公式的规矩转义。

直接读 SQLite 只用来取证（决定表、标记表），从不写。
"""
from __future__ import annotations

import csv
import gc
import io
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_article_tags_export_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.export import DECISION_COLUMNS, import_decisions_csv  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402

PASSWORD = "Tag-Export-2026"

_TITLES = (
    "Tagged export study of coastal erosion rates",
    "Tagged export trial of morning light therapy",
    "Tagged export survey of urban noise levels",
    "Tagged export review of sleep hygiene apps",
    "Tagged export cohort of dietary sodium intake",
    "Tagged export analysis of bicycle lane safety",
)
_JOURNALS = ("Journal of Coastal Research", "Light Therapy Reports", "Urban Noise Letters",
             "Sleep Hygiene Weekly", "Diet and Sodium", "Road Safety Studies")


def ris(count: int) -> bytes:
    """几篇题目明显不同的文献（题目太像会被当成题录重复候选扣下，和这里无关）。"""
    lines = []
    for index in range(1, count + 1):
        lines += ["TY  - JOUR", f"ID  - SR{index:02d}",
                  f"TI  - {_TITLES[(index - 1) % len(_TITLES)]}",
                  "AU  - Author, Tagged", f"PY  - 202{index % 10}",
                  f"JO  - {_JOURNALS[(index - 1) % len(_JOURNALS)]}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


def csv_rows(data: bytes) -> list[list[str]]:
    """导出的 CSV 字节 -> 行列表（表头第一行；utf-8-sig 解码）。"""
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


def read_only(path: Path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def rows_of(path: Path, table: str) -> list[tuple]:
    """只读取证：一张表的全部行（整行）。文件或表不存在当作没有。"""
    if not path.is_file():
        return []
    try:
        with read_only(path) as conn:
            return [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
    except sqlite3.Error:
        return []


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])


class ArticleTagExportTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.outsider = (
            Actor(auth_mod.create_user(name, PASSWORD))
            for name in ("tagexpowner", "tagexpb", "tagexpc", "tagexpoutsider"))
        cls.judge = Actor(auth_mod.create_user("tagexpjudge", PASSWORD))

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
        name = f"tag-export-{label}-{uuid.uuid4().hex[:6]}"
        response = self.call(self.owner, "POST", "/api/tasks",
                             json_body={"name": name, "description": "tagged export"})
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

    def decide(self, who, task_id, key, decision="include", stage="screen", **extra):
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        policy = self.queue(self.owner, task_id)["policy_version"]
        saved = self.call(who, "POST", f"/api/tasks/{task_id}{route}",
                          json_body={"zotero_key": key, "decision": decision,
                                     "reason": "Not relevant" if decision == "exclude" else "",
                                     "expected_policy_version": policy, **extra})
        self.assertEqual(saved.status_code, 200, saved.text)
        return saved

    # -- 标签接口 --------------------------------------------------------------
    def make_group(self, who, task_id, name, selection="multiple", tags=(), export_name=None,
                   expect=201):
        response = self.call(who, "POST", f"/api/tasks/{task_id}/article-tags/groups",
                             json_body={"name": name, "selection": selection,
                                        "export_name": export_name, "tags": list(tags)})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()["group"] if expect == 201 else response

    def make_tag(self, who, task_id, group_id, name, expect=201):
        response = self.call(who, "POST",
                             f"/api/tasks/{task_id}/article-tags/groups/{group_id}/tags",
                             json_body={"name": name})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()["tag"] if expect == 201 else response

    def patch(self, who, task_id, path, body, expect=200):
        response = self.call(who, "PATCH", f"/api/tasks/{task_id}/article-tags/{path}",
                             json_body=body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    def put_marks(self, who, task_id, key, add=(), remove=(), expect=200):
        response = self.call(who, "PUT", f"/api/tasks/{task_id}/article-tags/marks/{key}",
                             json_body={"add": list(add), "remove": list(remove)})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json() if expect == 200 else response

    # -- 导出 ------------------------------------------------------------------
    def export(self, who, task_id, *, with_tags=None, stage="screen") -> bytes:
        params = None
        if with_tags is not None:
            params = {"with_tags": "true" if with_tags else "false"}
        route = ("/export/stage2" if stage == "stage2" else "/export/decisions")
        response = self.call(who, "GET", f"/api/tasks/{task_id}{route}", params=params)
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.content

    # -- 取证（只读） ----------------------------------------------------------
    def task_dir(self, task_id) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def library(self, task_id, who) -> Path:
        return self.task_dir(task_id) / f"{tasks_mod.slugify_screener(who.username)}.db"

    # -- 场景 ------------------------------------------------------------------
    def tagged_task(self, label):
        """个人任务：3 个组（一个改过导出名），3 篇有决定，标记打好、一个打过的标签停用。

        返回 (task_id, keys, 期望的 0/1 列名清单)。
        """
        task_id = self.new_task(label)
        design = self.make_group(self.owner, task_id, "研究设计", selection="single",
                                 tags=["RCT", "队列"], export_name="design")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点", "背景"])
        self.make_group(self.owner, task_id, "来源", tags=["综述"])
        renamed = self.patch(self.owner, task_id, f"groups/{design['group_id']}",
                             {"export_name": "study_design"})["group"]
        self.assertEqual(renamed["export_name"], "study_design", "导出名改过，列名用新的")
        keys = self.keys(self.owner, task_id, 4)
        self.decide(self.owner, task_id, keys[0])
        self.decide(self.owner, task_id, keys[1], decision="exclude")
        self.decide(self.owner, task_id, keys[2])
        rct, cohort = design["tags"][0]["tag_id"], design["tags"][1]["tag_id"]
        focus, backdrop = use["tags"][0]["tag_id"], use["tags"][1]["tag_id"]
        self.put_marks(self.owner, task_id, keys[0], add=[rct, focus])
        self.put_marks(self.owner, task_id, keys[2], add=[cohort])
        self.put_marks(self.owner, task_id, keys[3], add=[rct])
        self.patch(self.owner, task_id, f"tags/{cohort}", {"active": False})
        self.patch(self.owner, task_id, f"tags/{backdrop}", {"active": False})
        columns = ["标签_study_design_RCT", "标签_study_design_队列", "标签_用途_重点",
                   "标签_来源_综述", "标签"]
        return task_id, keys, columns

    # =====================================================================
    # 不带参数 / 开关关着 / 没有标签组：一字节不变
    # =====================================================================
    def test_plain_export_unchanged_and_switch_off_ignored(self):
        with self._mode("desktop"):
            task_id, _keys, _columns = self.tagged_task("plain")
            plain = self.export(self.owner, task_id)
            again = self.export(self.owner, task_id)
            self.assertEqual(plain, again, "同一次状态两次导出逐字节相同")
            explicit_off = self.export(self.owner, task_id, with_tags=False)
            self.assertEqual(explicit_off, plain, "显式 with_tags=false 和不带参数相同")
            header, *rows = csv_rows(plain)
            self.assertEqual(header, list(DECISION_COLUMNS), "表头正好是基础列")
            self.assertEqual([row[0] for row in rows], ["SR01", "SR02", "SR03"],
                             "只有做了决定的文献")
            with mock.patch.object(runtime_switches, "ARTICLE_TAGS", False):
                switched_off = self.export(self.owner, task_id, with_tags=True)
            self.assertEqual(switched_off, plain, "开关关着时带上参数和不带相同")
            self.assertEqual(csv_rows(switched_off)[0], list(DECISION_COLUMNS))
            self.assertNotIn("tags", header)
            saved = self.decide(self.owner, task_id, "SR01", tags="old, free text")
            self.assertEqual(saved.status_code, 200)
            kept = self.export(self.owner, task_id)
            self.assertNotIn("tags", csv_rows(kept)[0])
            self.assertNotIn(b"old, free text", kept)

    def test_no_tag_groups_means_no_extra_columns(self):
        with self._mode("desktop"):
            task_id = self.new_task("no-groups")
            keys = self.keys(self.owner, task_id, 2)
            self.decide(self.owner, task_id, keys[0])
            plain = self.export(self.owner, task_id)
            tagged = self.export(self.owner, task_id, with_tags=True)
            self.assertEqual(tagged, plain, "一个标签组都没建过：加参数也不加列")
            self.assertEqual(csv_rows(tagged)[0], list(DECISION_COLUMNS))

    # =====================================================================
    # 带上参数：列名、顺序、取值、合并写法
    # =====================================================================
    def test_export_with_tag_columns_and_summary(self):
        with self._mode("desktop"):
            task_id, keys, columns = self.tagged_task("with-tags")
            plain = self.export(self.owner, task_id)
            tagged = self.export(self.owner, task_id, with_tags=True)
            header, *rows = csv_rows(tagged)
            self.assertEqual(header, list(DECISION_COLUMNS) + columns,
                             "基础列原样在前，其后每个标签一列 0/1，最后一列合并写法")
            self.assertEqual([row[0] for row in rows], ["SR01", "SR02", "SR03"],
                             "没做决定的文献不在文件里（SR04 打过标签但没决定）")
            self.assertEqual([row[-5:-1] for row in rows], [
                ["1", "0", "1", "0"],
                ["0", "0", "0", "0"],
                ["0", "1", "0", "0"],
            ])
            self.assertEqual([row[-1] for row in rows],
                             ["研究设计:RCT；用途:重点", "", "研究设计:队列"])
            plain_rows = csv_rows(plain)[1:]
            self.assertEqual([row[:len(DECISION_COLUMNS)] for row in rows], plain_rows,
                             "带标签时基础列的取值和不带时逐格相同")
            self.assertNotIn("SR04", tagged.decode("utf-8-sig"))
            # 停用且没标记的标签（背景）不出列；打过的停用标签（队列）保留。
            self.assertIn("标签_study_design_队列", header)
            self.assertNotIn("标签_用途_背景", ",".join(header))
            # 同一个文献键在 0/1 列和合并写法里说的是同一件事。
            self.assertEqual(rows[0][-1], "研究设计:RCT；用途:重点")
            self.assertEqual(rows[2][-1], "研究设计:队列")

    def test_stage2_export_with_tag_columns(self):
        with self._mode("desktop"):
            task_id, keys, columns = self.tagged_task("stage2")
            # 复筛：把两篇纳入的文献再纳入一次（复筛导出只含复筛做过的决定）。
            self.decide(self.owner, task_id, keys[0], stage="fulltext")
            self.decide(self.owner, task_id, keys[2], stage="fulltext")
            plain = self.export(self.owner, task_id, stage="stage2")
            self.assertEqual(csv_rows(plain)[0], list(DECISION_COLUMNS),
                             "复筛不带参数：表头正好是基础列")
            self.assertEqual([row[0] for row in csv_rows(plain)[1:]], ["SR01", "SR03"])
            tagged = self.export(self.owner, task_id, with_tags=True, stage="stage2")
            header, *rows = csv_rows(tagged)
            self.assertEqual(header, list(DECISION_COLUMNS) + columns)
            self.assertEqual([row[-5:-1] for row in rows], [
                ["1", "0", "1", "0"],
                ["0", "1", "0", "0"],
            ])
            self.assertEqual([row[-1] for row in rows],
                             ["研究设计:RCT；用途:重点", "研究设计:队列"])

    def test_deactivated_group_uses_the_same_column_rule(self):
        with self._mode("desktop"):
            task_id = self.new_task("group-off")
            design = self.make_group(self.owner, task_id, "研究设计", tags=["RCT", "队列"])
            rct, cohort = (tag["tag_id"] for tag in design["tags"])
            keys = self.keys(self.owner, task_id, 2)
            self.decide(self.owner, task_id, keys[0])
            self.put_marks(self.owner, task_id, keys[0], add=[rct])
            # 组停用：有标记的标签保留列，没标记的不出列。
            self.patch(self.owner, task_id, f"groups/{design['group_id']}", {"active": False})
            tagged = self.export(self.owner, task_id, with_tags=True)
            header, *rows = csv_rows(tagged)
            self.assertEqual(header[len(DECISION_COLUMNS):], ["标签_研究设计_RCT", "标签"],
                             "组停用后没标记的标签不出列，有标记的保留")
            self.assertEqual(rows[0][len(DECISION_COLUMNS):], ["1", "研究设计:RCT"])
            # 组恢复：没标记的标签又有列了。
            self.patch(self.owner, task_id, f"groups/{design['group_id']}", {"active": True})
            again = self.export(self.owner, task_id, with_tags=True)
            header_again, *rows_again = csv_rows(again)
            self.assertEqual(header_again[len(DECISION_COLUMNS):],
                             ["标签_研究设计_RCT", "标签_研究设计_队列", "标签"])
            self.assertEqual(rows_again[0][len(DECISION_COLUMNS):len(DECISION_COLUMNS)+2], ["1", "0"])

    def test_formula_prefix_names_are_escaped(self):
        with self._mode("desktop"):
            task_id = self.new_task("formula")
            group = self.make_group(self.owner, task_id, "=组", export_name="=desc",
                                    tags=["=标记"])
            tag = group["tags"][0]["tag_id"]
            keys = self.keys(self.owner, task_id, 1)
            self.decide(self.owner, task_id, keys[0])
            self.put_marks(self.owner, task_id, keys[0], add=[tag])
            tagged = self.export(self.owner, task_id, with_tags=True)
            header, *rows = csv_rows(tagged)
            self.assertEqual(header[len(DECISION_COLUMNS):], ["标签_=desc_=标记", "标签"],
                             "列名以 = 开头的组导出名 / 标签名原样拼进固定前缀之后")
            self.assertEqual(rows[0][-1], "'=组:=标记",
                             "合并写法以 = 开头时照防公式规矩加撇前缀")

    def test_columns_that_would_share_a_name_are_told_apart(self):
        """导出名全任务不重复、标签名组内不重复，拼起来仍可能同名：后一列加序号。"""
        with self._mode("desktop"):
            task_id = self.new_task("collision")
            first = self.make_group(self.owner, task_id, "甲", export_name="x",
                                    tags=["y_z", "y_z (2)"])
            second = self.make_group(self.owner, task_id, "乙", export_name="x_y", tags=["z"])
            first_tag, numbered_tag, second_tag = (tag["tag_id"] for tag in
                                                   first["tags"] + second["tags"])
            keys = self.keys(self.owner, task_id, 1)
            self.decide(self.owner, task_id, keys[0])
            self.put_marks(self.owner, task_id, keys[0], add=[first_tag])
            header, *rows = csv_rows(self.export(self.owner, task_id, with_tags=True))
            self.assertEqual(header[len(DECISION_COLUMNS):], ["标签_x_y_z", "标签_x_y_z (2)", "标签_x_y_z (3)", "标签"],
                             "三个标签拼出来是两个名字：同名的后出现的加序号，序号接着往后数")
            self.assertEqual(len(header), len(set(header)), "表头里没有重复的列名")
            self.assertEqual(rows[0][len(DECISION_COLUMNS):], ["1", "0", "0", "甲:y_z"],
                             "打了「甲:y_z」：是第一列，不是同名的第三列")
            self.put_marks(self.owner, task_id, keys[0], add=[numbered_tag, second_tag])
            header_again, *rows_again = csv_rows(self.export(self.owner, task_id, with_tags=True))
            self.assertEqual(header_again, header, "列名每次导出都一样")
            self.assertEqual(rows_again[0][len(DECISION_COLUMNS):], ["1", "1", "1", "甲:y_z；甲:y_z (2)；乙:z"])

    def test_a_damaged_mark_table_is_a_503_not_a_server_error(self):
        """本人库里的标记表结构不对：带上标签时照标签接口的口径回 503，不带参数照常。"""
        with self._mode("desktop"):
            task_id, _keys, _columns = self.tagged_task("damaged")
            with closing(sqlite3.connect(self.library(task_id, self.owner))) as conn, conn:
                conn.execute("DROP TABLE article_tag_marks")
                conn.execute("CREATE TABLE article_tag_marks (wrong TEXT)")
            plain = self.call(self.owner, "GET", f"/api/tasks/{task_id}/export/decisions")
            self.assertEqual(plain.status_code, 200, plain.text[:300])
            for route in ("decisions", "stage2"):
                response = self.call(self.owner, "GET", f"/api/tasks/{task_id}/export/{route}",
                                     params={"with_tags": "true"})
                self.assertEqual(response.status_code, 503, response.text[:300])
                self.assertEqual({key: response.json()["detail"][key] for key in
                                  ("error_code", "message_key", "message")},
                                 {"error_code": "article_tags_unavailable",
                                  "message_key": "article_tags.unavailable",
                                  "message": "文献标签暂时不可用，请稍后重试。"})

    # =====================================================================
    # 团队任务：各人导出各人的
    # =====================================================================
    def test_team_members_export_their_own_tags(self):
        task_id = self.team_of_two("team-export")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点", "OnlyC"])
        focus, only_c = use["tags"][0]["tag_id"], use["tags"][1]["tag_id"]
        keys = self.keys(self.b, task_id, 2)
        self.decide(self.b, task_id, keys[0])
        self.decide(self.c, task_id, keys[0])
        self.put_marks(self.b, task_id, keys[0], add=[focus])
        self.put_marks(self.c, task_id, keys[0], add=[only_c])
        self.patch(self.owner, task_id, f"tags/{only_c}", {"active": False})
        mine = self.export(self.b, task_id, with_tags=True)
        header, *rows = csv_rows(mine)
        self.assertEqual(header, list(DECISION_COLUMNS) + ["标签_用途_重点", "标签"],
                         "停用且本人没有标记的标签不出列（哪怕别人带着它）")
        self.assertNotIn("OnlyC", mine.decode("utf-8-sig"), "回应里搜不到别人用过的标签名")
        self.assertEqual(rows[0][len(DECISION_COLUMNS):len(DECISION_COLUMNS)+2], ["1", "用途:重点"])
        theirs = self.export(self.c, task_id, with_tags=True)
        header_c, *rows_c = csv_rows(theirs)
        self.assertEqual(header_c, list(DECISION_COLUMNS) + ["标签_用途_重点", "标签_用途_OnlyC", "标签"])
        self.assertEqual(rows_c[0][-3:], ["0", "1", "用途:OnlyC"],
                         "本人导出的是自己的标记：重点没打是 0，OnlyC 打了是 1")
        owner_plain = self.export(self.owner, task_id)
        self.assertEqual(csv_rows(owner_plain)[0], list(DECISION_COLUMNS),
                         "负责人不带参数时不变（负责人没做过决定，只有表头）")

    def test_naming_another_screener_is_refused_with_and_without_tags(self):
        """标签只对自己可见：负责人、裁决员、别的成员都不能指名导出别人的决定。"""
        task_id = self.team_of_two("team-named")
        self.invite(task_id, self.judge, role="reconciler", business="reconciler")
        use = self.make_group(self.owner, task_id, "用途", tags=["重点"])
        focus = use["tags"][0]["tag_id"]
        keys = self.keys(self.b, task_id, 1)
        self.decide(self.b, task_id, keys[0])
        self.put_marks(self.b, task_id, keys[0], add=[focus])
        for route in ("decisions", "stage2"):
            for who in (self.owner, self.judge, self.c):
                for with_tags in (None, "true"):
                    params = {"screener": self.b.username}
                    if with_tags:
                        params["with_tags"] = with_tags
                    response = self.call(who, "GET", f"/api/tasks/{task_id}/export/{route}",
                                         params=params)
                    self.assertEqual(response.status_code, 403,
                                     (who.username, route, with_tags, response.text[:300]))
                    self.assertNotIn("标签", response.text)
        # 本人指名自己照常，文件里是自己的标签。
        mine = self.export(self.b, task_id, with_tags=True)
        self.assertEqual(csv_rows(mine)[1][len(DECISION_COLUMNS):len(DECISION_COLUMNS)+2], ["1", "用途:重点"])

    # =====================================================================
    # 导回来：标签列被忽略，决定照常，标记不变
    # =====================================================================
    def test_reimport_ignores_tag_columns_and_keeps_marks(self):
        with self._mode("desktop"):
            task_id, keys, _columns = self.tagged_task("reimport")
            self.decide(self.owner, task_id, keys[0], tags="old, free text")
            tagged = self.export(self.owner, task_id, with_tags=True)
            self.assertEqual(len(csv_rows(tagged)) - 1, 3)
            library = self.library(task_id, self.owner)
            marks_before = rows_of(library, "article_tag_marks")
            decisions_before = [row[:6] for row in rows_of(library, "decisions")]
            # 合并上传：带标签列的文件能解析、能合并（第二份把 SR02 改成纳入，
            # 避免撞上「决策包内容相同」的重复检查；标签列对合并没有影响）。
            variant = self._flip_sr02(tagged)
            merged = self.call(self.owner, "POST", "/api/merge/decisions",
                               files=[("files", ("one.csv", tagged, "text/csv")),
                                      ("files", ("two.csv", variant, "text/csv"))])
            self.assertEqual(merged.status_code, 200, merged.text[:300])
            self.assertEqual(merged.json()["summary"]["n_total"], 3)
            # 决策回导：标签列被忽略，决定照常恢复，标记一个不变。
            restored = import_decisions_csv(library, self._temp_csv(tagged))
            self.assertEqual(restored, 3, "恢复的决策条数")
            self.assertEqual(rows_of(library, "article_tag_marks"), marks_before,
                             "回导之后标记一个字节没变")
            self.assertEqual([row[:6] for row in rows_of(library, "decisions")],
                             decisions_before, "决定的业务字段照 CSV 原样恢复")
            with read_only(library) as conn:
                columns = [column[1] for column in conn.execute("PRAGMA table_info(decisions)")]
            self.assertIn("tags", columns, "兼容列保留为空")
            with read_only(library) as conn:
                self.assertFalse(conn.execute("SELECT 1 FROM decisions WHERE tags != ''").fetchone())

    # -- 小工具 ---------------------------------------------------------------
    @staticmethod
    def _temp_csv(data: bytes) -> Path:
        path = Path(tempfile.mkdtemp(prefix="tag_export_reimport_")) / "tagged.csv"
        path.write_bytes(data)
        return path

    @staticmethod
    def _flip_sr02(data: bytes) -> bytes:
        """同一批决定里把 SR02 的决定改成纳入（让两份决策包内容不同）。"""
        import io as io_mod

        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        for row in rows[1:]:
            if row[0] == "SR02":
                row[2] = "include"
                row[3] = ""
        buffer = io_mod.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerows(rows)
        return b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")


if __name__ == "__main__":
    unittest.main()
