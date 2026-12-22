/* Keep the native viewer's layout, toolbar, and annotation editor. A page
   gets its pixels and selectable text together, or both from the fallback. */
(() => {
  'use strict';
  let enabled = false, bench = null;
  const notify = () => document.dispatchEvent(new Event('reviewflow:pdf-source-changed'));

  function startWorker(bytes) {
    let worker, sequence = 0;
    const requests = new Map();
    function stop() {
      worker?.terminate();
      worker = null;
      for (const pending of requests.values()) {
        clearTimeout(pending.timer);
        pending.reject(new Error('Reader stopped'));
      }
      requests.clear();
    }
    function call(kind, args, transfer = []) {
      return new Promise((resolve, reject) => {
        if (!worker) return reject(new Error('Reader unavailable'));
        const id = ++sequence;
        requests.set(id, {resolve, reject, timer: setTimeout(stop, 8000)});
        try { worker.postMessage({kind,id,...args}, transfer); }
        catch { stop(); }
      });
    }
    try {
      worker = new Worker(new URL('./pdfcraft_worker.js?v=1',document.baseURI),
                          {type:'module',credentials:'omit'});
      worker.onerror = e => { e.preventDefault(); stop(); };
      worker.onmessageerror = stop;
      worker.onmessage = ({data}) => {
        const request = requests.get(data?.id);
        if (!request) return;
        if (data.error || !data.result) return stop();
        clearTimeout(request.timer);
        requests.delete(data.id);
        request.resolve(data.result);
      };
    } catch { stop(); }
    // PDF.js transfers the original to its worker. Use a single private copy.
    let copy;
    try { if (worker) copy=bytes.slice(); } catch { stop(); }
    const ready = copy ? call('open',{bytes:copy},[copy.buffer]).catch(()=>null) : Promise.resolve(null);
    return {ready,stop,render:(page,scale)=>call('render',{page,scale})};
  }

  function textContent(words, viewport) {
    if (!Array.isArray(words) || words.length > 50000) throw new Error();
    const items = [];
    for (const word of words) {
      const {text,x,y,width,height,angle=0} = word;
      if (typeof text !== 'string' || text.length > 65536 ||
          ![x,y,width,height,angle].every(Number.isFinite) ||
          width < 0 || height < 0 || x < -1 || y < -1 ||
          x+width > viewport.width+1 || y+height > viewport.height+1 ||
          angle !== 0) throw new Error();
      const str = text.replace(/[\r\n]+$/,'');
      if (!str || !width || !height) continue;
      const [left,base] = viewport.convertToPdfPoint(x, y + height * .8);
      const dir = /^[^\p{L}]*[\u0590-\u08ff]/u.test(str) ? 'rtl' : 'ltr';
      items.push({str,dir,width,height,transform:[height,0,0,height,left,base],
                  fontName:'reader',hasEOL:str !== text});
    }
    return {items,styles:{reader:{fontFamily:'sans-serif',ascent:.8,descent:-.2,vertical:false}},lang:null};
  }

  function bindDocument(doc, viewer, engine, current, pdfjs) {
    const getPage = doc.getPage.bind(doc);
    const pages = new WeakSet();
    doc.getPage = async number => {
      const page = await getPage(number);
      if (pages.has(page) || !current()) return page;
      pages.add(page);
      const original = page.render.bind(page);
      const stream = page.streamTextContent.bind(page);
      let layer = null, serial = 0;
      page.streamTextContent = params => {
        if (!layer) return stream(params);
        const content = layer;
        return new ReadableStream({start(controller){
          controller.enqueue(content);
          controller.close();
        }});
      };
      page.render = options => {
        const ctx = options.canvasContext;
        const turn = ++serial;
        layer=null;
        let fallback, cancelled = false;
        const live = () => !cancelled && current() && serial === turn;
        const task = {
          cancel(delay) { cancelled = true; fallback?.cancel(delay); },
          get separateAnnots() { return fallback?.separateAnnots ?? false; },
        };
        function check() {
          if (live()) return;
          const Cancel = pdfjs?.RenderingCancelledException || Error;
          throw new Cancel('Page no longer visible','canvas');
        }
        function mark(name) {
          const div = viewer.getPageView(number-1)?.div;
          if (div) div.dataset.rfRenderer = name;
        }
        task.promise = (async()=>{
          try {
            const info = await engine.ready;
            check();
            const {width,height} = ctx.canvas;
            const viewport = page.getViewport({scale:1});
            if (info?.numPages !== doc.numPages || !width || !height ||
                viewport.rotation || options.viewport.rotation || options.pageColors ||
                options.isEditing || page.userUnit > 1 || page.isPureXfa) throw new Error();
            const scale = width/viewport.width;
            const result = await engine.render(number,scale);
            check();
            const {rgba,words} = result;
            if (Math.abs(result.width-width)>1 || Math.abs(result.height-height) > 3 ||
                !Number.isInteger(result.width) || result.width<1 || result.height<1 ||
                !Number.isInteger(result.height) || !(rgba instanceof Uint8Array) ||
                rgba.byteLength !== result.width*result.height*4) throw new Error();
            const content = textContent(words,viewport);
            // Preserve a selectable text layer for pages whose text extractor
            // returned nothing. Native rendering also handles scanned pages.
            if (!content.items.length) throw new Error();
            if (result.height < height || result.width < width) {
              ctx.save();ctx.fillStyle='#fff';ctx.fillRect(0,0,width,height);ctx.restore();
            }
            ctx.putImageData(new ImageData(new Uint8ClampedArray(rgba.buffer,rgba.byteOffset,rgba.byteLength),
                                           result.width,result.height),0,0);
            layer=content;
            mark('pdfcraft');
          } catch {
            check();
            layer=null;
            fallback=original(options);
            fallback.onContinue=task.onContinue;
            await fallback.promise;
            check();
            mark('pdfjs');
          }
        })();
        return task;
      };
      return page;
    };
  }

  function validRect(r, width, height) {
    return Array.isArray(r) && r.length === 4 && r.every(Number.isFinite) &&
      r[0]>=0 && r[1]>=0 && r[2]>r[0] && r[3]>r[1] && r[2]<=width+.05 && r[3]<=height+.05;
  }
  function readSelection(session, range) {
    if (!range) {
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed || selection.rangeCount!==1) return null;
      range = selection.getRangeAt(0);
    }
    const root = session.root;
    const boundary = n => (n.nodeType===1?n:n.parentElement)?.closest('.textLayer');
    if (![range.startContainer,range.endContainer].every(n=>root.contains(n) && boundary(n))) return null;
    const pages=[], lines=[];
    let count=0;
    for (const layer of root.querySelectorAll('.page .textLayer')) {
      if (!range.intersectsNode(layer)) continue;
      const div=layer.closest('.page'), page=Number(div.dataset.pageNumber);
      const viewport=session.viewer.getPageView(page-1)?.pdfPage?.getViewport({scale:1});
      const box=layer.getBoundingClientRect();
      if (!viewport || !box.width || !box.height) return null;
      const rects=[];
      const dx=viewport.width/box.width, dy=viewport.height/box.height;
      const clip=(v,max)=>Math.max(0, Math.min(max,Math.round(v*10)/10));
      const slice=range.cloneRange();
      if (!layer.contains(slice.startContainer)) slice.setStart(layer,0);
      if (!layer.contains(slice.endContainer)) slice.setEnd(layer,layer.childNodes.length);
      const copy=slice.cloneContents();
      for (const br of copy.querySelectorAll('br')) br.replaceWith('\n');
      const line=copy.textContent.trim();
      if (!line) continue;
      lines.push(line);
      // Ranges covering a whole span include its border box and the text
      // inside it. Only use the text to avoid duplicate rectangles.
      const rectangles=[];
      const walker=document.createTreeWalker(layer,NodeFilter.SHOW_TEXT);
      for(let node=walker.nextNode();node;node=walker.nextNode()){
        if (!slice.intersectsNode(node) || !node.length) continue;
        const fragment=document.createRange();
        fragment.setStart(node,node===slice.startContainer?slice.startOffset:0);
        fragment.setEnd(node,node===slice.endContainer?slice.endOffset:node.length);
        if (!fragment.collapsed) rectangles.push(...fragment.getClientRects());
      }
      for (const b of rectangles) {
        if (b.width < .1 || b.height < .1) continue;
        const rect=[clip((b.left-box.left)*dx,viewport.width),clip((b.top-box.top)*dy,viewport.height),
                    clip((b.right-box.left)*dx,viewport.width),clip((b.bottom-box.top)*dy,viewport.height)];
        if (!validRect(rect,viewport.width,viewport.height)) continue;
        const last=rects.at(-1);
        if (last && Math.abs(last[1]-rect[1]) < 1 && Math.abs(last[3]-rect[3]) < 1 &&
            rect[0]<=last[2]+3 && rect[2]>=last[0]-3) {
          last[0]=Math.min(last[0],rect[0]); last[2]=Math.max(last[2],rect[2]);
        } else rects.push(rect);
      }
      count+=rects.length;
      if (!rects.length || count>200 || pages.length && pages.at(-1).page+1!==page) return null;
      pages.push({page,rects});
    }
    const text=lines.join('\n');
    return text && text.length<=8000 && pages.length ? {text,pages} : null;
  }

  // Older annotations have no file digest. Reconstruct a range only if the
  // current page contains this exact text at the recorded position. A stale
  // rectangle, overlapping annotations or an ambiguous match require reselection.
  function readHighlight(session, rows, event) {
    const div=event.target.closest('.page'), layer=div?.querySelector('.textLayer');
    if (!layer || !div.querySelector('.our-hl-layer .hrect')) return null;
    const page=Number(div.dataset.pageNumber);
    const vp=session.viewer.getPageView(page-1)?.pdfPage?.getViewport({scale:1});
    const box=layer.getBoundingClientRect();
    if (!vp || !box.width || !box.height) return null;
    const x=(event.clientX-box.left)*vp.width/box.width;
    const y=(event.clientY-box.top)*vp.height/box.height;
    const hits=rows.filter(row=>row.page===page && Array.isArray(row.rects) &&
      row.rects.some(r=>validRect(r,vp.width,vp.height) && x>=r[0] && x<=r[2] && y>=r[1] && y<=r[3]));
    if (hits.length!==1) return null;
    const {text,rects}=hits[0];
    if (!text || text.length>8000 || rects.length>200 || !rects.every(r=>validRect(r,vp.width,vp.height))) return null;
    const needle=text.replace(/\s+/g,'');
    if (!needle) return null;
    const walker=document.createTreeWalker(layer,NodeFilter.SHOW_TEXT);
    let body='', match=null;
    const nodes=[], offsets=[];
    for (let node=walker.nextNode();node;node=walker.nextNode()) {
      if (node.length>65536 || body.length+node.length>250000) return null;
      for (let i=0;i<node.length;i++) {
        if (/\s/.test(node.data[i])) continue;
        body+=node.data[i]; nodes.push(node); offsets.push(i);
      }
    }
    // PDF.js can store a word as both a text rect and a taller span rect.
    // Check each box against the freshly selected line, in both directions.
    const covered=(a,b)=>a.every(([l,t,r,d])=>b.some(([x1,y1,x2,y2])=>
      Math.abs((d+t-y2-y1)/2)<=2 && l>=x1-2 && r<=x2+2 && Math.abs(d-t-y2+y1)<=8));
    let attempts=0;
    for (let at=body.indexOf(needle); at!==-1; at=body.indexOf(needle,at+1)) {
      if (++attempts>64) return null;
      const end=at+needle.length-1, range=document.createRange();
      range.setStart(nodes[at],offsets[at]);
      range.setEnd(nodes[end],offsets[end]+1);
      const selected=readSelection(session,range);
      if (!selected || selected.pages.length!==1 || selected.text.replace(/\s+/g,' ')!==text.trim().replace(/\s+/g,' ')) continue;
      const actual=selected.pages[0].rects;
      if (!covered(rects,actual) || !actual.every(([l,t,r,b])=>{
        const row=rects.filter(([,y,,d])=>Math.abs((d+y-t-b)/2)<=2).sort((a,b)=>a[0]-b[0]);
        let right=l;
        for (const item of row) {
          if (item[0]>right+3) return false;
          right=Math.max(right,item[2]);
        }
        return right>=r-2;
      })) continue;
      if (match) return null;
      match=selected;
    }
    return match;
  }

  function codingSession(opt,current) {
    let sha256='', last=null, jump=0;
    const root=opt.viewerEl, controller=new AbortController();
    const key=opt.getArticle()?.zotero_key;
    const source=()=>current() && session.doc && sha256 && key && !opt.wrap.hidden ? {key,sha256}:null;
    const session={root,source,
      setHash(value) {sha256=value;if(source())notify();},
      close() { jump++;last=null;controller.abort();if(bench===session){bench=null;notify();} },
      capture() {
        if (!source()) return null;
        const selection=window.getSelection();
        if (!selection.isCollapsed && root.contains(selection.anchorNode)) last=readSelection(session);
        return last ? {...source(),...structuredClone(last)} : null;
      },
      async locate(record) {
        const ticket=++jump;
        if (!source() || record?.key!==key || record.sha256!==sha256 ||
            !Array.isArray(record.pages) || !record.pages.length || record.pages.length>200) return false;
        const active=()=>ticket===jump && !!source();
        let total=0;
        try {
          const dims=[];
          for (const {page,rects} of record.pages) {
            if (!Number.isInteger(page) || page<1 || page>session.doc.numPages ||
                !Array.isArray(rects) || !rects.length || (total+=rects.length)>200) return false;
            const vp=(await session.doc.getPage(page)).getViewport({scale:1});
            if (!active() || !rects.every(r=>validRect(r,vp.width,vp.height))) return false;
            dims.push(vp);
          }
          session.viewer.currentPageNumber=record.pages[0].page;
          await new Promise(resolve=>requestAnimationFrame(resolve));
          if (!active()) return false;
          for (const el of root.querySelectorAll('.rf-citation-position')) el.remove();
          let first;
          for (const [i,{page,rects}] of record.pages.entries()) {
            const div=session.viewer.getPageView(page-1)?.div;
            if (!div) return false;
            const vp=dims[i];
            for (const [x,y,right,bottom] of rects) {
              const mark=document.createElement('div');
              mark.className='rf-citation-position';
              Object.assign(mark.style,{position:'absolute',pointerEvents:'none',zIndex:6,
                background:'rgba(248,181,39,.34)',outline:'1px solid #c58a16',
                left:x/vp.width*100+'%',top:y/vp.height*100+'%',
                width:(right-x)/vp.width*100+'%',height:(bottom-y)/vp.height*100+'%'});
              div.append(mark);
              first ||= mark;
              setTimeout(()=>mark.remove(),4500);
            }
          }
          first.scrollIntoView({block:'center',inline:'nearest'});
          return true;
        } catch {return false;}
      }
    };
    root.addEventListener('pointerdown',()=>{last=null;},{signal:controller.signal});
    root.addEventListener('click',event=>{
      if (!source() || !window.getSelection()?.isCollapsed) return;
      last=readHighlight(session,opt.getRows?.() || [],event);
      if (last) {
        void session.locate({...source(),...last});
      }
    },{signal:controller.signal});
    document.addEventListener('selectionchange',()=>{
      const s=window.getSelection();
      if (!current() || !s || s.isCollapsed || !root.contains(s.anchorNode)) return;
      last=null;
      if (session.queued) return;
      session.queued=true;
      requestAnimationFrame(()=>{
        session.queued=false;
        if (current() && session.viewer && root.contains(window.getSelection()?.anchorNode)) {
          last=readSelection(session);
        }
      });
    },{signal:controller.signal});
    bench=session;
    return session;
  }

  function prepare(bytes,opt,current,pdfjs) {
    if (!enabled) return null;
    let closed=false;
    const valid=()=>!closed && enabled && current();
    const coding=opt.viewerEl.id==='cbPdfViewerEl' ? codingSession(opt,valid) : null;
    if (coding && globalThis.crypto?.subtle) {
      crypto.subtle.digest('SHA-256',bytes).then(hash=>{
        if (valid()) coding.setHash(Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join(''));
      }).catch(()=>{});
    }
    const engine=startWorker(bytes);
    return {
      attach(doc,viewer) {
        if (coding) {
          Object.assign(coding,{doc,viewer});
          if (coding.source()) notify();
        }
        bindDocument(doc,viewer,engine,valid,pdfjs);
      },
      close() {closed=true;engine.stop();coding?.close();}
    };
  }
  globalThis.RFPdfSelection={
    enabled:()=>enabled,
    setSwitch:on=>{enabled=on===true;},
    prepare,
    source:()=>bench?.source()||null,
    capture:()=>bench?.capture()||null,
    locate:record=>bench?.locate(record)??Promise.resolve(false)
  };
})();
