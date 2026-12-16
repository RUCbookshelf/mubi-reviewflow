"""Pause a real recount and check which requests have to wait for it."""
from __future__ import annotations

import os
import runpy
import sqlite3
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import test_218_team_state as fixtures

from coscreen import db, runtime_switches, task_collaboration
from custom_backend import task_writes, team_progress
from custom_backend.team_screening_runtime import team_chain_view


class SwitchTests(unittest.TestCase):
    def test_default_and_master_switch(self):
        name = "TEAM_PROGRESS_UNLOCKED"
        path = Path(runtime_switches.__file__)
        for master, individual, expected in [("", "", True), ("off", "on", False), ("", "off", False)]:
            with self.subTest(master=master, individual=individual), patch.dict(
                    os.environ, {"REVIEWFLOW_FAST_PATHS": master, "REVIEWFLOW_" + name: individual}):
                self.assertEqual(runpy.run_path(str(path))[name], expected)


@unittest.skipUnless(runtime_switches.TEAM_STATE_REMEMBERED and getattr(runtime_switches, "TEAM_PROGRESS_UNLOCKED", True),
                     "unlocked remembered counts are off")
class RecountTests(fixtures._TeamTask):
    def read(self):
        return team_progress.queue_stage_domains(self.runtime, self.task_id, self.users["tsqb"])

    @contextmanager
    def paused(self, target, event="call"):
        """Only trace this worker. All queries and the entire count run in production code."""
        entered = threading.Event()
        release = threading.Event()

        def worker():
            original = sys.getprofile()

            def observe(frame, what, arg):
                if frame.f_code is target.__code__ and what == event and not entered.is_set():
                    sys.setprofile(original)
                    entered.set()
                    if not release.wait(30):
                        raise AssertionError("recount was never released")

            sys.setprofile(observe)
            try:
                return self.read()
            finally:
                sys.setprofile(original)

        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = pool.submit(worker)
            try:
                self.assertTrue(entered.wait(15), "the real count did not reach " + target.__name__)
                yield pool, pending
            finally:
                release.set()
            self.assertIsNotNone(pending.result(timeout=15))

    def settings(self):
        return self.client.get(f"/api/tasks/{self.task_id}/workflow-settings", headers=self._auth("tsqowner"))

    def check_settings(self, target):
        with self.paused(target) as (pool, pending):
            response = pool.submit(self.settings).result(timeout=6)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(pending.done(), "the count ended before settings could be read")

    def test_settings_return_before_the_count_is_released(self):
        self.check_settings(team_progress._count_domains)

    def test_settings_return_during_the_work_on_member_votes(self):
        self.check_settings(team_chain_view)

    def test_the_vote_read_does_not_hold_a_writer_or_reader_lock_on_the_shared_store(self):
        directory = self.runtime.task_lookup(self.task_id).dir
        path = task_collaboration.shared_store_path(directory)
        with self.paused(team_chain_view):
            with closing(sqlite3.connect(path, timeout=0.25)) as conn:
                conn.execute("BEGIN EXCLUSIVE")
                conn.rollback()

    def test_a_later_vote_is_seen_on_the_next_read_and_not_mixed_into_the_current_one(self):
        key = fixtures.KEYS[0]
        self._vote("tsqowner", key)
        team_progress._DOMAINS.clear()
        with self.paused(team_chain_view) as (_, pending):
            with task_writes.writing(self.task_id):
                db.save_decision(self.user_db["tsqb"], key, "include")
                task_writes.note_saved("screen", key)
        self.assertNotIn(key, pending.result()["fulltext"]["keys"])
        self.assertNotIn(self.task_id, team_progress._DOMAINS)
        self.assertIn(key, self.read()["fulltext"]["keys"])

    def test_a_write_during_the_count_discards_the_result(self):
        with self.paused(team_progress._count_domains, "return") as (_, pending):
            before = task_writes.state_of(self.task_id)
            with task_writes.writing(self.task_id):
                task_writes.note_unknown()
            self.assertEqual(task_writes.state_of(self.task_id).done, before.done + 1)
        self.assertNotIn(self.task_id, team_progress._DOMAINS)
        self.assertEqual(self.read(), pending.result())
        self.assertIn(self.task_id, team_progress._DOMAINS)

    def test_a_count_that_overlaps_an_active_writer_cannot_be_published(self):
        span = task_writes.begin()
        task_writes.bind(span, self.task_id)
        try:
            self.assertIsNotNone(self.read())
            self.assertNotIn(self.task_id, team_progress._DOMAINS)
        finally:
            task_writes.end(span)
        self.assertIsNotNone(self.read())
        self.assertIn(self.task_id, team_progress._DOMAINS)

    def test_two_simultaneous_reads_share_one_recount(self):
        started = threading.Event()
        calls = []

        def second():
            original = sys.getprofile()

            def observe(frame, what, arg):
                if what == "call":
                    if frame.f_code is team_progress.queue_stage_domains.__code__:
                        started.set()
                    elif frame.f_code is team_progress._count_domains.__code__:
                        calls.append("another count")

            sys.setprofile(observe)
            try:
                return self.read()
            finally:
                sys.setprofile(original)

        with self.paused(team_progress._count_domains) as (pool, first):
            other = pool.submit(second)
            self.assertTrue(started.wait(5))
            self.assertEqual(pool.submit(self.settings).result(timeout=6).status_code, 200)
            self.assertFalse(other.done())
        self.assertEqual(first.result(), other.result())
        self.assertEqual(calls, [])

    def test_the_unlocked_count_and_its_next_read_match_the_old_route_bytes(self):
        def answer():
            r = self.client.get(f"/api/tasks/{self.task_id}/team-progress", headers=self._auth("tsqowner"))
            self.assertEqual(r.status_code, 200, r.text)
            return r.content

        with patch.object(runtime_switches, "TEAM_PROGRESS_UNLOCKED", False):
            original = answer()
        team_progress._DOMAINS.clear()
        self.assertEqual(answer(), original)
        self.assertIn(self.task_id, team_progress._DOMAINS)
        self.assertEqual(answer(), original)
