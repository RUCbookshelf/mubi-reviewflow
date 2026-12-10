"""文献标签：标签组和标签的定义，以及每条文献本人的标签。

标签是给文献打的轻量记号，按「标签组」分类（「研究设计」组里放 RCT、队列、综述；
「用途」组里放 重点、背景）。一条文献可以带多个标签。

放在哪
--------

- 标签组和标签是任务级的（全体共用一份定义），放在任务属主的文献库
  ``{task_dir}/{slug}.db``；每个人给文献打的标签（下面叫「标记」）记在本人自己的
  文献库里，和决定一样每人一份。任务包把每间文献库整个带走，所以定义和标记都跟着走。
- 三张新表可加、幂等（:func:`prepare_article_tag_storage`）；旧版程序不查询即忽略。
- ``decisions`` 表里那列老的自由文本 ``tags`` 和这里无关：不读、不写。

规矩
----

- 停用代替删除：正在用的标签（或整个组）不真删，改成停用。停用的不能再新打，已有的
  标记全部保留，可以恢复。
- 一个任务最多 20 个组，每组最多 30 个标签。
- 单选的组里打上新标签，同一组里原来打的那个自动去掉。
- 只能打有效的标签：停用的、别的任务里的、不存在的标签一律拒绝，什么都不改。
- 打标签不影响决定：这里不碰任何决定表。
- 写入走和保存决定同一道门（``WorkflowRuntime.write_guard``）：只读、流程暂停、这条
  文献不属于这个任务、这个人现在能不能在这个任务里写；拒绝的形状和保存决定被拒时一样。
  建组、改组、停用走「存为常用理由」的那道门：只有任务属主本人。
- 任何读标记的接口都只回本人的；没有查看别人标记的入口。
- 开关 ``ARTICLE_TAGS`` 关掉：接口回「不可用」，不建表，已有数据不动。

接口（都挂在任务下）::

    GET   /api/tasks/{task_id}/article-tags/definitions
    POST  /api/tasks/{task_id}/article-tags/groups
    POST  /api/tasks/{task_id}/article-tags/groups/reorder
    PATCH /api/tasks/{task_id}/article-tags/groups/{group_id}
    POST  /api/tasks/{task_id}/article-tags/groups/{group_id}/tags
    POST  /api/tasks/{task_id}/article-tags/groups/{group_id}/tags/reorder
    PATCH /api/tasks/{task_id}/article-tags/tags/{tag_id}
    GET   /api/tasks/{task_id}/article-tags/marks/{zotero_key}
    POST  /api/tasks/{task_id}/article-tags/marks/keyed
    PUT   /api/tasks/{task_id}/article-tags/marks/{zotero_key}

SQL 全部是字面量加 ``?`` 绑定（一次读多条用 ``json_each`` 吃一个 JSON 参数）。
错误体只有 ``error_code`` / ``message_key`` / ``params``； ``message`` 是给直接调用
接口的人看的中文一句话，界面的十种语言词条以后统一补。
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from coscreen import runtime_switches

__all__ = ["prepare_article_tag_storage"]

#: 一个任务最多这么多标签组，每组最多这么多标签。
MAX_GROUPS = 20
MAX_TAGS_PER_GROUP = 30
#: 显示名、导出名、一次请求里文献键和改动条数的上限。
MAX_NAME_CHARS = 80
MAX_EXPORT_NAME_CHARS = 60
MAX_LOOKUP_KEYS = 200
MAX_CHANGES = 200
MAX_ID_CHARS = 300
#: 组的多选 / 单选。
SELECTIONS = ("multiple", "single")
#: 保存决定的门认这两个阶段；打标签时请求说明自己在哪一页。
STAGES = ("screen", "fulltext")

#: 三张表的建表语句：一个纯常量字符串（相邻的字面量自动拼成一条）。
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS article_tag_groups ("
    "group_id TEXT NOT NULL PRIMARY KEY,"
    "name TEXT NOT NULL,"
    "normalized_name TEXT NOT NULL,"
    "selection TEXT NOT NULL CHECK(selection IN ('single','multiple')),"
    "export_name TEXT NOT NULL,"
    "normalized_export_name TEXT NOT NULL,"
    "position INTEGER NOT NULL,"
    "active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),"
    "created_at TEXT NOT NULL,"
    "updated_at TEXT NOT NULL,"
    "UNIQUE(normalized_name),"
    "UNIQUE(normalized_export_name));"
    "CREATE TABLE IF NOT EXISTS article_tags ("
    "tag_id TEXT NOT NULL PRIMARY KEY,"
    "group_id TEXT NOT NULL,"
    "name TEXT NOT NULL,"
    "normalized_name TEXT NOT NULL,"
    "position INTEGER NOT NULL,"
    "active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),"
    "created_at TEXT NOT NULL,"
    "updated_at TEXT NOT NULL,"
    "UNIQUE(group_id, normalized_name));"
    "CREATE INDEX IF NOT EXISTS idx_article_tags_group ON article_tags(group_id, position);"
    "CREATE TABLE IF NOT EXISTS article_tag_marks ("
    "zotero_key TEXT NOT NULL,"
    "tag_id TEXT NOT NULL,"
    "created_at TEXT NOT NULL,"
    "updated_at TEXT NOT NULL,"
    "PRIMARY KEY(zotero_key, tag_id));"
    "CREATE INDEX IF NOT EXISTS idx_article_tag_marks_tag ON article_tag_marks(tag_id);"
)

_DEFINITION_TABLES = ("article_tag_groups", "article_tags")

_NAME_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
#: 导出名是一列的名字，也是合并写法（``组名:标签名；…``）里的一节：不留空白、引号和分隔符。
_EXPORT_NAME_BAD = re.compile(r"[\s\x00-\x1f\x7f-\x9f\"'`:：;；,，]")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prepare_article_tag_storage(path: str | Path) -> bool:
    """在一间已经存在的文献库里幂等建好三张标签表。

    库文件不存在时不建库，返回 False。开关关着时什么都不做（表不建、库不动）。
    读接口从不调用它：没有表就当作没有标签。
    """
    if not runtime_switches.ARTICLE_TAGS or not Path(path).is_file():
        return False
    from coscreen import review_workflow as store

    with closing(store.connect(path)) as conn, conn:
        conn.executescript(_SCHEMA)
    return True


def _clean_name(raw: Any) -> str | None:
    """显示名：合并空白。不是文字、为空、过长或含控制字符时返回 None。"""
    if not isinstance(raw, str) or _NAME_CONTROL.search(raw):
        return None
    name = " ".join(raw.split())
    return name if 0 < len(name) <= MAX_NAME_CHARS else None


def _clean_export_name(raw: Any, name: str) -> str | None:
    """导出名：没给就用显示名（空白换成下划线）。不合规时返回 None。"""
    if raw is None:
        raw = re.sub(r"\s+", "_", unicodedata.normalize("NFKC", name).strip())
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if (not value or len(value) > MAX_EXPORT_NAME_CHARS
            or _NAME_CONTROL.search(value) or _EXPORT_NAME_BAD.search(value)):
        return None
    return value


def _definitions_on(conn: sqlite3.Connection) -> list[dict]:
    """定义按组和组内顺序排好；没有表当作没有定义。"""
    from coscreen import review_workflow as store

    if not all(store.has_table(conn, table) for table in _DEFINITION_TABLES):
        return []
    tags: dict[str, list[dict]] = {}
    for row in conn.execute(
            "SELECT tag_id,group_id,name,position,active FROM article_tags "
            "ORDER BY position,rowid"):
        tags.setdefault(row[1], []).append(
            {"tag_id": row[0], "name": row[2], "position": int(row[3]),
             "active": bool(row[4])})
    return [{"group_id": row[0], "name": row[1], "selection": row[2],
             "export_name": row[3], "position": int(row[4]), "active": bool(row[5]),
             "tags": tags.get(row[0], [])}
            for row in conn.execute(
                "SELECT group_id,name,selection,export_name,position,active "
                "FROM article_tag_groups ORDER BY position,rowid")]
