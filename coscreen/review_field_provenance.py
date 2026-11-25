"""字段级来源与更正（IRL-1 T1-G / D1-82）。

本模块是题录八个元数据列「当前值来自哪条来源行」的**单一事实源**：

* 值与哈希口径（§4.2）：``norm`` = NFKC + 去首尾空白 + 连续空白折叠为一个
  空格；空串与 ``review_imports.BLANK_PLACEHOLDERS`` 里的占位串算「空」。
  ``value_hash`` = ``norm`` 后的 SHA-256 十六进制。比较一律走 ``norm``。
* 存档（迁移 19，``review_identity`` 拥有表结构）：``workflow_field_provenance``
  一行 = 「报告（由来源行 ``record_id`` 代表）的 ``field`` 列当前值来自来源
  ``source_id``，写入时的值哈希是 ``value_hash``」。同一报告的**每个**未撤回
  来源行各有一行（不挑代表行）。
* 写入（§4.3）：``refresh_provenance`` 在导入流水线各收口点与触发它的写入同
  事务调用；值对不上任何来源时**什么都不写**（原有行就是「这个值不是流水线
  写的」的证据）；不吞异常。
* 撤回（§4.4）：``plan_withdraw_fields`` 按十行判定表算出逐字段计划；
  ``apply_recompute`` / ``apply_needs_review`` 在提交时落库。

本模块不复制导入身份判定：记录 → 报告一律经 ``review_imports.record_target``，
「报告是否仍有来源」由 ``review_corrections._remaining_reports`` 判定后传入。
"""
from __future__ import annotations

import hashlib
import sqlite3
import unicodedata

from coscreen import review_imports as store

#: 参与字段级来源的八列（与 ``review_imports.METADATA_FIELDS`` 同源）。
FIELDS = tuple(store.METADATA_FIELDS)

#: 撤回时每个字段的结果（契约 §2 预览 ``effect`` 的同值）。
EFFECT_RECOMPUTE = 'recompute'
EFFECT_KEEP_MANUAL = 'keep_manual'
EFFECT_NEEDS_REVIEW = 'needs_review'
EFFECT_KEEP_NO_SOURCE = 'keep_no_source'

#: 会被真正写成改写/待核的两种结果（``field_changes`` 只持久化这两类）。
ACTIONABLE = (EFFECT_RECOMPUTE, EFFECT_NEEDS_REVIEW)

#: 标签长度上限（预览 ``label`` 截断，契约 §2）。
LABEL_LIMIT = 120


def norm(value) -> str:
    """§4.2 的规范化：NFKC、去首尾空白、连续空白折叠；空/占位串 → 空串。"""
    if value is None:
        return ''
    text = ' '.join(unicodedata.normalize('NFKC', str(value)).split())
    if text.casefold() in store.BLANK_PLACEHOLDERS:
        return ''
    return text


def value_hash(value) -> str:
    """``norm`` 后的 SHA-256（十六进制）。空值与空值哈希相同。"""
    return hashlib.sha256(norm(value).encode('utf-8')).hexdigest()


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

