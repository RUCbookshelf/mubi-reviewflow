# -*- coding: utf-8 -*-
"""来源记录两份副本的读走统一入口：列里有内容时接口回答一个字节都不变。

走真实库和真实的导入接口。一次双文件批量导入造一个任务：

- 文件 A：四条互不相同的文献（其中两条题目相同、DOI 不同，第二条进身份
  待核、保持暂存）；
- 文件 B：第一条与文件 A 的第一条 DOI 相同（跨文件精确重复，链到 A 那条），
  另有一条独立文献。

另按既有 AI 助手测试的配方直接落库两条暂存记录和一个 pending 候选组
（s2 链到 s1，复核投影的「别名与根题录不一致」分支只有这种状态才走到）。

然后把**已激活记录**的工作副本列直接改成空串，原始副本列只清「现建出来和
存着的逐字节相同」的（压缩作业本来只清核对得上的列；跨文件重复那条链到
别人的文献行，原始副本现建不回来，就留着不动），前后各取一遍下面的回答，
逐字节比较：

- 导入接口兼容格式的那份回答（``ImportRuntime.compat_result``，含跨文件
  重复的标题；它在导入事务里只跑一次，端点上无法在清空后重取，所以直接
  以同一参数调用两次比较）；
- 导出原文件的接口回答（GET …/export 的 CSV 正文）；
- 复核页的投影（GET …/import-batches/{id}?view=attention 的整页正文，
  内部走 review_projection；active 行都在 completed 视图里，暂存行的列
  原样还在，所以 attention 视图前后可逐字节比）；
- 导入助手用到 _resolve_keeper 的两条路径（显式 keeper_record_id 和建议
  保留者，各取一次 load_merge_conflict 的载荷）。

暂存记录不动：两列照旧存着、照旧从列里读。
"""
from __future__ import annotations

import csv
import gc
import io
import json
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from custom_backend import auth as auth_mod
from custom_backend import main as main_mod
from custom_backend.import_ai_assist_api import load_merge_conflict
from custom_backend.review_imports_api import ImportRuntime
from coscreen import db as db_mod
from coscreen import review_imports as store
from coscreen import review_workflow as workflow
from coscreen import runtime_switches
from coscreen import tasks as tasks_mod


