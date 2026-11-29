# -*- coding: utf-8 -*-
"""用户 2026-11-23 报告的 PRISMA 向导两处缺陷：静态/契约钉 + 纯 JS 行为钉。

背景（见 docs/maintenance/USER_REPORTED_PRISMA_FIXES_20261123.md）：
- 缺陷 A：``prMissingItems()`` 无条件 push 每个必填字段，生成入口「清单非空即拦截」，
  于是已填项也被当成缺项 →「校验并生成流程图」永远提示「纳入研究数 · 未填写」。
- 缺陷 B：语言引擎的 MutationObserver 会把新增文本节点按词典回译，流程图标签已由
  ``prLocDotLabel`` 本地化却未标记原样 → 第三阶段英文行 ``Included`` 被回译成
  「纳入」；同一机制也会改写图中的用户文本。

本文件三层守护：
1. 源码契约：``prMissingItems`` 必须过滤 ``empty || invalid``；生成入口那两行原文
   不得改动（``test_r10_u6_contract.py`` F07 逐字钉住次序）。
2. 源码契约：流程图容器 ``#prView`` 必须带 ``data-rf-verbatim``（原样文本豁免自动翻译）。
3. 行为级（node 抽取真实函数回放，本机无 node 时跳过，静态守护仍然生效）：
   - 已填齐 → 清单为空；清空必填项 → 清单只列该项；
   - ``prLocTpl`` 保留来源名（用户文本），但来源类型仍随语言本地化；
   - 排除理由按词表分流：预设理由（下拉里的 10 条）仍翻译，用户自由文本
     （含恰好等于词典键的 Included/Other）原样输出——图中两条理由模板与校验文案
     的三条理由模板都覆盖。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INDEX = REPO / "custom_frontend" / "index.html"


def _node_exe() -> str | None:
    for exe in (r"C:\Users\example\AppData\Local\hermes\node\node.exe", shutil.which("node")):
        if exe and Path(exe).is_file():
            return str(exe)
    return None


def _extract_js_func(html: str, name: str) -> str:
    # 函数可能位于任意缩进层级（如语言引擎的 translateElement/translateTree 缩进 2 格）；
    # 用回参照匹配与函数同缩进的收尾 `}`，内层更深的块不会截断。
    match = re.search(r"\n( *)function " + re.escape(name) + r"\([^)]*\) \{.*?\n\1\}", html, re.S)
    if not match:
        raise AssertionError(f"index.html 中未找到函数 {name}")
    return match.group(0)


def _extract_js_const(html: str, name: str, tail: str = r"\];") -> str:
    match = re.search(r"\nconst " + re.escape(name) + r" = .*?" + tail, html, re.S)
    if not match:
        raise AssertionError(f"index.html 中未找到 {name} 定义")
    return match.group(0)


def _run_node(script: str, timeout: int = 60) -> dict:
    exe = _node_exe()
    if exe is None:
        raise unittest.SkipTest("本机无 node 可执行文件（行为级验证跳过，静态守护已跑）")
    with tempfile.TemporaryDirectory(prefix="rf_prisma_wizard_") as tmp:
        path = Path(tmp) / "probe.cjs"
        path.write_text(script, encoding="utf-8", newline="\n")
        proc = subprocess.run([exe, str(path)], capture_output=True, text=True,
                              encoding="utf-8", timeout=timeout, cwd=tmp)
    if proc.returncode != 0:
        raise AssertionError("node 退出码 %d：%s" % (proc.returncode, proc.stderr[-2000:]))
    return json.loads(proc.stdout.strip().splitlines()[-1])


class PrismaWizardSourceContractTests(unittest.TestCase):
    """源码契约：两处修复的存在性与不可回退点。"""

    def setUp(self):
        self.html = INDEX.read_text(encoding="utf-8")

    # ---- 缺陷 A ----
    def test_missing_items_filters_filled_entries(self):
        body = _extract_js_func(self.html, "prMissingItems")
        # 过滤必须在返回处（而不是调用方）：契约钉要求生成入口两行原文不变。
        self.assertIn("return items.filter(item => item.empty || item.invalid);", body,
                      "prMissingItems 未过滤已填项（修复前无条件返回全部候选 → 生成永远被拦）")
        self.assertNotIn("\n  return items;\n", body,
                         "prMissingItems 仍在返回未过滤的候选清单")

    def test_generate_guard_source_lines_unchanged(self):
        # test_r10_u6_contract.py F07 逐字钉住这两行；本修复不得改动它们。
        generate = self.html.split("$('#prGenerate').addEventListener('click', async () => {", 1)[1]
        generate = generate.split("\n});", 1)[0]
        self.assertIn("const missing = prMissingItems();", generate)
        self.assertIn("if (missing.length) { prShowMissing(missing); return; }", generate)
        # 次序仍是「先清单、后逐项拦截」
        self.assertGreater(generate.find("PrismaTaskUI.completeForm(form)"),
                           generate.find("const missing = prMissingItems();"))

    # ---- 缺陷 B ----
    def test_prisma_view_marked_verbatim(self):
        match = re.search(r'<div class="prisma-view" id="prView"[^>]*>', self.html)
        self.assertIsNotNone(match, "未找到流程图容器 #prView")
        self.assertIn("data-rf-verbatim", match.group(0),
                      "流程图容器未标记原样文本（缺陷 B：Included 被自动翻译回译为「纳入」）")

    def test_language_engine_honours_verbatim(self):
        # 保护前提：标记确实被语言引擎豁免（若引擎改了豁免属性名，上面的钉会变成死钉）。
        # 豁免判据必须两处各自在场（R3 建议-2：原全文出现性断言只留一处仍绿）：
        # translateElement = 属性路径；translateTree = 文本/新增节点路径（观察器回译走这里）。
        selector = '[translate="no"], [data-rf-verbatim]'
        msg = ("语言引擎豁免判据缺失或被改写（流程图标记将失效）；"
               "要求 %s 在 translateElement 与 translateTree 中各出现恰好一次" % selector)
        self.assertEqual(_extract_js_func(self.html, "translateElement").count(selector), 1, msg)
        self.assertEqual(_extract_js_func(self.html, "translateTree").count(selector), 1, msg)

    def test_svg_export_excludes_container_marker(self):
        # R3 异构终审 N6：文档承诺「标记在容器上不进导出物」须有测试钉。
        # prSvgString 的克隆来源必须是 `#prView svg`（SVG 根）——data-rf-verbatim 在外层
        # 容器 #prView 上，克隆 SVG 根不会带上它；若改为序列化容器、或把容器属性/
        # data-rf-verbatim 带到克隆根上，本断言变红（标记会进入导出的 SVG 文件）。
        body = _extract_js_func(self.html, "prSvgString")
        self.assertIn("$('#prView svg')", body,
                      "prSvgString 的克隆来源不再是 #prView svg（可能把容器属性带进导出物）")
        self.assertNotIn("data-rf-verbatim", body,
                         "prSvgString 把 data-rf-verbatim 带到导出根上（标记会进入导出的 SVG 文件）")

    def test_user_text_args_stay_verbatim(self):
        body = _extract_js_func(self.html, "prLocTpl")
        # 声明为**无条件原样**的模板：少一条就会红（防止只删一行仍全绿）。
        for tpl in (
            "· {0}（{1}，n = {2}）",      # 0=来源名称
            "其他原因移除（n = {0}）：{1}",  # 1=其他原因备注
        ):
            self.assertIn(tpl, body,
                          "prLocTpl 未声明用户文本参数位：%s" % tpl)
        # 声明为**按词表分流**的排除理由模板（预设翻译 / 自由文本原样）。
        for tpl in (
            "· {0}（n = {1}）",                                   # 初筛侧框
            "{0}（n = {1}）",                                     # 全文侧框兜底
            "初筛排除理由重复：{0}",                                # R13 行级
            "数据库列排除理由重复：{0}",                             # R8 行级
            "初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）",     # R13 行级（理由在 {1}）
        ):
            self.assertIn(tpl, body,
                          "prLocTpl 未声明排除理由参数位：%s" % tpl)
        self.assertIn("prLocArg(value)", body,
                      "prLocTpl 不再本地化受控词表参数（来源类型/预设理由会丢译文）")
        # 预设词表的来源必须是页面下拉，而不是另抄一份清单。
        self.assertRegex(self.html,
                         r"document\.querySelectorAll\('#ftReason option, #excReason option'\)",
                         "prLocTpl 的预设词表未取自排除理由下拉（会与下拉分叉）")
        # 常用理由库注入项（data-library）必须排除：它是用户文本，不是预设词。
        self.assertIn("!option.hasAttribute('data-library')", body,
                      "prLocTpl 未排除 data-library 常用理由库选项（库理由会被当作预设词翻译）")
        # 三类非预设项（占位 / 两个动作项）也必须排除。
        for skip in ("value !== '__custom__'", "value !== '__save_reason__'"):
            self.assertIn(skip, body, "prLocTpl 未排除下拉动作项：%s" % skip)

    def test_reason_templates_consistent_with_message_rules(self):
        """`reasons` 表的键是对 PR_MSG_RULES/PR_DOT_LINES 模板串的**字符串复制**。

        只改一边的标点（例如把 PR_MSG_RULES 的「：」改成半角「:」）而不同步 reasons，
        运行时该模板的理由就不再原样输出（被回译），而行为用例仍可能全绿——所以这里
        直接从源码解析两张表，逐字断言 reasons 的每个键都真实存在于规则表模板串中。
        """
        rules = set()
        for table in ("PR_MSG_RULES", "PR_DOT_LINES"):
            block = _extract_js_const(self.html, table, r"\n\];")
            templates = re.findall(r'"([^"\n]*)"\s*\]', block)
            self.assertTrue(templates, "%s 未解析出模板串（抽取逻辑失效）" % table)
            rules.update(templates)
        body = _extract_js_func(self.html, "prLocTpl")
        reasons_block = re.search(r"const reasons = \{(.*?)\}\[tpl\] \|\| \[\];",
                                  body, re.S)
        self.assertIsNotNone(reasons_block, "prLocTpl 中未找到 reasons 分流表")
        keys = re.findall(r'"([^"\n]+)":\s*\[\d+\]', reasons_block.group(1))
        self.assertEqual(len(keys), 5,
                         "reasons 表应有 5 条理由模板（图中 2 条 + 校验文案 3 条）：%r" % (keys,))
        for key in keys:
            self.assertIn(key, rules,
                          "reasons 表的模板串在 PR_MSG_RULES/PR_DOT_LINES 中找不到逐字一致的条目"
                          "（规则表与分流表已分叉，理由会失去「原样」）：%r" % (key,))
        # 反向：每条分流模板都必须出现在其所属的规则表里（防止键复制到错误的表）。
        msg_block = _extract_js_const(self.html, "PR_MSG_RULES", r"\n\];")
        msg_templates = set(re.findall(r'"([^"\n]*)"\s*\]', msg_block))
        dot_block = _extract_js_const(self.html, "PR_DOT_LINES", r"\n\];")
        dot_templates = set(re.findall(r'"([^"\n]*)"\s*\]', dot_block))
        self.assertIn("· {0}（n = {1}）", dot_templates)
        self.assertIn("{0}（n = {1}）", dot_templates)
        for key in ("初筛排除理由重复：{0}", "数据库列排除理由重复：{0}",
                    "初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）"):
            self.assertIn(key, msg_templates,
                          "PR_MSG_RULES 缺少校验文案模板（或标点已改）：%r" % (key,))


class PrismaWizardBehaviourTests(unittest.TestCase):
    """行为级：抽取真实函数在 node 中回放。"""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_missing_items_only_returns_truly_missing(self):
        func = _extract_js_func(self.html, "prMissingItems")
        required = _extract_js_const(self.html, "PR_REQUIRED", r"\};")
        script = (
            "const FIELDS = {};\n"
            "let DB_ROWS = [];\n"
            "function field(id, value, valid) { return { value, checkValidity: () => valid,\n"
            "  parentElement: { querySelector: () => ({ textContent: id }) } }; }\n"
            "function $(sel) {\n"
            "  if (sel === '#prMode') return { value: 'new' };\n"
            "  if (sel === '#prScope') return { value: 'db_reg' };\n"
            "  if (sel === '#prRowsDb') return { children: DB_ROWS };\n"
            "  if (sel === '#prRowsOther') return { children: [] };\n"
            "  return FIELDS[sel.slice(1)] || null;\n"
            "}\n"
            "function T(text) { return text; }\n"
            + required + "\n"
            + func + "\n"
            + "const out = {};\n"
            # 识别来源：给一行有名称的行（与已填的必填项同时存在 → 全齐）
            "DB_ROWS = [{ _collect: () => ({ name: 'WOS', n: 100 }) }];\n"
            "FIELDS.prIncluded = field('prIncluded', '84', true);\n"
            "out.filled = prMissingItems();\n"
            # 情形 2：清空必填项 → 只列该项
            "FIELDS.prIncluded = field('prIncluded', '', true);\n"
            "out.emptyRequired = prMissingItems();\n"
            # 情形 3：格式非法 → 列为 invalid
            "FIELDS.prIncluded = field('prIncluded', 'abc', false);\n"
            "out.invalidRequired = prMissingItems();\n"
            # 情形 4：识别来源为空 → 列为缺项（原有门槛必须保留）
            "DB_ROWS = [];\n"
            "FIELDS.prIncluded = field('prIncluded', '84', true);\n"
            "out.noSource = prMissingItems();\n"
            "console.log(JSON.stringify(out));\n"
        )
        out = _run_node(script)
        self.assertEqual(out["filled"], [],
                         "已填齐仍返回缺项（缺陷 A）：%r" % (out["filled"],))
        self.assertEqual([item["id"] for item in out["emptyRequired"]], ["prIncluded"],
                         "清空必填项后应且只应列出它：%r" % (out["emptyRequired"],))
        self.assertTrue(out["emptyRequired"][0]["empty"])
        self.assertEqual([item["id"] for item in out["invalidRequired"]], ["prIncluded"])
        self.assertTrue(out["invalidRequired"][0]["invalid"])
        # 原有「至少一行有名称的识别来源」门槛必须保留（不得因过滤而整条丢失）
        self.assertEqual([item["id"] for item in out["noSource"]], ["prRowsDb"],
                         "识别来源为空时未列出（原有 R1 门槛被过滤掉了）：%r" % (out["noSource"],))

    def test_loc_tpl_keeps_user_text_but_localizes_enums(self):
        funcs = "\n".join(
            _extract_js_func(self.html, name)
            for name in ("prLocArg", "prLocTpl")
        )
        script = (
            "const DICT = new Map([\n"
            "  ['数据库', ['数据库', 'Database']],\n"
            "  ['组织', ['组织', 'Organisation']],\n"
            # 正向键（预设理由 → 译文）与反向键（译文本身也能被词典改写）都放进 mock：
            # 缺反向键时 prLocArg('Included') 原样返回，原样位断言会恒真（复审指出的
            # 测试判别力缺口）。
            "  ['纳入', ['纳入', 'Included']],\n"
            "  ['Included', ['纳入', 'Included']],\n"
            "  ['其他', ['其他', 'Other']],\n"
            "  ['Other', ['其他', 'Other']],\n"
            "  ['研究设计不符', ['研究设计不符', 'Study design mismatch']],\n"
            "  ['重复文献', ['重复文献', 'Duplicate reference']],\n"
            "  ['· {0}（{1}，n = {2}）', ['· {0}（{1}，n = {2}）', '· {0} ({1}, n = {2})']],\n"
            "  ['其他原因移除（n = {0}）：{1}', ['其他原因移除（n = {0}）：{1}', 'Removed for other reasons (n = {0}): {1}']],\n"
            "  ['· {0}（n = {1}）', ['· {0}（n = {1}）', '· {0} (n = {1})']],\n"
            "  ['{0}（n = {1}）', ['{0}（n = {1}）', '{0} (n = {1})']],\n"
            "  ['初筛排除理由重复：{0}', ['初筛排除理由重复：{0}', 'Duplicate screening exclusion reason: {0}']],\n"
            "  ['数据库列排除理由重复：{0}', ['数据库列排除理由重复：{0}', 'Duplicate full-text exclusion reason: {0}']],\n"
            "  ['初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）',\n"
            "   ['初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）',"
            " 'Screening exclusion reason row {0} \"{1}\": n must be >= {2} (got {3})']],\n"
            "]);\n"
            "let LANG = 1;\n"
            "const LANG_API = { t(tpl, ...args) {\n"
            "  const row = DICT.get(String(tpl));\n"
            "  const base = row ? row[LANG] : String(tpl);\n"
            "  if (!args.length) return base;\n"
            "  return base.replace(/\\{(\\d+)\\}/g, (tok, n) => args[+n] === undefined ? tok : String(args[+n]));\n"
            "} };\n"
            "globalThis.RFLang = LANG_API;\n"
            "globalThis.window = { RFLang: LANG_API };\n"
            # 预设词表来自页面下拉：这里 stub 成与 coscreen.config 一致的 11 条，
            # 其中「研究设计不符」是预设、「Included」/「Other」不是。
            "const PRESETS = ['全文无法获取','人群不符','干预不符','主题不符合','领域不符合',\n"
            "  '研究设计不符','非目标语言','发表类型不符','重复文献','结局指标不符','非实证研究'];\n"
            "globalThis.document = { querySelectorAll(sel) {\n"
            "  if (!/ftReason|excReason/.test(sel)) return [];\n"
            "  return PRESETS.map(value => ({ value, hasAttribute: () => false }));\n"
            "} };\n"
            + funcs + "\n"
            + "const out = {};\n"
            # 同一条模板在两种界面语言下各跑一遍：mock 词典把每个槽位都登记为键
            # （与 RFLang 一致），所以「反向键」只在目标语言 ≠ 该词所在槽位时才改写
            # ——用户在中文界面上填 Included，旧实现就会回译成「纳入」。只在 en 下
            # 断言会让断言恒真（复审指出的判别力缺口）。
            + "const run = (lang, tpl, args) => { LANG = lang; return prLocTpl(tpl, args); };\n"
            # 识别来源行：参数 0=来源名（用户文本）→ 保留；参数 1=来源类型（枚举）→ 本地化
            "out.ident = run(1, '· {0}（{1}，n = {2}）', ['Included', '数据库', '100']);\n"
            "out.identZh = run(0, '· {0}（{1}，n = {2}）', ['Included', '数据库', '100']);\n"
            # 预设排除理由行：在词表里 → 仍本地化（en 出译文、zh 保持源串）
            "out.presetReason = run(1, '· {0}（n = {1}）', ['研究设计不符', '60']);\n"
            "out.presetReasonZh = run(0, '· {0}（n = {1}）', ['研究设计不符', '60']);\n"
            # 自定义排除理由：不在词表 → 原样（Included / Other 都是词典键，旧实现会误译）
            "out.customReason = run(1, '· {0}（n = {1}）', ['Included', '60']);\n"
            "out.customReasonZh = run(0, '· {0}（n = {1}）', ['Included', '60']);\n"
            "out.customReasonOtherZh = run(0, '· {0}（n = {1}）', ['Other', '60']);\n"
            # 全文侧框兜底模板（无前缀）同样按词表分流
            "out.fallbackPreset = run(1, '{0}（n = {1}）', ['研究设计不符', '15']);\n"
            "out.fallbackCustomZh = run(0, '{0}（n = {1}）', ['Included', '15']);\n"
            # 校验文案三条理由模板
            "out.msgDuplicateZh = run(0, '初筛排除理由重复：{0}', ['Other']);\n"
            "out.msgDuplicatePreset = run(1, '初筛排除理由重复：{0}', ['重复文献']);\n"
            "out.msgDbDuplicateZh = run(0, '数据库列排除理由重复：{0}', ['Included']);\n"
            "out.msgRowN = run(1, '初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）', ['1', 'Other', '1', '0']);\n"
            "out.msgRowNPreset = run(1, '初筛排除理由第 {0} 行「{1}」n 需 ≥ {2}（当前 {3}）', ['1', '重复文献', '1', '0']);\n"
            # 其他原因备注：参数 1=用户文本 → 保留
            "out.note = run(0, '其他原因移除（n = {0}）：{1}', ['5', 'Included']);\n"
            "console.log(JSON.stringify(out));\n"
        )
        out = _run_node(script)
        self.assertIn("Included", out["ident"], "来源名 Included 被本地化：%r" % (out["ident"],))
        self.assertNotIn("纳入", out["ident"], "来源名被回译成「纳入」：%r" % (out["ident"],))
        self.assertNotIn("纳入", out["identZh"], "来源名（zh）被回译成「纳入」：%r" % (out["identZh"],))
        self.assertIn("Database", out["ident"], "来源类型未本地化（枚举参数位应随语言变化）：%r" % (out["ident"],))
        self.assertIn("Study design mismatch", out["presetReason"],
                      "预设排除理由未本地化（受控词表参数位应保留译文）：%r" % (out["presetReason"],))
        self.assertIn("研究设计不符", out["presetReasonZh"],
                      "预设排除理由在中文界面被改写：%r" % (out["presetReasonZh"],))
        # 用户自由文本理由：即便恰好是词典键，也必须原样（不得回译成 纳入/其他）
        for key in ("customReason", "customReasonZh", "customReasonOtherZh", "fallbackCustomZh"):
            self.assertNotIn("纳入", out[key], "自定义理由被回译：%s=%r" % (key, out[key]))
            self.assertNotIn("其他 (n", out[key], "自定义理由被回译：%s=%r" % (key, out[key]))
        self.assertIn("Included", out["customReason"])
        self.assertIn("Included", out["customReasonZh"])
        self.assertIn("Other", out["customReasonOtherZh"])
        self.assertIn("Included", out["fallbackCustomZh"])
        # 兜底模板的预设理由仍翻译（防「整条模板一律原样」的过度修复）
        self.assertIn("Study design mismatch", out["fallbackPreset"],
                      "兜底模板的预设理由未本地化：%r" % (out["fallbackPreset"],))
        # 校验文案：自由理由原样，预设理由仍翻译
        self.assertIn("Other", out["msgDuplicateZh"], "校验文案里的自定义理由被回译：%r" % (out["msgDuplicateZh"],))
        self.assertNotIn("其他", out["msgDuplicateZh"])
        self.assertIn("Included", out["msgDbDuplicateZh"], "数据库列校验文案里的自定义理由被回译：%r" % (out["msgDbDuplicateZh"],))
        self.assertIn("Other", out["msgRowN"], "行级校验文案里的自定义理由被回译：%r" % (out["msgRowN"],))
        self.assertIn("Duplicate reference", out["msgDuplicatePreset"],
                      "校验文案里的预设理由未本地化：%r" % (out["msgDuplicatePreset"],))
        self.assertIn("Duplicate reference", out["msgRowNPreset"],
                      "行级校验文案里的预设理由未本地化：%r" % (out["msgRowNPreset"],))
        self.assertIn("Included", out["note"], "其他原因备注（用户文本）被本地化：%r" % (out["note"],))
        self.assertNotIn("纳入", out["note"], "其他原因备注（用户文本）被回译：%r" % (out["note"],))

    def test_reason_library_options_are_not_presets(self):
        """常用理由库注入的 option 带 ``data-library``，必须排除在预设词表之外。

        它是用户文本：即便值恰好等于下拉预设的中文源串（这里是「重复文献」），也不能被
        当作预设词翻译。删掉 `!option.hasAttribute('data-library')` 这个条件时，本用例
        必须变红（复审 M6 变异全绿的判别力缺口）。
        """
        funcs = "\n".join(
            _extract_js_func(self.html, name)
            for name in ("prLocArg", "prLocTpl")
        )
        script = (
            "const DICT = new Map([\n"
            "  ['重复文献', ['重复文献', 'Duplicate reference']],\n"
            "  ['研究设计不符', ['研究设计不符', 'Study design mismatch']],\n"
            "  ['· {0}（n = {1}）', ['· {0}（n = {1}）', '· {0} (n = {1})']],\n"
            "]);\n"
            "let LANG = 1;\n"
            "const LANG_API = { t(tpl, ...args) {\n"
            "  const row = DICT.get(String(tpl));\n"
            "  const base = row ? row[LANG] : String(tpl);\n"
            "  if (!args.length) return base;\n"
            "  return base.replace(/\\{(\\d+)\\}/g, (tok, n) => args[+n] === undefined ? tok : String(args[+n]));\n"
            "} };\n"
            "globalThis.RFLang = LANG_API;\n"
            "globalThis.window = { RFLang: LANG_API };\n"
            # 下拉里既有真正的预设项（无 data-library），也有一条常用理由库注入项
            # （带 data-library，值恰为预设源串之一）。
            "const OPTIONS = [\n"
            "  { value: '', hasAttribute: () => false },\n"
            "  { value: '__custom__', hasAttribute: () => false },\n"
            "  { value: '研究设计不符', hasAttribute: () => false },\n"
            "  { value: '重复文献', hasAttribute: (name) => name === 'data-library' },\n"
            "];\n"
            "globalThis.document = { querySelectorAll(sel) {\n"
            "  return /ftReason|excReason/.test(sel) ? OPTIONS : [];\n"
            "} };\n"
            + funcs + "\n"
            + "const out = {};\n"
            "out.libraryReason = prLocTpl('· {0}（n = {1}）', ['重复文献', '40']);\n"
            "out.presetReason = prLocTpl('· {0}（n = {1}）', ['研究设计不符', '20']);\n"
            "out.hasLibrary = prLocTpl.presets.has('重复文献');\n"
            "out.hasPreset = prLocTpl.presets.has('研究设计不符');\n"
            "out.hasPlaceholder = prLocTpl.presets.has('');\n"
            "out.hasCustomAction = prLocTpl.presets.has('__custom__');\n"
            "console.log(JSON.stringify(out));\n"
        )
        out = _run_node(script)
        self.assertFalse(out["hasLibrary"],
                         "常用理由库项（data-library）被当作预设词吸收：%r" % (out,))
        self.assertTrue(out["hasPreset"],
                        "真正的预设项未进入词表（用例前提失效，断言会恒真）：%r" % (out,))
        self.assertFalse(out["hasPlaceholder"], "占位项被当作预设词：%r" % (out,))
        self.assertFalse(out["hasCustomAction"], "下拉动作项被当作预设词：%r" % (out,))
        self.assertIn("重复文献", out["libraryReason"],
                      "常用理由库理由被当作预设词翻译（应原样）：%r" % (out["libraryReason"],))
        self.assertNotIn("Duplicate reference", out["libraryReason"],
                         "常用理由库理由被翻译成预设译文：%r" % (out["libraryReason"],))
        # 对照：真正的预设项仍然翻译（防「一律原样」的过度修复让本用例恒真）。
        self.assertIn("Study design mismatch", out["presetReason"],
                      "预设理由未翻译（对照失效）：%r" % (out["presetReason"],))


if __name__ == "__main__":
    unittest.main()
