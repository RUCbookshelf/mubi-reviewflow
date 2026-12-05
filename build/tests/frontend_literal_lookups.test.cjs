'use strict';
/* Chinese string literals handed to a translate call must resolve in the
 * ten-language dictionary, whatever frontend file they sit in: T('…'), t('…'),
 * RFLang.t('…') and label('…') where label wraps a translate call. The
 * dictionary is rebuilt from the sources the way the engine registers it at
 * start-up, so a literal that exists only in the arabic table is reported as
 * well: arabic renders it, the other nine languages show the Chinese source.
 * Read-only: no browser, no network, nothing outside the repository.
 *
 * A call whose first argument is not a plain string literal, or that builds
 * its key by concatenation, cannot be judged statically. Such calls are
 * counted and skipped; their keys are only known at run time. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { test } = require('node:test');

const FRONTEND = path.join(__dirname, '../../custom_frontend');
const HTML = 'custom_frontend/index.html';
const LANG_CODES = ['zh-CN', 'en', 'fr', 'ru', 'es', 'ja', 'pt', 'de', 'sr', 'ko', 'ar'];
const CJK = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]/;
const INLINE_TABLES = { rows: 60, APP_ROWS: 1500, PRISMA_ROWS: 100 };   // lower bounds that prove the tables were read
const SCRIPT_TYPES = new Set(['', 'module', 'text/javascript', 'application/javascript']);
const REGEX_KEYWORDS = new Set(['return', 'typeof', 'instanceof', 'in', 'of', 'new', 'delete', 'void', 'do', 'else', 'yield', 'await', 'case', 'throw', 'if', 'while', 'for', 'with']);
const VM_TIMEOUT = 15000;
const REGISTER_CALL = /(?<![A-Za-z0-9_$])RFLang\s*\??\s*\.\s*register\s*\(/g;
const TRANSLATE_CALL = /(?<![A-Za-z0-9_$])(?:RFLang\s*\.\s*t|T|t|label)\s*\(/g;
const LITERAL_PREFIX_CALL = /(?<![A-Za-z0-9_$])(?:RFLang\s*\.\s*t|T|t)\s*\(\s*(["'])((?:[A-Za-z0-9_]+\.)+)\1\s*\+\s*[A-Za-z_$]/g;
const PREFIX_CONSTANT = /\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(["'])((?:[A-Za-z0-9_]+\.)+)\2/g;
const CONSTANT_PREFIX_CALL = /(?<![A-Za-z0-9_$])(?:RFLang\s*\.\s*t|T|t)\s*\(\s*([A-Za-z_$][\w$]*)\s*\+\s*[A-Za-z_$]/g;
const LABEL_ARROW = /(?<![A-Za-z0-9_$.])label\s*=\s*(?:\([^)]*\)|[A-Za-z0-9_$]+)\s*=>/g;
const ENGINE_SET = /(?<![A-Za-z0-9_$.])dictionary\s*\.\s*set\s*\(\s*(["'])((?:[^'"\\\n]|\\.)+)\1/g;

/* ---- source scanner ----
 * One pass classifies every character as code, comment, string, template text
 * or regular expression and collects the cooked string literals with their
 * offsets, so a lookup is never taken from a comment or a pattern. */
const CODE = 0, COMMENT = 1, STRING = 2, TEMPLATE = 3, REGEX = 4;

