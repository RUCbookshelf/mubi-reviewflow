"""Retired decision fields must not compete with per-article marks."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from coscreen import binary_reset, db, fulltext, research_trace, review_workflow, workspace_undo
from coscreen.models import Article
from custom_backend.review_workflow_api import WorkflowRuntime


class RetiredDecisionTagsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "reader.db"
        db.init_db(self.path)
        db.upsert_articles(self.path, [Article(zotero_key="K", title="Study")], [])
        review_workflow.migrate(self.path)
        binary_reset.migrate(self.path)

    def test_decision_savers_and_import_ignore_old_tags(self):
        db.save_decision(self.path, "K", "include", tags="old")
        fulltext.save_stage2(self.path, "K", "exclude", "reason", "notes", "old")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            self.assertEqual(conn.execute("SELECT tags FROM decisions").fetchone(), ("",))
            self.assertEqual(conn.execute("SELECT tags FROM stage2_decisions").fetchone(), ("",))
            conn.execute("UPDATE decisions SET tags='existing'")
            conn.execute("UPDATE stage2_decisions SET tags='existing'")
        db.restore_decision(self.path, "K", "include", notes="restored", tags="old")
        fulltext.restore_stage2(self.path, "K", "include", notes="restored", tags="old")
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT tags,notes FROM decisions").fetchone(), ("", "restored"))
            self.assertEqual(conn.execute("SELECT tags,notes FROM stage2_decisions").fetchone(), ("", "restored"))
        db.restore_decisions(self.path, [{"zotero_key": "K", "decision": "exclude",
                                         "notes": "batch", "tags": "old", "screened_at": "historic"}])
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT tags,notes,screened_at FROM decisions").fetchone(),
                             ("", "batch", "historic"))

    def test_read_paths_never_return_legacy_tags(self):
        db.save_decision(self.path, "K", "include", notes="keep")
        fulltext.save_stage2(self.path, "K", "include", notes="keep")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE decisions SET tags='old'")
            conn.execute("UPDATE stage2_decisions SET tags='old'")
        for row in (db.get_decision(self.path, "K"), db.list_decisions(self.path)[0],
                    fulltext.get_stage2(self.path, "K"), fulltext.list_stage2_decisions(self.path)[0],
                    WorkflowRuntime.saved_item(self.path, "screen", "K"),
                    WorkflowRuntime.saved_rows(self.path, "fulltext")["K"]):
            self.assertNotIn("tags", row)
            self.assertEqual(row["notes"], "keep")

    def test_undo_sanitizes_old_snapshots_even_before_migration(self):
        for stage, save in (("screen", db.save_decision), ("fulltext", fulltext.save_stage2)):
            save(self.path, "K", "include", notes="original")
            context = research_trace.TraceContext("task", 42, request_id=str(uuid4()))
            save(self.path, "K", "exclude", notes="changed", trace_context=context)
            with closing(sqlite3.connect(self.path)) as conn, conn:
                entry_id, before, after = conn.execute(
                    "SELECT id,before_json,after_json FROM workspace_undo WHERE stage=?", (stage,)).fetchone()
                before, after = json.loads(before), json.loads(after)
                before["record"][3] = "old before"
                after["record"][3] = "old after"
                conn.execute("UPDATE workspace_undo SET before_json=?,after_json=? WHERE id=?",
                             (json.dumps(before), json.dumps(after), entry_id))
            self.assertTrue(workspace_undo.guard_matches(self.path, context, stage, entry_id))
            undo = research_trace.TraceContext("task", 42, source="undo", request_id=str(uuid4()))
            result = workspace_undo.undo(self.path, undo, stage, entry_id)
            self.assertEqual(result["decision"]["notes"], "original")
            self.assertNotIn("tags", result["decision"])
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT tags FROM decisions").fetchone(), ("",))
            self.assertEqual(conn.execute("SELECT tags FROM stage2_decisions").fetchone(), ("",))

    def test_upgrade_once_backs_up_only_if_needed(self):
        db.save_decision(self.path, "K", "include", notes="keep")
        fulltext.save_stage2(self.path, "K", "include", notes="keep full text")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE decisions SET tags='obsolete'")
            conn.execute("UPDATE stage2_decisions SET tags='old full text'")
            conn.execute("CREATE TABLE article_tag_marks(zotero_key TEXT, tag_id TEXT)")
            conn.execute("INSERT INTO article_tag_marks VALUES('K','mark')")
            conn.execute("CREATE TABLE preview(revision INTEGER)")
            conn.execute("INSERT INTO preview VALUES(1)")
            conn.execute("CREATE TRIGGER preview_update AFTER UPDATE ON decisions "
                         "BEGIN UPDATE preview SET revision=revision+1; END")
            revisions = conn.execute("SELECT * FROM team_vote_revisions ORDER BY stage").fetchall()
            advances = conn.execute("SELECT advances FROM team_vote_revision_meta").fetchone()
            timestamp = conn.execute("SELECT screened_at,updated_at FROM decisions").fetchone()
        db.migrate_legacy_decision_tags(self.path)
        self.assertIn(db.LEGACY_DECISION_TAGS_VERSION, review_workflow.migration_state(self.path))
        with patch.object(db, "clear_legacy_decision_tags", side_effect=AssertionError("second scan")):
            db.migrate_legacy_decision_tags(self.path)
        backup, = self.path.parent.glob("*retired-tags-v21*.bak")
        with closing(sqlite3.connect(backup)) as conn:
            self.assertEqual(conn.execute("SELECT tags FROM decisions").fetchone(), ("obsolete",))
            self.assertEqual(conn.execute("SELECT tags FROM stage2_decisions").fetchone(), ("old full text",))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT tags,notes FROM decisions").fetchone(), ("", "keep"))
            self.assertEqual(conn.execute("SELECT tags,notes FROM stage2_decisions").fetchone(), ("", "keep full text"))
            self.assertEqual(conn.execute("SELECT * FROM article_tag_marks").fetchall(), [("K", "mark")])
            self.assertEqual(conn.execute("SELECT * FROM team_vote_revisions ORDER BY stage").fetchall(), revisions)
            self.assertEqual(conn.execute("SELECT advances FROM team_vote_revision_meta").fetchone(), advances)
            self.assertEqual(conn.execute("SELECT screened_at,updated_at FROM decisions").fetchone(), timestamp)
            self.assertEqual(conn.execute("SELECT revision FROM preview").fetchone(), (1,))

    def test_upgrade_empty_library_skips_backup(self):
        with patch.object(research_trace, "_backup_before_schema_migration",
                          side_effect=AssertionError("empty library")):
            db.migrate_legacy_decision_tags(self.path)
        self.assertIn(db.LEGACY_DECISION_TAGS_VERSION, review_workflow.migration_state(self.path))

    def test_cleanup_restores_trigger_configuration_after_error(self):
        db.save_decision(self.path, "K", "include")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE decisions SET tags='historic'")
            conn.set_authorizer(lambda operation, table, *_: (
                sqlite3.SQLITE_DENY if operation == sqlite3.SQLITE_UPDATE and table == "decisions"
                else sqlite3.SQLITE_OK))
            with self.assertRaises(sqlite3.DatabaseError):
                db.clear_legacy_decision_tags(conn)
            conn.set_authorizer(None)
            self.assertTrue(conn.getconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER))
            self.assertEqual(conn.execute("SELECT tags FROM decisions").fetchone(), ("historic",))

    def test_failed_backup_keeps_legacy_rows_and_version(self):
        db.save_decision(self.path, "K", "include")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE decisions SET tags='historic'")
        with patch.object(research_trace, "_backup_before_schema_migration", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                db.migrate_legacy_decision_tags(self.path)
        self.assertNotIn(db.LEGACY_DECISION_TAGS_VERSION, review_workflow.migration_state(self.path))
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT tags FROM decisions").fetchone(), ("historic",))

    def test_migration_cleans_undo_history_without_editing_other_fields(self):
        state = {"record": ["include", "", "notes", "old", "t1", "t2"],
                 "fulltext": ["exclude", "reason", "keep", "old", "t3", "t4"],
                 "coding": [[2, "old", "timestamp"]]}
        with closing(sqlite3.connect(self.path)) as conn, conn:
            workspace_undo.begin_save(conn)
            conn.execute("INSERT INTO workspace_undo(task_id,actor_id,stage,zotero_key,before_json,after_json) "
                         "VALUES ('task','42','screen','K',?,?)", (json.dumps(state), json.dumps(state)))
        db.migrate_legacy_decision_tags(self.path)
        self.assertEqual(len(list(self.path.parent.glob("*retired-tags-v21*.bak"))), 1)
        state["record"][3] = state["fulltext"][3] = ""
        with closing(sqlite3.connect(self.path)) as conn:
            for raw in conn.execute("SELECT before_json,after_json FROM workspace_undo").fetchone():
                self.assertEqual(json.loads(raw), state)

    def test_migration_clears_title_snapshots_without_breaking_review_undo(self):
        db.save_decision(self.path, "K", "include", notes="original")
        fulltext.save_stage2(self.path, "K", "include", notes="full text")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO title_duplicate_reviews "
                         "(review_id,normalized_title,status,members_json,created_at,updated_at) "
                         "VALUES ('R','study','pending',?,'t1','t1')",
                         (json.dumps([{"zotero_key": "K"}]),))
            snapshot = db._title_review_snapshot(conn, "R")
            snapshot["screening"][0][4] = "old"
            snapshot["fulltext_decisions"][0][4] = "old full text"
            conn.execute("INSERT INTO title_duplicate_undo(review_id,actor,before_json,after_json) "
                         "VALUES ('R','reader',?,?)", (json.dumps(snapshot), json.dumps(snapshot)))
        db.migrate_legacy_decision_tags(self.path)
        with closing(sqlite3.connect(self.path)) as conn:
            expected = db._title_review_snapshot(conn, "R")
            for raw in conn.execute("SELECT before_json,after_json FROM title_duplicate_undo").fetchone():
                self.assertEqual(json.loads(raw), expected)
        self.assertTrue(db.title_duplicate_undo_available(self.path, "reader"))
        self.assertTrue(db.undo_title_duplicate_review(self.path, "reader"))

    def test_legacy_readonly_defers_cleanup(self):
        info = SimpleNamespace(task_id="task", dir=self.path.parent, degraded=True)
        runtime = WorkflowRuntime(lambda _: info, None, self.path.parent, lambda *_: True)
        user = {"username": "reader", "user_id": 42}
        runtime.readonly_context("task", user)
        runtime.context("task", user)
        self.assertNotIn(db.LEGACY_DECISION_TAGS_VERSION, review_workflow.migration_state(self.path))
        info.degraded = False
        runtime.context("task", user)
        self.assertIn(db.LEGACY_DECISION_TAGS_VERSION, review_workflow.migration_state(self.path))
        with patch.object(db, "migrate_legacy_decision_tags", side_effect=AssertionError("already migrated")):
            runtime.context("task", user)
