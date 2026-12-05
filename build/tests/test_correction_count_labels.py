# -*- coding: utf-8 -*-
"""Every count the import-correction backend can send has a label in every workspace language.

The corrections page lists the ``counts`` of a preview, of a commit receipt and of a
history entry as label/value pairs, looking each key up in the correction dictionary.
A key without a dictionary row reaches the page as the raw key, with its underscores
turned into spaces.  The keys are read from the backend source here, so a count
added there fails this check until it has been translated.
"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BACKEND = ("coscreen/review_corrections.py", "custom_backend/review_corrections_api.py")
LOCALES = ("review_corrections_locale.js", "report_split_locale.js")
LANGUAGES = 10
_KEY = re.compile(r"[a-z][a-z0-9_]*")
_ROW = re.compile(r"^\s*\[\s*(['\"])(import_correction\.[a-z0-9_]+|[a-z0-9_]+)\1\s*,(.*)\]\s*,?\s*$", re.M)


def _is_counts(target: ast.expr) -> bool:
    """``counts`` or ``something['counts']``."""
    if isinstance(target, ast.Name):
        return target.id == "counts"
    return (isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant)
            and target.slice.value == "counts")


def count_keys(source: str) -> set[str]:
    """Keys of every dictionary the backend builds under the name ``counts``."""
    keys: set[str] = set()

    def add(value: object) -> None:
        if isinstance(value, str) and _KEY.fullmatch(value):
            keys.add(value)

    def literal_keys(node: ast.expr | None) -> None:
        if isinstance(node, ast.Dict):
            for key in node.keys:
                if isinstance(key, ast.Constant):
                    add(key.value)
        elif isinstance(node, ast.Call):
            for keyword in node.keywords:
                add(keyword.arg)
            for argument in node.args:
                if isinstance(argument, (ast.Tuple, ast.List)):
                    for element in argument.elts:
                        if isinstance(element, ast.Constant):
                            add(element.value)

    class Visitor(ast.NodeVisitor):
        def visit_Assign(self, node: ast.Assign) -> None:
            for target in node.targets:
                if _is_counts(target):
                    literal_keys(node.value)
            self.generic_visit(node)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if _is_counts(node.target):
                literal_keys(node.value)
            self.generic_visit(node)

        def visit_Subscript(self, node: ast.Subscript) -> None:
            if (isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name)
                    and node.value.id == "counts" and isinstance(node.slice, ast.Constant)):
                add(node.slice.value)
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            function = node.func
            if (isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                    and function.value.id == "counts" and node.args):
                if function.attr in {"setdefault", "get"} and isinstance(node.args[0], ast.Constant):
                    add(node.args[0].value)
                if function.attr == "update":
                    literal_keys(node.args[0])
            self.generic_visit(node)

        def visit_Dict(self, node: ast.Dict) -> None:
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "counts":
                    literal_keys(value)
            self.generic_visit(node)

    Visitor().visit(ast.parse(source))
    return keys


def locale_rows() -> dict[str, list[str]]:
    """key -> translations (Chinese first), one row per dictionary entry.

    A receipt caption lives in the correction dictionary, except the counts of a
    report split, which the neighbouring split dictionary names under the same keys."""
    rows = {}
    for name in LOCALES:
        text = (REPO / "custom_frontend" / name).read_text(encoding="utf-8")
        for match in _ROW.finditer(text):
            key = match.group(2)
            if key.startswith("import_correction."):
                key = key.removeprefix("import_correction.")
            elif name != LOCALES[0]:
                continue  # a label of the split page itself
            cells = [cell.strip().strip("'\"") for cell in re.split(r",\s*(?=['\"])", match.group(3))]
            rows[key] = cells
    return rows


class CorrectionCountLabels(unittest.TestCase):
    def test_every_count_key_has_a_label_in_every_language(self):
        keys: set[str] = set()
        for name in BACKEND:
            keys |= count_keys((REPO / name).read_text(encoding="utf-8"))
        self.assertGreater(len(keys), 10, "the backend scan found too few count keys to be plausible")
        rows = locale_rows()
        self.assertEqual(sorted(keys - rows.keys()), [], "count keys without a dictionary row")
        incomplete = {key: rows[key] for key in sorted(keys) if len(rows[key]) != LANGUAGES or not all(rows[key])}
        self.assertEqual(incomplete, {}, "count labels missing in some language")

    def test_rows_cover_every_registered_translation_shape(self):
        for key, cells in locale_rows().items():
            with self.subTest(key=key):
                self.assertEqual(len(cells), LANGUAGES, "a row must carry all workspace languages")
                self.assertTrue(all(cells), "no language cell may be empty")


if __name__ == "__main__":
    unittest.main()
