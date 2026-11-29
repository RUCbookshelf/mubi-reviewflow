from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import json

from coscreen import appraisal, coding_evidence, coding, coding_consensus
from custom_backend.workspace_worklist import personal_worklist, shared_coding_worklist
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


def test_filter_matches_unfiltered_states_with_note_and_image():
    class Expanded(Runtime):
        def queue(self, *args, **kwargs):
            return {"queue": [{"zotero_key": f"K{i}"} for i in range(1, 6)],
                    "paused": False, "policy_version": 7}

    with tempfile.TemporaryDirectory(prefix="rf-worklist-parity-") as temp:
        actor = _make_store(Path(temp) / "actor.db", prefix="D")
        owner = _make_store(Path(temp) / "owner.db", prefix="D")
        with closing(sqlite3.connect(actor)) as conn, conn:
            conn.execute("INSERT INTO coding_notes VALUES(3,1,'K3','note','now','now')")
            conn.execute("INSERT INTO coding_notes VALUES(4,1,'K4','  ','now','now')")
            conn.execute("INSERT INTO coding_note_images VALUES(1,4,'x','hash','','','now')")
        rt = Expanded(actor, owner)
        expected = personal_worklist(rt, "t", {}, "coding", 0, 10)["items"]
        assert [row["status"] for row in expected] == [
            "complete", "missing_values", "missing_values", "missing_values", "not_started"]
        for state in ("no_scheme", "complete", "not_started", "missing_values", "missing_evidence"):
            result = personal_worklist(rt, "t", {}, "coding", 0, 10, status=state)
            assert result["items"] == [row for row in expected if row["status"] == state]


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
        filtered = personal_worklist(rt, "t", {}, "coding", 0, 1, "source-1", "missing_values")
        assert filtered["total"] == 1 and filtered["items"][0]["zotero_key"] == "K2"
        assert personal_worklist(rt, "t", {}, "coding", 1, 1, "source-1", "missing_values")["items"] == []
        with closing(sqlite3.connect(actor)) as conn, conn:
            conn.execute("INSERT INTO coding_values VALUES(2,'K2','value','now')")
        result = personal_worklist(rt, "t", {}, "coding", 1, 1, "source-1")
        assert result["items"][0]["status"] == "missing_evidence"
        assert result["items"][0]["missing_evidence"][0]["dimension_id"] == 1
        assert personal_worklist(rt, "t", {}, "coding", 0, 1, "source-1", "missing_evidence")["items"] == result["items"]
        with closing(sqlite3.connect(owner)) as conn, conn:
            conn.execute("UPDATE workflow_state SET evidence_json='[]' WHERE singleton=1")
        result = personal_worklist(rt, "t", {}, "coding", 1, 1, "source-1")
        assert result["items"][0]["status"] == "complete"
        complete = personal_worklist(rt, "t", {}, "coding", 0, 2, "source-1", "complete")
        assert complete["total"] == 2 and complete["items"][1] == result["items"][0]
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
        filtered = personal_worklist(rt, "t", {}, "appraisal", 0, 1, "source-1", "not_started")
        assert filtered["total"] == 1 and filtered["items"][0]["zotero_key"] == "K2"


def test_filtered_worklist_without_legacy_image_table():
    with tempfile.TemporaryDirectory(prefix="rf-worklist-no-images-") as temp:
        actor = _make_store(Path(temp) / "actor.db", prefix="D")
        owner = _make_store(Path(temp) / "owner.db", prefix="D")
        with closing(sqlite3.connect(actor)) as conn, conn:
            conn.execute("DROP TABLE coding_note_images")
            conn.execute("INSERT INTO coding_notes VALUES(3,1,'K2','note','now','now')")
        result = personal_worklist(Runtime(actor, owner), "t", {}, "coding", 0, 10,
                                   "source-1", "missing_values")
        assert result["total"] == 1
        assert result["items"][0]["zotero_key"] == "K2"


def test_http_validation_and_projection(monkeypatch):
    from fastapi.testclient import TestClient
    from custom_backend import main
    with tempfile.TemporaryDirectory(prefix="rf-worklist-http-") as temp:
        actor = _make_store(Path(temp) / "actor.db", prefix="D")
        owner = _make_store(Path(temp) / "owner.db", prefix="D")
        # Starlette State exposes entries dynamically; patch its backing mapping so
        # pytest records and restores the existing runtime on teardown.
        monkeypatch.setitem(main.app.state._state, "review_workflow", Runtime(actor, owner))
        monkeypatch.setitem(main.app.dependency_overrides, main.require_user,
                            lambda: {"username": "actor", "user_id": "actor"})
        client = TestClient(main.app)
        path = "/api/tasks/t/workspace-worklist"
        response = client.get(path, params={"workspace": "coding", "source_id": "source-1",
                                            "offset": 1, "limit": 1})
        assert response.status_code == 200, response.text
        assert response.json()["items"][0]["status"] == "missing_values"
        filtered = client.get(path, params={"workspace": "coding", "source_id": "source-1", "status": "missing_values", "limit": 1})
        assert filtered.json()["total"] == 1 and filtered.json()["items"][0]["zotero_key"] == "K2"
        assert client.get(path, params={"workspace": "coding", "status": "bogus"}).status_code == 422
        assert client.get(path, params={"workspace": "coding", "limit": 101}).status_code == 422
        assert client.get(path, params={"workspace": "appraisal", "scope": "shared"}).status_code == 400


