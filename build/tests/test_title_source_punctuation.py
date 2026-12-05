"""题名来源标点保留回归 —— 入库题名保留来源首尾的成对括号、方括号、引号、
问号与全角标点；匹配键与记录身份（content_hash、_record_id、消歧后缀）、
去重判定和同名候选分组继续沿用剥首尾标点的规范化题名，不随题名形态漂移。

把解析器里的 ``display_title`` 回退成 ``normalize_title``，标点类用例必红；
把身份类用例的匹配键改回直接取入库题名，身份连续性用例必红。
全部使用临时目录与临时库，不触碰真实数据。
"""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coscreen import db as db_mod
from coscreen import export as export_mod
from coscreen import normalize as normalize_mod
from coscreen.dedup import (
    _disambiguation_key,
    find_duplicates,
    find_title_candidate_groups,
    stabilize_conflicting_keys,
)
from coscreen.models import Article, compute_content_hash
from coscreen.normalize import normalize_title
from coscreen.parsers import parse_file
from coscreen.parsers.csv_parser import content_record_id
from coscreen.parsers.ris_parser import _TITLE_KEYS, _first, _record_view


def _display(title):
    """入库题名的派生函数（缺失时逐用例失败，而不是整个模块收集失败）。"""
    return normalize_mod.display_title(title)

# 与交接夹具同一组题名：括号、方括号、问号、引号 + 叹号、全角括号、普通题名
TITLES = [
    "Title (P001)", "[Trial]", "A question?", 'A “quoted” title!',
    "全角标题（甲）", "Feedback and revision", "Teacher portfolios",
    "Reading comprehension", "Peer assessment",
]
SAME_TITLE_ROWS = [
    ("Writing feedback in school", "Alpha, T", 2019),
    ("Writing feedback in school", "Alpha, T", 2020),
    ("[Writing feedback in school]", "Bravo, C", 2021),
    ("Writing feedback in school?", "Chen, F", 2022),
    ("Teacher portfolios", "Delta, G", 2023),
]


