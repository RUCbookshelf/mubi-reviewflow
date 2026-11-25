# -*- coding: utf-8 -*-
"""IRL-1 B1｜统一导入入口（I06）：RIS / CSV / Zotero / 站内检索(ERIC) / 更新检索。

验收观察：同一套身份判断，保持不同来源证据，且调用未绕过受保护规则。

做法：先在同一任务的空库里导入一条 THES 题录，再经每个入口导入「同题同作者
同年、无 DOI、但载体不同」的第二个题录。每个入口都必须得到同一类身份结论：

* 绝不出现静默的 ``exact_key`` 合并（不因生成键/标题相同就并成一份报告）；
* 第二条保持未激活，进入显式人工候选——共享生成键的入口（RIS/CSV 无来源键
  的重导路径）转 ``awaiting_identity_review``；带独立来源键的入口（CSV 带 Key、
  Zotero、ERIC、更新检索）落既有标题/身份候选；
* 每个入口的源记录都保留来源归属（不同来源证据保留）。

运行：``pytest build/tests/test_irl_import_entries.py -q``。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_entries_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import eric_search_api as eric  # noqa: E402
from custom_backend import zotero_local_api as zotero  # noqa: E402
from custom_backend.main import app  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402

THESIS_TITLE = "Sampling frame in synthetic learning studies"


def ris(kind, title, journal, *, authors="Tanner, Mei", year="2024", source_key=None):
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}", f"JO  - {journal}"]
    if source_key:
        lines.append(f"ID  - {source_key}")
    return "\n".join(lines) + "\nER  - \n"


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


class _EntryHelpers:
    def new_task(self, name):
        response = self.client.post("/api/tasks", json={"name": name}, headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        return task_id, f"/api/tasks/{task_id}"

    def owner_db(self, task_id):
        from custom_backend.main import DATA_DIR
        info = tasks_mod.find_task(task_id, DATA_DIR)
        return Path(info.dir) / (tasks_mod.slugify_screener(self.user["username"]) + ".db")

    def rows(self, task_id, sql, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def mark_researched(self, task_id):
        from coscreen import db as db_mod
        from coscreen import review_imports as store
        ctx = app.state.review_workflow.context(task_id, self.user)
        db_mod.init_db(ctx.owner_db)
        store.migrate(ctx.owner_db)
        with closing(workflow.connect(ctx.owner_db)) as conn, conn:
            conn.execute("UPDATE workflow_import_state SET researched=1 WHERE singleton=1")

    def assert_identity_held(self, task_id, batch_id):
        """统一断言：第二条不得静默并入，必须进人工候选且来源证据保留。

        键/DOI 完全相同的自动合并需要可信证据（同 DOI 或共享来源行身份）；
        仅同题同作者同年的两条记录无论键是否相同，都必须留在显式候选里，
        由人确认「同一报告/不同报告」后才可能合并。
        """
        outcomes = [row["outcome"] for row in self.rows(
            task_id, "SELECT outcome FROM workflow_source_records ORDER BY created_at")]
        self.assertNotIn("exact_key", outcomes, outcomes)
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            silently_merged = conn.execute(
                "SELECT COUNT(*) FROM workflow_source_records WHERE state='active' "
                "AND canonical_key IS NOT NULL "
                "AND outcome IN ('exact_key','exact_doi','exact_staged')").fetchone()[0]
            duplicate_rows = conn.execute(
                "SELECT COUNT(*) FROM articles WHERE is_duplicate_of IS NOT NULL").fetchone()[0]
        self.assertEqual(silently_merged, 0, "不得出现未经确认的自动合并")
        self.assertEqual(duplicate_rows, 0, "不得静默标记为既有报告的重复")
        # 待人工复核的存在形式按入口各自的既有阶段而定：身份候选（新身份
        # 通道）或旧标题/模糊复核组（已激活但需人确认）。两者都意味着
        # 「没有静默判定为同一报告」。
        candidates = self.rows(
            task_id, "SELECT id, kind FROM workflow_import_candidates WHERE status IN ('pending','undecided')")
        awaiting = self.rows(
            task_id, "SELECT COUNT(*) AS n FROM workflow_import_occurrences WHERE batch_id=? "
                     "AND disposition='awaiting_identity_review'", (batch_id,))
        legacy_groups = self.rows(
            task_id, "SELECT COUNT(*) AS n FROM title_duplicate_reviews "
                     "WHERE status IN ('pending','undecided')")
        self.assertTrue(candidates or awaiting[0]["n"] > 0 or legacy_groups[0]["n"] > 0,
                        (candidates, awaiting, legacy_groups))
        if legacy_groups[0]["n"] > 0:
            # 旧口径的 imported_in_batch 与本批 occurrence 双写一致（D1-20）
            members = self.rows(
                task_id, "SELECT imported_in_batch FROM title_duplicate_members "
                         "WHERE zotero_key IN (SELECT canonical_key FROM workflow_source_records "
                         "WHERE id IN (SELECT record_id FROM workflow_import_occurrences WHERE batch_id=?))",
                (batch_id,))
            self.assertTrue(all(m["imported_in_batch"] == 1 for m in members), members)
        # 来源证据保留：本批文件登记了来源，源记录可追溯到文件名
        files = self.rows(
            task_id, "SELECT source_id, filename FROM workflow_import_files WHERE batch_id=?", (batch_id,))
        self.assertTrue(files and files[0]["source_id"], files)
        records = self.rows(
            task_id, "SELECT source_id FROM workflow_source_records WHERE filename=?", (files[0]["filename"],))
        self.assertTrue(records and records[0]["source_id"], records)


class ImportEntriesTests(_ServerModeClassEnv, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(
            mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}))
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        user = auth_mod.create_user("irl1entries@example.test", "Irl1-Entries-2026")
        cls.auth = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.user = {"user_id": user["id"], "username": user["username"]}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()


def tearDownModule():
    _FIXTURE.cleanup()


class ImportEntries(ImportEntriesTests, _EntryHelpers):
    """逐入口：RIS / CSV / Zotero / ERIC / 更新检索（I06）。"""

    def _seed_thesis(self, base):
        response = self.client.post(base + "/import", headers=self.auth,
                                    files={"file": ("thesis.ris", ris("THES", THESIS_TITLE,
                                                                      "University Theses"), "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)

    def test_ris_entry(self):
        task, base = self.new_task("i06-ris")
        self._seed_thesis(base)
        response = self.client.post(base + "/import", headers=self.auth,
                                    files={"file": ("journal.ris", ris("JOUR", THESIS_TITLE,
                                                                       "Synthetic Journal"), "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        batch = response.json()
        # 无来源键 + 同内容哈希：生成键复用被出版冲突门挡住 → 身份待核
        self.assertEqual(batch["identity_summary"]["awaiting_identity_review_count"], 1, batch)
        self.assertEqual(batch["identity_summary"]["confirmed_duplicate_count"], 0, batch)
        self.assert_identity_held(task, batch["batch_id"])

    def test_csv_entry(self):
        task, base = self.new_task("i06-csv")
        self._seed_thesis(base)
        csv_body = ("Key,Title,Author,Publication Year,Publication Title,Item Type\n"
                    '"D1","%s","Tanner, Mei","2024","Synthetic Journal","JOUR"\n' % THESIS_TITLE).encode()
        response = self.client.post(base + "/import", headers=self.auth,
                                    files={"file": ("journal.csv", csv_body, "text/csv")})
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_identity_held(task, response.json()["batch_id"])

    def test_zotero_entry(self):
        task, base = self.new_task("i06-zotero")
        self._seed_thesis(base)
        items = [{
            "key": "ZT1", "version": 1, "data": {
                "key": "ZT1", "itemType": "journalArticle",
                "title": THESIS_TITLE,
                "creators": [{"creatorType": "author", "lastName": "Tanner", "firstName": "Mei"}],
                "publicationTitle": "Synthetic Journal", "date": "2024",
            },
        }]

        def fake_fetch(path):
            if "/collections?" in path:
                return [{"key": "COLLX", "version": 1,
                         "data": {"key": "COLLX", "name": "Synthetic collection"}}]
            return items

        with mock.patch.object(zotero, "_fetch_json", fake_fetch):
            response = self.client.post(base + "/zotero-local/import", headers=self.auth,
                                        json={"collection_keys": ["COLLX"]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assert_identity_held(task, body["batch_id"])

    def test_eric_entry(self):
        task, base = self.new_task("i06-eric")
        self._seed_thesis(base)
        doc = {
            "id": "EJ999001", "title": THESIS_TITLE, "author": ["Tanner, Mei"],
            "source": "Synthetic Journal", "publicationtype": ["Journal Articles"],
            "publicationdateyear": 2024, "url": "",
        }
        payload = json.dumps({"response": {"numFound": 1, "start": 0, "docs": [doc]}}).encode()
        with mock.patch.object(eric, "_open", return_value=payload):
            response = self.client.post(base + "/eric/import", headers=self.auth,
                                        json={"query": "synthetic identity", "limit": 20})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assert_identity_held(task, body["batch_id"])

    def test_living_review_update_entry(self):
        task, base = self.new_task("i06-living")
        self._seed_thesis(base)
        self.mark_researched(task)
        import custom_backend.living_review_plugin as lr_plugin
        articles = [{"zotero_key": "PMID-991001", "item_type": "JOUR",
                     "title": THESIS_TITLE, "authors": "Tanner, Mei",
                     "journal": "Synthetic Journal", "year": 2024, "doi": "",
                     "abstract": "", "url": "", "source_format": "ris",
                     "raw": {"PMID": "991001"}}]
        with mock.patch.object(lr_plugin, "fetch_pubmed_updates", return_value=articles):
            response = self.client.post(base + "/living-review/check-now", headers=self.auth,
                                        json={"query_string": "synthetic[ti]", "since_date": "2024-01-01"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()["import"]
        self.assertTrue(body["staged"], body)
        self.assert_identity_held(task, body["batch_id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
