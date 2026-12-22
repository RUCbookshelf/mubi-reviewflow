// One dedicated worker per authorized document. No credentials, URLs or storage.
import {open} from './vendor/pdfcraft/pdfcraft.js';

const protocol = 3;
let doc;
self.onmessage = async ({data}) => {
  const {kind,id,page} = data || {};
  if (!Number.isSafeInteger(id) || id < 1) return;
  try {
    if (data.protocol !== protocol) throw new Error();
    if (kind === 'open' && !doc && data.bytes instanceof Uint8Array && page === undefined) {
      doc = await open(data.bytes);
      self.postMessage({protocol,id,kind,page,result:{numPages:doc.numPages}});
      return;
    }
    const {scale} = data;
    if (!doc || !Number.isInteger(page) || page < 1 || page > doc.numPages) throw new Error();
    if (kind === 'text' && scale === undefined) {
      const words = doc.getPage(page).text();
      if (words.length > 50000) throw new Error();
      self.postMessage({protocol,id,kind,page,result:{words}});
      return;
    }
    if (kind !== 'render' || !Number.isFinite(scale) || scale <= 0 || scale > 12) throw new Error();
    const p = doc.getPage(page);
    const w = Math.ceil(p.width * scale), h = Math.ceil(p.height * scale);
    if (!(w > 0 && h > 0 && w <= 8192 && h <= 8192 && w*h <= 16777216)) throw new Error();
    const {width,height,rgba} = p.render(scale);
    const words = p.text();
    if (words.length > 50000) throw new Error();
    // Send only owned memory, never the underlying WebAssembly memory.
    const pixels = rgba.byteOffset || rgba.byteLength !== rgba.buffer.byteLength ? rgba.slice() : rgba;
    self.postMessage({protocol,id,kind,page,result:{width,height,rgba:pixels,words}},[pixels.buffer]);
  } catch {
    self.postMessage({protocol,id,kind,page,error:true});
  }
};
