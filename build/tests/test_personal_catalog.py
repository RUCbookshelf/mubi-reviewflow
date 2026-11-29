import sqlite3

import pytest

from coscreen import personal_catalog as catalog


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    catalog.initialize(conn)
    conn.commit()
    yield conn
    conn.close()


def make_preview(conn, *, scope=None, ids=None, label='review'):
    conn.execute('BEGIN IMMEDIATE')
    result = catalog.preview(conn, actor='1', task='t', scope=scope or {'kind': 'page'},
                             projection_revision='v1', report_ids=ids or ['a', 'b'], label=label, now=10)
    conn.commit()
    return result


def apply(conn, preview_id, **overrides):
    params = dict(actor='1', task='t', request_id='request-1', preview_id=preview_id,
                  current_scope={'kind': 'page'}, current_projection_revision='v1',
                  current_report_ids=['a', 'b'], now=11)
    params.update(overrides)
    return catalog.commit(conn, **params)


def test_exact_preview_atomic_receipt_and_replay(db):
    p = make_preview(db)
    db.execute('BEGIN IMMEDIATE')
    result = apply(db, p['preview_id'])
    assert [r['status'] for r in result['results']] == ['added', 'added']
    db.commit()
    db.execute('BEGIN IMMEDIATE')
    replay = apply(db, p['preview_id'], current_projection_revision='v2', now=5000)
    assert replay['idempotent'] and replay['results'] == result['results']
    with pytest.raises(catalog.CatalogConflict):
        apply(db, 'another-preview')
    db.rollback()
    assert db.execute('SELECT COUNT(*) FROM personal_report_labels').fetchone()[0] == 2


@pytest.mark.parametrize('changed', [
    {'current_scope': {'kind': 'all'}}, {'current_projection_revision': 'v2'},
    {'current_report_ids': ['b', 'a']}, {'current_report_ids': ['a']}, {'now': 3610},
    {'actor': '2'}, {'task': 'another'},
])
def test_changed_scope_expiry_or_identity_reject_without_mutation(db, changed):
    p = make_preview(db)
    db.execute('BEGIN IMMEDIATE')
    with pytest.raises(catalog.CatalogConflict):
        apply(db, p['preview_id'], **changed)
    db.rollback()
    assert db.execute('SELECT COUNT(*) FROM personal_report_labels').fetchone()[0] == 0
    assert db.execute('SELECT COUNT(*) FROM personal_catalog_receipts').fetchone()[0] == 0


def test_label_change_since_preview_rejects_and_rollback_is_atomic(db):
    p = make_preview(db)
    db.execute('INSERT INTO personal_report_labels VALUES (?,?)', ('a', 'review'))
    db.commit()
    db.execute('BEGIN IMMEDIATE')
    with pytest.raises(catalog.CatalogConflict):
        apply(db, p['preview_id'])
    db.rollback()
    assert db.execute('SELECT report_id FROM personal_report_labels').fetchall() == [('a',)]
    q = make_preview(db)
    db.execute('BEGIN IMMEDIATE')
    result = apply(db, q['preview_id'], request_id='second')
    assert [r['status'] for r in result['results']] == ['already_present', 'added']
    db.rollback()
    assert db.execute('SELECT report_id FROM personal_report_labels').fetchall() == [('a',)]
    assert not db.execute('SELECT * FROM personal_catalog_receipts').fetchall()


def test_duplicate_ids_and_invalid_label_rejected(db):
    db.execute('BEGIN IMMEDIATE')
    with pytest.raises(ValueError):
        catalog.preview(db, actor='1', task='t', scope={'kind': 'selected'}, projection_revision='v', report_ids=['a', 'a'], label='x')
    with pytest.raises(ValueError):
        catalog.preview(db, actor='1', task='t', scope={'kind': 'all'}, projection_revision='v', report_ids=['a'], label=' x')
    db.rollback()


def test_package_snapshot_removes_private_catalog_and_bytes(tmp_path):
    path = tmp_path / 'copy.db'
    conn = sqlite3.connect(path)
    catalog.initialize(conn)
    conn.execute('INSERT INTO personal_report_labels VALUES (?,?)', ('report', 'private-label-unique'))
    conn.execute('CREATE TABLE other_data (value TEXT)')
    conn.execute("INSERT INTO other_data VALUES ('kept')")
    conn.commit()
    conn.close()
    catalog.strip_from_package_snapshot(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT value FROM other_data').fetchone() == ('kept',)
        assert not conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'personal_catalog%' OR name='personal_report_labels'").fetchall()
    assert b'private-label-unique' not in path.read_bytes()
