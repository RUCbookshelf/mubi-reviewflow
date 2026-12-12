# -*- coding: utf-8 -*-
"""来源记录激活以后不再留两份大 JSON 副本（带开关）：真实接口上的行为。

走真实接口（导入、候选裁决、元数据裁决、激活、运行时开关报告）和产品自己的函数
（取记录入口、写空核对、压缩作业、字段更正、撤销恢复）。一次双文件批量导入造一个任务：

- 文件 A：四条互不相同的文献（a1、b2、c3、c4，都带来源键）；
- 文件 B：a5 与 a1 的题目和 DOI 都相同（跨文件精确重复，进身份待核、保持暂存），
  d6 是独立文献，e7 与 d6 题目、DOI 相同但摘要不同（链到 d6、留下信息差异提案、
  仍暂存）。

导入提交本身就激活了不需要复核的记录（a1、b2、c3、c4、d6——激活的第二个入口）。
另按既有 AI 助手测试的配方直接落库三条暂存记录和一个 pending 候选组：s3 是普通
暂存记录；s1、s2 题目相同、DOI 不同，s2 链到 s1。激活（第一个入口）先跳过候选组
没裁决完的 s1/s2、把 s3 激活；候选组判为同一篇、保留者 s1 之后 s1 激活；s2 因信息
差异提案留着，判「保留现有值」再激活时，它的现建结果和存着的不一样（DOI 和保留者
的文献行不同）——两列照旧留内容，服务端日志记一行（只有记录编号）。

开关开着（第一个任务，夹具的「金样」）：

- 已激活记录（a1、b2、c3、c4、d6、s1、s3）的两列都是空串；暂存的记录（身份
  待核的 a5、候选组没裁决完时的 s1/s2）两列照旧存着；
- 入口（record_copies）读回的和激活前存着的逐字段、逐字节相同；
- 对这样的任务跑压缩作业：清空条数是 0（没有可清的），对不上的一条原样留着；
- 激活以后走会改文献行（或工作副本）的每条写路径：改之前副本先被存回去，
  入口读回的和激活前存着的一致（字段更正、撤销恢复、入库刷新、补空两处、
  题名回填、共享库目录同步、超长键迁移、清退删文献行）。

开关关着（第二个任务，同样的请求）：所有记录两列都有内容，和改动之前一样。

逐字节比较用同一个任务：把写空的列放回激活前存着的原文（= 开关关着时这份
内容），前后各取一遍下面的回答：复核页（attention 与默认两个视图）、候选裁决
清单、导出原文件的 CSV、导入复核汇总、PRISMA 分来源明细导出、撤销可用性
（review_undo.available）、导入接口兼容格式的那份回答（ImportRuntime.compat_result，
它在导入事务里只跑一次，端点上无法在清空后重取，所以直接以同一参数调用两次比较）。

写空之前的核对单独验（在开关关着那份任务的副本上：内容==存着==现建）：和存着的
逐字段相同的记录，两列被写成空串；把工作副本改掉一个字段（现建不再逐字段相同），
两列一个字节不动，日志里记这一条的编号；构造第 1 份报告里第五种记录（激活前
工作副本被补过空：工作副本现建得出、原始副本建不回来），两列都原样保留。
"""
from __future__ import annotations

import gc
import json
import logging
import shutil
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from custom_backend import auth as auth_mod
from custom_backend import main as main_mod
from custom_backend import shared_corpus
from custom_backend.review_imports_api import ImportRuntime
from coscreen import db as db_mod
from coscreen import import_review_undo as review_undo
from coscreen import review_corrections as corrections
from coscreen import review_field_provenance as field_prov
from coscreen import review_imports as store
from coscreen import review_workflow as workflow
from coscreen import runtime_switches
from coscreen import source_record_compaction as compaction
from coscreen import tasks as tasks_mod
from coscreen import title_backfill
from coscreen.dedup import KEY_MAX_LEN
from coscreen.models import Article


def _ris(title: str, key: str, doi: str, abstract: str | None = None) -> bytes:
    lines = ["TY  - JOUR", "TI  - " + title, "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Journal of Synthetic Reports", "ID  - " + key, "DO  - " + doi]
    if abstract:
        lines.insert(2, "AB  - " + abstract)
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


A1_ABSTRACT = "Calcium signals answered by synthetic glial cultures under load. " * 3
OVERLONG_KEY = "z" * (KEY_MAX_LEN + 1)


def _files() -> list[tuple[str, bytes, str]]:
    file_a = b"".join([
        _ris("Calcium signalling in synthetic glial cultures", "jrslim-a1",
             "10.9999/slim.x1", A1_ABSTRACT),
        _ris("Barium uptake in synthetic root sections", "jrslim-b2", "10.9999/slim.x2"),
        _ris("Cryogenic enzymatic pathways in curated bioassays", "jrslim-c3", "10.9999/slim.x3"),
        _ris("Cryogenic enzymatic pathways in curated bioassays", "jrslim-c4", "10.9999/slim.x4"),
    ])
    file_b = b"".join([
        _ris("Calcium signalling in synthetic glial cultures", "jrslim-a5", "10.9999/slim.x1"),
        _ris("Delta-lineage fibroblast atlas of synthetic marrow", "jrslim-d6", "10.9999/slim.x6"),
        _ris("Delta-lineage fibroblast atlas of synthetic marrow", "jrslim-e7", "10.9999/slim.x6",
             "A different abstract for the marrow atlas under revised protocols. " * 3),
    ])
    return [("files", ("alpha.ris", file_a, "text/plain")),
            ("files", ("beta.ris", file_b, "text/plain"))]


