"""Planning helpers behind the review console's snapshot fetch.

The reconciler's "fetch latest coding" action copies every coder's
currently saved values into the shared consensus store. The route in
``custom_backend.coding_consensus_api`` opens the team write windows and
appends the records; everything decided before and around those windows
lives here, pure and read-only:

- which participants are fetched (effective business role coder) and
  which are reported as skipped members (role conflict or unconfigured);
- the coder dimension -> owner field conversion. The ready-made mapping
  speaks the owner fields' stable IDs (random codes), while consensus
  records and the review console speak the owner library's numeric IDs,
  so every mapped value and mapping issue is translated first;
- per-coder planning with failure isolation: one unreadable member
  library only skips that member, never the whole fetch;
- splitting the item keys into consecutive write-window batches.

Nothing here writes: the same inputs always produce the same plan.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field

#: One team write window carries at most this many items.
SNAPSHOT_WINDOW_ITEMS = 100

#: ``skipped_members`` reasons: a participant the fetch deliberately left out.
ROLE_CONFLICT = "role_conflict"
ROLE_UNCONFIGURED = "role_unconfigured"

#: ``skipped_members`` reason: the member's own library could not be read.
LIBRARY_UNAVAILABLE = "library_unavailable"


class ReviewSnapshotIn(BaseModel):
    """Request body of ``POST /api/tasks/{task_id}/coding/review/snapshot``.

    ``item_keys`` omitted means the whole current coding queue. When given,
    one to one hundred entries are accepted; an empty entry is a malformed
    request answered by the route (400), the length bounds are answered by
    validation (422).
    """

    model_config = ConfigDict(extra="forbid")

    item_keys: list[str] | None = Field(default=None, min_length=1, max_length=100)


def select_coder_ids(
    participant_ids: Sequence[int],
    resolve_role: Callable[..., dict],
    *,
    store: str | Path,
    task_id: str,
) -> tuple[list[str], list[dict[str, str]]]:
    """Pick the participants whose effective business role is coder.

    Returns ``(coder_ids, skipped_members)``. A conflicting role is never
    fetched and reported as ``role_conflict``; an unconfigured role is
    reported as ``role_unconfigured``. A configured role that is neither
    coder nor conflicting (the reconciler) is not snapshot business and is
    not reported. Role lookup failures follow the collaboration module's
    own contract and are not folded into skips here.
    """
    coders: list[str] = []
    skipped: list[dict[str, str]] = []
    for user_id in participant_ids:
        rater_id = str(int(user_id))
        resolved = resolve_role(store, user_id=int(user_id), task_id=task_id)
        if resolved.get("conflict"):
            skipped.append({"rater_id": rater_id, "reason": ROLE_CONFLICT})
        elif resolved.get("role") == "coder":
            coders.append(rater_id)
        elif resolved.get("role") is None:
            skipped.append({"rater_id": rater_id, "reason": ROLE_UNCONFIGURED})
    return coders, skipped


def stable_to_numeric_fields(owner_store: str | Path | None) -> dict[str, str]:
    """Map the owner fields' stable IDs to the owner library's numeric IDs.

    The mapping and its issue list speak stable field IDs; consensus
    records and every review-console read speak numeric IDs. Entries
    without a stable ID (never seeded dimensions are already numeric)
    simply stay numeric and pass through unchanged.
    """
    from coscreen.coding_evidence import field_rows

    if not owner_store:
        return {}
    table: dict[str, str] = {}
    for row in field_rows(owner_store):
        field_id = row.get("field_id")
        if field_id:
            table[str(field_id)] = str(row["id"])
    return table


def _translate_rater_mapping(
    dimension_mapping: dict[int, str] | None,
    mapping_issues: list[dict[str, Any]] | None,
    table: dict[str, str],
) -> tuple[dict[int, str], list[dict[str, Any]]]:
    """Translate one coder's mapping and issues into numeric field IDs.

    An entry whose stable ID has no numeric counterpart keeps its original
    value: it then matches no owner field and plans as an unmapped cell
    instead of silently pointing at a wrong field.
    """
    translated: dict[int, str] = {
        int(dimension_id): table.get(str(field_key), str(field_key))
        for dimension_id, field_key in (dimension_mapping or {}).items()
    }
    issues = [
        {
            "field_id": table.get(str(issue["field_id"]), str(issue["field_id"])),
            "reason": issue["reason"],
        }
        for issue in (mapping_issues or [])
    ]
    return translated, issues


def plan_snapshot(
    *,
    item_keys: Sequence[str],
    coder_ids: Sequence[str],
    coder_stores: dict[str, str | None],
    owner_store: str | Path | None,
    owner_fields: Sequence[dict[str, Any]],
    consensus_store: str | Path,
) -> dict[str, Any]:
    """Plan the copy for every coder independently, then merge the results.

    Returns ``{"coders", "rows", "skipped", "cleared", "skipped_members"}``.
    ``coders`` lists the IDs whose plan succeeded; their rows, skipped
    cells and cleared cells are merged across coders and sorted by
    ``(rater_id, item_key, field_key)``. A coder whose own library does
    not exist never opened the task: nothing is read, nothing is created
    and he is listed nowhere. Any other failure while planning one coder
    (unreadable or corrupt library, mapping trouble) skips exactly that
    coder as ``library_unavailable`` and keeps the others' results.
    """
    from coscreen import coding_consensus, coding_evidence

    table = stable_to_numeric_fields(owner_store)
    taken: list[str] = []
    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    cleared: list[dict[str, Any]] = []
    skipped_members: list[dict[str, str]] = []
    for rater_id in coder_ids:
        store = coder_stores.get(rater_id)
        if not store or not Path(store).is_file():
            # Never opened this task: no values to copy. Do not read the
            # path, do not create the file, list the coder nowhere.
            continue
        try:
            dimension_mapping, mapping_issues, _required = coding_evidence.mapping(
                store, owner_store)
            dimension_mapping, mapping_issues = _translate_rater_mapping(
                dimension_mapping, mapping_issues, table)
            plan = coding_consensus.plan_personal_coding_snapshot(
                item_keys,
                [{
                    "rater_id": rater_id, "store": store,
                    "dimension_mapping": dimension_mapping,
                    "mapping_issues": mapping_issues,
                }],
                owner_fields,
                consensus_store=consensus_store,
            )
        except Exception:  # noqa: BLE001 — one broken member library only skips its coder
            skipped_members.append({"rater_id": rater_id, "reason": LIBRARY_UNAVAILABLE})
            continue
        taken.append(rater_id)
        rows.extend(plan["rows"])
        skipped.extend(plan["skipped"])
        cleared.extend(plan["cleared"])
    order = lambda row: (row["rater_id"], row["item_key"], row["field_key"])  # noqa: E731
    rows.sort(key=order)
    skipped.sort(key=lambda row: order(row) + (row["reason"],))
    cleared.sort(key=order)
    return {
        "coders": taken, "rows": rows, "skipped": skipped,
        "cleared": cleared, "skipped_members": skipped_members,
    }


def split_windows(
    item_keys: Sequence[str], size: int = SNAPSHOT_WINDOW_ITEMS,
) -> list[list[str]]:
    """Split the keys into consecutive batches of at most ``size`` keys.

    The original order is kept: each batch is one team write window and
    the union of the batches is exactly the input, without overlaps.
    """
    keys = list(item_keys)
    return [keys[start:start + size] for start in range(0, len(keys), size)]
