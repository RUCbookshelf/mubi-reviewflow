"""One reference can have a different PDF in each research library."""
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import zipfile

import pytest
from pypdf import PdfWriter

from test_package_handoff import _export, _import_preview, fx, task, team


def document(width):
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=400)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def upload(case, actor, data):
    response = case.client.post(case.base + "/fulltext/K1/upload", headers=case.auth(actor),
                                files={"file": ("study.pdf", data, "application/pdf")})
    assert response.status_code == 200, response.text
    assert response.json()["sha256"] == hashlib.sha256(data).hexdigest()


def read(case, actor):
    response = case.client.get(case.base + "/fulltext/K1", headers=case.auth(actor))
    assert response.status_code == 200, response.text[:100]
    return response.content


def row(db):
    with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT path,sha256 FROM fulltexts WHERE zotero_key='K1'").fetchone()


def original_files(case):
    copies = [document(320), document(510), document(320)]
    for i, data in enumerate(copies):
        upload(case, i, data)
        # Simulate distinct, pre-existing files even on a reader that used a global name.
        name = case.info.dir / "pdfs" / f"edition-{i}.pdf"
        name.write_bytes(data)
        with closing(sqlite3.connect(case._screener_db(i))) as conn, conn:
            conn.execute("UPDATE fulltexts SET path=? WHERE zotero_key='K1'", (str(name),))
    return copies


def restore(case, result):
    preview = _import_preview(case, result.content)
    opened = case.client.post("/api/tasks/import-package", headers=case.auth(3),
                              files={"package": ("study.zip", result.content, "application/zip")},
                              data={"preview_sha256": result.headers["x-package-sha256"]})
    assert opened.status_code == 200, opened.text
    dest = fx.tasks_mod.find_task(opened.json()["task_id"], fx.DATA_DIR).dir
    original = [member["slug"] for member in case.users[:3]]
    expected = original.copy()
    if result.headers["x-package-type"] == "handoff":
        expected[0] = case.users[3]["slug"]
    assert opened.json()["member_slug_map"] == preview["slug_map"] == dict(zip(original, expected))
    paths = [dest / (slug + ".db") for slug in expected]
    assert all(db.is_file() for db in paths)
    return paths


def test_upload_replaces_only_the_requesting_library(task):
    a, b, c = map(document, (360, 460, 560))
    upload(task, 0, a)
    upload(task, 2, b)
    assert read(task, 0) == a
    assert read(task, 2) == b
    upload(task, 2, c)
    assert read(task, 0) == a
    assert read(task, 2) == c
    assert row(task._screener_db(0))[0] != row(task._screener_db(2))[0]


@pytest.mark.parametrize("kind", ["backup", "handoff"])
def test_member_editions_return_to_their_own_libraries(task, monkeypatch, kind):
    from coscreen import fulltext

    copies = original_files(task)
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    result = _export(task, {"package_type": kind, "confirm_private_data": kind == "backup",
                             "include_pdfs": True})
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert len(manifest["fulltexts"]) == 2
        assert {archive.read(item["archive_path"]) for item in manifest["fulltexts"]} == set(copies)
        assert manifest["schema"] == "reviewflow.task-package/4"
    dbs = restore(task, result)
    for db, pdf in zip(dbs, copies):
        path, digest = row(db)
        assert Path(path).resolve().is_relative_to(db.parent.resolve())
        assert Path(path).read_bytes() == pdf
        assert digest == hashlib.sha256(pdf).hexdigest()
    replacement = document(900)
    fulltext.save_pdf(dbs[0], "K1", replacement, pdfs_dir=dbs[0].parent / "pdfs")
    for db, pdf in zip(dbs, [replacement, copies[1], copies[2]]):
        assert Path(row(db)[0]).read_bytes() == pdf


