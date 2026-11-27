"""Real synthetic team scope regression, with no queue initialization writes."""
import importlib.util
import hashlib
import sqlite3
from contextlib import closing
from time import perf_counter
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from custom_backend.screening_read_service import authorized_queue_projection, filter_work_queue, screening_write_blocks
from coscreen import review_workflow as workflow


def test_team_scope_matches_sealed_domain_and_rejects_outsider():
    path = Path(__file__).with_name('test_216_pkgl_team_queue.py')
    spec = importlib.util.spec_from_file_location('synthetic_team_scope_fixture', path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    cls = fixture.PkgITeamQueueTests
    from custom_backend import auth
    create_user = auth.create_user
    suffix = uuid4().hex[:6]
    with patch.object(auth, 'create_user', side_effect=lambda name, password: create_user(name + suffix, password)):
        cls.setUpClass()
    try:
        runtime = cls._runtime_for(cls.rwa)
        task = cls.task_id['team']
        user = cls.users['pkgld']
        vote = cls.client.post(f'/api/tasks/{task}/decisions',
            headers=cls._auth_setup('pkgla'), json={'zotero_key': fixture.KEY_OPEN,
            'decision': 'exclude', 'reason': 'private synthetic reason', 'notes': '', 'tags': None})
        assert vote.status_code == 200, vote.text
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
        route = f'/api/tasks/{task}/work-queue/screen/filter'
        response = cls.client.post(route, headers=cls._auth_setup('pkgld'), json={'page_size': 1})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['total_scope'] == 2 and len(body['items']) == 1
        assert body['next_cursor']
        peer_view = cls.client.post(route, headers=cls._auth_setup('pkgld'), json={}).json()
        own_view = cls.client.post(route, headers=cls._auth_setup('pkgla'), json={}).json()
        assert 'private synthetic reason' not in repr(peer_view)
        assert 'private synthetic reason' in repr(own_view['facets']['exclusion_reason'])
        peer_open = next(item for item in peer_view['items'] if item['key'] == fixture.KEY_OPEN)
        own_open = next(item for item in own_view['items'] if item['key'] == fixture.KEY_OPEN)
        assert 'pending' in peer_open['status'] and 'exclude' in own_open['status']
        stale = cls.client.post(route, headers=cls._auth_setup('pkgld'),
                                json={'page_size': 1, 'cursor': body['next_cursor'],
                                      'query': {'positive': ['sealed']}})
        assert stale.status_code == 409
        denied = cls.client.post(route, headers=cls._auth_setup('pkgscolo'), json={})
        assert denied.status_code == 403
        assert db_hashes() == before
        with pytest.raises(HTTPException) as unknown:
            with authorized_queue_projection(runtime, task, user, 'screen', 'nonexistent'):
                pass
        assert unknown.value.status_code == 400
        with pytest.raises(HTTPException) as failure:
            with authorized_queue_projection(runtime, task, cls.users['pkgscolo'], 'screen'):
                pass
        assert failure.value.status_code == 403
        assert db_hashes() == before
        solo_db = cls.user_db[solo]['pkgscolo']
        for start, end in ((0, 2000), (2000, 10000)):
            with closing(sqlite3.connect(solo_db)) as conn, conn:
                conn.executemany(
                    'INSERT INTO articles(zotero_key,title,abstract,authors,year,import_order) VALUES(?,?,?,?,?,?)',
                    ((f'SYN-{i:05d}', f'混合 language {i}', '研究 research ' * 200,
                      'Chen; Li', 2020 + i % 2, i + 1) for i in range(start, end)))
            before_solo = hashlib.sha256(solo_db.read_bytes()).hexdigest()
            started = perf_counter()
            page = filter_work_queue(runtime, solo, solo_user, 'screen',
                                     positive=['研究'], page_size=60)
            elapsed = perf_counter() - started
            assert page['total_scope'] == end + 1
            assert page['total_matched'] == end and len(page['items']) == 60
            assert hashlib.sha256(solo_db.read_bytes()).hexdigest() == before_solo
            print(f'SCALE solo records={end} seconds={elapsed:.3f} page=60 batch=400 matched={page["total_matched"]}')
    finally:
        cls.doClassCleanups()
