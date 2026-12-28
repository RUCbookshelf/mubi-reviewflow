"""Remove private working state from task transfer snapshots.

All writable paths here are temporary SQLite backup copies. Original database
names are used only to verify the location of referenced evidence images.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from coscreen import coding_evidence, db, legacy_tags
from coscreen import team_flow_receipts as receipts
from coscreen import team_terminal_facts as facts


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
            try:
                yield conn, _tables(conn)
            except (facts.TerminalFactsUnavailable, receipts.TeamFlowReceiptUnavailable,
                    AttributeError, KeyError, TypeError, RecursionError) as exc:
                raise ValueError("invalid handoff evidence") from exc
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
    db.clear_legacy_decision_tags(conn)
    legacy_tags.clean_private_history(conn)


def _collect_handoff_seal_changes(conn: sqlite3.Connection, tables: set[str],
                                  links: dict[str, str]) -> list[str]:
    """Index current and superseded seals across all copies before relinking receipts."""
    if facts.TABLE in tables:
        facts.clear_handoff_seal_tags_on(conn, links)
    if receipts.TABLE not in tables:
        return []
    receipts._require_prepared(conn)
    candidates = []
    for row in conn.execute(receipts._SELECT_RECORD):
        stored = receipts._record_from_row(row)
        evidence = stored["payload"]["internal_evidence"]
        voided = evidence.get("voided_seals", [])
        if not isinstance(voided, list):
            raise ValueError("invalid handoff seal history")
        for old in voided:
            new = facts.handoff_seal(old)
            if new is not None:
                links[old["seal_id"]] = new["seal_id"]
                links[old["payload_sha256"]] = new["payload_sha256"]
        if (voided or '"seal_id"' in stored["payload_json"]
                or '"authoritative_seal_id"' in stored["payload_json"]):
            candidates.append(stored["receipt_id"])
    return candidates


def _handoff_record_links(payload: dict, links: dict[str, str]) -> None:
    """Relink only the documented seal references, leaving user-entered text alone."""
    result = payload["result"]
    correction = result.get("correction") or {}
    references = []
    if isinstance(correction, dict):
        references.extend((correction.get("previous"), correction.get("in_effect")))
    for field in ("seals", "kept", "archived", "losers"):
        if isinstance(result.get(field), list):
            references.extend(result[field])
    for item in references:
        if isinstance(item, dict) and item.get("seal_id") in links:
            item["seal_id"] = links[item["seal_id"]]
            if item.get("payload_sha256") in links:
                item["payload_sha256"] = links[item["payload_sha256"]]
    if result.get("authoritative_seal_id") in links:
        result["authoritative_seal_id"] = links[result["authoritative_seal_id"]]
    # The retirement archive_evidence is a digest-only inventory bound to its
    # original watermark. Only voided_seals contains copies of the actual votes.
    for old in payload["internal_evidence"].get("voided_seals", []):
        new = facts.handoff_seal(old)
        if new is not None:
            old.update(new)
        if old.get("replaced_by") in links:
            old["replaced_by"] = links[old["replaced_by"]]


def _relink_receipts(conn: sqlite3.Connection, candidates: list[str],
                     links: dict[str, str]) -> None:
    receipts._require_prepared(conn)
    for receipt_id in candidates:
        stored = receipts._record_from_row(receipts._select_by_receipt_id(conn, receipt_id))
        payload = stored["payload"]
        _handoff_record_links(payload, links)
        encoded = receipts._canonical_json(payload)
        if encoded == stored["payload_json"]:
            continue
        # The receipt guard also rejects REPLACE. Scope this exception to a
        # single update on the private snapshot connection, preserving all DDL.
        flag = getattr(sqlite3, "SQLITE_DBCONFIG_ENABLE_TRIGGER", None)
        if flag is None or not hasattr(conn, "setconfig"):
            raise sqlite3.OperationalError("Team receipt handoff requires Python 3.12")
        enabled = conn.getconfig(flag)
        try:
            conn.setconfig(flag, False)
            conn.execute("UPDATE main.team_flow_receipts SET payload_json=?, payload_sha256=? "
                         "WHERE receipt_id=?", (encoded, receipts._sha256_text(encoded), receipt_id))
        finally:
            conn.setconfig(flag, enabled)
        updated = receipts._record_from_row(receipts._select_by_receipt_id(conn, receipt_id))
        if updated["payload"] != payload:
            raise ValueError("handoff receipt read-back mismatch")
        for item in updated["payload"]["internal_evidence"].get("voided_seals", []):
            if facts.handoff_seal(item) is not None:
                raise ValueError("handoff receipt retained a private tag")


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
    links: dict[str, str] = {}
    candidates: dict[Path, list[str]] = {}
    for live, copy in members:
        if live.resolve() == copy.resolve():
            raise ValueError("A handoff requires a separate snapshot")
        with _snapshot(copy) as (conn, tables):
            _private_state(conn, tables)
            candidates[copy] = _collect_handoff_seal_changes(conn, tables, links)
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
            candidates[path] = _collect_handoff_seal_changes(conn, tables, links)
    # A receipt in one library can refer to a seal held in a different one.
    if links:
        for path, ids in candidates.items():
            if ids:
                with _snapshot(path) as (conn, _):
                    _relink_receipts(conn, ids, links)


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
