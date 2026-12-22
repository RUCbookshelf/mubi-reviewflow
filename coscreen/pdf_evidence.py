"""Optional PDF anchors for plain-text, actor-private coding notes.

The article, actor, task and field come from the caller's authorized note,
never from a cross-library lookup. Offsets count Unicode code points in the
plain note. A changed passage cannot be reattached by searching for its text.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3

from coscreen import review_workflow, runtime_switches


def enabled() -> bool:
    return runtime_switches.PDFCRAFT


def prepare(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS workflow_pdf_quotes("
        "note_id INTEGER PRIMARY KEY REFERENCES coding_notes(id) ON DELETE CASCADE,"
        "quotes_json TEXT NOT NULL)")


def _valid_rect(rect) -> bool:
    return (isinstance(rect, list) and len(rect) == 4
            and all(type(v) in (int, float) and 0 <= v <= 1_000_000
                    and math.isfinite(v) for v in rect)
            and rect[0] < rect[2] and rect[1] < rect[3])


def validate(quotes: list, key: str, note: str) -> None:
    """Reject the whole edit on malformed, overlapping or detached snapshots."""
    if not isinstance(quotes, list) or len(quotes) > 500:
        raise ValueError("Use at most 500 PDF quotations per note.")
    end = 0
    for q in quotes:
        if (not isinstance(q, dict) or set(q) != {"key", "sha256", "text", "pages", "offset"}
                or q["key"] != key or type(q["offset"]) is not int or q["offset"] < end
                or not isinstance(q["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", q["sha256"])
                or not isinstance(q["text"], str) or not q["text"].strip() or len(q["text"]) > 8000
                or not isinstance(q["pages"], list) or not 1 <= len(q["pages"]) <= 200):
            raise ValueError("Check the article, selected text and PDF source.")
        page = count = 0
        for part in q["pages"]:
            if (not isinstance(part, dict) or set(part) != {"page", "rects"}
                    or type(part["page"]) is not int or not page < part["page"] <= 100000
                    or not isinstance(part["rects"], list) or not part["rects"]
                    or count + len(part["rects"]) > 200
                    or not all(_valid_rect(r) for r in part["rects"])):
                raise ValueError("Check the PDF page and selection coordinates.")
            count += len(part["rects"])
            page = part["page"]
        pages = ", ".join(str(part["page"]) for part in q["pages"])
        passage = f'[PDF {pages}] {q["text"]}'
        if not note.startswith(passage, q["offset"]):
            raise ValueError("The quotation does not match the selected note.")
        end = q["offset"] + len(passage)


def verify_source(conn: sqlite3.Connection, key: str, quotes: list, previous: list) -> None:
    """Only new locations need a matching current PDF in the authorized library.

    An edit before an existing passage moves its offset without changing its
    source. Never upgrade that source by merely relabelling the same passage.
    """
    remaining = list(previous)
    added = []
    for q in quotes:
        original = next((old for old in remaining if old["sha256"] == q["sha256"]
                         and old["text"] == q["text"] and old["pages"] == q["pages"]), None)
        if original is None:
            added.append(q)
        else:
            remaining.remove(original)
    if not added:
        return
    source = conn.execute(
        "SELECT sha256,n_pages FROM fulltexts WHERE zotero_key=?", (key,)).fetchone()
    for q in added:
        if (not source or source[0] != q["sha256"] or q["pages"][-1]["page"] > source[1]
                or any(old["sha256"] != q["sha256"] and old["text"] == q["text"]
                       and old["pages"] == q["pages"] for old in remaining)):
            raise ValueError("The PDF source has changed. Check the quotation and try again.")


def attached(quotes: list, key: str, note: str) -> list:
    """A legacy text-only edit can detach a quotation without affecting others."""
    result = []
    for quote in quotes:
        try:
            validate([quote], key, note)
        except ValueError:
            continue
        result.append(quote)
    return result


def read(conn: sqlite3.Connection, key: str) -> dict[int, list]:
    """No creation on reads. Old tasks have neither the table nor any anchors."""
    if not review_workflow.has_table(conn, "workflow_pdf_quotes"):
        return {}
    result = {}
    for nid, body, note in conn.execute(
            "SELECT n.id,q.quotes_json,n.text FROM coding_notes n "
            "JOIN workflow_pdf_quotes q ON q.note_id=n.id WHERE n.zotero_key=?", (key,)):
        try:
            quotes = json.loads(body)
            validate(quotes, key, note or "")
        except (TypeError, ValueError, RecursionError):
            # Imported or stale metadata never blocks access to the original note.
            continue
        if quotes:
            result[nid] = quotes
    return result


def replace(conn: sqlite3.Connection, note_id: int, quotes: list) -> None:
    """Caller owns the transaction, including form validation and the undo journal."""
    if quotes:
        conn.execute(
            "INSERT INTO workflow_pdf_quotes(note_id,quotes_json) VALUES(?,?) "
            "ON CONFLICT(note_id) DO UPDATE SET quotes_json=excluded.quotes_json",
            (note_id, json.dumps(quotes, ensure_ascii=False, allow_nan=False, separators=(",", ":"))))
    else:
        conn.execute("DELETE FROM workflow_pdf_quotes WHERE note_id=?", (note_id,))
