"""Drop only reproducible bytecode for dependency test suites from Windows staging.

Keep the test sources, runtime bytecode, native libraries, package metadata,
licences and offline repair wheels. Python can regenerate every removed file.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


def prune_test_bytecode(staging: Path) -> dict[str, int]:
    staging = staging.resolve(strict=True)
    packages = staging / "runtime" / "Lib" / "site-packages"
    if not (staging / "runtime" / "python.exe").is_file() or not packages.is_dir():
        raise ValueError(f"Not a Windows staging runtime: {staging}")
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
    print(json.dumps(prune_test_bytecode(args.staging)))


if __name__ == "__main__":
    main()
