"""The flow figure options of a task, in a real browser.

Starts one isolated instance (desktop mode, ``build.launcher.build_app``, the
same entry as the product), lets ``prisma_figure_options_browser.cjs`` prepare
two synthetic tasks with a frozen snapshot each through the API and drive the
real page, then stops the instance and removes its data directory. Without a
configured playwright runtime the test is skipped; it never reports a pass it
did not observe.

    REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright
    PLAYWRIGHT_BROWSERS_PATH=<ms-playwright>

After the browser run the PNG, PDF and Word files that the Chinese and the
English interface downloaded are compared with files made directly by the
server's own functions from the figure the server sent: PNG and PDF with
``manuscript_builder.svg_to_png`` and ``figure_exports._svg_to_pdf``, the
picture inside the Word file with ``manuscript_builder.svg_to_png`` on the
figure of the manuscript preview. So the files the browser hands over are the
ones the server made (drawn with the shipped fonts), not a picture the browser
drew itself. The PDFs are compared by what they show (a PDF carries its own
time and id) and the PNGs as pictures with a small tolerance, because the
Windows converter does not repeat a conversion to the pixel.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CJS = REPO / "build" / "tests" / "prisma_figure_options_browser.cjs"
PORT = 19443
READY_TIMEOUT = 90.0
EXPECTED_CHECKS = 19
# (interface, stem of the downloaded SVG, PNG and PDF of one figure)
FIGURE_DOWNLOADS = (("zh-CN", "extended-en"), ("en", "en-ui-compact-en"))
# (interface, stem of the Word file, the figure of its preview and the picture
# inside it)
WORD_DOWNLOADS = (("zh-CN", "manuscript-extended-zh"), ("en", "en-ui-manuscript-extended-zh"))


def _figure_without_metadata(path: Path) -> str:
    """The figure as the server made the PNG and the PDF of: the metadata
    element is added to the SVG download only."""
    text = path.read_bytes().decode("utf-8")
    figure = re.sub(r'\n<metadata id="reviewflow-figure">.*?</metadata>', "", text, count=1, flags=re.S)
    if "<metadata" in figure:
        raise AssertionError(f"{path.name} has its metadata somewhere else")
    return figure


def assert_same_picture(test, made: bytes, downloaded: bytes, what: str) -> None:
    """Two PNG files show the same picture.

    The Windows converter does not repeat a conversion to the pixel: the edges
    of the glyphs move by a few levels from one run to the next (measured: at
    most 23 of 255 levels on far below one percent of the pixels). So the two
    pictures must be of one size, no pixel may differ by more than 48 levels
    and fewer than half a percent of the pixels may differ at all. Another
    font or a missing line differs by far more than that.
    """
    from PIL import Image, ImageChops
    first = Image.open(io.BytesIO(made)).convert("L")
    second = Image.open(io.BytesIO(downloaded)).convert("L")
    test.assertEqual(first.size, second.size, f"{what}: the two pictures are not of one size")
    values = ImageChops.difference(first, second).tobytes()
    test.assertLessEqual(max(values), 48, f"{what}: pixels differ by more than the converter's jitter")
    test.assertLess(sum(1 for value in values if value), len(values) * 0.005, f"{what}: too many pixels differ")


def _pdf(data: bytes) -> list:
    """A PDF as what it shows on its pages: the page contents, its text and the
    font programs embedded in it (a PDF also carries its own time and id)."""
    from pypdf import PdfReader
    pages = []
    for page in PdfReader(io.BytesIO(data)).pages:
        fonts = []
        for reference in page["/Resources"]["/Font"].values():
            font = reference.get_object()
            descriptor = font.get("/FontDescriptor")
            if descriptor is None and "/DescendantFonts" in font:
                descriptor = font["/DescendantFonts"][0].get_object().get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor is not None else {}
            programs = [descriptor[key].get_object().get_data()
                        for key in ("/FontFile", "/FontFile2", "/FontFile3") if key in descriptor]
            fonts.append((str(font.get("/BaseFont")), programs))
        pages.append((page.get_contents().get_data(), page.extract_text(), sorted(fonts)))
    return pages


def _free_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"no free port in {start}-{start + 19}")


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _spawn(port: int, data_dir: Path) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("REVIEWFLOW_MODE", None)
    launch = (
        "import sys; sys.path.insert(0, %r)\n"
        "import uvicorn\n"
        "from build.launcher import build_app\n"
        "uvicorn.run(build_app(), host='127.0.0.1', port=%d, log_level='warning')\n"
    ) % (str(REPO), port)
    return subprocess.Popen([sys.executable, "-c", launch], cwd=str(REPO), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    if proc.stderr:
        proc.stderr.close()


class PrismaFigureOptionsBrowserTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_the_figure_options_of_the_page_preview_downloads_and_manuscript(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not available")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_figs_data_"))
        artifacts = Path(tempfile.mkdtemp(prefix="rf_figs_files_"))
        port = _free_port(PORT)
        server = _spawn(port, data_dir)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if server.poll() is not None:
                    err = server.stderr.read().decode("utf-8", "replace")[-2500:] if server.stderr else ""
                    self.fail(f"the isolated instance left early (port {port}):\n{err}")
                if time.monotonic() > deadline:
                    self.fail(f"the isolated instance was not ready within {READY_TIMEOUT}s (port {port})")
                time.sleep(0.3)
            env = {**os.environ, "REVIEWFLOW_FIGURE_URL": f"http://127.0.0.1:{port}",
                   "REVIEWFLOW_FIGURE_FILES": str(artifacts)}
            result = subprocess.run([node, str(CJS)], cwd=str(REPO), env=env, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=900)
            output = (result.stdout or "") + (result.stderr or "")
            self.assertEqual(result.returncode, 0, "the browser run failed:\n" + output[-8000:])
            self.assertIn(f'"checks":{EXPECTED_CHECKS}', output,
                          f"all {EXPECTED_CHECKS} browser checks must run:\n" + output[-4000:])
            self.assertIn('"errors":0', output, "no browser check may fail:\n" + output[-4000:])
            keep = os.environ.get("REVIEWFLOW_FIGURE_KEEP")
            if keep:
                # Screenshots and downloads are evidence too: keep a copy.
                shutil.copytree(artifacts, keep, dirs_exist_ok=True)
            self.downloads_are_the_servers_own_files(artifacts)
        finally:
            _stop(server)
            shutil.rmtree(data_dir, ignore_errors=True)
            shutil.rmtree(artifacts, ignore_errors=True)

    def downloads_are_the_servers_own_files(self, artifacts: Path) -> None:
        """The downloaded files are what the server's functions make directly."""
        from coscreen import manuscript_builder
        from custom_backend import figure_exports

        for interface, stem in FIGURE_DOWNLOADS:
            with self.subTest(interface=interface, files="SVG, PNG, PDF"):
                figure = _figure_without_metadata(artifacts / f"{stem}.svg")
                self.assertGreater(len(figure), 1000)
                assert_same_picture(self, manuscript_builder.svg_to_png(figure),
                                    (artifacts / f"{stem}.png").read_bytes(), f"{interface}: PNG against its SVG")
                self.assertEqual(_pdf(figure_exports._svg_to_pdf(figure)),
                                 _pdf((artifacts / f"{stem}.pdf").read_bytes()), f"{interface}: PDF against its SVG")
        for interface, stem in WORD_DOWNLOADS:
            with self.subTest(interface=interface, files="Word"):
                figure = (artifacts / f"{stem}.svg").read_text(encoding="utf-8")
                assert_same_picture(self, manuscript_builder.svg_to_png(figure),
                                    (artifacts / f"{stem}.figure.png").read_bytes(),
                                    f"{interface}: the picture of the Word file against the figure of the preview")


if __name__ == "__main__":
    unittest.main(verbosity=2)
