'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../custom_frontend/analysis_report_export.js'), 'utf8');
const runParameters = {
  comparison:'Saved comparison', outcome:'O', timepoint:'T', measure:'MD', model:'random', ci_method:'normal',
};
const currentParameters = {...runParameters, comparison:'Current comparison'};

function load(result) {
  const buttons = new Map();
  const downloads = [];
  const getButton = id => {
    if (!buttons.has(id)) buttons.set(id, {addEventListener: (_event, listener) => { buttons.get(id).click = listener; }});
    return buttons.get(id);
  };
  const scope = {
    document:{getElementById:getButton},
    $:selector => getButton(selector.slice(1)),
    anSynthesisGeneration:1,
    anLastForestResult:result,
    anSynthesisQuery:() => new URLSearchParams(currentParameters),
    taskApi:() => '/api/tasks/fixture',
    download: (...args) => downloads.push(args),
    toast:message => assert.fail(message),
    URLSearchParams,
  };
  vm.runInNewContext(source, scope);
  return {buttons, downloads, scope};
}

test('preview reports use the active parameters', () => {
  const {buttons, downloads} = load({});
  buttons.get('anReportDocx').click();
  const [url, filename] = downloads[0];
  assert.equal(filename, 'reviewflow_synthesis.docx');
  const request = new URL(url, 'http://localhost').searchParams;
  assert.deepEqual(Object.fromEntries(request), {...currentParameters, format:'docx'});
});

test('saved-run reports submit the saved parameters and are scoped to the displayed result', () => {
  const {buttons, downloads, scope} = load({run_id:'saved-run', run_parameters:runParameters});
  buttons.get('anReportDocx').click();
  const [url, filename, , isCurrent] = downloads[0];
  assert.equal(filename, 'reviewflow_synthesis.docx');
  const request = new URL(url, 'http://localhost').searchParams;
  assert.deepEqual(Object.fromEntries(request), {...runParameters, format:'docx', run_id:'saved-run'});
  assert.equal(isCurrent(), true);
  scope.anSynthesisGeneration += 1;
  assert.equal(isCurrent(), false);
});
