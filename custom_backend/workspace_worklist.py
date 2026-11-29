"""Scoped, paged personal worklist projections using existing workflow rules."""
from contextlib import closing
import sqlite3
import json

from fastapi import HTTPException
from coscreen import appraisal, coding, coding_evidence
from coscreen import review_workflow as store


def shared_coding_worklist(runtime, task_id, user, offset, limit, source_id,
                           status, collaboration_db, dimensions, owner_db=None):
    """Project authorized report/field submissions without exposing rater values.

    A consensus only covers the exact latest submissions used to create it.
    Historical field definitions are not compared to the current definition.
    """
    queue = runtime.queue(task_id, user, "coding", source_id=source_id)
    rows = queue["queue"] if status else queue["queue"][offset:offset + limit]
    fields = {str(d["id"]): {key: d[key] for key in
              ("id", "name", "dtype", "options", "multi_select", "unit")}
              for d in dimensions}
    try:
        with closing(store.connect(collaboration_db, read_only=True)) as conn:
            has_raters = store.has_table(conn, "coding_rater_records")
            has_consensus = store.has_table(conn, "coding_consensus_records")
            items = []
            for row in rows:
                key = row["zotero_key"]
                cells = []
                for field_key, definition in fields.items():
                    raters = conn.execute(
                        "SELECT r.id,r.value_json,r.source_json FROM coding_rater_records r "
                        "WHERE r.item_key=? AND r.field_key=? AND r.version=(SELECT MAX(x.version) "
                        "FROM coding_rater_records x WHERE x.item_key=r.item_key AND x.field_key=r.field_key AND x.rater_id=r.rater_id)",
                        (key, field_key)).fetchall() if has_raters else []
                    consensus = conn.execute(
                        "SELECT id,source_json FROM coding_consensus_records WHERE item_key=? AND field_key=? ORDER BY version DESC LIMIT 1",
                        (key, field_key)).fetchone() if has_consensus else None
                    try:
                        stale = any(json.loads(r[2]).get("_reviewflow_field") != definition for r in raters)
                        stale |= bool(consensus and json.loads(consensus[1]).get("_reviewflow_field") != definition)
                        values = {json.dumps(json.loads(r[1]), sort_keys=True, ensure_ascii=False) for r in raters}
                    except (ValueError, TypeError, AttributeError):
                        stale, values = True, set()
                    sources = ({r[0] for r in conn.execute(
                        "SELECT rater_record_id FROM coding_consensus_sources WHERE consensus_id=?", (consensus[0],))}
                        if consensus and store.has_table(conn, "coding_consensus_sources") else set())
                    current_ids = {r[0] for r in raters}
                    cell_status = ("revision_mismatch" if stale else
                                   "consensus" if consensus and sources == current_ids else
                                   "disagreement" if len(values) > 1 else
                                   "pending_review" if raters or consensus else "not_started")
                    cells.append({"field_key": field_key, "name": definition["name"], "status": cell_status})
                priority = ("revision_mismatch", "disagreement", "pending_review", "not_started", "consensus")
                state = next((s for s in priority if any(c["status"] == s for c in cells)), "no_scheme")
                if not status or state == status:
                    items.append({**row, "status": state, "fields": cells})
    except (OSError, sqlite3.DatabaseError) as exc:
        raise HTTPException(503, "Coding collaboration storage unavailable.") from exc
    total = len(items) if status else len(queue["queue"])
    items = items[offset:offset + limit] if status else items
    if owner_db is not None:
        try:
            with closing(store.connect(owner_db, read_only=True)) as conn:
                effect_tables = [store.has_table(conn, name) for name in ("review_effects", "review_effect_versions")]
                rob_tables = [store.has_table(conn, name) for name in ("rob_assessments", "rob_assessment_links", "rob_assessment_revisions", "rob_assessment_revision_links")]
                if any(rob_tables) and not all(rob_tables):
                    raise sqlite3.DatabaseError("incomplete assessment link storage")
                if all(effect_tables):
                    for item in items:
                        key = item["zotero_key"]
                        counts_sql = (
                            "(SELECT COUNT(*) FROM rob_assessment_links l JOIN rob_assessments a ON a.record_id=l.record_id WHERE l.result_id=v.result_id AND l.effect_version_id=v.effect_version_id AND json_extract(a.record_json,'$.source.report_id')=?),"
                            "(SELECT COUNT(*) FROM rob_assessment_revision_links l JOIN rob_assessment_revisions a ON a.record_id=l.record_id AND a.revision=l.revision WHERE l.result_id=v.result_id AND l.effect_version_id=v.effect_version_id AND json_extract(a.record_json,'$.source.report_id')=?) "
                        ) if all(rob_tables) else "0,0 "
                        versions = conn.execute(
                            "SELECT v.result_id,v.effect_version_id,v.revision,"
                            "v.effect_version_id=(SELECT x.effect_version_id FROM review_effect_versions x WHERE x.result_id=v.result_id ORDER BY x.revision DESC LIMIT 1),"
                            + counts_sql +
                            "FROM review_effect_versions v JOIN review_effects e ON e.result_id=v.result_id "
                            "WHERE v.source_key=? ORDER BY v.result_id,v.revision DESC", (key, key, key) if all(rob_tables) else (key,)).fetchall()
                        item["effect_versions"] = [dict(zip(("result_id", "effect_version_id", "revision", "current", "linked_assessments", "linked_revisions"), row)) for row in versions]
        except (OSError, sqlite3.DatabaseError) as exc:
            raise HTTPException(503, "Effect assessment links unavailable.") from exc
    return {"scope": "shared", "workspace": "coding", "offset": offset,
            "limit": limit, "total": total, "paused": queue["paused"],
            "policy_version": queue["policy_version"], "items": items}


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
                            snapshot = record.get("tool_snapshot")
                            version_status = ("historical" if snapshot and snapshot != appraisal.get_tool(tool_id)
                                              else "current" if snapshot else "unknown")
                            if version_status == "historical":
                                records.append({"tool_id": tool_id, "complete": None,
                                                "missing_items": None, "version_status": version_status})
                                continue
                            try:
                                result = appraisal.aggregate(
                                    tool_id, record["responses"], variant=record["variant"],
                                    comments=record["comments"],
                                    overall=record["overall"].get("override"))
                                records.append({"tool_id": tool_id, "complete": result["complete"], "version_status": version_status,
                                                "missing_items": result.get("missing_items", result.get("unanswered", []))})
                            except appraisal.AppraisalError:
                                records.append({"tool_id": tool_id, "complete": None, "version_status": version_status,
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
