"""Counted duplicates and their record IDs share the same source allocation."""
from contextlib import closing
import sqlite3

from coscreen import review_analysis as analysis
from coscreen import db as db_mod
from coscreen.models import Article
from custom_backend.prisma_task_metrics import _duplicate_records
from test_irl_prisma_reconcile import Helpers


def test_allocation_prefers_database_and_follows_duplicate_roots():
    roots = {'A': 'A', 'B': 'A', 'C': 'C'}
    def row(record_id, key):
        return {'id': record_id, 'canonical_key': key, 'created_at': 'same'}
    db, other = _duplicate_records([row('d1', 'A'), row('d2', 'B')],
        [row('w1', 'A'), row('w2', 'C'), row('w3', 'C')], roots.__getitem__)
    assert [item['object_id'] for item in db] == ['d2']
    assert [item['object_id'] for item in other] == ['w1', 'w3']


class TestDuplicateRecords(Helpers):
    def test_live_and_frozen_ids_across_source_types(self):
        _, base, db = self.new_task('dedup-ids')
        self.import_ris(base, 'search-a.ris', [('K1', 'Synthetic K1', '10.1/k1')])
        self.import_ris(base, 'db-b.ris', [('K1b', 'Synthetic K1', '10.1/k1')])
        self.import_ris(base, 'web-a.ris', [('K1c', 'Synthetic K1', '10.1/k1')])
        self.import_ris(base, 'web-b.ris', [('K2', 'Synthetic K2', '10.1/k2')])
        self.import_ris(base, 'web-c.ris', [('K2b', 'Synthetic K2', '10.1/k2')])
        self.set_source_type(base, 'search-a.ris', 'database')
        self.set_source_type(base, 'db-b.ris', 'database')
        for name in ('web-a.ris', 'web-b.ris', 'web-c.ris'):
            self.set_source_type(base, name, 'website')
        for key in ('K1', 'K2'):
            self.decide(base, key, 'include')
            self.decide(base, key, 'include', 'stage2')
            self.set_retrieval(base, key, 'retrieved', 'dedup-ids-retr-' + key)
        analysis.save_study(db, 'S1', 'First study', ['K1'])
        analysis.save_study(db, 'S2', 'Another study', ['K2'])
        payload = self.metrics(base)
        cells = self.cells(payload)
        self.assertEqual(cells['duplicates_removed.db_registry']['value'], 1)
        self.assertEqual(cells['duplicates_removed.other_sources']['value'], 2)
        self.assertEqual(payload['flow_arithmetic']['status'], 'ok', payload['flow_arithmetic'])
        current = {cell: self.cell_ids(base, cell) for cell in
                   ('duplicates_removed.db_registry', 'duplicates_removed.other_sources')}
        self.assertEqual([len(current[cell]) for cell in current], [1, 2])
        self.assertEqual(len(set(current['duplicates_removed.db_registry']) &
                             set(current['duplicates_removed.other_sources'])), 0)
        with closing(sqlite3.connect(str(db))) as conn:
            types = dict(conn.execute('SELECT id,filename FROM workflow_source_records'))
        self.assertTrue(all(types[key] in ('search-a.ris', 'db-b.ris')
                            for key in current['duplicates_removed.db_registry']))
        self.assertIn('web-a.ris', [types[key] for key in current['duplicates_removed.other_sources']])
        frozen = self.freeze(base, 'dedup-ids-freeze')
        self.assertEqual(frozen.status_code, 200, frozen.text)
        snapshot_id = frozen.json()['snapshot_id']
        for cell_id, expected in current.items():
            response = self.client.get(base + '/prisma-metrics/records', headers=self.headers,
                params={'cell_id': cell_id, 'snapshot_id': snapshot_id})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(sorted(item['object_id'] for item in response.json()['items']), expected)
        # Reclassification changes the branch allocation. The old frozen record
        # list stays readable but must not be presented as the current snapshot.
        self.set_source_type(base, 'web-a.ris', 'database')
        changed = self.metrics(base)
        self.assertEqual(self.cells(changed)['duplicates_removed.db_registry']['value'], 2)
        self.assertEqual(self.cells(changed)['duplicates_removed.other_sources']['value'], 1)
        self.assertEqual(changed['flow_arithmetic']['status'], 'ok')
        self.assertNotEqual(changed['review_status'], 'current')
        self.assertIsNone(changed['snapshot_id'])
        self.set_source_type(base, 'web-a.ris', 'website')
        occurrence = self.occurrences(base)[('web-a.ris', 'K1')][0]
        with closing(sqlite3.connect(str(db))) as conn:
            withdrawn_record = conn.execute(
                'SELECT record_id FROM workflow_import_occurrences WHERE occurrence_id=?',
                (occurrence,)).fetchone()[0]
        self.command(base, {'kind': 'withdraw', 'scope': {'occurrence_ids': [occurrence]},
            'options': {'count_disposition': 'eligible_search_removed_before_screening',
                'report_resolutions': [{'report_id': 'K1', 'action': 'retain_active',
                                        'basis': 'database sources remain'}]}}, 'dedup-withdraw')
        withdrawn = self.metrics(base)
        self.assertEqual(self.cells(withdrawn)['duplicates_removed.db_registry']['value'], 1)
        self.assertEqual(self.cells(withdrawn)['duplicates_removed.other_sources']['value'], 1)
        self.assertEqual(self.cells(withdrawn)['records_removed_before_screening.'
                        'eligible_search_removed_before_screening']['value'], 1)
        self.assertEqual(withdrawn['flow_arithmetic']['status'], 'ok', withdrawn['flow_arithmetic'])
        self.assertNotIn(withdrawn_record, self.cell_ids(base, 'duplicates_removed.other_sources'))
        old = self.client.get(base + '/prisma-metrics/records', headers=self.headers,
            params={'cell_id': 'duplicates_removed.other_sources', 'snapshot_id': snapshot_id})
        self.assertEqual(sorted(item['object_id'] for item in old.json()['items']),
                         current['duplicates_removed.other_sources'])

    def test_legacy_unrepresented_report_stays_unknown(self):
        _, base, db = self.new_task('legacy-no-provenance')
        db_mod.upsert_articles(db, [Article(zotero_key='legacy', title='Legacy')], [])
        payload = self.metrics(base)
        cell = self.cells(payload)['duplicates_removed.db_registry']
        self.assertFalse(payload['coverage_complete'])
        self.assertIsNone(cell['value'])
        self.assertFalse(cell['certain'])
        self.assertEqual(self.cell_ids(base, 'duplicates_removed.db_registry'), [])

    def test_unclassified_source_keeps_dedup_unknown(self):
        _, base, _ = self.new_task('unknown-provenance')
        self.import_ris(base, 'unknown.ris', [('K1', 'One', '10.9/unknown')])
        payload = self.metrics(base)
        self.assertFalse(payload['coverage_complete'])
        for cell_id in ('duplicates_removed.db_registry', 'duplicates_removed.other_sources'):
            cell = self.cells(payload)[cell_id]
            self.assertIsNone(cell['value'])
            self.assertFalse(cell['certain'])
            self.assertEqual(self.cell_ids(base, cell_id), [])
