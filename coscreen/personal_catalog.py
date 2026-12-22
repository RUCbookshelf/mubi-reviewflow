"""Strip retired private labels from disposable task-package snapshots."""
import sqlite3
from pathlib import Path


def strip_from_package_snapshot(path: Path):
    """Remove legacy data only from an export copy, never from a member's library."""
    conn = sqlite3.connect(path)
    try:
        names = ('personal_report_labels', 'personal_catalog_previews', 'personal_catalog_receipts')
        present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not present.intersection(names):
            return
        conn.execute('PRAGMA secure_delete=ON')
        conn.execute('DROP TABLE IF EXISTS personal_report_labels')
        conn.execute('DROP TABLE IF EXISTS personal_catalog_previews')
        conn.execute('DROP TABLE IF EXISTS personal_catalog_receipts')
        conn.commit()
        conn.execute('VACUUM')
    finally:
        conn.close()
