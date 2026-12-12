# -*- coding: utf-8 -*-
"""IRL-1 T1-F｜活动视图口径收尾回归（D1-72 / D1-73）。

D1-72：已归档报告（``review_correction_report_archive``）不计入任何「当前」
的活动数字与导出——总数与已完成**同时**排除（不得出现 ``screened > total``
或「剩余 N 而队列为空」）；归档键读失败一律 503（载荷口径见派单裁定：
main.py 两端点 + 导出端点 = 结构化 ``storage_unavailable``；
``coding_result`` = 该模块既有「属主库不可读」503 字符串信封）：

  - ``GET /progress`` 的 stage1 / stage2 / coding 三段（总览页两处调用）；
  - ``GET /work-queue/fulltext`` 的复筛队列排除口径（页面在用的队列入口）；
  - ``coding_result`` 单人分支的进度回显（团队写窗按键口径不在本任务）；
  - ``team-progress`` 的三段（成员视角与属主视角按同一份属主库归档键）；
  - 编码导出四入口（matrix / long / notes-md / counts）与 HTTP
    ``/export/matrix``；
  - research-trace 的 current 三段（solo/属主视角）。

等价性：排除集为空时，新函数与 ``db_mod.get_progress`` /
``get_stage2_progress`` / 旧导出逐键、逐字节相同（golden 基线采集于改动前
工作树，摘要钉在本文件；``coscreen/db.py`` 禁改、零改动）。

D1-73：GRADE 受影响行（``review_required``）在 SoF 表与稿件 GRADE 表里
总体置信度与降级列一起留空，只留 Comments 的待复核说明；``assessments``
里保存的原值不变；未受影响行输出逐字节不变。

团队场景用 server 模式（真实建队配方移植 test_irl_remediation_team；属主
筛选决定按库层直写，与 GuardHttpTests 的建数方式同源）；归档键读失败的
故障注入沿用「归档表重建为缺 ``report_id`` 列」的存储级做法。
运行：``pytest build/tests/test_irl_active_views.py -q``。
"""
from __future__ import annotations

import contextlib
import gc
import hashlib
import importlib
import json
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_t1f_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name
# 团队场景（team-progress / 成员视角）需要 server 模式；solo 端点在 server
# 模式下与 desktop 等价（无协作库 → 属主判定 None → 读本人库），既有
# test_irl_analysis_guard / test_irl_remediation_team 同款做法。

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.report_evidence_api import DEFAULT  # noqa: E402
from coscreen import coding as coding_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import export as export_mod  # noqa: E402
from coscreen import fulltext as fulltext_mod  # noqa: E402
from coscreen import grade_assessor  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

#: 单进程注册限流按直连对端计数（5 次/分钟）；整目录合跑时多个套件累计会
#: 撞 429。注册前复位本对端的 register 桶（与 test_r7_g01_bcrypt.py 同一
#: 惯例；``reset`` 只 pop 该对端的一次桶，无其它副作用）。
_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)


STRATUM = ("C", "O", "T")
STRATUM2 = ("C2", "O2", "T2")

# 等价性 golden：采集于改动前工作树（D:/reviewflow-test-workspace/t1/F/golden_probe.py）
# ——合成库（G0 纳入+复筛纳入+有编码值、G1 纳入+复筛纳入、G2 排除、一个
# text 维度 EffectSize、G0 一条值）上无归档任务的三路导出与 SoF 行输出。
GOLDEN_MATRIX_SHA256 = "c324d891691c957efceac147f41b35c1f899a292a445de11e64d2cdfe2a5b84c"
GOLDEN_LONG_SHA256 = "b00e152dbab9465838d993bfd0991125a441e7ea1f1837e2986fde06580f9d4a"
GOLDEN_NOTES_SHA256 = "8653c8bbf3baf8ff403aa454391e7f1bfd5ba3e2193b1d50aa21c295fcf0d7c1"
GOLDEN_SOF_NORMAL_ROW = [
    "Pain（12w）", "3 项研究", "无降级", "无降级", "无降级", "无降级",
    "无降级", "高 ⊕⊕⊕⊕", "",
]


def ris(title: str, source_key: str, journal: str = "Journal F") -> bytes:
    lines = ["TY  - JOUR", f"TI  - {title}", "AU  - Tanner, Mei", "PY  - 2024",
             f"JO  - {journal}", f"ID  - {source_key}"]
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def _link(link_id: str, a: str, b: str, rel_type: str = "sample") -> dict:
    return {"id": link_id, "a": a, "b": b, "type": rel_type, "same": False,
            "evidence": "shared participants", "locator": "p.4",
            "status": "mine"}


def _break_archive_table(db_path: Path) -> None:
    """归档表换成同名但缺 ``report_id`` 列的坏结构（存储级读失败，非 mock）。"""
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.executescript(
            "ALTER TABLE review_correction_report_archive "
            "RENAME TO review_correction_report_archive_old;"
            "CREATE TABLE review_correction_report_archive("
            " operation_id TEXT NOT NULL, basis TEXT NOT NULL DEFAULT '',"
            " archived_at TEXT NOT NULL);"
            "INSERT INTO review_correction_report_archive("
            " operation_id,basis,archived_at)"
            " SELECT operation_id,basis,archived_at"
            " FROM review_correction_report_archive_old;"
            "DROP TABLE review_correction_report_archive_old;")


