# -*- coding: utf-8 -*-
"""Report ↔ study 关系：单键布局到复合键布局的惰性升级与读取。

``review_reports`` 的历史主键是单列 ``zotero_key``（一份报告只能归一项研究）。
B3a 起一份报告可以挂多项研究、一项研究可以挂多份报告，主键改为
``(study_id, zotero_key)`` 并新增 ``role/locator/basis/effective_version``。

升级是**惰性**的：``coscreen/db.py`` 一行不改（D1-51），由写入口（本轮是
``review_analysis.save_study``，后续归组命令同用）在业务事务之前调用
:func:`ensure_composite`。读路径经 :func:`links` 统一取值，旧布局给默认值。

约束（与 DESIGN-B3 §B 实测一致）：

* ``PRAGMA foreign_keys`` 在事务内是空操作，必须在 ``BEGIN IMMEDIATE`` 之前
  关闭、``finally`` 里恢复原值。
* 备份必须在**持有写锁之后**取得（保证等于迁移前最后的已提交状态）。同连接
  在写事务内 ``backup()`` 会死锁（本轮实测：>20s 无返回），因此用第二个只读
  连接对同一文件做 ``backup()``；WAL 下该只读连接看到的是最后一个已提交快照。
* 库里若有 view/trigger（或别的表的外键）引用 ``review_reports``，升级
  fail-closed：抛 ``layout_conflict``，不改任何东西。
* 所有 SQL 均为字面量常量；可选条件用独立常量或 ``?`` 绑定，不拼字符串。
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

LAYOUT_SINGLE = "single"
LAYOUT_COMPOSITE = "composite"

#: 复合布局必须同时具备的附加列（与主键信号独立的第二判据）。
LINK_COLUMNS = frozenset({"role", "locator", "basis", "effective_version"})

#: 旧布局下 ``links()`` 的默认值（D1-51：读路径对旧库给默认 role/版本）。
DEFAULT_ROLE = "primary"
DEFAULT_LOCATOR = ""
DEFAULT_BASIS = ""
DEFAULT_EFFECTIVE_VERSION = 1

#: 关系角色枚举（契约 §2 ``edit_study_links`` 的 ``role``）。
LINK_ROLES = frozenset({"primary", "supplementary", "other"})

#: 升级失败的原因码（API 层译成结构化 503 ``storage_unavailable``）。
REASON_LAYOUT_CONFLICT = "layout_conflict"
REASON_UPGRADE_FAILED = "library_upgrade_failed"

_COLUMNS_SQL = "SELECT name,pk FROM pragma_table_info('review_reports')"
_STUDY_COLUMNS_SQL = "SELECT name FROM pragma_table_info('review_studies')"
_ROW_COUNT_SQL = "SELECT COUNT(*) FROM review_reports"
_NEW_ROW_COUNT_SQL = "SELECT COUNT(*) FROM review_reports_new"
_DISTINCT_PAIR_COUNT_SQL = (
    "SELECT COUNT(*) FROM (SELECT DISTINCT study_id, zotero_key FROM review_reports_new)"
)
#: 候选冲突对象（view/trigger/table）；精确判定在 Python 里做（N-2）：子串
#: 匹配会把 ``review_reports_history`` 这类名字沾边的无关表误判为冲突。
_LAYOUT_OBJECTS_SQL = (
    "SELECT type, name, COALESCE(sql, '') FROM sqlite_master "
    "WHERE type IN ('view', 'trigger', 'table') "
    "AND name NOT LIKE 'sqlite_%' AND name <> 'review_reports'"
)
_TABLE_EXISTS_SQL = (
    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_reports'"
)

_CREATE_NEW_SQL = """CREATE TABLE review_reports_new(
  zotero_key TEXT NOT NULL REFERENCES articles(zotero_key),
  study_id TEXT NOT NULL REFERENCES review_studies(id),
  role TEXT NOT NULL DEFAULT 'primary',
  locator TEXT NOT NULL DEFAULT '',
  basis TEXT NOT NULL DEFAULT '',
  effective_version INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(study_id, zotero_key))"""
_COPY_ROWS_SQL = (
    "INSERT INTO review_reports_new(zotero_key,study_id) "
    "SELECT zotero_key,study_id FROM review_reports"
)
_DROP_OLD_SQL = "DROP TABLE review_reports"
_RENAME_NEW_SQL = "ALTER TABLE review_reports_new RENAME TO review_reports"
_CREATE_STUDY_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_review_reports_study ON review_reports(study_id)"
)
_CREATE_REPORT_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_review_reports_report ON review_reports(zotero_key)"
)
_ADD_STUDY_UPDATED_AT_SQL = (
    "ALTER TABLE review_studies ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''"
)

_SINGLE_ALL_SQL = (
    "SELECT study_id, zotero_key FROM review_reports ORDER BY study_id, zotero_key"
)
_SINGLE_ONE_SQL = (
    "SELECT study_id, zotero_key FROM review_reports WHERE study_id=? ORDER BY zotero_key"
)
_COMPOSITE_ALL_SQL = (
    "SELECT study_id, zotero_key, role, locator, basis, effective_version "
    "FROM review_reports ORDER BY study_id, zotero_key"
)
_COMPOSITE_ONE_SQL = (
    "SELECT study_id, zotero_key, role, locator, basis, effective_version "
    "FROM review_reports WHERE study_id=? ORDER BY zotero_key"
)
_STUDIES_UPDATED_AT_SQL = "SELECT id, updated_at FROM review_studies"

#: 表数大于零的可用性判据之一（与 review_corrections._backup_usable 同款）。
_TABLE_COUNT_SQL = "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"


class ReviewReportsUpgradeError(Exception):
    """``review_reports`` 布局升级失败（调用方不得退回旧 SQL 写入）。

    ``code`` 是 ``layout_conflict`` 或 ``library_upgrade_failed``；``detail``
    只用于日志与 ``params`` 说明，不含路径等私密信息。
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


