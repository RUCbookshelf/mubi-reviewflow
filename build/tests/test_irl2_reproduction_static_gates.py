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
import hashlib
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

#: Registered sha256 of the **pre-render** template body, keyed by the script
#: version key. The template body is the contract behind the version key:
#: editing the body requires introducing a new version key (see the comment
#: above ``SCRIPT_VERSION`` in ``coscreen/reproduction.py``) and registering
#: the new body hash here. Changing a template body without bumping the key,
#: or bumping the key without registering its body hash, turns this gate red.
#: The pre-render body is pinned because rendered scripts differ per enum
#: combination and cannot be mapped 1:1 to a version key.
_TEMPLATE_BODY_SHA256_BY_VERSION = {
    # The key is a literal on purpose: it must NOT follow SCRIPT_VERSION
    # automatically, so bumping the version key without registering the new
    # key's body hash here is caught.
    "reviewflow.reproduction.r.v2": "ccf50827aaf9195cbc2f337f512710093813ac486f291b34b170d9a80b6ec223",
}

#: Same pinning for the rebuild template: ``REBUILD_SCRIPT_VERSION`` is the key
#: that ``render_rebuild_script`` substitutes into ``__REBUILD_VERSION__``, so
#: its template body is pinned the same way.
_REBUILD_TEMPLATE_BODY_SHA256 = "900865f508dc99a418358960533c0d0032b7bc1f965389d2916d937ffec6b209"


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

    def test_dl_tau2_is_computed_by_the_script_and_metafor_kept_as_reference(self):
        """DL 的 τ² 由脚本内的闭式计算；metafor 的同一估计量只留在参考列。

        metafor 从投影矩阵 W − WX(X'WX)⁻¹X'W 的迹取 C，一项权重占绝对优势时
        矩阵元素是两个近乎相等的数之差，τ² 随之漂移。渲染后的脚本必须在 DL
        分支内给出自己的 τ²（不再从 ``fit$tau2`` 取），参考列继续读 metafor。
        """
        script = reproduction.render_script("MD", "random", "normal", 4)
        label = 'tau2_method <- "reviewflow_dl_closed_form"'
        assert label in script
        # 标签位于 DL 分支内：从最后一个 DL 守卫到标签之间是闭式本体，不读 fit$tau2。
        guard = script.rindex('if (model_code == "DL") {')
        body = script[guard:script.index(label)]
        assert "max(0, (q_value - df) / c_value)" in body
        assert "fit$tau2" not in body
        assert 'add_row("tau2", tau2, tau2_method, as.numeric(fit$tau2), "metafor",' in script
        # 其它估计量的方法标签不变。
        assert 'tau2_method <- "reviewflow_pm_equation"' in script

    def test_bundle_paths_are_fixed_names(self):
        allowed = {"README.md", "manifest.json", "analysis_input.csv",
                   "source_inputs.csv", "data_dictionary.csv", "selection.csv",
                   "specification.json", "pilot_result.json", "run_analysis.R",
                   "rebuild_effects.R", "model_inputs.json", "run_complex_analysis.R"}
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

    def test_template_body_sha256_is_pinned_per_version_key(self):
        """Pin the pre-render ``run_analysis.R`` body to the version key.

        Purpose: editing the template body without bumping ``SCRIPT_VERSION``
        (and registering the new body hash in
        ``_TEMPLATE_BODY_SHA256_BY_VERSION``) must turn this gate red, so the
        version key always identifies the exact template bytes that a
        reproduction bundle ships.
        """
        assert reproduction.SCRIPT_VERSION in _TEMPLATE_BODY_SHA256_BY_VERSION, (
            "no template body sha256 registered for the current script "
            "version key; bumping the key requires registering its template "
            "body hash in _TEMPLATE_BODY_SHA256_BY_VERSION")
        for version, expected in _TEMPLATE_BODY_SHA256_BY_VERSION.items():
            body = reproduction.SCRIPT_TEMPLATES[version]
            digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
            assert digest == expected, version

    def test_rebuild_template_body_sha256_is_pinned_to_rebuild_version(self):
        """Pin the pre-render ``rebuild_effects.R`` body to its version key.

        Same contract as the main template: the body is the byte-level meaning
        of ``REBUILD_SCRIPT_VERSION``; editing it without introducing a new
        rebuild version key must turn this gate red. The body is taken from
        the source literal with the same slicing as
        ``test_rebuild_template_has_no_free_text_channel``.
        """
        source = REPRO.read_text(encoding="utf-8")
        marker = "_REBUILD_TEMPLATE = r'''"
        start = source.index(marker) + len(marker)
        end = source.index("'''\n\n\ndef render_rebuild_script")
        body = source[start:end]
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        assert digest == _REBUILD_TEMPLATE_BODY_SHA256, reproduction.REBUILD_SCRIPT_VERSION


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
        """已晋升 profile 必须带形状、script/R/metafor 版本、容差档与证据引用。

        条目形状：前 7 项是匹配键 ``(algorithm, measure, model, ci_method,
        script_version, zero_cell_correction, smd_j)``，后 5 项是
        ``(r_version, metafor_version, tolerance_profile, evidence_ref,
        max_relative_difference)``（D2-24：键不得粗于证据形状）。
        """
        source = REPRO.read_text(encoding="utf-8")
        assert "VERIFIED_PROFILES: tuple[tuple[str, ...], ...] = (" in source
        for entry in reproduction.VERIFIED_PROFILES:
            assert len(entry) == 12, entry
            assert entry[0] == reproduction.PHASE1_ALGORITHM, entry
            assert entry[1] in reproduction.PHASE1_MEASURES, entry
            assert entry[2] in reproduction.PHASE1_MODELS, entry
            assert entry[3] in reproduction.PHASE1_CI_METHODS, entry
            assert entry[4] == reproduction.SCRIPT_VERSION, entry
            assert entry[5] in {"none", "0.5", "n/a", "mixed"}, entry
            assert entry[6] in {"exact_gamma_ratio",
                                "approximate_1_minus_3_over_4df_minus_1",
                                "reported_g_no_recorrection", "none", "n/a",
                                "mixed"}, entry
            if entry[1] == "SMD":
                assert entry[6] not in {"n/a", "none", "reported_g_no_recorrection",
                                        "mixed"}, entry
            else:
                assert entry[6] == "n/a", entry
            if entry[1] in {"OR", "RR"}:
                assert entry[5] in {"none", "0.5"}, entry
            else:
                assert entry[5] == "n/a", entry
            assert entry[7] and entry[8] and entry[9], entry
            assert entry[10].endswith(".json"), entry
            float(entry[11])
        # 每条 profile 的证据文件必须存在（晋级引用可追）。
        for entry in reproduction.VERIFIED_PROFILES:
            assert (REPO / entry[10]).is_file(), entry[10]


