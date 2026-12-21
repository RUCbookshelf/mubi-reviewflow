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

import hashlib
import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, Depends, HTTPException

from coscreen import runtime_switches

__all__ = ["article_tag_export_layout", "attach_article_tags_to_rows",
           "attach_tags_from_remembered", "definitions_snapshot", "keys_matching_tag_name",
           "marks_digest", "marks_snapshot", "parse_tag_conditions",
           "prepare_article_tag_storage", "read_mark_tag_ids", "read_marks_of_screener",
           "register_article_tag_routes", "tag_counts_block", "tag_filter_error",
           "tag_filter_matches", "validate_tag_conditions"]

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
#: 保存决定的门认前两个阶段；打标签时请求说明自己在哪一页：裁决页报
#: ``arbitration``（裁决员个人的一份标记，守卫按裁决资格走，见 put_marks）。
STAGES = ("screen", "fulltext", "arbitration")
#: 导出 0/1 列的列名前缀（后接组的导出名和标签的显示名），以及最后一列
#: （合并写法）的列名。
TAG_EXPORT_COLUMN_PREFIX = "标签_"
TAG_EXPORT_SUMMARY_COLUMN = "标签"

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


def _write_definition(conn: sqlite3.Connection, tag_id: str, value: str) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS article_tag_definitions "
                 "(tag_id TEXT PRIMARY KEY, definition TEXT NOT NULL)")
    if value:
        conn.execute("INSERT OR REPLACE INTO article_tag_definitions VALUES (?,?)",
                     (tag_id, value))
    else:
        conn.execute("DELETE FROM article_tag_definitions WHERE tag_id=?", (tag_id,))


def _definition(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 2000:
        raise _error("article_tags_body_invalid", "article_tags.body_invalid")
    return value.strip()


def _definitions_on(conn: sqlite3.Connection) -> list[dict]:
    """定义按组和组内顺序排好；没有表当作没有定义。"""
    from coscreen import review_workflow as store

    if not all(store.has_table(conn, table) for table in _DEFINITION_TABLES):
        return []
    definitions = (dict(conn.execute("SELECT tag_id,definition FROM article_tag_definitions"))
                   if store.has_table(conn, "article_tag_definitions") else {})
    tags: dict[str, list[dict]] = {}
    for row in conn.execute(
            "SELECT tag_id,group_id,name,position,active FROM article_tags "
            "ORDER BY position,rowid"):
        tag = {"tag_id": row[0], "name": row[2], "position": int(row[3]),
               "active": bool(row[4])}
        if row[0] in definitions:
            tag["definition"] = definitions[row[0]]
        tags.setdefault(row[1], []).append(tag)
    return [{"group_id": row[0], "name": row[1], "selection": row[2],
             "export_name": row[3], "position": int(row[4]), "active": bool(row[5]),
             "tags": tags.get(row[0], [])}
            for row in conn.execute(
                "SELECT group_id,name,selection,export_name,position,active "
                "FROM article_tag_groups ORDER BY position,rowid")]


def _fingerprint(value) -> str:
    """一段定义内容本身的指纹：规范化 JSON 再取散列，内容和谁写的无关。"""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def definitions_snapshot(owner_db: str | Path) -> tuple[str | None, list[dict], list[tuple]]:
    """任务此刻的标签定义，一次读出： ``(指纹, 全部定义, 在用组分面)``。

    - 全部定义按任务里的顺序（:func:`_definitions_on` 的形状），停用的组、停用的
      标签都在——列表行上的标签要用它们如实带停用状态；指纹取这份内容本身，
      改名、排序、停用、恢复都会让它变。
    - 在用组分面只留还在用的组（组自己没停用）和还在用的标签（标签自己没停用），
      形状是 ``(组编号, 显示名, 单选多选, ((标签编号, 显示名), …))``，分面计数
      和「未打标签」按它列。
    - 开关关着、库文件不在、定义表还没建、或一个组都没建过：指纹是 ``None``、
      两份都是空清单——调用方当这个任务没有标签这一段，不多读标记表。
    """
    if not runtime_switches.ARTICLE_TAGS:
        return None, [], []
    path = Path(owner_db)
    if not path.is_file():
        return None, [], []
    from coscreen import review_workflow as store

    with closing(store.connect(path, read_only=True)) as conn:
        built = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                             "AND name IN ('article_tag_groups','article_tags')").fetchone()[0]
        if built < 2:
            return None, [], []
        definitions = _definitions_on(conn)
    if not definitions:
        return None, [], []
    facet_groups = [(group["group_id"], group["name"], group["selection"],
                     tuple((tag["tag_id"], tag["name"])
                           for tag in group["tags"] if tag["active"]))
                    for group in definitions if group["active"]]
    return _fingerprint(definitions), definitions, facet_groups


