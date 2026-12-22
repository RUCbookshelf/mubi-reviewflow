"""Real team coding routes and a task-package round trip with PDF evidence."""
from __future__ import annotations

import io
import sqlite3
import uuid
import zipfile
from contextlib import closing

import pytest
from pypdf import PdfWriter

from coscreen import coding, coding_evidence, db, fulltext, review_workflow, runtime_switches, tasks
from coscreen.models import Article


@pytest.fixture(scope="module")
def team():
    import test_216_member_write_routes as fixture
    class EvidenceTeam(fixture.MemberWriteRoutesTests):
        pass

    routes = EvidenceTeam
    routes.setUpClass(username_suffix="-" + uuid.uuid4().hex[:10])
    try:
        yield routes, fixture.ITEM, fixture._PNG
    finally:
        routes.tearDownClass()


def source(path, key):
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    meta = fulltext.save_pdf(path, key, buffer.getvalue(), pdfs_dir=path.parent / "pdfs")
    return {"key": key, "sha256": meta.sha256, "text": "80", "offset": 5,
            "pages": [{"page": 1, "rects": [[10, 15, 30, 25]]}]}


def test_team_actor_replay_scope_and_shared_evidence(team, monkeypatch):
    monkeypatch.setattr(runtime_switches, "PDFCRAFT", True)
    routes, key, _ = team
    owner, coder, peer = routes.user_db
    path = routes.user_db[coder]
    dim = str(routes.dim_id)
    coding.add_dimension(routes.user_db[owner], coding.list_dimensions(path)[0]["name"], "text", [])
    coding_evidence.ensure_fields(routes.user_db[owner])
    q = source(path, key)
    url = f"/api/tasks/{routes.task_id}/coding"
    headers = {**routes._auth(coder), "X-Request-Id": str(uuid.uuid4())}
    payload = {"zotero_key": key, "notes": {dim: "Kept\n[PDF 1] 80"},
               "evidence": {dim: {"pdf_quotes": [q]}}}
    for _ in range(2):
        response = routes.client.post(url + "/values-batch", headers=headers,
                                      json={**payload, "values": {dim: "80"}})
        assert response.status_code == 200, response.text
        assert response.json()["evidence"][dim]["pdf_quotes"] == [q]
    with closing(sqlite3.connect(routes.user_db[peer])) as conn:
        assert not conn.execute("SELECT text FROM coding_notes WHERE zotero_key=?", (key,)).fetchall()
    spoof = routes.client.post(url + "/values-batch", headers=routes._auth(coder),
                               params={"screener": routes.users[peer]["username"]}, json=payload)
    assert spoof.status_code == 403
    invalid = routes.client.post(url + "/submission-evidence", headers=routes._auth(coder),
                                 json={**payload, "values": {dim: "73"}})
    assert invalid.status_code == 422
    conflict = routes.client.post(url + "/values-batch", headers=headers,
                                  json={**payload, "values": {dim: "73"}})
    assert conflict.status_code == 409
    canonical = routes.client.post(url + "/submission-evidence", headers=routes._auth(coder),
                                   json={**payload, "notes": {dim: "Kept\n[PDF 1] 80\nChecked"}})
    assert canonical.status_code == 200, canonical.text
    assert canonical.json()["evidence"][dim]["pdf_quotes"] == [q]
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT value FROM coding_values WHERE zotero_key=?", (key,)).fetchall() == [("80",)]


def test_package_without_pdf_preserves_note_image_and_origin(team, monkeypatch):
    monkeypatch.setattr(runtime_switches, "PDFCRAFT", True)
    routes, key, png = team
    owner = next(iter(routes.user_db))
    headers = routes._auth(owner)
    client = routes.client
    created = client.post("/api/tasks", headers=headers, json={"name": "Quotes " + uuid.uuid4().hex[:8]})
    assert created.status_code == 201
    task = created.json()["task_id"]
    info = tasks.find_task(task, routes.main_mod.DATA_DIR)
    path = info.dir / (tasks.slugify_screener(routes.users[owner]["username"]) + ".db")
    db.init_db(path)
    review_workflow.migrate(path)
    db.upsert_articles(path, [Article(zotero_key=key, title="Example")], [])
    dim = str(coding.add_dimension(path, "Participants", "text", []))
    q = source(path, key)
    root = f"/api/tasks/{task}"
    decision = client.post(root + "/decisions", headers=headers,
                           json={"zotero_key": key, "decision": "include"})
    assert decision.status_code == 200, decision.text
    staged = client.post(root + "/coding/evidence/uploads", headers=headers,
                         files={"file": ("evidence.png", png, "image/png")},
                         data={"zotero_key": key, "dim_id": dim})
    assert staged.status_code == 200, staged.text
    url = root + "/coding/values-batch"
    first = client.post(url, headers=headers, json={"zotero_key": key, "notes": {dim: "Kept"},
                        "evidence": {dim: {"upload_ids": [staged.json()["upload_id"]]}}})
    assert first.status_code == 200, first.text
    def handoff_contains_image():
        result = client.post(root + "/package/export", json={"include_pdfs": False}, headers=headers)
        assert result.status_code == 200, result.content[:160]
        with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
            return any(png in archive.read(member) for member in archive.namelist())

    assert not handoff_contains_image()  # A note alone does not complete a coding form.
    filled = {"zotero_key": key, "values": {dim: "80"}}
    draft = client.post(url, headers=headers, json={**filled, "draft": True})
    assert draft.status_code == 200 and draft.json()["draft"] is True
    assert not handoff_contains_image()  # All fields filled, explicitly saved as a draft.
    submitted = client.post(url, headers=headers, json=filled)
    assert submitted.status_code == 200 and not submitted.json()["draft"]
    assert handoff_contains_image()
    current = client.get(root + "/undo/coding", headers=headers).json()["latest"]
    undo = client.post(root + "/undo/coding", headers=headers, json={"entry_id": current["entry_id"]})
    assert undo.status_code == 200, undo.text
    assert not handoff_contains_image()
    note = "Kept\n[PDF 1] 80"
    saved = client.post(url, headers=headers, json={**filled, "notes": {dim: note},
                        "evidence": {dim: {"pdf_quotes": [q]}}})
    assert saved.status_code == 200, saved.text
    assert len(saved.json()["evidence"][dim]["images"]) == 1
    exported = client.post(root + "/package/export", json={"include_pdfs": False}, headers=headers)
    assert exported.status_code == 200
    files = {"package": ("task.zip", exported.content, "application/zip")}
    preview = client.post("/api/tasks/import-package/preflight", headers=headers, files=files)
    assert preview.status_code == 200, preview.text
    restored = client.post("/api/tasks/import-package", headers=headers, files=files,
                           data={"preview_sha256": preview.json()["package_sha256"]})
    assert restored.status_code == 200, restored.text
    new_task = restored.json()["task_id"]
    assert new_task != task
    item = client.get(f"/api/tasks/{new_task}/work-items/coding/{key}", headers=headers)
    assert item.status_code == 200, item.text
    record = item.json()["evidence"][dim]
    assert record["text"] == note
    assert record["pdf_quotes"] == [q]
    assert len(record["images"]) == 1
    assert client.get(record["images"][0]["url"], headers=headers).content == png
    assert client.get(f"/api/tasks/{new_task}/fulltext/{key}", headers=headers).status_code == 404
