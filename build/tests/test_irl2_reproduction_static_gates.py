"""任务 2 T2-A 静态闸：脚本模板隔离、枚举白名单、路由注册与文档同步。

对应 DESIGN §4.5 的静态闸项与 §4.2.5 的“自由文本安全”：

1. ``run_analysis.R`` 模板里不存在自由文本插值：模板只有固定上下文，渲染后
   的脚本只可能含白名单枚举值（measure/模型/区间/预测区间/alpha/模板版本）；
2. 渲染器对越界枚举显式拒绝（不把未知值塞进代码）；
3. 包的条目路径是常量白名单，用户文本无法成为文件名；
4. 两个路由已注册进真实应用，且都在 ``openapi.json`` 里（文档↔路由一致）；
5. ``analysis_synthesis`` / ``analysis_synthesis_report`` 的 ``run_id`` 是
   **可选**查询参数（默认空 = 旧行为），且没有改动其他既有端点签名。

不导入 ``custom_backend.main``（会按模块级环境变量固定数据目录）；路由与
OpenAPI 事实从 ``docs/openapi.json`` 与源码 AST 读取。
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REPRO = REPO / "coscreen" / "reproduction.py"
API = REPO / "custom_backend" / "reproduction_api.py"
MAIN = REPO / "custom_backend" / "main.py"
OPENAPI = REPO / "docs" / "openapi.json"

sys.path.insert(0, str(REPO))

from coscreen import reproduction  # noqa: E402

_SCRIPT_HEADER_TOKENS = ("#!/usr/bin/env Rscript", "options(stringsAsFactors = FALSE")


def _main_tree() -> ast.Module:
    return ast.parse(MAIN.read_text(encoding="utf-8"))


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"main.py has no top-level function {name!r}")


class TestTemplateIsolation:
    """模板只接受枚举；渲染结果不含任何自由文本通道。"""

    def test_template_renders_with_enums_only(self):
        script = reproduction.render_script("SMD", "random_pm", "hksj", 5)
        assert script.startswith(_SCRIPT_HEADER_TOKENS[0])
        for token in ("__MEASURE__", "__METHOD__", "__CI_MODE__", "__PI_MODE__",
                      "__ALPHA__", "__SCRIPT_VERSION__"):
            assert token not in script
        assert 'measure_code <- "SMD"' in script
        assert 'model_code <- "PM"' in script
        assert 'ci_mode <- "hksj"' in script
        assert 'pi_mode <- "t_k_minus_2"' in script

    def test_pi_mode_depends_on_model_and_k(self):
        assert 'pi_mode <- "none"' in reproduction.render_script("MD", "fixed", "normal", 9)
        assert 'pi_mode <- "none"' in reproduction.render_script("MD", "random", "normal", 2)
        assert 'pi_mode <- "t_k_minus_2"' in reproduction.render_script(
            "MD", "random", "hksj", 3)

    def test_out_of_range_enums_rejected(self):
        for measure, model, ci in (("RD", "random", "normal"),
                                   ("MD", "bayesian", "normal"),
                                   ("MD", "random", "profile")):
            try:
                reproduction.render_script(measure, model, ci, 4)
            except reproduction.ReproductionError:
                continue
            raise AssertionError(f"render_script accepted {measure}/{model}/{ci}")

    def test_template_source_has_no_formatting_calls(self):
        """模板正文不出现 sprintf/paste0/cat 的插值构造位置（数据只从 CSV 读）。"""
        source = repro_source = REPRO.read_text(encoding="utf-8")
        template_start = source.index("_R_TEMPLATE = r'''")
        template_end = source.index("'''\n\n\nSCRIPT_TEMPLATES")
        template = source[template_start:template_end]
        # 只在写结果时出现 sprintf（格式化数值），不得用来拼代码。
        assert template.count("sprintf(") <= 2
        assert "eval(parse(" not in template
        assert "system(" not in template
        # do.call 只允许用于合并数据框（rows <- list(data.frame(...))）。
        rbind_calls = re.findall(r"do\.call\(rbind, \w+\)", template)
        assert len(rbind_calls) == template.count("do.call("), rbind_calls
        assert "get(" not in template
        assert "parse(text" not in template
        assert "assign(" not in template
        assert template.count("readr::read_csv") == 1
        # 脚本里没有从规格/数据拼出可执行代码的通道：specification.json 只被
        # 解析成值并与脚本内枚举比较（DESIGN §4.3 第 2 步），不以任何形式 eval。
        assert template.count("fromJSON(spec_path") == 1
        assert "eval(" not in template
        for line in template.splitlines():
            if "fromJSON(spec_path" in line:
                assert "simplifyVector" in line, line
        assert repro_source  # 保持变量被使用

    def test_display_transform_only_touches_effect_scale_items(self):
        """P2：``exp()`` 只能作用于效应量及其区间，不得作用于 se/τ²/Q/I² 等。"""
        source = REPRO.read_text(encoding="utf-8")
        start = source.index("_R_TEMPLATE = r'''")
        end = source.index("'''\n\n\nSCRIPT_TEMPLATES")
        template = source[start:end]
        assert 'effect_scale_items <- c("pooled", "ci_low", "ci_high", "pi_low", "pi_high")' \
            in template
        # 每一处 display 取值都必须经过按 item 的白名单，不得直接 display_value(value)。
        assert template.count("display_for(item,") == 2
        assert "format_number(display_value(value))" not in template
        assert "format_number(display_value(ref_value))" not in template

    def test_bundle_paths_are_fixed_names(self):
        allowed = {"README.md", "manifest.json", "analysis_input.csv",
                   "source_inputs.csv", "data_dictionary.csv", "selection.csv",
                   "specification.json", "pilot_result.json", "run_analysis.R",
                   "rebuild_effects.R"}
        source = REPRO.read_text(encoding="utf-8")
        written = set(re.findall(r'files\["([^"]+)"\]\s*=', source))
        assert written <= allowed, written - allowed
        assert {"analysis_input.csv", "source_inputs.csv", "data_dictionary.csv",
                "selection.csv", "specification.json"} <= written

    def test_rebuild_template_has_no_free_text_channel(self):
        """``rebuild_effects.R`` 模板同样只替换枚举；数据只从 CSV 读。"""
        source = REPRO.read_text(encoding="utf-8")
        start = source.index("_REBUILD_TEMPLATE = r'''")
        end = source.index("'''\n\n\ndef render_rebuild_script")
        template = source[start:end]
        assert "eval(parse(" not in template
        assert "parse(text" not in template
        assert "assign(" not in template
        assert "get(" not in template
        # 唯一允许的 system2 调用是「用同一脚本复跑重建后的输入」，且路径来自
        # R.home()/script_dir，不来自任何用户文本。
        assert template.count("system2(") == 1
        assert 'shQuote(file.path(child_dir, "run_analysis.R"))' in template
        # 模板里只有两个占位符（版本与 measure）。
        assert set(re.findall(r"__[A-Za-z_]+__", template)) == {"__REBUILD_VERSION__",
                                                               "__MEASURE__"}


class TestRouteRegistration:
    def test_routes_in_openapi(self):
        schema = json.loads(OPENAPI.read_text(encoding="utf-8"))
        paths = schema["paths"]
        for path in ("/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction",
                     "/api/tasks/{task_id}/analysis/runs/{run_id}/reproduction/bundle"):
            assert path in paths, path
            assert "get" in paths[path]
            names = [p.get("name") for p in paths[path]["get"].get("parameters", [])]
            assert "language" in names
            assert "authorization" in names

    def test_registration_is_one_line_factory_call(self):
        tree = _main_tree()
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name)
                 and node.func.id == "register_reproduction_routes"]
        assert len(calls) == 1, "复算路由必须只有一行工厂注册"
        assert len(calls[0].args) == 4

    def test_registered_before_review_imports(self):
        """注册行位于分析运行端点之后、任务 1 的导入注册区之前。"""
        text = MAIN.read_text(encoding="utf-8")
        repro_at = text.index("register_reproduction_routes(app,")
        imports_at = text.index("register_review_import_routes(app,")
        synthesis_at = text.index("def analysis_synthesis(")
        assert synthesis_at < repro_at < imports_at

    def test_run_id_is_optional_query_parameter(self):
        tree = _main_tree()
        for name in ("analysis_synthesis", "analysis_synthesis_report"):
            node = _function(tree, name)
            args = {arg.arg: arg for arg in node.args.args}
            kwonly = [arg.arg for arg in node.args.kwonlyargs]
            assert "run_id" in args or "run_id" in kwonly, name
            # ``run_id`` 必须是普通形参（与 FastAPI 查询参数一致），而不是被
            # 挪进 keyword-only 区掩盖默认值检查。
            assert "run_id" not in kwonly, (name, kwonly)
            assert args["run_id"].annotation is not None
            # 默认值 None = 旧行为不变
            defaults = node.args.defaults
            offset = len(node.args.args) - len(defaults)
            index = [a.arg for a in node.args.args].index("run_id") - offset
            assert index >= 0, name
            default = defaults[index]
            assert isinstance(default, ast.Constant) and default.value is None

    def test_audit_response_not_imported_by_new_endpoints(self):
        for path in (API, REPRO):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imported = {alias.name for node in ast.walk(tree)
                        if isinstance(node, ast.ImportFrom)
                        for alias in node.names}
            imported |= {alias.name for node in ast.walk(tree)
                         if isinstance(node, ast.Import) for alias in node.names}
            calls = {node.func.id for node in ast.walk(tree)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
            referenced = {node.id for node in ast.walk(tree)
                          if isinstance(node, ast.Name)}
            for forbidden in ("audit_response", "ensure_analysis_storage"):
                assert forbidden not in imported, (path.name, forbidden)
                assert forbidden not in calls, (path.name, forbidden)
                assert forbidden not in referenced, (path.name, forbidden)


class TestSpecContract:
    def test_critical_value_branches_are_declared(self):
        """三处 R 口径必须在 ``specification.json`` 里逐分支声明。"""
        source = REPRO.read_text(encoding="utf-8")
        for fragment in ("normal_non_reml", "normal_reml", "t_{0.975,k-1}",
                         "t_{0.975,k-2}", "metafor::rma(test='adhoc')",
                         "1.96"):
            assert fragment in source, fragment

    def test_verified_profiles_are_fully_qualified(self):
        """已晋升 profile 必须带 script/R/metafor 版本、容差档与证据引用。"""
        source = REPRO.read_text(encoding="utf-8")
        assert "VERIFIED_PROFILES: tuple[tuple[str, ...], ...] = (" in source
        for entry in reproduction.VERIFIED_PROFILES:
            assert len(entry) >= 10, entry
            assert entry[0] == reproduction.PHASE1_ALGORITHM, entry
            assert entry[1] in reproduction.PHASE1_MEASURES, entry
            assert entry[2] in reproduction.PHASE1_MODELS, entry
            assert entry[3] in reproduction.PHASE1_CI_METHODS, entry
            assert entry[4] == reproduction.SCRIPT_VERSION, entry
            assert entry[5] and entry[6] and entry[7], entry
            assert entry[8].endswith(".json"), entry
            float(entry[9])
        # 每条 profile 的证据文件必须存在（晋级引用可追）。
        for entry in reproduction.VERIFIED_PROFILES:
            assert (REPO / entry[8]).is_file(), entry[8]


def _find_rscript() -> str | None:
    """按 DESIGN §4.4.3 的发现顺序定位 Rscript，不在测试里写死私人路径。"""
    import os
    import shutil

    configured = os.environ.get("REVIEWFLOW_RSCRIPT")
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("Rscript")
    if found:
        return found
    candidate = Path(r"D:/R-4.6.1/bin/Rscript.exe")
    if candidate.is_file():
        return str(candidate)
    return None


RSCRIPT = _find_rscript()


class TestRScriptParses:
    """渲染出的 ``run_analysis.R`` 必须能被真实 R 解析（语法闸，不比对数值）。

    找不到 R 时 ``skip`` 而不是假装通过——T2-B 的数值对照另有防假绿断言。
    """

    @staticmethod
    def _parse(script_text: str, tmp_path: Path) -> tuple[int, str]:
        import subprocess

        target = tmp_path / "run_analysis.R"
        target.write_text(script_text, encoding="utf-8", newline="\n")
        # 只用 parse() 做语法检查：不执行脚本、不依赖数据文件。
        proc = subprocess.run(
            [RSCRIPT, "--vanilla", "-e",
             f'invisible(parse("{target.as_posix()}")); cat("PARSE_OK\\n")'],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def test_all_first_phase_profiles_parse(self, tmp_path):
        if RSCRIPT is None:
            import pytest

            pytest.skip("Rscript unavailable; set REVIEWFLOW_RSCRIPT to run the syntax gate")
        for measure in sorted(reproduction.PHASE1_MEASURES):
            for model in sorted(reproduction.PHASE1_MODELS):
                for ci_method in ("normal", "hksj"):
                    if model == "fixed" and ci_method == "hksj":
                        continue
                    script = reproduction.render_script(measure, model, ci_method, 4)
                    code, output = self._parse(script, tmp_path)
                    assert code == 0 and "PARSE_OK" in output, (
                        f"{measure}/{model}/{ci_method} failed to parse:\n{output[-800:]}")
