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
import test_s2_terminal_facts as seal_fixture
from coscreen import team_flow_receipts as receipts
from coscreen import team_terminal_facts as facts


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


def test_handoff_removes_private_tags_without_changing_source_or_backup(task, monkeypatch, tmp_path):
    from custom_backend.article_tags_api import _SCHEMA

    nonce = uuid.uuid4().hex
    member = task._seed(1, {"K1": "include"}, stage="stage2")
    with closing(sqlite3.connect(task.owner_db)) as owner, owner:
        owner.executescript(_SCHEMA)
        owner.execute("INSERT INTO article_tag_groups VALUES"
                      "('g','Design','design','multiple','Study','study',0,1,'a','a')")
        owner.execute("INSERT INTO article_tags VALUES ('t','g','RCT','rct',0,1,'a','a')")
    with closing(sqlite3.connect(member)) as db, db:
        db.executescript(_SCHEMA)
        db.execute("INSERT INTO article_tag_marks VALUES ('K1','t','a','a')")
        db.execute("CREATE TABLE personal_report_labels (report_id TEXT, label TEXT)")
        db.execute("INSERT INTO personal_report_labels VALUES ('K1',?)", (nonce,))
        for table in ("decisions", "stage2_decisions"):
            db.execute(f"UPDATE {table} SET tags=?,notes='formal note' WHERE zotero_key='K1'", (nonce,))
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    for kind in ("handoff", "backup"):
        response = _export(task, {"package_type": kind, "confirm_private_data": kind == "backup"})
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            if kind == "handoff":
                assert all(nonce.encode() not in archive.read(name) for name in archive.namelist())
            for path in (member, task.owner_db):
                snapshot = tmp_path / (kind + path.name)
                snapshot.write_bytes(archive.read("db/" + path.name))
                with closing(sqlite3.connect(snapshot)) as db:
                    if path == task.owner_db:
                        assert db.execute("SELECT name FROM article_tags").fetchall() == [("RCT",)]
                        continue
                    expected = nonce if kind == "backup" else ""
                    for table in ("decisions", "stage2_decisions"):
                        assert db.execute(f"SELECT decision,notes,tags FROM {table} WHERE zotero_key='K1'"
                                          ).fetchone() == ("include", "formal note", expected)
                    marks = db.execute("SELECT zotero_key,tag_id FROM article_tag_marks").fetchall()
                    assert marks == ([("K1", "t")] if kind == "backup" else [])
                    if kind == "backup":
                        assert db.execute("SELECT label FROM personal_report_labels").fetchall() == [(nonce,)]
                    else:
                        assert not db.execute("SELECT 1 FROM sqlite_master "
                                              "WHERE name='personal_report_labels'").fetchone()
    with closing(sqlite3.connect(member)) as db:
        for table in ("decisions", "stage2_decisions"):
            assert db.execute(f"SELECT tags FROM {table} WHERE zotero_key='K1'").fetchone() == (nonce,)
        assert db.execute("SELECT tag_id FROM article_tag_marks").fetchall() == [("t",)]
        assert db.execute("SELECT label FROM personal_report_labels").fetchall() == [(nonce,)]


def _legacy_seal(payload, text):
    for opinion in payload["opinions"]:
        opinion["source_row"]["tags"] = text
        opinion["notes"] = "formal vote note"
    return seal_fixture.refresh_payload(payload)


def _redacted_seal(record):
    payload = _legacy_seal(json.loads(json.dumps(record["payload"])), "")
    fields = seal_fixture.expected_metadata(payload)
    fields.pop("payload_json")
    return dict(record, payload=payload, **fields)


