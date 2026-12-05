"""既有库题名标点回填回归 —— 只在 ``articles.title`` 可证明是旧解析器对某个
唯一来源题名的输出时，才按 ``raw_json`` 里的来源题名把首尾标点补回。

人工修订、来源冲突、来源缺失的行一律保留现状；键、内容哈希、raw_json、
同名核验状态不变；重复执行不再产生写入；变更清单先落日志再提交。
全部使用临时目录与临时库，不触碰真实数据。
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coscreen import db as db_mod
from coscreen.models import Article, compute_content_hash
from coscreen import title_backfill

REPO = Path(__file__).resolve().parents[2]

# (键, 旧解析器写入的题名, raw_json 内容, 来源格式, 预期处置)
ROWS = [
    ("ris-restored", "Title (P001", {"primary_title": "Title (P001)",
                                     "type_of_reference": "JOUR"}, "ris", "restored"),
    ("csv-restored", "Trial", {"Title": "[Trial]", "Author": "X, Y"}, "csv", "restored"),
    ("csv-lower-header", "A question", {"title": "A question?"}, "csv", "restored"),
    ("ris-whitespace", "Trial", {"title": "  [Trial]  "}, "ris", "restored"),
    ("ris-revised", "Revised by hand", {"primary_title": "Title (P001)"}, "ris",
     "kept_revised"),
    ("ris-conflict", "A (x", {"primary_title": ["A (x)", "B (y)"]}, "ris",
     "kept_source_conflict"),
    ("csv-conflict", "A (x", {"Title": "A (x)", "Title.1": "B (y)"}, "csv",
     "kept_source_conflict"),
    ("no-source", "No raw here", {}, "ris", "kept_no_source"),
    ("empty-source", "Empty source", {"primary_title": "  "}, "ris", "kept_no_source"),
    ("ris-unreadable", "Broken json", {"primary_title": "Broken json"}, "ris",
     "kept_no_source"),
    ("ris-plain", "Plain title", {"primary_title": "Plain title"}, "ris", "unchanged"),
    ("ris-done", "Title (P001)", {"primary_title": "Title (P001)"}, "ris",
     "already_restored"),
]
EXPECTED_AFTER = {
    "ris-restored": "Title (P001)", "csv-restored": "[Trial]",
    "csv-lower-header": "A question?", "ris-whitespace": "[Trial]",
}


def _articles() -> list[Article]:
    return [Article(zotero_key=key, title=title, raw=dict(raw), source_format=fmt,
                    content_hash=compute_content_hash("", title))
            for key, title, raw, fmt, _ in ROWS]


def _rows(db) -> dict:
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return {row["zotero_key"]: dict(row)
                for row in conn.execute("SELECT * FROM articles ORDER BY zotero_key")}


def _reviews(db) -> list:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(
            "SELECT * FROM title_duplicate_reviews ORDER BY review_id").fetchall()


class PlanRowTests(unittest.TestCase):

    def test_every_outcome(self):
        for key, title, raw, fmt, expected in ROWS:
            if key == "ris-unreadable":
                continue
            with self.subTest(key=key):
                outcome, target = title_backfill.plan_row(title, json.dumps(raw), fmt)
                self.assertEqual(outcome, expected)
                self.assertEqual(target, EXPECTED_AFTER.get(key, title))

    def test_unreadable_raw_json_keeps_the_row(self):
        self.assertEqual(title_backfill.plan_row("Broken json", "{not json", "ris"),
                         ("kept_no_source", "Broken json"))

    def test_all_punctuation_title_is_restored_from_empty_legacy_value(self):
        self.assertEqual(title_backfill.plan_row("", '{"primary_title": "???"}', "ris"),
                         ("restored", "???"))


class BackfillTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "lib.db"
        db_mod.init_db(self.db)
        db_mod.upsert_articles(
            self.db, _articles(), [],
            title_review_groups=[{
                "normalized_title": "trial",
                "members": [{"zotero_key": "csv-restored", "title": "Trial",
                             "imported_in_batch": 0},
                            {"zotero_key": "ris-whitespace", "title": "Trial",
                             "imported_in_batch": 1}]}])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE articles SET raw_json='{not json' "
                         "WHERE zotero_key='ris-unreadable'")
        self.before = _rows(self.db)
        self.reviews_before = _reviews(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_changes_nothing_and_reports_every_row(self):
        report = title_backfill.backfill(self.db)
        self.assertEqual(report["mode"], "dry-run")
        self.assertEqual(report["rows"], len(ROWS))
        self.assertEqual(report["counts"], {
            "restored": 4, "already_restored": 1, "unchanged": 1,
            "kept_no_source": 3, "kept_source_conflict": 2, "kept_revised": 1})
        self.assertEqual([c["zotero_key"] for c in report["changes"]],
                         ["ris-restored", "csv-restored", "csv-lower-header",
                          "ris-whitespace"])
        self.assertEqual({k["zotero_key"]: k["reason"] for k in report["kept"]}, {
            "ris-revised": "kept_revised", "ris-conflict": "kept_source_conflict",
            "csv-conflict": "kept_source_conflict", "no-source": "kept_no_source",
            "empty-source": "kept_no_source", "ris-unreadable": "kept_no_source"})
        self.assertEqual(_rows(self.db), self.before)

    def test_apply_touches_only_the_title_column_of_restorable_rows(self):
        log = self.root / "changes.jsonl"
        report = title_backfill.backfill(self.db, apply=True, log_path=log)
        self.assertEqual(report["mode"], "apply")
        self.assertEqual(report["counts"]["restored"], 4)
        after = _rows(self.db)
        self.assertEqual(sorted(after), sorted(self.before))
        for key, row in after.items():
            expected_title = EXPECTED_AFTER.get(key, self.before[key]["title"])
            with self.subTest(key=key):
                self.assertEqual(row["title"], expected_title)
                rest = {k: v for k, v in row.items() if k != "title"}
                self.assertEqual(rest, {k: v for k, v in self.before[key].items()
                                        if k != "title"})
        # 同名核验状态（成员、规范化题名、状态）原样保留
        self.assertEqual(_reviews(self.db), self.reviews_before)
        lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines[0]["event"], "title_backfill")
        self.assertEqual(lines[0]["restored"], 4)
        self.assertEqual(lines[1:], report["changes"])

    def test_second_run_writes_nothing(self):
        title_backfill.backfill(self.db, apply=True)
        once = _rows(self.db)
        report = title_backfill.backfill(self.db, apply=True)
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["counts"]["restored"], 0)
        self.assertEqual(report["counts"]["already_restored"], 5)
        self.assertEqual(report["counts"]["kept_revised"], 1)
        self.assertEqual(_rows(self.db), once)

    def test_failed_log_write_rolls_back_the_batch(self):
        blocked = self.root / "missing-dir" / "changes.jsonl"   # 目录不存在，写不出日志
        with self.assertRaises(OSError):
            title_backfill.backfill(self.db, apply=True, log_path=blocked)
        self.assertEqual(_rows(self.db), self.before)


class BackfillCommandTests(unittest.TestCase):

    def test_command_previews_by_default_and_applies_with_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "lib.db"
            db_mod.init_db(db)
            db_mod.upsert_articles(db, _articles()[:1], [])
            command = [sys.executable, "-m", "coscreen.title_backfill", str(db)]
            preview = subprocess.run(command, cwd=REPO, capture_output=True, text=True,
                                     encoding="utf-8")
            self.assertEqual(preview.returncode, 0, preview.stderr)
            self.assertEqual(json.loads(preview.stdout)["counts"]["restored"], 1)
            self.assertEqual(_rows(db)["ris-restored"]["title"], "Title (P001")
            applied = subprocess.run(command + ["--apply"], cwd=REPO, capture_output=True,
                                     text=True, encoding="utf-8")
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertEqual(json.loads(applied.stdout)["mode"], "apply")
            self.assertEqual(_rows(db)["ris-restored"]["title"], "Title (P001)")


if __name__ == "__main__":
    unittest.main()
