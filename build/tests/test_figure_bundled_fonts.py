# -*- coding: utf-8 -*-
"""Figures are drawn with the fonts shipped next to the module.

A figure with Chinese, Japanese or Korean text used to lose those characters
on a machine without such fonts (empty boxes or nothing), and Korean on every
machine, because no Chinese font has it. The application now ships Noto Sans
SC (Chinese) and Noto Sans KR (Korean), both under the SIL Open Font License,
and finds them itself. This file pins:

* the shipped files: size, SHA-256, completeness and coverage, the licence
  texts next to them, the third-party notice that names them;
* that a machine's own font is never taken for a shipped one, and that the
  switch hands the figures back to the machine's fonts;
* that a line with Korean text is redrawn as consecutive single-font
  elements that read as one line and keep their anchor;
* the conversions on Windows (the real files and the real converters);
* the conversions on Linux and macOS with a stand-in for the font engine;
* that the release payload check knows the fonts and asks for them only
  where the tree ships them.

All data is synthetic. Run: ``pytest build/tests/test_figure_bundled_fonts.py -q``.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from coscreen import manuscript_builder as mb
from coscreen import runtime_switches, svg_render

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "coscreen" / "assets" / "figure-fonts"
WINDOWS = sys.platform == "win32"

#: The files as they were measured before they were shipped: (bytes, SHA-256).
SHIPPED = {
    "NotoSansSC-Regular.ttf": (10559284, "d45f67f0a7c0ca3f256950777ce6a61cc7ce5f9696d02900cbbaac25f8aa7d16"),
    "NotoSansSC-Bold.ttf": (10549020, "9a38ae0ab28cd5a256f9ea8e00dedc688aac17f7915fcb000572990afa956b96"),
    "NotoSansKR-Regular.ttf": (6191364, "b4a747e78805bc25b610dcfc3003cb5fb2e2ec034763774b24216ed15889eef4"),
    "NotoSansKR-Bold.ttf": (6189424, "c76f806dc46b8e7981410cb083801f7f124b7f8bc0d181cdae80e78f16d0e9cc"),
}
CHINESE = {"regular": "NotoSansSC-Regular.ttf", "bold": "NotoSansSC-Bold.ttf"}
KOREAN = {"regular": "NotoSansKR-Regular.ttf", "bold": "NotoSansKR-Bold.ttf"}

FAMILY = 'font-family="DejaVu Sans, Arial, sans-serif"'


def line(text: str, x: float = 200, anchor: str = "middle", bold: bool = False, size: int = 12,
         width: int = 400) -> bytes:
    weight = ' font-weight="bold"' if bold else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="40">'
            f'<text x="{x}" y="26" {FAMILY} font-size="{size}" text-anchor="{anchor}" '
            f'fill="#1f364c"{weight}>{text}</text></svg>').encode("utf-8")


def elements(svg: bytes) -> list[tuple[dict[str, str], str]]:
    """(attributes, text) of every text element, in document order."""
    return [({name: value for name, value in re.findall(r'([\w-]+)="([^"]*)"', attributes)}, text)
            for attributes, text in re.findall(r"<text([^>]*)>([^<]*)</text>", svg.decode("utf-8"))]


def ink(png: bytes) -> int:
    from PIL import Image
    return sum(1 for value in Image.open(io.BytesIO(png)).convert("L").tobytes() if value < 200)


def ink_box(png: bytes) -> tuple[int, int]:
    """Left and right edge of the dark pixels of a one-line picture."""
    from PIL import Image
    picture = Image.open(io.BytesIO(png)).convert("L")
    xs = [x for y in range(picture.size[1]) for x in range(picture.size[0])
          if picture.getpixel((x, y)) < 160]
    return min(xs), max(xs)


def crop(png: bytes, centre: float, width: float):
    """The strip of a picture (four times its figure) around ``centre`` with
    ``width`` figure pixels and 2 picture pixels on each side."""
    from PIL import Image
    picture = Image.open(io.BytesIO(png)).convert("L")
    left = round(centre * 4 - width * 2) - 2
    return picture.crop((left, 0, left + round(width * 4) + 4, picture.size[1]))


def differing(pictures: tuple) -> int:
    """How many pixels two equally sized grey pictures differ in."""
    from PIL import ImageChops
    return sum(1 for value in ImageChops.difference(*pictures).tobytes() if value > 32)


def pdf_facts(pdf: bytes) -> tuple[str, set[str]]:
    from pypdf import PdfReader
    page = PdfReader(io.BytesIO(pdf)).pages[0]
    fonts = {str(font.get_object().get("/BaseFont")) for font in page["/Resources"]["/Font"].values()}
    return page.extract_text(), fonts


def figure_switch_in_a_fresh_process(value: str | None) -> tuple[bool, bool]:
    """``(runtime_switches.BUNDLED_FIGURE_FONTS, svg_render.BUNDLED_FIGURE_FONTS)``
    of a fresh interpreter: the switch is read once at import, so whether the
    constant itself follows the environment can only be seen in a new process."""
    environment = dict(os.environ)
    environment.pop("REVIEWFLOW_BUNDLED_FIGURE_FONTS", None)
    if value is not None:
        environment["REVIEWFLOW_BUNDLED_FIGURE_FONTS"] = value
    environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c",
         "import json\n"
         "import coscreen.runtime_switches, coscreen.svg_render\n"
         "print(json.dumps([bool(coscreen.runtime_switches.BUNDLED_FIGURE_FONTS),"
         " bool(coscreen.svg_render.BUNDLED_FIGURE_FONTS)]))"],
        cwd=str(ROOT), env=environment, capture_output=True, text=True,
        encoding="utf-8", timeout=300, check=True)
    return tuple(json.loads(done.stdout))


class FreshState:
    """The font lookup starts over: where the fonts come from is looked up once."""

    def __init__(self):
        self.saved = (svg_render._font_source, svg_render._font_lacks_minus,
                      svg_render._hangul, svg_render._told)
        svg_render._font_source = svg_render._hangul = None
        svg_render._font_lacks_minus, svg_render._told = False, False

    def restore(self):
        (svg_render._font_source, svg_render._font_lacks_minus,
         svg_render._hangul, svg_render._told) = self.saved


class Face:
    """What the registration reads from a font file: whether it has the minus."""

    def __init__(self, path):
        self.face = SimpleNamespace(charToGlyph={0x2212: 1})


# ---------------------------------------------------------------------------
# The shipped files
# ---------------------------------------------------------------------------

class ShippedFontFilesTests(unittest.TestCase):
    def test_the_shipped_files_are_the_measured_complete_fonts(self):
        """Size, hash and completeness are pinned: a file cut short or replaced
        by a subset keeps drawing the characters of a test figure but not the
        ones a user types."""
        for name, (size, digest) in SHIPPED.items():
            with self.subTest(font=name):
                data = (FOLDER / name).read_bytes()
                self.assertEqual(size, len(data))
                self.assertEqual(digest, hashlib.sha256(data).hexdigest())
                count = struct.unpack_from(">H", data, 4)[0]
                tables = [struct.unpack_from(">4sIII", data, 12 + 16 * index) for index in range(count)]
                self.assertIn(b"glyf", [table[0] for table in tables], "TrueType outlines")
                self.assertLessEqual(max(offset + length for _tag, _checksum, offset, length in tables),
                                     len(data), "every table the directory declares is inside the file")

    def test_the_fonts_cover_the_characters_figures_need(self):
        common = "研究筛选流程图纳入的记录未取得全文评估拟获取排除理由重复初筛题录摘要数据库注册库其他来源"
        rare = "龘靐齉爨黟黠鼗鼍彟彠燚朤㵘㙟䲜䲍䲰䆵䲲㽞㿟䆐䉪䊤䋱䌓䍃䎖䏝䐃䑤䒑䓿䔈䕃䖇䗈䘏䙮䚡䛀䜀䝝䞆䟟䠢䡡䢣䣐䤞䥑䦞䧧䨻䩳䪄䫄䬰䭀䯄䰱䱱䲔䳱䴅䵍䶎"
        for weight in ("regular", "bold"):
            code_points, _advances, _units = svg_render._font_metrics(str(FOLDER / CHINESE[weight]))
            with self.subTest(font=CHINESE[weight]):
                for text in (common, rare, "−（）：；，。、《》【】", "Reports n = 12", "カナかな"):
                    self.assertFalse([char for char in text if ord(char) not in code_points], text)
                han = sum(1 for code in range(0x4E00, 0xA000) if code in code_points)
                self.assertGreaterEqual(han, 20900)
                self.assertFalse(any(code in code_points for code in range(0xAC00, 0xD7A4)),
                                 "the Chinese font has no Korean, which is why there is a second font")
            code_points, _advances, _units = svg_render._font_metrics(str(FOLDER / KOREAN[weight]))
            with self.subTest(font=KOREAN[weight]):
                self.assertEqual(11172, sum(1 for code in range(0xAC00, 0xD7A4) if code in code_points))
                for text in ("연구 선별 제외 후향적 대상이 맞지 않음", "Reports n = 12 − 3", "カナかな"):
                    self.assertFalse([char for char in text if ord(char) not in code_points], text)
                self.assertNotIn(ord("筛"), code_points, "the Korean font has no simplified Chinese")

    def test_the_licence_texts_sit_next_to_the_fonts_and_are_named_in_the_notices(self):
        for family in ("NotoSansSC", "NotoSansKR"):
            with self.subTest(family=family):
                text = (FOLDER / f"{family}-OFL.txt").read_text(encoding="utf-8")
                self.assertIn("SIL OPEN FONT LICENSE Version 1.1", text)
                self.assertIn("Copyright 2014-2021 Adobe", text)
        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        for name in (*SHIPPED, "NotoSansSC-OFL.txt", "NotoSansKR-OFL.txt", "coscreen/assets/figure-fonts/"):
            self.assertIn(name, notices)

    def test_the_fonts_are_switched_on_unless_the_environment_switches_them_off(self):
        self.assertTrue(svg_render.BUNDLED_FIGURE_FONTS)
        self.assertEqual(runtime_switches._switch("BUNDLED_FIGURE_FONTS"),
                         runtime_switches.BUNDLED_FIGURE_FONTS)
        for value, expected in (("off", False), ("OFF", False), ("", True), ("on", True)):
            with self.subTest(value=value), mock.patch.dict(
                    os.environ, {"REVIEWFLOW_BUNDLED_FIGURE_FONTS": value}):
                self.assertEqual(expected, runtime_switches._switch("BUNDLED_FIGURE_FONTS"))
        for value, expected in (("off", False), ("on", True), (None, True)):
            with self.subTest(value=value):
                self.assertEqual((expected, expected),
                                 figure_switch_in_a_fresh_process(value))


class MachineFontNeverStandsInTests(unittest.TestCase):
    """The lookup, checked with stand-ins for the real fonts."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rf_shipped_fonts_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "assets" / "figure-fonts").mkdir(parents=True)
        (self.root / "Fonts").mkdir()
        self.registrations = []
        self.unreadable = set()
        state = FreshState()
        self.addCleanup(state.restore)

        import reportlab.pdfbase.ttfonts as ttfonts
        import svglib.fonts

        def load(name, path, subfontIndex=0):
            if Path(path).name in self.unreadable:
                raise OSError("not a TrueType font")
            return Face(path)

        def register(family, normal, bold=None, italic=None, bolditalic=None):
            self.registrations.append((family, Path(normal).name, Path(bold).name))

        map_ = mock.Mock()
        map_.register_font_family.side_effect = register
        for patch in (mock.patch.object(svg_render, "__file__", str(self.root / "svg_render.py")),
                      mock.patch.dict(os.environ, {"WINDIR": str(self.root)}),
                      mock.patch.object(svg_render, "BUNDLED_FIGURE_FONTS", True),
                      mock.patch.object(ttfonts, "TTFont", side_effect=load),
                      mock.patch.object(svglib.fonts, "get_global_font_map", return_value=map_)):
            patch.start()
            self.addCleanup(patch.stop)

    def touch(self, *names: str) -> None:
        for name in names:
            Path(self.root, *name.split("/")).write_bytes(b"stand-in")

    def test_a_missing_shipped_font_is_not_replaced_by_a_font_of_the_machine(self):
        self.touch("Fonts/Deng.ttf", "Fonts/Dengb.ttf")
        self.assertIsNone(svg_render.figure_font_source())
        self.assertEqual([], self.registrations)

    def test_an_unreadable_shipped_font_is_not_replaced_by_a_font_of_the_machine(self):
        self.touch("assets/figure-fonts/NotoSansSC-Regular.ttf",
                   "assets/figure-fonts/NotoSansSC-Bold.ttf", "Fonts/Deng.ttf")
        self.unreadable.update(CHINESE.values())
        self.assertIsNone(svg_render.figure_font_source())
        self.assertEqual([], self.registrations)

    def test_the_korean_font_is_registered_next_to_the_shipped_chinese_font(self):
        for name in (*CHINESE.values(), *KOREAN.values()):
            self.touch("assets/figure-fonts/" + name)
        self.touch("Fonts/Deng.ttf")
        self.assertEqual("bundled", svg_render.figure_font_source())
        self.assertEqual(KOREAN, dict(zip(("regular", "bold"),
                                          (Path(path).name for path in svg_render.hangul_font()))))
        self.assertEqual([("ReviewFlowCJK", "NotoSansSC-Regular.ttf", "NotoSansSC-Bold.ttf"),
                          ("ReviewFlowHangul", "NotoSansKR-Regular.ttf", "NotoSansKR-Bold.ttf")],
                         self.registrations)

    def test_no_korean_font_without_its_files_or_next_to_a_machines_font(self):
        for name in CHINESE.values():
            self.touch("assets/figure-fonts/" + name)
        self.assertEqual("bundled", svg_render.figure_font_source())
        self.assertIsNone(svg_render.hangul_font())
        self.assertEqual(["ReviewFlowCJK"], [entry[0] for entry in self.registrations])
        for name in KOREAN.values():                           # shipped, but unreadable
            self.touch("assets/figure-fonts/" + name)
        self.unreadable.update(KOREAN.values())
        svg_render._font_source = svg_render._hangul = None
        self.assertEqual("bundled", svg_render.figure_font_source())
        self.assertIsNone(svg_render.hangul_font())
        self.assertEqual(["ReviewFlowCJK", "ReviewFlowCJK"], [entry[0] for entry in self.registrations])
        self.touch("Fonts/Deng.ttf")
        self.unreadable.clear()
        with mock.patch.object(svg_render, "BUNDLED_FIGURE_FONTS", False):
            svg_render._font_source = svg_render._hangul = None
            self.assertEqual("system", svg_render.figure_font_source())
            self.assertIsNone(svg_render.hangul_font())
        self.assertNotIn("ReviewFlowHangul", [entry[0] for entry in self.registrations])
        # With the switch on, the Korean font belongs to the shipped Chinese
        # one: while the shipped Chinese files are missing, a machine's
        # Deng.ttf must not stand in for them, and the shipped Korean files
        # alone must not bring the Korean font back.
        for name in CHINESE.values():
            (self.root / "assets" / "figure-fonts" / name).unlink()
        svg_render._font_source = svg_render._hangul = None
        self.assertIsNone(svg_render.figure_font_source())
        self.assertIsNone(svg_render.hangul_font())
        self.assertNotIn("ReviewFlowHangul", [entry[0] for entry in self.registrations])


