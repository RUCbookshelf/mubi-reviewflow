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

#: 四种结果（回执 ``field_changes`` 四类全列，D1-82 §4.5）。
EFFECTS = (EFFECT_RECOMPUTE, EFFECT_KEEP_MANUAL, EFFECT_NEEDS_REVIEW,
           EFFECT_KEEP_NO_SOURCE)

#: 只有这两种会改写库（重算文章列 / 写待核标记）；恢复只对 ``recompute``
#: 回写前值，``needs_review`` 只清标记，``keep_*`` 只是信息。
WRITE_EFFECTS = (EFFECT_RECOMPUTE, EFFECT_NEEDS_REVIEW)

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
    """``workflow_field_provenance`` 是否存在（同一连接上只查一次）。"""
    cached = getattr(conn, '_rf_field_prov_table', None)
    if cached is not None:
        return cached
    try:
        present = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='workflow_field_provenance'").fetchone() is not None
    except sqlite3.Error:
        return False
    try:
        conn._rf_field_prov_table = present
    except AttributeError:      # 只读连接/自定义连接不支持挂属性
        pass
    return present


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
    """来源行 ``article_json`` 的八列原值（键缺失按空）。

    这里的 ``article_json`` 文本由投影负责备好（``build_projection`` 把空串
    的列换成按文献行现建的文本），所以空串或解不开的文本一律报错，不悄悄
    当成「八个字段都是空」。
    """
    import json
    text = record.get('article_json')
    if not text:
        raise ValueError('Source record %r carries no stored article_json '
                         'payload.' % (record.get('id'),))
    payload = json.loads(text)
    if not isinstance(payload, dict):
        payload = {}
    return {field: payload.get(field) for field in FIELDS}


def _as_dict(row, names) -> dict:
    """行 → dict；同时兼容 ``sqlite3.Row`` 与裸元组连接（位置映射）。"""
    if hasattr(row, 'keys'):
        return {name: row[name] for name in names}
    return dict(zip(names, row))


#: 来源记录行的列名（投影用；位置读取与 ``sqlite3.Row`` 都可）。
_RECORD_COLUMNS = ('id', 'canonical_key', 'target_record_id', 'source_id',
                   'article_json')

#: 文章行的列名（投影用）。
_ARTICLE_ROW_COLUMNS = ('zotero_key',) + FIELDS


