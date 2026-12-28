"""SQLite 持久层 —— meta / articles / decisions / rankings 四表（SPEC §5、§12）。

- 仅用标准库 sqlite3；每个函数自行开闭连接（context-managed）。
- 连接统一启用 WAL 日志模式与外键约束。
- SQL 一律参数化，不拼接任何数据值。
- 重复条目同样入库（is_duplicate_of 非空），筛选/进度默认跳过它们。
- rankings 表（SPEC §12 审计）为后加表：``record_ranking`` 写入前先执行
  ``CREATE TABLE IF NOT EXISTS``，旧库文件无需迁移即可继续使用。
- 两张决定表保留空的 tags 列以兼容旧库。文献标签由 article_tag_marks 管理。
- 复筛三表（SPEC §14：fulltexts / highlights / stage2_decisions）同为后加表：
  ``_connect`` 内幂等执行 ``CREATE TABLE IF NOT EXISTS``，旧库文件无需迁移。
- 编码四表（SPEC §15.1：coding_dimensions / coding_values / coding_notes /
  coding_note_images）同为后加表：``_connect`` 内幂等补建；旧库维度类型约束
  在 ``_ensure_coding_tables`` 中扩展为 choice/text/numeric。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from coscreen import config
from coscreen import team_vote_ledger  # S1a：票版本账本（不反向 import 本模块，无环）
from coscreen.al.ranker import RankingResult
from coscreen.dedup import (
    KEY_MAX_LEN,
    DuplicatePair,
    compliant_key_for_overlong,
    fresh_key_for_overlong,
)
from coscreen.measure_registry import MEASURE_CODES
from coscreen.models import Article
from coscreen import request_connections  # 请求内共用的连接（仅依赖标准库，无环）
from coscreen import runtime_switches

StrPath = str | Path

if TYPE_CHECKING:
    from coscreen.research_trace import TraceContext

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta   (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS articles (
  zotero_key TEXT PRIMARY KEY, item_type TEXT, title TEXT, authors TEXT,
  journal TEXT, year INTEGER, doi TEXT, abstract TEXT, url TEXT,
  source_format TEXT, raw_json TEXT, content_hash TEXT,
  is_duplicate_of TEXT,              -- 指向保留条目的 zotero_key；NULL=非重复
  import_order INTEGER
);
CREATE INDEX IF NOT EXISTS idx_articles_doi ON articles(doi);
CREATE INDEX IF NOT EXISTS idx_articles_hash ON articles(content_hash);
CREATE TABLE IF NOT EXISTS decisions (
  zotero_key TEXT PRIMARY KEY REFERENCES articles(zotero_key),
  decision TEXT NOT NULL,            -- 'include' | 'exclude' | 'maybe'
  exclusion_reason TEXT DEFAULT '',
  notes TEXT DEFAULT '',
  tags TEXT DEFAULT '',              -- 旧库兼容占位
  screened_at TEXT NOT NULL,         -- ISO8601 本地时间（首次筛选）
  updated_at TEXT NOT NULL
);
"""

# rankings 审计表（SPEC §12）：每次重排写入一个批次（同批共享 created_at 与
# 批次 id）；单独成常量以便 record_ranking 在旧库上自愈（CREATE IF NOT EXISTS）。
_RANKINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS rankings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
  strategy TEXT NOT NULL, seed INTEGER NOT NULL, n_labeled INTEGER NOT NULL,
  model_meta TEXT NOT NULL,           -- JSON（特征数/alpha/训练分布等）
  zotero_key TEXT NOT NULL, position INTEGER NOT NULL, score REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_rankings_created_at ON rankings(created_at);
"""

_SCHEMA += _RANKINGS_SCHEMA

_TITLE_DUPLICATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS title_duplicate_reviews (
  review_id TEXT PRIMARY KEY,
  normalized_title TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('pending','undecided','duplicate','not_duplicate')),
  members_json TEXT NOT NULL,
  keeper_key TEXT NOT NULL DEFAULT '',
  decision_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_title_duplicate_status
  ON title_duplicate_reviews(status, created_at);
CREATE TABLE IF NOT EXISTS title_duplicate_members (
  review_id TEXT NOT NULL REFERENCES title_duplicate_reviews(review_id) ON DELETE CASCADE,
  zotero_key TEXT NOT NULL REFERENCES articles(zotero_key) ON DELETE CASCADE,
  imported_in_batch INTEGER NOT NULL CHECK(imported_in_batch IN (0,1)),
  PRIMARY KEY(review_id, zotero_key)
);
CREATE INDEX IF NOT EXISTS idx_title_duplicate_member_key
  ON title_duplicate_members(zotero_key, imported_in_batch);
CREATE TABLE IF NOT EXISTS title_duplicate_undo (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  review_id TEXT NOT NULL,
  actor TEXT NOT NULL,
  before_json TEXT NOT NULL,
  after_json TEXT NOT NULL,
  undone INTEGER NOT NULL DEFAULT 0
);

"""

# 复筛（全文阶段，SPEC §14）三表：PDF 全文元数据 / 高亮标记 / 复筛决策。
# stage2_decisions 与初筛 decisions 字段语义完全一致（排除必填理由在调用层
# 校验、screened_at 首筛保留）；高亮 color 取 'jade' | 'amber' | 'terra'。
# 单独成常量以便 _connect 在旧库上自愈（CREATE IF NOT EXISTS，幂等）。
_STAGE2_SCHEMA = """
CREATE TABLE IF NOT EXISTS fulltexts (
  zotero_key TEXT PRIMARY KEY REFERENCES articles(zotero_key),
  filename TEXT NOT NULL,            -- 原始/派生文件名（含扩展名）
  path TEXT NOT NULL,                -- PDF 二进制实际存放路径
  sha256 TEXT NOT NULL,              -- 文件内容摘要（去重与变更检测）
  n_pages INTEGER NOT NULL DEFAULT 0,-- pypdf 页数（解析失败为 0）
  added_at TEXT NOT NULL             -- ISO8601 本地时间（最近一次写入）
);
CREATE TABLE IF NOT EXISTS highlights (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zotero_key TEXT NOT NULL REFERENCES articles(zotero_key),
  page INTEGER NOT NULL,             -- 1 起始页码
  text TEXT NOT NULL,                -- 高亮的原文选段
  color TEXT NOT NULL DEFAULT 'jade',-- 'jade' | 'amber' | 'terra'
  note TEXT DEFAULT '',              -- 页笔记（选填）
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_highlights_key ON highlights(zotero_key, page);
CREATE TABLE IF NOT EXISTS stage2_decisions (
  zotero_key TEXT PRIMARY KEY REFERENCES articles(zotero_key),
  decision TEXT NOT NULL,            -- 'include' | 'exclude' | 'maybe'
  exclusion_reason TEXT DEFAULT '',
  notes TEXT DEFAULT '',
  tags TEXT DEFAULT '',              -- 旧库兼容占位
  screened_at TEXT NOT NULL,         -- ISO8601 本地时间（首次复筛）
  updated_at TEXT NOT NULL
);
"""

_SCHEMA += _STAGE2_SCHEMA

# 编码（数据提取阶段，SPEC §15.1）四表：
# coding_dimensions 维度定义（dtype 'choice'|'text'|'numeric'，options 以 JSON 数组存
# options_json）、coding_values 每（维度 × 文献）一个编码值（多选以 "|" 连接）、
# coding_notes 每（维度 × 文献）一条图文备注、coding_note_images 备注图片
# （磁盘二进制 + sha256 + OCR 文本/状态）。
# 单独成常量以便 _connect 在旧库上自愈（CREATE TABLE IF NOT EXISTS，幂等），
# 字段沿用 SPEC §15.1，并支持 numeric 维度。
_CODING_SCHEMA = """
CREATE TABLE IF NOT EXISTS coding_dimensions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
  dtype TEXT NOT NULL CHECK(dtype IN ('choice','text','numeric')), options_json TEXT NOT NULL DEFAULT '[]',
  multi_select INTEGER NOT NULL DEFAULT 0, unit TEXT DEFAULT '', description TEXT DEFAULT '',
  section TEXT DEFAULT '', position INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS coding_values (
  dimension_id INTEGER NOT NULL REFERENCES coding_dimensions(id),
  zotero_key TEXT NOT NULL REFERENCES articles(zotero_key),
  value TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
  PRIMARY KEY(dimension_id, zotero_key));
CREATE TABLE IF NOT EXISTS coding_notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dimension_id INTEGER NOT NULL, zotero_key TEXT NOT NULL,
  text TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(dimension_id, zotero_key));
CREATE TABLE IF NOT EXISTS coding_note_images (
  id INTEGER PRIMARY KEY AUTOINCREMENT, note_id INTEGER NOT NULL REFERENCES coding_notes(id),
  path TEXT NOT NULL, sha256 TEXT NOT NULL, ocr_text TEXT DEFAULT '',
  ocr_status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL);
"""

_SCHEMA += _CODING_SCHEMA

# measure CHECK 清单（P9 指标注册表）：由 measure_registry.MEASURE_CODES 生成，
# 保持既有 SQL 字面量风格（',' 连接、无空格）。既有 11 个代码的历史顺序作为
# 前缀不变（旧库模拟测试依赖该前缀子串做字面量替换），注册表新增代码一律
# 追加在尾部。CHECK 扩充后，旧库经 _ensure_effect_schema 的既有整表重建路径
# 自动升级（见下）。
_MEASURE_CHECK_SQL = (
    "measure TEXT NOT NULL CHECK(measure IN ("
    + ",".join(f"'{code}'" for code in MEASURE_CODES) + "))"
)

