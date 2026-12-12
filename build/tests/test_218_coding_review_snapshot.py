# -*- coding: utf-8 -*-
"""编码核对台取数接口（POST /api/tasks/{task_id}/coding/review/snapshot）。

真实接口、服务器模式，钉住十二件事：

1. 取数把每位编码员当前填的值各抄一份进团队共享库；记录的字段编号是
   负责人库里的数字编号（对应关系里的稳定编号先换算成数字编号）；
2. 再取一次不增记录（updated=0、unchanged=原来的格数）；编码员改了值
   再取，那一格版本加一、旧版成为历史（updated=1）；
3. 权限：编码员 403、未登录 401、无关账号 403；成员核对员的仲裁授权被
   撤销后 403 且共享库零写入；
4. 非团队任务 400 ``coding_review_team_only``；没有可取的编码员 400
   ``coding_review_no_coders``，共享库零写入；
5. 分批：101 篇、省略 item_keys → 开两个写窗口，每窗 ≤100 篇，合起来
   不重不漏；
6. item_keys：只取点名的文献，别的一格不写；101 个 422、空列表 422、
   空串 400；重复的键只算一次；
7. 角色没配置/冲突的参与者列进 skipped_members；一位编码员的库换成不
   是数据库的字节 → 他在规划里进 skipped_members（library_unavailable），
   没有要写的行时整趟照常 200；真要开写窗口时团队写门先把关（任一
   参与者的库坏 → 整扇写窗 fail-closed，现有规矩），库修好后照常取完；
8. 从没打开过任务的编码员：他的库文件不被读、也不被创建；
9. 编码员清空的格只报不写（cleared），共识库旧记录原样留着；
10. 负责人改了必填字段的选项再取 → 该列进 skipped（definition_changed），
    零新记录；
11. 请求编号：同号同内容重试回原结果不增记录；同号不同内容被拒；编号
    不是 UUID 回 400；
12. 文献队列为空 → 200 全 0，不带回执响应头。

数据全部用产品的真实接口造：真实建队、真实开编码链、字段由负责人经
真实接口建（编码员按团队惯例各自建自己的同名同定义字段，对应关系按
定义匹配）、编码员的值经编码页保存用的真实接口写入各自的库。断言直接
查共享库计数；各用例用不同题录键，互不串数。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_coding_review_snapshot_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_workflow as wf  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen import team_flow_receipts as receipts  # noqa: E402
from coscreen import team_terminal_facts as tf  # noqa: E402
from coscreen import team_terminal_registry as tr  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B = "rf218snapown", "rf218snapda", "rf218snapdb"
MEMBER_R, MEMBER_C, MEMBER_D, MEMBER_E = "rf218snapr", "rf218snapc", "rf218snapd", "rf218snape"
OUTSIDER = "rf218snapout"
PASSWORD = "Coding-Snapshot-218"

TEAM_ONLY_ZH = "编码核对只在团队任务里提供。"
NO_CODERS_ZH = "团队里还没有编码员，没有可以取的编码。"
NOT_A_UUID = "not-a-request-id"

#: 主队的字段清单（负责人经真实接口建；编码员各建一份同定义的）。
DIM_SPECS = [
    ("choice", {"name": "研究设计218", "dtype": "choice", "options": ["RCT", "队列研究"]}),
    ("multi", {"name": "人群218", "dtype": "choice", "options": ["成人", "儿童", "老年"],
               "multi_select": True}),
    ("numeric", {"name": "样本量218", "dtype": "numeric", "unit": "人"}),
    ("text", {"name": "备注218", "dtype": "text"}),
]
#: 编码页保存的取值（文字形状：单选写选项、多选用分隔符连接、数值写数字）。
FILLS = {"choice": "RCT", "multi": "成人|儿童", "numeric": "12.5", "text": "alpha-218"}


class CodingReviewSnapshotTests(unittest.TestCase):
    """真实建队（业务角色单选 + 真实 source 登记 + 编码链开闸），零 mock（除分批计数）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B, MEMBER_R, MEMBER_C, MEMBER_D, MEMBER_E, OUTSIDER):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls.main = cls._build_team(
            "rf218-snapshot-main", [CODER_A, CODER_B],
            ("S1", "S2", "S3", "T1", "T2", "CL1", "DE1"))
        # 成员核对员（非属主）：他的仲裁授权可以被撤销。
        owner_uid = cls.users[OWNER]["user_id"]
        collab_mod.grant_role(cls.main["collab_path"], actor_user_id=owner_uid,
                              user_id=cls.users[MEMBER_R]["user_id"],
                              role="reconciler", task_id=cls.main["task_id"])
        collab_mod.set_business_role(
            cls.main["collab_path"], actor_user_id=owner_uid,
            user_id=cls.users[MEMBER_R]["user_id"], business_role="reconciler",
            task_id=cls.main["task_id"])
        cls._create_dims(cls.main)
        cls._decide_all(cls.main, ("S1", "S2", "S3", "T1", "T2", "CL1", "DE1"),
                        [CODER_A, CODER_B])
        cls._require_choice_field(cls.main)
        for key in ("S1", "S2", "S3"):
            for name in (CODER_A, CODER_B):
                for dim_key, value in FILLS.items():
                    cls._save_value(cls.main, name, key, dim_key, value)
        for key in ("CL1", "DE1"):
            cls._save_value(cls.main, CODER_A, key, "choice", FILLS["choice"])
        cls.rater_a = str(cls.users[CODER_A]["user_id"])
        cls.rater_b = str(cls.users[CODER_B]["user_id"])
        cls.choice_field = str(cls.main["dims"][OWNER]["choice"])

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _headers(cls, name: str, request_id: str | None = None) -> dict:
        headers = cls._auth(name)
        if request_id is not None:
            headers["X-Request-ID"] = request_id
        return headers

    # ------------------------------------------------------------------
    # 搭建：真实建队 / 建字段 / 开编码链 / 编码页保存
    # ------------------------------------------------------------------
    @classmethod
    def _build_team(cls, task_name: str, coder_names: list[str], keys: tuple[str, ...],
                    *, member_dbs: bool = True) -> dict:
        from custom_backend import team_source_lifecycle as tsl

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        response = cls.client.post("/api/tasks", json={"name": task_name},
                                   headers=cls._auth(OWNER))
        assert response.status_code == 201, response.text
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, DATA_DIR)
        task_dir = info.dir
        collab_path = collab_mod.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab_mod.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab_mod.set_business_role(
            collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=task_id)
        slug = tasks_mod.slugify_screener
        user_db = {OWNER: task_dir / f"{slug(owner['username'])}.db"}
        for name in coder_names:
            uid = cls.users[name]["user_id"]
            user_db[name] = task_dir / f"{slug(cls.users[name]['username'])}.db"
            collab_mod.grant_role(collab_path, actor_user_id=owner_uid,
                                  user_id=uid, role="coder", task_id=task_id)
            collab_mod.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=task_id)
        if member_dbs:
            for name, path in user_db.items():
                db_mod.init_db(path)
                wf.migrate(path)
                tf.prepare_team_terminal_facts(path)
                receipts.prepare_team_flow_receipts(path)
                conn = sqlite3.connect(str(path), timeout=15)
                try:
                    conn.execute("PRAGMA foreign_keys=ON")
                    uid = cls.users[name]["user_id"]
                    if name != OWNER:
                        conn.execute(
                            "INSERT INTO team_vote_revision_meta (singleton, format_version,"
                            " library_id, seeded_stage1, seeded_stage2, advances)"
                            " VALUES (1, 2, ?, 0, 0, 0)"
                            " ON CONFLICT(singleton) DO UPDATE SET"
                            " library_id=excluded.library_id", ("%032x" % uid,))
                    conn.executemany(
                        "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
                        " VALUES (?, ?, NULL, ?)",
                        [(key, f"Study {key}", index) for index, key in enumerate(keys)])
                    if name == OWNER:
                        conn.execute(
                            "UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
                    conn.commit()
                finally:
                    conn.close()
        else:
            # 轻量队（不保存任何编码值）：负责人库仍要建，取队列只读它。
            path = user_db[OWNER]
            db_mod.init_db(path)
            wf.migrate(path)
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "create_task must register the team protocol row"
        instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        for name in coder_names if member_dbs else []:
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(collab_path), timeout=15)
            try:
                writer.row_factory = sqlite3.Row
                writer.execute("BEGIN IMMEDIATE")
                tr.register_source_on(
                    writer, task_instance_id=instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-snap-{task_name}-{name}")
                writer.commit()
            finally:
                writer.close()
        return {"task_id": task_id, "collab_path": collab_path, "user_db": user_db,
                "coders": list(coder_names), "dims": {}}

    @classmethod
    def _create_dims(cls, team: dict, specs=DIM_SPECS) -> None:
        """负责人经真实接口建字段；编码员按团队惯例各自建同定义的私有字段。"""
        for name in [OWNER] + team["coders"]:
            created = {}
            for dim_key, payload in specs:
                response = cls.client.post(
                    f"/api/tasks/{team['task_id']}/coding/dimensions",
                    json=payload, headers=cls._auth(name))
                assert response.status_code == 201, (name, dim_key, response.text)
                created[dim_key] = response.json()["id"]
            team["dims"][name] = created

    @classmethod
    def _require_choice_field(cls, team: dict) -> None:
        """把单选字段登记成必填证据字段（definition_changed 的前提）。"""
        response = cls.client.get(
            f"/api/tasks/{team['task_id']}/coding/dimensions", headers=cls._auth(OWNER))
        assert response.status_code == 200, response.text
        local_id = team["dims"][OWNER]["choice"]
        stable = next(d["field_id"] for d in response.json()["dimensions"]
                      if d["id"] == local_id)
        settings = cls.client.get(
            f"/api/tasks/{team['task_id']}/workflow-settings", headers=cls._auth(OWNER))
        assert settings.status_code == 200, settings.text
        payload = settings.json()
        saved = cls.client.put(
            f"/api/tasks/{team['task_id']}/workflow-settings",
            json={"evidence_required_field_ids": [stable],
                  "expected_version": payload["version"],
                  "stages": payload["stages"]},
            headers=cls._auth(OWNER))
        assert saved.status_code == 200, saved.text

    @classmethod
    def _decide_all(cls, team: dict, keys, coder_names) -> None:
        """编码员把每个键的筛选两阶段都投成纳入，编码链开闸。"""
        for key in keys:
            for name in coder_names:
                screen = cls.client.post(
                    f"/api/tasks/{team['task_id']}/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert screen.status_code == 200, (name, key, screen.text)
            for name in coder_names:
                fulltext = cls.client.post(
                    f"/api/tasks/{team['task_id']}/stage2/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert fulltext.status_code == 200, (name, key, fulltext.text)

    @classmethod
    def _save_value(cls, team: dict, name: str, key: str, dim_key: str, value: str) -> dict:
        """编码页保存用的那个真实接口：把值写进这位编码员自己的库。"""
        saved = cls.client.post(
            f"/api/tasks/{team['task_id']}/coding/values",
            json={"draft": False, "dim_id": team["dims"][name][dim_key],
                  "zotero_key": key, "value": value},
            headers=cls._auth(name))
        assert saved.status_code == 200, (name, key, dim_key, saved.text)
        return saved

    @classmethod
    def _snapshot(cls, team: dict, name: str = OWNER, body: dict | None = None,
                  request_id: str | None = None):
        return cls.client.post(
            f"/api/tasks/{team['task_id']}/coding/review/snapshot",
            json=body if body is not None else {},
            headers=cls._headers(name, request_id))

    def rater_count(self, team: dict) -> int:
        with closing(sqlite3.connect(str(team["collab_path"]))) as conn:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name='coding_rater_records'").fetchone()
            if row is None:
                return 0
            return conn.execute("SELECT COUNT(*) FROM coding_rater_records").fetchone()[0]

    def records(self, key: str, field_key: str, rater_id: str | None = None) -> list[dict]:
        params = {"item_key": key, "field_key": field_key}
        if rater_id is not None:
            params["rater_id"] = rater_id
        response = self.client.get(
            f"/api/tasks/{self.main['task_id']}/coding/records",
            params=params, headers=self._auth(OWNER))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["records"]

    # ------------------------------------------------------------------
    # 1-3：抄值、幂等、改值出新版本
    # ------------------------------------------------------------------
    def test_01_fetch_copies_every_coder_cell_with_numeric_field_ids(self):
        before = self.rater_count(self.main)
        response = self._snapshot(self.main)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 26, body)
        self.assertEqual(body["unchanged"], 0)
        self.assertEqual(body["skipped"], [])
        self.assertEqual(body["cleared"], [])
        self.assertEqual(body["skipped_members"], [])
        self.assertIsInstance(body["took_ms"], int)
        self.assertGreaterEqual(body["took_ms"], 0)
        coders = {c["rater_id"]: c["name"] for c in body["coders"]}
        self.assertEqual(coders, {self.rater_a: CODER_A, self.rater_b: CODER_B})
        self.assertIn("X-Request-Id", response.headers)
        self.assertIn("X-Receipt-Id", response.headers)
        # 共享库里每人每格一条最新版；字段编号是负责人库里的数字编号。
        self.assertEqual(self.rater_count(self.main), before + 26)
        shapes = {"choice": "RCT", "multi": ["成人", "儿童"], "numeric": 12.5,
                  "text": "alpha-218"}
        for dim_key, expected in shapes.items():
            field_key = str(self.main["dims"][OWNER][dim_key])
            records = self.records("S1", field_key)
            self.assertEqual(len(records), 2, (dim_key, records))
            for record in records:
                self.assertIn(record["rater_id"], (self.rater_a, self.rater_b))
                self.assertEqual(record["field_key"], field_key)
                self.assertEqual(record["value"], expected)
            if dim_key == "multi":
                self.assertIsInstance(records[0]["value"], list)

    def test_02_refetch_writes_nothing_and_counts_unchanged(self):
        before = self.rater_count(self.main)
        response = self._snapshot(self.main)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 0)
        self.assertEqual(body["unchanged"], 26)
        self.assertEqual(self.rater_count(self.main), before,
                         "refetch must not add records")

    def test_03_changed_cell_gets_new_version_and_old_is_history(self):
        self._save_value(self.main, CODER_A, "S1", "choice", "队列研究")
        before = self.rater_count(self.main)
        response = self._snapshot(self.main)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 1)
        self.assertEqual(body["unchanged"], 25)
        self.assertEqual(self.rater_count(self.main), before + 1)
        records = self.records("S1", self.choice_field, self.rater_a)
        self.assertEqual([r["version"] for r in records], [1, 2])
        self.assertEqual(records[0]["value"], "RCT")
        self.assertEqual(records[1]["value"], "队列研究")

    # ------------------------------------------------------------------
    # 4：权限
    # ------------------------------------------------------------------
    def test_04_permissions_and_revoked_reconciler(self):
        before = self.rater_count(self.main)
        denied = self._snapshot(self.main, name=CODER_A)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(self.rater_count(self.main), before)
        anonymous = self.client.post(
            f"/api/tasks/{self.main['task_id']}/coding/review/snapshot", json={})
        self.assertEqual(anonymous.status_code, 401, anonymous.text)
        stranger = self._snapshot(self.main, name=OUTSIDER)
        self.assertEqual(stranger.status_code, 403, stranger.text)
        self.assertEqual(self.rater_count(self.main), before)
        # 成员核对员能取数；他的仲裁授权被撤销后 403 且零写入。
        member = self._snapshot(self.main, name=MEMBER_R, body={"item_keys": ["S1"]})
        self.assertEqual(member.status_code, 200, member.text)
        self.assertEqual(member.json()["updated"], 0)
        self.assertEqual(member.json()["unchanged"], 8)
        owner_uid = self.users[OWNER]["user_id"]
        collab_mod.revoke_role(self.main["collab_path"], actor_user_id=owner_uid,
                               user_id=self.users[MEMBER_R]["user_id"],
                               role="reconciler", task_id=self.main["task_id"])
        revoked = self._snapshot(self.main, name=MEMBER_R, body={"item_keys": ["S1"]})
        self.assertEqual(revoked.status_code, 403, revoked.text)
        self.assertEqual(self.rater_count(self.main), before,
                         "revoked reconciler must not write")

    # ------------------------------------------------------------------
    # 5：非团队任务 / 没有编码员
    # ------------------------------------------------------------------
    def test_05_personal_task_and_team_without_coders(self):
        before = self.rater_count(self.main)
        created = self.client.post("/api/tasks", json={"name": "rf218-snapshot-personal"},
                                   headers=self._auth(OWNER))
        self.assertEqual(created.status_code, 201, created.text)
        personal = created.json()["task_id"]
        alone = self.client.post(
            f"/api/tasks/{personal}/coding/review/snapshot", json={},
            headers=self._auth(OWNER))
        self.assertEqual(alone.status_code, 400, alone.text)
        detail = alone.json()["detail"]
        self.assertEqual(detail["error_code"], "coding_review_team_only")
        self.assertEqual(detail["message_key"], "coding.review_team_only")
        self.assertEqual(detail["message"], TEAM_ONLY_ZH)
        self.assertEqual(detail["details"],
                         "Coding review is only available in team tasks.")
        # 团队里两位编码员的角色都被撤掉 → 400 no_coders，共享库零写入。
        team = self._build_team("rf218-snapshot-nocoders", [CODER_A, CODER_B], (),
                                member_dbs=False)
        owner_uid = self.users[OWNER]["user_id"]
        for name in (CODER_A, CODER_B):
            collab_mod.revoke_role(team["collab_path"], actor_user_id=owner_uid,
                                   user_id=self.users[name]["user_id"],
                                   role="coder", task_id=team["task_id"])
        refused = self._snapshot(team)
        self.assertEqual(refused.status_code, 400, refused.text)
        detail = refused.json()["detail"]
        self.assertEqual(detail["error_code"], "coding_review_no_coders")
        self.assertEqual(detail["message_key"], "coding.review_no_coders")
        self.assertEqual(detail["message"], NO_CODERS_ZH)
        self.assertEqual(detail["details"],
                         "The team has no coders yet, so there are no coding values to fetch.")
        self.assertEqual(self.rater_count(team), 0)
        self.assertEqual(self.rater_count(self.main), before)

    # ------------------------------------------------------------------
    # 6：分批
    # ------------------------------------------------------------------
    def test_06_batching_101_items_open_two_windows(self):
        keys = tuple(f"BP{index:03d}" for index in range(1, 102))
        team = self._build_team("rf218-snapshot-batch", [CODER_A], keys)
        self._create_dims(team, specs=[DIM_SPECS[3]])
        self._decide_all(team, keys, [CODER_A])
        for key in keys:
            self._save_value(team, CODER_A, key, "text", "batch-218")
        runtime = app.state.review_workflow
        actor = {"user_id": self.users[OWNER]["user_id"],
                 "username": self.users[OWNER]["username"]}
        queue = runtime.queue(team["task_id"], actor, "coding")
        expected = [row["zotero_key"] for row in queue["queue"]]
        self.assertEqual(len(expected), 101)
        with mock.patch.object(runtime, "mutate", wraps=runtime.mutate) as spy:
            response = self._snapshot(team)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 101)
        self.assertEqual(body["unchanged"], 0)
        self.assertEqual(spy.call_count, 2, "101 items must open exactly two windows")
        windows = [list(call.kwargs["item_keys"]) for call in spy.call_args_list]
        for window in windows:
            self.assertLessEqual(len(window), 100)
        self.assertEqual(windows, [expected[:100], expected[100:]],
                         "windows follow the queue order, 100 per window")
        merged = sum(windows, [])
        self.assertEqual(sorted(merged), sorted(expected))
        self.assertEqual(len(merged), len(set(merged)), "no overlaps, no gaps")

    # ------------------------------------------------------------------
    # 7：带 item_keys
    # ------------------------------------------------------------------
    def test_07_explicit_item_keys(self):
        for key in ("T1", "T2"):
            for name in (CODER_A, CODER_B):
                for dim_key, value in FILLS.items():
                    self._save_value(self.main, name, key, dim_key, value)
        before = self.rater_count(self.main)
        named = self._snapshot(self.main, body={"item_keys": ["T1"]})
        self.assertEqual(named.status_code, 200, named.text)
        self.assertEqual(named.json()["updated"], 8)
        self.assertEqual(named.json()["unchanged"], 0)
        self.assertEqual(self.rater_count(self.main), before + 8)
        self.assertEqual(self.records("T2", str(self.main["dims"][OWNER]["text"])), [],
                         "unlisted items must not be fetched")
        # 重复的键只算一次。
        deduped = self._snapshot(self.main, body={"item_keys": ["T2", "T2"]})
        self.assertEqual(deduped.status_code, 200, deduped.text)
        self.assertEqual(deduped.json()["updated"], 8)
        self.assertEqual(deduped.json()["unchanged"], 0)
        self.assertEqual(self.rater_count(self.main), before + 16)
        too_many = self._snapshot(
            self.main, body={"item_keys": [f"X{index}" for index in range(101)]})
        self.assertEqual(too_many.status_code, 422, too_many.text)
        empty = self._snapshot(self.main, body={"item_keys": []})
        self.assertEqual(empty.status_code, 422, empty.text)
        blank = self._snapshot(self.main, body={"item_keys": [""]})
        self.assertEqual(blank.status_code, 400, blank.text)
        # 点名一篇没人填过的文献：什么都不写，也不带回执响应头。
        quiet = self._snapshot(self.main, body={"item_keys": ["ZZZ"]})
        self.assertEqual(quiet.status_code, 200, quiet.text)
        self.assertEqual(quiet.json()["updated"], 0)
        self.assertEqual(quiet.json()["unchanged"], 0)
        self.assertNotIn("X-Receipt-Id", quiet.headers)

    # ------------------------------------------------------------------
    # 8：角色没配置 / 角色冲突 / 库坏了
    # ------------------------------------------------------------------
    def test_08_unconfigured_conflict_and_corrupt_library(self):
        team = self.main
        owner_uid = self.users[OWNER]["user_id"]
        # 参与者 C：所选仲裁授权被撤销、只剩编码授权 → 有效角色未配置。
        c_uid = self.users[MEMBER_C]["user_id"]
        collab_mod.grant_role(team["collab_path"], actor_user_id=owner_uid,
                              user_id=c_uid, role="coder", task_id=team["task_id"])
        collab_mod.grant_role(team["collab_path"], actor_user_id=owner_uid,
                              user_id=c_uid, role="reconciler", task_id=team["task_id"])
        collab_mod.set_business_role(team["collab_path"], actor_user_id=owner_uid,
                                     user_id=c_uid, business_role="reconciler",
                                     task_id=team["task_id"])
        collab_mod.revoke_role(team["collab_path"], actor_user_id=owner_uid,
                               user_id=c_uid, role="reconciler", task_id=team["task_id"])
        # 参与者 E：同时持两种授权、未选择 → 角色冲突。
        e_uid = self.users[MEMBER_E]["user_id"]
        collab_mod.grant_role(team["collab_path"], actor_user_id=owner_uid,
                              user_id=e_uid, role="coder", task_id=team["task_id"])
        collab_mod.grant_role(team["collab_path"], actor_user_id=owner_uid,
                              user_id=e_uid, role="reconciler", task_id=team["task_id"])
        skipped = self._snapshot(team, body={"item_keys": ["S2"]})
        self.assertEqual(skipped.status_code, 200, skipped.text)
        members = {(m["rater_id"], m["reason"]) for m in skipped.json()["skipped_members"]}
        self.assertIn((str(c_uid), "role_unconfigured"), members)
        self.assertIn((str(e_uid), "role_conflict"), members)
        with closing(sqlite3.connect(str(team["collab_path"]))) as conn:
            raters = {row[0] for row in conn.execute(
                "SELECT DISTINCT rater_id FROM coding_rater_records").fetchall()}
        self.assertTrue(raters <= {self.rater_a, self.rater_b},
                        "skipped members' libraries must not be read")
        # 编码员 B 的库换成一段不是数据库的字节 → 他在规划里进 skipped_members
        # （library_unavailable），A 的规划结果不受影响；取数规划在写窗外，
        # 没有要写的行时整趟照常 200。
        b_db = team["user_db"][CODER_B]
        backup = b_db.read_bytes()
        try:
            b_db.write_bytes(b"this is not a database file")
            planned = self._snapshot(team, body={"item_keys": ["ZZZ"]})
            self.assertEqual(planned.status_code, 200, planned.text)
            body = planned.json()
            self.assertEqual(body["updated"], 0)
            members = {(m["rater_id"], m["reason"]) for m in body["skipped_members"]}
            self.assertIn((self.rater_b, "library_unavailable"), members)
            self.assertNotIn(self.rater_b, [c["rater_id"] for c in body["coders"]])
            self.assertIn(self.rater_a, [c["rater_id"] for c in body["coders"]])
            # 但只要真要开写窗口，团队写门先把关（现有 fail-closed 规矩）：
            # 任一参与者的库坏了，整扇写窗拒绝，一行都不写。
            before = self.rater_count(team)
            blocked = self._snapshot(team, body={"item_keys": ["S2"]})
            self.assertEqual(blocked.status_code, 503, blocked.text)
            self.assertEqual(self.rater_count(team), before)
        finally:
            b_db.write_bytes(backup)
        # 库修好后照常取完。
        restored = self._snapshot(team, body={"item_keys": ["S2"]})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["updated"], 0)
        self.assertEqual(restored.json()["unchanged"], 8)

    # ------------------------------------------------------------------
    # 9：从没打开过任务的编码员
    # ------------------------------------------------------------------
    def test_09_missing_store_is_never_read_or_created(self):
        team = self.main
        owner_uid = self.users[OWNER]["user_id"]
        d_uid = self.users[MEMBER_D]["user_id"]
        collab_mod.grant_role(team["collab_path"], actor_user_id=owner_uid,
                              user_id=d_uid, role="coder", task_id=team["task_id"])
        collab_mod.set_business_role(team["collab_path"], actor_user_id=owner_uid,
                                     user_id=d_uid, business_role="coder",
                                     task_id=team["task_id"])
        slug = tasks_mod.slugify_screener(self.users[MEMBER_D]["username"])
        d_db = team["user_db"][OWNER].parent / f"{slug}.db"
        self.assertFalse(d_db.is_file())
        files_before = {p.name for p in d_db.parent.iterdir()}
        response = self._snapshot(team, body={"item_keys": ["S1"]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 0)
        self.assertEqual(body["unchanged"], 8)
        self.assertFalse(d_db.is_file(), "the member's library must not be created")
        self.assertEqual({p.name for p in d_db.parent.iterdir()} - files_before, set())
        self.assertNotIn(str(d_uid), [c["rater_id"] for c in body["coders"]])
        self.assertNotIn(str(d_uid), [m["rater_id"] for m in body["skipped_members"]])

    # ------------------------------------------------------------------
    # 10：清空的格只报不写
    # ------------------------------------------------------------------
    def test_10_cleared_cell_reported_but_never_written(self):
        self._save_value(self.main, CODER_A, "CL1", "choice", "")
        before = self.rater_count(self.main)
        response = self._snapshot(self.main, body={"item_keys": ["CL1"]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["cleared"], [{"item_key": "CL1",
                                            "field_key": self.choice_field,
                                            "rater_id": self.rater_a}])
        self.assertEqual(body["updated"], 0)
        self.assertEqual(body["unchanged"], 0, "cleared cells count toward neither total")
        self.assertEqual(self.rater_count(self.main), before,
                         "a cleared cell must not add a record")
        records = self.records("CL1", self.choice_field)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["version"], 1)
        self.assertEqual(records[0]["value"], "RCT")

    # ------------------------------------------------------------------
    # 11：字段定义改了 → skipped，零新记录
    # ------------------------------------------------------------------
    def test_11_definition_change_skips_the_column(self):
        updated = self.client.put(
            f"/api/tasks/{self.main['task_id']}/coding/dimensions/"
            f"{self.main['dims'][OWNER]['choice']}",
            json={"options": ["RCT", "队列研究", "横断面研究"]},
            headers=self._auth(OWNER))
        self.assertEqual(updated.status_code, 200, updated.text)
        before = self.rater_count(self.main)
        response = self._snapshot(self.main, body={"item_keys": ["DE1"]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 0)
        self.assertEqual(self.rater_count(self.main), before, "no new records")
        skipped = [(s["item_key"], s["field_key"], s["rater_id"], s["reason"])
                   for s in body["skipped"]]
        self.assertIn(("DE1", self.choice_field, self.rater_a, "definition_changed"),
                      skipped)

    # ------------------------------------------------------------------
    # 12：请求编号
    # ------------------------------------------------------------------
    def test_12_request_id_replay_conflict_and_malformed(self):
        request_id = str(uuid.uuid4())
        before = self.rater_count(self.main)
        first = self._snapshot(self.main, body={"item_keys": ["S2"]},
                               request_id=request_id)
        self.assertEqual(first.status_code, 200, first.text)
        first_body = first.json()
        del first_body["took_ms"]
        self.assertEqual(self.rater_count(self.main), before)
        replay = self._snapshot(self.main, body={"item_keys": ["S2"]},
                                request_id=request_id)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.headers.get("X-Idempotent-Replay"), "true")
        replay_body = replay.json()
        del replay_body["took_ms"]
        self.assertEqual(replay_body, first_body,
                         "a replay must answer the original result")
        self.assertEqual(self.rater_count(self.main), before,
                         "same id must not add records")
        clash = self._snapshot(self.main, body={"item_keys": ["S3"]},
                               request_id=request_id)
        self.assertEqual(clash.status_code, 409, clash.text)
        self.assertEqual(clash.json()["detail"]["code"], "request_receipt_conflict")
        self.assertEqual(self.rater_count(self.main), before)
        malformed = self._snapshot(self.main, body={"item_keys": ["S3"]},
                                   request_id=NOT_A_UUID)
        self.assertEqual(malformed.status_code, 400, malformed.text)
        self.assertIn("X-Request-ID must be a UUID.", malformed.text)

    # ------------------------------------------------------------------
    # 13：空队列
    # ------------------------------------------------------------------
    def test_13_empty_queue_answers_all_zero_without_receipt_headers(self):
        team = self._build_team("rf218-snapshot-empty", [CODER_A, CODER_B], (),
                                member_dbs=False)
        response = self._snapshot(team)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["updated"], 0)
        self.assertEqual(body["unchanged"], 0)
        self.assertEqual(body["skipped"], [])
        self.assertEqual(body["cleared"], [])
        self.assertEqual(body["skipped_members"], [])
        self.assertEqual({c["rater_id"] for c in body["coders"]},
                         {self.rater_a, self.rater_b})
        self.assertNotIn("X-Receipt-Id", response.headers)


if __name__ == "__main__":
    unittest.main()
