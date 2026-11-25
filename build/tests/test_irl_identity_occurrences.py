# -*- coding: utf-8 -*-
"""IRL-1 B1｜导入身份判定与 occurrence 投影（I01–I07）。

全部走真实 HTTP 端点与真实 SQLite 断言，合成数据、临时任务目录，不触碰
真实数据根。每个用例从空任务开始（I01–I07 的验收要求）。

映射（DESIGN §10.2）：
  I01 test_same_doi_same_report_one_screen_item
  I02 test_same_doi_type_conflict_goes_to_review
  I03 test_sequential_thesis_journal_not_merged
  I04 test_reverse_order_and_batch_same_disposition / test_reimport_idempotent_counts
  I05 test_weak_similarity_and_shared_identifier_are_candidates
  I06 test_all_import_entries_share_identity（入口子集见 test_irl_import_entries.py）
  I07 test_confirmed_different_not_overwritten_by_reimport_or_ai

另含迁移 10/11/13 的升级/二跑/备份断言与 occurrence 分页与 stale_cursor。
运行：``pytest build/tests/test_irl_identity_occurrences.py -q``。
"""
from __future__ import annotations

import base64
import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b1_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend.main import app  # noqa: E402
from coscreen import review_identity as identity  # noqa: E402
from coscreen import review_imports as store, review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

#: 单进程注册限流按直连对端计数（5 次/分钟）；整目录合跑时多个套件累计会
#: 撞 429。注册前复位本对端的 register 桶（与 test_r7_g01_bcrypt.py 同一
#: 惯例；``reset`` 只 pop 该对端的一次桶，无其它副作用）。
_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)

THESIS_TITLE = "Sampling frame in synthetic learning studies"


