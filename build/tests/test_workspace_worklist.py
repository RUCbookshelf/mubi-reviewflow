from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile

from coscreen import appraisal, coding_evidence
from custom_backend.workspace_worklist import personal_worklist
from test_s2_evidence_connection_reads import _make_store


class Runtime:
    def __init__(self, actor, owner):
        self.ctx = SimpleNamespace(actor_db=actor, owner_db=owner)

    def queue(self, task_id, user, stage, source_id=None):
        assert source_id == "source-1"
        return {"queue": [{"zotero_key": "K1"}, {"zotero_key": "K2"}],
                "total": 2, "paused": True, "policy_version": 7}

    def context(self, task_id, user):
        return self.ctx

    def is_team(self, task_id):
        return True

    def _coding_evidence_read(self, fn, *args):
        return fn(*args)

    def evidence_state(self, ctx, key):
        return coding_evidence.evidence_state(ctx.actor_db, key, ctx.owner_db, "t")


def test_personal_projection_uses_actor_and_pagination():
    with tempfile.TemporaryDirectory(prefix="rf-worklist-") as temp:
        actor = _make_store(Path(temp) / "actor.db", prefix="D")
        owner = _make_store(Path(temp) / "owner.db", prefix="D")
        rt = Runtime(actor, owner)
        result = personal_worklist(rt, "t", {}, "coding", 0, 1, "source-1")
        assert result["total"] == 2 and result["paused"] is True
        assert result["items"][0]["status"] == "complete"
        result = personal_worklist(rt, "t", {}, "coding", 1, 1, "source-1")
        assert result["items"][0]["status"] == "missing_values"
        assert result["items"][0]["missing_dimensions"] == [2]
        with closing(sqlite3.connect(actor)) as conn, conn:
            conn.execute("INSERT INTO coding_values VALUES(2,'K2','value','now')")
        result = personal_worklist(rt, "t", {}, "coding", 1, 1, "source-1")
        assert result["items"][0]["status"] == "missing_evidence"
        assert result["items"][0]["missing_evidence"][0]["dimension_id"] == 1
        with closing(sqlite3.connect(owner)) as conn, conn:
            conn.execute("UPDATE workflow_state SET evidence_json='[]' WHERE singleton=1")
        result = personal_worklist(rt, "t", {}, "coding", 1, 1, "source-1")
        assert result["items"][0]["status"] == "complete"
        with closing(sqlite3.connect(owner)) as conn, conn:
            appraisal.ensure_appraisal_storage(conn)
            appraisal.save_record(conn, "K1", "axis", responses={}, comments={},
                                  variant=None, overall={})
        result = personal_worklist(rt, "t", {}, "appraisal", 0, 2, "source-1")
        assert all(item["status"] == "not_started" for item in result["items"])
        with closing(sqlite3.connect(actor)) as conn, conn:
            appraisal.ensure_appraisal_storage(conn)
            appraisal.save_record(conn, "K1", "axis", responses={}, comments={},
                                  variant=None, overall={})
        result = personal_worklist(rt, "t", {}, "appraisal", 0, 2, "source-1")
        assert result["items"][0]["assessments"][0]["complete"] is False
        assert result["items"][0]["assessments"][0]["missing_items"]


def test_http_validation_and_projection(monkeypatch):
    from fastapi.testclient import TestClient
    from custom_backend import main
    with tempfile.TemporaryDirectory(prefix="rf-worklist-http-") as temp:
        actor = _make_store(Path(temp) / "actor.db", prefix="D")
        owner = _make_store(Path(temp) / "owner.db", prefix="D")
        monkeypatch.setattr(main.app.state, "review_workflow", Runtime(actor, owner))
        monkeypatch.setitem(main.app.dependency_overrides, main.require_user,
                            lambda: {"username": "actor", "user_id": "actor"})
        client = TestClient(main.app)
        path = "/api/tasks/t/workspace-worklist"
        response = client.get(path, params={"workspace": "coding", "source_id": "source-1",
                                            "offset": 1, "limit": 1})
        assert response.status_code == 200, response.text
        assert response.json()["items"][0]["status"] == "missing_values"
        assert client.get(path, params={"workspace": "coding", "limit": 101}).status_code == 422
        assert client.get(path, params={"workspace": "appraisal", "scope": "shared"}).status_code == 400
