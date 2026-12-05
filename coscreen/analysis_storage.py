"""Additive storage for effect history and immutable analysis runs.

The existing review_effects table remains the live legacy API. History is
captured by SQLite triggers so all current writers share the same rule.
"""

from __future__ import annotations

import json
import hashlib
import sqlite3
import uuid
from datetime import datetime, timezone


_EFFECT_FIELDS = (
    "result_id", "study_id", "comparison", "outcome", "timepoint", "measure",
    "estimate", "se", "source_key", "input_json", "entry_method", "selected",
    "source_locator",
)

_METHOD_SOURCE_REGISTRY_VERSION = 1
_METHOD_SOURCES = {
    "harrer_inverse_variance": {
        "source_version": "2022, 1st ed.",
        "citation": "Harrer et al. (2022), Doing Meta-Analysis with R, chapters 3–5.",
    },
    "borenstein_inverse_variance": {
        "source_version": "2021, 2nd ed.",
        "citation": "Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., chapters 11–14.",
    },
    "higgins_thompson_i2": {
        "source_version": "2002",
        "citation": "Higgins & Thompson (2002), Quantifying heterogeneity in a meta-analysis, Statistics in Medicine 21:1539–1558. DOI: 10.1002/sim.1186.",
        "doi": "10.1002/sim.1186",
    },
    "dersimonian_laird": {
        "source_version": "1986",
        "citation": "DerSimonian & Laird (1986), Meta-analysis in clinical trials, Controlled Clinical Trials 7(3):177–188. DOI: 10.1016/0197-2456(86)90046-2.",
        "doi": "10.1016/0197-2456(86)90046-2",
    },
    "paule_mandel": {
        "source_version": "1982",
        "citation": "Paule & Mandel (1982), Consensus values and weighting factors, Journal of Research of the National Bureau of Standards 87:377–385.",
    },
    "harrer_reml": {
        "source_version": "2022, 1st ed.",
        "citation": "Harrer et al. (2022), Doing Meta-Analysis with R, section 4.1.2.1, pp. 102–103.",
    },
    "metafor_rma_uni": {
        "source_version": "metafor documentation, accessed 2026-09-30",
        "citation": "metafor rma.uni documentation (REML estimator).",
        "url": "https://wviechtb.github.io/metafor/reference/rma.uni.html",
    },
    "knapp_hartung": {
        "source_version": "2003",
        "citation": "Knapp & Hartung (2003), Improved tests for a random effects meta-regression with a single covariate, Statistics in Medicine 22:2693–2710. DOI: 10.1002/sim.1482.",
        "doi": "10.1002/sim.1482",
    },
    "cheung_multivariate_gls": {
        "source_version": "2015",
        "citation": "Cheung (2015), Meta-Analysis: A Structural Equation Modeling Approach, chapter 5, pp. 121–126.",
    },
    "metafor_rma_mv": {
        "source_version": "metafor documentation, accessed 2026-09-30",
        "citation": "metafor rma.mv documentation (fixed-effects GLS with supplied sampling covariance).",
        "url": "https://wviechtb.github.io/metafor/reference/rma.mv.html",
    },
    "bell_mccaffrey_cr2": {
        "source_version": "2002",
        "citation": "Bell & McCaffrey (2002), Bias reduction in standard errors for linear regression with multi-stage samples, Survey Methodology 28(2):169–181.",
    },
    "pustejovsky_tipton_cluster_robust": {
        "source_version": "2018",
        "citation": "Pustejovsky & Tipton (2018), Small-sample methods for cluster-robust variance estimation and hypothesis testing in fixed effects models, Journal of Business & Economic Statistics 36(4):672–683. DOI: 10.1080/07350015.2016.1247004.",
        "doi": "10.1080/07350015.2016.1247004",
    },
    "tipton_pustejovsky_htz": {
        "source_version": "2015",
        "citation": "Tipton & Pustejovsky (2015), Small-sample adjustments for tests of moderators and model fit using RVE in meta-regression, Journal of Educational and Behavioral Statistics 40(6):604–634. DOI: 10.3102/1076998615606099.",
        "doi": "10.3102/1076998615606099",
    },
    "cheung_three_level": {
        "source_version": "2014",
        "citation": "Cheung (2014), Modeling dependent effect sizes with three-level meta-analyses: A structural equation modeling approach, Psychological Methods 19(2):211–229. DOI: 10.1037/a0032968.",
        "doi": "10.1037/a0032968",
    },
    "konstantopoulos_three_level": {
        "source_version": "2011",
        "citation": "Konstantopoulos (2011), Fixed effects and variance components estimation in three-level meta-analysis, Research Synthesis Methods 2(1):61–76. DOI: 10.1002/jrsm.35.",
        "doi": "10.1002/jrsm.35",
    },
    "cochrane_rob_ch7": {
        "source_version": "current online handbook, chapter 7",
        "citation": "Cochrane Handbook for Systematic Reviews of Interventions, chapter 7, sections 7.4–7.6 (risk-of-bias assessments).",
        "url": "https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-07",
    },
    "cochrane_rob_ch8": {
        "source_version": "current online handbook, chapter 8",
        "citation": "Cochrane Handbook for Systematic Reviews of Interventions, chapter 8 (assessing risk of bias in a randomized trial).",
        "url": "https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-08",
    },
    "robins_i_2016": {
        "source_version": "2016, original ROBINS-I",
        "citation": "Sterne et al. (2016), ROBINS-I: a tool for assessing risk of bias in non-randomised studies of interventions, BMJ 355:i4919. DOI: 10.1136/bmj.i4919.",
        "doi": "10.1136/bmj.i4919",
    },
    "quadas_2_2011": {
        "source_version": "2011, QUADAS-2",
        "citation": "Whiting et al. (2011), QUADAS-2: a revised tool for the quality assessment of diagnostic accuracy studies, Annals of Internal Medicine 155:529–536. DOI: 10.7326/0003-4819-155-8-201110180-00009.",
        "doi": "10.7326/0003-4819-155-8-201110180-00009",
    },
    "cochrane_rob_sensitivity": {
        "source_version": "current online handbook, section 10.14",
        "citation": "Cochrane Handbook for Systematic Reviews of Interventions, chapter 10, section 10.14 (sensitivity analyses).",
        "url": "https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-10",
    },
}


