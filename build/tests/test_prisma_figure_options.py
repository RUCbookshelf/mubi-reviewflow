# -*- coding: utf-8 -*-
"""PRISMA flow figure: compact by default; extended layout and language as options.

The compact four-box figure is the default of the figure route and of the
manuscript again. The extended layout is requested with ``layout=extended`` /
``figure_layout=extended``; the figure language with ``lang`` / ``figure_lang``
and falls back to English when it is not available, which the response headers
say (``X-ReviewFlow-Figure-Language``, ``X-ReviewFlow-Figure-Layout``,
``X-ReviewFlow-Figure-Language-Fallback``). Chinese is available for the
conversions only on a machine that has a font for it; where there is none the
downloads and the Word figure are English instead of empty boxes.

``fixtures/prisma-flow/`` holds stored figures: ``cases.json`` lists the
counting inputs (they come from the manuscript builder of commit a926bd8,
before the extended layout existed) and ``<case>.svg`` is the compact figure
drawn for them. The stored figures were redrawn when the note moved below the
last box (canvas 14 px taller). The compact English figure must stay
byte-identical to them.

All data is synthetic and built through the product API. Run:
``pytest build/tests/test_prisma_figure_options.py -q``.
"""
from __future__ import annotations

import base64
import gc
import io
import json
import os
import re
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from coscreen import manuscript_builder as mb

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "prisma-flow"
GOLDEN_CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))["cases"]

_CLIENTS = ExitStack()
_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_figure_options_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import figure_exports  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402

#: Chinese is drawn in the conversions only where the machine has a font for it.
CHINESE_DRAWABLE = mb.figure_language_drawable("zh-CN")
NO_CHINESE_FONT = "no font with Chinese characters on this machine"


def tearDownModule():
    try:
        _CLIENTS.close()
    finally:
        _FIXTURE.cleanup()


def texts_of(svg: str) -> list[str]:
    return [item.strip() for item in re.findall(r"<text[^>]*>([^<]*)</text>", svg)]


def value_after(texts: list[str], label: str) -> str:
    for index, item in enumerate(texts):
        if item == label:
            return texts[index + 1]
    raise AssertionError("label %r not found in figure" % label)


def case_counts(case: dict) -> dict:
    """The counts of one golden case, derived the way the product derives them."""
    if "counts" in case:
        return dict(case["counts"])
    return mb.prisma_counts_from_cells(case["cells"])


# ---------------------------------------------------------------------------
# Builder: default layout and byte-identity with the stored figures
# ---------------------------------------------------------------------------

class CompactGoldenTests(unittest.TestCase):
    """The English compact figure is byte-identical to the stored figures."""

    def test_compact_figure_matches_the_stored_figures_byte_for_byte(self):
        self.assertGreaterEqual(len(GOLDEN_CASES), 5)
        for case in GOLDEN_CASES:
            with self.subTest(case=case["name"]):
                expected = (FIXTURES / (case["name"] + ".svg")).read_bytes()
                svg = mb.prisma_flow_svg(case_counts(case),
                                         draft_status=case["draft_status"])
                self.assertEqual(expected, svg.encode("utf-8"))

    def test_the_note_is_below_the_last_box_in_both_languages(self):
        """The note used to sit on the lower border of the last box."""
        for lang in ("en", "zh-CN"):
            for case in GOLDEN_CASES:
                with self.subTest(lang=lang, case=case["name"]):
                    root = ET.fromstring(mb.prisma_flow_svg(
                        case_counts(case), draft_status=case["draft_status"], lang=lang))
                    tag = "{http://www.w3.org/2000/svg}"
                    texts = [float(item.get("y")) for item in root.iter(tag + "text")]
                    bottoms = [float(item.get("y")) + float(item.get("height"))
                               for item in root.iter(tag + "rect")]
                    note = texts[-2] if case["draft_status"] else texts[-1]
                    self.assertGreaterEqual(note - max(bottoms), 11)
                    # The last line keeps its 8 px above the lower edge.
                    self.assertEqual(float(root.get("height")) - 8, texts[-1])

    def test_the_canvas_is_14_px_taller_than_the_boxes_need(self):
        for case in GOLDEN_CASES:
            with self.subTest(case=case["name"]):
                stored = ET.fromstring((FIXTURES / (case["name"] + ".svg")).read_bytes())
                # Main-column boxes only; the side boxes stand between two of them.
                rows = sum(1 for item in stored.iter("{http://www.w3.org/2000/svg}rect")
                           if item.get("x") == "80.0")
                self.assertEqual(52 * rows + 46 * (rows - 1) + 40
                                 + (18 if case["draft_status"] else 0) + 14,
                                 int(stored.get("height")))

    def test_default_layout_is_compact_for_every_counts_shape(self):
        for case in GOLDEN_CASES:
            with self.subTest(case=case["name"]):
                counts = case_counts(case)
                svg = mb.prisma_flow_svg(counts, draft_status=case["draft_status"])
                self.assertIn('width="800"', svg)
                self.assertNotIn("Reports sought for retrieval", svg)
                self.assertEqual(svg, mb.prisma_flow_svg(
                    counts, draft_status=case["draft_status"], layout="compact"))

    def test_cell_counts_of_the_extended_layout_do_not_leak_into_compact(self):
        """Counts derived today carry the per-pathway keys; the compact figure
        ignores them (that is why the golden cell cases still match)."""
        counts = case_counts(GOLDEN_CASES[0])
        self.assertIn("sought_db", counts)
        svg = mb.prisma_flow_svg(counts)
        self.assertNotIn("databases/registers", svg)
        self.assertEqual("n = 26", value_after(texts_of(svg),
                                               "Reports assessed at second stage"))

    def test_layout_must_be_known(self):
        for layout in ("fancy", "Compact", "", None, 1):
            with self.subTest(layout=layout):
                with self.assertRaises(ValueError):
                    mb.prisma_flow_svg(case_counts(GOLDEN_CASES[0]), layout=layout)


