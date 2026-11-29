"""R7 dayfix nails (F1-1/F1-2) for the Linux/macOS packaging scripts.

F1-1: build_linux.sh must fetch appimagetool from an immutable tagged release (the
      AppImageKit "continuous" channel it used is marked obsolete upstream) and must
      verify the downloaded bytes against a pinned sha256 BEFORE executing them. The
      behaviour nails run the REAL script end to end in a fake tree with stubbed
      python3/curl (everything else - cp, chmod, sha256sum - stays real):
        * tampered download (bytes whose digest differs from the pinned one) must
          abort with a non-zero status and must never execute the downloaded file
          (pre-fix there is no gate at all, the file is chmod-ed and executed: red);
        * the same control flow with the pinned digest replaced by the stub payload's
          real digest must pass the gate and run the tool (proves the gate is a
          comparison, not an unconditional failure);
        * the URL the stub curl receives must be the pinned tagged-release URL.
F1-2: the directly installed build tools (pip, wheel, pyinstaller) must carry explicit
      lower+upper version bounds in both packaging scripts (pre-fix pyinstaller is
      installed bare: red). Full --require-hashes locking of requirements-app.txt is
      deliberately out of scope for this fix; the bounds only pin what the scripts
      install directly.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
# These fixtures pass host paths and create executable POSIX shell stubs.
BASH = shutil.which("bash") if os.name == "posix" else None
# Same node discovery chain as test_r7_mm7_relchain.py: build_linux.sh runs
# the JavaScript validators through `node` (MM9-07), so the behaviour nails
# must be able to put a real node on the stubbed PATH even when the invoking
# shell does not export one.
NODE = (
    os.environ.get("RF_NODE")
    or shutil.which("node")
    or r"C:\Users\example\AppData\Local\hermes\node\node.exe"
)

PINNED_URL_RE = re.compile(
    r'APPIMAGETOOL_URL="https://github\.com/AppImage/appimagetool/releases/download/'
    r'(?P<tag>[0-9][0-9.]*)/appimagetool-x86_64\.AppImage"'
)
PINNED_SHA_RE = re.compile(r'APPIMAGETOOL_SHA256="([0-9a-f]{64})"')
RUNTIME_SHA_RE = re.compile(r'APPIMAGE_RUNTIME_SHA256="([0-9a-f]{64})"')
FAKE_RUNTIME = b"synthetic type2 runtime\n"


def _p(path: Path) -> str:
    """POSIX-style path string for values passed into bash via the environment."""
    return path.resolve().as_posix()


PYTHON_STUB_BODY = """#!/bin/sh
# Minimal python stand-in for the appimagetool stage of build_linux.sh. The same
# body serves both the outer `python3` (venv creation) and the venv's own python
# (pip no-op, PyInstaller produces a stub --distpath tree).
if [ "$1" = "-" ]; then
  exec "$RF_REAL_PYTHON" "$@"
fi
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  mkdir -p "$3/bin"
  cp "$RF_PYTHON_STUB" "$3/bin/python"
  exit 0
fi
if [ "$1" = "-m" ] && [ "$2" = "PyInstaller" ]; then
  dist=""
  prev=""
  for arg in "$@"; do
    if [ "$prev" = "--distpath" ]; then dist="$arg"; fi
    prev="$arg"
  done
  mkdir -p "$dist/ReviewFlow"
  printf 'stub-binary' > "$dist/ReviewFlow/ReviewFlow"
  internal="$dist/ReviewFlow/_internal"
  for relative in pandas/tests scipy/stats/tests sklearn/tests statsmodels/stats/tests other/tests; do
    mkdir -p "$internal/$relative"
    printf 'fixture' > "$internal/$relative/example.txt"
  done
  printf 'runtime' > "$internal/pandas/runtime.dat"
  exit 0
fi
exit 0
"""

CURL_STUB = """#!/bin/sh
# curl stand-in: records the requested URL and serves a prepared payload file
# instead of the network. The build script's own sha256sum gate stays real.
url=""
out=""
prev=""
for arg in "$@"; do
  case "$arg" in
    https://*) url="$arg" ;;
  esac
  if [ "$prev" = "-o" ]; then out="$arg"; fi
  prev="$arg"
