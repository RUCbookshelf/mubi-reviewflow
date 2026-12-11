"""Two small follow-ups to background imports, all through the real routes with ``TestClient``.

- ``GET /api/import-jobs`` answers, for the person who asks and on any task page, the imports
  that are queued or running and the ones that ended after a given moment: what each looks
  like, that nobody else's import is in it, that it answers like every other route when
  nobody is logged in, that it never reads a task folder (only what is kept in memory) and
  that it answers nothing with the switch off;
- the import history after a background import was matched again because the catalogue
  changed while it was matching: one successful row that says so, while the record kept in
  the task folder still has both attempts; when the second attempt is refused too, one
  failed row carrying the reason the synchronous way gives; a plain import is unchanged,
  also with the switch off.

The helpers (a task, a started import, waiting until it settles) and the cases of the
background way itself live in ``test_218_import_in_background``. The cases here that assert
the new way skip under ``REVIEWFLOW_FAST_PATHS=off``.
"""
from __future__ import annotations

import re
import sys
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_218_import_in_background as base  # noqa: E402

from custom_backend import import_jobs as jobs_mod  # noqa: E402
from custom_backend.main import DATA_DIR  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402

background = base.background
RECHECKED = {"again": 1, "reason": "catalogue_changed"}


def names_of(row: dict) -> list[str]:
    return [file["name"] for file in row.get("files") or []]


