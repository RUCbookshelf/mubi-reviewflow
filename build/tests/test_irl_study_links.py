# -*- coding: utf-8 -*-
"""IRL-1 B3a｜研究报告关系（一份报告多项研究 / 一项研究多份报告）。

覆盖任务书 §4 的 12 项：L01/L04 结构、旧布局惰性升级、读不触发升级、
持锁备份、并发首次保存、失败即关闭与可重试、升级失败后的 503、
``scope``、``include_archived``、``migrate_overlong_keys`` 复合键（在
``test_r7_mm6_key_migration.py`` 补）、PRISMA multimap。

全部合成数据、临时任务目录、真实 HTTP 端点与真实 SQLite 断言。
运行：``pytest build/tests/test_irl_study_links.py -q``。
"""
from __future__ import annotations

import gc
import hashlib
import importlib
import json
import os
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_b3a_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_identity as identity_mod  # noqa: E402
from coscreen import review_imports as store_mod  # noqa: E402
from coscreen import review_report_links as links_mod  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

WORKTREE = str(Path(__file__).resolve().parents[2])


def tearDownModule():
    _FIXTURE.cleanup()


# ---------------------------------------------------------------------------
# 共用夹具
# ---------------------------------------------------------------------------

_CHECKPOINT_SQL = "PRAGMA wal_checkpoint(TRUNCATE)"


def checkpoint(db: str | Path) -> None:
    with closing(sqlite3.connect(str(db), timeout=15)) as conn:
        conn.execute(_CHECKPOINT_SQL)


def file_hash(db: str | Path) -> str:
    checkpoint(db)
    return hashlib.sha256(Path(db).read_bytes()).hexdigest()


def pk_columns(db: str | Path) -> list[str]:
    with closing(sqlite3.connect(str(db))) as conn:
        rows = conn.execute("PRAGMA table_info(review_reports)").fetchall()
    return [row[1] for row in sorted(rows, key=lambda row: row[5]) if row[5] > 0]


def table_columns(db: str | Path, table: str) -> list[str]:
    with closing(sqlite3.connect(str(db))) as conn:
        return [row[1] for row in conn.execute(
            "SELECT * FROM pragma_table_info(?)", (table,)).fetchall()]


def legacy_db(tmp: str | Path, keys=("R1", "R2", "R3", "R4"),
              studies=(("S1", "Study 1"), ("S2", "Study 2")),
              pairs=(("R1", "S1"), ("R2", "S2"))) -> str:
    """基线单键布局：``db.init_db`` 不改（db.py 零改动）→ 单键 DDL + 数据。"""
    db = str(Path(tmp) / f"legacy-{uuid.uuid4().hex[:8]}.db")
    db_mod.init_db(db)
    db_mod.upsert_articles(db, [Article(zotero_key=key, title=f"Report {key}")
                                for key in keys], [])
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        for study_id, label in studies:
            conn.execute("INSERT INTO review_studies(id,label) VALUES(?,?)",
                         (study_id, label))
        for key, study_id in pairs:
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES(?,?)",
                         (key, study_id))
    return db


def backup_path(db: str | Path) -> Path:
    path = Path(db)
    return path.with_name(path.name + ".pre-review-reports-composite.bak")


def backup_rows(db: str | Path) -> list[tuple[str, str]]:
    path = backup_path(db)
    with closing(sqlite3.connect(str(path))) as conn:
        return conn.execute(
            "SELECT zotero_key,study_id FROM review_reports ORDER BY study_id,zotero_key"
        ).fetchall()


def backup_usable(db: str | Path) -> bool:
    path = backup_path(db)
    if not path.is_file():
        return False
    with closing(sqlite3.connect(str(path))) as conn:
        tables = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        quick = conn.execute("PRAGMA quick_check").fetchone()
    return tables > 0 and bool(quick) and quick[0] == "ok"


def _child_env(db: str, **extra: str) -> dict:
    env = dict(os.environ)
    env.update(extra)
    env["B3A_DB"] = db
    return env


_CHILD_PAUSE = r'''
import os, sys, time
sys.path.insert(0, sys.argv[1])
from coscreen import review_analysis as analysis
from coscreen import review_report_links as rrl

db = os.environ["B3A_DB"]
marker = os.environ.get("B3A_MARKER")
release = os.environ.get("B3A_RELEASE")
study = os.environ.get("B3A_STUDY", "S1")
label = os.environ.get("B3A_LABEL", "Study 1")
reports = [item for item in os.environ.get("B3A_REPORTS", "R1,R2").split(",") if item]

if marker:
    original = rrl._verified_backup
    def paused(path):
        result = original(path)
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("backed-up")
        deadline = time.time() + 90
        while not os.path.exists(release) and time.time() < deadline:
            time.sleep(0.02)
        return result
    rrl._verified_backup = paused

original_ensure = rrl.ensure_composite
outcome = {}
def wrapped(conn, *args, **kwargs):
    result = original_ensure(conn, *args, **kwargs)
    outcome.update(result)
    return result
rrl.ensure_composite = wrapped
analysis.save_study(db, study, label, reports)
print("child-ok upgraded=%s" % outcome.get("upgraded"))
'''


def _run_child(script: str, db: str, timeout: float = 90, **extra: str):
    return subprocess.Popen(
        [sys.executable, "-X", "utf8", "-I", "-B", "-c", script, WORKTREE],
        env=_child_env(db, **extra), stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)