def test_shared_coding_tracks_current_field_and_submission_versions():
    with tempfile.TemporaryDirectory(prefix="rf-worklist-shared-") as temp:
        actor = _make_store(Path(temp) / "actor.db")
        owner = _make_store(Path(temp) / "owner.db")
        collab = Path(temp) / "collab.db"
        dims = coding.list_dimensions(owner)[:1]
        definition = {k: dims[0][k] for k in ("id", "name", "dtype", "options", "multi_select", "unit")}
        source = {"_reviewflow_field": definition}
        first = coding_consensus.append_rater_record(collab, item_key="K1", field_key="1", rater_id="a", value="yes", source=source, rationale="")
        second = coding_consensus.append_rater_record(collab, item_key="K1", field_key="1", rater_id="b", value="no", source=source, rationale="")
        rt = Runtime(actor, owner)
        def project(state=None):
            return shared_coding_worklist(rt, "t", {}, 0, 10, "source-1", state, collab, dims)
        assert project()["items"][0]["status"] == "disagreement"
        assert project("disagreement")["total"] == 1
        assert "value" not in str(project()["items"])
        coding_consensus.append_consensus_record(collab, item_key="K1", field_key="1", reconciler_id="c", value="yes", source=source, rationale="reviewed", rater_record_ids=[first["id"], second["id"]])
        assert project()["items"][0]["status"] == "consensus"
        coding_consensus.append_rater_record(collab, item_key="K1", field_key="1", rater_id="a", value="no", source=source, rationale="")
        assert project()["items"][0]["status"] == "pending_review"
        dims[0]["name"] = "revised"
        assert project()["items"][0]["status"] == "revision_mismatch"


def test_shared_http_requires_both_read_permissions(monkeypatch):
    from fastapi.testclient import TestClient
    from custom_backend import main
    with tempfile.TemporaryDirectory(prefix="rf-worklist-auth-") as temp:
        actor = _make_store(Path(temp) / "actor.db")
        owner = _make_store(Path(temp) / "owner.db")
        collab = Path(temp) / "collab.db"
        coding_consensus.prepare_coding_consensus_storage(collab)
        monkeypatch.setitem(main.app.state._state, "review_workflow", Runtime(actor, owner))
        monkeypatch.setitem(main.app.dependency_overrides, main.require_user,
                            lambda: {"username": "actor", "user_id": "actor"})
        monkeypatch.setattr(main, "_task_or_404", lambda _: object())
        monkeypatch.setattr(main, "_coding_owner_db", lambda _: owner)
        monkeypatch.setattr(main, "_collaboration_store", lambda _: collab)
        path = "/api/tasks/t/workspace-worklist"
        params = {"workspace": "coding", "scope": "shared", "source_id": "source-1"}
        client = TestClient(main.app)
        monkeypatch.setattr(main, "_coding_authorize", lambda info, user, action: action == "coding:read_all")
        assert client.get(path, params=params).status_code == 403
        monkeypatch.setattr(main, "_coding_authorize", lambda info, user, action: True)
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        assert response.json()["scope"] == "shared"
        assert response.json()["items"][0]["status"] == "not_started"


def test_appraisal_preserves_tool_revision_and_legacy_unknown(monkeypatch):
    with sqlite3.connect(":memory:") as conn:
        appraisal.ensure_appraisal_storage(conn)
        conn.execute("INSERT INTO appraisal_records VALUES(?,?,?,?,?,?)",
                     ("K", "axis", '{"responses":{"old":"yes"}}', '{}', 'legacy', 'old-date'))
        appraisal.save_record(conn, "K", "axis", responses={"q1": "yes"}, comments={},
                              variant=None, overall={}, note="new")
        saved = appraisal.load_record(conn, "K", "axis")
        assert saved["history"][0]["tool_snapshot"] is None
        assert saved["history"][0]["responses"] == {"old": "yes"}
        old_tool = saved["tool_snapshot"]
        newer = dict(old_tool, version="future revision")
        monkeypatch.setattr(appraisal, "get_tool", lambda _: newer)
        appraisal.save_record(conn, "K", "axis", responses={"q2": "no"}, comments={},
                              variant=None, overall={}, note="newer")
        saved = appraisal.load_record(conn, "K", "axis")
        assert saved["tool_snapshot"] == newer
        assert saved["history"][-1]["tool_snapshot"] == old_tool
        assert saved["history"][-1]["responses"] == {"q1": "yes"}


