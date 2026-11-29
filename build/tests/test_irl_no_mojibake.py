# -*- coding: utf-8 -*-
"""IRL-1 B3b-2 整改 R1｜编码闸门 + 用户可见指引原文钉子。

三件事（全部真实读源码/真实 HTTP，不做静态替身）：

1. **mojibake 闸门**：扫 `custom_backend/`、`coscreen/`、`build/scripts/`
   下全部 `.py`，断言不出现「Latin-1 区字母（U+00C0–U+00FF）后紧跟 C1 控制
   字符（U+0080–U+00BF）」。判据与主控工具 `mojibake_scan.py` 逐字一致：
   正常文本不会出现 C1 控制字符（`Åström`/`café` 只是字母相连），所以不会误报。
   这是 M-1（`_SAME_REPORT_GUIDANCE` 双重编码）的永久闸门。
2. **409 指引原文**：走真实 HTTP 取 `same_report_cross_study`，断言
   `params.guidance` 是可读中文（不是 mojibake，且与模块常量逐字相等）。
3. **本阶段新增的用户可见指引文案**各钉一条原文用例
   （`_SAME_REPORT_GUIDANCE`、`_DEPENDENT_INPUTS_GUIDANCE`）。

运行：``pytest build/tests/test_irl_no_mojibake.py -q``。
"""
from __future__ import annotations

import gc
import os
import re
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_nomoji_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import review_analysis as analysis  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen.models import Article  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

#: 判据与主控 `D:/reviewflow-test-workspace/tools/mojibake_scan.py` 逐字一致。
MOJIBAKE_RE = re.compile("[\u00c0-\u00ff][\u0080-\u00bf]")

SCAN_DIRS = ("custom_backend", "coscreen", "build/scripts")


def tearDownModule():
    _FIXTURE.cleanup()


class MojibakeGateTests(unittest.TestCase):

    def test_no_double_encoded_text_in_source(self):
        """M-1 永久闸门：三个目录下全部 .py 无双重编码文本。"""
        hits: list[str] = []
        scanned = 0
        for sub in SCAN_DIRS:
            for path in sorted((REPO / sub).rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                scanned += 1
                text = path.read_text(encoding="utf-8")
                for number, line in enumerate(text.split("\n"), 1):
                    if MOJIBAKE_RE.search(line):
                        hits.append(f"{path.relative_to(REPO)}:{number}: "
                                    f"{line.strip()[:110]}")
        self.assertEqual(hits, [], "发现双重编码（mojibake）行：\n" + "\n".join(hits))
        self.assertGreaterEqual(scanned, 100, "扫描面过小，闸门可能失效")

    def test_detector_actually_catches_known_mojibake(self):
        """闸门自检：已知 mojibake 样本必须被同一正则命中（不误报正常文本）。"""
        bad = "该报告".encode("utf-8").decode("latin-1")
        self.assertTrue(MOJIBAKE_RE.search('GUIDANCE = "%s"' % bad))
        for good in ("GUIDANCE = \"该报告对这两项研究都声明了\"",
                     "name = 'Åström'", "city = 'café'", "x = 'αβγ'"):
            self.assertIsNone(MOJIBAKE_RE.search(good), good)


class GuidanceTextTests(unittest.TestCase):
    """用户可见指引文案的原文钉子（真实常量 + 真实 409 响应）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.users = {}
        for name in ("mojiowner", "mojimember"):
            user = auth_mod.create_user(name + "-" + uuid.uuid4().hex[:5],
                                        "IRL1-Moji-2026")
            cls.users[name] = {
                "user_id": user["id"], "username": user["username"],
                "token": auth_mod.create_access_token(user["id"], user["username"])}
        cls.headers = {"Authorization": "Bearer " + cls.users["mojiowner"]["token"]}
        cls.task_id = cls.client.post(
            "/api/tasks", json={"name": "moji-" + uuid.uuid4().hex[:6]},
            headers=cls.headers).json()["task_id"]
        cls.info = tasks_mod.find_task(cls.task_id, main_mod.DATA_DIR)
        cls.db = Path(cls.info.dir) / (
            tasks_mod.slugify_screener(cls.users["mojiowner"]["username"]) + ".db")
        db_mod.init_db(cls.db)
        db_mod.upsert_articles(cls.db, [Article(zotero_key=k, title=f"Report {k}")
                                        for k in ("R1", "R2")], [])
        cls.base = f"/api/tasks/{cls.task_id}"
        # 同一报告挂两个研究、各一选中效应 → 守卫 (a) 的 409。
        analysis.save_study(cls.db, "S1", "Study 1", ["R1"])
        analysis.save_study(cls.db, "S2", "Sub-study 2", ["R1"])
        analysis.save_effect(cls.db, "S1", "A vs B", "pain", "12w", "MD", 0.2, 0.1, "R1")
        variant = analysis.save_effect(cls.db, "S2", "A vs B", "pain", "12w",
                                       "MD", 0.62, 0.24, "R1", append=True)
        analysis.select_effect(cls.db, variant)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def test_same_report_guidance_constant_is_readable_chinese(self):
        """`_SAME_REPORT_GUIDANCE` 必须原始可读（M-1 的直接钉子）。"""
        text = main_mod._SAME_REPORT_GUIDANCE
        self.assertIsInstance(text, str)
        self.assertIn("该报告", text)
        self.assertIn("sample_scope.independence=independent", text)
        self.assertIsNone(MOJIBAKE_RE.search(text), "指引常量仍是 mojibake")
        # 与重新编码的 mojibake 形态逐字不同（旧 bug 的字节形态）。
        self.assertNotEqual(text, "该报告".encode("utf-8").decode("latin-1"))

    def test_dependent_inputs_guidance_constant_is_readable_chinese(self):
        text = main_mod._DEPENDENT_INPUTS_GUIDANCE
        self.assertIn("把相互关联的报告归到同一项研究", text)
        self.assertIn("dependent GLS / 多水平 REML", text)
        self.assertIsNone(MOJIBAKE_RE.search(text), "指引常量仍是 mojibake")

    def test_http_409_guidance_is_verbatim_utf8(self):
        """真实 HTTP：409 `same_report_cross_study` 的 guidance 逐字是可读中文。"""
        response = self.client.get(
            self.base + "/analysis/synthesis", headers=self.headers,
            params={"comparison": "A vs B", "outcome": "pain", "timepoint": "12w",
                    "measure": "MD", "model": "random", "ci_method": "normal"})
        self.assertEqual(response.status_code, 409, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "same_report_cross_study")
        guidance = detail["params"]["guidance"]
        self.assertEqual(guidance, main_mod._SAME_REPORT_GUIDANCE,
                         "409 的 guidance 必须与模块常量逐字相等")
        self.assertIsNone(MOJIBAKE_RE.search(guidance),
                          "409 guidance 是 mojibake：%r" % (guidance,))


if __name__ == "__main__":
    unittest.main()
