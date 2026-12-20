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
//   键 → 被回译成「纳入」。同一机制下 prLocTpl 还会改写图中的用户文本（来源名、
//   其他原因备注）与**非预设的排除理由**（用户填 Included/Other 会被译成
//   纳入/其他）。修复后：来源名/备注无条件原样；排除理由按词表分流（预设理由
//   照旧翻译，自由文本原样）。
//
// 覆盖：新综述 / 更新综述 / DTA 三种模式的必填三态（已填放行并真正生成 /
// 未填列出对应字段 / 格式非法提示格式不正确），加上中文与英文界面下的
// 阶段标签、来源名、其他原因备注、预设理由与自定义理由。
// 注意：DTA 的 prMetaN 是**选填**，不在必填清单里（本套件用空值验证）。
//
// 前置（隔离实例，端口自选、避开 8613/8614）：
//   python build/tests/report_evidence_instance.py --port 18790 --data-dir D:/reviewflow-test-workspace/fix-prisma/bt/data
//   python build/tests/report_evidence_prep.py --url http://127.0.0.1:18790 \
//          --data-dir D:/reviewflow-test-workspace/fix-prisma/bt/data --session-out D:/reviewflow-test-workspace/fix-prisma/bt/session.json
// 运行：
//   REVIEWFLOW_PLAYWRIGHT=D:/rf-playwright/node_modules/playwright \
//   PLAYWRIGHT_BROWSERS_PATH=C:/Users/example/AppData/Local/ms-playwright \
//   REVIEWFLOW_PRISMA_URL=http://127.0.0.1:18790 \
//   REVIEWFLOW_PRISMA_SESSION=D:/reviewflow-test-workspace/fix-prisma/bt/session.json \
//   node build/tests/test_irl_prisma_wizard_browser.cjs      （exit 0 = 全部通过）
//
// 缺陷 A 的浏览器用例走真实按钮；缺陷 B 为避免被 A 的前置拦截挡住而直接调用同一
// 后端 + 同一渲染函数（prRenderResult），因此在基线上都会红。
//
// 每个检查都自备状态（自己开页、自己填表、自己生成），不依赖前一条用例留下的
// S.prLast / 页面状态——因此 REVIEWFLOW_PRISMA_ONLY=<子串> 单独跑任一检查都必须通过。
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');
const url = process.env.REVIEWFLOW_PRISMA_URL || 'http://127.0.0.1:18790';
const sessionPath = process.env.REVIEWFLOW_PRISMA_SESSION;
const session = JSON.parse(fs.readFileSync(sessionPath, 'utf8'));
const artifacts = process.env.REVIEWFLOW_PRISMA_ARTIFACTS || 'D:/reviewflow-test-workspace/fix-prisma/bt/artifacts';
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
  await page.waitForFunction(() => window.PrismaTaskUI && document.getElementById('prPreviousStudies'), null, { timeout: 20000 });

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

  /* 切模式并清空上一用例残留（S.prLast 也要清，避免把「上一次成功」误判成本次放行）。 */
  const setMode = async mode => {
    await page.evaluate(next => {
      document.querySelectorAll('.toast').forEach(node => node.remove());
      S.prLast = null;
      prRenderResult();
      const panel = document.getElementById('prMissing');
      panel.hidden = true;
      panel.replaceChildren();
      document.getElementById('prIssues').textContent = '';
      const view = document.getElementById('prView');
      view.hidden = true;
      view.textContent = '';
      const select = document.getElementById('prMode');
      select.value = next;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    }, mode);
  };

  /* 用真实控件填齐基础链（识别来源 + 排除理由 + 人数）。只填与模式无关的上游部分。 */
  const fillBase = async ({ removedOther = 0, note = '', screenReasons, fullReasons }) => {
    await page.evaluate(config => {
      const host = document.getElementById('prRowsDb');
      host.replaceChildren();
      host.append(prIdentifiedRow('db', ['database', 'register']));
      const row = host.lastElementChild;
      row.querySelectorAll('input')[0].value = 'Included';
      row.querySelectorAll('input')[1].value = '100';
      const fillRows = (hostId, rows) => {
        const box = document.getElementById(hostId);
        box.replaceChildren();
        for (const [reason, n, fromMetrics] of rows) {
          box.append(prReasonRow(fromMetrics ? reason : undefined));
          const inputs = box.lastElementChild.querySelectorAll('input');
          inputs[0].value = reason;
          inputs[1].value = String(n);
        }
      };
      fillRows('prReasonsScreen', config.screenReasons);
      fillRows('prReasonsFull', config.fullReasons);
      const set = (id, value) => {
        const input = document.getElementById(id);
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
      };
      set('prDedup', '20');
      if (config.removedOther) {
        set('prRemovedOther', String(config.removedOther));
        const noteInput = document.getElementById('prRemovedNote');
        noteInput.value = config.note;
        noteInput.dispatchEvent(new Event('input', { bubbles: true }));
      }
      prAutoCalc();
    }, { removedOther, note, screenReasons, fullReasons });
  };

  /* 各模式的必填字段（与 PR_REQUIRED 同口径；DTA 的 prMetaN 是选填）。 */
  const fillRequired = async mode => {
    await page.evaluate(current => {
      const set = (id, value) => {
        const input = document.getElementById(id);
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
      };
      if (current === 'updated') {
        set('prPreviousStudies', '0');
        set('prPreviousReports', '0');
        set('prNewStudies', '6');
      } else {
        set('prIncluded', '6');
      }
      prAutoCalc();
    }, mode);
  };

  const readPanel = async () => page.evaluate(() => ({
    visible: !document.getElementById('prMissing').hidden,
    items: [...document.querySelectorAll('#prMissing li')].map(node => node.textContent),
    generated: !!(S.prLast && S.prLast.ok),
    missing: prMissingItems().map(item => item.id),
    viewVisible: !document.getElementById('prView').hidden,
  }));

  /* 点「校验并生成流程图」并等它落定（成功或面板弹出）。 */
  const clickGenerateAndSettle = async () => {
    await page.click('#prGenerate');
    await page.waitForFunction(() => {
      const panel = document.getElementById('prMissing');
      const generated = S.prLast && S.prLast.ok;
      const shown = !document.getElementById('prView').hidden;
      return generated || shown || (panel && !panel.hidden);
    }, null, { timeout: 15000 });
    return readPanel();
  };

  const baseReasons = () => ({
    // Explicit task metrics use preset translation, manually added rows keep their wording.
    screenReasons: [['研究设计不符', 40, true], ['Included', 20, true]],
    fullReasons: [['Other', 10]],
  });

  // ---- 缺陷 A：新综述，填齐后点「校验并生成流程图」必须真正走到生成 ----
  await check('A 新综述：填齐必填项后点生成必须放行（不得把已填字段列为缺项）', async () => {
    await openPrisma();
    await setMode('new');
    await fillBase(baseReasons());
    await fillRequired('new');
    // 前置自检：核心函数对已填齐的表单必须返回空清单
    const missing = await page.evaluate(() => prMissingItems());
    assert.deepEqual(missing, [], '已填齐的表单仍返回缺项：' + JSON.stringify(missing));
    const state = await clickGenerateAndSettle();
    assert.equal(state.visible, false, '已填齐仍列出缺项：' + JSON.stringify(state.items));
    assert.ok(state.generated, '未真正走到生成（S.prLast 缺失或 ok=false）');
    assert.ok(state.viewVisible, '生成成功后流程图容器必须可见');
  });

  // 新综述反向对照：清空「纳入研究数」再点生成 → 面板必须列出它
  await check('A 新综述反向对照：清空纳入研究数后点生成必须列出该字段', async () => {
    await openPrisma();
    await setMode('new');
    await fillBase(baseReasons());
    await fillRequired('new');
    await page.evaluate(() => {
      const input = document.getElementById('prIncluded');
      input.value = '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    const state = await clickGenerateAndSettle();
    assert.ok(state.items.some(text => text.includes('纳入研究数')),
      '清空纳入研究数后未列出该字段：' + JSON.stringify(state.items));
    assert.equal(state.generated, false, '存在缺项时不得进入生成');
  });

  // ---- 更新综述三态（必填 = 上一版研究数 / 上一版报告数 / 新纳入研究数） ----
  await check('A 更新综述：必填已填应放行并真正生成', async () => {
    await openPrisma();
    await setMode('updated');
    await fillBase(baseReasons());
    await fillRequired('updated');
    const missing = await page.evaluate(() => prMissingItems());
    assert.deepEqual(missing, [], '更新综述必填已填仍返回缺项：' + JSON.stringify(missing));
    const state = await clickGenerateAndSettle();
    assert.equal(state.visible, false, '更新综述必填已填仍列出缺项：' + JSON.stringify(state.items));
    assert.ok(state.generated, '更新综述未真正走到生成（S.prLast 缺失或 ok=false）');
    assert.ok(state.viewVisible, '更新综述生成成功后流程图容器必须可见');
  });

  await check('A 更新综述：未填必填项应列出对应字段且不放行', async () => {
    await openPrisma();
    await setMode('updated');
    await fillBase(baseReasons());
    await fillRequired('updated');
    const panel = await page.evaluate(() => {
      const input = document.getElementById('prNewStudies');
      input.value = '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      return prMissingItems().map(item => ({ id: item.id, label: item.label, empty: item.empty }));
    });
    assert.deepEqual(panel.map(item => item.id), ['prNewStudies'],
      '清空新纳入研究数后应且只应列出它：' + JSON.stringify(panel));
    const state = await clickGenerateAndSettle();
    assert.ok(state.items.some(text => text.includes('新纳入研究数') || text.includes('Newly included')),
      '缺项面板未列出新纳入研究数：' + JSON.stringify(state.items));
    assert.equal(state.generated, false, '存在缺项时不得进入生成');
  });

  await check('A 更新综述：格式非法应提示格式不正确', async () => {
    await openPrisma();
    await setMode('updated');
    await fillBase(baseReasons());
    await fillRequired('updated');
    const panel = await page.evaluate(() => {
      const input = document.getElementById('prPreviousStudies');
      input.value = '-1';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      return prMissingItems().map(item => ({ id: item.id, invalid: item.invalid }));
    });
    assert.deepEqual(panel.map(item => item.id), ['prPreviousStudies'],
      '负数上一版研究数应且只应列为非法：' + JSON.stringify(panel));
    assert.ok(panel[0].invalid, '负数未标记为格式非法');
    const state = await clickGenerateAndSettle();
    assert.ok(state.items.some(text => text.includes('格式不正确')),
      '缺项面板未提示格式不正确：' + JSON.stringify(state.items));
    assert.equal(state.generated, false, '格式非法时不得进入生成');
  });

  // ---- DTA 三态（必填 = 纳入研究数；prMetaN 选填） ----
  await check('A DTA：必填已填且 Meta 分析数留空应放行（prMetaN 是选填）', async () => {
    await openPrisma();
    await setMode('dta');
    await fillBase(baseReasons());
    await fillRequired('dta');
    // 明确证明选填：prMetaN 为空也不得进入缺项清单
    const missing = await page.evaluate(() => {
      const meta = document.getElementById('prMetaN');
      meta.value = '';
      meta.dispatchEvent(new Event('input', { bubbles: true }));
      return prMissingItems().map(item => item.id);
    });
    assert.deepEqual(missing, [], 'DTA 在 prMetaN 为空时仍列出缺项：' + JSON.stringify(missing));
    const state = await clickGenerateAndSettle();
    assert.equal(state.visible, false, 'DTA 必填已填仍列出缺项：' + JSON.stringify(state.items));
    assert.ok(state.generated, 'DTA 未真正走到生成（S.prLast 缺失或 ok=false）');
  });

  await check('A DTA：未填必填项应列出对应字段且不放行', async () => {
    await openPrisma();
    await setMode('dta');
    await fillBase(baseReasons());
    await fillRequired('dta');
    const panel = await page.evaluate(() => {
      const input = document.getElementById('prIncluded');
      input.value = '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      return prMissingItems().map(item => item.id);
    });
    assert.deepEqual(panel, ['prIncluded'], '清空纳入研究数后应且只应列出它：' + JSON.stringify(panel));
    const state = await clickGenerateAndSettle();
    assert.ok(state.items.some(text => text.includes('纳入研究数')),
      'DTA 缺项面板未列出纳入研究数：' + JSON.stringify(state.items));
    assert.equal(state.generated, false, '存在缺项时不得进入生成');
  });

  await check('A DTA：格式非法应提示格式不正确', async () => {
    await openPrisma();
    await setMode('dta');
    await fillBase(baseReasons());
    await fillRequired('dta');
    const panel = await page.evaluate(() => {
      const input = document.getElementById('prIncluded');
      input.value = '-3';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      return prMissingItems().map(item => ({ id: item.id, invalid: item.invalid }));
    });
    assert.deepEqual(panel.map(item => item.id), ['prIncluded'],
      '负数纳入研究数应且只应列为非法：' + JSON.stringify(panel));
    assert.ok(panel[0].invalid, '负数未标记为格式非法');
    const state = await clickGenerateAndSettle();
    assert.ok(state.items.some(text => text.includes('格式不正确')),
      'DTA 缺项面板未提示格式不正确：' + JSON.stringify(state.items));
    assert.equal(state.generated, false, '格式非法时不得进入生成');
  });

  /* 走真实按钮生成一份带用户文本的表单，再读取当前语言下的 SVG 文本行。
     removedOther=5 时上游自动推导：100−25=75 初筛 → 75−60=15 检索 → 15−2=13 评估
     → 13−10=3 纳入报告。
     lang 由调用方给出：本用例自己填表、自己点生成，不复用别的用例留下的 S.prLast。
     prepare（可选）在填表前于页面内执行，供「注入常用理由库选项」这类前置用。 */
  const generateThroughUi = async (lang = 'zh-CN', prepare = null) => {
    await openPrisma();
    await setMode('new');
    await page.evaluate(next => RFLang.set(next), lang);
    if (prepare) await prepare();
    await fillBase({ removedOther: 5, note: 'Included', ...baseReasons() });
    await page.evaluate(() => {
      const set = (id, value) => {
        const input = document.getElementById(id);
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
      };
      set('prIncluded', '2');
      prAutoCalc();
    });
    const state = await clickGenerateAndSettle();
    assert.ok(state.generated, '生成失败（表单应合法）：' + JSON.stringify(state.items));
    // 等宏任务让自动翻译观察器跑完（缺陷只在观察器跑完后出现）
    await page.evaluate(() => new Promise(resolve => setTimeout(resolve, 700)));
    return page.evaluate(() => ({
      lang: window.RFLang ? RFLang.get() : null,
      tspans: [...document.querySelectorAll('#prView tspan')].map(node => node.textContent),
    }));
  };

  // ---- 缺陷 B：中文界面阶段标签 + 用户文本 + 排除理由分流 ----
  await check('B 中文界面：阶段标签逐字正确、来源名/备注原样、预设理由翻译、自定义理由原样', async () => {
    const outcome = await generateThroughUi();
    assert.equal(outcome.lang, 'zh-CN', '本用例要求中文界面');
    const spans = outcome.tspans;
    // 阶段标签的六个 tspan（识别/Identification、筛选/Screening、纳入/Included）
    for (const expected of ['识别', 'Identification', '筛选', 'Screening', '纳入', 'Included']) {
      assert.ok(spans.includes(expected),
        '阶段标签缺少或已被改写：期望 ' + expected + '，实际 ' + JSON.stringify(spans.slice(0, 8)));
    }
    // 来源名（用户文本）
    const sourceLine = spans.find(text => text.includes('n = 100') && text.includes('数据库'));
    assert.ok(sourceLine, '未找到识别来源行：' + JSON.stringify(spans));
    assert.ok(sourceLine.includes('Included'), '来源名 Included 被改写：' + sourceLine);
    assert.ok(!sourceLine.includes('· 纳入'), '来源名被回译成「纳入」：' + sourceLine);
    // 其他原因备注（用户文本）：填的是词典键 Included，必须原样
    const noteLine = spans.find(text => text.includes('其他原因移除') && text.includes('n = 5'));
    assert.ok(noteLine, '未找到其他原因移除行：' + JSON.stringify(spans));
    assert.ok(noteLine.includes('Included'), '其他原因备注 Included 被改写：' + noteLine);
    assert.ok(!noteLine.includes('纳入'), '其他原因备注被回译成「纳入」：' + noteLine);
    // 预设理由仍翻译（中文界面下即源串本身，但不得被改成别的词）
    const presetLine = spans.find(text => text.includes('研究设计不符'));
    assert.ok(presetLine, '未找到预设理由行：' + JSON.stringify(spans));
    assert.ok(presetLine.includes('n = 40'), '预设理由行的计数缺失：' + presetLine);
    // 自定义理由原样：填 Included 就是 Included，不得变「纳入」（zh 模板用全角括号）
    const customScreen = spans.find(text => text === '· Included（n = 20）');
    assert.ok(customScreen, '未找到自定义初筛理由行 · Included（n = 20）：' + JSON.stringify(spans));
    // 全文侧框兜底模板：自定义理由 Other 原样，不得变「其他」
    const customFull = spans.find(text => text === 'Other（n = 10）');
    assert.ok(customFull, '未找到自定义全文理由行 Other（n = 10）：' + JSON.stringify(spans));
  });

  // ---- 缺陷 B：英文界面同口径（同一份表单，英文界面下自己生成一遍） ----
  await check('B 英文界面：阶段标签、预设理由译文、用户文本与自定义理由原样', async () => {
    // 自己走一遍真实生成（不复用上一条用例的 DOM/S.prLast：单独跑也必须成立）。
    const outcome = await generateThroughUi('en');
    assert.equal(outcome.lang, 'en', '本用例要求英文界面');
    const spans = outcome.tspans;
    assert.ok(spans.includes('Included'), '英文阶段标签缺少 Included：' + JSON.stringify(spans.slice(0, 8)));
    assert.ok(!spans.includes('识别') && !spans.includes('筛选'),
      '英文界面仍残留中文阶段标签：' + JSON.stringify(spans.slice(0, 8)));
    const sourceLine = spans.find(text => /n = 100/.test(text) && /Database/.test(text));
    assert.ok(sourceLine, '英文界面未找到来源行：' + JSON.stringify(spans));
    assert.ok(sourceLine.includes('Included'), '英文界面来源名被改写：' + sourceLine);
    const noteLine = spans.find(text => /other reasons/i.test(text) && /n = 5/.test(text));
    assert.ok(noteLine, '英文界面未找到其他原因移除行：' + JSON.stringify(spans));
    assert.ok(noteLine.includes('Included'), '英文界面备注被改写：' + noteLine);
    // 预设理由翻成英文
    const presetLine = spans.find(text => text.includes('Study design mismatch'));
    assert.ok(presetLine, '英文界面预设理由未本地化：' + JSON.stringify(spans));
    // 自定义理由仍是用户填的原串（不是词典回译，也不是译文）
    const customScreen = spans.find(text => text === '· Included (n = 20)');
    assert.ok(customScreen, '英文界面自定义初筛理由被改写：' + JSON.stringify(spans));
    const customFull = spans.find(text => text === 'Other (n = 10)');
    assert.ok(customFull, '英文界面自定义全文理由被改写：' + JSON.stringify(spans));
  });

  // ---- 缺陷 B：常用理由库（data-library）不得被当作预设词 ----
  // 运行时由「常用理由库」插入下拉的 option 带 data-library，属用户文本：即便值恰好
  // 等于词典键（这里用 Included），也必须原样输出。删掉 presets 解析里的
  // `!option.hasAttribute('data-library')` 时本用例必须变红。
  await check('B 常用理由库：注入 data-library 选项后该理由必须原样（不得当作预设词翻译）', async () => {
    const inject = async () => {
      await page.evaluate(() => {
        const select = document.getElementById('ftReason');
        select.querySelectorAll('[data-test-library]').forEach(node => node.remove());
        const option = document.createElement('option');
        option.value = 'Included';
        option.textContent = 'Included';
        option.setAttribute('data-library', 'true');
        option.setAttribute('data-test-library', '1');
        option.setAttribute('translate', 'no');
        select.insertBefore(option, select.querySelector('[value="__custom__"]'));
        // 预设集合是首次调用时的快照：重置后按「下拉 + 注入项」重新解析。
        prLocTpl.presets = null;
      });
    };
    try {
      const outcome = await generateThroughUi('zh-CN', inject);
      const spans = outcome.tspans;
      const libraryLine = spans.find(text => text === '· Included（n = 20）');
      assert.ok(libraryLine,
        '常用理由库理由被当作预设词改写（应原样 · Included（n = 20））：' + JSON.stringify(spans));
      // 对照：真正的预设理由仍翻译（中文界面即源串，此处只钉它没被丢掉）。
      assert.ok(spans.find(text => text.includes('研究设计不符') && text.includes('n = 40')),
        '预设理由行缺失（对照失效）：' + JSON.stringify(spans));
    } finally {
      await page.evaluate(() => {
        document.querySelectorAll('#ftReason [data-test-library]').forEach(node => node.remove());
        prLocTpl.presets = null;
      });
    }
  });

  // ---- R3 异构终审 N6：原样标记（容器上的 data-rf-verbatim）不得进导出的 SVG ----
  // prSvgString 克隆的是 #prView svg（SVG 根），标记在外层容器 #prView 上，因此导出的
  // SVG 文件不含该标记。若把 data-rf-verbatim 加到克隆根、或改为序列化容器，本用例变红。
  // 前置自检（容器确实带标记、图已生成）保证：摘掉容器标记时本用例不会 vacuous 通过。
  await check('B 导出物：prSvgString 输出不得包含 data-rf-verbatim（标记只留容器）', async () => {
    await generateThroughUi();
    const svg = await page.evaluate(() => {
      const view = document.getElementById('prView');
      if (!view || !view.hasAttribute('data-rf-verbatim')) {
        throw new Error('前置失效：#prView 未带 data-rf-verbatim（容器标记被摘除）');
      }
      if (!document.querySelector('#prView svg')) {
        throw new Error('前置失效：#prView 内没有 SVG（图未生成）');
      }
      return prSvgString();
    });
    assert.ok(typeof svg === 'string' && svg.startsWith('<?xml'), 'prSvgString 未返回 SVG 字符串');
    assert.ok(!svg.includes('data-rf-verbatim'),
      '导出的 SVG 含 data-rf-verbatim（容器标记被带进导出物）：' + String(svg).slice(0, 200));
    assert.ok(svg.includes('<svg'), '导出物不像 SVG 文档（缺少 <svg）：' + String(svg).slice(0, 200));
  });

  // 复位到中文，避免遗留状态影响后续套件（同一浏览器上下文内的其它用例）。
  await page.evaluate(() => RFLang.set('zh-CN'));

  assert.deepEqual(errors, [], '页面运行期出现未捕获异常：' + JSON.stringify(errors));
  console.log('\nALL PASS (' + checks + ' checks)');
}