class TestToleranceSingleSource:
    """主控 D2-26：R 侧与 Python 侧不得各存一张容差表。

    包内 ``run_analysis.R`` 的 ``comparison.csv`` 门槛以前是 R 模板里的本地
    常量（PM/REML 的 PI 用 ``max(1e-6, 1e-5)``），Python 侧另一张表写 1e-6，
    同一 item 两张门槛不一致。现在模板只留 ``__TOLERANCE_BLOCK__`` 占位符，
    渲染时从 ``reproduction_compare.TOLERANCE_PROFILES`` 生成。
    """

    def test_template_has_no_local_tolerance_constants(self):
        source = REPRO.read_text(encoding="utf-8")
        start = source.index("_R_TEMPLATE = r'''")
        end = source.index("'''\n\n\nSCRIPT_TEMPLATES")
        template = source[start:end]
        assert "__TOLERANCE_BLOCK__" in template
        # R 模板里不得再出现独立的比较门槛常量。
        for literal in ("tolerance_unstable", "tolerance_ci", "tolerance_pi"):
            assert literal not in template, literal
        import re as _re

        # 只检查 comparison 段：数值迭代容差（threshold/tol）不属于比较门槛。
        comparison_start = template.index("__TOLERANCE_BLOCK__")
        comparison_end = template.index("digest_lines <- character(0)")
        comparison = template[comparison_start:comparison_end]
        numeric = _re.findall(r"1e-[0-9]+", comparison)
        assert numeric == [], numeric

    def test_rendered_tolerance_matches_python_table(self):
        from coscreen.reproduction_compare import TOLERANCE_PROFILES, profile_for

        for model in ("fixed", "random", "random_pm", "random_reml"):
            for ci in ("normal", "hksj"):
                script = reproduction.render_script("MD", model, ci, 5)
                for item in ("pooled", "ci_low", "ci_high", "tau2", "q", "i2_percent",
                             "pi_low", "pi_high"):
                    profile = profile_for(item, model, ci)
                    tolerance = TOLERANCE_PROFILES[profile]
                    assert f"{item} = {tolerance['abs']!r}" in script, (model, ci, item)
                    assert f"{item} = {tolerance['rel']!r}" in script, (model, ci, item)
                    assert f'{item} = "{profile}"' in script, (model, ci, item)

    def test_pm_and_reml_prediction_interval_inherit_estimator_root(self):
        """PM/REML 的 PI 用估计器根档（不再是只有 4% 余量的 1e-6）。"""
        from coscreen.reproduction_compare import profile_for

        for model in ("random_pm", "random_reml"):
            for ci in ("normal", "hksj"):
                assert profile_for("pi_low", model, ci) == "estimator_root"
                assert profile_for("pi_high", model, ci) == "estimator_root"
        for model in ("fixed", "random"):
            assert profile_for("pi_low", model, "normal") == "prediction_interval"

    def test_python_compare_results_uses_same_profile_for_pi(self):
        """Python 比较器对 PI 的分档与 R 侧同源（旧代码硬写 prediction_interval）。"""
        from coscreen import reproduction_compare as compare

        pilot = {"reviewflow_result": {
            "pooled_analysis": 0.5, "ci_analysis_low": 0.2, "ci_analysis_high": 0.8,
            "tau2": 0.15, "q": 10.0, "q_df": 5, "q_p": 0.07, "i2_percent": 50.0,
            "prediction_interval_analysis_95": [0.0, 1.0], "n_studies": 6}}
        text = ("item,value_analysis,value_display,method,r_reference_analysis,"
                "r_reference_display,r_reference_method,notes\n"
                f"pi_low,{0.0!r},,m,,,,\npi_high,{1.0!r},,m,,,,\n")
        rows = {row["item"]: row for row in compare.compare_results(
            pilot, text, model="random_pm", ci_method="normal")}
        assert rows["pi_low"]["tolerance_profile"] == "estimator_root"
        assert rows["pi_low"]["tolerance_rel"] == 1e-5


class TestPMPredictionIntervalMargin:
    """PM 的 PI 不再依赖 1e-6 的窄余量（实测最坏 9.6e-7，只差 4%）。"""

    def test_pm_normal_prediction_interval_has_wide_margin(self):
        import json

        evidence = (REPO / "build" / "tests" / "fixtures" / "irl2" / "r-evidence"
                    / "pm-normal.json")
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        items = {row["item"]: row for row in payload["items"]}
        for item in ("pi_low", "pi_high"):
            row = items[item]
            assert row["tolerance_profile"] == "estimator_root", item
            # 余量 = 门槛 / 实测；放宽后必须 >= 10x（此前 1e-6 / 9.6e-7 = 1.04x）。
            margin = row["tolerance_rel"] / row["rel_diff"]
            assert margin >= 10, (item, margin, row["rel_diff"])


def _find_rscript() -> str | None:
    """按 DESIGN §4.4.3 的发现顺序定位 Rscript，不在测试里写死私人路径。"""
    import os
    import shutil

    configured = os.environ.get("REVIEWFLOW_RSCRIPT")
    if configured is not None:
        return configured if configured and Path(configured).is_file() else None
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
