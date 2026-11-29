"""Table 1 shares the reviewer catalog without changing inclusion or order."""
import tempfile
from pathlib import Path
from unittest.mock import patch

from coscreen import db, fulltext
from coscreen.models import Article
from custom_backend.tables_api import CharacteristicsIn, _table1_payload


def test_table1_uses_one_catalog_read_for_all_inclusion_modes():
    with tempfile.TemporaryDirectory(prefix='table1-reads-') as directory:
        path = Path(directory) / 'reviewer.db'
        db.init_db(path)
        db.upsert_articles(path, [
            Article('K1', title='First', authors='Zed', year=2020),
            Article('K2', title='Second', authors='Ada', year=2021),
            Article('K3', title='Third', authors='Bob', year=2022),
        ], [])
        for key in ('K1', 'K2', 'K3'):
            db.save_decision(path, key, 'include')
        for key in ('K1', 'K2'):
            fulltext.save_stage2(path, key, 'include')

        original = db.list_articles
        for mode, expected in (
            ('stage1', ['K2', 'K3', 'K1']),
            ('stage1_stage2', ['K2', 'K1']),
            ('matrix', ['K2', 'K1']),
        ):
            with patch.object(db, 'list_articles', wraps=original) as spy:
                payload = _table1_payload(path, CharacteristicsIn(inclusion=mode, sort='author_year'))
            assert spy.call_count == 1
            assert [row['zotero_key'] for row in payload['rows']] == expected

        payload = _table1_payload(path, CharacteristicsIn(inclusion='stage1'), archived_keys={'K2'})
        assert [row['zotero_key'] for row in payload['rows']] == ['K1', 'K3']
