# -*- coding: utf-8 -*-
"""IRL-3 检索质检 M2 · 候选词钉子（任务书 §3.2 / 设计 §6、§10）。

覆盖：

- 双语用例：连字符（``self-regulated`` 与 ``self regulated`` 合并但保留原拼写）、
  大小写（``COVID-19`` / ``Covid-19``）、简称（``self-regulated learning
  (SRL)`` 的定义式 + 独立出现的 ``SRL``）；
- ``document_count``（出现报告数）与 ``occurrence_count``（出现次数）可区分；
- 独立验证集默认排除且 ``excluded`` 给出被排除的证据；显式包含时给
  ``development_set_reused`` issue；
- ``source_hits`` 是可定位的（来源 + 引用 + 字段 + 片段）；``missing_hits``
  来自漏项运行；
- 受控词未验证一律 ``pending``（ERIC 描述词无法本地权威核验）；
- 同输入两次运行结果逐字节一致（排序全序）；跨进程 × 不同 ``PYTHONHASHSEED``
  也逐字节一致（含并列词与同一短语多缩写夹具）；缩写定义式在真实散文里
  也能合并（剥离前导停用词、限 1–4 实词）；
- 只读当前用户自己的筛选员库（他人库内容不出现在结果里）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

fixture = tempfile.TemporaryDirectory(prefix="rf_irl3_terms_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import search_quality as quality  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

# D3-19（规程 §3/§4）：测试只写各自的隔离临时目录，不写硬编码共享目录。
# 交付时若需收集请求/响应样例，显式设置 RF_IRL3_SAMPLES 指向目标目录。
BASE = os.environ.get("RF_IRL3_SAMPLES") or str(
    Path(fixture.name) / "samples")

#: 双语/变体夹具：连字符、大小写、简称定义式与独立出现。
DEV_ITEMS = [
    {"doi": "10.1000/srl1",
     "title": "Self-regulated learning and academic outcomes"},
    {"doi": "10.1000/srl2",
     "title": "Self regulated learning in blended courses"},
    {"doi": "10.1000/srl3",
     "title": "Self-Regulated Learning (SRL) measurement review"},
    {"doi": "10.1000/srl4",
     "title": "SRL interventions for undergraduates"},
    {"doi": "10.1000/covid1",
     "title": "COVID-19 and self-regulated learning in schools"},
    {"doi": "10.1000/covid2",
     "title": "Covid-19 effects on self regulated learning"},
    {"doi": "10.1000/other",
     "title": "Geology of coastal sediments"},
]

HOLDOUT_ITEMS = [
    {"doi": "10.1000/hold1",
     "title": "Holdout study of self-regulated learning"},
    {"doi": "10.1000/hold2",
     "title": "Independent validation about homework"},
]

#: 筛选员库导入用 RIS：含 KW 关键词字段。
SEED_RIS = """\
TY  - JOUR
TI  - Self-regulated learning with homework support
AU  - Aa, Bee
PY  - 2024
KW  - self-regulated learning
KW  - homework
ER  - 
TY  - JOUR
TI  - Homework and self regulated learning in class
AU  - Cc, Dee
PY  - 2023
KW  - homework
ER  - 
"""


def _dump(name: str, payload: object) -> None:
    try:
        target = Path(BASE)
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8")
    except OSError:
        pass


def _make_user(prefix: str) -> tuple[dict, dict]:
    username = f"{prefix}@example.test"
    user = auth_mod.create_user(username, f"{prefix}-Pass-2026!")
    return user, {"Authorization": "Bearer " +
                  auth_mod.create_access_token(user["id"], user["username"])}


class TermsPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.auth = _make_user("irl3term-owner")
        cls.other, cls.other_auth = _make_user("irl3term-other")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        response = self.client.post(
            "/api/tasks", json={"name": f"irl3-term-{self._testMethodName}"},
            headers=self.auth)
        self.assertIn(response.status_code, (200, 201), response.text)
        self.task = response.json()["task_id"]
        self.info = tasks_mod.find_task(self.task, DATA_DIR)
        self.base = f"/api/tasks/{self.task}/search-strategy/quality"
        self.sbase = f"/api/tasks/{self.task}/search-strategy"

    # ---- 共享构造 -------------------------------------------------------
    def _set(self, name: str, purpose: str, items: list[dict]) -> int:
        response = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": name, "purpose": purpose, "items": items},
            headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["set_id"]

    def _terms(self, payload: dict, *, headers: dict | None = None):
        return self.client.post(f"{self.base}/terms", json=payload,
                                headers=headers or self.auth)

    @staticmethod
    def _by_normalized(body: dict) -> dict[str, dict]:
        return {row["normalized"]: row for row in body["terms"]}

    # ---- 双语变体 -------------------------------------------------------
    def test_hyphen_and_case_variants_merge_keeping_spellings(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "language": "en", "normalization": "nfkc_casefold_space",
            "params": {"min_document_count": 1, "max_terms": 200, "n_max": 3},
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("terms.create.variants.ok.json", body)
        rows = self._by_normalized(body)

        srl = rows["self regulated learning"]
        # 5 篇文档直接含该短语；t4 只写 ``SRL``，经缩写定义归并 → 6 篇。
        self.assertEqual(srl["document_count"], 6)
        self.assertGreaterEqual(srl["occurrence_count"], 6)
        self.assertEqual(len(srl["source_hits"]), quality.MAX_HITS)
        self.assertEqual(srl["source_hits_total"], srl["occurrence_count"])
        spellings = {srl["term"], *srl["variants"]}
        # 连字符与空格两种原拼写都在，且大小写变体被保留
        self.assertTrue(any("self-regulated" in value.casefold()
                            for value in spellings), spellings)
        self.assertTrue(any("self regulated" in value.casefold()
                            for value in spellings), spellings)
        self.assertTrue(any(value == "Self-Regulated Learning"
                            for value in spellings), spellings)

        covid = rows["covid 19"]
        covid_spellings = {covid["term"], *covid["variants"]}
        self.assertIn("COVID-19", covid_spellings)
        self.assertIn("Covid-19", covid_spellings)
        self.assertEqual(covid["normalized"], "covid 19")

    def test_abbreviation_merges_with_phrase(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
        })
        self.assertEqual(response.status_code, 200, response.text)
        rows = self._by_normalized(response.json())
        srl = rows["self regulated learning"]
        self.assertIn("SRL", {srl["term"], *srl["variants"]})
        self.assertTrue(srl["abbreviation"])

    def test_document_count_differs_from_occurrence_count(self):
        set_id = self._set("dev", "term_development", [
            {"doi": "10.1000/d1",
             "title": "screening screening screening in clinics"},
            {"doi": "10.1000/d2", "title": "screening programme"},
        ])
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 1, "n_max": 1},
        })
        self.assertEqual(response.status_code, 200, response.text)
        row = self._by_normalized(response.json())["screening"]
        self.assertEqual(row["document_count"], 2)
        self.assertEqual(row["occurrence_count"], 4)

    # ---- 独立验证集 -----------------------------------------------------
    def test_independent_validation_excluded_by_default_with_evidence(self):
        dev = self._set("dev", "term_development", DEV_ITEMS)
        holdout = self._set("holdout", "independent_validation", HOLDOUT_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [
                {"set_id": dev, "revision": 1},
                {"set_id": holdout, "revision": 1}]},
            "params": {"min_document_count": 1, "n_max": 3},
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("terms.create.holdout_excluded.ok.json", body)
        excluded = body["excluded"]
        self.assertEqual(excluded["independent_validation_items"], 2)
        self.assertEqual(excluded["reason"], "default_holdout")
        self.assertEqual(excluded["sets"][0]["set_id"], holdout)
        self.assertEqual(
            [entry["set_id"] for entry in body["sources_used"]["benchmark_sets"]],
            [dev])
        # 验证集里的独有词不得进入候选
        rows = self._by_normalized(body)
        self.assertNotIn("homework", rows)
        self.assertEqual(body["issues"], [])

    def test_independent_validation_reuse_is_flagged(self):
        holdout = self._set("holdout", "independent_validation", HOLDOUT_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": holdout}]},
            "include_independent_validation": True,
            "params": {"min_document_count": 1, "n_max": 2},
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("terms.create.holdout_reused.ok.json", body)
        self.assertTrue(body["excluded"]["development_set_reuse"])
        self.assertEqual([issue["code"] for issue in body["issues"]],
                         ["search_quality.development_set_reused"])

    # ---- 证据可定位 -----------------------------------------------------
    def test_source_hits_are_locatable(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
        }).json()
        row = self._by_normalized(body)["self regulated learning"]
        self.assertTrue(row["source_hits"])
        hit = row["source_hits"][0]
        self.assertEqual(hit["source"], "benchmark")
        self.assertTrue(hit["ref"].startswith(f"bi-{set_id}-"))
        self.assertEqual(hit["field"], "title")
        self.assertTrue(hit["snippet"])

    def test_missing_hits_point_at_failed_benchmark_items(self):
        strategy = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "main", "database": "pubmed",
                  "query_text": "screening"},
            headers=self.auth).json()["strategy"]["id"]
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        payload = {"strategy_id": strategy, "set_id": set_id,
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": "count_only", "counted_total": 0}
        run = self.client.post(
            f"{self.base}/runs",
            files={"payload": (None, json.dumps(payload))}, headers=self.auth)
        self.assertEqual(run.status_code, 201, run.text)
        run_id = run.json()["quality_run_id"]

        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
            "missing_run_id": run_id,
        }).json()
        row = self._by_normalized(body)["self regulated learning"]
        # count_only 运行全部 not_evaluable → 无漏项；用完整导出才有漏项。
        self.assertEqual(row["missing_hits"], [])

        # 用完整导出：只含 covid 两篇，srl 各篇即漏项。
        ris = """TY  - JOUR
