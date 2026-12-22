import sqlite3

from coscreen import personal_catalog as catalog


def test_package_snapshot_removes_private_catalog_and_bytes(tmp_path):
    path = tmp_path / 'copy.db'
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE personal_report_labels (report_id TEXT, label TEXT)')
    conn.execute('CREATE TABLE personal_catalog_previews (preview_id TEXT)')
    conn.execute('CREATE TABLE personal_catalog_receipts (request_id TEXT)')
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
