"""SVG rasterization with the fonts shipped next to this module.

svglib (Windows) and Cairo (Linux, macOS) each draw a text element in one
font and do not fall back per glyph, so a figure with Chinese, Japanese or
Korean text lost those characters: on Windows entirely on a machine without
a Chinese font, on the other systems as empty boxes where no such family is
installed, and Korean everywhere, because the Chinese fonts have no Korean.

The fonts in ``assets/figure-fonts`` ship with the application (SIL Open Font
License 1.1, the licence texts ship with them), so the result is the same on
every machine. :func:`with_figure_font` and :func:`with_installed_family`
name the Chinese font first for such figures only, and :func:`split_hangul`
redraws a line with Korean text as consecutive single-font text elements,
because the Korean font has no Chinese. Figures without such text are
converted unchanged, so their output does not depend on the fonts installed
on the machine.

Switch ``BUNDLED_FIGURE_FONTS`` off for the lookup of the earlier version:
an installed Chinese font (Windows), an installed family that has every
character of the figure (Linux, macOS), English where there is none
(:func:`text_can_be_drawn`).
"""
from __future__ import annotations

import io
import os
import re
import struct
import sys
from functools import lru_cache
from threading import Lock

from coscreen.runtime_switches import BUNDLED_FIGURE_FONTS

#: svglib takes the first word of a font family that it knows, so the family of
#: the figure font has to be a single word.
FIGURE_FONT_FAMILY = "ReviewFlowCJK"
#: The same for the Korean font, which the converted figure names first.
FIGURE_HANGUL_FAMILY = "ReviewFlowHangul"
#: Fonts shipped in ``assets/figure-fonts``: (family name in the font files,
#: regular face, bold face). TrueType outlines only, which is what the PDF
#: library reads; the files are unmodified and named as upstream names them.
BUNDLED_FONTS = (
    ("Noto Sans SC", "NotoSansSC-Regular.ttf", "NotoSansSC-Bold.ttf"),
    ("Noto Sans KR", "NotoSansKR-Regular.ttf", "NotoSansKR-Bold.ttf"),
)
CHINESE, KOREAN = 0, 1
FONT_FOLDER = "figure-fonts"
#: Chinese fonts of a Windows installation, regular and bold face, best first.
#: They are looked at only when the shipped fonts are switched off.
SYSTEM_FONTS = (
    ("Deng.ttf", "Dengb.ttf"),
    ("msyh.ttc", "msyhbd.ttc"),
    ("simhei.ttf", None),
)
#: Families with the characters of Chinese, Japanese and Korean text that are
#: common on Linux and macOS, best first. The Cairo conversion tries them in
#: this order and takes the first one that is installed and has every
#: character of the figure.
INSTALLED_CJK_FAMILIES = (
    "Noto Sans CJK SC", "Source Han Sans SC", "Source Han Sans CN", "Noto Sans SC",
    "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Droid Sans Fallback",
    "PingFang SC", "Hiragino Sans GB", "STHeiti", "Heiti SC", "Songti SC",
    "Arial Unicode MS", "Noto Serif CJK SC",
)
_CJK = re.compile(
    "[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef"
    "\U00020000-\U0003ffff]")
#: Korean: syllables, conjoining and compatibility jamo, half-width jamo.
_HANGUL_RANGE = "\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f\uffa0-\uffdc"
_HANGUL_CHARACTER = re.compile(f"[{_HANGUL_RANGE}]")
#: A Korean run: Korean characters and the blanks between them.
_HANGUL_RUN = re.compile(rf"[{_HANGUL_RANGE}](?:[ {_HANGUL_RANGE}]*[{_HANGUL_RANGE}])*")
_TEXT_ELEMENT = re.compile(rb'<text\b([^>]*)>([^<]*)</text>')
# The typographic minus sign U+2212 is missing from some Chinese fonts; a figure
# that switches to such a font gets the plain hyphen instead of a dropped glyph.
_MINUS = "\u2212"

