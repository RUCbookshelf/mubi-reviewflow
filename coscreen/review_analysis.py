"""Study-level synthesis data and manual, result-specific bias assessments.

The imported article is a *report*. A study may have several reports, but an
analysis accepts only one selected result per study and outcome/time point.
"""

from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from coscreen.db import _add_column_if_missing, _connect
from coscreen import review_report_links as link_mod
from coscreen.measure_registry import MEASURE_REGISTRY
from coscreen.pool_compatibility import NON_DIRECTIONAL_MEASURES, require_compatible_effects

DbPath = str | Path

ROB = {
    "RoB 2": ({"randomization process", "deviations from intended interventions", "missing outcome data", "measurement of outcome", "selection of reported result"},
              {"low", "some concerns", "high"}),
    "ROBINS-I": ({"confounding", "selection of participants", "classification of interventions", "deviations from intended interventions", "missing data", "measurement of outcomes", "selection of reported result"},
                 {"low", "moderate", "serious", "critical", "no information"}),
    "QUADAS-2": ({"patient selection", "index test", "reference standard", "flow and timing",
                  "applicability: patient selection", "applicability: index test",
                  "applicability: reference standard"},
                 {"low", "high", "unclear"}),
}
RATIOS = {"RR", "OR", "HR", "RATE_RATIO"}
SINGLE_GROUP = {"MEAN", "LOGIT_PROP", "LOG_RATE", "SMCR", "SMCC"}
MEASURES = RATIOS | {"RD", "MD", "SMD", "FISHER_Z", "LOG_ROM", "PAIRED_OR", "PAIRED_RD", "PHI", "R_EQUIV_APPROX"} | SINGLE_GROUP

# L-05（review67）：逆方差权重 w=1/se² 的「平方溢出」阈值——任一 w 超过它则
# w²（以及 Σw²）超出 float64 上限。此域由 save_effect 的合法小 se（<~2.7e-78）
# 触发，字面 c=Σw−Σw²/Σw 会因 Σw²=inf 而变负，τ² 被静默钳 0。
_W_SQUARE_OVERFLOW_LIMIT = math.sqrt(sys.float_info.max)
# Below this SD, its square loses normal float precision before pooling.
_SD_SQUARE_UNDERFLOW_LIMIT = math.sqrt(sys.float_info.min)

#: 未显式给 ``links`` 元数据时的关系默认值（与旧布局读路径一致）。
_DEFAULT_LINK_DETAILS = (link_mod.DEFAULT_ROLE, link_mod.DEFAULT_LOCATOR,
                         link_mod.DEFAULT_BASIS)


def binary_effect(events_t: int, total_t: int, events_c: int, total_c: int, measure: str) -> dict:
    """Two independent arms; zero event cells require an explicit external decision."""
    if measure not in {"RR", "OR", "RD"}:
        raise ValueError("binary measure must be RR, OR or RD")
    # B08-N4: bool is an int subclass; True passed the isinstance check and was
    # pooled as 1 event. Counts must be genuine ints.
    if any(isinstance(x, bool) or not isinstance(x, int) for x in (events_t, total_t, events_c, total_c)) or \
       not (0 <= events_t <= total_t and 0 <= events_c <= total_c and total_t > 0 and total_c > 0):
        raise ValueError("events must be integers between zero and group total")
    a, b, c, d = events_t, total_t-events_t, events_c, total_c-events_c
    if measure in RATIOS and min(a, b, c, d) == 0:
        raise ValueError("zero cell: choose and document a continuity correction or another method")
    pt, pc = a/total_t, c/total_c
    if measure == "RR":
        estimate = pt/pc
        variance = 1/a - 1/total_t + 1/c - 1/total_c
    elif measure == "OR":
        estimate = a*d/(b*c)
        variance = 1/a + 1/b + 1/c + 1/d
    else:
        estimate = pt-pc
        variance = pt*(1-pt)/total_t + pc*(1-pc)/total_c
    if variance <= 0:
        raise ValueError("zero sampling variance: this result needs a different method")
    return {"measure": measure, "estimate": estimate, "se": math.sqrt(variance),
            "se_scale": "log" if measure in RATIOS else "natural"}


def continuous_effect(n_t: int, mean_t: float, sd_t: float,
                      n_c: int, mean_c: float, sd_c: float, measure: str) -> dict:
    if measure not in {"MD", "SMD"}:
        raise ValueError("continuous measure must be MD or SMD")
    # B08-N4: same bool-as-count guard for the continuous arm sizes.
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 2 for n in (n_t, n_c)) or \
       any(not math.isfinite(x) for x in (mean_t, sd_t, mean_c, sd_c)) or min(sd_t, sd_c) < 0:
        raise ValueError("each arm needs n >= 2, finite mean and nonnegative SD")
    diff = mean_t-mean_c
    # Keep the established arithmetic in the ordinary range. SMD is invariant
    # to measurement units: overflowing an intermediate pooled variance must
    # not turn a nonzero difference into a zero effect (diff / inf).
    pooled_sd = None
    try:
        if measure == "MD":
            estimate, variance = diff, sd_t**2/n_t + sd_c**2/n_c
        else:
            total = n_t+n_c
            df = total-2
            pooled_sd = math.sqrt(((n_t-1)*sd_t**2+(n_c-1)*sd_c**2)/df)
            if pooled_sd == 0 and max(sd_t, sd_c) == 0:
                raise ValueError("SMD needs a positive pooled SD")
            correction = 1-3/(4*df-1)
            d = diff/pooled_sd if pooled_sd else math.nan
            estimate = correction*d
            variance = correction**2 * (total/(n_t*n_c) + d**2/(2*total))
    except OverflowError:
        estimate, variance = math.nan, math.nan
    if measure == "SMD" and (not math.isfinite(estimate) or not math.isfinite(variance)
                              or pooled_sd is None or not math.isfinite(pooled_sd)
                              or pooled_sd == 0
                              or (sd_t < _SD_SQUARE_UNDERFLOW_LIMIT
                                  and sd_c < _SD_SQUARE_UNDERFLOW_LIMIT)):
        # Scale only in the exceptional range; the dimensionless pooled SD
        # stays in [0, 1], even if squaring the original SD over/underflows.
        sd_scale = max(sd_t, sd_c)
        if sd_scale == 0:
            raise ValueError("SMD needs a positive pooled SD")
        total = n_t + n_c
        df = total - 2
        correction = 1 - 3 / (4 * df - 1)
        scaled_pool = math.hypot((sd_t / sd_scale) * math.sqrt((n_t - 1) / df),
                                 (sd_c / sd_scale) * math.sqrt((n_c - 1) / df))
        if math.isfinite(diff):
            scaled_diff = diff / sd_scale
            # Divide first when representable (including subnormal units).
            # If d would overflow, multiplying by J first may still recover
            # a representable g. J is at most 1, so no new overflow occurs.
            corrected_diff = (correction * scaled_diff if math.isfinite(scaled_diff)
                              else (correction * diff) / sd_scale)
        else:
            corrected_diff = ((correction * mean_t) / sd_scale
                              - (correction * mean_c) / sd_scale)
        estimate = corrected_diff / scaled_pool
        se = math.hypot(correction * math.sqrt(total / (n_t * n_c)),
                        estimate / math.sqrt(2 * total))
        if not math.isfinite(estimate) or not math.isfinite(se) or se <= 0:
            raise ValueError("arm summaries are outside the finite effect/SE range")
        return {"measure": measure, "estimate": estimate, "se": se, "se_scale": "natural"}
    if measure == "MD" and (not math.isfinite(estimate) or not math.isfinite(variance)):
        raise ValueError("arm summaries are too large to represent: the effect or sampling "
                         "variance exceeds the finite range")
    if variance <= 0:
        raise ValueError("zero sampling variance: this result needs a different method")
    return {"measure": measure, "estimate": estimate, "se": math.sqrt(variance), "se_scale": "natural"}


def _linked(conn, study_id: str, source_key: str) -> None:
    if conn.execute("SELECT 1 FROM review_reports WHERE study_id=? AND zotero_key=?",
                    (study_id, source_key)).fetchone() is None:
        raise ValueError("source report must be linked to this study")