# ---------------------------------------------------------------------------
# Lines with Korean text
# ---------------------------------------------------------------------------

MIXED = "全文排除：연구 대상이 맞지 않음（研究对象不符）: n = 3"
TENTH = 0.11


class SplitHangulTests(unittest.TestCase):
    faces = svg_render._bundled_faces()

    def split(self, text: str = MIXED, **options) -> list[tuple[dict[str, str], str]]:
        return elements(svg_render.split_hangul(line(text, **options), "ReviewFlowHangul", self.faces))

    def test_a_line_with_korean_becomes_consecutive_elements_that_keep_their_attributes(self):
        pieces = self.split()
        self.assertEqual(["全文排除：", "연구 대상이 맞지 않음", "（研究对象不符）: n = 3"],
                         [text for _attributes, text in pieces])
        for attributes, _text in pieces:
            self.assertEqual("start", attributes["text-anchor"])
            self.assertEqual("26", attributes["y"])
            self.assertEqual("12", attributes["font-size"])
            self.assertEqual("#1f364c", attributes["fill"])
        self.assertEqual(["DejaVu Sans, Arial, sans-serif", "ReviewFlowHangul, DejaVu Sans, Arial, sans-serif",
                          "DejaVu Sans, Arial, sans-serif"],
                         [attributes["font-family"].replace("ReviewFlowCJK, ", "")
                          for attributes, _text in pieces])

    def test_the_pieces_abut_and_the_line_keeps_its_anchor_and_weight(self):
        size = 12
        for anchor in ("middle", "end", "start"):
            for bold in (False, True):
                with self.subTest(anchor=anchor, bold=bold):
                    pieces = self.split(anchor=anchor, bold=bold)
                    weight = "bold" if bold else "regular"
                    for attributes, _text in pieces:
                        self.assertEqual("bold" if bold else None, attributes.get("font-weight"))
                    widths = [svg_render.text_width(text, self.faces["korean" if svg_render.has_hangul(text)
                                                              else "chinese"][weight], size)
                              for _attributes, text in pieces]
                    total = sum(widths)
                    left = float(pieces[0][0]["x"])
                    # Positions are written with one decimal, so two of them may differ by a tenth.
                    self.assertAlmostEqual(200 - {"middle": total / 2, "end": total, "start": 0}[anchor],
                                           left, delta=TENTH)
                    for (before, _text), width, (after, _next) in zip(pieces, widths, pieces[1:]):
                        self.assertAlmostEqual(float(before["x"]) + width, float(after["x"]), delta=TENTH)
                    self.assertAlmostEqual(left + total, float(pieces[-1][0]["x"]) + widths[-1], delta=TENTH)

    def test_the_blanks_around_korean_move_the_piece_that_follows(self):
        pieces = self.split("PubMed 연구 선별 데이터베이스: n = 40")
        self.assertEqual(["PubMed", "연구 선별 데이터베이스", ": n = 40"],
                         [text for _attributes, text in pieces])
        korean_width = svg_render.text_width("연구 선별 데이터베이스", self.faces["korean"]["regular"], 12)
        blank = svg_render.text_width(" ", self.faces["chinese"]["regular"], 12)
        first, korean, last = (float(attributes["x"]) for attributes, _text in pieces)
        self.assertAlmostEqual(first + svg_render.text_width("PubMed", self.faces["chinese"]["regular"], 12) + blank,
                               korean, delta=TENTH)
        self.assertAlmostEqual(korean + korean_width, last, delta=TENTH)

    def test_a_korean_only_line_names_the_korean_font_and_keeps_its_place(self):
        pieces = self.split("연구 선별")
        self.assertEqual(1, len(pieces))
        self.assertTrue(pieces[0][0]["font-family"].startswith("ReviewFlowHangul, DejaVu"))
        korean_width = svg_render.text_width("연구 선별", self.faces["korean"]["regular"], 12)
        self.assertAlmostEqual(200 - korean_width / 2, float(pieces[0][0]["x"]), delta=TENTH)

    def test_lines_without_korean_or_without_a_position_are_returned_unchanged(self):
        for text in ("纳入 −0.5 的研究", "Reports sought", "研"):
            svg = line(text)
            self.assertEqual(svg, svg_render.split_hangul(svg, "ReviewFlowHangul", self.faces))
        for attributes in ('x="10"', 'y="10" font-size="12"', 'x="10" y="10"'):
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="40"><text {attributes} '
                   f'{FAMILY}>연구</text></svg>').encode("utf-8")
            self.assertEqual(svg, svg_render.split_hangul(svg, "ReviewFlowHangul", self.faces))

    def test_hangul_detection(self):
        for text in ("연구", "ᄀ", "ㄱ", "ﾡ"):
            self.assertTrue(svg_render.has_hangul(text), text)
        for text in ("纳入的研究", "Reports — 3", "カナ", "ｱ", "s"):
            self.assertFalse(svg_render.has_hangul(text), text)