class ExtendedDispatchTests(unittest.TestCase):
    """``layout="extended"`` keeps the dispatch of the extended layout."""

    BY_NAME = {case["name"]: case for case in GOLDEN_CASES}

    def test_extended_layout_draws_the_extended_figure_for_cell_counts(self):
        counts = case_counts(self.BY_NAME["cells-stage2"])
        texts = texts_of(mb.prisma_flow_svg(counts, layout="extended"))
        self.assertEqual("n = 26", value_after(texts, "Reports assessed for eligibility"))
        self.assertEqual("n = 28", value_after(texts, "Reports sought for retrieval"))
        self.assertIn("PRISMA 2020 study flow", texts)

    def test_legacy_counts_without_stage_two_draw_the_short_layout(self):
        counts = {"identified": 40, "duplicates_removed": 4, "records_screened": 36,
                  "records_excluded": 30, "records_included": 6, "stage2_assessed": 0,
                  "stage2_included": 6}
        texts = texts_of(mb.prisma_flow_svg(counts, layout="extended"))
        self.assertEqual("n = 6", value_after(texts, "Records included at title/abstract screening"))
        self.assertNotIn("Reports sought for retrieval", texts)

    def test_unresolved_identification_draws_the_screening_summary(self):
        counts = dict(self.BY_NAME["scoped-screening-only"]["counts"])
        for lang, title, screened in (("en", "Screening summary (identification pathways omitted)",
                                       "Records screened"),
                                      ("zh-CN", "筛选摘要（未显示识别来源路径）", "筛选的记录")):
            with self.subTest(lang=lang):
                texts = texts_of(mb.prisma_flow_svg(counts, layout="extended", lang=lang))
                self.assertEqual(title, texts[0])
                self.assertEqual("n = 45", value_after(texts, screened))

    def test_unsupported_language_is_rejected_by_the_builder(self):
        for layout in ("compact", "extended"):
            with self.subTest(layout=layout):
                with self.assertRaises(ValueError):
                    mb.prisma_flow_svg(case_counts(GOLDEN_CASES[0]), lang="fr", layout=layout)


# ---------------------------------------------------------------------------
# Figure language
# ---------------------------------------------------------------------------

class FigureLanguageTests(unittest.TestCase):
    """``resolve_figure_language``: requested tag -> (language, fell back)."""

    NOT_DRAWN = mock.patch.object(mb, "figure_language_drawable", return_value=False)

    def test_resolution_table(self):
        # Where the machine can draw Chinese; the other case is below.
        with mock.patch.object(mb, "figure_language_drawable", return_value=True):
            for requested, expected in (
                    (None, ("en", False)), ("", ("en", False)),
                    ("en", ("en", False)), ("EN", ("en", False)), ("en-GB", ("en", False)),
                    ("en_US", ("en", False)), ("zh", ("zh-CN", False)), ("zh-cn", ("zh-CN", False)),
                    ("ZH_cn", ("zh-CN", False)), ("zh-Hans", ("zh-CN", False)),
                    ("zh-SG", ("zh-CN", False)), ("zh-TW", ("zh-CN", False)),
                    ("zh-Hant", ("zh-CN", False)), ("zh-HK", ("zh-CN", False)),
                    ("zh-MO", ("zh-CN", False)),
                    ("fr", ("en", True)), ("ar", ("en", True)), ("ja", ("en", True)),
                    ("de-DE", ("en", True)), ("zh-Hant-TW", ("en", True)), ("english", ("en", True))):
                with self.subTest(requested=requested):
                    self.assertEqual(expected, mb.resolve_figure_language(requested))

    def test_chinese_falls_back_where_the_machine_cannot_draw_it(self):
        with self.NOT_DRAWN:
            for requested in ("zh", "zh-CN", "zh_TW"):
                with self.subTest(requested=requested):
                    self.assertEqual(("en", True), mb.resolve_figure_language(requested))
                    # The browser draws the SVG with its own fonts.
                    self.assertEqual(("zh-CN", False),
                                     mb.resolve_figure_language(requested, shown_by_browser=True))
            for requested in (None, "", "en", "fr"):
                with self.subTest(requested=requested):
                    self.assertEqual(mb.resolve_figure_language(requested, shown_by_browser=True),
                                     mb.resolve_figure_language(requested))

    def test_drawability_is_asked_with_every_character_of_the_language(self):
        from coscreen import svg_render
        characters = "".join(sorted({char for label in mb._PRISMA_FLOW_LABELS["zh-CN"].values()
                                     for char in label if ord(char) > 127}))
        self.assertGreater(len(characters), 100)
        with mock.patch.object(svg_render, "text_can_be_drawn",
                               side_effect=[False, True]) as asked:
            self.assertFalse(mb.figure_language_drawable("zh-CN"))
            self.assertTrue(mb.figure_language_drawable("zh-CN"))
        self.assertEqual([(characters,), (characters,)],
                         [call.args for call in asked.call_args_list])
        with mock.patch.object(svg_render, "text_can_be_drawn", return_value=True) as asked:
            self.assertTrue(mb.figure_language_drawable("en"))
        self.assertNotIn("研", asked.call_args.args[0])

    def test_resolved_languages_are_the_only_ones_the_builder_draws(self):
        self.assertEqual({"en", "zh-CN"}, set(mb._PRISMA_FLOW_LABELS))
        for drawable in (True, False):
            for requested in (None, "", "en", "zh_TW", "fr"):
                with mock.patch.object(mb, "figure_language_drawable", return_value=drawable):
                    language, _ = mb.resolve_figure_language(requested)
                self.assertIn(language, mb._PRISMA_FLOW_LABELS, (drawable, requested))