def _sealed_receipt(task, nonce, *, invalid_history=False):
    from test_216_terminal_observation import fixture_make_v2_observation

    member, shared = task._screener_db(1), task.info.dir / "collaboration.db"
    for path in (member, shared):
        facts.prepare_team_terminal_facts(path)
    receipts.prepare_team_flow_receipts(shared)
    with closing(sqlite3.connect(member)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        actor = facts.append_seal_on(db, _legacy_seal(fixture_make_v2_observation(), nonce),
                                     origin="actor")
    with closing(sqlite3.connect(shared)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        archived, = facts.archive_seals_on(db, [actor])
        old = facts.append_seal_on(db, _legacy_seal(seal_fixture.make_payload(
            kind="adjudicated", stage="stage2", final_decision="exclude"), nonce), origin="collab")
        replacement = _legacy_seal(seal_fixture.make_payload(kind="adjudicated", stage="stage2"), nonce)
        facts.correct_seal_on(db, old["seal_id"], replacement, origin="collab")
        current = facts.read_seal_on(db, task_instance_id="instance-1", stage="stage2", item_key="K1")
        evidence = dict(old, replaced_by=current["seal_id"], reason="formal correction")
        if invalid_history:
            evidence["content_sha256"] = "0" * 64
        receipt = receipts.append_receipt_on(db, {
            "schema": receipts.PAYLOAD_SCHEMA, "task_instance_id": "instance-1", "actor_user_id": 1,
            "operation": "correction", "request_id": "r1", "request_sha256": "5" * 64,
            "recorded_at": seal_fixture.STAMP, "source_registration_id": None, "source_generation": None,
            "result": {"correction": {"previous": {"seal_id": old["seal_id"]},
                                      "in_effect": {"seal_id": current["seal_id"]}},
                       "seals": [{"seal_id": actor["seal_id"]}]},
            "internal_evidence": {"voided_seals": [evidence]},
        })
    return actor, archived, old, current, receipt


def test_handoff_seal_receipts_preserve_history(task, tmp_path, monkeypatch):
    nonce = uuid.uuid4().hex
    actor, archived, old, current, receipt = _sealed_receipt(task, nonce)
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    for kind in ("handoff", "backup"):
        response = _export(task, {"package_type": kind, "confirm_private_data": kind == "backup"})
        project = _redacted_seal if kind == "handoff" else dict
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            if kind == "handoff":
                assert all(nonce.encode() not in archive.read(name) for name in archive.namelist())
            member = task._screener_db(1)
            for path, original in (("db/" + member.name, actor), ("collaboration.db", archived)):
                snapshot = tmp_path / (kind + path.split("/")[-1])
                snapshot.write_bytes(archive.read(path))
                with closing(sqlite3.connect(snapshot)) as db, db:
                    db.row_factory = sqlite3.Row
                    db.execute("BEGIN")
                    assert facts.read_seal_on(db, task_instance_id="instance-1", stage="stage1",
                                              item_key="K1") == project(original)
                    if path != "collaboration.db":
                        continue
                    assert facts.read_seal_on(db, task_instance_id="instance-1", stage="stage2",
                                              item_key="K1") == project(current)
                    saved = receipts.read_receipt_on(db, task_instance_id="instance-1", actor_user_id=1,
                                                     operation="correction", request_id="r1")
                    assert saved["receipt_id"] == receipt["receipt_id"]
                    assert saved["result"]["seals"] == [{"seal_id": project(actor)["seal_id"]}]
                    assert saved["result"]["correction"] == {
                        "previous": {"seal_id": project(old)["seal_id"]},
                        "in_effect": {"seal_id": project(current)["seal_id"]}}
                    assert saved["internal_evidence"]["voided_seals"] == [
                        dict(project(old), replaced_by=project(current)["seal_id"], reason="formal correction")]
                    if kind == "backup":
                        assert saved == receipt
                    with pytest.raises(sqlite3.IntegrityError):
                        db.execute("UPDATE team_flow_receipts SET payload_json='{}'")
                    with pytest.raises(sqlite3.IntegrityError):
                        db.execute("DELETE FROM team_terminal_seals")
    with closing(sqlite3.connect(task.info.dir / "collaboration.db")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        assert receipts.read_receipt_on(db, task_instance_id="instance-1", actor_user_id=1,
                                        operation="correction", request_id="r1") == receipt


@pytest.mark.parametrize("invalid", ["seal", "receipt"])
def test_handoff_refuses_invalid_seal(task, invalid):
    _sealed_receipt(task, uuid.uuid4().hex, invalid_history=invalid == "receipt")
    if invalid == "seal":
        with closing(sqlite3.connect(task._screener_db(1))) as db, db:
            db.execute("INSERT OR REPLACE INTO team_terminal_seals "
                       "SELECT seal_id,task_instance_id,stage,item_key,kind,final_decision,"
                       "content_sha256,?,sealed_at,archived_at,origin,payload_json "
                       "FROM team_terminal_seals WHERE item_key='K1'", ("0" * 64,))
    report = task.client.get(task.endpoint + "/preflight", headers=task.auth())
    assert report.status_code == 400
    for response in [report, _export(task, {"package_type": "handoff"}, status=400)]:
        assert "handoff_sanitization_failed" in response.text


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


@pytest.mark.parametrize("actor", [3, 1])
def test_handoff_recipient_can_continue_without_overwriting_other_screeners(task, actor):
    """The recipient may be new, or may already have submitted different decisions."""
    nonce, _ = _seed_private(task)
    package = _export(task)
    headers = task.auth(actor)
    files = {"package": ("handoff.zip", package.content, "application/zip")}
    preview = task.client.post("/api/tasks/import-package/preflight", headers=headers, files=files)
    assert preview.status_code == 200, preview.text
    result = task.client.post("/api/tasks/import-package", headers=headers, files=files,
                              data={"preview_sha256": preview.json()["package_sha256"]})
    assert result.status_code == 200, result.text
    restored = result.json()
    base = "/api/tasks/" + restored["task_id"]
    articles = task.client.get(base + "/articles", headers=headers)
    assert articles.status_code == 200, articles.text
    assert {item["zotero_key"] for item in articles.json()["articles"]} == {"K1", "K2", "K3"}
    personal = task.client.get(base + "/reading-personal/screen?zotero_key=K1", headers=headers)
    assert personal.status_code == 200 and not personal.json()["note"] and nonce not in personal.text
    mapping = restored["member_slug_map"]
    assert preview.json()["slug_map"] == mapping
    assert mapping[task.users[0]["slug"]] == task.users[actor]["slug"]
    assert len({name.casefold() for name in mapping.values()}) == len(mapping) == 3
    info = fx.tasks_mod.find_task(restored["task_id"], fx.DATA_DIR)
    assert task.users[actor]["username"] in info.screeners
    receipt = json.loads((info.dir / "task.json").read_text(encoding="utf8"))["handoff_history"][-1]
    assert receipt["member_slug_map"] == mapping
    assert receipt["source"] == task.users[0]["slug"]
    assert receipt["package_sha256"] == preview.json()["package_sha256"]
    assert nonce not in json.dumps(receipt)
    for i, original in enumerate((("include", "exclude"), ("include", "include"),
                                  ("exclude", "exclude"))):
        path = info.dir / (mapping[task.users[i]["slug"]] + ".db")
        assert path.is_file()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            decisions = db.execute("SELECT decision FROM decisions ORDER BY zotero_key").fetchall()
            assert [row[0] for row in decisions] == [*original, "include"]
    with closing(sqlite3.connect(task.owner_db.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT count(*) FROM decisions").fetchone() == (3,)


def test_handoff_image_evidence_survives_han_username_and_second_transfer(task):
    from PIL import Image
    from coscreen import coding, db, review_workflow

    client = task.client
    owner = task.auth()
    first = client.post("/api/tasks", headers=owner, json={"name": "Evidence " + uuid.uuid4().hex[:8]})
    assert first.status_code == 201, first.text
    tid = first.json()["task_id"]
    base = "/api/tasks/" + tid
    path = fx.tasks_mod.find_task(tid, fx.DATA_DIR).dir / (task.users[0]["slug"] + ".db")
    db.init_db(path)
    review_workflow.migrate(path)
    db.upsert_articles(path, fx.ARTICLES[:1], [])
    dim = str(coding.add_dimension(path, "Reported sample", "text", []))
    decision = client.post(base + "/decisions", headers=owner,
                           json={"zotero_key": "K1", "decision": "include"})
    assert decision.status_code == 200, decision.text
    image = io.BytesIO()
    Image.new("RGB", (4, 4), (11, 45, 28)).save(image, format="PNG")
    upload = client.post(base + "/coding/evidence/uploads", headers=owner,
                         files={"file": ("evidence.png", image.getvalue(), "image/png")},
                         data={"zotero_key": "K1", "dim_id": dim})
    assert upload.status_code == 200, upload.text
    submitted = client.post(base + "/coding/values-batch", headers=owner, json={
        "zotero_key": "K1", "values": {dim: "72"}, "notes": {dim: "n = 72"},
        "evidence": {dim: {"upload_ids": [upload.json()["upload_id"]]}}})
    assert submitted.status_code == 200, submitted.text
    user = fx.auth_mod.create_user("交接人" + uuid.uuid4().hex[:12], "Transfer-2026-Test")
    token = fx.auth_mod.create_access_token(user["id"], user["username"])
    chinese = {"Authorization": "Bearer " + token}
    for sender, recipient in ((owner, chinese), (chinese, task.auth(3))):
        package = client.post(base + "/package/export", headers=sender, json={"include_pdfs": False})
        assert package.status_code == 200, package.status_code
        files = {"package": ("copy.zip", package.content, "application/zip")}
        preview = client.post("/api/tasks/import-package/preflight", headers=recipient, files=files)
        assert preview.status_code == 200, preview.text
        restored = client.post("/api/tasks/import-package", headers=recipient, files=files,
                               data={"preview_sha256": preview.json()["package_sha256"]})
        assert restored.status_code == 200, restored.text
        base = "/api/tasks/" + restored.json()["task_id"]
        loaded = client.get(base + "/work-items/coding/K1", headers=recipient)
        assert loaded.status_code == 200, loaded.text
        data = loaded.json()
        values = client.get(base + "/coding/values/K1", headers=recipient)
        assert values.status_code == 200, values.text
        assert values.json()["values"][dim] == "72"
        assert data["evidence"][dim]["text"] == "n = 72"
        picture = data["evidence"][dim]["images"][0]
        assert client.get(picture["url"], headers=recipient).content == image.getvalue()
