/* A quotation belongs to one rendered, actor-private note. The reader owns PDF selection and navigation. */
(function () {
  'use strict';

  window.RFLang?.register([
    ['引文位置未确认，请重试保存。','Quotation location not confirmed. Retry saving.','Position de la citation non confirmée. Réessayez d’enregistrer.','Позиция цитаты не подтверждена. Повторите сохранение.','Ubicación de la cita sin confirmar. Vuelve a guardar.','引用位置を確認できません。もう一度保存してください。','Local da citação não confirmado. Tente salvar novamente.','Zitatposition nicht bestätigt. Bitte erneut speichern.','Положај цитата није потврђен. Покушајте поново да сачувате.','인용 위치를 확인하지 못했습니다. 다시 저장하세요.','لم يتم تأكيد موضع الاقتباس. أعد محاولة الحفظ.'],
    ['引到本项','Cite here','Citer ici','Цитировать здесь','Citar aquí','ここに引用','Citar aqui','Hier zitieren','Цитирај овде','여기에 인용','اقتبس هنا'],
    ['移除这条引文','Remove quotation','Retirer cette citation','Убрать цитату','Quitar cita','この引用を削除','Remover citação','Zitat entfernen','Уклони цитат','인용 삭제','إزالة الاقتباس'],
    ['请先在当前 PDF 中选中文字或点击高亮。','Select text or click a highlight in the current PDF first.','Sélectionnez du texte ou cliquez sur un surlignage dans le PDF actuel.','Выделите текст или нажмите на подсветку в текущем PDF.','Selecciona texto o pulsa un resaltado del PDF actual.','現在の PDF でテキストを選択するか、ハイライトをクリックしてください。','Selecione um texto ou clique em um destaque no PDF atual.','Text oder Markierung im aktuellen PDF auswählen.','Изаберите текст или кликните на означени део у отвореном PDF-у.','현재 PDF에서 텍스트를 선택하거나 강조 표시를 클릭하세요.','حدّد نصًا أو انقر على تظليل في ملف PDF الحالي أولًا.'],
    ['全文已更换，请核对原出处。','PDF replaced. Check the original source.','PDF remplacé. Vérifiez la source originale.','PDF заменён. Проверьте исходный документ.','El PDF ha cambiado. Comprueba la fuente original.','PDF が変更されました。元の出典を確認してください。','O PDF foi substituído. Confira a fonte original.','PDF ersetzt. Bitte die Originalquelle prüfen.','PDF је замењен. Проверите изворни документ.','PDF가 변경되었습니다. 원본을 확인하세요.','تم استبدال ملف PDF. راجع المصدر الأصلي.'],
    ['无法定位这条引文，请核对原文。','Cannot locate this quotation. Check the source.','Citation introuvable. Vérifiez la source.','Не удалось найти цитату. Проверьте источник.','No se encuentra la cita. Comprueba la fuente.','引用の位置を確認できません。原文を確認してください。','Não foi possível localizar esta citação. Confira a fonte.','Zitat nicht gefunden. Bitte die Quelle prüfen.','Цитат није пронађен. Проверите извор.','인용 위치를 찾을 수 없습니다. 원문을 확인하세요.','تعذّر تحديد موضع الاقتباس. راجع المصدر.'],
    ['未添加引文，请缩短选文或笔记。','Quotation not added. Shorten the selection or note.','Citation non ajoutée. Raccourcissez la sélection ou la note.','Цитата не добавлена. Сократите выделение или заметку.','Cita no añadida. Acorta la selección o la nota.','引用を追加できません。選択範囲またはメモを短くしてください。','Citação não adicionada. Encurte a seleção ou a nota.','Zitat nicht hinzugefügt. Auswahl oder Notiz kürzen.','Цитат није додат. Скратите одабрани текст или белешку.','인용을 추가하지 못했습니다. 선택 영역이나 메모를 줄이세요.','لم تتم إضافة الاقتباس. اختصر النص المحدّد أو الملاحظة.']
  ]);

  const count = text => Array.from(text).length;
  const snapshot = q => JSON.stringify([q.key,q.sha256,q.text,q.pages.map(p=>[p.page,p.rects])]);
  const passage = quote => '[PDF '+quote.pages.map(p=>p.page).join(', ')+'] '+quote.text;
  const unavailable = '无法定位这条引文，请核对原文。';
  const warn = message => toast(T(message),'warn');
  const button = (cls,text,onclick) => el('button',{type:'button',class:'btn b-out sm '+cls,text,onclick});

  function validSnapshot(value,key) {
    if (!value || value.key!==key || typeof value.sha256!=='string' || !/^[a-f0-9]{64}$/.test(value.sha256) ||
        typeof value.text!=='string' || !value.text.trim() || count(value.text)>8000 ||
        !Array.isArray(value.pages) || !value.pages.length || value.pages.length>200) return false;
    let previous=0, total=0;
    for (const part of value.pages) {
      if (!part) return false;
      const {page,rects}=part;
      if (!Number.isInteger(page) || page<=previous || page>100000 || !Array.isArray(rects) ||
          !rects.length || (total+=rects.length)>200 || !rects.every(r=>Array.isArray(r) && r.length===4 &&
            r.every(v=>Number.isFinite(v) && v>=0 && v<=1000000) && r[0]<r[2] && r[1]<r[3])) return false;
      previous=page;
    }
    return true;
  }

  // Offsets are code points, not UTF-16 units. Shift untouched ranges, detach
  // overlapping edits, and never rebind by finding a matching sentence elsewhere.
  function reconcile(field) {
    if (field.value===field.input.value) return;
    if (field.quotes.length) {
      const before=Array.from(field.value), after=Array.from(field.input.value);
      let head=0, tail=0;
      const limit=Math.min(before.length,after.length);
      while (head<limit && before[head]===after[head]) head++;
      while (tail<limit-head && before[before.length-tail-1]===after[after.length-tail-1]) tail++;
      field.quotes=field.quotes.filter(q=>{
        if (q.offset+count(passage(q))<=head) return true;
        if (q.offset<before.length-tail) return false;
        q.offset+=after.length-before.length;
        return true;
      });
    }
    field.value=field.input.value;
  }

  function create({key,valid,canWrite}) {
    const reader=window.RFPdfSelection, fields=new Map();
    let closed=false;
    const active=()=>!closed && valid() && reader.enabled();
    const source=()=>active()?reader.source():null;
    const matches=q=>{
      const pdf=source();
      return pdf?.key===key && q.key===key && pdf.sha256===q.sha256;
    };
    const writable=field=>active() && field.writable && canWrite(field.dim) &&
      !field.input.disabled && field.input.isConnected;

    function update(field,value) {
      field.details.open=true;
      field.input.value=field.value=value;
      field.input.dispatchEvent(new Event('input',{bubbles:true}));
      draw(field);
      field.input.focus();
    }

    function append(field) {
      if (!writable(field)) return;
      const selection=reader.capture();
      if (!validSnapshot(selection,key) || !matches(selection)) {
        warn('请先在当前 PDF 中选中文字或点击高亮。');
        return;
      }
      reconcile(field);
      const {sha256,pages}=selection;
      const text=selection.text.replace(/\r\n?/g,'\n');
      const stamp=snapshot({key,sha256,text,pages});
      if (field.quotes.some(q=>snapshot(q)===stamp)) {
        field.details.open=true;
        field.input.focus();
        return;
      }
      const before=field.value+(field.value?'\n':'');
      const q={key,sha256,text,pages,offset:count(before)};
      const next=before+passage(q);
      if (count(next)>100000 || field.quotes.length>=500) {
        warn('未添加引文，请缩短选文或笔记。');
        return;
      }
      field.quotes.push(q);
      update(field,next);
      field.input.setSelectionRange(next.length,next.length);
    }

    function remove(field,q) {
      if (!writable(field)) return;
      reconcile(field);
      if (!field.quotes.includes(q)) return;
      const chars=Array.from(field.value);
      const start=q.offset-(chars[q.offset-1]==='\n'?1:0), end=q.offset+count(passage(q));
      const before=chars.slice(0,start).join('');
      field.quotes=field.quotes.filter(item=>item!==q);
      for (const item of field.quotes) if (item.offset>=end) item.offset-=end-start;
      update(field,before+chars.slice(end).join(''));
      field.input.setSelectionRange(before.length,before.length);
    }

    async function locate(field,q,part) {
      if (!matches(q) || !field.quotes.includes(q)) return;
      let found=false;
      try { found=await reader.locate({...q,pages:[part]}); } catch {}
      if (!found && matches(q)) warn(unavailable);
    }

    function draw(field) {
      const {list}=field;
      list.replaceChildren();
      for (const q of field.quotes) {
        const row=el('div',{class:'row wf-pdf-quote'});
        row.append(el('bdi',{class:'hint',translate:'no',text:q.text,style:'overflow-wrap:anywhere'}));
        if (matches(q)) {
          for (const part of q.pages) {
            const jump=button('wf-pdf-locate','PDF '+part.page,()=>locate(field,q,part));
            jump.dataset.page=String(part.page);
            row.append(jump);
          }
        } else {
          const message=source()?.key===key?'全文已更换，请核对原出处。':unavailable;
          row.append(el('span',{class:'hint wf-pdf-unavailable',text:T(message)}));
        }
        if (writable(field)) row.append(button('wf-pdf-remove',T('移除这条引文'),()=>remove(field,q)));
        list.append(row);
      }
    }

    function sync() {
      if (closed) return;
      for (const field of fields.values()) {
        if (field.cite) {
          const label=T('引到本项');
          field.cite.textContent=label;
          field.cite.setAttribute('aria-label',label+' · '+field.name);
          field.cite.hidden=!writable(field) || source()?.key!==key;
          field.cite.disabled=field.cite.hidden;
        }
        draw(field);
      }
    }

    function attach({dim,card,details,input,writable:allowed,field,saved}) {
      const list=el('div',{class:'wf-pdf-quotes'});
      const value=input.value;
      const existing=Array.isArray(saved.pdf_quotes)?saved.pdf_quotes:[];
      const chars=existing.length?Array.from(value):[];
      const quotes=existing.filter(q=>{
        if (!validSnapshot(q,key) || !Number.isInteger(q.offset) || q.offset<0) return false;
        const text=passage(q);
        return chars.slice(q.offset,q.offset+count(text)).join('')===text;
      }).map(q=>({...q}));
      const entry={dim,input,details,list,value,quotes,saved:quotes.length>0,writable:allowed,
        name:[field.section,field.name].filter(Boolean).join(' · ')};
      fields.set(dim,entry);
      if (field.section) card.append(el('bdi',{class:'hint',text:field.section,translate:'no'}));
      if (allowed) {
        const cite=button('wf-pdf-cite',T('引到本项'),()=>append(entry));
        cite.addEventListener('mousedown',event=>event.preventDefault());
        entry.cite=cite;
        card.append(cite);
      }
      details.append(list);
      entry.onInput=()=>{
        const n=entry.quotes.length;
        reconcile(entry);
        if (entry.quotes.length!==n) draw(entry);
      };
      input.addEventListener('input',entry.onInput);
    }

    const events=['reviewflow:pdf-source-changed','reviewflow:language-changed'];
    for (const name of events) document.addEventListener(name,sync);
    return {
      attach,sync,valid:active,
      signature:()=>[...fields.values()].filter(f=>f.quotes.length).map(f=>[f.dim,f.quotes]),
      intent(dim,out) {
        const field=fields.get(dim);
        if (!field) return;
        reconcile(field);
        if (field.saved || field.quotes.length) out.pdf_quotes=field.quotes;
      },
      confirmed(sent,received) {
        for (const [dim,intent] of Object.entries(sent)) {
          if (!intent.pdf_quotes) continue;
          const result=received?.[dim], actual=result?.pdf_quotes||[];
          if (!result || result.text!==fields.get(dim).value || actual.length!==intent.pdf_quotes.length ||
              !intent.pdf_quotes.every((q,i)=>validSnapshot(actual[i],key) && actual[i].offset===q.offset &&
                snapshot(actual[i])===snapshot(q))) {
            warn('引文位置未确认，请重试保存。');
            return false;
          }
        }
        return true;
      },
      saved() { for (const f of fields.values()) f.saved=f.quotes.length>0; },
      dispose() {
        closed=true;
        for (const name of events) document.removeEventListener(name,sync);
        for (const field of fields.values()) {
          field.input.removeEventListener('input',field.onInput);
          field.cite?.remove();
          field.list.remove();
        }
        fields.clear();
      }
    };
  }
  window.RFPdfEvidence=Object.freeze({create});
})();