class CompactChineseTests(unittest.TestCase):
    """``lang="zh-CN"``: the compact figure in Chinese."""

    BY_NAME = {case["name"]: case for case in GOLDEN_CASES}
    NOTE = "数字取自本任务的筛选库；PRISMA 2020（Page 等，2021，BMJ 372:n71）。"

    def compact(self, name):
        case = self.BY_NAME[name]
        return texts_of(mb.prisma_flow_svg(case_counts(case),
                                           draft_status=case["draft_status"],
                                           lang="zh-CN"))

    def test_second_stage_counts(self):
        self.assertEqual([
            "PRISMA 2020 研究筛选流程图",
            "识别的记录", "n = 120",
            "去除重复后的记录", "n = 108",
            "筛选的记录", "n = 108",
            "第二阶段评估的报告", "n = 26",
            "第二阶段纳入的报告", "n = 17",
            "去除的重复记录", "n = 12",
            "初筛排除的记录", "n = 80",
            self.NOTE], self.compact("cells-stage2"))

    def test_no_second_stage_uses_the_title_abstract_label(self):
        self.assertEqual("n = 0", value_after(self.compact("cells-stage1"),
                                             "题录/摘要筛选阶段纳入的记录"))

    def test_draft_and_unconfirmed_source_types_reuse_the_shared_notes(self):
        self.assertEqual([
            *self.compact("cells-draft-unconfirmed")[:15],
            self.NOTE + "包含 3 条来源类型未确认的记录。",
            "草稿 — 数字未经核对（review_status: draft）。"
            "请在引用本图前冻结 PRISMA 快照。"], self.compact("cells-draft-unconfirmed"))

    def test_unknown_assessment_is_drawn_as_dash_and_recorded_label(self):
        texts = self.compact("cells-unknown-assessment")
        self.assertEqual("n = —", value_after(texts, "去除重复后的记录"))
        self.assertEqual("n = —", value_after(texts, "记录为纳入的记录"))
        self.assertTrue(texts[-1].startswith("草稿 — 数字未经核对（review_status: unknown）"),
                        texts[-1])

    def test_scoped_counts_use_the_database_register_wording(self):
        self.assertEqual(["PRISMA 2020 研究筛选流程图",
                          "从数据库/注册库识别的记录", "n = 200",
                          "数据库/注册库记录去除重复后", "n = 180",
                          "筛选的记录", "n = 180",
                          "第二阶段评估的报告", "n = 30",
                          "第二阶段纳入的报告", "n = 12",
                          "数据库/注册库的重复记录", "n = 20",
                          "初筛排除的记录", "n = 150",
                          self.NOTE], self.compact("scoped-complete"))

    def test_screening_summary_title_and_note_prefix(self):
        for name in ("scoped-screening-only", "scoped-other-sources"):
            with self.subTest(case=name):
                texts = self.compact(name)
                self.assertEqual("筛选摘要（未显示识别来源路径）", texts[0])
                self.assertTrue(texts[-1].startswith("未显示识别来源路径。" + self.NOTE),
                                texts[-1])
                self.assertNotIn("去除的重复记录", texts)

    def test_every_chinese_string_fits_its_box(self):
        """Box width 340 px (main column) / 300 px (side); CJK glyphs count as
        two units of half the font size, Latin as one (the width estimate the
        extended layout uses)."""
        seen = set()
        for case in GOLDEN_CASES:
            svg = mb.prisma_flow_svg(case_counts(case), draft_status=case["draft_status"],
                                     lang="zh-CN")
            for x, size, text in re.findall(
                    r'<text x="([\d.]+)" y="[\d.]+" [^>]*font-size="(\d+)"[^>]*>'
                    r'([^<]*)</text>', svg):
                width = mb._prisma_flow_units(ET.fromstring("<t>%s</t>" % text).text or "")
                centre = float(x)
                if abs(centre - 250) < 1:          # main column: 80 + 340 / 2
                    self.assertLessEqual(width * int(size) / 2, 340, text)
                elif abs(centre - 620) < 1:        # side box: 470 + 300 / 2
                    self.assertLessEqual(width * int(size) / 2, 300, text)
                else:                              # title and notes: whole width
                    self.assertLessEqual(width * int(size) / 2, 800, text)
                seen.add(text)
        self.assertEqual({"数据库/注册库记录去除重复后", "数据库/注册库的重复记录",
                          "题录/摘要筛选阶段纳入的记录", "筛选摘要（未显示识别来源路径）"},
                         seen & {"数据库/注册库记录去除重复后", "数据库/注册库的重复记录",
                                 "题录/摘要筛选阶段纳入的记录", "筛选摘要（未显示识别来源路径）"})


# ---------------------------------------------------------------------------
# Builder: manuscript options
# ---------------------------------------------------------------------------

