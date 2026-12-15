"""Owner-authoritative source provenance and protected import staging.

All mutations accept the caller's transaction; the API holds the workflow lock.
Source rows never stand in for active articles. Original upload payloads are
immutable; the staged ``article_json`` payload is the reviewable working copy and
may be completed by duplicate merge fill (field-level, trail-logged).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from coscreen import db as articles_db, review_workflow as workflow
from coscreen import runtime_switches
from coscreen import source_record_format
from coscreen.dedup import (
    _PATTERN_DOI_MARKER, _identity_doi, _key_merge_confirmed, _norm_doi, _norm_title,
    find_duplicates, is_journal_pattern_doi,
)
from coscreen.models import Article

#: 迁移版本号在所有写 workflow_migrations 的模块之间必须**全局唯一**（共用同一
#: 张表）。已占用：1 workflow、2 本模块（G5 之前）、3 import_review_undo、
#: 4/5 import_sources、6 screening_rounds、7 coding_evidence、8 binary_reset。
#: G5 的字段留痕表取 9——绝不能复用 3（曾误用，遗留库会因 3 已存在而早退、
#: 永不建新表，首次确认重复即 500）。
#: IRL-1（2026-11-23）新增：10 workflow_import_occurrences（occurrence 模型）、
#: 11 身份候选列 + workflow_import_identity_events、13 provenance 回填；
#: 皆由 ``coscreen.review_identity`` 拥有，本模块的 migrate 在同一
#: BEGIN IMMEDIATE 序列里按序应用。B2 追加 14（更正命令收据/预览/清理队列），
#: 由 ``coscreen.review_corrections`` 拥有、同链应用。B4a 追加 16（PRISMA
#: 冻结快照）、B4b-1 追加 18（任务包导出记录），各由自己的模块拥有、同链应用。
MIGRATION_VERSION = 9
METADATA_FIELDS = ('item_type', 'title', 'authors', 'journal', 'year', 'doi', 'abstract', 'url')
_SCHEMA = '''
CREATE TABLE IF NOT EXISTS workflow_import_state(singleton INTEGER PRIMARY KEY CHECK(singleton=1), researched INTEGER NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO workflow_import_state VALUES(1,0);
CREATE TABLE IF NOT EXISTS workflow_import_batches(
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, history_id TEXT NOT NULL, import_type TEXT NOT NULL,
 protected INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflow_import_files(
 batch_id TEXT NOT NULL REFERENCES workflow_import_batches(id), file_index INTEGER NOT NULL,
 filename TEXT NOT NULL, digest TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES workflow_sources(id),
 PRIMARY KEY(batch_id,file_index));
CREATE TABLE IF NOT EXISTS workflow_source_records(
 id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES workflow_sources(id), digest TEXT NOT NULL,
 row_index INTEGER NOT NULL, filename TEXT NOT NULL, original_json TEXT NOT NULL, article_json TEXT NOT NULL,
 incoming_key TEXT NOT NULL, staged_key TEXT NOT NULL, canonical_key TEXT,
 target_record_id TEXT REFERENCES workflow_source_records(id), outcome TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'staged', created_at TEXT NOT NULL,
 UNIQUE(source_id,digest,row_index));
CREATE INDEX IF NOT EXISTS workflow_records_key ON workflow_source_records(canonical_key,state);
CREATE TABLE IF NOT EXISTS workflow_import_members(
 batch_id TEXT NOT NULL REFERENCES workflow_import_batches(id), record_id TEXT NOT NULL REFERENCES workflow_source_records(id),
 file_index INTEGER NOT NULL, PRIMARY KEY(batch_id,record_id,file_index));
CREATE TABLE IF NOT EXISTS workflow_import_metadata(
 record_id TEXT PRIMARY KEY REFERENCES workflow_source_records(id), canonical_key TEXT NOT NULL,
 before_json TEXT NOT NULL, incoming_json TEXT NOT NULL, action TEXT, accepted_json TEXT,
 decided_by TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS workflow_import_candidates(
 id TEXT PRIMARY KEY, signature TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 keeper_key TEXT, keeper_record_id TEXT, decided_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflow_import_candidate_members(
 candidate_id TEXT NOT NULL REFERENCES workflow_import_candidates(id), ref_type TEXT NOT NULL,
 ref_id TEXT NOT NULL, PRIMARY KEY(candidate_id,ref_type,ref_id));
CREATE INDEX IF NOT EXISTS workflow_candidate_record ON workflow_import_candidate_members(ref_type,ref_id);
CREATE TABLE IF NOT EXISTS workflow_metadata_acceptances(
 zotero_key TEXT PRIMARY KEY, revision INTEGER NOT NULL, metadata_json TEXT NOT NULL,
 record_id TEXT NOT NULL REFERENCES workflow_source_records(id));
CREATE TABLE IF NOT EXISTS workflow_metadata_applied(
 owner_identity TEXT NOT NULL, zotero_key TEXT NOT NULL, revision INTEGER NOT NULL,
 PRIMARY KEY(owner_identity,zotero_key));
CREATE TABLE IF NOT EXISTS workflow_import_field_merges(
 id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
 keeper_kind TEXT NOT NULL, keeper_ref TEXT NOT NULL, field TEXT NOT NULL,
 before_value TEXT, after_value TEXT, source_record_id TEXT,
 decision_source TEXT NOT NULL, applied INTEGER NOT NULL DEFAULT 1,
 conflict INTEGER NOT NULL DEFAULT 0, ai_suggestion_id TEXT,
 actor_id TEXT NOT NULL, created_at TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS workflow_field_merges_candidate ON workflow_import_field_merges(candidate_id,undone);
'''


# ---------------------------------------------------------------------------
# 合并质量（2.1.5 G5）：空值/占位串、完整度、通用与过短标题
#
# 单一事实源：判据（bulk eligibility）、建议保留者（suggested_keeper）与只补空
# 都只读这里的定义。任何一处改动必须同步契约
# （frontend_contract_2.1.5-g5-merge-rules.md）。
# ---------------------------------------------------------------------------

#: 保守占位串（NFKC + casefold + strip 后逐字比对）。命中即按「空」处理：
#: 只补空不会把占位串当成真实值，也不会把真实值覆盖成占位串。
BLANK_PLACEHOLDERS = frozenset({
    '[no abstract available]', '[no abstract]', '[abstract not available]',
    'no abstract available', 'n.d.', 'n.d', 'none', 'null', 'n/a', 'na',
    '-', '--', '—', '…',
})

#: 完整度字典序（规则②）：身份 DOI 有无 > 摘要 > 期刊 > 年份 > 作者 > 标题。
COMPLETENESS_FIELDS = ('doi', 'abstract', 'journal', 'year', 'authors', 'title')
COMPLETENESS_REASONS = ('has_doi', 'has_abstract', 'has_journal', 'has_year',
                        'has_authors', 'has_title')

#: 通用标题（英文，规范化后整串相等）；前缀项按规范化前缀匹配。
GENERIC_TITLE_EN = (
    'editorial', 'introduction', 'preface', 'foreword', 'erratum', 'corrigendum',
    'correction', 'retraction', 'book review', 'review', 'commentary', 'comment',
    'letter', 'reply', 'response', 'announcement', 'obituary', 'index', 'contents',
)
GENERIC_TITLE_PREFIXES_EN = (
    'introduction to the special issue', 'guest editorial', "editor's note",
)
#: 通用标题（中文，规范化后整串相等）。
GENERIC_TITLE_ZH = ('编者按', '卷首语', '前言', '导言', '书评', '勘误', '更正', '启事', '目录')

_CJK_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')


def _fold(value) -> str:
    if value is None:
        return ''
    return unicodedata.normalize('NFKC', str(value)).strip().casefold()


def is_blank(value) -> bool:
    """字段是否按「空」处理：NULL、空串、仅空白、以及保守占位串。"""
    text = _fold(value)
    return not text or text in BLANK_PLACEHOLDERS


def normalize_title(value) -> str:
    """题名规范化（与 identity_key 的题名段同一算法）：NFKC → casefold →
    标点/符号折叠为空格 → 压缩空白。"""
    text = unicodedata.normalize('NFKC', str(value or '')).casefold()
    text = ''.join(' ' if unicodedata.category(ch).startswith(('P', 'S')) else ch
                   for ch in text)
    return ' '.join(text.split())


_GENERIC_EXACT = frozenset(
    normalize_title(title) for title in GENERIC_TITLE_EN + GENERIC_TITLE_ZH)
_GENERIC_PREFIXES = tuple(
    normalize_title(title) for title in GENERIC_TITLE_PREFIXES_EN)


def is_generic_title(normalized_title: str) -> bool:
    """通用标题：规范化后整串命中清单，或以三个前缀之一开头。"""
    return (normalized_title in _GENERIC_EXACT
            or any(normalized_title.startswith(prefix) for prefix in _GENERIC_PREFIXES))


def is_short_title(normalized_title: str) -> bool:
    """规范化后过短：含 CJK 时按字数（< 6 字），否则按词数（< 4 词）。"""
    cjk = len(_CJK_RE.findall(normalized_title))
    if cjk:
        return cjk < 6
    return len(normalized_title.split()) < 4


def completeness(article: dict) -> tuple[int, ...]:
    """规则②完整度分（字典序比较，越大越完整）。"""
    article = article or {}
    scores = []
    for field in COMPLETENESS_FIELDS:
        if field == 'doi':
            scores.append(1 if _identity_doi(article.get('doi') or '') else 0)
        else:
            scores.append(0 if is_blank(article.get(field)) else 1)
    return tuple(scores)


def completeness_reasons(article: dict) -> list[str]:
    return [key for key, present in zip(COMPLETENESS_REASONS, completeness(article))
            if present]


class MergeError(ValueError):
    """带结构化 message_key 的合并/元数据错误（API 层译成 JSON 详情）。"""

    def __init__(self, message: str, message_key: str, *, params: dict | None = None,
                 status: int = 409):
        super().__init__(message)
        self.message_key = message_key
        self.params = dict(params or {})
        self.status = status



def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class StorageUnavailable(sqlite3.DatabaseError):
    """S1 函数体站点收口标记：坏库/不可读（sqlite3.DatabaseError 族）。

    本模块 ``migrate``/``has_research`` 的裸 sqlite 站点（原 197/198/222 行）
    改抛本标记；它是 ``sqlite3.DatabaseError`` 的**子类**，因此链外既有调用方
    （binary_reset_api:81 ``except Exception`` 降级、import_ai_assist_api:1178
    ``except (sqlite3.Error, OSError)``、shared_corpus.py:99 与
    review_workflow_api 裸调 500、review_workflow_api:2488
    ``except sqlite3.DatabaseError``）处理行为零漂移。仅导入评审链
    （custom_backend/review_imports_api）把本标记连同裸 DatabaseError 一并译成
    typed 503（storage_unavailable 信封）。
    """


def migrate(db: str | Path) -> None:
    try:
        workflow.migrate(db)
        # IRL-1 B1：版本 10/11/13 的建表与回填与 v9 同处一条有序迁移链。
        # 独立判定（不依赖 v9 是否已存在），真实旧库先写可验证备份。
        from coscreen import review_identity as identity
        missing = identity.missing_versions(db)
        if missing:
            identity.prepare_backups(db, missing)
        # IRL-1 B2：版本 14 的更正命令表由 ``review_corrections`` 拥有，同样
        # 挂在同一条有序迁移链上（与 v10/11/13 同事务、同备份口径）。
        from coscreen import review_corrections as corrections
        correction_missing = corrections.missing_versions(db)
        if correction_missing:
            corrections.prepare_backups(db, correction_missing)
        # IRL-1 B4a：版本 16 的 PRISMA 快照表同属属主库，走同一条有序迁移链
        # （同备份口径：可验证才复用，临时名校验后原子替换）。
        from coscreen import review_prisma_snapshots as prisma_snapshots
        snapshot_missing = prisma_snapshots.missing_versions(db)
        if snapshot_missing:
            prisma_snapshots.prepare_backup(db)
        # IRL-1 B4b-1：版本 18 的任务包导出记录表同属属主库，同链、同备份口径。
        from coscreen import review_package_exports as package_exports
        package_missing = package_exports.missing_versions(db)
        if package_missing:
            package_exports.prepare_backup(db)
        with closing(workflow.connect_for_initial_migration(db)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            # v9 先建本模块 8 张表：v10 的 occurrence/meta 旁表以它们为外键。
            if not conn.execute('SELECT 1 FROM workflow_migrations WHERE version=?', (MIGRATION_VERSION,)).fetchone():
                for statement in _SCHEMA.split(';'):
                    if statement.strip():
                        conn.execute(statement)
                conn.execute('INSERT INTO workflow_migrations VALUES(?,?)', (MIGRATION_VERSION, now()))
            identity.apply_versions(conn, missing)
            corrections.apply_versions(conn, correction_missing)
            prisma_snapshots.apply_versions(conn, snapshot_missing)
            package_exports.apply_versions(conn, package_missing)
    except sqlite3.DatabaseError as exc:
        raise StorageUnavailable('import review storage unavailable: %s' % exc) from exc


def has_research(task_dir: Path, conn: sqlite3.Connection) -> bool:
    """Include retained former reviewers and shared submissions, without initializing DBs."""
    if conn.execute('SELECT researched FROM workflow_import_state WHERE singleton=1').fetchone()[0]:
        return True
    work_tables = {'decisions', 'stage2_decisions', 'coding_values', 'coding_notes', 'coding_note_images',
                   'highlights', 'coding_rater_records', 'coding_consensus_records', 'coding_freezes',
                   'workflow_coding_evidence', 'coding_evidence', 'workspace_undo'}
    # Review databases and the shared collaboration store are direct task children.
    # Membership is deliberately not consulted: revoked reviewers retain their work.
    for path in sorted(task_dir.iterdir()):
        if path.suffix.lower() not in {'.db', '.sqlite3', '.sqlite'} or not path.is_file():
            continue
        if path.is_symlink():
            raise ValueError('Cannot inspect a symbolic-link task database.')
        try:
            with closing(workflow.connect(path, read_only=True)) as other:
                tables = {r[0] for r in other.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in sorted(tables & work_tables):
                    # 表名来自模块内固定枚举 work_tables → 逐条字面量选择。
                    if table == 'decisions':
                        hit = other.execute('SELECT 1 FROM "decisions" LIMIT 1').fetchone()
                    elif table == 'stage2_decisions':
                        hit = other.execute('SELECT 1 FROM "stage2_decisions" LIMIT 1').fetchone()
                    elif table == 'coding_values':
                        hit = other.execute('SELECT 1 FROM "coding_values" LIMIT 1').fetchone()
                    elif table == 'coding_notes':
                        hit = other.execute('SELECT 1 FROM "coding_notes" LIMIT 1').fetchone()
                    elif table == 'coding_note_images':
                        hit = other.execute('SELECT 1 FROM "coding_note_images" LIMIT 1').fetchone()
                    elif table == 'highlights':
                        hit = other.execute('SELECT 1 FROM "highlights" LIMIT 1').fetchone()
                    elif table == 'coding_rater_records':
                        hit = other.execute('SELECT 1 FROM "coding_rater_records" LIMIT 1').fetchone()
                    elif table == 'coding_consensus_records':
                        hit = other.execute('SELECT 1 FROM "coding_consensus_records" LIMIT 1').fetchone()
                    elif table == 'coding_freezes':
                        hit = other.execute('SELECT 1 FROM "coding_freezes" LIMIT 1').fetchone()
                    elif table == 'workflow_coding_evidence':
                        hit = other.execute('SELECT 1 FROM "workflow_coding_evidence" LIMIT 1').fetchone()
                    elif table == 'coding_evidence':
                        hit = other.execute('SELECT 1 FROM "coding_evidence" LIMIT 1').fetchone()
                    elif table == 'workspace_undo':
                        hit = other.execute('SELECT 1 FROM "workspace_undo" LIMIT 1').fetchone()
                    else:
                        hit = None
                    if hit:
                        conn.execute('UPDATE workflow_import_state SET researched=1 WHERE singleton=1')
                        return True
                if 'trace_events' in tables and other.execute('''SELECT 1 FROM trace_events WHERE
                    stage IN ('screen','fulltext','coding') AND action IN
                    ('decision_created','decision_changed','decision_imported','decision_undone',
                     'coding_value_created','coding_value_changed','coding_value_cleared','coding_values_undone',
                     'coding_note_created','coding_note_changed','coding_note_cleared','coding_note_image_added',
                     'coding_note_image_removed','coding_evidence_undone') LIMIT 1''').fetchone():
                    conn.execute('UPDATE workflow_import_state SET researched=1 WHERE singleton=1')
                    return True
        except sqlite3.DatabaseError as exc:
            raise StorageUnavailable('import review storage unavailable: %s' % exc) from exc
    return False


def metadata(article: dict) -> dict:
    return {field: article.get(field) for field in METADATA_FIELDS}


def _raw_of(record) -> dict:
    """已入库行的原始 raw（dict 行或 sqlite Row）；坏 JSON 降级为空 dict。"""
    try:
        value = record['raw_json'] if not isinstance(record, dict) else record.get('raw_json')
    except (KeyError, TypeError, IndexError):
        value = None
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or '{}')
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def active_rows(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute('SELECT * FROM articles ORDER BY import_order,zotero_key')]


def title_dedup_rows(conn: sqlite3.Connection) -> list[dict]:
    """库里的文献行，只带模糊查重要看的三列（键、题名、DOI），顺序和 active_rows 相同。

    记「库里哪些题名相似」（coscreen.import_title_pairs）只看这三样；这一步在写库的事务里
    读行，不必把摘要、原始 JSON 这些大列也读出来。
    """
    return [dict(row) for row in conn.execute(
        'SELECT zotero_key,title,doi FROM articles ORDER BY import_order,zotero_key')]


def canonical(conn: sqlite3.Connection, key: str) -> str:
    seen = set()
    while key not in seen:
        seen.add(key)
        row = conn.execute('SELECT is_duplicate_of FROM articles WHERE zotero_key=?', (key,)).fetchone()
        if row is None:
            raise ValueError('Canonical article no longer exists; refresh the import review.')
        if row[0] is None:
            return key
        key = row[0]
    raise ValueError('Existing duplicate identity cycle requires manual repair.')


# ---------------------------------------------------------------------------
# 取两份副本的入口
#
# 来源记录表每条存两份 JSON：``article_json`` 是可以改的工作副本，``original_json`` 是
# 解析器刚产出的原始副本。记录有了自己的文献行以后，这两份都能由文献行和本行的几列
# 原样建回来，不必再存。读这两列一律走这里的三个函数：列里有内容就用列里的，是空串
# 就现建；两种存法都读得了。
#
# 现建的根据：
# - 工作副本就是 ``Article.to_dict()``（prepare 写的，键换成暂存键）。文献行也是同一个
#   ``to_dict()`` 的结果：导入接口写文献行（review_imports_api 的 initial_save，调
#   coscreen.db.upsert_articles）用的是同一批刚解析出来的 Article 对象；activate 写文献行
#   用的是 ``Article.from_dict(工作副本).to_dict()``，对一份 to_dict 的结果它什么都不改。
#   所以题录八列、source_format、content_hash 和 raw_json 取文献行的。
# - 取哪一行文献：记录自己有文献行（键等于它的暂存键 staged_key）就取自己那一行；没有
#   （暂存键被改过的；一批里被并掉的）才取 canonical_key 指的那一行。记录没有指向任何
#   文献（canonical_key 是空的）就是没有文献行。
# - 有三样跟着「这一条记录」走、不跟着文献行走，取本行列：zotero_key 是暂存键
#   staged_key（链到别的记录上的记录，自己的键和所指文献的键不同）；raw 里的
#   source_file 是本行的 filename，_fallback_id 是「文件摘要:行号」（两个解析器都这么
#   写）。按别的记录建的文献行，带着的是那个记录的文件名和行号。
# - 原始副本是解析器产出、还没加 source_file 的那一份（review_imports_api._parsed）：
#   工作副本去掉 raw 里的 source_file，键换回导入时的 incoming_key。
#
# 现建出来的不一定等于存着的，至少这几种不等：文献行的题录后来被改过（补空、更正、
# 撤销、重导）；记录链到别人的文献上而自己的内容不同；激活之前工作副本被补过空（存着的
# 原始副本还是没补的那一份）。所以清空这两列之前要先现建一份、和存着的逐字段比较，相同
# 才清；改文献行题录之前要先把两份副本存回去，不然「导入时的值」会跟着变。
# ---------------------------------------------------------------------------

#: 一条来源记录连它的文献行。前八列是本行的，其余十二列是文献行的；没有文献行时
#: 后十二列全是 NULL。两条语句都是固定字面量，数据值一律走参数绑定。
_ALL_COPY_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "r.original_json, r.article_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM workflow_source_records r LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key)")
_LISTED_COPY_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "r.original_json, r.article_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM json_each(?) listed JOIN workflow_source_records r ON r.id=listed.value "
    "LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key)")

#: 只要一份时的四条语句：不要的那一列在查询里换成空串，那一列的大文本不从库里读出来。
_ALL_ORIGINAL_COPY_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "r.original_json, '' AS article_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM workflow_source_records r LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key)")
_LISTED_ORIGINAL_COPY_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "r.original_json, '' AS article_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM json_each(?) listed JOIN workflow_source_records r ON r.id=listed.value "
    "LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key)")
_ALL_WORKING_COPY_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "'' AS original_json, r.article_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM workflow_source_records r LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key)")
_LISTED_WORKING_COPY_ROWS = (
    "SELECT r.id, r.digest, r.row_index, r.filename, r.incoming_key, r.staged_key, "
    "'' AS original_json, r.article_json, "
    "a.zotero_key, a.item_type, a.title, a.authors, a.journal, a.year, a.doi, a.abstract, "
    "a.url, a.source_format, a.raw_json, a.content_hash "
    "FROM json_each(?) listed JOIN workflow_source_records r ON r.id=listed.value "
    "LEFT JOIN articles a ON r.canonical_key IS NOT NULL "
    "AND a.zotero_key=COALESCE((SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key)")


class CopiesNotStored(ValueError):
    """这一列没有存着，这条记录又没有文献行可以现建。"""


def rebuilt_copies(record, article) -> tuple[dict, dict]:
    """按文献行现建一条记录的两份副本：（工作副本, 原始副本）。

    不读库，也不看两列里存着什么。``record`` 是本行的几列（digest、row_index、
    filename、incoming_key、staged_key），``article`` 是这条记录的文献行（articles 表
    的列）。清空两列之前拿它和存着的逐字段比较。
    """
    try:
        raw = json.loads(article['raw_json'] or '{}')
    except ValueError as exc:
        raise ValueError('Article row %r has an unreadable raw_json.' % (article['zotero_key'],)) from exc
    raw = dict(raw) if isinstance(raw, dict) else {}
    raw['source_file'] = record['filename']
    if '_fallback_id' in raw:
        raw['_fallback_id'] = '%s:%s' % (record['digest'], record['row_index'])
    working = {
        'zotero_key': record['staged_key'],
        'item_type': article['item_type'],
        'title': article['title'],
        'authors': article['authors'],
        'journal': article['journal'],
        'year': article['year'],
        'doi': article['doi'],
        'abstract': article['abstract'],
        'url': article['url'],
        'source_format': article['source_format'],
        'raw_json': json.dumps(raw, ensure_ascii=False, sort_keys=True),
        'content_hash': article['content_hash'],
    }
    del raw['source_file']
    original = dict(working, zotero_key=record['incoming_key'],
                    raw_json=json.dumps(raw, ensure_ascii=False, sort_keys=True))
    return working, original


def _stored_copies(row, only: str | None = None) -> dict:
    """一行（上面这些语句的形状）的副本：列里有就用列里的，空串就现建。

    ``only`` 是只要一份时的那份名字：另一份不解析也不现建（查询里那一列已经是空串）。
    """
    names = ('original_json', 'article_json') if only is None else (only,)
    copies, rebuilt = {}, None
    for name in names:
        text = row[name]
        if text:
            copies[name] = json.loads(text)
            continue
        if rebuilt is None:
            if row['zotero_key'] is None:
                raise CopiesNotStored(
                    'Source record %s keeps no copy of its payload and has no article row '
                    'to rebuild it from.' % (row['id'],))
            rebuilt = rebuilt_copies(row, row)
        copies[name] = rebuilt[1 if name == 'original_json' else 0]
    return copies


def record_copies(conn: sqlite3.Connection, record_ids=None, *,
                  only: str | None = None) -> dict[str, dict[str, dict]]:
    """一批来源记录的两份副本：``{记录编号: {'article_json': 工作副本, 'original_json': 原始副本}}``。

    不给 ``record_ids`` 就是全部记录。``only`` 给成 ``'article_json'``（工作副本）或
    ``'original_json'``（原始副本）就只要这一份：结果里每条只有这一个键，另一份不解析、
    不现建，那一列的大文本也不从库里读出来；其他值报 ValueError。一条语句连文献表
    一起读，列里有内容就用列里的，是空串就现建。要的记录里有不存在的报 KeyError；
    要的那一份列是空串又没有文献行的报 CopiesNotStored，不回空字典。结果里的条数和
    记录条数相同。
    """
    if only not in (None, 'article_json', 'original_json'):
        raise ValueError("only must be None, 'article_json' or 'original_json', not %r" % (only,))
    if only is None:
        all_rows, listed_rows = _ALL_COPY_ROWS, _LISTED_COPY_ROWS
    elif only == 'article_json':
        all_rows, listed_rows = _ALL_WORKING_COPY_ROWS, _LISTED_WORKING_COPY_ROWS
    else:
        all_rows, listed_rows = _ALL_ORIGINAL_COPY_ROWS, _LISTED_ORIGINAL_COPY_ROWS
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    if record_ids is None:
        wanted = None
        cursor.execute(all_rows)
    else:
        # 一个编号直接给成字符串也算一条，不按字符拆。
        wanted = [record_ids] if isinstance(record_ids, str) else [str(record_id) for record_id in record_ids]
        cursor.execute(listed_rows, (dumps(wanted),))
    result = {row['id']: _stored_copies(row, only) for row in cursor}
    if wanted is not None:
        missing = [record_id for record_id in wanted if record_id not in result]
        if missing:
            raise KeyError('Source records not found: %s' % (missing[:5],))
    return result


def working_copy(conn: sqlite3.Connection, record_id: str) -> dict:
    """一条来源记录的工作副本（``article_json``）：列里有就用列里的，空串就按文献行现建。"""
    return record_copies(conn, [record_id], only='article_json')[record_id]['article_json']


def original_copy(conn: sqlite3.Connection, record_id: str) -> dict:
    """一条来源记录的原始副本（``original_json``）：列里有就用列里的，空串就现建。"""
    return record_copies(conn, [record_id], only='original_json')[record_id]['original_json']


def _fill_blank_payloads(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """把行上空串的 ``article_json`` 按文献行现建出来写回文本，其余行一个字节不动。

    ``rows`` 是本模块各查询取出的字典行（要有 ``id`` 和 ``article_json`` 两键）。
    整批经 ``record_copies`` 一条语句取回；没有空串的行就一条语句都不发。
    列里存着的行原样保留，后面 ``json.loads(行['article_json'])`` 拿到的内容不变。
    """
    blank = [row['id'] for row in rows if not row['article_json']]
    if not blank:
        return
    copies = record_copies(conn, blank)
    for row in rows:
        if not row['article_json']:
            row['article_json'] = dumps(copies[row['id']]['article_json'])


def proposal(conn: sqlite3.Connection, record_id: str, key: str) -> None:
    current = dict(conn.execute('SELECT * FROM articles WHERE zotero_key=?', (key,)).fetchone())
    incoming = working_copy(conn, record_id)
    if metadata(current) != metadata(incoming):
        conn.execute('INSERT OR IGNORE INTO workflow_import_metadata(record_id,canonical_key,before_json,incoming_json) VALUES(?,?,?,?)',
                     (record_id, key, dumps(current), dumps(incoming)))


def add_candidate(conn: sqlite3.Connection, refs: set[tuple[str, str]], kind: str, *,
                  reason_codes=None, conflict_fields=None) -> str:
    signature = hashlib.sha256(dumps(sorted(refs)).encode()).hexdigest()
    row = conn.execute('SELECT id FROM workflow_import_candidates WHERE signature=?', (signature,)).fetchone()
    if row:
        return row[0]
    cid = uuid.uuid4().hex
    columns = {row[1] for row in conn.execute('PRAGMA table_info(workflow_import_candidates)')}
    if {'match_reason_codes', 'conflict_fields', 'match_policy_version'} <= columns:
        from coscreen import review_identity as identity
        conn.execute('''INSERT INTO workflow_import_candidates
            (id,signature,kind,created_at,updated_at,match_reason_codes,conflict_fields,match_policy_version)
            VALUES(?,?,?,?,?,?,?,?)''',
            (cid, signature, kind, now(), now(),
             dumps(sorted(set(reason_codes or []))), dumps(sorted(set(conflict_fields or []))),
             identity.IDENTITY_POLICY_VERSION))
    else:
        conn.execute('INSERT INTO workflow_import_candidates(id,signature,kind,created_at,updated_at) VALUES(?,?,?,?,?)',
                     (cid, signature, kind, now(), now()))
    # 成员行按签名同一套排序写入：同一批输入每次得到相同的行顺序
    # （集合的迭代顺序每个进程都不同，对照「逐表逐行相同」要靠顺序稳定）。
    conn.executemany('INSERT INTO workflow_import_candidate_members VALUES(?,?,?)',
                     [(cid, kind_, rid) for kind_, rid in sorted(refs)])
    return cid


_FILE_ORDER_IN_BATCH = ('SELECT record_id,MIN(file_index) FROM workflow_import_members '
                        'WHERE batch_id=? AND record_id IN (SELECT value FROM json_each(?)) '
                        'GROUP BY record_id')

#: 大库快速路的记录清单（IMPORT_PREPARE_LEAN）：只读参与判定要用的几列。
#: ``record_doi`` 是工作副本里的 DOI（json_extract 在 SQLite 里取；副本不是
#: 合法 JSON 时给 NULL，后面按缺 DOI 处理）。两份副本激活后被清空的库里
#: （ACTIVATED_COPIES_NOT_STORED）列是空串，同一 JOIN 按 record_copies 的取行
#: 条件从文献行补（列空 ⇔ 已激活有文献行）。其余取行顺序与全列清单相同。
_LEAN_PENDING_ROWS = (
    "SELECT r.id, r.incoming_key, r.staged_key, r.row_index, r.created_at, "
    "CASE WHEN r.article_json<>'' AND json_valid(r.article_json) "
    "THEN json_extract(r.article_json,'$.doi') "
    "ELSE COALESCE(a.doi,'') END AS record_doi "
    "FROM workflow_source_records r LEFT JOIN articles a "
    "ON r.canonical_key IS NOT NULL AND a.zotero_key=COALESCE("
    "(SELECT o.zotero_key FROM articles o WHERE o.zotero_key=r.staged_key), "
    "r.canonical_key) "
    "WHERE r.state!='withdrawn' ORDER BY r.created_at, r.id")


def _record_json_text(conn: sqlite3.Connection, row: dict) -> str:
    """行上的工作副本全文。快速路的清单行不带这一列：按记录编号回读一份
    （列里存着就用列里的，空串按文献行现建——与全列清单加补空的读法逐字相同），
    结果写回行上，同一条记录只回读一次。"""
    text = row.get('article_json')
    if not text:
        text = dumps(record_copies(conn, [row['id']], only='article_json')[row['id']]['article_json'])
        row['article_json'] = text
    return text


def import_order(conn: sqlite3.Connection, record_ids, *, batch_id: str | None = None) -> dict:
    """这几条记录在导入里的先后：``{记录编号: 最早出现在第几个文件}``，不在成员表里的没有这一项。

    记录的创建时刻精度约 10 毫秒，同一批导入的记录经常并列；并列时要按「第几个文件、
    文件里的行号」排，才不会落到随机的记录编号上（同一份输入每次得到同一个结果）。
    成员表按「批次、记录、文件」建的主键：知道批次时只查那一个批次，不知道时一个批次
    一个批次地查（都走主键）——点名的记录不多，这样最省。
    """
    ids = list(dict.fromkeys(record_ids))
    if not ids:
        return {}
    listed = json.dumps(ids)
    if batch_id is not None:
        return dict(conn.execute(_FILE_ORDER_IN_BATCH, (batch_id, listed)).fetchall())
    order = {}
    owners = [row[0] for row in conn.execute('SELECT id FROM workflow_import_batches')]
    for owner in owners:
        for record_id, file_index in conn.execute(_FILE_ORDER_IN_BATCH, (owner, listed)):
            if record_id not in order or file_index < order[record_id]:
                order[record_id] = file_index
    return order


def _keep_the_first_imported(conn: sqlite3.Connection, firsts: dict, tied: dict) -> None:
    """创建时刻并列的几条里，``firsts`` 只认先导入的那条。

    ``firsts`` 是「同一个键只认排在最前那条」的表（DOI → 记录、暂存键 → 记录），按记录
    编号排时并列的那几条谁在最前是随机的。``tied`` 是循环里记下的并列：``{键: [记录…]}``。
    """
    if not tied:
        return
    file_order = import_order(conn, [record['id'] for records in tied.values() for record in records])
    for name, records in tied.items():
        firsts[name] = min(records, key=lambda record: (
            file_order.get(record['id'], -1), record['row_index']))


def prepare(conn: sqlite3.Connection, files: list[dict], *, batch_id: str, history_id: str,
            owner_id: str, import_type: str, protected: bool, title_groups, progress_callback,
            search_run_id: str | None = None, hold_for_replacement: bool = False,
            compared=None, known=None) -> dict:
    """Retain every parsed row, assign canonical targets, then reuse legacy fuzzy/title mechanics.

    ``compared`` 是一次导入里共用的那份两两比较（coscreen.dedup.TitleComparisons）；
    给了就登记进它、模糊查重从它那里取结果，结果和不给时逐条相同。
    ``known`` 是上一次导入记下的「库里文献行之间哪些标题相似」
    （coscreen.import_title_pairs.Remembered）；给了就把库里已有的活动行当成早就互相比过。

    IRL-1 B1：键/DOI 命中不再隐式等同「同一报告」。每个命中都要过一次显式
    证据门（``review_identity.identity_evidence``）：

    * 证据成立（DOI 双方非空且相等，或共享来源行身份）且无出版冲突 →
      ``confirmed_duplicate``：沿用既有 exact_* 行为（链接/提案/激活）；
    * 证据不足或有冲突（类型/载体/年份/题名/作者/DOI）→
      ``awaiting_identity_review``：不写 canonical_key、不激活，只登记
      ``identity_conflict`` 候选（带 match_reason_codes/conflict_fields）与
      ``workflow_import_identity_events`` 事件。其他独立题录照常激活。
    """
    from coscreen import review_identity as identity
    conn.execute('INSERT INTO workflow_import_batches VALUES(?,?,?,?,?,?,?)',
                 (batch_id, str(owner_id), history_id, import_type, int(protected), 'staged', now()))
    identity.upsert_batch_meta(conn, batch_id, search_run_id=search_run_id,
                               hold_for_replacement=hold_for_replacement)
    if hold_for_replacement:
        # 契约 §2 replace 前置：暂存批在被更正提交启用前不得被普通激活接口
        # 激活（activate() 会拒）。状态值 'held' 只用于本批次自有语义。
        conn.execute("UPDATE workflow_import_batches SET status='held' WHERE id=?", (batch_id,))
    lean = runtime_switches.IMPORT_PREPARE_LEAN
    rows = active_rows(conn)
    by_key = {r['zotero_key']: r for r in rows}
    by_doi = {}
    if lean:
        # 大库快速路：期刊样式检查直接看上面刚算好的规范化结果里有没有整刊
        # 标记（同一个 DOI 不再规范第二遍）；规范键到命中才算（prepare 不写
        # 文献表，重复链接在此期间不会变）；记录清单只读判定要用的几列，
        # 全文要比对时才按编号回读（_record_json_text）。
        for row in rows:
            doi = _norm_doi(row['doi'])
            if doi and _PATTERN_DOI_MARKER not in doi:
                by_doi.setdefault(doi, row['zotero_key'])
        pending = [dict(r) for r in conn.execute(_LEAN_PENDING_ROWS)]
    else:
        for row in rows:
            doi = _norm_doi(row['doi'])
            # 期刊样式 DOI（如 ERIC 的 10.1002/(issn)…）是整刊标识，不能把
            # 不同文献链到同一活动行（r17：否则同刊不同文献被配成 exact_doi，
            # 再以「信息差异」要求人工核验）。
            if doi and not is_journal_pattern_doi(doi):
                by_doi.setdefault(doi, canonical(conn, row['zotero_key']))
        pending = [dict(r) for r in conn.execute(
            "SELECT * FROM workflow_source_records WHERE state!='withdrawn' "
            "ORDER BY created_at,id")]
        _fill_blank_payloads(conn, pending)
    pending_keys, pending_dois, by_staged_key = {}, {}, {}
    # 创建时刻并列的同键 / 同 DOI 记录记下来：循环完了只认先导入的那条。
    tied_keys, tied_dois = {}, {}
    for r in pending:
        pending_keys.setdefault(r['incoming_key'], []).append(r)
        first = by_staged_key.setdefault(r['staged_key'], r)
        if first is not r and first['created_at'] == r['created_at']:
            tied_keys.setdefault(r['staged_key'], [first]).append(r)
        if lean:
            doi = _norm_doi(r['record_doi'])
        else:
            doi = _norm_doi(json.loads(r['article_json']).get('doi'))
        if doi and _PATTERN_DOI_MARKER not in doi:
            first = pending_dois.setdefault(doi, r)
            if first is not r and first['created_at'] == r['created_at']:
                tied_dois.setdefault(doi, [first]).append(r)
    _keep_the_first_imported(conn, by_staged_key, tied_keys)
    _keep_the_first_imported(conn, pending_dois, tied_dois)
    new_ids, conflicts, incoming_articles = [], [], []
    awaiting_ids: list[str] = []
    #: 按题录内容判定的同报告 peers：库内活动代表 + 既有暂存代表 + 本批先前行。
    #: 索引按「身份 DOI」与「规范化题名」两路预筛——分类函数只有这两类线索
    #: 才可能给出 confirmed_duplicate/identity_conflict（弱相似不改变处置），
    #: 因此预筛与全量两两比较等价，避免大库导入时 O(批×库) 的全表扫描。
    #: 本批新行在写入后**增量并入同一索引**（D1-70）：此前每条 incoming 都
    #: 重新 json.loads 全部先前行，同批分类是 O(n²) 解析，几千条批量导入要
    #: 分钟级；并入索引后同批也是线性。
    peers_by_doi: dict[str, list[tuple[tuple[str, str], Article]]] = {}
    peers_by_title: dict[str, list[tuple[tuple[str, str], Article]]] = {}
    #: 本批先前行按同样两路单独索引（D1-70）：按这两路增量并入与「逐行
    #: 全量比较」等价（分类函数的决定性分支只看身份 DOI 与规范化题名），
    #: 且保持「库内/既有暂存 peers 先看、本批 peers 后看」的原顺序。
    batch_peers_by_doi: dict[str, list[tuple[int, tuple[str, str], Article]]] = {}
    batch_peers_by_title: dict[str, list[tuple[int, tuple[str, str], Article]]] = {}
    batch_peer_seq = 0

    def _index_peer(ref, peer_article):
        doi = _identity_doi(peer_article.doi)
        if doi:
            peers_by_doi.setdefault(doi, []).append((ref, peer_article))
        title = _norm_title(peer_article.title)
        if title:
            peers_by_title.setdefault(title, []).append((ref, peer_article))

    def _index_batch_peer(ref, peer_article):
        """本批新行写入后增量入索引；序号保留批内原始顺序。"""
        nonlocal batch_peer_seq
        batch_peer_seq += 1
        seq = batch_peer_seq
        doi = _identity_doi(peer_article.doi)
        if doi:
            batch_peers_by_doi.setdefault(doi, []).append((seq, ref, peer_article))
        title = _norm_title(peer_article.title)
        if title:
            batch_peers_by_title.setdefault(title, []).append((seq, ref, peer_article))

    if lean:
        # 快速路：索引用轻列入建（两个决定性字段——身份 DOI、规范化题名——
        # 直接取自行上）；命中要比对时再按整行建 Article，行就是 active_rows
        # 的行，建出来与老路相同。
        for row in rows:
            if row['is_duplicate_of'] is None:
                ref = ('active', row['zotero_key'])
                ident = _identity_doi(row['doi'] or '')
                if ident:
                    peers_by_doi.setdefault(ident, []).append((ref, row))
                title = _norm_title(row['title'] or '')
                if title:
                    peers_by_title.setdefault(title, []).append((ref, row))
    else:
        for row in rows:
            if row['is_duplicate_of'] is None:
                _index_peer(('active', row['zotero_key']), Article.from_dict(row))
    staged_peers = [dict(record) for record in conn.execute('''SELECT * FROM workflow_source_records
            WHERE state='staged' AND canonical_key IS NULL AND target_record_id IS NULL''')]
    _fill_blank_payloads(conn, staged_peers)
    for record in staged_peers:
        _index_peer(('record', record['id']),
                    Article.from_dict(json.loads(record['article_json'])))
    used = set(by_key) | {r['staged_key'] for r in pending}
    for file_index, file in enumerate(files):
        sid, digest = file['source_id'], file['digest']
        source_ids = file.get('source_ids') or [sid] * len(file['articles'])
        conn.execute('INSERT INTO workflow_import_files VALUES(?,?,?,?,?)', (batch_id, file_index, file['name'], digest, sid))
        identity.upsert_file_meta(conn, batch_id, file_index, search_run_id=search_run_id)
        for row_index, art in enumerate(file['articles'], 1):
            sid = source_ids[row_index - 1]
            original = file['originals'][row_index - 1]
            existing = conn.execute('SELECT id FROM workflow_source_records WHERE source_id=? AND digest=? AND row_index=?',
                                    (sid, digest, row_index)).fetchone()
            if existing:
                rid = existing[0]
                conn.execute('INSERT OR IGNORE INTO workflow_import_members VALUES(?,?,?)', (batch_id, rid, file_index))
                # 重导同一文件：不新增源记录，只登记本次批次的 occurrence
                # 证据（契约 §2：重试只增加操作证据），处置按记录当前状态。
                _row = conn.execute('SELECT state,outcome,canonical_key,target_record_id '
                                    'FROM workflow_source_records WHERE id=?', (rid,)).fetchone()
                _disposition, _reason = identity.legacy_disposition(
                    _row[0], _row[1], _row[2], _row[3])
                if _disposition == 'staged' and _row[1] == 'identity_conflict':
                    _disposition, _reason = 'awaiting_identity_review', 'identity_review'
                identity.ensure_occurrence(
                    conn, batch_id=batch_id, file_index=file_index, record_id=rid,
                    row_index=row_index, source_id=sid, search_run_id=search_run_id,
                    disposition=_disposition, reason=_reason, legacy_outcome=_row[1] or '')
                continue
            rid = uuid.uuid4().hex
            data = art.to_dict()
            key, doi = art.zotero_key, _norm_doi(art.doi)
            # DOI 身份键：期刊样式 DOI 视同缺 DOI（r17）。
            doi_identity = '' if is_journal_pattern_doi(doi) else doi
            match_key, target, outcome = None, None, 'new'
            key_row = by_key.get(key)
            key_priors = pending_keys.get(key, [])
            key_refs = set()
            conflicting = False
            tokens = identity.record_identity_tokens(data, incoming_key=key)
            prior_key, prior_action = identity.prior_report_for_record_tokens(conn, tokens)
            # 已由人工确认「不同报告」：重导不得自动合并/覆写确认，一律重新
            # 交人工（同一文件重导已在上面 existing 分支按记录幂等返回）。
            confirmed_different = prior_action == 'confirmed_different_report'
            hint = identity.hinted_review(art.raw)
            hint_ref = None
            if hint:
                hint_key = hint['key']
                if hint_key in by_key:
                    hint_ref = ('active', canonical(conn, hint_key))
                elif hint_key in by_staged_key:
                    hint_ref = ('record', by_staged_key[hint_key]['id'])
            if key_row:
                key_refs.add(('active', canonical(conn, key)))
                # U1-P3（web）：同键链接前校验 DOI/标题冲突，与去重层
                # _key_merge_confirmed 同一谓词——双方 DOI 均非空以 DOI
                # 裁决；否则标题 token_set_ratio<90 即冲突。DOI 均为空的
                # 同键不同文献不再静默走 exact_key，改报 identity_conflict。
                conflicting = not _key_merge_confirmed(Article.from_dict(key_row), art)
            # Inspect every retained external-key alias before taking a DOI
            # shortcut. An alias may already point at an active canonical row
            # whose physical key differs from the uploaded source key.
            for prior_row in key_priors:
                conflicting = conflicting or not _key_merge_confirmed(
                    Article.from_dict(json.loads(_record_json_text(conn, prior_row))), art)
                prior_key_row, prior_root = record_target(conn, prior_row['id'])
                key_refs.add(('active', prior_key_row) if prior_key_row else ('record', prior_root))
            prior = pending_dois.get(doi_identity) if doi_identity else None
            doi_ref = None
            if doi_identity and doi_identity in by_doi:
                # 两条路都指到保留行：同一 DOI 排在最前的那一行自己也可能是重复行
                # （查重页可以把后导入的那条留作保留行）。老路建索引时已经算过；
                # 快速路到命中才算，只有命中的才花这一次点查。
                doi_ref = ('active', canonical(conn, by_doi[doi_identity]) if lean
                           else by_doi[doi_identity])
            elif prior:
                prior_key_row, prior_root = record_target(conn, prior['id'])
                doi_ref = ('active', prior_key_row) if prior_key_row else ('record', prior_root)
            # 显式身份证据：键命中/DOI 命中都必须过证据门。共享来源行身份
            # （_record_id/_fallback_id）是 2.1.3 重导与同批重复行的唯一免
            # DOI 证据；生成键/规范化题名只作线索。
            target_row = None
            if doi_ref and doi_ref[0] == 'active':
                target_row = by_key.get(doi_ref[1])
            elif key_refs:
                first_ref = next(iter(key_refs))
                if first_ref[0] == 'active':
                    target_row = by_key.get(first_ref[1])
            source_same = False
            if target_row is not None:
                source_same = identity.same_source_record(target_row.get('raw_json') and _raw_of(target_row), art.raw)
            evidence_ok, reason_codes, conflict_fields = (False, [], [])
            if target_row is not None:
                evidence_ok, reason_codes, conflict_fields = identity.identity_evidence(
                    Article.from_dict(target_row), art, source_same=source_same)
            contradictory_refs = key_refs | ({doi_ref} if doi_ref else set())
            review_reasons: list[str] = []
            review_fields: list[str] = []
            if hint:
                review_reasons = list(hint.get('reason_codes') or ['generated_key_publication_conflict'])
                review_fields = list(hint.get('conflict_fields') or [])
            if confirmed_different:
                review_reasons = review_reasons + ['confirmed_different_report']
            if conflicting or len(contradictory_refs) > 1:
                outcome = 'identity_conflict'
                conflicts.append(({('record', rid)} | contradictory_refs, outcome,
                                  ['multiple_identity_refs'], []))
            elif hint_ref is not None:
                # 生成键本可复用但出版线索冲突：转人工，不静默造新报告。
                outcome = 'identity_conflict'
                conflicts.append(({('record', rid), hint_ref}, 'identity_conflict',
                                  review_reasons or ['generated_key_publication_conflict'],
                                  review_fields))
            elif confirmed_different:
                outcome = 'identity_conflict'
                conflicts.append(({('record', rid)}, 'identity_conflict',
                                  review_reasons, []))
            elif doi_ref:
                if doi_ref[0] == 'active':
                    if target_row is not None and evidence_ok:
                        match_key, outcome = doi_ref[1], 'exact_doi'
                    else:
                        outcome = 'identity_conflict'
                        conflicts.append(({('record', rid), doi_ref}, 'identity_conflict',
                                          reason_codes, conflict_fields))
                elif prior is not None:
                    prior_ok, prior_reasons, prior_fields = identity.identity_evidence(
                        Article.from_dict(json.loads(_record_json_text(conn, prior))), art,
                        source_same=identity.same_source_record(
                            json.loads(_record_json_text(conn, prior)), art.raw))
                    if prior_ok:
                        target, outcome = prior['id'], 'exact_staged'
                    else:
                        outcome = 'identity_conflict'
                        conflicts.append(({('record', rid), ('record', prior['id'])},
                                          'identity_conflict', prior_reasons, prior_fields))
            elif key_refs:
                key_ref = next(iter(key_refs))
                if key_ref[0] == 'active':
                    if target_row is not None and evidence_ok:
                        match_key, outcome = key_ref[1], 'exact_key'
                    else:
                        outcome = 'identity_conflict'
                        conflicts.append(({('record', rid), key_ref}, 'identity_conflict',
                                          reason_codes or ['weak_identity_evidence'],
                                          conflict_fields))
                elif key_priors:
                    prior_ok, prior_reasons, prior_fields = identity.identity_evidence(
                        Article.from_dict(json.loads(_record_json_text(conn, key_priors[0]))), art,
                        source_same=identity.same_source_record(
                            json.loads(_record_json_text(conn, key_priors[0])), art.raw))
                    if prior_ok:
                        target, outcome = key_priors[0]['id'], 'exact_staged'
                    else:
                        outcome = 'identity_conflict'
                        conflicts.append(({('record', rid), ('record', key_priors[0]['id'])},
                                          'identity_conflict', prior_reasons, prior_fields))
            # IRL-1 T1-E（D1-53 / I06）：键与 DOI 都没命中时，仍需**只按题录
            # 内容**判定同一报告——CSV/Zotero/ERIC/更新检索的第二条记录各自
            # 带不同的来源键，此前直接落 ``outcome='new'`` 并激活，与 RIS 的
            # 「待核」是两套模型。这里对库内/既有暂存代表/本批先前行做一次
            # 内容分类：强相似冲突 → 身份待核（不激活）；弱相似只作候选线索，
            # 交给旧标题复核（E6），不改变激活。
            if outcome == 'new':
                hit_class, hit_reasons, hit_fields = 'distinct', [], []
                hit_peer = None
                peer_title = _norm_title(art.title)
                peers = []
                if doi_identity:
                    peers.extend(peers_by_doi.get(doi_identity, []))
                seen_keys = {ref for ref, _article in peers}
                for ref, peer_article in peers_by_title.get(peer_title, []):
                    if ref not in seen_keys:
                        seen_keys.add(ref)
                        peers.append((ref, peer_article))
                # 本批先前行原样按写入顺序比较（旧实现是逐行 json.loads）；
                # 索引命中集与「全部先前行」对可观察处置等价（分类函数只有
                # 身份 DOI 与规范化题名两条决定性线索），弱相似候选不改变
                # 处置。同一行同时命中两路时按序号去重，避免重复分类。
                batch_hits: dict[int, tuple[tuple[str, str], Article]] = {}
                if doi_identity:
                    for seq, ref, peer_article in batch_peers_by_doi.get(doi_identity, []):
                        batch_hits.setdefault(seq, (ref, peer_article))
                for seq, ref, peer_article in batch_peers_by_title.get(peer_title, []):
                    batch_hits.setdefault(seq, (ref, peer_article))
                peers.extend(batch_hits[seq] for seq in sorted(batch_hits))
                for peer_ref, peer_row in peers:
                    peer_art = (peer_row if isinstance(peer_row, Article)
                                else Article.from_dict(peer_row))
                    cls, reasons, fields = identity.classify_content_pair(peer_art, art)
                    if cls in ('identity_conflict', 'confirmed_duplicate'):
                        hit_class, hit_reasons, hit_fields, hit_peer = cls, reasons, fields, peer_ref
                        break
                    if cls == 'broad_candidate' and hit_class == 'distinct':
                        hit_class, hit_reasons, hit_fields, hit_peer = cls, reasons, fields, peer_ref
                if hit_class == 'identity_conflict':
                    outcome = 'identity_conflict'
                    conflicts.append(({('record', rid), hit_peer}, 'identity_conflict',
                                      hit_reasons, hit_fields))
                    review_reasons = list(hit_reasons)
                    review_fields = list(hit_fields)
                elif hit_class == 'confirmed_duplicate':
                    # 同 DOI 且题名/作者/类型/载体/卷期页全相容（E1）：确认为
                    # 同一报告，沿用既有 exact_doi 链接语义。
                    if hit_peer[0] == 'active':
                        match_key, outcome = hit_peer[1], 'exact_doi'
                    else:
                        target, outcome = hit_peer[1], 'exact_staged'
                    reason_codes = list(hit_reasons)
            staged_key = key
            if staged_key in used and match_key is None:
                staged_key = 'staged-' + hashlib.sha256(f'{sid}:{digest}:{row_index}'.encode()).hexdigest()[:28]
            used.add(staged_key)
            data['zotero_key'] = staged_key
            conn.execute('''INSERT INTO workflow_source_records
                (id,source_id,digest,row_index,filename,original_json,article_json,incoming_key,staged_key,canonical_key,target_record_id,outcome,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (rid, sid, digest, row_index, file['name'], dumps(original), dumps(data), key, staged_key, match_key, target, outcome, now()))
            conn.execute('INSERT INTO workflow_import_members VALUES(?,?,?)', (batch_id, rid, file_index))
            new_ids.append(rid)
            incoming_articles.append(Article.from_dict(data))
            disposition, reason = identity.legacy_disposition('staged', outcome, match_key, target)
            occurrence_id = identity.ensure_occurrence(
                conn, batch_id=batch_id, file_index=file_index, record_id=rid,
                row_index=row_index, source_id=sid, search_run_id=search_run_id,
                disposition=disposition, reason=reason, legacy_outcome=outcome)
            if outcome == 'identity_conflict':
                awaiting_ids.append(rid)
                identity.write_event(conn, action='awaiting_identity_review',
                                     occurrence_id=occurrence_id, batch_id=batch_id,
                                     record_id=rid,
                                     identity_token=(tokens[0] if tokens else None),
                                     reason_codes=review_reasons or reason_codes,
                                     conflict_fields=review_fields or conflict_fields)
            elif match_key:
                identity.write_event(conn, action='auto_confirmed_same_report',
                                     occurrence_id=occurrence_id, batch_id=batch_id,
                                     record_id=rid,
                                     identity_token=(tokens[0] if tokens else None),
                                     peer_record_id=None, reason_codes=reason_codes)
            else:
                identity.write_event(conn, action='recorded_new_report',
                                     occurrence_id=occurrence_id, batch_id=batch_id,
                                     record_id=rid,
                                     identity_token=(tokens[0] if tokens else None),
                                     reason_codes=reason_codes)
            if match_key:
                proposal(conn, rid, match_key)
            # Keep aliases even for exact-linked rows: a later row with that
            # source key and a conflicting DOI still needs identity review.
            r = {'id': rid, 'incoming_key': key, 'article_json': dumps(data),
                 'staged_key': staged_key}
            pending_keys.setdefault(key, []).append(r)
            by_staged_key.setdefault(staged_key, r)
            # 本批先前行增量并入分类索引（D1-70）：后行只需按身份 DOI /
            # 规范化题名查表，不再逐行重解析前面的整批 JSON。
            _index_batch_peer(('record', rid), Article.from_dict(data))
            if doi_identity:
                pending_dois.setdefault(doi_identity, r)
    for refs, kind, reasons, fields in conflicts:
        add_candidate(conn, refs, kind, reason_codes=reasons, conflict_fields=fields)
    # Only canonical active records and independent staged representatives take
    # part. Exact matching above prevents incoming keys from changing active IDs.
    reps, ref_by_key = [], {}
    # 待核行（本次新判 + **历史批次遗留**）都不参与标题/模糊组：只能经身份
    # 候选或更正命令进入文献表，不得被旧标题复核顺手激活（C-B4：M5/M8 变异
    # 必须变红；此前只排除本批 awaiting，历史 awaiting 仍会被拉进组）。
    awaiting = set(awaiting_ids)
    if workflow.has_table(conn, 'workflow_import_occurrences'):
        awaiting |= {row[0] for row in conn.execute(
            "SELECT record_id FROM workflow_import_occurrences "
            "WHERE disposition='awaiting_identity_review'")}
    for row in rows:
        if row['is_duplicate_of'] is None:
            art = Article.from_dict(row)
            reps.append(art)
            ref_by_key[art.zotero_key] = ('active', art.zotero_key)
    staged = [dict(record) for record in conn.execute("SELECT * FROM workflow_source_records WHERE state='staged' AND canonical_key IS NULL AND target_record_id IS NULL")]
    _fill_blank_payloads(conn, staged)
    active_reps, staged_ids = len(reps), []
    for record in staged:
        # awaiting_identity_review 的行不参与标题/模糊组：它只能经身份候选
        # 或更正命令进入文献表，不得被旧标题复核顺手激活。
        if record['id'] in awaiting:
            continue
        art = Article.from_dict(json.loads(record['article_json']))
        # Conflicting external IDs must remain distinct through the exact pass.
        art.raw['_generated_key'] = True
        reps.append(art)
        staged_ids.append(record['id'])
        ref_by_key[art.zotero_key] = ('record', record['id'])
    if compared is None:
        _, report = find_duplicates(reps, progress_callback=progress_callback)
    else:
        # 活动行和暂存行各成一组：后面「活动文献 + 本批」那一次只要补比新进的部分。
        compared.register(reps[:active_reps], 'active')
        if known is not None:
            # 库里已有的活动行之间早就比过：这一次只比新进的。
            known.seed(compared, reps[:active_reps])
        compared.register(reps[active_reps:], 'staged', keys=[('record', rid) for rid in staged_ids])
        _, report = find_duplicates(reps, progress_callback=progress_callback, compared=compared)
    # Feed all independent representatives to title review. DOI conflicts remain
    # explicit candidates even if the legacy exact DOI pass would collapse them.
    groups = title_groups(reps, {r['staged_key'] for r in staged if r['id'] in new_ids and r['id'] not in awaiting}, report.fuzzy_pairs)
    for group in groups:
        refs = {ref_by_key[m['zotero_key']] for m in group['members']}
        add_candidate(conn, refs, 'fuzzy' if group['normalized_title'].startswith('fuzzy:') else 'title')
    return {'new_record_ids': new_ids, 'note': report.note,
            'fuzzy_candidate_excess': len(report.fuzzy_pairs),
            'awaiting_identity_review_ids': awaiting_ids}


def record_target(conn: sqlite3.Connection, rid: str) -> tuple[str | None, str]:
    seen = set()
    while rid not in seen:
        seen.add(rid)
        row = conn.execute('SELECT canonical_key,target_record_id FROM workflow_source_records WHERE id=?', (rid,)).fetchone()
        if row is None:
            raise ValueError('Missing source record target.')
        if row[0]:
            return canonical(conn, row[0]), rid
        if not row[1]:
            return None, rid
        rid = row[1]
    raise ValueError('Source record target cycle requires review.')


def blocked(conn: sqlite3.Connection, rid: str, *, ignored_candidates: set[str] | None = None) -> bool:
    ignored_candidates = ignored_candidates or set()
    rows = conn.execute('''SELECT c.id FROM workflow_import_candidate_members m JOIN workflow_import_candidates c ON c.id=m.candidate_id
        WHERE m.ref_type='record' AND m.ref_id=? AND c.status IN ('pending','undecided')''', (rid,))
    return any(row[0] not in ignored_candidates for row in rows)


def dependency_blocked(conn: sqlite3.Connection, rid: str, *, ignored_candidates: set[str] | None = None) -> bool:
    """Check every staged dependency, including intermediate linked records."""
    seen = set()
    while rid is not None:
        if rid in seen:
            raise ValueError('Source record target cycle requires review.')
        seen.add(rid)
        if blocked(conn, rid, ignored_candidates=ignored_candidates):
            return True
        row = conn.execute('SELECT target_record_id FROM workflow_source_records WHERE id=?', (rid,)).fetchone()
        if row is None:
            raise ValueError('Missing source record target.')
        rid = row[0]
    return False


def refresh_statuses(conn: sqlite3.Connection) -> None:
    # IRL-1：hold_for_replacement 批次保持 'held'（普通激活接口拒绝），直到
    # 更正提交或用户撤回该暂存批。其余三态维持既有语义。
    # D1-29：未激活行撤回后源记录为 ``state='withdrawn'``，它既非待激活也非
    # 已激活；整批仅剩撤回行时不得算成 'active'（否则「已激活」是假的），
    # 保持 'staged'（pending_records 已按口径归零）。
    conn.execute('''UPDATE workflow_import_batches SET status=CASE
        WHEN status='held' THEN 'held'
        WHEN NOT EXISTS(SELECT 1 FROM workflow_import_members m JOIN workflow_source_records r ON r.id=m.record_id
                        WHERE m.batch_id=workflow_import_batches.id AND r.state='staged')
             AND EXISTS(SELECT 1 FROM workflow_import_members m JOIN workflow_source_records r ON r.id=m.record_id
                        WHERE m.batch_id=workflow_import_batches.id AND r.state='active') THEN 'active'
        WHEN EXISTS(SELECT 1 FROM workflow_import_members m JOIN workflow_source_records r ON r.id=m.record_id
                    WHERE m.batch_id=workflow_import_batches.id AND r.state='active') THEN 'partially_active'
        ELSE 'staged' END''')
    from coscreen import review_identity as identity
    if workflow.has_table(conn, 'workflow_import_occurrences'):
        identity.sync_occurrence_dispositions(conn)


class HeldForReplacementError(MergeError):
    """暂存批（或其共享源记录）只能经更正提交启用（结构化 409）。"""

    def __init__(self, message: str, *, params: dict | None = None):
        super().__init__(message, 'import_merge.held_for_replacement',
                         params=params, status=409)


#: 激活的那一刻清空两列的一条固定字面量语句（数据值走参数绑定）。
_BLANK_BOTH_COPIES = (
    "UPDATE workflow_source_records SET article_json='',original_json='' WHERE id=?")

_LOGGER = logging.getLogger(__name__)


def blank_activated_copies(conn: sqlite3.Connection, record_ids) -> None:
    """开关 ACTIVATED_COPIES_NOT_STORED 开着时：激活的那一刻不再留两份副本。

    必须在把记录写成 ``state='active'`` 的同一条事务里、这条记录的文献行已经
    建好之后调用。逐条拿 ``rebuilt_copies`` 按文献行现建一份，和两列里存着的
    逐字段核对：两列都对得上（本来就是空串也算对上）才把两列写成空串；有
    一列对不上、存着的文本解析不开、或者文献行建不出来，就一个字节不动，并
    在服务端日志里记一行（只有记录编号，不含文献内容）——这样「现建和存着的
    不一样」的记录在新导入里出现时不会悄悄丢数据。核对路上的解析失败一律按
    对不上处理，本函数不往外抛错。开关关着什么都不做，行为和从前一字不差。
    真的清空了至少一条之后，在同一个事务里把这间库的来源记录格式标记抬到
    ``source_record_format.MIN_READER``（任务包导出时据此抬 ``min_reader``；
    只升不降，标记一旦写下不因开关回退而擦掉）。
    """
    if not runtime_switches.ACTIVATED_COPIES_NOT_STORED:
        return
    wanted = [record_ids] if isinstance(record_ids, str) else [str(rid) for rid in record_ids]
    if not wanted:
        return
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    blanked_any = False
    for row in cursor.execute(_LISTED_COPY_ROWS, (dumps(wanted),)):
        if not row['article_json'] and not row['original_json']:
            continue
        blank = False
        if row['zotero_key'] is not None:
            try:
                working, original = rebuilt_copies(row, row)
                blank = (
                    (not row['article_json'] or json.loads(row['article_json']) == working)
                    and (not row['original_json'] or json.loads(row['original_json']) == original))
            except Exception:
                # raw_json 读不出来、存着的文本解析不开、行里缺列：都算对不上。
                blank = False
        if blank:
            conn.execute(_BLANK_BOTH_COPIES, (row['id'],))
            blanked_any = True
        else:
            _LOGGER.warning(
                'Source record %s keeps its stored payload copies: they could not '
                'be verified field by field against its article row.', row['id'])
    if blanked_any:
        source_record_format.mark_new_format(conn)


def _held_batches_for_records(conn: sqlite3.Connection, record_ids) -> list[str]:
    """引用这些源记录、且仍处于 hold_for_replacement 的批次。"""
    if not workflow.has_table(conn, 'workflow_import_batch_meta'):
        return []
    held = []
    for record_id in record_ids:
        row = conn.execute('''SELECT COUNT(*) FROM workflow_import_members m
            JOIN workflow_import_batch_meta bm ON bm.batch_id=m.batch_id
            WHERE m.record_id=? AND bm.hold_for_replacement=1''', (record_id,)).fetchone()
        if row and row[0]:
            held.append(record_id)
    return held


def activate(conn: sqlite3.Connection, db: Path, batch_id: str) -> dict:
    """Activate only resolved records in this batch; repeated calls add no work."""
    from coscreen import review_identity as identity
    if identity.held_for_replacement(conn, batch_id):
        # 契约 §2：替换暂存批只能经更正提交启用（或用户显式撤回该暂存批）。
        raise HeldForReplacementError(
            'This batch is held for replacement; activate it through a replacement correction.',
            params={'reason': 'batch_held'})
    # 源记录以 (source_id,digest,row_index) 跨批共享：同一内容被另一次（不带
    # hold 的）重导引用时，held 语义仍必须生效，否则普通激活会间接放行暂存
    # 内容（复审 N2）。此处按共享记录拦截并给出专门错误码。
    staged_ids = [row[0] for row in conn.execute(
        "SELECT DISTINCT r.id FROM workflow_source_records r "
        "JOIN workflow_import_members m ON m.record_id=r.id "
        "WHERE m.batch_id=? AND r.state='staged'", (batch_id,))]
    if _held_batches_for_records(conn, staged_ids):
        raise HeldForReplacementError(
            'A record of this batch is held by a pending replacement; activate it '
            'through the replacement correction.',
            params={'reason': 'records_held'})
    records = conn.execute('''SELECT DISTINCT r.* FROM workflow_source_records r JOIN workflow_import_members m ON m.record_id=r.id
                             WHERE m.batch_id=? AND r.state='staged' ORDER BY r.created_at,m.file_index,r.row_index''', (batch_id,)).fetchall()
    if not records:
        return {'activated_new': 0, 'activated_source_records': 0}
    batch_ids = {r['id'] for r in records}
    added = linked = 0
    for record in records:
        rid = record['id']
        if dependency_blocked(conn, rid):
            continue
        key, root = record_target(conn, rid)
        # Cross-batch roots must be explicitly activated in their own batch.
        if key is None:
            if root not in batch_ids:
                continue
            data = working_copy(conn, root)
            if conn.execute('SELECT 1 FROM articles WHERE zotero_key=?', (data['zotero_key'],)).fetchone():
                raise ValueError('Staged article key now exists. Refresh and review before activation.')
            article = Article.from_dict(data)
            # No upsert on activation: existing work can never be refreshed.
            summary = articles_db.upsert_articles(db, [article], [], conn=conn, preserve_existing=True)
            added += summary.n_new
            key = article.zotero_key
            conn.execute('UPDATE workflow_source_records SET canonical_key=? WHERE id=?', (key, root))
        proposal(conn, rid, key)
        proposal_row = conn.execute('SELECT action FROM workflow_import_metadata WHERE record_id=?', (rid,)).fetchone()
        if proposal_row and proposal_row[0] is None:
            continue
        workflow.associate_sources(db, [key], [record['source_id']], conn=conn)
        conn.execute("UPDATE workflow_source_records SET state='active',canonical_key=? WHERE id=?", (key, rid))
        blank_activated_copies(conn, [rid])
        linked += 1
    if added or linked:
        refresh_statuses(conn)
        # T1-G / D1-82 §4.3：文章行刚被写完，同事务刷新这些报告的字段来源行。
        from coscreen import review_field_provenance as field_prov
        field_prov.refresh_for_batch(conn, batch_id)
        workflow.bump_catalog_revision(db, conn=conn)
    return {'activated_new': added, 'activated_source_records': linked}


def _occupied_identity_dois(conn: sqlite3.Connection, *, exclude_key: str | None = None) -> dict:
    """任务内已入任务文献的身份 DOI → zotero_key（撞号守卫用）。"""
    occupied = {}
    for row in conn.execute(
            "SELECT zotero_key,doi FROM articles "
            "WHERE is_duplicate_of IS NULL AND doi IS NOT NULL AND doi!=''"):
        if exclude_key is not None and row['zotero_key'] == exclude_key:
            continue
        ident = _identity_doi(row['doi'])
        if ident:
            occupied.setdefault(ident, row['zotero_key'])
    return occupied


def _doi_block_reason(value, occupied: dict) -> str | None:
    """待写入 DOI 的守卫结论：期刊样式 / 已被另一篇已入任务文献占用。"""
    if is_journal_pattern_doi(value or ''):
        return 'journal_pattern'
    ident = _identity_doi(value or '')
    return 'occupied' if ident and ident in occupied else None


def _doi_collision(field: str, value, reason: str, occupied: dict) -> dict:
    entry = {'field': field, 'doi': value, 'reason': reason}
    if reason == 'occupied':
        entry['occupied_by'] = occupied.get(_identity_doi(value or ''))
    return entry


def _write_articles(conn: sqlite3.Connection, key: str, meta: dict) -> None:
    conn.execute(
        'UPDATE articles SET item_type=?,title=?,authors=?,journal=?,year=?,doi=?,'
        'abstract=?,url=? WHERE zotero_key=?',
        [meta.get(field) for field in METADATA_FIELDS] + [key])


def _write_articles_keeping_copies(conn: sqlite3.Connection, key: str, meta: dict) -> None:
    """改文献行题录之前，先把引用它的记录的两份副本按改之前的值存回空白列。"""
    from coscreen import source_record_storeback
    source_record_storeback.store_back_article_copies(conn, [key])
    _write_articles(conn, key, meta)


def _log_field_merge(conn, *, batch_id, candidate_id, keeper_kind, keeper_ref, field,
                     before_value, after_value, source_record_id, decision_source,
                     applied, conflict, ai_suggestion_id, actor) -> None:
    conn.execute(
        'INSERT INTO workflow_import_field_merges(batch_id,candidate_id,keeper_kind,'
        'keeper_ref,field,before_value,after_value,source_record_id,decision_source,'
        'applied,conflict,ai_suggestion_id,actor_id,created_at) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (batch_id, candidate_id, keeper_kind, keeper_ref, field, before_value,
         after_value, source_record_id, decision_source, 1 if applied else 0,
         1 if conflict else 0, ai_suggestion_id, actor, now()))


def apply_keeper_fill(conn: sqlite3.Connection, *, batch_id: str, candidate_id: str,
                      actor: str, keeper_kind: str, keeper_ref: str,
                      keeper_meta: dict, merged: list[dict],
                      conflict_picks: dict | None = None,
                      ai_suggestion_id: str | None = None) -> dict:
    """只补空 + 冲突选择 + DOI 守卫 + 逐字段留痕（保留条目为已入任务文献或待审记录）。

    ``keeper_meta`` 是操作前的保留条目题录（规划依据）；落笔前逐字段复核当前值
    （仍为空 / 仍等于操作前值），不满足则该字段跳过并报告，绝不覆盖他人改动。
    """
    summary = {'articles': 0, 'fields': {}, 'doi_collision': [], 'skipped': []}
    merged = [m for m in (merged or []) if m.get('record_id')]
    member_ids = {m['record_id'] for m in merged}
    picks = dict(conflict_picks or {})
    for field, pick in picks.items():
        if field not in METADATA_FIELDS:
            raise MergeError('Unknown metadata field in conflict_picks: %s' % field,
                             'import_merge.conflict_pick_invalid_field',
                             params={'field': field}, status=400)
        if pick != 'keeper' and pick not in member_ids:
            raise MergeError(
                'conflict_picks must reference the keeper or a merged record of this group.',
                'import_merge.conflict_pick_invalid_member',
                params={'field': field}, status=400)
    if not merged:
        return summary
    # 多被合并者：完整度降序 + 原顺序（稳定排序）决定取值优先级。
    ordered = sorted(merged, key=lambda item: completeness(item.get('article') or {}),
                     reverse=True)
    occupied = _occupied_identity_dois(
        conn, exclude_key=keeper_ref if keeper_kind == 'active' else None)
    writes, trail = [], []
    for field in METADATA_FIELDS:
        keeper_value = keeper_meta.get(field)
        if is_blank(keeper_value):
            chosen = next((item for item in ordered
                           if not is_blank((item.get('article') or {}).get(field))), None)
            if chosen is None:
                continue
            value = (chosen.get('article') or {}).get(field)
            if field == 'doi':
                reason = _doi_block_reason(value, occupied)
                if reason:
                    summary['doi_collision'].append(_doi_collision(field, value, reason, occupied))
                    continue
            distinct = {(item.get('article') or {}).get(field) for item in ordered
                        if not is_blank((item.get('article') or {}).get(field))}
            writes.append({'field': field, 'value': value,
                           'source_record_id': chosen['record_id'],
                           'decision_source': 'rule', 'conflict': len(distinct) > 1})
            for other in ordered:
                if other is chosen:
                    continue
                other_value = (other.get('article') or {}).get(field)
                if is_blank(other_value) or other_value == value:
                    continue
                trail.append({'field': field, 'value': None,
                              'source_record_id': other['record_id'],
                              'decision_source': 'rule', 'conflict': True})
            continue
        pick = picks.get(field)
        if not pick or pick == 'keeper':
            continue
        member = next(item for item in ordered if item['record_id'] == pick)
        value = (member.get('article') or {}).get(field)
        if is_blank(value):
            continue
        if field == 'doi':
            reason = _doi_block_reason(value, occupied)
            if reason:
                summary['doi_collision'].append(_doi_collision(field, value, reason, occupied))
                continue
        writes.append({'field': field, 'value': value, 'source_record_id': pick,
                       'decision_source': 'ai_prefill' if ai_suggestion_id else 'human',
                       'conflict': True})
    if not writes:
        return summary
    if keeper_kind == 'active':
        row = conn.execute('SELECT * FROM articles WHERE zotero_key=?', (keeper_ref,)).fetchone()
        if row is None:
            raise KeyError('Keeper article not found.')
        current = dict(row)
    else:
        try:
            current = working_copy(conn, keeper_ref)
        except KeyError:
            raise KeyError('Keeper source record not found.') from None
    written = dict(current)
    applied_fields = set()
    for write in writes:
        now_value = current.get(write['field'])
        unchanged = (is_blank(now_value) if write['decision_source'] == 'rule'
                     else now_value == keeper_meta.get(write['field']))
        if not unchanged:
            summary['skipped'].append({'field': write['field'], 'reason': 'changed_by_other'})
            continue
        written[write['field']] = write['value']
        applied_fields.add(write['field'])
        summary['fields'][write['field']] = summary['fields'].get(write['field'], 0) + 1
    if applied_fields:
        if keeper_kind == 'active':
            # 改文献行题录之前，先把引用它的记录的两份副本按改之前的值存回空白列。
            from coscreen import source_record_storeback
            source_record_storeback.store_back_article_copies(conn, [keeper_ref])
            _write_articles(conn, keeper_ref, written)
            # 终审 #22（用户 2026-11-09 裁定）：补空改写属主库 articles 后必须
            # 同步发布 metadata acceptance（与 decide_metadata 两条写路径同口径，
            # revision 取当前 catalog_revision——articles 的 AFTER UPDATE 触发器
            # 已在上一句内把目录版本抬起）。否则补空之后才首次同步目录的成员
            # （新受邀/成员库重建）会被旧 acceptance 把补全字段冲回 NULL，且被记
            # 为已应用该 revision。待审记录保留者尚无 articles 行、acceptance 无
            # 从挂键：其补全随激活后的 articles 行走正常目录同步，不在此发布。
            first_source = next(write['source_record_id'] for write in writes
                                if write['field'] in applied_fields)
            _publish_metadata_acceptance(conn, keeper_ref, first_source, written)
        else:
            # 改待审保留者的工作副本之前，先把它的原始副本存回（列有内容时不重写）。
            from coscreen import source_record_storeback
            source_record_storeback.store_back_original_copies(conn, [keeper_ref])
            conn.execute('UPDATE workflow_source_records SET article_json=? WHERE id=?',
                         (dumps(written), keeper_ref))
        summary['articles'] = 1
        for write in writes:
            if write['field'] not in applied_fields:
                continue
            _log_field_merge(
                conn, batch_id=batch_id, candidate_id=candidate_id,
                keeper_kind=keeper_kind, keeper_ref=keeper_ref, field=write['field'],
                before_value=keeper_meta.get(write['field']), after_value=write['value'],
                source_record_id=write['source_record_id'],
                decision_source=write['decision_source'], applied=True,
                conflict=write['conflict'], ai_suggestion_id=ai_suggestion_id, actor=actor)
            for other in trail:
                if other['field'] != write['field']:
                    continue
                _log_field_merge(
                    conn, batch_id=batch_id, candidate_id=candidate_id,
                    keeper_kind=keeper_kind, keeper_ref=keeper_ref, field=other['field'],
                    before_value=keeper_meta.get(other['field']), after_value=None,
                    source_record_id=other['source_record_id'],
                    decision_source=other['decision_source'], applied=False,
                    conflict=other['conflict'], ai_suggestion_id=ai_suggestion_id,
                    actor=actor)
    return summary


def _candidate_merged_members(conn: sqlite3.Connection, members: list[dict],
                              keeper_record_id: str | None) -> list[dict]:
    """被合并成员（保留者之外的 record 成员），按导入顺序（原顺序）排列。"""
    wanted = [member['ref_id'] for member in members
              if member['ref_type'] == 'record' and member['ref_id'] != keeper_record_id]
    rows = {}
    for ref_id in wanted:
        row = conn.execute(
            'SELECT created_at,row_index FROM workflow_source_records WHERE id=?',
            (ref_id,)).fetchone()
        if row is not None:
            rows[ref_id] = row
    copies = record_copies(conn, list(rows)) if rows else {}
    file_order = import_order(conn, list(rows))
    merged = []
    for member in members:
        if member['ref_type'] != 'record' or member['ref_id'] == keeper_record_id:
            continue
        row = rows.get(member['ref_id'])
        if row is None:
            continue
        merged.append({'record_id': member['ref_id'],
                       'article': copies[member['ref_id']]['article_json'],
                       '_order': (str(row[0] or ''), file_order.get(member['ref_id'], -1),
                                  int(row[1] or 0), member['ref_id'])})
    merged.sort(key=lambda item: item['_order'])
    for item in merged:
        item.pop('_order', None)
    return merged


def decide_candidate(conn: sqlite3.Connection, batch_id: str, cid: str, status: str,
                     actor: str, keeper_key: str | None, keeper_record_id: str | None,
                     *, conflict_picks: dict | None = None,
                     ai_suggestion_id: str | None = None,
                     basis: str | None = None) -> dict | None:
    candidate = candidate_row(conn, batch_id, cid)
    members = candidate['members']
    record_ids = {m['ref_id'] for m in members if m['ref_type'] == 'record'}
    active_keys = {canonical(conn, m['ref_id']) for m in members if m['ref_type'] == 'active'}
    for rid in record_ids:
        resolved_key, _ = record_target(conn, rid)
        if resolved_key:
            active_keys.add(resolved_key)
    if candidate['status'] == status and candidate.get('keeper_key') == keeper_key and candidate.get('keeper_record_id') == keeper_record_id:
        return
    if any(conn.execute("SELECT 1 FROM workflow_source_records WHERE id=? AND state='active'", (rid,)).fetchone() for rid in record_ids):
        raise ValueError('This review already has activated records; its saved decision cannot be changed.')
    if candidate['status'] == 'duplicate':
        raise ValueError('A confirmed duplicate resolution is final; its keeper cannot be changed.')
    fill = None
    if status == 'duplicate':
        if bool(keeper_key) == bool(keeper_record_id):
            raise ValueError('Choose exactly one keeper_key or keeper_record_id.')
        if len(active_keys) > 1:
            raise ValueError('Merging existing active records could combine independent saved work. Keep them separate and review only new records.')
        if active_keys:
            if keeper_key not in active_keys or keeper_record_id:
                raise ValueError('Keep the existing active article so its saved work remains available.')
        elif keeper_key or keeper_record_id not in record_ids:
            raise ValueError('Keeper must be a staged member of this candidate.')
        if keeper_record_id:
            keeper = conn.execute('SELECT canonical_key,target_record_id FROM workflow_source_records WHERE id=?', (keeper_record_id,)).fetchone()
            if keeper[0] or keeper[1]:
                raise ValueError('Choose the independent canonical staged representative as keeper.')
        # Freeze all members (including keepers) of every previous confirmed
        # duplicate graph. Overlapping reviews may add new links to that graph,
        # but may not redirect any of its existing nodes through another keeper.
        frozen = {row[0] for row in conn.execute('''SELECT DISTINCT m.ref_id
            FROM workflow_import_candidate_members m JOIN workflow_import_candidates c ON c.id=m.candidate_id
            WHERE m.ref_type='record' AND c.status='duplicate' ''')}
        changes = []
        for rid in record_ids:
            if rid == keeper_record_id:
                continue
            current = conn.execute('SELECT canonical_key,target_record_id FROM workflow_source_records WHERE id=?', (rid,)).fetchone()
            intended = (keeper_key, keeper_record_id)
            if tuple(current) == intended:
                continue
            if rid in frozen:
                raise ValueError('This resolution would rewrite a previously confirmed duplicate relationship. Keep its existing keeper or leave this candidate unresolved.')
            changes.append(rid)
        # Validate the complete change set before writing any target or proposal.
        #
        # 只补空（B3）：先对保留条目做补空/冲突选择（含 DOI 守卫与逐字段留痕），
        # 再写目标指针——这样随后 proposal() 比较的是补空后的保留条目，不会为
        # 已被补入的同一值生成多余的「信息差异」提案。
        if keeper_key:
            keeper_ref = canonical(conn, keeper_key)
            keeper_row = conn.execute('SELECT * FROM articles WHERE zotero_key=?',
                                      (keeper_ref,)).fetchone()
            if keeper_row is None:
                raise KeyError('Keeper article not found.')
            keeper_meta, keeper_kind = dict(keeper_row), 'active'
        else:
            try:
                keeper_meta = working_copy(conn, keeper_record_id)
            except KeyError:
                raise KeyError('Keeper source record not found.') from None
            keeper_kind, keeper_ref = 'record', keeper_record_id
        fill = apply_keeper_fill(
            conn, batch_id=batch_id, candidate_id=cid, actor=actor,
            keeper_kind=keeper_kind, keeper_ref=keeper_ref, keeper_meta=keeper_meta,
            merged=_candidate_merged_members(conn, members, keeper_record_id),
            conflict_picks=conflict_picks, ai_suggestion_id=ai_suggestion_id)
        for rid in changes:
            conn.execute('UPDATE workflow_source_records SET canonical_key=?,target_record_id=?,outcome=? WHERE id=?',
                         (keeper_key, keeper_record_id, 'confirmed_duplicate', rid))
            if keeper_key:
                proposal(conn, rid, keeper_key)
    conn.execute('UPDATE workflow_import_candidates SET status=?,keeper_key=?,keeper_record_id=?,decided_by=?,updated_at=? WHERE id=?',
                 (status, keeper_key if status == 'duplicate' else None, keeper_record_id if status == 'duplicate' else None, actor, now(), cid))
    _record_identity_decision(conn, batch_id, cid, status, actor, record_ids, keeper_key,
                              keeper_record_id, basis=basis)
    # 人工判定后立即刷新 occurrence 处置投影（复审 N3）：能力位/计数与真实状态
    # 一致，否则待核数会一直多报 1。
    from coscreen import review_identity as identity
    if workflow.has_table(conn, 'workflow_import_occurrences'):
        identity.sync_occurrence_dispositions(conn, batch_id)
    # T1-G / D1-82 §4.3 收口点②：候选决定 + 保留者补空之后刷新受影响报告的
    # 字段来源（补空可能改了 articles 的列，值比对据此重算来源归属）。
    from coscreen import review_field_provenance as field_prov
    field_prov.refresh_for_records(conn, record_ids)
    if status == 'duplicate' and fill and any(
            fill.get(key) for key in ('articles', 'fields', 'doi_collision', 'skipped')):
        return {'merge_fill': fill}
    return None


def _record_identity_decision(conn, batch_id, cid, status, actor, record_ids, keeper_key,
                              keeper_record_id, *, basis: str | None = None) -> None:
    """人工身份确认持久化（D1-2/I07）：依据、准则版本、报告 ID 与来源映射。

    只写 ``confirmed_different_report`` / ``confirmed_same_report`` 两类事件；
    后续重导按 ``review_identity.prior_report_for_record_tokens`` 读取并强制
    重新交人工，AI 建议与自动线索都写不出这两类 action。
    """
    from coscreen import review_identity as identity
    if not workflow.has_table(conn, 'workflow_import_identity_events'):
        return
    action = ('confirmed_different_report' if status == 'not_duplicate'
              else 'confirmed_same_report' if status == 'duplicate' else None)
    if action is None:
        return
    keeper_ref = keeper_key or None
    if keeper_record_id:
        keeper_ref, _root = record_target(conn, keeper_record_id)
    # 任务书 §3.1 第 5 条：保留每次确认的依据、准则版本、报告 ID 与来源映射。
    # keeper 报告 ID 记在 identity_token 的第二段（report:<key>），自由文本依据
    # 走事件表新增的 basis 列（缺省为人工确认口径的固定文本）。
    reason_codes = ['human_identity_confirmation']
    if keeper_ref:
        reason_codes.append('keeper_report:%s' % keeper_ref)
    basis_text = (basis or '').strip() or 'human_identity_confirmation'
    wanted = sorted(record_ids)
    stored = {}
    if wanted:
        stored = {row[0]: row[1] for row in conn.execute(
            'SELECT id,article_json FROM workflow_source_records '
            'WHERE id IN (SELECT value FROM json_each(?))', (dumps(wanted),))}
    copies = {}
    blank = [rid for rid in wanted if rid in stored and not stored[rid]]
    if blank:
        try:
            copies = record_copies(conn, blank)
        except CopiesNotStored:
            # 空列又没有文献行可现建的记录：逐条再试，建不出的照原来的退路当空。
            for rid in blank:
                try:
                    copies[rid] = {'article_json': working_copy(conn, rid)}
                except CopiesNotStored:
                    pass
    for rid in wanted:
        if rid not in stored:
            continue
        text = stored[rid]
        if text:
            try:
                data = json.loads(text)
            except (TypeError, ValueError):
                data = {}
        else:
            data = copies.get(rid, {}).get('article_json', {})
        tokens = identity.record_identity_tokens(data)
        occurrence = conn.execute('''SELECT occurrence_id FROM workflow_import_occurrences
            WHERE record_id=? ORDER BY created_at,occurrence_id LIMIT 1''', (rid,)).fetchone()
        for token in tokens or [None]:
            identity.write_event(
                conn, action=action, occurrence_id=(occurrence[0] if occurrence else None),
                batch_id=batch_id, record_id=rid, identity_token=token,
                peer_record_id=keeper_record_id, actor_id=actor,
                basis=basis_text,
                reason_codes=reason_codes,
                conflict_fields=json.loads(conn.execute(
                    'SELECT conflict_fields FROM workflow_import_candidates WHERE id=?',
                    (cid,)).fetchone()[0] or '[]'))


def _metadata_doi_guard(conn: sqlite3.Connection, key: str, current_value,
                        incoming_value) -> tuple[str | None, str | None]:
    """信息差异采纳时的 DOI 守卫：返回（原因, 占用方 zotero_key）。"""
    if is_journal_pattern_doi(incoming_value or ''):
        return 'journal_pattern', None
    ident = _identity_doi(incoming_value or '')
    if not ident or ident == _identity_doi(current_value or ''):
        return None, None
    occupied = _occupied_identity_dois(conn, exclude_key=key)
    if ident in occupied:
        return 'occupied', occupied.get(ident)
    return None, None


def _publish_metadata_acceptance(conn: sqlite3.Connection, key: str, rid: str, meta: dict) -> None:
    revision = conn.execute(
        'SELECT catalog_revision FROM workflow_state WHERE singleton=1').fetchone()[0]
    conn.execute('''INSERT INTO workflow_metadata_acceptances VALUES(?,?,?,?) ON CONFLICT(zotero_key)
        DO UPDATE SET revision=excluded.revision,metadata_json=excluded.metadata_json,record_id=excluded.record_id''',
        (key, revision, dumps(metadata(meta)), rid))


def decide_metadata(conn: sqlite3.Connection, batch_id: str, rid: str, action: str, actor: str,
                    *, picks: dict | None = None) -> dict | None:
    if not conn.execute('SELECT 1 FROM workflow_import_members WHERE batch_id=? AND record_id=?', (batch_id, rid)).fetchone():
        raise KeyError('Source record not in this batch.')
    row = conn.execute('SELECT * FROM workflow_import_metadata WHERE record_id=?', (rid,)).fetchone()
    if row is None:
        raise KeyError('No metadata proposal for this source record.')
    if row['action'] == action:
        # 终审 #26（用户 2026-11-09 裁定）：同 action 重复提交 = 幂等 noop——
        # 不报错、不写库（policy_version 不增、不记撤销），但响应携带结构化
        # 标记 metadata_noop=True，前端据此提示「上次选择未变更」。不同 action
        # 仍走下方「already reviewed」409（现状不变）。
        return {'metadata_noop': True}
    if row['action'] is not None:
        raise ValueError('This metadata proposal has already been reviewed.')
    key = canonical(conn, row['canonical_key'])
    current = dict(conn.execute('SELECT * FROM articles WHERE zotero_key=?', (key,)).fetchone())
    incoming = json.loads(row['incoming_json'])
    collision = []
    if action == 'accept_incoming':
        if metadata(current) != metadata(json.loads(row['before_json'])):
            raise ValueError('Canonical metadata changed after this proposal. Keep the current metadata and submit a fresh proposal.')
        written = dict(current)
        for field in METADATA_FIELDS:
            value = incoming.get(field)
            if field == 'doi':
                reason, occupied_by = _metadata_doi_guard(conn, key, current.get('doi'), value)
                if reason:
                    collision.append(_doi_collision(
                        field, value, reason,
                        {_identity_doi(value or ''): occupied_by} if occupied_by else {}))
                    continue
            written[field] = value
        _write_articles_keeping_copies(conn, key, written)
        _publish_metadata_acceptance(conn, key, rid, written)
    elif action == 'field_picks':
        if metadata(current) != metadata(json.loads(row['before_json'])):
            raise ValueError('Canonical metadata changed after this proposal. Keep the current metadata and submit a fresh proposal.')
        picks = dict(picks or {})
        for field in picks:
            if field not in METADATA_FIELDS:
                raise MergeError('Unknown metadata field in picks: %s' % field,
                                 'import_merge.metadata_pick_invalid_field',
                                 params={'field': field}, status=400)
        written = dict(current)
        for field in METADATA_FIELDS:
            if picks.get(field) != 'incoming':
                continue
            value = incoming.get(field)
            if field == 'doi':
                reason, occupied_by = _metadata_doi_guard(conn, key, current.get('doi'), value)
                if reason:
                    collision.append(_doi_collision(
                        field, value, reason,
                        {_identity_doi(value or ''): occupied_by} if occupied_by else {}))
                    continue
            written[field] = value
        _write_articles_keeping_copies(conn, key, written)
        _publish_metadata_acceptance(conn, key, rid, written)
    else:
        written = current
    conn.execute('UPDATE workflow_import_metadata SET action=?,accepted_json=?,decided_by=?,decided_at=? WHERE record_id=?',
                 (action, dumps(metadata(written)), actor, now(), rid))
    # T1-G / D1-82 §4.3 收口点③：接受元数据（含 AI 预填的采纳）之后刷新该报告
    # 的字段来源。``keep_existing`` 不改文章行，刷新是幂等的、不会误报。
    from coscreen import review_field_provenance as field_prov
    field_prov.refresh_provenance(conn, key)
    return {'doi_collision': collision} if collision else None


def batch_summary(conn: sqlite3.Connection, bid: str) -> dict:
    batch = conn.execute('SELECT * FROM workflow_import_batches WHERE id=?', (bid,)).fetchone()
    if batch is None:
        raise KeyError('Import batch not found.')
    # D1-29：撤回未激活行会把源记录置 ``state='withdrawn'``——它已离开待激活，
    # 不再计入待审/已激活面（raw_source_records 与评审投影同口径），历史读取
    # 仍经 occurrence 明细。
    records = conn.execute('''SELECT DISTINCT r.* FROM workflow_source_records r JOIN workflow_import_members m ON m.record_id=r.id WHERE m.batch_id=? AND r.state!='withdrawn' ''', (bid,)).fetchall()
    proposals = conn.execute('''SELECT p.action FROM workflow_import_metadata p WHERE p.record_id IN
                              (SELECT record_id FROM workflow_import_members WHERE batch_id=?)''', (bid,)).fetchall()
    candidates = candidate_rows(conn, bid, include_members=False)
    # perf 段7·run3：原实现对每条记录逐条调 record_target()/首批次查询
    # （本基准 126 条 ≈ 330 次 SQL）。改为批量预取 + 内存解析，链式语义
    # （canonical 别名链、target 链、环检测、ValueError 文案）与
    # record_target/canonical 逐位一致，由基准门禁哈希与测试钉。
    _chain = {r['id']: (r['canonical_key'], r['target_record_id']) for r in records}

    def _row(rid: str):
        if rid not in _chain:
            fetched = conn.execute(
                'SELECT canonical_key,target_record_id FROM workflow_source_records WHERE id=?',
                (rid,)).fetchone()
            if fetched is None:
                raise ValueError('Missing source record target.')
            _chain[rid] = (fetched[0], fetched[1])
        return _chain[rid]

    _dup_of: dict[str, str | None] = {}

    def _canon(key: str) -> str:
        seen = set()
        while key not in seen:
            seen.add(key)
            if key not in _dup_of:
                row = conn.execute('SELECT is_duplicate_of FROM articles WHERE zotero_key=?',
                                   (key,)).fetchone()
                if row is None:
                    raise ValueError('Canonical article no longer exists; refresh the import review.')
                _dup_of[key] = row[0]
            nxt = _dup_of[key]
            if nxt is None:
                return key
            key = nxt
        raise ValueError('Existing duplicate identity cycle requires manual repair.')

    def _target(rid: str) -> tuple[str | None, str]:
        seen = set()
        while rid not in seen:
            seen.add(rid)
            key, nxt = _row(rid)
            if key:
                return _canon(key), rid
            if not nxt:
                return None, rid
            rid = nxt
        raise ValueError('Source record target cycle requires review.')

    roots = {_target(r['id']) for r in records}
    # Current cumulative provenance counts, distinct from each activation call's deltas.
    # A retained source row can belong to later reimports; attribute new roots only
    # to their first batch, never count the same introduced article again.
    # 首批次：按**本批成员的 record_id 集**收域的 JOIN 预取（record_id → 按
    # (created_at,rowid) 字典序最小的 batch_id），替代逐记录 LIMIT 1 查询；
    # 取小序与 SQL 的 ORDER BY 语义一致。sec29 收域后语义不变（归属判定只
    # 依赖本批 record 的成员行）。sec29b（复审#4）口径修正：无 record_id
    # 索引时 SQLite 计划外层仍是 SCAN m（配子查询物化 + Bloom filter）——
    # 收域收紧的是**候选集与语义保证**，并非消除全表扫描本身；members 表
    # 巨大的任务可再补 record_id 索引收量级。
    _first_batch: dict[str, str] = {}
    for member_id, batch_id, created, rowid in conn.execute(
            '''SELECT m.record_id, b.id, b.created_at, b.rowid FROM workflow_import_members m
               JOIN workflow_import_batches b ON b.id=m.batch_id
               WHERE m.record_id IN
                   (SELECT record_id FROM workflow_import_members WHERE batch_id=?)''',
            (bid,)):
        held = _first_batch.get(member_id)
        if held is None or (created, rowid) < held[0]:
            _first_batch[member_id] = ((created, rowid), batch_id)
    _first_batch = {rid: pair[1] for rid, pair in _first_batch.items()}
    introduced = set()
    for row in records:
        if (row['state'] != 'active' or row['target_record_id'] is not None
                or row['outcome'] not in ('new', 'identity_conflict')
                or row['canonical_key'] not in (row['staged_key'], row['incoming_key'])):
            continue
        if _first_batch.get(row['id']) == bid:
            introduced.add(row['canonical_key'])
    screening_total = conn.execute('''SELECT COUNT(*) FROM articles a WHERE a.is_duplicate_of IS NULL
        AND NOT EXISTS (SELECT 1 FROM title_duplicate_members m
        JOIN title_duplicate_reviews r ON r.review_id=m.review_id
        WHERE m.zotero_key=a.zotero_key AND m.imported_in_batch=1
        AND r.status IN ('pending','undecided'))''').fetchone()[0]
    summary = {**dict(batch), 'batch_id': bid, 'staged': any(r['state'] == 'staged' for r in records),
            'raw_source_records': len(records),
            'input_rows': conn.execute('SELECT COUNT(*) FROM workflow_import_members WHERE batch_id=?', (bid,)).fetchone()[0],
            'canonical_unique': len({key or root for key, root in roots}),
            'staged_new': len({root for key, root in roots if key is None}),
            'existing_source_links': sum(r['canonical_key'] is not None for r in records),
            'metadata_review_count': sum(p['action'] is None for p in proposals),
            'candidate_groups': len(candidates),
            'pending_candidate_groups': sum(c['status'] in ('pending', 'undecided') for c in candidates),
            'pending_records': sum(r['state'] == 'staged' for r in records),
            'active_records': sum(r['state'] == 'active' for r in records),
            'activated_new_total': len(introduced),
            'activated_source_records_total': sum(r['state'] == 'active' for r in records),
            'current_screening_total': screening_total,
            'files': [dict(f) for f in conn.execute('SELECT * FROM workflow_import_files WHERE batch_id=? ORDER BY file_index', (bid,))]}
    # IRL-1 B1：occurrence 口径的处置计数与文件摘要（契约 §1）。迁移 10 之前
    # 建出来的旧库在只读路径上按源记录状态兜底，不因缺表 500。
    from coscreen import review_identity as identity
    if workflow.has_table(conn, 'workflow_import_occurrences'):
        summary['disposition_counts'] = identity.disposition_counts(conn, bid)
        summary['files'] = identity.file_summaries(conn, bid)
        summary['awaiting_identity_review_count'] = summary['disposition_counts']['awaiting_identity_review']
        summary['unknown_provenance_count'] = sum(
            f['unknown_provenance_count'] for f in summary['files'])
        meta = identity.batch_meta(conn, bid)
        summary['search_run_id'] = meta.get('search_run_id')
        summary['hold_for_replacement'] = bool(meta.get('hold_for_replacement'))
        summary['parse_failed_count'] = meta.get('parse_failed_count')
    else:
        # 读路径兜底：未升级库只给旧字段，未知一律 None（不当零）。
        summary['disposition_counts'] = None
        summary['files'] = [{**f, 'file_id': None, 'archive_state': 'available',
                             'search_run_id': None} for f in summary['files']]
        summary['awaiting_identity_review_count'] = None
        summary['unknown_provenance_count'] = None
        summary['search_run_id'] = None
        summary['hold_for_replacement'] = False
        summary['parse_failed_count'] = None
    return summary


def candidate_rows(conn: sqlite3.Connection, bid: str, *, include_members: bool = True,
                   limit: int | None = None, offset: int = 0, candidate_id: str | None = None) -> list[dict]:
    rows = conn.execute('''WITH RECURSIVE related(id) AS (
        SELECT record_id FROM workflow_import_members WHERE batch_id=?
        UNION SELECT r.target_record_id FROM workflow_source_records r JOIN related x ON r.id=x.id WHERE r.target_record_id IS NOT NULL)
        SELECT DISTINCT c.* FROM workflow_import_candidates c
        JOIN workflow_import_candidate_members cm ON cm.candidate_id=c.id AND cm.ref_type='record'
        JOIN related x ON x.id=cm.ref_id ORDER BY c.created_at,c.id''', (bid,)).fetchall()
    if candidate_id is not None:
        rows = [row for row in rows if row["id"] == candidate_id]
    if limit is not None:
        rows = rows[offset:offset + limit]
    if not include_members:
        return [dict(row) for row in rows]
    result = []
    for row in rows:
        members = []
        for member in conn.execute('SELECT * FROM workflow_import_candidate_members WHERE candidate_id=? ORDER BY ref_type,ref_id', (row['id'],)):
            data = dict(member)
            if member['ref_type'] == 'active':
                a = conn.execute('SELECT * FROM articles WHERE zotero_key=?', (member['ref_id'],)).fetchone()
                data['article'] = dict(a) if a else None
            else:
                a = conn.execute('SELECT * FROM workflow_source_records WHERE id=?', (member['ref_id'],)).fetchone()
                data['record'] = public_record(conn, dict(a)) if a else None
            members.append(data)
        result.append({**dict(row), 'review_id': row['id'], 'members': members})
    return result


def candidate_row(conn: sqlite3.Connection, bid: str, cid: str) -> dict:
    for row in candidate_rows(conn, bid, candidate_id=cid):
        if row['id'] == cid:
            return row
    raise KeyError('Candidate not in this batch.')


def public_record(conn: sqlite3.Connection, row: dict) -> dict:
    result = dict(row)
    result['record_id'] = row['id']
    key, root = record_target(conn, row['id'])
    result['resolved_canonical_key'] = key
    result['resolved_target_record_id'] = root
    payloads, copies = {}, None
    for field in ('original_json', 'article_json'):
        text = row.get(field)
        if text:
            payloads[field] = json.loads(text)
            continue
        # 列是空串（已压缩的已激活记录）：按文献行现建，再按写列所用的同一个
        # 序列化函数定稿；确实建不出来（没有文献行）不在这里吞，让入口报错。
        if copies is None:
            copies = record_copies(conn, row['id'])
        payloads[field] = json.loads(dumps(copies[row['id']][field]))
    result['row_locator'] = ('csv-row:' + str(row['row_index'] + 1) if payloads['article_json'].get('source_format') == 'csv' else 'record:' + str(row['row_index']))
    for field in ('original_json', 'article_json'):
        result.pop(field)
        result[field.removesuffix('_json')] = payloads[field]
    proposal_row = conn.execute('SELECT * FROM workflow_import_metadata WHERE record_id=?', (row['id'],)).fetchone()
    result['metadata'] = dict(proposal_row) if proposal_row else None
    if result['metadata']:
        for field in ('before_json', 'incoming_json', 'accepted_json'):
            value = result['metadata'].pop(field)
            result['metadata'][field.removesuffix('_json')] = json.loads(value) if value else None
    result['candidate_statuses'] = [dict(r) for r in conn.execute('''WITH RECURSIVE related(id) AS (SELECT ?
        UNION SELECT r.target_record_id FROM workflow_source_records r JOIN related x ON r.id=x.id WHERE r.target_record_id IS NOT NULL)
        SELECT DISTINCT c.id AS review_id,c.status FROM workflow_import_candidates c
        JOIN workflow_import_candidate_members m ON m.candidate_id=c.id
        JOIN related x ON x.id=m.ref_id WHERE m.ref_type='record' ''', (row['id'],))]
    return result