# ---------------------------------------------------------------------------
# Windows: the real converters with the real files
# ---------------------------------------------------------------------------

@unittest.skipUnless(WINDOWS, "the svglib conversion path exists on Windows only")
class ShippedFontRenderingTests(unittest.TestCase):
    def setUp(self):
        state = FreshState()
        self.addCleanup(state.restore)
        self.assertEqual("bundled", svg_render.figure_font_source())
        self.assertTrue(svg_render.hangul_font())

    def test_the_shipped_font_is_used_and_keeps_the_typographic_minus(self):
        self.assertFalse(svg_render._font_lacks_minus)
        svg = line("纳入 −0.5 的研究")
        self.assertIn("−0.5 的研究".encode(), svg_render.with_figure_font(svg))
        self.assertIn(b'font-family="ReviewFlowCJK, DejaVu Sans', svg_render.with_figure_font(svg))

    def test_figures_without_such_text_are_returned_unchanged(self):
        self.assertEqual(line("Reports sought"), svg_render.with_figure_font(line("Reports sought")))

    def test_korean_is_drawn_and_kept_in_the_pdf_text(self):
        from custom_backend import figure_exports
        svg = line("연구 선별")
        self.assertGreater(ink(svg_render.svg_to_png(svg, 800)), 50)
        text, fonts = pdf_facts(figure_exports._svg_to_pdf(svg.decode("utf-8")))
        self.assertIn("연구 선별", text)
        self.assertTrue([name for name in fonts if "NotoSansKR" in name], fonts)

    def test_korean_is_drawn_with_the_korean_font_not_the_chinese_one(self):
        """The text layer keeps a string even when its glyphs are missing, so
        the proof is in the picture: the Korean part of the line is the picture
        of that run drawn alone in the Korean font, and the same line left in
        the Chinese font looks different."""
        from custom_backend import figure_exports
        prepared = svg_render.with_figure_font(line(MIXED, width=800, x=400))
        text, fonts = pdf_facts(figure_exports._svg_to_pdf(prepared.decode("utf-8")))
        self.assertIn("연구 대상이 맞지 않음", text)
        self.assertTrue([name for name in fonts if "NotoSansKR" in name], fonts)
        self.assertTrue([name for name in fonts if "NotoSansSC" in name], fonts)
        self.assertNotIn("\x00", text)

        faces = svg_render._bundled_faces()
        head = svg_render.text_width("全文排除：", faces["chinese"]["regular"], 12)
        run_width = svg_render.text_width("연구 대상이 맞지 않음", faces["korean"]["regular"], 12)
        full = sum(svg_render.text_width(piece, faces["korean" if korean else "chinese"]["regular"], 12)
                   for piece, korean in svg_render._runs(MIXED))
        drawn = svg_render.svg_to_png(line(MIXED, width=800, x=400), 3200)
        # Four times an 800 wide figure, the same scale as the line it is compared with.
        alone = svg_render.svg_to_png(line("연구 대상이 맞지 않음", width=800), 3200)
        strip = crop(drawn, 400 - full / 2 + head + run_width / 2, run_width)
        reference = crop(alone, 200, run_width)
        self.assertLessEqual(differing((strip, reference)), 60)
        # The control: the same line in the Chinese font alone. The Korean run is not
        # split off, so its characters are asked of the font that lacks them.
        chinese_only = line(MIXED, width=800, x=400)
        with mock.patch.object(svg_render, "split_hangul", lambda svg, _family, _faces: svg):
            control = svg_render.svg_to_png(chinese_only, 3200)
            _control_text, control_fonts = pdf_facts(figure_exports._svg_to_pdf(chinese_only.decode("utf-8")))
        self.assertFalse([name for name in control_fonts if "NotoSansKR" in name], control_fonts)
        self.assertGreater(differing((crop(control, 400, 300), crop(drawn, 400, 300))), 400)

    def test_a_mixed_line_reads_as_one_line_at_its_anchor(self):
        faces = svg_render._bundled_faces()
        for anchor in ("middle", "start", "end"):
            for bold in (False, True):
                with self.subTest(anchor=anchor, bold=bold):
                    svg = line(MIXED, x=400, width=800, anchor=anchor, bold=bold)
                    left, right = ink_box(svg_render.svg_to_png(svg, 3200))
                    weight = "bold" if bold else "regular"
                    full = sum(svg_render.text_width(piece, faces["korean" if korean else "chinese"][weight], 12)
                               for piece, korean in svg_render._runs(MIXED))
                    start = 400 - {"middle": full / 2, "end": full, "start": 0}[anchor]
                    # The picture is four times the figure; glyph bearings are below 2 px.
                    self.assertAlmostEqual(start * 4, left, delta=8)
                    self.assertAlmostEqual((start + full) * 4, right, delta=8)

    def test_the_width_read_from_the_files_is_the_width_the_pdf_library_draws_with(self):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        for name in (*CHINESE.values(), *KOREAN.values()):
            pdfmetrics.registerFont(TTFont("width-" + name, str(FOLDER / name)))
            for sample in (MIXED, "Reports excluded 13 − 1 = 12", "龘靐齉䲜燚", "Reports sought for retrieval"):
                for size in (9, 10, 11, 12, 14):
                    self.assertAlmostEqual(
                        pdfmetrics.stringWidth(sample, "width-" + name, size),
                        svg_render.text_width(sample, str(FOLDER / name), size), places=6)

    def test_the_whole_figure_keeps_korean_in_png_and_pdf(self):
        from custom_backend import figure_exports
        fields = {"identified_rows_db": [{"name": "PubMed 연구 선별 데이터베이스", "n": 40}],
                  "screening_exclusion_reasons": [{"reason": "연구 선별 제외: 후향적 연구", "n": 30}],
                  "exclusion_reasons_db": [{"reason": "全文排除：연구 대상이 맞지 않음（研究对象不符）", "n": 3}]}
        counts = mb.prisma_counts_from_cells([], fields, None)
        counts.update({"identified": 40, "identified_after_duplicates": 36, "records_screened": 36,
                       "records_excluded": 30, "reports_sought": 6, "reports_assessed": 5,
                       "reports_excluded_fulltext": 3, "records_included": 2, "included_studies": 1})
        for language in ("zh-CN", "en"):
            with self.subTest(language=language):
                figure = mb.prisma_flow_svg(counts, lang=language, layout="extended")
                png = svg_render.svg_to_png(figure.encode("utf-8"), 1040)
                self.assertGreater(ink(png), 2000)
                text, fonts = pdf_facts(figure_exports._svg_to_pdf(figure))
                for piece in ("연구 선별 데이터베이스", "연구 선별 제외", "후향적 연구", "연구 대상이 맞지 않음"):
                    self.assertIn(piece, text)
                self.assertTrue([name for name in fonts if "NotoSansKR" in name], fonts)
                self.assertTrue([name for name in fonts if "NotoSansSC" in name], fonts)

    def test_rare_characters_are_drawn_from_the_shipped_files(self):
        from custom_backend import figure_exports
        svg = line("龘靐齉爨 䲜燚朤 㵘㙟 研究筛选", bold=True)
        self.assertGreater(ink(svg_render.svg_to_png(svg, 1600)), 200)
        text, _fonts = pdf_facts(figure_exports._svg_to_pdf(svg.decode("utf-8")))
        self.assertIn("龘靐齉爨", text)
        self.assertIn("䲜燚朤", text)


