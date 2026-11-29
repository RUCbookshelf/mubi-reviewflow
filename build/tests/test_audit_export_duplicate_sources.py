"""CSV provenance follows current duplicate decisions without changing the source DB."""
import csv
import sqlite3

from coscreen import db, export, fulltext
from coscreen.models import Article


def test_two_stage_exports_follow_title_duplicate_and_undo(tmp_path):
    path = tmp_path / "task.db"
    db.init_db(path)
    db.upsert_articles(path, [Article(zotero_key="A", title="Same"),
                              Article(zotero_key="B", title="Same"),
                              Article(zotero_key="C", title="Other")], [],
        title_review_groups=[{"normalized_title": "same", "members": [
            {"zotero_key": "A", "imported_in_batch": False},
            {"zotero_key": "B", "imported_in_batch": True}]}])
    with sqlite3.connect(path) as conn:
        review_id = conn.execute("SELECT review_id FROM title_duplicate_reviews").fetchone()[0]
        conn.execute("CREATE TABLE workflow_source_records (canonical_key TEXT, filename TEXT, state TEXT)")
        conn.executemany("INSERT INTO workflow_source_records VALUES (?,?,?)", [
            ("A", "first.ris", "active"), ("B", "second.ris", "active"),
            ("B", "staged.ris", "staged"), ("C", "other.ris", "active")])
    reviewer = tmp_path / "reviewer.db"
    with sqlite3.connect(path) as owner_conn, sqlite3.connect(reviewer) as reviewer_conn:
        owner_conn.backup(reviewer_conn)
    for key in ("A", "C"):
        db.save_decision(reviewer, key, "include")
        fulltext.save_stage2(reviewer, key, "include")
    assert db.decide_title_duplicate_review(path, review_id, "duplicate", "A", "alice")

    def exported(function):
        out = tmp_path / "out.csv"
        function(reviewer, out, source_db=path)
        with out.open(encoding="utf-8-sig", newline="") as stream:
            return {row["zotero_key"]: row["Imported source file(s)"]
                    for row in csv.DictReader(stream)}

    for function in (export.export_decisions, export.export_stage2_decisions):
        assert exported(function) == {"A": "first.ris; second.ris", "C": "other.ris"}
    assert db.undo_title_duplicate_review(path, "alice")
    for function in (export.export_decisions, export.export_stage2_decisions):
        assert exported(function) == {"A": "first.ris", "C": "other.ris"}


def test_legacy_fallback_and_invalid_chains(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
          CREATE TABLE articles(zotero_key TEXT, raw_json TEXT, is_duplicate_of TEXT);
          INSERT INTO articles VALUES ('A','{"source_file":"old.ris"}',NULL),
            ('B','{"source_file":"duplicate.ris"}','A'),
            ('C','{"source_file":"cycle1.ris"}','D'),
            ('D','{"source_file":"cycle2.ris"}','C'),
            ('E','{"source_file":"missing.ris"}','missing');
        """)
    assert export._imported_source_files(path) == {
        "A": "duplicate.ris; old.ris", "B": "duplicate.ris", "C": "cycle1.ris",
        "D": "cycle2.ris", "E": "missing.ris"}


def test_selected_title_duplicates_can_be_finished_and_reopened(tmp_path):
    path = tmp_path / "selected.db"
    db.init_db(path)
    keys = list("ABCDE")
    db.upsert_articles(
        path, [Article(zotero_key=key, title="Same title") for key in keys], [],
        title_review_groups=[{"normalized_title": "same title", "members": [
            {"zotero_key": key, "imported_in_batch": True} for key in keys]}],
    )
    review_id = db.list_title_duplicate_reviews(path)[0][0]["review_id"]

    def marks():
        with sqlite3.connect(path) as conn:
            return dict(conn.execute("SELECT zotero_key,is_duplicate_of FROM articles"))

    assert db.decide_title_duplicate_review(path, review_id, "merge_selected", "A", "alice",
                                            member_keys=["A", "B"])
    assert db.title_duplicate_review_progress(path)["pending_groups"] == 1
    assert db.decide_title_duplicate_review(path, review_id, "merge_selected", "C", "alice",
                                            member_keys=["C", "D"])
    assert marks() == {"A": None, "B": "A", "C": None, "D": "C", "E": None}
    assert db.decide_title_duplicate_review(path, review_id, "not_duplicate", decided_by="alice")
    assert db.title_duplicate_review_progress(path)["confirmed_duplicate_records_excluded"] == 2
    assert db.list_title_duplicate_reviews(path)[1] == 0
    assert db.decide_title_duplicate_review(path, review_id, "reopen", decided_by="alice")
    assert marks() == dict.fromkeys(keys)
    assert not any("review_keeper" in member for member in
                   db.list_title_duplicate_reviews(path)[0][0]["members"])
    assert db.undo_title_duplicate_review(path, "alice")
    assert marks() == {"A": None, "B": "A", "C": None, "D": "C", "E": None}
