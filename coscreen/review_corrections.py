"""导入更正命令（IRL-1 B2）：预览、提交、收据与六类命令的纯执行层。

本模块拥有 ``workflow_migrations`` **版本 14** 的表，不复制导入身份判定逻辑：

* ``review_correction_previews`` / ``review_correction_preview_details``：
  短时预览（命令已规范化、绑定 ``context_version`` 与有效期），无业务状态写入。
* ``review_correction_operations``：命令收据、幂等键（同主体、同任务、同键
  只认同一规范请求）与恢复所需快照（``restore_json``）。
* ``review_correction_purge_queue``：文件清理待办（**无后台线程**；提交后同步
  执行，失败由重试端点按同一 operation_id 重做清理，重启可重入）。
* ``review_correction_report_archive``：撤回最后来源且选择归档时的报告活动
  投影标记（活动队列据此排除；历史读仍可见）。

命令：``withdraw``、``replace``、``restore``、``split_report``、
``purge_original``、``purge_withdrawn``。归组与综合联动命令属 B3。

错误一律用本模块自己的 ``detail.code``（契约 §2 错误表），不改旧端点形状。
SQL 文本恒为字面量常量；可选条件用 ``? IS NULL OR col=?`` 短路，不做拼接。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from coscreen import review_identity as identity
from coscreen import review_imports as store
from coscreen import review_workflow as workflow
from coscreen.models import Article

#: 本模块拥有的迁移版本（全仓唯一；14 属本阶段，其余号段不占用）。
CORRECTIONS_VERSION = 14
VERSIONS = (CORRECTIONS_VERSION,)

#: 本阶段实现的六类命令（B3 的归组/综合命令不在此列）。
KINDS = ('withdraw', 'replace', 'restore', 'split_report',
         'purge_original', 'purge_withdrawn')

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
}

#: 工作载荷计数表：``(表名, 键列, 对象种类)``。每张表的 SQL 为字面量常量。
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


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
        if version == CORRECTIONS_VERSION:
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


#: 预览/提交失效摘要要覆盖的每个工作存储（D1-34）：表名 → ``(count_sql,max_sql)``。
#: 覆盖 ``work_counts`` 计数的全部工作存储 + 预览效果依赖的存储。SQL 文本恒为
#: 字面量常量（扫描闸门要求）；没有时间列的表用 ``MAX(rowid)`` 捕捉增删改写。
_DIGEST_SQL = (
    ('decisions',
     'SELECT COUNT(*) FROM decisions', 'SELECT MAX(updated_at) FROM decisions'),
    ('stage2_decisions',
     'SELECT COUNT(*) FROM stage2_decisions', 'SELECT MAX(updated_at) FROM stage2_decisions'),
    ('highlights',
     'SELECT COUNT(*) FROM highlights', 'SELECT MAX(created_at) FROM highlights'),
    ('fulltexts',
     'SELECT COUNT(*) FROM fulltexts', 'SELECT MAX(added_at) FROM fulltexts'),
    ('coding_values',
     'SELECT COUNT(*) FROM coding_values', 'SELECT MAX(updated_at) FROM coding_values'),
    ('coding_notes',
     'SELECT COUNT(*) FROM coding_notes', 'SELECT MAX(updated_at) FROM coding_notes'),
    ('review_reports',
     'SELECT COUNT(*) FROM review_reports', 'SELECT MAX(study_id) FROM review_reports'),
    ('review_effects',
     'SELECT COUNT(*) FROM review_effects', 'SELECT MAX(result_id) FROM review_effects'),
    ('review_rob',
     'SELECT COUNT(*) FROM review_rob', 'SELECT MAX(updated_at) FROM review_rob'),
    ('review_dta_results',
     'SELECT COUNT(*) FROM review_dta_results',
     'SELECT MAX(study_id) FROM review_dta_results'),
    ('review_qual_findings',
     'SELECT COUNT(*) FROM review_qual_findings',
     'SELECT MAX(created_at) FROM review_qual_findings'),
    ('analysis_runs',
     'SELECT COUNT(*) FROM analysis_runs', 'SELECT MAX(created_at) FROM analysis_runs'),
    ('title_duplicate_reviews',
     'SELECT COUNT(*) FROM title_duplicate_reviews',
     'SELECT MAX(updated_at) FROM title_duplicate_reviews'),
    ('title_duplicate_members',
     'SELECT COUNT(*) FROM title_duplicate_members',
     'SELECT MAX(rowid) FROM title_duplicate_members'),
)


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
                    count = conn.execute(count_sql).fetchone()[0]
                    latest = conn.execute(max_sql).fetchone()[0]
                    chunk.append('%s:%s/%s' % (table, count, latest or ''))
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
    """
    excluded = {str(key) for key in exclude_keys} if exclude_keys else set()
    from coscreen import db as db_mod
    if not excluded:
        return db_mod.get_progress(db_path)
    counts = {"include": 0, "exclude": 0, "maybe": 0}
    with closing(db_mod._connect(db_path)) as conn:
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

