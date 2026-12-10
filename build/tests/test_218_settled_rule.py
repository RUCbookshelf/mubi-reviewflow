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
- 桌面模式没有这一项，行为和上一步一样；开关关掉时所有任务都是默认那一档。

直接读 SQLite 只用来从合成任务里取证，从不写。
"""
from __future__ import annotations

import gc
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import test_218_settled_records as records  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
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


# 上一步的测试类带着 24 条场景；这个子类只借它的工具，所以把继承来的场景摘掉。
for _inherited in tuple(dir(records.SettledRecordsTests)):
    if _inherited.startswith("test_"):
        setattr(SettledRuleTests, _inherited, None)
del _inherited
