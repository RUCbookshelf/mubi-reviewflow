"""Task-shared manual RoB records anchored to one canonical effect store."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Any, Callable

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response

from coscreen import db, review_analysis, review_corrections, task_collaboration
from coscreen.analysis_storage import load_analysis_run
from coscreen.risk_of_bias_contract import (
    RobContractError, build_chart_data, from_legacy_row, mapping_catalog,
)
from coscreen.rob_storage import list_records, save_consensus, save_record
from coscreen.rob_v2_sensitivity import RobV2SensitivityError, analyze
from custom_backend import auth
from custom_backend.analysis_audit_report import audit_response

#: A consensus needs independent assessments from at least this many people.
#: It is the floor the consensus save route and storage already enforce.
REQUIRED_ASSESSORS = 2

#: The one analysis type the shared sensitivity route stores.
SHARED_SENSITIVITY_ANALYSIS = "rob_v2_exclusion_sensitivity"

# Reports of every study, with the report title; old and composite report
# layouts both carry these two columns.
_CATALOG_REPORTS_SQL = (
    "SELECT r.study_id,s.label,r.zotero_key,a.title FROM review_reports r "
    "LEFT JOIN review_studies s ON s.id=r.study_id "
    "LEFT JOIN articles a ON a.zotero_key=r.zotero_key "
    "ORDER BY r.study_id,r.zotero_key")

# Every saved version of every result, newest revision last within a result.
_CATALOG_RESULT_VERSIONS_SQL = (
    "SELECT v.result_id,v.study_id,v.comparison,v.outcome,v.timepoint,"
    "v.effect_version_id,v.revision,v.measure,v.selected "
    "FROM review_effect_versions v "
    "ORDER BY v.comparison,v.outcome,v.timepoint,v.study_id,v.result_id,v.revision")

# Pages of one analysis type. The specification is the small column; the frozen
# inputs and results are never read here. A damaged specification never matches.
_SHARED_RUNS_SQL = (
    "SELECT rowid,run_id,created_at,specification_json FROM analysis_runs "
    "WHERE CASE WHEN json_valid(specification_json) "
    "THEN json_extract(specification_json,'$.analysis_type') END=? "
    "ORDER BY rowid DESC LIMIT ?")
_SHARED_RUNS_BEFORE_SQL = (
    "SELECT rowid,run_id,created_at,specification_json FROM analysis_runs "
    "WHERE rowid<? AND CASE WHEN json_valid(specification_json) "
    "THEN json_extract(specification_json,'$.analysis_type') END=? "
    "ORDER BY rowid DESC LIMIT ?")
_SHARED_RUN_FIELDS = ("framework", "tool_version", "variant", "selector",
                      "judgement_target", "exclude_judgements", "model", "ci_method")


def register_rob_shared_routes(
    app: Any, require_user: Callable[..., dict], task_or_404: Callable[[str], Any],
    shared_db: Callable[[Any], Any], authorize: Callable[[Any, dict, str], bool],
    contract_error: Callable[[RobContractError], HTTPException],
) -> None:
    """Register shared RoB routes; the host supplies canonical owner DB and ACL."""

    def bad(status: int, code: str, message: str) -> HTTPException:
        return HTTPException(status, {"error_code": code, "message_key": "analysis.rob." + code,
                                      "params": {}, "details": message, "message": message})

    def context(task_id: str, user: dict, action: str):
        info = task_or_404(task_id)
        if authorize(info, user, action) is not True:
            raise bad(403, "rob_access_denied", "Task RoB access denied.")
        return info, shared_db(info)

    @app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared", status_code=201)
    def create_independent(task_id: str, body: dict, user: dict = Depends(require_user)):
        _, path = context(task_id, user, "coding:submit")
        with closing(db._connect(path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                return save_record(conn, body, actor_id=user["username"], expected_revision=0)
            except RobContractError as exc:
                raise contract_error(exc) from exc

    @app.patch("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/{record_id}")
    def revise_independent(task_id: str, record_id: str, body: dict,
                           expected_revision: int = Query(ge=1),
                           user: dict = Depends(require_user)):
        _, path = context(task_id, user, "coding:submit")
        with closing(db._connect(path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                return save_record(conn, body, actor_id=user["username"],
                                   record_id=record_id, expected_revision=expected_revision)
            except RobContractError as exc:
                raise contract_error(exc) from exc

    @app.get("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared")
    def list_shared(task_id: str, user: dict = Depends(require_user)):
        info = task_or_404(task_id)
        can_reconcile = authorize(info, user, "consensus:read") is True
        if not can_reconcile and authorize(info, user, "coding:submit") is not True:
            raise bad(403, "rob_access_denied", "Task RoB access denied.")
        path = shared_db(info)
        with closing(db._connect(path)) as conn:
            records = list_records(conn)
        if not can_reconcile:
            return {"records": [row for row in records
                                if row.get("record_kind") == "independent"
                                and row.get("reviewer_id") == user["username"]],
                    "legacy_pending": []}
        return {"records": records,
                "legacy_pending": [from_legacy_row(row)
                                   for row in review_analysis.list_rob(path)]}

    def save_shared_consensus(task_id: str, body: dict, user: dict,
                              record_id: str | None, expected_revision: int | None):
        _, path = context(task_id, user, "consensus:write")
        if not isinstance(body, dict) or set(body) != {"assessment", "source_record_ids"}:
            raise bad(400, "invalid_consensus_request", "Consensus needs assessment and source_record_ids.")
        ids = body["source_record_ids"]
        if not isinstance(ids, list) or not 2 <= len(ids) <= 20 or \
                any(not isinstance(value, str) or not value for value in ids):
            raise bad(400, "invalid_consensus_sources", "Select 2 to 20 source record IDs.")
        with closing(db._connect(path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            records, owners = [], {}
            for source_id in ids:
                row = conn.execute("SELECT record_json FROM rob_assessments WHERE record_id=?",
                                   (source_id,)).fetchone()
                if row is None:
                    raise bad(400, "source_assessment_missing", "A source assessment is absent from this task.")
                record = json.loads(row[0])
                account = auth.get_user(record.get("reviewer_id", ""))
                if account is None or account["username"] != record.get("reviewer_id"):
                    raise bad(400, "source_assessor_missing", "Source assessor identity is unavailable.")
                records.append(record)
                owners[source_id] = account["username"]
            try:
                return save_consensus(
                    conn, body["assessment"], source_record_ids=ids,
                    source_records=records, authenticated_source_owners=owners,
                    reconciler_id=user["username"], record_id=record_id,
                    expected_revision=expected_revision)
            except RobContractError as exc:
                raise contract_error(exc) from exc

    @app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/consensus", status_code=201)
    def create_consensus(task_id: str, body: dict, user: dict = Depends(require_user)):
        return save_shared_consensus(task_id, body, user, None, 0)

    @app.patch("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/consensus/{record_id}")
    def revise_consensus(task_id: str, record_id: str, body: dict,
                         expected_revision: int = Query(ge=1),
                         user: dict = Depends(require_user)):
        return save_shared_consensus(task_id, body, user, record_id, expected_revision)

    @app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/chart")
    def shared_chart(task_id: str, body: dict, user: dict = Depends(require_user)):
        _, path = context(task_id, user, "consensus:read")
        refs = body.get("result_refs")
        if not isinstance(refs, list) or not 1 <= len(refs) <= 500:
            raise bad(400, "result_selection_required", "Select 1 to 500 exact result references.")
        effects = []
        with closing(db._connect(path)) as conn:
            for ref in refs:
                # A reference is a real integer and nothing else: int() would
                # silently round 1.9 down to 1 and read True and "1" as 1.
                values = ref if isinstance(ref, dict) else {}
                result_id, version_id = values.get("result_id"), values.get("effect_version_id")
                if not (isinstance(result_id, int) and not isinstance(result_id, bool)
                        and isinstance(version_id, int) and not isinstance(version_id, bool)):
                    raise bad(400, "invalid_result_ref", "Invalid result reference.")
                if not (0 < result_id < 2**63 and 0 < version_id < 2**63):
                    raise bad(400, "invalid_result_ref", "Result reference is out of range.")
                row = conn.execute(
                    "SELECT result_id,effect_version_id,study_id,comparison,outcome,timepoint "
                    "FROM review_effect_versions WHERE result_id=? AND effect_version_id=?",
                    (result_id, version_id)).fetchone()
                if row is None:
                    raise bad(400, "effect_version_unavailable", "An exact result version is unavailable.")
                effects.append(dict(zip(("result_id", "effect_version_id", "study_id",
                                         "comparison", "outcome", "timepoint"), row)))
            records = list_records(conn)
        records += [from_legacy_row(row) for row in review_analysis.list_rob(path)]
        try:
            return build_chart_data(
                records, effects, framework=body["framework"],
                tool_version=body["tool_version"], variant=body["variant"],
                selector=body["selector"], result_refs=refs,
                statistical_unit=body["statistical_unit"])
        except RobContractError as exc:
            raise contract_error(exc) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise bad(400, "invalid_chart_request", str(exc)) from exc

    @app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/sensitivity",
              responses={409: {"description": "Task facts changed during analysis."},
                         503: {"description": "Analysis source state is unavailable."}})
    def shared_sensitivity(task_id: str, body: dict, user: dict = Depends(require_user)):
        _, path = context(task_id, user, "consensus:read")
        from coscreen.analysis_review_pending import StaleSourceRevision
        from coscreen import review_workflow
        try:
            with closing(review_workflow.connect(path, read_only=True)) as owner:
                revision = owner.execute('SELECT catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
                if revision is None:
                    raise ValueError('task catalog revision is unavailable')
            return analyze(path, **body, owner_db=path, source_revision=int(revision[0]))
        except StaleSourceRevision as exc:
            raise HTTPException(409, {'error_code': 'analysis_source_changed',
                                      'message_key': 'analysis_source_changed',
                                      'message': str(exc)}) from exc
        except RobV2SensitivityError as exc:
            raise HTTPException(400, {"error_code": exc.code,
                                      "message_key": "analysis.rob." + exc.code,
                                      "params": exc.details, "details": str(exc),
                                      "message": str(exc)}) from exc
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise HTTPException(503, {'error_code': 'analysis_review_state_unavailable',
                                      'message_key': 'analysis_review_state_unavailable',
                                      'message': 'Analysis source state is unavailable'}) from exc
        except TypeError as exc:
            raise bad(400, "invalid_sensitivity_request", "Invalid sensitivity request.") from exc

    @app.get("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/runs/{run_id}")
    def shared_run(task_id: str, run_id: str, user: dict = Depends(require_user)):
        _, path = context(task_id, user, "consensus:read")
        with closing(db._connect(path)) as conn:
            run = load_analysis_run(conn, run_id)
        if run is None or run["specification"].get("analysis_type") != "rob_v2_exclusion_sensitivity":
            raise bad(404, "analysis_run_not_found", "Shared RoB sensitivity run not found.")
        from custom_backend.analysis_review_guard import apply_review_uncertainty
        return apply_review_uncertainty(app, task_id, user, path, run)

    @app.get("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/runs/{run_id}/export")
    def shared_run_export(task_id: str, run_id: str,
                          format: str, user: dict = Depends(require_user)) -> Response:
        if format not in {"csv", "tex", "docx", "pptx"}:
            raise bad(400, "invalid_export_format", "Unsupported saved-run export format.")
        run = shared_run(task_id, run_id, user)
        return audit_response(run, format, "Saved RoB exclusion sensitivity run",
                              filename=f"reviewflow_run_{run_id}")

    def state_unavailable() -> HTTPException:
        return HTTPException(503, {"error_code": "analysis_review_state_unavailable",
                                   "message_key": "analysis_review_state_unavailable",
                                   "params": {}, "retryable": True,
                                   "details": "Analysis source state is unavailable",
                                   "message": "Analysis source state is unavailable"})

    @app.get("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/catalog")
    def shared_catalog(task_id: str, response: Response,
                       user: dict = Depends(require_user)) -> dict:
        """List what an assessment may be anchored to, read from the owner library.

        Coders, reconcilers and the task owner may call it. Only a reconciler or
        the owner receives the names of the assessors; a coder gets the count.
        One connection reads everything. Nothing is written.
        """
        info = task_or_404(task_id)
        can_reconcile = authorize(info, user, "consensus:read") is True
        can_submit = authorize(info, user, "coding:submit") is True
        if not (can_reconcile or can_submit):
            raise bad(403, "rob_access_denied", "Task RoB access denied.")
        # A task without a registered owner keeps the host's legacy 409.
        path = shared_db(info)
        # The answer depends on who is asking, so no cache may keep it.
        response.headers["Cache-Control"] = "no-store"
        store = task_collaboration.shared_store_path(info.dir)
        owner = task_collaboration.get_owner(store, task_id=info.task_id)
        if owner is None:
            raise state_unavailable()
        try:
            participants = task_collaboration.list_business_roles(
                store, actor_user_id=int(owner["owner_user_id"]), task_id=info.task_id)
            assessors = []
            for row in participants:
                account = auth.get_user_by_id(row["user_id"])
                member = None if account is None else {
                    "user_id": account["id"], "username": account["username"]}
                # The same gate that guards assessment saving decides who assesses.
                if member is not None and authorize(info, member, "coding:submit") is True:
                    assessors.append(member)
            with closing(db._connect(path)) as conn:
                # An unreadable archive state is unknown, not "nothing archived".
                archived = review_corrections.archived_report_keys(conn)
                report_rows = conn.execute(_CATALOG_REPORTS_SQL).fetchall()
                version_rows = conn.execute(_CATALOG_RESULT_VERSIONS_SQL).fetchall()
        except PermissionError as exc:
            # The registered owner changed between two reads.
            raise state_unavailable() from exc
        except (sqlite3.Error, OSError) as exc:
            raise state_unavailable() from exc

        # Only a study with at least one saved result is a choice.
        studies_with_results = {row[1] for row in version_rows}
        labels, reports = {}, {}
        for study_id, label, report_id, title in report_rows:
            if study_id not in studies_with_results:
                continue
            labels[study_id] = label or study_id
            if report_id not in archived:
                reports.setdefault(study_id, []).append(
                    {"report_id": report_id, "title": title or ""})
        # An assessment has to cite a live report. A study whose reports are all
        # archived is therefore no choice, and neither are its results.
        studies = [{"study_id": study_id, "label": labels.get(study_id, study_id),
                    "reports": reports[study_id]}
                   for study_id in sorted(reports)]

        # Rows arrive by comparison, outcome and time point, so each group is contiguous.
        strata: list[dict] = []
        current: dict | None = None
        for (result_id, study_id, comparison, outcome, timepoint,
             version_id, revision, measure, selected) in version_rows:
            if study_id not in reports:
                continue
            if current is None or (current["comparison"], current["outcome"],
                                   current["timepoint"]) != (comparison, outcome, timepoint):
                current = {"comparison": comparison, "outcome": outcome,
                           "timepoint": timepoint, "results": []}
                strata.append(current)
            current["results"].append({
                "result_id": result_id, "study_id": study_id,
                "effect_version_id": version_id, "revision": revision,
                "measure": measure, "selected": bool(selected), "is_current": False})
        # Versions are immutable and revisions only grow: the highest one is current.
        latest: dict[int, dict] = {}
        for stratum in strata:
            for item in stratum["results"]:
                latest[item["result_id"]] = item
        for item in latest.values():
            item["is_current"] = True

        return {"me": {"user_id": user["user_id"], "username": user["username"],
                       "is_owner": int(owner["owner_user_id"]) == user["user_id"],
                       "can_submit": can_submit, "can_reconcile": can_reconcile},
                "required_assessors": REQUIRED_ASSESSORS,
                "assessor_count": len(assessors),
                "assessors": assessors if can_reconcile else [],
                "mappings": mapping_catalog(), "studies": studies, "strata": strata}

    @app.get("/api/tasks/{task_id}/analysis/risk-of-bias/v2/shared/runs")
    def shared_runs(task_id: str, response: Response,
                    limit: int = Query(default=20, ge=1, le=50),
                    before: int | None = Query(default=None, gt=0, le=2**63 - 1),
                    user: dict = Depends(require_user)) -> dict:
        """Page through the shared RoB sensitivity analyses of the owner library.

        Newest first. ``next_before`` is the cursor for the next page, or null at
        the end. Only the specification column is read, never the frozen inputs.
        """
        _, path = context(task_id, user, "consensus:read")
        response.headers["Cache-Control"] = "no-store"
        try:
            with closing(db._connect(path)) as conn:
                present = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_runs'"
                ).fetchone()
                if present is None:
                    return {"runs": [], "next_before": None}
                if before is None:
                    rows = conn.execute(_SHARED_RUNS_SQL, (SHARED_SENSITIVITY_ANALYSIS,
                                                           limit + 1)).fetchall()
                else:
                    rows = conn.execute(_SHARED_RUNS_BEFORE_SQL,
                                        (before, SHARED_SENSITIVITY_ANALYSIS,
                                         limit + 1)).fetchall()
        except (sqlite3.Error, OSError) as exc:
            raise state_unavailable() from exc
        runs = []
        for _, run_id, created_at, raw in rows[:limit]:
            try:
                spec = json.loads(raw)
            except (TypeError, ValueError, RecursionError):
                continue
            if not isinstance(spec, dict) or spec.get("analysis_type") != SHARED_SENSITIVITY_ANALYSIS:
                continue
            refs = spec.get("result_refs")
            runs.append({"run_id": run_id, "created_at": created_at,
                         "analysis_type": SHARED_SENSITIVITY_ANALYSIS,
                         **{name: spec[name] for name in _SHARED_RUN_FIELDS if name in spec},
                         # One result per study is a condition of the analysis itself.
                         "n_studies": len(refs) if isinstance(refs, list) else None})
        return {"runs": runs,
                "next_before": rows[limit - 1][0] if len(rows) > limit else None}