def ris(kind: str, title: str, journal: str, *, doi: str = "", authors: str = "Tanner, Mei",
        year: str = "2024", source_key: str | None = None, volume: str = "",
        pages: str = "") -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}", f"JO  - {journal}"]
    if doi:
        lines.append(f"DO  - {doi}")
    if volume:
        lines.append(f"VL  - {volume}")
    if pages:
        lines.append(f"SP  - {pages}")
    if source_key:
        lines.append(f"ID  - {source_key}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class IdentityHelpers:
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        # 模块级共享数据根：用户名按类后缀区分，避免筛选员路径撞名。
        suffix = cls.__name__.lower()
        cls.username = f"irl1b1-{suffix}@example.test"
        _reset_register_limit()
        result = cls.client.post("/api/auth/register",
                                 json={"username": cls.username,
                                       "password": "Irl1-B1-Tests-2026"})
        assert result.status_code == 200, result.text
        body = result.json()
        cls.user = {"user_id": body["user"]["id"], "username": body["user"]["username"]}
        cls.headers = {"Authorization": "Bearer " + body["token"]}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()


def tearDownModule():
    _FIXTURE.cleanup()


class IdentityBase(IdentityHelpers, unittest.TestCase):
    # -- helpers ---------------------------------------------------------
    def new_task(self, name: str) -> tuple[str, str]:
        response = self.client.post("/api/tasks", headers=self.headers, json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        return task_id, f"/api/tasks/{task_id}"

    def owner_db(self, task_id: str) -> Path:
        from custom_backend.main import DATA_DIR
        info = tasks_mod.find_task(task_id, DATA_DIR)
        return Path(info.dir) / (tasks_mod.slugify_screener(self.user["username"]) + ".db")

    def upload(self, base: str, name: str, payload: bytes, **data):
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")}, data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def upload_batch(self, base: str, files: list[tuple[str, bytes]], **data):
        response = self.client.post(
            base + "/import-batch", headers=self.headers,
            files=[("files", (name, payload, "text/plain")) for name, payload in files], data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def db_rows(self, task_id: str, sql: str, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def occurrences(self, task_id: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/tasks/{task_id}/import-batches/{batch_id}/occurrences?limit=100",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def candidates(self, task_id: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/tasks/{task_id}/import-batches/{batch_id}/candidates?view=all",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["candidates"]

    def article_titles(self, task_id: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return sorted(a["title"] for a in response.json()["articles"])

    def queue_total(self, task_id: str) -> int:
        response = self.client.get(f"/api/tasks/{task_id}/work-queue/screen", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["total"]

    def decide(self, base: str, batch_id: str, candidate_id: str, status: str, **extra):
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        return self.client.post(
            f"{base}/import-batches/{batch_id}/candidates/{candidate_id}",
            headers=self.headers,
            json={"status": status, "expected_policy_version": version, **extra})


class ImportIdentityTests(IdentityBase):
    # I01 必过：两库收录同一正式期刊论文 → 1 份报告、2 个来源引用、1 个筛选项。
    def test_same_doi_same_report_one_screen_item(self):
        task, base = self.new_task("irl-i01")
        first = self.upload(base, "wiley.ris", ris("JOUR", THESIS_TITLE, "Journal of Synthetic Studies",
                                                   doi="10.99999/irl.001", source_key="W1"))
        self.assertFalse(first["staged"], first)
        second = self.upload(base, "eric.ris", ris("JOUR", THESIS_TITLE, "Journal of Synthetic Studies",
                                                   doi="10.99999/IRL.001", source_key="E1"))
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 1, second)
        self.assertEqual(second["identity_summary"]["activated_count"], 0, second)
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            articles = conn.execute(
                "SELECT zotero_key, is_duplicate_of FROM articles ORDER BY rowid").fetchall()
            sources = conn.execute(
                "SELECT zotero_key, COUNT(DISTINCT source_id) FROM workflow_article_sources "
                "GROUP BY zotero_key").fetchall()
        # 1 份报告：唯一 canonical 行（第二条是标记为该报告重复的别名行，
        # 与基线 exact_doi 语义一致），两个来源都引用该报告。
        canonical = [row for row in articles if row[1] is None]
        self.assertEqual(len(canonical), 1, articles)
        report = canonical[0][0]
        self.assertTrue(all(row[1] in (None, report) for row in articles), articles)
        canonical_sources = [row for row in sources if row[0] == report]
        self.assertEqual(len(canonical_sources), 1, sources)
        self.assertEqual(canonical_sources[0][1], 2, sources)
        self.assertEqual(self.queue_total(task), 1)
        events = self.db_rows(task, "SELECT action FROM workflow_import_identity_events ORDER BY id")
        self.assertIn("auto_confirmed_same_report", [e["action"] for e in events])
        occurrences = self.occurrences(task, second["batch_id"])
        self.assertEqual([o["disposition"] for o in occurrences], ["confirmed_duplicate"])
        self.assertIsNotNone(occurrences[0]["report_id"])
        self.assertIsNotNone(occurrences[0]["file_id"])

    # I02 必过：THES 与 JOUR 共用一个 DOI → 新候选待核，既有报告仍可读。
    def test_same_doi_type_conflict_goes_to_review(self):
        task, base = self.new_task("irl-i02")
        shared = "10.99999/irl.002"
        self.upload(base, "thesis.ris", ris("THES", THESIS_TITLE, "University Theses",
                                            doi=shared, source_key="T1"))
        second = self.upload(base, "journal.ris", ris("JOUR", "A later synthetic report",
                                                      "Synthetic Journal", doi=shared, source_key="J1"))
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 0, second)
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 1, second)
        candidates = self.candidates(task, second["batch_id"])
        conflict = next(c for c in candidates if c["kind"] == "identity_conflict")
        self.assertIn("item_type", json.loads(conflict["conflict_fields"]), conflict)
        self.assertIn("identity_doi_equal", json.loads(conflict["match_reason_codes"]))
        self.assertEqual(conflict["match_policy_version"], identity.IDENTITY_POLICY_VERSION)
        # 既有报告仍可读；待核题录不进文献表
        titles = self.article_titles(task)
        self.assertEqual(titles, [THESIS_TITLE], titles)
        self.assertEqual(self.queue_total(task), 1)
        # 确认「不同报告，分别保留」后激活为独立报告
        decided = self.decide(base, second["batch_id"], conflict["id"], "not_duplicate")
        self.assertEqual(decided.status_code, 200, decided.text)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        activated = self.client.post(f"{base}/import-batches/{second['batch_id']}/activate",
                                     headers=self.headers,
                                     json={"expected_policy_version": version})
        self.assertEqual(activated.status_code, 200, activated.text)
        titles = self.article_titles(task)
        self.assertEqual(titles, sorted(["A later synthetic report", THESIS_TITLE]), titles)

    # I03 必过：THES 与 JOUR 同题同作者同年、无 DOI，分别上传。
    def test_sequential_thesis_journal_not_merged(self):
        task, base = self.new_task("irl-i03")
        self.upload(base, "thesis.ris", ris("THES", THESIS_TITLE, "University Theses"))
        second = self.upload(base, "journal.ris", ris("JOUR", THESIS_TITLE, "Synthetic Journal"))
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 1, second)
        self.assertEqual(second["identity_summary"]["activated_count"], 0, second)
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            rows = conn.execute(
                "SELECT outcome, canonical_key, state FROM workflow_source_records ORDER BY created_at").fetchall()
        # 不再出现「后一条 exact_key/staged」静默链接
        self.assertNotIn("exact_key", [row[0] for row in rows], rows)
        self.assertEqual([row[2] for row in rows], ["active", "staged"], rows)
        self.assertEqual(self.article_titles(task), [THESIS_TITLE])
        self.assertEqual(self.queue_total(task), 1)
        occurrences = self.occurrences(task, second["batch_id"])
        self.assertEqual([o["disposition"] for o in occurrences], ["awaiting_identity_review"])
        self.assertEqual([o["legacy_outcome"] for o in occurrences], ["identity_conflict"])
        detail = self.client.get(f"{base}/import-batches/{second['batch_id']}",
                                 headers=self.headers).json()
        self.assertEqual(detail["disposition_counts"]["awaiting_identity_review"], 1, detail)
        self.assertEqual(detail["awaiting_identity_review_count"], 1)
        self.assertEqual(detail["files"][0]["awaiting_identity_review_occurrences"], 1)
        self.assertEqual(detail["files"][0]["identified_occurrences"], 1)

    # I04 必过（顺序无关）：反向上传、同批上传的最终处置一致。
    def test_reverse_order_and_batch_same_disposition(self):
        task_a, base_a = self.new_task("irl-i04-reverse")
        self.upload(base_a, "journal.ris", ris("JOUR", THESIS_TITLE, "Synthetic Journal"))
        second = self.upload(base_a, "thesis.ris", ris("THES", THESIS_TITLE, "University Theses"))
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 1, second)
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 0, second)

        task_b, base_b = self.new_task("irl-i04-batch")
        batch = self.upload_batch(base_b, [
            ("thesis.ris", ris("THES", THESIS_TITLE, "University Theses")),
            ("journal.ris", ris("JOUR", THESIS_TITLE, "Synthetic Journal")),
        ])
        self.assertTrue(batch["staged"], batch)
        grouped = self.db_rows(task_b, "SELECT kind, status FROM workflow_import_candidates")
        self.assertTrue(any(c["kind"] == "identity_conflict" for c in grouped), grouped)
        # 同批两条都不进文献表（组内有矛盾时整组待核，不自动吞并）
        self.assertEqual(self.article_titles(task_b), [])

    # I04 必过（重试幂等）：同一文件重导不新增记录、计数不翻倍。
    def test_reimport_idempotent_counts(self):
        task, base = self.new_task("irl-i04-idem")
        payload = ris("THES", THESIS_TITLE, "University Theses")
        first = self.upload(base, "thesis.ris", payload)
        again = self.upload(base, "thesis.ris", payload)
        self.assertEqual(first["input_rows"], again["input_rows"], (first, again))
        self.assertEqual(again["identity_summary"]["awaiting_identity_review_count"], 0, again)
        self.assertEqual(again["identity_summary"]["activated_count"], first["identity_summary"]["activated_count"])
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM workflow_source_records").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0], 1)
            # 重导登记了本次批次的 occurrence 证据，但源记录与文献各只有一条
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM workflow_import_occurrences").fetchone()[0], 2)
            self.assertEqual(conn.execute(
                "SELECT COUNT(DISTINCT record_id) FROM workflow_import_occurrences").fetchone()[0], 1)

    # I05 必过：弱相似/共享标识只作线索；组内有矛盾时不自动吞并第三份。
    def test_weak_similarity_and_shared_identifier_are_candidates(self):
        task, base = self.new_task("irl-i05")
        # A/B/C 传递相似：A~B 同题同作者同年、类型不同（E3 强相似 → 待核），
        # C 与 A 共享来源键、与 B 同题但载体不同。
        self.upload(base, "a.ris", ris("THES", "Teacher identity in synthetic cohorts", "Uni A",
                                       source_key="SHARED"))
        second = self.upload(base, "b.ris", ris("JOUR", "Teacher identity in synthetic cohorts",
                                                "Journal B", source_key="OTHER"))
        # T1-E（D1-53 / E3）：同题同作者同年、无 DOI、类型不同是「像同一报告
        # 但证据不足」的强相似，必须待核——不得激活成第二份报告，也不得只落
        # 旧标题组（旧口径）。冲突字段列出类型/载体。
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 1, second)
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 0, second)
        self.assertEqual(second["identity_summary"]["activated_count"], 0, second)
        candidates = self.candidates(task, second["batch_id"])
        conflict = next(c for c in candidates if c["kind"] == "identity_conflict")
        self.assertIn("item_type", json.loads(conflict["conflict_fields"]), conflict)
        third = self.upload(base, "c.ris", ris("JOUR", "Teacher identity in synthetic cohorts",
                                               "Journal C", source_key="SHARED"))
        # 第三份带共享来源键但 DOI 缺失、载体不同 → 不得自动合并，转身份待核
        self.assertEqual(third["identity_summary"]["confirmed_duplicate_count"], 0, third)
        self.assertEqual(third["identity_summary"]["awaiting_identity_review_count"], 1, third)
        # 传递相似不吞并：三条各自独立待核，A 仍未被改写，文献表只有 A
        self.assertEqual(self.article_titles(task), ["Teacher identity in synthetic cohorts"])
        conflict_kinds = self.db_rows(
            task, "SELECT kind, match_reason_codes FROM workflow_import_candidates")
        self.assertTrue(all(row["kind"] in ("identity_conflict", "title", "fuzzy") for row in conflict_kinds),
                        conflict_kinds)

    # E6：题名相近但作者可证不同 / 仅共享期刊级标识 → 都激活 + 旧标题组提示。
    def test_weak_similarity_stays_legacy_title_candidate(self):
        task, base = self.new_task("irl-e6-weak")
        self.upload(base, "a.ris", ris("JOUR", "Teacher identity in synthetic cohorts", "Journal A",
                                       authors="Tanner, Mei"))
        second = self.upload(base, "b.ris", ris("JOUR", "Teacher identity in synthetic cohorts",
                                                "Journal A", authors="Okafor, Ada"))
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 0, second)
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 0, second)
        self.assertEqual(second["identity_summary"]["activated_count"], 1, second)
        # 两条都已激活（旧标题组只是「不阻断」的提示）；活动视图按既有口径
        # 隐藏本批待核组成员，故此处以库内行数为准。
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            rows = conn.execute("SELECT is_duplicate_of FROM articles").fetchall()
        self.assertEqual(len(rows), 2, rows)
        self.assertTrue(all(row[0] is None for row in rows), rows)
        self.assertGreaterEqual(second["title_review_pending"], 1, second)
        pending = self.db_rows(
            task, "SELECT kind FROM workflow_import_candidates WHERE status IN ('pending','undecided')")
        self.assertFalse([row for row in pending if row["kind"] == "identity_conflict"], pending)
        # 仅共享期刊级 ``(issn)`` 标识：只作候选线索，同样不阻断激活。
        third = self.upload(base, "c.ris", ris("JOUR", "Journal-level marker synthetic report",
                                               "Journal A",
                                               doi="10.1002/(issn)1545-7249", authors="Tanner, Mei"))
        self.assertEqual(third["identity_summary"]["awaiting_identity_review_count"], 0, third)
        self.assertEqual(third["identity_summary"]["confirmed_duplicate_count"], 0, third)

    # I07 必过：确认「不同报告」后，重导与 AI 建议都不得覆写确认。
    def test_confirmed_different_not_overwritten_by_reimport_or_ai(self):
        task, base = self.new_task("irl-i07")
        title = "Continuous synthetic cohort follow-up"
        self.upload(base, "one.ris", ris("THES", title, "University Press", authors="Tanner, Mei",
                                         year="2021"))
        second = self.upload(base, "two.ris", ris("JOUR", title, "Journal Press", authors="Tanner, Mei",
                                                  year="2024"))
        candidates = self.candidates(task, second["batch_id"])
        conflict = next(c for c in candidates if c["kind"] == "identity_conflict")
        decided = self.decide(base, second["batch_id"], conflict["id"], "not_duplicate")
        self.assertEqual(decided.status_code, 200, decided.text)
        events = self.db_rows(task, "SELECT action FROM workflow_import_identity_events")
        self.assertTrue(any(e["action"] == "confirmed_different_report" for e in events), events)
        # 重导第二份（同内容）不得被旧路由静默合并或改写确认
        again = self.upload(base, "two.ris", ris("JOUR", title, "Journal Press", authors="Tanner, Mei",
                                                 year="2024"))
        self.assertEqual(again["identity_summary"]["confirmed_duplicate_count"], 0, again)
        # 覆盖缺口 C3：**不同字节**的重导（文件名与摘要都变）才真正走到
        # confirmed_different 门；必须同样不被合并、不被覆写。
        different_bytes = self.upload(
            base, "two-corrected.ris",
            ris("JOUR", title, "Journal Press", authors="Tanner, Mei", year="2024",
                source_key="CORRECTED-1"))
        self.assertEqual(different_bytes["identity_summary"]["confirmed_duplicate_count"], 0,
                         different_bytes)
        self.assertEqual(different_bytes["identity_summary"]["awaiting_identity_review_count"],
                         1, different_bytes)
        gate_events = self.db_rows(
            task, "SELECT reason_codes FROM workflow_import_identity_events "
                  "WHERE action='awaiting_identity_review'")
        self.assertTrue(any('confirmed_different_report' in row["reason_codes"]
                            for row in gate_events), gate_events)
        confirmed = self.db_rows(
            task, "SELECT COUNT(*) AS n FROM workflow_import_identity_events "
                  "WHERE action='confirmed_different_report'")
        self.assertGreaterEqual(confirmed[0]["n"], 1)
        # 仍是一条 active（第一份）+ 一条待核（第二份），确认未被覆写
        states = self.db_rows(task, "SELECT state FROM workflow_source_records ORDER BY created_at")
        self.assertEqual(states[0]["state"], "active", states)
        # AI 建议渠道不写 confirmed_* 事件：既有导入 AI 端点只写 suggestions 表
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("workflow_import_identity_events", tables)
        known_actions = {"auto_confirmed_same_report", "recorded_new_report",
                         "awaiting_identity_review", "confirmed_different_report",
                         "confirmed_same_report"}
        observed = {e["action"] for e in self.db_rows(
            task, "SELECT action FROM workflow_import_identity_events")}
        self.assertTrue(observed <= known_actions, observed)

    # 契约 §1：capabilities 与 occurrence 分页/游标失效。
    def test_capabilities_and_occurrence_cursor(self):
        task, base = self.new_task("irl-caps")
        batch = self.upload_batch(base, [
            ("f1.ris", ris("JOUR", "Alpha synthetic report", "J1", source_key="A1")),
            ("f1b.ris", ris("JOUR", "Beta synthetic report", "J1", source_key="A2")),
        ])
        caps = self.client.get(base + "/review-corrections/capabilities", headers=self.headers)
        self.assertEqual(caps.status_code, 200, caps.text)
        body = caps.json()
        self.assertEqual(body["contract_version"], 1)
        self.assertIn("context_version", body)
        self.assertFalse(body["task_read_only"])
        self.assertIn("actions", body)
        self.assertIn(body["provenance_status"], ("complete", "partial", "unknown"))

        first = self.client.get(
            f"{base}/import-batches/{batch['batch_id']}/occurrences?limit=1",
            headers=self.headers).json()
        self.assertEqual(len(first["items"]), 1, first)
        self.assertIsNotNone(first["next_cursor"])
        second = self.client.get(
            f"{base}/import-batches/{batch['batch_id']}/occurrences?limit=1&cursor={first['next_cursor']}",
            headers=self.headers).json()
        self.assertEqual(len(second["items"]), 1, second)
        self.assertNotEqual(first["items"][0]["occurrence_id"], second["items"][0]["occurrence_id"])
        # 相关写入抬高 context_version → 旧游标 409 stale_cursor
        self.upload(base, "more.ris", ris("JOUR", "Gamma synthetic report", "J1", source_key="A3"))
        stale = self.client.get(
            f"{base}/import-batches/{batch['batch_id']}/occurrences?limit=1&cursor={first['next_cursor']}",
            headers=self.headers)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_cursor")


