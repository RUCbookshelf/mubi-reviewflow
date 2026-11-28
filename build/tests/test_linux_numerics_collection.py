"""Exercise exact numerical test-package exclusions without a frozen build."""

import importlib.util
import runpy
import sys
import types
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
COLLECT = ROOT / "build" / "pandas_collect"


def test_hook_retains_resources_and_only_filters_tests_components(monkeypatch):
    calls = []
    hooks = types.ModuleType("PyInstaller.utils.hooks")

    def collect_all(package, *, filter_submodules):
        calls.append(package)
        for suffix in ("tests", "tests.test_api", "stats.tests", "stats.tests.test_api"):
            assert not filter_submodules(package + "." + suffix)
        for suffix in ("_testutils", "_testing", "testing", "test", "tests_extra", "stats._stats_py"):
            assert filter_submodules(package + "." + suffix)
        return [(package, "data")], [(package, "binary")], [package + ".runtime"]

    hooks.collect_all = collect_all
    monkeypatch.setitem(sys.modules, "PyInstaller", types.ModuleType("PyInstaller"))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils", types.ModuleType("PyInstaller.utils"))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", hooks)
    result = runpy.run_path(str(COLLECT / "hook-reviewflow_numerics_collection.py"))
    assert calls == ["scipy", "sklearn", "statsmodels"]
    assert result["datas"] == [(name, "data") for name in calls]
    assert result["binaries"] == [(name, "binary") for name in calls]
    assert result["hiddenimports"] == [name + ".runtime" for name in calls]


def test_exact_package_tree_enumeration(tmp_path):
    spec = importlib.util.spec_from_file_location("numeric_exclusions", COLLECT / "numerics_test_exclusions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root = tmp_path / "scipy"
    for directory in ("tests", "stats/tests", "_lib/tests", "_lib/_testutils", "stats/_testing", "tests_extra"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "stats" / "tests.py").write_text("", encoding="utf-8")
    (root / "stats" / "test.py").write_text("", encoding="utf-8")
    assert mod.test_modules("scipy", [root]) == {
        "scipy.tests", "scipy.stats.tests", "scipy._lib.tests",
    }


def test_linux_build_uses_exact_exclusions_and_existing_pandas_hook():
    script = (ROOT / "build" / "build_linux.sh").read_text(encoding="utf-8")
    assert '"$PY" "$BUILD/pandas_collect/numerics_test_exclusions.py"' in script
    assert 'numerics_exclude_args+=(--exclude-module "$module")' in script
    assert '--hidden-import reviewflow_numerics_collection ${numerics_exclude_args[@]+"${numerics_exclude_args[@]}"}' in script
    assert '--hidden-import reviewflow_pandas_collection --exclude-module pandas.tests' in script
    assert '--hidden-import pandas.plotting._matplotlib --collect-data babel' in script
    assert (COLLECT / "reviewflow_numerics_collection.py").is_file()
