# -*- coding: utf-8 -*-
"""两版编码冻结的对比接口 + 对比纯函数（真实接口，服务器模式）。

钉住四件事：

1. ``GET /coding/freezes/compare?base=<旧版>&head=<新版>`` 按「文献 × 字段」
   逐格比两版冻结：没变 / 改了 / 新增 / 去掉 各多少格，``cells`` 只列有变化
   的格并按（文献键, 字段键）排序；
2. 值相同的判定：多选按集合（顺序不同算没变）、数值按数值（12 与 12.0 算
   没变）、只改理由算没变；
3. ``same_chain``：新版接着旧版冻的为真，两个不同名字的版本为假；超过
   2000 条有变化的格时标 ``truncated`` 且 ``total_changes`` 是真实总数；
4. 权限与错误：编码员 403、负责人（核对员）200；任一版不存在 404，回话与
   单版详情接口找不到时逐字相同；同名第 1、2 版相比得 200（compare 不被
   当成版本编号吞掉）。

数据全部用产品的真实接口造：开编码链后写编码员记录、核对结果、冻结。
第 8 条直接调纯函数（``coscreen.coding_freeze_compare``）造 2001 个变化格。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_218_freeze_compare_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import coding_freeze_compare as compare_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B = "rf218cmpowner", "rf218cmpcodea", "rf218cmpcodeb"
PASSWORD = "Freeze-Compare-218"

#: 各键各归一个用例，互不串数。
KEYS = ("KA", "KB", "KC", "KD", "KR", "KM", "KN")

NOT_FOUND = "Coding freeze not found."


class CodingFreezeCompareTests(unittest.TestCase):
    """真实建队（负责人是核对员 + 两位编码员 + 编码链开闸），零 mock。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = {}
        for name in (OWNER, CODER_A, CODER_B):
            user = auth_mod.create_user(name, PASSWORD)
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls._build_team()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    @classmethod
    def _auth(cls, name: str) -> dict:
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    # ------------------------------------------------------------------
    @classmethod
    def _build_team(cls):
        from coscreen import review_workflow as wf
        from coscreen import team_flow_receipts as receipts
        from coscreen import team_terminal_facts as tf
        from coscreen import team_terminal_registry as tr
        from custom_backend import team_source_lifecycle as tsl

        owner = cls.users[OWNER]
        owner_uid = owner["user_id"]
        response = cls.client.post("/api/tasks", json={"name": "rf218-freeze-compare"},
                                   headers=cls._auth(OWNER))
        assert response.status_code == 201, response.text
        cls.task_id = response.json()["task_id"]
        cls.info = tasks_mod.find_task(cls.task_id, DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab_mod.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab_mod.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner_uid,
                owner_username=owner["username"])
        collab_mod.set_business_role(
            cls.collab_path, actor_user_id=owner_uid, user_id=owner_uid,
            business_role="reconciler", task_id=cls.task_id)
        slug = tasks_mod.slugify_screener
        cls.user_db = {OWNER: task_dir / f"{slug(owner['username'])}.db"}
        for name in (CODER_A, CODER_B):
            uid = cls.users[name]["user_id"]
            cls.user_db[name] = task_dir / f"{slug(cls.users[name]['username'])}.db"
            collab_mod.grant_role(cls.collab_path, actor_user_id=owner_uid,
                                  user_id=uid, role="coder", task_id=cls.task_id)
            collab_mod.set_business_role(
                cls.collab_path, actor_user_id=owner_uid, user_id=uid,
                business_role="coder", task_id=cls.task_id)
        for name, path in cls.user_db.items():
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
                    [(key, f"Study {key}", index) for index, key in enumerate(KEYS)])
                if name == OWNER:
                    conn.execute(
                        "UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
                conn.commit()
            finally:
                conn.close()
        tr.prepare_team_terminal_registry(cls.collab_path)
        with closing(sqlite3.connect(str(cls.collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol LIMIT 1").fetchone()
        assert row is not None, "create_task must register the team protocol row"
        cls.instance_id = row["task_instance_id"]
        tf.prepare_team_terminal_facts(cls.collab_path)
        receipts.prepare_team_flow_receipts(cls.collab_path)
        for name in (CODER_A, CODER_B):
            uid = cls.users[name]["user_id"]
            library = "%032x" % uid
            token = tsl.make_source_identity(
                task_dir=task_dir, source_path=cls.user_db[name],
                source_user_id=uid, source_library_id=library)
            writer = sqlite3.connect(str(cls.collab_path), timeout=15)
            try:
                writer.row_factory = sqlite3.Row
                writer.execute("BEGIN IMMEDIATE")
                tr.register_source_on(
                    writer, task_instance_id=cls.instance_id, source_user_id=uid,
                    source_library_id=library, source_path_identity=token,
                    registration_id=f"reg-cmp-{name}")
                writer.commit()
            finally:
                writer.close()
        cls._open_coding_chain()
        cls._build_fields()

    @classmethod
    def _open_coding_chain(cls):
        """两位编码员把每个键的筛选两阶段都投完（include），编码链开闸。"""
        for key in KEYS:
            for name in (CODER_A, CODER_B):
                screen = cls.client.post(
                    f"/api/tasks/{cls.task_id}/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert screen.status_code == 200, (name, key, screen.text)
            for name in (CODER_A, CODER_B):
                fulltext = cls.client.post(
                    f"/api/tasks/{cls.task_id}/stage2/decisions",
                    json={"zotero_key": key, "decision": "include",
                          "reason": "", "notes": "", "tags": None},
                    headers=cls._auth(name))
                assert fulltext.status_code == 200, (name, key, fulltext.text)

    @classmethod
    def _build_fields(cls):
        """负责人库里的三个字段：文本、多选、数值。"""
        owner_db = cls.user_db[OWNER]
        cls.dim_text = coding_mod.add_dimension(owner_db, "218 对比文本", "text", [])
        cls.dim_multi = coding_mod.add_dimension(
            owner_db, "218 对比多选", "choice", ["甲", "乙", "丙"], multi_select=True)
        cls.dim_num = coding_mod.add_dimension(owner_db, "218 对比数值", "numeric", [])

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def cell(self, key: str, field_id: int, value, rationale: str = "agreed") -> int:
        """一格核对结果：编码员 A 投值，负责人定共识，回共识编号。"""
        rater = self.client.post(
            f"/api/tasks/{self.task_id}/coding/records",
            json={"item_key": key, "field_key": str(field_id), "value": value,
                  "source": {"page": "test"}, "rationale": ""},
            headers=self._auth(CODER_A))
        self.assertEqual(rater.status_code, 201, rater.text)
        saved = self.client.post(
            f"/api/tasks/{self.task_id}/coding/consensus",
            json={"item_key": key, "field_key": str(field_id), "value": value,
                  "source": {"page": "test"}, "rationale": rationale,
                  "rater_record_ids": [rater.json()["id"]]},
            headers=self._auth(OWNER))
        self.assertEqual(saved.status_code, 201, saved.text)
        return saved.json()["id"]

    def freeze(self, name: str, consensus_ids: list[int]) -> int:
        made = self.client.post(
            f"/api/tasks/{self.task_id}/coding/freezes",
            json={"name": name, "consensus_ids": consensus_ids},
            headers=self._auth(OWNER))
        self.assertEqual(made.status_code, 201, made.text)
        return made.json()["id"]

    def compare(self, base_id: int, head_id: int, name: str = OWNER):
        return self.client.get(
            f"/api/tasks/{self.task_id}/coding/freezes/compare",
            params={"base": base_id, "head": head_id},
            headers=self._auth(name))

    # ------------------------------------------------------------------
    # 四种变化各一格 + 回话形状
    # ------------------------------------------------------------------
    def test1_four_buckets_and_cell_shape(self):
        keep = self.cell("KA", self.dim_text, "保持一致")
        old_b = self.cell("KB", self.dim_text, "旧值")
        gone_c = self.cell("KC", self.dim_text, "被去掉")
        new_d = self.cell("KD", self.dim_text, "新加的")
        new_b = self.cell("KB", self.dim_text, "改过的值")
        base_id = self.freeze("对比稿", [keep, old_b, gone_c])
        head_id = self.freeze("对比稿", [keep, new_b, new_d])
        made = self.compare(base_id, head_id)
        self.assertEqual(made.status_code, 200, made.text)
        payload = made.json()
        self.assertEqual(payload["summary"],
                         {"unchanged": 1, "changed": 1, "added": 1, "removed": 1})
        self.assertEqual(payload["total_changes"], 3)
        self.assertFalse(payload["truncated"])
        self.assertTrue(payload["same_chain"])
        cells = {(c["item_key"], c["change"]): c for c in payload["cells"]}
        self.assertEqual(len(payload["cells"]), 3)
        self.assertNotIn(("KA", "changed"), cells, "unchanged cells must not be listed")
        changed = cells[("KB", "changed")]
        self.assertEqual(changed["base"]["value"], "旧值")
        self.assertEqual(changed["head"]["value"], "改过的值")
        self.assertEqual(changed["base"]["consensus_id"], old_b)
        self.assertEqual(changed["head"]["consensus_id"], new_b)
        self.assertEqual(changed["head"]["rationale"], "agreed")
        removed = cells[("KC", "removed")]
        self.assertEqual(removed["base"]["value"], "被去掉")
        self.assertIsNone(removed["head"])
        added = cells[("KD", "added")]
        self.assertIsNone(added["base"])
        self.assertEqual(added["head"]["value"], "新加的")
        self.assertEqual([c["item_key"] for c in payload["cells"]],
                         sorted(c["item_key"] for c in payload["cells"]))
        self.assertEqual(payload["base"],
                         {"id": base_id, "name": "对比稿", "version": 1,
                          "created_at": payload["base"]["created_at"],
                          "frozen_by": payload["base"]["frozen_by"],
                          "frozen_by_display": self.users[OWNER]["username"]})
        self.assertEqual(payload["head"]["version"], 2)

    # ------------------------------------------------------------------
    # 值相同的判定
    # ------------------------------------------------------------------
    def test2_multi_select_order_and_numeric_scale_are_unchanged(self):
        multi_one = self.cell("KM", self.dim_multi, ["甲", "乙"])
        multi_two = self.cell("KM", self.dim_multi, ["乙", "甲"])
        num_one = self.cell("KN", self.dim_num, 12)
        num_two = self.cell("KN", self.dim_num, 12.0)
        base_id = self.freeze("同值稿", [multi_one, num_one])
        head_id = self.freeze("同值稿", [multi_two, num_two])
        made = self.compare(base_id, head_id)
        self.assertEqual(made.status_code, 200, made.text)
        payload = made.json()
        self.assertEqual(payload["summary"],
                         {"unchanged": 2, "changed": 0, "added": 0, "removed": 0})
        self.assertEqual(payload["cells"], [])
        self.assertEqual(payload["total_changes"], 0)
        self.assertFalse(payload["truncated"])

    def test2b_multiset_difference_counts_as_changed(self):
        # 多选按多重集合比：份数不一样就是变了（["甲","甲","乙"] 对
        # ["甲","乙","乙"]），顺序不算（["甲","乙"] 对 ["乙","甲"]）。重复
        # 选项的值真实接口写不进去（规范校验挡住），所以这一格的判定直接
        # 对纯函数钉（与本文件第 8 条同法）。
        self.assertFalse(compare_mod._values_equal(["甲", "甲", "乙"],
                                                   ["甲", "乙", "乙"]))
        self.assertTrue(compare_mod._values_equal(["甲", "乙"], ["乙", "甲"]))

        def freeze_of(value):
            return {"id": 7, "name": "份数稿", "version": 1,
                    "created_at": "2026-12-15T00:00:00Z", "frozen_by": OWNER,
                    "previous_freeze_id": None,
                    "records": [{"item_key": "KM", "field_key": "f",
                                 "value": value, "rationale": "", "id": 1}]}

        counted = compare_mod.compare_freeze_snapshots(
            freeze_of(["甲", "甲", "乙"]), freeze_of(["甲", "乙", "乙"]))
        self.assertEqual(counted["summary"]["changed"], 1)
        self.assertEqual([c["change"] for c in counted["cells"]], ["changed"])
        reordered = compare_mod.compare_freeze_snapshots(
            freeze_of(["甲", "乙"]), freeze_of(["乙", "甲"]))
        self.assertEqual(reordered["summary"]["unchanged"], 1)
        self.assertEqual(reordered["cells"], [])

    def test3_rationale_only_change_counts_as_unchanged(self):
        old_r = self.cell("KR", self.dim_text, "同一个值", rationale="旧理由")
        new_r = self.cell("KR", self.dim_text, "同一个值", rationale="新理由")
        base_id = self.freeze("理由稿", [old_r])
        head_id = self.freeze("理由稿", [new_r])
        made = self.compare(base_id, head_id)
        self.assertEqual(made.status_code, 200, made.text)
        payload = made.json()
        self.assertEqual(payload["summary"],
                         {"unchanged": 1, "changed": 0, "added": 0, "removed": 0})
        self.assertEqual(payload["cells"], [])
        self.assertTrue(payload["same_chain"])

    # ------------------------------------------------------------------
    # same_chain
    # ------------------------------------------------------------------
    def test4_same_chain_true_for_next_version_false_across_names(self):
        shared = self.cell("KA", self.dim_text, "同一格")
        chain_one = self.freeze("链稿", [shared])
        chain_two = self.freeze("链稿", [shared])
        other = self.freeze("另名稿", [shared])
        chained = self.compare(chain_one, chain_two).json()
        self.assertTrue(chained["same_chain"],
                        "head frozen right after base must point back to it")
        across = self.compare(chain_one, other).json()
        self.assertFalse(across["same_chain"],
                         "freezes with different names are not one chain")

    # ------------------------------------------------------------------
    # 404 与单版详情逐字一致
    # ------------------------------------------------------------------
    def test5_missing_freeze_matches_detail_404_word_for_word(self):
        shared = self.cell("KA", self.dim_text, "存在的一格")
        existing = self.freeze("存在稿", [shared])
        for missing in ({"base": 424242, "head": existing},
                        {"base": existing, "head": 424242}):
            made = self.client.get(
                f"/api/tasks/{self.task_id}/coding/freezes/compare",
                params=missing, headers=self._auth(OWNER))
            self.assertEqual(made.status_code, 404, made.text)
            self.assertEqual(made.json(), {"detail": NOT_FOUND})
        detail = self.client.get(
            f"/api/tasks/{self.task_id}/coding/freezes/424242",
            headers=self._auth(OWNER))
        self.assertEqual(detail.status_code, 404, detail.text)
        self.assertEqual(detail.json(), {"detail": NOT_FOUND})

    # ------------------------------------------------------------------
    # compare 不被版本编号吞掉
    # ------------------------------------------------------------------
    def test6_compare_route_not_swallowed_by_freeze_id(self):
        shared = self.cell("KA", self.dim_text, "同一格")
        base_id = self.freeze("顺序稿", [shared])
        head_id = self.freeze("顺序稿", [shared])
        made = self.compare(base_id, head_id)
        self.assertEqual(made.status_code, 200, made.text)
        payload = made.json()
        self.assertEqual(payload["base"]["id"], base_id)
        self.assertEqual(payload["base"]["version"], 1)
        self.assertEqual(payload["head"]["id"], head_id)
        self.assertEqual(payload["head"]["version"], 2)
        detail = self.client.get(
            f"/api/tasks/{self.task_id}/coding/freezes/{base_id}",
            headers=self._auth(OWNER))
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["id"], base_id)

    # ------------------------------------------------------------------
    # 权限
    # ------------------------------------------------------------------
    def test7_coder_forbidden_owner_allowed(self):
        shared = self.cell("KA", self.dim_text, "同一格")
        base_id = self.freeze("权限稿", [shared])
        head_id = self.freeze("权限稿", [shared])
        denied = self.compare(base_id, head_id, name=CODER_A)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json(), {"detail": "Task access denied."})
        allowed = self.compare(base_id, head_id, name=OWNER)
        self.assertEqual(allowed.status_code, 200, allowed.text)

    # ------------------------------------------------------------------
    # 截断（纯函数）
    # ------------------------------------------------------------------
    def test8_truncation_after_two_thousand_changed_cells(self):
        records_base = [{"id": 1000 + index, "item_key": f"item{index:04d}",
                         "field_key": "f", "value": "old", "rationale": "r"}
                        for index in range(2001)]
        records_head = [{"id": 5000 + index, "item_key": f"item{index:04d}",
                         "field_key": "f", "value": "new", "rationale": "r"}
                        for index in range(2001)]
        base = {"id": 11, "name": "旧稿", "version": 1, "created_at": "t0",
                "frozen_by": "7", "previous_freeze_id": None,
                "records": records_base}
        head = {"id": 12, "name": "旧稿", "version": 2, "created_at": "t1",
                "frozen_by": "7", "previous_freeze_id": 11,
                "records": records_head}
        payload = compare_mod.compare_freeze_snapshots(base, head)
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["total_changes"], 2001)
        self.assertEqual(len(payload["cells"]), 2000)
        self.assertEqual(payload["summary"],
                         {"unchanged": 0, "changed": 2001, "added": 0, "removed": 0})
        self.assertTrue(payload["same_chain"])
        keys = [(c["item_key"], c["field_key"]) for c in payload["cells"]]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(payload["cells"][0],
                         {"item_key": "item0000", "field_key": "f",
                          "change": "changed",
                          "base": {"value": "old", "rationale": "r",
                                   "consensus_id": 1000},
                          "head": {"value": "new", "rationale": "r",
                                   "consensus_id": 5000}})


if __name__ == "__main__":
    unittest.main()
