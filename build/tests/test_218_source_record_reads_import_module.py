"""导入模块自己读两份副本的地方走统一入口。

走真实库和产品自己的导入函数（prepare / activate / decide_candidate /
apply_keeper_fill / decide_metadata / import_review_undo）造一个任务：
导三批、候选裁决、补空、改题录采纳、撤销，几十条题目彼此不同、带 DOI 的
记录。然后：

- 主测试：每次激活之后，把「已激活且按文献行现建出来和存着的逐字节相同」
  的列直接改成空串（按列单清，和压缩作业同一口径），同一串读取在清空前后
  逐字节相同：prepare 的返回、proposal 写出的提案行、激活写出去的文献行和
  记录状态、补空后的工作副本、_candidate_merged_members、decide_candidate
  的返回与身份事件、public_record 给出的内容；
- 暂存的记录（还没激活）两列不动，照旧从列里读；
- 导入/裁决路径上「读这两列」的取数走统一入口：大库快速路开着时，pending
  清单不为清单整批取副本，要比对的全文按编号一条一条回读，回读条数跟着
  命中走、不随记录数增长；快速路关着时 pending 的补空整批一次；被合并成员
  一批一次；
- _record_identity_decision 对两列已清空、有文献行的记录取现建内容；确实
  建不出来（没有文献行）才照原来的退路当空；坏行（列里有内容但不是合法
  JSON）照旧当空。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_source_record_copies import (  # noqa: E402
    OTHER_ABSTRACT, SECOND_ABSTRACT, _article, _fillers, _no_title_groups,
    _parsed, _record_id)

from coscreen import db as db_mod  # noqa: E402
from coscreen import import_review_undo as review_undo  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen.models import Article  # noqa: E402
from custom_backend.review_imports_api import ImportRuntime  # noqa: E402

#: 事件表里每次运行都不同的列（编号类），逐字节比较前去掉；时间戳列按 *_at 去掉。
#: 候选签名是成员记录编号的散列，也每次运行都不同。
VOLATILE_KEYS = ('occurrence_id', 'signature')


def norm(value, rid_map, cid_map):
    """记录/候选编号换成稳定占位，其余结构原样保留。"""
    if isinstance(value, dict):
        return {key: norm(item, rid_map, cid_map) for key, item in value.items()
                if key not in VOLATILE_KEYS and not key.endswith('_at')}
    if isinstance(value, (list, tuple)):
        return [norm(item, rid_map, cid_map) for item in value]
    if isinstance(value, str):
        return rid_map.get(value, cid_map.get(value, value))
    return value


def canon(value, rid_map=None, cid_map=None) -> str:
    return json.dumps(norm(value, rid_map or {}, cid_map or {}),
                      ensure_ascii=False, sort_keys=True)


def id_maps(conn) -> tuple[dict, dict]:
    rid_map = {row[0]: 'rec:%s:%s' % (row[1], row[2]) for row in conn.execute(
        'SELECT id,digest,row_index FROM workflow_source_records')}
    # 候选编号按「成员占位集合」起稳定名字（签名里带着每次运行都变的记录编号，不能用）。
    members = {}
    for row in conn.execute('SELECT candidate_id,ref_type,ref_id '
                            'FROM workflow_import_candidate_members'):
        members.setdefault(row[0], []).append(
            rid_map.get(row[2], row[2]) if row[1] == 'record' else row[2])
    cid_map = {cid: 'cand(%s)' % '+'.join(sorted(refs))
               for cid, refs in members.items()}
    return rid_map, cid_map


def blankable_columns(conn) -> dict:
    """按压缩作业的口径：已激活、且现建出来和存着的逐字节相同的列。

    现建走 ``rebuilt_copies``（不看列里存着什么，正是压缩要比的那份）；
    文献行被改过、键被迁过、暂存的记录不在内。
    """
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    result = {}
    rows = list(cursor.execute(store._ALL_COPY_ROWS))
    for row in rows:
        state = cursor.execute('SELECT state FROM workflow_source_records WHERE id=?',
                               (row['id'],)).fetchone()[0]
        if state != 'active':
            continue
        working, original = store.rebuilt_copies(row, row)
        cols = []
        if store.dumps(working) == row['article_json']:
            cols.append('article_json')
        if store.dumps(original) == row['original_json']:
            cols.append('original_json')
        if cols:
            result[row['id']] = cols
    return result


def blank_activated_copies(db: Path) -> int:
    """把可清空的列按列清空，返回清掉的列数。"""
    with closing(workflow.connect(db)) as conn, conn:
        changed = 0
        for rid, cols in blankable_columns(conn).items():
            for column in cols:
                if column == 'article_json':
                    conn.execute("UPDATE workflow_source_records SET article_json='' "
                                 'WHERE id=?', (rid,))
                else:
                    conn.execute("UPDATE workflow_source_records SET original_json='' "
                                 'WHERE id=?', (rid,))
                changed += 1
    return changed


def run_scenario(db: Path, blank: bool, phases: dict | None = None) -> dict:
    """导三批、候选裁决、补空、改题录采纳、撤销，返回每一步的规范化输出。

    ``blank`` 为真时，每次激活之后把可清空的列清空——后面的步骤就在
    「两列已空」的库上跑（压缩以后的世界）。
    """
    def mark(name):
        if phases is not None:
            phases['current'] = name

    db_mod.init_db(str(db))
    store.migrate(db)
    review_undo.migrate(db)
    cap = {}

    def tx(action):
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            return action(conn)

    def pending_count(conn):
        return conn.execute("SELECT COUNT(*) FROM workflow_source_records "
                            "WHERE state!='withdrawn'").fetchone()[0]

    def roles_of(conn):
        locators = (
            ('plain', ('digest-first', 1)),
            ('filled_staged_keeper', ('digest-second-a', 2)),
            ('merged_member', ('digest-second-a', 3)),
            ('fill_source', ('digest-second-a', 4)),
            ('linked_same_key', ('digest-second-b', 1)),
            ('linked_new_member', ('digest-second-b', 2)),
            ('decision_incoming', ('digest-second-b', 3)),
            ('conflict_without_row', ('digest-second-b', 4)),
            ('linked_own_row', ('digest-third', 1)))
        roles = {}
        for role, (digest, row_index) in locators:
            found = conn.execute('SELECT id FROM workflow_source_records '
                                 'WHERE digest=? AND row_index=?', (digest, row_index)).fetchone()
            if found is not None:
                roles[role] = found[0]
        return roles

    def records_snapshot(conn):
        rid_map, cid_map = id_maps(conn)
        rows = {}
        for row in conn.execute('SELECT id,state,outcome,canonical_key,target_record_id,'
                                'staged_key,incoming_key FROM workflow_source_records'):
            rows[rid_map[row[0]]] = {'state': row[1], 'outcome': row[2],
                                     'canonical_key': row[3], 'target': row[4],
                                     'staged_key': row[5], 'incoming_key': row[6]}
        return canon(rows, rid_map, cid_map)

    def step_prepare(batch_id, history_id, files):
        def action(conn):
            cap['pending-%s' % batch_id] = pending_count(conn)
            cap['blanks-%s' % batch_id] = conn.execute(
                "SELECT COUNT(*) FROM workflow_source_records WHERE article_json=''").fetchone()[0]
            plan = store.prepare(conn, files, batch_id=batch_id, history_id=history_id,
                                 owner_id='owner-1', import_type='batch', protected=False,
                                 title_groups=_no_title_groups, progress_callback=None)
            rid_map, cid_map = id_maps(conn)
            cap['plan-%s' % batch_id] = canon(
                {'note': plan['note'], 'fuzzy': plan['fuzzy_candidate_excess'],
                 'awaiting': sorted(rid_map[rid] for rid in plan['awaiting_identity_review_ids']),
                 'new': sorted(rid_map[rid] for rid in plan['new_record_ids'])}, rid_map, cid_map)
            cap['_plan-%s' % batch_id] = plan
            return plan
        return action

    def step_activate(batch_id):
        def action(conn):
            # 夹具导入激活的这一步把激活写空开关临时关着：搭出来的是「两列都有
            # 内容」的老格式库；blank 场景的清列由 blank_step 自己按压缩作业的
            # 口径做，清空前后比较的断言照默认开关跑。
            with mock.patch.object(runtime_switches, 'ACTIVATED_COPIES_NOT_STORED', False):
                summary = store.activate(conn, db, batch_id)
            cap['activate-%s' % batch_id] = canon(
                {'summary': summary, 'records': records_snapshot(conn)}, *id_maps(conn))
            return summary
        return action

    def blank_step():
        if blank:
            cap.setdefault('blanked-columns', 0)
            cap['blanked-columns'] += blank_activated_copies(db)

    mark('prepare-b1')
    first = _parsed('first.ris', 'digest-first', [
        _article(1), _article(2), _article(3), _article(4, journal=''),
        _article(5, abstract=''), _article(7), *_fillers(1000, 6)])
    tx(step_prepare('b1', 'h1', [first]))
    mark('activate-b1')
    tx(step_activate('b1'))
    blank_step()

    mark('prepare-b2')
    second_a = _parsed('second-a.ris', 'digest-second-a', [
        _article(40), _article(61, abstract=''),
        _article(62, title=_article(61).title, year=_article(61).year),
        _article(63, journal='Nature Reviews'), *_fillers(2000, 6)])
    second_b = _parsed('second-b.ris', 'digest-second-b', [
        _article(1), _article(40),
        _article(2, abstract=SECOND_ABSTRACT),
        _article(3, doi='10.9999/another.3',
                 title='A different report that carries the key of the third one'),
        *_fillers(3000, 6)])
    tx(step_prepare('b2', 'h2', [second_a, second_b]))

    mark('merged')
    def decide(conn):
        roles = roles_of(conn)
        keeper = roles['filled_staged_keeper']
        cid = store.add_candidate(conn, {('record', keeper), ('record', roles['merged_member'])},
                                  'title')
        members = store.candidate_row(conn, 'b2', cid)['members']
        merged_members = store._candidate_merged_members(conn, members, keeper)
        rid_map, cid_map = id_maps(conn)
        cap['merged-members'] = canon(merged_members, rid_map, cid_map)
        mark('decide')
        result = store.decide_candidate(conn, 'b2', cid, 'duplicate', 'u1', keeper_key=None,
                                        keeper_record_id=keeper)
        cap['decide-result'] = canon(result, rid_map, cid_map)
        cap['fill-staged-working'] = conn.execute(
            'SELECT article_json FROM workflow_source_records WHERE id=?', (keeper,)).fetchone()[0]
        cap['candidate-status'] = canon(dict(conn.execute(
            'SELECT status,keeper_key,keeper_record_id FROM workflow_import_candidates '
            'WHERE id=?', (cid,)).fetchone()), rid_map, cid_map)
        return roles
    roles = tx(decide)
    keeper_rid = roles['filled_staged_keeper']

    mark('activate-b2')
    tx(step_activate('b2'))
    blank_step()

    mark('fill-active')
    def fill_and_decide(conn):
        rid_map, cid_map = id_maps(conn)
        keeper_key = _article(4).zotero_key
        keeper = dict(conn.execute('SELECT * FROM articles WHERE zotero_key=?',
                                   (keeper_key,)).fetchone())
        source = store.working_copy(conn, roles['fill_source'])
        cid = store.add_candidate(conn, {('active', keeper_key),
                                         ('record', roles['fill_source'])}, 'title')
        filled = store.apply_keeper_fill(
            conn, batch_id='b2', candidate_id=cid, actor='u1', keeper_kind='active',
            keeper_ref=keeper_key, keeper_meta=store.metadata(keeper),
            merged=[{'record_id': roles['fill_source'], 'article': source}])
        cap['fill-active-summary'] = canon(filled, rid_map, cid_map)
        cap['fill-active-row'] = canon(dict(conn.execute(
            'SELECT * FROM articles WHERE zotero_key=?', (keeper_key,)).fetchone()), rid_map, cid_map)
        store.decide_metadata(conn, 'b2', roles['merged_member'], 'keep_existing', 'u1')
        return rid_map, cid_map
    rid_map, cid_map = tx(fill_and_decide)

    mark('undo')
    def adopt_and_undo(conn):
        rid = roles['decision_incoming']
        for attempt in (1, 2):
            before = review_undo.snapshot(conn, 'metadata', rid)
            store.decide_metadata(conn, 'b2', rid, 'accept_incoming', 'u1')
            conn.execute('UPDATE workflow_state SET version=version+1 WHERE singleton=1')
            version = conn.execute('SELECT version FROM workflow_state '
                                   'WHERE singleton=1').fetchone()[0]
            review_undo.remember(conn, 'b2', 'u1', 'metadata', rid, before, version)
            if attempt == 1:
                review_undo.restore(conn, 'b2', 'u1')
        row = conn.execute('SELECT abstract FROM articles WHERE zotero_key=?',
                           (_article(2).zotero_key,)).fetchone()
        text = conn.execute('SELECT article_json FROM workflow_source_records WHERE id=?',
                            (rid,)).fetchone()[0]
        state = conn.execute('SELECT state,outcome,canonical_key FROM workflow_source_records '
                             'WHERE id=?', (rid,)).fetchone()
        cap['undo'] = canon({'adopted_abstract': row[0], 'record_text': text,
                             'state': tuple(state)}, rid_map, cid_map)
    tx(adopt_and_undo)
    mark('activate-b2')
    tx(step_activate('b2'))
    blank_step()

    mark('prepare-b3')
    third = _parsed('third.ris', 'digest-third', [
        _article(7, key='other-db-7', abstract=OTHER_ABSTRACT), *_fillers(4000, 6)])
    tx(step_prepare('b3', 'h3', [third]))
    mark('save-b3')
    def save_third(conn):
        existing = [Article.from_dict(row) for row in store.active_rows(conn)]
        runtime = ImportRuntime(None, None, None, None, None, _no_title_groups, None, None)
        new_ids = cap['_plan-b3']['new_record_ids']
        legacy = runtime.legacy_plan(conn, 'b3', existing, third['articles'], True, new_ids)
        # 导入提交即激活是激活的另一个入口：夹具这一步同样关着激活写空开关。
        with mock.patch.object(runtime_switches, 'ACTIVATED_COPIES_NOT_STORED', False):
            summary = ImportRuntime.initial_save(conn, db, 'b3', legacy)
        store.refresh_statuses(conn)
        from coscreen import review_field_provenance as field_prov
        field_prov.refresh_for_batch(conn, 'b3')
        cap['save-b3'] = canon({'summary': summary}, *id_maps(conn))
    tx(save_third)

    mark('activate-b3')
    def activate_b3(conn):
        store.decide_metadata(conn, 'b3', roles_of(conn)['linked_own_row'], 'keep_existing', 'u1')
        # 夹具的这一下激活同样照老规矩把两列副本留在列里。
        with mock.patch.object(runtime_switches, 'ACTIVATED_COPIES_NOT_STORED', False):
            return store.activate(conn, db, 'b3')
    tx(activate_b3)
    tx(step_activate('b3'))
    blank_step()

    mark('public')
    def final_captures(conn):
        rid_map, cid_map = id_maps(conn)
        cap['articles'] = canon([dict(row) for row in conn.execute(
            'SELECT * FROM articles ORDER BY zotero_key')], rid_map, cid_map)
        cap['records'] = records_snapshot(conn)
        cap['proposals'] = canon([dict(row) for row in conn.execute(
            'SELECT m.* FROM workflow_import_metadata m '
            'JOIN workflow_source_records r ON r.id=m.record_id '
            'ORDER BY r.digest,r.row_index')], rid_map, cid_map)
        cap['events'] = canon([dict(row) for row in conn.execute(
            'SELECT e.action,e.batch_id,e.record_id,e.identity_token,e.peer_record_id,'
            'e.actor_id,e.basis,e.reason_codes,e.conflict_fields '
            'FROM workflow_import_identity_events e '
            'JOIN workflow_source_records r ON r.id=e.record_id '
            'ORDER BY e.batch_id,r.digest,r.row_index,e.identity_token,e.action')],
            rid_map, cid_map)
        # 候选列表、成员、事件都按内容排好序再比（库里的顺序带每次运行都变的编号）。
        candidates = store.candidate_rows(conn, 'b2')
        cap['candidates-b2'] = canon(sorted(
            canon(dict(row, members=sorted(
                row['members'], key=lambda m: canon(m, rid_map, cid_map))), rid_map, cid_map)
            for row in candidates), rid_map, cid_map)
        roles = roles_of(conn)
        publics = {}
        for role in ('plain', 'filled_staged_keeper', 'linked_same_key', 'linked_own_row',
                     'decision_incoming', 'conflict_without_row'):
            rid = roles[role]
            row = conn.execute('SELECT * FROM workflow_source_records WHERE id=?',
                               (rid,)).fetchone()
            record = store.public_record(conn, dict(row))
            record['candidate_statuses'] = sorted(
                record['candidate_statuses'], key=lambda item: canon(item, rid_map, cid_map))
            publics[rid_map[rid]] = canon(record, rid_map, cid_map)
        cap['public-records'] = canon(publics, rid_map, cid_map)
    tx(final_captures)
    return cap


class ImportModuleReads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='rf_slim3_import_reads_')
        cls.stored_cap = run_scenario(cls._db('stored'), blank=False)
        cls.blank_cap = run_scenario(cls._db('blank'), blank=True)
        assert cls.blank_cap['blanked-columns'] > 10, cls.blank_cap.get('blanked-columns')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @classmethod
    def _db(cls, name) -> Path:
        db = Path(cls._tmp.name) / name
        db.mkdir(parents=True, exist_ok=True)
        return db / 'task.db'

    @classmethod
    def _built_db(cls, name) -> Path:
        return Path(cls._tmp.name) / name / 'task.db'

    # -- 主测试：两列清空前后，每一步的输出逐字节相同 -----------------------

    def test_01_step_outputs_are_byte_identical_after_copies_are_blank(self):
        expectations = ('plan-b1', 'activate-b1', 'plan-b2', 'merged-members', 'decide-result',
                        'fill-staged-working', 'candidate-status', 'activate-b2', 'fill-active-summary',
                        'fill-active-row', 'undo', 'plan-b3', 'save-b3', 'activate-b3',
                        'articles', 'records', 'proposals', 'events', 'candidates-b2',
                        'public-records')
        for key in expectations:
            self.assertIn(key, self.stored_cap, key)
            self.assertEqual(self.blank_cap[key], self.stored_cap[key],
                             'output %r changed after the copies were blanked' % key)

    # -- 暂存记录照旧从列里读，两列不被清空 ---------------------------------

    def test_02_staged_records_keep_reading_their_columns(self):
        db = self._built_db('blank')
        with closing(workflow.connect(db)) as conn:
            stored = {row[0]: (row[1], row[2]) for row in conn.execute(
                'SELECT id,article_json,original_json FROM workflow_source_records')}
            states = dict(conn.execute('SELECT id,state FROM workflow_source_records'))
        staged = [rid for rid, state in states.items() if state != 'active']
        self.assertTrue(staged)
        blanked = working = 0
        for rid, (text, original) in stored.items():
            if 'active' == states[rid] and not text:
                blanked += 1
            if states[rid] != 'active':
                self.assertTrue(text, 'staged record %s lost its column' % rid)
                self.assertTrue(original, 'staged record %s lost its column' % rid)
        self.assertGreater(blanked, 10, 'the blank scenario should have blanked copies')
        with closing(workflow.connect(db)) as conn:
            for rid in staged:
                copy = store.working_copy(conn, rid)
                self.assertEqual(store.dumps(copy), stored[rid][0],
                                 'staged record %s must read its stored column' % rid)

    # -- 导入/裁决路径上的取数走统一入口：快速路按命中逐条回读，老路整批一次 --

    def _counted_scenario(self, name, blank, lean):
        """在指定开关状态下跑一遍场景，返回（阶段, 份数）的取数清单和各步输出。"""
        phases = {'current': None}
        calls = []
        real = store.record_copies

        def counting(conn, record_ids=None, **options):
            wanted = None if record_ids is None else (
                [record_ids] if isinstance(record_ids, str) else list(record_ids))
            calls.append((phases['current'], len(wanted) if wanted else -1))
            return real(conn, record_ids, **options)

        store.record_copies = counting
        try:
            with mock.patch.object(runtime_switches, 'IMPORT_PREPARE_LEAN', lean):
                cap = run_scenario(self._db(name), blank=blank, phases=phases)
        finally:
            store.record_copies = real
        return calls, cap

    def test_03_fetches_are_batched_on_import_and_review_paths(self):
        # 快速路关着（整库清单的老路）：pending 的补空整批一次（一条语句带上
        # 全部空列编号），不是每条一次查询。
        calls, cap = self._counted_scenario('count-lean-off', blank=True, lean=False)
        for batch in ('b2', 'b3'):
            blanks = cap['blanks-%s' % batch]
            fills = [size for name, size in calls
                     if name == 'prepare-%s' % batch and size == blanks]
            self.assertEqual(fills, [blanks],
                             'pending copies on %s must come from one batch call' % batch)
            self.assertGreater(blanks, 10, batch)
        # 被合并成员：一批一次。
        merged = [size for name, size in calls if name == 'merged']
        self.assertEqual(merged, [1],
                         'merged member copies must come from one batch call')
        # 两列都存着时（老路）：补空一条语句都不发。
        calls, cap = self._counted_scenario('count-lean-off-stored', blank=False, lean=False)
        for batch in ('b2', 'b3'):
            blanks = cap['blanks-%s' % batch]
            self.assertEqual(blanks, 0, batch)
            self.assertEqual([size for name, size in calls
                              if name == 'prepare-%s' % batch and size == blanks], [],
                             'no copy fetch is expected while every column is stored')
        # 快速路开着（默认）：pending 清单只读判定要用的几列，不为清单整批取
        # 副本；要比对的全文按编号经同一统一入口一条一条回读，回读条数跟着
        # 命中走，不随记录数增长（空列 12 条只回读 4 次、27 条只回读 1 次）。
        calls, cap = self._counted_scenario('count-lean-on', blank=True, lean=True)
        for batch in ('b2', 'b3'):
            blanks = cap['blanks-%s' % batch]
            sizes = [size for name, size in calls if name == 'prepare-%s' % batch]
            self.assertTrue(sizes, batch)
            self.assertNotIn(blanks, sizes,
                             'pending copies on %s must not come from one whole-batch '
                             'call: the pending list itself reads no copies' % batch)
            self.assertEqual(set(sizes), {1},
                             'every full-text read-back on %s must go through the '
                             'shared entry one record at a time' % batch)
            self.assertLess(len(sizes), blanks,
                            'read-backs on %s must follow comparison hits, not the '
                            'record count' % batch)
        merged = [size for name, size in calls if name == 'merged']
        self.assertEqual(merged, [1],
                         'merged member copies must come from one batch call')
        # 两列都存着时快速路同样按命中回读：读的条数不随列存不存变。
        stored_calls, _ = self._counted_scenario('count-lean-on-stored', blank=False, lean=True)
        for batch in ('b2', 'b3'):
            stored_sizes = [size for name, size in stored_calls
                            if name == 'prepare-%s' % batch]
            blank_sizes = [size for name, size in calls
                           if name == 'prepare-%s' % batch]
            self.assertEqual(stored_sizes, blank_sizes,
                             'read-back count on %s must not depend on whether the '
                             'columns are stored' % batch)

    # -- 身份判定：空列现建，建不出来才当空 ----------------------------------

    def test_04_identity_decision_rebuilds_blank_columns_or_falls_back(self):
        tokens = {}
        for name in ('stored', 'blank'):
            db = self._built_db(name)
            with closing(workflow.connect(db)) as conn, conn:
                rid = _record_id(conn, 'digest-first', 1)
                cid = conn.execute('SELECT id FROM workflow_import_candidates '
                                   'LIMIT 1').fetchone()[0]
                conn.execute('DELETE FROM workflow_import_identity_events')
                store._record_identity_decision(conn, 'b2', cid, 'duplicate', 'u1', {rid},
                                                None, None)
                events = [row[0] for row in conn.execute(
                    'SELECT identity_token FROM workflow_import_identity_events '
                    'ORDER BY identity_token')]
                tokens[name] = sorted(token if token is not None else '' for token in events)
        self.assertTrue(tokens['stored'])
        self.assertEqual(tokens['blank'], tokens['stored'],
                         'identity tokens changed after the copies were blanked')
        # 空列又没有文献行可现建：照原来的退路当空（tokens 空 → 一条 token=None 的事件）。
        with closing(workflow.connect(self._built_db('blank'))) as conn, conn:
            rid = _record_id(conn, 'digest-first', 1)
            conn.execute("UPDATE workflow_source_records SET staged_key='slim3-missing', "
                         "canonical_key='slim3-missing' WHERE id=?", (rid,))
            cid = conn.execute('SELECT id FROM workflow_import_candidates LIMIT 1').fetchone()[0]
            conn.execute('DELETE FROM workflow_import_identity_events')
            store._record_identity_decision(conn, 'b2', cid, 'duplicate', 'u1', {rid},
                                            None, None)
            events = [row[0] for row in conn.execute(
                'SELECT identity_token FROM workflow_import_identity_events')]
            self.assertEqual(events, [None])
        # 坏行（列里有内容但不是合法 JSON）：照旧当空，不报错。
        with closing(workflow.connect(self._built_db('blank'))) as conn, conn:
            rid = _record_id(conn, 'digest-first', 1)
            conn.execute("UPDATE workflow_source_records SET article_json='{not json' "
                         'WHERE id=?', (rid,))
            cid = conn.execute('SELECT id FROM workflow_import_candidates LIMIT 1').fetchone()[0]
            conn.execute('DELETE FROM workflow_import_identity_events')
            store._record_identity_decision(conn, 'b2', cid, 'duplicate', 'u1', {rid},
                                            None, None)
            events = [row[0] for row in conn.execute(
                'SELECT identity_token FROM workflow_import_identity_events')]
            self.assertEqual(events, [None])


if __name__ == '__main__':
    unittest.main()
