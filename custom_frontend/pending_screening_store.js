/* Durable, transactional pending screening outbox. */
(() => {
  'use strict';
  const KEY = 'rf.pending-screening.v1', DB = 'reviewflow-pending-screening', STORE = 'state';
  const equal = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const valid = q => q && Array.isArray(q.scope) && q.scope.length === 3 && Array.isArray(q.items);
  let opened;
  function db() {
    if (!opened) opened = new Promise((resolve,reject) => {
      const request = indexedDB.open(DB,1);
      request.onupgradeneeded = () => request.result.createObjectStore(STORE);
      request.onsuccess = () => { request.result.onversionchange = () => request.result.close(); resolve(request.result); };
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error('Outbox database blocked'));
    }).catch(error => { opened = null; throw error; });
    return opened;
  }
  async function transaction(fn) {
    const database = await db();
    return new Promise((resolve,reject) => {
      const tx = database.transaction(STORE,'readwrite'), store = tx.objectStore(STORE);
      let result;
      tx.oncomplete = () => resolve(result);
      tx.onabort = tx.onerror = () => reject(tx.error || new Error('Outbox transaction failed'));
      const get = store.get('queue');
      get.onsuccess = () => {
        try { fn(store,get.result ?? null,value => { result = value; }); }
        catch (error) { result = undefined; try { tx.abort(); } catch (_) {} reject(error); }
      };
    });
  }
  async function migrate() {
    for (const storage of [localStorage,sessionStorage]) {
      const raw = storage.getItem(KEY);
      if (!raw) continue;
      const legacy = JSON.parse(raw);
      if (!valid(legacy)) throw new Error('Invalid legacy outbox');
      const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw))), x=>x.toString(16).padStart(2,'0')).join('');
      await transaction((store,current,done) => {
        const marker = store.get('migrated:' + digest);
        marker.onsuccess = () => {
          if (!marker.result) {
            if (current && (!valid(current) || !equal(current.scope,legacy.scope))) { store.transaction.abort(); return; }
            const merged = current ? {scope:current.scope,items:[...current.items]} : {scope:legacy.scope,items:[]};
            for (const item of legacy.items) {
              const prior = merged.items.find(entry => entry.requestId === item.requestId);
              if (prior && !equal(prior,item)) { store.transaction.abort(); return; }
              if (!prior) merged.items.push(item);
            }
            store.put(merged,'queue'); store.put(true,'migrated:' + digest);
          }
          done(true);
        };
      });
      if (storage.getItem(KEY) === raw) storage.removeItem(KEY);
    }
  }
  async function read() { await migrate(); return transaction((_store,current,done) => done(current)); }
  async function compareAndSwap(expected,next) {
    if (next !== null && !valid(next)) throw new Error('Invalid outbox');
    await migrate();
    return transaction((store,current,done) => {
      if (!equal(current,expected)) { done(false); return; }
      if (next === null) store.delete('queue'); else store.put(next,'queue');
      done(true);
    });
  }
  async function enqueue(scope,item) {
    await migrate();
    return transaction((store,current,done) => {
      if (current && (!valid(current) || !equal(current.scope,scope))) { done('scope'); return; }
      const queue = current || {scope,items:[]};
      if (queue.items.some(entry => entry.body?.zotero_key === item.body?.zotero_key)) { done('duplicate'); return; }
      queue.items.push(item); store.put(queue,'queue'); done('added');
    });
  }
  window.RFPendingScreening = {read,compareAndSwap,enqueue};
})();
