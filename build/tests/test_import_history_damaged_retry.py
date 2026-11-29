"""A damaged historical summary must not prevent a later valid import."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

_root = tempfile.TemporaryDirectory(prefix='rf_history_retry_')
os.environ['COBOOKSHELF_DATA_DIR'] = _root.name

from fastapi.testclient import TestClient
from coscreen import import_history
from custom_backend.main import app


def tearDownModule():
    _root.cleanup()


class DamagedHistoryRetryTests(unittest.TestCase):
    def test_invalid_old_summary_does_not_block_save_or_delete_its_original(self):
        with tempfile.TemporaryDirectory(prefix='rf_history_cases_') as tmp:
            db = Path(tmp) / 'history.db'
            def save(stats, content):
                return import_history.save_import(db, task_id='task', screener='reviewer',
                    import_type='single', stats=stats, files=[('file.ris', content)])
            bad = save({'status': 'failed'}, b'damaged-summary-original')
            expired = save({'status': 'failed'}, b'expired-failed-original')
            recent = save({'status': 'failed'}, b'recent-failed-original')
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('UPDATE imports SET imported_at=?,stats_json=? WHERE import_id=?',
                             ('2000-01-01T00:00:00+00:00', '{partial', bad))
                conn.execute('UPDATE imports SET imported_at=? WHERE import_id=?',
                             ('2000-01-01T00:00:00+00:00', expired))
            new = save({'status': 'preparing'}, b'new-original')
            rows, _ = import_history.list_imports(db, task_id='task', screener='reviewer')
            summaries = {row['id']: row['result'] for row in rows}
            self.assertEqual(summaries[bad], {})
            self.assertEqual(summaries[expired]['status'], 'failed')
            def original(hid):
                return import_history.get_import_file(db, task_id='task', screener='reviewer',
                                                      import_id=hid, file_index=0)
            self.assertEqual(original(bad), ('file.ris', b'damaged-summary-original'))
            self.assertIsNone(original(expired))
            self.assertEqual(original(recent), ('file.ris', b'recent-failed-original'))
            self.assertEqual(original(new), ('file.ris', b'new-original'))

    def test_http_import_can_retry_with_damaged_old_history(self):
        with TestClient(app, raise_server_exceptions=False) as client:
            registered = client.post('/api/auth/register', json={
                'username': 'history-retry@example.test', 'password': 'Review-Test-2026'})
            self.assertEqual(registered.status_code, 200, registered.text)
            account = registered.json()
            client.headers['Authorization'] = 'Bearer ' + account['token']
            created = client.post('/api/tasks', json={'name': 'History retry fixture'})
            self.assertEqual(created.status_code, 201, created.text)
            task = created.json()['task_id']
            base = '/api/tasks/' + task
            def upload(filename, title, doi):
                ris = f'TY  - JOUR\nTI  - {title}\nDO  - {doi}\nER  -\n'.encode()
                return client.post(base + '/import', files={'file': (filename, ris)})
            first = upload('first.ris', 'Synthetic original report', '10.1234/example1')
            self.assertEqual(first.status_code, 200, first.text)
            user = {'user_id': account['user']['id'], 'username': account['user']['username']}
            ctx = app.state.review_workflow.context(task, user)
            path = app.state.review_imports.history_path(ctx.info)
            with closing(import_history._connect(path)) as conn, conn:
                conn.execute('UPDATE imports SET imported_at=?,stats_json=? WHERE import_id=?',
                             ('2000-01-01T00:00:00+00:00', '{partial', first.json()['import_id']))
            self.assertEqual(client.get(base + '/import-history').status_code, 200)
            second = upload('second.ris', 'Synthetic second report', '10.1234/example2')
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(second.json()['current_screening_total'], 2)
            retry = upload('second.ris', 'Synthetic second report', '10.1234/example2')
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertEqual(retry.json()['current_screening_total'], 2)
