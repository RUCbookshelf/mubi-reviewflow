# -*- coding: utf-8 -*-
"""Pin the routes retired by the unused-endpoint cleanup.

Each slice of the cleanup appends what it retired to ``REMOVED_ROUTES`` and the
sibling routes it must not have touched to ``NEIGHBOR_ROUTES``. The test builds
the real app once in a subprocess — the same seam as
``build/scripts/export_openapi.py``, so the data directory pinned for the test
session is never opened — and reads its route table.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "build" / "scripts" / "export_openapi.py"

_METHODS = {"get", "put", "post", "delete", "patch"}

#: "METHOD path" pairs the product no longer serves.
REMOVED_ROUTES = frozenset({
    # Analysis, PRISMA and living review
    "GET /api/analysis/effect-estimators",
    "GET /api/tasks/{task_id}/analysis/effects/versions",
    "POST /api/tasks/{task_id}/analysis/effects/hedges-g",
    "GET /api/tasks/{task_id}/analysis/effects/moderators",
    "PUT /api/tasks/{task_id}/analysis/effects/{result_id}/moderators",
    "GET /api/tasks/{task_id}/analysis/effects/designs",
    "GET /api/prisma/form",
    "POST /api/tasks/{task_id}/living-review/import-update",
    # Saved analysis runs, the stage 2 queue and the settled rule
    "GET /api/tasks/{task_id}/analysis/runs/{run_id}",
    "GET /api/tasks/{task_id}/analysis/runs/{run_id}/export",
    "GET /api/tasks/{task_id}/stage2/queue",
    "GET /api/tasks/{task_id}/collaboration/settled-rule",
    # Team repair
    "POST /api/tasks/{task_id}/collaboration/repair/force-remove",
    "POST /api/tasks/{task_id}/collaboration/repair/seal-conflict",
    # Team role grants
    "GET /api/tasks/{task_id}/collaboration/roles",
    "POST /api/tasks/{task_id}/collaboration/roles",
    # Team arbitration session (the page only serves screening-arbitrations)
    "GET /api/tasks/{task_id}/team-arbitration/session",
    "GET /api/tasks/{task_id}/team-arbitration/session/reveal",
    "POST /api/tasks/{task_id}/team-arbitration/session/item",
    "POST /api/tasks/{task_id}/team-arbitration/session/finish",
})

#: Sibling routes that must keep serving (guards against over-deletion).
NEIGHBOR_ROUTES = frozenset({
    "GET /api/tasks/{task_id}/analysis/effects",
    "POST /api/tasks/{task_id}/analysis/calculate",
    "PUT /api/tasks/{task_id}/analysis/effects/{result_id}/design",
    "GET /api/tasks/{task_id}/analysis/risk-of-bias",
    "GET /api/analysis/risk-of-bias/mappings",
    "GET /api/tasks/{task_id}/analysis/risk-of-bias/v2",
    "POST /api/prisma/generate",
    "GET /api/tasks/{task_id}/report-evidence",
    "GET /api/tasks/{task_id}/report-evidence/export",
    "GET /api/tasks/{task_id}/living-review/history",
    "GET /api/tasks/{task_id}/analysis/runs",
    "GET /api/tasks/{task_id}/analysis/runs/{run_id}/reproduction",
    "POST /api/tasks/{task_id}/stage2/decisions",
    "PUT /api/tasks/{task_id}/collaboration/settled-rule",
    "POST /api/tasks/{task_id}/collaboration/repair",
    "POST /api/tasks/{task_id}/collaboration/repair/source-reregister",
    "DELETE /api/tasks/{task_id}/collaboration/roles/{target_user_id}/{role}",
    "PUT /api/tasks/{task_id}/collaboration/business-role/{target_user_id}",
    "GET /api/tasks/{task_id}/team-arbitration/correction-inventory",
    "GET /api/tasks/{task_id}/screening-arbitrations/session",
    "POST /api/tasks/{task_id}/screening-arbitrations/session/item",
    "GET /api/tasks/{task_id}/screening-arbitrations/session/reveal",
    "POST /api/tasks/{task_id}/screening-arbitrations/session/finish",
})


def _flatten(schema: dict) -> set[str]:
    """schema['paths'] -> {"METHOD path"} set over the real HTTP methods."""
    result: set[str] = set()
    for path, item in (schema.get("paths") or {}).items():
        for method in item:
            if method in _METHODS:
                result.add(f"{method.upper()} {path}")
    return result


@pytest.fixture(scope="module")
def live_routes():
    """One real offline export of the app, as a {"METHOD path"} set."""
    with tempfile.TemporaryDirectory(prefix="removed-routes-pin-") as data:
        out = Path(data) / "openapi.json"
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), "--out", str(out)],
            capture_output=True, text=True, encoding="utf-8", timeout=600,
        )
        assert proc.returncode == 0, (
            f"export_openapi.py failed (exit {proc.returncode}):\n"
            f"{proc.stderr[-2000:]}")
        yield _flatten(json.loads(out.read_text(encoding="utf-8")))


def test_retired_routes_are_gone(live_routes):
    stale = sorted(REMOVED_ROUTES & live_routes)
    assert not stale, (
        "These routes were retired but are still in the route table:\n  "
        + "\n  ".join(stale))


def test_sibling_routes_still_served(live_routes):
    missing = sorted(NEIGHBOR_ROUTES - live_routes)
    assert not missing, (
        "Sibling routes that still serve must not be touched:\n  "
        + "\n  ".join(missing))


def test_the_lists_are_written_the_way_the_route_table_is(live_routes):
    """A list written in another shape would make the other two checks vacuous."""
    assert live_routes
    for entry in REMOVED_ROUTES | NEIGHBOR_ROUTES:
        assert len(entry.split(" ", 1)) == 2, entry
        assert entry.split(" ", 1)[0].lower() in _METHODS, entry
    assert not REMOVED_ROUTES & NEIGHBOR_ROUTES
