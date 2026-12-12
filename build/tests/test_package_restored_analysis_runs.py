"""Analysis runs restored from a task package keep working in the restored task.

A package carries member libraries as they were, so a restored run still
named the task it was created in.  The ownership check compares that name
with the task in the URL and refused to preview, bundle or replay restored
runs.  The restore assembly now points them at the restored task; a run that
names another task and did not arrive through a package is still refused.
"""
from __future__ import annotations

import io
import json
import sqlite3
import unittest
import uuid
import zipfile
from contextlib import closing
from unittest import mock

from coscreen import analysis_storage

SPEC = {"comparison": "C", "outcome": "O", "timepoint": "T",
        "measure": "MD", "model": "random", "ci_method": "normal"}
RESULT = {"pooled_analysis": 1.0, "ci_analysis_low": 0.5, "ci_analysis_high": 1.5}
CANONICAL = dict(ensure_ascii=False, allow_nan=False, sort_keys=True)


def stored_specification(conn: sqlite3.Connection, run_id: str) -> str:
    return conn.execute(
        "SELECT specification_json FROM analysis_runs WHERE run_id=?", (run_id,)).fetchone()[0]


class AdoptRestoredRunsTests(unittest.TestCase):
    def setUp(self):
        from coscreen import db as db_mod

        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(db_mod._SCHEMA)
        analysis_storage.ensure_analysis_storage(self.conn)

    def tearDown(self):
        self.conn.close()

    def _save(self, specification: dict) -> str:
        return analysis_storage.save_analysis_run(self.conn, specification, {"effects": []},
                                                  RESULT, "test")

    def _adopt(self, task_id: str) -> int:
        self.conn.commit()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            return analysis_storage.adopt_restored_runs(self.conn, task_id)

    def test_only_the_owner_key_changes(self):
        owned = self._save(dict(SPEC, project_id="old-task", label="keep"))
        unowned = self._save(dict(SPEC, label="no owner"))
        self.assertEqual(1, self._adopt("new-task"))
        self.assertEqual(json.dumps(dict(SPEC, project_id="new-task", label="keep"), **CANONICAL),
                         stored_specification(self.conn, owned))
        self.assertEqual(json.dumps(dict(SPEC, label="no owner"), **CANONICAL),
                         stored_specification(self.conn, unowned))

    def test_runs_stay_immutable_and_the_trigger_is_the_schema_one(self):
        self._save(dict(SPEC, project_id="old-task"))
        self._adopt("new-task")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE analysis_runs SET created_at='x'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM analysis_runs")
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='analysis_runs_no_update'").fetchone()[0]
        # sqlite stores a trigger without the IF NOT EXISTS of its statement
        self.assertIn(sql, analysis_storage._SCHEMA.replace(
            "CREATE TRIGGER IF NOT EXISTS", "CREATE TRIGGER"))

    def test_second_call_changes_nothing(self):
        self._save(dict(SPEC, project_id="old-task"))
        self.assertEqual(1, self._adopt("new-task"))
        self.assertEqual(0, self._adopt("new-task"))

    def test_failure_rolls_the_rewrite_and_the_trigger_back(self):
        self._save(dict(SPEC, project_id="old-task"))
        self._save(dict(SPEC, project_id="old-task", outcome="O2"))
        loads = json.loads
        seen = []

        def flaky(text):
            seen.append(text)
            if len(seen) == 2:
                raise ValueError("unreadable run")
            return loads(text)

        with mock.patch.object(analysis_storage.json, "loads", flaky):
            with self.assertRaises(ValueError):
                self._adopt("new-task")
        owners = {json.loads(row[0])["project_id"] for row in self.conn.execute(
            "SELECT specification_json FROM analysis_runs")}
        self.assertEqual({"old-task"}, owners)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE analysis_runs SET created_at='x'")


class RestoredAnalysisRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from coscreen import tasks as tasks_mod
        from custom_backend import auth as auth_mod
        from custom_backend import main as backend_main
        from custom_backend.main import app

        cls.tasks_mod, cls.backend_main = tasks_mod, backend_main
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        user = auth_mod.create_user("restored-runs-" + uuid.uuid4().hex[:6] + "@e.dev",
                                    "Restored-Runs-2026")
        cls.username = user["username"]
        cls.headers = {"Authorization": "Bearer "
                       + auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    # -- fixtures -----------------------------------------------------------
    def _new_task(self, name: str) -> str:
        response = self.client.post("/api/tasks", json={"name": name}, headers=self.headers)
        self.assertEqual(201, response.status_code, response.text)
        return response.json()["task_id"]

    def _library(self, task_id: str):
        info = self.tasks_mod.find_task(task_id, self.backend_main.DATA_DIR)
        return self.backend_main._screener_db(info, self.username)

    def _seed(self, task_id: str) -> None:
        from coscreen import db as db_mod
        from coscreen import review_analysis

        path = self._library(task_id)
        with closing(db_mod._connect(path)) as conn, conn:
            for index in (1, 2, 3):
                conn.execute("INSERT OR IGNORE INTO review_studies(id,label) VALUES (?,?)",
                             (f"s{index}", f"Study {index}"))
                conn.execute("INSERT OR IGNORE INTO articles(zotero_key,title) VALUES (?,?)",
                             (f"k{index}", f"Report {index}"))
                conn.execute("INSERT OR IGNORE INTO review_reports(zotero_key,study_id) "
                             "VALUES (?,?)", (f"k{index}", f"s{index}"))
        for index in (1, 2, 3):
            review_analysis.save_effect(
                path, f"s{index}", "C", "O", "T", "MD", 1.0 + 0.5 * index, 0.2, f"k{index}",
                {"effect_direction": "first_vs_second"}, entry_method="manual")

    def _create_run(self, task_id: str, specification: dict | None = None) -> str:
        if specification is None:
            response = self.client.post(f"/api/tasks/{task_id}/analysis/runs",
                                        json=dict(SPEC), headers=self.headers)
            self.assertEqual(200, response.status_code, response.text)
            return response.json()["run_id"]
        from coscreen import db as db_mod

        with closing(db_mod._connect(self._library(task_id))) as conn, conn:
            return analysis_storage.save_analysis_run(conn, specification, {"effects": []},
                                                      RESULT, "test")

    def _copy_run(self, task_id: str, run_id: str, specification: dict) -> str:
        """A second run with the inputs and result of *run_id* but another specification."""
        from coscreen import db as db_mod

        with closing(db_mod._connect(self._library(task_id))) as conn, conn:
            snapshot, result, version = conn.execute(
                "SELECT input_snapshot_json, result_json, software_version "
                "FROM analysis_runs WHERE run_id=?", (run_id,)).fetchone()
            return analysis_storage.save_analysis_run(conn, specification, json.loads(snapshot),
                                                      json.loads(result), version)

    def _export(self, task_id: str) -> bytes:
        response = self.client.post(f"/api/tasks/{task_id}/package/export",
                                    json={"include_pdfs": False}, headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        return response.content

    def _import(self, package: bytes) -> str:
        response = self.client.post(
            "/api/tasks/import-package",
            files={"package": ("package.zip", package, "application/zip")},
            headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()["task_id"]

    def _assert_usable(self, task_id: str, run_id: str) -> None:
        # 单条读取接口撤掉后：保存运行直接从恢复任务的筛选员库读回。
        info = self.tasks_mod.find_task(task_id, self.backend_main.DATA_DIR)
        stored = None
        for db_path in info.db_files:
            try:
                with closing(sqlite3.connect(str(db_path))) as conn:
                    stored = analysis_storage.load_analysis_run(conn, run_id)
            except sqlite3.OperationalError:
                stored = None
            if stored is not None:
                break
        self.assertIsNotNone(stored, run_id)
        self.assertEqual(task_id, stored["specification"]["project_id"])
        preview = self.client.get(
            f"/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction",
            params={"language": "r"}, headers=self.headers)
        self.assertEqual(200, preview.status_code, preview.text)
        bundle = self.client.get(
            f"/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction/bundle",
            headers=self.headers)
        self.assertEqual(200, bundle.status_code, bundle.text)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(run_id, manifest["run"]["run_id"])
        replay = self.client.get(f"/api/tasks/{task_id}/analysis/synthesis",
                                 params={**SPEC, "run_id": run_id}, headers=self.headers)
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual(stored["result"]["pooled_analysis"],
                         replay.json()["pooled_analysis"])
        report = self.client.get(f"/api/tasks/{task_id}/analysis/report",
                                 params={**SPEC, "format": "docx", "run_id": run_id},
                                 headers=self.headers)
        self.assertEqual(200, report.status_code, report.text)
        self.assertEqual(b"PK", report.content[:2])

    def _assert_library_stays_immutable(self, task_id: str) -> None:
        with closing(sqlite3.connect(str(self._library(task_id)))) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE analysis_runs SET created_at='x'")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM analysis_runs")

    # -- restored from a package -------------------------------------------
    def test_restored_run_can_be_previewed_bundled_and_replayed(self):
        source = self._new_task("runs-source")
        self._seed(source)
        run_id = self._create_run(source)
        restored = self._import(self._export(source))
        self.assertNotEqual(source, restored)
        self._assert_usable(restored, run_id)
        self._assert_library_stays_immutable(restored)

    def test_runs_are_adopted_again_when_the_restored_task_is_exported(self):
        source = self._new_task("runs-chain-source")
        self._seed(source)
        run_id = self._create_run(source)
        first = self._import(self._export(source))
        second = self._import(self._export(first))
        self._assert_usable(second, run_id)

    def test_run_naming_an_earlier_task_is_adopted_too(self):
        # A package written before runs were adopted still names the task
        # its own source task was restored from.
        source = self._new_task("runs-earlier-source")
        self._seed(source)
        run_id = self._create_run(source)
        earlier = self._copy_run(source, run_id, dict(SPEC, project_id="an-earlier-task"))
        restored = self._import(self._export(source))
        self._assert_usable(restored, earlier)

    def test_run_without_an_owner_key_is_left_alone(self):
        source = self._new_task("runs-unowned-source")
        self._seed(source)
        run_id = self._create_run(source, dict(SPEC))
        restored = self._import(self._export(source))
        with closing(sqlite3.connect(str(self._library(restored)))) as conn:
            self.assertEqual(json.dumps(dict(SPEC), **CANONICAL),
                             stored_specification(conn, run_id))
        preview = self.client.get(
            f"/api/tasks/{restored}/analysis/runs/{run_id}/reproduction",
            params={"language": "r"}, headers=self.headers)
        self.assertEqual(200, preview.status_code, preview.text)

    def test_run_placed_by_hand_is_still_refused(self):
        source = self._new_task("runs-foreign-source")
        self._seed(source)
        self._create_run(source)
        restored = self._import(self._export(source))
        foreign = self._create_run(restored, dict(SPEC, project_id=source))
        preview = self.client.get(
            f"/api/tasks/{restored}/analysis/runs/{foreign}/reproduction",
            params={"language": "r"}, headers=self.headers)
        self.assertEqual(409, preview.status_code, preview.text)
        self.assertEqual("analysis_run_scope_mismatch",
                         preview.json()["detail"]["error_code"])


if __name__ == "__main__":
    unittest.main()