class ActivatedCopiesNotStoredTests(unittest.TestCase):
    """夹具在 setUpClass 建好：开关关着、开着各建一个任务，回答取两遍。"""

    @classmethod
    def _snapshot(cls, conn) -> dict:
        return {row[0]: {"article_json": row[1], "original_json": row[2]} for row in conn.execute(
            "SELECT id, article_json, original_json FROM workflow_source_records")}

    @classmethod
    def _build_task(cls, stored: bool) -> dict:
        """走真实接口建一个任务。``stored`` 是开关的补丁值：False 照旧留内容，True 激活写空。"""
        name = "slim-not-stored-" + uuid.uuid4().hex[:6]
        user = auth_mod.create_user(name, "Slim-Not-Stored-2026")
        headers = {"Authorization": "Bearer " + auth_mod.create_access_token(
            user["id"], user["username"])}
        resp = cls.client.post("/api/tasks", headers=headers, json={"name": name + "-task"})
        assert resp.status_code == 201, resp.text
        task_id = resp.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        owner_db = Path(info.dir) / (tasks_mod.slugify_screener(user["username"]) + ".db")
        db_mod.init_db(owner_db)
        patcher = mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED",
                                    stored, create=True)
        patcher.start()
        resp = cls.client.post("/api/tasks/%s/import-batch" % task_id, headers=headers,
                               files=_files())
        assert resp.status_code == 200, resp.text
        import_body = resp.json()
        try:
            with closing(workflow.connect(owner_db)) as conn:
                batch_id = conn.execute(
                    "SELECT id FROM workflow_import_batches ORDER BY created_at DESC LIMIT 1"
                ).fetchone()[0]
                base = conn.execute(
                    "SELECT article_json, original_json, source_id, digest, filename "
                    "FROM workflow_source_records WHERE staged_key='jrslim-a1'").fetchone()
                assert base is not None, "fixture needs the imported records"
                # 开关开着的任务里 a1 的两列已被写空：拼暂存变体用还存着原文的行
                # （a1 的原文，没有就用同文件那条跨文件重复 a5 的）。
                stored_content = getattr(cls, "content", None) or {}
                alt = conn.execute(
                    "SELECT article_json, original_json FROM workflow_source_records "
                    "WHERE staged_key='jrslim-a5' AND article_json!=''").fetchone()
                source_article = (stored_content.get("jrslim-a1", {}).get("article_json")
                                  or base[0] or (alt[0] if alt else ""))
                source_original = (stored_content.get("jrslim-a1", {}).get("original_json")
                                   or base[1] or (alt[1] if alt else ""))
                assert source_article and source_original, "fixture needs stored payload text"

                def _variant(key, doi):
                    article = json.loads(source_article)
                    original = json.loads(source_original)
                    article.update(zotero_key=key, doi=doi)
                    original.update(zotero_key=key, doi=doi)
                    return (json.dumps(article, ensure_ascii=False, sort_keys=True),
                            json.dumps(original, ensure_ascii=False, sort_keys=True))

                variant = {"jrslim-s1": (_variant("jrslim-s1", "10.2222/eps.1"), 100, None),
                           "jrslim-s2": (_variant("jrslim-s2", "10.2222/eps.2"), 101, "jrslim-s1"),
                           "jrslim-s3": (_variant("jrslim-s3", "10.3333/zeta.1"), 102, None)}
                for rid, ((article_text, original_text), row_index, target) in variant.items():
                    conn.execute(
                        "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,"
                        "original_json,article_json,incoming_key,staged_key,canonical_key,"
                        "target_record_id,outcome,state,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (rid, base[2], base[3], row_index, base[4],
                         original_text, article_text, rid, rid, None, target,
                         "new", "staged", "2026-10-12T00:00:00+00:00"))
                    conn.execute("INSERT INTO workflow_import_members VALUES(?,?,0)",
                                 (batch_id, rid))
                conn.execute(
                    "INSERT INTO workflow_import_candidates(id,signature,kind,status,"
                    "created_at,updated_at) VALUES('jrslim-cand','sig-not-stored','title',"
                    "'pending','2026-10-12T00:00:00+00:00','2026-10-12T00:00:00+00:00')")
                for ref in ("jrslim-s1", "jrslim-s2"):
                    conn.execute("INSERT INTO workflow_import_candidate_members "
                                 "VALUES('jrslim-cand','record',?)", (ref,))
                conn.commit()
                rid_by_key = {row[0]: row[1] for row in conn.execute(
                    "SELECT staged_key, id FROM workflow_source_records")}
        finally:
            patcher.stop()
        records = {role: rid_by_key[key] for role, key in (
            ("a1", "jrslim-a1"), ("b2", "jrslim-b2"), ("c3", "jrslim-c3"),
            ("c4", "jrslim-c4"), ("a5", "jrslim-a5"), ("d6", "jrslim-d6"),
            ("e7", "jrslim-e7"),
            ("s1", "jrslim-s1"), ("s2", "jrslim-s2"), ("s3", "jrslim-s3"))}
        base_url = "/api/tasks/%s/import-batches/%s" % (task_id, batch_id)
        logs: list[logging.LogRecord] = []

        class _Capture(logging.Handler):
            def emit(self, record):
                logs.append(record)

        capture = _Capture(level=logging.WARNING)
        logger = logging.getLogger("coscreen.review_imports")
        logger.addHandler(capture)
        patcher = mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED",
                                    stored, create=True)
        patcher.start()
        try:
            # 候选组还挂着：激活跳过 s1/s2（依赖未裁决），普通暂存的 s3 在这里激活。
            resp = cls.client.post(base_url + "/activate", headers=headers, json={})
            assert resp.status_code == 200, resp.text
            resp = cls.client.post(base_url + "/candidates/jrslim-cand", headers=headers,
                                   json={"status": "duplicate", "keeper_record_id": records["s1"]})
            assert resp.status_code == 200, resp.text
            resp = cls.client.post(base_url + "/activate", headers=headers, json={})
            assert resp.status_code == 200, resp.text
            # s2 的题录和保留者的文献行不同：激活留下信息差异提案，它自己还暂存着。
            resp = cls.client.post(base_url + "/metadata/" + records["s2"], headers=headers,
                                   json={"action": "keep_existing"})
            assert resp.status_code == 200, resp.text
            resp = cls.client.post(base_url + "/activate", headers=headers, json={})
            assert resp.status_code == 200, resp.text
        finally:
            logger.removeHandler(capture)
            patcher.stop()
        with closing(workflow.connect(owner_db)) as conn:
            columns = cls._snapshot(conn)
            actor_ids = [row[0] for row in conn.execute(
                "SELECT DISTINCT actor_id FROM workflow_import_undo WHERE batch_id=?",
                (batch_id,))]
            key_of = {row[0]: row[1] for row in conn.execute(
                "SELECT id, staged_key FROM workflow_source_records")}
        return {"task_id": task_id, "owner_db": owner_db, "headers": headers,
                "batch_id": batch_id, "base_url": base_url, "import_body": import_body,
                "records": records, "columns": columns, "actor_ids": actor_ids,
                "logs": logs, "key_of": key_of}

    @classmethod
    def _compat_args(cls, built: dict) -> dict:
        files = [{"name": f["name"], "articles": [None] * f["parsed"],
                  "source_id": f["source_id"], "digest": f["sha256"]}
                 for f in built["import_body"]["files"]]
        activation = {key: built["import_body"][key]
                      for key in ("activated_new", "activated_source_records")}
        return {"files": files, "batch": True, "legacy": None,
                "plan": {"fuzzy_candidate_excess": 0, "note": "recheck"},
                "activation": activation}

    @classmethod
    def _answers(cls, built: dict) -> dict:
        """同一组读取请求的回答：列清空前后各取一遍，逐字节比较。"""
        headers = built["headers"]
        answers = {}
        for name, url, kwargs in (
                ("detail_attention", built["base_url"], {"params": {"view": "attention"}}),
                ("detail_completed", built["base_url"], {}),
                ("candidates", built["base_url"] + "/candidates", {}),
                ("export", built["base_url"] + "/export", {}),
                ("summary", "/api/tasks/%s/import-review-summary" % built["task_id"], {}),
                ("prisma_records", "/api/tasks/%s/prisma-metrics/records" % built["task_id"], {})):
            resp = cls.client.get(url, headers=headers, **kwargs)
            assert resp.status_code == 200, (name, resp.status_code, resp.text[:200])
            answers[name] = resp.content
        with closing(workflow.connect(built["owner_db"], read_only=True)) as conn:
            answers["undo_available"] = _canonical(review_undo.available(
                conn, built["batch_id"], built["actor_ids"][0])).encode("utf-8")
            args = cls.compat_args[built["task_id"]]
            answers["compat"] = _canonical(ImportRuntime.compat_result(
                conn, built["batch_id"], args["files"], args["batch"], args["legacy"],
                args["plan"], args["activation"])).encode("utf-8")
        return answers

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.compat_args = {}
        # 开关关着：两列照旧存内容（和改动之前一样）。它的两列原文同时是两个任务
        # 共用的「激活前存着的内容」（同样的文件字节、同样的键，列文本逐字节相同）。
        cls.off = cls._build_task(stored=False)
        with closing(workflow.connect(cls.off["owner_db"], read_only=True)) as conn:
            cls.content = {row[0]: {"article_json": row[1], "original_json": row[2]}
                           for row in conn.execute(
                               "SELECT staged_key, article_json, original_json "
                               "FROM workflow_source_records")}
        # 开关开着：激活的那一刻两列写空。
        cls.on = cls._build_task(stored=True)
        cls.compat_args[cls.on["task_id"]] = cls._compat_args(cls.on)
        cls.on["pre"] = {rid: cls.content[key] for rid, key in cls.on["key_of"].items()}
        cls.on_patcher = mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED",
                                           True, create=True)
        cls.on_patcher.start()
        cls.addClassCleanup(cls.on_patcher.stop)
        cls.baseline = cls._answers(cls.on)
        # 把写空的列放回激活前存着的原文（= 开关关着的库里那份内容），再取一遍回答。
        cls.blanked_ids = sorted(rid for rid, columns in cls.on["columns"].items()
                                 if not columns["article_json"] and not columns["original_json"])
        with closing(workflow.connect(cls.on["owner_db"])) as conn:
            with conn:
                for rid in cls.blanked_ids:
                    conn.execute(
                        "UPDATE workflow_source_records SET article_json=?,original_json=? "
                        "WHERE id=?", (cls.on["pre"][rid]["article_json"],
                                       cls.on["pre"][rid]["original_json"], rid))
        cls.restored = cls._answers(cls.on)
        # 金样库回到开关开着的状态（两列空串），其余测试各用各的可写副本。
        with closing(workflow.connect(cls.on["owner_db"])) as conn:
            with conn:
                for rid in cls.blanked_ids:
                    conn.execute(
                        "UPDATE workflow_source_records SET article_json='',original_json='' "
                        "WHERE id=?", (rid,))

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    def writable(self) -> Path:
        path = Path(self._tmp.name) / ("copy-%s.db" % self.id().rsplit(".", 1)[-1])
        shutil.copyfile(self.on["owner_db"], path)
        self.addCleanup(path.unlink, True)
        return path

    def writable_off(self) -> Path:
        """开关关着那份任务的可写副本：内容==存着==现建，核对用例没有跨任务假设。"""
        path = Path(self._tmp.name) / ("copy-off-%s.db" % self.id().rsplit(".", 1)[-1])
        shutil.copyfile(self.off["owner_db"], path)
        self.addCleanup(path.unlink, True)
        return path

    # -- 开关开着：激活写空、暂存照旧、入口读回一致 -----------------------

    def test_switch_on_blanks_activated_columns_and_keeps_staged(self):
        on = self.on
        expect_blank = sorted(on["records"][name] for name in
                              ("a1", "b2", "c3", "c4", "d6", "s1", "s3"))
        self.assertEqual(expect_blank, self.blanked_ids, "exactly the activated records blank")
        with closing(workflow.connect(on["owner_db"], read_only=True)) as conn:
            shapes = {row[0]: (row[1], row[2], row[3]) for row in conn.execute(
                "SELECT id, article_json, original_json, state FROM workflow_source_records")}
        for rid, (article, original, state) in shapes.items():
            if rid in expect_blank:
                self.assertEqual(("", "", "active"), (article, original, state), rid)
            elif rid == on["records"]["s2"]:
                # 现建和存着的不一样（DOI 和保留者的文献行不同）：两列照旧留内容。
                self.assertEqual(("active",), (state,), rid)
                self.assertEqual(on["pre"][rid],
                                 {"article_json": article, "original_json": original}, rid)
            else:
                # 暂存的记录（跨文件精确重复、进身份待核的 a5）两列照旧带着内容。
                self.assertEqual(("staged",), (state,), rid)
                self.assertEqual(on["pre"][rid],
                                 {"article_json": article, "original_json": original}, rid)

    def test_entry_readback_matches_the_pre_activation_snapshots(self):
        with closing(workflow.connect(self.on["owner_db"], read_only=True)) as conn:
            copies = store.record_copies(conn)
        self.assertEqual(sorted(self.on["pre"]), sorted(copies))
        for rid, given in copies.items():
            pre = self.on["pre"][rid]
            self.assertEqual(json.loads(pre["article_json"]), given["article_json"], rid)
            self.assertEqual(json.loads(pre["original_json"]), given["original_json"], rid)
            self.assertEqual(pre["article_json"], store.dumps(given["article_json"]), rid)
            self.assertEqual(pre["original_json"], store.dumps(given["original_json"]), rid)

    def test_a_rebuild_mismatch_is_logged_with_the_record_id_only(self):
        messages = [record.getMessage() for record in self.on["logs"]]
        self.assertTrue(messages, "the kept record must be logged")
        s2 = self.on["records"]["s2"]
        self.assertTrue(any(s2 in message for message in messages), messages)
        self.assertEqual(1, len(messages), messages)
        for name in ("a1", "b2", "c3", "c4", "d6", "e7", "s1", "s3"):
            rid = self.on["records"][name]
            self.assertFalse(any(rid in message for message in messages), rid)

    # -- 开关关着：两列照旧都有内容 --------------------------------------

    def test_switch_off_keeps_every_column_stored(self):
        off = self.off
        with closing(workflow.connect(off["owner_db"], read_only=True)) as conn:
            shapes = {row[0]: (row[1], row[2], row[3]) for row in conn.execute(
                "SELECT id, article_json, original_json, state FROM workflow_source_records")}
        self.assertEqual(sorted(off["key_of"]), sorted(shapes))
        for rid, (article, original, state) in shapes.items():
            self.assertTrue(article and original, "switch off must store both columns: %s" % rid)
            self.assertIn(state, ("active", "staged"), rid)
            self.assertEqual(self.content[off["key_of"][rid]],
                             {"article_json": article, "original_json": original}, rid)

    def test_runtime_endpoint_reports_the_switch(self):
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", True, create=True):
            body = self.client.get("/api/runtime", headers=self.on["headers"]).json()
        self.assertIs(True, body.get("activated_copies_not_stored"))
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False, create=True):
            body = self.client.get("/api/runtime", headers=self.on["headers"]).json()
        self.assertIs(False, body.get("activated_copies_not_stored"))

    # -- 写空之前的核对 ---------------------------------------------------

    def test_blanking_is_verified_field_by_field(self):
        rid = self.off["records"]["a1"]
        stored = self.content["jrslim-a1"]
        with closing(workflow.connect(self.writable_off())) as conn:
            # 和存着的逐字段相同（这条记录的现建结果和存着的一样）：两列写成空串。
            store.blank_activated_copies(conn, [rid])
            row = conn.execute("SELECT article_json, original_json FROM workflow_source_records "
                               "WHERE id=?", (rid,)).fetchone()
            self.assertEqual(("", ""), tuple(row))
            # 工作副本改掉一个字段（现建不再相同）：两列一个字节不动，日志记编号。
            with conn:
                conn.execute("UPDATE workflow_source_records SET article_json=?,original_json=? "
                             "WHERE id=?", (stored["article_json"], stored["original_json"], rid))
            doctored = dict(json.loads(stored["article_json"]), title="A doctored title")
            with conn:
                conn.execute("UPDATE workflow_source_records SET article_json=? WHERE id=?",
                             (store.dumps(doctored), rid))
            with self.assertLogs("coscreen.review_imports", level="WARNING") as caught:
                store.blank_activated_copies(conn, [rid])
            row = conn.execute("SELECT article_json, original_json FROM workflow_source_records "
                               "WHERE id=?", (rid,)).fetchone()
            self.assertEqual((store.dumps(doctored), stored["original_json"]), tuple(row))
            self.assertTrue(any(rid in message for message in caught.output), caught.output)

    def test_a_keeper_filled_record_keeps_both_copies(self):
        """第五种记录：激活前工作副本被补过空——工作副本现建得出，原始副本建不回来。"""
        rid = self.off["records"]["a1"]
        stored = self.content["jrslim-a1"]
        working = dict(json.loads(stored["article_json"]), abstract="A filled abstract")
        with closing(workflow.connect(self.writable_off())) as conn:
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (rid,)).fetchone()[0]
            with conn:
                conn.execute("UPDATE workflow_source_records SET article_json=?,original_json=? "
                             "WHERE id=?", (store.dumps(working), stored["original_json"], rid))
                conn.execute("UPDATE articles SET abstract=? WHERE zotero_key=?",
                             (working["abstract"], key))
            with self.assertLogs("coscreen.review_imports", level="WARNING") as caught:
                store.blank_activated_copies(conn, [rid])
            row = conn.execute("SELECT article_json, original_json FROM workflow_source_records "
                               "WHERE id=?", (rid,)).fetchone()
            self.assertEqual((store.dumps(working), stored["original_json"]), tuple(row))
            self.assertTrue(any(rid in message for message in caught.output), caught.output)

    # -- 读取接口逐字节相同 ----------------------------------------------

    def test_review_page_attention_view_byte_identical(self):
        self.assertEqual(self.restored["detail_attention"], self.baseline["detail_attention"])

    def test_review_page_completed_view_byte_identical(self):
        self.assertEqual(self.restored["detail_completed"], self.baseline["detail_completed"])

    def test_candidate_review_list_byte_identical(self):
        self.assertEqual(self.restored["candidates"], self.baseline["candidates"])

    def test_original_file_export_byte_identical(self):
        self.assertEqual(self.restored["export"], self.baseline["export"])

    def test_import_review_summary_byte_identical(self):
        self.assertEqual(self.restored["summary"], self.baseline["summary"])

    def test_prisma_per_source_records_export_byte_identical(self):
        self.assertEqual(self.restored["prisma_records"], self.baseline["prisma_records"])

    def test_undo_availability_byte_identical(self):
        self.assertEqual(self.restored["undo_available"], self.baseline["undo_available"])

    def test_import_compat_answer_byte_identical(self):
        self.assertEqual(self.restored["compat"], self.baseline["compat"])

    # -- 和第 2 份（先存回）、第 7 份（压缩作业）咬合 ---------------------

    def test_compaction_has_nothing_to_clear_on_a_switch_on_task(self):
        result = compaction.compact_source_records(self.writable())
        self.assertTrue(result["done"], result)
        self.assertEqual(0, result["cleared_article_json"], result)
        self.assertEqual(0, result["cleared_original_json"], result)
        self.assertEqual(7, result["already_cleared"], result)
        self.assertEqual(1, result["records_examined"], result)
        self.assertEqual(1, result["mismatched"], result)
        self.assertEqual([self.on["records"]["s2"]], result["mismatched_ids"], result)
        self.assertEqual({}, result["unbuildable_by_reason"], result)
        with closing(workflow.connect(self.writable())) as conn:
            columns = self._snapshot(conn)
        self.assertEqual(self.on["columns"], columns, "compaction must change nothing here")

    def test_correction_stores_copies_back_and_entry_reads_import_values(self):
        on = self.on
        rid = on["records"]["a1"]
        with closing(workflow.connect(self.writable())) as conn:
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (rid,)).fetchone()[0]
            conn.execute("BEGIN IMMEDIATE")
            self.assertTrue(field_prov.set_article_field(
                conn, key, "title", "Rectified headline of the first report"))
            conn.execute("COMMIT")
            row = conn.execute("SELECT title FROM articles WHERE zotero_key=?",
                               (key,)).fetchone()
            self.assertEqual("Rectified headline of the first report", row[0])
            columns = self._snapshot(conn)
            # 更正之前副本先被存回去：入口读回的仍是激活前存着的那份。
            self.assertEqual(on["pre"][rid],
                             {"article_json": columns[rid]["article_json"],
                              "original_json": columns[rid]["original_json"]}, rid)
            copies = store.record_copies(conn, [rid])[rid]
            self.assertEqual(json.loads(on["pre"][rid]["article_json"]), copies["article_json"], rid)
            self.assertEqual(json.loads(on["pre"][rid]["original_json"]), copies["original_json"], rid)

    def test_undo_rewind_stores_the_copies_back_and_entry_reads_import_values(self):
        """激活以后撤销恢复：文献行的改动被倒带，被清空的列先被存回去（第 2 份的规矩）。

        撤销条目按「批次 + 操作人」取最近一条，其记录必须仍是暂存的才可撤销
        （已激活就关窗），所以条目挂到暂存的 a5 上、快照里带上被改的文献行
        （候选组的 active 成员）。
        """
        on = self.on
        s1, a5 = on["records"]["s1"], on["records"]["a5"]
        with closing(workflow.connect(self.writable())) as conn:
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (s1,)).fetchone()[0]
            stamp = "2026-10-12T00:00:00+00:00"
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO workflow_import_candidates(id,signature,kind,status,created_at,updated_at) "
                "VALUES('jrslim-undo-cand','sig-undo-cand','title','pending',?,?)", (stamp, stamp))
            conn.execute("INSERT INTO workflow_import_candidate_members VALUES("
                         "'jrslim-undo-cand','active',?)", (key,))
            conn.execute("INSERT INTO workflow_import_candidate_members VALUES("
                         "'jrslim-undo-cand','record',?)", (a5,))
            before = review_undo.snapshot(conn, "candidate", "jrslim-undo-cand")
            self.assertTrue(field_prov.set_article_field(conn, key, "doi", "10.2222/eps.9"))
            conn.execute("UPDATE workflow_state SET version=version+1 WHERE singleton=1")
            version = conn.execute("SELECT version FROM workflow_state WHERE singleton=1").fetchone()[0]
            review_undo.remember(conn, on["batch_id"], on["actor_ids"][0],
                                 "candidate", "jrslim-undo-cand", before, version)
            review_undo.restore(conn, on["batch_id"], on["actor_ids"][0])
            conn.execute("COMMIT")
            row = conn.execute("SELECT doi FROM articles WHERE zotero_key=?", (key,)).fetchone()
            self.assertEqual("10.2222/eps.1", row[0])
            columns = self._snapshot(conn)
            # 暂存的 a5 不受影响；s1 被清空的列在恢复之前先被存回（存的是恢复
            # 前那一刻文献行的现建内容），不再为空。
            self.assertEqual(on["pre"][a5],
                             {"article_json": columns[a5]["article_json"],
                              "original_json": columns[a5]["original_json"]}, a5)
            self.assertTrue(columns[s1]["article_json"] and columns[s1]["original_json"], s1)
            copies = store.record_copies(conn, [s1, a5])
            for rid in (s1, a5):
                # 入口读回的总是文献行的现值 = 激活前存着的那份。
                self.assertEqual(json.loads(on["pre"][rid]["article_json"]),
                                 copies[rid]["article_json"], rid)
                self.assertEqual(json.loads(on["pre"][rid]["original_json"]),
                                 copies[rid]["original_json"], rid)


    # -- 其余写路径的对照：开关开着（两列空串）走路径，副本先存回、入口读回一致 --

    def test_upsert_refresh_stores_copies_back_and_entry_reads_import_values(self):
        """入库刷新（重导覆盖文献行）之前，两列副本先被存回去：入口读回的仍是激活前那份。"""
        on = self.on
        rid = on["records"]["a1"]
        db = self.writable()
        with closing(workflow.connect(db)) as conn:
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (rid,)).fetchone()[0]
            conn.execute("BEGIN IMMEDIATE")
            data = dict(json.loads(on["pre"][rid]["article_json"]),
                        abstract="Refreshed abstract of the first report. " * 5)
            db_mod.upsert_articles(db, [Article.from_dict(data)], [], conn=conn)
            conn.execute("COMMIT")
            row = conn.execute("SELECT abstract FROM articles WHERE zotero_key=?", (key,)).fetchone()
            self.assertEqual("Refreshed abstract of the first report. " * 5, row[0])
            columns = self._snapshot(conn)
            self.assertEqual(on["pre"][rid],
                             {"article_json": columns[rid]["article_json"],
                              "original_json": columns[rid]["original_json"]}, rid)
            copies = store.record_copies(conn, [rid])[rid]
            self.assertEqual(json.loads(on["pre"][rid]["article_json"]), copies["article_json"], rid)
            self.assertEqual(json.loads(on["pre"][rid]["original_json"]), copies["original_json"], rid)

    def test_keeper_fill_on_active_article_stores_copies_back_and_entry_reads_import_values(self):
        """给已入任务的文献补空之前，两列副本先被存回去：入口读回的仍是激活前那份。"""
        on = self.on
        rid, merged_rid = on["records"]["d6"], on["records"]["e7"]
        with closing(workflow.connect(self.writable())) as conn:
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (rid,)).fetchone()[0]
            conn.execute("BEGIN IMMEDIATE")
            cid = store.add_candidate(conn, {("active", key), ("record", merged_rid)}, "title")
            keeper = dict(conn.execute("SELECT * FROM articles WHERE zotero_key=?",
                                       (key,)).fetchone())
            filled = store.apply_keeper_fill(
                conn, batch_id=on["batch_id"], candidate_id=cid, actor="u1", keeper_kind="active",
                keeper_ref=key, keeper_meta=store.metadata(keeper),
                merged=[{"record_id": merged_rid, "article": store.working_copy(conn, merged_rid)}])
            self.assertEqual({"abstract": 1}, filled["fields"], filled)
            conn.execute("COMMIT")
            row = conn.execute("SELECT abstract FROM articles WHERE zotero_key=?", (key,)).fetchone()
            self.assertEqual(json.loads(on["pre"][merged_rid]["article_json"])["abstract"], row[0])
            columns = self._snapshot(conn)
            self.assertEqual(on["pre"][rid],
                             {"article_json": columns[rid]["article_json"],
                              "original_json": columns[rid]["original_json"]}, rid)
            copies = store.record_copies(conn, [rid])[rid]
            self.assertEqual(json.loads(on["pre"][rid]["article_json"]), copies["article_json"], rid)
            self.assertEqual(json.loads(on["pre"][rid]["original_json"]), copies["original_json"], rid)

    def test_keeper_fill_on_staged_keeper_keeps_original_copy_and_entry_reads_import_values(self):
        """给待审保留者补空：工作副本按规矩补上缺的字段，原始副本一个字节不变。

        夹具里现成的暂存记录都链着别人的文献（当不了「独立规范代表」的保留者，
        a5 的规范键已设、e7 链着 d6），所以照夹具自己的配方在副本里落两条干净的
        暂存记录来走这条路径：保留者缺摘要，被合并的那条带着摘要。
        """
        on = self.on
        keeper_rid, merged_rid = "jrslim-fill-k", "jrslim-fill-m"
        with closing(workflow.connect(self.writable())) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            base = conn.execute(
                "SELECT article_json, original_json, source_id, digest, filename "
                "FROM workflow_source_records WHERE id=?",
                (on["records"]["a5"],)).fetchone()
            assert base is not None, "fixture needs the staged record"
            keeper_payload = dict(json.loads(base[0]), zotero_key=keeper_rid)
            merged_payload = dict(keeper_payload,
                                  abstract="A filled abstract from the merged record. " * 3)
            for rid, payload, row_index in ((keeper_rid, keeper_payload, 200),
                                            (merged_rid, merged_payload, 201)):
                conn.execute(
                    "INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,"
                    "original_json,article_json,incoming_key,staged_key,canonical_key,"
                    "target_record_id,outcome,state,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, base[2], base[3], row_index, base[4],
                     store.dumps(payload), store.dumps(payload), rid, rid, None, None,
                     "new", "staged", store.now()))
                conn.execute("INSERT INTO workflow_import_members VALUES(?,?,0)",
                             (on["batch_id"], rid))
            cid = store.add_candidate(conn, {("record", keeper_rid), ("record", merged_rid)}, "title")
            store.decide_candidate(conn, on["batch_id"], cid, "duplicate", "u1", keeper_key=None,
                                   keeper_record_id=keeper_rid)
            conn.execute("COMMIT")
            columns = self._snapshot(conn)
            expected = dict(keeper_payload, abstract=merged_payload["abstract"])
            self.assertEqual(expected, json.loads(columns[keeper_rid]["article_json"]), keeper_rid)
            self.assertEqual(store.dumps(keeper_payload), columns[keeper_rid]["original_json"],
                             keeper_rid)
            copies = store.record_copies(conn, [keeper_rid])[keeper_rid]
            self.assertEqual(expected, copies["article_json"], keeper_rid)
            self.assertEqual(keeper_payload, copies["original_json"], keeper_rid)

    def test_title_backfill_stores_copies_back_and_entry_reads_import_values(self):
        """题名回填之前，两列副本先被存回去：入口读回的是回填前那一刻入口现建的原文。

        这里模拟旧解析器留下的库（行上题名剥了标点、raw 里带着标点）；回填本来
        就要改文献行，所以标准答案取「回填之前」入口的现建——正是存回要保住的值。
        """
        on = self.on
        rid = on["records"]["a1"]
        db = self.writable()
        new_source = json.loads(on["pre"][rid]["article_json"])["title"] + "?"
        legacy = title_backfill.normalize_title(new_source)
        shown = title_backfill.display_title(new_source)
        self.assertNotEqual(legacy, shown)
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (rid,)).fetchone()[0]
            raw = json.loads(json.loads(on["pre"][rid]["article_json"])["raw_json"])
            # 真实解析器把来源题名存在 rispy 映射出的 title 键下；
            # 行上题名改成旧解析器剥掉标点的形态，来源里带着标点。
            raw["title"] = new_source
            conn.execute("UPDATE articles SET title=?, raw_json=? WHERE zotero_key=?",
                         (legacy, store.dumps(raw), key))
            golden = store.record_copies(conn, [rid])[rid]
        report = title_backfill.backfill(db, apply=True)
        self.assertEqual(1, report["counts"][title_backfill.RESTORED], report["counts"])
        with closing(workflow.connect(db)) as conn:
            self.assertEqual(shown, conn.execute("SELECT title FROM articles WHERE zotero_key=?",
                                                 (key,)).fetchone()[0])
            columns = self._snapshot(conn)
            self.assertEqual(store.dumps(golden["article_json"]), columns[rid]["article_json"], rid)
            self.assertEqual(store.dumps(golden["original_json"]), columns[rid]["original_json"], rid)
            copies = store.record_copies(conn, [rid])[rid]
            self.assertEqual(golden["article_json"], copies["article_json"], rid)
            self.assertEqual(golden["original_json"], copies["original_json"], rid)

    def test_shared_corpus_sync_stores_copies_back_and_entry_reads_import_values(self):
        """目录同步进成员库之前，空白的两列先按现建值存回去：入口读回的仍是激活前那份。"""
        on = self.on
        task_dir = Path(self._tmp.name) / ("task-shared-" + self.id().rsplit(".", 1)[-1])
        task_dir.mkdir()
        shutil.copyfile(on["owner_db"], task_dir / "owner.db")
        shutil.copyfile(on["owner_db"], task_dir / "member.db")
        synced = shared_corpus.sync_shared_articles(task_dir, owner_username="owner",
                                                    member_username="member")
        self.assertGreater(synced, 0)
        with closing(workflow.connect(task_dir / "member.db")) as conn:
            columns = self._snapshot(conn)
            for other_rid, pre in on["pre"].items():
                self.assertEqual(pre, {"article_json": columns[other_rid]["article_json"],
                                       "original_json": columns[other_rid]["original_json"]},
                                 other_rid)
            copies = store.record_copies(conn)
            for other_rid, pre in on["pre"].items():
                self.assertEqual(json.loads(pre["article_json"]), copies[other_rid]["article_json"],
                                 other_rid)
                self.assertEqual(json.loads(pre["original_json"]),
                                 copies[other_rid]["original_json"], other_rid)

    def test_key_migration_stores_copies_back_and_entry_reads_import_values(self):
        """超长键迁移改键之前，空白的两列先按现建值存回去。

        合成的超长键记录按新格式的样子落库（两列是空串），标准答案取迁移之前
        入口的现建；迁移自己的键同步随后把工作副本里的键换成新键，原始副本
        一个字节不变。
        """
        on = self.on
        record = {"digest": "digest-overlong", "row_index": 1, "filename": "overlong.ris",
                  "incoming_key": OVERLONG_KEY, "staged_key": OVERLONG_KEY}
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO articles (zotero_key, item_type, title, authors, journal, year, doi, "
                "abstract, url, source_format, raw_json, content_hash, is_duplicate_of, import_order) "
                "SELECT ?, item_type, title, authors, journal, year, doi, abstract, url, source_format, "
                "raw_json, content_hash, is_duplicate_of, import_order FROM articles WHERE zotero_key=?",
                (OVERLONG_KEY, conn.execute(
                    "SELECT canonical_key FROM workflow_source_records WHERE id=?",
                    (on["records"]["a1"],)).fetchone()[0]))
            source_id = conn.execute("SELECT source_id FROM workflow_source_records WHERE id=?",
                                     (on["records"]["a1"],)).fetchone()[0]
            conn.execute(
                "INSERT INTO workflow_source_records (id, source_id, digest, row_index, filename, "
                "original_json, article_json, incoming_key, staged_key, canonical_key, "
                "target_record_id, outcome, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("rec-overlong", source_id, record["digest"], 1, record["filename"],
                 "", "", OVERLONG_KEY, OVERLONG_KEY, OVERLONG_KEY, None, "new", store.now()))
            golden = store.record_copies(conn, ["rec-overlong"])["rec-overlong"]
        self.assertEqual(1, db_mod.migrate_overlong_keys(db))
        with closing(workflow.connect(db)) as conn:
            columns = self._snapshot(conn)["rec-overlong"]
            self.assertEqual(store.dumps(golden["original_json"]), columns["original_json"])
            new_key = conn.execute("SELECT staged_key FROM workflow_source_records "
                                   "WHERE id='rec-overlong'").fetchone()[0]
            self.assertNotEqual(OVERLONG_KEY, new_key)
            expected_working = dict(golden["article_json"], zotero_key=new_key)
            self.assertEqual(store.dumps(expected_working), columns["article_json"])
            copies = store.record_copies(conn, ["rec-overlong"])["rec-overlong"]
            self.assertEqual(expected_working, copies["article_json"])
            self.assertEqual(golden["original_json"], copies["original_json"])
            self.assertIsNone(conn.execute("SELECT zotero_key FROM articles WHERE zotero_key=?",
                                           (OVERLONG_KEY,)).fetchone())

    def test_purge_delete_stores_copies_back_and_entry_reads_import_values(self):
        """清退删文献行之前，两列副本先被存回去：入口读回的仍是激活前那份。"""
        on = self.on
        rid = on["records"]["a1"]
        db = self.writable()
        with closing(workflow.connect(db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            key = conn.execute("SELECT canonical_key FROM workflow_source_records WHERE id=?",
                               (rid,)).fetchone()[0]
            # 只留撤回的发生记录，清退才不被引用判据拦下（链到同一篇的 a5 的
            # 规范键也指着这一行，它的发生记录一并撤掉）。
            conn.execute("UPDATE workflow_import_occurrences SET disposition='withdrawn' "
                         "WHERE record_id IN (SELECT id FROM workflow_source_records "
                         "WHERE canonical_key=?)", (key,))
            result = corrections._execute_purge_withdrawn(
                conn, {"scope_occurrences": [], "scope_reports": [key]},
                {"kind": "purge_withdrawn", "scope": {}, "options": {}}, {}, db, db,
                "op-storeback-check", "u1")
            self.assertEqual([key], result["removed_report_ids"], result["counts"])
            columns = self._snapshot(conn)
            self.assertEqual(on["pre"][rid],
                             {"article_json": columns[rid]["article_json"],
                              "original_json": columns[rid]["original_json"]}, rid)
            copies = store.record_copies(conn, [rid])[rid]
            self.assertEqual(json.loads(on["pre"][rid]["article_json"]), copies["article_json"], rid)
            self.assertEqual(json.loads(on["pre"][rid]["original_json"]), copies["original_json"], rid)
        with closing(workflow.connect(db)) as conn:
            self.assertIsNone(conn.execute("SELECT zotero_key FROM articles WHERE zotero_key=?",
                                           (key,)).fetchone())


if __name__ == "__main__":
    unittest.main(verbosity=2)
