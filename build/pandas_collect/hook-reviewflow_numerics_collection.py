"""Collect numerical package data and binaries; omit exact tests modules."""

from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
for package in ("scipy", "sklearn", "statsmodels"):
    package_data, package_binaries, package_imports = collect_all(
        package, filter_submodules=lambda name: "tests" not in name.split("."),
    )
    datas.extend(package_data)
    binaries.extend(package_binaries)
    hiddenimports.extend(package_imports)
