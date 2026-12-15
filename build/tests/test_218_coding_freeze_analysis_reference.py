# -*- coding: utf-8 -*-
"""保存分析运行时引用一版编码冻结（真实接口，服务器模式）。

钉住四件事：

1. 三种「保存下来」的分析运行接口各一条：带上真实冻结编号保存成功，读回
   这次运行，快照里的冻结恰好是四个字段（``id``、``name``、``version``、
   ``content_sha256``），值与冻结列表里的那一版相同；
2. 冻结不存在（很大的编号）→ 三种接口都回 404，回话里有
   ``"Coding freeze not found."``，且零落运行；
3. 编号不是正整数（0、负数、文字）→ 自由字典体的两个接口回 400
   ``"Invalid coding freeze ID."``； typed 请求体的主接口按 Pydantic 合同
   回 422（``gt=0`` 拦在引用检查之前）。零落运行；
4. 负责人的有效业务角色不是核对员时，带编号保存回 403；不带编号照常保存
   成功——只有「引用冻结」这一步受角色限制。不带编号保存的运行里没有冻结
   四项（``coding_freeze`` 为 ``None``），与不引用时的既有行为相同；
5. 预览接口（``GET …/analysis/runs/{编号}/reproduction?language=r``）说出这次
   运行引用的冻结——分析页的详情那一行读的就是它：``provenance.coding_freeze``
   恰好是四个字段、值同冻结列表；不带编号保存的运行，预览里是 ``None``；
   下载包里 ``specification.json`` 的 ``provenance`` 与预览里的相同。

数据全部用产品的真实接口造：两位编码员投票开闸、编码页保存；核对员写
编码员记录、核对结果并冻结一版；分析用的效应经产品 ``save_effect`` 落
负责人库、设计经真实 HTTP 设置。运行读回沿用既有测试的口径：单条读取
接口已撤掉，直接从调用者的筛选员库 ``load_analysis_run`` 读回。
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 与既有服务端夹具同法：先设环境再导入 main。
fixture = tempfile.TemporaryDirectory(prefix="rf_freeze_reference_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis  # noqa: E402
from coscreen import task_collaboration as collab_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.analysis_storage import load_analysis_run  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

OWNER, CODER_A, CODER_B = "frzowner", "frzcodea", "frzcodeb"
PASSWORD = "Frozen-Reference-2026"

#: K1 供编码页保存开链；KA 承载编码员记录 → 核对结果 → 冻结。
KEYS = ("K1", "KA")
FREEZE_KEY = "KA"
FREEZE_NAME = "定稿第一版"

#: 分析夹具：三篇报告、两个终点，同一对照下的六个效应（够多层模型用）。
#: 主合成的检索层与夹具实际落的第一个终点对齐（O1 下有三篇选中效应）。
SPEC = {"comparison": "C", "outcome": "O1", "timepoint": "T",
        "measure": "MD", "model": "random", "ci_method": "normal"}
MISSING_FREEZE_ID = 10 ** 12
FREEZE_FIELDS = ("id", "name", "version", "content_sha256")


class CodingFreezeAnalysisReferenceTests(unittest.TestCase):
    """真实建队（业务角色单选 + 真实 source 登记 + 编码链开闸），零 mock。"""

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
        cls._freeze_one_version()
        cls._seed_effects_and_designs()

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
        response = cls.client.post("/api/tasks", json={"name": "freeze-reference"},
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
                    [(key, f"Study {key}", index)
                     for index, key in enumerate(KEYS + cls.analysis_keys())])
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
                    registration_id=f"reg-freeze-ref-{name}")
                writer.commit()
            finally:
                writer.close()
        cls._open_coding_chain()

    @classmethod
    def analysis_keys(cls):
        """分析夹具的题录键（效应的来源报告，不参与编码链）。"""
        return ("RA1", "RA2", "RA3")

    @classmethod
    def _open_coding_chain(cls):
        """两位编码员把两个键的两阶段都投完（include），再各存编码页的 K1。"""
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
        cls.dim_id = None
        for name in (OWNER, CODER_A, CODER_B):
            dim = coding_mod.add_dimension(cls.user_db[name], "核对维度", "text", [])
            if name == OWNER:
                cls.dim_id = dim
        for name in (CODER_A, CODER_B):
            saved = cls.client.post(
                f"/api/tasks/{cls.task_id}/coding/values-batch",
                json={"zotero_key": "K1", "values": {str(cls.dim_id): "yes"},
                      "notes": None, "evidence": None, "draft": False},
                headers=cls._auth(name))
            assert saved.status_code == 200, (name, saved.text)

    # ------------------------------------------------------------------
    @classmethod
    def _freeze_one_version(cls):
        """核对员写两条编码员记录、一条核对结果，冻结一版。"""
        record_ids = []
        for name in (CODER_A, CODER_B):
            saved = cls.client.post(
                f"/api/tasks/{cls.task_id}/coding/records",
                json={"item_key": FREEZE_KEY, "field_key": str(cls.dim_id),
                      "value": name, "source": {"page": "test"}, "rationale": ""},
                headers=cls._auth(name))
            assert saved.status_code == 201, saved.text
            record_ids.append(saved.json()["id"])
        consensus = cls.client.post(
            f"/api/tasks/{cls.task_id}/coding/consensus",
            json={"item_key": FREEZE_KEY, "field_key": str(cls.dim_id),
                  "value": CODER_A, "source": {"page": "test"},
                  "rationale": "agreed", "rater_record_ids": record_ids},
            headers=cls._auth(OWNER))
        assert consensus.status_code == 201, consensus.text
        frozen = cls.client.post(
            f"/api/tasks/{cls.task_id}/coding/freezes",
            json={"name": FREEZE_NAME, "consensus_ids": [consensus.json()["id"]]},
            headers=cls._auth(OWNER))
        assert frozen.status_code == 201, frozen.text
        cls.freeze = {key: frozen.json()[key] for key in FREEZE_FIELDS}
        listed = cls.client.get(f"/api/tasks/{cls.task_id}/coding/freezes",
                                headers=cls._auth(OWNER))
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["total"] == 1, body
        cls.freeze_list_row = body["freezes"][0]

    # ------------------------------------------------------------------
    @classmethod
    def _seed_effects_and_designs(cls):
        """负责人库落三篇报告 × 两终点的六个效应，再经真实 HTTP 设设计。"""
        path = cls.user_db[OWNER]
        with closing(db_mod._connect(path)) as conn, conn:
            for index, key in enumerate(cls.analysis_keys(), start=1):
                conn.execute("INSERT OR IGNORE INTO review_studies(id,label)"
                             " VALUES (?,?)", (f"S{index}", f"Study {index}"))
                conn.execute("INSERT OR IGNORE INTO review_reports(zotero_key,study_id)"
                             " VALUES (?,?)", (key, f"S{index}"))
        revision = 0
        for index, key in enumerate(cls.analysis_keys(), start=1):
            for outcome in ("O1", "O2"):
                revision += 1
                review_analysis.save_effect(
                    path, f"S{index}", "C", outcome, "T", "MD",
                    1.0 + 0.1 * revision, 0.2, key,
                    {"effect_direction": "first_vs_second"}, entry_method="manual")
        rows = cls.client.get(
            f"/api/tasks/{cls.task_id}/analysis/complex-run-inputs",
            params={"comparison": "C", "measure": "MD"},
            headers=cls._auth(OWNER)).json()["effects"]
        assert len(rows) == 6, rows
        for row in rows:
            designed = cls.client.put(
                f"/api/tasks/{cls.task_id}/analysis/effects/{row['result_id']}/design",
                json={"cluster_id": row["study_id"], "sample_id": row["study_id"],
                      "structure_note": "Same sample for effects from one study",
                      "expected_revision": 0},
                headers=cls._auth(OWNER))
            assert designed.status_code == 200, designed.text
        cls.rows = rows
        cls.refs = [{"result_id": row["result_id"], "effect_version_id": row["effect_version_id"]}
                    for row in rows]
        cls.design_revisions = {str(row["result_id"]): 1 for row in rows}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @classmethod
    def owner_run(cls, run_id: str) -> dict:
        """从调用者的筛选员库读回保存的运行（单条读取接口已撤掉）。"""
        with closing(db_mod._connect(cls.user_db[OWNER])) as conn:
            stored = load_analysis_run(conn, run_id)
        assert stored is not None, run_id
        return stored

    @classmethod
    def owner_run_count(cls) -> int:
        with closing(sqlite3.connect(str(cls.user_db[OWNER]))) as conn:
            return conn.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0]

    def save_synthesis(self, extra: dict):
        body = dict(SPEC)
        body.update(extra)
        return self.client.post(f"/api/tasks/{self.task_id}/analysis/runs",
                                json=body, headers=self._auth(OWNER))

    def save_dependent_gls(self, extra: dict):
        request = {"construct_confirmed": True, "measure": "MD",
                   "effect_refs": self.refs,
                   "expected_design_revisions": self.design_revisions,
                   "working_covariance": {"kind": "independent"},
                   "design_effect_ids": list(self.design_revisions),
                   "design_columns": ["Intercept"],
                   "design_matrix": [[1.0] for _ in self.rows]}
        request.update(extra)
        return self.client.post(
            f"/api/tasks/{self.task_id}/analysis/dependent-gls/runs",
            json=request, headers=self._auth(OWNER))

    def save_multilevel(self, extra: dict):
        request = {"construct_confirmed": True, "measure": "MD",
                   "effect_refs": self.refs, "moderators": [], "inference": {}}
        request.update(extra)
        return self.client.post(
            f"/api/tasks/{self.task_id}/analysis/multilevel-reml/runs",
            json=request, headers=self._auth(OWNER))

    def assert_freeze_round_trips(self, saved) -> str:
        """保存回话与读回的运行里都恰好存着冻结的四个字段，值同冻结列表。"""
        self.assertEqual(200, saved.status_code, saved.text)
        run_id = saved.json()["run_id"]
        expected = {key: self.freeze_list_row[key] for key in FREEZE_FIELDS}
        for label, snapshot in (
                ("response", saved.json()["input_snapshot"]),
                ("read back", self.owner_run(run_id)["input_snapshot"])):
            self.assertIn("coding_freeze", snapshot, label)
            self.assertEqual(expected, snapshot["coding_freeze"], label)
            self.assertEqual(set(FREEZE_FIELDS), set(snapshot["coding_freeze"]), label)
        return run_id

    # ------------------------------------------------------------------
    # 三种保存接口各一条：带真实冻结编号保存，读回四字段
    # ------------------------------------------------------------------
    def test_a_synthesis_run_stores_freeze_reference(self):
        saved = self.save_synthesis({"coding_freeze_id": self.freeze["id"]})
        self.assert_freeze_round_trips(saved)

    def test_b_dependent_gls_run_stores_freeze_reference(self):
        saved = self.save_dependent_gls({"coding_freeze_id": self.freeze["id"]})
        self.assert_freeze_round_trips(saved)

    def test_c_multilevel_run_stores_freeze_reference(self):
        saved = self.save_multilevel({"coding_freeze_id": self.freeze["id"]})
        self.assert_freeze_round_trips(saved)

    # ------------------------------------------------------------------
    # 冻结不存在 → 三种接口都 404，零落运行
    # ------------------------------------------------------------------
    def test_d_missing_freeze_answers_404_on_all_three(self):
        before = self.owner_run_count()
        for label, saved in (("synthesis", self.save_synthesis(
                {"coding_freeze_id": MISSING_FREEZE_ID})),
                ("dependent-gls", self.save_dependent_gls(
                    {"coding_freeze_id": MISSING_FREEZE_ID})),
                ("multilevel-reml", self.save_multilevel(
                    {"coding_freeze_id": MISSING_FREEZE_ID}))):
            self.assertEqual(404, saved.status_code, f"{label}: {saved.text}")
            self.assertIn("Coding freeze not found.", saved.text, label)
        self.assertEqual(before, self.owner_run_count(),
                         "a refused reference must not save any run")

    # ------------------------------------------------------------------
    # 编号不是正整数 → 自由字典体 400，typed 体按合同 422，零落运行
    # ------------------------------------------------------------------
    def test_e_invalid_freeze_ids_are_rejected(self):
        before = self.owner_run_count()
        for value in (0, -1, "abc"):
            for label, saved in (("dependent-gls", self.save_dependent_gls(
                    {"coding_freeze_id": value})),
                    ("multilevel-reml", self.save_multilevel(
                        {"coding_freeze_id": value}))):
                self.assertEqual(400, saved.status_code,
                                 f"{label} with {value!r}: {saved.text}")
                self.assertIn("Invalid coding freeze ID.", saved.text, label)
            # typed 主接口：Pydantic 的 gt=0/整型合同在引用检查之前拦下 → 422。
            typed = self.save_synthesis({"coding_freeze_id": value})
            self.assertEqual(422, typed.status_code,
                             f"synthesis with {value!r}: {typed.text}")
        self.assertEqual(before, self.owner_run_count(),
                         "a refused reference must not save any run")

    # ------------------------------------------------------------------
    # 不带编号：三种接口照常保存，运行里没有冻结四项（和现在一样）
    # ------------------------------------------------------------------
    def test_f_run_without_freeze_id_keeps_old_behaviour(self):
        saved = self.save_synthesis({})
        self.assertEqual(200, saved.status_code, saved.text)
        run = self.owner_run(saved.json()["run_id"])
        self.assertIsNone(run["input_snapshot"].get("coding_freeze"))
        self.assertNotIn("coding_freeze_id", run["specification"])
        for label, response in (("dependent-gls", self.save_dependent_gls({})),
                                ("multilevel-reml", self.save_multilevel({}))):
            self.assertEqual(200, response.status_code, f"{label}: {response.text}")
            self.assertIsNone(response.json()["input_snapshot"].get("coding_freeze"),
                              label)

    # ------------------------------------------------------------------
    # 预览接口说出这次运行引用的冻结（分析页详情那一行读的就是它）：恰好四个
    # 字段、值同冻结列表；不带编号的运行预览里是 None；下载包 specification.json
    # 里的 provenance 与预览里的相同。
    # ------------------------------------------------------------------
    def test_g_preview_of_a_run_names_the_freeze_it_cites(self):
        preview_of = "/api/tasks/{}/analysis/runs/{}/reproduction".format(
            self.task_id, "{}")
        saved = self.save_synthesis({"coding_freeze_id": self.freeze["id"]})
        self.assertEqual(200, saved.status_code, saved.text)
        preview = self.client.get(preview_of.format(saved.json()["run_id"]),
                                  params={"language": "r"}, headers=self._auth(OWNER))
        self.assertEqual(200, preview.status_code, preview.text)
        provenance = preview.json()["provenance"]
        self.assertEqual(["coding_freeze", "method_source_refs", "method_sources"],
                         sorted(provenance))
        self.assertEqual(set(FREEZE_FIELDS), set(provenance["coding_freeze"]))
        self.assertEqual({key: self.freeze_list_row[key] for key in FREEZE_FIELDS},
                         provenance["coding_freeze"])
        bundle = self.client.get(
            preview_of.format(saved.json()["run_id"]) + "/bundle",
            params={"language": "r"}, headers=self._auth(OWNER))
        self.assertEqual(200, bundle.status_code, bundle.text[:300])
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            specification = json.loads(archive.read("specification.json"))
        self.assertEqual(specification["provenance"], provenance,
                         "the preview and the bundle say the same about the run")
        plain = self.save_synthesis({})
        self.assertEqual(200, plain.status_code, plain.text)
        bare = self.client.get(preview_of.format(plain.json()["run_id"]),
                               params={"language": "r"}, headers=self._auth(OWNER))
        self.assertEqual(200, bare.status_code, bare.text)
        self.assertIsNone(bare.json()["provenance"]["coding_freeze"])

    # ------------------------------------------------------------------
    # 负责人不是核对员：带编号 403（角色门在引用检查处），不带编号照常成功
    # （名字排最后：切换业务角色会影响同队后续调用。）
    # ------------------------------------------------------------------
    def test_z1_non_reconciler_owner_cannot_reference_a_freeze(self):
        switched = self.client.put(
            f"/api/tasks/{self.task_id}/collaboration/business-role/"
            f"{self.users[OWNER]['user_id']}",
            json={"business_role": "coder"}, headers=self._auth(OWNER))
        self.assertEqual(200, switched.status_code, switched.text)
        for label, saved in (("synthesis", self.save_synthesis(
                {"coding_freeze_id": self.freeze["id"]})),
                ("dependent-gls", self.save_dependent_gls(
                    {"coding_freeze_id": self.freeze["id"]})),
                ("multilevel-reml", self.save_multilevel(
                    {"coding_freeze_id": self.freeze["id"]}))):
            self.assertEqual(403, saved.status_code, f"{label}: {saved.text}")
            self.assertIn("team.role.denied", saved.text, label)

    def test_z2_non_reconciler_owner_still_saves_without_a_reference(self):
        saved = self.save_synthesis({})
        self.assertEqual(200, saved.status_code, saved.text)
        self.assertIsNone(saved.json()["input_snapshot"].get("coding_freeze"))


if __name__ == "__main__":
    unittest.main()
