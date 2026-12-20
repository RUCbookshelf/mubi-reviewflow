# -*- coding: utf-8 -*-
"""Undo stays four-way consistent when the post-commit bookkeeping write fails.

``task.json`` is rewritten through a temp file + ``os.replace``.  On Windows
that replace raises ``PermissionError`` (WinError 5 / 32) whenever any other
handle has the destination open — a concurrent reader in the same process
(``/progress``, the task list) is enough, and the reader's share mode does
not help.  The write entry points touch ``last_used_at`` only **after** the
business write is committed, so:

* a replace that only briefly fails is retried a bounded number of times;
* a bookkeeping write that keeps failing is logged and skipped — the
  committed undo must still be answered with its receipt;
* a business undo that fails leaves no partial state;
* replaying the same undo request never undoes the next entry.

Everything goes through the real app routes (TestClient over a synthetic
solo task: create → import → decide → undo).  Only ``os.replace`` (targeted
injection) and the real file handle (a child process holding ``task.json``
open) are controlled.  "Four-way" means: persisted decision, undo journal,
HTTP receipt, and the ``/progress`` counts the page displays.

Product imports are deferred to ``setUpClass`` (loadable under ``python -I -B``).
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

_REAL_REPLACE = os.replace
_REGISTRY = "task.json"
_KEYS = ("UNDOBK1", "UNDOBK2", "UNDOBK3")
_WINDOWS = os.name == "nt"
_STALE = "2000-01-01T00:00:00"


def _locked(src, dst, winerror=5):
    """The exception shape ``os.replace`` produces for a locked destination."""
    return PermissionError(errno.EACCES, "Access is denied", os.fspath(src), winerror, os.fspath(dst))


class _ReplaceFault:
    """Stand-in for ``os.replace`` that fails the task.json destination on demand.

    ``failures`` is the number of failures before the real replace runs;
    ``None`` means it never succeeds.  ``error(src, dst)`` builds the exception.
    Other destinations are always delegated unchanged.
    """

    def __init__(self, failures, error=_locked):
        self.remaining = failures
        self.never = failures is None
        self.error = error
        self.attempts = 0

    def __call__(self, src, dst, *args, **kwargs):
        if os.path.basename(os.fspath(dst)) != _REGISTRY:
            return _REAL_REPLACE(src, dst, *args, **kwargs)
        self.attempts += 1
        if self.never:
            raise self.error(src, dst)
        if self.remaining > 0:
            self.remaining -= 1
            raise self.error(src, dst)
        return _REAL_REPLACE(src, dst, *args, **kwargs)


def _no_space(src, dst):
    return OSError(errno.ENOSPC, "No space left on device", os.fspath(src), os.fspath(dst))


_HOLDER = (
    "import sys, time\n"
    "handle = open(sys.argv[1], 'r', encoding='utf-8')\n"
    "print('held', flush=True)\n"
    "if sys.argv[2] == 'forever':\n"
    "    sys.stdin.readline()\n"
    "else:\n"
    "    time.sleep(float(sys.argv[2]))\n"
    "handle.close()\n"
)


def _hold_registry(path: Path, seconds):
    """Another process holds task.json open for reading; returns once it is open."""
    holder = subprocess.Popen([sys.executable, "-I", "-c", _HOLDER, str(path), str(seconds)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    if holder.stdout.readline().strip() != "held":
        holder.kill()
        raise AssertionError("registry holder did not start")
    return holder


class UndoBookkeepingConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from custom_backend import auth as auth_mod
        from custom_backend import main as main_mod
        from coscreen import tasks as tasks_mod

        # The generic handler's 500 body is what the browser sees; keep it.
        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.main_mod, cls.tasks = main_mod, tasks_mod
        user = auth_mod.create_user("undobook", "Undo-Bookkeeping-2026")
        cls.username = user["username"]
        cls.auth = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        task_id = self.client.post("/api/tasks", headers=self.auth,
                                   json={"name": "undo-bookkeeping-" + uuid.uuid4().hex[:8]}).json()["task_id"]
        self.base = f"/api/tasks/{task_id}"
        rows = []
        for index, key in enumerate(_KEYS):
            rows += ["TY  - JOUR", f"ID  - {key}", f"TI  - Undo bookkeeping probe {index}",
                     "AU  - Author, U", "PY  - 2024", f"DO  - 10.5555/undo.bookkeeping.{index}", "ER  - ", ""]
        imported = self.client.post(self.base + "/import", headers=self.auth,
                                    files={"file": ("probe.ris", "\n".join(rows), "text/plain")})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.keys = [row["zotero_key"] for row in
                     self.client.get(self.base + "/articles", headers=self.auth).json()["articles"]]
        self.assertEqual(sorted(self.keys), sorted(_KEYS), self.keys)
        self.registry = self.tasks.find_task(task_id, self.main_mod.DATA_DIR).dir / _REGISTRY
        self.library = self.registry.parent / f"{self.tasks.slugify_screener(self.username)}.db"

    # -- helpers ---------------------------------------------------------
    def _save(self, key):
        saved = self.client.post(self.base + "/decisions", headers=self.auth,
                                 json={"zotero_key": key, "decision": "include", "reason": "", "notes": "", "tags": None})
        self.assertEqual(saved.status_code, 200, saved.text)
        status = self.client.get(self.base + "/undo/screen", headers=self.auth).json()
        latest = status["latest"]
        self.assertEqual(latest["zotero_key"], key, status)
        self.assertTrue(status["undo_available"], status)
        return latest["entry_id"]

    def _age_last_used(self):
        """Push last_used_at back so the post-commit touch really rewrites task.json."""
        raw = json.loads(self.registry.read_text(encoding="utf-8"))
        raw["last_used_at"] = _STALE
        self.tasks._atomic_write_json(self.registry, raw)

    def _last_used(self):
        return json.loads(self.registry.read_text(encoding="utf-8"))["last_used_at"]

    def _undo(self, entry_id):
        return self.client.post(self.base + "/undo/screen", headers=self.auth, json={"entry_id": entry_id})

    def _snapshot(self):
        """Persisted decision + undo journal + the counts the page displays."""
        with closing(sqlite3.connect(self.library)) as conn:
            decisions = {row[0]: row[1] for row in conn.execute("SELECT zotero_key, decision FROM decisions")}
            journal = [tuple(row) for row in conn.execute(
                "SELECT id, zotero_key, undone, superseded FROM workspace_undo ORDER BY id")]
        return {"decisions": decisions, "journal": journal,
                "counts": self.client.get(self.base + "/progress", headers=self.auth).json()["stage1"]}

    def _assert_registry_clean(self):
        self.assertEqual(list(self.registry.parent.glob(_REGISTRY + ".tmp-*")), [],
                         "a failed replace must not leave its temporary file behind")

    def _assert_consistent_undo(self, undone, entry_id, key, counts_before_save, other=None):
        """``other`` = (entry_id, key) of an earlier save that must stay pending."""
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertTrue(undone.json()["undone"], undone.text)
        state = self._snapshot()
        pending = [] if other is None else [(other[0], other[1], 0, 0)]
        self.assertEqual(state["decisions"], {} if other is None else {other[1]: "include"}, state)
        self.assertEqual(state["journal"], pending + [(entry_id, key, 1, 0)], state)
        self.assertEqual(state["counts"], counts_before_save, state)
        latest = undone.json()["latest"]
        self.assertEqual(None if latest is None else latest["entry_id"], None if other is None else other[0])
        self._assert_registry_clean()
        return state

    # -- 1. briefly locked registry: retried, receipt returned -------------
    @unittest.skipUnless(_WINDOWS, "the retry branch is Windows-only")
    def test_briefly_locked_registry_is_retried_and_undo_is_answered(self):
        other = (self._save(self.keys[1]), self.keys[1])
        counts = self._snapshot()["counts"]
        entry = self._save(self.keys[0])
        self._age_last_used()
        fault = _ReplaceFault(failures=2)
        with mock.patch("os.replace", fault):
            undone = self._undo(entry)
        self.assertEqual(fault.attempts, 3, "two transient failures, then the real replace")
        self._assert_consistent_undo(undone, entry, self.keys[0], counts, other)
        self.assertNotEqual(self._last_used(), _STALE, "the retried touch did write")

    @unittest.skipUnless(_WINDOWS, "replacing over an open handle only fails on Windows")
    def test_registry_held_briefly_by_another_process_is_retried(self):
        other = (self._save(self.keys[1]), self.keys[1])
        counts = self._snapshot()["counts"]
        entry = self._save(self.keys[0])
        self._age_last_used()
        holder = _hold_registry(self.registry, 0.25)
        try:
            undone = self._undo(entry)
        finally:
            holder.wait(timeout=10)
        self._assert_consistent_undo(undone, entry, self.keys[0], counts, other)
        self.assertNotEqual(self._last_used(), _STALE, "the retried touch did write")

    # -- 2. persistent failure: committed undo keeps its receipt -----------
    @unittest.skipUnless(_WINDOWS, "the retry branch is Windows-only")
    def test_persistent_registry_lock_does_not_turn_committed_undo_into_500(self):
        other = (self._save(self.keys[1]), self.keys[1])
        counts = self._snapshot()["counts"]
        entry = self._save(self.keys[0])
        self._age_last_used()
        fault = _ReplaceFault(failures=None)
        with mock.patch("os.replace", fault), \
                self.assertLogs("coscreen.tasks", level="WARNING") as logs:
            undone = self._undo(entry)
        self.assertIn("Unable to touch task", "\n".join(logs.output))
        self.assertEqual(fault.attempts, 7, "bounded number of attempts")
        self._assert_consistent_undo(undone, entry, self.keys[0], counts, other)
        self.assertEqual(self._last_used(), _STALE, "the skipped touch must not be applied later")

    @unittest.skipUnless(_WINDOWS, "replacing over an open handle only fails on Windows")
    def test_registry_held_by_another_process_keeps_committed_undo_consistent(self):
        other = (self._save(self.keys[1]), self.keys[1])
        counts = self._snapshot()["counts"]
        entry = self._save(self.keys[0])
        self._age_last_used()
        holder = _hold_registry(self.registry, "forever")
        try:
            started = time.monotonic()
            undone = self._undo(entry)
            elapsed = time.monotonic() - started
        finally:
            holder.communicate("go\n", timeout=10)
        self.assertLess(elapsed, 2.0, "waiting for the handle is bounded")
        self._assert_consistent_undo(undone, entry, self.keys[0], counts, other)
        self.assertEqual(self._last_used(), _STALE, "the skipped touch must not be applied later")

    def test_touch_reports_a_failed_write_instead_of_raising(self):
        entry = self._save(self.keys[0])
        self._age_last_used()
        task_id = self.base.rsplit("/", 1)[1]
        with mock.patch("os.replace", _ReplaceFault(failures=None)), \
                self.assertLogs("coscreen.tasks", level="WARNING"):
            written = self.tasks.touch_task(task_id, self.main_mod.DATA_DIR)
        self.assertIs(written, False)
        self.assertEqual(self._snapshot()["journal"], [(entry, self.keys[0], 0, 0)])
        self._assert_registry_clean()

    # -- retry scope: only lock/sharing violations, only on Windows, bounded
    def test_other_replace_errors_are_raised_immediately(self):
        self._age_last_used()
        raw = json.loads(self.registry.read_text(encoding="utf-8"))
        fault = _ReplaceFault(failures=None, error=_no_space)
        path = self.registry
        with mock.patch("os.replace", fault), self.assertRaises(OSError) as raised:
            self.tasks._atomic_write_json(path, raw)
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertEqual(fault.attempts, 1, "not a recoverable lock: no retry")
        self._assert_registry_clean()

    @unittest.skipIf(_WINDOWS, "the retry branch is Windows-only")
    def test_windows_denial_is_not_retried_off_windows(self):
        raw = json.loads(self.registry.read_text(encoding="utf-8"))
        fault = _ReplaceFault(failures=None)
        with mock.patch("os.replace", fault), self.assertRaises(PermissionError):
            self.tasks._atomic_write_json(self.registry, raw)
        self.assertEqual(fault.attempts, 1)

    @unittest.skipUnless(_WINDOWS, "the retry branch is Windows-only")
    def test_retry_wait_is_bounded(self):
        self._age_last_used()
        raw = json.loads(self.registry.read_text(encoding="utf-8"))
        path = self.registry
        fault = _ReplaceFault(failures=None)
        # Other workers still need the real sleep while this test measures retry delays.
        real_sleep = time.sleep
        sleep = mock.Mock()
        clock = mock.Mock(wraps=time, sleep=sleep)
        with mock.patch("os.replace", fault), mock.patch.object(self.tasks, "time", clock):
            self.assertIs(time.sleep, real_sleep)
            with self.assertRaises(PermissionError):
                self.tasks._atomic_write_json(path, raw)
        self.assertGreaterEqual(sleep.call_count, 2)
        self.assertLessEqual(sleep.call_count, 10)
        self.assertEqual(fault.attempts, sleep.call_count + 1)
        waited = sum(call.args[0] for call in sleep.call_args_list)
        self.assertLess(waited, 1.0, f"total wait {waited}s must stay well below a request timeout")
        self._assert_registry_clean()

    @unittest.skipUnless(_WINDOWS, "the retry branch is Windows-only")
    def test_sharing_violation_is_retried_like_access_denied(self):
        self._age_last_used()
        raw = json.loads(self.registry.read_text(encoding="utf-8"))
        fault = _ReplaceFault(failures=1, error=lambda src, dst: _locked(src, dst, 32))
        with mock.patch("os.replace", fault):
            self.tasks._atomic_write_json(self.registry, raw)
        self.assertEqual(fault.attempts, 2)
        self.assertEqual(self._last_used(), _STALE, "the file itself is rewritten unchanged")

    # -- 3. business undo fails: no partial state --------------------------
    def test_changed_saved_result_is_refused_without_partial_state(self):
        entry = self._save(self.keys[0])
        self._age_last_used()
        with closing(sqlite3.connect(self.library)) as conn:  # an edit made after the save
            conn.execute("UPDATE decisions SET decision='exclude' WHERE zotero_key=?", (self.keys[0],))
            conn.commit()
        before = self._snapshot()
        refused = self._undo(entry)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self._last_used(), _STALE, "nothing was committed, so nothing is touched")

    def test_undo_failing_before_commit_is_rolled_back(self):
        entry = self._save(self.keys[0])
        self._age_last_used()
        before = self._snapshot()
        from coscreen import workspace_undo
        real = workspace_undo._undo_in_conn

        def failing(db, conn, context, stage, entry_id, *, prepared):
            real(db, conn, context, stage, entry_id, prepared=prepared)
            raise sqlite3.OperationalError("injected after the restore, before the commit")

        with mock.patch.object(workspace_undo, "_undo_in_conn", failing):
            failed = self._undo(entry)
        self.assertEqual(failed.status_code, 500, failed.text)
        self.assertEqual(self._snapshot(), before, "the restore must not survive a failed commit")

    # -- 4. the same request again: never the next entry -------------------
    def test_replayed_undo_request_never_undoes_the_next_entry(self):
        first = self._save(self.keys[0])
        second = self._save(self.keys[1])
        self.assertEqual(self._undo(second).status_code, 200)
        after_first = self._snapshot()
        self.assertEqual(after_first["decisions"], {self.keys[0]: "include"})
        replay = self._undo(second)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["undone"])
        self.assertEqual(replay.json()["latest"]["entry_id"], first, "the next entry is still pending")
        self.assertEqual(self._snapshot(), after_first)
        self.assertEqual(self._undo(first).status_code, 200)
        self.assertEqual(self._snapshot()["decisions"], {})

    def test_retry_after_a_failed_bookkeeping_response_keeps_the_next_entry(self):
        first = self._save(self.keys[0])
        second = self._save(self.keys[1])
        self._age_last_used()
        with mock.patch("os.replace", _ReplaceFault(failures=None)):
            failed = self._undo(second)
        # Baseline answers 500 although the undo is committed; the fix answers 200.
        self.assertIn(failed.status_code, (200, 500), failed.text)
        self.assertEqual(self._undo(second).status_code, 200)
        state = self._snapshot()
        self.assertEqual(state["decisions"], {self.keys[0]: "include"}, state)
        self.assertEqual(state["journal"], [(first, self.keys[0], 0, 0), (second, self.keys[1], 1, 0)])
        self.assertEqual(state["counts"]["include"], 1, state)
        self._assert_registry_clean()


class UndoFailedReceiptResyncBrowserTests(unittest.TestCase):
    """Real-browser nail: after a failed receipt the page shows the committed undo at once
    (``test_undo_failed_receipt_resync_browser.cjs``; skipped honestly when the
    playwright runtime is not configured)."""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    @unittest.skipIf(os.environ.get("CI") == "true", "real browser nail needs a local graphical session")
    def test_page_shows_committed_undo_after_a_failed_receipt(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node 不可用")
        repo = Path(__file__).resolve().parents[2]
        proc = subprocess.run(
            [node, str(repo / "build" / "tests" / "test_undo_failed_receipt_resync_browser.cjs")],
            cwd=repo, capture_output=True, text=True, encoding="utf-8", timeout=600)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        self.assertEqual(proc.stdout.count("\nPASS "), 4, proc.stdout[-3000:])
        self.assertIn("PASS 4 scenarios", proc.stdout, proc.stdout[-3000:])
        self.assertNotIn("FAIL", proc.stdout, proc.stdout[-3000:])


if __name__ == "__main__":
    unittest.main()
