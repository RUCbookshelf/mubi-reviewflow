# -*- coding: utf-8 -*-
"""2.1.5 Wave G1/W3 · 检索式管理后端钉子（专属新文件，撤实现必红）。

覆盖方案书 W3 红钉清单：
1. translate 纯函数形状钉（PubMed→ERIC/WoS 各 ≥4 例 + 不可译项降级）；
2. preview-counts 仅 PubMed/ERIC 两域 + 单库失败降级（永不 500）；
   2.1.5 安全修复补钉：items+strategies 去重合计上限 10（超限 400
   ``search_strategy.preview_too_many`` 且零出站；同项重复按 1 计；10 项
   边界通过）——撤闸必红（无上限时普通成员一次请求可触发任意多次逐项
   串行出站，终审探针实测 300 次）；
3. 快照不可变（内容列改写/删除被 SQLite 触发器拒绝；命中数回填是唯一写）；
4. 状态机钉（draft→final→historical 版本链；final/historical 不可删、
   不可回退编辑；revise 开新草稿）；
5. 迁移钉（行数守恒 / 幂等二跑 / 备份存在且校验 / 旧文件未动 / 字段映射）；
6. 权限钉（成员读 200、写 403）；
7. 附录导出与 PRISMA 预填（只读返回、公式注入防护）；
8. 既有 test_w3_living_review_pubmed 零回归由该套件自身保证（本文件不重复）。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
fixture = tempfile.TemporaryDirectory(prefix="rf_215_w3_strategy_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import search_strategy as core  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import search_strategy_api  # noqa: E402
from custom_backend.eric_search_api import EricSearchError  # noqa: E402
from custom_backend.main import DATA_DIR, app  # noqa: E402


# ---------------------------------------------------------------------------
# 1. translate 纯函数钉（直接调用，不经 HTTP）
# ---------------------------------------------------------------------------

class TranslatePins(unittest.TestCase):
    def _by_db(self, payload):
        return {entry["database"]: entry for entry in payload["strategies"]}

    def test_four_plus_pubmed_to_eric_wos_shapes(self):
        cases = [
            ('"network meta-analysis"[tiab]',
             '(title:("network meta-analysis") OR description:("network meta-analysis"))',
             'TS=("network meta-analysis")', False),
            ("cancer[ti] AND therapy[ab]",
             "(title:(cancer) AND description:(therapy))",
             "(TI=(cancer) AND AB=(therapy))", False),
            ("Smith[au] AND 2020[dp]",
             "(author:(Smith) AND pubdate:(2020))",
             "(AU=(Smith) AND PY=(2020))", False),
            ("(living review[tiab] OR update[tiab]) AND review[pt]",
             "((((title:(living) OR description:(living)) AND"
             " (title:(review) OR description:(review))) OR"
             " (title:(update) OR description:(update)))"
             " AND publicationtype:(review))",
             "(((TS=(living) AND TS=(review)) OR TS=(update)) AND DT=(review))",
             True),
        ]
        for query, eric, wos, degraded in cases:
            with self.subTest(query=query):
                payload = core.translate_pubmed_query(query)
                by_db = self._by_db(payload)
                self.assertEqual(by_db["pubmed"]["query_text"], query)
                self.assertTrue(by_db["pubmed"]["url"].startswith(
                    "https://pubmed.ncbi.nlm.nih.gov/?term="))
                self.assertEqual(by_db["eric"]["query_text"], eric)
                self.assertEqual(by_db["wos"]["query_text"], wos)
                self.assertEqual(by_db["eric"]["degraded"], degraded)
                self.assertIn("https://eric.ed.gov/?q=", by_db["eric"]["url"])
                self.assertEqual(by_db["wos"]["url"], "")

    def test_pubmed_left_to_right_precedence_is_parenthesized(self):
        """P4：PubMed 同级左结合；输出必须显式括号，不能靠目标库的 AND 优先级。"""
        payload = core.translate_pubmed_query("a[tiab] OR b[tiab] AND c[tiab]")
        by_db = self._by_db(payload)
        self.assertEqual(
            by_db["eric"]["query_text"],
            "(((title:(a) OR description:(a)) OR"
            " (title:(b) OR description:(b))) AND"
            " (title:(c) OR description:(c)))")
        self.assertEqual(by_db["wos"]["query_text"],
                         "((TS=(a) OR TS=(b)) AND TS=(c))")
        self.assertFalse(by_db["eric"]["degraded"])
        # 未加引号的多词 + 字段标签：保留 AND 但显式降级提示短语歧义
        implicit = self._by_db(core.translate_pubmed_query("living review[tiab]"))
        self.assertIn(" AND ", implicit["eric"]["query_text"])
        self.assertTrue(implicit["eric"]["degraded"])
        self.assertIn({"code": "search_strategy.implicit_phrase_ambiguous",
                       "params": {"database": "eric"}},
                      implicit["eric"]["warnings"])
        # NOT 只有二元形态可转写；一元/前导 NOT 在 PubMed/WoS 均非法 → 原样降级
        binary = self._by_db(core.translate_pubmed_query("a[tiab] NOT b[tiab]"))
        self.assertEqual(
            binary["eric"]["query_text"],
            "((title:(a) OR description:(a)) NOT"
            " (title:(b) OR description:(b)))")
        unary = self._by_db(core.translate_pubmed_query("NOT a[tiab]"))
        self.assertTrue(unary["eric"]["degraded"])
        self.assertEqual(unary["eric"]["query_text"], "NOT a[tiab]")
        self.assertEqual(unary["eric"]["warnings"][0]["code"],
                         "search_strategy.query_incomplete")

    def test_trailing_operator_is_incomplete_not_silently_dropped(self):
        """R3-P1：'a[tiab] AND' 必须在解析阶段被判不完整，不能丢运算符。"""
        payload = core.translate_pubmed_query("a[tiab] AND")
        by_db = self._by_db(payload)
        for database in ("eric", "wos"):
            with self.subTest(database=database):
                entry = by_db[database]
                self.assertTrue(entry["degraded"])
                self.assertEqual(entry["query_text"], "a[tiab] AND")
                self.assertEqual(entry["warnings"][0]["code"],
                                 "search_strategy.query_incomplete")
        # 反向（前导运算符）同样不完整
        leading = self._by_db(core.translate_pubmed_query("OR a[tiab]"))
        self.assertTrue(leading["eric"]["degraded"])
        self.assertEqual(leading["eric"]["query_text"], "OR a[tiab]")

    def test_mesh_degrades_on_wos_with_structured_warning(self):
        payload = core.translate_pubmed_query('"Adult"[Mesh]')
        by_db = self._by_db(payload)
        self.assertEqual(by_db["eric"]["query_text"], 'subject:("Adult")')
        self.assertEqual(by_db["wos"]["query_text"], 'TS=("Adult")')
        self.assertTrue(by_db["wos"]["degraded"])
        self.assertIn({"code": "search_strategy.mesh_unmapped",
                       "params": {"database": "wos"}}, by_db["wos"]["warnings"])

    def test_unmappable_field_degrades_to_free_text(self):
        payload = core.translate_pubmed_query("cancer[cp] AND therapy[tiab]")
        by_db = self._by_db(payload)
        self.assertIn("cancer", by_db["eric"]["query_text"])
        self.assertTrue(by_db["eric"]["degraded"])
        self.assertTrue(by_db["wos"]["degraded"])
        codes = {w["code"] for w in payload["warnings"]}
        self.assertEqual(codes, {"search_strategy.field_unmapped"})

    def test_unbalanced_input_returns_original_with_warning(self):
        payload = core.translate_pubmed_query("(unbalanced[tiab]")
        by_db = self._by_db(payload)
        self.assertEqual(by_db["eric"]["query_text"], "(unbalanced[tiab]")
        self.assertTrue(by_db["eric"]["degraded"])
        self.assertEqual(by_db["eric"]["warnings"][0]["code"],
                         "search_strategy.query_unbalanced")

    def test_apostrophes_are_plain_characters_not_phrase_quotes(self):
        """终审 #48：PubMed 短语只用双引号；撇号（Alzheimer's/O'Brien）是
        词条普通字符，不得被判「引号不配对」而整体降级。"""
        # 带字段标签的单撇号词条：正常转写、零降级零警告
        payload = core.translate_pubmed_query("Alzheimer's[tiab]")
        by_db = self._by_db(payload)
        self.assertEqual(by_db["eric"]["query_text"],
                         "(title:(Alzheimer's) OR description:(Alzheimer's))")
        self.assertEqual(by_db["wos"]["query_text"], "TS=(Alzheimer's)")
        for database in ("eric", "wos"):
            self.assertFalse(by_db[database]["degraded"], database)
            self.assertEqual(by_db[database]["warnings"], [], database)
        # 作者字段同理
        au = self._by_db(core.translate_pubmed_query("O'Brien[au]"))
        self.assertEqual(au["eric"]["query_text"], "author:(O'Brien)")
        self.assertEqual(au["wos"]["query_text"], "AU=(O'Brien)")
        self.assertFalse(au["wos"]["degraded"])
        # 单个裸撇号词条照常转写
        bare = self._by_db(core.translate_pubmed_query("O'Brien"))
        self.assertEqual(bare["wos"]["query_text"], "TS=(O'Brien)")
        self.assertFalse(bare["wos"]["degraded"])
        # 双引号短语内含撇号：短语定界不受影响
        phrase = self._by_db(core.translate_pubmed_query(
            "\"women's health\"[tiab]"))
        self.assertEqual(phrase["wos"]["query_text"], 'TS=("women\'s health")')
        self.assertFalse(phrase["wos"]["degraded"])
        # 多个裸撇号词条相邻：保留隐式 AND + 短语歧义降级（与无撇号行为一致）
        both = self._by_db(core.translate_pubmed_query(
            "women's health AND menopause"))
        self.assertIn("TS=(women's)", both["wos"]["query_text"])
        self.assertIn(" AND ", both["wos"]["query_text"])
        self.assertTrue(both["wos"]["degraded"])
        self.assertIn({"code": "search_strategy.implicit_phrase_ambiguous",
                       "params": {"database": "wos"}},
                      both["wos"]["warnings"])
        # 未闭合**双引号**仍按 query_unbalanced 降级（撇号改动不得弱化该钉）
        unbalanced = self._by_db(core.translate_pubmed_query(
            '"heart failure[tiab]'))
        self.assertTrue(unbalanced["eric"]["degraded"])
        self.assertEqual(unbalanced["eric"]["warnings"][0]["code"],
                         "search_strategy.query_unbalanced")

    def test_quoted_phrase_field_tag_after_space_no_empty_operand(self):
        """终审 #49：引号短语与 [field] 之间的空格照常读取字段标签，
        不得把 [field] 解析成空操作数（title:()/TS=()）。"""
        spaced = self._by_db(core.translate_pubmed_query(
            '"heart failure" [tiab]'))
        tight = self._by_db(core.translate_pubmed_query(
            '"heart failure"[tiab]'))
        self.assertEqual(spaced["eric"]["query_text"],
                         tight["eric"]["query_text"])
        self.assertEqual(spaced["wos"]["query_text"],
                         tight["wos"]["query_text"])
        self.assertEqual(spaced["wos"]["query_text"], 'TS=("heart failure")')
        for database in ("eric", "wos"):
            self.assertFalse(spaced[database]["degraded"], database)
            self.assertEqual(spaced[database]["warnings"], [], database)
        # 短语后空格 + [ti]：字段跟随短语本身，不再漂移成 tiab
        ti = self._by_db(core.translate_pubmed_query('"heart failure" [ti]'))
        self.assertEqual(ti["eric"]["query_text"], 'title:("heart failure")')
        self.assertEqual(ti["wos"]["query_text"], 'TI=("heart failure")')
        self.assertFalse(ti["wos"]["degraded"])

    def test_bare_field_tag_or_empty_term_degrades_as_incomplete(self):
        """终审 #49：裸 [field]（空词条）/ 空引号词条不得生成空操作数，
        按既有 query_incomplete 口径整体降级原样返回。"""
        for query in ("[tiab] AND cancer", '""[tiab] OR x[tiab]'):
            with self.subTest(query=query):
                payload = core.translate_pubmed_query(query)
                by_db = self._by_db(payload)
                for database in ("eric", "wos"):
                    entry = by_db[database]
                    self.assertTrue(entry["degraded"], (database, entry))
                    self.assertEqual(entry["query_text"], query)
                    self.assertNotIn(":()", entry["query_text"])
                    self.assertNotIn("=()", entry["query_text"])
                    self.assertEqual(entry["warnings"][0]["code"],
                                     "search_strategy.query_incomplete")

    def test_dp_year_range_transcribes_and_other_shapes_degrade(self):
        """终审 #57：[dp] 年限区间 2010:2020 转目标库连字符区间；带月/日、
        斜杠等无法等价表达的形态必须降级 + 结构化警告，不得静默产出
        非法年份表达式。"""
        payload = core.translate_pubmed_query("cancer[tiab] AND 2010:2020[dp]")
        by_db = self._by_db(payload)
        self.assertEqual(by_db["wos"]["query_text"],
                         "(TS=(cancer) AND PY=(2010-2020))")
        self.assertFalse(by_db["wos"]["degraded"])
        self.assertEqual(by_db["wos"]["warnings"], [])
        self.assertEqual(by_db["eric"]["query_text"],
                         "((title:(cancer) OR description:(cancer))"
                         " AND pubdate:(2010-2020))")
        self.assertFalse(by_db["eric"]["degraded"])
        # 方括号前带空格的常见写法同样转区间（非引号分支本就跳空白）
        spaced = self._by_db(core.translate_pubmed_query(
            "cancer[tiab] AND 2010:2020 [dp]"))
        self.assertEqual(spaced["wos"]["query_text"],
                         "(TS=(cancer) AND PY=(2010-2020))")
        self.assertFalse(spaced["wos"]["degraded"])
        # 单年份（含引号形态）保持既有映射
        year = self._by_db(core.translate_pubmed_query('Smith[au] AND "2020"[dp]'))
        self.assertEqual(year["wos"]["query_text"], "(AU=(Smith) AND PY=(2020))")
        self.assertFalse(year["wos"]["degraded"])
        # 倒序区间（2020:2010）无法等价转写：降级 + 结构化警告
        # 带月/日/斜杠、PubMed 未定义的连字符区间形态：降级 + 结构化警告
        for query in ("cancer[tiab] AND 2020/01/01:2020/12/31[dp]",
                      "cancer[tiab] AND 2010-2020[dp]",
                      "cancer[tiab] AND 2020:2010[dp]"):
            with self.subTest(query=query):
                entry = self._by_db(core.translate_pubmed_query(query))["wos"]
                self.assertTrue(entry["degraded"], entry)
                self.assertIn({"code": "search_strategy.field_value_unmapped",
                               "params": {"field": "dp", "database": "wos"}},
                              entry["warnings"])
                self.assertIn("PY=(", entry["query_text"])

    def test_translate_is_pure_and_pico_generates_five_databases(self):
        payload = core.translate_pico([{
            "key": "population", "value": "adults",
            "synonyms": ["grown-ups"], "mesh_terms": ["Adult"],
        }])
        self.assertEqual([s["database"] for s in payload["strategies"]],
                         ["pubmed", "embase", "cochrane", "eric", "wos"])
        eric = next(s for s in payload["strategies"] if s["database"] == "eric")
        self.assertIn('subject:("Adult")', eric["query_text"])
        wos = next(s for s in payload["strategies"] if s["database"] == "wos")
        self.assertIn('TS=("grown-ups")', wos["query_text"])


# ---------------------------------------------------------------------------
# 2. 存储/状态机/迁移纯函数钉（直接操作 coscreen 模块）
# ---------------------------------------------------------------------------

class StoragePins(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf_w3_store_")
        self.dir = Path(self.tmp.name)
        self.conn = core.ensure_library(self.dir, migrate_legacy=False)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _draft(self, title="t", database="pubmed", query="q[tiab]"):
        return core.create_strategy(self.conn, {
            "title": title, "database": database, "query_text": query,
            "subscribe": True,
        }, actor="alice")

    def test_snapshot_content_is_immutable_but_counts_are_fillable(self):
        snapshot = core.create_snapshot(self.conn, {
            "pico": [{"key": "population", "value": "adults"}],
            "strategies": [{"database": "pubmed", "query_text": "q[tiab]"}],
            "make_current": True,
        }, actor="alice")
        digest = snapshot["content_sha256"]
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategy_snapshots SET pico_json = '[]' WHERE id = ?",
                    (snapshot["id"],))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute("DELETE FROM search_strategy_snapshots WHERE id = ?",
                                  (snapshot["id"],))
        filled = core.set_snapshot_counts(self.conn, snapshot["id"],
                                          {"pubmed": 42, "eric": None})
        self.assertEqual(filled["counts"], {"pubmed": 42})
        self.assertEqual(filled["counts_source"], "manual")
        self.assertEqual(filled["content_sha256"], digest)
        # 标记当前不改内容
        core.set_current_snapshot(self.conn, snapshot["id"])
        self.assertTrue(core.get_snapshot(self.conn, snapshot["id"])["is_current"])

    def test_state_machine_version_chain_and_delete_guards(self):
        first = self._draft("v1")
        self.assertEqual(first["status"], "draft")
        edited = core.update_draft(self.conn, first["id"], {"title": "v1 edited"})
        self.assertEqual(edited["title"], "v1 edited")

        finalized = core.finalize_strategy(self.conn, first["id"], {
            "executed_at": "2026-11-01", "hit_count": 10, "hit_source": "manual",
        })
        self.assertEqual(finalized["strategy"]["status"], "final")
        self.assertEqual(finalized["chain"], {"prev_id": None, "version": 1})

        # 定稿不可删、不可编辑、不可回退
        with self.assertRaises(core.SearchStrategyError) as caught:
            core.delete_draft(self.conn, first["id"])
        self.assertEqual(caught.exception.code, "final_not_deletable")
        with self.assertRaises(core.SearchStrategyError) as caught:
            core.update_draft(self.conn, first["id"], {"title": "nope"})
        self.assertEqual(caught.exception.code, "strategy_not_draft")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute("DELETE FROM search_strategies WHERE id = ?",
                                  (first["id"],))

        revised = core.revise_strategy(self.conn, first["id"], actor="alice")
        self.assertEqual(revised["status"], "draft")
        self.assertEqual(revised["version"], 2)
        self.assertEqual(revised["prev_id"], first["id"])

        second = core.finalize_strategy(self.conn, revised["id"], {
            "executed_at": "2026-11-08", "hit_count": 12,
        })
        self.assertEqual(second["strategy"]["status"], "final")
        self.assertEqual(second["strategy"]["version"], 2)
        self.assertEqual(second["strategy"]["prev_id"], first["id"])
        self.assertEqual(second["superseded"], [first["id"]])
        old = core.get_strategy(self.conn, first["id"])
        self.assertEqual(old["status"], "historical")
        # 版本链推进时旧定稿自动退订，订阅视图只留当前 final
        self.assertFalse(old["subscribe"])
        self.assertEqual([row["strategy_id"] for row in core.compat_records(self.conn)],
                         [second["strategy"]["id"]])
        # 历史条目允许手动重新订阅/退订（只影响订阅视图，不改证据）
        self.assertTrue(core.set_subscription(self.conn, first["id"], True)["subscribe"])
        target = core.resolve_check_target(self.conn, query_text="q[tiab]")
        self.assertEqual(target["id"], second["strategy"]["id"],
                         "check-now 回退必须命中当前 final，而非被顶替的历史条目")
        core.set_subscription(self.conn, first["id"], False)
        # 删除仍拒绝
        with self.assertRaises(core.SearchStrategyError) as caught:
            core.delete_draft(self.conn, first["id"])
        self.assertEqual(caught.exception.code, "final_not_deletable")
        # 草稿仍可删
        third = self._draft("scratch")
        core.delete_draft(self.conn, third["id"])
        with self.assertRaises(core.SearchStrategyError):
            core.get_strategy(self.conn, third["id"])

    def test_schema_is_not_rewritten_on_every_open(self):
        """R3-P7：ensure_library 二次打开不得再跑 DDL（读端点零 schema 写）。"""
        before = self.conn.execute("PRAGMA schema_version").fetchone()[0]
        again = core.ensure_library(self.dir, migrate_legacy=False)
        try:
            after = again.execute("PRAGMA schema_version").fetchone()[0]
        finally:
            again.close()
        self.assertEqual(before, after)

    def test_final_note_is_immutable(self):
        draft = self._draft()
        core.finalize_strategy(self.conn, draft["id"], {
            "executed_at": "2026-01-01", "note": "final note",
        })
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategies SET note = 'x' WHERE id = ?",
                    (draft["id"],))

    def test_final_evidence_is_immutable_against_check_cursor(self):
        """P1/P8：增量检查只推进订阅游标；定稿 executed_at/hit 字段只读。"""
        draft = self._draft()
        finalized = core.finalize_strategy(self.conn, draft["id"], {
            "executed_at": "2026-01-01", "hit_count": 9,
        })["strategy"]
        self.assertEqual(finalized["executed_at"], "2026-01-01")
        core.record_check(self.conn, draft["id"], fetched=3,
                          now="2026-11-08T12:00:00")
        checked = core.get_strategy(self.conn, draft["id"])
        self.assertEqual(checked["executed_at"], "2026-01-01",
                         "check-now 不得改写定稿证据日期")
        self.assertEqual(checked["hit_count"], 9)
        self.assertEqual(checked["last_run_date"], "2026-11-08")
        self.assertEqual(checked["last_count"], 3)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategies SET executed_at = '2026-12-31'"
                    " WHERE id = ?", (draft["id"],))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategies SET hit_count = 99 WHERE id = ?",
                    (draft["id"],))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategies SET version = 99 WHERE id = ?",
                    (draft["id"],))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategies SET prev_id = NULL WHERE id = ?",
                    (draft["id"],))

    def test_compat_upsert_reuses_row_and_preserves_evidence(self):
        """P6：迁移后的旧条目再 save-search 不得复制订阅行/改写证据。"""
        legacy = {
            "search_records": [{
                "database": "pubmed", "query_string": "b[tiab]\n",
                "last_run_date": "2024-01-01", "total_hits_last": 7,
                "saved_at": "2024-01-02T00:00:00",
            }],
            "history": [],
        }
        (self.dir / core.LEGACY_FILENAME).write_text(
            json.dumps(legacy), encoding="utf-8")
        core.migrate_legacy_saved_searches(self.dir, self.conn,
                                           now="2026-11-08T00:00:00")
        first = core.list_strategies(self.conn)[0]
        saved = core.compat_upsert(self.conn, database="pubmed",
                                   query_string="b[tiab]",
                                   last_run_date="2025-05-05",
                                   total_hits_last=0)
        rows = core.list_strategies(self.conn)
        self.assertEqual(len(rows), 1, "同库同检索式不得产生第二订阅行")
        self.assertEqual(rows[0]["id"], first["id"])
        self.assertEqual(rows[0]["last_run_date"], "2025-05-05")
        self.assertEqual(rows[0]["executed_at"], "2024-01-01",
                         "兼容层保存不得改写定稿证据日期")
        self.assertEqual(rows[0]["hit_count"], 7)
        self.assertEqual(saved["strategy_id"], first["id"])
        # P7：旧记录尾部空白不阻断 check-now 的精确匹配
        target = core.resolve_check_target(self.conn, query_text="b[tiab]")
        self.assertIsNotNone(target)
        self.assertEqual(target["id"], first["id"])

    def test_snapshot_note_and_strategy_fields_are_read_only(self):
        snapshot = core.create_snapshot(self.conn, {
            "pico": [], "strategies": [{"database": "pubmed",
                                        "query_text": "q[tiab]"}],
        }, actor="alice")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "UPDATE search_strategy_snapshots SET note = 'tampered'"
                    " WHERE id = ?", (snapshot["id"],))
        with self.assertRaises(core.SearchStrategyError) as caught:
            core.create_strategy(self.conn, {
                "title": "bad", "database": "pubmed",
                "query_text": "q[tiab]", "snapshot_id": 999999,
            }, actor="alice")
        self.assertEqual(caught.exception.code, "snapshot_not_found")

    def test_duplicate_legacy_rows_are_all_preserved(self):
        """P6 行数守恒：两条完全相同的旧记录也必须各落一行。"""
        record = {"database": "pubmed", "query_string": "dup[tiab]",
                  "last_run_date": "2024-01-01", "total_hits_last": 1,
                  "saved_at": "2024-01-02T00:00:00"}
        (self.dir / core.LEGACY_FILENAME).write_text(json.dumps({
            "search_records": [record, dict(record)], "history": [],
        }), encoding="utf-8")
        result = core.migrate_legacy_saved_searches(
            self.dir, self.conn, now="2026-11-08T00:00:00")
        self.assertEqual((result["rows_before"], result["rows_after"]), (2, 2))
        self.assertEqual(len(core.list_strategies(self.conn)), 2)
        second = core.migrate_legacy_saved_searches(
            self.dir, self.conn, now="2026-11-09T00:00:00")
        self.assertFalse(second["migrated"])
        self.assertEqual(len(core.list_strategies(self.conn)), 2)

    def test_legacy_migration_conserves_rows_and_is_idempotent(self):
        legacy = {
            "search_records": [
                {"database": "pubmed", "query_string": "a[tiab]",
                 "last_run_date": "2024-01-01", "total_hits_last": 5,
                 "saved_at": "2024-01-02T00:00:00"},
                {"database": "manual", "query_string": "b",
                 "last_run_date": "", "total_hits_last": 0,
                 "saved_at": "2024-02-02T00:00:00"},
            ],
            "history": [],
        }
        path = self.dir / core.LEGACY_FILENAME
        path.write_text(json.dumps(legacy), encoding="utf-8")
        before_bytes = path.read_bytes()

        first = core.migrate_legacy_saved_searches(self.dir, self.conn,
                                                   now="2026-11-08T00:00:00")
        self.assertTrue(first["migrated"])
        self.assertEqual((first["rows_before"], first["rows_migrated"],
                          first["rows_after"]), (2, 2, 2))
        rows = core.list_strategies(self.conn)
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["database"] for row in rows}, {"pubmed", "other"})
        self.assertTrue(all(row["status"] == "final" for row in rows))
        self.assertTrue(all(row["source"] == "legacy_subscription" for row in rows))
        self.assertTrue(all(row["subscribe"] for row in rows))
        by_query = {row["query_text"]: row for row in rows}
        self.assertEqual(by_query["a[tiab]"]["hit_count"], 5)
        self.assertEqual(by_query["a[tiab]"]["hit_source"], "manual")
        self.assertEqual(by_query["a[tiab]"]["executed_at"], "2024-01-01")
        self.assertEqual(by_query["a[tiab]"]["last_count"], 5)

        backup = self.dir / (core.LEGACY_FILENAME + core.LEGACY_BACKUP_SUFFIX)
        self.assertTrue(backup.is_file(), "迁移必须留下 .bak 备份")
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),
                         hashlib.sha256(before_bytes).hexdigest(),
                         "备份校验和必须与旧文件一致")
        self.assertEqual(path.read_bytes(), before_bytes, "旧文件必须原样保留")

        second = core.migrate_legacy_saved_searches(self.dir, self.conn,
                                                    now="2026-11-09T00:00:00")
        self.assertFalse(second["migrated"])
        self.assertEqual(len(core.list_strategies(self.conn)), 2,
                         "幂等二跑不得新增行")
        info = core.migration_info(self.conn)
        self.assertEqual(info["rows_before"], 2)
        self.assertEqual(info["rows_migrated"], 2)
        self.assertEqual(info["rows_after"], 2)
        self.assertTrue(info["migrated"])
        self.assertEqual(info["source"], "living_review.json")
        self.assertEqual(info["backup_sha256"], hashlib.sha256(
            before_bytes).hexdigest())


# ---------------------------------------------------------------------------
# 3. HTTP 端点钉（真实 TestClient）
# ---------------------------------------------------------------------------

def _make_user(prefix):
    username = f"{prefix}@example.test"
    user = auth_mod.create_user(username, f"{prefix}-Pass-2026!")
    return user, {"Authorization": "Bearer " +
                  auth_mod.create_access_token(user["id"], user["username"])}


class EndpointPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.owner, cls.auth = _make_user("w3strategy-owner")
        cls.member, cls.member_auth = _make_user("w3strategy-member")
        cls.outsider, cls.outsider_auth = _make_user("w3strategy-outsider")

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        response = self.client.post(
            "/api/tasks", json={"name": f"w3-strategy-{self._testMethodName}"},
            headers=self.auth)
        self.assertIn(response.status_code, (200, 201), response.text)
        self.task = response.json()["task_id"]
        self.base = f"/api/tasks/{self.task}/search-strategy"
        invite = self.client.post(
            f"/api/tasks/{self.task}/collaboration/invite",
            json={"username": self.member["username"], "role": "coder"},
            headers=self.auth)
        self.assertEqual(invite.status_code, 201, invite.text)

    def _create(self, **overrides):
        payload = {"title": "主检索式", "database": "pubmed",
                   "query_text": "network meta-analysis[tiab]"}
        payload.update(overrides)
        response = self.client.post(f"{self.base}/strategies",
                                    json=payload, headers=self.auth)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["strategy"]

    # ---- translate / preview -------------------------------------------
    def test_translate_endpoint_and_ambiguity(self):
        response = self.client.post(f"{self.base}/translate", headers=self.auth,
                                    json={"query_text": "cancer[tiab]"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["source"], "query_text")
        response = self.client.post(f"{self.base}/translate", headers=self.auth,
                                    json={"pico": [{"key": "population",
                                                    "value": "adults"}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["source"], "pico")
        both = self.client.post(f"{self.base}/translate", headers=self.auth,
                                json={"query_text": "x", "pico": []})
        self.assertEqual(both.status_code, 400)
        self.assertEqual(both.json()["detail"]["error_code"], "input_ambiguous")

    def test_preview_counts_only_two_domains_and_degrades(self):
        from unittest import mock

        with mock.patch.object(search_strategy_api, "count_pubmed_hits",
                               return_value=123) as pubmed, \
             mock.patch.object(search_strategy_api, "search_eric_preview",
                               return_value={"total_hits": 7}) as eric:
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.auth,
                json={"items": [
                    {"database": "pubmed", "query_text": "q1"},
                    {"database": "eric", "query_text": "q2"},
                    {"database": "wos", "query_text": "q3"},
                ]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["counts"], {"pubmed": 123, "eric": 7, "wos": None})
        self.assertEqual([row["status"] for row in body["results"]],
                         ["counted", "counted", "manual_required"])
        self.assertEqual(body["outbound"],
                         ["eutils.ncbi.nlm.nih.gov", "api.ies.ed.gov"])
        pubmed.assert_called_once()
        eric.assert_called_once()

        with mock.patch.object(
                search_strategy_api, "count_pubmed_hits",
                side_effect=search_strategy_api.PubmedCountError("down")), \
             mock.patch.object(
                search_strategy_api, "search_eric_preview",
                side_effect=EricSearchError("timeout", code="eric_timeout")):
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.auth,
                json={"items": [
                    {"database": "pubmed", "query_text": "q1"},
                    {"database": "eric", "query_text": "q2"},
                ]})
        self.assertEqual(response.status_code, 200, "单库失败绝不 500")
        results = {row["database"]: row for row in response.json()["results"]}
        self.assertEqual(results["pubmed"]["status"], "unavailable")
        self.assertEqual(results["pubmed"]["error_code"], "pubmed_unavailable")
        self.assertEqual(results["eric"]["status"], "unavailable")
        self.assertEqual(results["eric"]["error_code"], "eric_timeout")

    # ---- preview 条数闸门（2.1.5 安全修复 fix/2.1.5-sec1 F3） -----------
    def test_preview_too_many_items_rejected_zero_outbound(self):
        """F3 红钉：超限 → 400 结构化且零出站（去防护必红——无上限时终审
        探针实测 300 次逐项出站，上游限流/封 IP）。"""
        from unittest import mock

        calls = {"pubmed": 0, "eric": 0}

        def fake_pubmed(query, *, timeout=10.0, url_opener=None):
            calls["pubmed"] += 1
            return 1

        def fake_eric(query, page, *, timeout=10.0):
            calls["eric"] += 1
            return {"total_hits": 1}

        with mock.patch.object(search_strategy_api, "count_pubmed_hits",
                               fake_pubmed), \
             mock.patch.object(search_strategy_api, "search_eric_preview",
                               fake_eric):
            # 300 项（普通成员视角）→ 400 + 零出站
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.member_auth,
                json={"items": [{"database": "pubmed", "query_text": f"q{i}"}
                                for i in range(300)],
                      "timeout_seconds": 99999})
            self.assertEqual(response.status_code, 400, response.text)
            detail = response.json()["detail"]
            self.assertEqual(detail["error_code"], "preview_too_many", detail)
            self.assertEqual(detail["message_key"],
                             "search_strategy.preview_too_many", detail)
            self.assertEqual(detail["params"],
                             {"limit": 10, "requested": 300}, detail)
            self.assertEqual(calls, {"pubmed": 0, "eric": 0})

            # 边界：恰好 10 个不同项 → 200，出站恰 10 次
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.member_auth,
                json={"items": [{"database": "pubmed", "query_text": f"b{i}"}
                                for i in range(10)]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(response.json()["results"]), 10)
            self.assertEqual(calls, {"pubmed": 10, "eric": 0})

            # 去重：同一项重复 3 次按 1 计（出站 1 次、结果 1 条）
            calls.update(pubmed=0, eric=0)
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.member_auth,
                json={"items": [{"database": "pubmed", "query_text": "same"}] * 3})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(response.json()["results"]), 1)
            self.assertEqual(calls, {"pubmed": 1, "eric": 0})

            # items+strategies 合计去重后超限 → 400 + 零出站
            calls.update(pubmed=0, eric=0)
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.member_auth,
                json={"items": [{"database": "pubmed", "query_text": f"c{i}"}
                                for i in range(8)],
                      "strategies": [{"database": "eric", "query_text": f"d{i}"}
                                     for i in range(3)]})
            self.assertEqual(response.status_code, 400, response.text)
            self.assertEqual(response.json()["detail"]["error_code"],
                             "preview_too_many")
            self.assertEqual(calls, {"pubmed": 0, "eric": 0})

    # ---- 状态机 + 权限 ---------------------------------------------------
    def test_finalize_chain_and_delete_guard_via_http(self):
        first = self._create()
        response = self.client.put(f"{self.base}/strategies/{first['id']}",
                                   headers=self.auth,
                                   json={"note": "edited"})
        self.assertEqual(response.status_code, 200, response.text)
        finalized = self.client.post(
            f"{self.base}/strategies/{first['id']}/finalize",
            headers=self.auth,
            json={"executed_at": "2026-11-01", "hit_count": 10})
        self.assertEqual(finalized.status_code, 200, finalized.text)
        body = finalized.json()
        self.assertEqual(body["strategy"]["status"], "final")
        self.assertEqual(body["chain"], {"prev_id": None, "version": 1})

        deleted = self.client.delete(
            f"{self.base}/strategies/{first['id']}", headers=self.auth)
        self.assertEqual(deleted.status_code, 409)
        self.assertEqual(deleted.json()["detail"]["message_key"],
                         "search_strategy.final_not_deletable")

        revised = self.client.post(
            f"{self.base}/strategies/{first['id']}/revise", headers=self.auth)
        self.assertEqual(revised.status_code, 201, revised.text)
        new_id = revised.json()["strategy"]["id"]
        second = self.client.post(
            f"{self.base}/strategies/{new_id}/finalize", headers=self.auth,
            json={"executed_at": "2026-11-08", "hit_count": 12})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["strategy"]["version"], 2)
        self.assertEqual(second.json()["strategy"]["prev_id"], first["id"])

        listed = self.client.get(f"{self.base}/strategies",
                                 headers=self.auth).json()
        statuses = {row["id"]: row["status"] for row in listed["strategies"]}
        self.assertEqual(statuses[first["id"]], "historical")
        self.assertEqual(statuses[new_id], "final")

        # 历史条目允许重新订阅（版本链推进时已自动退订），但仍不可删
        subscribe = self.client.put(
            f"{self.base}/strategies/{first['id']}/subscribe",
            headers=self.auth, json={"subscribe": True})
        self.assertEqual(subscribe.status_code, 200, subscribe.text)
        self.assertTrue(subscribe.json()["strategy"]["subscribe"])
        delete_old = self.client.delete(
            f"{self.base}/strategies/{first['id']}", headers=self.auth)
        self.assertEqual(delete_old.status_code, 409)

    def test_member_read_but_write_forbidden(self):
        created = self._create()
        read = self.client.get(f"{self.base}/strategies", headers=self.member_auth)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertFalse(read.json()["can_manage"])
        self.assertEqual(len(read.json()["strategies"]), 1)

        write = self.client.post(f"{self.base}/strategies", headers=self.member_auth,
                                 json={"title": "member", "database": "pubmed",
                                       "query_text": "x[tiab]"})
        self.assertEqual(write.status_code, 403)
        self.assertEqual(write.json()["detail"]["error_code"], "write_forbidden")
        update = self.client.put(
            f"{self.base}/strategies/{created['id']}", headers=self.member_auth,
            json={"title": "hijack"})
        self.assertEqual(update.status_code, 403)
        finalize = self.client.post(
            f"{self.base}/strategies/{created['id']}/finalize",
            headers=self.member_auth, json={})
        self.assertEqual(finalize.status_code, 403)
        subscribe = self.client.put(
            f"{self.base}/strategies/{created['id']}/subscribe",
            headers=self.member_auth, json={"subscribe": True})
        self.assertEqual(subscribe.status_code, 403)

        # P3：兼容层 save-search 与统一库同一写闸（成员 403，不得绕过）
        compat_write = self.client.post(
            f"/api/tasks/{self.task}/living-review/save-search",
            headers=self.member_auth,
            json={"database": "pubmed", "query_string": "member[tiab]",
                  "last_run_date": "", "total_hits_last": 0})
        self.assertEqual(compat_write.status_code, 403, compat_write.text)
        self.assertEqual(compat_write.json()["detail"]["error_code"],
                         "write_forbidden")

        owner_read = self.client.get(f"{self.base}/strategies", headers=self.auth)
        self.assertTrue(owner_read.json()["can_manage"])

        # P9：非参与者在进入端点前由 require_user 拒绝，但 W3 路径错误体结构化
        outsider = self.client.get(f"{self.base}/strategies",
                                   headers=self.outsider_auth)
        self.assertEqual(outsider.status_code, 403, outsider.text)
        self.assertEqual(outsider.json()["detail"]["error_code"],
                         "task_forbidden")
        self.assertEqual(outsider.json()["detail"]["message_key"],
                         "search_strategy.task_forbidden")

    # ---- 快照 / 导出 / 预填 ---------------------------------------------
    def test_snapshot_round_trip_manual_count_and_to_strategy(self):
        created = self.client.post(f"{self.base}/snapshots", headers=self.auth, json={
            "pico": [{"key": "population", "value": "adults"}],
            "strategies": [
                {"database": "pubmed", "query_text": "a[tiab]"},
                {"database": "eric", "query_text": 'title:("a")'},
            ],
            "make_current": True,
        })
        self.assertEqual(created.status_code, 201, created.text)
        snapshot = created.json()["snapshot"]
        self.assertTrue(snapshot["is_current"])
        self.assertTrue(snapshot["content_sha256"])

        filled = self.client.put(
            f"{self.base}/snapshots/{snapshot['id']}/manual-count",
            headers=self.auth, json={"counts": {"pubmed": 99},
                                     "source": "hax"})
        self.assertEqual(filled.status_code, 200, filled.text)
        self.assertEqual(filled.json()["snapshot"]["counts"], {"pubmed": 99})
        self.assertEqual(filled.json()["snapshot"]["counts_source"], "manual",
                         "manual-count 的 counts_source 恒为 manual")
        self.assertEqual(filled.json()["snapshot"]["content_sha256"],
                         snapshot["content_sha256"])

        # 内容改写没有端点：快照列表只读；直接 SQL 改写由 StoragePins 覆盖。
        made = self.client.post(
            f"{self.base}/snapshots/{snapshot['id']}/to-strategy",
            headers=self.auth, json={"databases": ["pubmed"], "subscribe": True})
        self.assertEqual(made.status_code, 201, made.text)
        strategy = made.json()["strategies"][0]
        self.assertEqual(strategy["source"], "builder")
        self.assertEqual(strategy["snapshot_id"], snapshot["id"])
        self.assertTrue(strategy["subscribe"])

        bad = self.client.post(
            f"{self.base}/snapshots/{snapshot['id']}/to-strategy",
            headers=self.auth, json={"databases": ["wos"]})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["detail"]["error_code"], "databases_invalid")

        missing = self.client.put(
            f"{self.base}/snapshots/999999/current", headers=self.auth)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["detail"]["error_code"],
                         "snapshot_not_found")

    def test_appendix_and_prisma_prefill(self):
        first = self._create(query_text='=1+1[tiab]')
        self.client.post(f"{self.base}/strategies/{first['id']}/finalize",
                         headers=self.auth,
                         json={"executed_at": "2026-11-01", "hit_count": 5})
        text = self.client.get(f"{self.base}/appendix", headers=self.auth)
        self.assertEqual(text.status_code, 200, text.text)
        self.assertIn("=1+1", text.text)
        self.assertIn("命中数：5", text.text)
        csv_body = self.client.get(f"{self.base}/appendix",
                                   params={"format": "csv"}, headers=self.auth)
        self.assertEqual(csv_body.status_code, 200)
        self.assertIn("'=1+1", csv_body.text, "CSV 公式注入必须前置单引号")
        bad_format = self.client.get(f"{self.base}/appendix",
                                     params={"format": "pdf"}, headers=self.auth)
        self.assertEqual(bad_format.status_code, 400)

        prefill = self.client.post(f"{self.base}/prisma-prefill",
                                   headers=self.auth, json={})
        self.assertEqual(prefill.status_code, 200, prefill.text)
        body = prefill.json()
        self.assertEqual(body["filled"], 1)
        self.assertEqual(body["rows"][0]["source_type"], "database")
        self.assertEqual(body["rows"][0]["name"], "PubMed")
        self.assertEqual(body["rows"][0]["n"], 5)

    def test_storage_path_escape_is_503(self):
        """R4：库路径越出任务目录时与其它 storage_unavailable 同码（503）。"""
        from unittest import mock

        outside = Path(tempfile.gettempdir()) / "w3-outside-strategy.sqlite3"
        with mock.patch.object(search_strategy_api.core, "store_path",
                               return_value=outside):
            response = self.client.get(f"{self.base}/strategies",
                                       headers=self.auth)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "storage_unavailable")

    def test_storage_unavailable_is_always_503(self):
        """R3-P5：storage_unavailable 统一 503（不再 400/409 混用）。"""
        from unittest import mock

        with mock.patch.object(
                search_strategy_api.core, "ensure_library",
                side_effect=core.SearchStrategyError("storage_unavailable")):
            response = self.client.get(f"{self.base}/strategies",
                                       headers=self.auth)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "storage_unavailable")
        self.assertEqual(response.json()["detail"]["message_key"],
                         "search_strategy.storage_unavailable")

    def test_empty_library_appendix_is_structured_409(self):
        response = self.client.get(f"{self.base}/appendix", headers=self.auth)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["error_code"],
                         "no_final_strategies")

    def test_check_now_uses_subscription_cursor_not_evidence_date(self):
        """P1 配套：无 since_date 时取订阅游标 last_run_date，而非定稿 executed_at。"""
        from unittest import mock

        from custom_backend import living_review_plugin as lr_plugin

        self.client.post(
            f"/api/tasks/{self.task}/living-review/save-search",
            headers=self.auth,
            json={"database": "pubmed", "query_string": "cursor[tiab]",
                  "last_run_date": "2024-05-05", "total_hits_last": 0})
        with mock.patch.object(lr_plugin, "fetch_pubmed_updates",
                               return_value=[]) as fetch:
            response = self.client.post(
                f"/api/tasks/{self.task}/living-review/check-now",
                headers=self.auth, json={})
        self.assertEqual(response.status_code, 200, response.text)
        fetch.assert_called_once_with("cursor[tiab]", "2024-05-05")
        self.assertEqual(response.json()["since_date"], "2024-05-05")

    def test_check_now_pubmed_override_uses_its_own_date(self):
        from unittest import mock

        from custom_backend import living_review_plugin as lr_plugin

        endpoint = f"/api/tasks/{self.task}/living-review"
        saved = self.client.post(
            endpoint + "/save-search", headers=self.auth,
            json={"database": "pubmed", "query_string": "original[tiab]",
                  "last_run_date": "2024-05-05", "total_hits_last": 0})
        self.assertEqual(saved.status_code, 200, saved.text)
        strategy = saved.json()["search_records"][0]
        other = self.client.post(
            endpoint + "/save-search", headers=self.auth,
            json={"database": "pubmed", "query_string": "temporary[tiab]",
                  "last_run_date": "2024-07-07", "total_hits_last": 3})
        self.assertEqual(other.status_code, 200, other.text)
        records = other.json()["search_records"]
        selection = {"strategy_id": strategy["strategy_id"],
                     "query_string": "temporary[tiab]"}

        with mock.patch.object(lr_plugin, "fetch_pubmed_updates", return_value=[]) as fetch:
            missing_date = self.client.post(
                endpoint + "/check-now", headers=self.auth, json=selection)
            self.assertEqual(missing_date.status_code, 400, missing_date.text)
            fetch.assert_not_called()
            checked = self.client.post(
                endpoint + "/check-now", headers=self.auth,
                json={**selection, "since_date": "2024-01-01"})
        self.assertEqual(checked.status_code, 200, checked.text)
        fetch.assert_called_once_with("temporary[tiab]", "2024-01-01")
        self.assertIsNone(checked.json()["strategy_id"])
        self.assertEqual(checked.json()["search_records"], records)

        with mock.patch.object(lr_plugin, "fetch_pubmed_updates", return_value=[]) as fetch:
            matched = self.client.post(
                endpoint + "/check-now", headers=self.auth,
                json={"query_string": "temporary[tiab]"})
        self.assertEqual(matched.status_code, 200, matched.text)
        fetch.assert_called_once_with("temporary[tiab]", "2024-07-07")

    def test_check_now_eric_override_keeps_the_saved_scan_offset(self):
        from unittest import mock

        from custom_backend import eric_incremental_api as eric_inc

        original = 'title:("original")'
        temporary = 'title:("temporary")'
        strategy = self._create(database="eric", query_text=original, subscribe=True)
        other = self._create(database="eric", query_text=temporary, subscribe=True)
        endpoint = f"/api/tasks/{self.task}/living-review"
        selection = {"strategy_id": strategy["id"]}

        def snapshot(query, *, start):
            return {"source": "eric", "endpoint": eric_inc.eric.ERIC_API_URL,
                    "query": query, "total_hits": 10, "scanned": 1,
                    "start": start, "limit": 1, "unstable": 0, "truncated": True,
                    "remaining_hits": 9 - start, "scan_next": start + 1,
                    "records": []}

        with mock.patch.object(eric_inc, "fetch_eric_incremental", side_effect=snapshot) as fetch:
            first = self.client.post(
                endpoint + "/check-now", headers=self.auth,
                json={**selection, "query_string": f" {original} "})
            self.assertEqual(first.status_code, 200, first.text)
            override = self.client.post(
                endpoint + "/check-now", headers=self.auth,
                json={**selection, "query_string": temporary})
            self.assertEqual(override.status_code, 200, override.text)
            preview = self.client.get(
                endpoint + "/preview", headers=self.auth,
                params={**selection, "query": temporary})
            self.assertEqual(preview.status_code, 200, preview.text)
            resumed = self.client.post(endpoint + "/check-now", headers=self.auth, json=selection)
            self.assertEqual(resumed.status_code, 200, resumed.text)
            matched = self.client.post(
                endpoint + "/check-now", headers=self.auth,
                json={"source": "eric", "query_string": temporary})
            self.assertEqual(matched.status_code, 200, matched.text)

        self.assertEqual(fetch.call_args_list, [
            mock.call(original, start=0), mock.call(temporary, start=0),
            mock.call(temporary, start=1), mock.call(original, start=1),
            mock.call(temporary, start=0),
        ])
        self.assertIsNone(override.json()["strategy_id"])
        self.assertIsNone(preview.json()["strategy_id"])
        self.assertEqual(override.json()["search_records"], first.json()["search_records"])
        self.assertEqual(matched.json()["strategy_id"], other["id"])

    def _cursor_inflight_case(self, change):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest import mock
        from custom_backend import living_review_plugin as plugin

        endpoint = f"/api/tasks/{self.task}/living-review"
        original = "cursor-original[tiab]"
        saved = self.client.post(endpoint + "/save-search", headers=self.auth,
            json={"database": "pubmed", "query_string": original,
                  "last_run_date": "2024-05-05", "total_hits_last": 7})
        self.assertEqual(saved.status_code, 200, saved.text)
        sid = saved.json()["search_records"][0]["strategy_id"]
        started, release = Event(), Event()
        def fetch(query, since):
            self.assertEqual((query, since), (original, "2024-05-05"))
            started.set()
            self.assertTrue(release.wait(15))
            return [{"title": "Cursor result retained", "year": 2025,
                     "zotero_key": "PMID-12345678"}]
        def check():
            return self.client.post(endpoint + "/check-now", headers=self.auth,
                                    json={"strategy_id": sid})
        with mock.patch.object(core, "_now", return_value="2026-01-01T00:00:00+00:00"):
            with mock.patch.object(plugin, "fetch_pubmed_updates", side_effect=fetch):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(check)
                    try:
                        self.assertTrue(started.wait(15), "fetch did not start")
                        if change in ("edit", "aba"):
                            update = self.client.put(f"{self.base}/strategies/{sid}",
                                headers=self.auth, json={"query_text": "broader[tiab]"})
                            self.assertEqual(update.status_code, 200, update.text)
                            self.assertEqual(update.json()["strategy"]["last_run_date"], "")
                            self.assertIsNone(update.json()["strategy"]["hit_count"])
                            self.assertEqual(update.json()["strategy"]["hit_source"], "")
                            self.assertEqual(update.json()["strategy"]["hit_at"], "")
                            if change == "aba":
                                update = self.client.put(f"{self.base}/strategies/{sid}",
                                    headers=self.auth, json={"query_text": original})
                                self.assertEqual(update.status_code, 200, update.text)
                        else:
                            update = self.client.post(endpoint + "/save-search", headers=self.auth,
                                json={"database": "pubmed", "query_string": original,
                                      "last_run_date": "2024-06-06" if change == "new_date" else "2024-05-05",
                                      "total_hits_last": 0})
                            self.assertEqual(update.status_code, 200, update.text)
                    finally:
                        release.set()
                    response = future.result(timeout=30)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["cursor_advanced"])
        self.assertEqual(body["fetched"], 1)
        self.assertIsNotNone(body["import"])
        self.assertGreater(body["activated_new"] + body["pending_new"], 0)
        self.assertEqual(body["history_entry"]["fetched"], 1)
        current = next(row for row in body["search_records"] if row["strategy_id"] == sid)
        expected_date = {"same_date": "2024-05-05", "new_date": "2024-06-06"}.get(change, "")
        self.assertEqual(current["last_run_date"], expected_date)
        self.assertIsNone(current["last_fetched_count"])
        history = self.client.get(endpoint + "/history", headers=self.auth)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertTrue(any(item["fetched"] == 1 for item in history.json()["history"]))

    def test_pubmed_cursor_stale_after_query_edit_preserves_import(self):
        self._cursor_inflight_case("edit")

    def test_pubmed_cursor_stale_after_same_second_aba(self):
        self._cursor_inflight_case("aba")

    def test_pubmed_cursor_stale_after_same_date_manual_save(self):
        self._cursor_inflight_case("same_date")

    def test_pubmed_cursor_stale_after_new_date_manual_save(self):
        self._cursor_inflight_case("new_date")

    def test_pubmed_cursor_normal_check_and_explicit_retry(self):
        from unittest import mock
        from custom_backend import living_review_plugin as plugin
        endpoint = f"/api/tasks/{self.task}/living-review"
        saved = self.client.post(endpoint + "/save-search", headers=self.auth,
            json={"database":"pubmed", "query_string":"normal[tiab]",
                  "last_run_date":"2024-05-05", "total_hits_last":0})
        self.assertEqual(saved.status_code, 200, saved.text)
        sid = saved.json()["search_records"][0]["strategy_id"]
        with mock.patch.object(plugin, "fetch_pubmed_updates", return_value=[]):
            for _ in range(2):
                result = self.client.post(endpoint + "/check-now", headers=self.auth,
                    json={"strategy_id":sid, "since_date":"2024-01-01"})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertIs(result.json()["cursor_advanced"], True)
                self.assertEqual(result.json()["search_records"][0]["last_fetched_count"], 0)

    def test_check_now_old_path_matches_pubmed_only(self):
        """R3-P2：同文本的 embase 条目不得抢占旧客户端的 PubMed 检查。"""
        from unittest import mock

        from custom_backend import living_review_plugin as lr_plugin

        embase = self._create(database="embase", query_text="same[tiab]")
        self.client.post(f"{self.base}/strategies/{embase['id']}/finalize",
                         headers=self.auth,
                         json={"executed_at": "2026-01-01"})
        self.client.post(
            f"/api/tasks/{self.task}/living-review/save-search",
            headers=self.auth,
            json={"database": "pubmed", "query_string": "same[tiab]",
                  "last_run_date": "2024-06-06", "total_hits_last": 0})
        with mock.patch.object(lr_plugin, "fetch_pubmed_updates",
                               return_value=[]) as fetch:
            response = self.client.post(
                f"/api/tasks/{self.task}/living-review/check-now",
                headers=self.auth, json={"query_string": "same[tiab]"})
        self.assertEqual(response.status_code, 200, response.text)
        fetch.assert_called_once_with("same[tiab]", "2024-06-06")
        self.assertEqual(response.json()["source"], "pubmed")

    def test_check_now_dispatches_by_library_database(self):
        """W3→W4 换钉（plan §〇.6「钉随行为」）：ERIC 条目分派到 ERIC 通道。

        旧钉断言「ERIC 条目 409 eric_incremental_pending」是 W3 当波占位行为；
        W4 落地后同批替换为等强度新钉：源分派正确 + 零 PubMed 出站（注入
        快照）+ 未知 id 仍 404。
        """
        from unittest import mock

        from custom_backend import eric_incremental_api as eric_inc
        from custom_backend import living_review_plugin as lr_plugin
        from custom_backend.eric_search_api import doc_to_article

        eric = self._create(database="eric", query_text='title:("adults")')
        article = doc_to_article({
            "id": "EJ5550001", "title": "ERIC dispatch pin",
            "author": ["Doe, Jane"], "description": "abstract",
            "publicationdateyear": "2024", "source": "Journal",
            "url": "https://eric.ed.gov/?id=EJ5550001",
            "publicationtype": ["Journal Articles"],
        })
        snapshot = {
            "source": "eric", "endpoint": "https://api.ies.ed.gov/eric/",
            "query": 'title:("adults")', "total_hits": 1, "scanned": 1,
            "limit": eric_inc.ERIC_INCREMENT_LIMIT, "unstable": 0,
            "truncated": False, "records": [article],
        }
        with mock.patch.object(eric_inc, "fetch_eric_incremental",
                               return_value=snapshot) as eric_fetch, \
             mock.patch.object(lr_plugin, "fetch_pubmed_updates") as pubmed_fetch:
            response = self.client.post(
                f"/api/tasks/{self.task}/living-review/check-now",
                headers=self.auth, json={"strategy_id": eric["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["source"], "eric")
        self.assertEqual(body["fetched"], 1)
        self.assertEqual(body["query_string"], 'title:("adults")')
        eric_fetch.assert_called_once()
        pubmed_fetch.assert_not_called()

        missing = self.client.post(
            f"/api/tasks/{self.task}/living-review/check-now",
            headers=self.auth, json={"strategy_id": 999999})
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(missing.json()["detail"]["message_key"],
                         "search_strategy.strategy_not_found")

    # ---- 迁移经 HTTP 触发 ------------------------------------------------
    def test_migration_runs_on_first_endpoint_access(self):
        info = tasks_mod.find_task(self.task, DATA_DIR)
        self.assertIsNotNone(info)
        legacy = {
            "search_records": [
                {"database": "pubmed", "query_string": "legacy[tiab]",
                 "last_run_date": "2024-03-01", "total_hits_last": 8,
                 "saved_at": "2024-03-02T00:00:00"},
            ],
            "history": [{"when": "2024-03-02", "source": "pubmed"}],
        }
        legacy_path = Path(info.dir) / core.LEGACY_FILENAME
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
        before = legacy_path.read_bytes()

        listed = self.client.get(f"{self.base}/strategies", headers=self.auth)
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(body["counts"]["total"], 1)
        self.assertEqual(body["strategies"][0]["query_text"], "legacy[tiab]")
        self.assertEqual(body["strategies"][0]["source"], "legacy_subscription")
        self.assertEqual(body["migration"]["rows_before"], 1)
        self.assertEqual(body["migration"]["rows_migrated"], 1)
        self.assertEqual(body["migration"]["rows_after"], 1)

        compat = self.client.get(
            f"/api/tasks/{self.task}/living-review/search-records",
            headers=self.auth).json()
        self.assertEqual(len(compat["search_records"]), 1)
        record = compat["search_records"][0]
        self.assertEqual(record["database"], "pubmed")
        self.assertEqual(record["query_string"], "legacy[tiab]")
        self.assertEqual(record["last_run_date"], "2024-03-01")
        self.assertEqual(record["total_hits_last"], 8)

        # 二跑不新增；旧文件未动；备份存在
        again = self.client.get(f"{self.base}/strategies", headers=self.auth)
        self.assertEqual(len(again.json()["strategies"]), 1)
        self.assertEqual(legacy_path.read_bytes(), before)
        backup = Path(info.dir) / (core.LEGACY_FILENAME
                                   + core.LEGACY_BACKUP_SUFFIX)
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_bytes(), before)

        # 活体综述 save-search 兼容层写入同一库
        saved = self.client.post(
            f"/api/tasks/{self.task}/living-review/save-search",
            headers=self.auth,
            json={"database": "pubmed", "query_string": "new[tiab]",
                  "last_run_date": "2025-01-01", "total_hits_last": 0})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(len(saved.json()["search_records"]), 2)

    def test_mismatched_legacy_backup_is_409_and_marker_unset(self):
        """终审 #27（负向钉）：任务目录预置内容不一致的 .bak → 409
        legacy_backup_failed（非 503）、幂等标记未置、迁移轨迹零行；
        移除 .bak 后重试迁移成功。撤掉 sha 校验（search_strategy.py 的
        backup_sha != source_sha 分支）此钉必红。"""
        info = tasks_mod.find_task(self.task, DATA_DIR)
        self.assertIsNotNone(info)
        legacy = {"search_records": [
            {"database": "pubmed", "query_string": "bad[tiab]",
             "last_run_date": "2024-01-01", "total_hits_last": 3,
             "saved_at": "2024-01-02T00:00:00"}], "history": []}
        legacy_path = Path(info.dir) / core.LEGACY_FILENAME
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
        backup_path = Path(info.dir) / (core.LEGACY_FILENAME
                                        + core.LEGACY_BACKUP_SUFFIX)
        backup_path.write_text('{"search_records": []}', encoding="utf-8")

        # 两次访问均 409（标记未置 → 每次打开重抛，无静默自愈）
        for attempt in (1, 2):
            blocked = self.client.get(f"{self.base}/strategies",
                                      headers=self.auth)
            self.assertEqual(blocked.status_code, 409, blocked.text)
            detail = blocked.json()["detail"]
            self.assertEqual(detail["error_code"], "legacy_backup_failed")
            self.assertEqual(detail["message_key"],
                             "search_strategy.legacy_backup_failed")

        # 失败发生在写事务与幂等标记之前：标记未置、轨迹零行、策略零行
        conn = sqlite3.connect(core.store_path(info.dir))
        conn.row_factory = sqlite3.Row
        try:
            self.assertIsNone(core._meta_get(conn, core.LEGACY_MARKER_KEY))
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS n FROM search_strategy_migrations"
            ).fetchone()["n"], 0)
            self.assertEqual(core._legacy_row_count(conn), 0)
        finally:
            conn.close()

        # 移除内容不一致的 .bak → 重新备份（sha 一致）→ 迁移成功
        backup_path.unlink()
        recovered = self.client.get(f"{self.base}/strategies", headers=self.auth)
        self.assertEqual(recovered.status_code, 200, recovered.text)
        body = recovered.json()
        self.assertEqual(body["migration"]["rows_before"], 1)
        self.assertEqual(body["migration"]["rows_migrated"], 1)
        self.assertEqual(body["counts"]["total"], 1)
        self.assertEqual(backup_path.read_bytes(), legacy_path.read_bytes(),
                         "重试后备份必须是旧文件的逐字节快照")


    # ---- 终审 #34：preview-counts 的 timeout_seconds 钳制（≤20s） --------
    def test_endpoint_timeout_clamped_to_cap(self):
        """端点把 ``max(1.0, min(timeout_seconds, _COUNT_TIMEOUT_CAP))`` 下发
        给 count_pubmed_hits；钳制被删时上游可让本服务阻塞任意久。"""
        from unittest import mock

        seen = {}

        def _record(query, **kwargs):
            seen["timeout"] = kwargs.get("timeout")
            return 5

        with mock.patch.object(search_strategy_api, "count_pubmed_hits",
                               side_effect=_record) as fake, \
             mock.patch.object(search_strategy_api, "search_eric_preview",
                               return_value={"total_hits": 0}):
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.auth,
                json={"items": [{"database": "pubmed", "query_text": "q"}],
                      "timeout_seconds": 999})
        self.assertEqual(response.status_code, 200, response.text)
        fake.assert_called_once()
        self.assertEqual(seen["timeout"],
                         search_strategy_api._COUNT_TIMEOUT_CAP,
                         "端点必须把 timeout_seconds 钳到 _COUNT_TIMEOUT_CAP")

    def test_mutation_clamp_neutered_pin_goes_red(self):
        """破坏性变异：钳制的 min 恒等化 → 999 原样下发——上一颗钉必红。"""
        from unittest import mock

        seen = {}

        def _record(query, **kwargs):
            seen["timeout"] = kwargs.get("timeout")
            return 5

        with mock.patch.object(search_strategy_api, "count_pubmed_hits",
                               side_effect=_record), \
             mock.patch.object(search_strategy_api, "search_eric_preview",
                               return_value={"total_hits": 0}), \
             mock.patch("builtins.min", lambda *args: args[0]):
            response = self.client.post(
                f"{self.base}/preview-counts", headers=self.auth,
                json={"items": [{"database": "pubmed", "query_text": "q"}],
                      "timeout_seconds": 999})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(seen["timeout"], 999.0,
                         "钳制被中性化时 999 原样下发（= 钳制钉必红）")


class OpenerProxyPins(unittest.TestCase):
    """终审 #31：PubMed 计数 opener 必须忽略 HTTP(S)_PROXY（沿 test_pdf_fetch_api.py:892 钉型）。"""

    def test_count_opener_ignores_proxy_environment(self):
        import urllib.request as _urllib
        from unittest import mock

        def proxy_routing(opener):
            return sorted(name for name, _func in opener.handle_open.items()
                          for _h in opener.handle_open[name]
                          if type(_h).__name__ == "ProxyHandler")

        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9",
                                          "HTTPS_PROXY": "http://127.0.0.1:9",
                                          "http_proxy": "http://127.0.0.1:9"}):
            default_opener = _urllib.build_opener()
            self.assertTrue(proxy_routing(default_opener),
                            "前提：默认 opener 在代理环境下会走代理（漏洞形态）")
            our_opener = search_strategy_api._build_count_opener()
            self.assertEqual(proxy_routing(our_opener), [],
                             "PubMed 计数 opener 必须忽略 HTTP(S)_PROXY")
        self.assertTrue(any(type(h).__name__ == "_NoRedirectHandler"
                            for h in our_opener.handlers),
                        "拒绝重定向 handler 仍需保留")


