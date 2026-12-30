"""导入发生记录、身份事件与来路状态（IRL-1 B1 固化身份与来路）。

本模块只拥有 ``workflow_migrations`` 版本 10/11/13 的表与回填，不复制
``review_imports`` 的任何判定逻辑：

* v10 ``workflow_import_occurrences``：一次批次文件中的原始题录引用
  （``workflow_import_members`` 保留兼容，新代码读 occurrence）；同版本建立
  ``workflow_import_file_meta``（稳定 ``file_id`` = ``sha256(batch:index)[:32]``
  与可空 ``search_run_id``）与 ``workflow_import_batch_meta``（批次级
  ``search_run_id`` / ``hold_for_replacement``）。
* v11 ``workflow_import_candidates`` 的 ``match_reason_codes`` /
  ``conflict_fields`` / ``match_policy_version`` 三列，以及
  ``workflow_import_identity_events``（每次身份判定与人工确认的持久依据）。
* v13 ``workflow_record_provenance``（record 级来路状态）与
  ``workflow_field_provenance``（字段级来路；v13 只建表，写入自 T1-G 起由
  ``coscreen.review_field_provenance`` 在导入各收口点与撤回 / 恢复命令里完成）。
* v19 ``workflow_field_provenance`` 补三列：``needs_review``（该字段当前是否
  待核）、``rechecked_at``（待核被来源确认而清除的时刻，空 = 没发生过）、
  ``flagged_by``（写入待核标记的那次更正的操作号）。

``file_id``/``search_run_id`` 放在同主键的旁表而不是给 ``workflow_import_files``
加列：该表在既有测试与 ``copy_prepared`` 中大量使用位置 INSERT，加列会令
全仓测试夹具与旧库兼容面同时破裂（见 B1 REPORT 的差异说明）。旁表用
``(batch_id, file_index)`` 与主表一一对应，API 仍提供稳定字符串 ``file_id``。

迁移纪律与 ``import_sources``/``coding_evidence`` 同款：版本行在
``BEGIN IMMEDIATE`` 内复查后写入，二跑零写入；真实旧库升级前写可验证备份
（已有可用备份才复用，临时名 ``.uuid.tmp`` 校验通过后 rename）。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from coscreen import review_imports, review_workflow as workflow
from coscreen.dedup import (
    _first_authors_compatible, _identity_doi, _norm_title, is_journal_pattern_doi,
)

#: 已占用版本（``workflow_migrations`` 全仓唯一）：10 occurrences、11 identity、
#: 13 provenance、19 字段来源补列。12/14–18 属 B2–B4（见 DESIGN §9.1）。
OCCURRENCE_VERSION = 10
IDENTITY_VERSION = 11
PROVENANCE_VERSION = 13
FIELD_PROVENANCE_VERSION = 19
VERSIONS = (OCCURRENCE_VERSION, IDENTITY_VERSION, PROVENANCE_VERSION,
            FIELD_PROVENANCE_VERSION)

#: 身份准则版本：随判定口径变化递增；每次判定与人工确认都持久化本值。
IDENTITY_POLICY_VERSION = 1

#: occurrence.disposition 的合法取值（契约 §1）。
DISPOSITIONS = (
    'awaiting_identity_review', 'staged', 'active', 'confirmed_duplicate',
    'withdrawn', 'purged',
)

_SCHEMA_V10 = '''
CREATE TABLE IF NOT EXISTS workflow_import_batch_meta(
 batch_id TEXT PRIMARY KEY REFERENCES workflow_import_batches(id),
 search_run_id TEXT, hold_for_replacement INTEGER NOT NULL DEFAULT 0,
 parse_failed_count INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflow_import_file_meta(
 batch_id TEXT NOT NULL, file_index INTEGER NOT NULL, file_id TEXT NOT NULL UNIQUE,
 search_run_id TEXT, archive_state TEXT NOT NULL DEFAULT 'available',
 created_at TEXT NOT NULL, PRIMARY KEY(batch_id,file_index));
CREATE TABLE IF NOT EXISTS workflow_import_occurrences(
 occurrence_id TEXT PRIMARY KEY,
 batch_id TEXT NOT NULL REFERENCES workflow_import_batches(id),
 file_index INTEGER NOT NULL,
 record_id TEXT NOT NULL REFERENCES workflow_source_records(id),
 row_index INTEGER NOT NULL,
 source_id TEXT NOT NULL DEFAULT '',
 search_run_id TEXT,
 disposition TEXT NOT NULL DEFAULT 'staged',
 disposition_reason TEXT NOT NULL DEFAULT '',
 legacy_outcome TEXT NOT NULL DEFAULT '',
 provenance_status TEXT NOT NULL DEFAULT 'complete',
 disposition_at TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(batch_id,file_index,record_id));
CREATE INDEX IF NOT EXISTS workflow_occurrences_batch ON workflow_import_occurrences(batch_id,file_index,row_index);
CREATE INDEX IF NOT EXISTS workflow_occurrences_record ON workflow_import_occurrences(record_id);
'''

_SCHEMA_V11 = '''
CREATE TABLE IF NOT EXISTS workflow_import_identity_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 occurrence_id TEXT,
 batch_id TEXT,
 record_id TEXT,
 action TEXT NOT NULL,
 identity_token TEXT,
 peer_record_id TEXT,
 reason_codes TEXT NOT NULL DEFAULT '[]',
 conflict_fields TEXT NOT NULL DEFAULT '[]',
 policy_version INTEGER NOT NULL DEFAULT 1,
 actor_id TEXT,
 created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS workflow_identity_events_token ON workflow_import_identity_events(identity_token,action);
CREATE INDEX IF NOT EXISTS workflow_identity_events_record ON workflow_import_identity_events(record_id,action);
'''

_SCHEMA_V13 = '''
CREATE TABLE IF NOT EXISTS workflow_record_provenance(
 record_id TEXT PRIMARY KEY REFERENCES workflow_source_records(id),
 provenance_status TEXT NOT NULL DEFAULT 'unknown',
 identity_policy_version INTEGER NOT NULL DEFAULT 1,
 updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflow_field_provenance(
 record_id TEXT NOT NULL REFERENCES workflow_source_records(id),
 field TEXT NOT NULL,
 source_id TEXT NOT NULL DEFAULT '',
 value_hash TEXT NOT NULL DEFAULT '',
 locked INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL,
 PRIMARY KEY(record_id,field));
'''


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 可验证备份（同 import_sources._verified_backup 口径，本模块内自带实现）
# ---------------------------------------------------------------------------

def _backup_usable(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(path)) as conn:
            tables = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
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
            raise ValueError(f'导入身份迁移备份不可用（复制结果校验失败）：{backup}')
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


def _add_candidate_identity_columns(conn: sqlite3.Connection) -> None:
    """按缺列才加；表名与列名都是本模块字面量，无动态 SQL。"""
    columns = {row[1] for row in conn.execute('PRAGMA table_info(workflow_import_candidates)')}
    if 'match_reason_codes' not in columns:
        conn.execute("ALTER TABLE workflow_import_candidates ADD COLUMN match_reason_codes TEXT NOT NULL DEFAULT '[]'")
    if 'conflict_fields' not in columns:
        conn.execute("ALTER TABLE workflow_import_candidates ADD COLUMN conflict_fields TEXT NOT NULL DEFAULT '[]'")
    if 'match_policy_version' not in columns:
        conn.execute('ALTER TABLE workflow_import_candidates ADD COLUMN match_policy_version INTEGER NOT NULL DEFAULT 1')


def _apply_v10(conn: sqlite3.Connection) -> None:
    for statement in _SCHEMA_V10.split(';'):
        if statement.strip():
            conn.execute(statement)
    stamp = now()
    # 批次/文件旁表回填：file_id 稳定，同批同序永远得到同一字符串。
    for row in conn.execute('SELECT id,created_at FROM workflow_import_batches').fetchall():
        conn.execute('INSERT OR IGNORE INTO workflow_import_batch_meta VALUES(?,NULL,0,NULL,?)',
                     (row[0], row[1] or stamp))
    for row in conn.execute('SELECT batch_id,file_index,source_id FROM workflow_import_files').fetchall():
        file_id = hashlib.sha256(('%s:%s' % (row[0], row[1])).encode('utf-8')).hexdigest()[:32]
        conn.execute('INSERT OR IGNORE INTO workflow_import_file_meta VALUES(?,?,?,NULL,?,?)',
                     (row[0], row[1], file_id, 'available', stamp))
    # occurrence 回填：成员行 × 源记录状态。id 由 (batch,file,record) 派生，
    # 二跑同 id 冲突即跳过（幂等）。
    for row in conn.execute('''SELECT m.batch_id,m.file_index,m.record_id,r.state,r.outcome,
                r.canonical_key,r.target_record_id,r.row_index,r.source_id,r.created_at
            FROM workflow_import_members m JOIN workflow_source_records r ON r.id=m.record_id''').fetchall():
        batch_id, file_index, record_id, state, outcome = row[0], row[1], row[2], row[3], row[4]
        canonical, target = row[5], row[6]
        disposition, reason = legacy_disposition(state, outcome, canonical, target)
        occurrence_id = 'occ-' + hashlib.sha256(
            ('%s:%s:%s' % (batch_id, file_index, record_id)).encode('utf-8')).hexdigest()[:24]
        conn.execute('''INSERT OR IGNORE INTO workflow_import_occurrences
            (occurrence_id,batch_id,file_index,record_id,row_index,source_id,search_run_id,
             disposition,disposition_reason,legacy_outcome,provenance_status,disposition_at,created_at)
            VALUES(?,?,?,?,?,?,NULL,?,?,?,?,?,?)''',
            (occurrence_id, batch_id, file_index, record_id, row[7], row[8], disposition,
             reason, outcome or '', 'complete' if state == 'active' and canonical else 'partial',
             stamp, row[9] or stamp))


def _apply_v11(conn: sqlite3.Connection) -> None:
    _add_candidate_identity_columns(conn)
    for statement in _SCHEMA_V11.split(';'):
        if statement.strip():
            conn.execute(statement)


def _apply_v13(conn: sqlite3.Connection) -> None:
    for statement in _SCHEMA_V13.split(';'):
        if statement.strip():
            conn.execute(statement)
    stamp = now()
    # §9.3：有 active canonical 的源记录 → complete；其余（staged/target 链）
    # → partial。只补缺，二跑零行。
    for row in conn.execute('''SELECT id,state,canonical_key FROM workflow_source_records''').fetchall():
        status = 'complete' if row[1] == 'active' and row[2] else 'partial'
        conn.execute('''INSERT INTO workflow_record_provenance(record_id,provenance_status,
            identity_policy_version,updated_at) VALUES(?,?,?,?)
            ON CONFLICT(record_id) DO NOTHING''', (row[0], status, IDENTITY_POLICY_VERSION, stamp))


def _apply_v19(conn: sqlite3.Connection) -> None:
    """v19：``workflow_field_provenance`` 补三列（缺列才加，二跑零写入）。

    这张表在已发布版本里只有 v13 的四列；``needs_review``/``flagged_by`` 都用
    ``NOT NULL DEFAULT``（旧行为「未提供来源」），``rechecked_at`` 空串表示
    「没发生过」。表不存在（v13 未跑）时什么都不做——``ALTER TABLE`` 会抛错，
    而这种情况只可能出现在迁移链被破坏的库上，交由调用方报错。
    """
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(workflow_field_provenance)')}
    if not columns:
        return
    if 'needs_review' not in columns:
        conn.execute('ALTER TABLE workflow_field_provenance '
                     'ADD COLUMN needs_review INTEGER NOT NULL DEFAULT 0')
    if 'rechecked_at' not in columns:
        conn.execute("ALTER TABLE workflow_field_provenance "
                     "ADD COLUMN rechecked_at TEXT NOT NULL DEFAULT ''")
    if 'flagged_by' not in columns:
        conn.execute("ALTER TABLE workflow_field_provenance "
                     "ADD COLUMN flagged_by TEXT NOT NULL DEFAULT ''")


_APPLIERS = {OCCURRENCE_VERSION: _apply_v10, IDENTITY_VERSION: _apply_v11,
             PROVENANCE_VERSION: _apply_v13,
             FIELD_PROVENANCE_VERSION: _apply_v19}
_BACKUPS = {OCCURRENCE_VERSION: '.pre-irl10-occ.bak',
            IDENTITY_VERSION: '.pre-irl11-identity.bak',
            PROVENANCE_VERSION: '.pre-irl13-prov.bak',
            FIELD_PROVENANCE_VERSION: '.pre-irl19-fieldprov.bak'}


def missing_versions(db: str | Path) -> list[int]:
    """尚未落地的版本（库/账本不存在时视为全部缺失）。"""
    path = Path(db)
    if not path.is_file():
        return list(VERSIONS)
    with closing(workflow.connect(path, read_only=True)) as conn:
        if not workflow.has_table(conn, 'workflow_migrations'):
            return list(VERSIONS)
        applied = {int(row[0]) for row in conn.execute('SELECT version FROM workflow_migrations')}
    return [version for version in VERSIONS if version not in applied]


def prepare_backups(db: str | Path, versions: list[int]) -> None:
    """升级前可验证备份；本进程新建的库没有可备份的数据，跳过。"""
    path = Path(db)
    if not versions or not path.is_file() or workflow.is_fresh_database(path):
        return
    with closing(workflow.connect(path, read_only=True)) as conn:
        for version in versions:
            _verified_backup(conn, path.with_name(path.name + _BACKUPS[version]))


def apply_versions(conn: sqlite3.Connection, versions: list[int]) -> list[int]:
    """在调用方事务内逐版复查并应用；返回本次真正写入的版本。

    调用方必须已持写锁（``BEGIN IMMEDIATE``）。版本行在事务内复查，
    另一进程已完成时跳过该版——二跑零写入。
    """
    written = []
    for version in versions:
        if conn.execute('SELECT 1 FROM workflow_migrations WHERE version=?', (version,)).fetchone():
            continue
        _APPLIERS[version](conn)
        conn.execute('INSERT INTO workflow_migrations VALUES(?,?)', (version, now()))
        written.append(version)
    return written


def migrate(db: str | Path) -> None:
    """独立入口：按 10 → 11 → 13 幂等升级（测试与 CLI 用）。"""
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
# 身份证据（纯函数，Web 导入与测试共用；不改 dedup 既有判定）
# ---------------------------------------------------------------------------

def _norm_type(value) -> str:
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def _norm_carrier(value) -> str:
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def publication_conflict_fields(a, b) -> list[str]:
    """出版线索冲突字段（双方均有值且不等才算冲突；单侧缺失不阻断）。"""
    fields = []
    type_a, type_b = _norm_type(a.item_type), _norm_type(b.item_type)
    if type_a and type_b and type_a != type_b:
        fields.append('item_type')
    journal_a, journal_b = _norm_carrier(a.journal), _norm_carrier(b.journal)
    if journal_a and journal_b and journal_a != journal_b:
        fields.append('journal')
    if a.year and b.year and int(a.year) != int(b.year):
        fields.append('year')
    return fields


def identity_evidence(a, b, *, source_same: bool = False) -> tuple[bool, list[str], list[str]]:
    """同一报告的可自动合并证据。

    返回 ``(可自动合并, reason_codes, conflict_fields)``。自动合并的充分证据
    是下列之一，且必须无出版冲突：

    * 双方身份 DOI 非空且相等（``identity_doi_equal``）；
    * 双方共享来源行身份（``_record_id``/``_fallback_id``）——同一原始题录
      的重导/同批重复行，``source_same_identity``。

    规范化题名、生成键、期刊级标识只作候选线索。缺 DOI、DOI 不等、题名或
    作者/类型/载体冲突一律交人工候选。
    """
    conflict_fields = publication_conflict_fields(a, b)
    doi_a, doi_b = _identity_doi(a.doi), _identity_doi(b.doi)
    reasons: list[str] = []
    if doi_a and doi_b and doi_a != doi_b:
        return False, ['identity_doi_mismatch'], sorted(set(conflict_fields + ['doi']))
    if doi_a and doi_b:
        reasons.append('identity_doi_equal')
    else:
        reasons.append('identity_doi_missing')
    title_a, title_b = _norm_title(a.title), _norm_title(b.title)
    if title_a and title_b and title_a != title_b:
        conflict_fields.append('title')
    if not _first_authors_compatible(a, b):
        conflict_fields.append('authors')
    if conflict_fields:
        return False, reasons + ['publication_conflict'], sorted(set(conflict_fields))
    if doi_a and doi_b:
        return True, reasons + ['publication_compatible'], []
    if source_same:
        return True, reasons + ['source_same_identity', 'publication_compatible'], []
    return False, reasons + ['title_only_evidence'], []


def publication_evidence(a, b) -> tuple[bool, list[str]]:
    """仅出版线索是否相容（同批重复行沿用既有精确层口径，不新增 DOI 要求）。"""
    conflicts = publication_conflict_fields(a, b)
    return (not conflicts), conflicts


#: 出版位置字段的 raw 读法（RIS 标签与 CSV/Zotero 内部名两套写法）。
_LOCATOR_ALIASES = {
    'volume': ('volume', 'VL'),
    'issue': ('issue', 'IS'),
    'pages': ('pages', 'page', 'start_page', 'SP'),
}


def _raw_locator(article, canonical: str) -> str:
    raw = article.raw if isinstance(article.raw, dict) else {}
    lowered = {str(key).lower(): value for key, value in raw.items()}
    for name in _LOCATOR_ALIASES[canonical]:
        value = lowered.get(name.lower())
        if value not in (None, '', []):
            return ' '.join(str(value).split()).casefold()
    return ''


def publication_locator_fields(a, b) -> list[str]:
    """卷/期/页是否可证不同（双方均有值且不等才算；缺一侧不阻断）。

    这些字段不是 DOI 级身份证据，但一旦可证不同，就说明两条题录**不是**
    同一条原始记录（例如同刊同年同题的社论/勘误各期各页），按 D1-53 与
    RIS 已复审口径交人工，不得自动合并或静默造新报告。
    """
    fields = []
    for field in ('volume', 'issue', 'pages'):
        left, right = _raw_locator(a, field), _raw_locator(b, field)
        if left and right and left != right:
            fields.append(field)
    return fields


#: 内容分类的取值（五个导入入口共用同一套判定，D1-53 / I06）。
CONTENT_CLASSES = ('confirmed_duplicate', 'identity_conflict', 'broad_candidate', 'distinct')


def classify_content_pair(a, b) -> tuple[str, list[str], list[str]]:
    """**只按题录内容**判定两条记录是否同一报告（不看到来源键）。

    返回值 ``(class, reason_codes, conflict_fields)``：

    * ``confirmed_duplicate``：双方身份 DOI 非空且相等、题名/作者/类型/载体/
      年份/卷期页均相容——可直接确认为同一报告（E1）。
    * ``identity_conflict``：有「像同一报告」的线索但证据不足或有出版冲突——
      同一 DOI 但类型/载体冲突（E2）、同题同作者同年无 DOI 的类型冲突
      （E3）、同刊同作者同年同题但卷页不同（E4）。一律交人工。**类型/载体
      冲突优先于年份差异**（D1-69）：题名与作者强匹配时，类型或载体不同即
      待核，带不带 DOI 都一样；只有年份或作者不同、无类型/载体冲突才是弱
      相似。
    * ``broad_candidate``：题名相近（非全等）、作者/年份可证不同，或只有
      单方 DOI——只是候选线索，不得阻断激活（E6）。
    * ``distinct``：无任何可用线索（含两个不同且有效的 DOI，E9）。

    阈值与判据沿用 B1 对 RIS 已复审通过的 :func:`identity_evidence` /
    :func:`publication_conflict_fields`，不另起口径。
    """
    doi_a, doi_b = _identity_doi(a.doi), _identity_doi(b.doi)
    # 两个确定不同的有效 DOI：绝不自动合并、也不视为同一报告的冲突（E9）。
    if doi_a and doi_b and doi_a != doi_b:
        return 'distinct', ['identity_doi_mismatch'], ['doi']
    title_a, title_b = _norm_title(a.title), _norm_title(b.title)
    same_title = bool(title_a) and title_a == title_b
    # E6：``(issn)`` 整刊标识只是期刊级线索，不承担文章身份——共享它不得
    # 升级为身份冲突，只作候选（r17 口径的对称面）。
    if (not doi_a and not doi_b and a.doi and b.doi
            and is_journal_pattern_doi(a.doi) and is_journal_pattern_doi(b.doi)):
        return 'broad_candidate', ['journal_level_identifier'], []
    if doi_a and doi_b:
        # 同 DOI 是强证据：卷/期/页差异只是各库著录差异，不阻断（E1 的
        # 「无出版冲突」指类型/载体/年份/题名/作者这些报告级线索）。
        conflicts = publication_conflict_fields(a, b)
        if title_a and title_b and title_a != title_b:
            conflicts.append('title')
        if not _first_authors_compatible(a, b):
            conflicts.append('authors')
        if conflicts:
            return 'identity_conflict', ['identity_doi_equal', 'publication_conflict'], sorted(set(conflicts))
        return 'confirmed_duplicate', ['identity_doi_equal', 'publication_compatible'], []
    if not doi_a and not doi_b:
        if same_title:
            if not _first_authors_compatible(a, b):
                return 'broad_candidate', ['title_similar_author_differs'], ['authors']
            # D1-69：类型/载体冲突是报告级冲突，**优先于**年份差异。预印本 vs
            # 正式版（不同载体、常差 1 年）必须交人工，不得因「年份不同」先
            # 降级成弱相似——带 DOI 的同一情形在同 DOI 分支早已按
            # publication_conflict 待核，两条路径在此统一口径。
            publication_fields = publication_conflict_fields(a, b)
            report_level = [field for field in publication_fields if field != 'year']
            reasons = ['identity_doi_missing', 'title_only_evidence']
            if report_level:
                conflicted = publication_fields + publication_locator_fields(a, b)
                return 'identity_conflict', reasons + ['publication_conflict'], sorted(set(conflicted))
            # 只有年份或作者不同、没有类型/载体冲突 → 弱相似（E6）：激活 +
            # 旧标题组提示，不产生待核。
            if not _years_compatible_pair(a, b):
                return 'broad_candidate', ['title_similar_year_differs'], ['year']
            return 'identity_conflict', reasons, sorted(set(publication_locator_fields(a, b)))
        if _titles_broadly_similar(title_a, title_b):
            return 'broad_candidate', ['title_similar'], []
        return 'distinct', [], []
    # 单方 DOI（I05）：只是线索，不阻断激活。
    return 'broad_candidate', ['single_side_doi'], []


def _years_compatible_pair(a, b) -> bool:
    from coscreen.normalize import years_compatible
    return years_compatible(a.year, b.year)


def _titles_broadly_similar(left: str, right: str) -> bool:
    """模糊层同一阈值（review67 M-05 口径），仅作候选提示。"""
    if not left or not right:
        return False
    from rapidfuzz import fuzz
    from coscreen import config
    return fuzz.token_set_ratio(left, right) >= config.FUZZY_TITLE_THRESHOLD


def record_identity_tokens(record: dict, incoming_key: str | None = None) -> list[str]:
    """稳定身份线索（用于识别「已确认不同报告」的重导）。

    只用内容派生的线索：``_record_id``/``_fallback_id``/content_hash。任一
    命中即说明是同一条原始题录的重导，不得被旧路由或新键改写。来源键只在
    无 ``_record_id``/``_fallback_id`` 时兜底（同一来源键可被不同文献复用，
    不能单独证明是同一条题录）。

    ``record`` 可以是 ``Article.to_dict()`` 形态（raw 在 ``raw_json`` 字符串
    里）、``Article`` 属性字典或含 ``raw`` 的普通 dict。
    """
    raw = record.get('raw') if isinstance(record.get('raw'), dict) else None
    if raw is None:
        raw_json = record.get('raw_json')
        if isinstance(raw_json, dict):
            raw = raw_json
        elif isinstance(raw_json, str) and raw_json:
            try:
                parsed = json.loads(raw_json)
            except (TypeError, ValueError):
                parsed = None
            raw = parsed if isinstance(parsed, dict) else {}
        else:
            raw = {}
    tokens = []
    for name in ('_record_id', '_fallback_id'):
        value = str(raw.get(name) or '').strip()
        if value:
            tokens.append('%s:%s' % (name, value))
    content_hash = str(record.get('content_hash') or '').strip()
    if content_hash:
        tokens.append('content_hash:%s' % content_hash)
    if not tokens:
        key = incoming_key or record.get('zotero_key')
        if key:
            tokens.append('source_key:%s' % key)
    return tokens


def legacy_disposition(state: str, outcome: str, canonical, target) -> tuple[str, str]:
    """由既有记录状态派生 occurrence 处置（v10 回填与查询兜底共用）。

    人工确认「同一报告」后记录仍是 ``state='staged'``，但 ``outcome`` 已写
    ``confirmed_duplicate`` 且 ``canonical_key`` 指向保留者——这种行必须派生成
    ``confirmed_duplicate``，否则 occurrence 会一直停在待核（复审 N3）。

    ``state='withdrawn'``（D1-29：撤回未激活行时写入的显式状态）必须派生成
    ``withdrawn``——否则重导/处置重算会把它重新算回 ``staged``，撤回后的行
    又回到待激活。
    """
    if state == 'withdrawn':
        return 'withdrawn', 'correction_withdrawn'
    if state == 'active':
        if target or outcome in ('exact_doi', 'exact_key', 'exact_staged', 'metadata',
                                 'confirmed_duplicate'):
            return 'confirmed_duplicate', 'legacy_exact_match'
        return 'active', ''
    if outcome == 'confirmed_duplicate' and canonical:
        return 'confirmed_duplicate', 'legacy_confirmed_same_report'
    if outcome == 'identity_conflict':
        return 'awaiting_identity_review', 'legacy_identity_conflict'
    return 'staged', ''


def _identity_tokens_of_raw(raw) -> set[str]:
    tokens = set()
    if isinstance(raw, dict):
        for name in ('_record_id', '_fallback_id'):
            value = str(raw.get(name) or '').strip()
            if value:
                tokens.add('%s:%s' % (name, value))
    return tokens


def same_source_record(raw_a, raw_b) -> bool:
    """双方是否共享**来源行身份**（只认 ``_fallback_id``）。

    ``_fallback_id`` 是 ``sha256(整文件字节):行号``——同一文件重导时逐字相同，
    不同来源/不同文件永远不会相同，因此它是「同一源记录=同一报告」的唯一免
    DOI 证据（2.1.3 重导幂等依赖它）。

    ``_record_id`` 是解析器按题录字段（题名/作者/年/刊/URL）生成的**内容摘要**
    ——不同来源的两条独立文献只要题录字段一致就会共享它（例如同刊两篇社论），
    所以它只能作候选提示（``content_identity_hint``），不构成自动合并证据。
    """
    if not isinstance(raw_a, dict) or not isinstance(raw_b, dict):
        return False
    a = str(raw_a.get('_fallback_id') or '').strip()
    b = str(raw_b.get('_fallback_id') or '').strip()
    return bool(a) and a == b


def content_identity_hint(raw_a, raw_b) -> bool:
    """双方共享题录内容摘要（``_record_id``）——只是候选提示，不放行合并。"""
    if not isinstance(raw_a, dict) or not isinstance(raw_b, dict):
        return False
    a = str(raw_a.get('_record_id') or '').strip()
    b = str(raw_b.get('_record_id') or '').strip()
    return bool(a) and a == b


def hinted_review(raw) -> dict | None:
    """``_stabilize_generated_import_keys`` 留下的人工复核提示。"""
    if isinstance(raw, dict):
        hint = raw.get('_identity_review_hint')
        if isinstance(hint, dict) and hint.get('key'):
            return hint
    return None


def occurrence_id_for(batch_id: str, file_index: int, record_id: str) -> str:
    return 'occ-' + hashlib.sha256(
        ('%s:%s:%s' % (batch_id, file_index, record_id)).encode('utf-8')).hexdigest()[:24]


def ensure_occurrence(conn: sqlite3.Connection, *, batch_id: str, file_index: int, record_id: str,
                      row_index: int, source_id: str, search_run_id, disposition: str = 'staged',
                      reason: str = '', legacy_outcome: str = '') -> str:
    """幂等写入 occurrence（重导同一文件不新增行）。"""
    occurrence_id = occurrence_id_for(batch_id, file_index, record_id)
    conn.execute('''INSERT OR IGNORE INTO workflow_import_occurrences
        (occurrence_id,batch_id,file_index,record_id,row_index,source_id,search_run_id,
         disposition,disposition_reason,legacy_outcome,provenance_status,disposition_at,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (occurrence_id, batch_id, file_index, record_id, row_index, source_id or '',
         search_run_id, disposition, reason, legacy_outcome,
         _provenance_for(conn, record_id, disposition), now(), now()))
    return occurrence_id


def _provenance_for(conn: sqlite3.Connection, record_id: str, disposition: str) -> str:
    """按 DESIGN §9.3 派生来路状态：只有 active 且有 canonical 才 complete。

    待核/暂存/重复来源一律 partial（有源记录但无自己的 canonical），
    绝不把待人工的行写成 complete。
    """
    if disposition != 'active':
        return 'partial'
    row = conn.execute('SELECT canonical_key FROM workflow_source_records WHERE id=?',
                       (record_id,)).fetchone()
    return 'complete' if row is not None and row[0] else 'partial'


def held_for_replacement(conn: sqlite3.Connection, batch_id: str) -> bool:
    if not workflow.has_table(conn, 'workflow_import_batch_meta'):
        return False
    row = conn.execute('SELECT hold_for_replacement FROM workflow_import_batch_meta WHERE batch_id=?',
                       (batch_id,)).fetchone()
    return bool(row and row[0])



# ---------------------------------------------------------------------------
# 写入辅助（调用方持有事务）
# ---------------------------------------------------------------------------

def upsert_batch_meta(conn: sqlite3.Connection, batch_id: str, *, search_run_id=None,
                      hold_for_replacement: bool = False) -> None:
    conn.execute('''INSERT INTO workflow_import_batch_meta(batch_id,search_run_id,hold_for_replacement,created_at)
        VALUES(?,?,?,?) ON CONFLICT(batch_id) DO UPDATE SET
        search_run_id=COALESCE(excluded.search_run_id,workflow_import_batch_meta.search_run_id),
        hold_for_replacement=excluded.hold_for_replacement''',
        (batch_id, search_run_id, int(bool(hold_for_replacement)), now()))


def upsert_file_meta(conn: sqlite3.Connection, batch_id: str, file_index: int, *,
                     search_run_id=None) -> str:
    file_id = hashlib.sha256(('%s:%s' % (batch_id, file_index)).encode('utf-8')).hexdigest()[:32]
    conn.execute('''INSERT INTO workflow_import_file_meta(batch_id,file_index,file_id,search_run_id,
        archive_state,created_at) VALUES(?,?,?,?, 'available',?)
        ON CONFLICT(batch_id,file_index) DO UPDATE SET
        search_run_id=COALESCE(excluded.search_run_id,workflow_import_file_meta.search_run_id)''',
        (batch_id, file_index, file_id, search_run_id, now()))
    return file_id


def write_occurrence(conn: sqlite3.Connection, *, batch_id: str, file_index: int, record_id: str,
                     row_index: int, source_id: str, search_run_id, disposition: str,
                     reason: str, legacy_outcome: str) -> str:
    occurrence_id = 'occ-' + uuid.uuid4().hex
    conn.execute('''INSERT INTO workflow_import_occurrences
        (occurrence_id,batch_id,file_index,record_id,row_index,source_id,search_run_id,
         disposition,disposition_reason,legacy_outcome,provenance_status,disposition_at,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (occurrence_id, batch_id, file_index, record_id, row_index, source_id or '',
         search_run_id, disposition, reason, legacy_outcome,
         _provenance_for(conn, record_id, disposition), now(), now()))
    return occurrence_id


def write_event(conn: sqlite3.Connection, *, action: str, occurrence_id=None, batch_id=None,
                record_id=None, identity_token=None, peer_record_id=None,
                reason_codes=None, conflict_fields=None, actor_id=None,
                basis: str | None = None) -> None:
    # ``basis``（迁移 14 追加的可空列）：人工确认的依据自由文本；旧库不含该
    # 列时省略该列写入，保持向后兼容。
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(workflow_import_identity_events)')}
    payload = (occurrence_id, batch_id, record_id, action, identity_token, peer_record_id,
               json.dumps(sorted(set(reason_codes or []))),
               json.dumps(sorted(set(conflict_fields or []))),
               IDENTITY_POLICY_VERSION, actor_id, now())
    if 'basis' in columns:
        conn.execute('''INSERT INTO workflow_import_identity_events
            (occurrence_id,batch_id,record_id,action,identity_token,peer_record_id,reason_codes,
             conflict_fields,policy_version,actor_id,created_at,basis)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''', payload + (basis or '',))
    else:
        conn.execute('''INSERT INTO workflow_import_identity_events
            (occurrence_id,batch_id,record_id,action,identity_token,peer_record_id,reason_codes,
             conflict_fields,policy_version,actor_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
            payload)


def write_provenance(conn: sqlite3.Connection, record_id: str, status: str = 'complete') -> None:
    conn.execute('''INSERT INTO workflow_record_provenance(record_id,provenance_status,
        identity_policy_version,updated_at) VALUES(?,?,?,?)
        ON CONFLICT(record_id) DO UPDATE SET provenance_status=excluded.provenance_status,
        identity_policy_version=excluded.identity_policy_version,updated_at=excluded.updated_at''',
        (record_id, status, IDENTITY_POLICY_VERSION, now()))


def sync_occurrence_dispositions(conn: sqlite3.Connection, batch_id: str | None = None) -> None:
    """由源记录当前状态重算 occurrence 处置（激活/确认重复后调用）。

    SQL 文本恒为常量：``batch_id`` 为空时用 ``? IS NULL`` 短路，不做拼接。

    D1-36（N-F2b）：来路状态（``provenance_status``）在建 occurrence 时只算一次；
    激活后记录变为 ``state='active'`` + canonical，来路应从 ``partial`` 刷新为
    ``complete``，否则 ``unknown_provenance_count`` 永久虚高、与任务级
    ``complete`` 矛盾。这里与处置一并按同一 ``legacy_disposition`` 派生结果重算。
    """
    rows = conn.execute('''SELECT o.occurrence_id,o.disposition,o.disposition_reason,
                o.provenance_status,r.state,r.outcome,r.canonical_key,r.target_record_id,
                o.record_id
            FROM workflow_import_occurrences o JOIN workflow_source_records r ON r.id=o.record_id
            WHERE (? IS NULL OR o.batch_id=?)''', (batch_id, batch_id)).fetchall()
    stamp = now()
    for row in rows:
        disposition, reason = legacy_disposition(row[4], row[5], row[6], row[7])
        if disposition == 'staged' and row[1] == 'awaiting_identity_review':
            disposition, reason = 'awaiting_identity_review', row[2] or 'identity_review'
        # 已撤回/已清理的处置是更正命令的权威状态，重算不得把它们改回
        # active/staged（复审 N3 的对称面），也不得覆写更正命令写的处置理由。
        if row[1] in ('withdrawn', 'purged'):
            continue
        # 来路随处置刷新：只有 active 且有 canonical 才是 complete。
        provenance = _provenance_for(conn, row[8], disposition)
        if (disposition, reason) != (row[1], row[2]):
            conn.execute('''UPDATE workflow_import_occurrences SET disposition=?,disposition_reason=?,
                disposition_at=?,provenance_status=? WHERE occurrence_id=?''',
                (disposition, reason, stamp, provenance, row[0]))
        elif provenance != row[3]:
            conn.execute('UPDATE workflow_import_occurrences SET provenance_status=? '
                         'WHERE occurrence_id=?', (provenance, row[0]))


def prior_report_for_record_tokens(conn: sqlite3.Connection, tokens: list[str]):
    """已确认身份判定命中的既有报告键（重导不得改写确认）。

    返回 ``(report_key, action)`` 或 ``(None, None)``。只认已由人工确认的
    ``confirmed_different_report`` / ``confirmed_same_report`` 事件；AI 建议
    与自动线索不写这两类 action，因此结构上无法绕过。逐个 token 用单参数
    查询（不拼 IN 列表），取最近一条命中。
    """
    hit = None
    for token in tokens:
        row = conn.execute('''SELECT record_id,action,id FROM workflow_import_identity_events
            WHERE identity_token=? AND action IN ('confirmed_different_report','confirmed_same_report')
            ORDER BY id DESC LIMIT 1''', (token,)).fetchone()
        if row is not None and row[0] and (hit is None or row[2] > hit[2]):
            hit = row
    if hit is None:
        return None, None
    target_key, _root = _resolve_record_key(conn, hit[0])
    return target_key, hit[1]


def _resolve_record_key(conn: sqlite3.Connection, record_id: str):
    seen = set()
    rid = record_id
    while rid not in seen:
        seen.add(rid)
        row = conn.execute('SELECT canonical_key,target_record_id FROM workflow_source_records WHERE id=?',
                           (rid,)).fetchone()
        if row is None:
            return None, None
        if row[0]:
            return row[0], rid
        if not row[1]:
            return None, rid
        rid = row[1]
    return None, None


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def context_version(conn: sqlite3.Connection) -> str:
    row = conn.execute('SELECT version,catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
    return 'v1.%s.%s' % (row[0], row[1]) if row else 'v1.0.0'


def _candidate_id_for(conn: sqlite3.Connection, record_id: str):
    row = conn.execute('''SELECT c.id FROM workflow_import_candidates c
        JOIN workflow_import_candidate_members m ON m.candidate_id=c.id
        WHERE m.ref_type='record' AND m.ref_id=? AND c.status IN ('pending','undecided')
        ORDER BY c.created_at,c.id LIMIT 1''', (record_id,)).fetchone()
    return row[0] if row else None


def occurrence_item(conn: sqlite3.Connection, row, *, include_metadata=False) -> dict:
    record_id = row['record_id']
    key, _root = _resolve_record_key(conn, record_id)
    try:
        article_json = review_imports.working_copy(conn, record_id)
    except (KeyError, ValueError):
        # 只对真正的坏行回空（老行为）：列里有内容但不是合法 JSON（入口的
        # json.loads 抛 ValueError）、编号不存在（KeyError）、列空又没有
        # 文献行（CopiesNotStored 也是 ValueError）。列是空串而文献行在时，
        # 入口按文献行现建，不再当空。
        article_json = {}
    file_row = conn.execute(
        '''SELECT m.file_id, f.filename FROM workflow_import_files f
           LEFT JOIN workflow_import_file_meta m ON m.batch_id=f.batch_id AND m.file_index=f.file_index
           WHERE f.batch_id=? AND f.file_index=?''',
        (row['batch_id'], row['file_index'])).fetchone()
    return {
        'occurrence_id': row['occurrence_id'],
        'batch_id': row['batch_id'],
        'file_id': file_row[0] if file_row else None,
        'filename': file_row[1] if file_row else '',
        'record_id': record_id,
        'row_index': row['row_index'],
        'source_id': row['source_id'],
        'search_run_id': row['search_run_id'],
        'report_id': key,
        'title': article_json.get('title') or '',
        'authors': article_json.get('authors') or '',
        'year': article_json.get('year'),
        'item_type': article_json.get('item_type') or '',
        **({field: article_json.get(field) or '' for field in ('journal', 'abstract', 'url')}
           if include_metadata and row['disposition'] != 'purged' else {}),
        'doi': article_json.get('doi') or None,
        'disposition': row['disposition'],
        'disposition_reason': row['disposition_reason'],
        'provenance_status': row['provenance_status'],
        'legacy_outcome': row['legacy_outcome'],
        'candidate_id': _candidate_id_for(conn, record_id),
    }


def disposition_counts(conn: sqlite3.Connection, batch_id: str) -> dict:
    counts = {name: 0 for name in DISPOSITIONS}
    for row in conn.execute('''SELECT disposition,COUNT(*) FROM workflow_import_occurrences
            WHERE batch_id=? GROUP BY disposition''', (batch_id,)):
        counts[row[0]] = int(row[1])
    return counts


def file_summaries(conn: sqlite3.Connection, batch_id: str) -> list[dict]:
    summaries = []
    for row in conn.execute('''SELECT f.file_index,f.filename,f.digest,f.source_id,
                m.file_id,m.search_run_id,m.archive_state
            FROM workflow_import_files f
            LEFT JOIN workflow_import_file_meta m ON m.batch_id=f.batch_id AND m.file_index=f.file_index
            WHERE f.batch_id=? ORDER BY f.file_index''', (batch_id,)):
        counts = {name: 0 for name in DISPOSITIONS}
        unknown = 0
        for occ in conn.execute('''SELECT disposition,provenance_status,COUNT(*) FROM workflow_import_occurrences
                WHERE batch_id=? AND file_index=? GROUP BY disposition,provenance_status''',
                (batch_id, row[0])):
            counts[occ[0]] = counts.get(occ[0], 0) + int(occ[2])
            # 未知来路如实计数：unknown（无任何源记录）与 partial（有源记录但
            # 无自己的 canonical，含待人工的行）都算「来路待核」。
            if occ[1] in ('unknown', 'partial'):
                unknown += int(occ[2])
        identified = (counts['active'] + counts['confirmed_duplicate'] + counts['staged']
                      + counts['awaiting_identity_review'])
        summaries.append({
            'file_index': row[0], 'filename': row[1], 'digest': row[2], 'source_id': row[3],
            'file_id': row[4], 'search_run_id': row[5], 'archive_state': row[6] or 'available',
            'active_occurrences': counts['active'],
            'withdrawn_occurrences': counts['withdrawn'],
            'confirmed_duplicate_occurrences': counts['confirmed_duplicate'],
            'awaiting_identity_review_occurrences': counts['awaiting_identity_review'],
            'identified_occurrences': identified,
            'unknown_provenance_count': unknown,
            'disposition_counts': counts,
        })
    return summaries


def batch_meta(conn: sqlite3.Connection, batch_id: str) -> dict:
    row = conn.execute('SELECT * FROM workflow_import_batch_meta WHERE batch_id=?', (batch_id,)).fetchone()
    return dict(row) if row else {'batch_id': batch_id, 'search_run_id': None, 'hold_for_replacement': 0}


def occurrence_rows(conn: sqlite3.Connection, batch_id: str, *, file_id=None, disposition=None,
                    q=None, limit: int = 50, after=None, include_metadata=False,
                    current_only=False) -> list[dict]:
    """按 (file_index,row_index,occurrence_id) 稳定分页。

    SQL 文本恒为常量：可选筛选用 ``? IS NULL OR col=?`` 短路，不做拼接。
    ``after`` 是上一页末条的排序键三元组（不透明游标解析后传入）。
    """
    after_file, after_row, after_occ = (after if after is not None else (None, None, None))
    needle = (' '.join(str(q).split())).casefold() if q else None
    rows = conn.execute('''
        SELECT o.* FROM workflow_import_occurrences o
        JOIN workflow_source_records r ON r.id=o.record_id
        LEFT JOIN workflow_import_file_meta fm
            ON fm.batch_id=o.batch_id AND fm.file_index=o.file_index
        WHERE o.batch_id=?
          AND (? IS NULL OR fm.file_id=?)
          AND (? IS NULL OR o.disposition=?)
          AND (? = 0 OR o.disposition NOT IN ('withdrawn', 'purged'))
          AND (? IS NULL OR (o.file_index,o.row_index,o.occurrence_id) > (?,?,?))
        ORDER BY o.file_index,o.row_index,o.occurrence_id''',
        (batch_id, file_id, file_id, disposition, disposition, current_only,
         after_occ, after_file, after_row, after_occ)).fetchall()
    # 检索词在 Python 侧用 casefold 归一后在候选集上过滤：SQLite 的 LOWER/LIKE
    # 只折叠 ASCII，非拉丁检索词（如中文、带变音符的拉丁文）在 SQL 侧匹配不到，
    # 与 Python 侧 casefold 口径不一致（复审 S3）。排序键保持
    # (file_index,row_index,occurrence_id)，分页语义不变。
    result = []
    for row in rows:
        item = occurrence_item(conn, row, include_metadata=include_metadata)
        item['_file_index'] = row['file_index']
        if needle is not None:
            haystack = (' '.join(str(item.get('title') or '').split())).casefold()
            doi_text = str(item.get('doi') or '').casefold()
            if needle not in haystack and needle not in doi_text:
                continue
        result.append(item)
        if len(result) >= int(limit):
            break
    return result


def provenance_summary(conn: sqlite3.Connection) -> dict:
    """任务级来路状态（契约 capabilities.provenance_status）。

    complete：所有非重复文章都有 active 且 canonical 指向它的源记录；
    partial：部分文章只有 staged/别名链；unknown：存在完全无源记录的文章
    （2.1.3 直插、CLI 导入、成员库投影）。
    """
    total = conn.execute('SELECT COUNT(*) FROM articles WHERE is_duplicate_of IS NULL').fetchone()[0]
    if not total:
        return {'status': 'complete', 'articles': 0, 'complete': 0, 'partial': 0, 'unknown': 0}
    complete = conn.execute('''SELECT COUNT(*) FROM articles a WHERE a.is_duplicate_of IS NULL
        AND EXISTS(SELECT 1 FROM workflow_source_records r
            WHERE r.state='active' AND r.canonical_key=a.zotero_key)''').fetchone()[0]
    partial = conn.execute('''SELECT COUNT(*) FROM articles a WHERE a.is_duplicate_of IS NULL
        AND EXISTS(SELECT 1 FROM workflow_source_records r WHERE r.canonical_key=a.zotero_key)
        AND NOT EXISTS(SELECT 1 FROM workflow_source_records r
            WHERE r.state='active' AND r.canonical_key=a.zotero_key)''').fetchone()[0]
    unknown = max(0, total - complete - partial)
    status = 'complete' if unknown == 0 and partial == 0 else ('unknown' if unknown else 'partial')
    return {'status': status, 'articles': total, 'complete': complete,
            'partial': partial, 'unknown': unknown}


def journal_pattern_hint(doi) -> bool:
    """契约口径的提示：期刊级标识只作线索（供测试与后续阶段复用）。"""
    return is_journal_pattern_doi(doi or '')
