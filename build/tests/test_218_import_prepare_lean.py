# -*- coding: utf-8 -*-
"""往大库里再导入时「准备」提速（IMPORT_PREPARE_LEAN）：结果一个字不变。

库里有激活记录（同一 DOI 有创建时刻并列的、有同一暂存键并列的、文献行后来被改过的、
两个来源）、也有一直暂存的记录，这时再导入一批有重复、有键命中、有暂存键命中、有
身份冲突的新文献——开关开着和关着两间库逐表逐行相同，返回的汇总也相同。

记录编号和时间戳在两间库里都必须一样，逐行比对才比得了：``uuid.uuid4`` 和两个
``now`` 都固定成同一递增序列（每间库从头数）。第一次导入一间空任务也一样比。
DOI / 题名规范化另有随机池对照：开关开着和关着逐字相同。
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
import uuid as uuid_mod
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_source_record_copies import _parsed  # noqa: E402

import custom_backend.main as main_mod  # noqa: E402
from coscreen import db as db_mod  # noqa: E402
from coscreen import dedup as dedup_mod  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import review_identity as identity_mod  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen.models import Article  # noqa: E402

T0 = "2026-01-01T00:00:00+00:00"


class _Deterministic:
    """每间库一份：uuid 与时刻都按同一序列生成，两间库写下的标识完全一致。"""

    def __init__(self):
        self.uuids = 0
        self.ticks = 0

    def uuid4(self):
        self.uuids += 1
        return uuid_mod.UUID(int=self.uuids)

    def now(self):
        self.ticks += 1
        return "2026-01-01T00:%02d:%02d.000000+00:00" % (self.ticks // 60, self.ticks % 60)


def payload(key, title, doi, *, authors="Doe, Jane"):
    return store.dumps({
        "zotero_key": key, "item_type": "JOUR", "title": title, "authors": authors,
        "journal": "J", "year": 2020, "doi": doi, "abstract": "A. " * 10, "url": "",
        "source_format": "ris", "raw_json": "{}", "content_hash": ""})


def build_library(db: Path, *, blank: bool) -> None:
    """一间「已经导入过一批」的库。

    两个来源；激活 32 条（每 10 条创建时刻并列一块，其中第 3、4 条同一 DOI 且并列；
    第 10 条的文献行随后被改过标题；最后两条同一 DOI，排在前面那条是重复行）；
    暂存 5 条（0、1 同一导入键不同暂存键且并列；
    2、3 同一 DOI 且并列；4 已链接到 0）；blank=True 时激活记录的两份副本按
    ACTIVATED_COPIES_NOT_STORED 的样子清成空串。
    """
    db_mod.init_db(str(db))
    store.migrate(db)
    rows, members, arts = [], [], []
    for index in range(30):
        rid = "old-%02d" % index
        key = "old-%02d" % index
        doi = "10.9/twin" if index in (3, 4) else "10.9/old-%02d" % index
        title = "Old report number %d" % index
        block = index // 10
        stamp = "2025-01-01T00:%02d:00.000+00:00" % block
        # 同一 DOI 并列的两条（第 3、4 条）行号故意反转：创建时刻并列时
        # 「只认先导入的那条」按第几文件、文件里行号裁决，不落记录编号。
        row_no = index + 1
        if index == 3:
            row_no = 4
        elif index == 4:
            row_no = 3
        body = "" if blank else payload(key, title, doi)
        rows.append((rid, "s1" if index % 2 else "s2", "d-old-%02d" % index, row_no,
                     "old.ris", body, body, key, key, key, None,
                     ("new", "exact_key", "exact_doi")[index % 3], "active", stamp))
        members.append(("old", rid, 0))
        arts.append((key, "JOUR", title, "Doe, Jane", "J", 2020, doi, "A. " * 10, "",
                     "ris", "{}", "", None, index + 1))
    for index in range(5):
        rid = "st-%d" % index
        key = "st-%d" % index
        doi = "10.9/st-twin" if index in (2, 3) else "10.9/st-%d" % index
        incoming = "st-shared" if index in (0, 1) else key
        # 第 4 条已链接到第 0 条（同键并入的暂存记录）；同 DOI 并列的两条（2、3）
        # 行号也故意反转——「只认先导入的那条」按文件行号裁决，不落记录编号。
        linked = "st-0" if index == 4 else None
        row_no = index + 1
        if index == 2:
            row_no = 4
        elif index == 3:
            row_no = 3
        body = payload(key, "Staged report number %d" % index, doi)
        rows.append((rid, "s1", "d-st-%d" % index, row_no, "st.ris", body, body,
                     incoming, key, linked, None, "new", "staged", T0))
        members.append(("old", rid, 0))
    # 同一 DOI 排在前面的一行自己反而是重复行：查重页可以把后导入的那条留作
    # 保留行（old-31），先导入的 old-30 链到它上面。再导入这一 DOI 时要比的是
    # 保留行，不是排在前面那条。
    for index in (30, 31):
        rid = key = "old-%02d" % index
        doi, title = "10.9/kept-later", "Old report number %d" % index
        body = "" if blank else payload(key, title, doi)
        rows.append((rid, "s1", "d-old-%02d" % index, index + 1, "old.ris", body, body,
                     key, key, key, None, "new", "active", T0))
        members.append(("old", rid, 0))
        arts.append((key, "JOUR", title, "Doe, Jane", "J", 2020, doi, "A. " * 10, "",
                     "ris", "{}", "", "old-31" if index == 30 else None, index + 1))
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) "
                     "VALUES('s1','s1','s1',1,?)", (T0,))
        conn.execute("INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) "
                     "VALUES('s2','s2','s2',1,?)", (T0,))
        conn.execute("INSERT INTO workflow_import_batches VALUES(?,?,?,?,?,?,?)",
                     ("old", "u", "old-h", "batch", 0, "activated", T0))
        conn.executemany(
            "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,"
            "original_json,article_json,incoming_key,staged_key,canonical_key,"
            "target_record_id,outcome,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.executemany("INSERT INTO workflow_import_members VALUES(?,?,?)", members)
        conn.executemany(
            "INSERT INTO articles(zotero_key,item_type,title,authors,journal,year,doi,abstract,"
            "url,source_format,raw_json,content_hash,is_duplicate_of,import_order) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", arts)
        # 文献行后来被人改过：stored 形态的记录还留着导入时的副本，blank 形态的
        # 记录没有副本、只能按改后的文献行现建——两种形态各自的口径都要两路一致。
        # old-19 连 DOI 一起改了：副本里的旧 DOI 与文献行的新 DOI 脱钩，blank 形态
        # 的记录 DOI 只能跟着文献行走。old-01 是一条重复行（指向 old-00）。
        conn.execute("UPDATE articles SET title='Changed title number 9' WHERE zotero_key='old-09'")
        conn.execute("UPDATE articles SET journal='Changed J', doi='10.9/changed-19' "
                     "WHERE zotero_key='old-19'")
        conn.execute("UPDATE articles SET is_duplicate_of='old-00' WHERE zotero_key='old-01'")
        conn.commit()


def batch_one() -> list[dict]:
    """新的一小批：同 DOI 重复激活行、键命中、暂存键命中、暂存 DOI 命中、同批同 DOI、
    同键不同内容（身份冲突）、全新。"""
    articles = [
        Article(zotero_key="fresh-0", title="Old report number 0", doi="10.9/old-00",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="old-01", title="Brand new study about heat", doi="10.9/brand-new",
                authors="Doe, Jane", year=2021, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="st-shared", title="Staged report number 2", doi="10.9/st-2-x",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="another-3", title="Staged report number 3", doi="10.9/st-twin",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="pair-4", title="Pair report four", doi="10.9/pair",
                authors="Doe, Jane", year=2022, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="pair-5", title="Pair report four", doi="10.9/pair",
                authors="Doe, Jane", year=2022, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="old-05", title="Totally different paper five", doi="10.9/other-5",
                authors="Row, Ada", year=1999, journal="K", item_type="JOUR",
                abstract="B. " * 10, source_format="ris"),
        Article(zotero_key="fresh-7", title="Fresh number seven", doi="10.9/fresh-7",
                authors="Doe, Jane", year=2023, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="fresh-8", title="Fresh number eight", doi="",
                authors="Doe, Jane", year=2023, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="fresh-9", title="Fresh number nine", doi="10.9/fresh-9",
                authors="Doe, Jane", year=2023, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="changed-hit", title="Changed title number 19", doi="10.9/changed-19",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="dup-hit", title="Old report number 1", doi="10.9/dup-miss",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="twin-hit", title="Old report number 3", doi="10.9/twin",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        # 题名和那条重复行（old-30）一样、和保留行（old-31）不一样：比的对象选错，
        # 「要人工核验」就变成了「同一报告」。
        Article(zotero_key="kept-later-hit", title="Old report number 30", doi="10.9/kept-later",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
        Article(zotero_key="content-hit", title="Staged report number 0", doi="",
                authors="Doe, Jane", year=2020, journal="J", item_type="JOUR",
                abstract="A. " * 10, source_format="ris"),
    ]
    return [_parsed("new.ris", "d-new", articles)]


def batch_again() -> list[dict]:
    """同一个文件再导一次（只登记重复证据），后面跟两条新文献。"""
    again = _parsed("new.ris", "d-new", [Article(
        zotero_key="fresh-%d" % index, title="Fresh number %d" % index,
        authors="Doe, Jane", year=2023, journal="J", item_type="JOUR",
        abstract="A. " * 10, source_format="ris") for index in (7, 8, 9)])
    extra = _parsed("again.ris", "d-again", [Article(
        zotero_key="fresh-%d" % index, title="Fresh number %d again" % index,
        doi="10.9/fresh-%d-again" % index, authors="Doe, Jane", year=2024, journal="J",
        item_type="JOUR", abstract="A. " * 10, source_format="ris") for index in (10, 11)])
    return [again, extra]


def batch_third() -> list[dict]:
    """第三批：键命中上一批刚写下的新行（暂存键命中走本批新行）。"""
    return [_parsed("third.ris", "d-third", [Article(
        zotero_key="fresh-10", title="Fresh number 10 once more", doi="",
        authors="Doe, Jane", year=2024, journal="J", item_type="JOUR",
        abstract="A. " * 10, source_format="ris")])]


#: prepare 会写（或该为空）的业务表。基建表（workflow_migrations 的迁移时刻、
#: init_db 种子里的真时钟行）不随导入输入变化，也不在比对里。
TABLES = (
    "articles", "workflow_source_records", "workflow_import_batches",
    "workflow_import_files", "workflow_import_members", "workflow_import_metadata",
    "workflow_import_candidates", "workflow_import_candidate_members",
    "workflow_import_batch_meta", "workflow_import_file_meta",
    "workflow_import_occurrences", "workflow_import_identity_events",
    "workflow_import_state",
)


def library_rows(db: Path) -> dict:
    with closing(sqlite3.connect(str(db))) as conn:
        return {name: list(conn.execute('SELECT * FROM "%s"' % name))
                for name in sorted(TABLES)}


class LeanMatchesOld(unittest.TestCase):
    """同一份输入在开关开着和关着两种做法下的两间库逐表逐行相同。"""

    def _one_library(self, tmp: str, name: str, *, blank: bool, first_import: bool) -> list[dict]:
        db = Path(tmp) / ("%s.db" % name)
        det = _Deterministic()
        summaries = []
        with mock.patch.object(runtime_switches, "IMPORT_PREPARE_LEAN", self._lean), \
                mock.patch("uuid.uuid4", det.uuid4), \
                mock.patch.object(store, "now", det.now), \
                mock.patch.object(identity_mod, "now", det.now):
            if first_import:
                db_mod.init_db(str(db))
                store.migrate(db)
            else:
                build_library(db, blank=blank)
            batches = ([[_parsed("big.ris", "d-big", [Article(
                zotero_key="k-%04d" % index, title="First import study number %d" % index,
                doi="10.10/first-%04d" % index, authors="Doe, Jane", year=2020,
                journal="J", item_type="JOUR", abstract="A. " * 10, source_format="ris")
                for index in range(10000)])]] if first_import
                else [batch_one(), batch_again(), batch_third()])
            for number, files in enumerate(batches):
                with closing(workflow.connect(db)) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    summaries.append(store.prepare(
                        conn, files, batch_id="run-b%d" % number, history_id="h",
                        owner_id="u", import_type="single", protected=False,
                        title_groups=main_mod._title_review_groups, progress_callback=None))
        return summaries

    def _check(self, *, blank: bool, first_import: bool = False):
        with tempfile.TemporaryDirectory(prefix="rf_import_prepare_lean_") as tmp:
            self._lean = False
            old = self._one_library(tmp, "old", blank=blank, first_import=first_import)
            self._lean = True
            new = self._one_library(tmp, "new", blank=blank, first_import=first_import)
            self.assertEqual(library_rows(Path(tmp) / "old.db"),
                             library_rows(Path(tmp) / "new.db"))
        self.assertEqual(old, new)

    def test_blank_library_small_batch_against_big_library(self):
        self._check(blank=True)

    def test_stored_copies_small_batch_against_big_library(self):
        self._check(blank=False)

    def test_first_import_into_an_empty_task(self):
        self._check(blank=True, first_import=True)


class NormalizationUnchanged(unittest.TestCase):
    """规范化快速路径：随机池里每个 DOI、每个题名，开关开着关着逐字相同。"""

    def test_doi_and_title_keys_match_letter_for_letter(self):
        dois = ["", "10.9/Plain", "HTTPS://DOI.ORG/10.9/Prefixed.", "doi:10.9/colon,",
                "10.1002/(issn)1545-7249", "10.9/​zero​width", "１０.９/ＦＵＬＬ",
                "10.9/中 文 DOI。", "10.9/tail)punct", "  10.9/spaces  ", "10.9/MiXeD#Case"]
        titles = ["", "A Plain Title", "数字阅读（综述）", "A title: with punctuation!",
                  "Zero​width title", "ＦＵＬＬＷＩＤＴＨ ＴＩＴＬＥ", "  spaces  everywhere  ",
                  "Editorial notes from the board: volume 3", "MiXeD Case TITLE."]
        with mock.patch.object(runtime_switches, "IMPORT_PREPARE_LEAN", True):
            lean = ([store._norm_doi(value) for value in dois] +
                    [dedup_mod.normalize_title_candidate(value) for value in titles])
        with mock.patch.object(runtime_switches, "IMPORT_PREPARE_LEAN", False):
            old = ([store._norm_doi(value) for value in dois] +
                   [dedup_mod.normalize_title_candidate(value) for value in titles])
        self.assertEqual(old, lean)


if __name__ == "__main__":
    unittest.main()
