# -*- coding: utf-8 -*-
"""IRL-1 B4-P｜任务包清单的数据版本、最低读取器与原件实际状态。

任务书 §3.3 七条：
1. 只有旧布局库 → data_version=1/min_reader=1；旧读取器三条 SQL 对包内库
   副本一切正常。
2. 复合布局任务 → data_version=2/min_reader=2；旧读取器危险做成证据：
   ``INSERT … ON CONFLICT(zotero_key)`` 报错、``DELETE … WHERE zotero_key=?``
   删掉该报告在所有研究里的关联；升级备份文件不进包。
3. 往返：导出（v2）→ 导入布局保持复合；旧清单（无两字段）→ 接受；
   ``min_reader=3`` → 409 ``package_requires_newer_reader`` 且目标目录零写入。
4. 字段不合法 → 结构化 4xx；trace 导入预览/提交入口对这类包也结构化拒绝
   （另两个调用点属 research_trace_export 的轨迹包校验器，任务包到不了，
   见阶段报告）。
5. 混合（复合 + 旧布局）→ 2。
6. ``originals_state``：清理一个原件后 removed 计 1；无该表 → null。
7. 预览/清点响应与包内清单的这几个字段逐项相同。

全部合成数据、隔离临时目录、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_package_version.py -q``。
"""
from __future__ import annotations

import gc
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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b4p_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_imports as imports_mod  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import task_package_api  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402


def tearDownModule():
    _FIXTURE.cleanup()


# ---------------------------------------------------------------------------
# 共用夹具
# ---------------------------------------------------------------------------

def pk_columns(db: str | Path) -> list[str]:
    with closing(sqlite3.connect(str(db))) as conn:
        rows = conn.execute("PRAGMA table_info(review_reports)").fetchall()
    return [row[1] for row in sorted(rows, key=lambda row: row[5]) if row[5] > 0]


def migration_versions(db: str | Path) -> list[int]:
    with closing(sqlite3.connect(str(db))) as conn:
        return sorted(int(row[0]) for row in
                      conn.execute("SELECT version FROM workflow_migrations"))


