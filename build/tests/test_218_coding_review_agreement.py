# -*- coding: utf-8 -*-
"""编码核对台一致率只读接口（两个人一组、一次算完所有字段）。

钉住六件事：

1. 两位编码员、三个字段（单选、多选、数值）：回一组，每个字段的
   ``n_paired`` / ``agreement_rate`` 正确；单选带 ``cohen_kappa`` 与
   ``kappa_status``；数值带 ``mean_absolute_difference``，容差为 0
   （12 和 12.5 算不一致）；
2. 同一组人、同一个字段，新接口的数和现有 ``POST …/coding/agreement``
   逐个相同（``n_paired`` / ``agreement_rate`` / ``cohen_kappa`` /
   ``mean_absolute_difference``）；
3. 三位编码员 → 三组；只有一位有记录的任务 → ``{"pairs": []}``；
4. 一位编码员没填的文献进他的 ``missing_by_rater``，不在另一位里；
5. 编码员调用 → 403；负责人（核对员）→ 200；
6. 现有 ``POST …/coding/agreement``（一次两个人、一个字段）行为不变。

数据全部用产品的真实接口造：三位编码员各把文献的初筛、复筛投成纳入后，
经 ``POST /coding/records`` 写编码员记录；只读接口直接打真实 GET。
"""
from __future__ import annotations

import itertools
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_agreement_desk_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B, CODER_C = (
    "rfagowner", "rfagcodea", "rfagcodeb", "rfagcodec")
PASSWORD = "Agreement-Desk-1"

#: 主任务里四个文献键：三位编码员各投完两阶段筛选后，在上面写编码员记录。
KEYS = ("AG1", "AG2", "AG3", "AG4")
#: 只有任务二里用到的一个键（单编码员、零分组）。
SOLO_KEY = "AG1"

CHOICE_NAME, MULTI_NAME, NUMERIC_NAME = "分组", "标签", "样本量"
CHOICE_OPTIONS = ["试验组", "对照组"]
MULTI_OPTIONS = ["a", "b", "c"]


