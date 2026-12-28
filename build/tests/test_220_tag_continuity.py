"""Exercise legacy fields with real bibliography parsing and historical snapshots."""
import csv
import json
import sqlite3
from contextlib import closing

from coscreen import db, export, fulltext, legacy_tags, research_trace, screening_rounds
from coscreen.parsers.ris_parser import parse_ris


def test_keywords_are_bibliographic_only(tmp_path):
    source = tmp_path / "keywords.ris"
    source.write_text("TY  - JOUR\nTI  - Study\nKW  - learning, delayed\nKW  - 记忆\nER  - \n",
                      encoding="utf-8")
    articles = parse_ris(source)
    path = tmp_path / "reader.sqlite3"
    key = articles[0].zotero_key
    db.init_db(path)
    db.upsert_articles(path, articles, [])
    db.save_decision(path, key, "include")
    fulltext.save_stage2(path, key, "include")
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in ("decisions", "stage2_decisions"):
            conn.execute(f"UPDATE {table} SET tags='retired label'")
    for stage, save in (("stage1", export.export_decisions), ("stage2", export.export_stage2_decisions)):
        out = tmp_path / f"{stage}.ris"
        export.export_articles_ris(path, out, decision_source=stage)
        payload = out.read_text(encoding="utf-8-sig")
        assert "retired label" not in payload
        assert [line for line in payload.splitlines() if line.startswith("KW  - ")] == [
            "KW  - learning, delayed", "KW  - 记忆"]
        report = tmp_path / f"{stage}.csv"
        save(path, report)
        content = report.read_text(encoding="utf-8-sig")
        assert "tags" not in next(csv.reader(content.splitlines()))
        assert "retired label" not in content
    old = tmp_path / "old.csv"
    old.write_text(f"zotero_key,decision,tags\n{key},include,obsolete\n", encoding="utf-8")
    assert export.load_decisions_csv(old).to_dict("records") == [
        {"zotero_key": key, "decision": "include"}]


def test_legacy_trace_and_round_cleanup(tmp_path):
    path = tmp_path / "old.db"
    item = {"decision": "include", "notes": "retain", "tags": "retired"}
    origin = {"stage": "screen", "before": item}
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE workflow_screen_rounds (id,round_number,status,source_id,snapshot_json)")
        conn.execute("INSERT INTO workflow_screen_rounds VALUES(1,2,'active',NULL,?)",
                     (json.dumps({"K": json.dumps(item)}),))
        conn.execute("CREATE TABLE trace_events (sequence,stage,before_json,after_json,origin_json,origin_sha256)")
        conn.execute("INSERT INTO trace_events VALUES(1,'screen',NULL,?,?,'old')",
                     (json.dumps(item), json.dumps(origin)))
        conn.execute("INSERT INTO trace_events VALUES(2,'coding',NULL,?,NULL,NULL)", (json.dumps(item),))
        conn.commit()
        assert screening_rounds.current(path, {"K": item})["pending_keys"] == ["K"]
        conn.execute("BEGIN")
        assert legacy_tags.clean_private_history(conn, dry_run=True)
        assert "retired" in conn.execute("SELECT snapshot_json FROM workflow_screen_rounds").fetchone()[0]
        assert legacy_tags.clean_private_history(conn) == 2
        assert legacy_tags.clean_private_history(conn) == 0
        baseline = conn.execute("SELECT snapshot_json FROM workflow_screen_rounds").fetchone()[0]
        assert json.loads(baseline)["K"] == screening_rounds.fingerprint(item)
        after, imported, digest = conn.execute(
            "SELECT after_json,origin_json,origin_sha256 FROM trace_events WHERE sequence=1").fetchone()
        assert json.loads(after) == {"decision": "include", "notes": "retain"}
        assert json.loads(imported)["before"] == json.loads(after)
        assert digest == research_trace.origin_event_sha256(json.loads(imported))
        assert json.loads(conn.execute("SELECT after_json FROM trace_events WHERE sequence=2").fetchone()[0]) == item
    assert screening_rounds.current(path, {"K": item})["pending_keys"] == ["K"]
