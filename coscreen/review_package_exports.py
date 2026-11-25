"""任务包导出记录（IRL-1 B4b-1 / 迁移 18）：**只记录最近一次导出**，不改变
既有导出行为。

任务包清单（``manifest.json``）从 B4-P 起已带 ``data_version`` / ``min_reader``
/ ``schema_versions`` / ``originals_state``；本阶段追加两件事：

* 清单里加 ``snapshot_ids``：导出时任务中已冻结的 PRISMA 快照（按模式分组，
  只记录**已冻结**的 id；没有 → 空数组，不是 ``null``——「没有快照」是确定的
  事实）；
* 属主库里记一行 ``workflow_package_exports``（迁移 18）：最近一次导出所用
  清单口径与快照集合，供回读与审计。写入端的失败**不**改变导出结果（包已经
  生成并发出，记录只是审计线索），但失败会如实进日志。

迁移纪律沿用 ``review_corrections`` / ``review_prisma_snapshots``：版本行在
``BEGIN IMMEDIATE`` 内复查后写入，二跑零写入；真实旧库升级前写可验证备份
（已有可用备份才复用，临时名 ``.uuid.tmp`` 校验通过后原子替换），撞名/残缺/
并发都不锁死写入。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from coscreen import review_workflow as workflow

#: 迁移版本（全仓唯一；本模块独占 18）。
PACKAGE_EXPORTS_VERSION = 18
VERSIONS = (PACKAGE_EXPORTS_VERSION,)

_SCHEMA = '''
CREATE TABLE IF NOT EXISTS workflow_package_exports(
 export_id TEXT PRIMARY KEY,
 package_schema TEXT NOT NULL,
 data_version INTEGER NOT NULL DEFAULT 1,
 min_reader INTEGER NOT NULL DEFAULT 1,
 snapshot_ids_json TEXT NOT NULL DEFAULT '[]',
 created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_workflow_package_exports_created
 ON workflow_package_exports(created_at);
'''


def now() -> str:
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
            raise ValueError(f'任务包导出记录迁移备份不可用（复制结果校验失败）：{backup}')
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
        if version == PACKAGE_EXPORTS_VERSION:
            for statement in _SCHEMA.split(';'):
                if statement.strip():
                    conn.execute(statement)
        conn.execute('INSERT INTO workflow_migrations VALUES(?,?)', (version, now()))
        written.append(version)
    return written


def prepare_backup(db: str | Path) -> None:
    path = Path(db)
    if not path.is_file() or workflow.is_fresh_database(path):
        return
    with closing(workflow.connect(path, read_only=True)) as conn:
        _verified_backup(conn, path.with_name(path.name + '.pre-irl18-pkgexports.bak'))


def migrate(db: str | Path) -> None:
    """幂等迁移：建一张表 + 版本行 18。"""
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


def has_table(conn: sqlite3.Connection) -> bool:
    return workflow.has_table(conn, 'workflow_package_exports')


def record_export(db: str | Path, *, package_schema: str, data_version: int,
                  min_reader: int, snapshot_ids: dict[str, list[str]] | list[str],
                  created_at: str | None = None) -> str:
    """记一次导出（迁移 18 的表）。返回 ``export_id``。

    ``snapshot_ids`` 接受 ``{mode: [id, …]}`` 或扁平 ``[id, …]``；两种形状都
    按「去重后排序的列表」存进 ``snapshot_ids_json``，回读端不需要知道形态。
    表不存在（未迁移）时抛 ``sqlite3.OperationalError``，由调用方决定是否
    降级为日志（导出结果不受影响）。
    """
    if isinstance(snapshot_ids, dict):
        flat = sorted({str(item) for values in snapshot_ids.values()
                       for item in (values or ())})
    else:
        flat = sorted({str(item) for item in (snapshot_ids or ())})
    export_id = 'pkgexp-' + uuid.uuid4().hex[:20]
    path = Path(db)
    with closing(workflow.connect(path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            '''INSERT INTO workflow_package_exports(
                export_id,package_schema,data_version,min_reader,
                snapshot_ids_json,created_at) VALUES(?,?,?,?,?,?)''',
            (export_id, str(package_schema), int(data_version), int(min_reader),
             json.dumps(flat, ensure_ascii=False), created_at or now()))
    return export_id


def latest_export(db: str | Path) -> dict | None:
    """最近一次导出记录（回读/审计用）；表不存在或无记录 → ``None``。"""
    path = Path(db)
    if not path.is_file():
        return None
    with closing(workflow.connect(path, read_only=True)) as conn:
        if not has_table(conn):
            return None
        row = conn.execute(
            '''SELECT export_id,package_schema,data_version,min_reader,
                      snapshot_ids_json,created_at
               FROM workflow_package_exports
               ORDER BY created_at DESC, export_id DESC LIMIT 1''').fetchone()
    if row is None:
        return None
    try:
        snapshot_ids = json.loads(row[4] or '[]')
    except (TypeError, ValueError):
        snapshot_ids = []
    return {'export_id': row[0], 'package_schema': row[1],
            'data_version': int(row[2]), 'min_reader': int(row[3]),
            'snapshot_ids': list(snapshot_ids), 'created_at': row[5]}


def frozen_snapshot_ids(db: str | Path) -> dict[str, list[str]]:
    """任务里已冻结的 PRISMA 快照：``{mode: [snapshot_id, …]}``（空 → 空字典）。

    读不到快照表（旧库未迁移）→ 空字典（如实「无快照」）；其它读障碍照常
    上抛，由调用方译成 503，绝不当作「没有快照」。
    """
    path = Path(db)
    if not path.is_file():
        return {}
    with closing(workflow.connect(path, read_only=True)) as conn:
        if not workflow.has_table(conn, 'prisma_metric_snapshots'):
            return {}
        rows = conn.execute(
            '''SELECT mode, snapshot_id FROM prisma_metric_snapshots
               ORDER BY created_at, snapshot_id''').fetchall()
    grouped: dict[str, list[str]] = {}
    for mode, snapshot_id in rows:
        grouped.setdefault(str(mode), []).append(str(snapshot_id))
    return {mode: sorted(values) for mode, values in grouped.items()}