class MigrationTests(IdentityBase):
    """迁移 10/11/13：旧库升级、二跑零变更、备份存在、旧行为不变。"""

    def test_old_database_upgrade_is_idempotent_with_backup(self):
        (Path(_FIXTURE.name) / "mig").mkdir(exist_ok=True)
        task, base = self.new_task("irl-migrate")
        self.upload(base, "seed.ris", ris("JOUR", "Seed synthetic report", "J1", source_key="S1"))
        # 复制成一个新路径的旧库：新路径不在本进程的「新建库」登记里，
        # 因而走真实升级路径（含可验证备份）。
        source = self.owner_db(task)
        scratch = Path(tempfile.mkdtemp(prefix="legacy-", dir=str(Path(_FIXTURE.name) / "mig")))
        db = scratch / "legacy.db"
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(db)) as dst:
            src.backup(dst)
        # 造「迁移前形状」库：删掉 10/11/13 的版本行与 10/11/13 的表。
        with closing(sqlite3.connect(db)) as conn, conn:
            for version in identity.VERSIONS:
                conn.execute("DELETE FROM workflow_migrations WHERE version=?", (version,))
            conn.execute("DROP TABLE IF EXISTS workflow_import_identity_events")
            conn.execute("DROP TABLE IF EXISTS workflow_import_file_meta")
            conn.execute("DROP TABLE IF EXISTS workflow_import_batch_meta")
            conn.execute("DROP TABLE IF EXISTS workflow_import_occurrences")
            conn.execute("DROP TABLE IF EXISTS workflow_field_provenance")
            conn.execute("DROP TABLE IF EXISTS workflow_record_provenance")
        backup = db.with_name(db.name + ".pre-irl10-occ.bak")
        if backup.exists():
            backup.unlink()
        store.migrate(db)
        with closing(sqlite3.connect(db)) as conn:
            applied = {r[0] for r in conn.execute("SELECT version FROM workflow_migrations")}
            occurrences = conn.execute("SELECT COUNT(*) FROM workflow_import_occurrences").fetchone()[0]
            inner = conn.execute("PRAGMA table_info(workflow_import_candidates)").fetchall()
        self.assertTrue(set(identity.VERSIONS) <= applied, applied)
        self.assertGreaterEqual(occurrences, 1, "occurrence 必须按既有成员行回填")
        columns = {row[1] for row in inner}
        self.assertTrue({"match_reason_codes", "conflict_fields", "match_policy_version"} <= columns, columns)
        self.assertTrue(backup.is_file(), "升级前必须留下可验证备份")
        # 二跑：字节与行数零变更
        before = db.read_bytes()
        store.migrate(db)
        self.assertEqual(db.read_bytes(), before, "二跑迁移不得改写库文件")
        # 旧行为不变：既有批次详情仍可读，articles 未变
        detail = self.client.get(f"{base}/import-batches", headers=self.headers)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(self.article_titles(task), ["Seed synthetic report"])


