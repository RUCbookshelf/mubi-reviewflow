"""Check the Linux pandas collection hook without freezing an application."""

import runpy
import shlex
import sys
import types
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
COLLECT_DIR = ROOT / "build" / "pandas_collect"


def test_hook_filters_only_pandas_tests_and_keeps_collection_outputs(monkeypatch):
    captured = {}
    expected = ([('data', 'dest')], [('binary', 'dest')], ['pandas.core.api'])
    hooks = types.ModuleType("PyInstaller.utils.hooks")

    def collect_all(package, **kwargs):
        captured.update(package=package, **kwargs)
        return expected

    hooks.collect_all = collect_all
    monkeypatch.setitem(sys.modules, "PyInstaller", types.ModuleType("PyInstaller"))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils", types.ModuleType("PyInstaller.utils"))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", hooks)
    result = runpy.run_path(str(COLLECT_DIR / "hook-reviewflow_pandas_collection.py"))
    assert captured["package"] == "pandas"
    accept = captured["filter_submodules"]
    assert not accept("pandas.tests")
    assert not accept("pandas.tests.frame.test_api")
    assert accept("pandas")
    assert accept("pandas.core.frame")
    assert accept("pandas.io.tests")
    assert accept("pandas.tests_extra")
    assert (result["datas"], result["binaries"], result["hiddenimports"]) == expected
    assert (COLLECT_DIR / "reviewflow_pandas_collection.py").is_file()


def test_linux_pyinstaller_args_keep_other_collections_and_exclusions():
    text = (ROOT / "build" / "build_linux.sh").read_text(encoding="utf-8")
    command = text.split('"$PY" -m PyInstaller \\\n', 1)[1].split('\n\n', 1)[0]
    args = shlex.split(command.replace('\\\n', ' '))
    pairs = list(zip(args, args[1:]))
    for name in ("scipy", "sklearn", "statsmodels"):
        assert ("--collect-all", name) not in pairs
    assert ("--hidden-import", "reviewflow_numerics_collection") in pairs
    assert '${numerics_exclude_args[@]+"${numerics_exclude_args[@]}"}' in command
    assert ("--collect-all", "pandas") not in pairs
    assert ("--exclude-module", "pandas.tests") in pairs
    assert ("--hidden-import", "pandas.plotting._matplotlib") in pairs
    assert ("--hidden-import", "reviewflow_pandas_collection") in pairs
    assert ("--paths", "$BUILD/pandas_collect") in pairs
    assert ("--additional-hooks-dir", "$BUILD/pandas_collect") in pairs
    assert ("--collect-data", "babel") in pairs
