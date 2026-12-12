"""既有库题名标点回填 —— 早期解析器把题名首尾的成对括号、方括号、引号、
问号与全角标点剥掉后入库，并随导出传出。本模块按 ``raw_json`` 里保留的
来源题名把标点补回 ``articles.title``。

只改 ``articles.title`` 一列，且只在该列的当前值**可证明**是旧解析器对某个
唯一来源题名的输出时才写：

- 来源题名缺失（``raw_json`` 不可读、无题名字段或为空）→ 保留现状；
- 来源题名不唯一（RIS 记录带多个取值不同的 TI/T1，CSV 多个题名列取值
  不同）→ 保留现状；
- 当前值既不等于 ``normalize_title(来源题名)``（旧解析器的输出，说明已被
  人工修订或不是这条来源写的）也不等于来源题名的展示形态 → 保留现状；
- 当前值已是来源题名的展示形态 → 无需再写（重复执行幂等）。

键、content_hash、raw_json、来源记录与同名核验状态一概不动：匹配键与记录
身份本就按剥标点的题名计算，与展示题名无关。

命令行（默认只预演；加 ``--apply`` 才写库，变更清单先落日志再提交）::

    python -m coscreen.title_backfill <库文件.db> [--apply] [--log 变更日志.jsonl]

库文件须在应用关闭时处理（与筛选器共用一个 SQLite 文件）。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from coscreen.normalize import display_title, normalize_title
from coscreen.parsers.csv_parser import _build_column_map
from coscreen.parsers.ris_parser import _TITLE_KEYS, _record_view

#: 逐行处置。
RESTORED = "restored"
ALREADY_RESTORED = "already_restored"
UNCHANGED = "unchanged"
KEPT_NO_SOURCE = "kept_no_source"
KEPT_SOURCE_CONFLICT = "kept_source_conflict"
KEPT_REVISED = "kept_revised"

OUTCOMES = (RESTORED, ALREADY_RESTORED, UNCHANGED, KEPT_NO_SOURCE,
            KEPT_SOURCE_CONFLICT, KEPT_REVISED)

_SELECT_ARTICLES = (
    "SELECT zotero_key, title, raw_json, source_format FROM articles "
    "ORDER BY import_order, zotero_key"
)
_UPDATE_TITLE = "UPDATE articles SET title=? WHERE zotero_key=?"


def _text_values(value) -> list[str]:
    """把一个字段值展开为非空文本列表（列表/元组逐项展开，其余按单个值；None 为空）。"""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    return [text for text in (" ".join(str(item).split()) for item in items) if text]


def source_title(raw: object, source_format: object) -> tuple[str, bool]:
    """从一条记录的 ``raw_json`` 取来源题名：返回 (题名, 是否唯一)。

    取值规则与解析器同一：RIS 记录看 TI/T1 的全部候选键，CSV 行看映射到
    题名的全部列。全部非空取值去重后恰好一个才算唯一；缺失返回 ``""``。
    """
    if not isinstance(raw, dict):
        return "", False
    if str(source_format or "").lower() == "csv":
        columns = _build_column_map([str(key) for key in raw])
        keys = columns.get("title") or []
        if isinstance(keys, str):
            keys = [keys]
        values = [raw.get(key) for key in keys]
    else:
        view = _record_view(raw)
        values = [view.get(key) for key in _TITLE_KEYS]
    distinct: list[str] = []
    for value in values:
        for text in _text_values(value):
            if text not in distinct:
                distinct.append(text)
    if not distinct:
        return "", False
    return (distinct[0], True) if len(distinct) == 1 else (distinct[0], False)


def plan_row(stored_title: object, raw_json: object, source_format: object) -> tuple[str, str]:
    """判定一行：返回 (处置, 该行应有的题名)。只有 ``restored`` 的第二个值与当前值不同。"""
    stored = "" if stored_title is None else str(stored_title)
    try:
        raw = json.loads(raw_json) if isinstance(raw_json, (str, bytes)) else raw_json
    except ValueError:
        return KEPT_NO_SOURCE, stored
    title, unique = source_title(raw, source_format)
    if not title:
        return KEPT_NO_SOURCE, stored
    if not unique:
        return KEPT_SOURCE_CONFLICT, stored
    legacy = normalize_title(title)
    shown = display_title(title)
    if stored == shown:
        return ALREADY_RESTORED if shown != legacy else UNCHANGED, stored
    if stored != legacy:
        return KEPT_REVISED, stored
    return RESTORED, shown


def backfill(db_path, *, apply: bool = False, log_path=None) -> dict:
    """遍库回填题名标点，返回报告。

    ``apply=False``（默认）只预演、不写库。``apply=True`` 时在同一事务内写入
    全部 ``restored`` 行；给了 ``log_path`` 就先把变更清单写到该文件，写不出
    日志即回滚——有变更必有日志。报告里的 ``changes`` 只列 ``restored`` 行，
    ``kept`` 列出三种保留行的原因，供审阅。
    """
    report: dict = {
        "database": str(db_path), "mode": "apply" if apply else "dry-run",
        "rows": 0, "counts": {outcome: 0 for outcome in OUTCOMES},
        "changes": [], "kept": [],
    }
    conn = sqlite3.connect(str(db_path))
    try:
        if apply:
            conn.execute("BEGIN IMMEDIATE")
        writes: list[tuple[str, str]] = []
        for key, title, raw_json, source_format in conn.execute(_SELECT_ARTICLES):
            report["rows"] += 1
            outcome, target = plan_row(title, raw_json, source_format)
            report["counts"][outcome] += 1
            if outcome == RESTORED:
                report["changes"].append(
                    {"zotero_key": key, "before": title or "", "after": target})
                writes.append((target, key))
            elif outcome != UNCHANGED and outcome != ALREADY_RESTORED:
                report["kept"].append({"zotero_key": key, "title": title or "",
                                       "reason": outcome})
        if not writes:
            if apply:
                conn.rollback()
            return report
        if not apply:
            return report
        if log_path:
            with open(log_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(
                    {"event": "title_backfill", "database": str(db_path),
                     "restored": len(writes)}, ensure_ascii=False) + "\n")
                for change in report["changes"]:
                    handle.write(json.dumps(change, ensure_ascii=False) + "\n")
        # 改题名之前先把引用这一行的记录的两份副本按改之前的值存回空白列
        # （列里有内容的不重写）；写不回去就抛错回滚，不带空列提交。
        from coscreen import source_record_storeback
        source_record_storeback.store_back_article_copies(
            conn, [key for _target, key in writes])
        conn.executemany(_UPDATE_TITLE, writes)
        conn.commit()
    except BaseException:
        if apply:
            conn.rollback()
        raise
    finally:
        conn.close()
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m coscreen.title_backfill",
        description="把既有库题名首尾被剥掉的来源标点按 raw_json 补回（默认只预演）。")
    parser.add_argument("database", help="筛选器库文件（.db）；请在应用关闭时处理")
    parser.add_argument("--apply", action="store_true", help="写入；缺省只预演")
    parser.add_argument("--log", default=None, help="变更清单（JSON Lines）的输出路径")
    args = parser.parse_args(argv)
    if not Path(args.database).is_file():
        parser.error(f"库文件不存在: {args.database}")
    report = backfill(args.database, apply=args.apply, log_path=args.log)
    report["log"] = args.log
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
