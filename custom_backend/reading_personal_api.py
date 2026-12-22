"""Private reading annotations for title/abstract and full-text screening.

Reading is also available to participants who cannot submit a decision.
Only the signed-in reader's library is used for the annotations.
"""
from contextlib import closing
import sqlite3
from typing import Literal

from fastapi import Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from coscreen import review_workflow as store


class ReadingPersonalEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    field: Literal["note", "evidence"]
    text: str = Field(max_length=20000)
    version: int = Field(ge=0)


Stage = Literal["screen", "fulltext"]
_PATH = "/api/tasks/{task_id}/reading-personal/{stage}"


def _check_article(runtime, ctx, key):
    if runtime.article_row(ctx.owner_db, key) is None and (
            ctx.actor_db == ctx.owner_db or runtime.article_row(ctx.actor_db, key) is None):
        raise HTTPException(404, "Article not found.")


def _snapshot(ctx, user_id, stage, key):
    result = {"note": "", "evidence": "", "note_version": 0, "evidence_version": 0}
    if not ctx.actor_db.is_file():
        return result
    with closing(store.connect(ctx.actor_db, read_only=True)) as conn:
        if not store.has_table(conn, "reading_personal"):
            return result
        for slot, value, version in conn.execute(
                "SELECT slot, value, version FROM reading_personal "
                "WHERE task_id=? AND user_id=? AND zotero_key=? AND slot IN ('note', ?)",
                (ctx.info.task_id, user_id, key, stage)):
            field = "note" if slot == "note" else "evidence"
            result[field] = value
            result[field + "_version"] = version
    return result


def _save(ctx, user_id, stage, key, edit):
    # An independent version per field prevents an edit to a quotation from
    # reverting a newer note in a different tab. Keep a version after clearing.
    slot = "note" if edit.field == "note" else stage
    identity = (ctx.info.task_id, user_id, key, slot)
    with closing(store.connect(ctx.actor_db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS reading_personal ("
            "task_id TEXT NOT NULL, user_id INTEGER NOT NULL, zotero_key TEXT NOT NULL, "
            "slot TEXT NOT NULL, value TEXT NOT NULL, version INTEGER NOT NULL, "
            "PRIMARY KEY(task_id, user_id, zotero_key, slot))")
        row = conn.execute(
            "SELECT value, version FROM reading_personal "
            "WHERE task_id=? AND user_id=? AND zotero_key=? AND slot=?", identity).fetchone()
        version = row[1] if row else 0
        if row and row[0] == edit.text:
            return {"version": version}
        if edit.version != version:
            raise HTTPException(409, "Reading annotation changed.")
        conn.execute(
            "INSERT OR REPLACE INTO reading_personal "
            "(task_id, user_id, zotero_key, slot, value, version) VALUES (?,?,?,?,?,?)",
            (*identity, edit.text, version + 1))
        return {"version": version + 1}


def register_reading_personal_routes(app, require_user, runtime):
    @app.get(_PATH)
    def reading_personal_get(task_id: str, stage: Stage, response: Response,
                             zotero_key: str = Query(min_length=1, max_length=1024),
                             user: dict = Depends(require_user)) -> dict:
        response.headers["Cache-Control"] = "no-store"
        ctx = runtime.readonly_context(task_id, user)
        _check_article(runtime, ctx, zotero_key)
        try:
            return _snapshot(ctx, user["user_id"], stage, zotero_key)
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Reading annotations unavailable.") from exc

    @app.put(_PATH)
    def reading_personal_put(task_id: str, stage: Stage, body: ReadingPersonalEdit,
                             zotero_key: str = Query(min_length=1, max_length=1024),
                             user: dict = Depends(require_user)) -> dict:
        info = runtime.task_lookup(task_id)
        with runtime.lock(info.task_id):
            ctx = runtime.readonly_context(info.task_id, user)
            if ctx.info.degraded:
                raise HTTPException(403, "Task is read-only.")
            _check_article(runtime, ctx, zotero_key)
            try:
                # Initialize a participant's own library only after checking access.
                ctx = runtime.context(info.task_id, user)
                return _save(ctx, user["user_id"], stage, zotero_key, body)
            except (sqlite3.Error, OSError) as exc:
                raise HTTPException(503, "Reading annotations unavailable.") from exc
