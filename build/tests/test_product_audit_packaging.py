"""Windows runtime staging retains product code and offline repair wheels."""
import importlib.util
from pathlib import Path
import py_compile
import subprocess
import sys


def test_only_test_bytecode_with_source_is_pruned(tmp_path):
    script = Path(__file__).resolve().parents[1] / "prune_runtime_bytecode.py"
    spec = importlib.util.spec_from_file_location("package_cache_prune", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = tmp_path / "app"
    packages = app / "runtime" / "Lib" / "site-packages"
    (app / "runtime").mkdir(parents=True)
    (app / "runtime" / "python.exe").write_bytes(b"runtime marker")
    test_source = packages / "example" / "tests" / "example_test.py"
    runtime_source = packages / "example" / "runtime.py"
    bytecode_only_source = packages / "example" / "tests" / "bytecode_only.py"
    for source in (test_source, runtime_source, bytecode_only_source):
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("VALUE = 42\n", encoding="utf-8")
    test_cache = Path(py_compile.compile(str(test_source), doraise=True))
    runtime_cache = Path(py_compile.compile(str(runtime_source), doraise=True))
    bytecode_only_cache = Path(py_compile.compile(str(bytecode_only_source), doraise=True))
    bytecode_only_source.unlink()
    wheel = app / "wheelhouse" / "repair.whl"
    wheel.parent.mkdir()
    wheel.write_bytes(b"offline repair")
    expected_bytes = test_cache.stat().st_size
    assert module.prune_test_bytecode(app) == {"removed_files": 1, "saved_bytes": expected_bytes}
    assert runtime_cache.is_file() and bytecode_only_cache.is_file()
    assert test_source.is_file() and wheel.read_bytes() == b"offline repair"
    result = subprocess.run([sys.executable, "-E", "-c",
                             "import sys; sys.path.insert(0, sys.argv[1]); "
                             "from example.tests.example_test import VALUE; "
                             "assert VALUE == 42", str(packages)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert test_cache.is_file(), "Python must be able to regenerate the removed cache"


def test_staging_removes_reviewed_dependency_suites_only(tmp_path):
    script = Path(__file__).resolve().parents[1] / "prune_runtime_bytecode.py"
    app = tmp_path / "app"
    packages = app / "runtime" / "Lib" / "site-packages"
    packages.mkdir(parents=True)
    (app / "runtime" / "python.exe").touch()
    removed = [packages / name for name in (
        "pandas/tests/io", "scipy/stats/tests", "sklearn/tests", "statsmodels/tests",
    )]
    retained = [packages / name for name in (
        "scipy/special/tests", "statsmodels/tsa/tests", "example/tests",
        "pandas/_testing", "scipy.libs", "pandas.dist-info",
    )]
    retained.append(app / "wheelhouse")
    for path in removed + retained:
        path.mkdir(parents=True, exist_ok=True)
        (path / "fixture.txt").write_bytes(b"staged content")

    result = subprocess.run([sys.executable, "-B", str(script), str(app)],
                            check=True, capture_output=True, text=True)

    assert all(not path.exists() for path in removed), result.stdout
    assert all((path / "fixture.txt").read_bytes() == b"staged content" for path in retained)
