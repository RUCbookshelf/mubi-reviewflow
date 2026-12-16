# -*- coding: utf-8 -*-
"""Static pins for workspace label clearance and mobile tap targets.

The interface scan found three label/geometry defects that plain CSS review
kept reintroducing: the sidebar account line clipped long usernames, the
mobile app-bar task switcher had a 20px tap target, and the import context
bar rendered each label flush against its value. These pins keep the
corrective rules in place: every rule below must exist verbatim, and the old
clipping declarations must stay out of the touched selectors.
"""
from __future__ import annotations
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "custom_frontend"


def read(*parts: str) -> str:
    return (FRONTEND / Path(*parts)).read_text(encoding="utf-8")


class SidebarAccountLineTests(unittest.TestCase):
    def test_account_line_wraps_instead_of_clipping(self) -> None:
        for sheet in ("workspace_shell.css", "analysis_workbench.css"):
            css = read(sheet)
            self.assertIn("#whoName {min-width:0;overflow-wrap:anywhere}", css, sheet)
            self.assertNotIn("#whoName {min-width:0;overflow:hidden", css, sheet)

    def test_account_line_carries_full_text_in_title(self) -> None:
        html = read("index.html")
        self.assertEqual(2, html.count("whoName.title = whoName.textContent"),
                         "both account-line write sites must mirror the text into the title")


class MobileTaskSwitcherTests(unittest.TestCase):
    def test_concept_bar_keeps_its_geometry_and_extends_the_switcher(self) -> None:
        css = read("mobile_concept.css")
        self.assertIn("grid-template-rows:25px 20px", css, "app bar height must not change")
        self.assertIn("min-height:72px", css)
        self.assertIn("#rfTaskContext{grid-column:2;grid-row:2;margin:-8px 0;padding:8px 0;min-height:20px", css)
        self.assertIn("position:relative;z-index:1;color:var(--muted)", css)
        self.assertNotIn("grid-template-rows:25px 32px", css)
        self.assertNotIn("min-height:84px", css)

    def test_preview_bar_keeps_its_geometry(self) -> None:
        css = read("mobile-app-layout.css")
        self.assertIn("grid-template-rows:25px 16px!important", css)
        self.assertIn("height:56px;min-height:56px!important", css)
        self.assertIn("--rfma-top:56px", css)
        self.assertIn("padding-top:56px!important", css)
        self.assertNotIn("66px", css, "the app bar height must stay 56px")

    def test_collapse_ceiling_clears_the_extended_switcher(self) -> None:
        css = read("mobile_motion.css")
        self.assertIn("max-height:48px", css)
        self.assertIn("#appMain .top.rf-mobile-compact #rfTaskContext{opacity:0;max-height:0", css,
                      "the collapsed-header behaviour must stay intact")


class ImportContextRowTests(unittest.TestCase):
    def test_context_rows_separate_labels_from_values(self) -> None:
        js = read("import_export_workspace.js")
        self.assertIn("{class:'context-row'}", js)
        css = read("import_export_workspace.css")
        self.assertIn(".rf-import-page .context-bar .context-row{display:flex;align-items:baseline;gap:7px", css)


class TermListTitleTests(unittest.TestCase):
    def test_term_names_mirror_into_title(self) -> None:
        js = read("keyword-layout.js")
        self.assertIn("record.label.title = name;", js)

    def test_cache_tokens_follow_the_touched_files(self) -> None:
        html = read("index.html")
        for token in ("workspace_shell.css?v=20261206-who-name-wrap",
                      "analysis_workbench.css?v=20261216-team-rob-fix2-chart-shares",
                      "mobile_concept.css?v=20261206-task-context-tap",
                      "mobile_motion.css?v=20261206-task-context-tap",
                      "import_export_workspace.js?v=20261214-library-compaction-import-hold",
                      "import_export_workspace.css?v=20261206-checklist-inline-end",
                      "keyword-layout.js?v=20261206-keyword-editor-labels"):
            self.assertIn(token, html, token)


if __name__ == "__main__":
    unittest.main()
