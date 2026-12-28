const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../../custom_frontend/screen_reader.js'),'utf8');

test('an already visible ML hint follows asynchronously loaded/saved cluster strategy',()=>{
  const events=new Map(),storage=new Map();let currentTip=null,locale='en';
  function el(tag,attrs={},...children){return {tag,...attrs,textContent:attrs.text||'',children,style:{},hidden:false,remove(){currentTip=null;},querySelector(selector){return this.children.find(child=>selector==='span'?child.tag==='span':child.class?.split(' ').includes(selector.slice(1)));}};}
  const c={el,S:{al:{strategy:'max'}},T:key=>locale+':'+key,localStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)},document:{addEventListener:(name,handler)=>events.set(name,handler)},mlStatus:{before:node=>currentTip=node},aiButton:{click(){}}};
  const start=source.indexOf("  const TIP_KEY='rf_screen_ml_tip';");
  vm.runInNewContext(source.slice(start,source.indexOf('  /* ---- F59',start)),c);
  c.buildTip();assert.equal(currentTip.hidden,false);assert.match(currentTip.querySelector('span').textContent,/纳入概率/);
  c.S.al.strategy='cluster';assert.equal(typeof events.get('reviewflow:al-settings-loaded'),'function');events.get('reviewflow:al-settings-loaded')();
  assert.equal(currentTip.hidden,true);assert.equal(currentTip.style.display,'none');assert.match(currentTip.querySelector('span').textContent,/al.strategy.cluster.hint/);
  c.S.al.strategy='max';events.get('reviewflow:al-settings-saved')();assert.equal(currentTip.hidden,false);assert.equal(currentTip.style.display,'');assert.match(currentTip.querySelector('.btn').textContent,/启用机器学习排序/);
  locale='fr';events.get('reviewflow:language-changed')();assert.match(currentTip.querySelector('span').textContent,/^fr:/);
  currentTip.children[2].onclick();assert.equal(currentTip,null);events.get('reviewflow:al-settings-saved')();c.buildTip();assert.equal(currentTip,null,'A dismissed hint must not reappear on later setting loads.');
});
test('the "updating the ranking" line keeps its words while it is up and adds one sentence while only the front of an order is there; nothing happens when it is not up',()=>{
  /* A cluster order of many records comes in parts: while only the front is there the line says
     that the rest still follows the import order, next to its "updating" words. The line stays;
     only that added sentence comes and goes. */
  let line=null;
  // A hidden attribute on the element means that its hidden property is on, as in a browser.
  function el(tag,attrs={},...children){const node={tag,...attrs,textContent:attrs.text||'',children,remove(){line=null;},get lastElementChild(){return this.children[this.children.length-1];}};if('hidden' in attrs)node.hidden=true;return node;}
  const c={el,T:key=>'T:'+key,mlStatus:{after(node){line=node;}}};
  const start=source.indexOf('  /* ---- F59');
  vm.runInNewContext(source.slice(start,source.indexOf('  /* ---- F28',start)),c);
  c.rankingText('列表前部的文献已按主题排序，其余文献暂按导入顺序排列。');
  assert.equal(line,null,'no line is up: nothing to change and no error');
  const done=c.ranking(true);
  assert.equal(line.children[1].textContent,'T:排序更新中…');
  assert.ok(line.children[2].hidden,'nothing is said about the rest while the whole order is still being counted');
  c.rankingText('列表前部的文献已按主题排序，其余文献暂按导入顺序排列。');
  assert.equal(line.children[1].textContent,'T:排序更新中…','the updating words stay where they are');
  assert.equal(line.children[2].hidden,false);
  assert.equal(line.children[2].textContent,'T:列表前部的文献已按主题排序，其余文献暂按导入顺序排列。');
  c.rankingText('排序更新中…');
  assert.equal(line.children[1].textContent,'T:排序更新中…');
  assert.equal(line.children[2].hidden,true,'the added sentence goes once it no longer applies');
  assert.equal(line.children[2].textContent,'','and leaves nothing behind: the line reads as only what is on show');
  done();
  assert.equal(line,null,'the line is taken down when the order has arrived');
});