def work_counts(conn: sqlite3.Connection, key: str) -> dict:
    """报告上的业务载荷计数（表不存在时为 0）。"""
    counts: dict[str, int] = {}
    for table, column, kind in _WORK_SOURCES:
        if not workflow.has_table(conn, table):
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
        else:
            n = conn.execute('SELECT COUNT(*) FROM review_qual_findings WHERE source_key=?', (key,)).fetchone()[0]
        counts[kind] = counts.get(kind, 0) + int(n)
    if workflow.has_table(conn, 'analysis_runs'):
        counts['analysis_run'] = int(conn.execute(
            'SELECT COUNT(*) FROM analysis_runs WHERE input_snapshot_json LIKE ?',
            ('%' + key + '%',)).fetchone()[0])
    return counts


def _counts_sum(counts: dict) -> int:
    return sum(int(v or 0) for v in counts.values())


def has_work(conn: sqlite3.Connection, key: str) -> bool:
    return _counts_sum(work_counts(conn, key)) > 0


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
               'report_id'}
    extra = set(scope) - allowed
    if extra:
        raise CommandError(422, 'invalid_command',
                           {'field': 'scope', 'unknown': sorted(extra)})
    chosen = [name for name in ('batch_id', 'file_ids', 'occurrence_ids',
                                'operation_id', 'report_id') if name in scope]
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
            if not isinstance(occurrences, list) or not occurrences:
                raise CommandError(422, 'invalid_command',
                                   {'field': 'occurrence_ids'})
            if len(occurrences) > MAX_SCOPE:
                raise CommandError(413, 'scope_too_large',
                                   {'limit': MAX_SCOPE, 'count': len(occurrences)})
        assignments = options.get('assignments', [])
        if not isinstance(assignments, list):
            raise CommandError(422, 'invalid_command', {'field': 'assignments'})
        for item in assignments:
            if not isinstance(item, dict) or set(item) - {'object_kind', 'object_id', 'action'}:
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


def _stage_of(occurrence: dict, report_key: str | None, conn) -> str:
    """实际处置阶段：未识别 / 已识别未筛选 / 已筛选。"""
    if report_key is None:
        return 'not_identified'
    if occurrence['disposition'] in ('staged', 'awaiting_identity_review',
                                     'confirmed_duplicate', 'withdrawn',
                                     'purged'):
        # 仍在暂存、待核、仅作重复来源或已经更正撤回：撤回它只修订识别范围
        # （P02 口径）。D1-29：已撤回的行已离开识别，再次纳入范围时按未识别计。
        return 'not_identified'
    if has_work(conn, report_key):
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
                      history_path) -> dict:
    occurrences = scope['occurrences']
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    reports = scope['reports']
    chosen = resolution_options.get('count_disposition')
    stage_counts: dict[str, int] = {}
    per_occurrence_stage: dict[str, str] = {}
    for row in occurrences:
        key = None
        try:
            key = _report_of(conn, row['record_id'])
        except (ValueError, KeyError):
            key = None
        stage = _stage_of(row, key, conn)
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
    for key, data in sorted(reports.items()):
        work = work_counts(conn, key)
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
        remaining = _remaining_reports(conn, {row['occurrence_id'] for row in scope['occurrences']})
        last_source = key not in remaining
        if not last_source:
            counts['reports_retained'] += 1
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'keep', 'label': ''})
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
        else:
            counts['reports_archived'] += 1
            counts['active_queue_removed'] += 1
            effects.append({'object_kind': 'report', 'object_id': key,
                            'effect': 'archive', 'label': ''})
    counts['purge_bytes'] = 0
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues, 'metric_changes': [], 'can_commit': not any(
                issue['severity'] == 'block' for issue in issues),
            'stage_counts': stage_counts, 'per_occurrence_stage': per_occurrence_stage,
            'requested_disposition': requested}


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


