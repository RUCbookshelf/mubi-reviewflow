"""A normal coding record remains available after task-package restore."""
import json
import os
import sqlite3
import time
import zipfile
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from test_2_1_5_w5_archive_package import DATA_DIR, _ApiBase
from coscreen import coding, coding_evidence, coding_image_package, tasks
from custom_backend import task_package_api


class CodingPackageRoundtrip(_ApiBase):
    def _attach_image(self):
        decision = self.client.post(f'/api/tasks/{self.task}/decisions',
                                    json={'zotero_key': 'K01', 'decision': 'include'},
                                    headers=self.auth())
        self.assertEqual(decision.status_code, 200, decision.text)
        dimension = coding.add_dimension(self.owner_db, 'Image evidence', 'text', [])
        buffer = BytesIO()
        Image.new('RGB', (4, 4), (18, 62, 108)).save(buffer, format='PNG')
        png = buffer.getvalue()
        coding_url = f'/api/tasks/{self.task}/coding'
        staged = self.client.post(
            coding_url + '/evidence/uploads',
            files={'file': ('evidence.png', png, 'image/png')},
            data={'zotero_key': 'K01', 'dim_id': str(dimension)}, headers=self.auth())
        self.assertEqual(staged.status_code, 200, staged.text)
        saved = self.client.post(
            coding_url + '/values-batch',
            json={'zotero_key': 'K01', 'values': {str(dimension): 'Confirmed'},
                  'evidence': {str(dimension): {'upload_ids': [staged.json()['upload_id']]}}},
            headers=self.auth())
        self.assertEqual(saved.status_code, 200, saved.text)
        with closing(sqlite3.connect(self.owner_db)) as db:
            image_id, = db.execute('SELECT id FROM coding_note_images').fetchone()
        image_url = f'/coding/evidence/images/{image_id}'
        original = self.client.get(f'/api/tasks/{self.task}{image_url}', headers=self.auth())
        self.assertEqual(original.status_code, 200, original.text)
        self.assertEqual(original.headers['content-type'], 'image/png')
        return image_url, original.content

    def _restore_images(self, *, expected_count, expected_skipped):
        inventory = self.client.get(
            f'/api/tasks/{self.task}/package/preflight?include_pdfs=false', headers=self.auth())
        self.assertEqual(inventory.status_code, 200, inventory.text)
        summary = {'count': expected_count, 'skipped': expected_skipped}
        self.assertEqual(inventory.json()['coding_images'], summary)
        self.assertEqual(inventory.json()['schema'], task_package_api.PACKAGE_SCHEMA_V3)
        exported = self.package(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        upload = {'package': ('evidence.zip', exported.content, 'application/zip')}
        preview = self.client.post('/api/tasks/import-package/preflight',
                                   files=upload, headers=self.auth())
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['coding_images'], summary)
        self.assertIn('coding_images', preview.json()['features'])
        restored = self.client.post('/api/tasks/import-package', files=upload,
                                    data={'preview_sha256': preview.json()['package_sha256']},
                                    headers=self.auth())
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()['coding_images'], summary)
        return restored.json()

    def test_coding_image_roundtrip(self):
        self.new_task(invite_member=False)
        image_url, content = self._attach_image()
        restored = self._restore_images(expected_count=1, expected_skipped=0)
        original_path = Path(coding.list_note_images(self.owner_db)[0]['path'])
        original_path.unlink()
        downloaded = self.client.get(f"/api/tasks/{restored['task_id']}{image_url}", headers=self.auth())
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertEqual(downloaded.headers['content-type'], 'image/png')
        self.assertEqual(downloaded.content, content)

    def test_package_clears_coding_paths_from_member_snapshot(self):
        self.new_task(invite_member=False)
        self._attach_image()
        buffer = BytesIO()
        Image.new('RGB', (4, 4), (1, 2, 3)).save(buffer, format='PNG')
        staged = self.client.post(
            f'/api/tasks/{self.task}/coding/evidence/uploads',
            files={'file': ('pending.png', buffer.getvalue(), 'image/png')},
            data={'zotero_key': 'K01', 'dim_id': '1'}, headers=self.auth())
        self.assertEqual(staged.status_code, 200, staged.text)
        with closing(sqlite3.connect(self.owner_db)) as conn:
            rows = conn.execute(
                "SELECT path, attached FROM workflow_evidence_uploads ORDER BY attached").fetchall()
            history = conn.execute("SELECT COUNT(*) FROM workspace_undo").fetchone()[0]
        self.assertEqual([attached for _, attached in rows], [0, 1])

        exported = self.confirmed_backup(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        with zipfile.ZipFile(BytesIO(exported.content)) as archive:
            packed_db = archive.read(f'db/{self.owner_db.stem}.db')
        snapshot = self.info.dir.parent / f'{self.task}-snapshot.db'
        snapshot.write_bytes(packed_db)
        try:
            with closing(sqlite3.connect(snapshot)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM workflow_evidence_uploads").fetchone()[0], 0)
                copied_history = conn.execute("SELECT before_json,after_json FROM workspace_undo").fetchall()
                self.assertEqual(len(copied_history), history)
                self.assertTrue(conn.execute("SELECT path FROM coding_note_images").fetchone()[0].startswith("coding-images/"))
            for path, _ in rows:
                self.assertFalse(path.encode() in packed_db, 'source path in member SQLite bytes')
                escaped = json.dumps(path, ensure_ascii=False)[1:-1].encode()
                self.assertFalse(escaped in packed_db, 'source path in member undo JSON')
        finally:
            snapshot.unlink()
        with closing(sqlite3.connect(self.owner_db)) as conn:
            self.assertEqual(conn.execute(
                "SELECT path, attached FROM workflow_evidence_uploads ORDER BY attached").fetchall(), rows)

    def test_legacy_package_import_clears_staging_and_history_paths(self):
        self.new_task(invite_member=False)
        self._attach_image()
        original = coding.list_note_images(self.owner_db)[0]['path']
        detached = self.client.post(
            f'/api/tasks/{self.task}/coding/values-batch',
            json={'zotero_key': 'K01', 'evidence': {'1': {'keep_image_ids': []}}},
            headers=self.auth())
        self.assertEqual(detached.status_code, 200, detached.text)
        # The former writer kept upload tickets and snapshot paths even if no file was attached.
        with patch.object(coding_image_package, 'strip_local_coding_state'):
            exported = self.confirmed_backup(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        upload = {'package': ('legacy.zip', exported.content, 'application/zip')}
        preview = self.client.post('/api/tasks/import-package/preflight', files=upload, headers=self.auth())
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['schema'], task_package_api.PACKAGE_SCHEMA)
        restored = self.client.post('/api/tasks/import-package', files=upload,
                                    data={'preview_sha256': preview.json()['package_sha256']},
                                    headers=self.auth())
        self.assertEqual(restored.status_code, 200, restored.text)
        destination = tasks.find_task(restored.json()['task_id'], DATA_DIR)
        database = destination.dir / (restored.json()['member_slug_map'][self.owner_db.stem] + '.db')
        with closing(sqlite3.connect(database)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM workflow_evidence_uploads').fetchone()[0], 0)
            history = conn.execute('SELECT before_json,after_json FROM workspace_undo').fetchall()
        self.assertTrue(history)
        escaped = json.dumps(original, ensure_ascii=False)[1:-1]
        self.assertTrue(all(escaped not in payload for row in history for payload in row))

    def test_restored_image_remains_available_to_undo_after_sweep(self):
        self._assert_image_survives_cleanup(restore=True)

    def test_expired_upload_row_cannot_delete_image_held_by_undo(self):
        self._assert_image_survives_cleanup(restore=False)

    def _assert_image_survives_cleanup(self, *, restore):
        self.new_task(invite_member=False)
        image_url, image_bytes = self._attach_image()
        task_id, member_db = self.task, self.owner_db
        if restore:
            restored = self._restore_images(expected_count=1, expected_skipped=0)
            task_id = restored['task_id']
            info = tasks.find_task(task_id, DATA_DIR)
            member_db = info.dir / (restored['member_slug_map'][self.owner_db.stem] + '.db')
        image = Path(coding.list_note_images(member_db)[0]['path'])
        orphan = image.with_name('unreferenced.png')
        old = time.time() - coding_evidence.STAGING_MAX_AGE - 60
        os.utime(image, (old, old))
        if restore:
            orphan.write_bytes(b'Unreferenced test file')
            os.utime(orphan, (old, old))
        base = f'/api/tasks/{task_id}'
        detached = self.client.post(
            base + '/coding/values-batch',
            json={'zotero_key': 'K01', 'evidence': {'1': {'keep_image_ids': []}}},
            headers=self.auth())
        self.assertEqual(detached.status_code, 200, detached.text)
        self.assertTrue(image.is_file())
        if not restore:
            # A stale upload row and a valid Undo snapshot can refer to the same bytes.
            with closing(sqlite3.connect(member_db)) as conn, conn:
                changed = conn.execute('UPDATE workflow_evidence_uploads SET attached=0,created_at=? '
                                       'WHERE path=?', (old, str(image))).rowcount
                self.assertEqual(changed, 1)
        buffer = BytesIO()
        Image.new('RGB', (4, 4), (7, 8, 9)).save(buffer, format='PNG')
        staged = self.client.post(
            base + '/coding/evidence/uploads',
            files={'file': ('next.png', buffer.getvalue(), 'image/png')},
            data={'zotero_key': 'K01', 'dim_id': '1'}, headers=self.auth())
        self.assertEqual(staged.status_code, 200, staged.text)
        self.assertTrue(image.is_file(), 'image retained by undo must survive the sweep')
        if restore:
            self.assertFalse(orphan.exists())
        undo = self.client.get(base + '/undo/coding', headers=self.auth()).json()
        self.assertTrue(undo['undo_available'])
        applied = self.client.post(
            base + '/undo/coding', headers=self.auth(), json={'entry_id': undo['latest']['entry_id']})
        self.assertEqual(applied.status_code, 200, applied.text)
        result = self.client.get(base + image_url, headers=self.auth())
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.content, image_bytes)

    def test_coding_image_missing_reported(self):
        self.new_task(invite_member=False)
        image_url, _ = self._attach_image()
        Path(coding.list_note_images(self.owner_db)[0]['path']).unlink()
        restored = self._restore_images(expected_count=0, expected_skipped=1)
        downloaded = self.client.get(f"/api/tasks/{restored['task_id']}{image_url}", headers=self.auth())
        self.assertEqual(downloaded.status_code, 404, downloaded.text)

    def test_coding_image_member_limit(self):
        self.new_task(invite_member=False)
        self._attach_image()
        with patch.object(task_package_api, 'MAX_MEMBERS', 3):
            preview = self.client.get(f'/api/tasks/{self.task}/package/preflight',
                                      headers=self.auth())
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertTrue(preview.json()['over_limit'])
            self.assertTrue(preview.json()['members_over_limit'])
            rejected = self.package(include_pdfs=False)
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(rejected.json()['detail']['params']['reason'], 'too_many_members')

    def test_pdf_archive_has_separate_preflight(self):
        self.new_task(invite_member=False)
        self._attach_image()
        pdf = self.add_pdf('K01')
        path = Path(coding.list_note_images(self.owner_db)[0]['path'])
        path.write_bytes(b'Invalid local image fixture')
        url = f'/api/tasks/{self.task}/package/preflight'
        packaged = self.client.get(url, headers=self.auth())
        self.assertEqual(packaged.status_code, 400, packaged.text)
        archived = self.client.get(url + '?archive_only=true', headers=self.auth())
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(archived.json()['archive_export']['bytes'], len(pdf))

    def test_coding_image_ids_are_local_to_each_library(self):
        self.new_task()
        self.seed_member_db()
        originals = {}
        for database, color in ((self.owner_db, (40, 30, 20)), (self.member_db, (20, 30, 40))):
            dim = coding.add_dimension(database, 'Image evidence', 'text', [])
            coding.save_coding_value(database, dim, 'K01', 'Confirmed')
            note = coding.save_coding_note(database, dim, 'K01', 'With legacy flat-folder evidence')
            buffer = BytesIO()
            Image.new('RGB', (3, 3), color).save(buffer, format='PNG')
            image_id = coding.add_note_image(database, note, buffer.getvalue())
            self.assertEqual(image_id, 1)
            originals[database.stem] = buffer.getvalue()
        restored = self._restore_images(expected_count=2, expected_skipped=0)
        destination = tasks.find_task(restored['task_id'], DATA_DIR).dir
        for source, content in originals.items():
            database = destination / (restored['member_slug_map'][source] + '.db')
            image = Path(coding.list_note_images(database)[0]['path'])
            self.assertEqual(image.parent, coding_evidence.assets_dir(database))
            self.assertEqual(image.read_bytes(), content)

    def test_real_coding_record_export_and_restore(self):
        self.new_task(invite_member=False)
        dimension = coding.add_dimension(self.owner_db, 'Synthetic field', 'text', [])
        request = {'item_key': 'K01', 'field_key': str(dimension),
                   'value': 'synthetic coding value', 'source': {}}
        saved = self.client.post(f'/api/tasks/{self.task}/coding/records',
                                 json=request, headers=self.auth())
        self.assertEqual(saved.status_code, 201, saved.text)
        original = saved.json()

        # Pin the whitelist against actual SQLite DDL generated by the product.
        with closing(sqlite3.connect(self.info.dir / 'collaboration.db')) as db:
            triggers = db.execute(
                "SELECT name,tbl_name,sql FROM sqlite_master "
                "WHERE type='trigger' AND name LIKE 'coding_%'").fetchall()
        self.assertEqual(len(triggers), 8)
        for name, table, sql in triggers:
            self.assertEqual(' '.join(sql.split()),
                             task_package_api._collaboration_expected_trigger(name, table))

        exported = self.package(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        file = {'package': ('coding.zip', exported.content, 'application/zip')}
        preview = self.client.post('/api/tasks/import-package/preflight',
                                   files=file, headers=self.auth())
        self.assertEqual(preview.status_code, 200, preview.text)
        imported = self.client.post('/api/tasks/import-package', files=file,
                                    data={'preview_sha256': preview.json()['package_sha256']},
                                    headers=self.auth())
        self.assertEqual(imported.status_code, 200, imported.text)
        restored_task = imported.json()['task_id']
        result = self.client.get(f'/api/tasks/{restored_task}/coding/records',
                                 params={'item_key': 'K01', 'field_key': str(dimension)},
                                 headers=self.auth())
        self.assertEqual(result.status_code, 200, result.text)
        records = result.json()['records']
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0], original)