_font_source = None  # None = not looked up yet, False = no Chinese font, else its origin
_font_lacks_minus = False
_hangul = None       # None = not looked up yet, False = no Korean font, else (regular, bold)


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


def has_hangul(text: str) -> bool:
    return bool(_HANGUL_CHARACTER.search(text))


def _font_folder() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", FONT_FOLDER)


def _bundled_pair(index: int):
    """(regular face, bold face) of a shipped font, or None when it is not shipped."""
    _family, regular, bold = BUNDLED_FONTS[index]
    paths = tuple(os.path.join(_font_folder(), name) for name in (regular, bold))
    return paths if all(os.path.isfile(path) for path in paths) else None


def _candidates():
    """(regular face, bold face or None, origin) of every font that may be used,
    best first: only the shipped font, or only the fonts of the machine with
    the switch off. A shipped font is never replaced by one of the machine,
    and a machine's font is never taken for a shipped one that is missing."""
    if BUNDLED_FIGURE_FONTS:
        bundled = _bundled_pair(CHINESE)
        if bundled:
            yield (*bundled, "bundled")
        return
    windows = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for regular, bold in SYSTEM_FONTS:
        regular_path = os.path.join(windows, regular)
        if not os.path.isfile(regular_path):
            continue
        bold_path = os.path.join(windows, bold) if bold else None
        yield (regular_path, bold_path if bold_path and os.path.isfile(bold_path) else None,
               "system")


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


def _register_hangul_font():
    """Register the shipped Korean font; its (regular face, bold face), or False.

    Only next to the shipped Chinese font: a machine's Chinese font is the
    earlier behaviour, which had no Korean.
    """
    from reportlab.pdfbase.ttfonts import TTFont
    from svglib.fonts import get_global_font_map

    pair = _bundled_pair(KOREAN) if BUNDLED_FIGURE_FONTS else None
    if not pair or figure_font_source() != "bundled":
        return False
    try:
        for path in pair:
            TTFont("korean-probe", path, subfontIndex=0)
    except Exception:  # noqa: BLE001 - an unreadable font is skipped, never fatal
        return False
    get_global_font_map().register_font_family(
        FIGURE_HANGUL_FAMILY, pair[0], bold=pair[1], italic=pair[0], bolditalic=pair[1])
    return pair


def hangul_font():
    """The Korean font registered for figures: (regular face, bold face), or None."""
    global _hangul
    if _hangul is None:
        _hangul = _register_hangul_font() or False
    return _hangul or None


# ---- Lines with Korean text next to Chinese or Latin -----------------------

def _runs(body: str) -> list[tuple[str, bool]]:
    """The body of a text element as (text, is Korean) pieces, in order."""
    runs, position = [], 0
    for match in _HANGUL_RUN.finditer(body):
        if match.start() > position:
            runs.append((body[position:match.start()], False))
        runs.append((match.group(), True))
        position = match.end()
    if position < len(body):
        runs.append((body[position:], False))
    return runs


def _char_map(data: bytes, offset: int) -> dict[int, int]:
    """Code point -> glyph id of one ``cmap`` subtable (formats 4 and 12)."""
    found = {}
    fmt = struct.unpack_from(">H", data, offset)[0]
    if fmt == 12:
        for index in range(struct.unpack_from(">I", data, offset + 12)[0]):
            start, end, glyph = struct.unpack_from(">III", data, offset + 16 + 12 * index)
            found.update({code: glyph + code - start for code in range(start, end + 1)})
    elif fmt == 4:
        segments = struct.unpack_from(">H", data, offset + 6)[0] // 2
        ends = struct.unpack_from(f">{segments}H", data, offset + 14)
        starts = struct.unpack_from(f">{segments}H", data, offset + 16 + 2 * segments)
        deltas = struct.unpack_from(f">{segments}h", data, offset + 16 + 4 * segments)
        ranges_at = offset + 16 + 6 * segments
        ranges = struct.unpack_from(f">{segments}H", data, ranges_at)
        for index in range(segments):
            for code in range(starts[index], min(ends[index], 0xFFFE) + 1):
                if ranges[index] == 0:
                    glyph = (code + deltas[index]) & 0xFFFF
                else:
                    glyph = struct.unpack_from(
                        ">H", data, ranges_at + 2 * index + ranges[index]
                        + 2 * (code - starts[index]))[0]
                    if glyph:
                        glyph = (glyph + deltas[index]) & 0xFFFF
                if glyph:
                    found[code] = glyph
    return found