class ManuscriptBuilderTests(unittest.TestCase):
    """The figure options of the manuscript travel in ``data``."""

    CELLS = GOLDEN_CASES[0]["cells"]
    FIELDS = {"identified_rows_db": [{"name": "PubMed", "n": 120}],
              "screening_exclusion_reasons": [{"reason": "Out of scope", "n": 80}],
              "exclusion_reasons_db": [{"reason": "Wrong population", "n": 9}]}

    def figure(self, data: dict) -> dict | None:
        return mb.build_manuscript(data, sections=["results_flow"])["sections"][0]["figure"]

    def test_default_is_the_compact_english_figure(self):
        figure = self.figure({"prisma_cells": self.CELLS})
        self.assertEqual(mb.prisma_flow_svg(mb.prisma_counts_from_cells(self.CELLS)),
                         figure["svg"])
        self.assertIn("Reports assessed at second stage", figure["svg"])
        self.assertEqual("PRISMA 2020 study flow diagram", figure["alt"])

    def test_extended_layout_and_language_come_from_the_data(self):
        figure = self.figure({"prisma_cells": self.CELLS, "figure_layout": "extended"})
        self.assertIn("Reports assessed for eligibility", figure["svg"])
        with mock.patch.object(mb, "figure_language_drawable", return_value=True):
            chinese = self.figure({"prisma_cells": self.CELLS, "figure_lang": "zh-CN"})
        self.assertIn("PRISMA 2020 研究筛选流程图", chinese["svg"])
        self.assertIn("第二阶段评估的报告", chinese["svg"])

    def test_chinese_falls_back_to_english_where_the_machine_cannot_draw_it(self):
        with mock.patch.object(mb, "figure_language_drawable", return_value=False):
            figure = self.figure({"prisma_cells": self.CELLS, "figure_lang": "zh-CN",
                                  "figure_layout": "extended"})
        self.assertEqual(self.figure({"prisma_cells": self.CELLS, "figure_layout": "extended"}),
                         figure, "the figure a Word export can draw, not one with empty boxes")

    def test_unknown_layout_is_a_manuscript_error(self):
        with self.assertRaises(mb.ManuscriptError):
            self.figure({"prisma_cells": self.CELLS, "figure_layout": "fancy"})

    def test_counts_table_and_prose_do_not_depend_on_the_figure_options(self):
        def section(data):
            built = mb.build_manuscript(data, sections=["results_flow"])["sections"][0]
            return built["paragraphs"], built["table"]
        plain = section({"prisma_cells": self.CELLS})
        self.assertEqual(plain, section({"prisma_cells": self.CELLS, "figure_layout": "extended",
                                         "figure_lang": "zh-CN"}))
        self.assertEqual(["Reports assessed at second stage", 26], plain[1]["rows"][5])

    def test_fields_and_issues_reach_the_extended_manuscript_figure(self):
        cells = self.CELLS + [{"cell_id": "included_studies.all", "value": None,
                              "issue_codes": ["included_study_pending_confirmation"]}]
        issues = [{"code": "included_study_pending_confirmation", "params": {"count": 17}}]
        figure = self.figure({"prisma_cells": cells, "prisma_fields": self.FIELDS,
                              "prisma_issues": issues, "figure_layout": "extended"})
        texts = texts_of(figure["svg"])
        self.assertIn("Out of scope: n = 80", texts)
        self.assertIn("Wrong population: n = 9", texts)
        self.assertIn("Grouping pending: 17 included report(s) are not linked to a study yet.",
                      texts)
        # Without the two payloads the extended figure has no reason rows and no count.
        bare = texts_of(self.figure({"prisma_cells": cells,
                                     "figure_layout": "extended"})["svg"])
        self.assertNotIn("Out of scope: n = 80", bare)
        self.assertIn("exclusion reasons not recorded", bare)
        self.assertIn("Grouping pending: 0 included report(s) are not linked to a study yet.",
                      bare)

    def test_results_paragraph_names_the_reports_sought_not_retrieved_and_assessed(self):
        """PRISMA 2020 counts the reports sought, not retrieved and assessed;
        the compact figure does not show them, so the prose does."""
        def paragraph(cells):
            built = mb.build_manuscript({"prisma_cells": cells}, sections=["results_flow"])
            return built["sections"][0]["paragraphs"]

        def cells(**values):
            return [dict(cell, value=values.get(cell["cell_id"], cell["value"])) for cell in self.CELLS]

        opening = "The study flow is summarised below."
        sought, lost, assessed = ("reports_sought.db_registry", "reports_not_retrieved.db_registry",
                                  "reports_assessed.db_registry")
        self.assertEqual([opening,
                          "28 reports were sought for retrieval, 2 of which were not retrieved, "
                          "and 26 reports were assessed for eligibility."], paragraph(cells()))
        self.assertEqual([opening,
                          "1 report was sought for retrieval, 1 of which was not retrieved, "
                          "and 1 report was assessed for eligibility."],
                         paragraph(cells(**{sought: 1, lost: 1, assessed: 1})))
        # Not recorded (neither known nor inapplicable): the clause is left out, never 0.
        self.assertEqual([opening, "28 reports were sought for retrieval, "
                          "and an unknown number of reports were assessed for eligibility."],
                         paragraph(cells(**{lost: None, assessed: None})))
        # The table and the figure stay as they were.
        built = mb.build_manuscript({"prisma_cells": cells()}, sections=["results_flow"])["sections"][0]
        self.assertNotIn("Reports sought", [row[0] for row in built["table"]["rows"]])
        self.assertEqual(mb.prisma_flow_svg(mb.prisma_counts_from_cells(self.CELLS)), built["figure"]["svg"])

    def test_counts_without_reports_sought_get_no_sentence(self):
        built = mb.build_manuscript({"prisma": {"identified": 40, "duplicates_removed": 4,
                                                "records_screened": 36, "records_excluded": 30,
                                                "records_included": 6, "stage2_assessed": 0,
                                                "stage2_included": 6}},
                                    sections=["results_flow"])
        self.assertNotIn("sought for retrieval", " ".join(built["sections"][0]["paragraphs"]))


# ---------------------------------------------------------------------------
# Product API: figure route and manuscript
# ---------------------------------------------------------------------------

def ris(key: str, title: str) -> str:
    return "\n".join(["TY  - JOUR", "TI  - " + title, "AU  - Tanner, Mei", "PY  - 2024",
                      "JO  - Journal of Synthetic Reports", "ID  - " + key,
                      "DO  - 10.2000/" + key]) + "\nER  - \n"


#: Five records from one database source; one excluded at screening, four
#: sought, one of them not retrieved, three assessed, two included reports of
#: one study (hand-computed).
class SyntheticTask(unittest.TestCase):
    _SHARED: dict = {}

    @classmethod
    def setUpClass(cls):
        if not SyntheticTask._SHARED:
            SyntheticTask._SHARED.update(build_task())
        cls.client = SyntheticTask._SHARED["client"]
        cls.headers = SyntheticTask._SHARED["headers"]
        cls.base = SyntheticTask._SHARED["base"]
        cls.task_id = SyntheticTask._SHARED["task_id"]
        cls.snapshot_id = SyntheticTask._SHARED["snapshot_id"]

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    def figure(self, fmt="svg", **params):
        response = self.client.get(self.base + "/figures/prisma-flow",
                                   headers=self.headers, params={"format": fmt, **params})
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response

    def preview(self, **params):
        response = self.client.get(self.base + "/analysis/manuscript/preview",
                                   headers=self.headers, params=params or None)
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response

    def generate(self, fmt="docx", **body):
        response = self.client.post(self.base + "/analysis/manuscript/generate",
                                    headers=self.headers, json={"format": fmt, **body})
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response

    def preview_svg(self, response) -> str:
        found = re.findall(r'src="data:image/svg\+xml;base64,([^"]+)"',
                           response.json()["markdown"])
        self.assertEqual(1, len(found))
        return base64.b64decode(found[0]).decode("utf-8")

    def plain(self, response) -> str:
        """The figure without the metadata element the SVG response carries."""
        return re.sub(r'\n<metadata id="reviewflow-figure">.*?</metadata>', "",
                      response.text, count=1, flags=re.S)


