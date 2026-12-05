"""Browser nail for the 390px full-text toolbar geometry (position chip,
long clamped title, filter panel and the list/filters buttons must not
overlap). Runs the node --test suite that renders the real toolbar markup
with the real app stylesheets; skipped honestly when playwright is not
configured."""
import os
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _node_exe():
    exe = os.environ.get("R2UI_NODE") or "node"
    return exe


class FulltextToolbarNailTests(unittest.TestCase):
    """真浏览器钉子（未配置 playwright 时如实 skip，不冒充通过）。"""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_fulltext_toolbar_elements_do_not_overlap(self):
        exe = _node_exe()
        if exe is None:
            self.skipTest("node 不可用")
        proc = subprocess_run_nail(exe)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        self.assertIn("# pass 1", proc.stdout, proc.stdout[-3000:])
        self.assertIn("# fail 0", proc.stdout, proc.stdout[-3000:])


def subprocess_run_nail(exe):
    import subprocess
    return subprocess.run(
        [exe, "--test", str(REPO / "build" / "tests" / "n5_fulltext_status_browser.cjs")],
        cwd=REPO, capture_output=True, text=True, encoding="utf-8", timeout=300,
        env=dict(os.environ))


if __name__ == "__main__":
    unittest.main()
