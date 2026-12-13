# -*- coding: utf-8 -*-
"""来源记录格式标记：新格式的库导出的任务包，老版本读取器会明确拒收。

新版本把已激活来源记录的两份大 JSON 副本清空（激活那一刻写空、压缩作业
一块一块清空）；老版本程序打开这样的库有四个功能会报错。所以：

- 真的清空过副本的库在 ``meta`` 表里记一个标记（``source_record_format``），
  只升不降；老格式的库没有标记。
- 导出任务包时读标记：有 → 清单 ``min_reader = max(data_version, 标记)``；
  ``data_version``（筛选报告表布局）一个字不动；没有标记的库清单和以前
  一字不差（用「把标记读取打桩成没有再导一遍」逐字节比）。
- 本程序读取器版本升到 3：``min_reader=3`` 的包能导回去（往返后标记还在、
  两列还是空串、记录逐项相同）；``min_reader=4`` → 409
  ``package_requires_newer_reader``、目标目录零写入。

走真实接口（导入、任务包导出/导入/预览）和产品自己的函数（标记模块、压缩
作业）。开关开着导入激活用 ``mock.patch.object`` 包住导入那一下；断言都在
默认开关下跑。全部合成数据、隔离临时目录。
运行：``pytest build/tests/test_218_source_record_format.py -q``。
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
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_slim10a_format_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_imports as imports_mod  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import source_record_compaction as compaction  # noqa: E402
from coscreen import source_record_format  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from custom_backend import task_package_api  # noqa: E402


def tearDownModule():
    _FIXTURE.cleanup()


def _ris(title: str, key: str, doi: str, abstract: str | None = None) -> bytes:
    lines = ["TY  - JOUR", "TI  - " + title, "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Journal of Synthetic Reports", "ID  - " + key, "DO  - " + doi]
    if abstract:
        lines.insert(2, "AB  - " + abstract)
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def _files() -> list[tuple[str, bytes, str]]:
    """两条互不相同的文献 + 一条与第一条同 DOI 的跨文件重复（保持暂存）。"""
    file_a = b"".join([
        _ris("Calcium signalling in synthetic glial cultures", "jrslim-a1",
             "10.9999/fmt.x1"),
        _ris("Barium uptake in synthetic root sections", "jrslim-b2", "10.9999/fmt.x2"),
        _ris("Cryogenic enzymatic pathways in curated bioassays", "jrslim-c3",
             "10.9999/fmt.x3"),
    ])
    file_b = b"".join([
        _ris("Calcium signalling in synthetic glial cultures", "jrslim-a5",
             "10.9999/fmt.x1"),
        _ris("Delta-lineage fibroblast atlas of synthetic marrow", "jrslim-d6",
             "10.9999/fmt.x6"),
    ])
    return [("files", ("alpha.ris", file_a, "text/plain")),
            ("files", ("beta.ris", file_b, "text/plain"))]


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


def meta_value(db: Path, key: str = "source_record_min_reader"):
    with closing(sqlite3.connect(str(db))) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return None if row is None else row[0]


def record_shapes(db: Path) -> list[tuple]:
    with closing(sqlite3.connect(str(db))) as conn:
        rows = conn.execute(
            "SELECT staged_key, state, article_json='' FROM workflow_source_records "
            "ORDER BY staged_key").fetchall()
    return [tuple(row) for row in rows]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.account = cls._register()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @staticmethod
    def _register() -> dict:
        name = f"fmt-{uuid.uuid4().hex[:6]}"
        user = auth_mod.create_user(name, "Slim10a-Format-Marker-2026")
        return {"user": {"user_id": user["id"], "username": user["username"]},
                "headers": {"Authorization": "Bearer "
                            + auth_mod.create_access_token(user["id"], user["username"])}}

    @property
    def headers(self) -> dict:
        return self.account["headers"]

    @property
    def owner_slug(self) -> str:
        return tasks_mod.slugify_screener(self.account["user"]["username"])

    def new_task(self) -> None:
        created = self.client.post(
            "/api/tasks", json={"name": "fmt-" + uuid.uuid4().hex[:8]},
            headers=self.headers)
        self.assertEqual(created.status_code, 201, created.text)
        self.task_id = created.json()["task_id"]
        self.info = tasks_mod.find_task(self.task_id, main_mod.DATA_DIR)
        self.owner_db = self.info.dir / f"{self.owner_slug}.db"
        db_mod.init_db(self.owner_db)
        imports_mod.migrate(self.owner_db)

    def import_batch(self, *, stored: bool) -> dict:
        """导入两份文件。``stored`` 是激活写空开关的补丁值：True 激活写空。"""
        patcher = mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED",
                                    stored, create=True)
        patcher.start()
        try:
            response = self.client.post(
                "/api/tasks/%s/import-batch" % self.task_id, headers=self.headers,
                files=_files())
        finally:
            patcher.stop()
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def export_package(self) -> bytes:
        response = self.client.post(
            f"/api/tasks/{self.task_id}/package/export", json={"include_pdfs": False},
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.content

    def import_package(self, payload: bytes):
        return self.client.post(
            "/api/tasks/import-package",
            files={"package": ("pkg.zip", payload, "application/zip")},
            headers=self.headers)

    def preflight(self) -> dict:
        response = self.client.get(
            f"/api/tasks/{self.task_id}/package/preflight?include_pdfs=false",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def task_tree_snapshot(self) -> list[tuple[str, int]]:
        root = Path(tasks_mod.tasks_root(main_mod.DATA_DIR))
        if not root.is_dir():
            return []
        return sorted((p.relative_to(root).as_posix(), p.stat().st_mtime_ns)
                      for p in root.rglob("*"))

    def set_marker(self, value) -> None:
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                         ("source_record_min_reader", value))


class LegacyLibraryTests(Base):
    def test_legacy_library_has_no_marker_and_manifest_is_unchanged(self):
        """老格式的库（开关关着导入激活）：没有标记，清单和以前一字不差。"""
        self.new_task()
        self.import_batch(stored=False)
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            self.assertIsNone(source_record_format.stored_min_reader(conn),
                              "老格式的库不得有标记")
        self.assertIsNone(meta_value(self.owner_db))
        manifest = zip_manifest(self.export_package())
        self.assertEqual(manifest["data_version"], 1)
        self.assertEqual(manifest["min_reader"], manifest["data_version"],
                         "老格式的库：min_reader 和改动前一样跟着 data_version")
        # 把标记读取打桩成「没有」再导一遍：版本相关字段逐项相同——没有标记
        # 时导出走的正是与改动前相同的路径（整份清单里有每次导出都不同的
        # created_at 和成员 sha256，跨两次导出本来就比不了字节）。
        first = zip_manifest(self.export_package())
        with mock.patch.object(source_record_format, "stored_min_reader",
                               lambda conn: None):
            second = zip_manifest(self.export_package())
        for field in ("data_version", "min_reader", "schema_versions",
                      "originals_state", "snapshot_ids"):
            self.assertEqual(first[field], second[field], field)
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            stored_before = [tuple(row) for row in conn.execute(
                "SELECT staged_key, state FROM workflow_source_records "
                "ORDER BY staged_key")]
        self.assertEqual(record_shapes(self.owner_db),
                         [(key, state, False) for key, state in stored_before],
                         "老格式的库两列照旧存着内容")


class ActivationMarkerTests(Base):
    def test_activation_blanks_copies_and_marks_the_library(self):
        """开关开着导入激活：标记 = 3；导出的包 min_reader=3，data_version 不变。"""
        self.new_task()
        summary = self.import_batch(stored=True)
        self.assertGreater(summary["activated_new"], 0, summary)
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            self.assertEqual(source_record_format.stored_min_reader(conn), 3)
        self.assertEqual(meta_value(self.owner_db), "3")
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            blanks = conn.execute(
                "SELECT COUNT(*) FROM workflow_source_records "
                "WHERE state='active' AND article_json='' AND original_json=''").fetchone()[0]
        self.assertGreater(blanks, 0, "夹具前提：激活写空了至少一条")
        manifest = zip_manifest(self.export_package())
        self.assertEqual(manifest["min_reader"], 3)
        self.assertEqual(manifest["data_version"], 1, "data_version 不得被标记抬动")
        self.assertEqual(self.preflight()["min_reader"], 3,
                         "预览/清点与整包导出同一个函数")


class CompactionMarkerTests(Base):
    def _legacy_library(self) -> None:
        self.new_task()
        self.import_batch(stored=False)

    def test_compaction_marks_a_library_it_actually_cleared(self):
        self._legacy_library()
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            self.assertIsNone(source_record_format.stored_min_reader(conn),
                              "夹具前提：压之前没有标记")
        result = compaction.compact_source_records(self.owner_db)
        self.assertGreater(result["cleared_article_json"], 0, result)
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            self.assertEqual(source_record_format.stored_min_reader(conn), 3)

    def test_compaction_of_an_all_mismatched_library_marks_nothing(self):
        self._legacy_library()
        # 让每条已激活记录的现建都对不上：文献行题名全体改掉（一列都不清）。
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            conn.execute("UPDATE articles SET title = title || ' (changed)'")
        result = compaction.compact_source_records(self.owner_db)
        self.assertEqual((result["cleared_article_json"], result["cleared_original_json"]),
                         (0, 0), result)
        self.assertGreater(result["mismatched"], 0, result)
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            self.assertIsNone(source_record_format.stored_min_reader(conn),
                              "一条都清不了：不得标记")
        self.assertIsNone(meta_value(self.owner_db))


class MarkerSemanticsTests(Base):
    def test_marker_only_goes_up(self):
        self.new_task()
        self.set_marker("9")
        with closing(sqlite3.connect(str(self.owner_db))) as conn, conn:
            source_record_format.mark_new_format(conn)
        self.assertEqual(meta_value(self.owner_db), "9",
                         "库里已有更大的值：标记不得降回 3")

    def test_broken_marker_value_is_treated_as_absent(self):
        self.new_task()
        self.import_batch(stored=False)
        self.set_marker("not-a-number")
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            self.assertIsNone(source_record_format.stored_min_reader(conn),
                              "值不是整数 → 当作没有标记")
        manifest = zip_manifest(self.export_package())
        self.assertEqual(manifest["min_reader"], manifest["data_version"],
                         "坏标记：导出不失败，按没有标记算")

    def test_module_min_reader_matches_the_package_reader_version(self):
        self.assertEqual(source_record_format.MIN_READER,
                         task_package_api.PACKAGE_READER_VERSION)


class RoundtripTests(Base):
    def test_min_reader_three_package_roundtrips(self):
        """min_reader=3 的包导进本程序：成功，标记还在、两列还是空、记录逐项相同。"""
        self.new_task()
        self.import_batch(stored=True)
        payload = self.export_package()
        self.assertEqual(zip_manifest(payload)["min_reader"], 3)
        imported = self.import_package(payload)
        self.assertEqual(imported.status_code, 200, imported.text)
        new_task_id = imported.json()["task_id"]
        self.assertNotEqual(new_task_id, self.task_id)
        new_db = (tasks_mod.tasks_root(main_mod.DATA_DIR) / new_task_id
                  / f"{self.owner_slug}.db")
        self.assertTrue(new_db.is_file())
        with closing(sqlite3.connect(str(new_db))) as conn:
            self.assertEqual(source_record_format.stored_min_reader(conn), 3,
                             "导入后的库里标记还在")
        self.assertEqual(record_shapes(new_db), record_shapes(self.owner_db),
                         "导入后的记录（键、状态、两列是否空串）逐项相同")
        with closing(sqlite3.connect(str(new_db))) as conn:
            new_articles = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        with closing(sqlite3.connect(str(self.owner_db))) as conn:
            old_articles = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        self.assertEqual(new_articles, old_articles)

    def test_min_reader_four_package_is_rejected_with_zero_writes(self):
        self.new_task()
        self.import_batch(stored=True)
        payload = self.export_package()
        self.assertEqual(zip_manifest(payload)["min_reader"], 3,
                         "夹具前提：新格式库导出的包 min_reader=3")
        too_new = rezip(payload, lambda manifest: manifest.update({"min_reader": 4}))
        before = self.task_tree_snapshot()
        rejected = self.import_package(too_new)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        detail = rejected.json()["detail"]
        self.assertEqual(detail["error_code"], "package_requires_newer_reader")
        self.assertEqual(detail["params"], {"min_reader": 4, "reader_version": 3})
        self.assertEqual(self.task_tree_snapshot(), before,
                         "409 拒绝时目标目录零写入")


if __name__ == "__main__":
    unittest.main()