def _preview_replace(conn, command, scope, options, task_dir, history_path) -> dict:
    plan = _preview_withdraw(conn, command, scope, options, task_dir, history_path)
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


def _preview_restore(conn, command, options, task_dir, history_path) -> dict:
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
    for item in occurrences:
        row = conn.execute(
            'SELECT disposition FROM workflow_import_occurrences WHERE occurrence_id=?',
            (item['occurrence_id'],)).fetchone()
        if row is None:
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
            counts['restorable'] += 1
            counts['occurrences'] += 1
            effects.append({'object_kind': 'occurrence',
                            'object_id': item['occurrence_id'],
                            'effect': 'restore', 'label': ''})
    for report_id in restore.get('archived_reports', []):
        counts['reports_restored'] += 1
        effects.append({'object_kind': 'report', 'object_id': report_id,
                        'effect': 'restore', 'label': ''})
    counts['files'] = len({(item['batch_id'], item['file_index'])
                           for item in occurrences})
    if counts['restorable'] == 0 and counts['reports_restored'] == 0:
        issues.append(_issue('restore_conflict', 'block', operation_id=operation['operation_id']))
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues, 'metric_changes': [],
            'can_commit': not any(issue['severity'] == 'block' for issue in issues),
            'scope_batches': sorted({item['batch_id'] for item in occurrences}),
            'restore': restore}


def _split_candidates(conn, report_id: str, options: dict) -> list[dict]:
    recovery = options.get('recovery_occurrence_id')
    if recovery:
        row = conn.execute(
            'SELECT * FROM workflow_import_occurrences WHERE occurrence_id=?',
            (recovery,)).fetchone()
        if row is None:
            raise CommandError(404, 'not_found', {'recovery_occurrence_id': recovery})
        return [dict(row)]
    occurrences = options.get('occurrence_ids') or []
    if len(occurrences) > MAX_SCOPE:
        raise CommandError(413, 'scope_too_large',
                           {'limit': MAX_SCOPE, 'count': len(occurrences)})
    found = []
    for occurrence_id in occurrences:
        row = conn.execute(
            'SELECT * FROM workflow_import_occurrences WHERE occurrence_id=?',
            (occurrence_id,)).fetchone()
        if row is None:
            raise CommandError(404, 'not_found', {'occurrence_id': occurrence_id})
        key = _report_of(conn, row['record_id'])
        if key != report_id:
            raise CommandError(422, 'invalid_command',
                               {'field': 'occurrence_ids',
                                'occurrence_id': occurrence_id,
                                'reason': 'not_in_report'})
        found.append(dict(row))
    return found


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


def _validate_assignments(conn, report_id: str, options: dict) -> dict[str, dict]:
    """预览阶段逐项校验 assignments 归属（D1-30）；返回 object_id → 行。

    只接受服务端为该报告列出的可移动对象（逐对象 id）。任何越界/不存在的
    对象在预览即 422，绝不进入提交（否则可把别的报告的工作搬走）。
    """
    resolved: dict[str, dict] = {}
    for item in options.get('assignments', []) or []:
        if _MOVABLE.get(item.get('object_kind')) is None:
            # 不可移动的对象种类由既有 assignment_not_movable 处理。
            continue
        for row in _assignment_rows(conn, report_id, item):
            resolved[str(item['object_id'])] = item
    return resolved