# ---------------------------------------------------------------------------
# Linux and macOS: the font engine is asked, with a stand-in
# ---------------------------------------------------------------------------

class ShippedFamiliesWithTheFontEngineTests(unittest.TestCase):
    """``with_installed_family`` with a stand-in for the font engine."""

    def setUp(self):
        state = FreshState()
        self.addCleanup(state.restore)
        self.told = mock.patch.object(svg_render, "_tell_fontconfig", return_value=True)
        self.tell = self.told.start()
        self.addCleanup(self.told.stop)
        self.addCleanup(svg_render._family_draws.cache_clear)
        self.engine = mock.Mock()
        self.engine.side_effect = lambda family, characters: family in ("Noto Sans SC", "Noto Sans KR")
        patch = mock.patch.object(svg_render, "_family_draws", self.engine)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_shipped_chinese_family_comes_first_when_the_engine_draws_with_it(self):
        self.assertEqual("Noto Sans SC", svg_render.installed_figure_family(line("纳入的研究")))
        self.assertEqual(line("纳入的研究").replace(b'font-family="', b'font-family="Noto Sans SC, '),
                         svg_render.with_installed_family(line("纳入的研究")))
        self.tell.assert_called_once_with(svg_render._font_folder())
        svg_render.installed_figure_family(line("筛选的记录"))
        self.tell.assert_called_once()

    def test_korean_text_names_the_shipped_korean_family(self):
        prepared = svg_render.with_installed_family(line(MIXED))
        pieces = elements(prepared)
        self.assertEqual(["全文排除：", "연구 대상이 맞지 않음", "（研究对象不符）: n = 3"],
                         [text for _attributes, text in pieces])
        self.assertTrue(pieces[1][0]["font-family"].startswith("Noto Sans KR, Noto Sans SC, "), pieces[1][0])
        self.assertTrue(pieces[0][0]["font-family"].startswith("Noto Sans SC, DejaVu Sans"))

    def test_an_english_figure_with_korean_text_gets_both_families(self):
        self.assertEqual("Noto Sans SC", svg_render.installed_figure_family(line("Out of scope: 연구")))
        self.assertEqual(2, len(elements(svg_render.with_installed_family(line("Out of scope: 연구")))))

    def test_the_engine_is_asked_about_the_characters_of_the_figure(self):
        svg_render.installed_figure_family(line("筛选 연구"))
        asked = sorted((call.args[0], "".join(sorted(call.args[1]))) for call in self.engine.call_args_list)
        self.assertEqual([("Noto Sans KR", "구연"), ("Noto Sans SC", "筛选")], asked)

    def test_an_installed_family_is_used_when_the_engine_cannot_draw_with_the_shipped_fonts(self):
        self.engine.side_effect = lambda family, characters: family == "WenQuanYi Zen Hei"
        self.assertEqual("WenQuanYi Zen Hei", svg_render.installed_figure_family(line(MIXED)))
        prepared = svg_render.with_installed_family(line(MIXED))
        self.assertIn(b'font-family="WenQuanYi Zen Hei, ', prepared)
        self.assertNotIn(b"Noto Sans", prepared)
        self.assertEqual(1, len(elements(prepared)))

    def test_english_where_nothing_draws_the_text_as_before(self):
        self.engine.side_effect = lambda family, characters: False
        self.assertIsNone(svg_render.installed_figure_family(line("纳入的研究")))
        self.assertEqual(line("纳入的研究"), svg_render.with_installed_family(line("纳入的研究")))
        with mock.patch.object(svg_render.sys, "platform", "linux"):
            self.assertFalse(svg_render.text_can_be_drawn("纳入的研究"))
            self.assertTrue(svg_render.text_can_be_drawn("Records screened"))

    def test_switched_off_the_shipped_fonts_are_not_offered_to_the_engine(self):
        with mock.patch.object(svg_render, "BUNDLED_FIGURE_FONTS", False):
            self.engine.side_effect = lambda family, characters: family == "Noto Sans CJK SC"
            self.assertEqual("Noto Sans CJK SC", svg_render.installed_figure_family(line(MIXED)))
        self.assertEqual([], [call for call in self.engine.call_args_list if call.args[0] == "Noto Sans SC"])
        self.tell.assert_not_called()

    def test_figures_without_such_text_are_returned_unchanged(self):
        self.assertEqual(line("Reports sought"), svg_render.with_installed_family(line("Reports sought")))


