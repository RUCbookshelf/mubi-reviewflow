"""Real service-worker offline reload, package reading, and local draft isolation."""
import os
import threading
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2] / 'custom_frontend'
HTML = '''<!doctype html><html><body><div id="authScreen" style="display:flex"></div>
<script>
let AUTH_TOKEN='token-a'; const S={user:{user_id:'user-a'},task:{task_id:'task-a'},page:'screen',screenLoadedTask:'task-a',articles:[{zotero_key:'a',title:'Synthetic title',abstract:'Synthetic abstract'}]};
function restoreToken(){return sessionStorage.getItem('token')}
function taskApi(){return '/api/tasks/task-a'} function T(s,...a){return s.replace('{0}',a[0])} function toast(){} const WorkflowControls={selectedSource:()=>''}; function api(path){if(path==='/api/tasks/task-a/workflow-settings')return Promise.resolve({version:3});if(path==='/api/tasks/task-a/work-items/screen/a')return Promise.resolve({policy_version:3,article:{zotero_key:'a',title:'Synthetic title',abstract:'Synthetic abstract'}});throw Error(path)}
sessionStorage.setItem('token',sessionStorage.getItem('token')||'token-a');
navigator.serviceWorker.register('/sw.js');
</script><script src="/pending_screening_store.js?v=1"></script><script src="/offline_reading.js?v=1"></script><script src="/offline_banner.js?v=1"></script></body></html>'''

def test_offline_reading_snapshot_and_draft():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            name=self.path.split('?')[0].lstrip('/')
            if name in ('sw.js','offline_reading.js','offline_banner.js','pending_screening_store.js'):
                content=(ROOT/name).read_bytes(); mime='text/javascript; charset=utf-8'
            else: content=HTML.encode(); mime='text/html; charset=utf-8'
            self.send_response(200); self.send_header('Content-Type',mime);self.end_headers();self.wfile.write(content)
        def log_message(self,*args): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    with ExitStack() as origin:
        origin.callback(thread.join)
        origin.callback(server.server_close)
        origin.callback(server.shutdown)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get('REVIEWFLOW_CHROMIUM_EXECUTABLE'))
            ctx=browser.new_context(viewport={'width':390,'height':844})
            page=ctx.new_page(); page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.evaluate('navigator.serviceWorker.ready');page.reload();page.wait_for_function('navigator.serviceWorker.controller')
            # A legacy queue is migrated once; stale snapshots cannot overwrite a newer write.
            result=page.evaluate("""async () => {
              const scope=['user-a','task-a','screen'];
              const legacy={scope,items:[{requestId:'old',body:{zotero_key:'old'}}]};
              localStorage.setItem('rf.pending-screening.v1',JSON.stringify(legacy));
              const before=await RFPendingScreening.read();
              const frame=document.createElement('iframe'); document.body.append(frame);
              const script=frame.contentDocument.createElement('script');
              script.src='/pending_screening_store.js?v=1'; frame.contentDocument.head.append(script);
              await new Promise((resolve,reject)=>{script.onload=resolve;script.onerror=reject});
              const other=frame.contentWindow.RFPendingScreening;
              const results=await Promise.all([
                RFPendingScreening.enqueue(scope,{requestId:'one',body:{zotero_key:'one'}}),
                other.enqueue(scope,{requestId:'two',body:{zotero_key:'two'}})
              ]);
              const cas=await RFPendingScreening.compareAndSwap(before,null);
              const after=await other.read();
              const legacyRemoved=localStorage.getItem('rf.pending-screening.v1')===null;
              await other.compareAndSwap(after,null); frame.remove();
              return {results,cas,keys:after.items.map(x=>x.body.zotero_key).sort(),legacyRemoved};
            }""")
            assert result == {'results':['added','added'],'cas':False,'keys':['old','one','two'],'legacyRemoved':True}
            assert page.evaluate("RFOfflineReading.save('screen')")
            # The worker writes the shell and scripts asynchronously after fetching them.
            page.wait_for_function("""async () => {
              const urls = [location.href, ...Array.from(document.scripts, s => s.src).filter(Boolean)];
              return (await Promise.all(urls.map(url => caches.match(url)))).every(r => r && r.ok);
            }""")
            # Chromium's worker can still reach localhost when only the page is offline.
            # Shut down the origin so a network response cannot stand in for a snapshot.
            origin.close()
            ctx.set_offline(True)
            response = page.reload(wait_until='domcontentloaded')
            assert response is not None and response.status == 200
            assert response.from_service_worker
            assert page.evaluate('navigator.onLine') is False
            panel=page.locator('#rfOfflineReadingPackage');panel.wait_for()
            panel.locator('summary').first.click();panel.locator('summary').nth(1).click()
            assert 'Synthetic abstract' in panel.inner_text()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            panel.get_by_role('button',name='保存判定草稿').click()
            assert page.evaluate("localStorage.getItem('rf.pending-screening.v1')") is None
            panel.locator('select').select_option('include')
            panel.get_by_role('button',name='保存判定草稿').click()
            page.wait_for_function("async () => (await RFPendingScreening.read())?.items.length===1")
            draft=page.evaluate("RFPendingScreening.read()")
            assert draft['scope']==['user-a','task-a','screen']
            assert draft['items'][0]['body']['expected_policy_version']==3
            panel.locator('select').select_option('include')
            panel.get_by_role('button',name='保存判定草稿').click()
            assert len(page.evaluate("RFPendingScreening.read().then(q => q.items)"))==1
            page.evaluate("document.getElementById('rfOfflineReadingPackage').remove(); sessionStorage.setItem('token','token-b')")
            page.evaluate("RFOfflineReading.mount(document.body)")
            assert page.locator('#rfOfflineReadingPackage').count()==0
            page.evaluate("sessionStorage.setItem('token','token-a'); RFOfflineReading.clear()")
            assert page.locator('#rfOfflineReadingPackage').count()==0
            assert page.evaluate("sessionStorage.getItem('rf.offline-reading-package.v1')") is None
            browser.close()



