# -*- coding: utf-8 -*-
"""决定列表「没变就不再重取」的后端一半：回话带版本号，请求带上一次的版本号。

两条「全部决定」接口（初筛 ``GET /decisions``、复筛 ``GET /stage2/decisions``）：

- 回话多一项 ``version``：这间筛选员库的票版本账本计数牌（两张决定表合用，
  每被写一次就加一）。账本读不出来时它是 null，其余照旧；
- 请求可带 ``since``＝上一次拿到的版本号：相等就不再回决定行（total 照实给），
  不相等或没带就照旧回整份；``since`` 不是整数由接口层照常回 422；
- 每一种写入都让版本号变：页面存（两个阶段各一）、原样再存一次、撤销、
  回导 CSV、二分类重置删掉「也许」、不经程序直接改库（改一行、删一行各一）；
- 这些不变：只读一百遍、改的是别的任务、导入新文献；
- 开关 ``DECISIONS_VERSION`` 关着：回话没有 ``version``，带 ``since`` 也照旧整份。

任务由 ``_open_reads_common`` 走真实接口搭出来。文件不固定运行模式：直接跑是
个人（桌面）模式主线，``REVIEWFLOW_MODE=server`` 下跑同一份是服务器模式主线。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_decisions_version_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

import _open_reads_common as common  # noqa: E402

ROUTES = {"screen": "/decisions", "fulltext": "/stage2/decisions"}


class DecisionsVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from coscreen import runtime_switches
        from custom_backend import main as main_mod

        cls.main_mod = main_mod
        cls.runtime_switches = runtime_switches
        cls.client = TestClient(main_mod.app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.personal = common.PersonalTask(common.Builder(cls.client), label="decver")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    # -- 帮手 ------------------------------------------------------------

    def answer(self, stage, *, since=None):
        params = {} if since is None else {"since": str(since)}
        response = self.client.get(self.personal.base + ROUTES[stage], params=params,
                                   headers=self.personal.owner.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def version(self, stage="screen"):
        data = self.answer(stage)
        self.assertIn("version", data, data)
        self.assertIsInstance(data["version"], int)
        return data["version"]

    def minimal_task(self, label):
        """另一个合成任务：一个账号、一篇文献、一条决定。"""
        builder = common.Builder(self.client)
        owner = builder.actor(label)
        _, base, library = builder.new_task(owner, label)
        builder.import_reports(owner, base, f"{label}.ris", common.SINGLE)
        response = builder.decide(owner, base, "N1", "exclude")
        self.assertEqual(response.status_code, 200, response.text)
        return builder, owner, base, library

    # -- 1. 回话里带一个版本号 -------------------------------------------

    def test_both_lists_carry_the_library_version(self):
        for stage in ROUTES:
            self.assertIsInstance(self.version(stage), int, stage)

    def test_unreadable_ledger_answers_version_null(self):
        plain = self.answer("screen")
        with mock.patch("coscreen.team_vote_ledger.ledger_state",
                        side_effect=RuntimeError("ledger read failed")):
            data = self.answer("screen")
        self.assertIsNone(data["version"], data)
        self.assertEqual(data["decisions"], plain["decisions"])
        self.assertEqual(data["total"], plain["total"])

    def test_broken_ledger_answers_version_null(self):
        # 一间自己的小库：把账本的计数牌表直接拆掉（模拟装坏），个人用途照旧。
        _, owner, base, library = self.minimal_task("decverbroken")
        common.edit(library, ("DROP TABLE team_vote_revision_meta",))
        response = self.client.get(base + "/decisions", headers=owner.headers)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertIsNone(data["version"], data)
        self.assertEqual(data["total"], 1, data)
        self.assertEqual([row["zotero_key"] for row in data["decisions"]], ["N1"])

    # -- 2. 带上「我手上是哪一版」来问 -----------------------------------

    def test_same_version_answers_without_rows(self):
        for stage in ROUTES:
            first = self.answer(stage)
            current = first["version"]
            again = self.answer(stage, since=current)
            self.assertEqual(again["decisions"], [], stage)
            self.assertEqual(again["total"], first["total"], stage)
            self.assertEqual(again["version"], current, stage)
            self.assertNotIn("not_counted", again, stage)

    def test_other_version_answers_in_full(self):
        first = self.answer("screen")
        for other in (first["version"] - 1, first["version"] + 5, -1):
            again = self.answer("screen", since=other)
            self.assertEqual(again["decisions"], first["decisions"], other)
            self.assertEqual(again["version"], first["version"], other)

    def test_non_integer_since_is_rejected_the_standard_way(self):
        for bad in ("abc", "1.5"):
            response = self.client.get(self.personal.base + "/decisions",
                                       params={"since": bad},
                                       headers=self.personal.owner.headers)
            self.assertEqual(response.status_code, 422, (bad, response.text))

    # -- 3. 「没变」这句话要靠得住 ---------------------------------------

    def test_a_screen_save_moves_the_version(self):
        before = self.version("screen")
        response = common.Builder(self.client).decide(
            self.personal.owner, self.personal.base, "B3", "include")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(self.version("screen"), before)

    def test_a_fulltext_save_moves_the_version(self):
        builder = common.Builder(self.client)
        # 复筛只收第一个来源，且要先在初筛纳入：先把 S4 定成纳入，再存复筛。
        first = builder.decide(self.personal.owner, self.personal.base, "S4", "include")
        self.assertEqual(first.status_code, 200, first.text)
        before = self.version("fulltext")
        response = builder.decide(self.personal.owner, self.personal.base,
                                  "S4", "include", stage="fulltext")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(self.version("fulltext"), before)

    def test_saving_the_same_decision_again_moves_the_version(self):
        builder = common.Builder(self.client)
        first = builder.decide(self.personal.owner, self.personal.base, "B2", "exclude")
        self.assertEqual(first.status_code, 200, first.text)
        between = self.version("screen")
        again = builder.decide(self.personal.owner, self.personal.base, "B2", "exclude")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertNotEqual(self.version("screen"), between)

    def test_undo_writes_back_and_moves_the_version(self):
        builder = common.Builder(self.client)
        changed = builder.decide(self.personal.owner, self.personal.base, "S3", "exclude")
        self.assertEqual(changed.status_code, 200, changed.text)
        status = self.client.get(self.personal.base + "/undo/screen",
                                 headers=self.personal.owner.headers).json()
        entry_id = (status.get("latest") or {}).get("entry_id")
        self.assertIsNotNone(entry_id, status)
        before = self.version("screen")
        undo = self.client.post(self.personal.base + "/undo/screen",
                                json={"entry_id": entry_id},
                                headers=self.personal.owner.headers)
        self.assertEqual(undo.status_code, 200, undo.text)
        self.assertNotEqual(self.version("screen"), before)

    def test_reimporting_the_exported_csv_moves_the_version(self):
        from coscreen.export import export_decisions, import_decisions_csv

        with tempfile.TemporaryDirectory(prefix="decver_csv_") as folder:
            path = Path(folder) / "decisions.csv"
            export_decisions(self.personal.library, path)
            before = self.version("screen")
            imported = import_decisions_csv(self.personal.library, path)
            self.assertGreater(imported, 0)
        self.assertNotEqual(self.version("screen"), before)

    def test_binary_reset_removing_maybe_moves_the_version(self):
        # 复刻「升级首次打开即重置」：一间带「也许」的库走 store.migrate 后重置。
        from coscreen import binary_reset, db as db_mod
        from coscreen import review_workflow as store

        library = self.personal.library.parent / "decver-upgrade.db"
        db_mod.init_db(library)
        store.migrate(library)
        with closing(sqlite3.connect(library)) as conn:
            conn.execute("INSERT INTO articles (zotero_key, title) VALUES ('W1', 'Reset seed')")
            conn.commit()
        db_mod.save_decision(library, "W1", "maybe")
        before = self._library_version(library)
        summary = binary_reset.migrate(library, task_id=self.personal.task_id)
        self.assertTrue(summary.get("applied"), summary)
        self.assertNotEqual(self._library_version(library), before)

    def _library_version(self, library):
        from custom_backend.main import _decisions_version

        version, count = _decisions_version(library, "decisions")
        self.assertIsNotNone(version)
        return version

    def test_direct_sqlite_edits_move_the_version(self):
        # 直接用 sqlite3 改决定行（改一行、删一行各一）：不经程序，计数牌照样要动。
        before = self.version("screen")
        common.edit(self.personal.library,
                    ("UPDATE decisions SET notes='不经程序改过' WHERE zotero_key='B2'",))
        self.assertNotEqual(self.version("screen"), before)
        common.edit(self.personal.library, ("DELETE FROM decisions WHERE zotero_key='U1'",))
        self.assertNotEqual(self.version("screen"), before)

    def test_hundred_reads_do_not_move_the_version(self):
        before_screen, before_fulltext = self.version("screen"), self.version("fulltext")
        for _ in range(100):
            self.assertEqual(self.version("screen"), before_screen)
        self.assertEqual(self.version("fulltext"), before_fulltext)

    def test_another_tasks_writes_do_not_move_the_version(self):
        builder, owner, base, _ = self.minimal_task("decverother")
        before = self.version("screen")
        decided = builder.decide(owner, base, "N1", "include")
        self.assertEqual(decided.status_code, 200, decided.text)
        self.assertEqual(self.version("screen"), before)

    def test_importing_reports_does_not_move_the_version(self):
        builder = common.Builder(self.client)
        before = self.version("screen")
        added = builder.import_reports(self.personal.owner, self.personal.base,
                                       "later-decver.ris", common.LATER)
        self.assertTrue(added)
        self.assertEqual(self.version("screen"), before)

    # -- 4. 开关关着时和今天一模一样 -------------------------------------

    def test_switch_off_answers_the_old_shape(self):
        plain = {stage: self.answer(stage) for stage in ROUTES}
        with mock.patch.object(self.runtime_switches, "DECISIONS_VERSION", False):
            for stage in ROUTES:
                data = self.answer(stage)
                self.assertNotIn("version", data, stage)
                self.assertEqual(data["decisions"], plain[stage]["decisions"], stage)
                self.assertEqual(data["total"], plain[stage]["total"], stage)
                muted = self.answer(stage, since=plain[stage]["version"])
                self.assertNotIn("version", muted, stage)
                self.assertEqual(muted["decisions"], plain[stage]["decisions"], stage)


if __name__ == "__main__":
    unittest.main()
