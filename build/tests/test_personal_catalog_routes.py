import unittest
import io
import zipfile
from unittest.mock import patch

from build.tests import test_216_management_routes as fixture


class PersonalCatalogRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class CatalogFixture(fixture.ManagementRoutesTests):
            account_suffix = "-catalog"

        cls.team = CatalogFixture
        cls.team.setUpClass()
        cls.client, cls.task_id = cls.team.client, cls.team.task_id

    @classmethod
    def tearDownClass(cls):
        cls.team.tearDownClass()

    def test_personal_labels_use_authorized_screening_projection(self):
        base = f'/api/tasks/{self.task_id}/personal-catalog'
        member = self.team._auth('p18membera')
        other = self.team._auth('p18memberb')
        outsider = self.team._auth('p18outsider')
        prisma_before = self.client.get(f'/api/tasks/{self.task_id}/prisma-metrics', headers=member)
        trace_before = self.client.get(f'/api/tasks/{self.task_id}/trace/events', headers=member)
        self.assertEqual(prisma_before.status_code, 200, prisma_before.text)
        self.assertEqual(trace_before.status_code, 200, trace_before.text)
        selection = {'kind': 'all', 'filter': {'page_size': 1}}
        p = self.client.post(base + '/preview', json={'selection': selection, 'label': 'my label'}, headers=member)
        self.assertEqual(p.status_code, 200, p.text)
        preview = p.json()
        self.assertEqual(set(preview['report_ids']), {'KEY1', 'KEY2', 'KEY3'})
        self.assertEqual(preview['total'], 3)
        body = {'selection': selection, 'preview_id': preview['preview_id'], 'request_id': 'labels-1'}
        denied = self.client.post(base + '/commit', json=body, headers=other)
        self.assertEqual(denied.status_code, 409, denied.text)
        denied = self.client.post(base + '/preview', json={'selection': selection, 'label': 'x'}, headers=outsider)
        self.assertEqual(denied.status_code, 403, denied.text)
        result = self.client.post(base + '/commit', json=body, headers=member)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([v['status'] for v in result.json()['results']], ['added', 'added', 'added'])
        replay = self.client.post(base + '/commit', json=body, headers=member)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()['idempotent'])
        receipt = self.client.get(base + '/receipts/labels-1', headers=member)
        self.assertEqual(receipt.status_code, 200, receipt.text)
        self.assertEqual(receipt.json()['results'], result.json()['results'])
        hidden = self.client.get(base + '/receipts/labels-1', headers=other)
        self.assertEqual(hidden.status_code, 404, hidden.text)
        list_result = self.client.post(base + '/list', json=selection, headers=member)
        self.assertEqual(list_result.status_code, 200, list_result.text)
        self.assertEqual(list_result.json()['labels']['KEY1'], ['my label'])
        prisma_after = self.client.get(f'/api/tasks/{self.task_id}/prisma-metrics', headers=member)
        trace_after = self.client.get(f'/api/tasks/{self.task_id}/trace/events', headers=member)
        self.assertEqual(prisma_after.json(), prisma_before.json())
        self.assertEqual(trace_after.json(), trace_before.json())
        package = self.client.post(f'/api/tasks/{self.task_id}/package/export', json={'include_pdfs': False, 'include_search': False}, headers=self.team._auth('p18owner'))
        self.assertEqual(package.status_code, 200, package.text[:500])
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            for name in archive.namelist():
                self.assertNotIn(b'my label', archive.read(name), name)
        still_present = self.client.post(base + '/list', json=selection, headers=member)
        self.assertEqual(still_present.json()['labels']['KEY1'], ['my label'])
        other_list = self.client.post(base + '/list', json=selection, headers=other)
        self.assertEqual(other_list.status_code, 200, other_list.text)
        self.assertEqual(other_list.json()['labels']['KEY1'], [])
        invalid = {'kind': 'selected', 'filter': {}, 'report_ids': ['not-authorized']}
        r = self.client.post(base + '/preview', json={'selection': invalid, 'label': 'x'}, headers=member)
        self.assertEqual(r.status_code, 422, r.text)
        page = {'kind': 'page', 'filter': {'page_size': 1}}
        r = self.client.post(base + '/preview', json={'selection': page, 'label': 'page'}, headers=member)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()['total'], 1)
        chosen = {'kind': 'selected', 'filter': {}, 'report_ids': ['KEY2']}
        r = self.client.post(base + '/preview', json={'selection': chosen, 'label': 'selection'}, headers=member)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()['report_ids'], ['KEY2'])
        remove = self.client.post(base + '/preview', json={'selection': chosen, 'label': 'my label', 'action': 'remove'}, headers=member)
        self.assertEqual(remove.status_code, 200, remove.text)
        removed = self.client.post(base + '/commit', json={'selection': chosen, 'preview_id': remove.json()['preview_id'], 'request_id': 'remove-1'}, headers=member)
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json()['results'], [{'report_id': 'KEY2', 'status': 'removed'}])
        listed = self.client.post(base + '/list', json=selection, headers=member).json()['labels']
        self.assertEqual(listed['KEY2'], [])
        self.assertEqual(listed['KEY1'], ['my label'])

        stale = self.client.post(base + '/preview', json={'selection': selection, 'label': 'stale'}, headers=member)
        self.assertEqual(stale.status_code, 200, stale.text)
        vote = self.client.post(f'/api/tasks/{self.task_id}/decisions', json={'zotero_key': 'KEY1', 'decision': 'include'}, headers=member)
        self.assertEqual(vote.status_code, 200, vote.text)
        conflict = self.client.post(base + '/commit', json={'selection': selection, 'preview_id': stale.json()['preview_id'], 'request_id': 'stale-1'}, headers=member)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        after = self.client.post(base + '/list', json=selection, headers=member).json()['labels']
        self.assertTrue(all('stale' not in labels for labels in after.values()))

        rev_preview = self.client.post(base + '/preview', json={'selection': selection, 'label': 'revoked'}, headers=other)
        self.assertEqual(rev_preview.status_code, 200, rev_preview.text)
        uid = self.team.users['p18memberb']['user_id']
        with patch.dict('os.environ', {'REVIEWFLOW_MODE': 'server'}):
            for role in ('coder', 'reconciler'):
                rev = self.client.delete(f'/api/tasks/{self.task_id}/collaboration/roles/{uid}/{role}', headers=self.team._auth('p18owner'))
                self.assertEqual(rev.status_code, 200, rev.text)
            denied = self.client.post(base + '/commit', json={'selection': selection, 'preview_id': rev_preview.json()['preview_id'], 'request_id': 'revoked-1'}, headers=other)
        self.assertEqual(denied.status_code, 403, denied.text)

