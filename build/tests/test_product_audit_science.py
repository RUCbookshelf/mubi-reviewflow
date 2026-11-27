"""Independent counterexamples from the 2026-11-21 product audit."""

import math
import unittest

from coscreen.evidence_mapper import generate_evidence_map
from coscreen.review_analysis import continuous_effect
from coscreen.manuscript_builder import build_manuscript, prisma_flow_svg


class JournalIdentity(unittest.TestCase):
    def test_literal_suffix_chains_remain_separate_from_sentinels(self):
        journals = [None, "unknown", "unknown (literal)",
                    "unknown (literal) (literal)", "other", "other (literal)"]
        articles = [{"zotero_key": str(i), "journal": journal, "year": 2020}
                    for i, journal in enumerate(journals)]
        result = generate_evidence_map(articles, "journal", "year", 1)
        self.assertEqual(len(result["x_labels"]), len(journals))
        self.assertEqual(sorted(row[0] for row in result["matrix"]), [1] * len(journals))
        self.assertEqual(sorted(cell[0] for row in result["cell_members"] for cell in row),
                         sorted(str(i) for i in range(len(journals))))

    def test_nonreserved_journal_text_is_preserved(self):
        result = generate_evidence_map(
            [{"journal": "Nature (literal)", "year": 2020}], "journal", "year", 1)
        self.assertEqual(result["x_labels"], ["Nature (literal)"])


class ContinuousScaleEquivalence(unittest.TestCase):
    def test_smd_scale_invariance_in_overflow_and_underflow_bands(self):
        # Equal SDs give pooled SD=1, d=2, independently of the measurement unit.
        n, d = 100, 2.0
        correction = 1 - 3 / (4 * (2 * n - 2) - 1)
        expected = correction * d
        expected_se = correction * math.sqrt(2 / n + d * d / (4 * n))
        for scale in (1.0, 1e154, 1e200, 1e-160, 1e-200):
            with self.subTest(scale=scale):
                result = continuous_effect(n, 2 * scale, scale, n, 0.0, scale, "SMD")
                self.assertAlmostEqual(result["estimate"], expected, places=14)
                self.assertAlmostEqual(result["se"], expected_se, places=14)

    def test_smd_recovers_finite_standardized_difference_when_raw_difference_overflows(self):
        correction = 1 - 3 / (4 * 198 - 1)
        result = continuous_effect(100, 1e308, 1e308, 100, -1e308, 1e308, "SMD")
        self.assertAlmostEqual(result["estimate"], 2 * correction)
        self.assertAlmostEqual(result["se"], correction * math.sqrt(.03))

    def test_smd_corrected_effect_can_be_finite_when_uncorrected_d_overflows(self):
        from decimal import Decimal, localcontext
        for mean_t, sd in ((1e308, 1.0), (1.0, 1e-308)):
            with self.subTest(mean_t=mean_t, sd=sd), localcontext() as context:
                context.prec = 100
                j = Decimal(1) - Decimal(3) / Decimal(7)
                d = Decimal.from_float(mean_t) * 2 / Decimal.from_float(sd)
                expected_g = float(j * d)
                expected_se = float((j * j * (1 + d * d / 8)).sqrt())
                result = continuous_effect(2, mean_t, sd, 2, -mean_t, sd, "SMD")
                self.assertTrue(math.isclose(result["estimate"], expected_g, rel_tol=1e-15))
                self.assertTrue(math.isclose(result["se"], expected_se, rel_tol=1e-15))

    def test_smallest_subnormal_units_retain_the_dimensionless_difference(self):
        result = continuous_effect(2, 1e-323, 5e-324, 2, 0.0, 5e-324, "SMD")
        j = 1 - 3 / 7
        self.assertAlmostEqual(result["estimate"], 2 * j)
        self.assertAlmostEqual(result["se"], j * math.sqrt(1.5))

    def test_md_unrepresentable_sampling_variance_stays_explicit_error(self):
        for scale in (1e200, 1e-200):
            with self.assertRaises(ValueError):
                continuous_effect(100, 2 * scale, scale, 100, scale, scale, "MD")

    def test_unrepresentable_md_is_explicit_error(self):
        with self.assertRaises(ValueError):
            continuous_effect(2, 1e308, 1.0, 2, -1e308, 1.0, "MD")


