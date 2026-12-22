"""Validate a checked AI preview against the audit and live import in the write transaction."""
from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException

from coscreen import review_imports as store, review_workflow as workflow, runtime_switches
from custom_backend import import_ai_assist_api as ai
from custom_backend.import_review_actions import apply_bulk, bulk_eligibility
from custom_backend.import_review_presentation import suggested_keeper


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _manual(reason="conflict") -> dict:
    return {"eligible": False, "reason": reason}


def _audit_row(conn, task, batch, kind, item, audit_id):
    if not workflow.has_table(conn, "import_ai_suggestions"):
        return None
    row = conn.execute(
        "SELECT * FROM import_ai_suggestions WHERE id=? AND task_id=? AND batch_id=? "
        "AND item_kind=? AND item_id=?", (audit_id, task, batch, kind, item)).fetchone()
    return dict(row) if row else None


def _field_changes(rows, target, picks=None):
    """Only explicitly evidenced fills are safe. Placeholder strings count as existing text."""
    fills = {}
    for field in store.METADATA_FIELDS:
        values = [row.get(field) for row in rows]
        present = [v for v in values if v is not None and str(v).strip()]
        if not present:
            continue
        if any(store.is_blank(v) or v != present[0] for v in present):
            return None
        if len(present) == len(rows):
            continue
        if field not in ai.SENT_FIELDS:
            return None
        # Reject changes the model saw only in truncated form.
        value = present[0]
        if str(value).strip() != str(ai._bibliographic({field: value})[field]):
            return None
        choose = "left" if target.get(field) in present else "right"
        if picks is not None and picks.get(field) != choose:
            return None
        if choose == "right":
            fills[field] = value
    return fills


def _sources(rows, index):
    return [{"article": ai._bibliographic(article), "retain": i == index}
            for i, article in enumerate(rows)]


def _duplicate_plan(conn, batch, item, audit):
    candidate = store.candidate_row(conn, batch, item)
    if not bulk_eligibility(candidate)[0] or candidate.get("status") != "pending":
        return _manual()
    members = candidate["members"]
    record_ids = [m["ref_id"] for m in members if m["ref_type"] == "record"]
    if not record_ids:
        return _manual()
    keeper = suggested_keeper(members, store.import_order(conn, record_ids, batch_id=batch))
    keeper_field = "keeper_key" if keeper["keeper_key"] else "keeper_record_id"
    keeper_type = "active" if keeper_field == "keeper_key" else "record"
    target = (keeper_type, keeper[keeper_field])
    rows, touches = [], []
    index = None
    for i, member in enumerate(members):
        ref = member["ref_id"]
        if member["ref_type"] == "active":
            if store.canonical(conn, ref) != ref or not member.get("article"):
                return _manual()
            article = member["article"]
        else:
            record = member["record"]
            if (not record or record["state"] != "staged" or record.get("canonical_key")
                    or record.get("target_record_id") or not record.get("article")):
                return _manual()
            article = record["article"]
        if (member["ref_type"], ref) == target:
            index = i
        rows.append(store.metadata(article))
        touches.append(member["ref_type"] + ":" + ref)
    if index is None:
        return _manual()
    fills = _field_changes(rows, rows[index])
    if fills is None:
        return _manual()
    payload = {"kind": "duplicate_group", "members": [ai._bibliographic(r) for r in rows]}
    return _proof(audit, rows, index, payload, "duplicate", fills, touches,
                  {"kind": "candidate", "id": item, keeper_field: target[1]})


def _metadata_plan(conn, batch, item, audit):
    row = conn.execute(
        "SELECT m.canonical_key,m.before_json,m.incoming_json FROM workflow_import_metadata m "
        "JOIN workflow_import_members b ON m.record_id=b.record_id "
        "WHERE b.batch_id=? AND m.record_id=? AND m.action IS NULL", (batch, item)).fetchone()
    if not row:
        return _manual("stale")
    key = store.canonical(conn, row["canonical_key"])
    current = conn.execute("SELECT * FROM articles WHERE zotero_key=?", (key,)).fetchone()
    before = store.metadata(json.loads(row["before_json"]))
    incoming = store.metadata(json.loads(row["incoming_json"]))
    if (not current or row["canonical_key"] != key or store.metadata(dict(current)) != before
            or store.metadata(store.working_copy(conn, item)) != incoming
            or store.record_target(conn, item)[0] != key):
        return _manual("stale")
    rows = [before, incoming]
    if not bulk_eligibility({"status": "pending", "members": [{"article": r} for r in rows]})[0]:
        return _manual()
    picks = json.loads(audit["field_picks_json"] or "{}")
    if (not isinstance(picks, dict) or not picks or not set(picks).issubset(ai.SENT_FIELDS)
            or any(side not in ("left", "right") for side in picks.values())):
        return _manual("uncertain")
    fills = _field_changes(rows, before, picks)
    if fills is None:
        return _manual()
    if not fills and not any(before.get(field) and not incoming.get(field) for field in ai.SENT_FIELDS):
        return _manual("uncertain")
    payload = {"kind": "metadata_diff", "left": ai._bibliographic(before), "right": ai._bibliographic(incoming)}
    return _proof(audit, rows, 0, payload, "fill" if fills else "keep", fills,
                  ["record:" + item, "active:" + key], {"kind": "metadata", "id": item})


