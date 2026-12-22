"""PDF citations follow their actor's coding note through save, replay and undo."""
from __future__ import annotations

import copy
import sqlite3
import uuid
from contextlib import closing

import pytest

from coscreen import coding, coding_evidence, db, runtime_switches, workspace_undo
from coscreen.models import Article
from coscreen.research_trace import TraceContext
from custom_backend.workspace_undo_api import (
    CodingBatchIn, SubmissionEvidenceIn, _evidence_intents,
)


def context():
    return TraceContext(task_id="quotes", actor_id=202, source="manual",
                        request_id=str(uuid.uuid4()))


def citation(key="K1"):
    return {"key": key, "sha256": "a" * 64, "offset": 4, "text": "80 人",
            "pages": [{"page": 3, "rects": [[2, 31.5, 103, 40]]},
                      {"page": 4, "rects": [[2, 48, 65, 57]]}]}


NOTE = "📝已有\n[PDF 3, 4] 80 人"


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_switches, "PDFCRAFT", True, raising=False)
    path = tmp_path / "task" / "actor.db"
    path.parent.mkdir()
    db.init_db(path)
    db.upsert_articles(path, [Article(zotero_key=key, title=key) for key in ("K1", "K2")], [])
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO fulltexts(zotero_key,filename,path,sha256,n_pages,added_at) "
                     "VALUES('K1','source.pdf','source.pdf',?,5,'')", ("a" * 64,))
    dim = coding.add_dimension(path, "Randomized", "text", [])
    other = coding.add_dimension(path, "Follow-up", "text", [])
    coding_evidence.ensure_fields(path)
    return path, dim, other


def read(path, dim, key="K1"):
    return coding_evidence.evidence_state(path, key, path)["evidence"][str(dim)]


def save(path, dim, notes=NOTE, quotes=None, *, actor=None, canonical=False):
    model = SubmissionEvidenceIn if canonical else CodingBatchIn
    intent = {} if quotes is None else {"pdf_quotes": quotes}
    req = model(zotero_key="K1", notes={dim: notes}, evidence={dim: intent})
    coding_evidence.save_form(path, "K1", {}, notes=req.notes,
                              evidence=_evidence_intents(req.evidence),
                              trace_context=actor or context(), submission_evidence=canonical)


def test_round_trip_retry_disable_and_undo(library, monkeypatch):
    path, dim, other = library
    coding_evidence.save_form(path, "K1", {dim: "80"}, notes={dim: "📝已有", other: "Keep"},
                              evidence=None, trace_context=context())
    with closing(sqlite3.connect(path)) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='workflow_pdf_quotes'").fetchone()
    actor = context()
    for _ in range(2):
        save(path, dim, quotes=[citation()], actor=actor, canonical=True)
    assert read(path, dim)["pdf_quotes"] == [citation()]
    assert read(path, other)["text"] == "Keep"
    assert "pdf_quotes" not in read(path, other)
    assert "pdf_quotes" not in read(path, dim, "K2")
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT value FROM coding_values").fetchall() == [("80",)]
        assert conn.execute("SELECT COUNT(*) FROM workspace_undo WHERE stage='coding'").fetchone()[0] == 2
    monkeypatch.setattr(runtime_switches, "PDFCRAFT", False)
    assert "pdf_quotes" not in read(path, dim)
    assert read(path, dim)["text"] == NOTE
    save(path, dim)
    monkeypatch.setattr(runtime_switches, "PDFCRAFT", True)
    assert read(path, dim)["pdf_quotes"] == [citation()]
    save(path, dim, "📝已有", [])
    assert "pdf_quotes" not in read(path, dim)
    with closing(sqlite3.connect(path)) as conn:
        entry = conn.execute("SELECT MAX(id) FROM workspace_undo WHERE stage='coding'").fetchone()[0]
    workspace_undo.undo(path, context(), "coding", entry)
    assert read(path, dim)["pdf_quotes"] == [citation()]
    save(path, dim, "Plain note from an older client")
    assert "pdf_quotes" not in read(path, dim)


def test_replaced_source_allows_moved_old_quote_but_rejects_relabelling(library):
    path, dim, other = library
    save(path, dim, quotes=[citation()])
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE fulltexts SET sha256=? WHERE zotero_key='K1'", ("b" * 64,))
    moved = {**citation(), "offset": 6}
    save(path, dim, "++" + NOTE, [moved])
    assert read(path, dim)["pdf_quotes"] == [moved]
    with pytest.raises(ValueError):
        save(path, dim, "++" + NOTE, [{**moved, "sha256": "b" * 64}])
    with pytest.raises(ValueError):
        save(path, other, NOTE, [citation()])
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DELETE FROM fulltexts WHERE zotero_key='K1'")
    save(path, dim, NOTE, [citation()])
    assert read(path, dim)["pdf_quotes"] == [citation()]


def test_metadata_only_change_affects_guard_and_can_be_undone(library):
    path, dim, _ = library
    save(path, dim, quotes=[citation()])
    with closing(sqlite3.connect(path)) as conn:
        first = workspace_undo.evidence_snapshot(conn, "K1", guard=True)
        changed = citation()
        changed["pages"][0]["rects"][0][0] = 5
        save(path, dim, quotes=[changed])
        assert workspace_undo.evidence_snapshot(conn, "K1", guard=True) != first
        entry = conn.execute("SELECT MAX(id) FROM workspace_undo WHERE stage='coding'").fetchone()[0]
    workspace_undo.undo(path, context(), "coding", entry)
    assert read(path, dim)["pdf_quotes"] == [citation()]


def test_invalid_or_mismatched_input_rolls_back_the_whole_form(library):
    path, dim, other = library
    save(path, dim, quotes=[citation()])
    q = citation()
    for change in ({"key": "K2"}, {"sha256": "missing"}, {"offset": 3}, {"offset": True},
                   {"text": "73 人"}, {"text": "x" * 8001}, {"pages": []},
                   {"pages": q["pages"][::-1]}, {"pages": [{"page": 0, "rects": []}]},
                   {"pages": [{"page": 3, "rects": [[1, 2, 3, 4]] * 201}]},
                   {"pages": [{"page": 3, "rects": [[0, 1, 0, 4]]}]},
                   {"pages": [{"page": 3, "rects": [[0, 1, float("inf"), 4]]}]}):
        bad = {**q, **copy.deepcopy(change)}
        with pytest.raises(ValueError):
            coding_evidence.save_form(path, "K1", {other: "invalid"}, notes={dim: NOTE},
                                      evidence={dim: {"pdf_quotes": [bad]}}, trace_context=context())
        assert read(path, dim)["pdf_quotes"] == [q]
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM coding_values").fetchone()[0] == 0


def test_optional_field_preserves_old_payload_and_canonical_shape(library, monkeypatch):
    path, dim, _ = library
    legacy = CodingBatchIn(zotero_key="K1", evidence={dim: {}})
    assert legacy.model_dump()["evidence"][dim] == {"keep_image_ids": None, "upload_ids": []}
    assert _evidence_intents(legacy.evidence) == {dim: {"upload_ids": []}}
    with pytest.raises(ValueError):
        SubmissionEvidenceIn(zotero_key="K1", evidence={dim: {}}, values={dim: "80"})
    monkeypatch.setattr(runtime_switches, "PDFCRAFT", False)
    with pytest.raises(ValueError):
        save(path, dim, quotes=[citation()])
    assert not read(path, dim)["text"]
