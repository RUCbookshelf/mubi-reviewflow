const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const U=require('../../custom_frontend/import_review_updates.js');
test('server-confirmed delta overrides stale background pages and preserves order',()=>{const c=U.create();c.apply({records:[{record_id:'a',state:'ready'}],candidates:[{review_id:'g',status:'duplicate'}]});assert.deepEqual(c.merge('records',[{record_id:'a',state:'old'},{record_id:'b',state:'staged'}]),[{record_id:'a',state:'ready'},{record_id:'b',state:'staged'}]);assert.equal(c.merge('candidates',[{review_id:'g',status:'pending'}])[0].status,'duplicate');});
test('undo replaces previous overlays, and task cache is independently reset',()=>{const c=U.create();c.apply({records:[{record_id:'a',state:'ready'}]});c.apply({records:[{record_id:'a',state:'staged'}]});assert.equal(c.merge('records',[])[0].state,'staged');assert.deepEqual(U.create().merge('records',[]),[]);});
// review67 M-13：服务端 bulk_eligible 是唯一资格来源，前端不得恢复镜像。
test('bulk eligibility mirror stays retired (backend bulk_eligible is the single source)',()=>{assert.equal(U.eligible,undefined);assert.equal(U.identityKey,undefined);});
test('compact copy has ten languages and consistent placeholders',()=>{const rows=[];vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../custom_frontend/import_review_refined_locale.js'),'utf8'),{RFLang:{register:r=>rows.push(...r)}});for(const row of rows){assert.equal(row.length,10);for(const value of row){assert.ok(value.trim());assert.deepEqual(value.match(/\{\d+\}/g)||[],row[1].match(/\{\d+\}/g)||[]);}}});

test('read baseline acknowledges the returned version; loaded ready records do not wait for history',()=>{assert.equal(U.needsReload(9,9),false);assert.equal(U.needsReload(9,10),true);assert.equal(U.canActivate({can_manage:true,review_counts:{ready:7}},false),true);assert.equal(U.canActivate({can_manage:false,review_counts:{ready:7}},false),false);assert.equal(U.canActivate({can_manage:true,review_counts:{ready:0}},false),false);assert.equal(U.canActivate({can_manage:true,review_counts:{ready:7}},true),false);});

test('batches held for replacement stay out of the ordinary activation path', () => {
  const batch = {can_manage: true, hold_for_replacement: true, review_counts: {ready: 7}};
  assert.equal(U.canActivate(batch, false), false);
  assert.equal(U.canActivate({...batch, hold_for_replacement: false}, false), true);
});