def _columns(conn: sqlite3.Connection) -> tuple[dict[str, int], list[str]]:
    """``(列名→主键序号, 按主键序号排序的主键列)``。"""
    rows = conn.execute(_COLUMNS_SQL).fetchall()
    columns = {row[0]: int(row[1] or 0) for row in rows}
    ordered = [name for name, position in sorted(columns.items(), key=lambda item: item[1])
               if position > 0]
    return columns, ordered


def layout(conn: sqlite3.Connection) -> str:
    """返回 ``'single'`` 或 ``'composite'``（D1-51 两个独立信号）。

    表不存在时按 ``'single'``（升级路径会直接建复合表）；表存在但主键列集合
    或附加列任一不满足即 ``'single'``。
    """
    columns, primary = _columns(conn)
    if not columns:
        return LAYOUT_SINGLE
    if primary == ["study_id", "zotero_key"] and LINK_COLUMNS <= set(columns):
        return LAYOUT_COMPOSITE
    return LAYOUT_SINGLE


def _resolve_db_path(conn: sqlite3.Connection, db_path) -> Path | None:
    if db_path is not None:
        return Path(db_path)
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
    except sqlite3.Error:
        return None
    if not row or not row[2]:
        return None
    return Path(row[2])


def _backup_usable(path: Path) -> bool:
    """``quick_check == ok`` 且表数 > 0（与 review_corrections 同款判据）。

    注意用 ``closing`` 显式关闭：``with sqlite3.connect(...)`` 只管理事务，不关
    连接，Windows 上残留句柄会让随后的 ``replace`` 报 WinError 32。
    """
    try:
        with closing(sqlite3.connect(str(path))) as probe:
            tables = probe.execute(_TABLE_COUNT_SQL).fetchone()[0]
            integrity = probe.execute("PRAGMA quick_check").fetchone()
    except (sqlite3.Error, OSError, ValueError):
        return False
    return int(tables) > 0 and bool(integrity) and integrity[0] == "ok"


def _verified_backup(db_path: Path) -> Path:
    """持锁期间**总是**取新备份，校验通过后原子替换旧备份文件（D1-57）。

    升级对每个库至多发生一次，不存在「需要复用」的场景：库文件可能被换成
    另一个旧布局副本（用户恢复旧备份、任务包回读既有目录），复用旧备份会
    让本次升级真正的回退点丢失。临时名写入并校验后才 ``replace``，半成品
    不冒充备份；新备份校验失败时抛错并**保留旧文件**（本次升级失败即关
    闭，可重试）。第二个**只读**连接对同一文件做在线备份（同连接写事务内
    ``backup()`` 会死锁，本轮实测）；并发第二次进入在写锁内复检为复合后
    提前返回，不会走到这里重复取备份。
    """
    backup = db_path.with_name(db_path.name + ".pre-review-reports-composite.bak")
    tmp = backup.with_name(backup.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        source = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro",
                                 uri=True, timeout=15)
        try:
            target = sqlite3.connect(str(tmp), timeout=15)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        if not _backup_usable(tmp):
            raise ReviewReportsUpgradeError(
                REASON_UPGRADE_FAILED, "backup verification failed")
        tmp.replace(backup)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return backup


#: 恢复 ``foreign_keys`` 用两条**字面量** PRAGMA（不拼 SQL 文本）。
_FK_ON_SQL = "PRAGMA foreign_keys=ON"
_FK_OFF_SQL = "PRAGMA foreign_keys=OFF"


