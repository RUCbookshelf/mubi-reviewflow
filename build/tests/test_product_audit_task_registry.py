"""Exercise task metadata through the authenticated API and its real files."""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from coscreen import task_collaboration, tasks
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


def test_task_list_checks_each_foreign_membership_once(task_client, monkeypatch):
    shared_id, shared_path = _create_task(task_client, "Shared task")
    hidden_id, hidden_path = _create_task(task_client, "Unshared task")
    shared_store = task_collaboration.shared_store_path(shared_path.parent)
    hidden_store = task_collaboration.shared_store_path(hidden_path.parent)
    owner = task_collaboration.get_owner(shared_store, task_id=shared_id)
    viewer = auth.create_user("audit-task-viewer", "Audit-Task-Viewer-2026")
    headers = {"Authorization": "Bearer " + auth.create_access_token(viewer["id"], viewer["username"])}
    role = dict(actor_user_id=owner["owner_user_id"], user_id=viewer["id"],
                role="coder", task_id=shared_id)
    task_collaboration.grant_role(shared_store, **role)

    opened = []
    connect = task_collaboration._connect

    def record_connect(path, *, read_only=False):
        if read_only:
            opened.append(path)
        return connect(path, read_only=read_only)

    monkeypatch.setattr(task_collaboration, "_connect", record_connect)
    response = task_client.get("/api/tasks", headers=headers)
    assert response.status_code == 200, response.text
    visible = {card["task_id"] for card in response.json()["tasks"]}
    assert shared_id in visible
    assert hidden_id not in visible
    assert opened.count(hidden_store) == 1

    read_owner = task_collaboration._owner
    revoked = False

    def revoke_before_membership_query(conn, task_id, **kwargs):
        nonlocal revoked
        row = read_owner(conn, task_id, **kwargs)
        if task_id == shared_id and not revoked:
            revoked = True
            assert task_collaboration.revoke_role(shared_store, **role)
        return row

    monkeypatch.setattr(task_collaboration, "_owner", revoke_before_membership_query)
    refreshed = task_client.get("/api/tasks", headers=headers)
    assert refreshed.status_code == 200, refreshed.text
    assert revoked
    assert shared_id not in {card["task_id"] for card in refreshed.json()["tasks"]}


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


@pytest.mark.parametrize("occupied", ["registered", "legacy"])
def test_create_task_retries_occupied_directory(task_client, monkeypatch, occupied):
    task_root = tasks.tasks_root(main.DATA_DIR)
    existing_id = "Conflictingname-0000"
    if occupied == "registered":
        monkeypatch.setattr(tasks, "new_task_id", lambda _name: existing_id)
        created_id, existing_json = _create_task(task_client, "Conflicting name")
        assert created_id == existing_id
        original = existing_json.read_bytes()
    else:
        existing_json = task_root / existing_id / "task.json"
        existing_json.parent.mkdir(parents=True)
        original = None
    marker = existing_json.with_name("existing.txt")
    marker.write_bytes(b"existing task content")
    free_id = "Conflictingname-0001"
    identifiers = iter((existing_id, free_id))
    monkeypatch.setattr(tasks, "new_task_id", lambda _name: next(identifiers))

    new_id, new_json = _create_task(task_client, "Conflictingname")

    assert marker.read_bytes() == b"existing task content"
    if original is None:
        assert not existing_json.exists()
    else:
        assert existing_json.read_bytes() == original
    assert new_id == free_id
    assert json.loads(new_json.read_text(encoding="utf-8"))["display_name"] == "Conflictingname"


def test_concurrent_same_name_creation_commits_one_task(task_client, monkeypatch):
    first_at_allocation = Event()
    second_at_allocation = Event()
    release_first = Event()
    original = tasks.new_task_id

    def next_id(name):
        if first_at_allocation.is_set():
            second_at_allocation.set()
        else:
            first_at_allocation.set()
            assert release_first.wait(timeout=8)
        return original(name)

    monkeypatch.setattr(tasks, "new_task_id", next_id)
    request = {"name": "Same concurrent task"}
    with ThreadPoolExecutor(max_workers=2) as worker:
        first = worker.submit(task_client.post, "/api/tasks", json=request)
        try:
            assert first_at_allocation.wait(timeout=6)
            second = worker.submit(task_client.post, "/api/tasks", json=request)
            second_at_allocation.wait(timeout=1)
        finally:
            release_first.set()
        responses = [first.result(timeout=8), second.result(timeout=8)]

    assert sorted(item.status_code for item in responses) == [201, 409]
    assert len(tasks.list_tasks(main.DATA_DIR)) == 1


def test_create_and_rename_cannot_commit_same_name(task_client, monkeypatch):
    existing_id, original_path = _create_task(task_client, "Existing task")
    original_file = original_path.read_bytes()
    creating_at_allocation = Event()
    rename_at_write = Event()
    release_create = Event()
    original_new_id = tasks.new_task_id
    original_write = tasks._write_task_json

    def next_id(name):
        creating_at_allocation.set()
        assert release_create.wait(timeout=8)
        return original_new_id(name)

    def track_write(directory, payload):
        if directory == original_path.parent and payload["display_name"] == "Contested task":
            rename_at_write.set()
        return original_write(directory, payload)

    monkeypatch.setattr(tasks, "new_task_id", next_id)
    monkeypatch.setattr(tasks, "_write_task_json", track_write)
    request = {"name": "Contested task"}
    with ThreadPoolExecutor(max_workers=2) as worker:
        create = worker.submit(task_client.post, "/api/tasks", json=request)
        try:
            assert creating_at_allocation.wait(timeout=6)
            rename = worker.submit(task_client.put, f"/api/tasks/{existing_id}", json=request)
            rename_at_write.wait(timeout=1)
        finally:
            release_create.set()
        assert create.result(timeout=8).status_code == 201
        assert rename.result(timeout=8).status_code == 409

    assert original_path.read_bytes() == original_file
    assert sum(task.display_name == request["name"] for task in tasks.list_tasks(main.DATA_DIR)) == 1


def test_create_task_failed_metadata_write_releases_new_directory(task_client, monkeypatch):
    task_root = tasks.tasks_root(main.DATA_DIR)
    task_path = task_root / "Retrytask-0000"
    monkeypatch.setattr(tasks, "new_task_id", lambda _name: task_path.name)
    original = os.replace

    def refuse_task_json(source, target):
        if Path(target) == task_path / "task.json":
            raise PermissionError("Unable to create task metadata")
        return original(source, target)

    with monkeypatch.context() as failure:
        failure.setattr(os, "replace", refuse_task_json)
        response = task_client.post("/api/tasks", json={"name": "Retry task"})
    assert response.status_code == 500
    assert not task_path.exists()
    assert _create_task(task_client, "Retry task")[0] == task_path.name