def test_mismatched_old_source_is_neither_served_nor_exported(task):
    copies = original_files(task)
    original_path, original_digest = row(task._screener_db(1))
    Path(original_path).write_bytes(copies[0])
    response = task.client.get(task.base + "/fulltext/K1", headers=task.auth(1))
    assert response.status_code == 409
    assert b"%PDF-" not in response.content
    assert row(task._screener_db(1)) == (original_path, original_digest)
    assert Path(original_path).read_bytes() == copies[0]
    data = _export(task, {"include_pdfs": True})
    with zipfile.ZipFile(io.BytesIO(data.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert len(manifest["fulltexts"]) == 1
        assert len(manifest["skipped_fulltexts"]) == 1
    dbs = restore(task, data)
    assert row(dbs[1]) == ("", original_digest)
    assert Path(row(dbs[0])[0]).read_bytes() == copies[0]
    assert Path(row(dbs[2])[0]).read_bytes() == copies[2]



def test_unregistered_sources_are_bound_in_export_copy_only(task):
    from coscreen import review_package_exports

    copies = original_files(task)
    for i in (0, 1, 2):
        with closing(sqlite3.connect(task._screener_db(i))) as conn, conn:
            conn.execute("UPDATE fulltexts SET sha256='' WHERE zotero_key='K1'")
    data = _export(task, {"include_pdfs": True})
    with zipfile.ZipFile(io.BytesIO(data.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert len(manifest["fulltexts"]) == 2
        assert review_package_exports.latest_export(task.owner_db)["package_schema"] == manifest["schema"]
    dbs = restore(task, data)
    for i, pdf in enumerate(copies):
        assert row(task._screener_db(i))[1] == ""
        assert Path(row(dbs[i])[0]).read_bytes() == pdf


def test_export_records_the_actual_container_version(task):
    from coscreen import review_package_exports

    original_files(task)
    result = _export(task, {"include_pdfs": True})
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert review_package_exports.latest_export(task.owner_db)["package_schema"] == manifest["schema"]


def test_member_editions_reject_missing_reassigned_or_duplicate_bindings(task):
    original_files(task)
    result = _export(task, {"include_pdfs": True})
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        members = {n: archive.read(n) for n in archive.namelist() if n != "manifest.json"}
        raw = archive.read("manifest.json")
    for change in ("drop", "reassign", "repeat", "feature"):
        manifest = json.loads(raw)
        items = manifest["fulltexts"]
        if change == "drop":
            items.pop()
        elif change == "reassign":
            items[0]["zotero_key"] = "K2"
        elif change == "repeat":
            items.append(items[0])
        else:
            manifest["features"].remove("member_pdf_editions")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
            archive.writestr("manifest.json", json.dumps(manifest))
        check = task.client.post("/api/tasks/import-package/preflight", headers=task.auth(3),
                                 files={"package": ("modified.zip", out.getvalue(), "application/zip")})
        assert check.status_code == 400, (change, check.text)
        expected = "feature_unsupported" if change == "feature" else "fulltexts_invalid"
        assert expected in check.text, (change, check.text)



def test_old_highlight_keeps_original_location_across_pdf_replacement(task, monkeypatch):
    from coscreen import fulltext

    db = task._screener_db(0)
    a, b = document(300), document(480)
    upload(task, 0, a)
    mark = dict(kind="highlight", page=1, text="Repeated passage", color="jade", note="Original note",
                rects=[[10, 20, 45, 30]])
    assert fulltext.add_highlight_rects(db, "K1", [mark]) == 1
    # Old libraries have no edition recorded until their next replacement.
    with closing(sqlite3.connect(db)) as conn, conn:
        if "source_sha256" in {c[1] for c in conn.execute("PRAGMA table_info(highlights)")}:
            conn.execute("UPDATE highlights SET source_sha256='' WHERE zotero_key='K1'")
    upload(task, 0, b)
    historical, = fulltext.get_highlights_with_rects(db, "K1")
    assert historical["rects"] == []
    assert historical["source_changed"] is True
    assert historical["note"] == mark["note"]
    assert fulltext.add_highlight_rects(db, "K1", [{**mark, "note": "Replacement note"}]) == 1
    assert fulltext.add_highlight_rects(db, "K1", [mark]) == 0
    monkeypatch.setenv("REVIEWFLOW_ALLOW_FULL_BACKUP", "on")
    backup = _export(task, {"include_pdfs": True, "package_type": "backup",
                             "confirm_private_data": True})
    restored = restore(task, backup)[0]
    for library in (db, restored):
        before, current = fulltext.get_highlights_with_rects(library, "K1")
        assert before["source_changed"] is True and before["rects"] == []
        assert current["rects"] == mark["rects"] and current["note"] == "Replacement note"
        fulltext.save_pdf(library, "K1", a, pdfs_dir=library.parent / "pdfs")
        first, second = fulltext.get_highlights_with_rects(library, "K1")
        assert first["note"] == mark["note"] and first["rects"] == mark["rects"]
        assert second["source_changed"] is True and second["rects"] == []
    sanitized = restore(task, _export(task, {"include_pdfs": True}))[0]
    assert fulltext.get_highlights_with_rects(sanitized, "K1") == []


def test_annotation_from_stale_tab_cannot_be_saved_on_a_new_pdf(team, monkeypatch):
    import uuid

    monkeypatch.setenv("REVIEWFLOW_MODE", "server")
    _, client, users = team
    task = fx.ArbitrationSessionTests()
    task.client, task.users = client, users
    task.task = client.post("/api/tasks", json={"name": "edition-" + uuid.uuid4().hex[:8]},
                            headers=task.auth(0)).json()["task_id"]
    task.info = fx.tasks_mod.find_task(task.task, fx.DATA_DIR)
    task.base = f"/api/tasks/{task.task}"
    task._seed(0, {"K1": "include"})
    a, b = document(310), document(540)
    upload(task, 0, a)
    digest = hashlib.sha256(a).hexdigest()
    article = task.base + "/fulltext/K1"
    response = task.client.get(article, headers=task.auth(0))
    assert response.status_code == 200
    upload(task, 0, b)
    payload = {"zotero_key": "K1", "source_sha256": digest, "events": [
        {"page": 1, "text": "Only in the first PDF", "rects": [[5, 10, 15, 25]]}]}
    url = task.base + "/highlights"
    reply = task.client.post(url, headers=task.auth(0), json=payload)
    assert reply.status_code == 409, reply.text
    assert reply.json()["detail"]["code"] == "fulltext_source_mismatch"
    assert task.client.get(url + "/K1", headers=task.auth(0)).json()["highlights"] == []
    assert response.headers["X-PDF-SHA256"] == digest
    payload["source_sha256"] = hashlib.sha256(b).hexdigest()
    assert task.client.post(url, headers=task.auth(0), json=payload).json()["saved"] == 1