function scanSource(text) {
  const mask = new Uint8Array(text.length);
  const strings = new Map();   // offset of the opening quote -> { value, end }
  const frames = [];            // template literals suspended by a ${…} expression
  let mode = CODE;
  let literal = null;           // open string: { quote, start, value }
  let template = null;          // open template literal: { start, value, hasExpression }
  let lastSignificant = '';     // last non-blank code character
  let lastWord = '';            // identifier or keyword that ends at the cursor
  let parenKeyword = '';        // keyword that opened the innermost parenthesis
  const unescape = char => ({ n: '\n', t: '\t', r: '\r', b: '\b', f: '\f', v: '\v', 0: '\0' }[char] ?? char);
  const regexAllowed = () => {
    if (lastWord && REGEX_KEYWORDS.has(lastWord)) return true;
    if (lastSignificant === '') return true;
    if ('([{,;=:!&|?+-*%~^<>'.includes(lastSignificant)) return true;
    return lastSignificant === ')' && REGEX_KEYWORDS.has(parenKeyword);   // if (x) /pattern/
  };

  let i = 0;
  while (i < text.length) {
    const char = text[i];
    if (mode === CODE) {
      if (char === '/' && text[i + 1] === '/') {
        const end = text.indexOf('\n', i);
        const stop = end < 0 ? text.length : end;
        mask.fill(COMMENT, i, stop);
        i = stop;
        continue;
      }
      if (char === '/' && text[i + 1] === '*') {
        const close = text.indexOf('*/', i + 2);
        const stop = close < 0 ? text.length : close + 2;
        mask.fill(COMMENT, i, stop);
        i = stop;
        continue;
      }
      if (char === '"' || char === "'") {
        literal = { quote: char, start: i, value: '' };
        mode = STRING;
        mask[i] = STRING;
        i += 1;
        continue;
      }
      if (char === '`') {
        template = { start: i, value: '', hasExpression: false };
        mode = TEMPLATE;
        mask[i] = TEMPLATE;
        i += 1;
        continue;
      }
      if (char === '/') {
        if (regexAllowed()) {
          let end = i + 1;
          let inClass = false;
          let closed = true;
          while (end < text.length) {
            const current = text[end];
            if (current === '\\') { end += 2; continue; }
            if (current === '\n') { closed = false; break; }
            if (inClass) { if (current === ']') inClass = false; end += 1; continue; }
            if (current === '[') { inClass = true; end += 1; continue; }
            if (current === '/') break;
            end += 1;
          }
          if (closed && end < text.length) {
            let stop = end + 1;
            while (stop < text.length && /[a-z]/i.test(text[stop])) stop += 1;
            mask.fill(REGEX, i, stop);
            i = stop;
            lastSignificant = ')';
            lastWord = '';
            parenKeyword = '';
            continue;
          }
        }
        mask[i] = CODE;
        lastSignificant = '/';
        lastWord = '';
        i += 1;
        continue;
      }
      mask[i] = CODE;
      if (/\s/.test(char)) { i += 1; continue; }
      if (char === '(') parenKeyword = lastWord;
      else if (char === ')') parenKeyword = '';
      if (frames.length) {
        const frame = frames[frames.length - 1];
        if (char === '{') frame.braces += 1;
        else if (char === '}' && frame.braces === 0) {
          template = frames.pop().template;   // the expression ended: back to the template text
          mode = TEMPLATE;
          lastSignificant = '}';
          lastWord = '';
          i += 1;
          continue;
        } else if (char === '}') frame.braces -= 1;
      }
      lastWord = /[A-Za-z0-9_$]/.test(char) ? lastWord + char : '';
      lastSignificant = char;
      i += 1;
      continue;
    }
    if (mode === STRING) {
      mask[i] = STRING;
      if (char === '\\') {
        const next = text[i + 1];
        literal.value += next === undefined ? '' : unescape(next);
        i += 2;
        continue;
      }
      if (char === literal.quote) {
        strings.set(literal.start, { value: literal.value, end: i + 1 });
        lastSignificant = literal.quote;
        lastWord = '';
        mode = CODE;
        literal = null;
        i += 1;
        continue;
      }
      if (char === '\n') {   // unterminated: recover at the line break
        mode = CODE;
        literal = null;
        i += 1;
        continue;
      }
      literal.value += char;
      i += 1;
      continue;
    }
    mask[i] = TEMPLATE;
    if (char === '\\') {
      const next = text[i + 1];
      template.value += next === undefined ? '' : unescape(next);
      i += 2;
      continue;
    }
    if (char === '`') {
      if (!template.hasExpression) strings.set(template.start, { value: template.value, end: i + 1 });
      lastSignificant = '`';
      lastWord = '';
      mode = CODE;
      template = null;
      i += 1;
      continue;
    }
    if (char === '$' && text[i + 1] === '{') {
      template.hasExpression = true;
      frames.push({ template, braces: 0 });
      template = null;
      mode = CODE;
      mask[i] = CODE;
      mask[i + 1] = CODE;
      lastSignificant = '(';
      lastWord = '';
      parenKeyword = '';
      i += 2;
      continue;
    }
    template.value += char;
    i += 1;
  }
  return { mask, strings };
}

