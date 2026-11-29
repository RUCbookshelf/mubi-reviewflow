"""Legacy flat-store registration preserves its per-database migration state."""
from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest

from coscreen import tasks


def _create_flat_library(path):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE audit_records (value TEXT NOT NULL)")
        conn.execute("INSERT INTO audit_records VALUES (?)", ("synthetic literature",))


def _registered_by_filename(root):
    state = json.loads(tasks.migration_state_path(root).read_text(encoding="utf-8"))
    return {entry["db"]: entry for entry in state["items"]}


@pytest.mark.parametrize("move", [False, True])
def test_migration_retains_earlier_success_and_keeps_new_failure_pending(tmp_path, move):
    first = tmp_path / "Alpha_owner.db"
    _create_flat_library(first)
    initial = tasks.apply_migration(tasks.migrate_scan(tmp_path), tmp_path)
    assert [item["ok"] for item in initial["results"]] == [True]
    original_entry = _registered_by_filename(tmp_path)[first.name]
    original_task = tasks.find_task(original_entry["task_id"], tmp_path)
    assert original_task is not None
    original_task_json = (original_task.dir / "task.json").read_bytes()
    original_store = first.read_bytes()

    second = tmp_path / "Beta_owner.db"
    unresolved = tmp_path / "Ambiguous_shared_owner.db"
    _create_flat_library(second)
    _create_flat_library(unresolved)
    next_plan = tasks.migrate_scan(tmp_path)
    assert {item.db_path.name for item in next_plan.items} == {second.name, unresolved.name}
    applied = tasks.apply_migration(next_plan, tmp_path, move=move)
    results = {item["db"]: item for item in applied["results"]}
    assert {name: result["ok"] for name, result in results.items()} == {
        second.name: True, unresolved.name: False,
    }

    assert _registered_by_filename(tmp_path) == {
        first.name: original_entry, second.name: results[second.name],
    }
    assert [item.db_path for item in tasks.migrate_scan(tmp_path).items] == [unresolved]
    assert (original_task.dir / "task.json").read_bytes() == original_task_json
    assert first.read_bytes() == original_store
    assert {task.display_name for task in tasks.list_tasks(tmp_path)} == {"Alpha", "Beta"}
    if move:
        beta = tasks.find_task(results[second.name]["task_id"], tmp_path)
        assert (beta.dir / "owner.db").is_file()
        assert applied["backup"].is_file()


def test_migration_failed_retry_retains_prior_registration(tmp_path):
    existing = tmp_path / "Project_owner.db"
    _create_flat_library(existing)
    scan = tasks.migrate_scan(tmp_path)
    applied = tasks.apply_migration(scan, tmp_path)
    original = applied["results"][0]
    assert original["ok"] is True

    scan.items[0].needs_review = True
    retry = tasks.apply_migration(scan, tmp_path)

    assert retry["results"][0]["ok"] is False
    assert _registered_by_filename(tmp_path) == {existing.name: original}
    assert tasks.migrate_scan(tmp_path).items == []

    scan.items[0].needs_review = False
    repeated = tasks.apply_migration(scan, tmp_path)["results"][0]
    assert repeated["task_id"] == original["task_id"]
    state = json.loads(tasks.migration_state_path(tmp_path).read_text(encoding="utf-8"))
    assert state["items"] == [repeated]
    assert [task.task_id for task in tasks.list_tasks(tmp_path)] == [original["task_id"]]


def test_parallel_disjoint_registrations_merge_state(tmp_path, monkeypatch):
    first = tmp_path / "First_owner.db"
    second = tmp_path / "Second_owner.db"
    for db in (first, second):
        _create_flat_library(db)
    items = {item.db_path: item for item in tasks.migrate_scan(tmp_path).items}
    first_plan = tasks.MigrationPlan([items[first]], tmp_path)
    second_plan = tasks.MigrationPlan([items[second]], tmp_path)
    first_has_read = Event()
    second_has_read = Event()
    release_first = Event()
    write_state = tasks._write_state

    def pause_first(data_dir, state):
        filenames = {entry["db"] for entry in state["items"]}
        if filenames == {first.name}:
            first_has_read.set()
            assert release_first.wait(timeout=8)
        if second.name in filenames:
            second_has_read.set()
        return write_state(data_dir, state)

    monkeypatch.setattr(tasks, "_write_state", pause_first)
    with ThreadPoolExecutor(max_workers=2) as worker:
        first_run = worker.submit(tasks.apply_migration, first_plan, tmp_path)
        try:
            assert first_has_read.wait(timeout=6)
            second_run = worker.submit(tasks.apply_migration, second_plan, tmp_path)
            second_has_read.wait(timeout=1)
        finally:
            release_first.set()
        assert first_run.result(timeout=8)["results"][0]["ok"]
        assert second_run.result(timeout=8)["results"][0]["ok"]

    assert set(_registered_by_filename(tmp_path)) == {first.name, second.name}
