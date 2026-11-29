"""Synthetic read-only overview and authorization regression tests."""
from types import SimpleNamespace
import hashlib
import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from custom_backend import workspace_overview_api as overview


class Runtime:
    def __init__(self, ctx):
        self.ctx = ctx
        self.data_dir = ctx.info.dir
    def readonly_context(self, task_id, user):
        if user['user_id'] != 1:
            raise HTTPException(403, 'Task access denied.')
        return self.ctx
    def allowed_sources(self, ctx, stage):
        return ['unassigned']
    def eligible(self, ctx, stage):
        return ([{'zotero_key': 'a'}, {'zotero_key': 'b'}], {'a': {'decision': 'include'}})
    def scoped(self, ctx, stage, rows):
        return rows
    @staticmethod
    def _screener_library_503():
        return HTTPException(503, 'unavailable')


def make_client(tmp_path, monkeypatch, *, team=False, role=None, aggregate=None):
    db = tmp_path / 'owner.db'
    with sqlite3.connect(db) as c:
        c.executescript('''CREATE TABLE workflow_import_metadata(action TEXT);
            INSERT INTO workflow_import_metadata VALUES (NULL), ('accepted');
            CREATE TABLE workflow_import_candidates(kind TEXT,status TEXT);
            INSERT INTO workflow_import_candidates VALUES ('identity_conflict','pending'),('duplicate','pending');
            CREATE TABLE workflow_source_records(state TEXT);
            INSERT INTO workflow_source_records VALUES ('staged'),('active');''')
    ctx = SimpleNamespace(info=SimpleNamespace(task_id='synthetic', display_name='Synthetic', dir=tmp_path, degraded=False),
        owner_db=db, actor_db=db, collaboration_db=tmp_path/'collaboration.db', task_kind='team' if team else 'personal',
        can_manage=True, team_read_scope=None)
    rt = Runtime(ctx)
    monkeypatch.setattr(overview.store, 'settings', lambda _: {'evidence_required_field_ids': [], 'stages': {s: {'mode': 'all'} for s in ('screen','fulltext','coding')}})
    if team:
        monkeypatch.setattr(overview.task_collaboration, 'resolve_business_role', lambda *a, **kw: role)
        monkeypatch.setattr(overview, '_team_stage_count', lambda *a: 3)
    app = FastAPI()
    app.state.review_workflow = rt
    def user(): return {'user_id': 1, 'username': 'synthetic'}
    overview.register_workspace_overview_routes(app, user, aggregate)
    return TestClient(app), db, app, user


def test_counts_units_and_repeated_reads_are_read_only(tmp_path, monkeypatch):
    client, db, _, _ = make_client(tmp_path, monkeypatch)
    before = hashlib.sha256(db.read_bytes()).digest()
    a = client.get('/api/tasks/synthetic/workspace-overview')
    b = client.get('/api/tasks/synthetic/workspace-overview')
    assert a.status_code == b.status_code == 200
    items = {x['id']: x for x in a.json()['items']}
    assert (items['identity_review']['count'], items['identity_review']['count_unit']) == (1, 'identity_group')
    assert (items['metadata_review']['count'], items['activation']['count']) == (1, 1)
    assert items['personal_screen']['count'] == 1
    assert items['coding_continue']['count'] == 2
    assert items['fulltext_retrieval']['count'] is None
    assert items['owner_role']['count_state'] == 'not_applicable' and items['owner_role']['count'] is None
    assert hashlib.sha256(db.read_bytes()).digest() == before


def test_unconfigured_owner_never_bypasses_team_role_or_invokes_facts(tmp_path, monkeypatch):
    def forbidden(*args):
        raise AssertionError('facts must not be queried without role')
    client, _, _, _ = make_client(tmp_path, monkeypatch, team=True,
        role={'role': None, 'conflict': False}, aggregate=forbidden)
    items = {x['id']: x for x in client.get('/api/tasks/synthetic/workspace-overview').json()['items']}
    assert items['owner_role']['count'] == 1 and items['owner_role']['access']
    for key in ('personal_screen', 'personal_fulltext', 'coding_continue', 'fulltext_retrieval', 'adjudication'):
        assert items[key]['access'] is False and items[key]['action'] is None
    assert items['personal_screen']['reason_code'] == 'team_role_unconfigured'


def test_conflicting_owner_roles_are_distinct_from_unconfigured(tmp_path, monkeypatch):
    client, _, _, _ = make_client(tmp_path, monkeypatch, team=True,
        role={'role': None, 'conflict': True})
    items = {x['id']: x for x in client.get('/api/tasks/synthetic/workspace-overview').json()['items']}
    assert items['owner_role']['reason_code'] == 'team_role_conflict'
    assert items['owner_role']['access'] is True
    assert items['personal_screen']['reason_code'] == 'team_role_conflict'
    assert items['personal_screen']['access'] is False


def test_aggregate_is_bound_and_never_exposes_decisions(tmp_path, monkeypatch):
    def facts(task_id, user, source):
        assert (task_id, user['user_id'], source) == ('synthetic', 1, None)
        return {'scope': 'fulltext_worklist', 'needs_attention': 2, 'policy_version': 7,
                'private': 'must not escape'}
    client, _, app, dependency = make_client(tmp_path, monkeypatch, aggregate=facts)
    response = client.get('/api/tasks/synthetic/workspace-overview')
    assert response.status_code == 200
    item = next(x for x in response.json()['items'] if x['id'] == 'fulltext_retrieval')
    assert item['count'] == 2 and item['scope'] == 'fulltext_worklist'
    assert 'private' not in response.text
    app.dependency_overrides[dependency] = lambda: {'user_id': 9, 'username': 'other'}
    assert client.get('/api/tasks/synthetic/workspace-overview').status_code == 403


def test_fulltext_storage_issue_leaves_other_overview_items_visible(tmp_path, monkeypatch):
    def unavailable(*_):
        raise HTTPException(503, 'synthetic storage unavailable')
    client, _, _, _ = make_client(tmp_path, monkeypatch, aggregate=unavailable)
    response = client.get('/api/tasks/synthetic/workspace-overview')
    assert response.status_code == 200
    items = {item['id']: item for item in response.json()['items']}
    assert items['personal_screen']['count'] == 1
    assert items['fulltext_retrieval']['count'] is None
    assert items['fulltext_retrieval']['reason_code'] == 'overview.fulltext_unavailable'
