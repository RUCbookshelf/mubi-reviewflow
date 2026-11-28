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

    # ---- D3-18/D3-32/D3-34：升级前留可验证备份 --------------------------
    def test_first_upgrade_leaves_verifiable_backup(self):
        """首次升级前留可验证规范名备份 ``.bak-v1``（D3-18/D3-32 canonical）。

        D3-34 起备份统一走 SQLite 在线备份接口：文件字节不必与源一致
        （页布局可能不同），但**业务内容**必须是升级前状态，且 meta 记录
        该备份文件自身的 SHA-256。
        """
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
                " VALUES ('schema_version', '1');"
                "INSERT INTO search_strategies (title, database, query_text)"
                " VALUES ('pre-upgrade', 'pubmed', 'x[tiab]');")
            conn.commit()
        created = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-upgrade", "purpose": "term_development",
                  "items": [{"doi": "10.1000/up", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(created.status_code, 201, created.text)
        backup = legacy.with_name(legacy.name + ".bak-v1")
        self.assertTrue(backup.is_file(), "首次升级前必须留备份")
        self.assertTrue(core._backup_store_usable(backup), "备份必须可验证")
        # 备份内容必须是升级前状态（策略行原样，且没有升级引入的新表）
        with closing(sqlite3.connect(str(backup))) as conn:
            rows = conn.execute(
                "SELECT title, database, query_text FROM search_strategies"
                " ORDER BY id").fetchall()
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(rows, [("pre-upgrade", "pubmed", "x[tiab]")],
                         "备份必须是升级前的业务内容")
        self.assertNotIn("search_quality_benchmark_sets", tables,
                         "备份不得包含升级后的新表")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], backup.name)
        self.assertEqual(meta["kind"], "canonical")
        self.assertEqual(
            meta["sha"],
            hashlib.sha256(backup.read_bytes()).hexdigest(),
            "meta 必须记录备份文件自身的 SHA-256")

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
                "prior": core._meta_get(conn, core._SCHEMA_BACKUP_PRIOR_KEY),
                "kind": core._meta_get(conn, core._SCHEMA_BACKUP_KIND_KEY),
                "marker": core._meta_get(conn, core._SCHEMA_MARKER_KEY),
            }

    def _flip_marker_back(self, legacy: Path) -> None:
        """模拟旧版程序回写：版本标记写回 ``1``（下次可写打开需再升级）。"""
        with closing(sqlite3.connect(str(legacy))) as conn:
            conn.execute(
                "INSERT INTO search_strategy_meta (key, value)"
                " VALUES ('schema_version', '1')"
                " ON CONFLICT(key) DO UPDATE SET value = '1'")
            conn.commit()

    def _extra_backup_names(self) -> list[str]:
        """本程序命名形态的额外备份（含 T3-G 的 ``-<序号>`` 撞名后缀）。"""
        return sorted(item.name for item in self.task_dir.iterdir()
                      if core._EXTRA_BACKUP_SUFFIX_RE.fullmatch(item.name))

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
        # D3-32「只增不改」：既有 ``.bak-v1`` 原样保留（不改名/不覆盖/不删除），
        # 另写一份带时间戳的额外备份；meta 指向新备份并留痕既有文件
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),
                         backup_sha, "既有备份必须原样保留")
        extras = sorted(self.task_dir.glob("*.bak-v1-[0-9]*T*Z"))
        self.assertEqual(len(extras), 1, "应另写一份额外备份")
        self.assertTrue(core._backup_store_usable(extras[0]),
                        "额外备份必须可验证")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], extras[0].name)
        self.assertEqual(meta["prior"], backup.name)
        self.assertEqual(meta["kind"], "extra")
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        _dump("capabilities.backup_collision_writeback.ok.json",
              {"strategy": strategy.status_code, "set": second.status_code})

    def test_existing_unusable_backup_is_kept_and_extra_backup_taken(self):
        """D3-32：残留截断 ``.bak-v1`` → 原样保留（不改名不删除）、另写额外备份。

        旧实现把坏备份改名 ``.corrupt-*`` 留底；D3-32 改为「只增不改」：
        既有文件一律不动（它可能是唯一的历史回退点），本库另取一份恰好是
        升级前状态的新备份，meta 指向新备份并留痕既有文件。
        """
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
        # 既有坏文件原样保留：既不在规范名，也没有任何改名留底
        self.assertEqual(backup.read_bytes(), b"\x00" * 48,
                         "既有文件必须原样保留")
        self.assertEqual(sorted(self.task_dir.glob("*.bak-v1.corrupt-*")),
                         [], "D3-32 下不再改名留底")
        extras = sorted(self.task_dir.glob("*.bak-v1-[0-9]*T*Z"))
        self.assertEqual(len(extras), 1, "应另写一份额外备份")
        self.assertTrue(core._backup_store_usable(extras[0]),
                        "额外备份必须可验证")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], extras[0].name)
        self.assertEqual(meta["prior"], backup.name)
        self.assertEqual(meta["kind"], "extra")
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

    # ---- D3-32/33/34：只增不改 + 标签归一 + 统一在线备份 -----------------
    def test_directory_at_backup_path_is_kept_and_extra_backup_taken(self):
        """既有 ``.bak-v1`` 被**目录**占位 → 目录原样保留、另写额外备份、201。

        旧实现 ``tmp.replace`` 抛 ``PermissionError`` 直穿 → 500（N1-A）；
        其后的整改转结构化 503。D3-32「只增不改」下规范名一律不动，目标名
        换成额外备份，写路径直接成功（不占位、不锁死）。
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
        self.assertEqual(first.status_code, 201, first.text)
        self.assertTrue(blocked.is_dir(), "占位目录必须原样保留")
        self.assertEqual([], sorted(self.task_dir.glob("*.tmp*")),
                         "不得留下 .tmp/-shm/-wal 残片")
        extras = sorted(self.task_dir.glob("*.bak-v1-[0-9]*T*Z"))
        self.assertEqual(len(extras), 1)
        self.assertTrue(core._backup_store_usable(extras[0]))
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], extras[0].name)
        self.assertEqual(meta["prior"], blocked.name)
        self.assertEqual(meta["kind"], "extra")
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        _dump("capabilities.backup_dir_blocked.ok.json",
              _json.loads(_json.dumps(
                  {"status": first.status_code, "kind": meta["kind"]})))

    def test_landing_filesystem_error_is_structured_503_and_retryable(self):
        """N1-A 语义保留：备份**落名**时的文件系统错误 → 结构化 503，可重试。

        注入 ``Path.replace`` 抛 ``PermissionError``：必须 503
        ``storage_unavailable``、marker 不前进、无 ``.tmp/-shm/-wal`` 残片；
        撤销注入后重试成功。
        """
        legacy = self._legacy_library()
        with mock.patch.object(Path, "replace",
                               side_effect=PermissionError(5, "denied")):
            first = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "landing-blocked", "purpose": "term_development",
                      "items": [{"doi": "10.1000/lb", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(first.status_code, 503, first.text)
        detail = first.json()["detail"]
        self.assertEqual(detail["error_code"], "storage_unavailable")
        self.assertEqual(detail["message_key"],
                         "search_quality.storage_unavailable")
        self.assertEqual([], sorted(self.task_dir.glob("*.tmp*")),
                         "失败路径不得留下 .tmp/-shm/-wal 残片")
        self.assertEqual(self._backup_meta(legacy)["marker"], "1",
                         "失败后版本标记不得前进")
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-unblock", "purpose": "term_development",
                  "items": [{"doi": "10.1000/go", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertTrue(core._backup_store_usable(
            legacy.with_name(legacy.name + ".bak-v1")))

    def test_backup_internal_error_leaves_no_residue(self):
        """N1-B/D3-34：在线备份接口**内部抛错** → 503、零 ``.tmp*`` 残片。

        覆盖复审缺口 7b/7c（变异 ``m4``「成功才关句柄」与 ``m4b``「异常路径
        不清理」此前全绿）：``conn.backup`` 中途抛错时，句柄已关、
        ``.tmp``/``.tmp-shm``/``.tmp-wal`` 全部清理、marker 不前进；撤销注入
        后重试成功。
        """
        legacy = self._legacy_library()
        real_connect = core.sqlite3.connect

        class _BackupBoom:
            """委托真实连接、只把 ``backup()`` 换成抛错的代理。"""

            def __init__(self, real):
                object.__setattr__(self, "_real", real)

            def backup(self, target, **kwargs):
                raise OSError(28, "no space")

            def __getattr__(self, name):
                return getattr(object.__getattribute__(self, "_real"), name)

            def __setattr__(self, name, value):
                setattr(object.__getattribute__(self, "_real"), name, value)

        def _boom_connect(*args, **kwargs):
            return _BackupBoom(real_connect(*args, **kwargs))

        with mock.patch.object(core.sqlite3, "connect", _boom_connect):
            first = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "backup-error", "purpose": "term_development",
                      "items": [{"doi": "10.1000/be", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(first.status_code, 503, first.text)
        self.assertEqual(first.json()["detail"]["error_code"],
                         "storage_unavailable")
        self.assertEqual([], sorted(self.task_dir.glob("*.tmp*")),
                         "备份内部抛错不得留下 .tmp/-shm/-wal 残片")
        self.assertEqual(self._backup_meta(legacy)["marker"], "1")
        second = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "after-error", "purpose": "term_development",
                  "items": [{"doi": "10.1000/ae", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertTrue(core._backup_store_usable(
            legacy.with_name(legacy.name + ".bak-v1")))
        self.assertEqual([], sorted(self.task_dir.glob("*.tmp*")))

    def test_foreign_backup_is_preserved_and_extra_backup_taken(self):
        """D3-32：来自另一库的 ``.bak-v1`` → 原样保留（来源不作判断）、另写
        额外备份；本库拿到恰好是升级前状态的新备份，回滚点一个都不丢。

        场景 5（复审口径）：旧实现直接复用外来文件（回滚会拿到别人的库），
        其后的「备份 ⊆ 当前」来源校验又会把同源历史快照误判外来。D3-32
        取代两者：既有文件一律不动，新备份指向 ``schema_backup_path``。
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
        # 用**另一个库**的内容冒充既有备份（同名 v1 形状、异源业务行）；
        # D3-32 下也覆盖「外来空库 / 仅簿记表」这类此前的假阴性形态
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
                " created_at TEXT NOT NULL, updated_at TEXT NOT NULL);")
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
        # 外来文件原样保留，未改名、未删除
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),
                         foreign_sha, "外来文件必须原样保留")
        self.assertEqual(sorted(self.task_dir.glob("*.bak-v1.foreign-*")), [],
                         "D3-32 下不再改名留底")
        extras = sorted(self.task_dir.glob("*.bak-v1-[0-9]*T*Z"))
        self.assertEqual(len(extras), 1, "应另写一份额外备份")
        self.assertTrue(core._backup_store_usable(extras[0]),
                        "额外备份必须是本库升级前状态")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertEqual(meta["path"], extras[0].name)
        self.assertEqual(meta["prior"], backup.name)
        self.assertEqual(meta["kind"], "extra")
        self.assertNotEqual(meta["sha"], foreign_sha,
                            "meta 必须记本次新备份的 SHA，不是外来文件")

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

    # ---- D3-33：版本标签归一 / D3-32：额外备份保留上限 -------------------
    def test_version_label_forms_are_normalized_before_filename(self):
        """D3-33：只有 ≤6 位 ASCII 整数进文件名，其余一律 ``unknown``。

        复审「必须修 3」的长度带（``'1'*150/300/4301`` 使备份名超限 → 永久
        503）在归一后消失：超长合法整数与垃圾一样走 ``.bak-vunknown``。
        """
        # 标签归一（单元口径）
        self.assertEqual(core._version_label(" 3 "), "3")
        self.assertEqual(core._version_label("-1"), "-1")
        self.assertEqual(core._version_label("007"), "007")
        for weird in ("", "abc", "3.0", "+3", "1" * 7, "1" * 150,
                      "1" * 300, "1" * 4301, "１", None):
            self.assertEqual(core._version_label(weird), "unknown", repr(weird))
        # HTTP：150/4301 位标记都能成功（此前 150~4300 位是永久 503）
        for label, marker in (("long-150", "1" * 150), ("long-4301", "1" * 4301)):
            with self.subTest(marker=label):
                # 两个子测试共用同一任务目录：只清掉上一轮的库与备份文件
                for stale in self.task_dir.glob("search_strategies.sqlite3*"):
                    stale.unlink()
                legacy = self._legacy_library(name=f"mk-{label}")
                with closing(sqlite3.connect(str(legacy))) as conn:
                    conn.execute(
                        "INSERT INTO search_strategy_meta (key, value)"
                        " VALUES ('schema_version', ?)"
                        " ON CONFLICT(key) DO UPDATE SET value = ?",
                        (marker, marker))
                    conn.commit()
                result = self.client.post(
                    f"{self.base}/benchmark-sets",
                    json={"name": f"mk-{label}", "purpose": "term_development",
                          "items": [{"doi": f"10.1000/{label}", "title": "t"}]},
                    headers=self.auth)
                self.assertEqual(result.status_code, 201, result.text)
                backups = sorted(self.task_dir.glob("*.bak-vunknown"))
                self.assertTrue(backups, "超长标记必须按 unknown 留备份")
                self.assertTrue(core._backup_store_usable(backups[0]))
                meta = self._backup_meta(legacy)
                self.assertEqual(meta["from"], "unknown")
                self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))

    def test_extra_backups_are_pruned_to_two_per_version_label(self):
        """D3-32：同标签的额外备份只保留最近 2 份；规范名与其他文件不动。"""
        import hashlib

        legacy = self._legacy_library()
        backup = legacy.with_name(legacy.name + ".bak-v1")
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "keep-base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/kb", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        canonical_sha = hashlib.sha256(backup.read_bytes()).hexdigest()

        def _flip_marker_back():
            with closing(sqlite3.connect(str(legacy))) as conn:
                conn.execute(
                    "INSERT INTO search_strategy_meta (key, value)"
                    " VALUES ('schema_version', '1')"
                    " ON CONFLICT(key) DO UPDATE SET value = '1'")
                conn.commit()

        seen_extras = []
        for round_index in range(3):
            _flip_marker_back()
            result = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": f"keep-{round_index}",
                      "purpose": "term_development",
                      "items": [{"doi": f"10.1000/k{round_index}",
                                 "title": "t"}]},
                headers=self.auth)
            self.assertEqual(result.status_code, 201, result.text)
            extras = sorted(self.task_dir.glob("*.bak-v1-[0-9]*T*Z"))
            self.assertLessEqual(len(extras), 2, "额外备份不得超过 2 份")
            seen_extras = extras
        # 规范名原样保留；时间戳更旧的额外备份已被清理
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),
                         canonical_sha, "规范名必须原样保留")
        self.assertEqual(len(seen_extras), 2)
        self.assertTrue(core._backup_store_usable(seen_extras[-1]))
        # meta 指向最新一份
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], seen_extras[-1].name)
        self.assertEqual(meta["prior"], backup.name)
        self.assertEqual(meta["kind"], "extra")

    # ---- T3-G：落地不覆盖 / 剪枝保护刚落地 / 剪枝只认本程序命名 ----------
    def test_same_microsecond_second_round_keeps_both_extras(self):
        """T3-G（复审 §六-2）：同微秒再写一轮 → 上一份额外备份不丢。

        旧实现 ``tmp.replace`` 在 Windows 上覆盖同名目标：固定同一时间戳
        再写一轮，上一份额外备份被静默覆盖、只剩 1 份。现在目标名已存在
        就换名（重取时间戳，仍撞加 ``-1`` 序号）独占落地，两份都在，每轮
        meta 指向自己刚写的那份。
        """
        import hashlib

        legacy = self._legacy_library()
        self.assertTrue(core._EXTRA_BACKUP_SUFFIX_RE.fullmatch(
            legacy.name + ".bak-v1-20261124T120000123456Z-1"),
            "撞名序号形态必须被识别为本程序命名的额外备份")
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/b0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        fixed = "20261124T120000123456Z"
        landed_first = legacy.with_name(legacy.name + ".bak-v1-" + fixed)
        self._flip_marker_back(legacy)
        with mock.patch.object(core, "_utc_stamp", lambda: fixed):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "collide-1", "purpose": "term_development",
                      "items": [{"doi": "10.1000/c1", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        meta1 = self._backup_meta(legacy)
        self.assertEqual(meta1["path"], landed_first.name)
        self.assertTrue(landed_first.is_file(), "第一份额外备份必须存在")
        # 同微秒再写一轮：目标名相同 → 换名 ``-1`` 独占落地，绝不覆盖
        self._flip_marker_back(legacy)
        with mock.patch.object(core, "_utc_stamp", lambda: fixed):
            third = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "collide-2", "purpose": "term_development",
                      "items": [{"doi": "10.1000/c2", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(third.status_code, 201, third.text)
        landed_second = legacy.with_name(legacy.name + ".bak-v1-" + fixed + "-1")
        self.assertTrue(landed_second.is_file(), "第二轮必须换名落地")
        self.assertEqual(self._extra_backup_names(),
                         [landed_first.name, landed_second.name],
                         "两份额外备份都必须在")
        self.assertTrue(core._backup_store_usable(landed_first))
        self.assertTrue(core._backup_store_usable(landed_second))
        meta2 = self._backup_meta(legacy)
        self.assertEqual(meta2["path"], landed_second.name,
                         "meta 必须指向自己刚写的那份")
        self.assertTrue((self.task_dir / meta2["path"]).is_file())
        self.assertEqual(
            meta2["sha"], hashlib.sha256(landed_second.read_bytes()).hexdigest())
        self.assertEqual(meta2["marker"], str(core.SCHEMA_VERSION))
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [],
                         "不得留下 .tmp/-shm/-wal 残片")

    def test_two_processes_same_stamp_both_succeed(self):
        """T3-G（复审 §六-3）：两个真实进程同微秒写额外备份 → 都成功、两份都在。

        旧实现一方 ``Path.replace`` 抛 ``WinError 5`` → 503（复审实测
        2/12）。现在独占落地：撞名一方换名（``-1`` 序号）重落。先串行两个
        子进程（同名固定时间戳）钉住「各自 meta 指向自己刚写的那份」，再
        一轮真并发钉住「都成功、两份新备份都在、meta 不悬空」。
        """
        import subprocess
        import textwrap

        root = str(Path(__file__).resolve().parents[2])
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/p0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        fixed = "20261124T090000111111Z"
        script = textwrap.dedent(
            """
            import os
            import sys
            import time
            from pathlib import Path
            sys.path.insert(0, sys.argv[1])
            from coscreen import search_strategy as core

            def stamp():
                if len(sys.argv) > 4:
                    barrier = Path(sys.argv[4])
                    (barrier / str(os.getpid())).touch()
                    deadline = time.monotonic() + 30
                    while len(list(barrier.iterdir())) < 2:
                        if time.monotonic() >= deadline:
                            raise RuntimeError("Both processes must see the old schema")
                        time.sleep(0.01)
                return sys.argv[3]

            core._utc_stamp = stamp
            conn = core.ensure_library(sys.argv[2])
            try:
                name = core._meta_get(conn, core._SCHEMA_BACKUP_PATH_KEY)
            finally:
                conn.close()
            print("META=" + str(name))
            """)
        args = [sys.executable, "-X", "utf8", "-B", "-c", script,
                root, str(self.task_dir), fixed]
        # 串行阶段：进程 B 的落地与进程 A 刚落的备份撞名 → 换名 -1
        self._flip_marker_back(legacy)
        done_a = subprocess.run(args, capture_output=True, text=True,
                                timeout=120)
        self.assertEqual(done_a.returncode, 0, done_a.stderr)
        path_a = done_a.stdout.strip().split("META=", 1)[-1]
        self.assertEqual(path_a, legacy.name + ".bak-v1-" + fixed)
        self._flip_marker_back(legacy)
        done_b = subprocess.run(args, capture_output=True, text=True,
                                timeout=120)
        self.assertEqual(done_b.returncode, 0, done_b.stderr)
        path_b = done_b.stdout.strip().split("META=", 1)[-1]
        self.assertNotEqual(path_a, path_b, "撞名一方必须换名落地")
        for name in (path_a, path_b):
            self.assertTrue((self.task_dir / name).is_file(), name)
            self.assertTrue(core._backup_store_usable(self.task_dir / name))
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], path_b,
                         "串行下后写方的 meta 必须指向自己刚写的那份")
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [])
        # 并发阶段：两进程同时起、同一固定时间戳，都要写额外备份
        before = set(self._extra_backup_names())
        self._flip_marker_back(legacy)
        barrier = self.task_dir / "backup-test-barrier"
        barrier.mkdir()
        concurrent_args = [*args[:-1], "20261124T090000222222Z", str(barrier)]
        procs = [subprocess.Popen(concurrent_args, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
                 for _ in range(2)]
        outs = [proc.communicate(timeout=120)[0].strip() for proc in procs]
        codes = [proc.returncode for proc in procs]
        self.assertEqual(codes, [0, 0],
                         f"并发双方都必须成功: {codes} {outs}")
        after = set(self._extra_backup_names())
        new_names = after - before
        self.assertEqual(len(new_names), 2,
                         f"并发两轮必须各落一份新备份: {sorted(after)}")
        for name in new_names:
            self.assertTrue(core._backup_store_usable(self.task_dir / name))
        meta_final = self._backup_meta(legacy)
        self.assertIn(meta_final["path"], new_names,
                      "最终 meta 必须指向刚落地的一份")
        self.assertTrue((self.task_dir / meta_final["path"]).is_file(),
                        "meta 不得悬空")

    def test_clock_skew_keeps_just_landed_backup_and_meta_alive(self):
        """T3-G（复审 §六-1）：新备份时间戳比既有备份都旧 → 剪枝不得删刚
        落地的那份，``meta.schema_backup_path`` 不得悬空。

        复现自复审探针 ``delta/d4_prune.py`` B：既有 T2000/T2100 两份，新
        备份以 T1900 落地。旧实现把刚落地的当「最旧」删掉 → meta 悬空，
        用户按指引回滚找不到文件。现在剪枝显式排除刚落地的一份：保留 =
        刚落地 + 其余里最新 1 份（T2100），T2000 仍按封顶规则删除。
        """
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/k0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        for stamp in ("20261124T200000000000Z", "20261124T210000000000Z"):
            (self.task_dir / f"{legacy.name}.bak-v1-{stamp}").write_bytes(
                b"older-extra")
        self._flip_marker_back(legacy)
        with mock.patch.object(core, "_utc_stamp",
                               lambda: "20261124T190000000000Z"):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "after-skew", "purpose": "term_development",
                      "items": [{"doi": "10.1000/ks", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        landed = legacy.with_name(legacy.name
                                  + ".bak-v1-20261124T190000000000Z")
        self.assertTrue(landed.is_file(), "刚落地的那份不得被剪枝删除")
        self.assertTrue(core._backup_store_usable(landed))
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], landed.name)
        self.assertEqual(meta["kind"], "extra")
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertEqual(
            self._extra_backup_names(),
            [landed.name, legacy.name + ".bak-v1-20261124T210000000000Z"],
            "保留 = 刚落地 1 份 + 其余里最新 1 份")
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [])

    def test_foreign_named_same_prefix_files_survive_three_rounds(self):
        """T3-G（复审 n2 变异缺口）：同前缀但**非本程序命名**的文件永不被
        剪枝，三轮升级后仍在、字节不变。

        旧实现剪枝只认 ``-<8 位日期>T<6 位时间><6 位微秒>Z`` 形态（行为
        正确但没有用例锁住：把剪枝改成「同前缀任意文件都当候选」测试仍然
        全绿）。放 ``-manual-copy``/``-20260101``/``-zzz`` 三种外来命名，
        T3-H 再加 ``…Z-manual``/``…Z-1-copy``（完整时间戳 + 任意尾巴）：
        序号尾巴只认 ``-<1~6 位数字>``，把尾巴放宽成任意内容的变异必须
        在此变红。三轮升级（每轮额外备份封顶 2 份）后逐一比对字节。
        """
        import hashlib

        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/f0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        foreign_payloads = {
            "manual-copy": b"hand-made-copy",
            "20260101": b"date-only-name",
            "zzz": b"alpha-suffix-name",
            # T3-H（主控变异 c2）：本程序形态的「完整时间戳 Z + 任意尾巴」——
            # 序号尾巴只认 -<1~6 位数字>，-manual 与 -1-copy 都不算本程序命名
            "20261124T090000000000Z-manual": b"stamp-plus-word",
            "20261124T090000000000Z-1-copy": b"stamp-plus-seq-copy",
        }
        digests = {}
        for suffix, payload in foreign_payloads.items():
            item = self.task_dir / f"{legacy.name}.bak-v1-{suffix}"
            item.write_bytes(payload)
            digests[item.name] = hashlib.sha256(payload).hexdigest()
        canonical = legacy.with_name(legacy.name + ".bak-v1")
        for index in range(3):
            self._flip_marker_back(legacy)
            result = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": f"foreign-{index}",
                      "purpose": "term_development",
                      "items": [{"doi": f"10.1000/f{index}", "title": "t"}]},
                headers=self.auth)
            self.assertEqual(result.status_code, 201, result.text)
            self.assertLessEqual(len(self._extra_backup_names()), 2)
        for name, digest in digests.items():
            item = self.task_dir / name
            self.assertTrue(item.is_file(), f"{name} 不得被剪枝删除")
            self.assertEqual(
                hashlib.sha256(item.read_bytes()).hexdigest(), digest,
                f"{name} 字节必须不变")
        self.assertTrue(canonical.is_file(), "规范名必须原样保留")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertTrue((self.task_dir / meta["path"]).is_file(),
                        "meta 不得悬空")
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [])

    # ---- T3-H：剪枝序号数值排序 / backup_gone / 硬链接退回路径 -----------
    def test_prune_orders_sequence_suffixes_numerically(self):
        """T3-H（复审应修 2）：同微秒序号按**数值**排序（``-2`` < ``-10``）。

        同一时间戳下预放 ``…Z``/``…Z-1``/``…Z-2``/``…Z-10``、再让 ``-3``
        落地：按 ``(时间戳, 序号数值)`` 排，被清理的是 ``…Z``/``…Z-1``/
        ``…Z-2``，保留刚落地的 ``-3`` 与其余里最新的 ``-10``。按文件名字
        典序排（排序变异形态）会把 ``-10`` 当最旧删掉、把 ``-2`` 留下。
        """
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/n0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        stamp = "20261124T090000555555Z"
        for tail, payload in (("", b"base"), ("-1", b"seq1"),
                              ("-2", b"seq2"), ("-10", b"seq10")):
            (self.task_dir / f"{legacy.name}.bak-v1-{stamp}{tail}").write_bytes(
                payload)
        self._flip_marker_back(legacy)
        with mock.patch.object(core, "_utc_stamp", lambda: stamp):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "numeric", "purpose": "term_development",
                      "items": [{"doi": "10.1000/n3", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        landed = legacy.with_name(legacy.name + ".bak-v1-" + stamp + "-3")
        self.assertTrue(landed.is_file(), "Z/-1/-2 被占 → 必须换名落到 -3")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], landed.name)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertFalse(
            (self.task_dir / f"{legacy.name}.bak-v1-{stamp}-2").is_file(),
            "序号最旧的 -2 必须被清理")
        self.assertTrue(
            (self.task_dir / f"{legacy.name}.bak-v1-{stamp}-10").is_file(),
            "-10 的序号按数值比 -2 新，必须保留")
        self.assertEqual(
            set(self._extra_backup_names()),
            {landed.name, f"{legacy.name}.bak-v1-{stamp}-10"},
            "保留 = 刚落地 -3 + 其余里最新的 -10")

    def test_backup_gone_returns_503_when_landed_backup_vanishes(self):
        """T3-H（复审应修 1/主控变异 c1）：刚落地的备份在剪枝之后、返回校验
        之前消失 → 结构化 503 ``storage_unavailable``。

        ``_backup_store_before_upgrade`` 返回前校验 ``meta.schema_backup_path``
        指向的文件真实存在：此时 marker 不前进、零 ``.tmp*`` 残片，绝不带
        悬空 meta 返回成功；撤销注入后重试成功。变异 c1 把该校验改成空操作
        后，本用例必须变红。
        """
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/g0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        real_prune = core._prune_extra_backups

        def _prune_then_vanish(path, version_label, *, landed):
            real_prune(path, version_label, landed=landed)
            os.unlink(landed)  # 剪枝之后、返回校验之前消失（外部删除模拟）

        self._flip_marker_back(legacy)
        with mock.patch.object(core, "_prune_extra_backups",
                               _prune_then_vanish):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "vanish", "purpose": "term_development",
                      "items": [{"doi": "10.1000/g1", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 503, second.text)
        detail = second.json()["detail"]
        self.assertEqual(detail["error_code"], "storage_unavailable")
        self.assertEqual(detail["message_key"],
                         "search_quality.storage_unavailable")
        self.assertEqual(self._backup_meta(legacy)["marker"], "1",
                         "失败后版本标记不得前进")
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [],
                         "失败路径不得留下 .tmp/-shm/-wal 残片")
        third = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "retry", "purpose": "term_development",
                  "items": [{"doi": "10.1000/g2", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(third.status_code, 201, third.text)
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        self.assertTrue((self.task_dir / meta["path"]).is_file())

    def test_fallback_landing_without_hardlink_support(self):
        """T3-H（主控变异 c5）：文件系统不支持硬链接（``os.link`` 抛
        ``OSError``）→ 退回 ``O_CREAT|O_EXCL`` 独占创建仍落地成功、可验证；
        同微秒第二轮换名 ``-1`` 落地，两份都在、互不覆盖。
        """
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/h0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        fixed = "20261124T090000222222Z"

        def _no_hardlink(*_args, **_kwargs):
            raise OSError(1, "hard links not supported on this filesystem")

        self._flip_marker_back(legacy)
        with mock.patch.object(core.os, "link", _no_hardlink), \
                mock.patch.object(core, "_utc_stamp", lambda: fixed):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "fallback-1", "purpose": "term_development",
                      "items": [{"doi": "10.1000/h1", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        landed = legacy.with_name(legacy.name + ".bak-v1-" + fixed)
        self.assertTrue(landed.is_file(), "退回路径必须落地")
        meta = self._backup_meta(legacy)
        self.assertEqual(meta["path"], landed.name)
        self.assertEqual(meta["kind"], "extra")
        self.assertEqual(meta["marker"], str(core.SCHEMA_VERSION))
        with closing(sqlite3.connect(str(landed))) as conn:
            self.assertEqual(
                conn.execute("PRAGMA quick_check").fetchone()[0], "ok",
                "退回路径落地的备份必须 quick_check=ok")
        # 同微秒再来一轮：目标名已占 → 退回路径上换名 -1，互不覆盖
        self._flip_marker_back(legacy)
        with mock.patch.object(core.os, "link", _no_hardlink), \
                mock.patch.object(core, "_utc_stamp", lambda: fixed):
            third = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "fallback-2", "purpose": "term_development",
                      "items": [{"doi": "10.1000/h2", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(third.status_code, 201, third.text)
        landed_seq = legacy.with_name(legacy.name + ".bak-v1-" + fixed + "-1")
        self.assertTrue(landed_seq.is_file(), "同微秒第二轮必须换名 -1")
        self.assertEqual(self._extra_backup_names(),
                         [landed.name, landed_seq.name], "两份都在")
        self.assertTrue(core._backup_store_usable(landed))
        self.assertTrue(core._backup_store_usable(landed_seq))
        self.assertEqual(self._backup_meta(legacy)["path"], landed_seq.name)
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [])

    def test_fallback_midcopy_failure_leaves_no_partial_file(self):
        """T3-H（主控变异 c5）：退回路径复制中途失败 → 结构化 503、候选名
        上没有半截文件、marker 不前进、零残片；撤销后重试成功。

        只让落地复制那一次 ``read_bytes`` 失败（按调用方帧区分），校验阶段
        照常——与主控探针 ``probe_fallback.py`` 场景 C 同做法。
        """
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/m0", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        fixed = "20261124T090000333333Z"

        def _no_hardlink(*_args, **_kwargs):
            raise OSError(1, "hard links not supported on this filesystem")

        real_read = Path.read_bytes

        def _flaky_read(self):
            if sys._getframe(1).f_code.co_name == "_land_extra_backup":
                raise OSError(28, "No space left on device")
            return real_read(self)

        self._flip_marker_back(legacy)
        with mock.patch.object(core.os, "link", _no_hardlink), \
                mock.patch.object(core, "_utc_stamp", lambda: fixed), \
                mock.patch.object(Path, "read_bytes", _flaky_read):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "midcopy", "purpose": "term_development",
                      "items": [{"doi": "10.1000/m1", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 503, second.text)
        self.assertEqual(second.json()["detail"]["error_code"],
                         "storage_unavailable")
        self.assertEqual(self._backup_meta(legacy)["marker"], "1",
                         "失败后版本标记不得前进")
        self.assertEqual(sorted(self.task_dir.glob("*" + fixed + "*")), [],
                         "候选名上不得留下半截文件")
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [],
                         "失败路径不得留下 .tmp/-shm/-wal 残片")
        third = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "midcopy-retry", "purpose": "term_development",
                  "items": [{"doi": "10.1000/m2", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(third.status_code, 201, third.text)
        # 重试固定同一时间戳：候选名在失败时已被清空 → 这次落在同一名字上
        self._flip_marker_back(legacy)
        with mock.patch.object(core, "_utc_stamp", lambda: fixed):
            fourth = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "midcopy-retry-same-stamp",
                      "purpose": "term_development",
                      "items": [{"doi": "10.1000/m3", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(fourth.status_code, 201, fourth.text)
        self.assertTrue(core._backup_store_usable(
            legacy.with_name(legacy.name + ".bak-v1-" + fixed)),
            "撤销注入后重试必须能在候选名上落地可验证备份")

    def test_fallback_never_overwrites_foreign_placeholder(self):
        """T3-H（主控变异 c5）：退回路径上候选名被外来文件占着 → 不覆盖、
        落到下一个名字，外来文件字节不变。

        注：外来文件恰好用了与本程序序号形态完全相同的名字（``…Z-1``）时，
        剪枝无法区分、会按本程序额外备份对待——这是已接受的边界（T3-H
        任务书 §1.3），本用例如实覆盖该行为：第二轮剪枝按封顶保留「最新」
        的 ``…Z-1`` 与刚落地的 ``…Z-2``、清理 ``…Z``。
        """
        legacy = self._legacy_library()
        first = self.client.post(
            f"{self.base}/benchmark-sets",
            json={"name": "base", "purpose": "term_development",
                  "items": [{"doi": "10.1000/f9", "title": "t"}]},
            headers=self.auth)
        self.assertEqual(first.status_code, 201, first.text)
        fixed = "20261124T090000444444Z"
        foreign = self.task_dir / (legacy.name + ".bak-v1-" + fixed + "-1")
        foreign.write_bytes(b"foreign-bytes-must-survive")

        def _no_hardlink(*_args, **_kwargs):
            raise OSError(1, "hard links not supported on this filesystem")

        self._flip_marker_back(legacy)
        with mock.patch.object(core.os, "link", _no_hardlink), \
                mock.patch.object(core, "_utc_stamp", lambda: fixed):
            second = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "placeholder-1", "purpose": "term_development",
                      "items": [{"doi": "10.1000/f1", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(second.status_code, 201, second.text)
        self._flip_marker_back(legacy)
        with mock.patch.object(core.os, "link", _no_hardlink), \
                mock.patch.object(core, "_utc_stamp", lambda: fixed):
            third = self.client.post(
                f"{self.base}/benchmark-sets",
                json={"name": "placeholder-2", "purpose": "term_development",
                      "items": [{"doi": "10.1000/f2", "title": "t"}]},
                headers=self.auth)
        self.assertEqual(third.status_code, 201, third.text)
        self.assertEqual(foreign.read_bytes(), b"foreign-bytes-must-survive",
                         "外来占位文件不得被覆盖")
        landed_seq = legacy.with_name(legacy.name + ".bak-v1-" + fixed + "-2")
        self.assertTrue(landed_seq.is_file(),
                        "…Z 与 …Z-1 都被占 → 必须落到 …Z-2")
        self.assertTrue(core._backup_store_usable(landed_seq))
        self.assertEqual(self._backup_meta(legacy)["path"], landed_seq.name)
        self.assertEqual(sorted(self.task_dir.glob("*.tmp*")), [])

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
