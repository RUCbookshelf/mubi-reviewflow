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

test('team history pagination keeps originals separate and drops stale task responses', async () => {
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  class Elem{
   constructor(tag,attrs={}){this.tag=tag;this.attrs=attrs;this.children=[];this.events={};this.style={};}
   append(...nodes){this.children.push(...nodes);}
   replaceChildren(...nodes){this.children=nodes;}
   setAttribute(key,value){this.attrs[key]=value;}
   addEventListener(key,fn){this.events[key]=fn;}
   click(){(this.attrs.onclick||this.events.click)({currentTarget:this});}
  }
   const page=new Elem('section'), reports=new Map(), events={}, requests=[], calls=[], rendered=[];
   const S={page:'import',task:{task_id:'a'},screener:'member',user:{user_id:'member'}};
   const make=(tag,attrs,...nodes)=>{const e=new Elem(tag,attrs);e.append(...nodes);return e;};
   const flat=node=>[node,...node.children.filter(n=>n instanceof Elem).flatMap(flat)];
   const button=text=>{
    const all=flat(page).filter(n=>n.tag==='button');
    return all.find(n=>n.attrs.text===text) || assert.fail(JSON.stringify(all.map(n=>n.attrs.text)));
   };
   const next='下一批';
   let delay=false, stale;
   const context={
    S, T:key=>key, el:make, RFLang:{get:()=> 'en'}, taskApi:()=>'/tasks/'+S.task.task_id, scrQ:()=>'?screener=member',
    document:{querySelector:()=>page,createElement:tag=>new Elem(tag),addEventListener:(key,fn)=>events[key]=fn},
    $:key=>{if(!reports.has(key))reports.set(key,new Elem('placeholder'));return reports.get(key);},
    window:{WorkflowControls:{settings:()=>({task_kind:'team',can_manage:false})},RFImportCorrections:{open:id=>calls.push(id)}},
    renderImportReport:row=>rendered.push(row.batch_id),
    api:path=>{
     requests.push(path);
     if(path.includes('/import-history'))return {imports:[]};
     const u=new URL(path,'http://localhost'), i=u.searchParams.get('offset');
     const res={batches:[{id:u.pathname.split('/')[2]+'_'+i,created_at:'2026-11-26T01:00:00Z',input_rows:1}],next_offset:i==='0'?20:null};
     if(delay){delay=false;return new Promise(resolve=>{stale=()=>resolve(res);});}
     return res;
    },
   };
   vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../custom_frontend/import_history.js'),'utf8'),context);await tick();
   assert.deepEqual(requests,['/tasks/a/import-batches?limit=20&offset=0']);
   button(next).click();await tick();button('import_correction.open').click();
   assert.equal(calls.pop(),'a_20');assert.equal(button(next).disabled,true);
   button('Personal original files').click();await tick();
   assert.equal(requests.at(-1),'/tasks/a/import-history?screener=member&limit=20&offset=0');
   assert.deepEqual(rendered,['a_0']);
   delay=true;button('Team import history').click();await tick();
   S.task={task_id:'b'};events['reviewflow:task-context-changed']();await tick();stale();await tick();
   button('import_correction.open').click();assert.equal(calls.pop(),'b_0');assert.equal(rendered.at(-1),'b_0');
});
