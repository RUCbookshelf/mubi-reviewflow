# -*- coding: utf-8 -*-
"""IRL-3 检索质检 M4 · PRESS 复核钉子（任务书 §3.4 / 设计 §8、§10）。

覆盖：

- 六维状态机与状态推导（``not_started`` → ``submitted`` → ``confirmed``）；
- 作者自查 201；另一参与者同行 201；**同一用户提交同行被拒 409**
  ``peer_requires_other_user``；
- 非回执属主更新 → 403 ``not_review_owner``；作者只能回应意见，不能改状态；
- ``expected_revision`` 冲突 409；缺失 → 400 ``expected_revision_required``；
- 每次写入记录前后状态与操作者（``events``）；
- 策略修订后旧回执仍可读，且显示为 ``superseded``；当前版状态独立；
- 附录仅在存在回执时追加复核段（无回执时逐字节不变）；
- 回执明细导出（CSV/JSON）；
- 单人任务能力位 ``peer_review:false``；
- 伪造操作者字段被忽略（服务端确定 user_id/username，D3-10）；
- 评审人不得覆盖作者写的回复（两账号真实走查，D3-2/D3-13）。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

fixture = tempfile.TemporaryDirectory(prefix="rf_irl3_press_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import search_quality as quality  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402

# D3-19（规程 §3/§4）：测试只写各自的隔离临时目录，不写硬编码共享目录。
# 交付时若需收集请求/响应样例，显式设置 RF_IRL3_SAMPLES 指向目标目录。
BASE = os.environ.get("RF_IRL3_SAMPLES") or str(
    Path(fixture.name) / "samples")

DIMENSIONS = list(quality.PRESS_DIMENSIONS)


def _dump(name: str, payload: object) -> None:
    try:
        target = Path(BASE)
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8")
    except OSError:
        pass


def _make_user(prefix: str) -> tuple[dict, dict]:
    username = f"{prefix}@example.test"
    user = auth_mod.create_user(username, f"{prefix}-Pass-2026!")
    return user, {"Authorization": "Bearer " +
                  auth_mod.create_access_token(user["id"], user["username"])}


def _all_checks(state: str = "confirmed", **overrides) -> list[dict]:
    checks = []
    for index, dimension in enumerate(DIMENSIONS):
        entry = {"dimension": dimension, "state": state}
        if state == "confirmed":
            entry["locator"] = {"kind": "line", "start_line": index + 1,
                                "end_line": index + 1}
        checks.append(entry)
    for dimension, payload in overrides.items():
        for entry in checks:
            if entry["dimension"] == dimension:
                entry.update(payload)
    return checks


class PressPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.auth = _make_user("irl3press-owner")
        cls.member, cls.member_auth = _make_user("irl3press-member")
        cls.outsider, cls.outsider_auth = _make_user("irl3press-outsider")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        response = self.client.post(
            "/api/tasks", json={"name": f"irl3-press-{self._testMethodName}"},
            headers=self.auth)
        self.assertIn(response.status_code, (200, 201), response.text)
        self.task = response.json()["task_id"]
        self.info = tasks_mod.find_task(self.task, DATA_DIR)
        self.base = f"/api/tasks/{self.task}/search-strategy/quality"
        self.sbase = f"/api/tasks/{self.task}/search-strategy"

    # ---- 共享构造 -------------------------------------------------------
    def _strategy(self, query: str = "a[tiab] AND b[tiab]") -> int:
        response = self.client.post(
            f"{self.sbase}/strategies",
            json={"title": "main", "database": "pubmed", "query_text": query},
            headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["strategy"]["id"]

    def _invite(self) -> None:
        response = self.client.post(
            f"/api/tasks/{self.task}/collaboration/invite",
            json={"username": self.member["username"], "role": "coder"},
            headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)

    def _review(self, strategy_id: int, mode: str = "self",
                headers: dict | None = None) -> dict:
        response = self.client.post(
            f"{self.base}/press-reviews",
            json={"strategy_id": strategy_id, "mode": mode},
            headers=headers or self.auth)
        return response

    def _put(self, review_id: int, payload: dict,
             headers: dict | None = None) -> dict:
        return self.client.put(f"{self.base}/press-reviews/{review_id}",
                               json=payload, headers=headers or self.auth)

    # ---- 基本状态 -------------------------------------------------------
    def test_self_review_has_six_not_started_checks(self):
        strategy = self._strategy()
        response = self._review(strategy)
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        _dump("press.create.self.ok.json", body)
        self.assertEqual(body["mode"], "self")
        self.assertEqual(body["status"], "draft")
        self.assertEqual(body["revision"], 1)
        self.assertEqual([row["dimension"] for row in body["checks"]],
                         DIMENSIONS)
        self.assertTrue(all(row["state"] == "not_started"
                            for row in body["checks"]))
        self.assertEqual(body["author"]["username"],
                         self.owner["username"])
        self.assertEqual(body["reviewer"]["username"],
                         self.owner["username"])
        self.assertEqual(body["events_count"], 1)
        self.assertEqual(body["events"][0]["action"], "create")

    def test_peer_requires_another_user(self):
        strategy = self._strategy()
        response = self._review(strategy, mode="peer")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "peer_requires_other_user")
        _dump("press.create.peer_same_user.err.json", response.json())

    def test_self_mode_requires_author(self):
        strategy = self._strategy()
        self._invite()
        response = self._review(strategy, mode="self", headers=self.member_auth)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "self_review_requires_author")
        _dump("press.create.self_not_author.err.json", response.json())

    def test_peer_review_by_other_participant(self):
        strategy = self._strategy()
        self._invite()
        response = self._review(strategy, mode="peer", headers=self.member_auth)
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        _dump("press.create.peer.ok.json", body)
        self.assertEqual(body["mode"], "peer")
        self.assertEqual(body["author"]["user_id"], self.owner["id"])
        self.assertEqual(body["reviewer"]["user_id"], self.member["id"])

    def test_non_participant_cannot_create_peer_review(self):
        strategy = self._strategy()
        response = self._review(strategy, mode="peer",
                                headers=self.outsider_auth)
        self.assertEqual(response.status_code, 403, response.text)

    def test_repeat_create_is_idempotent(self):
        strategy = self._strategy()
        first = self._review(strategy).json()
        second = self._review(strategy).json()
        self.assertEqual(first["review_id"], second["review_id"])
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])

    # ---- 状态机 ---------------------------------------------------------
    def test_status_derivation(self):
        self.assertEqual(quality.press_review_status(
            [{"state": "not_started"}] * 6), "draft")
        self.assertEqual(quality.press_review_status(
            [{"state": "confirmed"}] * 6), "confirmed")
        self.assertEqual(quality.press_review_status(
            [{"state": "not_applicable"}] * 6), "confirmed")
        # 六项都离开 not_started 但仍有未解决意见 → submitted（设计 §8.1）
        self.assertEqual(quality.press_review_status(
            [{"state": "confirmed"}] * 5 + [{"state": "comment"}]), "submitted")
        # 有意见但仍有未开始项 → draft
        self.assertEqual(quality.press_review_status(
            [{"state": "comment"}] + [{"state": "not_started"}] * 5), "draft")
        self.assertEqual(quality.press_review_status(
            [{"state": "in_progress"}] * 6), "submitted")

    def test_confirm_all_yields_confirmed(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        response = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": _all_checks(), "submit": True})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        _dump("press.update.confirmed.ok.json", body)
        self.assertEqual(body["status"], "confirmed")
        self.assertEqual(body["progress"]["done"], 6)
        self.assertEqual(body["revision"], review["revision"] + 1)
        confirmed = [row for row in body["checks"]
                     if row["state"] == "confirmed"]
        self.assertTrue(all(row["confirmed_by"] == self.owner["username"]
                            for row in confirmed))
        actions = [event["action"] for event in body["events"]]
        self.assertIn("confirm", actions)
        self.assertIn("submit", actions)
        # 每个事件都记录操作者与前后态
        for event in body["events"]:
            self.assertEqual(event["actor"]["user_id"], self.owner["id"])
            self.assertIn("before", event)
            self.assertIn("after", event)

    def test_comment_blocks_confirmation(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        checks = _all_checks()
        checks[1]["state"] = "comment"
        checks[1]["comment"] = "第 2 行缺少括号"
        body = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": checks}).json()
        self.assertEqual(body["status"], "submitted")
        self.assertEqual(body["progress"]["changes_requested"], 1)

    def test_submit_with_not_started_is_rejected(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        response = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[0], "state": "confirmed"}],
            "submit": True})
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "press_submit_incomplete")
        self.assertEqual(len(detail["params"]["remaining"]), 5)
        _dump("press.update.submit_incomplete.err.json", response.json())

    # ---- 权限 -----------------------------------------------------------
    def test_only_reviewer_may_update_review(self):
        strategy = self._strategy()
        self._invite()
        review = self._review(strategy, mode="peer",
                              headers=self.member_auth).json()
        # 作者不能替同行评审人确认/改状态（只能回应意见）
        response = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[0], "state": "confirmed"}]},
            headers=self.auth)
        self.assertEqual(response.status_code, 403, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["error_code"], "not_review_owner")
        self.assertEqual(detail["params"]["reason"], "author_response_only")
        _dump("press.update.not_owner.err.json", response.json())

    def test_author_may_respond_to_comment(self):
        strategy = self._strategy()
        self._invite()
        review = self._review(strategy, mode="peer",
                              headers=self.member_auth).json()
        updated = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[1], "state": "comment",
                        "comment": "请补括号", "locator": {
                            "kind": "line", "start_line": 1}}]},
            headers=self.member_auth).json()
        response = self._put(updated["review_id"], {
            "expected_revision": updated["revision"],
            "checks": [{"dimension": DIMENSIONS[1],
                        "response": "已在第 1 行补括号"}]},
            headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        check = next(row for row in body["checks"]
                     if row["dimension"] == DIMENSIONS[1])
        self.assertEqual(check["response"], "已在第 1 行补括号")
        self.assertEqual(check["state"], "comment")  # 状态仍由评审人决定
        respond_events = [event for event in body["events"]
                          if event["action"] == "respond"]
        self.assertTrue(respond_events)
        self.assertEqual(respond_events[-1]["actor"]["role"], "author")
        self.assertEqual(respond_events[-1]["actor"]["user_id"],
                         self.owner["id"])

    def test_reviewer_cannot_overwrite_author_response(self):
        """评审人不得覆盖作者写的回复（D3-2/D3-13，B 的 F3；两账号真实走查）。"""
        strategy = self._strategy()
        self._invite()
        review = self._review(strategy, mode="peer",
                              headers=self.member_auth).json()
        # 评审人置 comment
        updated = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[2], "state": "comment",
                        "comment": "主题词不够", "locator": {
                            "kind": "line", "start_line": 2}}]},
            headers=self.member_auth).json()
        # 作者写回复
        responded = self._put(updated["review_id"], {
            "expected_revision": updated["revision"],
            "checks": [{"dimension": DIMENSIONS[2],
                        "response": "作者答复：已补 MeSH"}]},
            headers=self.auth)
        self.assertEqual(responded.status_code, 200, responded.text)
        body = responded.json()
        check = next(row for row in body["checks"]
                     if row["dimension"] == DIMENSIONS[2])
        self.assertEqual(check["response"], "作者答复：已补 MeSH")
        self.assertEqual(check["response_by"], "author")
        confirmed = self._put(body["review_id"], {
            "expected_revision": body["revision"],
            "checks": [{"dimension": DIMENSIONS[2], "state": "confirmed",
                        "response": check["response"]}]},
            headers=self.member_auth)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        body = confirmed.json()
        self.assertEqual(body["checks"][2]["response_by"], "author")
        # 评审人再 PUT 改写回复 → 403 not_review_owner，且原文未被抹掉
        overwrite = self._put(body["review_id"], {
            "expected_revision": body["revision"],
            "checks": [{"dimension": DIMENSIONS[2],
                        "response": "reviewer overwrote"}]},
            headers=self.member_auth)
        self.assertEqual(overwrite.status_code, 403, overwrite.text)
        detail = overwrite.json()["detail"]
        self.assertEqual(detail["error_code"], "not_review_owner")
        self.assertEqual(detail["params"]["reason"],
                         "response_owned_by_author")
        _dump("press.update.response_owned_by_author.err.json",
              overwrite.json())
        reread = self.client.get(
            f"{self.base}/press-reviews/{body['review_id']}",
            headers=self.auth)
        self.assertEqual(reread.status_code, 200, reread.text)
        kept = next(row for row in reread.json()["checks"]
                    if row["dimension"] == DIMENSIONS[2])
        self.assertEqual(kept["response"], "作者答复：已补 MeSH")
        # 作者自己可更新自己的回复（不是越权）
        again = self._put(body["review_id"], {
            "expected_revision": body["revision"],
            "checks": [{"dimension": DIMENSIONS[2],
                        "response": "作者补充：再改一版"}]},
            headers=self.auth)
        self.assertEqual(again.status_code, 200, again.text)

    def test_outsider_cannot_read_reviews(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        response = self.client.get(
            f"{self.base}/press-reviews/{review['review_id']}",
            headers=self.outsider_auth)
        self.assertEqual(response.status_code, 403, response.text)

    # ---- 并发 -----------------------------------------------------------
    def test_revision_conflict(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        first = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[0], "state": "in_progress"}]})
        self.assertEqual(first.status_code, 200, first.text)
        stale = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[0], "state": "confirmed"}]})
        self.assertEqual(stale.status_code, 409, stale.text)
        detail = stale.json()["detail"]
        self.assertEqual(detail["error_code"], "revision_conflict")
        self.assertEqual(detail["params"]["actual_revision"], 2)
        _dump("press.update.revision_conflict.err.json", stale.json())

    def test_simultaneous_review_updates_cannot_overwrite_same_revision(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        synchronize = Barrier(2)
        clean = quality._clean_checks

        def clean_together(*args, **kwargs):
            result = clean(*args, **kwargs)
            synchronize.wait(timeout=10)
            return result

        def edit(dimension):
            return self._put(review["review_id"], {
                "expected_revision": 1,
                "checks": [{"dimension": dimension, "state": "in_progress"}],
            })

        with patch.object(quality, "_clean_checks", clean_together):
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(edit, DIMENSIONS[:2]))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        body = self.client.get(f"{self.base}/press-reviews/{review['review_id']}",
                               headers=self.auth).json()
        self.assertEqual(body["revision"], 2)
        self.assertEqual(body["events_count"], 2)
        self.assertEqual(sum(row["state"] == "in_progress" for row in body["checks"]), 1)

    def test_review_pins_draft_query_and_allows_a_new_version(self):
        strategy = self._strategy("alpha[tiab]")
        path = f"{self.sbase}/strategies/{strategy}"
        receipt = self._review(strategy).json()
        self.assertEqual(receipt["strategy"]["query_text"], "alpha[tiab]")
        changed = self.client.put(path, json={"query_text": "beta[tiab]"}, headers=self.auth)
        deleted = self.client.delete(path, headers=self.auth)
        for attempt in (changed, deleted):
            self.assertEqual(attempt.status_code, 409, attempt.text)
            self.assertEqual(attempt.json()["detail"]["error_code"], "strategy_has_press_review")
        renamed = self.client.put(path, json={"title": "Renamed"}, headers=self.auth)
        self.assertEqual(renamed.status_code, 200, renamed.text)
        revision = self.client.post(path + "/revise", headers=self.auth)
        self.assertEqual(revision.status_code, 201, revision.text)
        new_id = revision.json()["strategy"]["id"]
        edit = self.client.put(f"{self.sbase}/strategies/{new_id}",
                               json={"query_text": "beta[tiab]"}, headers=self.auth)
        self.assertEqual(edit.status_code, 200, edit.text)
        old = self.client.get(f"{self.base}/press-reviews/{receipt['review_id']}", headers=self.auth)
        self.assertEqual(old.status_code, 200, old.text)
        self.assertEqual(old.json()["status"], "superseded")
        self.assertEqual(old.json()["strategy"]["query_text"], "alpha[tiab]")

    def test_missing_expected_revision_is_400(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        response = self._put(review["review_id"], {
            "checks": [{"dimension": DIMENSIONS[0], "state": "in_progress"}]})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "expected_revision_required")
        _dump("press.update.missing_revision.err.json", response.json())

    def test_invalid_dimension_and_state_are_400(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        bad_dimension = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": "not_a_dimension", "state": "confirmed"}]})
        self.assertEqual(bad_dimension.status_code, 400, bad_dimension.text)
        self.assertEqual(bad_dimension.json()["detail"]["error_code"],
                         "check_dimension_invalid")
        _dump("press.update.bad_dimension.err.json", bad_dimension.json())
        bad_state = self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": [{"dimension": DIMENSIONS[0], "state": "done"}]})
        self.assertEqual(bad_state.status_code, 400, bad_state.text)
        self.assertEqual(bad_state.json()["detail"]["error_code"],
                         "check_state_invalid")
        _dump("press.update.bad_state.err.json", bad_state.json())

    # ---- 操作者由服务端确定（D3-10） -------------------------------------
    def test_client_supplied_actor_is_ignored(self):
        strategy = self._strategy()
        response = self.client.post(
            f"{self.base}/press-reviews",
            json={"strategy_id": strategy, "mode": "self",
                  "reviewer_user_id": 999,
                  "reviewer_username": "impostor@example.test"},
            headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["reviewer"]["user_id"], self.owner["id"])
        self.assertEqual(body["reviewer"]["username"], self.owner["username"])

    # ---- 策略修订 -------------------------------------------------------
    def test_old_review_readable_after_revision_and_marked_superseded(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        self._put(review["review_id"], {
            "expected_revision": review["revision"],
            "checks": _all_checks(), "submit": True})
        revised = self.client.post(
            f"{self.sbase}/strategies/{strategy}/revise", headers=self.auth)
        self.assertEqual(revised.status_code, 201, revised.text)
        new_strategy = revised.json()["strategy"]["id"]
        self.assertNotEqual(new_strategy, strategy)

        old = self.client.get(f"{self.base}/press-reviews/{review['review_id']}",
                              headers=self.auth)
        self.assertEqual(old.status_code, 200, old.text)
        body = old.json()
        _dump("press.get.superseded.ok.json", body)
        self.assertEqual(body["status"], "superseded")
        self.assertEqual(body["stored_status"], "confirmed")

        listing = self.client.get(
            f"{self.base}/press-reviews?strategy_id={strategy}&version=1",
            headers=self.auth).json()
        self.assertEqual([row["review_id"] for row in listing["items"]],
                         [review["review_id"]])
        self.assertEqual(listing["items"][0]["status"], "superseded")

        # 当前版 = 策略当前定稿行；旧条目未定稿前 current 为空
        current = self.client.get(f"{self.base}/press-reviews?current=true",
                                  headers=self.auth).json()
        self.assertEqual(current["items"], [])

        new_review = self._review(new_strategy).json()
        self.assertEqual(new_review["status"], "draft")
        # 旧策略定稿 → current 只汇总定稿行的回执（新草稿尚未定稿）
        finalized = self.client.post(
            f"{self.sbase}/strategies/{strategy}/finalize", json={},
            headers=self.auth)
        self.assertEqual(finalized.status_code, 200, finalized.text)
        current = self.client.get(f"{self.base}/press-reviews?current=true",
                                  headers=self.auth).json()
        self.assertEqual([row["review_id"] for row in current["items"]],
                         [review["review_id"]])

    # ---- 附录 -----------------------------------------------------------
    def test_appendix_unchanged_without_receipts(self):
        strategy = self._strategy()
        finalize = self.client.post(
            f"{self.sbase}/strategies/{strategy}/finalize", json={},
            headers=self.auth)
        self.assertEqual(finalize.status_code, 200, finalize.text)
        appendix = self.client.get(f"{self.sbase}/appendix?format=text",
                                   headers=self.auth)
        self.assertEqual(appendix.status_code, 200, appendix.text)
        self.assertNotIn("复核回执", appendix.text)
        self.assertNotIn("未完成项", appendix.text)

    def test_appendix_appends_receipts_with_version_and_unfinished(self):
        strategy = self._strategy()
        self._invite()
        review = self._review(strategy).json()
        checks = _all_checks(state="not_started")
        checks[0] = {"dimension": DIMENSIONS[0], "state": "confirmed",
                     "locator": {"kind": "line", "start_line": 1,
                                 "end_line": 1}}
        self._put(review["review_id"], {"expected_revision": review["revision"],
                                        "checks": checks})
        peer = self._review(strategy, mode="peer",
                            headers=self.member_auth).json()
        peer_checks = _all_checks()
        peer_checks[1] = {"dimension": DIMENSIONS[1], "state": "comment",
                          "comment": "请补括号",
                          "locator": {"kind": "line", "start_line": 4,
                                      "end_line": 4}}
        self._put(peer["review_id"], {"expected_revision": peer["revision"],
                                      "checks": peer_checks},
                  headers=self.member_auth)
        finalize = self.client.post(
            f"{self.sbase}/strategies/{strategy}/finalize", json={},
            headers=self.auth)
        self.assertEqual(finalize.status_code, 200, finalize.text)

        appendix = self.client.get(f"{self.sbase}/appendix?format=text",
                                   headers=self.auth)
        self.assertEqual(appendix.status_code, 200, appendix.text)
        text = appendix.text
        _dump("press.appendix.ok.json", {"text": text})
        self.assertIn("### 复核回执（版本 1）", text)
        self.assertIn("自查：1/6 已完成", text)
        self.assertIn(self.member["username"], text)
        self.assertIn("未完成项：", text)
        self.assertIn("第 4 行", text)
        # 版本来自回执绑定的策略版本，而非「最新版」
        self.assertNotIn("（版本 2）", text)

    def test_appendix_details_export(self):
        strategy = self._strategy()
        review = self._review(strategy).json()
        self._put(review["review_id"], {
            "expected_revision": review["revision"], "checks": _all_checks()})
        csv_response = self.client.get(
            f"{self.base}/appendix-quality?format=csv", headers=self.auth)
        self.assertEqual(csv_response.status_code, 200, csv_response.text)
        body = csv_response.text
        _dump("press.appendix_quality.csv.ok.json", {"csv": body})
        self.assertTrue(body.startswith("\ufeff"))
        self.assertIn("dimension", body.splitlines()[0])
        self.assertIn(DIMENSIONS[0], body)
        self.assertEqual(len(body.strip().splitlines()), 1 + 6)

        json_response = self.client.get(
            f"{self.base}/appendix-quality?format=json", headers=self.auth)
        self.assertEqual(json_response.status_code, 200, json_response.text)
        payload = json_response.json()
        self.assertEqual(len(payload["reviews"]), 1)
        self.assertEqual(len(payload["reviews"][0]["checks"]), 6)

        bad = self.client.get(f"{self.base}/appendix-quality?format=xml",
                              headers=self.auth)
        self.assertEqual(bad.status_code, 400, bad.text)
        self.assertEqual(bad.json()["detail"]["error_code"],
                         "export_format_invalid")
        _dump("press.appendix_quality.bad_format.err.json", bad.json())

    # ---- 能力位 ---------------------------------------------------------
    def test_solo_task_reports_peer_review_false(self):
        body = self.client.get(f"{self.base}/capabilities",
                                headers=self.auth).json()
        _dump("capabilities.solo.ok.json", body)
        self.assertTrue(body["actions"]["write"])
        self.assertFalse(body["actions"]["peer_review"])
        self.assertTrue(body["modules"]["m4_press_review"])
        self.assertEqual(body["limits"]["press_dimensions"], 6)

    def test_team_task_reports_peer_review_true(self):
        self._invite()
        body = self.client.get(f"{self.base}/capabilities",
                                headers=self.auth).json()
        self.assertTrue(body["actions"]["peer_review"])

    def test_unknown_strategy_is_404(self):
        response = self._review(999999)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "strategy_not_found")

    def test_strategy_version_mismatch_is_409(self):
        strategy = self._strategy()
        response = self.client.post(
            f"{self.base}/press-reviews",
            json={"strategy_id": strategy, "mode": "self",
                  "strategy_version": 7},
            headers=self.auth)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "strategy_version_mismatch")

    def test_unknown_review_is_structured_404(self):
        response = self.client.get(f"{self.base}/press-reviews/999999",
                                   headers=self.auth)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "press_review_not_found")


if __name__ == "__main__":
    unittest.main()