def build_task() -> dict:
    client = TestClient(main_mod.app)
    _CLIENTS.enter_context(client)
    owner = auth_mod.create_user("figopt-" + uuid.uuid4().hex[:6], "Figure-Options-2026")
    headers = {"Authorization": "Bearer "
               + auth_mod.create_access_token(owner["id"], owner["username"])}
    response = client.post("/api/tasks", headers=headers,
                           json={"name": "figure-options-" + uuid.uuid4().hex[:6]})
    assert response.status_code == 201, response.text
    task_id = response.json()["task_id"]
    base = "/api/tasks/" + task_id
    info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
    db = Path(info.dir) / (tasks_mod.slugify_screener(owner["username"]) + ".db")
    db_mod.init_db(db)

    def ok(response, status=200):
        assert response.status_code == status, response.text
        return response

    payload = "".join(ris("K%d" % index, "Synthetic report %d" % index)
                      for index in range(1, 6)).encode("utf-8")
    ok(client.post(base + "/import", headers=headers,
                   files={"file": ("search-a.ris", payload, "text/plain")}))
    settings = ok(client.get(base + "/workflow-settings", headers=headers)).json()
    source = next(item for item in settings["sources"] if item["name"] == "search-a.ris")
    ok(client.put(base + "/sources/" + source["id"], headers=headers, json={
        "name": "search-a.ris", "active": True, "source_type": "database",
        "expected_version": settings["version"]}))

    def decide(key, stage, decision, reason=""):
        version = ok(client.get(base + "/workflow-settings", headers=headers)).json()["version"]
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        ok(client.post(base + route, headers=headers, json={
            "zotero_key": key, "decision": decision, "reason": reason, "notes": "",
            "tags": None, "expected_policy_version": version}))

    def retrieval(key, status):
        command = {"kind": "set_retrieval", "scope": {"report_id": key},
                   "options": {"status": status, "attempt_date": None, "evidence": "synthetic"}}
        preview = ok(client.post(base + "/review-corrections/preview", headers=headers,
                                 json=command)).json()
        assert preview.get("can_commit"), preview
        ok(client.post(base + "/review-corrections/commit",
                       headers={**headers, "Idempotency-Key": "figopt-" + uuid.uuid4().hex},
                       json={"preview_id": preview["preview_id"],
                             "context_version": preview["context_version"]}))

    ok(client.post(base + "/analysis/studies", headers=headers,
                   json={"id": "S1", "label": "Synthetic study", "reports": ["K1", "K2"]}))
    decide("K5", "screen", "exclude", "out of scope")
    for key in ("K1", "K2", "K3", "K4"):
        decide(key, "screen", "include")
    for key in ("K1", "K2", "K3"):
        retrieval(key, "retrieved")
    retrieval("K4", "not_retrieved")
    decide("K1", "stage2", "include")
    decide("K2", "stage2", "include")
    decide("K3", "stage2", "exclude", "wrong population")
    version = ok(client.get(base + "/review-corrections/capabilities", headers=headers)).json()
    frozen = client.post(base + "/prisma-metrics/snapshots",
                         headers={**headers, "Idempotency-Key": "figopt-" + uuid.uuid4().hex},
                         json={"context_version": version["context_version"],
                               "mode": "reviewer", "manual_cells": []})
    assert frozen.status_code == 200, frozen.text
    return {"client": client, "headers": headers, "base": base, "task_id": task_id,
            "snapshot_id": frozen.json()["snapshot_id"]}


def docx_images(payload: bytes) -> list[bytes]:
    from docx import Document
    document = Document(io.BytesIO(payload))
    return [document.part.related_parts[shape._inline.graphic.graphicData.pic.blipFill.blip.embed].blob
            for shape in document.inline_shapes]


def same_picture(left: bytes, right: bytes) -> bool:
    """Two renderings of one SVG: same size and no pixel differs by more than
    the antialiasing jitter of the rasteriser (the same SVG rendered twice
    differs by up to ~9 levels, a different figure by far more or in size)."""
    from PIL import Image, ImageChops
    first = Image.open(io.BytesIO(left)).convert("L")
    second = Image.open(io.BytesIO(right)).convert("L")
    if first.size != second.size:
        return False
    _low, high = ImageChops.difference(first, second).getextrema()
    return high <= 32


def pdf_text(payload: bytes) -> str:
    from pypdf import PdfReader
    assert payload.startswith(b"%PDF"), payload[:8]
    return PdfReader(io.BytesIO(payload)).pages[0].extract_text()


METADATA = "{http://www.w3.org/2000/svg}metadata"


