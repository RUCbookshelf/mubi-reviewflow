"""Transport privacy through the real preflight, archive and import endpoints."""
import hashlib
import io
import json
import sqlite3
import uuid
import zipfile
from contextlib import closing

import pytest

import test_2_1_5_arbitration_session as fx


@pytest.fixture(scope="module")
def team():
    with fx.TestClient(fx.app) as client:
        users = []
        for i in range(4):
            row = fx.auth_mod.create_user(f"handoff{i}-{uuid.uuid4().hex}@example.test", "Transfer-2026-Test")
            users.append(dict(user_id=row["id"], username=row["username"],
                              slug=fx.tasks_mod.slugify_screener(row["username"]),
                              token=fx.auth_mod.create_access_token(row["id"], row["username"])))
        yield fx, client, users


@pytest.fixture
def task(team, monkeypatch):
    fx, client, users = team
    monkeypatch.setenv("REVIEWFLOW_MODE", "server")
    monkeypatch.delenv("REVIEWFLOW_ALLOW_FULL_BACKUP", raising=False)
    case = fx.ArbitrationSessionTests()
    case.client, case.users = client, users
    case._testMethodName = "handoff-" + uuid.uuid4().hex[:12]
    case.setUp()
    case._seed_three()
    case.base = f"/api/tasks/{case.task}"
    case.endpoint = case.base + "/package"
    return case


def _seed_private(case):
    from coscreen import workspace_undo

    nonce = uuid.uuid4().hex
    reading = case.base + "/reading-personal/screen?zotero_key=K1"
    session = case._session_url()
    headers = case.auth(1)
    assert case.client.put(reading, headers=headers, json=dict(
        field="note", text="private-" + nonce, version=0)).status_code == 200
    assert case.client.get(session + "?stage=stage1&include_personal=true",
                           headers=headers).status_code == 200
    assert case.client.post(session + "/personal", headers=headers, json=dict(
        stage="stage1", zotero_key="K1", version=0, choice="exclude",
        reason="draft-" + nonce, evidence="quote-" + nonce, note="memo-" + nonce)).status_code == 200
    with closing(sqlite3.connect(case._screener_db(1))) as db, db:
        workspace_undo.begin_save(db)
        db.execute("INSERT INTO workspace_undo(task_id,actor_id,stage,zotero_key,before_json,after_json) "
                   "VALUES (?, 'user','stage1','K1',?, '{}')", (case.task, json.dumps({"value": nonce})))
        db.execute("INSERT INTO highlights(zotero_key, page, text, note, created_at) "
                   "VALUES ('K1',1,'text',?,'2026-01-01')", ("highlight-" + nonce,))
    assert case.client.get(reading, headers=case.auth()).json()["note"] == ""
    return nonce, reading


def _export(case, body=None, actor=0, status=200):
    response = case.client.post(case.endpoint + "/export", json=body, headers=case.auth(actor))
    assert response.status_code == status, (response.status_code, response.content[:150])
    return response


def _import_preview(case, data):
    response = case.client.post("/api/tasks/import-package/preflight", headers=case.auth(3),
                                files={"package": ("task.zip", data, "application/zip")})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("options", [None, {"include_pdfs": False, "include_search": False}])
def test_default_handoff_sanitizes_bytes_preserves_decisions_and_source(team, task, options, tmp_path):
    fx = team[0]
    nonce, reading = _seed_private(task)
    result = _export(task, options)
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        assert not [name for name in archive.namelist() if nonce.encode() in archive.read(name)]
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["package_type"] == result.headers["x-package-type"] == "handoff"
        for member in manifest["members"]:
            assert hashlib.sha256(archive.read(member["path"])).hexdigest() == member["sha256"]
        for i in range(3):
            snapshot = tmp_path / f"member{i}.db"
            snapshot.write_bytes(archive.read("db/" + task.users[i]["slug"] + ".db"))
            with closing(sqlite3.connect(snapshot)) as db:
                assert db.execute("SELECT count(*) FROM decisions").fetchone() == (3,)
                assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert task.client.get(reading, headers=task.auth(1)).json()["note"] == "private-" + nonce
    backup = task.client.get(task._session_url() + "?stage=stage1&include_personal=true",
                             headers=task.auth(1)).json()
    assert backup["personal"]["K1"]["reason"] == "draft-" + nonce
    preview = _import_preview(task, result.content)
    assert preview["package_type"] == "handoff"
    restored = task.client.post("/api/tasks/import-package", headers=task.auth(3),
                                files={"package": ("task.zip", result.content, "application/zip")},
                                data={"preview_sha256": preview["package_sha256"]})
    assert restored.status_code == 200, restored.text
    info = fx.tasks_mod.find_task(restored.json()["task_id"], fx.DATA_DIR)
    assert info.task_id != task.task
    for i in range(3):
        name = restored.json()["member_slug_map"][task.users[i]["slug"]]
        with closing(sqlite3.connect(info.dir / (name + ".db"))) as db:
            assert db.execute("SELECT count(*) FROM decisions").fetchone() == (3,)


