"""Pairwise coder agreement for every coder pair and every owner field.

Pure read-and-aggregate helper behind the coding review agreement read
endpoint. All the math stays in :mod:`coscreen.coding_agreement`; this module
only lists the coders that have records, walks every pair and every field,
and shapes each :func:`summarize_agreement` answer for the review desk.
"""

from __future__ import annotations

import itertools
from contextlib import closing
from pathlib import Path
from typing import Any

from coscreen import coding_consensus
from coscreen.coding_agreement import summarize_agreement

#: 数值字段的一致率容差本版本定为 0：完全相等才算一致；平均绝对差一并给出。
NUMERIC_ABSOLUTE_TOLERANCE = 0

#: summarize_agreement 认的四种字段类型；其余类型在端点里跳过。
SUPPORTED_FIELD_TYPES = ("categorical", "multiselect", "numeric", "text")


def _field_type(field: dict[str, Any]) -> str | None:
    """Owner-field definition → agreement field type, or None when unsupported.

    Same mapping as the single-pair agreement write route: a choice field is
    ``categorical`` or ``multiselect`` by its multi-select flag, anything else
    keeps its declared dtype.
    """
    dtype = field.get("dtype")
    if dtype == "choice":
        return "multiselect" if field.get("multi_select") else "categorical"
    if dtype in SUPPORTED_FIELD_TYPES:
        return dtype
    return None


def list_rater_ids(db: Any) -> list[str]:
    """Coders with at least one record in the shared store, deduped and sorted.

    A store that does not exist yet (nobody fetched coding for this task) or a
    store without the rater table simply has no coders; the caller answers
    with no pairs instead of failing the read.
    """
    file = Path(db)
    if not file.is_file():
        return []
    with closing(coding_consensus._connect_read(file)) as conn:
        if not coding_consensus._table_exists(conn, "coding_rater_records"):
            return []
        rows = conn.execute(
            "SELECT DISTINCT rater_id FROM coding_rater_records ORDER BY rater_id"
        ).fetchall()
    return [str(row["rater_id"]) for row in rows]


def _uncomparable_entry(field: dict[str, Any], field_type: str) -> dict[str, Any]:
    """Shape for a field whose stored values cannot be compared any more.

    The stored values no longer match the field's current definition (the
    owner changed the field after coders saved, or a stored record is corrupt),
    ``summarize_agreement`` refuses with ``ValueError``. The field stays listed
    with zero paired items and null statistics so one stale field cannot fail
    the whole answer.
    """
    entry: dict[str, Any] = {
        "field_key": str(field["id"]), "name": field["name"], "field_type": field_type,
        "n_paired": 0, "agreement_rate": None, "uncomparable": True,
    }
    if field_type == "categorical":
        entry["cohen_kappa"] = None
        entry["kappa_status"] = None
    elif field_type == "numeric":
        entry["mean_absolute_difference"] = None
    return entry


def _pair_field(db: Any, field: dict[str, Any], field_type: str,
                first: str, second: str) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """One pair on one field: shaped summary plus the per-coder missing items."""
    field_key = str(field["id"])
    try:
        records = coding_consensus.latest_rater_records_for_field(
            db, field_key=field_key, rater_ids=(first, second))
        result = summarize_agreement(
            records, (first, second), field_type,
            absolute_tolerance=(NUMERIC_ABSOLUTE_TOLERANCE
                                if field_type == "numeric" else None),
        )
    except ValueError:
        return _uncomparable_entry(field, field_type), {first: [], second: []}
    entry: dict[str, Any] = {
        "field_key": field_key, "name": field["name"], "field_type": field_type,
        "n_paired": result["n_paired"], "agreement_rate": result["agreement_rate"],
    }
    if field_type == "categorical":
        entry["cohen_kappa"] = result["cohen_kappa"]
        entry["kappa_status"] = result["kappa_status"]
    elif field_type == "numeric":
        entry["mean_absolute_difference"] = result["mean_absolute_difference"]
    missing = result.get("missing_by_rater") or {}
    return entry, {first: list(missing.get(first, ())), second: list(missing.get(second, ()))}


def build_pairs(db: Any, fields: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Every coder pair with per-field agreement and the items each one missed.

    Coders are the accounts with records in the shared store, sorted; every
    two-combination forms one pair (3 coders → 3 pairs, 4 → 6). Fields come
    from the owner's scheme; unsupported types are skipped. Fewer than two
    coders means no pairs at all.
    """
    rater_ids = list_rater_ids(db)
    if len(rater_ids) < 2:
        return []
    typed_fields = [(field, _field_type(field)) for field in (fields or [])]
    typed_fields = [(field, field_type) for field, field_type in typed_fields
                    if field_type is not None]
    pairs: list[dict[str, Any]] = []
    for first, second in itertools.combinations(rater_ids, 2):
        missing: dict[str, set[str]] = {first: set(), second: set()}
        entries: list[dict[str, Any]] = []
        for field, field_type in typed_fields:
            entry, field_missing = _pair_field(db, field, field_type, first, second)
            entries.append(entry)
            for rater in (first, second):
                missing[rater].update(field_missing.get(rater, ()))
        pairs.append({
            "rater_ids": [first, second],
            "fields": entries,
            "missing_by_rater": {rater: sorted(items) for rater, items in missing.items()},
        })
    return pairs
