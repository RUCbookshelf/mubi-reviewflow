'use strict';
/* Geometry nail for the 390px full-text toolbar: the document position chip
   must not overlap the list/filters buttons, a long clamped title must stay
   clear of them, and the opened filter panel must not cover the controls.
   Real toolbar markup from index.html and the real app stylesheets (inlined)
   are rendered at 390x844; the module behaviour of moving the position chip
   into the status line is reproduced, since the shipped CSS keys on that. */
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const { test } = require('node:test');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const root = path.resolve(__dirname, '../..'), frontend = path.join(root, 'custom_frontend');
const index = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8');
const css = ['reading_workspace.css', 'mobile-app-layout.css', 'evidence-layout.css']
  .map(name => fs.readFileSync(path.join(frontend, name), 'utf8')).join('\n');
const toolbarMatch = index.match(/<div class="row" style="margin-top:0">([\s\S]*?)<b id="ftDocTitle"/);
assert.ok(toolbarMatch, 'full-text toolbar markup not found in index.html');
const toolbarInner = toolbarMatch[1].replace(/\bhidden\b/g, '');
const html = `<!doctype html><html><head><meta charset="utf-8">
<style>body{margin:0;font:14px system-ui}#ftDocTitle{font-size:.9rem}</style>
<style>${css}</style></head>
<body class="rf-mobile-app-preview rf-layout-preview-compact">
<div id="appMain"><section class="page rf-fulltext-reader" data-p="fulltext">
<div class="row" style="margin-top:0">${toolbarInner}<b id="ftDocTitle"></b></div>
<div class="rf-mobile-document-status"></div>
<aside class="rf-reading-panel" hidden><div class="rf-reading-filters" style="min-height:80px">filter controls</div></aside>
</section></div></body></html>`;

test('position chip, long title, filter panel and toolbar controls do not overlap at 390px', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await page.setContent(html, { waitUntil: 'load' });
  const areas = await page.evaluate(() => {
    // mobile_concept moves the position chip into its own status line
    const status = document.querySelector('.rf-fulltext-reader .rf-mobile-document-status');
    const label = document.getElementById('ftDocLabel');
    if (status && label) { label.textContent = 'Full-text report 1 / 5'; status.append(label); }
    const toggle = document.getElementById('ftQueueToggle');
    toggle.textContent = 'Article list';
    const conditions = document.getElementById('fulltextConditionsToggle');
    conditions.textContent = 'Filters';
    const title = document.getElementById('ftDocTitle');
    title.textContent = 'Effectiveness of a very long multi-session mindfulness based intervention programme for chronic low back pain in primary care: a pragmatic randomised controlled trial with twelve month follow-up';
    const rect = el => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: r.left, t: r.top, r: r.right, b: r.bottom }; };
    const overlap = (a, b) => {
      if (!a || !b) return 0;
      const x = Math.max(0, Math.min(a.r, b.r) - Math.max(a.l, b.l));
      const y = Math.max(0, Math.min(a.b, b.b) - Math.max(a.t, b.t));
      return Math.round(x * y);
    };
    const chip = document.querySelector('.rf-mobile-document-status #ftDocLabel');
    const panel = document.querySelector('.rf-reading-panel');
    panel.hidden = false;
    const filters = document.querySelector('.rf-reading-filters');
    return {
      chipVisible: !!chip?.getClientRects().length,
      panelVisible: filters.getClientRects().length > 0,
      chipVsList: overlap(rect(chip), rect(toggle)),
      chipVsFilters: overlap(rect(chip), rect(conditions)),
      titleVsList: overlap(rect(title), rect(toggle)),
      titleVsFilters: overlap(rect(title), rect(conditions)),
      titleVsChip: overlap(rect(title), rect(chip)),
      panelVsList: overlap(rect(filters), rect(toggle)),
      panelVsFilters: overlap(rect(filters), rect(conditions)),
      panelVsChip: overlap(rect(filters), rect(chip)),
    };
  });
  assert.ok(areas.chipVisible, 'position chip did not render');
  assert.ok(areas.panelVisible, 'filter panel did not render');
  for (const [key, area] of Object.entries(areas)) {
    if (key.endsWith('Visible')) continue;
    assert.equal(area, 0, `overlapping geometry: ${key} area=${area}px²`);
  }
  } finally { await browser.close(); }
});
