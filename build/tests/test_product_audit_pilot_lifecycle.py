"""Published legacy gold must not create new scores or impossible clearance gates."""
import json
import sqlite3
import unittest

from coscreen import pilot_screening as pilot


class PublishedGoldLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:", isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        pilot.ensure_schema(self.conn)
        self.keys = [f"K{i:02}" for i in range(10)]
        self.set_id = self.create_published()

    def create_published(self):
        created = pilot.create_set(
            self.conn, actor_id=1, available_keys=self.keys,
            size=len(self.keys), sampling="curated", curated_keys=self.keys)
        for key in self.keys:
            pilot.save_gold(self.conn, created["id"], zotero_key=key,
                            decision="include", actor_id=1)
        pilot.publish_set(self.conn, created["id"])
        return created["id"]

    def legacy_gold(self, set_id):
        self.conn.execute(
            "UPDATE pilot_gold SET decision='maybe' WHERE set_id=? AND zotero_key=?",
            (set_id, self.keys[0]))

    def answer_all(self, user_id):
        for key in self.keys:
            pilot.save_item(self.conn, self.set_id, user_id=user_id,
                            zotero_key=key, decision="include")

    def test_legacy_published_gold_rejects_new_attempt_without_writes(self):
        self.legacy_gold(self.set_id)
        before = self.conn.total_changes
        with self.assertRaises(pilot.PilotScreeningError) as caught:
            pilot.start_attempt(self.conn, self.set_id, user_id=2)
        self.assertEqual(caught.exception.code, "gold_incomplete")
        self.assertEqual(caught.exception.params, {"missing": 1})
        self.assertEqual(self.conn.total_changes, before)

    def test_legacy_in_progress_answers_are_preserved_without_new_score(self):
        pilot.start_attempt(self.conn, self.set_id, user_id=2)
        self.answer_all(2)
        self.legacy_gold(self.set_id)
        before = self.conn.total_changes
        with self.assertRaises(pilot.PilotScreeningError) as caught:
            pilot.submit_attempt(self.conn, self.set_id, user_id=2)
        self.assertEqual(caught.exception.code, "gold_incomplete")
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM pilot_results").fetchone()[0], 0)
        queue = pilot.attempt_queue(self.conn, self.set_id, user_id=2)
        self.assertTrue(all(item["answer"] == "include" for item in queue["items"]))

    def test_enforce_uses_newest_usable_published_set(self):
        invalid = self.create_published()
        self.legacy_gold(invalid)
        pilot.set_settings(self.conn, user_id=1, pilot_enabled=True, enforce_pass=True)
        self.assertEqual(pilot.enforce_blocked(self.conn, user_id=2, owner_user_id=1),
                         (True, self.set_id))
        self.legacy_gold(self.set_id)
        self.assertEqual(pilot.enforce_blocked(self.conn, user_id=2, owner_user_id=1),
                         (False, None))

    def test_detached_gold_does_not_fill_a_missing_training_item(self):
        draft = pilot.create_set(self.conn, actor_id=1, available_keys=self.keys,
                                 size=len(self.keys), sampling="curated", curated_keys=self.keys)
        set_id = draft["id"]
        for key in self.keys:
            pilot.save_gold(self.conn, set_id, zotero_key=key, decision="include", actor_id=1)
        # Simulate a restored older store with a gold row that has lost its item.
        self.conn.execute("UPDATE pilot_gold SET zotero_key=? WHERE set_id=? AND zotero_key=?",
                          ("DETACHED", set_id, self.keys[0]))

        detail = pilot.get_set(self.conn, set_id)
        summary = next(row for row in pilot.list_sets(self.conn) if row["id"] == set_id)
        for result in (detail, summary):
            self.assertEqual(result["gold_count"], len(self.keys))
            self.assertEqual(result["gold_effective_count"], len(self.keys) - 1)
            self.assertFalse(result["gold_complete"])
        with self.assertRaises(pilot.PilotScreeningError) as caught:
            pilot.publish_set(self.conn, set_id)
        self.assertEqual(caught.exception.code, "gold_incomplete")
        self.assertEqual(caught.exception.params, {"missing": 1})
        self.assertEqual(pilot.get_set(self.conn, set_id)["status"], "draft")

        pilot.save_gold(self.conn, set_id, zotero_key=self.keys[0],
                        decision="exclude", actor_id=1)
        published = pilot.publish_set(self.conn, set_id)
        self.assertEqual(published["gold_effective_count"], len(self.keys))
        self.assertEqual(published["gold_count"], len(self.keys) + 1)
        self.assertFalse(pilot.start_attempt(self.conn, set_id, user_id=2)["resumed"])

    def test_submitted_snapshot_and_valid_replacement_remain_usable(self):
        pilot.start_attempt(self.conn, self.set_id, user_id=2)
        self.answer_all(2)
        pilot.submit_attempt(self.conn, self.set_id, user_id=2)
        before = self.conn.execute("SELECT snapshot_json FROM pilot_results").fetchone()[0]
        self.legacy_gold(self.set_id)
        result = pilot.my_result(self.conn, self.set_id, user_id=2)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(self.conn.execute("SELECT snapshot_json FROM pilot_results").fetchone()[0], before)
        self.assertEqual(json.loads(before)["verdict"], "pass")
        replacement = self.create_published()
        self.assertFalse(pilot.start_attempt(self.conn, replacement, user_id=3)["resumed"])


if __name__ == "__main__":
    unittest.main()
