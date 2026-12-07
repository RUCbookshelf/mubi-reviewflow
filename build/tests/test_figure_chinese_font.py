"""Figures with Chinese, Japanese or Korean text keep their characters on Windows.

svglib draws a run of text in one font and does not fall back per glyph, so
such figures lost these characters in PNG and PDF downloads and in Word
exports. A Chinese font is named first for these figures only; figures without
such text are converted exactly as before.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from coscreen import svg_render

FAMILY = 'font-family="DejaVu Sans, Arial, sans-serif"'


def figure(text: str) -> bytes:
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="40">'
            f'<text x="4" y="26" {FAMILY} font-size="18">{text}</text></svg>').encode("utf-8")


ASCII = figure("Reports sought")
CHINESE = figure("纳入的研究")


def ink(png: bytes) -> int:
    """Number of dark pixels: 0 when nothing was drawn."""
    from PIL import Image
    return sum(1 for value in Image.open(io.BytesIO(png)).convert("L").tobytes() if value < 200)


class FigureFontSwitchTests(unittest.TestCase):
    def tearDown(self):
        svg_render._font_source = None
        svg_render._font_lacks_minus = False

    def test_figures_without_such_text_are_returned_unchanged(self):
        with mock.patch.object(svg_render, "figure_font_source", return_value="system"):
            self.assertEqual(ASCII, svg_render.with_figure_font(ASCII))

    def test_such_figures_name_the_chinese_font_first(self):
        with mock.patch.object(svg_render, "figure_font_source", return_value="system"):
            self.assertEqual(CHINESE.replace(b'font-family="', b'font-family="ReviewFlowCJK, '),
                             svg_render.with_figure_font(CHINESE))

    def test_without_a_chinese_font_nothing_changes(self):
        with mock.patch.object(svg_render, "figure_font_source", return_value=None):
            self.assertEqual(CHINESE, svg_render.with_figure_font(CHINESE))

    def test_the_typographic_minus_is_replaced_only_when_the_font_lacks_it(self):
        svg = figure("−0.5 的研究")
        with mock.patch.object(svg_render, "figure_font_source", return_value="system"):
            with mock.patch.object(svg_render, "_font_lacks_minus", True):
                self.assertEqual(figure("−0.5"), svg_render.with_figure_font(figure("−0.5")))
                self.assertIn(b"-0.5", svg_render.with_figure_font(svg))
            with mock.patch.object(svg_render, "_font_lacks_minus", False):
                self.assertIn("−0.5 的研究".encode(), svg_render.with_figure_font(svg))

    def test_rarer_characters_count_as_such_text_too(self):
        for text in ("𠀀", "㈱", "ﾊﾝ"):
            self.assertTrue(svg_render.has_cjk(text), text)
        for text in ("Reports — 3 · 4", "−0.5"):
            self.assertFalse(svg_render.has_cjk(text), text)


class FakeFace:
    def __init__(self, name, path, subfontIndex=0):
        self.name, self.path = name, path
        glyphs = () if Path(path).name in WITHOUT_MINUS else (0x2212,)
        self.face = SimpleNamespace(charToGlyph=dict.fromkeys(glyphs, 1))


WITHOUT_MINUS = set()


@unittest.skipUnless(sys.platform == "win32",
                     "the font is looked up for the svglib conversion, which exists on Windows only")
class FigureFontLookupTests(unittest.TestCase):
    """Where the font comes from, checked with stand-ins for the real fonts."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rf_figure_fonts_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "assets").mkdir()
        (self.root / "Fonts").mkdir()
        self.registrations = []
        self.unreadable = set()
        self.addCleanup(WITHOUT_MINUS.clear)
        import inspect

        import reportlab.pdfbase.ttfonts as ttfonts
        import svglib.fonts

        def load(name, path, subfontIndex=0):
            if Path(path).name in self.unreadable:
                raise OSError("not a TrueType font")
            return FakeFace(name, path)

        def register(family, normal, bold=None, italic=None, bolditalic=None):
            self.registrations.append((family, Path(normal).name, Path(bold).name))

        # The stand-in takes what svglib's method takes: file paths.
        parameters = inspect.signature(svglib.fonts.FontMap.register_font_family).parameters
        self.assertEqual(["family", "normal", "bold", "italic", "bolditalic"],
                         list(parameters)[1:])
        for patch in (mock.patch.object(svg_render, "__file__", str(self.root / "svg_render.py")),
                      mock.patch.dict(os.environ, {"WINDIR": str(self.root)}),
                      mock.patch.object(svg_render, "_font_source", None),
                      mock.patch.object(svg_render, "_font_lacks_minus", False),
                      mock.patch.object(ttfonts, "TTFont", side_effect=load),
                      mock.patch.object(svglib.fonts, "get_global_font_map", return_value=(
                          SimpleNamespace(register_font_family=register)))):
            patch.start()
            self.addCleanup(patch.stop)

    def touch(self, *names: str) -> None:
        for name in names:
            Path(self.root, *name.split("/")).write_bytes(b"stand-in")

    def test_a_bundled_font_is_preferred_over_the_system_font(self):
        self.touch("assets/figure-cjk.ttf", "assets/figure-cjk-bold.ttf", "Fonts/Deng.ttf")
        self.assertEqual("bundled", svg_render.figure_font_source())
        self.assertEqual([("ReviewFlowCJK", "figure-cjk.ttf", "figure-cjk-bold.ttf")],
                         self.registrations)

    def test_the_system_font_is_used_when_nothing_is_bundled(self):
        self.touch("Fonts/msyh.ttc", "Fonts/msyhbd.ttc", "Fonts/simhei.ttf")
        self.assertEqual("system", svg_render.figure_font_source())
        self.assertEqual([("ReviewFlowCJK", "msyh.ttc", "msyhbd.ttc")], self.registrations)

    def test_a_font_without_a_bold_face_is_used_for_both_weights(self):
        self.touch("Fonts/simhei.ttf")
        self.assertEqual("system", svg_render.figure_font_source())
        self.assertEqual([("ReviewFlowCJK", "simhei.ttf", "simhei.ttf")], self.registrations)

    def test_an_unreadable_font_is_skipped(self):
        self.touch("assets/figure-cjk.ttf", "Fonts/Deng.ttf", "Fonts/Dengb.ttf")
        self.unreadable.add("figure-cjk.ttf")
        self.assertEqual("system", svg_render.figure_font_source())
        self.assertEqual(["Deng.ttf"], [entry[1] for entry in self.registrations])

    def test_without_any_font_figures_keep_their_fonts(self):
        self.assertIsNone(svg_render.figure_font_source())
        self.assertEqual(CHINESE, svg_render.with_figure_font(CHINESE))

    def test_the_font_is_looked_up_once(self):
        self.touch("Fonts/Deng.ttf")
        with mock.patch.object(svg_render, "_register_figure_font",
                               wraps=svg_render._register_figure_font) as lookup:
            svg_render.figure_font_source()
            svg_render.figure_font_source()
        self.assertEqual(1, lookup.call_count)

    def test_a_font_without_the_typographic_minus_is_noted(self):
        self.touch("Fonts/Deng.ttf", "Fonts/Dengb.ttf")
        self.assertEqual("system", svg_render.figure_font_source())
        self.assertFalse(svg_render._font_lacks_minus)
        WITHOUT_MINUS.add("Deng.ttf")
        svg_render._font_source = None
        self.assertEqual("system", svg_render.figure_font_source())
        self.assertTrue(svg_render._font_lacks_minus)