def _preview_split(conn, command, options, task_dir, history_path) -> dict:
    report_id = command['scope']['report_id']
    row = conn.execute('SELECT * FROM articles WHERE zotero_key=?',
                       (report_id,)).fetchone()
    if row is None:
        raise CommandError(404, 'not_found', {'report_id': report_id})
    candidates = _split_candidates(conn, report_id, options)
    issues: list[dict] = []
    effects: list[dict] = []
    details: list[dict] = []
    work = work_counts(conn, report_id)
    # D1-30：预览即逐项校验可移动对象归属（越界 → 422）。
    _validate_assignments(conn, report_id, options)
    assignments = {item['object_id']: item for item in options.get('assignments', [])}
    for kind, number in sorted(work.items()):
        if number:
            details.append({'object_kind': kind, 'object_id': report_id,
                            'effect': 'review_required', 'label': ''})
    for item in options.get('assignments', []):
        table = _MOVABLE.get(item['object_kind'])
        if item['action'] == 'move_to_split' and table is None:
            issues.append(_issue('assignment_not_movable', 'block',
                                 object_kind=item['object_kind'],
                                 object_id=item['object_id']))
        elif item['action'] == 'move_to_split':
            effects.append({'object_kind': item['object_kind'],
                            'object_id': item['object_id'],
                            'effect': 'move', 'label': ''})
        elif item['action'] == 'keep_original':
            effects.append({'object_kind': item['object_kind'],
                            'object_id': item['object_id'],
                            'effect': 'keep', 'label': ''})
        else:
            effects.append({'object_kind': item['object_kind'],
                            'object_id': item['object_id'],
                            'effect': 'requires_review', 'label': ''})
    counts = {'occurrences': len(candidates), 'split_reports': 1,
              'assignments_moved': sum(1 for item in assignments.values()
                                       if item['action'] == 'move_to_split'),
              'assignments_review_required': _counts_sum(work) - sum(
                  1 for item in assignments.values()
                  if item['action'] in ('move_to_split', 'keep_original')),
              'decisions': work.get('decision', 0),
              'attachments': work.get('attachment', 0),
              'annotations': work.get('annotation', 0),
              'coding_values': work.get('coding_value', 0),
              'studies': work.get('study_link', 0)}
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues, 'metric_changes': [],
            'can_commit': not any(issue['severity'] == 'block' for issue in issues),
            'candidates': candidates}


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
              'purge_bytes': 0, 'reports_removed': 0, 'attachments_removed': 0}
    files = _resolve_scope_files(conn, command['scope'])
    counts['files'] = len(files)
    blocked_reports = 0
    for key, data in sorted(scope['reports'].items()):
        work = work_counts(conn, key)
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
    for batch_id, file_index, file_id in files:
        size = 0
        refs = _history_refs(conn, batch_id, file_index)
        if refs:
            size = _payload_bytes(history_path, refs[0], file_index)
        counts['purge_bytes'] += size
        effects.append({'object_kind': 'file', 'object_id': file_id,
                        'effect': 'remove_payload', 'label': ''})
    can_commit = (not not_withdrawn and blocked_reports == 0)
    return {'counts': counts, 'effects': effects, 'details': details,
            'issues': issues, 'metric_changes': [], 'can_commit': can_commit,
            'scope_occurrences': occurrences,
            'scope_batches': scope['batch_ids'],
            'scope_reports': sorted(scope['reports'])}


def plan(conn, command: dict, *, task_dir, history_path) -> dict:
    """计算预览（无业务状态写入）；返回契约 §2 的预览载荷片段。"""
    kind = command['kind']
    options = command['options']
    if kind == 'restore':
        result = _preview_restore(conn, command, options, task_dir, history_path)
    elif kind == 'split_report':
        result = _preview_split(conn, command, options, task_dir, history_path)
    elif kind == 'purge_original':
        result = _preview_purge_original(conn, command, options, task_dir, history_path)
    elif kind == 'purge_withdrawn':
        result = _preview_purge_withdrawn(conn, command, options, task_dir, history_path)
    else:
        scope = resolve_scope(conn, command)
        result = (_preview_replace if kind == 'replace' else _preview_withdraw)(
            conn, command, scope, options, task_dir, history_path)
        result['scope_occurrences'] = scope['occurrences']
        result['scope_batches'] = scope['batch_ids']
        result['scope_reports'] = sorted(scope['reports'])
    result.setdefault('details', [])
    return result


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


def receipt_payload(row, *, cleanup: dict | None = None) -> dict:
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
    cleanup = cleanup if cleanup is not None else json.loads(row['cleanup_json'] or '{}')
    if cleanup.get('targets'):
        data['cleanup_targets'] = cleanup['targets']
    return data


def _insert_operation(conn, *, operation_id: str, task_id: str, actor_id: str,
                      kind: str, idempotency_key: str, request_sha256: str,
                      context: str, counts: dict, batch_ids, created_reports,
                      created_studies, invalidate, issues, review_required: bool,
                      restore_available: bool, restore: dict) -> str:
    stamp = now()
    conn.execute(
        '''INSERT INTO review_correction_operations(
            operation_id,task_id,actor_id,kind,status,idempotency_key,request_sha256,
            context_version,counts_json,affected_batch_ids_json,created_report_ids_json,
            created_study_ids_json,invalidate_json,issues_json,review_required,
            restore_available,restore_json,cleanup_json,created_at,updated_at)
           VALUES(?,?,?,?,'completed',?,?,?,?,?,?,?,?,?,?,?,?,'{}',?,?)''',
        (operation_id, task_id, actor_id, kind, idempotency_key, request_sha256,
         context, json.dumps(counts, ensure_ascii=False),
         json.dumps(sorted(batch_ids), ensure_ascii=False),
         json.dumps(created_reports, ensure_ascii=False),
         json.dumps(created_studies, ensure_ascii=False),
         json.dumps(list(invalidate), ensure_ascii=False),
         json.dumps(issues, ensure_ascii=False), int(bool(review_required)),
         int(bool(restore_available)),
         json.dumps(restore, ensure_ascii=False), stamp, stamp))
    return operation_id


