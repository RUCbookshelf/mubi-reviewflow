"""持久化文献导入记录与上传原件。"""

from __future__ import annotations

import json
import hashlib
import logging
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

#: 连接忙等上限（毫秒）。历史库与任务库同目录、被并发导入与列表端点共享：
#: 原先沿用 sqlite3 默认 5 000ms 且 journal=delete，另一进程持写锁超过 5s
#: 时 save_import 直接抛 ``OperationalError: database is locked``（r9 夜扫
#: b06·F4-71 实测 5.48s）。放宽忙等并切 WAL：读不阻塞写、写不阻塞读，写写
#: 之间排队而非立即失败。
_BUSY_TIMEOUT_MS = 15000

#: 失败导入的原件保留期（秒）：失败批次的原始字节只用于排障，到期后在
#: 下一次写入时清理；历史行与失败原因永久保留。刻意不立即删除——失败路径
#: 也覆盖「catalogue 已变，请重试」这类可重试 409，立刻删原件会破坏重试。
FAILED_FILE_RETENTION_SECONDS = 7 * 24 * 3600

#: 每个 (task_id, screener) 作用域保留的最新导入条数。历史库此前只增不删：
#: 每次导入（含失败导入）都把原件 BLOB（单次上限 20×100MB）永久留在库里
#: （r9 夜扫 b06·F4-72）。保留策略按作用域裁剪最旧行并级联删除原件；本次
#: 写入的行恒在保留窗口内，合法大导入不会被拒绝，不构成 R2。
MAX_RETAINED_IMPORTS = 200


