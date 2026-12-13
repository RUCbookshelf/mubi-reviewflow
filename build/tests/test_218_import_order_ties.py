"""多文件批次在「时间戳全部并列」时的导入次序：文件 0 的各行、文件 1 的各行。

把 ``review_imports.now()`` 固定成同一时刻——整批记录的 created_at 全部并列
（真实时钟粒度粗于批内写入，这种并列在多文件批次里经常发生）——然后：

- 一次导入两个文件并激活：文献表的 ``import_order`` 必须是「文件 0 的各行、
  文件 1 的各行」，不得按 row_index 把两个文件交错；
- 同样的输入再搭一间库：``articles`` 表逐行相同（含 import_order）；
- 导入复核页的投影（``review_projection``）次序与激活次序一致。

另一类（``SameInputSameResult``）：记录的创建时刻全部并列时，凡是「排在最前的说了算」的地方，
先后都不能落在随机的记录编号上——两间只差记录编号字母序的库，同样的输入要得到同样的结果。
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
from coscreen.models import Article  # noqa: E402
from custom_backend.import_review_presentation import (  # noqa: E402
    present_candidates, review_projection)

FIXED_NOW = "2026-01-01T00:00:00+00:00"
EXPECTED = [("ties-a", row) for row in range(1, 7)] + \
           [("ties-b", row) for row in range(1, 7)]
STAGED_BATCH = "ties-staged"
SAME_DOI = "10.9/same"
#: 两间库的记录编号正好反过来：按「创建时刻、记录编号」排时，谁在前面正好相反。
ID_ORDERS = (("first", ("aaa", "zzz")), ("second", ("zzz", "aaa")))


def build_and_activate(db: Path, *, activate: bool = True) -> None:
    """两批文件（各 6 条、行号重叠）、时间戳全部并列，导入，要的话再激活。"""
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
        if activate:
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


def staged_payload(rid, title, authors, journal, doi=SAME_DOI):
    return store.dumps({
        "zotero_key": rid, "item_type": "JOUR", "title": title, "authors": authors,
        "journal": journal, "year": 2020, "doi": doi, "abstract": "A. " * 10,
        "url": "", "source_format": "ris", "raw_json": "{}", "content_hash": ""})


def build_staged(db: Path, rows) -> None:
    """一间只有暂存记录的库，创建时刻全部并列。

    ``rows`` 每行给（记录编号、标题、作者、期刊、第几个文件、文件里的行号）。
    """
    db_mod.init_db(str(db))
    store.migrate(db)
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) "
                     "VALUES('s','s','s',1,?)", (FIXED_NOW,))
        conn.execute("INSERT INTO workflow_import_batches VALUES(?,?,?,?,?,?,?)",
                     (STAGED_BATCH, "owner-1", "ties-history", "batch", 0, "staged", FIXED_NOW))
        for rid, title, authors, journal, file_index, row_index in rows:
            payload = staged_payload(rid, title, authors, journal)
            conn.execute(
                "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,"
                "original_json,article_json,incoming_key,staged_key,canonical_key,"
                "target_record_id,outcome,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid, "s", "d-" + rid, row_index, "f.ris", payload, payload, rid, rid,
                 None, None, "new", "staged", FIXED_NOW))
            conn.execute("INSERT INTO workflow_import_members VALUES(?,?,?)",
                         (STAGED_BATCH, rid, file_index))
        conn.commit()


def article(key, title, authors, doi=SAME_DOI):
    raw = {"TY": "JOUR", "TI": title, "AU": authors, "PY": 2020, "DO": doi, "ID": key}
    return Article(zotero_key=key, item_type="JOUR", title=title, authors=authors,
                   journal="J", year=2020, doi=doi, abstract="A. " * 10, url="",
                   source_format="ris", raw=raw)


def parsed(name, digest, articles):
    originals = [item.to_dict() for item in articles]
    for item in articles:
        item.raw["source_file"] = name
    return {"name": name, "digest": digest, "source_id": workflow.UNASSIGNED,
            "articles": articles, "originals": originals}


class SameInputSameResult(unittest.TestCase):
    """两间只差记录编号字母序的库，同样的输入要得到同样的结果。"""

    def staged(self, rows):
        tmp = tempfile.TemporaryDirectory(prefix="rf_import_order_same_")
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "task.db"
        build_staged(db, rows)
        return db

    def test_a_new_import_links_to_the_first_imported_record_with_that_doi(self):
        """同一个 DOI 有两条暂存记录时，后来导入的链到先导入的那条。"""
        results = {}
        for run, ids in ID_ORDERS:
            db = self.staged([(ids[0], "Alpha report on calcium", "Doe, Jane", "J", 0, 1),
                              (ids[1], "Beta report on barium", "Roe, Richard", "J", 1, 1)])
            incoming = parsed("ties-c.ris", "ties-c",
                              [article("ties-c", "Alpha report on calcium", "Doe, Jane")])
            with closing(workflow.connect(db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                store.prepare(conn, [incoming], batch_id="ties-next", history_id="ties-next-h",
                              owner_id="owner-1", import_type="single", protected=False,
                              title_groups=_no_title_groups, progress_callback=None)
            with closing(sqlite3.connect(str(db))) as conn:
                results[run] = conn.execute(
                    "SELECT outcome,target_record_id FROM workflow_source_records "
                    "WHERE digest='ties-c'").fetchone()
        self.assertEqual(("exact_staged", "aaa"), results["first"], results)
        self.assertEqual(("exact_staged", "zzz"), results["second"],
                         "the later import must link to the record imported first")

    def test_the_fill_takes_its_value_from_the_first_imported_member(self):
        journals = {}
        for run, ids in ID_ORDERS:
            db = self.staged([("keeper", "Keeper report", "Doe, Jane", "", 0, 0),
                              (ids[0], "Merged one", "Doe, Jane", "Journal One", 0, 1),
                              (ids[1], "Merged two", "Doe, Jane", "Journal Two", 1, 1)])
            with closing(workflow.connect(db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                cid = store.add_candidate(conn, {("record", rid) for rid in ("keeper", *ids)},
                                          "title")
                store.decide_candidate(conn, STAGED_BATCH, cid, "duplicate", "u1", None,
                                       "keeper")
                journals[run] = store.working_copy(conn, "keeper").get("journal")
        self.assertEqual({"first": "Journal One", "second": "Journal One"}, journals)

    def test_the_suggested_keeper_does_not_depend_on_record_ids(self):
        """两条一样完整的待审记录，建议的保留者是先导入的那条。"""
        keepers = {}
        for run, ids in ID_ORDERS:
            db = self.staged([(ids[0], "Merged one", "Doe, Jane", "Journal One", 0, 1),
                              (ids[1], "Merged two", "Doe, Jane", "Journal Two", 1, 1)])
            with closing(workflow.connect(db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                store.add_candidate(conn, {("record", rid) for rid in ids}, "title")
            with closing(workflow.connect(db, read_only=True)) as conn:
                shown = present_candidates(
                    conn, store.candidate_rows(conn, STAGED_BATCH, include_members=False),
                    batch_id=STAGED_BATCH)
                keepers[run] = shown[0]["suggested_keeper"]["keeper_record_id"]
        self.assertEqual({"first": "aaa", "second": "zzz"}, keepers,
                         "the suggested keeper is the record imported first")

    def test_the_attention_view_keeps_the_import_order_inside_a_priority(self):
        with tempfile.TemporaryDirectory(prefix="rf_import_order_same_") as tmp:
            db = Path(tmp) / "task.db"
            with mock.patch.object(store, "now", lambda: FIXED_NOW):
                build_and_activate(db, activate=False)
            with closing(workflow.connect(db, read_only=True)) as conn:
                projection = review_projection(conn, "ties")
        rank = {row["id"]: projection["classification"][row["id"]]["review_priority"]
                for row in projection["all"]}
        expected = sorted((row for row in projection["all"]
                           if projection["classification"][row["id"]]["attention_reason"] != "completed"),
                          key=lambda row: rank[row["id"]])
        self.assertEqual(expected, projection["attention"],
                         "inside one priority the attention view keeps the order of the full list")
        self.assertEqual(EXPECTED, [(row["digest"], row["row_index"])
                                    for row in projection["attention"]])


if __name__ == "__main__":
    unittest.main()