def wait_for(path: Path, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            return
        time.sleep(0.02)
    raise AssertionError(f"marker not created: {path}")


class UserMixin:
    """建独立账号（直接走 auth 模块，避开 /register 的 5 次/分钟对端限流）。"""

    @classmethod
    def _register(cls, suffix: str) -> dict:
        from custom_backend import auth as auth_mod

        name = f"b3a-{suffix}-{uuid.uuid4().hex[:6]}"
        user = auth_mod.create_user(name, "B3a-Study-Links-2026")
        return {"user": {"user_id": user["id"], "username": user["username"]},
                "headers": {"Authorization": "Bearer " + auth_mod.create_access_token(
                    user["id"], user["username"])}}


class MigrationUnitTests(unittest.TestCase):
    """迁移机制：旧布局升级 / 读不升级 / 持锁备份 / 并发 / 失败重试。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3a_mig_")
        self.addCleanup(self.tmp.cleanup)

    # --- 3. 旧布局升级 -------------------------------------------------
    def test_legacy_layout_upgrades_on_first_save(self):
        db = legacy_db(self.tmp.name)
        with closing(sqlite3.connect(db)) as conn:
            original = conn.execute(
                "SELECT zotero_key,study_id FROM review_reports ORDER BY study_id,zotero_key"
            ).fetchall()
        self.assertEqual(pk_columns(db), ["zotero_key"])

        analysis.save_study(db, "S1", "Study 1", ["R1", "R3"],
                            links=[{"report_id": "R3", "role": "supplementary",
                                    "locator": "Table 2", "basis": "secondary report"}])

        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        self.assertIn("updated_at", table_columns(db, "review_studies"))
        with closing(sqlite3.connect(db)) as conn:
            rows = conn.execute(
                "SELECT zotero_key,study_id FROM review_reports ORDER BY study_id,zotero_key"
            ).fetchall()
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(sorted(rows), sorted(original + [("R3", "S1")]))
        self.assertTrue(backup_usable(db), "升级备份必须存在且可校验")
        self.assertEqual(sorted(backup_rows(db)), sorted(original),
                         "备份必须等于迁移前已提交状态")
        with closing(sqlite3.connect(str(backup_path(db)))) as conn:
            rows = conn.execute("PRAGMA table_info(review_reports)").fetchall()
            backup_pk = [row[1] for row in sorted(rows, key=lambda row: row[5]) if row[5] > 0]
        self.assertEqual(backup_pk, ["zotero_key"], "备份必须是旧布局")

    def test_second_save_does_no_structural_write(self):
        db = legacy_db(self.tmp.name)
        analysis.save_study(db, "S1", "Study 1", ["R1", "R3"])
        checkpoint(db)
        before = file_hash(db)
        with closing(sqlite3.connect(db)) as conn:
            before_schema_version = conn.execute("PRAGMA schema_version").fetchone()[0]
            before_objects = conn.execute(
                "SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        # 固定时间戳：只验证「不做结构写入/不翻行」，不测时间语义。
        with mock.patch.object(analysis, "_utc_now", return_value="2026-01-01T00:00:00+00:00"):
            analysis.save_study(db, "S1", "Study 1", ["R1", "R3"])
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute("PRAGMA schema_version").fetchone()[0],
                             before_schema_version)
            self.assertEqual(conn.execute(
                "SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall(),
                before_objects)
        self.assertEqual(file_hash(db), before, "二次保存不得改动库文件字节")

    # --- 4. 读不触发升级 ------------------------------------------------
    def test_read_paths_do_not_upgrade_or_write(self):
        db = legacy_db(self.tmp.name)
        coding = importlib.import_module("coscreen.coding")
        advanced = importlib.import_module("coscreen.advanced_analysis")
        rob_storage = importlib.import_module("coscreen.rob_storage")
        dim_a = coding.add_dimension(db, "Design", "text", [])
        dim_b = coding.add_dimension(db, "Setting", "text", [])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("INSERT INTO coding_values(dimension_id,zotero_key,value,updated_at) "
                         "VALUES(?,?,?,?)", (dim_a, "R1", "RCT", "t"))
            conn.execute("INSERT INTO coding_values(dimension_id,zotero_key,value,updated_at) "
                         "VALUES(?,?,?,?)", (dim_b, "R1", "school", "t"))
            conn.execute("INSERT INTO fulltexts(zotero_key,filename,path,sha256,n_pages,added_at) "
                         "VALUES('R1','r1.pdf','pdfs/r1.pdf','x',1,'t')")
            # 只有已挂研究的 R1/R2 纳入；R3/R4 无关联但有终局排除（研究数可定）。
            for key in ("R1", "R2", "R3", "R4"):
                decision = "include" if key in ("R1", "R2") else "exclude"
                conn.execute("INSERT INTO decisions(zotero_key,decision,screened_at,updated_at) "
                             "VALUES(?,?,'t','t')", (key, decision))
                conn.execute("INSERT INTO stage2_decisions"
                             "(zotero_key,decision,screened_at,updated_at) "
                             "VALUES(?,?,'t','t')", (key, decision))
        checkpoint(db)
        before = file_hash(db)

        self.assertEqual([item["id"] for item in analysis.list_studies(db)], ["S1", "S2"])
        self.assertEqual(len(analysis.list_studies(db, include_archived=False)), 2)
        with closing(workflow.connect(db)) as conn:
            analysis._linked(conn, "S1", "R1")
            with self.assertRaises(ValueError):
                analysis._linked(conn, "S1", "R2")
            self.assertEqual(rob_storage._check_links(
                conn, {"study_id": "S1", "source": {"report_id": "R1"},
                       "result_links": []}), [])
        summary = analysis.coding_summary(db, dim_a)
        self.assertEqual(summary["n_studies"], 2)
        self.assertIn("counts", summary)
        cross = analysis.coding_cross_tab(db, dim_a, dim_b)
        self.assertEqual(cross["n_studies"], 2)
        self.assertEqual(advanced._characteristics(
            db, [{"study_id": "S1"}], dim_a), {"S1": "RCT"})
        from types import SimpleNamespace
        from custom_backend.prisma_task_metrics import summary as prisma_summary
        ctx = SimpleNamespace(owner_db=Path(db), actor_db=Path(db),
                              task_kind="personal", can_manage=True)
        fields = prisma_summary(ctx, "reviewer")["fields"]
        self.assertEqual(fields["studies_included"], 2)

        self.assertEqual(file_hash(db), before, "读路径不得改动库文件")
        self.assertEqual(pk_columns(db), ["zotero_key"], "读路径不得升级布局")
        self.assertFalse(backup_path(db).exists(), "读路径不得取备份")

    # --- 5. 持锁备份 ----------------------------------------------------
    def test_backup_is_taken_while_holding_write_lock(self):
        db = legacy_db(self.tmp.name, keys=("R1", "R2", "R3", "R4"),
                       studies=(("S1", "Study 1"), ("S2", "Study 2"), ("S3", "Study 3")),
                       pairs=(("R1", "S1"), ("R2", "S2")))
        marker = Path(self.tmp.name) / "backup.done"
        release = Path(self.tmp.name) / "release"
        child = _run_child(_CHILD_PAUSE, db, B3A_MARKER=str(marker),
                           B3A_RELEASE=str(release), B3A_REPORTS="R1,R2")
        try:
            wait_for(marker)
            # 备份已完成、迁移尚未提交：此时另一写者必须被写锁挡在门外。
            self.assertEqual(sorted(backup_rows(db)), [("R1", "S1"), ("R2", "S2")],
                             "锁前已提交的全部写入必须在备份里")
            blocked = None
            try:
                with closing(sqlite3.connect(db, timeout=0.2)) as other:
                    other.execute("PRAGMA foreign_keys=ON")
                    other.execute("BEGIN IMMEDIATE")
                    other.execute("INSERT INTO review_reports(zotero_key,study_id) "
                                  "VALUES('R4','S3')")
                    other.commit()
            except sqlite3.OperationalError as exc:
                blocked = str(exc)
            self.assertIsNotNone(blocked, "持锁期间第二个写者必须被拒绝（不能被插在备份与迁移之间）")
            self.assertIn("lock", blocked.lower())
        finally:
            release.write_text("go", encoding="utf-8")
            out, err = child.communicate(timeout=120)
        self.assertEqual(child.returncode, 0, err)
        self.assertIn("child-ok", out)
        self.assertEqual(sorted(backup_rows(db)), [("R1", "S1"), ("R2", "S2")])
        with closing(sqlite3.connect(db)) as conn:
            self.assertNotIn(("R4", "S3"), conn.execute(
                "SELECT zotero_key,study_id FROM review_reports").fetchall(),
                "被拒绝的写入不得出现在迁移后")
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])

    # --- 6. 并发首次保存 ------------------------------------------------
    def test_two_processes_first_save_upgrades_once(self):
        db = legacy_db(self.tmp.name, keys=("R1", "R2"), studies=(("S1", "Study 1"),),
                       pairs=(("R1", "S1"),))
        first = _run_child(_CHILD_PAUSE, db, B3A_REPORTS="R1")
        second = _run_child(_CHILD_PAUSE, db, B3A_REPORTS="R1")
        out1, err1 = first.communicate(timeout=120)
        out2, err2 = second.communicate(timeout=120)
        self.assertEqual(first.returncode, 0, err1)
        self.assertEqual(second.returncode, 0, err2)
        upgrades = [out for out in (out1, out2) if "upgraded=True" in out]
        self.assertEqual(len(upgrades), 1,
                         f"两进程只能有一次真正升级（写锁内布局复检）：{out1!r} {out2!r}")
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        self.assertTrue(backup_usable(db))
        siblings = [p.name for p in Path(self.tmp.name).iterdir()
                    if p.name.startswith(Path(db).name + ".pre-review-reports-composite.bak")
                    and not p.name.endswith(".tmp")]
        self.assertEqual(len(siblings), 1, f"只应留一份备份：{siblings}")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM review_reports").fetchone()[0], 1)

    # --- 6b. 旧备份不得复用（B3a-C1 / D1-57）-----------------------------
    def test_stale_backup_replaced_not_reused(self):
        """旧备份 + 不同的旧布局库 → 升级后备份等于**该库**的升级前状态。

        库文件可能被换成另一个旧布局副本（用户恢复旧备份、任务包回读既有
        目录）；复用「已存在且可用」的旧备份会丢失本次升级真正的回退点。
        """
        db = legacy_db(self.tmp.name, keys=("A1", "A2"),
                       studies=(("SA", "Study A"),), pairs=(("A1", "SA"), ("A2", "SA")))
        analysis.save_study(db, "SA", "Study A", ["A1"])  # 首次升级：备份 = A
        with closing(sqlite3.connect(str(backup_path(db)))) as conn:
            self.assertEqual([row[0] for row in conn.execute(
                "SELECT zotero_key FROM articles ORDER BY 1")], ["A1", "A2"])
        # 把另一个旧布局库 B 放回同一路径（WAL/SHM 一并清掉再拷贝）。
        other = legacy_db(self.tmp.name, keys=("B1", "B2", "B3"),
                          studies=(("SB", "Study B"),),
                          pairs=(("B1", "SB"), ("B2", "SB"), ("B3", "SB")))
        checkpoint(other)
        for suffix in ("", "-wal", "-shm"):
            stale = Path(str(db) + suffix)
            if stale.exists():
                stale.unlink()
        shutil.copyfile(other, db)
        # 下一次写升级的是 B：备份必须替换为 B 的升级前内容（不再是 A）。
        analysis.save_study(db, "SB", "Study B", ["B1", "B2"])
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        self.assertTrue(backup_usable(db))
        with closing(sqlite3.connect(str(backup_path(db)))) as conn:
            self.assertEqual([row[0] for row in conn.execute(
                "SELECT zotero_key FROM articles ORDER BY 1")], ["B1", "B2", "B3"])
            self.assertEqual(sorted(conn.execute(
                "SELECT zotero_key,study_id FROM review_reports").fetchall()),
                [("B1", "SB"), ("B2", "SB"), ("B3", "SB")])
            self.assertEqual(links_mod.layout(conn), links_mod.LAYOUT_SINGLE,
                             "备份必须是 B 的旧布局升级前状态")

    def test_backup_verification_failure_keeps_old_file(self):
        """新备份校验失败：不得替换旧备份文件，本次升级失败（可重试）。"""
        db = legacy_db(self.tmp.name, keys=("A1", "A2"),
                       studies=(("SA", "Study A"),), pairs=(("A1", "SA"), ("A2", "SA")))
        analysis.save_study(db, "SA", "Study A", ["A1"])
        good_backup = backup_path(db).read_bytes()
        other = legacy_db(self.tmp.name, keys=("B1",),
                          studies=(("SB", "Study B"),), pairs=(("B1", "SB"),))
        checkpoint(other)
        for suffix in ("", "-wal", "-shm"):
            stale = Path(str(db) + suffix)
            if stale.exists():
                stale.unlink()
        shutil.copyfile(other, db)
        with closing(db_mod._connect(db)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            with mock.patch.object(links_mod, "_backup_usable", lambda path: False):
                with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                    links_mod.ensure_composite(conn, db)
            self.assertEqual(caught.exception.code, "library_upgrade_failed")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        # 旧备份文件原样保留（仍是可校验的 A 的升级前状态）；库仍是旧布局。
        self.assertEqual(backup_path(db).read_bytes(), good_backup)
        self.assertTrue(backup_usable(db))
        self.assertEqual(pk_columns(db), ["zotero_key"])
        # 重试（无注入）成功：升级完成，备份被替换为本次库的升级前状态。
        with closing(db_mod._connect(db)) as conn:
            links_mod.ensure_composite(conn, db)
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        with closing(sqlite3.connect(str(backup_path(db)))) as conn:
            self.assertEqual([row[0] for row in conn.execute(
                "SELECT zotero_key FROM articles ORDER BY 1")], ["B1"])

    # --- 7. 失败即关闭 + 可重试 -----------------------------------------
    def test_external_view_fails_closed_without_changes(self):
        db = legacy_db(self.tmp.name)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE VIEW b3a_probe_view AS "
                         "SELECT study_id,zotero_key FROM review_reports")
        before = file_hash(db)
        with closing(db_mod._connect(db)) as conn:
            with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                links_mod.ensure_composite(conn, db)
            self.assertEqual(caught.exception.code, "layout_conflict")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(file_hash(db), before, "布局冲突必须不改任何东西")
        self.assertEqual(pk_columns(db), ["zotero_key"])
        # 移除冲突后同一库可以升级（可重试）。
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("DROP VIEW b3a_probe_view")
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])

    def _assert_injected_failure_rolls_back(self, patch_target: str, replacement: str):
        db = legacy_db(self.tmp.name)
        with closing(sqlite3.connect(db)) as conn:
            before = conn.execute(
                "SELECT zotero_key,study_id FROM review_reports ORDER BY 1").fetchall()
        before_bytes = file_hash(db)
        with closing(db_mod._connect(db)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            with mock.patch.object(links_mod, patch_target, replacement):
                with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                    links_mod.ensure_composite(conn, db)
            self.assertEqual(caught.exception.code, "library_upgrade_failed")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1,
                             "失败后必须恢复 foreign_keys=ON")
        self.assertEqual(pk_columns(db), ["zotero_key"], "失败必须回滚到旧布局")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT zotero_key,study_id FROM review_reports ORDER BY 1").fetchall(), before)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertGreaterEqual(len(Path(db).read_bytes()), 1)
        # 下一次调用（未注入）可成功。
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        self.assertTrue(backup_usable(db))
        self.assertNotEqual(before_bytes, "")

    def test_copy_failure_rolls_back_and_retry_succeeds(self):
        self._assert_injected_failure_rolls_back(
            "_COPY_ROWS_SQL",
            "INSERT INTO review_reports_new(zotero_key,study_id) "
            "SELECT zotero_key,study_id FROM review_reports WHERE 0")

    def test_new_fk_violation_rolls_back(self):
        """拷贝步骤引入新外键违例：差量检查必须回滚（不得留悬挂研究引用）。"""
        db = legacy_db(self.tmp.name)
        with closing(sqlite3.connect(db)) as conn:
            before = conn.execute(
                "SELECT zotero_key,study_id FROM review_reports ORDER BY 1").fetchall()
        # 行数与去重对数都保持不变，只有外键悬空 → 只有差量外键检查能拦住它。
        injected = (
            "INSERT INTO review_reports_new(zotero_key,study_id) "
            "SELECT zotero_key,'NO-SUCH-STUDY' FROM review_reports")
        with closing(db_mod._connect(db)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            with mock.patch.object(links_mod, "_COPY_ROWS_SQL", injected):
                with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                    links_mod.ensure_composite(conn, db)
            self.assertEqual(caught.exception.code, "library_upgrade_failed")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(pk_columns(db), ["zotero_key"], "新增外键违例必须整体回滚")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT zotero_key,study_id FROM review_reports ORDER BY 1").fetchall(), before)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        # 下一次（无注入）可成功
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])

    def test_preexisting_dangling_link_survives_upgrade(self):
        """D1-61：差量检查按业务键比较，既存悬挂关联不被误判为新增。

        夹具：先删一行留 rowid 空洞，再把**洞后**的一行指到不存在的研究
        （``PRAGMA foreign_keys=OFF`` 下 UPDATE）。重建按扫描序重新分配
        rowid，悬挂行的 rowid 必变而业务键不变——只有业务键差量才知道它
        是**既存**的：升级成功、悬挂行原样保留；注入**新**悬挂仍回滚。
        """
        db = legacy_db(self.tmp.name,
                       pairs=(("R1", "S1"), ("R2", "S2"), ("R3", "S1")))
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("DELETE FROM review_reports WHERE zotero_key='R2'")
            conn.execute("UPDATE review_reports SET study_id='GHOST' "
                         "WHERE zotero_key='R3'")
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(),
                             [("review_reports", 3, "review_studies", 0)],
                             "夹具必须含一条既存悬挂（rowid=3，洞在 2）")
        with closing(db_mod._connect(db)) as conn:
            links_mod.ensure_composite(conn, db)
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(sorted(conn.execute(
                "SELECT zotero_key,study_id FROM review_reports").fetchall()),
                [("R1", "S1"), ("R3", "GHOST")],
                "既存悬挂行必须原样保留")
            check = conn.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual([row[:1] + row[2:] for row in check],
                             [("review_reports", "review_studies", 0)],
                             "既存悬挂保持一条，且不是新增")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        # 产品路径照常可写（悬挂行不被 503 拦死）。
        analysis.save_study(db, "S1", "Study 1", ["R1", "R3"])
        with closing(sqlite3.connect(db)) as conn:
            self.assertIn(("R3", "GHOST"), conn.execute(
                "SELECT zotero_key,study_id FROM review_reports").fetchall(),
                "保存不得顺带清理既存悬挂行")
        # 注入一条**新**悬挂（拷贝步骤把全部行指到不存在的研究）→ 仍回滚
        # （fresh 旧布局库：已复合的库在复检后直接返回，不会走拷贝）。
        db2 = legacy_db(self.tmp.name, pairs=(("R1", "S1"),))
        injected = (
            "INSERT INTO review_reports_new(zotero_key,study_id) "
            "SELECT zotero_key,'NO-SUCH-STUDY' FROM review_reports")
        with closing(db_mod._connect(db2)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            with mock.patch.object(links_mod, "_COPY_ROWS_SQL", injected):
                with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                    links_mod.ensure_composite(conn, db2)
        self.assertEqual(caught.exception.code, "library_upgrade_failed")

    def test_review_reports_history_table_is_not_a_conflict(self):
        """N-2：精确判定——名字沾边的无关表（``review_reports_history``）
        不得误判为布局冲突；真外键引用仍拒绝。"""
        db = legacy_db(self.tmp.name)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE review_reports_history("
                         "snapshot_id INTEGER PRIMARY KEY, taken_at TEXT NOT NULL)")
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"],
                         "无关表不得阻塞升级")
        # 负对照：别的表真有 REFERENCES review_reports → 仍 layout_conflict。
        db2 = legacy_db(self.tmp.name)
        with closing(sqlite3.connect(db2)) as conn, conn:
            conn.execute("CREATE TABLE review_reports_audit("
                         "report_id TEXT PRIMARY KEY REFERENCES review_reports(zotero_key))")
        with closing(db_mod._connect(db2)) as conn:
            with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                links_mod.ensure_composite(conn, db2)
        self.assertEqual(caught.exception.code, "layout_conflict")
        self.assertEqual(pk_columns(db2), ["zotero_key"])
        # N-2 残留：带引号标识符 / 多空白写法的真引用同样必须判冲突——
        # 漏判会让升级成功后 foreign_key_check 永久 mismatch（fail-open）。
        for ddl in ('CREATE TABLE review_reports_quoted('
                    'report_id TEXT PRIMARY KEY REFERENCES "review_reports"(zotero_key))',
                    'CREATE TABLE review_reports_spaced('
                    'report_id TEXT PRIMARY KEY REFERENCES  review_reports(zotero_key))',
                    'CREATE TABLE review_reports_backtick('
                    'report_id TEXT PRIMARY KEY REFERENCES [review_reports](zotero_key))'):
            db3 = legacy_db(self.tmp.name)
            with closing(sqlite3.connect(db3)) as conn, conn:
                conn.execute(ddl)
            with closing(db_mod._connect(db3)) as conn:
                with self.assertRaises(links_mod.ReviewReportsUpgradeError) as caught:
                    links_mod.ensure_composite(conn, db3)
            self.assertEqual(caught.exception.code, "layout_conflict",
                             f"引号/多空白式引用必须判冲突：{ddl[:60]}")
            self.assertEqual(pk_columns(db3), ["zotero_key"])

    def test_partial_composite_is_treated_as_single(self):
        """N-1：``layout()`` 的第二信号（附加列集合）——PK 已复合但缺
        ``role/locator/basis/effective_version`` 的半升级表仍判 single，
        升级重建补列；若只看主键信号（单信号变异），读/写路径直接抛
        ``no such column: role``。"""
        db = legacy_db(self.tmp.name, pairs=(("R1", "S1"),))
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("DROP TABLE review_reports")
            conn.execute("CREATE TABLE review_reports("
                         "zotero_key TEXT NOT NULL REFERENCES articles(zotero_key),"
                         "study_id TEXT NOT NULL REFERENCES review_studies(id),"
                         "PRIMARY KEY(study_id,zotero_key))")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) "
                         "VALUES('R1','S1')")
        with closing(db_mod._connect(db)) as conn:
            self.assertEqual(links_mod.layout(conn), links_mod.LAYOUT_SINGLE,
                             "半升级表必须仍判待升级（主键不是唯一信号）")
            links_mod.ensure_composite(conn, db)
            self.assertEqual(links_mod.layout(conn), links_mod.LAYOUT_COMPOSITE)
            items = links_mod.links(conn, "S1")
        self.assertEqual(items[0]["role"], "primary")
        self.assertEqual(items[0]["effective_version"], 1)
        analysis.save_study(db, "S1", "Study 1", ["R1"])
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])

    def test_index_failure_rolls_back_and_retry_succeeds(self):
        self._assert_injected_failure_rolls_back(
            "_CREATE_REPORT_INDEX_SQL", "CREATE INDEX ON no_such_table(zotero_key)")


class HttpMigrationTests(UserMixin, unittest.TestCase):
    """经真实 HTTP：升级失败 → 结构化 503；正常首次保存 → 迁移。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.account = cls._register("mig")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def _task(self) -> tuple[str, Path]:
        task = self.client.post("/api/tasks", json={"name": "b3a-" + uuid.uuid4().hex[:8]},
                                headers=self.account["headers"]).json()
        info = tasks_mod.find_task(task["task_id"], main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(self.account["user"]["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key="R1", title="Report 1"),
                                    Article(zotero_key="R2", title="Report 2")], [])
        return task["task_id"], db

    def test_failed_upgrade_returns_structured_503(self):
        task_id, db = self._task()
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','Study 1')")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('R1','S1')")
            conn.execute("CREATE VIEW b3a_http_view AS SELECT zotero_key FROM review_reports")
        before = file_hash(db)
        result = self.client.post(
            f"/api/tasks/{task_id}/analysis/studies",
            json={"id": "S1", "label": "Study 1", "reports": ["R1", "R2"]},
            headers=self.account["headers"])
        self.assertEqual(result.status_code, 503, result.text)
        detail = result.json()["detail"]
        self.assertEqual(detail["error_code"], "storage_unavailable")
        self.assertEqual(detail["params"]["reason"], "layout_conflict")
        self.assertFalse(detail["retryable"],
                         "layout_conflict 须人工移除冲突对象，不可自动恢复（N-3）")
        self.assertEqual(file_hash(db), before, "失败的写入不得改动库")
        self.assertEqual(pk_columns(db), ["zotero_key"])

    def test_first_http_save_upgrades_and_surfaces_context(self):
        task_id, db = self._task()
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','Study 1')")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('R1','S1')")
        result = self.client.post(
            f"/api/tasks/{task_id}/analysis/studies",
            json={"id": "S1", "label": "Study 1", "reports": ["R1", "R2"],
                  "links": [{"report_id": "R2", "role": "supplementary",
                             "locator": "p.7", "basis": "follow-up"}]},
            headers=self.account["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(pk_columns(db), ["study_id", "zotero_key"])
        body = self.client.get(f"/api/tasks/{task_id}/analysis/studies",
                               headers=self.account["headers"]).json()
        self.assertEqual(body["scope"], "personal")
        self.assertTrue(body["context_version"])
        study = body["studies"][0]
        self.assertEqual(sorted(study["reports"]), ["R1", "R2"])
        by_report = {item["report_id"]: item for item in study["links"]}
        self.assertEqual(by_report["R2"]["role"], "supplementary")
        self.assertEqual(by_report["R2"]["locator"], "p.7")
        self.assertEqual(by_report["R1"]["role"], "primary")


class LegacyContextVersionTests(UserMixin, unittest.TestCase):
    """D1-60：legacy（无属主记录）任务首次读取不得 500，``context_version`` 口径按模式。

    **本文件不设 ``REVIEWFLOW_MODE``**（续作 §3）：整目录跑时本文件可能处在前
    序模块留下的 server 模式下。产品在 server 模式下对 legacy（无协作属主
    记录）任务的写入 / 协作类请求一律 409 fail-closed
    ``collaboration_owner_unset``（``main.py`` 的全局闸门）；desktop 模式下这类
    任务照旧可读。两种模式共同的硬不变量是**绝不 5xx**。

    desktop：只有 ``task.json`` 的 legacy 任务第一次 ``GET /analysis/studies``
    时筛选库尚不存在：``context()`` legacy 分支不建库、``_connect`` 只建分析域
    schema（无 ``workflow_state``）→ ``context_version`` 如实 null（修前抛
    ``no such table`` → 500；不得给静默空串）。
    """

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.account = cls._register("legacy")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @staticmethod
    def _server_mode() -> bool:
        return os.environ.get("REVIEWFLOW_MODE") == "server"

    def assert_legacy_read_blocked_by_mode(self, response) -> None:
        """server 下 legacy 任务被协作属主闸门拦成 409；绝不 5xx。"""
        self.assertLess(response.status_code, 500, response.text)
        if self._server_mode():
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["error_code"],
                             "collaboration_owner_unset", response.text)

    def _legacy_task(self) -> str:
        task_id = "legacy-" + uuid.uuid4().hex[:8]
        task_dir = Path(main_mod.DATA_DIR) / "tasks" / task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "task.json").write_text(
            json.dumps({"task_id": task_id, "name": "legacy null ctx"}),
            encoding="utf-8")
        return task_id

    def test_legacy_first_read_returns_null_context_version(self):
        task_id = self._legacy_task()
        headers = self.account["headers"]
        first = self.client.get(f"/api/tasks/{task_id}/analysis/studies", headers=headers)
        self.assert_legacy_read_blocked_by_mode(first)
        if not self._server_mode():
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIsNone(first.json()["context_version"],
                              "无工作流状态表必须如实给 null（不是空串）")
            self.assertEqual(first.json()["studies"], [])
        second = self.client.get(f"/api/tasks/{task_id}/analysis/studies", headers=headers)
        self.assertLess(second.status_code, 500, second.text)
        if not self._server_mode():
            self.assertEqual(second.status_code, 200, second.text)

    def test_null_context_becomes_opaque_after_workflow_migrate(self):
        task_id = self._legacy_task()
        headers = self.account["headers"]
        first = self.client.get(f"/api/tasks/{task_id}/analysis/studies", headers=headers)
        self.assert_legacy_read_blocked_by_mode(first)
        if self._server_mode():
            # server 下同一闸门先拦，走不到 migrate 前后对照；共同不变量
            # （绝不 5xx + 409 collaboration_owner_unset）已由上一条断言覆盖。
            return
        self.assertEqual(first.status_code, 200)
        self.assertIsNone(first.json()["context_version"])
        store_mod.migrate(str(Path(main_mod.DATA_DIR) / "tasks" / task_id /
                              (tasks_mod.slugify_screener(
                                  self.account["user"]["username"]) + ".db")))
        after = self.client.get(f"/api/tasks/{task_id}/analysis/studies", headers=headers)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertTrue(after.json()["context_version"],
                        "migrate 后该库有了版本追踪 → 不透明串")


class StudyLinkTests(UserMixin, unittest.TestCase):
    """L01 / L04 结构 + include_archived（真实 HTTP + 真实库）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.account = cls._register("links")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def setUp(self):
        self.task = self.client.post(
            "/api/tasks", json={"name": "b3a-links-" + uuid.uuid4().hex[:8]},
            headers=self.account["headers"]).json()
        self.task_id = self.task["task_id"]
        self.info = tasks_mod.find_task(self.task_id, main_mod.DATA_DIR)
        self.db = self.info.dir / (
            tasks_mod.slugify_screener(self.account["user"]["username"]) + ".db")
        db_mod.init_db(self.db)
        db_mod.upsert_articles(self.db, [Article(zotero_key=f"R{i}", title=f"Report {i}")
                                         for i in range(1, 5)], [])

    def _save(self, body: dict) -> dict:
        result = self.client.post(f"/api/tasks/{self.task_id}/analysis/studies",
                                  json=body, headers=self.account["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _studies(self, query: str = "") -> dict:
        result = self.client.get(f"/api/tasks/{self.task_id}/analysis/studies{query}",
                                 headers=self.account["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    # --- 1. L01：两报告一研究 -------------------------------------------
    def test_l01_two_reports_one_study(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            for key in ("R1", "R2"):
                conn.execute("INSERT INTO fulltexts(zotero_key,filename,path,sha256,n_pages,added_at) "
                             "VALUES(?,?,?,?,1,'t')",
                             (key, f"{key}.pdf", f"pdfs/{key}.pdf", "sha-" + key))
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','Study 1')")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('R1','S1')")
        self._save({"id": "S1", "label": "Study 1", "reports": ["R1", "R2"],
                    "links": [{"report_id": "R1", "role": "primary", "locator": "p.1"},
                              {"report_id": "R2", "role": "supplementary", "locator": "App. A"}]})
        study = self._studies()["studies"][0]
        self.assertEqual(study["reports"], ["R1", "R2"])
        self.assertEqual([(item["report_id"], item["role"], item["locator"])
                          for item in study["links"]],
                         [("R1", "primary", "p.1"), ("R2", "supplementary", "App. A")])
        effects = analysis.save_effect(self.db, "S1", "A vs B", "pain", "12w",
                                       "MD", 0.2, 0.1, "R1")
        self.assertIsNotNone(effects)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM fulltexts").fetchone()[0], 2)
            self.assertEqual(conn.execute(
                "SELECT source_key FROM review_effects ORDER BY 1").fetchall(), [("R1",)])
            paths = dict(conn.execute("SELECT zotero_key,path FROM fulltexts"))
        self.assertEqual(paths, {"R1": "pdfs/R1.pdf", "R2": "pdfs/R2.pdf"})

    # --- 2. L04：一报告两研究 + 从其一移除 -------------------------------
    def test_l04_one_report_two_studies_then_remove_one(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','Study 1')")
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S2','Study 2')")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('R1','S1')")
        analysis.save_effect(self.db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        self._save({"id": "S2", "label": "Study 2", "reports": ["R1", "R2"],
                    "links": [{"report_id": "R1", "role": "other", "locator": "sub-study 2"}]})
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM review_reports WHERE zotero_key='R1'").fetchone()[0], 2)
        before_effects = analysis.list_effects(self.db)
        before_source_keys = sorted(item["source_key"] for item in before_effects)

        # 从 S2 移除 R1（S1 的效应依赖不涉及本研究 → 允许）。
        self._save({"id": "S2", "label": "Study 2", "reports": ["R2"]})
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT study_id FROM review_reports WHERE zotero_key='R1'").fetchall(),
                [("S1",)])
        self.assertEqual([item["source_key"] for item in analysis.list_effects(self.db)],
                         before_source_keys)
        self.assertEqual(len(analysis.list_effects(self.db)), len(before_effects))
        with closing(workflow.connect(self.db)) as conn:
            self.assertEqual(corrections.work_counts(conn, "R1")["study_link"], 1)

    # --- 10. include_archived -------------------------------------------
    def test_include_archived_filters_links_but_not_reports(self):
        store_mod.migrate(self.db)
        identity_mod.migrate(self.db)
        corrections.migrate(self.db)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO review_studies(id,label) VALUES('S1','Study 1')")
            conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES('R1','S1')")
        self._save({"id": "S1", "label": "Study 1", "reports": ["R1", "R2"]})
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO review_correction_report_archive"
                         "(report_id,operation_id,basis,archived_at) "
                         "VALUES('R2','op-1','withdrawn last source','t')")

        default = self._studies()["studies"][0]
        self.assertEqual(default["reports"], ["R1"])
        self.assertEqual([item["report_id"] for item in default["links"]], ["R1"])

        with_archived = self._studies("?include_archived=true")["studies"][0]
        self.assertEqual(with_archived["reports"], ["R1"],
                         "reports[] 恒为在用报告")
        archived = [item for item in with_archived["links"]
                    if item["lifecycle_state"] == "archived"]
        self.assertEqual([item["report_id"] for item in archived], ["R2"])

    # --- 11. D1-62 documenting：归档报告的 IPD 请求被拒 -------------------
    def test_ipd_request_for_archived_report_is_rejected(self):
        """D1-62：``reports[]`` 恒为在用报告是 D1-46 的有意收紧（归档=不在用）。

        内部调用方（IPD 端点的 ``linked`` 映射取自 ``reports[]``）因此把归档
        报告判为未关联：对已归档报告的 IPD 请求被拒（基线 ``reports[]`` 是
        全量、可过）。``links[]`` 语义不变（``include_archived=true`` 仍返回
        归档项，见上）；本用例 documenting 该收紧。"""
        store_mod.migrate(self.db)
        corrections.migrate(self.db)
        self._save({"id": "S1", "label": "Study 1", "reports": ["R1", "R2"]})
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO review_correction_report_archive"
                         "(report_id,operation_id,basis,archived_at) "
                         "VALUES('R2','op-ipd','withdrawn last source','t')")
        rows = [{"study_id": "S1", "duration": 1.0 + i,
                 "event": 1 if i in (0, 1) else 0,
                 "treatment": i % 2} for i in range(4)]
        archived = self.client.post(
            f"/api/tasks/{self.task_id}/analysis/ipd/survival/stratified-cox",
            json={"participants": rows, "study_sources": {"S1": "R2"}, "ties": "efron"},
            headers=self.account["headers"])
        self.assertEqual(archived.status_code, 400, archived.text)
        self.assertEqual(archived.json()["detail"],
                         "each study source must be linked to its study in this task")
        # 对照：同一数据换在用报告照常通过 linked 守卫（进入实际拟合）。
        live = self.client.post(
            f"/api/tasks/{self.task_id}/analysis/ipd/survival/stratified-cox",
            json={"participants": rows, "study_sources": {"S1": "R1"}, "ties": "efron"},
            headers=self.account["headers"])
        self.assertEqual(live.status_code, 200, live.text)


class SaveStudyLinksOmissionTests(unittest.TestCase):
    """D1-61：``save_study`` 省略 ``links`` = 保留既有关系元数据，只同步报告集合。

    修前：``links=None`` 时 ``details`` 为空，每条已存在的
    ``(role,locator,basis)`` 都被当成变更 → 静默复位为默认值并把
    ``effective_version`` +1（B3b 前端开始传 ``links`` 后，任何只回传
    ``reports`` 的调用都会清空别的客户端填的元数据）。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3a_s3_")
        self.addCleanup(self.tmp.cleanup)

    def _seed(self, db: str) -> None:
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"],
                            links=[{"report_id": "R2", "role": "supplementary",
                                    "locator": "App A", "basis": "companion"}])

    def test_save_without_links_preserves_metadata_and_version(self):
        db = legacy_db(self.tmp.name)
        self._seed(db)
        with closing(workflow.connect(db)) as conn:
            first = links_mod.links(conn, "S1")
        checkpoint(db)
        before = file_hash(db)
        # living_review / 旧客户端写法：只回传 reports，不传 links。
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"])
        with closing(workflow.connect(db)) as conn:
            second = links_mod.links(conn, "S1")
        self.assertEqual(first, second, "省略 links 不得改动任何关系行")
        self.assertEqual([item["role"] for item in second], ["primary", "supplementary"])
        self.assertEqual([item["locator"] for item in second], ["", "App A"])
        self.assertEqual([item["basis"] for item in second], ["", "companion"])
        self.assertEqual([item["effective_version"] for item in second], [1, 1],
                         "元数据未变时 effective_version 不得 +1")
        self.assertEqual(file_hash(db), before, "全等保存零写入")

    def test_save_without_links_syncs_report_set_only(self):
        db = legacy_db(self.tmp.name)
        self._seed(db)
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2", "R3"])
        with closing(workflow.connect(db)) as conn:
            items = {item["report_id"]: item for item in links_mod.links(conn, "S1")}
        self.assertEqual(items["R2"]["role"], "supplementary", "既有元数据保留")
        self.assertEqual(items["R2"]["effective_version"], 1)
        self.assertEqual(items["R3"]["role"], "primary", "新挂报告用默认值")
        self.assertEqual(items["R3"]["effective_version"], 1)
        self.assertEqual(sorted(items), ["R1", "R2", "R3"])

    def test_explicit_empty_links_still_resets(self):
        db = legacy_db(self.tmp.name)
        self._seed(db)
        analysis.save_study(db, "S1", "Study 1", ["R1", "R2"], links=[])
        with closing(workflow.connect(db)) as conn:
            items = {item["report_id"]: item for item in links_mod.links(conn, "S1")}
        self.assertEqual(items["R2"]["role"], "primary",
                         "显式传 links（含空表）仍按原语义：未列出的复位为默认值")
        self.assertEqual(items["R2"]["locator"], "")
        self.assertEqual(items["R2"]["effective_version"], 2)


class ScopeTests(UserMixin, unittest.TestCase):
    """9. scope=shared|personal 的角色矩阵（真实建队）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.owner = cls._register("scope-owner")
        cls.member = cls._register("scope-member")
        cls._build_team()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    @classmethod
    def _auth(cls, account: dict) -> dict:
        return account["headers"]

    @classmethod
    def _build_team(cls):
        collab = importlib.import_module("coscreen.task_collaboration")
        owner = cls.owner["user"]
        member = cls.member["user"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "b3a-scope-" + uuid.uuid4().hex[:8]},
            headers=cls._auth(cls.owner)).json()["task_id"]
        cls.info = tasks_mod.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = cls.info.dir
        cls.collab_path = collab.shared_store_path(task_dir)
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=owner["user_id"], business_role="reconciler",
                                 task_id=cls.task_id)
        collab.grant_role(cls.collab_path, actor_user_id=owner["user_id"],
                          user_id=member["user_id"], role="coder", task_id=cls.task_id)
        collab.set_business_role(cls.collab_path, actor_user_id=owner["user_id"],
                                 user_id=member["user_id"], business_role="coder",
                                 task_id=cls.task_id)
        slug = tasks_mod.slugify_screener
        cls.owner_db = task_dir / f"{slug(owner['username'])}.db"
        cls.member_db = task_dir / f"{slug(member['username'])}.db"
        for path in (cls.owner_db, cls.member_db):
            db_mod.init_db(path)
            workflow.migrate(path)
            db_mod.upsert_articles(path, [Article(zotero_key="R1", title="Report 1"),
                                          Article(zotero_key="R2", title="Report 2")], [])
        with closing(sqlite3.connect(cls.owner_db)) as conn, conn:
            conn.execute("UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
        analysis.save_study(cls.owner_db, "S-owner", "Owner study", ["R1"])
        analysis.save_study(cls.member_db, "S-member", "Member draft", ["R2"])

    def _get(self, account: dict, query: str):
        return self.client.get(f"/api/tasks/{self.task_id}/analysis/studies{query}",
                               headers=self._auth(account))

    def test_worker_shared_denied_for_plain_coder(self):
        result = self._get(self.member, "?scope=shared")
        self.assertEqual(result.status_code, 403, result.text)

    def test_owner_shared_reads_owner_graph(self):
        result = self._get(self.owner, "?scope=shared")
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual(body["scope"], "shared")
        self.assertTrue(body["context_version"])
        self.assertEqual([item["id"] for item in body["studies"]], ["S-owner"])

    def test_member_personal_reads_own_draft(self):
        result = self._get(self.member, "?scope=personal")
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual(body["scope"], "personal")
        self.assertEqual([item["id"] for item in body["studies"]], ["S-member"])

    def test_solo_task_shared_equals_personal(self):
        solo = self._register("solo")
        task_id = self.client.post(
            "/api/tasks", json={"name": "b3a-solo-" + uuid.uuid4().hex[:8]},
            headers=self._auth(solo)).json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = info.dir / (tasks_mod.slugify_screener(solo["user"]["username"]) + ".db")
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key="R9", title="Report 9")], [])
        analysis.save_study(db, "S-solo", "Solo study", ["R9"])
        personal = self.client.get(f"/api/tasks/{task_id}/analysis/studies?scope=personal",
                                   headers=self._auth(solo))
        shared = self.client.get(f"/api/tasks/{task_id}/analysis/studies?scope=shared",
                                 headers=self._auth(solo))
        self.assertEqual(personal.status_code, 200, personal.text)
        self.assertEqual(shared.status_code, 200, shared.text)
        self.assertEqual(personal.json()["studies"], shared.json()["studies"])
        self.assertEqual(shared.json()["scope"], "shared")
        self.assertTrue(shared.json()["context_version"])


class ScopeReconcilerTests(UserMixin, unittest.TestCase):
    """成员升为 reconciler 后读到属主图（复用同一建队配方的最小变体）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.owner = cls._register("rec-owner")
        cls.member = cls._register("rec-member")
        collab = importlib.import_module("coscreen.task_collaboration")
        owner, member = cls.owner["user"], cls.member["user"]
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "b3a-rec-" + uuid.uuid4().hex[:8]},
            headers=cls.owner["headers"]).json()["task_id"]
        cls.info = tasks_mod.find_task(cls.task_id, main_mod.DATA_DIR)
        task_dir = cls.info.dir
        collab_path = collab.shared_store_path(task_dir)
        collab.set_business_role(collab_path, actor_user_id=owner["user_id"],
                                 user_id=owner["user_id"], business_role="reconciler",
                                 task_id=cls.task_id)
        collab.grant_role(collab_path, actor_user_id=owner["user_id"],
                          user_id=member["user_id"], role="reconciler",
                          task_id=cls.task_id)
        collab.set_business_role(collab_path, actor_user_id=owner["user_id"],
                                 user_id=member["user_id"], business_role="reconciler",
                                 task_id=cls.task_id)
        slug = tasks_mod.slugify_screener
        owner_db = task_dir / f"{slug(owner['username'])}.db"
        member_db = task_dir / f"{slug(member['username'])}.db"
        for path in (owner_db, member_db):
            db_mod.init_db(path)
            workflow.migrate(path)
            db_mod.upsert_articles(path, [Article(zotero_key="R1", title="Report 1")], [])
        with closing(sqlite3.connect(owner_db)) as conn, conn:
            conn.execute("UPDATE workflow_state SET team_latched=1 WHERE singleton=1")
        analysis.save_study(owner_db, "S-owner", "Owner study", ["R1"])

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def test_reconciler_member_reads_owner_graph(self):
        result = self.client.get(
            f"/api/tasks/{self.task_id}/analysis/studies?scope=shared",
            headers=self.member["headers"])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([item["id"] for item in result.json()["studies"]], ["S-owner"])
        self.assertEqual(result.json()["scope"], "shared")


