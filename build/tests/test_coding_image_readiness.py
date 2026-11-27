"""Real file availability and borrowed-connection parity for evidence gates."""
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest import mock

from coscreen import coding, coding_evidence as ce
from test_s2_evidence_connection_reads import _make_store, _open_borrowed, _ProbeConnection


def test_attached_image_readiness_and_borrowed_connections(tmp_path):
    actor = _make_store(tmp_path / 'actor.db')
    owner = _make_store(tmp_path / 'owner.db')
    private = ce.assets_dir(actor)
    private.mkdir(parents=True)
    legacy = actor.parent / 'coding_assets'
    private_image = private / 'source.png'
    legacy_image = legacy / 'old.jpg'
    wrong_ext = private / 'source.txt'
    outsider = tmp_path / 'outside.png'
    for path in (private_image, legacy_image, wrong_ext, outsider):
        path.write_bytes(b'image data')
    with closing(sqlite3.connect(actor)) as conn:
        conn.execute("UPDATE coding_notes SET text='' WHERE id=1")
        conn.execute("INSERT INTO coding_note_images(id,note_id,path,sha256) VALUES(1,1,?,'recorded')", (str(private_image),))
        # The second requested key lacks a value and must never trigger image I/O.
        conn.execute("INSERT INTO coding_note_images(id,note_id,path,sha256) VALUES(2,2,?,'unused')", (str(outsider),))
        conn.commit()

    assert ce.evidence_state(actor, 'K1', owner)['evidence_complete']
    assert ce.complete_keys(actor, owner, ['K1', 'K2']) == {'K1'}
    actor_conn = _open_borrowed(actor, factory=_ProbeConnection)
    owner_conn = _open_borrowed(owner, factory=_ProbeConnection)
    try:
        def assert_case(path, expected):
            actor_conn.execute('UPDATE coding_note_images SET path=? WHERE id=1', (str(path),))
            state = ce.evidence_state(actor, 'K1', owner, 'task', actor_conn=actor_conn, owner_conn=owner_conn)
            assert state['evidence_complete'] is expected
            assert state['evidence']['1']['images'] == [{'id': 1, 'sha256': 'recorded', 'url': '/api/tasks/task/coding/evidence/images/1'}]
            actor_conn.reset_probe()
            with mock.patch.object(ce, '_attached_image_type', wraps=ce._attached_image_type) as check:
                got = ce.complete_keys(actor, owner, ['K1', 'K2'], actor_conn=actor_conn, owner_conn=owner_conn)
            assert got == ({'K1'} if expected else set())
            assert [call.args[0] for call in check.call_args_list] == [str(path)]
            assert sum('FROM json_each' in s for s in actor_conn.statements) == 1
            assert actor_conn.in_transaction and owner_conn.in_transaction
            assert not actor_conn.commit_calls and not actor_conn.close_calls
            progress = coding.coding_progress_on(actor_conn, owner_conn=owner_conn,
                actor_db=actor, owner_db=owner, queue=['K1', 'K2'])
            assert progress['coded'] == int(expected)

        for path, expected in ((private_image, True), (legacy_image, True),
                               (private / 'missing.png', False), (wrong_ext, False), (outsider, False)):
            assert_case(path, expected)
        actor_conn.execute("UPDATE coding_notes SET text='  supported text  ' WHERE id=1")
        with mock.patch.object(ce, '_attached_image_type', side_effect=AssertionError('text should avoid image I/O')):
            assert ce.evidence_state(actor, 'K1', owner, actor_conn=actor_conn, owner_conn=owner_conn)['evidence_complete']
            assert ce.complete_keys(actor, owner, ['K1'], actor_conn=actor_conn, owner_conn=owner_conn) == {'K1'}
        actor_conn.execute("UPDATE coding_notes SET text=? WHERE id=1", ('\u2003',))
        assert not ce.evidence_state(actor, 'K1', owner, actor_conn=actor_conn, owner_conn=owner_conn)['evidence_complete']
    finally:
        actor_conn.rollback()
        actor_conn.close()
        owner_conn.rollback()
        owner_conn.close()
