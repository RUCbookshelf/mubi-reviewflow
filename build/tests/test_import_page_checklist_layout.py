# -*- coding: utf-8 -*-
"""导入页「导入待办」浮层与导入标签行：静态钉 + 真实实例上的浏览器钉。

导入待办（#rfImportGuide）在桌面宽度下固定悬浮在导入页行尾一侧的上方角落（从左到右的语言在右上角，
从右到左的语言在左上角），展开时盖住标签行的行尾：1280×800 的界面里最靠行尾的一格标签整格被盖住，
用户点上去触发的是待办里的「检查轨迹是否开启」，页面直接跳去轨迹页。修法是局部布局：待办展开时
标签行在行尾让出浮层那么宽的位置（body.rf-import-guide-open .rf-import-page #io-import-tabs），
收起后的胶囊停在标签行上方，不需要让位；待办自己的展开 / 收起与键盘可达性都不变。

浮层停靠在「行尾」（inset-inline-end）而不是物理右边：从右到左的界面里，页标题、当前任务那一行和
批次选择框都从右边开始，浮层停在物理右边会盖住它们的开头。

本文件两部分：

1. 静态钉（总能跑）：样式表里有这条让位规则，只在展开态生效，让位宽度不小于浮层宽度，且让在行尾一侧；
   浮层自己的固定定位规则都停靠在行尾，不用物理左右；待办仍是可键盘开合的 details / summary，
   没有被 pointer-events 或 display 关掉；index.html 里该样式表的 ?v= 令牌已随内容上调。
2. 浏览器钉（test_import_page_checklist_layout_browser.cjs）：在独立数据目录 + 独立端口
   （19831 起，避开其他泳道）起一个真实实例，交给 node 在真实 Chromium 里按 1280×800 中文、
   阿拉伯语（从右到左）、1024 / 800 宽、390 宽手机逐项走一遍；无论成败都停进程、删临时目录。
   未配置 playwright、CI 或缺 node 时如实 skip，不冒充通过：

       REVIEWFLOW_PLAYWRIGHT=<path>/node_modules/playwright
       PLAYWRIGHT_BROWSERS_PATH=<ms-playwright>
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "custom_frontend"
CJS = REPO / "build" / "tests" / "test_import_page_checklist_layout_browser.cjs"
INSTANCE_PORT = 19831
READY_TIMEOUT = 90.0
BROWSER_TESTS = 6
TOKEN_BEFORE_LAYOUT_RULE = "2.1.2.2"


def _read(name: str) -> str:
    return (FRONTEND / name).read_text(encoding="utf-8")


def _matching_brace(text: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    raise AssertionError("样式表花括号不成对")


def _media_blocks(css: str, kind: str):
    """Yield (threshold, body) of every top-level ``@media(<kind>:<n>px)`` block."""
    for match in re.finditer(r"@media\(" + kind + r":(\d+)px\)\{", css):
        open_index = match.end() - 1
        yield int(match.group(1)), css[open_index + 1:_matching_brace(css, open_index)]


def _rules(body: str):
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", body):
        yield match.group(1).strip(), match.group(2)


def _targets_guide_itself(selector: str) -> bool:
    """True when the last compound selector of the rule is the guide element, not something inside it."""
    return re.split(r"\s*[>+~]\s*|\s+", selector)[-1].startswith("#rfImportGuide")


def _desktop_checklist_width(css: str) -> int:
    match = re.search(r"#rfImportGuide\{[^}]*position:fixed[^}]*\}", css)
    assert match, "桌面宽度下的浮层规则缺失（#rfImportGuide position:fixed）"
    width = re.search(r"[^-\w]width:(\d+)px", match.group(0))
    assert width, "浮层规则里找不到固定宽度"
    return int(width.group(1))


class ImportChecklistLayoutTests(unittest.TestCase):
    """静态钉：让位规则存在、只在展开态生效；待办仍是可键盘开合的 details / summary。"""

    def test_tab_row_reserves_room_for_the_expanded_checklist(self):
        css = _read("import_export_workspace.css")
        width = _desktop_checklist_width(css)
        found = []
        for threshold, body in _media_blocks(css, "min-width"):
            for selector, declarations in _rules(body):
                if "#io-import-tabs" in selector:
                    padding = re.search(r"(?:^|;)padding-inline-end:(\d+)px", declarations)
                    found.append((threshold, selector, int(padding.group(1)) if padding else 0))
        assert found, "标签行没有为展开的导入待办让位的规则"
        for threshold, selector, padding in found:
            assert threshold <= 761, f"让位规则从 {threshold}px 才生效，桌面布局的其余宽度仍被遮挡：{selector}"
            assert "body.rf-import-guide-open" in selector, f"让位必须只在待办展开时生效：{selector}"
            assert padding >= width, f"让位宽度 {padding}px 小于浮层宽度 {width}px：{selector}"

    def test_checklist_is_anchored_to_the_inline_end(self):
        """浮层必须停在行尾一侧：从右到左的界面里页标题、当前任务行和批次选择框从右边开始。"""
        anchored = 0
        for name in sorted(FRONTEND.glob("*.css")):
            css = name.read_text(encoding="utf-8")
            bodies = [css] + [body for kind in ("max-width", "min-width") for _, body in _media_blocks(css, kind)]
            for body in bodies:
                for selector, declarations in _rules(body):
                    if not _targets_guide_itself(selector):
                        continue
                    self.assertNotRegex(declarations, r"(?:^|;)(?:right|left):\s*[^;]+",
                                        f"{name.name}: 浮层不能用物理左右定位：{selector}")
                    if re.search(r"(?:^|;)position:\s*fixed", declarations):
                        self.assertRegex(declarations, r"(?:^|;)inset-inline-end:\s*\d+px",
                                         f"{name.name}: 浮层必须停靠在行尾（inset-inline-end）：{selector}")
                        anchored += 1
        self.assertGreaterEqual(anchored, 2, "两份样式表里的固定定位规则都要在")

    def test_checklist_keeps_its_disclosure_and_keyboard_behaviour(self):
        script = _read("import_guide.js")
        self.assertRegex(script, r"el\('details',\{[^}]*id:'rfImportGuide'", "导入待办必须仍是 details")
        self.assertRegex(script, r"el\('summary'", "导入待办必须仍有 summary 标题")
        self.assertRegex(script, r"classList\.toggle\('rf-import-guide-open',[^)]*card\.open\)",
                         "展开态标记必须继续跟随待办的 open 状态")
        self.assertIn("#rfImportGuide", _read("import_guide.css"), "导入待办的样式文件里找不到它自己的规则")
        for name in sorted(FRONTEND.glob("*.css")):
            css = name.read_text(encoding="utf-8")
            for selector, declarations in _rules(css):
                if "#rfImportGuide" not in selector:
                    continue
                self.assertNotRegex(declarations, r"pointer-events:\s*none",
                                    f"{name.name}: 让位不得靠关掉待办的指针事件：{selector}")
                if _targets_guide_itself(selector) and re.search(r"(?:^|;)display:\s*none", declarations):
                    self.assertIn("[hidden]", selector, f"{name.name}: 待办不能被样式直接隐藏：{selector}")

    def test_stylesheet_token_follows_the_content(self):
        html = _read("index.html")
        tokens = set(re.findall(r"import_export_workspace\.css\?v=([^\"]+)", html))
        self.assertEqual(len(tokens), 1, f"令牌引用异常：{tokens}")
        self.assertNotEqual(tokens, {TOKEN_BEFORE_LAYOUT_RULE}, "改了样式内容必须上调 index.html 里的 ?v= 令牌")


def _free_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise unittest.SkipTest(f"{start}-{start + 19} 没有空闲端口（其他泳道可能正占用）")


def _healthy(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _spawn(port: int, data_dir: Path) -> subprocess.Popen:
    env = {**os.environ, "COBOOKSHELF_DATA_DIR": str(data_dir), "REVIEWFLOW_MODE": "server",
           "PYTHONDONTWRITEBYTECODE": "1", "NO_PROXY": "127.0.0.1,localhost"}
    launch = (
        "import sys; sys.path.insert(0, %r)\n"
        "import uvicorn\n"
        "from build.launcher import build_app\n"
        "uvicorn.run(build_app(), host='127.0.0.1', port=%d, log_level='warning')\n"
    ) % (str(REPO), port)
    return subprocess.Popen([sys.executable, "-c", launch], cwd=str(REPO), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    if proc.stderr:
        proc.stderr.close()


@unittest.skipIf(os.environ.get("CI") == "true", "真实浏览器钉需本地图形会话")
class ImportChecklistLayoutBrowserNailTests(unittest.TestCase):
    """真浏览器钉子（未配置 playwright 时如实 skip，不冒充通过）。"""

    @unittest.skipUnless(os.environ.get("REVIEWFLOW_PLAYWRIGHT") and os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "playwright runtime not configured")
    def test_checklist_and_tab_row_in_browser(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node 不可用")
        data_dir = Path(tempfile.mkdtemp(prefix="rf_import_checklist_"))
        port = _free_port(INSTANCE_PORT)
        instance = _spawn(port, data_dir)
        try:
            deadline = time.monotonic() + READY_TIMEOUT
            while not _healthy(port):
                if instance.poll() is not None:
                    err = instance.stderr.read().decode("utf-8", "replace")[-2500:] if instance.stderr else ""
                    self.fail(f"隔离实例提前退出（端口 {port}）：\n{err}")
                if time.monotonic() > deadline:
                    self.fail(f"隔离实例 {READY_TIMEOUT}s 内未就绪（端口 {port}）")
                time.sleep(0.3)
            proc = subprocess.run(
                [node, "--test", "--test-reporter=tap", str(CJS)], cwd=REPO, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=900,
                env={**os.environ, "REVIEWFLOW_IMPORT_GUIDE_URL": f"http://127.0.0.1:{port}"})
            output = proc.stdout[-6000:] + proc.stderr[-2000:]
            self.assertEqual(proc.returncode, 0, output)
            self.assertIn(f"# pass {BROWSER_TESTS}", proc.stdout, output)
            self.assertIn("# fail 0", proc.stdout, output)
        finally:
            _stop(instance)
            shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
