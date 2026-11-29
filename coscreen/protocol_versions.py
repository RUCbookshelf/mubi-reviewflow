"""Versioned protocol snapshots and conservative clause identity reconciliation.

The caller holds the task JSON lock while committing the returned state.  This
module performs no I/O.  Historic, unversioned protocols receive a stable
derived baseline on first save, preserving their exact original fields.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import hashlib
import json
from uuid import NAMESPACE_URL, uuid4, uuid5

KINDS = ("inclusion", "exclusion")


def _legacy_id(task_id, kind, index, text):
    return str(uuid5(NAMESPACE_URL, f"reviewflow:{task_id}:{kind}:{index}:{text}"))


def baseline(task_id, protocol):
    if not isinstance(protocol, dict) or not protocol:
        return None
    result = deepcopy(protocol)
    if result.get("version_id"):
        groups = result.get("criteria_clauses")
        if (not isinstance(groups, dict) or any(not isinstance(groups.get(k), list) for k in KINDS)
                or any(not isinstance(c, dict) or not isinstance(c.get("id"), str)
                       or not c["id"] or not isinstance(c.get("text"), str)
                       for k in KINDS for c in groups.get(k, []))
                or len({c["id"] for k in KINDS for c in groups[k]}) != sum(len(groups[k]) for k in KINDS)
                or any([c["text"] for c in groups[k]] != result.get(k + "_criteria", []) for k in KINDS)):
            raise ValueError("Current protocol identities are invalid.")
        return result
    fingerprint = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    result["version_id"] = str(uuid5(NAMESPACE_URL, f"reviewflow:{task_id}:legacy-protocol:{fingerprint}"))
    result["criteria_clauses"] = {
        kind: [{"id": _legacy_id(task_id, kind, i, text), "text": text}
               for i, text in enumerate(result.get(kind + "_criteria", []) if isinstance(result.get(kind + "_criteria"), list) else [])
               if isinstance(text, str) and text.strip()]
        for kind in KINDS
    }
    return result


def reconcile(task_id, previous, payload, supplied_ids=None):
    """Return a new snapshot and impact, without changing the supplied values.

    Old clients provide only strings: unchanged text retains identity when its
    count is unchanged (duplicate occurrences are matched in order). Changed
    duplicate counts receive new IDs because the identity is ambiguous. A client
    may retain a clause through an edit by sending its ID at the same position.
    """
    old = baseline(task_id, previous)
    old_groups = old.get("criteria_clauses", {}) if old else {}
    supplied_ids = supplied_ids or {}
    if set(supplied_ids) - set(KINDS):
        raise ValueError("Unknown criteria group.")
    result = deepcopy(payload)
    groups = {}
    deleted, changed, added, duplicates = [], [], [], []
    for kind in KINDS:
        texts = result.get(kind + "_criteria", [])
        prior = old_groups.get(kind, [])
        by_id = {entry["id"]: entry for entry in prior}
        old_counts = Counter(x["text"] for x in prior)
        counts = Counter(texts)
        ids = supplied_ids.get(kind)
        if ids is not None and len(ids) != len(texts):
            raise ValueError("Clause IDs must align with criteria text.")
        used = set()
        groups[kind] = []
        for index, text in enumerate(texts):
            explicit = ids[index] if ids is not None else None
            if explicit:
                if explicit not in by_id or explicit in used:
                    raise ValueError("Unknown or repeated clause ID.")
                clause_id = explicit
            else:
                matches = [x for x in prior if x["text"] == text and x["id"] not in used]
                clause_id = matches[0]["id"] if matches and old_counts[text] == counts[text] else str(uuid4())
            used.add(clause_id)
            entry = {"id": clause_id, "text": text}
            groups[kind].append(entry)
            if clause_id not in by_id:
                added.append({"kind": kind, **entry})
            elif by_id[clause_id]["text"] != text:
                changed.append({"kind": kind, "id": clause_id,
                                "before": by_id[clause_id]["text"], "after": text})
        deleted.extend({"kind": kind, **entry} for entry in prior if entry["id"] not in used)
        duplicates.extend({"kind": kind, "text": text, "before_count": old_counts[text],
                           "after_count": counts[text]}
                          for text in sorted(set(old_counts) | set(counts))
                          if old_counts[text] > 1 or counts[text] > 1)
    result["version_id"] = str(uuid4())
    result["criteria_clauses"] = groups
    return result, {"base_version_id": old["version_id"] if old else None,
                    "added": added, "deleted": deleted, "changed": changed,
                    "duplicate_text": duplicates,
                    "affected_decisions": None,
                    "affected_decisions_status": "unavailable_no_structured_links"}


def prepare_save(task_id, raw, payload, supplied_ids=None, expected_version=None):
    previous = baseline(task_id, raw.get("protocol"))
    # None preserves the legacy unconditional write; an empty string explicitly
    # asserts that the preview observed no existing protocol version.
    if expected_version is not None and (previous or {}).get("version_id") != (expected_version or None):
        raise ValueError("Protocol version changed. Reload and preview again.")
    history = raw.get("protocol_history", [])
    if not isinstance(history, list) or any(not isinstance(x, dict) or not x.get("version_id") for x in history):
        raise ValueError("Protocol history is invalid; no changes were saved.")
    history = deepcopy(history)
    matches = [x for x in history if previous and x["version_id"] == previous["version_id"]]
    if len(matches) > 1 or (matches and matches[0] != previous):
        raise ValueError("Current protocol does not match its immutable history.")
    if previous and not matches:
        history.append(previous)
    current, impact = reconcile(task_id, previous, payload, supplied_ids)
    history.append(deepcopy(current))
    return current, history, impact
