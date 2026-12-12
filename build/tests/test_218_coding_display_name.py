# -*- coding: utf-8 -*-
"""编码记录旁边的账号名：查得到就显示名字，查不到就显示编号。

编码员、核对员、冻结人在库里存的都是账号编号。名字只是给人看的：账号已经
不存在、或者账号库一时读不出来，不能让整份数据跟着读不出来——这时显示编号。
直接调模块里的小函数，不需要起服务。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from custom_backend.coding_consensus_api import _display_name  # noqa: E402


class CodingDisplayNameTest(unittest.TestCase):
    def test_name_comes_from_the_account_store(self):
        asked = []

        def username_of(user_id):
            asked.append(user_id)
            return "wangwu"

        self.assertEqual(_display_name(username_of, "12"), "wangwu")
        self.assertEqual(asked, [12], "the stored text is handed over as an account number")

    def test_blanks_around_a_name_are_dropped(self):
        self.assertEqual(_display_name(lambda _uid: "  wangwu \n", 12), "wangwu")

    def test_missing_account_shows_the_number(self):
        for answer in ("", "   ", None):
            with self.subTest(answer=answer):
                self.assertEqual(_display_name(lambda _uid: answer, "12"), "12")

    def test_unreadable_account_store_shows_the_number(self):
        def username_of(_uid):
            raise OSError("account store is busy")

        self.assertEqual(_display_name(username_of, "12"), "12")

    def test_no_resolver_shows_the_number(self):
        self.assertEqual(_display_name(None, 12), "12")
        self.assertEqual(_display_name(None, "12"), "12")

    def test_text_that_is_not_an_account_number_is_left_alone(self):
        calls = []

        def username_of(user_id):
            calls.append(user_id)
            return "someone"

        self.assertEqual(_display_name(username_of, "legacy-name"), "legacy-name")
        self.assertEqual(calls, [], "only account numbers are looked up")
