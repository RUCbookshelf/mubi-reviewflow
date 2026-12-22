"""Ensure the release gates still catch missing, broken and untranslated reader assets."""

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node.js required")


@pytest.fixture
def page(tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    for name in ("script_manifest.cjs", "validate_team_prisma_static.js",
                 "validate_evidence_locale_static.cjs"):
        shutil.copyfile(ROOT / "build" / name, build / name)
    frontend = tmp_path / "custom_frontend"
    frontend.mkdir()
    for name in ("help_locale", "workflow_controls", "prisma_task_ui", "team_roles",
                 "report_evidence", "workflow_evidence", "evidence_mapper"):
        (frontend / (name + ".js")).write_text("'证据页';\n", encoding="utf8")
    (frontend / "team_prisma_locale.js").write_text(
        "RFLang.register([Array(10).fill('valid')]);\n", encoding="utf8")
    (frontend / "index.html").write_text(
        "".join(f'<script src="./{script.name}"></script>\n' for script in sorted(frontend.glob("*.js")))
        + '<script src="./reader.js"></script>\n'
        "<script>const rows=[['证据页','Evidence']]; const APP_ROWS=[]; const PRISMA_ROWS=[];</script>",
        encoding="utf8")
    return frontend


def run_gate(page, *arguments):
    return subprocess.run([NODE, *arguments], cwd=page.parent, capture_output=True, text=True,
                          encoding="utf8", errors="replace", timeout=40)


def test_module_worker_must_be_reachable_from_a_loaded_module(page):
    manifest = "require('./build/script_manifest.cjs').assertNoUnloadedFrontendFiles(process.cwd())"
    worker = page / "reader_worker.js"
    worker.write_text("export const ready = true;", encoding="utf8")
    source = page / "reader.js"
    launch = ("const worker = new Worker(new URL('./reader_worker.js?v=3',document.baseURI),\n"
              "                          {type:'module',credentials:'omit'});")
    source.write_text(launch, encoding="utf8")
    valid = run_gate(page, "-e", manifest)
    assert valid.returncode == 0, valid.stderr
    for wrong in ("// " + launch.splitlines()[0], "/*\n" + launch + "\n*/",
                  "const text = " + repr(launch) + ";", launch.replace("reader_worker", "ghost")):
        source.write_text(wrong, encoding="utf8")
        missing = run_gate(page, "-e", manifest)
        expected = "ghost.js" if "ghost.js" in wrong else "reader_worker.js"
        assert missing.returncode != 0 and expected in missing.stderr, missing.stderr
    worker.unlink()
    source.write_text(launch, encoding="utf8")
    missing = run_gate(page, "-e", manifest)
    assert missing.returncode != 0 and "reader_worker.js" in missing.stderr


def test_extracted_tree_parses_the_module_worker_without_running_it(page):
    gate = "build/validate_team_prisma_static.js"
    worker = page / "pdfcraft_worker.js"
    worker.write_text("import {open} from './vendor/pdfcraft/pdfcraft.js';\n"
                      "throw new Error('must not execute');\n", encoding="utf8")
    valid = run_gate(page, gate)
    assert valid.returncode == 0, valid.stderr
    worker.write_text("import {bad syntax} from './missing.js';", encoding="utf8")
    broken = run_gate(page, gate)
    assert broken.returncode and "pdfcraft_worker.js" in broken.stderr and "SyntaxError" in broken.stderr


def test_dictionary_checks_arabic_slots_in_addition_to_legacy_rows(page):
    gate = "build/validate_evidence_locale_static.cjs"
    locale = page / "extra_locale.js"
    primary = "Array(10).fill('Evidence {0}')"
    for extra, ok in [("", True), (",'الدليل {0}'", True), (",'   '", False),
                      (",'الدليل {1}'", False), (",'a','b'", False)]:
        locale.write_text(f"RFLang.register([[...{primary}{extra}]]);", encoding="utf8")
        result = run_gate(page, gate)
        assert (result.returncode == 0) == ok, result.stderr
        if not ok:
            assert "extra_locale.js" in result.stderr
