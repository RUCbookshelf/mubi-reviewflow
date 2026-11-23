"""检索式语法校验的最小适配层（任务 3 / IRL-3，M3；主控裁定 D3-7）。

为什么不用 ``search-query``：侦察实测（设计 §7.1）该包适合做 lint，但**不适合**
产出跨库草案——``NEAR/3`` 转译丢距离、``2020:2023[dp]`` 被截成单年、MeSH→WoS
抛错，且都是静默语义丢失。首期按 D3-7 采用零第三方依赖的自有实现，能力位如实
标注 ``full_parse: False`` 与 ``parser_backend: "builtin"``，只做**符号级**检查，
绝不假装理解完整语法树。

方言与能力（诚实口径）：

============  ============================================================
方言          本模块能做的检查
============  ============================================================
``pubmed``    括号/引号/布尔、字段标签、邻近（``[tiab:~3]``）、截词、未映射语义
``wos``       括号/引号/布尔、``TS=`` 等前缀字段、``NEAR/N`` 邻近、截词
``eric``      括号/引号/布尔、``title:`` 等前缀字段、截词
``ebscohost`` 括号/引号/布尔、``TI``/``AB`` 等前缀字段、``N3`` 邻近、截词
============  ============================================================

跨库草案只在**既有转译器真正支持**的组合上产出：PubMed → WoS / ERIC（复用
``coscreen.search_strategy.translate_pubmed_query``）。其余组合一律
``translated_draft: null`` + ``translation_unsupported`` 提示人工处理，不自行
发明转译规则。

硬约束：

- 纯函数、零 IO、零第三方依赖；同一输入同一输出。
- ``original_query`` 永远原样回传（不 strip、不改写）。
- 每条 issue 都带 1 起的 ``line`` / ``column``（及 ``end_line`` /
  ``end_column``、``line_text``、``suggestion``、``manual_action``）。
- 只有 ``supported`` 且无 ``severity == "error"`` 的 issue 时才给草案；草案
  必带 ``degraded`` 与 ``warnings``（人工复核点）。
"""

from __future__ import annotations

import re
from typing import Any

from coscreen import search_strategy as _core

__all__ = [
    "COMMON_CHECKS", "DIALECTS", "DIALECT_CHECKS", "LINT_CONTRACT_VERSION",
    "TRANSLATE_TARGETS", "capability_entry", "lint_query",
]

#: 本模块契约版本（能力位里的 ``lint.contract_version``）。
LINT_CONTRACT_VERSION = 1

#: 支持校验的方言（未知方言由 API 层 400 ``dialect_invalid``）。
DIALECTS = ("pubmed", "wos", "eric", "ebscohost")

#: 所有方言都做的检查。
COMMON_CHECKS = ("parentheses", "quotes", "boolean")

#: 逐方言实际支持的检查（能力位直接公布这张表，不再写「全支持」）。
DIALECT_CHECKS: dict[str, tuple[str, ...]] = {
    "pubmed": COMMON_CHECKS + ("fields", "proximity", "truncation", "unmapped"),
    "wos": COMMON_CHECKS + ("fields", "proximity", "truncation"),
    "eric": COMMON_CHECKS + ("fields", "truncation"),
    "ebscohost": COMMON_CHECKS + ("fields", "proximity", "truncation"),
}

#: 草案只在这些 (源, 目标) 组合上由既有转译器产出。
TRANSLATE_TARGETS: dict[str, tuple[str, ...]] = {
    "pubmed": ("wos", "eric"),
    "wos": (),
    "eric": (),
    "ebscohost": (),
}

#: WoS 前缀字段（``TS=`` 形态）。
_WOS_FIELDS = frozenset({
    "TS", "TI", "AB", "AU", "AI", "SO", "PY", "DT", "LA", "WC", "SU", "OG",
    "AD", "IS", "VL", "BP", "EP", "DO", "UT", "ID", "AK", "CF", "ED",
})
#: ERIC 前缀字段（``title:`` 形态）。
_ERIC_FIELDS = frozenset({
    "title", "description", "author", "subject", "source", "pubdate",
    "publicationtype", "publicationdate", "keyword", "abstract",
})
#: EBSCOhost 前缀字段（``TI``/``AB`` 形态）。
_EBSCO_FIELDS = frozenset({
    "TI", "AB", "TX", "AU", "SU", "SO", "LA", "KW", "DE", "MH", "PT", "IS",
    "AN", "IB", "JN", "PY", "GE", "PE", "RX",
})

