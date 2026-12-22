'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');
const {ReadableStream} = require('node:stream/web');

function fixture(fail) {
  let terminated = 0, originals = 0, opened = 0, painted = 0;
  const workers = [];
  class Worker {
    constructor(){workers.push(this);}
    postMessage(req){
      const {id,kind} = req;
      if(kind==='open') opened++;
      if(fail === 'delay')return;
      const result=kind==='open'?{numPages:1}:{
        width:50,height:60,rgba:new Uint8Array(12000),
        words:[{text:'First ',x:2,y:10,width:11,height:6},{text:'line',x:14,y:10,width:12,height:6}]
      };
      if(fail==='size') result.width=123456789;
      queueMicrotask(()=>this.onmessage?.({data:{id,result,error:kind===fail}}));
    }
    terminate(){terminated++;}
  }
  const scope={crypto:webcrypto,AbortController,Uint8Array,Uint8ClampedArray,ReadableStream,Worker,URL,
    ImageData:class{},setTimeout,clearTimeout,Event,document:{baseURI:'https://review.example/sub/',dispatchEvent(){},addEventListener(){}},
    window:null};
  scope.window=scope;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../custom_frontend/pdfcraft_reader.js'),'utf8'),scope);
  const page={pageNumber:1,rotate:0, getViewport(){return {width:50,height:60,rotation:0,scale:1,convertToPdfPoint:(x,y)=>[x,60-y]}},
    render(){originals++;return {promise:Promise.resolve(),cancel(){}};},
    streamTextContent(){return 'original';}};
  const doc={numPages:1,async getPage(){return page;}};
  const div={dataset:{}};
  const opt={container:{addEventListener(){}},viewerEl:{addEventListener(){}},getArticle:()=>({zotero_key:'doc'})};
  const viewer={getPageView(){return {div};}};
  const render=()=>page.render({viewport:page.getViewport(),canvasContext:{
    canvas:{width:50,height:60},putImageData(){painted++;}}});
  return {api:scope.RFPdfSelection,doc,div,opt,viewer,render,workers,stats:()=>({terminated,originals,opened,painted})};
}
async function mount(f){
  const session=f.api.prepare(new Uint8Array([1,2,3]),f.opt,()=>true);
  session.attach(f.doc,f.viewer);
  const page=await f.doc.getPage(1);
  return {session,page};
}
test('No worker or transfer without explicit opt-in',()=>{
  const f=fixture();
  assert.equal(f.api.enabled(),false);
  assert.equal(f.api.prepare(new Uint8Array([1]),f.opt,()=>true),null);
  assert.equal(f.workers.length,0);
});
test('Draw and text share the same offline page and source',async()=>{
  const f=fixture();f.api.setSwitch(true);
  const {session,page}=await mount(f);
  await f.render().promise;
  assert.equal(f.div.dataset.rfRenderer,'pdfcraft');
  const {value}=await page.streamTextContent().getReader().read();
  assert.equal(value.items.map(i=>i.str).join(''),'First line');
  assert.equal(value.items[0].transform[4],2);
  assert.equal(f.stats().painted,1);
  assert.equal(f.stats().originals,0);
  session.close();assert.equal(f.stats().terminated,1);
});
for(const fail of ['open','render','size']){
  test('Worker failure or invalid dimensions restore native rendering: '+fail,async()=>{
    const f=fixture(fail);f.api.setSwitch(true);
    const {session,page}=await mount(f);
    await f.render().promise;
    assert.equal(f.stats().originals,1);
    assert.equal(page.streamTextContent(),'original');
    assert.equal(f.stats().painted,0);
    session.close();assert.equal(f.stats().terminated,1);
  });
}
test('Abandoning a pending document does not paint it or trigger fallback',async()=>{
  const f=fixture('delay');f.api.setSwitch(true);
  const {session}=await mount(f);
  const task=f.render();session.close();
  await task.promise.catch(()=>{});
  assert.equal(f.stats().painted+f.stats().originals,0);
  assert.equal(f.stats().terminated,1);
});

test('A rotation uses the matching native canvas and text, without reopening the PDF',async()=>{
  const f=fixture();f.api.setSwitch(true);
  const {session,page}=await mount(f);
  page.getViewport=()=>({width:60,height:50,rotation:90});
  await f.render().promise;
  assert.equal(f.stats().originals,1);
  assert.equal(page.streamTextContent(),'original');
  assert.equal(f.div.dataset.rfRenderer,'pdfjs');
  session.close();
});

test('Do not cite a document of the same name with different bytes or the wrong key',async()=>{
  const f=fixture();f.api.setSwitch(true);
  f.opt.viewerEl.id='cbPdfViewerEl';
  f.opt.wrap={hidden:false};
  const {session}=await mount(f);
  for(let i=0;!f.api.source() && i<50;i++)await new Promise(resolve=>setTimeout(resolve,5));
  const source=f.api.source();
  assert.equal(source.key,'doc');
  assert.equal(source.sha256,'039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81');
  const saved={...source,pages:[{page:1,rects:[[1,2,3,4]]}]};
  assert.equal(await f.api.locate({...saved,key:'other'}),false);
  assert.equal(await f.api.locate({...saved,sha256:'0'.repeat(64)}),false);
  assert.equal(await f.api.locate({...saved,pages:[{page:2,rects:[[1,2,3,4]]}]}),false);
  assert.equal(await f.api.locate({...saved,pages:[{page:1,rects:[[1,2,300,4]]}]}),false);
  assert.equal(f.viewer.currentPageNumber,undefined);
  session.close();
  assert.equal(f.api.source(),null);
  assert.equal(await f.api.locate(saved),false);
});