class PubmedCountOutboundPins(unittest.TestCase):
    """终审 #34：count_pubmed_hits 出站防护红钉（拒重定向 / 1MiB 读取
    上限）。全部零真实出站。

    既有用例把 count_pubmed_hits 整个 mock 掉（函数体从未被测试执行）；
    把防护拆掉（默认 opener 跟 3xx、read 不限量）时测试全绿。本类直接
    驱动函数本体：注入 opener 抛 302 → PubmedCountError；生产
    ``_COUNT_OPENER`` 装有拒重定向 handler 且 redirect_request 恒 None；
    响应超 ``_MAX_COUNT_BYTES`` → 「读取上限」错误；默认 opener 路径
    ``read`` 收到的 limit 恒为 ``_MAX_COUNT_BYTES+1``（内存上界）。"""

    def test_injected_opener_http_302_maps_to_pubmed_count_error(self):
        import urllib.error
        from unittest import mock

        def opener(url, timeout=None):
            raise urllib.error.HTTPError(url, 302, "Found", {}, None)

        with mock.patch.object(search_strategy_api, "_COUNT_OPENER"):
            with self.assertRaises(search_strategy_api.PubmedCountError) as ctx:
                search_strategy_api.count_pubmed_hits("q", url_opener=opener)
        self.assertIn("302", str(ctx.exception))

    def test_production_count_opener_refuses_redirects(self):
        handlers = [h for h in search_strategy_api._COUNT_OPENER.handlers
                    if type(h).__name__ == "_NoRedirectHandler"]
        self.assertEqual(len(handlers), 1,
                         "生产 opener 必须装有拒重定向 handler")
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                request = handlers[0].redirect_request(
                    None, None, code, "Moved", {},
                    "http://attacker.example/x")
                self.assertIsNone(request, f"{code} 一律不跟跳")

    def test_response_over_cap_raises_read_limit_error(self):
        from unittest import mock

        cap = search_strategy_api._MAX_COUNT_BYTES

        def opener(url, timeout=None):
            return ("x" * (cap + 1)).encode()

        with mock.patch.object(search_strategy_api, "_COUNT_OPENER"):
            with self.assertRaises(search_strategy_api.PubmedCountError) as ctx:
                search_strategy_api.count_pubmed_hits("q", url_opener=opener)
        self.assertIn("读取上限", str(ctx.exception))

    def test_mutation_cap_widened_pin_goes_red(self):
        """破坏性变异：上限放宽到 1GiB → 同样的超限响应不再触发「读取
        上限」错误，而是落到解析失败——上一颗钉必红。"""
        from unittest import mock

        real_cap = search_strategy_api._MAX_COUNT_BYTES

        def opener(url, timeout=None):
            return ("x" * (real_cap + 1)).encode()

        with mock.patch.object(search_strategy_api, "_COUNT_OPENER"), \
                mock.patch.object(search_strategy_api, "_MAX_COUNT_BYTES",
                                  1 << 30):
            with self.assertRaises(search_strategy_api.PubmedCountError) as ctx:
                search_strategy_api.count_pubmed_hits("q", url_opener=opener)
        self.assertIn("不可解析", str(ctx.exception))
        self.assertNotIn("读取上限", str(ctx.exception))

    def test_default_opener_path_reads_bounded_and_targets_pubmed(self):
        """默认 opener 路径：read 的 limit == _MAX_COUNT_BYTES+1；URL 只会
        是声明常量 PUBMED_COUNT_URL（host/scheme 不可被查询参数带偏）。"""
        from unittest import mock

        recorded = {}
        payload = json.dumps({"esearchresult": {"count": "3"}}).encode()

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, limit):
                recorded["read"] = limit
                return payload

        class _Opener:
            def open(self, request, timeout=None):
                recorded["url"] = request.full_url
                recorded["timeout"] = timeout
                return _Resp()

        with mock.patch.object(search_strategy_api, "_COUNT_OPENER", _Opener()):
            value = search_strategy_api.count_pubmed_hits("q", timeout=7.0)
        self.assertEqual(value, 3)
        self.assertEqual(recorded["read"],
                         search_strategy_api._MAX_COUNT_BYTES + 1,
                         "读取上限是内存上界：read 必须带 limit")
        self.assertEqual(
            recorded["url"],
            search_strategy_api.PUBMED_COUNT_URL
            + "?db=pubmed&term=q&retmode=json&retmax=0&tool=ReviewFlow",
            recorded["url"])
        self.assertEqual(recorded["timeout"], 7.0)

    def test_mutation_cap_changed_read_limit_pin_goes_red(self):
        """破坏性变异：常量被改 → read 的 limit 跟着变（钉断言精确值
        ``_MAX_COUNT_BYTES+1``，任何去限量/换常量的改动即红）。"""
        from unittest import mock

        recorded = {}
        payload = json.dumps({"esearchresult": {"count": "1"}}).encode()

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, limit):
                recorded["read"] = limit
                return payload[:limit]

        class _Opener:
            def open(self, request, timeout=None):
                return _Resp()

        with mock.patch.object(search_strategy_api, "_COUNT_OPENER", _Opener()), \
                mock.patch.object(search_strategy_api, "_MAX_COUNT_BYTES", 16):
            with self.assertRaises(search_strategy_api.PubmedCountError):
                # 17 字节 > 16：读取上限错误（本钉只看 read 收到的 limit）
                search_strategy_api.count_pubmed_hits("q")
        self.assertEqual(recorded["read"], 17,
                         "read limit 必须跟随 _MAX_COUNT_BYTES（钉活体）")


if __name__ == "__main__":
    unittest.main()