class FontconfigTests(unittest.TestCase):
    def stand_in(self, library):
        return mock.patch.object(svg_render, "_load_fontconfig", return_value=library)

    def test_the_folder_is_given_to_fontconfig_as_application_fonts(self):
        library = mock.Mock()
        library.FcConfigGetCurrent.return_value = 4321
        library.FcConfigAppFontAddDir.return_value = 1
        with self.stand_in(library):
            self.assertTrue(svg_render._tell_fontconfig("C:/fonts with spaces/图"))
        library.FcConfigAppFontAddDir.assert_called_once_with(4321, os.fsencode("C:/fonts with spaces/图"))
        library.FcConfigGetCurrent.assert_called_once_with()

    def test_reloaded_fontconfig_registers_the_shipped_fonts_before_reusing_glyph_checks(self):
        library = mock.Mock()
        library.FcConfigGetCurrent.return_value = 4321
        library.FcConfigAppFontAddDir.return_value = 1
        with (self.stand_in(library), mock.patch.object(svg_render, "_told", False),
              mock.patch.object(svg_render, "BUNDLED_FIGURE_FONTS", True),
              mock.patch.object(svg_render, "_family_draws") as draws):
            for config in (4321, 4321, 8765, 8765):
                library.FcConfigGetCurrent.return_value = config
                self.assertIsNotNone(svg_render._shipped_families())
            folder = os.fsencode(svg_render._font_folder())
            self.assertEqual(library.FcConfigAppFontAddDir.call_args_list,
                             [mock.call(4321, folder), mock.call(8765, folder)])
            draws.cache_clear.assert_called_once_with()

    def test_no_library_no_registration_and_never_an_error(self):
        with self.stand_in(None):
            self.assertFalse(svg_render._tell_fontconfig("fonts"))
        library = mock.Mock()
        library.FcConfigGetCurrent.return_value = None
        with self.stand_in(library):
            self.assertFalse(svg_render._tell_fontconfig("fonts"))
        library = mock.Mock()
        library.FcConfigGetCurrent.side_effect = OSError("no fontconfig here")
        with self.stand_in(library):
            self.assertFalse(svg_render._tell_fontconfig("fonts"))