def _archive(conn, report_id: str, operation_id: str, basis: str) -> None:
    conn.execute(
        '''INSERT INTO review_correction_report_archive(report_id,operation_id,basis,archived_at)
           VALUES(?,?,?,?) ON CONFLICT(report_id) DO UPDATE SET
           operation_id=excluded.operation_id,basis=excluded.basis,
           archived_at=excluded.archived_at''',
        (report_id, operation_id, basis or '', now()))


def _unarchive(conn, report_id: str) -> None:
    conn.execute('DELETE FROM review_correction_report_archive WHERE report_id=?', (report_id,))


def _execute_withdraw(conn, plan_data, options, actor_id: str) -> dict:
    occurrences = plan_data.get('scope_occurrences') or []
    chosen = options.get('count_disposition')
    resolutions = {item['report_id']: item
                   for item in options.get('report_resolutions', [])}
    restore = {'occurrences': [], 'archived_reports': []}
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
    for key in sorted(plan_data.get('scope_reports') or []):
        work = work_counts(conn, key)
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
    return {'counts': counts, 'restore': restore,
            'created_reports': [], 'created_studies': [],
            'review_required': bool(counts['decisions'] or counts['annotations']
                                    or counts['coding_values'] or counts['studies']
                                    or counts['analysis_runs'])}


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
    counts = {'occurrences': 0, 'reports_restored': 0, 'unrestorable': 0}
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
    for report_id in restore.get('archived_reports', []):
        _unarchive(conn, report_id)
        counts['reports_restored'] += 1
    return {'counts': counts, 'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [], 'created_studies': [],
            'review_required': False, 'restored_occurrence_ids': restored_ids}


def _split_payload(conn, occurrence: dict) -> dict:
    row = conn.execute('SELECT article_json FROM workflow_source_records WHERE id=?',
                       (occurrence['record_id'],)).fetchone()
    if row is None:
        raise CommandError(409, 'dependencies_changed',
                           {'occurrence_id': occurrence['occurrence_id']})
    try:
        return json.loads(row[0])
    except (TypeError, ValueError) as exc:
        raise CommandError(409, 'dependencies_changed',
                           {'occurrence_id': occurrence['occurrence_id']}) from exc


def _execute_split(conn, plan_data, options, actor_id: str, owner_db) -> dict:
    from coscreen import db as db_mod
    candidates = plan_data.get('candidates') or []
    if not candidates:
        raise CommandError(409, 'dependencies_changed', {'reason': 'no_candidates'})
    new_key = 'split-' + uuid.uuid4().hex[:24]
    payload = _split_payload(conn, candidates[0])
    payload['zotero_key'] = new_key
    payload.setdefault('raw', {})
    payload['raw']['_split_from'] = plan_data.get('report_id') or ''
    article = Article.from_dict({
        field: payload.get(field) for field in
        ('zotero_key', 'item_type', 'title', 'authors', 'journal', 'year',
         'doi', 'abstract', 'url', 'source_format', 'raw_json', 'content_hash')
    } | {'raw': payload.get('raw')})
    db_mod.upsert_articles(Path(owner_db), [article], [], conn=conn,
                           preserve_existing=True)
    for occurrence in candidates:
        conn.execute('''UPDATE workflow_source_records SET canonical_key=?,target_record_id=NULL,
            outcome='split_report',state='active' WHERE id=?''',
            (new_key, occurrence['record_id']))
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
    report_id = plan_data.get('report_id') or ''
    assignments = {item['object_id']: item for item in options.get('assignments', [])}
    for object_id, item in assignments.items():
        if item['action'] != 'move_to_split':
            continue
        table_name = _MOVABLE.get(item['object_kind'])
        if table_name is None:
            continue
        # D1-30：提交时再校验一次归属（同一别名行按**逐对象 id** 改写，绝不
        # 按报告键整表搬移；预览与提交读取同一事实并在事务内复核）。
        _assignment_rows(conn, report_id, item)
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
        moved[item['object_kind']] += 1
    return {'counts': {'occurrences': len(candidates), 'split_reports': 1,
                       'assignments_moved': sum(moved.values()),
                       'decisions': moved['decision'] + moved['fulltext_decision'],
                       'attachments': moved['attachment'],
                       'annotations': moved['annotation'],
                       'coding_values': moved['coding_value'] + moved['coding_note'],
                       'studies': 0},
            'restore': {'occurrences': [], 'archived_reports': []},
            'created_reports': [new_key], 'created_studies': [],
            'review_required': True}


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


