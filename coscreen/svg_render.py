"""SVG rasterization with a wheel-contained backend on Windows.

svglib draws every run of text in one font and does not fall back per glyph,
so a figure with Chinese, Japanese or Korean text lost those characters on
Windows (the family ``DejaVu Sans, Arial, sans-serif`` resolved to Arial).
``with_figure_font`` names a Chinese font first for such figures only; figures
without such text are converted unchanged, so their output does not depend on
the fonts installed on the machine.
"""
from __future__ import annotations

import io
import os
import re
import sys

#: svglib takes the first word of a font family that it knows, so the family of
#: the figure font has to be a single word.
FIGURE_FONT_FAMILY = "ReviewFlowCJK"
#: TrueType fonts shipped next to this module: (regular face, bold face). A
#: Chinese font is bundled only when its licence allows redistribution.
BUNDLED_FONTS = (("figure-cjk.ttf", "figure-cjk-bold.ttf"),)
#: Chinese fonts of a Windows installation, regular and bold face, best first.
SYSTEM_FONTS = (
    ("Deng.ttf", "Dengb.ttf"),
    ("msyh.ttc", "msyhbd.ttc"),
    ("simhei.ttf", None),
)
_CJK = re.compile(
    "[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef"
    "\U00020000-\U0003ffff]")
# The typographic minus sign U+2212 is missing from some Chinese fonts; a figure
# that switches to such a font gets the plain hyphen instead of a dropped glyph.
_MINUS = "\u2212"

_font_source = None  # None = not looked up yet, False = no Chinese font, else its origin
_font_lacks_minus = False


def _candidates():
    """(regular face, bold face or None, origin) of every font that may be used."""
    assets = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    windows = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for folder, pairs, origin in ((assets, BUNDLED_FONTS, "bundled"),
                                  (windows, SYSTEM_FONTS, "system")):
        for regular, bold in pairs:
            regular_path = os.path.join(folder, regular)
            if not os.path.isfile(regular_path):
                continue
            bold_path = os.path.join(folder, bold) if bold else None
            yield (regular_path, bold_path if bold_path and os.path.isfile(bold_path) else None,
                   origin)


def _has_minus(face) -> bool:
    return 0x2212 in (getattr(face, "face", None).charToGlyph or {})


def _register_figure_font() -> str | None:
    global _font_lacks_minus
    from reportlab.pdfbase.ttfonts import TTFont
    from svglib.fonts import get_global_font_map

    for regular, bold, origin in _candidates():
        bold = bold or regular
        try:
            faces = [TTFont(weight, path, subfontIndex=0)
                     for weight, path in (("regular", regular), ("bold", bold))]
        except Exception:  # noqa: BLE001 - an unreadable font is skipped, never fatal
            continue
        # svglib loads the files itself: one reportlab font per weight and style,
        # so bold and italic text keeps its characters too.
        get_global_font_map().register_font_family(
            FIGURE_FONT_FAMILY, regular, bold=bold, italic=regular, bolditalic=bold)
        _font_lacks_minus = not all(_has_minus(face) for face in faces)
        return origin
    return None


def figure_font_source() -> str | None:
    """Where the Chinese figure font comes from: ``bundled``, ``system`` or None.

    The lookup and the registration happen once; None means figures with
    Chinese, Japanese or Korean text are converted with the default fonts.
    """
    global _font_source
    if _font_source is None:
        _font_source = _register_figure_font() or False
    return _font_source or None


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


def with_figure_font(svg: bytes) -> bytes:
    """Put the Chinese figure font first when the figure needs it.

    Figures without Chinese, Japanese or Korean text, and every figure when no
    such font is available, are returned byte for byte.
    """
    text = svg.decode("utf-8", errors="ignore")
    if not has_cjk(text) or not figure_font_source():
        return svg
    svg = svg.replace(b'font-family="', f'font-family="{FIGURE_FONT_FAMILY}, '.encode())
    return svg.replace(_MINUS.encode(), b"-") if _font_lacks_minus else svg


def svg_to_png(svg: bytes, output_width: int) -> bytes:
    if sys.platform != 'win32':
        import cairosvg
        return cairosvg.svg2png(bytestring=svg, output_width=output_width)
    from svglib.svglib import svg2rlg
    from reportlab.graphics import renderPM
    drawing = svg2rlg(io.BytesIO(with_figure_font(svg)))
    if drawing is None or drawing.width <= 0:
        raise ValueError('SVG has no drawable content')
    return renderPM.drawToString(drawing, fmt='PNG', dpi=72 * output_width / drawing.width,
                                 backend='_renderPM')