class _ServerModeClassEnv:
    """类作用域 ``REVIEWFLOW_MODE=server``（续作 §3：只改设置方式，断言不动）。

    模块级赋值会在**收集期**就把 server 模式留给同进程后续模块；这里改成
    每个测试类进入时 ``mock.patch.dict``、类清理时自动恢复。
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        super().setUpClass()


class Helpers:
    """共享 client + 单次注册（同 remediation_round 的整模块一次注册）。"""

    _SHARED: dict = {}

    @classmethod
    def setUpClass(cls):
        if "client" not in Helpers._SHARED:
            client = TestClient(main_mod.app)
            client.__enter__()
            _reset_register_limit()
            out = client.post("/api/auth/register",
                              json={"username": "irl1t1f-shared@example.test",
                                    "password": "Irl1-T1F-Tests-2026"})
            assert out.status_code == 200, out.text
            body = out.json()
            Helpers._SHARED["client"] = client
            Helpers._SHARED["user"] = {"user_id": body["user"]["id"],
                                       "username": body["user"]["username"]}
            Helpers._SHARED["headers"] = {"Authorization": "Bearer " + body["token"]}
        cls.client = Helpers._SHARED["client"]
        cls.user = Helpers._SHARED["user"]
        cls.headers = Helpers._SHARED["headers"]

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    # ---- solo 夹具 -------------------------------------------------
    def new_task(self, name: str) -> tuple[str, str]:
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        return task_id, f"/api/tasks/{task_id}"

    def owner_db(self, task_id: str) -> Path:
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        return Path(info.dir) / (tasks_mod.slugify_screener(
            self.user["username"]) + ".db")

    def task_dir(self, task_id: str) -> Path:
        return Path(tasks_mod.find_task(task_id, main_mod.DATA_DIR).dir)

    def upload(self, base: str, name: str, payload: bytes):
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def files(self, base: str) -> list[dict]:
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        out = []
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            out.extend({"batch_id": batch["id"], **item} for item in body["files"])
        return out

    def decide(self, base: str, key: str, decision: str = "include",
               stage: str = "screen") -> None:
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def article_keys(self, task_id: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{task_id}/articles",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return [a["zotero_key"] for a in response.json()["articles"]]

    def archive(self, base: str, file_id: str, report_id: str, tag: str,
                disposition: str = "import_error_outside_scope") -> str:
        """撤回最后来源并归档（archive_with_history），返回 operation_id。"""
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "withdraw", "scope": {"file_ids": [file_id]},
                  "options": {"count_disposition": disposition,
                              "report_resolutions": [
                                  {"report_id": report_id,
                                   "action": "archive_with_history",
                                   "basis": "t1f"}]}}).json()
        self.assertTrue(preview["can_commit"],
                        (report_id, preview.get("issues"), preview.get("effects")))
        receipt = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "t1f-" + tag},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        return receipt.json()["operation_id"]

    def restore(self, base: str, operation_id: str, tag: str) -> None:
        preview = self.client.post(
            base + "/review-corrections/preview", headers=self.headers,
            json={"kind": "restore", "scope": {"operation_id": operation_id},
                  "options": {}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": "t1f-restore-" + tag},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)


# ---------------------------------------------------------------------------
# D1-72：单人 /progress 三段 + 复筛队列排除 + 编码导出 + restore 回逆
# ---------------------------------------------------------------------------
class SoloActiveViewTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    """两篇报告 A（初筛纳入+复筛纳入+编码值+备注）、B（未筛）：

    归档 B → stage1 total/remaining 各减一；归档 A → 三段全零、
    复筛队列空、三路导出与 counts 不含 A；restore 后逐项回到原值。
    """

    def test_progress_and_exports_follow_archive_then_restore(self):
        task, base = self.new_task("irl-t1f-solo")
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "T1F-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B",
                                       "T1F-B"))
        keys = self.article_keys(task)
        self.assertEqual(len(keys), 2, keys)
        key_a = next(k for k in keys if k.endswith("-A"))
        key_b = next(k for k in keys if k.endswith("-B"))
        self.decide(base, key_a, "include", "screen")
        self.decide(base, key_a, "include", "fulltext")
        # A 上放一条编码值与一条备注（归档后必须从导出里消失，restore 后回来）
        db = self.owner_db(task)
        dim = coding_mod.add_dimension(str(db), "Design", "text", [])
        coding_mod.save_coding_value(str(db), dim, key_a, "RCT")
        coding_mod.save_coding_note(str(db), dim, key_a, "dual arm")

        def progress():
            body = self.client.get(base + "/progress", headers=self.headers)
            self.assertEqual(body.status_code, 200, body.text)
            return body.json()

        # 基线：total=2 / screened=1 / remaining=1；stage2 total=1；coding total=1
        p = progress()
        self.assertEqual(p["stage1"], {"total": 2, "screened": 1, "remaining": 1,
                                       "include": 1, "exclude": 0, "maybe": 0},
                         p["stage1"])
        self.assertEqual(p["stage2"]["total"], 1, p["stage2"])
        self.assertEqual(p["coding"]["total"], 1, p["coding"])
        self.assertEqual([i["zotero_key"]
                          for i in self.client.get(base + "/work-queue/fulltext",
                                                   headers=self.headers).json()["queue"]],
                         [key_a])

        file_for = {}
        for item in self.files(base):
            occ = self.client.get(
                f"{base}/import-batches/{item['batch_id']}/occurrences?limit=10",
                headers=self.headers).json()["items"]
            for o in occ:
                if o.get("report_id") == key_a:
                    file_for[key_a] = item["file_id"]
                elif o.get("report_id") == key_b:
                    file_for[key_b] = item["file_id"]
        self.assertEqual(set(file_for), {key_a, key_b}, file_for)

        # 归档 B（未筛）：stage1 total 与 remaining 同时减一；screened 不变
        op_b = self.archive(base, file_for[key_b], key_b, "b")
        p = progress()
        self.assertEqual(p["stage1"], {"total": 1, "screened": 1, "remaining": 0,
                                       "include": 1, "exclude": 0, "maybe": 0},
                         p["stage1"])
        self.assertEqual(p["stage2"]["total"], 1, p["stage2"])

        # 归档 A（已筛+纳入+有编码值）：三段同时归零（不得出现 screened>total）
        op_a = self.archive(base, file_for[key_a], key_a, "a",
                            disposition="correction_after_screening")
        p = progress()
        self.assertEqual(p["stage1"], {"total": 0, "screened": 0, "remaining": 0,
                                       "include": 0, "exclude": 0, "maybe": 0},
                         p["stage1"])
        self.assertEqual(p["stage2"], {"total": 0, "screened": 0, "remaining": 0,
                                       "include": 0, "exclude": 0, "maybe": 0},
                         p["stage2"])
        # 队列空后 total/coded/remaining 全零；维度仍列出（每维已填 0 篇）
        self.assertEqual(p["coding"]["total"], 0, p["coding"])
        self.assertEqual(p["coding"]["coded"], 0, p["coding"])
        self.assertEqual(p["coding"]["remaining"], 0, p["coding"])
        self.assertEqual(p["coding"]["per_dimension"], {"1": 0}, p["coding"])
        stage2q = self.client.get(base + "/work-queue/fulltext",
                                  headers=self.headers).json()
        self.assertEqual(stage2q["queue"], [], stage2q)

        # 导出不含 A：matrix（HTTP + 库级）、long、notes-md、counts
        matrix_resp = self.client.get(base + "/export/matrix", headers=self.headers)
        self.assertEqual(matrix_resp.status_code, 200, matrix_resp.text)
        self.assertNotIn(key_a.encode(), matrix_resp.content)
        archived = corrections.archived_report_keys_for(db)
        self.assertEqual(archived, {key_a, key_b}, archived)
        matrix = export_mod.coding_matrix_table(str(db), exclude_keys=archived)
        self.assertEqual([r["zotero_key"] for r in matrix["rows"]], [], matrix["rows"])
        self.assertEqual(export_mod.coding_export_counts(str(db),
                                                         exclude_keys=archived),
                         {"dimensions": 1, "studies": 0})
        long_out = self.task_dir(task) / "t1f_long.csv"
        export_mod.export_coding_long(str(db), str(long_out), exclude_keys=archived)
        self.assertNotIn(key_a.encode(), long_out.read_bytes())
        notes_out = self.task_dir(task) / "t1f_notes.md"
        export_mod.export_coding_notes_markdown(str(db), str(notes_out),
                                                exclude_keys=archived)
        self.assertNotIn(key_a.encode(), notes_out.read_bytes())

        # restore A：数字与导出逐项回到原值（编码值与备注一起回来）
        self.restore(base, op_a, "a")
        p = progress()
        self.assertEqual(p["stage1"]["total"], 1, p["stage1"])
        self.assertEqual(p["stage1"]["screened"], 1, p["stage1"])
        self.assertEqual(p["stage2"]["total"], 1, p["stage2"])
        self.assertEqual(p["coding"]["total"], 1, p["coding"])
        self.assertEqual([i["zotero_key"]
                          for i in self.client.get(base + "/work-queue/fulltext",
                                                   headers=self.headers).json()["queue"]],
                         [key_a])
        matrix = export_mod.coding_matrix_table(str(db))
        self.assertEqual([r["zotero_key"] for r in matrix["rows"]], [key_a],
                         matrix["rows"])
        self.assertEqual(export_mod.coding_export_counts(str(db)),
                         {"dimensions": 1, "studies": 1})
        matrix_resp = self.client.get(base + "/export/matrix", headers=self.headers)
        self.assertIn(key_a.encode(), matrix_resp.content)
        # B 仍处归档态（restore A 不复活 B）；再 restore B 收尾复原
        self.assertNotIn(key_b, self.article_keys(task))
        self.restore(base, op_b, "b")
        self.assertEqual(set(self.article_keys(task)), {key_a, key_b})


# ---------------------------------------------------------------------------
# D1-32/D1-72：归档键读失败 → 503（存储级注入，非 mock）
# ---------------------------------------------------------------------------
class SoloFaultInjectionTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def test_storage_fault_503_on_progress_stage2queue_export(self):
        task, base = self.new_task("irl-t1f-fault")
        self.upload(base, "f.ris", ris("Fault injection case report", "T1F-F"))
        key = self.article_keys(task)[0]
        self.decide(base, key, "include", "screen")
        _break_archive_table(self.owner_db(task))
        for path in ("/progress", "/export/matrix"):
            resp = self.client.get(base + path, headers=self.headers)
            self.assertEqual(resp.status_code, 503, (path, resp.text[:300]))
            self.assertNotIn("T1F-F", resp.text, path)
            detail = resp.json()["detail"]
            if isinstance(detail, dict):
                self.assertEqual(detail.get("error_code"), "storage_unavailable",
                                 (path, detail))

    def test_coding_result_solo_progress_excludes_archived_and_503(self):
        """coding_result 单人分支：进度回显排除归档键；读失败 503（既有信封）。"""
        task, base = self.new_task("irl-t1f-coding-result")
        self.upload(base, "c.ris", ris("Coding result cohort trial C", "T1F-C"))
        self.upload(base, "d.ris", ris("Unrelated prevalence survey D", "T1F-D"))
        keys = self.article_keys(task)
        self.decide(base, keys[0], "include", "screen")
        self.decide(base, keys[0], "include", "fulltext")
        db = self.owner_db(task)
        dim = coding_mod.add_dimension(str(db), "Design", "text", [])
        coding_mod.save_coding_value(str(db), dim, keys[0], "RCT")
        runtime = main_mod.app.state.review_workflow
        ctx = runtime.context(task, self.user)
        before = runtime.coding_result(ctx, keys[0])
        self.assertEqual(before["progress"]["total"], 1, before)
        file_id = None
        for item in self.files(base):
            occ = self.client.get(
                f"{base}/import-batches/{item['batch_id']}/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == keys[0] for o in occ):
                file_id = item["file_id"]
                break
        self.assertIsNotNone(file_id, keys[0])
        self.archive(base, file_id, keys[0], "cr",
                     disposition="correction_after_screening")
        after = runtime.coding_result(ctx, keys[0])
        self.assertEqual(after["progress"]["total"], 0, after)
        self.assertEqual(after["progress"]["coded"], 0, after)
        # 存储级故障：coding_result 的归档键读失败 → 503（不当作无归档）
        _break_archive_table(db)
        with self.assertRaises(HTTPException) as caught:
            runtime.coding_result(ctx, keys[0])
        self.assertEqual(caught.exception.status_code, 503, caught.exception)


# ---------------------------------------------------------------------------
# 等价性：排除集为空时新旧函数逐键相同；golden 字节钉
# ---------------------------------------------------------------------------
class EquivalenceTests(_ServerModeClassEnv, unittest.TestCase):
    def _synthetic_db(self, root: Path) -> Path:
        db = root / "equiv.db"
        db_mod.init_db(str(db))
        db_mod.upsert_articles(str(db), [Article(zotero_key=f"G{i}",
                                                 title=f"Golden report {i}")
                                         for i in range(3)], [])
        db_mod.save_decision(str(db), "G0", "include", "", "", [])
        db_mod.save_decision(str(db), "G1", "include", "", "", [])
        db_mod.save_decision(str(db), "G2", "exclude", "", "", [])
        fulltext_mod.save_stage2(str(db), "G0", "include", "", "", [])
        fulltext_mod.save_stage2(str(db), "G1", "include", "", "", [])
        dim = coding_mod.add_dimension(str(db), "EffectSize", "text", [])
        coding_mod.save_coding_value(str(db), dim, "G0", "SMD 0.42")
        return db

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_t1f_eq_",
                                                dir=_FIXTURE.name)
        self.db = self._synthetic_db(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_stage1_excluding_empty_matches_get_progress(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS review_correction_report_archive("
                "report_id TEXT NOT NULL, operation_id TEXT, "
                "basis TEXT DEFAULT '', archived_at TEXT)")
        old = db_mod.get_progress(str(self.db))
        new = corrections.get_progress_excluding(str(self.db), set())
        self.assertEqual(old, new)
        self.assertEqual(corrections.get_progress_excluding(str(self.db), None), old)
        # 真实排除：G0 已筛 → 排除后 total 只剩 G1/G2；screened=G1 纳入+G2 排除
        cut = corrections.get_progress_excluding(str(self.db), {"G0"})
        self.assertEqual(cut, {"total": 2, "screened": 2, "remaining": 0,
                               "include": 1, "exclude": 1, "maybe": 0}, cut)

    def test_stage2_excluding_empty_matches_get_stage2_progress(self):
        old = fulltext_mod.get_stage2_progress(str(self.db))
        self.assertEqual(fulltext_mod.get_stage2_progress(str(self.db),
                                                          exclude_keys=set()), old)
        self.assertEqual(fulltext_mod.get_stage2_progress(str(self.db),
                                                          exclude_keys=None), old)
        cut = fulltext_mod.get_stage2_progress(str(self.db), exclude_keys={"G0"})
        self.assertEqual(cut, {"total": 1, "screened": 1, "remaining": 0,
                               "include": 1, "exclude": 0, "maybe": 0}, cut)

    def test_exports_empty_exclusion_byte_identical_to_golden(self):
        root = Path(self._tmp.name)
        # The original golden was captured on Windows. Text exports use the
        # platform newline, so compare to that baseline after newline conversion;
        # independently compare the two actual outputs byte for byte.
        def golden_digest(data):
            if os.linesep == "\n":
                data = data.replace(b"\n", b"\r\n")
            return hashlib.sha256(data).hexdigest()

        matrix = export_mod.export_coding_matrix(str(self.db), str(root / "m.csv"))
        self.assertEqual(golden_digest(matrix.read_bytes()), GOLDEN_MATRIX_SHA256)
        self.assertEqual(matrix.read_bytes(),
                         export_mod.export_coding_matrix(str(self.db), str(root / "m2.csv"),
                                                         exclude_keys=set()).read_bytes())
        long_out = export_mod.export_coding_long(str(self.db), str(root / "l.csv"))
        self.assertEqual(golden_digest(long_out.read_bytes()), GOLDEN_LONG_SHA256)
        self.assertEqual(long_out.read_bytes(),
                         export_mod.export_coding_long(str(self.db), str(root / "l2.csv"),
                                                       exclude_keys=set()).read_bytes())
        notes_out = export_mod.export_coding_notes_markdown(str(self.db),
                                                            str(root / "n.md"))
        self.assertEqual(golden_digest(notes_out.read_bytes()), GOLDEN_NOTES_SHA256)
        self.assertEqual(notes_out.read_bytes(), export_mod.export_coding_notes_markdown(
            str(self.db), str(root / "n2.md"), exclude_keys=set()).read_bytes())
        self.assertEqual(export_mod.coding_export_counts(str(self.db)),
                         {"dimensions": 1, "studies": 2})
        self.assertEqual(export_mod.coding_export_counts(str(self.db),
                                                         exclude_keys=set()),
                         {"dimensions": 1, "studies": 2})
        # 行集合：排除 G0 后只剩 G1（有复筛纳入、无值）——与矩阵同一口径
        self.assertEqual(
            [r["zotero_key"] for r in export_mod.coding_matrix_table(
                str(self.db), exclude_keys={"G0"})["rows"]], ["G1"])

    def test_sof_unaffected_row_byte_identical(self):
        item = {"outcome": "Pain", "timepoint": "12w",
                "downgrades": {"rob": "none", "inconsistency": "none",
                               "indirectness": "none", "imprecision": "none",
                               "publication_bias": "none"},
                "upgrades": {}, "final_quality": "high", "n_studies": 3,
                "override_notes": ""}
        row = grade_assessor.build_sof_table([item])["rows"][0]
        self.assertEqual(row, GOLDEN_SOF_NORMAL_ROW, row)


# ---------------------------------------------------------------------------
# D1-73：GRADE 受影响行——置信度与降级列留空，assessments 原值不变
# ---------------------------------------------------------------------------
class GradeAffectedRowTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def _grade_task(self) -> tuple[str, str]:
        task_id, base = self.new_task("irl-t1f-grade-" + uuid.uuid4().hex[:6])
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(
            self.user["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(str(db), [Article(zotero_key=key, title=f"Report {key}")
                                         for key in ("r1", "r2", "r3", "r4")], [])
        analysis.save_study(str(db), "S1", "Study 1", ["r1"])
        analysis.save_study(str(db), "S2", "Study 2", ["r2"])
        analysis.save_effect(str(db), "S1", *STRATUM, "MD", 0.5, 0.2, "r1")
        analysis.save_effect(str(db), "S2", *STRATUM, "MD", 0.6, 0.25, "r2")
        # 第二个分层用互不相关的 r3/r4 → 未受影响行照常渲染（逐字节 golden）。
        # 注意守卫按「报告对」判：r1↔r2 的 sample 关系对每个用到这对报告的
        # 分层都命中（第一轮用 r1/r2 踩过这个坑）。
        analysis.save_study(str(db), "S3", "Study 3", ["r3"])
        analysis.save_study(str(db), "S4", "Study 4", ["r4"])
        analysis.save_effect(str(db), "S3", *STRATUM2, "MD", 0.5, 0.2, "r3")
        analysis.save_effect(str(db), "S4", *STRATUM2, "MD", 0.6, 0.25, "r4")
        state = json.loads(json.dumps(DEFAULT))
        state["links"] = [_link("L1", "r1", "r2", "sample")]
        saved = self.client.put(
            f"{base}/report-evidence",
            json={"expected_revision": 0, "operation_id": str(uuid.uuid4()),
                  "state": state, "label": "Save evidence"}, headers=self.headers)
        self.assertEqual(saved.status_code, 200, saved.text)
        confirmed = self.client.post(
            f"{base}/report-evidence/relations",
            json={"expected_revision": 0, "actor_id": str(self.user["user_id"]),
                  "link_id": "L1", "action": "confirm"}, headers=self.headers)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        # 两条 GRADE 评估：STRATUM（守卫命中）与 STRATUM2（不受影响），
        # signal_sources 都带 final_quality=high（修前受影响行渲染「高 ⊕⊕⊕⊕」）。
        with closing(sqlite3.connect(db)) as conn, conn:
            for stratum in (STRATUM, STRATUM2):
                conn.execute(
                    "INSERT INTO grade_assessments(task_id,comparison,outcome,timepoint,"
                    "outcome_type,rob_downgrade,inconsistency_downgrade,indirectness_downgrade,"
                    "imprecision_downgrade,publication_bias_downgrade,large_effect_upgrade,"
                    "dose_response_upgrade,plausible_confounding_upgrade,signal_sources,"
                    "override_notes,assessor,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (task_id, stratum[0], stratum[1], stratum[2], "critical",
                     "none", "none", "none", "none", "none", "none", "none", "none",
                     json.dumps({"final_quality": "high"}), "", "tester",
                     "2026-01-01T00:00:00"))
        return task_id, base

    def test_affected_row_blank_but_stored_values_kept(self):
        task_id, base = self._grade_task()
        grade = self.client.get(base + "/analysis/grade/export",
                                headers=self.headers)
        self.assertEqual(grade.status_code, 200, grade.text)
        body = grade.json()
        by_stratum = {(a["comparison"], a["outcome"], a["timepoint"]): a
                      for a in body["assessments"]}
        hit = by_stratum[STRATUM]
        self.assertTrue(hit["review_required"], hit)
        self.assertEqual(hit["review_reason_code"], "dependent_inputs_undeclared")
        # assessments 原值不变：final_quality 与降级/升级计数都保留（修复关系后可用）
        self.assertEqual(hit["final_quality"], "high", hit)
        self.assertEqual(hit["downgrades"], {"rob": "none", "inconsistency": "none",
                                             "indirectness": "none",
                                             "imprecision": "none",
                                             "publication_bias": "none"}, hit)
        self.assertEqual(hit["upgrades"], {"large_effect": "none",
                                           "dose_response": "none",
                                           "plausible_confounding": "none"}, hit)
        self.assertIsNone(hit["n_studies"], hit)
        # SoF 表：受影响行置信度列与五列降级全部留空，Comments 只有待复核
        hit_row = next(r for r in body["rows"] if r[0].startswith(STRATUM[1]))
        self.assertEqual(hit_row[1], "—", hit_row)
        for cell in hit_row[2:8]:
            self.assertEqual(cell, "", hit_row)
        self.assertIn("待复核", hit_row[8], hit_row)
        self.assertIn("dependent_inputs_undeclared", hit_row[8], hit_row)
        # 未受影响行：与 golden 逐字节相同（研究数 2、无降级、高 ⊕⊕⊕⊕）
        clean_row = next(r for r in body["rows"] if r[0].startswith(STRATUM2[1]))
        self.assertEqual(clean_row, ["O2（T2）", "2 项研究", "无降级", "无降级",
                                     "无降级", "无降级", "无降级", "高 ⊕⊕⊕⊕", ""],
                         clean_row)

    def test_manuscript_grade_section_blank_certainty(self):
        task_id, base = self._grade_task()
        preview = self.client.get(base + "/analysis/manuscript/preview",
                                  headers=self.headers)
        self.assertEqual(preview.status_code, 200, preview.text)
        markdown = preview.json()["markdown"]
        grade_section = markdown.split("Results: GRADE", 1)[-1]
        self.assertIn("待复核", grade_section, "GRADE 节必须带待复核")
        self.assertNotIn("⊕⊕⊕⊕", grade_section.split(STRATUM2[1])[0],
                         "受影响行不得渲染置信度符号")
        self.assertIn("⊕⊕⊕⊕", grade_section, "未受影响行照常渲染置信度")


# ---------------------------------------------------------------------------
# D1-72：团队三方一致 + 存储级故障 503（server 模式）
# ---------------------------------------------------------------------------
class TeamActiveViewTests(_ServerModeClassEnv, unittest.TestCase):
    """真实建队（属主 + 一个成员）：属主归档后，成员 /progress、team-progress、
    页面取复筛队列的 /work-queue/fulltext 与属主同口径；归档键读失败 → 两个端点 503。"""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.collab = importlib.import_module("coscreen.task_collaboration")
        cls.coding_evidence = importlib.import_module("coscreen.coding_evidence")
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("t1fowner", "t1fmember"):
            user = auth_mod.create_user(name, "Irl1-T1F-Team-2026")
            cls.users[name] = {"user_id": user["id"], "username": user["username"],
                               "token": auth_mod.create_access_token(
                                   user["id"], user["username"])}
        cls._team_task()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _team_task(cls):
        collab = cls.collab
        owner = cls.users["t1fowner"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "t1f-team-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("t1fowner")).json()["task_id"]
        cls.info = tasks_mod.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id,
                owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner["user_id"],
            user_id=owner["user_id"], business_role="reconciler",
            task_id=cls.task_id)
        slug = tasks_mod.slugify_screener
        cls.user_db = {name: task_dir / f"{slug(u['username'])}.db"
                       for name, u in cls.users.items()}
        uid = cls.users["t1fmember"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner["user_id"], user_id=uid,
            business_role="coder", task_id=cls.task_id)
        # 属主（reconciler）打开参与筛选：团队进度按当前工作角色计数，没有
        # 筛选角色的成员没有初筛/复筛工作（0/0），属主行就不再体现归档排除。
        toggle = cls.client.put(
            f"/api/tasks/{cls.task_id}/collaboration/members/{owner['user_id']}/screening",
            json={"screening_enabled": True}, headers=cls._auth("t1fowner"))
        assert toggle.status_code == 200, toggle.text
        for path in cls.user_db.values():
            db_mod.init_db(path)
            workflow.migrate(path)
            cls.coding_evidence.ensure_fields(path)
        # 成员库预置同两篇文献（与属主库同键同序）：成员视角的进度总数来自
        # 本库文献表，决定/编码为空（双盲）。
        with closing(sqlite3.connect(cls.user_db["t1fmember"])) as conn, conn:
            conn.executemany(
                "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
                " VALUES (?, ?, NULL, ?)",
                [("T1F-A", "Team cohort trial of drug X", 0),
                 ("T1F-B", "Unrelated prognosis survey Y", 1)])
        # 属主经真实 HTTP 导入两篇报告
        cls.base = f"/api/tasks/{cls.task_id}"
        for key, title in (("T1F-A", "Team cohort trial of drug X"),
                           ("T1F-B", "Unrelated prognosis survey Y")):
            uploaded = cls.client.post(
                cls.base + "/import", headers=cls._auth("t1fowner"),
                files={"file": (key.lower() + ".ris", ris(title, key, "Team J"),
                                "text/plain")})
            assert uploaded.status_code == 200, uploaded.text
        # 属主筛选决定按库层直写（team 写窗按键口径不在本任务，GuardHttpTests
        # 同源的建数方式）：A 初筛纳入 + 复筛纳入
        db_mod.save_decision(str(cls.user_db["t1fowner"]), "T1F-A", "include")
        fulltext_mod.save_stage2(str(cls.user_db["t1fowner"]), "T1F-A", "include")

    def _progress(self, name):
        body = self.client.get(f"{self.base}/progress", headers=self._auth(name))
        self.assertEqual(body.status_code, 200, body.text)
        return body.json()

    def _team_progress(self, name):
        body = self.client.get(f"{self.base}/team-progress",
                               headers=self._auth(name))
        self.assertEqual(body.status_code, 200, body.text)
        return body.json()

    def _fulltext_queue(self, name):
        """页面取复筛队列的接口：按工作队列资格计数，不看本人的初筛纳入。"""
        body = self.client.get(f"{self.base}/work-queue/fulltext",
                               headers=self._auth(name))
        self.assertEqual(body.status_code, 200, body.text)
        return body.json()

    def _archive(self, key, tag, disposition="import_error_outside_scope"):
        batches = self.client.get(self.base + "/import-batches",
                                  headers=self._auth("t1fowner")).json()["batches"]
        file_id = None
        for batch in batches:
            occ = self.client.get(
                f"{self.base}/import-batches/{batch['id']}/occurrences?limit=10",
                headers=self._auth("t1fowner")).json()["items"]
            if any(o.get("report_id") == key for o in occ):
                detail = self.client.get(
                    f"{self.base}/import-batches/{batch['id']}",
                    headers=self._auth("t1fowner")).json()
                file_id = detail["files"][0]["file_id"]
                break
        self.assertIsNotNone(file_id, key)
        preview = self.client.post(
            self.base + "/review-corrections/preview",
            headers=self._auth("t1fowner"),
            json={"kind": "withdraw", "scope": {"file_ids": [file_id]},
                  "options": {"count_disposition": disposition,
                              "report_resolutions": [
                                  {"report_id": key,
                                   "action": "archive_with_history",
                                   "basis": "t1f-team"}]}}).json()
        self.assertTrue(preview["can_commit"], (key, preview.get("issues")))
        receipt = self.client.post(
            self.base + "/review-corrections/commit",
            headers={**self._auth("t1fowner"),
                     "Idempotency-Key": "t1f-team-" + tag},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        return receipt.json()["operation_id"]

    def test_owner_and_member_views_stay_consistent(self):
        owner = "t1fowner"
        member = "t1fmember"

        def rows_by_user(tp):
            return {row["username"]: row for row in tp["members"]}

        # 归档前：属主 stage1 total=2/screened=1、成员 stage1 total=2（双盲：成员
        # 库无决定）。团队任务的进度按工作队列资格计数：初筛尚未由全队定论
        # （成员未投），复筛与编码工作域为空——两段对属主和成员都是 0，与
        # work-queue 同口径。
        for name in (owner, member):
            p = self._progress(name)
            self.assertEqual(p["stage1"]["total"], 2, (name, p["stage1"]))
            self.assertEqual(p["stage1"]["screened"], 1 if name == owner else 0,
                             (name, p["stage1"]))
            self.assertEqual(p["stage2"]["total"], 0, (name, p["stage2"]))
            self.assertEqual(p["coding"]["total"], 0, (name, p["coding"]))
        # 复筛队列同口径：初筛还没由全队定论（成员没投），属主和成员的队列
        # 都是空。按本人库口径数「初筛纳入的那几篇」的旧队列接口已经撤了，
        # 所以属主纳入过的那一篇不单独出现在队列里。
        for name in (owner, member):
            queue = self._fulltext_queue(name)
            self.assertEqual([i["zotero_key"] for i in queue["queue"]], [],
                             (name, queue))
        rows = rows_by_user(self._team_progress(owner))
        self.assertEqual(rows[owner]["stage1"]["total"], 2, rows)
        self.assertEqual(rows[owner]["stage1"]["completed"], 1, rows)
        self.assertEqual(rows[owner]["stage2"]["total"], 0, rows)
        self.assertEqual(rows[owner]["coding"]["total"], 0, rows)
        self.assertEqual(rows[member]["stage1"]["total"], 2, rows)
        self.assertEqual(rows[member]["stage1"]["completed"], 0, rows)
        self.assertEqual(rows[member]["stage2"]["total"], 0, rows)
        self.assertEqual(rows[member]["coding"]["total"], 0, rows)

        # 归档 B（未筛）：三方 stage1 total 同时 2→1（成员视角按属主库归档键）
        self._archive("T1F-B", "b")
        for name in (owner, member):
            p = self._progress(name)
            self.assertEqual(p["stage1"]["total"], 1, (name, p["stage1"]))
            self.assertEqual(p["stage1"]["screened"], 1 if name == owner else 0,
                             (name, p["stage1"]))
            self.assertEqual(p["stage2"]["total"], 0, (name, p["stage2"]))
        rows = rows_by_user(self._team_progress(owner))
        self.assertEqual(rows[owner]["stage1"]["total"], 1, rows)
        self.assertEqual(rows[member]["stage1"]["total"], 1, rows)

        # 归档 A（已筛纳入）：三方三段同时归零；复筛队列空
        op_a = self._archive("T1F-A", "a", disposition="correction_after_screening")
        for name in (owner, member):
            p = self._progress(name)
            self.assertEqual(p["stage1"]["total"], 0, (name, p["stage1"]))
            self.assertEqual(p["stage1"]["screened"], 0, (name, p["stage1"]))
            self.assertEqual(p["stage2"]["total"], 0, (name, p["stage2"]))
            self.assertEqual(p["coding"]["total"], 0, (name, p["coding"]))
        self.assertEqual(self._fulltext_queue(owner)["queue"], [])
        rows = rows_by_user(self._team_progress(owner))
        for name in (owner, member):
            self.assertEqual(rows[name]["stage1"]["total"], 0, rows)
            self.assertEqual(rows[name]["stage2"]["total"], 0, rows)
            self.assertEqual(rows[name]["coding"]["total"], 0, rows)

        # restore A：三方回到「只剩 B 归档」的口径（stage1 total=1、复筛队列仍为空）
        preview = self.client.post(
            self.base + "/review-corrections/preview",
            headers=self._auth(owner),
            json={"kind": "restore", "scope": {"operation_id": op_a},
                  "options": {}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.client.post(
            self.base + "/review-corrections/commit",
            headers={**self._auth(owner), "Idempotency-Key": "t1f-team-restore-a"},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        for name in (owner, member):
            p = self._progress(name)
            self.assertEqual(p["stage1"]["total"], 1, (name, p["stage1"]))
            self.assertEqual(p["stage1"]["screened"], 1 if name == owner else 0,
                             (name, p["stage1"]))
            self.assertEqual(p["stage2"]["total"], 0, (name, p["stage2"]))
        self.assertEqual([i["zotero_key"] for i in
                          self._fulltext_queue(owner)["queue"]], [])

        # 存储级故障（最后做，不留烂摊子）：属主库归档表坏结构 →
        # 属主/成员各端点 503 storage_unavailable，响应体不含归档键
        _break_archive_table(self.user_db[owner])
        for name in (owner, member):
            for path in ("/progress",):
                resp = self.client.get(self.base + path, headers=self._auth(name))
                self.assertEqual(resp.status_code, 503, (name, path, resp.text[:200]))
                self.assertNotIn("T1F-A", resp.text, (name, path))
            resp = self.client.get(self.base + "/team-progress",
                                   headers=self._auth(name))
            self.assertEqual(resp.status_code, 503, (name, resp.text[:200]))
            self.assertNotIn("T1F-A", resp.text, name)
            detail = resp.json()["detail"]
            self.assertTrue(isinstance(detail, dict)
                            and detail.get("error_code") == "storage_unavailable",
                            (name, detail))


# ---------------------------------------------------------------------------
# 小整改（裁定一.1）：写回执 progress/screening 与 /progress 同口径；
# 归档键读失败时写仍 200 + 旧口径快照 + archive_state_unknown=true
# ---------------------------------------------------------------------------
class ReceiptProgressTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def _three_reports(self, prefix):
        task, base = self.new_task(prefix)
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "RC-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B", "RC-B"))
        self.upload(base, "c.ris", ris("Distinct prevalence study design C", "RC-C"))
        keys = self.article_keys(task)
        return (task, base,
                next(k for k in keys if k.endswith("-A")),
                next(k for k in keys if k.endswith("-B")),
                next(k for k in keys if k.endswith("-C")))

    def _file_for(self, base, key):
        for item in self.files(base):
            occ = self.client.get(
                f"{base}/import-batches/{item['batch_id']}/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == key for o in occ):
                return item["file_id"]
        self.fail(key)

    def _post_decision(self, base, key, decision, stage="screen"):
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        return self.client.post(base + route, headers=self.headers,
                                json={"zotero_key": key, "decision": decision,
                                      "reason": "", "notes": "", "tags": None,
                                      "expected_policy_version": version})

    def test_decision_and_stage2_receipts_exclude_archived(self):
        task, base, key_a, key_b, key_c = self._three_reports("irl-t1f-rcpt")
        self.decide(base, key_a, "include", "screen")
        self.decide(base, key_a, "include", "fulltext")
        self.archive(base, self._file_for(base, key_b), key_b, "rb")
        # 初筛写回执：total=2（A、C），screened=2（A+本次 C）；无 unknown
        resp = self._post_decision(base, key_c, "include", "screen")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["progress"]["total"], 2, body)
        self.assertEqual(body["progress"]["screened"], 2, body)
        self.assertNotIn("archive_state_unknown", body)
        # 复筛写回执同口径
        resp = self._post_decision(base, key_c, "include", "fulltext")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["progress"]["total"], 2, body)
        self.assertNotIn("archive_state_unknown", body)
        # 读失败：写仍 200 + 旧口径快照（total=3 含已归档 B）+ unknown 标记
        _break_archive_table(self.owner_db(task))
        resp = self._post_decision(base, key_c, "exclude", "screen")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body.get("archive_state_unknown"), body)
        self.assertEqual(body["progress"]["total"], 3, body)
        self.assertEqual(body["progress"]["screened"], 2, body)
        # 复筛读失败同口径（A 初筛纳入 → eligible；C 已被改成 exclude 不可复筛）
        resp = self._post_decision(base, key_a, "include", "fulltext")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body.get("archive_state_unknown"), body)
        self.assertEqual(body["progress"]["total"], 1, body)

    def test_title_duplicate_receipts_follow_archive_and_unknown(self):
        task, base, key_a, key_b, key_c = self._three_reports("irl-t1f-tdup")
        stamp = "2026-01-01T00:00:00"
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute(
                "INSERT INTO title_duplicate_reviews(review_id,normalized_title,status,"
                "members_json,keeper_key,decision_by,created_at,updated_at) "
                "VALUES('t1f-td','g:t1f','pending','[]','','me',?,?)", (stamp, stamp))
            conn.execute(
                "INSERT INTO title_duplicate_members(review_id,zotero_key,"
                "imported_in_batch) VALUES('t1f-td',?,1)", (key_a,))
        self.archive(base, self._file_for(base, key_b), key_b, "tb")
        # 裁决回执：screening 排除已归档 B（total=2），无 unknown
        resp = self.client.post(base + "/title-duplicate-reviews/t1f-td",
                                headers=self.headers,
                                json={"decision": "not_duplicate", "keeper_key": ""})
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        # 进度在裁决**之后**取：组已 not_duplicate → A 重新计入；归档 B 被过滤
        self.assertEqual(body["screening"]["total"], 2, body)
        self.assertNotIn("archive_state_unknown", body)
        # 撤销回执同口径（组回到 pending → 待复核组成员 A 再被排除，剩 C）
        resp = self.client.post(base + "/title-duplicate-undo", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["screening"]["total"], 1, body)
        self.assertNotIn("archive_state_unknown", body)
        # 读失败：仍 200 + 旧口径（total=3）+ unknown
        _break_archive_table(self.owner_db(task))
        resp = self.client.post(base + "/title-duplicate-reviews/t1f-td",
                                headers=self.headers,
                                json={"decision": "not_duplicate", "keeper_key": ""})
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body.get("archive_state_unknown"), body)
        # 未过滤：裁决后组为 not_duplicate（undo 不回 pending）→ A + B + C = 3
        self.assertEqual(body["screening"]["total"], 3, body)


class ImportReceiptTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    """裁定一.1（#13）：导入回执 progress 与 /progress 同口径；读失败
    archive_state_unknown（导入提交已成功，不得 503/不得回滚）。"""

    def test_import_receipt_excludes_archived_and_unknown(self):
        task, base = self.new_task("irl-t1f-imp")
        # 两篇分两个文件导入（单文件多报告撤回会 scope_mixes_count_dispositions）
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "RI-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B", "RI-B"))
        keys = self.article_keys(task)
        self.assertEqual(len(keys), 2, keys)
        key_a = next(k for k in keys if k.endswith("-A"))
        key_b = next(k for k in keys if k.endswith("-B"))
        self.decide(base, key_a, "include", "screen")  # 任务转受保护
        self.archive(base, self._file_for_imp(base, key_b), key_b, "ib",
                     disposition="eligible_search_removed_before_screening")
        # 受保护任务再导入 → 暂存；回执 progress 过滤已归档 B（total=1：仅 A）
        resp = self.client.post(base + "/import", headers=self.headers,
                                files={"file": ("c.ris",
                                                ris("Distinct prevalence study design C", "RI-C"),
                                                "text/plain")})
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["progress"]["total"], 1, body)
        self.assertNotIn("archive_state_unknown", body)
        # 读失败：导入照常成功 + 旧口径快照（total=2：A + 已归档 B）+ unknown
        _break_archive_table(self.owner_db(task))
        resp = self.client.post(base + "/import", headers=self.headers,
                                files={"file": ("d.ris",
                                                ris("Second unrelated cohort study D", "RI-D"),
                                                "text/plain")})
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body.get("archive_state_unknown"), body)
        self.assertEqual(body["progress"]["total"], 2, body)

    def _file_for_imp(self, base, key):
        for item in self.files(base):
            occ = self.client.get(
                f"{base}/import-batches/{item['batch_id']}/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == key for o in occ):
                return item["file_id"]
        self.fail(key)


# ---------------------------------------------------------------------------
# 小整改（裁定一.2）：召回证书（读接口）同口径 + 读失败结构化 503
# ---------------------------------------------------------------------------
class StopCertificateTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def test_check_excludes_archived_and_503_on_read_failure(self):
        task, base = self.new_task("irl-t1f-cert")
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "SC-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B", "SC-B"))
        keys = self.article_keys(task)
        key_a = next(k for k in keys if k.endswith("-A"))
        key_b = next(k for k in keys if k.endswith("-B"))
        self.decide(base, key_a, "include", "screen")
        file_id = None
        for item in self.files(base):
            occ = self.client.get(
                f"{base}/import-batches/{item['batch_id']}/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == key_b for o in occ):
                file_id = item["file_id"]
        self.assertIsNotNone(file_id)
        self.archive(base, file_id, key_b, "cb")
        url = base + "/al/stop-certificate/check?comparison=C&outcome=O&timepoint=T"
        resp = self.client.get(url, headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["total_records"], 1, body)   # 仅 A（B 已归档）
        self.assertEqual(body["screened_count"], 1, body)
        self.assertEqual(body["found_relevant"], 1, body)
        _break_archive_table(self.owner_db(task))
        resp = self.client.get(url, headers=self.headers)
        self.assertEqual(resp.status_code, 503, resp.text[:200])
        self.assertEqual(resp.json()["detail"]["error_code"], "storage_unavailable")


# ---------------------------------------------------------------------------
# 小整改（裁定一.3）：trace current_progress 优先用属主库归档键
# （paths["shared"] 即宿主注入的 _coding_owner_db）
# ---------------------------------------------------------------------------
class TeamTraceCurrentProgressTests(_ServerModeClassEnv, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        import importlib
        cls.collab = importlib.import_module("coscreen.task_collaboration")
        cls.coding_evidence = importlib.import_module("coscreen.coding_evidence")
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("t1ftowner", "t1ftmember"):
            user = auth_mod.create_user(name, "Irl1-T1F-Team-2026")
            cls.users[name] = {"user_id": user["id"], "username": user["username"],
                               "token": auth_mod.create_access_token(
                                   user["id"], user["username"])}
        cls._team_task()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @classmethod
    def _auth(cls, name):
        return {"Authorization": "Bearer " + cls.users[name]["token"]}

    @classmethod
    def _team_task(cls):
        collab = cls.collab
        owner = cls.users["t1ftowner"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "t1f-trace-" + uuid.uuid4().hex[:8]},
            headers=cls._auth("t1ftowner")).json()["task_id"]
        info = tasks_mod.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        if not cls.collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=cls.task_id, owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner["user_id"],
            user_id=owner["user_id"], business_role="reconciler",
            task_id=cls.task_id)
        slug = tasks_mod.slugify_screener
        cls.user_db = {name: task_dir / f"{slug(u['username'])}.db"
                       for name, u in cls.users.items()}
        uid = cls.users["t1ftmember"]["user_id"]
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=uid, role="coder", task_id=cls.task_id)
        collab.set_business_role(
            cls.collab_path, actor_user_id=owner["user_id"], user_id=uid,
            business_role="coder", task_id=cls.task_id)
        for path in cls.user_db.values():
            db_mod.init_db(path)
            workflow.migrate(path)
            cls.coding_evidence.ensure_fields(path)
        with closing(sqlite3.connect(cls.user_db["t1ftmember"])) as conn, conn:
            conn.executemany(
                "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
                " VALUES (?, ?, NULL, ?)",
                [("TT-A", "Trace cohort trial of drug X", 0),
                 ("TT-B", "Unrelated prognosis survey Y", 1)])
        cls.base = f"/api/tasks/{cls.task_id}"
        for key, title in (("TT-A", "Trace cohort trial of drug X"),
                           ("TT-B", "Unrelated prognosis survey Y")):
            uploaded = cls.client.post(
                cls.base + "/import", headers=cls._auth("t1ftowner"),
                files={"file": (key.lower() + ".ris",
                                ris(title, key, "Trace J"), "text/plain")})
            assert uploaded.status_code == 200, uploaded.text

    def _summary(self, name):
        body = self.client.get(self.base + "/trace/summary",
                               headers=self._auth(name))
        self.assertEqual(body.status_code, 200, body.text)
        return body.json()["current_progress"]

    def test_member_current_progress_excludes_owner_archived(self):
        owner = "t1ftowner"
        member = "t1ftmember"
        # 归档 B（未筛）前：成员 current_progress.screen.total=2（成员库文献）
        before = self._summary(member)
        self.assertEqual(before["screen"]["total"], 2, before)
        self.assertTrue(before["screen"]["available"], before)
        # 属主撤回 B 并归档
        batches = self.client.get(self.base + "/import-batches",
                                  headers=self._auth(owner)).json()["batches"]
        file_id = None
        for batch in batches:
            occ = self.client.get(
                f"{self.base}/import-batches/{batch['id']}/occurrences?limit=10",
                headers=self._auth(owner)).json()["items"]
            if any(o.get("report_id") == "TT-B" for o in occ):
                detail = self.client.get(
                    f"{self.base}/import-batches/{batch['id']}",
                    headers=self._auth(owner)).json()
                file_id = detail["files"][0]["file_id"]
        self.assertIsNotNone(file_id)
        preview = self.client.post(
            self.base + "/review-corrections/preview", headers=self._auth(owner),
            json={"kind": "withdraw", "scope": {"file_ids": [file_id]},
                  "options": {"count_disposition": "import_error_outside_scope",
                              "report_resolutions": [
                                  {"report_id": "TT-B",
                                   "action": "archive_with_history",
                                   "basis": "t1f-trace"}]}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.client.post(
            self.base + "/review-corrections/commit",
            headers={**self._auth(owner), "Idempotency-Key": "t1f-trace-b"},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        # 成员 current_progress：screen.total 2→1（按属主库归档键过滤）
        after = self._summary(member)
        self.assertEqual(after["screen"]["total"], 1, after)
        self.assertTrue(after["screen"]["available"], after)
        # 属主视角一致
        owner_summary = self._summary(owner)
        self.assertEqual(owner_summary["screen"]["total"], 1, owner_summary)
        # 属主库归档表坏结构：trace 段降级 unavailable（本模块既有口径，非 503）
        _break_archive_table(self.user_db[owner])
        degraded = self._summary(member)
        self.assertFalse(degraded["screen"]["available"], degraded)
        self.assertFalse(degraded["coding"]["available"], degraded)


# ---------------------------------------------------------------------------
# 二轮（D1-76/复审应修 A）：属主库不可解析——写回执仍 200 + unknown；读端点结构化 503
# ---------------------------------------------------------------------------
class OwnerUnresolvableTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def _setup(self, prefix):
        task, base = self.new_task(prefix)
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "OU-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B", "OU-B"))
        keys = self.article_keys(task)
        key_a = next(k for k in keys if k.endswith("-A"))
        key_b = next(k for k in keys if k.endswith("-B"))
        return task, base, key_a, key_b

    def _pending_group(self, task, key_a, review_id):
        stamp = "2026-01-01T00:00:00"
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute(
                "INSERT INTO title_duplicate_reviews(review_id,normalized_title,status,"
                "members_json,keeper_key,decision_by,created_at,updated_at) "
                "VALUES(?,?,'pending','[]','','me',?,?)",
                (review_id, "g:" + review_id, stamp, stamp))
            conn.execute(
                "INSERT INTO title_duplicate_members(review_id,zotero_key,"
                "imported_in_batch) VALUES(?,?,1)", (review_id, key_a))

    @contextlib.contextmanager
    def _owner_broken(self, task_id, mode):
        """两种注入（flag 委托式）：

        - raise：get_owner 被替换为「flag 开即抛 OwnerUnavailableError、flag
          关走原实现」——写分类/守卫在 flag 关时照常成功，写提交后翻 flag
          即复现复审插桩场景（写已提交、归档/属主读取失败）；
        - lock：协作库存在并被 BEGIN EXCLUSIVE 独占锁（真实锁忙故障）。
        """
        original = self.collab.get_owner

        if mode == "raise":
            # 复审插桩口径：单次决策写共调用 get_owner 7 次（1–6 = 分类/守卫/
            # 可见性，7 = 提交后的归档/属主读取）。state["fail"]=True 且计数
            # >thr（缺省 6；读端点用例置 0）时抛错——写提交在前、归档读失败
            # 在后，精确复现 D1-76 场景。
            state = {"fail": False, "n": 0, "thr": 6}

            def _flaky(store, **kwargs):
                state["n"] += 1
                if state["fail"] and state["n"] > state["thr"]:
                    raise self.collab.OwnerUnavailableError("injected")
                return original(store, **kwargs)
            with mock.patch.object(self.collab, "get_owner", side_effect=_flaky):
                yield state
            return
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        store_path = self.collab.shared_store_path(info.dir)
        if not store_path.is_file():
            self.collab.initialize_task_store(
                info.dir, task_id=task_id,
                owner_user_id=self.user["user_id"],
                owner_username=self.user["username"])
        conn = sqlite3.connect(str(store_path), timeout=0.2, isolation_level=None)
        try:
            conn.execute("BEGIN EXCLUSIVE")
            yield
        finally:
            conn.close()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.collab = importlib.import_module("coscreen.task_collaboration")

    def _post_decision(self, base, key, decision, stage="screen", version=None):
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        if version is None:
            version = self.client.get(base + "/workflow-settings",
                                      headers=self.headers).json()["version"]
        return self.client.post(base + route, headers=self.headers,
                                json={"zotero_key": key, "decision": decision,
                                      "reason": "", "notes": "", "tags": None,
                                      "expected_policy_version": version})

    def test_receipts_still_200_and_writes_effective(self):
        """D1-76（确定性版，复审 D2-1 要点 1）：单一注入 = 归档表改名重建为缺
        ``report_id`` 列（真实 ``ArchiveUnavailable``），``get_owner`` 保持健康。
        四类写回执（决策保存 ×2、标题重复裁决与撤销、导入提交）在归档键读失败
        下断言：200、写入落库、进度块旁 ``archive_state_unknown: true``；
        注入前读成功时不带该字段。"""
        task, base, key_a, key_b = self._setup("irl-t1f-ou")
        self._pending_group(task, key_a, "ou-td")
        # 健康库：裁决 ou-td（解除 A 的禁筛）、A、B 初筛纳入——回执 200 无标记
        resp = self.client.post(base + "/title-duplicate-reviews/ou-td",
                                headers=self.headers,
                                json={"decision": "not_duplicate", "keeper_key": ""})
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertNotIn("archive_state_unknown", resp.json())
        resp = self._post_decision(base, key_b, "include", "screen")
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertNotIn("archive_state_unknown", resp.json())
        resp = self._post_decision(base, key_a, "include", "screen")
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertNotIn("archive_state_unknown", resp.json())
        # 注入 A：归档键读失败（写已成功，回执不得 503）
        _break_archive_table(self.owner_db(task))
        # (1) 初筛决策回执：B 改 exclude → 200 + unknown，写入落库
        resp = self._post_decision(base, key_b, "exclude", "screen")
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertTrue(resp.json().get("archive_state_unknown"), resp.text[:200])
        # (2) 复筛决策回执：A 初筛纳入 → 可复筛
        resp = self._post_decision(base, key_a, "include", "fulltext")
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertTrue(resp.json().get("archive_state_unknown"), resp.text[:200])
        # (3) 标题重复裁决回执：ou-td-2（成员 B）→ not_duplicate
        self._pending_group(task, key_b, "ou-td-2")
        resp = self.client.post(base + "/title-duplicate-reviews/ou-td-2",
                                headers=self.headers,
                                json={"decision": "not_duplicate", "keeper_key": ""})
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertTrue(resp.json().get("archive_state_unknown"), resp.text[:200])
        # (4) 标题重复撤销回执：撤销 ou-td → pending
        resp = self.client.post(base + "/title-duplicate-undo",
                                headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertTrue(resp.json().get("archive_state_unknown"), resp.text[:200])
        # (5) 导入提交回执：受保护任务 → 暂存导入，批次数 +1
        resp = self.client.post(base + "/import", headers=self.headers,
                                files={"file": ("c.ris",
                                                ris("Owner unresolvable study C", "OU-C"),
                                                "text/plain")})
        self.assertEqual(resp.status_code, 200, resp.text[:200])
        self.assertTrue(resp.json().get("archive_state_unknown"), resp.text[:200])
        # 写入落库（直接查库，确定性；坏归档表不影响这些表）
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            decisions = dict(conn.execute(
                "SELECT zotero_key, decision FROM decisions"))
            stage2 = dict(conn.execute(
                "SELECT zotero_key, decision FROM stage2_decisions"))
            td = dict(conn.execute(
                "SELECT review_id, status FROM title_duplicate_reviews "
                "WHERE review_id IN ('ou-td','ou-td-2')"))
            batches = list(conn.execute("SELECT COUNT(*) FROM workflow_import_batches"))[0][0]
        self.assertEqual(decisions.get(key_b), "exclude", decisions)
        self.assertEqual(decisions.get(key_a), "include", decisions)
        self.assertEqual(stage2.get(key_a), "include", stage2)
        # 撤销回执撤销的是**最后一次**裁决（ou-td-2）→ ou-td-2 回 pending
        # （undo 的写已生效佐证）；ou-td 保持 not_duplicate
        self.assertEqual(td.get("ou-td"), "not_duplicate", td)
        self.assertEqual(td.get("ou-td-2"), "pending", td)
        self.assertGreaterEqual(batches, 3, batches)

    def test_owner_unresolvable_read_endpoints_global_string_503(self):
        task, base, key_a, key_b = self._setup("irl-t1f-ou2")
        for mode in ("raise", "lock"):
            with self.subTest(mode=mode):
                with self._owner_broken(task, mode) as flag:
                    if flag is not None:
                        flag["fail"] = True
                        flag["thr"] = 0  # 读端点：任一属主解析调用失败即注入  # raise 模式：全程失败（经辅助 → 结构化）
                    for path in ("/progress", "/team-progress",
                                 "/al/stop-certificate/check?comparison=C&outcome=O&timepoint=T",
                                 "/export/matrix"):
                        resp = self.client.get(base + path, headers=self.headers)
                        self.assertEqual(resp.status_code, 503,
                                         (mode, path, resp.text[:160]))
                        detail = resp.json()["detail"]
                        # 实测（两种注入一致）：这些端点在属主解析层（路由体内的
                        # _screener_db server 分支/可见性层，先于辅助）即失败 →
                        # 全局处理器字符串 503（D1-74 既有形状，503 表分类三）。
                        # 辅助的结构化译码在「归档读本身是第一个失败点」的路径生效
                        # （写回执：200 + archive_state_unknown，见 receipts 用例）。
                        self.assertIsInstance(detail, str, (mode, path, detail))
                        self.assertIn("任务属主状态暂时无法确认", detail, (mode, path))

    def test_helper_translates_owner_unavailable_to_structured_503(self):
        """复审 S-1：辅助（_archived_report_keys_for_view）是第一个失败点时
        （/progress 第 3 次 get_owner 即辅助那次，前两次为可见性/守卫），
        OwnerUnavailableError 必须被译成结构化 503 storage_unavailable——
        撤掉辅助里的 OwnerUnavailableError 捕获，本用例变红（复审变异 n3）。"""
        task, base = self.new_task("irl-t1f-ou3")
        self.upload(base, "a.ris", ris("Structured probe report A", "SU-A"))
        info = tasks_mod.find_task(task, main_mod.DATA_DIR)
        store_path = self.collab.shared_store_path(info.dir)
        if not store_path.is_file():
            self.collab.initialize_task_store(
                info.dir, task_id=task,
                owner_user_id=self.user["user_id"],
                owner_username=self.user["username"])
        original = self.collab.get_owner
        state = {"n": 0}

        def flaky(store, **kwargs):
            state["n"] += 1
            if state["n"] >= 3:  # 第 3 次 = _archived_report_keys_for_view 那次
                raise self.collab.OwnerUnavailableError("injected")
            return original(store, **kwargs)

        with mock.patch.object(self.collab, "get_owner", side_effect=flaky):
            resp = self.client.get(base + "/progress", headers=self.headers)
        self.assertEqual(resp.status_code, 503, resp.text[:200])
        detail = resp.json()["detail"]
        self.assertTrue(isinstance(detail, dict)
                        and detail.get("error_code") == "storage_unavailable",
                        (detail,))


# ---------------------------------------------------------------------------
# 二轮（D1-72/复审应修 B）：批次详情 current_screening_total 同口径
# ---------------------------------------------------------------------------
class ScreeningTotalTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def test_batch_detail_screening_total_follows_archive(self):
        task, base = self.new_task("irl-t1f-st")
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "ST-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B", "ST-B"))
        keys = self.article_keys(task)
        key_a = next(k for k in keys if k.endswith("-A"))
        key_b = next(k for k in keys if k.endswith("-B"))
        self.decide(base, key_a, "include", "screen")
        batch_a = None
        for item in self.files(base):
            occ = self.client.get(
                base + "/import-batches/" + item["batch_id"] + "/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == key_a for o in occ):
                batch_a = item["batch_id"]
        self.assertIsNotNone(batch_a)
        body = self.client.get(base + "/import-batches/" + batch_a,
                               headers=self.headers).json()
        self.assertEqual(body["current_screening_total"], 2, body)
        file_id = None
        for item in self.files(base):
            occ = self.client.get(
                base + "/import-batches/" + item["batch_id"] + "/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == key_b for o in occ):
                file_id = item["file_id"]
        self.archive(base, file_id, key_b, "st")
        articles_total = self.client.get(base + "/articles",
                                         headers=self.headers).json()["total"]
        body = self.client.get(base + "/import-batches/" + batch_a,
                               headers=self.headers).json()
        self.assertEqual(body["current_screening_total"], articles_total, body)
        self.assertEqual(body["current_screening_total"], 1, body)


# ---------------------------------------------------------------------------
# 二轮（D1-72/复审应修 C）：/export/ris 与 /export/highlights 当前导出排除
# ---------------------------------------------------------------------------
class CurrentExportTests(_ServerModeClassEnv, Helpers, unittest.TestCase):
    def test_ris_and_highlights_exclude_archived_then_restore(self):
        task, base = self.new_task("irl-t1f-exp")
        self.upload(base, "a.ris", ris("Solitary cohort trial of therapy A", "CE-A"))
        self.upload(base, "b.ris", ris("Unrelated diagnostic accuracy survey B", "CE-B"))
        keys = self.article_keys(task)
        key_a = next(k for k in keys if k.endswith("-A"))
        key_b = next(k for k in keys if k.endswith("-B"))
        self.decide(base, key_a, "include", "screen")
        self.decide(base, key_b, "include", "screen")
        db = self.owner_db(task)
        fulltext_mod.add_highlight(str(db), key_a, 1, "highlight body of therapy A")
        fulltext_mod.add_highlight(str(db), key_b, 1, "highlight body of survey B")
        ris_url = base + "/export/ris?decision=include&source=stage1"
        ris_before = self.client.get(ris_url, headers=self.headers)
        self.assertEqual(ris_before.status_code, 200, ris_before.text[:200])
        self.assertIn(key_b.encode(), ris_before.content)
        md_before = self.client.get(base + "/export/highlights", headers=self.headers)
        self.assertEqual(md_before.status_code, 200, md_before.text[:200])
        self.assertIn(b"highlight body of survey B", md_before.content)
        file_id = None
        for item in self.files(base):
            occ = self.client.get(
                base + "/import-batches/" + item["batch_id"] + "/occurrences?limit=10",
                headers=self.headers).json()["items"]
            if any(o.get("report_id") == key_b for o in occ):
                file_id = item["file_id"]
        self.assertIsNotNone(file_id)
        op = self.archive(base, file_id, key_b, "ce",
                          disposition="correction_after_screening")
        ris_after = self.client.get(ris_url, headers=self.headers)
        self.assertEqual(ris_after.status_code, 200, ris_after.text[:200])
        self.assertNotIn(key_b.encode(), ris_after.content)
        self.assertIn(key_a.encode(), ris_after.content)
        md_after = self.client.get(base + "/export/highlights", headers=self.headers)
        self.assertEqual(md_after.status_code, 200, md_after.text[:200])
        self.assertNotIn(key_b.encode(), md_after.content)
        self.assertNotIn(b"highlight body of survey B", md_after.content)
        self.restore(base, op, "ce")
        ris_back = self.client.get(ris_url, headers=self.headers)
        self.assertIn(key_b.encode(), ris_back.content)
        md_back = self.client.get(base + "/export/highlights", headers=self.headers)
        self.assertIn(b"highlight body of survey B", md_back.content)


if __name__ == "__main__":
    unittest.main()