def test_server_backup_closed_until_enabled_and_owner_confirmed(task, monkeypatch):
    url = task.endpoint + "/preflight"
    params = {"package_type": "backup"}
    consent = dict(params, confirm_private_data=True)
    _export(task, consent, status=403)
    assert task.client.get(url, params=params, headers=task.auth()).status_code == 403
    report = task.client.get(url, headers=task.auth()).json()
    assert report["package_type"] == "handoff"
    assert report["full_backup_allowed"] is False
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "false")
    _export(task, consent, status=403)
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    assert task.client.get(url, params=params, headers=task.auth(1)).status_code == 403
    _export(task, consent, actor=1, status=403)
    _export(task, params, status=422)
    _export(task, dict(params, confirm_private_data="true"), status=422)
    _export(task, {"package_type": "unknown"}, status=422)
    report = task.client.get(url, params=params, headers=task.auth()).json()
    assert report["package_type"] == "backup"
    assert report["full_backup_allowed"] is True
    monkeypatch.delenv("REVIEWFLOW_ALLOW_FULL_BACKUP")
    _export(task, consent, status=403)


@pytest.mark.parametrize("mode", ["desktop", "server"])
def test_confirmed_backup_preserves_personal_data(task, mode, monkeypatch):
    nonce, _ = _seed_private(task)
    monkeypatch.setenv("REVIEWFLOW_MODE", mode)
    if mode == "server":
        monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    report = task.client.get(task.endpoint + "/preflight", headers=task.auth()).json()
    assert report["full_backup_allowed"] is True
    _export(task, {"package_type": "backup"}, status=422)
    response = _export(task, {"package_type": "backup", "confirm_private_data": True})
    assert response.headers["x-package-type"] == "backup"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert json.loads(archive.read("manifest.json"))["package_type"] == "backup"
        assert nonce.encode() in archive.read("db/" + task.users[1]["slug"] + ".db")
        assert nonce.encode() in archive.read("collaboration.db")
    assert _import_preview(task, response.content)["package_type"] == "backup"


def test_complete_backup_restores_only_matching_owner_private_work(task, monkeypatch):
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    nonce = uuid.uuid4().hex
    reading = "/reading-personal/screen?zotero_key=K1"
    path = task._session_url()
    own = task.auth()
    assert task.client.put(task.base + reading, headers=own, json=dict(
        field="note", text=nonce, version=0)).status_code == 200
    assert task.client.get(path + "?stage=stage1&include_personal=true", headers=own).status_code == 200
    assert task.client.post(path + "/personal", headers=own, json=dict(
        stage="stage1", zotero_key="K1", version=0, choice="include", reason="",
        evidence=nonce, note=nonce)).status_code == 200
    package = _export(task, {"package_type": "backup", "confirm_private_data": True})
    for recipient in (0, 3):
        headers = task.auth(recipient)
        restored = task.client.post("/api/tasks/import-package", headers=headers,
                                    files={"package": ("backup.zip", package.content, "application/zip")},
                                    data={"preview_sha256": package.headers["x-package-sha256"]})
        assert restored.status_code == 200, restored.text
        new_id = restored.json()["task_id"]
        result = task.client.get(f"/api/tasks/{new_id}" + reading, headers=headers)
        directory = fx.tasks_mod.find_task(new_id, fx.DATA_DIR).dir
        if recipient == 0:
            assert result.status_code == 200, result.text
            assert result.json()["note"] == nonce
            reopened = task.client.get(path.replace(task.task, new_id) + "?stage=stage1&include_personal=true",
                                       headers=headers)
            assert reopened.status_code == 200, reopened.text
            assert reopened.json()["personal"]["K1"]["note"] == nonce
        else:
            # The new owner may have a separate library without this article.
            assert result.status_code in (200, 404) and nonce not in result.text
            with closing(sqlite3.connect(directory / task.owner_db.name)) as conn:
                assert not conn.execute("SELECT 1 FROM reading_personal WHERE task_id=?", (new_id,)).fetchone()
        store = directory / "collaboration.db"
        with closing(sqlite3.connect(store)) as conn:
            found = conn.execute("SELECT note FROM arbitration_personal WHERE task_id=?", (new_id,)).fetchall()
        assert found == ([(nonce,)] if recipient == 0 else [])


def test_handoff_clears_deleted_pages_and_history_but_keeps_shared_report(task):
    leaked = uuid.uuid4().hex
    history = json.dumps({"links": [leaked]})
    with closing(sqlite3.connect(task.owner_db)) as conn, conn:
        conn.execute("PRAGMA secure_delete=OFF")
        conn.execute("CREATE TABLE old_cache (value TEXT)")
        conn.execute("INSERT INTO old_cache VALUES (?)", (leaked * 1000,))
        conn.commit()
        conn.execute("DELETE FROM old_cache")
        conn.execute("CREATE TABLE IF NOT EXISTS report_evidence_state (actor TEXT PRIMARY KEY, "
                     "revision INTEGER, state TEXT, previous TEXT, previous_stage TEXT)")
        conn.execute("INSERT INTO report_evidence_state(actor,revision,state,previous,previous_stage) "
                     "VALUES ('*',2,'confirmed-public',?,'screen')", (history,))
        conn.execute("INSERT INTO report_evidence_state(actor,revision,state) VALUES ('2',1,?)", (history,))
    assert leaked.encode() in task.owner_db.read_bytes()
    handoff = _export(task)
    with zipfile.ZipFile(io.BytesIO(handoff.content)) as archive:
        raw = archive.read("db/" + task.owner_db.name)
        assert leaked.encode() not in raw
        assert b"confirmed-public" in raw
    assert leaked.encode() in task.owner_db.read_bytes()
