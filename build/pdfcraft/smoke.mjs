// Offline contract test. Generate a tiny PDF with cropped, rotated and blank pages.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const base = process.argv[2]
    ? pathToFileURL(resolve(process.argv[2]) + '/')
    : new URL('../../custom_frontend/vendor/pdfcraft/', import.meta.url);
let fetches = 0;
globalThis.fetch = async url => {
    assert.equal(String(url), new URL('reader_bg.wasm', base).href);
    fetches++;
    return new Response(await readFile(new URL(url)), { headers: { 'Content-Type': 'application/wasm' } });
};
const { open } = await import(new URL('pdfcraft.js', base));

function fixture() {
    const content = [
        '1 0 0 rg 30 40 40 20 re f',
        '0 0 0 rg BT /F1 18 Tf 40 150 Td (Alpha Beta) Tj 0 -34 Td (Gamma) Tj ET',
    ].join('\n') + '\n';
    const objects = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        '<< /Type /Pages /Count 6 /Kids [5 0 R 6 0 R 7 0 R 8 0 R 9 0 R 10 0 R] ' +
        '/MediaBox [0 0 320 240] /CropBox [10 20 310 220] /Resources << /Font << /F1 3 0 R >> >> >>',
        '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        '<< /Length ' + content.length + ' >>\nstream\n' + content + 'endstream',
        ...[0, 90, 180, 270].map(angle =>
            '<< /Type /Page /Parent 2 0 R /Rotate ' + angle + ' /Contents 4 0 R >>'),
        '<< /Type /Page /Parent 2 0 R /UserUnit 2 /Contents 4 0 R >>',
        '<< /Type /Page /Parent 2 0 R >>',
    ];
    let data = '%PDF-1.7\n';
    const offsets = [];
    for (const [i, obj] of objects.entries()) {
        offsets.push(String(data.length).padStart(10, '0'));
        data += (i + 1) + ' 0 obj\n' + obj + '\nendobj\n';
    }
    const xref = data.length;
    data += 'xref\n0 11\n0000000000 65535 f \n';
    for (const offset of offsets) data += offset + ' 00000 n \n';
    data += 'trailer\n<< /Size 11 /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n';
    return new TextEncoder().encode(data);
}

const input = fixture();
const pdf = await open(input);
assert.equal(pdf.numPages, 6);
for (const n of [0, 7, 1.2, NaN, -1]) assert.throws(() => pdf.getPage(n));
const first = pdf.getPage(1);
for (const scale of [0, NaN, -1, Infinity, 1e6]) assert.throws(() => first.render(scale));

const expectations = [
    [300, 200, 0, 40, 170],
    [200, 300, 90, 30, 40],
    [300, 200, 180, 260, 30],
    [200, 300, 270, 170, 260],
    [600, 400, 0, 80, 340],
];
for (const [index, [w, h, angle, redX, redY]] of expectations.entries()) {
    const page = pdf.getPage(index + 1);
    assert.deepEqual([page.width, page.height], [w, h]);
    const words = page.text();
    console.log('page', index + 1, w, h, JSON.stringify(words));
    assert.equal(words.map(word => word.text).join(''), 'Alpha Beta\nGamma');
    for (const scale of [1, 1.5]) {
        const { rgba, width, height } = page.render(scale);
        assert.deepEqual([width, height], [w * scale, h * scale]);
        assert.ok(rgba instanceof Uint8Array);
        assert.equal(rgba.length, width * height * 4);
        const i = 4 * (redY * scale * width + redX * scale);
        assert.deepEqual([...rgba.subarray(i, i + 4)], [255, 0, 0, 255]);
        for (const item of words) {
            assert.equal((item.angle + 360) % 360, angle);
            let ink = 0;
            for (let y = Math.floor(item.y * scale); y < (item.y + item.height) * scale; y++) {
                for (let x = Math.floor(item.x * scale); x < (item.x + item.width) * scale; x++) {
                    if (rgba[4 * (y * width + x)] < 64) ink++;
                }
            }
            assert.ok(ink > 10, 'Text geometry must overlap the rendered glyphs');
        }
    }
}
assert.deepEqual(pdf.getPage(6).text(), []);
assert.ok(pdf.getPage(6).render(1).rgba.every(byte => byte === 255));
pdf.destroy();
pdf.destroy();
assert.throws(() => first.text());
assert.throws(() => first.render(1));
await assert.rejects(open(new Uint8Array()));
await assert.rejects(open(new Uint8Array([1, 2, 3])));
const reopened = await open(input.buffer);
assert.equal(reopened.numPages, 6);
reopened.destroy();
assert.equal(fetches, 1);
console.log('PdfCraft reader smoke passed');
