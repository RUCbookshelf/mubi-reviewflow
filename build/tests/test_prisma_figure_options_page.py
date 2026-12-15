"""The flow figure options of the reconciliation block and of the manuscript panel.

The compact layout stays the default; the extended layout and the figure
language are chosen on the page. This file pins the sentences (ten languages and
Arabic) and the wiring of the page, and runs the two small rules that map the
interface language to the figure language. ``prisma_figure_options_browser.cjs``
drives the real page; ``test_prisma_figure_options.py`` covers the server side.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SNAPSHOT_UI = REPO / "custom_frontend" / "prisma_snapshot_ui.js"
SNAPSHOT_CSS = REPO / "custom_frontend" / "prisma_snapshot_ui.css"
SNAPSHOT_PACK = REPO / "custom_frontend" / "prisma_snapshot_locale.js"
MANUSCRIPT = REPO / "custom_frontend" / "analysis_manuscript.js"
ARABIC = REPO / "custom_frontend" / "arabic_locale.js"

SENTENCES = [
    "流程图版式",
    "紧凑版式",
    "扩展版式",
    "四个框：识别、初筛、全文评估、纳入。",
    "按来源分列，并列出排除理由与数量、未取得全文数。",
    "流程图语言",
    "跟随界面语言",
    "跟随稿件语言",
    "流程图只有中文和英文；界面是其他语言时，下载的流程图用英文。",
    "正在载入流程图…",
    "点击图片放大",
    "流程图：{0}",
]


def _cells(row: str) -> list[str]:
    """The single-quoted strings of one row of a locale file."""
    return [cell.replace("\\'", "'").replace("\\\\", "\\")
            for cell in re.findall(r"'((?:[^'\\]|\\.)*)'", row)]


class FigureOptionSentencesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = SNAPSHOT_PACK.read_text(encoding="utf-8").splitlines()
        cls.arabic = ARABIC.read_text(encoding="utf-8").splitlines()

    def test_every_sentence_exists_in_ten_languages(self):
        for sentence in SENTENCES:
            with self.subTest(sentence=sentence):
                rows = [line for line in self.pack if line.lstrip().startswith("['" + sentence + "',")]
                self.assertEqual(len(rows), 1, f"the reconciliation pack needs one row for {sentence!r}")
                row = _cells(rows[0])
                self.assertEqual(row[0], sentence)
                self.assertEqual(len(row), 10, row)
                for cell in row:
                    self.assertTrue(cell.strip(), row)
                    for mark in ("{0}", "{1}"):
                        self.assertEqual(cell.count(mark), sentence.count(mark), cell)

    def test_every_sentence_has_an_arabic_entry(self):
        for sentence in SENTENCES:
            with self.subTest(sentence=sentence):
                entries = [line for line in self.arabic if line.lstrip().startswith("'" + sentence + "':")]
                self.assertEqual(len(entries), 1, f"Arabic needs one entry for {sentence!r}")
                entry = _cells(entries[0])
                self.assertEqual(len(entry), 2, entries[0])
                self.assertEqual(entry[1].count("{0}"), sentence.count("{0}"))
                self.assertTrue(re.search(r"[\u0600-\u06ff]", entry[1]), entries[0])

    def test_the_fallback_sentence_names_the_two_languages(self):
        english = _cells(next(line for line in self.pack
                              if line.lstrip().startswith("['流程图只有中文和英文；界面是其他语言时，下载的流程图用英文。',")))[1]
        self.assertIn("Chinese and English", english)
        self.assertIn("English", english.split(";")[1])


class FigureOptionWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = SNAPSHOT_UI.read_text(encoding="utf-8")
        cls.css = SNAPSHOT_CSS.read_text(encoding="utf-8")
        cls.manuscript = MANUSCRIPT.read_text(encoding="utf-8")

    def _function(self, source: str, name: str) -> str:
        """The body of one function or arrow function of the page script, by name."""
        match = re.search(r"\n  (?:(?:async )?function " + re.escape(name) + r"\(|const " + re.escape(name) +
                          r" = (?:\([^)]*\)|[A-Za-z_]+) => \{).*?\n  \}", source, re.S)
        self.assertIsNotNone(match, f"{name} is not a top-level function of its module")
        return match.group(0)

    def test_compact_is_the_default_and_the_two_languages_can_be_chosen(self):
        options = re.search(r"const layoutSelect = node\('select'.*?\);\n", self.ui, re.S).group(0)
        self.assertEqual(re.findall(r"value: '([a-z]+)'", options), ["compact", "extended"])
        languages = re.search(r"const languageSelect = node\('select'.*?\);\n", self.ui, re.S).group(0)
        self.assertEqual(re.findall(r"value: '([A-Za-z-]*)'", languages), ["", "en", "zh-CN"])
        self.assertIn("node('option', 'English', {value: 'en'})", languages)
        self.assertIn("node('option', '中文', {value: 'zh-CN'})", languages)

    def test_preview_and_downloads_ask_for_the_same_options_and_selection(self):
        show = self._function(self.ui, "showFigure")
        download = self._function(self.ui, "figure")
        for body in (show, download):
            self.assertRegex(body, r"new URLSearchParams\(\{format[^}]*layout, lang: language, \.\.\.params\}\)")
        self.assertIn("{format: 'svg', layout, lang: language, ...params}", show)
        self.assertIn("{format, layout, lang: language, ...params}", download)
        self.assertIn("sameVersion(response.headers.get('X-ReviewFlow-Snapshot-Id'), params.snapshot_id);", show)
        self.assertIn("sameVersion(response.headers.get('X-ReviewFlow-Snapshot-Id'), params.snapshot_id);", download)

    def test_the_frame_of_the_preview_is_out_of_sight_while_it_carries_hidden(self):
        """The frame round the preview has a display of its own. The rule for "hidden" must
        outrank it, or an empty frame stays on the page while the figure loads or fails
        (what a visitor sees is pinned by the real-browser gate)."""
        show = self._function(self.ui, "showFigure")
        self.assertIn("figureOpen.hidden = figureOpenHint.hidden = true;", show,
                      "the frame is hidden before the figure is asked for")
        stylesheet = re.sub(r"/\*.*?\*/", "", self.css, flags=re.S)
        display_rules = [(selector.strip(), body) for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", stylesheet)
                         if re.search(r"display\s*:", body)]
        selectors = [selector for selector, _ in display_rules]
        self.assertIn(".rf-prisma-figure-open[hidden]", selectors, "the stylesheet has a rule for the hidden frame")
        for selector, body in display_rules:
            if selector == ".rf-prisma-figure-open[hidden]":
                self.assertRegex(body, r"display\s*:\s*none")
        self.assertGreater(selectors.index(".rf-prisma-figure-open[hidden]"), selectors.index(".rf-prisma-figure-open"),
                           "the rule for the hidden frame comes after the rule of the frame")

    def test_the_file_name_tells_the_layout_and_the_language(self):
        download = self._function(self.ui, "figure")
        self.assertIn("'prisma-flow' + (layout === 'extended' ? '.extended' : '') +", download)
        self.assertIn("(language === 'zh-CN' ? '.zh-CN' : '') + '.' + format", download)
        self.assertIn("layoutName(), FIGURE_LANGUAGES[language]].filter(Boolean).join(' · ')", download)

    def test_the_preview_says_what_it_shows_and_opens_large(self):
        show = self._function(self.ui, "showFigure")
        self.assertIn("[T('流程图预览'), layoutName(), FIGURE_LANGUAGES[language],", show)
        self.assertIn("window.RFPrismaSnapshots.exportContext()].join(' · ')", show)
        self.assertIn("figurePreview.alt = figureNote.textContent;", show)
        self.assertIn("'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)", show)
        self.assertIn("if (!active()) return;", show, "a late answer of another task or option is dropped")
        self.assertIn("figureDialog.showModal();", self.ui)
        self.assertIn("'aria-label': T('点击图片放大')", self.ui)
        self.assertIn(".rf-prisma-figure-large { max-width: 100%; max-height: calc(92vh - 7rem);", self.css)

    def test_without_a_choice_the_figure_follows_the_interface_language(self):
        """Chinese interfaces get the Chinese figure, every other one the English figure;
        a language that was chosen always wins."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not available")
        one_liner = re.search(r"\n  const interfaceHasFigure = (.*);", self.ui)
        self.assertIsNotNone(one_liner)
        rules = self._function(self.ui, "figureLanguage") + "\n  const interfaceHasFigure = " + one_liner.group(1) + ";"
        cases = [["zh-CN", "zh-CN", True], ["zh-TW", "zh-CN", True], ["zh", "zh-CN", True], ["en", "en", True],
                 ["en-GB", "en", True], ["fr", "en", False], ["ja", "en", False], ["ko", "en", False],
                 ["sr", "en", False], ["ar", "en", False], ["", "en", False]]
        script = ("const window = {RFLang: {get: () => globalThis.interface}};\n"
                  "const languageSelect = {value: ''};\n" + rules +
                  "\nfor (const [code, figure, hasFigure] of " + json.dumps(cases) + ") {\n"
                  "  globalThis.interface = code;\n"
                  "  if (figureLanguage() !== figure) throw new Error(code + ' gave ' + figureLanguage());\n"
                  "  if (interfaceHasFigure() !== hasFigure) throw new Error('interfaceHasFigure ' + code);\n"
                  "}\n"
                  "languageSelect.value = 'zh-CN';\n"
                  "if (figureLanguage() !== 'zh-CN') throw new Error('explicit Chinese');\n"
                  "console.log('ok');\n")
        with tempfile.TemporaryDirectory(prefix="rf_figure_rules_") as work:
            # The script is the only file of a new folder.
            path = Path(work, "rules.js")
            path.write_text(script, encoding="utf-8")
            run = subprocess.run([node, str(path)], cwd=work, capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])

    def test_the_fallback_sentence_is_shown_only_when_it_applies(self):
        hints = self._function(self.ui, "syncFigureHints")
        self.assertIn("languageHint.textContent = T('流程图只有中文和英文；界面是其他语言时，下载的流程图用英文。');", hints)
        self.assertIn("languageHint.hidden = !!languageSelect.value || interfaceHasFigure();", hints)
        self.assertIn("layoutSelect.addEventListener('change', refreshFigure);", self.ui)
        self.assertIn("languageSelect.addEventListener('change', refreshFigure);", self.ui)
        self.assertIn("document.addEventListener('reviewflow:language-changed', refreshFigure);", self.ui)
        clear = self._function(self.ui, "clear")
        self.assertIn("figureRequest++;", clear, "a late figure of the old task must not be shown")

    def test_the_block_shows_the_options_with_the_counts(self):
        self.assertIn("content.replaceChildren(figureOptions, figureHint, languageHint, figureNote, figureOpen, figureOpenHint, actions);",
                      self.ui)
        self.assertIn("syncFigureHints();\n    void showFigure();", self.ui)
        self.assertIn("section.append(title, controls, status, owner, content, figureDialog);", self.ui)

    def test_the_manuscript_panel_sends_the_same_options(self):
        self.assertIn("const FIGURE_LAYOUTS = [['compact', '紧凑版式'], ['extended', '扩展版式']];", self.manuscript)
        self.assertIn("const FIGURE_LANGUAGES = [['', '跟随稿件语言'], ['en', 'English'], ['zh-CN', '中文']];", self.manuscript)
        # An empty language means "as the manuscript": nothing is sent, so no
        # undefined reaches the query string.
        self.assertIn("return { figure_layout: figLayoutSel.value, ...(figLangSel.value ? { figure_lang: figLangSel.value } : {}) };",
                      self.manuscript)
        self.assertEqual(self.manuscript.count("...figureParams(),"), 2, "generate body and preview query")
        self.assertIn("figureChoice(response.headers.get('X-ReviewFlow-Figure-Layout'), response.headers.get('X-ReviewFlow-Figure-Language'))",
                      self.manuscript)
        self.assertIn("figCheck.addEventListener('change', () => { figLayoutSel.disabled = figLangSel.disabled = !figCheck.checked; });",
                      self.manuscript)


if __name__ == "__main__":
    unittest.main(verbosity=2)
