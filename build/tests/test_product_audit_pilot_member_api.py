"""Member availability is a boolean; reference answers remain private."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from coscreen import pilot_screening as pilot, task_collaboration
from custom_backend.pilot_screening_api import register_pilot_screening_routes


class MemberAvailabilityApiTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='rf-pilot-member-audit-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.task_id = 'member-availability-audit'
        task_collaboration.initialize_task_store(
            self.directory, task_id=self.task_id, owner_user_id=1,
            owner_username='audit-owner')
        self.store = pilot.store_path(self.directory)
        keys = [f'K{index:02}' for index in range(10)]
        with closing(pilot.connect(self.store)) as conn:
            pilot.ensure_schema(conn)
            self.set_id = pilot.create_set(
                conn, actor_id=1, available_keys=keys, size=len(keys),
                sampling='curated', curated_keys=keys)['id']
            for index, key in enumerate(keys):
                pilot.save_gold(
                    conn, self.set_id, zotero_key=key,
                    decision='include' if index % 2 else 'exclude',
                    reason='secret reference rationale', actor_id=1)
            pilot.publish_set(conn, self.set_id)
        app = FastAPI()
        register_pilot_screening_routes(
            app, require_user=lambda: {'user_id': 2, 'username': 'audit-member'},
            task_lookup=lambda task_id: SimpleNamespace(dir=self.directory, task_id=task_id),
            task_visible=lambda info, user: user['user_id'] == 2,
            server_mode=lambda: True)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_list_and_detail_expose_only_boolean_availability_for_valid_and_legacy_sets(self):
        for available in (True, False):
            if not available:
                with closing(pilot.connect(self.store)) as conn:
                    conn.execute("UPDATE pilot_gold SET decision='maybe' WHERE set_id=? AND zotero_key='K00'", (self.set_id,))
            with self.subTest(available=available):
                base = f'/api/tasks/{self.task_id}/pilot/sets'
                listing = self.client.get(base)
                detail = self.client.get(f'{base}/{self.set_id}')
                self.assertEqual(listing.status_code, 200, listing.text)
                self.assertEqual(detail.status_code, 200, detail.text)
                for payload in (listing.json()['sets'][0], detail.json()['set']):
                    self.assertIs(type(payload['training_available']), bool)
                    self.assertIs(payload['training_available'], available)
                    self.assertIs(payload['can_manage'], False)
                    self.assertFalse({'gold_complete', 'gold_count', 'gold_effective_count', 'items', 'gold', 'gold_decision', 'gold_reason'} & payload.keys())
                self.assertEqual(len(detail.json()['items']), 10)
                self.assertTrue(all(set(item) == {'zotero_key', 'position'} for item in detail.json()['items']))
                self.assertNotIn('secret reference rationale', listing.text + detail.text)
                self.assertNotIn('gold_decision', listing.text + detail.text)
                result = self.client.get(f'{base}/{self.set_id}/my-result')
                self.assertEqual(result.status_code, 409, result.text)
                self.assertEqual(result.json()['detail']['error_code'], 'attempt_not_submitted')
