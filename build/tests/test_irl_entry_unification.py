# -*- coding: utf-8 -*-
"""IRL-1 T1-E｜导入入口统一（I06 / D1-53）：同一组题录内容的身份判定矩阵。

矩阵 E1–E11 按入口参数化。五个入口（RIS、CSV、Zotero、站内检索 ERIC、更新
检索）全部汇入 ``ImportRuntime.upload → process → store.prepare`` 这一条写库
管道；本套件因此以「同一场景 × 逐入口」断言同一套处置，而不是分别验证各
入口自身实现。

各入口的摘要字段同形：``staged``、``activated_new_total``、``n_duplicates``、
``disposition_counts``、``identity_summary``、``parse_failed_count``。

唯一与入口相关的差异是**受保护路径**（任务已有研究 → 更新检索恒走它）不
激活，只把已识别的题录留在暂存（E10）：因此身份判定（待核/候选/是否同一
报告）五入口一致，激活与否按 ``protected`` 如实断言。

运行：``pytest build/tests/test_irl_entry_unification.py -q``。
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_e_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import eric_search_api as eric  # noqa: E402
from custom_backend import zotero_local_api as zotero  # noqa: E402
from custom_backend.main import app  # noqa: E402
from coscreen import review_identity as identity  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

TITLE = "Sampling frame in synthetic learning studies"
ENTRIES = ("ris", "csv", "zotero", "eric", "living")
CSV_HEADER = "Key,Title,Author,Publication Year,Publication Title,Item Type,DOI\n"


def ris(kind, title, journal, *, authors="Tanner, Mei", year="2024", doi="",
        volume="12", issue="3", start="1", end="4", source_key=None):
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}",
             f"JO  - {journal}"]
    if volume:
        lines.append(f"VL  - {volume}")
    if issue:
        lines.append(f"IS  - {issue}")
    if start:
        lines.append(f"SP  - {start}")
    if end:
        lines.append(f"EP  - {end}")
    if doi:
        lines.append(f"DO  - {doi}")
    if source_key:
        lines.append(f"ID  - {source_key}")
    return "\n".join(lines) + "\nER  - \n"


def csv_row(key, title, authors, year, journal, kind, doi=""):
    return f'"{key}","{title}","{authors}","{year}","{journal}","{kind}","{doi}"\n'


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


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        suffix = cls.__name__.lower()
        user = auth_mod.create_user(f"irl1e-{suffix}@example.test", "Irl1-E-Tests-2026")
        cls.auth = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}
        cls.user = {"user_id": user["id"], "username": user["username"]}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    # -- helpers ---------------------------------------------------------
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

    def seed(self, base, *, kind="THES", journal="University Theses", doi="",
             authors="Tanner, Mei", year="2024", volume="12", issue="3",
             start="1", end="4"):
        payload = ris(kind, TITLE, journal, doi=doi, authors=authors, year=year,
                      volume=volume, issue=issue, start=start, end=end)
        response = self.client.post(base + "/import", headers=self.auth,
                                    files={"file": ("seed.ris", payload, "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # -- the five entries ------------------------------------------------
    def import_via(self, base, entry, *, kind="JOUR", journal="Synthetic Journal", doi="",
                   authors="Tanner, Mei", year="2024", volume="12", issue="3",
                   start="1", end="4", title=TITLE):
        if entry == "ris":
            response = self.client.post(
                base + "/import", headers=self.auth,
                files={"file": ("second.ris", ris(kind, title, journal, authors=authors, year=year,
                                                  doi=doi, volume=volume, issue=issue,
                                                  start=start, end=end), "text/plain")})
        elif entry == "csv":
            body = (CSV_HEADER + csv_row("D1", title, authors, year, journal, kind, doi)).encode()
            response = self.client.post(base + "/import", headers=self.auth,
                                        files={"file": ("second.csv", body, "text/csv")})
        elif entry == "zotero":
            item_type = "journalArticle" if kind.upper() == "JOUR" else "thesis"
            data = {"key": "ZT1", "itemType": item_type, "title": title,
                    "creators": [{"creatorType": "author",
                                  "lastName": authors.split(",")[0].strip(),
                                  "firstName": authors.split(",")[1].strip() if "," in authors else ""}],
                    "publicationTitle": journal, "date": str(year)}
            if doi:
                data["DOI"] = doi
            items = [{"key": "ZT1", "version": 1, "data": data}]

            def fake_fetch(path, items=items):
                if "/collections?" in path:
                    return [{"key": "COLLX", "version": 1,
                             "data": {"key": "COLLX", "name": "Synthetic collection"}}]
                return items

            with mock.patch.object(zotero, "_fetch_json", fake_fetch):
                response = self.client.post(base + "/zotero-local/import", headers=self.auth,
                                            json={"collection_keys": ["COLLX"]})
        elif entry == "eric":
            doc = {"id": "EJ999001", "title": title, "author": [authors], "source": journal,
                   "publicationtype": ["Journal Articles" if kind.upper() == "JOUR" else "Theses"],
                   "publicationdateyear": int(year),
                   "url": ("https://doi.org/" + doi) if doi else ""}
            payload = json.dumps({"response": {"numFound": 1, "start": 0, "docs": [doc]}}).encode()
            with mock.patch.object(eric, "_open", return_value=payload):
                response = self.client.post(base + "/eric/import", headers=self.auth,
                                            json={"query": "synthetic identity", "limit": 20})
        elif entry == "living":
            import custom_backend.living_review_plugin as lr_plugin
            articles = [{"zotero_key": "PMID-991001", "item_type": kind, "title": title,
                         "authors": authors, "journal": journal, "year": int(year), "doi": doi,
                         "abstract": "", "url": "", "source_format": "ris", "raw": {"PMID": "991001"}}]
            with mock.patch.object(lr_plugin, "fetch_pubmed_updates", return_value=articles):
                response = self.client.post(base + "/living-review/check-now", headers=self.auth,
                                            json={"query_string": "synthetic[ti]",
                                                  "since_date": "2024-01-01"})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()["import"]
        else:
            raise AssertionError(entry)
        self.assertEqual(response.status_code, 200, (entry, response.text))
        return response.json()

    # -- shared assertions ------------------------------------------------
    def summary_shape(self, body):
        for field in ("staged", "activated_new_total", "n_duplicates",
                      "disposition_counts", "identity_summary", "parse_failed_count"):
            self.assertIn(field, body, (field, sorted(body)))
        for field in ("confirmed_duplicate_count", "awaiting_identity_review_count",
                      "activated_count", "staged_count", "parse_failed_count"):
            self.assertIn(field, body["identity_summary"], body["identity_summary"])

    def articles(self, task_id):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            return conn.execute(
                "SELECT zotero_key, is_duplicate_of FROM articles").fetchall()

    def assert_awaiting(self, task, body):
        """强相似冲突：待核 + 身份候选，不进文献表，旧标题组 0。"""
        self.summary_shape(body)
        self.assertTrue(body["staged"], body)
        self.assertEqual(body["identity_summary"]["awaiting_identity_review_count"], 1, body)
        self.assertEqual(body["identity_summary"]["confirmed_duplicate_count"], 0, body)
        self.assertEqual(body["identity_summary"]["activated_count"], 0, body)
        self.assertEqual(body["n_duplicates"], 0, body)
        kinds = self.rows(task, "SELECT kind FROM workflow_import_candidates "
                                "WHERE status IN ('pending','undecided')")
        self.assertIn("identity_conflict", [row["kind"] for row in kinds], kinds)
        legacy = self.rows(task, "SELECT COUNT(*) AS n FROM title_duplicate_reviews "
                                 "WHERE status IN ('pending','undecided')")
        self.assertEqual(legacy[0]["n"], 0, legacy)
        self.assertEqual(len(self.articles(task)), 1)

    def assert_confirmed(self, task, body, *, protected, extra_metadata=False):
        """同 DOI 且出版相容：确认同一报告（两条来源、一个筛选项）。

        ``extra_metadata``：入口自带额外字段（ERIC 的规范落地页 URL、更新检索
        的 PMID）时会生成元数据提案——身份判定仍是「同一报告」，但该行按既有
        口径留在暂存等元数据确认。这是身份之外的既有行为，不是入口判定分歧。
        """
        self.summary_shape(body)
        self.assertEqual(body["identity_summary"]["awaiting_identity_review_count"], 0, body)
        rows = self.articles(task)
        canonical = [row for row in rows if row[1] is None]
        self.assertEqual(len(canonical), 1, rows)
        self.assertTrue(all(row[1] in (None, canonical[0][0]) for row in rows), rows)
        if protected:
            # 受保护路径确认为同一报告但留在暂存等显式激活（D1-55 已钉）。
            self.assertTrue(body["staged"], body)
            self.assertEqual(body["identity_summary"]["staged_count"], 1, body)
            return
        if extra_metadata and body["staged"]:
            # 身份已确认为同一报告（exact_doi 命中、n_duplicates=1），
            # 只是存在元数据提案；如实断言而不伪称已激活。
            self.assertGreaterEqual(body["exact_match_hits"], 1, body)
            self.assertGreaterEqual(body["n_duplicates"], 1, body)
            self.assertEqual(body["identity_summary"]["staged_count"], 1, body)
            return
        self.assertFalse(body["staged"], body)
        self.assertEqual(body["identity_summary"]["confirmed_duplicate_count"], 1, body)
        response = self.client.get(f"/api/tasks/{task}/work-queue/screen", headers=self.auth)
        self.assertEqual(response.json()["total"], 1, response.text)
        with closing(sqlite3.connect(self.owner_db(task))) as conn:
            linked = conn.execute(
                "SELECT COUNT(DISTINCT source_id) FROM workflow_article_sources "
                "WHERE zotero_key=?", (canonical[0][0],)).fetchone()[0]
        self.assertGreaterEqual(linked, 2, linked)

    def assert_weak(self, task, body, *, protected):
        """弱相似：两条都激活 + 旧标题组提示；不产生待核。"""
        self.summary_shape(body)
        self.assertEqual(body["identity_summary"]["awaiting_identity_review_count"], 0, body)
        self.assertEqual(body["identity_summary"]["confirmed_duplicate_count"], 0, body)
        pending = self.rows(task, "SELECT kind FROM workflow_import_candidates "
                                  "WHERE status IN ('pending','undecided')")
        self.assertFalse([row for row in pending if row["kind"] == "identity_conflict"], pending)
        rows = self.articles(task)
        self.assertTrue(all(row[1] is None for row in rows), rows)
        if protected:
            # 受保护路径不激活，旧标题复核组也不生成（它由激活时的 upsert 写）；
            # 等价的「不阻断的候选提示」是 title/fuzzy 候选。
            self.assertEqual(len(rows), 1, rows)
            self.assertTrue(
                any(row["kind"] in ("title", "fuzzy") for row in pending) or
                body["title_review_pending"] >= 1, (pending, body["title_review_pending"]))
        else:
            self.assertEqual(len(rows), 2, rows)
            self.assertGreaterEqual(body["title_review_pending"], 1, body)
            self.assertEqual(body["identity_summary"]["activated_count"], 1, body)


class ContentClassBoundaryTests(_ServerModeClassEnv, unittest.TestCase):
    """``classify_content_pair`` 的判定边界（D1-69 与 E6 的四条弱相似轴）。

    这些是**判定函数**层面的钉子：矩阵用例证明五入口共用同一处置，但弱相似
    的几条轴（年份差、仅共享期刊级标识、单方 DOI）在端到端上可能被既有证据
    门或旧标题复核「碰巧」兜住——把其中一条轴过度收紧成待核时，只有直接钉
    住分类函数的用例才会变红。
    """

    @staticmethod
    def art(**kw):
        kw.setdefault("zotero_key", "k1")
        kw.setdefault("item_type", "JOUR")
        kw.setdefault("authors", "Smith, J.")
        kw.setdefault("year", 2020)
        return Article(**kw)

    def classify(self, left, right):
        forward = identity.classify_content_pair(left, right)
        backward = identity.classify_content_pair(right, left)
        self.assertEqual(forward[0], backward[0], (forward, backward))
        self.assertEqual(forward[2], backward[2], (forward, backward))
        return forward

    # -- D1-69：类型/载体冲突优先于年份差异，带不带 DOI 一致 -----------------
    def test_d69_year_diff_with_type_and_carrier_conflict_awaits(self):
        """预印本 vs 正式版（类型+载体+年份都不同）→ 待核，不是弱相似。"""
        preprint = self.art(title="Synthetic cohort retention", item_type="RPRT",
                            journal="bioRxiv", year=2019)
        published = self.art(title="Synthetic cohort retention", item_type="JOUR",
                             journal="Journal Alpha", year=2020, zotero_key="k2")
        cls, reasons, fields = self.classify(preprint, published)
        self.assertEqual(cls, "identity_conflict", (reasons, fields))
        self.assertIn("item_type", fields, fields)
        self.assertIn("journal", fields, fields)

    def test_d69_year_diff_type_conflict_with_equal_doi_awaits(self):
        """同一 DOI 下年份+类型冲突同样待核（两条路径同口径）。"""
        left = self.art(title="Synthetic cohort retention", doi="10.99999/irl.d69",
                        journal="Journal Alpha", year=2019)
        right = self.art(title="Synthetic cohort retention", item_type="THES",
                         doi="10.99999/irl.d69", journal="Journal Alpha", year=2020,
                         zotero_key="k2")
        cls, reasons, fields = self.classify(left, right)
        self.assertEqual(cls, "identity_conflict", (reasons, fields))
        self.assertIn("item_type", fields, fields)

    def test_d69_year_diff_without_type_or_carrier_conflict_is_weak(self):
        """只有年份不同、类型与载体一致 → 弱相似（E6），不得升为待核。"""
        left = self.art(title="Synthetic cohort retention", journal="Journal Alpha", year=2019)
        right = self.art(title="Synthetic cohort retention", journal="Journal Alpha",
                         year=2020, zotero_key="k2")
        cls, reasons, fields = self.classify(left, right)
        self.assertEqual(cls, "broad_candidate", (reasons, fields))
        self.assertIn("title_similar_year_differs", reasons, reasons)

    # -- E6 四条弱相似轴：每条都是「激活 + 不产生待核」 ---------------------
    def test_e6_axis_author_differs_is_weak(self):
        left = self.art(title="Synthetic cohort retention", journal="Journal Alpha")
        right = self.art(title="Synthetic cohort retention", journal="Journal Alpha",
                         authors="Okafor, Ada", zotero_key="k2")
        cls, reasons, fields = self.classify(left, right)
        self.assertEqual(cls, "broad_candidate", (reasons, fields))
        self.assertIn("title_similar_author_differs", reasons, reasons)

    def test_e6_axis_year_differs_is_weak(self):
        left = self.art(title="Synthetic cohort retention", journal="Journal Alpha", year=2019)
        right = self.art(title="Synthetic cohort retention", journal="Journal Alpha",
                         year=2020, zotero_key="k2")
        cls, reasons, _fields = self.classify(left, right)
        self.assertEqual(cls, "broad_candidate", (reasons,))
        self.assertIn("title_similar_year_differs", reasons, reasons)

    def test_e6_axis_shared_journal_level_identifier_is_weak(self):
        """仅共享 ``(issn)`` 期刊级标识 → 候选线索，绝不阻断激活。"""
        left = self.art(title="Synthetic report one", journal="Journal Alpha",
                        doi="10.1002/(issn)1545-7249")
        right = self.art(title="Synthetic report two", journal="Journal Beta",
                         doi="10.1002/(issn)1545-7249", zotero_key="k2")
        cls, reasons, fields = self.classify(left, right)
        self.assertEqual(cls, "broad_candidate", (reasons, fields))
        self.assertIn("journal_level_identifier", reasons, reasons)

    def test_e6_axis_single_side_doi_is_weak(self):
        """单方 DOI 只是线索，不得拦成身份冲突。"""
        left = self.art(title="Synthetic cohort retention", journal="Journal Alpha",
                        doi="10.99999/irl.single")
        right = self.art(title="Synthetic cohort retention", journal="Journal Alpha",
                         zotero_key="k2")
        cls, reasons, fields = self.classify(left, right)
        self.assertEqual(cls, "broad_candidate", (reasons, fields))
        self.assertIn("single_side_doi", reasons, reasons)


class BatchClassificationScalingTests(_ServerModeClassEnv, unittest.TestCase):
    """同批分类必须是线性（D1-70）：不得逐行重解析整批已处理行。

    以 ``json.loads`` 调用次数为规尺（不依赖机器速度）：每条 incoming 的
    解析次数恒定才说明分类索引是增量维护的；若退回「每条记录重新
    ``json.loads`` 全部先前行」，解析次数会随批量平方增长。
    """

    def _prepare_loads(self, rows):
        from coscreen import db as db_mod
        from coscreen import review_imports as store
        from coscreen import review_workflow as workflow
        tmp = tempfile.mkdtemp(prefix="rf_irl1_scale_", dir=_FIXTURE.name)
        db_path = Path(tmp) / "scale.db"
        db_mod.init_db(db_path)
        store.migrate(db_path)
        with closing(workflow.connect(db_path)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS workflow_source_details"
                         "(id TEXT PRIMARY KEY, identity TEXT, label TEXT)")
            conn.execute("INSERT OR IGNORE INTO workflow_sources"
                         "(id,name,normalized_name,active,created_at) "
                         "VALUES('scale-src','Bulk CSV','bulk csv',1,'2026-01-01T00:00:00Z')")
            files = [{
                "name": "bulk.csv", "digest": "d" * 64,
                "articles": [Article(zotero_key=f"SC{i}", item_type="JOUR",
                                     title=f"Scaling synthetic record {i} about topic {i * 7}",
                                     authors=f"Person {i}", journal="Scaling Journal",
                                     year=2020, doi="", raw={"k": i})
                             for i in range(rows)],
                "originals": [{"row": i} for i in range(rows)],
                "raw_path": str(Path(tmp) / "bulk.csv"),
                "source_id": "scale-src", "source_ids": ["scale-src"] * rows,
            }]
            real_loads = json.loads
            calls = []

            def counting(*args, **kwargs):
                calls.append(1)
                return real_loads(*args, **kwargs)

            with mock.patch.object(json, "loads", counting):
                store.prepare(conn, files, batch_id="scalebatch", history_id="scalehist",
                              owner_id="scale", import_type="single", protected=False,
                              title_groups=lambda reps, keys, fuzzy: [],
                              progress_callback=lambda *a: None)
        return len(calls)

    def test_per_row_json_parse_count_does_not_grow_with_batch(self):
        small_rows, large_rows = 150, 450
        small = self._prepare_loads(small_rows)
        large = self._prepare_loads(large_rows)
        # 线性：每行解析次数恒定，三倍批量解析次数仍约等于三倍。
        self.assertLessEqual(large, small * 3.5,
                             (f"json.loads 随批量超线性增长（{small_rows}→{small}、"
                              f"{large_rows}→{large}）：同批分类退回了全量重解析"))
        self.assertLessEqual(large / large_rows, 12,
                             (small, large, large / large_rows))


class EntryMatrixTests(_ServerModeClassEnv, _Base):
    """E1–E4、E6 的逐入口矩阵。"""

    def _check_each_entry(self, scenario, name, assert_fn, *, seed_kw=None):
        """对每个入口建空任务跑场景并在 subTest 内直接断言（不用生成器）。"""
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                task, base = self.new_task(f"e-{name}-{entry}")
                self.seed(base, **(seed_kw or {}))
                if entry == "living":
                    self.mark_researched(task)
                body = scenario(self, base, entry)
                assert_fn(task, body, entry == "living")

    # E2：同 DOI 但类型/载体冲突（I02）→ 待核 + 身份候选（列冲突字段）。
    def test_e2_same_doi_type_conflict_awaits_on_every_entry(self):
        def scenario(test, base, entry):
            body = test.import_via(base, entry, kind="JOUR", journal="Synthetic Journal",
                                   doi="10.99999/irl.e2")
            candidates = test.client.get(
                f"{base}/import-batches/{body['batch_id']}/candidates?view=all",
                headers=test.auth).json()["candidates"]
            conflict = next(c for c in candidates if c["kind"] == "identity_conflict")
            test.assertIn("item_type", json.loads(conflict["conflict_fields"]), conflict)
            # 生成键复用被出版冲突门挡住时 reason 为 generated_key_publication_conflict，
            # 内容分类路径为 identity_doi_equal；两者都是「同 DOI + 类型冲突」。
            codes = json.loads(conflict["match_reason_codes"])
            test.assertTrue(
                {"identity_doi_equal", "generated_key_publication_conflict"} & set(codes), codes)
            detail = test.client.get(f"{base}/import-batches/{body['batch_id']}",
                                     headers=test.auth)
            test.assertEqual(detail.status_code, 200, detail.text)
            return body
        self._check_each_entry(scenario, "e2",
                               lambda task, body, _p: self.assert_awaiting(task, body),
                               seed_kw={"doi": "10.99999/irl.e2"})

    # E3：同题同作者同年、无 DOI、类型不同（I03）→ 待核 + 身份候选。
    def test_e3_same_title_author_year_type_conflict_awaits_on_every_entry(self):
        def scenario(test, base, entry):
            return test.import_via(base, entry, kind="JOUR", journal="Synthetic Journal")
        def check(task, body, _protected):
            self.assert_awaiting(task, body)
            occurrences = self.rows(
                task, "SELECT disposition FROM workflow_import_occurrences "
                      "WHERE batch_id=? ORDER BY row_index", (body["batch_id"],))
            self.assertEqual([row["disposition"] for row in occurrences],
                             ["awaiting_identity_review"], occurrences)
        self._check_each_entry(scenario, "e3", check)

    # E4：同刊同作者同年同题、卷页不同、无 DOI → 待核 + 身份候选。
    def test_e4_same_journal_different_locator_awaits_on_every_entry(self):
        def scenario(test, base, entry):
            return test.import_via(base, entry, kind="JOUR", journal="Synthetic Journal",
                                   volume="13", issue="41", start="7", end="9")
        self._check_each_entry(scenario, "e4",
                               lambda task, body, _p: self.assert_awaiting(task, body),
                               seed_kw={"kind": "JOUR", "journal": "Synthetic Journal"})

    # E6：弱相似（作者可证不同）→ 两条都激活 + 旧标题组提示，不产生 awaiting。
    def test_e6_weak_similarity_activates_on_every_entry(self):
        def scenario(test, base, entry):
            return test.import_via(base, entry, kind="JOUR", journal="Synthetic Journal",
                                   authors="Okafor, Ada")
        self._check_each_entry(scenario, "e6",
                               lambda task, body, protected: self.assert_weak(
                                   task, body, protected=protected))

    # D1-69：题名+作者强匹配、类型/载体冲突且年份差 1 → 五入口一律待核。
    # 修复前无 DOI 路径会因「年份不同」先降级成弱相似（两条都激活），
    # 与带 DOI 的同一情形（待核）不对称。
    def test_d69_preprint_vs_published_awaits_on_every_entry(self):
        def scenario(test, base, entry):
            return test.import_via(base, entry, kind="JOUR", journal="Synthetic Journal",
                                   year="2020")
        self._check_each_entry(scenario, "d69",
                               lambda task, body, _p: self.assert_awaiting(task, body),
                               seed_kw={"kind": "RPRT", "journal": "bioRxiv",
                                        "year": "2019"})

    # E1：同 DOI + 类型相同 + 载体相同或一方为空 + 无出版冲突。
    def test_e1_same_doi_same_report_on_every_entry(self):
        def scenario(test, base, entry):
            return test.import_via(base, entry, kind="JOUR", journal="Synthetic Journal",
                                   doi="10.99999/irl.e1")

        def check(task, body, protected):
            self.assert_confirmed(task, body, protected=protected,
                                  extra_metadata=True)
        self._check_each_entry(scenario, "e1", check,
                               seed_kw={"kind": "JOUR", "journal": "Synthetic Journal",
                                        "doi": "10.99999/irl.e1"})


class MatrixScenarioTests(_ServerModeClassEnv, _Base):
    """E5/E7/E9/E11：非「逐入口」但必须成立的顺序与幂等性质。"""

    # E5：同一记录原样重导 → 幂等（仍一篇，不新增候选）。
    def test_e5_reimport_is_idempotent(self):
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                task, base = self.new_task(f"e-e5-{entry}")
                self.seed(base)
                if entry == "living":
                    self.mark_researched(task)
                first = self.import_via(base, entry, kind="JOUR", journal="Synthetic Journal")
                again = self.import_via(base, entry, kind="JOUR", journal="Synthetic Journal")
                self.assertEqual(first["identity_summary"], again["identity_summary"], (first, again))
                self.assertEqual(len(self.articles(task)), 1)
                pending = self.rows(task, "SELECT COUNT(*) AS n FROM workflow_import_candidates "
                                          "WHERE status IN ('pending','undecided')")
                self.assertEqual(pending[0]["n"], 1, pending)

    # E6 的四条弱相似轴（D1-69 后半句）：每条都必须「激活 + 不产生待核」。
    # 判定函数本身由 ContentClassBoundaryTests 直接钉住；这里再用真实导入
    # 管道钉一遍，防止把某一轴过度收紧成待核（会让正常批量导入大量卡住）。
    def assert_weak_activation(self, task, body):
        self.summary_shape(body)
        self.assertEqual(body["identity_summary"]["awaiting_identity_review_count"], 0, body)
        self.assertEqual(body["identity_summary"]["confirmed_duplicate_count"], 0, body)
        self.assertEqual(body["identity_summary"]["activated_count"], 1, body)
        pending = self.rows(task, "SELECT kind FROM workflow_import_candidates "
                                  "WHERE status IN ('pending','undecided')")
        self.assertFalse([row for row in pending if row["kind"] == "identity_conflict"], pending)
        rows = self.articles(task)
        self.assertEqual(len(rows), 2, rows)
        self.assertTrue(all(row[1] is None for row in rows), rows)

    def test_e6_axis_year_differs_activates_without_review(self):
        task, base = self.new_task("e-e6-year")
        self.seed(base, kind="JOUR", journal="Synthetic Journal", year="2019")
        body = self.import_via(base, "csv", kind="JOUR", journal="Synthetic Journal",
                               year="2020")
        self.assert_weak_activation(task, body)
        # 同题同年同作者同年份不同 → 只落旧标题组提示，不阻断。
        self.assertGreaterEqual(body["title_review_pending"], 1, body)

    def test_e6_axis_author_differs_activates_without_review(self):
        task, base = self.new_task("e-e6-author")
        self.seed(base, kind="JOUR", journal="Synthetic Journal")
        body = self.import_via(base, "csv", kind="JOUR", journal="Synthetic Journal",
                               authors="Okafor, Ada")
        self.assert_weak_activation(task, body)
        self.assertGreaterEqual(body["title_review_pending"], 1, body)

    def test_e6_axis_single_side_doi_activates_without_review(self):
        task, base = self.new_task("e-e6-singledoi")
        self.seed(base, kind="JOUR", journal="Synthetic Journal")
        body = self.import_via(base, "csv", kind="JOUR", journal="Synthetic Journal",
                               doi="10.99999/irl.e6.single")
        self.assert_weak_activation(task, body)

    def test_e6_axis_shared_journal_level_identifier_activates_without_review(self):
        task, base = self.new_task("e-e6-journalid")
        self.seed(base, kind="JOUR", journal="Synthetic Journal",
                  doi="10.1002/(issn)1545-7249")
        body = self.import_via(base, "csv", kind="JOUR", journal="Synthetic Journal",
                               doi="10.1002/(issn)1545-7249",
                               title="A second synthetic report in the same journal")
        self.assert_weak_activation(task, body)

    # E7：A~B 相似、B~C 相似而 A≠C → 不传递吞并；确认 A=B 不动 C。
    def test_e7_no_transitive_swallow(self):
        task, base = self.new_task("e-e7-transitive")
        a = self.seed(base)  # A: THES / University Theses
        b = self.client.post(base + "/import", headers=self.auth,
                             files={"file": ("b.ris", ris("JOUR", TITLE, "Journal B"), "text/plain")})
        self.assertEqual(b.status_code, 200, b.text)
        self.assertEqual(b.json()["identity_summary"]["awaiting_identity_review_count"], 1, b.json())
        candidates = self.client.get(
            f"{base}/import-batches/{b.json()['batch_id']}/candidates?view=all",
            headers=self.auth).json()["candidates"]
        conflict = next(cand for cand in candidates if cand["kind"] == "identity_conflict")
        active_member = next(m for m in conflict["members"] if m["ref_type"] == "active")
        version = self.client.get(base + "/workflow-settings", headers=self.auth).json()["version"]
        decided = self.client.post(
            f"{base}/import-batches/{b.json()['batch_id']}/candidates/{conflict['id']}",
            headers=self.auth, json={"status": "duplicate",
                                     "expected_policy_version": version,
                                     "keeper_key": active_member["ref_id"]})
        self.assertEqual(decided.status_code, 200, decided.text)
        # 确认 A=B 后仍只有一篇 canonical（B 归到 A）
        rows = self.articles(task)
        self.assertEqual(len([row for row in rows if row[1] is None]), 1, rows)
        # C 与 A 同题同作者同年但载体不同 → 只能自成待核候选，不得被 A=B 吞并
        c = self.client.post(base + "/import", headers=self.auth,
                             files={"file": ("c.ris", ris("THES", TITLE, "University C"),
                                             "text/plain")})
        self.assertEqual(c.status_code, 200, c.text)
        self.assertEqual(c.json()["identity_summary"]["awaiting_identity_review_count"], 1, c.json())
        rows = self.articles(task)
        # B 是暂存行，确认 duplicate 只写目标指针、不新插文献行；C 也仍在待核。
        self.assertEqual(len(rows), 1, rows)
        self.assertIsNone(rows[0][1], rows)
        c_occ = self.rows(task, "SELECT disposition FROM workflow_import_occurrences "
                                "WHERE batch_id=?", (c.json()["batch_id"],))
        self.assertEqual([row["disposition"] for row in c_occ],
                         ["awaiting_identity_review"], c_occ)
        self.assertEqual(a["identity_summary"]["confirmed_duplicate_count"], 0, a)

    # E9：两个不同的有效 DOI → 绝不自动合并，也不进身份待核。
    def test_e9_distinct_dois_never_merge(self):
        for entry in ("ris", "csv", "zotero", "eric"):
            with self.subTest(entry=entry):
                task, base = self.new_task(f"e-e9-{entry}")
                self.seed(base, doi="10.99999/irl.e9.a")
                body = self.import_via(base, entry, kind="JOUR", journal="Synthetic Journal",
                                       doi="10.99999/irl.e9.b")
                self.assertEqual(body["identity_summary"]["confirmed_duplicate_count"], 0, body)
                self.assertEqual(body["identity_summary"]["awaiting_identity_review_count"], 0, body)
                # 两个不同有效 DOI 一律 active，不得落 confirmed_duplicate/staged
                occ = self.rows(task, "SELECT disposition FROM workflow_import_occurrences "
                                      "WHERE batch_id=?", (body["batch_id"],))
                self.assertEqual([row["disposition"] for row in occ], ["active"], occ)
                rows = self.articles(task)
                self.assertEqual(len(rows), 2, rows)
                self.assertTrue(all(row[1] is None for row in rows), rows)

    # E11：同批两文件 / 颠倒顺序 → 最终状态与顺序无关（RIS 与 CSV 各验一遍）。
    def test_e11_batch_and_reverse_order_agree(self):
        for entry in ("ris", "csv"):
            with self.subTest(entry=entry, order="reverse"):
                task, base = self.new_task(f"e-e11-rev-{entry}")
                self.import_via(base, entry, kind="JOUR", journal="Synthetic Journal")
                body = self.seed(base)
                self.assertEqual(body["identity_summary"]["awaiting_identity_review_count"], 1, body)
                self.assertEqual(len(self.articles(task)), 1)
            with self.subTest(entry=entry, order="batch"):
                task, base = self.new_task(f"e-e11-batch-{entry}")
                if entry == "ris":
                    files = [("files", ("t.ris", ris("THES", TITLE, "University Theses"),
                                        "text/plain")),
                             ("files", ("j.ris", ris("JOUR", TITLE, "Synthetic Journal"),
                                        "text/plain"))]
                else:
                    files = [("files", ("t.csv", (CSV_HEADER + csv_row(
                        "T1", TITLE, "Tanner, Mei", "2024", "University Theses", "THES")).encode(),
                        "text/csv")),
                             ("files", ("j.csv", (CSV_HEADER + csv_row(
                                 "D1", TITLE, "Tanner, Mei", "2024",
                                 "Synthetic Journal", "JOUR")).encode(), "text/csv"))]
                response = self.client.post(base + "/import-batch", headers=self.auth, files=files)
                self.assertEqual(response.status_code, 200, response.text)
                pending = self.rows(task, "SELECT kind FROM workflow_import_candidates "
                                          "WHERE status IN ('pending','undecided')")
                self.assertTrue(any(row["kind"] == "identity_conflict" for row in pending), pending)
                self.assertEqual(len(self.articles(task)), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