def _write_ris(path: Path, rows, *, with_key: bool = True, prefix: str = "x") -> None:
    lines: list[str] = []
    for index, (title, author, year) in enumerate(rows, 1):
        lines.append("TY  - JOUR")
        if with_key:
            lines.append(f"ID  - {prefix}-{index}")
        lines += [f"TI  - {title}", f"AU  - {author}"]
        if year is not None:
            lines.append(f"PY  - {year}")
        lines += [f"DO  - 10.5555/{prefix}.{index}", "ER  - ", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(path: Path, rows, *, with_key: bool = False, prefix: str = "x") -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow((["Key"] if with_key else [])
                        + ["Title", "Author", "Publication Year", "DOI"])
        for index, (title, author, year) in enumerate(rows, 1):
            writer.writerow(([f"{prefix}-{index}"] if with_key else [])
                            + [title, author, "" if year is None else str(year),
                               f"10.5555/{prefix}.{index}"])


def _distinct_rows():
    return [(title, f"Author{index}, T", 2000 + index)
            for index, title in enumerate(TITLES)]


def _ti_lines(path: Path) -> list[str]:
    return [line[6:] for line in path.read_text(encoding="utf-8").splitlines()
            if line.startswith("TI  - ")]


def _ris_source_title(art: Article) -> str:
    """RIS 记录的来源题名（与解析器取值同一规则）。"""
    return _first(_record_view(art.raw), _TITLE_KEYS)


class DisplayTitleTests(unittest.TestCase):

    def test_display_title_keeps_edge_punctuation_and_only_folds_whitespace(self):
        for source in TITLES:
            with self.subTest(source=source):
                self.assertEqual(_display(source), source)
                self.assertEqual(_display(f"  {source}  "), source)
        self.assertEqual(_display("A  badly\t\nwrapped   title"), "A badly wrapped title")
        self.assertEqual(_display(""), "")
        self.assertEqual(_display(None), "")

    def test_match_key_of_display_title_equals_match_key_of_source(self):
        for source in TITLES + ["  (Parenthesised)  ", "???", "《书名》", "“Quoted.”",
                                "Study.", "全角标题。"]:
            with self.subTest(source=source):
                self.assertEqual(normalize_title(_display(source)),
                                 normalize_title(source))

    def test_only_a_sentence_final_period_is_dropped(self):
        # 句末句点是句读不是题名：PubMed / ERIC 几乎每条题名都带，沿用既有展示口径
        self.assertEqual(_display("Second Language Acquisition Studies."),
                         "Second Language Acquisition Studies")
        self.assertEqual(_display("全角标题（甲）。"), "全角标题（甲）")
        self.assertEqual(_display("Title (P001). "), "Title (P001)")
        self.assertEqual(_display("A question?"), "A question?")
        self.assertEqual(_display("A “quoted” title!"), "A “quoted” title!")

    def test_match_key_still_strips_edge_punctuation(self):
        self.assertEqual(normalize_title("Title (P001)"), "Title (P001")
        self.assertEqual(normalize_title("[Trial]"), "Trial")
        self.assertEqual(normalize_title("A question?"), "A question")


class ParserTitleTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_ris_titles_are_verbatim(self):
        path = self.root / "distinct.ris"
        _write_ris(path, _distinct_rows())
        self.assertEqual([art.title for art in parse_file(path)], TITLES)

    def test_csv_titles_are_verbatim_with_and_without_source_key(self):
        for with_key in (False, True):
            with self.subTest(with_key=with_key):
                path = self.root / f"distinct-{with_key}.csv"
                _write_csv(path, _distinct_rows(), with_key=with_key)
                self.assertEqual([art.title for art in parse_file(path)], TITLES)

    def test_record_identity_is_derived_from_the_match_title(self):
        rows = _distinct_rows()
        ris = self.root / "identity.ris"
        _write_ris(ris, rows)
        keyed = self.root / "identity-keyed.csv"
        _write_csv(keyed, rows, with_key=True)
        generated = self.root / "identity-generated.csv"
        _write_csv(generated, rows)
        for art in parse_file(ris) + parse_file(keyed):
            # 有来源键的记录：身份 = 键 + 内容哈希，两者都不含题名标点
            with self.subTest(key=art.zotero_key):
                self.assertEqual(art.content_hash,
                                 compute_content_hash(art.doi, normalize_title(art.title)))
                self.assertNotIn("_record_id", art.raw)
        for art in parse_file(generated):
            # 生成键记录：内容哈希与内容稳定标识都按剥标点的题名算
            with self.subTest(key=art.zotero_key):
                self.assertEqual(art.content_hash,
                                 compute_content_hash(art.doi, normalize_title(art.title)))
                self.assertEqual(art.raw["_record_id"], content_record_id(
                    doi=art.doi, title=normalize_title(art.title), authors=art.authors,
                    journal=art.journal, year=art.year, url=art.url))

    def test_row_without_key_doi_or_match_title_is_still_rejected(self):
        path = self.root / "punct-only.csv"
        path.write_text("Title\n???\n", encoding="utf-8")
        with self.assertRaises(Exception):
            parse_file(path)


class IdentityContinuityTests(unittest.TestCase):
    """入库题名带标点后，既有库（旧题名形态）与新导入（新题名形态）仍是同一条记录。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def _legacy_shaped(articles: list[Article]) -> list[Article]:
        """旧解析器的输出形态：题名已剥首尾标点（身份字段相同）。"""
        return [Article(zotero_key=a.zotero_key, item_type=a.item_type,
                        title=normalize_title(a.title), authors=a.authors,
                        journal=a.journal, year=a.year, doi=a.doi,
                        abstract=a.abstract, url=a.url,
                        source_format=a.source_format, raw=dict(a.raw),
                        content_hash=a.content_hash) for a in articles]

    def test_new_import_adopts_legacy_row_key_without_hash_drift(self):
        rows = _distinct_rows()
        path = self.root / "again.csv"
        _write_csv(path, rows)
        incoming = parse_file(path)
        legacy = self._legacy_shaped(parse_file(path))
        pairs = find_duplicates(incoming)[1]
        stabilize_conflicting_keys(incoming, pairs.exact_pairs, known=legacy)
        self.assertEqual([new.title for new in incoming], TITLES)   # 展示题名带标点
        for new, old in zip(incoming, legacy):
            with self.subTest(key=old.zotero_key):
                self.assertEqual(normalize_title(new.title), old.title)  # 匹配键同旧题名
                self.assertEqual(new.zotero_key, old.zotero_key)
                self.assertEqual(new.content_hash, old.content_hash)

    def test_adopted_record_rehashes_to_the_library_hash(self):
        # 缺年份的稀疏重导经内容哈希层沿用库内键：沿用后重算的内容哈希须等于
        # 库内哈希——入库题名带标点后直接拿它入哈希会算出另一个摘要
        title, author, year = _distinct_rows()[0]
        full = self.root / "full.csv"
        _write_csv(full, [(title, author, year)])
        sparse = self.root / "sparse.csv"
        _write_csv(sparse, [(title, author, None)])
        library = parse_file(full)
        incoming = parse_file(sparse)
        self.assertEqual(library[0].title, "Title (P001)")
        self.assertNotEqual(incoming[0].zotero_key, library[0].zotero_key)
        pairs = find_duplicates(incoming)[1]
        stabilize_conflicting_keys(incoming, pairs.exact_pairs, known=library)
        self.assertEqual(incoming[0].zotero_key, library[0].zotero_key)
        self.assertEqual(incoming[0].content_hash, library[0].content_hash)
        self.assertEqual(incoming[0].title, "Title (P001)")

    def test_disambiguation_suffix_ignores_title_form(self):
        rows = _distinct_rows()[:2]
        path = self.root / "keys.ris"
        _write_ris(path, rows)
        legacy = self._legacy_shaped(parse_file(path))
        for new, old in zip(parse_file(path), legacy):
            with self.subTest(key=old.zotero_key):
                self.assertNotEqual(new.title, old.title)
                self.assertEqual(_disambiguation_key("K", new, set(), {}),
                                 _disambiguation_key("K", old, set(), {}))

    def test_dedup_decisions_and_title_groups_are_independent_of_title_form(self):
        path = self.root / "same.ris"
        _write_ris(path, SAME_TITLE_ROWS, prefix="s")
        new = parse_file(path)
        legacy = self._legacy_shaped(new)
        self.assertNotEqual([a.title for a in new], [a.title for a in legacy])

        def decisions(articles):
            _, report = find_duplicates(articles)
            return (sorted((p.method, p.kept_key, p.dup_key) for p in report.exact_pairs),
                    sorted((p.method, p.kept_key, p.dup_key) for p in report.fuzzy_pairs),
                    sorted((p.method, p.kept_key, p.dup_key)
                           for p in report.key_conflict_pairs))

        self.assertEqual(decisions(new), decisions(legacy))
        self.assertEqual(
            [[a.zotero_key for a in g] for g in find_title_candidate_groups(new)],
            [[a.zotero_key for a in g] for g in find_title_candidate_groups(legacy)])

    def test_same_document_from_two_sources_is_matched_and_keeps_both_titles(self):
        title = "[Efficacy of feedback] A trial (RCT)"
        ris = self.root / "src-a.ris"
        _write_ris(ris, [(title, "Doe, J", 2020)], prefix="two")
        csv_path = self.root / "src-b.csv"
        with open(csv_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["Title", "Author", "Publication Year", "DOI"])
            writer.writerow([title, "Doe, J", "2020", "10.5555/two.1"])
        batch = parse_file(ris) + parse_file(csv_path)
        self.assertEqual([a.title for a in batch], [title, title])
        _, report = find_duplicates(batch)
        self.assertEqual([(p.method, p.dup_key) for p in report.exact_pairs],
                         [("exact_doi", batch[1].zotero_key)])


class ExportTitleTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_keeps_titles_verbatim_and_reimports_as_the_same_records(self):
        source = self.root / "distinct.ris"
        _write_ris(source, _distinct_rows(), prefix="e")
        imported = parse_file(source)
        db = self.root / "lib.db"
        db_mod.init_db(db)
        db_mod.upsert_articles(db, imported, [])
        for art in imported:
            db_mod.save_decision(db, art.zotero_key, "include")
        out = self.root / "included.ris"
        export_mod.export_articles_ris(db, out)
        self.assertEqual(_ti_lines(out), TITLES)

        again = parse_file(out)
        self.assertEqual([a.title for a in again], TITLES)
        self.assertEqual([(a.zotero_key, a.content_hash) for a in again],
                         [(a.zotero_key, a.content_hash) for a in imported])
        stored = {a.zotero_key: a.title for a in db_mod.list_articles(db)}
        self.assertEqual([stored[a.zotero_key] for a in imported], TITLES)


class OnlineSearchTitleTests(unittest.TestCase):

    def test_eric_record_keeps_source_title_punctuation(self):
        from custom_backend import eric_search_api as eric
        record = eric.doc_to_article({
            "id": "EJ999999", "title": "Feedback loops (review) [open]",
            "author": ["Doe, J"], "publicationdateyear": "2021"})
        self.assertEqual(record["title"], "Feedback loops (review) [open]")
        ris = eric.articles_to_ris([record])
        self.assertIn("TI  - Feedback loops (review) [open]", ris.splitlines())
        # 虚拟 RIS 走导入管线后：题名带标点，内容哈希按剥标点的题名
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "eric.ris"
            path.write_text(ris, encoding="utf-8")
            (art,) = parse_file(path)
        self.assertEqual(art.title, "Feedback loops (review) [open]")
        self.assertEqual(art.content_hash,
                         compute_content_hash(art.doi, "Feedback loops (review) [open"))

    def test_pubmed_record_keeps_source_title_punctuation(self):
        from custom_backend import living_review_plugin as plugin
        medline = ("PMID- 1\nTI  - Is feedback effective? [randomized]\nAU  - Doe J\n"
                   "DP  - 2020\nTA - J Fixtures\nER  - \n\n")
        (record,) = plugin.parse_medline_records(medline)
        self.assertEqual(record["title"], "Is feedback effective? [randomized]")


class GenericTitleGuardTests(unittest.TestCase):
    """通用/过短题名判据（批量确认资格）对带标点的入库题名仍按剥标点口径比较。"""

    def test_bracketed_generic_title_is_still_generic(self):
        from coscreen import review_imports as store
        from custom_backend import import_review_actions as actions
        plain = {"title": "Editorial", "authors": "Smith, J", "year": 2020}
        bracketed = {"title": "[Editorial]", "authors": "Smith, J", "year": 2020}
        self.assertEqual(actions.identity_key({"article": plain}),
                         actions.identity_key({"article": bracketed}))
        self.assertTrue(store.is_generic_title(actions.identity_key({"article": bracketed})[0]))
        candidate = {"kind": "title", "status": "pending", "members": [
            {"article": plain, "ref_type": "active"},
            {"article": bracketed, "ref_type": "imported"}]}
        self.assertEqual(actions.bulk_eligibility(candidate), (False, "generic_title"))


if __name__ == "__main__":
    unittest.main()
