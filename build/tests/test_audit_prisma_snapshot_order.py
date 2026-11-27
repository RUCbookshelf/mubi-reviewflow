"""Ordering of existing append-only snapshot rows and SQLite backup copies."""
import sqlite3
from unittest.mock import patch

import pytest

from coscreen import review_prisma_snapshots as snapshots


def test_existing_snapshot_order_survives_backup_and_clock_rollback():
    source = sqlite3.connect(":memory:")
    source.row_factory = sqlite3.Row
    assert snapshots.latest_snapshot(source, "reviewer") is None
    source.execute("CREATE TABLE workflow_migrations(version INTEGER PRIMARY KEY, applied_at TEXT)")
    snapshots.apply_versions(source, [16])
    with patch.object(snapshots, "now", side_effect=["2026-11-28T00:00:00+00:00",
                                                       "2026-11-27T23:59:59+00:00"]):
        for sid, value in (("ps-ffff", 1), ("ps-0000", 2)):
            snapshots.insert_snapshot(source, snapshot_id=sid, context_version="v",
                mode="reviewer", review_status="current", created_by="owner",
                metrics={"cells": [{"cell_id": "x", "value": value,
                                     "origin": "reviewed_manual", "certain": True}]})
    source.commit()
    with pytest.raises(sqlite3.IntegrityError):
        source.execute("DELETE FROM prisma_metric_snapshots")
    source.rollback()
    copy = sqlite3.connect(":memory:")
    copy.row_factory = sqlite3.Row
    source.backup(copy)
    assert snapshots.latest_snapshot(copy, "reviewer")["snapshot_id"] == "ps-0000"
    assert snapshots.load_snapshot(copy, "ps-ffff")["cells"][0]["value"] == 1
    assert snapshots.latest_snapshot(copy, "team") is None
    source.close()
    copy.close()