class ScreeningReportStages(unittest.TestCase):
    def test_saved_search_strategy_does_not_claim_execution(self):
        manuscript = build_manuscript({"protocol": {"search_strategies": [
            {"database": "pubmed", "query_string": "language AND learning"}]}},
            ["methods_search"])
        section = manuscript["sections"][0]
        self.assertNotIn("executed by the review authors", " ".join(section["paragraphs"]))
        self.assertIn("language AND learning", " ".join(section["preformatted"]))

    def test_formal_preview_entry_with_unstarted_partial_and_complete_second_stage(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from coscreen import db
        from coscreen.fulltext import save_stage2
        from coscreen.models import Article
        from coscreen.tasks import TaskInfo

        with tempfile.TemporaryDirectory(prefix="rf_science_report_") as tmp:
            task_dir = Path(tmp)
            # Safe when run alone; a suite's already imported app also points
            # at its isolated fixture. The task lookup below always uses tmp.
            with patch.dict(os.environ, {"COBOOKSHELF_DATA_DIR": tmp}):
                import custom_backend.main as main
            library = task_dir / "alice.db"
            db.init_db(library)
            db.upsert_articles(library, [Article(zotero_key=key, title=key)
                                         for key in ("A", "B", "C")], [])
            for key, decision in (("A", "include"), ("B", "include"), ("C", "exclude")):
                db.save_decision(library, key, decision)
            info = TaskInfo(task_id="science-report", dir=task_dir,
                            display_name="Report fixture", screeners=["alice"])
            previous = main.app.dependency_overrides.get(main.require_user)
            main.app.dependency_overrides[main.require_user] = lambda: {"username": "alice"}
            try:
                # Synthetic legacy task: exercise desktop output independently
                # of the suite's server mode and registered task lookup.
                with patch.object(main, "_server_mode", return_value=False), \
                     patch.object(main, "_task_or_404", return_value=info):
                    client = TestClient(main.app)
                    path = "/api/tasks/science-report/analysis/manuscript/preview?model=fixed"
                    unstarted = client.get(path)
                    self.assertEqual(unstarted.status_code, 200, unstarted.text)
                    self.assertIn("2 records were included at title/abstract screening",
                                  unstarted.json()["markdown"])
                    self.assertNotIn("included after full-text assessment", unstarted.text)
                    save_stage2(library, "A", "include")
                    partial = client.get(path)
                    self.assertEqual(partial.status_code, 200, partial.text)
                    self.assertIn("1 reports were assessed at the second screening stage; 1 were included",
                                  partial.json()["markdown"])
                    self.assertNotIn("completed", partial.json()["markdown"])
                    save_stage2(library, "B", "exclude", "wrong outcome")
                    complete = client.get(path)
                    self.assertEqual(complete.status_code, 200, complete.text)
                    self.assertIn("2 reports were assessed at the second screening stage; 1 were included",
                                  complete.json()["markdown"])
            finally:
                if previous is None:
                    main.app.dependency_overrides.pop(main.require_user, None)
                else:
                    main.app.dependency_overrides[main.require_user] = previous

    def test_title_abstract_inclusion_does_not_claim_fulltext_assessment(self):
        counts = {"identified": 100, "duplicates_removed": 0,
                  "records_screened": 100, "records_excluded": 70,
                  "records_included": 30, "stage2_assessed": 0, "stage2_included": 0}
        manuscript = build_manuscript({"prisma": counts}, ["methods_screening"])
        prose = " ".join(manuscript["sections"][0]["paragraphs"])
        self.assertNotIn("included after full-text assessment", prose)
        self.assertIn("30 records were included at title/abstract screening", prose)
        svg = prisma_flow_svg(counts)
        self.assertIn("Records included at title/abstract screening", svg)
        self.assertNotIn("eligibility / included", svg)

    def test_second_stage_assessed_and_included_have_distinct_counts(self):
        counts = {"identified": 100, "duplicates_removed": 0,
                  "records_screened": 100, "records_excluded": 70,
                  "records_included": 10, "stage2_assessed": 30, "stage2_included": 10}
        import xml.etree.ElementTree as ET
        text = [el.text for el in ET.fromstring(prisma_flow_svg(counts)).iter()
                if el.tag.endswith("text")]
        self.assertEqual(text[text.index("Reports assessed at second stage") + 1], "n = 30")
        self.assertEqual(text[text.index("Reports included at second stage") + 1], "n = 10")


if __name__ == "__main__":
    unittest.main()
