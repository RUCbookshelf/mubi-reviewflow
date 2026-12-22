'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function fixture({writable=true, saved={}, enabled=true}={}) {
  const key='paper', sha256='a'.repeat(64);
  let source={key,sha256}, valid=true, editable=writable;
  let selection={...source,text:'Randomized 80',pages:[{page:3,rects:[[10,20,50,30]]}]};
  const calls=[], alerts=[];
  function el(tag,attrs={}) {
    const events = new Map();
    return {tag,attrs,children:[],dataset:{},isConnected:true,value:'',textContent:attrs.text||'',
      addEventListener(name,fn){events.set(name,fn);},
      removeEventListener(name){events.delete(name);},
      dispatchEvent(event){events.get(event.type)?.(event);},
      setAttribute(name,value){attrs[name]=value;},
      append(...nodes){this.children.push(...nodes);},
      replaceChildren(...nodes){this.children=nodes;},
      click(){return (attrs.onclick||events.get('click'))?.();},
      focus(){this.focused=true;},
      setSelectionRange(start,end){this.caret=[start,end];},
      all(cls){return [this,...this.children.flatMap(node=>node.all?.(cls)||[])].filter(n=>n.attrs.class?.split(' ').includes(cls));}
    };
  }
  const document=el('document');
  const env={document, el, Event:class {constructor(type){this.type=type;}},
    T:key=>key, toast:msg=>alerts.push(msg),
    RFPdfSelection:{enabled:()=>enabled,source:()=>source,capture:()=>selection,
      locate:async q=>{calls.push(q);return true;}}};
  env.window=env;
  const filename=path.join(__dirname,'../../custom_frontend/pdf_evidence.js');
  if(fs.existsSync(filename))vm.runInNewContext(fs.readFileSync(filename,'utf8'),env);
  assert.equal(typeof env.RFPdfEvidence?.create,'function','the coding form can attach PDF quotations');
  const editor=env.RFPdfEvidence.create({key,valid:()=>valid,canWrite:()=>editable});
  function attach(dim,section,record={}) {
    const card=el('div'),details=el('details'),input=el('textarea');
    input.value=record.text??'📝 Keep';details.append(input);card.append(details);
    editor.attach({dim,card,details,input,saved:record,writable,field:{name:'Participants',section}});
    return {card,details,input};
  }
  const first=attach('1','Recruitment',saved),other=attach('2','Follow-up');
  editor.sync();
  return {first,other,calls,alerts,editor,selection,
    intent(dim='1'){const out={};editor.intent(dim,out);return JSON.parse(JSON.stringify(out));},
    replace(s){source=s;document.dispatchEvent({type:'reviewflow:pdf-source-changed'});},
    invalidate(){valid=false;}, lock(){editable=false;editor.sync();},
    select(s){selection=s;}};
}

test('explicit field, duplicate clicks, saved position, retained manual edits and removal',async()=>{
  const f=fixture(), {card,input,details}=f.first;
  const cite=card.all('wf-pdf-cite')[0];
  assert.ok(cite);
  assert.equal(f.intent().pdf_quotes,undefined);
  cite.click();cite.click();
  assert.equal(input.value,'📝 Keep\n[PDF 3] Randomized 80');
  assert.equal(f.other.input.value,'📝 Keep');
  assert.deepEqual(f.intent('2'),{});
  assert.ok(details.open&&input.focused);
  const [q]=f.intent().pdf_quotes;
  assert.equal(q.offset,7);
  assert.deepEqual(q.pages,f.selection.pages);
  const reopened=fixture({saved:{text:input.value,pdf_quotes:[q]}});
  await reopened.first.card.all('wf-pdf-locate')[0].click();
  assert.deepEqual(JSON.parse(JSON.stringify(reopened.calls[0].pages)),q.pages);
  input.value='📄 '+input.value;input.dispatchEvent({type:'input'});
  assert.equal(f.intent().pdf_quotes[0].offset,9);
  input.value+='\nAfter';input.dispatchEvent({type:'input'});
  assert.equal(f.intent().pdf_quotes[0].offset,9);
  card.all('wf-pdf-remove')[0].click();
  assert.equal(input.value,'📄 📝 Keep\nAfter');
  assert.deepEqual(f.intent(),{});
});

