# -*- coding: utf-8 -*-
"""团队任务读「成员的票」和「规范记录」时少查几次的回归（读取结果必须不变）。

- 成员的票（coscreen.team_vote_ledger.vote_snapshot_keys_on）：过去一次全局校验
  之后，每个要查的条目各执行一条语句。现在请求的键装成一个 JSON 数组参数，
  json_each 在外层、票表在内层，一条语句取回全部请求键的票面和 revision
  （开关 VOTES_IN_ONE_STATEMENT）。开关关闭时照旧逐条读，语句和原来逐字相同。
- 规范记录（custom_backend.team_screening_runtime.TeamReadScope.keyed_canonical_keys）：
  过去一次请求里同一批键会被读好几次。现在同一个 scope 里同一批键只读一次，
  再要就直接给上一次的结果（开关 CANONICAL_KEYS_ONCE_PER_SCOPE）。按属主库
  连接和键域记住，不跨 scope、不跨连接；读失败不记。

本文件钉住：
- 一条语句读和逐条读，对随机键域逐项相同（连 rows、issues 里字典的键序都比）。
  比的另一方是本文件里照抄的改动前读法（原来的语句、原来的判定顺序），所以
  两种读法都是和「改动之前」比，不是自己和自己比。键域里有：命中的票、没有
  票行的、有票缺 revision 行的、存储类型坏的、UTF-8 坏的、同一键多行的、空键域、
  重复出现的键、两个阶段；
- 一条语句读的参数里只有请求键，没请求的键不出现在任何语句里；票表的坏行
  （没请求的）不影响这次读取；
- 同一键在票表里有多行时，一条语句读取到的是逐条读 fetchone() 取到的那一行；
- 开关开：一次调用只有一条取票语句、一次全局校验；开关关：回到逐条读，每个
  请求键一条语句，语句原文和参数同改动之前；
- 错误类型不变：编程错误最先透传，账本坏了照旧报结构化错误并且不读票，借用
  连接的合同（只出现 SELECT、不动事务和 row_factory、不关连接、不留连接引用）；
- 规范记录：同一键域第二次不再读库，不同键域照常读，不同 scope、不同连接、
  不同库各读各的，读失败不被记住，开关关闭时每次都读。

没有覆盖的（够不着，不伪造）：「revision 非法」这一支。全局校验要求 revisions
表保持规范结构，它的 CHECK 挡住了坏的 revision 值，所以全局校验通过时这一支
不会出现。
"""

from __future__ import annotations

import gc
import importlib
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from coscreen import db as dbm  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import team_vote_ledger as ledger  # noqa: E402
from custom_backend import team_screening_runtime as tsr  # noqa: E402
from custom_backend.team_keyed_domain import canonical_item_rows_on  # noqa: E402

STAGE1, STAGE2 = "stage1", "stage2"
STAGES = (STAGE1, STAGE2)
TABLES = {STAGE1: "decisions", STAGE2: "stage2_decisions"}
TS1 = "2026-12-01T08:00:00+00:00"
TS2 = "2026-12-02T09:30:00+00:00"


def switch_votes(value):
    return mock.patch.object(runtime_switches, "VOTES_IN_ONE_STATEMENT", value)


def switch_canonical(value):
    return mock.patch.object(
        runtime_switches, "CANONICAL_KEYS_ONCE_PER_SCOPE", value)


#: 改动之前每个请求键一条的读票语句，原文照抄。
REFERENCE_ROW_SQL = (
    "SELECT typeof(d.zotero_key) AS key_type,"
    " CAST(d.zotero_key AS BLOB) AS key_bytes,"
    " typeof(d.decision) AS decision_type,"
    " CAST(d.decision AS BLOB) AS decision_bytes,"
    " typeof(d.exclusion_reason) AS exclusion_type,"
    " CAST(d.exclusion_reason AS BLOB) AS exclusion_bytes,"
    " typeof(d.notes) AS notes_type,"
    " CAST(d.notes AS BLOB) AS notes_bytes,"
    " typeof(d.tags) AS tags_type,"
    " CAST(d.tags AS BLOB) AS tags_bytes,"
    " typeof(d.screened_at) AS screened_type,"
    " CAST(d.screened_at AS BLOB) AS screened_bytes,"
    " typeof(d.updated_at) AS updated_type,"
    " CAST(d.updated_at AS BLOB) AS updated_bytes,"
    " r.revision AS revision "
    "FROM {table} d LEFT JOIN team_vote_revisions r "
    "ON r.stage=? AND r.item_key=d.zotero_key "
    "WHERE d.zotero_key=?"
)

#: 全局校验里扫 revisions 表的那条语句；一次调用只应出现一次。
CHECK_SCAN_SQL = "SELECT stage, revision FROM team_vote_revisions"

ROW_FIELDS = ("zotero_key", "decision", "exclusion_reason", "notes", "tags",
              "screened_at", "updated_at", "revision")


# ---------------------------------------------------------------------------
# 成员库夹具
# ---------------------------------------------------------------------------

def vote_row(key, decision="include", **overrides):
    row = {"zotero_key": key, "decision": decision, "exclusion_reason": "",
           "notes": "", "tags": "", "screened_at": TS1, "updated_at": TS1}
    row.update(overrides)
    return row


def raw_connection(path):
    conn = sqlite3.connect(str(path), timeout=15)
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def insert_votes(conn, stage, rows):
    for row in rows:
        conn.execute(
            "INSERT INTO %s (zotero_key, decision, exclusion_reason, notes,"
            " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
            % TABLES[stage],
            (row["zotero_key"], row["decision"], row["exclusion_reason"],
             row["notes"], row["tags"], row["screened_at"], row["updated_at"]))