def _marks_pairs(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """标记表的内容（文献键, 标签编号）清单；表还没建当作空表。"""
    from coscreen import review_workflow as store

    if not store.has_table(conn, "article_tag_marks"):
        return []
    return [(row[0], row[1]) for row in
            conn.execute("SELECT zotero_key,tag_id FROM article_tag_marks")]


def _marks_digest_of(pairs) -> str:
    """标记内容本身的指纹：文献键加标签编号排好序拼起来再取散列。清单的先后、
    谁改的库都不影响它；多一条、少一条、换一个标签它就变。"""
    lines = [key + "\x1f" + tag_id for key, tag_id in sorted(pairs)]
    return hashlib.sha256("\x1e".join(lines).encode("utf-8")).hexdigest()


def marks_snapshot(db_path: str | Path | None = None,
                   conn: sqlite3.Connection | None = None) -> tuple[str, dict[str, list[str]]]:
    """一个人的整张标记表读一次： ``(指纹, {文献键: [标签编号, …]})``。

    ``conn`` 给了就用调用方开好的只读连接，否则只读地开 ``db_path``（库文件
    不在也是空映射）。指纹和 :func:`marks_digest` 完全同一个算法，表里有没有
    标记、多了少了换了都如实跟着变。
    """
    if conn is None:
        path = Path(db_path) if db_path is not None else None
        if path is None or not path.is_file():
            return _marks_digest_of(()), {}
        from coscreen import review_workflow as store

        with closing(store.connect(path, read_only=True)) as owned:
            return _snapshot_on(owned)
    return _snapshot_on(conn)


def _snapshot_on(conn: sqlite3.Connection) -> tuple[str, dict[str, list[str]]]:
    pairs = _marks_pairs(conn)
    marks: dict[str, list[str]] = {}
    for key, tag_id in pairs:
        marks.setdefault(key, []).append(tag_id)
    return _marks_digest_of(pairs), marks


def marks_digest(db_path: str | Path) -> str:
    """标记内容此刻的指纹（只要指纹、不要内容时用，比如算本人的决定版本）。"""
    from coscreen import review_workflow as store

    path = Path(db_path)
    if not path.is_file():
        return _marks_digest_of(())
    with closing(store.connect(path, read_only=True)) as conn:
        return _marks_digest_of(_marks_pairs(conn))


def tag_counts_block(facet_groups, marks_by_key, keys) -> list[dict]:
    """分面那一块里的标签计数：按组，数的是 ``keys`` 这批行、这套标记。

    ``facet_groups`` 是 :func:`definitions_snapshot` 给的在用组分面，``marks_by_key``
    是一个人自己的标记，``keys`` 是当前范围里全部行的文献键（和别的分面同一个
    基数，跟筛选条件无关）。每组给出还在用的每个标签各有多少条（0 条也列），
    和这个组里没打在用标签的行数（「未打标签」）；只算这套标记，别人的一个都
    不进来。打在停用标签上的标记不进任何一栏（那一栏已经不列了）。

    两条列表的做法（按版本记住的和每次从头算的）都用这一个函数数，保证一样。
    """
    block = []
    for group_id, name, selection, tags in facet_groups:
        tag_ids = frozenset(tag_id for tag_id, _tag_name in tags)
        hits = dict.fromkeys((tag_id for tag_id, _tag_name in tags), 0)
        untagged = 0
        for key in keys:
            marked = marks_by_key.get(key)
            present = tag_ids.intersection(marked) if marked else ()
            if present:
                for tag_id in present:
                    hits[tag_id] += 1
            else:
                untagged += 1
        block.append({"group_id": group_id, "name": name, "selection": selection,
                      "tags": [{"tag_id": tag_id, "name": tag_name, "count": hits[tag_id]}
                               for tag_id, tag_name in tags],
                      "untagged": untagged})
    return block


# -- 列表按标签筛：条件的形状、核对和判行 -------------------------------------
#
# 请求里 ``tags`` 的形状（和 ``tag_facets`` 里的 group_id / tag_id 对得上）::
#
#     "tags": {"groups": [
#         {"group_id": "g0", "tag_ids": ["t0", "t1"]},
#         {"group_id": "g1", "untagged": true},
#     ]}
#
# 同一个组里点名的标签是「或」，组与组之间是「且」，和别的筛选条件并列再取「且」。
# ``untagged`` 是「这个组里一个（还在用的）标签都没打」的文献；和 ``tag_ids``
# 同给一个组时两者取或。


def tag_filter_error(kind: str, *, tag_ids: list[str] | None = None) -> HTTPException:
    """筛选请求里的标签条件不合法时的回答：结构化的 400，错误码和词典键都是
    标签接口已有的（``body_invalid`` / ``disabled`` / ``tag_unavailable``）。"""
    if kind == "disabled":
        detail: dict[str, Any] = {"error_code": "article_tags_disabled",
                                  "message_key": "article_tags.disabled", "params": {},
                                  "message": "文献标签这个功能现在没有开启。"}
    elif kind == "unavailable":
        detail = {"error_code": "article_tags_tag_unavailable",
                  "message_key": "article_tags.tag_unavailable",
                  "params": {"tag_ids": tag_ids or []},
                  "message": "有标签现在不能拿来筛：它可能已经停用，或者不属于这个任务。"}
    else:
        detail = {"error_code": "article_tags_body_invalid",
                  "message_key": "article_tags.body_invalid", "params": {"field": "tags"}}
    return HTTPException(400, detail)


def parse_tag_conditions(tags: Any) -> list[tuple[str, tuple[str, ...], bool]] | None:
    """形状检查（不读库）：把 ``tags`` 整成每组的 ``(组编号, 标签编号去重, 未打标签)``。

    不带 ``tags``、空对象、或 ``groups`` 是空清单：返回 ``None``（等于没提标签条件）。
    形状不对——``tags`` 不是对象、``groups`` 不是清单、每项不是对象、缺组编号、
    ``tag_ids`` 不是字符串清单、一个组既没点名标签也没点名「未打标签」——抛
    :func:`tag_filter_error` 的 400。组编号或标签编号是不是真的存在，这里不管。
    """
    if tags is None:
        return None
    if not isinstance(tags, dict):
        raise tag_filter_error("body")
    groups = tags.get("groups")
    if groups is None:
        return None
    if not isinstance(groups, list):
        raise tag_filter_error("body")
    if not groups:
        return None
    conditions: list[tuple[str, tuple[str, ...], bool]] = []
    for entry in groups:
        if not isinstance(entry, dict):
            raise tag_filter_error("body")
        group_id = entry.get("group_id")
        if not isinstance(group_id, str) or not group_id:
            raise tag_filter_error("body")
        raw_ids = entry.get("tag_ids")
        if raw_ids is not None and (not isinstance(raw_ids, list)
                                    or any(not isinstance(item, str) or not item
                                           for item in raw_ids)):
            raise tag_filter_error("body")
        untagged = entry.get("untagged")
        if untagged is not None and not isinstance(untagged, bool):
            raise tag_filter_error("body")
        ordered: list[str] = []
        for item in raw_ids or ():
            if item not in ordered:
                ordered.append(item)
        if not ordered and not untagged:
            raise tag_filter_error("body")
        conditions.append((group_id, tuple(ordered), bool(untagged)))
    return conditions


def validate_tag_conditions(conditions, definitions: list[dict]) -> list[list]:
    """对着定义核对编号：不认识的或停用的组、不认识的或停用的标签 → 结构化的 400。

    标签开关关着 → ``disabled``；一个组都没建过（或定义给不出来）→ ``body_invalid``。
    返回每组 ``[组编号, [标签编号…], 未打标签, [这个组还在用的全部标签编号…]]``，
    最后一项给「未打标签」判行用（打在停用标签上的行按这个组没打算，和分面计数的
    「未打标签」同一个口径）。已经排好序，能原样写进游标签的签名。
    """
    if not runtime_switches.ARTICLE_TAGS:
        raise tag_filter_error("disabled")
    if not definitions:
        raise tag_filter_error("body")
    by_group = {group["group_id"]: group for group in definitions}
    checked: list[list] = []
    for group_id, tag_ids, untagged in conditions:
        group = by_group.get(group_id)
        if group is None or not group["active"]:
            raise tag_filter_error("body")
        known = {tag["tag_id"]: tag for tag in group["tags"]}
        bad = [tag_id for tag_id in tag_ids
               if tag_id not in known or not known[tag_id]["active"]]
        if bad:
            raise tag_filter_error("unavailable", tag_ids=bad)
        active_ids = sorted(tag["tag_id"] for tag in group["tags"] if tag["active"])
        checked.append([group_id, sorted(tag_ids), untagged, active_ids])
    return checked


def keys_matching_tag_name(text: str, definitions: list[dict],
                           marks_by_key: dict | None) -> set:
    """名字里含这段文字的标签、打在哪些文献上：``{文献键, …}``。

    搜索框的「或」里靠标签名命中的一边用：一条文献只要打着某个名字含这段
    文字的标签就算搜得到。只比标签的显示名，不比组的名字；停用的标签只要
    还打着就搜得到（列表行上它们也还显示着，只是灰的）。文字和名字都按
    :func:`coscreen.review_workflow.normalized` 规范化——和建标签时写进
    ``normalized_name`` 的是同一款，也是搜索字段的那一款，不是第三种。

    ``definitions`` 和 ``marks_by_key`` 由调用方给（两条列表做法各自已经拿在
    手里：老路读好的那份、记住的那份里存着的那份），这里不再读库。定义或
    标记是空（没建过组、开关关着）时返回空集合，调用方当没有这一边。
    """
    from coscreen.review_workflow import normalized

    term = normalized(text or "")
    if not term or not definitions or not marks_by_key:
        return set()
    wanted = {tag["tag_id"] for group in definitions for tag in group["tags"]
              if term in normalized(tag["name"])}
    if not wanted:
        return set()
    return {key for key, tag_ids in marks_by_key.items()
            if wanted.intersection(tag_ids)}


def tag_filter_matches(conditions, marks_by_key: dict | None):
    """给「这一行要不要」的判定：每组的条件取或、组与组取且（``key -> 是否留下``）。

    ``conditions`` 是 :func:`validate_tag_conditions` 的返回；``marks_by_key`` 是
    请求者本人的标记。判法和分面计数的口径一致：点名的标签打上了就算命中；
    「未打标签」按这个组还在用的标签算，打在停用标签上的不算打。
    """
    parsed = [(group_id, frozenset(tag_ids), bool(untagged), frozenset(active_ids))
              for group_id, tag_ids, untagged, active_ids in conditions]

    def keep(key: str) -> bool:
        marked = marks_by_key.get(key) if marks_by_key else None
        present = frozenset(marked) if marked else frozenset()
        for _group_id, tag_ids, untagged, active_ids in parsed:
            if present & tag_ids:
                continue
            if untagged and not (present & active_ids):
                continue
            return False
        return True

    return keep


def register_article_tag_routes(
    app: Any,
    require_user: Callable[..., dict],
    task_or_404: Callable[[str], Any],
    workflow_runtime: Any = None,
    trace_context: Callable[..., Any] | None = None,
    arbitration_store: Callable[..., Any] | None = None,
) -> None:
    """在 ``app`` 上注册文献标签的接口（``main.py`` 注册区一行调用）。

    ``workflow_runtime`` 不传时从 ``app.state.review_workflow`` 取（和评价接口一样）。
    ``trace_context`` 是宿主的轨迹上下文构造器（``(info, user) -> TraceContext | None``）；
    不传时在这里就地构造。
    ``arbitration_store`` 是裁决业务写的协作库授权（宿主的裁决会话打开/保存裁决前
    走的那一道：团队按单一有效业务角色 ``consensus:write`` 收口，拒绝话术同一句）；
    裁决页保存标签用它认资格，不传时该阶段回「不可用」。
    """
    from coscreen import review_workflow as store

    #: 错误码 → 状态码（没列的一律 400）。重名是 409，和来源名、常用理由重名时一样。
    status_of = {"article_tags_disabled": 404, "article_tags_not_found": 404,
                 "article_tags_group_name_taken": 409, "article_tags_tag_name_taken": 409,
                 "article_tags_export_name_taken": 409, "article_tags_unavailable": 503}

    def _error(code: str, message_key: str, *, params: dict | None = None,
               status: int | None = None, message: str | None = None) -> HTTPException:
        detail: dict[str, Any] = {"error_code": code, "message_key": message_key,
                                  "params": params or {}}
        if message is not None:
            detail["message"] = message
        return HTTPException(status or status_of.get(code, 400), detail)

    def _require_on() -> None:
        if not runtime_switches.ARTICLE_TAGS:
            raise _error("article_tags_disabled", "article_tags.disabled",
                         message="文献标签这个功能现在没有开启。")

    def _runtime():
        runtime = workflow_runtime if workflow_runtime is not None else getattr(
            app.state, "review_workflow", None)
        if runtime is None:
            raise _error("article_tags_unavailable", "article_tags.unavailable",
                         status=503, message="文献标签暂时不可用，请稍后重试。")
        return runtime

    def _read_context(task_id: str, user: dict):
        """只读上下文：核对了这个人能不能打开这个任务，不建库、不迁移。"""
        info = task_or_404(task_id)
        return _runtime().readonly_context(info.task_id, user)

    def _storage_error(exc: Exception) -> HTTPException:
        error = _error("article_tags_unavailable", "article_tags.unavailable", status=503,
                       message="文献标签暂时不可用，请稍后重试。")
        return _chained(error, exc)

    def _conflict(exc: Exception) -> HTTPException:
        error = _error("article_tags_conflict", "article_tags.conflict", status=409,
                       message="已经有一个同名的标签组或标签，请换一个名字。")
        return _chained(error, exc)

    def _chained(error: HTTPException, exc: Exception) -> HTTPException:
        """保留原因链：日志里看得到是哪条数据库错误。"""
        error.__cause__ = exc
        return error

    def _read_definitions(path: Path) -> list[dict]:
        if not Path(path).is_file():
            return []
        with closing(store.connect(path, read_only=True)) as conn:
            return _definitions_on(conn)

    def _trace(info, user: dict):
        if trace_context is not None:
            return trace_context(info, user)
        from coscreen.research_trace import TraceContext

        return TraceContext(task_id=info.task_id, actor_id=user["user_id"], source="manual",
                            request_id=str(uuid.uuid4()))

    @contextmanager
    def _manage(task_id: str, user: dict):
        """建组、改组、停用的门：和「存为常用理由」同一道（任务属主本人）。"""
        runtime = _runtime()
        with runtime.write_guard(task_id, user, "screen") as ctx:
            if ctx.info.degraded:
                raise HTTPException(409, {"code": "task_read_only",
                                          "workflow_settings": runtime.settings(ctx)})
            prepare_article_tag_storage(ctx.owner_db)
            yield ctx

    def _require_in_team_domain(runtime, task_id: str, user: dict, key: str) -> None:
        """团队任务：这条文献不在任务的可写范围（未知、重复、待题录）时，保存决定回的是
        400 ``team_flow_invalid_item_keys``。这里用同一个检查、照同一个回法。"""
        if not runtime.is_team(task_id):
            return
        ctx = runtime.readonly_context(task_id, user)
        from custom_backend.team_keyed_domain import (
            OwnerKeyedDomainUnavailableError,
            canonical_item_rows_on,
        )

        try:
            with closing(store.connect(ctx.owner_db, read_only=True)) as conn:
                conn.execute("BEGIN")
                in_domain = key in canonical_item_rows_on(conn, item_keys=(key,))
        except (OwnerKeyedDomainUnavailableError, sqlite3.Error, OSError) as exc:
            raise _storage_error(exc)
        if not in_domain:
            raise HTTPException(400, {
                "code": "team_flow_invalid_item_keys",
                "message_key": "team.flow.invalid_item_keys",
                "params": {"task_id": ctx.info.task_id},
                "details": "item keys outside the owner canonical writable domain",
                "message": "请求键域不在本任务的可写域内（未知/重复/待题录键）。"})

    # -- 标识、名字的检查 -------------------------------------------------------
    def _id_list(raw: Any, field: str) -> list[str]:
        if raw is None:
            return []
        if (not isinstance(raw, list) or len(raw) > MAX_CHANGES
                or any(not isinstance(item, str) or not item or len(item) > MAX_ID_CHARS
                       for item in raw)):
            raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                         params={"field": field})
        ordered: list[str] = []
        for item in raw:
            if item not in ordered:
                ordered.append(item)
        return ordered

    def _article_key(raw: Any) -> str:
        if not isinstance(raw, str) or not raw or len(raw) > MAX_ID_CHARS:
            raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                         params={"field": "zotero_key"})
        return raw

    def _body_dict(body: Any) -> dict:
        if not isinstance(body, dict):
            raise _error("article_tags_body_invalid", "article_tags.body_invalid")
        return body

    def _only(body: dict, allowed: tuple[str, ...]) -> None:
        if set(body) - set(allowed):
            raise _error("article_tags_body_invalid", "article_tags.body_invalid")

    def _selection(raw: Any, current: str | None) -> str:
        value = current if raw is None else raw
        if value not in SELECTIONS:
            raise _error("article_tags_selection_invalid", "article_tags.selection_invalid",
                         message="建组时请选择多选或单选。")
        return value

    def _flag(raw: Any) -> bool | None:
        if raw is None:
            return None
        if not isinstance(raw, bool):
            raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                         params={"field": "active"})
        return raw

    def _group_name_invalid() -> HTTPException:
        return _error("article_tags_group_name_invalid", "article_tags.group_name_invalid",
                      params={"max_chars": MAX_NAME_CHARS},
                      message=f"标签组的名字不能为空，也不能超过 {MAX_NAME_CHARS} 个字符。")

    def _tag_name_invalid() -> HTTPException:
        return _error("article_tags_tag_name_invalid", "article_tags.tag_name_invalid",
                      params={"max_chars": MAX_NAME_CHARS},
                      message=f"标签的名字不能为空，也不能超过 {MAX_NAME_CHARS} 个字符。")

    def _tag_limit() -> HTTPException:
        return _error("article_tags_tag_limit", "article_tags.tag_limit",
                      params={"max_tags": MAX_TAGS_PER_GROUP},
                      message=f"一个标签组最多放 {MAX_TAGS_PER_GROUP} 个标签。")

    def _export_name_invalid() -> HTTPException:
        return _error("article_tags_export_name_invalid", "article_tags.export_name_invalid",
                      params={"max_chars": MAX_EXPORT_NAME_CHARS},
                      message="导出名不能为空，不能带空白、引号和分隔符，"
                              f"也不能超过 {MAX_EXPORT_NAME_CHARS} 个字符。")

    # -- 定义表上的读写 ---------------------------------------------------------
    def _group(conn: sqlite3.Connection, group_id: str) -> dict:
        found = next((group for group in _definitions_on(conn)
                      if group["group_id"] == group_id), None)
        if found is None:
            raise _error("article_tags_not_found", "article_tags.not_found", status=404,
                         message="没有找到这个标签组。")
        return found

    def _tag(conn: sqlite3.Connection, tag_id: str) -> dict:
        for group in _definitions_on(conn):
            for tag in group["tags"]:
                if tag["tag_id"] == tag_id:
                    return {"group_id": group["group_id"], "group_name": group["name"],
                            "selection": group["selection"], "group_active": group["active"],
                            **tag}
        raise _error("article_tags_not_found", "article_tags.not_found", status=404,
                     message="没有找到这个标签。")

    def _group_name_taken(conn: sqlite3.Connection, normalized: str, exclude: str) -> bool:
        row = conn.execute(
            "SELECT group_id FROM article_tag_groups WHERE normalized_name=?",
            (normalized,)).fetchone()
        return row is not None and row[0] != exclude

    def _export_name_taken(conn: sqlite3.Connection, normalized: str, exclude: str) -> bool:
        row = conn.execute(
            "SELECT group_id FROM article_tag_groups WHERE normalized_export_name=?",
            (normalized,)).fetchone()
        return row is not None and row[0] != exclude

    def _tag_name_taken(conn: sqlite3.Connection, group_id: str, normalized: str,
                        exclude: str) -> bool:
        row = conn.execute(
            "SELECT tag_id FROM article_tags WHERE group_id=? AND normalized_name=?",
            (group_id, normalized)).fetchone()
        return row is not None and row[0] != exclude

    def _reorder(ids: list[str], existing: list[str]) -> None:
        """排序请求必须是现有条目的一个排列（每个正好一次）。"""
        if sorted(ids) != sorted(existing):
            raise _error("article_tags_reorder_invalid", "article_tags.reorder_invalid",
                         message="排序要包含全部条目，每个正好一次。")

    def _new_tag_names(raw: Any) -> list[tuple[str, str]]:
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                         params={"field": "tags"})
        if len(raw) > MAX_TAGS_PER_GROUP:
            raise _tag_limit()
        names: list[tuple[str, str]] = []
        for item in raw:
            name = _clean_name(item)
            if name is None:
                raise _tag_name_invalid()
            normalized = store.normalized(name)
            if any(seen == normalized for _, seen in names):
                raise _error("article_tags_tag_name_taken", "article_tags.tag_name_taken",
                             message="这个组里已经有一个同名的标签。",
                             params={"name": name})
            names.append((name, normalized))
        return names

    # -- 标记的读取（只读本人的库） ----------------------------------------------
    def _mark_rows(ctx, keys: list[str]) -> dict[str, list[str]]:
        """本人库里的标记：{文献键: [标签编号, …]}（按打上的先后）。不建库、不建表。"""
        return read_mark_tag_ids(ctx.actor_db, keys)

    def _marks_payload(ctx, keys: list[str], definitions: list[dict]) -> dict:
        """本人库里的标记：{文献键: [标签, …]}，每个标签带它当时的名字。
        只含本人打过的标签；整份定义另走 ``definitions`` 接口。"""
        known = {tag["tag_id"]: {"tag_id": tag["tag_id"], "group_id": group["group_id"],
                                 "group_name": group["name"], "name": tag["name"],
                                 "active": tag["active"], "group_active": group["active"]}
                 for group in definitions for tag in group["tags"]}
        marks = _mark_rows(ctx, keys)
        return {key: [known.get(tag_id, {"tag_id": tag_id}) for tag_id in tag_ids]
                for key, tag_ids in marks.items()}

    # =========================================================================
    # 定义：读
    # =========================================================================
    @app.get("/api/tasks/{task_id}/article-tags/definitions")
    def article_tag_definitions(task_id: str, include_inactive: bool = True,
                                user: dict = Depends(require_user)) -> dict:
        _require_on()
        ctx = _read_context(task_id, user)
        try:
            groups = _read_definitions(ctx.owner_db)
        except (sqlite3.Error, OSError) as exc:
            raise _storage_error(exc)
        if not include_inactive:
            groups = [dict(group, tags=[tag for tag in group["tags"] if tag["active"]])
                      for group in groups if group["active"]]
        return {"available": True, "task_id": ctx.info.task_id,
                "can_manage": ctx.can_manage, "groups": groups}

    # =========================================================================
    # 定义：标签组的增、改、排序、停用
    # =========================================================================
    @app.post("/api/tasks/{task_id}/article-tags/groups", status_code=201)
    def article_tag_create_group(task_id: str, body: Any = Body(...),
                                 user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("name", "selection", "export_name", "tags", "definitions"))
        name = _clean_name(body.get("name"))
        if name is None:
            raise _group_name_invalid()
        selection = _selection(body.get("selection"), "multiple")
        export_name = _clean_export_name(body.get("export_name"), name)
        if export_name is None:
            raise _export_name_invalid()
        tag_names = _new_tag_names(body.get("tags"))
        definitions = body.get("definitions", [""] * len(tag_names))
        if not isinstance(definitions, list) or len(definitions) != len(tag_names):
            raise _error("article_tags_body_invalid", "article_tags.body_invalid")
        definitions = [_definition(value) for value in definitions]
        with _manage(task_id, user) as ctx:
            try:
                with closing(store.connect(ctx.owner_db)) as conn, conn:
                    # 名额只算没停用的：停用的组和标签仍占着名字，不占名额。
                    count = int(conn.execute(
                        "SELECT COUNT(*) FROM article_tag_groups WHERE active=1").fetchone()[0])
                    if count >= MAX_GROUPS:
                        raise _error("article_tags_group_limit", "article_tags.group_limit",
                                     params={"max_groups": MAX_GROUPS},
                                     message=f"一个任务最多建 {MAX_GROUPS} 个标签组。")
                    normalized, normalized_export = (store.normalized(name),
                                                     store.normalized(export_name))
                    if _group_name_taken(conn, normalized, ""):
                        raise _error("article_tags_group_name_taken",
                                     "article_tags.group_name_taken",
                                     message="已经有一个同名的标签组。", params={"name": name})
                    if _export_name_taken(conn, normalized_export, ""):
                        raise _error("article_tags_export_name_taken",
                                     "article_tags.export_name_taken", params={"name": export_name},
                                     message="已经有一个标签组用了这个导出名。")
                    now, group_id = _now(), uuid.uuid4().hex
                    conn.execute(
                        "INSERT INTO article_tag_groups VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (group_id, name, normalized, selection, export_name,
                         normalized_export, count, 1, now, now))
                    rows = [(uuid.uuid4().hex, group_id, text, norm, pos, 1, now, now)
                            for pos, (text, norm) in enumerate(tag_names)]
                    conn.executemany("INSERT INTO article_tags VALUES(?,?,?,?,?,?,?,?)", rows)
                    for row, definition in zip(rows, definitions):
                        if definition:
                            _write_definition(conn, row[0], definition)
                    return {"group": _group(conn, group_id)}
            except sqlite3.IntegrityError as exc:
                raise _conflict(exc)
            except (sqlite3.Error, OSError) as exc:
                raise _storage_error(exc)

    @app.post("/api/tasks/{task_id}/article-tags/groups/reorder")
    def article_tag_reorder_groups(task_id: str, body: Any = Body(...),
                                   user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("group_ids",))
        group_ids = _id_list(body.get("group_ids"), "group_ids")
        with _manage(task_id, user) as ctx:
            try:
                with closing(store.connect(ctx.owner_db)) as conn, conn:
                    existing = [row[0] for row in conn.execute(
                        "SELECT group_id FROM article_tag_groups ORDER BY position,rowid")]
                    _reorder(group_ids, existing)
                    now = _now()
                    conn.executemany(
                        "UPDATE article_tag_groups SET position=?,updated_at=? WHERE group_id=?",
                        [(position, now, group_id) for position, group_id in enumerate(group_ids)])
                    return {"groups": [_group(conn, group_id) for group_id in group_ids]}
            except (sqlite3.Error, OSError) as exc:
                raise _storage_error(exc)

    @app.patch("/api/tasks/{task_id}/article-tags/groups/{group_id}")
    def article_tag_update_group(task_id: str, group_id: str, body: Any = Body(...),
                                 user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("name", "selection", "export_name", "active"))
        if not body:
            raise _error("article_tags_body_invalid", "article_tags.body_invalid")
        name = None if body.get("name") is None else _clean_name(body["name"])
        if "name" in body and name is None:
            raise _group_name_invalid()
        selection = None if body.get("selection") is None else _selection(body["selection"], None)
        export_name = (None if body.get("export_name") is None
                       else _clean_export_name(body["export_name"], ""))
        if "export_name" in body and export_name is None:
            raise _export_name_invalid()
        active = _flag(body.get("active"))
        with _manage(task_id, user) as ctx:
            try:
                with closing(store.connect(ctx.owner_db)) as conn, conn:
                    current = _group(conn, group_id)
                    new_name = current["name"] if name is None else name
                    new_export = current["export_name"] if export_name is None else export_name
                    normalized, normalized_export = (store.normalized(new_name),
                                                     store.normalized(new_export))
                    if _group_name_taken(conn, normalized, group_id):
                        raise _error("article_tags_group_name_taken",
                                     "article_tags.group_name_taken",
                                     message="已经有一个同名的标签组。", params={"name": new_name})
                    if _export_name_taken(conn, normalized_export, group_id):
                        raise _error("article_tags_export_name_taken",
                                     "article_tags.export_name_taken",
                                     params={"name": new_export},
                                     message="已经有一个标签组用了这个导出名。")
                    # 把停用的组重新启用，也受「没停用的组最多多少个」管。
                    if active and not current["active"]:
                        count = int(conn.execute(
                            "SELECT COUNT(*) FROM article_tag_groups WHERE active=1").fetchone()[0])
                        if count >= MAX_GROUPS:
                            raise _error("article_tags_group_limit", "article_tags.group_limit",
                                         params={"max_groups": MAX_GROUPS},
                                         message=f"一个任务最多建 {MAX_GROUPS} 个标签组。")
                    conn.execute(
                        "UPDATE article_tag_groups SET name=?,normalized_name=?,selection=?,"
                        "export_name=?,normalized_export_name=?,active=?,updated_at=? "
                        "WHERE group_id=?",
                        (new_name, normalized,
                         current["selection"] if selection is None else selection,
                         new_export, normalized_export,
                         current["active"] if active is None else int(active), _now(), group_id))
                    return {"group": _group(conn, group_id)}
            except sqlite3.IntegrityError as exc:
                raise _conflict(exc)
            except (sqlite3.Error, OSError) as exc:
                raise _storage_error(exc)

    # =========================================================================
    # 定义：组里的标签增、改、排序、停用
    # =========================================================================
    @app.post("/api/tasks/{task_id}/article-tags/groups/{group_id}/tags/reorder")
    def article_tag_reorder_tags(task_id: str, group_id: str, body: Any = Body(...),
                                 user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("tag_ids",))
        tag_ids = _id_list(body.get("tag_ids"), "tag_ids")
        with _manage(task_id, user) as ctx:
            try:
                with closing(store.connect(ctx.owner_db)) as conn, conn:
                    _group(conn, group_id)
                    existing = [row[0] for row in conn.execute(
                        "SELECT tag_id FROM article_tags WHERE group_id=? ORDER BY position,rowid",
                        (group_id,))]
                    _reorder(tag_ids, existing)
                    now = _now()
                    conn.executemany(
                        "UPDATE article_tags SET position=?,updated_at=? WHERE tag_id=?",
                        [(position, now, tag_id) for position, tag_id in enumerate(tag_ids)])
                    return {"group": _group(conn, group_id)}
            except (sqlite3.Error, OSError) as exc:
                raise _storage_error(exc)

    @app.post("/api/tasks/{task_id}/article-tags/groups/{group_id}/tags", status_code=201)
    def article_tag_create_tag(task_id: str, group_id: str, body: Any = Body(...),
                               user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("name", "definition"))
        name = _clean_name(body.get("name"))
        if name is None:
            raise _tag_name_invalid()
        with _manage(task_id, user) as ctx:
            try:
                with closing(store.connect(ctx.owner_db)) as conn, conn:
                    group = _group(conn, group_id)
                    if sum(1 for tag in group["tags"] if tag["active"]) >= MAX_TAGS_PER_GROUP:
                        raise _tag_limit()
                    normalized = store.normalized(name)
                    if _tag_name_taken(conn, group_id, normalized, ""):
                        raise _error("article_tags_tag_name_taken", "article_tags.tag_name_taken",
                                     params={"name": name},
                                     message="这个组里已经有一个同名的标签。")
                    tag_id, now = uuid.uuid4().hex, _now()
                    conn.execute(
                        "INSERT INTO article_tags VALUES(?,?,?,?,?,?,?,?)",
                        (tag_id, group_id, name, normalized, len(group["tags"]), 1, now, now))
                    if "definition" in body:
                        _write_definition(conn, tag_id, _definition(body["definition"]))
                    return {"group_id": group_id, "tag": _tag(conn, tag_id)}
            except sqlite3.IntegrityError as exc:
                raise _conflict(exc)
            except (sqlite3.Error, OSError) as exc:
                raise _storage_error(exc)

    @app.patch("/api/tasks/{task_id}/article-tags/tags/{tag_id}")
    def article_tag_update_tag(task_id: str, tag_id: str, body: Any = Body(...),
                               user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("name", "active", "definition"))
        if not body:
            raise _error("article_tags_body_invalid", "article_tags.body_invalid")
        name = None if body.get("name") is None else _clean_name(body["name"])
        if "name" in body and name is None:
            raise _tag_name_invalid()
        active = _flag(body.get("active"))
        with _manage(task_id, user) as ctx:
            try:
                with closing(store.connect(ctx.owner_db)) as conn, conn:
                    current = _tag(conn, tag_id)
                    new_name = current["name"] if name is None else name
                    normalized = store.normalized(new_name)
                    if _tag_name_taken(conn, current["group_id"], normalized, tag_id):
                        raise _error("article_tags_tag_name_taken", "article_tags.tag_name_taken",
                             params={"name": new_name},
                             message="这个组里已经有一个同名的标签。")
                    # 把停用的标签重新启用，也受「没停用的标签最多多少个」管。
                    if active and not current["active"]:
                        group = _group(conn, current["group_id"])
                        if sum(1 for tag in group["tags"] if tag["active"]) >= MAX_TAGS_PER_GROUP:
                            raise _tag_limit()
                    conn.execute(
                        "UPDATE article_tags SET name=?,normalized_name=?,active=?,updated_at=? "
                        "WHERE tag_id=?",
                        (new_name, normalized,
                         int(current["active"]) if active is None else int(active),
                         _now(), tag_id))
                    if "definition" in body:
                        _write_definition(conn, tag_id, _definition(body["definition"]))
                    return {"tag": _tag(conn, tag_id)}
            except sqlite3.IntegrityError as exc:
                raise _conflict(exc)
            except (sqlite3.Error, OSError) as exc:
                raise _storage_error(exc)

    # =========================================================================
    # 标记：读（只回本人的）
    # =========================================================================
    @app.get("/api/tasks/{task_id}/article-tags/marks/{zotero_key}")
    def article_tag_get_marks(task_id: str, zotero_key: str,
                              user: dict = Depends(require_user)) -> dict:
        _require_on()
        key = _article_key(zotero_key)
        ctx = _read_context(task_id, user)
        try:
            payload = _marks_payload(ctx, [key], _read_definitions(ctx.owner_db))
        except (sqlite3.Error, OSError) as exc:
            raise _storage_error(exc)
        return {"available": True, "article_key": key,
                "tags": payload.get(key, [])}

    @app.post("/api/tasks/{task_id}/article-tags/marks/keyed")
    def article_tag_get_marks_keyed(task_id: str, body: Any = Body(...),
                                    user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("zotero_keys",))
        keys = _id_list(body.get("zotero_keys"), "zotero_keys")
        if not keys:
            raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                         params={"field": "zotero_keys"})
        ctx = _read_context(task_id, user)
        try:
            payload = _marks_payload(ctx, keys, _read_definitions(ctx.owner_db))
        except (sqlite3.Error, OSError) as exc:
            raise _storage_error(exc)
        return {"available": True, "marks": payload}

    # =========================================================================
    # 标记：写（走和保存决定同一道门）
    # =========================================================================
    def _save_marks(runtime, ctx, user, stage, key, add_ids, remove_ids):
        """写进这个人自己的库。初筛页、复筛页的研究轨迹照常记 article_tag_added /
        article_tag_removed；裁决页（``arbitration``）打的标签不进研究轨迹——轨迹只记
        初筛、复筛、编码三个阶段，裁决决定本来也不记。
        """
        try:
            definitions = _read_definitions(ctx.owner_db)
            by_id = {tag["tag_id"]: (group, tag) for group in definitions
                     for tag in group["tags"]}
            # 只能打有效的标签：不存在的、停用的、所在的组停用的一律拒绝，什么都不改。
            unavailable = [tag_id for tag_id in add_ids
                           if tag_id not in by_id or not by_id[tag_id][1]["active"]
                           or not by_id[tag_id][0]["active"]]
            if unavailable:
                raise _error("article_tags_tag_unavailable", "article_tags.tag_unavailable",
                             params={"tag_ids": unavailable},
                             message="有标签现在不能新打：它可能已经停用，或者不属于这个任务。")
            single: dict[str, list[str]] = {}
            for tag_id in add_ids:
                group = by_id[tag_id][0]
                if group["selection"] == "single":
                    single.setdefault(group["group_id"], []).append(tag_id)
            if any(len(members) > 1 for members in single.values()):
                raise _error("article_tags_single_conflict", "article_tags.single_conflict",
                             params={"tag_ids": sorted(tag_id for members in single.values()
                                                       for tag_id in members[:2])},
                             message="单选的标签组一次只能打一个标签。")
            prepare_article_tag_storage(ctx.actor_db)
            trace = None if stage == "arbitration" else _trace(ctx.info, user)
            with closing(store.connect(ctx.actor_db)) as conn, conn:
                if trace is not None:
                    from coscreen.research_trace import begin_capture_transaction

                    begin_capture_transaction(conn, trace, stage)
                current = [row[0] for row in conn.execute(
                    "SELECT tag_id FROM article_tag_marks WHERE zotero_key=? ORDER BY rowid",
                    (key,))]
                current_set, remove_set = set(current), set(remove_ids)
                added = [tag_id for tag_id in add_ids if tag_id not in current_set]
                # 单选的组：打上新标签，同一组里原来打的自动去掉。
                automatic = {other for tag_id in added
                             if by_id[tag_id][0]["selection"] == "single"
                             for other in current
                             if other != tag_id and other in by_id
                             and by_id[other][0]["group_id"] == by_id[tag_id][0]["group_id"]}
                removed = [tag_id for tag_id in current
                           if tag_id in automatic or tag_id in remove_set]
                changes: list[dict] = []
                now = _now()

                def describe(tag_id: str) -> dict:
                    group, tag = by_id.get(tag_id, ({"group_id": None, "name": None,
                                                      "active": False}, {"name": None}))
                    return {"tag_id": tag_id, "group_id": group["group_id"],
                            "group_name": group["name"], "name": tag["name"],
                            "active": tag["active"]}

                for tag_id in removed:
                    described = describe(tag_id)
                    conn.execute(
                        "DELETE FROM article_tag_marks WHERE zotero_key=? AND tag_id=?",
                        (key, tag_id))
                    if trace is not None:
                        from coscreen.research_trace import capture_event

                        capture_event(conn, trace, stage=stage, action="article_tag_removed",
                                      subject_id=key, before=described, after=None)
                    changes.append({**described, "action": "removed",
                                    "automatic": tag_id not in remove_set})
                for tag_id in added:
                    described = describe(tag_id)
                    conn.execute("INSERT INTO article_tag_marks VALUES(?,?,?,?)",
                                 (key, tag_id, now, now))
                    if trace is not None:
                        from coscreen.research_trace import capture_event

                        capture_event(conn, trace, stage=stage, action="article_tag_added",
                                      subject_id=key, before=None, after=described)
                    changes.append({**described, "action": "added", "automatic": False})
        except (sqlite3.Error, OSError) as exc:
            raise _storage_error(exc)
        after = [tag_id for tag_id in current if tag_id not in automatic and tag_id not in remove_set] + added
        known = {tag_id: {k: v for k, v in describe(tag_id).items() if k != "tag_id"}
                 for tag_id in current + added}
        return {"available": True, "article_key": key, "stage": stage, "saved": True,
                "before": {"tag_ids": current}, "after": {"tag_ids": after},
                "changes": changes,
                # 撤销刚才的修改：把这一段原样放进下一次请求的 add / remove。
                "undo": {"stage": stage, "add": removed, "remove": added},
                "tags": known}



    @app.put("/api/tasks/{task_id}/article-tags/marks/{zotero_key}")
    def article_tag_put_marks(task_id: str, zotero_key: str, body: Any = Body(...),
                              user: dict = Depends(require_user)) -> dict:
        _require_on()
        body = _body_dict(body)
        _only(body, ("stage", "add", "remove"))
        key = _article_key(zotero_key)
        stage = body.get("stage", "screen")
        if stage not in STAGES:
            raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                         params={"field": "stage"})
        add_ids = _id_list(body.get("add"), "add")
        remove_ids = _id_list(body.get("remove"), "remove")
        if set(add_ids) & set(remove_ids):
            raise _error("article_tags_body_invalid", "article_tags.mark_conflict")
        runtime = _runtime()
        _require_in_team_domain(runtime, task_id, user, key)
        if stage == "arbitration":
            # 裁决页标签：裁决员个人的一份标记，和筛选决定无关。资格走裁决会话
            # 同一道门（团队按单一有效业务角色 consensus:write 收口；拒绝话术
            # 同一句），不看「允许参与筛选」、不看筛选阶段是不是暂停；个人任务
            # 里这个阶段值还是按不认识处理（400）。文献的可写范围在外层那条
            # ``_require_in_team_domain``（和现在一样）。
            if not runtime.is_team(task_id):
                raise _error("article_tags_body_invalid", "article_tags.body_invalid",
                             params={"field": "stage"})
            if arbitration_store is None:
                raise _error("article_tags_unavailable", "article_tags.unavailable",
                             status=503, message="文献标签暂时不可用，请稍后重试。")
            arbitration_store(task_id, user)
            with runtime.write_guard(task_id, user, "arbitration", key) as ctx:
                return _save_marks(runtime, ctx, user, stage, key, add_ids, remove_ids)
        with runtime.write_guard(task_id, user, stage, key) as ctx:
            return _save_marks(runtime, ctx, user, stage, key, add_ids, remove_ids)


