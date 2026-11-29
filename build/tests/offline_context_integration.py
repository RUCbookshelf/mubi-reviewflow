"""Synthetic end-to-end mobile PWA recovery check; run directly with Python."""
import json
import os
import secrets
import socket
import tempfile
import threading
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from playwright.sync_api import sync_playwright


def run():
    with tempfile.TemporaryDirectory(prefix='rf-offline-context-') as data:
        os.environ.update(COBOOKSHELF_DATA_DIR=data, REVIEWFLOW_MODE='server')
        from build.launcher import build_app
        from fastapi.testclient import TestClient
        import uvicorn

        app = build_app()
        with TestClient(app, raise_server_exceptions=False) as client:
            reg = client.post('/api/auth/register', json={'username': 'offline_test', 'password': 'Aa1!' + secrets.token_urlsafe(24)})
            assert reg.status_code == 200, reg.text
            token = reg.json()['token']
            headers = {'Authorization': 'Bearer ' + token}
            tasks = []
            for name in ('offline first', 'offline second'):
                result = client.post('/api/tasks', json={'name': name}, headers=headers)
                assert result.status_code == 201, result.text
                tasks.append(result.json()['task_id'])
            ris = (b'TY  - JOUR\nTI  - Synthetic private title\nAB  - Synthetic private abstract\nAU  - Researcher, A\nPY  - 2024\nER  - \n\n'
                   b'TY  - JOUR\nTI  - Synthetic second title\nAB  - Synthetic second abstract\nAU  - Researcher, B\nPY  - 2023\nER  - \n')
            result = client.post(f'/api/tasks/{tasks[1]}/import', files={'file': ('one.ris', ris, 'text/plain')}, headers=headers)
            assert result.status_code == 200, result.text
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        worker = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(150):
                if server.started:
                    break
                time.sleep(.1)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                context = browser.new_context(viewport={'width': 390, 'height': 844})
                page = context.new_page()
                url = f'http://127.0.0.1:{port}/'
                page.goto(url, wait_until='domcontentloaded')
                page.evaluate("token => sessionStorage.setItem('rf_token',token)", token)
                page.reload(wait_until='domcontentloaded')
                page.wait_for_function("() => typeof S !== 'undefined' && S.user && S.tasks.length === 2", timeout=30000)
                page.evaluate("task => pickTask(task)", tasks[1])
                page.wait_for_function("task => S.task && S.task.task_id===task", arg=tasks[1])
                page.evaluate("() => go('screen')")
                page.wait_for_function("() => S.screenLoadedTask && S.articles.length === 2", timeout=30000)
                page.wait_for_function("() => document.querySelector('#wf-screen-source')?.options.length > 1", timeout=30000)
                source = page.locator('#wf-screen-source option').nth(1).get_attribute('value')
                page.evaluate("source => {const select=document.querySelector('#wf-screen-source'); select.value=source; select.dispatchEvent(new Event('change'));}", source)
                page.wait_for_function("source => WorkflowControls.selectedSource('screen')===source && S.screenLoadedTask && S.articles.length===2", arg=source, timeout=30000)
                page.evaluate("""() => { S.scrIdx=1; renderScreen();
                  const select=document.querySelector('section[data-p=screen] .rf-reading-filters select');
                  select.value='pending'; select.dispatchEvent(new Event('change')); }""")
                expected_key = page.evaluate('S.articles[S.scrIdx].zotero_key')
                page.wait_for_function("key => {const x=JSON.parse(sessionStorage.getItem('rf.offline-reading-context.v1') || '{}');return x.key===key && x.status==='pending'}", arg=expected_key, timeout=30000)
                if page.locator('#screenQueueToggle').get_attribute('aria-expanded') != 'true':
                    page.locator('#screenQueueToggle').click()
                page.locator('#rf-personal-catalog summary').click()
                panel = page.locator('#rf-personal-catalog')
                panel.locator('input[maxlength="80"]').fill('personal label')
                panel.locator('button').nth(0).click()
                panel.locator('button').nth(1).wait_for(state='visible')
                page.wait_for_function("() => !document.querySelector('#rf-personal-catalog button:nth-of-type(2)').disabled", timeout=30000)
                panel.locator('button').nth(1).click()
                page.wait_for_function("() => /已处理条目|Reports processed/.test(document.querySelector('#rf-personal-catalog [role=status]').textContent)", timeout=30000)
                labels = page.evaluate("""async () => {const s=RFReadingWorkspace.catalogSnapshot();
                  const filter={...s.filter,anchor_key:s.visible[0].key};
                  return api(taskApi()+'/personal-catalog/list',{method:'POST',body:{kind:'page',filter,report_ids:[]}}); }""")
                assert len(labels['labels']) == 2 and all('personal label' in labels for labels in labels['labels'].values())
                panel.locator('select').nth(0).select_option('all')
                panel.locator('input[maxlength="80"]').fill('all match label')
                panel.locator('button').nth(0).click()
                page.wait_for_function("() => !document.querySelector('#rf-personal-catalog button:nth-of-type(2)').disabled", timeout=30000)
                panel.locator('button').nth(1).click()
                page.wait_for_function("() => /已处理条目|Reports processed/.test(document.querySelector('#rf-personal-catalog [role=status]').textContent)", timeout=30000)
                panel.locator('select').nth(0).select_option('selected')
                panel.locator('select').nth(1).select_option('remove')
                panel.locator('input[maxlength="80"]').fill('all match label')
                panel.locator('input[type=checkbox]').first.check()
                panel.locator('button').nth(0).click()
                page.wait_for_function("() => !document.querySelector('#rf-personal-catalog button:nth-of-type(2)').disabled", timeout=30000)
                panel.locator('button').nth(1).click()
                page.wait_for_function("() => /已处理条目|Reports processed/.test(document.querySelector('#rf-personal-catalog [role=status]').textContent)", timeout=30000)
                labels = page.evaluate("""async () => {const s=RFReadingWorkspace.catalogSnapshot();
                  const filter={...s.filter,anchor_key:s.visible[0].key};
                  return api(taskApi()+'/personal-catalog/list',{method:'POST',body:{kind:'page',filter,report_ids:[]}}); }""")
                assert sorted('all match label' in values for values in labels['labels'].values()) == [False, True]
                page.wait_for_function("() => !!sessionStorage.getItem('rf.offline-reading-context.v1')", timeout=30000)
                saved = json.loads(page.evaluate("sessionStorage.getItem('rf.offline-reading-context.v1')"))
                assert saved['taskId'] == tasks[1] and saved['stage'] == 'screen' and saved['source'] == source and saved['key'] == expected_key, saved
                assert not ({'title', 'abstract', 'token', 'search'} & saved.keys())
                assert page.evaluate("() => navigator.serviceWorker.ready.then(() => true)")
                page.reload(wait_until='domcontentloaded')
                page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=30000)
                page.wait_for_function("() => S.user && S.task", timeout=30000)
                assert page.evaluate('S.task.task_id') == tasks[1]
                page.evaluate("() => go('screen')")
                page.wait_for_function("key => S.screenLoadedTask && S.articles[S.scrIdx]?.zotero_key === key", arg=expected_key, timeout=30000)
                assert page.evaluate("WorkflowControls.selectedSource('screen')") == source
                assert page.locator('section[data-p=screen] .rf-reading-filters select').input_value() == 'pending'
                context.set_offline(True)
                page.reload(wait_until='domcontentloaded', timeout=30000)
                page.locator('#rfOfflineReadingContext').wait_for(timeout=30000)
                page.locator('#rfOfflineReadingContext summary').click()
                assert tasks[1] in page.locator('#rfOfflineReadingContext').inner_text()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                cache_contents = page.evaluate("""async () => {
                  let result=[]; for(const name of await caches.keys()) { const c=await caches.open(name);
                    for(const r of await c.keys()) {const x=await c.match(r); result.push([r.url, await x.text()]);}}
                  return result;
                }""")
                assert all(all(phrase not in body for phrase in ('Synthetic private title', 'Synthetic private abstract', 'Synthetic second title', 'Synthetic second abstract')) for _, body in cache_contents)
                context.set_offline(False)
                page.reload(wait_until='domcontentloaded')
                page.wait_for_function('() => S.user && S.task', timeout=30000)
                assert page.evaluate('S.task.task_id') == tasks[1]
                page.evaluate("() => go('screen')")
                page.wait_for_function("key => S.screenLoadedTask && S.articles[S.scrIdx]?.zotero_key === key", arg=expected_key, timeout=30000)
                assert page.evaluate("WorkflowControls.selectedSource('screen')") == source
                assert page.locator('section[data-p=screen] .rf-reading-filters select').input_value() == 'pending'
                context.set_offline(True)
                request = pw.request.new_context(extra_http_headers=headers)
                for _ in range(30):
                    removed = request.delete(url + 'api/tasks/' + tasks[1])
                    if removed.status != 409:
                        break
                    time.sleep(.2)
                assert removed.status == 200, removed.text()
                request.dispose()
                context.set_offline(False)
                page.reload(wait_until='domcontentloaded')
                page.wait_for_function('() => S.user && S.task', timeout=30000)
                assert page.evaluate('S.task.task_id') == tasks[0]
                page.evaluate("() => logout('', {force:true})")
                page.wait_for_function("() => sessionStorage.getItem('rf.offline-reading-context.v1') === null")
                browser.close()
                print('offline round trip, 390px, task restoration, missing task, cache and logout: passed')
        finally:
            server.should_exit = True
            worker.join(timeout=20)
            sock.close()
            assert not worker.is_alive()


if __name__ == '__main__':
    run()