_ANALYSIS_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_studies (
  id TEXT PRIMARY KEY, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_reports (
  zotero_key TEXT PRIMARY KEY REFERENCES articles(zotero_key),
  study_id TEXT NOT NULL REFERENCES review_studies(id));
CREATE INDEX IF NOT EXISTS idx_review_reports_study ON review_reports(study_id);
CREATE TABLE IF NOT EXISTS review_effects (
  result_id INTEGER PRIMARY KEY AUTOINCREMENT,
  study_id TEXT NOT NULL REFERENCES review_studies(id),
  comparison TEXT NOT NULL, outcome TEXT NOT NULL, timepoint TEXT NOT NULL,
"""
_ANALYSIS_SCHEMA += _MEASURE_CHECK_SQL
_ANALYSIS_SCHEMA += """,
  estimate REAL NOT NULL, se REAL NOT NULL CHECK(se > 0),
  source_key TEXT NOT NULL REFERENCES articles(zotero_key),
  input_json TEXT NOT NULL DEFAULT '{}', entry_method TEXT NOT NULL DEFAULT 'manual',
  selected INTEGER NOT NULL CHECK(selected IN (0,1)), source_locator TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS review_rob (
  study_id TEXT NOT NULL REFERENCES review_studies(id),
  comparison TEXT NOT NULL, outcome TEXT NOT NULL, timepoint TEXT NOT NULL, framework TEXT NOT NULL,
  reviewer TEXT NOT NULL, domains_json TEXT NOT NULL, overall TEXT NOT NULL,
  overall_rationale TEXT NOT NULL,
  source_key TEXT NOT NULL REFERENCES articles(zotero_key),
  source_locator TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
  PRIMARY KEY(study_id, comparison, outcome, timepoint, framework, reviewer));
CREATE TABLE IF NOT EXISTS review_dta_results (
  study_id TEXT NOT NULL REFERENCES review_studies(id),
  index_test TEXT NOT NULL, target_condition TEXT NOT NULL,
  threshold TEXT NOT NULL, reference_standard TEXT NOT NULL,
  tp INTEGER NOT NULL CHECK(tp>=0), fp INTEGER NOT NULL CHECK(fp>=0),
  fn INTEGER NOT NULL CHECK(fn>=0), tn INTEGER NOT NULL CHECK(tn>=0),
  source_key TEXT NOT NULL REFERENCES articles(zotero_key),
  source_locator TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(study_id,index_test,target_condition,threshold,reference_standard));
CREATE TABLE IF NOT EXISTS review_qual_findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  study_id TEXT NOT NULL REFERENCES review_studies(id),
  source_key TEXT NOT NULL REFERENCES articles(zotero_key),
  finding TEXT NOT NULL, illustration TEXT NOT NULL, locator TEXT NOT NULL,
  credibility TEXT NOT NULL CHECK(credibility IN ('unequivocal','credible','unsupported')),
  reviewer TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_qual_categories (
  id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT NOT NULL,
  reviewer TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_qual_category_findings (
  category_id INTEGER NOT NULL REFERENCES review_qual_categories(id) ON DELETE CASCADE,
  finding_id INTEGER NOT NULL REFERENCES review_qual_findings(id),
  PRIMARY KEY(category_id,finding_id));
CREATE TABLE IF NOT EXISTS review_qual_syntheses (
  id INTEGER PRIMARY KEY AUTOINCREMENT, finding TEXT NOT NULL,
  reviewer TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_qual_synthesis_categories (
  synthesis_id INTEGER NOT NULL REFERENCES review_qual_syntheses(id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES review_qual_categories(id),
  PRIMARY KEY(synthesis_id,category_id));
CREATE TABLE IF NOT EXISTS review_dose_curves (
  study_id TEXT NOT NULL REFERENCES review_studies(id), outcome TEXT NOT NULL,
  timepoint TEXT NOT NULL, measure TEXT NOT NULL, reference_dose REAL NOT NULL,
  dose_unit TEXT NOT NULL, contrasts_json TEXT NOT NULL, covariance_json TEXT NOT NULL,
  source_key TEXT NOT NULL REFERENCES articles(zotero_key),
  PRIMARY KEY(study_id,outcome,timepoint,measure));
CREATE TABLE IF NOT EXISTS review_single_group_counts (
  result_id INTEGER PRIMARY KEY AUTOINCREMENT,
  study_id TEXT NOT NULL REFERENCES review_studies(id),
  comparison TEXT NOT NULL CHECK(length(trim(comparison))>0),
  outcome TEXT NOT NULL CHECK(length(trim(outcome))>0),
  timepoint TEXT NOT NULL CHECK(length(trim(timepoint))>0),
  kind TEXT NOT NULL CHECK(kind IN ('proportion','rate')),
  events INTEGER NOT NULL CHECK(typeof(events)='integer' AND events>=0),
  total INTEGER CHECK(total IS NULL OR (typeof(total)='integer' AND total>0)),
  person_time REAL CHECK(person_time IS NULL OR person_time>0),
  time_unit TEXT NOT NULL DEFAULT '',
  source_key TEXT NOT NULL REFERENCES articles(zotero_key),
  source_locator TEXT NOT NULL DEFAULT '',
  selected INTEGER NOT NULL CHECK(selected IN (0,1)),
  CHECK((kind='proportion' AND total IS NOT NULL AND person_time IS NULL AND time_unit='' AND events<=total) OR
        (kind='rate' AND total IS NULL AND person_time IS NOT NULL AND length(trim(time_unit))>0))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_review_single_group_selected
  ON review_single_group_counts(study_id,comparison,outcome,timepoint,kind) WHERE selected=1;
"""

_SCHEMA += _ANALYSIS_SCHEMA

# GRADE 评估表（衍生产品规格 §0.5 / §3.3）：单独成常量以便 _connect 在旧库上
# 自愈（CREATE TABLE IF NOT EXISTS，幂等）；五降级因子取值
# 'none'|'serious'|'very_serious'|'very_very_serious'，升级因子（观察性研究）
# 由 grade_assessor 校验。追加式新增，不影响既有表。
_GRADE_SCHEMA = """
CREATE TABLE IF NOT EXISTS grade_assessments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  comparison TEXT NOT NULL, outcome TEXT NOT NULL, timepoint TEXT NOT NULL,
  outcome_type TEXT NOT NULL CHECK(outcome_type IN ('critical','important','not_critical')),
  -- GRADE 五降级因子,每项 'none'|'serious'|'very_serious'|'very_very_serious'
  rob_downgrade TEXT NOT NULL CHECK(rob_downgrade IN ('none','serious','very_serious','very_very_serious')),
  inconsistency_downgrade TEXT NOT NULL,
  indirectness_downgrade TEXT NOT NULL,
  imprecision_downgrade TEXT NOT NULL,
  publication_bias_downgrade TEXT NOT NULL,
  -- 升级因子(观察性研究)
  large_effect_upgrade TEXT DEFAULT 'none',
  dose_response_upgrade TEXT DEFAULT 'none',
  plausible_confounding_upgrade TEXT DEFAULT 'none',
  -- 自动预填的信号来源(JSON)
  signal_sources TEXT NOT NULL DEFAULT '{}',
  -- 用户覆盖自动建议的备注
  override_notes TEXT NOT NULL DEFAULT '',
  assessor TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(task_id, comparison, outcome, timepoint, assessor)
);
"""
_SCHEMA += _GRADE_SCHEMA

# articles 表列（与 Article.to_dict 键一一对应，raw 以 JSON 文本存储）
_ARTICLE_COLUMNS = (
    "zotero_key", "item_type", "title", "authors", "journal", "year",
    "doi", "abstract", "url", "source_format", "raw_json", "content_hash",
)

# 固定 SQL 形状（columns / VALUES 占位符数由上面的模块常量在构造期固化）。
# 2.1.5 waveA：SQL 文本改为普通字符串字面量（与原 f-string 输出逐字节一致），
# 不再在 execute 处用 f-string/拼接组装；数据值一律走 ? 绑定。
_INSERT_ARTICLE = (
    "INSERT INTO articles (zotero_key, item_type, title, authors, journal, year, "
    "doi, abstract, url, source_format, raw_json, content_hash, is_duplicate_of, "
    "import_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)

_DECISION_COLUMNS = (
    "zotero_key", "decision", "exclusion_reason", "notes", "screened_at", "updated_at",
)

# save_decision 保留首次 screened_at，restore_decision 恢复原始时间。
# 表名参数化（SPEC §14）：同一 SQL 形状复用于初筛 decisions 与复筛
# stage2_decisions（字段完全同构）；table 仅接受本模块内的固定字面量，
# 数据值一律走参数占位符。
_DECISION_TABLES = ("decisions", "stage2_decisions")
LEGACY_DECISION_TAGS_VERSION = 21


def clear_legacy_decision_tags(conn: sqlite3.Connection, *, dry_run: bool = False) -> int:
    """清空已弃用的决定标签和撤销快照标签。调用方持有写事务并负责备份。

    此处只清理遗留数据，保留原有决定的时间戳、票据版本和批量预览令牌。
    预检时遇到一条非空记录即可确定需要备份。
    """
    from coscreen.workspace_undo import clear_legacy_undo_tags

    _require_borrowed_write_conn(conn)
    screen = (any(row[1] == "tags" for row in conn.execute("PRAGMA table_info(decisions)"))
              and conn.execute("SELECT 1 FROM decisions WHERE tags<>'' LIMIT 1").fetchone())
    fulltext = (any(row[1] == "tags" for row in conn.execute("PRAGMA table_info(stage2_decisions)"))
                and conn.execute("SELECT 1 FROM stage2_decisions WHERE tags<>'' LIMIT 1").fetchone())
    if dry_run:
        if screen or fulltext or clear_legacy_undo_tags(conn, dry_run=True):
            return 1
        return _clear_legacy_title_review_tags(conn, dry_run=True)
    changed = 0
    if screen or fulltext:
        # 票据和批量预览对每次 UPDATE 都递增，即使判定完全相同。仅在当前
        # 连接执行这两条固定 UPDATE 的期间关闭触发器，库内的 DDL 原样保留。
        flag = getattr(sqlite3, "SQLITE_DBCONFIG_ENABLE_TRIGGER", None)
        if flag is None or not hasattr(conn, "setconfig"):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' "
                            "AND tbl_name IN ('decisions','stage2_decisions') LIMIT 1").fetchone():
                raise sqlite3.OperationalError("Decision tag migration requires Python 3.12")
            enabled = False
        else:
            enabled = conn.getconfig(flag)
        try:
            if enabled:
                conn.setconfig(flag, False)
            if screen:
                changed += conn.execute("UPDATE decisions SET tags='' WHERE tags<>''").rowcount
            if fulltext:
                changed += conn.execute("UPDATE stage2_decisions SET tags='' WHERE tags<>''").rowcount
        finally:
            if enabled:
                conn.setconfig(flag, True)
    return changed + clear_legacy_undo_tags(conn) + _clear_legacy_title_review_tags(conn)


def migrate_legacy_decision_tags(db_path: StrPath) -> None:
    """在工作流首次可写升级时备份并清理当前用户的旧标签。"""
    from coscreen import legacy_tags, research_trace, review_workflow

    path = Path(db_path)
    if not path.is_file():
        return
    with closing(review_workflow.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not review_workflow.has_table(conn, "workflow_migrations") or conn.execute(
                "SELECT 1 FROM workflow_migrations WHERE version=?",
                (LEGACY_DECISION_TAGS_VERSION,)).fetchone():
            return
        if (clear_legacy_decision_tags(conn, dry_run=True)
                or legacy_tags.clean_private_history(conn, dry_run=True)):
            # 独立只读连接的在线备份包含 WAL。校验失败会中止升级并保留旧版。
            if not research_trace._backup_before_schema_migration(conn, "retired-tags-v21"):
                raise sqlite3.DatabaseError("Missing backup for decision tag migration")
            clear_legacy_decision_tags(conn)
            legacy_tags.clean_private_history(conn)
        conn.execute("INSERT INTO workflow_migrations(version,applied_at) VALUES(?,datetime('now'))",
                     (LEGACY_DECISION_TAGS_VERSION,))


def _upsert_decision_head(table: str) -> str:
    if table not in _DECISION_TABLES:
        raise ValueError(f"未知决策表: {table!r}，必须为 {_DECISION_TABLES} 之一")
    return (
        f"INSERT INTO {table} "
        "(zotero_key, decision, exclusion_reason, notes, tags, screened_at, updated_at) "
        "VALUES (?, ?, ?, ?, '', ?, ?) "
        f"ON CONFLICT(zotero_key) DO UPDATE SET "
        "decision=excluded.decision, "
        "exclusion_reason=excluded.exclusion_reason, "
        "notes=excluded.notes, tags='', "
    )


def upsert_decision_sql(table: str, *, keep_screened_at: bool) -> str:
    """初筛和复筛共用的决定写入语句。旧标签列固定为空。"""
    screened_clause = (
        f"screened_at={table}.screened_at" if keep_screened_at
        else "screened_at=excluded.screened_at"
    )
    return (
        f"{_upsert_decision_head(table)}"
        f"{screened_clause}, updated_at=excluded.updated_at"
    )


def _upsert_decision_sql(*, keep_screened_at: bool) -> str:
    return upsert_decision_sql("decisions", keep_screened_at=keep_screened_at)


@dataclass
class ImportSummary:
    """一次 upsert_articles 的导入摘要。"""

    n_imported: int  # 本次传入的记录总数
    n_duplicates: int  # 本次传入中被判定为重复的条数
    n_new: int  # 新插入条数
    n_existing: int  # 已存在（按 zotero_key 命中、内容刷新）条数


# ---------------------------------------------------------------------------
# 连接与建库
# ---------------------------------------------------------------------------

# 连接初始化与自愈迁移序列的进程内互斥锁。补列/建表本身跨进程由
# BEGIN IMMEDIATE 写事务串行化；进程内的多线程并发则由本锁整体串行：
# journal_mode=WAL 的首次切换需库级独占（并发切换会立即报 database is
# locked），首次打开同一新库时的多线程迁移也不必互相争抢 SQLite 写锁。
# 不可重入：持锁区间内只做普通 SQL（含各函数自身的 BEGIN IMMEDIATE），
# 不得再进入本锁。
_MIGRATE_LOCK = threading.Lock()

#: 进程内已迁移标记：{库文件绝对路径: 迁移完成时的 schema cookie}。
_MIGRATED_SCHEMAS: dict[Path, int] = {}

#: 本入口在 ``request_connections`` 里的名字：同一请求里以这一方式打开的
#: 连接可以互相接替。
_OPENED_AS = "screener-library"

# S1a：本进程确认存在真实 32hex library_id 的库路径集合。仅缓存安装成本
# （§13.6）：不证明当前库可信——每个新打开的连接仍要给出账本状态（见 _connect
# 快路径与自愈链）：库在本进程做完过 init_db 且版本没变时只再确认账本身份，
# 其余情况完整核对；失败即清除，后续连接重试。
_LEDGER_READY: set[Path] = set()


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, ddl_sql: str
) -> None:
    """跨进程安全的补列原语：只读探测 → 缺列才 BEGIN IMMEDIATE → 复查 → ALTER。

    稳态快路径（列已存在）只做一次 ``pragma_table_info`` 只读查询就直接
    返回，不取任何写锁：读路径不再为「确认无迁移可做」付出写锁代价
    （L6d1：长导入期间读端点曾在此等 5 秒 busy 超时后 500）。

    只有真的缺列才进入写事务，事务内**保留**复查再 ALTER：PRAGMA table_info
    不加锁，「先查后改」的两个并发连接会同时看到缺列、随后双双 ALTER，后到
    者抛 duplicate column name。BEGIN IMMEDIATE 先取写锁再复查，事务内的检查
    结果不会被其他进程已提交的迁移作废。撞上其他进程（旧版本代码）刚提交
    的同名列时按幂等成功处理。table/column 仅接受调用方的固定字面量，不
    接受外部输入。表不存在时不动（建表归各自的 schema 自愈步骤）。
    """
    # 稳态快路径：列已存在时只做一次 pragma_table_info 只读查询即返回，
    # 不取写锁（WAL 下 PRAGMA/SELECT 不会被长写事务阻塞）。L6d1：读路径
    # 曾因无条件 BEGIN IMMEDIATE 在长导入期间等 5 秒 busy 超时后 500。
    rows = conn.execute(
        "SELECT name FROM pragma_table_info(?)", (table,)
    ).fetchall()
    if rows and column in {row[0] for row in rows}:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            "SELECT name FROM pragma_table_info(?)", (table,)
        ).fetchall()
        if rows and column not in {row[0] for row in rows}:
            conn.execute(ddl_sql)
        conn.commit()
    except sqlite3.OperationalError as exc:
        conn.rollback()
        if "duplicate column name" not in str(exc).lower():
            raise
    except Exception:
        conn.rollback()
        raise


def _ensure_tags_column(conn: sqlite3.Connection) -> None:
    """旧库自愈（SPEC §6bis）：decisions 表缺 tags 列时补齐（幂等、additive）。

    仅在表已存在且缺列时执行 ALTER（PRAGMA table_info 对不存在的表返回空，
    据此区分"新库尚未建表"与"旧库缺列"两种情形）；检查与 ALTER 同处一个
    BEGIN IMMEDIATE 写事务，并发迁移不产生重复加列。
    """
    _add_column_if_missing(
        conn, "decisions", "tags",
        "ALTER TABLE decisions ADD COLUMN tags TEXT DEFAULT ''",
    )


def _ensure_stage2_tables(conn: sqlite3.Connection) -> None:
    """旧库自愈（SPEC §14）：幂等补建复筛三表（fulltexts/highlights/stage2_decisions）。

    与 _RANKINGS_SCHEMA 同一策略：CREATE TABLE IF NOT EXISTS 对新库是重复
    执行（无害）、对未初始化过三表的旧库则自动补齐，旧库文件无需任何手工
    迁移即可使用全文复筛功能。
    """
    conn.executescript(_STAGE2_SCHEMA)


def _ensure_coding_tables(conn: sqlite3.Connection) -> None:
    """旧库自愈：幂等补建编码表并放宽维度类型约束。

    与 _ensure_stage2_tables 完全同策略：CREATE TABLE IF NOT EXISTS 对新库是
    重复执行（无害）、对未初始化过编码表的旧库自动补齐，旧库文件无需手工迁移
    即可使用编码方案工具。旧版 dimensions 表通过 CHECK 仅允许 choice/text；
    重建该表时关闭外键检查，保留行 ID 和内容，原有 coding_values 外键仍指向
    同名表，其他编码表不受影响。
    """
    conn.executescript(_CODING_SCHEMA)
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='coding_dimensions'"
    ).fetchone()
    if row and "'numeric'" not in (row[0] or "").lower():
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "CREATE TABLE coding_dimensions_numeric_upgrade ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, "
                "dtype TEXT NOT NULL CHECK(dtype IN ('choice','text','numeric')), "
                "options_json TEXT NOT NULL DEFAULT '[]', multi_select INTEGER NOT NULL DEFAULT 0, "
                "unit TEXT DEFAULT '', description TEXT DEFAULT '', section TEXT DEFAULT '', "
                "position INTEGER NOT NULL, created_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO coding_dimensions_numeric_upgrade "
                "SELECT id,name,dtype,options_json,multi_select,unit,description,section,position,created_at "
                "FROM coding_dimensions"
            )
            conn.execute("DROP TABLE coding_dimensions")
            conn.execute(
                "ALTER TABLE coding_dimensions_numeric_upgrade RENAME TO coding_dimensions"
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON")


def _ensure_effect_schema(conn: sqlite3.Connection) -> None:
    """Migrate any legacy effect layout once to the result-variant schema.

    判据（P9）：除列布局/主键外，CHECK 字面量必须包含 measure_registry 全部
    代码——旧库 CHECK 缺任一注册代码即触发既有的「整表重建平移数据」路径
    （ORDER BY rowid 平移，字段/selected 唯一索引/自增序号均保持），不引入
    新的迁移框架。
    """
    def layout() -> tuple[set[str], bool]:
        rows = conn.execute("PRAGMA table_info(review_effects)").fetchall()
        columns = {row[1] for row in rows}
        table = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='review_effects'"
        ).fetchone()
        schema = table[0] if table else ""
        result_id_is_pk = any(row[1] == "result_id" and row[5] == 1 for row in rows)
        required = {"result_id", "study_id", "comparison", "outcome", "timepoint", "measure",
                    "estimate", "se", "source_key", "input_json", "entry_method", "selected", "source_locator"}
        return columns, bool(rows) and (
            not required.issubset(columns) or not result_id_is_pk
            or not all(f"'{measure}'" in schema for measure in MEASURE_CODES)
        )

    columns, rebuild = layout()
    index_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='uq_review_effects_selected'"
    ).fetchone()
    if not rebuild and index_exists:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        columns, rebuild = layout()
        if rebuild:
            expressions = [
                "result_id" if "result_id" in columns else "rowid",
                "study_id", "comparison", "outcome", "timepoint", "measure", "estimate", "se", "source_key",
                "input_json" if "input_json" in columns else "'{}'",
                "entry_method" if "entry_method" in columns else "'manual'",
                "COALESCE(selected,1)" if "selected" in columns else "1",
                "COALESCE(source_locator,'')" if "source_locator" in columns else "''",
            ]
            # review67 M-04：重建 DDL 的 measure CHECK 改由 _MEASURE_CHECK_SQL
            # 拼接（measure_registry 单一事实源）。修复前此处逐字硬编码 22 个
            # 代码：注册表追加第 23 码后，旧库经本路径重建出的 CHECK 仍缺新码
            # ——layout() 永不满足（每次进程冷启动都重跑一次整表重建，schema_
            # version 反复抬升不收敛），且新代码行被 CHECK 拒绝无法保存。列
            # 布局/主键/其余约束不变；固定字面量 + 内部只读列表达式，数据值
            # 不参与（2.1.5 waveA 口径保持）。
            conn.execute(
                "CREATE TABLE review_effects_new ("
                "result_id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "study_id TEXT NOT NULL REFERENCES review_studies(id),"
                "comparison TEXT NOT NULL, outcome TEXT NOT NULL, timepoint TEXT NOT NULL,"
                + _MEASURE_CHECK_SQL
                + ",estimate REAL NOT NULL, se REAL NOT NULL CHECK(se > 0),"
                "source_key TEXT NOT NULL REFERENCES articles(zotero_key),"
                "input_json TEXT NOT NULL DEFAULT '{}', entry_method TEXT NOT NULL DEFAULT 'manual',"
                "selected INTEGER NOT NULL CHECK(selected IN (0,1)), source_locator TEXT NOT NULL DEFAULT '')"
            )
            conn.execute(
                "".join((
                    "INSERT INTO review_effects_new (result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,"
                    "source_key,input_json,entry_method,selected,source_locator) SELECT ",
                    ",".join(expressions),
                    " FROM review_effects ORDER BY rowid",
                ))
            )
            conn.execute("DROP TABLE review_effects")
            conn.execute("ALTER TABLE review_effects_new RENAME TO review_effects")
        # MM3-01：建唯一索引前先按层去重。旧库同层多条 selected=1（含无
        # selected 列被上方回填为 1 的迁移路径自行制造的违例）会让
        # CREATE UNIQUE INDEX 永久失败，_connect 从此整库不可用且无产品内
        # 恢复路径。同层仅保留 result_id 最大的一条 selected=1，其余降为 0
        # （行本身保留，去重只调整 selected 归属，与 save_effect 的
        # "后来者成为选中项" 口径一致）。
        conn.execute(
            "UPDATE review_effects SET selected=0 WHERE selected=1 AND result_id NOT IN ("
            "SELECT MAX(result_id) FROM review_effects WHERE selected=1 "
            "GROUP BY study_id,comparison,outcome,timepoint)"
        )
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_review_effects_selected "
                "ON review_effects(study_id,comparison,outcome,timepoint) WHERE selected=1"
            )
        except sqlite3.IntegrityError as exc:
            # 防御纵深：去重后该分支对数据不可达；若仍失败（如库外改写触发
            # 其他约束冲突），给出可排查指引而非裸 IntegrityError 反复砸连接。
            raise ValueError(
                "review_effects 迁移失败：同层（study_id/comparison/outcome/timepoint）"
                "存在多条 selected=1 且无法自动去重，请检查该表数据后重试。"
            ) from exc
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _connect(db_path: StrPath) -> sqlite3.Connection:
    # 共用连接的请求里，同一请求先前交还的连接原样再给一次（设置已做完）。
    again = request_connections.take(_OPENED_AS, db_path)
    if again is not None:
        return again
    # 尚不存在的库文件由本次连接创建：库内不可能存在既有数据，自愈建表过程
    # 免逐事务 fsync（synchronous=NORMAL）；断电最坏回到未建库状态，下次打开
    # 由下方幂等自愈序列原样重建。既有库仍保持默认 FULL，行为不变。
    creating = not os.path.exists(db_path)
    conn = sqlite3.connect(db_path, **request_connections.connect_options())
    try:
        with _MIGRATE_LOCK:  # 连接初始化与自愈迁移序列进程内串行（跨进程由写事务串行）
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            if creating:
                conn.execute("PRAGMA synchronous=NORMAL")
            # 稳态快路径：本进程已完成该库的自愈迁移且 schema cookie 未变
            # （PRAGMA schema_version 只随 DDL 变化，数据写入不影响）时跳过全部
            # DDL——读操作不再抢 SQLite 写锁。任何外部 schema 改动（含测试模拟
            # 旧库的 DROP TABLE）都会抬高 cookie，自动回到完整自愈序列。
            path = Path(db_path).resolve()
            try:
                schema_version = int(conn.execute("PRAGMA schema_version").fetchone()[0])
            except (sqlite3.Error, TypeError, IndexError):
                schema_version = None
            if schema_version is not None and _MIGRATED_SCHEMAS.get(path) == schema_version:
                # S1a（§13.6）：cookie 快路径同样要给出账本状态，不凭 cookie/meta 单行
                # 宣称成功；_LEDGER_READY 仅是安装成本缓存。installed→照常快返回；
                # broken→清 READY、记警告（不修、不沿用旧 library_id），个人用途继续，
                # team 可信消费 fail-closed；absent→同路径换库或从未安装，失效 cookie
                # 缓存并走下方完整自愈（含账本安装）。库在本进程做完过 init_db、之后
                # 没变时，完整核对已经做过一遍，这里只再确认账本身份（_ledger_state）。
                try:
                    _tv_state = _ledger_state(conn, db_path, schema_version)
                except sqlite3.Error:
                    _tv_state = "broken"
                if _tv_state == "installed":
                    _LEDGER_READY.add(path)
                    return request_connections.keep(_OPENED_AS, db_path, conn)
                if _tv_state == "broken":
                    _LEDGER_READY.discard(path)
                    team_vote_ledger.note_broken_once(path)
                    return request_connections.keep(_OPENED_AS, db_path, conn)
                _MIGRATED_SCHEMAS.pop(path, None)
                _LEDGER_READY.discard(path)
            _ensure_tags_column(conn)  # 旧库自愈（幂等）：补齐 decisions.tags 列
            conn.executescript(_TITLE_DUPLICATE_SCHEMA)
            _ensure_stage2_tables(conn)  # 旧库自愈（幂等）：补建复筛三表（SPEC §14）
            conn.execute('CREATE TABLE IF NOT EXISTS decision_criteria (zotero_key TEXT PRIMARY KEY REFERENCES decisions(zotero_key) ON DELETE CASCADE, reference_json TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS stage2_decision_criteria (zotero_key TEXT PRIMARY KEY REFERENCES stage2_decisions(zotero_key) ON DELETE CASCADE, reference_json TEXT NOT NULL)')
            # S1a：持久票版本账本（team 专用）。两票表齐才装（本行之后两表均
            # 已保证存在；decisions 由 init_db 的 _SCHEMA 建，新库路径在此为
            # absent 无操作，由 init_db 挂点在 _SCHEMA 之后安装）。局部 catch
            # 仅包账本安装/验证调用（sqlite3.Error + VoteLedgerUnavailable，
            # §13.6），不吞 _SCHEMA/其他必要迁移/业务 SQL/连接所有权违约；
            # 失败清 READY、不标成功，个人用途照旧，team 可信消费 fail-closed，
            # 后续连接自动重试；broken 不自动修复、不沿用旧 library_id。
            try:
                _tv_state = team_vote_ledger.ledger_state(conn)
                if _tv_state == "installed":
                    _LEDGER_READY.add(path)
                elif _tv_state == "absent":
                    if team_vote_ledger.both_decision_tables_present(conn):
                        _tv_library_id = team_vote_ledger.install(conn)
                        if _tv_library_id:
                            _LEDGER_READY.add(path)
                else:  # broken
                    _LEDGER_READY.discard(path)
                    team_vote_ledger.note_broken_once(path)
            except (sqlite3.Error, team_vote_ledger.VoteLedgerUnavailable) as exc:
                _LEDGER_READY.discard(path)
                logging.getLogger(__name__).warning(
                    "db._connect(%s): 团队票版本账本安装/验证失败，已降级跳过"
                    "（个人用途继续，team 消费保持拒绝；后续连接将自动重试）：%r",
                    db_path, exc)
            _ensure_coding_tables(conn)  # 旧库自愈（幂等）：补建编码四表（SPEC §15.1）
            conn.executescript(_ANALYSIS_SCHEMA)
            conn.executescript(_GRADE_SCHEMA)  # 旧库自愈（幂等）：补建 GRADE 评估表（衍生产品规格 §0.5）
            _ensure_effect_schema(conn)
            from coscreen.analysis_storage import ensure_analysis_storage
            ensure_analysis_storage(conn)
            from coscreen.rob_storage import ensure_rob_storage
            ensure_rob_storage(conn)
            _add_column_if_missing(
                conn, "review_dose_curves", "input_json",
                "ALTER TABLE review_dose_curves ADD COLUMN input_json TEXT NOT NULL DEFAULT '{}'",
            )
            # 旧库自愈（幂等）：highlights 补 rects_json 列（SPEC §16 页面级标注）。
            # 函数所有者在 coscreen.fulltext（合同位置）；此处延迟导入以打破
            # 循环依赖（fulltext 反向复用本模块的连接工厂）。db -> review_workflow
            # 无环（后者仅依赖标准库），同样延迟导入以备将来引入反向依赖。
            from coscreen.fulltext import _ensure_rects_column  # noqa: PLC0415
            from coscreen.review_workflow import note_freshly_created  # noqa: PLC0415

            _ensure_rects_column(conn)
            if creating:
                # 登记「本进程新建的库」：workflow 迁移链据此跳过空库升级前备份
                # 与首建期逐事务 fsync（按文件身份生效，删除替换后自动失效）。
                note_freshly_created(path)
            if schema_version is not None:
                try:
                    _MIGRATED_SCHEMAS[path] = int(
                        conn.execute("PRAGMA schema_version").fetchone()[0]
                    )
                except (sqlite3.Error, TypeError, IndexError):
                    pass
        return request_connections.keep(_OPENED_AS, db_path, conn)
    except BaseException:
        conn.close()
        raise


def _require_borrowed_write_conn(conn) -> sqlite3.Connection:
    """S2-A1 借用写入口校验：三个 writer 的 ``conn`` 分支在任何 SQL 前调用。

    非法类型（非 ``sqlite3.Connection``）＝TypeError（编程错误，不降级、
    不开 fallback）；无活动事务＝RuntimeError（窗口事务编程契约，避免
    SQLite 对首条写语句隐式 BEGIN、不自行补 BEGIN）；已关闭连接的
    ``in_transaction`` 读取自然抛 ``sqlite3.ProgrammingError``——原样上抛
    不吞（§2.1/§8）。校验零 SQL、零连接管理；通过后原样返回该连接。
    """
    if not isinstance(conn, sqlite3.Connection):
        raise TypeError(
            f"conn must be sqlite3.Connection, got {type(conn).__name__!r}")
    if not conn.in_transaction:
        raise RuntimeError(
            "borrowed write conn requires an open transaction (conn.in_transaction)")
    return conn


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def is_coscreen_database(db_path: StrPath) -> bool:
    """该文件是否为可识别的文献库（r9 夜扫 b11·F2-78）。

    CLI 的 stats/export/restore/simulate 一旦拿到坏路径（目录、无权限）或
    任意非 SQLite 文件（如 ``fake.db`` 文本），底层 sqlite3 直接抛英文
    ``DatabaseError: file is not a database``/``unable to open database
    file`` 逃出 main → traceback + exit 1。把「可打开 + 至少含 articles
    表」做成显式预检，调用方据此打印中文错误并返回退出码 2。

    只读检查：不改库、不建库（不会在坏路径上留下空文件）。非 coscreen
    库（合法 SQLite 但无 articles 表）同样返回 False——向它写决策只会
    自带建表，让用户以为导入成功了别的库。
    """
    path = Path(db_path)
    if not path.is_file():
        return False
    try:
        # mode=ro：路径是目录/无权限时直接抛 OperationalError 而不是建库。
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='articles'"
            ).fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ValueError):
        return False
    return row is not None


#: init_db 的三件事（建表、装账本、迁移超长键）都成功做完的库：{库文件: 版本}。
#: 版本 = (结构版本, 文献目录版本, 账本身份)；三者都没变，这三件事就没有可做的。
_INITIALISED: dict[str, tuple[int, int, str]] = {}
_INITIALISED_LOCK = threading.Lock()
_INITIALISED_LIMIT = 512
#: 文献增删改时抬高目录版本的触发器（见 review_workflow._SCHEMA）。
_CATALOG_TRIGGERS = ("workflow_catalog_insert", "workflow_catalog_update",
                    "workflow_catalog_delete")


def _library_key(db_path: StrPath) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(db_path)))


def _catalogue_revision_on(conn: sqlite3.Connection) -> int | None:
    """文献目录版本；三个目录触发器没有都装在文献表上的库返回 None。

    触发器不全的库，文献增删改不留版本痕迹。触发器要装在 ``articles`` 上、定义里
    要提到目录版本才算数：文献表被人改名、另建一张同名表时，旧触发器跟着改名的
    表走，名字还在，却不再给新表的改动抬版本；被换成同名的空触发器时也是这样。
    这里只看定义的字面：有人手写一个提到目录版本、却并不抬版本的触发器，认不出来。
    """
    try:
        triggers = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND tbl_name='articles'"
            " AND name IN (?,?,?) AND instr(sql, 'catalog_revision')",
            _CATALOG_TRIGGERS).fetchone()[0]
        if triggers != len(_CATALOG_TRIGGERS):
            return None
        return int(conn.execute(
            "SELECT catalog_revision FROM workflow_state WHERE singleton=1").fetchone()[0])
    except (sqlite3.Error, TypeError, IndexError, ValueError):
        return None


def _structure_version_on(conn: sqlite3.Connection) -> int:
    """库的结构版本：建表、删表、改表、建删触发器之后都会变；只改数据的写入不变。"""
    return int(conn.execute("PRAGMA schema_version").fetchone()[0])


def _catalogue_and_ledger_on(conn: sqlite3.Connection) -> tuple[int, str] | None:
    """库的文献目录版本和账本身份；看不出文献变没变、或没有账本身份的库返回 None。

    账本身份是每个库安装账本时各得的随机值：换入库、账本被删都会变。
    """
    revision = _catalogue_revision_on(conn)
    if revision is None:
        return None
    try:
        library_id = conn.execute(
            "SELECT library_id FROM team_vote_revision_meta WHERE singleton=1").fetchone()
    except (sqlite3.Error, TypeError, IndexError):
        return None
    if library_id is None or library_id[0] is None:
        return None
    return revision, str(library_id[0])


def _library_version_on(conn: sqlite3.Connection) -> tuple[int, int, str] | None:
    """库现在的版本 = (结构版本, 文献目录版本, 账本身份)。

    结构版本随任何建表、删表、改表变化；靠这三样判断不了「变没变」的库返回
    None，只能每次做完整自检。
    """
    try:
        schema_version = int(conn.execute("PRAGMA schema_version").fetchone()[0])
    except (sqlite3.Error, TypeError, IndexError, ValueError):
        return None
    catalogue = _catalogue_and_ledger_on(conn)
    return None if catalogue is None else (schema_version, *catalogue)


def _ledger_state(conn: sqlite3.Connection, db_path: StrPath, schema_version: int) -> str:
    """账本状态：installed / broken / absent。

    本进程为这个库把建表、装账本、改键三件事做完的那一刻，账本完整核对过。
    之后只要结构、文献目录、账本身份都没变，就不再逐行核对账本，只确认账本
    身份还是同一个；有任何一样对不上，照旧完整核对。
    """
    if runtime_switches.LIBRARY_CHECK_ONCE:
        with _INITIALISED_LOCK:
            remembered = _INITIALISED.get(_library_key(db_path))
        if remembered is not None and remembered[0] == schema_version \
                and _catalogue_and_ledger_on(conn) == remembered[1:]:
            return "installed"
    return team_vote_ledger.ledger_state(conn)


def _library_version(db_path: StrPath) -> tuple[int, int, str] | None:
    """读库现在的版本：请求里有现成连接就用它，新开的连接也留给同一请求接着用。"""
    conn = request_connections.take(_OPENED_AS, db_path)
    if conn is None:
        if not os.path.exists(db_path):
            return None  # 文件不在：调用方照旧从头建库
        conn = _connect(db_path)
    with closing(conn):
        return _library_version_on(conn)


def _init_already_done(db_path: StrPath) -> bool:
    """上一次 init_db 成功之后库没有变过：同一结构、同一文献目录、同一账本。

    建表只在表被删改后才有可做的，超长键迁移只在文献增删改后才有可做的，
    装账本只在账本不在时才有可做的；装账本和迁移失败不会被记住，下次照旧重试。
    """
    with _INITIALISED_LOCK:
        remembered = _INITIALISED.get(_library_key(db_path))
    return remembered is not None and _library_version(db_path) == remembered


def _remember_initialised(db_path: StrPath) -> None:
    version = _library_version(db_path)
    if version is None:
        return
    with _INITIALISED_LOCK:
        key = _library_key(db_path)
        if len(_INITIALISED) >= _INITIALISED_LIMIT and key not in _INITIALISED:
            del _INITIALISED[next(iter(_INITIALISED))]  # 记得最久的先忘，用到时再做一遍
        _INITIALISED[key] = version


def init_db(db_path: StrPath) -> None:
    """建库建表（幂等，可重复调用）。"""
    if runtime_switches.LIBRARY_CHECK_ONCE and _init_already_done(db_path):
        return
    with closing(_connect(db_path)) as conn, conn:
        conn.executescript(_SCHEMA)
    # S1a：新库安装顺序＝_SCHEMA → ledger → 超长键迁移（超长键改写由已装
    # 触发器记账，旧 key 墓碑与新 key 行共存）。降级与下方超长键迁移同款：
    # 局部 catch 仅包账本调用（sqlite3.Error + VoteLedgerUnavailable），
    # 失败不阻断个人用途；team 可信消费 fail-closed，后续自动重试。
    ledger_installed = True
    try:
        _tv_library_id = team_vote_ledger.install_in_db(db_path)
        if _tv_library_id:
            _LEDGER_READY.add(Path(db_path).resolve())
    except (sqlite3.Error, team_vote_ledger.VoteLedgerUnavailable) as exc:
        ledger_installed = False
        _LEDGER_READY.discard(Path(db_path).resolve())
        logging.getLogger(__name__).warning(
            "init_db(%s): 团队票版本账本安装失败，已降级跳过（个人用途继续，"
            "team 消费保持拒绝；后续 init_db/_connect 将自动重试）：%r",
            db_path, exc)
    # MM6-03：存量超长键的幂等迁移。CLI import（cli.cmd_import）与 Web
    # 筛选员库访问（custom_backend._screener_db）都以本函数为入口，接在
    # 此处即覆盖两条产品路径；无超长键的正常库只做一次 SELECT、零写入。
    # MM9-26：迁移失败降级——迁移自检（差量外键违例、触发器注入等）失败时
    # 不再向上冒泡：_screener_db 每个请求都调 init_db，裸抛会让全部筛选端点
    # 500 重放且无旁路（库本身完好，仅超长键未迁移）。降级 = 记 WARNING 日志
    # + 跳过（库按 2.1.3 未迁移口径继续可用，下次 init_db 仍会重试迁移）；
    # 上方的建表 executescript 失败不在此列，照常抛出（schema 缺失不可降级）。
    keys_migrated = True
    try:
        migrate_overlong_keys(db_path)
    except (ValueError, sqlite3.Error) as exc:
        keys_migrated = False
        logging.getLogger(__name__).warning(
            "init_db(%s): 超长键迁移失败，已降级跳过（库按未迁移状态继续使用，"
            "后续 init_db 将自动重试）：%r", db_path, exc)
    # 降级跳过的两步下次还要重试，所以只有全部成功才记住「已做完」。
    if ledger_installed and keys_migrated:
        _remember_initialised(db_path)


# ---------------------------------------------------------------------------
# 存量超长键迁移（MM6-03）
# ---------------------------------------------------------------------------

def _article_key_reference_columns(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """发现库内所有语义上引用 ``articles.zotero_key`` 的 (表, 列, 追加条件)。

    数据驱动（以实际库内表结构为准，不维护易漂移的静态清单）：任意表中
    名为 zotero_key / source_key / keeper_key / canonical_key / staged_key /
    incoming_key 的列都是文献键引用（本仓全部表满足该约定，含
    analysis_storage / rob_storage / binary_arm_data / network_study_data /
    review_imports 等模块的自建表；canonical_key 仅存在于
    workflow_source_records / workflow_import_metadata，语义均为文章键；
    staged_key / incoming_key 仅存在于 workflow_source_records，是同一键的
    staged/incoming 别名——MM9-23：漏掉它们则迁移后
    batch_summary 的 ``canonical_key in (staged_key, incoming_key)`` 归属
    判定恒假，导入报告/导入历史的 activated_new_total 静默清零）。ref_id
    仅在 ``ref_type='active'`` 时是文章键
    （workflow_import_candidate_members 的 'record' 等其他 ref_type 存
    record id，绝不能误改），以追加 WHERE 条件限定。articles 自身的主键
    列除外（重命名单独处理），其 is_duplicate_of 指向保留条目键，同样
    要同步。
    """
    columns: list[tuple[str, str, str]] = []
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()]
    # 2.1.5 waveA 白名单（scan_dynamic_sql.whitelist，见下方 PRAGMA 行）：
    # PRAGMA 的表名是 SQLite 标识符，不能参数绑定；其值取自本库 sqlite_master
    # （库内元数据，非外部输入），语句文本保留原样。
    for table in tables:
        names = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        if table == "articles":
            if "is_duplicate_of" in names:
                columns.append(("articles", "is_duplicate_of", ""))
            continue
        for column in ("zotero_key", "source_key", "keeper_key", "canonical_key",
                       "staged_key", "incoming_key"):
            if column in names:
                columns.append((table, column, ""))
        if {"ref_id", "ref_type"} <= names:
            columns.append((table, "ref_id", "ref_type='active'"))
    return sorted(set(columns))


# JSON 文本列内的键引用（r1 评审·阻断项）：title_duplicate_reviews.
# members_json 冗余存成员键（与 title_duplicate_members 平行），撤销快照
# before/after_json 由 _title_review_snapshot 生成、内嵌成员键——迁移若只
# 改列名白名单，这些 JSON 滞留旧键：decide 对旧键查 articles 得 None →
# _title_review_snapshot 的 list(None) TypeError（整组 500 不可决策），
# undo 快照比较被判「已有后续变更」。
#
# MM9-21：workflow_screen_rounds.snapshot_json 是 {文章键: 指纹}——文章键
# 位于 JSON **对象键名**（带引号精确 token 可命中，指纹值不含键）。滞留
# 旧键时轮次 keys/pending_keys 全是库内已不存在的旧键：completed 永不
# 收敛、初筛队列被 round_keys 过滤为空、开启新轮次被 409 阻断。
#
# MM9-20：workflow_import_undo.before/after_json 是 import-review 的撤销
# 快照，滞留旧键时 available() 的「现算快照 == 库存 after_json」全等比较
# 永久失配（升级前最后一条撤销条目报废、POST /undo 409），restore() 还
# 会把 before_json 里的旧 canonical_key 回写。该两列走**结构感知**同步
# （见 _IMPORT_UNDO_SNAPSHOT_COLUMNS），不能用上面的盲替换：快照内嵌
# 真实表整行，库内同步过的键列/JSON 载荷列必须与库内逐字节一致，否则
# 全等比较同样失配。
#
# MM9-24（mm9_verify_g4 §5 confirmed）：真实表里还有一批「JSON 文本
# 载荷内嵌文章键」的列。改写面**不硬编码字段名**，而是按本次迁移实际改
# 写的列（references，即本次白名单发现结果）逐列定位：真实表哪个键列被
# 改了，载荷里同名列就跟着改。这样
# - 不会按「值字面等于旧键」误改 title/abstract 等非键字段（r2 评审阻塞
#   项：否则迁移后 decide_metadata 的 canonical 元数据比对失配 → 原本可
#   采纳的提议被新增拒绝为 409，违反 R2）；
# - articles.is_duplicate_of 这类「也在白名单里」的列，一旦出现在整行
#   载荷（before_json = dumps(articles 整行)）里会自动对齐（r3 评审第 2
#   条：此前只硬编码 zotero_key，造成「白名单改 N 列、载荷只改 1 列」的
#   静态不对称）。
#
# 入清单（真实引用，必须跟随迁移）：
# - workflow_source_records.article_json：``data['zotero_key'] = staged_key``
#   （review_imports.py:238），activate() 会拿它查出/新建文章
#   （review_imports.py:346-351）；滞留旧键会让激活路径把 313 键**重新
#   写回** articles。
# - workflow_import_metadata.before_json：``dumps(current)``（articles 整行，
#   review_imports.py:140）。
# - workflow_import_metadata.incoming_json：``dumps(article_json)``，同上。
#
# 明确**不入清单**（保持原值，理由是溯源契约而非遗漏）：
# - workflow_source_records.original_json：解析器原始载荷。模块契约
#   review_imports.py:4「Original payloads are immutable」；导入审查 CSV
#   亦承诺「preserving exact originals in the JSON column」
#   （custom_backend/review_imports_api.py:555-556）。
# - articles.raw_json（及其在所有载荷里的嵌套副本）：历史原始键的保留
#   本身就是 provenance——复审判定原文即「raw_json 里历史原始键保留
#   （可论证为 provenance，本应保留）」（mm9_verify_g4.md:205）。解析器
#   还明写把被降级的来源键保留在 raw['_demoted_source_key'] 供追溯
#   （csv_parser.py:505-508、ris_parser.py:314-317）。附带效果：articles
#   表因载荷同步产生的额外 UPDATE 归零，不再触发 workflow_catalog_update
#   （review_workflow.py:42-43）多一次 catalog_revision 递增。
# - workflow_import_metadata.accepted_json：只存 METADATA_FIELDS（无键，
#   review_imports.py:21、447-448）。
# - coding_freezes.records_json：由 300 上限的共识写入生成，物理上不可能
#   含超长键（coding_consensus.py:201）。
# - trace_events.subject_id：列不在白名单，且无产品写入路径能为超长键
#   产生 trace 事件（mm9_verify_g4.md:200）。
_JSON_KEY_PAYLOAD_COLUMNS: frozenset[tuple[str, str]] = frozenset({
    ("workflow_source_records", "article_json"),
    ("workflow_import_metadata", "before_json"),
    ("workflow_import_metadata", "incoming_json"),
})

_JSON_KEY_REFERENCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("title_duplicate_reviews", "members_json"),
    ("title_duplicate_undo", "before_json"),
    ("title_duplicate_undo", "after_json"),
    ("workflow_import_undo", "before_json"),
    ("workflow_import_undo", "after_json"),
    ("workflow_screen_rounds", "snapshot_json"),
    *_JSON_KEY_PAYLOAD_COLUMNS,
)

#: MM9-20：workflow_import_undo 快照列集合——按本次迁移对真实表实际改写
#: 的键列集（migrate_overlong_keys 的 references）做结构感知同步，而非全
#: 文 token 盲替换（理由见 _JSON_KEY_REFERENCE_COLUMNS 注释）。
_IMPORT_UNDO_SNAPSHOT_COLUMNS: frozenset[tuple[str, str]] = frozenset({
    ("workflow_import_undo", "before_json"),
    ("workflow_import_undo", "after_json"),
})

#: 2.1.5 waveA：JSON 键引用列的读写 SQL 在下面循环里以**逐条字符串字面量**
#: 按 (表, 列) 选择（表名/列名是 SQLite 标识符，不能参数绑定；其来源是上面的
#: 模块内固定枚举，不把任何外部输入放进标识符位）。


def _sync_import_undo_snapshot_text(
    text: str,
    renames: list[tuple[str, str]],
    references: list[tuple[str, str, str]],
    signatures: dict[str, str] | None = None,
) -> str:
    """MM9-20：按库内列同步的键位改写 workflow_import_undo 快照文本。

    快照（coscreen.import_review_undo.snapshot）内嵌 workflow_import_
    candidates / workflow_source_records / workflow_import_metadata /
    workflow_metadata_acceptances 的整行字典，以及 ``{zotero_key,
    **metadata}`` 的文章投影。available() 以「现算快照 == 库存 after_json」
    **全等**判定可撤销性，因此快照文本必须与库内迁移逐位一致：本次迁移
    对真实表改写了哪些键列（references，列名白名单将来扩展会自动跟进），
    快照就只改哪些键位；真实表的 JSON 载荷列（_JSON_KEY_PAYLOAD_COLUMNS，
    MM9-24）内嵌在快照里的是同源字符串副本，必须走与真实列**同一函数**
    （_rewrite_payload_key_fields，同一 columns 集合）改写——同输入同输出，
    否则全等比较同样失配。同理，candidates 段内嵌的 ``signature`` 在真实
    行已被 _refresh_candidate_signatures 重算，此处按同一公式重算快照里
    的成员集（r3 评审阻塞项：不跟进则升级后最后一条 candidate/bulk 撤销
    永久失效）。库内未触及的位置原样保留。restore() 依据改写后的
    before_json 回写，落库的同样是迁移后新键。重排使用与写入侧
    （coscreen.review_imports.dumps）完全相同的序列化参数；解析失败的
    历史脏载荷原样返回——迁移不得因此失败。
    """
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return text
    if not isinstance(payload, dict):
        return text
    mapping = dict(renames)
    signatures = signatures or {}
    renamed: dict[str, set[str]] = {}
    key_columns: set[str] = set()
    for table, column, _condition in references:
        renamed.setdefault(table, set()).add(column)
        key_columns.add(column)
    # articles 的主键列不在 references 内（references 只列外键/引用列），
    # 但整行载荷里同样以 zotero_key 呈现——并入键位集合。
    key_columns.add("zotero_key")
    payloads: dict[str, set[str]] = {}
    for table, column in _JSON_KEY_PAYLOAD_COLUMNS:
        payloads.setdefault(table, set()).add(column)
    changed = False
    sections = (
        ("candidates", "workflow_import_candidates"),
        ("records", "workflow_source_records"),
        ("proposals", "workflow_import_metadata"),
        ("acceptances", "workflow_metadata_acceptances"),
    )
    for section, table in sections:
        items = payload.get(section)
        if not isinstance(items, list):
            continue
        columns = renamed.get(table, ())
        embedded = payloads.get(table, ())
        # r3 评审阻塞项：candidate 快照内嵌整行（含 signature），而真实行的
        # signature 已被 _refresh_candidate_signatures 重算。快照里没有成员
        # 列表，无法就地重算，故按候选 id 取库内**重算后**的真实值注入，
        # 保证两边逐位一致，否则 available() 的全等比较失配（升级后最后
        # 一条 candidate/bulk 撤销永久失效）。
        sig_candidate = section == "candidates"
        for item in items:
            if not isinstance(item, dict):
                continue
            if sig_candidate:
                fresh = signatures.get(item.get("id"))
                if fresh is not None and item.get("signature") != fresh:
                    item["signature"] = fresh
                    changed = True
            for column in sorted(columns):
                value = item.get(column)
                if isinstance(value, str) and value in mapping:
                    item[column] = mapping[value]
                    changed = True
            for column in sorted(embedded):
                value = item.get(column)
                if not isinstance(value, str):
                    continue
                new_value = _rewrite_payload_key_fields(value, renames, key_columns)
                if new_value != value:
                    item[column] = new_value
                    changed = True
    items = payload.get("articles")
    if isinstance(items, list):
        # 文章投影的键列即被重命名的 articles 主键本身（不在 references
        # 内——references 只列外键/引用列），单独按映射处理。
        for item in items:
            if (isinstance(item, dict) and isinstance(item.get("zotero_key"), str)
                    and item["zotero_key"] in mapping):
                item["zotero_key"] = mapping[item["zotero_key"]]
                changed = True
    if not changed:
        return text
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _rewrite_payload_key_fields(
    text: str, renames: list[tuple[str, str]], columns: set[str],
) -> str:
    """MM9-24：结构感知改写 JSON 载荷里**列名命中 references 的键位**。

    ``columns`` 是本次迁移对真实表实际改写的列名集合（由 references 派生，
    含 zotero_key / is_duplicate_of 等）；只有**同名列**的值命中旧键时才
    改写，其余字段（title/abstract/raw_json 等）逐字节保留：
    - 按值字面相等做全文替换会把 title/abstract 一并改写，使迁移后
      ``decide_metadata`` 的 canonical 元数据比对失配、原本可采纳的提议
      被新增拒绝（r2 评审阻塞项，违反 R2）；
    - 按列名而非硬编码单个字段，则白名单将来新增任何键列（如
      articles.is_duplicate_of，它在整行 before_json 里）都会自动对齐，
      不会留下「白名单改 N 列、载荷只改 1 列」的不对称（r3 评审第 2 条）。

    未命中时返回原文本（逐字节不变，避免无谓重排）；命中时按写入侧
    （coscreen.review_imports.dumps）完全相同的序列化参数重排，保证真实
    列与撤销快照内嵌副本同输入同输出（MM9-20 全等比较的前提）。解析
    失败的历史脏载荷原样返回——迁移不得因此失败。
    """
    if not text:
        return text
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return text
    if not isinstance(payload, dict):
        return text
    mapping = dict(renames)
    changed = False
    for column in columns:
        value = payload.get(column)
        if isinstance(value, str) and value in mapping:
            payload[column] = mapping[value]
            changed = True
    if not changed:
        return text  # 未命中：逐字节原样
    try:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          allow_nan=False)
    except ValueError:
        # 历史载荷含 NaN/Infinity：重排会失败。原样返回而不是让整个迁移
        # 失败（迁移失败会被 init_db 降级为每次请求的 WARNING 重放）。
        return text


def _rewrite_key_tokens(text: str, renames: list[tuple[str, str]]) -> str:
    """把 JSON 文本中的键字面量按 renames 做带引号精确 token 替换。

    仅用于 _JSON_KEY_REFERENCE_COLUMNS 中的**成员键快照**列
    （title_duplicate_*、workflow_screen_rounds.snapshot_json）——这些
    列里旧键只可能以键/值的身份出现，且没有可结构化的载体。真实表的
    JSON 载荷列走 :func:`_rewrite_payload_key_fields`，绝不走本函数
    （理由见该函数 docstring）。

    json.dumps 两种 ensure_ascii 编码各生成一份 token（members_json 写入
    用 ensure_ascii=False、撤销快照用默认 True）；不解析、不重排、不改
    其余字节，未命中即原样；幂等（第二次运行旧 token 不再出现）。撤销
    快照把 members_json 整段**再编码一层**（JSON 字符串内的 JSON，键周围
    的引号被转义成 \\"），故对每个 token 同时生成转义形态变体
    （json.dumps(token)[1:-1]）一并替换。
    """
    for old, new in renames:
        for ensure_ascii in (True, False):
            token_old = json.dumps(old, ensure_ascii=ensure_ascii)
            token_new = json.dumps(new, ensure_ascii=ensure_ascii)
            if token_old == token_new:
                continue
            variants = [(token_old, token_new)]
            # 嵌套编码层（快照内的 members_json 段）：引号被转义
            variants.append((json.dumps(token_old)[1:-1],
                             json.dumps(token_new)[1:-1]))
            for v_old, v_new in variants:
                text = text.replace(v_old, v_new)
    return text


def _json_key_reference_rows(conn: sqlite3.Connection, table: str, column: str) -> list:
    """按模块内固定枚举选择只读 SQL（逐条字面量，标识符不拼接）。"""
    if (table, column) == ("title_duplicate_reviews", "members_json"):
        return conn.execute(
            'SELECT rowid, "members_json" FROM "title_duplicate_reviews"'
        ).fetchall()
    if (table, column) == ("title_duplicate_undo", "before_json"):
        return conn.execute(
            'SELECT rowid, "before_json" FROM "title_duplicate_undo"'
        ).fetchall()
    if (table, column) == ("title_duplicate_undo", "after_json"):
        return conn.execute(
            'SELECT rowid, "after_json" FROM "title_duplicate_undo"'
        ).fetchall()
    if (table, column) == ("workflow_import_undo", "before_json"):
        return conn.execute(
            'SELECT rowid, "before_json" FROM "workflow_import_undo"'
        ).fetchall()
    if (table, column) == ("workflow_import_undo", "after_json"):
        return conn.execute(
            'SELECT rowid, "after_json" FROM "workflow_import_undo"'
        ).fetchall()
    if (table, column) == ("workflow_screen_rounds", "snapshot_json"):
        return conn.execute(
            'SELECT rowid, "snapshot_json" FROM "workflow_screen_rounds"'
        ).fetchall()
    if (table, column) == ("workflow_import_metadata", "before_json"):
        return conn.execute(
            'SELECT rowid, "before_json" FROM "workflow_import_metadata"'
        ).fetchall()
    if (table, column) == ("workflow_source_records", "article_json"):
        return conn.execute(
            'SELECT rowid, "article_json" FROM "workflow_source_records"'
        ).fetchall()
    if (table, column) == ("workflow_import_metadata", "incoming_json"):
        return conn.execute(
            'SELECT rowid, "incoming_json" FROM "workflow_import_metadata"'
        ).fetchall()
    return []


def _update_json_key_reference(
    conn: sqlite3.Connection, table: str, column: str, new_text: str, rowid: int
) -> None:
    """按模块内固定枚举选择改写 SQL（逐条字面量，标识符不拼接）。"""
    if (table, column) == ("title_duplicate_reviews", "members_json"):
        conn.execute(
            'UPDATE "title_duplicate_reviews" SET "members_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("title_duplicate_undo", "before_json"):
        conn.execute(
            'UPDATE "title_duplicate_undo" SET "before_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("title_duplicate_undo", "after_json"):
        conn.execute(
            'UPDATE "title_duplicate_undo" SET "after_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("workflow_import_undo", "before_json"):
        conn.execute(
            'UPDATE "workflow_import_undo" SET "before_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("workflow_import_undo", "after_json"):
        conn.execute(
            'UPDATE "workflow_import_undo" SET "after_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("workflow_screen_rounds", "snapshot_json"):
        conn.execute(
            'UPDATE "workflow_screen_rounds" SET "snapshot_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("workflow_import_metadata", "before_json"):
        conn.execute(
            'UPDATE "workflow_import_metadata" SET "before_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("workflow_source_records", "article_json"):
        conn.execute(
            'UPDATE "workflow_source_records" SET "article_json"=? WHERE rowid=?',
            (new_text, rowid))
    elif (table, column) == ("workflow_import_metadata", "incoming_json"):
        conn.execute(
            'UPDATE "workflow_import_metadata" SET "incoming_json"=? WHERE rowid=?',
            (new_text, rowid))


def _sync_json_key_references(
    conn: sqlite3.Connection, renames: list[tuple[str, str]],
    references: list[tuple[str, str, str]] | None = None,
) -> int:
    """把 JSON 文本列中的键引用同步为迁移后新键，返回更新的行数。

    按列的性质分三条路径：
    - ``_JSON_KEY_PAYLOAD_COLUMNS``（MM9-24 真实表载荷）走结构感知的
      :func:`_rewrite_payload_key_fields`——只改**列名命中本次 references**
      的键位，不碰 title/abstract 等非键字段，也不碰原始溯源载荷（理由见
      该函数与清单处注释）。
    - 其余列（成员键快照）走 :func:`_rewrite_key_tokens`。
    - ``_IMPORT_UNDO_SNAPSHOT_COLUMNS`` 例外：走 :func:`_sync_import_undo_
      snapshot_text`——该快照内嵌真实表整行，必须与库内迁移保持逐位一致
      （键列随 references、内嵌载荷随同一 _rewrite_payload_key_fields 与
      同一 columns 集合、candidate 的 signature 按同一映射注入），否则
      破坏 available() 的全等比较（MM9-20）。
    """
    updated = 0
    existing = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    # 候选签名映射（按**迁移后**的成员集计算；列同步已在上游完成）：
    # 快照侧按它注入，真实行侧由 _refresh_candidate_signatures 写回。
    signatures = _candidate_signatures_map(conn)
    for table, column in _JSON_KEY_REFERENCE_COLUMNS:
        if table not in existing:
            continue
        structured = (table, column) in _IMPORT_UNDO_SNAPSHOT_COLUMNS
        payload = (table, column) in _JSON_KEY_PAYLOAD_COLUMNS
        rows = _json_key_reference_rows(conn, table, column)
        for rowid, text in rows:
            if not isinstance(text, str):
                continue
            if structured:
                new_text = _sync_import_undo_snapshot_text(
                    text, renames, references or [], signatures)
            elif payload:
                new_text = _rewrite_payload_key_fields(
                    text, renames, _payload_key_columns(references or []))
            else:
                new_text = _rewrite_key_tokens(text, renames)
            if new_text != text:
                _update_json_key_reference(conn, table, column, new_text, rowid)
                updated += 1
    return updated


def _candidate_signature(refs: list[tuple[str, str]] | set[tuple[str, str]]) -> str:
    """workflow_import_candidates.signature 的规范公式（与写入侧一致）。

    coscreen/review_imports.add_candidate 以 ``sha256(dumps(sorted(refs)))``
    生成签名（review_imports.py:144-145，dumps 为 ensure_ascii=False、
    sort_keys=True、allow_nan=False 的 JSON）。跨模块不能直接复用该函数
    （review_imports 依赖本模块，反向导入会成环），故在此按同一公式实现，
    并共用同一排序/序列化参数。
    """
    return hashlib.sha256(
        json.dumps(sorted(refs), ensure_ascii=False, sort_keys=True,
                   allow_nan=False).encode()).hexdigest()


def _payload_key_columns(references: list[tuple[str, str, str]]) -> set[str]:
    """载荷改写用的列名集合：本次迁移实际改写的列 + articles 主键列名。"""
    return {column for _table, column, _condition in references} | {"zotero_key"}


def _candidate_signatures_map(conn: sqlite3.Connection) -> dict[str, str]:
    """候选 id → 按**当前（迁移后）**成员集重算的签名；无候选表时为空。"""
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if not {"workflow_import_candidates",
            "workflow_import_candidate_members"} <= tables:
        return {}
    result: dict[str, str] = {}
    for candidate_id, in conn.execute(
            'SELECT id FROM workflow_import_candidates'):
        refs = [(row[0], row[1]) for row in conn.execute(
            'SELECT ref_type, ref_id FROM workflow_import_candidate_members '
            'WHERE candidate_id=?', (candidate_id,))]
        result[candidate_id] = _candidate_signature(refs)
    return result


def _refresh_candidate_signatures(conn: sqlite3.Connection) -> int:
    """MM9-24 同源：ref_id 迁移后重算 workflow_import_candidates.signature。

    签名覆盖成员集（含被迁移的 ref_id）；不同步则 ``add_candidate`` 的
    「同成员集 → 复用既有候选」不变式失效：重导时同一组冲突再插一行
    重复候选（r2 评审第 3 条）。按当前成员集重算，与旧值相同则不写
    （幂等）。候选集全等意味着迁移没有改变成员语义，因此重算不引入新的
    判定口径。
    """
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if not {"workflow_import_candidates",
            "workflow_import_candidate_members"} <= tables:
        return 0  # 纯 db schema 库（未跑过 review_imports.migrate）：无候选表
    rows = conn.execute(
        'SELECT id, signature FROM workflow_import_candidates').fetchall()
    fresh_map = _candidate_signatures_map(conn)
    updated = 0
    for candidate_id, signature in rows:
        fresh = fresh_map[candidate_id]
        if fresh != signature:
            conn.execute(
                'UPDATE workflow_import_candidates SET signature=? WHERE id=?',
                (fresh, candidate_id))
            updated += 1
    return updated


def migrate_overlong_keys(db_path: StrPath) -> int:
    """一次性幂等迁移（MM6-03）：把库内超长（>KEY_MAX_LEN）来源键重命名
    为现行公式的合规键，并在同一事务内同步全部引用。

    - 背景：G-02 截断之前生成的消歧键可达 301-313（serial 形态更长）
      字符，SQLite 照常入库、文章列表可见，但 Web 决策/全文/编码端点的
      ``DecisionIn``/``_KEY_RE`` 契约（≤300）对其 422/400——文献成为
      不可推进的死锁行。按复审建议的「重命名不丢数据」修法落地。
    - 目标键 = :func:`coscreen.dedup.compliant_key_for_overlong`（截断+
      哈希后缀形态）：与重导管线的截断候选键一致，迁移后的行重导继续走
      更新路径（与 MM6-04 的沿用链衔接）；目标键被既有行占用时按 serial
      确定性重试，绝不覆盖既有行。
    - 同步范围（r1 评审返修后如实声明）：
      (a) 列名白名单：任意表的 zotero_key / source_key / keeper_key /
          canonical_key / staged_key / incoming_key 列 +
          articles.is_duplicate_of（数据驱动发现，覆盖全部 REFERENCES
          articles 外键列及 review_imports 的 canonical_key；staged_key/
          incoming_key 仅 workflow_source_records 持有——MM9-23：漏掉则
          batch_summary 的 ``canonical_key in (staged_key, incoming_key)``
          归属判定迁移后恒假，导入报告/历史的 activated_new_total 静默
          清零）；
      (b) 条件列：workflow_import_candidate_members.ref_id 仅
          ref_type='active' 行（文章键），'record' 等其他 ref_type 存
          record id，绝不能误改；
      (c) JSON 文本列：title_duplicate_reviews.members_json 与
          title_duplicate_undo 的 before/after_json 快照（带引号精确
          token 替换，不解析不重排）；workflow_screen_rounds.snapshot_json
          （{文章键: 指纹}，键在对象键名位——MM9-21，滞留旧键则轮次
          keys/pending_keys 全为库内不存在的旧键，completed 永不收敛且
          阻塞新轮次）；workflow_import_undo 的 before/after_json
          （MM9-20，结构感知：快照内嵌真实表整行，键位随库内列同步、
          内嵌载荷走同一 _rewrite_payload_key_fields，保证 available()
          的全等比较通过、restore() 回写落在迁移后新键上）；真实表 JSON
          载荷列 _JSON_KEY_PAYLOAD_COLUMNS（MM9-24：article_json/
          before_json/incoming_json）——**只改顶层 zotero_key 键位**，
          不按值字面相等做全文替换（否则 title/abstract 恰等于旧键时被
          改写，迁移后 decide_metadata 的 canonical 比对失配、原本可采纳
          的提议被新增拒绝为 409，违反 R2；r2 评审阻塞项）。原始溯源载荷
          明确排除、保持原值：workflow_source_records.original_json、
          articles.raw_json 及其嵌套副本、raw['_demoted_source_key']
          （review_imports.py:4「Original payloads are immutable」、
          review_imports_api.py:555-556、csv_parser.py:505-508、
          mm9_verify_g4.md:205）。漏掉 (c) 会让标题候选组 decide/undo 对
          滞留旧键查无行而 500（r1 评审阻断项）、升级前最后一条
          import-review 撤销条目永久失效（POST /undo 409）、复筛轮次永不
          收敛、导入计数半迁移（MM9-23）；
      (d) 派生值重算：workflow_import_candidates.signature 是成员集
          （含被迁移的 ref_id）的哈希（review_imports.py:144-145），
          不重算则 add_candidate 去重不变式失效、重导产生重复候选
          （_refresh_candidate_signatures）。
    - 外键自检按**差量**判定（r1 评审中低项）：迁移前先快照全库
      ``PRAGMA foreign_key_check`` 结果，迁移后仅**新增**违例才回滚报错；
      与本次重命名无关的既存悬挂外键保持原样（不修不删不阻断）——
      否则一条历史脏数据会让挂在 init_db 尾部的迁移在每个 Web 请求上
      重复 raise，整库接口永久 500 且无旁路。
    - 幂等/零损：仅键长 >KEY_MAX_LEN 的行被重命名；行数与决策/高亮/编码
      等附属数据全部原样保留，只替换键值；无超长键的库**只读不写**
      （先 SELECT、命中为空即返回，主库文件逐字节零变化）。
    - 可见副作用：`articles` 的主键行本身就是超长键行，重命名必然触发
      ``workflow_catalog_update``（review_workflow.py:42-43）→
      ``catalog_revision`` 递增一次，客户端会据此做一次全量目录重同步。
      JSON 载荷同步**只 UPDATE 非 articles 表**（original_json/raw_json
      已排除，见 (c)），因此不再额外递增（r2 评审第 4 条：此前
      articles.raw_json 的改写会多触发一次）。字段名/数值不变的行不写。
    :return: 本次重命名的键数（0 = 无需迁移）。
    """
    with closing(_connect(db_path)) as conn:
        overlong = [row[0] for row in conn.execute(
            "SELECT zotero_key FROM articles "
            "WHERE length(zotero_key) > ? ORDER BY zotero_key", (KEY_MAX_LEN,)
        ).fetchall()]
        if not overlong:
            return 0  # 正常库：零写入（主库文件逐字节不变）
        references = _article_key_reference_columns(conn)
        # review67 L-06：occupied/taken 合一。撞键判定（下方循环）只读取本
        # 集合；原先另有一个 occupied 集合在目标计算后的第二循环里做
        # discard(old)/add(target) 回写，但此后无任何读取方，属死存储，已删
        # （行为不变：撞键判定此前就基于 taken 的快照完成）。
        taken = {row[0] for row in conn.execute(
            "SELECT zotero_key FROM articles").fetchall()}
        renames: list[tuple[str, str]] = []
        # r9 夜扫 b12·F3-37：合规目标必须先按**单键**计算，再检查是否与
        # 既有行/其他迁移目标撞键。反例：两条仅第 288 位之后不同、尾 12hex
        # 相同的超长来源键按历史形态截断会折叠到同一 300 目标，后到者只能
        # 拿 serial ``-2`` 目标——该目标取决于库里是否有兄弟键，违反
        # compliant_key_for_overlong 的「确定性、可重算」。
        # 修法：撞键（且不是与自身旧键比较）时改用 fresh_key_for_overlong
        # ——全键 sha256 后缀，单键可重算、互不折叠；目标仍与既有行撞键时
        # 才按 serial 重试。
        chosen: dict[str, str] = {}
        for old in overlong:
            target = compliant_key_for_overlong(old)
            if target in taken:
                # 折叠/占用：改用只依赖本键的 fresh 目标
                fresh = fresh_key_for_overlong(old)
                if fresh not in taken:
                    target = fresh
            serial = 2
            first_choice = target
            while target in taken:  # 确定性 serial 重试
                if first_choice == compliant_key_for_overlong(old):
                    target = fresh_key_for_overlong(old, serial)
                else:
                    target = compliant_key_for_overlong(old, serial)
                serial += 1
            taken.add(target)
            chosen[old] = target
        renames.extend((old, chosen[old]) for old in overlong)
        # 既存悬挂外键快照（差量自检基线，见 docstring）：不阻断、不修复
        pre_violations = {tuple(row) for row in conn.execute(
            "PRAGMA foreign_key_check").fetchall()}
        conn.execute("PRAGMA foreign_keys=OFF")  # 键重命名无 ON UPDATE CASCADE
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Renaming a key changes the row a payload rebuild resolves through
            # (and the key text the copies carry). Store blank payload copies
            # back before any rename so they keep their pre-migration values.
            from coscreen import source_record_storeback
            source_record_storeback.store_back_article_copies(
                conn, [old for old, _ in renames])
            for old, new in renames:
                conn.execute(
                    "UPDATE articles SET zotero_key=? WHERE zotero_key=?",
                    (new, old))
            # 2.1.5 waveA 白名单（scan_dynamic_sql.whitelist）：待改写的表/列
            # 来自本次迁移从 sqlite_master 发现的实际库结构（内部元数据，
            # 非外部输入），标识符不能参数绑定；数据值全部走 ? 绑定。
            for table, column, condition in references:
                for old, new in renames:
                    conn.execute(
                        f'UPDATE "{table}" SET "{column}"=? '
                        f'WHERE "{column}"=?' + (f" AND {condition}" if condition else ""),
                        (new, old))
            # 顺序说明：ref_id 等键列已在上面的 references 循环里同步完毕，
            # 因此 _candidate_signatures_map 看到的是迁移后成员集——
            # 真实行与撤销快照两侧都取同一份结果，available() 的全等比较
            # 才成立（r3 评审阻塞项）。
            _refresh_candidate_signatures(conn)
            _sync_json_key_references(conn, renames, references)
            new_violations = {tuple(row) for row in conn.execute(
                "PRAGMA foreign_key_check").fetchall()} - pre_violations
            if new_violations:
                raise ValueError(
                    "超长键迁移引入新的外键违例（已回滚，库未被修改）："
                    f"{sorted(new_violations)[:3]!r} —— 请检查引用表数据后重试。"
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
        return len(renames)


# ---------------------------------------------------------------------------
# meta
# ---------------------------------------------------------------------------

def set_meta(db_path: StrPath, key: str, value: str) -> None:
    with closing(_connect(db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def get_meta(db_path: StrPath, key: str) -> str | None:
    with closing(_connect(db_path)) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# articles
# ---------------------------------------------------------------------------

def _row_to_article(row: tuple) -> Article:
    return Article.from_dict(dict(zip(_ARTICLE_COLUMNS, row)))


def upsert_articles(
    db_path: StrPath,
    articles: list[Article],
    duplicate_pairs: list[DuplicatePair],
    title_review_groups: list[dict] | None = None,
    *, conn: sqlite3.Connection | None = None, preserve_existing: bool = False,
) -> ImportSummary:
    """写入一批文献；重复条目也入库（is_duplicate_of 指向保留条目）。

    - 新条目按全局递增 import_order 追加；
    - 已存在条目（zotero_key 命中）刷新内容字段，import_order 保持不变；
    - 重复导入同一文件是幂等的：行数不变、顺序不变，n_existing 计数命中行。
    整个批次在一个事务内完成（原子提交）。
    ``conn`` joins the caller transaction without committing it.
    ``preserve_existing`` leaves every existing article column untouched.
    """
    if conn is None:
        with closing(_connect(db_path)) as owned:
            # r9 夜扫 b12·F3-31：``SELECT MAX(import_order)`` 原先在 autocommit
            # 下先读、首个 INSERT 才隐式开事务——并发导入可读到同一旧值，
            # 产生重复排序键（import_order 无 UNIQUE）。读取与写入必须同处
            # 一个 BEGIN IMMEDIATE 写事务：先取库级写锁再读 MAX，第二个写者
            # 排队到第一个提交后才读，天然串行化。这里不引入进程内全局锁，
            # 单进程正常路径只是多一次事务边界（R2 行为不变）。
            owned.execute("BEGIN IMMEDIATE")
            try:
                summary = upsert_articles(
                    db_path, articles, duplicate_pairs, title_review_groups,
                    conn=owned, preserve_existing=preserve_existing)
                owned.commit()
            except BaseException:
                owned.rollback()
                raise
            return summary
    # dup_key -> kept_key；并解析链式指向（A->B->C 解析为 A->C），兜底外部传入的配对。
    # 自指配对（dup_key == kept_key，即同 zotero_key 的重复行）不产生标记：
    # 两行在主键 upsert 时自然合并为一条，幸存行是"保留条目"而非重复条目。
    # Refreshing an existing row rewrites the bibliographic columns a payload
    # rebuild reads. Store blank payload copies back first so they keep the
    # pre-refresh values; columns that already hold content are not touched.
    if not preserve_existing and articles:
        from coscreen import source_record_storeback
        source_record_storeback.store_back_article_copies(
            conn, [art.zotero_key for art in articles])
    raw_map = {p.dup_key: p.kept_key for p in duplicate_pairs}
    resolved: dict[str, str] = {}
    for dup, target in raw_map.items():
        seen = {dup}
        while target in raw_map and target not in seen:
            seen.add(target)
            target = raw_map[target]
        if dup != target:
            resolved[dup] = target

    n_new = 0
    n_existing = 0
    row = conn.execute(
        "SELECT COALESCE(MAX(import_order), -1) FROM articles"
    ).fetchone()
    next_order = row[0] + 1
    for art in articles:
        dup_of = resolved.get(art.zotero_key)
        d = art.to_dict()
        values = [d[col] for col in _ARTICLE_COLUMNS]
        exists = conn.execute(
            "SELECT is_duplicate_of FROM articles WHERE zotero_key = ?", (art.zotero_key,)
        ).fetchone()
        if exists is None:
            conn.execute(
                _INSERT_ARTICLE, (*values, dup_of, next_order)
            )
            next_order += 1
            n_new += 1
        elif preserve_existing:
            n_existing += 1
        else:
            # Refreshing imported content must not undo an earlier exact or
            # manually confirmed title-duplicate decision.
            kept_duplicate_of = dup_of if dup_of is not None else exists[0]
            conn.execute(
                "UPDATE articles SET item_type=?, title=?, authors=?, journal=?, "
                "year=?, doi=?, abstract=?, url=?, source_format=?, raw_json=?, "
                "content_hash=?, is_duplicate_of=? WHERE zotero_key=?",
                (*values[1:], kept_duplicate_of, art.zotero_key),
            )
            n_existing += 1

    now = _now()
    for group in title_review_groups or []:
        members = group["members"]
        member_keys = {m["zotero_key"] for m in members}
        pending_rows = conn.execute(
            "SELECT review_id,normalized_title,members_json FROM title_duplicate_reviews "
            "WHERE status IN ('pending','undecided') ORDER BY created_at"
        ).fetchall()
        prior_rows = []
        for prior in pending_rows:
            prior_members = json.loads(prior[2])
            prior_keys = {m["zotero_key"] for m in prior_members}
            if prior[1] == group["normalized_title"] or member_keys.intersection(prior_keys):
                prior_rows.append((prior, prior_members))
        if prior_rows:
            first_prior = prior_rows[0][0]
            review_id = first_prior[0]
            merged: dict[str, dict] = {}
            for _, prior_members in prior_rows:
                merged.update({m["zotero_key"]: m for m in prior_members})
            for member in members:
                old = merged.get(member["zotero_key"])
                if old:
                    old["imported_in_batch"] = bool(
                        old["imported_in_batch"] or member["imported_in_batch"]
                    )
                    if member.get("match_kind") == "fuzzy":
                        old["match_kind"] = "fuzzy"
                else:
                    merged[member["zotero_key"]] = member
            members = list(merged.values())
            conn.execute(
                "UPDATE title_duplicate_reviews SET normalized_title=?,members_json=?,updated_at=? "
                "WHERE review_id=?",
                (first_prior[1], json.dumps(members, ensure_ascii=False, allow_nan=False),
                 now, review_id),
            )
            for prior, _ in prior_rows[1:]:
                conn.execute(
                    "DELETE FROM title_duplicate_reviews WHERE review_id=?", (prior[0],)
                )
                # r9 夜扫 b04·F3-33：被合并删除的 prior 组的撤销条目必须同时
                # 消费（undo=1）。否则该条目永远占据 actor 的「最新未消费」
                # 位置且永不置 undone，撤销永久抛「相关记录已有后续变更」，
                # 更早的撤销条目也全部不可达（死条目阻塞）。
                conn.execute(
                    "UPDATE title_duplicate_undo SET undone=1 WHERE review_id=? AND undone=0",
                    (prior[0],),
                )
            # 兜底：历史遗留的、指向已不存在 review 的死条目一次性消费，避免
            # 升级前产生的死条目继续阻塞（本函数是唯一写入 undo 表的入口之一）。
            conn.execute(
                "UPDATE title_duplicate_undo SET undone=1 WHERE undone=0 AND review_id NOT IN "
                "(SELECT review_id FROM title_duplicate_reviews)"
            )
        else:
            review_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO title_duplicate_reviews "
                "(review_id,normalized_title,status,members_json,created_at,updated_at) "
                "VALUES (?,?, 'pending', ?,?,?)",
                (review_id, group["normalized_title"],
                 json.dumps(members, ensure_ascii=False, allow_nan=False), now, now),
            )
        conn.executemany(
            "INSERT INTO title_duplicate_members "
            "(review_id,zotero_key,imported_in_batch) VALUES (?,?,?) "
            "ON CONFLICT(review_id,zotero_key) DO UPDATE SET "
            "imported_in_batch=MAX(imported_in_batch,excluded.imported_in_batch)",
            [(review_id, m["zotero_key"], int(bool(m["imported_in_batch"])))
             for m in members],
        )

    return ImportSummary(
        n_imported=len(articles),
        n_duplicates=sum(1 for a in articles if a.zotero_key in resolved),
        n_new=n_new,
        n_existing=n_existing,
    )


def list_articles(db_path: StrPath, include_duplicates: bool = False) -> list[Article]:
    """按 import_order 列出文献；默认过滤掉重复条目。

    ``include_duplicates=True`` 时每行以**附加属性** ``is_duplicate_of``
    带出重复标记（值即保留条目键，非重复为 None）。该属性不在 Article
    的声明字段里（不参与相等/序列化，R1 结构不变），供 dedup 的身份索引
    区分「筛选可见行」与「已标重复行」（r9 夜扫 b04·F3-36）。
    """
    sql = (
        "SELECT zotero_key, item_type, title, authors, journal, year, doi, abstract, "
        "url, source_format, raw_json, content_hash, is_duplicate_of FROM articles"
    )
    if not include_duplicates:
        sql += (
            " WHERE is_duplicate_of IS NULL AND NOT EXISTS ("
            "SELECT 1 FROM title_duplicate_members m "
            "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
            "WHERE m.zotero_key=articles.zotero_key "
            "AND m.imported_in_batch=1 AND r.status IN ('pending','undecided'))"
        )
    sql += " ORDER BY import_order, zotero_key"
    with closing(_connect(db_path)) as conn:
        rows = conn.execute(sql).fetchall()
    articles = []
    for row in rows:
        article = _row_to_article(row[:-1])
        article.is_duplicate_of = row[-1]  # type: ignore[attr-defined]
        articles.append(article)
    return articles


def list_title_duplicate_reviews(
    db_path: StrPath, *, status: str | None = "pending",
    limit: int = 25, offset: int = 0,
) -> tuple[list[dict], int]:
    """Return paginated human-review groups and the total matching group count."""
    with closing(_connect(db_path)) as conn:
        if status is None:
            total = conn.execute("SELECT COUNT(*) FROM title_duplicate_reviews").fetchone()[0]
            rows = conn.execute(
            "SELECT review_id,normalized_title,status,members_json,keeper_key,decision_by,updated_at "
                "FROM title_duplicate_reviews ORDER BY created_at,review_id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        else:
            if status in {"pending", "undecided"}:
                count_params = ()
                params = (limit, offset)
                total = conn.execute(
                    "SELECT COUNT(*) FROM title_duplicate_reviews "
                    "WHERE status IN ('pending','undecided')", count_params
                ).fetchone()[0]
                rows = conn.execute(
                    "SELECT review_id,normalized_title,status,members_json,keeper_key,decision_by,updated_at "
                    "FROM title_duplicate_reviews WHERE status IN ('pending','undecided') "
                    "ORDER BY created_at,review_id LIMIT ? OFFSET ?",
                    params,
                ).fetchall()
            else:
                count_params = (status,)
                params = (status, limit, offset)
                total = conn.execute(
                    "SELECT COUNT(*) FROM title_duplicate_reviews WHERE status=?", count_params
                ).fetchone()[0]
                rows = conn.execute(
                    "SELECT review_id,normalized_title,status,members_json,keeper_key,decision_by,updated_at "
                    "FROM title_duplicate_reviews WHERE status=? "
                    "ORDER BY created_at,review_id LIMIT ? OFFSET ?",
                    params,
                ).fetchall()
    return ([{"review_id": r[0], "normalized_title": r[1], "status": r[2],
              "members": json.loads(r[3]), "keeper_key": r[4],
              "decision_by": r[5], "updated_at": r[6]} for r in rows], total)


def title_duplicate_member_roles(group: dict) -> dict[str, tuple[str, str]]:
    """Outcome of every member of a review group.

    Maps zotero_key to (role, merged_into_key). Roles: ``keeper`` is the record
    others were merged into, ``merged`` a record linked to a retained record,
    ``standalone`` a record kept separate by a finished review, ``unreviewed`` a
    record of a review that is still open. Reads the member-level keepers, so
    partial merges are distinguishable from a whole-group decision.
    """
    members = group.get("members") or []
    keepers = {member["zotero_key"]: member["review_keeper"] for member in members
               if member.get("review_keeper")}
    decided = group.get("status") in {"duplicate", "not_duplicate"}
    if group.get("status") == "duplicate" and group.get("keeper_key"):
        keepers = {member["zotero_key"]: group["keeper_key"] for member in members
                   if member["zotero_key"] != group["keeper_key"]}
    retained = set(keepers.values())
    roles = {}
    for member in members:
        key = member["zotero_key"]
        target = keepers.get(key, "")
        if target and target != key:
            roles[key] = ("merged", target)
        elif key in retained:
            roles[key] = ("keeper", "")
        else:
            roles[key] = ("standalone" if decided else "unreviewed", "")
    return roles


def title_duplicate_review_progress(db_path: StrPath) -> dict:
    with closing(_connect(db_path)) as conn:
        pending, total = conn.execute(
            "SELECT SUM(status IN ('pending','undecided')),COUNT(*) FROM title_duplicate_reviews"
        ).fetchone()
        pending_records = conn.execute(
            "SELECT COUNT(DISTINCT m.zotero_key) FROM title_duplicate_members m "
            "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
            "WHERE r.status IN ('pending','undecided')"
        ).fetchone()[0]
        confirmed = conn.execute(
            "SELECT COUNT(*) FROM title_duplicate_reviews WHERE status='duplicate'"
        ).fetchone()[0]
        rejected = conn.execute(
            "SELECT COUNT(*) FROM title_duplicate_reviews WHERE status='not_duplicate'"
        ).fetchone()[0]
        excluded_records = conn.execute(
            "SELECT COUNT(DISTINCT m.zotero_key) FROM title_duplicate_members m "
            "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
            "WHERE (r.status='duplicate' AND m.zotero_key<>r.keeper_key) "
            "OR EXISTS (SELECT 1 FROM json_each(r.members_json) j "
            "WHERE json_extract(j.value, '$.zotero_key')=m.zotero_key "
            "AND json_extract(j.value, '$.review_keeper')<>m.zotero_key)"
        ).fetchone()[0]
    return {"pending_groups": int(pending or 0), "candidate_groups": int(total or 0),
            "pending_records": int(pending_records or 0),
            "confirmed_duplicate_records_excluded": int(excluded_records or 0),
            "confirmed_duplicate_groups": int(confirmed or 0),
            "not_duplicate_groups": int(rejected or 0)}


def _title_snapshot_tag_positions(conn: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    # 同题复核曾用 SELECT * 保存整行。旧库 ALTER TABLE 补的标签列在末尾，
    # 新库则位于 notes 后，按各表实际布局识别，不能把时间戳当作标签。
    columns = {
        "screening": [r[1] for r in conn.execute("PRAGMA table_info(decisions)")],
        "fulltext_decisions": [r[1] for r in conn.execute("PRAGMA table_info(stage2_decisions)")],
    }
    return {key: (names.index("tags"), len(names))
            for key, names in columns.items() if "tags" in names}


def _clear_title_decision_tags(state: dict, positions: dict[str, tuple[int, int]]) -> bool:
    changed = False
    for key, (index, width) in positions.items():
        for row in state.get(key, ()):
            if isinstance(row, list) and len(row) == width and row[index] != "":
                row[index] = ""
                changed = True
    return changed


def _clear_legacy_title_review_tags(conn: sqlite3.Connection, *, dry_run: bool = False) -> int:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='title_duplicate_undo'").fetchone():
        return 0
    positions = _title_snapshot_tag_positions(conn)
    changed = 0
    for seq, before, after in conn.execute(
            "SELECT seq,before_json,after_json FROM title_duplicate_undo ORDER BY seq"):
        values = []
        for raw in (before, after):
            try:
                state = json.loads(raw)
            except (ValueError, TypeError) as exc:
                raise sqlite3.DatabaseError("Invalid duplicate review snapshot") from exc
            if not isinstance(state, dict):
                raise sqlite3.DatabaseError("Invalid duplicate review snapshot")
            if _clear_title_decision_tags(state, positions):
                if dry_run:
                    return 1
                values.append(json.dumps(state, ensure_ascii=False))
            else:
                values.append(raw)
        if values != [before, after]:
            changed += conn.execute(
                "UPDATE title_duplicate_undo SET before_json=?,after_json=? WHERE seq=?",
                (*values, seq)).rowcount
    return changed


def _title_review_snapshot(conn: sqlite3.Connection, review_id: str) -> dict:
    row = conn.execute(
        "SELECT status,keeper_key,decision_by,updated_at,members_json FROM title_duplicate_reviews WHERE review_id=?",
        (review_id,),
    ).fetchone()
    if row is None:
        return {}
    keys = sorted({m["zotero_key"] for m in json.loads(row[4])})
    snapshot = {"review": list(row), "articles": [list(conn.execute(
        "SELECT zotero_key,is_duplicate_of,content_hash FROM articles WHERE zotero_key=?", (key,)
    ).fetchone()) for key in keys], "metadata": [list(conn.execute(
        "SELECT * FROM articles WHERE zotero_key=?", (key,)
    ).fetchone()) for key in keys], "fulltext_decisions": [list(r) for key in keys for r in conn.execute(
        "SELECT * FROM stage2_decisions WHERE zotero_key=?", (key,)
    ).fetchall()], "screening": [list(r) for key in keys for r in conn.execute(
        "SELECT * FROM decisions WHERE zotero_key=?", (key,)
    ).fetchall()]}
    _clear_title_decision_tags(snapshot, _title_snapshot_tag_positions(conn))
    return snapshot


def _title_duplicate_undo_entry(conn: sqlite3.Connection, actor: str) -> tuple | None:
    """The actor's newest unconsumed review step with its before/after snapshots."""
    entry = conn.execute(
        "SELECT seq,review_id,before_json,after_json FROM title_duplicate_undo "
        "WHERE actor=? AND undone=0 ORDER BY seq DESC LIMIT 1", (actor,)
    ).fetchone()
    if entry is None:
        return None
    before, after = json.loads(entry[2]), json.loads(entry[3])
    positions = _title_snapshot_tag_positions(conn)
    _clear_title_decision_tags(before, positions)
    _clear_title_decision_tags(after, positions)
    return entry[0], entry[1], before, after


def title_duplicate_undo_available(db_path: StrPath, actor: str) -> bool:
    """Whether the newest saved step still meets the precondition of the undo.

    The same comparison as ``undo_title_duplicate_review``: a step whose member
    records changed afterwards is not offered instead of failing when chosen.
    An earlier step is never offered in place of a blocked newest one.
    """
    with closing(_connect(db_path)) as conn:
        entry = _title_duplicate_undo_entry(conn, actor)
        return entry is not None and _title_review_snapshot(conn, entry[1]) == entry[3]


def undo_title_duplicate_review(db_path: StrPath, actor: str) -> bool:
    """Restore the latest decision atomically without overwriting subsequent edits."""
    with closing(_connect(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        entry = _title_duplicate_undo_entry(conn, actor)
        if entry is None:
            return False
        before, after = entry[2], entry[3]
        if _title_review_snapshot(conn, entry[1]) != after:
            raise ValueError("相关记录已有后续变更，无法安全撤销。")
        conn.executemany("UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?",
                         [(r[1], r[0]) for r in before["articles"]])
        conn.execute(
            "UPDATE title_duplicate_reviews SET status=?,keeper_key=?,decision_by=?,updated_at=?,members_json=? WHERE review_id=?",
            (*before["review"], entry[1]),
        )
        conn.execute("UPDATE title_duplicate_undo SET undone=1 WHERE seq=?", (entry[0],))
    return True


def _title_review_marks_before_duplicate(
    conn: sqlite3.Connection, review_id: str,
) -> dict[str, str | None]:
    """该组「被判为 duplicate 之前」的成员 is_duplicate_of 原值（b04·F3-29）。

    撤销日志逐条记录每次决策的 before/after 整组快照。倒序扫描本组日志，
    找到最近一条「after=duplicate 且 before 不是 duplicate」的条目——那条
    决策正是把成员标记写成本组 keeper 的动作，其 before 的 ``articles``
    三元组（zotero_key, is_duplicate_of, content_hash）即标记出现前的真实
    值。找不到（例如库外改写/日志被清理）时返回空 dict，调用方据此不改写
    任何行（保守：宁可保留标记也不臆测一个回滚值）。
    """
    rows = conn.execute(
        "SELECT before_json,after_json FROM title_duplicate_undo "
        "WHERE review_id=? ORDER BY seq DESC", (review_id,),
    ).fetchall()
    for before_json, after_json in rows:
        try:
            before = json.loads(before_json)
            after = json.loads(after_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(before, dict) or not isinstance(after, dict):
            continue
        if (after.get("review") or [None])[0] != "duplicate":
            continue
        if (before.get("review") or [None])[0] == "duplicate":
            continue
        return {
            entry[0]: entry[1]
            for entry in (before.get("articles") or [])
            if isinstance(entry, (list, tuple)) and len(entry) >= 2
        }
    return {}


def decide_title_duplicate_review(
    db_path: StrPath, review_id: str, decision: str, keeper_key: str = "",
    decided_by: str = "", *, member_keys: list[str] | None = None,
) -> bool:
    """Resolve a candidate group; confirmed duplicates are excluded from screening."""
    if decision not in {"duplicate", "not_duplicate", "undecided", "merge_selected", "reopen"}:
        raise ValueError("Unsupported duplicate review decision")
    now = _now()
    with closing(_connect(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        before = _title_review_snapshot(conn, review_id)
        row = conn.execute(
            "SELECT status,members_json,keeper_key FROM title_duplicate_reviews WHERE review_id=?",
            (review_id,),
        ).fetchone()
        if row is None:
            return False
        prior_status, prior_keeper = row[0], row[2]
        members = json.loads(row[1])
        keys = {m["zotero_key"] for m in members}
        marks = {article[0]: article[1] for article in before["articles"]}
        partitions = {member["zotero_key"]: member["review_keeper"]
                      for member in members if member.get("review_keeper")}
        status = decision
        saved_keeper = ""
        if decision == "merge_selected":
            selected = set(member_keys or [])
            if (prior_status not in {"pending", "undecided"} or len(selected) < 2
                    or keeper_key not in selected or not selected <= keys
                    or selected.intersection(partitions)
                    or any(marks[key] is not None for key in selected)):
                raise ValueError("Select at least two available records and a keeper among them.")
            for member in members:
                if member["zotero_key"] in selected:
                    member["review_keeper"] = keeper_key
            conn.executemany(
                "UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?",
                [(keeper_key, key) for key in selected if key != keeper_key],
            )
            status = "undecided"
        elif decision == "reopen":
            if prior_status not in {"duplicate", "not_duplicate"}:
                raise ValueError("Only a completed review can be reopened.")
            if prior_status == "duplicate":
                origin = _title_review_marks_before_duplicate(conn, review_id)
                targets = {key: prior_keeper for key in keys if key != prior_keeper}
                if any(key not in origin or marks[key] != keeper for key, keeper in targets.items()):
                    raise ValueError("Duplicate links have changed or their history is unavailable.")
                restore = [(origin[key], key) for key in targets]
            else:
                targets = {key: keeper for key, keeper in partitions.items() if key != keeper}
                if any(marks[key] != keeper for key, keeper in targets.items()):
                    raise ValueError("Duplicate links have changed since the saved review.")
                restore = [(None, key) for key in targets]
            conn.executemany("UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?", restore)
            for member in members:
                member.pop("review_keeper", None)
            status = "pending"
        elif decision == "duplicate":
            if partitions:
                raise ValueError("Finish or undo the selected merges before merging the whole group.")
            if keeper_key not in keys:
                raise ValueError("keeper_key must identify a member of the candidate group")
            duplicate_keys = [m["zotero_key"] for m in members
                               if m["zotero_key"] != keeper_key]
            conn.executemany(
                "UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?",
                [(keeper_key, key) for key in duplicate_keys],
            )
            status = "duplicate"
            saved_keeper = keeper_key
        else:
            # r9 夜扫 b04·F3-29：把已判 duplicate 的组翻转为 not_duplicate /
            # undecided 时，必须回滚**本组上一次 duplicate 决策写入的**标记，
            # 否则成员从此被 list_articles/get_progress 永久过滤（除逐条回放
            # undo 链外无产品内恢复）。
            #
            # 回滚**只**针对「当前标记仍等于本次决策前 keeper」的成员：若该行
            # 之后又被别的组改写（标记值已变），那不是本次决策的产物，保持
            # 原样——绝不覆盖后续变更。回滚值取本次决策前的快照（before），
            # 因此先前由精确去重/导入写入的标记原样恢复。
            if prior_status == "duplicate" and prior_keeper:
                # 回滚值必须取「本组被判为 duplicate **之前**」的状态：那正是
                # 该组制造这些标记的原点。撤销日志里记录了每次决策的 before
                # 快照——找最近一条「决策后=duplicate 且决策前≠duplicate」的
                # 条目，其 before 即标记出现前的真实值（NULL 或此前由精确
                # 去重/导入写入的标记），绝不臆测。
                origin_marks = _title_review_marks_before_duplicate(conn, review_id)
                # 找不到原点（日志被清理/库外改写）时 origin_marks 为空：
                # 此时**不改写任何行**（保守——宁可保留标记，也不臆测一个
                # 回滚值把别的组写的标记抹掉）。
                rollback = [
                    (origin_marks[key], key)
                    for member in members
                    for key in [member["zotero_key"]]
                    if key != prior_keeper
                    and origin_marks
                    and key in origin_marks
                    and conn.execute(
                        "SELECT is_duplicate_of FROM articles WHERE zotero_key=?",
                        (key,)).fetchone() == (prior_keeper,)
                ]
                if rollback:
                    conn.executemany(
                        "UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?",
                        rollback,
                    )
            status = "not_duplicate" if decision == "not_duplicate" else "undecided"
        conn.execute(
            "UPDATE title_duplicate_reviews SET status=?,keeper_key=?,decision_by=?,updated_at=?,members_json=? WHERE review_id=?",
            (status, saved_keeper, decided_by, now, json.dumps(members, ensure_ascii=False), review_id),
        )
        after = _title_review_snapshot(conn, review_id)
        conn.execute(
            "INSERT INTO title_duplicate_undo(review_id,actor,before_json,after_json) VALUES (?,?,?,?)",
            (review_id, decided_by, json.dumps(before), json.dumps(after)),
        )
    return True


def has_pending_title_duplicate_review(db_path: StrPath, zotero_key: str) -> bool:
    with closing(_connect(db_path)) as conn:
        return conn.execute(
            "SELECT 1 FROM title_duplicate_members m "
            "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
            "WHERE m.zotero_key=? AND m.imported_in_batch=1 "
            "AND r.status IN ('pending','undecided') LIMIT 1",
            (zotero_key,),
        ).fetchone() is not None


def get_article(db_path: StrPath, zotero_key: str) -> Article | None:
    with closing(_connect(db_path)) as conn:
        row = conn.execute(
            "SELECT zotero_key, item_type, title, authors, journal, year, doi, abstract, "
            "url, source_format, raw_json, content_hash FROM articles WHERE zotero_key = ?",
            (zotero_key,),
        ).fetchone()
    return _row_to_article(row) if row else None


# ---------------------------------------------------------------------------
# decisions
# ---------------------------------------------------------------------------

def _set_decision_criterion(conn, table, key, reference):
    if table not in ('decision_criteria', 'stage2_decision_criteria'):
        raise ValueError('Invalid criterion table.')
    if reference is None:
        conn.execute(f'DELETE FROM {table} WHERE zotero_key=?', (key,))
    else:
        conn.execute(f'INSERT INTO {table}(zotero_key,reference_json) VALUES(?,?) '
                     'ON CONFLICT(zotero_key) DO UPDATE SET reference_json=excluded.reference_json',
                     (key, reference))

def save_decision(
    db_path: StrPath,
    zotero_key: str,
    decision: str,
    exclusion_reason: str = "",
    notes: str = "",
    tags: str | None = None,
    *,
    trace_context: TraceContext | None = None,
    conn: sqlite3.Connection | None = None,
    criteria_reference: str | None = None,
    criterion_provided: bool = False,
) -> None:
    """保存/更新一条筛选决策（upsert）。decision 必须是 config.DECISIONS 之一。

    screened_at 记录首次筛选时间，更新时保留；updated_at 每次写入均刷新。
    tags 仅兼容旧调用，传入的值一律忽略。
    zotero_key 不存在时因外键约束抛 sqlite3.IntegrityError。

    S2-A1 借用写（``conn`` 给定）：任何 SQL 前先核类型与活动事务
    （``_require_borrowed_write_conn``：非法 TypeError／无事务 RuntimeError／
    关闭连接 ProgrammingError 原样）；此后校验/replay/undo 快照/journal/
    trace/请求摘要与业务 upsert **全部落在该连接**——不 _connect/close/
    连接上下文/BEGIN/commit/rollback/executescript/ensure/DDL；replay 命中
    与正常返回均**不代表提交**（提交权归窗口，单业务目标 commit）；异常
    原样上抛交窗口整体回滚。缺省（conn=None）保留旧 standalone 语义。
    """
    if decision not in config.DECISIONS:
        raise ValueError(
            f"非法 decision: {decision!r}，必须为 {config.DECISIONS} 之一"
        )
    # FIX-R1：now/SQL 恢复在原位置取样——decision 校验后、任何连接/取锁/
    # 自愈迁移**之前**（standalone 与 borrowed 同点位；迁移耗时不得漂移
    # screened_at/updated_at 时钟），由 wrapper 计算后传入共用体。
    now = _now()
    sql = _upsert_decision_sql(keep_screened_at=True)
    if conn is not None:
        _require_borrowed_write_conn(conn)
        return _save_decision_in_conn(
            conn, zotero_key, decision, exclusion_reason, notes,
            trace_context, now, sql, criteria_reference, criterion_provided, prepared=True)
    with closing(_connect(db_path)) as own, own:
        return _save_decision_in_conn(
            own, zotero_key, decision, exclusion_reason, notes,
            trace_context, now, sql, criteria_reference, criterion_provided, prepared=False)


def _save_decision_in_conn(
    conn: sqlite3.Connection,
    zotero_key: str,
    decision: str,
    exclusion_reason: str,
    notes: str,
    trace_context: TraceContext | None,
    now: str,
    sql: str,
    criteria_reference: str | None,
    criterion_provided: bool,
    *,
    prepared: bool,
) -> None:
    """save_decision 的共用算法体（standalone/借用同一份，禁止复制两份，§2.1）。

    standalone 由 ``save_decision`` 以自建连接＋连接上下文事务调用
    （``prepared=False``，helper 走旧准备路径）；借用由窗口事务内调用
    （``prepared=True``，helper 仅事务断言/现读）。``now``/``sql`` 由
    wrapper 在原位置（校验后、连接/迁移前）计算传入，共用体不自取样
    （FIX-R1）。本函数不管理连接与事务。
    """
    request_result = None
    if trace_context is not None:
        from coscreen.workspace_undo import begin_save, snapshot, record_save
        begin_save(conn, prepared=prepared)
        from coscreen.research_trace import begin_capture_transaction, begin_write_request

        begin_capture_transaction(conn, trace_context, "screen", prepared=prepared)
        replay, request_result = begin_write_request(
            conn, trace_context, stage="screen", operation="decision_save",
            subject_id=zotero_key,
            payload={"decision": decision, "exclusion_reason": exclusion_reason,
                     # Preserve the request digest used by clients that omitted tags.
                     "notes": notes, "tags": {"keep": True},
                     **({"criteria_reference": criteria_reference} if criterion_provided or criteria_reference is not None else {})},
        )
        if replay:
            return None
        undo_before = snapshot(conn, "screen", zotero_key)
    old = conn.execute(
        "SELECT decision,exclusion_reason,notes FROM decisions WHERE zotero_key=?",
        (zotero_key,),
    ).fetchone()
    before = ({"decision": old[0], "exclusion_reason": old[1] or "", "notes": old[2] or ""}
              if old else None)
    after = {
        "decision": decision, "exclusion_reason": exclusion_reason or "", "notes": notes or "",
    }
    conn.execute(
        sql,
        (zotero_key, decision, exclusion_reason, notes, now, now),
    )
    if criterion_provided or criteria_reference is not None or not old or old[0] != decision or (old[1] or '') != (exclusion_reason or ''):
        _set_decision_criterion(conn, 'decision_criteria', zotero_key, criteria_reference)
    if trace_context is not None:
        record_save(conn, trace_context, "screen", zotero_key, undo_before,
                    snapshot(conn, "screen", zotero_key))
        from coscreen.research_trace import capture_event

        capture_event(
            conn, trace_context, stage="screen",
            action="decision_created" if old is None else "decision_changed",
            subject_id=zotero_key, before=before, after=after,
        )
        from coscreen.research_trace import finish_write_request

        finish_write_request(conn, trace_context)


def restore_decision(
    db_path: StrPath,
    zotero_key: str,
    decision: str,
    exclusion_reason: str = "",
    notes: str = "",
    screened_at: str | None = None,
    tags: str | None = None,
    *,
    trace_context: TraceContext | None = None,
) -> None:
    """回导专用：按导出 CSV 中的原始时间戳无损还原一条决策。

    与 save_decision 的区别：screened_at 以传入值为准（保持首次筛选时间），
    缺省时才取当前时间；updated_at 始终取当前时间（回导也是一次显式写入）。
    忽略旧文件的自由文本标签。
    """
    if decision not in config.DECISIONS:
        raise ValueError(
            f"非法 decision: {decision!r}，必须为 {config.DECISIONS} 之一"
        )
    stamp = screened_at if screened_at else _now()
    sql = _upsert_decision_sql(keep_screened_at=False)
    with closing(_connect(db_path)) as conn, conn:
        if trace_context is not None:
            from coscreen.research_trace import begin_capture_transaction, begin_write_request

            begin_capture_transaction(conn, trace_context, "screen")
            replay, _ = begin_write_request(
                conn, trace_context, stage="screen", operation="decision_restore",
                subject_id=zotero_key,
                payload={"decision": decision, "exclusion_reason": exclusion_reason,
                         "notes": notes, "tags": {"keep": True},
                         "screened_at": stamp},
            )
            if replay:
                return None
        old = conn.execute(
            "SELECT decision,exclusion_reason,notes FROM decisions WHERE zotero_key=?",
            (zotero_key,),
        ).fetchone()
        before = ({"decision": old[0], "exclusion_reason": old[1] or "", "notes": old[2] or ""}
                  if old else None)
        after = {
            "decision": decision, "exclusion_reason": exclusion_reason or "", "notes": notes or "",
        }
        conn.execute(
            sql,
            (zotero_key, decision, exclusion_reason, notes, stamp, _now()),
        )
        if trace_context is not None:
            from coscreen.research_trace import capture_event

            capture_event(
                conn, trace_context, stage="screen",
                action="decision_imported" if trace_context.source == "import" else (
                    "decision_created" if old is None else "decision_changed"
                ), subject_id=zotero_key, before=before, after=after,
            )
            from coscreen.research_trace import finish_write_request

            finish_write_request(conn, trace_context)


def restore_decisions(
    db_path: StrPath,
    rows: list[dict],
    *,
    trace_context: TraceContext | None = None,
) -> int:
    """CSV 回导的原子批量版：整批校验后单连接单事务 upsert。

    - decision 值与 zotero_key 在库性在写入前对整批校验，任一行非法即
      整批 ValueError——不留部分导入的非原子状态；
    - 单条连接 + 单事务（此前逐行各开一条连接，N 条决策 O(N) 次连接与提交）；
    - 同 restore_decision 一样只恢复决定，忽略旧标签。跳过空 zotero_key。
    """
    prepared: list[tuple[str, str, str, str, str | None]] = []
    for row in rows:
        key = (row.get("zotero_key") or "").strip()
        decision = row.get("decision") or ""
        if not key:
            continue
        if decision not in config.DECISIONS:
            raise ValueError(
                f"非法 decision: {decision!r}，必须为 {config.DECISIONS} 之一"
            )
        prepared.append((
            key, decision,
            row.get("exclusion_reason") or "",
            row.get("notes") or "",
            row.get("screened_at") or None,
        ))
    if not prepared:
        return 0
    now = _now()
    sql = _upsert_decision_sql(keep_screened_at=False)
    with closing(_connect(db_path)) as conn, conn:
        if trace_context is not None:
            from coscreen.research_trace import begin_capture_transaction, begin_write_request

            begin_capture_transaction(conn, trace_context, "screen")
            replay, result = begin_write_request(
                conn, trace_context, stage="screen", operation="decision_restore_batch",
                subject_id="batch",
                payload=[{"zotero_key": key, "decision": decision,
                          "exclusion_reason": reason, "notes": notes, "tags": "",
                          "screened_at": screened_at}
                         for key, decision, reason, notes, screened_at in prepared],
            )
            if replay:
                return int(result)
        known = {r[0] for r in conn.execute("SELECT zotero_key FROM articles")}
        unknown = sorted({key for key, *_ in prepared if key not in known})
        if unknown:
            raise ValueError(
                f"以下 zotero_key 不在当前数据库中（请确认导入了同一批文献）: {unknown}"
            )
        if trace_context is None:
            conn.execute("BEGIN IMMEDIATE")
        recording = False
        if trace_context is not None:
            from coscreen.research_trace import is_recording

            recording = is_recording(conn, trace_context, "screen")
        if not recording:
            conn.executemany(
                sql,
                [(key, decision, reason, notes,
                  screened_at if screened_at else now, now)
                 for key, decision, reason, notes, screened_at in prepared],
            )
        else:
            from coscreen.research_trace import capture_event

            # Read each old row immediately before its upsert so duplicate keys in
            # one imported batch form the same before/after chain as the writes.
            for key, decision, reason, notes, screened_at in prepared:
                old = conn.execute(
                    "SELECT decision,exclusion_reason,notes FROM decisions WHERE zotero_key=?",
                    (key,),
                ).fetchone()
                before = ({"decision": old[0], "exclusion_reason": old[1] or "", "notes": old[2] or ""}
                          if old else None)
                after = {"decision": decision, "exclusion_reason": reason, "notes": notes}
                conn.execute(
                    sql,
                    (key, decision, reason, notes,
                     screened_at if screened_at else now, now),
                )
                capture_event(
                    conn, trace_context, stage="screen",
                    action="decision_imported" if trace_context.source == "import" else (
                        "decision_created" if old is None else "decision_changed"
                    ), subject_id=key, before=before, after=after,
                )
        if trace_context is not None:
            from coscreen.research_trace import finish_write_request

            finish_write_request(conn, trace_context, len(prepared))
    return len(prepared)


def get_decision(db_path: StrPath, zotero_key: str) -> dict | None:
    with closing(_connect(db_path)) as conn:
        row = conn.execute(
            "SELECT zotero_key, decision, exclusion_reason, notes, screened_at, "
            "updated_at FROM decisions WHERE zotero_key = ?",
            (zotero_key,),
        ).fetchone()
    if row is None:
        return None
    return dict(zip(_DECISION_COLUMNS, row))


def list_decisions(db_path: StrPath) -> list[dict]:
    """按文献导入顺序列出全部决策。"""
    cols = _DECISION_COLUMNS[:-1]
    with closing(_connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT d.zotero_key, d.decision, d.exclusion_reason, d.notes, "
            "d.screened_at "
            "FROM decisions d "
            "LEFT JOIN articles a ON a.zotero_key = d.zotero_key "
            "ORDER BY a.import_order, d.zotero_key"
        ).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def list_decisions_chrono(db_path: StrPath) -> list[dict]:
    """列出全部决策，按 updated_at 升序（最近筛选的排在最后）。

    与 :func:`list_decisions` 的导入顺序不同，这里反映的是**筛选操作的时间
    先后**，供"连续排除"（stop rule，SPEC §12）统计使用；同一秒内的写入按
    zotero_key 稳定排序，保证确定性。返回行含 updated_at 字段。
    """
    cols = ("zotero_key", "decision", "exclusion_reason", "notes",
            "screened_at", "updated_at")
    with closing(_connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT zotero_key, decision, exclusion_reason, notes, screened_at, updated_at "
            "FROM decisions ORDER BY updated_at, zotero_key"
        ).fetchall()
    return [dict(zip(cols, r)) for r in rows]


# ---------------------------------------------------------------------------
# 进度
# ---------------------------------------------------------------------------

#: 数得清的决定值；其余取值一直不计入。
_COUNTED_DECISIONS = ("include", "exclude", "maybe")

#: 按老办法数：两条查询都从「全部文献」出发，量的多少随文献总数增长。
_TOTAL_ON = (
    "SELECT COUNT(*) FROM articles a WHERE is_duplicate_of IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM title_duplicate_members m "
    "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
    "WHERE m.zotero_key=a.zotero_key AND m.imported_in_batch=1 "
    "AND r.status IN ('pending','undecided'))")
#: 复用记住的总数之前看一眼文献目录还读得了（表在、列在、第一行读得动）。只取
#: 一行，不数。目录只坏了后面某一页时这里看不出来：那样的目录最迟在记住的总数
#: 过期、整个重数一遍时报错。
_ARTICLE_READABLE_ON = "SELECT zotero_key, is_duplicate_of FROM articles LIMIT 1"
#: 记住的总数最多用这么久，到时整个重数一遍：读一遍全部文献才发现得了的情况
#: （目录中途坏了一页）最迟在这时报错，和团队工作域记住的时长相同。
_PROGRESS_REMEMBERED_FOR_SECONDS = 600.0
_COUNTED_ON = (
    "SELECT dec.decision, COUNT(*) FROM decisions dec "
    "JOIN articles a ON a.zotero_key = dec.zotero_key "
    "WHERE a.is_duplicate_of IS NULL AND NOT EXISTS ("
    "SELECT 1 FROM title_duplicate_members m "
    "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
    "WHERE m.zotero_key=a.zotero_key AND m.imported_in_batch=1 "
    "AND r.status IN ('pending','undecided')) "
    "GROUP BY dec.decision")


@dataclass
class _ProgressNote:
    """一次重算的结果，连同它依据的库版本。"""

    version: tuple[tuple[int, int], frozenset]   # ((目录版本, 结构版本), 未结的标题复核成员)
    total: int
    blocked: set[str]      # 有决定却不计入的文献：重复、标题复核未结、文献已不在
    seen: int              # rowid 不超过它的决定行都逐条看过了
    built: float           # time.monotonic()：这次重数完成的时刻


#: 总数要数遍全部文献，「有决定却不计入」的那几条要把决定连回文献，而两者只随
#: 文献目录和未结的标题复核变化。所以每个库记住上一次重算的结果，变了再重算：
#: {库文件: _ProgressNote}。
_PROGRESS: dict[str, _ProgressNote] = {}
_PROGRESS_LOCK = threading.Lock()
_PROGRESS_LIMIT = 256


def _open_review_members_on(conn: sqlite3.Connection) -> frozenset:
    """未结的标题复核里「本次导入」的成员：它们暂不计入总数和已判定。

    复核的开关不改动文献目录版本，所以单独读出来，和目录版本一起当库的版本。
    """
    return frozenset(conn.execute(
        "SELECT m.review_id, m.zotero_key FROM title_duplicate_members m "
        "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
        "WHERE m.imported_in_batch=1 AND r.status IN ('pending','undecided')"))


def _screenable_on(conn: sqlite3.Connection, key: str) -> bool:
    """这条文献此刻计不计入：不是重复文献，也不在未结的标题复核里。"""
    article = conn.execute("SELECT is_duplicate_of FROM articles WHERE zotero_key=?", (key,)).fetchone()
    if article is None or article[0] is not None:
        return False
    return conn.execute(
        "SELECT 1 FROM title_duplicate_members m JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
        "WHERE m.zotero_key=? AND m.imported_in_batch=1 AND r.status IN ('pending','undecided') LIMIT 1",
        (key,)).fetchone() is None


def _recount_progress_on(conn: sqlite3.Connection, version: tuple[tuple[int, int], frozenset]) -> _ProgressNote:
    """按老办法把整个库数一遍。先记下看到哪儿，再数：之后新进来的决定行逐条看。"""
    note = _ProgressNote(
        version=version, total=0, blocked=set(),
        seen=conn.execute("SELECT COALESCE(MAX(rowid),0) FROM decisions").fetchone()[0],
        built=0.0)
    note.total = conn.execute(_TOTAL_ON).fetchone()[0]
    note.blocked = {row[0] for row in conn.execute(
        "SELECT d.zotero_key FROM decisions d LEFT JOIN articles a ON a.zotero_key=d.zotero_key "
        "WHERE a.zotero_key IS NULL OR a.is_duplicate_of IS NOT NULL OR EXISTS ("
        "SELECT 1 FROM title_duplicate_members m JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
        "WHERE m.zotero_key=d.zotero_key AND m.imported_in_batch=1 AND r.status IN ('pending','undecided'))")}
    note.built = time.monotonic()
    return note


def _look_at_new_decisions_on(conn: sqlite3.Connection, note: _ProgressNote) -> None:
    """上次之后新进来的决定行逐条看：落在不计入的文献上的，记下来。

    产品的保存只落在可以筛的文献上；这里兜住的是不经产品写进来的决定。
    """
    rows = conn.execute(
        "SELECT rowid, zotero_key FROM decisions WHERE rowid > ? ORDER BY rowid", (note.seen,)).fetchall()
    blocked = {key for _, key in rows if not _screenable_on(conn, key)}
    with _PROGRESS_LOCK:
        note.blocked |= blocked
        if rows:
            note.seen = max(note.seen, rows[-1][0])


#: 两张决定表上「这些文献现存的决定」：按主键逐个取，各一条写死的语句。
_ROWS_OF = {
    "decisions": ("SELECT d.zotero_key, d.decision FROM decisions d, json_each(?) listed "
                  "WHERE d.zotero_key = listed.value"),
    "stage2_decisions": ("SELECT s.zotero_key, s.decision FROM stage2_decisions s, json_each(?) listed "
                         "WHERE s.zotero_key = listed.value"),
}


def _decisions_of_on(conn: sqlite3.Connection, table: str, keys) -> dict[str, str]:
    """这些文献上现存的决定：{文献: 决定}。按主键逐个取，量只和这些文献的数量有关。"""
    if not keys:
        return {}
    return dict(conn.execute(_ROWS_OF[table], (json.dumps(list(keys)),)).fetchall())


@dataclass
class _ProgressAnswer:
    """在决定表上数出来的初筛进度。"""

    version: tuple[tuple[int, int], frozenset]   # 同 _ProgressNote.version
    total: int
    counts: dict[str, int]       # {决定: 计入的条数}
    blocked: set[str]            # 有决定却不计入的文献
    shape: tuple                 # 初筛决定表此刻的样子：每个决定值的 (条数, rowid 之和)


def _counted_on(conn: sqlite3.Connection, db_path: StrPath) -> _ProgressAnswer | None:
    """在决定表上数初筛进度；库没有可信的文献目录版本、或者文献目录读不了时返回 None，
    调用方按老办法数（报不报错、报什么错也都随老办法）。

    计入的条数 = 决定表上按决定分组数出来的条数 − 有决定却不计入的条数。
    """
    revision = _catalogue_revision_on(conn)
    if revision is None:
        return None
    # 结构版本也算进库的版本：目录触发器被删掉的那段时间里文献被人绕过产品改过，
    # 之后触发器又装了回来，目录版本没有动，结构版本动了。
    version = ((revision, _structure_version_on(conn)), _open_review_members_on(conn))
    path = _library_key(db_path)
    with _PROGRESS_LOCK:
        note = _PROGRESS.get(path)
    if (note is None or note.version != version
            or time.monotonic() - note.built > _PROGRESS_REMEMBERED_FOR_SECONDS):
        try:
            note = _recount_progress_on(conn, version)
        except sqlite3.Error:
            return None    # 数不了（文献目录读不了）：交给调用方按老办法数
        with _PROGRESS_LOCK:
            if len(_PROGRESS) >= _PROGRESS_LIMIT and path not in _PROGRESS:
                del _PROGRESS[next(iter(_PROGRESS))]  # 记得最久的先忘，用到时再数一遍
            _PROGRESS[path] = note
    else:
        # 记住的总数是数文献目录数出来的：目录这会儿还读得了，它才作数。读不了就
        # 交给调用方按老办法数，不拿记住的总数顶替。只看一行，不数。
        try:
            conn.execute(_ARTICLE_READABLE_ON).fetchall()
        except sqlite3.Error:
            return None
    _look_at_new_decisions_on(conn, note)
    counted = dict.fromkeys(_COUNTED_DECISIONS, 0)
    shape = []
    for decision, cnt, rowids in conn.execute(
            "SELECT decision, COUNT(*), SUM(rowid) FROM decisions GROUP BY decision ORDER BY decision"):
        shape.append((decision, cnt, rowids))
        if decision in counted:
            counted[decision] = cnt
    with _PROGRESS_LOCK:
        blocked = set(note.blocked)
    for decision in _decisions_of_on(conn, "decisions", blocked).values():
        if decision in counted:
            counted[decision] -= 1
    return _ProgressAnswer(version, note.total, counted, blocked, tuple(shape))


def _excluded_from_progress_on(conn: sqlite3.Connection, blocked: set[str], keys) -> tuple[int, dict[str, int]]:
    """这些报告里本来会计入进度的部分：(篇数, {决定: 条数})。

    报告里的文献几乎都有决定：有决定的按主键查出来，不在不计入的文献里就计入；
    决定后来删掉的才去看文献本身计不计入。
    """
    counted = dict.fromkeys(_COUNTED_DECISIONS, 0)
    total = 0
    decided = _decisions_of_on(conn, "decisions", keys)
    for key, decision in decided.items():
        if key not in blocked:
            total += 1
            if decision in counted:
                counted[decision] += 1
    for key in keys:
        if key not in decided and _screenable_on(conn, key):
            total += 1
    return total, counted


#: 复筛决定里，文献本身不计入的（重复、标题复核未结、文献已不在）。
_STAGE2_UNSCREENABLE_ON = (
    "SELECT s.zotero_key FROM stage2_decisions s "
    "LEFT JOIN articles a ON a.zotero_key = s.zotero_key "
    "WHERE a.zotero_key IS NULL OR a.is_duplicate_of IS NOT NULL OR EXISTS ("
    "SELECT 1 FROM title_duplicate_members m "
    "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
    "WHERE m.zotero_key=s.zotero_key AND m.imported_in_batch=1 AND r.status IN ('pending','undecided'))")
#: 复筛决定里，初筛的决定不是纳入的（没有决定，或是别的值）。
_STAGE2_NOT_INCLUDED_ON = (
    "SELECT s.zotero_key FROM stage2_decisions s "
    "LEFT JOIN decisions d ON d.zotero_key = s.zotero_key AND d.decision = 'include' "
    "WHERE d.zotero_key IS NULL")
_STAGE2_COUNTED_ON = "SELECT decision, COUNT(*) FROM stage2_decisions GROUP BY decision"


@dataclass
class _Stage2Note:
    """复筛一侧记住的「有决定却不计入」的文献，连同它依据的库版本和初筛决定表的样子。

    两部分分开记：文献本身不计入的只随库版本变（要连回文献，贵）；初筛的决定
    不是纳入的只随初筛决定表变（只查决定表，便宜）。
    """

    version: tuple[int, frozenset]
    shape: tuple
    seen: int                  # rowid 不超过它的复筛决定行都逐条看过了
    unscreenable: set[str]     # 文献本身不计入的
    not_included: set[str]     # 文献计入，初筛的决定却不是纳入

    @property
    def blocked(self) -> set[str]:
        return self.unscreenable | self.not_included


_STAGE2: dict[str, _Stage2Note] = {}
_STAGE2_LOCK = threading.Lock()


def _stage2_note_on(conn: sqlite3.Connection, db_path: StrPath, first: _ProgressAnswer) -> _Stage2Note:
    """这个库此刻的复筛记录；库版本或初筛决定表变了，先把变了的那部分重看一遍。"""
    path = _library_key(db_path)
    with _STAGE2_LOCK:
        note = _STAGE2.get(path)
    if note is None or note.version != first.version:
        # 先记下看到哪儿，再数：之后新进来的复筛决定行逐条看。
        note = _Stage2Note(
            version=first.version, shape=first.shape,
            seen=conn.execute("SELECT COALESCE(MAX(rowid),0) FROM stage2_decisions").fetchone()[0],
            unscreenable={row[0] for row in conn.execute(_STAGE2_UNSCREENABLE_ON)},
            not_included=set())
        note.not_included = {row[0] for row in conn.execute(_STAGE2_NOT_INCLUDED_ON)} - note.unscreenable
        with _STAGE2_LOCK:
            if len(_STAGE2) >= _PROGRESS_LIMIT and path not in _STAGE2:
                del _STAGE2[next(iter(_STAGE2))]       # 记得最久的先忘，用到时再数一遍
            _STAGE2[path] = note
    elif note.shape != first.shape:
        fresh = {row[0] for row in conn.execute(_STAGE2_NOT_INCLUDED_ON)}
        with _STAGE2_LOCK:
            note.not_included = fresh - note.unscreenable
            note.shape = first.shape
    rows = conn.execute(
        "SELECT rowid, zotero_key FROM stage2_decisions WHERE rowid > ? ORDER BY rowid", (note.seen,)).fetchall()
    unscreenable, not_included = set(), set()
    for _, key in rows:
        if not _screenable_on(conn, key):
            unscreenable.add(key)
        elif not _stage1_included_on(conn, key):
            not_included.add(key)
    with _STAGE2_LOCK:
        note.unscreenable |= unscreenable
        note.not_included |= not_included
        if rows:
            note.seen = max(note.seen, rows[-1][0])
    return note


def _stage1_included_on(conn: sqlite3.Connection, key: str) -> bool:
    """这条文献初筛的决定是不是纳入。"""
    return conn.execute("SELECT 1 FROM decisions WHERE zotero_key=? AND decision='include'",
                        (key,)).fetchone() is not None


def _stage2_counted_on(conn: sqlite3.Connection, db_path: StrPath,
                       first: _ProgressAnswer) -> tuple[int, dict[str, int], set[str]]:
    """复筛进度在决定表上数：(总数, {决定: 计入的条数}, 有复筛决定却不计入的文献)。

    总数就是初筛计入的纳入条数；计入的条数 = 复筛决定表上分组数出来的条数 −
    有复筛决定却不计入的条数。调用方先确认过库有文献目录版本（``first`` 不是
    None），没有的库不走这里。
    """
    note = _stage2_note_on(conn, db_path, first)
    counted = dict.fromkeys(_COUNTED_DECISIONS, 0)
    for decision, cnt in conn.execute(_STAGE2_COUNTED_ON):
        if decision in counted:
            counted[decision] = cnt
    with _STAGE2_LOCK:
        blocked = note.blocked
    for decision in _decisions_of_on(conn, "stage2_decisions", blocked).values():
        if decision in counted:
            counted[decision] -= 1
    return first.counts["include"], counted, blocked


def _without_stage2_keys_on(conn: sqlite3.Connection, blocked: set[str], keys, total: int,
                            counts: dict[str, int]) -> tuple[int, dict[str, int]]:
    """复筛进度里把这些报告同时从总数和已判定里去掉。

    有复筛决定的照记住的结论看；还没有复筛决定的（纳入初筛、还没筛到）只进
    总数，逐条看它此刻在不在总数里。
    """
    gone = 0
    lost = dict.fromkeys(_COUNTED_DECISIONS, 0)
    decided = _decisions_of_on(conn, "stage2_decisions", keys)
    for key, decision in decided.items():
        if key not in blocked:
            gone += 1
            if decision in lost:
                lost[decision] += 1
    for key in keys:
        if key not in decided and _screenable_on(conn, key) and _stage1_included_on(conn, key):
            gone += 1
    return total - gone, {decision: counts[decision] - lost[decision] for decision in counts}


def get_progress(db_path: StrPath) -> dict:
    """筛选进度：total 只统计非重复条目；重复条目上的决策不计入。"""
    counts = {"include": 0, "exclude": 0, "maybe": 0}
    with closing(_connect(db_path)) as conn:
        counted = (_counted_on(conn, db_path) if runtime_switches.PROGRESS_FROM_DECISIONS else None)
        if counted is not None:
            total, counts = counted.total, counted.counts
        else:
            total = conn.execute(_TOTAL_ON).fetchone()[0]
            for decision, cnt in conn.execute(_COUNTED_ON):
                if decision in counts:
                    counts[decision] = cnt
    screened = sum(counts.values())
    return {
        "total": total,
        "screened": screened,
        "remaining": total - screened,
        "include": counts["include"],
        "exclude": counts["exclude"],
        "maybe": counts["maybe"],
    }


def count_labeled(db_path: StrPath) -> int:
    """纳入和排除的决定一共多少条：可以用来训练的标签数。"""
    with closing(_connect(db_path)) as conn:
        return conn.execute("SELECT COUNT(*) FROM decisions WHERE decision IN ('include','exclude')").fetchone()[0]


def count_trailing_excludes(db_path: StrPath) -> int:
    """按时间先后排到最后，末尾连续有多少条是排除（停止提示用）。

    排法与 :func:`list_decisions_chrono` 相同（先按更新时间，再按文献键）。它等于
    最后一条不是排除的决定之后还有多少条决定，所以不用把全部决定排序。
    """
    with closing(_connect(db_path)) as conn:
        last_other = conn.execute(
            "SELECT updated_at, zotero_key FROM decisions WHERE decision <> 'exclude' "
            "ORDER BY updated_at DESC, zotero_key DESC LIMIT 1").fetchone()
        if last_other is None:
            return conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        return conn.execute(
            "SELECT COUNT(*) FROM decisions WHERE updated_at > ? OR (updated_at = ? AND zotero_key > ?)",
            (last_other[0], last_other[0], last_other[1])).fetchone()[0]


def catalogue_stamp_on(conn: sqlite3.Connection) -> tuple[int, int] | None:
    """文献目录现在是哪一版：目录版本加上库的结构版本；目录版本靠不住时返回 None。

    靠不住（抬版本的触发器没有都装在文献表上）的库，文献被改了版本号也不会动，
    所以不给出可以记住的版本。
    """
    revision = _catalogue_revision_on(conn)
    if revision is None:
        return None
    return (revision, _structure_version_on(conn))


def ranking_version_on(conn: sqlite3.Connection) -> tuple[tuple[int, int] | None, str]:
    """排序要认的那一版数据：文献目录的版本（:func:`catalogue_stamp_on`）、未结的标题复核、
    全部决定的摘要。

    决定存了、改了、撤了，摘要就变；文献经产品增删改，目录版本就变。未结的标题复核里
    「本次导入」的成员不参与排序，复核定了也不抬目录版本（:func:`_open_review_members_on`），
    所以单独算进摘要。摘要按文献键排好了算，和读出来的先后无关。
    """
    digest = hashlib.sha256()
    for key, decision in conn.execute(
            "SELECT zotero_key, decision FROM decisions ORDER BY zotero_key"):
        digest.update(f"{len(key)}:{key}{decision}\n".encode("utf-8"))
    for review, member in sorted(_open_review_members_on(conn)):
        digest.update(f"{len(review)}:{review}{member}\n".encode("utf-8"))
    return catalogue_stamp_on(conn), digest.hexdigest()


def ranking_version(db_path: StrPath) -> tuple[tuple[int, int] | None, str]:
    """:func:`ranking_version_on`，自己开一个连接。"""
    with closing(_connect(db_path)) as conn:
        return ranking_version_on(conn)


# ---------------------------------------------------------------------------
# rankings（主动学习排序审计，SPEC §12）
# ---------------------------------------------------------------------------

_INSERT_RANKING = (
    "INSERT INTO rankings "
    "(created_at, strategy, seed, n_labeled, model_meta, zotero_key, position, score) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
)


def record_ranking(db_path: StrPath, result: RankingResult) -> int:
    """把一次重排结果写入 rankings 审计表；返回本批次 id。

    - 整个批次（每个键一行）共享同一 created_at（ISO8601）并落在同一事务内，
      批次 id = 本批插入的最大行 id（AUTOINCREMENT 单调递增，最新批次最大）；
    - 同一批次的各行以 created_at 归组（id 为逐行自增，不能作批次键）。
      为保证"最近批次"可被 :func:`latest_ranking` 唯一识别，本函数保证
      created_at **严格大于**既有最大值：同一秒内连续重排时，时间戳按秒
      顺延 +1（确定性、可复现）。D-05-02：该保证此前只对**单写者**成立——
      SELECT MAX 与批量 INSERT 之间无跨进程写锁，多进程/多线程并发重排可
      共读同一 prev、两批共用同一 created_at（latest_ranking 混批）。现在
      读-判-写整体包在 BEGIN IMMEDIATE 写事务内，跨进程串行化后不变式
      对并发写者同样成立；
    - ``order`` 为空时无行可写，返回 0；
    - 兼容旧库：写入前先执行 ``CREATE TABLE IF NOT EXISTS``（幂等、additive），
      未经新版 init_db 建过 rankings 表的数据库文件也能直接记录。
    """
    created_at = _now()
    meta_json = json.dumps(result.model_meta, ensure_ascii=False, sort_keys=True)
    with closing(_connect(db_path)) as conn, conn:
        conn.executescript(_RANKINGS_SCHEMA)  # 旧库自愈（幂等）
        # D-05-02：executescript 先提交隐式事务，此处显式开写事务，把
        # SELECT MAX 的读点与批量 INSERT 置于同一跨进程互斥的临界区。
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT MAX(created_at) FROM rankings").fetchone()
        prev_created_at = row[0] if row else None
        if prev_created_at is not None and created_at <= prev_created_at:
            created_at = (
                datetime.fromisoformat(prev_created_at) + timedelta(seconds=1)
            ).isoformat(timespec="seconds")
        cur = conn.cursor()
        for position, key in enumerate(result.order):
            cur.execute(
                _INSERT_RANKING,
                (
                    created_at,
                    result.strategy,
                    int(result.seed),
                    int(result.n_labeled),
                    meta_json,
                    key,
                    position,
                    float(result.scores.get(key, 0.0)),
                ),
            )
        batch_id = cur.lastrowid if result.order else 0
    return int(batch_id)


def latest_ranking(db_path: StrPath) -> dict | None:
    """取回最近一次重排批次；从未重排过返回 ``None``。

    最近批次 = created_at 最大的行组（record_ranking 保证其严格递增且同批
    共享）。返回 ``{"id", "created_at", "strategy", "seed", "n_labeled",
    "model_meta"(已解析 dict), "order": [按 position 升序的 zotero_key]}``，
    其中 id 为该批次最大行 id。旧库没有 rankings 表时同样返回 ``None``
    （只读判定，不产生建表副作用）。
    """
    with closing(_connect(db_path)) as conn:
        try:
            row = conn.execute("SELECT MAX(id) FROM rankings").fetchone()
        except sqlite3.OperationalError:  # 旧库无该表
            return None
        if row is None or row[0] is None:
            return None
        batch_id = int(row[0])
        header = conn.execute(
            "SELECT created_at, strategy, seed, n_labeled, model_meta "
            "FROM rankings WHERE id = ?",
            (batch_id,),
        ).fetchone()
        keys = [
            r[0]
            for r in conn.execute(
                "SELECT zotero_key FROM rankings WHERE created_at = ? "
                "ORDER BY position",
                (header[0],),
            ).fetchall()
        ]
    created_at, strategy, seed, n_labeled, meta_json = header
    return {
        "id": batch_id,
        "created_at": created_at,
        "strategy": strategy,
        "seed": int(seed),
        "n_labeled": int(n_labeled),
        "model_meta": json.loads(meta_json),
        "order": keys,
    }