class Projection:
    """一次事务内的「occurrence × 来源行 → 报告」投影（F1 / 整改 R1）。

    旧实现每次按报告（甚至按字段）把**全库** occurrence × 来源行读出来、
    逐行调 ``store.record_target``，再在 Python 里过滤——导入几千条时是
    「报告数 × 全库行数」的二次方。这里改成**每个命令只装配一次**：

    * 来源记录、文章的重复指向、occurrence、字段来源行各只读一条 SELECT；
    * ``record_target`` / ``canonical`` 的解析语义在 Python 里复刻，**每个来源
      记录只解析一次**并缓存（``_resolved``）；
    * 按报告键建索引（``occurrences_by_report``），过滤不再扫全库。

    投影是只读快照：写入路径必须重新装配（``refresh_for_*`` 在每个命令里各建
    一次），不要在同一个投影上做跨命令的判断。
    """

    __slots__ = ('records', '_dups', 'occurrences_by_report', 'articles',
                 '_resolved', '_canonical', '_provenance', '_locked')

    def __init__(self, records: dict, dups: dict, occurrences: list, articles: dict):
        self.records = records
        self._dups = dups
        self.articles = articles
        self._resolved: dict[str, str | None] = {}
        self._canonical: dict[str, str | None] = {}
        self._provenance: dict[str, list[dict]] = {}
        self._locked: dict[str, set[str]] = {}
        self.occurrences_by_report: dict[str, list[dict]] = {}
        for occurrence_id, disposition, record_id in occurrences:
            key = self.resolve(record_id)
            if not key:
                continue
            row = self.records.get(record_id)
            if row is None:
                continue
            self.occurrences_by_report.setdefault(key, []).append({
                'occurrence_id': occurrence_id, 'disposition': disposition,
                'record_id': record_id, 'source_id': row['source_id'] or '',
                'article_json': row['article_json'], 'report_id': key})

    # -- 身份解析（与 record_target / canonical 逐位同义，但零查询） --------
    def _canonical_of(self, key: str) -> str | None:
        if key in self._canonical:
            return self._canonical[key]
        seen: set[str] = set()
        original = key
        result: str | None = None
        while key not in seen:
            seen.add(key)
            if key not in self._dups:
                # ``canonical`` 遇到不存在的文章会抛错（调用方按不可解析处理）。
                result = None
                break
            nxt = self._dups[key]
            if nxt is None:
                result = key
                break
            key = nxt
        self._canonical[original] = result
        return result

    def resolve(self, record_id: str) -> str | None:
        """来源记录 → 报告键（``record_target`` 的链式解析，各记录只算一次）。"""
        if record_id in self._resolved:
            return self._resolved[record_id]
        seen: set[str] = set()
        rid = record_id
        result: str | None = None
        while rid not in seen:
            seen.add(rid)
            row = self.records.get(rid)
            if row is None:
                result = None
                break
            if row['canonical_key']:
                result = self._canonical_of(row['canonical_key'])
                break
            if not row['target_record_id']:
                result = None
                break
            rid = row['target_record_id']
        self._resolved[record_id] = result
        return result

    # -- 查询 ------------------------------------------------------------
    def report_rows(self, report_id: str) -> list[dict]:
        """报告的 occurrence 行（含 ``report_id``），按 occurrence id 稳定排序。"""
        rows = self.occurrences_by_report.get(report_id) or []
        return sorted(rows, key=lambda item: item['occurrence_id'])

    def records_for(self, report_id: str, *, exclude_dispositions=()) -> list[dict]:
        """报告的来源行（``assoc(K)``，按 ``record_id`` 去重），可按处置排除。"""
        excluded = set(exclude_dispositions or ())
        seen: dict[str, dict] = {}
        for row in self.report_rows(report_id):
            if row['disposition'] in excluded:
                continue
            seen.setdefault(row['record_id'], {
                'id': row['record_id'], 'source_id': row['source_id'],
                'article_json': row['article_json']})
        return [seen[record_id] for record_id in sorted(seen)]

    def live_records(self, report_id: str) -> list[dict]:
        """处置不是 ``withdrawn`` / ``purged`` 的来源行（= §4.3 的 ``N``）。"""
        return self.records_for(report_id,
                                exclude_dispositions=('withdrawn', 'purged'))

    def article(self, report_id: str) -> dict | None:
        return self.articles.get(report_id)

    def get_provenance(self, conn, record_ids) -> list[dict]:
        """给定来源行的字段来源行（每个投影只读一次，结果按记录缓存）。"""
        rows: list[dict] = []
        for record_id in sorted(set(record_ids)):
            if record_id not in self._provenance:
                self._provenance[record_id] = [
                    _as_dict(row, ('record_id', 'field', 'source_id', 'value_hash',
                                   'locked', 'updated_at', 'needs_review',
                                   'rechecked_at', 'flagged_by'))
                    for row in conn.execute(
                        'SELECT record_id,field,source_id,value_hash,locked,updated_at,'
                        'needs_review,rechecked_at,flagged_by '
                        'FROM workflow_field_provenance WHERE record_id=?',
                        (record_id,))]
            rows.extend(self._provenance[record_id])
        return rows

    def locked_fields(self, conn, record_ids) -> set[str]:
        """这些来源行里 ``locked = 1`` 的字段集合（判定表第 1 行）。"""
        locked: set[str] = set()
        for record_id in sorted(set(record_ids)):
            if record_id not in self._locked:
                self._locked[record_id] = {
                    row[0] for row in conn.execute(
                        'SELECT field FROM workflow_field_provenance '
                        'WHERE record_id=? AND locked=1', (record_id,))}
            locked |= self._locked[record_id]
        return locked


#: 投影装配用到的三条字面量 SQL（不拼接）。
_PROJECTION_RECORDS_SQL = (
    'SELECT id,canonical_key,target_record_id,source_id,article_json '
    'FROM workflow_source_records')
_PROJECTION_DUPS_SQL = 'SELECT zotero_key,is_duplicate_of FROM articles'
_PROJECTION_ARTICLES_SQL = (
    'SELECT zotero_key,item_type,title,authors,journal,year,doi,abstract,url '
    'FROM articles')
_PROJECTION_OCCURRENCES_SQL = (
    'SELECT occurrence_id,disposition,record_id FROM workflow_import_occurrences')


#: 现建空串副本时一批取的记录编号数（入口一条语句取一批）。
_COPY_FILL_BATCH = 1000


def _fill_blank_payloads(conn: sqlite3.Connection, records: dict) -> None:
    """把投影里空串的 ``article_json`` 换成入口按文献行现建的文本。

    已激活的记录在两列清空以后（压缩过、或新导入按新写法落盘）列里不再存
    内容；投影照旧存文本，下游的读法不变。列里有内容的原样保留，一个字节
    不动；列是空串又没有文献行的记录让入口报 ``CopiesNotStored``，不悄悄
    当成空内容。投影是每条命令现装配的只读快照，不跨命令留存，文献行改了
    下一条命令自然取到新值。
    """
    blank = [record_id for record_id, row in records.items()
             if not row['article_json']]
    for start in range(0, len(blank), _COPY_FILL_BATCH):
        chunk = blank[start:start + _COPY_FILL_BATCH]
        for record_id, copies in store.record_copies(conn, chunk).items():
            records[record_id]['article_json'] = store.dumps(copies['article_json'])