def _proof(audit, rows, index, payload, operation, fills, touches, action):
    message = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    system = ai._SYSTEM_PROMPT
    if audit["model_kind"] == "decision":
        body = ai.decision_model.duplicate_request(payload, model=audit["model"])
        system = json.dumps(body["questions"], ensure_ascii=False, sort_keys=True)
    if (len(message) > ai.MAX_DIGEST_INPUT_CHARS // 2 or
            ai._request_digest(system, message, audit["model"],
                               prompt_version=audit["prompt_version"]) != audit["request_digest"]):
        return _manual("stale")
    return {"eligible": True, "operation": operation, "fills": fills, "action": action,
            "touches": touches, "sources": _sources(rows, index), "_source_digest": _digest(rows)}


def describe_review(conn, task, batch, kind, item, audit_id, profile):
    """A preview is advisory. Rebuild it instead of trusting any fields supplied by the browser."""
    audit = _audit_row(conn, task, batch, kind, item, audit_id)
    if not audit or not profile:
        return _manual("stale")
    decision = profile["kind"] == "decision"
    if decision and kind != "duplicate_group":
        return _manual("uncertain")
    expected_version = ai.decision_model.DECISION_PROMPT_VERSION if decision else ai.PROMPT_VERSION
    if (audit.get("model_kind") != profile["kind"] or audit["model"] != profile["model"]
            or audit["provider"] != profile["provider"] or audit["prompt_version"] != expected_version
            or audit["status"] != "ok" or audit["verdict"] != "same" or not audit["rationale_zh"]
            or not 0.9 <= (audit["confidence"] or 0) <= 1 or audit["warnings_json"] != "[]"):
        return _manual("uncertain")
    try:
        if kind == "duplicate_group":
            plan = _duplicate_plan(conn, batch, item, audit)
        elif kind == "metadata_diff":
            plan = _metadata_plan(conn, batch, item, audit)
        else:
            return _manual()
    except (KeyError, ValueError, TypeError, AttributeError):
        return _manual("stale")
    if plan["eligible"]:
        digest = _digest([audit, plan, profile])
        plan.pop("_source_digest")
        plan["action"].update(ai_suggestion_id=str(audit["id"]), ai_preview_digest=digest)
    return plan


def _conflict():
    return ai._item_unavailable("请刷新批次后重新预览。")


def apply_review_batch(conn, ctx, batch, actions, user, version, profile_reader):
    if not ctx.can_manage:
        raise HTTPException(403, "Only the task owner can review imports.")
    if not runtime_switches.IMPORT_AI_BATCH_REVIEW or version is None or not 1 <= len(actions) <= 100:
        raise _conflict()
    profile = profile_reader(ctx.info, user)
    if not profile:
        raise _conflict()
    plans, touched = [], set()
    for action in actions:
        kind = "duplicate_group" if action["kind"] == "candidate" else "metadata_diff"
        plan = describe_review(conn, ctx.info.task_id, batch, kind, action["id"],
                               action.get("ai_suggestion_id"), profile)
        supplied = {k: v for k, v in action.items() if v is not None}
        if (not plan["eligible"] or supplied != plan["action"] or touched.intersection(plan["touches"])
                or (plans and plan["operation"] != plans[0]["operation"])):
            raise _conflict()
        plans.append(plan)
        touched.update(plan["touches"])

    actor = str(user["user_id"])
    if plans[0]["operation"] == "duplicate":
        result = apply_bulk(conn, batch, actions, actor)
        summary = result.get("merge_fill", {})
        expected = {}
        for plan in plans:
            for field in plan["fills"]:
                expected[field] = expected.get(field, 0) + 1
        if summary.get("doi_collision") or summary.get("skipped") or summary.get("fields", {}) != expected:
            raise _conflict()
        return result
    for plan in plans:
        picks = {field: "incoming" for field in plan["fills"]}
        result = store.decide_metadata(conn, batch, plan["action"]["id"],
                                       "field_picks" if picks else "keep_existing", actor, picks=picks)
        if result:
            raise _conflict()
    return {}