class FigureRouteTests(SyntheticTask):
    LANGUAGE = "X-ReviewFlow-Figure-Language"
    LAYOUT = "X-ReviewFlow-Figure-Layout"
    FALLBACK = "X-ReviewFlow-Figure-Language-Fallback"

    def option_headers(self, response) -> dict:
        return {name: response.headers.get(name)
                for name in (self.LANGUAGE, self.LAYOUT, self.FALLBACK)}

    def test_without_options_the_figure_is_english_compact(self):
        response = self.figure()
        self.assertEqual({"X-ReviewFlow-Figure-Language": "en",
                          "X-ReviewFlow-Figure-Layout": "compact",
                          "X-ReviewFlow-Figure-Language-Fallback": None},
                         self.option_headers(response))
        svg = self.plain(response)
        self.assertIn('width="800"', svg)
        texts = texts_of(svg)
        self.assertEqual("PRISMA 2020 study flow", texts[0])
        self.assertEqual("n = 5", value_after(texts, "Records identified"))
        self.assertEqual("n = 3", value_after(texts, "Reports assessed at second stage"))
        self.assertEqual("n = 2", value_after(texts, "Reports included at second stage"))
        self.assertEqual("n = 1", value_after(texts, "Records excluded at screening"))
        self.assertNotIn("Reports sought for retrieval", texts)
        self.assertNotIn("out of scope", svg)
        # Same counts as the metrics page, same figure as the builder draws.
        cells = self.client.get(self.base + "/prisma-metrics", headers=self.headers).json()["cells"]
        self.assertEqual(mb.prisma_flow_svg(mb.prisma_counts_from_cells(cells)), svg)

    def test_extended_layout_is_an_explicit_option(self):
        response = self.figure(layout="extended")
        self.assertEqual({"X-ReviewFlow-Figure-Language": "en",
                          "X-ReviewFlow-Figure-Layout": "extended",
                          "X-ReviewFlow-Figure-Language-Fallback": None},
                         self.option_headers(response))
        texts = texts_of(self.plain(response))
        self.assertEqual("n = 4", value_after(texts, "Reports sought for retrieval"))
        self.assertEqual("n = 1", value_after(texts, "Reports not retrieved"))
        self.assertEqual("n = 3", value_after(texts, "Reports assessed for eligibility"))
        self.assertIn("2 reports correspond to 1 study", texts)
        self.assertIn("out of scope: n = 1", texts)
        self.assertIn("wrong population: n = 1", texts)

    def test_chinese_is_drawn_for_both_layouts(self):
        for layout, label, value in (("compact", "第二阶段评估的报告", "n = 3"),
                                     ("extended", "拟获取的报告", "n = 4")):
            with self.subTest(layout=layout):
                response = self.figure(layout=layout, lang="zh-CN")
                self.assertEqual({"X-ReviewFlow-Figure-Language": "zh-CN",
                                  "X-ReviewFlow-Figure-Layout": layout,
                                  "X-ReviewFlow-Figure-Language-Fallback": None},
                                 self.option_headers(response))
                texts = texts_of(self.plain(response))
                self.assertEqual("PRISMA 2020 研究筛选流程图", texts[0])
                self.assertEqual(value, value_after(texts, label))
                self.assertNotIn("PRISMA 2020 study flow", texts)

    def test_language_tags_are_matched_case_insensitively(self):
        for requested, language, fell_back in (("ZH_cn", "zh-CN", None),
                                               ("en-GB", "en", None)):
            with self.subTest(requested=requested):
                response = self.figure(lang=requested)
                self.assertEqual({self.LANGUAGE: language, self.LAYOUT: "compact",
                                  self.FALLBACK: fell_back}, self.option_headers(response))

    def test_unavailable_language_falls_back_to_english_with_a_header(self):
        for requested in ("fr", "ar", "ja"):
            with self.subTest(requested=requested):
                response = self.figure(lang=requested)
                self.assertEqual({self.LANGUAGE: "en", self.LAYOUT: "compact",
                                  self.FALLBACK: "true"}, self.option_headers(response))
                self.assertEqual("PRISMA 2020 study flow", texts_of(self.plain(response))[0])
                extended = self.figure(layout="extended", lang=requested)
                self.assertEqual("true", extended.headers.get(self.FALLBACK))
                self.assertEqual("en", extended.headers.get(self.LANGUAGE))

    @unittest.skipUnless(CHINESE_DRAWABLE, NO_CHINESE_FONT)
    def test_png_and_pdf_convert_for_both_layouts_and_languages(self):
        from PIL import Image
        for layout in ("compact", "extended"):
            for lang in (None, "zh-CN"):
                with self.subTest(layout=layout, lang=lang):
                    plain = self.plain(self.figure(layout=layout, lang=lang))
                    png = self.figure("png", layout=layout, lang=lang)
                    self.assertTrue(png.content.startswith(b"\x89PNG\r\n\x1a\n"))
                    with Image.open(io.BytesIO(png.content)) as image:
                        self.assertEqual(1560, image.size[0])
                    self.assertTrue(same_picture(png.content, mb.svg_to_png(plain)))

                    pdf = self.figure("pdf", layout=layout, lang=lang)
                    self.assertNotIn(b"reviewflow-figure", pdf.content)
                    text = pdf_text(pdf.content)
                    self.assertEqual(text, pdf_text(figure_exports._svg_to_pdf(plain)))
                    if lang is None:
                        self.assertIn("PRISMA 2020 study flow", text)
                    else:
                        # Cairo may encode the gap before the CJK run as positioning
                        # rather than a literal space in the extracted PDF text.
                        self.assertRegex(text, r"PRISMA 2020 ?研究筛选流程图")
                    self.assertIn("n = 4" if layout == "extended" else "n = 3", text)
                    self.assertNotIn("review_status", text)

    def test_downloads_fall_back_to_english_where_chinese_cannot_be_drawn(self):
        """The browser draws the SVG itself; the PNG and PDF are drawn here."""
        with mock.patch.object(mb, "figure_language_drawable", return_value=False):
            for layout in ("compact", "extended"):
                with self.subTest(layout=layout):
                    svg = self.figure(layout=layout, lang="zh-CN")
                    self.assertEqual({self.LANGUAGE: "zh-CN", self.LAYOUT: layout,
                                      self.FALLBACK: None}, self.option_headers(svg))
                    self.assertEqual("PRISMA 2020 研究筛选流程图", texts_of(self.plain(svg))[0])
                    for format in ("png", "pdf"):
                        download = self.figure(format, layout=layout, lang="zh-CN")
                        self.assertEqual({self.LANGUAGE: "en", self.LAYOUT: layout,
                                          self.FALLBACK: "true"}, self.option_headers(download),
                                         format)
                    pdf = self.figure("pdf", layout=layout, lang="zh-CN").content
                    self.assertIn("PRISMA 2020 study flow", pdf_text(pdf))
                    png = self.figure("png", layout=layout, lang="zh-CN").content
                    self.assertTrue(same_picture(png, self.figure("png", layout=layout).content))

    def test_png_and_pdf_convert_the_plain_svg(self):
        """The converters receive the SVG without the metadata element."""
        from unittest import mock
        inputs = {}
        render_png, render_pdf = mb.svg_to_png, figure_exports._svg_to_pdf

        def spy(name, render):
            def run(svg, *args, **kwargs):
                inputs[name] = svg
                return render(svg, *args, **kwargs)
            return run

        plain = self.plain(self.figure(layout="extended"))
        with mock.patch.object(mb, "svg_to_png", side_effect=spy("png", render_png)), \
                mock.patch.object(figure_exports, "_svg_to_pdf",
                                  side_effect=spy("pdf", render_pdf)):
            png = self.figure("png", layout="extended").content
            pdf = self.figure("pdf", layout="extended").content
        self.assertEqual({"png": plain, "pdf": plain}, inputs)
        self.assertNotIn("reviewflow-figure", inputs["png"])
        self.assertTrue(same_picture(png, mb.svg_to_png(plain)))
        self.assertEqual(pdf_text(pdf), pdf_text(figure_exports._svg_to_pdf(plain)))

    def test_metadata_is_embedded_in_the_svg_response_only(self):
        for params in ({"snapshot_id": self.snapshot_id}, {}):
            with self.subTest(params=params):
                response = self.figure(layout="extended", lang="zh-CN", **params)
                root = ET.fromstring(response.content)
                self.assertEqual(METADATA, root[0].tag)
                self.assertEqual("reviewflow-figure", root[0].get("id"))
                metrics = self.client.get(self.base + "/prisma-metrics", headers=self.headers,
                                          params=params or None).json()
                status = metrics.get("review_status") or "current"
                metadata = json.loads(root[0].text)
                self.assertEqual({"task_id": self.task_id,
                                  "snapshot_id": response.headers.get("X-ReviewFlow-Snapshot-Id"),
                                  "review_status": status,
                                  "mode": "reviewer", "layout": "extended", "language": "zh-CN"},
                                 metadata)
                self.assertTrue(all(ord(ch) < 128 for ch in root[0].text))
                self.assertEqual(self.plain(response).encode("utf-8"),
                                 mb.prisma_flow_svg(
                                     mb.prisma_counts_from_cells(
                                         metrics["cells"], metrics.get("fields"),
                                         metrics.get("issues")),
                                     draft_status=(None if params or status == "current"
                                                   else status),
                                     layout="extended", lang="zh-CN").encode("utf-8"))
                self.assertEqual("image/svg+xml; charset=utf-8", response.headers["content-type"])
        self.assertNotIn(self.FALLBACK, self.figure(**{"snapshot_id": self.snapshot_id}).headers)

    def test_metadata_reports_the_unverified_current_derivation(self):
        """Without a snapshot the metadata names the state the header names."""
        response = self.figure()
        metadata = json.loads(ET.fromstring(response.content)[0].text)
        status = response.headers.get("X-ReviewFlow-Review-Status")
        self.assertEqual(status or "current", metadata["review_status"])
        self.assertEqual(response.headers.get("X-ReviewFlow-Snapshot-Id"),
                         metadata["snapshot_id"])
        self.assertEqual("compact", metadata["layout"])
        self.assertEqual("en", metadata["language"])

    def test_option_headers_are_readable_from_an_allowed_web_origin(self):
        """A cross-origin page may only read response headers that CORS exposes."""
        response = self.client.get(self.base + "/figures/prisma-flow",
                                   headers={**self.headers, "Origin": "http://localhost:8614"},
                                   params={"format": "svg", "lang": "fr"})
        self.assertEqual(200, response.status_code, response.text[:300])
        exposed = response.headers.get("access-control-expose-headers", "")
        for name in (self.LANGUAGE, self.LAYOUT, self.FALLBACK,
                     "X-ReviewFlow-Snapshot-Id", "X-ReviewFlow-Review-Status"):
            self.assertIn(name, exposed)
        preview = self.client.get(self.base + "/analysis/manuscript/preview",
                                  headers={**self.headers, "Origin": "http://localhost:8614"})
        for name in (self.LANGUAGE, self.LAYOUT, self.FALLBACK):
            self.assertIn(name, preview.headers.get("access-control-expose-headers", ""))

    def test_invalid_layout_is_a_validation_error(self):
        response = self.client.get(self.base + "/figures/prisma-flow", headers=self.headers,
                                   params={"format": "svg", "layout": "fancy"})
        self.assertEqual(422, response.status_code, response.text)
        self.assertIn("layout", response.text)

    def test_existing_headers_and_team_mode_rule_are_unchanged(self):
        response = self.figure(format="svg", snapshot_id=self.snapshot_id)
        self.assertEqual(self.snapshot_id, response.headers.get("X-ReviewFlow-Snapshot-Id"))
        self.assertNotIn("X-ReviewFlow-Review-Status", response.headers)
        self.assertEqual("no-store", response.headers.get("Cache-Control"))
        current = self.figure()
        self.assertIn(current.headers.get("X-ReviewFlow-Review-Status"), (None, "current"))
        missing = self.client.get(self.base + "/figures/prisma-flow", headers=self.headers,
                                  params={"format": "svg", "snapshot_id": "ps-doesnotexist",
                                          "lang": "fr"})
        self.assertEqual(404, missing.status_code)