def read_mark_tag_ids(db_path: str | Path, keys: list[str]) -> dict[str, list[str]]:
    """本人库里的标记编号：``{文献键: [标签编号, …]}``（按打上的先后）。

    只读：不建库、不建表；库文件不在或没有标记表时全部按空处理。一次读多条
    是一条 SQL 吃一个 JSON 参数（``json_each``），不给每条文献一个查询。
    """
    from coscreen import review_workflow as store

    marks: dict[str, list[str]] = {key: [] for key in keys}
    path = Path(db_path)
    if not path.is_file():
        return marks
    with closing(store.connect(path, read_only=True)) as conn:
        if not store.has_table(conn, "article_tag_marks"):
            return marks
        rows = conn.execute(
            "SELECT zotero_key,tag_id FROM article_tag_marks "
            "WHERE zotero_key IN (SELECT value FROM json_each(?)) ORDER BY rowid",
            (json.dumps(keys),))
        for row in rows:
            if row[0] in marks:
                marks[row[0]].append(row[1])
    return marks


def read_marked_tag_ids(db_path: str | Path) -> set[str]:
    """本人库里现在至少还有一篇文献带着的标签编号集合。

    停用的标签只要这里还有它，导出列就保留（已有的标记和导出列保留，规格
    规则 4）。只读；库文件不在或没有标记表时是空集。
    """
    from coscreen import review_workflow as store

    path = Path(db_path)
    if not path.is_file():
        return set()
    with closing(store.connect(path, read_only=True)) as conn:
        if not store.has_table(conn, "article_tag_marks"):
            return set()
        return {row[0] for row in conn.execute(
            "SELECT DISTINCT tag_id FROM article_tag_marks")}


