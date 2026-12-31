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
  also with the switch off;
- the history row of an import that is still being done says ``preparing`` and is written
  over once with the final result: it never says ``failed`` while the import is matched
  again, and when the server restarts in the middle of it (or the second attempt stops
  before the row) the row says truthfully that the import did not finish; a row left at
  ``preparing`` by an import nobody is running still reads ``failed``.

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
from coscreen import import_history  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402

background = base.background
RECHECKED = {"again": 1, "reason": "catalogue_changed"}


def names_of(row: dict) -> list[str]:
    return [file["name"] for file in row.get("files") or []]


class ImportNoticeTests(base.ImportJobCases):
    def notices(self, since: str | None = None, index: int = 0) -> list[dict]:
        params = {"since": since} if since is not None else {}
        response = self.client.get("/api/import-jobs", params=params, headers=self.auth(index))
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

    def stored_row(self, task_id: str, row_id: str) -> dict:
        """导入历史库里存的那一份（不经过接口的补全）。"""
        path = self.folder(task_id) / "import_history.sqlite3"
        rows, _next = import_history.list_imports(path, task_id=task_id, screener=self.users[0]["username"],
                                                   limit=50)
        return next(row["result"] for row in rows if row["id"] == row_id)

    def mine(self, task_id: str, name: str) -> list[dict]:
        return [row for row in self.history(task_id) if names_of(row) == [name]]

    @contextmanager
    def parked_in_the_second_attempt(self, task_id):
        """导入比对的时候目录变了一次（另一个同步导入落进来）；按最新的目录重算的那一遍
        走到比对这一步时停住，直到放开。这时候它已经接着用导入历史里原来那一行了。"""
        step, state, gate = self.runtime.legacy_plan, {"calls": 0, "changing": False}, base.Gate()

        def wrapped(*args, **kwargs):
            if state["changing"]:
                return step(*args, **kwargs)
            state["calls"] += 1
            if state["calls"] == 1:
                state["changing"] = True
                try:
                    self.sync(task_id, [("c.ris", base.ris("c", 3))])
                finally:
                    state["changing"] = False
            elif state["calls"] == 2:
                gate.entered.set()
                assert gate.release.wait(base.PATIENCE), "the step was never released"
            return step(*args, **kwargs)

        with mock.patch.object(self.runtime, "legacy_plan", new=wrapped):
            self.addCleanup(gate.release.set)
            yield gate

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
        self.assertEqual(sorted(row["status"] for row in mine if row["task_id"] in {live_task, broken_task}), ["done", "failed"], mine)
        self.assertEqual(self.notices(since=moment, index=1), [], "ended ones stay with their owner too")

    def test_without_login_it_answers_like_every_other_route(self) -> None:
        mine = self.client.get("/api/import-jobs")
        every_other = self.client.get("/api/tasks")
        self.assertEqual(mine.status_code, 401, mine.text[:200])
        self.assertEqual((mine.status_code, mine.json()), (every_other.status_code, every_other.json()))

    @background
    def test_only_what_ended_after_the_given_moment_is_listed(self) -> None:
        early_task, late_task, broken_task = self.task(), self.task(), self.task()
        early = self.settled(early_task, self.start(early_task, [("early.ris", base.ris("early", 4))]))
        late = self.settled(late_task, self.start(late_task, [("late.ris", base.ris("late", 5))]))
        # The route includes the boundary. Reading the clock immediately after
        # the early job settles can still return its exact completion timestamp.
        moment = late["finished_at"]
        self.assertLess(early["finished_at"], moment)
        self.settled(broken_task, self.start(broken_task, [("broken.ris", self.broken())]))
        rows = {row["task_id"]: row for row in self.notices(since=moment)}
        self.assertEqual(sorted(rows), sorted([broken_task, late_task]), rows)
        self.assertEqual(rows[late_task]["status"], "done")
        self.assertEqual(rows[late_task]["finished_at"], moment, rows[late_task])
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

    # ------------------------------------------------------------------
    # the history row while the import is still being done
    # ------------------------------------------------------------------
    @background
    def test_while_an_import_is_matched_again_its_history_row_does_not_say_failed(self) -> None:
        task_id = self.task()
        self.sync(task_id, [("a.ris", base.ris("a", 4))])
        writes, real_update = [], import_history.update_import_stats

        def counted(path, import_id, stats, **options):
            writes.append(import_id)
            return real_update(path, import_id, stats, **options)

        with mock.patch.object(import_history, "update_import_stats", new=counted), \
                self.parked_in_the_second_attempt(task_id) as gate:
            job_id = self.start(task_id, [("b.ris", base.ris("b", 6))])
            self.assertTrue(gate.entered.wait(base.PATIENCE))
            running = self.state(task_id, job_id).json()
            self.assertEqual((running["status"], running["attempt"]), ("running", 2), running)
            mine = self.mine(task_id, "b.ris")
            self.assertEqual(len(mine), 1, mine)
            row_id = mine[0]["id"]
            self.assertEqual(mine[0]["result"]["status"], "preparing",
                             "somebody looking at the history now must not read that the import failed")
            self.assertNotIn("error", mine[0]["result"])
            self.assertNotIn("rechecked", mine[0]["result"])
            self.assertNotIn(row_id, writes, "nothing was written over the row while it is still open")
            self.assertEqual(self.stored_row(task_id, row_id)["status"], "preparing")
            gate.release.set()
            done = self.settled(task_id, job_id)
        self.assertEqual(done["status"], "done", done)
        self.assertEqual([row for row in writes if row == row_id], [row_id],
                         "the row is written over once, with the final result")
        final = self.stored_row(task_id, row_id)
        self.assertEqual((final["status"], final["rechecked"]), (done["result"]["status"], RECHECKED), final)
        self.assertNotIn("error", final)

    @background
    def test_a_server_restart_while_an_import_is_matched_again_says_so_in_the_history_row(self) -> None:
        task_id = self.task()
        self.sync(task_id, [("a.ris", base.ris("a", 4))])
        with self.parked_in_the_second_attempt(task_id) as gate:
            job_id = self.start(task_id, [("b.ris", base.ris("b", 6))])
            self.assertTrue(gate.entered.wait(base.PATIENCE))
            kept = self.record_file(task_id, job_id)
            self.assertEqual((kept["status"], kept["attempt"]), ("running", 2), kept)
            row_id = self.mine(task_id, "b.ris")[0]["id"]
            self.assertEqual(kept["history_id"], row_id, "the record kept in the task folder knows its row")
            # 重启：新进程的内存里什么都没有，启动时把上一个进程没做完的标成「已中断」。
            self.jobs.forget(job_id)
            self.assertGreaterEqual(jobs_mod.interrupted_by_restart(tasks_mod.tasks_root(DATA_DIR)), 1)
            state = self.state(task_id, job_id).json()
            self.assertEqual((state["status"], state["reason"]), ("interrupted", jobs_mod.SERVER_RESTARTED), state)
            mine = self.mine(task_id, "b.ris")
            self.assertEqual(len(mine), 1, f"still one row: {mine}")
            result = mine[0]["result"]
            self.assertEqual((result["status"], result.get("interrupted"), result.get("rechecked")),
                             ("failed", jobs_mod.SERVER_RESTARTED, RECHECKED), result)
            self.assertIn("服务器重启", result["error"], result)
            self.assertEqual(self.stored_row(task_id, row_id), result, "what the route answers is what is kept")
            self.assertFalse(jobs_mod.settle_history(self.folder(task_id), kept), "settled once is settled")
            gate.release.set()
            self.assertTrue(self.jobs.wait_until_idle(base.PATIENCE))

    @background
    def test_when_the_second_attempt_stops_before_the_history_row_the_row_says_the_first_refusal(self) -> None:
        task_id = self.task()
        self.sync(task_id, [("a.ris", base.ris("a", 4))])
        holds, real_hold = [], self.runtime.folder.hold

        def hold(task):
            if getattr(jobs_mod._BINDING, "job", None) is None:
                return real_hold(task)        # 收文件那一下（请求线程里）不算
            holds.append(task)
            if len(holds) == 3:                # 第一遍占两回（开头、写库前）；第二遍开头这一回停住
                raise jobs_mod.Interrupted(jobs_mod.TASK_DELETED)
            return real_hold(task)

        with self.catalogue_moves(task_id, [("c.ris", base.ris("c", 3))]), \
                mock.patch.object(self.runtime.folder, "hold", new=hold):
            job_id = self.start(task_id, [("b.ris", base.ris("b", 6))])
            state = self.settled(task_id, job_id)
        self.assertEqual((state["status"], state["reason"], state["attempt"]),
                         ("interrupted", jobs_mod.TASK_DELETED, 2), state)
        mine = self.mine(task_id, "b.ris")
        self.assertEqual(len(mine), 1, mine)
        result = mine[0]["result"]
        self.assertEqual((result["status"], result["rechecked"]), ("failed", RECHECKED), result)
        self.assertTrue(result["error"].startswith("409:"), result["error"])
        self.assertEqual(self.stored_row(task_id, mine[0]["id"]), result)

    @background
    def test_while_an_import_runs_its_history_row_says_preparing_and_a_restart_leaves_a_note(self) -> None:
        task_id = self.task()
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("b.ris", base.ris("b", 6))])
        self.assertTrue(gate.entered.wait(base.PATIENCE))
        mine = self.mine(task_id, "b.ris")
        self.assertEqual(mine[0]["result"]["status"], "preparing", mine[0]["result"])
        self.assertEqual(self.stored_row(task_id, mine[0]["id"])["status"], "preparing")
        self.jobs.forget(job_id)
        self.assertGreaterEqual(jobs_mod.interrupted_by_restart(tasks_mod.tasks_root(DATA_DIR)), 1)
        result = self.mine(task_id, "b.ris")[0]["result"]
        self.assertEqual((result["status"], result.get("interrupted")), ("failed", jobs_mod.SERVER_RESTARTED), result)
        self.assertIn("服务器重启", result["error"], result)
        self.assertNotIn("rechecked", result, "this one was never matched again")
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(base.PATIENCE))

    @background
    def test_an_import_left_by_the_previous_process_gets_its_history_row_settled_when_it_is_first_read(self) -> None:
        """启动时那一下扫描没轮到的记录（任务后来才从回收站回来之类）：第一次读到它的时候处理。"""
        task_id = self.task()
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("b.ris", base.ris("b", 6))])
        self.assertTrue(gate.entered.wait(base.PATIENCE))
        self.jobs.forget(job_id)                 # 重启过：这个进程的内存里没有它
        state = self.state(task_id, job_id).json()
        self.assertEqual((state["status"], state["reason"]), ("interrupted", jobs_mod.SERVER_RESTARTED), state)
        result = self.mine(task_id, "b.ris")[0]["result"]
        self.assertEqual((result["status"], result.get("interrupted")), ("failed", jobs_mod.SERVER_RESTARTED), result)
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(base.PATIENCE))

    def test_a_row_left_preparing_by_an_import_nobody_is_running_still_reads_failed(self) -> None:
        task_id = self.task()
        self.sync(task_id, [("a.ris", base.ris("a", 3))])       # 这个任务的库里有了批次的表
        path = self.folder(task_id) / "import_history.sqlite3"
        import_history.save_import(path, task_id=task_id, screener=self.users[0]["username"], import_type="single",
                                   stats={"batch_id": "never-written", "staged": True, "status": "preparing",
                                          "screening_ready": False},
                                   files=[("x.ris", b"x")])
        self.assertEqual(self.history(task_id)[0]["result"]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
