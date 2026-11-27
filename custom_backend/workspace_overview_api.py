"""Read-only workspace overview. Never initialize or synchronize task storage."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Callable, Any

from fastapi import Depends, HTTPException
from coscreen import coding_evidence, review_workflow as store, task_collaboration

# Bound by integration to the RF-RY-03 read service; never call an HTTP route.
FulltextAggregate = Callable[[str, dict, str | None], dict[str, Any]]


def _item(name, stage, unit, *, count=None, state="unavailable", access=False,
          action=None, reason=None):
    return {"id": name, "stage": stage, "count": count, "count_state": state,
            "count_unit": unit, "access": access,
            "action": {"page": action, "scope": "task"} if access and action else None,
            "reason_code": reason}


def _import_counts(ctx):
    # No migration on read; old schemas that lack these tables are unknown.
    if not ctx.owner_db.is_file():
        return None
    with closing(store.connect(ctx.owner_db, read_only=True)) as conn:
        required = ("workflow_import_metadata", "workflow_import_candidates", "workflow_source_records")
        if not all(store.has_table(conn, table) for table in required):
            return None
        return {
            "metadata_review": conn.execute("SELECT COUNT(*) FROM workflow_import_metadata WHERE action IS NULL").fetchone()[0],
            "identity_review": conn.execute("SELECT COUNT(*) FROM workflow_import_candidates WHERE kind='identity_conflict' AND status IN ('pending','undecided')").fetchone()[0],
            "activation": conn.execute("SELECT COUNT(*) FROM workflow_source_records WHERE state='staged'").fetchone()[0],
        }


def _team_stage_count(runtime, ctx, user, stage):
    """Same keyed eligibility and completion as the protected team queue."""
    from coscreen import review_corrections
    from coscreen.team_flow_types import TeamOperation
    from coscreen.team_history_guard import adjudicated_history_keys_on
    from custom_backend.team_keyed_reads import protected_keyed_read_scope
    from custom_backend.team_screening_runtime import team_chain_view, team_stage_view, TeamFlowUnavailableError
    try:
        archived = review_corrections.archived_report_keys_for(ctx.owner_db)
        domain = tuple(r["zotero_key"] for r in runtime.article_rows(ctx.owner_db, compact=True)
                       if r.get("is_duplicate_of") is None and r["zotero_key"] not in archived)
        if not domain:
            return 0
        target = {"screen": None, "fulltext": "stage2", "coding": "coding"}[stage]
        view_stage = {"screen": "stage1", "fulltext": "stage2", "coding": None}[stage]
        with protected_keyed_read_scope(runtime, ctx.info, dict(user),
                operation=TeamOperation(name="work_items_read", stage=stage), item_keys=domain) as scope:
            ctx.team_read_scope = scope
            try:
                chain = team_chain_view(scope, target, item_keys=domain) if target else None
                view = team_stage_view(scope, view_stage, item_keys=domain) if view_stage else None
                links = store.source_links(ctx.owner_db)
                allowed = set(runtime.allowed_sources(ctx, stage))
                own_votes = runtime._own_vote_rows(ctx, scope, stage, domain)
                canonical = set(scope.canonical_keys())
                completed = set(view.completion) if view else set()
                protected = adjudicated_history_keys_on(
                    scope.collab_connection(), task_id=scope.task_id, stage=stage)
                pending = 0
                for key in domain:
                    if key not in canonical or not (set(links.get(key) or {store.UNASSIGNED}) & allowed):
                        continue
                    if (view and key in view.issues) or (chain and key in chain.issues):
                        # An unresolved issue means the exact count is unknown.
                        return None
                    if chain and (chain.chain.get(key) is None or not chain.chain[key].cleared):
                        continue
                    if key not in own_votes and key not in completed and key not in protected:
                        pending += 1
                return pending
            finally:
                ctx.team_read_scope = None
    except TeamFlowUnavailableError:
        return None


def build_workspace_overview(runtime, task_id: str, user: dict,
                             fulltext_aggregate: FulltextAggregate | None = None, account_lookup=None) -> dict:
    ctx = runtime.readonly_context(task_id, user)
    try:
        settings = store.settings(ctx.owner_db)
        role = (task_collaboration.resolve_business_role(ctx.collaboration_db,
                    user_id=user["user_id"], task_id=ctx.info.task_id)
                if ctx.task_kind == "team" else None)
        items = []
        missing_role = bool(role and (role.get("role") is None or role.get("conflict")))
        items.append(_item("owner_role", "management", "role", count=int(missing_role) if ctx.can_manage and role else None,
                           state="known" if ctx.can_manage and role else "not_applicable",
                           access=bool(ctx.can_manage and missing_role), action="task_members",
                           reason="team_role_unconfigured" if missing_role else None))
        imports = _import_counts(ctx) if ctx.can_manage else None
        for name, unit in (("metadata_review", "record"), ("identity_review", "identity_group"),
                           ("activation", "source_record")):
            items.append(_item(name, "import", unit,
                count=imports[name] if imports is not None else None,
                state="known" if imports is not None else "unavailable",
                access=ctx.can_manage, action="import_review",
                reason=None if imports is not None else ("overview.import_unavailable" if ctx.can_manage else "overview.management_required")))
        # Personal queue: eligible/scoped and saved_rows are read-only, with the
        # same archive and source policies as the existing queue. Team requires
        # a keyed protected snapshot and is deliberately not approximated here.
        for stage, name in (("screen", "personal_screen"), ("fulltext", "personal_fulltext"), ("coding", "coding_continue")):
            policy = settings["stages"][stage]
            reason = None
            if ctx.info.degraded:
                reason = "task_read_only"
            elif role and missing_role:
                reason = "team_role_unconfigured" if not role.get("conflict") else "team_role_conflict"
            elif role and stage == "coding" and role.get("role") != "coder":
                reason = "team_role_denied"
            elif role and stage != "coding" and role.get("role") == "reconciler" and not role.get("screening_enabled"):
                reason = "screening_not_enabled"
            elif policy["mode"] == "paused":
                reason = "stage_paused"
            elif not runtime.allowed_sources(ctx, stage):
                reason = "source_scope_empty"
            access = reason is None
            count = None
            state = "unavailable"
            if ctx.task_kind == "team" and access and stage != "coding":
                count = _team_stage_count(runtime, ctx, user, stage)
                state = "known" if count is not None else "unavailable"
            elif ctx.task_kind != "team" and ctx.actor_db.is_file():
                rows, saved = runtime.eligible(ctx, stage)
                keys = [row["zotero_key"] for row in runtime.scoped(ctx, stage, rows)]
                if stage == "coding":
                    count = len(keys) - len(coding_evidence.complete_keys(ctx.actor_db, ctx.owner_db, keys))
                else:
                    count = sum(not bool(saved.get(key)) for key in keys)
                state = "known"
            items.append(_item(name, stage, "report", count=count, state=state,
                               access=access, action=stage, reason=reason or ("overview.count_unavailable" if state != "known" else None)))
        # No session is opened and no opposing decisions are inspected.
        adjudicate = bool(role and role.get("role") == "reconciler" and not missing_role and not ctx.info.degraded)
        items.append(_item("adjudication", "adjudication", "disagreement_report",
                           state="unavailable" if ctx.task_kind == "team" else "not_applicable",
                           access=adjudicate, action="arbitration",
                           reason="overview.adjudication_count_unavailable" if adjudicate else "team_role_denied"))
        full = next(item for item in items if item["id"] == "personal_fulltext")
        ft = _item("fulltext_retrieval", "fulltext", "report", access=full["access"],
                   action="fulltext_worklist", reason=full["reason_code"])
        if fulltext_aggregate is not None and ft["access"]:
            try:
                aggregate = fulltext_aggregate(ctx.info.task_id, user, None)
            except HTTPException as exc:
                if exc.status_code not in (409, 503):
                    raise
                ft["reason_code"] = "overview.fulltext_unavailable"
            else:
                ft.update(count=aggregate["needs_attention"], count_state="known", reason_code=None,
                          scope=aggregate["scope"], policy_version=aggregate["policy_version"])
        items.insert(-1, ft)
        team_progress = {"count_state": "not_applicable"}
        if ctx.task_kind == "team":
            team_progress = {"count_state": "unavailable", "reason_code": "overview.team_progress_unavailable"}
            if account_lookup:
                from custom_backend.team_progress import list_team_progress
                ids = task_collaboration.list_participant_ids(ctx.collaboration_db,
                            actor_user_id=user["user_id"], task_id=ctx.info.task_id)
                accounts = [account_lookup(uid) for uid in ids]
                if all(accounts):
                    members = list_team_progress(ctx.info.task_id, [a["username"] for a in accounts],
                                                 runtime.data_dir, owner_db=ctx.owner_db)
                    team_progress = {"count_state": "known", "members": members}
        return {"task": {"task_id": ctx.info.task_id, "name": ctx.info.display_name,
                         "kind": ctx.task_kind, "can_manage": ctx.can_manage,
                         "business_role": role.get("role") if role else None},
                "as_of": datetime.now(timezone.utc).isoformat(), "items": items,
                "team_progress": team_progress}
    except (sqlite3.DatabaseError, OSError) as exc:
        raise runtime._screener_library_503() from exc


def register_workspace_overview_routes(app, require_user, fulltext_aggregate: FulltextAggregate | None = None, account_lookup=None):
    @app.get("/api/tasks/{task_id}/workspace-overview")
    def workspace_overview(task_id: str, user: dict = Depends(require_user)) -> dict:
        return build_workspace_overview(app.state.review_workflow, task_id, user, fulltext_aggregate, account_lookup)