def build_projection(conn: sqlite3.Connection) -> Projection:
    """装配一次投影：来源记录 / 重复指向 / occurrence / 文章各读一条 SELECT。"""
    records = {row[0]: _as_dict(row, _RECORD_COLUMNS)
               for row in conn.execute(_PROJECTION_RECORDS_SQL)}
    _fill_blank_payloads(conn, records)
    dups = {row[0]: row[1] for row in conn.execute(_PROJECTION_DUPS_SQL)}
    articles = {row[0]: _as_dict(row, _ARTICLE_ROW_COLUMNS)
                for row in conn.execute(_PROJECTION_ARTICLES_SQL)}
    occurrences: list = []
    if _has_occurrences(conn):
        occurrences = conn.execute(_PROJECTION_OCCURRENCES_SQL).fetchall()
    return Projection(records, dups, occurrences, articles)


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


def _write_rows(conn: sqlite3.Connection, rows) -> None:
    """批量 upsert（同一条字面量 SQL）；导入几千条时把逐行往返压成一次。"""
    if rows:
        conn.executemany(_UPSERT_ROW, rows)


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


def refresh_provenance(conn: sqlite3.Connection, report_id: str,
                       *, projection: Projection | None = None) -> None:
    """§4.3 导入后的来源刷新（与触发它的写入同事务）。

    ``N`` = 报告的发生记录里处置不是 ``withdrawn`` / ``purged`` 的来源行；
    为空则不写。逐字段：``providers`` = 值与当前值（``norm``）相同的来源行；
    非空 → 对 ``N`` 每个来源行写/更新一行（``source_id`` = 实际提供者，非提供
    者取 ``providers`` 里按 id 排序第一个的来源）；为空 → 什么都不写。
    """
    if not report_id or not has_table(conn):
        return
    from coscreen.review_identity import now as _now
    projection = projection or build_projection(conn)
    records = projection.live_records(report_id)
    if not records:
        return
    article = projection.article(report_id)
    if article is None:
        return
    stamp = _now()
    # 同一页投影里，同一来源行的「记录 → 报告」只解析一次（投影内缓存）。
    active = sorted(records, key=lambda item: item['id'])
    values = {item['id']: record_values(item) for item in active}
    batch: list[tuple] = []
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
        provider_ids = {item['id'] for item in providers}
        for item in active:
            source_id = (item['source_id'] or '') if item['id'] in provider_ids \
                else provider_source
            batch.append((item['id'], field, source_id, digest, stamp, 0, stamp))
    _write_rows(conn, batch)


def _has_occurrences(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='workflow_import_occurrences'").fetchone() is not None
    except sqlite3.Error:
        return False


def refresh_for_records(conn: sqlite3.Connection, record_ids) -> list[str]:
    """按来源行刷新它们所属的报告（重复报告只刷一次）；返回报告键列表。

    整批只装配**一次**投影；``record_target`` 的解析在投影内按记录缓存。
    """
    projection = build_projection(conn)
    keys: set[str] = set()
    for record_id in sorted(set(record_ids)):
        key = projection.resolve(record_id)
        if key:
            keys.add(key)
    for key in sorted(keys):
        refresh_provenance(conn, key, projection=projection)
    return sorted(keys)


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
                    value, operation_id: str = '',
                    projection: Projection | None = None) -> int:
    """§4.6 ``recompute``：对幸存来源行写 ``value_hash = h(after)``，不待核。"""
    if field not in FIELDS or not has_table(conn):
        return 0
    from coscreen.review_identity import now as _now
    projection = projection or build_projection(conn)
    records = sorted(projection.live_records(report_id), key=lambda item: item['id'])
    if not records:
        return 0
    target = norm(value)
    digest = value_hash(value)
    stamp = _now()
    values = {item['id']: record_values(item) for item in records}
    providers = [item for item in records if norm(values[item['id']][field]) == target]
    provider_source = (providers[0]['source_id'] or '') if providers else ''
    provider_ids = {item['id'] for item in providers}
    written = 0
    for item in records:
        source_id = (item['source_id'] or '') if item['id'] in provider_ids \
            else provider_source
        _write_row(conn, item['id'], field, source_id, digest, stamp)
        written += 1
    # 本次命令自己留下的待核行随重算清除（该字段不再待核）。
    for item in records:
        conn.execute("UPDATE workflow_field_provenance SET needs_review=0,flagged_by='' "
                     'WHERE record_id=? AND field=? AND needs_review=1',
                     (item['id'], field))
    return written


