'use strict';
// 用户 2026-11-23 报告的 PRISMA 向导两处缺陷回归钉（真浏览器）。
//
// 缺陷 A：「校验并生成流程图」永远被拦，提示「纳入研究数 · 未填写」。
//   根因：prMissingItems() 把每个必填字段无条件 push 进清单，调用方「清单非空
//   即拦截」，于是已填项也被当作缺项。修复前：填齐全部必填项后点生成仍弹面板
//   且不发请求（S.prLast 保持 null）。
// 缺陷 B：中文界面下流程图左侧第三阶段标签显示「纳入 / 纳入」。
//   根因：语言引擎的 MutationObserver 会把新增文本节点按词典回译；流程图标签
//   已由 prLocDotLabel 本地化，却未标记原样，第三阶段英文行 Included 恰是词典
//   键 → 被回译成「纳入」。同一机制还会改写图中的用户文本（来源名/移除备注）。
//
// 前置（隔离实例，端口自选、避开 8613/8614）：
//   python build/tests/report_evidence_instance.py --port 18790 --data-dir D:/rf-irl-scratch/fix-prisma/bt/data
//   python build/tests/report_evidence_prep.py --url http://127.0.0.1:18790 \
//          --data-dir D:/rf-irl-scratch/fix-prisma/bt/data --session-out D:/rf-irl-scratch/fix-prisma/bt/session.json
// 运行：
//   REVIEWFLOW_PLAYWRIGHT=D:/rf-playwright/node_modules/playwright \
//   PLAYWRIGHT_BROWSERS_PATH=C:/Users/16073/AppData/Local/ms-playwright \
//   REVIEWFLOW_PRISMA_URL=http://127.0.0.1:18790 \
//   REVIEWFLOW_PRISMA_SESSION=D:/rf-irl-scratch/fix-prisma/bt/session.json \
//   node build/tests/test_irl_prisma_wizard_browser.cjs      （exit 0 = 全部通过）
//
// 两条断言各自独立：缺陷 A 走真实按钮，缺陷 B 为避免被 A 的前置拦截挡住而直接
// 调用同一后端 + 同一渲染函数（prRenderResult），因此在基线上两者都会红。
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const url = process.env.REVIEWFLOW_PRISMA_URL || 'http://127.0.0.1:18790';
const sessionPath = process.env.REVIEWFLOW_PRISMA_SESSION;
const session = JSON.parse(fs.readFileSync(sessionPath, 'utf8'));
const artifacts = process.env.REVIEWFLOW_PRISMA_ARTIFACTS || 'D:/rf-irl-scratch/fix-prisma/bt/artifacts';
fs.mkdirSync(artifacts, { recursive: true });

// 合法表单（与后端 R2–R5 同口径的勾稽数字）：100 − 20 = 80 初筛，80 − 60 = 20 检索，
// 20 − 2 = 18 评估，18 − 10 = 8 纳入报告。
const LEGAL_FORM = {
  review_mode: 'new', sources_scope: 'db_reg',
  identified_rows_db: [{ source_type: 'database', name: 'Included', n: 100 }],
  identified_rows_other: [], duplicates_removed: 20, automation_ineligible: 0,
  removed_other: 0, removed_other_note: '', records_screened: 80,
  records_excluded_screening: 60,
  screening_exclusion_reasons: [{ reason: '不相关', n: 60 }],
  reports_sought_db: 20, reports_not_retrieved_db: 2, reports_assessed_db: 18,
  exclusion_reasons_db: [{ reason: '设计缺陷', n: 10 }],
  studies_included: 6, reports_of_included_studies: 8,
};

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    await run(browser);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error('\nFAIL', error && error.message);
  process.exitCode = 1;
});