def _ris(title: str, key: str, doi: str) -> bytes:
    lines = ["TY  - JOUR", "TI  - " + title, "AU  - Tanner, Mei", "PY  - 2024",
             "JO  - Journal of Synthetic Reports", "ID  - " + key, "DO  - " + doi]
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class SourceRecordReadsTests(unittest.TestCase):
    """夹具在 setUpClass 一次建好：导入 → 基线回答 → 清空已激活记录两列 → 再取。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        name = "slim-reads-" + uuid.uuid4().hex[:6]
        user = auth_mod.create_user(name, "Slim-Reads-Import-2026")
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(
            user["id"], user["username"])}
        resp = cls.client.post("/api/tasks", headers=cls.headers,
                               json={"name": name + "-task"})
        assert resp.status_code == 201, resp.text
        task_id = resp.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        cls.owner_db = Path(info.dir) / (
            tasks_mod.slugify_screener(user["username"]) + ".db")
        db_mod.init_db(cls.owner_db)
        file_a = b"".join([
            _ris("Calcium signalling in synthetic glial cultures", "jrslim-a1", "10.9999/slim.x1"),
            _ris("Barium uptake in synthetic root sections", "jrslim-b2", "10.9999/slim.x2"),
            _ris("Cryogenic enzymatic pathways in curated bioassays", "jrslim-c3", "10.9999/slim.x3"),
            _ris("Cryogenic enzymatic pathways in curated bioassays", "jrslim-c4", "10.9999/slim.x4"),
        ])
        file_b = b"".join([
            _ris("Calcium signalling in synthetic glial cultures", "jrslim-a5", "10.9999/slim.x1"),
            _ris("Delta-lineage fibroblast atlas of synthetic marrow", "jrslim-d6", "10.9999/slim.x6"),
        ])
        # 夹具导入激活的这一步把激活写空开关临时关着：搭出来的是「两列都有内容」
        # 的老格式库；下面的基线回答、自己清列、再取一遍回答照默认开关跑。
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False):
            resp = cls.client.post(
                "/api/tasks/%s/import-batch" % task_id, headers=cls.headers,
                files=[("files", ("alpha.ris", file_a, "text/plain")),
                       ("files", ("beta.ris", file_b, "text/plain"))])
        assert resp.status_code == 200, resp.text
        cls.import_body = resp.json()
        # 题目相同、DOI 不同的两条导入记录现在会进「身份待核」，不进旧标题候选组。
        # 待审候选组照既有 AI 助手测试的配方直接落库：两条暂存记录（s2 链到 s1，
        # 复核投影的「别名与根题录不一致」分支只有这种状态才走到）加一个 pending 组。
        with closing(workflow.connect(cls.owner_db)) as conn:
            cls.batch_id = conn.execute(
                "SELECT id FROM workflow_import_batches ORDER BY created_at DESC LIMIT 1"
            ).fetchone()[0]
            base = conn.execute(
                "SELECT article_json, original_json, source_id, digest, filename "
                "FROM workflow_source_records WHERE staged_key='jrslim-a1'").fetchone()
            assert base is not None, "fixture needs the imported records"

            def _variant(key, doi, title):
                article = json.loads(base[0])
                original = json.loads(base[1])
                article.update(zotero_key=key, doi=doi, title=title)
                original.update(doi=doi)
                return (json.dumps(article, ensure_ascii=False, sort_keys=True),
                        json.dumps(original, ensure_ascii=False, sort_keys=True))

            variant = {"jrslim-s1": (_variant("jrslim-s1", "10.2222/eps.1",
                                              "Epsilon gradient demodulation in curated aurora surveys"), 100, None),
                       "jrslim-s2": (_variant("jrslim-s2", "10.2222/eps.2",
                                              "Epsilon gradient demodulation in curated aurora surveys"), 101, "jrslim-s1"),
                       # 一对不在任何候选组里的暂存别名：复核投影里「别名与根的题录
                       # 不一致」分支有 not duplicate 守卫，只有这种行才会真的走进去。
                       "jrslim-s3": (_variant("jrslim-s3", "10.2222/zeta.1",
                                              "Zeta permeability drift in curated aurora surveys"), 102, None),
                       "jrslim-s4": (_variant("jrslim-s4", "10.2222/zeta.2",
                                              "Zeta permeability drift in curated aurora surveys"), 103, "jrslim-s3")}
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
                             (cls.batch_id, rid))
            conn.execute(
                "INSERT INTO workflow_import_candidates(id,signature,kind,status,created_at,updated_at) "
                "VALUES('jrslim-cand','sig-slim-reads-218','title','pending',"
                "'2026-10-12T00:00:00+00:00','2026-10-12T00:00:00+00:00')")
            for ref in ("jrslim-s1", "jrslim-s2"):
                conn.execute("INSERT INTO workflow_import_candidate_members "
                             "VALUES('jrslim-cand','record',?)", (ref,))
            cls.candidate_id = "jrslim-cand"
            cls.keeper_record_id = "jrslim-s2"
            conn.commit()
        with closing(workflow.connect(cls.owner_db, read_only=True)) as conn:
            cls.staged_ids = [r[0] for r in conn.execute(
                "SELECT id FROM workflow_source_records WHERE state='staged'")]
            assert len(cls.staged_ids) >= 2, "fixture needs staged records"
            cls.cross_id = conn.execute(
                "SELECT id FROM workflow_source_records WHERE outcome LIKE 'exact%' "
                "AND target_record_id IS NOT NULL ORDER BY id LIMIT 1").fetchone()[0]
            assert cls.cross_id, "fixture needs a cross-file exact duplicate record"
        cls.detail_url = "/api/tasks/%s/import-batches/%s" % (task_id, cls.batch_id)
        cls.export_url = cls.detail_url + "/export"
        cls.compat_args = cls._compat_args()
        cls.baseline = cls._answers()
        # 清空策略照压缩作业的口径一列一列来。工作副本列全部清空——compat 的
        # 跨文件标题只取题名，现建出来的题名和存着的一样，回答逐字节相同；
        # 原始副本列只清「真现建出来和存着的逐字节相同」的：在保存点里先清空、
        # 走一遍入口、再回滚，拿到的才是现建的内容（列有内容时入口只回列里的）。
        # 跨文件重复那条链到别人的文献行，原始副本现建不回来（存的是自己文件
        # 的 source_file 和键），照压缩作业的口径留着不动。
        with closing(workflow.connect(cls.owner_db)) as conn:
            actives = conn.execute(
                "SELECT id, article_json, original_json FROM workflow_source_records "
                "WHERE state='active'").fetchall()
            assert actives, "fixture needs activated records"
            cls.active_ids = [row[0] for row in actives]
            cls.blanked_original_ids, cls.kept_original_ids = [], []
            for rid, article_text, original_text in actives:
                conn.execute("SAVEPOINT probe")
                conn.execute("UPDATE workflow_source_records SET article_json='', "
                             "original_json='' WHERE id=?", (rid,))
                rebuilt = store.record_copies(conn, [rid])[rid]
                conn.execute("ROLLBACK TO probe")
                conn.execute("RELEASE probe")
                if store.dumps(rebuilt["original_json"]) == original_text:
                    cls.blanked_original_ids.append(rid)
                else:
                    cls.kept_original_ids.append(rid)
            for rid in cls.active_ids:
                conn.execute("UPDATE workflow_source_records SET article_json='' WHERE id=?",
                             (rid,))
            for rid in cls.blanked_original_ids:
                conn.execute("UPDATE workflow_source_records SET original_json='' WHERE id=?",
                             (rid,))
            conn.commit()
        cls.after = cls._answers()

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    # -- 回答的采集 -------------------------------------------------------

    @classmethod
    def _compat_args(cls):
        files = [{"name": f["name"], "articles": [None] * f["parsed"],
                  "source_id": f["source_id"], "digest": f["sha256"]}
                 for f in cls.import_body["files"]]
        activation = {key: cls.import_body[key]
                      for key in ("activated_new", "activated_source_records")}
        return {"files": files, "batch": True, "legacy": None,
                "plan": {"fuzzy_candidate_excess": 0, "note": "recheck"},
                "activation": activation}

    @classmethod
    def _answers(cls) -> dict:
        with closing(workflow.connect(cls.owner_db, read_only=True)) as conn:
            compat = _canonical(ImportRuntime.compat_result(
                conn, cls.batch_id, cls.compat_args["files"], cls.compat_args["batch"],
                cls.compat_args["legacy"], cls.compat_args["plan"],
                cls.compat_args["activation"]))
            keeper_explicit = _canonical(load_merge_conflict(
                conn, cls.batch_id, cls.candidate_id,
                keeper_record_id=cls.keeper_record_id))
            keeper_suggested = _canonical(load_merge_conflict(
                conn, cls.batch_id, cls.candidate_id))
        detail = cls.client.get(cls.detail_url, params={"view": "attention"},
                                headers=cls.headers)
        assert detail.status_code == 200, detail.text
        export = cls.client.get(cls.export_url, headers=cls.headers)
        assert export.status_code == 200, export.text
        return {"compat": compat, "keeper_explicit": keeper_explicit,
                "keeper_suggested": keeper_suggested,
                "detail": detail.content, "export": export.content}

    # -- 主测试：清空已激活记录两列前后，回答逐字节相同 -------------------

    def test_import_compat_answer_byte_identical(self):
        self.assertEqual(self.after["compat"], self.baseline["compat"])

    def test_export_original_file_byte_identical(self):
        self.assertEqual(self.after["export"], self.baseline["export"])

    def test_review_page_attention_view_byte_identical(self):
        self.assertEqual(self.after["detail"], self.baseline["detail"])

    def test_ai_assist_keeper_payloads_byte_identical(self):
        self.assertEqual(self.after["keeper_explicit"], self.baseline["keeper_explicit"])
        self.assertEqual(self.after["keeper_suggested"], self.baseline["keeper_suggested"])

    # -- 暂存记录照旧；导出的空串格子是入口现建再序列化 -------------------

    def test_staged_records_keep_stored_copies(self):
        with closing(workflow.connect(self.owner_db, read_only=True)) as conn:
            for rid in self.staged_ids:
                article, original = conn.execute(
                    "SELECT article_json, original_json FROM workflow_source_records "
                    "WHERE id=?", (rid,)).fetchone()
                self.assertTrue(article, "staged record %s must keep article_json" % rid)
                self.assertTrue(original, "staged record %s must keep original_json" % rid)
            leftover = {r[0] for r in conn.execute(
                "SELECT id FROM workflow_source_records WHERE state='active' "
                "AND (article_json!='' OR original_json!='')")}
            self.assertEqual(leftover, set(self.kept_original_ids),
                             "only records whose original copy rebuilds differently "
                             "may keep stored text")
            rows = list(csv.reader(io.StringIO(
                self.after["export"].decode("utf-8-sig"))))
            header = rows[0]
            cells = {r[header.index("record_id")]: r[header.index("original_json")]
                     for r in rows[1:]}
            self.assertTrue(self.blanked_original_ids)
            for rid in self.blanked_original_ids:
                rebuilt = store.dumps(store.original_copy(conn, rid))
                self.assertEqual(cells[rid], rebuilt,
                                 "export must carry the rebuilt original for %s" % rid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