class HoldForReplacementTests(IdentityBase):
    """契约 §2：hold_for_replacement 暂存批不得被普通激活接口激活。"""

    def test_hold_blocks_plain_activation(self):
        task, base = self.new_task("irl-hold")
        payload = ris("JOUR", "Replacement candidate report", "J1", doi="10.99999/hold.1",
                      source_key="H1")
        held = self.upload(base, "held.ris", payload, hold_for_replacement="true")
        self.assertTrue(held["hold_for_replacement"], held)
        self.assertTrue(held["staged"], held)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        response = self.client.post(f"{base}/import-batches/{held['batch_id']}/activate",
                                    headers=self.headers,
                                    json={"expected_policy_version": version})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.article_titles(task), [])
        detail = self.client.get(f"{base}/import-batches/{held['batch_id']}", headers=self.headers).json()
        self.assertEqual(detail["status"], "held", detail["status"])


class SearchRunBindingTests(IdentityBase):
    """D1-16：/import 与 /import-batch 接受可选显式 search_run_id 绑定。"""

    def test_search_run_id_bound_to_batch_and_file(self):
        task, base = self.new_task("irl-searchrun")
        first = self.upload(base, "run.ris", ris("JOUR", "Search run synthetic report", "J1",
                                                 source_key="R1"), search_run_id="run-42")
        self.assertEqual(first["search_run_id"], "run-42", first)
        detail = self.client.get(f"{base}/import-batches/{first['batch_id']}", headers=self.headers).json()
        self.assertEqual(detail["files"][0]["search_run_id"], "run-42", detail["files"])
        items = self.occurrences(task, first["batch_id"])
        self.assertEqual(items[0]["search_run_id"], "run-42", items[0])
        batch = self.upload_batch(base, [
            ("b1.ris", ris("JOUR", "Batch run report one", "J1", source_key="B1")),
            ("b2.ris", ris("JOUR", "Batch run report two", "J1", source_key="B2")),
        ], search_run_id="run-43")
        self.assertEqual(batch["search_run_id"], "run-43", batch)
        plain = self.upload(base, "plain.ris", ris("JOUR", "Plain report", "J1", source_key="P1"))
        self.assertIsNone(plain["search_run_id"], plain)


