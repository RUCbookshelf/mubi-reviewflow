"""字段来源和更正读导入记录的两份副本，一律走统一入口。

走真实库（真实的导入流水线、候选裁决、补空、改题录、撤销建任务）。已激活
的记录在压缩以后 ``article_json`` / ``original_json`` 两列是空串，内容要能
按文献行现建回来：

- 字段来源的查询结果（``record_values``、投影、待核清单）和更正命令的清点、
  恢复、拆分取数，在两列清空前后逐字节相同；
- 投影里列有内容的记录原样保留文本，一个字节不动；空串的列由
  ``build_projection`` 按入口现建，下游照旧解析；
- ``record_values`` 遇到空串或缺失的载荷文本要报错，不悄悄当成八个空字段；
- 暂存的记录（还没激活）照旧从列里读，两列不被清空。

现建出来和存着的不同的记录（文献行被改过、键被迁过）按压缩作业的口径不
清空，两列原样留着。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_source_record_copies import (  # noqa: E402
    _article, _record_id, blank as blank_columns, build_library, stored_columns)

from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_field_provenance as field_prov  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402

#: 有两份来源记录、字段计划最丰富的两个报告（导入两次的同一篇文献、
#: 链到同一篇的两个文件各一条）。
REPORT_ONE = _article(1).zotero_key
REPORT_FORTY = _article(40).zotero_key

#: 拆分取数的样本：一条两列会被清空的、一条文献行被改过而保留两列的、
#: 一条暂存的。
SPLIT_SAMPLES = (("digest-first", 1), ("digest-first", 2), ("digest-second-b", 4))

#: 回执里每次运行都会变的字段（操作号、时间戳、幂等键），逐字节比较前去掉。
VOLATILE_KEYS = ('operation_id', 'restore_of_operation_id', 'idempotency_key',
                 'request_sha256')


def scrub(value):
    """去掉回执里每次运行都不同的字段，其余结构原样保留。"""
    if isinstance(value, dict):
        return {key: scrub(item) for key, item in value.items()
                if key not in VOLATILE_KEYS and not key.endswith('_at')}
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value


def canon(value) -> str:
    """逐字节比较用的规范序列化。"""
    return json.dumps(scrub(value), ensure_ascii=False, sort_keys=True, indent=1)


def rebuildable_ids(conn, stored: dict) -> tuple[list, list]:
    """按压缩作业的口径把记录分成「两列可清空」和「保留两列」两组。

    只有已激活、且按文献行现建出来的两份都和存着的逐字节相同的记录才可
    清空；现建走 ``rebuilt_copies``（不看列里存着什么，正是压缩要比的那份）。
    其余（文献行被改过、键被迁过、暂存的）原样保留。
    """
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    rows = {row['id']: row for row in cursor.execute(store._ALL_COPY_ROWS)}
    rebuildable, kept = [], []
    for rid in sorted(stored):
        state = cursor.execute('SELECT state FROM workflow_source_records WHERE id=?',
                               (rid,)).fetchone()[0]
        working, original = store.rebuilt_copies(rows[rid], rows[rid])
        same = (state == 'active'
                and store.dumps(working) == stored[rid]['article_json']
                and store.dumps(original) == stored[rid]['original_json'])
        (rebuildable if same else kept).append(rid)
    return rebuildable, kept


def report_one_command(conn) -> dict:
    """撤空 REPORT_ONE 的全部来源行（字段计划走情形 B，不保留激活报告）。"""
    occurrence_ids = [row[0] for row in conn.execute(
        'SELECT o.occurrence_id FROM workflow_import_occurrences o '
        'JOIN workflow_source_records r ON r.id=o.record_id '
        'WHERE r.canonical_key=? ORDER BY o.occurrence_id', (REPORT_ONE,))]
    return {'kind': 'withdraw', 'scope': {'occurrence_ids': occurrence_ids},
            'reason': {'code': 'wrong_source'},
            'options': {'count_disposition': 'import_error_outside_scope'}}


def split_sample_ids(conn) -> list:
    return [_record_id(conn, digest, row) for digest, row in SPLIT_SAMPLES]


class SourceRecordReads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        golden = Path(cls._tmp.name) / 'golden' / 'task.db'
        golden.parent.mkdir()
        cls.roles = build_library(golden)
        cls.golden = golden
        with closing(workflow.connect(golden, read_only=True)) as conn:
            cls.stored = stored_columns(conn)
            with conn:
                cls.rebuildable, cls.kept = rebuildable_ids(conn, cls.stored)
        assert len(cls.rebuildable) >= 10, cls.rebuildable
        assert any(cls.roles[role] in cls.kept for role in
                   ('changed_by_decision', 'linked_new_member', 'conflict_without_row'))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def scenario_db(self, blank: bool) -> Path:
        """金样库的一份可写副本；``blank`` 为真时把可清空的记录两列改成空串。"""
        name = 'blanked' if blank else 'stored'
        db = Path(self._tmp.name) / (name + str(self.id().rsplit('.', 1)[-1])) / 'task.db'
        db.parent.mkdir()
        shutil.copyfile(self.golden, db)
        if blank:
            with closing(workflow.connect(db)) as conn, conn:
                blank_columns(conn, self.rebuildable)
        return db

    def read_only_capture(self, db: Path) -> dict:
        """不改库的读取面：投影、字段值、待核清单、撤回预览、拆分取数。"""
        task_dir = db.parent
        with closing(workflow.connect(db, read_only=True)) as conn:
            projection = field_prov.build_projection(conn)
            capture = {
                'record_values': {rid: field_prov.record_values(projection.records[rid])
                                  for rid in sorted(projection.records)},
                'records_for_report_one': projection.records_for(REPORT_ONE),
                'live_records_report_forty': projection.live_records(REPORT_FORTY),
                'needs_review': field_prov.needs_review_summary(conn),
                'withdraw_preview': corrections.plan(
                    conn, report_one_command(conn), task_dir=task_dir,
                    history_path=task_dir / 'correction-history.jsonl'),
                'split_payloads': {
                    rid: corrections._split_payload(
                        conn, {'record_id': rid, 'occurrence_id': 'occ-x'})
                    for rid in split_sample_ids(conn)},
            }
        return capture

    def test_query_outputs_are_byte_identical_after_copies_are_blank(self):
        before = canon(self.read_only_capture(self.scenario_db(blank=False)))
        after = canon(self.read_only_capture(self.scenario_db(blank=True)))
        self.assertEqual(before, after)

    def test_correction_counts_and_restore_are_byte_identical_after_blank(self):
        captures = {}
        for blank in (False, True):
            db = self.scenario_db(blank)
            task_dir = db.parent
            with closing(workflow.connect(db)) as conn, conn:
                conn.execute('BEGIN IMMEDIATE')
                report_one = [self.roles['plain'], self.roles['linked_same_key']]
                refreshed = field_prov.refresh_for_records(conn, report_one)
                projection = field_prov.build_projection(conn)
                provenance = projection.get_provenance(
                    conn, sorted(set(report_one) | {self.roles['merged_member']}))
                title = conn.execute('SELECT title FROM articles WHERE zotero_key=?',
                                     (REPORT_FORTY,)).fetchone()[0]
                rewritten = field_prov.apply_recompute(
                    conn, report_id=REPORT_FORTY, field='title', value=title)
                plan_data = corrections.plan(
                    conn, report_one_command(conn), task_dir=task_dir,
                    history_path=task_dir / 'correction-history.jsonl')
                operation_id, withdraw_receipt = corrections.execute(
                    conn, report_one_command(conn), plan_data, task_id='task-1',
                    actor_id='u1', owner_db=str(db),
                    history_path=task_dir / 'correction-history.jsonl',
                    idempotency_key='idem-withdraw', request_sha256='0' * 64,
                    context='unit-test')
                restore_command = {'kind': 'restore',
                                   'scope': {'operation_id': operation_id},
                                   'options': {}}
                restore_plan = corrections.plan(
                    conn, restore_command, task_dir=task_dir,
                    history_path=task_dir / 'correction-history.jsonl')
                _, restore_receipt = corrections.execute(
                    conn, restore_command, restore_plan, task_id='task-1',
                    actor_id='u1', owner_db=str(db),
                    history_path=task_dir / 'correction-history.jsonl',
                    idempotency_key='idem-restore', request_sha256='0' * 64,
                    context='unit-test')
                captures[blank] = canon({
                    'refreshed_reports': refreshed,
                    'provenance_rows': provenance,
                    'recomputed_rows': rewritten,
                    'withdraw_plan': plan_data,
                    'withdraw_receipt': withdraw_receipt,
                    'restore_plan': restore_plan,
                    'restore_receipt': restore_receipt,
                })
        self.assertEqual(captures[False], captures[True])

    def test_split_payload_serves_the_stored_values_after_blank(self):
        db = self.scenario_db(blank=True)
        with closing(workflow.connect(db, read_only=True)) as conn:
            for rid in split_sample_ids(conn):
                payload = corrections._split_payload(
                    conn, {'record_id': rid, 'occurrence_id': 'occ-x'})
                self.assertEqual(
                    store.dumps(payload),
                    self.stored[rid]['article_json'],
                    'split payload for %s diverges from the stored column' % rid)

    def test_record_values_refuses_a_blank_or_missing_payload(self):
        with self.assertRaises(ValueError):
            field_prov.record_values({'id': 'r1', 'article_json': ''})
        with self.assertRaises(ValueError):
            field_prov.record_values({'id': 'r1'})
        payload = json.loads(self.stored[self.roles['plain']]['article_json'])
        values = field_prov.record_values(
            {'id': 'r1', 'article_json': self.stored[self.roles['plain']]['article_json']})
        self.assertEqual(values, {field: payload.get(field)
                                  for field in field_prov.FIELDS})

    def test_staged_records_keep_reading_their_columns(self):
        db = self.scenario_db(blank=True)
        with closing(workflow.connect(db, read_only=True)) as conn:
            states = dict(conn.execute(
                'SELECT id,state FROM workflow_source_records'))
            staged = [rid for rid, state in states.items() if state != 'active']
            self.assertTrue(staged)
            stored = stored_columns(conn)
            for rid in staged:
                self.assertTrue(stored[rid]['article_json'],
                                'staged record %s lost its column' % rid)
            projection = field_prov.build_projection(conn)
            for rid in staged:
                self.assertEqual(
                    field_prov.record_values(projection.records[rid]),
                    {field: json.loads(stored[rid]['article_json']).get(field)
                     for field in field_prov.FIELDS})

    def test_projection_keeps_stored_text_byte_for_byte(self):
        db = self.scenario_db(blank=False)
        with closing(workflow.connect(db)) as conn, conn:
            before = stored_columns(conn)
            projection = field_prov.build_projection(conn)
            after = stored_columns(conn)
            self.assertEqual(before, after)
            for rid in self.kept:
                self.assertEqual(projection.records[rid]['article_json'],
                                 before[rid]['article_json'])
            blanked = self.rebuildable[0]
            conn.executemany(
                "UPDATE workflow_source_records SET original_json='', article_json='' "
                'WHERE id=?', [(rid,) for rid in self.rebuildable])
            projection = field_prov.build_projection(conn)
            self.assertEqual(projection.records[blanked]['article_json'],
                             before[blanked]['article_json'])
            for rid in self.kept:
                self.assertEqual(projection.records[rid]['article_json'],
                                 before[rid]['article_json'])


if __name__ == '__main__':
    unittest.main()
