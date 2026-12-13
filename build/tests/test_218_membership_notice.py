# -*- coding: utf-8 -*-
"""2.1.8 「你已被移出 / 加入团队任务」的通知按任务编号指认任务（custom_backend.events）。

任务可以重名。通知原来只带任务名，页面靠「名单里还有没有同名的任务」判断是不
是真被移出了：另一个同名任务还在名单里时，提示被吞掉；都不在了，又可能对别的
同名任务误报。现在通知同时带任务编号，页面按编号对（页面的判断见
build/tests/frontend_membership_notice.test.cjs）。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from custom_backend import events  # noqa: E402


class MembershipNoticeTests(unittest.TestCase):
    def test_the_notice_names_the_task_by_id_and_only_shows_the_name(self):
        with mock.patch.object(events.BUS, "publish") as publish:
            events.notify_tasks_changed(7, "revoked", "系统综述", "task-42")
        publish.assert_called_once_with(7, {
            "type": "tasks-changed", "reason": "revoked",
            "task_id": "task-42", "task_name": "系统综述"})

    def test_every_place_that_notifies_a_member_passes_the_task_id(self):
        source = (REPO_ROOT / "custom_backend" / "main.py").read_text(encoding="utf-8")
        calls = [line.strip() for line in source.splitlines()
                 if "notify_tasks_changed(" in line and not line.startswith("from ")]
        # 四处：邀请成员的两条分支（新成员、已在名单上的人）、撤销角色的两条分支（收回角色、
        # 移出任务）。原来另有两处在没人调用的「授予角色」接口里，那个接口这一版删掉了。
        self.assertEqual(len(calls), 4, calls)
        for call in calls:
            self.assertRegex(call, r'^notify_tasks_changed\([^)]+, "(invited|revoked)", '
                                     r'info\.display_name, info\.task_id\)$', call)

    def test_no_other_module_notifies_members_without_the_task_id(self):
        for path in sorted((REPO_ROOT / "custom_backend").glob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "notify_tasks_changed(" in line and not line.startswith(("from ", "def ")):
                    self.assertEqual(path.name, "main.py", f"{path.name}:{number}: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
