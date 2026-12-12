"""Extended PRISMA flow figure: per-box values, equation closure, unknown
display, mapping lines, per-reason rows and the four output channels.

Every expected value below is hand-computed and written as a Python literal;
no fixture outside the repository is read. Figures are derived through the
product entry points (``prisma_counts_from_cells`` + ``prisma_flow_svg``),
exactly as the export route and the manuscript build them. The extended layout
is requested explicitly here (``layout="extended"``); the compact four-box
figure is the default (see ``test_prisma_figure_options.py`` for the options).
"""

from __future__ import annotations

import io
import re
import unittest
import xml.etree.ElementTree as ET

from coscreen import manuscript_builder as mb
from custom_backend import figure_exports


def cell(cell_id, value, issue_codes=None):
    entry = {"cell_id": cell_id, "value": value}
    if issue_codes:
        entry["issue_codes"] = list(issue_codes)
    return entry


def pairs(*items):
    return [cell(cell_id, value) for cell_id, value in items]


# ---------------------------------------------------------------------------
# 七种快照形态（cells + fields + issues 全部内嵌，数值手算）
# ---------------------------------------------------------------------------

#: A：多报告对应同一研究（9 份报告 / 8 项研究）
CELLS_A = pairs(
    ("records_identified.db_registry", 13),
    ("records_identified.other_sources", 0),
    ("records_identified.unclassified", 0),
    ("duplicates_removed.db_registry", 0),
    ("duplicates_removed.other_sources", 0),
    ("records_screened.db_registry", 13),
    ("records_screened.other_sources", 0),
    ("records_excluded_screening.db_registry", 1),
    ("records_excluded_screening.other_sources", 0),
    ("reports_sought.db_registry", 12),
    ("reports_sought.other_sources", 0),
    ("reports_not_retrieved.db_registry", 0),
    ("reports_not_retrieved.other_sources", 0),
    ("reports_assessed.db_registry", 12),
    ("reports_assessed.other_sources", 0),
    ("reports_excluded_fulltext.db_registry", 3),
    ("reports_excluded_fulltext.other_sources", 0),
    ("included_reports.all", 9),
    ("included_studies.all", 8),
)
FIELDS_A = {
    "identified_rows_db": [{"name": "PubMed", "n": 13}],
    "screening_exclusion_reasons": [{"reason": "Irrelevant population", "n": 1}],
    "exclusion_reasons_db": [{"reason": "Wrong study design", "n": 2},
                             {"reason": "Wrong population", "n": 1}],
}

#: B：与 A 同批报告，但一一对应（9 / 9）
CELLS_B = [dict(entry) for entry in CELLS_A]
for entry in CELLS_B:
    if entry["cell_id"] == "included_studies.all":
        entry["value"] = 9

#: C：有未取得全文的报告（存储格 13 / 4，等式在已知值之间不闭合）
CELLS_C = pairs(
    ("records_identified.db_registry", 14),
    ("records_identified.other_sources", 0),
    ("records_identified.unclassified", 0),
    ("duplicates_removed.db_registry", 0),
    ("duplicates_removed.other_sources", 0),
    ("records_screened.db_registry", 14),
    ("records_screened.other_sources", 0),
    ("records_excluded_screening.db_registry", 1),
    ("records_excluded_screening.other_sources", 0),
    ("reports_sought.db_registry", 13),
    ("reports_sought.other_sources", 0),
    ("reports_not_retrieved.db_registry", 1),
    ("reports_not_retrieved.other_sources", 0),
    ("reports_assessed.db_registry", 13),
    ("reports_assessed.other_sources", 0),
    ("reports_excluded_fulltext.db_registry", 4),
    ("reports_excluded_fulltext.other_sources", 0),
    ("included_reports.all", 9),
    ("included_studies.all", 8),
)
FIELDS_C = {
    "identified_rows_db": [{"name": "PubMed", "n": 14}],
    "screening_exclusion_reasons": [{"reason": "Irrelevant population", "n": 1}],
    "exclusion_reasons_db": [{"reason": "Wrong study design", "n": 2},
                             {"reason": "Wrong population", "n": 1},
                             {"reason": "Full text not retrieved", "n": 1}],
}

