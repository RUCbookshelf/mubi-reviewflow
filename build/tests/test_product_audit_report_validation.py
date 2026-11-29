"""Malformed evidence workspace JSON must produce validation errors, not 500s."""
import copy

import pytest
from fastapi import HTTPException


@pytest.mark.parametrize("state", [
    {"review": []}, {"method": {}}, {"appraisalTool": []},
    {"links": [{"id": "L", "a": [], "b": "B", "type": "study"}]},
    {"links": [{"id": "L", "a": "A", "b": "B", "type": {}}]},
    {"links": [{"id": "L", "a": "A", "b": "B", "type": "study", "status": []}]},
    {"drafts": [{"id": "D", "key": [], "finding": "f"}]},
    {"drafts": [{"id": "D", "key": "A", "finding": "f", "credibility": []}]},
    {"drafts": [{"id": "D", "key": "A", "finding": "f"}], "duplicatePairs": {"D|D": []}},
    {"confidence": {"jbi|x": {"overall": []}}},
    {"appraisals": {"jbi|A": {"items": {"0": {"judgment": []}}}}},
    {"question": {"question": "\ud800"}},
])
def test_malformed_workspace_returns_422(state):
    from custom_backend import report_evidence_api as evidence

    with pytest.raises(HTTPException) as caught:
        evidence.validate(copy.deepcopy(state), {"A", "B"})
    assert caught.value.status_code == 422


def test_valid_workspace_keeps_links_and_findings():
    from custom_backend import report_evidence_api as evidence

    state = {"links": [{"id": "L", "a": "A", "b": "B", "type": "study"}],
             "drafts": [{"id": "D", "key": "A", "finding": "An observed finding.",
                         "credibility": "credible"}]}
    result = evidence.validate(copy.deepcopy(state), {"A", "B"})
    assert result["links"] == [{**state["links"][0], "status": "mine"}]
    assert result["drafts"] == state["drafts"]


def test_malformed_save_returns_422_and_preserves_workspace_revision():
    import uuid
    from fastapi.testclient import TestClient
    from custom_backend import main

    with TestClient(main.app, raise_server_exceptions=False) as client:
        registered = client.post("/api/auth/register", json={
            "username": f"audit-evidence-{uuid.uuid4().hex[:12]}@example.test",
            "password": "Evidence-Test-2026"}).json()
        client.headers["Authorization"] = "Bearer " + registered["token"]
        task = client.post("/api/tasks", json={"name": "audit-evidence-validation"}).json()["task_id"]
        endpoint = f"/api/tasks/{task}/report-evidence"
        before = client.get(endpoint)
        assert before.status_code == 200, before.text
        response = client.put(endpoint, json={"expected_revision": 0,
            "operation_id": str(uuid.uuid4()), "state": {"review": []}, "label": "Invalid save"})
        assert response.status_code == 422, response.text
        after = client.get(endpoint)
        assert after.json() == before.json()