def tags_unavailable_error(exc: Exception) -> HTTPException:
    """标签的库读不出来时的回答：503，和标签接口的存储故障同一个错误码、同一句话。

    决定导出「带上标签」时在接口层算列布局，不走 ``register_article_tag_routes``
    里的那套错误处理，所以这个回答放在模块层给导出用；原因链保留给日志。
    """
    error = HTTPException(503, {"error_code": "article_tags_unavailable",
                                "message_key": "article_tags.unavailable", "params": {},
                                "message": "文献标签暂时不可用，请稍后重试。"})
    error.__cause__ = exc
    return error


def article_tag_export_layout(
    owner_db: str | Path, screener_db: str | Path, keys: list[str],
) -> dict:
    """决定导出带上标签时的列布局和取值（接口层算好，交给导出函数接列）。

    返回 ``{"columns": [0/1 列名…], "cells": {文献键: {列名: 0|1}},
    "summary_column": "标签", "summary": {文献键: 合并写法}}``：

    - 还在用的标签（自己和所在的组都没停用）每个一列（哪怕一篇都没打过，整列
      是 0）；停用的标签（标签自己停用，或所在的组停用——打标签那道门对这两种
      都拒，事实上都不能再新打）只要本人还有文献带着就保留一列，一个标记都没
      有的停用标签不出列。顺序：组按任务里的排序，组里按标签的排序。
    - 列名是 ``标签_<组的导出名>_<标签的显示名>``：导出名全任务不重复、标签名组内
      不重复，但拼起来仍可能和另一组的一列同名（组「x」的标签「y_z」和组「x_y」
      的标签「z」）。同名的后一列加序号（「 (2)」「 (3)」…），所以整份文件的列名
      不重复；它们也不碰既有的列（既有列没有这个前缀）。
    - 最后一列（列名 ``标签``）是给人看的合并写法：这篇文献的标签按
      ``组名:标签名`` 写、多个之间用「；」隔开，用页面上显示的名字（所见即
      所得）；一个都没打是空。组名或标签名里带「:」「；」这类符号时合并写法
      会分不清——机器上要按标签分组请用前面的 0/1 列，这一列只给人看。
    - 只读：不建库、不建表；定义在属主库、标记在本人的库，各一次读出。
    """
    from coscreen import review_workflow as store

    groups: list[dict] = []
    if Path(owner_db).is_file():
        with closing(store.connect(Path(owner_db), read_only=True)) as conn:
            groups = _definitions_on(conn)
    marks = read_mark_tag_ids(screener_db, keys)
    marked = read_marked_tag_ids(screener_db)
    kept: list[tuple[str, dict, dict]] = []
    used: set[str] = set()
    for group in groups:
        for tag in group["tags"]:
            if not ((tag["active"] and group["active"]) or tag["tag_id"] in marked):
                continue
            name = f"{TAG_EXPORT_COLUMN_PREFIX}{group['export_name']}_{tag['name']}"
            serial = 2
            while name in used:
                name = (f"{TAG_EXPORT_COLUMN_PREFIX}{group['export_name']}_"
                        f"{tag['name']} ({serial})")
                serial += 1
            used.add(name)
            kept.append((name, group, tag))
    cells: dict[str, dict[str, int]] = {}
    summary: dict[str, str] = {}
    for key in keys:
        present = set(marks.get(key, ()))
        cells[key] = {name: (1 if tag["tag_id"] in present else 0)
                      for name, _group, tag in kept}
        summary[key] = "；".join(
            f"{group['name']}:{tag['name']}"
            for _name, group, tag in kept if tag["tag_id"] in present)
    return {"columns": [name for name, _group, _tag in kept],
            "cells": cells,
            "summary_column": TAG_EXPORT_SUMMARY_COLUMN,
            "summary": summary}