#: 方言里的布尔/邻近算符（按方言区分）。
_PUBMED_OPS = frozenset({"AND", "OR", "NOT"})
_WOS_OPS = frozenset({"AND", "OR", "NOT", "SAME", "NEAR"})
_EBSCO_OPS = frozenset({"AND", "OR", "NOT"})

_TOKEN_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\(|\)|[^\s()]+')
_PUBMED_FIELD_RE = re.compile(r"^([^\[\]]*)\[([^\[\]]*)\]\s*$")
_PUBMED_PROXIMITY_FIELD_RE = re.compile(r"^([^\[\]]*)\[([^\[\]]]*):~(\d+)\]\s*$")
_WOS_FIELD_RE = re.compile(r"^([A-Z]{2,3})\s*=")
_WOS_NEAR_RE = re.compile(r"\bNEAR/(\d+)\b")
_EBSCO_NEAR_RE = re.compile(r"(?:^|\s)N(\d+)(?:\s|$)")
_ERIC_FIELD_RE = re.compile(r"^([A-Za-z]+)\s*:")
_EBSCO_FIELD_RE = re.compile(r"(?<![A-Za-z])([A-Z]{2})\s+")
_PUBMED_TAG_IN_TEXT_RE = re.compile(r"\[[^\[\]]{1,40}\]")
_WOS_PREFIX_IN_TEXT_RE = re.compile(r"\b([A-Z]{2,3})\s*=")
_ERIC_PREFIX_IN_TEXT_RE = re.compile(r"\b([A-Za-z]{4,})\s*:")
_TRUNCATION_RE = re.compile(r"[A-Za-z0-9]" + re.escape("*"))


def capability_entry(dialect: str) -> dict[str, Any]:
    """能力位里单个方言条目（如实公布检查项与转译上限）。"""
    checks = list(DIALECT_CHECKS.get(dialect, ()))
    targets = list(TRANSLATE_TARGETS.get(dialect, ()))
    limits: list[str] = []
    if dialect == "pubmed":
        limits = ["[dp] 单年透传、区间转连字符；带月/日形态降级",
                  "MeSH → WoS 无同义字段（按 TS= 降级）",
                  "邻近 [field:~N] 无法保留距离——不产出草案"]
    elif dialect == "wos":
        limits = ["NEAR/N 在 PubMed/ERIC 无等价语法——不产出草案"]
    elif dialect == "eric":
        limits = ["无邻近算符；截词语义与 PubMed 不同"]
    else:
        limits = ["仅字段级与布尔检查；无邻近等价输出"]
    return {
        "dialect": dialect,
        "lint": {"full_parse": False, "checks": checks,
                 "contract_version": LINT_CONTRACT_VERSION},
        "translate_to": targets,
        "translate_limits": limits,
        # D3-17：全角括号 ``（）`` 按括号等效处理（不再静默当普通词元）。
        "limits": {
            "fullwidth_parentheses": "equivalent",
            "scope": "符号级检查（无完整语法树）",
        },
    }


# ---------------------------------------------------------------------------
# 位置换算与片段
# ---------------------------------------------------------------------------

def _line_col(text: str, offset: int) -> tuple[int, int]:
    """字符偏移 → 1 起的 ``(line, column)``（偏移超界时收敛到文本末尾）。"""
    offset = max(0, min(int(offset), len(text)))
    line = text.count("\n", 0, offset) + 1
    line_start = text.rfind("\n", 0, offset) + 1
    return line, offset - line_start + 1


def _line_text(text: str, offset: int) -> str:
    start = text.rfind("\n", 0, max(0, min(offset, len(text)))) + 1
    end = text.find("\n", max(0, min(offset, len(text))))
    if end < 0:
        end = len(text)
    snippet = text[start:end]
    if len(snippet) > 200:
        snippet = snippet[:200]
    return snippet


def _issue(text: str, code: str, severity: str, offset: int, *,
           end_offset: int | None = None, suggestion: str = "",
           manual_action: str = "", **params: Any) -> dict[str, Any]:
    line, column = _line_col(text, offset)
    if end_offset is None:
        end_offset = offset + 1
    end_line, end_column = _line_col(text, end_offset)
    return {
        "code": code,
        "severity": severity,
        "line": line,
        "column": column,
        "end_line": end_line,
        "end_column": end_column,
        "line_text": _line_text(text, offset),
        "suggestion": suggestion,
        "manual_action": manual_action,
        "params": params,
    }