/* Offset of the bracket closing the one at openPos, or -1. */
function matchBracket(text, mask, openPos) {
  const want = { '[': ']', '{': '}', '(': ')' }[text[openPos]];
  let depth = 0;
  for (let i = openPos; i < text.length; i += 1) {
    if (mask[i] !== CODE) continue;
    const char = text[i];
    if (char === '[' || char === '{' || char === '(') depth += 1;
    else if (char === ']' || char === '}' || char === ')') {
      depth -= 1;
      if (depth === 0 && char === want) return i;
    }
  }
  return -1;
}

/* One scanned script: a file, or an inline block of index.html. lineBase keeps
 * the line numbers of the document for inline blocks. */
function makeSource(rel, kind, text, lineBase) {
  const { mask, strings } = scanSource(text);
  const lineStarts = [0];
  for (let i = 0; i < text.length; i += 1) if (text[i] === '\n') lineStarts.push(i + 1);
  return { rel, kind, text, mask, strings, lineBase, lineStarts };
}

function lineAt(source, offset) {
  let low = 0;
  let high = source.lineStarts.length - 1;
  while (low < high) {
    const mid = (low + high + 1) >> 1;
    if (source.lineStarts[mid] <= offset) low = mid;
    else high = mid - 1;
  }
  return source.lineBase + low;
}

/* Every <script> of the document, split with an attribute-aware scan. */
function scriptBlocks(html) {
  const blocks = [];
  const open = /<script\b/gi;
  const lower = html.toLowerCase();
  for (let match = open.exec(html); match; match = open.exec(html)) {
    let index = match.index + match[0].length;
    let quote = null;
    for (; index < html.length; index += 1) {
      const char = html[index];
      if (quote) { if (char === quote) quote = null; }
      else if (char === '"' || char === "'") quote = char;
      else if (char === '>') break;
    }
    if (index >= html.length) throw new Error('unterminated <script> tag in index.html');
    const end = lower.indexOf('</script>', index + 1);
    if (end < 0) throw new Error('unterminated <script> block in index.html');
    blocks.push({ attrs: html.slice(match.index + match[0].length, index), bodyStart: index + 1, body: html.slice(index + 1, end) });
    open.lastIndex = end + 9;
  }
  return blocks;
}

function parseAttrs(text) {
  const map = {};
  for (const match of text.matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g))
    map[match[1].toLowerCase()] = match[2] ?? match[3] ?? match[4] ?? '';
  return map;
}

function docLineAt(html, offset) {
  let line = 1;
  for (let i = 0; i < offset; i += 1) if (html[i] === '\n') line += 1;
  return line;
}

/* True when [from, to) is code: it may quote literals, but holds no comment,
 * pattern or template text. */
function isCode(source, from, to) {
  if (source.mask[from] !== CODE) return false;
  for (let i = from; i < to; i += 1) if (source.mask[i] !== CODE && source.mask[i] !== STRING) return false;
  return true;
}

function findCalls(source, pattern) {
  const sites = [];
  for (const match of source.text.matchAll(pattern)) {
    const open = match.index + match[0].length - 1;
    if (isCode(source, match.index, open + 1)) sites.push({ open, line: lineAt(source, match.index) });
  }
  return sites;
}

/* Value of a call argument that is a plain literal (an array, an object, a
 * spread of a literal or a quoted key); null when it is any other expression. */
function literalArgument(source, open) {
  if (source.mask[open] !== CODE) return null;
  const close = matchBracket(source.text, source.mask, open);
  if (close < 0) return null;
  let first = open + 1;
  while (first < close && (/\s/.test(source.text[first]) || source.mask[first] === COMMENT)) first += 1;
  if (!'[{.\'"'.includes(source.text[first])) return null;
  try { return vm.runInNewContext('(' + source.text.slice(open, close + 1) + ')', {}, { timeout: VM_TIMEOUT }); }
  catch (error) { return null; }
}

