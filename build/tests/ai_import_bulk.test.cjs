const assert = require('node:assert/strict');
const test = require('node:test');
const { confidenceGrade, bulkChunks } = require(process.env.RF_IMPORT_AI_SOURCE ||
  '../../custom_frontend/import_review_ai.js');

const grades = [
  ['same at threshold', {verdict:'same',confidence:0.9}, 'green'],
  ['same above threshold', {verdict:'same',confidence:1}, 'green'],
  ['same below threshold', {verdict:'same',confidence:0.8999}, 'amber'],
  ['same at lower threshold', {verdict:'same',confidence:0.6}, 'amber'],
  ['same with low confidence', {verdict:'same',confidence:0.59}, null],
  ['same with missing confidence', {verdict:'same',confidence:null}, null],
  ['different with high confidence', {verdict:'different',confidence:0.99}, null],
  ['unsure without confidence', {verdict:'unsure'}, 'amber'],
  ['degraded overrides same', {verdict:'same',confidence:1,degraded:true}, 'gray'],
  ['degraded overrides unsure', {verdict:'unsure',degraded:true}, 'gray']
];
for (const [label,row,grade] of grades) {
  test(label, () => assert.equal(confidenceGrade(row),grade));
}

test('bulk chunks keep input order, cover each item once, and cap at 100', () => {
  const actions = Array.from({length:256}, (_,index) => ({id:String(index)}));
  const chunks = [...bulkChunks(actions)];
  assert.deepEqual(chunks.map(chunk => chunk.length),[100,100,56]);
  assert.deepEqual(chunks.flat(),actions);
  assert.deepEqual([...bulkChunks([])],[]);
});

const {runBatches, reviewGroups} = require(process.env.RF_IMPORT_AI_SOURCE ||
  '../../custom_frontend/import_review_ai.js');

function reviewFixture(index, operation='duplicate') {
  const ref={batch_id:'test',kind:operation==='duplicate'?'duplicate_group':'metadata_diff',item_id:String(index)};
  const action={kind:operation==='duplicate'?'candidate':'metadata',id:ref.item_id,
    ai_suggestion_id:String(index+1),ai_preview_digest:'a'.repeat(64)};
  const row={...ref,audit_id:index+1,verdict:'same',confidence:.93,warnings:[],
    batch_review:{operation,eligible:true,action,touches:['record:'+index]}};
  return {ref,row};
}

test('automatic runs preserve order, cap requests, and await each response before the next send',async()=>{
  const rows=Array.from({length:45},(_,i)=>reviewFixture(i).row);
  const calls=[],received=[];
  let inFlight=0;
  const state=await runBatches(rows,{size:500,valid:()=>true,send:async items=>{
    assert.equal(++inFlight,1);
    calls.push(items.length);
    await new Promise(resolve=>setImmediate(resolve));
    inFlight--;
    return {read_only:true,suggestions:items};
  },receive:items=>received.push(...items)});
  assert.equal(state,'complete');
  assert.deepEqual(calls,[20,20,5]);
  assert.deepEqual(received,rows);
});

test('a cancelled or superseded request neither receives stale data nor starts another batch',async()=>{
  let current=true,calls=0;
  const state=await runBatches([1,2,3].map(i=>reviewFixture(i).row),{size:1,valid:()=>current,send:async items=>{
    calls++;current=false;
    return {read_only:true,suggestions:items};
  },receive:()=>assert.fail('late response was accepted')});
  assert.equal(state,'stopped');
  assert.equal(calls,1);
});

test('stop on provider failure without losing the usable rows of the same response',async()=>{
  let calls=0;
  const received=[];
  const result=await runBatches([1,2,3].map(i=>reviewFixture(i).row),{size:2,valid:()=>true,send:async items=>{
    calls++;
    return {read_only:true,suggestions:[items[0],{...items[1],warnings:['provider_unavailable'],degraded:true}]};
  },receive:items=>received.push(...items)});
  assert.equal(result,'provider');
  assert.equal(calls,1);
  assert.deepEqual(received.map(row=>row.item_id),['1','2']);
});

test('stop on a missing, foreign, repeated or writable response without accepting part of it',async()=>{
  const items=[1,2].map(i=>reviewFixture(i).row);
  for(const bad of [[],[items[0]],[items[0],items[0]],[items[0],{...items[1],batch_id:'other'}],null]){
    const state=await runBatches(items,{size:2,valid:()=>true,
      send:async()=>({read_only:bad!==null,suggestions:bad||items}),
      receive:()=>assert.fail('received an invalid result')});
    assert.equal(state,'invalid');
  }
});

test('review groups isolate doubts, overlaps and missing proof from each same-action confirmation',()=>{
  const entries=['duplicate','fill','keep','duplicate','duplicate','duplicate','duplicate','fill','fill','fill','duplicate','fill']
    .map((op,i)=>reviewFixture(i,op));
  entries[3].row.confidence=.89;
  entries[4].row.warnings=['cross_check_disagree'];
  entries[5].row.batch_review.action.ai_preview_digest='';
  entries[6].row.batch_review={eligible:false,reason:'conflict'};
  entries[7].row.verdict='unsure';
  entries[8].row.batch_review.touches=['record:9'];
  entries[10].row.confidence=1.3;
  delete entries[11].row.batch_review;
  const grouped=reviewGroups(entries);
  assert.deepEqual(grouped.duplicate,[entries[0]]);
  assert.deepEqual(grouped.fill,[entries[1]]);
  assert.deepEqual(grouped.keep,[entries[2]]);
  assert.deepEqual(grouped.manual,entries.slice(3));
});

test('a result for another row, a degraded result or a delete plan is never selectable',()=>{
  const entries=Array.from({length:5},(_,i)=>reviewFixture(i));
  entries[0].row.batch_review.action.id='x';
  entries[1].row.degraded=true;
  entries[2].row.batch_review.operation='delete';
  entries[3].row.batch_review.action.kind='metadata';
  entries[4].row.batch_id='another';
  assert.deepEqual(reviewGroups(entries).manual,entries);
});
