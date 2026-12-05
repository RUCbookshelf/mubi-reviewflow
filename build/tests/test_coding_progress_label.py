"""Run the coding progress label regressions in the shared pytest validation gate."""
import os
from pathlib import Path
import shutil
import subprocess


def test_coding_progress_label_sources():
    root = Path(__file__).resolve().parents[2]
    node = os.environ.get("RF_NODE") or shutil.which("node")
    assert node, "Node is required by the frontend validation gate"
    result = subprocess.run(
        [node, "--test", str(root / "build/tests/coding_progress_label.test.cjs")],
        cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    page = (root / "custom_frontend/index.html").read_text(encoding="utf-8")
    assert "applyCodingProgress(" not in page, "the coding progress label must have one painter (refreshProgress)"