/* ---- dictionary model ----
 * Mirrors the engine: every register() call of the frontend scripts, the three
 * inline tables of index.html (keyed by their Chinese source string only) and
 * the keys the engine sets itself. A row slot that a registration leaves empty
 * is filled from the earlier row of the same key, then from English; the
 * arabic slot stays empty because arabic is served from its own table. */

function stubbedBrowser(registrations) {
  const node = () => {
    const stub = { style: {}, dataset: {}, classList: { add() {}, remove() {}, toggle() {}, contains: () => false } };
    for (const name of ['append', 'appendChild', 'remove', 'removeChild', 'setAttribute', 'removeAttribute', 'addEventListener', 'removeEventListener',
      'focus', 'blur', 'click', 'select', 'insertBefore', 'closest', 'querySelectorAll']) stub[name] = () => (name === 'closest' || name === 'querySelectorAll' ? null : undefined);
    stub.querySelector = () => null;
    stub.textContent = '';
    stub.innerHTML = '';
    stub.hidden = false;
    stub.value = '';
    stub.disabled = false;
    return stub;
  };
  const sandbox = {
    console: { log() {}, warn() {}, error() {}, info() {}, debug() {} },
    document: {
      querySelector: () => null, querySelectorAll: () => [], getElementById: () => null,
      createElement: node, createDocumentFragment: node, createTextNode: () => ({ textContent: '' }),
      addEventListener() {}, removeEventListener() {}, body: node(), head: node(),
      documentElement: node(), activeElement: null, title: '', cookie: '',
    },
    navigator: { language: 'zh-CN', languages: ['zh-CN'], userAgent: 'node', clipboard: {} },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    location: { href: 'http://localhost/', origin: 'http://localhost', pathname: '/', search: '', hash: '', protocol: 'http:' },
    history: { pushState() {}, replaceState() {} },
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
    requestAnimationFrame: () => 0, cancelAnimationFrame() {},
    matchMedia: () => ({ matches: false, media: '', addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }),
    fetch: () => Promise.reject(new Error('no network in a static read')),
    URLSearchParams, Map, Set, WeakMap, WeakSet, Promise, Object, Array, JSON, Math, Number, String, Boolean, Date, RegExp, Error, Symbol, Proxy, Reflect,
    parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, structuredClone,
    MutationObserver: class { observe() {} disconnect() {} takeRecords() { return []; } },
    ResizeObserver: class { observe() {} disconnect() {} unobserve() {} },
    IntersectionObserver: class { observe() {} disconnect() {} unobserve() {} },
    CustomEvent: class {}, Event: class {},
    RFLang: {
      register: pairs => registrations.push(pairs),
      t: value => value, set() {}, get: () => 'zh-CN', index: () => 0, has: () => false,
      capture: () => null, render: value => value, source: () => null,
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  sandbox.self = sandbox;
  return sandbox;
}

/* Runs a script, or the start of one, in the stubbed browser and returns what
 * it registered. A prefix cut inside an enclosing function still has to parse,
 * so the IIFE is closed with each known ending until one is accepted. */
function runInStub(source, code, closeIife) {
  const run = { ok: false, registrations: [], context: null };
  for (const suffix of closeIife ? ['', '\n})();', '\n});', '\n)();'] : ['']) {
    const registrations = [];
    const context = stubbedBrowser(registrations);
    try {
      vm.runInNewContext(code + suffix, context, { filename: source.rel, timeout: VM_TIMEOUT });
      return { ok: true, registrations, context };
    } catch (error) {
      if (!run.registrations.length) run.registrations = registrations;
      run.context = context;
    }
  }
  return run;
}

function absorb(model, pairs) {
  if (!Array.isArray(pairs)) return 0;
  let count = 0;
  for (const entry of pairs) {
    if (!Array.isArray(entry) || entry.length < 2) continue;
    const zh = entry[0];
    const en = entry[1];
    if (typeof zh !== 'string' || !zh) continue;
    const previous = model.dict.get(zh) || model.dict.get(en);
    const row = LANG_CODES.map((code, index) => entry[index] || (previous && previous[index]) || (code === 'ar' ? undefined : en));
    const aliases = (entry.aliases || []).filter(alias => typeof alias === 'string' && alias);
    if (entry.aliasOnly) {
      for (const alias of aliases) model.dict.set(alias, row);
    } else {
      for (const value of row) if (typeof value === 'string' && value) model.dict.set(value, row);   // every slot is a lookup key too
      model.dict.set(zh, row);
      if (typeof en === 'string' && en) model.dict.set(en, row);
      for (const alias of aliases) model.dict.set(alias, row);
    }
    count += 1;
  }
  model.registrations += count;
  return count;
}

function absorbRegistrations(source, model) {
  const sites = findCalls(source, REGISTER_CALL);
  if (!sites.length) return;
  // a plain array literal is read as is
  const pending = sites.filter(site => {
    const pairs = literalArgument(source, site.open);
    if (!Array.isArray(pairs)) return true;
    absorb(model, pairs);
    return false;
  });
  if (!pending.length) return;
  // anything else (rows.map(...), a table built in code) needs the script to run:
  // first whole, then only the part up to the end of the call
  const whole = runInStub(source, source.text, false);
  for (const pairs of whole.registrations) absorb(model, pairs);
  if (whole.ok && whole.registrations.length) return;
  for (const site of pending) {
    const close = matchBracket(source.text, source.mask, site.open);
    const prefix = close < 0 ? { registrations: [] } : runInStub(source, source.text.slice(0, close + 1), true);
    if (!prefix.registrations.length) model.unread.push(source.rel + ':' + site.line);
    for (const pairs of prefix.registrations) absorb(model, pairs);
  }
}

/* ---- lookup points ---- */

/* Key prefixes a file adds in front of its literal arguments: a quoted
 * 'namespace.' before a +, or a dotted string constant used the same way. */
function filePrefixes(source) {
  const prefixes = new Set();
  const constants = new Map();
  for (const match of source.text.matchAll(PREFIX_CONSTANT))
    if (isCode(source, match.index, match.index + match[0].length)) constants.set(match[1], match[3]);
  for (const match of source.text.matchAll(LITERAL_PREFIX_CALL))
    if (isCode(source, match.index, match.index + match[0].length)) prefixes.add(match[2]);
  for (const match of source.text.matchAll(CONSTANT_PREFIX_CALL))
    if (isCode(source, match.index, match.index + match[0].length) && constants.has(match[1])) prefixes.add(constants.get(match[1]));
  return prefixes;
}

/* End offset (exclusive) of the statement that starts at start: the first
 * semicolon at bracket depth zero. */
function statementEnd(source, start) {
  const cap = Math.min(source.text.length, start + 4000);
  let depth = 0;
  for (let i = start; i < cap; i += 1) {
    if (source.mask[i] !== CODE) continue;
    const char = source.text[i];
    if (char === '(' || char === '{' || char === '[') depth += 1;
    else if (char === ')' || char === '}' || char === ']') { if (depth > 0) depth -= 1; }
    else if (char === ';' && depth === 0) return i + 1;
  }
  return cap;
}

/* label() is a translate call only in files where an arrow function of that
 * name calls t()/T() inside its own statement; elsewhere it builds a DOM label. */
function labelWrapsTranslate(source) {
  for (const match of source.text.matchAll(LABEL_ARROW)) {
    if (!isCode(source, match.index, match.index + match[0].length)) continue;
    const body = source.text.slice(match.index, statementEnd(source, match.index + match[0].length));
    for (const call of body.matchAll(/(?<![A-Za-z0-9_$])(?:t|T|RFServerMessage)\s*\(/g))
      if (source.mask[match.index + call.index] === CODE) return true;
  }
  return false;
}

function resolves(literal, prefixes, dict) {
  for (const key of [literal, ...[...prefixes].map(prefix => prefix + literal)])
    if (dict.has(key) || dict.has(key.trim())) return true;
  return false;
}

function scanLookups(source, model) {
  const prefixes = filePrefixes(source);
  const wrapper = labelWrapsTranslate(source);
  const scan = { misses: [], literals: 0, chinese: 0, concatenated: 0, dynamic: 0 };
  for (const match of source.text.matchAll(TRANSLATE_CALL)) {
    const head = match[0].slice(0, -1);
    const name = head.startsWith('RFLang') ? 'RFLang.t' : head.trim();
    if (name === 't' && /RFLang\s*\.\s*$/.test(source.text.slice(Math.max(0, match.index - 32), match.index))) continue;   // counted as RFLang.t
    if (name === 'label' && !wrapper) continue;
    const open = match.index + match[0].length - 1;
    if (!isCode(source, match.index, open + 1)) continue;
    let first = open + 1;
    while (first < source.text.length && /\s/.test(source.text[first])) first += 1;
    const literal = source.strings.get(first);
    if (!literal) { scan.dynamic += 1; continue; }
    let after = literal.end;
    while (after < source.text.length && /\s/.test(source.text[after])) after += 1;
    const next = source.text[after];
    if (next === '+') { scan.concatenated += 1; continue; }
    if (next !== ',' && next !== ')') { scan.dynamic += 1; continue; }
    scan.literals += 1;
    if (!literal.value || !CJK.test(literal.value)) continue;
    scan.chinese += 1;
    if (resolves(literal.value, prefixes, model.dict)) continue;
    scan.misses.push({
      file: source.rel, line: lineAt(source, match.index), text: literal.value, call: name,
      onlyArabic: model.arabic.has(literal.value) || model.arabic.has(literal.value.trim()),
    });
  }
  return scan;
}

/* Reads the frontend and returns the dictionary, the arabic keys and the
 * outcome of the lookup scan over every script. */
function loadModel(frontend = FRONTEND) {
  const html = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8');
  const model = { dict: new Map(), arabic: new Set(), registrations: 0, inline: {}, unread: [], sources: [], files: 0, blocks: 0 };
  const fileNames = fs.readdirSync(frontend).filter(name => name.endsWith('.js')).sort();
  const order = [];
  const blocks = [];
  for (const block of scriptBlocks(html)) {
    const attrs = parseAttrs(block.attrs);
    if ('src' in attrs) {
      const name = attrs.src.replace(/^\.\//, '').split('?')[0];
      if (fileNames.includes(name)) order.push(name);   // external scripts follow in document order
      continue;
    }
    if (!SCRIPT_TYPES.has((attrs.type || '').trim().toLowerCase())) continue;
    blocks.push(makeSource(HTML, 'inline', block.body, docLineAt(html, block.bodyStart)));
  }
  model.blocks = blocks.length;
  model.sources.push(...blocks);
  const files = [...new Set(order)].concat(fileNames.filter(name => !order.includes(name)));
  const scripts = files.map(name => makeSource('custom_frontend/' + name, 'file', fs.readFileSync(path.join(frontend, name), 'utf8'), 1));
  model.files = scripts.length;
  model.sources.push(...scripts);

  const engine = blocks.find(block => /const\s+dictionary\s*=\s*new\s+Map/.test(block.text));
  if (!engine) throw new Error('index.html lost the engine block that builds the dictionary');
  for (const [name, minimum] of Object.entries(INLINE_TABLES)) {
    const declaration = new RegExp('\\b(?:const|let|var)\\s+' + name + '\\s*=\\s*\\[', 'g');
    let rows = null;
    for (const match of engine.text.matchAll(declaration)) {
      const open = match.index + match[0].length - 1;
      if (engine.mask[open] !== CODE) continue;
      const value = literalArgument(engine, open);
      if (Array.isArray(value) && value.length && value.some(Array.isArray)) { rows = value; break; }
    }
    if (!rows) throw new Error('index.html: the inline table ' + name + ' could not be read from the engine block');
    model.inline[name] = 0;
    for (const row of rows) if (Array.isArray(row) && typeof row[0] === 'string') { model.dict.set(row[0], row); model.inline[name] += 1; }
    if (model.inline[name] < minimum) throw new Error('index.html: the inline table ' + name + ' shrank to ' + model.inline[name] + ' rows; re-pin this test');
  }
  for (const block of blocks) {
    for (const match of block.text.matchAll(ENGINE_SET)) {
      if (block.mask[match.index] !== CODE) continue;
      const key = match[2].replace(/\\(['\\])/g, '$1');
      if (!model.dict.has(key)) model.dict.set(key, { engine: true });
    }
  }
  // the engine also keys the English of the reset-code row
  const reset = model.dict.get('用户名或重置码无效。');
  if (Array.isArray(reset) && typeof reset[1] === 'string') model.dict.set(reset[1], reset);

  for (const script of scripts) absorbRegistrations(script, model);
  const arabic = scripts.find(script => script.rel.endsWith('/arabic_locale.js'));
  if (arabic) {
    const run = runInStub(arabic, arabic.text, false);
    if (run.context && run.context.RFArabic instanceof Map) model.arabic = new Set(run.context.RFArabic.keys());
  }

  model.scan = { literals: 0, chinese: 0, concatenated: 0, dynamic: 0 };
  model.misses = [];
  for (const source of model.sources) {
    const scan = scanLookups(source, model);
    for (const name of Object.keys(model.scan)) model.scan[name] += scan[name];
    model.misses.push(...scan.misses);
  }
  return model;
}

/* The suite registers itself only when node runs this file as a test or as a
 * script; a plain read-only check can require the model without it. */
if (require.main === module || process.env.NODE_TEST_CONTEXT) {
  test('chinese literals passed to translate calls resolve in the ten-language dictionary', () => {
    const model = loadModel();
    // guards first, so an idle scan or a half-read dictionary cannot pass as "no misses"
    assert.ok(model.blocks >= 3, 'index.html keeps three inline script blocks; found ' + model.blocks);
    assert.ok(model.files >= 150, 'the frontend scripts were not read: ' + model.files);
    assert.ok(model.registrations >= 5000, 'the dictionary model absorbed only ' + model.registrations + ' registrations; re-pin this test');
    assert.ok(model.arabic.size >= 300, 'the arabic table was not read: ' + model.arabic.size + ' keys');
    assert.deepEqual(model.unread, [], 'registration calls the model could not read: ' + model.unread.join(', '));
    assert.ok(model.scan.literals >= 2500 && model.scan.chinese >= 1500, 'the lookup scan went idle: ' + JSON.stringify(model.scan));
    const lines = model.misses.map(miss => miss.file + ':' + miss.line + '  ' + miss.call + '  ' + miss.text +
      (miss.onlyArabic ? '  (arabic table only, no ten-language row)' : '  (no dictionary row)'));
    assert.deepEqual(lines, [], lines.length + ' chinese literals without a ten-language dictionary row:\n' + lines.join('\n'));
  });

  test('the lookup scan judges plain literals only', () => {
    const source = makeSource('custom_frontend/synthetic.js', 'file', [
      "// T('注释里的文字') is a comment",
      "const pattern = /T('正则里的文字')/;",
      'const label = value => t(value);',
      "a = T('未登记的文字');",
      "b = t('登记过的');",
      "c = RFLang.t('另一条未登记');",
      "d = T('登记过的' + suffix);",
      'e = T(key);',
      "f = label('包装器里的未登记');",
      'g = T(`模板串里的未登记`);',
      'h = T(`带表达式的${key}模板`);',
    ].join('\n'), 1);
    const model = { dict: new Map([['登记过的', ['登记过的', 'Registered']]]), arabic: new Set(['只在阿拉伯语表里的']) };
    const scan = scanLookups(source, model);
    assert.deepEqual(scan.misses, [
      { file: 'custom_frontend/synthetic.js', line: 4, text: '未登记的文字', call: 'T', onlyArabic: false },
      { file: 'custom_frontend/synthetic.js', line: 6, text: '另一条未登记', call: 'RFLang.t', onlyArabic: false },
      { file: 'custom_frontend/synthetic.js', line: 9, text: '包装器里的未登记', call: 'label', onlyArabic: false },
      { file: 'custom_frontend/synthetic.js', line: 10, text: '模板串里的未登记', call: 'T', onlyArabic: false },
    ]);
    assert.deepEqual({ literals: scan.literals, chinese: scan.chinese, concatenated: scan.concatenated, dynamic: scan.dynamic },
      { literals: 5, chinese: 5, concatenated: 1, dynamic: 3 });
    const onlyArabic = scanLookups(makeSource('custom_frontend/synthetic.js', 'file', "a = T('只在阿拉伯语表里的');", 1), model);
    assert.deepEqual(onlyArabic.misses, [{ file: 'custom_frontend/synthetic.js', line: 1, text: '只在阿拉伯语表里的', call: 'T', onlyArabic: true }]);
  });
}

module.exports = { loadModel, scanLookups, makeSource };
