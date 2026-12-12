# -*- coding: utf-8 -*-
"""决定列表「没变就不再重取」的后端一半：回话带版本号，请求带上一次的版本号。

两条「全部决定」接口（初筛 ``GET /decisions``、复筛 ``GET /stage2/decisions``）：

- 回话多一项 ``version``：这间筛选员库的票版本账本计数牌（两张决定表合用，
  每被写一次就加一）。账本读不出来时它是 null，其余照旧；
- 回话还多一项 ``catalog_revision``：文献目录的修订号（articles 表每被改一次
  就加一）。目录读不出来时它是 null，版本号照常给；
- 请求可带 ``since``＝上一次拿到的版本号：相等就不再回决定行（total 照实给），
  不相等或没带就照旧回整份；请求还可带 ``catalog_revision``＝上一次的目录修订：
  「没变」要求两个数都对上；没带 ``catalog_revision`` 的请求证明不了标题是哪
  一版目录读出来的，目录修订读得出来时照旧回整份、读不出来时只比版本号。
  不是整数都由接口层照常回 422；
- 每一种决定写入都让版本号变：页面存（两个阶段各一）、原样再存一次、撤销、
  回导 CSV、二分类重置删掉「也许」、不经程序直接改库（改一行、删一行各一）；
- 每一种文献目录写入都让目录修订变：直接改库改标题、真实接口的题录更正
  （重导同一条报告后在合并复核里接受新题录）、导入新文献——它们都不动版本号；
- 这些不变：只读一百遍、改的是别的任务；
- 行、标题和两个数要在一起：标题是行读稳之后另读的，读标题时目录又被改了
  （替身探针），回话带着新标题和旧目录修订——带着回话里两个数再问必须整份；
- 开关 ``DECISIONS_VERSION`` 关着：回话没有 ``version`` 和 ``catalog_revision``，
  带 ``since``、``catalog_revision`` 也照旧整份。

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

    def answer(self, stage, *, since=None, catalog=None):
        params = {}
        if since is not None:
            params["since"] = str(since)
        if catalog is not None:
            params["catalog_revision"] = str(catalog)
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
        # 新页面的问法：版本号和目录修订都带上，两个都对上才不回行。
        for stage in ROUTES:
            first = self.answer(stage)
            current = first["version"]
            again = self.answer(stage, since=current, catalog=first["catalog_revision"])
            self.assertEqual(again["decisions"], [], stage)
            self.assertEqual(again["total"], first["total"], stage)
            self.assertEqual(again["version"], current, stage)
            self.assertEqual(again["catalog_revision"], first["catalog_revision"], stage)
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

        version, count, _catalog = _decisions_version(library, "decisions")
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
        before = self.answer("screen")
        uploaded = builder.call(self.personal.owner, "POST", self.personal.base + "/import",
                                files={"file": ("later2-decver.ris", common.ris(
                                    (("X2", common.LATER_TITLES[1], "10.1/x2"),)),
                                    "text/plain")})
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        # 有更正历史的任务再导入走受保护管线：文章行要等激活那一步才落库。
        batch_id = uploaded.json()["batch_id"]
        policy = builder.settings(self.personal.owner, self.personal.base)["version"]
        activated = builder.call(self.personal.owner, "POST",
                                 self.personal.base + f"/import-batches/{batch_id}/activate",
                                 json_body={"expected_policy_version": policy})
        self.assertEqual(activated.status_code, 200, activated.text)
        after = self.answer("screen")
        self.assertEqual(after["version"], before["version"])
        self.assertGreater(after["catalog_revision"], before["catalog_revision"])

    # -- 4. 文献目录的修订号：另一本账，管的是标题 ---------------------------------

    def test_both_lists_carry_the_catalog_revision(self):
        for stage in ROUTES:
            data = self.answer(stage)
            self.assertIsInstance(data["version"], int, stage)
            self.assertIsInstance(data["catalog_revision"], int, stage)

    def test_correcting_a_title_directly_answers_in_full(self):
        # 直接改库把一篇已决文献的标题改掉（决定一条没动）：版本号不动、目录修订抬起；
        # 老页面的问法（只带 since）照旧回整份，行上的标题是新的。
        for stage, key, new_title in (("screen", "B2", "改过的旋转袖标题"),
                                      ("fulltext", "S3", "改过的短信提醒标题")):
            before = self.answer(stage)
            common.edit(self.personal.library,
                        (f"UPDATE articles SET title='{new_title}' WHERE zotero_key='{key}'",))
            after = self.answer(stage)
            self.assertEqual(after["version"], before["version"], stage)
            self.assertGreater(after["catalog_revision"], before["catalog_revision"], stage)
            only_since = self.answer(stage, since=before["version"])
            row = next(r for r in only_since["decisions"] if r["zotero_key"] == key)
            self.assertEqual(row["title"], new_title, stage)
            stale = self.answer(stage, since=before["version"],
                                catalog=before["catalog_revision"])
            self.assertNotEqual(stale["decisions"], [], stage)
            fresh = self.answer(stage, since=after["version"],
                                catalog=after["catalog_revision"])
            self.assertEqual(fresh["decisions"], [], stage)
            self.assertEqual(fresh["catalog_revision"], after["catalog_revision"], stage)

    def test_correcting_a_title_through_the_api_answers_in_full(self):
        # 真实接口改标题，走导入复核的题录决定：重导同一条报告（键、DOI 一样，标题
        # 换了）→ 候选复核确认是同一条（保留者 B2）→ 生成题录提案 → 接受新题录
        # （accept_incoming）写 articles 行：版本账不动，目录修订抬起。
        builder = common.Builder(self.client)
        before = self.answer("screen")
        new_title = "Refreshed surgical care review for rotator cuff"
        uploaded = builder.call(self.personal.owner, "POST", self.personal.base + "/import",
                                files={"file": ("refresh-title.ris", common.ris(
                                    (("B2", new_title, "10.1/b2"),)), "text/plain")})
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        batch_id = uploaded.json()["batch_id"]
        detail = builder.call(self.personal.owner, "GET",
                              self.personal.base + f"/import-batches/{batch_id}",
                              params={"view": "attention"}).json()
        pending = [r for r in detail["records"] if r.get("candidate_statuses")]
        self.assertTrue(pending, detail["records"])
        review_id = pending[0]["candidate_statuses"][0]["review_id"]
        policy = builder.settings(self.personal.owner, self.personal.base)["version"]
        confirmed = builder.call(self.personal.owner, "POST",
                                 self.personal.base + f"/import-batches/{batch_id}/candidates/{review_id}",
                                 json_body={"status": "duplicate", "keeper_key": "B2",
                                            "expected_policy_version": policy})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        proposal = builder.call(self.personal.owner, "GET",
                                self.personal.base + f"/import-batches/{batch_id}",
                                params={"view": "attention"}).json()
        metas = [r for r in proposal["records"]
                 if r.get("metadata") and r["metadata"].get("action") is None]
        self.assertTrue(metas, proposal["records"])
        policy = builder.settings(self.personal.owner, self.personal.base)["version"]
        accepted = builder.call(self.personal.owner, "POST",
                                self.personal.base + f"/import-batches/{batch_id}/metadata/{metas[0]['id']}",
                                json_body={"action": "accept_incoming",
                                           "expected_policy_version": policy})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        after = self.answer("screen")
        self.assertEqual(after["version"], before["version"], after)
        self.assertGreater(after["catalog_revision"], before["catalog_revision"], after)
        only_since = self.answer("screen", since=before["version"])
        row = next(r for r in only_since["decisions"] if r["zotero_key"] == "B2")
        self.assertEqual(row["title"], new_title)
        fresh = self.answer("screen", since=after["version"], catalog=after["catalog_revision"])
        self.assertEqual(fresh["decisions"], [])

    def test_catalog_revision_without_since_answers_in_full(self):
        current = self.answer("screen")
        data = self.answer("screen", catalog=current["catalog_revision"])
        self.assertEqual(data["decisions"], current["decisions"])
        self.assertEqual(data["catalog_revision"], current["catalog_revision"])

    def test_non_integer_catalog_revision_is_rejected_the_standard_way(self):
        for path in ("/decisions", "/stage2/decisions"):
            for bad in ("abc", "1.5"):
                response = self.client.get(self.personal.base + path,
                                           params={"catalog_revision": bad},
                                           headers=self.personal.owner.headers)
                self.assertEqual(response.status_code, 422, (path, bad, response.text))

    def test_unreadable_catalog_answers_null_and_keeps_the_version(self):
        plain = self.answer("screen")
        with mock.patch.object(self.main_mod, "_CATALOG_REVISION_OF_STATE",
                               "SELECT catalog_revision FROM no_such_table WHERE singleton=1"):
            data = self.answer("screen")
            self.assertIsNone(data["catalog_revision"], data)
            self.assertEqual(data["version"], plain["version"], data)
            still = self.answer("screen", since=plain["version"])
        self.assertEqual(still["decisions"], [], "目录读不出时只比版本号的问法照旧命中")
        self.assertEqual(still["catalog_revision"], None, still)

    def test_rows_titles_and_the_two_numbers_move_together(self):
        # 标题是在行和两个数都读稳之后另读的。替身把「读标题」换成「先改标题再读」：
        # 更正落在最后一次读数之后，这次回话带着新标题和旧的目录修订——带着回话里
        # 的两个数再问，必须拿到整份（旧标题不允许留着）。
        from custom_backend.article_titles import article_titles as real_titles
        before = self.answer("screen")

        def bump_then_read(db):
            common.edit(db, ("UPDATE articles SET title='探针改的同行支持标题' WHERE zotero_key='B1'",))
            return real_titles(db)

        with mock.patch.object(self.main_mod, "article_titles", bump_then_read):
            slipped = self.answer("screen")
        self.assertEqual(slipped["catalog_revision"], before["catalog_revision"], slipped)
        row = next(r for r in slipped["decisions"] if r["zotero_key"] == "B1")
        self.assertEqual(row["title"], "探针改的同行支持标题")
        again = self.answer("screen", since=slipped["version"],
                            catalog=slipped["catalog_revision"])
        self.assertNotEqual(again["decisions"], [], "滑掉的目录修订必须再取一次整份")
        row = next(r for r in again["decisions"] if r["zotero_key"] == "B1")
        self.assertEqual(row["title"], "探针改的同行支持标题")

    @unittest.skipIf(os.environ.get("REVIEWFLOW_MODE") != "server",
                     "member libraries are a server-mode scenario (opening a team task is gated to server mode)")
    def test_a_members_list_carries_the_catalog_revision_too(self):
        team = common.TeamTask(common.Builder(self.client))
        response = self.client.get(team.base + "/decisions", headers=team.member.headers)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertIsInstance(data["version"], int, data)
        self.assertIsInstance(data["catalog_revision"], int, data)

    # -- 5. 开关关着时和今天一模一样 -------------------------------------

    def test_switch_off_answers_the_old_shape(self):
        plain = {stage: self.answer(stage) for stage in ROUTES}
        with mock.patch.object(self.runtime_switches, "DECISIONS_VERSION", False):
            for stage in ROUTES:
                data = self.answer(stage)
                self.assertNotIn("version", data, stage)
                self.assertNotIn("catalog_revision", data, stage)
                self.assertEqual(data["decisions"], plain[stage]["decisions"], stage)
                self.assertEqual(data["total"], plain[stage]["total"], stage)
                muted = self.answer(stage, since=plain[stage]["version"],
                                    catalog=plain[stage]["catalog_revision"])
                self.assertNotIn("version", muted, stage)
                self.assertNotIn("catalog_revision", muted, stage)
                self.assertEqual(muted["decisions"], plain[stage]["decisions"], stage)


if __name__ == "__main__":
    unittest.main()
