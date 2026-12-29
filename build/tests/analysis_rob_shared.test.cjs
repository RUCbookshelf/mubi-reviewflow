'use strict';
/*
 * Team consensus review of risk of bias: the shell of its card in the analysis page, the banner of
 * each role, the notice and the button on top of the personal tool in a team task, the way the
 * navigation treats a tool of team tasks only (listed or not, and where its address leads), the
 * button of the appraisal workspace, and the switch of the page.
 *
 * What runs here is the page's own code: navigation_registry.js and analysis_rob_shared.js whole,
 * applyRoute, refreshOffer, refreshNavigation and refreshCatalog cut out of analysis_navigation.js,
 * and the dictionary file, on a small page built by hand; the requests are answered by the test
 * with what the routes in custom_backend answer. The rest is read from the files as they are.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the tool,
 * the card and the script are missing there, so every test is red. The tests of the translations
 * are red as well against a tree whose other languages still hold the English sentence.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const between = (start, end, source) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
/* What the page scripts build comes from another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));
/* The time of a saved analysis as the page shows it: in the machine's own time zone (the server writes UTC). An oracle of its own: the zone offset added by hand and formatted with the UTC getters. */
const WHEN_OF = text => { const date = new Date(text); const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000); const two = value => String(value).padStart(2, '0');
  return two(local.getUTCMonth() + 1) + '-' + two(local.getUTCDate()) + ' ' + two(local.getUTCHours()) + ':' + two(local.getUTCMinutes()); };
/* The same with the year: how a record says when it was recorded. */
const FULL_WHEN_OF = text => { const local = new Date(new Date(text).getTime() - new Date(text).getTimezoneOffset() * 60000); const two = value => String(value).padStart(2, '0');
  return local.getUTCFullYear() + '-' + two(local.getUTCMonth() + 1) + '-' + two(local.getUTCDate()) + ' ' + two(local.getUTCHours()) + ':' + two(local.getUTCMinutes()); };
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 12; i += 1) await settle(); };
/* Every test ends in time or is red: one that never settles is marked failed, it does not hold the suite. */
const test = (name, run) => suite(name, {timeout: 5000}, run);

const TOOL = 'team-rob';
const VIEW = ['overview', 'compare', 'consensus', 'chart', 'sensitivity', 'export'];

/* ---------- a small page ----------
 * nameIn: the property an element names its tag in. A real page has localName (and tagName) and no
 * "tag"; the page built by hand here names it in tag unless a test asks for localName only. */
function node(nameIn, tag, root = null) {
  const item = {
    children: [], attrs: {}, dataset: {}, listeners: {}, style: {}, open: false,
    id: '', value: '', title: '', hidden: false, disabled: false, tabIndex: 0, root,
    /* As on a page: the control that has the focus, taken off the document with what it was in, gives the focus up to the body. */
    givesUpFocus() {
      const page = this.root?.();
      for (let at = page?.activeElement; at && at !== page.body; at = at.parentElement) {
        if (at === this) { at.focused = false; page.activeElement = page.body; return; }
      }
    },
    get textContent() { return this._text + this.children.map(child => typeof child === 'string' ? child : child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    _text: '',
    get className() { return [...this.classList.names].join(' '); },
    set className(value) { this.classList.names = new Set(String(value).split(/\s+/).filter(Boolean)); },
    classList: {names: new Set(),
      toggle(name, on) { if (on === undefined) on = !this.names.has(name); if (on) this.names.add(name); else this.names.delete(name); return on; },
      add(...names) { for (const name of names) this.classList.names.add(name); },
      remove(...names) { for (const name of names) this.classList.names.delete(name); },
      contains(name) { return this.classList.names.has(name); }},
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (name === 'class') this.className = String(value);
      else if (name === 'hidden') this.hidden = true;
      else if (['id', 'title', 'tabindex'].includes(name)) this[name === 'tabindex' ? 'tabIndex' : name] = String(value);
      else if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = String(value);
    },
    removeAttribute(name) { delete this.attrs[name]; },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    append(...added) {
      for (const child of added.flat(Infinity)) {
        if (child === null || child === undefined) continue;
        if (typeof child !== 'string') child.parentElement = this;
        this.children.push(child);
      }
    },
    prepend(...added) { this.children.unshift(...added.filter(child => child != null)); },
    after(...added) {
      if (!this.parentElement) return;
      const at = this.parentElement;
      at.children.splice(at.children.indexOf(this) + 1, 0, ...added.filter(child => child != null));
      for (const child of added) if (child && typeof child !== 'string') child.parentElement = at;
    },
    /* Before this node, and taking it off its parent: the node itself stays where the page can act on it. */
    before(...added) {
      if (!this.parentElement) return;
      const at = this.parentElement, nodes = added.flat(Infinity).filter(child => child != null);
      at.children.splice(at.children.indexOf(this), 0, ...nodes);
      for (const child of nodes) if (typeof child !== 'string') child.parentElement = at;
    },
    remove() {
      if (!this.parentElement) return;
      const at = this.parentElement, index = at.children.indexOf(this);
      if (index >= 0) at.children.splice(index, 1);
      this.parentElement = null;
    },
    replaceChildren(...added) { this.givesUpFocus(); this.children = []; this._text = ''; this.append(...added); },
    replaceWith(next) {
      this.givesUpFocus();
      const at = this.parentElement;
      at.children[at.children.indexOf(this)] = next;
      next.parentElement = at;
    },
    /* One control has the focus at a time, as on a page: the one that had it gives it up. */
    focus() {
      const page = this.root?.();
      if (page?.activeElement && page.activeElement !== this) page.activeElement.focused = false;
      if (page) page.activeElement = this;
      this.focused = true;
    },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    /* The word of an element reaches the element and then those around it, as on a page. */
    dispatchEvent(event) {
      event.target = this;
      for (let at = this; at; at = at.parentElement) {
        event.currentTarget = at;
        for (const handler of (at.listeners[event.type] || []).slice()) handler(event);
        if (event.cancelBubble) break;
      }
      return true;
    },
    closest(selector) {
      for (let at = this; at; at = at.parentElement) {
        const want = selector.replace(/^\[|\]$/g, '').split('=');
        if (want[0] in at.attrs && (want[1] === undefined || at.attrs[want[0]] === want[1].replace(/"/g, ''))) return at;
      }
      return null;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    /* A selector is a tag, an id, or an attribute with or without a value ("[data-x]", '[data-x="y"]'),
       or a tag with one of those ("input[data-x]"). */
    querySelectorAll(selector) {
      const found = [];
      const visit = current => {
        for (const child of current.children) {
          if (typeof child === 'string') continue;
          if (matches(child, selector.split(',')[0].trim())) found.push(child);
          visit(child);
        }
      };
      visit(this);
      return found;
    },
  };
  item[nameIn] = tag;
  item.nameIn = nameIn;
  Object.defineProperties(item, {parentElement: {value: null, writable: true}});
  return item;
}
function matches(node, selector) {
  const parts = /^([a-z0-9-]*)(?:#([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\])?$/.exec(selector);
  if (!parts || (!parts[1] && parts[2] === undefined && parts[3] === undefined)) {
    throw new Error('the small page does not know this selector: ' + selector);
  }
  if (parts[1] && node[node.nameIn] !== parts[1].toLowerCase()) return false;
  if (parts[2] !== undefined) return node.id === parts[2];
  if (parts[3] === undefined) return true;
  return parts[4] === undefined ? parts[3] in node.attrs : node.getAttribute(parts[3]) === parts[4];
}

/* ---------- the real dictionary of the review, read through a T() of the page's kind ----------
 * The sentences of the personal tool the review reuses (robEditor.*) are in the personal tool's own
 * dictionary, so both files are read. */
const LANGUAGES = ['zh', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko'];
function dictionary(files = ['analysis_rob_editor_locale.js', 'analysis_rob_shared_locale.js']) {
  const context = {rows: new Map(), RFLang: {register(pairs) { for (const row of pairs) for (const alias of row.aliases || []) context.rows.set(alias, row); }}};
  for (const file of files) vm.runInNewContext(read(file), context, {filename: file});
  return context.rows;
}
function translateFrom(rows, language) {
  return (key, ...args) => {
    const row = rows.get(key);
    const text = row ? row[LANGUAGES.indexOf(language)] : key;
    return args.length ? text.replace(/\{(\d+)\}/g, (_, index) => args[index]) : text;
  };
}

/* ---------- the registry, as the page loads it ---------- */
function registryPage() {
  const context = {window: {}, document: {getElementById: () => null}};
  vm.runInNewContext(read('navigation_registry.js'), context, {filename: 'navigation_registry.js'});
  return context;
}

/* ---------- what the server answers ----------
 * team: what team-progress says about the task (custom_backend.main: "team" is whether the task was
 * latched as a team task; "owner_user_id" is the task owner). me: what the catalog of the review
 * says about the one who asks (custom_backend.rob_shared_api.shared_catalog: "me" with user_id,
 * username, is_owner, can_submit, can_reconcile; the owner reads everything whatever the owner's
 * role, so can_reconcile is true for the owner). ownerRole: the business role the owner chose for
 * the owner's own account (GET …/collaboration/business-role lists a row with "role" per account).
 * refused: the catalog answers 403 (an account with no role).
 * catalog: the rest of the catalog's answer (mappings, studies, strata). records: what the list of
 * the records answers at first (every record, whoever's it is; the route answers a coder the coder's
 * own only, so a test that is not the owner puts only the coder's in). legacy: what the list
 * answers as legacy_pending (the owner's records of the personal tool; the route gives a coder an
 * empty list, so a test of a coder may pass some all the same to see that the page shows none of
 * them). A record the page saves is
 * kept as the storage keeps it (coscreen.rob_storage.save_record, coscreen.risk_of_bias_contract:
 * revision 1 when it is created, the next revision when it is revised, the expected revision wrong
 * → 409 revision_conflict). What was sent is in writes. */
const CATALOG = '/analysis/risk-of-bias/v2/shared/catalog';
const RECORDS = '/analysis/risk-of-bias/v2/shared';
const refusal = (status, code, message, params = {}) => Object.assign(new Error(message), {status, errorCode: code, messageKey: 'analysis.rob.' + code, params});
/* The chart route, as the server answers it (custom_backend.rob_shared_api.shared_chart,
 * coscreen.risk_of_bias_contract.build_chart_data): the references must be exact integers of results
 * the catalog offers at that version, all in one result scope; a row per record of the one asked for
 * that links the selected versions (made with the tool asked for), a row not recorded per result
 * nobody judged when a row is a study, the records that could not be placed with why, the judgements
 * per domain, and the exchange format of robvis. A study with several rows is refused when a row is
 * a study. */
const ROBVIS_WORDS = {'low': 'Low', 'some concerns': 'Some concerns', 'high': 'High', 'moderate': 'Moderate', 'serious': 'Serious',
  'critical': 'Critical', 'no information': 'No information', 'unclear': 'Unclear'};
function chartAnswer({url, body, catalog, records, legacy, writes, onWrite}) {
  writes.push({method: 'POST', url, body});
  const answer = onWrite?.({method: 'POST', url: RECORDS + '/chart', body});
  if (answer) throw answer;
  const refs = body.result_refs;
  if (!Array.isArray(refs) || !refs.length || refs.some(ref => !Number.isInteger(ref.result_id) || !Number.isInteger(ref.effect_version_id))) {
    throw refusal(400, 'invalid_result_ref', 'Invalid result reference.');
  }
  const effects = refs.map(ref => {
    const stratum = (catalog?.strata || []).find(item => (item.results || []).some(row => row.result_id === ref.result_id && row.effect_version_id === ref.effect_version_id));
    return stratum ? {result_id: ref.result_id, effect_version_id: ref.effect_version_id,
      study_id: stratum.results.find(row => row.result_id === ref.result_id).study_id, ...scopeKeyParts(stratum)} : null;
  });
  if (effects.some(item => !item)) throw refusal(400, 'effect_version_unavailable', 'An exact result version is unavailable.');
  if (new Set(effects.map(item => JSON.stringify([item.comparison, item.outcome, item.timepoint]))).size !== 1) {
    throw refusal(400, 'mixed_result_strata', 'Chart one comparison, outcome, and time point at a time');
  }
  const mapping = (catalog?.mappings || []).find(item => toolKey(item) === toolKey(body));
  const unit = body.statistical_unit, selector = body.selector || {}, mine = selector.kind === 'reviewer' ? selector.reviewer_id : selector.consensus_set_id;
  const selected = new Set(refs.map(ref => ref.result_id + ':' + ref.effect_version_id));
  const rows = [], pending = [];
  for (const record of [...records, ...legacy]) {
    const asked = selector.kind === 'reviewer' ? ['independent', 'legacy'].includes(record.record_kind) && record.reviewer_id === mine
      : record.record_kind === 'consensus' && record.consensus_set_id === mine;
    if (!asked || record.framework !== body.framework) continue;
    const linked = [...selected].filter(key => (record.result_links || []).some(link => link.result_id + ':' + link.effect_version_id === key));
    if (!linked.length) {
      if ((record.result_links || []).some(link => refs.some(ref => ref.result_id === link.result_id))) {
        pending.push({record_id: record.record_id, study_id: record.study_id, reason: 'result_version_mismatch'});
      } else if (record.record_kind === 'legacy' && effects.some(item => item.study_id === record.study_id)) {
        pending.push({record_id: record.record_id, study_id: record.study_id, reason: 'legacy_result_unbound'});
      }
      continue;
    }
    if ((record.mapping_status || 'supported') !== 'supported' || (record.mapping_id && mapping && record.mapping_id !== mapping.mapping_id)) {
      pending.push({record_id: record.record_id, study_id: record.study_id, reason: record.mapping_status || 'mapping_mismatch'});
      continue;
    }
    rows.push({record_id: record.record_id, assessment_status: 'recorded', revision: record.revision, study_id: record.study_id, linked,
      domains: plain(record.domains), overall: record.overall ? plain(record.overall) : null});
  }
  if (unit === 'study') {
    for (const effect of effects) if (!rows.some(row => row.linked.includes(effect.result_id + ':' + effect.effect_version_id))) {
      rows.push({record_id: null, assessment_status: 'not_recorded', revision: null, study_id: effect.study_id, linked: [], domains: {}, overall: null});
    }
  }
  rows.sort((a, b) => String(a.study_id).localeCompare(String(b.study_id)));
  if (unit === 'study') {
    const counts = {};
    for (const row of rows) counts[row.study_id] = (counts[row.study_id] || 0) + 1;
    const ambiguous = Object.keys(counts).filter(id => counts[id] > 1);
    if (ambiguous.length) throw refusal(400, 'ambiguous_study_unit', 'Multiple assessments for a study; filter to one exact result or record', {study_ids: ambiguous});
  }
  const keys = mapping ? mapping.domains.map(domain => domain.key) : [];
  const stateOf = value => value && value.status === 'recorded' ? 'recorded' : 'not_recorded';
  const line = (key, values) => {
    const counts = {};
    for (const value of values) { const word = stateOf(value) === 'recorded' ? value.judgement : 'not_recorded'; counts[word] = (counts[word] || 0) + 1; }
    return {key, counts, n_total: values.length, n_recorded: values.filter(value => stateOf(value) === 'recorded').length,
      n_not_recorded: values.filter(value => stateOf(value) !== 'recorded').length};
  };
  const riskKeys = keys.filter(key => !key.startsWith('applicability')), applicabilityKeys = keys.filter(key => key.startsWith('applicability'));
  const distributions = {statistical_unit: unit, weighting: 'equal', n_selected_results: refs.length,
    n_unassessed_results: rows.filter(row => row.assessment_status === 'not_recorded').length, n_units: rows.length,
    risk_of_bias: riskKeys.map(key => line(key, rows.map(row => row.domains[key]))),
    applicability: applicabilityKeys.map(key => line(key, rows.map(row => row.domains[key])))};
  if (mapping?.overall_supported) distributions.overall = line('overall', rows.map(row => row.overall));
  const matrix = (spec, prefix, withOverall) => {
    const hasOverall = withOverall && rows.length > 0 && rows.every(row => row.overall && row.overall.status === 'recorded');
    const allRecorded = rows.every(row => spec.every(key => stateOf(row.domains[key]) === 'recorded'));
    const unique = new Set(rows.map(row => row.study_id)).size === rows.length;
    const limitations = [];
    if (unit !== 'study' || !unique) limitations.push('robvis expects one row per study');
    if (!allRecorded) limitations.push('not_recorded is preserved and is not a framework judgement');
    if (withOverall && !hasOverall) limitations.push('overall is omitted; use overall=FALSE');
    return {columns: [{key: 'Study', label: 'Study ID', type: 'study'}, ...spec.map((key, at) => ({key: prefix + (at + 1), label: key, type: 'domain'}))],
      rows: rows.map(row => ({Study: row.study_id, ...Object.fromEntries(spec.map((key, at) => [prefix + (at + 1),
        ROBVIS_WORDS[stateOf(row.domains[key]) === 'recorded' ? row.domains[key].judgement : 'not_recorded'] || 'not_recorded'])),
        ...(hasOverall ? {Overall: ROBVIS_WORDS[row.overall.judgement]} : {})})),
      overall: hasOverall, direct_import_possible: rows.length > 0 && unit === 'study' && unique && allRecorded, limitations};
  };
  return {schema_version: 'reviewflow.rob-chart/1',
    mapping: {framework: body.framework, tool_version: body.tool_version, variant: body.variant, mapping_id: mapping?.mapping_id || null, overall_supported: !!mapping?.overall_supported},
    selection: {selector, result_refs: refs, statistical_unit: unit, weighting: 'equal'}, rows, distributions, pending_reconciliation: pending,
    robvis_interchange: {format: 'reviewflow.robvis-interchange/1', risk_of_bias: matrix(riskKeys, 'D', !!mapping?.overall_supported),
      ...(applicabilityKeys.length ? {applicability: {...matrix(applicabilityKeys, 'A', false), judgement_labels: ['Low', 'Unclear', 'High']}} : {})}};
}
const scopeKeyParts = stratum => ({comparison: stratum.comparison, outcome: stratum.outcome, timepoint: stratum.timepoint});
/* The sensitivity route, as the server answers it (custom_backend.rob_shared_api.shared_sensitivity,
 * coscreen.rob_v2_sensitivity.analyze): the body is exactly what the page asks with; every reference
 * must be a current result of one result scope, one result per study, two studies at least; the
 * fixed effect model has no modified HKSJ interval; every reference must have exactly one record of
 * the one asked for at that version, with nothing pending; two studies must remain after the
 * exclusion. Every run is kept and answered with its number. The pooled numbers are those of a
 * fixed effect by inverse variance on estimates made of the result ids (each with a standard error of
 * 0.2), so that they can be checked by hand. */
function sensitivityAnswer({url, body, catalog, records, legacy, writes, onWrite, runs}) {
  writes.push({method: 'POST', url, body});
  const answer = onWrite?.({method: 'POST', url, body});
  if (answer) throw answer;
  const keys = ['ci_method', 'exclude_judgements', 'framework', 'judgement_target', 'model', 'result_refs', 'selector', 'tool_version', 'variant'];
  if (!body || Object.keys(body).sort().join() !== keys.join()) throw refusal(400, 'invalid_sensitivity_request', 'Invalid sensitivity request.');
  if (!['fixed', 'random', 'random_pm', 'random_reml'].includes(body.model) || !['normal', 'hksj'].includes(body.ci_method) || (body.model === 'fixed' && body.ci_method === 'hksj')) {
    throw refusal(400, 'unsupported_synthesis_options', 'Unsupported model or interval method', {model: body.model, ci_method: body.ci_method});
  }
  const current = (catalog?.strata || []).flatMap(stratum => stratum.results.filter(item => item.is_current).map(item => ({...plain(stratum), ...plain(item)})));
  const refs = body.result_refs, effects = refs.map(ref => current.find(item => item.result_id === ref.result_id && item.effect_version_id === ref.effect_version_id) || null);
  if (!refs.length || effects.some(item => !item)) throw refusal(400, 'effect_version_unavailable', 'A selected result version is unavailable', {missing_result_refs: refs.filter((ref, at) => !effects[at])});
  if (new Set(effects.map(item => scopeKeyOf(item))).size !== 1) throw refusal(400, 'mixed_result_strata', 'Selected result versions must share comparison, outcome, and time point');
  const byStudy = {};
  for (const item of effects) (byStudy[item.study_id] ||= []).push(item);
  const many = Object.keys(byStudy).filter(id => byStudy[id].length > 1);
  if (many.length) throw refusal(400, 'multiple_effects_per_study', 'The legacy pooling kernel requires one selected effect per study', {study_ids: many});
  if (effects.length < 2) throw refusal(400, 'too_few_studies', 'At least two independent studies are required', {n_studies: effects.length});
  const mapping = (catalog?.mappings || []).find(item => toolKey(item) === toolKey(body));
  const allowed = body.judgement_target === 'overall' ? mapping?.judgements?.overall : mapping?.judgements?.domain;
  if (!mapping || !Array.isArray(allowed)) throw refusal(400, 'invalid_judgement_target', 'Choose overall or a registered domain');
  if (!Array.isArray(body.exclude_judgements) || !body.exclude_judgements.length || body.exclude_judgements.some(word => !allowed.includes(word))) {
    throw refusal(400, 'invalid_excluded_judgement', 'Choose one or more labels from the selected judgement target');
  }
  const selected = new Set(refs.map(ref => ref.result_id + ':' + ref.effect_version_id));
  const ofWhom = record => body.selector?.kind === 'reviewer'
    ? record.record_kind === 'independent' && record.reviewer_id === body.selector.reviewer_id
    : record.record_kind === 'consensus' && record.consensus_set_id === body.selector?.consensus_set_id;
  const rows = {}, pending = [];
  for (const record of [...records, ...legacy]) {
    if (!ofWhom(record) || toolKey(record) !== toolKey(body)) continue;
    const linked = [...selected].filter(key => (record.result_links || []).some(link => link.result_id + ':' + link.effect_version_id === key));
    if (!linked.length) {
      if ((record.result_links || []).some(link => refs.some(ref => ref.result_id === link.result_id))) pending.push({record_id: record.record_id, study_id: record.study_id, reason: 'result_version_mismatch'});
      continue;
    }
    for (const key of linked) (rows[key] ||= []).push(record);
  }
  const missing = refs.filter(ref => !rows[ref.result_id + ':' + ref.effect_version_id]);
  const ambiguous = refs.filter(ref => (rows[ref.result_id + ':' + ref.effect_version_id] || []).length > 1)
    .map(ref => ({result_ref: ref, record_ids: rows[ref.result_id + ':' + ref.effect_version_id].map(record => record.record_id)}));
  if (pending.length || missing.length || ambiguous.length) {
    throw refusal(400, pending.length ? 'pending_reconciliation' : ambiguous.length ? 'assessment_ambiguous' : 'assessment_missing',
      'RoB records need reconciliation before this sensitivity analysis can run', {pending, missing_result_refs: missing, ambiguous});
  }
  const judgementOf = {};
  for (const effect of effects) {
    const record = rows[effect.result_id + ':' + effect.effect_version_id][0];
    const cell = body.judgement_target === 'overall' ? record.overall : record.domains?.[body.judgement_target];
    if (cell?.status !== 'recorded' || !cell.judgement) throw refusal(400, 'judgement_not_recorded', 'Target judgement is not recorded for an exact result version',
      {result_ref: {result_id: effect.result_id, effect_version_id: effect.effect_version_id}, judgement_target: body.judgement_target});
    judgementOf[effect.study_id] = cell.judgement;
  }
  const excluded = effects.filter(item => body.exclude_judgements.includes(judgementOf[item.study_id])), kept = effects.filter(item => !excluded.includes(item));
  if (kept.length < 2) throw refusal(400, 'too_few_studies_after_exclusion', 'At least two studies must remain after excluding the selected judgements',
    {included_study_ids: kept.map(item => item.study_id), excluded_study_ids: excluded.map(item => item.study_id)});
  const pool = (items, out) => {
    const weights = items.map(() => 25), whole = weights.reduce((sum, value) => sum + value, 0);
    const pooled = items.reduce((sum, item, at) => sum + item.result_id / 10 * weights[at], 0) / whole, se = Math.sqrt(1 / whole);
    return {n_studies: items.length, study_ids: items.map(item => item.study_id), pooled, ci_low: pooled - 1.96 * se, ci_high: pooled + 1.96 * se, excluded_study_ids: out};
  };
  const run_id = runs.length + 1, {result_refs, ...specification} = plain(body);
  const result = {all_studies: pool(effects, []), exclusion_sensitivity: pool(kept, excluded.map(item => item.study_id))};
  const listed = {run_id, created_at: '2026-12-16T0' + run_id + ':0' + run_id + ':00+00:00', analysis_type: 'rob_v2_exclusion_sensitivity', ...specification, n_studies: refs.length};
  runs.push({...listed, answer: {run_id, specification: {analysis_type: 'rob_v2_exclusion_sensitivity', ...specification, result_refs}, result}});
  return plain(runs.at(-1).answer);
}
function serverFor({team = true, teamFails = false, roleFails = false, me = null, ownerRole = null, refused = false, hold = () => null,
  catalog = null, records = [], legacy = [], onWrite = null, listFails = null} = {}) {
  const calls = [], writes = [];
  const state = {ownerRole, roleFails, records: plain(records), ids: records.length, me};
  const kept = body => ({
    record_id: 'r' + (++state.ids), revision: 1, record_kind: 'independent', reviewer_id: me.username,
    created_by: me.username, updated_by: me.username, assessed_at: '2026-12-16T00:00:00+00:00', created_at: '2026-12-16T00:00:00+00:00',
    updated_at: '2026-12-16T00:00:00+00:00', contract_version: 'reviewflow.rob-record/1', mapping_version: 'reviewflow.rob-mapping/1',
    mapping_id: 'mapping', mapping_status: 'supported', ...plain(body),
    domains: Object.fromEntries(Object.entries(body.domains || {}).map(([key, value]) => [key, {type: 'risk_of_bias', ...plain(value)}])),
    overall: body.overall ? {status: 'recorded', classification: 'manual_framework_judgement', ...plain(body.overall)} : null});
  const api = async (url, opts = {}) => {
    calls.push(url);
    /* The list of the records is read as it is when the request comes, as a server reads it: what is
       saved while the answer is on its way is not in it. */
    const asked = (opts.method || 'GET').toUpperCase() === 'GET' && url.includes(RECORDS) ? state.records.map(row => plain(row)) : null;
    /* Who asks is read as it is when the request comes as well: a test may change the role between two askings. */
    const askedMe = state.me;
    const gate = hold(url, opts);
    if (gate) await gate.promise;
    if (url.endsWith('/team-progress')) {
      if (teamFails) throw Object.assign(new Error('Task collaboration state is unavailable.'), {status: 503});
      return {members: [], team, legacy_registration: null, can_manage: true, owner_user_id: 1, grants: []};
    }
    if (url.endsWith('/collaboration/business-role')) {
      if (state.roleFails) throw Object.assign(new Error('Task collaboration state is unavailable.'), {status: 503});
      return {roles: [{user_id: 1, username: 'owner', participant: true, role: state.ownerRole,
        config: state.ownerRole ? 'ok' : 'unconfigured', conflict: false, grants: []}]};
    }
    if (url.endsWith(CATALOG)) {
      if (refused) throw refusal(403, 'rob_access_denied', 'Task RoB access denied.');
      return {me: askedMe, required_assessors: 2, assessor_count: askedMe?.can_reconcile ? 2 : 0, assessors: [], mappings: [], studies: [], strata: [], ...catalog};
    }
    if (url.endsWith(RECORDS + '/chart')) return chartAnswer({url, body: plain(opts.body), catalog, records: state.records, legacy, writes, onWrite});
    /* The sensitivity route saves every run; the runs route lists them (newest first) and answers one by its number. */
    if (url.endsWith(RECORDS + '/sensitivity')) return sensitivityAnswer({url, body: plain(opts.body), catalog, records: state.records, legacy, writes, onWrite, runs: state.runs || (state.runs = [])});
    if (/\/shared\/runs\?limit=\d+$/.test(url)) return plain({runs: (state.runs || []).slice().reverse().map(({answer, ...listed}) => listed), next_before: null});
    const oneRun = /\/shared\/runs\/([^/?]+)$/.exec(url);
    if (oneRun) {
      const run = (state.runs || []).find(item => String(item.run_id) === decodeURIComponent(oneRun[1]));
      if (!run) throw refusal(404, 'analysis_run_not_found', 'Shared RoB sensitivity run not found.');
      return plain(run.answer);
    }
    if (!url.includes(RECORDS)) throw new Error('unexpected request ' + url);
    const method = (opts.method || 'GET').toUpperCase();
    if (method === 'GET') {
      if (listFails) throw listFails();
      return {records: asked, legacy_pending: plain(legacy)};
    }
    const body = plain(opts.body);
    writes.push({method, url, body});
    const answer = onWrite?.({method, url, body});
    if (answer) throw answer;
    /* A consensus is recorded or revised: the body is exactly an assessment and the ids of its
       sources (2 to 20, each an independent record of another person); the storage keeps a copy of
       each source as it is, numbers the revisions and remembers who reconciled. A revision keeps the
       set and the sources of the consensus, in their order. */
    if (url.includes(RECORDS + '/consensus')) {
      if (Object.keys(body).sort().join() !== 'assessment,source_record_ids') throw refusal(400, 'invalid_consensus_request', 'Consensus needs assessment and source_record_ids.');
      const ids = body.source_record_ids, given = body.assessment;
      if (!Array.isArray(ids) || ids.length < 2 || ids.length > 20) throw refusal(400, 'invalid_consensus_sources', 'Select 2 to 20 source record IDs.');
      const sources = ids.map(id => state.records.find(row => row.record_id === id) || null);
      if (sources.some(row => !row || row.record_kind !== 'independent')) throw refusal(400, 'source_assessment_missing', 'A source assessment is absent from this task.');
      if (new Set(sources.map(row => row.reviewer_id)).size !== sources.length) throw refusal(400, 'consensus_assessors_not_distinct', 'Consensus requires independent assessments by distinct assessors');
      for (const field of ['record_id', 'revision', 'reviewer_id', 'created_by', 'updated_by', 'reconciled_by', 'source_record_ids', 'source_assessments']) {
        if (field in given) throw refusal(400, 'host_fields_forbidden', 'Identity and source provenance fields are assigned by the storage host');
      }
      if (given.record_kind !== 'consensus' || !given.consensus_set_id || !String(given.consensus_rationale || '').trim() || !('overall' in given)) {
        throw refusal(400, 'invalid_field', 'A consensus payload must say so, name its set and carry a note');
      }
      const mapping = (catalog?.mappings || []).find(item => toolKey(item) === toolKey(given));
      if (!mapping || mapping.domains.some(domain => !(domain.key in given.domains))) throw refusal(400, 'consensus_judgement_required', 'Supply an explicit value for every mapped domain');
      const edit = method === 'PATCH' ? /\/shared\/consensus\/([^/?]+)\?expected_revision=(\d+)$/.exec(url) : null;
      if (method !== 'POST' && !edit) throw new Error('unexpected consensus request ' + method + ' ' + url);
      state.clock = (state.clock || 0) + 1;
      const keptConsensus = {record_kind: 'consensus', record_id: edit ? decodeURIComponent(edit[1]) : 'c' + (++state.ids), revision: edit ? Number(edit[2]) + 1 : 1,
        reviewer_id: null, reconciled_by: me.username, consensus_set_id: given.consensus_set_id, consensus_rationale: given.consensus_rationale.trim(),
        study_id: given.study_id, comparison: given.comparison, outcome: given.outcome, timepoint: given.timepoint,
        framework: given.framework, tool_version: given.tool_version, variant: given.variant, mapping_id: mapping.mapping_id, mapping_status: 'supported',
        source: plain(given.source), result_links: plain(given.result_links), domains: plain(given.domains),
        overall: given.overall ? {status: 'recorded', classification: 'manual_framework_judgement', ...plain(given.overall)} : null,
        source_record_ids: ids.slice(), source_assessments: plain(sources), updated_at: new Date(Date.UTC(2026, 11, 16, 1, 0, state.clock)).toISOString()};
      if (!edit) { state.records.push(keptConsensus); return plain(keptConsensus); }
      const current = state.records.find(row => row.record_id === keptConsensus.record_id);
      if (!current || current.record_kind !== 'consensus') throw refusal(404, 'record_not_found', 'RoB record does not exist');
      if (Number(edit[2]) !== current.revision) throw refusal(409, 'revision_conflict', 'Assessment has changed since it was read', {expected_revision: Number(edit[2]), actual_revision: current.revision});
      if (current.consensus_set_id !== keptConsensus.consensus_set_id) throw refusal(400, 'immutable_record_identity', 'Consensus identity cannot change in a revision');
      if (JSON.stringify(current.source_record_ids) !== JSON.stringify(keptConsensus.source_record_ids)) throw refusal(400, 'consensus_source_set_immutable', 'Changing the source assessor set requires a new consensus record');
      Object.assign(current, keptConsensus);
      return plain(current);
    }
    if (method === 'POST') {
      const record = kept(body);
      state.records.push(record);
      return plain(record);
    }
    const [, id, query] = /\/shared\/([^/?]+)\?(.+)$/.exec(url);
    const record = state.records.find(row => row.record_id === id);
    if (!record) throw refusal(404, 'record_not_found', 'RoB record does not exist');
    const expected = Number(new URLSearchParams(query).get('expected_revision'));
    if (expected !== record.revision) throw refusal(409, 'revision_conflict', 'Assessment has changed since it was read',
      {expected_revision: expected, actual_revision: record.revision});
    record.revision += 1;
    for (const [key, value] of Object.entries(body)) {
      record[key] = key === 'domains' ? Object.fromEntries(Object.entries(value).map(([name, item]) => [name, {type: 'risk_of_bias', ...plain(item)}])) : plain(value);
    }
    return plain(record);
  };
  return {api, calls, writes, state};
}

/* ---------- the review on the small page ----------
 * nameIn: how the elements of the page name their tag ("tag" or "localName").
 * runtime: what the page knows when the app was entered: "on" (the server's switch is on), "off",
 * "older" (an older server whose /api/runtime has no item for it: the page is not told).
 * me: what the catalog says about the one who asks; the test may change it on the way (a role that
 * the owner changes while the page is open).
 * storage: what sessionStorage holds (a Map), to bring a draft of an earlier visit or to look at
 * the draft the page kept. answer: what the confirm dialog answers (true unless a test says otherwise). */
function makeEl(make) {
  return (tag, attrs, ...children) => {
    const item = make(tag);
    for (const [name, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined) continue;
      if (name === 'class') item.className = value;
      else if (name === 'text') item.textContent = value;
      else if (name === 'value') { item.setAttribute(name, value); item.value = String(value); }
      else if (name.startsWith('on')) item.addEventListener(name.slice(2), value);
      else item.setAttribute(name, value);
    }
    item.append(...children);
    return item;
  };
}
async function harness({nameIn = 'tag', runtime = 'on', language = 'zh', me = null, ownerRole = null, storage = new Map(), answer = true, globals = {}, ...server} = {}) {
  const make = tag => node(nameIn, tag, () => document);
  const elements = {};
  const document = {
    body: make('body'), listeners: {}, activeElement: null,
    getElementById: id => elements[id] || null,
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { for (const handler of (this.listeners[event.type] || []).slice()) handler(event); return true; },
  };
  const personal = make('div'); personal.id = 'anJumpRob';
  const heading = make('b'); heading.textContent = 'Risk of bias';
  const panel = make('details'); panel.id = 'anRobSensitivityPanel';
  const summary = make('summary'); summary.textContent = 'Sensitivity';
  const firstHint = make('p'); firstHint._text = 'first hint';
  panel.append(summary, firstHint);
  personal.append(heading, make('div'));
  const host = make('div'); host.id = 'anJumpTeamRob';
  const ownHeading = make('b'); ownHeading.textContent = 'Team';
  host.append(ownHeading);
  elements.anJumpRob = personal; elements.anJumpTeamRob = host; elements.anRobSensitivityPanel = panel;
  document.body.append(personal, host);

  const registry = registryPage();
  const rows = dictionary();
  const S = {page: 'analysis', user: {user_id: me?.user_id ?? 1, username: me?.username ?? 'zhang'}, task: {task_id: 't1'}};
  const route = {page: 'analysis', group: 'data', tool: 'studies'};
  const effects = {refreshOffer: 0, navigate: [], applied: [], rendered: [], replaced: [], go: [], confirms: []};
  /* The confirm dialog of the page: what it was asked and what it answered. */
  const answers = options => { effects.confirms.push(plain(options)); return typeof answer === 'function' ? answer(options) : answer; };
  const sandbox = {
    console, document, S,
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail; } },
    location: {hash: '#workspace/analysis/data/studies'},
    history: {replaceState: (state, title, url) => effects.replaced.push(url), pushState: (state, title, url) => effects.replaced.push(url)},
    el: makeEl(make),
    T: translateFrom(rows, language),
    runtimeMode: 'server',
    taskApi: () => '/api/tasks/' + S.task.task_id,
    go: async page => { effects.go.push(page); S.page = page; return true; },
    sessionStorage: {getItem: key => storage.has(key) ? storage.get(key) : null, setItem: (key, value) => storage.set(key, String(value)),
      removeItem: key => storage.delete(key)},
    RFConfirm: async options => answers(options),
    window: null,
  };
  sandbox.window = sandbox;
  /* What a test gives the page of the browser it has not: fetch with the token, Blob, URL for the files it downloads. */
  Object.assign(sandbox, globals);
  sandbox.window.AnalysisRobShared = undefined;
  sandbox.window.RFNavigation = registry.window.RFNavigation;
  sandbox.window.RFAnalysisWorkspace = {
    currentRoute: () => route,
    refreshOffer: () => { effects.refreshOffer += 1; },
    applyRoute: next => { effects.applied.push(plain(next)) },
  };
  sandbox.window.RFWorkspaceShell = {navigate: async next => { effects.navigate.push(plain(next)); }};
  const real = serverFor({me, ownerRole, ...server});
  sandbox.api = real.api;
  vm.createContext(sandbox);
  vm.runInContext(read('analysis_rob_shared.js'), sandbox, {filename: 'analysis_rob_shared.js'});
  const shared = sandbox.window.AnalysisRobShared;
  if (runtime !== 'older') shared.setSwitch(runtime !== 'off');
  effects.refreshOffer = 0;
  await flush();
  const fire = (type, detail) => document.dispatchEvent(new sandbox.CustomEvent(type, {detail}));
  const show = async tool => {
    route.tool = tool;
    fire('reviewflow:analysis-view-changed', {...route});
    await flush();
  };
  /* The control of a field of the form on screen. */
  const control = name => host.querySelector('[data-an-team-field="' + name + '"]');
  /* Type into a field (the word of an input or a textarea) or choose in one (the word of a select or
     a check box), as the one who fills the form would: the control has the focus meanwhile. */
  const fill = async (name, value) => {
    const item = control(name);
    assert.ok(item, 'the form has a field ' + name);
    item.focus();
    if (item.getAttribute('type') === 'checkbox') item.checked = value; else item.value = value;
    item.dispatchEvent({type: item[item.nameIn] === 'select' || item.getAttribute('type') === 'checkbox' ? 'change' : 'input'});
    await flush();
    return item;
  };
  /* Clicked as on a page: the control has the focus first. */
  const click = async item => { assert.ok(item, 'the thing to click is on screen'); item.focus?.(); await item.dispatchEvent({type: 'click'}); await flush(); };
  const invalid = () => host.querySelectorAll('[aria-invalid]').map(item => item.getAttribute('data-an-team-field')).filter(Boolean);
  return {
    sandbox, shared, effects, calls: real.calls, writes: real.writes, served: real.state, document, host, personal, elements, rows, S, route, fire, show, me,
    storage, control, fill, click, invalid,
    drafts: () => [...storage.keys()].filter(key => key.startsWith('rf_team_rob_draft:')),
    ownerRole: role => { real.state.ownerRole = role; },
    byId: id => [personal, host, document.body, panel].map(root => root.querySelector('#' + id)).find(Boolean) || elements[id] || null,
    banner: () => host.querySelector('#anTeamRobBanner'),
    tabs: () => host.querySelector('#anTeamRobTabs'),
    tabKeys: () => host.querySelector('#anTeamRobTabs').children.map(tab => tab.dataset.anTeamTab),
    tabNames: () => host.querySelector('#anTeamRobTabs').children.map(tab => tab.textContent),
    status: () => host.querySelector('#anTeamRobStatus').textContent,
    panel: () => host.querySelector('#anTeamRobPanel'),
    notice: () => personal.querySelector('#anRobTeamNotice'),
    /* The rows of the list of one's own assessments: study, tool, state and the words of its buttons. */
    rows: () => host.querySelector('#anTeamRobMine').querySelector('tbody').querySelectorAll('tr').map(row => {
      const cells = row.querySelectorAll('td');
      return {study: cells[0].textContent, tool: cells[1].textContent, state: cells[2].textContent,
        buttons: cells[3].querySelectorAll('button').map(button => button.textContent), id: cells[3].querySelectorAll('button').map(button => button.id)[0]};
    }),
    formNote: () => host.querySelector('#anTeamRobFormStatus')?.textContent || '',
    mineNote: () => host.querySelector('#anTeamRobMineStatus')?.textContent || '',
  };
}

/* ---------- the registry ---------- */
test('the review is a tool of the analysis page right after the personal tool, for team tasks only', () => {
  const {window: page} = registryPage();
  const tools = page.RFNavigation.tools;
  const at = tools.findIndex(tool => tool.id === TOOL);
  assert.ok(at >= 0, 'the registry knows the tool of the team review');
  assert.equal(tools[at - 1].id, 'risk-of-bias', 'it comes right after the personal tool');
  assert.deepEqual(plain({...tools[at], keywords: undefined}), {id: TOOL, group: 'data', label: '团队共评', view: 'anJumpTeamRob', teamOnly: true});
  assert.equal(tools.filter(tool => tool.teamOnly).length, 1, 'no other tool is marked teamOnly');
  assert.deepEqual(plain(page.RFNavigation.parse('#workspace/analysis/data/' + TOOL)), {page: 'analysis', group: 'data', tool: TOOL});
  assert.equal(page.RFNavigation.href(page.RFNavigation.routeFor(tools[at])), '#workspace/analysis/data/' + TOOL);
});

test('a tool of team tasks only is listed once the task is known to be a team task, and can still be gone to until then', () => {
  const {window: page} = registryPage();
  const registry = page.RFNavigation, tool = registry.tool(TOOL), other = registry.tool('risk-of-bias');
  const states = [
    {shared: undefined, listed: false, reachable: false},
    {shared: {isOn: () => true, teamTask: () => null}, listed: false, reachable: true},
    {shared: {isOn: () => true, teamTask: () => true}, listed: true, reachable: true},
    {shared: {isOn: () => true, teamTask: () => false}, listed: false, reachable: false},
    {shared: {isOn: () => false, teamTask: () => true}, listed: false, reachable: false},
    {shared: {isOn: () => false, teamTask: () => null}, listed: false, reachable: false},
  ];
  for (const state of states) {
    page.AnalysisRobShared = state.shared;
    assert.equal(registry.listed(tool), state.listed, 'listed ' + JSON.stringify(state));
    assert.equal(registry.reachable(tool), state.reachable, 'reachable ' + JSON.stringify(state));
    assert.equal(registry.listed(other), true, 'the personal tool is always listed');
    assert.equal(registry.reachable(other), true, 'the personal tool can always be gone to');
    assert.equal(registry.offered(registry.tools).includes(tool), state.listed, 'offered ' + JSON.stringify(state));
    assert.equal(registry.offered(registry.tools).includes(other), true);
  }
});

/* ---------- the card ---------- */
test('a coder sees the banner of a coder and one tab, and nothing is asked until the card is on screen', async () => {
  const page = await harness({me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  assert.equal(page.shared.teamTask(), true, 'the server said this is a team task');
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'nothing is asked of the review while another tool is on screen');
  await page.show(TOOL);
  assert.deepEqual(page.calls, ['/api/tasks/t1/team-progress', '/api/tasks/t1' + CATALOG, '/api/tasks/t1' + RECORDS],
    'a coder may write assessments, so the list of the coder\'s own is asked for as well');
  assert.equal(page.banner().textContent, '您是编码者，请独立完成评估。编码者之间无法互相查看评估，核对员汇总后方可对照。');
  assert.equal(page.banner().hidden, false);
  assert.deepEqual(page.tabKeys(), ['mine']);
  assert.deepEqual(page.tabNames(), ['我的评估']);
  assert.equal(page.shared.role(), 'coder');
  assert.equal(page.status(), '');
  assert.equal(page.panel().hidden, false);
  assert.equal(page.host.querySelector('#anTeamRobNothing').textContent,
    '当前任务暂无可评估的结果。团队共评仅可关联负责人工作库中已保存的结果。保存结果后，此处将列出可评估的研究。',
    'nothing to assess yet: the catalog has no result');
  assert.equal(page.host.querySelector('#anTeamRobForm').hidden, true, 'no form until one is opened');
});

test('an adjudicator sees the banner of an adjudicator and the tabs of the whole review', async () => {
  const page = await harness({me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '您是核对员，可查看所有人的评估，对照后记录共识。');
  assert.deepEqual(page.tabKeys(), VIEW);
  assert.deepEqual(page.tabNames(), ['进展总览', '并排核对', '共识记录', '图表', '敏感性分析', '导出']);
  assert.equal(page.shared.role(), 'reconciler');
  assert.equal(page.host.querySelector('#anTeamRobOwnerHint').hidden, true, 'the hint of an owner who assesses too is not for the adjudicator');
});

test('the owner sees everything but records no consensus; an owner who is an assessor as well starts on the owner\'s own assessments; an owner who is the adjudicator is told so', async () => {
  const catalog = {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true};
  const plain1 = await harness({ownerRole: null, me: {...catalog}});
  await plain1.show(TOOL);
  assert.equal(plain1.banner().textContent, '您是任务负责人，可查看全部进展、生成图表、开展敏感性分析和导出结果。如需记录共识或填写评估，请先在成员管理中为自己设置相应角色。');
  assert.deepEqual(plain1.tabKeys(), VIEW, 'no tab of the owner\'s own assessments without the role');
  assert.equal(plain1.host.querySelector('#anTeamRobOwnerHint').hidden, true);
  assert.equal(plain1.shared.role(), 'owner');
  assert.deepEqual(plain1.calls, ['/api/tasks/t1/team-progress', '/api/tasks/t1/collaboration/business-role', '/api/tasks/t1' + CATALOG, LIST],
    'the catalog lets the owner read everything whatever the role, so the owner\'s own role is asked for as well, and the list of the records answers every record');
  const assessor = await harness({ownerRole: 'coder', me: {...catalog, can_submit: true}});
  await assessor.show(TOOL);
  assert.equal(assessor.banner().textContent, '您是任务负责人兼评估者，可填写个人评估。如需记录或修改共识，请先在成员管理中为自己设置「核对员」角色。');
  assert.deepEqual(assessor.tabKeys(), ['mine', ...VIEW]);
  assert.equal(assessor.host.querySelector('#anTeamRobOwnerHint').hidden, false, 'why the others\' assessments stay folded is said');
  assert.equal(assessor.host.querySelector('#anTeamRobOwnerHint').textContent, '任务负责人可查看所有人的评估。下方默认仅显示本人的评估。');
  const adjudicator = await harness({ownerRole: 'reconciler', me: {...catalog}});
  await adjudicator.show(TOOL);
  assert.equal(adjudicator.banner().textContent, '您是核对员，可查看所有人的评估，对照后记录共识。');
  assert.deepEqual(adjudicator.tabKeys(), VIEW);
  assert.equal(adjudicator.shared.role(), 'reconciler');
});

test('the owner\'s own role cannot be read (the server answers 503): the task is a team task all the same and the owner has the review with the banner of an owner; a role read before stays; the role is asked for again when a role in the team changes', async () => {
  const catalog = {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true};
  const page = await harness({roleFails: true, me: {...catalog}});
  await page.show(TOOL);
  assert.equal(page.shared.teamTask(), true, 'still a team task');
  assert.deepEqual(page.calls, ['/api/tasks/t1/team-progress', '/api/tasks/t1/collaboration/business-role', '/api/tasks/t1' + CATALOG, LIST],
    'the catalog and the list were asked for all the same');
  assert.equal(page.banner().textContent, '您是任务负责人，可查看全部进展、生成图表、开展敏感性分析和导出结果。如需记录共识或填写评估，请先在成员管理中为自己设置相应角色。');
  assert.deepEqual(page.tabKeys(), VIEW, 'the tabs of an owner who is not the adjudicator');
  assert.equal(page.status(), '', 'the card does not say the role could not be read');
  assert.equal(page.notice().hidden, false, 'the way to the review is on the personal tool, as on a team task');
  /* Asked again (a role in the team changed) and answered this time: the role is the adjudicator's. */
  page.served.roleFails = false; page.served.ownerRole = 'reconciler';
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.equal(page.banner().textContent, '您是核对员，可查看所有人的评估，对照后记录共识。');
  assert.equal(page.shared.role(), 'reconciler');
  /* Asked again and not answered: what the server said of the role for this task stays. */
  page.served.roleFails = true;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.equal(page.shared.role(), 'reconciler', 'the role read before stays');
  assert.equal(page.shared.teamTask(), true, 'and it is a team task still');
});

test('a member with no role is told so and gets no tab', async () => {
  const page = await harness({refused: true});
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '您尚未分配团队角色。请联系任务负责人，在成员管理中为您设置「编码者」或「核对员」角色。');
  assert.equal(page.banner().hidden, false);
  assert.deepEqual(page.tabKeys(), []);
  assert.equal(page.shared.role(), 'none');
  assert.equal(page.status(), '', 'the refusal is said by the banner, not as an error');
  assert.equal(page.panel().hidden, true);
});

test('the banner waits for the server: nothing is asked while it is unknown whether this is a team task, and the late answer of a task left behind is dropped', async () => {
  let release;
  const gate = {promise: new Promise(resolve => { release = resolve; })};
  const page = await harness({hold: url => url.endsWith('/team-progress') ? gate : null,
    me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  assert.equal(page.shared.teamTask(), null, 'not said yet');
  await page.show(TOOL);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the catalog is not asked for yet');
  assert.equal(page.status(), '正在载入团队共评…');
  assert.equal(page.effects.refreshOffer, 0);
  release();
  await flush();
  assert.equal(page.shared.teamTask(), true);
  assert.equal(page.effects.refreshOffer, 1, 'the navigation lists the tools again once it is said');
  assert.equal(page.banner().textContent.startsWith('您是编码者'), true);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 1);
});

test('a task that is not a team task: no tab and nothing is asked of the review; the notice on the personal tool stays away', async () => {
  const page = await harness({team: false, me: {user_id: 1, username: 'owner', is_owner: true, can_submit: true, can_reconcile: true}});
  assert.equal(page.shared.teamTask(), false);
  assert.equal(page.shared.teamEntry(), false);
  assert.equal(page.notice().hidden, true);
  assert.equal(page.elements.anRobSensitivityPanel.querySelector('#anRobTeamSensitivityNote').hidden, true);
  await page.show(TOOL);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the navigation turns this visit away; nothing is asked before');
  assert.equal(page.banner().hidden, true);
  assert.equal(page.shared.role(), null);
});

test('when the team state cannot be read the review is not offered', async () => {
  const page = await harness({teamFails: true});
  assert.equal(page.shared.teamTask(), false);
  assert.equal(page.shared.teamEntry(), false);
  assert.equal(page.notice().hidden, true);
});

test('the address of each request is fixed when its action starts, and the answer of a task left behind is dropped', async () => {
  let release;
  const gate = {promise: new Promise(resolve => { release = resolve; })};
  const page = await harness({hold: url => url.endsWith(CATALOG) ? gate : null,
    me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  await page.show(TOOL);
  assert.equal(page.status(), '正在载入团队共评…');
  page.S.task = {task_id: 't2'};
  page.route.tool = 'studies';
  page.fire('reviewflow:analysis-view-changed', {...page.route});
  page.fire('reviewflow:task-context-changed', 't2');
  await flush();
  release();
  await flush();
  assert.equal(page.banner().hidden, true, 'the answer of the first task does not reach the page');
  assert.equal(page.shared.role(), null);
  assert.deepEqual(page.calls.filter(url => url.endsWith(CATALOG)), ['/api/tasks/t1' + CATALOG], 'it went to the task it was asked for');
  assert.equal(page.shared.teamTask(), true, 'the second task was asked about on its own');
});

/* ---------- the switch of the page ---------- */
test('with the switch off nothing of the review is offered, the notice stays away and nothing is asked of the review', async () => {
  const page = await harness({runtime: 'off', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  assert.equal(page.shared.isOn(), false);
  assert.equal(page.shared.teamTask(), true, 'the task is a team task all the same');
  assert.equal(page.shared.teamEntry(), false);
  assert.equal(page.notice().hidden, true);
  await page.show(TOOL);
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the navigation turns this visit away; nothing is asked before');
  assert.equal(page.banner().hidden, true);
  assert.equal(await page.shared.open(), false, 'the button of the review does nothing');
});

test('an older server whose answer has no item for the switch shows the review', async () => {
  const page = await harness({runtime: 'older', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  assert.equal(page.shared.isOn(), true);
  assert.equal(page.shared.teamEntry(), true);
  assert.equal(page.notice().hidden, false);
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '您是核对员，可查看所有人的评估，对照后记录共识。');
});

test('turning the switch while another tool is on screen asks nothing of the review', async () => {
  const page = await harness({me: {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false}});
  page.shared.setSwitch(false);
  page.shared.setSwitch(true);
  await flush();
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 0, 'the catalog is asked only while the card is on screen');
  assert.equal(page.shared.teamEntry(), true);
});

test('the switch turned off while the review is on screen tells the navigation, which turns the visit away', async () => {
  const page = await harness({me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  assert.equal(page.banner().hidden, false);
  const told = page.effects.refreshOffer;
  page.shared.setSwitch(false);
  assert.equal(page.effects.refreshOffer, told + 1, 'the navigation lists the tools again');
  assert.equal(page.shared.role(), null, 'what was read is dropped');
  assert.equal(page.notice().hidden, true);
  page.shared.setSwitch(true);
  await flush();
  assert.equal(page.effects.refreshOffer, told + 2);
  assert.equal(page.shared.role(), 'reconciler', 'back on, the review is read again');
});

/* ---------- the personal tool in a team task ---------- */
test('in a team task the personal tool says on top that its records are personal and offers the way to the review', async () => {
  const page = await harness({team: true});
  const notice = page.notice();
  assert.equal(notice.hidden, false);
  assert.equal(notice.textContent, '个人记录仅保存在本人的工作库中，其他团队成员不可见，也不用于团队分析。前往团队共评');
  assert.equal(page.personal.children.indexOf(notice), 1, 'right after the heading of the card, above the form');
  const button = notice.querySelector('button');
  assert.equal(button.textContent, '前往团队共评');
  await button.dispatchEvent({type: 'click'});
  await flush();
  assert.deepEqual(page.effects.navigate, [{page: 'analysis', group: 'data', tool: TOOL}]);
  const note = page.elements.anRobSensitivityPanel.querySelector('#anRobTeamSensitivityNote');
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, '当前使用个人旧版判断。如需依据团队共识排除研究，请使用「团队共评」中的敏感性分析。');
  assert.deepEqual(page.elements.anRobSensitivityPanel.children.map(child => child === note ? 'note' : child.localName || child.tag), ['summary', 'note', 'p']);
});

test('the same on elements that name their tag in localName only, as a real page does', async () => {
  const page = await harness({nameIn: 'localName', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  assert.equal('tag' in page.personal, false, 'these elements have no "tag"');
  assert.equal(page.notice().hidden, false);
  assert.equal(page.personal.children.indexOf(page.notice()), 1, 'the notice follows the heading found by its localName');
  await page.show(TOOL);
  assert.equal(page.banner().textContent, '您是核对员，可查看所有人的评估，对照后记录共识。');
  assert.deepEqual(page.tabKeys(), VIEW);
});

test('the tabs: a click chooses the tab, the arrow keys move, and a tab that is no longer there gives way to the first', async () => {
  const page = await harness({ownerRole: 'reconciler', me: {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  const tabs = page.tabs();
  const chosen = () => tabs.children.map(tab => tab.getAttribute('aria-selected'));
  assert.deepEqual(chosen(), ['true', ...VIEW.slice(1).map(() => 'false')]);
  await tabs.children[2].dispatchEvent({type: 'click'});
  assert.deepEqual(chosen(), VIEW.map(key => key === 'consensus' ? 'true' : 'false'));
  assert.equal(page.panel().getAttribute('aria-labelledby'), 'anTeamRobTab-consensus');
  const key = (tab, name) => {
    const event = {type: 'keydown', key: name, preventDefault() { this.prevented = true; }};
    tab.dispatchEvent(event);
    return event;
  };
  assert.equal(key(tabs.children[2], 'ArrowRight').prevented, true, 'the key is taken by the tabs');
  assert.equal(tabs.children[3].focused, true, 'the focus follows the key');
  assert.equal(tabs.children[3].getAttribute('aria-selected'), 'true');
  key(tabs.children[3], 'End');
  assert.equal(tabs.children[VIEW.length - 1].getAttribute('aria-selected'), 'true');
  key(tabs.children[VIEW.length - 1], 'ArrowRight');
  assert.equal(tabs.children[0].getAttribute('aria-selected'), 'true', 'around the end');
  /* The owner is given the role of an assessor while the page is open (the owner changes it in the
     team panel): the tab on screen is still there, the one of the owner's own assessments comes first. */
  await tabs.querySelector('#anTeamRobTab-sensitivity').dispatchEvent({type: 'click'});
  page.ownerRole('coder'); page.me.can_submit = true;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.deepEqual(page.tabKeys(), ['mine', ...VIEW]);
  assert.equal(tabs.querySelector('#anTeamRobTab-sensitivity').getAttribute('aria-selected'), 'true', 'the tab on screen stays');
  assert.equal(page.banner().textContent.startsWith('您是任务负责人'), true, 'the banner follows the role');
  await tabs.querySelector('#anTeamRobTab-mine').dispatchEvent({type: 'click'});
  page.ownerRole(null); page.me.can_submit = false;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.deepEqual(page.tabKeys(), VIEW, 'no role to assess: no tab of the owner\'s own');
  assert.equal(page.host.querySelector('#anTeamRobOwnerHint').hidden, true);
  assert.equal(tabs.querySelector('#anTeamRobTab-overview').getAttribute('aria-selected'), 'true', 'the tab that is no longer there gives way to the first');
  assert.equal(page.banner().textContent.startsWith('您是任务负责人'), true);
});

/* ---------- the language ---------- */
test('on an English interface the card and the notice speak English', async () => {
  const page = await harness({language: 'en', me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}});
  await page.show(TOOL);
  assert.equal(page.banner().textContent, 'You are the adjudicator: you can see everyone\'s assessments, compare them side by side and record a consensus.');
  assert.deepEqual(page.tabNames(), ['Progress', 'Compare side by side', 'Consensus records', 'Charts', 'Sensitivity analysis', 'Export']);
  assert.equal(page.host.querySelector('#anTeamRobLede').textContent.startsWith('The team assesses risk of bias together'), true);
  assert.equal(page.notice().textContent, 'Personal records: they live only in your own workspace, other members cannot see them, and team analyses do not use them.Open team consensus review');
});

/* ---------- the dictionary ---------- */
test('every sentence of the review is in the dictionary with ten languages, and is registered under its key only', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  assert.ok(rows.size >= 70, 'the sentences of the plan are all there: ' + rows.size);
  for (const [key, row] of rows) {
    assert.match(key, /^robTeam\.[a-z_]+$/, key);
    assert.equal(row.length, 10, key + ': ten languages');
    assert.ok(row.every(part => typeof part === 'string' && part.trim()), key + ': no empty language');
    assert.equal(row.aliasOnly, true, key + ': registered under its key only');
    assert.deepEqual(plain(row.aliases), [key]);
  }
  const pinned = {
    'robTeam.coder_banner': ['您是编码者，请独立完成评估。编码者之间无法互相查看评估，核对员汇总后方可对照。',
      'You are a coder: complete your own assessments first. You cannot see anyone else\'s, and they cannot see yours; the adjudicator compares them afterwards.'],
    'robTeam.reconciler_banner': ['您是核对员，可查看所有人的评估，对照后记录共识。',
      'You are the adjudicator: you can see everyone\'s assessments, compare them side by side and record a consensus.'],
    'robTeam.owner_banner': ['您是任务负责人，可查看全部进展、生成图表、开展敏感性分析和导出结果。如需记录共识或填写评估，请先在成员管理中为自己设置相应角色。',
      'You are the task owner: you can view all progress, chart, run sensitivity analyses and export. To record a consensus or write an assessment, give yourself the matching role in member management first.'],
    'robTeam.no_role': ['您尚未分配团队角色。请联系任务负责人，在成员管理中为您设置「编码者」或「核对员」角色。',
      'You have no role in this team yet. Ask the task owner to choose Coder or Adjudicator for you in member management.'],
    'robTeam.personal_notice': ['个人记录仅保存在本人的工作库中，其他团队成员不可见，也不用于团队分析。',
      'Personal records: they live only in your own workspace, other members cannot see them, and team analyses do not use them.'],
    'robTeam.go_team': ['前往团队共评', 'Open team consensus review'],
    'robTeam.result_current': ['结果 {0}（当前版本：第 {1} 版）', 'Result {0} (current version: revision {1})'],
    'robTeam.no_results': ['当前任务暂无可评估的结果。团队共评仅可关联负责人工作库中已保存的结果。保存结果后，此处将列出可评估的研究。',
      'No result can be assessed in this task yet: the team review can only link results saved in the task owner\'s workspace. Once results are saved, the studies to assess are listed here.'],
    'robTeam.discard_draft_ask': ['是否放弃未保存的内容？已保存的评估不受影响。', 'Give up what was typed and not saved? Saved assessments are not affected.'],
  };
  for (const [key, [zh, en]] of Object.entries(pinned)) assert.deepEqual(plain(rows.get(key).slice(0, 2)), [zh, en], key);
});

/* ---------- the translations of the review ----------
 * The eight other languages and the Arabic table carry translations of their own. Where a language
 * spells a sentence exactly as the English does, that sentence is named here with its reason;
 * nowhere else may a language repeat the English cell. The names of the tools and of the formats
 * (RoB 2, robvis, CSV …) and the placeholders are kept by every language as they are. */
const OTHER_LANGUAGES = LANGUAGES.slice(2);
const KEPT_NAMES = /RoB 2|ROBINS-I|QUADAS-2|robvis|CSV|JSON|GRADE|SoF/g;
const placeholders = text => (text.match(/\{[^}]*\}/g) || []).sort();
const keptNames = text => (text.match(KEPT_NAMES) || []).sort();
const SAME_AS_ENGLISH = {
  'fr robTeam.view_consensus': 'the French word for a consensus is spelled as the English one',
  'de robTeam.tab_export': 'the German word for an export is spelled as the English one',
  'de robTeam.status_col': 'the German word for a status is spelled as the English one',
  'pt robTeam.ci_normal': 'the Portuguese for a normal interval is spelled as the English one'
};
/* The names of the four file formats are the same in every language, the Arabic table included. */
const FORMAT_ROWS = ['fmt_csv', 'fmt_docx', 'fmt_pptx', 'fmt_tex'];
for (const language of OTHER_LANGUAGES) for (const name of FORMAT_ROWS)
  SAME_AS_ENGLISH[language + ' robTeam.' + name] = 'the name of a file format is the same in every language';
/* Latin words the Serbian keeps on purpose, sentence by sentence: the column and the word robvis
 * reads (the robvis sentences speak of them as robvis spells them) and the names of the formats. */
const SR_KEPT_WORDS = {
  'robTeam.robvis_no_overall': ['Overall'], 'robTeam.robvis_wording': ['Unclear'],
  'robTeam.fmt_docx': ['Word'], 'robTeam.fmt_pptx': ['PowerPoint'], 'robTeam.fmt_tex': ['LaTeX']
};
/* One row of the public dictionary (interface_locale.js), found by its Chinese and English cells. */
function publicRow(chinese, english) {
  const text = read('interface_locale.js');
  const start = text.indexOf('"' + chinese + '", "' + english + '"');
  assert.ok(start >= 0, 'the public dictionary has the row ' + chinese);
  const cells = text.slice(text.lastIndexOf('[', start), text.indexOf(']', start));
  return [...cells.matchAll(/"([^"]*)"/g)].map(match => match[1]);
}
/* The lines of the Arabic table that belong to the review: the key of a sentence and its Arabic. */
function arabicOfReview() {
  const text = read('arabic_locale.js');
  const lines = new Map();
  for (const match of text.matchAll(/^    '(robTeam\.[a-z_]+)': '([^'\n]+)',?$/gm)) lines.set(match[1], match[2]);
  return {text, lines};
}

test('the eight other languages of every sentence say something of their own: only a sentence named here, with its reason, may read as the English', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  const readingAsEnglish = [];
  for (const [key, row] of rows) OTHER_LANGUAGES.forEach((language, at) => {
    const cell = row[at + 2];
    if (cell === row[1]) readingAsEnglish.push(language + ' ' + key);
    else assert.equal(SAME_AS_ENGLISH[language + ' ' + key], undefined, language + ' ' + key + ' is translated: take it off the list');
  });
  assert.deepEqual(readingAsEnglish.sort(), Object.keys(SAME_AS_ENGLISH).sort(), 'the sentences that read as the English, and no others');
  for (const reason of Object.values(SAME_AS_ENGLISH)) assert.ok(reason.length >= 20, 'every exception says why');
});

test('two sentences of the review never read the same in a language', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  for (const [at, language] of LANGUAGES.entries()) {
    const reading = new Map();
    for (const [key, row] of rows) {
      assert.equal(reading.has(row[at]), false, language + ': ' + key + ' and ' + reading.get(row[at]) + ' read the same');
      reading.set(row[at], key);
    }
  }
});

test('the placeholders of a sentence are the same in every language, and the names of the tools and the formats stay as they are', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  for (const [key, row] of rows) for (const language of LANGUAGES.slice(1)) {
    const cell = row[LANGUAGES.indexOf(language)];
    assert.deepEqual(placeholders(cell), placeholders(row[0]), key + ' ' + language + ': the placeholders of the Chinese');
    for (const name of cell.match(/\{[^}]*\}/g) || []) assert.match(name, /^\{\d+\}$/, key + ' ' + language + ': a placeholder is ' + '{0}');
    assert.deepEqual(keptNames(cell), keptNames(row[1]), key + ' ' + language + ': the names of the tools and the formats of the English');
  }
});

test('the names of the judgements are the words the public dictionary already uses for them, language by language', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  const words = {
    low: ['低', 'Low'], some_concerns: ['存在一定疑虑', 'some concerns'], high: ['高', 'High'],
    moderate: ['中等', 'moderate'], serious: ['严重', 'serious'], critical: ['极严重', 'critical'],
    no_information: ['无信息', 'no information'], unclear: ['不明确', 'Unclear']
  };
  for (const [name, [chinese, english]] of Object.entries(words)) {
    const cells = publicRow(chinese, english);
    assert.equal(cells.length, 10, 'the public row ' + chinese + ' has its ten languages');
    assert.deepEqual(plain(rows.get('robTeam.judgement_' + name).slice(2)), cells.slice(2), 'robTeam.judgement_' + name);
  }
});

test('Serbian is written in Cyrillic letters: besides the placeholders and the names kept by every language no Latin letter is left', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  const latin = [];
  for (const [key, row] of rows) {
    let rest = row[LANGUAGES.indexOf('sr')].replace(/\{[^}]*\}/g, '').replace(KEPT_NAMES, '');
    for (const word of SR_KEPT_WORDS[key] || []) rest = rest.replaceAll(word, '');
    if (/[A-Za-z]/.test(rest)) latin.push(key + ': ' + rest);
  }
  assert.deepEqual(latin, []);
});

test('every sentence of the review has its line in the Arabic table, in Arabic, with the placeholders of the Chinese, ahead of the line that closes the table', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  const {text, lines} = arabicOfReview();
  assert.deepEqual([...lines.keys()].sort(), [...rows.keys()].sort(), 'a line of Arabic for every sentence of the review, and for nothing else');
  const closing = text.lastIndexOf("window.RFLang.set?.('ar')");
  assert.ok(closing >= 0, 'the line that closes the Arabic table is there');
  for (const [key, cell] of lines) {
    assert.deepEqual(placeholders(cell), placeholders(rows.get(key)[0]), key + ': the placeholders of the Chinese');
    /* A line that is only the name of a file format holds no Arabic letter. */
    if (!FORMAT_ROWS.some(name => key === 'robTeam.' + name)) assert.match(cell, /[\u0600-\u06FF]/, key + ': written in Arabic');
    assert.doesNotMatch(cell, /[\u4E00-\u9FFF]/, key + ': no Chinese');
    assert.ok(text.lastIndexOf("'" + key + "':") < closing, key + ': ahead of the closing line');
  }
});

test('every line of the dictionary of the review has its key and its ten languages, no more and no fewer', () => {
  const lines = between('const rows=`', '`.split(\'\\n\')', read('analysis_rob_shared_locale.js')).split('\n').filter(line => line.trim());
  assert.ok(lines.length >= 120, 'the sentences of the review: ' + lines.length);
  for (const line of lines) assert.equal(line.split('|').length, 11, line.slice(0, 40) + ': the key and ten languages');
});

/* ---------- the wording of the review, as the independent review settled it ---------- */
/* Serbian has two words for an assessment. The review settled on процена, the word the navigation
 * dictionary uses in the name of the tool; the family of оцена (the noun and its verb) is out.
 * оцењено (assessed, not assessed) is another word and stays. (The look-behind is written with
 * \p{L} because \b knows ASCII letters only.) */
const OTHER_WORD_FOR_ASSESSMENT = /(?<![\p{L}])[Оо]цен/u;
test('Serbian says процена for an assessment in every sentence, the word the navigation uses in the name of the tool, never оцена', () => {
  const rows = dictionary(['analysis_rob_shared_locale.js']);
  const at = LANGUAGES.indexOf('sr');
  const otherWord = [];
  let sentences = 0;
  for (const [key, row] of rows) {
    if (OTHER_WORD_FOR_ASSESSMENT.test(row[at])) otherWord.push(key);
    if (/[Пп]роцен/.test(row[at])) sentences += 1;
  }
  assert.deepEqual(otherWord, [], 'the family of оцена is not used any more');
  assert.ok(sentences >= 30, 'процена is the word of the review in many sentences: ' + sentences);
  assert.match(read('navigation_locale.js'), /Заједничка процена у тиму/, 'the navigation dictionary names the tool with the same word');
  assert.match(rows.get('robTeam.go_team')[at], /заједничку процену у тиму/, 'the sentence that opens the tool names it as the navigation does');
  assert.match(rows.get('robTeam.not_assessed')[at], /оцењено/, 'not assessed keeps its own word');
});

/* The sentence that says the consensus does not reach the tables of GRADE and SoF names the column
 * as the table of the SoF does (assessment_tables_locale.js); it is the column of the limitations
 * of the studies, not a column of the risk of bias. Four languages said "automatically" where the
 * English does not; they do not any more. */
const SOF_COLUMN = {
  fr: 'limites des études', ru: 'ограничения исследований', es: 'limitaciones de los estudios',
  pt: 'limitações dos estudos', de: 'Studienlimitationen', sr: 'ограничења студија'
};
const AUTOMATICALLY = {fr: 'automatiqu', de: 'automatisch', sr: 'аутоматск'};
test('the sentence about the column of the tables of GRADE and SoF names the column as the SoF table does, and does not say "automatically" where the English does not', () => {
  const row = dictionary(['analysis_rob_shared_locale.js']).get('robTeam.sof_note');
  const table = read('assessment_tables_locale.js').split('\n').find(line => line.startsWith('sof.judgment.component_rob|')).split('|');
  assert.equal(table.length, 11, 'the public row of the column of the SoF');
  const {text, lines} = arabicOfReview();
  assert.match(text, /'GRADE 研究局限性输入': '[^']*محدوديات الدراسة/, 'the Arabic table names the column of GRADE with this word');
  for (const [language, name] of Object.entries(SOF_COLUMN)) {
    const at = LANGUAGES.indexOf(language);
    assert.ok(table[at + 1].toLowerCase().includes(name.toLowerCase()), language + ': the SoF table calls the column ' + name + ': ' + table[at + 1]);
    assert.ok(row[at].toLowerCase().includes(name.toLowerCase()), language + ': the sentence names the column ' + name + ': ' + row[at]);
  }
  assert.ok(lines.get('robTeam.sof_note').includes('محدوديات الدراسة'), 'Arabic: the sentence names the column');
  for (const [language, word] of Object.entries(AUTOMATICALLY)) {
    assert.equal(row[LANGUAGES.indexOf(language)].includes(word), false, language + ': no ' + word);
  }
  assert.equal(lines.get('robTeam.sof_note').includes('تلقائي'), false, 'Arabic: no تلقائي');
});

/* The buttons of the review in Arabic start with a verb in the imperative, as the other buttons of
 * the card do; two lines of Arabic never read the same. */
const ARABIC_BUTTONS = {
  use_as_base: 'ابدأ', use_this: 'استخدم', chart_by_record: 'أنشئ', record_consensus: 'سجّل', revise_consensus: 'عدّل'
};
test('five buttons of the review in Arabic start with a verb in the imperative, and no two lines of Arabic read the same', () => {
  const {lines} = arabicOfReview();
  for (const [key, verb] of Object.entries(ARABIC_BUTTONS)) {
    const line = lines.get('robTeam.' + key);
    assert.ok(line, 'robTeam.' + key + ' has its line of Arabic');
    assert.equal(line.split(' ')[0], verb, 'robTeam.' + key + ' starts with the imperative ' + verb);
  }
  const seen = new Map();
  for (const [key, line] of lines) {
    assert.equal(seen.has(line), false, key + ' and ' + seen.get(line) + ' read the same in Arabic');
    seen.set(line, key);
  }
});

/* The hint over the button of the chart says "choose" once: what to choose, then the button to press. */
test('the Japanese hint of the chart says 選び once and ends with the button to press', () => {
  const cell = dictionary(['analysis_rob_shared_locale.js']).get('robTeam.chart_hint')[LANGUAGES.indexOf('ja')];
  assert.equal((cell.match(/選[びん]/g) || []).length, 1, cell);
  assert.match(cell, /「グラフを描画」を押してください。$/, cell);
});

/* The label over the unit of a row asks what a row represents. "Unit of a row" read as a question
 * in no language; each language now speaks of a row and asks what it is. */
const SPEAKS_OF_A_ROW = {
  fr: /\bligne\b/, ru: /строк/, es: /\bfila\b/, ja: /行/, pt: /\blinha\b/, de: /\bZeile\b/, sr: /\sред(\s|$)/, ko: /행/, ar: /صف/
};
const WORD_FOR_UNIT = {
  fr: /Unité/, ru: /Единица/, es: /Unidad/, ja: /単位/, pt: /Unidade/, de: /Einheit/, sr: /Јединица/, ko: /단위/, ar: /وحدة/
};
test('the label of the unit of a row asks what a row represents in every language', () => {
  const row = dictionary(['analysis_rob_shared_locale.js']).get('robTeam.chart_unit');
  assert.equal(row[LANGUAGES.indexOf('en')], 'What a row represents');
  assert.equal(row[0], '图表行设置', 'the Chinese is the sentence it always was');
  const arabic = arabicOfReview().lines.get('robTeam.chart_unit');
  const cells = [...OTHER_LANGUAGES.map((language, at) => [language, row[at + 2]]), ['ar', arabic]];
  for (const [language, cell] of cells) {
    assert.match(cell, SPEAKS_OF_A_ROW[language], language + ': the label speaks of a row: ' + cell);
    assert.doesNotMatch(cell, WORD_FOR_UNIT[language], language + ': the label is not the unit of a row: ' + cell);
  }
});

/* ---------- the analysis page: where the address of the review leads ---------- */
function navigationPage() {
  const registry = registryPage();
  const nav = read('analysis_navigation.js');
  const effects = {rendered: [], catalog: 0, listed: 0, announced: 0, replaced: []};
  const state = {tool: null};
  const context = {
    registry: registry.window.RFNavigation, state,
    history: {replaceState: (owner, title, url) => effects.replaced.push(url)},
    location: {hash: '#workspace/analysis/data/' + TOOL},
    renderTool: (tool, options) => { effects.rendered.push([tool.id, plain(options)]); state.tool = tool; },
    openCatalog: () => { effects.catalog += 1; },
    refreshNavigation: () => { effects.listed += 1; },
    announceRoute: () => { effects.announced += 1; },
    console,
  };
  vm.createContext(context);
  vm.runInContext(between('  function applyRoute(route,options={}){', '  // Compatibility for existing internal callers', nav)
    + '\n' + between('  function activate(view,restoreScroll=false){', '  function viewFor(id){', nav), context, {filename: 'navigation-routes.js'});
  return {registry: registry.window, context, effects, state};
}
const teamRoute = registry => registry.routeFor(registry.tool(TOOL));

test('the address of the review on a task that is not a team task leads to the personal tool, and the address follows', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => false};
  page.context.applyRoute({...teamRoute(registry), anchor: 'anTeamRobTabs'}, {restoreScroll: true});
  assert.deepEqual(page.effects.rendered, [['risk-of-bias', {restoreScroll: true}]], 'the anchor into the review is not carried over');
  assert.deepEqual(page.effects.replaced, ['#workspace/analysis/data/risk-of-bias']);
  assert.equal(page.effects.catalog, 0);
});

test('with the switch off the address of the review leads to the personal tool as well', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => false, teamTask: () => true};
  page.context.applyRoute(teamRoute(registry));
  assert.deepEqual(page.effects.rendered, [['risk-of-bias', {}]]);
  assert.deepEqual(page.effects.replaced, ['#workspace/analysis/data/risk-of-bias']);
});

test('while it is not known yet whether this is a team task the review is shown as asked, and the address stays', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => null};
  page.context.applyRoute(teamRoute(registry), {focus: true});
  assert.deepEqual(page.effects.rendered, [[TOOL, {focus: true}]]);
  assert.deepEqual(page.effects.replaced, []);
});

test('on a team task the review is shown, and the other tools are gone to as before', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => true};
  page.context.applyRoute(teamRoute(registry));
  assert.deepEqual(page.effects.rendered.map(([id]) => id), [TOOL]);
  page.context.applyRoute(registry.routeFor(registry.tool('studies')), {restoreScroll: true});
  assert.deepEqual(page.effects.rendered[1], ['studies', {restoreScroll: true}]);
  page.context.applyRoute({page: 'analysis', group: 'data'});
  assert.equal(page.effects.catalog, 1);
  page.context.activate('anJumpTeamRob', true);
  assert.deepEqual(page.effects.rendered[2], [TOOL, {restoreScroll: true}], 'the old way of opening a view goes the same way');
  assert.deepEqual(page.effects.replaced, []);
});

test('when the answer comes that this is not a team task while the review is on screen, the visit is turned away', () => {
  const page = navigationPage();
  const registry = page.registry.RFNavigation;
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => null};
  page.context.applyRoute(teamRoute(registry));
  assert.deepEqual(page.effects.rendered.map(([id]) => id), [TOOL]);
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => false};
  page.context.refreshOffer();
  assert.equal(page.effects.listed, 1, 'the tools are listed again');
  assert.equal(page.effects.announced, 1);
  assert.deepEqual(page.effects.rendered.map(([id]) => id), [TOOL, 'risk-of-bias'], 'and the review gives way');
  assert.deepEqual(page.effects.replaced, ['#workspace/analysis/data/risk-of-bias']);
  page.context.refreshOffer();
  assert.equal(page.effects.rendered.length, 2, 'a tool that may stay is not drawn again');
});

/* ---------- the analysis page: the lists of tools ---------- */
function listsPage() {
  const registry = registryPage();
  const nav = read('analysis_navigation.js');
  const make = tag => node('tag', tag);
  const fake = (extra = {}) => Object.assign(make('div'), extra);
  const T = (text, ...args) => args.length ? text.replace(/\{(\d+)\}/g, (_, index) => args[index]) : text;
  const links = registry.window.RFNavigation.tools.map(tool => fake({dataset: {anTool: tool.id}, setAttribute() {}, removeAttribute() {}}));
  const panels = registry.window.RFNavigation.groups.map(group => {
    const holder = fake();
    return fake({dataset: {anGroupPanel: group.id}, closest: () => holder, holder});
  });
  const buttons = registry.window.RFNavigation.groups.map(group => fake({dataset: {anGroup: group.id}}));
  const sections = registry.window.RFNavigation.groups.map(group => ({
    dataset: {category: group.id}, hidden: false,
    heading: fake(), note: fake(),
    items: registry.window.RFNavigation.methods(group.id).map(tool => ({hidden: false, dataset: {catalogTool: tool.id}, span: fake(), querySelector: () => ({})})),
    querySelector: function (selector) { return selector === '[data-catalog-group]' ? this.heading : this.note; },
    querySelectorAll: function () { return this.items; },
  }));
  const context = {
    registry: registry.window.RFNavigation, T, h: makeEl(make), console,
    state: {catalog: true, catalogGroup: null, catalogReturn: null, tool: null},
    nav: fake(), search: fake(), catalogSearch: fake(), clearSearch: fake(), noMatch: fake(), navTitle: fake(), allButton: fake(),
    catalogTitle: fake(), catalogDescription: fake(), catalogCount: fake(), catalogEmpty: fake(), beginnerPath: fake(), returnButton: fake(),
    links, groupPanels: panels, groupButtons: buttons, catalogSections: sections,
  };
  vm.createContext(context);
  vm.runInContext(between('  function matches(tool,term){', "  nav.addEventListener('click'", nav), context, {filename: 'navigation-lists.js'});
  return {registry: registry.window, context, links, panels, buttons, sections};
}

test('on a task that is not a team task the review is in no list of the analysis page and is not counted', () => {
  const page = listsPage();
  const registry = page.registry.RFNavigation;
  const index = registry.tools.findIndex(tool => tool.id === TOOL);
  const data = page.sections.findIndex(section => section.dataset.category === 'data');
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => false};
  page.context.refreshNavigation();
  assert.equal(page.links[index].hidden, true, 'the link of the side list');
  assert.equal(page.links.filter(link => link.hidden).length, 1, 'and no other link');
  assert.equal(page.sections[data].items.filter(item => item.hidden).length, 1, 'the entry of the catalog');
  assert.equal(page.context.catalogCount.textContent, '共 ' + (registry.tools.length - 1) + ' 个方法入口');
  assert.equal(page.context.allButton.children[1].textContent, String(registry.tools.length - 1), 'the count of every tool');
  assert.equal(page.buttons[data].children[1].textContent, String(registry.methods('data').length - 1), 'the count of the section "data"');
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => null};
  page.context.refreshNavigation();
  assert.equal(page.links[index].hidden, true, 'not listed while it is not known yet');
});

test('on a team task the review is in both lists and is counted', () => {
  const page = listsPage();
  const registry = page.registry.RFNavigation;
  const index = registry.tools.findIndex(tool => tool.id === TOOL);
  const data = page.sections.findIndex(section => section.dataset.category === 'data');
  page.registry.AnalysisRobShared = {isOn: () => true, teamTask: () => true};
  page.context.refreshNavigation();
  assert.equal(page.links[index].hidden, false);
  assert.equal(page.links[index].textContent, '团队共评');
  assert.equal(page.links.filter(link => link.hidden).length, 0);
  assert.equal(page.context.catalogCount.textContent, '共 ' + registry.tools.length + ' 个方法入口');
  assert.equal(page.context.allButton.children[1].textContent, String(registry.tools.length));
  assert.equal(page.buttons[data].children[1].textContent, String(registry.methods('data').length));
});

/* ---------- what is read from the files as they are ---------- */
test('the page has the card of the review after the personal tool, loads its dictionary and its script, and reads the switch once', () => {
  const html = read('index.html');
  const card = /<div class="card" id="anJumpRob">[\s\S]*?\n  <\/div>\n  <div class="card" id="anJumpTeamRob"><b>团队共评<\/b><\/div>\n/.exec(html);
  assert.ok(card, 'an empty card of the review right after the card of the personal tool');
  assert.match(html, /src="\.\/analysis_rob_editor\.js\?v=[^"]+"><\/script>\n<script type="application\/x-reviewflow-workspace" data-rf-app src="\.\/analysis_rob_shared_locale\.js\?v=([^"]+)"><\/script>\n<script type="application\/x-reviewflow-workspace" data-rf-app src="\.\/analysis_rob_shared\.js\?v=([^"]+)"><\/script>/);
  const enter = between('async function enterApp() {', "\n  $('#rf-restart-button')", html);
  assert.match(enter, /globalThis\.AnalysisRobShared\?\.setSwitch\(runtime\.team_rob_page !== false\);/,
    'the page is told the switch once it enters the app');
  const unreadable = /\} catch \(_\) \{ runtimeMode = 'desktop';[^\n]*\}\n/.exec(html);
  assert.ok(unreadable, 'the page has its way for an answer that cannot be read');
  assert.doesNotMatch(unreadable[0], /AnalysisRobShared/, 'when the answer cannot be read the page is not told: the review is shown');
  assert.match(html, /if\(index===8\)window\.RFWorkspaceShell\?\.navigate\?\.\(\{page:'analysis',group:'data',tool:window\.AnalysisRobShared\?\.teamEntry\?\.\(\)===true\?'team-rob':'risk-of-bias'\}\)/,
    'the step of the home page leads to the review in a team task');
});

test('the name of the review is translated in the ten languages of the navigation, and into Arabic', () => {
  const rows = read('navigation_locale.js').split('\n').filter(line => line.includes("'团队共评'"));
  assert.equal(rows.length, 1);
  assert.match(rows[0], /^\s*\['团队共评','Team consensus review','[^']+','[^']+','[^']+','[^']+','[^']+','[^']+','[^']+','[^']+'\],$/);
  assert.match(read('arabic_locale.js'), /'团队共评': '[^']+'/);
});

test('the menu of the breadcrumb offers the review only when it is listed, and the appraisal workspace has the button next to the way to the personal tool', () => {
  const shell = read('workspace_shell.js');
  assert.match(shell, /menuLabel:'切换分析方法',items:registry\.offered\(registry\.methods\(tool\.group\)\)\.map\(/);
  const appraisal = read('appraisal_workspace.js');
  assert.match(appraisal, /const entry = window\.AnalysisRobShared\?\.teamEntry\?\.\(\) === true\s*\n\s*\? \[button\('robTeam\.go_team', \(\) => window\.AnalysisRobShared\.open\(\)\)\] : \[\];/);
  assert.match(appraisal, /button\('polish\.open_legacy_rob',[^\n]*\n\s*\.\.\.entry,\n\s*recommendationCards\(\), linkedTools\(\)\);/,
    'the button comes right after the way to the personal tool, and nothing (not a null) when there is none');
  const listeners = new Map(), renders = [];
  let offered = true;
  const context = {
    window: {AnalysisRobShared: {teamEntry: () => offered}},
    document: {addEventListener: (event, handler) => listeners.set(event, handler)},
    render: () => { renders.push(offered); context.teamEntryShown = offered; },
    teamEntryShown: true
  };
  vm.runInNewContext(between("  document.addEventListener('reviewflow:team-rob-offer-changed'",
    "  document.addEventListener('reviewflow:language-changed'", appraisal), context);
  const update = listeners.get('reviewflow:team-rob-offer-changed');
  update();
  assert.deepEqual(renders, [], 'a role update with the same entry must leave the input node in place');
  offered = false; update(); update();
  offered = true; update();
  assert.deepEqual(renders, [false, true], 'remove and then restore the entry exactly once each');
  assert.match(appraisal, /teamEntryShown = entry\.length > 0;/);
});

/* ---------- the tab of one's own assessments ----------
 * The list of one's own assessments, the form that records or revises one, the draft of a form that
 * was not saved, the mark of an assessment linked to an older version of its result with the way to
 * update it, one assessment per person per result scope and tool, and the fields marked red. The
 * functions the page works with are cut out of the page script and run as they are. */

/* A catalog as the catalog route answers it (custom_backend.rob_shared_api.shared_catalog): the
   mappings in the order coscreen.risk_of_bias_contract.mapping_catalog gives them, the studies with
   their live reports, and the strata with every saved version of every result, the current one
   marked (result 25 was saved again). */
const ASSIGN = 'individually_randomized_parallel_group_assignment_effect';
const START = 'individually_randomized_parallel_group_starting_and_adhering_effect';
const ROB2_KEYS = ['randomization process', 'deviations from intended interventions', 'missing outcome data', 'measurement of outcome', 'selection of reported result'];
const QUADAS_KEYS = ['patient selection', 'index test', 'reference standard', 'flow and timing',
  'applicability: patient selection', 'applicability: index test', 'applicability: reference standard'];
const ROB2 = ['low', 'some concerns', 'high'];
const mapping = (framework, tool_version, variant, keys, judgements, overall_supported) => ({framework, tool_version, variant,
  mapping_id: framework + ':' + variant,
  domains: keys.map((key, index) => ({key, label: key, type: key.startsWith('applicability') ? 'applicability' : 'risk_of_bias', column: 'D' + (index + 1), judgements})),
  judgements: {domain: judgements, overall: overall_supported ? judgements : []}, overall_supported});
const MAPPINGS = [mapping('QUADAS-2', '2011', 'standard', QUADAS_KEYS, ['low', 'high', 'unclear'], false),
  mapping('ROBINS-I', '2016', 'not_applicable', ['confounding', 'selection of participants'], ['low', 'moderate', 'serious', 'critical', 'no information'], true),
  mapping('RoB 2', '2019-08-22', ASSIGN, ROB2_KEYS, ROB2, true),
  mapping('RoB 2', '2019-08-22', START, ROB2_KEYS, ROB2, true)];
const toolKey = item => JSON.stringify([item.framework, item.tool_version, item.variant]);
const scopeKeyOf = scope => JSON.stringify([scope.comparison, scope.outcome, scope.timepoint]);
const version = (result_id, study_id, effect_version_id, measure, is_current) => ({result_id, study_id, effect_version_id, revision: effect_version_id, measure, selected: true, is_current});
const SCOPE = {comparison: 'A vs B', outcome: 'Death', timepoint: '12 months', results: [
  version(17, 'Chen 2021', 2, 'MD', true), version(18, 'Chen 2021', 1, 'SMD', true),
  version(25, 'Wang 2019', 1, 'MD', false), version(25, 'Wang 2019', 2, 'MD', true),
  version(31, 'Li 2020', 1, 'RR', true)]};
const OTHER_SCOPE = {comparison: 'A vs B', outcome: 'Pain', timepoint: '6 months', results: [version(40, 'Zhao 2018', 1, 'MD', true)]};
const STUDIES = [
  {study_id: 'Chen 2021', label: 'Chen 2021', reports: [{report_id: 'PMC1', title: 'Chen report'}, {report_id: 'PMC2', title: 'Chen second report'}]},
  {study_id: 'Wang 2019', label: 'Wang 2019', reports: [{report_id: 'PMC3', title: 'Wang report'}]},
  {study_id: 'Li 2020', label: 'Li 2020', reports: [{report_id: 'PMC4', title: ''}]},
  {study_id: 'Zhao 2018', label: 'Zhao 2018', reports: [{report_id: 'PMC5', title: 'Zhao report'}]}];
const DATA = {mappings: MAPPINGS, studies: STUDIES, strata: [SCOPE, OTHER_SCOPE]};
const CODER = {user_id: 7, username: 'zhang', is_owner: false, can_submit: true, can_reconcile: false};
/* A record as the storage keeps it (coscreen.risk_of_bias_contract.create_assessment): zhang's
   assessment of Chen 2021 in the first result scope, revision 2. */
const record = (over = {}) => ({record_id: 'r1', revision: 2, record_kind: 'independent', reviewer_id: 'zhang',
  study_id: 'Chen 2021', comparison: 'A vs B', outcome: 'Death', timepoint: '12 months',
  framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN, result_links: [{result_id: 17, effect_version_id: '2'}],
  source: {report_id: 'PMC1', locator: 'p. 5'},
  domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {type: 'risk_of_bias', status: 'recorded', judgement: 'low', rationale: 'because'}])),
  overall: {status: 'recorded', judgement: 'low', rationale: 'fine', classification: 'manual_framework_judgement'}, ...over});
const LIST = '/api/tasks/t1' + RECORDS;
const DRAFT_KEY = 'rf_team_rob_draft:t1|7|zhang';

/* The functions of the tab, cut out of the page script as they are. */
function purePage() {
  const context = {T: translateFrom(dictionary(), 'zh')};
  vm.createContext(context);
  vm.runInContext(between("  /* ---------- the tab of one's own assessments: what follows from the data alone ----------\n",
    '  /* ---------- end of the block the page script tests cut out ---------- */', read('analysis_rob_shared.js')), context, {filename: 'rob-shared-functions.js'});
  return vm.runInContext('({rowsOf, linkState, formOf, blankForm, linkOptions, missingOf, complaintOf, bodyOf, changesOf, fieldOfFailure, toolLabel, resultLabel, ownOf, toolOfKey, judgementLabel, progressOf, comparisonOf, changedSince, linksOf, toneOf, recordableOf, recordBlockOf, consensusFormOf, useSource, consensusMissingOf, consensusComplaintOf, consensusBodyOf, consensusesOf, chartScopes, chartTools, chartWhos, chartBodyOf, chartOf, pendingLabel, robvisCsvOf, robvisLimitsOf, robvisFileNameOf, chartFileNameOf, consensusSetId, modelLabel, intervalLabel, sensitivityTargets, judgementsOfTarget, sensitivityBodyOf, sensitivityWhy, resultLines, runWhen, runRows, runTitle, refusalOf, exportUrlOf, exportNameOf, recordsFileNameOf, legacyRows, legacyViewBlocked, recordWhen, runWhen})', context);
}
/* A new assessment of the study of a row, filled in as the one who assesses would (RoB 2, the
   assignment effect; the one report of the study is cited by the form itself). */
async function fillNew(page, index) {
  await page.click(page.byId('anTeamRobAct-' + index + '-start'));
  await page.fill('tool', toolKey(MAPPINGS[2]));
  for (const key of ROB2_KEYS) { await page.fill('domain:' + key, 'low'); await page.fill('rationale:' + key, 'plausible'); }
  await page.fill('overall', 'low');
  await page.fill('overall_rationale', 'plausible');
}

/* ---------- the functions as they are in the page script ---------- */
test('the functions of the tab as the page script has them: rows, the state of the links, the values of a form', () => {
  const f = purePage();
  const catalog = {mappings: MAPPINGS, studies: STUDIES, strata: [SCOPE, OTHER_SCOPE]};
  const mine = [record(), record({record_id: 'r2', variant: START}),
    record({record_id: 'r3', study_id: 'Zhao 2018', comparison: OTHER_SCOPE.comparison, outcome: OTHER_SCOPE.outcome, timepoint: OTHER_SCOPE.timepoint})];
  assert.deepEqual(plain(f.rowsOf(catalog, mine, SCOPE)).map(row => [row.study_id, row.label, row.record?.record_id || null]),
    [['Chen 2021', 'Chen 2021', 'r1'], ['Chen 2021', 'Chen 2021', 'r2'], ['Wang 2019', 'Wang 2019', null], ['Li 2020', 'Li 2020', null]],
    'a row per study, and one per tool the study was assessed with');
  assert.deepEqual(plain(f.rowsOf(catalog, mine, OTHER_SCOPE)).map(row => [row.study_id, row.record?.record_id || null]), [['Zhao 2018', 'r3']]);
  assert.deepEqual(plain(f.rowsOf(catalog, [record({study_id: 'Old 2017'})], SCOPE)).map(row => [row.study_id, row.record ? row.record.record_id : null]),
    [['Chen 2021', null], ['Wang 2019', null], ['Li 2020', null], ['Old 2017', 'r1']],
    'an assessment of a study the catalog no longer offers in this scope is a row all the same');
  assert.deepEqual(plain(f.rowsOf(catalog, mine, null)), []);
  assert.deepEqual(plain(f.ownOf({records: [record(), record({record_id: 'x', reviewer_id: 'li'}),
    {record_id: 'c', record_kind: 'consensus', reviewer_id: 'zhang'}]}, 'zhang')).map(row => row.record_id), ['r1'], 'the one who asks\'s own, and no consensus');
  assert.deepEqual(plain(f.ownOf({}, 'zhang')), []);
  /* The links: current, older (with the links that update), and of a result no longer offered. */
  assert.equal(f.linkState(record(), catalog), null, 'linked to the current version');
  assert.deepEqual(plain(f.linkState(record({result_links: [{result_id: 17, effect_version_id: '1'}, {result_id: 25, effect_version_id: '1'}]}), catalog)),
    {old: ['1', '1'], now: ['2', '2'], updatable: true, links: [{result_id: 17, effect_version_id: '2'}, {result_id: 25, effect_version_id: '2'}]});
  assert.deepEqual(plain(f.linkState(record({result_links: [{result_id: 17, effect_version_id: '2'}, {result_id: 99, effect_version_id: '1'}]}), catalog)),
    {old: ['2', '1'], now: ['2'], updatable: false, links: null});
  /* The values of the form of a revision, and what it offers to link. */
  assert.deepEqual(plain(f.formOf(record())), {editing: 'r1', revision: 2, study_id: 'Chen 2021', scope: scopeKeyOf(SCOPE), tool: toolKey(MAPPINGS[2]),
    versions: {'17': '2'}, links: [{result_id: 17, effect_version_id: '2'}], report_id: 'PMC1', locator: 'p. 5',
    domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {judgement: 'low', rationale: 'because'}])),
    overall: {judgement: 'low', rationale: 'fine'}, hasOverall: true});
  assert.deepEqual(plain(f.formOf(record({overall: null}))).overall, {judgement: '', rationale: ''});
  assert.deepEqual(plain(f.blankForm(undefined, SCOPE)), {editing: null, revision: 0, study_id: '', scope: scopeKeyOf(SCOPE), tool: '', versions: {}, links: [],
    report_id: '', locator: '', domains: {}, overall: {judgement: '', rationale: ''}, hasOverall: true});
  assert.deepEqual(plain(f.linkOptions(f.blankForm('Wang 2019', SCOPE), [SCOPE.results[3]])),
    [{result_id: 25, effect_version_id: '2', measure: 'MD', latest: '2', current: true, checked: false}]);
  assert.deepEqual(plain(f.linkOptions(f.formOf(record({result_links: [{result_id: 17, effect_version_id: '1'}]})), SCOPE.results.slice(0, 2))), [
    {result_id: 17, effect_version_id: '1', measure: 'MD', latest: '2', current: false, checked: true},
    {result_id: 18, effect_version_id: '1', measure: 'SMD', latest: '1', current: true, checked: false}],
    'a revision offers the version the record links, not the current one');
  assert.equal(f.toolLabel(MAPPINGS[2]), 'RoB 2 · 2019-08-22 · 分配效应');
  assert.equal(f.toolLabel(MAPPINGS[3]), 'RoB 2 · 2019-08-22 · 起始并依从效应');
  assert.equal(f.toolLabel(MAPPINGS[1]), 'ROBINS-I · 2016');
  assert.equal(f.resultLabel({result_id: 17, effect_version_id: '2', measure: 'MD', current: true}, 'Chen 2021'), '结果 17（当前版本：第 2 版） · MD · Chen 2021');
  assert.equal(f.resultLabel({result_id: 17, effect_version_id: '1', measure: '', current: false}, 'Chen 2021'), '结果 17（第 1 版） · Chen 2021');
  /* The judgements in the words of the review (the common dictionary has no row for "low" or "high"). */
  assert.equal(f.judgementLabel('low'), '低');
  assert.equal(f.judgementLabel('some concerns'), '有一些问题');
  assert.equal(f.judgementLabel('no information'), '无信息');
  assert.equal(f.judgementLabel('unclear'), '不清楚');
});

test('the body that records an assessment is the contract\'s: versions as text, every domain recorded, nothing the storage assigns, QUADAS-2 without an overall judgement', () => {
  const f = purePage();
  const filled = {...f.blankForm('Wang 2019', SCOPE), tool: toolKey(MAPPINGS[2]), report_id: 'PMC3', locator: '  p. 5, table 2  ',
    links: [{result_id: 25, effect_version_id: '2'}],
    domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {judgement: 'some concerns', rationale: ' short '}]))};
  filled.overall = {judgement: 'high', rationale: ' because '};
  const body = f.bodyOf(filled, MAPPINGS[2], SCOPE);
  assert.deepEqual(plain(body), {study_id: 'Wang 2019', comparison: 'A vs B', outcome: 'Death', timepoint: '12 months',
    framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN, source: {report_id: 'PMC3', locator: 'p. 5, table 2'},
    result_links: [{result_id: 25, effect_version_id: '2'}],
    domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {status: 'recorded', judgement: 'some concerns', rationale: 'short'}])),
    overall: {judgement: 'high', rationale: 'because'}});
  for (const forbidden of ['record_id', 'revision', 'record_kind', 'reviewer_id', 'consensus_set_id', 'created_by', 'updated_by']) {
    assert.equal(forbidden in body, false, 'the body carries no ' + forbidden);
  }
  assert.equal(typeof body.result_links[0].effect_version_id, 'string', 'the version of a link is text, as the contract asks');
  const several = f.bodyOf({...filled, links: [{result_id: 31, effect_version_id: '1'}, {result_id: 25, effect_version_id: '2'}]}, MAPPINGS[2], SCOPE);
  assert.deepEqual(plain(several.result_links), [{result_id: 25, effect_version_id: '2'}, {result_id: 31, effect_version_id: '1'}], 'by result');
  const quadas = {...filled, tool: toolKey(MAPPINGS[0]), domains: Object.fromEntries(QUADAS_KEYS.map(key => [key, {judgement: 'unclear', rationale: 'ok'}]))};
  const other = f.bodyOf(quadas, MAPPINGS[0], SCOPE);
  assert.equal(other.overall, null, 'QUADAS-2 has no overall judgement');
  assert.deepEqual(Object.keys(other.domains), QUADAS_KEYS);
  assert.equal(other.framework, 'QUADAS-2');
  assert.equal(other.variant, 'standard');
});

test('a revision sends only what changed, the domains whole when one of them changed, and nothing of what cannot change', () => {
  const f = purePage();
  const current = record();
  assert.deepEqual(plain(f.changesOf(current, f.formOf(current), MAPPINGS[2], SCOPE)), {}, 'nothing changed: nothing is sent');
  const sameWords = f.formOf(record());
  const trimmed = {...sameWords, domains: {...sameWords.domains, 'randomization process': {judgement: 'low', rationale: '  because '}}};
  assert.deepEqual(plain(f.changesOf(current, trimmed, MAPPINGS[2], SCOPE)), {}, 'the same words around spaces: nothing changed');
  const one = {...sameWords, domains: {...sameWords.domains, 'randomization process': {judgement: 'high', rationale: 'changed'}}};
  const changed = f.changesOf(current, one, MAPPINGS[2], SCOPE);
  assert.deepEqual(Object.keys(changed), ['domains']);
  assert.deepEqual(Object.keys(changed.domains), ROB2_KEYS, 'the domains go whole');
  assert.deepEqual(plain(changed.domains['randomization process']), {status: 'recorded', judgement: 'high', rationale: 'changed'});
  assert.deepEqual(plain(changed.domains['missing outcome data']), {status: 'recorded', judgement: 'low', rationale: 'because'});
  const more = {...one, locator: 'p. 6', report_id: 'PMC2', versions: {...sameWords.versions, '18': '1'},
    links: [{result_id: 17, effect_version_id: '2'}, {result_id: 18, effect_version_id: '1'}], overall: {judgement: 'high', rationale: 'fine'}};
  const everything = f.changesOf(current, more, MAPPINGS[2], SCOPE);
  assert.deepEqual(Object.keys(everything), ['result_links', 'source', 'domains', 'overall']);
  assert.deepEqual(plain(everything.result_links), [{result_id: 17, effect_version_id: '2'}, {result_id: 18, effect_version_id: '1'}]);
  assert.deepEqual(plain(everything.source), {report_id: 'PMC2', locator: 'p. 6'});
  assert.deepEqual(plain(everything.overall), {judgement: 'high', rationale: 'fine'});
  for (const key of ['study_id', 'comparison', 'outcome', 'timepoint', 'framework', 'tool_version', 'variant', 'record_id', 'revision', 'reviewer_id']) {
    assert.equal(key in everything, false, 'a revision carries no ' + key);
  }
});

test('what a form leaves empty, in the order of the form, and what is said about it', () => {
  const f = purePage();
  assert.deepEqual(plain(f.missingOf(f.blankForm('', SCOPE), null)), ['study', 'tool', 'links', 'source']);
  assert.deepEqual(plain(f.missingOf(f.blankForm('', null), null)), ['study', 'tool', 'scope', 'links', 'source']);
  const chosen = {...f.blankForm('Wang 2019', SCOPE), tool: toolKey(MAPPINGS[2]), links: [{result_id: 25, effect_version_id: '2'}], report_id: 'PMC3',
    domains: {'randomization process': {judgement: 'low', rationale: '  '}}};
  assert.deepEqual(plain(f.missingOf(chosen, MAPPINGS[2])), ['rationale:randomization process',
    ...ROB2_KEYS.slice(1).flatMap(key => ['domain:' + key, 'rationale:' + key]), 'overall', 'overall_rationale']);
  assert.equal(f.complaintOf('rationale:randomization process'), '请填写「randomization process」的判断依据。');
  assert.equal(f.complaintOf('domain:randomization process'), '请选择「randomization process」的判定。');
  assert.equal(f.complaintOf('overall'), '请填写：总体判定');
  assert.equal(f.complaintOf('overall_rationale'), '请填写总体判定的依据。');
  assert.equal(f.complaintOf('tool'), '请填写：评估工具和版本');
  assert.equal(f.complaintOf('links'), '请填写：关联结果（默认使用当前版本）');
  assert.equal(f.complaintOf('source'), '请填写：来源报告');
  assert.equal(f.complaintOf('study'), '请填写：研究');
  const full = {...chosen, domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {judgement: 'low', rationale: 'ok'}])), overall: {judgement: 'low', rationale: 'ok'}};
  assert.deepEqual(plain(f.missingOf(full, MAPPINGS[2])), []);
  assert.deepEqual(plain(f.missingOf({...full, tool: toolKey(MAPPINGS[0])}, MAPPINGS[0])).filter(name => name.startsWith('overall')), [],
    'QUADAS-2 asks for no overall judgement');
});

test('the field a refusal of the server names', () => {
  const f = purePage();
  const named = (code, params) => f.fieldOfFailure({errorCode: code, params});
  assert.equal(named('invalid_field', {field: 'study_id'}), 'study');
  assert.equal(named('invalid_field', {field: 'outcome'}), 'scope');
  assert.equal(named('invalid_field', {field: 'source.report_id'}), 'source');
  assert.equal(named('invalid_field', {field: 'source.locator'}), 'locator');
  assert.equal(named('invalid_field', {field: 'overall.judgement'}), 'overall');
  assert.equal(named('invalid_field', {field: 'overall.rationale'}), 'overall_rationale');
  assert.equal(named('invalid_field', {field: 'domains.randomization process.rationale'}), 'rationale:randomization process');
  assert.equal(named('invalid_field', {field: 'domains.applicability: index test.judgement'}), 'domain:applicability: index test');
  assert.equal(named('invalid_json_value', {field: 'domains'}), null);
  assert.equal(named('invalid_judgement', {domain: 'confounding', judgement: 'low', allowed: []}), 'domain:confounding');
  assert.equal(named('invalid_judgement', {framework: 'RoB 2', judgement: 'no information'}), 'overall');
  assert.equal(named('invalid_domain', {domains: ['x'], mapping_id: 'm'}), 'domain:x');
  assert.equal(named('invalid_domain_status', {domain: 'confounding', status: 'x'}), 'domain:confounding');
  assert.equal(named('unsupported_not_applicable', {domain: 'confounding'}), 'domain:confounding');
  assert.equal(named('invalid_overall', {}), 'overall');
  for (const code of ['unsupported_framework', 'unsupported_mapping', 'immutable_mapping']) assert.equal(named(code, {framework: 'RoB 2'}), 'tool', code);
  for (const code of ['invalid_source', 'source_unlinked']) assert.equal(named(code, {}), 'source', code);
  for (const code of ['result_link_required', 'invalid_result_link', 'duplicate_result_link', 'result_version_missing', 'result_scope_mismatch', 'run_link_mismatch']) {
    assert.equal(named(code, {result_id: 17}), 'links', code);
  }
  for (const code of ['revision_conflict', 'reviewer_forbidden', 'record_not_found', 'invalid_assessment', 'rob_access_denied']) {
    assert.equal(named(code, {}), null, code + ' names no field');
  }
  assert.equal(f.fieldOfFailure(null), null);
  assert.equal(f.fieldOfFailure(new Error('no structure')), null);
});

/* ---------- the tab on the page ---------- */
test('the list of one\'s own assessments: a row per study of the result scope on screen, with the assessment of the one who asks and nobody else\'s', async () => {
  const page = await harness({me: CODER, catalog: DATA, records: [record(), record({record_id: 'x9', reviewer_id: 'li', study_id: 'Li 2020'}),
    record({record_id: 'r7', study_id: 'Old 2017', comparison: 'C vs D'})]});
  await page.show(TOOL);
  assert.deepEqual(page.host.querySelector('#anTeamRobMine').querySelectorAll('th').map(cell => cell.textContent), ['研究', '评价工具', '状态', '操作']);
  assert.deepEqual(page.rows(), [
    {study: 'Chen 2021', tool: 'RoB 2 · 2019-08-22 · 分配效应', state: '第 2 版', buttons: ['载入并编辑'], id: 'anTeamRobAct-0-edit'},
    {study: 'Wang 2019', tool: '—', state: '未评', buttons: ['开始评估'], id: 'anTeamRobAct-1-start'},
    {study: 'Li 2020', tool: '—', state: '未评', buttons: ['开始评估'], id: 'anTeamRobAct-2-start'}], 'li\'s assessment of Li 2020 is not zhang\'s row');
  assert.equal(page.byId('anTeamRobNew').textContent, '新建评估');
  assert.equal(page.byId('anTeamRobForm').hidden, true, 'no form until one is opened');
  assert.equal(page.byId('anTeamRobScope').value, scopeKeyOf(SCOPE));
  assert.deepEqual(page.byId('anTeamRobScope').querySelectorAll('option').map(option => option.textContent),
    ['A vs B · Death · 12 months', 'A vs B · Pain · 6 months', 'C vs D · Death · 12 months'], 'the scopes of the catalog, then those of zhang\'s own assessments');
  /* Another result scope on screen: its studies. */
  const choose = page.byId('anTeamRobScope');
  choose.value = scopeKeyOf(OTHER_SCOPE);
  await choose.dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(page.rows().map(row => [row.study, row.state]), [['Zhao 2018', '未评']]);
  choose.value = scopeKeyOf({comparison: 'C vs D', outcome: 'Death', timepoint: '12 months'});
  await choose.dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(page.rows().map(row => [row.study, row.state]), [['Old 2017', '第 2 版']]);
});

test('the owner who is an assessor as well is shown the owner\'s own assessments only, though the server answers everyone\'s', async () => {
  const page = await harness({ownerRole: 'coder', catalog: DATA,
    me: {user_id: 1, username: 'owner', is_owner: true, can_submit: true, can_reconcile: true},
    records: [record(), record({record_id: 'o1', reviewer_id: 'owner'})]});
  await page.show(TOOL);
  assert.deepEqual(page.tabKeys(), ['mine', ...VIEW]);
  assert.deepEqual(page.rows().map(row => [row.study, row.state, row.buttons]), [
    ['Chen 2021', '第 2 版', ['载入并编辑']], ['Wang 2019', '未评', ['开始评估']], ['Li 2020', '未评', ['开始评估']]]);
  assert.equal(page.host.querySelector('#anTeamRobOwnerHint').hidden, false);
});

test('a task without any result to assess says so, and offers neither a list nor a new assessment', async () => {
  const page = await harness({me: CODER});
  await page.show(TOOL);
  assert.equal(page.byId('anTeamRobNothing').textContent, '当前任务暂无可评估的结果。团队共评仅可关联负责人工作库中已保存的结果。保存结果后，此处将列出可评估的研究。');
  for (const id of ['anTeamRobNew', 'anTeamRobScope']) assert.equal(page.byId(id), null, id);
  assert.equal(page.byId('anTeamRobForm').hidden, true);
  assert.deepEqual(page.rows.length, 0);
});

test('when the list of the one\'s own assessments cannot be read it is said, and no tab is offered', async () => {
  const page = await harness({me: CODER, listFails: () => Object.assign(new Error('The library is busy.'), {status: 503})});
  await page.show(TOOL);
  assert.deepEqual(page.tabKeys(), []);
  assert.equal(page.status(), 'The library is busy.');
  assert.equal(page.banner().hidden, true);
});

test('a new assessment: the form opens from the row of its study with the current results linked, what is left empty is marked red and nothing is sent, then the body sent is the contract\'s', async () => {
  const page = await harness({me: CODER, catalog: DATA});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-1-start'));
  const form = () => page.byId('anTeamRobForm');
  assert.equal(form().hidden, false);
  assert.equal(form().children[0].textContent, '新建评估');
  assert.equal(page.control('study').value, 'Wang 2019', 'the study of the row is chosen');
  assert.equal(page.control('study').focused, true, 'the focus falls on the first field');
  assert.deepEqual(page.control('study').querySelectorAll('option').map(option => option.textContent), ['请选择', 'Chen 2021', 'Wang 2019', 'Li 2020'], 'the studies with a result in the scope');
  assert.deepEqual(page.control('tool').querySelectorAll('option').map(option => option.textContent),
    ['请选择', 'QUADAS-2 · 2011', 'ROBINS-I · 2016', 'RoB 2 · 2019-08-22 · 分配效应', 'RoB 2 · 2019-08-22 · 起始并依从效应']);
  assert.equal(page.control('scope').value, scopeKeyOf(SCOPE));
  assert.deepEqual(form().querySelectorAll('input[type="checkbox"]').map(box => [box.value, box.checked]), [['25', true]], 'every result of the study at its current version, linked');
  assert.equal(page.control('links').textContent, '关联结果（默认使用当前版本） *结果 25（当前版本：第 2 版） · MD · Wang 2019');
  assert.equal(page.control('source').value, 'PMC3', 'the one report of the study is cited');
  assert.deepEqual(page.control('source').querySelectorAll('option').map(option => option.textContent), ['请选择', 'Wang report (PMC3)']);
  assert.equal(page.control('locator').getAttribute('aria-required'), null, 'the locator may stay empty');
  /* Save with the tool and every judgement empty: the empty field is marked, said, and nothing is sent. */
  await page.click(page.byId('anTeamRobSave'));
  assert.deepEqual(page.writes, []);
  assert.deepEqual(page.invalid(), ['tool']);
  assert.equal(page.formNote(), '请填写：评估工具和版本');
  await page.fill('tool', toolKey(MAPPINGS[2]));
  assert.deepEqual(page.invalid(), [], 'the mark goes with the word');
  assert.deepEqual(page.control('domain:randomization process').querySelectorAll('option').map(option => option.textContent), ['请选择', '低', '有一些问题', '高'],
    'the judgements in the words of the review');
  assert.deepEqual(form().querySelectorAll('[data-an-team-field]').map(item => item.getAttribute('data-an-team-field')), ['study', 'tool', 'scope', 'links', 'source', 'locator',
    ...ROB2_KEYS.flatMap(key => ['domain:' + key, 'rationale:' + key]), 'overall', 'overall_rationale']);
  await page.click(page.byId('anTeamRobSave'));
  assert.deepEqual(page.writes, []);
  assert.deepEqual(page.invalid(), [...ROB2_KEYS.flatMap(key => ['domain:' + key, 'rationale:' + key]), 'overall', 'overall_rationale'], 'every empty field is marked at once');
  assert.equal(page.formNote(), '请选择「randomization process」的判定。', 'the first of them is said');
  assert.equal(page.control('domain:randomization process').getAttribute('aria-invalid'), 'true');
  assert.equal(page.control('domain:randomization process').focused, true, 'the focus jumps to the first field that is wrong');
  for (const key of ROB2_KEYS) { await page.fill('domain:' + key, 'some concerns'); await page.fill('rationale:' + key, 'short and plausible'); }
  await page.fill('overall', 'some concerns');
  await page.fill('overall_rationale', 'one domain unclear');
  await page.fill('locator', 'p. 5');
  assert.deepEqual(page.invalid(), []);
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.writes.length, 1);
  assert.equal(page.writes[0].method, 'POST');
  assert.equal(page.writes[0].url, LIST);
  assert.deepEqual(page.writes[0].body, {study_id: 'Wang 2019', comparison: 'A vs B', outcome: 'Death', timepoint: '12 months',
    framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN, source: {report_id: 'PMC3', locator: 'p. 5'},
    result_links: [{result_id: 25, effect_version_id: '2'}],
    domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {status: 'recorded', judgement: 'some concerns', rationale: 'short and plausible'}])),
    overall: {judgement: 'some concerns', rationale: 'one domain unclear'}});
  assert.equal(form().hidden, true, 'the form folds');
  assert.deepEqual(page.rows()[1], {study: 'Wang 2019', tool: 'RoB 2 · 2019-08-22 · 分配效应', state: '第 1 版', buttons: ['载入并编辑'], id: 'anTeamRobAct-1-edit'});
  assert.equal(page.mineNote(), '评估已保存；可在下方核对已存内容。');
  assert.equal(page.byId('anTeamRobAct-1-edit').focused, true, 'the focus comes back to the row');
  assert.deepEqual(page.drafts(), [], 'nothing is kept as a draft');
});

test('QUADAS-2 has no overall judgement: the form has no such fields, and the body says null', async () => {
  const page = await harness({me: CODER, catalog: DATA});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-2-start'));
  await page.fill('tool', toolKey(MAPPINGS[0]));
  assert.equal(page.control('overall'), null);
  assert.equal(page.control('overall_rationale'), null);
  for (const key of QUADAS_KEYS) { await page.fill('domain:' + key, 'low'); await page.fill('rationale:' + key, 'plausible'); }
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.writes[0].body.overall, null);
  assert.equal(page.writes[0].body.framework, 'QUADAS-2');
  assert.deepEqual(Object.keys(page.writes[0].body.domains), QUADAS_KEYS);
  assert.equal(page.rows()[2].tool, 'QUADAS-2 · 2011');
});

test('a revision: study, tool and result scope stay as they were; what changed is sent with the revision that was read, and the list shows the next one', async () => {
  const page = await harness({me: CODER, catalog: DATA, records: [record()]});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-0-edit'));
  const form = () => page.byId('anTeamRobForm');
  assert.deepEqual(form().children.slice(0, 4).map(node => node.textContent),
    ['载入并编辑', '研究: Chen 2021', '评估工具和版本: RoB 2 · 2019-08-22 · 分配效应', '结果范围（比较 × 结局 × 时间点）: A vs B · Death · 12 months']);
  assert.equal(page.control('study'), null, 'the study is no field of a revision');
  assert.equal(page.control('tool'), null);
  assert.equal(page.control('scope'), null);
  assert.equal(page.control('links').focused, true, 'the focus falls on the first field');
  assert.deepEqual(form().querySelectorAll('input[type="checkbox"]').map(box => [box.value, box.checked]), [['17', true], ['18', false]]);
  assert.equal(page.control('source').value, 'PMC1');
  assert.equal(page.control('locator').value, 'p. 5');
  assert.equal(page.control('rationale:randomization process').value, 'because');
  assert.equal(page.control('overall').value, 'low');
  assert.equal(page.byId('anTeamRobDiscard').hidden, true, 'nothing to give up while nothing changed');
  /* Nothing changed: nothing is sent, and the form folds. */
  await page.click(page.byId('anTeamRobSave'));
  assert.deepEqual(page.writes, []);
  assert.equal(form().hidden, true);
  assert.equal(page.mineNote(), '评估已保存；可在下方核对已存内容。');
  await page.click(page.byId('anTeamRobAct-0-edit'));
  await page.fill('rationale:randomization process', 'changed after a second read');
  assert.equal(page.byId('anTeamRobDiscard').hidden, false, 'the button that gives up the draft is shown once there is a draft');
  assert.equal(page.byId('anTeamRobDiscard').textContent, '放弃草稿');
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.writes.length, 1);
  assert.equal(page.writes[0].method, 'PATCH');
  assert.equal(page.writes[0].url, LIST + '/r1?expected_revision=2', 'the revision that was read');
  assert.deepEqual(Object.keys(page.writes[0].body), ['domains']);
  assert.equal(page.writes[0].body.domains['randomization process'].rationale, 'changed after a second read');
  assert.equal(page.writes[0].body.domains['missing outcome data'].rationale, 'because');
  for (const key of ['study_id', 'comparison', 'outcome', 'timepoint', 'framework', 'tool_version', 'variant', 'record_id', 'revision']) {
    assert.equal(key in page.writes[0].body, false, 'a revision sends no ' + key);
  }
  assert.equal(page.rows()[0].state, '第 3 版');
  assert.equal(form().hidden, true);
  assert.deepEqual(page.drafts(), []);
});

test('one assessment per person per result scope and tool: the form says so, sends nothing, and leads to the assessment there is', async () => {
  const page = await harness({me: CODER, catalog: DATA, records: [record()]});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobNew'));
  assert.equal(page.control('study').value, '', 'nothing is chosen from the list\'s own button');
  assert.equal(page.control('scope').value, scopeKeyOf(SCOPE), 'the result scope on screen');
  assert.equal(page.control('study').focused, true);
  await page.fill('study', 'Chen 2021');
  assert.equal(page.control('source').value, '', 'two reports: one is chosen');
  assert.deepEqual(formOptions(page, 'source'), ['请选择', 'Chen report (PMC1)', 'Chen second report (PMC2)']);
  assert.deepEqual(page.byId('anTeamRobForm').querySelectorAll('input[type="checkbox"]').map(box => [box.value, box.checked]), [['17', true], ['18', true]]);
  await page.fill('tool', toolKey(MAPPINGS[3]));
  assert.equal(page.byId('anTeamRobAct-0-clash'), null, 'the other variant of RoB 2 is another tool');
  await page.fill('tool', toolKey(MAPPINGS[2]));
  assert.equal(page.byId('anTeamRobAct-0-clash').parentElement.textContent, '您已在此范围内使用该工具完成过一份评估。如需更改，请点击「修改」。 载入并编辑');
  for (const key of ROB2_KEYS) { await page.fill('domain:' + key, 'low'); await page.fill('rationale:' + key, 'again'); }
  await page.fill('overall', 'low');
  await page.fill('overall_rationale', 'again');
  await page.fill('source', 'PMC1');
  await page.click(page.byId('anTeamRobSave'));
  assert.deepEqual(page.writes, [], 'no second assessment is sent');
  assert.deepEqual(page.invalid(), ['tool']);
  assert.equal(page.formNote(), '您已在此范围内使用该工具完成过一份评估。如需更改，请点击「修改」。');
  assert.equal(page.served.records.length, 1);
  await page.click(page.byId('anTeamRobAct-0-clash'));
  assert.equal(page.effects.confirms.length, 1, 'what was typed in the new form is given up only on the owner\'s word');
  assert.equal(page.byId('anTeamRobForm').children[0].textContent, '载入并编辑', 'the assessment there is, opened for a revision');
  assert.equal(page.control('rationale:randomization process').value, 'because');
  assert.deepEqual(page.drafts(), []);
});
function formOptions(page, name) {
  return page.control(name).querySelectorAll('option').map(option => option.textContent);
}

test('a revision that meets the record changed elsewhere is said, with the way to read the list again; what was typed is given up only on the owner\'s word', async () => {
  const conflict = async (answer) => {
    const page = await harness({me: CODER, catalog: DATA, records: [record()], answer});
    await page.show(TOOL);
    await page.click(page.byId('anTeamRobAct-0-edit'));
    await page.fill('rationale:randomization process', 'typed in this window');
    /* The same record was revised in another window meanwhile: the list on the server has revision 3. */
    const elsewhere = record({revision: 3, domains: {...record().domains,
      'randomization process': {type: 'risk_of_bias', status: 'recorded', judgement: 'high', rationale: 'changed in the other window'}}});
    page.served.records[0] = elsewhere;
    await page.click(page.byId('anTeamRobSave'));
    assert.equal(page.writes.length, 1);
    assert.equal(page.writes[0].url, LIST + '/r1?expected_revision=2', 'the revision that was read');
    assert.equal(page.formNote(), '该评估已在其他位置修改，请重新载入。重新载入');
    assert.equal(page.byId('anTeamRobFormStatusReload').textContent, '重新载入');
    assert.equal(page.served.records[0].revision, 3, 'nothing of this window reached the record');
    return page;
  };
  const page = await conflict(true);
  const reads = page.calls.filter(url => url === LIST).length;
  await page.click(page.byId('anTeamRobFormStatusReload'));
  assert.equal(page.effects.confirms.length, 1, 'typed and not saved: asked');
  assert.equal(page.effects.confirms[0].title, 'robTeam.discard_draft');
  assert.equal(page.effects.confirms[0].message, '是否放弃未保存的内容？已保存的评估不受影响。');
  assert.equal(page.calls.filter(url => url === LIST).length, reads + 1, 'the list was read again');
  assert.equal(page.control('rationale:randomization process').value, 'changed in the other window');
  assert.equal(page.control('domain:randomization process').value, 'high');
  assert.equal(page.formNote(), '已载入评估。保持研究、比较、结局、时间点和工具不变时，保存会修订这一条记录。');
  assert.equal(page.byId('anTeamRobFormStatusReload'), null);
  assert.equal(page.byId('anTeamRobDiscard').hidden, true);
  assert.deepEqual(page.drafts(), []);
  assert.equal(page.byId('anTeamRobTab-mine').focused, true, 'the focus is on the tab of the form after the reload, not lost to the page');
  await page.fill('rationale:randomization process', 'typed again');
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.writes[1].url, LIST + '/r1?expected_revision=3', 'now on the revision that is current');
  assert.equal(page.rows()[0].state, '第 4 版');
  /* Refused: everything stays as it was. */
  const kept = await conflict(false);
  await kept.click(kept.byId('anTeamRobFormStatusReload'));
  assert.equal(kept.effects.confirms.length, 1);
  assert.equal(kept.control('rationale:randomization process').value, 'typed in this window');
  assert.equal(kept.formNote(), '该评估已在其他位置修改，请重新载入。重新载入');
  assert.equal(kept.calls.filter(url => url === LIST).length, 1, 'the list was not read again');
});

test('an assessment linked to an older version of its result says so and is updated to the current version as its next revision; a result the catalog no longer offers says so and is not', async () => {
  const page = await harness({me: CODER, catalog: DATA, records: [record({result_links: [{result_id: 17, effect_version_id: '1'}]}),
    record({record_id: 'r9', study_id: 'Li 2020', result_links: [{result_id: 77, effect_version_id: '1'}]})]});
  await page.show(TOOL);
  assert.deepEqual(page.rows().map(row => [row.study, row.state, row.buttons]), [
    ['Chen 2021', '第 2 版 已关联旧版本（第 1 版，当前为第 2 版）', ['载入并编辑', '更新到当前版本']],
    ['Wang 2019', '未评', ['开始评估']],
    ['Li 2020', '第 2 版 结果版本不一致', ['载入并编辑']]]);
  await page.click(page.byId('anTeamRobAct-0-relink'));
  assert.equal(page.writes.length, 1);
  assert.equal(page.writes[0].method, 'PATCH');
  assert.equal(page.writes[0].url, LIST + '/r1?expected_revision=2');
  assert.deepEqual(page.writes[0].body, {result_links: [{result_id: 17, effect_version_id: '2'}]}, 'only the links go');
  assert.equal(page.rows()[0].state, '第 3 版');
  assert.deepEqual(page.rows()[0].buttons, ['载入并编辑'], 'nothing left to update');
  assert.equal(page.mineNote(), '评估已保存；可在下方核对已存内容。');
  /* The form of a revision keeps the version the record links, and says so when it is an older one. */
  await page.click(page.byId('anTeamRobAct-2-edit'));
  assert.equal(page.control('links').textContent,
    '关联结果（默认使用当前版本） *结果 31（当前版本：第 1 版） · RR · Li 2020结果 77（第 1 版） · Li 2020');
  await page.click(page.byId('anTeamRobCancel'));
  assert.equal(page.byId('anTeamRobForm').hidden, true);
  /* The update meets the record changed elsewhere as well. */
  const stale = await harness({me: CODER, catalog: DATA, records: [record({result_links: [{result_id: 17, effect_version_id: '1'}]})]});
  await stale.show(TOOL);
  stale.served.records[0].revision = 5;
  await stale.click(stale.byId('anTeamRobAct-0-relink'));
  assert.equal(stale.writes[0].url, LIST + '/r1?expected_revision=2');
  assert.equal(stale.mineNote(), '该评估已在其他位置修改，请重新载入。重新载入');
  await stale.click(stale.byId('anTeamRobMineStatusReload'));
  assert.equal(stale.effects.confirms.length, 0, 'nothing unsaved is on screen: no question');
  assert.equal(stale.rows()[0].state, '第 5 版 已关联旧版本（第 1 版，当前为第 2 版）');
  await stale.click(stale.byId('anTeamRobAct-0-relink'));
  assert.equal(stale.writes[1].url, LIST + '/r1?expected_revision=5');
  assert.equal(stale.rows()[0].state, '第 6 版');
  assert.equal(stale.mineNote(), '评估已保存；可在下方核对已存内容。');
});

test('a form that was not saved is kept as a draft for the task and the account, and is put back on screen with a word', async () => {
  const storage = new Map();
  const page = await harness({me: CODER, catalog: DATA, storage});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-1-start'));
  assert.deepEqual(page.drafts(), [], 'a form that is what it was when it was opened has no draft');
  await page.fill('tool', toolKey(MAPPINGS[2]));
  assert.deepEqual(page.drafts(), [DRAFT_KEY], 'a choice made in the form is kept for this task and this account');
  await page.fill('rationale:randomization process', 'typed before the page was reloaded');
  assert.equal(JSON.parse(storage.get(DRAFT_KEY)).form.domains['randomization process'].rationale, 'typed before the page was reloaded');
  assert.equal(JSON.parse(storage.get(DRAFT_KEY)).form.study_id, 'Wang 2019');
  /* The card is left and come back to: the form is on screen again with what was typed. */
  await page.show('studies');
  await page.show(TOOL);
  assert.equal(page.byId('anTeamRobForm').hidden, false, 'the form is back');
  assert.equal(page.control('rationale:randomization process').value, 'typed before the page was reloaded');
  assert.equal(page.control('tool').value, toolKey(MAPPINGS[2]));
  assert.equal(page.mineNote(), '已恢复当前任务和账号的未保存评估。');
  /* A new visit of the page (the draft outlives it). */
  const again = await harness({me: CODER, catalog: DATA, storage});
  await again.show(TOOL);
  assert.equal(again.control('rationale:randomization process').value, 'typed before the page was reloaded');
  assert.equal(again.byId('anTeamRobDiscard').textContent, '放弃草稿');
  /* Cancel asks before giving up what was typed; refused, everything stays. */
  const kept = await harness({me: CODER, catalog: DATA, storage, answer: false});
  await kept.show(TOOL);
  await kept.click(kept.byId('anTeamRobCancel'));
  assert.equal(kept.effects.confirms.length, 1);
  assert.equal(kept.byId('anTeamRobForm').hidden, false);
  assert.equal(kept.drafts().length, 1);
  /* Discard the draft: asked, then the form is what it was when it was opened and no draft is left. */
  await again.click(again.byId('anTeamRobDiscard'));
  assert.equal(again.effects.confirms[0].title, 'robTeam.discard_draft');
  assert.equal(again.control('tool').value, '');
  assert.equal(again.control('rationale:randomization process'), null, 'no tool chosen, as when the form was opened');
  assert.deepEqual(again.drafts(), []);
  assert.equal(again.byId('anTeamRobDiscard').hidden, true);
  /* Cancel with nothing to lose folds the form without a question. */
  await again.click(again.byId('anTeamRobCancel'));
  assert.equal(again.effects.confirms.length, 1);
  assert.equal(again.byId('anTeamRobForm').hidden, true);
  assert.equal(again.byId('anTeamRobNew').focused, true, 'the focus is back on the button a restored form answers to');
});

test('a refusal of the server that names a field marks that field red, says why and sends the focus there; one that names no field is only said', async () => {
  let answer = refusal(400, 'invalid_judgement', 'Judgement is not valid for the selected domain',
    {domain: 'measurement of outcome', judgement: 'low', allowed: ROB2});
  const page = await harness({me: CODER, catalog: DATA, onWrite: () => answer});
  await page.show(TOOL);
  await fillNew(page, 1);
  await page.click(page.byId('anTeamRobSave'));
  assert.deepEqual(page.invalid(), ['domain:measurement of outcome']);
  assert.equal(page.control('domain:measurement of outcome').getAttribute('aria-invalid'), 'true');
  assert.equal(page.control('domain:measurement of outcome').focused, true);
  assert.equal(page.formNote(), 'Judgement is not valid for the selected domain');
  assert.equal(page.byId('anTeamRobForm').hidden, false, 'what was typed stays on screen');
  assert.equal(page.byId('anTeamRobSave').disabled, false);
  assert.equal(page.served.records.length, 0);
  await page.fill('domain:measurement of outcome', 'high');
  assert.deepEqual(page.invalid(), [], 'the mark goes with the word');
  answer = refusal(400, 'invalid_assessment', 'Assessment must be an object');
  await page.click(page.byId('anTeamRobSave'));
  assert.deepEqual(page.invalid(), []);
  assert.equal(page.formNote(), 'Assessment must be an object');
  assert.equal(page.byId('anTeamRobForm').hidden, false);
});

test('what is typed while a save is on its way stays on screen as a draft of the assessment that was saved', async () => {
  let release;
  const gate = {promise: new Promise(resolve => { release = resolve; })};
  const page = await harness({me: CODER, catalog: DATA, hold: (url, opts) => (opts?.method === 'POST' ? gate : null)});
  await page.show(TOOL);
  await fillNew(page, 1);
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.formNote(), '正在保存评估…');
  assert.equal(page.byId('anTeamRobSave').disabled, true);
  await page.fill('rationale:randomization process', 'typed while saving');
  release();
  await flush();
  assert.equal(page.byId('anTeamRobForm').hidden, false, 'the form stays: there is something new in it');
  assert.equal(page.formNote(), '先前提交的输入已保存；保存期间的新修改仍保留为草稿。');
  assert.equal(page.rows()[1].state, '第 1 版');
  assert.deepEqual(page.drafts(), [DRAFT_KEY]);
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.writes.length, 2);
  assert.equal(page.writes[1].method, 'PATCH');
  assert.equal(page.writes[1].url, LIST + '/r1?expected_revision=1', 'the assessment just saved, at its revision');
  assert.deepEqual(Object.keys(page.writes[1].body), ['domains']);
  assert.equal(page.writes[1].body.domains['randomization process'].rationale, 'typed while saving');
  assert.equal(page.rows()[1].state, '第 2 版');
  assert.equal(page.byId('anTeamRobForm').hidden, true);
  assert.deepEqual(page.drafts(), []);
});

test('on an English interface the list and the form speak English', async () => {
  const page = await harness({me: CODER, catalog: DATA, records: [record()], language: 'en'});
  await page.show(TOOL);
  assert.deepEqual(page.host.querySelector('#anTeamRobMine').querySelectorAll('th').map(cell => cell.textContent), ['Study', 'Appraisal tool', 'Status', 'Actions']);
  assert.deepEqual(page.rows()[0], {study: 'Chen 2021', tool: 'RoB 2 · 2019-08-22 · Assignment effect', state: 'Revision 2', buttons: ['Load and edit'], id: 'anTeamRobAct-0-edit'});
  assert.equal(page.byId('anTeamRobNew').textContent, 'New assessment');
  await page.click(page.byId('anTeamRobAct-1-start'));
  assert.equal(page.byId('anTeamRobForm').children[0].textContent, 'New assessment');
  assert.equal(page.control('links').textContent, 'Linked results (which results this assessment covers; the current version is used by default) *Result 25 (current version: revision 2) · MD · Wang 2019');
  assert.equal(page.control('source').parentElement.children[0].textContent, 'Source report *');
  assert.equal(page.control('locator').parentElement.children[0].textContent, 'Locator (page or table)');
  await page.fill('tool', toolKey(MAPPINGS[2]));
  assert.equal(page.control('overall').parentElement.children[0].textContent, 'Overall judgment *');
  assert.equal(page.control('rationale:randomization process').parentElement.children[0].textContent, 'Rationale *');
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.formNote(), 'Choose a judgment for randomization process.', 'the first empty field is said in English');
  assert.equal(page.byId('anTeamRobSave').textContent, 'Save');
  assert.equal(page.byId('anTeamRobCancel').textContent, 'Cancel');
});

/* ---------- the blind review: one coder's assessment is nowhere on the page of another coder ---------- */
/* Every word the card shows and everything its fields hold. */
const heldOn = root => [root.textContent,
  ...[...root.querySelectorAll('input'), ...root.querySelectorAll('textarea')].map(node => String(node.value || ''))].join('\n');
/* The routes of the adjudicator: the chart, the consensus, the sensitivity analysis, the saved
 * analyses and what hangs on them. */
const ADJUDICATOR_ROUTES = ['/chart', '/consensus', '/sensitivity', '/runs'];
const askedOfAdjudicator = calls => calls.filter(url => url.includes(RECORDS + '/'))
  .map(url => url.slice(url.indexOf(RECORDS) + RECORDS.length))
  .filter(route => ADJUDICATOR_ROUTES.some(name => route === name || route.startsWith(name + '/')));
/* What the browser storage of the tab holds. */
const keptIn = storage => [...storage.values()].join('\n');

test('a consensus record and a legacy record are nobody\'s own assessment, whatever name they carry; another coder\'s independent record is that coder\'s', () => {
  const f = purePage();
  const said = {type: 'risk_of_bias', status: 'recorded', judgement: 'high', rationale: 'the word Quokka-7f3a9c'};
  const listed = {records: [record(),
    record({record_id: 'x9', reviewer_id: 'li', study_id: 'Wang 2019', domains: {...record().domains, 'randomization process': said}}),
    {record_id: 'c1', record_kind: 'consensus', reviewer_id: null, study_id: 'Chen 2021', domains: {...record().domains, 'missing outcome data': said}},
    {record_id: 'legacy:9d1f', record_kind: 'legacy', reviewer_id: 'zhang', study_id: 'Chen 2021', domains: {'randomization process': said}}]};
  assert.deepEqual(plain(f.ownOf(listed, 'zhang')).map(row => row.record_id), ['r1'], 'the consensus made from zhang\'s assessment and a legacy record under zhang\'s name are not zhang\'s assessments');
  assert.deepEqual(plain(f.ownOf(listed, 'li')).map(row => row.record_id), ['x9']);
  assert.deepEqual(plain(f.ownOf(listed, 'owner')), [], 'nobody\'s consensus is anyone\'s assessment');
  assert.deepEqual(plain(f.ownOf({records: listed.records, legacy_pending: [{record_id: 'legacy:9d1f'}]}, 'zhang')).map(row => row.record_id), ['r1'],
    'the legacy records of the answer are not read as records');
});

test('the page of a coder holds nothing of another coder\'s assessment, of a consensus or of a legacy record, though the answers held them all', async () => {
  const secret = 'Quokka-7f3a9c';
  const said = {type: 'risk_of_bias', status: 'recorded', judgement: 'high', rationale: 'the other coder\'s reason ' + secret};
  const others = [
    record({record_id: 'x9', reviewer_id: 'li', study_id: 'Wang 2019', result_links: [{result_id: 25, effect_version_id: '2'}],
      source: {report_id: 'PMC3', locator: 'p. 9'}, domains: {...record().domains, 'randomization process': said},
      overall: {status: 'recorded', judgement: 'high', rationale: secret}}),
    {record_id: 'c1', revision: 1, record_kind: 'consensus', reviewer_id: null, consensus_set_id: 'set-1', source_record_ids: ['r1', 'x9'],
      study_id: 'Chen 2021', comparison: 'A vs B', outcome: 'Death', timepoint: '12 months', framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN,
      result_links: [{result_id: 17, effect_version_id: '2'}], source: {report_id: 'PMC1', locator: ''},
      domains: {...record().domains, 'missing outcome data': said}, consensus_rationale: 'agreed on ' + secret,
      overall: {status: 'recorded', judgement: 'some concerns', rationale: 'agreed on ' + secret}}];
  const legacy = [{record_id: 'legacy:9d1f', revision: null, record_kind: 'legacy', reviewer_id: 'owner', study_id: 'Wang 2019',
    comparison: 'A vs B', outcome: 'Death', timepoint: '12 months', framework: 'RoB 2', tool_version: 'unknown', variant: 'unknown',
    result_links: [], source: {report_id: 'PMC3', locator: 'p. 2'}, legacy_record: {reviewer: 'owner'},
    domains: {'randomization process': {judgement: 'low', rationale: 'the owner\'s old reason ' + secret}},
    overall: {status: 'recorded', judgement: 'low', rationale: secret}}];
  const page = await harness({me: CODER, catalog: DATA, records: [record(), ...others], legacy});
  await page.show(TOOL);
  assert.deepEqual(page.tabKeys(), ['mine'], 'a coder has no tab where anyone else\'s assessment would be shown');
  assert.deepEqual(page.rows().map(row => [row.study, row.state]), [['Chen 2021', '第 2 版'], ['Wang 2019', '未评'], ['Li 2020', '未评']],
    'Wang 2019 is not assessed as far as this page shows, though another coder assessed it');
  assert.equal(heldOn(page.host).includes(secret), false, 'nothing on the card holds the word');
  assert.equal(keptIn(page.storage).includes(secret), false, 'nothing kept in the browser storage holds the word');
  /* Every form this page can open: the revision of the coder's own assessment, and a new one for the
     study the other coder assessed. */
  await page.click(page.byId('anTeamRobAct-0-edit'));
  assert.equal(page.control('rationale:randomization process').value, 'because', 'the coder\'s own words');
  assert.equal(heldOn(page.byId('anTeamRobForm')).includes(secret), false, 'the form of the coder\'s own revision holds nothing of the consensus made from it');
  await page.click(page.byId('anTeamRobCancel'));
  await page.click(page.byId('anTeamRobAct-1-start'));
  assert.equal(page.byId('anTeamRobAct-1-clash'), null, 'the other coder\'s assessment is no clash for this coder');
  assert.deepEqual(page.control('source').querySelectorAll('option').map(option => option.textContent), ['请选择', 'Wang report (PMC3)']);
  assert.equal(heldOn(page.byId('anTeamRobForm')).includes(secret), false, 'the new form holds nothing of the other coder\'s assessment');
  await page.fill('tool', toolKey(MAPPINGS[2]));
  await page.fill('rationale:randomization process', 'typed by zhang');
  assert.equal(JSON.stringify([...page.storage.values()]).includes(secret), false, 'the draft of this coder holds nothing of anyone else\'s');
  /* The card left and come back to, the language changed, the role of someone in the team changed:
     each time the page asks again, and each time nothing of the others reaches it. */
  await page.show('studies');
  await page.show(TOOL);
  page.fire('reviewflow:language-changed');
  page.fire('reviewflow:team-role-changed');
  await flush();
  assert.equal(heldOn(page.host).includes(secret), false);
  assert.equal(keptIn(page.storage).includes(secret), false);
  assert.deepEqual(page.tabKeys(), ['mine']);
  assert.deepEqual(askedOfAdjudicator(page.calls), [], 'the page of a coder asks nothing of the chart, the consensus, the sensitivity analysis or the saved analyses');
  const routes = [...new Set(page.calls.filter(url => url.includes(RECORDS)).map(url => url.slice(url.indexOf(RECORDS) + RECORDS.length).replace(/\?.*$/, '')))].sort();
  assert.deepEqual(routes, ['', '/catalog'], 'the catalog and the list of the records, nothing else of the review');
});

test('the card asks the catalog and the list of the records and nothing of the routes of the adjudicator, whoever asks and whatever is done on the card', async () => {
  /* A coder through the whole of the coder's ways: record, revise, update the links to the current
     version, read the list again after a conflict. */
  const coder = await harness({me: CODER, catalog: DATA, records: [record({result_links: [{result_id: 17, effect_version_id: '1'}]})]});
  await coder.show(TOOL);
  await coder.click(coder.byId('anTeamRobAct-0-relink'));
  await fillNew(coder, 1);
  await coder.click(coder.byId('anTeamRobSave'));
  await coder.click(coder.byId('anTeamRobAct-1-edit'));
  await coder.fill('rationale:randomization process', 'changed');
  await coder.click(coder.byId('anTeamRobSave'));
  coder.served.records[0].revision = 9;
  await coder.click(coder.byId('anTeamRobAct-0-edit'));
  await coder.fill('rationale:randomization process', 'typed');
  await coder.click(coder.byId('anTeamRobSave'));
  assert.equal(coder.formNote(), '该评估已在其他位置修改，请重新载入。重新载入');
  await coder.click(coder.byId('anTeamRobFormStatusReload'));
  await coder.show('studies');
  await coder.show(TOOL);
  assert.deepEqual(coder.writes.map(write => write.method), ['PATCH', 'POST', 'PATCH', 'PATCH'], 'the coder\'s ways were gone');
  assert.deepEqual(askedOfAdjudicator(coder.calls), []);
  /* The adjudicator: every tab on the card, and the card left and come back to. The progress and
     the comparison are made of the list of the records alone. */
  const adjudicator = await harness({me: {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true}, catalog: DATA});
  await adjudicator.show(TOOL);
  for (const key of VIEW) await adjudicator.click(adjudicator.byId('anTeamRobTab-' + key));
  adjudicator.fire('reviewflow:language-changed');
  await adjudicator.show('studies');
  await adjudicator.show(TOOL);
  assert.deepEqual(adjudicator.tabKeys(), VIEW);
  assert.deepEqual(adjudicator.calls.filter(url => url.includes(RECORDS)).map(url => url.slice(url.indexOf(RECORDS) + RECORDS.length)),
    ['/catalog', '', '/runs?limit=20', '/catalog', '', '/runs?limit=20'],
    'the adjudicator\'s card is asked the catalog and the list of the records, which the progress and the comparison are made of, and the saved analyses when the tab of the sensitivity analysis (here: of the export, after coming back) is drawn; the chart, the consensus and the analysis itself are asked only when asked for');
});

test('a draft is kept for its own account: on the same browser storage, another account is shown nothing of it', async () => {
  const storage = new Map();
  const secret = 'Quokka-7f3a9c';
  const zhang = await harness({me: CODER, catalog: DATA, storage});
  await zhang.show(TOOL);
  await zhang.click(zhang.byId('anTeamRobAct-1-start'));
  await zhang.fill('tool', toolKey(MAPPINGS[2]));
  await zhang.fill('rationale:randomization process', 'typed by zhang ' + secret);
  assert.deepEqual(zhang.drafts(), [DRAFT_KEY], 'kept under the task and the account of the one who typed it');
  /* Another account of the team on the same tab of the same browser. */
  const li = await harness({me: {user_id: 9, username: 'li', is_owner: false, can_submit: true, can_reconcile: false}, catalog: DATA, storage});
  await li.show(TOOL);
  assert.equal(li.byId('anTeamRobForm').hidden, true, 'no form is put back for another account');
  assert.equal(li.mineNote(), '', 'and nothing is said of a draft');
  assert.equal(heldOn(li.host).includes(secret), false, 'nothing on the card of the other account holds the word');
  assert.deepEqual(li.rows().map(row => [row.study, row.state]), [['Chen 2021', '未评'], ['Wang 2019', '未评'], ['Li 2020', '未评']]);
  await li.click(li.byId('anTeamRobAct-1-start'));
  assert.equal(heldOn(li.byId('anTeamRobForm')).includes(secret), false, 'a form the other account opens is empty');
  assert.equal(li.control('rationale:randomization process'), null, 'no tool was chosen for it');
  assert.deepEqual(li.drafts(), [DRAFT_KEY], 'the draft of the first account is where it was: kept, not shown to the other');
  /* Back as the first account: the draft is put back on screen. */
  const again = await harness({me: CODER, catalog: DATA, storage});
  await again.show(TOOL);
  assert.equal(again.control('rationale:randomization process')?.value, 'typed by zhang ' + secret);
});

/* ---------- the progress of the review and the comparison side by side ---------- */
const ADJUDICATOR = {user_id: 8, username: 'li', is_owner: false, can_submit: false, can_reconcile: true};
const OWNER_ASSESSOR = {user_id: 1, username: 'owner', is_owner: true, can_submit: true, can_reconcile: true};
const scopeOf = scope => ({comparison: scope.comparison, outcome: scope.outcome, timepoint: scope.timepoint});
const inStratum = (stratum, over = {}) => ({...scopeOf(stratum), ...over});
const say = translateFrom(dictionary(), 'zh');
const zhOf = key => say(key);
const TOOL_NAME = ['RoB 2', '2019-08-22', zhOf('robTeam.variant_assignment')].join(' · ');
/* A third result scope of the catalog, with a study whose consensus is current and one whose
   consensus is behind its assessments. */
const THIRD_SCOPE = {comparison: 'A vs B', outcome: 'Pain', timepoint: '3 months', results: [version(51, 'Done 2019', 1, 'MD', true), version(52, 'Stale 2020', 1, 'MD', true)]};
const PROGRESS_DATA = {mappings: MAPPINGS, strata: [SCOPE, OTHER_SCOPE, THIRD_SCOPE], required_assessors: 2,
  assessors: [{user_id: 7, username: 'zhang'}, {user_id: 8, username: 'li'}],
  studies: [...STUDIES.filter(study => study.study_id !== 'Zhao 2018'),
    {study_id: 'Done 2019', label: 'Done study', reports: [{report_id: 'PMC6', title: ''}]},
    {study_id: 'Stale 2020', label: 'Stale study', reports: [{report_id: 'PMC7', title: ''}]}]};
const byLi = (over = {}) => record({record_id: 'li-' + (over.study_id || 'Chen 2021'), reviewer_id: 'li', created_by: 'li', updated_by: 'li', ...over});
const ZHAO = inStratum(OTHER_SCOPE, {study_id: 'Zhao 2018', result_links: [{result_id: 40, effect_version_id: '1'}]});
const THIRD = inStratum(THIRD_SCOPE, {result_links: [{result_id: 51, effect_version_id: '1'}]});
const THIRD_STALE = inStratum(THIRD_SCOPE, {result_links: [{result_id: 52, effect_version_id: '1'}]});
const OLD = {comparison: 'C vs D', outcome: 'Death', timepoint: '12 months', result_links: [{result_id: 60, effect_version_id: '1'}]};
/* One consensus made of two assessments as they were when it was recorded. */
const consensusOf = (record_id, study_id, sources, over = {}) => ({record_id, revision: 1, record_kind: 'consensus', reviewer_id: null,
  reconciled_by: 'li', consensus_set_id: 'set-' + record_id, consensus_rationale: 'agreed',
  study_id, ...scopeOf(sources[0]), framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN,
  result_links: sources[0].result_links, source_record_ids: sources.map(row => row.record_id), source_assessments: sources,
  source: {...sources[0].source}, domains: sources[0].domains, overall: sources[0].overall, updated_at: '2026-12-16T01:00:00+00:00', ...over});
const doneZhang = record({record_id: 'z-done', study_id: 'Done 2019', ...THIRD, result_links: [{result_id: 51, effect_version_id: '1'}]});
const doneLi = byLi({study_id: 'Done 2019', ...THIRD});
const staleLi = byLi({study_id: 'Stale 2020', ...THIRD_STALE});
/* The assessment of Stale 2020 as the consensus found it, and as it is now (revised once more). */
const staleThen = record({record_id: 'z-stale', study_id: 'Stale 2020', revision: 2, ...THIRD_STALE});
const staleNow = record({record_id: 'z-stale', study_id: 'Stale 2020', revision: 3, ...THIRD_STALE});
/* Every record of the task, in the state the adjudicator is answered them. */
const PROGRESS_RECORDS = [
  /* Chen 2021: two people, one tool, the same result versions: ready; they differ on one domain. */
  record(), byLi({domains: {...record().domains, 'measurement of outcome': {type: 'risk_of_bias', status: 'recorded', judgement: 'high', rationale: 'the outcome was self-reported'}}}),
  /* Li 2020: zhang only. */
  record({record_id: 'z-li', study_id: 'Li 2020', result_links: [{result_id: 31, effect_version_id: '1'}]}),
  /* Zhao 2018: two people who link different result versions. */
  record({record_id: 'z-zhao', ...ZHAO}), byLi({study_id: 'Zhao 2018', ...ZHAO, result_links: [{result_id: 40, effect_version_id: '2'}]}),
  /* Done 2019: a consensus that matches its sources. Stale 2020: zhang revised after the consensus. */
  doneZhang, doneLi, consensusOf('c-done', 'Done 2019', [doneZhang, doneLi]),
  staleNow, staleLi, consensusOf('c-stale', 'Stale 2020', [staleThen, staleLi]),
  /* Old 2017, in a result scope the catalog no longer lists: two people with two tools. */
  record({record_id: 'z-old', study_id: 'Old 2017', ...OLD}),
  byLi({record_id: 'li-old', study_id: 'Old 2017', ...OLD, framework: 'QUADAS-2', tool_version: '2011', variant: 'standard',
    domains: Object.fromEntries(QUADAS_KEYS.map(key => [key, {type: key.startsWith('applicability') ? 'applicability' : 'risk_of_bias', status: 'recorded', judgement: 'low', rationale: 'plausible'}])),
    overall: null}),
];

test('the progress: a row per study in each result scope, with everyone\'s assessments, the consensus, and one of five states', () => {
  const f = purePage();
  const view = plain(f.progressOf(PROGRESS_DATA, {records: PROGRESS_RECORDS}, 2));
  assert.deepEqual(view.assessors, ['zhang', 'li']);
  assert.deepEqual(view.rows.map(row => [row.study_id, row.state, row.apart, row.people]),
    [['Chen 2021', 'ready', null, 2], ['Wang 2019', 'waiting', null, 0], ['Li 2020', 'waiting', null, 1], ['Zhao 2018', 'blocked', 'version', 2],
      ['Done 2019', 'done', null, 2], ['Stale 2020', 'stale', null, 2], ['Old 2017', 'blocked', 'tool', 2]],
    'a row per study with a result in each scope of the catalog, then one per study assessed in a scope it no longer lists');
  assert.deepEqual(view.summary, {total: 7, done: 1, ready: 1, waiting: 2}, 'the four numbers of the summary line');
  const chen = view.rows[0];
  assert.deepEqual(chen.assessments.map(row => row.record_id), ['r1', 'li-Chen 2021']);
  assert.equal(chen.consensus, null);
  assert.deepEqual(chen.tool, {framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN});
  assert.equal(view.rows[1].tool, null, 'nothing assessed: no tool');
  assert.equal(view.rows[4].consensus.record_id, 'c-done');
  assert.deepEqual(view.rows[5].changed.map(item => [item.snapshot.record_id, item.snapshot.revision, item.now.revision]), [['z-stale', 2, 3]],
    'the assessment revised after the consensus was recorded');
  /* The newest consensus of a row is the one that counts; an assessor the catalog does not name is a column all the same. */
  const newer = consensusOf('c-newer', 'Done 2019', [doneZhang, doneLi], {revision: 2, updated_at: '2026-12-16T02:00:00+00:00'});
  const wang = record({record_id: 'w', reviewer_id: 'wang', study_id: 'Wang 2019', result_links: [{result_id: 25, effect_version_id: '2'}]});
  const more = plain(f.progressOf(PROGRESS_DATA, {records: [...PROGRESS_RECORDS, newer, wang]}, 2));
  assert.equal(more.rows.filter(row => row.study_id === 'Done 2019')[0].consensus.record_id, 'c-newer');
  assert.deepEqual(more.assessors, ['zhang', 'li', 'wang']);
  assert.equal(more.rows.filter(row => row.study_id === 'Wang 2019')[0].state, 'waiting');
  /* Too few people is said before anything else: one person with two tools waits, two people with two tools cannot be compared. */
  const alone = record({record_id: 'z-old2', study_id: 'Old 2017', ...OLD, framework: 'QUADAS-2', tool_version: '2011', variant: 'standard', overall: null});
  assert.equal(plain(f.progressOf(PROGRESS_DATA, {records: [alone]}, 2)).rows.at(-1).state, 'waiting');
  assert.deepEqual(plain(f.progressOf(null, {records: []}, 2)).summary, {total: 0, done: 0, ready: 0, waiting: 0});
});

test('the comparison: a line per assessment domain with everyone\'s judgement and reason; a line differs only when the judgements recorded are not the same', () => {
  const f = purePage();
  const row = plain(f.progressOf(PROGRESS_DATA, {records: PROGRESS_RECORDS}, 2)).rows[0];
  const side = plain(f.comparisonOf(row, MAPPINGS[2]));
  assert.deepEqual(side.columns.map(column => [column.record_id, column.reviewer_id]), [['li-Chen 2021', 'li'], ['r1', 'zhang']], 'the assessors in the order of their names');
  assert.deepEqual(side.lines.map(line => [line.key, line.differs]),
    [...ROB2_KEYS.map(key => [key, key === 'measurement of outcome']), ['overall', false]], 'five domains, the overall judgement last, one line differs');
  assert.equal(side.differing, 1);
  assert.equal(side.lines[0].label, zhOf('randomization process'), 'the name of the domain in the language of the page');
  assert.equal(side.lines.at(-1).label, '总体判定', 'the words of the personal tool for the overall judgement');
  assert.deepEqual(side.lines[3].cells, [{judgement: 'high', rationale: 'the outcome was self-reported'}, {judgement: 'low', rationale: 'because'}]);
  assert.deepEqual(side.lines[0].cells.map(cell => cell.judgement), ['low', 'low']);
  /* Two people who judged alike do not differ, whoever else left the domain blank. */
  const blank = record({record_id: 'w', reviewer_id: 'wang', domains: {...record().domains, 'randomization process': {type: 'risk_of_bias', status: 'not_recorded', rationale: 'not sure'}}});
  const three = plain(f.comparisonOf({...row, assessments: [...row.assessments, blank]}, MAPPINGS[2]));
  assert.equal(three.lines[0].differs, false);
  assert.deepEqual(three.lines[0].cells[1], {judgement: '', rationale: 'not sure'}, 'what was typed without a judgement is shown, unjudged');
  assert.deepEqual(three.lines[0].cells.map(cell => cell.judgement), ['low', '', 'low']);
  /* One assessment: nothing to compare, so no line differs. Two tools: every domain either named. */
  const alone = plain(f.comparisonOf({...row, assessments: [row.assessments[0]]}, MAPPINGS[2]));
  assert.equal(alone.columns.length, 1);
  assert.equal(alone.lines.some(line => line.differs), false);
  const old = plain(f.progressOf(PROGRESS_DATA, {records: PROGRESS_RECORDS}, 2)).rows.at(-1);
  const twoTools = plain(f.comparisonOf(old, MAPPINGS[2]));
  assert.deepEqual(twoTools.lines.map(line => line.key), [...ROB2_KEYS, ...QUADAS_KEYS.filter(key => !ROB2_KEYS.includes(key)), 'overall']);
  assert.equal(twoTools.lines.at(-1).cells[0], null, 'QUADAS-2 has no overall judgement');
  assert.deepEqual(twoTools.lines.at(-1).cells[1], {judgement: 'low', rationale: 'fine'}, 'the other tool has one');
  /* QUADAS-2 alone has no line for the overall judgement; a tool the catalog no longer knows still has its domains. */
  const quadasOnly = plain(f.comparisonOf({...row, assessments: [PROGRESS_RECORDS.at(-1)]}, {domains: [{key: 'patient selection'}], overall_supported: false}));
  assert.deepEqual(quadasOnly.lines.map(line => line.key), [...QUADAS_KEYS]);
  assert.deepEqual([f.toneOf('low'), f.toneOf('some concerns'), f.toneOf('moderate'), f.toneOf('high'), f.toneOf('critical'), f.toneOf('unclear'), f.toneOf('no information')],
    ['low', 'mid', 'mid', 'high', 'high', '', '']);
  assert.equal(f.linksOf(record()), f.linksOf(record({result_links: [{result_id: 17, effect_version_id: 2}]})), 'the version of a link is compared as text');
  assert.deepEqual(plain(f.changedSince(consensusOf('c', 'X', [record(), record({record_id: 'r2', reviewer_id: 'li'})]), [record({revision: 3}), record({record_id: 'r2', reviewer_id: 'li'})]))
    .map(item => [item.snapshot.record_id, item.now?.revision ?? null]), [['r1', 3]]);
});

/* The rows of the progress as the card shows them: the state, the words of the cells, and what a cell says on hover. */
const progressRows = page => page.host.querySelector('#anTeamRobOverview').querySelector('tbody').querySelectorAll('tr')
  .map(row => ({state: row.dataset.anTeamState, cells: row.querySelectorAll('td').map(cell => cell.textContent),
    titles: row.querySelectorAll('td').map(cell => cell.getAttribute('title'))}));
/* The lines of the comparison as the card shows them. */
/* The classes of an element of the small page as a list. */
const classesOf = node => ' ' + node.className + ' ';
/* The lines of the comparison as the card shows them (none when there is no table: asked for the
   lines that differ and there are none). */
const compareLines = page => {
  const body = page.host.querySelector('#anTeamRobCompare').querySelector('tbody');
  return body ? body.querySelectorAll('tr')
    .map(row => ({differs: classesOf(row).includes(' an-team-rob-diff '), cells: row.children.filter(child => ['th', 'td'].includes(child.tag)).map(cell => cell.textContent)})) : [];
};
const compareHead = page => page.host.querySelector('#anTeamRobCompare').querySelector('thead').querySelectorAll('th').map(cell => cell.textContent);
const picked = async (page, index) => {
  const pick = page.byId('anTeamRobComparePick');
  pick.value = pick.querySelectorAll('option')[index].value;
  await pick.dispatchEvent({type: 'change'});
  await flush();
};
const chooseOnlyDiff = async (page, on) => {
  const box = page.byId('anTeamRobOnlyDiff');
  box.checked = on;
  await box.dispatchEvent({type: 'change'});
  await flush();
};
const selectedTab = page => page.host.querySelector('#anTeamRobTabs').children.filter(tab => tab.getAttribute('aria-selected') === 'true').map(tab => tab.dataset.anTeamTab);

test('the adjudicator sees the progress: the summary line, a row per study, a column per assessor, and the state of each row; the way to the comparison is on every row', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  assert.deepEqual(page.tabKeys()[0], 'overview', 'the progress is the first tab of the adjudicator');
  assert.equal(page.byId('anTeamRobSummary').textContent, '共 7 个研究范围，已达成共识 1 个，可核对 1 个，评估未完成 2 个。');
  assert.deepEqual(page.host.querySelector('#anTeamRobOverview').querySelectorAll('th').map(cell => cell.textContent),
    ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本', 'zhang', 'li', '共识', '状态', '操作']);
  const rows = progressRows(page);
  assert.deepEqual(rows.map(row => row.state), ['ready', 'waiting', 'waiting', 'blocked', 'done', 'stale', 'blocked']);
  assert.deepEqual(rows.map(row => row.cells[6]), ['可核对', '待完成评估（0/2）', '待完成评估（1/2）', '无法核对（工具或结果版本不同）', '已达成共识', '评估已变更，需更新共识', '无法核对（工具或结果版本不同）'],
    'the five states of a row, each in its own words');
  assert.deepEqual(rows[0].cells.slice(0, 6), ['Chen 2021', 'A vs B · Death · 12 months', TOOL_NAME, '已评', '已评', '—']);
  assert.deepEqual(rows[0].titles.slice(3, 5), ['第 2 版', '第 2 版'], 'what revision each assessor is at is said on the cell');
  assert.deepEqual(rows[1].cells.slice(0, 6), ['Wang 2019', 'A vs B · Death · 12 months', '—', '未评', '未评', '—']);
  assert.deepEqual(rows[4].cells.slice(3, 5), ['已评', '已评']);
  assert.equal(rows[4].cells[5], '第 1 版', 'the revision of the consensus');
  assert.equal(rows[6].cells[0], 'Old 2017', 'a study assessed in a result scope the catalog no longer lists is a row all the same');
  const buttons = page.host.querySelector('#anTeamRobOverview').querySelectorAll('button');
  assert.deepEqual(buttons.filter(button => button.id.startsWith('anTeamRobCompare-')).map(button => button.textContent), Array(7).fill('并排核对'));
  /* The way to a consensus on every row: grey, with the reason said, when it cannot be recorded; for
     a row that has one, the way to revise it. */
  assert.deepEqual(buttons.filter(button => button.id.startsWith('anTeamRobRecord-')).map(button => [button.textContent, button.disabled, button.title]),
    [['记录共识', false, ''], ['记录共识', true, '记录共识至少需要两位不同评估者的评估，当前有 0 份。'], ['记录共识', true, '记录共识至少需要两位不同评估者的评估，当前有 1 份。'],
     ['记录共识', true, '各份评估关联的结果版本不同，无法记录共识。请各评估者先将关联结果更新至同一版本。'], ['修改共识', false, ''], ['修改共识', false, ''],
     ['记录共识', true, '各份评估使用的工具不同，无法记录共识。请各评估者先协商确定统一的评估工具。']]);
  /* Nothing of the owner who is an assessor: no way to ask for everyone's assessments. */
  assert.equal(page.byId('anTeamRobShowAll').hidden, true);
  assert.equal(page.byId('anTeamRobOwnerHint').hidden, true);
  /* The way to the comparison of a row opens the tab of the comparison on that row. */
  await page.click(page.byId('anTeamRobCompare-4'));
  assert.deepEqual(selectedTab(page), ['compare']);
  assert.match(page.byId('anTeamRobComparePick').querySelectorAll('option').map(option => option.textContent)[page.byId('anTeamRobComparePick').querySelectorAll('option').findIndex(option => option.value === page.byId('anTeamRobComparePick').value)],
    /^Done study · A vs B · Pain · 3 months · RoB 2 · 2019-08-22 · 分配效应$/);
  /* Back on the progress: nothing new was asked of the review. */
  const asked = page.calls.length;
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.equal(page.byId('anTeamRobSummary').textContent, '共 7 个研究范围，已达成共识 1 个，可核对 1 个，评估未完成 2 个。');
  assert.equal(page.calls.length, asked, 'the progress and the comparison are made of what the card already holds');
  assert.deepEqual(askedOfAdjudicator(page.calls), []);
});

/* The chips of a judgement of one tone in the comparison. */
const chips = (page, tone) => page.host.querySelector('#anTeamRobCompare').querySelectorAll('span')
  .filter(node => classesOf(node).includes(' an-team-rob-judgement ') && classesOf(node).includes(' t-' + tone + ' ')).map(node => node.textContent);

test('the comparison of one row: every assessor side by side, the judgement in the words of the review with the reason under it, the lines that differ marked, and only those on request', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobCompare-0'));
  assert.deepEqual(compareHead(page), ['评估域', 'li', 'zhang', '是否一致']);
  let lines = compareLines(page);
  assert.equal(lines.length, 6, 'five domains and the overall judgement');
  assert.deepEqual(lines.map(line => line.differs), [false, false, false, true, false, false]);
  assert.deepEqual(lines[0].cells, [zhOf('randomization process'), '低because', '低because', '一致']);
  assert.deepEqual(lines[3].cells, [zhOf('measurement of outcome'), '高the outcome was self-reported', '低because', '不一致']);
  assert.deepEqual(chips(page, 'high'), ['高']);
  assert.deepEqual(chips(page, 'low'), Array(11).fill('低'), 'the words of the review for the judgements, never the English of the personal tool');
  assert.equal(page.byId('anTeamRobOnlyDiff').checked, false);
  assert.equal(page.byId('anTeamRobCompareStatus').textContent, '');
  /* Only the lines that differ. */
  await chooseOnlyDiff(page, true);
  lines = compareLines(page);
  assert.deepEqual(lines.map(line => line.cells[0]), [zhOf('measurement of outcome')]);
  assert.equal(page.byId('anTeamRobOnlyDiff').checked, true, 'the box stays as it was chosen while the tab is drawn again');
  await chooseOnlyDiff(page, false);
  assert.equal(compareLines(page).length, 6);
  /* The rows on offer: those with an assessment or a consensus, in the order of the progress. */
  const offered = page.byId('anTeamRobComparePick').querySelectorAll('option').map(option => option.textContent.slice(0, option.textContent.indexOf(' · ')));
  assert.deepEqual(offered, ['Chen 2021', 'Li 2020', 'Zhao 2018', 'Done study', 'Stale study', 'Old 2017']);
  /* A row whose two assessments agree on everything: asked for the lines that differ, the table is empty and that is said. */
  await picked(page, 3);
  assert.equal(compareLines(page).some(line => line.differs), false);
  assert.equal(page.byId('anTeamRobOnlyDiff').checked, false, 'another row: shown whole again');
  await chooseOnlyDiff(page, true);
  assert.deepEqual(compareLines(page), []);
  assert.equal(page.byId('anTeamRobCompareStatus').textContent, '一致');
  /* One assessor: one column, no column of agreement, and the number of assessments that are needed. */
  await picked(page, 1);
  assert.deepEqual(compareHead(page), ['评估域', 'zhang']);
  assert.equal(compareLines(page).length, 6);
  assert.equal(page.byId('anTeamRobCompareStatus').textContent, '');
  assert.match(page.host.querySelector('#anTeamRobCompare').textContent, /记录共识至少需要两位不同评估者的评估，当前有 1 份。/);
  /* Assessments that cannot be compared, and a consensus behind its assessments: said under the table. */
  await picked(page, 2);
  assert.deepEqual(compareHead(page), ['评估域', 'li', 'zhang', '是否一致']);
  assert.match(page.host.querySelector('#anTeamRobCompare').textContent, /各份评估关联的结果版本不同，无法记录共识。请各评估者先将关联结果更新至同一版本。/);
  await picked(page, 4);
  assert.match(page.host.querySelector('#anTeamRobCompare').textContent, /记录共识后，该评估已更新。当前为第 3 版，共识引用的是第 2 版。请重新核对并修改共识。/);
  /* Two tools: every domain either assessment names, the overall judgement last (QUADAS-2 gives none, the other does). */
  await picked(page, 5);
  assert.equal(compareLines(page).length, 5 + 7 + 1);
  assert.deepEqual(compareLines(page).at(-1).cells, [zhOf('robEditor.overall'), '', '低fine', '一致'], 'the one whose tool is QUADAS-2 has no overall judgement; the other has one');
  assert.match(page.host.querySelector('#anTeamRobCompare').textContent, /各份评估使用的工具不同，无法记录共识。/);
});

test('the owner who is an assessor is shown the owner\'s own assessments in the progress and the comparison until the owner asks for everyone\'s; the card left and come back to folds them again', async () => {
  const own = record({record_id: 'ow', reviewer_id: 'owner', created_by: 'owner', updated_by: 'owner', study_id: 'Wang 2019', result_links: [{result_id: 25, effect_version_id: '2'}]});
  const page = await harness({ownerRole: 'coder', me: OWNER_ASSESSOR, catalog: PROGRESS_DATA, records: [...PROGRESS_RECORDS, own]});
  await page.show(TOOL);
  assert.deepEqual(page.tabKeys(), ['mine', ...VIEW]);
  assert.equal(page.byId('anTeamRobOwnerHint').hidden, false);
  assert.equal(page.byId('anTeamRobShowAll').hidden, false, 'the way to ask for everyone\'s assessments');
  assert.equal(page.byId('anTeamRobShowAll').textContent, '查看所有人的评估');
  /* Folded: the owner's own column only, and the progress as if the owner had assessed alone (a scope
     nobody of the owner's assessed in is a row all the same; the scope only others assessed in is not). */
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.deepEqual(page.host.querySelector('#anTeamRobOverview').querySelectorAll('th').map(cell => cell.textContent).slice(3, 4), ['owner']);
  assert.equal(page.byId('anTeamRobSummary').textContent, '共 6 个研究范围，已达成共识 0 个，可核对 0 个，评估未完成 6 个。', 'no consensus, nothing ready: the others\' assessments are not counted');
  const foldedRows = progressRows(page);
  assert.deepEqual(foldedRows.map(row => [row.cells[0], row.state]), [['Chen 2021', 'waiting'], ['Wang 2019', 'waiting'], ['Li 2020', 'waiting'],
    ['Zhao 2018', 'waiting'], ['Done study', 'waiting'], ['Stale study', 'waiting']]);
  assert.deepEqual(foldedRows[1].cells.slice(3, 5), ['已评', '—'], 'the owner\'s own assessment is the one shown');
  assert.deepEqual(foldedRows[0].cells.slice(3, 5), ['未评', '—']);
  await page.click(page.byId('anTeamRobCompare-1'));
  assert.deepEqual(compareHead(page), ['评估域', 'owner'], 'the comparison shows the owner\'s own assessment only');
  assert.equal(page.byId('anTeamRobComparePick').querySelectorAll('option').length, 1, 'only the row the owner assessed is on offer');
  await page.click(page.byId('anTeamRobTab-overview'));
  /* Everyone's: the columns of the other assessors, their cells, and the states that follow. */
  await page.click(page.byId('anTeamRobShowAll'));
  assert.equal(page.byId('anTeamRobShowAll').hidden, true, 'asked once is enough while the card is on screen');
  assert.equal(page.byId('anTeamRobOwnerHint').hidden, false, 'the reason stays said');
  assert.deepEqual(page.host.querySelector('#anTeamRobOverview').querySelectorAll('th').map(cell => cell.textContent).slice(3, 6), ['zhang', 'li', 'owner']);
  assert.equal(page.byId('anTeamRobSummary').textContent, '共 7 个研究范围，已达成共识 1 个，可核对 1 个，评估未完成 2 个。');
  assert.deepEqual(progressRows(page).map(row => row.state), ['ready', 'waiting', 'waiting', 'blocked', 'done', 'stale', 'blocked']);
  assert.deepEqual(progressRows(page)[0].cells.slice(3, 6), ['已评', '已评', '未评']);
  /* The card left and come back to: folded again. */
  await page.show('studies');
  await page.show(TOOL);
  assert.equal(page.byId('anTeamRobShowAll').hidden, false);
  assert.deepEqual(selectedTab(page), ['overview'], 'the tab on screen stays');
  assert.deepEqual(page.host.querySelector('#anTeamRobOverview').querySelectorAll('th').map(cell => cell.textContent).slice(3, 4), ['owner']);
  /* The owner without the role of an assessor is shown everyone's from the start. */
  const plainOwner = await harness({ownerRole: null, me: {...OWNER_ASSESSOR, can_submit: false}, catalog: PROGRESS_DATA, records: [...PROGRESS_RECORDS, own]});
  await plainOwner.show(TOOL);
  assert.equal(plainOwner.byId('anTeamRobShowAll').hidden, true);
  assert.equal(plainOwner.byId('anTeamRobOwnerHint').hidden, true);
  assert.deepEqual(plainOwner.host.querySelector('#anTeamRobOverview').querySelectorAll('th').map(cell => cell.textContent).slice(3, 6), ['zhang', 'li', 'owner']);
  /* An assessment the owner records on the owner's own tab is in the progress at once, without the
     list being asked again. */
  const fresh = await harness({ownerRole: 'coder', me: OWNER_ASSESSOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await fresh.show(TOOL);
  await fillNew(fresh, 1);
  const lists = () => fresh.calls.filter(url => url.endsWith(RECORDS)).length, listsBefore = lists();
  await fresh.click(fresh.byId('anTeamRobSave'));
  assert.equal(fresh.writes.length, 1, 'one request records it');
  await fresh.click(fresh.byId('anTeamRobTab-overview'));
  assert.deepEqual(progressRows(fresh)[1].cells.slice(3, 5), ['已评', '—'], 'the assessment just recorded is in the progress');
  assert.equal(progressRows(fresh)[1].state, 'waiting');
  assert.equal(lists() - listsBefore, 1, 'the save itself is the only request that reached the list: it was not asked again for it');
});

test('on an English interface the progress and the comparison speak English', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, language: 'en'});
  await page.show(TOOL);
  assert.equal(page.byId('anTeamRobSummary').textContent, '7 study scopes; 1 with a consensus; 1 ready to compare; 2 still being assessed.');
  assert.deepEqual(page.host.querySelector('#anTeamRobOverview').querySelectorAll('th').map(cell => cell.textContent),
    ['Study', 'Result scope (comparison × outcome × time point)', 'Assessment tool and version', 'zhang', 'li', 'Consensus', 'Status', 'Actions']);
  assert.deepEqual(progressRows(page).map(row => row.cells[6]).slice(0, 3),
    ['Ready to compare', 'Waiting for assessments (0/2)', 'Waiting for assessments (1/2)']);
  await page.click(page.byId('anTeamRobCompare-0'));
  assert.deepEqual(compareHead(page), ['Assessment domain', 'li', 'zhang', 'Agreement']);
  const lines = compareLines(page);
  assert.deepEqual(lines[0].cells.slice(1), ['Lowbecause', 'Lowbecause', 'Same']);
  assert.deepEqual(lines[3].cells.slice(1), ['Highthe outcome was self-reported', 'Lowbecause', 'Differs']);
  assert.equal(page.byId('anTeamRobOnlyDiff').parentElement.textContent, 'Show only differing domains');
});

test('what the progress and the comparison show stays on screen while the review is asked again, and the two controls of the comparison stay as they are when the table below is drawn again; a card that holds nothing of the task yet is emptied as before', async () => {
  /* The answer of the catalog is held from the second time on (the first load is not held). */
  let held = null, asks = 0;
  const hold = url => {
    if (!url.endsWith(CATALOG) || ++asks < 2) return null;
    let release;
    held = {promise: new Promise(resolve => { release = resolve; }), release: () => release()};
    return held;
  };
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, hold});
  await page.show(TOOL);
  const before = page.byId('anTeamRobSummary').textContent;
  /* The core data of the analysis page arrived: the review is asked again, and the answer is held. */
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  assert.equal(page.byId('anTeamRobSummary')?.textContent, before, 'the progress stays on screen while the answer is on its way');
  assert.equal(page.host.querySelector('#anTeamRobOverview').querySelector('tbody').querySelectorAll('tr').length, 7);
  held.release();
  await flush();
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 2, 'the review was asked again');
  assert.equal(page.byId('anTeamRobSummary').textContent, before, 'and is drawn again, the same, once the answer came');
  /* In the comparison, the box and the picker stay as they are: only the part below them is drawn again. */
  await page.click(page.byId('anTeamRobCompare-0'));
  const box = page.byId('anTeamRobOnlyDiff'), pick = page.byId('anTeamRobComparePick');
  const shown = () => page.host.querySelector('#anTeamRobCompareBody').querySelector('tbody').querySelectorAll('tr').length;
  assert.equal(shown(), 6);
  await chooseOnlyDiff(page, true);
  assert.equal(page.byId('anTeamRobOnlyDiff'), box, 'the box is the same node: whatever has the focus on it keeps it');
  assert.equal(page.byId('anTeamRobComparePick'), pick);
  assert.equal(shown(), 1, 'the part below is drawn again');
  await picked(page, 3);
  assert.equal(page.byId('anTeamRobComparePick'), pick, 'the picker is the same node');
  assert.equal(page.byId('anTeamRobOnlyDiff'), box);
  assert.equal(box.checked, false, 'another row: shown whole again');
  /* Asked again while the comparison is on screen (the row whose assessments agree on everything,
     asked for the lines that differ: none, and said): the whole of it stays while the answer is on
     its way; once the answer came the tab is drawn again from what was chosen. */
  await chooseOnlyDiff(page, true);
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  assert.equal(page.byId('anTeamRobOnlyDiff'), box, 'nothing of the comparison was replaced while the answer was on its way');
  assert.equal(page.byId('anTeamRobCompareStatus').textContent, '一致');
  held.release();
  await flush();
  assert.equal(page.byId('anTeamRobOnlyDiff').checked, true);
  assert.equal(page.byId('anTeamRobCompareStatus').textContent, '一致', 'drawn again from what was chosen');
  assert.equal(page.host.querySelector('#anTeamRobCompareBody').querySelector('tbody'), null, 'no table: nothing differs');
  assert.notEqual(page.byId('anTeamRobComparePick'), pick, 'the picker of before gave way to a new one, drawn from what was chosen');
  /* The card left and come back to holds nothing of the task: the panel is emptied while the answer
     is on its way, and nothing of the task left behind is shown. */
  await page.show('studies');
  await page.show(TOOL);
  assert.equal(page.byId('anTeamRobSummary'), null, 'emptied');
  assert.equal(page.status(), '正在载入团队共评…');
  held.release();
  await flush();
  assert.ok(page.byId('anTeamRobComparePick'), 'drawn again once the answer came');
  assert.equal(page.byId('anTeamRobOnlyDiff').checked, false, 'from the start: nothing of what was chosen before is kept');
  assert.equal(shown(), 6);
});

/* ---------- the consensus: recording it and revising it ---------- */
const CONSENSUS = '/api/tasks/t1' + RECORDS + '/consensus';
const KEPT_OUT = ['record_id', 'revision', 'reviewer_id', 'created_by', 'updated_by', 'reconciled_by', 'source_record_ids', 'source_assessments'];
/* The lines of the consensus form: the domain, then what each source's cell says, then the control of the consensus. */
const formLines = page => page.host.querySelector('#anTeamRobConsensus').querySelector('tbody').querySelectorAll('tr')
  .map(row => ({label: row.children[0].textContent, sources: row.children.slice(1, -1).map(cell => cell.textContent), control: row.children.at(-1)}));
/* The rows of the list of the consensus records. */
const consensusRows = page => page.host.querySelector('#anTeamRobConsensus').querySelector('tbody').querySelectorAll('tr')
  .map(row => ({state: row.dataset.anTeamState, cells: row.querySelectorAll('td').map(cell => cell.textContent)}));
const consensusHead = page => page.host.querySelector('#anTeamRobConsensus').querySelectorAll('th').map(cell => cell.textContent);

test('a consensus may be recorded for a row only by an adjudicator, with enough people and with assessments that can be compared; what is said otherwise, and which consensus records are shown', () => {
  const f = purePage(), view = plain(f.progressOf(PROGRESS_DATA, {records: PROGRESS_RECORDS}, 2));
  const [chen, wang, li2020, zhao, done, stale, old] = view.rows;
  const ready = plain(f.recordableOf(chen, true));
  assert.deepEqual([ready.ok, ready.reason, ready.count, ready.sources.map(row => row.reviewer_id)], [true, '', 2, ['li', 'zhang']], 'the sources in the order of the assessors\' names');
  assert.deepEqual([wang, li2020, zhao, old].map(row => { const why = plain(f.recordableOf(row, true)); return [why.ok, why.reason, why.count]; }),
    [[false, 'people', 0], [false, 'people', 1], [false, 'version', 2], [false, 'tool', 2]],
    'too few people is said before anything else; then the tool, then the result versions');
  assert.deepEqual([done, stale].map(row => plain(f.recordableOf(row, true)).ok), [true, true], 'a row that has a consensus can have another');
  assert.deepEqual(plain(f.recordableOf(chen, false)), {ok: false, reason: 'owner', sources: [], count: 2}, 'the owner without the role of an adjudicator cannot');
  assert.deepEqual(plain(f.recordableOf(null, true)), {ok: false, reason: 'people', sources: [], count: 0});
  assert.equal(f.recordBlockOf({reason: 'owner'}), zhOf('robTeam.owner_cannot_record'));
  assert.equal(f.recordBlockOf({reason: 'people', count: 1}), '记录共识至少需要两位不同评估者的评估，当前有 1 份。');
  assert.equal(f.recordBlockOf({reason: 'version'}), zhOf('robTeam.not_comparable'));
  assert.equal(f.recordBlockOf({reason: 'tool'}), zhOf('robTeam.not_comparable_tool'));
  /* The consensus records shown: those of the rows that have one; to the owner whose view is folded,
     only those of the rows the owner did not assess. */
  assert.deepEqual(plain(f.consensusesOf(view, false, 'owner')).map(row => row.consensus.record_id), ['c-done', 'c-stale']);
  assert.deepEqual(plain(f.consensusesOf(view, true, 'zhang')), []);
  assert.deepEqual(plain(f.consensusesOf(view, true, 'wang')).map(row => row.consensus.record_id), ['c-done', 'c-stale']);
});

test('the consensus form: a source as a draft, one source for one domain, what must be filled, and the body that records or revises a consensus', () => {
  const f = purePage(), view = plain(f.progressOf(PROGRESS_DATA, {records: PROGRESS_RECORDS}, 2));
  const [chen, , , , done] = view.rows, mapping = MAPPINGS[2];
  const zhang = chen.assessments.find(row => row.reviewer_id === 'zhang'), li = chen.assessments.find(row => row.reviewer_id === 'li');
  const form = plain(f.consensusFormOf(chen, [li, zhang]));
  assert.deepEqual([form.key, form.editing, form.revision, form.set, form.picked, form.report_id, form.note], [chen.key, null, 0, '', ['li-Chen 2021', 'r1'], '', '']);
  assert.deepEqual([form.domains, form.overall], [{}, {judgement: '', rationale: ''}], 'nothing is judged before the adjudicator judges');
  /* A source as a draft: every domain and the overall judgement, and the report it cites. */
  const draft = plain(f.consensusFormOf(chen, [li, zhang], zhang));
  assert.deepEqual([draft.domains['randomization process'], draft.overall, draft.report_id, draft.locator],
    [{judgement: 'low', rationale: 'because'}, {judgement: 'low', rationale: 'fine'}, 'PMC1', 'p. 5']);
  /* One source for one domain: the judgement and the reason of that source; the other domains are not touched. */
  const used = plain(f.useSource(f.consensusFormOf(chen, [li, zhang]), li, 'measurement of outcome'));
  assert.deepEqual(used.domains['measurement of outcome'], {judgement: 'high', rationale: 'the outcome was self-reported'});
  assert.equal(used.domains['randomization process'], undefined, 'the other domains are not touched');
  assert.deepEqual(plain(f.useSource(f.consensusFormOf(chen, [li, zhang]), zhang, 'overall')).overall, {judgement: 'low', rationale: 'fine'});
  /* What must be filled, in the order the form is laid out (the report comes after the domains). */
  assert.deepEqual(plain(f.consensusMissingOf(form, mapping)),
    [...ROB2_KEYS.flatMap(key => ['cdomain:' + key, 'crationale:' + key]), 'coverall', 'coverall_rationale', 'csource', 'consensus_rationale']);
  assert.deepEqual(plain(f.consensusMissingOf({...form, picked: ['r1']}, mapping)).slice(0, 3), ['csources', 'cdomain:randomization process', 'crationale:randomization process'], 'at least two sources');
  assert.equal(f.consensusComplaintOf('csources', {picked: ['r1']}), '记录共识至少需要两位不同评估者的评估，当前有 1 份。');
  assert.equal(f.consensusComplaintOf('consensus_rationale', form), zhOf('robTeam.consensus_required'));
  assert.equal(f.consensusComplaintOf('coverall', form), say('robEditor.required', zhOf('robEditor.overall')), 'the rest is as for an assessment');
  /* The body: exactly an assessment and the ids of the sources, with nothing the storage assigns. */
  const filled = plain(f.consensusFormOf(chen, [li, zhang], zhang));
  filled.note = '  Agreed on a call; the outcome was self-reported.  ';
  const body = plain(f.consensusBodyOf(filled, mapping, [li, zhang]));
  assert.deepEqual(Object.keys(body), ['assessment', 'source_record_ids']);
  assert.deepEqual(Object.keys(body.assessment).sort(), ['comparison', 'consensus_rationale', 'consensus_set_id', 'domains', 'framework', 'outcome', 'overall',
    'record_kind', 'result_links', 'source', 'study_id', 'timepoint', 'tool_version', 'variant']);
  for (const field of KEPT_OUT) assert.equal(field in body.assessment, false, field + ' is assigned by the storage');
  assert.deepEqual([body.assessment.record_kind, body.assessment.study_id, body.assessment.comparison, body.assessment.outcome, body.assessment.timepoint],
    ['consensus', 'Chen 2021', 'A vs B', 'Death', '12 months']);
  assert.deepEqual([body.assessment.framework, body.assessment.tool_version, body.assessment.variant], ['RoB 2', '2019-08-22', ASSIGN]);
  assert.deepEqual(body.assessment.source, {report_id: 'PMC1', locator: 'p. 5'});
  assert.deepEqual(body.assessment.result_links, [{result_id: 17, effect_version_id: '2'}], 'the versions as text');
  assert.deepEqual(Object.keys(body.assessment.domains), ROB2_KEYS, 'every domain of the mapping is given');
  assert.deepEqual(body.assessment.domains['randomization process'], {status: 'recorded', judgement: 'low', rationale: 'because'});
  assert.deepEqual(body.assessment.overall, {judgement: 'low', rationale: 'fine'});
  assert.equal(body.assessment.consensus_rationale, 'Agreed on a call; the outcome was self-reported.', 'the note is trimmed');
  assert.deepEqual(body.source_record_ids, ['li-Chen 2021', 'r1'], 'the sources of the form, in their order');
  assert.ok(body.assessment.consensus_set_id.startsWith('consensus-'), 'a new consensus names a new set');
  /* A revision: the judgements and the note of the consensus, the set of the consensus and its sources
     in the order the consensus keeps, whatever order the records come in. */
  const editing = plain(f.consensusFormOf(done, done.assessments, done.consensus, done.consensus));
  assert.deepEqual([editing.editing, editing.revision, editing.set, editing.picked, editing.note],
    ['c-done', 1, 'set-c-done', done.consensus.source_record_ids, 'agreed']);
  editing.note = 'agreed again';
  const revised = plain(f.consensusBodyOf(editing, mapping, [done.assessments[1], done.assessments[0]]));
  assert.equal(revised.assessment.consensus_set_id, 'set-c-done');
  assert.deepEqual(revised.source_record_ids, done.consensus.source_record_ids);
  /* QUADAS-2: no overall judgement, every domain of its mapping. */
  const quadas = PROGRESS_RECORDS.at(-1);
  const q = plain(f.consensusBodyOf(plain(f.consensusFormOf({key: 'k'}, [quadas], quadas)), MAPPINGS[0], [quadas]));
  assert.equal(q.assessment.overall, null);
  assert.deepEqual(Object.keys(q.assessment.domains), QUADAS_KEYS);
  assert.equal(q.assessment.source.report_id, 'PMC1');
});

test('the adjudicator records a consensus: the form opens from the way to it, a source serves as a draft, one source fills one domain, what is left empty is marked red and nothing is sent, and the body sent is the contract\'s', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-0'));
  assert.deepEqual(selectedTab(page), ['consensus'], 'the form opens in the tab of the consensus records');
  assert.equal(page.byId('anTeamRobTab-consensus').focused, true, 'the focus is on the tab');
  assert.equal(page.host.querySelector('#anTeamRobConsensus').children[0].textContent, '记录共识');
  assert.deepEqual(page.host.querySelector('#anTeamRobConsensus').querySelectorAll('p').map(node => node.textContent).slice(0, 3),
    ['研究: Chen 2021', '结果范围（比较 × 结局 × 时间点）: A vs B · Death · 12 months', '评估工具和版本: ' + TOOL_NAME]);
  const group = page.control('csources');
  assert.deepEqual(group.querySelectorAll('input').map(box => [box.value, box.checked]), [['li-Chen 2021', true], ['r1', true]], 'every source is kept at first');
  assert.deepEqual(group.querySelectorAll('label').map(line => line.textContent), ['li · 第 2 版', 'zhang · 第 2 版']);
  /* The table sits in the card's own scroll container, which can be focused and is named: the
     analysis page's script gives these only to the tables it wraps itself. */
  const scrollOf = node => { const box = node.querySelectorAll('div').find(item => item.className.includes('rf-table-scroll')); return [box.className, box.tabIndex, box.getAttribute('aria-label'), box.parentElement.className]; };
  assert.deepEqual(scrollOf(page.host.querySelector('#anTeamRobConsensus')), ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动', 'an-team-rob-consensus an-team-rob-form']);
  assert.deepEqual(page.host.querySelector('#anTeamRobConsensus').querySelectorAll('button').filter(b => b.id.startsWith('anTeamRobBase-')).map(b => b.textContent),
    ['以「li」的评估为底稿', '以「zhang」的评估为底稿']);
  assert.deepEqual(consensusHead(page).slice(0, 4), ['评估域', 'li', 'zhang', '共识 *']);
  const lines = formLines(page);
  assert.equal(lines.length, 6, 'five domains and the overall judgement');
  assert.equal(lines[3].label, zhOf('measurement of outcome'));
  assert.deepEqual(lines[3].sources, ['高the outcome was self-reported采用此评估', '低because采用此评估'],
    'each source: its judgement in the words of the review, its reason, and the way to take it');
  assert.equal(page.control('cdomain:randomization process').value, '', 'nothing is judged before the adjudicator judges');
  assert.equal(page.control('consensus_rationale').value, '');
  /* Save with everything left empty: every empty field is marked red, the first is said and gets the
     focus, and nothing is sent. */
  await page.click(page.byId('anTeamRobConsensusSave'));
  assert.deepEqual(page.writes, []);
  assert.deepEqual(page.invalid(), [...ROB2_KEYS.flatMap(key => ['cdomain:' + key, 'crationale:' + key]), 'coverall', 'coverall_rationale', 'csource', 'consensus_rationale'],
    'every empty field is marked red (read in the order of the page)');
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, '请选择「randomization process」的判定。', 'the first empty control of the form as it is laid out is said');
  assert.equal(page.control('cdomain:randomization process').focused, true, 'and has the focus');
  /* A source as a draft. */
  await page.click(page.byId('anTeamRobBase-1'));
  assert.deepEqual(ROB2_KEYS.map(key => page.control('cdomain:' + key).value), ROB2_KEYS.map(() => 'low'));
  assert.deepEqual(ROB2_KEYS.map(key => page.control('crationale:' + key).value), ROB2_KEYS.map(() => 'because'));
  assert.deepEqual([page.control('coverall').value, page.control('coverall_rationale').value, page.control('csource').value], ['low', 'fine', 'PMC1']);
  assert.deepEqual(page.invalid(), ['consensus_rationale'], 'the marks go with what was filled; the note is still to be written');
  /* One source for one domain: the controls are filled where they are (they are the same nodes). */
  const select = page.control('cdomain:measurement of outcome'), use = page.byId('anTeamRobUse-3-0');
  await page.click(use);
  assert.deepEqual([select.value, page.control('crationale:measurement of outcome').value], ['high', 'the outcome was self-reported']);
  assert.equal(page.control('cdomain:measurement of outcome'), select, 'the control is the same node');
  assert.equal(page.byId('anTeamRobUse-3-0'), use, 'the button is the same node');
  assert.equal(page.control('cdomain:randomization process').value, 'low', 'the other domains are not touched');
  /* The note must be written. */
  await page.click(page.byId('anTeamRobConsensusSave'));
  assert.deepEqual(page.writes, [], 'nothing is sent without the note');
  assert.deepEqual(page.invalid(), ['consensus_rationale']);
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, '请填写共识说明。');
  await page.fill('consensus_rationale', 'Agreed on a call.');
  await page.click(page.byId('anTeamRobConsensusSave'));
  assert.equal(page.writes.length, 1, 'one request records it');
  const sent = page.writes[0];
  assert.deepEqual([sent.method, sent.url], ['POST', CONSENSUS]);
  assert.deepEqual(Object.keys(sent.body), ['assessment', 'source_record_ids']);
  assert.equal(sent.body.assessment.domains['measurement of outcome'].judgement, 'high');
  assert.equal(sent.body.assessment.consensus_rationale, 'Agreed on a call.');
  assert.deepEqual(sent.body.source_record_ids, ['li-Chen 2021', 'r1']);
  /* The list of the consensus records shows it, and the progress says the row is settled. */
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, '共识已保存（第 1 版）。');
  assert.equal(page.byId('anTeamRobConsensus-0-revise').focused, true, 'the focus comes back to the row of the consensus in the list');
  assert.deepEqual(consensusHead(page), ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本', '来源评估', '共识', '状态', '操作']);
  assert.deepEqual(scrollOf(page.host.querySelector('#anTeamRobConsensus')), ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动', 'an-team-rob-consensus'],
    'the list too sits in a scroll container that can be focused and is named');
  const listed = consensusRows(page);
  assert.deepEqual(listed.map(row => row.state), ['done', 'done', 'stale']);
  assert.deepEqual([listed[0].cells[0].replace(/li · .*$/, ''), listed[0].cells[3], listed[0].cells[4], listed[0].cells[5]],
    ['Chen 2021', 'li（第 2 版）、zhang（第 2 版）', '第 1 版Agreed on a call.', '已达成共识'], 'who assessed, the revision, the note, the state');
  const saved = page.served.records.find(row => row.record_kind === 'consensus' && row.study_id === 'Chen 2021');
  assert.ok(listed[0].cells[0].startsWith('Chen 2021li · ' + FULL_WHEN_OF(saved.updated_at)), 'who reconciled and when, in the machine\'s own time zone: ' + listed[0].cells[0]);
  assert.equal(listed[2].cells[5], '评估已变更，需更新共识记录共识后，该评估已更新。当前为第 3 版，共识引用的是第 2 版。请重新核对并修改共识。', 'a consensus behind its assessments is said, with the revision');
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.deepEqual(progressRows(page).map(row => [row.state, row.cells[5], row.cells.at(-1)]).slice(0, 1), [['done', '第 1 版', '并排核对修改共识']]);
  assert.equal(page.byId('anTeamRobSummary').textContent, '共 7 个研究范围，已达成共识 2 个，可核对 0 个，评估未完成 2 个。');
});

test('the way to a consensus is grey, with the reason said, when there are too few people or the assessments cannot be compared, and for the owner who is not an adjudicator; nothing opens', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  for (const index of [1, 2, 3, 6]) {
    const button = page.byId('anTeamRobRecord-' + index);
    assert.equal(button.disabled, true, 'the way to a consensus of row ' + index);
    button.dispatchEvent({type: 'click'});
    await flush();
  }
  assert.deepEqual(selectedTab(page), ['overview'], 'no form opened');
  /* The same from the comparison of the row on screen. */
  await page.click(page.byId('anTeamRobCompare-2'));
  assert.deepEqual([page.byId('anTeamRobRecord').disabled, page.byId('anTeamRobRecord').title], [true, '记录共识至少需要两位不同评估者的评估，当前有 1 份。']);
  await picked(page, 2);
  assert.deepEqual([page.byId('anTeamRobRecord').disabled, page.byId('anTeamRobRecord').title], [true, zhOf('robTeam.not_comparable')]);
  await picked(page, 5);
  assert.deepEqual([page.byId('anTeamRobRecord').disabled, page.byId('anTeamRobRecord').title], [true, zhOf('robTeam.not_comparable_tool')]);
  await picked(page, 0);
  assert.deepEqual([page.byId('anTeamRobRecord').disabled, page.byId('anTeamRobRecord').title], [false, ''], 'a row that can be recorded');
  /* The owner without the role of an adjudicator: every way is grey, and the reason is said under the table. */
  const owner = await harness({ownerRole: null, me: {...OWNER_ASSESSOR, can_submit: false}, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await owner.show(TOOL);
  assert.deepEqual(owner.host.querySelector('#anTeamRobOverview').querySelectorAll('button').filter(b => b.id.startsWith('anTeamRobRecord-')).map(b => [b.disabled, b.title]),
    Array(7).fill([true, zhOf('robTeam.owner_cannot_record')]));
  assert.equal(owner.byId('anTeamRobRecordWhy').textContent, zhOf('robTeam.owner_cannot_record'));
  owner.byId('anTeamRobRecord-0').dispatchEvent({type: 'click'});
  await flush();
  assert.deepEqual(selectedTab(owner), ['overview'], 'no form opened for the owner');
  await owner.click(owner.byId('anTeamRobTab-compare'));
  assert.deepEqual([owner.byId('anTeamRobRecord').disabled, owner.byId('anTeamRobRecord').title], [true, zhOf('robTeam.owner_cannot_record')]);
  await owner.click(owner.byId('anTeamRobTab-consensus'));
  assert.deepEqual(owner.host.querySelector('#anTeamRobConsensus').querySelectorAll('button').filter(b => b.id.endsWith('-revise')).map(b => [b.disabled, b.title]),
    Array(2).fill([true, zhOf('robTeam.owner_cannot_record')]), 'the consensus records cannot be revised by the owner');
  assert.equal(owner.byId('anTeamRobRecordWhy').textContent, zhOf('robTeam.owner_cannot_record'));
  /* The owner with the role of an adjudicator records all the same. */
  const chief = await harness({ownerRole: 'reconciler', me: {...OWNER_ASSESSOR, can_submit: false}, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await chief.show(TOOL);
  assert.equal(chief.byId('anTeamRobRecord-0').disabled, false);
  await chief.click(chief.byId('anTeamRobRecord-0'));
  assert.deepEqual(selectedTab(chief), ['consensus']);
  assert.ok(chief.control('consensus_rationale'), 'the form is on screen');
});

test('a consensus is revised from the list: the form comes with its judgements, its note and its own sources in their order, and the revision is saved as the next one; a conflict offers to read again; what was not saved is given up only on the owner\'s word', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-4'));
  assert.deepEqual(selectedTab(page), ['consensus']);
  assert.equal(page.host.querySelector('#anTeamRobConsensus').children[0].textContent, '修改共识 · 第 1 版');
  const group = page.control('csources');
  assert.deepEqual(group.querySelectorAll('input'), [], 'the sources of a revision cannot be chosen');
  assert.deepEqual(group.querySelectorAll('label').map(line => line.textContent), ['zhang · 第 2 版', 'li · 第 2 版'], 'the sources of the consensus as they are now, in their order');
  assert.deepEqual(consensusHead(page).slice(0, 3), ['评估域', 'zhang', 'li']);
  assert.deepEqual([page.control('cdomain:randomization process').value, page.control('crationale:randomization process').value, page.control('coverall').value,
    page.control('consensus_rationale').value, page.control('csource').value], ['low', 'because', 'low', 'agreed', 'PMC1']);
  assert.equal(page.byId('anTeamRobBase-0').textContent, '以「zhang」的评估为底稿', 'a source can still serve as a draft');
  await page.fill('coverall_rationale', 'fine after revision');
  await page.fill('consensus_rationale', 'agreed again');
  await page.click(page.byId('anTeamRobConsensusSave'));
  const sent = page.writes[0];
  assert.deepEqual([sent.method, sent.url], ['PATCH', CONSENSUS + '/c-done?expected_revision=1']);
  assert.deepEqual(Object.keys(sent.body), ['assessment', 'source_record_ids']);
  assert.equal(sent.body.assessment.consensus_set_id, 'set-c-done');
  assert.deepEqual(sent.body.source_record_ids, ['z-done', 'li-Done 2019'], 'the sources of the consensus, in their order');
  assert.equal(sent.body.assessment.overall.rationale, 'fine after revision');
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, '共识已保存（第 2 版）。');
  assert.deepEqual(consensusRows(page).map(row => row.cells[4]), ['第 2 版agreed again', '第 1 版agreed']);
  /* A revision that met a consensus changed elsewhere: said, with the way to read the records again;
     the form then shows the consensus as it is now. */
  await page.click(page.byId('anTeamRobConsensus-0-revise'));
  page.served.records.find(row => row.record_id === 'c-done').revision = 5;
  await page.fill('consensus_rationale', 'typed over a revision that moved on');
  await page.click(page.byId('anTeamRobConsensusSave'));
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, '该评估已在其他位置修改，请重新载入。重新载入');
  await page.click(page.byId('anTeamRobConsensusReload'));
  assert.deepEqual(page.effects.confirms.map(asked => asked.title), ['robTeam.discard_draft'], 'what was typed is given up for the record as it is now only on the owner\'s word');
  assert.equal(page.host.querySelector('#anTeamRobConsensus').children[0].textContent, '修改共识 · 第 5 版');
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, zhOf('robEditor.editing'));
  assert.equal(page.byId('anTeamRobTab-consensus').focused, true, 'the focus is on the tab of the form after the reload, not lost to the page');
  /* What was not saved is given up only on the owner's word: another tab waits for it. */
  await page.fill('consensus_rationale', 'half typed');
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.deepEqual(selectedTab(page), ['overview'], 'the owner said yes: the tab changes and the form is given up');
  assert.equal(page.effects.confirms.length, 2);
  await page.click(page.byId('anTeamRobTab-consensus'));
  assert.ok(page.host.querySelector('#anTeamRobConsensus').querySelector('table'), 'the list is back, not the form');
  const stubborn = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, answer: () => false});
  await stubborn.show(TOOL);
  await stubborn.click(stubborn.byId('anTeamRobRecord-4'));
  await stubborn.fill('consensus_rationale', 'half typed');
  await stubborn.click(stubborn.byId('anTeamRobTab-overview'));
  assert.deepEqual(selectedTab(stubborn), ['consensus'], 'the owner said no: the form stays');
  assert.equal(stubborn.control('consensus_rationale').value, 'half typed');
  assert.equal(stubborn.effects.confirms.length, 1);
  /* Still unsaved: asked again, and the form stays. */
  await stubborn.click(stubborn.byId('anTeamRobTab-overview'));
  assert.deepEqual([stubborn.effects.confirms.length, ...selectedTab(stubborn)], [2, 'consensus']);
  /* What was typed and put back as it was is nothing typed: another tab is gone to without a word. */
  await stubborn.fill('consensus_rationale', 'agreed');
  await stubborn.click(stubborn.byId('anTeamRobTab-overview'));
  assert.equal(stubborn.effects.confirms.length, 2, 'nothing is unsaved any more: no word was asked');
  assert.deepEqual(selectedTab(stubborn), ['overview']);
  /* Cancel closes the form without a word when nothing was typed, and the focus is on the tab. */
  await page.click(page.byId('anTeamRobConsensus-1-revise'));
  assert.equal(page.host.querySelector('#anTeamRobConsensus').children[0].textContent, '修改共识 · 第 1 版', 'the form of the stale consensus');
  await page.click(page.byId('anTeamRobConsensusCancel'));
  assert.ok(page.host.querySelector('#anTeamRobConsensus').querySelector('table'), 'the list is back');
  assert.equal(page.byId('anTeamRobTab-consensus').focused, true);
  assert.equal(page.effects.confirms.length, 2, 'nothing was typed: no word was asked');
  /* The owner says no to the reload: what was typed stays, and the conflict is still said. */
  const keptBack = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, answer: () => false});
  await keptBack.show(TOOL);
  await keptBack.click(keptBack.byId('anTeamRobRecord-4'));
  keptBack.served.records.find(row => row.record_id === 'c-done').revision = 5;
  await keptBack.fill('consensus_rationale', 'typed over a revision that moved on');
  await keptBack.click(keptBack.byId('anTeamRobConsensusSave'));
  assert.equal(keptBack.byId('anTeamRobConsensusStatus').textContent, '该评估已在其他位置修改，请重新载入。重新载入');
  await keptBack.click(keptBack.byId('anTeamRobConsensusReload'));
  assert.equal(keptBack.host.querySelector('#anTeamRobConsensus').children[0].textContent, '修改共识 · 第 1 版', 'the form was not replaced');
  assert.equal(keptBack.control('consensus_rationale').value, 'typed over a revision that moved on', 'what was typed stays');
  assert.equal(keptBack.byId('anTeamRobConsensusStatus').textContent, '该评估已在其他位置修改，请重新载入。重新载入');
  assert.equal(keptBack.effects.confirms.length, 1);
});

test('the page of a coder asks nothing of the consensus, whatever is done on it, and has no way to it', async () => {
  const coder = await harness({me: CODER, catalog: DATA, records: [record()], storage: new Map()});
  await coder.show(TOOL);
  for (const tab of coder.tabKeys()) await coder.click(coder.byId('anTeamRobTab-' + tab));
  await coder.click(coder.byId('anTeamRobAct-0-edit'));
  await coder.fill('rationale:randomization process', 'typed');
  await coder.click(coder.byId('anTeamRobSave'));
  await fillNew(coder, 1);
  await coder.click(coder.byId('anTeamRobSave'));
  coder.fire('reviewflow:analysis-core-loaded', {});
  coder.fire('reviewflow:language-changed');
  await coder.show('studies');
  await coder.show(TOOL);
  assert.deepEqual(coder.tabKeys(), ['mine']);
  for (const id of ['anTeamRobRecord', 'anTeamRobConsensus', 'anTeamRobConsensusSave', 'anTeamRobTab-consensus']) assert.equal(coder.byId(id), null, id);
  assert.equal(coder.host.querySelector('[data-an-team-field="consensus_rationale"]'), null);
  assert.equal(coder.calls.some(url => url.includes('/consensus')), false, 'the route of the consensus was never asked');
  assert.deepEqual(askedOfAdjudicator(coder.calls), []);
  assert.deepEqual(coder.writes.map(write => write.method), ['PATCH', 'POST'], 'only the coder\'s own saves');
});

test('on an English interface the way to a consensus and its form speak English', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, language: 'en'});
  await page.show(TOOL);
  assert.equal(page.byId('anTeamRobRecord-0').textContent, 'Record consensus');
  assert.equal(page.byId('anTeamRobRecord-1').title, 'Assessments from at least two different people are needed; there are 0.');
  await page.click(page.byId('anTeamRobTab-consensus'));
  assert.deepEqual(consensusHead(page), ['Study', 'Result scope (comparison × outcome × time point)', 'Assessment tool and version', 'Source assessments', 'Consensus', 'Status', 'Actions']);
  assert.equal(page.byId('anTeamRobConsensus-0-revise').textContent, 'Revise consensus');
  await page.click(page.byId('anTeamRobTab-overview'));
  await page.click(page.byId('anTeamRobRecord-0'));
  assert.equal(page.host.querySelector('#anTeamRobConsensus').children[0].textContent, 'Record consensus');
  assert.deepEqual(page.host.querySelector('#anTeamRobConsensus').querySelectorAll('button').filter(b => b.id.startsWith('anTeamRobBase-')).map(b => b.textContent),
    ['Start from the assessment by li', 'Start from the assessment by zhang']);
  assert.equal(page.byId('anTeamRobUse-0-0').textContent, 'Use this one');
  assert.equal(page.control('consensus_rationale').parentElement.textContent, 'Consensus note (say how it was agreed) *');
  await page.click(page.byId('anTeamRobConsensusSave'));
  assert.equal(page.byId('anTeamRobConsensusStatus').textContent, 'Choose a judgment for randomization process.', 'the first empty control as the form is laid out');
  await page.fill('crationale:randomization process', 'x');
  await page.click(page.byId('anTeamRobConsensusCancel'));
  assert.equal(page.byId('anTeamRobConsensusNothing'), null, 'a consensus record is there: no empty sentence');
});

/* ---------- the chart ---------- */
/* A result scope with four studies: two with a consensus of one set, one without any, one whose
   consensus is linked to a version that is no longer current. */
const CHART_THIRD = {...THIRD_SCOPE, results: [...THIRD_SCOPE.results, version(53, 'Late 2021', 1, 'MD', true), version(54, 'Old 2022', 1, 'MD', false), version(54, 'Old 2022', 2, 'MD', true)]};
const CHART_DATA = {...PROGRESS_DATA, strata: [CHART_THIRD, SCOPE, OTHER_SCOPE],
  studies: [...PROGRESS_DATA.studies, {study_id: 'Late 2021', label: 'Late study', reports: []}, {study_id: 'Old 2022', label: 'Old study', reports: []}]};
const ROB2_TOOL = {framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN};
const QUADAS_TOOL = {framework: 'QUADAS-2', tool_version: '2011', variant: 'standard'};
const SET = 'consensus-RoB 2.2019-08-22.' + ASSIGN;
const cellOf = (judgement, rationale) => ({type: 'risk_of_bias', status: 'recorded', judgement, rationale});
const oldThen = record({record_id: 'z-old22', study_id: 'Old 2022', ...inStratum(CHART_THIRD), result_links: [{result_id: 54, effect_version_id: '1'}]});
const oldLi = byLi({record_id: 'li-old22', study_id: 'Old 2022', ...inStratum(CHART_THIRD), result_links: [{result_id: 54, effect_version_id: '1'}]});
/* Every record of the task as the chart tests see them: the assessments of the progress data, the
   consensuses of the third result scope all in one set, an assessment of the owner's behind its
   result version, and one of zhang's made with a variant the catalog does not know. */
const CHART_RECORDS = [...PROGRESS_RECORDS.filter(item => item.record_kind !== 'consensus'),
  consensusOf('c-done', 'Done 2019', [doneZhang, doneLi], {consensus_set_id: SET}),
  consensusOf('c-stale', 'Stale 2020', [staleThen, staleLi], {consensus_set_id: SET,
    domains: {...staleThen.domains, 'missing outcome data': cellOf('high', 'many dropped out')},
    overall: {status: 'recorded', judgement: 'some concerns', rationale: 'one domain is high'}}),
  oldThen, oldLi, consensusOf('c-old', 'Old 2022', [oldThen, oldLi], {consensus_set_id: SET}),
  record({record_id: 'o-odd', reviewer_id: 'owner', created_by: 'owner', updated_by: 'owner', study_id: 'Old 2022', ...inStratum(CHART_THIRD),
    result_links: [{result_id: 54, effect_version_id: '1'}]}),
  record({record_id: 'z-odd', study_id: 'Stale 2020', ...inStratum(CHART_THIRD), variant: 'unknown_variant', mapping_status: 'unknown_variant', mapping_id: null,
    result_links: [{result_id: 52, effect_version_id: '1'}]})];
const CHART_LEGACY = [{record_id: 'legacy-1', record_kind: 'legacy', reviewer_id: 'owner', study_id: 'Done 2019', framework: 'RoB 2',
  tool_version: '2019-08-22', variant: ASSIGN, mapping_id: null, mapping_status: 'unmapped', result_links: []}];
const chartBody = (scope, tool, whose, unit) => ({result_refs: scope.results.filter(item => item.is_current).map(item => ({result_id: item.result_id, effect_version_id: item.effect_version_id})),
  framework: tool.framework, tool_version: tool.tool_version, variant: tool.variant, selector: whose, statistical_unit: unit});

test('the chart is asked for with the exact current results of one result scope, one tool, whose judgements and the unit of a row; every consensus made with one tool belongs to one set', () => {
  const f = purePage();
  assert.equal(f.consensusSetId(ROB2_TOOL), SET);
  const scopes = plain(f.chartScopes(CHART_DATA));
  assert.deepEqual(scopes.map(item => [item.key, item.refs]), [
    [scopeKeyOf(CHART_THIRD), [{result_id: 51, effect_version_id: 1}, {result_id: 52, effect_version_id: 1}, {result_id: 53, effect_version_id: 1}, {result_id: 54, effect_version_id: 2}]],
    [scopeKeyOf(SCOPE), [{result_id: 17, effect_version_id: 2}, {result_id: 18, effect_version_id: 1}, {result_id: 25, effect_version_id: 2}, {result_id: 31, effect_version_id: 1}]],
    [scopeKeyOf(OTHER_SCOPE), [{result_id: 40, effect_version_id: 1}]]], 'the current version of every result of the scope, as integers');
  assert.deepEqual(plain(f.chartScopes({strata: [{comparison: 'x', outcome: 'y', timepoint: 'z', results: [version(9, 'S', 1, 'MD', false)]}]})), [], 'a scope without a current result is no choice');
  assert.deepEqual(plain(f.chartTools(CHART_RECORDS)).map(toolKey), [toolKey(QUADAS_TOOL), toolKey(ROB2_TOOL), toolKey({framework: 'RoB 2', tool_version: '2019-08-22', variant: 'unknown_variant'})],
    'every tool of the task, legacy records aside, in the order of their names, a tool the catalog does not know included');
  assert.deepEqual(plain(f.chartWhos(CHART_RECORDS, ROB2_TOOL)), [{kind: 'consensus', value: SET}, {kind: 'reviewer', value: 'li'}, {kind: 'reviewer', value: 'owner'}, {kind: 'reviewer', value: 'zhang'}],
    'the consensus by the name of its set, then every assessor');
  assert.deepEqual(plain(f.chartWhos([{...record(), record_kind: 'consensus', consensus_set_id: 'set-a'}, {...record(), record_kind: 'consensus', consensus_set_id: 'set-b'}], ROB2_TOOL)).filter(item => item.kind === 'consensus'),
    [{kind: 'consensus', value: 'set-a'}, {kind: 'consensus', value: 'set-b'}], 'sets that exist are named as their records name them, one choice each');
  assert.deepEqual(plain(f.chartWhos([], ROB2_TOOL)), [{kind: 'consensus', value: SET}], 'no consensus yet: the set the page will name');
  assert.deepEqual(plain(f.chartBodyOf(scopes[2], ROB2_TOOL, {kind: 'consensus', value: SET}, 'study')),
    {result_refs: [{result_id: 40, effect_version_id: 1}], framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN,
      selector: {kind: 'consensus', consensus_set_id: SET}, statistical_unit: 'study'});
  assert.deepEqual(plain(f.chartBodyOf(scopes[2], QUADAS_TOOL, {kind: 'reviewer', value: 'li'}, 'assessment_record')).selector, {kind: 'reviewer', reviewer_id: 'li'});
  /* The robvis import table and the chart data carry the scope and the tool in their names. */
  assert.equal(f.robvisFileNameOf(scopes[0].scope, ROB2_TOOL), 'robvis-A-vs-B-Pain-3-months-RoB-2-2019-08-22.csv');
  assert.equal(f.chartFileNameOf(scopes[0].scope, QUADAS_TOOL), 'chart-A-vs-B-Pain-3-months-QUADAS-2-2011.json');
});

test('what the chart shows from one answer of the chart route: the rows judged, those left out with why, the records that could not be placed, the counts per domain, the robvis import table and what robvis would not take', () => {
  const f = purePage();
  const answer = chartAnswer({body: chartBody(CHART_THIRD, ROB2_TOOL, {kind: 'consensus', consensus_set_id: SET}, 'study'), catalog: CHART_DATA, records: CHART_RECORDS, legacy: CHART_LEGACY, writes: []});
  const view = plain(f.chartOf(answer, MAPPINGS[2]));
  assert.deepEqual([view.judged.map(row => row.study_id), view.left, view.pending, view.hasOverall, view.unit],
    [['Done 2019', 'Stale 2020'], [{study_id: 'Late 2021', reason: 'none'}, {study_id: 'Old 2022', reason: 'none'}], [{study_id: 'Old 2022', record_id: 'c-old', reason: 'version'}], true, 'study'],
    'a study without a consensus is left out (one whose consensus is behind its result version as well), and that consensus could not be placed');
  assert.deepEqual(view.columns.map(column => column.key), ROB2_KEYS);
  assert.deepEqual(view.lines.map(line => [line.key, line.parts.map(part => part.count), line.none, line.total]),
    [...ROB2_KEYS.map(key => [key, key === 'missing outcome data' ? [1, 0, 1] : [2, 0, 0], 2, 4]), ['overall', [1, 1, 0], 2, 4]], 'every domain and the overall judgement, in the order of the tool, with what was not judged last, as the server counted');
  /* The robvis import table: the columns of the exchange format, one row per study on screen, in the words of robvis; the study left out is not written. */
  assert.equal(f.robvisCsvOf(answer),
    'Study,D1,D2,D3,D4,D5,Overall\r\nDone 2019,Low,Low,Low,Low,Low,Low\r\nStale 2020,Low,Low,High,Low,Low,Some concerns\r\n');
  assert.deepEqual(plain(f.robvisLimitsOf(answer)), [], 'robvis takes it as it is');
  /* QUADAS-2: the applicability columns follow the risk-of-bias ones, there is no overall judgement; a
     name with a comma or a quote is quoted. */
  const quadas = {rows: [{record_id: 'q1', assessment_status: 'recorded', study_id: 'X, "the first"', domains: {}, overall: null}, {record_id: 'q2', assessment_status: 'recorded', study_id: 'Y\nline', domains: {}, overall: null}],
    selection: {statistical_unit: 'study'}, mapping: {overall_supported: false},
    robvis_interchange: {risk_of_bias: {columns: [{key: 'Study'}, {key: 'D1'}, {key: 'D2'}, {key: 'D3'}, {key: 'D4'}],
      rows: [{Study: 'X, "the first"', D1: 'Low', D2: 'High', D3: 'Unclear', D4: 'Low'}, {Study: 'Y\nline', D1: 'Low', D2: 'Low', D3: 'Low', D4: 'Low'}]},
      applicability: {columns: [{key: 'Study', type: 'study'}, {key: 'A1', type: 'applicability'}, {key: 'A2', type: 'applicability'}, {key: 'A3', type: 'applicability'}],
        rows: [{Study: 'X, "the first"', A1: 'Low', A2: 'High', A3: 'Low'}, {Study: 'Y\nline', A1: 'Low', A2: 'Low', A3: 'Low'}]}}};
  assert.equal(f.robvisCsvOf(quadas),
    'Study,D1,D2,D3,D4,A1,A2,A3\r\n"X, ""the first""",Low,High,Unclear,Low,Low,High,Low\r\n"Y\nline",Low,Low,Low,Low,Low,Low,Low\r\n');
  assert.equal(f.robvisCsvOf({}), '', 'no exchange format: nothing to write');
  /* What robvis would not take. (QUADAS-2 has no overall judgement and applicability columns: both are said whenever a row would be written; the three sentences together are pinned in the test after the last one.) */
  assert.deepEqual(plain(f.robvisLimitsOf(quadas)), ['robTeam.robvis_no_overall', 'robTeam.robvis_no_applicability']);
  assert.deepEqual(plain(f.robvisLimitsOf({...quadas, selection: {statistical_unit: 'assessment_record'}})), ['robTeam.robvis_one_row', 'robTeam.robvis_no_overall', 'robTeam.robvis_no_applicability']);
  assert.deepEqual(plain(f.robvisLimitsOf({...quadas, rows: []})), ['robTeam.robvis_nothing'], 'nothing to write: the template is not the question yet');
  const unjudged = {...quadas, rows: [{record_id: 'q1', assessment_status: 'recorded', study_id: 'X', domains: {a: {status: 'not_recorded'}}, overall: null}]};
  assert.deepEqual(plain(f.robvisLimitsOf(unjudged)), ['robTeam.robvis_all_judged', 'robTeam.robvis_no_overall', 'robTeam.robvis_no_applicability']);
  assert.deepEqual(plain(f.robvisLimitsOf({...unjudged, rows: [{record_id: 'q1', assessment_status: 'recorded', study_id: 'X', domains: {a: {status: 'recorded'}}, overall: null}], mapping: {overall_supported: true}})),
    ['robTeam.robvis_overall', 'robTeam.robvis_no_applicability']);
  /* Why a study is not in the table, in the words of the page. */
  assert.deepEqual(['none', 'version', 'legacy', 'mapping', 'unknown_variant'].map(reason => f.pendingLabel({reason}, 'consensus')),
    ['暂无共识', '结果版本不一致', '旧版记录未关联结果', '无法识别工具版本', '无法识别工具版本']);
  assert.equal(f.pendingLabel({reason: 'none'}, 'reviewer'), '暂无该评估者的评估记录');
});

/* What the chart tab shows: the table (the header and, per row, the tone class and the word of each
   cell), the bars (per line: its label, its segments and their counts, the words), what could not be
   charted, the downloads. */
const chartShown = page => {
  const box = page.host.querySelector('#anTeamRobChart');
  const table = box.querySelector('table');
  const cell = node => [node.className.replace('an-team-rob-light ', ''), [...node.children].map(item => item.textContent).join('')];
  const bars = box.querySelector('#anTeamRobChartBars');
  const text = id => box.querySelector('#' + id)?.textContent ?? null;
  const option = id => box.querySelector('#' + id);
  /* The hint that stands last in the body of the tab, a plain hint of its own, until the chart is asked for. */
  const body = box.querySelector('#anTeamRobChartBody');
  const last = body ? body.children[body.children.length - 1] : null;
  const hint = last && !last.id && !/an-team-rob/.test(String(last.className)) ? last.textContent : null;
  return {caption: text('anTeamRobChartCaption'), status: text('anTeamRobChartStatus'), hint,
    head: table ? [...table.querySelector('thead').querySelectorAll('th')].map(th => th.textContent) : null,
    rows: table ? [...table.querySelector('tbody').querySelectorAll('tr')].map(row => [row.children[0].textContent, [...row.querySelectorAll('td')].map(cell)]) : null,
    scroll: table ? [table.parentElement.className, String(table.parentElement.tabIndex), table.parentElement.getAttribute('aria-label')] : null,
    bars: bars ? [...bars.children].map(bar => ({label: bar.children[0].textContent, words: bar.children[2].textContent,
      segments: [...bar.children[1].children].map(segment => [segment.getAttribute('data-an-team-judgement'), segment.getAttribute('data-an-team-count'), segment.className])})) : null,
    pendingTitle: text('anTeamRobChartPendingTitle'), pending: [...(box.querySelector('#anTeamRobChartPending')?.children || [])].map(item => [item.children[0].textContent, [...item.children].slice(1).map(node => node.textContent).join(' · ')]),
    left: text('anTeamRobChartLeft'), limit: text('anTeamRobRobvisLimit'), ambiguous: text('anTeamRobChartAmbiguous'),
    csv: [option('anTeamRobRobvisCsv')?.textContent ?? null, option('anTeamRobRobvisCsv')?.disabled ?? null],
    json: [option('anTeamRobChartJson')?.textContent ?? null, option('anTeamRobChartJson')?.disabled ?? null],
    byRecord: option('anTeamRobChartByRecord')?.textContent ?? null, unit: option('anTeamRobChartUnit').value};
};
const choose = async (page, id, value) => { const pick = page.byId(id); pick.value = value; await pick.dispatchEvent({type: 'change'}); await flush(); };
const CSV_BUTTON = ['下载 robvis 导入表（CSV）', false], JSON_BUTTON = ['下载图表数据（JSON）', false];
const HINT = '请选择结果范围、评估工具和评估来源，然后点击「生成图表」。';
const optionsOf = (page, id) => [...page.byId(id).querySelectorAll('option')].map(option => [option.value, option.textContent]);
const pickRob2 = async page => { await choose(page, 'anTeamRobChartTool', toolKey(ROB2_TOOL)); await flush(); };

test('the adjudicator draws the chart of the consensus and of one assessor: one request with the exact references, the traffic-light table, the bars, what could not be charted and why, the two downloads; a changed choice gives the chart up until it is asked for again', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: CHART_DATA, records: CHART_RECORDS, legacy: CHART_LEGACY});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-chart'));
  assert.deepEqual(selectedTab(page), ['chart']);
  /* Only the tools the catalog knows are offered, by their names; the first scope and the first tool are chosen, with the consensus and one row per study. */
  assert.deepEqual(optionsOf(page, 'anTeamRobChartTool'), [[toolKey(QUADAS_TOOL), 'QUADAS-2 · 2011'], [toolKey(ROB2_TOOL), TOOL_NAME]]);
  assert.deepEqual(['anTeamRobChartScope', 'anTeamRobChartTool', 'anTeamRobChartWhose', 'anTeamRobChartUnit'].map(id => page.byId(id).value),
    [scopeKeyOf(CHART_THIRD), toolKey(QUADAS_TOOL), 'consensus:consensus-QUADAS-2.2011.standard', 'study']);
  await pickRob2(page);
  assert.equal(page.byId('anTeamRobChartWhose').value, 'consensus:' + SET, 'another tool: whose judgements are offered follows the tool');
  assert.deepEqual(optionsOf(page, 'anTeamRobChartWhose'), [['consensus:' + SET, '共识'], ['reviewer:li', 'li'], ['reviewer:owner', 'owner'], ['reviewer:zhang', 'zhang']]);
  assert.deepEqual([...page.byId('anTeamRobChartUnit').querySelectorAll('option')].map(option => option.textContent), ['每项研究一行', '每份评估一行']);
  assert.equal(page.byId('anTeamRobChartGo').textContent, '生成图表');
  assert.equal(chartShown(page).hint, HINT);
  assert.deepEqual(page.writes, [], 'nothing is asked before the chart is asked for');
  await page.click(page.byId('anTeamRobChartGo'));
  assert.deepEqual(page.writes.map(write => [write.method, write.url]), [['POST', LIST + '/chart']]);
  assert.deepEqual(page.writes[0].body, chartBody(CHART_THIRD, ROB2_TOOL, {kind: 'consensus', consensus_set_id: SET}, 'study'),
    'one request: the exact current results of the scope as integers, the tool, the set of the consensus, the unit');
  let shown = chartShown(page);
  assert.deepEqual([shown.caption, shown.status, shown.hint], ['A vs B · Pain · 3 months · ' + TOOL_NAME + ' · 共识', '', null]);
  /* The table: a row per study with a consensus, a column per domain, the overall judgement last; a
     colour and a word in every cell; in the card's own scroll container, which can be focused and is named. */
  assert.deepEqual(shown.head, ['研究', ...ROB2_KEYS.map(zhOf), '总体判定']);
  assert.deepEqual(shown.rows, [
    ['Done study', [...ROB2_KEYS.map(() => ['t-low', '低']), ['t-low', '低']]],
    ['Stale study', [['t-low', '低'], ['t-low', '低'], ['t-high', '高'], ['t-low', '低'], ['t-low', '低'], ['t-mid', '有一些问题']]]]);
  assert.deepEqual(shown.scroll, ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动']);
  /* The bars: a line per domain and the overall judgement; a segment per judgement that has a count;
     the studies without a consensus count as not judged, as the server counted them. */
  assert.equal(shown.bars.length, 6);
  assert.deepEqual([shown.bars[0].label, shown.bars[0].words, shown.bars[0].segments],
    [zhOf(ROB2_KEYS[0]), '低 2 · 有一些问题 0 · 高 0 · 未评 2',
      [['low', '2', 'an-team-rob-segment t-low'], ['not_recorded', '2', 'an-team-rob-segment t-none']]]);
  assert.deepEqual([shown.bars[2].words, shown.bars[5].label, shown.bars[5].words], ['低 1 · 有一些问题 0 · 高 1 · 未评 2', '总体判定', '低 1 · 有一些问题 1 · 高 0 · 未评 2']);
  /* What could not be charted, each with why: the study without a consensus; the study whose only
     consensus is behind its result version, said both ways. */
  assert.deepEqual([shown.left, shown.pendingTitle, shown.pending],
    ['有 2 项研究尚未达成共识，记录共识后方可纳入图表。', '有 3 条记录无法纳入图表', [['Late study', '暂无共识'], ['Old study', '暂无共识 · 结果版本不一致']]]);
  assert.deepEqual([shown.limit, shown.csv, shown.json], [null, CSV_BUTTON, JSON_BUTTON], 'robvis takes the table as it is; both downloads are offered');
  /* Another view: the chart gives way to the hint until it is asked for again. */
  await choose(page, 'anTeamRobChartWhose', 'reviewer:owner');
  assert.deepEqual([chartShown(page).rows, chartShown(page).hint, page.writes.length], [null, HINT, 1]);
  /* The owner as an assessor: an assessment behind its result version and a legacy record, neither of which could be placed; every study is without an assessment in this view. */
  await page.click(page.byId('anTeamRobChartGo'));
  assert.deepEqual(page.writes[1].body.selector, {kind: 'reviewer', reviewer_id: 'owner'});
  shown = chartShown(page);
  assert.deepEqual([shown.rows, shown.caption, shown.bars.length], [null, 'A vs B · Pain · 3 months · ' + TOOL_NAME + ' · owner', 6]);
  assert.deepEqual([shown.left, shown.pendingTitle, shown.pending],
    ['按当前选择，尚有 4 项研究未完成评估。请先补全评估。', '有 6 条记录无法纳入图表',
      [['Done study', '暂无该评估者的评估记录 · 旧版记录未关联结果'], ['Late study', '暂无该评估者的评估记录'], ['Old study', '暂无该评估者的评估记录 · 结果版本不一致'], ['Stale study', '暂无该评估者的评估记录']]]);
  assert.deepEqual([shown.limit, shown.csv], ['当前数据无法直接导入 robvis（暂无可纳入图表的记录）。', ['下载 robvis 导入表（CSV）', true]], 'nothing to import: said, and the robvis table is not offered');
  assert.equal(shown.bars[0].words, '低 0 · 有一些问题 0 · 高 0 · 未评 4');
  assert.equal(shown.bars[5].words, '低 0 · 有一些问题 0 · 高 0 · 未评 4', 'the overall judgement is counted as the server counted it: every row without one');
  /* An assessor with assessments, one made with a tool the catalog does not know, and a consensus behind its version. */
  await choose(page, 'anTeamRobChartWhose', 'reviewer:zhang');
  await page.click(page.byId('anTeamRobChartGo'));
  shown = chartShown(page);
  assert.deepEqual([shown.rows.map(row => row[0]), shown.pending, shown.pendingTitle, shown.left],
    [['Done study', 'Stale study'],
      [['Late study', '暂无该评估者的评估记录'], ['Old study', '暂无该评估者的评估记录 · 结果版本不一致'], ['Stale study', '无法识别工具版本']],
      '有 4 条记录无法纳入图表', '按当前选择，尚有 2 项研究未完成评估。请先补全评估。']);
  assert.deepEqual([shown.bars[0].words, shown.bars[5].words], ['低 2 · 有一些问题 0 · 高 0 · 未评 2', '低 2 · 有一些问题 0 · 高 0 · 未评 2']);
  /* The core data of the analysis page arrive: the chart stays, and the chart itself is not asked again. */
  const asked = page.calls.length;
  page.fire('reviewflow:analysis-core-loaded');
  await flush();
  assert.deepEqual([chartShown(page).rows.map(row => row[0]), page.writes.length], [['Done study', 'Stale study'], 3], 'the chart stays while the review is asked again, and after it');
  assert.ok(page.calls.length > asked, 'the catalog and the records are asked again');
});

test('a study with several assessments in the view: one row per study is refused, the reason and the studies are said, and one row per assessment is offered and drawn; other refusals are said as they come; the owner draws the chart too and the coder has no chart', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: CHART_DATA, records: CHART_RECORDS});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-chart'));
  /* Chen 2021 has two results in the scope and one assessment of zhang's: one row is judged and one is not. */
  await pickRob2(page);
  await choose(page, 'anTeamRobChartScope', scopeKeyOf(SCOPE));
  await choose(page, 'anTeamRobChartWhose', 'reviewer:zhang');
  await page.click(page.byId('anTeamRobChartGo'));
  assert.equal(page.writes[0].body.statistical_unit, 'study');
  let shown = chartShown(page);
  assert.deepEqual([shown.rows, shown.status, shown.ambiguous, shown.byRecord],
    [null, '按当前选择，同一项研究有多份评估，无法按「每项研究一行」生成图表。可改选「每份评估一行」。', '涉及的研究：Chen 2021', '按评估记录生成图表']);
  assert.deepEqual([shown.csv, shown.json, shown.limit], [[null, null], [null, null], null], 'nothing is drawn: no downloads, no word of robvis');
  await page.click(page.byId('anTeamRobChartByRecord'));
  assert.equal(page.writes.length, 2);
  assert.deepEqual([page.writes[1].body.statistical_unit, chartShown(page).unit, page.writes[1].body.result_refs], ['assessment_record', 'assessment_record', page.writes[0].body.result_refs],
    'the chart is asked for again with the same references, one row per assessment, and the control says so');
  shown = chartShown(page);
  assert.deepEqual([shown.rows.map(row => row[0]), shown.rows[0][1].slice(0, 5)], [['Chen 2021 · 第 2 版', 'Li 2020 · 第 2 版'], ROB2_KEYS.map(() => ['t-low', '低'])], 'a row per assessment, with its revision');
  assert.deepEqual([shown.status, shown.ambiguous, shown.left, shown.limit], ['', null, null, '当前数据无法直接导入 robvis（robvis 要求每项研究仅占一行，当前有研究对应多行）。']);
  /* Other refusals: the page's sentence for references of two result scopes, the server's words for anything else. */
  const mixed = await harness({me: ADJUDICATOR, catalog: CHART_DATA, records: CHART_RECORDS, onWrite: () => refusal(400, 'mixed_result_strata', 'Chart one comparison, outcome, and time point at a time')});
  await mixed.show(TOOL);
  await mixed.click(mixed.byId('anTeamRobTab-chart'));
  await mixed.click(mixed.byId('anTeamRobChartGo'));
  assert.deepEqual([chartShown(mixed).status, chartShown(mixed).rows, chartShown(mixed).byRecord], ['每张图表只能包含一个结果范围，即比较、结局和时间点均须相同。', null, null]);
  const broken = await harness({me: ADJUDICATOR, catalog: CHART_DATA, records: CHART_RECORDS, onWrite: () => refusal(503, 'analysis_source_changed', 'The server said this')});
  await broken.show(TOOL);
  await broken.click(broken.byId('anTeamRobTab-chart'));
  await broken.click(broken.byId('anTeamRobChartGo'));
  assert.equal(chartShown(broken).status, 'The server said this');
  /* The owner who is an assessor and not an adjudicator reads everything: the chart is there, whole. */
  const owner = await harness({me: {...OWNER_ASSESSOR, can_reconcile: false}, ownerRole: 'coder', catalog: CHART_DATA, records: CHART_RECORDS});
  await owner.show(TOOL);
  await owner.click(owner.byId('anTeamRobTab-chart'));
  await pickRob2(owner);
  await owner.click(owner.byId('anTeamRobChartGo'));
  assert.deepEqual([chartShown(owner).rows.map(row => row[0]), owner.host.querySelector('#anTeamRobRecordWhy')],
    [['Done study', 'Stale study'], null], 'the table is drawn, and nothing on this tab says the owner cannot do what the tab is for');
  /* The coder: no chart tab, and no request to the chart route. */
  const coder = await harness({me: CODER, catalog: CHART_DATA, records: CHART_RECORDS});
  await coder.show(TOOL);
  assert.deepEqual([coder.tabKeys(), coder.byId('anTeamRobTab-chart'), askedOfAdjudicator(coder.calls), coder.writes.filter(write => write.url.endsWith('/chart'))],
    [['mine'], null, [], []]);
});

test('on an English interface the chart tab speaks English', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: CHART_DATA, records: CHART_RECORDS, language: 'en'});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-chart'));
  assert.deepEqual([page.byId('anTeamRobChartGo').textContent, chartShown(page).hint, [...page.byId('anTeamRobChartUnit').querySelectorAll('option')].map(option => option.textContent)],
    ['Draw the chart', 'Choose the result scope, the tool and whose judgements, then draw the chart.', ['One row per study', 'One row per assessment']]);
  assert.deepEqual(optionsOf(page, 'anTeamRobChartTool'), [[toolKey(QUADAS_TOOL), 'QUADAS-2 · 2011'], [toolKey(ROB2_TOOL), 'RoB 2 · 2019-08-22 · Assignment effect']]);
  await pickRob2(page);
  assert.deepEqual(optionsOf(page, 'anTeamRobChartWhose'), [['consensus:' + SET, 'Consensus'], ['reviewer:li', 'li'], ['reviewer:owner', 'owner'], ['reviewer:zhang', 'zhang']]);
  await page.click(page.byId('anTeamRobChartGo'));
  const shown = chartShown(page);
  assert.equal(shown.caption, 'A vs B · Pain · 3 months · RoB 2 · 2019-08-22 · Assignment effect · Consensus');
  assert.deepEqual(shown.head, ['Study', ...ROB2_KEYS, 'Overall judgment']);
  assert.deepEqual(shown.rows[1][1].slice(2, 3), [['t-high', 'High']]);
  assert.deepEqual([shown.bars[2].words, shown.bars[5].label], ['Low 1 · Some concerns 0 · High 1 · Not assessed 2', 'Overall judgment']);
  assert.deepEqual([shown.left, shown.pendingTitle, shown.pending],
    ['2 studies have no consensus yet; record one before they can be charted.', '3 records cannot be charted',
      [['Late study', 'No consensus yet'], ['Old study', 'No consensus yet · Result version does not match']]]);
  assert.deepEqual([shown.limit, shown.csv, shown.json], [null, ['Download robvis import table (CSV)', false], ['Download chart data (JSON)', false]]);
});

/* ---------- the sensitivity analysis, the saved analyses and the export ---------- */
/* What the tab of the analysis shows: the controls, the result, the saved analyses. */
const sensitivityShown = page => {
  const box = page.host.querySelector('#anTeamRobSensitivity');
  const table = box.querySelector('table');
  const node = id => box.querySelector('#' + id);
  const text = id => node(id)?.textContent ?? null;
  const pick = id => { const select = node(id); return select ? {value: select.value, options: [...select.querySelectorAll('option')].map(option => [option.value, option.textContent])} : null; };
  const run = node('anTeamRobSenRun');
  return {status: text('anTeamRobSensitivityStatus'), studies: text('anTeamRobSensitivityStudies'), caption: text('anTeamRobSensitivityCaption'), viewing: text('anTeamRobSensitivityViewing'),
    head: table ? [...table.querySelector('thead').querySelectorAll('th')].map(th => th.textContent) : null,
    rows: table ? [...table.querySelector('tbody').querySelectorAll('tr')].map(row => [...row.children].map(cell => cell.textContent)) : null,
    scroll: table ? [table.parentElement.className, String(table.parentElement.tabIndex), table.parentElement.getAttribute('aria-label')] : null,
    limit: text('anTeamRobSensitivityLimit'),
    runs: [...(node('anTeamRobRuns')?.querySelector('ul')?.children || [])].map(item => [...item.children].filter(child => typeof child.className === 'string').slice(0, 2).map(child => child.textContent).join(' · ')),
    runButtons: [...(node('anTeamRobRuns')?.querySelectorAll('button') || [])].map(button => [button.id, button.textContent]),
    noRuns: text('anTeamRobNoRuns'),
    why: node('anTeamRobSenWhy')?.textContent ?? null, whyHidden: node('anTeamRobSenWhy')?.hidden ?? null, run: [run?.textContent, run?.disabled, run?.title],
    target: pick('anTeamRobSenTarget'), model: pick('anTeamRobSenModel'), interval: pick('anTeamRobSenInterval'), whose: pick('anTeamRobSenWhose'), tool: pick('anTeamRobSenTool'),
    boxes: [...box.querySelectorAll('[data-an-team-exclude]')].map(input => [input.getAttribute('data-an-team-exclude'), input.checked, input.parentElement.textContent])};
};
/* What the tab of the export shows. */
const exportShown = page => {
  const box = page.host.querySelector('#anTeamRobExport'), select = box.querySelector('#anTeamRobExportRun');
  return {note: box.querySelector('#anTeamRobSofNote')?.textContent ?? null, status: box.querySelector('#anTeamRobExportStatus')?.textContent ?? null,
    run: select ? [select.value, [...select.querySelectorAll('option')].map(option => option.textContent)] : null,
    buttons: [...box.querySelectorAll('button')].map(button => [button.id, button.textContent]), noRuns: box.querySelector('#anTeamRobNoRuns')?.textContent ?? null};
};
/* Tick (or clear) a judgement to exclude, as the one who fills the form would. */
const tick = async (page, word, on = true) => {
  const box = page.host.querySelector('[data-an-team-exclude="' + word + '"]');
  assert.ok(box, 'the box of ' + word);
  box.checked = on;
  await box.dispatchEvent({type: 'change'});
  await flush();
};
/* A result scope with three studies, one result each, each with a consensus in the set and one
   assessment each of zhang's and li's; the second study is judged high (one domain and overall). */
const BETA_AT = 1;
const SENS_SCOPE = {comparison: 'A vs B', outcome: 'Pain', timepoint: '6 months',
  results: [version(61, 'Alpha 2020', 1, 'MD', true), version(62, 'Beta 2021', 1, 'MD', true), version(63, 'Gamma 2022', 1, 'MD', true)]};
const SENS_DATA = {...PROGRESS_DATA, mappings: [MAPPINGS[2]], strata: [SENS_SCOPE], studies: [
  {study_id: 'Alpha 2020', label: 'Alpha study', reports: []}, {study_id: 'Beta 2021', label: 'Beta study', reports: []}, {study_id: 'Gamma 2022', label: 'Gamma study', reports: []}]};
const saidCell = (judgement, rationale) => ({type: 'risk_of_bias', status: 'recorded', judgement, rationale});
const sensAssessed = (record_id, study_id, result_id, who, high) => record({record_id, study_id, ...inStratum(SENS_SCOPE), reviewer_id: who, created_by: who, updated_by: who,
  result_links: [{result_id, effect_version_id: '1'}],
  domains: Object.fromEntries(ROB2_KEYS.map(key => [key, saidCell(high && key === 'missing outcome data' ? 'high' : 'low', 'plausible')])),
  overall: saidCell(high ? 'high' : 'low', 'as the domains')});
const [ALPHA, BETA, GAMMA] = [0, 1, 2].map(at => [
  sensAssessed('z-' + SENS_SCOPE.results[at].study_id.split(' ')[0].toLowerCase(), SENS_SCOPE.results[at].study_id, SENS_SCOPE.results[at].result_id, 'zhang', at === BETA_AT),
  sensAssessed('li-' + SENS_SCOPE.results[at].study_id.split(' ')[0].toLowerCase(), SENS_SCOPE.results[at].study_id, SENS_SCOPE.results[at].result_id, 'li', at === BETA_AT)]);
const SENS_RECORDS = [ALPHA, BETA, GAMMA].flatMap(([zhangs, lis]) => [zhangs, lis]).concat(
  [ALPHA, BETA, GAMMA].map(([zhangs, lis], at) => consensusOf('c-' + ['alpha', 'beta', 'gamma'][at], SENS_SCOPE.results[at].study_id, [zhangs, lis], {consensus_set_id: SET})));
const sensAsk = (over = {}) => ({scope: {comparison: 'A vs B', outcome: 'Pain', timepoint: '6 months', refs: SENS_SCOPE.results.map(item => ({result_id: item.result_id, effect_version_id: 1}))},
  tool: ROB2_TOOL, whose: {kind: 'consensus', value: SET}, target: 'overall', exclude: ['high'], model: 'random', interval: 'normal', ...over});
const RUN_LINES = [['全部研究', '3', '6.2', '[5.974, 6.426]', '—'], ['排除后', '2', '6.2', '[5.923, 6.477]', 'Beta study']];
const RUN_TITLE = '排除「高」· 3 项研究 · 总体 · 随机效应（DerSimonian–Laird） · 正态 95%';

test('the sensitivity analysis is asked for with an exact body; what cannot run is said; a result is two lines; a saved analysis is a row with a line of its own; a refusal is a sentence and the studies concerned; the files have names', () => {
  const f = purePage();
  assert.deepEqual(plain(f.sensitivityTargets(MAPPINGS[2])).map(item => item.key), ['overall', ...ROB2_KEYS], 'the overall judgement first, then every domain of the tool');
  assert.equal(plain(f.sensitivityTargets(MAPPINGS[2]))[0].label, '总体');
  assert.deepEqual(plain(f.sensitivityTargets(MAPPINGS[0])).map(item => item.key), QUADAS_KEYS.slice(0, 4), 'a tool without an overall judgement: its risk-of-bias domains only; the applicability domains are not offered (the server refuses them)');
  assert.deepEqual(plain(f.sensitivityTargets({...MAPPINGS[0], domains: MAPPINGS[0].domains.map(domain => ({...domain, type: 'applicability'}))})), [], 'a tool whose domains are all applicability domains: nothing to exclude on');
  assert.deepEqual([f.judgementsOfTarget(MAPPINGS[2], 'overall'), f.judgementsOfTarget(MAPPINGS[2], ROB2_KEYS[0]), f.judgementsOfTarget(MAPPINGS[0], 'overall'), f.judgementsOfTarget(MAPPINGS[0], QUADAS_KEYS[0])],
    [ROB2, ROB2, [], ['low', 'high', 'unclear']], 'the judgements the target takes; a tool without an overall judgement has none for it');
  assert.deepEqual(plain(f.sensitivityBodyOf(sensAsk())), {result_refs: [{result_id: 61, effect_version_id: 1}, {result_id: 62, effect_version_id: 1}, {result_id: 63, effect_version_id: 1}],
    framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN, selector: {kind: 'consensus', consensus_set_id: SET},
    judgement_target: 'overall', exclude_judgements: ['high'], model: 'random', ci_method: 'normal'}, 'exactly nine keys');
  assert.deepEqual(plain(f.sensitivityBodyOf(sensAsk({whose: {kind: 'reviewer', value: 'zhang'}, exclude: ['some concerns', 'high']})).selector), {kind: 'reviewer', reviewer_id: 'zhang'});
  assert.equal(f.sensitivityBodyOf(sensAsk({exclude: ['some concerns', 'high']})).exclude_judgements.join(), 'high,some concerns', 'the judgements sorted');
  assert.deepEqual([sensAsk({exclude: []}), sensAsk({model: 'fixed', interval: 'hksj'}), sensAsk({model: 'fixed', interval: 'normal'}), sensAsk({model: 'random_reml', interval: 'hksj'})]
    .map(ask => f.sensitivityWhy(ask)), ['robTeam.no_exclusion', 'robTeam.no_hksj_fixed', '', ''], 'nothing to exclude, or the fixed effect model with the modified HKSJ interval: said; anything else runs');
  /* Two lines from an answer: counts, pooled estimate, interval, the studies excluded by their labels. */
  const answer = {result: {all_studies: {n_studies: 3, pooled: 6.2, ci_low: 5.97368, ci_high: 6.42632, excluded_study_ids: []},
    exclusion_sensitivity: {n_studies: 2, pooled: 6.2, ci_low: 5.92281, ci_high: 6.47719, excluded_study_ids: ['Beta 2021']}}};
  const catalog = {strata: [{results: [{study_id: 'Beta 2021'}]}], studies: [{study_id: 'Beta 2021', label: 'Beta study'}]};
  assert.deepEqual(plain(f.resultLines(answer, id => id === 'Beta 2021' ? 'Beta study' : id)).map(line => [line.label, line.studies, line.pooled, line.low, line.high, line.excluded]),
    [['全部研究', 3, '6.2', '5.974', '6.426', '—'], ['排除后', 2, '6.2', '5.923', '6.477', 'Beta study']]);
  assert.deepEqual(plain(f.resultLines({}, id => id))[0], {label: '全部研究', studies: 0, pooled: '—', low: '—', high: '—', excluded: '—'}, 'no answer: dashes');
  /* The rows of the saved analyses and what one says. */
  const listed = {runs: [{run_id: 7, created_at: '2026-12-16T14:02:11+00:00', analysis_type: 'rob_v2_exclusion_sensitivity', framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN,
    selector: {kind: 'consensus', consensus_set_id: SET}, judgement_target: 'overall', exclude_judgements: ['high'], model: 'random', ci_method: 'normal', n_studies: 11},
    {run_id: 6, created_at: 'not a date', framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN, judgement_target: ROB2_KEYS[2], exclude_judgements: ['low', 'high'], model: 'fixed', ci_method: 'normal', n_studies: 4}]};
  const rows = plain(f.runRows(listed));
  assert.deepEqual(rows[0], {id: '7', at: WHEN_OF('2026-12-16T14:02:11+00:00'), n: 11, target: 'overall', exclude: ['high'], model: 'random', interval: 'normal'});
  assert.deepEqual([rows[1].at, rows[1].n, rows[1].target], ['not a date', 4, ROB2_KEYS[2]]);
  assert.equal(f.runTitle(rows[0]), '排除「高」· 11 项研究 · 总体 · 随机效应（DerSimonian–Laird） · 正态 95%');
  assert.equal(f.runTitle(rows[1]), '排除「低 / 高」· 4 项研究 · ' + zhOf(ROB2_KEYS[2]) + ' · 固定效应（逆方差） · 正态 95%');
  assert.deepEqual([f.modelLabel('random_pm'), f.modelLabel('random_reml'), f.intervalLabel('hksj')], ['随机效应（Paule–Mandel）', '随机效应（REML）', '改进的 HKSJ 95%']);
  /* A refusal: the sentence of the server's key through the page, or the page's own for the two that carry no key; the studies concerned by their labels. */
  const sentences = {'analysis.rob.pending_reconciliation': '需要先核对。', 'analysis.rob.assessment_missing': '有结果还没有这个视角下的评估。', 'analysis.rob.synthesis_failed': '合并计算失败。'};
  const say = key => sentences[key] || zhOf(key);
  const pending = refusal(400, 'pending_reconciliation', 'RoB records need reconciliation', {pending: [{record_id: 'c', study_id: 'Beta 2021'}], missing_result_refs: [], ambiguous: []});
  assert.deepEqual(plain(f.refusalOf(pending, say, catalog)), {key: 'analysis.rob.pending_reconciliation', text: '需要先核对。', studies: ['Beta study']});
  const missing = refusal(400, 'assessment_missing', 'RoB records need reconciliation', {missing_result_refs: [{result_id: 9, effect_version_id: 2}]});
  assert.deepEqual(plain(f.refusalOf(missing, say, {strata: [{results: [{result_id: 9, study_id: 'Beta 2021'}]}], studies: catalog.studies})),
    {key: 'analysis.rob.assessment_missing', text: '有结果还没有这个视角下的评估。', studies: ['Beta study']}, 'a reference without a study in the catalog is said by its number');
  const ambiguous = refusal(400, 'assessment_ambiguous', 'RoB records need reconciliation', {ambiguous: [{result_ref: {result_id: 9, effect_version_id: 2}, record_ids: ['a', 'b']}]});
  assert.deepEqual(plain(f.refusalOf(ambiguous, say, {strata: [{results: [{result_id: 9, study_id: 'X'}]}]}).studies), ['X']);
  assert.deepEqual(plain(f.refusalOf(refusal(400, 'synthesis_failed', 'Pooling failed', {model: 'fixed'}), say, catalog)), {key: 'analysis.rob.synthesis_failed', text: '合并计算失败。', studies: []});
  const conflicted = refusal(400, 'synthesis_failed', 'Pooling failed', {model: 'fixed', reasons: [{type: 'direction_conflict', studies: ['Beta 2021', 'Alpha 2020'], detail: 'These reported effects run opposite to the comparison.'},
    {type: 'measure_conflict', studies: ['Beta 2021']}, {type: 'something', studies: 'not-a-list'}]});
  assert.deepEqual(plain(f.refusalOf(conflicted, say, catalog)), {key: 'analysis.rob.synthesis_failed', text: '合并计算失败。', studies: ['Beta study', 'Alpha 2020']},
    'a failed synthesis: the studies of each of its reasons, each once and by their labels; the reason in the server\'s own sentence, the pooler\'s words left out');
  assert.equal(f.refusalOf(refusal(409, 'analysis_source_changed', 'stale'), say, catalog).text, '计算期间任务数据已变更，请重新运行。', 'the answer that carries no key: the page\'s own sentence');
  assert.equal(f.refusalOf(refusal(503, 'analysis_review_state_unavailable', 'unavailable'), say, catalog).text, '暂时无法读取任务状态，请稍后重试。');
  assert.equal(f.refusalOf(refusal(400, 'unsupported_measure', 'Stored effect measure is unsupported', {measure: 'X'}), say, catalog).text, 'Stored effect measure is unsupported', 'a key nobody speaks: the server\'s words');
  assert.equal(f.refusalOf(refusal(400, 'unsupported_measure', 'x'), () => '', catalog).text, 'x', 'nothing said: the server\'s words');
  assert.deepEqual([f.exportUrlOf({id: 'a/1'}, 'docx'), f.exportNameOf({id: 'a/1'}, 'pptx'), f.recordsFileNameOf('t1')],
    ['/analysis/risk-of-bias/v2/shared/runs/a%2F1/export?format=docx', 'reviewflow_run_a/1.pptx', 'team-rob-records-t1.json']);
});

test('the adjudicator runs a sensitivity analysis: the controls, what cannot run and why, one request with the exact body, the two lines of the result, the run saved and listed, the list still there after the page is asked again, a saved one viewed, and the files of the export', async () => {
  const names = [], downloads = [], fetched = [];
  const storage = new Map([['rf_token', 'tok-of-li']]);
  const page = await harness({me: ADJUDICATOR, catalog: SENS_DATA, records: SENS_RECORDS, storage, globals: {
    fetch: async (url, opts = {}) => { fetched.push([url, opts.headers?.Authorization]); return {ok: true, status: 200, blob: async () => ({file: url})}; },
    Blob: class { constructor(parts, options) { this.parts = parts; this.type = options?.type; } }, TextEncoder: class { encode(text) { return text; } },
    URL: {createObjectURL: blob => { downloads.push(blob); return 'blob:' + downloads.length; }, revokeObjectURL() {}}, setTimeout: () => 0}});
  page.document.addEventListener('click', event => { if (event.target?.getAttribute?.('download')) names.push(event.target.getAttribute('download')); });
  /* The link of a download is put on the page for a moment and clicked: its name is read as it is put (a node of the small page has no click of its own). */
  const put = page.document.body.append.bind(page.document.body);
  page.document.body.append = node => {
    if (!node.getAttribute?.('download')) return put(node);
    names.push(node.getAttribute('download'));
    node.click = () => {};
    node.remove = () => {};
    return put(node);
  };
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  await flush();
  let shown = sensitivityShown(page);
  assert.deepEqual([shown.tool.value, shown.whose.value, shown.target.value, shown.target.options.map(option => option[1]), shown.model.options, shown.interval.options],
    [toolKey(ROB2_TOOL), 'consensus:' + SET, 'overall', ['总体', ...ROB2_KEYS.map(zhOf)],
      [['fixed', '固定效应（逆方差）'], ['random', '随机效应（DerSimonian–Laird）'], ['random_pm', '随机效应（Paule–Mandel）'], ['random_reml', '随机效应（REML）']],
      [['normal', '正态 95%'], ['hksj', '改进的 HKSJ 95%']]], 'the first scope, the tool, the consensus, the overall judgement, a random effects model with a normal interval');
  assert.deepEqual([shown.model.value, shown.interval.value, shown.boxes.map(box => box.slice(0, 2))], ['random', 'normal', [['low', false], ['some concerns', false], ['high', false]]]);
  assert.deepEqual([shown.run, shown.why, shown.whyHidden, shown.noRuns, shown.limit, shown.rows],
    [['运行', true, '请至少选择一种需排除的判定类别。'], '请至少选择一种需排除的判定类别。', false, '暂无已保存的敏感性分析。', '敏感性分析仅适用于包含效应量的结果。对于诊断准确性数据（2×2 表），当前版本仅支持团队评估和图表功能。', null],
    'nothing to exclude: the button cannot run and says why');
  assert.deepEqual(page.writes, []);
  /* The pair the server refuses: the fixed effect model with the modified HKSJ interval. */
  await tick(page, 'high');
  shown = sensitivityShown(page);
  assert.deepEqual([shown.run, shown.whyHidden, shown.boxes.map(box => box.slice(0, 2))], [['运行', false, ''], true, [['low', false], ['some concerns', false], ['high', true]]]);
  await choose(page, 'anTeamRobSenModel', 'fixed');
  await choose(page, 'anTeamRobSenInterval', 'hksj');
  shown = sensitivityShown(page);
  assert.deepEqual([shown.run, shown.why], [['运行', true, '固定效应模型不支持改进的 HKSJ 区间。请选择「正态 95%」或改用随机效应模型。'], '固定效应模型不支持改进的 HKSJ 区间。请选择「正态 95%」或改用随机效应模型。']);
  await choose(page, 'anTeamRobSenModel', 'random');
  await choose(page, 'anTeamRobSenInterval', 'normal');
  shown = sensitivityShown(page);
  assert.deepEqual(shown.run, ['运行', false, '']);
  /* Another target: its judgements are the boxes, and what was ticked before is not kept. */
  await choose(page, 'anTeamRobSenTarget', ROB2_KEYS[2]);
  shown = sensitivityShown(page);
  assert.deepEqual([shown.boxes.map(box => box.slice(0, 2)), shown.run[1]], [[['low', false], ['some concerns', false], ['high', false]], true]);
  await choose(page, 'anTeamRobSenTarget', 'overall');
  await tick(page, 'high');
  await page.click(page.byId('anTeamRobSenRun'));
  assert.deepEqual(page.writes.map(write => [write.method, write.url]), [['POST', LIST + '/sensitivity']]);
  assert.deepEqual(page.writes[0].body, plain(sensitivityBody(page)), 'one request with the exact body');
  assert.ok(page.calls.some(url => url.endsWith('/runs?limit=20')), 'the saved analyses are read again');
  shown = sensitivityShown(page);
  assert.deepEqual([shown.status, shown.caption, shown.viewing, shown.rows, shown.head, shown.scroll],
    ['分析已保存（编号 1）。', 'A vs B · Pain · 6 months · ' + TOOL_NAME + ' · 共识', '查看：' + RUN_TITLE, RUN_LINES,
      ['分析', '研究数', '合并值', '95% 区间', '被排除的研究'], ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动']]);
  assert.deepEqual([shown.runs, shown.runButtons, shown.noRuns, shown.studies],
    [[WHEN_OF('2026-12-16T01:01:00+00:00') + ' · ' + RUN_TITLE], [['anTeamRobRun-0-view', '查看'], ['anTeamRobRun-0-docx', 'Word'], ['anTeamRobRun-0-pptx', 'PowerPoint'], ['anTeamRobRun-0-csv', 'CSV'], ['anTeamRobRun-0-tex', 'LaTeX']], null, null],
    'the run is listed with the way to view it and the four formats');
  /* The chart's choices are the analysis's: the tool chosen here is the chart's tool there. */
  await page.click(page.byId('anTeamRobTab-chart'));
  assert.equal(page.byId('anTeamRobChartWhose').value, 'consensus:' + SET);
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  assert.deepEqual(sensitivityShown(page).runs, [WHEN_OF('2026-12-16T01:01:00+00:00') + ' · ' + RUN_TITLE], 'the list is still there when the tab is drawn again');
  /* The page is asked again from the start: the list is read again and the run is still in it; the result on screen went with the card. */
  await page.show('studies');
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  await flush();
  shown = sensitivityShown(page);
  assert.deepEqual([shown.rows, shown.status, shown.runs], [null, '', [WHEN_OF('2026-12-16T01:01:00+00:00') + ' · ' + RUN_TITLE]]);
  /* View the saved one: its result is drawn where a run's is. */
  await page.click(page.byId('anTeamRobRun-0-view'));
  shown = sensitivityShown(page);
  assert.deepEqual([page.calls.filter(url => /\/runs\/1$/.test(url)).length, shown.rows, shown.viewing, shown.caption, shown.status], [1, RUN_LINES, '查看：' + RUN_TITLE, null, '']);
  /* The files: a saved analysis in the four formats, asked of the export route with the token; the records of the review as JSON. */
  for (const format of ['docx', 'pptx', 'csv', 'tex']) await page.click(page.byId('anTeamRobRun-0-' + format));
  assert.deepEqual(fetched.map(([url, token]) => [url.slice(url.indexOf('/analysis/')), token]),
    ['docx', 'pptx', 'csv', 'tex'].map(format => ['/analysis/risk-of-bias/v2/shared/runs/1/export?format=' + format, 'Bearer tok-of-li']),
    'the export route, with the token of the session, for each format');
  assert.deepEqual(names, ['docx', 'pptx', 'csv', 'tex'].map(format => 'reviewflow_run_1.' + format));
  assert.deepEqual(downloads.map(blob => blob.file.slice(blob.file.indexOf('/export'))), ['docx', 'pptx', 'csv', 'tex'].map(format => '/export?format=' + format));
  /* The export tab: the sentence of what the consensus is not written into, the saved one to choose, the four formats, the records. */
  await page.click(page.byId('anTeamRobTab-export'));
  let exported = exportShown(page);
  assert.deepEqual([exported.note, exported.run, exported.buttons, exported.noRuns],
    ['共识不会自动写入 GRADE 评估和 SoF 表的「研究局限性」列。该列使用文献评价记录。', ['1', [WHEN_OF('2026-12-16T01:01:00+00:00') + ' · ' + RUN_TITLE]],
      [['anTeamRobExport-docx', 'Word'], ['anTeamRobExport-pptx', 'PowerPoint'], ['anTeamRobExport-csv', 'CSV'], ['anTeamRobExport-tex', 'LaTeX'], ['anTeamRobExportRecords', '下载共评记录（JSON）']], null]);
  await page.click(page.byId('anTeamRobExport-tex'));
  assert.deepEqual([names.at(-1), fetched.at(-1)[0].slice(fetched.at(-1)[0].indexOf('/analysis'))], ['reviewflow_run_1.tex', '/analysis/risk-of-bias/v2/shared/runs/1/export?format=tex']);
  const asked = page.calls.length;
  await page.click(page.byId('anTeamRobExportRecords'));
  assert.deepEqual([names.at(-1), downloads.at(-1).type, JSON.parse(downloads.at(-1).parts[0]).records.length, page.calls.length > asked],
    ['team-rob-records-t1.json', 'application/json', SENS_RECORDS.length, true], 'the records of the review, as the list route answers them');
  assert.equal(exported.status, '');
});
const sensitivityBody = page => ({result_refs: SENS_SCOPE.results.map(item => ({result_id: item.result_id, effect_version_id: 1})), framework: 'RoB 2', tool_version: '2019-08-22', variant: ASSIGN,
  selector: {kind: 'consensus', consensus_set_id: SET}, judgement_target: 'overall', exclude_judgements: ['high'], model: 'random', ci_method: 'normal'});

test('a refusal of the analysis is said with the studies concerned; the owner who is not an adjudicator runs and exports too; the coder has neither tab and asks nothing of these routes', async () => {
  const sentences = {'analysis.rob.pending_reconciliation': '有评估需要先核对，才能做敏感性分析。', 'analysis.rob.assessment_missing': '有结果还没有这个视角下的评估。',
    'analysis.rob.assessment_ambiguous': '有结果对应多份评估，请先处理。', 'analysis.rob.synthesis_failed': '合并计算失败，请检查数据和模型设置。'};
  const say = {RFServerMessage: key => sentences[key] || ''};
  const open = async (records, catalog = SENS_DATA, extra = {}) => {
    const page = await harness({me: ADJUDICATOR, catalog, records, globals: say, ...extra});
    await page.show(TOOL);
    await page.click(page.byId('anTeamRobTab-sensitivity'));
    if (catalog === CHART_DATA) await choose(page, 'anTeamRobSenTool', toolKey(ROB2_TOOL));
    await tick(page, 'high');
    return page;
  };
  /* Records to reconcile: a consensus behind its result version. */
  let page = await open(CHART_RECORDS, CHART_DATA, {legacy: CHART_LEGACY});
  await page.click(page.byId('anTeamRobSenRun'));
  let shown = sensitivityShown(page);
  assert.deepEqual([shown.status, shown.studies, shown.rows], ['有评估需要先核对，才能做敏感性分析。', '涉及的研究：Old study · Late study', null],
    'the consensus behind its result version, and the study without one: all of them');
  /* A result without an assessment in this view. */
  page = await open(SENS_RECORDS.filter(record => record.record_id !== 'c-gamma'));
  await page.click(page.byId('anTeamRobSenRun'));
  shown = sensitivityShown(page);
  assert.deepEqual([shown.status, shown.studies], ['有结果还没有这个视角下的评估。', '涉及的研究：Gamma study']);
  /* More than one assessment for a result. */
  page = await open([...SENS_RECORDS, consensusOf('c-alpha-2', 'Alpha 2020', [ALPHA[0], ALPHA[1]], {consensus_set_id: SET, consensus_rationale: 'a second one'})]);
  await page.click(page.byId('anTeamRobSenRun'));
  shown = sensitivityShown(page);
  assert.deepEqual([shown.status, shown.studies], ['有结果对应多份评估，请先处理。', '涉及的研究：Alpha study']);
  /* The pooler itself; the task's data changed meanwhile; the state cannot be read. */
  page = await open(SENS_RECORDS, SENS_DATA, {onWrite: () => refusal(400, 'synthesis_failed', 'Pooling failed', {model: 'random'})});
  await page.click(page.byId('anTeamRobSenRun'));
  assert.equal(sensitivityShown(page).status, '合并计算失败，请检查数据和模型设置。');
  page = await open(SENS_RECORDS, SENS_DATA, {onWrite: () => refusal(409, 'analysis_source_changed', 'stale')});
  await page.click(page.byId('anTeamRobSenRun'));
  assert.equal(sensitivityShown(page).status, '计算期间任务数据已变更，请重新运行。');
  page = await open(SENS_RECORDS, SENS_DATA, {onWrite: () => refusal(503, 'analysis_review_state_unavailable', 'unavailable')});
  await page.click(page.byId('anTeamRobSenRun'));
  assert.equal(sensitivityShown(page).status, '暂时无法读取任务状态，请稍后重试。');
  /* The owner who is an assessor and not an adjudicator: both tabs, and the analysis runs. */
  const owner = await harness({me: {...OWNER_ASSESSOR, can_reconcile: false}, ownerRole: 'coder', catalog: SENS_DATA, records: SENS_RECORDS});
  await owner.show(TOOL);
  assert.deepEqual(owner.tabKeys(), ['mine', ...VIEW]);
  await owner.click(owner.byId('anTeamRobTab-sensitivity'));
  await tick(owner, 'high');
  await owner.click(owner.byId('anTeamRobSenRun'));
  assert.deepEqual(sensitivityShown(owner).rows, RUN_LINES);
  await owner.click(owner.byId('anTeamRobTab-export'));
  assert.deepEqual(exportShown(owner).buttons.map(button => button[1]), ['Word', 'PowerPoint', 'CSV', 'LaTeX', '下载共评记录（JSON）']);
  /* The coder: no tab of the analysis or of the export, and nothing asked of their routes. */
  const coder = await harness({me: CODER, catalog: SENS_DATA, records: SENS_RECORDS});
  await coder.show(TOOL);
  assert.deepEqual([coder.tabKeys(), coder.byId('anTeamRobTab-sensitivity'), coder.byId('anTeamRobTab-export')], [['mine'], null, null]);
  assert.deepEqual([...askedOfAdjudicator(coder.calls), ...coder.calls.filter(url => url.includes('/runs'))], []);
  assert.deepEqual(coder.writes, []);
});

test('on an English interface the sensitivity analysis and the export speak English', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: SENS_DATA, records: SENS_RECORDS, language: 'en'});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  await flush();
  let shown = sensitivityShown(page);
  assert.deepEqual([shown.run, shown.why, shown.target.options.map(option => option[1]), shown.model.options.map(option => option[1]), shown.interval.options.map(option => option[1]), shown.boxes.map(box => box[2]), shown.noRuns, shown.limit],
    [['Run', true, 'Tick at least one judgement to exclude.'], 'Tick at least one judgement to exclude.', ['Overall', ...ROB2_KEYS],
      ['Fixed effect (inverse variance)', 'Random effects (DerSimonian–Laird)', 'Random effects (Paule–Mandel)', 'Random effects (REML)'], ['Normal 95%', 'Modified HKSJ 95%'],
      ['Low', 'Some concerns', 'High'], 'No sensitivity analysis has been saved yet.',
      'Sensitivity analysis applies to results with effect sizes only. Teams with diagnostic accuracy data (2×2 tables) can use only the assessments and the chart in this version.']);
  await tick(page, 'high');
  await choose(page, 'anTeamRobSenModel', 'fixed');
  await choose(page, 'anTeamRobSenInterval', 'hksj');
  assert.equal(sensitivityShown(page).why, 'The fixed effect model has no modified HKSJ interval: choose the normal 95% interval, or a random effects model.');
  await choose(page, 'anTeamRobSenModel', 'random');
  await choose(page, 'anTeamRobSenInterval', 'normal');
  await page.click(page.byId('anTeamRobSenRun'));
  shown = sensitivityShown(page);
  assert.deepEqual([shown.status, shown.caption, shown.viewing, shown.head, shown.rows.map(row => row[0]), shown.runs],
    ['Saved as run 1.', 'A vs B · Pain · 6 months · RoB 2 · 2019-08-22 · Assignment effect · Consensus', 'Viewing: Excluding High · 3 studies · Overall · Random effects (DerSimonian–Laird) · Normal 95%',
      ['Analysis', 'Studies', 'Pooled estimate', '95% interval', 'Excluded studies'], ['All studies', 'After exclusion'], [WHEN_OF('2026-12-16T01:01:00+00:00') + ' · Excluding High · 3 studies · Overall · Random effects (DerSimonian–Laird) · Normal 95%']]);
  assert.deepEqual([shown.runButtons.map(button => button[1]), shown.scroll.slice(0, 2)], [['View', 'Word', 'PowerPoint', 'CSV', 'LaTeX'], ['an-team-rob-scroll rf-table-scroll', '0']]);
  await page.click(page.byId('anTeamRobTab-export'));
  const exported = exportShown(page);
  assert.deepEqual([exported.note, exported.buttons.map(button => button[1])],
    ['The consensus is not written into the Risk of bias column of GRADE and SoF tables; that column reads the critical appraisal records.', ['Word', 'PowerPoint', 'CSV', 'LaTeX', 'Download consensus records (JSON)']]);
});


/* ---------- the template of robvis for QUADAS-2 (said by the one who checked robvis) ---------- */

test('QUADAS-2 does not fit the template of robvis, and the sentence says all of it: no overall judgement where the template wants an Overall column, applicability columns no template of robvis has, and Unclear turned blank on import; in Chinese and in English; the download stays', () => {
  const f = purePage();
  /* One answer of the chart route, fixed: QUADAS-2, two studies judged on every domain, the
     reference standard of the first judged Unclear; applicability columns A1-A3 in the exchange
     format; no overall judgement. */
  const cell = judgement => ({status: 'recorded', judgement, rationale: 'plausible'});
  const judged = (study, judgements) => ({record_id: 'q-' + study, assessment_status: 'recorded', study_id: study, overall: null,
    domains: Object.fromEntries(QUADAS_KEYS.map((key, at) => [key, cell(judgements[at])]))});
  const fixed = {
    selection: {statistical_unit: 'study'}, mapping: {overall_supported: false, domains: QUADAS_KEYS.map(key => ({key}))},
    rows: [judged('Q-S1', ['low', 'low', 'unclear', 'low', 'low', 'low', 'low']), judged('Q-S2', QUADAS_KEYS.map(() => 'high'))],
    robvis_interchange: {
      risk_of_bias: {columns: [{key: 'Study'}, {key: 'D1'}, {key: 'D2'}, {key: 'D3'}, {key: 'D4'}],
        rows: [{Study: 'Q-S1', D1: 'Low', D2: 'Low', D3: 'Unclear', D4: 'Low'}, {Study: 'Q-S2', D1: 'High', D2: 'High', D3: 'High', D4: 'High'}]},
      applicability: {columns: [{key: 'Study', type: 'study'}, {key: 'A1', type: 'applicability'}, {key: 'A2', type: 'applicability'}, {key: 'A3', type: 'applicability'}],
        rows: [{Study: 'Q-S1', A1: 'Low', A2: 'Low', A3: 'Low'}, {Study: 'Q-S2', A1: 'High', A2: 'High', A3: 'High'}]}}};
  const zh = translateFrom(dictionary(), 'zh'), en = translateFrom(dictionary(), 'en');
  const saidIn = say => say('robTeam.robvis_limit', f.robvisLimitsOf(fixed).map(key => say(key)).join(' / '));
  assert.deepEqual(plain(f.robvisLimitsOf(fixed)), ['robTeam.robvis_no_overall', 'robTeam.robvis_no_applicability', 'robTeam.robvis_wording'], 'the three reasons, in this order');
  assert.equal(saidIn(zh), '当前数据无法直接导入 robvis（robvis 模板要求包含「总体」列，该评估工具不记录总体判定 / robvis 模板不包含适用性列，无法导入这些列 / robvis 无法识别「不确定」，导入后相应单元格将为空）。');
  assert.equal(saidIn(en), 'This data cannot be imported into robvis directly: The template of robvis wants an Overall column; the assessments of this tool record no overall judgement / The template of robvis has no columns for applicability; these columns cannot be imported / Unclear is not a word robvis takes; imported, it turns blank');
  /* No cell judged Unclear: the wording is not said, the other two stay. */
  const clear = {...fixed, rows: [judged('Q-S1', QUADAS_KEYS.map(() => 'low')), fixed.rows[1]]};
  assert.deepEqual(plain(f.robvisLimitsOf(clear)), ['robTeam.robvis_no_overall', 'robTeam.robvis_no_applicability']);
  /* A tool with an overall judgement and no applicability columns (RoB 2): none of the three is said. */
  const fits = {...clear, mapping: {overall_supported: true}, robvis_interchange: {risk_of_bias: fixed.robvis_interchange.risk_of_bias},
    rows: clear.rows.map(row => ({...row, overall: cell('low')}))};
  assert.deepEqual(plain(f.robvisLimitsOf(fits)), [], 'robvis takes it as it is');
  /* The download stays: the table is written as it was, with the applicability columns and without an Overall column. */
  assert.deepEqual(f.robvisCsvOf(fixed).split('\r\n').slice(0, 2), ['Study,D1,D2,D3,D4,A1,A2,A3', 'Q-S1,Low,Low,Unclear,Low,Low,Low,Low']);
});

/* ---------- Narrower than 720 pixels and the keyboard: what the page carries for the style sheet
   and for a screen reader (how it looks is seen in the real browser). ---------- */

test('for a narrow screen and the keyboard: the tabs have a select that says and chooses the same; the progress and the comparison sit in a scroll wrapper that can be focused and is named; every cell of the comparison says whose it is', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  const pick = page.byId('anTeamRobTabPick');
  const tabs = page.byId('anTeamRobTabs').children.map(tab => [tab.getAttribute('data-an-team-tab'), tab.textContent]);
  assert.deepEqual([pick.getAttribute('aria-label'), pick.children.map(option => [option.value, option.textContent]), pick.value, pick.className.includes('an-team-rob-tab-pick')],
    ['团队共评的标签页', tabs, 'overview', true], 'the select names the tabs as the strip does and says the tab on screen');
  /* Choosing from the select is choosing the tab: the strip says so, the panel shows it. */
  await choose(page, 'anTeamRobTabPick', 'compare');
  assert.deepEqual([page.byId('anTeamRobTab-compare').getAttribute('aria-selected'), !!page.byId('anTeamRobCompare'), pick.value], ['true', true, 'compare']);
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.equal(pick.value, 'overview', 'a tab chosen on the strip is said by the select');
  /* The table of the progress and the table of the comparison: in a wrapper that can be focused (the
     keyboard scrolls it) and is named (a screen reader says what it is). */
  const wrapperOf = id => { const wrap = page.host.querySelector(id).querySelector('div'); return [wrap.className, wrap.tabIndex, wrap.getAttribute('aria-label'), wrap.children[0].className]; };
  assert.deepEqual(wrapperOf('#anTeamRobOverview'), ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动', 'an-team-rob-list an-team-rob-progress']);
  await page.click(page.byId('anTeamRobCompare-0'));
  assert.deepEqual(wrapperOf('#anTeamRobCompareBody'), ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动', 'an-team-rob-compare']);
  /* Every cell of a line says whose judgement it holds, and the last cell what it is: the style
     sheet shows them as captions when a line is a card. The text of the cell is as it was. */
  const row = page.host.querySelector('#anTeamRobCompareBody').querySelector('tbody').querySelectorAll('tr')[0];
  const cells = row.children.filter(child => child.tag === 'td');
  assert.deepEqual(cells.map(cell => [cell.getAttribute('data-an-team-who'), cell.getAttribute('data-an-team-label')]), [['li', null], ['zhang', null], [null, '是否一致']]);
  assert.deepEqual(cells.map(cell => cell.textContent), ['低because', '低because', '一致']);
  /* The coder has the one tab: no select with one choice to make. */
  const coderPage = await harness({me: CODER, catalog: DATA, records: [record()]});
  await coderPage.show(TOOL);
  assert.deepEqual([coderPage.byId('anTeamRobTabPick').children.length, coderPage.byId('anTeamRobTabPick').value], [1, 'mine']);
});

/* Personal records have a framework but no known variant, and no status on each domain. */
const legacyFixture = (over = {}) => ({
  record_id: 'legacy:1', record_kind: 'legacy', revision: null, reviewer_id: 'owner', study_id: 'Wang 2019',
  ...scopeOf(SCOPE), framework: 'RoB 2', tool_version: 'unknown', variant: 'unknown', result_links: [],
  domains: Object.fromEntries(ROB2_KEYS.map(key => [key, {judgement: 'low', rationale: 'Read ' + key}])),
  overall: {status: 'recorded', judgement: 'low', rationale: 'No concerns'},
  source: {report_id: 'PMC3', locator: 'p. 20'}, ...over
});

test('Only an owner who can assess can use a legacy row to start a new assessment', async () => {
  const legacy = [legacyFixture()];
  for (const me of [CODER, ADJUDICATOR, {...OWNER_ASSESSOR, can_submit: false}]) {
    const page = await harness({me, catalog: DATA, legacy});
    await page.show(TOOL);
    if (page.tabKeys().includes('overview')) await page.click(page.byId('anTeamRobTab-overview'));
    assert.equal(page.byId('anTeamRobAct-0-copy'), null);
    assert.deepEqual(page.writes, []);
  }
  const page = await harness({me: OWNER_ASSESSOR, ownerRole: 'coder', catalog: DATA, legacy});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.equal(page.byId('anTeamRobAct-0-copy')?.textContent, '基于此记录新建个人评估');
});

test('A legacy copy keeps the reasons and current results and only an explicit save creates revision one', async () => {
  const legacy = [legacyFixture(), legacyFixture({record_id: 'legacy:2', study_id: 'Li 2020'})];
  const old = plain(legacy), storage = new Map();
  const options = {me: OWNER_ASSESSOR, ownerRole: 'coder', catalog: DATA, legacy, storage};
  const page = await harness(options);
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.equal(page.byId('anTeamRobLegacy').querySelectorAll('button').length, 2);
  await page.click(page.byId('anTeamRobAct-0-copy'));
  assert.deepEqual(selectedTab(page), ['mine']);
  assert.equal(page.byId('anTeamRobForm').children[0].textContent, '新建评估');
  assert.deepEqual(['study', 'scope', 'tool', 'source', 'locator'].map(key => page.control(key).value),
    ['Wang 2019', scopeKeyOf(SCOPE), '', 'PMC3', 'p. 20'], 'the two variants cannot be told apart');
  assert.deepEqual(page.control('links').querySelectorAll('input').map(box => [box.value, box.checked]), [['25', true]]);
  assert.deepEqual(page.writes, [], 'no conversion when the form opens');
  const again = await harness(options);
  await again.show(TOOL);
  assert.equal(again.control('tool').value, '', 'still no guess after reload');
  await again.fill('tool', toolKey(MAPPINGS[2]));
  for (const key of ROB2_KEYS) {
    assert.equal(again.control('domain:' + key).value, 'low');
    assert.equal(again.control('rationale:' + key).value, 'Read ' + key);
  }
  assert.equal(again.control('overall').value, 'low');
  assert.equal(again.control('overall_rationale').value, 'No concerns');
  await again.fill('rationale:' + ROB2_KEYS[0], 'Checked by hand');
  assert.deepEqual(again.writes, []);
  await again.click(again.byId('anTeamRobSave'));
  assert.deepEqual(again.writes.map(w => [w.method, w.url]), [['POST', LIST]]);
  const request = again.writes[0].body;
  assert.deepEqual(request.result_links, [{result_id: 25, effect_version_id: '2'}]);
  assert.equal(request.domains[ROB2_KEYS[0]].rationale, 'Checked by hand');
  assert.ok(!('record_id' in request || 'revision' in request || 'reviewer_id' in request));
  assert.equal(again.rows()[1].state, '第 1 版');
  assert.deepEqual(legacy, old);
});

test('A legacy copy selects only matching scopes and tools and never submits unsupported judgements', async () => {
  const legacy = [legacyFixture({...ROB2_TOOL, ...scopeOf(OTHER_SCOPE), study_id: 'Zhao 2018'}),
    legacyFixture({record_id: 'legacy:2', framework: 'ROBINS-I', outcome: 'Unlisted', domains: {
      confounding: {judgement: 'unclear', rationale: 'Read again'}}}),
    legacyFixture({record_id: 'legacy:3', framework: 'Not offered', tool_version: 'unlisted'})];
  const page = await harness({me: OWNER_ASSESSOR, ownerRole: 'coder', catalog: DATA, legacy});
  await page.show(TOOL);
  for (const [index, expected] of [
    ['0', ['Zhao 2018', scopeKeyOf(OTHER_SCOPE), toolKey(ROB2_TOOL)]],
    ['1', ['Wang 2019', '', toolKey(MAPPINGS[1])]],
    ['2', ['Wang 2019', scopeKeyOf(SCOPE), '']]
  ]) {
    await page.click(page.byId('anTeamRobTab-overview'));
    const copy = page.byId('anTeamRobAct-' + index + '-copy');
    assert.ok(copy, 'a separate action for each row');
    await page.click(copy);
    assert.deepEqual(['study', 'scope', 'tool'].map(key => page.control(key).value), expected);
    if (index === '1') {
      assert.equal(page.control('domain:confounding').value, '');
      assert.equal(page.control('rationale:confounding').value, 'Read again');
      assert.equal(page.control('links').querySelectorAll('input').length, 0);
      await page.fill('scope', scopeKeyOf(SCOPE));
      assert.equal(page.control('study').value, 'Wang 2019');
      assert.equal(page.control('links').querySelector('input').checked, true);
    }
    await page.click(page.byId('anTeamRobCancel'));
  }
  assert.deepEqual(page.writes, []);
});

test('A legacy row never replaces an assessment draft without consent', async () => {
  const page = await harness({me: OWNER_ASSESSOR, ownerRole: 'coder', catalog: DATA, legacy: [legacyFixture()], answer: false});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-0-start'));
  await page.fill('locator', 'Not ready to give this up');
  await page.click(page.byId('anTeamRobTab-overview'));
  const copy = page.byId('anTeamRobAct-0-copy');
  assert.ok(copy);
  await page.click(copy);
  assert.equal(page.effects.confirms.length, 1);
  await page.click(page.byId('anTeamRobTab-mine'));
  assert.equal(page.control('locator').value, 'Not ready to give this up');
  assert.deepEqual(page.writes, []);
});

test('The legacy action has a label in every language of the review', () => {
  const row = dictionary().get('robTeam.copy_legacy');
  assert.equal(row?.length, LANGUAGES.length);
  for (const label of row) assert.ok(label.trim());
  assert.match(arabicOfReview().lines.get('robTeam.copy_legacy') || '', /[\u0600-\u06ff]/);
});

test('the legacy personal records are a folded read-only box under the progress: the sentence that says what they are, a plain table of five columns in a wrapper that can be focused, no button; a study left out of a chart for two reasons is one line with both; the view of the owner personally says when a legacy record covers the scope', async () => {
  const legacy = [
    {record_id: 'legacy:9d1f', revision: null, record_kind: 'legacy', reviewer_id: 'owner', study_id: 'Chen 2021', comparison: 'A vs B', outcome: 'Death', timepoint: '12 months',
      framework: 'RoB 2', tool_version: 'unknown', overall: {status: 'recorded', judgement: 'low', rationale: 'the old reason'}},
    {record_id: 'legacy:9d2f', record_kind: 'legacy', reviewer_id: 'owner', study_id: 'Li 2020', comparison: '', outcome: '', timepoint: '',
      framework: 'RoB 2', tool_version: '2019-08-22', overall: null}];
  const page = await harness({me: ADJUDICATOR, catalog: DATA, records: [record()], legacy});
  await page.show(TOOL);
  const box = page.byId('anTeamRobLegacy');
  assert.deepEqual([box.tag, box.children[0].tag, box.children[0].textContent], ['details', 'summary', '旧版个人记录（只读，2 条）']);
  assert.equal(page.byId('anTeamRobLegacyNote').textContent, '旧版个人记录来自「偏倚风险评价」工具，仅供查看，无法在团队共评中修改，也不会自动转为团队评估。如需纳入共识，请评估者在团队共评中重新评估。');
  assert.equal(heldOn(box).includes('the old reason'), false, 'the reason of the old tool is not shown');
  assert.equal(box.querySelectorAll('button, a, input, select, textarea').length, 0, 'no way to edit, nothing to fill');
  const table = box.querySelector('table');
  assert.deepEqual([...table.querySelector('thead').querySelectorAll('th')].map(th => th.textContent), ['研究', '结果范围（比较 × 结局 × 时间点）', '评估工具和版本', '总体判定', '记录人']);
  assert.deepEqual([...table.querySelector('tbody').children].map(tr => [...tr.children].map(td => td.textContent)),
    [['Chen 2021', 'A vs B · Death · 12 months', 'RoB 2', '低', 'owner'], ['Li 2020', '—', 'RoB 2 · 2019-08-22', '—', 'owner']]);
  assert.deepEqual([table.parentElement.className, String(table.parentElement.tabIndex), table.parentElement.getAttribute('aria-label')], ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动']);
  /* The box is gone with the records, and never there without them. */
  const bare = await harness({me: ADJUDICATOR, catalog: DATA, records: [record()]});
  await bare.show(TOOL);
  assert.equal(bare.byId('anTeamRobLegacy'), null);
  /* The chart of the owner personally: the sentence says their old record covers the scope; the consensus view has no such sentence. */
  const chart = await harness({me: ADJUDICATOR, catalog: CHART_DATA, records: CHART_RECORDS, legacy: CHART_LEGACY});
  await chart.show(TOOL);
  await chart.click(chart.byId('anTeamRobTab-chart'));
  await pickRob2(chart);
  assert.equal(chart.byId('anTeamRobLegacyView'), null, 'the consensus view');
  await choose(chart, 'anTeamRobChartWhose', 'reviewer:owner');
  await chart.click(chart.byId('anTeamRobChartGo'));
  await flush();
  assert.equal(chart.byId('anTeamRobLegacyView').textContent, '任务负责人已在个人工具中评估过这一范围。该记录会影响基于负责人个人评估的图表和敏感性分析，基于共识的结果不受影响。');
  /* One study left out for two reasons is one line that says both. */
  assert.deepEqual(chartShown(chart).pending.filter(line => line[0] === 'Done study'), [['Done study', '暂无该评估者的评估记录 · 旧版记录未关联结果']]);
  await choose(chart, 'anTeamRobChartWhose', 'reviewer:zhang');
  await chart.click(chart.byId('anTeamRobChartGo'));
  await flush();
  assert.deepEqual([chart.byId('anTeamRobLegacyView'), !!chart.byId('anTeamRobChartCaption')], [null, true], 'another assessor: the chart is there, the sentence is not');
  /* What makes the sentence: the person asked for is the one who recorded, and the old record is either for this result scope or for all of them. */
  const f = purePage();
  const ask = {whose: {kind: 'reviewer', value: 'owner'}, scope: {scope: {comparison: 'A vs B', outcome: 'Death', timepoint: '12 months'}}};
  assert.deepEqual([
    f.legacyViewBlocked(ask, legacy), f.legacyViewBlocked({...ask, whose: {kind: 'consensus', value: 'c'}}, legacy),
    f.legacyViewBlocked({...ask, whose: {kind: 'reviewer', value: 'zhang'}}, legacy),
    f.legacyViewBlocked({...ask, scope: {scope: {comparison: 'A vs B', outcome: 'Pain', timepoint: ''}}}, [legacy[0]]),
    f.legacyViewBlocked({...ask, scope: {scope: {comparison: 'A vs B', outcome: 'Pain', timepoint: ''}}}, [legacy[1]]),
    f.legacyViewBlocked(null, legacy), f.legacyViewBlocked(ask, null)], [true, false, false, false, true, false, false]);
  assert.deepEqual(plain(f.legacyRows(null, DATA)), []);
});

test('under the comparison there is one way per assessor to the complete appraisal of the source report of the assessment: it hands the report of that assessment to the old editor; without the old editor on the page the way is there and does nothing', async () => {
  const opened = [];
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS,
    globals: {AnalysisRobEditor: {openCompleteAppraisal: async key => { opened.push(key); return true; }}}});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobCompare-0'));
  const ways = page.byId('anTeamRobCompareAppraise');
  /* The assessor columns of the table and the ways under it are the same people, in the same order. */
  const first = page.host.querySelector('#anTeamRobCompareBody').querySelector('tbody').querySelectorAll('tr')[0];
  const who = [...first.children].filter(cell => cell.tag === 'td' && cell.getAttribute('data-an-team-who')).map(cell => cell.getAttribute('data-an-team-who'));
  const buttons = [...ways.children];
  assert.deepEqual(buttons.map(way => way.children[0].textContent), who);
  for (const way of buttons) {
    const record = PROGRESS_RECORDS.find(item => item.record_id === way.getAttribute('data-an-team-appraise'));
    assert.deepEqual([record.reviewer_id, way.children[1].textContent, way.getAttribute('aria-label')],
      [way.children[0].textContent, '打开来源报告的完整评价', way.children[0].textContent + ': 打开来源报告的完整评价']);
    await page.click(way);
    assert.equal(opened.at(-1), record.source.report_id, 'the source report of that assessment');
  }
  assert.equal(opened.length, buttons.length);
  /* The old editor hands that function on by name (it takes the source as its word): pinned on its
     text here; what it does with the source is seen in the real browser. */
  assert.match(read('analysis_rob_editor.js'), /window\.AnalysisRobEditor=\{save,loaded,openCompleteAppraisal\};\n/);
  assert.match(read('analysis_rob_editor.js'), /appraisalButton\.addEventListener\('click',\(\)=>openCompleteAppraisal\(\)\);/);
  const bare = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await bare.show(TOOL);
  await bare.click(bare.byId('anTeamRobCompare-0'));
  await bare.click(bare.byId('anTeamRobCompareAppraise').children[0]);
});

/* ---------- The review asked again while a record is being saved (the list of the records is read
   before the save lands and comes back after it). ---------- */
/* A request held before it is answered, until the test lets it go. */
const heldGate = () => { let release; const held = {promise: new Promise(resolve => { release = resolve; })}; held.release = () => release(); return held; };
/* What the page throws while the test runs: a rejection nobody caught on the page. */
const listening = async run => {
  const faults = [];
  const listen = reason => faults.push(String(reason?.message || reason));
  process.on('unhandledRejection', listen);
  try { await run(); } finally { process.removeListener('unhandledRejection', listen); }
  return faults;
};
test('a list of the records read before a consensus was saved, coming back after the save, does not take the saved consensus away, whichever answer comes first and though the catalog is slow: no script error, and the focus comes back to the row of the consensus', async () => {
  const run = async order => {
    const held = {save: null, list: null, catalog: null};
    let lists = 0, catalogs = 0;
    const hold = (url, opts = {}) => {
      if (url.endsWith('/consensus')) return held.save = heldGate();
      if ((opts.method || 'GET') === 'GET' && url.endsWith(RECORDS) && ++lists > 1 && order !== 'catalog held') return held.list = heldGate();
      if (url.endsWith(CATALOG) && ++catalogs > 1 && order === 'catalog held') return held.catalog = heldGate();
      return null;
    };
    const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, hold});
    await page.show(TOOL);
    await page.click(page.byId('anTeamRobRecord-0'));
    await page.click(page.byId('anTeamRobBase-1'));
    await page.fill('consensus_rationale', 'Agreed on a call.');
    /* The save is on its way, and the server has not kept it yet, when the core data of the analysis
       page arrive: the review is asked again, and the list is read as it is now, without the consensus. */
    page.byId('anTeamRobConsensusSave').dispatchEvent({type: 'click'});
    await flush();
    assert.ok(held.save, 'the save was sent');
    const faults = await listening(async () => {
      page.fire('reviewflow:analysis-core-loaded', {});
      await flush();
      assert.ok(held[order === 'catalog held' ? 'catalog' : 'list'], 'the review was asked again while the save was on its way: ' + order);
      assert.equal(page.shared.role(), 'reconciler', 'while the answer is on its way the card does not forget who the one who asks is: ' + order);
      /* The orders in which the two answers may come. */
      if (order === 'list first') { held.list.release(); await flush(); held.save.release(); }
      else if (order === 'save first') { held.save.release(); await flush(); held.list.release(); }
      else { held.save.release(); await flush(); held.catalog.release(); }
      await flush();
    });
    assert.deepEqual(faults, [], 'no script error on the page: ' + order);
    /* The saved consensus is in the list of the consensus records and in the progress, and the focus is on its row. */
    assert.equal(page.byId('anTeamRobConsensusStatus').textContent, '共识已保存（第 1 版）。', order);
    assert.deepEqual(consensusRows(page).map(row => row.state), ['done', 'done', 'stale'], order);
    assert.equal(page.byId('anTeamRobConsensus-0-revise').focused, true, 'the focus comes back to the row of the consensus: ' + order);
    await page.click(page.byId('anTeamRobTab-overview'));
    assert.equal(page.byId('anTeamRobSummary').textContent, '共 7 个研究范围，已达成共识 2 个，可核对 0 个，评估未完成 2 个。', 'the progress counts it: ' + order);
    /* Asked again once more, after the save: the server's own list holds it now. */
    await page.click(page.byId('anTeamRobTab-consensus'));
    page.fire('reviewflow:analysis-core-loaded', {});
    await flush();
    assert.deepEqual(consensusRows(page).map(row => row.state), ['done', 'done', 'stale'], 'and it stays: ' + order);
  };
  for (const order of ['list first', 'save first', 'catalog held']) await run(order);
});

test('asked again while the tab of the consensus records is on screen: the list stays, nothing is cleared, no script error, and the focus comes back to the control that had it', async () => {
  let release, asks = 0;
  const held = {promise: new Promise(resolve => { release = resolve; }), release: () => release()};
  const hold = url => url.endsWith(CATALOG) && ++asks > 1 ? held : null;
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, hold});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-0'));
  await page.click(page.byId('anTeamRobBase-1'));
  await page.fill('consensus_rationale', 'Agreed on a call.');
  await page.click(page.byId('anTeamRobConsensusSave'));
  assert.equal(page.byId('anTeamRobConsensus-0-revise').focused, true);
  const before = consensusRows(page).map(row => row.cells.join('|'));
  const banner = page.banner().textContent, tabs = page.tabKeys();
  page.byId('anTeamRobConsensus-0-revise').focus();
  const faults = await listening(async () => {
    page.fire('reviewflow:analysis-core-loaded', {});
    await flush();
    /* While the answer is on its way the list stays on screen, as it was. */
    assert.deepEqual(consensusRows(page).map(row => row.cells.join('|')), before, 'the list stays on screen');
    assert.equal(page.status(), '', 'nothing says it is loading over it');
    assert.equal(page.shared.role(), 'reconciler', 'and the card does not forget who the one who asks is');
    held.release();
    await flush();
  });
  assert.deepEqual(faults, [], 'no script error on the page');
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, 2, 'the review was asked again');
  assert.deepEqual([page.banner().textContent, page.tabKeys()], [banner, tabs], 'the banner and the tabs are as they were');
  assert.deepEqual(consensusRows(page).map(row => row.cells.join('|')), before, 'drawn again, the same');
  assert.equal(page.byId('anTeamRobConsensus-0-revise').focused, true, 'the focus comes back to the row that had it');
});

test('a drawing that throws while the review is asked again does not leave the card waiting for ever: the error is said, and the next asking works', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  const asked = () => page.calls.filter(url => url.endsWith(CATALOG)).length;
  const before = asked();
  /* The third time the card looks where it is (the first is the guard of the event, the second the
     guard before the asking, the third the drawing at its start) the page breaks. */
  const workspace = page.sandbox.window.RFAnalysisWorkspace, route = page.route;
  let looks = 0, armed = true;
  workspace.currentRoute = () => { if (armed && ++looks === 3) { armed = false; throw new Error('the drawing broke'); } return route; };
  const faults = await listening(async () => { page.fire('reviewflow:analysis-core-loaded', {}); await flush(); });
  assert.deepEqual(faults, [], 'the break is caught: no script error on the page');
  assert.equal(page.status(), 'the drawing broke', 'said as it came');
  assert.equal(asked(), before, 'nothing was asked in that round');
  workspace.currentRoute = () => route;
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  assert.equal(asked(), before + 1, 'the card is not left waiting: the next asking goes through');
  assert.equal(page.status(), '');
  assert.ok(page.byId('anTeamRobSummary'), 'and the progress is drawn again');
});

/* ---------- A run of the analysis, then a control changed: the result gives way. ---------- */
test('after a run, each of the six controls of the analysis, changed, gives the result up: the table, the caption, the status line and a saved analysis being viewed go, and the control keeps its place (so the focus stays on it)', async () => {
  const other = {...SENS_SCOPE, comparison: 'A vs C', results: [version(64, 'Delta 2023', 1, 'MD', true)]};
  const quadas = record({record_id: 'q-alpha', study_id: 'Alpha 2020', ...inStratum(SENS_SCOPE), framework: 'QUADAS-2', tool_version: '2011', variant: 'standard',
    result_links: [{result_id: 61, effect_version_id: '1'}], domains: Object.fromEntries(QUADAS_KEYS.map(key => [key, saidCell('low', 'plausible')])), overall: null});
  /* A request of the analysis, held when a test arms it, until the test lets it go. */
  let armed = null;
  const page = await harness({me: ADJUDICATOR, catalog: {...SENS_DATA, strata: [SENS_SCOPE, other], studies: [...SENS_DATA.studies, {study_id: 'Delta 2023', label: 'Delta study', reports: []}]},
    records: [...SENS_RECORDS, quadas, consensusOf('c-q', 'Alpha 2020', [quadas], {consensus_set_id: 'consensus-QUADAS-2.2011.standard', framework: 'QUADAS-2', tool_version: '2011', variant: 'standard', overall: null})],
    hold: url => armed && url.endsWith('/sensitivity') ? armed : null});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  /* Nothing of a result on screen: read as five empty things. */
  const gone = () => { const shown = sensitivityShown(page); return [shown.rows, shown.caption, shown.viewing, shown.status, shown.studies]; };
  const EMPTY = [null, null, null, '', null];
  const run = async word => { await tick(page, word); await page.click(page.byId('anTeamRobSenRun')); assert.notDeepEqual(gone(), EMPTY, 'a result is on screen'); };
  await run('high');
  /* A saved analysis being viewed is a result on screen too. */
  await page.click(page.byId('anTeamRobRun-0-view'));
  assert.match(sensitivityShown(page).viewing, /^查看：/, 'the saved analysis is being viewed');
  /* Each control, changed: the result goes; the control is the same node as before. */
  const changes = [['anTeamRobSenModel', 'fixed'], ['anTeamRobSenInterval', 'hksj'], ['anTeamRobSenTarget', ROB2_KEYS[2]], ['anTeamRobSenWhose', 'reviewer:zhang'],
    ['anTeamRobSenScope', scopeKeyOf(other)], ['anTeamRobSenScope', scopeKeyOf(SENS_SCOPE)], ['anTeamRobSenTool', toolKey(QUADAS_TOOL)]];
  for (const [id, value] of changes) {
    const node = page.byId(id);
    await choose(page, id, value);
    assert.deepEqual(gone(), EMPTY, id + ' changed: the result, the caption, the status line and the analysis being viewed are gone');
    assert.equal(page.byId(id), node, 'the control is the same node: whatever had the focus on it keeps it');
    if (id === 'anTeamRobSenTool') break;
    /* The pair the page refuses is left before the next run. */
    if (id === 'anTeamRobSenModel') await choose(page, id, 'random');
    if (id === 'anTeamRobSenInterval') await choose(page, id, 'normal');
    await run(id === 'anTeamRobSenTarget' ? 'low' : 'high');
  }
  /* A control changed while the analysis was on its way: what comes back is of what was asked before, and is not shown. */
  await choose(page, 'anTeamRobSenTool', toolKey(ROB2_TOOL));
  await tick(page, 'high');
  let release;
  armed = {promise: new Promise(resolve => { release = resolve; })};
  page.byId('anTeamRobSenRun').dispatchEvent({type: 'click'});
  await flush();
  assert.notEqual(sensitivityShown(page).status, '', 'the analysis is on its way, and says so');
  await choose(page, 'anTeamRobSenModel', 'fixed');
  /* The analysis is still on its way (said so); nothing of a result is on screen. */
  assert.deepEqual(gone().slice(0, 3), [null, null, null], 'the control changed: nothing of a result is on screen');
  assert.equal(sensitivityShown(page).status, '正在计算…', 'and the analysis on its way is still said to be');
  armed = null;
  release();
  await flush();
  assert.deepEqual(gone(), EMPTY, 'and the answer of what was asked before is not shown');
});

/* ---------- When a record was recorded, in the machine's own time zone. ---------- */
test('the list of the consensus records says when each was recorded in the machine\'s own time zone: the server\'s time (UTC with its offset) as the machine reads it, and a time without an offset is the server\'s too', () => {
  const f = purePage();
  assert.equal(f.recordWhen('2026-12-16T16:05:00+00:00'), FULL_WHEN_OF('2026-12-16T16:05:00+00:00'), 'the server\'s time in the machine\'s own zone');
  assert.equal(f.recordWhen('2026-12-16T16:05:00Z'), FULL_WHEN_OF('2026-12-16T16:05:00Z'), 'with a Z as well');
  assert.equal(f.recordWhen('2026-12-16T16:05:00'), FULL_WHEN_OF('2026-12-16T16:05:00Z'), 'without an offset: the server\'s (UTC), not read as the machine\'s');
  assert.equal(f.recordWhen('2026-12-16T16:05:00.123'), FULL_WHEN_OF('2026-12-16T16:05:00Z'), 'with fractions as well');
  assert.deepEqual([f.recordWhen(''), f.recordWhen(null), f.recordWhen('not a time')], ['', '', 'not a time'], 'nothing or nonsense: as it came');
  assert.equal(f.runWhen('2026-12-16T16:05:00'), WHEN_OF('2026-12-16T16:05:00Z'), 'the saved analyses say the same time without the year');
});

/* ---------- A role changed while the card is on screen; the review asked again while a form is
   being filled; the focus after a save and after a redraw. ---------- */
/* The catalog held from the second time it is asked for. */
const heldCatalog = () => {
  let release, asks = 0;
  const held = {promise: new Promise(resolve => { release = resolve; }), release: () => release()};
  return {hold: url => url.endsWith(CATALOG) && ++asks > 1 ? held : null, held};
};

test('the focus comes back, after the review was asked again, to a control of the consensus form whose field name has no colon, and to a box of what to exclude on', async () => {
  const {hold, held} = heldCatalog();
  const page = await harness({me: ADJUDICATOR, catalog: SENS_DATA, records: SENS_RECORDS, hold});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-0'));
  page.control('consensus_rationale').focus();
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  held.release();
  await flush();
  assert.equal(page.control('consensus_rationale').focused, true, 'the note of the consensus has the focus again');
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  page.host.querySelector('[data-an-team-exclude="high"]').focus();
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  held.release();
  await flush();
  assert.equal(page.host.querySelector('[data-an-team-exclude="high"]').focused, true, 'and the box of what to exclude on');
});

test('a form being filled stays on screen while the review is asked again: the tabs stay, nothing is cleared, what is typed meanwhile goes in, and the focus stays in the field', async () => {
  const {hold, held} = heldCatalog();
  const page = await harness({me: CODER, catalog: DATA, records: [record()], hold});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-1-start'));
  await page.fill('tool', toolKey(MAPPINGS[2]));
  const field = await page.fill('rationale:randomization process', 'typed before');
  const tabs = page.tabs(), strip = page.tabKeys(), banner = page.banner().textContent;
  field.focus();
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  assert.deepEqual([page.tabKeys(), page.tabs() === tabs, page.banner().textContent, !!page.byId('anTeamRobForm'), page.status()], [strip, true, banner, true, ''], 'the tabs are the same nodes, the banner stays, the form is on screen and nothing says it is loading');
  const during = await page.fill('rationale:missing outcome data', 'typed while the answer was on its way');
  during.focus();
  held.release();
  await flush();
  assert.ok(page.byId('anTeamRobForm'), 'the form is drawn again');
  assert.equal(page.control('rationale:missing outcome data').value, 'typed while the answer was on its way');
  assert.equal(page.control('rationale:randomization process').value, 'typed before');
  assert.equal(page.control('rationale:missing outcome data').focused, true, 'the focus stays in the field that had it');
});

test('the list of one\'s own assessments sits in the scroll container of the card\'s own, so that the analysis page\'s script does not move it (and the focus after a save stays on the row)', async () => {
  const page = await harness({me: CODER, catalog: DATA, records: [record()]});
  await page.show(TOOL);
  const wrapperOf = () => { const table = page.host.querySelector('#anTeamRobMine').querySelector('table'); return [table.parentElement.className, table.parentElement.tabIndex, table.parentElement.getAttribute('aria-label'), table.parentElement.parentElement.className]; };
  assert.deepEqual(wrapperOf(), ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动', 'an-team-rob-mine'], 'born inside the container of the card\'s own');
  await page.click(page.byId('anTeamRobAct-1-start'));
  await page.fill('tool', toolKey(MAPPINGS[2]));
  await fillNew(page, 1);
  await page.click(page.byId('anTeamRobSave'));
  assert.equal(page.byId('anTeamRobAct-1-edit').focused, true, 'the focus is on the row of the assessment saved');
  assert.deepEqual(wrapperOf().slice(0, 3), ['an-team-rob-scroll rf-table-scroll', '0', '表格可横向滚动'], 'and the table drawn again is inside one too');
});

/* ---------- A role changed while the card is on screen ---------- */
test('a role changed while the card is on screen: the card asks the team and the review again by itself and the banner and the tabs follow the new role; a form being filled is not taken off the screen while the answers are on their way', async () => {
  const {hold: catalogHeld, held} = heldCatalog();
  /* The team is asked again first: from the second time on, that answer is held too. */
  let releaseTeam = () => {}, teamAsks = 0;
  const teamHeld = {promise: new Promise(resolve => { releaseTeam = resolve; }), release: () => releaseTeam()};
  const hold = url => url.endsWith('/team-progress') && ++teamAsks > 1 ? teamHeld : catalogHeld(url);
  const page = await harness({me: CODER, catalog: DATA, records: [record()], hold});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-1-start'));
  await page.fill('tool', toolKey(MAPPINGS[2]));
  const field = await page.fill('rationale:randomization process', 'typed before');
  field.focus();
  /* The coder is made the adjudicator (the catalog says so from now on). */
  page.served.me = {...CODER, can_reconcile: true};
  const asked = page.calls.filter(url => url.endsWith(CATALOG)).length;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  /* While the team is asked again nothing of the card is emptied: the tabs, the banner, the form and what was typed. */
  const asItWas = () => [page.tabKeys(), page.banner().textContent.startsWith('您是编码者'), !!page.byId('anTeamRobForm'), page.status()];
  assert.deepEqual(asItWas(), [['mine'], true, true, ''], 'while the team is asked again');
  /* The page draws its workspace again meanwhile: the card is as it was (the team of the task on screen is still known). */
  page.fire('reviewflow:workspace-changed', {});
  await flush();
  assert.deepEqual(asItWas(), [['mine'], true, true, ''], 'and while the page draws its workspace again meanwhile');
  teamHeld.release();
  await flush();
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, asked + 1, 'the review is asked again by itself');
  assert.equal(page.control('rationale:randomization process').focused, true, 'the focus is still in the field that had it');
  /* While the answer is on its way the card stays as it was. */
  await page.fill('rationale:missing outcome data', 'typed while the answer was on its way');
  assert.ok(page.byId('anTeamRobForm'), 'the form is not taken off the screen while the answer is on its way');
  assert.deepEqual(page.tabKeys(), ['mine'], 'the tabs stay meanwhile');
  assert.equal(page.status(), '');
  held.release();
  await flush();
  assert.deepEqual(page.tabKeys(), VIEW, 'the tabs are the adjudicator\'s now');
  assert.equal(page.shared.role(), 'reconciler');
  assert.equal(page.banner().textContent.startsWith('您是核对员'), true, 'the banner follows the role');
  /* And back: the adjudicator\'s role is taken away; the coder\'s tab is back with the form and what was typed. */
  page.served.me = {...CODER};
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.deepEqual([page.tabKeys(), page.shared.role()], [['mine'], 'coder']);
  assert.equal(page.banner().textContent.startsWith('您是编码者'), true, 'the banner is the coder\'s again');
  assert.ok(page.byId('anTeamRobForm'), 'the form of the coder\'s own is on screen again');
  assert.equal(page.control('rationale:missing outcome data').value, 'typed while the answer was on its way', 'with what was typed meanwhile');
  assert.equal(page.control('rationale:randomization process').value, 'typed before');
});

test('a role changed again while the review was being asked again: the answer on its way was read before the change, so the review is asked once more when it is in, and the card follows the latest role', async () => {
  const {hold, held} = heldCatalog();
  const page = await harness({me: CODER, catalog: DATA, records: [record()], hold});
  await page.show(TOOL);
  const asked = page.calls.filter(url => url.endsWith(CATALOG)).length;
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  /* The coder is made the adjudicator while the catalog asked for is still on its way. */
  page.served.me = {...CODER, can_reconcile: true};
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.deepEqual([page.shared.role(), page.tabKeys()], ['coder', ['mine']], 'while the answer is on its way the card is as it was');
  held.release();
  await flush();
  assert.equal(page.calls.filter(url => url.endsWith(CATALOG)).length, asked + 2, 'asked once more when that answer is in');
  assert.deepEqual([page.shared.role(), page.tabKeys()], ['reconciler', VIEW], 'the card follows the latest role');
});

/* ---------- What a failed synthesis says; a team with 2×2 tables only. ---------- */
test('a team whose results are 2×2 tables only: the tab of the sensitivity analysis says that there is nothing here, and why (the sentence of what this version does not do)', async () => {
  /* No effect version in the catalog: the server lists the result scopes of effect sizes only. */
  const page = await harness({me: ADJUDICATOR, catalog: {...SENS_DATA, strata: []}, records: SENS_RECORDS});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobTab-sensitivity'));
  assert.deepEqual([page.byId('anTeamRobSensitivityNothing')?.textContent, page.byId('anTeamRobSensitivityLimit')?.textContent],
    [zhOf('robTeam.empty'), zhOf('robTeam.sensitivity_limit')], 'nothing here, and the sentence that says why');
  assert.equal(page.byId('anTeamRobSensitivityBody'), null, 'no controls and no list of the saved analyses');
});

/* ---------- A consensus one of whose sources is gone: the way to revise it is grey in the progress too. ---------- */
test('a consensus one of whose sources is gone: the way to revise it is grey in the progress too, with the reason said, as it is in the list of the consensus records', async () => {
  const ownerDone = record({record_id: 'owner-done', study_id: 'Done 2019', reviewer_id: 'owner', created_by: 'owner', updated_by: 'owner', ...THIRD});
  const data = {...PROGRESS_DATA, assessors: [...PROGRESS_DATA.assessors, {user_id: 9, username: 'owner'}]};
  const everyone = [...PROGRESS_RECORDS.filter(row => !['c-done', doneZhang.record_id, doneLi.record_id].includes(row.record_id)), doneZhang, doneLi, ownerDone,
    consensusOf('c-done', 'Done 2019', [doneZhang, doneLi, ownerDone])];
  /* Li's assessment of the Done study is deleted after the consensus was recorded. */
  const page = await harness({me: ADJUDICATOR, catalog: data, records: everyone.filter(row => row.record_id !== doneLi.record_id)});
  await page.show(TOOL);
  const at = progressRows(page).findIndex(row => row.cells[0] === 'Done study');
  assert.ok(at >= 0, 'the row of the Done study is in the progress');
  const button = page.byId('anTeamRobRecord-' + at);
  assert.deepEqual([button.textContent, button.disabled, button.title, button.getAttribute('aria-description')],
    [zhOf('robTeam.revise_consensus'), true, zhOf('robTeam.source_missing'), zhOf('robTeam.source_missing')], 'grey, and the reason said both ways');
  /* The same in the list of the consensus records. */
  await page.click(page.byId('anTeamRobTab-consensus'));
  const revise = page.byId('anTeamRobConsensus-0-revise');
  assert.deepEqual([revise.textContent, revise.disabled, revise.title], [zhOf('robTeam.revise_consensus'), true, zhOf('robTeam.source_missing')]);
  /* And with the assessment back, both are ways again. */
  page.served.records.push(doneLi);
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  await page.click(page.byId('anTeamRobTab-overview'));
  assert.deepEqual([page.byId('anTeamRobRecord-' + at).disabled, page.byId('anTeamRobRecord-' + at).title], [false, '']);
});

/* ---------- Asked again while the form of an assessment is open: the controls of the form stay. ---------- */
test('asked again while the form of an assessment is open: the controls of the form stay the nodes they were (a press on the save ends where it began, the field being typed in keeps its place and the focus), and the list above is drawn again', async () => {
  const {hold, held} = heldCatalog();
  const page = await harness({me: CODER, catalog: DATA, records: [record()], hold});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobAct-0-edit'));
  const save = page.byId('anTeamRobSave'), field = await page.fill('rationale:randomization process', 'typed before the review was asked again');
  const form = page.byId('anTeamRobForm'), scope = page.byId('anTeamRobScope'), list = page.byId('anTeamRobMine').querySelector('table');
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  await page.fill('rationale:missing outcome data', 'typed while the answer was on its way');
  held.release();
  await flush();
  assert.ok(page.byId('anTeamRobMine'), 'the tab is there');
  assert.notEqual(page.byId('anTeamRobMine').querySelector('table'), list, 'the list is drawn again');
  assert.notEqual(page.byId('anTeamRobScope'), scope, 'and the choice of the result scope');
  assert.equal(page.byId('anTeamRobForm'), form, 'the form is the same node');
  assert.equal(page.byId('anTeamRobSave'), save, 'and so is its save');
  assert.equal(page.control('rationale:randomization process'), field, 'and the field that was being typed in');
  assert.equal(field.value, 'typed before the review was asked again', 'with what was typed');
  assert.equal(page.control('rationale:missing outcome data').value, 'typed while the answer was on its way');
  assert.equal(page.control('rationale:missing outcome data').focused, true, 'the focus never left the field');
  /* A form drawn again for another record, or after a reload of its own, is drawn whole. */
  await page.click(save);
  assert.deepEqual(page.writes.map(write => write.method), ['PATCH'], 'the save pressed on the node that stayed is made');
  assert.equal(page.byId('anTeamRobForm').hidden, true, 'and the form closes');
});

test('the page calls no method of an array on the children of an element: in a browser they are a collection without them (the small page of these tests has an array there, and let one pass)', () => {
  const called = [...read('analysis_rob_shared.js').matchAll(/\.children\.(filter|map|slice|forEach|find|findIndex|some|every|reduce|flat|includes|indexOf|at)\b/g)].map(match => match[0]);
  assert.deepEqual(called, [], 'spread the children first, as the page does where it chooses among them');
});

test('the adjudicator does not keep one of three sources: its column goes from the table and the way to start from it is not offered, the controls of the consensus stay the nodes they were with what was filled, and the focus stays on the box; kept again, the column is back and works', async () => {
  const wang = record({record_id: 'wang-Chen 2021', reviewer_id: 'wang', created_by: 'wang', updated_by: 'wang',
    domains: {...record().domains, 'randomization process': {type: 'risk_of_bias', status: 'recorded', judgement: 'some concerns', rationale: 'wang was unsure'}}});
  const page = await harness({me: ADJUDICATOR, catalog: {...PROGRESS_DATA, assessors: [...PROGRESS_DATA.assessors, {user_id: 9, username: 'wang'}]},
    records: [...PROGRESS_RECORDS, wang]});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-0'));
  assert.deepEqual(consensusHead(page).slice(0, 5), ['评估域', 'li', 'wang', 'zhang', '共识 *'], 'three sources, three columns');
  assert.deepEqual(formLines(page).map(line => line.sources.length), [3, 3, 3, 3, 3, 3]);
  assert.ok(formLines(page)[0].sources[1].endsWith('wang was unsure采用此评估'), 'the column of the third source says its reason');
  /* A judgement and a reason of the consensus are put first: they must come through the columns being drawn again. */
  const select = page.control('cdomain:randomization process'), reason = page.control('crationale:randomization process');
  await page.fill('cdomain:randomization process', 'low');
  await page.fill('crationale:randomization process', 'agreed on the process');
  const box = page.control('csources').querySelectorAll('input')[1];
  box.focus(); box.checked = false; await box.dispatchEvent({type: 'change'}); await flush();
  assert.deepEqual(consensusHead(page).slice(0, 4), ['评估域', 'li', 'zhang', '共识 *'], 'the column of the source not kept is gone from the head');
  assert.deepEqual(formLines(page).map(line => line.sources.length), [2, 2, 2, 2, 2, 2], 'and from every line');
  assert.deepEqual(formLines(page)[0].sources, ['低because采用此评估', '低because采用此评估'], 'the cells kept are those of the sources kept');
  assert.deepEqual([page.control('cdomain:randomization process'), page.control('crationale:randomization process')], [select, reason], 'the controls of the consensus are the nodes they were');
  assert.deepEqual([select.value, reason.value], ['low', 'agreed on the process'], 'with what was put in them');
  assert.equal(box.focused, true, 'the focus stays on the box');
  assert.deepEqual(page.host.querySelector('#anTeamRobConsensus').querySelectorAll('button').filter(b => b.id.startsWith('anTeamRobBase-')).map(b => b.disabled),
    [false, true, false], 'the way to start from the source not kept is not offered; the other two are');
  /* Kept again: the column is back where it was, and its way to take it fills the controls where they are. */
  box.checked = true; await box.dispatchEvent({type: 'change'}); await flush();
  assert.deepEqual(consensusHead(page).slice(0, 5), ['评估域', 'li', 'wang', 'zhang', '共识 *'], 'the column is back in its place');
  assert.deepEqual(formLines(page).map(line => line.sources.length), [3, 3, 3, 3, 3, 3]);
  assert.equal(page.byId('anTeamRobBase-1').disabled, false, 'and the source can serve as a draft again');
  await page.click(page.byId('anTeamRobUse-0-1'));
  assert.deepEqual([select.value, reason.value], ['some concerns', 'wang was unsure'], 'taken for the first domain from the column that came back');
  assert.equal(page.control('cdomain:randomization process'), select, 'the control is the same node still');
});

for (const [row, method] of [[0, 'POST'], [4, 'PATCH']]) {
  test(`A refresh keeps the adjudicator's active consensus controls and saves exactly once (${method})`, async () => {
    const {hold, held} = heldCatalog();
    const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, hold});
    await page.show(TOOL);
    await page.click(page.byId('anTeamRobRecord-' + row));
    if (method === 'POST') await page.click(page.byId('anTeamRobBase-0'));
    const save = page.byId('anTeamRobConsensusSave');
    const field = page.control('crationale:randomization process');
    page.fire('reviewflow:analysis-core-loaded', {});
    await flush();
    const note = await page.fill('consensus_rationale', 'Agreed while refreshing');
    held.release();
    await flush();
    assert.ok(page.byId('anTeamRobConsensusSave') === save, 'the pressed button stays mounted');
    assert.ok(page.control('consensus_rationale') === note && note.focused, 'the note keeps focus');
    assert.ok(page.control('crationale:randomization process') === field, 'the domain editor stays mounted');
    assert.equal(note.value, 'Agreed while refreshing');
    await page.click(save);
    assert.deepEqual(page.writes.map(write => write.method), [method]);
    assert.ok(!page.byId('anTeamRobConsensusSave'), 'the form is closed');
  });
}

test('Rechecking an open consensus refreshes the source judgements without replacing the editor', async () => {
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-0'));
  const note = await page.fill('consensus_rationale', 'Keep these words');
  const source = page.served.records.find(item => item.reviewer_id === 'li' && item.study_id === 'Chen 2021');
  source.revision++;
  source.domains['randomization process'].rationale = 'Updated by reviewer';
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  assert.ok(page.control('consensus_rationale') === note && note.focused);
  assert.equal(note.value, 'Keep these words');
  assert.match(formLines(page)[0].sources[0], /Updated by reviewer/);
  await page.click(page.byId('anTeamRobUse-0-0'));
  assert.equal(page.control('crationale:randomization process').value, 'Updated by reviewer');
  const box = page.control('csources').querySelectorAll('input')[0];
  box.checked = false;
  await box.dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(formLines(page).map(line => line.sources.length), [1, 1, 1, 1, 1, 1]);
  box.focus();
  page.fire('reviewflow:analysis-core-loaded', {});
  await flush();
  assert.ok(box === page.control('csources').querySelectorAll('input')[0] && box.focused && !box.checked);
  assert.equal(page.byId('anTeamRobBase-0').disabled, true);
  assert.equal(page.writes.length, 0);
});

test('An owner losing adjudication can no longer save an open consensus, even from the old button', async () => {
  const {hooks, globals} = draftHooks();
  const me = {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true};
  const page = await harness({me, ownerRole: 'reconciler', catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, globals});
  await page.show(TOOL);
  await page.click(page.byId('anTeamRobRecord-4'));
  const save = page.byId('anTeamRobConsensusSave');
  await page.fill('consensus_rationale', 'Under review');
  page.ownerRole(null);
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.equal(page.shared.role(), 'owner');
  assert.ok(!page.byId('anTeamRobConsensusSave'), 'only the read-only list remains');
  await page.click(save);
  const edit = hooks.get('team-rob-consensus');
  assert.equal(edit.dirty(), true);
  assert.equal(await edit.save(), false);
  assert.equal(page.writes.length, 0);
  page.ownerRole('reconciler');
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.equal(page.control('consensus_rationale').value, 'Under review');
  await page.click(save);
  assert.equal(page.writes.length, 0, 'a detached button cannot save a reopened form');
});

function draftHooks() {
  const hooks = new Map();
  const WorkflowControls = {registerDraft: (name, draft) => hooks.set(name, draft)};
  return {hooks, globals: {WorkflowControls}};
}

test('The team assessment guard follows changes, recovery, save and discard', async () => {
  const {hooks, globals} = draftHooks();
  const storage = new Map();
  const page = await harness({me: CODER, catalog: DATA, records: [record()], storage, globals});
  await page.show(TOOL);
  const edit = hooks.get('team-rob-assessment');
  assert.ok(edit, 'the assessment registers with the shared guard');
  await page.click(page.byId('anTeamRobAct-0-edit'));
  assert.equal(edit.dirty(), false);
  const name = 'rationale:randomization process';
  const initial = page.control(name).value;
  await page.fill(name, 'first line\nsecond line');
  assert.equal(edit.dirty(), true);
  assert.equal(page.control(name).value, 'first line\nsecond line');
  await page.fill(name, initial);
  assert.equal(edit.dirty(), false);
  await page.fill(name, 'kept across a page reload');
  const next = draftHooks();
  const restored = await harness({me: CODER, catalog: DATA, records: [record()], storage, globals: next.globals});
  await restored.show(TOOL);
  const loaded = next.hooks.get('team-rob-assessment');
  assert.equal(loaded.dirty(), true);
  assert.equal(restored.control(name).value, 'kept across a page reload');
  assert.equal(await loaded.save(), true);
  assert.equal(loaded.dirty(), false);
  assert.equal(restored.writes.length, 1);
  await restored.click(restored.byId('anTeamRobAct-0-edit'));
  await restored.fill(name, 'unwanted change');
  loaded.discard();
  assert.equal(loaded.dirty(), false);
  assert.deepEqual(restored.drafts(), []);
  assert.equal(restored.writes.length, 1);
  assert.equal(restored.effects.confirms.length, 0);
});

test('The owner banner follows permission to assess without granting permission to record consensus', async () => {
  const me = {user_id: 1, username: 'owner', is_owner: true, can_submit: false, can_reconcile: true};
  const page = await harness({me, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS});
  await page.show(TOOL);
  const original = page.banner().textContent;
  assert.match(original, /写评估，请先/);
  page.ownerRole('coder');
  page.me.can_submit = true;
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.equal(page.banner().textContent, '您是任务负责人兼评估者，可填写个人评估。如需记录或修改共识，请先在成员管理中为自己设置「核对员」角色。');
  assert.equal(page.byId('anTeamRobOwnerHint').hidden, false);
  assert.ok(page.tabKeys().includes('mine'));
  assert.equal(page.byId('anTeamRobRecord-0').disabled, true);
  page.me.can_submit = false;
  page.ownerRole(null);
  page.fire('reviewflow:team-role-changed', {task_id: 't1'});
  await flush();
  assert.equal(page.banner().textContent, original);
  assert.equal(page.byId('anTeamRobOwnerHint').hidden, true);
  assert.ok(!page.tabKeys().includes('mine'));
  assert.deepEqual(page.writes, []);
});

test('The consensus revision guard keeps edits on a refused save and drops them only when asked', async () => {
  const {hooks, globals} = draftHooks();
  const page = await harness({me: ADJUDICATOR, catalog: PROGRESS_DATA, records: PROGRESS_RECORDS, globals});
  await page.show(TOOL);
  const edit = hooks.get('team-rob-consensus');
  assert.ok(edit, 'the consensus registers with the shared guard');
  await page.click(page.byId('anTeamRobRecord-4'));
  assert.equal(edit.dirty(), false);
  await page.fill('consensus_rationale', '');
  assert.equal(edit.dirty(), true);
  assert.equal(await edit.save(), false);
  assert.equal(edit.dirty(), true);
  assert.equal(page.writes.length, 0);
  await page.fill('consensus_rationale', 'agreed');
  assert.equal(edit.dirty(), false);
  await page.fill('consensus_rationale', 'agreed again');
  assert.equal(edit.dirty(), true);
  assert.equal(page.control('consensus_rationale').value, 'agreed again');
  assert.equal(await edit.save(), true);
  assert.equal(edit.dirty(), false);
  assert.equal(page.writes.length, 1);
  await page.click(page.byId('anTeamRobConsensus-0-revise'));
  await page.fill('consensus_rationale', 'unwanted change');
  edit.discard();
  assert.equal(edit.dirty(), false);
  assert.equal(page.writes.length, 1);
  assert.equal(page.effects.confirms.length, 0);
});

test('The method menu follows a team offer that arrives after the task changed', () => {
  const source = read('workspace_shell.js');
  const listeners = new Map(), renders = [];
  const element = {setAttribute() {}};
  let offered = false;
  const context = {
    window: {AnalysisRobShared: {teamEntry: () => offered}},
    document: {getElementById: () => null, addEventListener: (event, handler) => listeners.set(event, handler)},
    getPage: () => ({id: 'analysis', label: 'Analysis'}),
    currentRoute: () => ({page: 'analysis', group: 'data', tool: 'risk-of-bias'}),
    S: {task: {name: 'Current'}, page: 'analysis'},
    RFLang: {get: () => 'en'}, T: text => text, taskLabel: {}, taskName: {}, taskContext: element,
    crumb: element, trail: {replaceChildren() {}}, close() {}, syncVocabulary() {},
    registry: {groups: [], group: id => ({id}), tool: id => ({id, group: 'data'}), routeFor: item => item,
      methods: () => [{label: 'Personal'}, {label: 'Team'}], offered: items => offered ? items : items.slice(0, 1)},
    makeLevel: value => { if (value.id === 'tool') renders.push(Array.from(value.items, item => item.label)); }
  };
  vm.runInNewContext(between('  const stageLast=', '  const crumb=', source)
    + '\n' + between('  function refresh(){', '  function focusDestination(', source)
    + '\n' + between("  document.addEventListener('reviewflow:analysis-view-changed'", "  window.addEventListener('resize'", source), context);
  context.refresh();
  const update = listeners.get('reviewflow:team-rob-offer-changed');
  assert.equal(typeof update, 'function');
  offered = true; update(); update();
  offered = false; update();
  assert.deepEqual(renders, [['Personal'], ['Personal', 'Team'], ['Personal']]);
});

test('The breadcrumb can list a team task before the owner role request finishes', async () => {
  let answerTask, answerRole;
  const task = {promise: new Promise(resolve => { answerTask = resolve; })};
  const role = {promise: new Promise(resolve => { answerRole = resolve; })};
  const page = await harness({hold: url => url.endsWith('/team-progress') ? task : url.endsWith('/business-role') ? role : null});
  const seen = [];
  page.sandbox.window.RFWorkspaceShell.refresh = () => seen.push(page.shared.teamEntry());
  answerTask();
  await flush();
  assert.equal(page.shared.teamEntry(), true);
  assert.deepEqual(seen, [true], 'the menu already knows about the team while the role request is pending');
  answerRole();
  await flush();
});

test('A restored assessment waits for the page to accept focus and respects a later focus choice', async () => {
  const storage = new Map();
  const start = await harness({me: CODER, catalog: DATA, storage});
  await start.show(TOOL);
  await start.click(start.byId('anTeamRobAct-1-start'));
  await start.fill('tool', toolKey(MAPPINGS[2]));
  const direct = await harness({me: CODER, catalog: DATA, storage});
  await direct.show(TOOL);
  assert.equal(direct.document.activeElement === direct.control('study'), true, 'the restored form accepts typing right away');
  for (const moved of [false, true]) {
    let notify, stopped = false;
    const container = {inert: true};
    class Observer {
      constructor(callback) { notify = callback; }
      observe(node, options) { assert.equal(node, container); assert.deepEqual(plain(options.attributeFilter), ['inert']); }
      disconnect() { stopped = true; }
    }
    const page = await harness({me: CODER, catalog: DATA, storage, globals: {MutationObserver: Observer}});
    const closest = page.host.closest.bind(page.host);
    page.host.closest = selector => selector === '[inert]' ? container : closest(selector);
    await page.show(TOOL);
    assert.equal(typeof notify, 'function', 'focus waits for the busy page');
    assert.notEqual(page.control('study').focused, true);
    if (moved) page.byId('anTeamRobTab-mine').focus();
    container.inert = false;
    notify();
    assert.equal(stopped, true);
    assert.equal(page.document.activeElement === (moved ? page.byId('anTeamRobTab-mine') : page.control('study')), true);
  }
});
