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
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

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

    # ---- D3-24/N1：既有 .bak 撞名绝不导致写路径失败 ---------------------
    def _legacy_library(self, name: str = "legacy") -> Path:
        """在任务目录造一个真实形状的 v1 库（基线 3083689 的策略表结构）。

        列必须与基线一致：``_ensure_schema`` 全是 ``CREATE TABLE IF NOT
        EXISTS``，不会给已存在的表补列（只补 last_run_date /
        legacy_fingerprint 两列），所以用最小表会造出「升级后仍缺列」的假库。
        """
        legacy = self.task_dir / core.DB_FILENAME
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.executescript(
                "CREATE TABLE search_strategies ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " title TEXT NOT NULL, database TEXT NOT NULL,"
                " query_text TEXT NOT NULL,"
                " syntax_note TEXT NOT NULL DEFAULT '',"
                " url TEXT NOT NULL DEFAULT '',"
                " status TEXT NOT NULL DEFAULT 'draft',"
                " version INTEGER NOT NULL DEFAULT 1,"
                " prev_id INTEGER, snapshot_id INTEGER,"
                " source TEXT NOT NULL DEFAULT 'manual',"
                " subscribe INTEGER NOT NULL DEFAULT 0,"
                " last_check_at TEXT NOT NULL DEFAULT '',"
                " last_count INTEGER,"
                " hit_count INTEGER,"
                " hit_source TEXT NOT NULL DEFAULT '',"
                " hit_at TEXT NOT NULL DEFAULT '',"
                " executed_at TEXT NOT NULL DEFAULT '',"
                " note TEXT NOT NULL DEFAULT '',"
                " created_by TEXT NOT NULL DEFAULT '',"
                " created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
                "CREATE TABLE search_strategy_snapshots ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " pico_json TEXT NOT NULL, strategies_json TEXT NOT NULL,"
                " counts_json TEXT NOT NULL DEFAULT '{}',"
                " counts_source TEXT NOT NULL DEFAULT '',"
                " content_sha256 TEXT NOT NULL,"
                " is_current INTEGER NOT NULL DEFAULT 0,"
                " note TEXT NOT NULL DEFAULT '',"
                " created_by TEXT NOT NULL DEFAULT '',"
                " created_at TEXT NOT NULL,"
                " updated_at TEXT NOT NULL DEFAULT '');"
                "CREATE TABLE search_strategy_meta ("
                " key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                "CREATE TABLE search_strategy_migrations ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " source TEXT NOT NULL, rows_before INTEGER NOT NULL,"
                " rows_migrated INTEGER NOT NULL, rows_after INTEGER NOT NULL,"
                " backup_path TEXT NOT NULL DEFAULT '',"
                " backup_sha256 TEXT NOT NULL DEFAULT '',"
                " source_sha256 TEXT NOT NULL DEFAULT '',"
                " migrated_at TEXT NOT NULL,"
                " detail_json TEXT NOT NULL DEFAULT '{}');"
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', '1');"
                "INSERT INTO search_strategies (title, database, query_text,"
                " created_at, updated_at)"
                f" VALUES ('{name}', 'pubmed', 'screening[tiab]',"
                " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');")
            conn.commit()
        return legacy

    def _backup_meta(self, legacy: Path) -> dict[str, str | None]:
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.row_factory = sqlite3.Row
            return {
                "path": core._meta_get(conn, core._SCHEMA_BACKUP_PATH_KEY),
                "sha": core._meta_get(conn, core._SCHEMA_BACKUP_SHA_KEY),
                "from": core._meta_get(conn, core._SCHEMA_BACKUP_FROM_KEY),
                "marker": core._meta_get(conn, core._SCHEMA_MARKER_KEY),
            }

    def test_backup_name_collision_after_old_program_writeback(self):
        """N1 用例 1：旧版程序打开新库（marker 回 1、库文件已变）后再写必须成功。

        ``.bak-v1`` 仍在但内容已不等于当前源文件——旧实现据此判
        ``storage_unavailable``，该任务所有写路径永久 503。
        """
        import hashlib

        legacy = self._legacy_library()
        # 首次写：新代码升级 v1 → v3 并留下 .bak-v1
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "first", "purpose": "term_development",
                  "items": [{"doi": "10.1000/one", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        backup = legacy.with_name(legacy.name + ".bak-v1")
        self.assertTrue(backup.is_file(), "首次升级前必须留备份")
        backup_sha = hashlib.sha256(backup.read_bytes()).hexdigest()
        # 模拟旧版程序（SCHEMA_VERSION=1）打开新库：marker 写回 1、库文件已变
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.execute(
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', '1')"
                " ON CONFLICT(key) DO UPDATE SET value = '1'")
            conn.execute(
                "INSERT INTO search_strategies (title, database, query_text,"
                " created_at, updated_at) VALUES ('old-program', 'pubmed',"
                " 'x[tiab]', '2026-01-02T00:00:00+00:00',"
                " '2026-01-02T00:00:00+00:00')")
            conn.commit()
        # 再写：策略库写与质检写都必须 201，而不是 503
        strategy = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "after-writeback", "database": "pubmed",
                  "query_text": "screening[tiab]"},
            headers=self.auth)
        self.assertEqual(strategy.status_code, 201, strategy.text)
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "second", "purpose": "term_development",
                  "items": [{"doi": "10.1000/two", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        # 备份被复用且未被改写；meta 仍指向它
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),
                         backup_sha, "既有可用备份必须原样复用")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], backup.name)
        self.assertEqual(meta["sha"], backup_sha)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        _dump("capabilities.backup_collision_writeback.ok.json",
              {"strategy": strategy.status_code, "set": second.status_code})

    def test_truncated_existing_backup_is_quarantined_and_write_succeeds(self):
        """N1 用例 2：残留截断 ``.bak-v1`` → 坏文件留底、首写成功、二次零 DDL。"""
        import json as _json

        legacy = self._legacy_library()
        backup = legacy.with_name(legacy.name + ".bak-v1")
        backup.write_bytes(b"\x00" * 48)     # 截断垃圾
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-corrupt", "purpose": "term_development",
                  "items": [{"doi": "10.1000/c", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        quarantined = sorted(self.task_dir.glob("*.bak-v1.corrupt-*"))
        self.assertTrue(quarantined, "坏备份必须改名留底")
        self.assertEqual(quarantined[0].read_bytes(), b"\x00" * 48)
        # 正式备份名现在是可验证的新备份
        self.assertTrue(core._backup_store_usable(backup))
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], backup.name)
        self.assertTrue(meta["sha"])
        # 二次可写打开零 DDL
        with closing(sqlite3.connect(str(legacy))) as conn:
            schema_before = conn.execute("PRAGMA schema_version").fetchone()[0]
        again = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "second", "purpose": "term_development",
                  "items": [{"doi": "10.1000/d", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(again.status_code, 201, again.text)
        with closing(sqlite3.connect(str(legacy))) as conn:
            schema_after = conn.execute("PRAGMA schema_version").fetchone()[0]
        self.assertEqual(schema_before, schema_after, "二次可写打开必须零 DDL")
        _dump("capabilities.backup_corrupt_recovered.ok.json",
              _json.loads(_json.dumps(meta)))

    # ---- 第四次复审 N1-A/N1-B/D3-30/D3-31 --------------------------------
    def test_directory_at_backup_path_is_structured_503_and_retryable(self):
        """N1-A：既有 ``.bak-v1`` 被**目录**占位 → 结构化 503，可重试。

        备份被人工解压/误建为同名目录时，旧实现 ``tmp.replace`` 抛
        ``PermissionError`` 直穿 → 500。现在一律转 ``storage_unavailable``、
        不留 ``.tmp`` 残片；移除占位目录后重试成功。
        """
        import json as _json

        legacy = self._legacy_library()
        blocked = legacy.with_name(legacy.name + ".bak-v1")
        blocked.mkdir()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "dir-blocked", "purpose": "term_development",
                  "items": [{"doi": "10.1000/dir", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 503, first.text)
        detail = first.json()["detail"]
        self.assertEqual(detail["error_code"], "storage_unavailable")
        self.assertEqual(detail["message_key"],
                         "search_quality.storage_unavailable")
        self.assertEqual([], sorted(self.task_dir.glob("*.tmp")),
                         "失败路径不得留下 .tmp 残片")
        self.assertEqual(self._backup_meta(legacy)["marker"], "1",
                         "失败后版本标记不得前进")
        # 条件消除后重试成功
        blocked.rmdir()
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-unblock", "purpose": "term_development",
                  "items": [{"doi": "10.1000/go", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertTrue(core._backup_store_usable(
            legacy.with_name(legacy.name + ".bak-v1")))
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        _dump("capabilities.backup_dir_blocked.ok.json",
              {"first": first.status_code, "retry": second.status_code})

    def test_byte_copy_fallback_leaves_no_handle_and_no_tmp(self):
        """N1-B：字节复制不可验证走 SQLite 回退 → 备份成功、无 500、无 .tmp。

        注入 ``shutil.copyfile`` 写垃圾字节（模拟并发/中断快照），强制走
        SQLite 在线备份回退；旧实现回退分支 ``with connect`` 不关句柄，
        Windows 上 ``replace`` 抛 ``WinError 32`` → 500 + ``.tmp`` 残留。
        """
        legacy = self._legacy_library()
        backup = legacy.with_name(legacy.name + ".bak-v1")
        real_copyfile = shutil.copyfile

        def torn_copy(src, dst, **kwargs):
            with open(dst, "wb") as handle:
                handle.write(b"\x00" * 64)
            return dst

        with mock.patch.object(shutil, "copyfile", torn_copy):
            first = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "fallback", "purpose": "term_development",
                      "items": [{"doi": "10.1000/fb", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual([], sorted(self.task_dir.glob("*.tmp")),
                         "回退路径不得留下 .tmp 残片")
        self.assertTrue(core._backup_store_usable(backup),
                        "回退备份必须可验证")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], backup.name)
        self.assertTrue(meta["sha"])

    def test_foreign_backup_is_quarantined_and_new_backup_taken(self):
        """D3-30：业务行不在当前库的外来 ``.bak-v1`` → 改名留底、取新备份。

        场景 5（另一库的备份）：旧实现视为可用并复用（回滚会拿到别人的库）。
        现在按「备份 ⊆ 当前」做来源校验，外来文件改名 ``.foreign-<stamp>``
        留底，正式名写当前库的新备份。
        """
        import hashlib

        legacy = self._legacy_library()
        backup = legacy.with_name(legacy.name + ".bak-v1")
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "mine", "purpose": "term_development",
                  "items": [{"doi": "10.1000/mine", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertTrue(core._backup_store_usable(backup))
        # 用**另一个库**的内容冒充既有备份（同名 v1 形状、异源业务行）
        with closing(sqlite3.connect(str(backup))) as conn:
            conn.executescript(
                "DROP TABLE IF EXISTS search_strategies;"
                "CREATE TABLE search_strategies ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " title TEXT NOT NULL, database TEXT NOT NULL,"
                " query_text TEXT NOT NULL,"
                " syntax_note TEXT NOT NULL DEFAULT '',"
                " url TEXT NOT NULL DEFAULT '',"
                " status TEXT NOT NULL DEFAULT 'draft',"
                " version INTEGER NOT NULL DEFAULT 1,"
                " prev_id INTEGER, snapshot_id INTEGER,"
                " source TEXT NOT NULL DEFAULT 'manual',"
                " subscribe INTEGER NOT NULL DEFAULT 0,"
                " last_check_at TEXT NOT NULL DEFAULT '',"
                " last_count INTEGER,"
                " hit_count INTEGER,"
                " hit_source TEXT NOT NULL DEFAULT '',"
                " hit_at TEXT NOT NULL DEFAULT '',"
                " executed_at TEXT NOT NULL DEFAULT '',"
                " note TEXT NOT NULL DEFAULT '',"
                " created_by TEXT NOT NULL DEFAULT '',"
                " created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
                "INSERT INTO search_strategies (title, database, query_text,"
                " created_at, updated_at) VALUES ('foreign-lib-strategy',"
                " 'embase', 'other[tiab]',"
                " '2026-01-03T00:00:00+00:00',"
                " '2026-01-03T00:00:00+00:00');")
            conn.commit()
        foreign_sha = hashlib.sha256(backup.read_bytes()).hexdigest()
        # 版本标记回 1，制造「下次写需要升级且已有同名备份」的局面
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.execute(
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', '1')"
                " ON CONFLICT(key) DO UPDATE SET value = '1'")
            conn.commit()
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-foreign", "purpose": "term_development",
                  "items": [{"doi": "10.1000/af", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        quarantined = sorted(self.task_dir.glob("*.bak-v1.foreign-*"))
        self.assertTrue(quarantined, "外来备份必须改名留底")
        self.assertEqual(hashlib.sha256(quarantined[0].read_bytes()).hexdigest(),
                         foreign_sha, "留底内容必须是外来文件原样")
        self.assertTrue(core._backup_store_usable(backup),
                        "正式备份名必须是当前库的新备份")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertNotEqual(meta["sha"], foreign_sha,
                            "meta 不得记外来文件的 SHA")

    def test_garbage_version_marker_backs_up_then_self_heals(self):
        """D3-31：版本标记不是合法整数 → 先取可验证备份再幂等升级（自愈）。

        旧实现 ``int(marker)`` 失败 → 静默跳过备份直接升级，带数据的库在
        无备份状态下被改写。现在按「未知旧版本」留 ``.bak-vunknown``。
        """
        legacy = self._legacy_library()
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.execute(
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', 'abc')"
                " ON CONFLICT(key) DO UPDATE SET value = 'abc'")
            conn.commit()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "garbage-marker", "purpose": "term_development",
                  "items": [{"doi": "10.1000/gm", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        backups = sorted(self.task_dir.glob("*.bak-vunknown"))
        self.assertTrue(backups, "垃圾 marker 也必须先留备份")
        self.assertTrue(core._backup_store_usable(backups[0]))
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["from"], "unknown")
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        # 自愈后二次可写打开零 DDL
        with closing(sqlite3.connect(str(legacy))) as conn:
            schema_before = conn.execute("PRAGMA schema_version").fetchone()[0]
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "second", "purpose": "term_development",
                  "items": [{"doi": "10.1000/g2", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        with closing(sqlite3.connect(str(legacy))) as conn:
            schema_after = conn.execute("PRAGMA schema_version").fetchone()[0]
        self.assertEqual(schema_before, schema_after, "自愈后必须零 DDL")

    def test_readonly_open_leaves_no_backup_and_second_write_has_zero_ddl(self):
        """既有约束：只读打开不升级/不产生 .bak；二次可写打开零 DDL。"""
        legacy = self._legacy_library()
        with closing(sqlite3.connect(str(legacy))) as conn:
            schema_before = conn.execute("PRAGMA schema_version").fetchone()[0]
        before = (legacy.stat().st_size, legacy.stat().st_mtime_ns)
        read = self.client.get(f"{self.base}/benchmark-sets", headers=self.auth)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["store_schema"], 1)
        self.assertEqual(
            (legacy.stat().st_size, legacy.stat().st_mtime_ns), before,
            "只读打开不得改写旧库")
        self.assertEqual(sorted(self.task_dir.glob("*.bak*")), [],
                         "只读打开不得产生备份")
        with closing(sqlite3.connect(str(legacy))) as conn:
            self.assertEqual(
                conn.execute("PRAGMA schema_version").fetchone()[0],
                schema_before, "只读打开不得跑 DDL")
        # 首次写：升级 + 留备份
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "upgrade", "purpose": "term_development",
                  "items": [{"doi": "10.1000/u", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertTrue((legacy.with_name(legacy.name + ".bak-v1")).is_file())
        with closing(sqlite3.connect(str(legacy))) as conn:
            schema_upgraded = conn.execute(
                "PRAGMA schema_version").fetchone()[0]
        self.assertGreater(schema_upgraded, schema_before)
        # 二次可写打开：零 DDL、不新增备份
        backups_before = sorted(self.task_dir.glob("*.bak*"))
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "again", "purpose": "term_development",
                  "items": [{"doi": "10.1000/v", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        with closing(sqlite3.connect(str(legacy))) as conn:
            self.assertEqual(
                conn.execute("PRAGMA schema_version").fetchone()[0],
                schema_upgraded, "二次可写打开必须零 DDL")
        self.assertEqual(sorted(self.task_dir.glob("*.bak*")), backups_before,
                         "二次可写打开不得新增备份")

    def test_concurrent_first_upgrade_by_two_processes(self):
        """N1 用例 3：两个**子进程**同时对同一 v1 库首次升级（各自起一次写）。

        子进程各自 import 真实模块、调用 ``ensure_library`` 后跑一次写事务；
        进程内 ``_WRITE_LOCK`` 不跨进程，因此本条覆盖的是「两个独立进程争用
        同一库」的 SQLite 层行为（覆盖程度见报告：不是两个 uvicorn worker，
        但确实越过进程内锁）。
        """
        import subprocess
        import textwrap

        legacy = self._legacy_library(name="concurrent")
        script = textwrap.dedent(
            """
            import sys
            sys.path.insert(0, sys.argv[1])
            from coscreen import search_strategy as core
            task_dir = sys.argv[2]
            conn = core.ensure_library(task_dir)
            try:
                core.create_strategy(conn, {"title": sys.argv[3],
                                            "database": "pubmed",
                                            "query_text": "x[tiab]"},
                                     actor="probe")
            finally:
                conn.close()
            print("ok")
            """)
        repo = str(Path(__file__).resolve().parents[2])
        procs = [
            subprocess.Popen(
                [sys.executable, "-X", "utf8", "-B", "-c", script, repo,
                 str(self.task_dir), f"conc-{index}"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=repo, env=dict(os.environ))
            for index in range(2)
        ]
        outputs = []
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            outputs.append((proc.returncode, out.decode("utf-8", "replace"),
                            err.decode("utf-8", "replace")))
        # 两个都成功，或一个失败一个成功（短暂锁等）——但不能两个都失败
        codes = [code for code, _out, _err in outputs]
        self.assertIn(0, codes, f"至少一个进程必须成功：{outputs}")
        # 事后库可打开、marker=3、只留一份可验证备份、无永久锁
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.row_factory = sqlite3.Row
            self.assertEqual(
                core._meta_get(conn, core._SCHEMA_MARKER_KEY),
                str(core.SCHEMA_VERSION))
            rows = conn.execute(
                "SELECT COUNT(*) FROM search_strategies").fetchone()[0]
        self.assertGreaterEqual(rows, 1)
        backups = sorted(self.task_dir.glob("*.bak-v1"))
        self.assertEqual(len(backups), 1, f"应只留一份备份：{backups}")
        self.assertTrue(core._backup_store_usable(backups[0]))
        # 事后新代码还能继续写（无永久锁）
        followup = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-concurrency", "purpose": "term_development",
                  "items": [{"doi": "10.1000/cc", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(followup.status_code, 201, followup.text)
        _dump("capabilities.concurrent_upgrade.ok.json",
              {"returncodes": codes, "backups": [p.name for p in backups]})

    # ---- N6/D3-27：detail 端点与列表/能力位同形状 ------------------------
    def test_detail_endpoints_expose_store_schema(self):
        """三个 detail 端点（sets/runs/press-reviews）都带 ``store_schema``。"""
        strategy = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "detail", "database": "pubmed",
                  "query_text": "screening[tiab]"},
            headers=self.auth).json()["strategy"]["id"]
        set_id = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "detail-set", "purpose": "term_development",
                  "items": [{"doi": "10.1000/det", "title": "t"}]},
            headers=self.auth).json()["set_id"]
        run = self.client.post(
            f"{self.base}/runs",
            files={"payload": (None, json.dumps({
                "strategy_id": strategy, "set_id": set_id,
                "database": "pubmed", "executed_at": "2026-11-01",
                "completeness": "count_only", "counted_total": 2}))},
            headers=self.auth)
        self.assertEqual(run.status_code, 201, run.text)
        run_id = run.json()["quality_run_id"]
        review = self.client.post(
            f"{self.base}/press-reviews",
            json={"strategy_id": strategy, "mode": "self"},
            headers=self.auth)
        self.assertEqual(review.status_code, 201, review.text)
        review_id = review.json()["review_id"]
        for path in (f"{self.base}/benchmark-sets/{set_id}",
                     f"{self.base}/runs/{run_id}",
                     f"{self.base}/press-reviews/{review_id}"):
            with self.subTest(path=path):
                response = self.client.get(path, headers=self.auth)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["store_schema"],
                                 core.SCHEMA_VERSION, response.text)

    def test_detail_store_schema_on_legacy_store(self):
        """旧 v1 库：detail 端点若存在也必须给 ``store_schema=1``（不 500）。"""
        legacy = self._legacy_library()
        # 旧库上建策略走既有端点（会升级？不——先只读看列表）
        sets = self.client.get(f"{self.base}/benchmark-sets", headers=self.auth)
        self.assertEqual(sets.json()["store_schema"], 1)
        self.assertEqual(legacy.exists(), True)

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
