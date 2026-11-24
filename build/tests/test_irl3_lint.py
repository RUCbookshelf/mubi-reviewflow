# -*- coding: utf-8 -*-
"""IRL-3 检索质检 M3 · 语法校验单元 + API 钉子（任务书 §3.3 / 设计 §7、§10）。

覆盖任务书点名的四类用例 × 四方言：

1. 明确括号错误 → ``unbalanced_parentheses`` + 精确 ``line,column``；
2. 混用字段（PubMed 里写 ``TS=``、WoS 里写 ``[tiab]``）→ ``mixed_dialect_syntax``；
3. 邻近无法等价 → ``proximity_not_equivalent``（目标方言无等价语法）；
4. 正常检索式 → 无 ``error``，``fatal=false``。

另有：``original_query`` 原样回传（含换行/前后空白）；未知方言 400
``dialect_invalid``；能力位 ``full_parse:false`` / ``parser_backend:"builtin"``
且各库如实公布检查项；草案仅在无致命错误时给出且带降级与人工复核点；
同一输入两次调用逐字节相同；零第三方依赖（断言模块顶层无外部 import）；
转译器派生警告按字段定位真实行列；全角括号 ``（）`` 按括号等效处理并
在能力位 ``limits`` 注明（D3-17）。
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

fixture = tempfile.TemporaryDirectory(prefix="rf_irl3_lint_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import search_query_lint as lint  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import app  # noqa: E402

# D3-19（规程 §3/§4）：测试只写各自的隔离临时目录，不写硬编码共享目录。
# 交付时若需收集请求/响应样例，显式设置 RF_IRL3_SAMPLES 指向目标目录。
BASE = os.environ.get("RF_IRL3_SAMPLES") or str(
    Path(fixture.name) / "samples")

#: 任务书点名的四类用例（每方言一组；``pubmed`` 的邻近用例需要目标方言）。
CASES: dict[str, dict[str, str]] = {
    "pubmed": {
        "balanced": '"screening"[tiab] AND (child*[tiab] OR adolescent[tiab])',
        "paren": '"screening"[tiab] AND (child[tiab]',
        "mixed": 'TS=(screening) AND child[tiab]',
        "proximity": '"digital health"[Title/Abstract:~3] AND privacy[Title/Abstract]',
    },
    "wos": {
        "balanced": 'TS=(screening) AND (PY=(2010-2020) OR PY=(2021))',
        "paren": 'TS=(screening AND (child',
        "mixed": '"cancer"[tiab] AND TS=(therapy)',
        "proximity": 'TS=(digital NEAR/3 health) AND TS=(privacy)',
    },
    "eric": {
        "balanced": 'title:(screening) AND publicationtype:(journal-article)',
        "paren": 'title:(screening AND (child',
        "mixed": '"cancer"[tiab] AND title:(therapy)',
        "proximity": 'title:(digital) AND title:(privacy)',
    },
    "ebscohost": {
        "balanced": 'TI screening AND (AB child OR AB adolescent)',
        "paren": 'TI screening AND (AB child',
        "mixed": '"cancer"[tiab] AND TI therapy',
        "proximity": 'TI (digital) AND AB (privacy)',
    },
}

_PUBMED_TARGET = {"pubmed": "wos", "wos": "pubmed", "eric": "pubmed",
                  "ebscohost": "pubmed"}


def _codes(result: dict) -> list[str]:
    return [issue["code"] for issue in result["issues"]]


class LintPureFunctionPins(unittest.TestCase):
    """不依赖 HTTP 的纯函数钉子（确定性、位置、原文保留）。"""

    def test_normal_query_has_no_errors_in_every_dialect(self):
        for dialect, cases in CASES.items():
            with self.subTest(dialect=dialect):
                result = lint.lint_query(cases["balanced"], dialect)
                self.assertFalse(result["fatal"], result["issues"])
                self.assertEqual(
                    [i for i in result["issues"] if i["severity"] == "error"], [])
                self.assertEqual(result["original_query"], cases["balanced"])

    def test_unbalanced_parentheses_reports_line_and_column(self):
        for dialect, cases in CASES.items():
            with self.subTest(dialect=dialect):
                result = lint.lint_query(cases["paren"], dialect)
                self.assertTrue(result["fatal"])
                issue = next(i for i in result["issues"]
                             if i["code"] == "unbalanced_parentheses")
                self.assertEqual(issue["severity"], "error")
                self.assertEqual(issue["line"], 1)
                # 缺的是右括号：报在未闭合的左括号位置（1 起列）
                self.assertEqual(
                    issue["column"], cases["paren"].index("(") + 1)
                self.assertTrue(issue["suggestion"])
                self.assertTrue(issue["manual_action"])
                self.assertEqual(issue["line_text"], cases["paren"])

    def test_mixed_dialect_is_flagged(self):
        for dialect, cases in CASES.items():
            with self.subTest(dialect=dialect):
                result = lint.lint_query(cases["mixed"], dialect)
                self.assertIn("mixed_dialect_syntax", _codes(result))
                self.assertTrue(result["fatal"])

    def test_proximity_is_not_equivalent_across_dialects(self):
        for dialect, cases in CASES.items():
            if dialect == "eric":
                # ERIC 不支持邻近算符：本用例退化为普通 lint（能力位如实公布）。
                self.assertNotIn("proximity", lint.DIALECT_CHECKS["eric"])
                continue
            with self.subTest(dialect=dialect):
                target = _PUBMED_TARGET[dialect]
                if target not in lint.TRANSLATE_TARGETS.get(dialect, ()):
                    continue  # 无自动转译组合：不是「邻近无法等价」的验收面
                result = lint.lint_query(cases["proximity"], dialect, target)
                self.assertIn("proximity_not_equivalent", _codes(result),
                              result["issues"])
                self.assertTrue(result["fatal"])

    def test_multiline_positions_and_original_preserved(self):
        query = 'a[tiab]\nAND (b[tiab]\nOR c[tiab]'
        result = lint.lint_query(query, "pubmed")
        self.assertEqual(result["original_query"], query)
        issue = next(i for i in result["issues"]
                     if i["code"] == "unbalanced_parentheses")
        # 未闭合的是第 2 行的 "("
        self.assertEqual((issue["line"], issue["column"]), (2, 5))
        self.assertEqual(issue["line_text"], "AND (b[tiab]")

    def test_whitespace_is_never_trimmed(self):
        query = "  a[tiab] AND b[tiab]  "
        result = lint.lint_query(query, "pubmed")
        self.assertEqual(result["original_query"], query)

    def test_same_input_same_output(self):
        query = CASES["pubmed"]["proximity"]
        first = lint.lint_query(query, "pubmed", "wos")
        second = lint.lint_query(query, "pubmed", "wos")
        self.assertEqual(json.dumps(first, sort_keys=True, ensure_ascii=False),
                         json.dumps(second, sort_keys=True, ensure_ascii=False))

    def test_unsupported_dialect_raises(self):
        with self.assertRaises(ValueError):
            lint.lint_query("x", "medline")
        with self.assertRaises(ValueError):
            lint.lint_query("x", "pubmed", "medline")

    # ---- 草案 -----------------------------------------------------------
    def test_draft_only_when_supported_and_error_free(self):
        ok = lint.lint_query(
            '"screening"[tiab] AND child*[tiab]', "pubmed", "wos")
        self.assertIsNotNone(ok["translated_draft"])
        self.assertEqual(ok["translated_draft"]["database"], "wos")
        self.assertIn("TS=(", ok["translated_draft"]["query_text"])
        self.assertIn("manual_review", ok["translated_draft"])
        self.assertIn("degraded", ok["translated_draft"])

        broken = lint.lint_query('a[tiab] AND (b[tiab]', "pubmed", "wos")
        self.assertTrue(broken["fatal"])
        self.assertIsNone(broken["translated_draft"])

    def test_draft_lists_degradation_points(self):
        result = lint.lint_query("cancer[mh] AND 2010:2020[dp]", "pubmed", "wos")
        self.assertFalse(result["fatal"], result["issues"])
        draft = result["translated_draft"]
        self.assertTrue(draft["degraded"])
        self.assertIn("mesh_unmapped_semantics", draft["manual_review"])
        self.assertTrue(any(issue["code"] == "mesh_unmapped_semantics"
                            for issue in result["issues"]))

    def test_translator_warnings_point_at_real_offsets(self):
        """转译器派生警告按字段位置定位，不再恒为 1:1（B 的 F4）。"""
        result = lint.lint_query("cancer[mh] AND 2010:2020[dp]", "pubmed", "wos")
        issue = next(i for i in result["issues"]
                     if i["code"] == "mesh_unmapped_semantics")
        self.assertEqual(issue["column"],
                         "cancer[mh] AND 2010:2020[dp]".index("[mh]") + 1)
        multi = lint.lint_query("x AND cancer[mh] AND y[mh]", "pubmed", "wos")
        mesh = [i for i in multi["issues"]
                if i["code"] == "mesh_unmapped_semantics"]
        self.assertTrue(mesh, multi["issues"])
        for warning in mesh:
            self.assertNotEqual((warning["line"], warning["column"]), (1, 1),
                                "派生警告必须指向真实字段位置")

    def test_fullwidth_parentheses_are_equivalent(self):
        """全角括号按括号等效处理（D3-17）：不配对时明确报错并指向真实位置。"""
        unbalanced = lint.lint_query("cancer AND （therapy OR side effects",
                                     "pubmed")
        self.assertTrue(unbalanced["fatal"], unbalanced["issues"])
        issue = next(i for i in unbalanced["issues"]
                     if i["code"] == "unbalanced_parentheses")
        self.assertEqual(issue["line"], 1)
        self.assertEqual(issue["column"],
                         "cancer AND （therapy OR side effects".index("（") + 1)
        # 全角括号成对时不应产生括号错误
        balanced = lint.lint_query("（cancer AND therapy）", "pubmed")
        self.assertFalse(any(i["code"] == "unbalanced_parentheses"
                             for i in balanced["issues"]), balanced["issues"])
        # 能力位注明全角括号等效
        entry = lint.capability_entry("pubmed")
        self.assertEqual(entry["limits"]["fullwidth_parentheses"], "equivalent")

    def test_unsupported_translation_pair_keeps_lint_only(self):
        result = lint.lint_query("TS=(x)", "wos", "eric")
        self.assertIsNone(result["translated_draft"])
        self.assertIn("translation_unsupported", _codes(result))

    def test_ebscohost_field_check_reports_unknown_prefix(self):
        result = lint.lint_query("PY 2020 AND ZZ wobble", "ebscohost")
        self.assertIn("field_unsupported", _codes(result))
        issue = next(i for i in result["issues"]
                     if i["code"] == "field_unsupported")
        self.assertEqual(issue["column"], 13)

    def test_no_third_party_imports(self):
        path = Path(lint.__file__)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        stdlib_ok = {"re", "typing", "__future__"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], stdlib_ok | {"coscreen"},
                                  f"意外依赖 {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module
                self.assertTrue(top == "coscreen" or top.startswith("coscreen.")
                                or top in stdlib_ok, f"意外依赖 {top}")
                if top.startswith("coscreen"):
                    # 只允许复用既有转译器（不引入任何新模块/三方包）。
                    self.assertTrue(
                        top == "coscreen" or top.startswith(
                            "coscreen.search_strategy"),
                        f"意外内部依赖 {top}")

    def test_capability_entry_declares_honest_checks(self):
        for dialect in lint.DIALECTS:
            entry = lint.capability_entry(dialect)
            self.assertEqual(entry["dialect"], dialect)
            self.assertFalse(entry["lint"]["full_parse"])
            self.assertTrue(entry["lint"]["checks"])
            self.assertTrue(entry["lint"]["contract_version"] >= 1)
        self.assertEqual(lint.capability_entry("pubmed")["translate_to"],
                         ["wos", "eric"])
        self.assertEqual(lint.capability_entry("wos")["translate_to"], [])


class LintApiPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.auth = _make_user("irl3lint-owner")
        cls.outsider, cls.outsider_auth = _make_user("irl3lint-outsider")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        response = self.client.post(
            "/api/tasks", json={"name": f"irl3-lint-{self._testMethodName}"},
            headers=self.auth)
        self.assertIn(response.status_code, (200, 201), response.text)
        self.task = response.json()["task_id"]
        self.base = f"/api/tasks/{self.task}/search-strategy/quality"

    def test_lint_endpoint_returns_positions(self):
        response = self.client.post(
            f"{self.base}/lint",
            json={"query": CASES["pubmed"]["paren"], "dialect": "pubmed"},
            headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("lint.pubmed.unbalanced.ok.json", body)
        self.assertTrue(body["fatal"])
        self.assertEqual(body["original_query"], CASES["pubmed"]["paren"])
        issue = body["issues"][0]
        for key in ("code", "severity", "line", "column", "line_text",
                    "suggestion", "manual_action"):
            self.assertIn(key, issue)
        self.assertEqual(body["capabilities"]["full_parse"], False)
        self.assertEqual(body["capabilities"]["parser_backend"], "builtin")

    def test_lint_draft_with_manual_review_points(self):
        response = self.client.post(
            f"{self.base}/lint",
            json={"query": '"screening"[tiab] AND child*[tiab]',
                  "dialect": "pubmed", "target_dialect": "wos"},
            headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("lint.pubmed.to_wos.ok.json", body)
        self.assertIsNotNone(body["translated_draft"])
        self.assertIn("truncation_check_required",
                      [issue["code"] for issue in body["issues"]])

    def test_unknown_dialect_is_400(self):
        response = self.client.post(
            f"{self.base}/lint", json={"query": "x", "dialect": "medline"},
            headers=self.auth)
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "dialect_invalid")
        self.assertEqual(detail["message_key"], "search_quality.dialect_invalid")
        _dump("lint.unknown_dialect.err.json", response.json())

    def test_empty_query_is_400(self):
        response = self.client.post(
            f"{self.base}/lint", json={"query": "   ", "dialect": "pubmed"},
            headers=self.auth)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "query_required")
        _dump("lint.empty_query.err.json", response.json())

    def test_capabilities_publish_lint_matrix(self):
        body = self.client.get(f"{self.base}/capabilities",
                               headers=self.auth).json()
        self.assertTrue(body["modules"]["m3_query_lint"])
        dialects = {entry["dialect"]: entry for entry in body["dialects"]}
        self.assertEqual(set(dialects), {"pubmed", "wos", "eric", "ebscohost"})
        for entry in dialects.values():
            self.assertFalse(entry["lint"]["full_parse"])
            self.assertTrue(entry["lint"]["checks"])
        self.assertEqual(dialects["pubmed"]["lint"]["checks"],
                         ["parentheses", "quotes", "boolean", "fields",
                          "proximity", "truncation", "unmapped"])
        self.assertEqual(dialects["pubmed"]["translate_to"], ["wos", "eric"])
        self.assertEqual(body["parser_backend"], "builtin")
        _dump("capabilities.m3.ok.json", body)

    def test_outsider_is_forbidden_with_inherited_envelope(self):
        response = self.client.post(
            f"{self.base}/lint", json={"query": "x[tiab]", "dialect": "pubmed"},
            headers=self.outsider_auth)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "task_forbidden")


def _make_user(prefix: str) -> tuple[dict, dict]:
    username = f"{prefix}@example.test"
    user = auth_mod.create_user(username, f"{prefix}-Pass-2026!")
    return user, {"Authorization": "Bearer " +
                  auth_mod.create_access_token(user["id"], user["username"])}


def _dump(name: str, payload: object) -> None:
    try:
        target = Path(BASE)
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8")
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