# ---------------------------------------------------------------------------
# The release payload check knows the fonts
# ---------------------------------------------------------------------------

TREE = {
    "VERSION": "2.1.8\n", "THIRD_PARTY_NOTICES.md": "notices\n",
    "custom_backend/main.py": "x\n", "custom_frontend/index.html": "x\n",
    "coscreen/svg_render.py": "x\n", "coscreen/assets/trace-chart.otf": "x\n",
    "build/launcher.py": "x\n", "build/windows_start.py": "x\n", "build/requirements-app.txt": "x\n",
    "build/repair_reviewflow.bat": "x\n", "build/windows_smoke.py": "x\n",
    "build/icon.ico": "x\n", "build/icon_256.png": "x\n",
}
FONTS = {
    "coscreen/assets/figure-fonts/NotoSansSC-Regular.ttf": "font",
    "coscreen/assets/figure-fonts/NotoSansSC-Bold.ttf": "font",
    "coscreen/assets/figure-fonts/NotoSansSC-OFL.txt": "licence",
    "coscreen/assets/figure-fonts/NotoSansKR-Regular.ttf": "font",
    "coscreen/assets/figure-fonts/NotoSansKR-Bold.ttf": "font",
    "coscreen/assets/figure-fonts/NotoSansKR-OFL.txt": "licence",
}