class PrismaMultimapTests(unittest.TestCase):
    """12. PRISMA studies_included 的 multimap 口径。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_b3a_prisma_")
        self.addCleanup(self.tmp.cleanup)

    def _summary(self, db: str) -> dict:
        from types import SimpleNamespace
        from custom_backend.prisma_task_metrics import summary
        ctx = SimpleNamespace(owner_db=Path(db), actor_db=Path(db),
                              task_kind="personal", can_manage=True)
        return summary(ctx, "reviewer")

    def _seed(self, db: str, pairs, included) -> None:
        db_mod.init_db(db)
        workflow.migrate(db)
        keys = sorted({key for key, _ in pairs} | set(included))
        db_mod.upsert_articles(db, [Article(zotero_key=key, title=key) for key in keys], [])
        with closing(workflow.connect(db)) as conn:
            links_mod.ensure_composite(conn, db)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            for study in sorted({study for _, study in pairs}):
                conn.execute("INSERT INTO review_studies(id,label) VALUES(?,?)",
                             (study, study))
            for key, study in pairs:
                conn.execute("INSERT INTO review_reports(zotero_key,study_id) VALUES(?,?)",
                             (key, study))
            for key in keys:
                decision = "include" if key in included else "exclude"
                conn.execute("INSERT INTO decisions(zotero_key,decision,screened_at,updated_at) "
                             "VALUES(?,?, 't','t')", (key, decision))
                conn.execute("INSERT INTO stage2_decisions(zotero_key,decision,screened_at,updated_at) "
                             "VALUES(?,?, 't', 't')", (key, decision))

    def test_single_association_numbers_unchanged(self):
        db = str(Path(self.tmp.name) / "single.db")
        self._seed(db, [("R1", "S1"), ("R2", "S2")], {"R1", "R2"})
        fields = self._summary(db)["fields"]
        self.assertEqual(fields["studies_included"], 2)
        self.assertEqual(fields["reports_of_included_studies"], 2)

    def test_one_report_two_studies_counts_both(self):
        db = str(Path(self.tmp.name) / "multi.db")
        self._seed(db, [("R1", "S1"), ("R1", "S2")], {"R1"})
        fields = self._summary(db)["fields"]
        self.assertEqual(fields["studies_included"], 2,
                         "同一报告挂两项研究：纳入研究数按去重研究计 2")

    def test_two_reports_one_study_counts_once(self):
        db = str(Path(self.tmp.name) / "pair.db")
        self._seed(db, [("R1", "S1"), ("R2", "S1")], {"R1", "R2"})
        fields = self._summary(db)["fields"]
        self.assertEqual(fields["studies_included"], 1)
        self.assertEqual(fields["reports_of_included_studies"], 2)


if __name__ == "__main__":
    unittest.main()
