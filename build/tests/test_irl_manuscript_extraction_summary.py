"""Manuscript extraction summary includes unselected result variants."""

from pathlib import Path
import tempfile

from coscreen import db as db_mod
from coscreen import manuscript_builder
from coscreen import review_analysis as analysis
from coscreen.models import Article
from coscreen.tasks import TaskInfo
from custom_backend import main


def test_extraction_includes_variants_but_synthesis_uses_selection():
    with tempfile.TemporaryDirectory(prefix="rf_manuscript_extract_") as tmp:
        folder = Path(tmp)
        db = folder / "alice.db"
        db_mod.init_db(db)
        db_mod.upsert_articles(db, [Article(zotero_key="K1", title="Study one"),
                                    Article(zotero_key="K2", title="Study two")], [])
        analysis.save_study(db, "S1", "Study one", ["K1"])
        analysis.save_study(db, "S2", "Study two", ["K2"])
        first = analysis.save_effect(db, "S1", "A vs B", "Pain", "12 weeks",
                                     "MD", 0.5, 0.2, "K1", entry_method="manual")
        variant = analysis.save_effect(db, "S1", "A vs B", "Pain", "12 weeks",
                                       "SMD", 1.0, 0.3, "K1",
                                       entry_method="continuous", append=True)
        second = analysis.save_effect(db, "S2", "A vs B", "Pain", "12 weeks",
                                      "MD", 0.1, 0.2, "K2", entry_method="manual")
        info = TaskInfo(task_id="t", dir=folder, display_name="t", screeners=["alice"])
        data = main._collect_manuscript_data(info, {"username": "alice"}, "fixed", "normal")

        assert data["extraction"] == {
            "n_studies": 2, "n_effects": 3,
            "measures": ["MD", "SMD"], "entry_methods": ["continuous", "manual"],
        }
        section = manuscript_builder.build_manuscript(data, ["methods_data"])["sections"][0]
        prose = " ".join(section["paragraphs"])
        assert "3 effect estimates were extracted across 2 studies" in prose
        assert "Effect measures used: MD, SMD" in prose
        assert "Entry methods used: continuous, manual" in prose
        assert len(data["syntheses"]) == 1
        synthesis = data["syntheses"][0]
        assert synthesis["measure"] == "MD"
        assert synthesis["error"] is None
        assert {row["result_id"] for row in synthesis["result"]["effects"]} == {first, second}
        assert variant not in {row["result_id"] for row in synthesis["result"]["effects"]}
