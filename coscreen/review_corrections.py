"""导入更正命令（IRL-1 B2/B3b-1/B3b-2）：预览、提交、收据与各命令的纯执行层。

本模块拥有 ``workflow_migrations`` **版本 12 / 14 / 15 / 17** 的表，不复制导入
身份判定逻辑：

* **12** ``review_study_aliases``：研究合并/拆分的历史映射（权威图在属主库；
  迁移链所达的每个库都有这张空表，读路径按 D1-47 经 aliases 解析历史依赖）。
* **14** 更正命令协议表（B2）。
* **15** ``review_report_retrieval`` / ``review_report_disposition`` /
  ``review_report_sample_scopes``：报告级检索状态、全文阶段处置与样本范围声明
  （属主库为权威）。``review_correction_operations`` 的追加列（含
  ``review_marking_json``）由 ``_ensure_operation_columns`` 惰性补齐（唯一补列
  方式，B3b-1 R1）。
* **17** ``analysis_run_report_dependencies`` / ``analysis_run_review_status``：
  跟着运行所在的库（D1-44）。建表同批做一次幂等回填（源为
  ``analysis_runs.input_snapshot_json`` 的 ``effects[]``）。

本模块还承载 B3b-1 的三个研究图命令（``edit_study_links``、``merge_studies``、
``split_study``）与 B3b-2 的两个报告状态命令（``set_retrieval``、
``set_report_disposition``）：前者写属主库的权威图，后者写属主库的报告级事实；
动作命中已算过的分析运行时把运行所在库的 ``analysis_run_review_status`` 标成
``requires_review``（不改写依赖行、不动 ``analysis_runs``），并把跨库标记结果
（``marked`` / ``unavailable``）如实写进回执的 ``review_marking``。

* ``review_correction_previews`` / ``review_correction_preview_details``：
  短时预览（命令已规范化、绑定 ``context_version`` 与有效期），无业务状态写入。
* ``review_correction_operations``：命令收据、幂等键（同主体、同任务、同键
  只认同一规范请求）与恢复所需快照（``restore_json``）。
* ``review_correction_purge_queue``：文件清理待办（**无后台线程**；提交后同步
  执行，失败由重试端点按同一 operation_id 重做清理，重启可重入）。
* ``review_correction_report_archive``：撤回最后来源且选择归档时的报告活动
  投影标记（活动队列据此排除；历史读仍可见）。

命令：``withdraw``、``replace``、``restore``、``split_report``、
``purge_original``、``purge_withdrawn``、``edit_study_links``、
``merge_studies``、``split_study``、``set_retrieval``、``set_report_disposition``、
``set_report_source``。

错误一律用本模块自己的 ``detail.code``（契约 §2 错误表），不改旧端点形状。
SQL 文本恒为字面量常量；可选条件用 ``? IS NULL OR col=?`` 短路，不做拼接。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from coscreen import review_identity as identity
from coscreen import review_imports as store
from coscreen import review_workflow as workflow
from coscreen.models import Article

#: 本模块拥有的迁移版本（全仓唯一；12 研究图 aliases、14 更正命令协议、
#: 15 报告状态（检索/处置/样本范围）、17 分析依赖与复核状态属本模块，
#: 其余号段不占用）。
STUDY_ALIASES_VERSION = 12
CORRECTIONS_VERSION = 14
REPORT_STATE_VERSION = 15
RUN_DEPENDENCIES_VERSION = 17
RUN_PENDING_VERSION = 20
VERSIONS = (STUDY_ALIASES_VERSION, CORRECTIONS_VERSION, REPORT_STATE_VERSION,
            RUN_DEPENDENCIES_VERSION, RUN_PENDING_VERSION)

#: 本阶段实现的命令（B3b-1 追加三个研究图命令；B3b-2 追加两个报告状态命令；
#: ``set_report_source`` 为来源未记录的人工补录行补记来源）。
KINDS = ('withdraw', 'replace', 'restore', 'split_report',
         'purge_original', 'purge_withdrawn',
         'edit_study_links', 'merge_studies', 'split_study',
         'set_retrieval', 'set_report_disposition', 'set_report_source')

#: 研究图命令：三者都写属主库的权威图（单人=属主；团队须裁决权 + 独立阶段全暂停）。
STUDY_KINDS = ('edit_study_links', 'merge_studies', 'split_study')

#: 报告状态命令（B3b-2 §3.2）：任务级事实，写属主库；权限与研究图命令同一道门。
REPORT_STATE_KINDS = ('set_retrieval', 'set_report_disposition')

#: 走「任务级事实」写门的命令集合（研究图 + 报告状态）。
TASK_FACT_KINDS = STUDY_KINDS + REPORT_STATE_KINDS

#: 检索状态枚举（契约 §2 ``set_retrieval``）。
RETRIEVAL_STATUSES = ('sought', 'retrieved', 'not_retrieved',
                      'awaiting_classification')

#: 全文阶段处置枚举（契约 §2 ``set_report_disposition``）。
DISPOSITION_STATUSES = ('included_report', 'companion_not_used',
                        'excluded_protocol', 'awaiting_classification')

#: 样本范围声明的独立性枚举（`scope_json.independence`）。
SAMPLE_INDEPENDENCE = ('independent', 'same', 'partially_overlapping', 'uncertain')

#: ``scope_json`` 必须含的键（可空值，但键要在——声明必须是显式的）。
SAMPLE_SCOPE_FIELDS = ('independence', 'sample_identifier', 'group', 'timepoint',
                       'locator', 'source_restoration')

#: 研究关系的角色枚举（契约 §2，与 review_report_links.LINK_ROLES 同值）。
STUDY_LINK_ROLES = ('primary', 'supplementary', 'other')

#: 分析数据逐行处置的动作枚举（merge/split 的 resolutions）。
RESOLUTION_ACTIONS = ('move', 'archive', 'review_required')

#: 逐行处置涉及的分析数据对象种类（与 review_analysis.save_study 的依赖表同口径）。
ANALYSIS_OBJECT_TABLES = (
    ('effect', 'review_effects'),
    ('rob', 'review_rob'),
    ('dta', 'review_dta_results'),
    ('qual', 'review_qual_findings'),
    ('dose', 'review_dose_curves'),
    ('binary_arm', 'review_binary_arms'),
    ('network_study', 'review_network_studies'),
    ('single_group', 'review_single_group_counts'),
)

#: 更正的计数口径（契约 §2）。
COUNT_DISPOSITIONS = ('import_error_outside_scope',
                      'eligible_search_removed_before_screening',
                      'correction_after_screening')

#: 预览/回执的失效域枚举（契约 §2）。
INVALIDATE_DOMAINS = ('imports', 'title_queue', 'full_text_queue', 'coding',
                      'studies', 'analysis', 'prisma', 'report_evidence',
                      'manuscript', 'ml_queue')

#: 单次范围上限（契约 §2：单次最多 1000 项）。
MAX_SCOPE = 1000

#: 预览详情里**字段行**的单独存储预算（收尾 S-3）。
#:
#: 字段行原先与 occurrence 行共享 ``MAX_SCOPE`` 这一个预算，而字段行排在
#: occurrence 行之后——单命令范围本身就能到 1000 个 occurrence，极端命令会把
#: 字段行整段挤出可分页范围（只剩 ``details_truncated``），违反 D1-82 §4.5
#: 「``details`` 必须经既有分页完整可达」。现在两类各有一份预算：
#:
#: * occurrence / 报告 / 文件 / 研究链接等**非字段**行：仍是 ``MAX_SCOPE``
#:   （它们的条数被命令范围本身夹住，1000 是范围上限）；
#: * 字段行：``FIELD_DETAILS_LIMIT`` 条。一个字段行 = (报告 × 字段)，报告数
#:   被范围夹在 1000 以内、字段只有 8 个，所以理论上限是 8000 行；取 8000
#:   即可覆盖**全部**可列出的字段行（不截断），同时把单次预览的存储量钉在
#:   一个可预期的上界（8000 行 × 约 200 字节 ≈ 1.6 MB 量级，随预览过期清理）。
#:   将来若字段集合扩张，这个常量要跟着涨，否则会重新出现「字段行被挤出」。
FIELD_DETAILS_LIMIT = MAX_SCOPE * 8

#: 预览有效期（秒）。过期后必须重新预览。
PREVIEW_TTL_SECONDS = 15 * 60

#: 回执失效域按命令种类。
_KIND_INVALIDATE = {
    'withdraw': ('imports', 'title_queue', 'full_text_queue', 'coding',
                 'studies', 'analysis', 'prisma', 'report_evidence',
                 'manuscript', 'ml_queue'),
    'replace': ('imports', 'title_queue', 'full_text_queue', 'coding',
                'studies', 'analysis', 'prisma', 'report_evidence',
                'manuscript', 'ml_queue'),
    'restore': ('imports', 'title_queue', 'full_text_queue', 'coding',
                'studies', 'analysis', 'prisma', 'report_evidence',
                'manuscript'),
    'split_report': ('imports', 'title_queue', 'full_text_queue', 'coding',
                     'studies', 'analysis', 'prisma', 'report_evidence',
                     'manuscript'),
    'purge_original': ('imports',),
    'purge_withdrawn': ('imports', 'title_queue', 'full_text_queue', 'coding',
                        'studies', 'analysis', 'prisma', 'report_evidence',
                        'manuscript'),
    # B3b-1：研究图命令影响共享图、研究/分析/PRISMA/关系与稿件（均含 studies/analysis）。
    'edit_study_links': ('studies', 'analysis', 'prisma', 'report_evidence',
                         'manuscript'),
    'merge_studies': ('studies', 'analysis', 'prisma', 'report_evidence',
                      'manuscript'),
    'split_study': ('studies', 'analysis', 'prisma', 'report_evidence',
                    'manuscript'),
    # B3b-2：报告状态是全文阶段事实 → 全文队列/编码/研究/分析/PRISMA/关系/稿件。
    # 检索状态还影响导入层的「拟获取」集合（prisma 的 reports_not_retrieved）。
    'set_retrieval': ('imports', 'full_text_queue', 'coding', 'studies',
                      'analysis', 'prisma', 'report_evidence', 'manuscript'),
    'set_report_disposition': ('full_text_queue', 'coding', 'studies',
                               'analysis', 'prisma', 'report_evidence',
                               'manuscript'),
    # 来源是导入层事实：按来源筛选的队列、PRISMA 来路与去重格都读它。
    'set_report_source': ('imports', 'title_queue', 'full_text_queue', 'coding',
                          'studies', 'analysis', 'prisma', 'report_evidence',
                          'manuscript'),
}

#: 工作载荷计数表：``(表名, 键列, 对象种类)``。每张表的 SQL 为字面量常量。
#: B3b-2 §3.2：检索状态（含 ``awaiting_classification``）、处置、样本范围都算
#: 「有工作」——撤回最后来源时不得把它们当「无工作」而默认归档。
_WORK_SOURCES = (
    ('decisions', 'zotero_key', 'decision'),
    ('stage2_decisions', 'zotero_key', 'fulltext_decision'),
    ('highlights', 'zotero_key', 'annotation'),
    ('fulltexts', 'zotero_key', 'attachment'),
    ('coding_values', 'zotero_key', 'coding_value'),
    ('coding_notes', 'zotero_key', 'coding_note'),
    ('review_reports', 'zotero_key', 'study_link'),
    ('review_effects', 'source_key', 'effect'),
    ('review_rob', 'source_key', 'rob'),
    ('review_dta_results', 'source_key', 'dta'),
    ('review_qual_findings', 'source_key', 'qual'),
    ('review_report_retrieval', 'report_id', 'retrieval'),
    ('review_report_disposition', 'report_id', 'disposition'),
    ('review_report_sample_scopes', 'report_id', 'sample_scope'),
)

#: 可随拆出移动的逐项对象：``object_kind -> 表名``。D1-30：逐对象 id（决定/
#: 批注/附件/编码值各用自己的行 id），归属列必须等于 ``scope.report_id``；
#: 禁止用报告键整表搬移 ``zotero_key`` 型表。D1-68/NF-3：原 ``_MOVABLE_KINDS``
#: 定义后无任何引用（死代码），已删除——可移动种类就是本字典的键集。
_MOVABLE = {
    'decision': 'decisions',
    'fulltext_decision': 'stage2_decisions',
    'annotation': 'highlights',
    'attachment': 'fulltexts',
    'coding_value': 'coding_values',
    'coding_note': 'coding_notes',
}

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS review_correction_previews(
 preview_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, actor_id TEXT NOT NULL,
 kind TEXT NOT NULL, command_json TEXT NOT NULL, request_sha256 TEXT NOT NULL,
 context_version TEXT NOT NULL, base_version INTEGER NOT NULL,
 base_catalog_revision INTEGER NOT NULL, expires_at TEXT NOT NULL,
 can_commit INTEGER NOT NULL, issues_json TEXT NOT NULL DEFAULT '[]',
 operation_id TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS review_correction_previews_expiry
 ON review_correction_previews(expires_at);
CREATE TABLE IF NOT EXISTS review_correction_preview_details(
 preview_id TEXT NOT NULL REFERENCES review_correction_previews(preview_id) ON DELETE CASCADE,
 seq INTEGER NOT NULL, object_kind TEXT NOT NULL, object_id TEXT NOT NULL,
 effect TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(preview_id,seq));
CREATE TABLE IF NOT EXISTS review_correction_operations(
 operation_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, actor_id TEXT NOT NULL,
 kind TEXT NOT NULL, status TEXT NOT NULL, idempotency_key TEXT NOT NULL,
 request_sha256 TEXT NOT NULL, context_version TEXT NOT NULL,
 counts_json TEXT NOT NULL DEFAULT '{}',
 affected_batch_ids_json TEXT NOT NULL DEFAULT '[]',
 created_report_ids_json TEXT NOT NULL DEFAULT '[]',
 created_study_ids_json TEXT NOT NULL DEFAULT '[]',
 invalidate_json TEXT NOT NULL DEFAULT '[]',
 issues_json TEXT NOT NULL DEFAULT '[]',
 review_required INTEGER NOT NULL DEFAULT 0,
 restore_available INTEGER NOT NULL DEFAULT 0,
 restore_json TEXT NOT NULL DEFAULT '{}',
 cleanup_json TEXT NOT NULL DEFAULT '{}',
 review_marking_json TEXT NOT NULL DEFAULT '{}',
 result_json TEXT NOT NULL DEFAULT '{}',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(task_id, actor_id, idempotency_key));
CREATE INDEX IF NOT EXISTS review_correction_operations_kind
 ON review_correction_operations(kind, created_at);
CREATE TABLE IF NOT EXISTS review_correction_purge_queue(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
 target_kind TEXT NOT NULL, target_id TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
 last_error TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS review_correction_purge_state
 ON review_correction_purge_queue(operation_id, state);
CREATE TABLE IF NOT EXISTS review_correction_report_archive(
 report_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL,
 basis TEXT NOT NULL DEFAULT '', archived_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_correction_recovery_keys(
 task_id TEXT NOT NULL, actor_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,
 request_sha256 TEXT NOT NULL, occurrence_id TEXT NOT NULL, batch_id TEXT NOT NULL,
 created_at TEXT NOT NULL,
 PRIMARY KEY(task_id,actor_id,idempotency_key));
'''

#: 迁移 12 的研究图历史映射（属主库为权威；成员/legacy 库按迁移链也建空表）。
#: ``study_id`` 是本条映射所属的研究；``merged_from``/``split_to`` 指向与之
#: 关联的另一研究（合并：源 -> 目标；拆分：原研究 -> 新研究）。同一 operation
#: 可写多行（一次拆分多个来源时，前端按 operation_id 归组）。
_STUDY_ALIASES_SCHEMA = '''
CREATE TABLE IF NOT EXISTS review_study_aliases(
 alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
 study_id TEXT NOT NULL, merged_from TEXT, split_to TEXT,
 operation_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_review_study_aliases_study
 ON review_study_aliases(study_id, created_at);
'''

#: 迁移 15 的报告级状态（**属主库为权威**）：检索状态、全文阶段处置、样本范围
#: 声明。三张表都按 ``report_id`` 定位（与 ``articles.zotero_key`` 同键）；
#: ``review_report_disposition`` 的 ``study_id``/``primary_report_id`` 只记录
#: 用户**显式**给出的关联（D1-43：不自动挂研究）。
#: ``review_report_sample_scopes`` 可对同一 (report, study) 留多行历史版本，
#: 读取按 version 取最新。
_REPORT_STATE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS review_report_retrieval(
 report_id TEXT PRIMARY KEY,
 status TEXT NOT NULL CHECK(status IN ('sought','retrieved','not_retrieved',
   'awaiting_classification')),
 attempt_date TEXT, evidence TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL, operation_id TEXT NOT NULL DEFAULT '',
 actor_id TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS review_report_disposition(
 report_id TEXT PRIMARY KEY,
 status TEXT NOT NULL CHECK(status IN ('included_report','companion_not_used',
   'excluded_protocol','awaiting_classification')),
 study_id TEXT, primary_report_id TEXT,
 reason_code TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL, operation_id TEXT NOT NULL DEFAULT '',
 actor_id TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS review_report_sample_scopes(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 report_id TEXT NOT NULL, study_id TEXT NOT NULL,
 scope_json TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL, actor_id TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS idx_report_sample_scopes_pair
 ON review_report_sample_scopes(report_id, study_id, version);
'''

#: 迁移 17 的依赖与复核状态（**跟着运行所在的库**，D1-44）：每张有
#: ``analysis_runs`` 的筛选员库都要有。``evidence_version`` 存运行快照里当时的
#: ``effect_version_id``（不建独立证据版本表，D1-44）。
#: 复核状态不复写 ``analysis_runs``（不可变）也不改写依赖行（D1-47）。
_RUN_DEPENDENCIES_SCHEMA = '''
CREATE TABLE IF NOT EXISTS analysis_run_report_dependencies(
 run_id TEXT NOT NULL, report_id TEXT NOT NULL, study_id TEXT NOT NULL,
 evidence_version INTEGER, PRIMARY KEY(run_id,report_id));
CREATE INDEX IF NOT EXISTS idx_run_report_deps_study
 ON analysis_run_report_dependencies(study_id, run_id);
CREATE INDEX IF NOT EXISTS idx_run_report_deps_report
 ON analysis_run_report_dependencies(report_id, run_id);
CREATE TABLE IF NOT EXISTS analysis_run_review_status(
 run_id TEXT PRIMARY KEY,
 status TEXT NOT NULL CHECK(status IN ('current','requires_review')),
 marked_at TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
 cleared_at TEXT NOT NULL DEFAULT '', cleared_by TEXT NOT NULL DEFAULT '',
 operation_id TEXT NOT NULL DEFAULT '');

'''


def _backfill_run_dependencies(conn: sqlite3.Connection) -> int:
    """迁移 17 回填：从 ``analysis_runs.input_snapshot_json.effects[]`` 取
    ``source_key``/``study_id``/``effect_version_id`` 写依赖表。

    幂等（``INSERT OR IGNORE`` + 复合主键，二跑零行）。快照没有 ``effects`` 数组
    的运行类型（没有 ``source_key`` 的）自然跳过——如实不伪零。各种 run 类型的
    ``effects[].source_key`` 键名已核实一致（合成综合、dependent GLS、multilevel
    REML、RoB v2 sensitivity 均同形）。
    """
    if not workflow.has_table(conn, 'analysis_runs'):
        return 0
    before = conn.execute(
        'SELECT COUNT(*) FROM analysis_run_report_dependencies').fetchone()[0]
    conn.execute(
        '''INSERT OR IGNORE INTO analysis_run_report_dependencies(
             run_id,report_id,study_id,evidence_version)
           SELECT r.run_id,
                  json_extract(j.value,'$.source_key'),
                  COALESCE(json_extract(j.value,'$.study_id'),''),
                  CAST(json_extract(j.value,'$.effect_version_id') AS INTEGER)
           FROM analysis_runs r, json_each(r.input_snapshot_json,'$.effects') j
           WHERE json_extract(j.value,'$.source_key') IS NOT NULL''')
    after = conn.execute(
        'SELECT COUNT(*) FROM analysis_run_report_dependencies').fetchone()[0]
    return int(after) - int(before)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_now() -> str:
    """秒级 ISO 时间戳（研究关系 ``updated_at`` 口径，与 review_analysis 一致）。"""
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _backup_usable(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(path)) as conn:
            tables = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            integrity = conn.execute('PRAGMA quick_check').fetchone()
    except (sqlite3.Error, OSError, ValueError):
        return False
    return tables > 0 and bool(integrity) and integrity[0] == 'ok'


def _verified_backup(conn: sqlite3.Connection, backup: Path) -> None:
    backup = Path(backup)
    if backup.is_file() and _backup_usable(backup):
        return
    tmp = backup.with_name(f'{backup.name}.{uuid.uuid4().hex}.tmp')
    try:
        with closing(sqlite3.connect(tmp)) as target:
            conn.backup(target)
        if not _backup_usable(tmp):
            raise ValueError(f'更正命令迁移备份不可用（复制结果校验失败）：{backup}')
        try:
            tmp.replace(backup)
        except OSError:
            if not _backup_usable(backup):
                raise
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def missing_versions(db: str | Path) -> list[int]:
    path = Path(db)
    if not path.is_file():
        return list(VERSIONS)
    with closing(workflow.connect(path, read_only=True)) as conn:
        if not workflow.has_table(conn, 'workflow_migrations'):
            return list(VERSIONS)
        applied = {int(row[0]) for row in conn.execute('SELECT version FROM workflow_migrations')}
    return [version for version in VERSIONS if version not in applied]


def prepare_backups(db: str | Path, versions: list[int]) -> None:
    path = Path(db)
    if not versions or not path.is_file() or workflow.is_fresh_database(path):
        return
    with closing(workflow.connect(path, read_only=True)) as conn:
        _verified_backup(conn, path.with_name(path.name + '.pre-irl14-corrections.bak'))


def apply_versions(conn: sqlite3.Connection, versions: list[int]) -> list[int]:
    written = []
    for version in versions:
        if conn.execute('SELECT 1 FROM workflow_migrations WHERE version=?',
                        (version,)).fetchone():
            continue
        if version == STUDY_ALIASES_VERSION:
            for statement in _STUDY_ALIASES_SCHEMA.split(';'):
                if statement.strip():
                    conn.execute(statement)
        elif version == RUN_DEPENDENCIES_VERSION:
            for statement in _RUN_DEPENDENCIES_SCHEMA.split(';'):
                if statement.strip():
                    conn.execute(statement)
            # 17 的回填：幂等（复合主键 + INSERT OR IGNORE），二跑零行。
            _backfill_run_dependencies(conn)
        elif version == RUN_PENDING_VERSION:
            from coscreen import analysis_review_pending as pending
            pending.initialize_owner(conn)
            pending.initialize_boundary(conn)
            pending.initialize_member(conn)
        elif version == REPORT_STATE_VERSION:
            for statement in _REPORT_STATE_SCHEMA.split(';'):
                if statement.strip():
                    conn.execute(statement)
        elif version == CORRECTIONS_VERSION:
            for statement in _SCHEMA.split(';'):
                if statement.strip():
                    conn.execute(statement)
            # 复审 S2：人工确认的依据自由文本（任务书 §3.1 第 5 条）。缺列才加，
            # 旧库与其他泳道已建的同一表保持兼容。
            columns = {row[1] for row in conn.execute(
                'PRAGMA table_info(workflow_import_identity_events)')}
            if 'basis' not in columns:
                conn.execute("ALTER TABLE workflow_import_identity_events "
                             "ADD COLUMN basis TEXT NOT NULL DEFAULT ''")
        conn.execute('INSERT INTO workflow_migrations VALUES(?,?)', (version, now()))
        written.append(version)
    return written


def migrate(db: str | Path) -> None:
    path = Path(db)
    workflow.migrate(path)
    missing = missing_versions(path)
    if not missing:
        return
    prepare_backups(path, missing)
    with closing(workflow.connect_for_initial_migration(path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not apply_versions(conn, missing):
            conn.rollback()


# ---------------------------------------------------------------------------
# 读版本（context_version）
# ---------------------------------------------------------------------------

def _sqlite_files(task_dir: Path) -> list[Path]:
    try:
        return sorted(p for p in Path(task_dir).iterdir()
                      if p.suffix.lower() in {'.db', '.sqlite3', '.sqlite'}
                      and p.is_file() and not p.is_symlink())
    except OSError:
        return []


#: 预览/提交失效摘要要覆盖的每个工作存储（D1-34 / D1-25）：表名 → ``(count_sql,
#: max_sql)``。覆盖 ``work_counts`` 计数的全部工作存储 + 预览效果依赖的存储。
#: B3b-1 续写研究图与分析依赖五类：``review_studies``（含 label）、
#: ``review_study_aliases``、``analysis_run_report_dependencies``、
#: ``analysis_run_review_status``；``analysis_runs`` 与 ``review_reports`` 原有的
#: 条目已含 ``SUM(effective_version)`` 以捕获「改了又改回」。SQL 文本恒为字面量
#: 常量（扫描闸门要求）；没有时间列的表用 ``MAX(rowid)`` 捕捉增删改写。
_DIGEST_SQL = (
    # 整改 R2 / D-1：每张表的 max_sql 改成**对内容敏感**的聚合——时间列
    # 之外还把键与内容列按键排序后 `GROUP_CONCAT` 进摘要，这样「同一秒原地
    # 改写」与「只改不被时间列覆盖的列」都会让 ``context_version`` 变。
    # SQL 文本恒为字面量常量（扫描闸门要求）；``char(30)`` / ``char(31)``
    # 是字段 / 行分隔符（不可打印，避免与真实文本冲突）。
    ('decisions',
     'SELECT COUNT(*) FROM decisions',
     "SELECT COALESCE(GROUP_CONCAT(zotero_key||char(30)||decision||char(30)||COALESCE(exclusion_reason,'')||char(30)||COALESCE(notes,'')||char(30)||COALESCE(tags,'')||char(30)||COALESCE(screened_at,'')||char(30)||COALESCE(updated_at,''), char(31)), '')"
     " FROM (SELECT zotero_key,decision,exclusion_reason,notes,tags,screened_at,updated_at FROM decisions ORDER BY zotero_key)"),
    ('stage2_decisions',
     'SELECT COUNT(*) FROM stage2_decisions',
     "SELECT COALESCE(GROUP_CONCAT(zotero_key||char(30)||decision||char(30)||COALESCE(exclusion_reason,'')||char(30)||COALESCE(notes,'')||char(30)||COALESCE(tags,'')||char(30)||COALESCE(screened_at,'')||char(30)||COALESCE(updated_at,''), char(31)), '')"
     " FROM (SELECT zotero_key,decision,exclusion_reason,notes,tags,screened_at,updated_at FROM stage2_decisions ORDER BY zotero_key)"),
    ('highlights',
     'SELECT COUNT(*) FROM highlights',
     "SELECT COALESCE(GROUP_CONCAT(id||char(30)||zotero_key||char(30)||page||char(30)||color||char(30)||COALESCE(note,'')||char(30)||text, char(31)), '')"
     " FROM (SELECT id,zotero_key,page,color,note,text FROM highlights ORDER BY zotero_key,page,id)"),
    ('fulltexts',
     'SELECT COUNT(*) FROM fulltexts',
     "SELECT COALESCE(GROUP_CONCAT(zotero_key||char(30)||filename||char(30)||sha256||char(30)||n_pages||char(30)||COALESCE(added_at,''), char(31)), '')"
     " FROM (SELECT zotero_key,filename,sha256,n_pages,added_at FROM fulltexts ORDER BY zotero_key)"),
    ('coding_values',
     'SELECT COUNT(*) FROM coding_values',
     "SELECT COALESCE(GROUP_CONCAT(dimension_id||char(30)||zotero_key||char(30)||COALESCE(value,'')||char(30)||COALESCE(updated_at,''), char(31)), '')"
     " FROM (SELECT dimension_id,zotero_key,value,updated_at FROM coding_values ORDER BY dimension_id,zotero_key)"),
    ('coding_notes',
     'SELECT COUNT(*) FROM coding_notes',
     "SELECT COALESCE(GROUP_CONCAT(id||char(30)||dimension_id||char(30)||zotero_key||char(30)||COALESCE(text,'')||char(30)||COALESCE(updated_at,''), char(31)), '')"
     " FROM (SELECT id,dimension_id,zotero_key,text,updated_at FROM coding_notes ORDER BY id)"),
    ('coding_dimensions',
     'SELECT COUNT(*) FROM coding_dimensions',
     "SELECT COALESCE(GROUP_CONCAT(id||char(30)||name||char(30)||dtype||char(30)||options_json||char(30)||multi_select||char(30)||COALESCE(unit,'')||char(30)||COALESCE(description,'')||char(30)||COALESCE(section,'')||char(30)||position, char(31)), '')"
     " FROM (SELECT id,name,dtype,options_json,multi_select,unit,description,section,position FROM coding_dimensions ORDER BY id)"),
    ('review_reports',
     'SELECT COUNT(*) FROM review_reports',
     "SELECT COALESCE(GROUP_CONCAT(zotero_key||char(30)||study_id||char(30)||COALESCE(role,'')||char(30)||COALESCE(locator,'')||char(30)||COALESCE(basis,''), char(31)), '')"
     " FROM (SELECT zotero_key,study_id,role,locator,basis FROM review_reports ORDER BY study_id,zotero_key)"),
    ('review_studies',
     'SELECT COUNT(*) FROM review_studies',
     "SELECT COALESCE(GROUP_CONCAT(id||char(30)||label, char(31)), '')"
     " FROM (SELECT id,label FROM review_studies ORDER BY id)"),
    ('review_study_aliases',
     'SELECT COUNT(*) FROM review_study_aliases',
     "SELECT COALESCE(GROUP_CONCAT(alias_id||char(30)||study_id||char(30)||COALESCE(merged_from,'')||char(30)||COALESCE(split_to,'')||char(30)||COALESCE(operation_id,'')||char(30)||COALESCE(created_at,''), char(31)), '')"
     " FROM (SELECT alias_id,study_id,merged_from,split_to,operation_id,created_at FROM review_study_aliases ORDER BY alias_id)"),
    ('review_effects',
     'SELECT COUNT(*) FROM review_effects',
     "SELECT COALESCE(GROUP_CONCAT(result_id||char(30)||study_id||char(30)||comparison||char(30)||outcome||char(30)||timepoint||char(30)||measure||char(30)||estimate||char(30)||se||char(30)||source_key||char(30)||selected||char(30)||COALESCE(source_locator,''), char(31)), '')"
     " FROM (SELECT result_id,study_id,comparison,outcome,timepoint,measure,estimate,se,source_key,selected,source_locator FROM review_effects ORDER BY result_id)"),
    ('review_rob',
     'SELECT COUNT(*) FROM review_rob',
     "SELECT COALESCE(GROUP_CONCAT(study_id||char(30)||comparison||char(30)||outcome||char(30)||timepoint||char(30)||framework||char(30)||reviewer||char(30)||domains_json||char(30)||overall||char(30)||overall_rationale||char(30)||source_key||char(30)||COALESCE(source_locator,'')||char(30)||COALESCE(updated_at,''), char(31)), '')"
     " FROM (SELECT study_id,comparison,outcome,timepoint,framework,reviewer,domains_json,overall,overall_rationale,source_key,source_locator,updated_at FROM review_rob ORDER BY study_id,comparison,outcome,timepoint,framework,reviewer)"),
    ('review_dta_results',
     'SELECT COUNT(*) FROM review_dta_results',
     "SELECT COALESCE(GROUP_CONCAT(study_id||char(30)||index_test||char(30)||target_condition||char(30)||threshold||char(30)||reference_standard||char(30)||tp||char(30)||fp||char(30)||fn||char(30)||tn||char(30)||source_key||char(30)||COALESCE(source_locator,''), char(31)), '')"
     " FROM (SELECT study_id,index_test,target_condition,threshold,reference_standard,tp,fp,fn,tn,source_key,source_locator FROM review_dta_results ORDER BY study_id,index_test,target_condition,threshold,reference_standard)"),
    ('review_qual_findings',
     'SELECT COUNT(*) FROM review_qual_findings',
     "SELECT COALESCE(GROUP_CONCAT(id||char(30)||study_id||char(30)||source_key||char(30)||finding||char(30)||illustration||char(30)||locator||char(30)||credibility||char(30)||COALESCE(reviewer,'')||char(30)||COALESCE(created_at,''), char(31)), '')"
     " FROM (SELECT id,study_id,source_key,finding,illustration,locator,credibility,reviewer,created_at FROM review_qual_findings ORDER BY id)"),
    # analysis_runs 是**只增表**：数据库层有 ``analysis_runs_no_update`` /
    # ``analysis_runs_no_delete`` 两个触发器（coscreen/analysis_storage.py:194/196）
    # 拒绝一切 UPDATE / DELETE，产品代码里也没有任何 UPDATE / DELETE analysis_runs
    # （全仓 grep 零命中）。因此「行数 + 最大 created_at」已足以反映全部变化，
    # **不拼 JSON 内容**——``result_json`` 单行可达数 MB，拼进 GROUP_CONCAT 会让
    # 每次预览 / 提交的 context_version 计算多等零点几秒（实测 100 个运行 ×
    # 500 KB：拼接 108 ms + SHA-256 30 ms）。若将来去掉那两个触发器，
    # ``test_irl_prisma_reconcile`` 的 ``test_analysis_runs_stays_append_only``
    # 会红，提醒重新评估本摘要。
    ('analysis_runs',
     'SELECT COUNT(*) FROM analysis_runs',
     'SELECT MAX(created_at) FROM analysis_runs'),
    ('analysis_run_report_dependencies',
     'SELECT COUNT(*) FROM analysis_run_report_dependencies',
     "SELECT COALESCE(GROUP_CONCAT(run_id||char(30)||report_id||char(30)||study_id||char(30)||COALESCE(evidence_version,''), char(31)), '')"
     " FROM (SELECT run_id,report_id,study_id,evidence_version FROM analysis_run_report_dependencies ORDER BY run_id,report_id)"),
    ('analysis_run_review_status',
     'SELECT COUNT(*) FROM analysis_run_review_status',
     "SELECT COALESCE(GROUP_CONCAT(run_id||char(30)||status||char(30)||COALESCE(marked_at,'')||char(30)||COALESCE(reason,'')||char(30)||COALESCE(cleared_at,'')||char(30)||COALESCE(cleared_by,'')||char(30)||COALESCE(operation_id,''), char(31)), '')"
     " FROM (SELECT run_id,status,marked_at,reason,cleared_at,cleared_by,operation_id FROM analysis_run_review_status ORDER BY run_id)"),
    ('review_report_retrieval',
     'SELECT COUNT(*) FROM review_report_retrieval',
     "SELECT COALESCE(GROUP_CONCAT(report_id||char(30)||status||char(30)||COALESCE(attempt_date,'')||char(30)||COALESCE(evidence,'')||char(30)||COALESCE(updated_at,'')||char(30)||COALESCE(operation_id,'')||char(30)||COALESCE(actor_id,''), char(31)), '')"
     " FROM (SELECT report_id,status,attempt_date,evidence,updated_at,operation_id,actor_id FROM review_report_retrieval ORDER BY report_id)"),
    ('review_report_disposition',
     'SELECT COUNT(*) FROM review_report_disposition',
     "SELECT COALESCE(GROUP_CONCAT(report_id||char(30)||status||char(30)||COALESCE(study_id,'')||char(30)||COALESCE(primary_report_id,'')||char(30)||COALESCE(reason_code,'')||char(30)||COALESCE(note,'')||char(30)||COALESCE(updated_at,'')||char(30)||COALESCE(operation_id,'')||char(30)||COALESCE(actor_id,''), char(31)), '')"
     " FROM (SELECT report_id,status,study_id,primary_report_id,reason_code,note,updated_at,operation_id,actor_id FROM review_report_disposition ORDER BY report_id)"),
    ('review_report_sample_scopes',
     'SELECT COUNT(*) FROM review_report_sample_scopes',
     "SELECT COALESCE(GROUP_CONCAT(id||char(30)||report_id||char(30)||study_id||char(30)||scope_json||char(30)||version||char(30)||COALESCE(created_at,'')||char(30)||COALESCE(actor_id,''), char(31)), '')"
     " FROM (SELECT id,report_id,study_id,scope_json,version,created_at,actor_id FROM review_report_sample_scopes ORDER BY id)"),
    ('title_duplicate_reviews',
     'SELECT COUNT(*) FROM title_duplicate_reviews',
     "SELECT COALESCE(GROUP_CONCAT(review_id||char(30)||normalized_title||char(30)||status||char(30)||members_json||char(30)||keeper_key||char(30)||decision_by||char(30)||COALESCE(updated_at,''), char(31)), '')"
     " FROM (SELECT review_id,normalized_title,status,members_json,keeper_key,decision_by,updated_at FROM title_duplicate_reviews ORDER BY review_id)"),
    ('title_duplicate_members',
     'SELECT COUNT(*) FROM title_duplicate_members',
     "SELECT COALESCE(GROUP_CONCAT(review_id||char(30)||zotero_key||char(30)||imported_in_batch, char(31)), '')"
     " FROM (SELECT review_id,zotero_key,imported_in_batch FROM title_duplicate_members ORDER BY review_id,zotero_key)"),
)


#: 旧布局回退（复合键升级前缺 ``effective_version``/``updated_at`` 列）：同一张表
#: 的列缺失时改用仍存在的列，避免单表 schema 差异把整库摘要拖成 ``unreadable``。
#: 键为表名，值为替换 ``max_sql`` 的字面量常量。
_DIGEST_FALLBACK = {
    # 整改 R2：旧布局（单键、无 role/locator/basis）仍要**对内容敏感**——
    # 用两列拼串，而不是与内容无关的 MAX(study_id)。
    'review_reports': "SELECT COALESCE(GROUP_CONCAT(zotero_key||char(30)||study_id, "
                      "char(31)), '') FROM (SELECT zotero_key,study_id "
                      "FROM review_reports ORDER BY zotero_key)", 
    'review_studies': "SELECT COALESCE(GROUP_CONCAT(id||char(30)||label, char(31)), '') "
                      "FROM (SELECT id,label FROM review_studies ORDER BY id)",
    'analysis_run_report_dependencies': 'SELECT MAX(rowid) FROM analysis_run_report_dependencies',
    'analysis_run_review_status': 'SELECT MAX(rowid) FROM analysis_run_review_status',
    'review_study_aliases': 'SELECT MAX(rowid) FROM review_study_aliases',
}


def _digest_table(conn, table: str, count_sql: str, max_sql: str) -> str:
    """单表摘要片段；列缺失时退回 ``_DIGEST_FALLBACK``（仍失败则该表记 unavailable）。

    逐表容错（fail-closed 只对该表）：旧布局缺列不得把整个库摘要拖成
    ``unreadable``——那会把同库所有其他存储的变化一起掩盖。
    """
    try:
        count = conn.execute(count_sql).fetchone()[0]
        latest = conn.execute(max_sql).fetchone()[0]
    except sqlite3.Error:
        fallback = _DIGEST_FALLBACK.get(table)
        if fallback is None:
            return '%s:unavailable' % table
        try:
            count = conn.execute(count_sql).fetchone()[0]
            latest = conn.execute(fallback).fetchone()[0]
        except sqlite3.Error:
            return '%s:unavailable' % table
    return '%s:%s/%s' % (table, count, latest or '')


def _member_revision_digest(task_dir: Path, owner_db: Path) -> str:
    """成员/属主筛选库的相关业务修订摘要（任何成员写入都会改变它）。

    只读打开任务目录下的每个库：**预览所计数的每个工作存储**（决策、复筛、
    批注、PDF 附件、编码值/笔记、研究关系、效应/RoB/DTA/质性发现、分析运行、
    旧标题复核）的行数与最大时间戳共同进入摘要（D1-34 / N-C1：批注写入必须
    使旧预览失效）。库不可读时以固定标记参与摘要（fail-closed：读失败不得
    伪装成「无变化」）。
    """
    parts: list[str] = []
    for path in _sqlite_files(task_dir):
        chunk = ['%s' % path.name]
        try:
            with closing(workflow.connect(path, read_only=True)) as conn:
                for table, count_sql, max_sql in _DIGEST_SQL:
                    if not workflow.has_table(conn, table):
                        continue
                    chunk.append(_digest_table(conn, table, count_sql, max_sql))
        except (sqlite3.Error, OSError):
            chunk.append('unreadable')
        parts.append('|'.join(chunk))
    # 属主库的更正状态也在目录摘要里（occurrence/候选/file 元数据）。
    try:
        with closing(workflow.connect(owner_db, read_only=True)) as conn:
            for table, query in (
                    ('workflow_import_occurrences',
                     'SELECT COUNT(*),MAX(disposition_at) FROM workflow_import_occurrences'),
                    ('workflow_import_candidates',
                     'SELECT COUNT(*),MAX(updated_at) FROM workflow_import_candidates'),
                    ('workflow_import_file_meta',
                     "SELECT COUNT(*),SUM(CASE WHEN archive_state='available' THEN 0 ELSE 1 END) FROM workflow_import_file_meta"),
                    ('review_correction_operations',
                     'SELECT COUNT(*),MAX(updated_at) FROM review_correction_operations'),
                    ('review_correction_report_archive',
                     'SELECT COUNT(*),MAX(archived_at) FROM review_correction_report_archive')):
                if not workflow.has_table(conn, table):
                    continue
                row = conn.execute(query).fetchone()
                parts.append('%s:%s/%s' % (table, row[0], row[1] or ''))
    except (sqlite3.Error, OSError):
        parts.append('owner-unreadable')
    return hashlib.sha256(';'.join(parts).encode('utf-8')).hexdigest()[:24]


def context_version(conn: sqlite3.Connection, task_dir: str | Path,
                    owner_db: str | Path) -> dict:
    """当前读版本 + 乐观锁需要的两个整数。

    ``token`` 在每次相关状态更新后变化（目录修订、owner 库版本、occurrence/
    候选/研究图/成员写）。``version``/``catalog_revision`` 供提交时条件推进。
    """
    if not workflow.has_table(conn, 'workflow_state'):
        # D1-60 根治法：库里没有工作流状态表（legacy 任务、未迁移库、只建
        # 了分析域 schema 的库）没有版本追踪——如实给「不可用」
        # （token/version/catalog_revision 全 None），绝不 500、绝不给静默
        # 空串。空串会被乐观锁当成一个合法版本，掩盖「此库无版本追踪」。
        return {'token': None, 'version': None, 'catalog_revision': None}
    row = conn.execute(
        'SELECT version,catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
    version = int(row[0]) if row else 0
    catalog = int(row[1]) if row else 0
    digest = _member_revision_digest(Path(task_dir), Path(owner_db))
    return {
        'token': 'v2.%s.%s.%s' % (version, catalog, digest),
        'version': version,
        'catalog_revision': catalog,
    }


# ---------------------------------------------------------------------------
# 归档投影（活动队列与写门读取）
# ---------------------------------------------------------------------------

def archived_report_keys(conn: sqlite3.Connection) -> set[str]:
    """当前被更正命令归档的报告键；表不存在（旧库）时为空集。

    D1-32：只有「表不存在」才是空集；其余读错误一律上抛（调用方译成 503），
    绝不把读失败伪装成「没有归档」。
    """
    if not workflow.has_table(conn, 'review_correction_report_archive'):
        return set()
    return {row[0] for row in conn.execute(
        'SELECT report_id FROM review_correction_report_archive')}


class ArchiveUnavailable(sqlite3.OperationalError):
    """归档投影读取失败（D1-32）：调用方必须译成 503，不得放行归档报告。"""


def archived_report_keys_for(db: str | Path) -> set[str]:
    """按库路径读取归档报告键（活动队列/写门过滤用）。

    D1-32「失败即关闭」：库文件不存在或归档表不存在 → 空集（旧任务无归档
    语义）；其它任何读取错误（锁忙、坏库、磁盘错误）→ 抛
    :class:`ArchiveUnavailable`，调用方返回可重试的 503，绝不静默当作无归档。
    """
    path = Path(db)
    if not path.is_file():
        return set()
    try:
        with closing(workflow.connect(path, read_only=True)) as conn:
            if not workflow.has_table(conn, 'review_correction_report_archive'):
                return set()
            return {row[0] for row in conn.execute(
                'SELECT report_id FROM review_correction_report_archive')}
    except sqlite3.OperationalError as exc:
        # 「no such table」已在上面的 has_table 短路处理；走到这里的是真实
        # 读取障碍（锁、损坏、IO），按未知处理。
        raise ArchiveUnavailable('archived report keys unreadable: %s' % exc) from exc
    except (sqlite3.Error, OSError) as exc:
        raise ArchiveUnavailable('archived report keys unreadable: %s' % exc) from exc


def get_progress_excluding(db_path: str | Path,
                           exclude_keys: set[str] | None = None) -> dict:
    """初筛进度（活动视图口径，T1-F/D1-72）：``coscreen.db.get_progress`` 的
    带排除集版本。

    ``coscreen/db.py`` 是禁改文件（T1-F），带排除集的进度实现按任务书放在本
    模块：SQL 与 ``get_progress`` 同口径——包括「标题重复待复核的条目不计入
    total」一段；``exclude_keys``（已归档报告键）在总数与已完成上**同时**
    排除。排除集为空时直接委托 ``get_progress``：新旧函数逐键相同（等价性
    用例 ``build/tests/test_irl_active_views.py``）。排除路径用同一 WHERE 的
    键化变体 + Python 过滤，不做字符串拼接 SQL。

    进度改为在决定表上数之后（开关 ``PROGRESS_FROM_DECISIONS``）：先取不带排除
    集的进度，再按主键查出这些报告里本来会计入的部分，总数和已判定同时减掉。
    结论与上面的键化变体相同；库没有文献目录版本时仍走键化变体。
    """
    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    from coscreen import db as db_mod
    from coscreen import runtime_switches
    if not excluded:
        return db_mod.get_progress(db_path)
    counts = {"include": 0, "exclude": 0, "maybe": 0}
    with closing(db_mod._connect(db_path)) as conn:
        counted = db_mod._counted_on(conn, db_path) if runtime_switches.PROGRESS_FROM_DECISIONS else None
        if counted is not None:
            gone_total, gone_counts = db_mod._excluded_from_progress_on(conn, counted.blocked, excluded)
            total = counted.total - gone_total
            counts = {decision: counted.counts[decision] - gone_counts[decision] for decision in counts}
        else:
            total = sum(
                1 for (key,) in conn.execute(
                    "SELECT a.zotero_key FROM articles a WHERE is_duplicate_of IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM title_duplicate_members m "
                    "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
                    "WHERE m.zotero_key=a.zotero_key AND m.imported_in_batch=1 "
                    "AND r.status IN ('pending','undecided'))"
                ) if str(key) not in excluded)
            for decision, key in conn.execute(
                "SELECT dec.decision, dec.zotero_key FROM decisions dec "
                "JOIN articles a ON a.zotero_key = dec.zotero_key "
                "WHERE a.is_duplicate_of IS NULL AND NOT EXISTS ("
                "SELECT 1 FROM title_duplicate_members m "
                "JOIN title_duplicate_reviews r ON r.review_id=m.review_id "
                "WHERE m.zotero_key=a.zotero_key AND m.imported_in_batch=1 "
                "AND r.status IN ('pending','undecided')) "
            ):
                if decision in counts and str(key) not in excluded:
                    counts[decision] += 1
    screened = sum(counts.values())
    return {
        "total": total,
        "screened": screened,
        "remaining": total - screened,
        "include": counts["include"],
        "exclude": counts["exclude"],
        "maybe": counts["maybe"],
    }


# ---------------------------------------------------------------------------
# 工作载荷与证据
# ---------------------------------------------------------------------------

#: 本连接上「表存在性」查询结果的缓存。
#:
#: ``sqlite3.Connection`` 不接受属性赋值、也不支持 ``weakref``，无法挂在连接
#: 上；用一个显式传入的 dict 就够了：撤回预览 / 提交的每条命令各建一个，命令
#: 结束时丢弃。同一连接上重复问同一张表的结果不会变（本进程不建表），缓存后
#: 热路径只剩真正的计数查询（F1 / 整改 R1）。
def new_table_cache() -> dict[str, bool]:
    return {}


def _table_present(conn: sqlite3.Connection, table: str,
                   cache: dict[str, bool] | None = None) -> bool:
    """``workflow.has_table`` 的缓存版本（``cache`` 由命令级调用方持有）。"""
    if cache is None:
        return workflow.has_table(conn, table)
    if table not in cache:
        cache[table] = workflow.has_table(conn, table)
    return cache[table]


def work_counts(conn: sqlite3.Connection, key: str,
                tables: dict[str, bool] | None = None) -> dict:
    """报告上的业务载荷计数（表不存在时为 0）。"""
    counts: dict[str, int] = {}
    for table, column, kind in _WORK_SOURCES:
        if not _table_present(conn, table, tables):
            continue
        if table == 'decisions':
            n = conn.execute('SELECT COUNT(*) FROM decisions WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'stage2_decisions':
            n = conn.execute('SELECT COUNT(*) FROM stage2_decisions WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'highlights':
            n = conn.execute('SELECT COUNT(*) FROM highlights WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'fulltexts':
            n = conn.execute('SELECT COUNT(*) FROM fulltexts WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'coding_values':
            n = conn.execute('SELECT COUNT(*) FROM coding_values WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'coding_notes':
            n = conn.execute('SELECT COUNT(*) FROM coding_notes WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'review_reports':
            n = conn.execute('SELECT COUNT(*) FROM review_reports WHERE zotero_key=?', (key,)).fetchone()[0]
        elif table == 'review_effects':
            n = conn.execute('SELECT COUNT(*) FROM review_effects WHERE source_key=?', (key,)).fetchone()[0]
        elif table == 'review_rob':
            n = conn.execute('SELECT COUNT(*) FROM review_rob WHERE source_key=?', (key,)).fetchone()[0]
        elif table == 'review_dta_results':
            n = conn.execute('SELECT COUNT(*) FROM review_dta_results WHERE source_key=?', (key,)).fetchone()[0]
        elif table == 'review_report_retrieval':
            n = conn.execute('SELECT COUNT(*) FROM review_report_retrieval WHERE report_id=?', (key,)).fetchone()[0]
        elif table == 'review_report_disposition':
            n = conn.execute('SELECT COUNT(*) FROM review_report_disposition WHERE report_id=?', (key,)).fetchone()[0]
        elif table == 'review_report_sample_scopes':
            n = conn.execute('SELECT COUNT(*) FROM review_report_sample_scopes WHERE report_id=?', (key,)).fetchone()[0]
        else:
            n = conn.execute('SELECT COUNT(*) FROM review_qual_findings WHERE source_key=?', (key,)).fetchone()[0]
        counts[kind] = counts.get(kind, 0) + int(n)
    if _table_present(conn, 'analysis_runs', tables):
        counts['analysis_run'] = int(conn.execute(
            'SELECT COUNT(*) FROM analysis_runs WHERE input_snapshot_json LIKE ?',
            ('%' + key + '%',)).fetchone()[0])
    # B3b-1 §3.4 / D1-44：报告若在 17 的依赖表里有行，或所在研究有待复核的运行，
    # 也算「有工作」——撤回最后来源时不得因「无工作」被默认归档。
    if _table_present(conn, 'analysis_run_report_dependencies', tables):
        counts['run_dependency'] = int(conn.execute(
            'SELECT COUNT(*) FROM analysis_run_report_dependencies WHERE report_id=?',
            (key,)).fetchone()[0])
    if (_table_present(conn, 'analysis_run_review_status', tables)
            and _table_present(conn, 'analysis_run_report_dependencies', tables)):
        counts['run_requires_review'] = int(conn.execute(
            'SELECT COUNT(*) FROM analysis_run_report_dependencies d '
            'JOIN analysis_run_review_status s ON s.run_id=d.run_id '
            "WHERE d.report_id=? AND s.status='requires_review'",
            (key,)).fetchone()[0])
    return counts


def _counts_sum(counts: dict) -> int:
    return sum(int(v or 0) for v in counts.values())


def has_work(conn: sqlite3.Connection, key: str,
             tables: dict[str, bool] | None = None) -> bool:
    return _counts_sum(work_counts(conn, key, tables)) > 0


#: 永久清理（``purge_withdrawn``）不因「任务级报告状态」而阻断：检索/处置/样本
#: 范围是任务级事实，删除报告时**级联删**（B3b-2 §3.2）——但它们在撤回/归档
#: 判定里仍算「有工作」（``work_counts``），两条口径不同。
_PURGE_NON_BLOCKING_KINDS = frozenset({'retrieval', 'disposition', 'sample_scope'})


def blocking_work_counts(conn: sqlite3.Connection, key: str) -> dict:
    """永久清理用的「阻断性工作」计数（剔除任务级报告状态三类）。"""
    counts = work_counts(conn, key)
    return {kind: value for kind, value in counts.items()
            if kind not in _PURGE_NON_BLOCKING_KINDS}


# ---------------------------------------------------------------------------
# 命令校验与范围解析
# ---------------------------------------------------------------------------

class CommandError(Exception):
    """命令形状/范围错误；API 译成 ``detail.code`` + ``detail.params``。"""

    def __init__(self, status: int, code: str, params: dict | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.params = params or {}


def _issue(code: str, severity: str, **params) -> dict:
    return {'code': code, 'severity': severity, 'params': params}


def canonical_request(command: dict) -> str:
    raw = json.dumps(command, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def normalize_command(command: dict) -> dict:
    """命令形状校验与规范化；不触碰业务状态。"""
    if not isinstance(command, dict):
        raise CommandError(422, 'invalid_command', {'field': 'body'})
    kind = command.get('kind')
    if kind not in KINDS:
        raise CommandError(422, 'invalid_command', {'field': 'kind'})
    scope = command.get('scope')
    if not isinstance(scope, dict) or not scope:
        raise CommandError(422, 'invalid_command', {'field': 'scope'})
    allowed = {'batch_id', 'file_ids', 'occurrence_ids', 'operation_id',
               'report_id', 'study_id', 'new_study_label'}
    extra = set(scope) - allowed
    if extra:
        raise CommandError(422, 'invalid_command',
                           {'field': 'scope', 'unknown': sorted(extra)})
    chosen = [name for name in ('batch_id', 'file_ids', 'occurrence_ids',
                                'operation_id', 'report_id', 'study_id',
                                'new_study_label') if name in scope]
    if len(chosen) != 1:
        raise CommandError(422, 'invalid_command',
                           {'field': 'scope', 'reason': 'exactly_one_selector'})
    selector = chosen[0]
    value = scope[selector]
    required = {
        'withdraw': {'batch_id', 'file_ids', 'occurrence_ids'},
        'replace': {'batch_id', 'file_ids', 'occurrence_ids'},
        'restore': {'operation_id'},
        'split_report': {'report_id'},
        'purge_original': {'file_ids'},
        'purge_withdrawn': {'file_ids', 'occurrence_ids'},
        'edit_study_links': {'study_id', 'new_study_label'},
        'merge_studies': {'study_id'},
        'split_study': {'study_id'},
        'set_retrieval': {'report_id'},
        'set_report_disposition': {'report_id'},
        'set_report_source': {'report_id'},
    }[kind]
    if selector not in required:
        raise CommandError(422, 'invalid_command',
                           {'field': 'scope', 'selector': selector})
    if selector in ('file_ids', 'occurrence_ids'):
        if not isinstance(value, list) or not value:
            raise CommandError(422, 'invalid_command', {'field': selector})
        if len(value) > MAX_SCOPE:
            raise CommandError(413, 'scope_too_large',
                               {'limit': MAX_SCOPE, 'count': len(value)})
        if any(not isinstance(item, str) or not item for item in value):
            raise CommandError(422, 'invalid_command', {'field': selector})
        if len(set(value)) != len(value):
            raise CommandError(422, 'invalid_command',
                               {'field': selector, 'reason': 'duplicates'})
    elif not isinstance(value, str) or not value:
        raise CommandError(422, 'invalid_command', {'field': selector})
    reason = command.get('reason')
    if reason is None:
        reason = {'code': '', 'note': ''}
    if not isinstance(reason, dict) or set(reason) - {'code', 'note'}:
        raise CommandError(422, 'invalid_command', {'field': 'reason'})
    options = command.get('options')
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise CommandError(422, 'invalid_command', {'field': 'options'})
    normalized = {'kind': kind, 'scope': {selector: value},
                  'reason': {'code': str(reason.get('code') or ''),
                             'note': str(reason.get('note') or '')},
                  'options': options}
    _validate_options(kind, options)
    return normalized


def _validate_options(kind: str, options: dict) -> None:
    if kind in ('withdraw', 'replace'):
        disposition = options.get('count_disposition')
        if disposition is not None and disposition not in COUNT_DISPOSITIONS:
            raise CommandError(422, 'invalid_command',
                               {'field': 'count_disposition'})
        resolutions = options.get('report_resolutions', [])
        if not isinstance(resolutions, list):
            raise CommandError(422, 'invalid_command',
                               {'field': 'report_resolutions'})
        for item in resolutions:
            if not isinstance(item, dict) or set(item) - {'report_id', 'action', 'basis'}:
                raise CommandError(422, 'invalid_command',
                                   {'field': 'report_resolutions'})
            if item.get('action') not in ('retain_active', 'archive_with_history'):
                raise CommandError(422, 'invalid_command',
                                   {'field': 'report_resolutions.action'})
            if not isinstance(item.get('report_id'), str) or not item['report_id']:
                raise CommandError(422, 'invalid_command',
                                   {'field': 'report_resolutions.report_id'})
    if kind == 'replace':
        batch = options.get('replacement_batch_id')
        if not isinstance(batch, str) or not batch:
            raise CommandError(422, 'invalid_command',
                               {'field': 'replacement_batch_id'})
    if kind == 'split_report':
        occurrences = options.get('occurrence_ids')
        recovery = options.get('recovery_occurrence_id')
        if bool(occurrences) == bool(recovery):
            raise CommandError(422, 'invalid_command',
                               {'field': 'occurrence_ids',
                                'reason': 'one_of_occurrence_ids_or_recovery'})
        if occurrences is not None:
            if (not isinstance(occurrences, list) or not occurrences
                    or any(not isinstance(item, str) or not item for item in occurrences)):
                raise CommandError(422, 'invalid_command',
                                   {'field': 'occurrence_ids'})
            if len(occurrences) > MAX_SCOPE:
                raise CommandError(413, 'scope_too_large',
                                   {'limit': MAX_SCOPE, 'count': len(occurrences)})
        if recovery is not None and (not isinstance(recovery, str) or not recovery):
            raise CommandError(422, 'invalid_command', {'field': 'recovery_occurrence_id'})
        assignments = options.get('assignments', [])
        if not isinstance(assignments, list):
            raise CommandError(422, 'invalid_command', {'field': 'assignments'})
        for item in assignments:
            if not isinstance(item, dict) or set(item) - {'object_kind', 'object_id', 'action'}:
                raise CommandError(422, 'invalid_command', {'field': 'assignments'})
            if any(not isinstance(item.get(key), str) or not item[key]
                   for key in ('object_kind', 'object_id')):
                raise CommandError(422, 'invalid_command', {'field': 'assignments'})
            if item.get('action') not in ('keep_original', 'move_to_split',
                                          'review_required'):
                raise CommandError(422, 'invalid_command',
                                   {'field': 'assignments.action'})
    if kind in ('purge_original', 'purge_withdrawn'):
        if options.get('acknowledged') is not True:
            raise CommandError(422, 'invalid_command', {'field': 'acknowledged'})
    if kind == 'purge_withdrawn':
        if options.get('include_unreferenced_attachments') not in (None, True, False):
            raise CommandError(422, 'invalid_command',
                               {'field': 'include_unreferenced_attachments'})
    if kind == 'edit_study_links':
        _validate_link_options(options)
        relation_id = options.get('relation_id')
        if relation_id is not None and (not isinstance(relation_id, str) or not relation_id):
            raise CommandError(422, 'invalid_command', {'field': 'relation_id'})
    elif kind == 'merge_studies':
        _validate_merge_options(options)
    elif kind == 'split_study':
        _validate_split_options(options)
    elif kind == 'set_retrieval':
        _validate_retrieval_options(options)
    elif kind == 'set_report_disposition':
        _validate_disposition_options(options)
    elif kind == 'set_report_source':
        if (set(options) - {'source_id'}
                or not isinstance(options.get('source_id'), str) or not options['source_id']):
            raise CommandError(422, 'invalid_command', {'field': 'options.source_id'})


def _validate_retrieval_options(options: dict) -> None:
    """``set_retrieval`` 的形状（契约 §2）：四选一状态、ISO 日期或 null、可空证据。"""
    if set(options) - {'status', 'attempt_date', 'evidence'}:
        raise CommandError(422, 'invalid_command',
                           {'field': 'options', 'unknown': sorted(options)})
    status = options.get('status')
    if status not in RETRIEVAL_STATUSES:
        raise CommandError(422, 'invalid_command', {'field': 'status'})
    attempt = options.get('attempt_date')
    if attempt is not None:
        if not isinstance(attempt, str) or not attempt.strip():
            raise CommandError(422, 'invalid_command', {'field': 'attempt_date'})
        try:
            # 契约 §2 只接受「ISO 8601 日期」（``YYYY-MM-DD``）：带时间的
            # 字符串在此拒绝（``date.fromisoformat`` 不接受 ``T`` 后缀）。
            parsed = date.fromisoformat(attempt.strip())
        except ValueError as exc:
            raise CommandError(422, 'invalid_command',
                               {'field': 'attempt_date'}) from exc
        # 入库前归一化为 ``YYYY-MM-DD``（永不写入时间部分）。
        options['attempt_date'] = parsed.isoformat()
    evidence = options.get('evidence')
    if evidence is not None and not isinstance(evidence, str):
        raise CommandError(422, 'invalid_command', {'field': 'evidence'})


def _validate_disposition_options(options: dict) -> None:
    """``set_report_disposition`` 的形状（契约 §2）。

    ``companion_not_used`` 必须给 ``study_id``/``primary_report_id`` 与处置理由；
    ``excluded_protocol`` 必须给 ``reason_code``（现行协议主理由）。理由是否
    真在理由库里由预览按 ``reason_db`` 复核（读不到时如实 warn，不猜）。
    """
    allowed = {'status', 'study_id', 'primary_report_id', 'reason_code', 'note'}
    if set(options) - allowed:
        raise CommandError(422, 'invalid_command',
                           {'field': 'options', 'unknown': sorted(options)})
    status = options.get('status')
    if status not in DISPOSITION_STATUSES:
        raise CommandError(422, 'invalid_command',
                           {'field': 'status'})
    for field in ('study_id', 'primary_report_id', 'reason_code', 'note'):
        value = options.get(field)
        if value is not None and not isinstance(value, str):
            raise CommandError(422, 'invalid_command', {'field': field})
    if status == 'companion_not_used':
        for field in ('study_id', 'primary_report_id'):
            if not (options.get(field) or '').strip():
                raise CommandError(422, 'invalid_command', {'field': field})
        if not (options.get('reason_code') or '').strip() and \
                not (options.get('note') or '').strip():
            raise CommandError(422, 'invalid_command',
                               {'field': 'reason_code',
                                'reason': 'companion_reason_required'})
    if status == 'excluded_protocol':
        if not (options.get('reason_code') or '').strip():
            raise CommandError(422, 'invalid_command',
                               {'field': 'reason_code',
                                'reason': 'protocol_reason_required'})


def _validate_link_item(item: dict, *, field: str, roles=STUDY_LINK_ROLES,
                        allow_action: bool = False) -> None:
    allowed = {'report_id', 'role', 'locator', 'basis'}
    if allow_action:
        allowed.add('action')
    if not isinstance(item, dict) or set(item) - allowed:
        raise CommandError(422, 'invalid_command', {'field': field})
    report_id = item.get('report_id')
    if not isinstance(report_id, str) or not report_id:
        raise CommandError(422, 'invalid_command', {'field': field + '.report_id'})
    if 'role' in item and item['role'] not in roles:
        raise CommandError(422, 'invalid_command', {'field': field + '.role'})
    for text_field in ('locator', 'basis'):
        if item.get(text_field) is not None and not isinstance(item[text_field], str):
            raise CommandError(422, 'invalid_command',
                               {'field': field + '.' + text_field})
    if allow_action and item.get('action') not in ('move', 'also_link'):
        raise CommandError(422, 'invalid_command', {'field': field + '.action'})


def _validate_resolutions(resolutions) -> None:
    if not isinstance(resolutions, list):
        raise CommandError(422, 'invalid_command', {'field': 'resolutions'})
    seen = set()
    for item in resolutions:
        if not isinstance(item, dict) or set(item) - {
                'object_kind', 'object_id', 'action', 'target_study_id'}:
            raise CommandError(422, 'invalid_command', {'field': 'resolutions'})
        if item.get('action') not in RESOLUTION_ACTIONS:
            raise CommandError(422, 'invalid_command',
                               {'field': 'resolutions.action'})
        kind = item.get('object_kind')
        if kind not in {name for name, _table in ANALYSIS_OBJECT_TABLES}:
            raise CommandError(422, 'invalid_command',
                               {'field': 'resolutions.object_kind'})
        if not isinstance(item.get('object_id'), str) or not item['object_id']:
            raise CommandError(422, 'invalid_command',
                               {'field': 'resolutions.object_id'})
        target = item.get('target_study_id')
        if target is not None and (not isinstance(target, str) or not target):
            raise CommandError(422, 'invalid_command',
                               {'field': 'resolutions.target_study_id'})
        marker = (kind, item['object_id'])
        if marker in seen:
            raise CommandError(422, 'invalid_command',
                               {'field': 'resolutions', 'reason': 'duplicates'})
        seen.add(marker)


def _validate_link_options(options: dict) -> None:
    add = options.get('add', [])
    remove = options.get('remove', [])
    if add is None:
        add = []
    if remove is None:
        remove = []
    if not isinstance(add, list) or not isinstance(remove, list):
        raise CommandError(422, 'invalid_command', {'field': 'add'})
    if 'sample_scope' in options:
        _validate_sample_scope_edit(options)
    elif not add and not remove:
        raise CommandError(422, 'invalid_command',
                           {'field': 'add', 'reason': 'nothing_to_change'})
    if len(add) + len(remove) > MAX_SCOPE:
        raise CommandError(413, 'scope_too_large',
                           {'limit': MAX_SCOPE, 'count': len(add) + len(remove)})
    for item in add:
        _validate_link_item(item, field='add')
    removed = []
    for item in remove:
        if not isinstance(item, dict) or set(item) != {'report_id'}:
            raise CommandError(422, 'invalid_command', {'field': 'remove'})
        if not isinstance(item.get('report_id'), str) or not item['report_id']:
            raise CommandError(422, 'invalid_command',
                               {'field': 'remove.report_id'})
        removed.append(item['report_id'])
    if len(removed) != len(set(removed)):
        raise CommandError(422, 'invalid_command',
                           {'field': 'remove', 'reason': 'duplicates'})
    added = [item['report_id'] for item in add]
    if len(added) != len(set(added)):
        raise CommandError(422, 'invalid_command',
                           {'field': 'add', 'reason': 'duplicates'})
    if set(added) & set(removed):
        raise CommandError(422, 'invalid_command',
                           {'field': 'add', 'reason': 'same_report_added_and_removed'})


def _validate_sample_scope_edit(options: dict) -> None:
    edit = options['sample_scope']
    if (not isinstance(edit, dict)
            or set(edit) != {'report_id', 'expected_version', 'basis', *SAMPLE_SCOPE_FIELDS}
            or options.get('add') or options.get('remove') or options.get('relation_id')
            or options.get('resolutions')):
        raise CommandError(422, 'invalid_command', {'field': 'sample_scope'})
    version = edit['expected_version']
    if type(version) is not int or version < 0:
        raise CommandError(422, 'invalid_command', {'field': 'sample_scope.expected_version'})
    for field in ('report_id', 'basis', *SAMPLE_SCOPE_FIELDS):
        if not isinstance(edit[field], str) or len(edit[field]) > 2000:
            raise CommandError(422, 'invalid_command', {'field': 'sample_scope.' + field})
    try:
        size = len(json.dumps(edit, ensure_ascii=False).encode('utf-8'))
    except UnicodeError as exc:
        raise CommandError(422, 'invalid_command', {'field': 'sample_scope'}) from exc
    if (edit['independence'] not in SAMPLE_INDEPENDENCE or not edit['report_id'].strip()
            or size > 20000):
        raise CommandError(422, 'invalid_command', {'field': 'sample_scope'})
    required = ('basis', 'locator', 'sample_identifier') if edit['independence'] == 'independent' else ('basis',)
    for field in required:
        if not edit[field].strip():
            raise CommandError(422, 'invalid_command', {'field': 'sample_scope.' + field})


def _validate_merge_options(options: dict) -> None:
    sources = options.get('source_study_ids')
    if not isinstance(sources, list) or not sources:
        raise CommandError(422, 'invalid_command', {'field': 'source_study_ids'})
    if len(sources) > MAX_SCOPE:
        raise CommandError(413, 'scope_too_large',
                           {'limit': MAX_SCOPE, 'count': len(sources)})
    if any(not isinstance(item, str) or not item for item in sources):
        raise CommandError(422, 'invalid_command', {'field': 'source_study_ids'})
    if len(set(sources)) != len(sources):
        raise CommandError(422, 'invalid_command',
                           {'field': 'source_study_ids', 'reason': 'duplicates'})
    _validate_resolutions(options.get('resolutions', []))


def _validate_split_options(options: dict) -> None:
    label = options.get('new_study_label')
    if not isinstance(label, str) or not label.strip():
        raise CommandError(422, 'invalid_command',
                           {'field': 'new_study_label'})
    report_links = options.get('report_links')
    if not isinstance(report_links, list) or not report_links:
        raise CommandError(422, 'invalid_command', {'field': 'report_links'})
    if len(report_links) > MAX_SCOPE:
        raise CommandError(413, 'scope_too_large',
                           {'limit': MAX_SCOPE, 'count': len(report_links)})
    seen = set()
    for item in report_links:
        _validate_link_item(item, field='report_links', allow_action=True)
        report_id = item['report_id']
        if report_id in seen:
            raise CommandError(422, 'invalid_command',
                               {'field': 'report_links', 'reason': 'duplicates'})
        seen.add(report_id)
    _validate_resolutions(options.get('resolutions', []))


def _occurrences_for_batch(conn, batch_id: str) -> list[dict]:
    if not conn.execute('SELECT 1 FROM workflow_import_batches WHERE id=?',
                        (batch_id,)).fetchone():
        raise CommandError(404, 'not_found', {'batch_id': batch_id})
    return [dict(row) for row in conn.execute(
        'SELECT * FROM workflow_import_occurrences WHERE batch_id=?', (batch_id,))]


def _occurrences_for_files(conn, file_ids: list[str]) -> list[dict]:
    found: list[dict] = []
    for file_id in file_ids:
        meta = conn.execute(
            'SELECT batch_id,file_index FROM workflow_import_file_meta WHERE file_id=?',
            (file_id,)).fetchone()
        if meta is None:
            raise CommandError(404, 'not_found', {'file_id': file_id})
        found.extend(dict(row) for row in conn.execute(
            'SELECT * FROM workflow_import_occurrences WHERE batch_id=? AND file_index=?',
            (meta[0], meta[1])))
    return found


def _occurrences_by_ids(conn, occurrence_ids: list[str]) -> list[dict]:
    found = []
    seen = set()
    for occurrence_id in occurrence_ids:
        row = conn.execute(
            'SELECT * FROM workflow_import_occurrences WHERE occurrence_id=?',
            (occurrence_id,)).fetchone()
        if row is None:
            raise CommandError(404, 'not_found', {'occurrence_id': occurrence_id})
        if row['occurrence_id'] not in seen:
            seen.add(row['occurrence_id'])
            found.append(dict(row))
    return found


def _report_of(conn, record_id: str):
    key, _root = store.record_target(conn, record_id)
    return key


def resolve_scope(conn, command: dict) -> dict:
    """范围解析：返回 occurrence 行、批次/文件集合与涉及报告。"""
    selector, value = next(iter(command['scope'].items()))
    if selector == 'batch_id':
        occurrences = _occurrences_for_batch(conn, value)
    elif selector == 'file_ids':
        occurrences = _occurrences_for_files(conn, value)
    elif selector == 'occurrence_ids':
        occurrences = _occurrences_by_ids(conn, value)
    else:
        occurrences = []
    if len(occurrences) > MAX_SCOPE:
        raise CommandError(413, 'scope_too_large',
                           {'limit': MAX_SCOPE, 'count': len(occurrences)})
    batch_ids = sorted({row['batch_id'] for row in occurrences})
    reports: dict[str, dict] = {}
    for row in occurrences:
        if row['disposition'] == 'purged':
            continue
        try:
            key = _report_of(conn, row['record_id'])
        except (ValueError, KeyError):
            key = None
        if key:
            reports.setdefault(key, {'report_id': key, 'occurrence_ids': []})
            reports[key]['occurrence_ids'].append(row['occurrence_id'])
    return {'occurrences': occurrences, 'batch_ids': batch_ids,
            'reports': reports, 'selector': selector}


def _stage_of(occurrence: dict, report_key: str | None, conn,
              tables: dict[str, bool] | None = None) -> str:
    """实际处置阶段：未识别 / 已识别未筛选 / 已筛选。"""
    if report_key is None:
        return 'not_identified'
    if occurrence['disposition'] in ('staged', 'awaiting_identity_review',
                                     'confirmed_duplicate', 'withdrawn',
                                     'purged'):
        # 仍在暂存、待核、仅作重复来源或已经更正撤回：撤回它只修订识别范围
        # （P02 口径）。D1-29：已撤回的行已离开识别，再次纳入范围时按未识别计。
        return 'not_identified'
    if has_work(conn, report_key, tables):
        return 'screened'
    return 'identified'


_STAGE_COUNT_DISPOSITION = {
    'not_identified': 'import_error_outside_scope',
    'identified': 'eligible_search_removed_before_screening',
    'screened': 'correction_after_screening',
}


# ---------------------------------------------------------------------------
# 预览规划
# ---------------------------------------------------------------------------

_FIELD_COUNTS = {'fields_recomputed': 'recompute',
                 'fields_kept_manual': 'keep_manual',
                 'fields_needs_review': 'needs_review',
                 'fields_kept_no_source': 'keep_no_source'}


def _new_field_plan() -> dict:
    """字段层计划的累加器（T1-G / D1-82 §4.5）。"""
    return {'counts': {name: 0 for name in _FIELD_COUNTS.values()},
            'rows': [], 'effects': []}


def _merge_field_plan(accumulator: dict, plan: dict) -> None:
    """把一个报告的计划并进总量（``details``/``effects`` 用 ``effects`` 那份）。"""
    for effect, number in (plan.get('counts') or {}).items():
        if effect in accumulator['counts']:
            accumulator['counts'][effect] += int(number or 0)
    accumulator['rows'].extend(plan.get('rows') or [])
    accumulator['effects'].extend(plan.get('effects') or [])


def _field_counts_payload(accumulator: dict) -> dict:
    """预览 ``counts`` 的字段四项（键名按契约 §2，不改成内部 effect 名）。"""
    source = accumulator.get('counts') or {}
    return {name: int(source.get(effect, 0)) for name, effect in _FIELD_COUNTS.items()}


def _file_meta(conn, batch_id: str, file_index: int):
    return conn.execute(
        'SELECT * FROM workflow_import_file_meta WHERE batch_id=? AND file_index=?',
        (batch_id, file_index)).fetchone()


def _history_refs(conn, batch_id: str, file_index: int) -> tuple[str, str] | None:
    """(history_id, digest)：原件在独立 history 库中的定位。"""
    row = conn.execute(
        'SELECT b.history_id,f.digest FROM workflow_import_batches b '
        'JOIN workflow_import_files f ON f.batch_id=b.id '
        'WHERE b.id=? AND f.file_index=?', (batch_id, file_index)).fetchone()
    return (row[0], row[1]) if row else None


def _resolve_scope_files(conn, scope: dict) -> list[tuple[str, int, str]]:
    """scope 中的文件目标：``(batch_id, file_index, file_id)``。"""
    targets: list[tuple[str, int, str]] = []
    if 'file_ids' in scope:
        for file_id in scope['file_ids']:
            meta = conn.execute(
                'SELECT batch_id,file_index,file_id FROM workflow_import_file_meta WHERE file_id=?',
                (file_id,)).fetchone()
            if meta is None:
                raise CommandError(404, 'not_found', {'file_id': file_id})
            targets.append((meta[0], int(meta[1]), meta[2]))
        return targets
    if 'batch_id' in scope:
        for row in conn.execute(
                'SELECT batch_id,file_index,file_id FROM workflow_import_file_meta WHERE batch_id=?',
                (scope['batch_id'],)):
            targets.append((row[0], int(row[1]), row[2]))
        return targets
    if 'occurrence_ids' in scope:
        for occurrence_id in scope['occurrence_ids']:
            row = conn.execute(
                'SELECT o.batch_id,o.file_index,m.file_id FROM workflow_import_occurrences o '
                'JOIN workflow_import_file_meta m ON m.batch_id=o.batch_id AND m.file_index=o.file_index '
                'WHERE o.occurrence_id=?', (occurrence_id,)).fetchone()
            if row is None:
                raise CommandError(404, 'not_found', {'occurrence_id': occurrence_id})
            if (row[0], int(row[1]), row[2]) not in targets:
                targets.append((row[0], int(row[1]), row[2]))
        return targets
    return targets


def _preview_withdraw(conn, command, scope, resolution_options, task_dir,
                      history_path, cell_values=None) -> dict:
    from coscreen import review_field_provenance as field_prov
    occurrences = scope['occurrences']
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    reports = scope['reports']
    chosen = resolution_options.get('count_disposition')
    stage_counts: dict[str, int] = {}
    per_occurrence_stage: dict[str, str] = {}
    withdrawing_ids = {row['occurrence_id'] for row in occurrences}
    field_plans = _new_field_plan()
    # F1 / 整改 R1：一个撤回命令只装配**一次**投影，所有留存的报告共用；
    # 表存在性也按命令缓存一次（每条命令新建、结束即丢）。
    field_projection = field_prov.build_projection(conn)
    tables = new_table_cache()
    for row in occurrences:
        key = None
        try:
            key = _report_of(conn, row['record_id'])
        except (ValueError, KeyError):
            key = None
        stage = _stage_of(row, key, conn, tables)
        per_occurrence_stage[row['occurrence_id']] = stage
        stage_counts[stage] = stage_counts.get(stage, 0) + 1
        # D1-35（N-P1/P2）：范围内的每一行都要能经预览详情分页到达——逐
        # occurrence 给一行详情（这是「少量例项 + 详情分页」里的完整集合）。
        if row['disposition'] not in ('withdrawn', 'purged'):
            details.append({'object_kind': 'occurrence',
                            'object_id': row['occurrence_id'],
                            'effect': 'withdraw', 'label': stage})
    # 混合阶段：单次命令只接受同口径范围（契约 §2）。
    requested: dict[str, int] = {}
    for stage, count in stage_counts.items():
        requested.setdefault(_STAGE_COUNT_DISPOSITION[stage], count)
    pre_screening = {'import_error_outside_scope',
                     'eligible_search_removed_before_screening'}
    has_screened = 'correction_after_screening' in requested
    has_pre = bool(pre_screening & set(requested))
    if has_screened and has_pre:
        issues.append(_issue('scope_requires_split', 'block',
                             stages=requested,
                             detail='scope_mixes_count_dispositions'))
    if chosen is None:
        issues.append(_issue('count_disposition_required', 'block',
                             stages=requested))
    elif has_screened and chosen != 'correction_after_screening':
        # 契约 §2：已有筛选工作的范围必须以更正口径记账（不得写成
        # 「筛选前移除」）。未开展筛选时 import_error_outside_scope 与
        # eligible_search_removed_before_screening 都成立，由调用方选择。
        issues.append(_issue('count_disposition_stage_mismatch', 'block',
                             requested=chosen, stages=requested))
    elif has_pre and chosen == 'correction_after_screening':
        issues.append(_issue('count_disposition_stage_mismatch', 'block',
                             requested=chosen, stages=requested))
    counts = dict.fromkeys(
        ('files', 'occurrences', 'reports_retained', 'reports_archived',
         'decisions', 'attachments', 'annotations', 'coding_values',
         'studies', 'analysis_runs', 'active_queue_removed', 'purge_bytes'), 0)
    counts['occurrences'] = len(occurrences)
    counts['files'] = len({(row['batch_id'], row['file_index']) for row in occurrences})
    resolutions = {}
    for item in resolution_options.get('report_resolutions', []):
        if item['action'] == 'retain_active' and not (item.get('basis') or '').strip():
            issues.append(_issue('basis_required', 'block',
                                 report_id=item['report_id']))
        resolutions[item['report_id']] = item

    def _withdrawn_occurrences() -> set[str]:
        return {row['occurrence_id'] for row in occurrences}

    # F1 / 整改 R1：「撤回后仍留在活动集合的报告」整条命令只算一次。原先它在
    # 逐报告循环里被重复调用，每次全表扫 occurrence 并逐行解析记录→报告，
    # 500 报告 × 5000 occurrence 就是千万级调用。
    remaining = _remaining_reports(conn, _withdrawn_occurrences())
    for key, data in sorted(reports.items()):
        work = work_counts(conn, key, tables)
        report_work = _counts_sum(work)
        # 依赖计数无论最终选择如何都如实列出（契约 §2 / C04：预览按权限
        # 列出筛选、批注、PDF、编码、组关系与分析依赖）。
        for kind, number in work.items():
            if not number:
                continue
            bucket = {'decision': 'decisions',
                      'fulltext_decision': 'decisions',
                      'attachment': 'attachments',
                      'annotation': 'annotations',
                      'coding_value': 'coding_values',
                      'coding_note': 'coding_values',
                      'study_link': 'studies',
                      'effect': 'analysis_runs',
                      'rob': 'analysis_runs',
                      'dta': 'analysis_runs',
                      'qual': 'analysis_runs',
                      'analysis_run': 'analysis_runs'}.get(kind)
            if bucket:
                counts[bucket] += number
            if kind in ('effect', 'rob', 'dta', 'qual', 'analysis_run',
                        'study_link'):
                details.append({'object_kind': kind, 'object_id': key,
                                'effect': 'requires_review', 'label': ''})
        last_source = key not in remaining
        if not last_source:
            # 整改 R3 建议 2：`report_resolutions` 只对「失去最后一行来源」
            # 的报告有意义。对仍有其它活动来源的报告给了选择时，如实告诉
            # 用户该选择不会被应用（warn，不阻断提交——数字本身不受影响）。
            if key in resolutions:
                issues.append(_issue('report_resolution_not_applicable', 'warn',
                                     report_id=key,
                                     requested_action=resolutions[key].get('action')))
            counts['reports_retained'] += 1
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'keep', 'label': ''})
            # 仍在活动集合：字段层按情形 B 判定（§4.4 十行表）。
            _merge_field_plan(field_plans, field_prov.plan_report_fields(
                conn, report_id=key, withdrawing_occurrences=withdrawing_ids,
                retain_active=False, projection=field_projection))
            continue
        choice = resolutions.get(key)
        if report_work and choice is None:
            issues.append(_issue('report_resolution_required', 'block',
                                 report_id=key, work=work))
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'requires_review', 'label': ''})
            continue
        action = (choice or {}).get('action') or 'archive_with_history'
        if action == 'retain_active':
            counts['reports_retained'] += 1
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'keep', 'label': ''})
            # 情形 A（§4.4）：最后一行来源被撤但显式保留——不重算、不待核。
            _merge_field_plan(field_plans, field_prov.plan_report_fields(
                conn, report_id=key, withdrawing_occurrences=withdrawing_ids,
                retain_active=True, projection=field_projection))
        else:
            counts['reports_archived'] += 1
            counts['active_queue_removed'] += 1
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'archive', 'label': ''})
            # 归档的报告不做任何字段处理（归档带历史，原样保留）。
    counts['purge_bytes'] = 0
    # §3.3c：已归档的来源行与撤回后的撤回去向都要在预览的 metric_changes 里
    # 如实预告（对账结果必须与这里逐项一致）。
    archived_extra = [key for key, data in sorted(reports.items())
                      if key not in remaining
                      and (resolutions.get(key) or {}).get('action') != 'retain_active']
    withdrawn_extra = [{'occurrence_id': row['occurrence_id'],
                        'record_id': row['record_id'],
                        'disposition': 'withdrawn',
                        'disposition_reason': chosen or ''}
                       for row in occurrences
                       if row['disposition'] not in ('withdrawn', 'purged')]
    # T1-G / D1-82 §4.5：字段层计数与逐字段详情。``details`` 必须能经既有的
    # 详情分页完整到达，所以字段行与 occurrence 行同住一个 details 列表；
    # ``effects`` 里的字段例项**复用同一份**（不重复计数、不重复列行）。
    field_effects = field_plans['effects']
    details.extend(field_effects)
    counts.update(_field_counts_payload(field_plans))
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'metric_changes': _metric_changes_or_mark(
                conn, task_dir=task_dir, archive_add=archived_extra,
                withdrawn_add=withdrawn_extra, cell_values=cell_values,
                issues=issues),
            'can_commit': not any(
                issue['severity'] == 'block' for issue in issues),
            'stage_counts': stage_counts, 'per_occurrence_stage': per_occurrence_stage,
            'requested_disposition': requested,
            'field_changes': field_plans['rows'],
            'field_effects': field_effects,
            # B3b-2 §3.5：跨库 requires_review 的范围（撤回影响到的每个报告）。
            'affected_report_ids': sorted(reports),
            'affected_study_ids': []}


def _remaining_reports(conn, withdrawing: set[str]) -> set[str]:
    """撤回给定 occurrence 后仍有其他未撤回识别来源的报告集合。"""
    remaining: set[str] = set()
    for row in conn.execute(
            'SELECT occurrence_id,record_id,disposition FROM workflow_import_occurrences'):
        if row[0] in withdrawing or row[2] in ('withdrawn', 'purged'):
            continue
        try:
            key = _report_of(conn, row[1])
        except (ValueError, KeyError):
            continue
        if key:
            remaining.add(key)
    return remaining


def _preview_replace(conn, command, scope, options, task_dir, history_path,
                     cell_values=None) -> dict:
    plan = _preview_withdraw(conn, command, scope, options, task_dir, history_path,
                             cell_values=cell_values)
    batch_id = options.get('replacement_batch_id')
    issues = plan['issues']
    if not conn.execute('SELECT 1 FROM workflow_import_batches WHERE id=?',
                        (batch_id,)).fetchone():
        issues.append(_issue('not_found', 'block', batch_id=batch_id))
    else:
        meta = identity.batch_meta(conn, batch_id)
        if not meta.get('hold_for_replacement'):
            issues.append(_issue('replacement_not_held', 'block', batch_id=batch_id))
        unresolved = conn.execute(
            "SELECT COUNT(*) FROM workflow_import_occurrences WHERE batch_id=? "
            "AND disposition='awaiting_identity_review'", (batch_id,)).fetchone()[0]
        if unresolved:
            issues.append(_issue('replacement_identity_conflict', 'block',
                                 batch_id=batch_id, count=int(unresolved)))
        plan['counts']['replacement_occurrences'] = int(conn.execute(
            'SELECT COUNT(*) FROM workflow_import_occurrences WHERE batch_id=?',
            (batch_id,)).fetchone()[0])
    plan['can_commit'] = not any(issue['severity'] == 'block' for issue in issues)
    return plan


def _preview_restore(conn, command, options, task_dir, history_path,
                     cell_values=None) -> dict:
    operation = _operation_row(conn, command['scope']['operation_id'])
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    counts = {name: 0 for name in (
        'files', 'occurrences', 'reports_restored', 'reports_retained',
        'reports_archived', 'restorable', 'unrestorable')}
    if operation is None or operation['kind'] not in ('withdraw', 'replace', 'split_report'):
        raise CommandError(404, 'not_found',
                           {'operation_id': command['scope']['operation_id']})
    restore = json.loads(operation['restore_json'] or '{}')
    occurrences = restore.get('occurrences', [])
    # A later withdrawal of the same occurrence supersedes this snapshot.  This
    # also protects operations written before restore consumption was tracked.
    occurrence_ids = {item['occurrence_id'] for item in occurrences}
    later = conn.execute(
        "SELECT restore_json FROM review_correction_operations WHERE rowid > "
        "(SELECT rowid FROM review_correction_operations WHERE operation_id=?) "
        "AND kind IN ('withdraw','replace')", (operation['operation_id'],))
    superseded = set()
    for row in later:
        superseded.update(occurrence_ids.intersection(
            item['occurrence_id'] for item in
            json.loads(row[0] or '{}').get('occurrences', [])))
    restorable_items = []
    blocked_reports = set()
    records = {}
    for item in occurrences:
        row = conn.execute(
            'SELECT disposition,record_id FROM workflow_import_occurrences WHERE occurrence_id=?',
            (item['occurrence_id'],)).fetchone()
        if row:
            records[item['occurrence_id']] = row[1]
        if item['occurrence_id'] in superseded:
            counts['unrestorable'] += 1
            details.append({'object_kind': 'occurrence', 'object_id': item['occurrence_id'],
                            'effect': 'requires_review', 'label': 'superseded'})
            if row:
                try:
                    key = _report_of(conn, row[1])
                except (ValueError, KeyError):
                    key = None
                    issues.append(_issue('restore_conflict', 'block',
                                         operation_id=operation['operation_id']))
                if key:
                    blocked_reports.add(key)
        elif row is None:
            counts['unrestorable'] += 1
            details.append({'object_kind': 'occurrence',
                            'object_id': item['occurrence_id'],
                            'effect': 'requires_review', 'label': 'missing'})
        elif row[0] != 'withdrawn':
            counts['unrestorable'] += 1
            details.append({'object_kind': 'occurrence',
                            'object_id': item['occurrence_id'],
                            'effect': 'requires_review', 'label': row[0]})
        else:
            restorable_items.append(item)
            counts['restorable'] += 1
            counts['occurrences'] += 1
            effects.append({'object_kind': 'occurrence',
                            'object_id': item['occurrence_id'],
                            'effect': 'restore', 'label': ''})
    archived_reports = set()
    for item in restorable_items:
        if item.get('prior_disposition') not in ('active', 'confirmed_duplicate'):
            continue
        record_id = records.get(item['occurrence_id'])
        try:
            key = _report_of(conn, record_id) if record_id else None
        except (ValueError, KeyError):
            key = None
            issues.append(_issue('restore_conflict', 'block',
                                 operation_id=operation['operation_id']))
        if key and conn.execute(
                'SELECT 1 FROM review_correction_report_archive a '
                'JOIN review_correction_operations op ON op.operation_id=a.operation_id '
                'JOIN articles art ON art.zotero_key=a.report_id '
                "WHERE a.report_id=? AND op.kind IN ('withdraw','replace')", (key,)).fetchone():
            archived_reports.add(key)
    archived_reports = sorted(archived_reports)
    for report_id in archived_reports:
        counts['reports_restored'] += 1
        effects.append({'object_kind': 'report', 'object_id': report_id,
                        'effect': 'restore', 'label': ''})
    counts['files'] = len({(item['batch_id'], item['file_index'])
                           for item in occurrences})
    # T1-G / D1-82 §4.5 恢复的字段层：对撤回时记下的每一行逐字段判定。当前值
    # 仍等于那次的 ``after`` → 可恢复（恢复成 ``before``）；否则撤回之后又被改
    # 过 → 不恢复，列一行 ``field_changed_since_withdraw``。
    filtered_restore = dict(restore)
    filtered_restore['occurrences'] = restorable_items
    filtered_restore['field_changes'] = [item for item in restore.get('field_changes', [])
                                         if item.get('report_id') not in blocked_reports]
    field_plan = _plan_restore_fields(conn, filtered_restore)
    for item in field_plan['effects']:
        # 只进 ``details``（与撤回同口径）：``effects`` 的示例行也从 details
        # 取，重复追加会让预览把同一字段列两遍。
        details.append(item)
    counts.update(field_plan['counts'])
    if (counts['restorable'] == 0 and counts['reports_restored'] == 0
            and field_plan['counts']['fields_restored'] == 0):
        issues.append(_issue('restore_conflict', 'block', operation_id=operation['operation_id']))
    # 恢复后报告重新进入活动视图（§3.3c 的对称面）：预览如实预告格变化。
    restored_occurrences = [item for item in occurrences
                            if any(effect['object_id'] == item['occurrence_id']
                                   and effect['effect'] == 'restore' for effect in effects)]
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'metric_changes': _metric_changes_or_mark(
                conn, task_dir=task_dir,
                archive_remove=archived_reports,
                withdrawn_remove=[item['occurrence_id']
                                  for item in restored_occurrences],
                cell_values=cell_values, issues=issues),
            'can_commit': not any(issue['severity'] == 'block' for issue in issues),
            'scope_batches': sorted({item['batch_id'] for item in occurrences}),
            'restore': filtered_restore,
            'restore_of_operation_id': operation['operation_id'],
            'field_changes': field_plan['rows'],
            'field_effects': field_plan['effects'],
            # B3b-2 §3.5：恢复影响到的报告（恢复后它们重新进入活动集合）。
            'affected_report_ids': sorted(archived_reports),
            'restorable_archived_reports': archived_reports,
            'blocked_field_reports': sorted(blocked_reports),
            'unrestorable_occurrences': counts['unrestorable'],
            'affected_study_ids': []}


def _plan_restore_fields(conn, restore: dict) -> dict:
    """恢复的逐字段计划（T1-G / D1-82 §4.5 的逆操作）。

    ``restore['field_changes']`` 是撤回时落库的完整计划（四类全列）。
    **只有 ``action == "recompute"`` 的行可恢复**（当前值仍等于 ``after`` →
    恢复成 ``before``，否则列 ``requires_review``）；``needs_review`` 行只清
    待核标记、不计数；``keep_*`` 行只是信息，原样列出、不参与恢复。

    ``rows``（落库计划）只含 ``restore`` 与 ``requires_review``；``effects`` 是
    预览展示用的全集合；``counts`` 里的 ``fields_restored`` 只数真正会回写的
    行，``fields_restore_conflicts`` 数 recompute 行里值已被改过的那些。
    """
    from coscreen import review_field_provenance as field_prov
    plan = {'rows': [], 'effects': [],
            'counts': {'fields_restored': 0, 'fields_restore_conflicts': 0}}
    for item in (restore or {}).get('field_changes') or []:
        report_id, field = item.get('report_id'), item.get('field')
        if field not in field_prov.FIELDS:
            continue
        action = item.get('action')
        object_id = '%s/%s' % (report_id, field)
        article = field_prov.load_article(conn, report_id)
        current = field_prov.field_value(article, field)
        after = item.get('after')
        before = item.get('before')
        if action == field_prov.EFFECT_RECOMPUTE:
            if article is not None and field_prov.norm(current) == field_prov.norm(after):
                plan['counts']['fields_restored'] += 1
                plan['effects'].append({
                    'object_kind': 'field', 'object_id': object_id,
                    'effect': 'restore',
                    'label': ('%s → %s' % ('' if after is None else after,
                                           '' if before is None else before))[:120]})
                plan['rows'].append({'report_id': report_id, 'field': field,
                                     'before': after, 'after': before,
                                     'action': 'restore'})
            else:
                plan['counts']['fields_restore_conflicts'] += 1
                plan['effects'].append({
                    'object_kind': 'field', 'object_id': object_id,
                    'effect': 'requires_review',
                    'label': 'field_changed_since_withdraw'})
                # 冲突也进落库计划：回执的 ``fields_restore_conflicts`` 与预览
                # 用同一份数据派生（``_apply_restore_fields`` 只执行 restore 行）。
                plan['rows'].append({'report_id': report_id, 'field': field,
                                     'before': after, 'after': before,
                                     'action': 'requires_review'})
            continue
        # needs_review / keep_*：不恢复值，只如实列出（信息项）。
        plan['effects'].append({
            'object_kind': 'field', 'object_id': object_id,
            'effect': 'keep' if action in (field_prov.EFFECT_KEEP_MANUAL,
                                           field_prov.EFFECT_KEEP_NO_SOURCE)
            else 'clear_flag',
            'label': action or ''})
    return plan


def _apply_restore_fields(conn, plan_data, *, operation_id: str) -> dict:
    """执行恢复的字段层：只回写 ``action == "restore"`` 的行，并清待核标记。"""
    from coscreen import review_field_provenance as field_prov
    field_plan = plan_data.get('field_changes') or []
    # 整批只装配一次投影（F1 / 整改 R1）。
    projection = field_prov.build_projection(conn)
    restored = 0
    restored_rows = []
    for item in field_plan:
        if item.get('action') != 'restore':
            continue
        article = projection.article(item['report_id'])
        current = field_prov.field_value(article, item['field'])
        if article is None or field_prov.norm(current) != field_prov.norm(item.get('before')):
            continue
        field_prov.set_article_field(conn, item['report_id'], item['field'],
                                     item.get('after'))
        field_prov.apply_recompute(conn, report_id=item['report_id'],
                                   field=item['field'], value=item.get('after'),
                                   operation_id=operation_id,
                                   projection=projection)
        restored += 1
        restored_rows.append({'report_id': item['report_id'], 'field': item['field'],
                              'before': item.get('before'), 'after': item.get('after'),
                              'action': 'restore'})
    # 撤回时写入的待核标记（``flagged_by`` = 那次操作号）在恢复时清除。
    source_operation = plan_data.get('restore_of_operation_id') or ''
    if source_operation:
        record_ids = set()
        for item in (plan_data.get('restore') or {}).get('occurrences') or []:
            row = conn.execute(
                'SELECT record_id FROM workflow_import_occurrences WHERE occurrence_id=?',
                (item.get('occurrence_id'),)).fetchone()
            if row is not None:
                try:
                    report_id = _report_of(conn, row[0])
                except (ValueError, KeyError):
                    continue
                if report_id not in (plan_data.get('blocked_field_reports') or []):
                    record_ids.add(row[0])
        for row in conn.execute(
                'SELECT DISTINCT record_id FROM workflow_field_provenance '
                'WHERE flagged_by=?', (source_operation,)):
            try:
                report_id = _report_of(conn, row[0])
            except (ValueError, KeyError):
                continue
            if report_id not in (plan_data.get('blocked_field_reports') or []):
                record_ids.add(row[0])
        field_prov.clear_flags(conn, record_ids, source_operation)
    return {'fields_restored': restored, 'field_changes': restored_rows}


def _split_candidates(conn, report_id: str, options: dict) -> list[dict]:
    recovery = options.get('recovery_occurrence_id')
    if recovery:
        row = conn.execute(
            'SELECT * FROM workflow_import_occurrences WHERE occurrence_id=?',
            (recovery,)).fetchone()
        if row is None:
            raise CommandError(404, 'not_found', {'recovery_occurrence_id': recovery})
        linked = conn.execute(
            '''SELECT 1 FROM workflow_import_identity_events
               WHERE occurrence_id=? AND action='recovery_occurrence' AND identity_token=?''',
            (recovery, 'report:' + report_id)).fetchone()
        if not linked or row['disposition'] != 'awaiting_identity_review':
            raise CommandError(422, 'invalid_command',
                               {'field': 'recovery_occurrence_id', 'reason': 'not_pending_for_report'})
        return [dict(row)]
    occurrences = options.get('occurrence_ids') or []
    if len(occurrences) > MAX_SCOPE:
        raise CommandError(413, 'scope_too_large',
                           {'limit': MAX_SCOPE, 'count': len(occurrences)})
    found = _occurrences_by_ids(conn, occurrences)
    for row in found:
        key = _report_of(conn, row['record_id'])
        if key != report_id:
            raise CommandError(422, 'invalid_command',
                               {'field': 'occurrence_ids',
                                'occurrence_id': row['occurrence_id'],
                                'reason': 'not_in_report'})
        if row['disposition'] not in ('active', 'confirmed_duplicate'):
            raise CommandError(422, 'invalid_command',
                               {'field': 'occurrence_ids',
                                'occurrence_id': row['occurrence_id'],
                                'reason': 'source_not_active'})
    # Reimports share the stored source row. Its active occurrences represent the same
    # citation and move together. The preview lists them before any state changes.
    explicit = {row['occurrence_id'] for row in found}
    for record_id in dict.fromkeys(row['record_id'] for row in found):
        for repeat in conn.execute(
            '''SELECT * FROM workflow_import_occurrences WHERE record_id=?
               AND disposition IN ('active','confirmed_duplicate')
               ORDER BY batch_id,file_index,row_index,occurrence_id''', (record_id,)):
            if repeat['occurrence_id'] not in explicit:
                found.append(dict(repeat))
            if len(found) > MAX_SCOPE:
                raise CommandError(413, 'scope_too_large',
                                   {'limit': MAX_SCOPE, 'count': len(found)})
    return found


def split_source_page(conn, report_id: str, *, after: str, limit: int) -> dict:
    report = conn.execute(
        '''SELECT zotero_key AS report_id,title,authors,year,item_type,doi FROM articles
           WHERE zotero_key=? AND is_duplicate_of IS NULL''', (report_id,)).fetchone()
    if report is None or report_id in archived_report_keys(conn):
        raise CommandError(404, 'not_found', {'report_id': report_id})
    rows = conn.execute(
        '''WITH RECURSIVE
           aliases(key) AS (
               SELECT ? UNION SELECT a.zotero_key FROM articles a JOIN aliases j ON a.is_duplicate_of=j.key
           ),
           records(id) AS (
               SELECT r.id FROM workflow_source_records r JOIN aliases j ON r.canonical_key=j.key
               UNION
               SELECT r.id FROM workflow_source_records r JOIN records j ON r.target_record_id=j.id
               WHERE r.canonical_key IS NULL OR r.canonical_key=''
           ),
           candidate_occs(id) AS (
               SELECT o.occurrence_id FROM workflow_import_occurrences o JOIN records r ON r.id=o.record_id
               WHERE o.disposition IN ('active','confirmed_duplicate')
               UNION
               SELECT o.occurrence_id FROM workflow_import_occurrences o
               JOIN workflow_import_identity_events e ON e.occurrence_id=o.occurrence_id
               WHERE e.action='recovery_occurrence' AND e.identity_token=?
                 AND o.disposition='awaiting_identity_review'
           )
           SELECT o.* FROM candidate_occs c JOIN workflow_import_occurrences o ON o.occurrence_id=c.id
           WHERE c.id>? ORDER BY c.id LIMIT ?''',
        (report_id, 'report:' + report_id, after, limit + 1)).fetchall()
    items = [identity.occurrence_item(conn, row) for row in rows[:limit]]
    report = dict(report)
    # 原报告只有一个具体来源时，补录题录可以准确继承它（被合并的那条题录行
    # 就来自这个来源）；有多个来源或只有占位来源时不预选，由用户选择或保持
    # 「未记录」。原报告自己的来源关联不动。
    typed = conn.execute(
        'SELECT s.id,s.name FROM workflow_article_sources a '
        'JOIN workflow_sources s ON s.id=a.source_id '
        'WHERE a.zotero_key=? AND s.id<>? ORDER BY s.id',
        (report_id, workflow.UNASSIGNED)).fetchall()
    report['sources'] = [{'id': row[0], 'name': row[1]} for row in typed]
    report['inherited_source'] = (
        {**report['sources'][0], 'basis': 'single_report_source'}
        if len(typed) == 1 else None)
    return {'report': report, 'items': items,
            'next_id': items[-1]['occurrence_id'] if len(rows) > limit else None}


def _assignment_rows(conn, report_id: str, item: dict) -> list:
    """按 object_kind 解析 assignments 项指向的工作行（逐对象 id，D1-30）。

    返回该对象**必须属于** ``report_id`` 的行（``(pk, owner_key)``）；找不到、
    归属不匹配或指向别的报告 → 422 ``invalid_command`` 并指出越界对象。
    """
    kind = item.get('object_kind')
    table_name = _MOVABLE.get(kind)
    if table_name is None:
        return []
    object_id = item.get('object_id')
    if not isinstance(object_id, str) or not object_id:
        raise CommandError(422, 'invalid_command',
                           {'field': 'assignments.object_id', 'object_kind': kind})
    if not workflow.has_table(conn, table_name):
        raise CommandError(422, 'invalid_command',
                           {'field': 'assignments.object_id', 'object_kind': kind,
                            'reason': 'object_not_found'})
    # 表名/列名都来自上方 `_MOVABLE` 固定枚举、不是请求数据；每张表各写一条
    # 字面量 SQL（扫描闸门要求），逐对象 id 绑定为参数。
    numeric = int(object_id) if object_id.isdigit() else -1
    if table_name == 'decisions':
        row = conn.execute('SELECT zotero_key, zotero_key FROM decisions WHERE zotero_key=?',
                           (object_id,)).fetchone()
    elif table_name == 'stage2_decisions':
        row = conn.execute('SELECT zotero_key, zotero_key FROM stage2_decisions '
                           'WHERE zotero_key=?', (object_id,)).fetchone()
    elif table_name == 'fulltexts':
        row = conn.execute('SELECT zotero_key, zotero_key FROM fulltexts '
                           'WHERE zotero_key=?', (object_id,)).fetchone()
    elif table_name == 'highlights':
        row = conn.execute('SELECT id, zotero_key FROM highlights WHERE id=?',
                           (numeric,)).fetchone()
    elif table_name == 'coding_values':
        # coding_values 主键是 (dimension_id, zotero_key)；逐对象 id 用 `rowid`
        # （SQLite 隐式行 id）定位，归属仍校验 zotero_key。
        row = conn.execute('SELECT rowid, zotero_key FROM coding_values WHERE rowid=?',
                           (numeric,)).fetchone()
    else:
        row = conn.execute('SELECT id, zotero_key FROM coding_notes WHERE id=?',
                           (numeric,)).fetchone()
    if row is None:
        raise CommandError(422, 'invalid_command',
                           {'field': 'assignments.object_id', 'object_kind': kind,
                            'object_id': object_id, 'reason': 'object_not_found'})
    owner_key = row[1]
    if owner_key != report_id:
        # 越界：该对象属于别的报告（或用报告键整表搬移）。逐对象 id 是唯一
        # 合法用法；报告键当 object_id 时此分支必命中（object_not_found）。
        raise CommandError(422, 'invalid_command',
                           {'field': 'assignments.object_id', 'object_kind': kind,
                            'object_id': object_id, 'reason': 'not_in_report',
                            'owner_report_id': owner_key})
    return [row]


def _validate_assignments(conn, report_id: str, options: dict) -> dict[tuple[str, str], str]:
    """Validate assignments independently even when two kinds share the same row key."""
    resolved: dict[tuple[str, str], str] = {}
    for item in options.get('assignments', []) or []:
        key = (item['object_kind'], item['object_id'])
        if key in resolved:
            raise CommandError(422, 'invalid_command',
                               {'field': 'assignments', 'reason': 'duplicate_object'})
        if key[0] in _MOVABLE:
            _assignment_rows(conn, report_id, item)
        resolved[key] = item['action']
    return resolved


def _split_assignment_objects(conn, report_id: str) -> list[dict]:
    """Give the preview an addressable row and a human-readable value for each movable item."""
    queries = {
        'decision': 'SELECT zotero_key, decision FROM decisions WHERE zotero_key=?',
        'fulltext_decision': 'SELECT zotero_key, decision FROM stage2_decisions WHERE zotero_key=?',
        'attachment': 'SELECT zotero_key, filename FROM fulltexts WHERE zotero_key=?',
        'annotation': 'SELECT id, substr(text, 1, 160) FROM highlights WHERE zotero_key=? ORDER BY page,id',
        'coding_value': '''SELECT v.rowid, substr(COALESCE(d.name || ' · ', '') || v.value, 1, 160)
                           FROM coding_values v LEFT JOIN coding_dimensions d ON d.id=v.dimension_id
                           WHERE v.zotero_key=? ORDER BY d.position,v.rowid''',
        'coding_note': '''SELECT n.id, substr(COALESCE(d.name || ' · ', '') || COALESCE(n.text, ''), 1, 160)
                          FROM coding_notes n LEFT JOIN coding_dimensions d ON d.id=n.dimension_id
                          WHERE n.zotero_key=? ORDER BY d.position,n.id''',
    }
    result = []
    for kind, query in queries.items():
        if not workflow.has_table(conn, _MOVABLE[kind]):
            continue
        for object_id, caption in conn.execute(query, (report_id,)):
            result.append({'object_kind': kind, 'object_id': str(object_id),
                           'label': str(caption or '')[:160]})
    return result


def _preview_split(conn, command, options, task_dir, history_path) -> dict:
    report_id = command['scope']['report_id']
    row = conn.execute('SELECT 1 FROM articles WHERE zotero_key=? AND is_duplicate_of IS NULL',
                       (report_id,)).fetchone()
    if row is None or report_id in archived_report_keys(conn):
        raise CommandError(404, 'not_found', {'report_id': report_id})
    candidates = _split_candidates(conn, report_id, options)
    issues: list[dict] = []
    details: list[dict] = []
    work = work_counts(conn, report_id)
    assignments = _validate_assignments(conn, report_id, options)
    effect_names = {'move_to_split': 'move', 'keep_original': 'keep',
                    'review_required': 'requires_review'}
    objects = _split_assignment_objects(conn, report_id)
    for item in objects:
        key = (item['object_kind'], item['object_id'])
        action = assignments.get(key, 'review_required')
        details.append({**item, 'effect': effect_names[action]})
    for kind, number in sorted(work.items()):
        if number and kind not in _MOVABLE:
            details.append({'object_kind': kind, 'object_id': report_id,
                            'effect': 'requires_review', 'label': str(number)})
    for (kind, object_id), action in assignments.items():
        if kind not in _MOVABLE and action == 'move_to_split':
            issues.append(_issue('assignment_not_movable', 'block',
                                 object_kind=kind, object_id=object_id))
    if work.get('attachment') and work.get('annotation'):
        moving_pdf = assignments.get(('attachment', report_id)) == 'move_to_split'
        moving_notes = sum(action == 'move_to_split' for (kind, _), action in assignments.items()
                           if kind == 'annotation')
        if moving_notes != (work['annotation'] if moving_pdf else 0):
            issues.append(_issue('split_pdf_annotations_together', 'block'))
    selected_count = len(set(options.get('occurrence_ids') or ())) or 1
    if len(candidates) > selected_count:
        issues.append(_issue('split_shared_source_occurrences', 'info',
                             selected=selected_count, total=len(candidates)))
    for source in candidates:
        item = identity.occurrence_item(conn, source)
        details.append({'object_kind': 'occurrence', 'object_id': source['occurrence_id'],
                        'effect': 'move', 'label': ' · '.join(filter(None, (
                            item['title'], item['filename'], str(source['row_index']))))[:200]})
    pending_proposals = sum(conn.execute(
        'SELECT 1 FROM workflow_import_metadata WHERE record_id=? AND action IS NULL',
        (record_id,)).fetchone() is not None
        for record_id in {source['record_id'] for source in candidates})
    resolved = [action for (kind, _), action in assignments.items() if kind in _MOVABLE]

    def moved_count(*kinds: str) -> int:
        return sum(action == 'move_to_split' for (kind, _), action in assignments.items()
                   if kind in kinds)
    # 计数分两层：``decisions`` 等是实际会迁到新报告的工作记录数（与回执同义），
    # ``*_affected`` 是原报告上本次涉及、需要逐项决定去向的工作记录数。
    work_affected = {
        'decisions_affected': work.get('decision', 0) + work.get('fulltext_decision', 0),
        'attachments_affected': work.get('attachment', 0),
        'annotations_affected': work.get('annotation', 0),
        'coding_values_affected': work.get('coding_value', 0) + work.get('coding_note', 0),
        'studies_affected': work.get('study_link', 0)}
    counts = {'occurrences': len(candidates), 'split_reports': 1,
              'assignments_moved': resolved.count('move_to_split'),
              'assignments_review_required': _counts_sum(work) - len(resolved)
                  + resolved.count('review_required'),
              'metadata_proposals_closed': pending_proposals,
              'decisions': moved_count('decision', 'fulltext_decision'),
              'attachments': moved_count('attachment'),
              'annotations': moved_count('annotation'),
              'coding_values': moved_count('coding_value', 'coding_note'),
              # 研究关系不可迁移，始终留在原报告。
              'studies': 0, **work_affected}
    return {'counts': counts, 'effects': [], 'details': details,
            'issues': issues, 'metric_changes': None,
            'can_commit': not any(issue['severity'] == 'block' for issue in issues),
            'candidates': candidates,
            'scope_batches': sorted({source['batch_id'] for source in candidates}),
            'scope_reports': [report_id],
            'work_affected': work_affected,
            'assignments_review_required': counts['assignments_review_required'],
            # B3b-2 §3.5：历史拆出影响原报告；拆出后的新报告由提交回执给出。
            'affected_report_ids': [command['scope']['report_id']],
            'affected_study_ids': []}


def _preview_purge_original(conn, command, options, task_dir, history_path) -> dict:
    targets = _resolve_scope_files(conn, command['scope'])
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    counts = {'files': len(targets), 'occurrences': 0, 'purge_bytes': 0,
              'blocked': 0}
    for batch_id, file_index, file_id in targets:
        meta = _file_meta(conn, batch_id, file_index)
        state = (meta['archive_state'] if meta else None) or 'available'
        refs = _history_refs(conn, batch_id, file_index)
        if refs is None:
            issues.append(_issue('purge_blocked', 'block', file_id=file_id,
                                 reason='history_missing'))
            counts['blocked'] += 1
            effects.append({'object_kind': 'file', 'object_id': file_id,
                            'effect': 'blocked', 'label': 'history_missing'})
            continue
        history_id, digest = refs
        if state == 'removed':
            issues.append(_issue('purge_noop', 'warn', file_id=file_id))
            effects.append({'object_kind': 'file', 'object_id': file_id,
                            'effect': 'keep', 'label': 'already_removed'})
            continue
        shared = _shared_payload_files(conn, history_id, digest,
                                       exclude={(batch_id, file_index)})
        if shared:
            # D1-39（定稿 D1-26）：「同一物理载荷」= 同一 ``import_files`` 行；
            # 每行各持一份 BLOB、无跨行共享，清本行不影响任何其他下载。同摘要
            # 只作**信息提示**（数量与例项 id），不阻断清理。
            counts.setdefault('shared_payload_info', 0)
            counts['shared_payload_info'] += 1
            details.append({'object_kind': 'file', 'object_id': file_id,
                            'effect': 'note', 'label': 'shared_payload',
                            'shared_files': shared})
        size = _payload_bytes(history_path, history_id, file_index)
        counts['purge_bytes'] += size
        counts['occurrences'] += int(conn.execute(
            'SELECT COUNT(*) FROM workflow_import_occurrences WHERE batch_id=? AND file_index=?',
            (batch_id, file_index)).fetchone()[0])
        effects.append({'object_kind': 'file', 'object_id': file_id,
                        'effect': 'remove_payload', 'label': ''})
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues, 'metric_changes': [],
            'can_commit': not any(issue['severity'] == 'block' for issue in issues)}


def _shared_payload_files(conn, history_id: str, digest: str,
                          exclude: set[tuple[str, int]]) -> list[str]:
    """同一历史导入内、同摘要且未选中的其他文件（物理载荷仍被引用）。"""
    shared = []
    for row in conn.execute(
            'SELECT batch_id,file_index,file_id FROM workflow_import_file_meta'):
        if (row[0], int(row[1])) in exclude:
            continue
        refs = _history_refs(conn, row[0], int(row[1]))
        if refs and refs[0] == history_id and refs[1] == digest:
            shared.append(row[2])
    return sorted(shared)


def _payload_bytes(history_path: Path, history_id: str, file_index: int) -> int:
    path = Path(history_path)
    if not path.is_file():
        return 0
    from coscreen import import_history
    try:
        with closing(import_history._connect(path)) as conn:
            row = conn.execute(
                'SELECT length(content) FROM import_files WHERE import_id=? AND file_index=?',
                (history_id, file_index)).fetchone()
    except (sqlite3.Error, OSError):
        return 0
    return int(row[0] or 0) if row else 0


def _original_file_plans(conn, files, removing: set[str]) -> list[dict]:
    """永久清理对每份原件的处置——预览与执行共用的唯一判据。

    条目级清理只删 ``removing``（本次明确选中的 occurrence）。同一份已存
    载荷上的其余每一行都继续引用它（未选中的已撤回行也能恢复，恢复后同样
    要下载原件），所以只要 ``in_use`` 非零，这份载荷就不进清理队列、字节
    计 0。``fingerprint`` 标识这份引用集合，提交事务里与预览落库的那份逐
    文件比对。
    """
    plans = []
    for batch_id, file_index, file_id in files:
        refs = _history_refs(conn, batch_id, file_index)
        in_use = [tuple(row) for row in conn.execute(
            'SELECT o.occurrence_id,o.disposition FROM workflow_import_occurrences o '
            'JOIN workflow_import_batches b ON b.id=o.batch_id '
            'WHERE b.history_id=? AND o.file_index=? ORDER BY o.occurrence_id',
            (refs[0], file_index))] if refs else []
        in_use = [row for row in in_use if row[0] not in removing]
        plans.append({
            'batch_id': batch_id, 'file_index': int(file_index), 'file_id': file_id,
            'history_id': refs[0] if refs else None, 'in_use': len(in_use),
            'remove': bool(refs) and not in_use,
            'fingerprint': hashlib.sha256(
                json.dumps(in_use).encode('utf-8')).hexdigest()[:16]})
    return plans


def _check_previewed_purge_plan(plans: list[dict], previewed) -> None:
    """提交事务里重验原件引用：当前引用集合须与预览落库的那份逐文件一致。

    预览之后引用有任何变化（含「预览说可删、此刻仍有在用行」）就整单拒绝
    （调用方事务回滚）并列出在用数。预览早于本判据落库的（无 ``purge_plan``）
    由 ``context_version`` 比对把关。
    """
    if not previewed:
        return
    seen = {(item['batch_id'], int(item['file_index'])): item for item in previewed}
    for item in plans:
        before = seen.get((item['batch_id'], item['file_index']))
        if before is None or before.get('fingerprint') != item['fingerprint']:
            raise CommandError(409, 'purge_blocked',
                               {'file_id': item['file_id'],
                                'reason': 'references_changed',
                                'in_use': item['in_use']})


def history_blob_in_use(conn, history_id: str, file_index: int) -> int:
    """一份历史载荷此刻仍被多少 occurrence 引用（清理执行前的最后一道闸）。"""
    return int(conn.execute(
        'SELECT COUNT(*) FROM workflow_import_occurrences o '
        'JOIN workflow_import_batches b ON b.id=o.batch_id '
        'WHERE b.history_id=? AND o.file_index=?',
        (history_id, file_index)).fetchone()[0])


def _preview_purge_withdrawn(conn, command, options, task_dir, history_path) -> dict:
    scope = resolve_scope(conn, command)
    occurrences = scope['occurrences']
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    not_withdrawn = [row['occurrence_id'] for row in occurrences
                     if row['disposition'] != 'withdrawn']
    if not_withdrawn:
        issues.append(_issue('purge_not_withdrawn', 'block',
                             occurrence_ids=not_withdrawn[:20],
                             count=len(not_withdrawn)))
    counts = {'files': 0, 'occurrences': len(occurrences), 'purge_blocked': 0,
              'purge_bytes': 0, 'reports_removed': 0, 'attachments_removed': 0,
              'payloads_removed': 0, 'payloads_kept': 0}
    files = _resolve_scope_files(conn, command['scope'])
    counts['files'] = len(files)
    blocked_reports = 0
    for key, data in sorted(scope['reports'].items()):
        # B3b-2：任务级报告状态（检索/处置/样本范围）不阻断永久清理——删报告时
        # 级联删；其余工作项照旧阻断。
        work = blocking_work_counts(conn, key)
        if _counts_sum(work):
            blocked_reports += 1
            issues.append(_issue('purge_blocked', 'block', report_id=key,
                                 reason='work_references', work=work))
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'blocked', 'label': 'work_references'})
            continue
        other = conn.execute(
            "SELECT COUNT(*) FROM workflow_import_occurrences o "
            "JOIN workflow_source_records r ON r.id=o.record_id "
            "WHERE o.disposition!='withdrawn' AND r.canonical_key=?",
            (key,)).fetchone()[0]
        if other:
            blocked_reports += 1
            issues.append(_issue('purge_blocked', 'block', report_id=key,
                                 reason='other_sources'))
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'blocked', 'label': 'other_sources'})
            continue
        counts['reports_removed'] += 1
        effects.append({'object_kind': 'report', 'object_id': key,
                        'effect': 'withdraw', 'label': 'purge'})
        pdf = _attachment_path(conn, key)
        if pdf and options.get('include_unreferenced_attachments'):
            counts['attachments_removed'] += 1
            details.append({'object_kind': 'attachment_payload', 'object_id': pdf,
                            'effect': 'remove_payload', 'label': key})
    counts['purge_blocked'] = blocked_reports
    # 条目级清理只动本次选中的行：同文件还有在用行时，原件不列为清理目标。
    plans = _original_file_plans(conn, files,
                                 {row['occurrence_id'] for row in occurrences})
    for item in plans:
        target = {'object_kind': 'file', 'object_id': item['file_id']}
        if not item['remove']:
            counts['payloads_kept'] += 1
            effects.append({**target, 'effect': 'keep',
                            'label': 'shared_original' if item['in_use'] else 'history_missing'})
            if item['in_use']:
                issues.append(_issue('shared_original_kept', 'info',
                                     file_id=item['file_id'], in_use=item['in_use']))
            continue
        counts['payloads_removed'] += 1
        counts['purge_bytes'] += _payload_bytes(history_path, item['history_id'],
                                                item['file_index'])
        effects.append({**target, 'effect': 'remove_payload', 'label': ''})
    can_commit = (not not_withdrawn and blocked_reports == 0)
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues, 'metric_changes': [], 'can_commit': can_commit,
            'scope_occurrences': occurrences,
            'scope_batches': scope['batch_ids'],
            'scope_reports': sorted(scope['reports']),
            'purge_plan': plans}


# ---------------------------------------------------------------------------
# 研究图命令（B3b-1）：edit_study_links / merge_studies / split_study
#
# 三者都写**属主库的权威图**（D1-7）；分析数据只在用户显式 resolutions 下
# 改 ``study_id`` 归属，绝不在报告之间复制数据（E.6）——不执行任何
# ``INSERT INTO review_effects ... SELECT``；``source_key`` 不动，全文报告级。
# ``requires_review`` 标记写到**运行所在的库**（D1-44），不写依赖行、不动运行。
# ---------------------------------------------------------------------------

#: 研究下的分析数据行（按 (study_id, source_key) 限定）；逐表字面量 SQL。
#: ``object_id`` 用稳定标识：效应用 result_id、RoB/DTA 用复合主键拼接、
#: 质性/单组用自增 id、剂量用复合主键拼接。这里统一用 ``rowid`` 之外的
#: 稳定文本：为兼容前端展示，全部取 ``rowid`` 文本（SQLite 隐式行 id，稳定
#: 于单库生命周期；不跨库迁移，够用于预览/回执的对象定位）。
_STUDY_ANALYSIS_ROWS = {
    'effect':
        "SELECT result_id AS object_id, study_id, source_key FROM review_effects "
        "WHERE study_id=?",
    'rob':
        "SELECT rowid AS object_id, study_id, source_key FROM review_rob "
        "WHERE study_id=?",
    'dta':
        "SELECT rowid AS object_id, study_id, source_key FROM review_dta_results "
        "WHERE study_id=?",
    'qual':
        "SELECT id AS object_id, study_id, source_key FROM review_qual_findings "
        "WHERE study_id=?",
    'dose':
        "SELECT rowid AS object_id, study_id, source_key FROM review_dose_curves "
        "WHERE study_id=?",
    'binary_arm':
        "SELECT rowid AS object_id, study_id, source_key FROM review_binary_arms "
        "WHERE study_id=?",
    'network_study':
        "SELECT rowid AS object_id, study_id, source_key FROM review_network_studies "
        "WHERE study_id=?",
    'single_group':
        "SELECT result_id AS object_id, study_id, source_key FROM review_single_group_counts "
        "WHERE study_id=?",
}

#: 分析数据行的可 move 表（改 ``study_id``），按 object_kind 索引。
_MOVABLE_ANALYSIS = {
    'effect': 'review_effects',
    'rob': 'review_rob',
    'dta': 'review_dta_results',
    'qual': 'review_qual_findings',
    'dose': 'review_dose_curves',
    'binary_arm': 'review_binary_arms',
    'network_study': 'review_network_studies',
    'single_group': 'review_single_group_counts',
}


def _study_exists(conn, study_id: str) -> bool:
    if not workflow.has_table(conn, 'review_studies'):
        return False
    return conn.execute('SELECT 1 FROM review_studies WHERE id=?',
                        (study_id,)).fetchone() is not None


def _study_analysis_rows(conn, study_id: str) -> list[dict]:
    """该研究名下所有分析数据行（逐表；缺表跳过）；用于预览与逐行处置。"""
    rows: list[dict] = []
    for kind, sql in _STUDY_ANALYSIS_ROWS.items():
        table = _MOVABLE_ANALYSIS[kind]
        if not workflow.has_table(conn, table):
            continue
        for item in conn.execute(sql, (study_id,)):
            rows.append({'object_kind': kind, 'object_id': str(item[0]),
                         'study_id': item[1], 'source_key': item[2]})
    return rows


def _study_links(conn, study_id: str) -> dict[str, tuple[str, str, str, int]]:
    """该研究当前关系：report_id → (role, locator, basis, effective_version)。"""
    from coscreen import review_report_links as link_mod
    out: dict[str, tuple[str, str, str, int]] = {}
    for item in link_mod.links(conn, study_id):
        out[item['report_id']] = (item['role'], item['locator'], item['basis'],
                                  int(item['effective_version'] or 0))
    return out


def _runs_for_studies(conn, study_ids: set[str],
                      report_ids: set[str]) -> dict[str, list[dict]]:
    """依赖表命中的运行：run_id → 依赖行列表。

    依赖表在**运行所在的库**（当前 conn 指向的库）；缺表按空集（D1-44 读路径
    容忍）。``study_id`` 命中本次涉及的研究、或 ``report_id`` 命中涉及的报告
    即算受影响。查询用固定字面量 + 参数绑定（不在循环内拼接）。
    """
    if not workflow.has_table(conn, 'analysis_run_report_dependencies'):
        return {}
    rows = conn.execute(
        'SELECT run_id,report_id,study_id FROM analysis_run_report_dependencies'
    ).fetchall()
    hits: dict[str, list[dict]] = {}
    for run_id, report_id, dep_study in rows:
        if dep_study in study_ids or report_id in report_ids:
            hits.setdefault(run_id, []).append(
                {'report_id': report_id, 'study_id': dep_study})
    return hits


def _alias_map(owner_conn) -> dict[str, str]:
    """属主库 aliases 的「源 -> 现行目标」映射（仅合并；拆分不改 id 归属）。

    读不到表 → 空映射（旧库无合并历史）。
    """
    if not workflow.has_table(owner_conn, 'review_study_aliases'):
        return {}
    mapping: dict[str, str] = {}
    for study_id, merged_from in owner_conn.execute(
            'SELECT study_id,merged_from FROM review_study_aliases '
            'WHERE merged_from IS NOT NULL ORDER BY created_at'):
        if merged_from and merged_from != study_id:
            mapping[str(merged_from)] = str(study_id)
    return mapping


def _resolve_study_in_map(mapping: dict[str, str], study_id: str) -> str:
    seen = set()
    current = study_id
    while current in mapping and current not in seen:
        seen.add(current)
        current = mapping[current]
    return current


def affected_runs_across_libraries(task_dir: str | Path, owner_db: str | Path,
                                   study_ids, report_ids) -> dict:
    """跨库列出受影响的运行。

    返回 ``{'hits': {库路径: [run_id...]}, 'unavailable': [{library, code}]}``：

    * ``hits``：命中运行的库（**内部用绝对路径作键**，不对外序列化）及其 run_id
      （D1-44：依赖表在**运行所在的库**；研究/报告的命中判据在读取时经**属主库的
      aliases** 解析，合并后的源研究 id 归到目标）；
    * ``unavailable``：**读扫描失败**的库（扫描期 ``sqlite3.Error``/``OSError``）
      逐条记 ``{'library': 库文件名, 'code': 'library_unreadable'}``——D1-32 口径：
      读失败是**未知**，不得当作「没有命中」。**D1-78**：对外只用库文件名（相对
      任务目录），绝不暴露服务器绝对路径。缺依赖表（旧库）不算失败（空集即真实空）。
    """
    studies = {str(s) for s in study_ids}
    reports = {str(r) for r in report_ids}
    out: dict[str, list[str]] = {}
    unavailable: list[dict] = []
    try:
        with closing(workflow.connect(owner_db, read_only=True)) as owner_conn:
            mapping = _alias_map(owner_conn)
            resolved_studies = {_resolve_study_in_map(mapping, sid) for sid in studies}
            # 报告目标研究：命中关系库的依赖（run 所在库）。
            for path in _sqlite_files(Path(task_dir)):
                try:
                    with closing(workflow.connect(path, read_only=True)) as conn:
                        if not workflow.has_table(
                                conn, 'analysis_run_report_dependencies'):
                            continue
                        rows = conn.execute(
                            'SELECT run_id,report_id,study_id '
                            'FROM analysis_run_report_dependencies').fetchall()
                except (sqlite3.Error, OSError):
                    unavailable.append({'library': Path(path).name,
                                        'code': 'library_unreadable'})
                    continue
                hits = sorted({run_id for run_id, report_id, dep_study in rows
                               if report_id in reports
                               or _resolve_study_in_map(mapping, str(dep_study))
                               in resolved_studies})
                if hits:
                    out[str(path)] = hits
    except (sqlite3.Error, OSError):
        # 属主库本身不可读：所有命中判据未知（含 aliases 解析）。
        return {'hits': out,
                'unavailable': [{'library': Path(owner_db).name,
                                 'code': 'library_unreadable'}, *unavailable]}
    return {'hits': out, 'unavailable': unavailable}
def mark_requires_review_across(task_dir: str | Path, owner_db: str | Path,
                                study_ids, report_ids, *, operation_id: str,
                                reason: str, conn=None,
                                current_db: str | Path | None = None) -> dict:
    """在**每个命中运行所在的库**把运行标 ``requires_review``（D1-44 / D1-47）。

    ``conn``/``current_db``：调用方已持有写事务的连接及其库路径——同库的命中
    行**就地**用该连接标记（避免对同一文件再开写连接造成自锁）；其余库各开
    独立写事务。不改写依赖行、不动 ``analysis_runs``。

    返回结构化结果（M-1，供回执与操作记录透传，禁止静默；**D1-78** 对外只用
    库文件名、绝不暴露绝对路径）：

    * ``{'marked': {库文件名: 本次新标记数}, 'unavailable': [{library, code}]}``；
    * ``code``：读扫描失败 ``library_unreadable``，写标记失败 ``library_locked``
      （锁/写事务失败）；两者与「无命中 0 行」区分开；
    * 读扫描与写阶段可能各报同一库一次，按 ``(library, code)`` 去重；
    * 缺复核状态表（旧库）跳过并计入 0（真实空，不是失败）。
    """
    marked: dict[str, int] = {}
    unavailable: list[dict] = []
    current = Path(current_db).resolve() if current_db is not None else None
    scan = affected_runs_across_libraries(task_dir, owner_db, study_ids, report_ids)
    unavailable.extend(scan['unavailable'])
    for path, run_ids in scan['hits'].items():
        library = Path(path).name
        try:
            if current is not None and Path(path).resolve() == current and conn is not None:
                if not workflow.has_table(conn, 'analysis_run_review_status'):
                    marked[library] = 0
                    continue
                marked[library] = _mark_runs_requires_review(
                    conn, run_ids, operation_id=operation_id, reason=reason)
                continue
            with closing(workflow.connect(path)) as other, other:
                other.execute('BEGIN IMMEDIATE')
                if not workflow.has_table(other, 'analysis_run_review_status'):
                    other.rollback()
                    marked[library] = 0
                    continue
                marked[library] = _mark_runs_requires_review(
                    other, run_ids, operation_id=operation_id, reason=reason)
        except (sqlite3.Error, OSError):
            unavailable.append({'library': library, 'code': 'library_locked'})
    seen: set = set()
    unique: list[dict] = []
    for item in unavailable:
        marker = (item['library'], item['code'])
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(item)
    return {'marked': marked, 'unavailable': unique}
def _study_link_changes(kind, options, result) -> dict:
    """Project only membership changes. A newly created study needs a distinct key."""
    if kind == 'merge_studies':
        target = result['target_study_id']
        return {'study_links_add': [(row['report_id'], target)
                                    for row in result['moved_links']],
                'study_links_remove_studies': options['source_study_ids']}
    if kind == 'split_study':
        target = 'preview-study-' + uuid.uuid4().hex
        moved, copied = result['moved_report_ids'], result['copied_report_ids']
        return {'study_links_add': [(key, target) for key in (*moved, *copied)],
                'study_links_remove': [(key, result['source_study_id']) for key in moved]}
    target = result['study_id'] or 'preview-study-' + uuid.uuid4().hex
    return {'study_links_add': [(row['report_id'], target) for row in options.get('add') or ()],
            'study_links_remove': [(row['report_id'], target)
                                   for row in options.get('remove') or ()]}


def _validate_study_reports_live(conn, report_ids: list[str]) -> list[dict]:
    """报告必须在 ``articles``（非重复）且未归档；返回 issues。

    归档报告（B2 归档表）→ ``block`` 并给原因码 ``report_archived``；重复/缺失
    → ``block`` 并给 ``report_missing_or_duplicate``。
    """
    issues: list[dict] = []
    archived = archived_report_keys(conn)
    for report_id in report_ids:
        if report_id in archived:
            issues.append(_issue('report_archived', 'block', report_id=report_id))
            continue
        row = conn.execute(
            'SELECT is_duplicate_of FROM articles WHERE zotero_key=?',
            (report_id,)).fetchone()
        if row is None or row[0] is not None:
            issues.append(_issue('report_missing_or_duplicate', 'block',
                                 report_id=report_id))
    return issues


def _validate_relation_id(conn, relation_id: str | None, report_ids: set[str]) -> dict | None:
    """``relation_id`` 给了就必须一致且范围相符；否则返回 issue。

    一致 = ``report_evidence_state`` 共享行（actor='*'）里存在该 id 的关系，且
    关系对（a,b）全在本研究范围内。缺表/缺行 → ``block``（relation_not_found
    或 relation_out_of_scope）。
    """
    if relation_id is None:
        return None
    if not workflow.has_table(conn, 'report_evidence_state'):
        return _issue('relation_not_found', 'block', relation_id=relation_id)
    row = conn.execute("SELECT state FROM report_evidence_state WHERE actor='*'").fetchone()
    links = []
    if row is not None:
        try:
            links = json.loads(row[0]).get('links') or []
        except (TypeError, ValueError):
            links = []
    match = next((link for link in links if str(link.get('id')) == relation_id), None)
    if match is None:
        return _issue('relation_not_found', 'block', relation_id=relation_id)
    pair = {str(match.get('a')), str(match.get('b'))}
    if not pair <= report_ids:
        return _issue('relation_out_of_scope', 'block', relation_id=relation_id,
                      reports=sorted(pair - report_ids))
    return None


def _main_db_path(conn) -> str:
    """当前连接的主库文件路径（``PRAGMA database_list`` 的 main 行）。"""
    try:
        for row in conn.execute('PRAGMA database_list'):
            if row[1] == 'main':
                return str(row[2])
    except sqlite3.Error:
        pass
    return ''


def _library_unavailable_issues(task_dir, owner_db) -> list[dict]:
    """预览阶段（只读）：研究图命令扫描依赖库，读不到的库给一条 ``warn`` 级
    ``library_unavailable`` issue（M-1 第 3 点）。

    **不**做成 ``block``：WAL 下成员普通读写不阻塞预览扫描，仅损坏/权限才会
    触发；即便触发，block 会让属主在成员离线带锁期间永远改不了共享图。回执 +
    操作记录 + 本 warn 已满足「不静默」（未知不等于没有）。
    ``affected_runs_across_libraries`` 只读、零写入。**D1-78**：issue 参数只用库
    文件名（``library``），不暴露服务器绝对路径。
    """
    from pathlib import Path as _Path
    scan = affected_runs_across_libraries(_Path(task_dir), _Path(owner_db), set(), set())
    return [_issue('library_unavailable', 'warn', library=item['library'],
                   reason_code=item['code'])
            for item in scan['unavailable']]


def _preview_edit_study_links(conn, command, options) -> dict:
    scope = command['scope']
    study_id = scope.get('study_id')
    new_label = scope.get('new_study_label')
    add = options.get('add') or []
    remove = options.get('remove') or []
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    existing = _study_links(conn, study_id) if study_id else {}
    if study_id and not _study_exists(conn, study_id):
        raise CommandError(404, 'not_found', {'study_id': study_id})
    sample_edit = options.get('sample_scope')
    sample_ids = set()
    if sample_edit is not None:
        report_id = sample_edit['report_id']
        sample_ids.add(report_id)
        issues.extend(_preview_sample_scope_edit(conn, study_id, report_id, existing, sample_edit))
        details.append({'object_kind': 'study_link', 'object_id': report_id,
                        'effect': 'keep', 'label': sample_edit['independence']})
    if study_id and not existing and not add:
        # 空研究不允许仅改名/仅移除（无意义且违反 save_study 的「至少一报告」）。
        issues.append(_issue('study_has_no_reports', 'block', study_id=study_id))
    add_ids = [item['report_id'] for item in add]
    remove_ids = [item['report_id'] for item in remove]
    issues.extend(_validate_study_reports_live(conn, add_ids))
    relation_issue = _validate_relation_id(
        conn, options.get('relation_id'),
        set(existing) | set(add_ids))
    if relation_issue:
        issues.append(relation_issue)
    # 依赖：移除的报告若在本研究下有分析数据（效应/RoB/DTA/定性/剂量…），
    # 预览必须列出依赖；未给逐行处置则 can_commit:false（block）。
    resolutions = {(r['object_kind'], r['object_id']): r
                   for r in (options.get('resolutions') or [])}
    analysis = _study_analysis_rows(conn, study_id) if study_id else []
    blocked_removals = []
    for item in remove:
        report_id = item['report_id']
        if report_id not in existing:
            # 移除不存在的关系：当作无变化（info），不阻断（幂等友好）。
            effects.append({'object_kind': 'study_link', 'object_id': report_id,
                            'effect': 'keep', 'label': 'not_linked'})
            continue
        used = [row for row in analysis if row['source_key'] == report_id]
        if used:
            unresolved = [row for row in used
                          if (row['object_kind'], row['object_id']) not in resolutions]
            if unresolved:
                blocked_removals.append(report_id)
                for row in used:
                    effects.append({'object_kind': row['object_kind'],
                                    'object_id': row['object_id'],
                                    'effect': 'requires_review',
                                    'label': report_id})
                    details.append({'object_kind': row['object_kind'],
                                    'object_id': row['object_id'],
                                    'effect': 'requires_review',
                                    'label': report_id})
                issues.append(_issue('analysis_dependency', 'block',
                                     report_id=report_id,
                                     objects=len(unresolved)))
            else:
                effects.append({'object_kind': 'study_link', 'object_id': report_id,
                                'effect': 'move', 'label': ''})
        else:
            effects.append({'object_kind': 'study_link', 'object_id': report_id,
                            'effect': 'move', 'label': ''})
    for item in add:
        role = item.get('role') or 'primary'
        if item['report_id'] in existing:
            effects.append({'object_kind': 'study_link', 'object_id': item['report_id'],
                            'effect': 'keep', 'label': 'relationship_updated'})
        else:
            effects.append({'object_kind': 'study_link', 'object_id': item['report_id'],
                            'effect': 'move', 'label': role})
    affected_reports = set(add_ids) | set(remove_ids) | sample_ids
    affected = _runs_for_studies(conn, {study_id} if study_id else set(), affected_reports)
    for run_id in sorted(affected):
        details.append({'object_kind': 'analysis_run', 'object_id': run_id,
                        'effect': 'requires_review', 'label': ''})
    # 计数分两层：``<对象>`` 是实际会新建/改写的关系数（与回执同义），
    # ``<对象>_affected`` 是本次涉及的对象数（无论最终是否变化）。
    counts = {'studies': 0 if study_id else 1, 'studies_affected': 1,
              'reports': len({i for i in add_ids if i not in existing}
                             | {i for i in remove_ids if i in existing} | sample_ids),
              'reports_affected': len(affected_reports),
              'links_added': len([i for i in add_ids if i not in existing]),
              'links_updated': len([i for i in add_ids if i in existing]),
              'links_removed': len([i for i in remove_ids if i in existing]),
              'analysis_runs': len(affected)}
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'can_commit': not any(i['severity'] == 'block' for i in issues),
            'affected_runs': sorted(affected),
            'affected_study_ids': [study_id] if study_id else [],
            'affected_report_ids': sorted(affected_reports),
            'study_id': study_id, 'new_study_label': new_label}


def _preview_sample_scope_edit(conn, study_id, report_id, existing, edit) -> list[dict]:
    from coscreen import review_analysis

    if report_id not in existing:
        return [_issue('sample_scope_requires_link', 'block', report_id=report_id)]
    issues = _validate_study_reports_live(conn, [report_id])
    if issues:
        return issues
    if not workflow.has_table(conn, 'review_report_sample_scopes'):
        return [_issue('sample_scope_unavailable', 'block', report_id=report_id)]
    if _sample_scope_version(conn, report_id, study_id) != edit['expected_version']:
        return [_issue('sample_scope_changed', 'block', report_id=report_id)]
    if edit['independence'] != 'independent':
        return []
    identifier = edit['sample_identifier'].strip().casefold()
    for (other_report, other_study), scope in review_analysis.sample_scope_index(conn)['declarations'].items():
        if (other_report == report_id and other_study != study_id
                and scope.get('independence') == 'independent'
                and str(scope.get('sample_identifier') or '').strip().casefold() == identifier
                and report_id in _study_links(conn, other_study)):
            return [_issue('sample_scope_duplicate_identifier', 'block', report_id=report_id,
                           study_id=other_study)]
    return []


def _sample_scope_version(conn, report_id: str, study_id: str) -> int:
    return int(conn.execute(
        'SELECT COALESCE(MAX(version),0) FROM review_report_sample_scopes '
        'WHERE report_id=? AND study_id=?', (report_id, study_id)).fetchone()[0])


def write_sample_scope(conn, report_id: str, study_id: str, scope: dict, actor_id: str) -> None:
    version = _sample_scope_version(conn, report_id, study_id) + 1
    conn.execute(
        'INSERT INTO review_report_sample_scopes(report_id,study_id,scope_json,'
        'version,created_at,actor_id) VALUES(?,?,?,?,?,?)',
        (report_id, study_id, json.dumps(scope, ensure_ascii=False, sort_keys=True),
         version, _utc_now(), actor_id))


def _merge_link_resolution(conn, target_id: str,
                           source_ids: list[str]) -> tuple[list[dict], list[dict]]:
    """合并计划：源研究的报告关系逐条迁到目标；同报告双挂按 primary 优先归并为一条。

    返回 ``(moved_links, issues)``；``moved_links`` 每项是目标研究最终要写的
    ``{report_id, role, locator, basis}``（去重后）。
    """
    from coscreen import review_report_links as link_mod
    all_source = {}
    for source_id in source_ids:
        for item in link_mod.links(conn, source_id):
            all_source.setdefault(item['report_id'], []).append(item)
    target_links = _study_links(conn, target_id)
    merged: dict[str, dict] = {}
    issues: list[dict] = []
    for report_id, items in sorted(all_source.items()):
        existing = target_links.get(report_id)
        # primary 优先：任一来源是 primary，归并后即 primary。
        chosen = next((i for i in items if i['role'] == 'primary'), items[0])
        role = 'primary' if existing and existing[0] == 'primary' else chosen['role']
        if existing and chosen['role'] == 'primary':
            role = 'primary'
        locator = existing[1] if existing and existing[1] else chosen['locator']
        basis = existing[2] if existing and existing[2] else chosen['basis']
        if existing:
            issues.append(_issue('duplicate_relationship', 'warn',
                                 report_id=report_id, target_study_id=target_id,
                                 merged_role=role))
        merged[report_id] = {'report_id': report_id, 'role': role,
                             'locator': locator, 'basis': basis}
    return list(merged.values()), issues


def _selection_collision(conn, row: dict, target_study_id: str) -> bool:
    """``move`` 一行效应到目标研究是否会撞选层唯一约束。

    选层 = ``(study_id, comparison, outcome, timepoint)`` 上
    ``uq_review_effects_selected WHERE selected=1``。目标研究在同一选层已有另一
    条 selected=1（且不是本行自身）即冲突——这类行必须由用户显式改 ``archive``
    或 ``review_required``，不得静默丢弃（契约 §2）。非效应行不参与该约束。
    """
    if row.get('object_kind') != 'effect':
        return False
    src = conn.execute(
        'SELECT comparison,outcome,timepoint,selected FROM review_effects '
        'WHERE result_id=?', (int(row['object_id']),)).fetchone()
    if src is None or not src[3]:
        return False
    hit = conn.execute(
        'SELECT 1 FROM review_effects WHERE study_id=? AND comparison=? AND outcome=? '
        'AND timepoint=? AND selected=1 AND result_id<>?',
        (target_study_id, src[0], src[1], src[2], int(row['object_id']))).fetchone()
    return hit is not None


def _resolution_rows(conn, source_ids: list[str], resolutions: list[dict], *,
                     destination_study_id: str | None = None) -> list[dict]:
    """校验 resolutions 逐行覆盖源研究的分析数据；返回需排程的行。

    * ``move``：改 ``study_id`` 到 ``target_study_id``；
    * ``archive``：不动行（历史事实保留），仅标运行 requires_review；
    * ``review_required``：不动行（用户明确待核）。
    未给处置且源研究有分析数据的行 → 由调用方转 ``block``（不得静默丢）。
    ``move`` 撞目标选层唯一约束 → 该行 action 改记 ``selection_collision``，
    由预览转 ``block``（必须由用户显式选 ``archive``/``review_required``）。
    """
    plan: list[dict] = []
    lookup = {(r['object_kind'], r['object_id']): r for r in resolutions}
    for source_id in source_ids:
        for row in _study_analysis_rows(conn, source_id):
            choice = lookup.get((row['object_kind'], row['object_id']))
            if choice is None:
                plan.append({**row, 'action': None})
                continue
            action = choice['action']
            target = choice.get('target_study_id')
            if action == 'move':
                target = target or destination_study_id
                if target:
                    if not _study_exists(conn, target):
                        raise CommandError(422, 'invalid_command',
                                           {'field': 'resolutions.target_study_id',
                                            'reason': 'study_not_found', 'study_id': target})
                    if _selection_collision(conn, row, target):
                        action = 'selection_collision'
            plan.append({**row, 'action': action, 'target_study_id': target})
    return plan


def _resolve_alias_target(conn, study_id: str, seen: set[str] | None = None) -> str:
    """经 ``review_study_aliases`` 解析研究合并后的现行 id（D1-47）。

    合并写 ``study_id=<目标>, merged_from=<源>``；某个 id 若作为 ``merged_from``
    出现，则其现行 id 是同一 operation 里的 ``study_id``。链式解析，带环保护。
    """
    seen = seen or set()
    if study_id in seen or not workflow.has_table(conn, 'review_study_aliases'):
        return study_id
    seen.add(study_id)
    row = conn.execute(
        'SELECT study_id FROM review_study_aliases WHERE merged_from=? '
        'ORDER BY created_at DESC LIMIT 1', (study_id,)).fetchone()
    if row is None or row[0] == study_id:
        return study_id
    return _resolve_alias_target(conn, row[0], seen)


def _preview_merge_studies(conn, command, options) -> dict:
    target_id = command['scope']['study_id']
    sources = options['source_study_ids']
    resolutions = options.get('resolutions') or []
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    if not _study_exists(conn, target_id):
        raise CommandError(404, 'not_found', {'study_id': target_id})
    if target_id in sources:
        raise CommandError(422, 'invalid_command',
                           {'field': 'source_study_ids', 'reason': 'contains_target'})
    for source_id in sources:
        if not _study_exists(conn, source_id):
            raise CommandError(404, 'not_found', {'study_id': source_id})
    moved, merge_issues = _merge_link_resolution(conn, target_id, sources)
    issues.extend(merge_issues)
    plan = _resolution_rows(conn, sources, resolutions, destination_study_id=target_id)
    unresolved = [row for row in plan if row['action'] is None]
    for row in plan:
        action = row['action'] or 'requires_review'
        if action == 'selection_collision':
            issues.append(_issue('selection_collision', 'block',
                                 study_id=row['study_id'],
                                 object_kind=row['object_kind'],
                                 object_id=row['object_id'],
                                 target_study_id=row.get('target_study_id')))
            effect = 'blocked'
        else:
            effect = {'move': 'move', 'archive': 'archive',
                      'review_required': 'requires_review'}.get(action, 'requires_review')
        if action is None:
            issues.append(_issue('analysis_dependency', 'block',
                                 study_id=row['study_id'],
                                 object_kind=row['object_kind'],
                                 object_id=row['object_id']))
        effects.append({'object_kind': row['object_kind'],
                        'object_id': row['object_id'], 'effect': effect,
                        'label': row['study_id']})
        details.append({'object_kind': row['object_kind'],
                        'object_id': row['object_id'], 'effect': effect,
                        'label': row['study_id']})
    for link in moved:
        effects.append({'object_kind': 'study_link', 'object_id': link['report_id'],
                        'effect': 'move', 'label': target_id})
    source_reports = {link['report_id'] for link in moved}
    affected = _runs_for_studies(conn, set(sources) | {target_id}, source_reports)
    for run_id in sorted(affected):
        details.append({'object_kind': 'analysis_run', 'object_id': run_id,
                        'effect': 'requires_review', 'label': ''})
    counts = {'studies_moved': len(sources), 'links_moved': len(moved),
              'analysis_runs': len(affected), 'conflicts': len(merge_issues),
              'unresolved_analysis': len(unresolved)}
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'can_commit': not any(i['severity'] == 'block' for i in issues),
            'affected_runs': sorted(affected), 'moved_links': moved,
            'analysis_plan': plan, 'target_study_id': target_id,
            'affected_study_ids': [target_id, *sources],
            'affected_report_ids': sorted(source_reports)}


def _preview_split_study(conn, command, options) -> dict:
    study_id = command['scope']['study_id']
    label = options['new_study_label'].strip()
    report_links = options['report_links']
    resolutions = options.get('resolutions') or []
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    if not _study_exists(conn, study_id):
        raise CommandError(404, 'not_found', {'study_id': study_id})
    existing = _study_links(conn, study_id)
    issues.extend(_validate_study_reports_live(
        conn, [item['report_id'] for item in report_links]))
    moved_ids, copied_ids = [], []
    for item in report_links:
        report_id = item['report_id']
        if report_id not in existing:
            issues.append(_issue('report_not_linked', 'block', report_id=report_id,
                                 study_id=study_id))
            continue
        if item['action'] == 'move':
            moved_ids.append(report_id)
            effects.append({'object_kind': 'study_link', 'object_id': report_id,
                            'effect': 'move', 'label': label})
        else:  # also_link
            copied_ids.append(report_id)
            effects.append({'object_kind': 'study_link', 'object_id': report_id,
                            'effect': 'keep', 'label': label})
    # 拆分的新研究至少要有一份报告关系（move 或 also_link 均算）。
    if not moved_ids and not copied_ids:
        issues.append(_issue('split_needs_report_links', 'block', study_id=study_id))
    plan = _resolution_rows(conn, [study_id], resolutions)
    for row in plan:
        if row['source_key'] not in set(moved_ids):
            # 拆分只对「move 到新研究」的报告的分析数据逐行处置；留在原研究
            # 的行不动（also_link 不搬分析数据——不得在报告之间复制，E.6）。
            continue
        action = row['action'] or 'requires_review'
        if action == 'selection_collision':
            issues.append(_issue('selection_collision', 'block',
                                 study_id=study_id, object_kind=row['object_kind'],
                                 object_id=row['object_id'],
                                 target_study_id=row.get('target_study_id')))
            effect = 'blocked'
        else:
            effect = {'move': 'move', 'archive': 'archive',
                      'review_required': 'requires_review'}.get(action, 'requires_review')
        if row['action'] is None:
            issues.append(_issue('analysis_dependency', 'block',
                                 study_id=study_id, object_kind=row['object_kind'],
                                 object_id=row['object_id']))
        effects.append({'object_kind': row['object_kind'],
                        'object_id': row['object_id'], 'effect': effect,
                        'label': label})
        details.append({'object_kind': row['object_kind'],
                        'object_id': row['object_id'], 'effect': effect,
                        'label': label})
    affected = _runs_for_studies(conn, {study_id},
                                 set(moved_ids) | set(copied_ids))
    for run_id in sorted(affected):
        details.append({'object_kind': 'analysis_run', 'object_id': run_id,
                        'effect': 'requires_review', 'label': ''})
    counts = {'studies': 1, 'links_moved': len(moved_ids),
              'links_copied': len(copied_ids), 'analysis_runs': len(affected)}
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'can_commit': not any(i['severity'] == 'block' for i in issues),
            'affected_runs': sorted(affected), 'new_study_label': label,
            'source_study_id': study_id,
            'affected_study_ids': [study_id],
            'affected_report_ids': sorted(set(moved_ids) | set(copied_ids)),
            'analysis_plan': [row for row in plan
                              if row['source_key'] in set(moved_ids)],
            'moved_report_ids': moved_ids, 'copied_report_ids': copied_ids}


# ---------------------------------------------------------------------------
# 报告状态命令（B3b-2）：set_retrieval / set_report_disposition
#
# 两者都是**任务级事实**（写属主库），不是筛选员的个人决定：单人=属主；团队=裁决
# 权限且独立阶段全暂停（与研究图命令同一道门，API 层 `_require_task_fact_write`）。
# 已归档报告不能作为对象（D1-72；同 `edit_study_links add` 给 `report_archived`）。
# 提交命中分析运行时按 B3b-1 机制标 `requires_review`，回执给 `review_marking`。
# ---------------------------------------------------------------------------

#: 有效全文范围（`set_report_disposition` 的判定）——见 `_full_text_scope`。
#: 只读既有终局事实：属主/成员库的 `stage2_decisions` 与共享仲裁快照。


def _report_status_row(conn, report_id: str) -> dict | None:
    row = conn.execute(
        'SELECT zotero_key,is_duplicate_of FROM articles WHERE zotero_key=?',
        (report_id,)).fetchone()
    return {'key': row[0], 'is_duplicate_of': row[1]} if row else None


def _current_retrieval(conn, report_id: str) -> dict | None:
    if not workflow.has_table(conn, 'review_report_retrieval'):
        return None
    row = conn.execute('SELECT * FROM review_report_retrieval WHERE report_id=?',
                       (report_id,)).fetchone()
    return dict(row) if row else None


def _current_disposition(conn, report_id: str) -> dict | None:
    if not workflow.has_table(conn, 'review_report_disposition'):
        return None
    row = conn.execute('SELECT * FROM review_report_disposition WHERE report_id=?',
                       (report_id,)).fetchone()
    return dict(row) if row else None


def report_status_details(conn, report_id: str) -> dict:
    """Editable fields for the two explicit report status records."""
    retrieval = _current_retrieval(conn, report_id) or {}
    disposition = _current_disposition(conn, report_id) or {}
    return {
        'retrieval': {key: retrieval.get(key) for key in ('attempt_date', 'evidence')},
        'disposition': {key: disposition.get(key) for key in
                        ('study_id', 'primary_report_id', 'reason_code', 'note')},
    }


def full_text_disposition(conn, report_id: str) -> str | None:
    """报告的全文阶段处置（契约 §2 读法）。

    有显式处置行用显式行；没有时才用既有全文决定的映射作后备（纳入 →
    ``included_report``、按协议排除 → ``excluded_protocol``）；未决/未取得 →
    ``None``（未决，不伪零——S01 判据就靠这个 ``null``）。
    """
    explicit = _current_disposition(conn, report_id)
    if explicit is not None:
        return explicit['status']
    if not workflow.has_table(conn, 'stage2_decisions'):
        return None
    row = conn.execute(
        'SELECT decision FROM stage2_decisions WHERE zotero_key=?',
        (report_id,)).fetchone()
    if row is None:
        return None
    return {'include': 'included_report',
            'exclude': 'excluded_protocol'}.get(row[0])


def _retrieval_state(conn, report_id: str) -> str | None:
    row = _current_retrieval(conn, report_id)
    return row['status'] if row else None


def _full_text_scope(conn, task_dir, report_id: str) -> dict:
    """该报告是否「确在有效全文评估范围内」（契约 §2 ``set_report_disposition``）。

    作成了**可判定**的三态，判定不清时给 ``certain: false`` 并说明来源：

    * ``in_scope``：属主库/任一成员库里该报告有全文阶段决定（``stage2_decisions``
      行，任何取值——有决定就说明它进过全文评估），或共享仲裁快照里有它的
      stage2 条目。
    * ``not_in_scope``：所有可读库都没有它的全文阶段痕迹，且有初筛决定且为
      ``exclude``（它在初筛就被排除，不该做全文处置）。
    * ``unknown``：库读不到 / 缺表 / 无从判定（不给结论，预览列 issue）。

    这个判定只读既有团队终局状态，不猜、不写。
    """
    found_stage2 = False
    screened_conflicts = False
    unreadable: list[dict] = []
    paths = sorted({str(p) for p in _sqlite_files(Path(task_dir))})
    for path in paths:
        try:
            with closing(workflow.connect(path, read_only=True)) as c:
                if workflow.has_table(c, 'stage2_decisions'):
                    if c.execute('SELECT 1 FROM stage2_decisions WHERE zotero_key=?',
                                 (report_id,)).fetchone():
                        found_stage2 = True
                if workflow.has_table(c, 'decisions'):
                    row = c.execute(
                        'SELECT decision FROM decisions WHERE zotero_key=?',
                        (report_id,)).fetchone()
                    if row is not None and row[0] == 'exclude':
                        screened_conflicts = True
        except (sqlite3.Error, OSError) as exc:
            unreadable.append({'path': path, 'code': 'library_unreadable'})
    if found_stage2:
        return {'state': 'in_scope', 'certain': True, 'unreadable': unreadable}
    if unreadable:
        return {'state': 'unknown', 'certain': False, 'unreadable': unreadable}
    if screened_conflicts:
        return {'state': 'not_in_scope', 'certain': True, 'unreadable': []}
    # 既无全文痕迹也无初筛排除：可能是从未记录过检索的报告 → 判定不清。
    return {'state': 'unknown', 'certain': False, 'unreadable': []}


def _disposition_reason_known(conn, reason_code: str) -> bool | None:
    """``reason_code`` 是否在现行全文理由库里；库缺表/读不到 → ``None``（未知）。

    ``workflow_reasons`` 的 ``stage='fulltext'`` 是筛选协议理由的现行集合
    （``GET T/reason-library?stage=fulltext`` 同源）。属主库没有该表时按
    「理由库尚未建立」处理——未知不阻断（预览给 warn），也不伪造「已知」。
    """
    if not reason_code:
        return None
    if not workflow.has_table(conn, 'workflow_reasons'):
        return None
    row = conn.execute(
        "SELECT 1 FROM workflow_reasons WHERE stage='fulltext' AND (id=? OR text=?)",
        (reason_code, reason_code)).fetchone()
    return bool(row)


def _preview_set_retrieval(conn, command, options, task_dir, history_path) -> dict:
    report_id = command['scope']['report_id']
    status = options.get('status')
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    issues.extend(_validate_study_reports_live(conn, [report_id]))
    current = _current_retrieval(conn, report_id)
    current_status = current['status'] if current else None
    disposition = full_text_disposition(conn, report_id)
    # D1-13 / 契约 §2：报告正处于 `included_report` 时不得经检索命令直接改走，
    # 必须先改处置（否则「已纳入」与「未取得全文」并存）。
    if disposition == 'included_report' and status != 'retrieved':
        issues.append(_issue('disposition_requires_change', 'block',
                             report_id=report_id, disposition=disposition))
    # 把报告从 `retrieved` 改走且已有分析运行依赖它 → 预览列出这些运行，
    # 标 `requires_review`（警告，可提交——不是 block）。
    affected: dict[str, list[dict]] = {}
    if current_status == 'retrieved' and status != 'retrieved':
        affected = _runs_for_studies(conn, set(), {report_id})
        for run_id in sorted(affected):
            details.append({'object_kind': 'analysis_run', 'object_id': run_id,
                            'effect': 'requires_review', 'label': ''})
        if affected:
            issues.append(_issue('analysis_dependency', 'warn',
                                 report_id=report_id,
                                 analysis_runs=len(affected)))
    if current_status == status:
        effects.append({'object_kind': 'report', 'object_id': report_id,
                        'effect': 'keep', 'label': 'unchanged'})
    else:
        effects.append({'object_kind': 'report', 'object_id': report_id,
                        'effect': 'move', 'label': status or ''})
    # 受影响研究的 id 集合供跨库标记（检索状态改走可能牵动该报告的运行）。
    study_ids = sorted({row['study_id'] for rows in affected.values()
                        for row in rows if row.get('study_id')})
    counts = {'reports': 1, 'analysis_runs': len(affected)}
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'metric_changes': _retrieval_metric_changes(conn, status,
                                                        current_status),
            'can_commit': not any(i['severity'] == 'block' for i in issues),
            'affected_runs': sorted(affected),
            'affected_study_ids': study_ids,
            'affected_report_ids': [report_id],
            'report_id': report_id,
            'previous_status': current_status}


def _retrieval_metric_changes(conn, status, previous) -> list[dict]:
    """``reports_not_retrieved`` 格的可算变化（能算才给数值，否则 ``None``）。

    基线取当前拟获取集合的派生（``not_retrieved_derivation``）；提交后的值需要
    与「本次把该报告设为某状态」联动换算，超出本阶段口径 → ``after`` 留
    ``None`` 并说明（B4 统一处理各格）。
    """
    scope = _sought_report_keys(conn)
    basis = not_retrieved_derivation(conn, scope)
    return [{'cell_id': 'reports_not_retrieved.db_registry',
             'before': basis['value'], 'after': None,
             'certain': basis['certain'],
             'note': 'recalculated after commit'}]


def _sought_report_keys(conn) -> set[str]:
    """全文拟获取集合：初筛 ``include``/``maybe`` 的报告键，排除已归档（D1-72）。

    与 ``prisma_task_metrics.summary`` 的 ``sought`` 同口径（迁移 15 的检索状态
    是「有没有拿到全文」的事实，与全文阶段处置是两件事——拟获取由初筛决定）。
    """
    if not workflow.has_table(conn, 'decisions'):
        return set()
    try:
        archived = archived_report_keys(conn)
    except sqlite3.DatabaseError:
        archived = set()
    return {row[0] for row in conn.execute(
        "SELECT zotero_key FROM decisions WHERE decision IN ('include','maybe')")
        if row[0] not in archived}


def _preview_set_disposition(conn, command, options, task_dir,
                             history_path) -> dict:
    report_id = command['scope']['report_id']
    status = options.get('status')
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    issues.extend(_validate_study_reports_live(conn, [report_id]))
    current = _current_disposition(conn, report_id)
    previous = current['status'] if current else full_text_disposition(conn, report_id)
    # 「只能在有效全文范围内确认」：判定不清就列进 issues，不猜（不 block）。
    scope = _full_text_scope(conn, task_dir, report_id)
    if scope['state'] == 'unknown':
        # D1-78：不得泄露绝对路径——只给库文件名与原因码。
        issues.append(_issue('full_text_scope_unknown', 'warn',
                             report_id=report_id,
                             unreadable=[{'library': Path(str(item['path'])).name,
                                          'code': item['code']}
                                         for item in scope['unreadable']]))
    elif scope['state'] == 'not_in_scope':
        issues.append(_issue('report_outside_full_text_scope', 'block',
                             report_id=report_id))
    if scope['unreadable'] and scope['state'] != 'unknown':
        for item in scope['unreadable']:
            issues.append(_issue('library_unavailable', 'warn',
                                 library=Path(str(item['path'])).name,
                                 reason_code=item['code']))
    # `excluded_protocol` 的主理由必须取自现行筛选协议理由库。
    if status == 'excluded_protocol':
        known = _disposition_reason_known(conn, options.get('reason_code'))
        if known is False:
            issues.append(_issue('protocol_reason_unknown', 'block',
                                 reason_code=options.get('reason_code')))
        elif known is None:
            issues.append(_issue('protocol_reason_unverified', 'warn',
                                 reason_code=options.get('reason_code')))
    # `companion_not_used`：主报告必须在、且不是自己；研究须存在。
    if status == 'companion_not_used':
        primary = (options.get('primary_report_id') or '').strip()
        study_id = (options.get('study_id') or '').strip()
        if primary == report_id:
            issues.append(_issue('invalid_command', 'block',
                                 field='primary_report_id',
                                 reason='primary_is_self'))
        elif primary:
            issues.extend(_validate_study_reports_live(conn, [primary]))
        if study_id and not _study_exists(conn, study_id):
            issues.append(_issue('study_not_found', 'block', study_id=study_id))
    affected = _runs_for_studies(conn, {options.get('study_id')} - {None, ''},
                                 {report_id})
    for run_id in sorted(affected):
        details.append({'object_kind': 'analysis_run', 'object_id': run_id,
                        'effect': 'requires_review', 'label': ''})
    # D1-43：处置不自动挂研究——`included_report` 未给研究关联时如实提示。
    if status == 'included_report':
        stmt = conn.execute('SELECT COUNT(*) FROM review_reports WHERE zotero_key=?',
                            (report_id,)).fetchone()[0] if workflow.has_table(
                                conn, 'review_reports') else 0
        if not stmt:
            issues.append(_issue('included_study_pending_confirmation', 'warn',
                                 report_id=report_id))
    if previous == status:
        effects.append({'object_kind': 'report', 'object_id': report_id,
                        'effect': 'keep', 'label': 'unchanged'})
    else:
        effects.append({'object_kind': 'report', 'object_id': report_id,
                        'effect': 'move', 'label': status or ''})
    study_ids = sorted({row['study_id'] for rows in affected.values()
                        for row in rows if row.get('study_id')})
    counts = {'reports': 1,
              'studies': 1 if (options.get('study_id') or '').strip() else 0,
              'analysis_runs': len(affected)}
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues,
            'metric_changes': _disposition_metric_changes(conn, status,
                                                          previous),
            'can_commit': not any(i['severity'] == 'block' for i in issues),
            'affected_runs': sorted(affected),
            'affected_study_ids': study_ids,
            'affected_report_ids': [report_id],
            'report_id': report_id,
            'previous_status': previous}


def _disposition_metric_changes(conn, status, previous) -> list[dict]:
    """纳入报告数的可算变化：只有「已确认的纳入/未纳入」才给结论。

    D1-43：纳入研究数经关联派生——报告纳入但无研究关联时为待确认（``None``）。
    这里只报 ``included_reports.all`` 的一侧，且不改 B4 的格口径。
    """
    return [{'cell_id': 'included_reports.all', 'before': None, 'after': None,
             'certain': False,
             'note': 'derived from dispositions and study links after commit'}]


def not_retrieved_derivation(conn, sought_keys) -> dict:
    """``reports_not_retrieved_db`` 的派生（D1-13 / 任务书 §3.6）。

    ``sought_keys`` = 全文拟获取集合（初筛 ``include``/``maybe`` 的报告键，已由
    调用方的活动视图口径排除归档报告——D1-72）。返回::

        {'value': 计数或 None, 'certain': bool, 'covered': 有检索记录数,
         'scope': 拟获取数}

    口径：
    * 拟获取集合为空，或所有拟获取报告**一条检索记录都没有** → ``value=None``
      （从未记录，不是 0），``certain=False``;
    * 部分拟获取报告有检索记录 → ``value=未获取计数``，``certain=False``（不完整）;
    * 全部拟获取报告都有检索记录 → ``value=未获取计数``，``certain=True``。
    """
    scope = {str(k) for k in (sought_keys or ())}
    if not scope:
        return {'value': None, 'certain': False, 'covered': 0, 'scope': 0}
    if not workflow.has_table(conn, 'review_report_retrieval'):
        return {'value': None, 'certain': False, 'covered': 0, 'scope': len(scope)}
    rows = conn.execute(
        'SELECT report_id,status FROM review_report_retrieval').fetchall()
    recorded = {row[0]: row[1] for row in rows if row[0] in scope}
    if not recorded:
        return {'value': None, 'certain': False, 'covered': 0, 'scope': len(scope)}
    value = sum(1 for status in recorded.values() if status == 'not_retrieved')
    return {'value': int(value), 'certain': len(recorded) == len(scope),
            'covered': len(recorded), 'scope': len(scope)}


def _execute_set_retrieval(conn, plan_data, options, actor_id: str,
                           operation_id: str, *, task_dir=None,
                           owner_db=None) -> dict:
    report_id = plan_data['report_id']
    status = options['status']
    stamp = now()
    conn.execute(
        '''INSERT INTO review_report_retrieval(
             report_id,status,attempt_date,evidence,updated_at,operation_id,actor_id)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(report_id) DO UPDATE SET
             status=excluded.status, attempt_date=excluded.attempt_date,
             evidence=excluded.evidence, updated_at=excluded.updated_at,
             operation_id=excluded.operation_id, actor_id=excluded.actor_id''',
        (report_id, status,
         (options.get('attempt_date') or None),
         (options.get('evidence') or ''), stamp, operation_id, actor_id))
    marking = _mark_across(conn, plan_data, task_dir, owner_db, operation_id,
                           'retrieval_changed')
    hit = _marking_hit(marking)
    return {'counts': {'reports': 1,
                       'analysis_runs': max(hit, len(plan_data.get('affected_runs') or []))},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': (bool(marking['unavailable']) or hit > 0),
            'review_marking': _receipt_marking(marking),
            'issues': _marking_issues(marking),
            'report_ids': [report_id]}


def _execute_set_disposition(conn, plan_data, options, actor_id: str,
                             operation_id: str, *, task_dir=None,
                             owner_db=None) -> dict:
    report_id = plan_data['report_id']
    status = options['status']
    stamp = now()
    conn.execute(
        '''INSERT INTO review_report_disposition(
             report_id,status,study_id,primary_report_id,reason_code,note,
             updated_at,operation_id,actor_id)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(report_id) DO UPDATE SET
             status=excluded.status, study_id=excluded.study_id,
             primary_report_id=excluded.primary_report_id,
             reason_code=excluded.reason_code, note=excluded.note,
             updated_at=excluded.updated_at, operation_id=excluded.operation_id,
             actor_id=excluded.actor_id''',
        (report_id, status,
         (options.get('study_id') or None),
         (options.get('primary_report_id') or None),
         (options.get('reason_code') or ''), (options.get('note') or ''),
         stamp, operation_id, actor_id))
    marking = _mark_across(conn, plan_data, task_dir, owner_db, operation_id,
                           'disposition_changed')
    hit = _marking_hit(marking)
    return {'counts': {'reports': 1, 'studies': 1 if options.get('study_id') else 0,
                       'analysis_runs': max(hit, len(plan_data.get('affected_runs') or []))},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': (bool(marking['unavailable']) or hit > 0),
            'review_marking': _receipt_marking(marking),
            'issues': _marking_issues(marking),
            'report_ids': [report_id]}


# ---------------------------------------------------------------------------
# 人工补录行的来源（set_report_source）
#
# 人工补录不来自任何导入文件，来源默认「未记录」（保留的占位来源）。补录时
# 可明确选择任务里的具体来源；早于该入口的补录行经 ``set_report_source`` 走
# 预览 → 提交补记，原值写进身份事件（可审计）。这里不替用户猜来源：真正
# 未知的行保持未记录，由 PRISMA 如实给出原因。
# ---------------------------------------------------------------------------

def _require_task_source(conn, source_id: str) -> str:
    """来源校验与 ``/import`` 同一集合：必须是本任务来源表里的具体来源。

    保留的占位来源（``UNASSIGNED``）就是「未记录」本身，不能作为补记目标。
    返回来源名称（预览用）。找不到 → 400 ``unknown_source``；占位 → 422。
    """
    rows = {row[0]: row[1] for row in conn.execute('SELECT id,name FROM workflow_sources')}
    if source_id not in rows:
        raise CommandError(400, 'unknown_source', {'field': 'source_id'})
    if source_id == workflow.UNASSIGNED:
        raise CommandError(422, 'invalid_command',
                           {'field': 'source_id', 'reason': 'reserved_source'})
    return rows[source_id]


def _recovery_source_rows(conn, report_id: str) -> list[dict]:
    """报告下来自人工补录、仍挂在该报告上的来源行（occurrence 级）。"""
    return [dict(row) for row in conn.execute(
        '''SELECT o.occurrence_id,o.batch_id,o.record_id,o.file_index,
                  r.source_id AS record_source,r.digest,r.row_index,
                  f.source_id AS file_source
           FROM workflow_import_occurrences o
           JOIN workflow_source_records r ON r.id=o.record_id
           LEFT JOIN workflow_import_files f ON f.batch_id=o.batch_id AND f.file_index=o.file_index
           WHERE r.canonical_key=? AND r.state='active' AND EXISTS(
               SELECT 1 FROM workflow_import_identity_events e
               WHERE e.action='recovery_occurrence' AND e.record_id=r.id)
           ORDER BY o.occurrence_id''', (report_id,))]


def unrecorded_recovery_reports(conn, limit: int = 200) -> dict:
    """来源未记录的人工补录行所在的报告（产品内补记入口的清单）。"""
    rows = conn.execute(
        '''SELECT r.canonical_key AS report_id,a.title,COUNT(*) AS source_rows
           FROM workflow_source_records r JOIN articles a ON a.zotero_key=r.canonical_key
           WHERE r.state='active' AND r.canonical_key IS NOT NULL AND r.canonical_key<>''
             AND (r.source_id IS NULL OR r.source_id='' OR r.source_id=?)
             AND EXISTS(SELECT 1 FROM workflow_import_identity_events e
                        WHERE e.action='recovery_occurrence' AND e.record_id=r.id)
           GROUP BY r.canonical_key ORDER BY r.canonical_key LIMIT ?''',
        (workflow.UNASSIGNED, limit + 1)).fetchall()
    return {'items': [{'report_id': row[0], 'title': row[1], 'source_rows': row[2]}
                      for row in rows[:limit]],
            'truncated': len(rows) > limit}


def _preview_set_report_source(conn, command, options) -> dict:
    """为报告下来源未记录的人工补录行补记来源（预览；提交写审计事件）。"""
    report_id = command['scope']['report_id']
    if conn.execute('SELECT 1 FROM articles WHERE zotero_key=? AND is_duplicate_of IS NULL',
                    (report_id,)).fetchone() is None:
        raise CommandError(404, 'not_found', {'report_id': report_id})
    source_name = _require_task_source(conn, options['source_id'])
    rows = _recovery_source_rows(conn, report_id)
    issues: list[dict] = []
    effects: list[dict] = []
    if not rows:
        issues.append(_issue('source_not_correctable', 'block', report_id=report_id,
                             reason='no_recovery_rows'))
    unrecorded = [row for row in rows
                  if (row['record_source'] or workflow.UNASSIGNED) == workflow.UNASSIGNED]
    if rows and not unrecorded:
        issues.append(_issue('source_not_correctable', 'block', report_id=report_id,
                             reason='source_already_recorded'))
    for row in unrecorded:
        # 来源行有 (来源, 摘要, 行号) 唯一约束：同来源下已有同摘要的行时如实阻断。
        clash = conn.execute(
            'SELECT id FROM workflow_source_records WHERE source_id=? AND digest=? '
            'AND row_index=? AND id<>?',
            (options['source_id'], row['digest'], row['row_index'], row['record_id'])).fetchone()
        if clash:
            issues.append(_issue('source_record_conflict', 'block',
                                 occurrence_id=row['occurrence_id']))
            effects.append({'object_kind': 'occurrence', 'object_id': row['occurrence_id'],
                            'effect': 'blocked', 'label': 'source_record_conflict'})
            continue
        effects.append({'object_kind': 'occurrence', 'object_id': row['occurrence_id'],
                        'effect': 'set_source', 'label': source_name})
    return {'counts': {'reports': 1, 'occurrences': len(unrecorded)},
            'effects': effects, 'details': [],
            'issues': issues, 'metric_changes': None,
            'can_commit': not any(issue['severity'] == 'block' for issue in issues),
            'scope_batches': sorted({row['batch_id'] for row in unrecorded}),
            'source_rows': unrecorded,
            'affected_report_ids': [], 'affected_study_ids': []}


def _execute_set_report_source(conn, plan_data, command, actor_id: str, owner_db) -> dict:
    """给来源未记录的人工补录行补记来源；原值「未记录」与理由写进身份事件。"""
    report_id = plan_data['report_id']
    source_id = command['options']['source_id']
    rows = plan_data.get('source_rows') or []
    if not rows:
        raise CommandError(409, 'dependencies_changed', {'reason': 'no_recovery_rows'})
    reason = command.get('reason') or {}
    for row in rows:
        conn.execute('UPDATE workflow_source_records SET source_id=? WHERE id=?',
                     (source_id, row['record_id']))
        conn.execute('UPDATE workflow_import_occurrences SET source_id=? WHERE occurrence_id=?',
                     (source_id, row['occurrence_id']))
        if row['file_source'] is not None:
            conn.execute('UPDATE workflow_import_files SET source_id=? '
                         'WHERE batch_id=? AND file_index=?',
                         (source_id, row['batch_id'], row['file_index']))
        identity.write_event(
            conn, action='correction_set_source', occurrence_id=row['occurrence_id'],
            batch_id=row['batch_id'], record_id=row['record_id'],
            identity_token='source:' + source_id,
            reason_codes=['source_unrecorded', reason.get('code') or 'unspecified'],
            conflict_fields=['source_id'], actor_id=actor_id,
            basis=reason.get('note') or '')
    try:
        workflow.associate_sources(Path(owner_db), [report_id], [source_id], conn=conn)
    except ValueError as exc:
        raise CommandError(409, 'dependencies_changed', {'report_id': report_id}) from exc
    return {'counts': {'reports': 1, 'occurrences': len(rows)},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': False, 'report_ids': [report_id]}


def plan(conn, command: dict, *, task_dir, history_path,
         cell_values=None) -> dict:
    """计算预览（无业务状态写入）；返回契约 §2 的预览载荷片段。

    ``cell_values``（整改 R1 建议 2）由 HTTP 层注入读端点同口径的格求值器
    ``(simulate) -> {cell_id: 值}``；团队任务按 team 投影算，personal 直调方
    不传时退回模块内最小 ctx。
    """
    kind = command['kind']
    options = command['options']
    if kind == 'restore':
        result = _preview_restore(conn, command, options, task_dir, history_path,
                                  cell_values=cell_values)
    elif kind == 'split_report':
        result = _preview_split(conn, command, options, task_dir, history_path)
    elif kind == 'purge_original':
        result = _preview_purge_original(conn, command, options, task_dir, history_path)
    elif kind == 'purge_withdrawn':
        result = _preview_purge_withdrawn(conn, command, options, task_dir, history_path)
    elif kind == 'edit_study_links':
        result = _preview_edit_study_links(conn, command, options)
        result['issues'] = [*(result.get('issues') or []),
                            *_library_unavailable_issues(task_dir, _main_db_path(conn))]
    elif kind == 'merge_studies':
        result = _preview_merge_studies(conn, command, options)
        result['issues'] = [*(result.get('issues') or []),
                            *_library_unavailable_issues(task_dir, _main_db_path(conn))]
    elif kind == 'split_study':
        result = _preview_split_study(conn, command, options)
    elif kind == 'set_retrieval':
        result = _preview_set_retrieval(conn, command, options, task_dir,
                                        history_path)
    elif kind == 'set_report_disposition':
        result = _preview_set_disposition(conn, command, options, task_dir,
                                          history_path)
    elif kind == 'set_report_source':
        result = _preview_set_report_source(conn, command, options)
    else:
        scope = resolve_scope(conn, command)
        result = (_preview_replace if kind == 'replace' else _preview_withdraw)(
            conn, command, scope, options, task_dir, history_path,
            cell_values=cell_values)
        result['scope_occurrences'] = scope['occurrences']
        result['scope_batches'] = scope['batch_ids']
        result['scope_reports'] = sorted(scope['reports'])
    if kind in STUDY_KINDS and cell_values is not None:
        result['metric_changes'] = _metric_changes_or_mark(
            conn, issues=result['issues'], cell_values=cell_values,
            projection=_study_link_changes(kind, options, result))
    elif kind == 'split_report' and cell_values is not None and result['can_commit']:
        result['metric_changes'] = _metric_changes_or_mark(
            conn, issues=result['issues'], cell_values=cell_values,
            projection={'split_report': {
                'report_id': command['scope']['report_id'],
                'candidates': result['candidates'], 'options': options,
            }})
    # B3b-1 复审整改：凡会跨库标 requires_review 的命令，预览里把「库无法检查」
    # 如实列成 warn（不是 block——看得见的未知不阻断合法提交）。
    _append_library_unavailable(result, kind, conn, task_dir)
    _align_run_counts(result, kind)
    result.setdefault('details', [])
    return result


#: 提交时会把运行标 ``requires_review`` 的命令（预览需先探一次成员库可读性）。
_MARKING_KINDS = ('edit_study_links', 'merge_studies', 'split_study',
                  'withdraw', 'replace', 'restore', 'split_report',
                  'set_retrieval', 'set_report_disposition')


def _append_library_unavailable(result: dict, kind: str, conn,
                                task_dir) -> None:
    """预览追加 ``library_unavailable`` warn（B3b-1 复审整改第 3 条）。

    用与提交同一套 ``affected_study_ids``/``affected_report_ids`` 扫一遍任务
    目录里的每个库；读不到的库逐条给 ``warn``（带路径与原因码）。缺表/无命中的
    库不进列（那是「无事可标」，不是未知）。
    """
    if kind not in _MARKING_KINDS:
        return
    study_ids = set(result.get('affected_study_ids') or [])
    report_ids = set(result.get('affected_report_ids') or [])
    if not study_ids and not report_ids:
        return
    owner_db = _main_db_path(conn)
    if not owner_db:
        return
    scan = affected_runs_across_libraries(task_dir, owner_db, study_ids, report_ids)
    # 与提交同一套扫描命中的运行（库文件名 → run_id，D1-78 不对外给路径）：
    # ``counts.analysis_runs`` 与逐运行明细行都从这份清单出。
    result['marked_runs'] = {Path(path).name: list(run_ids)
                             for path, run_ids in scan['hits'].items()}
    if not scan['unavailable']:
        return
    issues = result.setdefault('issues', [])
    for item in scan['unavailable']:
        issues.append(_issue('library_unavailable', 'warn',
                             library=item['library'],
                             reason_code=item['code']))
    # warn 不改变 can_commit；但若此前 can_commit 由「issues 里没有 block」推出，
    # 追加 warn 后仍成立——这里不重算，仅确保 issues 顺序与既有约定一致。


def _align_run_counts(result: dict, kind: str) -> None:
    """预览的 ``counts.analysis_runs`` 与回执同义：本次会标 ``requires_review``
    的保存运行数（跨库命中合计），且每个运行在 ``details`` 里各有一行可对账。

    撤回/替换的回执取「报告上的分析数据对象数」与命中合计的较大者，预览同式；
    其余会跨库标记的命令两侧都只取命中合计。恢复命令的回执不报该计数，不动。
    """
    if kind in ('restore',) or 'marked_runs' not in result:
        return
    runs = result['marked_runs']
    hit = sum(len(run_ids) for run_ids in runs.values())
    counts = result.setdefault('counts', {})
    if kind in ('withdraw', 'replace'):
        counts['analysis_runs'] = max(int(counts.get('analysis_runs') or 0), hit)
    else:
        counts['analysis_runs'] = hit
    listed = {item['object_id'] for item in result.get('details') or []
              if item.get('object_kind') == 'analysis_run'}
    details = result.setdefault('details', [])
    for library in sorted(runs):
        for run_id in runs[library]:
            if run_id not in listed:
                listed.add(run_id)
                details.append({'object_kind': 'analysis_run', 'object_id': run_id,
                                'effect': 'requires_review', 'label': ''})


# ---------------------------------------------------------------------------
# 提交
# ---------------------------------------------------------------------------

def _operation_row(conn, operation_id: str):
    if not workflow.has_table(conn, 'review_correction_operations'):
        return None
    return conn.execute(
        'SELECT * FROM review_correction_operations WHERE operation_id=?',
        (operation_id,)).fetchone()


def operation_by_key(conn, actor_id: str, idempotency_key: str):
    if not workflow.has_table(conn, 'review_correction_operations'):
        return None
    return conn.execute(
        'SELECT * FROM review_correction_operations WHERE actor_id=? AND idempotency_key=?',
        (actor_id, idempotency_key)).fetchone()


#: 可被 ``restore`` 回逆的命令（与 ``_preview_restore`` 同一组）。
RESTORABLE_KINDS = ('withdraw', 'replace', 'split_report')


def restore_states(conn, rows) -> dict[str, dict]:
    """从最新操作与当前状态派生各操作此刻的可恢复性与冲突原因。

    ``restore_available`` 列只是写入时的快照：同一行之后可能已被恢复、被更
    晚的撤回/替换取代或被永久清理。判据与 ``_preview_restore`` 一致：

    * 更晚的撤回/替换快照含同一 occurrence → ``superseded``（带取代它的操作号）；
    * 行已不存在 → ``purged``；
    * 行当前不是 ``withdrawn``：有恢复事件 → ``restored``，否则 ``not_withdrawn``。

    任一来源行仍可恢复才 ``available``。返回 ``{operation_id: {restore_available,
    restore_conflicts: [{code, occurrences, operation_id?}]}}``；一次调用对一批
    操作只做三条固定查询（不随行数逐条查库）。
    """
    states: dict[str, dict] = {}
    restorable = [row for row in rows if row['kind'] in RESTORABLE_KINDS]
    later: dict[str, dict[str, set[str]]] = {}
    if restorable:
        seen: list[tuple[str, set[str]]] = []
        for snapshot in conn.execute(
                "SELECT operation_id,restore_json FROM review_correction_operations "
                "WHERE kind IN ('withdraw','replace') ORDER BY rowid"):
            ids = {item['occurrence_id'] for item in
                   json.loads(snapshot[1] or '{}').get('occurrences', [])}
            # ``later[较早操作][更晚操作] = 两者共有的 occurrence``（按 rowid 顺序，
            # 字典里最先出现的就是最早的那次取代）。
            for other, past in seen:
                if ids & past:
                    later.setdefault(other, {})[snapshot[0]] = ids & past
            seen.append((snapshot[0], ids))
        dispositions = {row[0]: row[1] for row in conn.execute(
            'SELECT occurrence_id,disposition FROM workflow_import_occurrences')}
        restored = {row[0] for row in conn.execute(
            "SELECT DISTINCT occurrence_id FROM workflow_import_identity_events "
            "WHERE action='correction_restore'")}
    for row in rows:
        if row['kind'] not in RESTORABLE_KINDS:
            states[row['operation_id']] = {'restore_available': False,
                                           'restore_conflicts': []}
            continue
        occurrences = json.loads(row['restore_json'] or '{}').get('occurrences') or []
        superseding = later.get(row['operation_id']) or {}
        conflicts: dict[str, dict] = {}
        available = False
        for item in occurrences:
            occurrence_id = item['occurrence_id']
            hit = next(((other, ids) for other, ids in superseding.items()
                        if occurrence_id in ids), None)
            if hit:
                code, by = 'superseded', hit[0]
            elif occurrence_id not in dispositions:
                code, by = 'purged', None
            elif dispositions[occurrence_id] != 'withdrawn':
                code = 'restored' if occurrence_id in restored else 'not_withdrawn'
                by = None
            else:
                available = True
                continue
            conflict = conflicts.setdefault(code, {'code': code, 'occurrences': 0,
                                                   'operation_id': by})
            conflict['occurrences'] += 1
        states[row['operation_id']] = {
            'restore_available': available, 'restore_conflicts': list(conflicts.values())}
    return states


def receipt_payload(row, *, cleanup: dict | None = None) -> dict:
    keys = row.keys() if hasattr(row, 'keys') else ()
    data = {
        'operation_id': row['operation_id'],
        'kind': row['kind'],
        'status': row['status'],
        'context_version': row['context_version'],
        'created_at': row['created_at'],
        'counts': json.loads(row['counts_json'] or '{}'),
        'affected_batch_ids': json.loads(row['affected_batch_ids_json'] or '[]'),
        'created_report_ids': json.loads(row['created_report_ids_json'] or '[]'),
        'created_study_ids': json.loads(row['created_study_ids_json'] or '[]'),
        'review_required': bool(row['review_required']),
        'restore_available': bool(row['restore_available']),
        'invalidate': json.loads(row['invalidate_json'] or '[]'),
        'issues': json.loads(row['issues_json'] or '[]'),
    }
    # B3b-1 R1（M-1）：研究图命令的跨库标记按库明细透传到回执。旧库无该列时
    # 如实给空结构（不是「确认无命中」——只有命令写入时才有数据）。
    if 'review_marking_json' in keys:
        data['review_marking'] = json.loads(row['review_marking_json'] or '{}')
    else:
        data['review_marking'] = {}
    if not isinstance(data['review_marking'], dict):
        data['review_marking'] = {}
    data['review_marking'].setdefault('marked', {})
    data['review_marking'].setdefault('unavailable', [])
    cleanup = cleanup if cleanup is not None else json.loads(row['cleanup_json'] or '{}')
    if cleanup.get('targets'):
        data['cleanup_targets'] = cleanup['targets']
    # T1-G / D1-82 §4.5：字段层回执。逐字段计划随 ``restore_json`` 持久化（恢复
    # 提交要用它做逆操作），回执的 ``fields`` 由同一次操作的 ``counts`` 派生——
    # 同键重放读到的是首次结果，不会被重算。
    restore = json.loads(row['restore_json'] or '{}')
    counts = data['counts'] if isinstance(data['counts'], dict) else {}
    if any(name in counts for name in _FIELD_COUNTS):
        data['fields'] = {
            'recomputed': int(counts.get('fields_recomputed') or 0),
            'kept_manual': int(counts.get('fields_kept_manual') or 0),
            'needs_review': int(counts.get('fields_needs_review') or 0),
            'kept_no_source': int(counts.get('fields_kept_no_source') or 0),
        }
    field_changes = restore.get('field_changes') or [] if isinstance(restore, dict) else []
    if field_changes:
        payload = _field_receipt(field_changes)
        data['field_changes'] = payload.get('field_changes', [])
        if payload.get('field_changes_truncated'):
            data['field_changes_truncated'] = True
        # ``review_required`` 在有待核字段时为 true（§4.5）。
        if any(item.get('action') == 'needs_review' for item in field_changes):
            data['review_required'] = True
    return data


def _ensure_operation_columns(conn: sqlite3.Connection) -> None:
    """惰性补齐操作表的追加列（幂等）。

    * ``review_marking_json``（M-1）：跨库 requires_review 标记的按库明细必须
      落库（此前静默丢弃）。复用操作表、新增一列而非塞 ``cleanup_json``（后者
      是文件清理待办语义，混用会污染回执的 ``cleanup_targets``）。
    * ``result_json``（S-2）：确认端点 ``run_review`` 的回执载荷（幂等重放要
      原样返回首次结果）。与 ``restore_json``（撤销快照）语义区分。

    旧库首次写入时补列；表不存在则跳过（迁移 14 未跑，写路径另有门）。
    """
    if not workflow.has_table(conn, 'review_correction_operations'):
        return
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(review_correction_operations)')}
    if 'review_marking_json' not in columns:
        conn.execute("ALTER TABLE review_correction_operations "
                     "ADD COLUMN review_marking_json TEXT NOT NULL DEFAULT '{}'")
    if 'result_json' not in columns:
        conn.execute("ALTER TABLE review_correction_operations "
                     "ADD COLUMN result_json TEXT NOT NULL DEFAULT '{}'")


def _insert_operation(conn, *, operation_id: str, task_id: str, actor_id: str,
                      kind: str, idempotency_key: str, request_sha256: str,
                      context: str, counts: dict, batch_ids, created_reports,
                      created_studies, invalidate, issues, review_required: bool,
                      restore_available: bool, restore: dict,
                      review_marking: dict | None = None) -> str:
    stamp = now()
    _ensure_operation_columns(conn)
    conn.execute(
        '''INSERT INTO review_correction_operations(
            operation_id,task_id,actor_id,kind,status,idempotency_key,request_sha256,
            context_version,counts_json,affected_batch_ids_json,created_report_ids_json,
            created_study_ids_json,invalidate_json,issues_json,review_required,
            restore_available,restore_json,cleanup_json,review_marking_json,
            created_at,updated_at)
           VALUES(?,?,?,?,'completed',?,?,?,?,?,?,?,?,?,?,?,?,'{}',?,?,?)''',
        (operation_id, task_id, actor_id, kind, idempotency_key, request_sha256,
         context, json.dumps(counts, ensure_ascii=False),
         json.dumps(sorted(batch_ids), ensure_ascii=False),
         json.dumps(created_reports, ensure_ascii=False),
         json.dumps(created_studies, ensure_ascii=False),
         json.dumps(list(invalidate), ensure_ascii=False),
         json.dumps(issues, ensure_ascii=False), int(bool(review_required)),
         int(bool(restore_available)),
         json.dumps(restore, ensure_ascii=False),
         json.dumps(review_marking or {'marked': {}, 'unavailable': []},
                    ensure_ascii=False), stamp, stamp))
    return operation_id


def record_run_review_operation(conn, *, task_id: str, actor_id: str,
                                idempotency_key: str, request_sha256: str,
                                context: str, run_id: str, receipt: dict) -> str:
    """确认端点（S-2）审计行：在 ``review_correction_operations`` 记一条
    ``run_review`` 操作，回执载荷存 ``result_json`` 供同键重放原样返回。

    调用方须持有写事务。``kind='run_review'`` 与六类/三类命令区分；``counts``
    只放运行相关计数，``created_study_ids`` 等为空；``review_marking`` 为空结构
    （确认不改图）。幂等冲突（同键并发）由唯一约束抛 IntegrityError，调用方译
    成 409。
    """
    operation_id = 'op-' + uuid.uuid4().hex[:20]
    _insert_operation(
        conn, operation_id=operation_id, task_id=task_id, actor_id=actor_id,
        kind='run_review', idempotency_key=idempotency_key,
        request_sha256=request_sha256, context=context,
        counts={'runs': 1, 'run_id': run_id}, batch_ids=[],
        created_reports=[], created_studies=[], invalidate=['analysis'],
        issues=[], review_required=False, restore_available=False,
        restore={'occurrences': [], 'archived_reports': []},
        review_marking={'marked': {}, 'unavailable': []})
    conn.execute('UPDATE review_correction_operations SET result_json=? '
                 'WHERE operation_id=?',
                 (json.dumps(receipt, ensure_ascii=False), operation_id))
    return operation_id


def record_operation_result(conn, *, task_id: str, actor_id: str, kind: str,
                            idempotency_key: str, request_sha256: str,
                            context: str, counts: dict, receipt: dict,
                            invalidate=('prisma',)) -> str:
    """通用「写操作 + 回执载荷」审计行（B4a 的 PRISMA 冻结快照用）。

    与 :func:`record_run_review_operation` 共用 ``review_correction_operations``
    表与同一幂等口径（``(task, actor, key)`` 唯一 + 请求指纹）：同键重放由
    ``operation_by_key`` 取回 ``result_json`` 原样返回，**不另造幂等机制**。
    调用方须持有写事务。
    """
    operation_id = 'op-' + uuid.uuid4().hex[:20]
    _insert_operation(
        conn, operation_id=operation_id, task_id=task_id, actor_id=actor_id,
        kind=kind, idempotency_key=idempotency_key,
        request_sha256=request_sha256, context=context, counts=counts,
        batch_ids=[], created_reports=[], created_studies=[],
        invalidate=list(invalidate), issues=[],
        review_required=False, restore_available=False,
        restore={'occurrences': [], 'archived_reports': []},
        review_marking={'marked': {}, 'unavailable': []})
    conn.execute('UPDATE review_correction_operations SET result_json=? '
                 'WHERE operation_id=?',
                 (json.dumps(receipt, ensure_ascii=False), operation_id))
    return operation_id


def _preview_cell_changes(conn, *, task_dir=None, archive_add=(),
                          archive_remove=(), withdrawn_add=(),
                          withdrawn_remove=(), cell_values=None, projection=None) -> list[dict] | None:
    """按「提交后的预期状态」算出的 PRISMA 格变化（§3.3c / 契约 §2）。

    预览只做推算、不落任何状态。``cell_values``（整改 R1 建议 2）由 HTTP 层
    注入「与读端点同口径」的求值器 ``(simulate) -> {cell_id: 值}``——团队任务
    必须按 team 投影算，否则预览的格与 team 模式的 ``cells`` 不一致；未注入时
    退回模块内最小的 personal ctx（既有直调方）。

    整改 R2 第 III 部分：返回 ``None`` = **不可用**（无权读团队数字），由调用方
    把 ``metric_changes`` 置 ``null`` 并加 issue；``[]`` = 可读且**确无变化**。
    存储故障不在这里吞（``cell_values`` 会原样抛出，与读端点同码）。
    """
    simulate = {'archive_add': list(archive_add), 'archive_remove': list(archive_remove),
                'withdrawn_add': list(withdrawn_add), 'withdrawn_remove': list(withdrawn_remove),
                **(projection or {})}
    if cell_values is not None:
        before = cell_values(None)
        if before is None:
            return None
        after = cell_values(simulate)
        if after is None:
            return None
    else:
        before = _preview_cells(conn, task_dir)
        if before is None:
            return None
        after = _preview_cells(conn, task_dir, simulate=simulate)
        if after is None:
            return None
    changes = []
    for cell_id in sorted(set(before) | set(after)):
        old, new = before.get(cell_id), after.get(cell_id)
        if old == new:
            continue
        changes.append({'cell_id': cell_id, 'before': old, 'after': new})
    return changes


def _metric_changes_or_mark(conn, *, issues, **kwargs):
    """``_preview_cell_changes`` 的出口：不可用 → ``None`` + ``metric_changes_unavailable``。"""
    changes = _preview_cell_changes(conn, **kwargs)
    if changes is None:
        issues.append(_issue('metric_changes_unavailable', 'warn',
                             reason='forbidden'))
    return changes


def _preview_cells(conn, task_dir, simulate=None):
    """一格 → 值的映射（读障碍返回 ``None``，调用方按「算不出」处理）。

    整改 R3 建议 3：与第 III 部分同一口径——**不吞**存储故障与编程错误。
    ``summary`` 已把 sqlite 族故障译成 503 ``HTTPException``，这里原样上抛
    （与读端点同码）；其余异常冒到 500，不被伪装成「算不出」。
    """
    from pathlib import Path as _Path
    from types import SimpleNamespace
    from custom_backend import prisma_task_metrics as metrics_mod
    db = _main_db_path(conn)
    if not db:
        return None
    ctx = SimpleNamespace(owner_db=_Path(db), actor_db=_Path(db),
                          task_kind='personal', can_manage=True,
                          info=SimpleNamespace(dir=_Path(task_dir) if task_dir else None))
    payload = metrics_mod.summary(ctx, 'reviewer', simulate=simulate)
    return {cell['cell_id']: cell['value'] for cell in payload.get('cells') or []}


def _archive(conn, report_id: str, operation_id: str, basis: str) -> None:
    conn.execute(
        '''INSERT INTO review_correction_report_archive(report_id,operation_id,basis,archived_at)
           VALUES(?,?,?,?) ON CONFLICT(report_id) DO UPDATE SET
           operation_id=excluded.operation_id,basis=excluded.basis,
           archived_at=excluded.archived_at''',
        (report_id, operation_id, basis or '', now()))


def _unarchive(conn, report_id: str) -> None:
    conn.execute('DELETE FROM review_correction_report_archive WHERE report_id=?', (report_id,))


def _apply_field_plan(conn, *, operation_id: str, field_changes) -> dict:
    """提交时执行逐字段计划（T1-G / D1-82 §4.5）并返回本命令写了什么。

    **保险丝**：先逐行核对 ``norm(当前值) == before``；任何一行不等就整单拒绝
    ``409 field_changed_since_preview``（此时还没写任何字段，调用方的事务会
    整体回滚，发生记录也不会被置为撤回）。通过后才执行 ``recompute``（只更新
    白名单里的八列）并写 ``needs_review`` 的来源行。``keep_*`` 行只是信息，
    不写库。

    整批只装配**一次**投影（F1 / 整改 R1）：无论计划里有多少报告多少字段，
    全库 occurrence/来源行只读一遍。
    """
    from coscreen import review_field_provenance as field_prov
    changes = [dict(item) for item in (field_changes or [])]
    if not changes:
        return {name: 0 for name in _FIELD_COUNTS.values()}
    projection = field_prov.build_projection(conn)
    for item in changes:
        if item.get('field') not in field_prov.FIELDS:
            raise CommandError(409, 'field_changed_since_preview',
                               {'report_id': item.get('report_id'),
                                'field': item.get('field')})
        article = projection.article(item['report_id'])
        current = field_prov.field_value(article, item['field'])
        if article is None or field_prov.norm(current) != field_prov.norm(item.get('before')):
            raise CommandError(409, 'field_changed_since_preview',
                               {'report_id': item['report_id'],
                                'field': item['field']})
    written = {name: 0 for name in _FIELD_COUNTS.values()}
    for item in changes:
        if item.get('action') == field_prov.EFFECT_RECOMPUTE:
            field_prov.set_article_field(conn, item['report_id'], item['field'],
                                         item.get('after'))
            field_prov.apply_recompute(conn, report_id=item['report_id'],
                                       field=item['field'], value=item.get('after'),
                                       operation_id=operation_id,
                                       projection=projection)
            written[field_prov.EFFECT_RECOMPUTE] += 1
        elif item.get('action') == field_prov.EFFECT_NEEDS_REVIEW:
            field_prov.apply_needs_review(conn, report_id=item['report_id'],
                                          field=item['field'],
                                          value=item.get('before'),
                                          operation_id=operation_id,
                                          projection=projection)
            written[field_prov.EFFECT_NEEDS_REVIEW] += 1
    return written


def _ensure_preview_columns(conn: sqlite3.Connection) -> None:
    """惰性补齐预览表的追加列（幂等；与 ``_ensure_operation_columns`` 同款）。

    ``field_changes_json``（T1-G / D1-82 §4.5）：撤回预览算出的逐字段计划必须
    在提交时**照原样**执行——提交入口会重算一次 plan，若重新用新值算，保险丝
    就永远对不上（预览后被人改过的字段会被静默按新值重算）。因此预览时把完整
    计划落库，提交时以它为准并逐行核对前值。

    表不存在则跳过（迁移 14 未跑，写路径另有门）。

    ``purge_plan_json``：永久清理预览对每份原件的处置与引用指纹，提交事务
    里逐文件重验当前引用（见 ``_check_previewed_purge_plan``）。
    """
    if not workflow.has_table(conn, 'review_correction_previews'):
        return
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(review_correction_previews)')}
    if 'field_changes_json' not in columns:
        conn.execute("ALTER TABLE review_correction_previews "
                     "ADD COLUMN field_changes_json TEXT NOT NULL DEFAULT '[]'")
    if 'purge_plan_json' not in columns:
        conn.execute("ALTER TABLE review_correction_previews "
                     "ADD COLUMN purge_plan_json TEXT NOT NULL DEFAULT ''")


def check_field_fuse(conn, field_changes) -> None:
    """保险丝的独立入口：逐行核对当前值仍等于计划里的前值（T1-G / D1-82）。

    提交入口在比对 ``context_version`` **之前**调用它：字段被人改过时，目录
    修订（``articles`` 的 AFTER UPDATE 触发器）也会同时变化，先比版本只会得到
    笼统的 ``stale_preview``；先核字段才能给出契约要求的
    ``field_changed_since_preview``（并指出是哪个报告哪个字段）。

    只核对**会改写或标记**的行（``recompute`` / ``needs_review`` / 恢复的
    ``restore``）；``keep_*`` 与恢复的 ``requires_review`` 只是信息项——它们的
    「前值对不上」本身就是判定结论，不是并发改动。
    """
    from coscreen import review_field_provenance as field_prov
    for item in field_changes or []:
        if item.get('action') not in ('recompute', 'needs_review', 'restore'):
            continue
        field = item.get('field')
        if field not in field_prov.FIELDS:
            raise CommandError(409, 'field_changed_since_preview',
                               {'report_id': item.get('report_id'), 'field': field})
        article = field_prov.load_article(conn, item.get('report_id'))
        current = field_prov.field_value(article, field)
        if article is None or field_prov.norm(current) != field_prov.norm(item.get('before')):
            raise CommandError(409, 'field_changed_since_preview',
                               {'report_id': item.get('report_id'), 'field': field})


def _execute_withdraw(conn, plan_data, options, actor_id: str) -> dict:
    from coscreen import review_field_provenance as field_prov
    occurrences = plan_data.get('scope_occurrences') or []
    chosen = options.get('count_disposition')
    resolutions = {item['report_id']: item
                   for item in options.get('report_resolutions', [])}
    restore = {'occurrences': [], 'archived_reports': []}
    # T1-G / D1-82 §4.5 保险丝：**先**逐字段核对当前值仍等于计划里的前值，
    # 任何一行不等就整单拒绝（此刻还没有任何业务写入，调用方事务整体回滚）。
    field_changes = [dict(item) for item in (plan_data.get('field_changes') or [])]
    check_field_fuse(conn, field_changes)
    for row in occurrences:
        if row['disposition'] in ('withdrawn', 'purged'):
            continue
        # D1-29（F-A）：还没激活（staged/awaiting）的行撤回后必须在**源记录**
        # 上离开待激活。只把 occurrence 标 withdrawn 不够——普通 /activate、
        # initial_save 与旧标题/模糊组都读 `workflow_source_records.state=
        # 'staged'`，会把它原样放回。这里把仍为 staged 的源记录置为显式的
        # `withdrawn` 状态（新状态值），由 restore 唯一回逆。
        prior = conn.execute('SELECT state FROM workflow_source_records WHERE id=?',
                             (row['record_id'],)).fetchone()
        prior_state = prior[0] if prior else ''
        restore['occurrences'].append({
            'occurrence_id': row['occurrence_id'],
            'batch_id': row['batch_id'],
            'file_index': int(row['file_index']),
            'prior_disposition': row['disposition'],
            'prior_reason': row['disposition_reason'],
            'prior_record_state': prior_state,
        })
        conn.execute(
            '''UPDATE workflow_import_occurrences SET disposition='withdrawn',
                disposition_reason=?,disposition_at=? WHERE occurrence_id=?''',
            (chosen or '', now(), row['occurrence_id']))
        if prior_state == 'staged':
            conn.execute("UPDATE workflow_source_records SET state='withdrawn' "
                         "WHERE id=? AND state='staged'", (row['record_id'],))
        identity.write_event(conn, action='correction_withdraw',
                             occurrence_id=row['occurrence_id'],
                             batch_id=row['batch_id'],
                             record_id=row['record_id'],
                             reason_codes=[chosen or 'unspecified'],
                             actor_id=actor_id)
    withdrawing = {row['occurrence_id'] for row in occurrences}
    remaining = _remaining_reports(conn, withdrawing)
    counts = {'files': len({(row['batch_id'], row['file_index']) for row in occurrences}),
              'occurrences': len(restore['occurrences']),
              'reports_retained': 0, 'reports_archived': 0,
              'active_queue_removed': 0}
    work_totals = {'decisions': 0, 'attachments': 0, 'annotations': 0,
                   'coding_values': 0, 'studies': 0, 'analysis_runs': 0}
    tables = new_table_cache()
    for key in sorted(plan_data.get('scope_reports') or []):
        work = work_counts(conn, key, tables)
        for kind, number in work.items():
            bucket = {'decision': 'decisions', 'fulltext_decision': 'decisions',
                      'attachment': 'attachments', 'annotation': 'annotations',
                      'coding_value': 'coding_values', 'coding_note': 'coding_values',
                      'study_link': 'studies', 'effect': 'analysis_runs',
                      'rob': 'analysis_runs', 'dta': 'analysis_runs',
                      'qual': 'analysis_runs', 'analysis_run': 'analysis_runs'}.get(kind)
            if bucket:
                work_totals[bucket] += number
        if key in remaining:
            counts['reports_retained'] += 1
            continue
        resolution = resolutions.get(key)
        action = (resolution or {}).get('action') or 'archive_with_history'
        if action == 'retain_active':
            counts['reports_retained'] += 1
            identity.write_event(conn, action='correction_retain_report',
                                 record_id=None, identity_token='report:' + key,
                                 reason_codes=['retain_active', chosen or ''],
                                 actor_id=actor_id)
        else:
            counts['reports_archived'] += 1
            counts['active_queue_removed'] += 1
            _archive(conn, key, 'pending', (resolution or {}).get('basis') or
                     'last_source_withdrawn')
            restore['archived_reports'].append(key)
    counts.update(work_totals)
    counts['purge_bytes'] = 0
    # T1-G / D1-82 §4.5：执行字段层（只更新计划里的列 + 为 recompute /
    # needs_review 写来源行）。计划来自本次预览，提交时已过保险丝复核。
    # ``field_changes`` 四类全列（含 keep_manual / keep_no_source），计数直接由
    # 它派生——预览与回执同口径，不再需要另带一份 ``field_counts``。
    _apply_field_plan(conn, operation_id=plan_data.get('operation_id') or '',
                      field_changes=field_changes)
    counts.update(_field_counts_payload(
        {'counts': _planned_field_counts(field_changes)}))
    field_payload = _field_receipt(field_changes)
    restore['field_changes'] = field_changes
    return {'counts': counts, 'restore': restore,
            'field_changes': field_changes,
            'fields': field_payload['fields'],
            'review_required': bool(counts['decisions'] or counts['annotations']
                                    or counts['coding_values'] or counts['studies']
                                    or counts['analysis_runs'])
            or field_payload['fields']['needs_review'] > 0}


def _planned_field_counts(field_changes) -> dict:
    """由字段计划（四类全列）推回四个 effect 计数。"""
    counts = {name: 0 for name in _FIELD_COUNTS.values()}
    for item in field_changes or []:
        if item.get('action') in counts:
            counts[item['action']] += 1
    return counts


#: 字段 action（``recompute`` 这些）→ 回执 ``fields`` 的计数桶名（§4.5）。
#:
#: 注意**三个名字空间**不能混用：预览 ``counts`` 用 ``fields_recomputed``，
#: 计划行用 ``recompute``，回执 ``fields`` 用 ``recomputed``。整改 R1 把
#: ``_FIELD_COUNTS``（预览名 → action）反过来当查找表用，``.get('recompute')``
#: 恒为 None，四个桶永远是 0（整改 R2 修）。这里显式列全，不做字符串变换。
_FIELD_BUCKETS = {
    'recompute': 'recomputed',
    'keep_manual': 'kept_manual',
    'needs_review': 'needs_review',
    'keep_no_source': 'kept_no_source',
}


def _field_receipt(field_changes) -> dict:
    """回执 ``fields`` + ``field_changes``（四类全列；≤200 条，超出只给计数）。"""
    changes = [dict(item) for item in (field_changes or [])]
    fields = {'recomputed': 0, 'kept_manual': 0, 'needs_review': 0,
              'kept_no_source': 0}
    for item in changes:
        bucket = _FIELD_BUCKETS.get(item.get('action'))
        if bucket:
            fields[bucket] += 1
    payload = {'fields': fields}
    if len(changes) > field_prov_changes_limit():
        payload['field_changes_truncated'] = True
    else:
        payload['field_changes'] = changes
    return payload


def field_prov_changes_limit() -> int:
    from coscreen import review_field_provenance as field_prov
    return field_prov.RECEIPT_CHANGES_LIMIT


def _execute_replace(conn, plan_data, options, actor_id: str, owner_db) -> dict:
    batch_id = options['replacement_batch_id']
    # 先启用已准备好的替换批（普通 activate 拒绝 held 批，故先解除 holding
    # 并让批次状态回到常规三态）。activate 只处理本批已解析的记录；仍有
    # 待决元数据提案的记录保持 staged，与既有 exact_duplicate 语义一致。
    identity.upsert_batch_meta(conn, batch_id, hold_for_replacement=False)
    conn.execute("UPDATE workflow_import_batches SET status='staged' "
                 "WHERE id=? AND status='held'", (batch_id,))
    store.activate(conn, Path(owner_db), batch_id)
    store.refresh_statuses(conn)
    result = _execute_withdraw(conn, plan_data, options, actor_id)
    result['affected_batch_extra'] = [batch_id]
    return result


def _execute_restore(conn, plan_data, actor_id: str) -> dict:
    restore = plan_data.get('restore') or {}
    # 字段层逆操作要清掉「撤回那次操作」写下的待核标记：操作号随提交传入。
    plan_data = dict(plan_data)
    plan_data['restore'] = restore
    plan_data['restore_of_operation_id'] = plan_data.get('restore_of_operation_id') or ''
    counts = {'occurrences': 0, 'reports_restored': 0,
              'unrestorable': plan_data.get('unrestorable_occurrences', 0)}
    restored_ids = []
    for item in restore.get('occurrences', []):
        row = conn.execute(
            'SELECT disposition,record_id FROM workflow_import_occurrences WHERE occurrence_id=?',
            (item['occurrence_id'],)).fetchone()
        if row is None or row[0] != 'withdrawn':
            counts['unrestorable'] += 1
            continue
        conn.execute(
            '''UPDATE workflow_import_occurrences SET disposition=?,disposition_reason=?,
                disposition_at=? WHERE occurrence_id=?''',
            (item['prior_disposition'], item.get('prior_reason') or '', now(),
             item['occurrence_id']))
        # D1-29：撤回时把暂存源记录置成了 withdrawn，恢复必须还原它的原状态，
        # 否则它离开待激活后就再也回不到可激活状态（restore 是唯一回逆路径）。
        if item.get('prior_record_state') == 'staged':
            conn.execute("UPDATE workflow_source_records SET state='staged' "
                         "WHERE id=? AND state='withdrawn'", (row[1],))
        identity.write_event(conn, action='correction_restore',
                             occurrence_id=item['occurrence_id'],
                             batch_id=item.get('batch_id'),
                             reason_codes=['restore'], actor_id=actor_id)
        counts['occurrences'] += 1
        restored_ids.append(item['occurrence_id'])
    for report_id in plan_data.get('restorable_archived_reports', []):
        _unarchive(conn, report_id)
        counts['reports_restored'] += 1
    # T1-G / D1-82 §4.5：恢复字段层（只恢复当前值仍等于撤回后值的字段），并
    # 清掉撤回写入的待核标记。
    applied = _apply_restore_fields(conn, plan_data, operation_id=plan_data.get('operation_id') or '')
    counts['fields_restored'] = applied['fields_restored']
    # 冲突行 = 预览计划里被判 ``requires_review`` 的字段（撤回后又被改过）；
    # 预览与回执用同一份计划派生，数字必然一致。
    plan_field_changes = plan_data.get('field_changes') or []
    counts['fields_restore_conflicts'] = sum(
        1 for item in plan_field_changes
        if item.get('action') == 'requires_review')
    return {'counts': counts, 'restore': {'occurrences': [], 'archived_reports': [],
                                          'field_changes': applied['field_changes']},
            'created_reports': [], 'created_studies': [],
            'review_required': False, 'restored_occurrence_ids': restored_ids,
            'field_changes': applied['field_changes']}


def _split_payload(conn, occurrence: dict) -> dict:
    try:
        return store.working_copy(conn, occurrence['record_id'])
    except KeyError as exc:
        # 记录已经不在（并发改动）→ 与旧实现同样按依赖变更处理。
        raise CommandError(409, 'dependencies_changed',
                           {'occurrence_id': occurrence['occurrence_id']}) from exc
    except (TypeError, ValueError) as exc:
        # 列是空串又没有文献行（CopiesNotStored）或列里存的内容解不开 → 同上。
        raise CommandError(409, 'dependencies_changed',
                           {'occurrence_id': occurrence['occurrence_id']}) from exc


def _execute_split(conn, plan_data, options, actor_id: str, owner_db) -> dict:
    from coscreen import db as db_mod
    candidates = plan_data.get('candidates') or []
    if not candidates:
        raise CommandError(409, 'dependencies_changed', {'reason': 'no_candidates'})
    report_id = plan_data['report_id']
    assignments = _validate_assignments(conn, report_id, options)
    original = dict(conn.execute('SELECT * FROM articles WHERE zotero_key=?',
                                 (report_id,)).fetchone())
    new_key = 'split-' + uuid.uuid4().hex[:24]
    payload = _split_payload(conn, candidates[0])
    payload['zotero_key'] = new_key
    payload.setdefault('raw', {})
    payload['raw']['_split_from'] = report_id
    article = Article.from_dict({
        field: payload.get(field) for field in
        ('zotero_key', 'item_type', 'title', 'authors', 'journal', 'year',
         'doi', 'abstract', 'url', 'source_format', 'raw_json', 'content_hash')
    } | {'raw': payload.get('raw')})
    db_mod.upsert_articles(Path(owner_db), [article], [], conn=conn,
                           preserve_existing=True)
    for occurrence in candidates:
        # Unselected references must keep their old report even when their target moves.
        # Selected rows get a new explicit target in the next pass.
        conn.execute(
            '''UPDATE workflow_source_records SET canonical_key=?,target_record_id=NULL
               WHERE target_record_id=? AND (canonical_key IS NULL OR canonical_key='')''',
            (report_id, occurrence['record_id']))
    closed = 0
    for occurrence in candidates:
        conn.execute('''UPDATE workflow_source_records SET canonical_key=?,target_record_id=NULL,
            outcome='split_report',state='active' WHERE id=?''',
            (new_key, occurrence['record_id']))
        closed += conn.execute(
            '''UPDATE workflow_import_metadata SET action='keep_existing',accepted_json=?,
               decided_by=?,decided_at=? WHERE record_id=? AND action IS NULL''',
            (json.dumps(store.metadata(original), ensure_ascii=False), actor_id, now(),
             occurrence['record_id'])).rowcount
        workflow.associate_sources(Path(owner_db), [new_key],
                                   [occurrence['source_id'] or workflow.UNASSIGNED],
                                   conn=conn)
        conn.execute('''UPDATE workflow_import_occurrences SET disposition='active',
            disposition_reason='split_report',disposition_at=? WHERE occurrence_id=?''',
            (now(), occurrence['occurrence_id']))
        identity.write_event(conn, action='correction_split_report',
                             occurrence_id=occurrence['occurrence_id'],
                             batch_id=occurrence['batch_id'],
                             record_id=occurrence['record_id'],
                             identity_token='report:' + new_key,
                             reason_codes=['split_report'], actor_id=actor_id)
    moved = {'decision': 0, 'fulltext_decision': 0, 'annotation': 0,
             'attachment': 0, 'coding_value': 0, 'coding_note': 0}
    for (kind, object_id), action in assignments.items():
        if action != 'move_to_split':
            continue
        table_name = _MOVABLE.get(kind)
        if table_name is None:
            continue
        if table_name == 'decisions':
            conn.execute('UPDATE decisions SET zotero_key=? WHERE zotero_key=?',
                         (new_key, object_id))
        elif table_name == 'stage2_decisions':
            conn.execute('UPDATE stage2_decisions SET zotero_key=? WHERE zotero_key=?',
                         (new_key, object_id))
        elif table_name == 'highlights':
            conn.execute('UPDATE highlights SET zotero_key=? WHERE id=?',
                         (new_key, int(object_id)))
        elif table_name == 'fulltexts':
            conn.execute('UPDATE fulltexts SET zotero_key=? WHERE zotero_key=?',
                         (new_key, object_id))
        elif table_name == 'coding_values':
            conn.execute('UPDATE coding_values SET zotero_key=? WHERE rowid=?',
                         (new_key, int(object_id)))
        else:
            conn.execute('UPDATE coding_notes SET zotero_key=? WHERE id=?',
                         (new_key, int(object_id)))
        moved[kind] += 1
    # T1-G / D1-82 §4.3 收口点⑥：拆出会在属主库新建文章行（新报告），按新值
    # 刷新它的字段来源；原报告也一并刷（来源行已改指向）。
    from coscreen import review_field_provenance as field_prov
    field_prov.refresh_for_records(conn, [item['record_id'] for item in candidates])
    field_prov.refresh_provenance(conn, report_id)
    # 与预览同一口径：迁移数来自实际改写，``*_affected`` 来自原报告上的涉及数。
    counts = {'occurrences': len(candidates), 'split_reports': 1,
              'assignments_moved': sum(moved.values()),
              'assignments_review_required': int(
                  plan_data.get('assignments_review_required') or 0),
              'metadata_proposals_closed': closed,
              'decisions': moved['decision'] + moved['fulltext_decision'],
              'attachments': moved['attachment'],
              'annotations': moved['annotation'],
              'coding_values': moved['coding_value'] + moved['coding_note'],
              'studies': 0,
              **(plan_data.get('work_affected') or {})}
    return {'counts': counts,
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [new_key], 'created_studies': [],
            'review_required': True}


def split_preview_library(source, preview, split, owner_db, actor_id: str) -> None:
    """Project one report split on a private SQLite copy through the commit logic."""
    def check_source(status, _remaining, _total):
        # backup() would retry an inaccessible source even past its busy timeout.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise sqlite3.OperationalError('database is locked')

    source.backup(preview, progress=check_source)
    preview.row_factory = sqlite3.Row
    preview.execute('PRAGMA foreign_keys=ON')
    preview.execute('BEGIN')
    _execute_split(preview, split, split['options'], actor_id, owner_db)
    preview.commit()
    preview.execute('PRAGMA query_only=ON')
    preview.execute('BEGIN')


# ---------------------------------------------------------------------------
# 研究图命令执行（B3b-1）
# ---------------------------------------------------------------------------

def _mark_runs_requires_review(conn, run_ids: list[str], *, operation_id: str,
                               reason: str) -> int:
    """在运行所在库把命中运行标 ``requires_review``（不改依赖行、不动运行）。

    重放不刷新标记，新更正使旧复核失效。返回本次新进入待复核的运行数。
    """
    if not run_ids or not workflow.has_table(conn, 'analysis_run_review_status'):
        return 0
    stamp = now()
    marked = 0
    for run_id in sorted(set(run_ids)):
        existing = conn.execute(
            'SELECT status,operation_id FROM analysis_run_review_status WHERE run_id=?',
            (run_id,)).fetchone()
        if operation_id and existing is not None and existing[1] == operation_id:
            continue
        conn.execute(
            '''INSERT INTO analysis_run_review_status(
                 run_id,status,marked_at,reason,cleared_at,cleared_by,operation_id)
               VALUES(?, 'requires_review', ?, ?, '', '', ?)
               ON CONFLICT(run_id) DO UPDATE SET
                 status='requires_review', marked_at=excluded.marked_at,
                 reason=excluded.reason, cleared_at='', cleared_by='',
                 operation_id=excluded.operation_id''',
            (run_id, stamp, reason, operation_id))
        marked += int(existing is None or existing[0] != 'requires_review')
    return marked


def _apply_analysis_plan(conn, plan_rows: list[dict], *, operation_id: str,
                         reason: str) -> int:
    """按逐行处置改分析数据 ``study_id``（仅 ``move`` 改；archive/review_required
    保留历史行）。**不复制数据**：只 UPDATE study_id。返回 move 行数。

    SQL 恒为逐表字面量（扫描闸门要求；表名不拼入），值全部参数绑定。
    """
    moved = 0
    for row in plan_rows:
        if row.get('action') != 'move':
            continue
        target = row.get('target_study_id')
        if not target or not _study_exists(conn, target):
            raise CommandError(422, 'invalid_command',
                               {'field': 'resolutions.target_study_id',
                                'reason': 'study_not_found', 'study_id': target})
        kind = row['object_kind']
        object_id = int(row['object_id'])
        if kind == 'effect':
            conn.execute('UPDATE review_effects SET study_id=? WHERE result_id=?',
                         (target, object_id))
        elif kind == 'single_group':
            conn.execute('UPDATE review_single_group_counts SET study_id=? '
                         'WHERE result_id=?', (target, object_id))
        elif kind == 'qual':
            conn.execute('UPDATE review_qual_findings SET study_id=? WHERE id=?',
                         (target, object_id))
        elif kind == 'rob':
            conn.execute('UPDATE review_rob SET study_id=? WHERE rowid=?',
                         (target, object_id))
        elif kind == 'dta':
            conn.execute('UPDATE review_dta_results SET study_id=? WHERE rowid=?',
                         (target, object_id))
        elif kind == 'dose':
            conn.execute('UPDATE review_dose_curves SET study_id=? WHERE rowid=?',
                         (target, object_id))
        elif kind == 'binary_arm':
            conn.execute('UPDATE review_binary_arms SET study_id=? WHERE rowid=?',
                         (target, object_id))
        elif kind == 'network_study':
            conn.execute('UPDATE review_network_studies SET study_id=? WHERE rowid=?',
                         (target, object_id))
        else:
            continue
        moved += 1
    return moved


def _write_alias(conn, *, study_id: str, merged_from: str | None,
                 split_to: str | None, operation_id: str) -> None:
    if not workflow.has_table(conn, 'review_study_aliases'):
        return
    conn.execute(
        '''INSERT INTO review_study_aliases(
             study_id,merged_from,split_to,operation_id,created_at)
           VALUES(?,?,?,?,?)''',
        (study_id, merged_from, split_to, operation_id, now()))


def _marking_issues(marking: dict) -> list[dict]:
    """把跨库标记结果的 ``unavailable`` 逐条译成 ``library_unavailable`` warn issue。

    M-1：确认端点的回执与预览同口径——有库不可检查（读或写失败）就必须在
    ``issues`` 里给出可机读条目，而不是只体现在 ``review_required`` 布尔上。
    **D1-78**：issue 参数用库文件名 ``library``，不暴露绝对路径。
    """
    return [_issue('library_unavailable', 'warn', library=item['library'],
                   reason_code=item['code'])
            for item in (marking or {}).get('unavailable') or []]


def _mark_across(conn, plan_data, task_dir, owner_db, operation_id, reason):
    """执行阶段：把本次涉及的研究/报告命中的运行跨库标 requires_review。

    涉及范围 = 预览算出的 ``affected_study_ids``/``affected_report_ids``（属主/
    当前库）；与同库用 ``conn`` 就地标记，其余库各开独立写事务（D1-44）。

    返回形状（M-1 / D1-78，单一实现）：::

        {'marked': {库文件名: 本次新标记数},
         'unavailable': [{library, code}],
         'hit': 跨库命中合计}

    ``marked``/``unavailable`` 原样进回执 ``review_marking`` 与操作记录（写/读
    失败必须可见，不得静默吞成 0）；对外只用库文件名，绝不暴露绝对路径。
    ``hit`` 是命中总数（不是「本次新标记数」）——``counts.analysis_runs`` 用它，
    重复提交不低报；它是内部字段，``_receipt_marking`` 出口时剥掉。
    """
    study_ids = set(plan_data.get('affected_study_ids') or [])
    report_ids = set(plan_data.get('affected_report_ids') or [])
    from coscreen import analysis_review_pending as pending
    scan = affected_runs_across_libraries(task_dir, owner_db, study_ids, report_ids)
    owner_path = Path(owner_db).resolve()
    aliases = _alias_map(conn)
    revision_row = conn.execute('SELECT catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
    if revision_row is None:
        raise sqlite3.OperationalError('task catalog revision is unavailable')
    revision = int(revision_row[0])
    marked, unavailable = {}, []
    candidates = set(scan['hits'])
    candidates.update(str(Path(task_dir) / item['library']) for item in scan['unavailable'])
    # Even a library with no committed matching run can have an analysis in
    # flight; journal it before the correction commits.
    for path in _sqlite_files(Path(task_dir)):
        if path.resolve() == owner_path:
            continue
        try:
            with closing(workflow.connect(path, read_only=True)) as probe:
                if workflow.has_table(probe, 'analysis_runs'):
                    candidates.add(str(path))
        except (sqlite3.Error, OSError):
            candidates.add(str(path))
    for path_string in sorted(candidates):
        path = Path(path_string)
        name = path.name
        if path.resolve() == owner_path:
            marked[name] = _mark_runs_requires_review(
                conn, scan['hits'].get(path_string, []), operation_id=operation_id, reason=reason)
        else:
            pending.enqueue(conn, operation_id=operation_id, library=name,
                            study_ids=study_ids, report_ids=report_ids, aliases=aliases,
                            source_revision=revision, reason=reason)
            unavailable.append({'library': name, 'code': 'library_pending'})
    marking = {'marked': marked, 'unavailable': unavailable}
    marking['hit'] = sum(len(v) for v in scan['hits'].values())
    return marking


def _marking_hit(marking) -> int:
    """跨库命中合计（``_mark_across`` 的内部 ``hit`` 字段；缺省回落新标记数）。"""
    if not isinstance(marking, dict):
        return 0
    if 'hit' in marking:
        return int(marking.get('hit') or 0)
    return sum(int(v or 0) for v in (marking.get('marked') or {}).values())


def _receipt_marking(marking) -> dict:
    """回执字段只放协定的两个键（内部 ``hit`` 不进回执；库文件名，D1-78）。"""
    if not isinstance(marking, dict):
        return {'marked': {}, 'unavailable': []}
    return {'marked': dict(marking.get('marked') or {}),
            'unavailable': list(marking.get('unavailable') or [])}


def _execute_edit_study_links(conn, plan_data, options, actor_id: str,
                              operation_id: str, *, task_dir=None,
                              owner_db=None) -> dict:
    from coscreen import review_report_links as link_mod
    study_id = plan_data.get('study_id')
    new_label = plan_data.get('new_study_label')
    add = options.get('add') or []
    remove = options.get('remove') or []
    resolutions = {(r['object_kind'], r['object_id']): r
                   for r in (options.get('resolutions') or [])}
    issues = plan_data.get('issues') or []
    if any(i['severity'] == 'block' for i in issues):
        # 预览判过可提交；提交时重算若又不满足，这里如实拒绝（不吞）。
        raise CommandError(409, 'dependencies_changed', {'issues': issues})
    # 新建研究（scope 用 new_study_label 时）。
    if not study_id:
        study_id = 'study-' + uuid.uuid4().hex[:12]
        label = (new_label or '').strip()
        conn.execute('INSERT INTO review_studies(id,label,updated_at) VALUES(?,?,?)',
                     (study_id, label, _utc_now()))
    stamp = _utc_now()
    existing = _study_links(conn, study_id)
    # 与预览同一口径：``reports`` 是实际改写关系的报告数，``*_affected`` 是涉及数。
    written = {item['report_id'] for item in add if item['report_id'] not in existing}
    written |= {item['report_id'] for item in remove if item['report_id'] in existing}
    if options.get('sample_scope') is not None:
        written.add(options['sample_scope']['report_id'])
    link_counts = {
        'links_added': len([i for i in add if i['report_id'] not in existing]),
        'links_updated': len([i for i in add if i['report_id'] in existing]),
        'links_removed': len([i for i in remove if i['report_id'] in existing])}
    # 移除：只删本研究这一对（不动别的研究关系）；分析数据逐行处置。
    analysis = _study_analysis_rows(conn, study_id)
    for item in remove:
        report_id = item['report_id']
        used = [row for row in analysis if row['source_key'] == report_id]
        for row in used:
            choice = resolutions.get((row['object_kind'], row['object_id']))
            if choice and choice['action'] == 'move':
                _apply_analysis_plan(conn, [{**row, 'action': 'move',
                                            'target_study_id':
                                                choice.get('target_study_id')}],
                                     operation_id=operation_id,
                                     reason='edit_study_links')
        conn.execute('DELETE FROM review_reports WHERE study_id=? AND zotero_key=?',
                     (study_id, report_id))
    # 新增/更新关系。
    for item in add:
        role = item.get('role') or 'primary'
        locator = (item.get('locator') or '').strip()
        basis = (item.get('basis') or '').strip()
        conn.execute(
            'INSERT INTO review_reports(zotero_key,study_id,role,locator,basis,'
            'effective_version) VALUES(?,?,?,?,?,?) '
            'ON CONFLICT(study_id,zotero_key) DO UPDATE SET '
            'role=excluded.role, locator=excluded.locator, basis=excluded.basis, '
            'effective_version=CASE WHEN review_reports.role<>excluded.role '
            'OR review_reports.locator<>excluded.locator '
            'OR review_reports.basis<>excluded.basis '
            'THEN review_reports.effective_version+1 '
            'ELSE review_reports.effective_version END',
            (item['report_id'], study_id, role, locator, basis,
             link_mod.DEFAULT_EFFECTIVE_VERSION))
    conn.execute('UPDATE review_studies SET updated_at=? WHERE id=?',
                 (stamp, study_id))
    sample_edit = options.get('sample_scope')
    if sample_edit is not None:
        report_id = sample_edit['report_id']
        payload = {key: value.strip() for key, value in sample_edit.items()
                   if key not in ('report_id', 'expected_version')}
        write_sample_scope(conn, report_id, study_id, payload, actor_id)
    affected = plan_data.get('affected_runs') or []
    marking = _mark_across(conn, plan_data, task_dir, owner_db, operation_id,
                           'study_graph_changed')
    hit = _marking_hit(marking)
    return {'counts': {'studies': 1 if new_label else 0, 'studies_affected': 1,
                       'reports': len(written),
                       'reports_affected': len(plan_data.get('affected_report_ids') or []),
                       **link_counts,
                       'analysis_runs': max(hit, len(affected))},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [study_id] if new_label else [],
            'review_required': (bool(affected)
                                or bool(marking['unavailable'])
                                or hit > 0),
            'review_marking': _receipt_marking(marking),
            'issues': _marking_issues(marking)}


def _execute_merge_studies(conn, plan_data, options, actor_id: str,
                           operation_id: str, *, task_dir=None,
                           owner_db=None) -> dict:
    from coscreen import review_report_links as link_mod
    target_id = plan_data['target_study_id']
    sources = options['source_study_ids']
    plan_rows = plan_data.get('analysis_plan') or []
    moved_links = plan_data.get('moved_links') or []
    issues = plan_data.get('issues') or []
    if any(i['severity'] == 'block' for i in issues):
        raise CommandError(409, 'dependencies_changed', {'issues': issues})
    stamp = _utc_now()
    # 1. 逐行处置分析数据（只 move 改 study_id；archive/review_required 保留）。
    if any(row.get('action') == 'selection_collision' for row in plan_rows):
        raise CommandError(409, 'dependencies_changed',
                           {'issues': [{'code': 'selection_collision',
                                        'severity': 'block', 'params': {}}]})
    moved_rows = _apply_analysis_plan(
        conn, [{**row, 'action': (row['action'] or 'review_required')}
               for row in plan_rows],
        operation_id=operation_id, reason='merge_studies')
    # 2. 源研究报告关系迁到目标（同报告双挂按 primary 优先归并为一条）。
    for link in moved_links:
        conn.execute(
            'INSERT INTO review_reports(zotero_key,study_id,role,locator,basis,'
            'effective_version) VALUES(?,?,?,?,?,?) '
            'ON CONFLICT(study_id,zotero_key) DO UPDATE SET '
            'role=excluded.role, locator=excluded.locator, basis=excluded.basis, '
            'effective_version=CASE WHEN review_reports.role<>excluded.role '
            'OR review_reports.locator<>excluded.locator '
            'OR review_reports.basis<>excluded.basis '
            'THEN review_reports.effective_version+1 '
            'ELSE review_reports.effective_version END',
            (link['report_id'], target_id, link['role'], link['locator'],
             link['basis'], link_mod.DEFAULT_EFFECTIVE_VERSION))
    for source_id in sources:
        conn.execute('DELETE FROM review_reports WHERE study_id=?', (source_id,))
    conn.execute('UPDATE review_studies SET updated_at=? WHERE id=?',
                 (stamp, target_id))
    # 3. 写 aliases（源 -> 目标；源研究 id 保留，不删 review_studies 行）。
    for source_id in sources:
        _write_alias(conn, study_id=target_id, merged_from=source_id,
                     split_to=None, operation_id=operation_id)
    affected = plan_data.get('affected_runs') or []
    marking = _mark_across(conn, plan_data, task_dir, owner_db, operation_id,
                           'studies_merged')
    hit = _marking_hit(marking)
    return {'counts': {'studies_moved': len(sources),
                       'links_moved': len(moved_links),
                       'analysis_moved': moved_rows,
                       'analysis_runs': max(hit, len(affected))},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': (bool(affected)
                                or bool(marking['unavailable'])
                                or hit > 0),
            'review_marking': _receipt_marking(marking),
            'issues': _marking_issues(marking)}


def _execute_split_study(conn, plan_data, options, actor_id: str,
                         operation_id: str, *, task_dir=None,
                         owner_db=None) -> dict:
    from coscreen import review_report_links as link_mod
    source_id = plan_data['source_study_id']
    label = (options['new_study_label'] or '').strip()
    report_links = options['report_links']
    plan_rows = plan_data.get('analysis_plan') or []
    issues = plan_data.get('issues') or []
    if any(i['severity'] == 'block' for i in issues):
        raise CommandError(409, 'dependencies_changed', {'issues': issues})
    new_id = 'study-' + uuid.uuid4().hex[:12]
    stamp = _utc_now()
    conn.execute('INSERT INTO review_studies(id,label,updated_at) VALUES(?,?,?)',
                 (new_id, label, stamp))
    existing = _study_links(conn, source_id)
    moved_ids, copied_ids = [], []
    for item in report_links:
        report_id = item['report_id']
        role = item.get('role') or existing.get(report_id, ('primary',))[0]
        locator = (item.get('locator') or '').strip()
        basis = (item.get('basis') or '').strip()
        if item['action'] == 'move':
            # move：把这一对改挂到新研究（先删源关系再插新关系，保持一报告
            # 在本研究下的唯一关系；别的研究不受影响）。
            conn.execute('DELETE FROM review_reports WHERE study_id=? AND zotero_key=?',
                         (source_id, report_id))
            moved_ids.append(report_id)
        else:
            copied_ids.append(report_id)
        conn.execute(
            'INSERT INTO review_reports(zotero_key,study_id,role,locator,basis,'
            'effective_version) VALUES(?,?,?,?,?,?) '
            'ON CONFLICT(study_id,zotero_key) DO UPDATE SET '
            'role=excluded.role, locator=excluded.locator, basis=excluded.basis, '
            'effective_version=CASE WHEN review_reports.role<>excluded.role '
            'OR review_reports.locator<>excluded.locator '
            'OR review_reports.basis<>excluded.basis '
            'THEN review_reports.effective_version+1 '
            'ELSE review_reports.effective_version END',
            (report_id, new_id, role, locator, basis,
             link_mod.DEFAULT_EFFECTIVE_VERSION))
    # 分析数据逐行处置：只有 move 到新研究的报告的行需要处理（also_link 不搬）。
    if any(row.get('action') == 'selection_collision' for row in plan_rows):
        raise CommandError(409, 'dependencies_changed',
                           {'issues': [{'code': 'selection_collision',
                                        'severity': 'block', 'params': {}}]})
    moved_rows = _apply_analysis_plan(
        conn, [{**row, 'action': (row['action'] or 'review_required'),
                'target_study_id': row.get('target_study_id') or new_id}
               for row in plan_rows],
        operation_id=operation_id, reason='split_study')
    conn.execute('UPDATE review_studies SET updated_at=? WHERE id IN (?,?)',
                 (stamp, source_id, new_id))
    _write_alias(conn, study_id=source_id, merged_from=None, split_to=new_id,
                 operation_id=operation_id)
    affected = plan_data.get('affected_runs') or []
    marking = _mark_across(conn, plan_data, task_dir, owner_db, operation_id,
                           'study_split')
    hit = _marking_hit(marking)
    return {'counts': {'studies': 1, 'links_moved': len(moved_ids),
                       'links_copied': len(copied_ids),
                       'analysis_moved': moved_rows,
                       'analysis_runs': max(hit, len(affected))},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [new_id],
            'review_required': (bool(affected)
                                or bool(marking['unavailable'])
                                or hit > 0),
            'review_marking': _receipt_marking(marking),
            'issues': _marking_issues(marking)}


def _queue_cleanup(conn, operation_id: str, target_kind: str, target_id: str) -> None:
    conn.execute(
        '''INSERT INTO review_correction_purge_queue(operation_id,target_kind,target_id,
            state,attempts,last_error,updated_at) VALUES(?,?,?,'pending',0,'',?)''',
        (operation_id, target_kind, target_id, now()))


def _execute_purge_original(conn, plan_data, command, owner_db, history_path,
                            operation_id: str) -> dict:
    targets = _resolve_scope_files(conn, command['scope'])
    freed = 0
    cleared = 0
    for batch_id, file_index, file_id in targets:
        refs = _history_refs(conn, batch_id, file_index)
        if refs is None:
            continue
        history_id, digest = refs
        # D1-39：同摘要的其他行各持一份独立 BLOB，不构成共享载荷，不阻断。
        size = _payload_bytes(history_path, history_id, file_index)
        conn.execute(
            '''UPDATE workflow_import_file_meta SET archive_state='cleanup_pending'
               WHERE batch_id=? AND file_index=?''', (batch_id, file_index))
        _queue_cleanup(conn, operation_id, 'history_blob',
                       '%s:%s' % (history_id, file_index))
        freed += size
        cleared += 1
    return {'counts': {'files': cleared, 'purge_bytes': freed,
                       'occurrences': 0},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': False, 'cleanup_required': True}


def _attachment_path(conn, key: str) -> str | None:
    if not workflow.has_table(conn, 'fulltexts'):
        return None
    row = conn.execute('SELECT path FROM fulltexts WHERE zotero_key=?', (key,)).fetchone()
    return row[0] if row and row[0] else None


def _purge_report_state(conn, report_id: str) -> None:
    """删除报告时级联删迁移 15 的三张表行（B3b-2 §3.2；缺表跳过）。

    SQL 恒为三条字面量（扫描闸门要求，表名不拼入）。
    """
    if workflow.has_table(conn, 'review_report_retrieval'):
        conn.execute('DELETE FROM review_report_retrieval WHERE report_id=?',
                     (report_id,))
    if workflow.has_table(conn, 'review_report_disposition'):
        conn.execute('DELETE FROM review_report_disposition WHERE report_id=?',
                     (report_id,))
    if workflow.has_table(conn, 'review_report_sample_scopes'):
        conn.execute('DELETE FROM review_report_sample_scopes WHERE report_id=?',
                     (report_id,))


def _execute_purge_withdrawn(conn, plan_data, command, options, owner_db,
                             history_path, operation_id: str, actor_id: str) -> dict:
    occurrences = plan_data.get('scope_occurrences') or []
    keys = sorted(plan_data.get('scope_reports') or [])
    removed_reports = []
    blocked = []
    attachments_removed = 0
    for key in sorted(keys):
        # B3b-2：同预览口径——任务级报告状态不阻断，删报告时级联删。
        if _counts_sum(blocking_work_counts(conn, key)):
            blocked.append(key)
            continue
        other = conn.execute(
            "SELECT COUNT(*) FROM workflow_import_occurrences o "
            "JOIN workflow_source_records r ON r.id=o.record_id "
            "WHERE o.disposition!='withdrawn' AND r.canonical_key=?", (key,)).fetchone()[0]
        if other:
            blocked.append(key)
            continue
        identity.write_event(conn, action='correction_purged_report',
                             identity_token='report:' + key,
                             reason_codes=['purge_withdrawn'], actor_id=actor_id)
        conn.execute('DELETE FROM workflow_article_sources WHERE zotero_key=?', (key,))
        conn.execute('DELETE FROM review_correction_report_archive WHERE report_id=?', (key,))
        # B3b-2 §3.2：删报告时级联删报告级状态（检索/处置/样本范围），否则成孤儿。
        _purge_report_state(conn, key)
        # 删文献行之前，先把仍引用这一行的记录（撤回发生记录的来源行）的两份副本
        # 按改之前的值存回空白列；写不回去就让本次清退原地失败。
        from coscreen import source_record_storeback
        source_record_storeback.store_back_article_copies(conn, [key])
        conn.execute('DELETE FROM articles WHERE zotero_key=?', (key,))
        removed_reports.append(key)
        pdf = _attachment_path(conn, key)
        if pdf and options.get('include_unreferenced_attachments'):
            _queue_cleanup(conn, operation_id, 'attachment', pdf)
            attachments_removed += 1
    files = _resolve_scope_files(conn, command['scope'])
    # 与预览同一判据，且此刻的引用集合须与预览落库的一致（否则整单回滚）。
    plans = _original_file_plans(conn, files,
                                 {row['occurrence_id'] for row in occurrences})
    _check_previewed_purge_plan(plans, plan_data.get('previewed_purge_plan'))
    freed = 0
    payloads_removed = 0
    for item in plans:
        if not item['remove']:
            continue
        freed += _payload_bytes(history_path, item['history_id'], item['file_index'])
        conn.execute(
            '''UPDATE workflow_import_file_meta SET archive_state='cleanup_pending'
               WHERE batch_id=? AND file_index=?''', (item['batch_id'], item['file_index']))
        _queue_cleanup(conn, operation_id, 'history_blob',
                       '%s:%s' % (item['history_id'], item['file_index']))
        payloads_removed += 1
    affected_records = {row['record_id'] for row in occurrences}
    for record_id in affected_records:
        others = conn.execute(
            "SELECT COUNT(*) FROM workflow_import_occurrences WHERE record_id=? "
            "AND disposition!='withdrawn' AND disposition!='purged'",
            (record_id,)).fetchone()[0]
        if others:
            continue
        conn.execute("UPDATE workflow_import_occurrences SET disposition='purged',"
                     "disposition_reason='purge_withdrawn',disposition_at=? "
                     "WHERE record_id=? AND disposition='withdrawn'", (now(), record_id))
        key_row = conn.execute(
            'SELECT canonical_key FROM workflow_source_records WHERE id=?',
            (record_id,)).fetchone()
        conn.execute('DELETE FROM workflow_import_metadata WHERE record_id=?', (record_id,))
        conn.execute('DELETE FROM workflow_import_members WHERE record_id=?', (record_id,))
        conn.execute('DELETE FROM workflow_import_candidate_members WHERE ref_id=? '
                     "AND ref_type='record'", (record_id,))
        conn.execute('DELETE FROM workflow_import_occurrences WHERE record_id=? '
                     "AND disposition='purged'", (record_id,))
        # T1-G / D1-82 §4.6：删来源行时同步删字段来源行，不留孤儿。
        from coscreen import review_field_provenance as field_prov
        field_prov.delete_for_records(conn, [record_id])
        conn.execute('DELETE FROM workflow_source_records WHERE id=?', (record_id,))
    counts = {'files': len(files), 'occurrences': len(occurrences),
              'reports_removed': len(removed_reports),
              'purge_blocked': len(blocked),
              'purge_bytes': freed,
              'attachments_removed': attachments_removed,
              'payloads_removed': payloads_removed,
              'payloads_kept': len(plans) - payloads_removed}
    return {'counts': counts,
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': False, 'cleanup_required': True,
            'removed_report_ids': removed_reports, 'blocked_report_ids': blocked}


def execute(conn, command: dict, plan_data: dict, *, task_id: str, actor_id: str,
            owner_db, history_path, idempotency_key: str,
            request_sha256: str, context: str) -> tuple[str, dict]:
    """执行已预览并已提交的命令；返回 ``(operation_id, receipt)``。

    调用方必须已持有 ``BEGIN IMMEDIATE`` 写事务。
    """
    kind = command['kind']
    options = command['options']
    operation_id = 'op-' + uuid.uuid4().hex[:20]
    plan_data = dict(plan_data)
    # T1-G：字段层待核标记要记「写入它的那次操作号」，操作号在 execute 内生成，
    # 这里注入给各执行分支。
    plan_data['operation_id'] = operation_id
    # 研究图命令的跨库 requires_review 需要任务目录（扫描每个 run 所在库）。
    task_dir = Path(owner_db).parent
    if kind == 'replace':
        plan_data['report_id'] = None
        result = _execute_replace(conn, plan_data, options, actor_id, owner_db)
        result['affected_batch_extra'] = [options['replacement_batch_id']]
    elif kind == 'restore':
        result = _execute_restore(conn, plan_data, actor_id)
    elif kind == 'split_report':
        plan_data['report_id'] = command['scope']['report_id']
        result = _execute_split(conn, plan_data, options, actor_id, owner_db)
    elif kind == 'purge_original':
        result = _execute_purge_original(conn, plan_data, command, owner_db,
                                         history_path, operation_id)
    elif kind == 'purge_withdrawn':
        result = _execute_purge_withdrawn(conn, plan_data, command, options,
                                          owner_db, history_path, operation_id,
                                          actor_id)
    elif kind == 'edit_study_links':
        result = _execute_edit_study_links(conn, plan_data, options, actor_id,
                                           operation_id, task_dir=task_dir,
                                           owner_db=owner_db)
    elif kind == 'merge_studies':
        result = _execute_merge_studies(conn, plan_data, options, actor_id,
                                        operation_id, task_dir=task_dir,
                                        owner_db=owner_db)
    elif kind == 'split_study':
        result = _execute_split_study(conn, plan_data, options, actor_id,
                                      operation_id, task_dir=task_dir,
                                      owner_db=owner_db)
    elif kind == 'set_retrieval':
        plan_data['report_id'] = command['scope']['report_id']
        result = _execute_set_retrieval(conn, plan_data, options, actor_id,
                                        operation_id, task_dir=task_dir,
                                        owner_db=owner_db)
    elif kind == 'set_report_disposition':
        plan_data['report_id'] = command['scope']['report_id']
        result = _execute_set_disposition(conn, plan_data, options, actor_id,
                                          operation_id, task_dir=task_dir,
                                          owner_db=owner_db)
    elif kind == 'set_report_source':
        plan_data['report_id'] = command['scope']['report_id']
        result = _execute_set_report_source(conn, plan_data, command, actor_id,
                                            owner_db)
    else:
        result = _execute_withdraw(conn, plan_data, options, actor_id)
    # B3b-2 §3.5：撤回/替换/恢复/历史拆出四个更正命令在影响到被运行使用的报告/
    # 研究时也按 B3b-1 的机制标 requires_review（含 preview 算出的涉及范围）。
    # 幂等：即便本次是空操作，范围非空也会重跑标记（补标历史未标到的运行）。
    if kind in ('withdraw', 'replace', 'restore', 'split_report'):
        marking = _mark_across(conn, plan_data, task_dir,
                               owner_db, operation_id,
                               '%-s_changed' % ('report' if kind == 'split_report'
                                                else kind))
        hit = _marking_hit(marking)
        result = dict(result)
        result['review_marking'] = _receipt_marking(marking)
        result['review_required'] = (
            bool(result.get('review_required'))
            or bool(marking['unavailable']) or hit > 0)
        counts = dict(result.get('counts') or {})
        # 不低报：跨库命中合计与既有计数取较大者（既有计数只算本库的直接依赖）。
        counts['analysis_runs'] = max(int(counts.get('analysis_runs') or 0), int(hit))
        result['counts'] = counts
        # 回执 issues 与预览同口径：有库不可检查就给可机读条目。
        result['issues'] = [*(result.get('issues') or []),
                            *_marking_issues(marking)]
    # B3b-1 复审整改：回收不同库的标记结果时如实标「跨库合计不完整」
    # （有库不可检查时 counts.analysis_runs 是下界，不得当作完整合计）。
    if result.get('review_marking') is not None:
        counts = dict(result.get('counts') or {})
        counts['analysis_runs_incomplete'] = bool(
            (result.get('review_marking') or {}).get('unavailable'))
        result['counts'] = counts
    restore = result.get('restore') or {}
    if kind == 'restore':
        restore_available = False
    else:
        restore_available = bool(restore.get('occurrences') or restore.get('archived_reports'))
    invalidate = _KIND_INVALIDATE[kind]
    batch_ids = set(plan_data.get('scope_batches') or [])
    batch_ids.update(result.get('affected_batch_extra') or [])
    _insert_operation(
        conn, operation_id=operation_id, task_id=task_id, actor_id=actor_id, kind=kind,
        idempotency_key=idempotency_key, request_sha256=request_sha256,
        context=context, counts=result.get('counts') or {}, batch_ids=batch_ids,
        created_reports=result.get('created_reports') or [],
        created_studies=result.get('created_studies') or [],
        invalidate=invalidate, issues=result.get('issues') or [],
        review_required=bool(result.get('review_required')),
        restore_available=restore_available, restore=restore,
        review_marking=result.get('review_marking'))
    # 归档标记补上真正的 operation_id（预览规划时尚未生成）。
    conn.execute('UPDATE review_correction_report_archive SET operation_id=? '
                 "WHERE operation_id='pending'", (operation_id,))
    # 回执里的 reports_archived 计数与归档表一致。
    row = conn.execute('SELECT * FROM review_correction_operations WHERE operation_id=?',
                       (operation_id,)).fetchone()
    return operation_id, receipt_payload(row)


# ---------------------------------------------------------------------------
# 清理（同步执行；无后台线程/worker；重启可重入）
# ---------------------------------------------------------------------------

def pending_cleanup(conn, operation_id: str) -> list[dict]:
    if not workflow.has_table(conn, 'review_correction_purge_queue'):
        return []
    return [dict(row) for row in conn.execute(
        '''SELECT * FROM review_correction_purge_queue WHERE operation_id=?
           AND state IN ('pending','failed') ORDER BY seq''', (operation_id,))]


def _contained_attachment(path: Path, *, owner_db) -> Path:
    """N-S1：附件清理目标必须解析后位于本任务目录内（同模块内自带口径）。

    ``fulltexts.path`` 是库内数据（自造/恶意导入行可控），直接 ``unlink`` 会
    删除任意本机文件。合法根取属主库所在目录＝任务目录；解析后越界一律拒绝。
    """
    root = Path(owner_db).resolve().parent
    resolved = Path(path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError('attachment_path_outside_task') from exc
    return resolved


def _cleanup_target(kind: str, target_id: str, *, history_path, owner_db) -> None:
    if kind == 'history_blob':
        history_id, file_index = target_id.split(':', 1)
        from coscreen import import_history
        path = Path(history_path)
        # D1-31：置空字节并打显式标记——下载端点据此返回 410（与「本来就
        # 上传了空文件」区分；上传层已拒空文件，标记是唯一可靠判据）。
        with closing(import_history._connect(path)) as conn, conn:
            conn.execute(
                "UPDATE import_files SET content=X'', archive_state='removed' "
                "WHERE import_id=? AND file_index=?",
                (history_id, int(file_index)))
    elif kind == 'attachment':
        # D1-38 / N-S1：目标解析后必须位于任务目录内；越界不删、抛错入队。
        path = _contained_attachment(Path(target_id), owner_db=owner_db)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    else:
        raise ValueError('unknown cleanup target kind')


def run_cleanup(conn, operation_id: str, *, history_path, owner_db) -> dict:
    """执行该命令的待办清理；返回 ``{status, targets, errors}``。

    先在一个事务里把队列行标成 done/failed（失败也持久化），再返回；
    业务更正绝不重做（D1-19）。
    """
    targets = pending_cleanup(conn, operation_id)
    if not targets:
        return {'status': 'completed', 'targets': [], 'errors': []}
    errors: list[str] = []
    done: list[str] = []
    stamp = now()
    # 永久清理的原件在动字节前再核一次引用：此刻仍有在用行的不删，如实记
    # 失败（重试端点用同一判据拒绝并列出在用数）。原件删除命令按文件显式
    # 选择，不走这道闸（D1-39）。
    row = conn.execute('SELECT kind FROM review_correction_operations WHERE operation_id=?',
                       (operation_id,)).fetchone()
    guarded = row is not None and row[0] == 'purge_withdrawn'
    for item in targets:
        in_use = 0
        if guarded and item['target_kind'] == 'history_blob':
            history_id, file_index = item['target_id'].split(':', 1)
            in_use = history_blob_in_use(conn, history_id, int(file_index))
        if in_use:
            detail = 'shared_original:%d' % in_use
            errors.append('%s:%s:%s' % (item['target_kind'], item['target_id'], detail))
            conn.execute(
                '''UPDATE review_correction_purge_queue SET state='failed',
                    attempts=attempts+1,last_error=?,updated_at=? WHERE seq=?''',
                (detail, stamp, item['seq']))
            continue
        try:
            _cleanup_target(item['target_kind'], item['target_id'],
                            history_path=history_path, owner_db=owner_db)
        except Exception as exc:  # noqa: BLE001 - 清理失败如实入队重试
            # D1-38：越界/不可清理的原因必须写进回执（ValueError 的文案就是
            # 原因码，如 attachment_path_outside_task）；其余异常至少记类型。
            detail = str(exc) if isinstance(exc, ValueError) and str(exc) else type(exc).__name__
            errors.append('%s:%s:%s' % (item['target_kind'], item['target_id'], detail))
            conn.execute(
                '''UPDATE review_correction_purge_queue SET state='failed',
                    attempts=attempts+1,last_error=?,updated_at=? WHERE seq=?''',
                (str(exc)[:500], stamp, item['seq']))
            continue
        conn.execute(
            '''UPDATE review_correction_purge_queue SET state='done',attempts=attempts+1,
                last_error='',updated_at=? WHERE seq=?''', (stamp, item['seq']))
        done.append(item['target_kind'] + ':' + item['target_id'])
        if item['target_kind'] == 'history_blob':
            history_id, file_index = item['target_id'].split(':', 1)
            conn.execute(
                '''UPDATE workflow_import_file_meta SET archive_state='removed'
                   WHERE archive_state='cleanup_pending'
                     AND batch_id IN (SELECT id FROM workflow_import_batches WHERE history_id=?)''',
                (history_id,))
    status = 'cleanup_failed' if errors else 'completed'
    conn.execute('''UPDATE review_correction_operations SET status=?,cleanup_json=?,
        updated_at=? WHERE operation_id=?''',
        (status, json.dumps({'targets': done + errors, 'errors': errors},
                            ensure_ascii=False), stamp, operation_id))
    return {'status': status, 'targets': done + errors, 'errors': errors}


def update_operation_cleanup(conn, operation_id: str, cleanup: dict) -> dict:
    row = _operation_row(conn, operation_id)
    return receipt_payload(row, cleanup=cleanup)


# ---------------------------------------------------------------------------
# 人工补录的暂存题录（仅供拆出命令使用）
# ---------------------------------------------------------------------------

def recovery_occurrence(conn, *, actor_id: str, report_id: str, title: str,
                        authors: str, year, item_type: str, doi, basis: str,
                        search_run_id=None, source_id: str | None = None) -> dict:
    """登记人工补录题录：独立 recovery 批次的 staged occurrence。

    它不写 ``articles``、不进有效识别与筛选；后续只能经 ``split_report``
    的 ``recovery_occurrence_id`` 启用。

    ``source_id``：这次补录明确选择的任务来源，写到补录行的三处来源位
    （批次文件行、来源行、occurrence）。不给时保持「未记录」（``UNASSIGNED``）
    ——这是一个真实的未知，不替用户猜。调用方须已按 ``/import`` 同一集合校验。
    """
    source_id = source_id or workflow.UNASSIGNED
    batch_id = 'recovery-' + uuid.uuid4().hex[:20]
    stamp = now()
    conn.execute(
        'INSERT INTO workflow_import_batches VALUES(?,?,?,?,?,?,?)',
        (batch_id, actor_id, batch_id, 'recovery', 0, 'staged', stamp))
    identity.upsert_batch_meta(conn, batch_id, search_run_id=search_run_id,
                               hold_for_replacement=False)
    conn.execute(
        'INSERT INTO workflow_import_files VALUES(?,?,?,?,?)',
        (batch_id, 0, 'recovery.ris', 'recovery', source_id))
    identity.upsert_file_meta(conn, batch_id, 0, search_run_id=search_run_id)
    payload = {'zotero_key': '', 'item_type': item_type, 'title': title,
               'authors': authors, 'journal': '', 'year': year, 'doi': doi,
               'abstract': '', 'url': '', 'source_format': 'recovery',
               'raw_json': {}, 'content_hash': '',
               'raw': {'_recovery_basis': basis or ''}}
    digest = hashlib.sha256(
        ('%s|%s|%s|%s' % (title, authors, year, doi or '')).encode('utf-8')
    ).hexdigest()
    record_id = uuid.uuid4().hex
    staged_key = 'recovery-' + uuid.uuid4().hex[:24]
    data = dict(payload)
    data['zotero_key'] = staged_key
    conn.execute(
        '''INSERT INTO workflow_source_records
           (id,source_id,digest,row_index,filename,original_json,article_json,
            incoming_key,staged_key,canonical_key,target_record_id,outcome,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,'recovery_occurrence',?)''',
        (record_id, source_id, digest, 1, 'recovery.ris',
         json.dumps(payload, ensure_ascii=False), json.dumps(data, ensure_ascii=False),
         staged_key, staged_key, stamp))
    conn.execute('INSERT INTO workflow_import_members VALUES(?,?,?)',
                 (batch_id, record_id, 0))
    occurrence_id = identity.ensure_occurrence(
        conn, batch_id=batch_id, file_index=0, record_id=record_id, row_index=1,
        source_id=source_id, search_run_id=search_run_id,
        disposition='awaiting_identity_review', reason='recovery_occurrence',
        legacy_outcome='recovery_occurrence')
    identity.write_event(conn, action='recovery_occurrence', occurrence_id=occurrence_id,
                         batch_id=batch_id, record_id=record_id,
                         identity_token='report:' + report_id,
                         reason_codes=['recovery_occurrence'], actor_id=actor_id)
    return {'occurrence_id': occurrence_id, 'batch_id': batch_id,
            'record_id': record_id}