test('multi-page quotation has a separate location per page, never searches by text',async()=>{
  const f=fixture(), {card}=f.first;
  f.selection.pages.push({page:4,rects:[[2,4,50,11]]});
  card.all('wf-pdf-cite')[0].click();
  assert.equal(f.first.input.value,'📝 Keep\n[PDF 3, 4] Randomized 80');
  await card.all('wf-pdf-locate')[1].click();
  assert.equal(f.calls[0].pages[0].page,4);
  f.select({...f.selection,pages:[{page:9,rects:[[7,32,17,40]]}]});
  card.all('wf-pdf-cite')[0].click();
  assert.equal(f.intent().pdf_quotes.length,2);
  const oldLocate=card.all('wf-pdf-locate')[0];
  f.replace({key:'paper',sha256:'b'.repeat(64)});
  assert.equal(card.all('wf-pdf-locate').length,0);
  assert.equal(card.all('wf-pdf-unavailable').length,2);
  await oldLocate.click();
  assert.equal(f.calls.length,1);
  assert.ok(f.first.input.value.includes('Randomized 80'));
});

test('an incomplete or misdirected receipt cannot mark a quotation saved',()=>{
  const f=fixture(), {card,input}=f.first;
  card.all('wf-pdf-cite')[0].click();
  const sent={'1':f.intent()};
  const response={text:input.value,...f.intent()};
  assert.equal(f.editor.confirmed(sent,{'1':{text:input.value}}),false);
  assert.equal(f.editor.confirmed(sent,{'2':response}),false);
  assert.equal(f.editor.confirmed(sent,{'1':response}),true);
  f.editor.saved();
  card.all('wf-pdf-remove')[0].click();
  assert.deepEqual(f.intent(),{pdf_quotes:[]});
  assert.equal(f.editor.confirmed({'1':f.intent()},{'1':{text:input.value}}),true);
});

test('read-only can locate but cannot change evidence, edited passage detaches only its own link',async()=>{
  const f=fixture();
  f.first.card.all('wf-pdf-cite')[0].click();
  const saved={...f.intent(),text:f.first.input.value};
  const read=fixture({writable:false,saved});
  assert.equal(read.first.card.all('wf-pdf-cite').length,0);
  assert.equal(read.first.card.all('wf-pdf-remove').length,0);
  await read.first.card.all('wf-pdf-locate')[0].click();
  assert.equal(read.calls.length,1);
  const edit=fixture({saved});
  edit.first.input.value=saved.text.replace('80','90');
  edit.first.input.dispatchEvent({type:'input'});
  assert.deepEqual(edit.intent(),{pdf_quotes:[]});
  assert.equal(edit.first.card.all('wf-pdf-locate').length,0);
  const paste=fixture({saved});
  paste.first.input.value='📄 '+saved.text+'\nAfter';
  paste.first.input.dispatchEvent({type:'input'});
  assert.deepEqual(paste.intent(),{pdf_quotes:[]},'whole-note replacements must not reattach by text');
});

test('wrong source, oversized and invalid selection, permission loss or stale form never append',()=>{
  for(const variant of [{key:'different'},{sha256:'b'.repeat(64)},{text:'x'.repeat(8001)},
    {pages:[{page:3,rects:[[10,2,10,4]]}]},{pages:[{page:3,rects:[[0,2,5,4]]} ,{page:4,rects:[]}]}]){
    const f=fixture();f.select({...f.selection,...variant});f.first.card.all('wf-pdf-cite')[0].click();
    assert.equal(f.first.input.value,'📝 Keep');
  }
  for(const method of ['invalidate','lock']){
    const f=fixture(),button=f.first.card.all('wf-pdf-cite')[0];
    f[method]();button.click();
    assert.equal(f.first.input.value,'📝 Keep');
  }
});
