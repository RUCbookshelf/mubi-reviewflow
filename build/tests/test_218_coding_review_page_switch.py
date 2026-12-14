# -*- coding: utf-8 -*-
"""编码核对台页面的开关：``/api/runtime`` 报 ``coding_review_page``。

开关只管页面。这里钉住：

- 环境变量 ``REVIEWFLOW_CODING_REVIEW_PAGE=off`` 只关它；总开关 ``REVIEWFLOW_FAST_PATHS=off``
  也关得掉，而且总开关在前；
- ``/api/runtime`` 的回答里这一项跟着开关走；关着时回答的其余各项不变；
- 关着时核对台自己的接口照常能调（入口判定接口对个人任务照常回答，说这不是团队任务）。
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_coding_review_page_")
unittest.addModuleCleanup(fixture.cleanup)
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402


class CodingReviewPageSwitchTests(unittest.TestCase):
    def test_the_switch_only_governs_the_page(self):
        switches = importlib.import_module("coscreen.runtime_switches")
        names = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_CODING_REVIEW_PAGE")
        saved = {name: os.environ.get(name) for name in names}
        try:
            for name in names:
                os.environ.pop(name, None)
            importlib.reload(switches)
            self.assertTrue(switches.CODING_REVIEW_PAGE)
            os.environ["REVIEWFLOW_CODING_REVIEW_PAGE"] = "off"
            importlib.reload(switches)
            self.assertFalse(switches.CODING_REVIEW_PAGE)
            os.environ["REVIEWFLOW_CODING_REVIEW_PAGE"] = "on"
            os.environ["REVIEWFLOW_FAST_PATHS"] = "off"
            importlib.reload(switches)
            self.assertFalse(switches.CODING_REVIEW_PAGE, "the master switch comes first")
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            importlib.reload(switches)
        with mock.patch.object(switches, "CODING_REVIEW_PAGE", False):
            off = main_mod.runtime()
        with mock.patch.object(switches, "CODING_REVIEW_PAGE", True):
            on = main_mod.runtime()
        self.assertIs(off["coding_review_page"], False)
        self.assertIs(on["coding_review_page"], True)
        # 关掉只少这一项的值：回答的其余各项一样。
        self.assertEqual({key: value for key, value in off.items() if key != "coding_review_page"},
                         {key: value for key, value in on.items() if key != "coding_review_page"})
        for name in ("decision_save_in_background", "decision_batch_submit", "article_tags",
                     "library_compaction", "coding_review_page"):
            self.assertIn(name, on, "/api/runtime reports " + name)

    def test_the_review_routes_answer_while_the_switch_is_off(self):
        switches = importlib.import_module("coscreen.runtime_switches")
        with TestClient(main_mod.app) as client:
            user = auth_mod.create_user("review-page-" + os.urandom(4).hex(), "Review-Page-2026!")
            headers = {"Authorization": "Bearer " + auth_mod.create_access_token(
                user["id"], user["username"])}
            made = client.post("/api/tasks", headers=headers, json={"name": "review-page-switch"})
            self.assertEqual(made.status_code, 201, made.text)
            base = "/api/tasks/" + made.json()["task_id"]
            for enabled in (False, True):
                with self.subTest(switch=enabled), mock.patch.object(switches, "CODING_REVIEW_PAGE", enabled):
                    # 入口判定：个人任务上照常回答，并说这不是团队任务（页面据此不给入口）。
                    verdict = client.get(base + "/coding/review/access", headers=headers)
                    self.assertEqual(verdict.status_code, 200, verdict.text)
                    self.assertIs(verdict.json()["team"], False)
                    self.assertIs(verdict.json()["can_open"], True)
                    # 取数只限团队任务：开、关都是同一句拒绝，不因为开关变成另一种回答。
                    snapshot = client.post(base + "/coding/review/snapshot", headers=headers, json={})
                    self.assertEqual(snapshot.status_code, 400, snapshot.text)


if __name__ == "__main__":
    unittest.main()