def _restore_foreign_keys(conn: sqlite3.Connection, previous: int) -> None:
    """把 ``foreign_keys`` 恢复为进入升级前的值（字面量二选一）。"""
    conn.execute(_FK_ON_SQL if previous else _FK_OFF_SQL)


def _assert_no_layout_conflict(conn: sqlite3.Connection) -> None:
    """外部对象真引用 ``review_reports`` 才拒绝升级（fail-closed；N-2 精确判定）。

    view/trigger：SQL 里出现表名 token（词边界，``review_reports_history``
    不算）；其他表：SQL 里出现 ``REFERENCES review_reports`` 外键引用。
    """
    token = re.compile(r"(?<![a-z0-9_])review_reports(?![a-z0-9_])")
    hits = []
    for obj_type, name, sql in conn.execute(_LAYOUT_OBJECTS_SQL).fetchall():
        text = sql.lower()
        if obj_type in ("view", "trigger"):
            referenced = token.search(text) is not None
        else:
            # N-2：容忍带引号/方括号/反引号的标识符与任意空白、大小写——
            # 把引号类字符折叠为空白、连续空白折叠为单空格后再找引用短语，
            # 否则 `REFERENCES "review_reports"` 之类漏判会让升级后
            # foreign_key_check 永久 mismatch（fail-open）。
            compact = re.sub(r"\s+", " ", re.sub(r"[\"'`\[\]]", " ", text))
            referenced = "references review_reports" in compact
        if referenced:
            hits.append((obj_type, name))
    if hits:
        names = ", ".join("%s:%s" % (row[0], row[1]) for row in hits[:3])
        raise ReviewReportsUpgradeError(
            REASON_LAYOUT_CONFLICT,
            "objects reference review_reports: " + names)


def _ensure_studies_updated_at(conn: sqlite3.Connection) -> None:
    columns = {row[0] for row in conn.execute(_STUDY_COLUMNS_SQL).fetchall()}
    if columns and "updated_at" not in columns:
        conn.execute(_ADD_STUDY_UPDATED_AT_SQL)


#: 悬挂的关联（业务键，D1-61）：``study_id`` 不在 ``review_studies`` 或
#: ``zotero_key`` 不在 ``articles`` 的行。不按 ``PRAGMA foreign_key_check``
#: 的 rowid 差量比较——表重建后 rowid 重排，既存悬挂行会被误判为「新增」。
_DANGLING_LINKS_SQL = (
    "SELECT study_id, zotero_key FROM review_reports "
    "WHERE study_id NOT IN (SELECT id FROM review_studies) "
    "OR zotero_key NOT IN (SELECT zotero_key FROM articles)"
)