class CodingReviewAgreementTests(unittest.TestCase):
    """真实建队（业务角色单选 + 真实 source 登记 + 编码链开闸），零 mock。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B, CODER_C):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls.rater_ids = {name: str(cls.users[name]["user_id"])
                         for name in (CODER_A, CODER_B, CODER_C)}
        cls.team = cls._build_team("rf-agreement-desk", (CODER_A, CODER_B, CODER_C), KEYS)
        cls.task_id = cls.team["task_id"]
        cls.collab_path = cls.team["collab_path"]
        cls._fill_dimensions(cls.team)
        cls._open_coding_chain(cls.team, (CODER_A, CODER_B, CODER_C), KEYS)
        cls._write_review_data()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    # ------------------------------------------------------------------
    @classmethod
    def _build_team(cls, task_name: str, coders: tuple[str, ...], keys: tuple[str, ...]) -> dict:
        from coscreen import review_workflow as wf
        from coscreen import team_flow_receipts as receipts
        from coscreen import team_terminal_facts as tf
        from coscreen import team_terminal_registry as tr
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
        for name in coders:
            uid = cls.users[name]["user_id"]
            user_db[name] = task_dir / f"{slug(cls.users[name]['username'])}.db"
            collab_mod.grant_role(collab_path, actor_user_id=owner_uid,
                                  user_id=uid, role="coder", task_id=task_id)
            collab_mod.set_business_role(
                collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=task_id)
        for name, path in user_db.items():
            db_mod.init_db(path)
            wf.migrate(path)
            tf.prepare_team_terminal_facts(path)
            receipts.prepare_team_flow_receipts(path)
            from coscreen import coding_evidence
            coding_evidence.ensure_fields(path)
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
        tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "create_task must register the team protocol row"
        instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(collab_path)
        receipts.prepare_team_flow_receipts(collab_path)
        for name in coders:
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
                    registration_id=f"reg-agreement-{task_name}-{name}")
                writer.commit()
            finally:
                writer.close()
        return {"task_id": task_id, "info": info, "dir": task_dir,
                "collab_path": collab_path, "user_db": user_db}

    @classmethod
    def _fill_dimensions(cls, team: dict) -> None:
        """三个字段（单选、多选、数值）建到每位成员库里，编号逐库对齐。"""
        team["dims"] = {}
        ids_per_db = {}
        for name, path in team["user_db"].items():
            dims = (
                coding_mod.add_dimension(path, CHOICE_NAME, "choice", CHOICE_OPTIONS),
                coding_mod.add_dimension(path, MULTI_NAME, "choice", MULTI_OPTIONS,
                                         multi_select=True),
                coding_mod.add_dimension(path, NUMERIC_NAME, "numeric", []),
            )
            ids_per_db[name] = dims
        team["dims"] = dict(zip(
            ("choice", "multi", "numeric"), ids_per_db[OWNER]))
        assert all(ids == ids_per_db[OWNER] for ids in ids_per_db.values()), \
            "dimension ids must align across member libraries"

    @classmethod
    def _open_coding_chain(cls, team: dict, coders: tuple[str, ...],
                           keys: tuple[str, ...]) -> None:
        """每位编码员把每个键的两阶段筛选都投成纳入，编码链开闸。"""
        task_id = team["task_id"]
        for key in keys:
            for name in coders:
                screen = cls.client.post(
                    f"/api/tasks/{task_id}/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert screen.status_code == 200, (name, key, screen.text)
            for name in coders:
                fulltext = cls.client.post(
                    f"/api/tasks/{task_id}/stage2/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert fulltext.status_code == 200, (name, key, fulltext.text)

    # ------------------------------------------------------------------
    # 主任务的编码员记录（真实 POST /coding/records）
    # ------------------------------------------------------------------
    @classmethod
    def _write_review_data(cls):
        dims = cls.team["dims"]
        # 单选：甲乙在 AG1–AG3 取值一致；AG4 只有甲填（乙的 missing）。
        for key, value in (("AG1", "试验组"), ("AG2", "试验组"), ("AG3", "对照组")):
            for name in (CODER_A, CODER_B):
                cls._rater(name, key, dims["choice"], value)
        cls._rater(CODER_A, "AG4", dims["choice"], "试验组")
        # 多选：甲乙在 AG1、AG2 一致。
        for key, value in (("AG1", ["a", "b"]), ("AG2", ["a"])):
            for name in (CODER_A, CODER_B):
                cls._rater(name, key, dims["multi"], value)
        # 数值：AG1 上甲 12、乙 12.5（容差 0 → 不一致）；AG2、AG3 一致。
        for key, first, second in (("AG1", 12, 12.5), ("AG2", 10, 10), ("AG3", 8, 8)):
            cls._rater(CODER_A, key, dims["numeric"], first)
            cls._rater(CODER_B, key, dims["numeric"], second)
        # 丙只在单选的 AG1 上有记录 → 三人共三组。
        cls._rater(CODER_C, "AG1", dims["choice"], "试验组")

    @classmethod
    def _rater(cls, name: str, key: str, field_id: int, value) -> dict:
        response = cls.client.post(
            f"/api/tasks/{cls.task_id}/coding/records",
            json={"item_key": key, "field_key": str(field_id), "value": value,
                  "source": {"page": "test"}, "rationale": ""},
            headers=cls._auth(name))
        assert response.status_code == 201, (name, key, value, response.text)
        return response.json()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def review_agreement(self, name: str = OWNER):
        return self.client.get(
            f"/api/tasks/{self.task_id}/coding/review/agreement",
            headers=self._auth(name))

    def pair_of(self, pairs: list[dict], *names: str) -> dict:
        wanted = sorted(self.rater_ids[name] for name in names)
        found = [pair for pair in pairs if pair["rater_ids"] == wanted]
        assert len(found) == 1, (wanted, pairs)
        return found[0]

    def field_of(self, pair: dict, which: str) -> dict:
        field_key = str(self.team["dims"][which])
        found = [entry for entry in pair["fields"] if entry["field_key"] == field_key]
        assert len(found) == 1, (field_key, pair["fields"])
        return found[0]

    def single_agreement(self, which: str, tolerance=None) -> dict:
        """现有 POST …/coding/agreement（一次两个人、一个字段）。"""
        body = {"field_key": str(self.team["dims"][which]),
                "rater_ids": [self.rater_ids[CODER_A], self.rater_ids[CODER_B]]}
        if tolerance is not None:
            body["absolute_tolerance"] = tolerance
        response = self.client.post(
            f"/api/tasks/{self.task_id}/coding/agreement", json=body,
            headers=self._auth(OWNER))
        assert response.status_code == 200, response.text
        return response.json()

    # ------------------------------------------------------------------
    def test_a_two_coders_three_fields_full_response(self):
        data = self.review_agreement().json()
        pair = self.pair_of(data["pairs"], CODER_A, CODER_B)
        self.assertEqual(sorted(pair["missing_by_rater"]), sorted(pair["rater_ids"]))

        choice = self.field_of(pair, "choice")
        self.assertEqual(choice["name"], CHOICE_NAME)
        self.assertEqual(choice["field_type"], "categorical")
        self.assertEqual(choice["n_paired"], 3)
        self.assertEqual(choice["agreement_rate"], 1.0)
        self.assertEqual(choice["cohen_kappa"], 1.0)
        self.assertEqual(choice["kappa_status"], "available")

        multi = self.field_of(pair, "multi")
        self.assertEqual(multi["name"], MULTI_NAME)
        self.assertEqual(multi["field_type"], "multiselect")
        self.assertEqual(multi["n_paired"], 2)
        self.assertEqual(multi["agreement_rate"], 1.0)
        self.assertNotIn("cohen_kappa", multi)
        self.assertNotIn("mean_absolute_difference", multi)

        numeric = self.field_of(pair, "numeric")
        self.assertEqual(numeric["name"], NUMERIC_NAME)
        self.assertEqual(numeric["field_type"], "numeric")
        self.assertEqual(numeric["n_paired"], 3)
        # 12 和 12.5 在容差 0 下不一致；10=10、8=8 一致。
        self.assertEqual(numeric["agreement_rate"], 2 / 3)
        self.assertNotIn("cohen_kappa", numeric)
        self.assertNotIn("kappa_status", numeric)
        self.assertEqual(numeric["mean_absolute_difference"], 0.5 / 3)

        self.assertNotIn("item_results", choice)
        self.assertNotIn("rater_ids", choice)
        self.assertNotIn("absolute_tolerance", numeric)

    def test_b_matches_the_single_pair_agreement_route(self):
        data = self.review_agreement().json()
        pair = self.pair_of(data["pairs"], CODER_A, CODER_B)
        for which, tolerance in (("choice", None), ("multi", None), ("numeric", 0)):
            posted = self.single_agreement(which, tolerance)
            entry = self.field_of(pair, which)
            self.assertEqual(entry["n_paired"], posted["n_paired"], which)
            self.assertEqual(entry["agreement_rate"], posted["agreement_rate"], which)
            if which == "choice":
                self.assertEqual(entry["cohen_kappa"], posted["cohen_kappa"], which)
                self.assertEqual(entry["kappa_status"], posted["kappa_status"], which)
            if which == "numeric":
                self.assertEqual(entry["mean_absolute_difference"],
                                 posted["mean_absolute_difference"], which)

    def test_c_three_coders_give_three_pairs(self):
        data = self.review_agreement().json()
        expected = [list(combo) for combo in itertools.combinations(
            sorted(self.rater_ids.values()), 2)]
        self.assertEqual([pair["rater_ids"] for pair in data["pairs"]], expected)
        self.assertEqual(len(data["pairs"]), 3)
        # 丙乙一组也存在，且单选字段按两人都填过的文献算。
        pair = self.pair_of(data["pairs"], CODER_B, CODER_C)
        choice = self.field_of(pair, "choice")
        self.assertEqual(choice["n_paired"], 1)
        self.assertEqual(choice["agreement_rate"], 1.0)

    def test_d_missing_items_land_on_the_rater_that_skipped_them(self):
        data = self.review_agreement().json()
        pair = self.pair_of(data["pairs"], CODER_A, CODER_B)
        self.assertEqual(pair["missing_by_rater"][self.rater_ids[CODER_A]], [])
        self.assertEqual(pair["missing_by_rater"][self.rater_ids[CODER_B]], ["AG4"])
        # 甲丙一组：丙只在单选 AG1 上有记录，其余文献都算他没填。
        pair = self.pair_of(data["pairs"], CODER_A, CODER_C)
        self.assertEqual(pair["missing_by_rater"][self.rater_ids[CODER_A]], [])
        self.assertEqual(pair["missing_by_rater"][self.rater_ids[CODER_C]],
                         sorted(KEYS))

    def test_e_coder_is_forbidden_owner_is_allowed(self):
        denied = self.review_agreement(CODER_A)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertIn("Task access denied.", denied.text)
        allowed = self.review_agreement(OWNER)
        self.assertEqual(allowed.status_code, 200, allowed.text)

    def test_f_single_pair_agreement_route_unchanged(self):
        posted = self.single_agreement("choice")
        self.assertEqual(posted["field"]["name"], CHOICE_NAME)
        self.assertEqual(posted["rater_ids"],
                         [self.rater_ids[CODER_A], self.rater_ids[CODER_B]])
        self.assertEqual(posted["n_paired"], 3)
        self.assertEqual(posted["agreement_rate"], 1.0)
        self.assertEqual(posted["cohen_kappa"], 1.0)
        self.assertEqual(posted["kappa_status"], "available")
        self.assertEqual(len(posted["item_results"]), 3)
        numeric = self.single_agreement("numeric", 0)
        self.assertEqual(numeric["absolute_tolerance"], 0)
        self.assertEqual(numeric["mean_absolute_difference"], 0.5 / 3)

    def test_g_task_with_one_coder_answers_no_pairs(self):
        team = self._build_team("rf-agreement-solo", (CODER_A,), (SOLO_KEY,))
        self._fill_dimensions(team)
        self._open_coding_chain(team, (CODER_A,), (SOLO_KEY,))
        solo_task = team["task_id"]
        response = self.client.post(
            f"/api/tasks/{solo_task}/coding/records",
            json={"item_key": SOLO_KEY, "field_key": str(team["dims"]["choice"]),
                  "value": "试验组", "source": {"page": "test"}, "rationale": ""},
            headers=self._auth(CODER_A))
        assert response.status_code == 201, response.text
        data = self.client.get(
            f"/api/tasks/{solo_task}/coding/review/agreement",
            headers=self._auth(OWNER))
        self.assertEqual(data.status_code, 200, data.text)
        self.assertEqual(data.json(), {"pairs": []})


if __name__ == "__main__":
    unittest.main()