def _apply_tags(definitions: list[dict], marks: dict[str, list[str]], items: list) -> None:
    """按定义的顺序把一个人的标记贴到行上（``attach_article_tags_to_rows`` 和
    记住列表的贴法共用这一段，保证两种做法行上的形状一模一样）。"""
    ordered = [(group, tag) for group in definitions for tag in group["tags"]]
    order_of = {tag["tag_id"]: index for index, (_group, tag) in enumerate(ordered)}
    present = {key: set(tag_ids) for key, tag_ids in marks.items()}
    for item in items:
        key = item.get("key") if isinstance(item, dict) else None
        if not isinstance(key, str):
            continue
        ids = sorted((tag_id for tag_id in present.get(key, ()) if tag_id in order_of),
                     key=order_of.__getitem__)
        item["tags"] = [{"tag_id": tag["tag_id"], "group_id": group["group_id"],
                         "group_name": group["name"], "export_name": group["export_name"],
                         "name": tag["name"], "active": tag["active"],
                         "group_active": group["active"]}
                        for group, tag in (ordered[order_of[tag_id]] for tag_id in ids)]


def attach_tags_from_remembered(
    definitions: list[dict] | None, marks: dict[str, list[str]] | None, items: list,
) -> None:
    """用调用方带来的定义和标记给行贴上本人的标签（记住的列表用）。

    列表按版本记住时，定义和标记已经随那份列表一起读过了，行上贴标签不再读库；
    定义和标记给不出来（没建过标签组）就一行都不加键。形状和
    :func:`attach_article_tags_to_rows` 完全相同。
    """
    if not runtime_switches.ARTICLE_TAGS or not items:
        return
    if not definitions or marks is None:
        return
    _apply_tags(definitions, marks, items)


