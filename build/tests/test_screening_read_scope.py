"""Real synthetic team scope regression, with no queue initialization writes."""
import importlib.util
import hashlib
from pathlib import Path

import pytest
from fastapi import HTTPException

from custom_backend.screening_read_service import authorized_queue_projection


def test_team_scope_matches_sealed_domain_and_rejects_outsider():
    path = Path(__file__).with_name('test_216_pkgl_team_queue.py')
    spec = importlib.util.spec_from_file_location('synthetic_team_scope_fixture', path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    cls = fixture.PkgITeamQueueTests
    cls.setUpClass()
    try:
        runtime = cls._runtime_for(cls.rwa)
        task = cls.task_id['team']
        user = cls.users['pkgld']
        task_dir = cls.collab_path[task].parent
        def db_hashes():
            return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in task_dir.glob('*.db')}
        before = db_hashes()
        with authorized_queue_projection(runtime, task, user, 'fulltext') as (_, rows, scope):
            assert scope is not None
            assert fixture.KEY_SEALED in {row['zotero_key'] for row in rows}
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
    finally:
        cls.doClassCleanups()
