"""The files the manual PRISMA wizard downloads say which task they come from.

The wizard keeps one draft for the whole page. When the open task is not the
task whose metrics were imported, the result area says so, and so does every
download: the JSON keeps the provenance, the SVG carries it in its metadata,
the PNG gets a text chunk, the PDF an information dictionary and the DOT a
comment line. The page functions that build these files are extracted from
``custom_frontend/index.html`` and run with node on a small fake image, so the
bytes are checked, not the file names.

``test_prisma_draft_source_browser.py`` drives the real page end to end.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INDEX = REPO / "custom_frontend" / "index.html"
TASK_UI = REPO / "custom_frontend" / "prisma_task_ui.js"
SNAPSHOT_UI = REPO / "custom_frontend" / "prisma_snapshot_ui.js"
PRISMA_PACK = REPO / "custom_frontend" / "team_prisma_locale.js"
SNAPSHOT_PACK = REPO / "custom_frontend" / "prisma_snapshot_locale.js"
ARABIC = REPO / "custom_frontend" / "arabic_locale.js"

_JS_FUNC_NAMES = (
    "prCrc32", "prPngText", "prPngWithDpi", "prPdfText", "prSvgToPdf",
    "prDraftSource", "prDraftIsOtherTask", "prDraftFileSource",
)
SOURCE = 'ReviewFlow PRISMA 2020 flow figure; source: task "任务 甲" (task-1), frozen version snap-9)'
# The fake image is two pixels wide and one high: one red and one blue pixel.
RGBA = [255, 0, 0, 255, 0, 128, 255, 255]  # what the page reads from its canvas
RGB = bytes([255, 0, 0, 0, 128, 255])      # what the PDF stream must hold
SENTENCES = [
    "手工草稿：未导入任务指标。",
    "草稿来源：任务《{0}》的指标。",
    "草稿来源：任务《{0}》冻结版本 {1} 的指标。",
    "显示的是任务《{0}》的草稿，不是当前任务《{1}》的数字；下载的文件同样属于任务《{0}》。",
    "显示的是任务《{0}》冻结版本 {2} 的草稿，不是当前任务《{1}》的数字；下载的文件同样属于任务《{0}》。",
    "没有选择要应用的指标；表单保持原样。",
    "对账对象：当前任务《{0}》。",
    "（任务《{0}》的草稿）",
]


def _node() -> str | None:
    found = shutil.which("node")
    return found if found and Path(found).is_file() else None


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def _one_pixel_png() -> bytes:
    row = b"\x00\xff\x00\x00"  # filter byte and one RGB pixel
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(row)) + _chunk(b"IEND", b"")


def _cells(row: str) -> list[str]:
    """The single-quoted strings of one row of a locale file."""
    cells = []
    for cell in re.findall(r"'((?:[^'\\]|\\.)*)'", row):
        cells.append(cell.replace("\\'", "'").replace("\\\\", "\\"))
    return cells


def _extract(html: str) -> str:
    chunks = []
    for name in _JS_FUNC_NAMES:
        match = re.search(r"\n(?:async )?function " + re.escape(name) + r"\([^)]*\) \{.*?\n\}", html, re.S)
        if not match:
            raise AssertionError(f"index.html 中未找到函数 {name}")
        chunks.append(match.group(0))
    return "\n".join(chunks)


_SCRIPT = """
const window = {};
const S = {task: null};
async function prSvgToCanvas() { return fakeCanvas; }
const original = Uint8Array.from(atob(%s), c => c.charCodeAt(0));
const fakeCanvas = {
  width: 2, height: 1,
  getContext: function () {
    return {getImageData: function () { return {data: new Uint8Array(%s)}; }};
  },
  toBlob: async done => done(new Blob([original], {type: 'image/png'})),
};
(async () => {
  const base64 = async blob => Buffer.from(await blob.arrayBuffer()).toString('base64');
  const out = {};
  out.pngText = await base64(await prPngWithDpi(fakeCanvas, 300, %s));
  out.pngPlain = await base64(await prPngWithDpi(fakeCanvas, 300));
  out.pdfWith = await base64(await prSvgToPdf(%s));
  out.pdfPlain = await base64(await prSvgToPdf());
  out.pdfText = [prPdfText('中'), prPdfText('a\\u{1F600}'), prPdfText('')];
  out.fileSource = [prDraftFileSource()];
  window.PrismaTaskUI = {provenance: {task_id: 'task-1', task_name: '任务 甲', snapshot_id: 'snap-9'}};
  out.fileSource.push(prDraftFileSource());
  delete window.PrismaTaskUI.provenance.snapshot_id;
  out.fileSource.push(prDraftFileSource());
  window.PrismaTaskUI = {};
  out.fileSource.push(prDraftFileSource());
  out.other = [prDraftIsOtherTask()];
  window.PrismaTaskUI = {provenance: {task_id: 'task-1'}};
  S.task = {task_id: 'task-1'}; out.other.push(prDraftIsOtherTask());
  S.task = {task_id: 'task-2'}; out.other.push(prDraftIsOtherTask());
  console.log(JSON.stringify(out));
})().catch(error => {console.error(error.stack); process.exit(3);});
""" % (
    json.dumps(base64.b64encode(_one_pixel_png()).decode("ascii")),
    json.dumps(RGBA),
    json.dumps(SOURCE),
    json.dumps(SOURCE),
)


def _png_chunks(case: unittest.TestCase, data: bytes) -> list[tuple[bytes, bytes]]:
    case.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
    chunks = []
    at = 8
    while at < len(data):
        length = int.from_bytes(data[at:at + 4], "big")
        kind, body = data[at + 4:at + 8], data[at + 8:at + 8 + length]
        stored = int.from_bytes(data[at + 8 + length:at + 12 + length], "big")
        case.assertEqual(stored, zlib.crc32(kind + body) & 0xFFFFFFFF, f"checksum of the {kind!r} chunk")
        chunks.append((kind, body))
        at += 12 + length
    return chunks


def _trailer(case: unittest.TestCase, data: bytes) -> tuple[int, str]:
    """The object count and the trailer line, after checking every listed offset."""
    start = data.rindex(b"\nxref\n") + 1
    lines = data[start + 5:].split(b"\n")
    count = int(lines[0].split()[1])
    entries = lines[1:count + 1]
    case.assertEqual(lines[count + 1], b"trailer")
    case.assertEqual(lines[count + 3], b"startxref")
    case.assertEqual(int(lines[count + 4]), start, "startxref must give the position of the table")
    case.assertEqual(lines[count + 5], b"%%EOF")
    case.assertEqual(len(data), start + 5 + sum(len(line) + 1 for line in lines[:count + 6]) - 1, "nothing follows the file end")
    for number, entry in enumerate(entries):
        case.assertEqual(entry[10:], b" 65535 f " if number == 0 else b" 00000 n ", entry)
        if number:
            offset = int(entry[:10])
            case.assertTrue(data[offset:].startswith(f"{number} 0 obj".encode()), f"entry {number} points at {offset}")
    return count, lines[count + 2].decode("latin-1")


class DraftSourceFilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = _node()
        if node is None:
            raise unittest.SkipTest("node is not available")
        cls.work = tempfile.TemporaryDirectory(prefix="rf_prdraft_")
        # The script is the only file of a new folder; nothing is imported from there.
        script = Path(cls.work.name, "files.js")
        script.write_text(_extract(INDEX.read_text(encoding="utf-8")) + "\n" + _SCRIPT, encoding="utf-8")
        run = subprocess.run([node, str(script)], cwd=cls.work.name, capture_output=True,
                             text=True, encoding="utf-8", timeout=120)
        if run.returncode != 0:
            raise AssertionError(run.stderr[-3000:])
        cls.out = json.loads(run.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "work"):
            cls.work.cleanup()

    def _blob(self, key: str) -> bytes:
        return base64.b64decode(self.out[key])

    def test_png_text_chunk_holds_the_source_in_any_language(self):
        chunks = _png_chunks(self, self._blob("pngText"))
        self.assertEqual([kind for kind, _ in chunks], [b"IHDR", b"pHYs", b"iTXt", b"IDAT", b"IEND"])
        self.assertEqual(chunks[1][1], struct.pack(">IIB", 11811, 11811, 1), "300 dots per inch")
        self.assertEqual(chunks[2][1][:6], b"Source")
        self.assertEqual(chunks[2][1][6:11], b"\x00" * 5, "uncompressed, no language tag, no translated keyword")
        self.assertEqual(chunks[2][1][11:].decode("utf-8"), SOURCE)

    def test_png_without_source_keeps_the_resolution_chunk_only(self):
        data = self._blob("pngPlain")
        chunks = _png_chunks(self, data)
        self.assertEqual([kind for kind, _ in chunks], [b"IHDR", b"pHYs", b"IDAT", b"IEND"])
        original = _one_pixel_png()
        self.assertEqual(data[:33], original[:33], "the image header is untouched")
        self.assertEqual(data[54:], original[33:], "the image data is untouched")

    def test_pdf_has_an_information_dictionary_naming_the_task(self):
        data = self._blob("pdfWith")
        self.assertTrue(data.startswith(b"%PDF-1.4\n"), data[:16])
        count, trailer = _trailer(self, data)
        self.assertEqual(count, 7)
        self.assertEqual(trailer, "<</Size 7 /Root 1 0 R /Info 6 0 R>>")
        self.assertIn(b"/MediaBox [0 0 0.48 0.24]", data, "the page keeps the physical size of the image")
        info = re.search(rb"(?m)^6 0 obj\n<<(.*)>>\nendobj\n", data, re.S)
        self.assertIsNotNone(info, data[-600:])
        self.assertIn(b"/Producer (ReviewFlow)", info.group(1))
        title = re.search(rb"/Title <([0-9A-Fa-f]+)>", info.group(1))
        self.assertIsNotNone(title, info.group(1))
        # The mark at the start tells a reader the byte order; decoding drops it.
        self.assertEqual(bytes.fromhex(title.group(1).decode()).decode("utf-16"), SOURCE)
        image = re.search(
            rb"(?m)^4 0 obj\n<</Type /XObject /Subtype /Image /Width 2 /Height 1 /ColorSpace /DeviceRGB "
            rb"/BitsPerComponent 8( /Filter /FlateDecode)? /Length (\d+)>>\nstream\n", data)
        self.assertIsNotNone(image, data[:900])
        end = image.end() + int(image.group(2))
        raw = data[image.end():end]
        self.assertEqual(data[end:end + 11], b"\nendstream\n", "the stream has the stated length")
        self.assertEqual(zlib.decompress(raw) if image.group(1) else raw, RGB)

    def test_pdf_without_source_has_no_information_dictionary(self):
        data = self._blob("pdfPlain")
        count, trailer = _trailer(self, data)
        self.assertEqual(count, 6)
        self.assertEqual(trailer, "<</Size 6 /Root 1 0 R>>")
        self.assertNotIn(b"/Info", data)
        self.assertNotIn(b"/Title", data)

    def test_pdf_text_strings_are_utf16_with_a_byte_order_mark(self):
        self.assertEqual(self.out["pdfText"], ["<FEFF4e2d>", "<FEFF0061d83dde00>", "<FEFF>"])

    def test_file_source_sentence(self):
        none, frozen, live, cleared = self.out["fileSource"]
        self.assertEqual(none, "ReviewFlow PRISMA 2020 flow figure; source: manual entry, no task metrics")
        self.assertEqual(frozen, SOURCE)
        self.assertEqual(live, 'ReviewFlow PRISMA 2020 flow figure; source: task "任务 甲" (task-1)')
        self.assertEqual(cleared, none)

    def test_other_task_is_told_by_the_task_id(self):
        self.assertEqual(self.out["other"], [False, False, True])


class DraftSourcePageTests(unittest.TestCase):
    """The page wiring and the sentences, as the source states them."""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.task_ui = TASK_UI.read_text(encoding="utf-8")
        cls.snapshot_ui = SNAPSHOT_UI.read_text(encoding="utf-8")
        # The wizard sentences live in the wizard pack, the reconciliation one in its own pack.
        cls.pack = "\n".join(path.read_text(encoding="utf-8") for path in (PRISMA_PACK, SNAPSHOT_PACK))
        cls.arabic = ARABIC.read_text(encoding="utf-8")

    def test_every_sentence_exists_in_ten_languages_and_arabic(self):
        for sentence in SENTENCES:
            with self.subTest(sentence=sentence):
                rows = [line for line in self.pack.splitlines()
                        if line.lstrip().startswith("['" + sentence + "',")]
                self.assertEqual(len(rows), 1, f"the PRISMA pack needs one row for {sentence!r}")
                row = _cells(rows[0])
                self.assertEqual(len(row), 10, row)
                for cell in row:
                    self.assertTrue(cell.strip(), row)
                    for mark in ("{0}", "{1}", "{2}"):
                        self.assertEqual(cell.count(mark), sentence.count(mark), cell)
                entries = [line for line in self.arabic.splitlines()
                           if line.lstrip().startswith("'" + sentence + "':")]
                self.assertEqual(len(entries), 1, f"Arabic needs one entry for {sentence!r}")
                entry = _cells(entries[0])
                self.assertEqual(len(entry), 2, entries[0])
                for mark in ("{0}", "{1}", "{2}"):
                    self.assertEqual(entry[1].count(mark), sentence.count(mark), entry[1])

    def test_result_area_states_the_source_and_is_redrawn_when_the_task_changes(self):
        self.assertIn("box.append(prDraftSourceNote());", self.html)
        self.assertIn("document.addEventListener('reviewflow:task-context-changed', () => { if (S.prLast) prRenderResult(); });",
                      self.html)
        self.assertIn("class: 'hint pr-draft-source' + (other ? ' is-other-task' : '')", self.html)
        self.assertIn("text: T('导入任务指标'),\n    onclick: () => $('#prImport').click()", self.html)

    def test_downloads_carry_the_source(self):
        self.assertIn("new Blob(['// ' + prDraftFileSource() + '\\n' + S.prLast.dot]", self.html)
        self.assertIn("prPngWithDpi(canvas, 300, prDraftFileSource())", self.html)
        self.assertIn("const blob = await prSvgToPdf(prDraftFileSource());", self.html)
        self.assertEqual(self.html.count("' + prDraftDownloadSuffix(), 'inc')"), 3, "SVG, PNG and PDF notices")

    def test_applying_no_metric_leaves_the_form_and_its_source_alone(self):
        self.assertIn("if(!chosen.length){status('No metric was selected; the form keeps its current values.');return;}",
                      self.task_ui)
        start = self.task_ui.index("\n", self.task_ui.index("const chosen=choices.filter(c=>c.check.checked);"))
        applying = self.task_ui[start:self.task_ui.index("}finally{", start)]
        self.assertIn("task_id:S.task.task_id,task_name:S.task.name", applying)
        self.assertIn("lastTask=scope;", applying)
        # Everything after the guard only sees the ticked metrics.
        self.assertNotIn("choices.filter(c=>c.check.checked)", applying)
        self.assertLess(applying.index("if(!chosen.length)"), applying.index("U.provenance="))

    def test_reconciliation_names_the_open_task(self):
        self.assertIn("const owner = node('p', '', {class: 'hint rf-prisma-owner'});", self.snapshot_ui)
        # The block may hold more after the counts (the dialog of the large figure).
        self.assertRegex(self.snapshot_ui, r"section\.append\(title, controls, status, owner, content[,)]")
        self.assertIn("owner.textContent = T('对账对象：当前任务《{0}》。', S.task?.name || S.task?.task_id || '');",
                      self.snapshot_ui)
        self.assertIn("owner.textContent = '';", self.snapshot_ui)
        self.assertIn("['对账对象：当前任务《{0}》。',", SNAPSHOT_PACK.read_text(encoding="utf-8"),
                      "the sentence of the reconciliation block lives in the pack of that block")


if __name__ == "__main__":
    unittest.main(verbosity=2)