def _execute_purge_withdrawn(conn, plan_data, command, options, owner_db,
                             history_path, operation_id: str, actor_id: str) -> dict:
    occurrences = plan_data.get('scope_occurrences') or []
    keys = sorted(plan_data.get('scope_reports') or [])
    removed_reports = []
    blocked = []
    for key in keys:
        if _counts_sum(work_counts(conn, key)):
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
        conn.execute('DELETE FROM articles WHERE zotero_key=?', (key,))
        removed_reports.append(key)
        pdf = _attachment_path(conn, key)
        if pdf and options.get('include_unreferenced_attachments'):
            _queue_cleanup(conn, operation_id, 'attachment', pdf)
    files = _resolve_scope_files(conn, command['scope'])
    freed = 0
    for batch_id, file_index, file_id in files:
        refs = _history_refs(conn, batch_id, file_index)
        if refs is None:
            continue
        history_id, digest = refs
        # D1-39：同摘要的其他行各持一份独立 BLOB，不阻断清理。
        freed += _payload_bytes(history_path, history_id, file_index)
        conn.execute(
            '''UPDATE workflow_import_file_meta SET archive_state='cleanup_pending'
               WHERE batch_id=? AND file_index=?''', (batch_id, file_index))
        _queue_cleanup(conn, operation_id, 'history_blob',
                       '%s:%s' % (history_id, file_index))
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
        conn.execute('DELETE FROM workflow_source_records WHERE id=?', (record_id,))
    counts = {'files': len(files), 'occurrences': len(occurrences),
              'reports_removed': len(removed_reports),
              'purge_blocked': len(blocked),
              'purge_bytes': freed}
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
    else:
        result = _execute_withdraw(conn, plan_data, options, actor_id)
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
        invalidate=invalidate, issues=[],
        review_required=bool(result.get('review_required')),
        restore_available=restore_available, restore=restore)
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
    for item in targets:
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
                        search_run_id=None) -> dict:
    """登记人工补录题录：独立 recovery 批次的 staged occurrence。

    它不写 ``articles``、不进有效识别与筛选；后续只能经 ``split_report``
    的 ``recovery_occurrence_id`` 启用。
    """
    batch_id = 'recovery-' + uuid.uuid4().hex[:20]
    stamp = now()
    conn.execute(
        'INSERT INTO workflow_import_batches VALUES(?,?,?,?,?,?,?)',
        (batch_id, actor_id, batch_id, 'recovery', 0, 'staged', stamp))
    identity.upsert_batch_meta(conn, batch_id, search_run_id=search_run_id,
                               hold_for_replacement=False)
    conn.execute(
        'INSERT INTO workflow_import_files VALUES(?,?,?,?,?)',
        (batch_id, 0, 'recovery.ris', 'recovery', workflow.UNASSIGNED))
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
        (record_id, workflow.UNASSIGNED, digest, 1, 'recovery.ris',
         json.dumps(payload, ensure_ascii=False), json.dumps(data, ensure_ascii=False),
         staged_key, staged_key, stamp))
    conn.execute('INSERT INTO workflow_import_members VALUES(?,?,?)',
                 (batch_id, record_id, 0))
    occurrence_id = identity.ensure_occurrence(
        conn, batch_id=batch_id, file_index=0, record_id=record_id, row_index=1,
        source_id=workflow.UNASSIGNED, search_run_id=search_run_id,
        disposition='awaiting_identity_review', reason='recovery_occurrence',
        legacy_outcome='recovery_occurrence')
    identity.write_event(conn, action='recovery_occurrence', occurrence_id=occurrence_id,
                         batch_id=batch_id, record_id=record_id,
                         identity_token='report:' + report_id,
                         reason_codes=['recovery_occurrence'], actor_id=actor_id)
    return {'occurrence_id': occurrence_id, 'batch_id': batch_id,
            'record_id': record_id}

