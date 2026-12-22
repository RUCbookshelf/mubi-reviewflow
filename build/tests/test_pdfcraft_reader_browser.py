"""Real full-text and coding desks with an isolated server and local Chromium.

Set REVIEWFLOW_PLAYWRIGHT and PLAYWRIGHT_BROWSERS_PATH as for the other browser
gates. REVIEWFLOW_PDFCRAFT_KEEP optionally preserves the browser evidence.
Run with -k read_cite or -k selected_highlight to isolate one of the two tests.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import _gate_instance  # noqa: E402


def write_report(path: Path, title: str) -> None:
    """One known line per page, including identical passages on pages 3 and 9."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    for number in range(1, 11):
        text = f"{title} page {number}"
        if number in (3, 9):
            text = "80 participants enrolled"
        elif number == 4:
            text = "y = a + b"
        elif number == 7:
            text = "73 participants completed followup"
        page = writer.add_blank_page(width=612, height=792)
        if number == 5:
            page.rotate(90)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 18 Tf 72 650 Td ({text}) Tj ET\n".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as file:
        writer.write(file)


class PdfCraftReaderBrowserTests(unittest.TestCase):
    def test_read_cite_reopen_and_recover(self):
        self._run_browser("reader", 4)

    def test_selected_highlight_and_comment(self):
        self._run_browser("highlights", 2)

    def test_compact_arabic_tools(self):
        self._run_browser("compact", 1)

    def test_document_failure_and_engine_recovery(self):
        self._run_browser("faults", 5)

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def _run_browser(self, scenario: str, expected: int):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available")
        keep = os.environ.get("REVIEWFLOW_PDFCRAFT_KEEP")
        if keep and scenario != "reader":
            keep = str(Path(keep) / scenario)
        with tempfile.TemporaryDirectory(prefix="rf_reader_") as scratch:
            root = Path(scratch)
            data = root / "server"
            data.mkdir()
            for title in ("Amber", "Indigo"):
                write_report(root / f"{title}.pdf", title)
            if scenario == "faults":
                from pypdf import PdfWriter

                protected = PdfWriter()
                protected.add_blank_page(width=400, height=500)
                protected.encrypt("synthetic")
                with (root / "protected.pdf").open("wb") as stream:
                    protected.write(stream)
            sock, port = _gate_instance.claim_port(19824)
            with sock:
                switches = ({"REVIEWFLOW_FAST_PATHS": "", "REVIEWFLOW_PDFCRAFT": ""}
                            if scenario == "faults" else
                            {"REVIEWFLOW_FAST_PATHS": "on", "REVIEWFLOW_PDFCRAFT": "on"})
                server = _gate_instance.spawn(REPO, sock, data, switches)
                try:
                    _gate_instance.wait_healthy(server, port, 90)
                    env = {**os.environ,
                           "REVIEWFLOW_ARBWS_URL": f"http://127.0.0.1:{port}",
                           "REVIEWFLOW_ARBWS_ARTIFACTS": keep or str(root / "artifacts"),
                           "REVIEWFLOW_PDFCRAFT_FIXTURES": str(root)}
                    result = subprocess.run([node, str(Path(__file__).with_suffix(".cjs")), scenario],
                                            cwd=REPO, env=env, capture_output=True, timeout=180,
                                            text=True, encoding="utf-8", errors="replace")
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 0, output[-8000:])
                    self.assertIn(f'"checks":{expected}', result.stdout, output[-4000:])
                finally:
                    if server.poll() is None:
                        server.terminate()
                        try:
                            server.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            server.kill()
                            server.wait(timeout=10)
                    _gate_instance.collect_stderr(data, keep)


if __name__ == "__main__":
    unittest.main(verbosity=2)