async function run(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));

  await page.addInitScript(token => sessionStorage.setItem('rf_token', token), session.token);
  await page.goto(url + '/#workspace/home');
  await page.waitForFunction(id => S.user && S.task && S.task.task_id === id, session.task, { timeout: 20000 });

  let checks = 0;
  // REVIEWFLOW_PRISMA_ONLY=<子串>：只跑名称匹配的用例（红侧逐条取证用；默认全跑）。
  const only = process.env.REVIEWFLOW_PRISMA_ONLY || '';
  const check = async (name, fn) => {
    if (only && !name.includes(only)) { console.log('SKIP', name); return; }
    try { await fn(); checks += 1; console.log('PASS', name); }
    catch (error) {
      await page.screenshot({ path: artifacts + '/fail-' + name.replace(/[^\w\u4e00-\u9fa5]+/g, '_').slice(0, 40) + '.png', fullPage: true });
      throw error;
    }
  };

  const openPrisma = async () => {
    await page.evaluate(() => go('prisma'));
    await page.waitForFunction(() => {
      const section = document.querySelector('.page[data-p="prisma"]');
      return section && !section.hidden && !section.inert;
    }, null, { timeout: 15000 });
  };

  // 用真实控件填齐必填项（走 input 事件，让 prAutoCalc 照常推导链上字段）。
  const fillRequired = async () => {
    await page.evaluate(() => {
      document.querySelectorAll('.toast').forEach(node => node.remove());
      const host = document.getElementById('prRowsDb');
      host.replaceChildren();
      host.append(prIdentifiedRow('db', ['database', 'register']));
      const row = host.lastElementChild;
      row.querySelectorAll('input')[0].value = 'Included';
      row.querySelectorAll('input')[1].value = '100';
      const reasons = document.getElementById('prReasonsScreen');
      reasons.replaceChildren();
      reasons.append(prReasonRow());
      reasons.lastElementChild.querySelectorAll('input')[0].value = '不相关';
      reasons.lastElementChild.querySelectorAll('input')[1].value = '60';
      const excluded = document.getElementById('prReasonsFull');
      excluded.replaceChildren();
      excluded.append(prReasonRow());
      excluded.lastElementChild.querySelectorAll('input')[0].value = '设计缺陷';
      excluded.lastElementChild.querySelectorAll('input')[1].value = '10';
      const set = (id, value) => {
        const input = document.getElementById(id);
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
      };
      set('prDedup', '20');
      set('prExcScreen', '60');
      set('prNotRetrieved', '2');
      set('prIncluded', '6');
      prAutoCalc();
    });
  };

  // ---- 缺陷 A：填齐后点「校验并生成流程图」必须真正走到生成 ----
  await check('A 填齐必填项后点生成必须放行（不得把已填字段列为缺项）', async () => {
    await openPrisma();
    await fillRequired();
    // 前置自检：核心函数对已填齐的表单必须返回空清单
    const missing = await page.evaluate(() => prMissingItems());
    assert.deepEqual(missing, [], '已填齐的表单仍返回缺项：' + JSON.stringify(missing));
    await page.click('#prGenerate');
    // 修复前：面板弹出且 prLast 为 null（请求从未发出）
    await page.waitForFunction(() => {
      const panel = document.getElementById('prMissing');
      const generated = S.prLast && S.prLast.ok;
      const shown = document.getElementById('prView') && !document.getElementById('prView').hidden;
      return generated || shown || (panel && !panel.hidden);
    }, null, { timeout: 15000 });
    const state = await page.evaluate(() => ({
      missingVisible: !document.getElementById('prMissing').hidden,
      missingText: document.getElementById('prMissing').textContent,
      generated: !!(S.prLast && S.prLast.ok),
      viewVisible: !document.getElementById('prView').hidden,
      okChip: (document.querySelector('#prIssues') || {}).textContent || '',
    }));
    assert.equal(state.missingVisible, false,
      '已填齐仍列出缺项：' + state.missingText);
    assert.ok(state.generated, '未真正走到生成（S.prLast 缺失或 ok=false）');
    assert.ok(state.viewVisible, '生成成功后流程图容器必须可见');
  });

  // 反向对照：清空「纳入研究数」再点生成 → 面板必须列出它
  await check('A 反向对照：清空纳入研究数后点生成必须列出该字段', async () => {
    await openPrisma();
    // 复位上一用例留下的结果，避免把「上一次成功」误判成本次放行
    await page.evaluate(() => { S.prLast = null; prRenderResult(); });
    await fillRequired();
    await page.evaluate(() => {
      const input = document.getElementById('prIncluded');
      input.value = '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await page.click('#prGenerate');
    await page.waitForFunction(() => {
      const panel = document.getElementById('prMissing');
      return panel && !panel.hidden && panel.querySelectorAll('li').length > 0;
    }, null, { timeout: 8000 });
    const listed = await page.evaluate(() => [...document.querySelectorAll('#prMissing li')].map(node => node.textContent));
    assert.ok(listed.some(text => text.includes('纳入研究数')),
      '清空纳入研究数后未列出该字段：' + JSON.stringify(listed));
    assert.equal(await page.evaluate(() => !!(S.prLast && S.prLast.ok)), false,
      '存在缺项时不得进入生成');
  });

  // ---- 缺陷 B：中文界面生成后，阶段标签逐字正确；来源名 Included 不被改写 ----
  await check('B 中文界面流程图阶段标签逐字为 识别/Identification/筛选/Screening/纳入/Included', async () => {
    await openPrisma();
    // 缺陷 A 在基线上会拦住生成按钮，这里直接走后端 + 渲染函数，专测标签改写机制。
    const outcome = await page.evaluate(async form => {
      const d = await api('/api/prisma/generate', { method: 'POST', body: { form } });
      S.prLast = d;
      prRenderResult();
      // 等一个宏任务，让自动翻译 MutationObserver 跑完（缺陷只在观察器跑完后出现）
      await new Promise(resolve => setTimeout(resolve, 700));
      const view = document.getElementById('prView');
      return {
        ok: d.ok,
        lang: window.RFLang ? RFLang.get() : null,
        tspans: [...view.querySelectorAll('tspan')].map(node => node.textContent),
      };
    }, LEGAL_FORM);
    assert.ok(outcome.ok, '后端应返回 ok=true（表单本身合法）');
    assert.equal(outcome.lang, 'zh-CN', '本用例要求中文界面');
    const spans = outcome.tspans;
    // 三个阶段标签的六个 tspan（识别/Identification、筛选/Screening、纳入/Included）
    for (const expected of ['识别', 'Identification', '筛选', 'Screening', '纳入', 'Included']) {
      assert.ok(spans.includes(expected),
        '阶段标签缺少或已被改写：期望 ' + expected + '，实际 ' + JSON.stringify(spans.slice(0, 8)));
    }
    // 用户文本：识别来源名 "Included" 不得被回译成「纳入」
    const sourceLine = spans.find(text => text.includes('n = 100') && text.includes('数据库'));
    assert.ok(sourceLine, '未找到识别来源行：' + JSON.stringify(spans));
    assert.ok(sourceLine.includes('Included'), '来源名 Included 被改写：' + sourceLine);
    assert.ok(!sourceLine.includes('· 纳入'), '来源名被回译成「纳入」：' + sourceLine);
  });

  assert.deepEqual(errors, [], '页面运行期出现未捕获异常：' + JSON.stringify(errors));
  console.log('\nALL PASS (' + checks + ' checks)');
}
