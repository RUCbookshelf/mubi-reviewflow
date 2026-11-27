"""Bounded source membership reads for keyed team details."""
import sqlite3
from contextlib import closing

import pytest

from coscreen import review_workflow as workflow


def test_keyed_source_links_are_bounded_and_match_full_read(tmp_path):
    db = tmp_path / "sources.db"
    workflow.migrate(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany(
            "INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) VALUES(?,?,?,?,?)",
            [("one", "One", "one", 1, "2026-01-01"),
             ("two", "Two", "two", 1, "2026-01-01")])
        conn.executemany("INSERT INTO workflow_article_sources(zotero_key,source_id) VALUES(?,?)",
                         [(f"K{i}", "one") for i in range(450)] + [("K1", "two")])
    keys = [f"K{i}" for i in range(410)] + ["absent", "K1"]
    expected = {key: value for key, value in workflow.source_links(db).items() if key in keys}
    assert workflow.source_links_for_keys(db, keys) == expected
    assert expected["K1"] == {"one", "two"}
    assert "absent" not in expected
    statements = []
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        conn.set_trace_callback(statements.append)
        assert workflow.source_links_for_keys(db, keys, conn=conn) == expected
        assert conn.in_transaction
        plan = conn.execute("EXPLAIN QUERY PLAN SELECT zotero_key,source_id FROM "
                            "workflow_article_sources WHERE zotero_key IN (?,?)", ("K1", "K2")).fetchall()
        assert any("SEARCH" in row[3] and "INDEX" in row[3] for row in plan)
    queries = [sql for sql in statements if sql.startswith("SELECT zotero_key,source_id FROM workflow_article_sources")]
    assert len(queries) == 3 and all(" WHERE zotero_key IN (" in sql for sql in queries)


def test_keyed_source_links_missing_table_and_borrowed_contract(tmp_path):
    db = tmp_path / "empty.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        with pytest.raises(RuntimeError):
            workflow.source_links_for_keys(db, ["K"], conn=conn)
        conn.execute("BEGIN")
        assert workflow.source_links_for_keys(db, ["K"], conn=conn) == {}
        assert conn.in_transaction


def test_unrelated_malformed_link_is_not_decoded_by_keyed_read(tmp_path):
    db = tmp_path / "damaged.db"
    workflow.migrate(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO workflow_article_sources(zotero_key,source_id) "
                     "VALUES(CAST(X'80' AS TEXT), 'orphan')")
    with pytest.raises(sqlite3.OperationalError):
        workflow.source_links(db)
    assert workflow.source_links_for_keys(db, ["other"]) == {}
