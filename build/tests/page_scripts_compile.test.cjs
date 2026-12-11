'use strict';
/* Every script of the page must compile. The page loads its scripts as separate files, so a
   script that lost a closing line (a hand-merged dictionary, an unfinished edit) is noticed
   by nothing else in the release gate until a browser reaches it. Here every JavaScript file
   under custom_frontend and every script written inside a page is compiled; nothing is run.
   The PDF viewer's own module builds under custom_frontend/pdfjs are third-party and are
   left out.
   To see the check fail, run it against a tree that holds a broken script:
   RF_CORE_REPO=<that tree> node --test build/tests/page_scripts_compile.test.cjs */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const frontend = path.join(repo, 'custom_frontend');
const shown = file => path.relative(repo, file).split(path.sep).join('/');

// Every file with the given extension below a folder, subfolders included, in a fixed order.
function filesUnder(dir, extension) {
  const found = [];
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) found.push(...filesUnder(full, extension));
    else if (entry.isFile() && entry.name.endsWith(extension)) found.push(full);
  }
  return found;
}

// null when the script compiles; otherwise the parser's message and, when the runner
// reports it, the file and line where it stopped. firstLine is the 1-based line the script
// starts on in the file it is reported under.
function compile(source, label, firstLine = 1) {
  try {
    new vm.Script(source, { filename: label, lineOffset: firstLine - 1 });
    return null;
  } catch (error) {
    const stopped = (error.stack || '').split('\n').find(line => line.startsWith(label + ':'));
    return error.message + (stopped ? ' [' + stopped + ']' : '');
  }
}

test('every JavaScript file under custom_frontend compiles', () => {
  const files = filesUnder(frontend, '.js');
  assert.ok(files.length >= 50, `only ${files.length} script files were found under ${frontend}`);
  const broken = files
    .map(file => compile(fs.readFileSync(file, 'utf8'), shown(file)))
    .filter(problem => problem !== null);
  assert.deepEqual(broken, []);
});

test('every script written inside a page compiles', () => {
  // A script element holds code when it has no src and its type is empty or a JavaScript
  // MIME type; the pages also carry data blocks (type="application/...").
  const codeTypes = new Set(['', 'text/javascript', 'application/javascript',
    'application/ecmascript', 'text/ecmascript']);
  const pages = filesUnder(frontend, '.html');
  const broken = [];
  let scripts = 0;
  for (const page of pages) {
    const html = fs.readFileSync(page, 'utf8');
    const elements = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
    let match, count = 0;
    while ((match = elements.exec(html))) {
      const type = ((match[1].match(/\btype\s*=\s*["']?([^"'\s>]+)/i) || [])[1] || '').toLowerCase();
      if (/\bsrc\s*=/i.test(match[1]) || (!codeTypes.has(type) && type !== 'module')) continue;
      assert.notEqual(type, 'module', `an inline module script in ${shown(page)} needs this check extended first`);
      count += 1;
      scripts += 1;
      const firstLine = html.slice(0, match.index + match[0].indexOf('>') + 1).split('\n').length;
      const problem = compile(match[2], `${shown(page)}#script-${count}`, firstLine);
      if (problem !== null) broken.push(problem);
    }
  }
  assert.ok(scripts >= 1, `no inline script was found under ${frontend}`);
  assert.deepEqual(broken, []);
});

test('a script that does not compile is reported with the line it stopped on', () => {
  assert.equal(compile("'use strict';\nwindow.whole = {\n  a: 1,\n};\n", 'whole.js'), null);
  const problem = compile("'use strict';\nwindow.broken = {\n  a: 1,", 'broken.js');
  assert.ok(problem && problem.includes('Unexpected end of input'), String(problem));
  if (problem.includes('[')) assert.ok(problem.endsWith('[broken.js:3]'), problem);
});
