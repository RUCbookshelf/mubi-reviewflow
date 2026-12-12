"""The import notice above the task page and the import page card tell the same
stage and the same percentage at the same moment, and the percentage never
steps back while one import runs.

The notice reads ``GET /api/import-jobs``; the card reads
``GET /api/tasks/{id}/import-jobs/{job_id}``. Every tick the pipeline reports
goes through ``main._set_import_progress``: it first notes the tick in the
job's memory record (the notice's only source) and then keeps it in the
progress file (which the card merges on top of memory). A tick reported from
any other thread was dropped from memory, so the notice fell behind the card
until the next tick came from the pipeline, and the card could step back to
the lower percentage memory still held.

Here one real background import runs through the routes; while the pipeline is
held at a known point, a tick is reported from another thread (as the receive
step does), and both answers are taken through the real routes after it.
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_import_progress_agreement_")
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
PATIENCE = float(os.environ.get("RF_IMPORT_BG_PATIENCE", "120"))


def ris(tag: str, count: int, *, start: int = 0) -> bytes:
    rows = []
    for index in range(start, start + count):
        rows.append(f"TY  - JOUR\nTI  - Progress agreement {tag} study {index}\n"
                    f"AU  - Author {tag}\nPY  - 202{index % 8 + 1}\nER  - \n\n")
    return "".join(rows).encode("utf-8")


class Gate:
    """把管线里的某一步换成「到了先停在这儿，放了再往下走」。"""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def around(self, step):
        def wrapped(*args, **kwargs):
            self.entered.set()
            assert self.release.wait(PATIENCE), "the step was never released"
            return step(*args, **kwargs)
        return wrapped


class ProgressAgreementTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        user = auth_mod.create_user(f"importagree{uuid.uuid4().hex[:6]}@example.test", "Import-2026!")
        cls.user = {"user_id": user["id"], "username": user["username"],
                    "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls.runtime = app.state.review_imports
        cls.jobs = main_mod.import_jobs

    @classmethod
    def tearDownClass(cls):
        cls.jobs.wait_until_idle(PATIENCE)
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    def setUp(self):
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE), "an earlier import is still running")

    def auth(self):
        return {"Authorization": "Bearer " + self.user["token"]}

    def task(self) -> str:
        response = self.client.post("/api/tasks", json={"name": f"progress-agreement-{uuid.uuid4().hex[:8]}"},
                                    headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def folder(self, task_id: str) -> Path:
        return tasks_mod.find_task(task_id, DATA_DIR).dir

    def start(self, task_id: str, content: bytes) -> str:
        response = self.client.post(f"/api/tasks/{task_id}/import", headers=self.auth(),
                                    data={"job_id": str(uuid.uuid4()), "in_background": "true"},
                                    files=[("file", ("agreement.ris", content, "text/plain"))])
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["job_id"]

    def notice(self) -> dict:
        """上方那一行的数据源：``GET /api/import-jobs``。"""
        rows = self.client.get("/api/import-jobs", headers=self.auth()).json()["jobs"]
        return rows[0] if rows else {}

    def card(self, task_id: str, job_id: str) -> dict:
        """导入页卡片的回答：``GET /api/tasks/{id}/import-jobs/{job_id}``。"""
        response = self.client.get(f"/api/tasks/{task_id}/import-jobs/{job_id}", headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def agree(self, task_id: str, job_id: str, *, at_least: int | None = None) -> None:
        """同一时刻的两个回答：阶段、百分比一致；百分比不低于先前见过的值。"""
        card, notice = self.card(task_id, job_id), self.notice()
        self.assertEqual(card["job_id"], job_id, card)
        self.assertEqual(notice.get("job_id"), job_id, notice)
        self.assertEqual((notice["phase"], notice["percent"]), (card["phase"], card["percent"]),
                         f"the notice above the page and the card disagree: {notice} vs {card}")
        if at_least is not None:
            self.assertGreaterEqual(card["percent"], at_least, card)
            self.assertGreaterEqual(notice["percent"], at_least, notice)

    def report_from_outside(self, task_id: str, job_id: str, phase: str, percent: int) -> None:
        """后台线程之外报的一笔进度（收文件那一步就是这么报的）。"""
        record = self.jobs.get(self.folder(task_id), job_id)
        self.assertIsNotNone(record)
        main_mod._set_import_progress(record["progress_id"], task_id, record["user_id"], phase, percent)

    @background
    def test_the_notice_and_the_card_tell_the_same_stage_and_percentage(self) -> None:
        task_id = self.task()
        gate = Gate()
        self.addCleanup(gate.release.set)
        patched = mock.patch.object(self.runtime, "fuzzy_progress", new=gate.around(self.runtime.fuzzy_progress))
        with patched:
            job_id = self.start(task_id, ris("agree", 40))
            self.assertTrue(gate.entered.wait(PATIENCE), "matching never began")
            # 管线停着；此刻两个回答都来自内存里的 fuzzy/10。
            self.agree(task_id, job_id)
            # 后台线程之外报的一笔（文件收下了，内存里没人记它）：两个回答必须同样看到它。
            self.report_from_outside(task_id, job_id, "fuzzy", 60)
            self.agree(task_id, job_id, at_least=60)
            gate.release.set()
        state = self.settled(task_id, job_id)
        self.assertEqual(state["status"], "done", state)

    @background
    def test_the_percentage_never_steps_back_while_one_import_runs(self) -> None:
        task_id = self.task()
        gate = Gate()
        self.addCleanup(gate.release.set)
        patched = mock.patch.object(self.runtime, "fuzzy_progress", new=gate.around(self.runtime.fuzzy_progress))
        with patched:
            job_id = self.start(task_id, ris("stepback", 40))
            self.assertTrue(gate.entered.wait(PATIENCE), "matching never began")
            self.report_from_outside(task_id, job_id, "fuzzy", 60)
            self.agree(task_id, job_id, at_least=60)
            # 进度打点自己会报出更小的百分数（新一轮比对从 10 重新起、_exact 层又报 10）：
            # 记下的那一份不得跟着退回去。
            self.report_from_outside(task_id, job_id, "fuzzy", 45)
            self.agree(task_id, job_id, at_least=60)
            # 放开管线：后面管线的百分比谁也不能把已见过的 60 踩回去。
            gate.release.set()
        seen = {"notice": 60, "card": 60}
        deadline = time.monotonic() + PATIENCE
        while time.monotonic() < deadline:
            card, notice = self.card(task_id, job_id), self.notice()
            if notice.get("job_id") == job_id and notice["status"] in UNFINISHED:
                self.assertGreaterEqual(notice["percent"], seen["notice"], notice)
                seen["notice"] = notice["percent"]
            self.assertGreaterEqual(card["percent"], seen["card"], card)
            seen["card"] = card["percent"]
            if card["status"] not in UNFINISHED:
                break
            time.sleep(0.05)
        self.assertEqual(self.card(task_id, job_id)["status"], "done")

    def settled(self, task_id: str, job_id: str) -> dict:
        deadline = time.monotonic() + PATIENCE
        while time.monotonic() < deadline:
            state = self.card(task_id, job_id)
            if state["status"] not in UNFINISHED:
                return state
            time.sleep(0.05)
        self.fail(f"import {job_id} did not settle")


if __name__ == "__main__":
    unittest.main()
