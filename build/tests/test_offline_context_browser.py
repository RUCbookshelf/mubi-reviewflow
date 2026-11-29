"""Browser check of the session-bound, read-only offline location panel."""
import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

SCRIPT = (Path(__file__).resolve().parents[2] / 'custom_frontend' / 'offline_banner.js').read_bytes()


def test_offline_context_is_bound_to_the_current_tab_and_token():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/banner.js':
                data, status, mime = SCRIPT, 200, 'text/javascript; charset=utf-8'
            elif self.path == '/api/health':
                data, status, mime = b'unavailable', 503, 'text/plain'
            else:
                data, status, mime = b'<html><body><div id="authScreen" style="display:flex"></div></body></html>', 200, 'text/html'
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('REVIEWFLOW_CHROMIUM_EXECUTABLE'))
            context = browser.new_context(viewport={'width': 390, 'height': 844})
            page = context.new_page()
            url = f'http://127.0.0.1:{server.server_port}/'
            page.goto(url)
            saved = {'taskId': 'task-2', 'stage': 'screen', 'source': 'src-1',
                     'status': 'pending', 'key': 'article-3', 'time': 1,
                     'tokenHash': hashlib.sha256(b'token-a').hexdigest()}
            page.evaluate("value => sessionStorage.setItem('rf.offline-reading-context.v1', JSON.stringify(value))", saved)
            page.evaluate("""() => {
                window.restoreToken = () => 'token-a';
                window.RFLang = {register() {}, t: value => value};
                Object.defineProperty(navigator, 'serviceWorker', {value: new EventTarget(), configurable: true});
            }""")
            page.add_script_tag(url=url + 'banner.js')
            page.evaluate("navigator.serviceWorker.dispatchEvent(new MessageEvent('message', {data:{type:'rf-offline-snapshot'}}))")
            panel = page.locator('#rfOfflineReadingContext')
            panel.wait_for()
            panel.locator('summary').click()
            assert 'task-2' in panel.inner_text() and 'article-3' in panel.inner_text()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert panel.locator('input, textarea, button').count() == 0
            second = context.new_page()
            second.goto(url)
            assert second.evaluate("sessionStorage.getItem('rf.offline-reading-context.v1')") is None
            with page.expect_popup() as popup_info:
                page.evaluate("url => window.open(url, '_blank')", url)
            popup = popup_info.value
            popup.wait_for_load_state()
            assert popup.evaluate("sessionStorage.getItem('rf.offline-reading-context.v1')") is not None
            popup.evaluate("""() => {
                window.restoreToken = () => 'token-a';
                window.RFLang = {register() {}, t: value => value};
                Object.defineProperty(navigator, 'serviceWorker', {value: new EventTarget(), configurable: true});
            }""")
            popup.add_script_tag(url=url + 'banner.js')
            popup.evaluate("navigator.serviceWorker.dispatchEvent(new MessageEvent('message', {data:{type:'rf-offline-snapshot'}}))")
            popup.wait_for_timeout(200)
            assert popup.locator('#rfOfflineReadingContext').count() == 0
            page.evaluate("""() => {
                navigator.serviceWorker.dispatchEvent(new MessageEvent('message', {data:{type:'rf-offline-snapshot-state', offlineSnapshot:false}}));
                window.restoreToken = () => 'token-b';
                navigator.serviceWorker.dispatchEvent(new MessageEvent('message', {data:{type:'rf-offline-snapshot'}}));
            }""")
            page.wait_for_timeout(200)
            assert page.locator('#rfOfflineReadingContext').count() == 0
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
