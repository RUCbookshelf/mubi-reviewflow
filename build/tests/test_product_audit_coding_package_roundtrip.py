"""A normal coding record remains available after task-package restore."""
import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from test_2_1_5_w5_archive_package import DATA_DIR, _ApiBase
from coscreen import coding, coding_evidence, tasks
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
            json={'zotero_key': 'K01',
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