def attach_article_tags_to_rows(
    owner_db: str | Path, screener_db: str | Path, items: list,
    definitions: list[dict] | None = None, marks_by_key: dict[str, list[str]] | None = None,
) -> None:
    """给列表接口的这一页行贴上本人的标签（原地改 ``items``，行加 ``tags`` 键）。

    只该由分页列表接口在返回之前、按这一页的行调；标签跟着人走，读的永远是
    调用方本人的库（定义在属主的库）。每行的 ``tags`` 是本人给这篇文献打过的
    标签，按组在任务里的顺序、组里按标签的顺序排；每项带标签编号、所在组的
    编号、组的显示名和导出名、标签的显示名、标签的停用状态和组自己的停用状态
    （后两样合起来才说得出「为什么徽章是灰的」，形状与裁决页「原筛选决定」
    的一致，多一个导出名）。本人没打的行是空清单。

    ``definitions`` 和 ``marks_by_key`` 是调用方已经读好的定义和标记（比如同一
    个请求里分面计数已经用过它们）：给了就不再读库。开关关着、或任务里一个
    标签组都没建过：一行都不加键，回答和没有这个功能时逐字节相同。读的次数
    不随行数增长：定义一次读出，标记是外加最多一次「表在不在」的探测加一次
    批量读（一条 SQL 吃一个 JSON 参数）。只读：不建库、不建表。
    """
    if not runtime_switches.ARTICLE_TAGS or not items:
        return
    from coscreen import review_workflow as store

    if definitions is None:
        if not Path(owner_db).is_file():
            return
        with closing(store.connect(Path(owner_db), read_only=True)) as conn:
            definitions = _definitions_on(conn)
    if not definitions:
        return
    if marks_by_key is None:
        keys: list[str] = []
        for item in items:
            key = item.get("key") if isinstance(item, dict) else None
            if isinstance(key, str) and key and key not in keys:
                keys.append(key)
        marks_by_key = read_mark_tag_ids(screener_db, keys) if keys else {}
    _apply_tags(definitions, marks_by_key, items)