def insert_decision_rows(conn, rows):
    conn.executemany(
        "INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
        " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def make_library(path, *, votes1=(), votes2=(), articles=()):
    """真实库结构（init_db，账本随建表装好），票直接写入，触发器照常记账。"""
    dbm.init_db(path)
    conn = raw_connection(path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        for key in articles:
            conn.execute(
                "INSERT OR IGNORE INTO articles"
                " (zotero_key, title, is_duplicate_of, import_order)"
                " VALUES (?, ?, NULL, ?)", (key, "title-" + key, None))
        insert_votes(conn, STAGE1, votes1)
        insert_votes(conn, STAGE2, votes2)
        conn.commit()
    finally:
        conn.close()
    return path


def damage(path, statements):
    """裸连接直接改库（外键关着），用来做各种坏行。"""
    conn = raw_connection(path)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        for statement, params in statements:
            conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()
    return path


def drop_revision_row(path, stage, key):
    """有票缺 revision 行：删掉这个键的 ledger 行，同时把 advances 等额减回去，
    全局校验（守恒）照样通过。"""
    conn = raw_connection(path)
    try:
        revision = conn.execute(
            "SELECT revision FROM team_vote_revisions WHERE stage=? AND item_key=?",
            (stage, key)).fetchone()[0]
        advances = conn.execute(
            "SELECT advances FROM team_vote_revision_meta").fetchone()[0]
        assert advances >= revision, "夹具前提：advances 不够减"
        conn.execute(
            "DELETE FROM team_vote_revisions WHERE stage=? AND item_key=?",
            (stage, key))
        conn.execute(
            "UPDATE team_vote_revision_meta SET advances=advances-?", (revision,))
        conn.commit()
    finally:
        conn.close()
    return path


NULLABLE_DDL = (
    "CREATE TABLE decisions(\n"
    "  zotero_key TEXT PRIMARY KEY REFERENCES articles(zotero_key),\n"
    "  decision TEXT, exclusion_reason TEXT,\n"
    "  notes TEXT, tags TEXT,\n"
    "  screened_at TEXT, updated_at TEXT)")
NO_KEY_DDL = (
    "CREATE TABLE decisions(\n"
    "  zotero_key TEXT REFERENCES articles(zotero_key),\n"
    "  decision TEXT, exclusion_reason TEXT,\n"
    "  notes TEXT, tags TEXT,\n"
    "  screened_at TEXT, updated_at TEXT)")


def rebuild_decisions(path, ddl):
    """把 decisions 换成另一份建表语句：行照搬（保持原先后），触发器和索引按
    原文重建，账本不动。"""
    conn = raw_connection(path)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        kept = [row[0] for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name='decisions'"
            " AND sql IS NOT NULL AND type IN ('trigger', 'index')"
            " ORDER BY name")]
        rows = conn.execute(
            "SELECT zotero_key, decision, exclusion_reason, notes, tags,"
            " screened_at, updated_at FROM decisions").fetchall()
        conn.execute("DROP TABLE decisions")
        conn.execute(ddl)
        insert_decision_rows(conn, rows)
        for statement in kept:
            conn.execute(statement)
        conn.commit()
    finally:
        conn.close()
    return path


BLOB = b"\x00\xff\xee"
BAD_TEXT = b"\xff\x8c\xbaD"
BAD_KEY = b"\x80\x81"

#: 各种能写进键的字符：一条语句读要经 JSON 来回一趟，逐条读不经。
ODD_KEYS = (
    'quote"key', "back\\slash", "brack[et]", "brace{1}", "comma,key", "colon:ly",
    "emoji\U0001F600", "中文键", "tab\tkey", "newline\nkey", "single'quote",
    "percent%key", "digits123", " padded ", "zero\u200bwidth", "e\u0301",
    "sep\u2028here", "\u00e9t\u00e9", "nl\r\n")
HEALTHY = tuple("H%02d" % index for index in range(24))
BLOB_KEYS = tuple("B%d" % index for index in range(1, 7))
BAD_TEXT_KEYS = ("U1", "U2", "U3")
MISSING_STAGE1 = ("M1", "M2", "MB")
MISSING_STAGE2 = ("X1", "XB")
NEVER_PRESENT = ("GHOST", "NOPE-1")

MIXED_ROWS = {STAGE1: HEALTHY + ODD_KEYS + ("N1", "N2", "X1", "XB"),
              STAGE2: ("S1", "S2", "M1")}
MIXED_MISSING = {STAGE1: MISSING_STAGE1, STAGE2: MISSING_STAGE2}
MIXED_UNREADABLE = {STAGE1: BLOB_KEYS + BAD_TEXT_KEYS, STAGE2: ()}
MIXED_ABSENT = {
    STAGE1: ("T1", "KB", "A1", "A2", "S1", "S2") + NEVER_PRESENT,
    STAGE2: HEALTHY + ODD_KEYS + ("T1", "KB", "A1", "A2", "N1", "N2", "M2", "MB")
            + BLOB_KEYS + BAD_TEXT_KEYS + NEVER_PRESENT,
}
MIXED_UNIVERSE = tuple(sorted(
    set(MIXED_ROWS[STAGE1] + MIXED_ROWS[STAGE2] + MIXED_MISSING[STAGE1]
        + MIXED_MISSING[STAGE2] + MIXED_UNREADABLE[STAGE1]
        + MIXED_ABSENT[STAGE1] + MIXED_ABSENT[STAGE2])))


def build_mixed_library(path):
    """什么情况都有一点的一个成员库：命中、空值、墓碑、各种坏行、缺行。"""
    damaged = ("T1", "KB") + BLOB_KEYS + BAD_TEXT_KEYS + MISSING_STAGE1 \
        + MISSING_STAGE2
    make_library(
        path, articles=HEALTHY + ODD_KEYS + damaged + ("N1", "N2", "A1", "A2", "S1", "S2"),
        votes1=[vote_row(key, decision=("include", "exclude", "maybe")[index % 3],
                         exclusion_reason="" if index % 2 else "原因 %d" % index,
                         notes="" if index % 3 else "备注 %d\n第二行" % index,
                         tags="" if index % 4 else "tag-%d,标签" % index)
                for index, key in enumerate(HEALTHY)]
        + [vote_row(key, notes="odd-" + key) for key in ODD_KEYS]
        + [vote_row(key) for key in damaged],
        votes2=[vote_row(key, "exclude", notes="stage2-" + key, updated_at=TS2)
                for key in ("S1", "S2", "M1") + MISSING_STAGE2])
    rebuild_decisions(path, NULLABLE_DDL)
    damage(path, [
        ("INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
         " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         ("N1", None, None, None, None, None, None)),
        ("INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
         " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         ("N2", "include", "er-N2", None, "t-N2", None, None)),
        ("DELETE FROM decisions WHERE zotero_key='T1'", ()),
        ("UPDATE decisions SET notes=? WHERE zotero_key='B1'", (BLOB,)),
        ("UPDATE decisions SET decision=? WHERE zotero_key='B2'", (BLOB,)),
        ("UPDATE decisions SET exclusion_reason=? WHERE zotero_key='B3'", (BLOB,)),
        ("UPDATE decisions SET tags=? WHERE zotero_key='B4'", (BLOB,)),
        ("UPDATE decisions SET screened_at=? WHERE zotero_key='B5'", (BLOB,)),
        ("UPDATE decisions SET updated_at=? WHERE zotero_key='B6'", (BLOB,)),
        ("UPDATE decisions SET notes=CAST(? AS TEXT) WHERE zotero_key='U1'",
         (BAD_TEXT,)),
        ("UPDATE decisions SET decision=CAST(? AS TEXT) WHERE zotero_key='U2'",
         (BAD_TEXT,)),
        ("UPDATE decisions SET updated_at=CAST(? AS TEXT) WHERE zotero_key='U3'",
         (BAD_TEXT,)),
        ("UPDATE decisions SET notes=? WHERE zotero_key='MB'", (BLOB,)),
        ("UPDATE stage2_decisions SET tags=? WHERE zotero_key='XB'", (BLOB,)),
        ("UPDATE decisions SET zotero_key=? WHERE zotero_key='KB'", (BAD_KEY,)),
    ])
    for key in MISSING_STAGE1:
        drop_revision_row(path, STAGE1, key)
    for key in MISSING_STAGE2:
        drop_revision_row(path, STAGE2, key)
    return path


def build_duplicate_library(path):
    """坏库：decisions 没有主键约束，同一个键有多行。"""
    singles = tuple("D%d" % index for index in range(8))
    dupes = ("DUP1", "DUP2", "DUP3", "中文重复", 'quote"dup')
    make_library(path, articles=singles + dupes + ("A1",),
                 votes1=[vote_row(key, notes="单行") for key in singles]
                 + [vote_row(key, notes="第 1 行", decision="include")
                    for key in dupes])
    rebuild_decisions(path, NO_KEY_DDL)
    damage(path, [
        ("INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
         " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         (key, "exclude", "", "第 2 行", "", TS1, TS2))
        for key in dupes] + [
        ("INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
         " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         ("DUP1", "maybe", "", "第 3 行", "", TS2, TS2))])
    return path


def build_rich_library(path):
    """票面内容各种各样、账本完好：用来和改动前就有的 vote_snapshot 逐字段比。"""
    keys = HEALTHY[:6] + ODD_KEYS[:12]
    make_library(
        path, articles=keys + ("NULLS", "NONEDEC"),
        votes1=[vote_row(key, decision=("include", "exclude", "maybe")[index % 3],
                         exclusion_reason="" if index % 2 else '原因 "引号" \\ ' + key,
                         notes="备注\n第二行 \U0001F600" if index % 3 else "",
                         tags="a,b,标签" if index % 4 == 0 else "",
                         updated_at=TS2 if index % 2 else TS1)
                for index, key in enumerate(keys)])
    rebuild_decisions(path, NULLABLE_DDL)
    damage(path, [
        ("INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
         " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         ("NULLS", "include", None, None, None, None, None)),
        ("INSERT INTO decisions(zotero_key, decision, exclusion_reason, notes,"
         " tags, screened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         ("NONEDEC", None, "er", "n", "t", TS1, TS1))])
    return path


# ---------------------------------------------------------------------------
# 观察用的连接
# ---------------------------------------------------------------------------

class CursorRecord:
    """一次 execute 的观察记录：只记事实，不引用 cursor，也不引用连接。"""

    def __init__(self, sql, parameters):
        self.sql = sql
        self.parameters = parameters
        self.fetched = 0
        self.exhausted = False
        self.fetchone_called = False
        self.closed = False


class WatchedCursor:
    """cursor 代理：把取了多少行、有没有取完、有没有关记到一条记录上。"""

    def __init__(self, cursor, record):
        self._cursor = cursor
        self.record = record

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def fetchone(self):
        row = self._cursor.fetchone()
        self.record.fetchone_called = True
        self.record.fetched += row is not None
        self.record.exhausted = self.record.exhausted or row is None
        return row

    def fetchall(self):
        rows = self._cursor.fetchall()
        self.record.fetched += len(rows)
        self.record.exhausted = True
        return rows

    def fetchmany(self, size=-1):
        rows = self._cursor.fetchmany(size)
        self.record.fetched += len(rows)
        self.record.exhausted = self.record.exhausted or not rows
        return rows

    def close(self):
        self._cursor.close()
        self.record.closed = True


class Probe(sqlite3.Connection):
    """原生连接子类（借用合同认真实子类）：记下执行过的语句和参数、trace 展开
    后的语句，数 commit/rollback/close。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.traced = []
        self.calls = []
        self.cursors = []
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0
        self.set_trace_callback(self.traced.append)

    def execute(self, sql, parameters=()):
        record = CursorRecord(sql, tuple(parameters))
        self.cursors.append(record)
        self.calls.append((sql, record.parameters))
        return WatchedCursor(super().execute(sql, parameters), record)

    def commit(self):
        self.commits += 1
        return super().commit()

    def rollback(self):
        self.rollbacks += 1
        return super().rollback()

    def close(self):
        self.closes += 1
        return super().close()


def borrowed(path, *, begin="BEGIN"):
    """借用形态的连接：Row 工厂、活动事务。用完由调用方关闭。开事务的那条
    语句不算在被观察的语句里。"""
    conn = sqlite3.connect(str(path), timeout=15, factory=Probe)
    conn.row_factory = sqlite3.Row
    conn.execute(begin)
    conn.calls.clear()
    conn.traced.clear()
    return conn


def release(conn):
    try:
        conn.close()
    except sqlite3.Error:
        pass


def vote_reads(probe, start):
    """start 之后执行的票表读取：(语句原文, 参数)。"""
    found = []
    for sql, params in probe.calls[start:]:
        spaced = sql.replace("(", " ").replace(")", " ")
        if any(" %s " % table in spaced for table in TABLES.values()):
            found.append((sql, params))
    return found


def first_keyword(statement):
    return statement.strip().split(None, 1)[0].upper() if statement.strip() else ""


# ---------------------------------------------------------------------------
# 改动之前的读法（照抄），用来比
# ---------------------------------------------------------------------------

def reference_snapshot(conn, stage, keys):
    """改动之前的按键读：一次全局校验，然后每个请求键一条语句、取第一行。"""
    keys = ledger._normalize_keyed_item_keys(keys)
    ledger._require_borrowed_ledger_connection(conn, api="reference")
    checked = ledger._state_checked(conn)
    rows, absent, issues = {}, [], {}
    for key in keys:
        cursor = conn.execute(REFERENCE_ROW_SQL.format(table=TABLES[stage]),
                              (stage, key))
        try:
            raw = cursor.fetchone()
        finally:
            cursor.close()
        if raw is None:
            absent.append(key)
            continue
        revision = raw["revision"]
        if revision is None:
            issues[key] = ledger.KeyedVoteIssue("row_missing", "票行缺对应 ledger 行")
            continue
        if not isinstance(revision, int) or isinstance(revision, bool) \
                or revision < 1:
            issues[key] = ledger.KeyedVoteIssue(
                "unreadable", "revision 非法: %r" % (revision,))
            continue
        try:
            row_key = ledger._decode_vote_text(
                raw["key_type"], raw["key_bytes"], "zotero_key")
            if row_key != key:
                raise ValueError("zotero_key 解码后与请求键不一致")
            decision = ledger._decode_vote_text(
                raw["decision_type"], raw["decision_bytes"], "decision")
            exclusion_reason = ledger._decode_vote_text(
                raw["exclusion_type"], raw["exclusion_bytes"], "exclusion_reason")
            notes = ledger._decode_vote_text(
                raw["notes_type"], raw["notes_bytes"], "notes")
            tags = ledger._decode_vote_text(
                raw["tags_type"], raw["tags_bytes"], "tags")
            screened_at = ledger._decode_vote_text(
                raw["screened_type"], raw["screened_bytes"], "screened_at")
            updated_at = ledger._decode_vote_text(
                raw["updated_type"], raw["updated_bytes"], "updated_at")
        except ValueError as exc:
            issues[key] = ledger.KeyedVoteIssue("unreadable", str(exc))
            continue
        rows[key] = {
            "zotero_key": row_key, "decision": decision,
            "exclusion_reason": exclusion_reason or "", "notes": notes or "",
            "tags": tags or "", "screened_at": screened_at,
            "updated_at": updated_at, "revision": int(revision)}
    return ledger.KeyedVoteSnapshot(
        stage=stage, library_id=checked.library_id, requested_keys=keys,
        rows=rows, absent_keys=tuple(absent), issues=issues)


def snapshot_items(snapshot):
    """把快照摊平：rows、issues 里字典的键序和每行字段的顺序都参与比较。"""
    return (snapshot.stage, snapshot.library_id, snapshot.requested_keys,
            [(key, list(snapshot.rows[key].items())) for key in snapshot.rows],
            snapshot.absent_keys,
            [(key, snapshot.issues[key]) for key in snapshot.issues])


def assert_domain_holds(test, snapshot, keys):
    """每个请求键恰好落在三格之一；absent 保持请求顺序。"""
    wanted = ledger._normalize_keyed_item_keys(keys)
    test.assertEqual(snapshot.requested_keys, wanted)
    rows, absent, issues = (set(snapshot.rows), set(snapshot.absent_keys),
                            set(snapshot.issues))
    test.assertTrue(rows.isdisjoint(issues))
    test.assertTrue(rows.isdisjoint(absent))
    test.assertTrue(absent.isdisjoint(issues))
    test.assertEqual(rows | absent | issues, set(wanted))
    test.assertEqual(snapshot.absent_keys,
                     tuple(key for key in wanted if key in absent))


def random_domain(seed, universe):
    rng = random.Random(seed)
    return tuple(rng.choice(universe) for _ in range(rng.randint(1, 70)))


# ===========================================================================
# 成员的票
# ===========================================================================

class VoteReadsBase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory(prefix="rf-vote-reads-")
        cls.addClassCleanup(holder.cleanup)
        cls.base = Path(holder.name)
        cls.mixed_db = build_mixed_library(cls.base / "mixed.db")
        cls.dupe_db = build_duplicate_library(cls.base / "duplicates.db")
        cls.rich_db = build_rich_library(cls.base / "rich.db")

    def open(self, path):
        conn = borrowed(path)
        self.addCleanup(release, conn)
        return conn

    def read(self, conn, stage, keys, *, enabled=True):
        """开关开着或关着读一次，返回 (快照, 这次执行过的票表读取)。"""
        start = len(conn.calls)
        with switch_votes(enabled):
            snapshot = ledger.vote_snapshot_keys_on(conn, stage, keys)
        return snapshot, vote_reads(conn, start)


class SameAnswerAsBeforeTests(VoteReadsBase):

    def test_random_key_domains_read_the_same_as_before(self):
        for path in (self.mixed_db, self.dupe_db):
            for stage in STAGES:
                before_conn = self.open(path)
                actual = self.open(path)
                try:
                    for seed in range(60):
                        keys = random_domain("%s-%s-%d" % (path.name, stage, seed),
                                             MIXED_UNIVERSE)
                        expected = snapshot_items(
                            reference_snapshot(before_conn, stage, keys))
                        for enabled in (True, False):
                            snapshot, reads = self.read(actual, stage, keys,
                                                       enabled=enabled)
                            label = "%s %s seed=%d switch=%s" % (
                                path.name, stage, seed, enabled)
                            self.assertEqual(snapshot_items(snapshot), expected,
                                             label)
                            self.assertEqual(
                                len(reads), 1 if enabled
                                else len(snapshot.requested_keys), label)
                        assert_domain_holds(self, snapshot, keys)
                finally:
                    release(before_conn)
                    release(actual)

    def test_mixed_library_bucket_by_bucket(self):
        """夹具自检兼钉子：每一类键在两种读法下各归各格，内容和期望的一样。"""
        keys = MIXED_UNIVERSE + ("H00", "GHOST")
        for stage in STAGES:
            for enabled in (True, False):
                with self.subTest(stage=stage, switch=enabled):
                    conn = self.open(self.mixed_db)
                    snapshot, _ = self.read(conn, stage, keys, enabled=enabled)
                    assert_domain_holds(self, snapshot, keys)
                    self.assertEqual(set(snapshot.rows), set(MIXED_ROWS[stage]))
                    self.assertEqual(set(snapshot.issues),
                                     set(MIXED_MISSING[stage])
                                     | set(MIXED_UNREADABLE[stage]))
                    for key in MIXED_MISSING[stage]:
                        self.assertEqual(snapshot.issues[key].reason,
                                         "row_missing", key)
                    for key in MIXED_UNREADABLE[stage]:
                        self.assertEqual(snapshot.issues[key].reason,
                                         "unreadable", key)
                    self.assertEqual(set(snapshot.absent_keys),
                                     set(MIXED_ABSENT[stage]))
                    if stage == STAGE1:
                        self.assertEqual(snapshot.rows["N1"], {
                            "zotero_key": "N1", "decision": None,
                            "exclusion_reason": "", "notes": "", "tags": "",
                            "screened_at": None, "updated_at": None, "revision": 1})
                        self.assertEqual(list(snapshot.rows["N1"]), list(ROW_FIELDS))
                    for key in ODD_KEYS:
                        if key in snapshot.rows:
                            self.assertEqual(snapshot.rows[key]["notes"],
                                             "odd-" + key)
                    for key in snapshot.rows:
                        self.assertEqual(list(snapshot.rows[key]), list(ROW_FIELDS))

    def test_rows_match_the_whole_library_vote_snapshot(self):
        conn = self.open(self.rich_db)
        for stage in STAGES:
            with closing(sqlite3.connect(str(self.rich_db))) as plain:
                library_id, whole = ledger.vote_snapshot(plain, stage)
            for enabled in (True, False):
                with self.subTest(stage=stage, switch=enabled):
                    keys = tuple(whole) + ("GHOST", "A-NOT-HERE")
                    snapshot, _ = self.read(conn, stage, keys, enabled=enabled)
                    self.assertEqual(snapshot.library_id, library_id)
                    self.assertEqual(list(snapshot.rows), list(whole))
                    for key in whole:
                        self.assertEqual(list(snapshot.rows[key].items()),
                                         list(whole[key].items()), key)
                    if stage == STAGE1:
                        self.assertIsNone(snapshot.rows["NONEDEC"]["decision"])
                        self.assertEqual(snapshot.rows["NULLS"]["notes"], "")
                    self.assertEqual(snapshot.absent_keys, ("GHOST", "A-NOT-HERE"))

    def test_empty_and_bad_key_domains_change_nothing(self):
        conn = self.open(self.rich_db)
        for enabled in (True, False):
            for bad in ([], (), "H00", b"H00", [""], ["a\x00b"], [1], ["\ud800"],
                        None, iter([])):
                with self.subTest(switch=enabled, bad=repr(bad)):
                    start = len(conn.calls)
                    with switch_votes(enabled), self.assertRaises(ValueError):
                        ledger.vote_snapshot_keys_on(conn, STAGE1, bad)
                    self.assertEqual(len(conn.calls), start, "坏的键域不发任何语句")
            with self.subTest(switch=enabled):
                start = len(conn.calls)
                with switch_votes(enabled), self.assertRaises(ValueError):
                    ledger.vote_snapshot_keys_on(conn, "stage3", ("H00",))
                self.assertEqual(len(conn.calls), start)

    def test_request_order_and_repeated_keys(self):
        conn = self.open(self.mixed_db)
        keys = ("S2", "M1", "H03", "M1", "A1", "H03", "GHOST", "B1", "S2", "X1")
        for enabled in (True, False):
            with self.subTest(switch=enabled):
                snapshot, _ = self.read(conn, STAGE1, keys, enabled=enabled)
                self.assertEqual(list(snapshot.rows), ["H03", "X1"])
                self.assertEqual(snapshot.absent_keys, ("S2", "A1", "GHOST"))
                self.assertEqual(list(snapshot.issues), ["M1", "B1"])

    def test_both_stages_read_their_own_table(self):
        conn = self.open(self.mixed_db)
        keys = ("S1", "X1", "H00", "M1")
        for enabled in (True, False):
            with self.subTest(switch=enabled):
                first, _ = self.read(conn, STAGE1, keys, enabled=enabled)
                second, _ = self.read(conn, STAGE2, keys, enabled=enabled)
                self.assertEqual(first.stage, STAGE1)
                self.assertEqual(second.stage, STAGE2)
                self.assertEqual(set(first.rows), {"X1", "H00"})
                self.assertEqual(set(second.rows), {"S1", "M1"})
                self.assertEqual(second.rows["S1"]["notes"], "stage2-S1")
                self.assertEqual(second.rows["S1"]["revision"], 1)
                # M1 在另一个阶段有 revision 行：读这一阶段时不能拿错。
                self.assertEqual(first.issues["M1"].reason, "row_missing")
                self.assertEqual(second.issues["X1"].reason, "row_missing")


class OnlyRequestedKeysAreReadTests(VoteReadsBase):

    def test_one_call_reads_the_votes_with_one_statement(self):
        conn = self.open(self.mixed_db)
        pool = HEALTHY + ("A1",)
        for count in (1, 2, 200, 201, 450):
            with self.subTest(keys=count):
                keys = tuple(pool[index % len(pool)] for index in range(count))
                snapshot, reads = self.read(conn, STAGE1, keys, enabled=True)
                self.assertEqual(len(reads), 1, "开关开：一次调用只有一条取票语句")
                sql, params = reads[0]
                self.assertIn("json_each(?)", sql)
                self.assertEqual(json.loads(params[0]), list(snapshot.requested_keys),
                                 "参数里正好是请求键（按请求顺序、已去重）")
                self.assertEqual(params[1:], (STAGE1,))
                self.assertEqual(set(snapshot.rows) | set(snapshot.absent_keys),
                                 set(snapshot.requested_keys))
                self.assertEqual(snapshot.issues, {})

    def test_unrequested_keys_never_appear_in_any_statement(self):
        conn = self.open(self.mixed_db)
        keys = ("H00", "A1", "M1", "GHOST")
        start, traced_from = len(conn.calls), len(conn.traced)
        with switch_votes(True):
            snapshot = ledger.vote_snapshot_keys_on(conn, STAGE1, keys)
        self.assertEqual(set(snapshot.rows), {"H00"})
        self.assertEqual(snapshot.issues["M1"].reason, "row_missing")
        reads = vote_reads(conn, start)
        self.assertEqual(len(reads), 1)
        self.assertEqual(json.loads(reads[0][1][0]), list(keys))
        window = conn.traced[traced_from:]
        self.assertGreaterEqual(len(window), 4)
        for statement in window:
            for key in set(MIXED_UNIVERSE) - set(keys):
                self.assertNotIn(json.dumps(key)[1:-1], statement,
                                 "没请求的键不得出现在任何语句里: %r" % key)

    def test_bad_rows_of_unrequested_keys_do_not_touch_the_answer(self):
        conn = self.open(self.mixed_db)
        keys = ("H00", "H05", "A2")
        snapshot, _ = self.read(conn, STAGE1, keys, enabled=True)
        self.assertEqual(set(snapshot.rows), {"H00", "H05"})
        self.assertEqual(snapshot.issues, {})
        self.assertEqual(snapshot.absent_keys, ("A2",))
        # 对照：这些坏行确实在库里，请求它们时读得到。
        paired, _ = self.read(conn, STAGE1, ("B1", "U2", "MB", "N1"), enabled=True)
        self.assertEqual({key: issue.reason for key, issue in paired.issues.items()},
                         {"B1": "unreadable", "U2": "unreadable",
                          "MB": "row_missing"})
        self.assertIn("N1", paired.rows)

    def test_global_check_runs_exactly_once_per_call(self):
        conn = self.open(self.mixed_db)
        for enabled in (True, False):
            with self.subTest(switch=enabled):
                traced_from = len(conn.traced)
                self.read(conn, STAGE1, ("H00", "M1", "A1", "H01"), enabled=enabled)
                self.assertEqual(conn.traced[traced_from:].count(CHECK_SCAN_SQL), 1,
                                 "一次调用恰好一次全局校验")

    def test_statement_shape_is_the_original_when_the_switch_is_off(self):
        conn = self.open(self.mixed_db)
        keys = ("H02", "A1", "M2", "GHOST", "H00")
        snapshot, reads = self.read(conn, STAGE1, keys, enabled=False)
        self.assertEqual(len(reads), len(keys))
        self.assertEqual([sql for sql, _ in reads],
                         [REFERENCE_ROW_SQL.format(table="decisions")] * len(keys))
        self.assertEqual([params for _, params in reads],
                         [(STAGE1, key) for key in keys])
        second, reads2 = self.read(conn, STAGE2, ("S1", "H00"), enabled=False)
        self.assertEqual([sql for sql, _ in reads2],
                         [REFERENCE_ROW_SQL.format(table="stage2_decisions")] * 2)
        self.assertEqual([params for _, params in reads2],
                         [(STAGE2, "S1"), (STAGE2, "H00")])
        self.assertEqual(set(snapshot.rows), {"H02", "H00"})
        self.assertEqual(set(second.rows), {"S1"})


class DuplicateRowsTests(VoteReadsBase):

    def test_a_key_with_several_rows_gives_the_row_fetchone_gives(self):
        keys = ("DUP1", "DUP2", "DUP3", "中文重复", 'quote"dup', "D0", "A1")
        conn = self.open(self.dupe_db)
        with closing(sqlite3.connect(str(self.dupe_db))) as plain:
            stored = plain.execute(
                "SELECT zotero_key, COUNT(*) FROM decisions"
                " WHERE zotero_key IN ('DUP1','DUP2','DUP3') GROUP BY zotero_key"
            ).fetchall()
            self.assertEqual({row[0]: row[1] for row in stored},
                             {"DUP1": 3, "DUP2": 2, "DUP3": 2}, "夹具里确实有多行")
            self.assertEqual(plain.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='index'"
                " AND tbl_name='decisions'").fetchone()[0], 0,
                "夹具里 decisions 没有索引：逐条读靠整表扫描")
        for enabled in (True, False):
            with self.subTest(switch=enabled):
                snapshot, reads = self.read(conn, STAGE1, keys, enabled=enabled)
                self.assertEqual(set(snapshot.rows),
                                 {"DUP1", "DUP2", "DUP3", "中文重复", "quote\"dup", "D0"})
                self.assertEqual(snapshot.absent_keys, ("A1",))
                for key in ("DUP1", "DUP2", "DUP3", "中文重复", 'quote"dup'):
                    self.assertEqual(snapshot.rows[key]["notes"], "第 1 行", key)
                    self.assertEqual(snapshot.rows[key]["decision"], "include", key)
                self.assertEqual(snapshot.rows["DUP1"]["revision"], 3)
                self.assertEqual(len(reads), 1 if enabled else len(keys))
                self.assertEqual(snapshot_items(snapshot),
                                 snapshot_items(reference_snapshot(conn, STAGE1, keys)))

    def test_random_domains_on_the_damaged_library_match(self):
        conn = self.open(self.dupe_db)
        universe = ("DUP1", "DUP2", "DUP3", "中文重复", 'quote"dup', "D0", "D7",
                    "A1", "MISSING")
        for seed in range(80):
            keys = random_domain(seed, universe)
            expected = snapshot_items(reference_snapshot(conn, STAGE1, keys))
            for enabled in (True, False):
                snapshot, _ = self.read(conn, STAGE1, keys, enabled=enabled)
                self.assertEqual(snapshot_items(snapshot), expected,
                                 "seed=%d switch=%s" % (seed, enabled))


class ErrorsAndBorrowedConnectionTests(VoteReadsBase):

    def test_connection_contract_and_broken_ledger_raise_as_before(self):
        broken_path = self.base / "broken.db"
        shutil.copyfile(self.rich_db, broken_path)
        damage(broken_path, [("UPDATE team_vote_revision_meta"
                              " SET advances=advances+1", ())])
        closed = borrowed(self.rich_db)
        closed.close()
        idle = sqlite3.connect(str(self.rich_db), timeout=15, factory=Probe)
        idle.row_factory = sqlite3.Row
        no_rows = sqlite3.connect(str(self.rich_db), timeout=15)
        no_rows.execute("BEGIN IMMEDIATE")
        try:
            broken = self.open(broken_path)
            for enabled in (True, False):
                with self.subTest(switch=enabled):
                    with switch_votes(enabled), \
                            self.assertRaises(sqlite3.ProgrammingError) as caught:
                        ledger.vote_snapshot_keys_on(closed, STAGE1, ("H00",))
                    self.assertIs(type(caught.exception), sqlite3.ProgrammingError)
                    with switch_votes(enabled), self.assertRaises(TypeError):
                        ledger.vote_snapshot_keys_on(object(), STAGE1, ("H00",))
                    with switch_votes(enabled), self.assertRaises(TypeError):
                        ledger.vote_snapshot_keys_on(
                            _Disguised(no_rows), STAGE1, ("H00",))
                    with switch_votes(enabled), self.assertRaises(RuntimeError):
                        ledger.vote_snapshot_keys_on(no_rows, STAGE1, ("H00",))
                    self.assertEqual(idle.calls, [], "没活动事务：不发任何语句")
                    with switch_votes(enabled), self.assertRaises(RuntimeError):
                        ledger.vote_snapshot_keys_on(idle, STAGE1, ("H00",))
                    self.assertEqual(idle.calls, [])
                    self.assertFalse(idle.in_transaction, "不得偷开事务")
                    start = len(broken.calls)
                    with switch_votes(enabled), \
                            self.assertRaises(ledger.VoteLedgerUnavailable) as failed:
                        ledger.vote_snapshot_keys_on(broken, STAGE1, ("H00",))
                    self.assertIs(type(failed.exception), ledger.VoteLedgerUnavailable)
                    self.assertEqual(failed.exception.reason, "conservation_mismatch")
                    self.assertEqual(vote_reads(broken, start), [],
                                     "账本坏了：全局校验先拦下，一条取票语句都不发")
        finally:
            no_rows.rollback()
            release(no_rows)
            release(idle)
        with closing(sqlite3.connect(str(self.rich_db))) as plain:
            self.assertEqual(ledger.ledger_state(plain), "installed",
                             "只读的调用没把库弄坏")

    def test_borrowed_connection_is_left_as_it_was(self):
        conn = self.open(self.rich_db)
        keys = ("H00", "GHOST", "quote\"key", "A1")
        for enabled in (True, False):
            with self.subTest(switch=enabled):
                traced_from, cursors_from = len(conn.traced), len(conn.cursors)
                before = sys.getrefcount(conn)
                with switch_votes(enabled):
                    snapshot = ledger.vote_snapshot_keys_on(conn, STAGE1, keys)
                self.assertEqual(sys.getrefcount(conn), before,
                                 "读完不留对连接的引用")
                self.assertTrue(conn.in_transaction, "不得结束调用方事务")
                self.assertIs(conn.row_factory, sqlite3.Row, "不得改 row_factory")
                self.assertEqual((conn.commits, conn.rollbacks, conn.closes),
                                 (0, 0, 0), "不 commit/rollback/close 调用方连接")
                window = conn.traced[traced_from:]
                self.assertGreaterEqual(len(window), 4)
                for statement in window:
                    self.assertEqual(first_keyword(statement), "SELECT",
                                     "只出现 SELECT: %r" % statement[:80])
                vote_cursors = [cursor for cursor in conn.cursors[cursors_from:]
                                if "d.zotero_key" in cursor.sql]
                self.assertEqual(len(vote_cursors), 1 if enabled else len(keys))
                for cursor in vote_cursors:
                    self.assertTrue(cursor.exhausted or cursor.fetchone_called,
                                    "取票的 cursor 必须完整物化")
                    self.assertTrue(cursor.closed, "取票的 cursor 必须关")
                self.assertEqual(set(snapshot.rows), {"H00", "quote\"key"})
        conn.rollback()
        self.assertFalse(conn.in_transaction, "调用方还能照常用这条连接")

    def test_environment_switches_turn_the_reads_back(self):
        conn = self.open(self.rich_db)
        keys = ("H00", "A1", "H01")
        before = runtime_switches.VOTES_IN_ONE_STATEMENT
        for label, env in (
                ("REVIEWFLOW_VOTES_IN_ONE_STATEMENT=off",
                 {"REVIEWFLOW_VOTES_IN_ONE_STATEMENT": "off"}),
                ("REVIEWFLOW_FAST_PATHS=off", {"REVIEWFLOW_FAST_PATHS": "off"})):
            with self.subTest(switch=label):
                try:
                    with mock.patch.dict(os.environ, env):
                        importlib.reload(runtime_switches)
                        self.assertFalse(runtime_switches.VOTES_IN_ONE_STATEMENT)
                        start = len(conn.calls)
                        snapshot = ledger.vote_snapshot_keys_on(conn, STAGE1, keys)
                        self.assertEqual(len(vote_reads(conn, start)), len(keys),
                                         "回到逐条读")
                        self.assertEqual(set(snapshot.rows), {"H00", "H01"})
                finally:
                    importlib.reload(runtime_switches)
                self.assertEqual(runtime_switches.VOTES_IN_ONE_STATEMENT, before)


class _Disguised:
    """把连接包一层、``__class__`` 伪装成 sqlite3.Connection：借用门必须拒绝。"""

    def __init__(self, conn):
        self._conn = conn

    @property
    def __class__(self):
        return sqlite3.Connection

    def __getattr__(self, name):
        return getattr(self._conn, name)


# ===========================================================================
# 规范记录
# ===========================================================================

CANONICAL = tuple("C%03d" % index for index in range(450))
NOT_CANONICAL = ("DUP", "PEND1", "PEND2", "UNK")


def build_owner_library(path):
    """属主库：450 篇规范条目，一篇重复，两篇标题待裁。"""
    dbm.init_db(path)
    conn = raw_connection(path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        rows = [(key, "title " + key, None, index)
                for index, key in enumerate(CANONICAL)]
        rows += [("DUP", "title C000 again", "C000", 900),
                 ("PEND1", "title pending", None, 901),
                 ("PEND2", "title pending", None, 902)]
        conn.executemany(
            "INSERT INTO articles (zotero_key, title, is_duplicate_of, import_order)"
            " VALUES (?, ?, ?, ?)", rows)
        conn.execute(
            "INSERT INTO title_duplicate_reviews(review_id, normalized_title,"
            " status, members_json, created_at, updated_at)"
            " VALUES ('r1', 'title pending', 'pending', '[]', ?, ?)", (TS1, TS1))
        conn.executemany(
            "INSERT INTO title_duplicate_members(review_id, zotero_key,"
            " imported_in_batch) VALUES ('r1', ?, 1)", [("PEND1",), ("PEND2",)])
        conn.commit()
    finally:
        conn.close()
    return path


class CanonicalKeysBase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory(prefix="rf-canonical-keys-")
        cls.addClassCleanup(holder.cleanup)
        cls.base = Path(holder.name)
        cls.owner_db = build_owner_library(cls.base / "owner.db")
        cls.spare_db = build_owner_library(cls.base / "spare.db")
        damage(cls.spare_db, [("DELETE FROM articles WHERE zotero_key='C001'", ())])

    def connection(self, path):
        conn = borrowed(path)
        self.addCleanup(release, conn)
        return conn

    def scope(self, owner_conn, tag, *, owner_path=None):
        """借用形态的 scope：账号库、协作库、属主库三份连接都由调用方持有。"""
        accounts_path = self.base / ("users-%s.db" % tag)
        collab_path = self.base / ("collab-%s.db" % tag)
        for path in (accounts_path, collab_path):
            if not path.exists():
                with closing(sqlite3.connect(str(path))) as setup:
                    setup.execute("CREATE TABLE users (id INTEGER PRIMARY KEY,"
                                  " username TEXT)")
                    setup.commit()
        info = SimpleNamespace(task_id="task-" + tag, dir=self.base)
        connections = {accounts_path: self.connection(accounts_path),
                       collab_path: self.connection(collab_path),
                       owner_path or self.owner_db: owner_conn}
        return tsr.borrowed_team_read_scope(
            info, accounts_path=accounts_path, collab_path=collab_path,
            owner_path=owner_path or self.owner_db, member_paths={},
            connections=connections, missing_members=frozenset())

    def answer_from_library(self, conn, keys):
        """直接问库得到的答案，不经 scope。"""
        rows = canonical_item_rows_on(conn, item_keys=keys)
        return tuple(key for key in keys if key in rows)

    def article_reads(self, conn, start):
        return sum(1 for sql, _ in conn.calls[start:] if "FROM main.articles" in sql)


class CanonicalKeysReadOnceTests(CanonicalKeysBase):

    def setUp(self):
        # 这些用例说的是「同一键域只读一次」开着时的样子；总开关关着跑整套时也要照常验。
        remembering = switch_canonical(True)
        remembering.start()
        self.addCleanup(remembering.stop)

    def test_same_keys_are_read_once_per_scope(self):
        keys = CANONICAL[:120] + NOT_CANONICAL
        conn = self.connection(self.owner_db)
        scope = self.scope(conn, "once")
        start = len(conn.calls)
        first = scope.keyed_canonical_keys(keys)
        self.assertGreater(self.article_reads(conn, start), 0)
        self.assertEqual(first, CANONICAL[:120])
        expected = self.answer_from_library(conn, keys)
        self.assertEqual(first, expected)
        for _ in range(3):
            start = len(conn.calls)
            again = scope.keyed_canonical_keys(keys)
            self.assertEqual(len(conn.calls) - start, 0, "同一键域第二次不再读库")
            self.assertEqual(again, expected)
        # 键相同、顺序不同＝另一个键域：照常读，按这次的请求顺序答。
        reversed_keys = keys[::-1]
        start = len(conn.calls)
        self.assertEqual(scope.keyed_canonical_keys(reversed_keys),
                         CANONICAL[:120][::-1])
        self.assertGreater(self.article_reads(conn, start), 0, "不同键域照常读")
        # 长度相同、键不同也是另一个键域。
        start = len(conn.calls)
        other = CANONICAL[120:240] + NOT_CANONICAL
        self.assertEqual(scope.keyed_canonical_keys(other), CANONICAL[120:240])
        self.assertGreater(self.article_reads(conn, start), 0)
        self.assertEqual(scope.keyed_canonical_keys(keys), expected)

    def test_empty_key_domain_reads_nothing(self):
        conn = self.connection(self.owner_db)
        scope = self.scope(conn, "empty")
        for enabled in (True, False):
            with self.subTest(switch=enabled), switch_canonical(enabled):
                self.assertEqual(scope.keyed_canonical_keys(()), ())
        self.assertEqual(conn.calls, [])

    def test_an_empty_answer_is_remembered(self):
        """一个都不在规范记录里的键域，答案为空；空答案也是记下的，再问不去读库。"""
        conn = self.connection(self.owner_db)
        scope = self.scope(conn, "nothing")
        start = len(conn.calls)
        self.assertEqual(scope.keyed_canonical_keys(NOT_CANONICAL), ())
        self.assertGreater(self.article_reads(conn, start), 0, "第一次读了库")
        for _ in range(2):
            start = len(conn.calls)
            self.assertEqual(scope.keyed_canonical_keys(NOT_CANONICAL), ())
            self.assertEqual(len(conn.calls) - start, 0, "空答案同样记住：再问不读库")

    def test_request_with_pages_and_whole_domain(self):
        """照请求里的样子调用：分页各读一次，整域再要几次只读一次。"""
        keys = CANONICAL + NOT_CANONICAL
        pages = [keys[index:index + 200] for index in range(0, len(keys), 200)]
        calls = pages + [keys, keys, keys[:100], keys[:100], keys[:100]]
        conn = self.connection(self.owner_db)
        scope = self.scope(conn, "pages")
        start = len(conn.calls)
        answers = [scope.keyed_canonical_keys(call) for call in calls]
        self.assertEqual(self.article_reads(conn, start), 3 + 3 + 1,
                         "每个不同的键域读一次（每 200 个键一条语句）")
        self.assertEqual(answers[3], self.answer_from_library(conn, keys))
        self.assertNotIn("DUP", answers[3])
        self.assertEqual(len(answers[3]), 450)
        self.assertEqual(answers[5], CANONICAL[:100])

    def test_switch_off_reads_every_time(self):
        keys = CANONICAL[:10]
        conn = self.connection(self.owner_db)
        scope = self.scope(conn, "off")
        with switch_canonical(False):
            for _ in range(3):
                start = len(conn.calls)
                self.assertEqual(scope.keyed_canonical_keys(keys), keys)
                self.assertGreater(self.article_reads(conn, start), 0,
                                   "开关关：每次都读")
        # 关着的时候没记住；开了以后第一次仍然读，第二次才不读。
        start = len(conn.calls)
        self.assertEqual(scope.keyed_canonical_keys(keys), keys)
        self.assertGreater(self.article_reads(conn, start), 0)
        start = len(conn.calls)
        self.assertEqual(scope.keyed_canonical_keys(keys), keys)
        self.assertEqual(len(conn.calls) - start, 0)

    def test_environment_switch_turns_the_remembering_off(self):
        keys = CANONICAL[:5]
        conn = self.connection(self.owner_db)
        scope = self.scope(conn, "env")
        # 以这个进程自己的环境为准（整套在总开关关着跑时也是），不以用例类里临时打开的开关为准。
        importlib.reload(runtime_switches)
        before = runtime_switches.CANONICAL_KEYS_ONCE_PER_SCOPE
        for label, env in (
                ("REVIEWFLOW_CANONICAL_KEYS_ONCE_PER_SCOPE=off",
                 {"REVIEWFLOW_CANONICAL_KEYS_ONCE_PER_SCOPE": "off"}),
                ("REVIEWFLOW_FAST_PATHS=off", {"REVIEWFLOW_FAST_PATHS": "off"})):
            with self.subTest(switch=label):
                try:
                    with mock.patch.dict(os.environ, env):
                        importlib.reload(runtime_switches)
                        self.assertFalse(
                            runtime_switches.CANONICAL_KEYS_ONCE_PER_SCOPE)
                        for _ in range(2):
                            start = len(conn.calls)
                            self.assertEqual(scope.keyed_canonical_keys(keys), keys)
                            self.assertGreater(self.article_reads(conn, start), 0)
                finally:
                    importlib.reload(runtime_switches)
                self.assertEqual(runtime_switches.CANONICAL_KEYS_ONCE_PER_SCOPE, before)

    def test_a_failed_read_is_not_remembered(self):
        keys = CANONICAL[:5]
        conn = sqlite3.connect(str(self.owner_db), timeout=15, factory=Probe)
        conn.execute("BEGIN")            # 没有 Row 工厂：规范记录的读取会拒绝
        self.addCleanup(release, conn)
        scope = self.scope(conn, "failed", owner_path=self.owner_db)
        start = len(conn.calls)
        with self.assertRaises(tsr.TeamFlowUnavailableError) as caught:
            scope.keyed_canonical_keys(keys)
        self.assertEqual(caught.exception.reason, "connection_contract")
        self.assertEqual(len(conn.calls) - start, 0)
        conn.row_factory = sqlite3.Row
        start = len(conn.calls)
        self.assertEqual(scope.keyed_canonical_keys(keys), keys)
        self.assertGreater(self.article_reads(conn, start), 0,
                           "上一次失败了：这一次照常读")

    def test_borrowed_owner_connection_is_left_as_it_was(self):
        keys = CANONICAL[:50]
        conn = self.connection(self.owner_db)
        baseline = sys.getrefcount(conn)
        scope = self.scope(conn, "borrowed")
        traced_from, cursors_from = len(conn.traced), len(conn.cursors)
        self.assertEqual(scope.keyed_canonical_keys(keys), keys)
        self.assertEqual(scope.keyed_canonical_keys(keys), keys)
        self.assertTrue(conn.in_transaction)
        self.assertIs(conn.row_factory, sqlite3.Row)
        self.assertEqual((conn.commits, conn.rollbacks, conn.closes), (0, 0, 0))
        for statement in conn.traced[traced_from:]:
            if statement.startswith("PRAGMA"):
                self.assertNotIn("=", statement, "只读的 PRAGMA: %r" % statement)
            else:
                self.assertEqual(first_keyword(statement), "SELECT",
                                 "只出现 SELECT 和只读 PRAGMA: %r" % statement[:80])
        for cursor in conn.cursors[cursors_from:]:
            self.assertTrue(cursor.closed, "cursor 必须关")
        # scope 活着的时候它本来就持有连接；scope 放下后，记住的结果不单独留住连接。
        del scope
        gc.collect()
        self.assertEqual(sys.getrefcount(conn), baseline)


class CanonicalKeysAreNotSharedTests(CanonicalKeysBase):

    def test_another_scope_on_the_same_connection_reads_again(self):
        keys = CANONICAL[:30]
        conn = self.connection(self.owner_db)
        self.scope(conn, "shared-a").keyed_canonical_keys(keys)
        second = self.scope(conn, "shared-b")
        start = len(conn.calls)
        self.assertEqual(second.keyed_canonical_keys(keys), keys)
        self.assertGreater(self.article_reads(conn, start), 0, "不同 scope 不共享")

    def test_another_connection_reads_its_own_library(self):
        keys = CANONICAL[:30]
        first_conn = self.connection(self.owner_db)
        self.scope(first_conn, "conn-a").keyed_canonical_keys(keys)
        second_conn = self.connection(self.spare_db)
        second = self.scope(second_conn, "conn-b", owner_path=self.spare_db)
        start = len(second_conn.calls)
        answer = second.keyed_canonical_keys(keys)
        self.assertGreater(self.article_reads(second_conn, start), 0,
                           "不同连接不共享")
        self.assertNotIn("C001", answer, "另一个库里没有这篇：答它自己库里的")
        self.assertEqual(answer, self.answer_from_library(second_conn, keys))

    def test_a_later_scope_sees_what_was_written_meanwhile(self):
        keys = CANONICAL[:30]
        late_path = self.base / "late.db"
        shutil.copyfile(self.owner_db, late_path)
        early_conn = borrowed(late_path)
        early = self.scope(early_conn, "late-a", owner_path=late_path)
        self.assertEqual(early.keyed_canonical_keys(keys), keys)
        release(early_conn)
        damage(late_path, [("UPDATE articles SET is_duplicate_of='C005'"
                           " WHERE zotero_key='C003'", ())])
        late_conn = self.connection(late_path)
        late = self.scope(late_conn, "late-b", owner_path=late_path)
        start = len(late_conn.calls)
        answer = late.keyed_canonical_keys(keys)
        self.assertGreater(self.article_reads(late_conn, start), 0)
        self.assertNotIn("C003", answer, "新 scope 读的是新快照，不沿用旧结果")
        self.assertEqual(answer, self.answer_from_library(late_conn, keys))


if __name__ == "__main__":
    unittest.main()
