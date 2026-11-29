"""Real team graph, blind votes, and read-only overview regression."""
import hashlib
import importlib.util
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


def test_team_overview_uses_protected_reads_and_does_not_open_arbitration():
    spec = importlib.util.spec_from_file_location('fixture_team_overview', Path(__file__).with_name('test_216_team_arbitration_session.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fixture = module.TeamArbitrationSessionTests
    try:
        from custom_backend import auth
        create_user = auth.create_user
        suffix = uuid4().hex[:6]
        with patch.object(auth, 'create_user', side_effect=lambda name, password: create_user(name + suffix, password)):
            fixture.setUpClass()
        paths = [fixture.collab_path, *fixture.user_db.values()]
        before = {p: hashlib.sha256(p.read_bytes()).digest() for p in paths}
        # Overview must not open a session or invoke the vote-revealing preview.
        with patch('custom_backend.arbitration_session_api._enumerate_ready_snapshot', side_effect=AssertionError('blind preview')):
            owner = fixture.client.get(f'/api/tasks/{fixture.task_id}/workspace-overview', headers=fixture._auth('p19owner'))
            member = fixture.client.get(f'/api/tasks/{fixture.task_id}/workspace-overview', headers=fixture._auth('p19screenerA'))
            outsider = fixture.client.get(f'/api/tasks/{fixture.task_id}/workspace-overview', headers=fixture._auth('p19screenerC'))
        assert owner.status_code == member.status_code == 200, (owner.text, member.text)
        assert outsider.status_code == 403
        assert 'include' not in owner.text and 'exclude' not in owner.text
        owner_items = {x['id']: x for x in owner.json()['items']}
        assert owner_items['adjudication']['access'] is True
        assert owner_items['adjudication']['action']['page'] == 'arbitration'
        assert owner_items['adjudication']['count_state'] == 'unavailable'
        items = {x['id']: x for x in member.json()['items']}
        assert items['personal_screen']['count_state'] == 'known'
        assert items['personal_screen']['count'] == 0
        with closing(sqlite3.connect(fixture.collab_path)) as conn:
            table = conn.execute("SELECT name FROM sqlite_master WHERE name='team_arbitration_session'").fetchone()
            assert not table or conn.execute('SELECT COUNT(*) FROM team_arbitration_session').fetchone()[0] == 0
        assert before == {p: hashlib.sha256(p.read_bytes()).digest() for p in paths}
    finally:
        if hasattr(fixture, 'client'):
            fixture.tearDownClass()
