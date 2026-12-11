"""Figures with Chinese, Japanese or Korean text keep their characters.

svglib (Windows) and Cairo (Linux, macOS) each draw a text element in one
font and do not fall back per glyph, so such figures lost these characters in
PNG and PDF downloads and in Word exports: on Windows entirely, on the other
systems as empty boxes. A font with these characters is named first for these
figures only; figures without such text are converted exactly as before.

The font is the one shipped with the application (``test_figure_bundled_fonts``
covers it and Korean text). This file covers the switch that hands the
figures back to the fonts of the machine, which was the only behaviour
before, and the conversions themselves.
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
#: The shipped fonts switched off: the machine's fonts, as before they existed.
MACHINE_FONTS = mock.patch.object(svg_render, "BUNDLED_FIGURE_FONTS", False)


def figure(text: str) -> bytes:
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="40">'
            f'<text x="4" y="26" {FAMILY} font-size="18">{text}</text></svg>').encode("utf-8")


ASCII = figure("Reports sought")
CHINESE = figure("纳入的研究")


def ink(png: bytes) -> int:
    """Number of dark pixels: 0 when nothing was drawn."""
    from PIL import Image
    return sum(1 for value in Image.open(io.BytesIO(png)).convert("L").tobytes() if value < 200)


def changed_pixels(left: bytes, right: bytes) -> int:
    """How many pixels two transparent PNGs differ in, each laid on white paper."""
    from PIL import Image, ImageChops
    pictures = []
    for png in (left, right):
        with Image.open(io.BytesIO(png)) as image:
            paper = Image.new("RGBA", image.size, "white")
            pictures.append(Image.alpha_composite(paper, image.convert("RGBA")).convert("L"))
    return sum(1 for value in ImageChops.difference(*pictures).tobytes() if value > 32)


class FigureFontSwitchTests(unittest.TestCase):
    def tearDown(self):
        svg_render._font_source = None
        svg_render._font_lacks_minus = False
        svg_render._hangul = None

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


class FigureFontLookupTests(unittest.TestCase):
    """Where the font comes from, checked with stand-ins for the real fonts.

    The shipped fonts are switched off here, so this is the lookup on the
    machine; ``test_figure_bundled_fonts`` has the shipped fonts.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rf_figure_fonts_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "assets" / "figure-fonts").mkdir(parents=True)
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
                      MACHINE_FONTS,
                      mock.patch.object(svg_render, "_font_source", None),
                      mock.patch.object(svg_render, "_font_lacks_minus", False),
                      mock.patch.object(svg_render, "_hangul", False),
                      mock.patch.object(ttfonts, "TTFont", side_effect=load),
                      mock.patch.object(svglib.fonts, "get_global_font_map", return_value=(
                          SimpleNamespace(register_font_family=register)))):
            patch.start()
            self.addCleanup(patch.stop)

    def touch(self, *names: str) -> None:
        for name in names:
            Path(self.root, *name.split("/")).write_bytes(b"stand-in")

    def test_a_bundled_font_is_preferred_over_the_system_font(self):
        """With the shipped fonts switched on they win over the machine."""
        self.touch("assets/figure-fonts/NotoSansSC-Regular.ttf",
                   "assets/figure-fonts/NotoSansSC-Bold.ttf", "Fonts/Deng.ttf")
        with mock.patch.object(svg_render, "BUNDLED_FIGURE_FONTS", True):
            self.assertEqual("bundled", svg_render.figure_font_source())
        self.assertEqual([("ReviewFlowCJK", "NotoSansSC-Regular.ttf", "NotoSansSC-Bold.ttf")],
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
        self.touch("Fonts/Deng.ttf", "Fonts/Dengb.ttf")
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
    """The conversions with the shipped font (the machine's fonts are not asked)."""

    def setUp(self):
        svg_render._font_source = None
        if svg_render.figure_font_source() != "bundled":
            self.skipTest("the shipped Chinese font is not next to the module")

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


# ---- Linux and macOS: an installed family comes first -----------------------

class InstalledFamilyTests(unittest.TestCase):
    """Which family comes first, checked with a stand-in for the font engine.

    The shipped fonts are switched off: this is the lookup among the families
    a machine has installed.
    """

    def setUp(self):
        MACHINE_FONTS.start()
        self.addCleanup(MACHINE_FONTS.stop)

    def tearDown(self):
        svg_render._family_draws.cache_clear()
        svg_render._told = False

    def test_figures_without_such_text_are_returned_unchanged(self):
        with mock.patch.object(svg_render, "_family_draws", return_value=True):
            self.assertEqual(ASCII, svg_render.with_installed_family(ASCII))

    def test_such_figures_name_the_first_family_that_has_every_character(self):
        # The first family lacks the pathway separator, the second has all.
        def draws(family, characters):
            return family == "Source Han Sans SC" or "·" not in characters

        families = ("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei")
        svg = figure("数据库 · 15")
        with (mock.patch.object(svg_render, "INSTALLED_CJK_FAMILIES", families),
              mock.patch.object(svg_render, "_family_draws", side_effect=draws) as asked):
            self.assertEqual(svg.replace(b'font-family="', b'font-family="Source Han Sans SC, '),
                             svg_render.with_installed_family(svg))
        self.assertEqual([("Noto Sans CJK SC", "·库据数"),
                          ("Source Han Sans SC", "·库据数")],
                         sorted((call.args[0], "".join(sorted(call.args[1])))
                                for call in asked.call_args_list))

    def test_without_such_a_family_nothing_changes(self):
        with mock.patch.object(svg_render, "_family_draws", return_value=False):
            self.assertEqual(CHINESE, svg_render.with_installed_family(CHINESE))
            self.assertIsNone(svg_render.installed_figure_family(CHINESE))

    def test_the_font_engine_cannot_be_asked_means_no_family(self):
        with mock.patch.dict(sys.modules, {"cairocffi": None}):
            # An import that finds None in sys.modules raises ImportError.
            self.assertFalse(svg_render._family_draws("Noto Sans CJK SC", "纳入"))
        svg_render._family_draws.cache_clear()

    def test_text_can_be_drawn_follows_the_family_and_the_platform(self):
        from types import SimpleNamespace
        families = SimpleNamespace(family=None)
        with (mock.patch.object(svg_render, "_family_draws",
                                side_effect=lambda family, characters: family == families.family),
              mock.patch.object(svg_render, "figure_font_source", return_value=None) as windows):
            for platform in ("linux", "darwin"):
                families.family = None
                with mock.patch.object(svg_render.sys, "platform", platform):
                    self.assertFalse(svg_render.text_can_be_drawn("纳入的研究"), platform)
                    families.family = "Noto Sans CJK SC"
                    self.assertTrue(svg_render.text_can_be_drawn("纳入的研究"), platform)
            with mock.patch.object(svg_render.sys, "platform", "win32"):
                self.assertFalse(svg_render.text_can_be_drawn("纳入的研究"))
                windows.return_value = "system"
                self.assertTrue(svg_render.text_can_be_drawn("纳入的研究"))
        for text in ("Reports sought", "— 3 · 4"):
            self.assertTrue(svg_render.text_can_be_drawn(text), text)

    def test_png_and_pdf_conversions_receive_the_family_first(self):
        from custom_backend import figure_exports
        seen = []
        fake = SimpleNamespace(
            svg2png=lambda **kwargs: seen.append(kwargs["bytestring"]) or b"png",
            svg2pdf=lambda **kwargs: seen.append(kwargs["bytestring"]) or b"%PDF-fake")
        with (mock.patch.object(svg_render.sys, "platform", "linux"),
              mock.patch.dict(sys.modules, {"cairosvg": fake}),
              mock.patch.object(svg_render, "_family_draws", return_value=True)):
            svg_render.svg_to_png(CHINESE, 320)
            svg_render.svg_to_png(ASCII, 320)
            figure_exports._svg_to_pdf(CHINESE.decode("utf-8"))
            figure_exports._svg_to_pdf(ASCII.decode("utf-8"))
        self.assertEqual([CHINESE.replace(b'font-family="', b'font-family="Noto Sans CJK SC, '),
                          ASCII,
                          CHINESE.replace(b'font-family="', b'font-family="Noto Sans CJK SC, '),
                          ASCII], seen)


@unittest.skipIf(sys.platform == "win32",
                 "the Cairo conversion is used on Linux and macOS only")
class InstalledFamilyRenderingTests(unittest.TestCase):
    def setUp(self):
        if svg_render.installed_figure_family(CHINESE) is None:
            self.skipTest("no installed family with Chinese characters on this machine")

    def test_chinese_text_is_drawn_and_kept_in_the_pdf_text(self):
        import cairosvg
        from pypdf import PdfReader
        from custom_backend import figure_exports
        # What the unchanged figure gives: every character as an empty box.
        unchanged = cairosvg.svg2png(bytestring=CHINESE, output_width=320)
        self.assertGreater(changed_pixels(svg_render.svg_to_png(CHINESE, 320), unchanged), 50)
        pdf = figure_exports._svg_to_pdf(CHINESE.decode("utf-8"))
        self.assertIn("纳入的研究", PdfReader(io.BytesIO(pdf)).pages[0].extract_text())

    def test_different_characters_are_drawn_as_different_pictures(self):
        """Empty boxes look the same whatever the characters are: two strings
        of equal length would give the same picture."""
        self.assertGreater(changed_pixels(svg_render.svg_to_png(figure("纳入的研究"), 320),
                                          svg_render.svg_to_png(figure("去除重复后"), 320)), 50)


if __name__ == "__main__":
    unittest.main()