class ReviewRegressionTests(IdentityBase):
    """B1 独立复审缺陷回归（F1/F2/N2/N3/S2/S3 + 覆盖缺口 C1/C3）。"""

    # F1：无 DOI 时「题名+作者+年+刊」相同的两条独立文献（卷页不同）不得自动合并。
    def test_same_bibliography_different_volume_not_merged(self):
        task, base = self.new_task("irl-f1-editorial")
        # 不带 ID/DOI：解析器把题录内容摘要（_record_id，不含卷页）当作生成键
        # 线索，两条由此共用同一生成键——正是复审实测的缺陷路径。
        self.upload(base, "editorial-12.ris",
                    ris("JOUR", "Editorial", "Journal of Synthetic Work",
                        volume="12", pages="3"))
        second = self.upload(base, "editorial-13.ris",
                             ris("JOUR", "Editorial", "Journal of Synthetic Work",
                                 volume="13", pages="41"))
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 0, second)
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 1, second)
        occurrences = self.occurrences(task, second["batch_id"])
        self.assertEqual(occurrences[0]["disposition"], "awaiting_identity_review", occurrences)
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            rows = conn.execute(
                "SELECT zotero_key,is_duplicate_of FROM articles").fetchall()
        self.assertEqual(len(rows), 1, "第二条不得被并进同一报告或另立报告")
        self.assertIsNone(rows[0][1], rows)

    # F2：待核行的来路状态不得写 complete；unknown/partial 计数如实。
    def test_awaiting_occurrence_provenance_not_complete(self):
        task, base = self.new_task("irl-f2-prov")
        self.upload(base, "thesis.ris", ris("THES", THESIS_TITLE, "University Theses"))
        second = self.upload(base, "journal.ris", ris("JOUR", THESIS_TITLE, "Synthetic Journal"))
        items = self.occurrences(task, second["batch_id"])
        self.assertEqual(items[0]["disposition"], "awaiting_identity_review", items)
        self.assertEqual(items[0]["provenance_status"], "partial", items[0])
        detail = self.client.get(f"{base}/import-batches/{second['batch_id']}",
                                 headers=self.headers).json()
        self.assertGreaterEqual(detail["files"][0]["unknown_provenance_count"], 1,
                                detail["files"][0])

    # N2：held 批的同内容被不带 hold 重传成新批次后，普通 /activate 必须拒绝。
    def test_held_content_cannot_be_activated_via_reimport(self):
        task, base = self.new_task("irl-n2-held")
        payload = ris("JOUR", "Held synthetic report", "Journal H", source_key="H1")
        held = self.upload(base, "held.ris", payload, hold_for_replacement="true")
        self.assertEqual(str(held.get("status", "")), "held", held)
        # 同一文件名 + 同一字节：解析出同一来源行（record 跨批共享），这是复审
        # 描述的「重传同一文件」路径。
        replay = self.upload(base, "held.ris", payload)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        blocked = self.client.post(f"{base}/import-batches/{replay['batch_id']}/activate",
                                   headers=self.headers,
                                   json={"expected_policy_version": version})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        body = blocked.json()
        detail = body.get("detail") if isinstance(body.get("detail"), dict) else body
        self.assertEqual(detail.get("error_code"), "import_merge_held_for_replacement", body)
        self.assertEqual(self.article_titles(task), [], "held 内容不得经重导激活")

    # N3：确认「同一报告」后 occurrence 处置与待核计数立即刷新。
    def test_identity_decision_refreshes_disposition_and_counts(self):
        task, base = self.new_task("irl-n3-refresh")
        shared = "10.99999/irl.n3"
        self.upload(base, "a.ris", ris("JOUR", THESIS_TITLE, "Journal N3",
                                       doi=shared, source_key="N3A"))
        # 同 DOI 但类型不同 → 出版冲突 → 待核候选（B1 口径）。
        second = self.upload(base, "b.ris", ris("THES", THESIS_TITLE, "Journal N3",
                                                doi=shared, source_key="N3B"))
        candidates = self.candidates(task, second["batch_id"])
        pending = next(c for c in candidates if c["kind"] == "identity_conflict")
        caps_before = self.client.get(base + "/review-corrections/capabilities",
                                      headers=self.headers).json()
        self.assertEqual(caps_before["pending_identity_review"], 1, caps_before)
        active_member = next(m for m in pending["members"] if m["ref_type"] == "active")
        decided = self.decide(base, second["batch_id"], pending["id"], "duplicate",
                              keeper_key=active_member["ref_id"])
        self.assertEqual(decided.status_code, 200, decided.text)
        caps_after = self.client.get(base + "/review-corrections/capabilities",
                                     headers=self.headers).json()
        self.assertEqual(caps_after["pending_identity_review"], 0, caps_after)
        detail = self.client.get(f"{base}/import-batches/{second['batch_id']}",
                                 headers=self.headers).json()
        self.assertEqual(detail["disposition_counts"]["awaiting_identity_review"], 0, detail)

    # N4：畸形游标一律结构化 4xx，不得 500、不得静默错页。
    def test_malformed_cursor_is_structured_error(self):
        task, base = self.new_task("irl-n4-cursor")
        batch = self.upload_batch(base, [
            ("c1.ris", ris("JOUR", "Cursor one", "J1", source_key="C1")),
            ("c2.ris", ris("JOUR", "Cursor two", "J1", source_key="C2")),
        ])
        first = self.client.get(
            f"{base}/import-batches/{batch['batch_id']}/occurrences?limit=1",
            headers=self.headers).json()
        token = first["next_cursor"]
        payload = json.loads(base64.urlsafe_b64decode(token + '=' * (-len(token) % 4)))
        variants = []
        for broken in ({k: v for k, v in payload.items() if k != 'ri'},
                       dict(payload, ri='abc'),
                       dict(payload, fi='1.5'),
                       dict(payload, oc=None),
                       dict(payload, oc='')):
            variants.append(base64.urlsafe_b64encode(
                json.dumps(broken).encode()).decode().rstrip('='))
        variants.append('not-base64-')
        for cursor in variants:
            response = self.client.get(
                f"{base}/import-batches/{batch['batch_id']}/occurrences?limit=1&cursor={cursor}",
                headers=self.headers)
            self.assertNotEqual(response.status_code, 500, (cursor, response.text))
            self.assertIn(response.status_code, (409, 422), (cursor, response.text))
            self.assertIn(response.json()["detail"]["code"],
                          ("invalid_command", "stale_cursor"), response.text)

    # S2：人工确认保留依据自由文本、准则版本与保留者报告 ID。
    def test_identity_decision_records_basis_and_keeper(self):
        task, base = self.new_task("irl-s2-basis")
        shared = "10.99999/irl.s2"
        self.upload(base, "k1.ris", ris("JOUR", THESIS_TITLE, "Journal S2",
                                        doi=shared, source_key="S2A"))
        second = self.upload(base, "k2.ris", ris("THES", THESIS_TITLE, "Journal S2",
                                                 doi=shared, source_key="S2B"))
        candidates = self.candidates(task, second["batch_id"])
        conflict = next(c for c in candidates if c["kind"] == "identity_conflict")
        active_member = next(m for m in conflict["members"] if m["ref_type"] == "active")
        decided = self.decide(base, second["batch_id"], conflict["id"], "duplicate",
                              keeper_key=active_member["ref_id"],
                              basis="两库同 DOI，人工核对为同一报告")
        self.assertEqual(decided.status_code, 200, decided.text)
        events = self.db_rows(
            task, "SELECT action,basis,reason_codes,policy_version FROM "
                  "workflow_import_identity_events WHERE action='confirmed_same_report'")
        self.assertTrue(events, events)
        row = events[-1]
        self.assertIn("两库同 DOI", row["basis"], row)
        self.assertGreaterEqual(row["policy_version"], 1)
        self.assertTrue(any(code.startswith("keeper_report:")
                            for code in json.loads(row["reason_codes"])), row)

    # S3：非拉丁检索词的 occurrence 搜索与 Python casefold 口径一致。
    def test_occurrence_search_matches_non_latin(self):
        task, base = self.new_task("irl-s3-cjk")
        batch = self.upload_batch(base, [
            ("zh.ris", ris("JOUR", "合成教育研究样本", "教育学报", source_key="ZH1")),
            ("other.ris", ris("JOUR", "Unrelated synthetic report", "J1", source_key="EN1")),
        ])
        found = self.client.get(
            f"{base}/import-batches/{batch['batch_id']}/occurrences?q=教育",
            headers=self.headers).json()
        titles = [item["title"] for item in found["items"]]
        self.assertEqual(titles, ["合成教育研究样本"], found)
        upper = self.client.get(
            f"{base}/import-batches/{batch['batch_id']}/occurrences?q=EDUCATION",
            headers=self.headers)
        self.assertEqual(upper.status_code, 200, upper.text)

    def mark_researched(self, task_id: str) -> None:
        """把任务切到 researched（受保护）状态，后续导入不再自动激活。"""
        from coscreen import db as db_mod
        ctx = app.state.review_workflow.context(task_id, self.user)
        db_mod.init_db(ctx.owner_db)
        store.migrate(ctx.owner_db)
        with closing(workflow.connect(ctx.owner_db)) as conn, conn:
            conn.execute("UPDATE workflow_import_state SET researched=1 WHERE singleton=1")

    def workflow_version(self, base: str) -> int:
        response = self.client.get(base + "/workflow-settings", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["version"]

    def test_confirmed_duplicate_counted_on_plain_path(self):
        """未受保护路径：同 DOI 的第二次导入旧字段如实计 1（基线口径）。"""
        task, base = self.new_task("irl-ndup-plain")
        shared = "10.99999/irl.ndup.01"
        first = self.upload(base, "db1.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup",
                                                 doi=shared, source_key="ND1"))
        self.assertEqual(first.get("n_duplicates", 0), 0, first)
        second = self.upload(base, "db2.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup",
                                                  doi=shared, source_key="ND2"))
        self.assertEqual(second.get("n_duplicates"), 1, second)
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 1, second)
        self.assertEqual(self.occurrences(task, second["batch_id"])[0]["disposition"],
                         "confirmed_duplicate")

    def test_confirmed_duplicate_counted_on_researched_path(self):
        """受保护路径：已确认重复的重导，旧字段与 identity_summary 一致。

        这是本轮整改的口径统一点（不是回归修复）：改动前受保护路径恒为 0，
        而 occurrence 处置已正确给 ``confirmed_duplicate``。
        """
        task, base = self.new_task("irl-ndup-researched")
        shared = "10.99999/irl.ndup.02"
        self.upload(base, "db1.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup",
                                         doi=shared, source_key="ND1"))
        # 第二条（同 DOI、独立来源键）在原路径上被自动确认为同一报告的重复。
        duplicate = self.upload(base, "db2.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup",
                                                     doi=shared, source_key="ND2"))
        self.assertEqual(duplicate.get("n_duplicates"), 1, duplicate)
        self.mark_researched(task)
        # 受保护路径重导那条已被确认为重复的来源：不跑 initial_save，
        # 旧字段必须仍从 occurrence 处置派生为 1（不是缺省 0）。
        again = self.upload(base, "db2.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup",
                                                 doi=shared, source_key="ND2"))
        self.assertEqual(again.get("n_duplicates"), 1, again)
        self.assertEqual(again.get("exact_duplicates"), 1, again)
        self.assertEqual(again["identity_summary"]["confirmed_duplicate_count"], 1, again)

    def test_researched_path_staged_batch_is_not_a_duplicate_yet(self):
        """受保护路径的暂存批不是「已确认重复」：旧字段如实为 0。

        受保护路径只解析/比对、不激活，暂存 occurrence 的处置是 ``staged``
        （同批同 DOI 的重复行也是 ``staged``）。把它们计成 ``n_duplicates``
        会伪造「已确认」，因此旧字段必须保持 0，而重复线索由
        ``exact_match_hits`` / ``duplicates_against_db`` 表达。
        """
        task, base = self.new_task("irl-ndup-batch")
        shared = "10.99999/irl.ndup.03"
        first = self.upload(base, "db1.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup",
                                                 doi=shared, source_key="ND1"))
        self.assertEqual(
            self.client.post(f"{base}/import-batches/{first['batch_id']}/activate",
                             headers=self.headers,
                             json={"expected_policy_version": self.workflow_version(base)}).status_code,
            200)
        self.mark_researched(task)
        batch = self.upload_batch(base, [
            ("db2.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup", doi=shared, source_key="ND2")),
            ("new.ris", ris("JOUR", "A brand new synthetic report", "Journal Ndup",
                            doi="10.99999/irl.ndup.03b", source_key="ND3")),
        ])
        self.assertTrue(batch["staged"], batch)
        self.assertEqual(batch.get("n_duplicates"), 0, batch)
        self.assertEqual(batch.get("exact_duplicates"), 0, batch)
        self.assertEqual(batch["identity_summary"]["confirmed_duplicate_count"], 0, batch)
        self.assertGreaterEqual(batch["exact_match_hits"], 1, batch)

    def test_awaiting_identity_review_not_counted_as_duplicate(self):
        """身份待核不是已确认重复：n_duplicates 保持 0，待核计数如实。"""
        task, base = self.new_task("irl-ndup-awaiting")
        self.mark_researched(task)
        first = self.upload(base, "a.ris", ris("JOUR", THESIS_TITLE, "Journal Ndup"))
        self.assertEqual(first.get("n_duplicates", 0), 0, first)
        second = self.upload(base, "b.ris", ris("THES", THESIS_TITLE, "University Theses"))
        self.assertEqual(second.get("n_duplicates"), 0, second)
        self.assertEqual(second.get("exact_duplicates"), 0, second)
        self.assertEqual(second["identity_summary"]["awaiting_identity_review_count"], 1, second)
        self.assertEqual(second["identity_summary"]["confirmed_duplicate_count"], 0, second)

    def test_brand_new_record_reports_zero_duplicates(self):
        """全新记录：两条路径都报 0（不得伪计数）。"""
        task, base = self.new_task("irl-ndup-new")
        plain = self.upload(base, "one.ris", ris("JOUR", "First new report", "J1",
                                                 doi="10.99999/irl.ndup.04"))
        self.assertEqual(plain.get("n_duplicates", 0), 0, plain)
        self.assertEqual(plain["identity_summary"]["confirmed_duplicate_count"], 0, plain)
        self.mark_researched(task)
        protected = self.upload(base, "two.ris", ris("JOUR", "Second new report", "J1",
                                                      doi="10.99999/irl.ndup.05"))
        self.assertEqual(protected.get("n_duplicates", 0), 0, protected)
        self.assertEqual(protected["identity_summary"]["confirmed_duplicate_count"], 0, protected)



if __name__ == "__main__":
    unittest.main(verbosity=2)