@lru_cache(maxsize=4)
def _font_metrics(path: str):
    """(code point -> glyph id, advance width per glyph id, units per em) of a
    TrueType font file, read from its ``cmap``, ``hmtx``, ``hhea`` and ``head``
    tables: what a converter needs to place the piece that follows."""
    with open(path, "rb") as handle:
        data = handle.read()
    tables = {}
    for index in range(struct.unpack_from(">H", data, 4)[0]):
        tag, _checksum, offset, _length = struct.unpack_from(">4sIII", data, 12 + 16 * index)
        tables[tag] = offset
    cmap = tables[b"cmap"]
    code_points = {}
    for index in range(struct.unpack_from(">H", data, cmap + 2)[0]):
        _platform, _encoding, offset = struct.unpack_from(">HHI", data, cmap + 4 + 8 * index)
        code_points.update(_char_map(data, cmap + offset))
    measured = struct.unpack_from(">H", data, tables[b"hhea"] + 34)[0]
    advances = [struct.unpack_from(">H", data, tables[b"hmtx"] + 4 * glyph)[0]
                for glyph in range(measured)]
    units = struct.unpack_from(">H", data, tables[b"head"] + 18)[0]
    return code_points, advances, units


def text_width(text: str, face: str, size: float) -> float:
    """Width of ``text`` set in a TrueType font file at ``size`` pixels: the
    sum of the advances, as the converters place the glyphs."""
    code_points, advances, units = _font_metrics(face)
    return sum(advances[min(code_points.get(ord(char), 0), len(advances) - 1)]
               for char in text) * size / units


def _attribute(attributes: bytes, name: str) -> str | None:
    """Value of the attribute ``name`` of an element's start tag, or None."""
    found = re.search(rb'\s' + name.encode() + rb'="([^"]*)"', attributes)
    return found.group(1).decode("utf-8") if found else None


def _bundled_faces() -> dict | None:
    """``{"chinese": {"regular": path, "bold": path}, "korean": {...}}`` of the
    shipped fonts, or None when one of them is not shipped."""
    faces = {}
    for name, index in (("chinese", CHINESE), ("korean", KOREAN)):
        pair = _bundled_pair(index)
        if not pair:
            return None
        faces[name] = {"regular": pair[0], "bold": pair[1]}
    return faces


