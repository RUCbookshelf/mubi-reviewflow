"""改文献行（或工作副本）的写路径，动手之前先把两份副本存回去。

走真实库、产品自己的函数。先造一个任务（第一批已激活；第二批导进来、只做了一次
改题录采纳并留了撤销条目，其余裁决留着没做），每个写路径的测试各拿一份副本接着做：

- 先用入口取受影响记录的两份副本当标准答案 → 把这些记录的两列直接改成空串
  （压缩作业之后的样子）→ 走这条写路径 → 两列不再是空串，文本和标准答案逐字节相同
  （也就是逐字段相同：写回用的是入口同一个序列化函数）；文献行照常改了；
- 列里有内容的记录走这些路径不多写一次（钉语句计数），两列文本一个字节不变；
- 没有文献行的暂存记录走这些路径不出错，两列照旧。

覆盖的写路径：入库刷新（coscreen.db.upsert_articles 的 UPDATE 分支）、撤销恢复的
记录行与文献行两处（import_review_undo.restore）、改文献行字段（review_field_provenance.
set_article_field）、补空两处（apply_keeper_fill 的待审保留者分支和已入任务文献分支）、
题名回填（title_backfill.backfill）、共享库目录同步（shared_corpus.sync_shared_articles）、
超长键迁移（db.migrate_overlong_keys）、清退删文献行（review_corrections.
_execute_purge_withdrawn）；另钉两条：批次激活不碰已存的两列、暂存记录走路径不出错。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from coscreen import db as db_mod
from coscreen import review_corrections as corrections
from coscreen import review_field_provenance as field_prov
from coscreen import import_review_undo as review_undo
from coscreen import review_imports as imports
from coscreen import review_workflow as workflow
from coscreen import runtime_switches
from coscreen import title_backfill
from coscreen.dedup import KEY_MAX_LEN
from coscreen.models import Article
from custom_backend import shared_corpus
from test_source_record_copies import _article, _fillers, _in_transaction, _no_title_groups, _parsed

SECOND_ABSTRACT = "A second abstract for the second report. " * 5
FIFTH_ABSTRACT = "The fifth report as the later batch records it. " * 4
OVERLONG_KEY = "z" * (KEY_MAX_LEN + 1)


# 老格式的库（升级前导入、还没被压缩过）：夹具激活第一批的这一步把激活写空开关
# 临时关着，两列副本照旧留在列里；各测试本体照默认开关跑。
@mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False)
def build_scenario(db: Path) -> dict:
    """造任务：第一批已激活；第二批导入、只做一次改题录采纳并留撤销条目。

    返回按角色命名的记录编号。留在库里没做的裁决（待审保留者判重、给已入任务
    文献补空）由各测试自己拿副本接着做。
    """
    db = Path(db)
    db_mod.init_db(str(db))
    imports.migrate(db)
    review_undo.migrate(db)

    first = _parsed("first.ris", "digest-first", [
        _article(1), _article(2), _article(3), _article(4, journal=""), _article(5, abstract=""),
        _article(7), *_fillers(1000, 6)])
    _in_transaction(db, lambda conn: imports.prepare(
        conn, [first], batch_id="b1", history_id="h1", owner_id="owner-1", import_type="single",
        protected=False, title_groups=_no_title_groups, progress_callback=None))
    _in_transaction(db, lambda conn: imports.activate(conn, db, "b1"))

    second_a = _parsed("second-a.ris", "digest-second-a", [
        _article(61, abstract=""),                                        # 待审保留者：缺摘要
        _article(62, title=_article(61).title, year=_article(61).year),   # 被合并的那条：有摘要
        _article(63, journal="Nature Reviews"),                           # 给已入任务文献补期刊
        _article(5, abstract=FIFTH_ABSTRACT),                             # 改题录采纳的来源（自己的摘要进文献行 5）
        *_fillers(2000, 6)])
    second_b = _parsed("second-b.ris", "digest-second-b", [
        _article(1),                              # 链到第一批文献 1（暂存、canonical 已设、现建等于存着）
        _article(2, abstract=SECOND_ABSTRACT),    # 摘要不同：改题录采纳的来源
        _article(5, abstract=FIFTH_ABSTRACT),     # 文献行 5 采纳后的内容：现建等于存着
        _article(3, doi="10.9999/another.3",
                 title="A different report that carries the key of the third one"),  # 身份待核：没有文献行
        _article(4, journal="Nature Reviews"),    # 链到文献 4：撤销测试里被清空的那条（现建等于存着）
        *_fillers(3000, 6)])
    _in_transaction(db, lambda conn: imports.prepare(
        conn, [second_a, second_b], batch_id="b2", history_id="h2", owner_id="owner-1",
        import_type="batch", protected=False, title_groups=_no_title_groups, progress_callback=None))

    def review(conn) -> dict:
        roles = {role: _record_id(conn, "digest-first", row) for role, row in
                 (("plain", 1), ("own_article_two", 2), ("fill_keeper", 4))}
        roles.update({role: _record_id(conn, digest, row) for role, (digest, row) in (
            ("staged_keeper", ("digest-second-a", 1)),
            ("merged_member", ("digest-second-a", 2)),
            ("fill_source", ("digest-second-a", 3)),
            ("decision_source", ("digest-second-a", 4)),
            ("linked_same_key", ("digest-second-b", 1)),
            ("decision_incoming", ("digest-second-b", 2)),
            ("linked_fifth", ("digest-second-b", 3)),
            ("conflict_without_row", ("digest-second-b", 4)),
            ("linked_fourth", ("digest-second-b", 5)))})
        # 改题录采纳：文献行 5 的摘要换成后来那条的；采纳后立刻留撤销条目
        # （记录还没激活，撤销可用）。
        rid = roles["decision_source"]
        before = review_undo.snapshot(conn, "metadata", rid)
        imports.decide_metadata(conn, "b2", rid, "accept_incoming", "u1")
        conn.execute("UPDATE workflow_state SET version=version+1 WHERE singleton=1")
        version = conn.execute("SELECT version FROM workflow_state WHERE singleton=1").fetchone()[0]
        review_undo.remember(conn, "b2", "u1", "metadata", rid, before, version)
        return roles

    return _in_transaction(db, review)


def _record_id(conn, digest: str, row_index: int) -> str:
    return conn.execute("SELECT id FROM workflow_source_records WHERE digest=? AND row_index=?",
                        (digest, row_index)).fetchone()[0]


def stored_texts(conn, record_ids=None) -> dict:
    """两列的原文：``{记录编号: {'article_json': 原文, 'original_json': 原文}}``。"""
    rows = conn.execute("SELECT id, article_json, original_json FROM workflow_source_records")
    return {row[0]: {"article_json": row[1], "original_json": row[2]} for row in rows
            if record_ids is None or row[0] in record_ids}


def blank(conn, record_ids) -> None:
    """把这几条记录的两列改成空串（压缩作业做完之后的样子）。"""
    with conn:
        conn.executemany("UPDATE workflow_source_records SET original_json='', article_json='' WHERE id=?",
                         [(rid,) for rid in record_ids])


def article_field(db: Path, key: str, field: str):
    with closing(workflow.connect(db, read_only=True)) as conn:
        row = conn.execute("SELECT %s FROM articles WHERE zotero_key=?" % field, (key,)).fetchone()
        return None if row is None else row[0]


def article_field_in_txn(conn, key: str, field: str):
    """事务内读文献行一列（开第二个连接只能读到事务前的旧值）。"""
    return conn.execute("SELECT %s FROM articles WHERE zotero_key=?" % field, (key,)).fetchone()[0]


def assert_columns_come_back(test, conn, roles: dict, golden: dict, record_ids) -> None:
    """写路径跑完之后：这几条记录的两列不再是空串，文本和标准答案逐字节相同。"""
    texts = stored_texts(conn, set(record_ids))
    for rid in record_ids:
        columns = texts[rid]
        test.assertEqual(sorted(golden[rid]), sorted(columns), rid)
        for name, copies in golden[rid].items():
            test.assertTrue(copies, rid)
            test.assertEqual(imports.dumps(copies), columns[name], (rid, name))
            test.assertEqual(imports.dumps(copies), imports.dumps(json.loads(columns[name])), (rid, name))


class SourceRecordsStoredBack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.golden = Path(cls._tmp.name) / "task.db"
        cls.roles = build_scenario(cls.golden)
        with closing(workflow.connect(cls.golden, read_only=True)) as conn:
            cls.stored = stored_texts(conn)
        cls.k1 = _article(1).zotero_key
        cls.k4 = _article(4).zotero_key
        cls.k5 = _article(5).zotero_key

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def writable(self) -> Path:
        """金样库的一份可写副本（每个测试各用各的）。"""
        path = Path(self._tmp.name) / f"copy-{self.id().rsplit('.', 1)[-1]}.db"
        shutil.copyfile(self.golden, path)
        self.addCleanup(path.unlink, True)
        return path

    def refresh_article(self, db: Path, conn, changes: dict) -> None:
        """照入库刷新的老写法把文献行重写一遍：新内容来自它的记录的工作副本。"""
        data = json.loads(self.stored[self.roles["plain"]]["article_json"])
        data.update(changes)
        db_mod.upsert_articles(db, [Article.from_dict(data)], [], conn=conn)

    def test_upsert_refresh_stores_copies_back(self):
        """入库刷新（重导覆盖文献行）之前，先存回引用这一行的记录的两份副本。"""
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            affected = [self.roles["plain"], self.roles["linked_same_key"]]
            golden = imports.record_copies(conn, affected)
            blank(conn, affected)
            self.refresh_article(db, conn, {"abstract": "Refreshed abstract of the first report. " * 5})
            assert_columns_come_back(self, conn, self.roles, golden, affected)
            self.assertEqual("Refreshed abstract of the first report. " * 5,
                             article_field_in_txn(conn, self.k1, "abstract"))

    def test_undo_restore_stores_copies_back_before_article_restore(self):
        """撤销恢复文献行（补空被撤销）之前，先存回引用它的记录的两份副本。"""
        db = self.writable()
        rid = self.roles["fill_keeper"]
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            # 给已入任务的文献补空（journal 从空补成 Nature Reviews），撤销条目挂在
            # 一条还暂存、提议指向这一行的记录上（快照取在补空之前）。被清空的是激活
            # 的 fill_keeper（不在撤销快照里，可用性不受影响）；标准答案取「清空之后、
            # 撤销之前」入口的现建——补空后的值，也就是撤销要改掉的「改之前的值」。
            before = review_undo.snapshot(conn, "metadata", self.roles["linked_fourth"])
            cid = imports.add_candidate(conn, {("active", self.k4), ("record", self.roles["fill_source"])},
                                        "title")
            keeper = dict(conn.execute("SELECT * FROM articles WHERE zotero_key=?", (self.k4,)).fetchone())
            filled = imports.apply_keeper_fill(
                conn, batch_id="b2", candidate_id=cid, actor="u1", keeper_kind="active",
                keeper_ref=self.k4, keeper_meta=imports.metadata(keeper),
                merged=[{"record_id": self.roles["fill_source"],
                         "article": imports.working_copy(conn, self.roles["fill_source"])}])
            self.assertEqual({"journal": 1}, filled["fields"])
            conn.execute("UPDATE workflow_state SET version=version+1 WHERE singleton=1")
            version = conn.execute("SELECT version FROM workflow_state WHERE singleton=1").fetchone()[0]
            review_undo.remember(conn, "b2", "u1", "metadata", self.roles["linked_fourth"], before, version)
            blank(conn, [rid])
            golden = imports.record_copies(conn, [rid])
            review_undo.restore(conn, "b2", "u1")
            assert_columns_come_back(self, conn, self.roles, golden, [rid])
            # 文献行照常恢复了：期刊回到补空之前。
            self.assertEqual("", article_field_in_txn(conn, self.k4, "journal"))

    def test_undo_restore_keeps_stored_original_of_the_record_it_rewinds(self):
        """撤销恢复记录行：补空改过的工作副本回到补空之前，原始副本一个字节不变。"""
        db = self.writable()
        keeper = self.roles["staged_keeper"]
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            golden = imports.record_copies(conn, [keeper])
            cid = imports.add_candidate(conn, {("record", keeper), ("record", self.roles["merged_member"])},
                                        "title")
            before = review_undo.snapshot(conn, "candidate", cid)
            imports.decide_candidate(conn, "b2", cid, "duplicate", "u1", keeper_key=None,
                                     keeper_record_id=keeper)
            # 保留者的工作副本被补空改过（摘要从被合并那条补进来），撤销把它退回去。
            conn.execute("UPDATE workflow_state SET version=version+1 WHERE singleton=1")
            version = conn.execute("SELECT version FROM workflow_state WHERE singleton=1").fetchone()[0]
            review_undo.remember(conn, "b2", "u1", "candidate", cid, before, version)
            filled = stored_texts(conn, [keeper])[keeper]
            self.assertEqual(_article(62).abstract, json.loads(filled["article_json"])["abstract"])
            review_undo.restore(conn, "b2", "u1")
            texts = stored_texts(conn, [keeper])[keeper]
            self.assertEqual(imports.dumps(golden[keeper]["article_json"]), texts["article_json"])
            self.assertEqual(imports.dumps(golden[keeper]["original_json"]), texts["original_json"])

    def test_set_article_field_stores_copies_back(self):
        """更正命令改文献行字段之前，先存回引用这一行的记录的两份副本。"""
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            affected = [self.roles["plain"], self.roles["linked_same_key"]]
            golden = imports.record_copies(conn, affected)
            blank(conn, affected)
            self.assertTrue(field_prov.set_article_field(
                conn, self.k1, "abstract", "Corrected abstract of the first report. " * 5))
            assert_columns_come_back(self, conn, self.roles, golden, affected)
            self.assertEqual("Corrected abstract of the first report. " * 5,
                             article_field_in_txn(conn, self.k1, "abstract"))

    def test_accepting_incoming_metadata_stores_copies_back(self):
        """采纳外来题录改文献行之前，先存回引用这一行的记录的两份副本。"""
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            affected = [self.roles["own_article_two"]]
            golden = imports.record_copies(conn, affected)
            blank(conn, affected)
            imports.decide_metadata(conn, "b2", self.roles["decision_incoming"],
                                    "accept_incoming", "u1")
            assert_columns_come_back(self, conn, self.roles, golden, affected)
            self.assertEqual(SECOND_ABSTRACT,
                             article_field_in_txn(conn, _article(2).zotero_key, "abstract"))

    def test_picking_incoming_fields_stores_copies_back(self):
        """只挑几个字段采纳也一样：改文献行之前先存回。"""
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            affected = [self.roles["own_article_two"]]
            golden = imports.record_copies(conn, affected)
            blank(conn, affected)
            imports.decide_metadata(conn, "b2", self.roles["decision_incoming"],
                                    "field_picks", "u1", picks={"abstract": "incoming"})
            assert_columns_come_back(self, conn, self.roles, golden, affected)
            self.assertEqual(SECOND_ABSTRACT,
                             article_field_in_txn(conn, _article(2).zotero_key, "abstract"))

    def test_keeper_fill_on_active_article_stores_copies_back(self):
        """给已入任务的文献补空之前，先存回引用它的记录的两份副本。"""
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            rid = self.roles["fill_keeper"]
            golden = imports.record_copies(conn, [rid])
            blank(conn, [rid])
            cid = imports.add_candidate(conn, {("active", self.k4), ("record", self.roles["fill_source"])},
                                        "title")
            keeper = dict(conn.execute("SELECT * FROM articles WHERE zotero_key=?", (self.k4,)).fetchone())
            source = imports.working_copy(conn, self.roles["fill_source"])
            filled = imports.apply_keeper_fill(
                conn, batch_id="b2", candidate_id=cid, actor="u1", keeper_kind="active",
                keeper_ref=self.k4, keeper_meta=imports.metadata(keeper),
                merged=[{"record_id": self.roles["fill_source"], "article": source}])
            self.assertEqual({"journal": 1}, filled["fields"])
            assert_columns_come_back(self, conn, self.roles, golden, [rid])
            self.assertEqual("Nature Reviews", article_field_in_txn(conn, self.k4, "journal"))

    def test_keeper_fill_on_staged_keeper_keeps_original_copy(self):
        """给待审保留者补空：工作副本按规矩改，原始副本一个字节不变（列里有内容不多写）。"""
        db = self.writable()
        keeper = self.roles["staged_keeper"]
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            golden = imports.record_copies(conn, [keeper, self.roles["merged_member"]])
            cid = imports.add_candidate(conn, {("record", keeper), ("record", self.roles["merged_member"])},
                                        "title")
            imports.decide_candidate(conn, "b2", cid, "duplicate", "u1", keeper_key=None,
                                     keeper_record_id=keeper)
            texts = stored_texts(conn, [keeper])[keeper]
            # 保留者的工作副本补上了被合并那条的摘要（其余字段原样）；原始副本不变。
            self.assertEqual(_article(62).abstract, json.loads(texts["article_json"])["abstract"])
            expected = dict(golden[keeper]["article_json"], abstract=_article(62).abstract)
            self.assertEqual(expected, json.loads(texts["article_json"]))
            self.assertEqual(golden[keeper]["original_json"], json.loads(texts["original_json"]))

    def test_title_backfill_stores_copies_back(self):
        """题名回填之前，先存回引用这一行的记录的两份副本。"""
        db = self.writable()
        # 把文献行 1 的来源题名改成带问号的形态、行上题名是旧解析器剥掉标点的形态：
        # 回填会把来源标点补回去（这一步同时改了文献行的 raw_json，重建随之改变，
        # 所以标准答案取「清空之后、回填之前」入口的现建）。
        new_source = _article(1).title + "?"
        legacy = title_backfill.normalize_title(new_source)
        shown = title_backfill.display_title(new_source)
        self.assertNotEqual(legacy, shown)
        affected = [self.roles["plain"], self.roles["linked_same_key"]]
        with closing(workflow.connect(db)) as conn, conn:
            raw = json.loads(json.loads(self.stored[self.roles["plain"]]["article_json"])["raw_json"])
            raw["TI"] = new_source
            conn.execute("UPDATE articles SET title=?, raw_json=? WHERE zotero_key=?",
                         (legacy, imports.dumps(raw), self.k1))
            blank(conn, affected)
            golden = imports.record_copies(conn, affected)
        report = title_backfill.backfill(db, apply=True)
        self.assertEqual(1, report["counts"][title_backfill.RESTORED], report["counts"])
        with closing(workflow.connect(db)) as conn:
            assert_columns_come_back(self, conn, self.roles, golden, affected)
        self.assertEqual(shown, article_field(db, self.k1, "title"))

    def test_shared_corpus_sync_stores_copies_back_in_the_member_library(self):
        """目录同步进成员库之前，先存回成员库里引用这些行的记录的两份副本。"""
        task_dir = Path(self._tmp.name) / f"task-{self.id().rsplit('.', 1)[-1]}"
        task_dir.mkdir()
        owner, member = task_dir / "owner.db", task_dir / "member.db"
        shutil.copyfile(self.golden, owner)
        shutil.copyfile(self.golden, member)
        rid = self.roles["plain"]
        with closing(workflow.connect(member)) as conn:
            golden = imports.record_copies(conn, [rid])
            blank(conn, [rid])
        synced = shared_corpus.sync_shared_articles(task_dir, owner_username="owner", member_username="member")
        self.assertGreater(synced, 0)
        with closing(workflow.connect(member)) as conn:
            assert_columns_come_back(self, conn, self.roles, golden, [rid])
            self.assertEqual(self.stored[rid]["article_json"], stored_texts(conn, [rid])[rid]["article_json"])

    def test_key_migration_stores_copies_back(self):
        """超长键迁移改键之前，先存回现建要取这一行的记录的两份副本。"""
        db = self.writable()
        record = {"digest": "digest-overlong", "row_index": 1, "filename": "overlong.ris",
                  "incoming_key": OVERLONG_KEY, "staged_key": OVERLONG_KEY}
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO articles (zotero_key, item_type, title, authors, journal, year, doi, "
                "abstract, url, source_format, raw_json, content_hash, is_duplicate_of, import_order) "
                "SELECT ?, item_type, title, authors, journal, year, doi, abstract, url, source_format, "
                "raw_json, content_hash, is_duplicate_of, import_order FROM articles WHERE zotero_key=?",
                (OVERLONG_KEY, self.k1))
            article = conn.execute(
                "SELECT zotero_key, item_type, title, authors, journal, year, doi, abstract, url, "
                "source_format, raw_json, content_hash FROM articles WHERE zotero_key=?",
                (OVERLONG_KEY,)).fetchone()
            working, original = imports.rebuilt_copies(record, article)
            source_id = conn.execute("SELECT source_id FROM workflow_source_records WHERE id=?",
                                     (self.roles["plain"],)).fetchone()[0]
            conn.execute(
                "INSERT INTO workflow_source_records (id, source_id, digest, row_index, filename, "
                "original_json, article_json, incoming_key, staged_key, canonical_key, target_record_id, "
                "outcome, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("rec-overlong", source_id, record["digest"], 1, record["filename"],
                 imports.dumps(original), imports.dumps(working), OVERLONG_KEY, OVERLONG_KEY,
                 OVERLONG_KEY, None, "new", imports.now()))
            golden = imports.record_copies(conn, ["rec-overlong"])
            blank(conn, ["rec-overlong"])
        migrated = db_mod.migrate_overlong_keys(db)
        self.assertEqual(1, migrated)
        with closing(workflow.connect(db)) as conn:
            texts = stored_texts(conn, ["rec-overlong"])["rec-overlong"]
            # 原始副本逐字节不变（原始载荷不可变）；工作副本除键名换成迁移后的新键
            # 外逐字节不变——存回的是改之前的值，迁移自己的键同步随后照旧改写键位。
            self.assertEqual(imports.dumps(golden["rec-overlong"]["original_json"]), texts["original_json"])
            new_key = conn.execute(
                "SELECT staged_key FROM workflow_source_records WHERE id='rec-overlong'").fetchone()[0]
            self.assertNotEqual(OVERLONG_KEY, new_key)
            expected_working = dict(golden["rec-overlong"]["article_json"], zotero_key=new_key)
            self.assertEqual(imports.dumps(expected_working), texts["article_json"])
        self.assertIsNone(article_field(db, OVERLONG_KEY, "zotero_key"))

    def test_purge_delete_stores_copies_back(self):
        """清退删文献行之前，先存回仍引用这一行的记录的两份副本。"""
        db = self.writable()
        affected = [self.roles["plain"], self.roles["linked_same_key"]]
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            golden = imports.record_copies(conn, affected)
            blank(conn, affected)
            # 只留撤回的发生记录，清退才不被引用判据拦下。
            conn.executemany("UPDATE workflow_import_occurrences SET disposition='withdrawn' WHERE record_id=?",
                             [(rid,) for rid in affected])
            result = corrections._execute_purge_withdrawn(
                conn, {"scope_occurrences": [], "scope_reports": [self.k1]},
                {"kind": "purge_withdrawn", "scope": {}, "options": {}}, {}, db, db,
                "op-storeback-check", "u1")
            self.assertEqual([self.k1], result["removed_report_ids"], result["counts"])
            assert_columns_come_back(self, conn, self.roles, golden, affected)
        self.assertIsNone(article_field(db, self.k1, "zotero_key"))

    def test_activate_does_not_touch_stored_columns(self):
        """批次激活只写全新键的文献行：已存的两列原样留着，谁也不重写。"""
        db = self.writable()
        rid = self.roles["plain"]
        third = _parsed("third.ris", "digest-third", [_article(81)])
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            blank(conn, [rid])
            imports.prepare(conn, [third], batch_id="b3", history_id="h3", owner_id="owner-1",
                            import_type="single", protected=False,
                            title_groups=_no_title_groups, progress_callback=None)
            # 这一步是本用例的夹具：要搭的还是「激活留两列」的老格式库，
            # 激活写空开关在这里临时关掉；其余步骤照默认开关跑。
            with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False):
                summary = imports.activate(conn, db, "b3")
            self.assertEqual(1, summary["activated_new"], summary)
            texts = stored_texts(conn, [rid, _record_id(conn, "digest-third", 1)])
            self.assertEqual(("", ""), (texts[rid]["article_json"], texts[rid]["original_json"]))
            new_record = texts[_record_id(conn, "digest-third", 1)]
            self.assertTrue(new_record["article_json"] and new_record["original_json"])
        self.assertEqual(_article(81).title, article_field(db, _article(81).zotero_key, "title"))

    def test_staged_record_without_article_row_goes_through_paths_unchanged(self):
        """没有文献行的暂存记录走这些路径不出错：两列照旧（清空了也没人去动它）。"""
        db = self.writable()
        rid = self.roles["conflict_without_row"]
        affected = [self.roles["plain"]]
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            golden = imports.record_copies(conn, affected)
            blank(conn, affected + [rid])
            self.refresh_article(db, conn, {"abstract": "Refreshed abstract of the first report. " * 5})
            self.assertTrue(field_prov.set_article_field(conn, self.k1, "title", "Renamed first report"))
            self.assertEqual(1, sum(1 for row in conn.execute(
                "SELECT 1 FROM workflow_source_records WHERE id=? AND article_json='' AND original_json=''",
                (rid,))))
            assert_columns_come_back(self, conn, self.roles, golden, affected)
        self.assertEqual("Renamed first report", article_field(db, self.k1, "title"))

    def test_paths_do_not_rewrite_columns_that_hold_content(self):
        """列里有内容时这些路径不多写一次：一条 UPDATE 来源记录表的语句都没有。"""
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            golden = imports.record_copies(conn)
            statements: list[str] = []
            conn.set_trace_callback(statements.append)
            try:
                self.refresh_article(db, conn, {})
                self.assertTrue(field_prov.set_article_field(conn, self.k1, "title",
                    golden[self.roles["plain"]]["article_json"]["title"]))
                cid = imports.add_candidate(conn, {("active", self.k4), ("record", self.roles["fill_source"])},
                                            "title")
                keeper_row = dict(conn.execute("SELECT * FROM articles WHERE zotero_key=?", (self.k4,)).fetchone())
                filled = imports.apply_keeper_fill(
                    conn, batch_id="b2", candidate_id=cid, actor="u1", keeper_kind="active",
                    keeper_ref=self.k4, keeper_meta=imports.metadata(keeper_row),
                    merged=[{"record_id": self.roles["fill_source"],
                             "article": imports.working_copy(conn, self.roles["fill_source"])}])
                self.assertEqual({"journal": 1}, filled["fields"])
            finally:
                conn.set_trace_callback(None)
            record_writes = [text for text in statements
                             if text.lstrip().upper().startswith("UPDATE") and "workflow_source_records" in text]
            self.assertEqual([], record_writes, record_writes[:3])
            texts = stored_texts(conn)
            self.assertEqual(sorted(golden), sorted(texts))
            for rid, columns in golden.items():
                for name, copies in columns.items():
                    self.assertEqual(imports.dumps(copies), texts[rid][name], (rid, name))
            self.assertEqual("Nature Reviews", article_field_in_txn(conn, self.k4, "journal"))


if __name__ == "__main__":
    unittest.main()