def test_shared_effect_links_use_exact_report_and_version():
    with tempfile.TemporaryDirectory(prefix="rf-worklist-effects-") as temp:
        actor = _make_store(Path(temp) / "actor.db")
        owner = _make_store(Path(temp) / "owner.db")
        collab = Path(temp) / "collab.db"
        coding_consensus.prepare_coding_consensus_storage(collab)
        dimensions = [{"id": 1, "name": "D-A", "dtype": "text", "options": [], "multi_select": False, "unit": ""}]
        with closing(sqlite3.connect(owner)) as conn, conn:
            conn.executescript("""
                CREATE TABLE review_effects(result_id INTEGER);
                CREATE TABLE review_effect_versions(result_id INTEGER, effect_version_id INTEGER, revision INTEGER, source_key TEXT);
                CREATE TABLE rob_assessments(record_id TEXT, record_json TEXT);
                CREATE TABLE rob_assessment_links(record_id TEXT, result_id INTEGER, effect_version_id INTEGER);
                CREATE TABLE rob_assessment_revisions(record_id TEXT, revision INTEGER, record_json TEXT);
                CREATE TABLE rob_assessment_revision_links(record_id TEXT, revision INTEGER, result_id INTEGER, effect_version_id INTEGER);
                INSERT INTO review_effects VALUES (5);
                INSERT INTO review_effect_versions VALUES (5,10,1,'K1'), (5,11,2,'K1');
            """)
            record = json.dumps({"source": {"report_id": "K1"}})
            other = json.dumps({"source": {"report_id": "K2"}})
            conn.executemany("INSERT INTO rob_assessments VALUES (?,?)", [("a", record), ("b", other)])
            conn.executemany("INSERT INTO rob_assessment_links VALUES (?,?,?)", [("a", 5, 11), ("b", 5, 11)])
            conn.execute("INSERT INTO rob_assessment_revisions VALUES (?,?,?)", ("a", 1, record))
            conn.execute("INSERT INTO rob_assessment_revision_links VALUES (?,?,?,?)", ("a", 1, 5, 10))
        result = shared_coding_worklist(Runtime(actor, owner), "t", {}, 0, 10, "source-1", None,
                                        collab, dimensions, owner)
        effects = result["items"][0]["effect_versions"]
        assert [(e["effect_version_id"], e["current"], e["linked_assessments"], e["linked_revisions"]) for e in effects] == [(11, 1, 1, 0), (10, 0, 0, 1)]
        assert result["items"][1]["effect_versions"] == []


def test_appraisal_historical_api_returns_saved_tool_read_only(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from custom_backend.appraisal_api import register_appraisal_routes
    with tempfile.TemporaryDirectory(prefix="rf-appraisal-version-") as temp:
        db = _make_store(Path(temp) / "actor.db")
        with closing(sqlite3.connect(db)) as conn, conn:
            appraisal.ensure_appraisal_storage(conn)
            appraisal.save_record(conn, "K1", "axis", responses={"q1": "yes"}, comments={},
                                  variant=None, overall={"complete": False}, note="saved")
        original = appraisal.get_tool
        old_tool = original("axis")
        monkeypatch.setattr(appraisal, "get_tool", lambda tool: dict(original(tool), version="new") if original(tool) else None)
        app = FastAPI()
        register_appraisal_routes(app, lambda: {"username": "a"}, lambda _: object(),
                                  screener_db=lambda info, user: db)
        result = TestClient(app).get("/api/tasks/t/appraisal/K1", params={"tool": "axis"})
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["available"] is False and body["version_status"] == "historical"
        assert body["tool"] == old_tool and body["responses"] == {"q1": "yes"}
        fresh = TestClient(app).get("/api/tasks/t/appraisal/K1", params={"tool": "axis", "new_version": "true"}).json()
        assert fresh["available"] is True and fresh["responses"] == {}
        assert fresh["history"][-1]["responses"] == {"q1": "yes"}
        with closing(sqlite3.connect(db)) as conn, conn:
            appraisal.save_record(conn, "K1", "axis", responses={}, comments={},
                                  variant=None, overall={}, note="new")
        reopened = TestClient(app).get("/api/tasks/t/appraisal/K1", params={"tool": "axis"}).json()
        assert reopened["version_status"] == "current"
        assert reopened["history"][-1]["tool_snapshot"] == old_tool
        assert reopened["history"][-1]["responses"] == {"q1": "yes"}
