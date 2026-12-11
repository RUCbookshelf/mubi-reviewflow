# -*- coding: utf-8 -*-
"""团队任务的三档设置：「新成员来了，哪些文献算已经定下来」。

服务器模式、真实接口。搭场景用的工具（建任务、邀请、投票、读队列、取证）从上一步的
测试文件 build/tests/test_218_settled_records.py 拿来，那 24 条场景不在这里重跑。

三档：连一个人筛过的也算（any_screener）／至少两个人意见一致才算（two_in_agreement，
默认）／只认裁决过的（adjudicated_only）。这里钉住：

- 不设就是默认那一档；三档下各自什么算定下来、完成记录写不写；
- 换档马上生效：改严了，不够数的文献回到没投过票的人的待筛里；改松了，原来不算数的
  记录重新算数，还把该有的记录补写一遍；
- 裁决记录三档都算数；换回松的档以后，旧的「意见一致」记录不和它构成「记录打架」；
- 接口：参与者都能读，只有负责人能改，非法值 400，改完广播给全体参与者、留回执；
- 桌面模式没有这一项，行为和上一步一样；开关关掉时所有任务都是默认那一档；
- 不够数的旧记录：要写新记录（裁决生效、补写、最后一票）而被它挡住时自动作废，旧记录
  全文和谁、什么时候、因为哪一张、按哪一档都留在那笔操作的回执里；两份都够数但矛盾的
  记录照旧不处理；没有新记录要写时旧记录原样不动。

直接读 SQLite 只用来从合成任务里取证，从不写（存储层那几条规矩用一次性的临时库）。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import test_218_settled_records as records  # noqa: E402
import test_s2_terminal_facts as storage_tests  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from coscreen import team_terminal_facts as facts  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import team_source_lifecycle as lifecycle  # noqa: E402
from custom_backend.main import BUS, DATA_DIR, app  # noqa: E402

ANY_SCREENER = "any_screener"
TWO_IN_AGREEMENT = "two_in_agreement"
ADJUDICATED_ONLY = "adjudicated_only"
ALL_RULES = (ANY_SCREENER, TWO_IN_AGREEMENT, ADJUDICATED_ONLY)
RULE_PATH = "/api/tasks/{task_id}/collaboration/settled-rule"
DEFAULT_VIEW = {"settled_rule": TWO_IN_AGREEMENT, "default_settled_rule": TWO_IN_AGREEMENT,
                "settled_rule_options": list(ALL_RULES)}

NEEDS_SETTING = unittest.skipUnless(
    runtime_switches.SETTLED_RULE_SETTING, "三档设置这个开关关着：所有任务都是默认那一档")
NEEDS_BOTH = unittest.skipUnless(
    runtime_switches.SETTLED_RULE_SETTING and runtime_switches.UNANIMOUS_NEEDS_TWO,
    "开关关着：一个人的一致也算定下来")


class SettledRuleTests(records.SettledRecordsTests):
    """借上一步那个测试类的工具；它的 24 条场景在它自己的文件里跑。"""

    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.owner, cls.b, cls.c, cls.d, cls.outsider = (
            records.Actor(auth_mod.create_user(name, records.PASSWORD))
            for name in ("ruleowner", "ruleb", "rulec", "ruled", "ruleoutsider"))

    @classmethod
    def tearDownClass(cls):
        # 临时数据目录是上一步那个模块建的，由它收；这里只关客户端。
        cls.client.__exit__(None, None, None)
        gc.collect()

    # -- 这一项自己的工具 -----------------------------------------------------
    def rule_view(self, task_id, who=None):
        response = self.call(who or self.owner, "GET", RULE_PATH.format(task_id=task_id))
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def set_rule(self, task_id, rule, who=None):
        return self.call(who or self.owner, "PUT", RULE_PATH.format(task_id=task_id),
                         json_body={"settled_rule": rule})

    def change_rule(self, task_id, rule):
        response = self.set_rule(task_id, rule)
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.json()

    def owner_as_judge(self, task_id):
        """负责人改当裁决员（仍然筛）：裁决页上的操作由他来做。"""
        self.set_business_role(task_id, self.owner, "reconciler")
        self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)

    def adjudicated_keys(self, task_id):
        return sorted(seal["key"] for seal in self.seals_everywhere(task_id)
                      if seal["kind"] == "adjudicated")

    def lone_team(self, label) -> str:
        """负责人是唯一的应筛人，b 是不筛的裁决员。"""
        return self.owner_with_an_adjudicator(label)

    def two_members_vote(self, task_id, agreed, divided):
        """负责人和 b：``agreed`` 两条都投纳入，``divided`` 负责人纳入、b 排除。

        合并裁决时两份决策包内容完全一样（连时间都一样）会被当成重复导入拒掉，
        所以总要留一条两人意见不同的文献。
        """
        for key in agreed:
            self.settle(task_id, (key,), (self.b, self.owner))
        for key in divided:
            self.assertEqual(self.vote(self.owner, task_id, key).status_code, 200)
            self.assertEqual(self.vote(self.b, task_id, key, decision="exclude").status_code, 200)

    def no_clash_anywhere(self, task_id, people):
        for person in people:
            for stage in ("screen", "fulltext"):
                for key, item in self.queue(person, task_id, stage)["items"].items():
                    self.assertNotEqual(item["reason"], "conflicting_seals",
                                        (person.username, stage, key, item))

    def library_file(self, person) -> str:
        return f"{tasks_mod.slugify_screener(person.username)}.db"

    def collab_seals(self, task_id) -> dict:
        """公共柜里的完成记录：{文献键: 记录}。"""
        return {seal["key"]: seal for seal in self.seals_everywhere(task_id)
                if seal["library"] == "collaboration.db"}

    def library_seals(self, task_id, person) -> list[dict]:
        name = self.library_file(person)
        return [seal for seal in self.seals_everywhere(task_id) if seal["library"] == name]

    def voided_evidence(self, task_id, library="collaboration.db") -> list[tuple[dict, dict]]:
        """回执里记下的作废证据：[(那笔操作的回执, 一条证据)]，按先后。"""
        path = self.task_dir(task_id) / library
        if not path.is_file():
            return []
        found = []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            for (text,) in conn.execute(
                    "SELECT payload_json FROM team_flow_receipts ORDER BY rowid"):
                receipt = json.loads(text)
                for item in (receipt.get("internal_evidence") or {}).get("voided_seals") or []:
                    found.append((receipt, item))
        return found

    # ------------------------------------------------------------------
    # 不设就是默认那一档
    # ------------------------------------------------------------------
    @NEEDS_SETTING
    def test_without_a_setting_the_task_uses_the_default_rule(self):
        task_id = self.team_of_two("default")
        self.assertEqual(self.rule_view(task_id), DEFAULT_VIEW)
        self.assertIsNone(tasks_mod.find_task(task_id, DATA_DIR).settled_rule)
        progress = self.call(self.b, "GET", f"/api/tasks/{task_id}/team-progress")
        self.assertEqual(progress.status_code, 200, progress.text[:300])
        self.assertEqual(progress.json()["settled_rule"], DEFAULT_VIEW)

    @NEEDS_SETTING
    def test_choosing_the_default_rule_again_changes_nothing(self):
        task_id = self.team_of_two("same-rule")
        response = self.change_rule(task_id, TWO_IN_AGREEMENT)
        self.assertEqual(response["previous_settled_rule"], TWO_IN_AGREEMENT)
        self.assertIsNone(response["catch_up"])

    # ------------------------------------------------------------------
    # ① 连一个人筛过的也算
    # ------------------------------------------------------------------
    @NEEDS_BOTH
    def test_one_screener_is_enough_counts_a_lone_vote_as_settled(self):
        task_id = self.lone_team("any-screener")
        self.change_rule(task_id, ANY_SCREENER)
        keys = self.first_keys(task_id, 3)
        self.settle(task_id, keys, (self.owner,), decisions={keys[2]: "exclude"})
        held = self.seals_everywhere(task_id)
        self.assertEqual(sorted(seal["key"] for seal in held), sorted(keys))
        self.assertTrue(all(seal["required"] == [self.owner.user_id] for seal in held), held)
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.c), keys)
        self.assert_refused(task_id, self.c, keys)

    @NEEDS_BOTH
    def test_one_screener_is_enough_lets_old_lone_records_count_again(self):
        task_id = self.lone_team("old-lone-counts")
        keys = self.first_keys(task_id, 3)
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(task_id, keys, (self.owner,))       # 旧数据：一个人的一致记录
        self.assertEqual(len(self.seals_everywhere(task_id)), 3)
        self.change_rule(task_id, ANY_SCREENER)              # 新人的待筛里不再有这些文献
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.c), keys)
        self.assert_refused(task_id, self.c, keys)

    # ------------------------------------------------------------------
    # ③ 只认裁决过的
    # ------------------------------------------------------------------
    @NEEDS_BOTH
    def test_only_adjudicated_lets_new_members_rescreen_what_members_agreed_on(self):
        task_id = self.team_of_two("adjudicated-only")
        self.change_rule(task_id, ADJUDICATED_ONLY)
        keys = self.first_keys(task_id, 2)
        self.settle(task_id, keys, (self.b, self.owner))     # 最后一票不写
        self.assertEqual(self.seals_everywhere(task_id), [])
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_open(task_id, self.c, keys)
        self.assertEqual(self.seals_everywhere(task_id), [], "名单变化也不补写")
        self.assertEqual(self.vote(self.c, task_id, keys[0]).status_code, 200)   # 看了、意见一样
        self.assertEqual(self.seals_everywhere(task_id), [], "几个人都投了一致的一票：还是不算定下来")
        self.invite(task_id, self.d)                          # 再来一个人
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assert_open(task_id, self.d, keys)
        self.assertEqual(self.seals_everywhere(task_id), [])

    @NEEDS_BOTH
    def test_only_adjudicated_settles_a_record_once_it_is_adjudicated(self):
        task_id = self.team_of_two("adjudicated-only-decided")
        self.change_rule(task_id, ADJUDICATED_ONLY)
        keys = self.first_keys(task_id, 2)
        self.two_members_vote(task_id, agreed=(keys[1],), divided=(keys[0],))
        self.assertEqual(self.seals_everywhere(task_id), [])
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, keys[1], decision="exclude").status_code, 200)
        self.owner_as_judge(task_id)
        self.adjudicate(task_id, self.owner, "screen", (keys[1],), decision="exclude")
        self.assertEqual(self.adjudicated_keys(task_id), [keys[1]])
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assert_settled(task_id, (self.owner, self.b, self.c, self.d), (keys[1],))
        self.assert_refused(task_id, self.d, (keys[1],))
        self.assert_open(task_id, self.d, (keys[0],))        # 没裁决过的还是待筛

    @NEEDS_BOTH
    def test_adjudicated_records_count_under_every_rule(self):
        task_id = self.team_of_two("adjudicated-everywhere")
        self.change_rule(task_id, ADJUDICATED_ONLY)
        keys = self.first_keys(task_id, 2)
        self.two_members_vote(task_id, agreed=(keys[1],), divided=(keys[0],))
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, keys[1], decision="exclude").status_code, 200)
        self.owner_as_judge(task_id)
        self.adjudicate(task_id, self.owner, "screen", (keys[1],), decision="exclude")
        for rule in (TWO_IN_AGREEMENT, ANY_SCREENER):
            with self.subTest(rule=rule):
                self.change_rule(task_id, rule)
                self.assert_settled(task_id, (self.owner, self.b, self.c), (keys[1],))
                self.assert_refused(task_id, self.c, (keys[1],))
                self.assertEqual(self.adjudicated_keys(task_id), [keys[1]])

    @NEEDS_BOTH
    def test_an_older_agreement_record_does_not_clash_with_a_later_adjudication(self):
        task_id = self.team_of_two("agreement-then-adjudication")
        keys = self.first_keys(task_id, 2)
        self.two_members_vote(task_id, agreed=keys[:1], divided=keys[1:])   # 默认档：一致的那条写了记录
        self.assertEqual(len(self.seals_everywhere(task_id)), 1)
        self.change_rule(task_id, ADJUDICATED_ONLY)
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_open(task_id, self.c, keys[:1])
        self.assertEqual(self.vote(self.c, task_id, keys[0], decision="exclude").status_code, 200)
        self.owner_as_judge(task_id)
        self.adjudicate(task_id, self.owner, "screen", (keys[0],), decision="exclude")
        # 换回松的档：旧的那张意见一致记录重新算数，但同一条文献已经裁过决——
        # 裁决是最终的，不构成「记录打架」。
        outcome = self.change_rule(task_id, TWO_IN_AGREEMENT)
        self.assertTrue(outcome["catch_up"]["committed"], outcome)
        people = (self.owner, self.b, self.c)
        self.no_clash_anywhere(task_id, people)
        self.assert_settled(task_id, people, keys[:1])
        self.assert_refused(task_id, self.c, keys[:1])
        self.assertEqual(sorted(seal["final"] for seal in self.seals_everywhere(task_id)
                                if seal["key"] == keys[0] and seal["kind"] == "adjudicated"),
                         ["exclude"])

    # ------------------------------------------------------------------
    # 换档
    # ------------------------------------------------------------------
    def _stricter(self, before, after):
        task_id = (self.lone_team("stricter") if before == ANY_SCREENER
                   else self.team_of_two("stricter"))
        self.change_rule(task_id, before)
        keys = self.first_keys(task_id, 2)
        voters = (self.owner,) if before == ANY_SCREENER else (self.b, self.owner)
        self.settle(task_id, keys, voters)
        self.assertGreaterEqual(len(self.seals_everywhere(task_id)), 1)
        outcome = self.change_rule(task_id, after)
        self.assertTrue(outcome["catch_up"]["committed"], outcome)
        self.assertEqual(outcome["catch_up"]["seals"], [], "改严不补写")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_open(task_id, self.c, keys)              # 回到没投过票的人的待筛里
        for who in voters:
            self.assertEqual(len(self.votes_of(task_id, who, keys)), 2, "投过的票还在")

    @NEEDS_BOTH
    def test_making_the_rule_stricter_returns_records_to_those_who_have_not_voted(self):
        for before, after in ((ANY_SCREENER, TWO_IN_AGREEMENT),
                              (TWO_IN_AGREEMENT, ADJUDICATED_ONLY),
                              (ANY_SCREENER, ADJUDICATED_ONLY)):
            with self.subTest(before=before, after=after):
                self._stricter(before, after)

    def _looser(self, before, after):
        task_id = (self.lone_team("looser") if after == ANY_SCREENER
                   else self.team_of_two("looser"))
        self.change_rule(task_id, before)
        keys = self.first_keys(task_id, 2)
        voters = (self.owner,) if after == ANY_SCREENER else (self.b, self.owner)
        self.settle(task_id, keys, voters)
        self.assertEqual(self.seals_everywhere(task_id), [])
        outcome = self.change_rule(task_id, after)
        self.assertTrue(outcome["catch_up"]["committed"], outcome)
        self.assertEqual(sorted(item["item_key"] for item in outcome["catch_up"]["seals"]), keys)
        held = self.seals_everywhere(task_id)
        self.assertEqual(sorted(seal["key"] for seal in held), keys, "该有的记录补写上了")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        people = (self.owner, self.c) if after == ANY_SCREENER else (self.owner, self.b, self.c)
        self.assert_settled(task_id, people, keys)
        self.assert_refused(task_id, self.c, keys)           # 没投过票的人不用再筛

    @NEEDS_BOTH
    def test_making_the_rule_looser_lets_old_records_count_and_writes_what_is_missing(self):
        for before, after in ((ADJUDICATED_ONLY, TWO_IN_AGREEMENT),
                              (TWO_IN_AGREEMENT, ANY_SCREENER),
                              (ADJUDICATED_ONLY, ANY_SCREENER)):
            with self.subTest(before=before, after=after):
                self._looser(before, after)

    # ------------------------------------------------------------------
    # 接口
    # ------------------------------------------------------------------
    @NEEDS_SETTING
    def test_changing_the_rule_is_recorded_and_told_to_every_participant(self):
        task_id = self.team_of_two("told-to-everyone")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        published = []
        real_publish = BUS.publish

        def publish(user_id, event):
            published.append((user_id, dict(event)))
            real_publish(user_id, event)

        with mock.patch.object(BUS, "publish", publish):
            outcome = self.change_rule(task_id, ADJUDICATED_ONLY)
        self.assertEqual(outcome["previous_settled_rule"], TWO_IN_AGREEMENT)
        self.assertEqual(outcome["settled_rule"], ADJUDICATED_ONLY)
        told = {user_id for user_id, event in published
                if event.get("type") == "team-role-changed"
                and event.get("reason") == "settled-rule.changed"
                and event.get("task_id") == task_id}
        self.assertEqual(told, {self.owner.user_id, self.b.user_id, self.c.user_id})
        # 开着的筛选页靠「工作流变了」的现成通知重新取队列：也要发到每个人。
        refetched = {user_id for user_id, event in published
                     if event.get("type") == "task-workflow-changed"
                     and event.get("reason") == "settled-rule.changed"
                     and event.get("task_id") == task_id}
        self.assertEqual(refetched, {self.owner.user_id, self.b.user_id, self.c.user_id})
        self.assertEqual(tasks_mod.find_task(task_id, DATA_DIR).settled_rule, ADJUDICATED_ONLY)
        audit = [receipt for receipt in self.management_receipts(task_id)
                 if receipt["operation"] == "team_management:settled_rule"]
        self.assertEqual(len(audit), 1)
        self.assertEqual((audit[0]["actor_user_id"], audit[0]["result"]["from"],
                          audit[0]["result"]["to"]),
                         (self.owner.user_id, TWO_IN_AGREEMENT, ADJUDICATED_ONLY))
        self.assertTrue(audit[0]["recorded_at"])

    @NEEDS_SETTING
    def test_everyone_can_read_it_but_only_the_owner_can_change_it(self):
        task_id = self.team_of_two("who-may-change")
        self.assertEqual(self.rule_view(task_id, self.b), DEFAULT_VIEW)
        refused = self.set_rule(task_id, ANY_SCREENER, who=self.b)
        self.assertEqual(refused.status_code, 403, refused.text[:300])
        self.assertEqual(self.rule_view(task_id)["settled_rule"], TWO_IN_AGREEMENT)
        outsider = self.call(self.outsider, "GET", RULE_PATH.format(task_id=task_id))
        self.assertEqual(outsider.status_code, 403, outsider.text[:300])
        self.assertEqual(self.set_rule(task_id, ANY_SCREENER, who=self.outsider).status_code, 403)
        self.assertEqual(self.change_rule(task_id, ANY_SCREENER)["settled_rule"], ANY_SCREENER)
        self.assertEqual(self.rule_view(task_id, self.b)["settled_rule"], ANY_SCREENER)

    @NEEDS_SETTING
    def test_a_value_that_is_not_one_of_the_three_is_refused(self):
        task_id = self.team_of_two("bad-value")
        for bad in ("sometimes", "", "TWO_IN_AGREEMENT", "x" * 200):
            with self.subTest(bad=bad[:20]):
                response = self.set_rule(task_id, bad)
                self.assertEqual(response.status_code, 400, response.text[:300])
                self.assertEqual(response.json()["detail"]["error_code"], "team.settled_rule.invalid")
        wrong_type = self.call(self.owner, "PUT", RULE_PATH.format(task_id=task_id),
                               json_body={"settled_rule": 1})
        self.assertEqual(wrong_type.status_code, 422, wrong_type.text[:300])
        missing = self.call(self.owner, "PUT", RULE_PATH.format(task_id=task_id), json_body={})
        self.assertEqual(missing.status_code, 422, missing.text[:300])
        self.assertEqual(self.rule_view(task_id)["settled_rule"], TWO_IN_AGREEMENT)
        self.assertIsNone(tasks_mod.find_task(task_id, DATA_DIR).settled_rule)

    @NEEDS_SETTING
    def test_a_task_that_is_not_a_team_task_answers_the_way_the_other_collaboration_endpoints_do(self):
        task_id = self.new_task("personal")                  # 只有负责人自己的任务
        view = self.rule_view(task_id)
        self.assertEqual(view, DEFAULT_VIEW)
        roles = self.call(self.owner, "GET",
                          f"/api/tasks/{task_id}/collaboration/business-role")
        self.assertEqual(roles.status_code, 200, roles.text[:300])
        self.assertEqual(
            self.call(self.outsider, "GET", RULE_PATH.format(task_id=task_id)).status_code,
            self.call(self.outsider, "GET",
                      f"/api/tasks/{task_id}/collaboration/business-role").status_code)
        self.assertEqual(self.change_rule(task_id, ANY_SCREENER)["settled_rule"], ANY_SCREENER)

    @NEEDS_SETTING
    def test_on_the_desktop_the_setting_is_absent_and_behaviour_is_as_before(self):
        task_id = self.lone_team("desktop")
        self.change_rule(task_id, ANY_SCREENER)
        keys = self.first_keys(task_id, 2)
        with self._mode("desktop"):
            hidden = self.call(self.owner, "GET", RULE_PATH.format(task_id=task_id))
            self.assertEqual(hidden.status_code, 404, hidden.text[:300])
            self.assertEqual(self.set_rule(task_id, ADJUDICATED_ONLY).status_code, 404)
            info = tasks_mod.find_task(task_id, DATA_DIR)
            self.assertEqual(records.lifecycle.settled_rule_of(info), TWO_IN_AGREEMENT)
            self.assertEqual(self.vote(self.owner, task_id, keys[0]).status_code, 200)
        self.assertEqual(self.seals_everywhere(task_id), [], "桌面模式：一个人的一致不写完成记录")
        self.assertEqual(tasks_mod.find_task(task_id, DATA_DIR).settled_rule, ANY_SCREENER,
                         "任务文件里存的档位没被桌面模式改动")

    # ------------------------------------------------------------------
    # 开关
    # ------------------------------------------------------------------
    def test_with_the_setting_switched_off_every_task_uses_the_default_rule(self):
        task_id = self.lone_team("setting-off")
        keys = self.first_keys(task_id, 2)
        with mock.patch.object(runtime_switches, "SETTLED_RULE_SETTING", False):
            self.assertEqual(
                self.call(self.owner, "GET", RULE_PATH.format(task_id=task_id)).status_code, 404)
            self.assertEqual(self.set_rule(task_id, ANY_SCREENER).status_code, 404)
            progress = self.call(self.owner, "GET", f"/api/tasks/{task_id}/team-progress")
            self.assertEqual(progress.status_code, 200, progress.text[:300])
            self.assertIsNone(progress.json()["settled_rule"])
            # 任务文件里存着别的档也不看：所有任务都是默认那一档。
            tasks_mod.update_task_metadata(task_id, DATA_DIR, settled_rule=ANY_SCREENER)
            self.assertEqual(self.vote(self.owner, task_id, keys[0]).status_code, 200)
        self.assertEqual(self.seals_everywhere(task_id), [])

    @NEEDS_SETTING
    def test_with_the_two_voter_rule_switched_off_one_person_counts_again(self):
        task_id = self.team_of_two("two-voter-rule-off")
        keys = self.first_keys(task_id, 2)
        self.change_rule(task_id, ADJUDICATED_ONLY)
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(task_id, keys, (self.b, self.owner))  # 回到那一步之前的做法：一致就写
        self.assertEqual(sorted(seal["key"] for seal in self.seals_everywhere(task_id)), keys)
        lone = self.lone_team("two-voter-rule-off-alone")
        alone_keys = self.first_keys(lone, 1)
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(lone, alone_keys, (self.owner,))
        self.assertEqual(len(self.seals_everywhere(lone)), 1)

    # ------------------------------------------------------------------
    # 不够数的旧记录：要写新记录时自动作废、留痕
    # ------------------------------------------------------------------
    def _lone_records_of_the_only_screener(self, label, count):
        """起初只有 b 一个人筛（负责人是裁决员）：b 投了 ``count`` 条，库里是一人记录。"""
        task_id = self.new_task(label)
        self.assertEqual(self.open(self.owner, task_id).status_code, 200)
        self.invite(task_id, self.b, owner_business="reconciler")
        keys = self.first_keys(task_id, count)
        with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
            self.settle(task_id, keys, (self.b,))          # 老数据：一个人的一致也写了记录
        return task_id, keys

    @NEEDS_BOTH
    def test_an_adjudication_takes_effect_over_an_old_one_person_record_in_the_common_store(self):
        task_id, keys = self._lone_records_of_the_only_screener("void-at-adjudication", 1)
        key = keys[0]
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, key, decision="exclude").status_code, 200)
        self.remove(task_id, self.b)                       # b 被移除：那张记录归档进公共柜
        old = self.collab_seals(task_id)[key]
        self.assertEqual((old["kind"], old["required"]), ("unanimous", [self.b.user_id]))
        self.invite(task_id, self.d)
        self.assertEqual(self.open(self.d, task_id).status_code, 200)
        self.assertEqual(self.vote(self.d, task_id, key).status_code, 200)   # c 排除、d 纳入：有分歧
        self.assertEqual(self.voided_evidence(task_id), [], "还没有新记录要写：旧记录没被动过")
        session = self.arbitration_session(self.owner, task_id, "stage1")
        self.assertTrue(session[key]["ready"], session)
        decided = self.call(self.owner, "POST", f"/api/tasks/{task_id}/team-arbitration/session/item",
                            json_body={"stage": "stage1", "zotero_key": key, "decision": "include",
                                       "reason": "Settled rule test",
                                       "expected_key_version": session[key]["key_version"]})
        self.assertEqual(decided.status_code, 200, decided.text[:300])
        version = self.arbitration_session(self.owner, task_id, "stage1")[key]["key_version"]
        finished = self.call(self.owner, "POST", f"/api/tasks/{task_id}/team-arbitration/session/finish",
                             json_body={"stage": "stage1", "item_keys": [key],
                                        "expected_key_versions": {key: version}})
        self.assertEqual(finished.status_code, 200, finished.text[:300])    # 不再是 409
        held = self.collab_seals(task_id)
        self.assertEqual(list(held), [key], held)
        self.assertEqual((held[key]["kind"], held[key]["seal_id"] != old["seal_id"]),
                         ("adjudicated", True))
        # 作废留了痕：旧记录全文、谁、什么时候、因为哪一张新记录、按哪一档
        trace = self.voided_evidence(task_id)
        self.assertEqual(len(trace), 1, trace)
        receipt, evidence = trace[0]
        self.assertEqual((evidence["seal_id"], evidence["item_key"], evidence["origin"]),
                         (old["seal_id"], key, old["origin"]))
        self.assertEqual((evidence["required_uids"], evidence["payload"]["required_uids"]),
                         ([self.b.user_id], [self.b.user_id]))
        self.assertEqual((evidence["replaced_by"], evidence["replaced_by_kind"]),
                         (held[key]["seal_id"], "adjudicated"))
        self.assertIn(evidence["replaced_by"], [item["seal_id"] for item in receipt["result"]["seals"]])
        self.assertEqual((evidence["rule"], evidence["actor_user_id"]),
                         (TWO_IN_AGREEMENT, self.owner.user_id))
        self.assertTrue(evidence["voided_at"])
        # 生效之后：这条文献对谁都算定下来，没有人看到「记录打架」
        self.assert_settled(task_id, (self.c, self.d), (key,))
        self.assert_refused(task_id, self.d, (key,))
        self.no_clash_anywhere(task_id, (self.c, self.d))
        # 换到最松的那一档：作废的那张不会回来，公共柜里只有裁决记录
        self.change_rule(task_id, ANY_SCREENER)
        self.assertEqual([seal["seal_id"] for seal in self.collab_seals(task_id).values()],
                         [held[key]["seal_id"]])
        self.assert_settled(task_id, (self.c, self.d), (key,))

    @NEEDS_BOTH
    def test_when_two_members_agree_the_catch_up_replaces_an_old_one_person_record_in_the_common_store(self):
        task_id, keys = self._lone_records_of_the_only_screener("void-at-catch-up", 2)
        self.change_rule(task_id, ADJUDICATED_ONLY)         # 这档下谁意见一致都不写记录
        for member in (self.c, self.d):
            self.invite(task_id, member)
            self.assertEqual(self.open(member, task_id).status_code, 200)
            self.assertEqual(self.vote(member, task_id, keys[1]).status_code, 200)   # 第二条上三个人一致；第一条只有 b 投过
        self.remove(task_id, self.b)                        # b 的一人记录归档进公共柜
        old = self.collab_seals(task_id)
        self.assertEqual(sorted(old), keys)
        self.assertTrue(all(seal["required"] == [self.b.user_id] for seal in old.values()), old)
        self.assertEqual(self.voided_evidence(task_id), [], "还没有新记录要写：旧记录没被动过")
        outcome = self.change_rule(task_id, TWO_IN_AGREEMENT)   # 改松：补写；第二条被那张一人记录挡着
        self.assertEqual([item["item_key"] for item in outcome["catch_up"]["seals"]], [keys[1]])
        held = self.collab_seals(task_id)
        self.assertEqual(sorted(held), keys)
        self.assertEqual((held[keys[0]]["seal_id"], held[keys[0]]["required"]),
                         (old[keys[0]]["seal_id"], [self.b.user_id]), "没有新记录要写的那条原样不动")
        self.assertEqual((held[keys[1]]["kind"], held[keys[1]]["required"]),
                         ("unanimous", sorted([self.c.user_id, self.d.user_id])))
        self.assertNotEqual(held[keys[1]]["seal_id"], old[keys[1]]["seal_id"])
        trace = self.voided_evidence(task_id)
        self.assertEqual(len(trace), 1, trace)
        receipt, evidence = trace[0]
        self.assertEqual((receipt["operation"], evidence["seal_id"], evidence["item_key"]),
                         ("team_management:settled_rule", old[keys[1]]["seal_id"], keys[1]))
        self.assertEqual((evidence["replaced_by"], evidence["replaced_by_kind"], evidence["rule"],
                          evidence["actor_user_id"]),
                         (held[keys[1]]["seal_id"], "unanimous", TWO_IN_AGREEMENT, self.owner.user_id))
        self.assertIn(evidence["replaced_by"], [item["seal_id"] for item in receipt["result"]["seals"]])
        self.assertTrue(evidence["voided_at"])
        self.assert_settled(task_id, (self.c, self.d), (keys[1],))
        self.assert_refused(task_id, self.c, (keys[1],))
        self.assert_open(task_id, self.c, (keys[0],))
        # 换到最松的那一档：没被作废的那条一人记录重新算数；被作废的那条不会回来
        self.change_rule(task_id, ANY_SCREENER)
        after = self.collab_seals(task_id)
        self.assertEqual({key: seal["seal_id"] for key, seal in after.items()},
                         {key: seal["seal_id"] for key, seal in held.items()})
        self.assertEqual(self.voided_evidence(task_id), trace)
        self.assert_settled(task_id, (self.c, self.d), keys)
        self.no_clash_anywhere(task_id, (self.c, self.d))

    @NEEDS_BOTH
    def test_under_adjudicated_only_an_old_agreement_record_gives_way_to_the_adjudication(self):
        task_id = self.team_of_two("void-under-strict")
        keys = self.first_keys(task_id, 2)
        self.change_rule(task_id, ADJUDICATED_ONLY)
        self.two_members_vote(task_id, agreed=(keys[1],), divided=(keys[0],))   # 这档下不写记录
        outcome = self.change_rule(task_id, TWO_IN_AGREEMENT)                   # 改松：两人的记录补写进公共柜
        self.assertEqual([item["item_key"] for item in outcome["catch_up"]["seals"]], [keys[1]])
        old = self.collab_seals(task_id)[keys[1]]
        self.assertEqual((old["kind"], old["required"]),
                         ("unanimous", sorted([self.b.user_id, self.owner.user_id])))
        self.change_rule(task_id, ADJUDICATED_ONLY)        # 这张一致记录现在不够数：这条文献又是待筛
        self.assertEqual(self.voided_evidence(task_id), [], "没有新记录要写：旧记录没被动过")
        self.invite(task_id, self.c)
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_open(task_id, self.c, (keys[1],))
        self.assertEqual(self.vote(self.c, task_id, keys[1], decision="exclude").status_code, 200)   # 有分歧了
        self.owner_as_judge(task_id)
        self.adjudicate(task_id, self.owner, "screen", (keys[1],), decision="exclude")
        self.assertEqual(self.adjudicated_keys(task_id), [keys[1]])
        held = self.collab_seals(task_id)
        self.assertEqual(list(held), [keys[1]])
        self.assertEqual((held[keys[1]]["kind"], held[keys[1]]["seal_id"] != old["seal_id"]),
                         ("adjudicated", True))
        trace = self.voided_evidence(task_id)
        self.assertEqual(len(trace), 1, trace)
        receipt, evidence = trace[0]
        self.assertEqual((evidence["seal_id"], evidence["item_key"], evidence["rule"],
                          evidence["replaced_by_kind"], evidence["actor_user_id"]),
                         (old["seal_id"], keys[1], ADJUDICATED_ONLY, "adjudicated", self.owner.user_id))
        self.assertEqual(evidence["replaced_by"], held[keys[1]]["seal_id"])
        self.assertIn(evidence["replaced_by"], [item["seal_id"] for item in receipt["result"]["seals"]])
        self.assert_settled(task_id, (self.owner, self.b, self.c), (keys[1],))
        self.no_clash_anywhere(task_id, (self.owner, self.b, self.c))
        # 换回最松的那一档：被作废的那张不会回来，也不和裁决记录构成「记录打架」
        self.change_rule(task_id, ANY_SCREENER)
        self.assertEqual([seal["seal_id"] for seal in self.collab_seals(task_id).values()],
                         [held[keys[1]]["seal_id"]])
        self.no_clash_anywhere(task_id, (self.owner, self.b, self.c))

    @NEEDS_BOTH
    def test_the_last_vote_replaces_the_voters_own_old_one_person_record(self):
        task_id, keys = self._lone_records_of_the_only_screener("void-at-last-vote", 1)
        key = keys[0]
        library = self.library_file(self.b)
        old = self.library_seals(task_id, self.b)
        self.assertEqual([(seal["key"], seal["required"], seal["final"]) for seal in old],
                         [(key, [self.b.user_id], "include")])
        self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)   # 负责人也来筛
        self.assertEqual(self.vote(self.owner, task_id, key, decision="exclude").status_code, 200)   # 两个人意见不同
        self.assertEqual(self.voided_evidence(task_id, library), [])
        changed = self.vote(self.b, task_id, key, decision="exclude")   # b 改成排除：一致了，b 投的是最后一票
        self.assertEqual(changed.status_code, 200, changed.text[:300])
        held = self.library_seals(task_id, self.b)
        self.assertEqual([(seal["key"], seal["kind"], seal["final"], seal["required"]) for seal in held],
                         [(key, "unanimous", "exclude", sorted([self.b.user_id, self.owner.user_id]))])
        self.assertEqual(self.library_seals(task_id, self.owner), [], "记录写在投最后一票的人自己的库里")
        trace = self.voided_evidence(task_id, library)
        self.assertEqual(len(trace), 1, trace)
        receipt, evidence = trace[0]
        self.assertEqual((evidence["seal_id"], evidence["final_decision"], evidence["actor_user_id"],
                          evidence["rule"], evidence["replaced_by_kind"]),
                         (old[0]["seal_id"], "include", self.b.user_id, TWO_IN_AGREEMENT, "unanimous"))
        self.assertEqual((evidence["replaced_by"], evidence["origin"]), (held[0]["seal_id"], old[0]["origin"]))
        self.assertIn(evidence["replaced_by"], [item["seal_id"] for item in receipt["result"]["seals"]])
        self.assertTrue(evidence["voided_at"])
        self.assertEqual(self.voided_evidence(task_id), [], "个人库里的事不记到公共柜")
        self.assert_settled(task_id, (self.owner, self.b), (key,))
        self.no_clash_anywhere(task_id, (self.owner, self.b))

    @NEEDS_BOTH
    def test_on_the_desktop_an_old_one_person_record_is_left_alone(self):
        task_id, keys = self._lone_records_of_the_only_screener("void-on-the-desktop", 1)
        key = keys[0]
        library = self.library_file(self.b)
        old = self.library_seals(task_id, self.b)
        self.assertEqual([(seal["key"], seal["required"], seal["final"]) for seal in old],
                         [(key, [self.b.user_id], "include")])
        self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)   # 负责人也来筛
        self.assertEqual(self.vote(self.owner, task_id, key, decision="exclude").status_code, 200)
        with self._mode("desktop"):
            changed = self.vote(self.b, task_id, key, decision="exclude")   # 两个人一致了，b 投的是最后一票
            self.assertEqual(changed.status_code, 200, changed.text[:300])
        self.assertEqual(self.library_seals(task_id, self.b), old,
                         "桌面模式：旧记录没有被顶替，也没有写第二张")
        self.assertEqual(self.library_seals(task_id, self.owner), [])
        self.assertEqual(self.voided_evidence(task_id, library), [])

    # ------------------------------------------------------------------
    # 改松到「连一个人筛过的也算」：旧的一人记录和后来更完整的记录同时算数
    # ------------------------------------------------------------------
    def _old_lone_record_then_the_owner_agrees(self, label, count=1):
        """b 一个人筛时留下的一人记录；负责人来筛并同意第一条：两个人的记录写进负责人的库。"""
        task_id, keys = self._lone_records_of_the_only_screener(label, count)
        self.assertEqual(self.set_screening(task_id, self.owner, True).status_code, 200)
        self.assertEqual(self.vote(self.owner, task_id, keys[0]).status_code, 200)
        return task_id, keys

    def _library_state(self, task_id):
        return sorted((seal["library"], seal["key"], tuple(seal["required"]))
                      for seal in self.seals_everywhere(task_id))

    @NEEDS_BOTH
    def test_loosening_to_one_screener_keeps_a_reference_with_an_old_lone_record_and_a_later_agreement_settled(self):
        task_id, keys = self._old_lone_record_then_the_owner_agrees("loosen-with-old-lone-record", 2)
        key = keys[0]
        # b 的库里两张一人记录；负责人的库里一条两个人的记录（内容不一样）
        before = sorted([
            (self.library_file(self.b), keys[0], (self.b.user_id,)),
            (self.library_file(self.b), keys[1], (self.b.user_id,)),
            (self.library_file(self.owner), keys[0], tuple(sorted([self.b.user_id, self.owner.user_id])))])
        self.assertEqual(self._library_state(task_id), before)
        self.assert_settled(task_id, (self.owner, self.b), (key,))
        self.no_clash_anywhere(task_id, (self.owner, self.b))
        # 改到最松的那一档：两张记录现在都算数，同意的人多的那张说了算；
        # 不新写记录（补写换不掉别人库里的那张，再写一张只会让这条文献变成「记录打架」）
        outcome = self.change_rule(task_id, ANY_SCREENER)
        self.assertEqual(outcome["catch_up"]["seals"], [], outcome["catch_up"])
        self.assertEqual(self._library_state(task_id), before, "没有新写记录，也没有作废")
        self.assert_settled(task_id, (self.owner, self.b), keys)
        self.assert_refused(task_id, self.b, (key,))
        self.no_clash_anywhere(task_id, (self.owner, self.b))
        self.assertEqual(self.voided_evidence(task_id), [])
        # 改回默认那一档：照旧正常（第二条只有 b 一个人投过，这一档下不算数）
        self.change_rule(task_id, TWO_IN_AGREEMENT)
        self.assertEqual(self._library_state(task_id), before)
        self.assert_settled(task_id, (self.owner, self.b), (key,))
        self.assert_open(task_id, self.owner, (keys[1],))
        self.no_clash_anywhere(task_id, (self.owner, self.b))
        # 来回再换几轮：还是这几张记录，谁也没有变成「记录打架」
        for rule in (ANY_SCREENER, ADJUDICATED_ONLY, ANY_SCREENER, TWO_IN_AGREEMENT):
            self.change_rule(task_id, rule)
            self.assertEqual(self._library_state(task_id), before, rule)
            self.no_clash_anywhere(task_id, (self.owner, self.b))
        self.assert_settled(task_id, (self.owner, self.b), (key,))

    @NEEDS_BOTH
    def test_under_one_screener_a_library_with_an_old_lone_record_is_still_registered_beside_a_fuller_record(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.owner_with_an_adjudicator("loosen-register")   # 负责人筛，b 是裁决员
            keys = self.first_keys(task_id, 2)
            with mock.patch.object(runtime_switches, "UNANIMOUS_NEEDS_TWO", False):
                self.settle(task_id, (keys[0],), (self.owner,))           # 负责人的库里一张一人记录
            self.assertEqual(self.set_screening(task_id, self.b, True).status_code, 200)   # b 也来筛
            self.assertEqual(self.vote(self.b, task_id, keys[0]).status_code, 200)          # b 投最后一票：两个人的记录在 b 的库
            self.assertNotIn(self.owner.user_id, self.active_registrations(task_id))        # 负责人的库还没上清单
        self.assertIn(self.b.user_id, self.active_registrations(task_id))
        self.change_rule(task_id, ANY_SCREENER)                        # 两张记录现在都算数
        self.set_business_role(task_id, self.b, "coder")               # 一次名单管理：负责人的库这时上清单
        self.assertIn(self.owner.user_id, self.active_registrations(task_id),
                      "旧的一人记录不和同意的人更多的那张「对不上」：这间库照常登记")
        notes = self.management_results(task_id)[-1].get("source_notes") or []
        self.assertEqual([note for note in notes if note.get("issue") == "seal_collision"], [], notes)
        self.assert_settled(task_id, (self.owner, self.b), (keys[0],))
        self.no_clash_anywhere(task_id, (self.owner, self.b))

    @NEEDS_BOTH
    def test_under_one_screener_an_old_lone_record_does_not_stop_the_stage_above_from_being_adjudicated(self):
        task_id, keys = self._old_lone_record_then_the_owner_agrees("loosen-stage-above")
        key = keys[0]
        self.change_rule(task_id, ANY_SCREENER)                        # 旧的一人记录和两个人的记录现在都算数
        self.invite(task_id, self.c)                                   # 第三位筛选员：这条文献对他已经定下来，投不了初筛
        self.assertEqual(self.open(self.c, task_id).status_code, 200)
        self.assert_refused(task_id, self.c, (key,))
        # 复筛上三个人意见不一：初筛的「已定」要靠完成记录来认（三个人里有一个没投过初筛）
        self.assertEqual(self.vote(self.owner, task_id, key, "fulltext", "include").status_code, 200)
        self.assertEqual(self.vote(self.b, task_id, key, "fulltext", "exclude").status_code, 200)
        self.assertEqual(self.vote(self.c, task_id, key, "fulltext", "include").status_code, 200)
        session = self.arbitration_session(self.owner, task_id, "stage2")
        self.assertTrue(session[key]["ready"], session[key])
        self.no_clash_anywhere(task_id, (self.owner, self.b, self.c))

    @NEEDS_BOTH
    def test_two_records_that_both_count_but_disagree_are_left_alone(self):
        with mock.patch.object(runtime_switches, "COMPLETION_RECORDS_FINDABLE", False):
            task_id = self.team_of_two("damaged-voted", records=5)
            keys = self.first_keys(task_id, 3)
            self.settle(task_id, keys[:2], (self.b, self.owner))
            self.invite(task_id, self.c)
            self.assertEqual(self.open(self.c, task_id).status_code, 200)
            self.settle(task_id, keys[:2], (self.c,))       # 新人已经重筛：同一条文献有了第二份
        before = sorted(seal["seal_id"] for seal in self.seals_everywhere(task_id))
        self.assertEqual(len(before), 4)
        self.assertEqual(self.vote(self.c, task_id, keys[2]).status_code, 200)
        self.set_business_role(task_id, self.b, "coder")
        self.assertEqual(self.management_results(task_id)[-1].get("source_notes"),
                         [{"user_id": self.owner.user_id, "issue": "seal_collision",
                           "item_keys": sorted(keys[:2])}])
        self.assertEqual(sorted(seal["seal_id"] for seal in self.seals_everywhere(task_id)),
                         before, "两份都还在，谁也没被作废")
        self.assertEqual(self.voided_evidence(task_id), [])


# 上一步的测试类带着 24 条场景；这个子类只借它的工具，所以把继承来的场景摘掉。
for _inherited in tuple(dir(records.SettledRecordsTests)):
    if _inherited.startswith("test_"):
        setattr(SettledRuleTests, _inherited, None)
del _inherited


class SupersedeSealStorageTests(unittest.TestCase):
    """存储层「换掉一张记录」这个入口自己的规矩：一次性的临时库，不经过接口。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rf_settled_supersede_")
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "library.db"
        with closing(sqlite3.connect(str(self.path))):
            pass
        facts.prepare_team_terminal_facts(self.path)
        self.conn = records.borrowed(self.path)
        self.conn.execute("ROLLBACK")
        self.conn.execute("BEGIN IMMEDIATE")
        self.addCleanup(records.release, self.conn)

    def stored_ids(self) -> list[str]:
        return [row[0] for row in self.conn.execute("SELECT seal_id FROM team_terminal_seals")]

    def stored(self, key="K1"):
        return facts.read_seal_on(self.conn, task_instance_id="instance-1", stage="stage1", item_key=key)

    def test_the_old_record_comes_back_in_full_and_the_table_still_refuses_plain_changes(self):
        old = facts.append_seal_on(self.conn, storage_tests.make_payload(final_decision="exclude"),
                                   origin="actor")
        gone = facts.supersede_seal_on(
            self.conn, old["seal_id"],
            storage_tests.make_payload(final_decision="include", sealed_at=storage_tests.STAMP2),
            origin="actor")
        self.assertEqual(gone, old)
        self.assertEqual(len(self.stored_ids()), 1, "一间库一条文献还是只有一张记录")
        self.assertNotIn(old["seal_id"], self.stored_ids())
        current = self.stored()
        self.assertEqual((current["payload"]["final_decision"], current["origin"]), ("include", "actor"))
        self.assertNotEqual(current["seal_id"], old["seal_id"])
        for statement in ("DELETE FROM team_terminal_seals",
                          "UPDATE team_terminal_seals SET final_decision='exclude'"):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(statement)
        triggers = {row[0] for row in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        self.assertEqual(triggers, {facts.TRIGGER_NO_UPDATE, facts.TRIGGER_NO_DELETE})
        self.assertEqual(self.stored_ids(), [current["seal_id"]])

    def test_an_adjudicated_record_never_gives_way(self):
        final = facts.append_seal_on(self.conn, storage_tests.make_payload(kind="adjudicated"),
                                     origin="collab")
        with self.assertRaises(facts.TerminalFactsPayloadInvalid):
            facts.supersede_seal_on(
                self.conn, final["seal_id"],
                storage_tests.make_payload(kind="adjudicated", final_decision="exclude"),
                origin="collab")
        self.assertEqual(self.stored_ids(), [final["seal_id"]])

    def test_the_new_record_must_be_for_the_same_reference_and_say_something_else(self):
        old = facts.append_seal_on(self.conn, storage_tests.make_payload(), origin="actor")
        cases = (
            ("the same content", old["seal_id"], storage_tests.make_payload()),
            ("another reference", old["seal_id"],
             storage_tests.make_payload(item_key="K2", final_decision="exclude")),
            ("another stage", old["seal_id"],
             storage_tests.make_payload(stage="stage2", final_decision="exclude")),
            ("no such record", "f" * 64, storage_tests.make_payload(final_decision="exclude")),
        )
        for label, seal_id, payload in cases:
            with self.subTest(case=label), self.assertRaises(facts.TerminalFactsPayloadInvalid):
                facts.supersede_seal_on(self.conn, seal_id, payload, origin="actor")
        self.assertEqual(self.stored_ids(), [old["seal_id"]])

    @NEEDS_SETTING
    def test_only_a_record_the_rule_no_longer_counts_gives_way(self):
        two_people = facts.append_seal_on(self.conn, storage_tests.make_payload(), origin="actor")
        self.assertEqual(len(two_people["payload"]["required_uids"]), 2)
        later = storage_tests.make_payload(final_decision="exclude", sealed_at=storage_tests.STAMP2)
        with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}):
            # 默认那一档：两个人的记录够数，新记录不给它让路，也不动它
            self.assertEqual(lifecycle.write_settling_record(self.conn, later, origin="actor",
                                                             rule=TWO_IN_AGREEMENT, actor_uid=1),
                             (None, []))
            self.assertEqual(self.stored_ids(), [two_people["seal_id"]])
            # 「只认裁决过的」那一档：它不够数了，裁决记录顶上，证据记全
            record, evidence = lifecycle.write_settling_record(
                self.conn, storage_tests.make_payload(kind="adjudicated"), origin="collab",
                rule=ADJUDICATED_ONLY, actor_uid=7)
        self.assertEqual([item["seal_id"] for item in evidence], [two_people["seal_id"]])
        self.assertEqual((evidence[0]["replaced_by"], evidence[0]["replaced_by_kind"],
                          evidence[0]["rule"], evidence[0]["actor_user_id"]),
                         (record["seal_id"], "adjudicated", ADJUDICATED_ONLY, 7))
        self.assertEqual(evidence[0]["payload"], two_people["payload"])
        self.assertEqual((record["payload"]["kind"], record["seal_id"] != two_people["seal_id"]),
                         ("adjudicated", True))
        self.assertEqual(self.stored_ids(), [record["seal_id"]])
        with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}):
            self.assertEqual(lifecycle.write_settling_record(
                self.conn, later, origin="actor", rule=ADJUDICATED_ONLY, actor_uid=7), (None, []),
                "裁决记录永远够数：同样的话再来说一遍也不作废它")
        self.assertEqual(self.stored_ids(), [record["seal_id"]])

    @NEEDS_SETTING
    def test_outside_the_server_mode_nothing_gives_way(self):
        """桌面模式下这一项不存在：不够数的旧记录照样挡着，和上一步一样。"""
        lone = facts.append_seal_on(
            self.conn,
            storage_tests.make_payload(roster=storage_tests.default_roster()[:2], required_uids=[2]),
            origin="actor")
        self.assertEqual(len(lone["payload"]["required_uids"]), 1)
        adjudicated = storage_tests.make_payload(kind="adjudicated")
        with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "desktop"}):
            self.assertFalse(lifecycle.is_under_count_agreement(lone, TWO_IN_AGREEMENT))
            self.assertFalse(lifecycle.is_under_count_agreement(lone, ADJUDICATED_ONLY))
            self.assertEqual(lifecycle.write_settling_record(
                self.conn, adjudicated, origin="collab", rule=TWO_IN_AGREEMENT, actor_uid=7),
                (None, []))
        self.assertEqual(self.stored_ids(), [lone["seal_id"]], "桌面模式：旧记录还在，没写第二张")
        with mock.patch.dict(os.environ, {"REVIEWFLOW_MODE": "server"}):
            self.assertTrue(lifecycle.is_under_count_agreement(lone, TWO_IN_AGREEMENT))
            with mock.patch.object(runtime_switches, "SETTLED_RULE_SETTING", False):
                self.assertFalse(lifecycle.is_under_count_agreement(lone, TWO_IN_AGREEMENT))
                self.assertEqual(lifecycle.write_settling_record(
                    self.conn, adjudicated, origin="collab", rule=TWO_IN_AGREEMENT, actor_uid=7),
                    (None, []), "开关关着：也不作废")
        self.assertEqual(self.stored_ids(), [lone["seal_id"]])