#: D：没有拟获取（未取得全文格为 null，带 not_retrieved_not_applicable 标记）
CELLS_D = pairs(
    ("records_identified.db_registry", 5),
    ("records_identified.other_sources", 0),
    ("records_identified.unclassified", 0),
    ("duplicates_removed.db_registry", 0),
    ("duplicates_removed.other_sources", 0),
    ("records_screened.db_registry", 5),
    ("records_screened.other_sources", 0),
    ("records_excluded_screening.db_registry", 5),
    ("records_excluded_screening.other_sources", 0),
    ("reports_sought.db_registry", 0),
    ("reports_sought.other_sources", 0),
    ("reports_assessed.db_registry", 0),
    ("reports_assessed.other_sources", 0),
    ("reports_excluded_fulltext.db_registry", 0),
    ("reports_excluded_fulltext.other_sources", 0),
    ("included_reports.all", 0),
    ("included_studies.all", 0),
) + [cell("reports_not_retrieved.db_registry", None,
          issue_codes=["not_retrieved_not_applicable"])]
FIELDS_D = {
    "identified_rows_db": [{"name": "PubMed", "n": 5}],
    "screening_exclusion_reasons": [{"reason": "Wrong study design", "n": 3},
                                    {"reason": "Irrelevant population", "n": 2}],
    "exclusion_reasons_db": [],
}

#: E：双路径（数据库 7 + 其他来源 3 份拟获取）
CELLS_E = pairs(
    ("records_identified.db_registry", 10),
    ("records_identified.other_sources", 4),
    ("records_identified.unclassified", 0),
    ("duplicates_removed.db_registry", 2),
    ("duplicates_removed.other_sources", 1),
    ("records_screened.db_registry", 9),
    ("records_screened.other_sources", 4),
    ("records_excluded_screening.db_registry", 2),
    ("records_excluded_screening.other_sources", 1),
    ("reports_sought.db_registry", 7),
    ("reports_sought.other_sources", 3),
    ("reports_not_retrieved.db_registry", 1),
    ("reports_not_retrieved.other_sources", 0),
    ("reports_assessed.db_registry", 6),
    ("reports_assessed.other_sources", 3),
    ("reports_excluded_fulltext.db_registry", 2),
    ("reports_excluded_fulltext.other_sources", 1),
    ("included_reports.all", 6),
    ("included_studies.all", 4),
)
FIELDS_E = {
    "identified_rows_db": [{"name": "PubMed", "n": 10}],
    "identified_rows_other": [{"name": "Trial registries", "n": 4}],
    "screening_exclusion_reasons": [{"reason": "Irrelevant population", "n": 3}],
    "exclusion_reasons_db": [{"reason": "Wrong study design", "n": 2}],
    "exclusion_reasons_other": [{"reason": "Wrong outcome", "n": 1}],
}

#: G：纳入报告未与研究关联（草稿；研究数未知）
CELLS_G = pairs(
    ("records_identified.db_registry", 2),
    ("records_identified.other_sources", 0),
    ("records_identified.unclassified", 0),
    ("duplicates_removed.db_registry", 0),
    ("duplicates_removed.other_sources", 0),
    ("records_screened.db_registry", 2),
    ("records_screened.other_sources", 0),
    ("records_excluded_screening.db_registry", 0),
    ("records_excluded_screening.other_sources", 0),
    ("reports_sought.db_registry", 2),
    ("reports_sought.other_sources", 0),
    ("reports_not_retrieved.db_registry", 0),
    ("reports_not_retrieved.other_sources", 0),
    ("reports_assessed.db_registry", 2),
    ("reports_assessed.other_sources", 0),
    ("reports_excluded_fulltext.db_registry", 0),
    ("reports_excluded_fulltext.other_sources", 0),
    ("included_reports.all", 2),
) + [cell("included_studies.all", None,
          issue_codes=["included_study_pending_confirmation"])]