class ManuscriptOptionTests(SyntheticTask):
    LANGUAGE = "X-ReviewFlow-Figure-Language"
    LAYOUT = "X-ReviewFlow-Figure-Layout"
    FALLBACK = "X-ReviewFlow-Figure-Language-Fallback"

    def option_headers(self, response) -> dict:
        return {name: response.headers.get(name)
                for name in (self.LANGUAGE, self.LAYOUT, self.FALLBACK)}

    def expected_svg(self, **options) -> str:
        payload = self.client.get(self.base + "/prisma-metrics", headers=self.headers).json()
        status = payload.get("review_status")
        draft = status if status not in (None, "current") else None
        return mb.prisma_flow_svg(
            mb.prisma_counts_from_cells(payload["cells"], payload.get("fields"),
                                        payload.get("issues")),
            draft_status=draft, **options)


    def test_default_manuscript_keeps_the_english_compact_figure(self):
        expected = self.expected_svg()
        self.assertIn("Reports assessed at second stage", expected)
        preview = self.preview()
        self.assertEqual(expected, self.preview_svg(preview))
        self.assertEqual({"X-ReviewFlow-Figure-Language": "en",
                          "X-ReviewFlow-Figure-Layout": "compact",
                          "X-ReviewFlow-Figure-Language-Fallback": None},
                         self.option_headers(preview))
        docx = self.generate()
        self.assertEqual(self.option_headers(preview), self.option_headers(docx))
        images = docx_images(docx.content)
        self.assertEqual(1, len(images))
        self.assertTrue(same_picture(images[0], mb.svg_to_png(expected)))
        markdown = self.generate("markdown")
        self.assertIn("| Reports assessed at second stage | 3 |", markdown.text)
        self.assertIn("The study flow is summarised below.", markdown.text)
        self.assertIn("Reports assessed at second stage", base64.b64decode(
            re.findall(r'src="data:image/svg\+xml;base64,([^"]+)"', markdown.text)[0]).decode("utf-8"))

    def test_extended_layout_reaches_the_docx_and_the_preview(self):
        preview = self.preview(figure_layout="extended")
        svg = self.preview_svg(preview)
        self.assertIn("Reports assessed for eligibility", svg)
        self.assertIn("out of scope: n = 1", svg)
        self.assertEqual(self.expected_svg(layout="extended"), svg)
        self.assertEqual({self.LAYOUT: "extended", self.LANGUAGE: "en", self.FALLBACK: None},
                         self.option_headers(preview))
        docx = self.generate(figure_layout="extended")
        self.assertEqual("extended", docx.headers.get(self.LAYOUT))
        images = docx_images(docx.content)
        self.assertEqual(1, len(images))
        self.assertTrue(same_picture(images[0], mb.svg_to_png(svg)))
        self.assertFalse(same_picture(images[0], mb.svg_to_png(self.expected_svg())))

    @unittest.skipUnless(CHINESE_DRAWABLE, NO_CHINESE_FONT)
    def test_chinese_figure_in_an_english_manuscript(self):
        preview = self.preview(figure_lang="zh-CN")
        texts = texts_of(self.preview_svg(preview))
        self.assertEqual("PRISMA 2020 研究筛选流程图", texts[0])
        self.assertEqual("n = 3", value_after(texts, "第二阶段评估的报告"))
        self.assertEqual({self.LANGUAGE: "zh-CN", self.LAYOUT: "compact", self.FALLBACK: None},
                         self.option_headers(preview))
        # The manuscript itself stays English.
        self.assertIn("| Reports assessed at second stage | 3 |", preview.json()["markdown"])
        self.assertIn("The study flow is summarised below.", preview.json()["markdown"])
        docx = self.generate(figure_lang="zh-CN", figure_layout="extended")
        self.assertEqual("zh-CN", docx.headers.get(self.LANGUAGE))
        images = docx_images(docx.content)
        self.assertTrue(same_picture(images[0], mb.svg_to_png(self.expected_svg(
            layout="extended", lang="zh-CN"))))

    def test_chinese_figure_falls_back_to_english_where_it_cannot_be_drawn(self):
        with mock.patch.object(mb, "figure_language_drawable", return_value=False):
            preview = self.preview(figure_lang="zh-CN", figure_layout="extended")
            self.assertEqual("PRISMA 2020 study flow", texts_of(self.preview_svg(preview))[0])
            docx = self.generate(figure_lang="zh-CN", figure_layout="extended")
        for response in (preview, docx):
            self.assertEqual({self.LANGUAGE: "en", self.LAYOUT: "extended",
                              self.FALLBACK: "true"}, self.option_headers(response))
        images = docx_images(docx.content)
        self.assertTrue(same_picture(images[0], mb.svg_to_png(self.expected_svg(layout="extended"))))

    def test_unavailable_language_falls_back_to_english_with_a_header(self):
        for entry in (lambda: self.generate(figure_lang="fr"),
                      lambda: self.preview(figure_lang="fr")):
            with self.subTest(entry=entry):
                response = entry()
                self.assertEqual({self.LANGUAGE: "en", self.LAYOUT: "compact",
                                  self.FALLBACK: "true"}, self.option_headers(response))

    def test_frozen_snapshot_figure_carries_the_reason_rows(self):
        for snapshot_id in (self.snapshot_id, None):
            with self.subTest(snapshot_id=snapshot_id):
                body = {"figure_layout": "extended"}
                params = {"figure_layout": "extended"}
                if snapshot_id:
                    body["snapshot_id"] = snapshot_id
                    params["snapshot_id"] = snapshot_id
                markdown = self.generate("markdown", **body)
                if snapshot_id:
                    self.assertEqual(snapshot_id, markdown.headers.get("X-ReviewFlow-Snapshot-Id"))
                self.assertEqual("extended", markdown.headers.get(self.LAYOUT))
                self.assertIn("out of scope: n = 1", base64.b64decode(re.findall(
                    r'src="data:image/svg\+xml;base64,([^"]+)"', markdown.text)[0]).decode("utf-8"))
                texts = texts_of(self.preview_svg(self.preview(**params)))
                self.assertIn("out of scope: n = 1", texts)
                self.assertIn("wrong population: n = 1", texts)
                self.assertEqual("n = 4", value_after(texts, "Reports sought for retrieval"))

    def test_invalid_layout_is_a_validation_error(self):
        response = self.client.post(self.base + "/analysis/manuscript/generate",
                                    headers=self.headers,
                                    json={"format": "markdown", "figure_layout": "fancy"})
        self.assertEqual(422, response.status_code, response.text)
        response = self.client.get(self.base + "/analysis/manuscript/preview",
                                   headers=self.headers, params={"figure_layout": "fancy"})
        self.assertEqual(422, response.status_code, response.text)


if __name__ == "__main__":
    unittest.main()