def save_study(db: DbPath, study_id: str, label: str, reports: list[str], *,
               links: list[dict] | None = None) -> None:
    """全量保存一项研究的关系（报告不在 ``reports``/``links`` 即从本研究移除）。

    ``links`` 为可选的逐关系元数据 ``{report_id, role, locator, basis}``；
    未列出的报告按旧默认值（``role='primary'``、空 locator/basis）。一份报告
    可以同时挂多项研究；从本研究移除只删 ``(study_id, zotero_key)`` 这一对，
    不影响它在其他研究下的关系。
    """
    study_id, label = study_id.strip(), label.strip()
    if not study_id or not label or not reports:
        raise ValueError("study id, label and at least one report are required")
    if len(set(reports)) != len(reports):
        raise ValueError("duplicate report key")
    details = _link_details(reports, links)
    with closing(_connect(db)) as conn:
        # D1-51：布局升级是惰性的，由写入口触发（不碰 db._connect）。
        # 失败抛出 ReviewReportsUpgradeError，绝不退回旧 SQL 继续写。
        link_mod.ensure_composite(conn, db)
        with conn:
            for key in reports:
                article = conn.execute("SELECT is_duplicate_of FROM articles WHERE zotero_key=?", (key,)).fetchone()
                if article is None or article[0] is not None:
                    raise ValueError(f"report {key} is missing or marked as duplicate")
            existing = {row[0]: (row[1], row[2], row[3]) for row in conn.execute(
                "SELECT zotero_key,role,locator,basis FROM review_reports WHERE study_id=?",
                (study_id,))}
            removed = set(existing) - set(reports)
            if links is None:
                # D1-61：省略 links = 保留已存在关系的元数据（期望值 == 存量），
                # 只同步报告集合；新挂的报告用旧默认值。显式传 links（含空表）
                # 仍按原语义：未列出的报告复位为默认值。
                desired = {key: existing[key] if key in existing else _DEFAULT_LINK_DETAILS
                           for key in reports}
            else:
                desired = {key: details.get(key, _DEFAULT_LINK_DETAILS) for key in reports}
            pending = [(key, desired[key]) for key in reports
                       if existing.get(key) != desired[key]]
            study_row = conn.execute(
                "SELECT label FROM review_studies WHERE id=?", (study_id,)).fetchone()
            renamed = study_row is None or study_row[0] != label
            if not removed and not pending and not renamed:
                # 全等保存：零写入（库文件字节不变，含 schema）。
                return
            source_tables = ["review_effects", "review_rob", "review_dta_results",
                             "review_qual_findings", "review_dose_curves"]
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_binary_arms'").fetchone():
                source_tables.append("review_binary_arms")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_network_studies'").fetchone():
                source_tables.append("review_network_studies")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_single_group_counts'").fetchone():
                source_tables.append("review_single_group_counts")
            for key in removed:
                # 表名来自模块内固定枚举 → 逐条字面量选择（标识符不拼接）。
                uses_result = False
                for table in source_tables:
                    if table == "review_effects":
                        hit = conn.execute(
                            "SELECT 1 FROM review_effects WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_rob":
                        hit = conn.execute(
                            "SELECT 1 FROM review_rob WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_dta_results":
                        hit = conn.execute(
                            "SELECT 1 FROM review_dta_results WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_qual_findings":
                        hit = conn.execute(
                            "SELECT 1 FROM review_qual_findings WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_dose_curves":
                        hit = conn.execute(
                            "SELECT 1 FROM review_dose_curves WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_binary_arms":
                        hit = conn.execute(
                            "SELECT 1 FROM review_binary_arms WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_network_studies":
                        hit = conn.execute(
                            "SELECT 1 FROM review_network_studies WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    elif table == "review_single_group_counts":
                        hit = conn.execute(
                            "SELECT 1 FROM review_single_group_counts WHERE study_id=? AND source_key=? LIMIT 1",
                            (study_id, key)).fetchone()
                    else:
                        hit = None
                    if hit is not None:
                        uses_result = True
                        break
                if uses_result:
                    raise ValueError(f"report {key} is used by an analysis result; update that source first")
            # review_studies.updated_at 已由 ensure_composite 补齐（复合布局必
            # 有该列）；此前的两列兜底分支在产品路径不可达（N-5 删除）。
            conn.execute(
                "INSERT INTO review_studies(id,label,updated_at) VALUES (?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET label=excluded.label, "
                "updated_at=excluded.updated_at",
                (study_id, label, _utc_now()))
            for key in removed:
                # 只删这一对：同一报告在别的研究下的关系保持不变。
                conn.execute("DELETE FROM review_reports WHERE study_id=? AND zotero_key=?",
                             (study_id, key))
            for key, (role, locator, basis) in pending:
                conn.execute(
                    "INSERT INTO review_reports(zotero_key,study_id,role,locator,basis,effective_version) "
                    "VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(study_id,zotero_key) DO UPDATE SET "
                    "role=excluded.role, locator=excluded.locator, basis=excluded.basis, "
                    "effective_version=CASE WHEN review_reports.role<>excluded.role "
                    "OR review_reports.locator<>excluded.locator "
                    "OR review_reports.basis<>excluded.basis "
                    "THEN review_reports.effective_version+1 ELSE review_reports.effective_version END",
                    (key, study_id, role, locator, basis, link_mod.DEFAULT_EFFECTIVE_VERSION))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _link_details(reports: list[str], links: list[dict] | None) -> dict[str, tuple[str, str, str]]:
    """校验并归一化 ``links``（未知报告/重复/非法 role 一律 ValueError）。"""
    known = set(reports)
    details: dict[str, tuple[str, str, str]] = {}
    for item in links or []:
        if not isinstance(item, dict):
            raise ValueError("link entries must be objects")
        report_id = item.get("report_id")
        if not isinstance(report_id, str) or not report_id:
            raise ValueError("link report_id is required")
        if report_id not in known:
            raise ValueError(f"link report {report_id} is not in reports")
        if report_id in details:
            raise ValueError(f"duplicate link for report {report_id}")
        role = item.get("role") or link_mod.DEFAULT_ROLE
        if role not in link_mod.LINK_ROLES:
            raise ValueError(f"link role must be one of {sorted(link_mod.LINK_ROLES)}")
        locator = item.get("locator") or ""
        basis = item.get("basis") or ""
        if not isinstance(locator, str) or not isinstance(basis, str):
            raise ValueError("link locator/basis must be strings")
        details[report_id] = (role, locator.strip(), basis.strip())
    return details


def list_studies(db: DbPath, *, include_archived: bool = True) -> list[dict]:
    """研究图：每项 ``reports[]``（在用报告）与 ``links[]``（逐关系元数据）。

    ``include_archived=False`` 时归档报告从 ``links[]`` 与 ``reports[]`` 同时
    剔除；``True`` 时 ``links[]`` 含归档项并标 ``lifecycle_state='archived'``，
    而 ``reports[]`` 始终只含在用报告（D1-46）。
    """
    with closing(_connect(db)) as conn:
        # B3a 复审 N-4：复用本函数已打开的连接读归档键，不再每次多开一个
        # 只读连接；读失败仍按 D1-32「失败即关闭」上抛 ArchiveUnavailable。
        archived = _archived_report_keys(conn)
        studies = conn.execute("SELECT id,label FROM review_studies ORDER BY id").fetchall()
        scopes = sample_scope_index(conn)["declarations"]
        grouped: dict[str, list[dict]] = {}
        for item in link_mod.links(conn):
            entry = dict(item)
            entry["lifecycle_state"] = "archived" if entry["report_id"] in archived else "live"
            sample_scope = scopes.get((entry["report_id"], entry["study_id"]))
            if sample_scope is not None:
                entry["sample_scope"] = sample_scope
            grouped.setdefault(entry["study_id"], []).append(entry)
    result = []
    for sid, label in studies:
        items = grouped.get(sid, [])
        live = [entry for entry in items if entry["lifecycle_state"] != "archived"]
        result.append({"id": sid, "label": label,
                       "reports": [entry["report_id"] for entry in live],
                       "links": items if include_archived else live})
    return result


def _archived_report_keys(conn: sqlite3.Connection) -> set[str]:
    """B2 归档投影（只调用，不改 ``review_corrections``）。

    N-4：在调用方**已打开**的连接上读（``review_corrections.
    archived_report_keys`` 对缺表给空集）；任何读错误译成
    :class:`review_corrections.ArchiveUnavailable`，遵循 D1-32「失败即
    关闭」——绝不把读失败伪装成「没有归档」。
    """
    from coscreen import review_corrections as corrections  # 延迟导入避免环

    try:
        return corrections.archived_report_keys(conn)
    except sqlite3.OperationalError as exc:
        raise corrections.ArchiveUnavailable(
            'archived report keys unreadable: %s' % exc) from exc
    except (sqlite3.Error, OSError) as exc:
        raise corrections.ArchiveUnavailable(
            'archived report keys unreadable: %s' % exc) from exc


def coding_summary(db: DbPath, dimension_id: int, kind: str = "categorical") -> dict:
    """Summarize a selected characteristic once per linked study.

    Conflicting values across a study's reports are reported, not silently picked.
    """
    if kind not in {"categorical", "numeric"}:
        raise ValueError("kind must be categorical or numeric")
    with closing(_connect(db)) as conn:
        dim = conn.execute("SELECT name,unit FROM coding_dimensions WHERE id=?", (dimension_id,)).fetchone()
        if dim is None:
            raise ValueError("dimension does not exist")
        studies = conn.execute("SELECT id FROM review_studies ORDER BY id").fetchall()
        values, missing, conflicts = [], [], []
        for (sid,) in studies:
            vals = {r[0].strip() for r in conn.execute(
                "SELECT cv.value FROM review_reports rr JOIN coding_values cv ON cv.zotero_key=rr.zotero_key "
                "WHERE rr.study_id=? AND cv.dimension_id=? AND trim(cv.value)<>''", (sid, dimension_id))}
            if len(vals) > 1:
                conflicts.append(sid)
            elif not vals:
                missing.append(sid)
            else:
                values.append((sid, vals.pop()))
    result = {"dimension": dim[0], "unit": dim[1], "kind": kind, "n_studies": len(studies),
              "n_observed": len(values), "missing_studies": missing, "conflicting_studies": conflicts}
    if kind == "categorical":
        result["counts"] = dict(sorted(Counter(v for _, v in values).items()))
        result["percentages"] = {key: count / len(values) * 100 for key, count in result["counts"].items()}
    else:
        numbers = []
        for sid, value in values:
            try:
                number = float(value)
            except ValueError as exc:
                raise ValueError(f"non-numeric value in study {sid}") from exc
            if not math.isfinite(number):
                raise ValueError(f"non-finite value in study {sid}")
            numbers.append(number)
        numbers.sort()
        result.update(n=len(numbers), mean=sum(numbers) / len(numbers) if numbers else None,
                      median=(numbers[(len(numbers)-1)//2] + numbers[len(numbers)//2]) / 2 if numbers else None,
                      minimum=numbers[0] if numbers else None, maximum=numbers[-1] if numbers else None)
        result["sd_sample"] = (math.sqrt(sum((x-result["mean"])**2 for x in numbers)/(len(numbers)-1))
                               if len(numbers) > 1 else None)
    return result


def coding_cross_tab(db: DbPath, dimension_a: int, dimension_b: int) -> dict:
    if dimension_a == dimension_b:
        raise ValueError("cross-tab needs two different dimensions")
    with closing(_connect(db)) as conn:
        names = [conn.execute("SELECT name FROM coding_dimensions WHERE id=?", (d,)).fetchone()
                 for d in (dimension_a, dimension_b)]
        if any(name is None for name in names):
            raise ValueError("dimension does not exist")
        # A study contributes once only when all linked reports agree on each selected value.
        rows = conn.execute("SELECT rr.study_id,cv.dimension_id,cv.value FROM review_reports rr "
                            "JOIN coding_values cv ON cv.zotero_key=rr.zotero_key "
                            "WHERE cv.dimension_id IN (?,?) AND trim(cv.value)<>''",
                            (dimension_a, dimension_b)).fetchall()
        groups: dict[str, dict[int, set[str]]] = {}
        for sid, dim, value in rows:
            groups.setdefault(sid, {}).setdefault(dim, set()).add(value.strip())
        counts: dict[str, dict[str, int]] = {}
        excluded = []
        studies = list_studies(db)
        for study in studies:
            sid = study["id"]
            a, b = (groups.get(sid, {}).get(d, set()) for d in (dimension_a, dimension_b))
            if len(a) != 1 or len(b) != 1:
                excluded.append(sid)
                continue
            av, bv = next(iter(a)), next(iter(b))
            counts.setdefault(av, {})[bv] = counts.setdefault(av, {}).get(bv, 0) + 1
    return {"dimensions": [names[0][0], names[1][0]], "counts": counts,
            "n_studies": len(studies), "excluded_studies": excluded}


def year_distribution(db: DbPath, dimension_id: int) -> dict:
    summary = coding_summary(db, dimension_id, "categorical")
    counts = {}
    for value, count in summary["counts"].items():
        if not (len(value) == 4 and value.isascii() and value.isdecimal()):
            raise ValueError("study-year dimension must contain four-digit years")
        counts[int(value)] = count
    return {"dimension": summary["dimension"], "counts": dict(sorted(counts.items())),
            "n_studies": summary["n_studies"], "missing_studies": summary["missing_studies"],
            "conflicting_studies": summary["conflicting_studies"]}


def _ensure_rob_locator(conn) -> None:
    _add_column_if_missing(conn, "review_rob", "source_locator",
                           "ALTER TABLE review_rob ADD COLUMN source_locator TEXT NOT NULL DEFAULT ''")


def save_rob(db: DbPath, study_id: str, outcome: str, timepoint: str, framework: str,
             reviewer: str, domains: dict, overall: str, source_key: str,
             comparison: str = "", overall_rationale: str = "", source_locator: str = "") -> None:
    if framework not in ROB:
        raise ValueError("unsupported risk-of-bias framework")
    allowed_domains, allowed_judgements = ROB[framework]
    if not all((study_id, outcome.strip(), timepoint.strip(), reviewer.strip(), domains, overall, source_key)):
        raise ValueError("all result, reviewer, judgement and source fields are required")
    if overall not in allowed_judgements:
        raise ValueError("invalid overall judgement")
    if not overall_rationale.strip():
        raise ValueError("overall rationale is required")
    for name, item in domains.items():
        if name not in allowed_domains or not isinstance(item, dict) or item.get("judgement") not in allowed_judgements:
            raise ValueError(f"invalid domain judgement: {name}")
        if not str(item.get("rationale", "")).strip():
            raise ValueError(f"domain rationale is required: {name}")
    if set(domains) != allowed_domains:
        raise ValueError("all framework domains are required for a completed assessment")
    with closing(_connect(db)) as conn, conn:
        _ensure_rob_locator(conn)
        _linked(conn, study_id, source_key)
        conn.execute("INSERT INTO review_rob "
                     "(study_id,comparison,outcome,timepoint,framework,reviewer,domains_json,overall,"
                     "overall_rationale,source_key,source_locator,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                     "ON CONFLICT(study_id,comparison,outcome,timepoint,framework,reviewer) DO UPDATE SET "
                     "domains_json=excluded.domains_json,overall=excluded.overall,overall_rationale=excluded.overall_rationale,"
                     "source_locator=CASE WHEN source_key=excluded.source_key "
                     "THEN COALESCE(NULLIF(excluded.source_locator,''),source_locator) ELSE excluded.source_locator END,"
                     "source_key=excluded.source_key,updated_at=excluded.updated_at",
                     (study_id, comparison.strip(), outcome.strip(), timepoint.strip(), framework, reviewer.strip(),
                      json.dumps(domains, ensure_ascii=False), overall, overall_rationale.strip(),
                      source_key, source_locator.strip(), datetime.now().isoformat(timespec="seconds")))


def list_rob(db: DbPath, study_id: str | None = None, outcome: str | None = None) -> list[dict]:
    clauses = []
    args = []
    if study_id is not None:
        clauses.append("study_id=?"); args.append(study_id)
    if outcome is not None:
        clauses.append("outcome=?"); args.append(outcome)
    with closing(_connect(db)) as conn, conn:
        _ensure_rob_locator(conn)
        rows = conn.execute(
            "".join((
                "SELECT study_id,comparison,outcome,timepoint,framework,reviewer,domains_json,"
                "overall,overall_rationale,source_key,source_locator,updated_at FROM review_rob WHERE 1=1",
                " AND " if clauses else "",
                " AND ".join(clauses),
                " ORDER BY study_id,comparison,outcome,timepoint,framework,reviewer",
            )),
            args,
        ).fetchall()
    keys = ("study_id", "comparison", "outcome", "timepoint", "framework", "reviewer", "domains", "overall", "overall_rationale", "source_key", "source_locator", "updated_at")
    return [dict(zip(keys, (*r[:6], json.loads(r[6]), *r[7:]))) for r in rows]


def save_effect(db: DbPath, study_id: str, comparison: str, outcome: str, timepoint: str,
                measure: str, estimate: float, se: float, source_key: str,
                input_data: dict | None = None, entry_method: str = "manual", *,
                append: bool = False, source_locator: str = "") -> int:
    if measure not in MEASURES or not all((comparison.strip(), outcome.strip(), timepoint.strip())):
        raise ValueError("measure, comparison, outcome and timepoint are required")
    if not math.isfinite(estimate) or not math.isfinite(se) or se <= 0 or (measure in RATIOS and estimate <= 0):
        raise ValueError("estimate and SE must be finite; SE and ratio estimates must be positive")
    if measure in {"LOG_RATE", "LOG_ROM", "PAIRED_OR"} and not -745 < estimate < 709:
        raise ValueError("log rate or ratio is outside the representable positive display range")
    if measure in {"PHI", "R_EQUIV_APPROX"} and not -1 < estimate < 1:
        raise ValueError("binary correlation estimate must be strictly between -1 and 1")
    if measure == "SMD":
        if input_data is None:
            input_data = {}
        elif isinstance(input_data, dict):
            input_data = dict(input_data)
        else:
            input_data = {"legacy_input_data": input_data}
        metadata = input_data.get("estimator_metadata")
        if not isinstance(metadata, dict) or not isinstance(metadata.get("estimator"), str):
            from coscreen.smd_contract import legacy_smd_metadata

            input_data["estimator_metadata"] = legacy_smd_metadata(entry_method, input_data)
    with closing(_connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        _linked(conn, study_id, source_key)
        stratum = (study_id, comparison.strip(), outcome.strip(), timepoint.strip())
        saved = conn.execute(
            "SELECT result_id,selected FROM review_effects WHERE study_id=? AND comparison=? AND outcome=? AND timepoint=?",
            stratum,
        ).fetchall()
        payload = (measure, estimate, se, source_key, json.dumps(input_data or {}, ensure_ascii=False),
                   entry_method, source_locator.strip())
        if append:
            selected = int(not saved)
            cursor = conn.execute(
                "INSERT INTO review_effects "
                "(study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,input_json,entry_method,selected,source_locator) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (*stratum, *payload[:6], selected, payload[6]),
            )
            return cursor.lastrowid
        selected_ids = [result_id for result_id, is_selected in saved if is_selected]
        if len(selected_ids) > 1:
            raise ValueError("multiple selected effects exist for this study/comparison/outcome/timepoint")
        if saved and not selected_ids:
            raise ValueError("saved result variants have no selected effect; select a result before updating")
        if selected_ids:
            result_id = selected_ids[0]
            conn.execute(
                "UPDATE review_effects SET measure=?,estimate=?,se=?,source_key=?,input_json=?,entry_method=?,"
                "source_locator=CASE WHEN source_key=? THEN COALESCE(NULLIF(?,''),source_locator) ELSE ? END "
                "WHERE result_id=?",
                (*payload[:6], source_key, payload[6], payload[6], result_id),
            )
            return result_id
        cursor = conn.execute(
            "INSERT INTO review_effects "
            "(study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,input_json,entry_method,selected,source_locator) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,1,?)",
            (*stratum, *payload[:6], payload[6]),
        )
        return cursor.lastrowid


def save_arm_effect(db: DbPath, study_id: str, comparison: str, outcome: str, timepoint: str,
                    measure: str, source_key: str, arms: dict, *,
                    append: bool = False, source_locator: str = "", effect_direction: str | None = None) -> int:
    binary = measure in {"RR", "OR", "RD"}
    keys = ("events_t", "total_t", "events_c", "total_c") if binary else \
           ("n_t", "mean_t", "sd_t", "n_c", "mean_c", "sd_c")
    if measure not in {"RR", "OR", "RD", "MD", "SMD"} or set(arms) != set(keys):
        raise ValueError("arm inputs do not match the selected measure")
    result = binary_effect(*(arms[k] for k in keys), measure) if binary else \
             continuous_effect(*(arms[k] for k in keys), measure)
    return save_effect(db, study_id, comparison, outcome, timepoint, measure, result["estimate"],
                       result["se"], source_key, {**arms, **({"effect_direction": effect_direction} if effect_direction else {})},
                       "binary arms" if binary else "continuous arms",
                       append=append, source_locator=source_locator)


#: 选择理由旁表（D1-48）：理由不是效应数值变更，不进 ``input_json``（那会
#触发 ``review_effect_versions`` 新版本并混入统计输入）。首次写入时惰性建
#表，不改 ``analysis_storage._SCHEMA`` 与 ``ensure_analysis_storage``；读路
#径对表不存在容忍。理由**可选、不阻止运行**（现前端不传理由；设必填会破
#坏现有界面）——缺理由由效应列表 ``selection_reason_required`` 与运行快照
#``selection_gaps`` 如实标出，「必填」留给新前端。
_SELECTION_REASONS_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS review_result_selection_reasons("
    "result_id INTEGER PRIMARY KEY,"
    "reason TEXT NOT NULL,"
    "chosen_by TEXT NOT NULL DEFAULT '',"
    "chosen_at TEXT NOT NULL)"
)
# 旁表**不得**对 ``review_effects`` 建外键（D1-65）：``db._ensure_effect_schema``
# 在 measure 码注册表追加时会整表重建（DROP TABLE 前 foreign_keys 仍 ON，
# db.py 禁改），子表带外键 + 已有理由行 → ``_connect`` 直接 IntegrityError，
# 整库打不开且产品内无修复入口。与同域既有旁表 ``review_effect_design``
# 同款（只有 ``result_id INTEGER PRIMARY KEY``，无外键）。效应行被重建
# 换新 result_id 后，旧理由行成为孤儿：按「理由跟随的是选择事件，不是行
# 身份」处理——查找/合并只按现存 result_id 命中，孤儿行不参与、不报错，
# 留在表里供审计（无清理入口，与历史版本表同口径）。
_SELECTION_REASONS_EXISTS_SQL = (
    "SELECT 1 FROM sqlite_master WHERE type='table' "
    "AND name='review_result_selection_reasons'"
)
_SELECTION_REASONS_ALL_SQL = (
    "SELECT result_id,reason,chosen_by,chosen_at FROM review_result_selection_reasons"
)
_SELECTION_REASONS_UPSERT_SQL = (
    "INSERT INTO review_result_selection_reasons(result_id,reason,chosen_by,chosen_at) "
    "VALUES (?,?,?,?) ON CONFLICT(result_id) DO UPDATE SET "
    "reason=excluded.reason,chosen_by=excluded.chosen_by,chosen_at=excluded.chosen_at"
)


def selection_reasons(conn: sqlite3.Connection) -> dict[int, dict]:
    """``result_id → {reason, chosen_by, chosen_at}``；表不存在返回空映射。"""
    if conn.execute(_SELECTION_REASONS_EXISTS_SQL).fetchone() is None:
        return {}
    return {row[0]: {"reason": row[1], "chosen_by": row[2], "chosen_at": row[3]}
            for row in conn.execute(_SELECTION_REASONS_ALL_SQL).fetchall()}


def record_selection_reason(conn: sqlite3.Connection, result_id: int,
                            reason: str, chosen_by: str = "") -> str:
    """同事务写理由行（首次惰性建表；同一条效应重新选择则替换）。"""
    conn.execute(_SELECTION_REASONS_TABLE_SQL)
    chosen_at = _utc_now()
    conn.execute(_SELECTION_REASONS_UPSERT_SQL, (result_id, reason, chosen_by, chosen_at))
    return chosen_at


def list_effects(db: DbPath) -> list[dict]:
    with closing(_connect(db)) as conn:
        rows = conn.execute(
            "SELECT result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,input_json,"
            "entry_method,selected,source_locator FROM review_effects "
            "ORDER BY study_id,comparison,outcome,timepoint,result_id"
        ).fetchall()
        # D1-48：理由只读（表可能不存在），选择缺口按选层如实标注。
        reasons = selection_reasons(conn)
    keys = ("result_id", "study_id", "comparison", "outcome", "timepoint", "measure", "estimate", "se",
            "source_key", "input_data", "entry_method", "selected", "source_locator")
    effects = [dict(zip(keys, (*row[:9], json.loads(row[9]), *row[10:]))) for row in rows]
    strata: dict[tuple, list[dict]] = {}
    for item in effects:
        stratum = (item["study_id"], item["comparison"], item["outcome"], item["timepoint"])
        strata.setdefault(stratum, []).append(item)
    for items in strata.values():
        alternatives = any(not item["selected"] for item in items)
        for item in items:
            reason = reasons.get(item["result_id"])
            item["selection_reason"] = reason["reason"] if reason else None
            # 选中行在同选层有未选中的备选、且没有理由 → 界面应提示补理由。
            item["selection_reason_required"] = bool(item["selected"]) and alternatives and reason is None
    return effects


class EffectSelectionChanged(ValueError):
    """The selected alternative or its rationale differs from the editor's view."""


def select_effect(db: DbPath, result_id: int, *, reason: str | None = None,
                  chosen_by: str = "", expected_selected_result_id: int | None = None,
                  expected_selected_reason: str | None = None) -> int:
    """Atomically select one saved result within its study and analysis stratum.

    ``reason``/``chosen_by`` 为 keyword-only 可选（D1-48；既有位置参数不
    变）：传入理由时在同一事务写旁表（惰性建表、重新选择替换）；不传时
    旁表不动——缺理由由效应列表与运行快照如实标出，不阻止运行。
    """
    with closing(_connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        target = conn.execute(
            "SELECT study_id,comparison,outcome,timepoint FROM review_effects WHERE result_id=?", (result_id,)
        ).fetchone()
        if target is None:
            raise ValueError("effect result does not exist")
        if expected_selected_result_id is not None:
            current = conn.execute(
                "SELECT result_id FROM review_effects "
                "WHERE study_id=? AND comparison=? AND outcome=? AND timepoint=? AND selected=1",
                target,
            ).fetchall()
            ids = [row[0] for row in current]
            if ids != ([expected_selected_result_id] if expected_selected_result_id else []):
                raise EffectSelectionChanged("Selected effect changed. Reload the current results.")
            if expected_selected_result_id:
                has_reasons = conn.execute(_SELECTION_REASONS_EXISTS_SQL).fetchone()
                saved = conn.execute(
                    "SELECT reason FROM review_result_selection_reasons WHERE result_id=?",
                    (expected_selected_result_id,),
                ).fetchone() if has_reasons else None
                current_reason = saved[0] if saved else None
                if current_reason != expected_selected_reason:
                    raise EffectSelectionChanged("Selection rationale changed. Reload the current results.")
        conn.execute(
            "UPDATE review_effects SET selected=0 WHERE study_id=? AND comparison=? "
            "AND outcome=? AND timepoint=? AND result_id<>? AND selected=1",
            (*target, result_id),
        )
        conn.execute("UPDATE review_effects SET selected=1 WHERE result_id=? AND selected=0", (result_id,))
        if reason is not None:
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("selection reason must be a nonempty string when provided")
            record_selection_reason(conn, result_id, reason.strip(),
                                    chosen_by.strip() if isinstance(chosen_by, str) else "")
    return result_id


def confirm_effect_direction(db: DbPath, result_id: int, effect_direction: str,
                             source_locator: str = "", *, confirmed_by: str | None = None,
                             confirmed_at: str | None = None) -> int:
    """Confirm direction on a legacy effect without changing its estimate or SE."""
    with closing(_connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT input_json,source_locator,measure FROM review_effects WHERE result_id=?", (result_id,)
        ).fetchone()
        if row is None:
            raise ValueError("effect result does not exist")
        input_data = json.loads(row[0] or "{}")
        if not isinstance(input_data, dict):
            raise ValueError("effect input data is invalid")
        if "effect_direction" in input_data:
            raise ValueError("effect already has an effect direction")
        if row[2] in NON_DIRECTIONAL_MEASURES:
            raise ValueError("effect measure is nondirectional")
        if effect_direction not in {"first_vs_second", "second_vs_first"}:
            raise ValueError("effect direction must be first_vs_second or second_vs_first")
        locator = source_locator.strip() or (row[1] or "").strip()
        if not locator:
            raise ValueError("a nonempty source locator is required")
        input_data.update(effect_direction=effect_direction, direction_source_checked=True)
        if confirmed_by is not None:
            input_data["direction_source_checked_by"] = confirmed_by
        if confirmed_at is not None:
            input_data["direction_source_checked_at"] = confirmed_at
        conn.execute(
            "UPDATE review_effects SET input_json=?,source_locator=? WHERE result_id=?",
            (json.dumps(input_data, ensure_ascii=False), locator, result_id),
        )
    return result_id


def _reject_shared_recorded_design(recorded_designs: list[tuple]) -> None:
    """选层「已登记 cluster/sample 互异」独立性守卫（review67 M-03 双路径复用）。

    selected_effects（读/synthesize 路径）与 analysis_storage.create_synthesis_run
    （合成运行持久化路径）必须共用同一判定：此前只有读路径生效，同一选层
    GET 400 而 POST 落库成功，且落库快照写死独立性声明，形成读写不一致。
    """
    # ponytail: this catches only explicitly recorded sample overlap; detecting unrecorded overlap needs adjudicated sample IDs.
    for column in (0, 1):
        values = [row[column] for row in recorded_designs]
        if len(values) != len(set(values)):
            raise ValueError(
                "selected effects share a recorded cluster or sample; use a dependent-effects analysis"
            )


#: 已确认共享关系的类型集合（D1-49b）：``report_evidence_state`` 的
#``actor='*'``（共享裁决）行里，study/sample/partial 任一即表示两份报告
#不构成独立研究／独立样本。uncertain/independent 不在拦截面内。
SHARED_RELATION_TYPES = frozenset({"study", "sample", "partial"})

_RELATION_ROWS_SQL = "SELECT actor,state FROM report_evidence_state"

#: 样本范围声明（迁移 15，属主库为权威）。``independence`` 取
#: ``independent|same|partially_overlapping|uncertain``；只有 ``independent``
#: 能放行 D1-49(a)（同一报告的两个不同研究各贡献选中效应）。同 (report, study)
#: 可留多版本，读取取最新 ``version``。
_SAMPLE_SCOPE_ROWS_SQL = (
    "SELECT report_id,study_id,scope_json,version FROM review_report_sample_scopes "
    "ORDER BY report_id,study_id,version")


class DependentSynthesisInputs(Exception):
    """两份选中效应的来源报告有已确认共享关系、却挂在不同研究（D1-49b）。

    标准独立综合把它们当成两个独立研究会重复计入同一样本。``pairs`` 逐对
    给出两条效应的 ``result_id``／报告键／研究 id 与关系类型；库层不用字符
    串 ``ValueError``（避免混入既有 400 信封），HTTP 层译成结构化 409
    ``dependent_inputs_undeclared``（契约 ``detail.code`` + ``detail.params``）。
    """

    def __init__(self, pairs: list[dict]) -> None:
        super().__init__(
            "selected effects share confirmed report relations across different studies")
        self.pairs = pairs


class SameReportCrossStudyInputs(DependentSynthesisInputs):
    """同一份报告为两个不同研究各贡献选中效应、且未声明独立子研究（D1-49a）。

    作为 :class:`DependentSynthesisInputs` 的子类（便于既有「逐节降级」的捕获点
    同样生效），但带自己的结构化码 ``same_report_cross_study``：冲突对不带「报告
    关系」——同一份报告根本没有一对自身的关系；``pairs`` 逐对给出 ``result_id``／
    报告键／两个研究 id。HTTP 层优先按本类译结构化 409，指引补
    ``sample_scope.independence="independent"`` 或归到同一研究。
    """

    code = "same_report_cross_study"

    def __init__(self, pairs: list[dict]) -> None:
        super().__init__(pairs)


def _sample_scope_index_on(conn: sqlite3.Connection) -> dict:
    """``report_relation_index`` 内联取样本范围声明（同一属主库连接）。"""
    return sample_scope_index(conn)


def sample_scope_index(conn: sqlite3.Connection) -> dict:
    """样本范围声明索引（B3b-2 / D1-49(a)）：``{(report_id, study_id): 最新声明}``。

    读迁移 15 的 ``review_report_sample_scopes``（HTTP 层传属主库连接；库层不传
    时从传入连接算——单人任务两库同一文件）。同一 (report, study) 多版本时取
    ``version`` 最大的一行；``scope_json`` 解析失败的行跳过并按 ``unreadable``
    计数（与关系索引同一「不拦运行、但明示」口径）。

    返回 ``{"declarations": {(report,study): dict}, "unreadable": n}``。表不存在
    （旧库）→ 空索引（不因可选数据缺失而拦存量任务）。
    """
    index: dict = {"declarations": {}, "unreadable": 0}
    try:
        rows = conn.execute(_SAMPLE_SCOPE_ROWS_SQL).fetchall()
    except sqlite3.OperationalError:
        return index
    for report_id, study_id, raw, version in rows:
        try:
            scope = json.loads(raw)
        except (TypeError, ValueError):
            index["unreadable"] += 1
            continue
        if not isinstance(scope, dict):
            index["unreadable"] += 1
            continue
        key = (str(report_id), str(study_id))
        current = index["declarations"].get(key)
        if current is None or int(version or 0) >= int(current.get("_version") or 0):
            index["declarations"][key] = {**scope, "_version": int(version or 0)}
    return index


def _sample_scope_independent(scopes: dict, report_id: str,
                              study_ids: set[str]) -> bool:
    """该报告对**全部**涉及研究都声明了 ``independence == "independent"``？

    D1-49(a) 的放行条件：用户明确声明这些是独立子研究（同一份报告的两个独立
    子研究是合法场景）。缺任一声明或声明值不是 ``independent`` → 不放行。
    """
    declarations = scopes.get("declarations") or {}
    if not study_ids:
        return False
    for study_id in study_ids:
        entry = declarations.get((str(report_id), str(study_id)))
        if not entry or entry.get("independence") != "independent":
            return False
    return True


def same_report_two_studies_pairs(rows: list[dict], scopes: dict) -> list[dict]:
    """D1-49(a)：同一报告为两个不同研究各贡献选中效应、且未声明独立子研究。

    返回冲突对（``result_id_a``/``result_id_b``/``report``/``study_a``/
    ``study_b``），按稳定键排序；``rows`` 已按选层给出。判据与读/写两路径共用。

    放行条件由 :func:`_sample_scope_independent` 给出：该报告对两个（及所有
    涉及）研究都有 ``independence == "independent"`` 的样本范围声明。
    """
    by_report: dict[str, list[dict]] = {}
    for row in rows:
        by_report.setdefault(row["source_key"], []).append(row)
    conflicts: list[dict] = []
    for report_id, items in sorted(by_report.items()):
        studies = {item["study_id"] for item in items}
        if len(studies) < 2:
            continue
        if _sample_scope_independent(scopes, report_id, studies):
            continue
        ordered = sorted(items, key=lambda item: (item["study_id"],
                                                 item["result_id"]))
        # 逐对给出（同一报告可能挂三个以上研究：所有跨研究组合都要能定位）。
        for i, first in enumerate(ordered):
            for second in ordered[i + 1:]:
                if first["study_id"] == second["study_id"]:
                    continue
                conflicts.append({
                    "result_id_a": first["result_id"],
                    "result_id_b": second["result_id"],
                    "report": report_id,
                    "study_a": first["study_id"],
                    "study_b": second["study_id"],
                })
    return conflicts


def report_relation_index(conn: sqlite3.Connection) -> dict[str, dict[tuple[str, str], list[dict]]]:
    """读报告关系工作区（与 report_evidence_api 同库），供守卫判据使用。

    返回 ``{"confirmed": …, "suggested": …, "unreadable": <n>}``：
    ``confirmed`` 是 ``actor='*'`` 行中 type ∈ :data:`SHARED_RELATION_TYPES`
    的已确认关系；``suggested`` 是个人行（actor≠'*'）的同类关系（私有建议，
    只 warn 不拦）。键为报告键的无序对 ``(min, max)``。
    ``report_evidence_state`` 表不存在（旧库从未用过关系工作区）时按「没有
    这类关系」处理——不因可选数据缺失而拦存量任务（D1-49d）。某行状态不是
    合法 JSON（或 ``links`` 不是列表）时该行按无关系处理、计数进
    ``unreadable``（D1-58：不拦运行——关系工作区没有修复入口——但经
    :func:`relation_index_issues` 明示依赖检查未能完整执行）。
    """
    index: dict = {"confirmed": {}, "suggested": {}, "unreadable": 0}
    # B3b-2 (a)：样本范围声明与关系裁决同存属主库——同一索引一起带走，避免
    # HTTP 层每个调用点各加一个参数（D1-59 的同一「属主库为权威」口径）。
    index["sample_scopes"] = _sample_scope_index_on(conn)
    try:
        rows = conn.execute(_RELATION_ROWS_SQL).fetchall()
    except sqlite3.OperationalError:
        return index
    for actor, raw in rows:
        try:
            links = (json.loads(raw) or {}).get("links")
        except (TypeError, ValueError):
            index["unreadable"] += 1
            continue
        if not isinstance(links, list):
            index["unreadable"] += 1
            continue
        bucket = "confirmed" if actor == "*" else "suggested"
        for link in links:
            if not isinstance(link, dict) or link.get("type") not in SHARED_RELATION_TYPES:
                continue
            a, b = link.get("a"), link.get("b")
            if not isinstance(a, str) or not isinstance(b, str) or a == b:
                continue
            entry: dict = {"type": link["type"]}
            if isinstance(link.get("id"), str):
                entry["id"] = link["id"]
            index[bucket].setdefault((min(a, b), max(a, b)), []).append(entry)
    return index


def _relation_pair(effect_a: dict, effect_b: dict, relation: dict) -> dict:
    pair = {
        "result_id_a": effect_a["result_id"], "result_id_b": effect_b["result_id"],
        "report_a": effect_a["source_key"], "report_b": effect_b["source_key"],
        "study_a": effect_a["study_id"], "study_b": effect_b["study_id"],
        "relation_type": relation["type"],
    }
    if "id" in relation:
        pair["relation_id"] = relation["id"]
    return pair


def relation_index_issues(relations: dict) -> list[dict]:
    """关系索引自身的数据质量 warn（D1-58）：``report_relation_index`` 读不
    了的行 → 对这些行承载的关系，依赖检查未能执行。不拦运行（关系工作区
    没有修复入口，拦死会把分析卡住），但调用方必须把 warn 明示给用户——
    写路径进运行快照 ``issues``，读路径（HTTP 层持有同一索引）进读响应。
    """
    unreadable = relations.get("unreadable") or 0
    if unreadable:
        return [{"code": "relations_unreadable", "severity": "warn", "rows": unreadable}]
    return []


def check_dependent_selected_inputs(relations: dict, rows: list[dict],
                                   sample_scopes: dict | None = None) -> list[dict]:
    """综合输入守卫的**唯一判据**：读、写两路径共用（D1-49 读/写一致）。

    ``relations`` 是 :func:`report_relation_index` 的结果；``rows`` 是同一
    选层的已选中效应（含 ``result_id``/``study_id``/``source_key``）；
    ``sample_scopes`` 是 :func:`sample_scope_index` 的结果（可选——旧调用方,
    不传时按「没有任何独立子研究声明」处理，即 (a) 拦得更严）。

    - (a) **同一份报告**为两个不同研究各贡献选中效应、且该报告对这两项研究
      都没有 ``independence == "independent"`` 的样本范围声明 → 抛
      :class:`SameReportCrossStudyInputs`（L02 的重复计入；L04 的合法双研究
      须显式声明独立子研究才放行）；
    - (b) 两条选中效应的来源报告存在**已确认**共享关系（study/sample/
      partial）且挂在不同研究 → 抛 :class:`DependentSynthesisInputs`，
      ``pairs`` 逐对给出冲突项；
    - 私有建议关系只返回 warn 级 issues（不拦）；
    - (d) 没有任何关系的报告照常放行（返回 ``[]``，行为不变）。
    """
    by_report: dict[str, list[dict]] = {}
    for row in rows:
        by_report.setdefault(row["source_key"], []).append(row)
    # D1-49(a) 先判：同一报告的跨研究选中效应（不涉及报告间关系）。
    scopes = sample_scopes if sample_scopes is not None else {
        "declarations": {}, "unreadable": 0}
    same_report = same_report_two_studies_pairs(rows, scopes)
    if same_report:
        raise SameReportCrossStudyInputs(same_report)
    keys = sorted(by_report)
    confirmed_pairs: list[dict] = []
    suggested_pairs: list[dict] = []
    for i, key_a in enumerate(keys):
        for key_b in keys[i + 1:]:
            for bucket, sink in (("confirmed", confirmed_pairs), ("suggested", suggested_pairs)):
                links = relations[bucket].get((key_a, key_b))
                if not links:
                    continue
                crossed = [(a, b, link) for a in by_report[key_a] for b in by_report[key_b]
                           for link in links if a["study_id"] != b["study_id"]]
                sink.extend(_relation_pair(a, b, link) for a, b, link in crossed)
    if confirmed_pairs:
        confirmed_pairs.sort(key=lambda pair: (
            pair["result_id_a"], pair["result_id_b"],
            str(pair.get("relation_id", "")), pair["relation_type"]))
        raise DependentSynthesisInputs(confirmed_pairs)
    issues: list[dict] = []
    if suggested_pairs:
        # D1-67①：suggested 与 confirmed 同一稳定键排序——warn pairs 不得随
        # 证据工作区 JSON 里 links 的顺序变化。
        suggested_pairs.sort(key=lambda pair: (
            pair["result_id_a"], pair["result_id_b"],
            str(pair.get("relation_id", "")), pair["relation_type"]))
        issues.append({"code": "suggested_dependent_inputs", "severity": "warn",
                       "pairs": suggested_pairs})
    # D1-58：行损坏 → 依赖检查未能完整执行，明示 warn（排在私有建议之后）。
    issues.extend(relation_index_issues(relations))
    unreadable_scopes = (scopes.get("unreadable") or 0)
    if unreadable_scopes:
        # 样本范围行损坏 → (a) 的放行判定未能完整执行（不拦，但明示）。
        issues.append({"code": "sample_scopes_unreadable", "severity": "warn",
                       "rows": unreadable_scopes})
    return issues


def selected_effects(db: DbPath, comparison: str, outcome: str, timepoint: str,
                     measure: str | None = None, *,
                     relation_index: dict | None = None,
                     sample_scopes: dict | None = None) -> list[dict]:
    """Return one explicitly selected result per independent study in an exact stratum."""
    with closing(_connect(db)) as conn:
        counts = conn.execute(
            "SELECT study_id,COUNT(*),SUM(selected) FROM review_effects "
            "WHERE comparison=? AND outcome=? AND timepoint=? GROUP BY study_id ORDER BY study_id",
            (comparison, outcome, timepoint),
        ).fetchall()
        for study_id, _, n_selected in counts:
            if n_selected == 0:
                raise ValueError(f"study {study_id} has result variants but no selected effect")
            if n_selected != 1:
                raise ValueError(f"study {study_id} has multiple selected effects in this stratum")
        rows = conn.execute(
            "SELECT result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,input_json,"
            "entry_method,selected,source_locator FROM review_effects "
            "WHERE comparison=? AND outcome=? AND timepoint=? AND selected=1 ORDER BY study_id",
            (comparison, outcome, timepoint),
        ).fetchall()
        recorded_designs = conn.execute(
            "SELECT d.cluster_id,d.sample_id FROM review_effect_design d "
            "JOIN review_effects e ON e.result_id=d.result_id "
            "WHERE e.comparison=? AND e.outcome=? AND e.timepoint=? AND e.selected=1",
            (comparison, outcome, timepoint),
        ).fetchall()
        # D1-49：报告关系只读一次，判据在下方与写路径共用同一函数。
        # D1-59：关系裁决（report_evidence_state，个人行与 actor='*' 共享行）
        # 一律存放在属主库，HTTP 层用属主库算好索引传入；不传时沿用「从传
        # 入连接算」的旧行为（库层向后兼容；单人任务两库本就是同一个库）。
        relations = (relation_index if relation_index is not None
                     else report_relation_index(conn))
        # B3b-2 (a)：样本范围声明同属属主库；不传时从本连接算（与关系索引同口径）。
        scopes = (sample_scopes if sample_scopes is not None
                  else relations.get('sample_scopes')
                  or sample_scope_index(conn))
    # ponytail 守卫语义原样迁入 _reject_shared_recorded_design（review67 M-03
    # 提取为双路径共用），本读路径与 create_synthesis_run 持久化路径同判定。
    _reject_shared_recorded_design(recorded_designs)
    keys = ("result_id", "study_id", "comparison", "outcome", "timepoint", "measure", "estimate", "se",
            "source_key", "input_data", "entry_method", "selected", "source_locator")
    effects = [dict(zip(keys, (*row[:9], json.loads(row[9]), *row[10:]))) for row in rows]
    # D1-49：标准独立综合输入守卫（a 同报告跨研究 / b 拦已确认共享关系 /
    # d 无关系放行），与 create_synthesis_run 持久化路径共用同一判据函数。
    check_dependent_selected_inputs(relations, effects, scopes)
    require_compatible_effects(effects, measure)
    if measure is not None and any(row["measure"] != measure for row in effects):
        raise ValueError(f"incompatible selected effect measures for this comparison/outcome/timepoint; expected {measure}")
    return effects


def synthesize(db: DbPath, comparison: str, outcome: str, timepoint: str, measure: str,
               model: str = "fixed", ci_method: str = "normal", *,
               relation_index: dict | None = None) -> dict:
    """Inverse-variance synthesis; DL random effects, normal 95% CI.

    The caller must select a common outcome, time point, comparison and measure.
    The input SE is on the log scale for RR/OR, natural scale otherwise.
    """
    if measure not in MEASURES or model not in {"fixed", "random", "random_pm", "random_reml"} or \
       ci_method not in {"normal", "hksj"} or (model == "fixed" and ci_method == "hksj"):
        raise ValueError("unsupported measure or model")
    rows = selected_effects(db, comparison, outcome, timepoint, measure,
                            relation_index=relation_index)
    if len(rows) < 2:
        raise ValueError("at least two independent studies are required")
    return _synthesize_rows(rows, measure, model, ci_method)


def effect_scale_label(measure: str) -> str:
    """效应量的纯分析尺度标签（MM5-08/09 公共口径；MM9-14 收敛词表）。

    词表对照 ``measure_registry`` 的 ``scale`` 字段（'log' | 'natural' |
    'fisher_z' | 'logit'）：只描述数值所在的**分析尺度**，不携带任何展示
    变换声明。``"; results shown as X"`` 后缀描述的是合成路径独有的显示
    变换（FISHER_Z→tanh、LOG_*→exp、LOGIT_PROP→expit，见
    ``_synthesize_rows``），由 :func:`_synthesis_effect_scale_label` 仅在
    合成结果里拼接；meta 回归与漏斗路径（``advanced_analysis``）从不套用
    该变换，直接用本函数，不得再出现该后缀（MM9-14：曾把合成后缀原样接
    到这两条路径，导出 JSON 声称 z/log 数值「shown as r / ratio of means」）。
    """
    return MEASURE_REGISTRY.get(measure, {}).get("scale", "natural")


# 合成路径（_synthesize_rows）的展示口径（MM5-08 历史字面；MM9-14 起后缀
# 只在此拼接）：后缀声明的显示变换只作用于合成结果的 pooled/ci/prediction
# 展示值。分析尺度词沿用历史展示字面（"Fisher z" 带空格），保证合成 JSON
# 的 effect_scale 字面不因 MM9-14 收敛词表而变动（防回归钉子锁死旧字面）。
_SYNTHESIS_SHOWN_AS_SUFFIX = {
    "FISHER_Z": "; results shown as r",
    "LOGIT_PROP": "; results shown as proportion",
    "LOG_RATE": "; results shown as rate",
    "LOG_ROM": "; results shown as ratio of means",
    "PAIRED_OR": "; results shown as matched-pair odds ratio",
}
_SYNTHESIS_SCALE_DISPLAY = {"fisher_z": "Fisher z"}


def _synthesis_effect_scale_label(measure: str) -> str:
    """合成结果的 effect_scale：纯分析尺度 + 展示变换声明（仅此路径）。"""
    scale = effect_scale_label(measure)
    return (_SYNTHESIS_SCALE_DISPLAY.get(scale, scale)
            + _SYNTHESIS_SHOWN_AS_SUFFIX.get(measure, ""))


def _screened_inverse_variance_weights(rows: list[dict]) -> list[float]:
    """Inverse-variance weights ``1/se²`` with degenerate-SE screening (MM10-01).

    Two degenerate bands escape the ValueError→4xx API contract as raw 500s:
    ``se ** 2`` raises OverflowError for se ≳ 1.34e154, and underflows to an
    exact 0.0 for se ≲ 2.2e-162 making ``1/se**2`` a ZeroDivisionError. Neither
    is a ValueError, so the read endpoints' ``except ValueError`` never fires.
    Screen them here — the same "supported numeric range" rejection
    publication_bias already applies to its precisions — and also reject
    non-finite/non-positive SEs (the write side, save_effect, already refuses
    those; this is the read-side backstop of the same contract, not new
    strictness against legal inputs). The subnormal band in between
    (e.g. se=1e-160 → 1/se² = inf → downstream NaN → null) is deliberately
    passed through: that is the known MM5-05 200+null behavior. The weight
    expression stays literally ``1/se**2`` so legal inputs keep bit-identical
    results.
    """
    weights = []
    for row in rows:
        se = row["se"]
        if not math.isfinite(se) or se <= 0:
            raise ValueError("every study SE must be finite and positive for inverse-variance weighting")
        try:
            weights.append(1 / se**2)
        except (OverflowError, ZeroDivisionError) as exc:
            raise ValueError("study standard errors are outside the supported numeric range "
                             "for inverse-variance weighting") from exc
    return weights


def _synthesize_rows(rows: list[dict], measure: str, model: str, ci_method: str, *,
                     direction_reference: str = "Comparison") -> dict:
    require_compatible_effects(rows, measure)
    from scipy.stats import chi2, norm, t  # statistical dependency, installed with statsmodels

    y = [math.log(r["estimate"]) if measure in RATIOS else r["estimate"] for r in rows]
    w = _screened_inverse_variance_weights(rows)
    total_w = sum(w)
    fixed = sum(a*b for a, b in zip(w, y)) / total_w
    q = sum(a*(b-fixed)**2 for a, b in zip(w, y))
    df = len(rows) - 1
    c = total_w - sum(a*a for a in w) / total_w
    if not math.isfinite(c) or c <= total_w * math.sqrt(sys.float_info.epsilon):
        # C = sum(w_i * (1 - w_i / total_w)). For the largest weight,
        # sum the other weights directly to avoid subtracting nearly equal floats.
        # For every other weight, its share is at most one half.
        largest_index = w.index(max(w))
        other_weights = w[:largest_index] + w[largest_index + 1:]
        c = (w[largest_index] / total_w) * math.fsum(other_weights)
        c += math.fsum(weight * (1.0 - weight / total_w) for weight in other_weights)
    tau2 = max(0.0, (q-df)/c) if c > 0 else 0.0
    if model == "random_pm":
        import numpy as np
        from statsmodels.stats.meta_analysis import combine_effects
        variances = [r["se"]**2 for r in rows]
        if max(w) > _W_SQUARE_OVERFLOW_LIMIT:
            # L-05（review67）：同域下 statsmodels 的 Paule-Mandel 不可用——固定
            # 效应预计算 1/v 的平方溢出为 inf（RuntimeWarning 后静默 τ²=0），而
            # 其 Newton 迭代的导数项 w² 在 subnormal 域精度崩塌、步长过冲真解
            # 后按 ee<0 截 0（缩放重调亦复现，实测停在 2^50 或返回 0）。PM 的
            # 估计方程 q(τ²)=Σ(yᵢ−μ̂(τ²))²/(vᵢ+τ²)=k−1 本身各项数值健康且对
            # τ² 单调减，故在此域改用 brentq 求同方程的根——与正常域 statsmodels
            # 的 "iterated"（DerSimonian-Kacker 2007 App.8 迭代解同一方程）是
            # 同一估计量；正常域保持既有 statsmodels 调用不变。
            k = len(y)

            def pm_equation(tau2_value: float) -> float:
                weights_re = [1.0 / (v_i + tau2_value) for v_i in variances]
                total = sum(weights_re)
                mean_re = sum(w_i * y_i for w_i, y_i in zip(weights_re, y)) / total
                return sum(w_i * (y_i - mean_re) ** 2
                           for w_i, y_i in zip(weights_re, y)) - (k - 1)

            if q - df <= 0:
                tau2 = 0.0  # PM 边界解，与 statsmodels 的 ee<0 截 0 同语义
            else:
                from scipy.optimize import brentq
                upper = 2.0 * max(tau2, max(variances))
                while pm_equation(upper) > 0:
                    upper *= 2.0
                    if not math.isfinite(upper):
                        raise ValueError("study standard errors are outside the supported "
                                         "numeric range for the Paule-Mandel estimator")
                tau2 = float(brentq(pm_equation, 0.0, upper))
            if not math.isfinite(tau2):
                raise ValueError("study standard errors are outside the supported numeric "
                                 "range for the Paule-Mandel estimator")
        else:
            tau2 = float(combine_effects(np.asarray(y), np.asarray(variances),
                                         method_re="iterated").tau2)
    elif model == "random_reml":
        from coscreen.meta_regression_model import profile_reml_tau2
        tau2, _ = profile_reml_tau2(y, [r["se"]**2 for r in rows])
    i2 = max(0.0, (q-df)/q) * 100 if q > 0 else 0.0
    weights = w if model == "fixed" else [1/(r["se"]**2+tau2) for r in rows]
    pooled = sum(a*b for a, b in zip(weights, y)) / sum(weights)
    pooled_se = math.sqrt(1/sum(weights))
    if ci_method == "hksj":
        scale = sum(a*(b-pooled)**2 for a, b in zip(weights, y))/df
        pooled_se *= math.sqrt(max(1.0, scale))
        critical = float(t.ppf(.975, df))
    else:
        critical = float(norm.ppf(.975)) if model == "random_reml" else 1.96
    if measure == "LOGIT_PROP":
        from scipy.special import expit
        transform = lambda value: float(expit(value))
    else:
        transform = math.exp if measure in RATIOS | {"LOG_RATE", "LOG_ROM", "PAIRED_OR"} else math.tanh if measure == "FISHER_Z" else float

    def display(value: float) -> float | None:
        # 大 SE 的 log 类指标置信界可超出 exp 的可表示范围（>709）；
        # 展示层降级为 None + warning，而不是让 API 抛 OverflowError 500。
        try:
            out = transform(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None

    prediction = None
    prediction_analysis = None
    if model != "fixed" and len(rows) >= 3:
        spread = float(t.ppf(.975, len(rows)-2)) * math.sqrt(tau2 + pooled_se**2)
        prediction_analysis = [pooled-spread, pooled+spread]
        prediction = [display(value) for value in prediction_analysis]
    warnings = ["Random-effects uncertainty may be understated with few studies; check a Hartung-Knapp sensitivity analysis."] if model != "fixed" and ci_method == "normal" and len(rows) < 10 else []
    if measure not in NON_DIRECTIONAL_MEASURES:
        unknown = [row["study_id"] for row in rows if not isinstance(row.get("input_data"), dict)
                   or not row["input_data"].get("effect_direction")]
        if unknown:
            warnings.append("Effect direction is unconfirmed for: " + ", ".join(unknown) +
                            f". Check each source against {direction_reference} before interpreting this pool.")
    ci_low_analysis, ci_high_analysis = pooled-critical*pooled_se, pooled+critical*pooled_se
    pooled_display = display(pooled)
    ci_low_display, ci_high_display = display(ci_low_analysis), display(ci_high_analysis)
    if any(value is None for value in
           (pooled_display, ci_low_display, ci_high_display)) or (
            prediction is not None and any(value is None for value in prediction)):
        warnings.append("A pooled estimate or confidence/prediction limit is outside the "
                        "representable display range for this measure; analysis-scale "
                        "values remain valid.")
    return {"n_studies": len(rows), "study_ids": [r["study_id"] for r in rows],
            "measure": measure, "model": model,
            "method": {"fixed":"inverse variance", "random":"DerSimonian-Laird inverse variance",
                       "random_pm":"Paule-Mandel inverse variance",
                       "random_reml":"restricted maximum likelihood inverse variance"}[model],
            "ci_method": "modified HKSJ 95%" if ci_method == "hksj" else "normal 95%",
            "effect_scale": _synthesis_effect_scale_label(measure),
            "pooled_analysis": pooled,
            "ci_analysis_low": ci_low_analysis,
            "ci_analysis_high": ci_high_analysis,
            "prediction_interval_analysis_95": prediction_analysis,
            "pooled": pooled_display, "ci_low": ci_low_display,
            "ci_high": ci_high_display,
            "prediction_interval_95": prediction, "q": q, "q_df": df,
            "q_p": float(chi2.sf(q, df)),
            "i2_percent": i2, "tau2": tau2 if model != "fixed" else None,
            "warnings": warnings,
            "effects": rows}


def leave_one_out(db: DbPath, comparison: str, outcome: str, timepoint: str, measure: str,
                  model: str = "fixed", ci_method: str = "normal", *,
                  relation_index: dict | None = None) -> list[dict]:
    rows = selected_effects(db, comparison, outcome, timepoint, measure,
                            relation_index=relation_index)
    if len(rows) < 3:
        raise ValueError("leave-one-out requires at least three independent studies")
    return [{"excluded_study": row["study_id"], "excluded_result_id": row["result_id"],
             "excluded_source_key": row["source_key"],
             "excluded_source_locator": row["source_locator"],
             **_synthesize_rows(rows[:i]+rows[i+1:], measure, model, ci_method)}
            for i, row in enumerate(rows)]
