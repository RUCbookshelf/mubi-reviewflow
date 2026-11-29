"""Trim dependency test suites and reproducible test bytecode from Windows staging.

Keep runtime code, runtime bytecode, package metadata, licences and offline
repair wheels. Only the dependency suites reviewed for release may be removed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil


TRIMMED_DEPENDENCIES = ("pandas", "scipy", "sklearn", "statsmodels")
# The precompute and sandbox modules still reference these suites.
REFERENCED_SUITES = {Path("scipy/special/tests"), Path("statsmodels/tsa/tests")}


def _runtime_packages(staging: Path) -> Path:
    staging = staging.resolve(strict=True)
    packages = staging / "runtime" / "Lib" / "site-packages"
    if not (staging / "runtime" / "python.exe").is_file() or not packages.is_dir():
        raise ValueError(f"Not a Windows staging runtime: {staging}")
    if packages.resolve() != packages:
        raise ValueError(f"Linked site-packages is outside the staging layout: {packages}")
    return packages


def prune_dependency_test_suites(staging: Path) -> int:
    packages = _runtime_packages(staging)
    removed = 0
    for dependency in TRIMMED_DEPENDENCIES:
        root = packages / dependency
        if root.resolve() != root:
            continue
        for current, dirs, _ in os.walk(root):
            directory = Path(current)
            dirs[:] = [name for name in dirs if (directory / name).resolve() == directory / name]
            if "tests" not in dirs:
                continue
            dirs.remove("tests")
            suite = directory / "tests"
            if suite.relative_to(packages) in REFERENCED_SUITES:
                continue
            shutil.rmtree(suite)
            removed += 1
    return removed


def prune_test_bytecode(staging: Path) -> dict[str, int]:
    packages = _runtime_packages(staging)
    removed = 0
    saved = 0
    for cache in packages.rglob("*.pyc"):
        relative = cache.relative_to(packages)
        if "tests" not in relative.parts[:-1] or cache.parent.name != "__pycache__":
            continue
        if cache.is_symlink() or not cache.resolve().is_relative_to(packages):
            continue
        try:
            source = Path(importlib.util.source_from_cache(str(cache)))
        except ValueError:
            continue
        if source.is_symlink() or not source.is_file():
            continue
        saved += cache.stat().st_size
        cache.unlink()
        removed += 1
    return {"removed_files": removed, "saved_bytes": saved}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("staging", type=Path)
    args = parser.parse_args()
    suites = prune_dependency_test_suites(args.staging)
    print(json.dumps({"removed_test_suites": suites, **prune_test_bytecode(args.staging)}))


if __name__ == "__main__":
    main()
