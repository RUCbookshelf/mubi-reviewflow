"""Find exact tests modules so PyInstaller cannot reintroduce them via imports."""

from importlib.util import find_spec
from pathlib import Path
import os

PACKAGES = ("scipy", "sklearn", "statsmodels")


def test_modules(package, roots):
    names = set()
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            raise ValueError(f"package directory is unavailable: {root}")

        def fail(exc):
            raise exc

        for current, directories, files in os.walk(root, followlinks=False, onerror=fail):
            parts = Path(current).relative_to(root).parts
            if not all(part.isidentifier() for part in parts):
                directories[:] = []
                continue
            if "tests" in directories:
                names.add(".".join((package, *parts, "tests")))
                directories.remove("tests")
            if "tests.py" in files:
                names.add(".".join((package, *parts, "tests")))
    return names


def main():
    found = set()
    for package in PACKAGES:
        spec = find_spec(package)
        if spec is None or not spec.submodule_search_locations:
            raise RuntimeError(f"package is unavailable: {package}")
        found.update(test_modules(package, spec.submodule_search_locations))
    for name in sorted(found):
        print(name)


if __name__ == "__main__":
    main()