def attach_method_sources(result: dict, input_snapshot: dict, source_ids: list[str]) -> None:
    """Freeze registered citations into both the run result and its snapshot."""
    refs = []
    for source_id in dict.fromkeys(source_ids):
        source = _METHOD_SOURCES[source_id]
        refs.append({"registry": "coscreen.method_sources",
                     "registry_version": _METHOD_SOURCE_REGISTRY_VERSION,
                     "source_id": source_id, **source})
    citations = [ref["citation"] for ref in refs]
    result["method_sources"] = citations
    result["method_source_refs"] = refs
    input_snapshot["method_sources"] = citations
    input_snapshot["method_source_refs"] = refs


def synthesis_method_source_ids(model: str, ci_method: str) -> list[str]:
    """Return only the general synthesis sources used by the selected options."""
    sources = ["harrer_inverse_variance", "borenstein_inverse_variance", "higgins_thompson_i2"]
    if model == "random":
        sources.append("dersimonian_laird")
    elif model == "random_pm":
        sources.append("paule_mandel")
    elif model == "random_reml":
        sources.extend(("harrer_reml", "metafor_rma_uni"))
    if ci_method == "hksj":
        sources.append("knapp_hartung")
    return sources

_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_effect_versions (
  effect_version_id INTEGER PRIMARY KEY AUTOINCREMENT,
  result_id INTEGER NOT NULL,
  revision INTEGER NOT NULL,
  study_id TEXT NOT NULL, comparison TEXT NOT NULL, outcome TEXT NOT NULL,
  timepoint TEXT NOT NULL, measure TEXT NOT NULL, estimate REAL NOT NULL,
  se REAL NOT NULL, source_key TEXT NOT NULL, input_json TEXT NOT NULL,
  entry_method TEXT NOT NULL, selected INTEGER NOT NULL,
  source_locator TEXT NOT NULL, changed_at TEXT NOT NULL,
  UNIQUE(result_id, revision));
CREATE INDEX IF NOT EXISTS idx_review_effect_versions_result
  ON review_effect_versions(result_id, revision);