def read_marks_of_screener(
    owner_db: str | Path, screener_db: str | Path, keys: list[str],
) -> dict[str, list[dict]]:
    """一位筛选员给若干文献打的标签（裁决接口的「原筛选决定」专用读法）。

    标记在那位筛选员自己的库里，定义在属主的库里。这条读法只有一个入口：
    裁决接口在裁决员本人已做出结论的条目上拼「原筛选决定」时用（reveal 只
    在已决条目上出现）；筛选、队列、列表等读自己的标签的接口不走这里，
    盲性的规矩不变。停用的标签照常返回（已有的标记，规格规则 4）。

    只读：不建库、不建表；库文件不在时按没有标记处理，库在但读不了时让
    数据库错误往上抛（调用方按成员库忙回 503）。一次读多条用 ``json_each``
    吃一个 JSON 参数，不给每条文献一个查询。

    返回 ``{文献键: [标签, …]}``，每个标签的样子和本人读法的一样（含
    ``tag_id``、组名、名字、停用状态），按打上的先后排。
    """
    from coscreen import review_workflow as store

    marks: dict[str, list[str]] = {key: [] for key in keys}
    path = Path(screener_db)
    if path.is_file():
        with closing(store.connect(path, read_only=True)) as conn:
            if store.has_table(conn, "article_tag_marks"):
                rows = conn.execute(
                    "SELECT zotero_key,tag_id FROM article_tag_marks "
                    "WHERE zotero_key IN (SELECT value FROM json_each(?)) ORDER BY rowid",
                    (json.dumps(keys),))
                for row in rows:
                    if row[0] in marks:
                        marks[row[0]].append(row[1])
    known: dict[str, dict] = {}
    if any(marks.values()) and owner_db is not None and Path(owner_db).is_file():
        with closing(store.connect(Path(owner_db), read_only=True)) as conn:
            known = {tag["tag_id"]: {"tag_id": tag["tag_id"], "group_id": group["group_id"],
                                     "group_name": group["name"], "name": tag["name"],
                                     "active": tag["active"], "group_active": group["active"]}
                     for group in _definitions_on(conn) for tag in group["tags"]}
    return {key: [known.get(tag_id, {"tag_id": tag_id}) for tag_id in tag_ids]
            for key, tag_ids in marks.items()}
