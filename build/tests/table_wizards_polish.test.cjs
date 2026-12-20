'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm');
const {readFileSync}=require('node:fs'),{join}=require('node:path');
const read=name=>readFileSync(join(__dirname,'../../custom_frontend',name),'utf8');
class Element {
  constructor(tag,text,attrs={}){this.tag=tag;this.textContent=text||'';this.children=[];this.listeners={};Object.assign(this,attrs);}
  append(...nodes){this.children.push(...nodes.flat().filter(Boolean));}
  addEventListener(event,fn){this.listeners[event]=fn;}
  find(predicate){for(const child of this.children){if(predicate(child))return child;const nested=child.find?.(predicate);if(nested)return nested;}}
  all(predicate){return this.children.flatMap(child=>[...(predicate(child)?[child]:[]),...(child.all?.(predicate)||[])]);}
}
function mount(judgment){
 const body=new Element('div'),dialog={open:true,close(){this.open=false;}},calls=[],rows=[];
 const node=(tag,text,attrs,...nodes)=>{const e=new Element(tag,text,attrs);e.append(...nodes);return e;};
 const sandbox={components:['rob','inconsistency','imprecision','publication_bias'],levels:['none','serious','very_serious'],grades:['high','moderate','low','very_low'],
  popup:()=>({body,dialog}),node,raw:node,tr:(tag,key,attrs)=>node(tag,key,attrs),
  select:(items,value)=>node('select',null,{value}),controlsFor:(prefix,opts,value)=>node('select',null,{value}),
  field:(key,input)=>node('label',key,{},input),fields:(...nodes)=>node('div',null,{},nodes),
  button:(key,fn)=>node('button',key,{onclick:fn}),statusLine:()=>node('p'),suggestionsBlock:()=>node('dl'),
  resultMessage:error=>error.message,componentLabel:key=>key,
  T:(key)=>rows.find(row=>row.aliases?.includes(key))?.[1]||key,RFLang:{register:items=>rows.push(...items)},
  api:async(url,options)=>calls.push({url,options})};
 vm.createContext(sandbox);vm.runInContext(read('table_wizards_polish_locale.js'),sandbox);
 const source=read('table_wizards.js');vm.runInContext(source.slice(source.indexOf('  function openJudgment('),source.indexOf('  function sofPreview(')),sandbox);
 const wizard={path:'/tables',valid:()=>true,refresh:async()=>{}};
 sandbox.openJudgment({label:'Pain',comparison:'A vs B',outcome:'Pain',timepoint:'4 weeks',measure:'MD',judgment},{model:'fixed',ci_method:'normal',initial_design:'rct'},wizard);
 return {body,calls,source:body.all(el=>el.tag==='select')[0],save:body.find(el=>el.tag==='button'&&el.textContent==='tables.sof.judgment.submit')};
}
const adopted={source:'adopted',note:'Saved note',components:{rob:'none',inconsistency:'none',imprecision:'serious',publication_bias:'none'},overall:'moderate'};
test('E-07 reopens adopted judgment with adopted source and writes adoption payload',async()=>{
 const e=mount(adopted);assert.equal(e.source.value,'adopt');await e.save.onclick();assert.equal(e.calls.length,1);assert.equal(e.calls[0].options.body.adopt_from_suggestion,true);assert.equal(e.calls[0].options.body.note,'Saved note');
});
test('E-07 changed source cannot write until explicit acknowledgement',async()=>{
 const e=mount(adopted);e.source.value='manual';e.source.listeners.change();await e.save.onclick();assert.equal(e.calls.length,0);
 const ack=e.body.find(el=>el.tag==='input'&&el.type==='checkbox');ack.checked=true;await e.save.onclick();assert.equal(e.calls.length,1);assert.equal(e.calls[0].options.body.overall,'moderate');assert.equal(e.calls[0].options.body.adopt_from_suggestion,undefined);
});
test('E-18 previous values are a reviewable manual revision, not an immediate write',async()=>{
 const previous={...adopted,overall:'low',note:'Earlier decision'};
 const e=mount({...adopted,prev:previous});const restore=e.body.find(el=>el.tag==='button'&&el.textContent==='tables.polish.previous_values');await restore.onclick();
 assert.equal(e.calls.length,0);assert.equal(e.source.value,'manual');assert.equal(e.body.find(el=>el.tag==='textarea').value,'Earlier decision');
 const ack=e.body.find(el=>el.tag==='input'&&el.type==='checkbox');ack.checked=true;await e.save.onclick();assert.equal(e.calls[0].options.body.overall,'low');assert.equal(e.calls[0].options.body.adopt_from_suggestion,undefined);
});
test('generated table notes and ratings follow the locale without translating research text', () => {
  const node = (tag,text,attrs,...children) => {
    const el = new Element(tag,text,attrs);
    el.append(...children);
    return el;
  };
  const rows = new Map();
  let language = 'ar';
  const ctx = { node, raw:node, tr:node, button:node, grid:(headers,cells) => node('grid', '', {cells,headers}),
    RFLang:{get:()=>language, register:items=>items.forEach(row=>row.aliases?.forEach(key=>rows.set(key,row)))} };
  ctx.window = ctx;
  ctx.T = (key,...args) => {
    const row = rows.get(key);
    if (!row) return key;
    const template = language==='ar' ? ctx.RFArabic.get(key) ?? ctx.RFArabic.get(row[0]) : row[1];
    assert.ok(template, key);
    return template.replace(/\{(\d+)\}/g, (_,i)=>args[i]);
  };
  vm.createContext(ctx);
  for (const file of ['assessment_tables_locale.js','table_wizards_polish_locale.js','arabic_locale.js'])
    vm.runInContext(read(file),ctx);
  const src = read('table_wizards.js');
  vm.runInContext(src.slice(src.indexOf('  const components ='),src.indexOf('  function openWizard(')),ctx);
  const label = '纳入」无降级{0}（12 months）· MD', raw = '未提供 rob_tool：研究局限性按「未评价」留空。';
  const row = {label,comparison:raw,cells:{label, n_studies:'2', effect:'MD 1.25 (95% CI 0.9728 to 1.527)',
    inconsistency:'严重(-1)｜i2_percent=68.0',imprecision:'无降级｜ci_low=0.9728141417748732',certainty:'中 ⊕⊕⊕○'},
    footnotes:['「'+label+'」发表偏倚：未评价（rank correlation needs at least three studies for the asymptotic variance）。',
      '「'+label+'」总体置信度：研究局限性、发表偏倚未评价，按「无降级」计入（不臆造降级档位）。']};
  const snapshot = JSON.stringify(row);
  for (language of ['ar','en','zh-CN']) {
    const result = ctx.sofPreview({rows:[row],footnotes:['自动生成于 2026-12-01。',raw,...row.footnotes]}, {}, {}, false);
    const cells = result.find(el=>el.tag==='grid').cells[0];
    const notes = result.all(el=>el.tag==='li').map(el=>el.textContent);
    assert.equal(cells[0],label);
    assert.ok(result.find(el=>el.tag==='p'&&el.textContent===raw));
    assert.equal(notes.length,4);
    assert.ok(notes[0].includes('2026-12-01'));
    assert.ok(notes[2].includes(label));
    assert.ok(cells[4].includes('i2_percent=68.0') && cells[5].includes('0.9728141417748732'));
    assert.ok(cells[7].includes('⊕⊕⊕○'));
    const table = ctx.table1Preview({columns:[{column:raw}],rows:[{title:raw,values:{[raw]:raw}}],
      notes:['自动生成于 2026-12-01，字段以任务模板为准。']});
    const grid = table.find(el=>el.tag==='grid');
    assert.equal(grid.headers[2],raw);
    assert.equal(grid.cells[0][1],raw);
    assert.equal(grid.cells[0][2],raw);
    if (language === 'zh-CN') {
      assert.equal(notes[1],raw);
      assert.equal(cells[7],row.cells.certainty);
      continue;
    }
    for (const value of [...notes,cells[4],cells[5],cells[7],table.find(el=>el.tag==='li').textContent]) {
      const generated = value.replace(label,'');
      assert.doesNotMatch(generated,/[\u3400-\u9fff]|tables\.|\{\d+\}/);
      assert.match(generated,language==='ar' ? /[\u0600-\u06ff]/ : /[A-Za-z]/);
    }
  }
  assert.equal(JSON.stringify(row), snapshot);
});

test('new visible vocabulary has all ten translated locales',()=>{
 for(const file of ['table_wizards_polish_locale.js','analysis_rob_editor_locale.js']){const rows=[];vm.runInNewContext(read(file),{RFLang:{register:items=>rows.push(...items)}});assert.ok(rows.length);for(const row of rows){assert.equal(row.length,10);assert.ok(row.every(value=>typeof value==='string'&&value.trim()));assert.ok(row.aliases.length);}}
});
