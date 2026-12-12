# -*- coding: utf-8 -*-
"""无人调用接口清理的钉子：被移除的接口不再出现在应用接口清单里。

每份清理任务往 ``REMOVED_ROUTES`` 里加自己删掉的（方法 + 路径），并往
``ADJACENT_ROUTES`` 里点名同一段里仍在的相邻接口（必须保留在清单中，
防止误删相邻路由）。清单与 ``docs/openapi.json`` 一同维护。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

fixture = tempfile.TemporaryDirectory(prefix="rf_218_removed_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend.main import app  # noqa: E402

#: 已移除的接口（方法 + 路径）：清单必须与 docs/openapi.json 同步维护。
REMOVED_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/analysis/effect-estimators"),
    ("GET", "/api/tasks/{task_id}/analysis/effects/versions"),
    ("POST", "/api/tasks/{task_id}/analysis/effects/hedges-g"),
    ("GET", "/api/tasks/{task_id}/analysis/effects/moderators"),
    ("PUT", "/api/tasks/{task_id}/analysis/effects/{result_id}/moderators"),
    ("GET", "/api/tasks/{task_id}/analysis/effects/designs"),
    ("GET", "/api/analysis/risk-of-bias/mappings"),
    ("GET", "/api/prisma/form"),
    ("POST", "/api/tasks/{task_id}/living-review/import-update"),
]

#: 同一段里必须仍在的相邻接口（含本次核实页面在用、刻意保留的两条）。
ADJACENT_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/tasks/{task_id}/analysis/effects"),
    ("POST", "/api/tasks/{task_id}/analysis/calculate"),
    ("PUT", "/api/tasks/{task_id}/analysis/effects/{result_id}/design"),
    ("GET", "/api/tasks/{task_id}/analysis/risk-of-bias"),
    ("GET", "/api/tasks/{task_id}/analysis/risk-of-bias/v2"),
    ("POST", "/api/prisma/generate"),
    ("GET", "/api/tasks/{task_id}/report-evidence"),
    ("GET", "/api/tasks/{task_id}/report-evidence/export"),
    ("GET", "/api/tasks/{task_id}/living-review/history"),
]


class RemovedRoutePinTests(unittest.TestCase):
    """应用接口清单里：被移除的路由一条都不在，相邻路由一条都不少。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _paths(self) -> dict:
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()["paths"]

    def test_removed_routes_are_no_longer_offered(self):
        paths = self._paths()
        for method, path in REMOVED_ROUTES:
            self.assertNotIn(path, paths,
                             f"{method} {path} must not be offered any more")

    def test_adjacent_routes_are_still_offered(self):
        paths = self._paths()
        for method, path in ADJACENT_ROUTES:
            self.assertIn(path, paths, f"{method} {path} must stay offered")
            self.assertIn(method.lower(), paths[path],
                          f"{method} {path} must keep its {method} operation")
