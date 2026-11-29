"""Product audit regressions; every credential store is a temporary directory."""
from __future__ import annotations

import os
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from custom_backend import auth


class CorruptSecretRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_audit_secret_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for active_patch in (
            patch.object(auth, "data_dir", return_value=self.root),
            patch.dict(os.environ, {"COBOOKSHELF_JWT_SECRET": ""}),
            patch.object(auth, "_EMERGENCY_SECRET", None),
            patch.object(auth, "_EMERGENCY_WRITE_LOGGED", False),
        ):
            active_patch.start()
            self.addCleanup(active_patch.stop)
        self.secret_path = self.root / ".jwt_secret"
        self.secret_path.write_bytes(b"\xff\xfe\x80corrupt-secret")

    def test_invalid_utf8_secret_recovers_login_and_authenticated_request(self):
        from fastapi.testclient import TestClient
        from custom_backend.main import app

        auth.create_user("audit-secret-user", "Audit-Secret-Pass-2026")
        with TestClient(app, raise_server_exceptions=False) as client:
            login = client.post("/api/auth/login", json={
                "username": "audit-secret-user", "password": "Audit-Secret-Pass-2026"})
            self.assertEqual(login.status_code, 200, login.text)
            response = client.get("/api/auth/me", headers={
                "Authorization": "Bearer " + login.json()["token"]})
            self.assertEqual(response.status_code, 200, response.text)
        persisted = self.secret_path.read_text(encoding="utf-8")
        self.assertTrue(auth._secret_shape_ok(persisted))
        self.assertEqual(auth._secret(), persisted)

    def test_invalid_utf8_unwritable_secret_keeps_stable_emergency_key(self):
        with patch.object(auth, "_atomic_write_secret", return_value=False):
            first = auth.create_access_token(1, "audit-user")
            second = auth.create_access_token(1, "audit-user")
            self.assertIsNotNone(auth.decode_access_token(first))
            self.assertIsNotNone(auth.decode_access_token(second))
        self.assertEqual(self.secret_path.read_bytes(), b"\xff\xfe\x80corrupt-secret")

    def test_concurrent_reader_ignores_invalid_utf8_until_valid_secret_arrives(self):
        healthy = "a" * 64
        original_read = Path.read_text
        reads = []

        def racing_read(path, *args, **kwargs):
            reads.append(path)
            if len(reads) == 2:
                self.secret_path.write_text(healthy, encoding="utf-8")
            return original_read(path, *args, **kwargs)

        with (
            patch.object(Path, "read_text", racing_read),
            patch.object(auth.time, "monotonic", side_effect=[0.0, 0.0, 0.0]),
            patch.object(auth.time, "sleep"),
        ):
            self.assertEqual(auth._await_concurrent_creator(self.secret_path), healthy)
        self.assertEqual(len(reads), 2)


class TeamHistoryReadServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_audit_history_")
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "collaboration.db"
        self.ctx = SimpleNamespace(task_kind="team", info=SimpleNamespace(task_id="audit-task"),
                                   collaboration_db=self.store)

    def test_import_does_not_load_route_modules(self):
        code = (
            "import sys; import custom_backend.team_history_read; "
            "assert 'custom_backend.review_workflow_api' not in sys.modules; "
            "assert 'custom_backend.workspace_undo_api' not in sys.modules; "
            "assert 'custom_backend.main' not in sys.modules"
        )
        subprocess.run([sys.executable, "-c", code], check=True,
                       cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True)

    def test_solo_and_coding_only_do_not_create_store(self):
        from custom_backend.team_history_read import adjudicated_history_by_stage

        self.assertEqual(adjudicated_history_by_stage(self.ctx, ("coding",)), {})
        self.ctx.task_kind = "solo"
        self.assertEqual(adjudicated_history_by_stage(self.ctx, ("screen", "fulltext")), {})
        self.assertFalse(self.store.exists())

    def test_empty_store_read_does_not_migrate(self):
        from custom_backend.team_history_read import adjudicated_history_by_stage

        with closing(sqlite3.connect(self.store)) as conn:
            conn.execute("CREATE TABLE audit_marker (value TEXT)")
        before = self.store.read_bytes()
        self.assertEqual(adjudicated_history_by_stage(self.ctx, ("screen", "fulltext")),
                         {"screen": frozenset(), "fulltext": frozenset()})
        self.assertEqual(self.store.read_bytes(), before)

    def test_corrupt_or_missing_store_is_typed_unavailable_without_creation(self):
        from fastapi import HTTPException
        from custom_backend.team_history_read import adjudicated_history_by_stage

        for exists in (False, True):
            if exists:
                self.store.write_bytes(b"corrupt sqlite bytes")
            with self.assertRaises(HTTPException) as caught:
                adjudicated_history_by_stage(self.ctx, ("screen",))
            self.assertEqual(caught.exception.status_code, 503)
            self.assertEqual(caught.exception.detail["message_key"], "team.flow.unavailable")
            self.assertEqual(self.store.exists(), exists)

    def test_task_and_stage_exact_adjudication_locks_are_preserved(self):
        from coscreen.screening_arbitration import prepare_arbitration_attestation_storage
        from custom_backend.team_history_read import adjudicated_history_by_stage

        prepare_arbitration_attestation_storage(self.store)
        with closing(sqlite3.connect(self.store)) as conn, conn:
            for task_id, stage, key in (("audit-task", "stage1", "K1"),
                                        ("audit-task", "stage2", "K2"),
                                        ("other-task", "stage1", "OTHER")):
                record_digest = hashlib.sha256(f"{task_id}:{stage}:{key}".encode()).hexdigest()
                record_id = conn.execute(
                    "INSERT INTO screening_arbitrations "
                    "(stage,merge_sha256,result_sha256,supersedes_id,arbitrator_id,records_json,created_at) "
                    "VALUES (?,?,?,NULL,?,?,?)",
                    (stage, "a" * 64, record_digest, "owner", json.dumps([
                        {"zotero_key": key, "arbitration_status": "adjudicated", "final_decision": "include"}]),
                     "2026-11-21T00:00:00Z")).lastrowid
                conn.execute(
                    "INSERT INTO screening_arbitration_attestations "
                    "(record_id,task_id,round_id,stage,arbitrator_user_id,arbitrator_role,"
                    "required_names_json,input_proof_json,resolutions_digest,attest_sha256,attested_at) "
                    "VALUES (?,?,NULL,?,?,?,?,?,?,?,?)",
                    (record_id, task_id, stage, 1, "owner", json.dumps(["reviewer"]),
                     json.dumps({key: {"reviewer": {"library_id": "a" * 32, "revision": 1}}}),
                     "c" * 64, record_digest,
                     "2026-11-21T00:00:00Z"))
        before = self.store.read_bytes()
        self.assertEqual(adjudicated_history_by_stage(self.ctx, iter(("screen", "fulltext", "coding"))),
                         {"screen": frozenset({"K1"}), "fulltext": frozenset({"K2"})})
        self.assertEqual(self.store.read_bytes(), before)

    def test_legacy_import_path_is_same_service(self):
        from custom_backend import review_workflow_api, workspace_undo_api, team_history_read

        self.assertIs(review_workflow_api.adjudicated_history_by_stage,
                      team_history_read.adjudicated_history_by_stage)
        self.assertIs(workspace_undo_api.adjudicated_history_by_stage,
                      team_history_read.adjudicated_history_by_stage)


class AuthStoreFailureCleanupTests(unittest.TestCase):
    def test_failed_users_store_initialization_closes_connection_and_releases_file(self):
        with tempfile.TemporaryDirectory(prefix="rf_audit_users_db_") as tmp:
            root = Path(tmp)
            db = root / "users.db"
            db.write_bytes(b"not a SQLite database")
            connect = sqlite3.connect
            opened = []

            def tracked_connect(*args, **kwargs):
                conn = connect(*args, **kwargs)
                opened.append(conn)
                return conn

            try:
                with patch.object(auth, "data_dir", return_value=root), \
                        patch.object(sqlite3, "connect", tracked_connect):
                    with self.assertRaises(sqlite3.DatabaseError):
                        auth._connect()
                self.assertEqual(len(opened), 1)
                with self.assertRaises(sqlite3.ProgrammingError):
                    _ = opened[0].in_transaction
                # Windows rejects this with WinError 32 if SQLite is still open.
                db.unlink()
                self.assertFalse(db.exists())
            finally:
                for conn in opened:
                    conn.close()
