"""A test server must not block on an error pipe while a browser waits for its answer."""
from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import _gate_instance  # noqa: E402


# One reviewed short-lived Popen call per function. Most drain their own pipes.
# The study-link helper returns its child to two tests that drain each instance.
DRAINED = {
    ("test_2_1_6_team_vote_ledger.py", "test_02_double_process_install_same_id"): (),
    ("test_irl_study_links.py", "_run_child"): (
        "test_backup_is_taken_while_holding_write_lock", "test_two_processes_first_save_upgrades_once"),
    ("test_irl3_capabilities_contract.py", "test_two_processes_same_stamp_both_succeed"): (),
    ("test_irl3_capabilities_contract.py", "test_concurrent_first_upgrade_by_two_processes"): (),
    ("test_r7_frontsec_fixes.py", "_run_node"): (),
    ("test_r8_fl3_backend.py", "test_both_workers_return_the_persisted_key"): (),
    ("test_r9_l1_history_sources.py", "test_two_processes_upgrade_once_without_errors"): (),
}


def unread_pipes(name: str, source: str) -> list[str]:
    if "PIPE" not in source:
        return []
    tree = ast.parse(source, filename=name)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def enclosing(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return ""

    readers = {enclosing(node) for node in ast.walk(tree) if isinstance(node, ast.Call)
               and isinstance(node.func, ast.Attribute) and node.func.attr == "communicate"}
    allowed = set(DRAINED)
    issues = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and node.attr == "PIPE"
                or isinstance(node, ast.Name) and node.id == "PIPE"):
            continue
        keyword = parents[node]
        if isinstance(keyword, ast.keyword):
            if keyword.arg in {"stdin", "stdout"}:
                continue
            call = parents[keyword]
            if isinstance(call, ast.Call) and keyword.arg == "stderr":
                target = ast.unparse(call.func)
                if target == "subprocess.run":  # run() calls communicate itself
                    continue
                function = enclosing(call)
                key = (name, function)
                if target == "subprocess.Popen" and key in allowed:
                    allowed.remove(key)
                    if all(reader in readers for reader in DRAINED[key] or (function,)):
                        continue
        # Includes a PIPE default on a helper, and variables forwarded as stderr.
        issues.append(f"{name}:{node.lineno} {enclosing(node)}")
    return issues


class ProcessOutputTests(unittest.TestCase):
    def test_no_unread_error_pipes(self):
        found = []
        for path in sorted(TESTS.rglob("*.py")):
            found.extend(unread_pipes(path.relative_to(TESTS).as_posix(), path.read_text(encoding="utf-8-sig")))
        self.assertEqual(found, [], "send long-lived process stderr to a file")

    def test_a_reader_elsewhere_does_not_excuse_a_new_pipe(self):
        text = ("def test_old():\n    proc.communicate()\n"
                "def serve():\n    return subprocess.Popen(args, stderr = subprocess.PIPE)\n"
                "def spawn(stderr = subprocess.PIPE):\n    pass\n")
        self.assertCountEqual(unread_pipes("example.py", text), ["example.py:4 serve", "example.py:5 spawn"])

    def test_a_large_error_stream_does_not_block_and_the_failure_keeps_its_tail(self):
        with tempfile.TemporaryDirectory() as scratch, tempfile.TemporaryDirectory() as evidence:
            folder = Path(scratch)
            with patch.dict(os.environ, {"REVIEWFLOW_GATE_LOG_DIR": evidence}):
                with self.assertRaisesRegex(AssertionError, "browser failed") as caught:
                    try:
                        for marker in ("first", "last"):
                            command = [sys.executable, "-B", "-X", "utf8", "-c",
                                       "import sys; sys.stderr.write(sys.argv[1] * 65536 + ' end ' + sys.argv[1])",
                                       marker]
                            proc = _gate_instance.start_logged(folder, command, stdout=subprocess.DEVNULL)
                            try:
                                self.assertIsNone(proc.stderr)
                                self.assertEqual(proc.wait(timeout=10), 0)
                            finally:
                                if proc.poll() is None:
                                    proc.kill()
                                    proc.wait(timeout=5)
                        raise AssertionError("browser failed")
                    finally:
                        _gate_instance.collect_stderr(folder)
                notes = "\n".join(caught.exception.__notes__)
                self.assertIn("end last", notes)
                self.assertNotIn("end first", notes)
                self.assertLess(len(notes), 6200)
                saved = (Path(evidence) / "server-stderr.log").read_bytes()
                self.assertEqual(saved, (folder / "server-stderr.log").read_bytes())
                self.assertIn(b"end first", saved)
                self.assertTrue(saved.endswith(b"end last"))

    def test_silent_second_instance_does_not_erase_the_first_log(self):
        with tempfile.TemporaryDirectory() as scratch, tempfile.TemporaryDirectory() as evidence:
            folder = Path(scratch)
            with patch.dict(os.environ, {"REVIEWFLOW_GATE_LOG_DIR": evidence}):
                for message in (b"first server\n", b"", b"next server\n"):
                    (folder / "server-stderr.log").write_bytes(message)
                    _gate_instance.collect_stderr(folder)
                self.assertEqual((Path(evidence) / "server-stderr.log").read_bytes(), b"first server\nnext server\n")
