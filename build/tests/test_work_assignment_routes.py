import unittest

from build.tests import test_216_management_routes as fixture


class AssignmentRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class AssignmentFixture(fixture.ManagementRoutesTests):
            account_suffix = "-assignments"

        cls.team = AssignmentFixture
        cls.team.setUpClass()
        cls.client, cls.task_id, cls.users = cls.team.client, cls.team.task_id, cls.team.users

    @classmethod
    def tearDownClass(cls):
        cls.team.tearDownClass()

    def _auth(self, name):
        return self.team._auth(name)

    def test_assignment_preview_commit_and_revoke(self):
        base = f'/api/tasks/{self.task_id}/work-assignments'
        recipient = self.users['p18membera']['user_id']
        body = {'recipient': recipient, 'stage': 'screen', 'scope_kind': 'sample',
                'report_ids': ['KEY1', 'KEY2']}
        owner = self._auth('p18owner')
        member = self._auth('p18membera')
        denied = self.client.post(base + '?preview=true', json=body, headers=member)
        self.assertEqual(denied.status_code, 403, denied.text)
        outsider = self.users['p18outsider']['user_id']
        denied_recipient = self.client.post(base + '?preview=true', json={**body, 'recipient': outsider}, headers=owner)
        self.assertEqual(denied_recipient.status_code, 409, denied_recipient.text)
        unsupported = self.client.post(base + '?preview=true', json={**body, 'stage': 'invalid'}, headers=owner)
        self.assertEqual(unsupported.status_code, 422, unsupported.text)
        ineligible = self.client.post(base + '?preview=true', json={**body, 'stage': 'fulltext'}, headers=owner)
        self.assertEqual(ineligible.status_code, 409, ineligible.text)
        coding_ineligible = self.client.post(base + '?preview=true', json={**body, 'stage': 'coding'}, headers=owner)
        self.assertEqual(coding_ineligible.status_code, 409, coding_ineligible.text)
        preview = self.client.post(base + '?preview=true', json=body, headers=owner)
        self.assertEqual(preview.status_code, 201, preview.text)
        snapshot = preview.json()
        body.update(expected_version=snapshot['version'],
                    expected_catalog_revision=snapshot['catalog_revision'],
                    expected_report_ids=snapshot['report_ids'], request_id='assignment-test-1')
        result = self.client.post(base, json=body, headers=owner)
        self.assertEqual(result.status_code, 201, result.text)
        created = result.json()
        retry = self.client.post(base, json=body, headers=owner)
        self.assertEqual(retry.status_code, 201, retry.text)
        self.assertTrue(retry.json()['idempotent'])
        self.assertEqual(retry.json()['assignment_id'], created['assignment_id'])
        changed = {**body, 'report_ids': ['KEY1']}
        conflict = self.client.post(base, json=changed, headers=owner)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        stale = self.client.post(base, json={**changed, 'request_id': 'assignment-test-2'}, headers=owner)
        self.assertEqual(stale.status_code, 409, stale.text)
        audit = self.client.get(base, params={'recipient': recipient, 'stage': 'screen'}, headers=owner)
        self.assertEqual(audit.status_code, 200, audit.text)
        self.assertEqual(audit.json()['events'][0]['report_ids'], ['KEY1', 'KEY2'])
        forbidden_audit = self.client.get(base, params={'recipient': recipient, 'stage': 'screen'}, headers=member)
        self.assertEqual(forbidden_audit.status_code, 403, forbidden_audit.text)
        mine = self.client.get(base + '/mine/screen', headers=member)
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertEqual({row['key'] for row in mine.json()['queue']}, {'KEY1', 'KEY2'})
        revoke = self.client.post(base + '/' + created['assignment_id'] + '/revoke',
                                  json={'expected_revision': created['revision']}, headers=owner)
        self.assertEqual(revoke.status_code, 200, revoke.text)
        mine = self.client.get(base + '/mine/screen', headers=member)
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertEqual(mine.json()['queue'], [])


class FulltextAssignmentRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from build.tests.test_216_pkgc_progress_queue import PkgcProgressQueueTests
        class AssignmentTeam(PkgcProgressQueueTests):
            username_prefix = "assignment-"
            task_id = {}
            collab_path = {}
            user_db = {}

            @classmethod
            def _vote_setup(cls, name, key, stage):
                if key != 'PKGC1' or stage != 'fulltext':
                    super()._vote_setup(name, key, stage)

        cls.team = AssignmentTeam
        cls.team.setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls.team.tearDownClass()

    def test_prejoin_sealed_fulltext_assignment(self):
        team = self.team
        base = f"/api/tasks/{team.task_id['main']}/work-assignments"
        owner = team._auth_setup('pkowner')
        member = team._auth_setup('pkd')
        body = {'recipient': team.users['pkd']['user_id'], 'stage': 'fulltext',
                'scope_kind': 'sample', 'report_ids': ['PKGC1']}
        denied = team.client.post(base + '?preview=true', json={**body, 'recipient': team.users['pksolo']['user_id']}, headers=owner)
        self.assertEqual(denied.status_code, 409, denied.text)
        preview = team.client.post(base + '?preview=true', json=body, headers=owner)
        self.assertEqual(preview.status_code, 201, preview.text)
        snap = preview.json()
        self.assertEqual(snap['report_ids'], ['PKGC1'])
        from coscreen.review_workflow import UNASSIGNED
        source_preview = team.client.post(base + '?preview=true', headers=owner, json={
            'recipient': team.users['pkd']['user_id'], 'stage': 'fulltext',
            'scope_kind': 'sources', 'source_ids': [UNASSIGNED]})
        self.assertEqual(source_preview.status_code, 201, source_preview.text)
        self.assertEqual(set(source_preview.json()['report_ids']), {'PKGC1', 'PKGC2'})
        body.update(expected_version=snap['version'], expected_catalog_revision=snap['catalog_revision'],
                    expected_report_ids=snap['report_ids'], request_id='fulltext-test')
        result = team.client.post(base, json=body, headers=owner)
        self.assertEqual(result.status_code, 201, result.text)
        again = team.client.post(base, json=body, headers=owner)
        self.assertTrue(again.json()['idempotent'], again.text)
        mine = team.client.get(base + '/mine/fulltext', headers=member)
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertEqual([x['key'] for x in mine.json()['queue']], ['PKGC1'])
        other = team.client.get(base + '/mine/fulltext', headers=team._auth_setup('pka'))
        self.assertEqual(other.status_code, 200, other.text)
        self.assertEqual(other.json()['queue'], [])
        task = f"/api/tasks/{team.task_id['main']}"
        fulltext_item = team.client.get(task + '/work-items/fulltext/PKGC1', headers=member)
        self.assertEqual(fulltext_item.status_code, 200, fulltext_item.text)
        self.assertTrue(fulltext_item.json()['writable'], fulltext_item.text)
        decision = team.client.post(task + '/stage2/decisions', headers=member, json={
            'zotero_key': 'PKGC1', 'decision': 'exclude', 'reason': 'Synthetic eligibility reason',
            'notes': '', 'tags': None})
        self.assertEqual(decision.status_code, 200, decision.text)
        own_decisions = team.client.get(task + '/stage2/decisions', headers=member)
        self.assertEqual(own_decisions.status_code, 200, own_decisions.text)
        self.assertIn('Synthetic eligibility reason', own_decisions.text)
        peer_decisions = team.client.get(task + '/stage2/decisions', headers=team._auth_setup('pka'))
        self.assertEqual(peer_decisions.status_code, 200, peer_decisions.text)
        self.assertNotIn('Synthetic eligibility reason', peer_decisions.text)
        stale = team.client.post(base, headers=owner, json={**body, 'request_id': 'fulltext-stale', 'expected_report_ids': ['PKGC2']})
        self.assertEqual(stale.status_code, 409, stale.text)
        coding_body = {**body, 'stage': 'coding', 'report_ids': ['PKGC2'], 'request_id': None,
                       'expected_version': None, 'expected_catalog_revision': None, 'expected_report_ids': None}
        coding_preview = team.client.post(base + '?preview=true', json=coding_body, headers=owner)
        self.assertEqual(coding_preview.status_code, 201, coding_preview.text)
        cs = coding_preview.json()
        coding_body.update(expected_version=cs['version'], expected_catalog_revision=cs['catalog_revision'],
                           expected_report_ids=cs['report_ids'], request_id='coding-test')
        coded = team.client.post(base, json=coding_body, headers=owner)
        self.assertEqual(coded.status_code, 201, coded.text)
        coding_mine = team.client.get(base + '/mine/coding', headers=member)
        self.assertEqual(coding_mine.status_code, 200, coding_mine.text)
        self.assertEqual([x['key'] for x in coding_mine.json()['queue']], ['PKGC2'])
        coding_item = team.client.get(task + '/work-items/coding/PKGC2', headers=member)
        self.assertEqual(coding_item.status_code, 200, coding_item.text)
        self.assertTrue(coding_item.json()['writable'], coding_item.text)
        coding_write = team.client.post(task + '/coding/values', headers=member, json={
            'zotero_key': 'PKGC2', 'dim_id': team.dim_id, 'value': 'assigned-coding-result'})
        self.assertEqual(coding_write.status_code, 200, coding_write.text)
        coding_read = team.client.get(task + '/coding/values/PKGC2', headers=member)
        self.assertEqual(coding_read.status_code, 200, coding_read.text)
        self.assertIn('assigned-coding-result', coding_read.text)
        coding_for_reconciler = team.client.get(base + '/mine/coding', headers=owner)
        self.assertEqual(coding_for_reconciler.status_code, 403, coding_for_reconciler.text)
        from coscreen import task_collaboration as collaboration
        owner_id, member_id = team.users['pkowner']['user_id'], team.users['pkd']['user_id']
        collaboration.grant_role(team.collab_path['main'], actor_user_id=owner_id,
                                 user_id=member_id, role='reconciler', task_id=team.task_id['main'])
        collaboration.set_business_role(team.collab_path['main'], actor_user_id=owner_id,
                                        user_id=member_id, business_role='reconciler', task_id=team.task_id['main'])
        after_role_change = team.client.get(base + '/mine/coding', headers=member)
        self.assertEqual(after_role_change.status_code, 403, after_role_change.text)