def _connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=_BUSY_TIMEOUT_MS / 1000)
    try:
        _prepare_history(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _prepare_history(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA busy_timeout=15000")
    # 两个连接首次同时切换 WAL，SQLite 可能不等 busy_timeout 就返回 SQLITE_BUSY。
    deadline = time.monotonic() + _BUSY_TIMEOUT_MS / 1000
    for attempt in range(4):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY
                    or attempt == 3 or time.monotonic() >= deadline):
                raise
            time.sleep(0.01 * 2 ** attempt)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS imports (
            import_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            screener TEXT NOT NULL,
            imported_at TEXT NOT NULL,
            import_type TEXT NOT NULL CHECK (import_type IN ('single', 'batch')),
            stats_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS imports_scope_idx
            ON imports(task_id, screener, imported_at DESC);
        CREATE TABLE IF NOT EXISTS import_files (
            import_id TEXT NOT NULL REFERENCES imports(import_id) ON DELETE CASCADE,
            file_index INTEGER NOT NULL CHECK (file_index >= 0),
            filename TEXT NOT NULL,
            content BLOB NOT NULL,
            sha256 TEXT NOT NULL,
            archive_state TEXT NOT NULL DEFAULT 'available',
            PRIMARY KEY(import_id, file_index)
        );
    """)
    # IRL-1 D1-31：原件清理（purge_original）只把 content 置空、行保留——与
    # 「本来就上传了空文件」在字节长度上无法区分。上传层对空文件已在 HTTP 处
    # 拒（413），但存储层可写入 0 字节（composition/save_import 直呼），所以用
    # 显式标记区分。本库无迁移账本，用 PRAGMA table_info 判缺才加列（幂等，
    # 不破坏旧库打开）：archive_state='removed' 表示原件已被更正命令清理。
    columns = {row[1] for row in conn.execute('PRAGMA table_info(import_files)')}
    if 'archive_state' not in columns:
        # 仅旧库需要写锁。拿到锁后再看一次，另一请求可能已在等候期间补齐了列。
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in conn.execute('PRAGMA table_info(import_files)')}
            if 'archive_state' not in columns:
                conn.execute("ALTER TABLE import_files ADD COLUMN archive_state TEXT "
                             "NOT NULL DEFAULT 'available'")


def delete_import(
    path: str | Path, import_id: str, *,
    task_id: str | None = None, screener: str | None = None,
) -> bool:
    """删除一条导入历史记录及其原件；返回是否删除。

    r9 夜扫 b06·F4-72：历史库此前没有任何删除入口（失败导入也永久保留原件
    BLOB）。作用域参数可选：给出时只有匹配 task/screener 的行可被删除，
    与读路径的范围口径一致。
    """
    with closing(_connect(path)) as conn, conn:
        sql = "SELECT 1 FROM imports WHERE import_id=?"
        params: list[object] = [import_id]
        if task_id is not None:
            sql += " AND task_id=?"
            params.append(task_id)
        if screener is not None:
            sql += " AND screener=?"
            params.append(screener)
        if conn.execute(sql, params).fetchone() is None:
            return False
        conn.execute("DELETE FROM import_files WHERE import_id=?", (import_id,))
        return conn.execute(
            "DELETE FROM imports WHERE import_id=?", (import_id,)).rowcount > 0


def has_import(
    path: str | Path, *, task_id: str, screener: str, import_id: str,
) -> bool:
    """这一行导入历史还在不在。后台导入重算一遍时接着用原来那一行（历史里只留
    一行），动笔之前先问这一句；不在就照常另起一行。"""
    with closing(_connect(path)) as conn:
        return conn.execute(
            "SELECT 1 FROM imports WHERE import_id=? AND task_id=? AND screener=?",
            (import_id, task_id, screener),
        ).fetchone() is not None


#: 导入比到一半目录变了、按最新的库重算过：导入历史那一行和导入报告里都带上这个。
MATCHED_AGAIN = {"again": 1, "reason": "catalogue_changed"}


def task_history_path(task_dir: str | Path) -> Path:
    """一个任务的导入历史库（和 ``custom_backend.main._import_history_db`` 是同一个文件）。"""
    return Path(task_dir) / "import_history.sqlite3"


def settle_unfinished_import(path: str | Path, import_id: str, note: dict) -> bool:
    """一次导入没有做完：它的那一行要是还写着「准备中」，照实改成没做完（并进 ``note``）。

    没做完的两种：服务器中途重启；重算的那一遍还没碰到导入历史就停了。已经落定的行
    （做完了、失败了、或者已经这样写过一次）不动——同一行只落定一次。返回改没改。
    """
    if not Path(path).is_file():
        return False
    with closing(_connect(path)) as conn, conn:
        row = conn.execute(
            "SELECT stats_json FROM imports WHERE import_id=?", (import_id,)).fetchone()
        if row is None:
            return False
        stats = _decode_stats(row[0])
        if stats.get("status") != "preparing":
            return False
        stats.update(note)
        conn.execute("UPDATE imports SET stats_json=? WHERE import_id=?",
                     (json.dumps(stats, ensure_ascii=False, allow_nan=False), import_id))
        return True


def _prune_imports(conn: sqlite3.Connection, task_id: str, screener: str) -> int:
    """按保留策略裁剪该作用域最旧的导入行（级联删除原件），返回删除条数。

    只删**本作用域**中排序在最新 ``MAX_RETAINED_IMPORTS`` 之外的行：本次
    刚写入的导入恒在窗口内，合法大导入不会被拒绝（R2）。
    """
    stale = [row[0] for row in conn.execute(
        "SELECT import_id FROM imports WHERE task_id=? AND screener=? "
        "ORDER BY imported_at DESC, import_id DESC LIMIT -1 OFFSET ?",
        (task_id, screener, MAX_RETAINED_IMPORTS),
    ).fetchall()]
    for import_id in stale:
        conn.execute("DELETE FROM import_files WHERE import_id=?", (import_id,))
        conn.execute("DELETE FROM imports WHERE import_id=?", (import_id,))
    return len(stale)


def _prune_failed_files(conn: sqlite3.Connection) -> int:
    """清理**已过保留期**的失败导入原件，返回清理条数（b06·F4-72）。

    失败批次的原始字节只用于排障；超过 ``FAILED_FILE_RETENTION_SECONDS``
    后删除，历史行与失败原因保留。保留期而非立即删除是刻意的：失败路径
    也覆盖「catalogue 在匹配期间变化，请重试」这类**可重试** 409，立刻删
    原件会让用户的重试丢掉原始文件（R2：不得把合法导入路径变难）。
    """
    cutoff = (datetime.now(timezone.utc)
              - timedelta(seconds=FAILED_FILE_RETENTION_SECONDS)
              ).isoformat(timespec="microseconds")
    stale = [row[0] for row in conn.execute(
        "SELECT i.import_id FROM imports i "
        "WHERE i.imported_at < ? "
        # A damaged legacy summary cannot prove the import failed. Preserve
        # its original and continue pruning only well-formed failed entries.
        "AND CASE WHEN json_valid(i.stats_json) "
        "THEN json_extract(i.stats_json, '$.status') END = 'failed' "
        "AND EXISTS (SELECT 1 FROM import_files f WHERE f.import_id = i.import_id) "
        "ORDER BY i.imported_at",
        (cutoff,),
    ).fetchall()]
    for import_id in stale:
        conn.execute("DELETE FROM import_files WHERE import_id=?", (import_id,))
    return len(stale)


def save_import(
    path: str | Path,
    *,
    task_id: str,
    screener: str,
    import_type: str,
    stats: dict,
    files: Iterable[tuple[str, bytes | str | Path]],
) -> str:
    """Store one successful import and its original files; return its history ID."""
    if import_type not in {"single", "batch"}:
        raise ValueError("import_type must be 'single' or 'batch'")
    import_id = uuid.uuid4().hex
    imported_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    serialized_stats = json.dumps(stats, ensure_ascii=False, allow_nan=False)
    try:
        with closing(_connect(path)) as conn, conn:
            conn.execute(
                "INSERT INTO imports VALUES (?, ?, ?, ?, ?, ?)",
                (import_id, task_id, screener, imported_at, import_type, serialized_stats),
            )
            for index, (filename, content) in enumerate(files):
                raw = content if isinstance(content, bytes) else Path(content).read_bytes()
                # D1-31：显式列名（表新增 archive_state 后位置式 VALUES 会错位）。
                conn.execute(
                    "INSERT INTO import_files(import_id,file_index,filename,content,sha256,"
                    "archive_state) VALUES (?, ?, ?, ?, ?, 'available')",
                    (import_id, index, filename, sqlite3.Binary(raw), hashlib.sha256(raw).hexdigest()),
                )
            _prune_imports(conn, task_id, screener)
            _prune_failed_files(conn)
    except sqlite3.OperationalError as exc:
        # r9 夜扫 b06·F4-71：锁等待耗尽后原样抛英文 OperationalError，调用方
        # 只能给用户一个 500。翻译成可展示的中文 ValueError。
        raise ValueError(f"导入历史库暂不可写，请稍后重试（{exc}）。") from exc
    except BaseException:
        # 失败导入不得留下半截行/孤儿 BLOB（b06·F4-72）：清理本次写入的
        # 记录，历史库保持写入前状态。
        try:
            with closing(_connect(path)) as conn, conn:
                conn.execute("DELETE FROM import_files WHERE import_id=?", (import_id,))
                conn.execute("DELETE FROM imports WHERE import_id=?", (import_id,))
        except (sqlite3.Error, ValueError):
            logger.warning("清理失败导入历史 %s 时出错", import_id, exc_info=True)
        raise
    return import_id


def list_imports(
    path: str | Path, *, task_id: str, screener: str, limit: int = 20, offset: int = 0,
) -> tuple[list[dict], int | None]:
    """Return newest history rows scoped to exactly one task and screener.

    ``limit`` 必须 ≥ 1、``offset`` 必须 ≥ 0：此前 ``limit=0`` 时游标不前进
    （按 next 续拉无限空转）、``limit=-1`` 时 next 为负（r9 夜扫 b15·F4-75）。
    HTTP 调用方已用 ``ge=1``/``ge=0`` 挡住，模块层同样拒绝非法分页参数。
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit 必须是 ≥ 1 的整数")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("offset 必须是 ≥ 0 的整数")
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            "SELECT import_id, task_id, screener, imported_at, import_type, stats_json "
            "FROM imports WHERE task_id = ? AND screener = ? "
            "ORDER BY imported_at DESC, import_id DESC LIMIT ? OFFSET ?",
            (task_id, screener, limit + 1, offset),
        ).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        ids = [row[0] for row in rows]
        file_rows = []
        if ids:
            marks = ",".join("?" for _ in ids)
            file_rows = conn.execute(
                "".join((
                    "SELECT import_id, file_index, filename, length(content), sha256 ",
                    "FROM import_files WHERE import_id IN (", marks, ") ",
                    "ORDER BY import_id, file_index",
                )),
                ids,
            ).fetchall()

    files_by_import: dict[str, list[dict]] = {}
    for import_id, index, filename, size_bytes, sha256 in file_rows:
        files_by_import.setdefault(import_id, []).append({
            "id": index,
            "name": filename,
            "size": size_bytes,
            "sha256": sha256,
        })
    imports = [
        {
            "id": row[0],
            "created_at": row[3],
            "result": _decode_stats(row[5]),
            "files": files_by_import.get(row[0], []),
        }
        for row in rows
    ]
    return imports, offset + limit if has_more else None


def _decode_stats(text: object) -> dict:
    """逐行解码 stats_json；损坏行降级为空摘要而不是拖垮整个端点。

    r9 夜扫 b15·F4-74：此前 ``json.loads`` 无防护，一行坏数据令
    ``GET /import-history`` 每次 500（故障半径=整端点）。正常写入（:save_
    import / update_import_stats 均 allow_nan=False）不会产生坏行，触发需
    库外改写/部分写；降级后该行仍出现在列表里，其余行与分页完整。
    """
    try:
        value = json.loads(text) if isinstance(text, (str, bytes, bytearray)) else None
    except (TypeError, ValueError):
        logger.warning("导入历史 stats_json 损坏，已降级为空摘要：%r", text)
        return {}
    return value if isinstance(value, dict) else {}


def get_import_file(
    path: str | Path,
    *,
    task_id: str,
    screener: str,
    import_id: str,
    file_index: int,
) -> tuple[str, bytes] | None:
    """Fetch one original file only through its task and screener scope.

    IRL-1 D1-31：原件被 purge_original 清理后行仍在但字节为空。返回 ``None``
    让下载端点走 410 ``original_removed``（前端历史 id 路径与工作流 batch_id
    路径共用此判据），而不是把空文件当成功下载。空内容只在**已标记**
    ``archive_state='removed'`` 时才视为已清理：未标记的 0 字节行按原样返回
    （上传层本就拒空文件，此分支仅为不误伤历史库里的合法零字节样例行）。
    """
    with closing(_connect(path)) as conn:
        row = conn.execute(
            "SELECT f.filename, f.content, f.archive_state FROM import_files f "
            "JOIN imports i ON i.import_id = f.import_id "
            "WHERE i.task_id = ? AND i.screener = ? AND i.import_id = ? "
            "AND f.file_index = ?",
            (task_id, screener, import_id, file_index),
        ).fetchone()
    if row is None:
        return None
    state = row[2] if len(row) > 2 else 'available'
    if (state or 'available') == 'removed':
        return None
    return (row[0], bytes(row[1]))


def update_import_stats(
    path: str | Path, import_id: str, stats: dict, *,
    task_id: str | None = None, screener: str | None = None,
) -> None:
    """Update derived progress only; archived original bytes remain immutable.

    r9 夜扫 b15·F4-73：此前 UPDATE 只按裸 ``import_id`` 匹配且不查 rowcount，
    未知 id 静默 no-op，任何调用方拿到别的作用域的 id 即可跨 screener 改写。
    现支持 task_id/screener 作用域过滤，匹配 0 行时抛 ValueError（未知 id
    不是合法输入，不静默吞掉）。

    另（b06·F4-72）：``status='failed'`` 的导入不再永久占用原始字节——失败
    批次没有产生任何 active 行，原件只用于排障；历史行与失败原因保留。
    """
    payload = json.dumps(stats, ensure_ascii=False, allow_nan=False)
    sql = "UPDATE imports SET stats_json=? WHERE import_id=?"
    params: list[object] = [payload, import_id]
    if task_id is not None:
        sql += " AND task_id=?"
        params.append(task_id)
    if screener is not None:
        sql += " AND screener=?"
        params.append(screener)
    with closing(_connect(path)) as conn, conn:
        changed = conn.execute(sql, params).rowcount
        if changed == 0:
            raise ValueError("导入历史记录不存在或不属于当前任务/筛选员，统计未更新。")