FIELDS_G = {"identified_rows_db": [{"name": "PubMed", "n": 2}]}
ISSUES_G = [{"code": "included_study_pending_confirmation", "params": {"count": 2}}]

#: L：旧快照缺格缺字段（未取得全文与纳入研究数未知，全文排除无理由记录）
CELLS_L = pairs(
    ("records_identified.db_registry", 13),
    ("records_identified.other_sources", 0),
    ("records_identified.unclassified", 0),
    ("duplicates_removed.db_registry", 0),
    ("duplicates_removed.other_sources", 0),
    ("records_screened.db_registry", 13),
    ("records_screened.other_sources", 0),
    ("records_excluded_screening.db_registry", 1),
    ("records_excluded_screening.other_sources", 0),
    ("reports_sought.db_registry", 12),
    ("reports_sought.other_sources", 0),
    ("reports_assessed.db_registry", 12),
    ("reports_assessed.other_sources", 0),
    ("reports_excluded_fulltext.db_registry", 3),
    ("reports_excluded_fulltext.other_sources", 0),
    ("included_reports.all", 9),
)
FIELDS_L = {"identified_rows_db": [{"name": "PubMed", "n": 13}],
            "screening_exclusion_reasons": [{"reason": "Irrelevant population", "n": 1}]}


def figure_counts(cells, fields=None, issues=None):
    return mb.prisma_counts_from_cells(cells, fields, issues)


def figure_svg(cells, fields=None, issues=None, lang="en", draft_status=None,
               layout="extended"):
    return mb.prisma_flow_svg(figure_counts(cells, fields, issues),
                              draft_status=draft_status, lang=lang, layout=layout)


def figure_texts(svg):
    return [item.strip() for item in re.findall(r"<text[^>]*>([^<]*)</text>", svg)]


def value_for(texts, label):
    """标签框的 ``n = X`` 值（标签与值之间允许有逐路径小字行）。"""
    for index, item in enumerate(texts):
        if item == label:
            for follow in texts[index + 1:]:
                if follow.startswith("n = "):
                    return follow[len("n = "):].strip()
            break
    raise AssertionError(f"label {label!r} not found in figure")


