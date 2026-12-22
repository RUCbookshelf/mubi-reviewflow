'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

async function main() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => route.fulfill({contentType:'text/html',
      body:'<div class="page" data-p="screen"><div class="scr-status"></div></div><main></main>'}));
    await page.goto('http://localhost/annotations');
    await page.evaluate(() => {
      window.S = {user:{user_id:1, username:'reader'}, task:{task_id:'trial'}};
      window.T = key => key;
      window.taskApi = () => '/task';
      window.api = async () => ({available:true, sets:[]});
      window.el = (tag, attrs, ...children) => {
        const node = document.createElement(tag);
        for (const [key, value] of Object.entries(attrs)) {
          if (key === 'text') node.textContent = value;
          else node.setAttribute(key, value);
        }
        node.append(...children);
        return node;
      };
    });
    for (const file of ['keyword_highlight.js', 'abstract_annotations.js']) {
      await page.addScriptTag({path:path.join(__dirname, '../../custom_frontend', file)});
    }
    const result = await page.evaluate(async () => {
      const article = {zotero_key:'A', title:'Example', abstract:'A long abstract'};
      const main = document.querySelector('main');
      async function show(compact) {
        S.page = compact ? 'arbitration' : 'screen';
        const title = el('div', {text:article.title});
        const abstract = el('p', {text:article.abstract});
        const card = el('article', {}, title, abstract);
        // The conflict reader builds its card before appending it to the document.
        if (!compact) main.replaceChildren(card);
        RFKeywordHighlight.show(article, {title, abstract, compact});
        RFAbstractAnnotations.show(article, abstract);
        if (compact) main.replaceChildren(card);
        await new Promise(requestAnimationFrame);
        return abstract;
      }
      async function highlight(box) {
        const text = box.lastElementChild.firstChild;
        const range = document.createRange();
        range.setStart(text, 2);
        range.setEnd(text, 6);
        getSelection().removeAllRanges();
        getSelection().addRange(range);
        box.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
        await new Promise(resolve => setTimeout(resolve, 0));
        document.querySelector('.rf-abstract-popup button:nth-child(2)')?.click();
        return box.querySelector('.rf-abstract-highlight')?.textContent || null;
      }
      const screen = await highlight(await show(false));
      const restored = (await show(true)).querySelector('.rf-abstract-highlight')?.textContent || null;
      S.user = {user_id:2, username:'peer'};
      const compact = await show(true);
      const shared = compact.querySelectorAll('[data-rf-abstract-mark]').length;
      const selected = await highlight(compact);
      const back = (await show(false)).querySelector('.rf-abstract-highlight')?.textContent || null;
      S.page = 'home';
      document.dispatchEvent(new Event('reviewflow:task-context-changed'));
      return {screen, restored, shared, selected, back};
    });
    assert.deepEqual(errors, []);
    assert.deepEqual(result, {screen:'long', restored:'long', shared:0, selected:'long', back:'long'});
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
