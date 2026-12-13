"""文献列表的筛选按版本记住：同一个视图再看一次只翻记住的那一份，不再把全部文献从头过一遍。

原来列表接口（初筛 / 复筛的文献列表、全文获取清单）每来一个请求都把范围内的全部文献
连摘要读出来，逐条拼成行（作者拆成表、本人的决定、能不能写……），再对每一行判一遍
筛选条件（每次都把这一行的搜索字段重新规范化）、对 14 个分面各数一遍，最后把全部行
拼成一份规范 JSON 算摘要当游标签。文献到了几万、十万条，换一个筛选条件、翻一页、搜
一个词，每一次都要等这么久。

这些活的结果只随几个版本变。现在按版本记住：

- **只跟文献目录有关的那部分**（题名、拆好的作者、期刊、年份、DOI、类型、有没有摘要、
  搜索用的规范化字段）每个文献库按**目录版本**记住，谁来看都一样；列表用到哪些文献
  就记哪些，别的视图要用到还没记的文献时只补读那一些；
- **列表本身**（范围内的行连本人的决定、暂时跳过、排除理由、能不能写、算不算完成，
  以及 14 个分面的计数）按（任务目录、任务、账号、阶段、来源、排序、是不是清单）加上
  **版本**记住：文献目录的版本、阶段设置的版本、本人的决定版本、能不能筛、任务是不是
  只读。个人任务的初筛列表只靠这几样就能回答，别的都不用读；
- 团队任务和复筛另有跟着别人的票、全文获取记录、附件文件走的那部分，没有便宜的版本号：
  每次请求照原来一样读出来，把读到的内容本身算进版本（几份集合，比较的是内容，不是
  摘要值）。所以别人的票变了、负责人改了名单或角色、PDF 文件来了走了，下一次请求都
  读得到；
- **同一条筛选条件匹配到的行**再按（列表、关键词组、搜索词、筛选条件、排序名单）记住，
  同一个视图再看一次连匹配都不做。

**本人的决定版本怎么来的**：筛选员的文献库里没有计数器。每次请求开一个只读连接，用
几条写死的语句把两张决定表、暂时跳过的顺序表（随机排序时还有随机顺序表）里列表要看
的那几列整列取出来算指纹。取的是内容本身，所以不管是谁、用什么办法改的库（这个进程、
别的进程、直接用 sqlite3），只要内容变了指纹就变。花的时间和已决定的条数有关，和文献
总数无关；决定表是空的就几乎不花时间。

**文献标签**（``custom_backend.article_tags_api``）跟着同一个道理走：任务里建过标签组
时，标签定义（属主的库）和本人标记的内容（本人的库）也算进本人的版本，打上或去掉
标签之后下一次请求自然换掉记住的那份；行的标签和分面里标签的计数随那份列表一起
记住。没建过标签组的任务这段什么都不做：标记表一次不读，回答也不多东西。

游标签不再把全部行拼进去算摘要，改成「版本签名」：范围、版本、这次的筛选条件、每页
条数、排序名单。数据变了签名就对不上，照旧回 409；旧格式的游标签也对不上。

**内存有上限**：同时最多记住几个文献库的那部分、几份列表、多少行，多久没用就放掉；
任务删掉了立刻丢掉（:func:`forget_folder`）。记下的东西发出去之后除了「同一条筛选
条件的结果」都不再改，那一份有一把锁。

开关 ``LIST_PROJECTION_REMEMBERED``（``coscreen.runtime_switches``）关着时没人调用
这里，照原来的做法每次从头算，回答和游标签的格式都不变。带着 ``projection_hook`` 的
调用方（个人标签）也照原来的做法走。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from collections import Counter, OrderedDict
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException

from coscreen import db as db_mod
from coscreen import review_workflow as store
from coscreen import task_collaboration
from custom_backend import article_catalog
from custom_backend.screening_filter_logic import (
    FILTER_FIELDS, _contains, facet_value, normalized, validate_terms)
from custom_backend.screening_pagination import (
    ExpiredCursor, _FACET_LIMIT, _OUTPUT_FIELDS, _canonical)

logger = logging.getLogger(__name__)


def _tags_section_unreadable(exc: Exception) -> None:
    """标签这一段读不出来：记进日志，列表照常回答（行上没有标签、分面里没有
    标签计数那一块，和没建过标签组时一样）。别的地方出错照旧报。"""
    logger.warning("article tag section unreadable; serving the list without tags: %r",
                   exc)

#: 最多记住几份列表（一个任务、一个账号、一个阶段、一种来源范围、一种排序一份）。
_LISTS_LIMIT = 6
#: 最多记住几个文献库「只跟目录有关」的那部分。
_LIBRARIES_LIMIT = 4
#: 记住的文献行总数不超过这个数（列表里的、文献库里各算各的）；单独一份就超了的不记。
_ROWS_LIMIT = 200_000
#: 每份列表最多记住几条筛选条件的结果；最久没用的先放掉。
_FILTERS_LIMIT = 8
#: 记住的结果最多用这么久，到时重算一遍：和个人进度、文献目录的记住是同一个时限。
_REMEMBERED_FOR_SECONDS = db_mod._PROGRESS_REMEMBERED_FOR_SECONDS

#: 文献表里列表要用的几列；要哪些文献用参数给（一个 JSON 数组），语句是写死的。
_METADATA_ON = ("SELECT zotero_key,title,abstract,authors,journal,year,doi,item_type "
                "FROM articles,json_each(?) listed WHERE zotero_key=listed.value")
#: 两张决定表上列表要看的几列，整表取出来拼成一段文字（外面算指纹）。
_DECISION_LINES = {
    "decisions": ("SELECT group_concat(zotero_key||char(31)||decision||char(31)||"
                  "COALESCE(exclusion_reason,'')||char(31)||COALESCE(updated_at,''),char(30)) FROM decisions"),
    "stage2_decisions": ("SELECT group_concat(zotero_key||char(31)||decision||char(31)||"
                         "COALESCE(exclusion_reason,'')||char(31)||COALESCE(updated_at,''),char(30)) "
                         "FROM stage2_decisions"),
}
#: 这个人在这个任务上暂时跳过的顺序，两个阶段都取。
_SKIP_LINES = ("SELECT group_concat(stage||char(31)||zotero_key||char(31)||skip_seq,char(30)) FROM "
               "(SELECT stage,zotero_key,skip_seq FROM workflow_skip_order "
               "WHERE actor_id=? AND task_id=? ORDER BY stage,zotero_key)")
#: 这个人在这个任务、这个范围里的随机顺序。
_RANDOM_LINES = ("SELECT group_concat(zotero_key||char(31)||position,char(30)) FROM "
                 "(SELECT zotero_key,position FROM workflow_random_order "
                 "WHERE actor_id=? AND task_id=? AND scope=? ORDER BY zotero_key)")

_LOCK = threading.Lock()
_CATALOGUES: "OrderedDict[str, _Catalogue]" = OrderedDict()
_PROJECTIONS: "OrderedDict[tuple, _Projection]" = OrderedDict()


class _Catalogue:
    """一个文献库在一版目录下、列表已经用到的那部分文献。发出去之后只往里补，不改已有的。"""

    __slots__ = ("stamp", "records", "search", "built")

    def __init__(self, stamp) -> None:
        self.stamp = stamp            # 它是哪一版
        self.records: dict[str, dict] = {}      # 文献键 → 题名、作者、期刊……（键的顺序和原来的行相同）
        self.search: dict[str, tuple] = {}      # 文献键 → 规范化好的搜索字段
        self.built = time.monotonic()


class _Projection:
    """一份列表：范围内的全部行（排好序）、分面的计数、按筛选值建的反查，和各条筛选条件的结果。"""

    __slots__ = ("rows", "keys", "search", "index", "options", "views", "policy", "token",
                 "expires", "tag_block", "marks", "definitions")

    def __init__(self, rows, search, index, options, tag_block=(), marks=None, definitions=()) -> None:
        self.rows = rows              # tuple[dict, ...]
        self.keys = frozenset(row['key'] for row in rows)
        self.search = search          # tuple[tuple[str, ...], ...]，和 rows 对齐
        self.index = index            # {分面字段: {规范化后的值: 行的下标}}
        self.options = options        # {分面字段: ((值, 计数), ...)}，已经排好序
        self.views: "OrderedDict[tuple, list]" = OrderedDict()
        self.policy = 0               # 它是按哪一版阶段设置算的
        self.token = ''               # 游标签里带的版本签名
        self.expires = float('inf')   # 到这个时刻重算；记住时才定
        self.tag_block = tag_block    # 分面里标签的计数（任务里没建组时是 ()）
        self.marks = marks            # 本人的标记 {文献键: [标签编号, ...]}；没建组时是 None
        self.definitions = definitions   # 全部标签定义；贴行上的标签用（没建组时是 ()）


def _library_key(path) -> str:
    return article_catalog._library_key(path)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_catalogue(owner: sqlite3.Connection, keys) -> tuple[dict, dict]:
    """从文献表读出这些文献只跟目录有关的那部分。文献表里缺了哪一条，照原来的办法回 503。"""
    records, search = {}, {}
    if keys:
        for row in owner.execute(_METADATA_ON, (json.dumps(list(keys)),)):
            record = dict(row)
            record['authors'] = [name.strip() for name in (record.get('authors') or '').split(';') if name.strip()]
            record['abstract_state'] = 'present' if (record.get('abstract') or '').strip() else 'missing'
            search[record['zotero_key']] = (
                normalized(record.get('title')), normalized(record.get('abstract')),
                *(normalized(name) for name in record['authors']),
                normalized(record.get('journal')), normalized(record.get('year')),
                normalized(record.get('item_type')), normalized(record.get('doi')))
            del record['abstract']       # 搜索用规范化好的那份；原来的行里它不下发
            records[record['zotero_key']] = record
        if len(records) != len(keys):
            raise HTTPException(503, 'Screening metadata is unavailable; retry.')
    return records, search


def _catalogue(owner: sqlite3.Connection, owner_db: Path, keys, stamp):
    """这些文献只跟目录有关的那部分：记住的里有就用记住的，没有的那几条现在读，读完记下。

    ``stamp`` 是调用方刚核对的文献目录版本（None：这个库的目录版本靠不住，不记）。
    返回 ``(记录, 搜索字段)``，两份里都有 ``keys`` 的每一条。
    """
    keys = list(keys)
    if stamp is None:
        return _read_catalogue(owner, keys)
    library = _library_key(owner_db)
    with _LOCK:
        found = _CATALOGUES.get(library)
        if (found is None or found.stamp != stamp
                or time.monotonic() - found.built > _REMEMBERED_FOR_SECONDS):
            _CATALOGUES.pop(library, None)
            found = _CATALOGUES[library] = _Catalogue(stamp)
        else:
            _CATALOGUES.move_to_end(library)
        records, search = found.records, found.search
        missing = [key for key in keys if key not in records]
    if not missing:
        return records, search
    added, added_search = _read_catalogue(owner, missing)
    with _LOCK:
        while len(_CATALOGUES) > _LIBRARIES_LIMIT:
            del _CATALOGUES[next(iter(_CATALOGUES))]
    if _CATALOGUES.get(library) is not found or article_catalog._stamp(owner_db) != stamp:
        return {**records, **added}, {**search, **added_search}      # 读的过程中库变了：只给这一次用
    with _LOCK:
        if found.stamp == stamp and len(records) + len(added) <= _ROWS_LIMIT:
            records.update(added)
            search.update(added_search)
            return records, search
    return {**records, **added}, {**search, **added_search}


def _actor_stamp(ctx, task_id: str, user: dict, stage: str, source_id, order: str,
                 tag_state=None) -> tuple:
    """本人的决定版本：本人文献库里列表要看的那几列此刻的指纹。

    两张决定表各一段（文献键、结论、排除理由、更新时间），暂时跳过的顺序一段，随机排序
    时这个范围的随机顺序一段。表还没建、库文件还没有各记成一句话。读不出来时抛出原来
    那种数据库错误，调用方照原来的做法走。

    ``tag_state`` 是标签这一段的两个指纹（定义、本人标记的内容），调用方在别的连接上
    刚读出来的；任务里建过标签组时接在后面——标记进了本人的版本，打上或去掉标签之后
    下一次请求自然换掉记住的那份。没建组时是 ``None``，指纹和改动之前完全一样。
    """
    db = ctx.actor_db
    if not db.is_file():
        return ('no library',)
    with closing(store.connect(db, read_only=True)) as conn:
        tables = frozenset(row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"))
        parts = []
        for table in ("decisions", "stage2_decisions"):
            if table not in tables:
                parts.append('not built')
                continue
            (lines,) = conn.execute(_DECISION_LINES[table]).fetchone()
            parts.append(_digest(lines or ''))
        if "workflow_skip_order" in tables:
            (lines,) = conn.execute(_SKIP_LINES, (str(user['user_id']), task_id)).fetchone()
            parts.append(_digest(lines or ''))
        else:
            parts.append('not built')
        if order == 'random':
            if "workflow_random_order" in tables:
                scope = json.dumps({'stage': stage, 'source_id': source_id}, sort_keys=True)
                (lines,) = conn.execute(_RANDOM_LINES, (str(user['user_id']), task_id, scope)).fetchone()
                parts.append(_digest(lines or ''))
            else:
                parts.append('not built')
        if tag_state is not None:
            parts.extend(tag_state)
        return tuple(parts)


def _stamps(runtime, ctx, task_id: str, user: dict, stage: str, source_id, order: str,
            tag_state_fn=None):
    """这一刻的几个版本：(文献目录的版本, 本人的决定版本)。文献目录的版本靠不住时是 None。

    ``tag_state_fn`` 是标签这一段指纹的取法（``_tag_parts`` 的返回值第一个）：
    目录的版本核对过了以后才调——目录靠不住时连标记表都不用碰。
    """
    owner = article_catalog._stamp(ctx.owner_db)
    if owner is None:
        return None
    tag_state = tag_state_fn() if tag_state_fn is not None else None
    return owner, _actor_stamp(ctx, task_id, user, stage, source_id, order, tag_state)


def _plain(value):
    """版本号换成能写成 JSON 的样子（集合排好序）。"""
    if isinstance(value, (frozenset, set)):
        return sorted(_plain(item) for item in value)
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


def _token(versions) -> str:
    """游标签里带的版本签名。跟着别人的票走的那部分内容多，这里只带它们的散列值。"""
    owner, policy, permit, degraded, actor, extra = versions
    return _digest(_canonical({
        'owner': _plain(owner), 'policy': policy, 'permit': permit, 'degraded': degraded,
        'actor': actor, 'extra': None if extra is None else [None if part is None else hash(part) for part in extra]}))


def _rows(keys, records, *, own, saved, skips, unacquired, queue_keys, scope, team_blocks,
          state, permit, degraded, links, allowed, names, stage, facts, worklist, can_edit_retrieval):
    """和原来逐条拼行的办法相同，只是文献的那部分来自记住的（作者已经拆好、摘要状态已经算好）。"""
    from custom_backend.fulltext_retrieval import NOT_RETRIEVED, NOT_RETRIEVED_REASON
    rows = []
    for position, key in enumerate(keys):
        decision = (own.get(key) or {}).get('decision')
        if key in unacquired:
            status = [NOT_RETRIEVED]
        else:
            status = [decision, 'processed'] if decision in ('include', 'exclude') else ['pending']
            if key in skips and decision not in ('include', 'exclude'):
                status.append('skipped')
        if key in unacquired:
            reason = NOT_RETRIEVED_REASON
        elif key not in queue_keys:
            reason = 'article_not_eligible'
        elif scope is not None:
            reason = team_blocks[key]
        elif degraded:
            reason = 'task_read_only'
        elif state['stages'][stage]['mode'] == 'paused':
            reason = 'stage_paused'
        else:
            reason = None
        item = {**records[key], 'key': key, 'status': status, 'position': position,
                'source': [names.get(sid, sid) for sid in sorted(
                    set(links.get(key) or {store.UNASSIGNED}) & allowed)],
                'writable': bool(permit and reason is None),
                'reason': reason if reason else (None if permit else 'screening_not_enabled'),
                'completed': (False if key in unacquired else
                              reason == 'stage_completed_read_only' if scope is not None
                              else decision in ('include', 'exclude'))}
        if decision == 'exclude' and saved.get(key, {}).get('decision') == decision:
            item['exclusion_reason'] = saved[key].get('exclusion_reason') or ''
        if key in unacquired and decision in ('include', 'exclude'):
            item.update(decision=decision, decision_counted=False)
        if stage == 'fulltext':
            item.update(facts.get(key, {'retrieval_state': None, 'attachment_state': 'unavailable'}))
            if worklist or key in unacquired:
                item.update(can_screen=item['writable'], can_edit_retrieval=bool(can_edit_retrieval),
                            can_open_pdf=(item['attachment_state'] == 'available' and 1 <= len(key) <= 300
                                          and not any(c in key for c in ('/', '\\', '\x00'))))
        rows.append(item)
    return rows


def _index(rows, search_of) -> tuple[dict, dict, tuple]:
    """分面的计数、按筛选值反查行，和每行规范化好的搜索字段（来源是这次的范围定的，补在后面）。"""
    index = {field: {} for field in FILTER_FIELDS}
    counts = {field: {} for field in FILTER_FIELDS}
    memo = {}
    search = []
    for position, row in enumerate(rows):
        for field in FILTER_FIELDS:
            raw = facet_value(row, field)
            values = raw if isinstance(raw, (list, tuple, set)) else (raw,)
            counted = counts[field]
            for text in {'' if value is None else str(value) for value in values}:
                counted[text] = counted.get(text, 0) + 1
            postings = index[field]
            for value in values:
                norm = memo.get(value, None)
                if norm is None:
                    norm = memo[value] = normalized(value)
                found = postings.get(norm)
                if found is None:
                    postings[norm] = found = set()
                found.add(position)
        names = row['source']
        search.append(search_of(row['key']) + tuple(
            memo.get(name) if memo.get(name) is not None else normalized(name) for name in names))
    for field in FILTER_FIELDS:
        index[field] = {value: frozenset(positions) for value, positions in index[field].items()}
        counts[field] = tuple(sorted(counts[field].items(), key=lambda entry: (-entry[1], entry[0])))
    return index, counts, tuple(search)


def _projection(rows, search_of, tag_block=(), marks=None, definitions=()) -> _Projection:
    index, options, search = _index(rows, search_of)
    return _Projection(tuple(rows), search, index, options,
                       tag_block=tag_block, marks=marks, definitions=definitions)


def _empty_projection() -> _Projection:
    return _Projection((), (), {field: {} for field in FILTER_FIELDS},
                       {field: () for field in FILTER_FIELDS})


def _find(key):
    with _LOCK:
        found = _PROJECTIONS.get(key)
        if found is None:
            return None
        if time.monotonic() > found.expires:
            del _PROJECTIONS[key]
            return None
        _PROJECTIONS.move_to_end(key)
        return found


def _keep(key, found: _Projection, expires: float) -> None:
    if len(found.rows) > _ROWS_LIMIT:
        return              # 太大的列表不记，每次照原来的办法算
    found.expires = expires
    with _LOCK:
        _PROJECTIONS.pop(key, None)           # 一个视图只留最新的一版
        held = sum(len(other.rows) for other in _PROJECTIONS.values())
        while _PROJECTIONS and (len(_PROJECTIONS) >= _LISTS_LIMIT
                                or held + len(found.rows) > _ROWS_LIMIT):
            held -= len(_PROJECTIONS.popitem(last=False)[1].rows)
        _PROJECTIONS[key] = found


def forget_folder(folder) -> int:
    """任务目录挪走了（删除任务、彻底删除）：给它记的列表和文献都不要了。返回丢了几份列表。"""
    folder = _library_key(folder)
    prefix = folder + os.sep
    with _LOCK:
        gone = [key for key in _PROJECTIONS if key[0] == folder]
        for key in gone:
            del _PROJECTIONS[key]
        for library in [library for library in _CATALOGUES if library.startswith(prefix)]:
            del _CATALOGUES[library]
    return len(gone)


def remembered() -> list:
    """现在记着哪些列表（测试看上限用）：[(任务目录, 账号, 阶段), ...]。"""
    with _LOCK:
        return [(key[1][0], key[1][1], key[1][2]) for key in _PROJECTIONS]


def remembered_libraries() -> list[str]:
    """现在记着哪些文献库的那部分（测试看上限用）。"""
    with _LOCK:
        return list(_CATALOGUES)


def _filtered(index, filters) -> set | None:
    """按筛选条件挑出来的行的下标；没有筛选条件时是 None（全部）。组内取并，组间取交。"""
    keep = None
    for field, selected in filters.items():
        if not selected:
            continue
        postings = index[field]
        chosen = set()
        for value in selected:
            found = postings.get(normalized(value))
            if found:
                chosen |= found
        keep = chosen if keep is None else keep & chosen
        if not keep:
            break
    return keep


def _searches(fields, text: str, positive, negative) -> bool:
    """和原来的判法相同，只是这一行的搜索字段已经规范化好。"""
    if text and not any(text in field for field in fields):
        return False
    if positive and not any(_contains(field, term) for term in positive for field in fields):
        return False
    if negative and any(_contains(field, term) for term in negative for field in fields):
        return False
    return True


def _tag_name_hits(found: _Projection, text: str):
    """名字里含这段文字的标签打在哪些文献上（份里存着的定义和标记，不再读库）。

    没建过标签组、全文工作清单（份里不存标记）、或没输文字：None——搜索照
    原来的样子只比文献字段，一根手指都不多动。有这一边时搜索是
    「字段含这段文字 或 标签名含这段文字」，并进原来的搜索结果。
    """
    if not text or found.marks is None or not found.definitions:
        return None
    from custom_backend.article_tags_api import keys_matching_tag_name
    return keys_matching_tag_name(text, found.definitions, found.marks)


def _matched(found: _Projection, view, filters, text, positive, negative, ranked_keys,
             keep_by_tags=None) -> list:
    with _LOCK:
        matched = found.views.get(view)
        if matched is not None:
            found.views.move_to_end(view)
    if matched is None:
        keep = _filtered(found.index, filters)
        rows = found.rows
        positions = range(len(rows)) if keep is None else sorted(keep)
        if text or positive or negative:
            search = found.search
            hits = _tag_name_hits(found, text)
            matched = [rows[position] for position in positions
                       if _searches(search[position], text, positive, negative)
                       or (hits is not None and rows[position]['key'] in hits
                           and _searches(search[position], '', positive, negative))]
        else:
            matched = [rows[position] for position in positions]
        if keep_by_tags is not None:
            # 标签条件和别的筛选条件并列再取「且」；按记住的那份里的标记判行。
            matched = [row for row in matched if keep_by_tags(row['key'])]
        if ranked_keys:
            ranks = {key: rank for rank, key in enumerate(ranked_keys)}
            matched.sort(key=lambda row: ranks.get(row['key'], len(ranked_keys)))
        with _LOCK:
            found.views[view] = matched
            found.views.move_to_end(view)
            while len(found.views) > _FILTERS_LIMIT:
                found.views.popitem(last=False)
    return matched


def _cursor(signature: str, offset: int) -> str:
    return base64.urlsafe_b64encode(_canonical({'v': 2, 's': signature, 'o': offset}).encode()).decode().rstrip('=')


def _offset(cursor, signature: str, total: int) -> int:
    try:
        if not isinstance(cursor, str) or len(cursor) > 1024:
            raise ValueError()
        value = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
        offset = value['o']
        if value['v'] != 2 or value['s'] != signature or type(offset) is not int or not 0 <= offset < total:
            raise ValueError()
        return offset
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise ExpiredCursor('Cursor expired or invalid; restart the query.') from None


def _page(found: _Projection, query: dict, scope_identity, policy_version: int) -> dict:
    """一页：参数的检查、匹配、锚点、分面搜索、游标签都和原来的分页相同，只是不再现算。"""
    page_size, cursor, anchor_key = query['page_size'], query['cursor'], query['anchor_key']
    if not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= 100:
        raise ValueError('page_size must be between 1 and 100')
    if cursor and anchor_key:
        raise ValueError('Use cursor or anchor_key, not both.')
    positive = validate_terms(query['positive'] or [])
    negative = validate_terms(query['negative'] or [])
    filters = query['filters'] or {}
    facet_query = query['facet_query'] or {}
    if (not isinstance(facet_query, dict) or any(field not in FILTER_FIELDS or
            not isinstance(term, str) or len(term) > 120 for field, term in facet_query.items())):
        raise ValueError('Invalid facet search.')
    if not isinstance(filters, dict):
        raise ValueError('filters must be an object')
    for field, values in filters.items():
        if field not in FILTER_FIELDS or not isinstance(values, list):
            raise ValueError('Invalid filter group.')
        if any(not isinstance(value, (str, int)) or isinstance(value, bool) for value in values):
            raise ValueError('Invalid filter value.')
    text = normalized(query['text'])
    ranked_keys = list(query['ranked_keys'] or ())
    tags = query.get('tag_conditions')
    keep_by_tags = None
    if tags:
        # 带了标签条件：按记住的那份里的标记判行（定义或标记给不出来时，这一条
        # 和没建过标签组的请求同一个回法）。
        from custom_backend import article_tags_api
        if found.marks is None:
            raise article_tags_api.tag_filter_error("body")
        keep_by_tags = article_tags_api.tag_filter_matches(tags, found.marks)
    view = (tuple(positive), tuple(negative),
            tuple((field, tuple(values)) for field, values in filters.items()), text,
            tuple(ranked_keys), _canonical(tags) if tags else None)
    matched = _matched(found, view, filters, text, positive, negative, ranked_keys, keep_by_tags)
    signature_source = {
        'scope': scope_identity, 'versions': found.token, 'policy': policy_version,
        'positive': positive, 'negative': negative, 'filters': filters, 'page_size': page_size,
        'text': text, 'ranked_keys': ranked_keys}
    if tags:
        # 游标签的签名里带上标签条件：翻页时换了条件签名就对不上，照旧 409。
        # 不带的请求签名和改动前一字不差（发出去的游标签照旧能用）。
        signature_source['tags'] = tags
    signature = hashlib.sha256(_canonical(signature_source).encode()).hexdigest()
    offset = _offset(cursor, signature, len(matched)) if cursor else 0
    anchor_state = None
    if anchor_key is not None:
        matched_keys = [row['key'] for row in matched]
        if anchor_key in matched_keys:
            offset = matched_keys.index(anchor_key) // page_size * page_size
            anchor_state = 'matched'
        else:
            anchor_state = 'filtered_out' if anchor_key in found.keys else 'absent'
    facets = {}
    for field in FILTER_FIELDS:
        options = found.options[field]
        if facet_query.get(field):
            term = normalized(facet_query[field])
            options = [entry for entry in options if term in normalized(entry[0])]
        facets[field] = {'values': [{'value': key, 'count': count} for key, count in options[:_FACET_LIMIT]],
                         'truncated': len(options) > _FACET_LIMIT}
    page = matched[offset:offset + page_size]
    next_offset = offset + len(page)
    page = {'items': [{k: v for k, v in row.items() if k in _OUTPUT_FIELDS} for row in page],
            'total_scope': len(found.rows), 'total_matched': len(matched),
            'facets': facets, 'facet_basis': 'scope', 'facet_limit': _FACET_LIMIT,
            'facet_search': 'unicode_normalized_casefold_substring',
            'offset': offset, 'previous_cursor': _cursor(signature, max(0, offset - page_size)) if offset else None,
            'next_cursor': _cursor(signature, next_offset) if next_offset < len(matched) else None,
            'anchor_state': anchor_state, 'policy_version': policy_version}
    if found.tag_block:
        # 分面那一块里标签的计数：按版本记住的那份算好的，跟着这份列表一起记。
        page['tag_facets'] = found.tag_block
    return page


def _finish(page: dict, order: str, query: dict, rows) -> dict:
    """原来的接口在那一页之外另加的几项：排序的依据；清单另加范围和全文的汇总。"""
    ranked_keys = query['ranked_keys']
    page['order_basis'] = ('client_rank_then_queue' if ranked_keys else
                           'persisted_random_then_import' if order == 'random' else 'import')
    if query['worklist']:
        retrieval = Counter(item['retrieval_state'] or 'unrecorded' for item in rows)
        attachment = Counter(item['attachment_state'] for item in rows)
        page['scope'] = 'fulltext_worklist'
        page['fulltext_summary'] = {
            'total': len(rows), 'retrieval': dict(retrieval), 'attachment': dict(attachment),
            'needs_attention': sum(item['retrieval_state'] != 'retrieved' or
                                   item['attachment_state'] != 'available' for item in rows)}
    return page


def _query(source_id, order, positive, negative, filters, page_size, cursor, anchor_key,
           facet_query, worklist, text, ranked_keys, tags=None, tag_conditions=None) -> dict:
    return {'source_id': source_id, 'order': order, 'positive': positive, 'negative': negative,
            'filters': filters, 'page_size': page_size, 'cursor': cursor, 'anchor_key': anchor_key,
            'facet_query': facet_query, 'worklist': worklist, 'text': text, 'ranked_keys': ranked_keys,
            'tags': tags, 'tag_conditions': tag_conditions}


def _identity(ctx, user: dict, stage: str, query: dict) -> tuple:
    """哪一份列表：和原来游标签里的「范围」是同一组值。"""
    return (ctx.info.task_id, user['user_id'], stage, query['source_id'], query['order'], query['worklist'])


def _versions(ctx, stamps, state, permit, extra):
    """一份列表认的是哪一版。跟别人的票、全文获取记录走的那部分在 ``extra``（没有就是 None）。"""
    owner, actor = stamps
    return (owner, state['version'], bool(permit), bool(ctx.info.degraded), actor, extra)


def _tag_parts(ctx, actor=None):
    """标签这一段的版本和内容： ``(指纹对, 本人的标记, 在用组分面, 全部定义, 读取不完整)``。

    定义读属主的库，标记读本人的库（``actor`` 是调用方已经开好的只读连接，没有
    就自己开一个）；各一次。任务里一个标签组都没建过、或者标签开关关着时是
    ``(None, None, (), (), False)``：标记表一次都不读，回答也不多这一块。

    标签这一段读不出来（表坏了、库读不了）时不拖累列表：错误记进日志，按
    「没有标签这一段」回答——返回值的 ``读取不完整`` 是 ``True``，这一份不按
    版本记住（表好了之后下一次请求自然读得到）；带标签条件的请求回结构化的
    400，和没建过组时同一个回法。别的地方出错照旧报。
    """
    from custom_backend import article_tags_api
    try:
        defs_stamp, definitions, facet_groups = article_tags_api.definitions_snapshot(ctx.owner_db)
    except (sqlite3.Error, OSError) as exc:
        _tags_section_unreadable(exc)
        return None, None, (), (), True
    if defs_stamp is None:
        return None, None, (), (), False
    try:
        marks_stamp, marks_by_key = article_tags_api.marks_snapshot(
            conn=actor, db_path=None if actor is not None else ctx.actor_db)
    except (sqlite3.Error, OSError) as exc:
        _tags_section_unreadable(exc)
        return None, definitions, (), (), True
    return (defs_stamp, marks_stamp), marks_by_key, facet_groups, definitions, False


def _tag_recheck(ctx, tag_state):
    """建好之后、记下来之前把标签这一段的指纹再取一遍：定义或标记又变了就不记
    这一份（下一次请求按新的算）。没建组时原样返回 ``None``。"""
    if tag_state is None:
        return None
    from custom_backend import article_tags_api
    defs_stamp, _definitions, _facet_groups = article_tags_api.definitions_snapshot(ctx.owner_db)
    return defs_stamp, article_tags_api.marks_digest(ctx.actor_db)


def _personal_page(runtime, task_id: str, user: dict, stage: str, query: dict):
    """个人任务的初筛列表：几个版本号都对得上的那一版已经记着，就直接翻出一页；否则 None。

    这里只读版本号（文献目录的版本、阶段设置的版本、本人的决定版本、能不能筛），范围内的
    文献、本人的决定都不读。
    """
    if stage != 'screen' or query['worklist']:
        return None
    info = runtime.task_lookup(task_id)
    with runtime.lock(info.task_id):
        ctx = runtime.readonly_context(info.task_id, user)
        if ctx.task_kind == 'team' or not ctx.owner_db.is_file():
            return None
        try:
            if query.get('tags'):
                # 带了标签条件：先对着定义核对编号（不认识的、停用的、开关关着、
                # 没建组、或标签这一段读不出来 → 结构化的 400）；核对好的条件放
                # 进 tag_conditions（_page 用它判行、进游标签签名），tags 留着
                # 原样——这页不在这里出（比如份没记着）时，_built_page 还要
                # 按它自己的那份定义重新核对。没带条件时一个字节都不多动。
                from custom_backend import article_tags_api
                tag_state, _marks, _facets, definitions, _degraded = _tag_parts(ctx)
                query['tag_conditions'] = article_tags_api.validate_tag_conditions(
                    query['tags'], definitions)
                stamps = _stamps(runtime, ctx, task_id, user, stage, query['source_id'],
                                 query['order'], lambda: tag_state)
            else:
                stamps = _stamps(runtime, ctx, task_id, user, stage, query['source_id'],
                                 query['order'], lambda: _tag_parts(ctx)[0])
            state = store.settings(ctx.owner_db)
            permit = task_collaboration.screening_allowed(
                ctx.collaboration_db, int(user['user_id']), task_id=ctx.info.task_id, team=False)
        except HTTPException:
            raise
        except Exception:
            return None       # 版本读不出来：照原来的办法走，由它照原来那样报错
        if stamps is None:
            return None
        found = _find((_library_key(ctx.info.dir), _identity(ctx, user, stage, query),
                       _versions(ctx, stamps, state, permit, None)))
        if found is None:
            return None
        page = _finish(_page(found, query, _identity(ctx, user, stage, query), found.policy),
                       query['order'], query, found.rows)
        _attach_row_tags(ctx, page, found)
        return page


def _built_page(runtime, task_id: str, user: dict, stage: str, query: dict):
    """读法和原来一样（范围、排序、本人的票、能不能写都是原来的调用），拼行用记住的文献，
    拼好的一份按版本记下。"""
    from custom_backend import screening_read_service as service
    from custom_backend.fulltext_read_facts import project_fulltext_facts
    from custom_backend.fulltext_retrieval import RetrievalUnavailable, not_retrieved_keys, retrieval_edit_allowed
    source_id, order, worklist = query['source_id'], query['order'], query['worklist']
    with service.authorized_queue_projection(
            runtime, task_id, user, stage, source_id, include_not_retrieved=worklist,
            keep_not_retrieved=stage == 'fulltext') as (ctx, domain, scope):
        keys = [row['zotero_key'] for row in domain]
        identity = _identity(ctx, user, stage, query)
        if not ctx.owner_db.is_file():
            if query['tags']:
                # 连文献库都没有：更谈不上标签组，和没建组的请求同一个回法
                #（开关关着回 disabled，开着回 body_invalid）。
                from custom_backend import article_tags_api
                article_tags_api.validate_tag_conditions(query['tags'], [])
            # 和原来相同：没有文献库时那一页之外什么都不加（连排序的依据也不加）。
            page = _page(_empty_projection(), query, identity, 0)
            if worklist:
                page.update(scope='fulltext_worklist', fulltext_summary={
                    'total': 0, 'retrieval': {}, 'attachment': {}, 'needs_attention': 0})
            return page
        if len(set(keys)) != len(keys):
            raise ValueError('Projection contains duplicate keys.')
        with closing(store.connect(ctx.owner_db, read_only=True)) as owner:
            actor = store.connect(ctx.actor_db, read_only=True) if ctx.actor_db.is_file() else None
            try:
                tag_state, marks_by_key, facet_groups, definitions, tag_degraded = (
                    _tag_parts(ctx, actor))
                if query['tags']:
                    # 带了标签条件：先对着定义核对编号（不认识的、停用的、开关关着、
                    # 没建组、或标签这一段读不出来 → 结构化的 400）；核对好的条件
                    # 放进 tag_conditions，这一份里的标记稍后在 _page 里判行。
                    from custom_backend import article_tags_api
                    query['tag_conditions'] = article_tags_api.validate_tag_conditions(
                        query['tags'], definitions)
                stamps = _stamps(runtime, ctx, task_id, user, stage, source_id, order,
                                 lambda: tag_state)
                facts = (project_fulltext_facts(owner, actor, keys, ctx.info.dir)
                         if stage == 'fulltext' else {})
                saved = runtime.saved_rows(ctx.actor_db, stage)
                own = runtime._own_vote_rows(ctx, scope, stage, keys) if scope is not None else saved
                skips = runtime.skip_order(ctx, ctx.info.task_id, user, stage)
                if order == 'random' and actor is not None and store.has_table(actor, 'workflow_random_order'):
                    journal_scope = json.dumps({'stage': stage, 'source_id': source_id}, sort_keys=True)
                    positions = {row[0]: row[1] for row in actor.execute(
                        'SELECT zotero_key,position FROM workflow_random_order WHERE actor_id=? AND task_id=? AND scope=?',
                        (str(user['user_id']), ctx.info.task_id, journal_scope))}
                    original = {key: i for i, key in enumerate(keys)}
                    keys.sort(key=lambda key: (0, positions[key], original[key]) if key in positions else (1, original[key], 0))
                if skips:
                    keys.sort(key=lambda key: (1, skips[key]) if key in skips else (0, 0))
                state = store.settings(ctx.owner_db)
                try:
                    unacquired = (not_retrieved_keys(ctx.owner_db, keys)
                                  if stage == 'fulltext' else set())
                except RetrievalUnavailable as exc:
                    raise runtime._screener_library_503() from exc
                queue_keys = set(keys) - unacquired
                if unacquired:
                    # In the list of all reports the not-retrieved ones follow the
                    # work and the skipped reports.
                    keys.sort(key=lambda key: key in unacquired)
                if worklist:
                    if scope is not None:
                        from custom_backend.team_screening_runtime import team_chain_view
                        chain = team_chain_view(scope, 'stage2', item_keys=tuple(keys))
                        if chain.issues:
                            raise HTTPException(503, 'Team screening eligibility is unavailable; retry.')
                        queue_keys = {key for key in keys if key not in unacquired
                                      and chain.chain.get(key) is not None
                                      and chain.chain[key].cleared is True}
                    else:
                        initial = runtime.saved_rows(ctx.actor_db, 'screen')
                        queue_keys = {key for key in keys if key not in unacquired
                                      and initial.get(key, {}).get('decision') == 'include'}
                team_blocks = (service.screening_write_blocks(ctx, scope, stage, list(queue_keys), state)
                               if scope is not None else {})
                # Whether retrieval records may be edited now (permission only).
                can_edit_retrieval = (retrieval_edit_allowed(ctx, state)
                                      if stage == 'fulltext' else False)
                catalogue = runtime.catalog_domain(ctx)
                links = catalogue.links if catalogue is not None else store.source_links(ctx.owner_db)
                allowed = set(runtime.allowed_sources(ctx, stage))
                if source_id is not None:
                    allowed &= {source_id}
                names = {s['id']: s['name'] for s in (
                    catalogue.sources if catalogue is not None else store.sources(ctx.owner_db))}
                permit = task_collaboration.screening_allowed(
                    ctx.collaboration_db, int(user['user_id']), task_id=ctx.info.task_id,
                    team=ctx.task_kind == 'team')
                extra = None
                if scope is not None or stage == 'fulltext':
                    # 没有便宜版本号的那部分：读到了什么，版本就是什么。
                    extra = (tuple(keys), frozenset(unacquired),
                             tuple((key, item['retrieval_state'], item['attachment_state'])
                                   for key, item in facts.items()),
                             None if scope is None else frozenset(
                                 (key, (own.get(key) or {}).get('decision')) for key in keys),
                             None if scope is None else frozenset(queue_keys),
                             None if scope is None else frozenset(team_blocks.items()),
                             bool(can_edit_retrieval))
                versions = None if stamps is None else _versions(ctx, stamps, state, permit, extra)
                key = (_library_key(ctx.info.dir), identity, versions)
                found = None if versions is None else _find(key)
                if found is None:
                    records, search = _catalogue(owner, ctx.owner_db, keys,
                                                 None if stamps is None else stamps[0])
                    rows = _rows(keys, records, own=own, saved=saved, skips=skips,
                                 unacquired=unacquired, queue_keys=queue_keys, scope=scope,
                                 team_blocks=team_blocks, state=state, permit=permit,
                                 degraded=ctx.info.degraded, links=links, allowed=allowed, names=names,
                                 stage=stage, facts=facts, worklist=worklist,
                                 can_edit_retrieval=can_edit_retrieval)
                    from custom_backend import article_tags_api
                    found = _projection(rows, search.__getitem__,
                                        tag_block=(article_tags_api.tag_counts_block(
                                            facet_groups, marks_by_key, keys)
                                            if facet_groups and not worklist else ()),
                                        marks=None if worklist else marks_by_key,
                                        definitions=definitions)
                    found.policy, found.token = state['version'], (
                        '' if versions is None else _token(versions))
                    if versions is not None and not tag_degraded:
                        # 记下来之前把版本再取一遍复核；标签这一段的复核读不出来时
                        # 不记这一份（表好了之后下一次请求自然读得到），错误记日志。
                        # 没建组时复核没有标签这一段可读，照旧不花那一次读。
                        try:
                            rechecked = _tag_recheck(ctx, tag_state)
                        except (sqlite3.Error, OSError) as exc:
                            _tags_section_unreadable(exc)
                            rechecked = None
                        if ((tag_state is None or rechecked is not None)
                                and _stamps(runtime, ctx, task_id, user, stage, source_id,
                                            order, lambda: rechecked) == stamps):
                            _keep(key, found, time.monotonic() + _REMEMBERED_FOR_SECONDS)
                page = _finish(_page(found, query, identity, state['version']), order, query, found.rows)
                if not query['worklist']:
                    _attach_row_tags(ctx, page, found)
                return page
            finally:
                if actor is not None:
                    actor.close()


def _attach_row_tags(ctx, page: dict, found: _Projection | None = None) -> None:
    """返回之前把本人的标签贴到这一页的行上（custom_backend.article_tags_api）。

    标签跟着人走：读的是这一页的行、调用方本人的库。记住的那份列表已经带着
    标记和定义（``found.marks`` 不是 ``None``）时不再读库，按记住的内容贴，
    和读库的贴法形状相同；这两条路只有建过标签组、开关也开着才分得出来，
    开关关着、或任务里一个标签组都没建过时一行都不加键。
    """
    items = page.get('items') or []
    if found is not None and found.marks is not None:
        from custom_backend.article_tags_api import attach_tags_from_remembered

        attach_tags_from_remembered(found.definitions, found.marks, items)
        return
    from custom_backend.article_tags_api import attach_article_tags_to_rows

    try:
        attach_article_tags_to_rows(ctx.owner_db, ctx.actor_db, items)
    except (sqlite3.Error, OSError) as exc:
        # 标签这一段读不出来：行上不加键，列表照常回答；错误记进日志。
        _tags_section_unreadable(exc)


def filter_work_queue(runtime, task_id: str, user: dict, stage: str, **kwargs) -> dict:
    """开关开着时列表接口的做法。参数和 :func:`custom_backend.screening_read_service.filter_work_queue`
    相同（那里只在没有 ``projection_hook`` 时才转到这里）。"""
    query = _query(kwargs['source_id'], kwargs['order'], kwargs['positive'], kwargs['negative'],
                   kwargs['filters'], kwargs['page_size'], kwargs['cursor'], kwargs['anchor_key'],
                   kwargs['facet_query'], kwargs['worklist'], kwargs['text'], kwargs['ranked_keys'],
                   kwargs.get('tags'), kwargs.get('tag_conditions'))
    try:
        page = _personal_page(runtime, task_id, user, stage, query)
        return page if page is not None else _built_page(runtime, task_id, user, stage, query)
    except (sqlite3.DatabaseError, OSError) as exc:
        raise runtime._screener_library_503() from exc
