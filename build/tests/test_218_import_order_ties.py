"""多文件批次在「时间戳全部并列」时的导入次序：文件 0 的各行、文件 1 的各行。

把 ``review_imports.now()`` 固定成同一时刻——整批记录的 created_at 全部并列
（真实时钟粒度粗于批内写入，这种并列在多文件批次里经常发生）——然后：

- 一次导入两个文件并激活：文献表的 ``import_order`` 必须是「文件 0 的各行、
  文件 1 的各行」，不得按 row_index 把两个文件交错；
- 同样的输入再搭一间库：``articles`` 表逐行相同（含 import_order）；
- 导入复核页的投影（``review_projection``）次序与激活次序一致。
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_source_record_copies import _article, _no_title_groups, _parsed  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from custom_backend.import_review_presentation import review_projection  # noqa: E402

FIXED_NOW = "2026-01-01T00:00:00+00:00"
EXPECTED = [("ties-a", row) for row in range(1, 7)] + \
           [("ties-b", row) for row in range(1, 7)]


def build_and_activate(db: Path) -> None:
    """两批文件（各 6 条、行号重叠）、时间戳全部并列，导入并激活。"""
    db_mod.init_db(str(db))
    store.migrate(db)
    first = _parsed("ties-a.ris", "ties-a", [
        _article(101), _article(102), _article(103),
        _article(104), _article(105), _article(106)])
    second = _parsed("ties-b.ris", "ties-b", [
        _article(201), _article(202), _article(203),
        _article(204), _article(205), _article(206)])

    def import_and_activate(conn):
        store.prepare(conn, [first, second], batch_id="ties", history_id="ties-h",
                      owner_id="owner-1", import_type="batch", protected=False,
                      title_groups=_no_title_groups, progress_callback=None)
        store.activate(conn, db, "ties")
    with closing(workflow.connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        import_and_activate(conn)


def activation_visits(db: Path) -> list:
    """激活访问序：文献按 import_order 排，各自来自哪个文件的第几行。"""
    conn = sqlite3.connect(str(db))
    try:
        return [(row[0], row[1], row[2]) for row in conn.execute(
            "SELECT r.digest,r.row_index,a.import_order FROM workflow_source_records r "
            "JOIN articles a ON a.zotero_key=r.canonical_key "
            "WHERE r.digest IN ('ties-a','ties-b') ORDER BY a.import_order")]
    finally:
        conn.close()


class ImportOrderTies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="rf_import_order_ties_")
        for name in ("first", "second"):
            db = Path(cls._tmp.name) / ("%s.db" % name)
            with mock.patch.object(store, "now", lambda: FIXED_NOW):
                build_and_activate(db)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def db_path(self, name: str) -> Path:
        return Path(self._tmp.name) / ("%s.db" % name)

    def test_activation_order_is_file0_rows_then_file1_rows(self):
        for name in ("first", "second"):
            visits = activation_visits(self.db_path(name))
            self.assertEqual(EXPECTED, [(file, row) for file, row, _ in visits],
                             "activation order interleaved the two files: %r" % (visits,))
            self.assertEqual(list(range(len(visits))),
                             [order for _, _, order in visits],
                             "import_order must follow the activation order")

    def test_same_input_builds_row_identical_articles(self):
        with closing(sqlite3.connect(str(self.db_path("first")))) as a, \
                closing(sqlite3.connect(str(self.db_path("second")))) as b:
            rows_a = list(a.execute("SELECT * FROM articles ORDER BY zotero_key"))
            rows_b = list(b.execute("SELECT * FROM articles ORDER BY zotero_key"))
        self.assertEqual(rows_a, rows_b,
                         "same input must build a row-identical articles table")

    def test_review_projection_order_matches_activation_order(self):
        db = self.db_path("first")
        expected = [(file, row) for file, row, _ in activation_visits(db)]
        with closing(workflow.connect(db, read_only=True)) as conn:
            projection = review_projection(conn, "ties")
        self.assertEqual(expected, [(row["digest"], row["row_index"])
                                    for row in projection["all"]],
                         "import review projection order must match activation order")


if __name__ == "__main__":
    unittest.main()