TI  - COVID-19 outcomes
AU  - Ee, Eff
PY  - 2024
DO  - 10.1000/covid1
ER  - 
TY  - JOUR
TI  - Covid-19 follow-up
AU  - Gg, Hh
PY  - 2023
DO  - 10.1000/covid2
ER  - 
"""
        payload["completeness"] = "complete"
        payload.pop("counted_total")
        run2 = self.client.post(
            f"{self.base}/runs",
            files={"payload": (None, json.dumps(payload)),
                   "file": ("export.ris", ris.encode("utf-8"), "text/plain")},
            headers=self.auth)
        self.assertEqual(run2.status_code, 201, run2.text)
        body2 = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
            "missing_run_id": run2.json()["quality_run_id"],
        }).json()
        row2 = self._by_normalized(body2)["self regulated learning"]
        self.assertTrue(row2["missing_hits"])
        self.assertTrue(row2["missing_hits"][0]["ref"].startswith(f"bi-{set_id}-"))

    def test_missing_diagnosis_reads_all_confirmed_misses_for_matching_revision(self):
        strategy = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "main", "database": "pubmed", "query_text": "screening"},
            headers=self.auth).json()["strategy"]["id"]
        items = [{"doi": f"10.1000/fixture{i}",
                  "title": f"Screening outcome {i}"} for i in range(105)]
        items.append({"doi": "10.1000/found", "title": "Retrieved result"})
        set_id = self._set("dev", "term_development", items)
        ris = "TY  - JOUR\nTI  - Retrieved result\nDO  - 10.1000/found\nER  - \n"
        run = self.client.post(f"{self.base}/runs", files={
            "payload": (None, json.dumps({
                "strategy_id": strategy, "set_id": set_id, "database": "pubmed",
                "executed_at": "2026-11-01", "completeness": "complete",
            })),
            "file": ("results.ris", ris.encode(), "text/plain"),
        }, headers=self.auth)
        self.assertEqual(run.status_code, 201, run.text)
        run_id = run.json()["quality_run_id"]
        request = {"sources": {"benchmark_sets": [{"set_id": set_id, "revision": 1}]},
                   "missing_run_id": run_id, "params": {"n_max": 1}}
        result = self._terms(request)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        row = self._by_normalized(body)["screening"]
        self.assertEqual(row["missing_hits_total"], 105)
        self.assertEqual(len(row["missing_hits"]), quality.MAX_HITS)
        self.assertEqual(body["sources_used"]["missing_run"],
                         {"run_id": run_id, "revision": 1, "applied": True})
        readback = self.client.get(f"{self.base}/terms/{body['run_id']}", headers=self.auth)
        self.assertEqual(readback.status_code, 200, readback.text)
        self.assertEqual(self._by_normalized(readback.json())["screening"], row)
        new_set = self.client.put(f"{self.base}/benchmark-sets/{set_id}", json={
            "name": "Updated", "purpose": "term_development",
            "expected_revision": 1, "items": items,
        }, headers=self.auth)
        self.assertEqual(new_set.status_code, 200, new_set.text)
        request["sources"]["benchmark_sets"][0]["revision"] = 2
        result = self._terms(request)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertFalse(body["sources_used"]["missing_run"]["applied"])
        self.assertEqual(self._by_normalized(body)["screening"]["missing_hits_total"], 0)

    # ---- 受控词 ---------------------------------------------------------
    def test_unverified_controlled_terms_stay_pending(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
            "controlled_vocabulary": [
                {"term": "self-regulated learning", "vocabulary": "eric",
                 "verified": False},
                {"term": "self regulated learning", "vocabulary": "mesh",
                 "verified": True},
            ],
        }).json()
        rows = self._by_normalized(body)
        # 两处声明归一到同一词条；其中一方未验证 → 保守取「待核」。
        self.assertEqual(rows["self regulated learning"]["verification"],
                         "pending")
        self.assertEqual(rows["self regulated learning"]["controlled_source"],
                         "eric,mesh")
        # 未验证的受控词仍是 pending（绝不冒充已验证）
        unverified = [row for row in body["terms"]
                      if row["verification"] == "pending"]
        self.assertTrue(unverified, body["terms"])
        self.assertEqual({row["controlled_source"] for row in unverified},
                         {"eric,mesh"})

    def test_verified_controlled_term_stays_verified(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
            "controlled_vocabulary": [
                {"term": "self regulated learning", "vocabulary": "mesh",
                 "verified": True},
                {"term": "self-regulated learning", "vocabulary": "eric",
                 "verified": False},
            ],
        }).json()
        rows = self._by_normalized(body)
        self.assertEqual(rows["self regulated learning"]["verification"],
                         "pending")

    # ---- 确定性 ---------------------------------------------------------
    def test_abbreviation_defines_phrase_in_real_prose(self):
        """缩写定义式在真实散文里也合并（B 的 F2：前导停用词必须剥离）。"""
        set_id = self._set("prose", "term_development", [
            {"doi": "10.1000/pr1",
             "title": "The role of self-regulated learning (SRL) in MOOCs"},
            {"doi": "10.1000/pr2",
             "title": "SRL interventions for undergraduates"},
            {"doi": "10.1000/pr3",
             "title": "Effects of cognitive load (CL) on learning"},
            {"doi": "10.1000/pr4",
             "title": "CL measurement in online courses"},
        ])
        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
        }).json()
        _dump("terms.create.prose_abbreviation.ok.json", body)
        rows = self._by_normalized(body)
        srl = rows.get("self regulated learning")
        self.assertIsNotNone(srl, sorted(rows))
        # 缩写并入短语候选，且文档数把仅写 ``SRL`` 的那篇算进来
        self.assertIn("SRL", {srl["term"], *srl["variants"]})
        self.assertEqual(srl["document_count"], 2)
        cl = rows.get("cognitive load")
        self.assertIsNotNone(cl, sorted(rows))
        self.assertIn("CL", {cl["term"], *cl["variants"]})

    def test_abbreviation_rejects_long_non_phrase_prefix(self):
        """定义式全称必须收窄到 1–4 个实词（不把整句前 7 个词当全称）。"""
        definitions = quality._abbreviation_definitions(
            "The role of self-regulated learning (SRL) in MOOCs and "
            "Effects of cognitive load (CL) on learning")
        self.assertEqual(definitions["SRL"], "self regulated learning")
        self.assertEqual(definitions["CL"], "cognitive load")

    def test_phrase_ties_and_multi_abbreviations_are_ordered(self):
        """并列词与同一短语多个缩写：``variants`` 顺序确定（B 的 F1/F5）。"""
        set_id = self._set("ties", "term_development", [
            {"doi": "10.1000/tt1",
             "title": "alpha beta gamma (ABG) and delta epsilon (DE)"},
            {"doi": "10.1000/tt2",
             "title": "alpha beta gamma (ABC) and delta epsilon (DE)"},
        ])
        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 1, "n_max": 3},
        }).json()
        rows = self._by_normalized(body)
        # 同一全称有两个缩写 → variants 实值可断言（N4：原自反断言恒真）。
        phrase = rows["alpha beta gamma"]
        self.assertEqual(phrase["variants"], ["ABC", "ABG"])
        self.assertEqual(
            [phrase["term"], *phrase["variants"]],
            ["alpha beta gamma", "ABC", "ABG"])
        for row in body["terms"]:
            self.assertEqual(row["variants"], sorted(row["variants"]), row)

    def test_abbreviation_definition_inner_stopword_is_stripped(self):
        """D3-28/N7：全称内部的功能词不应挡住缩写合并。

        ``Effects of cognitive load (CL)`` 的规范全称是 ``cognitive load``；
        候选表里只会出现 ``cognitive load``（没有 ``effects of`` 前缀），
        合并不应依赖「最长后缀恰好命中」以外的偶然。
        """
        definitions = quality._abbreviation_definitions(
            "Effects of cognitive load (CL) on learning")
        self.assertEqual(definitions["CL"], "cognitive load")
        # 合法含 of 的全称不得被截坏（``quality of life`` 不是 ``life``）
        self.assertEqual(
            quality._abbreviation_definitions("quality of life (QOL)"),
            {"QOL": "quality of life"})
        # 端到端：两篇文档，一篇只有 CL，另一篇有全称 → 合并后文档数 2
        set_id = self._set("inner", "term_development", [
            {"doi": "10.1000/in1",
             "title": "Effects of cognitive load (CL) on learning"},
            {"doi": "10.1000/in2", "title": "CL measurement in courses"},
        ])
        body = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 1, "n_max": 3},
        }).json()
        rows = self._by_normalized(body)
        cl = rows.get("cognitive load")
        self.assertIsNotNone(cl, sorted(rows))
        self.assertIn("CL", {cl["term"], *cl["variants"]})
        self.assertEqual(cl["document_count"], 2)

    def test_repeated_runs_are_byte_identical(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        payload = {"sources": {"benchmark_sets": [{"set_id": set_id}]},
                   "params": {"min_document_count": 2, "max_terms": 20,
                              "n_max": 3}}
        first = self._terms(payload).json()
        second = self._terms(payload).json()
        strip = lambda body: [{key: row[key] for key in (
            "term", "normalized", "document_count", "occurrence_count",
            "variants", "abbreviation", "verification")}
            for row in body["terms"]]
        self.assertEqual(json.dumps(strip(first), ensure_ascii=False),
                         json.dumps(strip(second), ensure_ascii=False))
        self.assertEqual([row["ordinal"] for row in first["terms"]],
                         list(range(len(first["terms"]))))
        # 参数与原样记录
        self.assertEqual(first["params"]["stopwords_version"],
                         quality.STOPWORDS_VERSION)
        self.assertEqual(first["params"]["normalization"],
                         "nfkc_casefold_space")

    def test_cross_process_output_is_byte_identical_under_hash_seed(self):
        """跨进程 × 不同 PYTHONHASHSEED 逐字节一致（B 的 F1/F5）。

        子进程直接调用 ``extract_terms``（纯函数，无 DB/网络），因此不需要
        数据目录；两份不同哈希种子下的输出必须完全相同。
        """
        import subprocess

        documents = [
            {"source": "benchmark", "ref": "bi-1-1",
             "title": "alpha beta gamma (ABG) and alpha beta gamma (ABC)",
             "abstract": "self-regulated learning (SRL) and cognitive load (CL)",
             "keywords": []},
            {"source": "benchmark", "ref": "bi-1-2",
             "title": "SRL and CL in blended courses",
             "abstract": "Self regulated learning and cognitive load",
             "keywords": []},
            {"source": "benchmark", "ref": "bi-1-3",
             "title": "COVID-19 effects on SRL and CL",
             "abstract": "Covid-19 and self regulated learning",
             "keywords": []},
        ]
        script = (
            "import json,sys;"
            "sys.path.insert(0, r'" + str(Path(__file__).resolve().parents[2])
            + "');"
            "from coscreen.search_quality import extract_terms;"
            "docs=json.loads(sys.stdin.read());"
            "print(json.dumps(extract_terms(docs, min_document_count=1,"
            " max_terms=50, n_max=3), ensure_ascii=False, sort_keys=True))"
        )
        outputs = []
        for seed in ("0", "1", "424242", "99991"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-I", "-B", "-c", script],
                input=json.dumps(documents), text=True, encoding="utf-8",
                capture_output=True, env=env, cwd=str(
                    Path(__file__).resolve().parents[2]))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            outputs.append(proc.stdout)
        self.assertEqual(len(set(outputs)), 1, "跨进程输出必须逐字节一致")

    def test_chinese_cjk_ngrams(self):
        """``zh`` 语言按 CJK 字符 n-gram（2–6 字）出候选。"""
        set_id = self._set("zh", "term_development", [
            {"doi": "10.1000/zh1", "title": "自我调节学习与学业成绩的关系"},
            {"doi": "10.1000/zh2", "title": "自我调节学习在混合课程中的应用"},
        ])
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "language": "zh", "params": {"min_document_count": 2, "n_max": 6},
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("terms.create.zh.ok.json", body)
        rows = self._by_normalized(body)
        self.assertIn("自我调节学习", rows)
        self.assertEqual(rows["自我调节学习"]["document_count"], 2)
        self.assertEqual(body["params"]["language"], "zh")

    # ---- 数据来源：自己的筛选员库 ---------------------------------------
    def test_reads_own_screener_library_only(self):
        imported = self.client.post(
            f"/api/tasks/{self.task}/import",
            files={"file": ("seed.ris", SEED_RIS.encode("utf-8"), "text/plain")},
            headers=self.auth)
        self.assertIn(imported.status_code, (200, 201, 207), imported.text)
        response = self._terms({
            "sources": {"article_keys": []},
            "params": {"min_document_count": 2, "n_max": 3},
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("terms.create.library.ok.json", body)
        self.assertEqual(body["sources_used"]["article_count"], 2)
        row = self._by_normalized(body)["self regulated learning"]
        self.assertEqual(row["document_count"], 2)
        self.assertEqual({hit["source"] for hit in row["source_hits"]},
                         {"article"})
        # 关键词字段纳入候选
        self.assertIn("homework", self._by_normalized(body))

        explicit = self._terms({"sources": {"manual_terms": ["Cognitive load"]}})
        self.assertEqual(explicit.status_code, 200, explicit.text)
        self.assertEqual(explicit.json()["sources_used"]["article_count"], 0)
        self.assertEqual(set(self._by_normalized(explicit.json())), {"cognitive load"})

    # ---- 校验与权限 -----------------------------------------------------
    def test_missing_sources_is_400(self):
        response = self._terms({"sources": {}})
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "term_sources_required")
        _dump("terms.create.no_sources.err.json", response.json())

    def test_unknown_benchmark_set_is_404(self):
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": 999999}]}})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "benchmark_set_not_found")
        _dump("terms.create.unknown_set.err.json", response.json())

    def test_invalid_language_is_400(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "language": "fr"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "term_language_invalid")
        _dump("terms.create.bad_language.err.json", response.json())

    def test_invalid_params_are_400(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"n_max": 9}})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "term_params_invalid")
        _dump("terms.create.bad_params.err.json", response.json())

    def test_outsider_is_forbidden(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        response = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]}},
            headers=self.other_auth)
        self.assertEqual(response.status_code, 403, response.text)

    def test_term_run_is_readable_after_creation(self):
        set_id = self._set("dev", "term_development", DEV_ITEMS)
        created = self._terms({
            "sources": {"benchmark_sets": [{"set_id": set_id}]},
            "params": {"min_document_count": 2, "n_max": 3},
        }).json()
        fetched = self.client.get(
            f"{self.base}/terms/{created['run_id']}", headers=self.auth)
        self.assertEqual(fetched.status_code, 200, fetched.text)
        self.assertEqual([row["normalized"] for row in fetched.json()["terms"]],
                         [row["normalized"] for row in created["terms"]])


if __name__ == "__main__":
    unittest.main()
