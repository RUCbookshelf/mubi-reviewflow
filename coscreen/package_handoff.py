"""Remove private working state from task transfer snapshots.

All writable paths here are temporary SQLite backup copies. Original database
names are used only to verify the location of referenced evidence images.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from coscreen import coding_evidence


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {name.lower() for name, in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


@contextmanager
def _snapshot(path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA secure_delete=ON")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn, _tables(conn)
        # Also discard deleted content that pre-dates this export, including
        # freelist pages copied by SQLite's backup API.
        conn.execute("VACUUM")


def _private_state(conn: sqlite3.Connection, tables: set[str]) -> None:
    if "reading_personal" in tables:
        conn.execute("DELETE FROM reading_personal")
    if "arbitration_personal" in tables:
        conn.execute("DELETE FROM arbitration_personal")
    if "article_tag_marks" in tables:
        conn.execute("DELETE FROM article_tag_marks")
    if "highlights" in tables:
        conn.execute("DELETE FROM highlights")
    if "keyword_highlight_state" in tables:
        conn.execute("DELETE FROM keyword_highlight_state")
    if "keyword_highlight_sets" in tables:
        conn.execute("DELETE FROM keyword_highlight_sets")
    if "workspace_undo" in tables:
        conn.execute("DELETE FROM workspace_undo")
    if "workflow_form_requests" in tables:
        conn.execute("DELETE FROM workflow_form_requests")
    if "workflow_import_undo" in tables:
        conn.execute("DELETE FROM workflow_import_undo")
    if "title_duplicate_undo" in tables:
        conn.execute("DELETE FROM title_duplicate_undo")
    if "trace_events" in tables:
        conn.execute("DELETE FROM trace_events")
    if "trace_operations" in tables:
        conn.execute("DELETE FROM trace_operations")
    if "trace_clear_operations" in tables:
        conn.execute("DELETE FROM trace_clear_operations")
    if "trace_write_operations" in tables:
        conn.execute("DELETE FROM trace_write_operations")
    if "trace_field_lifecycles" in tables:
        conn.execute("DELETE FROM trace_field_lifecycles")
    if "trace_settings" in tables:
        conn.execute("DELETE FROM trace_settings")
    if "report_evidence_requests" in tables:
        conn.execute("DELETE FROM report_evidence_requests")
    if "report_evidence_state" in tables:
        conn.execute("DELETE FROM report_evidence_state WHERE actor != '*'")
        conn.execute("UPDATE report_evidence_state SET previous=NULL")
        if any(r[1] == "previous_stage" for r in conn.execute("PRAGMA table_info(report_evidence_state)")):
            conn.execute("UPDATE report_evidence_state SET previous_stage=NULL")
    if "batch_decision_previews" in tables:
        conn.execute("DELETE FROM batch_decision_previews")
    if "workflow_skip_order" in tables:
        conn.execute("DELETE FROM workflow_skip_order")
    if "workflow_random_order" in tables:
        conn.execute("DELETE FROM workflow_random_order")
    if "ai_suggestions" in tables:
        conn.execute("DELETE FROM ai_suggestions")
    if "import_ai_suggestions" in tables:
        conn.execute("DELETE FROM import_ai_suggestions")
    if "review_correction_preview_details" in tables:
        conn.execute("DELETE FROM review_correction_preview_details")
    if "review_correction_previews" in tables:
        conn.execute("DELETE FROM review_correction_previews")
    if "pilot_attempts" in tables:
        conn.execute("DELETE FROM pilot_attempts WHERE status='in_progress' OR "
                     "set_id IN (SELECT id FROM pilot_sets WHERE status='draft')")
        if "pilot_decisions" in tables:
            conn.execute("DELETE FROM pilot_decisions WHERE attempt_id NOT IN (SELECT id FROM pilot_attempts)")
        if "pilot_skips" in tables:
            conn.execute("DELETE FROM pilot_skips")
        if "pilot_results" in tables:
            conn.execute("DELETE FROM pilot_results WHERE attempt_id NOT IN (SELECT id FROM pilot_attempts)")
    if "pilot_sets" in tables:
        conn.execute("DELETE FROM pilot_sets WHERE status='draft'")
        if "pilot_gold" in tables:
            conn.execute("DELETE FROM pilot_gold WHERE set_id NOT IN (SELECT id FROM pilot_sets)")
        if "pilot_items" in tables:
            conn.execute("DELETE FROM pilot_items WHERE set_id NOT IN (SELECT id FROM pilot_sets)")


def _retain_submissions(conn: sqlite3.Connection, tables: set[str], source: Path,
                        owner: sqlite3.Connection, owner_path: Path) -> None:
    keys = set()
    if "coding_values" in tables:
        keys.update(row[0] for row in conn.execute("SELECT DISTINCT zotero_key FROM coding_values"))
    if "coding_notes" in tables:
        keys.update(row[0] for row in conn.execute("SELECT DISTINCT zotero_key FROM coding_notes"))
    if "meta" in tables:
        keys.difference_update(row[0] for row in conn.execute(
            "SELECT substr(key,14) FROM meta WHERE key GLOB 'coding_draft:*'"))
        conn.execute("DELETE FROM meta WHERE key GLOB 'coding_draft:*'")
    complete = coding_evidence.complete_keys(
        source, owner_path, list(keys), actor_conn=conn, owner_conn=owner) if keys else set()
    conn.execute("CREATE TEMP TABLE submitted_keys (key TEXT PRIMARY KEY)")
    conn.executemany("INSERT INTO submitted_keys(key) VALUES (?)", ((key,) for key in complete))
    if "coding_values" in tables:
        conn.execute("DELETE FROM coding_values WHERE zotero_key NOT IN (SELECT key FROM temp.submitted_keys)")
    if "coding_notes" in tables:
        conn.execute("DELETE FROM coding_notes WHERE zotero_key NOT IN (SELECT key FROM temp.submitted_keys)")
        if "coding_note_images" in tables:
            conn.execute("DELETE FROM coding_note_images WHERE note_id NOT IN (SELECT id FROM coding_notes)")
        if "workflow_pdf_quotes" in tables:
            conn.execute("DELETE FROM workflow_pdf_quotes WHERE note_id NOT IN (SELECT id FROM coding_notes)")
    conn.execute("DROP TABLE temp.submitted_keys")


def sanitize_snapshots(members: list[tuple[Path, Path]], owner_slug: str | None,
                       shared: list[Path]) -> None:
    owner_path = next((copy for live, copy in members if live.stem == owner_slug), None)
    for live, copy in members:
        if live.resolve() == copy.resolve():
            raise ValueError("A handoff requires a separate snapshot")
        with _snapshot(copy) as (conn, tables):
            _private_state(conn, tables)
            if owner_path is None or owner_path == copy:
                _retain_submissions(conn, tables, live, conn, copy)
            else:
                with closing(sqlite3.connect(owner_path.as_uri() + "?mode=ro", uri=True)) as owner:
                    owner.row_factory = sqlite3.Row
                    owner.execute("PRAGMA trusted_schema=OFF")
                    owner.execute("BEGIN")
                    _retain_submissions(conn, tables, live, owner, owner_path)
    for path in shared:
        with _snapshot(path) as (conn, tables):
            _private_state(conn, tables)


def sanitize_search(path: Path) -> None:
    """Keep finalized and historical strategies and their immutable snapshots."""
    try:
        with _snapshot(path) as (conn, tables):
            conn.execute("DELETE FROM search_strategies WHERE status='draft'")
            if "search_quality_press_reviews" in tables:
                conn.execute("DELETE FROM search_quality_press_reviews WHERE status='draft' OR "
                             "strategy_id NOT IN (SELECT id FROM search_strategies)")
                conn.execute("DELETE FROM search_quality_press_events")
            if "search_quality_runs" in tables:
                conn.execute("DELETE FROM search_quality_runs WHERE strategy_id NOT IN "
                             "(SELECT id FROM search_strategies)")
                conn.execute("DELETE FROM search_quality_run_summaries WHERE run_id NOT IN "
                             "(SELECT id FROM search_quality_runs)")
                conn.execute("DELETE FROM search_quality_run_items WHERE run_id NOT IN "
                             "(SELECT id FROM search_quality_runs)")
                if "search_quality_run_records" in tables:
                    conn.execute("DELETE FROM search_quality_run_records WHERE run_id NOT IN "
                                 "(SELECT id FROM search_quality_runs)")
    except (sqlite3.Error, OSError) as exc:
        raise ValueError("search_database_invalid") from exc