#: 全角括号 → 半角（D3-17：中文输入法常用 ``（）``，按括号等效处理）。
_FULLWIDTH_PARENS = str.maketrans({"\uff08": "(", "\uff09": ")"})


def _paren_equivalent(text: str) -> str:
    """把全角括号换成半角再参与括号类检查（长度不变，偏移可直接映射）。"""
    return text.translate(_FULLWIDTH_PARENS)


def _quoted_mask(text: str) -> list[bool]:
    """每个字符是否位于双引号内（含引号本身）。"""
    mask = [False] * len(text)
    inside = False
    for index, char in enumerate(text):
        mask[index] = inside or char == '"'
        if char == '"':
            inside = not inside
    return mask


# ---------------------------------------------------------------------------
# 单项检查
# ---------------------------------------------------------------------------

def _check_parentheses(text: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    stack: list[int] = []
    # 全角括号按半角等效处理（D3-17）；``translate`` 不改长度，偏移仍指向原文。
    normalized = _paren_equivalent(text)
    mask = _quoted_mask(normalized)
    for index, char in enumerate(normalized):
        if mask[index] and char != '"':
            continue
        if char == "(":
            stack.append(index)
        elif char == ")":
            if stack:
                stack.pop()
            else:
                issues.append(_issue(
                    text, "unbalanced_parentheses", "error", index,
                    suggestion="删除多余的右括号，或在前面补一个左括号",
                    manual_action="补齐成对的括号后重新校验"))
    for offset in stack:
        issues.append(_issue(
            text, "unbalanced_parentheses", "error", offset,
            suggestion="补一个右括号闭合此分组",
            manual_action="补齐成对的括号后重新校验"))
    return issues


def _check_quotes(text: str) -> list[dict[str, Any]]:
    """未闭合的双引号（PubMed 短语定界；单引号是普通字符）。"""
    escape_next = False
    opened: int | None = None
    for index, char in enumerate(text):
        if escape_next:
            escape_next = False
            continue
        if char == "\\":
            escape_next = True
            continue
        if char == '"':
            opened = None if opened is not None else index
    if opened is None:
        return []
    return [_issue(text, "unbalanced_quotes", "error", opened,
                   end_offset=len(text),
                   suggestion="补一个闭引号，或删掉多余的引号",
                   manual_action="确认这是短语检索还是普通词条")]


def _dialect_operators(dialect: str) -> frozenset[str]:
    if dialect == "wos":
        return _WOS_OPS
    if dialect == "ebscohost":
        return _EBSCO_OPS
    return _PUBMED_OPS


def _is_operator(token: str, dialect: str) -> bool:
    upper = token.upper()
    if upper in _dialect_operators(dialect):
        return True
    if dialect == "wos" and _WOS_NEAR_RE.fullmatch(token):
        return True
    if dialect == "ebscohost" and re.fullmatch(r"N\d+", token, re.IGNORECASE):
        return True
    return False


def _tokens(text: str) -> list[tuple[str, str, int]]:
    """粗粒度词元 ``(kind, token, offset)``：``lparen``/``rparen``/``term``。

    引号短语是一个词元（原有引号），字段标签 ``[..]`` 紧随词条时为独立词元，
    由调用方自行决定是否并入前一操作数。扫描前把全角括号等效为半角
    （D3-17；长度不变，偏移仍指向原文）。
    """
    tokens: list[tuple[str, str, int]] = []
    for match in _TOKEN_RE.finditer(_paren_equivalent(text)):
        token = match.group(0)
        if token == "(":
            tokens.append(("lparen", token, match.start()))
        elif token == ")":
            tokens.append(("rparen", token, match.start()))
        else:
            tokens.append(("term", token, match.start()))
    return tokens


def _is_field_tag(token: str) -> bool:
    """``[tiab]`` / ``[Title/Abstract:~3]`` 这类独立标签词元。"""
    return token.startswith("[") and token.endswith("]") and len(token) > 2


def _check_boolean(text: str, dialect: str) -> list[dict[str, Any]]:
    """空操作数 / 悬空运算符 / 空括号（状态机，容忍 PubMed 的隐式 AND）。

    字段标签 ``[tiab]`` 是**前一个操作数的限定词**，不算独立操作数；它若
    出现在缺少操作数的位置（如 ``AND [tiab]``）才是 ``empty_operand``。
    """
    issues: list[dict[str, Any]] = []
    expect_operand = True
    last_operator: tuple[str, int] | None = None
    for kind, token, offset in _tokens(text):
        if kind == "lparen":
            expect_operand = True
            continue
        if kind == "rparen":
            if expect_operand:
                issues.append(_issue(
                    text, "empty_operand", "error", offset,
                    end_offset=offset + 1,
                    suggestion="右括号前缺少操作数",
                    manual_action="补全该分组的最后一个词条"))
            expect_operand = False
            continue
        if _is_field_tag(token):
            if expect_operand:
                issues.append(_issue(
                    text, "empty_operand", "error", offset,
                    end_offset=offset + len(token),
                    suggestion="字段标签前缺少检索词",
                    manual_action="在标签前补词条"))
            continue  # 标签只限定前一个操作数，不改变操作数状态
        if _is_operator(token, dialect):
            if expect_operand:
                if last_operator is None and token.upper() == "NOT":
                    issues.append(_issue(
                        text, "unary_operator_invalid", "error", offset,
                        end_offset=offset + len(token),
                        suggestion="NOT 只能出现在两个操作数之间",
                        manual_action="改写成 A NOT B（或 NOT 一个完整分组）"))
                else:
                    issues.append(_issue(
                        text, "dangling_operator", "error", offset,
                        end_offset=offset + len(token),
                        suggestion="运算符前缺少操作数；补一个词条或删掉该运算符",
                        manual_action="检查是否漏写了一个检索词"))
            expect_operand = True
            last_operator = (token, offset)
            continue
        # 普通词条
        if (token.startswith('"') and token.endswith('"')
                and len(token) >= 2 and not token[1:-1].strip()):
            issues.append(_issue(
                text, "empty_operand", "error", offset,
                end_offset=offset + len(token),
                suggestion="空引号不是有效词条；填入短语内容",
                manual_action="补全短语"))
        expect_operand = False
    if expect_operand and last_operator is not None:
        issues.append(_issue(
            text, "dangling_operator", "error", last_operator[1],
            end_offset=last_operator[1] + len(last_operator[0]),
            suggestion="检索式以运算符结尾；补一个词条或删掉该运算符",
            manual_action="补全最后一个操作数"))
    for match in re.finditer(r"\(\s*\)", text):
        issues.append(_issue(
            text, "empty_operand", "error", match.start(),
            end_offset=match.end(),
            suggestion="空括号不是有效分组；填入内容或删掉",
            manual_action="补全分组内容"))
    return issues


def _pubmed_field_issues(text: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    mask = _quoted_mask(text)
    for match in _PUBMED_TAG_IN_TEXT_RE.finditer(text):
        if mask[match.start()]:
            continue
        inner = match.group(0)[1:-1]
        if ":" in inner and inner.split(":", 1)[1].startswith("~"):
            continue  # 邻近标签由 _check_proximity 负责
        normalized = _core._normalize_field(inner)
        if normalized is not None:
            continue
        if re.sub(r"[\s_/\-]+", "", inner).casefold() in _core._UNMAPPED_FIELDS:
            issues.append(_issue(
                text, "field_unmapped_semantics", "warning", match.start(),
                end_offset=match.end(),
                suggestion="该字段在 PubMed 存在，但跨库转译会按自由词降级",
                manual_action="确认目标库是否有等价字段；必要时人工改写",
                field=inner))
            continue
        issues.append(_issue(
            text, "field_unsupported", "error", match.start(),
            end_offset=match.end(),
            suggestion="PubMed 无此字段标签；检查拼写（如 tiab/ti/ab/au/mh/ta/dp/pt）",
            manual_action="改成受支持字段或按自由词检索",
            field=inner))
    return issues


def _check_fields(text: str, dialect: str) -> list[dict[str, Any]]:
    if dialect == "pubmed":
        return _pubmed_field_issues(text)
    issues: list[dict[str, Any]] = []
    mask = _quoted_mask(text)
    if dialect == "wos":
        for match in _WOS_PREFIX_IN_TEXT_RE.finditer(text):
            if mask[match.start()]:
                continue
            field = match.group(1)
            if field not in _WOS_FIELDS:
                issues.append(_issue(
                    text, "field_unsupported", "error", match.start(),
                    end_offset=match.end(),
                    suggestion="WoS 字段前缀不支持；检查是否为 TS/TI/AB/AU/SO/PY/DT",
                    manual_action="改用受支持的 WoS 字段前缀",
                    field=field))
        return issues
    if dialect == "eric":
        for match in _ERIC_PREFIX_IN_TEXT_RE.finditer(text):
            if mask[match.start()]:
                continue
            field = match.group(1)
            if field.casefold() not in _ERIC_FIELDS:
                issues.append(_issue(
                    text, "field_unsupported", "error", match.start(),
                    end_offset=match.end(),
                    suggestion="ERIC 不支持该字段前缀；检查 title/description/"
                               "author/subject/source/pubdate/publicationtype",
                    manual_action="改用受支持的 ERIC 字段前缀",
                    field=field))
        return issues
    # ebscohost：`TI cancer` 形态；布尔/邻近算符不是字段前缀。
    operators = _dialect_operators("ebscohost")
    for match in _EBSCO_FIELD_RE.finditer(text):
        if mask[match.start()]:
            continue
        field = match.group(1).upper()
        if field in operators or re.fullmatch(r"N\d+", field):
            continue
        if field not in _EBSCO_FIELDS:
            issues.append(_issue(
                text, "field_unsupported", "error", match.start(),
                end_offset=match.end(),
                suggestion="EBSCOhost 不支持该字段前缀；检查 TI/AB/TX/AU/SU/SO/LA/KW/DE/MH/PT",
                manual_action="改用受支持的 EBSCOhost 字段前缀",
                field=field))
    return issues


def _check_mixed_dialect(text: str, dialect: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    mask = _quoted_mask(text)
    if dialect == "pubmed":
        for match in _WOS_PREFIX_IN_TEXT_RE.finditer(text):
            if mask[match.start()]:
                continue
            issues.append(_issue(
                text, "mixed_dialect_syntax", "error", match.start(),
                end_offset=match.end(),
                suggestion="PubMed 不支持 TS=/TI= 前缀写法；改用 [tiab] 等标签",
                manual_action="把 WoS 前缀改写成 PubMed 字段标签",
                found=match.group(0).strip()))
    elif dialect in ("wos", "eric", "ebscohost"):
        for match in _PUBMED_TAG_IN_TEXT_RE.finditer(text):
            if mask[match.start()]:
                continue
            inner = match.group(0)[1:-1]
            if ":" in inner and inner.split(":", 1)[1].startswith("~"):
                issues.append(_issue(
                    text, "mixed_dialect_syntax", "error", match.start(),
                    end_offset=match.end(),
                    suggestion="目标方言不支持 PubMed 的 [字段:~N] 邻近标签",
                    manual_action="改用该库自己的邻近算符并人工核对距离",
                    found=match.group(0)))
                continue
            issues.append(_issue(
                text, "mixed_dialect_syntax", "error", match.start(),
                end_offset=match.end(),
                suggestion="混入了 PubMed 字段标签；该方言使用自己的前缀/标签",
                manual_action="按目标方言改写字段限定",
                found=match.group(0)))
    return issues


def _proximity_matches(text: str, dialect: str) -> list[tuple[int, int, str]]:
    """返回 ``(start, end, 原文)``；只认该方言自己的邻近语法。"""
    mask = _quoted_mask(text)
    found: list[tuple[int, int, str]] = []
    if dialect == "pubmed":
        for match in re.finditer(r"\[[^\[\]]*:~(\d+)\]", text):
            if mask[match.start()]:
                continue
            found.append((match.start(), match.end(), match.group(0)))
    elif dialect == "wos":
        for match in _WOS_NEAR_RE.finditer(text):
            if mask[match.start()]:
                continue
            found.append((match.start(), match.end(), match.group(0)))
    elif dialect == "ebscohost":
        for match in _EBSCO_NEAR_RE.finditer(text):
            if mask[match.start()]:
                continue
            value = match.group(0).strip()
            found.append((match.start(), match.end(), value))
    return found


def _check_proximity(text: str, dialect: str,
                     target: str | None) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for start, end, raw in _proximity_matches(text, dialect):
        if target and target != dialect:
            issues.append(_issue(
                text, "proximity_not_equivalent", "error", start,
                end_offset=end,
                suggestion="目标库没有与源库等价的邻近语法；距离与词序会改变",
                manual_action="人工确认邻近距离，或在目标库用原生邻近算符重写",
                dialect=dialect, target_dialect=target, found=raw))
        else:
            issues.append(_issue(
                text, "proximity_check_required", "warning", start,
                end_offset=end,
                suggestion="邻近距离在跨库转译中通常无法保留，请人工复核",
                manual_action="若需跨库执行，人工核对邻近距离",
                dialect=dialect, found=raw))
    return issues


def _check_truncation(text: str, dialect: str,
                      target: str | None) -> list[dict[str, Any]]:
    if not _TRUNCATION_RE.search(text):
        return []
    if not target or target == dialect:
        return []
    match = _TRUNCATION_RE.search(text)
    return [_issue(
        text, "truncation_check_required", "warning", match.start(),
        end_offset=match.end(),
        suggestion="各库截词语义不同（是否含词形/短语、最少字符数）；请人工核对",
        manual_action="在目标库实测截词命中范围",
        dialect=dialect, target_dialect=target)]


# ---------------------------------------------------------------------------
# 草案（复用既有转译器，绝不自行发明规则）
# ---------------------------------------------------------------------------

_WARNING_CODES = {
    "search_strategy.field_unmapped": ("field_unmapped_semantics", "warning"),
    "search_strategy.mesh_unmapped": ("mesh_unmapped_semantics", "warning"),
    "search_strategy.field_value_unmapped": ("field_value_unmapped", "warning"),
    "search_strategy.implicit_phrase_ambiguous": (
        "implicit_phrase_ambiguous", "warning"),
    "search_strategy.field_tag_malformed": ("field_tag_malformed", "warning"),
    "search_strategy.query_unbalanced": ("unbalanced_parentheses", "error"),
    "search_strategy.query_incomplete": ("query_incomplete", "error"),
}


#: 派生警告码 → 源文本里的定位线索（字段标签/取值形态）。转译器对
#: ``mesh_unmapped`` 只带 ``database``，必须按 ``[mh]``/``mesh`` 反查原文。
_WARNING_LOCATORS: dict[str, tuple[str, ...]] = {
    "mesh_unmapped_semantics": ("[mh]", "[mesh]", "[Mesh]", "mesh:"),
    "field_unmapped_semantics": (),
    "field_value_unmapped": (),
    "implicit_phrase_ambiguous": (),
    "field_tag_malformed": (),
}


def _warning_offset(text: str, code: str, params: dict) -> int:
    """转译器派生警告在**源文本**里的真实偏移（T3-C 整改 F4）。

    优先按字段标签定位（``[mh]`` / ``[tiab]`` 等），其次按值定位（``[dp]``
    的年份等）；都找不到才退回 0（行 1 列 1），此时 issue 仍带原始 params
    供前端定位，绝不硬编码成假的精确位置。
    """
    field = str(params.get("field") or "").strip()
    value = str(params.get("value") or "").strip()
    candidates: list[str] = []
    if field:
        candidates += [f"[{field}]", f"[{field}:", f"{field}:"]
    if value:
        candidates += [value, f"[{value}]"]
    candidates += list(_WARNING_LOCATORS.get(code, ()))
    for candidate in candidates:
        if not candidate:
            continue
        found = text.find(candidate)
        if found >= 0:
            return found
    return 0


def _translate(text: str, source: str, target: str,
               existing: list[dict[str, Any]] | None = None,
               ) -> tuple[dict[str, Any] | None, list[dict[str, Any]],
                          list[str]]:
    """调用既有转译器产出目标库草案；返回 (draft, issues, manual_points)。

    ``existing`` 是源文本级检查已报的 issue：转译器回报的同码同参警告不再
    重复报一遍（源级结果有精确行列，优先保留）。
    """
    if source != "pubmed" or target not in TRANSLATE_TARGETS.get("pubmed", ()):
        return None, [], []
    translated = _core.translate_pubmed_query(text)
    entry = next((item for item in translated["strategies"]
                  if item.get("database") == target), None)
    if entry is None:
        return None, [], []
    # 源级检查与转译器警告的「同一问题」判定：代码 + 涉及的字段/值（转译器
    # 多带 database，源级不带——按字段名归一，避免同一问题报两遍）。
    def _key(code: str, params: dict) -> tuple[str, str]:
        return (code, str(params.get("field") or params.get("database") or ""))

    seen = {_key(item["code"], item.get("params") or {})
            for item in (existing or [])}
    issues: list[dict[str, Any]] = []
    manual: list[str] = []
    for warning in entry.get("warnings") or []:
        code = str(warning.get("code") or "")
        mapped = _WARNING_CODES.get(code)
        if mapped is None:
            continue
        issue_code, severity = mapped
        params = dict(warning.get("params") or {})
        if issue_code in ("unbalanced_parentheses", "query_incomplete"):
            continue  # 已在源文本检查中给出（有位置）
        if ":~" in str(params.get("field") or ""):
            # 邻近标签被既有转译器当未映射字段降级——源级
            # proximity_not_equivalent 已给出精确位置，不再重复报。
            manual.append("proximity_not_equivalent")
            continue
        if _key(issue_code, params) in seen:
            continue  # 源级检查已报同一问题（有更精确的行列）
        # F4：按字段/取值在源文本里定位真实偏移，而不是一律 1:1。
        offset = _warning_offset(text, issue_code, params)
        issue = _issue(
            text, issue_code, severity, offset,
            suggestion="该语义在目标库没有等价表达，草案已降级保留原文片段",
            manual_action="人工核对目标库语法与检索范围")
        issue["params"] = params
        issues.append(issue)
        manual.append(issue_code)
    draft = {
        "query_text": entry.get("query_text") or "",
        "database": target,
        "supported": True,
        "degraded": bool(entry.get("degraded")),
        "warnings": [dict(item) for item in entry.get("warnings") or []],
        "manual_review": manual,
    }
    return draft, issues, manual


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def lint_query(query: object, dialect: object,
               target_dialect: object = None) -> dict[str, Any]:
    """校验一条检索式（纯函数）。

    ``dialect`` 未知 → ``ValueError``（API 层映射 400 ``dialect_invalid``）；
    ``target_dialect`` 与 ``dialect`` 相同或为空 = 纯 lint（不出草案）。
    """
    text = "" if query is None else str(query)
    source = str(dialect or "").strip().lower()
    if source not in DIALECTS:
        raise ValueError(f"unsupported dialect: {dialect}")
    target: str | None = None
    if target_dialect not in (None, ""):
        target = str(target_dialect).strip().lower()
        if target not in DIALECTS:
            raise ValueError(f"unsupported target dialect: {target_dialect}")
        if target == source:
            target = None

    issues: list[dict[str, Any]] = []
    issues += _check_parentheses(text)
    issues += _check_quotes(text)
    issues += _check_boolean(text, source)
    issues += _check_mixed_dialect(text, source)
    issues += _check_fields(text, source)
    issues += _check_proximity(text, source, target)
    issues += _check_truncation(text, source, target)

    # 草案只在无 error 时给出（设计 §7.2）；降级/警告时带人工复核点。
    fatal = any(issue["severity"] == "error" for issue in issues)
    draft: dict[str, Any] | None = None
    if target is not None:
        if target in TRANSLATE_TARGETS.get(source, ()):
            draft, draft_issues, _manual = _translate(text, source, target,
                                                      existing=issues)
            issues += draft_issues
        else:
            issues.append(_issue(
                text, "translation_unsupported", "warning", 0,
                suggestion=f"本版本不提供 {source} → {target} 的自动转译",
                manual_action="人工按目标库语法改写，或先在 PubMed 建式再转译",
                source_dialect=source, target_dialect=target))
        fatal = any(issue["severity"] == "error" for issue in issues)
        if draft is not None:
            draft["blocked"] = bool(fatal)
            if fatal:
                draft = None
    issues.sort(key=lambda item: (item["line"], item["column"], item["code"]))
    return {
        "original_query": text,
        "supported": True,
        "dialect": source,
        "target_dialect": target,
        "fatal": fatal,
        "issues": issues,
        "translated_draft": draft,
        "capabilities": {
            "full_parse": False,
            "parser_backend": "builtin",
            "contract_version": LINT_CONTRACT_VERSION,
            "checks": list(DIALECT_CHECKS.get(source, ())),
        },
    }
