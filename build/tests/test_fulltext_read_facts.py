import sqlite3

import pytest

from custom_backend.fulltext_read_facts import project_fulltext_facts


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