@unittest.skipUnless(sys.platform == "win32", "the svglib conversion path exists on Windows only")
class FigureFontRenderingTests(unittest.TestCase):
    def setUp(self):
        svg_render._font_source = None
        if not svg_render.figure_font_source():
            self.skipTest("no Chinese TrueType font on this machine")

    def test_chinese_text_is_drawn_and_kept_in_the_pdf_text(self):
        from pypdf import PdfReader
        from custom_backend import figure_exports
        self.assertGreater(ink(svg_render.svg_to_png(CHINESE, 320)), 50)
        pdf = figure_exports._svg_to_pdf(CHINESE.decode("utf-8"))
        self.assertIn("纳入的研究", PdfReader(io.BytesIO(pdf)).pages[0].extract_text())

    def test_bold_and_italic_chinese_text_is_drawn_too(self):
        for style in (b' font-weight="bold"', b' font-style="italic"'):
            svg = CHINESE.replace(b'font-size="18"', b'font-size="18"' + style)
            self.assertGreater(ink(svg_render.svg_to_png(svg, 320)), 50, style)

    def test_no_character_of_a_chinese_figure_is_dropped(self):
        from pypdf import PdfReader
        from custom_backend import figure_exports
        svg = CHINESE.replace("纳入的研究".encode(), "纳入 −0.5 的研究".encode())
        pdf = figure_exports._svg_to_pdf(svg.decode("utf-8"))
        text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        self.assertIn("纳入", text)
        self.assertNotIn("\x00", text)

    def test_only_figures_with_such_text_reach_the_converter_changed(self):
        import reportlab.graphics
        import svglib.svglib
        seen = []

        def convert(stream):
            seen.append(stream.read())
            return SimpleNamespace(width=160)

        # The PNG bytes of a text figure are not repeated exactly, so the
        # figure is read where it enters the converter.
        for source in ("system", None):
            with (
                mock.patch.object(svg_render, "figure_font_source", return_value=source),
                mock.patch.object(svglib.svglib, "svg2rlg", side_effect=convert),
                mock.patch.object(reportlab.graphics.renderPM, "drawToString",
                                  return_value=b"png"),
            ):
                svg_render.svg_to_png(ASCII, 320)
                svg_render.svg_to_png(CHINESE, 320)
        self.assertEqual([ASCII, CHINESE.replace(b'font-family="', b'font-family="ReviewFlowCJK, '),
                          ASCII, CHINESE], seen)


if __name__ == "__main__":
    unittest.main()