class BoxValueTests(unittest.TestCase):
    """7 种快照形态 × 2 种语言：逐框文字等于手算值；未知/不适用为破折号加注。"""

    def assert_case(self, cells, fields, issues, expected, lang):
        """``expected``: {图上标签: 期望值字符串}（全部手算）。"""
        svg = figure_svg(cells, fields, issues, lang=lang)
        texts = figure_texts(svg)
        for label, value in expected.items():
            self.assertEqual(value_for(texts, label), value, (label, lang))

    def test_case_multi_report_per_study(self):
        """A：多报告对应同一研究（9 份报告 / 8 项研究）；映射行写「多对一」；等式闭合（无注记）。"""
        for lang, expected in (
            ("en", {"Records identified from databases/registers": "13",
                    "Records after duplicates removed": "13",
                    "Records screened": "13", "Records excluded at screening": "1",
                    "Reports sought for retrieval": "12", "Reports not retrieved": "0",
                    "Reports assessed for eligibility": "12",
                    "Reports excluded at second stage": "3",
                    "Reports included": "9", "Studies included": "8"}),
            ("zh-CN", {"从数据库/注册库识别的记录": "13", "去除重复后的记录": "13",
                       "筛选的记录": "13", "初筛排除的记录": "1",
                       "拟获取的报告": "12", "未取得全文的报告": "0",
                       "评估的报告": "12", "全文阶段排除的报告": "3",
                       "纳入的报告": "9", "纳入综述的研究": "8"}),
        ):
            self.assert_case(CELLS_A, FIELDS_A, None, expected, lang)
            svg = figure_svg(CELLS_A, FIELDS_A, lang=lang)
            texts = figure_texts(svg)
            mapping = ("9 reports correspond to 8 studies" if lang == "en"
                       else "9 份报告对应 8 项研究")
            self.assertIn(mapping, texts, lang)
            # 评估框下的公式小注（等式语义是减法，不是加法）。
            self.assertIn("full-text reports = sought - not retrieved" if lang == "en"
                          else "全文报告数 = 拟获取 - 未取得全文", svg, lang)
            self.assertNotIn("stored cells do not close", svg, lang)
            self.assertNotIn("存储格不满足等式", svg, lang)
            # 逐条理由逐字出现，且求和等于框：初筛 1 = 1；全文 2 + 1 = 3。
            self.assertIn("Irrelevant population: n = 1", svg)
            self.assertIn("Wrong study design: n = 2", svg)
            self.assertIn("Wrong population: n = 1", svg)
            self.assertEqual(1, figure_counts(CELLS_A, FIELDS_A)["records_excluded"])
            self.assertEqual(2 + 1,
                             figure_counts(CELLS_A, FIELDS_A)["reports_excluded_fulltext"])

    def test_case_one_report_per_study(self):
        """B：同一批报告各自成研究（9 / 9），映射行改写「一一对应」。"""
        for lang, one in (("en", "each report corresponds to its own study"),
                          ("zh-CN", "每份报告对应一项研究")):
            texts = figure_texts(figure_svg(CELLS_B, FIELDS_A, lang=lang))
            self.assertEqual(value_for(texts, "Reports included" if lang == "en"
                                       else "纳入的报告"), "9", lang)
            self.assertEqual(value_for(texts, "Studies included" if lang == "en"
                                       else "纳入综述的研究"), "9", lang)
            self.assertIn(one, texts, lang)
            self.assertNotIn("9 reports correspond to 9 studies", texts)

    def test_one_report_is_said_in_the_singular_in_english(self):
        """1 份报告对应 2 项研究：英文名词用单数（``1 report corresponds``）。"""
        counts = {**figure_counts(CELLS_B, FIELDS_A), "records_included": 1, "included_studies": 2}
        texts = figure_texts(mb.prisma_flow_svg(counts, lang="en", layout="extended"))
        self.assertIn("1 report corresponds to 2 studies", texts)
        self.assertEqual([], [item for item in texts if "1 reports" in item], texts)
        self.assertIn("1 份报告对应 2 项研究",
                      figure_texts(mb.prisma_flow_svg(counts, lang="zh-CN", layout="extended")))

    def test_case_not_retrieved_draws_stored_cells_with_a_note(self):
        """C：存储格 13/4 照画；「评估 = 拟获取 − 未取得全文」不闭合 → 注记说明。"""
        for lang, markers in (
            ("en", {"assessed": "13",
                    "note": "stored cells do not close",
                    "expr": "reports assessed = reports sought - reports not retrieved",
                    "values": "12 vs 13"}),
            ("zh-CN", {"assessed": "13",
                       "note": "存储格不满足等式",
                       "expr": "评估的报告 = 拟获取 - 未取得全文",
                       "values": "12 ≠ 13"}),
        ):
            svg = figure_svg(CELLS_C, FIELDS_C, lang=lang)
            texts = figure_texts(svg)
            self.assertEqual(value_for(texts, "Reports sought for retrieval"
                                       if lang == "en" else "拟获取的报告"), "13", lang)
            self.assertEqual(value_for(texts, "Reports assessed for eligibility"
                                       if lang == "en" else "评估的报告"),
                             markers["assessed"], lang)
            self.assertIn(markers["note"], svg, lang)
            self.assertIn(markers["expr"], svg, lang)
            self.assertIn(markers["values"], svg, lang)
            # 「未取得全文」是否记作排除理由属于待裁定的记账规则；图只画存储
            # 格与理由字段，所以不预设该行出现与否——出现则逐字等于存储值，
            # 框总数恒为存储格 4（2 + 1 + 1，手算）。
            shown = [item for item in texts
                     if item.startswith("Full text not retrieved")]
            self.assertIn(shown, [[], ["Full text not retrieved: n = 1"]], lang)
            self.assertIn("Wrong study design: n = 2", svg, lang)
            self.assertIn("Wrong population: n = 1", svg, lang)

    def test_case_nothing_sought_is_not_applicable(self):
        """D：没有拟获取 → 未取得全文框为「—」加「不适用」，绝不画 0 未知。"""
        for lang, expected in (
            ("en", {"dash": "n = —", "note": "not applicable: no report was sought",
                    "sought": "0", "reports": "0", "studies": "0"}),
            ("zh-CN", {"dash": "n = —", "note": "不适用：没有拟获取的报告",
                       "sought": "0", "reports": "0", "studies": "0"}),
        ):
            svg = figure_svg(CELLS_D, FIELDS_D, lang=lang)
            texts = figure_texts(svg)
            self.assertEqual(value_for(texts, "Reports not retrieved" if lang == "en"
                                       else "未取得全文的报告"), "—", lang)
            self.assertIn(expected["note"], svg, lang)
            self.assertEqual(value_for(texts, "Reports sought for retrieval"
                                       if lang == "en" else "拟获取的报告"),
                             expected["sought"], lang)
            self.assertEqual(value_for(texts, "Reports included" if lang == "en"
                                       else "纳入的报告"), expected["reports"], lang)
            self.assertEqual(value_for(texts, "Studies included" if lang == "en"
                                       else "纳入综述的研究"), expected["studies"], lang)
            self.assertNotIn("存储格不满足等式", svg)

    def test_case_two_pathways_show_both_lines(self):
        """E：双路径逐段拆分行（拟获取 7 + 3；筛选 9 + 4）与闭合等式。"""
        for lang, sought_line, screened_line in (
            ("en", "databases/registers 7 · other sources 3",
             "databases/registers 9 · other sources 4"),
            ("zh-CN", "数据库/注册库 7 · 其他来源 3",
             "数据库/注册库 9 · 其他来源 4"),
        ):
            svg = figure_svg(CELLS_E, FIELDS_E, lang=lang)
            texts = figure_texts(svg)
            self.assertIn(sought_line, texts, lang)
            self.assertIn(screened_line, texts, lang)
            self.assertIn("Trial registries: n = 4", svg, lang)
            self.assertIn("Wrong outcome: n = 1", svg, lang)
            self.assertEqual(value_for(texts, "Reports assessed for eligibility"
                                       if lang == "en" else "评估的报告"), "9", lang)
            self.assertNotIn("stored cells do not close", svg, lang)
            self.assertNotIn("存储格不满足等式", svg, lang)

    def test_case_study_link_pending_is_draft_with_dash(self):
        """G：纳入报告未关联研究 → 研究数「—」+ 归组注记 + 草稿行。"""
        for lang, expected in (
            ("en", {"pending": "Grouping pending: 2 included report(s) are not "
                                 "linked to a study yet.",
                    "draft": "DRAFT — counts not verified (review_status: draft)."}),
            ("zh-CN", {"pending": "归组待确认：2 份纳入报告尚未与研究关联。",
                       "draft": "草稿 — 数字未经核对（review_status: draft）。"}),
        ):
            svg = figure_svg(CELLS_G, FIELDS_G, ISSUES_G, lang=lang,
                             draft_status="draft")
            texts = figure_texts(svg)
            self.assertEqual(value_for(texts, "Studies included" if lang == "en"
                                       else "纳入综述的研究"), "—", lang)
            self.assertIn(expected["pending"], svg, lang)
            self.assertIn(expected["draft"], svg, lang)

    def test_case_legacy_snapshot_draws_dashes_with_notes(self):
        """L：旧快照缺格 → 未取得全文/研究数「—」加「未记录」注记；排除无理由注明。"""
        for lang, expected in (
            ("en", {"nr_note": "not recorded in this snapshot",
                    "studies_note": "Studies included: not recorded in this snapshot.",
                    "reasons": "exclusion reasons not recorded"}),
            ("zh-CN", {"nr_note": "该快照未记录",
                       "studies_note": "纳入研究数：该快照未记录。",
                       "reasons": "未记录排除理由"}),
        ):
            svg = figure_svg(CELLS_L, FIELDS_L, lang=lang)
            texts = figure_texts(svg)
            self.assertEqual(value_for(texts, "Reports not retrieved" if lang == "en"
                                       else "未取得全文的报告"), "—", lang)
            self.assertEqual(value_for(texts, "Studies included" if lang == "en"
                                       else "纳入综述的研究"), "—", lang)
            self.assertIn(expected["nr_note"], svg, lang)
            self.assertIn(expected["studies_note"], svg, lang)
            self.assertIn(expected["reasons"], svg, lang)

    def test_unsupported_language_is_rejected(self):
        with self.assertRaises(ValueError):
            figure_svg(CELLS_A, FIELDS_A, lang="fr")

    def test_default_layout_is_compact(self):
        """不指定版式时是紧凑四框图：扩展版式（逐路径行、逐条理由）必须显式选择。"""
        svg = mb.prisma_flow_svg(figure_counts(CELLS_A, FIELDS_A))
        self.assertIn('width="800"', svg)
        texts = figure_texts(svg)
        self.assertIn("Reports assessed at second stage", texts)
        self.assertNotIn("Reports sought for retrieval", texts)
        self.assertNotIn("Irrelevant population", texts)
        self.assertEqual(svg, figure_svg(CELLS_A, FIELDS_A, layout="compact"))

    def test_long_cjk_reason_row_is_shown_on_two_lines_and_cut_only_beyond(self):
        """很长的中文理由折成两行显示（CJK 字形计 2 单位），两行都放不下的才在
        第二行末尾截断加省略号；每行都不溢出侧框。"""
        cells = pairs(
            ("records_identified.db_registry", 4),
            ("records_identified.other_sources", 0),
            ("records_identified.unclassified", 0),
            ("duplicates_removed.db_registry", 0),
            ("duplicates_removed.other_sources", 0),
            ("records_screened.db_registry", 4),
            ("records_screened.other_sources", 0),
            ("records_excluded_screening.db_registry", 3),
            ("records_excluded_screening.other_sources", 0),
            ("reports_sought.db_registry", 1),
            ("reports_sought.other_sources", 0),
            ("reports_not_retrieved.db_registry", 0),
            ("reports_not_retrieved.other_sources", 0),
            ("reports_assessed.db_registry", 1),
            ("reports_assessed.other_sources", 0),
            ("reports_excluded_fulltext.db_registry", 0),
            ("reports_excluded_fulltext.other_sources", 0),
            ("included_reports.all", 1),
            ("included_studies.all", 1),
        )
        phrase = "纳入后经复核发现主要结局指标无法由原始文献还原"
        for name, reason, count, cut in (
                ("three lines", phrase * 6, 2, True),
                ("one and a half lines", phrase * 3, 2, False),
                ("just over one line", phrase + "：结果", 1, False)):
            with self.subTest(reason=name):
                fields = {"screening_exclusion_reasons": [
                    {"reason": reason, "n": count},
                    {"reason": "Irrelevant population", "n": 3 - count}],
                    "identified_rows_db": [{"name": "PubMed", "n": 4}]}
                svg = figure_svg(cells, fields)
                texts = figure_texts(svg)
                # 理由行求和等于框（2 + 1 = 3，手算）；短理由逐字保留。
                self.assertEqual(value_for(texts, "Records excluded at screening"), "3")
                self.assertIn("Irrelevant population: n = %d" % (3 - count), texts)
                # The reason occupies one or two neighbouring lines, then the
                # next reason follows.
                expected = 2 if len(reason) > 40 else 1
                start = next(i for i, item in enumerate(texts)
                             if item.startswith(phrase[:10]))
                rows = texts[start:start + expected]
                self.assertEqual("Irrelevant population: n = %d" % (3 - count),
                                 texts[start + expected], texts[start:start + 3])
                self.assertEqual(cut, rows[-1].endswith("…"), rows)
                shown = "".join(rows)
                self.assertTrue(shown.startswith(reason[:len(shown) - 1]))
                if not cut:
                    self.assertTrue(shown.endswith(": n = %d" % count), rows)
                # The side box grows by one line (18 px) per extra reason line:
                # label, count, the reason lines, the short reason,
                # removed-before-screening, count.
                side_boxes = re.findall(
                    r'<rect x="540.0" y="[\d.]+" width="460.0" height="([\d.]+)"', svg)
                self.assertIn("%.1f" % (18 * (5 + expected) + 14), side_boxes[1])
                # 每条 10px 行的显示宽度都落在侧框预算内（CJK 计 2 单位，上限 80）。
                size10 = re.findall(r'<text[^>]*font-size="10"[^>]*>([^<]*)</text>', svg)
                self.assertTrue(size10)
                for item in size10:
                    self.assertLessEqual(mb._prisma_flow_units(item), 80, item)


