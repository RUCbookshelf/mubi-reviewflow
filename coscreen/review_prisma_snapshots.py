"""PRISMA 对账快照（IRL-1 B4a）：迁移 16 的三张只追加表与读写原语。

冻结快照是「图表 / 稿件 / 任务包共同引用的同一批数字」的持久载体：一旦写入
就不再更新（表上有 ``BEFORE UPDATE/DELETE`` 触发器，应用层也只调用 INSERT）。
表属于**属主库**（与迁移 12/14/15/17 同库），版本号 16 在本模块独占。

* ``prisma_metric_snapshots``：每次冻结一行——``context_version``（冻结时的
  读版本）、``mode``、``review_status``、``cells_json``（逐格数组）、
  ``issues_json``、``study_ids_json`` / ``report_ids_json``（可空：未确定时
  为 ``null``，不是空数组）、``created_by``、``created_at``。
  ``metrics_json`` 存完整冻结指标对象（旧 ``fields`` 等）——DESIGN §9.1 的列
  清单没有这一列，但契约要求 ``GET ?snapshot_id=`` 返回**同一指标对象**，旧
  ``fields`` 里 ``identified_rows_db`` 之类的结构无法从 ``cells`` 无损重建，故
  追加此列；属追加而非改动既有列。
* ``prisma_snapshot_cells``：逐格冻结行（``value`` 可空＝未知，不写 0）。
* ``prisma_snapshot_records``：每格「计入了哪些题录/报告/研究」的清单，供
  ``GET prisma-metrics/records?cell_id=`` 按 ``seq`` 分页回读。

迁移纪律沿用 ``review_corrections``：版本行在 ``BEGIN IMMEDIATE`` 内复查后
写入，二跑零写入；真实旧库升级前写可验证备份（已有可用备份才复用，临时名
``.uuid.tmp`` 校验通过后 rename），撞名/残缺/并发都不锁死写入。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from coscreen import review_workflow as workflow

#: 迁移版本（全仓唯一；本模块独占 16）。
SNAPSHOT_VERSION = 16
VERSIONS = (SNAPSHOT_VERSION,)

#: ``review_status`` 的合法取值（任务书 §3.1）。
REVIEW_STATUSES = ('current', 'requires_review', 'incomplete')

#: ``origin`` 的合法取值（任务书 §3.1）。
CELL_ORIGINS = ('derived', 'reviewed_manual', 'unavailable')

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS prisma_metric_snapshots(
 snapshot_id TEXT PRIMARY KEY,
 context_version TEXT NOT NULL,
 mode TEXT NOT NULL,
 review_status TEXT NOT NULL,
 cells_json TEXT NOT NULL DEFAULT '[]',
 issues_json TEXT NOT NULL DEFAULT '[]',
 study_ids_json TEXT,
 report_ids_json TEXT,
 created_by TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL,
 frozen INTEGER NOT NULL DEFAULT 1,
 metrics_json TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS idx_prisma_snapshots_mode
 On prisma_metric_snapshots(mode, created_at);
CREATE TABLE IF NOT EXISTS prisma_snapshot_cells(
 snapshot_id TEXT NOT NULL,
 cell_id TEXT NOT NULL,
 value INTEGER,
 origin TEXT NOT NULL,
 certain INTEGER NOT NULL DEFAULT 1,
 issue_codes_json TEXT NOT NULL DEFAULT '[]',
 basis TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(snapshot_id,cell_id));
CREATE TABLE IF NOT EXISTS prisma_snapshot_records(
 snapshot_id TEXT NOT NULL,
 seq INTEGER NOT NULL,
 cell_id TEXT NOT NULL,
 object_kind TEXT NOT NULL,
 object_id TEXT NOT NULL,
 reason TEXT NOT NULL DEFAULT '',
 counted INTEGER NOT NULL DEFAULT 1,
 PRIMARY KEY(snapshot_id,seq));
CREATE INDEX IF NOT EXISTS idx_prisma_snapshot_records_cell
 ON prisma_snapshot_records(snapshot_id, cell_id, seq);
'''

#: 只追加的库级保证：``BEFORE UPDATE/DELETE`` 触发器。触发器体自带分号，
#: 不能和上面的建表脚本一起按 ``;`` 切分，故逐条常量执行。
_TRIGGERS = (
    '''CREATE TRIGGER IF NOT EXISTS prisma_metric_snapshots_no_update
 BEFORE UPDATE ON prisma_metric_snapshots
 BEGIN SELECT RAISE(ABORT, 'prisma metric snapshots are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS prisma_metric_snapshots_no_delete
 BEFORE DELETE ON prisma_metric_snapshots
 BEGIN SELECT RAISE(ABORT, 'prisma metric snapshots are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS prisma_snapshot_cells_no_update
 BEFORE UPDATE ON prisma_snapshot_cells
 BEGIN SELECT RAISE(ABORT, 'prisma snapshot cells are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS prisma_snapshot_cells_no_delete
 BEFORE DELETE ON prisma_snapshot_cells
 BEGIN SELECT RAISE(ABORT, 'prisma snapshot cells are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS prisma_snapshot_records_no_update
 BEFORE UPDATE ON prisma_snapshot_records
 BEGIN SELECT RAISE(ABORT, 'prisma snapshot records are append-only'); END''',
    '''CREATE TRIGGER IF NOT EXISTS prisma_snapshot_records_no_delete
 BEFORE DELETE ON prisma_snapshot_records
 BEGIN SELECT RAISE(ABORT, 'prisma snapshot records are append-only'); END''',
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


# ---------------------------------------------------------------------------
# 迁移 16
# ---------------------------------------------------------------------------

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
    """可验证才复用；否则临时名复制、校验、原子替换（撞名不得锁死写入）。"""
    backup = Path(backup)
    if backup.is_file() and _backup_usable(backup):
        return
    tmp = backup.with_name(f'{backup.name}.{uuid.uuid4().hex}.tmp')
    try:
        with closing(sqlite3.connect(tmp)) as target:
            conn.backup(target)
        if not _backup_usable(tmp):
            raise ValueError(f'PRISMA 快照迁移备份不可用（复制结果校验失败）：{backup}')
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
        applied = {int(row[0]) for row in conn.execute(
            'SELECT version FROM workflow_migrations')}
    return [version for version in VERSIONS if version not in applied]


def apply_versions(conn: sqlite3.Connection, versions: list[int]) -> list[int]:
    written: list[int] = []
    for version in versions:
        if conn.execute('SELECT 1 FROM workflow_migrations WHERE version=?',
                        (version,)).fetchone():
            continue
        if version == SNAPSHOT_VERSION:
            for statement in _SCHEMA.split(';'):
                if statement.strip():
                    conn.execute(statement)
            for statement in _TRIGGERS:
                conn.execute(statement)
        conn.execute('INSERT INTO workflow_migrations VALUES(?,?)', (version, now()))
        written.append(version)
    return written


def prepare_backup(db: str | Path) -> None:
    """真实旧库升级前的可验证备份（``review_imports.migrate`` 迁移链调用）。"""
    path = Path(db)
    if not path.is_file() or workflow.is_fresh_database(path):
        return
    with closing(workflow.connect(path, read_only=True)) as conn:
        _verified_backup(conn, path.with_name(path.name + '.pre-irl16-prismasnap.bak'))


def migrate(db: str | Path) -> None:
    """幂等迁移：建三张表 + 只追加触发器 + 版本行 16。"""
    path = Path(db)
    workflow.migrate(path)
    missing = missing_versions(path)
    if not missing:
        return
    prepare_backup(path)
    with closing(workflow.connect_for_initial_migration(path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not apply_versions(conn, missing):
            conn.rollback()


def has_tables(conn: sqlite3.Connection) -> bool:
    return (workflow.has_table(conn, 'prisma_metric_snapshots')
            and workflow.has_table(conn, 'prisma_snapshot_cells')
            and workflow.has_table(conn, 'prisma_snapshot_records'))


# ---------------------------------------------------------------------------
# 冻结写入（只追加）
# ---------------------------------------------------------------------------

def new_snapshot_id() -> str:
    return 'ps-' + uuid.uuid4().hex[:20]


def insert_snapshot(conn: sqlite3.Connection, *, snapshot_id: str,
                    context_version: str, mode: str, review_status: str,
                    metrics: dict, created_by: str) -> str:
    """写入一次冻结（快照行 + 逐格 + 每格清单），调用方须持有写事务。

    ``metrics['cells']`` 可带内部 ``_items``（清单来源）；``cells_json`` 只存
    公开形状（去掉 ``_items``），清单落 ``prisma_snapshot_records``。
    """
    cells = list(metrics.get('cells') or [])
    public_cells = [{key: value for key, value in cell.items() if key != '_items'}
                    for cell in cells]
    issues = list(metrics.get('issues') or [])
    study_ids = metrics.get('study_ids')
    report_ids = metrics.get('report_ids')
    stored = {key: value for key, value in metrics.items() if key != 'cells'}
    stored['cells'] = public_cells
    conn.execute(
        '''INSERT INTO prisma_metric_snapshots(
            snapshot_id,context_version,mode,review_status,cells_json,issues_json,
            study_ids_json,report_ids_json,created_by,created_at,frozen,metrics_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,1,?)''',
        (snapshot_id, context_version, mode, review_status,
         json.dumps(public_cells, ensure_ascii=False),
         json.dumps(issues, ensure_ascii=False),
         None if study_ids is None else json.dumps(sorted(study_ids), ensure_ascii=False),
         None if report_ids is None else json.dumps(sorted(report_ids), ensure_ascii=False),
         created_by, now(), json.dumps(stored, ensure_ascii=False)))
    conn.executemany(
        '''INSERT INTO prisma_snapshot_cells(snapshot_id,cell_id,value,origin,certain,
            issue_codes_json,basis) VALUES(?,?,?,?,?,?,?)''',
        [(snapshot_id, cell['cell_id'], cell.get('value'), cell['origin'],
          int(bool(cell.get('certain'))),
          json.dumps(list(cell.get('issue_codes') or []), ensure_ascii=False),
          cell.get('basis') or '')
         for cell in cells])
    rows: list[tuple] = []
    seq = 0
    for cell in cells:
        for item in cell.get('_items') or []:
            seq += 1
            rows.append((snapshot_id, seq, cell['cell_id'],
                         item['object_kind'], str(item['object_id']),
                         item.get('reason') or '', int(bool(item.get('counted', 1)))))
    if rows:
        conn.executemany(
            '''INSERT INTO prisma_snapshot_records(snapshot_id,seq,cell_id,object_kind,
                object_id,reason,counted) VALUES(?,?,?,?,?,?,?)''', rows)
    return snapshot_id


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

def _decode(raw, default):
    """JSON 列解码；类型不符或缺列时回落到 ``default``（不猜、不 500）。"""
    if raw is None:
        return default
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return default
    if default is None:
        return value
    return value if isinstance(value, type(default)) else default


def load_snapshot(conn: sqlite3.Connection, snapshot_id: str) -> dict | None:
    """按 id 读冻结指标对象（含 ``snapshot_id``）；不存在返回 ``None``。"""
    if not has_tables(conn):
        return None
    row = conn.execute(
        'SELECT * FROM prisma_metric_snapshots WHERE snapshot_id=?',
        (snapshot_id,)).fetchone()
    if row is None:
        return None
    metrics = _decode(row['metrics_json'], {})
    if not isinstance(metrics, dict) or not metrics:
        # 旧行没有完整对象：从逐格重建（至少保证 cells/issues/ids 可读）。
        metrics = {}
    metrics = dict(metrics)
    metrics['snapshot_id'] = row['snapshot_id']
    metrics['context_version'] = row['context_version']
    metrics['mode'] = row['mode']
    metrics['review_status'] = row['review_status']
    metrics['cells'] = _decode(row['cells_json'], [])
    metrics['issues'] = _decode(row['issues_json'], [])
    metrics['study_ids'] = _decode(row['study_ids_json'], None)
    metrics['report_ids'] = _decode(row['report_ids_json'], None)
    metrics.pop('_cell_items', None)
    return metrics


def latest_snapshot(conn: sqlite3.Connection, mode: str) -> dict | None:
    """同一模式最后写入的冻结（``current`` 判定与 ``snapshot_id`` 回填用）。"""
    if not has_tables(conn):
        return None
    row = conn.execute(
        # The table is append-only and inserts do not supply a rowid.  Timestamps
        # have one-second resolution and snapshot IDs are random, so neither
        # breaks same-second ties in insertion order (nor handles clock rollback).
        '''SELECT * FROM prisma_metric_snapshots WHERE mode=?
           ORDER BY rowid DESC LIMIT 1''', (mode,)).fetchone()
    if row is None:
        return None
    return load_snapshot(conn, row['snapshot_id'])


def records_for_cell(conn: sqlite3.Connection, snapshot_id: str, cell_id: str,
                     *, after_seq: int = 0, limit: int = 50) -> tuple[list[dict], int | None]:
    """按 ``seq`` 稳定分页读某格的清单；返回 ``(items, next_seq)``。"""
    if not has_tables(conn):
        return [], None
    rows = conn.execute(
        '''SELECT seq,cell_id,object_kind,object_id,reason,counted
           FROM prisma_snapshot_records
           WHERE snapshot_id=? AND cell_id=? AND seq>?
           ORDER BY seq LIMIT ?''', (snapshot_id, cell_id, after_seq, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    items = [{'cell_id': row['cell_id'], 'object_kind': row['object_kind'],
              'object_id': row['object_id'],
              # 契约行字段（缺失的种类为 null，不伪造）
              'record_id': row['object_id'] if row['object_kind'] == 'record' else None,
              'occurrence_id': row['object_id'] if row['object_kind'] == 'occurrence' else None,
              'report_id': row['object_id'] if row['object_kind'] == 'report' else None,
              'study_id': row['object_id'] if row['object_kind'] == 'study' else None,
              'reason': row['reason'] or '',
              'counted': bool(row['counted'])}
             for row in rows]
    next_seq = rows[-1]['seq'] if (more and rows) else None
    return items, next_seq


def snapshot_cell_count(conn: sqlite3.Connection, snapshot_id: str, cell_id: str) -> int:
    if not has_tables(conn):
        return 0
    return int(conn.execute(
        'SELECT COUNT(*) FROM prisma_snapshot_records WHERE snapshot_id=? AND cell_id=?',
        (snapshot_id, cell_id)).fetchone()[0])