def zip_names(payload: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return sorted(archive.namelist())


def zip_manifest(payload: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return json.loads(archive.read("manifest.json").decode("utf-8"))


def rezip(payload: bytes, mutate) -> bytes:
    """按包内原成员字节重建 zip，仅改写 manifest.json（成员 sha256 不变）。"""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        mutate(manifest)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as out:
            for name in archive.namelist():
                if name != "manifest.json":
                    out.writestr(name, archive.read(name))
            out.writestr("manifest.json", (
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n").encode("utf-8"))
        return buffer.getvalue()


def extract_member(payload: bytes, name: str, target: Path) -> Path:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        target.write_bytes(archive.read(name))
    return target


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.account = cls._register("main")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @staticmethod
    def _register(suffix: str) -> dict:
        name = f"b4p-{suffix}-{uuid.uuid4().hex[:6]}"
        user = auth_mod.create_user(name, "B4p-Package-Version-2026")
        return {"user": {"user_id": user["id"], "username": user["username"]},
                "headers": {"Authorization": "Bearer "
                            + auth_mod.create_access_token(user["id"], user["username"])}}

    @property
    def headers(self) -> dict:
        return self.account["headers"]

    @property
    def owner_slug(self) -> str:
        return tasks_mod.slugify_screener(self.account["user"]["username"])

    def new_task(self, *, migrate: bool = True) -> None:
        created = self.client.post(
            "/api/tasks", json={"name": "b4p-" + uuid.uuid4().hex[:8]},
            headers=self.headers)
        self.assertEqual(created.status_code, 201, created.text)
        self.task_id = created.json()["task_id"]
        self.info = tasks_mod.find_task(self.task_id, DATA_DIR)
        self.owner_db = self.info.dir / f"{self.owner_slug}.db"
        db_mod.init_db(self.owner_db)
        if migrate:
            # 完整有序迁移链（v9 + 身份/更正链）——workflow_import_file_meta
            # 由 v10 建，单跑 workflow.migrate 不会有。
            imports_mod.migrate(self.owner_db)
        db_mod.upsert_articles(
            self.owner_db,
            [Article(zotero_key=f"R{i}", title=f"Report {i}") for i in range(1, 7)],
            [])

    def make_composite(self, *, two_studies: bool = False) -> None:
        """经产品路径 save_study 触发惰性复合键升级（可再挂第二项研究）。"""
        analysis.save_study(self.owner_db, "S1", "Study 1", ["R1", "R2"])
        if two_studies:
            analysis.save_study(self.owner_db, "S2", "Study 2", ["R1"])

    def seed_file_meta(self, states: list[str]) -> None:
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            for index, state in enumerate(states):
                conn.execute(
                    "INSERT INTO workflow_import_file_meta"
                    "(batch_id,file_index,file_id,archive_state,created_at)"
                    " VALUES (?,?,?,?,?)",
                    (f"batch-{uuid.uuid4().hex[:6]}", index,
                     f"fid-{uuid.uuid4().hex[:16]}", state, "2026-01-01T00:00:00"))

    def export_package(self, *, include_pdfs: bool = False) -> bytes:
        response = self.client.post(
            f"/api/tasks/{self.task_id}/package/export",
            json={"include_pdfs": include_pdfs}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.content

    def import_package(self, payload: bytes):
        return self.client.post(
            "/api/tasks/import-package",
            files={"package": ("pkg.zip", payload, "application/zip")},
            headers=self.headers)

    def task_dir_count(self) -> int:
        root = tasks_mod.tasks_root(DATA_DIR)
        return len([p for p in root.iterdir() if p.is_dir()]) if root.is_dir() else 0


# ---------------------------------------------------------------------------
# 1. 只有旧布局库 → v1；旧读取器三条 SQL 一切正常
# ---------------------------------------------------------------------------

class LegacyOnlyPackageTests(Base):
    def test_legacy_package_is_version_one_and_old_reader_sql_works(self):
        self.new_task()
        self.seed_file_meta(["available"])
        payload = self.export_package()
        manifest = zip_manifest(payload)
        self.assertEqual(manifest["schema"], task_package_api.PACKAGE_SCHEMA)
        self.assertEqual(manifest["data_version"], 1)
        self.assertEqual(manifest["min_reader"], 1)
        self.assertEqual(manifest["schema_versions"], [{
            "member": f"db/{self.owner_slug}.db",
            "review_reports_layout": "single",
            "workflow_migrations": migration_versions(self.owner_db),
        }])
        self.assertEqual(manifest["originals_state"],
                         {"available": 1, "missing": 0, "cleanup_pending": 0,
                          "removed": 0, "total": 1})
        self.assertNotIn("snapshot_ids", manifest)

        # 旧读取器三条 SQL（基线 save_study 原句）对打包后的库副本一切正常。
        copy = Path(tempfile.mkdtemp(prefix="rf_irl1_b4p_old_")) / "member.db"
        try:
            extract_member(payload, f"db/{self.owner_slug}.db", copy)
            with closing(sqlite3.connect(str(copy))) as conn, conn:
                conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','S1')")
                row = conn.execute(
                    "SELECT study_id FROM review_reports WHERE zotero_key=?",
                    ("R1",)).fetchone()
                self.assertIsNone(row)
                conn.execute(
                    "INSERT INTO review_reports(zotero_key,study_id) VALUES (?,?)"
                    " ON CONFLICT(zotero_key) DO NOTHING", ("R1", "S1"))
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM review_reports").fetchone()[0], 1)
                conn.execute("DELETE FROM review_reports WHERE zotero_key=?", ("R1",))
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM review_reports").fetchone()[0], 0)
        finally:
            copy.unlink(missing_ok=True)
            copy.parent.rmdir()


# ---------------------------------------------------------------------------
# 2. 复合布局 → v2；旧读取器危险做成证据；备份文件不进包
# ---------------------------------------------------------------------------

class CompositePackageTests(Base):
    def test_composite_package_is_version_two_backup_not_packaged(self):
        self.new_task()
        self.make_composite(two_studies=True)
        backup = self.owner_db.with_name(
            self.owner_db.name + ".pre-review-reports-composite.bak")
        self.assertTrue(backup.is_file(), "惰性升级必须留备份（夹具前提）")
        payload = self.export_package()
        manifest = zip_manifest(payload)
        self.assertEqual(manifest["data_version"], 2)
        self.assertEqual(manifest["min_reader"], 2)
        self.assertEqual(manifest["schema_versions"], [{
            "member": f"db/{self.owner_slug}.db",
            "review_reports_layout": "composite",
            "workflow_migrations": migration_versions(self.owner_db),
        }])
        names = zip_names(payload)
        self.assertTrue(all(".bak" not in name for name in names),
                        f"备份文件不得进包: {names}")
        self.assertEqual(
            [name for name in names if name.startswith("db/")],
            [f"db/{self.owner_slug}.db"], "成员集合不变")

    def test_old_reader_danger_on_composite_member_evidence(self):
        self.new_task()
        self.make_composite(two_studies=True)
        payload = self.export_package()
        copy = Path(tempfile.mkdtemp(prefix="rf_irl1_b4p_danger_")) / "member.db"
        try:
            extract_member(payload, f"db/{self.owner_slug}.db", copy)
            with closing(sqlite3.connect(str(copy))) as conn:
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM review_reports WHERE zotero_key='R1'"
                ).fetchone()[0], 2, "夹具前提：R1 同时挂 S1 与 S2")
                # 证据一：旧 reader 的 INSERT … ON CONFLICT(zotero_key) 硬失败。
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    conn.execute(
                        "INSERT INTO review_reports(zotero_key,study_id)"
                        " VALUES (?,?) ON CONFLICT(zotero_key) DO NOTHING",
                        ("R3", "S1"))
                self.assertIn("ON CONFLICT", str(caught.exception))
                # 证据二：旧 reader 的 DELETE 成功且静默删掉所有研究里的关联。
                conn.execute("DELETE FROM review_reports WHERE zotero_key=?",
                             ("R1",))
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM review_reports WHERE zotero_key='R1'"
                ).fetchone()[0], 0, "旧 DELETE 必须删光跨研究关联（静默丢数据）")
        finally:
            copy.unlink(missing_ok=True)
            copy.parent.rmdir()

    def test_mixed_layouts_are_version_two(self):
        self.new_task()
        self.make_composite()
        # 成员库文件直接落盘（invite 需 server 模式；导出清单只按任务目录
        # 内的 db 文件判定，与成员邀请流程无关）。
        member_slug = "b4p-member-" + uuid.uuid4().hex[:6]
        member_db = self.info.dir / f"{member_slug}.db"
        db_mod.init_db(member_db)
        workflow.migrate(member_db)
        db_mod.upsert_articles(
            member_db, [Article(zotero_key="R1", title="Report 1")], [])
        payload = self.export_package()
        manifest = zip_manifest(payload)
        self.assertEqual(manifest["data_version"], 2)
        self.assertEqual(manifest["min_reader"], 2)
        layouts = {item["member"]: item["review_reports_layout"]
                   for item in manifest["schema_versions"]}
        self.assertEqual(layouts, {
            f"db/{self.owner_slug}.db": "composite",
            f"db/{member_slug}.db": "single",
        })


# ---------------------------------------------------------------------------
# 3. 往返 / 旧清单 / min_reader=3 零写入拒绝
# ---------------------------------------------------------------------------

class RoundtripAndGateTests(Base):
    def test_roundtrip_keeps_composite_layout(self):
        self.new_task()
        self.make_composite(two_studies=True)
        payload = self.export_package()
        imported = self.import_package(payload)
        self.assertEqual(imported.status_code, 200, imported.text)
        new_id = imported.json()["task_id"]
        self.assertNotEqual(new_id, self.task_id)
        new_db = tasks_mod.tasks_root(DATA_DIR) / new_id / f"{self.owner_slug}.db"
        self.assertTrue(new_db.is_file())
        self.assertEqual(pk_columns(new_db), ["study_id", "zotero_key"],
                         "导入后复合布局必须原样保留")
        with closing(sqlite3.connect(str(new_db))) as conn:
            rows = conn.execute(
                "SELECT zotero_key,study_id FROM review_reports"
                " ORDER BY study_id,zotero_key").fetchall()
        self.assertEqual(rows, [("R1", "S1"), ("R2", "S1"), ("R1", "S2")])

    def test_manifest_without_version_fields_is_accepted(self):
        self.new_task()
        self.make_composite()
        payload = self.export_package()

        def strip_fields(manifest):
            manifest.pop("data_version", None)
            manifest.pop("min_reader", None)

        old_style = rezip(payload, strip_fields)
        imported = self.import_package(old_style)
        self.assertEqual(imported.status_code, 200, imported.text)

    def test_min_reader_three_rejected_before_any_write(self):
        self.new_task()
        self.make_composite()
        payload = self.export_package()
        too_new = rezip(payload, lambda manifest: manifest.update({"min_reader": 3}))
        before = self.task_dir_count()

        rejected = self.import_package(too_new)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        detail = rejected.json()["detail"]
        self.assertEqual(detail["error_code"], "package_requires_newer_reader")
        self.assertEqual(detail["params"],
                         {"min_reader": 3, "reader_version": 2})

        preflight = self.client.post(
            "/api/tasks/import-package/preflight",
            files={"package": ("pkg.zip", too_new, "application/zip")},
            headers=self.headers)
        self.assertEqual(preflight.status_code, 409, preflight.text)
        self.assertEqual(preflight.json()["detail"]["error_code"],
                         "package_requires_newer_reader")

        self.assertEqual(self.task_dir_count(), before, "目标目录零写入")
        root = tasks_mod.tasks_root(DATA_DIR)
        leftovers = [p.name for p in root.iterdir()
                     if p.name.startswith(".import-")]
        self.assertEqual(leftovers, [], "不得留下导入临时目录")


# ---------------------------------------------------------------------------
# 4. 字段不合法 → 结构化 4xx；trace 入口对这类包也结构化拒绝
# ---------------------------------------------------------------------------

class InvalidVersionFieldTests(Base):
    def _prepare(self) -> bytes:
        self.new_task()
        return self.export_package()

    def test_invalid_fields_are_structured_4xx(self):
        payload = self._prepare()
        cases = [
            ("min_reader", "2"),
            ("min_reader", True),
            ("min_reader", 0),
            ("min_reader", 1.5),
            ("min_reader", -1),
            ("data_version", "2"),
            ("data_version", True),
            ("data_version", 0),
        ]
        for field, value in cases:
            bad = rezip(payload, lambda manifest: manifest.update({field: value}))
            with self.subTest(field=field, value=value):
                rejected = self.import_package(bad)
                self.assertEqual(rejected.status_code, 400, rejected.text)
                detail = rejected.json()["detail"]
                self.assertEqual(detail["error_code"], "package_invalid")
                self.assertEqual(detail["params"]["reason"],
                                 "manifest_field_invalid")
                self.assertEqual(detail["params"]["field"], field)

    def test_trace_import_endpoints_reject_structured(self):
        payload = self._prepare()
        too_new = rezip(payload, lambda manifest: manifest.update({"min_reader": 3}))
        for path, form in (
            (f"/api/tasks/{self.task_id}/trace/imports/preview", None),
            (f"/api/tasks/{self.task_id}/trace/imports/commit",
             {"preview_sha256": "0" * 64, "actor_aliases": "{}"}),
        ):
            data = dict(form or {})
            with self.subTest(path=path):
                response = self.client.post(
                    path, data=data,
                    files={"package": ("pkg.zip", too_new, "application/zip")},
                    headers=self.headers)
                self.assertEqual(response.status_code, 400, response.text)
                body = response.json()["detail"]
                self.assertEqual(body.get("error_code"), "invalid_trace_package",
                                 "任务包不得被轨迹入口放行，且必须是结构化错误")


# ---------------------------------------------------------------------------
# 6. originals_state 计数与未知
# ---------------------------------------------------------------------------

class OriginalsStateTests(Base):
    def test_removed_counted_after_cleanup(self):
        self.new_task()
        self.seed_file_meta(["available", "available", "cleanup_pending"])
        manifest = zip_manifest(self.export_package())
        self.assertEqual(manifest["originals_state"],
                         {"available": 2, "missing": 0, "cleanup_pending": 1,
                          "removed": 0, "total": 3})
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            conn.execute(
                "UPDATE workflow_import_file_meta SET archive_state='removed'"
                " WHERE archive_state='available' AND file_index=0")
        manifest = zip_manifest(self.export_package())
        self.assertEqual(manifest["originals_state"],
                         {"available": 1, "missing": 0, "cleanup_pending": 1,
                          "removed": 1, "total": 3})

    def test_missing_table_is_null_not_zero(self):
        self.new_task(migrate=False)
        manifest = zip_manifest(self.export_package())
        self.assertIsNone(manifest["originals_state"],
                          "表不存在 = 未知 = null，不得伪 0")
        self.assertEqual(manifest["data_version"], 1)
        self.assertEqual(manifest["schema_versions"][0]["workflow_migrations"],
                         None, "无版本表 = 未知 = null")


# ---------------------------------------------------------------------------
# 7. 预览/清点响应与包内清单逐项一致
# ---------------------------------------------------------------------------

class PreflightMatchesManifestTests(Base):
    def test_inventory_fields_equal_manifest_fields(self):
        self.new_task()
        self.make_composite()
        self.seed_file_meta(["available", "removed"])
        preflight = self.client.get(
            f"/api/tasks/{self.task_id}/package/preflight?include_pdfs=false",
            headers=self.headers)
        self.assertEqual(preflight.status_code, 200, preflight.text)
        body = preflight.json()
        manifest = zip_manifest(self.export_package())
        for field in ("data_version", "min_reader", "schema_versions",
                      "originals_state"):
            self.assertEqual(body[field], manifest[field], field)


if __name__ == "__main__":
    unittest.main()
