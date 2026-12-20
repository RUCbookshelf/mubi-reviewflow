"""Importing runs in the background: the request only takes the files in and answers with a
job number at once; parsing, matching and writing happen behind, and the page watches by
job number.

What is checked here, all through the real routes with ``TestClient``:

- a request that says "the background way" gets ``202`` and a job number before the import
  has run;
- the same file gives the same final result in the background and in the old synchronous
  way (the import report and the articles of the task);
- the status goes queued -> running (stage and percentage never go back) -> done with the
  result; a page that is opened again sees the progress of the running import at once;
- a parse failure, unreadable storage and a catalogue that changed end with the same
  status and sentence the synchronous request answers;
- a vote saved while matching, a catalogue changed by another import (matched again once)
  and a catalogue that changes again (reported like the synchronous way);
- with the switch off, and for an old page that does not send the field, everything is
  the synchronous way and the answer is unchanged;
- two background imports of one task run one after the other;
- what is refused while the files are taken in (over 100 MB, too many files, wrong
  extension, not UTF-8) is refused at once and no job is made;
- the articles are not in the task (nor in the screening queue) until the import has
  finished;
- deleting the task during matching does not wait and the import stops (and asking the job
  afterwards says the task is not there, which the page turns into one sentence); deleting it
  while the import is writing is refused until the writing is over; a delete that is refused
  does not stop the import;
- the files an ended import received are gone, also when the task comes back from the trash;
- only the last twenty ended imports of a task are kept;
- a job the previous process left running is reported as interrupted;
- only the user who started the import sees it.

The cases that assert the new way skip under ``REVIEWFLOW_FAST_PATHS=off``; the ones that
assert the old way always run.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_import_in_background_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import custom_backend.main as main_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import import_jobs as jobs_mod  # noqa: E402
from custom_backend.main import app, DATA_DIR  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402

background = unittest.skipUnless(runtime_switches.IMPORT_IN_BACKGROUND, "IMPORT_IN_BACKGROUND is off")
UNFINISHED = ("queued", "running")
#: 等后台做完一件事的上限（秒）：大一点的文件在慢机器上也要跑得完。
PATIENCE = float(os.environ.get("RF_IMPORT_BG_PATIENCE", "120"))


def ris(tag: str, count: int, *, start: int = 0, doi: bool = True) -> bytes:
    """``count`` references unlike any other (own title, own DOI)."""
    rows = []
    for index in range(start, start + count):
        rows.append(f"TY  - JOUR\nTI  - Background import {tag} study {index}\n"
                    f"AU  - Author {tag}\nPY  - 202{index % 8 + 1}\n"
                    + (f"DO  - 10.9999/import-bg.{tag}.{index}\n" if doi else "") + "ER  - \n\n")
    return "".join(rows).encode("utf-8")


#: 导入报告里这几样本来就不保证先后（同一个文件做两次顺序都可能不一样），比的时候排好了再比。
UNORDERED = {"cross_file_duplicates"}


def same_everywhere(value, name=None):
    """Drop what differs from one run to the next: generated ids and times."""
    private = {"import_id", "batch_id", "id", "owner_id", "history_id", "file_id", "created_at",
              "imported_at", "finished_at", "started_at", "completed_at", "updated_at"}
    if isinstance(value, dict):
        return {key: same_everywhere(item, key) for key, item in value.items()
                if key not in private and not key.endswith("_at")}
    if isinstance(value, list):
        rows = [same_everywhere(item) for item in value]
        if name in UNORDERED:
            return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False))
        return rows
    return value


class Gate:
    """把管线里的某一步换成「到了先停在这儿，放了再往下走」。"""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def around(self, step):
        def wrapped(*args, **kwargs):
            self.calls += 1
            self.entered.set()
            assert self.release.wait(PATIENCE), "the step was never released"
            return step(*args, **kwargs)
        return wrapped


class ImportJobCases(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = []
        for index in range(2):
            user = auth_mod.create_user(f"importbg{index}{uuid.uuid4().hex[:6]}@example.test", "Import-2026!")
            cls.users.append({"user_id": user["id"], "username": user["username"],
                              "token": auth_mod.create_access_token(user["id"], user["username"])})

    @classmethod
    def tearDownClass(cls):
        main_mod.import_jobs.wait_until_idle(PATIENCE)
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    def setUp(self):
        self.jobs = main_mod.import_jobs
        self.runtime = app.state.review_imports
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE), "an earlier import is still running")

    def auth(self, index=0):
        return {"Authorization": "Bearer " + self.users[index]["token"]}

    def task(self, name="import-in-background") -> str:
        response = self.client.post("/api/tasks", json={"name": f"{name}-{uuid.uuid4().hex[:8]}"},
                                    headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def folder(self, task_id: str) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def upload(self, task_id: str, items, *, background_way=None, batch=None):
        """``items`` 是 (文件名, 内容) 的清单。``background_way`` 缺省时不带那个字段。"""
        items = list(items)
        batch = len(items) > 1 if batch is None else batch
        route = "/import-batch" if batch else "/import"
        field = "files" if batch else "file"
        data = {"job_id": str(uuid.uuid4())}
        if background_way is not None:
            data["in_background"] = "true" if background_way else "false"
        return self.client.post(f"/api/tasks/{task_id}{route}", headers=self.auth(), data=data,
                                files=[(field, (name, content, "text/plain")) for name, content in items])

    def sync(self, task_id: str, items, **options):
        answer = self.upload(task_id, items, **options)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def start(self, task_id: str, items, **options) -> str:
        response = self.upload(task_id, items, background_way=True, **options)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["status"], "queued")
        return response.json()["job_id"]

    def state(self, task_id: str, job_id: str, index=0):
        return self.client.get(f"/api/tasks/{task_id}/import-jobs/{job_id}", headers=self.auth(index))

    def settled(self, task_id: str, job_id: str) -> dict:
        """等到这次导入结束（做完、失败、中断），回它最后的样子。"""
        deadline = time.monotonic() + PATIENCE
        while time.monotonic() < deadline:
            response = self.state(task_id, job_id)
            self.assertEqual(response.status_code, 200, response.text)
            state = response.json()
            if state["status"] not in UNFINISHED:
                return state
            time.sleep(0.05)
        self.fail(f"import {job_id} did not settle")

    def listed(self, task_id: str, index=0) -> list:
        response = self.client.get(f"/api/tasks/{task_id}/import-jobs", headers=self.auth(index))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["jobs"]

    def articles(self, task_id: str) -> list:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text[:300])
        return sorted((row["title"], row.get("doi") or "") for row in response.json()["articles"])

    def queue(self, task_id: str) -> list:
        response = self.client.get(f"/api/tasks/{task_id}/work-queue/screen", headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json().get("queue") or []

    def keys(self, task_id: str) -> list:
        return [row["zotero_key"] for row in
                self.client.get(f"/api/tasks/{task_id}/articles", headers=self.auth()).json()["articles"]]

    def park(self, step_name: str) -> Gate:
        """把管线里的某一步停住（测试结束时会放开，不留停着的线程）。"""
        gate = Gate()
        patched = mock.patch.object(self.runtime, step_name, new=gate.around(getattr(self.runtime, step_name)))
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(gate.release.set)
        return gate

    def ask_in_a_thread(self, task_id: str, items):
        """在别的线程里发一次同步导入（它停住的时候这个线程好去做别的）。回 (线程, 放回答的盒子)。"""
        holder = {}

        def run():
            holder["answer"] = self.upload(task_id, items)

        asked = threading.Thread(target=run, daemon=True)
        asked.start()
        self.addCleanup(asked.join, PATIENCE)
        return asked, holder

    @contextmanager
    def catalogue_moves(self, task_id: str, changes):
        """这个任务里的导入比对的时候， ``changes`` 里的几次别的（同步的）导入依次落进来。"""
        waiting = deque(changes)
        state = {"changing": False}
        step = self.runtime.legacy_plan

        def wrapped(*args, **kwargs):
            if waiting and not state["changing"]:
                name, content = waiting.popleft()
                state["changing"] = True
                try:
                    self.sync(task_id, [(name, content)])
                finally:
                    state["changing"] = False
            return step(*args, **kwargs)

        with mock.patch.object(self.runtime, "legacy_plan", new=wrapped):
            yield


class BackgroundImportTests(ImportJobCases):
    @background
    def test_accepted_upload_identifies_the_job_before_reading_the_response_body(self) -> None:
        items = [("a.ris", ris("first", 1)), ("b.ris", ris("second", 1))]
        header = "X-ReviewFlow-Import-Job-Id"
        for count in (1, 2):
            with self.subTest(files=count):
                task_id = self.task()
                accepted = self.upload(task_id, items[:count], background_way=True)
                self.assertEqual(accepted.status_code, 202)
                job_id = accepted.headers.get(header)
                body = accepted.json()
                self.assertEqual(job_id, body["job_id"])
                self.assertEqual(body["status_url"], f"/api/tasks/{task_id}/import-jobs/{job_id}")
                self.assertEqual(self.settled(task_id, job_id)["status"], "done")
        with mock.patch.object(runtime_switches, "IMPORT_IN_BACKGROUND", False):
            answer = self.upload(self.task(), items[:1], background_way=True)
            self.assertEqual(answer.status_code, 200)
            self.assertNotIn(header, answer.headers)

    @background
    def test_the_request_answers_202_before_the_import_has_run(self) -> None:
        task_id = self.task()
        gate = self.park("process")
        started = time.monotonic()
        job_id = self.start(task_id, [("slow.ris", ris("slow", 5))])
        self.assertLess(time.monotonic() - started, 20.0, "the request must answer at once")
        self.assertTrue(gate.entered.wait(PATIENCE))
        response = self.state(task_id, job_id).json()
        self.assertEqual(response["status"], "running", response)
        self.assertIsNone(response["result"])
        # 文件在任务目录里（不在系统临时目录），做完才删。
        uploads = jobs_mod.uploads_path(self.folder(task_id), job_id)
        self.assertEqual(sorted(path.name for path in uploads.iterdir()), ["0_slow.ris"])
        gate.release.set()
        state = self.settled(task_id, job_id)
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(len(self.articles(task_id)), 5)
        self.assertFalse(uploads.exists())

    @background
    def test_the_same_file_gives_the_same_result_in_background_and_in_sync(self) -> None:
        content = ris("same", 14) + ris("same", 2)          # 两条是前面的重复
        sync_task, background_task = self.task(), self.task()
        expected = self.sync(sync_task, [("same.ris", content)])
        state = self.settled(background_task, self.start(background_task, [("same.ris", content)]))
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(same_everywhere(state["result"]), same_everywhere(expected))
        self.assertEqual(sorted(state["result"]), sorted(expected))
        self.assertEqual(self.articles(background_task), self.articles(sync_task))

    @background
    def test_a_batch_gives_the_same_result_in_background_and_in_sync(self) -> None:
        items = [("first.ris", ris("first", 9)), ("second.ris", ris("second", 7, start=6))]
        sync_task, background_task = self.task(), self.task()
        expected = self.sync(sync_task, items, batch=True)
        state = self.settled(background_task, self.start(background_task, items, batch=True))
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(same_everywhere(state["result"]), same_everywhere(expected))
        self.assertEqual(self.articles(background_task), self.articles(sync_task))
        self.assertEqual([item["name"] for item in state["files"]], ["first.ris", "second.ris"])

    @background
    def test_progress_goes_from_queue_to_running_to_done_without_going_back(self) -> None:
        task_id = self.task()
        # 相似比对的第一步到了先停住：停着的时候查到的一定是「进行中 / 相似比对 / 10%」，
        # 不靠「查得够勤」碰巧看到（机器忙的时候那一段两次查询之间就过去了）。
        gate = self.park("fuzzy_progress")
        job_id = self.start(task_id, [("progress.ris", ris("progress", 40, doi=False))])
        self.assertTrue(gate.entered.wait(PATIENCE), "matching never began")
        held = self.state(task_id, job_id).json()
        # 页面重新打开时先问的是清单：清单里进行中的那一次带着此刻的进度，不是开始时的 2%。
        listed = self.listed(task_id)[0]
        self.assertEqual((listed["status"], listed["phase"], listed["percent"]), ("running", "fuzzy", 10), listed)
        gate.release.set()
        seen = [held]
        deadline = time.monotonic() + PATIENCE
        while seen[-1]["status"] in UNFINISHED:
            self.assertLess(time.monotonic(), deadline, f"import {job_id} did not settle")
            seen.append(self.state(task_id, job_id).json())
            time.sleep(0.02)
        self.assertEqual((held["status"], held["phase"], held["percent"]), ("running", "fuzzy", 10), held)
        statuses = [state["status"] for state in seen]
        self.assertEqual(statuses[-1], "done")
        self.assertNotIn("queued", statuses, "once it runs it never queues again")
        running = [state for state in seen if state["status"] == "running"]
        percentages = [state["percent"] for state in running]
        self.assertEqual(percentages, sorted(percentages), percentages)
        self.assertGreater(seen[-1]["percent"], held["percent"])
        self.assertEqual(seen[-1]["result"]["n_imported"], 40)
        self.assertEqual(seen[-1]["percent"], 100)

    @background
    def test_a_parse_failure_reports_the_same_answer_as_the_sync_request(self) -> None:
        sync_task, background_task = self.task(), self.task()
        content = "this is not a reference manager file\njust some words\n".encode("utf-8")
        sync = self.upload(sync_task, [("broken.ris", content)])
        self.assertEqual(sync.status_code, 400, sync.text)
        state = self.settled(background_task, self.start(background_task, [("broken.ris", content)]))
        self.assertEqual(state["status"], "failed", state)
        self.assertEqual(state["error"], {"status": sync.status_code, "body": sync.json()})
        self.assertIn("解析失败（broken.ris）", state["error"]["body"]["detail"])
        self.assertEqual(self.articles(background_task), [])

    @background
    def test_unreadable_storage_reports_the_same_answer_as_the_sync_request(self) -> None:
        sync_task, background_task = self.task(), self.task()
        content = ris("storage", 4)

        def unreadable(*args, **kwargs):
            raise sqlite3.DatabaseError("disk I/O error")

        with mock.patch.object(store, "migrate", new=unreadable):
            sync = self.upload(sync_task, [("storage.ris", content)])
            job_id = self.start(background_task, [("storage.ris", content)])
            state = self.settled(background_task, job_id)
        self.assertEqual(sync.status_code, 503, sync.text)
        self.assertEqual(sync.json()["detail"]["error_code"], "storage_unavailable")
        self.assertEqual(state["status"], "failed", state)
        self.assertEqual(state["error"], {"status": sync.status_code, "body": sync.json()})
        self.assertEqual(self.articles(background_task), [])

    @background
    def test_a_vote_during_matching_leaves_the_import_as_it_is_today(self) -> None:
        live_task, twin_task = self.task(), self.task()
        first, last = ("base.ris", ris("base", 3)), ("more.ris", ris("more", 5))
        self.sync(live_task, [first])
        keys = self.keys(live_task)
        gate = self.park("legacy_plan")
        job_id = self.start(live_task, [last])
        self.assertTrue(gate.entered.wait(PATIENCE))
        vote = self.client.post(f"/api/tasks/{live_task}/decisions", headers=self.auth(),
                                json={"zotero_key": keys[0], "decision": "include", "reason": ""})
        self.assertEqual(vote.status_code, 200, vote.text)
        gate.release.set()
        state = self.settled(live_task, job_id)
        self.assertEqual((state["status"], state["attempt"]), ("done", 1), state)
        saved = self.client.get(f"/api/tasks/{live_task}/decisions", headers=self.auth())
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertIn(keys[0], json.dumps(saved.json()), "the vote is still there")
        # 同样的情况（比对的时候投了一票）同步导入回什么：两边一样。
        self.sync(twin_task, [first])
        twin_keys = self.keys(twin_task)
        twin_gate = self.park("legacy_plan")
        asked, holder = self.ask_in_a_thread(twin_task, [last])
        self.assertTrue(twin_gate.entered.wait(PATIENCE))
        twin_vote = self.client.post(f"/api/tasks/{twin_task}/decisions", headers=self.auth(),
                                     json={"zotero_key": twin_keys[0], "decision": "include", "reason": ""})
        self.assertEqual(twin_vote.status_code, 200, twin_vote.text)
        twin_gate.release.set()
        asked.join(PATIENCE)
        expected = holder["answer"]
        self.assertEqual(expected.status_code, 200, expected.text)
        self.assertEqual(same_everywhere(state["result"]), same_everywhere(expected.json()))
        self.assertEqual(self.articles(live_task), self.articles(twin_task))

    @background
    def test_a_catalogue_changed_by_another_import_is_matched_again_once(self) -> None:
        live_task, twin_task = self.task(), self.task()
        first, middle, last = [("a.ris", ris("a", 4)), ("c.ris", ris("c", 3)), ("b.ris", ris("b", 6))]
        self.sync(live_task, [first])
        with self.catalogue_moves(live_task, [middle]):
            job_id = self.start(live_task, [last])
            state = self.settled(live_task, job_id)
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(state["attempt"], 2, "the import must have been matched again once")
        # 同样三份文件按先后顺序同步导入，结果应当一样。
        self.sync(twin_task, [first])
        self.sync(twin_task, [middle])
        expected = self.sync(twin_task, [last])
        self.assertEqual(self.articles(live_task), self.articles(twin_task))
        # 重算过的那一次，导入报告里多一项注明；其余和同步导入的结果逐项相同。
        self.assertEqual(state["result"].get("rechecked"), {"again": 1, "reason": "catalogue_changed"})
        report = {key: value for key, value in state["result"].items() if key != "rechecked"}
        self.assertEqual(same_everywhere(report), same_everywhere(expected))
        self.assertEqual(len(self.articles(live_task)), 13)

    @background
    def test_a_catalogue_that_changes_again_fails_with_the_sync_answer(self) -> None:
        live_task, twin_task = self.task(), self.task()
        first, last = ("a.ris", ris("a", 4)), ("b.ris", ris("b", 5))
        self.sync(live_task, [first])
        with self.catalogue_moves(live_task, [("c1.ris", ris("c1", 2)), ("c2.ris", ris("c2", 2))]):
            job_id = self.start(live_task, [last])
            state = self.settled(live_task, job_id)
        self.assertEqual(state["status"], "failed", state)
        self.assertEqual(state["attempt"], 2, "it must try once more and then give up")
        # 同样的情况下同步导入回什么。
        self.sync(twin_task, [first])
        with self.catalogue_moves(twin_task, [("c1.ris", ris("c1", 2))]):
            refused = self.upload(twin_task, [last])
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(state["error"]["status"], refused.status_code)
        self.assertEqual(state["error"]["body"]["detail"]["code"], refused.json()["detail"]["code"])
        titles = [title for title, _ in self.articles(live_task)]
        self.assertEqual(len(titles), 8, "nothing of the refused import may be half in the task")
        self.assertFalse(any("import b study" in title for title in titles), titles)
        self.assertEqual(self.listed(live_task)[0]["job_id"], job_id)

    @background
    def test_two_background_imports_of_one_task_run_one_after_the_other(self) -> None:
        task_id = self.task()
        gate = self.park("process")
        first = self.start(task_id, [("one.ris", ris("one", 3))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        second = self.start(task_id, [("two.ris", ris("two", 3))])
        waiting = self.state(task_id, second).json()
        self.assertEqual((waiting["status"], waiting["started_at"]), ("queued", None))
        gate.release.set()
        first_state, second_state = self.settled(task_id, first), self.settled(task_id, second)
        self.assertEqual((first_state["status"], second_state["status"]), ("done", "done"))
        self.assertLessEqual(first_state["finished_at"], second_state["started_at"])
        self.assertEqual(len(self.articles(task_id)), 6)
        self.assertEqual([job["job_id"] for job in self.listed(task_id)], [second, first])

    @background
    def test_files_are_not_in_the_task_until_the_import_has_finished(self) -> None:
        task_id = self.task()
        gate = self.park("process")
        job_id = self.start(task_id, [("later.ris", ris("later", 6))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        self.assertEqual(self.articles(task_id), [])
        self.assertEqual(self.queue(task_id), [])
        gate.release.set()
        self.assertEqual(self.settled(task_id, job_id)["status"], "done")
        self.assertEqual(len(self.articles(task_id)), 6)
        self.assertEqual(len(self.queue(task_id)), 6)

    @background
    def test_what_is_refused_while_taking_the_files_in_is_refused_at_once(self) -> None:
        not_utf8 = "TY  - JOUR\nTI  - 中文文献\nER  - \n".encode("gbk")
        cases = [([("notes.exe", ris("exe", 2))], 415),
                 ([("gbk.ris", not_utf8)], 415),
                 ([(f"{index}.ris", ris(f"many{index}", 1)) for index in range(21)], 413)]
        for items, expected in cases:
            sync_task, background_task = self.task(), self.task()
            sync = self.upload(sync_task, items)
            again = self.upload(background_task, items, background_way=True)
            self.assertEqual(sync.status_code, expected, sync.text)
            self.assertEqual((again.status_code, again.json()), (sync.status_code, sync.json()))
            self.assertEqual(self.listed(background_task), [], "a refused upload must not make a job")
        # 超过 100 MB：请求体太大，连接一进来（按 Content-Length）就被拒，两种做法一样。
        sync_task, background_task = self.task(), self.task()
        part = (b"--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.csv\"\r\n\r\n"
                + b"a" * (101 * 1024 * 1024) + b"\r\n--x--\r\n")
        field = b"--x\r\nContent-Disposition: form-data; name=\"in_background\"\r\n\r\ntrue\r\n"

        def oversize(task_id: str, with_field: bool):
            body = field + part if with_field else part
            return self.client.post(f"/api/tasks/{task_id}/import", content=body,
                                    headers={**self.auth(),
                                             "Content-Type": "multipart/form-data; boundary=x"})

        sync = oversize(sync_task, False)
        again = oversize(background_task, True)
        self.assertEqual(sync.status_code, 413, sync.text)
        self.assertEqual((again.status_code, again.json()), (sync.status_code, sync.json()))
        self.assertEqual(self.listed(background_task), [])

    @background
    def test_deleting_the_task_during_matching_does_not_wait_and_the_import_stops(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("gone.ris", ris("gone", 4))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        started = time.monotonic()
        deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertLess(time.monotonic() - started, 20.0, "deleting must not wait for the matching")
        self.assertFalse(folder.exists())
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        self.assertFalse(folder.exists(), "the import must not build the task folder again")
        self.assertEqual(self.jobs.outcome_of(job_id), ("interrupted", jobs_mod.TASK_DELETED))

    @background
    def test_deleting_the_task_while_the_import_writes_is_refused_until_it_has_finished(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("copy_prepared")
        job_id = self.start(task_id, [("writing.ris", ris("writing", 4))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        refused = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("任务有操作进行中", refused.json()["detail"])
        self.assertTrue(folder.exists(), "the task stays where it is")
        gate.release.set()
        self.assertEqual(self.settled(task_id, job_id)["status"], "done")
        deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertFalse(folder.exists())

    @background
    def test_after_the_task_is_deleted_asking_the_job_says_the_task_is_not_there(self) -> None:
        """页面靠这句认出「任务被删了」（不把它说成「导入失败」）：回的是 404「任务不存在」。"""
        task_id = self.task()
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("gone.ris", ris("gone", 2))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        self.assertEqual(self.client.delete(f"/api/tasks/{task_id}", headers=self.auth()).status_code, 200)
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        self.assertEqual(self.jobs.outcome_of(job_id), ("interrupted", jobs_mod.TASK_DELETED))
        state = self.state(task_id, job_id)
        self.assertEqual((state.status_code, state.json()), (404, {"detail": "任务不存在。"}), state.text)
        self.assertEqual(self.state(task_id, job_id, index=1).status_code, 404)
        self.assertEqual(self.client.get(f"/api/tasks/{task_id}/import-jobs", headers=self.auth()).status_code,
                         404, "重新打开这个任务的页面照旧查不到")

    @background
    def test_an_import_goes_on_when_deleting_the_task_is_refused(self) -> None:
        """删除被回绝（目录挪不动，回 409，任务还在原处）：正在比对的导入接着做，不算「任务被删」。"""
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("stays.ris", ris("stays", 4))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        at_the_door, inside, let_it_fail = threading.Event(), threading.Event(), threading.Event()
        real_progress = self.runtime.progress

        def progress(job, task, user_id, phase, percent, **extra):
            if phase == "save":
                at_the_door.set()
            return real_progress(job, task, user_id, phase, percent, **extra)

        def failing_delete(task, data_dir):
            inside.set()
            let_it_fail.wait(PATIENCE)
            raise OSError(13, "the folder cannot be moved")

        answer = {}

        def ask_to_delete():
            answer["delete"] = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())

        with mock.patch.object(self.runtime, "progress", new=progress), \
                mock.patch.object(tasks_mod, "delete_task", new=failing_delete):
            asking = threading.Thread(target=ask_to_delete, daemon=True)
            asking.start()
            self.addCleanup(asking.join, PATIENCE)
            self.addCleanup(let_it_fail.set)
            self.assertTrue(inside.wait(PATIENCE), "the delete never reached the folder")
            gate.release.set()
            self.assertTrue(at_the_door.wait(PATIENCE), "the import never finished matching")
            time.sleep(0.5)  # 比对做完了，导入走到写库之前：删除还没回话，它在这儿等着
            self.assertEqual(self.jobs.outcome_of(job_id), ("running", None), "还没到写库就被停了")
            let_it_fail.set()
            asking.join(PATIENCE)
        self.assertEqual(answer["delete"].status_code, 409, answer["delete"].text)
        self.assertEqual(answer["delete"].json()["detail"]["error_code"], "trash_move_failed")
        self.assertTrue(folder.is_dir(), "the task stays where it is")
        self.assertEqual(self.settled(task_id, job_id)["status"], "done")
        self.assertEqual(len(self.articles(task_id)), 4)

    @background
    def test_an_import_is_not_blamed_on_a_deleted_task_when_a_delete_stays_undecided_for_too_long(self) -> None:
        """删除迟迟没有结果、超过了后台导入愿意等的时间，任务其实还在：这次导入按「任务正在被删除」
        报没做成，不说成「任务被删除时这次导入停了」。"""
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("stays.ris", ris("stays", 4))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        at_the_door = threading.Event()
        real_progress = self.runtime.progress

        def progress(job, task, user_id, phase, percent, **extra):
            if phase == "save":
                at_the_door.set()
            return real_progress(job, task, user_id, phase, percent, **extra)

        with mock.patch.object(self.runtime, "progress", new=progress), \
                mock.patch.object(jobs_mod, "_ASIDE_PATIENCE", 0.3):
            # 删除开始了却一直悬着：任务目录被告知要挪走，迟迟没有下文（目录原样在）
            self.assertTrue(jobs_mod.stand_aside(folder, 0))
            self.addCleanup(jobs_mod.resume, folder)
            gate.release.set()
            self.assertTrue(at_the_door.wait(PATIENCE), "the import never finished matching")
            self.assertTrue(self.jobs.wait_until_idle(PATIENCE), "the import never gave up waiting")
        record = self.settled(task_id, job_id)
        self.assertEqual(record["status"], "failed", record)
        self.assertEqual(record["error"]["status"], 409, record)
        self.assertEqual(record["error"]["body"]["detail"], "任务正在被删除，请稍后重试。", record)
        self.assertNotEqual(record.get("reason"), jobs_mod.TASK_DELETED, "没当成「任务被删」")
        self.assertTrue(folder.is_dir(), "the task stays where it is")
        self.assertEqual(len(self.articles(task_id)), 0)

    @background
    def test_the_files_of_an_import_cut_by_a_delete_go_when_the_task_comes_back(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("legacy_plan")
        job_id = self.start(task_id, [("back.ris", ris("back", 2))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        staged = jobs_mod.uploads_path(folder, job_id)
        self.assertTrue(any(staged.iterdir()), "the received files are kept while the import runs")
        deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        trash = tasks_mod.trash_root(DATA_DIR) / deleted.json()["trash"]
        moved = trash / staged.relative_to(folder)
        self.assertTrue(any(moved.iterdir()), "the files went to the trash with the task")
        os.rename(trash, folder)  # 从回收站恢复回来
        state = self.state(task_id, job_id)
        self.assertEqual(state.status_code, 200, state.text)
        self.assertEqual((state.json()["status"], state.json()["reason"]),
                         ("interrupted", jobs_mod.TASK_DELETED))
        self.assertFalse(staged.exists(), "再读这一次的时候，收下的文件跟着删")

    @background
    @unittest.skipUnless(os.name == "nt", "native Windows open-file semantics")
    def test_delete_succeeds_when_an_import_file_reader_releases_after_one_attempt(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("_parsed")
        job_id = self.start(task_id, [("brief.ris", ris("brief", 2))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        upload = next(jobs_mod.uploads_path(folder, job_id).glob("*.ris"))
        original = os.rename
        attempts = []

        def held_once(src, dst):
            if Path(src) == folder:
                attempts.append(Path(dst))
                if len(attempts) == 1:
                    with upload.open("rb"):
                        return original(src, dst)
            return original(src, dst)

        with mock.patch.object(tasks_mod.os, "rename", new=held_once):
            deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        destination = tasks_mod.trash_root(DATA_DIR) / deleted.json()["trash"]
        self.assertEqual(attempts, [destination, destination])
        # The worker marks itself idle before its last save and upload cleanup.
        finished = threading.Event()
        drop = jobs_mod._drop_uploads

        def after_cleanup(path, record):
            drop(path, record)
            if record["job_id"] == job_id:
                finished.set()

        with mock.patch.object(jobs_mod, "_drop_uploads", new=after_cleanup):
            gate.release.set()
            self.assertTrue(finished.wait(PATIENCE))
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        self.assertFalse(folder.exists())
        self.assertEqual(self.jobs.outcome_of(job_id), ("interrupted", jobs_mod.TASK_DELETED))
        os.rename(destination, folder)
        state = self.state(task_id, job_id).json()
        self.assertEqual((state["status"], state["reason"]), ("interrupted", jobs_mod.TASK_DELETED))
        self.assertEqual(len(self.articles(task_id)), 0)

    @background
    def test_deleting_the_task_during_digest_keeps_the_interruption_after_restore(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("_parsed")
        job_id = self.start(task_id, [("gone.ris", ris("gone", 2))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        staged = jobs_mod.uploads_path(folder, job_id)
        deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(self.jobs.outcome_of(job_id), ("interrupted", jobs_mod.TASK_DELETED))
        with mock.patch.object(jobs_mod, "error_of", wraps=jobs_mod.error_of) as describe:
            gate.release.set()
            self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        self.assertFalse(folder.exists())
        self.assertEqual(self.state(task_id, job_id).status_code, 404)
        os.rename(tasks_mod.trash_root(DATA_DIR) / deleted.json()["trash"], folder)
        state = self.state(task_id, job_id)
        self.assertEqual(state.status_code, 200, state.text)
        record = state.json()
        self.assertEqual((record["status"], record.get("reason"), record.get("error")),
                         ("interrupted", jobs_mod.TASK_DELETED, None))
        self.assertEqual(len(self.articles(task_id)), 0)
        self.assertFalse(staged.exists())
        describe.assert_not_called()

    @background
    def test_the_digest_can_finish_after_the_move_before_the_deletion_is_recorded(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("_parsed")
        job_id = self.start(task_id, [("one.ris", ris("one", 2)), ("two.ris", ris("two", 2))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        forget = self.jobs.forget_task

        def after_move(path):
            self.assertFalse(folder.exists())
            gate.release.set()
            self.assertTrue(self.jobs.wait_until_idle(min(10.0, PATIENCE)))
            forget(path)

        with mock.patch.object(self.jobs, "forget_task", new=after_move):
            deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertTrue(gate.release.is_set())
        self.assertEqual(self.jobs.outcome_of(job_id), ("interrupted", jobs_mod.TASK_DELETED))
        self.assertFalse(folder.exists())

    @background
    def test_a_delete_while_describing_a_parse_error_keeps_the_interruption(self) -> None:
        task_id = self.task()
        gate = Gate()
        self.addCleanup(gate.release.set)
        with mock.patch.object(jobs_mod, "error_of", new=gate.around(jobs_mod.error_of)):
            content = b"this is not a reference manager file\njust some words\n"
            job_id = self.start(task_id, [("broken.ris", content)])
            self.assertTrue(gate.entered.wait(PATIENCE))
            deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
            self.assertEqual(deleted.status_code, 200, deleted.text)
            gate.release.set()
            self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        self.assertEqual(self.jobs.outcome_of(job_id), ("interrupted", jobs_mod.TASK_DELETED))

    @background
    def test_a_missing_upload_of_an_existing_task_is_still_an_error(self) -> None:
        task_id = self.task()
        with mock.patch.object(self.runtime, "_parsed", side_effect=FileNotFoundError("missing upload")):
            job_id = self.start(task_id, [("missing.ris", ris("missing", 2))])
            record = self.settled(task_id, job_id)
        self.assertEqual(record["status"], "failed", record)
        self.assertEqual(record["error"]["status"], 500, record)
        self.assertNotEqual(record.get("reason"), jobs_mod.TASK_DELETED)
        self.assertTrue(self.folder(task_id).is_dir())
        self.assertEqual(len(self.articles(task_id)), 0)

    @background
    def test_a_short_windows_read_does_not_lose_the_last_import_state(self) -> None:
        folder = self.folder(self.task())
        jobs_mod.folder_of(folder).mkdir(exist_ok=True)
        original = Path.replace
        for code in (5, 32, 33):
            with self.subTest(code=code):
                path = jobs_mod.state_path(folder, str(uuid.uuid4()))
                self.assertTrue(jobs_mod._write(path, {"status": "running"}))
                attempts = []

                def replace_once_busy(source, target):
                    if target == path:
                        attempts.append(source)
                        if len(attempts) == 1:
                            error = PermissionError("a reader still has the old file")
                            error.winerror = code
                            raise error
                    return original(source, target)

                final = {"status": "done", "percent": 100}
                with mock.patch.object(Path, "replace", new=replace_once_busy):
                    self.assertTrue(jobs_mod._write(path, final))
                self.assertEqual(len(attempts), 2)
                self.assertEqual(jobs_mod._read(path), final)
                self.assertFalse(attempts[0].exists())

    @background
    def test_a_persistent_refusal_preserves_the_old_state_and_releases_the_task(self) -> None:
        folder = self.folder(self.task())
        path = jobs_mod.state_path(folder, str(uuid.uuid4()))
        path.parent.mkdir(exist_ok=True)
        self.assertTrue(jobs_mod._write(path, {"status": "running"}))
        before = path.read_bytes()
        error = PermissionError("locked")
        error.winerror = 32
        with mock.patch.object(Path, "replace", side_effect=error) as replace, \
                self.assertLogs(jobs_mod.logger, level="WARNING"):
            self.assertFalse(jobs_mod._write(path, {"status": "done"}))
        self.assertGreater(replace.call_count, 1)
        self.assertLessEqual(replace.call_count, 4)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(path.parent.glob("*.tmp")))
        self.addCleanup(jobs_mod.resume, folder)
        self.assertTrue(jobs_mod.stand_aside(folder, 0))

    @background
    def test_an_unrelated_permission_error_is_not_retried(self) -> None:
        folder = self.folder(self.task())
        path = jobs_mod.state_path(folder, str(uuid.uuid4()))
        path.parent.mkdir(exist_ok=True)
        with mock.patch.object(Path, "replace", side_effect=PermissionError("forbidden")) as replace, \
                self.assertLogs(jobs_mod.logger, level="WARNING"):
            self.assertFalse(jobs_mod._write(path, {"status": "done"}))
        replace.assert_called_once()
        self.assertFalse(path.exists())
        self.assertFalse(list(path.parent.glob("*.tmp")))

    def _assert_interrupted_before_forget(self, owner, step, items) -> None:
        """先移走任务，等后台收尾后才登记删除。解析和错误说明都走原来的代码。"""
        task_id = self.task()
        folder = self.folder(task_id)
        gate = Gate()
        self.addCleanup(gate.release.set)
        finished = threading.Event()
        drop = jobs_mod._drop_uploads
        forget = self.jobs.forget_task

        def record_cleanup(path, record):
            try:
                return drop(path, record)
            finally:
                if Path(path) == folder and record["status"] not in UNFINISHED:
                    finished.set()

        def finish_before_forget(path):
            self.assertEqual(Path(path), folder)
            self.assertFalse(folder.exists())
            gate.release.set()
            # idle 在最后一次保存和清理之前，不能在那时就把目录放回来。
            self.assertTrue(finished.wait(min(10.0, PATIENCE)))
            forget(path)

        with (mock.patch.object(owner, step, new=gate.around(getattr(owner, step))),
              mock.patch.object(self.jobs, "forget_task", new=finish_before_forget),
              mock.patch.object(jobs_mod, "_drop_uploads", new=record_cleanup),
              mock.patch.object(jobs_mod, "error_of", wraps=jobs_mod.error_of) as describe):
            job_id = self.start(task_id, items)
            self.assertTrue(gate.entered.wait(PATIENCE))
            self.assertEqual(self.jobs.outcome_of(job_id)[0], "running")
            staged = jobs_mod.uploads_path(folder, job_id)
            self.assertGreaterEqual(len(list(staged.iterdir())), len(items))
            deleted = self.client.delete(f"/api/tasks/{task_id}", headers=self.auth())
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertTrue(finished.is_set())
        self.assertFalse(folder.exists())
        self.assertEqual(self.state(task_id, job_id).status_code, 404)
        response = self.client.get("/api/import-jobs?since=2000-01-01", headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)
        notices = [row["status"] for row in response.json()["jobs"] if row["job_id"] == job_id]
        os.rename(tasks_mod.trash_root(DATA_DIR) / deleted.json()["trash"], folder)
        state = self.state(task_id, job_id)
        self.assertEqual(state.status_code, 200, state.text)
        record = state.json()
        self.assertEqual((record["status"], record.get("reason"), record.get("error"), notices),
                         ("interrupted", jobs_mod.TASK_DELETED, None, []))
        self.assertEqual(len(self.articles(task_id)), 0)
        self.assertFalse(staged.exists())
        if step == "parse_file":
            describe.assert_not_called()

    @background
    def test_parsing_a_single_file_after_the_move_keeps_the_interruption(self) -> None:
        self._assert_interrupted_before_forget(main_mod, "parse_file", [("one.ris", ris("one", 3))])

    @background
    def test_parsing_a_batch_after_the_move_keeps_the_interruption(self) -> None:
        items = [("one.ris", ris("one", 3)), ("two.ris", ris("two", 3))]
        self._assert_interrupted_before_forget(main_mod, "parse_file", items)

    @background
    def test_a_move_while_preparing_the_error_keeps_the_interruption(self) -> None:
        content = b"this is not a reference manager file\njust some words\n"
        self._assert_interrupted_before_forget(jobs_mod, "error_of", [("bad.ris", content)])

    @background
    def test_files_left_by_an_ended_import_are_dropped_when_it_is_read(self) -> None:
        """文件里写着的一次已经结束的导入，收下的文件还在（恢复回来的，或者当初没删掉的）：
        启动时扫到、页面读到，都删。"""
        task_id = self.task()
        folder = self.folder(task_id)
        cases = ((jobs_mod.INTERRUPTED, jobs_mod.TASK_DELETED, "the startup scan"),
                 (jobs_mod.RUNNING, None, "the status request"))
        for written, reason, where in cases:
            job_id = str(uuid.uuid4())
            staged = jobs_mod.uploads_path(folder, job_id)
            staged.mkdir(parents=True)
            (staged / "0_left.ris").write_bytes(ris("left", 1))
            record = {"job_id": job_id, "task_id": task_id, "user_id": str(self.users[0]["user_id"]),
                      "status": written, "reason": reason, "files": [], "batch": False,
                      "created_at": "2026-12-11T00:00:00.000+00:00"}
            self.assertTrue(jobs_mod._write(jobs_mod.state_path(folder, job_id), record))
            if written == jobs_mod.INTERRUPTED:
                jobs_mod.interrupted_by_restart(tasks_mod.tasks_root(DATA_DIR))
            else:
                answer = self.state(task_id, job_id)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual((answer.json()["status"], answer.json()["reason"]),
                                 ("interrupted", jobs_mod.SERVER_RESTARTED))
            self.assertFalse(staged.exists(), f"dropped by {where}")

    @background
    def test_only_the_last_twenty_ended_imports_of_a_task_are_kept(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        first = self.start(task_id, [("first.ris", ris("first", 1))])
        self.assertEqual(self.settled(task_id, first)["status"], "done")
        (jobs_mod.folder_of(folder) / "keepme.txt").write_text("not ours", encoding="utf-8")
        later = []
        for index in range(21):
            job_id = self.start(task_id, [(f"more{index}.ris", ris(f"more{index}", 1))])
            self.assertEqual(self.settled(task_id, job_id)["status"], "done")
            later.append(job_id)
        self.assertEqual(sorted(path.stem for path in jobs_mod.folder_of(folder).glob("*.json")),
                         sorted(later), "the newest twenty plus the one that just ended; the first one is dropped")
        self.assertTrue((jobs_mod.folder_of(folder) / "keepme.txt").is_file(), "a file that is not ours stays")
        self.assertEqual(self.state(task_id, first).status_code, 404)
        self.assertEqual(self.state(task_id, later[0]).json()["status"], "done")
        self.assertEqual(sorted(row["job_id"] for row in self.listed(task_id)), sorted(later[1:]),
                         "the page is shown the newest twenty")

    @background
    def test_a_job_left_running_by_the_previous_process_is_reported_as_interrupted(self) -> None:
        task_id = self.task()
        folder = self.folder(task_id)
        gate = self.park("process")
        job_id = self.start(task_id, [("restart.ris", ris("restart", 3))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        self.assertTrue(jobs_mod.uploads_path(folder, job_id).is_dir())
        self.assertEqual(self.state(task_id, job_id).json()["status"], "running")
        # 重启：新进程的内存里什么都没有，启动时把上一个进程没做完的标成「已中断」。
        self.jobs.forget(job_id)
        root = tasks_mod.tasks_root(DATA_DIR)
        self.assertGreaterEqual(jobs_mod.interrupted_by_restart(root), 1)
        response = self.state(task_id, job_id)
        self.assertEqual(response.status_code, 200, response.text)
        state = response.json()
        self.assertEqual((state["status"], state["reason"]), ("interrupted", jobs_mod.SERVER_RESTARTED))
        self.assertIsNone(state["result"])
        self.assertFalse(jobs_mod.uploads_path(folder, job_id).exists(), "the files go with it")
        self.assertEqual(self.listed(task_id)[0]["job_id"], job_id)
        # 再扫一次：这一次已经标过，不再算。
        self.assertEqual(jobs_mod.interrupted_by_restart(root), 0)
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        after = self.state(task_id, job_id).json()
        self.assertEqual((after["status"], after["reason"]), ("interrupted", jobs_mod.SERVER_RESTARTED))

    @background
    def test_a_queued_import_of_a_deleted_task_never_starts(self) -> None:
        task_id = self.task()
        gate = self.park("process")
        running = self.start(task_id, [("running.ris", ris("running", 2))])
        self.assertTrue(gate.entered.wait(PATIENCE))
        queued = self.start(task_id, [("queued.ris", ris("queued", 2))])
        self.assertEqual(self.client.delete(f"/api/tasks/{task_id}", headers=self.auth()).status_code, 200)
        gate.release.set()
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE))
        self.assertEqual(self.jobs.outcome_of(running), ("interrupted", jobs_mod.TASK_DELETED))
        self.assertEqual(self.jobs.outcome_of(queued), ("interrupted", jobs_mod.TASK_DELETED))
        self.assertEqual(gate.calls, 1, "the queued import must never reach the pipeline")

    @background
    def test_only_the_user_who_started_the_import_sees_it(self) -> None:
        task_id = self.task()
        job_id = self.start(task_id, [("mine.ris", ris("mine", 2))])
        self.assertEqual(self.settled(task_id, job_id)["status"], "done")
        state = self.state(task_id, job_id).json()
        self.assertNotIn("user_id", state)
        self.assertNotIn("user_id", json.dumps(self.listed(task_id)))
        other = self.state(task_id, job_id, index=1)
        self.assertIn(other.status_code, (403, 404), other.text)

    @background
    def test_a_job_of_another_task_is_not_found_under_this_task(self) -> None:
        """拿任务 A 的导入号到任务 B 的地址上去查：同一个人也不给，那不是这个任务的导入。"""
        mine, other = self.task(), self.task()
        job_id = self.start(mine, [("mine.ris", ris("mine", 2))])
        self.assertEqual(self.settled(mine, job_id)["status"], "done")
        answer = self.state(other, job_id)
        self.assertEqual(answer.status_code, 404, answer.text)
        self.assertEqual(self.listed(other), [])
        self.assertEqual(self.state(mine, job_id).json()["status"], "done", "自己的那个任务里照旧看得到")


class SyncImportStaysTests(ImportJobCases):
    """老页面（不带字段）和关着的开关：还是原来的同步做法，回答和原来一样。"""

    def test_without_the_field_the_answer_is_the_sync_one_and_no_job_is_kept(self) -> None:
        task_id = self.task()
        answer = self.upload(task_id, [("sync.ris", ris("sync", 5))])
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json()["n_imported"], 5)
        self.assertNotIn("job_id", answer.json())
        self.assertEqual(self.listed(task_id), [])
        self.assertFalse(jobs_mod.folder_of(self.folder(task_id)).exists())

    def test_with_the_switch_off_the_field_still_means_the_sync_way(self) -> None:
        plain_task, asked_task = self.task(), self.task()
        content = ris("off", 6)
        plain = self.sync(plain_task, [("off.ris", content)])
        with mock.patch.object(runtime_switches, "IMPORT_IN_BACKGROUND", False):
            asked = self.upload(asked_task, [("off.ris", content)], background_way=True)
            self.assertEqual(asked.status_code, 200, asked.text)
            self.assertEqual(self.listed(asked_task), [])
            self.assertFalse(jobs_mod.folder_of(self.folder(asked_task)).exists())
        self.assertEqual(sorted(asked.json()), sorted(plain))
        self.assertEqual(same_everywhere(asked.json()), same_everywhere(plain))
        self.assertEqual(self.articles(asked_task), self.articles(plain_task))

    def test_the_field_set_to_false_is_the_sync_way(self) -> None:
        task_id = self.task()
        answer = self.upload(task_id, [("no.ris", ris("no", 2))], background_way=False)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(self.listed(task_id), [])


if __name__ == "__main__":
    unittest.main()
