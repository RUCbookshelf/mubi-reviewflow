# -*- coding: utf-8 -*-
"""IRL-3 检索质检 · 能力位契约/错误信封/分页/旧库兼容钉子（设计 §10 第 3.5 行）。

覆盖：

- ``GET capabilities`` 形状与版本（contract_version/actions/modules/dialects/
  limits，M1–M4 全部可用；同行能力按参与者数如实给出）；
- 错误信封统一为 ``{error_code, message_key, params}`` 且 ``message_key``
  以 ``search_quality.`` 为前缀；
- 分页 ``limit`` 边界与越界 422；
- 旧库（v1，质检表不存在）读端点返回空列表 + ``store_schema``，不 500、
  不建库、不写盘；
- 能力位公布 ``store_schema``（前端据此判断库未升级）；
- 既有旧库首次升级前留可验证 ``.bak``（D3-18），新建库不留备份；
- M2/M3/M4 路由已注册（T3-B）；
- OpenAPI 可从实际 app 导出且包含新路径。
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

fixture = tempfile.TemporaryDirectory(prefix="rf_irl3_cap_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import search_strategy as core  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

# D3-19（规程 §3/§4）：测试只写各自的隔离临时目录，不写硬编码共享目录。
# 交付时若需收集请求/响应样例，显式设置 RF_IRL3_SAMPLES 指向目标目录。
BASE = os.environ.get("RF_IRL3_SAMPLES") or str(
    Path(fixture.name) / "samples")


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


def _assert_envelope(test: unittest.TestCase, response, code: str) -> dict:
    detail = response.json()["detail"]
    test.assertIsInstance(detail, dict)
    test.assertEqual(detail["error_code"], code)
    test.assertEqual(detail["message_key"], f"search_quality.{code}")
    test.assertIn("params", detail)
    return detail


class CapabilitiesContractPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.auth = _make_user("irl3cap-owner")
        cls.member, cls.member_auth = _make_user("irl3cap-member")
        cls.outsider, cls.outsider_auth = _make_user("irl3cap-outsider")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        response = self.client.post(
            "/api/tasks", json={"name": f"irl3-cap-{self._testMethodName}"},
            headers=self.auth)
        self.assertIn(response.status_code, (200, 201), response.text)
        self.task = response.json()["task_id"]
        self.info = tasks_mod.find_task(self.task, DATA_DIR)
        self.task_dir = Path(self.info.dir)
        self.base = f"/api/tasks/{self.task}/search-strategy/quality"
        self.sbase = f"/api/tasks/{self.task}/search-strategy"

    # ---- capabilities ---------------------------------------------------
    def test_capabilities_shape_and_version(self):
        response = self.client.get(f"{self.base}/capabilities",
                                   headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("capabilities.ok.json", body)
        self.assertEqual(body["contract_version"], 1)
        self.assertTrue(body["actions"]["read"])
        self.assertTrue(body["actions"]["write"])
        self.assertFalse(body["actions"]["peer_review"])
        # M1–M4 全部可用（T3-B 起不再把 M2–M4 标成 false）
        self.assertTrue(body["modules"]["m1_benchmark_runs"])
        self.assertTrue(body["modules"]["m2_term_candidates"])
        self.assertTrue(body["modules"]["m3_query_lint"])
        self.assertTrue(body["modules"]["m4_press_review"])
        self.assertEqual(body["parser_backend"], "builtin")
        # 库 schema 版本随能力位公布（前端据此判断「库未升级」）
        self.assertEqual(body["store_schema"], core.SCHEMA_VERSION)
        self.assertEqual(
            {entry["dialect"] for entry in body["dialects"]},
            {"pubmed", "wos", "eric", "ebscohost"})
        for entry in body["dialects"]:
            self.assertFalse(entry["lint"]["full_parse"])
            # 各方言如实公布实际支持的检查（不再是空表冒充能力）
            self.assertTrue(entry["lint"]["checks"])
        self.assertEqual(body["limits"]["benchmark_items"], 1000)
        self.assertEqual(body["limits"]["terms"], 200)
        self.assertEqual(body["limits"]["run_items_page"], 100)
        self.assertEqual(body["limits"]["press_dimensions"], 6)
        self.assertIn(".ris", body["upload"]["extensions"])
        self.assertEqual(body["upload"]["max_files"], 1)

    def test_capabilities_write_false_for_member(self):
        invite = self.client.post(
            f"/api/tasks/{self.task}/collaboration/invite",
            json={"username": self.member["username"], "role": "coder"},
            headers=self.auth)
        self.assertEqual(invite.status_code, 201, invite.text)
        body = self.client.get(f"{self.base}/capabilities",
                               headers=self.member_auth).json()
        self.assertFalse(body["actions"]["write"])
        # 有另一个参与者的任务：同行复核可用（成员视角）
        self.assertTrue(body["actions"]["peer_review"])

    # ---- 错误信封 -------------------------------------------------------
    def test_unknown_benchmark_set_is_structured_404(self):
        response = self.client.get(f"{self.base}/benchmark-sets/999999",
                                   headers=self.auth)
        self.assertEqual(response.status_code, 404, response.text)
        _dump("benchmark_sets.get.not_found.err.json", response.json())
        _assert_envelope(self, response, "benchmark_set_not_found")

    def test_unknown_run_is_structured_404(self):
        response = self.client.get(f"{self.base}/runs/424242",
                                   headers=self.auth)
        self.assertEqual(response.status_code, 404, response.text)
        _assert_envelope(self, response, "quality_run_not_found")

    def test_invalid_purpose_is_400(self):
        response = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "x", "purpose": "not_a_purpose",
                  "items": [{"doi": "10.1000/x", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(response.status_code, 400, response.text)
        _dump("benchmark_sets.create.bad_purpose.err.json", response.json())
        _assert_envelope(self, response, "purpose_invalid")

    def test_items_over_cap_are_rejected(self):
        items = [{"doi": f"10.1000/{i}", "title": f"t{i}"} for i in range(1001)]
        response = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "big", "purpose": "term_development", "items": items},
            headers=self.auth)
        self.assertEqual(response.status_code, 400, response.text)
        _dump("benchmark_sets.create.too_many.err.json", response.json())
        _assert_envelope(self, response, "benchmark_items_too_many")

    def test_outsider_write_is_403_with_inherited_envelope(self):
        """非参与者的 403 由 main.py 中间件先拦，沿用 ``search_strategy.`` 前缀。

        这是设计 §1.2 的既有口径（中间件对 ``/search-strategy/`` 路径的 403
        统一为结构化信封），新路由天然继承；路由层自己的写权限仍用
        ``search_quality.write_forbidden``（见基准回测套件的成员写用例）。
        """
        response = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "x", "purpose": "term_development",
                  "items": [{"doi": "10.1000/x", "title": "t"}]},
            headers=self.outsider_auth)
        self.assertEqual(response.status_code, 403, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "task_forbidden")
        self.assertEqual(detail["message_key"], "search_strategy.task_forbidden")
        _dump("benchmark_sets.create.outsider_forbidden.err.json",
              response.json())

    # ---- 分页 -----------------------------------------------------------
    def test_cursor_pagination_walks_benchmark_sets(self):
        for index in range(3):
            created = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": f"set-{index}", "purpose": "term_development",
                      "items": [{"doi": f"10.1000/s{index}", "title": "t"}]},
                headers=self.auth)
            self.assertEqual(created.status_code, 201, created.text)
        page1 = self.client.get(f"{self.base}/benchmark-sets?limit=2",
                               headers=self.auth).json()
        self.assertEqual(len(page1["items"]), 2)
        self.assertIsNotNone(page1["next_cursor"])
        page2 = self.client.get(
            f"{self.base}/benchmark-sets?limit=2&cursor={page1['next_cursor']}",
            headers=self.auth).json()
        self.assertEqual(len(page2["items"]), 1)
        self.assertIsNone(page2["next_cursor"])
        ids = {row["set_id"] for row in page1["items"] + page2["items"]}
        self.assertEqual(len(ids), 3)

    def test_limit_bounds_are_422(self):
        for limit in ("0", "101"):
            response = self.client.get(
                f"{self.base}/benchmark-sets?limit={limit}", headers=self.auth)
            self.assertEqual(response.status_code, 422, response.text)

    def test_malformed_cursor_is_rejected(self):
        """畸形游标：运行存在时 409 stale_cursor；运行不存在时 404（先鉴运行）。"""
        strategy = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "m", "database": "pubmed", "query_text": "x[tiab]"},
            headers=self.auth).json()["strategy"]["id"]
        created_set = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "s", "purpose": "term_development",
                  "items": [{"doi": "10.1000/c", "title": "t"}]},
            headers=self.auth).json()
        payload = {"strategy_id": strategy, "set_id": created_set["set_id"],
                   "database": "pubmed", "executed_at": "2026-11-01",
                   "completeness": "count_only", "counted_total": 5}
        run_id = self.client.post(
            f"{self.base}/runs",
            files={"payload": (None, json.dumps(payload))},
            headers=self.auth).json()["quality_run_id"]
        malformed = self.client.get(
            f"{self.base}/runs/{run_id}/items?cursor=%%%notbase64",
            headers=self.auth)
        self.assertEqual(malformed.status_code, 409, malformed.text)
        self.assertEqual(malformed.json()["detail"]["error_code"],
                         "stale_cursor")
        # 运行不存在 → 404（先鉴运行，再解游标）
        missing = self.client.get(
            f"{self.base}/runs/424242/items?cursor=%%%notbase64",
            headers=self.auth)
        self.assertEqual(missing.status_code, 404, missing.text)

    # ---- 旧库兼容（v1 无质检表）-----------------------------------------
    def test_legacy_v1_store_returns_empty_and_store_schema(self):
        """模拟旧版库：只有策略表 + marker=1，无任何质检表。"""
        legacy = self.task_dir / core.DB_FILENAME
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.executescript(
                "CREATE TABLE search_strategies (id INTEGER PRIMARY KEY"
                " AUTOINCREMENT, title TEXT NOT NULL, database TEXT NOT NULL,"
                " query_text TEXT NOT NULL);"
                "CREATE TABLE search_strategy_meta (key TEXT PRIMARY KEY,"
                " value TEXT NOT NULL);"
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', '1');")
            conn.commit()
        before = (legacy.stat().st_size, legacy.stat().st_mtime_ns)

        sets = self.client.get(f"{self.base}/benchmark-sets", headers=self.auth)
        self.assertEqual(sets.status_code, 200, sets.text)
        _dump("benchmark_sets.list.legacy_store.ok.json", sets.json())
        self.assertEqual(sets.json()["items"], [])
        self.assertEqual(sets.json()["store_schema"], 1)

        runs = self.client.get(f"{self.base}/runs", headers=self.auth)
        self.assertEqual(runs.status_code, 200, runs.text)
        self.assertEqual(runs.json()["items"], [])
        self.assertEqual(runs.json()["store_schema"], 1)

        missing = self.client.get(f"{self.base}/runs/1", headers=self.auth)
        self.assertEqual(missing.status_code, 404, missing.text)

        # 只读路径绝不升级库/建表
        after = (legacy.stat().st_size, legacy.stat().st_mtime_ns)
        self.assertEqual(before, after, "读端点不得改写旧库")
        with closing(sqlite3.connect(str(legacy))) as conn:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("search_quality_benchmark_sets", tables)

    # ---- D3-18：升级前留可验证备份 --------------------------------------
    def test_first_upgrade_leaves_verifiable_backup(self):
        """既有旧库 1→新版本首次升级前留 ``.bak-v<旧版本>`` 并双向校验 SHA-256（D3-18）。"""
        import hashlib

        legacy = self.task_dir / core.DB_FILENAME
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.executescript(
                "CREATE TABLE search_strategies (id INTEGER PRIMARY KEY"
                " AUTOINCREMENT, title TEXT NOT NULL, database TEXT NOT NULL,"
                " query_text TEXT NOT NULL);"
                "CREATE TABLE search_strategy_meta (key TEXT PRIMARY KEY,"
                " value TEXT NOT NULL);"
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', '1');")
            conn.commit()
        source_sha = hashlib.sha256(legacy.read_bytes()).hexdigest()
        created = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-upgrade", "purpose": "term_development",
                  "items": [{"doi": "10.1000/up", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(created.status_code, 201, created.text)
        backup = legacy.with_name(legacy.name + ".bak-v1")
        self.assertTrue(backup.is_file(), "首次升级前必须留备份")
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),
                         source_sha, "备份必须与升级前源文件逐字节一致")
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.row_factory = sqlite3.Row
            path = core._meta_get(conn, core._SCHEMA_BACKUP_PATH_KEY)
            sha = core._meta_get(conn, core._SCHEMA_BACKUP_SHA_KEY)
        self.assertEqual(path, backup.name)
        self.assertEqual(sha, source_sha)

    def test_fresh_library_gets_no_backup_file(self):
        """本进程新建的库没有旧版本，不应产生多余 ``.bak``（D3-18 的范围）。"""
        created = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "fresh", "purpose": "term_development",
                  "items": [{"doi": "10.1000/f", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(sorted(self.task_dir.glob("*.bak*")), [])

    # ---- T3-B：M2/M3/M4 路由已注册（不再视为范围外） --------------------
    def test_m2_m3_m4_routes_are_registered(self):
        """POST /terms、POST /lint 与 /press-reviews 均可用（方法级 405 反向证明已注册）。"""
        lint_response = self.client.post(
            f"{self.base}/lint", json={"query": "x[tiab]", "dialect": "pubmed"},
            headers=self.auth)
        self.assertEqual(lint_response.status_code, 200, lint_response.text)
        # GET 未定义的写路由 → 405（已注册该路径，只是方法不符）
        get_lint = self.client.get(f"{self.base}/lint", headers=self.auth)
        self.assertEqual(get_lint.status_code, 405, get_lint.text)
        get_terms = self.client.get(f"{self.base}/terms", headers=self.auth)
        self.assertEqual(get_terms.status_code, 405, get_terms.text)
        press = self.client.get(f"{self.base}/press-reviews", headers=self.auth)
        self.assertEqual(press.status_code, 200, press.text)
        self.assertEqual(press.json()["items"], [])

    # ---- OpenAPI ---------------------------------------------------------
    def test_openapi_contains_quality_paths(self):
        schema = app.openapi()
        paths = schema["paths"]
        expected = [
            "/api/tasks/{task_id}/search-strategy/quality/capabilities",
            "/api/tasks/{task_id}/search-strategy/quality/benchmark-sets",
            "/api/tasks/{task_id}/search-strategy/quality/runs",
            "/api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}"
            "/items",
            "/api/tasks/{task_id}/search-strategy/quality/runs/{quality_run_id}"
            "/export",
            "/api/tasks/{task_id}/search-strategy/quality/terms",
            "/api/tasks/{task_id}/search-strategy/quality/lint",
            "/api/tasks/{task_id}/search-strategy/quality/press-reviews",
            "/api/tasks/{task_id}/search-strategy/quality/press-reviews"
            "/{review_id}",
            "/api/tasks/{task_id}/search-strategy/quality/appendix-quality",
        ]
        for path in expected:
            self.assertIn(path, paths, f"OpenAPI 缺少 {path}")
        _dump("openapi.quality_paths.ok.json",
              {path: sorted(paths[path]) for path in expected})


if __name__ == "__main__":
    unittest.main()
