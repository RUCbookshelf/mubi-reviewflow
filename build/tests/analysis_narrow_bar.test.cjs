'use strict';
/*
 * The bar of the pooled analysis on a phone (the rules that the page wrap-up added to
 * custom_frontend/analysis_workbench.css). Narrower than 760px the bar cannot hold its title and its four
 * buttons side by side: in Arabic the buttons are 575 pixels wide and in French 615, while the bar of a
 * 390-pixel phone is 366. What it looks like in a real browser is the business of
 * test_r10_u4_nav_browser.cjs (its last check); these tests only pin the rules it relies on, so that a
 * later edit of the style sheet that undoes one of them is red without a browser.
 *
 * Run the file against the code before the change with RF_CORE_REPO=<that tree>: the tests of the narrow
 * bar are red there.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const css = fs.readFileSync(path.join(root, 'custom_frontend', 'analysis_workbench.css'), 'utf8').replace(/\r\n/g, '\n');
const test = (name, run) => suite(name, {timeout: 5000}, run);

/* Every block of the narrow window (the lines between the braces of one "max-width:760px" rule). */
const narrowBlocks = [...css.matchAll(/@media \(max-width:760px\) \{([\s\S]*?)\n\}/g)].map(match => match[1]);
const rulesOf = text => text.split('\n').map(line => line.trim()).filter(Boolean);

test('narrower than 760px the bar of the pooled analysis wraps: the title takes a line of its own and the four buttons two lines of two', () => {
  const block = narrowBlocks.find(text => text.includes('.an-header-actions {flex:1 1 100%'));
  assert.ok(block, 'the block of the narrow bar is inside a rule of the narrow window');
  const rules = rulesOf(block);
  assert.ok(rules.includes('.an-analysis-header {flex-wrap:wrap}'), 'the bar may wrap');
  assert.ok(rules.includes('.an-analysis-heading {flex:1 1 100%}'), 'the title (with the state of the run) takes the whole first line');
  assert.ok(rules.includes('.an-header-actions {flex:1 1 100%;min-width:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}'),
    'the buttons take the lines under it, two on a line, each as wide as its half, and the group is never wider than the bar');
  assert.ok(rules.includes('.an-header-actions>.btn {min-width:0}'), 'a button may be made as narrow as its half, a long name wraps inside it');
  assert.ok(rules.includes('.an-export-wrap {display:flex;min-width:0}'), 'the export button fills its half like the others');
  assert.ok(rules.includes('.page[data-p="analysis"] .an-export-button {flex:1;min-width:0}'), 'the export button itself fills its half');
  assert.ok(rules.includes('.an-export-menu {right:auto;left:auto;inset-inline-end:0}'),
    'the menu of the export button opens from the edge of the window that is nearest, in a right-to-left interface too');
});

test('the block of the narrow bar comes after the other rules of the narrow window, so that it is the one that holds', () => {
  const at = css.indexOf('.an-header-actions {flex:1 1 100%;min-width:0;display:grid');
  assert.ok(at > 0, 'the block is there');
  const later = css.slice(at).match(/@media \(max-width:(?:760|480)px\)/);
  assert.equal(later, null, 'no other rule of the narrow window follows it and undoes part of it');
  const gap = css.slice(0, at).match(/\.an-header-actions \{gap:5px\}/);
  assert.ok(gap, 'the rule of the gap of the narrow window is before it');
});

test('wide windows keep the bar as it was: outside the narrow window the title and the buttons share one line', () => {
  const wide = css.replace(/@media \(max-width:760px\) \{[\s\S]*?\n\}/g, '').replace(/@media \(max-width:480px\) \{[\s\S]*?\n\}/g, '');
  assert.match(wide, /\.an-analysis-header \{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:15px\}/);
  assert.match(wide, /\.an-header-actions \{display:flex;gap:8px;align-items:center;flex:none\}/);
  assert.doesNotMatch(wide, /\.an-analysis-header \{flex-wrap/, 'the bar of a wide window does not wrap');
  assert.match(wide, /\.an-export-menu \{position:absolute;[^}]*inset-inline-end:0;/, 'the menu opens inward in both reading directions');
  assert.doesNotMatch(wide, /\.an-export-menu \{[^}]*(?:left|right):/, 'a physical edge must not override the reading end');
  const html = fs.readFileSync(path.join(root, 'custom_frontend', 'index.html'), 'utf8').replace(/\r\n/g, '\n');
  const token = html.match(/\.\/analysis_workbench\.css\?v=(\d{8}-[a-z0-9-]+)"/);
  assert.ok(token, 'the style sheet is loaded with a version token');
});

test('The progress table keeps both actions at the reading end on wide windows and the study on phones', () => {
  const wide = [...css.matchAll(/@media \(min-width:721px\) \{([\s\S]*?)\n\}/g)].map(match => match[1]).join('\n');
  assert.match(wide, /\.an-team-rob-progress th:last-child,\s*\.page\[data-p="analysis"\] \.an-team-rob-progress td\.an-team-rob-act \{position:sticky;inset-inline-end:0;z-index:1;background:var\(--surface\)/);
  assert.match(wide, /\.an-team-rob-progress \.an-team-rob-act \.btn \{display:block;width:max-content;/);
  assert.match(css, /@media \(max-width:720px\) \{[^@]*\.an-team-rob-progress td\.an-team-rob-study \{position:sticky;inset-inline-start:0/);
});

test('Team review tabs wrap as whole labels without compressing the selected tab', () => {
  assert.match(css, /\.an-team-rob-tabs \{display:flex;flex-wrap:wrap;/);
  assert.match(css, /\.an-team-rob-tab \{flex:none;white-space:nowrap;/);
  assert.match(css, /@media \(max-width:720px\) \{[^@]*\.an-team-rob-tabs \{display:none\}/);
});

test('The result scope takes the largest share of the chart row before the other controls', () => {
  const wide = [...css.matchAll(/@media \(min-width:721px\) \{([\s\S]*?)\n\}/g)].map(match => match[1]).join('\n');
  const control = '#anTeamRobChart .an-team-rob-controls .an-team-rob-field';
  assert.ok(wide.includes(control + ' {flex:1 1 0;min-width:150px}'), 'divide the whole row among the four controls');
  assert.ok(wide.includes(control + ':nth-child(-n+2) {flex-grow:2}'));
  assert.ok(wide.includes(control + ':first-child {flex-grow:2.2}'), 'leave room for the time point of the result scope');
});
