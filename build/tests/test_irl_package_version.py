# -*- coding: utf-8 -*-
"""IRL-1 B4-P｜任务包清单的数据版本、最低读取器与原件实际状态。

任务书 §3.3 七条：
1. 只有旧布局库 → data_version=1/min_reader=1；旧读取器三条 SQL 对包内库
   副本一切正常。
2. 复合布局任务 → data_version=2/min_reader=2；旧读取器危险做成证据：
   ``INSERT … ON CONFLICT(zotero_key)`` 报错、``DELETE … WHERE zotero_key=?``
   删掉该报告在所有研究里的关联；升级备份文件不进包。
3. 往返：导出（v2）→ 导入布局保持复合；旧清单（无两字段）→ 接受；
   ``min_reader=4`` → 409 ``package_requires_newer_reader`` 且目标目录零写入
   （读取器升到 3 起，``min_reader=3`` 的包照常接受——那是「来源记录不存
   副本」格式自己的门槛）。
4. 字段不合法 → 结构化 4xx；trace 导入预览/提交入口对这类包也结构化拒绝
   （另两个调用点属 research_trace_export 的轨迹包校验器，任务包到不了，
   见阶段报告）。
5. 混合（复合 + 旧布局）→ 2。
6. ``originals_state``：清理一个原件后 removed 计 1；无该表 → null。
7. 预览/清点响应与包内清单的这几个字段逐项相同。

复审整改（D1-63/D1-64）：``workflow_migrations.version`` 非整数 → 该成员
版本列表如实 null，导出/预览/导入全程不 500；有效最低读取器 =
``max(min_reader 缺省 1, data_version 缺省 1)``，不超过当前读取器版本即
接受（读取器 3 起：dv=2/3 缺 min_reader → 接受、dv=4 缺 min_reader →
409）；``absent`` 布局补断言；零写入断言升级为 ``tasks_root`` 全树
``(相对路径, mtime_ns)`` 快照比较。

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

    def task_tree_snapshot(self) -> list[tuple[str, int]]:
        """``tasks_root`` 全树快照（相对路径 + mtime_ns），零写入断言用。

        比数任务目录个数更粗 offenders 也逃不掉：任何新增/改动路径
        （含散文件）都会改变快照。相对路径统一正斜杠。
        """
        root = Path(tasks_mod.tasks_root(DATA_DIR))
        if not root.is_dir():
            return []
        return sorted((p.relative_to(root).as_posix(), p.stat().st_mtime_ns)
                      for p in root.rglob("*"))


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
        # B4b-1：清单现在**总是**带 snapshot_ids（无冻结快照 → 空字典，不是
        # 缺键也不是 null）。B4-P 的旧钉「不在清单里」随本阶段落地改为等值
        # 空集——不是放宽，是把「该字段由 B4 主体加」换成具体取值。
        self.assertEqual(manifest["snapshot_ids"], {})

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
# 3. 往返 / 旧清单 / min_reader 高于读取器的零写入拒绝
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

    def test_min_reader_three_is_accepted(self):
        """读取器升到 3：「来源记录不存副本」格式的门槛（min_reader=3）能导。"""
        self.new_task()
        payload = self.export_package()
        marked = rezip(payload, lambda manifest: manifest.update({"min_reader": 3}))
        imported = self.import_package(marked)
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertNotEqual(imported.json()["task_id"], self.task_id)

    def test_min_reader_four_rejected_before_any_write(self):
        self.new_task()
        self.make_composite()
        payload = self.export_package()
        too_new = rezip(payload, lambda manifest: manifest.update({"min_reader": 4}))
        before = self.task_tree_snapshot()

        rejected = self.import_package(too_new)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        detail = rejected.json()["detail"]
        self.assertEqual(detail["error_code"], "package_requires_newer_reader")
        self.assertEqual(detail["params"],
                         {"min_reader": 4, "reader_version": 3})

        preflight = self.client.post(
            "/api/tasks/import-package/preflight",
            files={"package": ("pkg.zip", too_new, "application/zip")},
            headers=self.headers)
        self.assertEqual(preflight.status_code, 409, preflight.text)
        self.assertEqual(preflight.json()["detail"]["error_code"],
                         "package_requires_newer_reader")

        self.assertEqual(self.task_tree_snapshot(), before,
                         "目标目录零写入（全树快照：相对路径 + mtime_ns）")
        root = tasks_mod.tasks_root(DATA_DIR)
        leftovers = [p.name for p in root.iterdir()
                     if p.name.startswith(".import-")]
        self.assertEqual(leftovers, [], "不得留下导入临时目录")

    def test_data_version_two_without_min_reader_is_accepted(self):
        """D1-64（纯 max）：dv=2 缺 min_reader → 有效门槛 2 ≤ 读取器 3 → 接受。"""
        self.new_task()
        self.make_composite(two_studies=True)
        payload = self.export_package()

        def strip_min_reader(manifest):
            manifest.pop("min_reader", None)

        sneaky = rezip(payload, strip_min_reader)
        self.assertEqual(zip_manifest(sneaky)["data_version"], 2)
        imported = self.import_package(sneaky)
        self.assertEqual(imported.status_code, 200, imported.text)
        new_db = (tasks_mod.tasks_root(DATA_DIR) / imported.json()["task_id"]
                  / f"{self.owner_slug}.db")
        self.assertEqual(pk_columns(new_db), ["study_id", "zotero_key"],
                         "复合布局必须原样保留")

    def test_data_version_four_without_min_reader_is_rejected(self):
        """D1-64（纯 max）：dv=4 缺 min_reader → 有效门槛 4 > 读取器 3 → 409。

        （读取器还是 2 时这条钉的是 dv=3；升到 3 后 dv=3 缺 min_reader 的
        有效门槛 3 ≤ 3，按同一句 max 语义照常接受，钉子随门槛抬到 4。）
        """
        self.new_task()
        self.make_composite()
        payload = self.export_package()

        def bump_and_strip(manifest):
            manifest["data_version"] = 4
            manifest.pop("min_reader", None)

        sneaky = rezip(payload, bump_and_strip)
        before = self.task_tree_snapshot()
        rejected = self.import_package(sneaky)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        detail = rejected.json()["detail"]
        self.assertEqual(detail["error_code"], "package_requires_newer_reader")
        self.assertEqual(detail["params"], {"min_reader": 4, "reader_version": 3})
        self.assertEqual(self.task_tree_snapshot(), before,
                         "409 拒绝时目标目录零写入（全树快照）")

    def test_data_version_one_without_min_reader_is_accepted(self):
        """D1-64 反向：dv=1 且缺 min_reader → 有效门槛仍是 1，照常接受。"""
        self.new_task()
        payload = self.export_package()

        def strip_min_reader(manifest):
            manifest.pop("min_reader", None)

        imported = self.import_package(rezip(payload, strip_min_reader))
        self.assertEqual(imported.status_code, 200, imported.text)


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
        too_new = rezip(payload, lambda manifest: manifest.update({"min_reader": 4}))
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
# 5a. 损坏库：workflow_migrations.version 非整数 → 该成员如实 null，
#     导出/预览/导入全程不得 500（D1-63，可经导入落盘的形态）
# ---------------------------------------------------------------------------

class CorruptMigrationVersionTests(Base):
    def _corrupt_versions(self) -> None:
        """把版本表换成 TEXT 列并塞非整数版本号（复审复现 A 的形态）。"""
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            conn.execute("ALTER TABLE workflow_migrations RENAME TO _mig_old")
            conn.execute("CREATE TABLE workflow_migrations"
                         "(version TEXT PRIMARY KEY, applied_at TEXT)")
            conn.execute("INSERT INTO workflow_migrations VALUES ('v9', 'x')")
            conn.execute("DROP TABLE _mig_old")

    def test_non_integer_migration_versions_are_unknown_not_500(self):
        self.new_task()
        self._corrupt_versions()
        payload = self.export_package()
        manifest = zip_manifest(payload)
        self.assertIsNone(manifest["schema_versions"][0]["workflow_migrations"],
                          "非整数版本号 → 无法确信列表 → 如实按未知报 null")
        self.assertEqual(manifest["data_version"], 1,
                         "布局判定不受版本表损坏影响")
        preflight = self.client.get(
            f"/api/tasks/{self.task_id}/package/preflight?include_pdfs=false",
            headers=self.headers)
        self.assertEqual(preflight.status_code, 200, preflight.text)
        self.assertIsNone(
            preflight.json()["schema_versions"][0]["workflow_migrations"],
            "预览与导出同口径（null）")
        imported = self.import_package(payload)
        self.assertEqual(imported.status_code, 200,
                         "含损坏版本表成员的包导入也不得 500")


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

    def test_absent_review_reports_layout_is_reported(self):
        """缺 review_reports 表 → layout 如实 ``absent``（D1 复审建议 4）。

        不得被算成 ``composite``（M1）或塌成 ``single``（M7）；absent 不含
        复合键语义，不得抬升 data_version。
        """
        self.new_task()
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            conn.execute("DROP TABLE review_reports")
        manifest = zip_manifest(self.export_package())
        entry = manifest["schema_versions"][0]
        self.assertEqual(entry["review_reports_layout"], "absent")
        self.assertEqual(entry["workflow_migrations"],
                         migration_versions(self.owner_db),
                         "迁移表仍在时版本列表保持升序整数列表")
        self.assertEqual(manifest["data_version"], 1,
                         "absent 不得抬成 v2")
        self.assertEqual(manifest["min_reader"], 1)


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
