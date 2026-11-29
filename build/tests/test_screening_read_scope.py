"""Real synthetic team scope regression, with no queue initialization writes."""
import importlib.util
import hashlib
import os
import sqlite3
from contextlib import closing
from time import perf_counter
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from custom_backend.screening_read_service import (authorized_queue_projection, filter_work_queue,
    screening_write_blocks, aggregate_fulltext_worklist)
from coscreen import review_workflow as workflow


def test_team_fixture_cleans_up_when_setup_fails(monkeypatch):
    class FailedFixture:
        cleaned = False

        @classmethod
        def setUpClass(cls):
            raise RuntimeError('synthetic setup failure')

        @classmethod
        def doClassCleanups(cls):
            cls.cleaned = True

    from types import SimpleNamespace
    spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
    monkeypatch.setattr(importlib.util, 'spec_from_file_location', lambda *args: spec)
    monkeypatch.setattr(importlib.util, 'module_from_spec',
                        lambda _spec: SimpleNamespace(PkgITeamQueueTests=FailedFixture))
    with pytest.raises(RuntimeError, match='synthetic setup failure'):
        test_team_scope_matches_sealed_domain_and_rejects_outsider()
    assert FailedFixture.cleaned


def test_team_scope_matches_sealed_domain_and_rejects_outsider():
    path = Path(__file__).with_name('test_216_pkgl_team_queue.py')
    spec = importlib.util.spec_from_file_location('synthetic_team_scope_fixture', path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    cls = fixture.PkgITeamQueueTests
    from custom_backend import auth
    create_user = auth.create_user
    suffix = uuid4().hex[:6]
    try:
        with patch.object(auth, 'create_user', side_effect=lambda name, password: create_user(name + suffix, password)):
            cls.setUpClass()
        runtime = cls._runtime_for(cls.rwa)
        task = cls.task_id['team']
        user = cls.users['pkgld']
        vote = cls.client.post(f'/api/tasks/{task}/decisions',
            headers=cls._auth_setup('pkgla'), json={'zotero_key': fixture.KEY_OPEN,
            'decision': 'exclude', 'reason': 'private synthetic reason', 'notes': '', 'tags': None})
        assert vote.status_code == 200, vote.text
        team_owner_db = cls.user_db[task]['pkglowner']
        with closing(sqlite3.connect(team_owner_db)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS review_report_retrieval(report_id TEXT PRIMARY KEY, status TEXT NOT NULL)')
            conn.execute('INSERT INTO review_report_retrieval VALUES (?, ?)', (fixture.KEY_OPEN, 'not_retrieved'))
            conn.executemany('INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) VALUES(?,?,?,?,?)',
                [('source-a', 'Source A', 'source a', 1, '2026-01-01'),
                 ('source-b', 'Source B', 'source b', 0, '2026-01-01')])
            conn.execute('DELETE FROM workflow_article_sources WHERE zotero_key=?', (fixture.KEY_OPEN,))
            conn.executemany('INSERT INTO workflow_article_sources(zotero_key,source_id) VALUES(?,?)',
                             [(fixture.KEY_OPEN, 'source-a'), (fixture.KEY_OPEN, 'source-b')])
        task_dir = cls.collab_path[task].parent
        def db_hashes():
            return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in task_dir.glob('*.db')}
        before = db_hashes()
        with authorized_queue_projection(runtime, task, user, 'fulltext') as (ctx, rows, scope):
            assert scope is not None
            assert fixture.KEY_SEALED in {row['zotero_key'] for row in rows}
            keys = [row['zotero_key'] for row in rows]
            bulk = screening_write_blocks(ctx, scope, 'fulltext', keys, workflow.settings(ctx.owner_db))
            assert bulk == {key: runtime._team_gate_reason(ctx, scope, 'fulltext', key) for key in keys}
        with authorized_queue_projection(runtime, task, user, 'screen') as (ctx, rows, scope):
            keys = [row['zotero_key'] for row in rows]
            bulk = screening_write_blocks(ctx, scope, 'screen', keys, workflow.settings(ctx.owner_db))
            assert bulk == {key: runtime._team_gate_reason(ctx, scope, 'screen', key) for key in keys}
        result = filter_work_queue(runtime, task, user, 'fulltext', positive=['sealed'])
        assert [row['key'] for row in result['items']] == [fixture.KEY_SEALED]
        assert result['total_scope'] >= 1
        solo = cls.task_id['solo']
        solo_user = cls.users['pkgscolo']
        solo_result = filter_work_queue(runtime, solo, solo_user, 'screen', positive=['solo'])
        assert [row['key'] for row in solo_result['items']] == [fixture.KEY_SOLO]
        solo_worklist = cls.client.post(f'/api/tasks/{solo}/fulltext-worklist/query',
                                        headers=cls._auth_setup('pkgscolo'), json={})
        assert solo_worklist.status_code == 200, solo_worklist.text
        assert solo_worklist.json()['items'][0]['can_edit_retrieval'] is True
        route = f'/api/tasks/{task}/work-queue/screen/filter'
        response = cls.client.post(route, headers=cls._auth_setup('pkgld'), json={'page_size': 1})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['total_scope'] == 2 and len(body['items']) == 1
        assert body['next_cursor']
        active = cls.client.post(route, headers=cls._auth_setup('pkgld'), json={'source_id': 'source-a'}).json()
        inactive = cls.client.post(route, headers=cls._auth_setup('pkgld'), json={'source_id': 'source-b'}).json()
        assert [item['key'] for item in active['items']] == [fixture.KEY_OPEN]
        assert inactive['total_scope'] == 0
        assert 'Source B' not in repr(active['facets']['source'])
        peer_view = cls.client.post(route, headers=cls._auth_setup('pkgld'), json={}).json()
        own_view = cls.client.post(route, headers=cls._auth_setup('pkgla'), json={}).json()
        assert 'private synthetic reason' not in repr(peer_view)
        assert 'private synthetic reason' in repr(own_view['facets']['exclusion_reason'])
        peer_open = next(item for item in peer_view['items'] if item['key'] == fixture.KEY_OPEN)
        own_open = next(item for item in own_view['items'] if item['key'] == fixture.KEY_OPEN)
        assert 'pending' in peer_open['status'] and 'exclude' in own_open['status']
        worklist = cls.client.post(f'/api/tasks/{task}/fulltext-worklist/query',
                                  headers=cls._auth_setup('pkgld'), json={})
        assert worklist.status_code == 200, worklist.text
        work_body = worklist.json()
        unacquired = next(row for row in work_body['items'] if row['key'] == fixture.KEY_OPEN)
        assert unacquired['retrieval_state'] == 'not_retrieved'
        assert not unacquired['can_screen'] and not unacquired['can_edit_retrieval']
        aggregate = aggregate_fulltext_worklist(runtime, task, user)
        assert aggregate['total'] == work_body['total_scope']
        assert aggregate['needs_attention'] == work_body['fulltext_summary']['needs_attention']
        overview = cls.client.get(f'/api/tasks/{task}/workspace-overview',
                                  headers=cls._auth_setup('pkgld'))
        assert overview.status_code == 200, overview.text
        retrieval = next(item for item in overview.json()['items'] if item['id'] == 'fulltext_retrieval')
        assert retrieval['count_state'] == 'known'
        assert retrieval['count'] == aggregate['needs_attention']
        assert retrieval['scope'] == 'fulltext_worklist'
        assert str(task_dir) not in repr(work_body)
        stale = cls.client.post(route, headers=cls._auth_setup('pkgld'),
                                json={'page_size': 1, 'cursor': body['next_cursor'],
                                      'query': {'positive': ['sealed']}})
        assert stale.status_code == 409
        denied = cls.client.post(route, headers=cls._auth_setup('pkgscolo'), json={})
        assert denied.status_code == 403
        pdf_route = f'/api/tasks/{task}/fulltext/pdf-matches'
        filenames = [f'{key}.pdf' for key in (fixture.KEY_SEALED, fixture.KEY_OPEN)]
        pdf_matches = cls.client.post(pdf_route, headers=cls._auth_setup('pkgld'),
                                      json={'filenames': filenames})
        assert pdf_matches.status_code == 200, pdf_matches.text
        assert [row['candidate_count'] for row in pdf_matches.json()['matches']] == [1, 0]
        assert 'private synthetic reason' not in pdf_matches.text
        denied_pdf = cls.client.post(pdf_route, headers=cls._auth_setup('pkgscolo'),
                                      json={'filenames': filenames})
        assert denied_pdf.status_code == 403
        assert db_hashes() == before
        with closing(sqlite3.connect(team_owner_db)) as conn, conn:
            conn.execute("UPDATE workflow_sources SET active=0 WHERE id='source-a'")
        changed = cls.client.post(route, headers=cls._auth_setup('pkgld'),
                                  json={'page_size': 1, 'cursor': body['next_cursor']})
        assert changed.status_code == 409
        with closing(sqlite3.connect(team_owner_db)) as conn, conn:
            conn.execute("UPDATE workflow_sources SET active=1 WHERE id='source-a'")
        policy = workflow.settings(team_owner_db)['stages']
        for stage in policy.values():
            stage['mode'] = 'paused'
        import json
        with closing(sqlite3.connect(team_owner_db)) as conn, conn:
            conn.execute('UPDATE workflow_state SET stages_json=? WHERE singleton=1', (json.dumps(policy),))
        owner_worklist = cls.client.post(f'/api/tasks/{task}/fulltext-worklist/query',
                                         headers=cls._auth_setup('pkglowner'), json={})
        assert owner_worklist.status_code == 200, owner_worklist.text
        assert owner_worklist.json()['items']
        assert all(item['can_edit_retrieval'] and not item['can_screen']
                   for item in owner_worklist.json()['items'])
        before = db_hashes()
        with pytest.raises(HTTPException) as unknown:
            with authorized_queue_projection(runtime, task, user, 'screen', 'nonexistent'):
                pass
        assert unknown.value.status_code == 400
        with pytest.raises(HTTPException) as failure:
            with authorized_queue_projection(runtime, task, cls.users['pkgscolo'], 'screen'):
                pass
        assert failure.value.status_code == 403
        assert db_hashes() == before
        if os.environ.get('REVIEWFLOW_TEST_TEAM_SCALE') == '1':
            for stage in policy.values():
                stage['mode'] = 'all'
            with closing(sqlite3.connect(team_owner_db)) as conn, conn:
                conn.execute('UPDATE workflow_state SET stages_json=? WHERE singleton=1', (json.dumps(policy),))
            for start, end in ((0, 2000), (2000, 10000)):
                with closing(sqlite3.connect(team_owner_db)) as conn, conn:
                    conn.executemany(
                        'INSERT INTO articles(zotero_key,title,abstract,authors,year,import_order) VALUES(?,?,?,?,?,?)',
                        ((f'TEAM-SYN-{i:05d}', f'团队 language {i}', '团队 research ' * 200,
                          'Chen; Li', 2020 + i % 2, i + 10) for i in range(start, end)))
                snapshot = db_hashes()
                started = perf_counter()
                page = filter_work_queue(runtime, task, user, 'screen', positive=['团队'], page_size=60)
                elapsed = perf_counter() - started
                assert page['total_scope'] == end + 2 and page['total_matched'] == end
                assert len(page['items']) == 60 and db_hashes() == snapshot
                print(f'SCALE team records={end} seconds={elapsed:.3f} page=60 batch=400')
        solo_db = cls.user_db[solo]['pkgscolo']
        with closing(sqlite3.connect(solo_db)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS review_report_retrieval(report_id TEXT PRIMARY KEY, status TEXT NOT NULL)')
        for start, end in ((0, 2000), (2000, 10000)):
            with closing(sqlite3.connect(solo_db)) as conn, conn:
                conn.executemany(
                    'INSERT INTO articles(zotero_key,title,abstract,authors,year,import_order) VALUES(?,?,?,?,?,?)',
                    ((f'SYN-{i:05d}', f'混合 language {i}', '研究 research ' * 200,
                      'Chen; Li', 2020 + i % 2, i + 1) for i in range(start, end)))
                conn.executemany('INSERT INTO review_report_retrieval(report_id,status) VALUES(?,?)',
                                 ((f'SYN-{i:05d}', 'not_retrieved') for i in range(start, end)))
            before_solo = hashlib.sha256(solo_db.read_bytes()).hexdigest()
            started = perf_counter()
            page = filter_work_queue(runtime, solo, solo_user, 'screen',
                                     positive=['研究'], page_size=60)
            elapsed = perf_counter() - started
            assert page['total_scope'] == end + 1
            assert page['total_matched'] == end and len(page['items']) == 60
            assert hashlib.sha256(solo_db.read_bytes()).hexdigest() == before_solo
            print(f'SCALE solo records={end} seconds={elapsed:.3f} page=60 batch=400 matched={page["total_matched"]}')
            started = perf_counter()
            fulltext_page = filter_work_queue(runtime, solo, solo_user, 'fulltext', page_size=60, worklist=True)
            elapsed = perf_counter() - started
            assert fulltext_page['total_scope'] == end + 1
            assert fulltext_page['fulltext_summary']['retrieval']['not_retrieved'] == end
            assert len(fulltext_page['items']) == 60
            assert hashlib.sha256(solo_db.read_bytes()).hexdigest() == before_solo
            print(f'SCALE fulltext records={end} seconds={elapsed:.3f} page=60 batch=400')
    finally:
        cls.doClassCleanups()