done
printf '%s\\n' "$url" >> "$RF_CURL_LOG"
case "$url" in
  */type2-runtime/*) cat "${RF_FAKE_PAYLOAD}.runtime" > "$out" ;;
  *) cat "$RF_FAKE_PAYLOAD" > "$out" ;;
esac
"""

# What the stub curl "downloads": a tiny sh tool that records its arguments and
# produces the expected output artifact. If the build script ever executes a
# download that failed its digest gate, RF_TOOL_LOG appears and the nail goes red.
FAKE_APPIMAGETOOL = """#!/bin/sh
printf '%s\\n' "$@" > "$RF_TOOL_LOG"
for out in "$@"; do :; done
mkdir -p "$(dirname "$out")"
printf 'fake-appimage' > "$out"
"""


def _stub(base: Path, rel: str, body: str) -> Path:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8", newline="\n")
    target.chmod(0o755)
    return target


def _fake_tree(tmp_path: Path, *, digest_override: str | None = None) -> tuple[Path, Path, Path]:
    """Fake checkout of the files build_linux.sh touches before appimagetool.

    The build script itself is the REAL repo copy (optionally with its pinned
    digest constant rewritten, to prove the pass path of the same gate).
    MM9-07 wired the static validators into the script, so the fake tree also
    carries the real custom_frontend/ tree and the three JavaScript validators
    (+ their script_manifest.cjs helper): the node gates run for real inside
    the behaviour nails, exactly like a local build would.
    TST-03 (2.1.6 Task 8) added validate_evidence_locale_static.cjs to the
    wired set, and PKG-01 (Task 6) made build/reviewflow.metainfo.xml a
    required build input - the fake tree carries both.
    """
    tree = tmp_path / "tree"
    (tree / "build").mkdir(parents=True)
    script = (REPO / "build" / "build_linux.sh").read_text(encoding="utf-8")
    if digest_override is not None:
        assert PINNED_SHA_RE.search(script), "pinned digest constant missing from script"
        script = PINNED_SHA_RE.sub(f'APPIMAGETOOL_SHA256="{digest_override}"', script)
        runtime_digest = hashlib.sha256(FAKE_RUNTIME).hexdigest()
        script = RUNTIME_SHA_RE.sub(f'APPIMAGE_RUNTIME_SHA256="{runtime_digest}"', script)
    (tree / "build" / "build_linux.sh").write_text(script, encoding="utf-8", newline="\n")
    (tree / "build" / "requirements-app.txt").write_text("fastapi>=0.110\n", encoding="utf-8")
    (tree / "build" / "launcher.py").write_text("print('launcher')\n", encoding="utf-8")
    (tree / "build" / "icon_256.png").write_bytes(b"\x89PNG stub icon\n")
    (tree / "LICENSE").write_text("license\n", encoding="utf-8")
    (tree / "THIRD_PARTY_NOTICES.md").write_text("notices\n", encoding="utf-8")
    # 跳过未跟踪的 Mimosa 钩子状态目录（非产品文件；其深层长路径会让 copytree 失败）
    shutil.copytree(REPO / "custom_frontend", tree / "custom_frontend",
                    ignore=shutil.ignore_patterns(".mimosa"))
    for validator in ("script_manifest.cjs", "validate_import_review_static.cjs",
                      "validate_team_prisma_static.js",
                      "validate_evidence_locale_static.cjs",
                      "verify_release_payload.py",
                      "reviewflow.metainfo.xml"):
        shutil.copy2(REPO / "build" / validator, tree / "build" / validator)

    stubs = tmp_path / "pathstubs"
    payload = tmp_path / "fake-appimagetool"
    payload.write_text(FAKE_APPIMAGETOOL, encoding="utf-8", newline="\n")
    (tmp_path / "fake-appimagetool.runtime").write_bytes(FAKE_RUNTIME)
    payload.chmod(0o755)
    python_stub = tmp_path / "python-stub.sh"
    python_stub.write_text(PYTHON_STUB_BODY, encoding="utf-8", newline="\n")
    python_stub.chmod(0o755)
    _stub(stubs, "python3", PYTHON_STUB_BODY)
    _stub(stubs, "curl", CURL_STUB)
    if sys.platform == "darwin" and not shutil.which("sha256sum"):
        # Linux's GNU sha256sum is not bundled with macOS. Exercise the same
        # real digest and strict check semantics through the system shasum.
        _stub(stubs, "sha256sum", '#!/bin/sh\nexec shasum -a 256 "$@"\n')
    return tree, stubs, python_stub


def _run_build(tree: Path, stubs: Path, tmp_path: Path, python_stub: Path) -> tuple[subprocess.CompletedProcess, Path, Path]:
    curl_log = tmp_path / "curl.log"
    tool_log = tmp_path / "tool.log"
    env = dict(os.environ)
    # MM9-07: build_linux.sh now runs the JavaScript validators via `node`;
    # add the discovered node, but keep stubs first: Homebrew's bin directory
    # can also contain python3 and curl.
    if NODE and os.path.exists(NODE):
        env["PATH"] = str(Path(NODE).parent) + os.pathsep + env["PATH"]
    env["PATH"] = str(stubs) + os.pathsep + env["PATH"]
    env["RF_PYTHON_STUB"] = _p(python_stub)
    env["RF_REAL_PYTHON"] = _p(Path(sys.executable))
    env["RF_FAKE_PAYLOAD"] = _p(tmp_path / "fake-appimagetool")
    env["RF_CURL_LOG"] = _p(curl_log)
    env["RF_TOOL_LOG"] = _p(tool_log)
    assert BASH, "bash is required for the F1-1 behaviour nails"
    proc = subprocess.run(
        [BASH, str(tree / "build" / "build_linux.sh")],
        cwd=tree, env=env, capture_output=True, text=True, timeout=120,
    )
    return proc, curl_log, tool_log


# ----------------------------------------------------------------------------- F1-1

def test_f1_1_appimagetool_url_is_pinned_tagged_release():
    script = (REPO / "build" / "build_linux.sh").read_text(encoding="utf-8")
    match = PINNED_URL_RE.search(script)
    assert match, "appimagetool must be fetched via APPIMAGETOOL_URL from a tagged release"
    assert "releases/download/continuous/" not in script, (
        "the obsolete continuous channel must not be downloaded from"
    )
    assert PINNED_SHA_RE.search(script), "the pinned sha256 constant must sit next to the URL"


@pytest.mark.skipif(BASH is None, reason="requires Bash on a POSIX host")
def test_f1_1_tampered_download_aborts_and_is_never_executed(tmp_path):
    """The served bytes never match the pinned digest, so the real sha256sum gate
    must abort the build before anything executes the download."""
    tree, stubs, python_stub = _fake_tree(tmp_path)
    proc, curl_log, tool_log = _run_build(tree, stubs, tmp_path, python_stub)
    assert proc.returncode != 0, "digest mismatch must abort the build"
    assert not tool_log.exists(), "a download that failed verification was executed"
    assert not (tree / "build" / "dist" / "ReviewFlow-x86_64.AppImage").exists()
    assert curl_log.exists() and curl_log.read_text(encoding="utf-8").strip()


@pytest.mark.skipif(BASH is None, reason="requires Bash on a POSIX host")
def test_f1_1_matching_digest_passes_gate_and_runs_tool(tmp_path):
    """Same control flow with the pinned digest replaced by the served payload's
    real digest: the gate passes, the tool runs, the artifact is produced."""
    payload = tmp_path / "fake-appimagetool"
    payload.write_text(FAKE_APPIMAGETOOL, encoding="utf-8", newline="\n")
    digest = hashlib.sha256(payload.read_bytes()).hexdigest()
    tree, stubs, python_stub = _fake_tree(tmp_path, digest_override=digest)
    proc, curl_log, tool_log = _run_build(tree, stubs, tmp_path, python_stub)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert tool_log.exists(), "the verified tool must have been executed"
    assert (tree / "build" / "dist" / "ReviewFlow-x86_64.AppImage").exists()
    assert "FAILED" not in proc.stdout + proc.stderr


@pytest.mark.skipif(BASH is None, reason="requires Bash on a POSIX host")
def test_linux_stages_dependencies_without_their_test_fixtures(tmp_path):
    digest = hashlib.sha256(FAKE_APPIMAGETOOL.encode("utf-8")).hexdigest()
    tree, stubs, python_stub = _fake_tree(tmp_path, digest_override=digest)
    proc, _, _ = _run_build(tree, stubs, tmp_path, python_stub)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    work = tree / "build" / "work-linux"
    built = work / "dist" / "ReviewFlow" / "_internal"
    packaged = work / "AppDir" / "usr" / "bin" / "_internal"
    for relative in ("pandas/tests", "scipy/stats/tests", "sklearn/tests", "statsmodels/stats/tests"):
        assert (built / relative / "example.txt").read_bytes() == b"fixture"
        assert not (packaged / relative).exists()
    assert (packaged / "pandas" / "runtime.dat").read_bytes() == b"runtime"
    assert (packaged / "other" / "tests" / "example.txt").read_bytes() == b"fixture"


@pytest.mark.skipif(BASH is None, reason="requires Bash on a POSIX host")
def test_f1_1_curl_receives_the_pinned_url(tmp_path):
    tree, stubs, python_stub = _fake_tree(tmp_path)
    proc, curl_log, _tool_log = _run_build(tree, stubs, tmp_path, python_stub)
    assert curl_log.exists(), proc.stdout + proc.stderr
    requested = curl_log.read_text(encoding="utf-8").strip().splitlines()
    assert requested and all("releases/download" in url for url in requested), requested
    assert all("/continuous/" not in url for url in requested), requested


@pytest.mark.parametrize(("arch", "digest"), [
    ("x86_64", "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"),
    ("aarch64", "00cbdfcf917cc6c0ff6d3347d59e0ca1f7f45a6df1a428a0d6d8a78664d87444"),
])
@pytest.mark.skipif(BASH is None, reason="requires Bash on a POSIX host")
def test_pinned_runtime_is_verified_and_passed_to_appimagetool(tmp_path, monkeypatch, arch, digest):
    script = (REPO / "build" / "build_linux.sh").read_text(encoding="utf-8")
    branch = script.split(f"  {arch})", 1)[1].split(";;", 1)[0]
    assert f'APPIMAGE_RUNTIME_SHA256="{digest}"' in branch
    monkeypatch.setenv("APPIMAGE_ARCH", arch)
    tool_digest = hashlib.sha256(FAKE_APPIMAGETOOL.encode("utf-8")).hexdigest()
    tree, stubs, python_stub = _fake_tree(tmp_path, digest_override=tool_digest)
    proc, curl_log, tool_log = _run_build(tree, stubs, tmp_path, python_stub)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    urls = curl_log.read_text(encoding="utf-8").splitlines()
    assert len(urls) == 2
    assert urls[1] == f"https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-{arch}"
    args = tool_log.read_text(encoding="utf-8").splitlines()
    assert args[0] == "--runtime-file"
    assert args[1].endswith(f"/work-linux/runtime-{arch}")
    assert (tree / "build" / "work-linux" / f"runtime-{arch}").read_bytes() == FAKE_RUNTIME
    assert args[-1].endswith(f"/ReviewFlow-{arch}.AppImage")


@pytest.mark.skipif(BASH is None, reason="requires Bash on a POSIX host")
def test_runtime_digest_mismatch_aborts_before_tool_execution(tmp_path):
    tool_digest = hashlib.sha256(FAKE_APPIMAGETOOL.encode("utf-8")).hexdigest()
    tree, stubs, python_stub = _fake_tree(tmp_path, digest_override=tool_digest)
    (tmp_path / "fake-appimagetool.runtime").write_bytes(b"different runtime\n")
    proc, curl_log, tool_log = _run_build(tree, stubs, tmp_path, python_stub)
    assert proc.returncode != 0
    assert len(curl_log.read_text(encoding="utf-8").splitlines()) == 2
    assert not tool_log.exists()
    assert not (tree / "build" / "dist" / "ReviewFlow-x86_64.AppImage").exists()


# ----------------------------------------------------------------------------- F1-2

BOUNDED = {
    "pip": r'"pip>=\d+(?:\.\d+)*,<\d+"',
    "wheel": r'"wheel>=\d+(?:\.\d+)*,<\d+"',
    "pyinstaller": r'"pyinstaller>=\d+\.\d+(?:\.\d+)*,<\d+"',
}


@pytest.mark.skipif(os.name == "nt" or BASH is None, reason="POSIX server launcher requires Bash")
@pytest.mark.parametrize(("worker_args", "allowed"), [
    ((), True),
    (("--workers", "1"), True),
    (("--workers=1",), True),
    (("--workers", "+01"), True),
    (("--workers", "2"), False),
    (("--workers=2",), False),
    (("--workers=0",), False),
    (("--workers",), False),
])
def test_server_launcher_accepts_only_one_worker(tmp_path, worker_args, allowed):
    launcher = tmp_path / "custom_backend" / "start.sh"
    launcher.parent.mkdir()
    launcher.write_bytes((REPO / "custom_backend" / "start.sh").read_bytes())
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    for name, content in {
        "python": "exit 0",
        "pip": "echo pip-invoked",
        "uvicorn": "printf '%s\\n' \"$@\"",
    }.items():
        stub = bin_dir / name
        stub.write_text(f"#!/bin/bash\n{content}\n", encoding="utf-8")
        stub.chmod(0o700)

    result = subprocess.run(
        [BASH, str(launcher), "--port", "9292", *worker_args],
        env={**os.environ, "WEB_CONCURRENCY": "4"}, capture_output=True,
        encoding="utf-8", timeout=10, check=False,
    )
    if allowed:
        assert result.returncode == 0, result.stderr
        assert "--workers\n1\n" in result.stdout
        assert "--port\n9292\n" in result.stdout
    else:
        assert result.returncode == 2, result.stdout + result.stderr
        assert "--workers 1" in result.stderr
        assert result.stdout == ""


@pytest.mark.parametrize("script_name", ["build_linux.sh", "build_macos.sh"])
def test_f1_2_directly_installed_build_tools_are_version_bounded(script_name):
    text = (REPO / "build" / script_name).read_text(encoding="utf-8")
    for tool, pattern in BOUNDED.items():
        assert re.search(pattern, text), (
            f"{script_name} must install {tool} with explicit lower+upper bounds"
        )
        if tool == "pyinstaller":
            for line in text.splitlines():
                if "pip install" in line:
                    assert "pyinstaller" not in line or "pyinstaller>=" in line, (
                        f"{script_name}: pyinstaller installed without a version specifier: {line.strip()}"
                    )
