"""The recycle operation must either move the complete task or leave it intact."""
import errno
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from coscreen import tasks
from custom_backend import auth, main


@pytest.fixture
def task(tmp_path, monkeypatch):
    monkeypatch.setenv('COBOOKSHELF_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('REVIEWFLOW_MODE', 'server')
    monkeypatch.setattr(main, 'DATA_DIR', tmp_path)
    user = auth.create_user('atomic-trash-owner', 'Audit-Task-Owner-2026')
    token = auth.create_access_token(user['id'], user['username'])
    with TestClient(main.app, headers={'Authorization': 'Bearer ' + token},
                    raise_server_exceptions=False) as client:
        response = client.post('/api/tasks', json={'name': 'Atomic trash task'})
        assert response.status_code == 201, response.text
        task_id = response.json()['task_id']
        path = tmp_path / 'tasks' / task_id
        (path / 'marker.txt').write_bytes(b'kept task content')
        yield client, task_id, path, tmp_path


def content(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob('*')
            if p.is_file() and not p.name.endswith(('.lock', '.db-wal', '.db-shm'))}


@pytest.mark.parametrize(('failure', 'key'), [
    (errno.EXDEV, 'tasks.trash_cross_volume'),
    (errno.EACCES, 'tasks.trash_move_failed'),
])
def test_failed_atomic_move_keeps_task_intact_and_reports_safely(task, monkeypatch, failure, key):
    client, task_id, path, root = task
    before = content(path)
    original = tasks.os.rename

    def fail_task_rename(src, dst):
        if Path(src) == path:
            raise OSError(failure, 'synthetic failure with private path', str(path))
        return original(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(tasks.os, 'rename', fail_task_rename)
        response = client.delete(f'/api/tasks/{task_id}')
    assert response.status_code == 409, response.text
    assert response.json()['detail']['message_key'] == key
    assert str(root) not in response.text and 'private path' not in response.text
    assert content(path) == before
    assert not list((root / '.trash').iterdir())
    retry = client.delete(f'/api/tasks/{task_id}')
    assert retry.status_code == 200, retry.text
    destination = root / '.trash' / retry.json()['trash']
    assert content(destination) == before
    assert tasks._trash_entry_time(destination) is not None


def test_recycled_task_can_be_restored_while_the_deleting_backend_is_live(task):
    client, task_id, path, root = task
    before = content(path)
    deleted = client.delete(f'/api/tasks/{task_id}')
    assert deleted.status_code == 200, deleted.text
    recycled = root / '.trash' / deleted.json()['trash']
    assert content(recycled) == before
    assert not (recycled / f'{task_id}{tasks.LOCK_SUFFIX}').exists()

    recycled.rename(path)
    assert content(path) == before
    updated = client.put(f'/api/tasks/{task_id}', json={'description': 'Restored task'})
    assert updated.status_code == 200, updated.text
    assert updated.json()['description'] == 'Restored task'
    assert not (path / f'{task_id}{tasks.LOCK_SUFFIX}').exists()


def test_existing_destination_is_never_nested_or_overwritten(task, monkeypatch):
    client, task_id, path, root = task
    before = content(path)
    monkeypatch.setattr(tasks, '_now_iso', lambda: '2026-11-25T11:00:00')
    occupied = root / '.trash' / f'2026-11-25T110000_{task_id}'
    occupied.mkdir(parents=True)
    (occupied / 'prior.txt').write_bytes(b'previous content')
    response = client.delete(f'/api/tasks/{task_id}')
    assert response.status_code == 409, response.text
    assert response.json()['detail']['message_key'] == 'tasks.trash_move_failed'
    assert content(path) == before
    assert content(occupied) == {'prior.txt': b'previous content'}


@pytest.mark.skipif(os.name != 'nt', reason='native Windows directory rename')
@pytest.mark.parametrize('winerror', [5, 32, 33])
def test_recycle_retries_only_the_same_atomic_rename(task, monkeypatch, winerror):
    client, task_id, path, root = task
    before = content(path)
    original = os.rename
    calls = []

    def transient(src, dst):
        if Path(src) == path:
            calls.append((src, dst))
            if len(calls) < 4:
                raise PermissionError(errno.EACCES, 'brief reader', str(src), winerror)
        return original(src, dst)

    monkeypatch.setattr(tasks.os, 'rename', transient)
    response = client.delete(f'/api/tasks/{task_id}')
    assert response.status_code == 200, response.text
    destination = root / '.trash' / response.json()['trash']
    assert calls == [(path, destination)] * 4
    assert not path.exists() and content(destination) == before
    assert not (destination / f'{task_id}{tasks.LOCK_SUFFIX}').exists()


@pytest.mark.skipif(os.name != 'nt', reason='native Windows directory rename')
@pytest.mark.parametrize('conflict', ['source', 'late_source', 'destination', 'persistent', 'other_error'])
def test_recycle_stops_on_conflict_or_persistent_lock(task, monkeypatch, conflict):
    client, task_id, path, root = task
    before = content(path)
    original = os.rename
    targets = []
    saved = root / 'original'
    exists = os.path.lexists

    def replace_source():
        original(path, saved)
        path.mkdir()
        (path / 'replacement.txt').write_bytes(b'different task')

    def check_destination(dst):
        if conflict == 'late_source' and targets and Path(dst) == targets[0] and not saved.exists():
            replace_source()
        return exists(dst)

    def contended(src, dst):
        if Path(src) != path:
            return original(src, dst)
        targets.append(Path(dst))
        if conflict == 'persistent' or len(targets) == 1:
            if conflict == 'source':
                replace_source()
            elif conflict == 'destination':
                Path(dst).mkdir()
                (Path(dst) / 'prior.txt').write_bytes(b'prior task')
            code = 87 if conflict == 'other_error' else 32
            raise PermissionError(errno.EACCES, 'occupied', str(src), code)
        return original(src, dst)

    monkeypatch.setattr(tasks.os.path, 'lexists', check_destination)
    monkeypatch.setattr(tasks.os, 'rename', contended)
    response = client.delete(f'/api/tasks/{task_id}')
    assert response.status_code == 409, response.text
    assert response.json()['detail']['error_code'] == 'trash_move_failed'
    assert str(root) not in response.text
    assert len(targets) == (4 if conflict == 'persistent' else 1)
    if conflict in ('source', 'late_source'):
        assert content(saved) == before
        assert content(path) == {'replacement.txt': b'different task'}
    else:
        assert content(path) == before
    if conflict == 'destination':
        assert content(targets[0]) == {'prior.txt': b'prior task'}
    else:
        assert not list((root / '.trash').iterdir())


@pytest.mark.skipif(os.name != 'nt', reason='native Windows open-file semantics')
def test_native_windows_open_task_file_never_causes_partial_delete(task):
    client, task_id, path, root = task
    before = content(path)
    with (path / 'task.json').open('r', encoding='utf-8') as held:
        assert json.load(held)['task_id'] == task_id
        response = client.delete(f'/api/tasks/{task_id}')
        assert response.status_code == 409, response.text
        assert response.json()['detail']['message_key'] == 'tasks.trash_move_failed'
        assert content(path) == before
        assert not list((root / '.trash').iterdir())
    retry = client.delete(f'/api/tasks/{task_id}')
    assert retry.status_code == 200, retry.text
    assert content(root / '.trash' / retry.json()['trash']) == before
