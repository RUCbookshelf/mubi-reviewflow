"""Normal task-package round trips for saved search state."""
import io
import json
import hashlib
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from test_2_1_5_w5_archive_package import _ApiBase
from coscreen import search_strategy as core
from coscreen import tasks as tasks_mod
from custom_backend.main import DATA_DIR
from custom_backend import search_package


class SearchPackageRoundtrip(_ApiBase):
    def test_search_and_legacy_state_roundtrip_independently(self):
        self.new_task(invite_member=False)
        state = {"search_records": [], "history": [{"source": "pubmed", "count": 4}],
                 "eric_scan": {"s1": {"offset": 7}}}
        (self.info.dir / "living_review.json").write_text(json.dumps(state), encoding="utf-8")
        with closing(core.ensure_library(self.info.dir)) as db:
            snapshot = core.create_snapshot(db, {"pico": [], "strategies": [
                {"database": "pubmed", "query_text": "learning[tiab]"}],
                "make_current": True}, actor="snapshot author")
            row = core.create_strategy(db, {"title": "Research", "database": "pubmed",
                                           "query_text": "learning[tiab]", "snapshot_id": snapshot["id"]}, actor="source author")
            old_revision = core.read_cursor_revision(db, row["id"])
            core.update_draft(db, row["id"], {"query_text": "reading[tiab]"})
            core.finalize_strategy(db, row["id"])
            revision = core.revise_strategy(db, row["id"], actor="revising author")
            core.update_draft(db, revision["id"], {"query_text": "private_draft[tiab]"})
        handoff = self.package(include_pdfs=False)
        self.assertEqual(handoff.status_code, 200, handoff.content[:150])
        with zipfile.ZipFile(io.BytesIO(handoff.content)) as archive:
            staged = archive.read(search_package.DB_MEMBER)
            self.assertIn(b"reading[tiab]", staged)
            self.assertNotIn(b"private_draft", staged)
        exported = self.confirmed_backup(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        omitted = self.client.post(f'/api/tasks/{self.task}/package/export',
                                   json={'include_pdfs': False, 'include_search': False}, headers=self.auth())
        self.assertEqual(omitted.status_code, 200, omitted.text)
        with zipfile.ZipFile(io.BytesIO(omitted.content)) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['schema'], 'reviewflow.task-package/1')
            self.assertFalse(any(name.startswith('search/') for name in archive.namelist()))
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["schema"], "reviewflow.task-package/2")
            self.assertIn("search_state", manifest["features"])
        restored = []
        for user_index in range(2):
            data = {"package": ("task.zip", exported.content, "application/zip")}
            preview = self.client.post('/api/tasks/import-package/preflight', files=data, headers=self.auth(user_index))
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertIn("search_state", preview.json()["features"])
            response = self.client.post('/api/tasks/import-package', files=data,
                                        data={"preview_sha256": preview.json()["package_sha256"]},
                                        headers=self.auth(user_index))
            self.assertEqual(response.status_code, 200, response.text)
            task_id = response.json()["task_id"]
            restored.append(tasks_mod.find_task(task_id, DATA_DIR).dir)
            listing = self.client.get(f'/api/tasks/{task_id}/search-strategy/strategies', headers=self.auth(user_index))
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertTrue(listing.json()['can_manage'])
            self.assertEqual(listing.json()['strategies'][0]['created_by'], 'source author')
        self.assertNotEqual(restored[0], restored[1])
        for directory in restored:
            self.assertEqual(json.loads((directory / "living_review.json").read_text(encoding="utf-8")), state)
            with closing(core.ensure_library(directory, readonly=True)) as db:
                saved = core.get_strategy(db, row["id"])
                self.assertEqual(saved["created_by"], "source author")
                self.assertEqual(saved["query_text"], "reading[tiab]")
                self.assertEqual(saved["snapshot_id"], snapshot["id"])
                self.assertEqual(core.get_strategy(db, revision["id"])["prev_id"], row["id"])
                self.assertEqual(core.get_strategy(db, revision["id"])["created_by"], "revising author")
                restored_snapshot = core.get_snapshot(db, snapshot["id"])
                self.assertEqual(restored_snapshot["content_sha256"], snapshot["content_sha256"])
                self.assertEqual(restored_snapshot["created_by"], "snapshot author")
                self.assertTrue(restored_snapshot["is_current"])
                self.assertGreater(core.read_cursor_revision(db, row["id"]), old_revision)
            with closing(core.ensure_library(directory, migrate_legacy=False)) as db:
                self.assertFalse(core.record_check(db, row["id"], fetched=1,
                                                   expected_revision=old_revision))
        with closing(core.ensure_library(restored[0], migrate_legacy=False)) as db:
            core.update_draft(db, revision['id'], {'title': 'Changed in first copy'})
        with closing(core.ensure_library(restored[1], readonly=True)) as db:
            self.assertEqual(core.get_strategy(db, revision['id'])['title'], 'Research')

    def test_unmigrated_legacy_search_remains_migratable(self):
        self.new_task(invite_member=False)
        state = {"search_records": [{"database": "pubmed", "query_string": "old[tiab]"}], "history": []}
        (self.info.dir / "living_review.json").write_text(json.dumps(state), encoding="utf-8")
        exported = self.package(include_pdfs=False)
        files = {"package": ("task.zip", exported.content, "application/zip")}
        response = self.client.post('/api/tasks/import-package', files=files, headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)
        directory = tasks_mod.find_task(response.json()["task_id"], DATA_DIR).dir
        with closing(core.ensure_library(directory)) as db:
            self.assertEqual(core.list_strategies(db)[0]["query_text"], "old[tiab]")

    def test_backup_missing_is_disclosed_and_monitoring_is_not_restored(self):
        self.new_task(invite_member=False)
        state = {"search_records": [{"database": "pubmed", "query_string": "old[tiab]"}], "history": []}
        (self.info.dir / "living_review.json").write_text(json.dumps(state), encoding="utf-8")
        with closing(core.ensure_library(self.info.dir)):
            pass
        backup = self.info.dir / "living_review.json.bak"
        original_backup = backup.read_bytes()
        enable = self.client.post(f"/api/tasks/{self.task}/living-review/enable-auto",
                                  json={"enabled": True, "interval_days": 30}, headers=self.auth())
        self.assertEqual(enable.status_code, 200, enable.text)
        with_backup = self.package(include_pdfs=False)
        with zipfile.ZipFile(io.BytesIO(with_backup.content)) as archive:
            self.assertEqual(archive.read('search/living_review.json.bak'), original_backup)
            self.assertEqual(json.loads(archive.read('manifest.json'))['search_backup'], 'available')
            self.assertNotIn('living_review_auto', json.loads(archive.read('task.sanitized.json')))
        backup.unlink()
        exported = self.package(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        files = {"package": ("task.zip", exported.content, "application/zip")}
        preview = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['search_backup'], 'missing')
        response = self.client.post('/api/tasks/import-package', files=files, headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)
        new_id = response.json()['task_id']
        current = self.client.get(f'/api/tasks/{new_id}/living-review/search-records', headers=self.auth())
        self.assertEqual(current.status_code, 200, current.text)
        self.assertFalse(current.json()['living_review_auto']['enabled'])
        original = self.client.get(f'/api/tasks/{self.task}/living-review/search-records', headers=self.auth())
        self.assertTrue(original.json()['living_review_auto']['enabled'])

    def test_unknown_standard_feature_is_rejected(self):
        self.new_task(invite_member=False)
        (self.info.dir / "living_review.json").write_text('{"search_records": [], "history": []}', encoding='utf-8')
        exported = self.package(include_pdfs=False)
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(exported.content)) as original, zipfile.ZipFile(output, 'w') as changed:
            for info in original.infolist():
                data = original.read(info.filename)
                if info.filename == 'manifest.json':
                    manifest = json.loads(data)
                    manifest['features'].append('future_standard_feature')
                    data = json.dumps(manifest).encode('utf-8')
                changed.writestr(info, data)
        files = {"package": ("task.zip", output.getvalue(), "application/zip")}
        preview = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(preview.status_code, 400, preview.text)
        imported = self.client.post('/api/tasks/import-package', files=files, headers=self.auth())
        self.assertEqual(imported.status_code, 400, imported.text)

    def test_marker_v1_roundtrip_stays_readonly_until_first_write(self):
        self.new_task(invite_member=False)
        source = self.info.dir / 'search_strategies.sqlite3'
        with closing(sqlite3.connect(source, isolation_level=None)) as old:
            fixture = Path(__file__).parent / 'fixtures/search_strategy_2_1_5_v1.sql'
            old.executescript(fixture.read_text(encoding='utf-8'))
            old.execute("INSERT INTO search_strategies(title,database,query_text,created_at,updated_at) VALUES('Saved','pubmed','a[tiab]','2024','2024')")
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        exported = self.confirmed_backup(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
        files = {"package": ("task.zip", exported.content, "application/zip")}
        response = self.client.post('/api/tasks/import-package', files=files, headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)
        directory = tasks_mod.find_task(response.json()['task_id'], DATA_DIR).dir
        restored = directory / 'search_strategies.sqlite3'
        restored_before = hashlib.sha256(restored.read_bytes()).hexdigest()
        with closing(core.ensure_library(directory, readonly=True)) as db:
            self.assertEqual(core.get_strategy(db, 1)['query_text'], 'a[tiab]')
            self.assertEqual(db.execute("SELECT value FROM search_strategy_meta WHERE key='schema_version'").fetchone()[0], '1')
        self.assertEqual(hashlib.sha256(restored.read_bytes()).hexdigest(), restored_before)
        with closing(core.ensure_library(directory, migrate_legacy=False)) as db:
            self.assertEqual(db.execute("SELECT value FROM search_strategy_meta WHERE key='schema_version'").fetchone()[0], str(core.SCHEMA_VERSION))
        migrated = self.package(include_pdfs=False, task=response.json()['task_id'])
        self.assertEqual(migrated.status_code, 200, migrated.text)
        files = {"package": ("migrated.zip", migrated.content, "application/zip")}
        again = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(again.status_code, 200, again.text)

    def test_v2_search_database_roundtrip(self):
        self.new_task(invite_member=False)
        source = self.info.dir / 'search_strategies.sqlite3'
        fixture = Path(__file__).parent / 'fixtures/search_strategy_2_1_5_v1.sql'
        with closing(sqlite3.connect(source, isolation_level=None)) as db:
            db.executescript(fixture.read_text(encoding='utf-8'))
            db.execute("ALTER TABLE search_strategies ADD COLUMN cursor_revision INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE search_strategy_meta SET value='2' WHERE key='schema_version'")
            db.execute("INSERT INTO search_strategies(title,database,query_text,created_at,updated_at) VALUES('Saved','pubmed','a','2024','2024')")
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        exported = self.package(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
        files = {'package': ('v2.zip', exported.content, 'application/zip')}
        response = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)

    def test_configuration_in_legacy_state_is_not_exported(self):
        self.new_task(invite_member=False)
        state = {"search_records": [], "history": [], "endpoint": "https://example.invalid/"}
        (self.info.dir / 'living_review.json').write_text(json.dumps(state), encoding='utf-8')
        response = self.package(include_pdfs=False)
        self.assertEqual(response.status_code, 400, response.text)

    def test_v1_package_does_not_reenable_source_monitoring(self):
        self.new_task(invite_member=False)
        exported = self.package(include_pdfs=False)
        original = zipfile.ZipFile(io.BytesIO(exported.content))
        manifest = json.loads(original.read('manifest.json'))
        self.assertEqual(manifest['schema'], 'reviewflow.task-package/1')
        task = json.loads(original.read('task.sanitized.json'))
        task['living_review_auto'] = {'enabled': True, 'interval_days': 5}
        data = json.dumps(task).encode('utf-8')
        for member in manifest['members']:
            if member['path'] == 'task.sanitized.json':
                member.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        output = io.BytesIO()
        with original, zipfile.ZipFile(output, 'w') as changed:
            for info in original.infolist():
                content = (data if info.filename == 'task.sanitized.json' else
                           json.dumps(manifest).encode('utf-8') if info.filename == 'manifest.json' else
                           original.read(info.filename))
                changed.writestr(info, content)
        files = {'package': ('legacy.zip', output.getvalue(), 'application/zip')}
        preview = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(preview.status_code, 200, preview.text)
        imported = self.client.post('/api/tasks/import-package', files=files, headers=self.auth())
        self.assertEqual(imported.status_code, 200, imported.text)
        new_id = imported.json()['task_id']
        current = self.client.get(f'/api/tasks/{new_id}/living-review/search-records', headers=self.auth())
        self.assertFalse(current.json()['living_review_auto']['enabled'])

    def test_malformed_search_state_is_a_structured_error_at_both_boundaries(self):
        self.new_task(invite_member=False)
        state = self.info.dir / 'living_review.json'
        state.write_text('{"search_records":[],"history":[]}', encoding='utf-8')
        valid = self.package(include_pdfs=False)
        self.assertEqual(valid.status_code, 200, valid.text)
        samples = [
            b'{"search_records":[],"history":[],"history":[]}',
            b'{"search_records":[],"history":[1]}',
            ('{"search_records":[],"history":[{"context":' + '[' * 140 + '0' + ']' * 140 + '}]}').encode(),
        ]
        for sample in samples:
            with self.subTest(sample=sample[:60]):
                state.write_bytes(sample)
                exported = self.package(include_pdfs=False)
                self.assertEqual(exported.status_code, 400, exported.text)
                self.assertIn('detail', exported.json())
                with zipfile.ZipFile(io.BytesIO(valid.content)) as original:
                    manifest = json.loads(original.read('manifest.json'))
                    for member in manifest['members']:
                        if member['path'] == 'search/living_review.json':
                            member.update(size=len(sample), sha256=hashlib.sha256(sample).hexdigest())
                    changed = io.BytesIO()
                    with zipfile.ZipFile(changed, 'w') as archive:
                        for info in original.infolist():
                            content = (sample if info.filename == 'search/living_review.json' else
                                       json.dumps(manifest).encode('utf-8') if info.filename == 'manifest.json' else
                                       original.read(info.filename))
                            archive.writestr(info, content)
                files = {'package': ('task.zip', changed.getvalue(), 'application/zip')}
                for endpoint in ('/api/tasks/import-package/preflight', '/api/tasks/import-package'):
                    response = self.client.post(endpoint, files=files, headers=self.auth())
                    self.assertEqual(response.status_code, 400, response.text)
                    self.assertIn('detail', response.json())

    def test_incomplete_schema_and_missing_snapshot_are_reported(self):
        self.new_task(invite_member=False)
        source = self.info.dir / 'search_strategies.sqlite3'
        for defect in ('incomplete_schema', 'missing_snapshot'):
            with self.subTest(defect=defect):
                source.unlink(missing_ok=True)
                with closing(sqlite3.connect(source, isolation_level=None)) as db:
                    schema = core._SCHEMA
                    if defect == 'incomplete_schema':
                        schema = schema.replace('id            INTEGER PRIMARY KEY AUTOINCREMENT,',
                                                'id            INTEGER,', 1)
                    db.executescript(schema)
                    db.executescript(core._IMMUTABLE_SQL)
                    db.execute("INSERT INTO search_strategy_meta VALUES('schema_version', ?)", (str(core.SCHEMA_VERSION),))
                    if defect == 'missing_snapshot':
                        db.execute("INSERT INTO search_strategies(title,database,query_text,snapshot_id,created_at,updated_at) VALUES('Saved','pubmed','a',99,'2024','2024')")
                response = self.package(include_pdfs=False)
                self.assertEqual(response.status_code, 400, response.text)
                self.assertIn('detail', response.json())

    def test_normal_revision_of_deleted_draft_remains_exportable(self):
        self.new_task(invite_member=False)
        with closing(core.ensure_library(self.info.dir, migrate_legacy=False)) as db:
            initial = core.create_strategy(db, {'title': 'Draft', 'database': 'pubmed',
                                               'query_text': 'learning[tiab]'}, actor='source author')
            revision = core.revise_strategy(db, initial['id'], actor='revising author')
            core.delete_draft(db, initial['id'])
            self.assertEqual(core.get_strategy(db, revision['id'])['prev_id'], initial['id'])
        exported = self.package(include_pdfs=False)
        self.assertEqual(exported.status_code, 200, exported.text)
        files = {'package': ('task.zip', exported.content, 'application/zip')}
        response = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text)

    def test_explicit_search_omission_skips_damaged_store_and_exports_v1(self):
        self.new_task(invite_member=False)
        database = self.info.dir / 'search_strategies.sqlite3'
        state = self.info.dir / 'living_review.json'
        backup = self.info.dir / 'living_review.json.bak'
        database.write_bytes(b'incomplete database')
        state.write_text('{incomplete state', encoding='utf-8')
        backup.write_bytes(b'incomplete backup')
        enable = self.client.post(f'/api/tasks/{self.task}/living-review/enable-auto',
                                  json={'enabled': True, 'interval_days': 5}, headers=self.auth())
        self.assertEqual(enable.status_code, 200, enable.text)
        default_preview = self.client.get(f'/api/tasks/{self.task}/package/preflight?include_pdfs=false', headers=self.auth())
        self.assertEqual(default_preview.status_code, 400, default_preview.text)
        default_export = self.package(include_pdfs=False)
        self.assertEqual(default_export.status_code, 400, default_export.text)
        with mock.patch.object(search_package, 'validate_database', side_effect=AssertionError('database inspected')), \
                mock.patch.object(search_package, 'validate_state', side_effect=AssertionError('state inspected')), \
                mock.patch.object(search_package, 'backup_status', side_effect=AssertionError('backup inspected')):
            preview = self.client.get(f'/api/tasks/{self.task}/package/preflight?include_pdfs=false&include_search=false', headers=self.auth())
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()['schema'], 'reviewflow.task-package/1')
            self.assertFalse(preview.json()['options']['include_search'])
            exported = self.client.post(f'/api/tasks/{self.task}/package/export',
                json={'include_pdfs': False, 'include_search': False}, headers=self.auth())
            self.assertEqual(exported.status_code, 200, exported.text)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            self.assertFalse(any(name.startswith('search/') for name in archive.namelist()))
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['schema'], 'reviewflow.task-package/1')
            self.assertFalse(manifest['options']['include_search'])
            self.assertNotIn('living_review_auto', json.loads(archive.read('task.sanitized.json')))
        files = {'package': ('legacy.zip', exported.content, 'application/zip')}
        preview_import = self.client.post('/api/tasks/import-package/preflight', files=files, headers=self.auth())
        self.assertEqual(preview_import.status_code, 200, preview_import.text)
        restored = self.client.post('/api/tasks/import-package', files=files, headers=self.auth())
        self.assertEqual(restored.status_code, 200, restored.text)
        task_id = restored.json()['task_id']
        current = self.client.get(f'/api/tasks/{task_id}/living-review/search-records', headers=self.auth())
        self.assertFalse(current.json()['living_review_auto']['enabled'])
        self.assertEqual(database.read_bytes(), b'incomplete database')
        self.assertEqual(state.read_text(encoding='utf-8'), '{incomplete state')
        self.assertEqual(backup.read_bytes(), b'incomplete backup')
