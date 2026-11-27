"""Scoped, paged personal worklist projections using existing workflow rules."""
from contextlib import closing
import sqlite3

from fastapi import HTTPException
from coscreen import appraisal, coding, coding_evidence
from coscreen import review_workflow as store


def personal_worklist(runtime, task_id, user, workspace, offset, limit, source_id=None, status=None):
    queue = runtime.queue(task_id, user, "coding", source_id=source_id)
    ctx = runtime.context(task_id, user)
    rows = queue["queue"]
    if not runtime.is_team(task_id):
        # The legacy workflow fallback can include explicit full-text exclusions;
        # the coding module's queue excludes those dispositions.
        included = set(coding.coding_queue(ctx.actor_db))
        rows = [row for row in rows if row["zotero_key"] in included]
    unfiltered_total = len(rows)
    # With no filter only the requested page needs its detailed projection.
    if not status:
        rows = rows[offset:offset + limit]
    items = []
    if workspace == "coding":
        dimensions = coding.list_dimensions(ctx.actor_db)
        keys = [row["zotero_key"] for row in rows]
        complete = runtime._coding_evidence_read(
            coding_evidence.complete_keys, ctx.actor_db, ctx.owner_db, keys)
        if status:
            # Batch only the state needed to classify the full queue; detailed
            # evidence remains on the existing authoritative per-item path.
            all_values = coding.get_coding_values_all(ctx.actor_db)
            active_notes = set()
            with closing(store.connect(ctx.actor_db, read_only=True)) as conn:
                if store.has_table(conn, "coding_notes"):
                    images = store.has_table(conn, "coding_note_images")
                    query = ("SELECT n.zotero_key,n.text,"
                             "EXISTS(SELECT 1 FROM coding_note_images i WHERE i.note_id=n.id) "
                             "FROM coding_notes n JOIN coding_dimensions d ON d.id=n.dimension_id"
                             if images else
                             "SELECT n.zotero_key,n.text,0 FROM coding_notes n "
                             "JOIN coding_dimensions d ON d.id=n.dimension_id")
                    for key, text, has_image in conn.execute(query):
                        if (text or "").strip() or has_image:
                            active_notes.add(key)
        for row in rows:
            key = row["zotero_key"]
            values = all_values.get(key, {}) if status else coding.get_coding_values(ctx.actor_db, key)
            state = None if status else runtime.evidence_state(ctx, key)
            missing = [int(d["id"]) for d in dimensions
                       if not str(values.get(int(d["id"])) or "").strip()]
            active = any(str(v or "").strip() for v in values.values()) or (
                key in active_notes if status else any(
                    e.get("text", "").strip() or e.get("images")
                    for e in state["evidence"].values()))
            item_status = ("no_scheme" if not dimensions else
                      "complete" if key in complete else
                      "not_started" if not active else
                      "missing_values" if missing else "missing_evidence")
            if status and item_status != status:
                continue
            items.append({**row, "status": item_status, "missing_dimensions": missing,
                          **({"missing_evidence": state["missing_evidence"],
                              "mapping_issues": state["mapping_issues"]} if state else {})})
    else:
        try:
            with closing(store.connect(ctx.actor_db, read_only=True)) as conn:
                has_records = store.has_table(conn, "appraisal_records")
                for row in rows:
                    records = []
                    if has_records:
                        ids = conn.execute(
                            "SELECT tool_id FROM appraisal_records WHERE article_key=? ORDER BY tool_id",
                            (row["zotero_key"],)).fetchall()
                        for (tool_id,) in ids:
                            record = appraisal.load_record(conn, row["zotero_key"], tool_id)
                            try:
                                result = appraisal.aggregate(
                                    tool_id, record["responses"], variant=record["variant"],
                                    comments=record["comments"],
                                    overall=record["overall"].get("override"))
                                records.append({"tool_id": tool_id, "complete": result["complete"],
                                                "missing_items": result.get("missing_items", result.get("unanswered", []))})
                            except appraisal.AppraisalError:
                                records.append({"tool_id": tool_id, "complete": None,
                                                "missing_items": None})
                    items.append({**row, "status": "saved" if records else "not_started",
                                  "assessments": records})
        except (OSError, sqlite3.DatabaseError) as exc:
            raise HTTPException(503, "Assessment storage unavailable.") from exc
    if status:
        items = [item for item in items if item["status"] == status]
        total = len(items)
        items = items[offset:offset + limit]
        if workspace == "coding":
            for item in items:
                state = runtime.evidence_state(ctx, item["zotero_key"])
                item.update(missing_evidence=state["missing_evidence"],
                            mapping_issues=state["mapping_issues"])
    else:
        total = unfiltered_total
    return {"scope": "personal", "workspace": workspace, "offset": offset,
            "limit": limit, "total": total, "paused": queue["paused"],
            "policy_version": queue["policy_version"], "items": items}