def _dangling_links(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    """当前悬挂的 ``(study_id, zotero_key)`` 业务键集合。"""
    return {(row[0], row[1])
            for row in conn.execute(_DANGLING_LINKS_SQL).fetchall()}


def _rebuild(conn: sqlite3.Connection, pre_dangling: set[tuple[str, str]]) -> None:
    """建新表 → 拷行 → 校验 → 替换 → 重建索引 → 差量悬挂检查（D1-61）。"""
    existing = conn.execute(_ROW_COUNT_SQL).fetchone()[0]
    conn.execute(_CREATE_NEW_SQL)
    conn.execute(_COPY_ROWS_SQL)
    copied = conn.execute(_NEW_ROW_COUNT_SQL).fetchone()[0]
    distinct = conn.execute(_DISTINCT_PAIR_COUNT_SQL).fetchone()[0]
    if copied != existing or distinct != copied:
        raise ReviewReportsUpgradeError(
            REASON_UPGRADE_FAILED,
            "row count mismatch %s/%s (distinct %s)" % (existing, copied, distinct))
    conn.execute(_DROP_OLD_SQL)
    conn.execute(_RENAME_NEW_SQL)
    conn.execute(_CREATE_STUDY_INDEX_SQL)
    conn.execute(_CREATE_REPORT_INDEX_SQL)
    new_dangling = _dangling_links(conn) - pre_dangling
    if new_dangling:
        raise ReviewReportsUpgradeError(
            REASON_UPGRADE_FAILED,
            "new dangling links %r" % (sorted(new_dangling)[:3],))


def ensure_composite(conn: sqlite3.Connection, db_path=None) -> dict:
    """把 ``review_reports`` 惰性升级为复合主键布局（幂等；已复合零写入）。

    返回 ``{"upgraded": bool, "layout": str, "backup": str|None}``。失败抛
    :class:`ReviewReportsUpgradeError`，事务已回滚、``foreign_keys`` 已恢复；
    **不会**退回旧 SQL 继续写（调用方须译成结构化 503）。
    """
    if conn.in_transaction:
        # 升级必须在自己的事务边界内（PRAGMA foreign_keys 在事务内无效）。
        raise ReviewReportsUpgradeError(
            REASON_UPGRADE_FAILED, "ensure_composite requires no active transaction")
    if layout(conn) == LAYOUT_COMPOSITE:
        return {"upgraded": False, "layout": LAYOUT_COMPOSITE, "backup": None}

    path = _resolve_db_path(conn, db_path)
    _assert_no_layout_conflict(conn)

    if not conn.execute(_TABLE_EXISTS_SQL).fetchone():
        # 表不存在（极少见：调用方未经 _connect 建表）：直接建复合表。
        original = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            if layout(conn) == LAYOUT_COMPOSITE:
                conn.commit()
                return {"upgraded": False, "layout": LAYOUT_COMPOSITE, "backup": None}
            conn.execute(_CREATE_NEW_SQL)
            conn.execute(_RENAME_NEW_SQL)
            conn.execute(_CREATE_STUDY_INDEX_SQL)
            conn.execute(_CREATE_REPORT_INDEX_SQL)
            _ensure_studies_updated_at(conn)
            conn.commit()
        except ReviewReportsUpgradeError:
            if conn.in_transaction:
                conn.rollback()
            raise
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise ReviewReportsUpgradeError(REASON_UPGRADE_FAILED, repr(exc)) from exc
        finally:
            _restore_foreign_keys(conn, original)
        return {"upgraded": True, "layout": LAYOUT_COMPOSITE, "backup": None}

    original_fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    # 事务外关闭（事务内是空操作，DESIGN-B3 §B.2 实测）。
    conn.execute("PRAGMA foreign_keys=OFF")
    backup: Path | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        # 复检：另一进程可能已升级（写锁内结果不会被并发提交作废）。
        if layout(conn) == LAYOUT_COMPOSITE:
            conn.commit()
            return {"upgraded": False, "layout": LAYOUT_COMPOSITE, "backup": None}
        # 持锁取备份：等于迁移前最后的已提交状态。
        if path is not None and path.is_file():
            backup = _verified_backup(path)
        pre_dangling = _dangling_links(conn)
        _rebuild(conn, pre_dangling)
        _ensure_studies_updated_at(conn)
        conn.commit()
    except ReviewReportsUpgradeError:
        if conn.in_transaction:
            conn.rollback()
        raise
    except (sqlite3.Error, OSError) as exc:
        if conn.in_transaction:
            conn.rollback()
        raise ReviewReportsUpgradeError(REASON_UPGRADE_FAILED, repr(exc)) from exc
    finally:
        _restore_foreign_keys(conn, original_fk)
    return {
        "upgraded": True,
        "layout": LAYOUT_COMPOSITE,
        "backup": str(backup) if backup is not None else None,
    }


def links(conn: sqlite3.Connection, study_id: str | None = None) -> list[dict]:
    """关系列表；旧布局给默认 ``role/locator/basis/effective_version``。

    每项：``study_id, report_id, role, locator, basis, effective_version,
    updated_at``。``updated_at`` 取所属研究的 ``updated_at``（旧布局无该列，
    恒为 ``None``）。
    """
    if layout(conn) == LAYOUT_COMPOSITE:
        rows = conn.execute(
            _COMPOSITE_ONE_SQL if study_id is not None else _COMPOSITE_ALL_SQL,
            (study_id,) if study_id is not None else (),
        ).fetchall()
        items = [{
            "study_id": row[0],
            "report_id": row[1],
            "role": row[2],
            "locator": row[3],
            "basis": row[4],
            "effective_version": int(row[5] or 0),
        } for row in rows]
    else:
        rows = conn.execute(
            _SINGLE_ONE_SQL if study_id is not None else _SINGLE_ALL_SQL,
            (study_id,) if study_id is not None else (),
        ).fetchall()
        items = [{
            "study_id": row[0],
            "report_id": row[1],
            "role": DEFAULT_ROLE,
            "locator": DEFAULT_LOCATOR,
            "basis": DEFAULT_BASIS,
            "effective_version": DEFAULT_EFFECTIVE_VERSION,
        } for row in rows]
    columns = {row[0] for row in conn.execute(_STUDY_COLUMNS_SQL).fetchall()}
    updated_at: dict[str, str | None] = {}
    if "updated_at" in columns:
        updated_at = {row[0]: row[1] for row in conn.execute(_STUDIES_UPDATED_AT_SQL)}
    for item in items:
        item["updated_at"] = updated_at.get(item["study_id"])
    return items
