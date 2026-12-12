"""来源记录两份副本的取数入口：列里有内容就用列里的，是空串就按文献行现建。

走真实库。真实 prepare / activate / decide_candidate / apply_keeper_fill / decide_metadata 和
import_review_undo 的 snapshot / remember / restore 建一个「导过三批、补过空、改过题录、撤销过」
的任务（第三批照导入接口的写法落盘），然后：

- 入口（批量、单条、指定编号）返回的和库里存着的两列逐字段、逐字节相同，条数不多不少；
  连接的行是普通元组还是 sqlite3.Row 结果一样；
- 把能现建的记录的两列改成空串以后，入口返回的和改之前相同，单条版和批量版还是每条相同。
  文献行后来被改过的记录、链到别人的文献上而自己内容不同的记录，现建出来和存着的不同——
  所以清空这两列之前要先比，相同才清；
- 没有文献行的暂存记录照旧从列里读；列空又没有文献行报 CopiesNotStored，不回空字典；
- 不存在的记录编号报 KeyError。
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
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coscreen import db as db_mod
from coscreen import review_field_provenance as field_prov
from coscreen import import_review_undo as review_undo
from coscreen import review_imports as imports
from coscreen import review_workflow as workflow
from coscreen import runtime_switches
from coscreen.models import Article
from custom_backend.review_imports_api import ImportRuntime

#: 有文献行、可是现建出来和存着的不同的记录：
#: - 文献行的题录后来被改过（采纳了别的记录的摘要；补空补了期刊）；
#: - 链到别人的文献上，自己的内容和文献行不一样（摘要不同；题名判重但 DOI 不同）；
#: - 激活之前工作副本被补过空：文献行是照补过的建的，存着的原始副本还是没补的那一份。
NOT_REBUILDABLE = ("changed_by_decision", "changed_by_fill", "decision_incoming", "filled_staged_keeper",
                   "merged_member")

#: 这些记录的暂存键被导入改过（原来的键已经有人用着），工作副本里的键和原始副本里的不同。
REKEYED = ("linked_new_member", "conflict_without_row")

SECOND_ABSTRACT = "A second abstract for the second report. " * 5
OTHER_ABSTRACT = "The seventh report as another database records it. " * 4


def _article(number: int, **changes) -> Article:
    """一条合成题录；同一个编号每次造出来都一样（同一篇文献可以在两个文件里各出现一次）。"""
    fields = dict(
        key=f"auto-{number:012x}", title=f"Synthetic report number {number} on the shelf",
        doi=f"10.9999/shelf.{number}", abstract=f"Abstract of synthetic report {number}. " * 6,
        journal="Journal of Synthetic Shelves", authors="Doe, Jane; Roe, Richard",
        year=2000 + number % 20)
    fields.update(changes)
    key = fields.pop("key")
    raw = {"TY": "JOUR", "TI": fields["title"], "AU": fields["authors"], "JO": fields["journal"],
           "PY": fields["year"], "DO": fields["doi"], "AB": fields["abstract"]}
    if key.startswith("auto-"):
        # 没有来源键的记录：解析器生成键，并留下这几个内部标记。
        raw.update({"_generated_key": True, "_fallback_key": key,
                    "_record_id": f"rec-{number:08x}", "_parse_warnings": []})
    else:
        raw["ID"] = key
    return Article(zotero_key=key, item_type="JOUR", title=fields["title"], authors=fields["authors"],
                   journal=fields["journal"], year=fields["year"], doi=fields["doi"],
                   abstract=fields["abstract"], url="", source_format="ris", raw=raw)


def _parsed(name: str, digest: str, articles: list[Article]) -> dict:
    """一个解析好的文件，和上传接口里 ``_parsed`` 同一个做法。

    原始副本是还没加 source_file 的那一份；工作副本带着本行的文件名和「文件摘要:行号」。
    """
    for index, article in enumerate(articles, 1):
        if article.raw.get("_generated_key"):
            article.raw["_fallback_id"] = f"{digest}:{index}"
    originals = [article.to_dict() for article in articles]
    for article in articles:
        article.raw["source_file"] = name
    return {"name": name, "digest": digest, "source_id": workflow.UNASSIGNED,
            "articles": articles, "originals": originals}


def _fillers(first: int, count: int) -> list[Article]:
    """补数的普通记录；每三条里一条带来源键（没有生成键那几个标记）。"""
    return [_article(number, key=f"source-key-{number}") if number % 3 == 0 else _article(number)
            for number in range(first, first + count)]


def _no_title_groups(*_args, **_kwargs) -> list:
    """prepare 的 title_groups 参数：场景里的标题都不同，真实实现也给空组。"""
    return []


def _in_transaction(db, action):
    with closing(workflow.connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return action(conn)


def _record_id(conn, digest: str, row_index: int) -> str:
    return conn.execute("SELECT id FROM workflow_source_records WHERE digest=? AND row_index=?",
                        (digest, row_index)).fetchone()[0]


# 老格式的库（升级前导入、还没被压缩过）：搭数据这一步把激活写空开关临时关着，
# 两列副本照旧留在列里；各测试本体照默认开关跑。
@mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False)
def build_library(db: Path, fillers: int = 6) -> dict:
    """造一个「导过三批、补过空、改过题录、撤销过」的任务，返回各类记录的编号。"""
    db = Path(db)
    db_mod.init_db(str(db))
    imports.migrate(db)
    review_undo.migrate(db)

    first = _parsed("first.ris", "digest-first", [
        _article(1), _article(2), _article(3), _article(4, journal=""), _article(5, abstract=""),
        _article(7),
        *_fillers(1000, fillers)])
    _in_transaction(db, lambda conn: imports.prepare(
        conn, [first], batch_id="b1", history_id="h1", owner_id="owner-1", import_type="single",
        protected=False, title_groups=_no_title_groups, progress_callback=None))
    _in_transaction(db, lambda conn: imports.activate(conn, db, "b1"))

    second_a = _parsed("second-a.ris", "digest-second-a", [
        _article(40),                                    # 同一篇文献在这个文件里是第一条
        _article(61, abstract=""),                       # 两条题名相同的待审记录：保留者缺摘要
        _article(62, title=_article(61).title, year=_article(61).year),
        _article(63, journal="Nature Reviews"),          # 给已入任务的文献补期刊
        *_fillers(2000, fillers)])
    second_b = _parsed("second-b.ris", "digest-second-b", [
        _article(1),                                     # 和第一批的一篇完全相同：链过去
        _article(40),                                    # 同一篇文献：链到前一个文件里那条
        _article(2, abstract=SECOND_ABSTRACT),           # 摘要不同：信息差异提案
        _article(3, doi="10.9999/another.3",
                 title="A different report that carries the key of the third one"),   # 身份待核
        *_fillers(3000, fillers)])
    plan = _in_transaction(db, lambda conn: imports.prepare(
        conn, [second_a, second_b], batch_id="b2", history_id="h2", owner_id="owner-1",
        import_type="batch", protected=False, title_groups=_no_title_groups, progress_callback=None))
    assert len(plan["new_record_ids"]) == len(second_a["articles"]) + len(second_b["articles"])

    def review(conn) -> dict:
        roles = {role: _record_id(conn, "digest-first", row) for role, row in
                 (("plain", 1), ("changed_by_decision", 2), ("changed_by_fill", 4))}
        roles.update({role: _record_id(conn, digest, row) for role, (digest, row) in (
            ("linked_new_root", ("digest-second-a", 1)),
            ("filled_staged_keeper", ("digest-second-a", 2)),
            ("merged_member", ("digest-second-a", 3)),
            ("fill_source", ("digest-second-a", 4)),
            ("linked_same_key", ("digest-second-b", 1)),
            ("linked_new_member", ("digest-second-b", 2)),
            ("decision_incoming", ("digest-second-b", 3)),
            ("conflict_without_row", ("digest-second-b", 4)))})
        # 补空（一）：两条题名相同的待审记录判为同一篇，保留者缺的摘要从被合并的那条补。
        cid = imports.add_candidate(conn, {("record", roles["filled_staged_keeper"]),
                                           ("record", roles["merged_member"])}, "title")
        imports.decide_candidate(conn, "b2", cid, "duplicate", "u1", keeper_key=None,
                                 keeper_record_id=roles["filled_staged_keeper"])
        summary = imports.activate(conn, db, "b2")
        assert summary["activated_new"] >= 6, summary
        # 被合并的那条 DOI 和保留者不同：激活时留下信息差异提案，它自己还暂存着；
        # 判定「保留现有值」之后它才激活。
        imports.decide_metadata(conn, "b2", roles["merged_member"], "keep_existing", "u1")
        # 补空（二）：已入任务的文献缺期刊，从一条待审记录补。
        keeper_key = _article(4).zotero_key
        keeper = dict(conn.execute("SELECT * FROM articles WHERE zotero_key=?", (keeper_key,)).fetchone())
        source = conn.execute("SELECT article_json FROM workflow_source_records WHERE id=?",
                              (roles["fill_source"],)).fetchone()[0]
        cid = imports.add_candidate(conn, {("active", keeper_key), ("record", roles["fill_source"])}, "title")
        filled = imports.apply_keeper_fill(
            conn, batch_id="b2", candidate_id=cid, actor="u1", keeper_kind="active",
            keeper_ref=keeper_key, keeper_meta=imports.metadata(keeper),
            merged=[{"record_id": roles["fill_source"], "article": json.loads(source)}])
        assert filled["fields"] == {"journal": 1}, filled
        # 改题录 → 撤销 → 再改一次：第二批里那条摘要不同的记录，它的摘要被采纳。
        rid = roles["decision_incoming"]
        for attempt in (1, 2):
            before = review_undo.snapshot(conn, "metadata", rid)
            imports.decide_metadata(conn, "b2", rid, "accept_incoming", "u1")
            conn.execute("UPDATE workflow_state SET version=version+1 WHERE singleton=1")
            version = conn.execute("SELECT version FROM workflow_state WHERE singleton=1").fetchone()[0]
            review_undo.remember(conn, "b2", "u1", "metadata", rid, before, version)
            if attempt == 1:
                review_undo.restore(conn, "b2", "u1")
        summary = imports.activate(conn, db, "b2")
        assert summary["activated_source_records"] == 2, summary
        # 第三批照导入接口的写法落盘（process → legacy_plan → initial_save）：每条可激活的记录
        # 都从刚解析出来的 Article 对象写出自己的文献行。其中一条键和第一批的第七篇不同、
        # DOI 相同、摘要不同：链过去，自己另有一行文献。
        third = _parsed("third.ris", "digest-third", [
            _article(7, key="other-db-7", abstract=OTHER_ABSTRACT), *_fillers(4000, fillers)])
        existing = [Article.from_dict(row) for row in imports.active_rows(conn)]
        plan = imports.prepare(
            conn, [third], batch_id="b3", history_id="h3", owner_id="owner-1", import_type="batch",
            protected=False, title_groups=_no_title_groups, progress_callback=None)
        runtime = ImportRuntime(None, None, None, None, None, _no_title_groups, None, None)
        legacy = runtime.legacy_plan(conn, "b3", existing, third["articles"], True, plan["new_record_ids"])
        summary = ImportRuntime.initial_save(conn, db, "b3", legacy)
        assert summary["activated_new"] >= 6, summary
        imports.refresh_statuses(conn)
        field_prov.refresh_for_batch(conn, "b3")
        roles["linked_own_row"] = _record_id(conn, "digest-third", 1)
        imports.decide_metadata(conn, "b3", roles["linked_own_row"], "keep_existing", "u1")
        summary = imports.activate(conn, db, "b3")
        assert summary["activated_source_records"] == 1, summary
        return roles

    return _in_transaction(db, review)


def stored_columns(conn) -> dict:
    """库里存着的两列原文：``{记录编号: {'article_json': 原文, 'original_json': 原文}}``。"""
    return {row[0]: {"article_json": row[1], "original_json": row[2]} for row in conn.execute(
        "SELECT id, article_json, original_json FROM workflow_source_records")}


def parsed(stored: dict) -> dict:
    """``stored_columns`` 的结果解析开：字段对字段比用这个。"""
    return {rid: {name: json.loads(text) for name, text in columns.items()}
            for rid, columns in stored.items()}


def differences(copies: dict, stored: dict) -> list:
    """入口给的结果和存着的两列对不上的记录编号：条数、字段、文本任一处不同都算。"""
    bad = sorted(set(copies) ^ set(stored))
    for rid, columns in stored.items():
        given = copies.get(rid)
        if given and (given != {name: json.loads(text) for name, text in columns.items()}
                      or any(imports.dumps(given[name]) != text for name, text in columns.items())):
            bad.append(rid)
    return bad


def joined_rows(conn) -> dict:
    """入口那条语句的原始行：``{记录编号: 行}``（本行列连文献行列）。"""
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return {row["id"]: row for row in cursor.execute(imports._ALL_COPY_ROWS)}


def blank(conn, record_ids) -> None:
    """把这几条记录的两列改成空串（压缩作业做完之后的样子）。"""
    with conn:
        conn.executemany("UPDATE workflow_source_records SET original_json='', article_json='' WHERE id=?",
                         [(rid,) for rid in record_ids])


class SourceRecordCopies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.golden = Path(cls._tmp.name) / "task.db"
        cls.roles = build_library(cls.golden)
        with closing(workflow.connect(cls.golden, read_only=True)) as conn:
            cls.stored = stored_columns(conn)
            cls.parsed = parsed(cls.stored)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def working(self, role: str) -> str:
        return self.stored[self.roles[role]]["article_json"]

    def original(self, role: str) -> str:
        return self.stored[self.roles[role]]["original_json"]

    def writable(self) -> Path:
        """金样库的一份可写副本（要改两列的测试各用各的）。"""
        path = Path(self._tmp.name) / f"copy-{self.id().rsplit('.', 1)[-1]}.db"
        shutil.copyfile(self.golden, path)
        self.addCleanup(path.unlink, True)
        return path

    def test_the_library_has_each_kind_of_record(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            shapes = {role: tuple(conn.execute(
                "SELECT state, outcome, canonical_key IS NOT NULL, staged_key FROM workflow_source_records WHERE id=?",
                (rid,)).fetchone()) for role, rid in self.roles.items()}
            undo_states = [row[0] for row in conn.execute("SELECT state FROM workflow_import_undo ORDER BY id")]
            articles = {number: dict(conn.execute("SELECT abstract, journal FROM articles WHERE zotero_key=?",
                                                 (_article(number).zotero_key,)).fetchone()) for number in (2, 4)}
        active, staged = "active", "staged"
        expect = {
            "plain": (active, "new", 1, _article(1).zotero_key),
            "changed_by_decision": (active, "new", 1, _article(2).zotero_key),
            "changed_by_fill": (active, "new", 1, _article(4).zotero_key),
            "linked_same_key": (active, "exact_doi", 1, _article(1).zotero_key),
            "linked_new_root": (active, "new", 1, _article(40).zotero_key),
            "linked_new_member": (active, "exact_staged", 1, "staged-"),
            "decision_incoming": (active, "exact_doi", 1, _article(2).zotero_key),
            "conflict_without_row": (staged, "identity_conflict", 0, "staged-"),
            "filled_staged_keeper": (active, "new", 1, _article(61).zotero_key),
            "merged_member": (active, "confirmed_duplicate", 1, _article(62).zotero_key),
            "fill_source": (active, "new", 1, _article(63).zotero_key),
            "linked_own_row": (active, "exact_doi", 1, "other-db-7"),
        }
        self.assertEqual(sorted(expect), sorted(shapes))
        for role, shape in shapes.items():
            self.assertEqual(expect[role][:3], shape[:3], role)
            if role in REKEYED:
                self.assertTrue(shape[3].startswith("staged-"), (role, shape))
            else:
                self.assertEqual(expect[role][3], shape[3], role)
        # 确实改过题录、也撤销过一次：文献行是改以后的值，存着的工作副本还是导入时的值。
        self.assertEqual(["undone", "available"], undo_states)
        self.assertEqual((SECOND_ABSTRACT, "Nature Reviews"), (articles[2]["abstract"], articles[4]["journal"]))
        self.assertEqual((_article(2).abstract, ""), (self.parsed[self.roles["changed_by_decision"]]["article_json"]["abstract"],
                                                     self.parsed[self.roles["changed_by_fill"]]["article_json"]["journal"]))
        # 补过空的待审记录：列里的工作副本补过，文献行是照补过的那一份建的。
        self.assertEqual(_article(62).abstract,
                         self.parsed[self.roles["filled_staged_keeper"]]["article_json"]["abstract"])
        # 没被改过的工作副本和原始副本：只差 raw 里的 source_file；暂存键被改过的记录另差键名。
        for role in ("plain", "linked_same_key", "linked_new_root", "linked_new_member", "decision_incoming",
                     "conflict_without_row", "merged_member"):
            copies = self.parsed[self.roles[role]]
            working, original = dict(copies["article_json"]), dict(copies["original_json"])
            self.assertEqual({k: v for k, v in json.loads(working.pop("raw_json")).items() if k != "source_file"},
                             json.loads(original.pop("raw_json")), role)
            if role in REKEYED:
                self.assertNotEqual(working.pop("zotero_key"), original.pop("zotero_key"), role)
            self.assertEqual(working, original, role)

    def test_batch_entry_equals_the_stored_columns(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            copies = imports.record_copies(conn)
        self.assertEqual(len(self.stored), len(copies))
        self.assertEqual([], differences(copies, self.stored))

    def test_batch_entry_does_not_depend_on_the_row_factory(self):
        conn = sqlite3.connect(self.golden)
        self.addCleanup(conn.close)
        self.assertEqual([], differences(imports.record_copies(conn), self.stored))
        self.assertEqual([], differences(imports.record_copies(conn, list(self.stored)), self.stored))

    def test_single_record_entry_equals_the_batch_entry(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            batch = imports.record_copies(conn)
            for rid, copies in batch.items():
                self.assertEqual(copies["article_json"], imports.working_copy(conn, rid), rid)
                self.assertEqual(copies["original_json"], imports.original_copy(conn, rid), rid)
            # 指定编号：顺序随意、重复也不要紧；一个编号直接给成字符串也算一条。
            ids = list(batch)
            listed = imports.record_copies(conn, ids[::-1] + ids[:7])
            self.assertEqual(len(batch), len(listed))
            self.assertEqual(batch, listed)
            self.assertEqual({ids[0]: batch[ids[0]]}, imports.record_copies(conn, ids[0]))
            self.assertEqual({}, imports.record_copies(conn, []))

    def test_unknown_record_id_is_an_error(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            with self.assertRaises(KeyError):
                imports.record_copies(conn, list(self.stored)[:2] + ["no-such-record"])
            with self.assertRaises(KeyError):
                imports.working_copy(conn, "no-such-record")

    def test_blank_columns_come_back_as_they_were_stored(self):
        with closing(workflow.connect(self.writable())) as conn:
            rows = joined_rows(conn)
            with_article_row = [rid for rid, row in rows.items() if row["zotero_key"] is not None]
            # 现建出来的两份副本：只有文献行后来被改过、或者链到别人文献上而自己内容不同的记录和存着的不同。
            unequal = [rid for rid in with_article_row
                       if dict(zip(("article_json", "original_json"), imports.rebuilt_copies(rows[rid], rows[rid])))
                       != self.parsed[rid]]
            self.assertEqual(sorted(self.roles[role] for role in NOT_REBUILDABLE), sorted(unequal))
            self.assertEqual([self.roles["conflict_without_row"]], sorted(set(rows) - set(with_article_row)))
            blank(conn, [rid for rid in with_article_row if rid not in unequal])
            rebuilt = imports.record_copies(conn)
            self.assertEqual([], differences(rebuilt, self.stored))
            # 清空以后单条版、指定编号版和批量版还是每条相同。
            for rid, copies in rebuilt.items():
                self.assertEqual((copies["article_json"], copies["original_json"]),
                                 (imports.working_copy(conn, rid), imports.original_copy(conn, rid)), rid)
            self.assertEqual(rebuilt, imports.record_copies(conn, list(rebuilt)[::-1]))
            for role in ("linked_new_member", "linked_same_key", "filled_staged_keeper", "decision_incoming", "plain",
                         "linked_own_row"):
                self.assertEqual((self.working(role), self.original(role)),
                                 (imports.dumps(imports.working_copy(conn, self.roles[role])),
                                  imports.dumps(imports.original_copy(conn, self.roles[role]))), role)

    def test_one_blank_column_is_rebuilt_and_the_other_read(self):
        with closing(workflow.connect(self.writable())) as conn:
            rid = self.roles["linked_new_member"]
            with conn:
                conn.execute("UPDATE workflow_source_records SET article_json='' WHERE id=?", (rid,))
            copies = imports.record_copies(conn, [rid])[rid]
            self.assertEqual((self.working("linked_new_member"), self.original("linked_new_member")),
                             (imports.dumps(copies["article_json"]), imports.dumps(copies["original_json"])))
            with conn:
                conn.execute("UPDATE workflow_source_records SET article_json=?, original_json='' WHERE id=?",
                             (self.working("linked_new_member"), rid))
            copies = imports.record_copies(conn, [rid])[rid]
            self.assertEqual((self.working("linked_new_member"), self.original("linked_new_member")),
                             (imports.dumps(copies["article_json"]), imports.dumps(copies["original_json"])))

    def test_staged_record_without_article_row_is_read_from_its_columns(self):
        rid = self.roles["conflict_without_row"]
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            self.assertEqual((self.working("conflict_without_row"), self.original("conflict_without_row")),
                             (imports.dumps(imports.working_copy(conn, rid)),
                              imports.dumps(imports.original_copy(conn, rid))))

    def test_blank_staged_record_without_article_row_is_an_error(self):
        with closing(workflow.connect(self.writable())) as conn:
            rid = self.roles["conflict_without_row"]
            blank(conn, [rid])
            for call in (imports.working_copy, imports.original_copy, imports.record_copies):
                with self.assertRaises(imports.CopiesNotStored) as caught:
                    call(conn, rid)
                self.assertIn(rid, str(caught.exception))
            # 整批取也不悄悄跳过它。
            with self.assertRaises(imports.CopiesNotStored):
                imports.record_copies(conn)
            self.assertIsInstance(caught.exception, ValueError)

    def test_only_parameter_returns_just_the_requested_copy(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            batch = imports.record_copies(conn)
            ids = list(batch)
            for name in ("article_json", "original_json"):
                only = imports.record_copies(conn, ids, only=name)
                self.assertEqual(sorted(ids), sorted(only))
                for rid, copies in only.items():
                    self.assertEqual([name], sorted(copies), rid)
                    self.assertEqual(batch[rid][name], copies[name], rid)
                    self.assertEqual(self.stored[rid][name], imports.dumps(copies[name]), rid)
            # 一个编号给成字符串也算一条；空清单回空字典。
            self.assertEqual({ids[0]: {"original_json": batch[ids[0]]["original_json"]}},
                             imports.record_copies(conn, ids[0], only="original_json"))
            self.assertEqual({}, imports.record_copies(conn, [], only="article_json"))

    def test_only_rebuilds_the_wanted_copy_and_skips_the_other(self):
        with closing(workflow.connect(self.writable())) as conn:
            rows = joined_rows(conn)
            rebuildable = [rid for rid, row in rows.items()
                           if row["zotero_key"] is not None
                           and dict(zip(("article_json", "original_json"),
                                        imports.rebuilt_copies(rows[rid], rows[rid]))) == self.parsed[rid]]
            blank(conn, rebuildable)
            # 要的那一份列是空串：照旧按文献行现建，逐字节和存着的相同。
            only = imports.record_copies(conn, rebuildable, only="article_json")
            self.assertEqual(sorted(rebuildable), sorted(only))
            for rid, copies in only.items():
                self.assertEqual(["article_json"], sorted(copies), rid)
                self.assertEqual(self.stored[rid]["article_json"], imports.dumps(copies["article_json"]), rid)
            # 不要的那一份列是空串、又没有文献行：根本没去取它，所以不报错。
            rid = self.roles["conflict_without_row"]
            with conn:
                conn.execute("UPDATE workflow_source_records SET original_json='' WHERE id=?", (rid,))
            self.assertEqual({rid: {"article_json": json.loads(self.working("conflict_without_row"))}},
                             imports.record_copies(conn, [rid], only="article_json"))
            # 只要的那一份列空又没有文献行：照旧报 CopiesNotStored。
            with conn:
                conn.execute("UPDATE workflow_source_records SET article_json='' WHERE id=?", (rid,))
            for name in ("article_json", "original_json"):
                with self.assertRaises(imports.CopiesNotStored):
                    imports.record_copies(conn, [rid], only=name)

    def test_only_does_not_parse_the_other_copy(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            ids = [rid for rid, columns in self.stored.items()
                   if columns["article_json"] and columns["original_json"]]
        self.assertGreater(len(ids), 4)
        counter = {"loads": 0}
        real_loads = json.loads

        def counting_loads(text, *args, **kwargs):
            counter["loads"] += 1
            return real_loads(text, *args, **kwargs)

        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            with mock.patch("json.loads", counting_loads):
                imports.record_copies(conn, ids)
                both = counter["loads"]
                counter["loads"] = 0
                imports.record_copies(conn, ids, only="original_json")
                single = counter["loads"]
        # 两列都有内容的记录：不带 only 每条解析两份，只要一份时每条解析一份。
        self.assertEqual(2 * len(ids), both)
        self.assertEqual(len(ids), single)

    def test_only_rejects_other_values(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            rid = next(iter(self.stored))
            for value in ("", "both", "copies", "article_json ", 0):
                with self.assertRaises(ValueError):
                    imports.record_copies(conn, [rid], only=value)
            # 合法的三个值里 None 照旧回两份（其余两个在上面测过）。
            self.assertEqual(sorted(self.stored), sorted(imports.record_copies(conn)))

    def test_rebuilt_copies_take_the_record_own_key_file_and_row(self):
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            rows = joined_rows(conn)
        row, root = rows[self.roles["linked_new_member"]], rows[self.roles["linked_new_root"]]
        record = {name: row[name] for name in ("digest", "row_index", "filename", "incoming_key", "staged_key")}
        article = {name: row[name] for name in (
            "zotero_key", "item_type", "title", "authors", "journal", "year", "doi", "abstract", "url",
            "source_format", "raw_json", "content_hash")}
        working, original = imports.rebuilt_copies(record, article)
        working_raw, original_raw, root_raw = (json.loads(item["raw_json"]) for item in (working, original, root))
        # 键：工作副本用暂存键（被改过），原始副本换回导入时的键。
        self.assertEqual((row["staged_key"], row["incoming_key"]), (working["zotero_key"], original["zotero_key"]))
        self.assertNotEqual(working["zotero_key"], article["zotero_key"])
        # raw 里跟着本行走的两样：文件名和「文件摘要:行号」；文献行带着的是根记录的。
        self.assertEqual(("second-b.ris", "second-a.ris"), (working_raw["source_file"], root_raw["source_file"]))
        self.assertEqual(f"{row['digest']}:{row['row_index']}", working_raw["_fallback_id"])
        self.assertNotEqual(root_raw["_fallback_id"], working_raw["_fallback_id"])
        # 原始副本 = 工作副本去掉 source_file、换回键。
        self.assertEqual({k: v for k, v in working_raw.items() if k != "source_file"}, original_raw)
        self.assertEqual({k: v for k, v in working.items() if k not in ("zotero_key", "raw_json")},
                         {k: v for k, v in original.items() if k not in ("zotero_key", "raw_json")})
        self.assertEqual(self.parsed[row["id"]]["article_json"], working)
        self.assertEqual(self.parsed[row["id"]]["original_json"], original)

    def test_linked_record_with_its_own_article_row_is_rebuilt_from_that_row(self):
        """链到别人的文献上、自己另有一行文献的记录：取自己那一行，不是所指的那一行。"""
        rid = self.roles["linked_own_row"]
        with closing(workflow.connect(self.golden, read_only=True)) as conn:
            row = joined_rows(conn)[rid]
            pointed = conn.execute("SELECT abstract, is_duplicate_of FROM articles WHERE zotero_key=?",
                                   (_article(7).zotero_key,)).fetchone()
        self.assertEqual(("other-db-7",), (row["zotero_key"],))
        self.assertEqual(OTHER_ABSTRACT, row["abstract"])
        self.assertEqual(_article(7).abstract, pointed["abstract"])
        self.assertEqual(self.parsed[rid]["article_json"], imports.rebuilt_copies(row, row)[0])
        self.assertEqual(self.parsed[rid]["original_json"], imports.rebuilt_copies(row, row)[1])

    def test_unreadable_article_raw_json_is_reported(self):
        record = {"digest": "d", "row_index": 1, "filename": "f.ris", "incoming_key": "a", "staged_key": "a"}
        with self.assertRaises(ValueError) as caught:
            imports.rebuilt_copies(record, {"zotero_key": "a", "raw_json": "{"})
        self.assertIn("unreadable raw_json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
