# -*- coding: utf-8 -*-
"""团队共评页面的开关：``/api/runtime`` 报 ``team_rob_page``。

开关只管页面。这里钉住：

- 环境变量 ``REVIEWFLOW_TEAM_ROB_PAGE=off`` 只关它；总开关 ``REVIEWFLOW_FAST_PATHS=off``
  也关得掉，而且总开关在前；
- ``/api/runtime`` 的回答里这一项跟着开关走；关着时回答的其余各项不变；
- 关着时共评的接口照常能调（个人任务上目录接口的回答，开关开、关一字不差）。
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_team_rob_page_")
unittest.addModuleCleanup(fixture.cleanup)
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402

RUNTIME_ITEMS = ("version", "mode", "storage", "restart_supported", "instance_id",
                 "decision_save_in_background", "decision_batch_submit", "activated_copies_not_stored",
                 "article_tags", "library_compaction", "coding_review_page")


class TeamRobPageSwitchTests(unittest.TestCase):
    def test_the_switch_only_governs_the_page(self):
        switches = importlib.import_module("coscreen.runtime_switches")
        names = ("REVIEWFLOW_FAST_PATHS", "REVIEWFLOW_TEAM_ROB_PAGE")
        saved = {name: os.environ.get(name) for name in names}
        try:
            for name in names:
                os.environ.pop(name, None)
            importlib.reload(switches)
            self.assertTrue(switches.TEAM_ROB_PAGE)
            os.environ["REVIEWFLOW_TEAM_ROB_PAGE"] = "off"
            importlib.reload(switches)
            self.assertFalse(switches.TEAM_ROB_PAGE)
            os.environ["REVIEWFLOW_TEAM_ROB_PAGE"] = "on"
            os.environ["REVIEWFLOW_FAST_PATHS"] = "off"
            importlib.reload(switches)
            self.assertFalse(switches.TEAM_ROB_PAGE, "the master switch comes first")
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            importlib.reload(switches)
        for batch in (False, True):
            for pdf in (False, True):
                with self.subTest(import_review=batch, pdfcraft=pdf), mock.patch.multiple(
                        switches, IMPORT_AI_BATCH_REVIEW=batch, PDFCRAFT=pdf):
                    with mock.patch.object(switches, "TEAM_ROB_PAGE", False):
                        off = main_mod.runtime()
                    with mock.patch.object(switches, "TEAM_ROB_PAGE", True):
                        on = main_mod.runtime()
                    self.assertIs(off["team_rob_page"], False)
                    self.assertIs(on["team_rob_page"], True)
                    expected = (*RUNTIME_ITEMS,
                                *(("import_ai_batch_review",) if batch else ()),
                                *(("pdfcraft",) if pdf else ()),
                                "team_rob_page",
                                *(("arbitration_hub",) if switches.ARBITRATION_HUB else ()))
                    self.assertEqual(tuple(on), expected)
                    self.assertEqual(tuple(off), expected)
                    self.assertEqual(off, {**on, "team_rob_page": False})
                    for key, enabled in (("import_ai_batch_review", batch), ("pdfcraft", pdf)):
                        if enabled:
                            self.assertIs(on[key], True)

    def test_the_shared_review_routes_answer_while_the_switch_is_off(self):
        switches = importlib.import_module("coscreen.runtime_switches")
        with TestClient(main_mod.app) as client:
            user = auth_mod.create_user("team-rob-page-" + os.urandom(4).hex(), "Team-Rob-Page-2026!")
            headers = {"Authorization": "Bearer " + auth_mod.create_access_token(
                user["id"], user["username"])}
            made = client.post("/api/tasks", headers=headers, json={"name": "team-rob-page-switch"})
            self.assertEqual(made.status_code, 201, made.text)
            base = "/api/tasks/" + made.json()["task_id"]
            answers = []
            for enabled in (False, True):
                with self.subTest(switch=enabled), mock.patch.object(switches, "TEAM_ROB_PAGE", enabled):
                    # 目录接口只读：个人任务上它怎么回答，开关开、关是同一句（状态码、回答的字节）。
                    catalog = client.get(base + "/analysis/risk-of-bias/v2/shared/catalog", headers=headers)
                    answers.append((catalog.status_code, catalog.text))
            self.assertEqual(answers[0], answers[1])


if __name__ == "__main__":
    unittest.main()