class EquationClosureTests(unittest.TestCase):
    """图内等式：已知值逐一手算核验（拟获取/评估/纳入三条）。"""

    def test_case_a_equations_close_by_hand(self):
        counts = figure_counts(CELLS_A, FIELDS_A)
        self.assertEqual(counts["reports_sought"],
                         counts["records_screened"] - counts["records_excluded"])
        self.assertEqual(counts["reports_assessed"],
                         counts["reports_sought"] - counts["reports_not_retrieved"])
        self.assertEqual(counts["records_included"],
                         counts["reports_assessed"] - counts["reports_excluded_fulltext"])
        self.assertEqual(counts["identified_after_duplicates"],
                         counts["identified"] - counts["duplicates_removed"])

    def test_case_c_sought_side_closes_but_assessed_side_does_not(self):
        counts = figure_counts(CELLS_C, FIELDS_C)
        self.assertEqual(counts["reports_sought"],
                         counts["records_screened"] - counts["records_excluded"])
        self.assertNotEqual(counts["reports_assessed"],
                            counts["reports_sought"] - counts["reports_not_retrieved"])
        # 存储格不改数：评估仍画存储值 13，不闭合由注记说明（见 BoxValueTests）。


class OutputChannelTests(unittest.TestCase):
    """四条输出通道：SVG 文本、PNG、PDF 文本层、Word 内嵌图。"""

    SVG = None

    @classmethod
    def setUpClass(cls):
        cls.SVG = figure_svg(CELLS_A, FIELDS_A)

    def test_svg_is_well_formed_xml_with_title(self):
        root = ET.fromstring(self.SVG)
        texts = [el.text for el in root.iter() if el.tag.endswith("text")]
        self.assertIn("PRISMA 2020 study flow", texts)

    def test_png_decodes_with_requested_width(self):
        from PIL import Image
        png = mb.svg_to_png(self.SVG, 1040)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size[0], 1040)
            self.assertGreater(image.size[1], 400)

    def test_pdf_text_layer_carries_labels_and_numbers(self):
        from pypdf import PdfReader
        pdf = figure_exports._svg_to_pdf(self.SVG)
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        self.assertIn("Reports assessed for eligibility", text)
        self.assertIn("Reports included", text)
        self.assertIn("12", text)
        self.assertIn("Irrelevant population", text)

    def test_word_manuscript_embeds_the_figure(self):
        """稿件显式选扩展版式时，Word 内嵌的是扩展图。"""
        from docx import Document
        data = {"prisma_cells": CELLS_A, "prisma_fields": FIELDS_A,
                "figure_layout": "extended"}
        manuscript = mb.build_manuscript(data, sections=["results_flow"],
                                         include_figures=True)
        self.assertIn("Irrelevant population: n = 1",
                      manuscript["sections"][0]["figure"]["svg"])
        doc = Document(io.BytesIO(mb.render_docx(manuscript)))
        self.assertGreaterEqual(len(doc.inline_shapes), 1)


if __name__ == "__main__":
    unittest.main()