def split_hangul(svg: bytes, hangul_family: str, faces: dict) -> bytes:
    """Redraw every text element with Korean text as consecutive elements.

    The Korean runs name the Korean font, the rest keeps the font the element
    names; each element starts where the previous one ends, measured in the
    font files (``faces``, see :func:`_bundled_faces`), so the line reads as
    one and keeps its anchor. Neither converter lays a line out in two fonts
    by itself, and their handling of ``tspan`` loses the weight, the colour
    or the text after it.
    """
    def redraw(match):
        attributes, body = match.group(1), match.group(2).decode("utf-8")
        x, y, size = (_attribute(attributes, name) for name in ("x", "y", "font-size"))
        if not has_hangul(body) or x is None or y is None or size is None:
            return match.group(0)
        weight = "bold" if _attribute(attributes, "font-weight") == "bold" else "regular"
        korean, other = faces["korean"][weight], faces["chinese"][weight]

        def width(piece: str) -> float:
            return text_width(piece, korean if has_hangul(piece) else other, float(size))

        # The blank edges of a piece are not drawn by a converter; their width
        # moves the piece that follows instead.
        pieces, offset = [], 0.0
        for piece, is_korean in _runs(body):
            text = piece.strip(" ")
            offset += width(piece[:len(piece) - len(piece.lstrip(" "))])
            pieces.append((text, is_korean, offset))
            offset += width(text) + width(piece[len(piece.rstrip(" ")):])
        anchor = _attribute(attributes, "text-anchor")
        start = float(x) - offset / 2 if anchor == "middle" else (
            float(x) - offset if anchor == "end" else float(x))
        elements = []
        for text, is_korean, at in pieces:
            if not text:
                continue
            element = re.sub(rb'(\s)x="[^"]*"', rb'\1x="%.1f"' % (start + at), attributes, count=1)
            element = re.sub(rb'\stext-anchor="[^"]*"', b' text-anchor="start"', element)
            if is_korean:
                element = element.replace(b' font-family="',
                                          b' font-family="' + hangul_family.encode() + b", ", 1)
            elements.append(b"<text" + element + b">" + text.encode("utf-8") + b"</text>")
        return b"\n".join(elements)

    return _TEXT_ELEMENT.sub(redraw, svg)


def with_figure_font(svg: bytes) -> bytes:
    """Put the Chinese figure font first when the figure needs it.

    Figures without Chinese, Japanese or Korean text, and every figure when no
    such font is available, are returned byte for byte.
    """
    text = svg.decode("utf-8", errors="ignore")
    if not has_cjk(text) or not figure_font_source():
        return svg
    svg = svg.replace(b'font-family="', f'font-family="{FIGURE_FONT_FAMILY}, '.encode())
    if hangul_font() and has_hangul(text):
        svg = split_hangul(svg, FIGURE_HANGUL_FAMILY, _bundled_faces())
    return svg.replace(_MINUS.encode(), b"-") if _font_lacks_minus else svg


# ---- Linux and macOS: the font engine is asked for a family ---------------

@lru_cache(maxsize=64)
def _family_draws(family: str, characters: str) -> bool:
    """Whether the Cairo conversion draws every one of these characters with
    this family, in both weights. A character the family lacks gives the
    empty glyph, which is drawn as a box."""
    try:
        import cairocffi as cairo
        for weight in (cairo.FONT_WEIGHT_NORMAL, cairo.FONT_WEIGHT_BOLD):
            face = cairo.ToyFontFace(family, cairo.FONT_SLANT_NORMAL, weight)
            scaled = cairo.ScaledFont(face, cairo.Matrix(), cairo.Matrix(),
                                      cairo.FontOptions())
            glyphs = scaled.text_to_glyphs(0.0, 0.0, characters.encode("utf-8"), False)
            if any(glyph[0] == 0 for glyph in glyphs):
                return False
    except Exception:  # noqa: BLE001 - the font engine cannot be asked means no
        return False
    return True


@lru_cache(maxsize=1)
def _load_fontconfig():
    """The fontconfig library of this machine (Linux, macOS), or None."""
    import ctypes
    import ctypes.util

    for name in ("libfontconfig.so.1", "libfontconfig.1.dylib",
                 ctypes.util.find_library("fontconfig") or "libfontconfig-1.dll"):
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


def _tell_fontconfig(folder: str) -> bool:
    """Give the folder to fontconfig as application fonts, so that the font
    engine finds the shipped fonts without installing them."""
    try:
        import ctypes

        library = _load_fontconfig()
        if library is None:
            return False
        library.FcConfigGetCurrent.restype = ctypes.c_void_p
        library.FcConfigAppFontAddDir.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        library.FcConfigAppFontAddDir.restype = ctypes.c_int
        config = library.FcConfigGetCurrent()
        return bool(config and library.FcConfigAppFontAddDir(config, os.fsencode(folder)))
    except (OSError, AttributeError, ValueError):
        return False


