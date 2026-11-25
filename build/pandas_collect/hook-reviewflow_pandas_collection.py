"""Collect pandas resources while respecting the existing tests exclusion."""

from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = collect_all(
    "pandas",
    filter_submodules=lambda name: name != "pandas.tests" and not name.startswith("pandas.tests."),
)
