"""Exercise task metadata through the authenticated API and its real files."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from coscreen import tasks
from custom_backend import auth, main


@pytest.fixture
def task_client(tmp_path, monkeypatch):
    monkeypatch.setenv("COBOOKSHELF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REVIEWFLOW_MODE", "server")
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    username = "audit-task-owner"
    user = auth.create_user(username, "Audit-Task-Owner-2026")
    headers = {"Authorization": "Bearer " + auth.create_access_token(user["id"], username)}
    with TestClient(main.app, headers=headers, raise_server_exceptions=False) as client:
        yield client


def _create_task(client, name):
    response = client.post("/api/tasks", json={"name": name})
    assert response.status_code == 201, response.text
    task_id = response.json()["task_id"]
    return task_id, tasks.tasks_root(main.DATA_DIR) / task_id / "task.json"


def test_task_list_preserves_bad_metadata_degraded_status(task_client):
    damaged_id, damaged_path = _create_task(task_client, "Damaged task")
    healthy_id, _ = _create_task(task_client, "Healthy task")
    damaged_path.write_text("{broken", encoding="utf-8")

    response = task_client.get("/api/tasks")

    assert response.status_code == 200, response.text
    cards = {task["task_id"]: task for task in response.json()["tasks"]}
    assert cards[damaged_id]["degraded"] is True
    assert cards[healthy_id]["degraded"] is False
    assert damaged_path.read_text(encoding="utf-8") == "{broken"


@pytest.fixture
def refuse_archived_task_write(monkeypatch):
    original_replace = os.replace

    def replace(source, target, *args, **kwargs):
        if Path(target).name == "task.json":
            candidate = json.loads(Path(source).read_text(encoding="utf-8"))
            if candidate["archived"]:
                raise PermissionError("Unable to replace task metadata")
        return original_replace(source, target, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(os, "replace", replace)
        yield


def test_task_update_failure_preserves_all_metadata(task_client, refuse_archived_task_write):
    task_id, task_path = _create_task(task_client, "Original task")
    raw = json.loads(task_path.read_text(encoding="utf-8"))
    raw["protocol"] = {"version": 1}
    task_path.write_text(json.dumps(raw), encoding="utf-8")
    original = task_path.read_bytes()

    response = task_client.put(f"/api/tasks/{task_id}", json={
        "name": "Renamed task", "description": "Updated description", "archived": True,
    })

    assert response.status_code == 500, response.text
    assert task_path.read_bytes() == original


def test_task_update_failed_replace_discards_its_staging_file(
    task_client, refuse_archived_task_write,
):
    task_id, task_path = _create_task(task_client, "Original task")

    response = task_client.put(f"/api/tasks/{task_id}", json={"archived": True})

    assert response.status_code == 500, response.text
    assert list(task_path.parent.glob("task.json.tmp-*")) == []


def test_task_update_reports_and_persists_all_fields(task_client):
    task_id, task_path = _create_task(task_client, "Original task")
    raw = json.loads(task_path.read_text(encoding="utf-8"))
    raw["protocol"] = {"version": 1}
    task_path.write_text(json.dumps(raw), encoding="utf-8")

    response = task_client.put(f"/api/tasks/{task_id}", json={
        "name": " New name ", "description": " New description ", "archived": True,
    })

    assert response.status_code == 200, response.text
    body = response.json()
    persisted = json.loads(task_path.read_text(encoding="utf-8"))
    assert body["task_id"] == persisted["task_id"] == task_id
    assert body["name"] == persisted["display_name"] == "New name"
    assert body["description"] == persisted["description"] == "New description"
    assert body["archived"] is persisted["archived"] is True
    assert persisted["protocol"] == {"version": 1}