def _fontconfig_identity() -> int | None:
    """Observe the current configuration without retaining a pointer to use later."""
    import ctypes

    library = _load_fontconfig()
    if library is None:
        return None
    try:
        # Let fontconfig perform its periodic rescan before we check registration.
        # A rebuild replaces the current config and drops its application fonts.
        refresh = getattr(library, "FcInitBringUptoDate", None)
        if refresh is not None:
            refresh()
        library.FcConfigGetCurrent.restype = ctypes.c_void_p
        return library.FcConfigGetCurrent()
    except (OSError, AttributeError, ValueError):
        return None


_told = False
_fontconfig_lock = Lock()


def _shipped_families():
    """(Chinese family, Korean family) of the shipped fonts for the font
    engine, or None when they are not shipped or switched off. The engine is
    asked about each figure before they are used (:func:`installed_figure_family`)."""
    global _told
    if not BUNDLED_FIGURE_FONTS or not _bundled_faces():
        return None
    with _fontconfig_lock:
        folder = _font_folder()
        current = (_fontconfig_identity(), folder)
        if current != _told:
            if _told:
                _family_draws.cache_clear()
            if _tell_fontconfig(folder):
                _told = current
    return BUNDLED_FONTS[CHINESE][0], BUNDLED_FONTS[KOREAN][0]


def installed_figure_family(svg: bytes) -> str | None:
    """The family that comes first for the conversion that takes the first
    family only: the shipped Chinese font when the font engine of this machine
    can draw with it and, for Korean text, with the shipped Korean font; else
    the first installed family that has every character of the figure. None
    when the figure has no Chinese, Japanese or Korean text or there is none."""
    text = svg.decode("utf-8", errors="ignore")
    if not has_cjk(text):
        return None
    characters = "".join(sorted({char for char in text if ord(char) > 127}))
    shipped = _shipped_families()
    if shipped:
        korean = "".join(char for char in characters if _HANGUL_CHARACTER.match(char))
        rest = "".join(char for char in characters if not _HANGUL_CHARACTER.match(char))
        if _family_draws(shipped[0], rest or " ") and (
                not korean or _family_draws(shipped[1], korean)):
            return shipped[0]
    return next((family for family in INSTALLED_CJK_FAMILIES
                 if _family_draws(family, characters)), None)


def with_installed_family(svg: bytes) -> bytes:
    """Put a family with the figure's Chinese, Japanese or Korean characters
    first, for the conversion that takes the first family only.

    Figures without such text, and figures for which no such family is
    available, are returned byte for byte. Korean text is drawn in the Korean
    font next to the rest (:func:`split_hangul`).
    """
    family = installed_figure_family(svg)
    if family is None:
        return svg
    svg = svg.replace(b'font-family="', f'font-family="{family}, '.encode())
    shipped = _shipped_families()
    if shipped and family == shipped[0] and has_hangul(svg.decode("utf-8", errors="ignore")):
        return split_hangul(svg, shipped[1], _bundled_faces())
    return svg


def text_can_be_drawn(text: str) -> bool:
    """Whether the PNG and PDF conversions on this machine keep every character
    of this text. False means a figure with it would lose characters, so its
    language has to fall back to English."""
    if not has_cjk(text):
        return True
    if sys.platform == "win32":
        return figure_font_source() is not None
    return installed_figure_family(text.encode("utf-8")) is not None


def svg_to_png(svg: bytes, output_width: int) -> bytes:
    if sys.platform != 'win32':
        import cairosvg
        return cairosvg.svg2png(bytestring=with_installed_family(svg), output_width=output_width)
    from svglib.svglib import svg2rlg
    from reportlab.graphics import renderPM
    drawing = svg2rlg(io.BytesIO(with_figure_font(svg)))
    if drawing is None or drawing.width <= 0:
        raise ValueError('SVG has no drawable content')
    return renderPM.drawToString(drawing, fmt='PNG', dpi=72 * output_width / drawing.width,
                                 backend='_renderPM')
