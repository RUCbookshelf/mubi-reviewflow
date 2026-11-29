"""Targeted checks for current identity lookups in included-only outputs."""
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from coscreen import included_reports


@pytest.fixture
def temp_directory():
    with tempfile.TemporaryDirectory(prefix='included-identity-') as name:
        yield Path(name)


def test_identity_uses_indexed_batches_and_preserves_queue(temp_directory, monkeypatch):
    tmp_path = temp_directory
    identity = tmp_path / 'identity.sqlite'
    with closing(sqlite3.connect(identity)) as conn:
        conn.execute('CREATE TABLE articles (zotero_key TEXT PRIMARY KEY, is_duplicate_of TEXT)')
        conn.executemany('INSERT INTO articles VALUES (?, ?)', [
            ('K1', None), ('K2', 'K1'), ('K3', None), ('K4', None),
            ('K5', None), ('UNRELATED', None)])
        conn.commit()

    queue = ['K4', 'K2', 'MISSING', 'K1', 'K3', 'K5', 'K4']
    monkeypatch.setattr(included_reports.coding_mod, 'coding_queue', lambda db, mode: queue)
    monkeypatch.setattr(included_reports, '_IDENTITY_QUERY_BATCH_SIZE', 3)
    statements = []
    original_connect = included_reports.workflow.connect

    def traced_connect(db, *, read_only=False):
        conn = original_connect(db, read_only=read_only)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(included_reports.workflow, 'connect', traced_connect)
    assert included_reports.included_report_ids(
        tmp_path / 'reviewer.sqlite', {'K3'}, identity_db=identity) == ['K4', 'K1', 'K5', 'K4']
    queries = [s for s in statements if s.startswith('SELECT zotero_key FROM articles')]
    assert len(queries) == 2
    assert all('zotero_key IN (' in query for query in queries)


def test_empty_queue_still_reports_missing_identity_schema(temp_directory, monkeypatch):
    tmp_path = temp_directory
    identity = tmp_path / 'missing.sqlite'
    sqlite3.connect(identity).close()
    monkeypatch.setattr(included_reports.coding_mod, 'coding_queue', lambda db, mode: [])
    with pytest.raises(sqlite3.OperationalError, match='no such table'):
        included_reports.included_report_ids(tmp_path / 'reviewer.sqlite', identity_db=identity)
