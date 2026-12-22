"""Blind, role-filtered views for the adjudication workspace."""
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Literal

from fastapi import Depends, File, HTTPException, UploadFile

from coscreen import arbitration_session, runtime_switches, screening_arbitration


def _history(store, stage, actor):
    """List full snapshots, excluding per-key workflow attestations and other users' work."""
    path = Path(store)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "screening_arbitrations" not in tables:
            return []
        if "screening_arbitration_attestations" in tables:
            rows = conn.execute(
                "SELECT id, created_at FROM screening_arbitrations WHERE stage=? AND arbitrator_id=? "
                "AND id NOT IN (SELECT record_id FROM screening_arbitration_attestations) ORDER BY id DESC",
                (stage, actor))
        else:
            rows = conn.execute(
                "SELECT id, created_at FROM screening_arbitrations WHERE stage=? AND arbitrator_id=? "
                "ORDER BY id DESC", (stage, actor))
        return [{"id": row[0], "created_at": row[1]} for row in rows]


def _metrics(data):
    """Anonymous participation and pairs in the same order as the original comparison."""
    summary = data["summary"]
    people = list(summary["participation"])
    return {
        **{key: summary[key] for key in ("n_total", "n_agree", "n_conflict", "n_incomplete", "agreement_rate")},
        "participation": list(summary["participation"].values()),
        "pairwise_kappa": [
            {"a": people.index(pair["a"]), "b": people.index(pair["b"]), "kappa": pair["kappa"]}
            for pair in data["pairwise_kappa"]
        ],
        "light_kappa": data["light_kappa"],
    }


def register_arbitration_hub(app, *, require_user, read_store, write_store, task_lookup,
                             server_mode, team_task, owner_db, server_merge, merge_csv,
                             collaboration, check_blind, fulltext_db):
    base = "/api/tasks/{task_id}/screening-arbitrations/hub"

    def authorize(task_id, user):
        if not runtime_switches.ARBITRATION_HUB:
            raise HTTPException(404)
        store = read_store(task_id, user)
        info = task_lookup(task_id)
        owner = collaboration.get_owner(store, task_id=info.task_id)
        management = owner is None or owner["owner_user_id"] == user["user_id"]
        try:
            write_store(task_id, user)
        except HTTPException as exc:
            if not management or exc.status_code not in (403, 409):
                raise
            judge = False
        else:
            judge = True
        return info, store, {"owner": management, "judge": judge,
                             "online": server_mode() and team_task(info)}

    @app.get(base + "/access")
    def adjudication_access(task_id: str, user: dict = Depends(require_user)) -> dict:
        """Return the current account's reading and adjudication capabilities."""
        try:
            return authorize(task_id, user)[2]
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            return {"owner": False, "judge": False, "online": False}

    @app.get(base + "/summary")
    def adjudication_summary(task_id: str, stage: Literal["stage1", "stage2"],
                             user: dict = Depends(require_user)) -> dict:
        """Aggregate only. The guard for the underlying team comparison runs before reading votes."""
        _, _, access = authorize(task_id, user)
        if not access["online"]:
            raise HTTPException(404)
        data = server_merge(task_id, stage, user)
        summary = _metrics(data)
        summary["decided"] = sum(1 for r in data["merged"] if r["status"] == "conflict" and r.get("finalized"))
        return summary

    @app.get(base + "/archives")
    def adjudication_archives(task_id: str, stage: Literal["stage1", "stage2"],
                              record_id: int | None = None, user: dict = Depends(require_user)) -> dict:
        """List the signed-in adjudicator's archives or read conclusions without voters or private fields."""
        info, store, access = authorize(task_id, user)
        if not access["judge"]:
            raise HTTPException(403)
        records = _history(store, stage, user["user_id"])
        if record_id is None:
            return {"batches": records}
        if not any(r["id"] == record_id for r in records):
            raise HTTPException(404)
        saved = screening_arbitration.get_decision_arbitration(store, record_id)
        if not saved or saved["stage"] != stage or saved["arbitrator_id"] != str(user["user_id"]):
            raise HTTPException(404)
        items = [r for r in saved["records"] if r.get("arbitration_status") == "adjudicated"]
        catalog = arbitration_session._load_article_metadata(
            info.db_files, owner_db(info), [r["zotero_key"] for r in items])
        return {"id": record_id, "stage": stage, "created_at": saved["created_at"], "items": [
            {"zotero_key": row["zotero_key"], "decision": row["final_decision"],
             "reason": row.get("arbitration_reason", ""),
             **{key: catalog.get(row["zotero_key"], {}).get(key) for key in ("year", "title", "authors")}}
            for row in items]}

    @app.post(base + "/preview")
    async def adjudication_preview(task_id: str, stage: Literal["stage1", "stage2"],
                                   files: list[UploadFile] = File(...), user: dict = Depends(require_user)) -> dict:
        """Match external papers against the task without returning the votes, notes or screener names."""
        info, _, access = authorize(task_id, user)
        if not access["judge"]:
            raise HTTPException(403)
        if access["online"]:
            check_blind(task_id, user)
        data = await merge_csv(files, task_id, stage, user)
        keys = [r["zotero_key"] for r in data["merged"]]
        read = {}
        catalog = arbitration_session._load_article_metadata(info.db_files, owner_db(info), keys, catalog_read=read)
        if not read.get("complete", True):
            raise HTTPException(503)
        full = arbitration_session._load_fulltext_keys(fulltext_db(info, user)) if stage == "stage2" else set()
        items = []
        for row in data["merged"]:
            if row["status"] != "conflict":
                continue
            key = row["zotero_key"]
            locked = bool(row.get("finalized"))
            item = {**catalog.get(key, {}), "zotero_key": key, "finalized": locked,
                    "status": "decided" if locked else "pending"}
            if locked:
                item["decision"] = row["finalized_decision"]
            if stage == "stage2":
                item["fulltext_available"] = key in full
            items.append(item)
        summary = _metrics(data)
        decided = sum(item["finalized"] for item in items)
        summary.update(total=len(items), decided=decided, remaining=len(items) - decided)
        return {"items": items, "summary": summary, "matched": len(catalog), "stage": stage, "status": "open"}