def apply_needs_review(conn: sqlite3.Connection, *, report_id: str, field: str,
                       value, operation_id: str,
                       projection: Projection | None = None) -> int:
    """§4.6 ``needs_review``：对幸存来源行写待核标记，值不变。"""
    if field not in FIELDS or not has_table(conn):
        return 0
    from coscreen.review_identity import now as _now
    projection = projection or build_projection(conn)
    records = sorted(projection.live_records(report_id), key=lambda item: item['id'])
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
    # 改题录之前先把引用这一行的记录的两份副本按改之前的值存回空白列
    # （列里有内容的不重写）；写回失败就让本次改动原地失败。
    from coscreen import source_record_storeback
    source_record_storeback.store_back_article_copies(conn, [report_id])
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
    # 投影只用来把来源记录解析成报告键（每个记录一次），不再逐行扫全库。
    projection = build_projection(conn)
    pairs: dict[tuple[str, str], str] = {}
    for record_id, field, flagged_by in rows:
        key = projection.resolve(record_id)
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
                       withdrawing_occurrences, retain_active: bool,
                       projection: Projection | None = None) -> dict:
    """算一个报告在撤回后的逐字段计划（§4.4 判定表）。

    ``withdrawing_occurrences`` = 本次撤回的 occurrence_id 集合（``W``）；
    ``retain_active`` 为真表示最后一行来源被撤但用户显式保留（情形 A）。
    ``assoc``/``S`` 由本函数按同一口径从库里算，不信任调用方传入的集合。
    ``projection`` 由调用方按**命令级**装配并复用（F1 / 整改 R1）：一个撤回
    命令无论涉及多少报告，都只读一遍全库投影。

    返回 ``{'rows': [...], 'counts': {...}, 'effects': [...]}``：``rows`` 含该
    报告**全部列出**的字段行（四种 ``action``，各带 ``before``/``after``，与
    D1-82 §4.5 的回执 ``field_changes`` 同形）；``counts`` 是四个预览计数；
    ``effects`` 与 ``rows`` 同集合但只有展示用的 ``object_kind``/``effect``。
    """
    counts = {name: 0 for name in
              (EFFECT_RECOMPUTE, EFFECT_KEEP_MANUAL, EFFECT_NEEDS_REVIEW,
               EFFECT_KEEP_NO_SOURCE)}
    result: dict = {'rows': [], 'counts': counts, 'effects': []}
    if not has_table(conn):
        return result
    projection = projection or build_projection(conn)
    article = projection.article(report_id)
    if article is None:
        return result
    withdrawing = set(withdrawing_occurrences or ())
    if not withdrawing:
        return result
    assoc = projection.report_rows(report_id)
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
    rows_prov = projection.get_provenance(conn, ordered_records)
    by_record: dict[str, list[dict]] = {}
    for row in rows_prov:
        by_record.setdefault(row['record_id'], []).append(row)
    locked = projection.locked_fields(conn, survivor_ids) if survivor_ids else set()
    # 「永不重算」的人工锁定也可能记在被撤来源行上（值只来自被撤来源时唯一
    # 可锁的那一行）。判定表第 1 行只写 ``S``，这里对 `W` 的行同样从严：
    # 任何一行被锁 → 该字段不重算，计入 keep_manual。
    locked_withdrawn = (projection.locked_fields(conn, withdrawing_records)
                        if withdrawing_records else set())

    def _add(field, effect, before, after):
        counts[effect] += 1
        result['effects'].append({
            'object_kind': 'field', 'object_id': '%s/%s' % (report_id, field),
            'effect': effect, 'label': _label(before, after)})
        result['rows'].append({'report_id': report_id, 'field': field,
                               'before': before, 'after': after,
                               'action': effect})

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
            # 幸存来源确认当前值：不列出（§4.4 第 2 行）。
            continue
        if any(record_id in withdrawing_records for record_id in matched):
            effect, after = _survivor_choice(survivors, values, field)
            _add(field, effect, current, current if after is None else after)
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
                _add(field, effect, current, current if after is None else after)
            continue
        any_rows = [row for record_id in ordered_records
                    for row in by_record.get(record_id, []) if row['field'] == field]
        if any_rows:
            # 第 9 行：来源写过、哈希对不上 → 此后人工修订，保留不重算、不待核。
            _add(field, EFFECT_KEEP_MANUAL, current, current)
            continue
        # 第 10 行：从未留下来源行 → 未知，保留并待核。
        _add(field, EFFECT_NEEDS_REVIEW, current, current)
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
