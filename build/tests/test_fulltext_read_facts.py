import sqlite3
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_backend.fulltext_read_facts import _selected_rows, project_fulltext_facts


def test_scoped_independent_axes_and_no_path_disclosure(tmp_path):
    owner = sqlite3.connect(':memory:')
    actor = sqlite3.connect(':memory:')
    owner.execute('CREATE TABLE review_report_retrieval(report_id TEXT, status TEXT)')
    actor.execute('CREATE TABLE fulltexts(zotero_key TEXT, path TEXT)')
    pdf = tmp_path / 'one.pdf'
    pdf.write_bytes(b'%PDF-test')
    outside = tmp_path.parent / 'outside.pdf'
    owner.executemany('INSERT INTO review_report_retrieval VALUES (?,?)', [
        ('a', 'retrieved'), ('b', 'not_retrieved'), ('secret', 'retrieved')])
    actor.executemany('INSERT INTO fulltexts VALUES (?,?)', [
        ('a', str(pdf)), ('b', str(tmp_path / 'missing.pdf')),
        ('c', str(outside)), ('secret', str(pdf))])
    before = (owner.total_changes, actor.total_changes)
    result = project_fulltext_facts(owner, actor, ['a', 'b', 'c', 'd', 'a'], tmp_path)
    assert result == {
        'a': {'retrieval_state': 'retrieved', 'attachment_state': 'available'},
        'b': {'retrieval_state': 'not_retrieved', 'attachment_state': 'missing'},
        'c': {'retrieval_state': None, 'attachment_state': 'unavailable'},
        'd': {'retrieval_state': None, 'attachment_state': 'missing'},
    }
    assert (owner.total_changes, actor.total_changes) == before
    assert str(tmp_path) not in repr(result)
    assert project_fulltext_facts(owner, None, ['a'], tmp_path) == {
        'a': {'retrieval_state': 'retrieved', 'attachment_state': 'unavailable'}}


def test_batched_keys_and_storage_failure(tmp_path):
    owner = sqlite3.connect(':memory:')
    actor = sqlite3.connect(':memory:')
    owner.execute('CREATE TABLE review_report_retrieval(report_id TEXT, status TEXT)')
    actor.execute('CREATE TABLE fulltexts(zotero_key TEXT, path TEXT)')
    keys = [str(i) for i in range(1001)]
    owner.executemany('INSERT INTO review_report_retrieval VALUES (?,?)',
                      [(key, 'sought') for key in keys])
    assert len(project_fulltext_facts(owner, actor, keys, tmp_path)) == len(keys)
    owner.close()
    with pytest.raises(sqlite3.ProgrammingError):
        project_fulltext_facts(owner, actor, ['0'], tmp_path)


def test_fixed_query_kinds_and_legacy_missing_tables(tmp_path):
    with sqlite3.connect(':memory:') as conn:
        assert _selected_rows(conn, 'retrieval', ['a']) == {}
        assert _selected_rows(conn, 'attachment', ['a']) == {}
        with pytest.raises(ValueError, match='Unknown full-text fact kind'):
            _selected_rows(conn, 'unknown', ['a'])
        assert project_fulltext_facts(conn, conn, ['a'], tmp_path) == {
            'a': {'retrieval_state': None, 'attachment_state': 'missing'}}


def test_oversized_attachment_is_not_openable(tmp_path, monkeypatch):
    owner = sqlite3.connect(':memory:')
    actor = sqlite3.connect(':memory:')
    actor.execute('CREATE TABLE fulltexts(zotero_key TEXT, path TEXT)')
    pdf = tmp_path / 'oversized.pdf'
    pdf.touch()
    actor.execute('INSERT INTO fulltexts VALUES (?,?)', ('a', str(pdf)))
    original_stat = Path.stat
    def pretend_large(path, *args, **kwargs):
        if path == pdf:
            return SimpleNamespace(st_mode=stat.S_IFREG, st_size=100 * 1024 * 1024 + 1)
        return original_stat(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'stat', pretend_large)
    assert project_fulltext_facts(owner, actor, ['a'], tmp_path)['a']['attachment_state'] == 'unavailable'
