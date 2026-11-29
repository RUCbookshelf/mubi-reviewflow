# -*- coding: utf-8 -*-
"""INT-A 联验（D1-75 / D2-29）：综合端点回放 + 复算包复核状态。

任务 1 的研究图守卫（D1-49）与任务 2 的冻结回放/复算包在同两个端点上并存后，
本文件钉住它们**一起**的行为——单看任何一侧的套件都看不到的接缝：

1. 端点联验
   - 保存运行 → 建立已确认样本关系（R1~R2 跨研究）→ 研究图命令命中运行
     （标 ``requires_review``）；
   - 现算（不带 ``run_id``）→ 结构化 409（``params.guidance`` 可读）；
   - 带 ``run_id`` 回放 → 200，``result`` 与保存时逐字节相同（掩掉三个复核
     附加字段），``review_status == "requires_review"``、``review_reason`` 说明原因；
   - 确认复核（B3b-1 确认端点）后再回放 → ``current``，结果不变；
   - 没有任何关系问题时：回放给 ``current``，现算与回放都不回归。
2. 复算包联验（D2-29）
   - ``requires_review`` 的运行：预览与下载包照常 200（历史可读），预览的
     ``verification`` 与包内 ``manifest.json`` 带 ``review_status``/
     ``review_reason``；``specification.json`` 与 README 明示「输入待复核」；
     支持等级/可复现性判定不因 ``review_status`` 改变；
   - 包内无任务级标识（沿用任务 2 的隐私扫描做法）；
   - 证据导出（``REVIEWFLOW_R_EVIDENCE_DIR``）的记录同样带标记。
3. **摘要口径**（联验发现的跨泳道缺陷）：任务 1 保存端按 D1-67② 把
   ``selection_gaps``/``issues`` 排除在哈希体外，任务 2 若只去 ``data_sha256``
   会把每个新运行判成 ``digest_mismatch`` 并降级——这里逐项钉住两端同口径。

不设 ``REVIEWFLOW_MODE``（任务 1 的 ``test_irl_*`` 一律不设）：单人任务即可。
运行：``pytest build/tests/test_irl_joint_reproduction.py -q``。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_inta_joint_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from _irl_b4b2_common import Base  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend.report_evidence_api import DEFAULT  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import reproduction  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402
from coscreen.reproduction_bundle import MAX_BUNDLE_BYTES, build_bundle  # noqa: E402
from coscreen.security import sanitize_component  # noqa: E402

SPEC = {"comparison": "C", "outcome": "O", "timepoint": "T",
        "measure": "MD", "model": "random", "ci_method": "normal"}
REVIEW_KEYS = ("review_status", "review_reason", "review_marked_at",
               "review_status_unknown")


def tearDownModule():
    _FIXTURE.cleanup()


class _Stripped(dict):
    """无 ``review_*`` 键的运行副本（用于「判定不因复核状态改变」对比）。"""


class JointReproductionTests(Base):
    """任务 1 守卫 × 任务 2 冻结回放/复算包的联验。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

    # -- 夹具 -------------------------------------------------------------
    def _task_with_effects(self, name: str):
        task_id, base, db = self.new_task(name)
        db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                    for key in ("R1", "R2", "R3")], [])
        for sid in ("S1", "S2", "S3"):
            analysis.save_study(db, sid, f"Study {sid[:1]}", [f"R{sid[1]}"])
        analysis.save_effect(db, "S1", "C", "O", "T", "MD", 0.5, 0.2, "R1",
                             {"effect_direction": "first_vs_second"},
                             entry_method="manual")
        analysis.save_effect(db, "S2", "C", "O", "T", "MD", 0.6, 0.25, "R2",
                             {"effect_direction": "first_vs_second"},
                             entry_method="manual")
        analysis.save_effect(db, "S3", "C", "O", "T", "MD", 0.7, 0.3, "R3",
                             {"effect_direction": "first_vs_second"},
                             entry_method="manual")
        # 迁移链（含 17：依赖表 + 复核状态表）——研究图命令的运行标记依赖它们。
        store_mod.migrate(db)
        return task_id, base, db

    def _create_run(self, base: str) -> str:
        response = self.client.post(base + "/analysis/runs",
                                    headers=self.headers, json=SPEC)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()["run_id"]

    def test_stale_source_revision_rejects_save_then_fresh_save_succeeds(self):
        from coscreen import analysis_review_pending as pending, review_workflow
        _, base, db = self._task_with_effects('source-fence')
        original = pending.run_connection
        def changed_before_persistence(db_path, owner_path=None, source_revision=None):
            review_workflow.bump_catalog_revision(db)
            return original(db_path, owner_path, source_revision)
        with mock.patch.object(pending, 'run_connection', side_effect=changed_before_persistence):
            response = self.client.post(base + '/analysis/runs', headers=self.headers, json=SPEC)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()['detail']['error_code'], 'analysis_source_changed')
        with closing(sqlite3.connect(str(db))) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM analysis_runs').fetchone()[0], 0)
        run_id = self._create_run(base)
        self.assertTrue(run_id)

    def test_saved_run_read_does_not_initialize_absent_or_legacy_library(self):
        _, base, db = self.new_task('uninitialized-run-read')
        missing = db.parent / 'synthetic-missing.db'
        with mock.patch.object(main_mod, '_screener_db', return_value=missing):
            response = self.client.get(base + '/analysis/runs/missing', headers=self.headers)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()['detail']['error_code'], 'analysis_run_not_found')
        self.assertFalse(missing.exists())
        legacy = db.parent / 'synthetic-legacy.db'
        with sqlite3.connect(str(legacy)) as conn:
            conn.execute('CREATE TABLE legacy_marker(value TEXT)')
        with mock.patch.object(main_mod, '_screener_db', return_value=legacy):
            response = self.client.get(base + '/analysis/runs/missing', headers=self.headers)
        self.assertEqual(response.status_code, 404, response.text)
        with sqlite3.connect(str(legacy)) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                             [('legacy_marker',)])

    def _replay(self, base: str, run_id: str | None):
        params = dict(SPEC)
        if run_id is not None:
            params["run_id"] = run_id
        return self.client.get(base + "/analysis/synthesis",
                               headers=self.headers, params=params)

    def _confirm_relation(self, base: str) -> None:
        """A~B 已确认样本关系（report-evidence 真实写路径 + 确认端点）。"""
        state = json.loads(json.dumps(DEFAULT))
        state["links"] = [{"id": "LJ1", "a": "R1", "b": "R2", "type": "sample",
                           "same": False, "evidence": "shared participants",
                           "locator": "p.4", "status": "mine"}]
        saved = self.client.put(base + "/report-evidence",
                                headers=self.headers,
                                json={"expected_revision": 0,
                                      "operation_id": str(uuid.uuid4()),
                                      "state": state, "label": "Save evidence"})
        self.assertEqual(200, saved.status_code, saved.text)
        confirmed = self.client.post(
            base + "/report-evidence/relations",
            headers=self.headers,
            json={"expected_revision": 0, "actor_id": str(self.user["user_id"]),
                  "link_id": "LJ1", "action": "confirm"})
        self.assertEqual(200, confirmed.status_code, confirmed.text)
        self.assertEqual(confirmed.json()["confirmed"][0]["status"], "agreed")

    def _touch_run(self, base: str, key: str = "joint-touch") -> dict:
        """报告状态命令命中运行（R1 依赖命中）→ 运行被标 requires_review。

        只改报告检索状态，不动选层效应与快照——回放内容因此可与保存时逐字节比较。
        """
        self.set_retrieval(base, "R1", "retrieved", key)
        run_ids = [run["run_id"] for run in
                   self.client.get(base + "/analysis/runs", headers=self.headers)
                   .json().get("runs", [])]
        return {"run_ids": run_ids}

    def _confirm_review(self, base: str, run_id: str, key: str):
        return self.client.post(
            f"{base}/review-corrections/runs/{run_id}/review",
            headers={**self.headers, "Idempotency-Key": key},
            json={"verdict": "still_valid"})

    def _bundle(self, base: str, run_id: str):
        return self.client.get(
            f"{base}/analysis/runs/{run_id}/reproduction/bundle",
            headers=self.headers)

    def _preview(self, base: str, run_id: str):
        return self.client.get(
            f"{base}/analysis/runs/{run_id}/reproduction",
            headers=self.headers, params={"language": "r"})

    @staticmethod
    def _without_review(payload: dict) -> dict:
        return {key: value for key, value in payload.items()
                if key not in REVIEW_KEYS}

    # -- 1. 端点联验 ------------------------------------------------------
    def test_history_pages_saved_runs_without_returning_frozen_inputs(self):
        _, base, _ = self._task_with_effects("saved run history")
        _, other_base, _ = self._task_with_effects("separate run history")
        old = self._create_run(base)
        latest = self._create_run(base)
        other = self._create_run(other_base)
        self._touch_run(base, "history-mark")
        first = self.client.get(base + "/analysis/runs", headers=self.headers,
                                params={"limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        page = first.json()
        self.assertEqual([item["run_id"] for item in page["runs"]], [latest])
        item = page["runs"][0]
        self.assertEqual(item["review_status"], "requires_review")
        self.assertEqual(item["analysis"]["outcome"], SPEC["outcome"])
        self.assertNotIn("input_snapshot", item)
        self.assertNotIn("result", item)
        self.assertIsNotNone(page["next_before"])
        self._create_run(base)  # Concurrent inserts cannot shift the next page.
        second = self.client.get(base + "/analysis/runs", headers=self.headers,
                                 params={"limit": 1, "before": page["next_before"]})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual([item["run_id"] for item in second.json()["runs"]], [old])
        self.assertIsNone(second.json()["next_before"])
        other_page = self.client.get(other_base + "/analysis/runs", headers=self.headers)
        self.assertEqual([item["run_id"] for item in other_page.json()["runs"]], [other])

    def test_confirmation_requires_the_review_marker_that_was_read(self):
        _, base, _ = self._task_with_effects("stale run review")
        run_id = self._create_run(base)
        self._touch_run(base, "first-review-marker")
        before = self._preview(base, run_id).json()
        _, new_change = self.require_command(
            base, {"kind": "set_retrieval", "scope": {"report_id": "R2"},
                   "options": {"status": "retrieved", "evidence": "synthetic"}},
            "second-review-marker")
        self.assertEqual(sum(new_change["review_marking"]["marked"].values()), 0)
        after = self._preview(base, run_id).json()
        self.assertNotEqual(before["review_marked_at"], after["review_marked_at"])

        def confirm(preview):
            return self.client.post(
                f"{base}/review-corrections/runs/{run_id}/review",
                headers={**self.headers, "Idempotency-Key": "versioned-review"},
                json={"verdict": "still_valid", "note": "Checked the affected sources",
                      "expected_marked_at": preview["review_marked_at"]})

        stale = confirm(before)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_preview")
        self.assertEqual(self._preview(base, run_id).json()["review_status"], "requires_review")
        accepted = confirm(after)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json(), confirm(after).json())
        final = self._preview(base, run_id).json()
        self.assertEqual(final["review_status"], "current")
        self.assertEqual(final["snapshot_hash"], before["snapshot_hash"])

    def test_replay_survives_marking_and_clears_after_confirm(self):
        task_id, base, db = self._task_with_effects("joint-endpoints")
        run_id = self._create_run(base)

        # 标记前：回放给 current，现算 200（基线不回归）。
        baseline = self._replay(base, run_id)
        self.assertEqual(200, baseline.status_code, baseline.text)
        self.assertEqual("current", baseline.json()["review_status"])
        recompute = self._replay(base, None)
        self.assertEqual(200, recompute.status_code, recompute.text)
        self.assertEqual(baseline.json()["pooled"], recompute.json()["pooled"])

        # 研究图变更：R1~R2 成为已确认的同样本关系（跨研究），并命中该运行。
        self._confirm_relation(base)
        # 关系登记本身不改运行；报告状态命令命中 R1 的依赖 → 标 requires_review。
        self._touch_run(base)
        run_record = self.client.get(f"{base}/analysis/runs/{run_id}",
                                     headers=self.headers).json()
        self.assertEqual("requires_review", run_record["review_status"])

        # 现算：结构化 409，guidance 可读（任务 1 侧守卫）。
        blocked = self._replay(base, None)
        self.assertEqual(409, blocked.status_code, blocked.text)
        detail = blocked.json()["detail"]
        self.assertEqual("dependent_inputs_undeclared", detail["code"])
        self.assertTrue(detail["params"]["guidance"])

        # 回放：200，结果与保存时逐字节相同（掩掉复核附加字段）。
        replay = self._replay(base, run_id)
        self.assertEqual(200, replay.status_code, replay.text)
        body = replay.json()
        self.assertEqual("requires_review", body["review_status"])
        self.assertTrue(body["review_reason"], body)
        self.assertEqual(self._without_review(baseline.json()),
                         self._without_review(body),
                         "回放结果必须与保存时逐字节相同（复核字段除外）")

        # 确认复核：再回放回到 current，结果仍不变。
        confirm = self._confirm_review(base, run_id, "joint-confirm")
        self.assertEqual(200, confirm.status_code, confirm.text)
        self.assertEqual("current", confirm.json()["review_status"])
        cleared = self._replay(base, run_id)
        self.assertEqual(200, cleared.status_code, cleared.text)
        self.assertEqual("current", cleared.json()["review_status"])
        self.assertEqual(self._without_review(baseline.json()),
                         self._without_review(cleared.json()))

    def test_replay_and_recompute_unchanged_without_relations(self):
        task_id, base, db = self._task_with_effects("joint-clean")
        run_id = self._create_run(base)
        replay = self._replay(base, run_id)
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual("current", replay.json()["review_status"])
        self.assertIsNone(replay.json()["review_reason"])
        recompute = self._replay(base, None)
        self.assertEqual(200, recompute.status_code, recompute.text)
        for key in ("pooled", "ci_low", "ci_high", "n_studies"):
            self.assertEqual(recompute.json()[key], replay.json()[key], key)

    def test_unknown_review_status_is_not_reported_as_current(self):
        """``review_status_unknown`` → 回放如实标 ``unknown``（不是 current）。"""
        task_id, base, db = self._task_with_effects("joint-unknown")
        run_id = self._create_run(base)
        # 读故障（不是「缺表」）：缺表按设计就是 current；表在但列不对 →
        # sqlite3.Error → load_analysis_run 给 current + review_status_unknown。
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("ALTER TABLE analysis_run_review_status "
                         "RENAME TO _joint_hidden")
            conn.execute("CREATE TABLE analysis_run_review_status("
                         "run_id TEXT PRIMARY KEY)")
        try:
            replay = self._replay(base, run_id)
            # 复算预览同样不得写成 current（同一读故障窗口内）。
            preview = self._preview(base, run_id)
        finally:
            with closing(sqlite3.connect(str(db))) as conn, conn:
                conn.execute("DROP TABLE analysis_run_review_status")
                conn.execute("ALTER TABLE _joint_hidden "
                             "RENAME TO analysis_run_review_status")
        self.assertEqual(200, replay.status_code, replay.text)
        body = replay.json()
        self.assertEqual("unknown", body["review_status"])
        self.assertTrue(body.get("review_status_unknown"))
        self.assertIsNone(body["review_reason"])
        self.assertEqual(200, preview.status_code, preview.text)
        self.assertEqual("unknown", preview.json()["review_status"])
        self.assertTrue(preview.json()["input_pending_review"])

    # -- 2. 复算包联验 ----------------------------------------------------
    def _marked_run(self, name: str):
        task_id, base, db = self._task_with_effects(name)
        run_id = self._create_run(base)
        self._confirm_relation(base)
        self._touch_run(base, "joint-mark-" + name)
        record = self.client.get(f"{base}/analysis/runs/{run_id}",
                                 headers=self.headers).json()
        self.assertEqual("requires_review", record["review_status"], record)
        return task_id, base, db, run_id, record

    def test_bundle_carries_review_status_and_pending_review_text(self):
        task_id, base, db, run_id, record = self._marked_run("joint-bundle")

        preview = self._preview(base, run_id)
        self.assertEqual(200, preview.status_code, preview.text)
        payload = preview.json()
        self.assertEqual("requires_review", payload["review_status"])
        self.assertEqual(record["review_reason"], payload["review_reason"])
        self.assertTrue(payload["input_pending_review"])
        self.assertEqual("requires_review",
                         payload["verification"]["review_status"])
        self.assertEqual(record["review_reason"],
                         payload["verification"]["review_reason"])

        # 支持等级/可复现性判定不因 review_status 改变。
        stripped = self._without_review(record)
        stripped["verification"] = payload["verification"]
        plan = reproduction.build_plan(stripped, "r", task_id)
        self.assertEqual(plan["support_level"], payload["support_level"])
        self.assertEqual(plan["verification"]["status"],
                         payload["verification"]["status"])
        self.assertEqual(plan["verification"]["shape"],
                         payload["verification"]["shape"])

        bundle = self._bundle(base, run_id)
        self.assertEqual(200, bundle.status_code, bundle.text)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            specification = json.loads(archive.read("specification.json"))
            readme = archive.read("README.md").decode("utf-8")
            self.assertEqual("requires_review", manifest["review"]["review_status"])
            self.assertEqual(record["review_reason"],
                             manifest["review"]["review_reason"])
            self.assertEqual("requires_review",
                             specification["review"]["review_status"])
            self.assertTrue(specification["review"]["input_pending_review"])
            self.assertIn("Input pending review", readme)
            self.assertIn("requires_review", readme)
            self.assertIn(record["review_reason"], readme)
            # 判定不变：支持等级写在 manifest 里，与预览一致。
            self.assertEqual(payload["support_level"], manifest["support_level"])
            # 隐私：包内不得出现任务级标识（D2-27；沿用任务 2 的扫描做法）。
            task_name = f"joint-bundle-{sanitize_component(task_id, 'x')}"
            tokens = {task_id, sanitize_component(task_id, "x")}
            for algorithm in ("sha256", "sha1", "md5"):
                digest = hashlib.new(algorithm, task_id.encode("utf-8")).hexdigest()
                tokens.update(digest[:width] for width in (8, 12, 16, 32, len(digest)))
            blobs = [("zip", bundle.content)] + [
                (member, archive.read(member)) for member in archive.namelist()]
            for label, blob in blobs:
                for token in tokens:
                    self.assertNotIn(token.encode("utf-8"), blob,
                                     f"{label} leaks {token!r}")
                    self.assertNotIn(token.encode("utf-16-le"), blob,
                                     f"{label} leaks {token!r} as utf-16-le")
            self.assertNotIn(b"Task reference", bundle.content)

    def test_evidence_record_carries_review_marker(self):
        """证据导出记录带复核标记（只验证标记，不重生成全部证据）。"""
        import irl2_make_evidence as maker
        import irl2_r_harness as harness

        task_id, base, db, run_id, record = self._marked_run("joint-evidence")
        payload = maker.evidence_review(record)
        self.assertEqual("requires_review", payload["review_status"])
        self.assertEqual(record["review_reason"], payload["review_reason"])
        self.assertEqual("current", maker.evidence_review({"run_id": "x"})["review_status"])

        out = os.environ.get("REVIEWFLOW_R_EVIDENCE_DIR")
        if not out:
            self.skipTest("REVIEWFLOW_R_EVIDENCE_DIR not set; evidence file is optional")
        record_doc = {
            "schema": "reviewflow.reproduction.evidence/1",
            "run_id": run_id,
            "snapshot_hash": record["input_snapshot"].get("data_sha256"),
            "review": payload,
        }
        path = Path(out) / f"joint-{run_id}.json"
        digest = harness.write_evidence(path, record_doc)
        self.assertEqual(64, len(digest))
        text = path.read_text(encoding="utf-8")
        self.assertIn("requires_review", text)
        self.assertIn(record["review_reason"], text)
        path.unlink()

    # -- 3. 摘要口径 ------------------------------------------------------
    def test_reproduction_digest_matches_producer_key_set(self):
        """保存端排除 selection_gaps/issues（D1-67②）→ 复算端必须同口径。"""
        task_id, base, db = self._task_with_effects("joint-digest")
        run_id = self._create_run(base)
        record = self.client.get(f"{base}/analysis/runs/{run_id}",
                                 headers=self.headers).json()
        snapshot = record["input_snapshot"]
        # 保存端（任务 1）确实带了这两个提示性键且确实排除了它们。
        self.assertIn("selection_gaps", snapshot)
        self.assertIn("issues", snapshot)
        body = {key: value for key, value in snapshot.items()
                if key not in ("selection_gaps", "issues", "data_sha256", "source_catalog_revision")}
        recomputed = hashlib.sha256(json.dumps(
            body, ensure_ascii=False, allow_nan=False, sort_keys=True)
            .encode("utf-8")).hexdigest()
        self.assertEqual(snapshot["data_sha256"], recomputed,
                         "保存端哈希体必须与 D1-67② 一致")
        # 复算端同口径：digest 判 verified，运行不被降级。
        self.assertEqual(recomputed, reproduction.snapshot_digest(snapshot))
        self.assertEqual("verified", reproduction.assess_run(record)["digest_status"])
        preview = self._preview(base, run_id)
        self.assertEqual(200, preview.status_code, preview.text)
        self.assertNotIn("digest_mismatch",
                         {reason["code"] for reason in preview.json()["support_reasons"]})
        self.assertEqual("complete",
                         reproduction.assess_run(record)["input_status"])


if __name__ == "__main__":
    unittest.main()