def has_table(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='workflow_field_provenance'").fetchone() is not None
    except sqlite3.Error:
        return False


def load_article(conn: sqlite3.Connection, report_id: str):
    """文章行（缺失返回 None）；只取八列。"""
    return conn.execute(
        'SELECT zotero_key,item_type,title,authors,journal,year,doi,abstract,url '
        'FROM articles WHERE zotero_key=?', (report_id,)).fetchone()


_ARTICLE_COLUMNS = ('zotero_key',) + FIELDS


def field_value(article, field: str):
    """文章行的原始列值（``sqlite3.Row``、dict 或裸元组均可）。"""
    if article is None:
        return None
    if hasattr(article, 'keys') or isinstance(article, dict):
        try:
            return article[field]
        except (KeyError, IndexError):
            return None
    try:
        return article[_ARTICLE_COLUMNS.index(field)]
    except (ValueError, IndexError):
        return None


def record_values(record: dict) -> dict:
    """来源行 ``article_json`` 的八列原值（键缺失按空）。"""
    import json
    try:
        payload = json.loads(record.get('article_json') or '{}')
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return {field: payload.get(field) for field in FIELDS}


def _as_dict(row, names) -> dict:
    """行 → dict；同时兼容 ``sqlite3.Row`` 与裸元组连接（位置映射）。"""
    if hasattr(row, 'keys'):
        return {name: row[name] for name in names}
    return dict(zip(names, row))


def provenance_rows(conn: sqlite3.Connection, record_ids) -> list[dict]:
    """给定来源行的字段来源行（``record_id IN (...)`` 用逐条参数查询，不拼 SQL）。"""
    rows: list[dict] = []
    for record_id in sorted(set(record_ids)):
        for row in conn.execute(
                'SELECT record_id,field,source_id,value_hash,locked,updated_at,'
                'needs_review,rechecked_at,flagged_by FROM workflow_field_provenance '
                'WHERE record_id=?', (record_id,)):
            rows.append(_as_dict(row, ('record_id', 'field', 'source_id', 'value_hash',
                                       'locked', 'updated_at', 'needs_review',
                                       'rechecked_at', 'flagged_by')))
    return rows


def _locked_fields(conn: sqlite3.Connection, record_ids) -> set[str]:
    """幸存来源行里 ``locked = 1`` 的字段集合（判定表第 1 行）。"""
    locked: set[str] = set()
    for record_id in sorted(set(record_ids)):
        for row in conn.execute(
                'SELECT field FROM workflow_field_provenance '
                'WHERE record_id=? AND locked=1', (record_id,)):
            locked.add(row[0])
    return locked


# ---------------------------------------------------------------------------
# 写入（§4.3 / §4.6）
# ---------------------------------------------------------------------------

_UPSERT_ROW = (
    'INSERT INTO workflow_field_provenance(record_id,field,source_id,value_hash,'
    'locked,updated_at,needs_review,rechecked_at,flagged_by) '
    "VALUES(?,?,?,?,0,?,?,?,'') "
    'ON CONFLICT(record_id,field) DO UPDATE SET '
    'source_id=excluded.source_id,value_hash=excluded.value_hash,'
    'updated_at=excluded.updated_at,'
    # 来源确认：原待核 → 置 0 并记 rechecked_at（「是否已重新审核」的写实）；
    # 未待核的行保留原 rechecked_at / flagged_by。
    'needs_review=0,'
    'rechecked_at=CASE WHEN workflow_field_provenance.needs_review=1 '
    'THEN excluded.updated_at ELSE workflow_field_provenance.rechecked_at END,'
    "flagged_by=CASE WHEN workflow_field_provenance.needs_review=1 THEN '' "
    'ELSE workflow_field_provenance.flagged_by END'
)


def _write_row(conn: sqlite3.Connection, record_id: str, field: str, source_id: str,
               digest: str, stamp: str, needs_review: int = 0) -> None:
    conn.execute(_UPSERT_ROW, (record_id, field, source_id or '', digest, stamp,
                               int(needs_review), stamp))


def _insert_flagged_row(conn: sqlite3.Connection, record_id: str, field: str,
                        digest: str, stamp: str, operation_id: str) -> None:
    """``needs_review`` 分支（§4.6）：``source_id = ''``、``flagged_by`` = 操作号。

    不用 UPSERT 的「来源确认」语义：这里要的正是**保留**待核（值未变，来源没
    确认），只把 ``flagged_by`` 换成当前操作号。
    """
    conn.execute(
        'INSERT INTO workflow_field_provenance(record_id,field,source_id,value_hash,'
        'locked,updated_at,needs_review,rechecked_at,flagged_by) '
        "VALUES(?,?,'',?,0,?,1,?,?) "
        'ON CONFLICT(record_id,field) DO UPDATE SET '
        "source_id='',value_hash=excluded.value_hash,updated_at=excluded.updated_at,"
        'needs_review=1,flagged_by=excluded.flagged_by',
        (record_id, field, digest, stamp, stamp, operation_id or ''))


def refresh_provenance(conn: sqlite3.Connection, report_id: str) -> None:
    """§4.3 导入后的来源刷新（与触发它的写入同事务）。

    ``N`` = 报告的发生记录里处置不是 ``withdrawn`` / ``purged`` 的来源行；
    为空则不写。逐字段：``providers`` = 值与当前值（``norm``）相同的来源行；
    非空 → 对 ``N`` 每个来源行写/更新一行（``source_id`` = 实际提供者，非提供
    者取 ``providers`` 里按 id 排序第一个的来源）；为空 → 什么都不写。
    """
    if not report_id or not has_table(conn):
        return
    from coscreen.review_identity import now as _now
    records = live_records(conn, report_id)
    if not records:
        return
    article = load_article(conn, report_id)
    if article is None:
        return
    stamp = _now()
    active = sorted(records, key=lambda item: item['id'])
    values = {item['id']: record_values(item) for item in active}
    for field in FIELDS:
        current = field_value(article, field)
        target = norm(current)
        # 比较一律走 ``norm``：``article_json`` 里的值可能是 int/None，而
        # ``articles`` 列是 TEXT——逐字比较会把 2020(int) 与 '2020'(str) 判成
        # 不同，字段就永远拿不到来源行。
        providers = [item for item in active if norm(values[item['id']][field]) == target]
        if not providers:
            continue
        digest = value_hash(current)
        provider_source = providers[0]['source_id'] or ''
        for item in active:
            source_id = (item['source_id'] or '') if item in providers else provider_source
            _write_row(conn, item['id'], field, source_id, digest, stamp)


def records_for_report(conn: sqlite3.Connection, report_id: str, *,
                       exclude_dispositions=()) -> list[dict]:
    """报告的全部来源行（``assoc(K)``），可按处置排除。

    「记录 → 报告」沿用 ``review_imports.record_target``（与 ``_report_of``
    同一判定）；同一来源记录被多个 occurrence 引用时只保留一条。
    """
    rows = [row for row in occurrence_records(conn, report_id)
            if row['disposition'] not in set(exclude_dispositions or ())]
    seen: dict[str, dict] = {}
    for row in rows:
        seen.setdefault(row['record_id'], {'id': row['record_id'],
                                           'source_id': row['source_id'],
                                           'article_json': row['article_json']})
    return [seen[record_id] for record_id in sorted(seen)]


def occurrence_records(conn: sqlite3.Connection, report_id: str | None = None) -> list[dict]:
    """occurrence × 来源行的投影（``report_id`` 给定则只留该报告）。

    撤回判定需要 occurrence 级的处置（同一来源记录可能被多条 occurrence 引用，
    一条被撤、另一条仍在），所以这里保留 occurrence 维度。
    """
    if not has_table(conn) and not _has_occurrences(conn):
        return []
    # 位置取值（不依赖调用方是否设了 ``row_factory``）：本模块可能被测试或
    # 其它模块用裸 ``sqlite3.connect`` 的连接调用。
    rows = conn.execute(
        'SELECT o.occurrence_id,o.disposition,r.id,r.source_id,r.article_json '
        'FROM workflow_import_occurrences o '
        'JOIN workflow_source_records r ON r.id=o.record_id').fetchall()
    out: list[dict] = []
    for occurrence_id, disposition, record_id, source_id, article_json in rows:
        try:
            key = store.record_target(conn, record_id)[0]
        except (ValueError, KeyError):
            continue
        if report_id is not None and key != report_id:
            continue
        out.append({'occurrence_id': occurrence_id, 'disposition': disposition,
                    'record_id': record_id, 'source_id': source_id or '',
                    'article_json': article_json, 'report_id': key})
    return out


def _has_occurrences(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='workflow_import_occurrences'").fetchone() is not None
    except sqlite3.Error:
        return False


def live_records(conn: sqlite3.Connection, report_id: str) -> list[dict]:
    """报告的来源行中处置不是 ``withdrawn`` / ``purged`` 的那些（= §4.3 的 N）。"""
    return records_for_report(conn, report_id,
                              exclude_dispositions=('withdrawn', 'purged'))


def refresh_for_records(conn: sqlite3.Connection, record_ids) -> list[str]:
    """按来源行刷新它们所属的报告（重复报告只刷一次）；返回报告键列表。"""
    keys: list[str] = []
    for record_id in sorted(set(record_ids)):
        try:
            key = store.record_target(conn, record_id)[0]
        except (ValueError, KeyError):
            continue
        if key and key not in keys:
            keys.append(key)
    for key in keys:
        refresh_provenance(conn, key)
    return keys


def refresh_for_batch(conn: sqlite3.Connection, batch_id: str) -> list[str]:
    """按批次刷新该批所有来源行所属的报告（导入 / 激活收口点用）。"""
    record_ids = [row[0] for row in conn.execute(
        "SELECT DISTINCT r.id FROM workflow_source_records r "
        "JOIN workflow_import_members m ON m.record_id=r.id "
        "WHERE m.batch_id=? AND r.state!='withdrawn'", (batch_id,))]
    return refresh_for_records(conn, record_ids)


def clear_flags(conn: sqlite3.Connection, record_ids, operation_id: str) -> int:
    """清除某次操作写入的待核标记（恢复用）；返回清除行数。"""
    cleared = 0
    for record_id in sorted(set(record_ids)):
        cursor = conn.execute(
            'UPDATE workflow_field_provenance SET needs_review=0,flagged_by=? '
            'WHERE record_id=? AND needs_review=1 AND flagged_by=?',
            ('', record_id, operation_id or ''))
        cleared += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
    return cleared


def apply_recompute(conn: sqlite3.Connection, *, report_id: str, field: str,
                    value, operation_id: str = '') -> int:
    """§4.6 ``recompute``：对幸存来源行写 ``value_hash = h(after)``，不待核。"""
    if field not in FIELDS or not has_table(conn):
        return 0
    from coscreen.review_identity import now as _now
    records = sorted(live_records(conn, report_id), key=lambda item: item['id'])
    if not records:
        return 0
    target = norm(value)
    digest = value_hash(value)
    stamp = _now()
    values = {item['id']: record_values(item) for item in records}
    providers = [item for item in records if norm(values[item['id']][field]) == target]
    provider_source = (providers[0]['source_id'] or '') if providers else ''
    written = 0
    for item in records:
        source_id = (item['source_id'] or '') if item in providers else provider_source
        _write_row(conn, item['id'], field, source_id, digest, stamp)
        written += 1
    # 本次命令自己留下的待核行随重算清除（该字段不再待核）。
    for item in records:
        conn.execute("UPDATE workflow_field_provenance SET needs_review=0,flagged_by='' "
                     'WHERE record_id=? AND field=? AND needs_review=1',
                     (item['id'], field))
    return written


def apply_needs_review(conn: sqlite3.Connection, *, report_id: str, field: str,
                       value, operation_id: str) -> int:
    """§4.6 ``needs_review``：对幸存来源行写待核标记，值不变。"""
    if field not in FIELDS or not has_table(conn):
        return 0
    from coscreen.review_identity import now as _now
    records = sorted(live_records(conn, report_id), key=lambda item: item['id'])
    if not records:
        return 0
    digest = value_hash(value)
    stamp = _now()
    for item in records:
        _insert_flagged_row(conn, item['id'], field, digest, stamp, operation_id)
    return len(records)


def delete_for_records(conn: sqlite3.Connection, record_ids) -> int:
    """永久清理删来源行时同步删字段来源行（不留孤儿）。"""
    if not has_table(conn):
        return 0
    removed = 0
    for record_id in sorted(set(record_ids)):
        cursor = conn.execute('DELETE FROM workflow_field_provenance WHERE record_id=?',
                              (record_id,))
        removed += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
    return removed


#: capabilities 里逐字段待核清单的上限（契约 §2；超出给计数 + 截断标记）。
NEEDS_REVIEW_LIMIT = 200

#: 回执逐字段清单上限（契约 §2）。
RECEIPT_CHANGES_LIMIT = 200

#: 文章列的安全更新语句：逐列一条字面量常量（列名不拼入 SQL，扫描闸门要求）。
_ARTICLE_UPDATE_SQL = {
    'item_type': 'UPDATE articles SET item_type=? WHERE zotero_key=?',
    'title': 'UPDATE articles SET title=? WHERE zotero_key=?',
    'authors': 'UPDATE articles SET authors=? WHERE zotero_key=?',
    'journal': 'UPDATE articles SET journal=? WHERE zotero_key=?',
    'year': 'UPDATE articles SET year=? WHERE zotero_key=?',
    'doi': 'UPDATE articles SET doi=? WHERE zotero_key=?',
    'abstract': 'UPDATE articles SET abstract=? WHERE zotero_key=?',
    'url': 'UPDATE articles SET url=? WHERE zotero_key=?',
}


def set_article_field(conn: sqlite3.Connection, report_id: str, field: str, value) -> bool:
    """把文章某列改成 ``value``（列名只接受八个白名单字段）。"""
    statement = _ARTICLE_UPDATE_SQL.get(field)
    if statement is None or not report_id:
        return False
    cursor = conn.execute(statement, (value, report_id))
    return bool(cursor.rowcount and cursor.rowcount > 0)


def needs_review_summary(conn: sqlite3.Connection) -> dict:
    """capabilities 追加项：待核「报告 × 字段」（去重）与逐字段清单。

    行按来源记录存，报告键经 ``record_target`` 解析后去重；同一报告同一字段
    有多条来源行时只算一条。按 ``(report_id, field)`` 排序，最多
    ``NEEDS_REVIEW_LIMIT`` 条，超出给 ``fields_needs_review_truncated``。
    """
    if not has_table(conn):
        return {'fields_needs_review_count': 0, 'fields_needs_review': [],
                'fields_needs_review_truncated': False}
    rows = conn.execute(
        'SELECT record_id,field,flagged_by FROM workflow_field_provenance '
        'WHERE needs_review=1 ORDER BY record_id,field').fetchall()
    pairs: dict[tuple[str, str], str] = {}
    for record_id, field, flagged_by in rows:
        try:
            key = store.record_target(conn, record_id)[0]
        except (ValueError, KeyError):
            continue
        if not key:
            continue
        pairs.setdefault((key, field), flagged_by or '')
    ordered = sorted(pairs)
    items = [{'report_id': key, 'field': field,
              'flagged_by_operation_id': pairs[(key, field)]}
             for key, field in ordered[:NEEDS_REVIEW_LIMIT]]
    return {'fields_needs_review_count': len(ordered),
            'fields_needs_review': items,
            'fields_needs_review_truncated': len(ordered) > NEEDS_REVIEW_LIMIT}


# ---------------------------------------------------------------------------
# 撤回时的逐字段判定（§4.4）
# ---------------------------------------------------------------------------

def _label(before, after) -> str:
    text = '%s → %s' % ('' if before is None else str(before),
                        '' if after is None else str(after))
    return text[:LABEL_LIMIT]


def plan_report_fields(conn: sqlite3.Connection, *, report_id: str,
                       withdrawing_occurrences, retain_active: bool) -> dict:
    """算一个报告在撤回后的逐字段计划（§4.4 判定表）。

    ``withdrawing_occurrences`` = 本次撤回的 occurrence_id 集合（``W``）；
    ``retain_active`` 为真表示最后一行来源被撤但用户显式保留（情形 A）。
    ``assoc``/``S`` 由本函数按同一口径从库里算，不信任调用方传入的集合。

    返回 ``{'rows': [...], 'counts': {...}, 'effects': [...], 'recompute': [...]}``：
    ``rows`` 只含需要落库的 ``recompute`` / ``needs_review``；``counts`` 是四个
    预览计数；``effects`` 是全部列出项（与 details 同形）。
    """
    counts = {name: 0 for name in
              (EFFECT_RECOMPUTE, EFFECT_KEEP_MANUAL, EFFECT_NEEDS_REVIEW,
               EFFECT_KEEP_NO_SOURCE)}
    result: dict = {'rows': [], 'counts': counts, 'effects': []}
    if not has_table(conn):
        return result
    article = load_article(conn, report_id)
    if article is None:
        return result
    withdrawing = set(withdrawing_occurrences or ())
    if not withdrawing:
        return result
    assoc = occurrence_records(conn, report_id)
    if not assoc:
        return result
    # S = assoc 里既不在 W、处置又不是 withdrawn/purged 的那些（与
    # ``_remaining_reports`` 同义：按 occurrence 处置判定）。
    survivors = [row for row in assoc
                 if row['occurrence_id'] not in withdrawing
                 and row['disposition'] not in ('withdrawn', 'purged')]
    withdrawing_rows = [row for row in assoc if row['occurrence_id'] in withdrawing]
    if retain_active and survivors:
        # 情形 A 只在「最后一行来源被撤」时成立；S 非空说明还有来源，按情形 B。
        retain_active = False
    survivor_ids = {row['record_id'] for row in survivors}
    withdraw_sources = {row['source_id'] for row in withdrawing_rows}
    values = {row['record_id']: record_values(row) for row in assoc}
    # 「P(v)」按来源记录判：同一来源记录的任一 occurrence 命中即算命中。
    record_dispositions: dict[str, set[str]] = {}
    for row in assoc:
        record_dispositions.setdefault(row['record_id'], set()).add(row['disposition'])
    withdrawing_records = {row['record_id'] for row in withdrawing_rows}
    ordered_records = sorted(record_dispositions)
    rows_prov = provenance_rows(conn, ordered_records)
    by_record: dict[str, list[dict]] = {}
    for row in rows_prov:
        by_record.setdefault(row['record_id'], []).append(row)
    locked = _locked_fields(conn, survivor_ids) if survivor_ids else set()
    # 「永不重算」的人工锁定也可能记在被撤来源行上（值只来自被撤来源时唯一
    # 可锁的那一行）。判定表第 1 行只写 ``S``，这里对 `W` 的行同样从严：
    # 任何一行被锁 → 该字段不重算，计入 keep_manual。
    locked_withdrawn = _locked_fields(conn, withdrawing_records) if withdrawing_records else set()

    def _add(field, effect, before, after, action=None):
        counts[effect] += 1
        result['effects'].append({
            'object_kind': 'field', 'object_id': '%s/%s' % (report_id, field),
            'effect': effect, 'label': _label(before, after)})
        if action in ACTIONABLE:
            result['rows'].append({'report_id': report_id, 'field': field,
                                   'before': before, 'after': after,
                                   'action': action})

    for field in FIELDS:
        current = field_value(article, field)
        target = norm(current)
        matched = [record_id for record_id in ordered_records
                   if norm(values[record_id][field]) == target]
        if retain_active:
            # 情形 A（§4.4）：没有可重算的来源，也谈不上「未知」。空字段不列；
            # 由被撤来源提供的非空字段记 keep_no_source（信息项，不写待核）。
            if not target:
                continue
            if any(record_id in withdrawing_records for record_id in matched):
                _add(field, EFFECT_KEEP_NO_SOURCE, current, current)
            continue
        # 情形 B：表格自上而下，命中即止；空值不列（§4.4 表头）。
        if not target:
            continue
        if field in locked or field in locked_withdrawn:
            _add(field, EFFECT_KEEP_MANUAL, current, current)
            continue
        if any(record_id in survivor_ids for record_id in matched):
            continue
        if any(record_id in withdrawing_records for record_id in matched):
            effect, after = _survivor_choice(survivors, values, field)
            _add(field, effect, current, current if after is None else after,
                 action=effect)
            continue
        if matched:
            # 只匹配到早已撤回 / 已清理的来源行（第 6 行）。
            continue
        digest = value_hash(current)
        hashed = [row for record_id in ordered_records
                  for row in by_record.get(record_id, [])
                  if row['field'] == field and row['value_hash'] == digest]
        if hashed:
            if any(row['source_id'] in withdraw_sources for row in hashed):
                effect, after = _survivor_choice(survivors, values, field)
                _add(field, effect, current, current if after is None else after,
                     action=effect)
            continue
        any_rows = [row for record_id in ordered_records
                    for row in by_record.get(record_id, []) if row['field'] == field]
        if any_rows:
            # 第 9 行：来源写过、哈希对不上 → 此后人工修订，保留不重算、不待核。
            _add(field, EFFECT_KEEP_MANUAL, current, current)
            continue
        # 第 10 行：从未留下来源行 → 未知，保留并待核。
        _add(field, EFFECT_NEEDS_REVIEW, current, current,
             action=EFFECT_NEEDS_REVIEW)
    return result


def _survivor_choice(survivors: list[dict], values: dict, field: str) -> tuple[str, object]:
    """§4.4 第 3–5 行的共同尾部：按幸存来源的取值集合 ``D`` 决定结果。"""
    distinct: list = []
    for row in survivors:
        value = values[row['record_id']][field]
        if norm(value) == '':
            continue
        if norm(value) not in [norm(existing) for existing in distinct]:
            distinct.append(value)
    if not distinct:
        return EFFECT_RECOMPUTE, ''
    if len(distinct) == 1:
        return EFFECT_RECOMPUTE, distinct[0]
    return EFFECT_NEEDS_REVIEW, None
