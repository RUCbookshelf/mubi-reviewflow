/* Keep the native viewer's layout, toolbar, and annotation editor. A page
   gets its pixels and selectable text together, or both from the fallback. */
(() => {
  'use strict';
  const protocol = 3;
  let enabled = false, bench = null;
  const notify = () => document.dispatchEvent(new Event('reviewflow:pdf-source-changed'));

  function navigation({pdfjsViewer}, opt, eventBus, linkService, getViewer) {
    const ui = opt.ui, label = ui.pageNum;
    if (!label || !pdfjsViewer.PDFFindController) return null;
    const toolbar = label.closest('.pdf-toolbar');
    const prefix = label.id.replace(/PageNum$/, '');
    const findController = new pdfjsViewer.PDFFindController({linkService,eventBus});
    // The host owns navigation and authorized PDF downloads.
    linkService.externalLinkEnabled = false;
    let pdf = null;
    eventBus.on('textlayerrendered',alignText);
    eventBus.on('pagechanging',({pageNumber})=>{
      const viewer=getViewer(), doc=pdf;
      if (!doc || viewer?.currentScaleValue!=='page-width') return;
      requestAnimationFrame(()=>{
        if (doc!==pdf || viewer.currentPageNumber!==pageNumber || viewer.currentScaleValue!=='page-width') return;
        const page=viewer.getPageView(pageNumber-1);
        if (page && viewer.container.clientWidth && Math.abs(page.width-viewer.container.clientWidth)>2) {
          viewer.currentScaleValue='page-width';
          // A scale change may restore the previous scroll location.
          if (viewer.currentPageNumber!==pageNumber) viewer.currentPageNumber=pageNumber;
        }
      });
    });
    const labels = [];
    function name(element, key) {
      labels.push([element, key]);
      return element;
    }
    function updateLabels() {
      for (const [element,key] of labels) {
        const text = T('desk.'+key);
        element.title = text;
        element.setAttribute('aria-label',text);
      }
      for (const button of toolbar.querySelectorAll('button[title]')) {
        button.setAttribute('aria-label',button.title);
      }
      query.placeholder = T('desk.pdfFind');
    }
    const make = (tag,suffix,cls) => {
      const element = document.createElement(tag);
      element.id = prefix+suffix;
      element.className = cls;
      return element;
    };
    function control(suffix,key,path) {
      const item = name(make('button',suffix,'pdfbtn rf-pdf-command'),key);
      item.type = 'button';
      const ns='http://www.w3.org/2000/svg';
      const svg=document.createElementNS(ns,'svg'), line=document.createElementNS(ns,'path');
      svg.setAttribute('viewBox','0 0 24 24');
      svg.setAttribute('aria-hidden','true');
      line.setAttribute('d',path);
      svg.append(line);
      item.append(svg);
      return item;
    }
    const find = control('Find','pdfFind','M20.5 20.5 16 16 M18 10.5a7.5 7.5 0 1 0-15 0 7.5 7.5 0 1 0 15 0');
    const bar = make('div','FindBar','rf-pdf-query');
    bar.hidden = true;
    bar.setAttribute('role','search');
    const query = name(make('input','FindText','rf-pdf-search'),'pdfFind');
    query.type='search';
    query.autocomplete='off';
    query.spellcheck=false;
    query.dir='auto';
    const count = make('output','Matches','rf-pdf-matches');
    count.dir='ltr';
    count.setAttribute('aria-live','polite');
    const prev = control('FindPrev','pdfPrevMatch','m5 15 7-7 7 7');
    const next = control('FindNext','pdfNextMatch','m5 9 7 7 7-7');
    const dismiss = control('FindClose','pdfCloseFind','M6 6l12 12M18 6 6 18');
    bar.append(query,count,prev,next,dismiss);
    find.setAttribute('aria-controls',bar.id);
    find.setAttribute('aria-expanded','false');
    toolbar.insertBefore(find,ui.prev);
    toolbar.append(bar);
    const input = name(make('input','PageInput','rf-pdf-jump'),'pdfPage');
    input.type='text';
    input.inputMode='numeric';
    input.autocomplete='off';
    input.dir='ltr';
    input.hidden=true;
    label.after(input);
    function keyboard(button,key) {
      name(button,key);
      button.tabIndex=0;
      button.setAttribute('role','button');
      button.addEventListener('keydown',event=>{
        if (!['Enter',' '].includes(event.key)) return;
        event.preventDefault();
        button.click();
      });
    }
    keyboard(ui.zoomLevel,'pdfFit');
    keyboard(label,'pdfPage');
    label.setAttribute('aria-controls',input.id);
    label.setAttribute('dir','ltr');
    function endJump(focus) {
      input.hidden=true;
      input.value='';
      input.removeAttribute('aria-invalid');
      label.hidden=false;
      if (focus) label.focus();
    }
    label.addEventListener('click',()=>{
      if (!pdf) return;
      label.hidden=true;
      input.hidden=false;
      input.value=String(getViewer().currentPageNumber);
      input.focus();
      input.select();
    });
    input.addEventListener('blur',()=>endJump(false));
    input.addEventListener('input',()=>input.removeAttribute('aria-invalid'));
    input.addEventListener('keydown',event=>{
      if (event.isComposing) return;
      if (event.key==='Escape') { event.preventDefault(); endJump(true); return; }
      if (event.key!=='Enter' || !pdf) return;
      event.preventDefault();
      const raw=input.value.trim().replace(/[٠-٩۰-۹]/g,c=>String(c.charCodeAt(0)&15));
      const page=Number(raw);
      if (!/^\d+$/.test(raw) || page<1 || page>pdf.numPages) {
        input.setAttribute('aria-invalid','true');
        input.select();
        return;
      }
      getViewer().currentPageNumber=page;
      endJump(true);
    });
    function showFind() {
      if (!pdf) return;
      bar.hidden=false;
      toolbar.classList.add('rf-pdf-finding');
      find.setAttribute('aria-expanded','true');
      query.focus();
      query.select();
    }
    function closeFind(restore) {
      if (!bar.hidden) eventBus.dispatch('findbarclose',{source:bar});
      bar.hidden=true;
      toolbar.classList.remove('rf-pdf-finding');
      find.setAttribute('aria-expanded','false');
      query.value=count.textContent='';
      if (restore) find.focus();
    }
    function search(repeat,back=false) {
      if (!pdf || bar.hidden) return;
      if (!repeat) count.textContent=query.value?'…':'';
      eventBus.dispatch('find',{source:bar,type:repeat?'again':'',query:query.value,
        findPrevious:back,highlightAll:true,caseSensitive:false,entireWord:false,matchDiacritics:false});
    }
    function result({source,matchesCount,state,rawQuery}) {
      if (!pdf || bar.hidden || !query.value || source!==findController ||
          rawQuery!=null && rawQuery!==query.value || !matchesCount) return;
      count.textContent=state===3?'…':matchesCount.current+' / '+matchesCount.total;
    }
    eventBus.on('updatefindmatchescount',result);
    eventBus.on('updatefindcontrolstate',result);
    find.addEventListener('click',showFind);
    dismiss.addEventListener('click',()=>closeFind(true));
    prev.addEventListener('click',()=>search(true,true));
    next.addEventListener('click',()=>search(true));
    query.addEventListener('input',event=>{ if (!event.isComposing) search(false); });
    query.addEventListener('compositionend',()=>search(false));
    query.addEventListener('keydown',event=>{
      if (!event.isComposing && event.key==='Enter') {event.preventDefault(); search(true,event.shiftKey);}
    });
    bar.addEventListener('keydown',event=>{
      if (!event.isComposing && event.key==='Escape') {event.preventDefault(); closeFind(true);}
    });
    opt.wrap.addEventListener('keydown',event=>{
      if (!event.defaultPrevented && !event.isComposing && (event.ctrlKey || event.metaKey) &&
          !event.altKey && event.key.toLowerCase()==='f' && pdf) {
        event.preventDefault();
        showFind();
      }
    });
    document.addEventListener('reviewflow:language-changed',updateLabels);
    updateLabels();
    return {findController, document(value) {
      closeFind(false);
      endJump(false);
      pdf=value;
      linkService.setDocument(value);
      find.disabled=!pdf;
    }};
  }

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
        requests.set(id, {kind, page:args.page, resolve, reject, timer: setTimeout(stop, 8000)});
        try { worker.postMessage({protocol,kind,id,...args}, transfer); }
        catch { stop(); }
      });
    }
    try {
      worker = new Worker(new URL('./pdfcraft_worker.js?v=3',document.baseURI),
                          {type:'module',credentials:'omit'});
      worker.onerror = e => { e.preventDefault(); stop(); };
      worker.onmessageerror = stop;
      worker.onmessage = ({data}) => {
        const request = requests.get(data?.id);
        if (!request) return;
        if (data.protocol !== protocol || data.kind !== request.kind || data.page !== request.page ||
            data.error || !data.result) return stop();
        clearTimeout(request.timer);
        requests.delete(data.id);
        request.resolve(data.result);
      };
    } catch { stop(); }
    // PDF.js transfers the original to its worker. Use a single private copy.
    let copy;
    try { if (worker) copy=bytes.slice(); } catch { stop(); }
    const ready = copy ? call('open',{bytes:copy},[copy.buffer]).catch(()=>null) : Promise.resolve(null);
    return {ready,stop,text:page=>call('text',{page}),render:(page,scale)=>call('render',{page,scale})};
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
      // Fonts may encode shaped Arabic forms. Keep the logical letter sequence
      // so that copying and searching agree without rewriting math symbols.
      const str = text.replace(/[\r\n]+$/,'')
        .replace(/[\ufb50-\ufdff\ufe70-\ufefc]+/gu, forms => forms.normalize('NFKC'));
      if (!str || !width || !height) continue;
      const [left,base] = viewport.convertToPdfPoint(x, y + height * .8);
      const dir = /^[^\p{L}]*[\u0590-\u08ff]/u.test(str) ? 'rtl' : 'ltr';
      items.push({str,dir,width,height,transform:[height,0,0,height,left,base],
                  fontName:'reader',hasEOL:str !== text});
    }
    return {items,styles:{reader:{fontFamily:'sans-serif',ascent:.8,descent:-.2,vertical:false}},lang:null};
  }

  // The browser's substitute font can be considerably wider than the PDF
  // glyphs, especially in mixed scripts. Keep advances only for live pages.
  const advances = new WeakMap();
  function alignText({source,error}) {
    const page=source?.pdfPage, layer=source?.textLayer?.div;
    const items=page && advances.get(page);
    if (error || !layer || !items?.length || page.userUnit>1) return;
    const spans=layer.querySelectorAll('span[role="presentation"]');
    if (items.length!==spans.length) return;
    const vp=page.getViewport({scale:1}), box=layer.getBoundingClientRect();
    const turned=vp.rotation%180!==0;
    const scale=turned ? box.height/vp.height : box.width/vp.width;
    if (!scale) return;
    // Read the layout first, then write once. Leave vertical writing and
    // individually transformed runs in the native viewer's coordinate system.
    const adjustments=[];
    for (const [i,span] of spans.entries()) {
      const width=items[i];
      if (!width) continue;
      const bounds=span.getBoundingClientRect();
      const size=turned?bounds.height:bounds.width;
      const ratio=width*scale/size;
      if (ratio>=.5 && ratio<=2 && Math.abs(size-width*scale)>.15) {
        adjustments.push([span,ratio]);
      }
    }
    for (const [span,ratio] of adjustments) span.style.transform+=' scaleX('+ratio+')';
  }

  function trackWidths(page,params,stream) {
    if (!params?.includeMarkedContent || !stream?.pipeThrough || typeof TransformStream==='undefined') return stream;
    const widths=[];
    advances.set(page,widths);
    return stream.pipeThrough(new TransformStream({transform(chunk,controller) {
      for (const item of chunk.items) {
        if (!item.str) continue;
        const [a,b,c,d]=item.transform;
        widths.push(!b && !c && a>0 && d>0 && item.dir!=='ttb' ? item.width : 0);
      }
      controller.enqueue(chunk);
    }}));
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
      let layer = null, serial = 0, native = false;
      const extract = page.getTextContent?.bind(page);
      // Find builds its index before some pages have ever been drawn. Their
      // column order must match the visible layer, without rasterizing them.
      if (extract) page.getTextContent = async params => {
        if (!params?.disableNormalization || native) return extract(params);
        if (layer) return layer;
        try {
          const viewport=page.getViewport({scale:1});
          if (!viewport.rotation && !page.isPureXfa && !(page.userUnit>1) &&
              (await engine.ready)?.numPages===doc.numPages && current()) {
            const content=textContent((await engine.text(number)).words,viewport);
            if (!current()) return {items:[],styles:{}};
            if (!native && content.items.length) return content;
          }
        } catch { /* The local fallback owns both the page and its text. */ }
        return current()?extract(params):{items:[],styles:{}};
      };
      page.streamTextContent = params => {
        if (!layer) return trackWidths(page,params,stream(params));
        const content = layer;
        return trackWidths(page,params,new ReadableStream({start(controller){
          controller.enqueue(content);
          controller.close();
        }}));
      };
      page.render = options => {
        const ctx = options.canvasContext;
        const turn = ++serial;
        layer=null;
        let fallback, stop, cancelled = false;
        const Cancel = pdfjs?.RenderingCancelledException || Error;
        const interruption = () => new Cancel('Page no longer visible','canvas');
        const live = () => !cancelled && current() && serial === turn;
        const task = {
          cancel(delay) {
            cancelled = true;
            // PDF.js clears the page's canvas when its render promise rejects.
            // Reject now, before a replacement canvas is installed. A late
            // worker reply must never remove the replacement.
            stop(interruption());
            fallback?.cancel(delay);
          },
          get separateAnnots() { return fallback?.separateAnnots ?? false; },
        };
        function check() {
          if (!live()) throw interruption();
        }
        function mark(name) {
          const div = viewer.getPageView(number-1)?.div;
          if (div) div.dataset.rfRenderer = name;
        }
        const paint = async()=>{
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
            native=false;
            layer=content;
            mark('pdfcraft');
          } catch {
            check();
            layer=null;
            native=true;
            fallback=original(options);
            fallback.onContinue=task.onContinue;
            await fallback.promise;
            check();
            mark('pdfjs');
          }
        };
        task.promise = new Promise((resolve,reject)=>{
          stop=reject;
          paint().then(resolve,reject);
        });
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
      const vertical=viewport.rotation%180!==0;
      const walker=document.createTreeWalker(layer,NodeFilter.SHOW_TEXT);
      for(let node=walker.nextNode();node;node=walker.nextNode()){
        if (!slice.intersectsNode(node) || !node.length) continue;
        const fragment=document.createRange();
        fragment.setStart(node,node===slice.startContainer?slice.startOffset:0);
        fragment.setEnd(node,node===slice.endContainer?slice.endOffset:node.length);
        if (fragment.collapsed) continue;
        // A browser range includes font ascent/descent outside the PDF line.
        // Keep its partial text extent, but bound the other axis to the run.
        const run=node.parentElement?.closest('span[role="presentation"]');
        const line=run?.getBoundingClientRect();
        for (const rect of fragment.getClientRects()) {
          if (!line || !line.width || !line.height) rectangles.push(rect);
          else rectangles.push(vertical
            ? new DOMRect(line.x,rect.y,line.width,rect.height)
            : new DOMRect(rect.x,line.y,rect.width,line.height));
        }
      }
      for (const b of rectangles) {
        if (b.width < .1 || b.height < .1) continue;
        const rect=[clip((b.left-box.left)*dx,viewport.width),clip((b.top-box.top)*dy,viewport.height),
                    clip((b.right-box.left)*dx,viewport.width),clip((b.bottom-box.top)*dy,viewport.height)];
        if (!validRect(rect,viewport.width,viewport.height)) continue;
        const last=rects.at(-1);
        const along=vertical?1:0, across=1-along;
        const gap=Math.max(3,(rect[across+2]-rect[across])*.6);
        if (last && Math.abs(last[across]-rect[across]) < 1 && Math.abs(last[across+2]-rect[across+2]) < 1 &&
            rect[along]<=last[along+2]+gap && rect[along+2]>=last[along]-gap) {
          last[along]=Math.min(last[along],rect[along]);
          last[along+2]=Math.max(last[along+2],rect[along+2]);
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
    return matchHighlight(session,layer,vp,hits[0]);
  }
  function matchHighlight(session,layer,vp,{text,rects}) {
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
    const byLine=boxes=>vp.rotation%180 ? boxes.map(([l,t,r,b])=>[t,l,b,r]) : boxes;
    const stored=byLine(rects);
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
      const actual=byLine(selected.pages[0].rects);
      if (!covered(stored,actual) || !actual.every(([l,t,r,b])=>{
        const row=stored.filter(([,y,,d])=>Math.abs((d+y-t-b)/2)<=2).sort((a,b)=>a[0]-b[0]);
        let right=l;
        for (const item of row) {
          if (item[0]>right+Math.max(3,(b-t)*.6)) return false;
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
          // On compact screens the form hides the document. Reveal it only after
          // confirming the article, source hash, page numbers and all rectangles.
          root.dispatchEvent(new Event('reviewflow:show-evidence-page',{bubbles:true}));
          if (!active()) return false;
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
    function clearChoice() {
      last=null;
      root.querySelector('button.hrect[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
    }
    root.addEventListener('pointerdown',clearChoice,{signal:controller.signal});
    root.addEventListener('click',event=>{
      if (!source()) return;
      const button=event.target.closest('button.hrect[data-highlight-id]');
      let point=event;
      if (button && event.detail===0) {
        window.getSelection()?.removeAllRanges();
        clearChoice();
        const b=button.getBoundingClientRect();
        point={target:button,clientX:b.x+b.width/2,clientY:b.y+b.height/2};
      } else if (!window.getSelection()?.isCollapsed) return;
      last=readHighlight(session,opt.getRows?.() || [],point);
      if (last) {
        button?.setAttribute('aria-pressed','true');
        void session.locate({...source(),...last});
      }
    },{signal:controller.signal});
    document.addEventListener('selectionchange',()=>{
      const s=window.getSelection();
      if (!current() || !s || s.isCollapsed || !root.contains(s.anchorNode)) return;
      clearChoice();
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
    let view=null;
    return {
      lineRects(page,vp,text,rects) {
        if (!valid() || !view || !rects.length) return rects;
        const root=opt.viewerEl, layer=view.getPageView(page-1)?.div?.querySelector('.textLayer');
        if (!layer) return rects;
        const match=matchHighlight({viewer:view,root},layer,vp,{text,rects});
        return match?.pages[0].rects || rects;
      },
      attach(doc,viewer) {
        view=viewer;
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
    navigation,
    enabled:()=>enabled,
    setSwitch:on=>{enabled=on===true;},
    prepare,
    source:()=>bench?.source()||null,
    capture:()=>bench?.capture()||null,
    locate:record=>bench?.locate(record)??Promise.resolve(false)
  };
})();