CREATE TRIGGER IF NOT EXISTS review_effect_versions_no_update
BEFORE UPDATE ON review_effect_versions
  BEGIN SELECT RAISE(ABORT, 'effect versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS review_effect_versions_no_delete
BEFORE DELETE ON review_effect_versions
  BEGIN SELECT RAISE(ABORT, 'effect versions are immutable'); END;
CREATE TABLE IF NOT EXISTS review_effect_design (
  result_id INTEGER PRIMARY KEY, cluster_id TEXT NOT NULL,
  sample_id TEXT NOT NULL, structure_note TEXT NOT NULL,
  revision INTEGER NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_review_effect_design_cluster
  ON review_effect_design(cluster_id);
CREATE TABLE IF NOT EXISTS review_result_moderators (
  moderator_version_id INTEGER PRIMARY KEY AUTOINCREMENT,
  result_id INTEGER NOT NULL, name TEXT NOT NULL,
  revision INTEGER NOT NULL, value_json TEXT NOT NULL,
  value_type TEXT NOT NULL CHECK(value_type IN ('continuous','categorical')),
  source_key TEXT NOT NULL, source_locator TEXT NOT NULL,
  changed_at TEXT NOT NULL,
  UNIQUE(result_id,name,revision));
CREATE INDEX IF NOT EXISTS idx_result_moderators_result
  ON review_result_moderators(result_id,name,revision);
CREATE TRIGGER IF NOT EXISTS review_result_moderators_no_update
BEFORE UPDATE ON review_result_moderators
  BEGIN SELECT RAISE(ABORT, 'result moderators are immutable'); END;
CREATE TRIGGER IF NOT EXISTS review_result_moderators_no_delete
BEFORE DELETE ON review_result_moderators
  BEGIN SELECT RAISE(ABORT, 'result moderators are immutable'); END;
CREATE TABLE IF NOT EXISTS analysis_runs (
  run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  specification_json TEXT NOT NULL, input_snapshot_json TEXT NOT NULL,
  result_json TEXT NOT NULL, software_version TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS analysis_runs_no_update BEFORE UPDATE ON analysis_runs
  BEGIN SELECT RAISE(ABORT, 'analysis runs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS analysis_runs_no_delete BEFORE DELETE ON analysis_runs
  BEGIN SELECT RAISE(ABORT, 'analysis runs are immutable'); END;
"""


def _trigger_statement(name: str) -> str:
    """The ``CREATE TRIGGER`` statement of *name*, spelled as the schema spells it."""
    for statement in _SCHEMA.split(";\n"):
        if f"TRIGGER IF NOT EXISTS {name} " in statement:
            return statement[statement.index("CREATE TRIGGER"):].strip() + ";"
    raise LookupError(name)


#: 恢复任务包时要单独撤下并重建运行表的「禁止更新」触发器（见
#: :func:`adopt_restored_runs`），这里从 schema 文本里取同一条语句，避免重抄。
_RUNS_NO_UPDATE_SQL = _trigger_statement("analysis_runs_no_update")


def ensure_analysis_storage(conn: sqlite3.Connection) -> None:
    """Upgrade a database copy or task database without rewriting legacy rows."""
    conn.executescript(_SCHEMA)
    # 只读预检（L6d1）：稳态库没有缺 version 的 effect 时跳过下面的
    # INSERT…SELECT，避免每次冷 _connect 都为「确认无需回填」抢写锁——
    # 长写事务期间该写语句曾把冷连接阻塞到 5 秒 busy 超时后 500。
    pending = conn.execute(
        "SELECT 1 FROM review_effects e WHERE NOT EXISTS ("
        "SELECT 1 FROM review_effect_versions v WHERE v.result_id=e.result_id) "
        "LIMIT 1"
    ).fetchone()
    if pending is not None:
        # 2.1.5 waveA：列名/取值表达式为内部固定常量，SQL 文本写成普通字面量
        # （与原先拼接结果逐字节一致）；数据值不参与该语句。
        conn.execute(
            "INSERT INTO review_effect_versions ("
            "result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,"
            "source_key,input_json,entry_method,selected,source_locator,revision,changed_at) "
            "SELECT e.result_id,e.study_id,e.comparison,e.outcome,e.timepoint,e.measure,"
            "e.estimate,e.se,e.source_key,e.input_json,e.entry_method,e.selected,e.source_locator,"
            "1,datetime('now') FROM review_effects e WHERE NOT EXISTS ("
            "SELECT 1 FROM review_effect_versions v WHERE v.result_id=e.result_id)"
        )
    conn.executescript("""
CREATE TRIGGER IF NOT EXISTS review_effects_version_insert AFTER INSERT ON review_effects
BEGIN
  INSERT INTO review_effect_versions (result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,input_json,entry_method,selected,source_locator,revision,changed_at)
  VALUES (NEW.result_id,NEW.study_id,NEW.comparison,NEW.outcome,NEW.timepoint,NEW.measure,NEW.estimate,NEW.se,NEW.source_key,NEW.input_json,NEW.entry_method,NEW.selected,NEW.source_locator,1,datetime('now'));
END;
CREATE TRIGGER IF NOT EXISTS review_effects_version_update AFTER UPDATE ON review_effects
WHEN OLD.study_id IS NOT NEW.study_id OR OLD.comparison IS NOT NEW.comparison OR OLD.outcome IS NOT NEW.outcome OR OLD.timepoint IS NOT NEW.timepoint OR OLD.measure IS NOT NEW.measure OR OLD.estimate IS NOT NEW.estimate OR OLD.se IS NOT NEW.se OR OLD.source_key IS NOT NEW.source_key OR OLD.input_json IS NOT NEW.input_json OR OLD.entry_method IS NOT NEW.entry_method OR OLD.selected IS NOT NEW.selected OR OLD.source_locator IS NOT NEW.source_locator
BEGIN
  INSERT INTO review_effect_versions (result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,input_json,entry_method,selected,source_locator,revision,changed_at)
  VALUES (NEW.result_id,NEW.study_id,NEW.comparison,NEW.outcome,NEW.timepoint,NEW.measure,NEW.estimate,NEW.se,NEW.source_key,NEW.input_json,NEW.entry_method,NEW.selected,NEW.source_locator,
    (SELECT COALESCE(MAX(revision),0)+1 FROM review_effect_versions WHERE result_id=NEW.result_id),
    datetime('now'));
END;
""")


def effect_versions(conn: sqlite3.Connection, result_ids: list[int]) -> list[dict]:
    """Return the exact current version of each requested result in caller order."""
    if len(set(result_ids)) != len(result_ids):
        raise ValueError("result IDs must be unique")
    if not result_ids:
        raise ValueError("at least one result ID is required")
    rows = []
    for result_id in result_ids:
        row = conn.execute(
            "SELECT effect_version_id,revision,result_id,study_id,comparison,outcome,timepoint,"
            "measure,estimate,se,source_key,input_json,entry_method,selected,source_locator "
            "FROM review_effect_versions WHERE result_id=? ORDER BY revision DESC LIMIT 1",
            (result_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown result ID: {result_id}")
        names = ("effect_version_id", "revision", *_EFFECT_FIELDS)
        item = dict(zip(names, row))
        item["input_data"] = json.loads(item.pop("input_json"))
        rows.append(item)
    return rows


def effect_history(conn: sqlite3.Connection, result_ids: list[int]) -> list[dict]:
    """Expose exact saved versions for explicit result IDs without changing the legacy list."""
    result_ids = _result_id_selection(result_ids)
    rows = []
    for result_id in result_ids:
        found = conn.execute(
            "SELECT effect_version_id,revision,result_id,study_id,comparison,outcome,timepoint,"
            "measure,estimate,se,source_key,input_json,entry_method,selected,source_locator "
            "FROM review_effect_versions WHERE result_id=? ORDER BY revision", (result_id,),
        ).fetchall()
        if not found:
            raise ValueError(f"unknown result ID: {result_id}")
        for raw in found:
            item = dict(zip(("effect_version_id", "revision", *_EFFECT_FIELDS), raw))
            item["input_data"] = json.loads(item.pop("input_json"))
            rows.append(item)
    return rows


def set_effect_design(conn: sqlite3.Connection, result_id: int, cluster_id: str,
                      sample_id: str, structure_note: str,
                      expected_revision: int | None = None) -> dict:
    """Bind an effect to an explicitly named independent sample/cluster."""
    cluster_id, sample_id, structure_note = (value.strip() for value in
                                             (cluster_id, sample_id, structure_note))
    if not all((cluster_id, sample_id, structure_note)):
        raise ValueError("cluster, sample and independence rationale are required")
    if conn.execute("SELECT 1 FROM review_effects WHERE result_id=?", (result_id,)).fetchone() is None:
        raise ValueError("unknown result ID")
    conflict = conn.execute(
        "SELECT 1 FROM review_effect_design WHERE result_id<>? AND "
        "((cluster_id=? AND sample_id<>?) OR (sample_id=? AND cluster_id<>?)) LIMIT 1",
        (result_id, cluster_id, sample_id, sample_id, cluster_id),
    ).fetchone()
    if conflict:
        raise ValueError("cluster and sample IDs must map one-to-one")
    existing = conn.execute("SELECT revision FROM review_effect_design WHERE result_id=?",
                            (result_id,)).fetchone()
    if expected_revision is not None and expected_revision != (existing[0] if existing else 0):
        raise ValueError("effect design revision conflict")
    revision = existing[0] + 1 if existing else 1
    conn.execute(
        "INSERT INTO review_effect_design VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(result_id) DO UPDATE SET cluster_id=excluded.cluster_id,"
        "sample_id=excluded.sample_id,structure_note=excluded.structure_note,"
        "revision=excluded.revision,updated_at=excluded.updated_at",
        (result_id, cluster_id, sample_id, structure_note, revision,
         datetime.now(timezone.utc).isoformat()),
    )
    return dict(result_id=result_id, cluster_id=cluster_id, sample_id=sample_id,
                structure_note=structure_note, revision=revision)


def _result_id_selection(result_ids: object, label: str = "result") -> list[int]:
    """Shared 1..500 unique-positive-integer guard for the result-id readers.

    ``effect_history`` and ``result_moderators`` already applied exactly this
    rule; ``effect_designs`` accepted any sequence (501 ids returned 501 rows,
    and non-integer ids fell through to a per-row lookup). One helper keeps the
    three readers on the same contract.
    """
    if not isinstance(result_ids, (list, tuple)) or not result_ids \
            or len(result_ids) > 500 or len(set(result_ids)) != len(result_ids) \
            or any(type(result_id) is not int or result_id <= 0 for result_id in result_ids):
        raise ValueError(f"select 1 to 500 unique positive {label} IDs")
    return list(result_ids)


def effect_designs(conn: sqlite3.Connection, result_ids: list[int]) -> list[dict]:
    """Require explicit design for every requested effect, preserving order."""
    result_ids = _result_id_selection(result_ids)
    rows = []
    for result_id in result_ids:
        row = conn.execute(
            "SELECT cluster_id,sample_id,structure_note,revision FROM review_effect_design "
            "WHERE result_id=?", (result_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"independent cluster is not recorded for result {result_id}")
        rows.append(dict(zip(("cluster_id", "sample_id", "structure_note", "revision"), row),
                         result_id=result_id))
    return rows


def save_result_moderator(conn: sqlite3.Connection, result_id: int, name: str,
                          value: float | str, value_type: str, source_key: str,
                          source_locator: str, expected_revision: int) -> dict:
    """Append an explicitly sourced result-level covariate revision."""
    import math
    if type(result_id) is not int or result_id <= 0 or type(expected_revision) is not int \
            or expected_revision < 0:
        raise ValueError("positive result ID and nonnegative expected revision required")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("moderator name is required (at most 120 characters)")
    name = name.strip()
    if value_type == "continuous":
        # ``math.isfinite`` raises OverflowError on an int outside the float
        # range (10**400), which escaped the ValueError→4xx contract as a 500.
        # Validate through ``float`` first so an out-of-range integer is a
        # plain domain error like ``nan``/``inf`` already were.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("continuous moderator needs a finite number")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError("continuous moderator needs a finite number")
    elif value_type == "categorical":
        if not isinstance(value, str) or not value.strip() or len(value) > 300:
            raise ValueError("categorical moderator needs a nonempty level")
        value = value.strip()
    else:
        raise ValueError("moderator type must be continuous or categorical")
    if not isinstance(source_key, str) or not source_key.strip() or \
            not isinstance(source_locator, str) or not source_locator.strip():
        raise ValueError("moderator source report and locator are required")
    effect = conn.execute("SELECT study_id FROM review_effects WHERE result_id=?", (result_id,)).fetchone()
    if effect is None:
        raise ValueError("unknown result ID")
    linked = conn.execute(
        "SELECT 1 FROM review_reports WHERE study_id=? AND zotero_key=?",
        (effect[0], source_key.strip()),
    ).fetchone()
    if linked is None:
        raise ValueError("moderator source report is not linked to this study")
    previous = conn.execute(
        "SELECT revision FROM review_result_moderators WHERE result_id=? AND name=? "
        "ORDER BY revision DESC LIMIT 1", (result_id, name)).fetchone()
    revision = previous[0] if previous else 0
    if revision != expected_revision:
        raise ValueError("result moderator revision conflict")
    cursor = conn.execute(
        "INSERT INTO review_result_moderators "
        "(result_id,name,revision,value_json,value_type,source_key,source_locator,changed_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (result_id, name, revision + 1, json.dumps(value, allow_nan=False), value_type,
         source_key.strip(), source_locator.strip(), datetime.now(timezone.utc).isoformat()))
    return {"moderator_version_id": cursor.lastrowid, "result_id": result_id,
            "name": name, "revision": revision + 1, "value": value,
            "value_type": value_type, "source_key": source_key.strip(),
            "source_locator": source_locator.strip()}


def result_moderators(conn: sqlite3.Connection, result_ids: list[int]) -> list[dict]:
    result_ids = _result_id_selection(result_ids)
    rows = conn.execute(
        "".join((
            "SELECT moderator_version_id,result_id,name,revision,value_json,value_type,",
            "source_key,source_locator,changed_at FROM review_result_moderators ",
            "WHERE result_id IN (", ",".join("?" for _ in result_ids), ") ",
            "ORDER BY result_id,name,revision",
        )), result_ids).fetchall()
    names = ("moderator_version_id", "result_id", "name", "revision", "value",
             "value_type", "source_key", "source_locator", "changed_at")
    items = [dict(zip(names, row)) for row in rows]
    for item in items:
        item["value"] = json.loads(item["value"])
    return items


def save_analysis_run(conn: sqlite3.Connection, specification: dict,
                      input_snapshot: dict, result: dict, software_version: str) -> str:
    """Persist one completed run; callers must supply the actual input snapshot.

    B3b-1（D1-44）：签名不变；同事务内把本次运行的报告/研究依赖写入
    ``analysis_run_report_dependencies``（**跟着运行所在的库**）。表缺失（旧库
    未迁移 17）→ 跳过，读路径按空集容忍。依赖是历史事实，之后研究图变更时由
    ``review_corrections`` 跨库扫描命中并标 ``requires_review``（不改写本表）。
    """
    run_id = str(uuid.uuid4())
    payload = [json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
               for value in (specification, input_snapshot, result)]
    conn.execute(
        "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?)",
        (run_id, datetime.now(timezone.utc).isoformat(), *payload, software_version),
    )
    _record_run_dependencies(conn, run_id, input_snapshot)
    return run_id


def adopt_restored_runs(conn: sqlite3.Connection, task_id: str) -> int:
    """Point the stored runs of a restored library at the task that now owns it.

    A task package carries member libraries as they were, so a restored run
    still names the task it was created in and the ownership check refuses to
    preview, bundle or replay it in the restored task.  Only the package
    restore assembly calls this, inside its own transaction, on the staged
    copy of a library that does not belong to any task yet.  The no-update
    trigger is lifted for the rewrite and put back unchanged; a run that has
    no owner key is left alone, and only that key changes.
    """
    conn.execute("DROP TRIGGER IF EXISTS analysis_runs_no_update")
    changed = 0
    for rowid, specification_json in conn.execute(
            "SELECT rowid, specification_json FROM analysis_runs").fetchall():
        specification = json.loads(specification_json)
        if not isinstance(specification, dict):
            continue
        if "project_id" not in specification or specification["project_id"] == task_id:
            continue
        specification["project_id"] = task_id
        conn.execute(
            "UPDATE analysis_runs SET specification_json=? WHERE rowid=?",
            (json.dumps(specification, ensure_ascii=False, allow_nan=False, sort_keys=True),
             rowid))
        changed += 1
    conn.execute(_RUNS_NO_UPDATE_SQL)
    return changed


def _record_run_dependencies(conn: sqlite3.Connection, run_id: str,
                             input_snapshot: dict) -> None:
    """从快照 ``effects[]`` 取 ``source_key``/``study_id``/``effect_version_id``
    写依赖行（幂等；表缺失=旧库 → 跳过）。

    各 run 类型的 ``effects[].source_key`` 键名一致（综合/dependent GLS/
    multilevel REML/RoB v2 同形）；没有 ``effects`` 数组的运行自然无行。
    """
    try:
        present = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='analysis_run_report_dependencies'").fetchone()
    except sqlite3.Error:
        return
    if present is None:
        return
    effects = input_snapshot.get("effects") if isinstance(input_snapshot, dict) else None
    if not isinstance(effects, list):
        return
    for effect in effects:
        if not isinstance(effect, dict):
            continue
        report_id = effect.get("source_key")
        if not report_id:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO analysis_run_report_dependencies("
            "run_id,report_id,study_id,evidence_version) VALUES(?,?,?,?)",
            (run_id, str(report_id), str(effect.get("study_id") or ""),
             effect.get("effect_version_id")))


def list_analysis_runs(conn: sqlite3.Connection, limit: int, before: int | None) -> dict:
    """Browse the append-only run table without loading frozen inputs and results."""
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_runs'"
    ).fetchone() is None:
        return {"runs": [], "next_before": None}
    if before is None:
        rows = conn.execute(
            "SELECT rowid,run_id,created_at,specification_json FROM analysis_runs "
            "ORDER BY rowid DESC LIMIT ?", (limit + 1,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT rowid,run_id,created_at,specification_json FROM analysis_runs "
            "WHERE rowid < ? ORDER BY rowid DESC LIMIT ?", (before, limit + 1),
        ).fetchall()
    runs = []
    for _, run_id, created_at, raw_spec in rows[:limit]:
        try:
            spec = json.loads(raw_spec)
        except (TypeError, ValueError, RecursionError):
            spec = None
        fields = ("comparison", "outcome", "timepoint", "model", "model_scope", "analysis_type")
        summary = {name: spec[name] for name in fields
                   if isinstance(spec, dict) and isinstance(spec.get(name), str)}
        runs.append({"run_id": run_id, "created_at": created_at, "analysis": summary,
                     **_run_review_status(conn, run_id)})
    return {"runs": runs, "next_before": rows[limit - 1][0] if len(rows) > limit else None}


def load_analysis_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute(
        "SELECT run_id,created_at,specification_json,input_snapshot_json,result_json,software_version "
        "FROM analysis_runs WHERE run_id=?", (run_id,),
    ).fetchone()
    if row is None:
        return None
    # A damaged row must not brick the run read endpoint. The runs GET handler
    # has no ValueError→4xx translation of its own, so surfacing a JSON error
    # here would still become a 500; instead every unreadable column is returned
    # verbatim and the payload carries an explicit ``load_error`` marker. Healthy
    # runs are untouched.
    parsed, unreadable = {}, []
    for name, raw in (("specification", row[2]), ("input_snapshot", row[3]), ("result", row[4])):
        try:
            parsed[name] = json.loads(raw)
        except (TypeError, ValueError):
            parsed[name] = raw
            unreadable.append(name)
    record = dict(run_id=row[0], created_at=row[1], **parsed, software_version=row[5])
    if unreadable:
        record["load_error"] = (
            "stored analysis run has unparsable JSON in: " + ", ".join(unreadable)
        )
    record.update(_run_review_status(conn, run_id))
    return record


def _run_review_status(conn: sqlite3.Connection, run_id: str) -> dict:
    """运行复核状态（B3b-1 附加字段）。

    状态表缺失 → ``current``（旧库无该语义，如实按「无待复核」读，不 500）；
    表在但无行 → ``current``；有行 → 原样给状态与原因/时间。读取障碍
    （坏库/锁）→ 不阻断运行读取：退回 ``current`` 但带 ``review_status_unknown``
    标记，让调用方知道「未知」而非「确认有效」。
    """
    try:
        present = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='analysis_run_review_status'").fetchone()
        if present is None:
            return {"review_status": "current", "review_reason": "",
                    "review_marked_at": ""}
        row = conn.execute(
            "SELECT status,reason,marked_at FROM analysis_run_review_status "
            "WHERE run_id=?", (run_id,)).fetchone()
    except sqlite3.Error:
        return {"review_status": "current", "review_reason": "",
                "review_marked_at": "", "review_status_unknown": True}
    if row is None:
        return {"review_status": "current", "review_reason": "",
                "review_marked_at": ""}
    return {"review_status": row[0] or "current", "review_reason": row[1] or "",
            "review_marked_at": row[2] or ""}


def create_synthesis_run(db_path, specification: dict, project_id: str,
                         coding_freeze: dict | None = None, *,
                         relation_index: dict | None = None,
                         sample_scopes: dict | None = None,
                         owner_db=None, source_revision: int | None = None) -> dict:
    """Fit from one locked, exact selection and persist the fitted result."""
    from contextlib import closing

    from coscreen import __version__, db, review_analysis
    from coscreen.pool_compatibility import require_compatible_effects

    comparison, outcome, timepoint = (specification[key] for key in
                                      ("comparison", "outcome", "timepoint"))
    measure, model, ci_method = (specification[key] for key in
                                 ("measure", "model", "ci_method"))
    if not all(isinstance(value, str) and value.strip() for value in specification.values()):
        raise ValueError("all synthesis fields are required")
    if (measure not in review_analysis.MEASURES or
        model not in {"fixed", "random", "random_pm", "random_reml"} or
        ci_method not in {"normal", "hksj"} or
        (model == "fixed" and ci_method == "hksj")):
        raise ValueError("unsupported measure or model")
    from coscreen.analysis_review_pending import run_connection
    with run_connection(db_path, owner_db, source_revision) as conn:
        raw = conn.execute(
            "SELECT result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,"
            "input_json,entry_method,selected,source_locator FROM review_effects "
            "WHERE comparison=? AND outcome=? AND timepoint=? ORDER BY study_id,result_id",
            (comparison, outcome, timepoint),
        ).fetchall()
        groups: dict[str, list[tuple]] = {}
        for row in raw:
            groups.setdefault(row[1], []).append(row)
        if any(sum(row[11] for row in variants) != 1 for variants in groups.values()):
            raise ValueError("each study must have exactly one selected result in this stratum")
        chosen = [row for row in raw if row[11]]
        if len(chosen) < 2:
            raise ValueError("at least two independent studies are required")
        names = ("result_id", "study_id", "comparison", "outcome", "timepoint", "measure",
                 "estimate", "se", "source_key", "input_data", "entry_method", "selected",
                 "source_locator")
        rows = []
        for raw_row in chosen:
            row = dict(zip(names, raw_row))
            row["input_data"] = json.loads(row["input_data"])
            rows.append(row)
        require_compatible_effects(rows, measure)
        if any(row["measure"] != measure for row in rows):
            raise ValueError("selected effect measures do not match the requested measure")
        # review67 M-03: 合成运行持久化路径此前绕过 synthesize()→selected_effects()
        # 的「已登记 cluster/sample 互异」独立性守卫——同一选层读端点 400 拒绝而
        # POST 落库成功（读写不一致）。这里对同一选层复用同一守卫函数（参数绑定
        # 查询本选层已选结果的设计行），共享已登记 cluster/sample 即 ValueError，
        # 由 API 层按既有契约转 400，绝不持久化矛盾声明。
        placeholders = ",".join("?" * len(rows))
        recorded_designs = conn.execute(
            f"SELECT cluster_id,sample_id FROM review_effect_design "
            f"WHERE result_id IN ({placeholders})",
            [row["result_id"] for row in rows],
        ).fetchall()
        review_analysis._reject_shared_recorded_design(recorded_designs)
        # D1-49：标准独立综合输入守卫——与 selected_effects 读路径共用同一
        # 判据函数（读写一致）。已确认共享关系跨研究 → DependentSynthesisInputs
        # （HTTP 层译结构化 409）；私有建议只记 warn；无关系行为不变。
        # D1-59：HTTP 层传属主库的关系索引（关系裁决一律存属主库，与效应/
        # 运行存放在哪个筛选员库无关）；不传时沿用「从传入连接算」的旧行为。
        relations = (relation_index if relation_index is not None
                     else review_analysis.report_relation_index(conn))
        # B3b-2 (a)：样本范围声明同为属主库事实，读写同判据。
        scopes = (sample_scopes if sample_scopes is not None
                  else relations.get('sample_scopes')
                  or review_analysis.sample_scope_index(conn))
        selection_issues = review_analysis.check_dependent_selected_inputs(
            relations, rows, scopes)
        versions = effect_versions(conn, [row["result_id"] for row in rows])
        article_fields = ("zotero_key", "title", "authors", "journal", "year", "doi", "url")
        source_articles = {}
        for key in sorted({row["source_key"] for row in rows}):
            source = conn.execute(
                "SELECT zotero_key,title,authors,journal,year,doi,url FROM articles WHERE zotero_key=?",
                (key,),
            ).fetchone()
            if source is None:
                raise ValueError(f"source report is missing: {key}")
            source_articles[key] = dict(zip(article_fields, source))
        result = review_analysis._synthesize_rows(rows, measure, model, ci_method)
        # review67 M-03: 独立性声明按实际登记情况落库——守卫通过只说明「已登记
        # 的设计两两互异或无登记」，不再无条件写死
        # "one independent study per selected effect"（守卫加入前该字面对共享
        # cluster 的选层是虚假声明）。n_clusters 同步按实：全登记时守卫已保证
        # 登记行两两互异，簇数即登记数。
        n_recorded = len(recorded_designs)
        if n_recorded == len(rows):
            cluster_assumption = "recorded cluster and sample designs are pairwise distinct"
            n_clusters = n_recorded
        elif n_recorded:
            cluster_assumption = (f"{n_recorded} of {len(rows)} selected effects carry recorded, "
                                  "pairwise-distinct cluster/sample designs; the rest are assumed "
                                  "one independent study per selected effect")
            n_clusters = len(groups)
        else:
            cluster_assumption = "one independent study per selected effect"
            n_clusters = len(groups)
        run_spec = {**specification, "project_id": project_id,
                    "algorithm_version": "legacy_inverse_variance_v1",
                    "result_selection": "selected_exact_stratum", "exclusion_rules": [],
                    "random_seed": None}
        # D1-48：快照如实标出「选中却未给理由」的效应（附加字段，不阻止运行；
        # 理由必填留给新前端，见 review_analysis 旁表说明）。
        reasons = review_analysis.selection_reasons(conn)
        selection_gaps = sorted(row["result_id"] for row in rows
                                if row["result_id"] not in reasons)
        snapshot = {"effects": versions, "source_articles": source_articles,
                    "n_effects": len(versions),
                    "n_studies": len(groups), "n_clusters": n_clusters,
                    "cluster_assumption": cluster_assumption,
                    "coding_freeze": coding_freeze,
                    "selection_gaps": selection_gaps,
                    "issues": selection_issues}
        attach_method_sources(result, snapshot, synthesis_method_source_ids(model, ci_method))
        # D1-67②：哈希键集合与基线完全一致——``selection_gaps``（升序）与
        # ``issues`` 是提示性附加字段，不进哈希体；同输入必须得到与改动前
        # 相同的摘要（任务 2 复算导出以它为 snapshot_hash 做跨版本比对）。
        hash_body = {key: value for key, value in snapshot.items()
                     if key not in ("selection_gaps", "issues")}
        snapshot["data_sha256"] = hashlib.sha256(json.dumps(
            hash_body, ensure_ascii=False, allow_nan=False, sort_keys=True).encode("utf-8")).hexdigest()
        if source_revision is not None:
            snapshot['source_catalog_revision'] = source_revision
        run_id = save_analysis_run(conn, run_spec, snapshot, result, __version__)
    return {"run_id": run_id, "specification": run_spec,
            "input_snapshot": snapshot, "result": result}


def list_complex_run_inputs(conn: sqlite3.Connection, comparison: str, measure: str) -> list[dict]:
    """Expose the exact selected rows and the current design in one read snapshot."""
    rows = conn.execute(
        """SELECT e.result_id, e.study_id, e.outcome, e.timepoint, e.source_key,
                  e.estimate, e.se, v.effect_version_id, v.revision,
                  d.cluster_id, d.sample_id, d.structure_note, d.revision
           FROM review_effects e
           LEFT JOIN review_effect_versions v ON v.effect_version_id=(
               SELECT latest.effect_version_id FROM review_effect_versions latest
               WHERE latest.result_id=e.result_id ORDER BY latest.revision DESC LIMIT 1
           ) AND v.selected=e.selected AND v.study_id=e.study_id
             AND v.comparison=e.comparison AND v.outcome=e.outcome
             AND v.timepoint=e.timepoint AND v.measure=e.measure
             AND v.source_key=e.source_key AND v.estimate=e.estimate AND v.se=e.se
             AND v.input_json=e.input_json AND v.entry_method=e.entry_method
             AND v.source_locator=e.source_locator
           LEFT JOIN review_effect_design d ON d.result_id=e.result_id
           WHERE e.selected=1 AND e.comparison=? AND e.measure=?
           ORDER BY e.study_id,e.outcome,e.timepoint,e.result_id""",
        (comparison, measure),
    ).fetchall()
    fields = ("result_id", "study_id", "outcome", "timepoint", "source_key",
              "estimate", "se", "effect_version_id", "effect_revision")
    design_fields = ("cluster_id", "sample_id", "structure_note", "revision")
    return [dict(zip(fields, row[:9]), design=dict(zip(design_fields, row[9:]))
                 if row[12] is not None else None) for row in rows]


def require_run_design_revisions(designs: list[dict], expected: object) -> None:
    """Keep the run tied to the declarations the user reviewed at submission."""
    if expected is None:
        return  # Existing API callers may omit optimistic locking.
    revisions = {str(design["result_id"]): design["revision"] for design in designs}
    if (not isinstance(expected, dict) or any(type(value) is not int for value in expected.values())
            or expected != revisions):
        from coscreen.dependent_effects import KernelError
        raise KernelError("effect_design_conflict", "effect design revisions changed")