def write_tree(base: Path, files: dict) -> None:
    for relative, content in files.items():
        target = base / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")


def load_verifier():
    spec = importlib.util.spec_from_file_location(
        "figure_fonts_verify_release_payload", ROOT / "build" / "verify_release_payload.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PayloadCheckTests(unittest.TestCase):
    """Fake trees with and without the fonts, on the three platforms."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rf_figure_payload_")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.verifier = load_verifier()

    def trees(self, platform: str, with_fonts: bool) -> tuple[Path, Path]:
        """A source tree and the payload a build of ``platform`` makes of it."""
        files = {**TREE, **(FONTS if with_fonts else {})}
        source = self.base / f"repo-{platform}-{with_fonts}"
        write_tree(source, files)
        if platform == "windows":
            # The staging root takes the shipping entries (kept under build/ in
            # the source) one level up, and the application trees as they are.
            payload = source / "build" / "staging" / "ReviewFlow"
            write_tree(payload, {name.removeprefix("build/"): text for name, text in files.items()})
        else:
            # The frozen builds carry coscreen/assets as loose data next to
            # the executable; the coscreen modules are inside the executable.
            payload = source / "build" / ("dist/ReviewFlow.app/Contents/Frameworks" if platform == "macos"
                                          else "work-linux/AppDir/usr/bin/_internal")
            loose = {name: text for name, text in files.items() if not name.startswith("coscreen/")}
            loose.update({name: text for name, text in files.items() if name.startswith("coscreen/assets/")})
            loose["ReviewFlow"] = "executable"
            write_tree(payload, loose)
        return source, payload

    def check_all(self, with_fonts: bool, platform: str):
        source, payload = self.trees(platform, with_fonts)
        return source, payload, self.verifier.verify_payload(source, payload, platform)

    def test_a_tree_without_the_fonts_passes_on_the_three_platforms(self):
        """The check asks for the fonts only where the tree ships them."""
        for platform in ("windows", "macos", "linux"):
            with self.subTest(platform=platform):
                _source, _payload, result = self.check_all(False, platform)
                self.assertTrue(result["ok"], result["problems"])
                self.assertEqual([], result["figure_fonts"])

    def test_a_tree_with_the_fonts_passes_when_the_payload_carries_them(self):
        for platform in ("windows", "macos", "linux"):
            with self.subTest(platform=platform):
                _source, _payload, result = self.check_all(True, platform)
                self.assertTrue(result["ok"], result["problems"])
                self.assertEqual(["coscreen/assets/figure-fonts/" + name for name in
                                  ("NotoSansKR-Bold.ttf", "NotoSansKR-Regular.ttf",
                                   "NotoSansSC-Bold.ttf", "NotoSansSC-Regular.ttf")],
                                 result["figure_fonts"])

    def test_a_payload_without_a_font_is_rejected_and_says_which(self):
        for platform in ("windows", "macos", "linux"):
            with self.subTest(platform=platform):
                source, payload = self.trees(platform, True)
                (payload / "coscreen" / "assets" / "figure-fonts" / "NotoSansSC-Regular.ttf").unlink()
                result = self.verifier.verify_payload(source, payload, platform)
                self.assertFalse(result["ok"])
                self.assertIn("payload is missing the shipped figure font: "
                              "coscreen/assets/figure-fonts/NotoSansSC-Regular.ttf", result["problems"])

    def test_a_payload_without_the_licence_text_is_rejected_and_says_which(self):
        for platform in ("windows", "macos", "linux"):
            with self.subTest(platform=platform):
                source, payload = self.trees(platform, True)
                (payload / "coscreen" / "assets" / "figure-fonts" / "NotoSansKR-OFL.txt").unlink()
                result = self.verifier.verify_payload(source, payload, platform)
                self.assertFalse(result["ok"])
                self.assertIn("payload is missing the licence of a shipped figure font: "
                              "coscreen/assets/figure-fonts/NotoSansKR-OFL.txt", result["problems"])

    def test_a_font_shipped_without_a_licence_text_is_rejected_even_without_a_payload(self):
        source, _payload = self.trees("windows", True)
        (source / "coscreen" / "assets" / "figure-fonts" / "NotoSansSC-OFL.txt").unlink()
        result = self.verifier.verify_payload(source, None, "windows")
        self.assertFalse(result["ok"])
        self.assertIn("source tree ships figure font coscreen/assets/figure-fonts/NotoSansSC-Bold.ttf "
                      "without a licence text next to it", result["problems"])

    def test_a_payload_font_the_tree_does_not_ship_is_rejected(self):
        source, payload = self.trees("linux", False)
        write_tree(payload, {"coscreen/assets/figure-fonts/figure-cjk.ttf": "font"})
        result = self.verifier.verify_payload(source, payload, "linux")
        self.assertFalse(result["ok"])
        self.assertTrue([problem for problem in result["problems"]
                         if "figure-cjk.ttf" in problem and "absent from the source" in problem])

    def test_the_real_tree_names_its_fonts(self):
        self.assertEqual(["coscreen/assets/figure-fonts/" + name for name in sorted(SHIPPED)],
                         sorted(self.verifier.figure_fonts(ROOT)))
        self.assertEqual({"NotoSansSC-OFL.txt", "NotoSansKR-OFL.txt"},
                         set(self.verifier.figure_fonts(ROOT).values()))


if __name__ == "__main__":
    unittest.main()