class ImportNoticeTests(base.ImportJobCases):
    def notices(self, since: str | None = None, index: int = 0) -> list[dict]:
        query = f"?since={since}" if since else ""
        response = self.client.get(f"/api/import-jobs{query}", headers=self.auth(index))
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()["jobs"]

    def history(self, task_id: str) -> list[dict]:
        response = self.client.get(f"/api/tasks/{task_id}/import-history", headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()["imports"]

    def record_file(self, task_id: str, job_id: str) -> dict:
        return jobs_mod._read(jobs_mod.state_path(self.folder(task_id), job_id))

    def broken(self) -> bytes:
        return "this is not a reference manager file\njust some words\n".encode("utf-8")

    # ------------------------------------------------------------------
    # the route that lists a person's imports across tasks
    # ------------------------------------------------------------------
    @background
    def test_queued_and_running_imports_are_listed_with_the_task_name_and_no_report(self) -> None:
        task_id = self.task("notice-progress")
        gate = self.park("process")
        running = self.start(task_id, [("first.ris", base.ris("first", 6))])
        self.assertTrue(gate.entered.wait(base.PATIENCE))
        waiting = self.start(task_id, [("second.ris", base.ris("second", 5))])
        rows = self.notices()
        self.assertEqual([row["job_id"] for row in rows], [running, waiting], rows)
        self.assertEqual([row["status"] for row in rows], ["running", "queued"], rows)
        name = next(task["name"] for task in
                    self.client.get("/api/tasks", headers=self.auth()).json()["tasks"]
                    if task["task_id"] == task_id)
        self.assertEqual((rows[0]["task_id"], rows[0]["task_name"]), (task_id, name), rows[0])
        self.assertEqual((rows[1]["task_id"], rows[1]["phase"]), (task_id, "queued"), rows[1])
        for row in rows:
            self.assertNotIn("result", row, "the listing carries no import report")
            self.assertNotIn("attempts", row)
        self.assertEqual([row["files"] for row in rows],
                         [[{"name": "first.ris", "size": len(base.ris("first", 6))}],
                          [{"name": "second.ris", "size": len(base.ris("second", 5))}]], rows)
        gate.release.set()
        self.assertEqual(self.settled(task_id, running)["status"], "done")
        self.assertEqual(self.settled(task_id, waiting)["status"], "done")

    @background
    def test_how_far_a_running_import_is_comes_from_memory_not_from_a_file(self) -> None:
        task_id = self.task()
        gate = self.park("fuzzy_progress")
        job_id = self.start(task_id, [("progress.ris", base.ris("progress", 12, doi=False))])
        self.assertTrue(gate.entered.wait(base.PATIENCE))
        with self.no_task_folder_access() as touched:
            row = self.notices()[0]
        self.assertEqual(touched, [])
        self.assertEqual((row["job_id"], row["status"], row["phase"], row["percent"]),
                         (job_id, "running", "fuzzy", 10), row)
        gate.release.set()
        self.assertEqual(self.settled(task_id, job_id)["status"], "done")

    @background
    def test_with_nothing_running_the_route_reads_no_task_folder(self) -> None:
        task_id = self.task()
        self.sync(task_id, [("plain.ris", base.ris("plain", 4))])
        with self.no_task_folder_access() as touched:
            self.assertEqual(self.notices(), [])
        self.assertEqual(touched, [])

    @contextmanager
    def no_task_folder_access(self):
        """Records every read of a task folder while the block runs (the route must do none)."""
        root = str(tasks_mod.tasks_root(DATA_DIR))
        touched: list[str] = []
        real_read, real_folder_of = jobs_mod._read, jobs_mod.folder_of

        def spy(name, step):
            def wrapped(*args, **kwargs):
                touched.append(f"{name}:{args[0] if args else ''}")
                return step(*args, **kwargs)
            return wrapped

        def path_step(name, step):
            def wrapped(self, *args, **kwargs):
                if str(self).startswith(root):
                    touched.append(f"{name}:{self}")
                return step(self, *args, **kwargs)
            return wrapped

        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(jobs_mod, "_read", new=spy("read", real_read)))
            stack.enter_context(mock.patch.object(jobs_mod, "folder_of", new=spy("folder_of", real_folder_of)))
            for name in ("read_text", "read_bytes", "glob", "iterdir"):
                stack.enter_context(mock.patch.object(Path, name, new=path_step(name, getattr(Path, name))))
            yield touched

    @background
    def test_nobody_else_sees_my_imports(self) -> None:
        moment = jobs_mod._now()
        live_task, broken_task = self.task(), self.task()
        gate = self.park("process")
        running = self.start(live_task, [("mine.ris", base.ris("mine", 5))])
        self.assertTrue(gate.entered.wait(base.PATIENCE))
        self.assertEqual([row["job_id"] for row in self.notices(index=1)], [], "another user sees nothing")
        gate.release.set()
        self.settled(live_task, running)
        failed = self.start(broken_task, [("broken.ris", self.broken())])
        self.assertEqual(self.settled(broken_task, failed)["status"], "failed")
        mine = self.notices(since=moment)
        self.assertEqual(sorted(row["status"] for row in mine), ["done", "failed"], mine)
        self.assertEqual(self.notices(since=moment, index=1), [], "ended ones stay with their owner too")

    def test_without_login_it_answers_like_every_other_route(self) -> None:
        mine = self.client.get("/api/import-jobs")
        every_other = self.client.get("/api/tasks")
        self.assertEqual(mine.status_code, 401, mine.text[:200])
        self.assertEqual((mine.status_code, mine.json()), (every_other.status_code, every_other.json()))

    @background
    def test_only_what_ended_after_the_given_moment_is_listed(self) -> None:
        early_task, late_task, broken_task = self.task(), self.task(), self.task()
        self.settled(early_task, self.start(early_task, [("early.ris", base.ris("early", 4))]))
        moment = jobs_mod._now()
        self.settled(late_task, self.start(late_task, [("late.ris", base.ris("late", 5))]))
        self.settled(broken_task, self.start(broken_task, [("broken.ris", self.broken())]))
        rows = {row["task_id"]: row for row in self.notices(since=moment)}
        self.assertEqual(sorted(rows), sorted([broken_task, late_task]), rows)
        self.assertEqual(rows[late_task]["status"], "done")
        self.assertEqual(rows[late_task]["finished_at"] >= moment, True, rows[late_task])
        refused = rows[broken_task]
        self.assertEqual(refused["status"], "failed")
        self.assertEqual(refused["error"]["status"], 400)
        self.assertIn("解析失败（broken.ris）", refused["error"]["body"]["detail"])
        self.assertEqual(self.notices(), [], "without the moment only what is not finished is listed")

    @background
    def test_with_the_switch_off_the_route_answers_nothing(self) -> None:
        task_id = self.task()
        gate = self.park("process")
        job_id = self.start(task_id, [("switch.ris", base.ris("switch", 4))])
        self.assertTrue(gate.entered.wait(base.PATIENCE))
        with mock.patch.object(runtime_switches, "IMPORT_IN_BACKGROUND", False):
            self.assertEqual(self.notices(), [])
        self.assertEqual([row["job_id"] for row in self.notices()], [job_id])
        gate.release.set()
        self.assertEqual(self.settled(task_id, job_id)["status"], "done")

    # ------------------------------------------------------------------
    # the import history after an import was matched again
    # ------------------------------------------------------------------
    @background
    def test_an_import_matched_again_leaves_one_successful_row_and_both_attempts_in_the_record(self) -> None:
        live_task = self.task()
        self.sync(live_task, [("a.ris", base.ris("a", 4))])
        with self.catalogue_moves(live_task, [("c.ris", base.ris("c", 3))]):
            job_id = self.start(live_task, [("b.ris", base.ris("b", 6))])
            state = self.settled(live_task, job_id)
        self.assertEqual((state["status"], state["attempt"]), ("done", 2), state)
        rows = self.history(live_task)
        self.assertEqual(sorted(name for row in rows for name in names_of(row)), ["a.ris", "b.ris", "c.ris"],
                         "one row per import: the import that was matched again left one, not two")
        again = next(row for row in rows if names_of(row) == ["b.ris"])
        self.assertEqual(again["result"]["rechecked"], RECHECKED, again["result"].get("rechecked"))
        self.assertNotEqual(again["result"].get("status"), "failed", again["result"])
        self.assertEqual(state["result"]["rechecked"], RECHECKED, "the import report says so too")
        kept = self.record_file(live_task, job_id)
        self.assertEqual([attempt["outcome"] for attempt in kept["attempts"]], ["catalogue_changed", "done"],
                         kept["attempts"])
        self.assertEqual(kept["attempts"][0]["error"]["status"], 409, kept["attempts"][0])
        self.assertIn(kept["attempts"][0]["error"]["body"]["detail"]["code"],
                      ("import_catalogue_changed", "workflow_version_conflict"), kept["attempts"][0])
        self.assertTrue(kept["attempts"][0]["finished_at"] <= kept["attempts"][1]["started_at"], kept["attempts"])

    @background
    def test_an_import_matched_again_that_is_refused_again_leaves_one_failed_row(self) -> None:
        live_task, twin_task = self.task(), self.task()
        self.sync(live_task, [("a.ris", base.ris("a", 4))])
        with self.catalogue_moves(live_task, [("c1.ris", base.ris("c1", 2)), ("c2.ris", base.ris("c2", 2))]):
            job_id = self.start(live_task, [("b.ris", base.ris("b", 5))])
            state = self.settled(live_task, job_id)
        self.assertEqual((state["status"], state["attempt"]), ("failed", 2), state)
        mine = [row for row in self.history(live_task) if names_of(row) == ["b.ris"]]
        self.assertEqual(len(mine), 1, "one failed row, not two")
        self.assertEqual((mine[0]["result"]["status"], mine[0]["result"]["rechecked"]), ("failed", RECHECKED),
                         mine[0]["result"])
        # 同样的情况下同步导入在导入历史里留的那一行。
        self.sync(twin_task, [("a.ris", base.ris("a", 4))])
        with self.catalogue_moves(twin_task, [("c1.ris", base.ris("c1", 2))]):
            refused = self.upload(twin_task, [("b.ris", base.ris("b", 5))])
        self.assertEqual(refused.status_code, 409, refused.text)
        twin = [row for row in self.history(twin_task) if names_of(row) == ["b.ris"]]
        self.assertEqual(len(twin), 1, twin)
        # 原因里带着版本号，逐字比不了：比开头一段和错误代号，并且就是同步导入回的那个代号。
        code = lambda text: re.search(r"'code': '([a-z_]+)'", text).group(1)  # noqa: E731
        for row in (mine[0], twin[0]):
            self.assertTrue(row["result"]["error"].startswith("409:"), row["result"]["error"])
            self.assertIn(code(row["result"]["error"]), ("import_catalogue_changed", "workflow_version_conflict"),
                          row["result"]["error"])
        self.assertEqual(code(mine[0]["result"]["error"]), code(twin[0]["result"]["error"]))
        self.assertNotIn("rechecked", twin[0]["result"], "the synchronous way does not mark anything")
        self.assertEqual([attempt["outcome"] for attempt in self.record_file(live_task, job_id)["attempts"]],
                         ["catalogue_changed", "failed"])

    @background
    def test_a_plain_import_is_unchanged_in_the_history(self) -> None:
        sync_task, background_task = self.task(), self.task()
        self.sync(sync_task, [("plain.ris", base.ris("plain", 5))])
        job_id = self.start(background_task, [("plain.ris", base.ris("plain", 5))])
        self.assertEqual(self.settled(background_task, job_id)["status"], "done")
        for task_id in (sync_task, background_task):
            rows = self.history(task_id)
            self.assertEqual([names_of(row) for row in rows], [["plain.ris"]], rows)
            self.assertNotIn("rechecked", rows[0]["result"], rows[0]["result"])
        self.assertEqual([attempt["outcome"] for attempt in self.record_file(background_task, job_id)["attempts"]],
                         ["done"])

    def test_with_the_switch_off_a_refused_sync_import_leaves_one_failed_row_as_before(self) -> None:
        task_id = self.task()
        self.sync(task_id, [("a.ris", base.ris("a", 4))])
        with mock.patch.object(runtime_switches, "IMPORT_IN_BACKGROUND", False), \
                self.catalogue_moves(task_id, [("c.ris", base.ris("c", 3))]):
            refused = self.upload(task_id, [("b.ris", base.ris("b", 5))], background_way=True)
        self.assertEqual(refused.status_code, 409, refused.text[:300])
        rows = self.history(task_id)
        self.assertEqual(sorted(name for row in rows for name in names_of(row)), ["a.ris", "b.ris", "c.ris"])
        failed = next(row for row in rows if names_of(row) == ["b.ris"])
        self.assertEqual((failed["result"]["status"], failed["result"].get("rechecked")), ("failed", None))


if __name__ == "__main__":
    unittest.main()
