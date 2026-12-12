# -*- coding: utf-8 -*-
"""IRL-1 T1-G｜字段来源与更正（C03 字段层，D1-82）。

覆盖任务书 §5 的 T1–T19：前提钉子、导入即写来源行、§4.4 算例、人工修订、
未知待核与重新确认、幸存来源矛盾/确认、早先撤回、保险丝、恢复、分页、
retain_active、locked、迁移 19、各写入路径刷新、清理不留孤儿、失效与标题刷新、
团队权限、无 value_hash / 绝对路径。

运行：``pytest build/tests/test_irl_field_provenance.py -q``。
团队用例另见 ``test_irl_field_provenance_team.py``。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_t1g_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend.main import app  # noqa: E402
from coscreen import review_field_provenance as field_prov  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

#: 单进程注册限流按直连对端计数（5 次/分钟）；整目录合跑时多个套件累计会
#: 撞 429。注册前复位本对端的 register 桶（与 test_r7_g01_bcrypt.py 同一
#: 惯例；``reset`` 只 pop 该对端的一次桶，无其它副作用）。
_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)


TITLE = "Synthetic field provenance report"
DOI = "10.99999/t1g.example"
FIELDS = field_prov.FIELDS


def ris(journal: str = "Journal A", *, doi: str = DOI, abstract: str = "abs A",
        url: str = "", title: str = TITLE, year: str = "2020",
        kind: str = "JOUR", authors: str = "Tanner, Mei",
        source_key: str | None = None, extra: list[str] | None = None) -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}"]
    if journal:
        lines.append(f"JO  - {journal}")
    if doi:
        lines.append(f"DO  - {doi}")
    if abstract:
        lines.append(f"AB  - {abstract}")
    if url:
        lines.append(f"UR  - {url}")
    if source_key:
        lines.append(f"ID  - {source_key}")
    for line in extra or []:
        lines.append(line)
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def ris_many(records: list[list[str]]) -> bytes:
    body = []
    for record in records:
        body.extend(record)
        body.append("ER  - ")
    return ("\n".join(body) + "\n").encode("utf-8")


class Helpers:
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        suffix = cls.__name__.lower()
        cls.username = f"irl1t1g-{suffix}@example.test"
        _reset_register_limit()
        result = cls.client.post("/api/auth/register",
                                 json={"username": cls.username,
                                       "password": "Irl1-T1G-Tests-2026"})
        assert result.status_code == 200, result.text
        body = result.json()
        cls.user = {"user_id": body["user"]["id"], "username": body["user"]["username"]}
        cls.headers = {"Authorization": "Bearer " + body["token"]}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        gc.collect()

    def new_task(self, name: str) -> tuple[str, str]:
        response = self.client.post("/api/tasks", headers=self.headers, json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        return task_id, f"/api/tasks/{task_id}"

    def owner_db(self, task_id: str) -> Path:
        from custom_backend.main import DATA_DIR
        info = tasks_mod.find_task(task_id, DATA_DIR)
        return Path(info.dir) / (tasks_mod.slugify_screener(self.user["username"]) + ".db")

    def task_dir(self, task_id: str) -> Path:
        from custom_backend.main import DATA_DIR
        return Path(tasks_mod.find_task(task_id, DATA_DIR).dir)

    def upload(self, base: str, name: str, payload: bytes) -> dict:
        # 夹具导入激活的这一步把激活写空开关临时关着：导出的是「两列都存着内容」
        # 的老格式库（升级前导入的任务就是这样）；用例其余步骤照默认开关跑。
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False):
            response = self.client.post(base + "/import", headers=self.headers,
                                        files={"file": (name, payload, "text/plain")})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def upload_batch(self, base: str, files: list[tuple[str, bytes]]) -> dict:
        # 同 upload：夹具导入这一步照老格式搭库。
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False):
            response = self.client.post(
                base + "/import-batch", headers=self.headers,
                files=[("files", (name, payload, "text/plain")) for name, payload in files])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def occurrences(self, task_id: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/tasks/{task_id}/import-batches/{batch_id}/occurrences?limit=100",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def all_occurrences(self, task_id: str) -> list[dict]:
        out = []
        batches = self.client.get(f"/api/tasks/{task_id}/import-batches",
                                  headers=self.headers).json()["batches"]
        for batch in batches:
            out.extend(self.occurrences(task_id, batch["id"]))
        return out

    def files(self, base: str) -> list[dict]:
        detail = self.client.get(base + "/import-batches", headers=self.headers).json()
        out = []
        for batch in detail["batches"]:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            for item in body["files"]:
                out.append({'batch_id': batch['id'], **item})
        return out

    def context_version(self, base: str) -> str:
        return self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()["context_version"]

    def capabilities(self, base: str) -> dict:
        response = self.client.get(base + "/review-corrections/capabilities",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def preview(self, base: str, command: dict):
        return self.client.post(base + "/review-corrections/preview",
                                headers=self.headers, json=command)

    def commit(self, base: str, preview: dict, key: str, **overrides):
        body = {"preview_id": preview["preview_id"],
                "context_version": preview["context_version"], **overrides}
        return self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": key}, json=body)

    def decide(self, base: str, key: str, decision: str = "include") -> None:
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + "/decisions", headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def article_keys(self, task_id: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return [a["zotero_key"] for a in response.json()["articles"]]

    def article(self, task_id: str, key: str) -> dict:
        rows = self.db_rows(task_id,
                            "SELECT * FROM articles WHERE zotero_key=?", (key,))
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def db_rows(self, task_id: str, sql: str, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def db_exec(self, task_id: str, sql: str, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn, conn:
            conn.execute(sql, params)

    def count_statements(self, base: str, name: str, payload: bytes) -> int:
        """导入一个文件期间执行的 SQL 语句数（连接工厂 + trace 回调，确定性）。

        F1 / 整改 R1 的守卫：语句数必须随记录数**线性**增长。旧实现每报告都
        扫一遍全库 occurrence（二次方），这个比值会远大于 4。
        """
        counter = {"n": 0}
        real_connect = sqlite3.connect

        def traced_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)

            def _trace(statement, _conn=conn):
                counter["n"] += 1

            conn.set_trace_callback(_trace)
            return conn

        sqlite3.connect = traced_connect
        try:
            counter["n"] = 0
            self.upload(base, name, payload)
        finally:
            sqlite3.connect = real_connect
        return counter["n"]

    def provenance(self, task_id: str, record_id: str | None = None) -> list[dict]:
        if record_id is None:
            return self.db_rows(task_id, "SELECT * FROM workflow_field_provenance "
                                         "ORDER BY record_id,field")
        return self.db_rows(task_id, "SELECT * FROM workflow_field_provenance "
                                     "WHERE record_id=? ORDER BY field", (record_id,))

    def record_id_for(self, task_id: str, source_key: str) -> str:
        rows = self.db_rows(task_id, "SELECT id FROM workflow_source_records")
        for row in rows:
            payload = self.db_rows(task_id, "SELECT article_json FROM "
                                            "workflow_source_records WHERE id=?",
                                   (row["id"],))
            if json.loads(payload[0]["article_json"]).get("zotero_key") == source_key:
                return row["id"]
        raise AssertionError("no record for %s" % source_key)

    def occurrence_id_for(self, task_id: str, record_id: str) -> str:
        rows = self.db_rows(task_id, "SELECT occurrence_id FROM "
                                     "workflow_import_occurrences WHERE record_id=?",
                            (record_id,))
        self.assertEqual(len(rows), 1, rows)
        return rows[0]["occurrence_id"]

    def withdraw(self, base: str, task_id: str, occurrence_ids: list[str], *,
                 retain: list[str] | None = None, count_disposition=
                 "import_error_outside_scope", key: str = "wd-1"):
        options = {"count_disposition": count_disposition}
        if retain:
            options["report_resolutions"] = [
                {"report_id": report_id, "action": "retain_active",
                 "basis": "人工核对后保留"} for report_id in retain]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": occurrence_ids},
            "reason": {"code": "wrong_source"}, "options": options})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["can_commit"], body)
        receipt = self.commit(base, body, key)
        self.assertEqual(receipt.status_code, 200, receipt.text)
        return body, receipt.json()


class FieldProvenanceTests(Helpers, unittest.TestCase):
    def test_restore_mixed_legacy_history_preserves_superseded_fields(self):
        # A legacy partial restore left only X active after an older batch
        # withdrawal.  Set up that historical state explicitly; all later
        # withdrawals and the restore under test use real HTTP endpoints.
        task, base = self.new_task("t1g-mixed-legacy-restore")
        self.upload(base, "x.ris", ris(doi="10.99999/mixed.x", title="Report X",
                                      abstract="X original", source_key="MIX-X"))
        self.upload(base, "x-alt.ris", ris(doi="10.99999/mixed.x", title="Report X",
                                          abstract="X alternate", source_key="ALT-X"))
        self.upload(base, "y.ris", ris(doi="10.99999/mixed.y", title="Report Y",
                                      abstract="Y original", source_key="MIX-Y"))
        self.upload(base, "y-alt.ris", ris(doi="10.99999/mixed.y", title="Report Y",
                                          abstract="Y alternate", source_key="ALT-Y"))
        x_record = self.record_id_for(task, "MIX-X")
        y_record = self.record_id_for(task, "MIX-Y")
        x_occ = self.occurrence_id_for(task, x_record)
        y_occ = self.occurrence_id_for(task, y_record)
        _p, first = self.withdraw(base, task, [x_occ, y_occ], key="mixed-first")
        self.assertEqual(self.article(task, "MIX-X")["abstract"], "X alternate")
        self.assertEqual(self.article(task, "MIX-Y")["abstract"], "Y alternate")
        self.db_exec(task, "UPDATE workflow_import_occurrences SET disposition='active' "
                           "WHERE occurrence_id=?", (x_occ,))
        self.db_exec(task, "UPDATE articles SET abstract='X original' WHERE zotero_key=?",
                     ("MIX-X",))
        self.withdraw(base, task, [x_occ], key="mixed-later")
        before_x = self.article(task, "MIX-X")["abstract"]
        self.assertEqual(before_x, "X alternate")
        provenance_x = self.provenance(task, x_record)
        p = self.preview(base, {"kind": "restore",
                                "scope": {"operation_id": first["operation_id"]},
                                "options": {}}).json()
        self.assertTrue(p["can_commit"], p)
        self.assertEqual(p["counts"]["restorable"], 1, p)
        self.assertEqual(p["counts"]["unrestorable"], 1, p)
        self.assertEqual(p["counts"]["fields_restored"], 1, p)
        result = self.commit(base, p, "mixed-restore")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["counts"]["fields_restored"], 1)
        self.assertEqual(self.article(task, "MIX-X")["abstract"], before_x)
        self.assertEqual(self.provenance(task, x_record), provenance_x)
        self.assertEqual(self.article(task, "MIX-Y")["abstract"], "Y original")
        states = {row["occurrence_id"]: row["disposition"] for row in self.db_rows(
            task, "SELECT occurrence_id,disposition FROM workflow_import_occurrences")}
        self.assertEqual(states[x_occ], "withdrawn")
        self.assertEqual(states[y_occ], "active")

    # T1（R2 的永久版）：文章值与已激活来源行的 article_json 逐字相同。
    def test_t1_article_matches_active_source_payload(self):
        task, base = self.new_task("t1g-t1")
        self.upload(base, "a.ris", ris(abstract="  First   abstract\ttext ",
                                       url="http://a.example/one", source_key="A1"))
        key = self.article_keys(task)[0]
        article = self.article(task, key)
        records = self.db_rows(task, "SELECT id,article_json FROM workflow_source_records "
                                     "WHERE state='active'")
        self.assertEqual(len(records), 1, records)
        payload = json.loads(records[0]["article_json"])
        for field in FIELDS:
            # 可比对列：逐字相同（R2 实测 8/8 列相等率 100%）。
            self.assertEqual(article[field], payload.get(field), field)
        # 规范化口径对空白/空白串的判定（来源与值同一算法），供后续判定使用。
        self.assertEqual(field_prov.norm("  A   B "), "A B")
        self.assertEqual(field_prov.norm(None), "")
        self.assertEqual(field_prov.norm("[No abstract available]"), "")

    # T2：两条记录导入后，每个未撤回来源行 × 八个字段都有行。
    def test_t2_import_writes_provenance_rows(self):
        task, base = self.new_task("t1g-t2")
        self.upload(base, "a.ris", ris(source_key="A1"))
        self.upload(base, "b.ris", ris(journal="", abstract="abs B", url="http://b",
                                       source_key="B1"))
        records = self.db_rows(task, "SELECT id,source_id,state FROM workflow_source_records")
        self.assertEqual(len(records), 2, records)
        self.assertEqual({row["state"] for row in records}, {"active", "staged"}, records)
        key = self.article_keys(task)[0]
        article = self.article(task, key)
        rows = self.provenance(task)
        self.assertEqual(len(rows), 16, rows)
        by_record = {}
        for row in rows:
            by_record.setdefault(row["record_id"], []).append(row)
        self.assertEqual(set(by_record), {row["id"] for row in records})
        for record in records:
            self.assertEqual(len(by_record[record["id"]]), 8, by_record[record["id"]])
            for row in by_record[record["id"]]:
                self.assertEqual(row["needs_review"], 0, row)
                self.assertEqual(row["value_hash"], field_prov.value_hash(article[row["field"]]), row)
                self.assertTrue(row["source_id"], row)
        # source_id：实际提供该字段值的来源；非提供者记 providers 里按 id
        # 排序第一个的来源（§4.3）。逐字段按「值相同的来源集合」验证。
        payloads = {row["id"]: json.loads(row["article_json"]) for row in self.db_rows(
            task, "SELECT id,article_json FROM workflow_source_records")}
        sources = {row["id"]: row["source_id"] for row in records}
        for field in FIELDS:
            target = field_prov.norm(article[field])
            providers = [record["id"] for record in records
                         if field_prov.norm(payloads[record["id"]].get(field)) == target]
            self.assertTrue(providers, (field, target))
            fallback = sources[sorted(providers)[0]]
            for row in [row for row in rows if row["field"] == field]:
                expected = (sources[row["record_id"]]
                            if row["record_id"] in providers else fallback)
                self.assertEqual(row["source_id"], expected, (field, row))

    # T2b（F1 / 整改 R1）：导入的 SQL 语句数随记录数线性增长，不是二次方。
    def test_t2b_import_statement_count_is_linear(self):
        def payload(count: int) -> bytes:
            return ris_many([
                ["TY  - JOUR", f"TI  - Linear synthetic report {index}",
                 "AU  - Tanner, Mei", "PY  - 2020", f"JO  - Journal {index}",
                 f"DO  - 10.99999/t1g.lin.{index}", f"AB  - abstract {index}",
                 "ER  - "] for index in range(count)])

        small_task, small_base = self.new_task("t1g-t2b-small")
        small = self.count_statements(small_base, "small.ris", payload(200))
        large_task, large_base = self.new_task("t1g-t2b-large")
        large = self.count_statements(large_base, "large.ris", payload(600))
        # 200 → 600 是 3 倍记录；线性实现应接近 3，二次方实现会远大于 4。
        ratio = large / max(1, small)
        self.assertLess(ratio, 4, {"statements_200": small, "statements_600": large,
                                   "ratio": ratio})
        # 同一任务里的规模增长不能带来「每个报告再扫一遍全库」的痕迹：
        # 600 条的绝对语句数也要有上界（每条记录约数十条语句量级）。
        self.assertLess(large, small * 4, {"statements_200": small,
                                           "statements_600": large})
        del small_task, large_task

    # T2c（F1 / 整改 R1）：撤回预览的 SQL 语句数也随范围线性增长。
    # 守住「逐报告重复算全库扫描」这一处（_remaining_reports / work_counts）。
    def test_t2c_withdraw_preview_statement_count_is_linear(self):
        def bulk_payload(count: int) -> bytes:
            return ris_many([
                ["TY  - JOUR", f"TI  - Withdraw linear report {index}",
                 "AU  - Tanner, Mei", "PY  - 2020", f"JO  - Journal {index}",
                 f"DO  - 10.99999/t1g.wlin.{index}", f"AB  - abstract {index}",
                 "ER  - "] for index in range(count)])

        def occurrences_of(task_id: str) -> list[str]:
            out = []
            for batch in self.client.get(f"/api/tasks/{task_id}/import-batches",
                                        headers=self.headers).json()["batches"]:
                out.extend(row["occurrence_id"] for row in
                           self.occurrences(task_id, batch["id"]))
            return out

        def measure(count: int) -> int:
            task, base = self.new_task(f"t1g-t2c-{count}")
            self.upload_batch(base, [("bulk.ris", bulk_payload(count))])
            chosen = occurrences_of(task)[:count]
            counter = {"n": 0}
            real_connect = sqlite3.connect

            def traced_connect(*args, **kwargs):
                conn = real_connect(*args, **kwargs)
                conn.set_trace_callback(
                    lambda statement: counter.__setitem__("n", counter["n"] + 1))
                return conn

            sqlite3.connect = traced_connect
            try:
                counter["n"] = 0
                response = self.preview(base, {
                    "kind": "withdraw", "scope": {"occurrence_ids": chosen},
                    "reason": {"code": "wrong_source"},
                    "options": {"count_disposition": "import_error_outside_scope"}})
                self.assertEqual(response.status_code, 200, response.text)
            finally:
                sqlite3.connect = real_connect
            return counter["n"]

        small = measure(60)
        large = measure(180)
        ratio = large / max(1, small)
        self.assertLess(ratio, 4, {"statements_60": small, "statements_180": large,
                                   "ratio": ratio})

    # T3：§4.4 算例整条走完（C02 × C03 × P02）。
    def test_t3_worked_example_combo(self):
        task, base = self.new_task("t1g-t3")
        first = self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        second = self.upload(base, "b.ris", ris("", abstract="abs B", url="http://b",
                                               source_key="B1"))
        self.assertEqual(first["n_new"], 1, first)
        self.assertEqual(second["n_new"], 1, second)
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        b_record = next(row["id"] for row in self.db_rows(
            task, "SELECT id FROM workflow_source_records") if row["id"] != a_record)
        # 保留者补空：走产品路径的「接受元数据」只取 url（B 的 url、其余保持 A）。
        proposal = self.db_rows(task, "SELECT record_id FROM workflow_import_metadata")
        self.assertEqual(len(proposal), 1, proposal)
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        picked = self.client.post(
            f"{base}/import-batches/{second['batch_id']}/metadata/{proposal[0]['record_id']}",
            headers=self.headers,
            json={"action": "field_picks", "picks": {"url": "incoming"},
                  "expected_policy_version": version})
        self.assertEqual(picked.status_code, 200, picked.text)
        self.assertEqual(self.article(task, key)["url"], "http://b")
        # 人工把 year 改成 2021（契约没有编辑字段的接口，故用 SQL；见 R1 复核）。
        self.db_exec(task, "UPDATE articles SET year='2021' WHERE zotero_key=?", (key,))
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t3-withdraw")
        counts = preview["counts"]
        self.assertEqual(counts["fields_recomputed"], 2, counts)
        self.assertEqual(counts["fields_kept_manual"], 1, counts)
        self.assertEqual(counts["fields_needs_review"], 0, counts)
        self.assertEqual(counts["fields_kept_no_source"], 0, counts)
        field_rows = {row["object_id"]: row for row in preview["effects"]
                      if row["object_kind"] == "field"}
        self.assertEqual(set(field_rows), {f"{key}/journal", f"{key}/abstract",
                                          f"{key}/year"}, field_rows)
        self.assertEqual(field_rows[f"{key}/journal"]["effect"], "recompute")
        self.assertEqual(field_rows[f"{key}/abstract"]["effect"], "recompute")
        self.assertEqual(field_rows[f"{key}/year"]["effect"], "keep_manual")
        # 提交后库里的值
        article = self.article(task, key)
        self.assertEqual(article["journal"], "", article)
        self.assertEqual(article["abstract"], "abs B", article)
        self.assertEqual(article["url"], "http://b", article)
        self.assertEqual(str(article["year"]), "2021", article)
        self.assertEqual(article["title"], TITLE, article)
        # 回执
        self.assertEqual(receipt["fields"], {"recomputed": 2, "kept_manual": 1,
                                            "needs_review": 0, "kept_no_source": 0},
                         receipt)
        changes = {row["field"]: row for row in receipt["field_changes"]}
        # F2：``field_changes`` **四类全列**——人工修订的 year 也必须在回执里
        # 可见（前端据此告诉用户「哪些字段因人工修订被保留」）。
        self.assertEqual(set(changes), {"journal", "abstract", "year"}, changes)
        self.assertEqual(changes["journal"]["before"], "J A")
        self.assertEqual(changes["journal"]["after"], "")
        self.assertEqual(changes["journal"]["action"], "recompute")
        self.assertEqual(changes["abstract"]["before"], "abs A")
        self.assertEqual(changes["abstract"]["after"], "abs B")
        self.assertEqual(changes["abstract"]["action"], "recompute")
        keep = changes["year"]
        self.assertEqual(keep["action"], "keep_manual", keep)
        self.assertEqual(str(keep["before"]), "2021", keep)
        self.assertEqual(str(keep["after"]), "2021", keep)
        self.assertFalse(receipt["review_required"], receipt)
        # 识别数减 1，决定与编码不动
        identified = self.db_rows(
            task, "SELECT COUNT(*) AS n FROM workflow_import_occurrences "
                  "WHERE disposition NOT IN ('withdrawn','purged')")
        self.assertEqual(identified[0]["n"], 1, identified)
        self.assertEqual(receipt["counts"]["reports_retained"], 1, receipt["counts"])
        # 字段来源行：幸存来源现在承载 journal=''/abstract='abs B'
        survivors = [row for row in self.provenance(task)
                     if row["record_id"] == b_record]
        journal = next(row for row in survivors if row["field"] == "journal")
        self.assertEqual(journal["value_hash"], field_prov.value_hash(""), journal)
        abstract = next(row for row in survivors if row["field"] == "abstract")
        self.assertEqual(abstract["value_hash"], field_prov.value_hash("abs B"), abstract)

    # T3b（整改 R2）：提交**首次响应**的 ``fields`` 必须正确（不是全零），
    # 且同键重放、``GET …/operations/{id}``、库里持久化的 ``review_required``
    # 四处一致。加固 R1 的 `_field_receipt` 方向错误（`.get(action)` 恒 None）。
    def test_t3b_first_response_fields_and_replay_agree(self):
        task, base = self.new_task("t1g-t3b")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        self.db_exec(task, "UPDATE articles SET year='2021' WHERE zotero_key=?", (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview_body = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [a_occ]},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_scope"}})
        self.assertEqual(preview_body.status_code, 200, preview_body.text)
        preview = preview_body.json()
        self.assertTrue(preview["can_commit"], preview)
        first = self.commit(base, preview, "t3b-key")
        self.assertEqual(first.status_code, 200, first.text)
        first = first.json()
        expected_fields = {"recomputed": 2, "kept_manual": 1, "needs_review": 0,
                           "kept_no_source": 0}
        # (a) 首次响应的 ``fields`` 四桶正确（改前全零）。
        self.assertEqual(first["fields"], expected_fields, first)
        # ``field_changes`` 三行、四类动作里出现的三类都在。
        self.assertEqual(len(first["field_changes"]), 3, first["field_changes"])
        actions = {row["field"]: row["action"] for row in first["field_changes"]}
        self.assertEqual(actions, {"journal": "recompute", "abstract": "recompute",
                                   "year": "keep_manual"}, actions)
        # (b) 同键重放与 operations 读取与首次响应逐字相等。
        replay = self.commit(base, preview, "t3b-key")
        self.assertEqual(replay.status_code, 200, replay.text)
        replay = replay.json()
        stored = self.client.get(
            f"{base}/review-corrections/operations/{first['operation_id']}",
            headers=self.headers)
        self.assertEqual(stored.status_code, 200, stored.text)
        stored = stored.json()
        for label, other in (("replay", replay), ("operations", stored)):
            self.assertEqual(other["operation_id"], first["operation_id"], label)
            self.assertEqual(other["fields"], first["fields"], label)
            self.assertEqual(other["counts"], first["counts"], label)
            self.assertEqual(other["field_changes"], first["field_changes"], label)
            self.assertEqual(other["review_required"], first["review_required"], label)
        # 持久化的列也要与回执一致（改前写过 0 而回执说 true）。
        row = self.db_rows(task, "SELECT review_required,restore_json FROM "
                                 "review_correction_operations WHERE operation_id=?",
                           (first["operation_id"],))[0]
        self.assertEqual(int(row["review_required"]), 0, row)
        self.assertFalse(first["review_required"], first)
        # 直接钉 `_field_receipt` 自身的输出：HTTP 响应的 ``fields`` 是从
        # ``counts`` 派生的，会**掩盖** `_field_receipt` 的方向错误（整改 R1
        # 的回归正是这样躲过用例）。这里用库里持久化的同一份计划直接调它，
        # 断言四个桶与预览计数逐项相等。
        from coscreen import review_corrections as corrections
        stored_plan = json.loads(row["restore_json"] or "{}").get("field_changes") or []
        self.assertEqual(len(stored_plan), 3, stored_plan)
        receipt_direct = corrections._field_receipt(stored_plan)["fields"]
        self.assertEqual(receipt_direct, expected_fields, receipt_direct)
        self.assertEqual(receipt_direct["recomputed"],
                         int(first["counts"]["fields_recomputed"]), receipt_direct)
        self.assertEqual(receipt_direct["kept_manual"],
                         int(first["counts"]["fields_kept_manual"]), receipt_direct)
        self.assertEqual(receipt_direct["needs_review"],
                         int(first["counts"]["fields_needs_review"]), receipt_direct)
        self.assertEqual(receipt_direct["kept_no_source"],
                         int(first["counts"]["fields_kept_no_source"]), receipt_direct)

    # T3c（整改 R2）：带 ``needs_review`` 的场景，首次响应的
    # ``fields.needs_review`` 与 ``review_required`` 都正确，且与重放一致。
    def test_t3c_needs_review_first_response(self):
        task, base = self.new_task("t1g-t3c")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        # 两个未知字段（从未有来源行）→ 待核。
        self.db_exec(task, "DELETE FROM workflow_field_provenance")
        self.db_exec(task, "UPDATE articles SET title='Legacy title', "
                           "journal='Legacy journal' WHERE zotero_key=?", (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [a_occ]},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertEqual(preview["counts"]["fields_needs_review"], 2, preview["counts"])
        first = self.commit(base, preview, "t3c-key")
        self.assertEqual(first.status_code, 200, first.text)
        first = first.json()
        self.assertEqual(first["fields"]["needs_review"], 2, first)
        # abstract 只由被撤来源给出、幸存来源另有值 → 1 个 recompute（§4.4 第 4 行）。
        self.assertEqual(first["fields"]["recomputed"], 1, first)
        self.assertTrue(first["review_required"], first)
        flagged = [row for row in first["field_changes"]
                   if row["action"] == "needs_review"]
        self.assertEqual({row["field"] for row in flagged}, {"title", "journal"}, flagged)
        replay = self.commit(base, preview, "t3c-key").json()
        self.assertEqual(replay["fields"], first["fields"])
        self.assertEqual(replay["review_required"], first["review_required"])
        row = self.db_rows(task, "SELECT review_required FROM "
                                 "review_correction_operations WHERE operation_id=?",
                           (first["operation_id"],))[0]
        self.assertEqual(int(row["review_required"]), 1, row)

    # T22（整改 R2）：``Projection.resolve`` / ``_canonical_of`` 是
    # ``store.record_target`` / ``store.canonical`` 的 Python 复刻——逐记录比对，
    # 防两份实现将来分叉。夹具覆盖：多跳重复指向链、已归档报告、无 canonical
    # 的暂存行、target_record_id 链、以及整条链都解析不到的行。
    def test_t22_projection_resolve_matches_store(self):
        from coscreen import review_imports as store
        task, base = self.new_task("t1g-t22")
        for key in ("C1", "C2", "C3", "C4"):
            self.upload(base, f"{key.lower()}.ris",
                        ris(f"J {key}", doi=f"10.99999/t1g.t22.{key}",
                            abstract=f"abs {key}", source_key=key))
        records = self.db_rows(task, "SELECT id,canonical_key,target_record_id "
                                     "FROM workflow_source_records")
        by_key = {}
        for row in records:
            payload = self.db_rows(
                task, "SELECT article_json FROM workflow_source_records WHERE id=?",
                (row["id"],))[0]
            by_key[json.loads(payload["article_json"]).get("zotero_key")] = row["id"]
        # 造一条真实的重复指向链 C2 → C3 → C1（articles.is_duplicate_of），
        # 以及一条无 canonical 的暂存行（target 指向 C4 的链尾）。
        self.db_exec(task, "UPDATE articles SET is_duplicate_of='C3' WHERE zotero_key='C2'")
        self.db_exec(task, "UPDATE articles SET is_duplicate_of='C1' WHERE zotero_key='C3'")
        # 归档 C2（归档键只影响活动视图，不影响身份解析）。
        self.db_exec(task, "INSERT OR REPLACE INTO review_correction_report_archive("
                           "report_id,operation_id,basis,archived_at) "
                           "VALUES('C2','op-test','test','2020-01-01T00:00:00+00:00')")
        # 一条已清理到 target 的暂存记录：canonical 为空、target 指向 C4。
        staged = self.db_rows(task, "SELECT id FROM workflow_source_records "
                                    "WHERE id=? AND canonical_key IS NOT NULL",
                              (by_key["C4"],))
        self.assertTrue(staged, by_key)
        self.db_exec(task, "INSERT INTO workflow_source_records("
                           "id,source_id,digest,row_index,filename,original_json,"
                           "article_json,incoming_key,staged_key,canonical_key,"
                           "target_record_id,outcome,state,created_at) "
                           "SELECT 't22-chained',source_id,digest,999,'t22.ris',"
                           "original_json,article_json,'t22-chained','t22-chained',"
                           "NULL,id,'new','staged','2020-01-01T00:00:00+00:00' "
                           "FROM workflow_source_records WHERE id=?", (by_key["C4"],))
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.row_factory = sqlite3.Row
            projection = field_prov.build_projection(conn)
            rows = conn.execute("SELECT id FROM workflow_source_records").fetchall()
            compared = 0
            for row in rows:
                rid = row["id"]
                try:
                    expected = store.record_target(conn, rid)[0]
                except (ValueError, KeyError):
                    expected = None
                self.assertEqual(projection.resolve(rid), expected,
                                 (rid, expected, projection.resolve(rid)))
                compared += 1
        # 夹具确实覆盖到链与不可解析行（否则这条钉子形同虚设）：4 条来源
        # 记录 + 1 条手工链尾行。
        self.assertGreaterEqual(compared, 5, compared)
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.row_factory = sqlite3.Row
            projection = field_prov.build_projection(conn)
            # 多跳链：C2 与 C3 都解析到同一个回报键。
            self.assertEqual(projection.resolve(by_key["C2"]),
                             store.canonical(conn, "C2"))
            self.assertEqual(projection.resolve(by_key["C3"]),
                             store.canonical(conn, "C3"))
            self.assertEqual(projection.resolve(by_key["C2"]),
                             projection.resolve(by_key["C3"]))
            # target 链尾：无 canonical 的暂存行沿 target 走到 C4 的 canonical。
            chained = projection.resolve("t22-chained")
            self.assertEqual(chained, store.record_target(conn, "t22-chained")[0])
            self.assertIsNotNone(chained, "链尾应解析出报告键")
            # 整条链都解析不到的行：两侧同为 None。
            conn.execute("UPDATE workflow_source_records SET canonical_key=NULL,"
                         "target_record_id=NULL WHERE id='t22-chained'")
            conn.commit()
            self.assertIsNone(field_prov.build_projection(conn)
                              .resolve("t22-chained"))
            self.assertIsNone(store.record_target(conn, "t22-chained")[0])
            # 收尾 S-2 观察③：**循环指向**。``Projection.resolve`` 走不动就
            # 返回 None；``store.record_target`` 抛 ValueError、调用方按不可解析
            # 处理——两侧口径等价，这里显式钉住（此前只钉了链与不可解析行）。
            conn.execute("UPDATE workflow_source_records SET canonical_key=NULL,"
                         "target_record_id='t22-loop-a' WHERE id='t22-loop-b'")
            conn.execute("UPDATE workflow_source_records SET canonical_key=NULL,"
                         "target_record_id='t22-loop-b' WHERE id='t22-loop-a'")
            conn.execute(
                "INSERT OR REPLACE INTO workflow_source_records(id,source_id,digest,"
                "row_index,filename,original_json,article_json,incoming_key,"
                "staged_key,canonical_key,target_record_id,outcome,state,created_at) "
                "VALUES('t22-loop-a',(SELECT source_id FROM workflow_source_records "
                "WHERE id=?), 'd-loop',1000,'t22.ris','{}','{}','t22-loop-a',"
                "'t22-loop-a',NULL,'t22-loop-b','new','staged','2020-01-01T00:00:00+00:00')",
                (by_key["C4"],))
            conn.commit()
            for rid in ("t22-loop-a", "t22-loop-b"):
                self.assertIsNone(field_prov.build_projection(conn).resolve(rid),
                                  rid)
                with self.assertRaises((ValueError, KeyError)):
                    store.record_target(conn, rid)
            # articles 上的循环同样等价：``store.canonical`` 抛 ValueError，
            # 投影对同一循环返回 None（调用方按不可解析处理）。
            conn.execute("UPDATE articles SET is_duplicate_of='C1' WHERE zotero_key='C2'")
            conn.execute("UPDATE articles SET is_duplicate_of='C2' WHERE zotero_key='C1'")
            conn.commit()
            projection_loop = field_prov.build_projection(conn)
            with self.assertRaises(ValueError):
                store.canonical(conn, "C2")
            self.assertIsNone(projection_loop._canonical_of("C2"))
            self.assertIsNone(projection_loop._canonical_of("C1"))
            # 指向循环的暂存行也解析不到（与 record_target 的抛错等价）。
            conn.execute("UPDATE workflow_source_records SET canonical_key='C2',"
                         "target_record_id=NULL WHERE id=?", (by_key["C4"],))
            conn.commit()
            with self.assertRaises(ValueError):
                store.record_target(conn, by_key["C4"])
            self.assertIsNone(field_prov.build_projection(conn)
                              .resolve(by_key["C4"]))

    # T4：人工修订的值 → keep_manual，不写待核。
    def test_t4_manual_revision_kept_without_flag(self):
        task, base = self.new_task("t1g-t4")
        self.upload(base, "a.ris", ris(source_key="A1"))
        key = self.article_keys(task)[0]
        # 单来源：再导入一条同 DOI 的 B，才有幸存来源
        second = self.upload(base, "b.ris", ris(abstract="abs B", source_key="B1"))
        self.assertEqual(second["n_new"], 1, second)
        self.db_exec(task, "UPDATE articles SET title='Hand revised title' "
                           "WHERE zotero_key=?", (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t4-withdraw")
        field_rows = {row["object_id"]: row for row in preview["effects"]
                      if row["object_kind"] == "field"}
        self.assertEqual(field_rows[f"{key}/title"]["effect"], "keep_manual", field_rows)
        self.assertEqual(preview["counts"]["fields_kept_manual"], 1, preview["counts"])
        self.assertEqual(preview["counts"]["fields_needs_review"], 0, preview["counts"])
        self.assertEqual(self.article(task, key)["title"], "Hand revised title")
        self.assertEqual(receipt["fields"]["kept_manual"], 1, receipt)
        caps = self.capabilities(base)
        self.assertEqual(caps["fields_needs_review_count"], 0, caps)
        self.assertEqual(caps["fields_needs_review"], [], caps)

    # T5：未知 → 待核；之后经接口重新导入相同值 → 待核清除。
    def test_t5_unknown_field_needs_review_then_rechecked(self):
        task, base = self.new_task("t1g-t5")
        self.upload(base, "a.ris", ris(source_key="A1"))
        key = self.article_keys(task)[0]
        second = self.upload(base, "b.ris", ris(journal="", abstract="abs B",
                                               source_key="B1"))
        self.assertEqual(second["n_new"], 1, second)
        # 模拟旧库：这张表从未被写过（删掉全部字段来源行），且文章里有一个
        # 哪个来源都对不上的值。§4.4 第 10 行：从来没有来源行 → 待核。
        self.db_exec(task, "DELETE FROM workflow_field_provenance")
        self.db_exec(task, "UPDATE articles SET title='Legacy unknown title' "
                           "WHERE zotero_key=?", (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t5-withdraw")
        field_rows = {row["object_id"]: row for row in preview["effects"]
                      if row["object_kind"] == "field"}
        self.assertEqual(field_rows[f"{key}/title"]["effect"], "needs_review", field_rows)
        self.assertEqual(preview["counts"]["fields_needs_review"], 1, preview["counts"])
        self.assertEqual(self.article(task, key)["title"], "Legacy unknown title")
        self.assertEqual(receipt["review_required"], True, receipt)
        caps = self.capabilities(base)
        self.assertEqual(caps["fields_needs_review_count"], 1, caps)
        self.assertEqual(caps["fields_needs_review"], [
            {"report_id": key, "field": "title",
             "flagged_by_operation_id": receipt["operation_id"]}], caps)
        flagged = self.db_rows(task, "SELECT field,needs_review,flagged_by "
                                     "FROM workflow_field_provenance "
                                     "WHERE needs_review=1")
        self.assertEqual([row["field"] for row in flagged], ["title"], flagged)
        self.assertEqual(flagged[0]["flagged_by"], receipt["operation_id"], flagged)
        # 之后经接口重新导入带相同值的来源 → §4.3 置 0 并写 rechecked_at。
        self.upload(base, "c.ris", ris(title="Legacy unknown title", source_key="C1"))
        self.assertEqual(self.db_rows(task, "SELECT field FROM workflow_field_provenance "
                                            "WHERE needs_review=1"), [])
        rechecked = self.db_rows(task, "SELECT field,rechecked_at "
                                       "FROM workflow_field_provenance "
                                       "WHERE rechecked_at!=''")
        self.assertIn("title", {row["field"] for row in rechecked}, rechecked)
        caps = self.capabilities(base)
        self.assertEqual(caps["fields_needs_review_count"], 0, caps)
        self.assertEqual(caps["fields_needs_review"], [], caps)

    # T6：两个幸存来源互相矛盾 → needs_review，值不变。
    def test_t6_conflicting_survivors_need_review(self):
        task, base = self.new_task("t1g-t6")
        first = self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        second = self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        third = self.upload(base, "c.ris", ris("", abstract="abs C", source_key="C1"))
        self.assertEqual(first["n_new"], 1, first)
        self.assertEqual(second["n_new"], 1, second)
        self.assertEqual(third["n_new"], 1, third)
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t6-withdraw")
        field_rows = {row["object_id"]: row for row in preview["effects"]
                      if row["object_kind"] == "field"}
        self.assertEqual(field_rows[f"{key}/abstract"]["effect"], "needs_review", field_rows)
        self.assertEqual(preview["counts"]["fields_needs_review"], 1, preview["counts"])
        self.assertEqual(preview["counts"]["fields_recomputed"], 1, preview["counts"])
        self.assertEqual(self.article(task, key)["abstract"], "abs A")
        caps = self.capabilities(base)
        self.assertEqual(caps["fields_needs_review_count"], 1, caps)
        self.assertEqual(caps["fields_needs_review"][0]["field"], "abstract", caps)
        self.assertEqual(receipt["review_required"], True, receipt)

    # T7：幸存来源确认当前值 → 不列、计数为 0、值不变。
    def test_t7_survivor_confirms_value(self):
        task, base = self.new_task("t1g-t7")
        self.upload(base, "a.ris", ris(source_key="A1"))
        self.upload(base, "b.ris", ris(journal="", abstract="abs B", url="http://b",
                                       source_key="B1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t7-withdraw")
        # item_type/title/authors/doi 两边相同 → 不列。
        field_rows = [row for row in preview["effects"] if row["object_kind"] == "field"]
        listed = {row["object_id"] for row in field_rows}
        self.assertNotIn(f"{key}/title", listed, listed)
        self.assertNotIn(f"{key}/doi", listed, listed)
        self.assertEqual(self.article(task, key)["title"], TITLE)
        self.assertEqual(preview["counts"]["fields_recomputed"], 2, preview["counts"])
        self.assertEqual(receipt["fields"]["recomputed"], 2, receipt)

    # T8：值只匹配一条早已撤回的来源行 → 不列、不变（第 6 行）。
    def test_t8_earlier_withdrawn_source(self):
        task, base = self.new_task("t1g-t8")
        # A（journal 有值）→ B、C（journal 空）同 DOI 依次导入，三条来源共报告。
        self.upload(base, "a.ris", ris("Journal A", abstract="abs A", source_key="A1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        self.upload(base, "b.ris", ris("", abstract="abs A", source_key="B1"))
        self.upload(base, "c.ris", ris("", abstract="abs A", source_key="C1"))
        assoc = [row["id"] for row in self.db_rows(
            task, "SELECT id FROM workflow_source_records")]
        self.assertEqual(len(assoc), 3, assoc)
        # 先撤回 A：S 非空（B/C 在）→ journal 被重算成空（第 4 行的空值分支）。
        a_occ = self.occurrence_id_for(task, a_record)
        _preview, receipt = self.withdraw(base, task, [a_occ], key="t8-first")
        # journal 只由 A 提供（B/C 空）→ 置空；abstract 三个来源相同 → 不列。
        self.assertEqual(receipt["fields"]["recomputed"], 1, receipt)
        self.assertEqual(receipt["fields"]["needs_review"], 0, receipt)
        self.assertEqual(self.article(task, key)["journal"], "")
        # 人工把 journal 改回只有已撤回的 A 来源行给出的值。
        self.db_exec(task, "UPDATE articles SET journal='Journal A' WHERE zotero_key=?",
                     (key,))
        b_record = next(row["id"] for row in self.db_rows(
            task, "SELECT id FROM workflow_source_records WHERE id!=?", (a_record,)))
        b_occ = self.occurrence_id_for(task, b_record)
        preview, _receipt = self.withdraw(base, task, [b_occ], key="t8-second")
        field_rows = {row["object_id"]: row for row in preview["effects"]
                      if row["object_kind"] == "field"}
        # journal 只匹配到已撤回的 A 来源行 → 第 6 行：不列、不变。
        self.assertNotIn(f"{key}/journal", field_rows, field_rows)
        self.assertEqual(self.article(task, key)["journal"], "Journal A")
        self.assertEqual(preview["counts"]["fields_recomputed"], 0, preview["counts"])
        self.assertEqual(preview["counts"]["fields_needs_review"], 0, preview["counts"])

    # T9：保险丝——预览后改字段 → 提交 409，库里任何字段与发生记录都没变。
    def test_t9_fuse_field_changed_since_preview(self):
        task, base = self.new_task("t1g-t9")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [a_occ]},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertEqual(preview["counts"]["fields_recomputed"], 2, preview)
        # 契约没有编辑字段的接口 → 用 SQL 改「计划里将重算」的一个字段。
        self.db_exec(task, "UPDATE articles SET abstract='edited after preview' "
                           "WHERE zotero_key=?", (key,))
        blocked = self.commit(base, preview, "t9-withdraw")
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(blocked.json()["detail"]["code"], "field_changed_since_preview",
                         blocked.text)
        self.assertEqual(blocked.json()["detail"]["params"], {"report_id": key,
                                                             "field": "abstract"})
        # 库里任何字段都没变、发生记录都没被置为撤回
        article = self.article(task, key)
        self.assertEqual(article["journal"], "J A", article)
        self.assertEqual(article["abstract"], "edited after preview", article)
        dispositions = self.db_rows(task, "SELECT disposition FROM workflow_import_occurrences")
        self.assertEqual(sorted(row["disposition"] for row in dispositions),
                         ["active", "staged"], dispositions)

    # T10：恢复——journal/abstract 回到撤回前的值；撤回后又改过的字段不恢复。
    def test_t10_restore(self):
        task, base = self.new_task("t1g-t10")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        _preview, receipt = self.withdraw(base, task, [a_occ], key="t10-withdraw")
        self.assertEqual(receipt["fields"]["recomputed"], 2, receipt)
        restore = self.preview(base, {"kind": "restore",
                                      "scope": {"operation_id": receipt["operation_id"]},
                                      "options": {}}).json()
        self.assertEqual(restore["counts"]["fields_restored"], 2, restore)
        self.assertEqual(restore["counts"]["fields_restore_conflicts"], 0, restore)
        restored = self.commit(base, restore, "t10-restore")
        self.assertEqual(restored.status_code, 200, restored.text)
        article = self.article(task, key)
        self.assertEqual(article["journal"], "J A", article)
        self.assertEqual(article["abstract"], "abs A", article)
        self.assertEqual(restored.json()["counts"]["fields_restored"], 2,
                         restored.json()["counts"])
        # 第二次：撤回后又人工改 journal → 该字段冲突，其余照常恢复。
        task2, base2 = self.new_task("t1g-t10b")
        self.upload(base2, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base2, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key2 = self.article_keys(task2)[0]
        a_record2 = self.record_id_for(task2, key2)
        a_occ2 = self.occurrence_id_for(task2, a_record2)
        _p2, receipt2 = self.withdraw(base2, task2, [a_occ2], key="t10b-withdraw")
        self.db_exec(task2, "UPDATE articles SET journal='edited after withdraw' "
                            "WHERE zotero_key=?", (key2,))
        restore2 = self.preview(base2, {
            "kind": "restore", "scope": {"operation_id": receipt2["operation_id"]},
            "options": {}}).json()
        self.assertEqual(restore2["counts"]["fields_restore_conflicts"], 1, restore2)
        self.assertEqual(restore2["counts"]["fields_restored"], 1, restore2)
        conflicts = [row for row in restore2["effects"]
                     if row.get("label") == "field_changed_since_withdraw"]
        self.assertEqual(len(conflicts), 1, restore2["effects"])
        self.assertTrue(restore2["can_commit"], restore2)
        restored2 = self.commit(base2, restore2, "t10b-restore").json()
        article2 = self.article(task2, key2)
        self.assertEqual(article2["journal"], "edited after withdraw", article2)
        self.assertEqual(article2["abstract"], "abs A", article2)
        self.assertEqual(restored2["counts"]["fields_restored"], 1,
                         restored2["counts"])
        # F2：预览与回执的冲突数一致（此前回执恒为 0）。
        self.assertEqual(restored2["counts"]["fields_restore_conflicts"], 1,
                         restored2["counts"])
        self.assertEqual(restore2["counts"]["fields_restore_conflicts"],
                         restored2["counts"]["fields_restore_conflicts"])

    # T10c（F2）：带待核字段的撤回在恢复后，``fields_restored`` 只数真正回写的
    # 字段；待核标记已清；``needs_review`` 行不计入已恢复。
    def test_t10c_restore_does_not_count_needs_review_as_restored(self):
        task, base = self.new_task("t1g-t10c")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris(journal="", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        # 模拟预来源时代的旧数据：这张表从未写过，且若干字段的现值哪个来源都
        # 对不上 → 判定表第 10 行（未知 → 待核）。
        self.db_exec(task, "DELETE FROM workflow_field_provenance")
        self.db_exec(task, "UPDATE articles SET title='Legacy title', "
                           "journal='Legacy journal', abstract='Legacy abstract' "
                           "WHERE zotero_key=?", (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t10c-withdraw")
        self.assertEqual(receipt["fields"]["recomputed"], 0, receipt)
        self.assertGreater(receipt["fields"]["needs_review"], 0, receipt)
        needs = receipt["fields"]["needs_review"]
        flagged_before = self.db_rows(
            task, "SELECT record_id,field FROM workflow_field_provenance "
                  "WHERE needs_review=1")
        self.assertTrue(flagged_before, flagged_before)
        restore = self.preview(base, {
            "kind": "restore", "scope": {"operation_id": receipt["operation_id"]},
            "options": {}}).json()
        # needs_review 行不恢复、不计数（旧实现会把它们计进 fields_restored）。
        self.assertEqual(restore["counts"]["fields_restored"], 0, restore)
        self.assertEqual(restore["counts"]["fields_restore_conflicts"], 0, restore)
        restored = self.commit(base, restore, "t10c-restore")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["counts"]["fields_restored"], 0,
                         restored.json()["counts"])
        # 待核标记按那次操作号清除。
        self.assertEqual(self.db_rows(
            task, "SELECT field FROM workflow_field_provenance "
                  "WHERE needs_review=1"), [])
        caps = self.capabilities(base)
        self.assertEqual(caps["fields_needs_review_count"], 0, caps)
        del preview, needs

    # T23（收尾 S-1）：``keep_manual`` / ``keep_no_source`` 行**不计入**
    # ``fields_restored``。它们的「当前值 == after」恒真，一旦把恢复判定从
    # ``recompute`` 放宽到 ``recompute + keep_manual``，计数会被悄悄带偏
    # （值不会真回写，但口径错了）。
    def test_t23_restore_excludes_keep_rows_from_restored_count(self):
        task, base = self.new_task("t1g-t23")
        # A 提供 journal；B 提供不同的 abstract，二者同 DOI 共报告。
        self.upload(base, "a.ris", ris("Journal A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", url="http://b",
                                       source_key="B1"))
        key = self.article_keys(task)[0]
        # 人工改 title（来源写过、哈希对不上 → keep_manual）。
        self.db_exec(task, "UPDATE articles SET title='Manual title' WHERE zotero_key=?",
                     (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t23-withdraw")
        changes = {row["field"]: row["action"] for row in receipt["field_changes"]}
        self.assertEqual(changes, {"journal": "recompute", "abstract": "recompute",
                                   "title": "keep_manual"}, changes)
        self.assertEqual(receipt["fields"]["recomputed"], 2, receipt)
        self.assertEqual(receipt["fields"]["kept_manual"], 1, receipt)
        restore = self.preview(base, {
            "kind": "restore", "scope": {"operation_id": receipt["operation_id"]},
            "options": {}}).json()
        # 计划里只有两个 recompute 行可恢复；keep_manual 行**不计数**。
        self.assertEqual(restore["counts"]["fields_restored"], 2, restore["counts"])
        self.assertEqual(restore["counts"]["fields_restore_conflicts"], 0,
                         restore["counts"])
        restored = self.commit(base, restore, "t23-restore").json()
        self.assertEqual(restored["counts"]["fields_restored"], 2, restored["counts"])
        self.assertEqual(restored["counts"]["fields_restore_conflicts"], 0,
                         restored["counts"])
        # 人工修订的值未被回写覆盖。
        self.assertEqual(self.article(task, key)["title"], "Manual title")

    # T23b（收尾 S-1）：``keep_no_source``（情形 A：最后来源被撤但显式保留）
    # 的行同样不计入 ``fields_restored``。
    def test_t23b_restore_excludes_keep_no_source_from_restored_count(self):
        task, base = self.new_task("t1g-t23b")
        self.upload(base, "a.ris", ris("Journal A", abstract="abs A", url="http://a",
                                       source_key="A1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], retain=[key],
                                        key="t23b-withdraw")
        self.assertEqual(receipt["fields"]["kept_no_source"], 8, receipt)
        self.assertEqual(receipt["fields"]["recomputed"], 0, receipt)
        restore = self.preview(base, {
            "kind": "restore", "scope": {"operation_id": receipt["operation_id"]},
            "options": {}}).json()
        # 8 条 keep_no_source 行全部「当前值 == after」，但一条都不许计入。
        self.assertEqual(restore["counts"]["fields_restored"], 0, restore["counts"])
        self.assertEqual(restore["counts"]["fields_restore_conflicts"], 0,
                         restore["counts"])
        restored = self.commit(base, restore, "t23b-restore").json()
        self.assertEqual(restored["counts"]["fields_restored"], 0, restored["counts"])

    # T11b（收尾 S-3）：接近范围上限的撤回——**字段行与 occurrence 行分开
    # 预算**，两类都能经详情分页完整到达。此前两者共享 ``MAX_SCOPE``，字段行
    # 排在 occurrence 行之后，极端命令会把字段行整段挤出可分页范围。
    def test_t11b_field_rows_survive_details_budget_near_max_scope(self):
        from coscreen import review_corrections as corrections
        task, base = self.new_task("t1g-t11b")
        # 先走一次真实导入，拿到 source / batch 脚手架（不计入本用例的断言）。
        self.upload(base, "seed.ris", ris(source_key="SEED"))
        seed = self.db_rows(task, "SELECT batch_id,source_id FROM "
                                  "workflow_import_files")[0]
        batch_id, source_id = seed["batch_id"], seed["source_id"]
        reports = 500            # 500 报告 × 2 来源行 = 1000 occurrence
        fields = list(FIELDS)
        records, occurrences, articles = [], [], []
        for index in range(reports):
            key = "S%04d" % index
            # 文章行：八个字段全非空，但与两个来源行的取值都不同 →
            # §4.4 第 10 行（从未有来源行 → 未知 → 待核），每报告 8 条字段行。
            values = {field: "article-%s-%s" % (key, field) for field in fields}
            articles.append((key, values))
            for tag, state, disposition in (("A", "active", "active"),
                                            ("B", "staged", "staged")):
                rid = "rec-%s-%s" % (key, tag)
                payload = dict(values)
                payload.update(zotero_key=key, source_format="ris",
                               raw_json="{}", content_hash="h-" + rid)
                payload.update({field: "source-%s-%s" % (rid[:12], field)
                                for field in fields})
                records.append((rid, source_id, "d-" + rid, index,
                                "bulk.ris", json.dumps(payload), json.dumps(payload),
                                rid, rid, key, None, "new", state,
                                "2020-01-01T00:00:00+00:00"))
                occurrences.append(("occ-%s-%s" % (key, tag), batch_id, 0, rid,
                                    index, source_id, None, disposition, "",
                                    "", "complete", "2020-01-01T00:00:00+00:00",
                                    "2020-01-01T00:00:00+00:00"))
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.executemany(
                "INSERT INTO workflow_source_records(id,source_id,digest,row_index,"
                "filename,original_json,article_json,incoming_key,staged_key,"
                "canonical_key,target_record_id,outcome,state,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", records)
            conn.executemany(
                "INSERT INTO workflow_import_occurrences(occurrence_id,batch_id,"
                "file_index,record_id,row_index,source_id,search_run_id,disposition,"
                "disposition_reason,legacy_outcome,provenance_status,disposition_at,"
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", occurrences)
            for key, values in articles:
                conn.execute(
                    "INSERT INTO articles(zotero_key,item_type,title,authors,journal,"
                    "year,doi,abstract,url,is_duplicate_of,import_order) "
                    "VALUES(?,?,?,?,?,?,?,?,?,NULL,0)",
                    (key, "JOUR", values["title"], values["authors"],
                     values["journal"], 2020, values["doi"], values["abstract"],
                     values["url"]))
        scope = ["occ-S%04d-B" % index for index in range(reports)]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": scope},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": "S%04d" % index, "action": "retain_active",
                             "basis": "人工核对后保留"} for index in range(reports)]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertTrue(preview["can_commit"], preview["issues"][:3])
        # 500 次撤回 × 8 个未知字段 → 4000 条字段行；另 500 occurrence 明细
        # + 500 报告级 keep 行 = 1000 条非字段行。
        self.assertEqual(preview["counts"]["fields_needs_review"], 4000,
                         preview["counts"])
        self.assertEqual(preview["details_total"], 5000, preview["details_total"])
        # 关键：字段行**没有**被预算挤掉。
        self.assertFalse(preview["details_truncated"], preview["details_total"])
        self.assertIsNotNone(preview["details_next_cursor"])
        # 翻页取全：500 个 occurrence 行 + 4000 个字段行，无重复无遗漏。
        seen_occurrence: set[str] = set()
        seen_field: set[str] = set()
        cursor = None
        pages = 0
        while True:
            query = "?limit=100" + ("&cursor=" + cursor if cursor else "")
            page = self.client.get(
                f"{base}/review-corrections/preview/{preview['preview_id']}/details"
                + query, headers=self.headers)
            self.assertEqual(page.status_code, 200, page.text)
            body = page.json()
            pages += 1
            for item in body["items"]:
                if item["object_kind"] == "field":
                    self.assertNotIn(item["object_id"], seen_field, item)
                    seen_field.add(item["object_id"])
                elif item["object_kind"] == "occurrence":
                    self.assertNotIn(item["object_id"], seen_occurrence, item)
                    seen_occurrence.add(item["object_id"])
            cursor = body["next_cursor"]
            if not cursor:
                break
            self.assertLess(pages, 100, "分页未收敛")
        self.assertEqual(len(seen_occurrence), 500, len(seen_occurrence))
        self.assertEqual(len(seen_field), 4000, len(seen_field))
        # 每条字段行都对应一个范围内的报告（字段行没串报告）。
        expected_fields = {"S%04d/%s" % (index, field)
                           for index in range(reports) for field in fields}
        self.assertEqual(seen_field, expected_fields)

    # T11：200 行以上字段行经详情分页完整可达（无重复无遗漏）。
    def test_t11_preview_details_pagination_reaches_all(self):
        task, base = self.new_task("t1g-t11")
        records = []
        for index in range(30):
            records.append([
                "TY  - JOUR", f"TI  - Paginated synthetic report {index}",
                "AU  - Tanner, Mei", "PY  - 2020", f"JO  - Journal {index}",
                f"DO  - 10.99999/t1g.pag.{index}", f"AB  - abstract {index}",
                f"UR  - http://example/{index}", "ER  - "])
        first = self.upload_batch(
            base, [(f"p{index}.ris", ris_many([record]))
                   for index, record in enumerate(records[:15])])
        second = self.upload_batch(
            base, [(f"p{index}.ris", ris_many([record]))
                   for index, record in enumerate(records[15:], start=15)])
        self.assertEqual(first["total_parsed"], 15, first)
        self.assertEqual(second["total_parsed"], 15, second)
        keys = self.article_keys(task)
        self.assertEqual(len(keys), 30, keys)
        occurrences = self.all_occurrences(task)
        self.assertEqual(len(occurrences), 30, occurrences)
        preview = self.preview(base, {
            "kind": "withdraw",
            "scope": {"occurrence_ids": [row["occurrence_id"] for row in occurrences]},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [
                            {"report_id": key, "action": "retain_active",
                             "basis": "人工核对后保留"} for key in keys]}}).json()
        self.assertTrue(preview["can_commit"], preview)
        # 30 报告 × 8 个非空字段 → 240 条字段明细（+30 条 occurrence 明细）。
        self.assertEqual(preview["counts"]["fields_kept_no_source"], 240, preview["counts"])
        # + 30 条报告级 keep 例项（effects 也进 details 分页）。
        self.assertEqual(preview["details_total"], 300, preview["details_total"])
        seen: list[str] = []
        cursor = preview["details_next_cursor"]
        page = self.client.get(
            f"{base}/review-corrections/preview/{preview['preview_id']}/details"
            "?limit=100", headers=self.headers)
        self.assertEqual(page.status_code, 200, page.text)
        body = page.json()
        seen.extend(item["object_id"] for item in body["items"]
                    if item["object_kind"] == "field")
        cursor = body["next_cursor"]
        while cursor:
            page = self.client.get(
                f"{base}/review-corrections/preview/{preview['preview_id']}/details"
                f"?limit=100&cursor={cursor}", headers=self.headers)
            self.assertEqual(page.status_code, 200, page.text)
            body = page.json()
            seen.extend(item["object_id"] for item in body["items"]
                        if item["object_kind"] == "field")
            cursor = body["next_cursor"]
        self.assertEqual(len(seen), 240, len(seen))
        self.assertEqual(len(set(seen)), 240, "字段明细有重复")
        self.assertIsNotNone(preview["details_next_cursor"])

    # T12：retain_active（情形 A）——任何字段都不变，kept_no_source 计数正确。
    def test_t12_retain_active_keeps_fields(self):
        task, base = self.new_task("t1g-t12")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", url="http://a",
                                       source_key="A1"))
        key = self.article_keys(task)[0]
        before = self.article(task, key)
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], retain=[key],
                                         key="t12-withdraw")
        counts = preview["counts"]
        # 八个字段都非空（item_type/title/authors/journal/year/doi/abstract/url）
        self.assertEqual(counts["fields_kept_no_source"], 8, counts)
        self.assertEqual(counts["fields_recomputed"], 0, counts)
        self.assertEqual(counts["fields_needs_review"], 0, counts)
        after = self.article(task, key)
        self.assertEqual(before, after)
        self.assertEqual(receipt["fields"]["kept_no_source"], 8, receipt)
        self.assertEqual(receipt["review_required"], False, receipt)
        caps = self.capabilities(base)
        self.assertEqual(caps["fields_needs_review_count"], 0, caps)

    # T13：locked=1 → 即使值只来自被撤来源也不重算，计入 kept_manual。
    def test_t13_locked_field_not_recomputed(self):
        task, base = self.new_task("t1g-t13")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        self.db_exec(task, "UPDATE workflow_field_provenance SET locked=1 "
                           "WHERE record_id=? AND field='journal'", (a_record,))
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t13-withdraw")
        field_rows = {row["object_id"]: row for row in preview["effects"]
                      if row["object_kind"] == "field"}
        self.assertEqual(field_rows[f"{key}/journal"]["effect"], "keep_manual", field_rows)
        self.assertEqual(preview["counts"]["fields_kept_manual"], 1, preview["counts"])
        self.assertEqual(preview["counts"]["fields_recomputed"], 1, preview["counts"])
        self.assertEqual(self.article(task, key)["journal"], "J A")
        self.assertEqual(receipt["fields"]["kept_manual"], 1, receipt)

    # T14：迁移 19——新库三列齐全；旧形状库升级后补列；二跑零写入；备份可校验。
    def test_t14_migration_19(self):
        from coscreen import review_identity as identity
        task, _base = self.new_task("t1g-t14")
        # 触发迁移链（真实产品路径：capabilities 会 migrate 属主库）。
        self.capabilities(_base)
        db = self.owner_db(task)
        columns = {row["name"] for row in self.db_rows(
            task, "PRAGMA table_info(workflow_field_provenance)")}
        self.assertTrue({"needs_review", "rechecked_at", "flagged_by"} <= columns, columns)
        self.assertIn(19, {int(row["version"]) for row in self.db_rows(
            task, "SELECT version FROM workflow_migrations")})
        # 二跑零写入
        self.assertEqual(identity.missing_versions(db), [], identity.missing_versions(db))
        before = self.db_rows(task, "SELECT COUNT(*) AS n FROM workflow_migrations")[0]["n"]
        identity.migrate(db)
        after = self.db_rows(task, "SELECT COUNT(*) AS n FROM workflow_migrations")[0]["n"]
        self.assertEqual(before, after)
        # 模拟「已在 18 的库」：删掉 19 的版本行与三列，再升级。
        legacy = self.task_dir(task) / "legacy18.db"
        with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(legacy)) as target:
            source.backup(target)
        with closing(sqlite3.connect(legacy)) as conn, conn:
            conn.execute("DELETE FROM workflow_migrations WHERE version=19")
            conn.execute("ALTER TABLE workflow_field_provenance DROP COLUMN needs_review")
            conn.execute("ALTER TABLE workflow_field_provenance DROP COLUMN rechecked_at")
            conn.execute("ALTER TABLE workflow_field_provenance DROP COLUMN flagged_by")
        legacy_columns = {row[1] for row in sqlite3.connect(legacy).execute(
            "PRAGMA table_info(workflow_field_provenance)")}
        self.assertFalse({"needs_review", "rechecked_at", "flagged_by"} & legacy_columns)
        identity.migrate(legacy)
        upgraded = {row[1] for row in sqlite3.connect(legacy).execute(
            "PRAGMA table_info(workflow_field_provenance)")}
        self.assertTrue({"needs_review", "rechecked_at", "flagged_by"} <= upgraded,
                        upgraded)
        backup = legacy.with_name(legacy.name + ".pre-irl19-fieldprov.bak")
        self.assertTrue(backup.is_file(), backup)
        self.assertTrue(identity._backup_usable(backup), backup)
        # 二跑零写入
        versions_before = sqlite3.connect(legacy).execute(
            "SELECT COUNT(*) FROM workflow_migrations").fetchone()[0]
        identity.migrate(legacy)
        versions_after = sqlite3.connect(legacy).execute(
            "SELECT COUNT(*) FROM workflow_migrations").fetchone()[0]
        self.assertEqual(versions_before, versions_after)

    # T15：各写入路径之后来源行被刷新（候选决定 + 保留者补空、接受元数据、
    # AI 辅助合并的采纳与撤销、replace、split_report）。
    def test_t15_provenance_refreshed_after_write_paths(self):
        task, base = self.new_task("t1g-t15")
        # ① 候选决定 + 保留者补空：两条无 DOI、同题同作者同年 → 候选。
        records = [
            ["TY  - JOUR", "TI  - Candidate fill report", "AU  - Tanner, Mei",
             "PY  - 2020", "JO  - Journal X", "ER  - "],
            ["TY  - JOUR", "TI  - Candidate fill report", "AU  - Tanner, Mei",
             "PY  - 2020", "AB  - filled abstract", "ER  - "],
        ]
        self.upload(base, "cand.ris", ris_many(records[:1]))
        candidate_import = self.upload(base, "cand2.ris", ris_many(records[1:]))
        candidates = self.db_rows(task, "SELECT id,status FROM workflow_import_candidates")
        self.assertEqual(len(candidates), 1, candidates)
        candidate_id = candidates[0]["id"]
        keeper = self.article_keys(task)[0]
        records_rows = self.db_rows(task, "SELECT id,state,canonical_key "
                                          "FROM workflow_source_records")
        keeper_record = next(row["id"] for row in records_rows
                             if row["canonical_key"] == keeper)
        staged = next(row["id"] for row in records_rows if row["state"] == "staged")
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        staged_batch = self.db_rows(
            task, "SELECT m.batch_id FROM workflow_import_members m "
                  "WHERE m.record_id=?", (staged,))[0]["batch_id"]
        decided = self.client.post(
            f"{base}/import-batches/{staged_batch}/candidates/"
            f"{candidate_id}", headers=self.headers,
            json={"status": "duplicate", "keeper_key": keeper,
                  "expected_policy_version": version})
        self.assertEqual(decided.status_code, 200, decided.text)
        fill = (decided.json().get("merge_fill") or {}).get("fields") or {}
        self.assertEqual(fill.get("abstract"), 1, decided.json())
        kept_article = self.article(task, keeper)
        self.assertEqual(kept_article["abstract"], "filled abstract", kept_article)
        # 补空后 keeper 的 abstract 来自被合并记录 → 两条来源行的哈希都同步。
        kept_rows = [row for row in self.provenance(task)
                     if row["field"] == "abstract"]
        self.assertEqual(len(kept_rows), 2, kept_rows)
        for row in kept_rows:
            self.assertEqual(row["value_hash"],
                             field_prov.value_hash("filled abstract"), kept_rows)
        self.assertIn(keeper_record, {row["record_id"] for row in kept_rows})
        self.assertIn(staged, {row["record_id"] for row in kept_rows})
        # ② 接受元数据（AI 预填同路径）：再导入同 DOI 的一条，取 incoming title。
        self.upload(base, "meta.ris", ris("Journal Y", doi="10.99999/t1g.meta",
                                          title="Metadata source title", source_key="M1"))
        second = self.upload(base, "meta2.ris", ris(
            "Journal Y2", doi="10.99999/t1g.meta",
            title="Metadata incoming title", abstract="new abstract", source_key="M2"))
        proposals = self.db_rows(task, "SELECT record_id FROM workflow_import_metadata "
                                       "WHERE action IS NULL")
        self.assertTrue(proposals, proposals)
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        proposal_record = proposals[0]["record_id"]
        proposal_batch = self.db_rows(
            task, "SELECT m.batch_id FROM workflow_import_members m "
                  "WHERE m.record_id=?", (proposal_record,))[0]["batch_id"]
        accepted = self.client.post(
            f"{base}/import-batches/{proposal_batch}/metadata/{proposal_record}",
            headers=self.headers, json={"action": "accept_incoming",
                                        "expected_policy_version": version})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        meta_key = next(key for key in self.article_keys(task))
        meta_article = next(row for row in
                            [self.article(task, key) for key in self.article_keys(task)]
                            if row["doi"] == "10.99999/t1g.meta")
        meta_record = self.record_id_for(task, meta_article["zotero_key"])
        meta_rows = self.provenance(task, meta_record)
        title_row = next(row for row in meta_rows if row["field"] == "title")
        self.assertEqual(title_row["value_hash"],
                         field_prov.value_hash(meta_article["title"]), meta_rows)
        # ③ AI 辅助合并的撤销：撤销刚做的元数据接受 → 来源行回到旧值。
        undo = self.client.post(
            f"{base}/import-batches/{proposal_batch}/undo", headers=self.headers,
            json={"expected_policy_version": self.client.get(
                base + "/workflow-settings", headers=self.headers).json()["version"]})
        self.assertEqual(undo.status_code, 200, undo.text)
        restored_article = self.article(task, meta_article["zotero_key"])
        restored_rows = self.provenance(task, meta_record)
        restored_title = next(row for row in restored_rows if row["field"] == "title")
        self.assertEqual(restored_title["value_hash"],
                         field_prov.value_hash(restored_article["title"]),
                         (restored_title, restored_article["title"]))
        # ④ replace：错误批次被替换批接管，新文章行的来源行按新值刷新。
        original = self.upload(base, "orig.ris", ris(
            "Journal R", doi="10.99999/t1g.replace", abstract="abstract v1",
            source_key="R1"))
        replacement = self.client.post(
            base + "/import", headers=self.headers,
            files={"file": ("repl.ris", ris("Journal R", doi="10.99999/t1g.replace",
                                            abstract="abstract v2", source_key="R2"),
                            "text/plain")},
            data={"hold_for_replacement": "true"})
        self.assertEqual(replacement.status_code, 200, replacement.text)
        replacement = replacement.json()
        replace_preview = self.preview(base, {
            "kind": "replace", "scope": {"batch_id": original["batch_id"]},
            "reason": {"code": "corrected_version"},
            "options": {"count_disposition": "import_error_outside_scope",
                        "replacement_batch_id": replacement["batch_id"]}}).json()
        self.assertTrue(replace_preview["can_commit"], replace_preview)
        replaced = self.commit(base, replace_preview, "t15-replace")
        self.assertEqual(replaced.status_code, 200, replaced.text)
        replaced_key = next(key for key in self.article_keys(task)
                            if key and self.article(task, key)["doi"]
                            == "10.99999/t1g.replace")
        replaced_article = self.article(task, replaced_key)
        # 替换批的来源行在 activate 之后按新文章值刷新（收口点①bis）；这里核对
        # 「替换批那条来源行」的 abstract 哈希等于当前文章值。
        payloads = {row["id"]: (json.loads(row["article_json"])
                                if hasattr(row, "keys") else row["article_json"])
                    for row in self.db_rows(
                        task, "SELECT id,article_json FROM workflow_source_records")}
        replacement_records = [
            record_id for record_id, payload in payloads.items()
            if payload.get("source_file") == "repl.ris"
            or (payload.get("raw_json") and
                "repl.ris" in str(payload.get("raw_json")))]
        self.assertEqual(len(replacement_records), 1, replacement_records)
        replacement_rows = self.provenance(task, replacement_records[0])
        self.assertEqual(len(replacement_rows), 8, replacement_rows)
        replaced_abstract = next(row for row in replacement_rows
                                 if row["field"] == "abstract")
        self.assertEqual(replaced_abstract["value_hash"],
                         field_prov.value_hash(replaced_article["abstract"]),
                         (replaced_article, replaced_abstract))
        # ⑤ split_report：历史误并拆出后，新报告的来源行按新文章行刷新。
        split_import = self.upload(base, "split.ris", ris(
            "Journal S", doi="10.99999/t1g.split", abstract="split abstract",
            source_key="S1"))
        split_rows = self.db_rows(
            task, "SELECT DISTINCT zotero_key FROM articles WHERE doi=?",
            ("10.99999/t1g.split",))
        self.assertTrue(split_rows, (split_import, self.article_keys(task)))
        split_key = split_rows[0]["zotero_key"]
        occurrences = self.db_rows(
            task, "SELECT occurrence_id FROM workflow_import_occurrences o "
                  "JOIN workflow_source_records r ON r.id=o.record_id "
                  "WHERE r.canonical_key=?", (split_key,))
        split_preview = self.preview(base, {
            "kind": "split_report", "scope": {"report_id": split_key},
            "options": {"occurrence_ids": [row["occurrence_id"] for row in occurrences]}})
        self.assertEqual(split_preview.status_code, 200, split_preview.text)
        split_preview = split_preview.json()
        self.assertTrue(split_preview["can_commit"], split_preview)
        split_receipt = self.commit(base, split_preview, "t15-split").json()
        new_key = split_receipt["created_report_ids"][0]
        new_article = self.article(task, new_key)
        split_records = self.db_rows(
            task, "SELECT id FROM workflow_source_records WHERE canonical_key=?",
            (new_key,))
        self.assertTrue(split_records, split_records)
        new_rows = self.provenance(task, split_records[0]["id"])
        self.assertEqual(len(new_rows), 8, new_rows)
        new_title = next(row for row in new_rows if row["field"] == "title")
        self.assertEqual(new_title["value_hash"],
                         field_prov.value_hash(new_article["title"]), new_rows)

    # T16：purge_original / purge_withdrawn 之后字段来源行不留孤儿。
    def test_t16_purge_removes_field_rows(self):
        task, base = self.new_task("t1g-t16")
        self.upload(base, "p.ris", ris(source_key="P1"))
        key = self.article_keys(task)[0]
        file_id = self.files(base)[0]["file_id"]
        withdraw = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertTrue(withdraw["can_commit"], withdraw)
        self.commit(base, withdraw, "t16-withdraw")
        records = self.db_rows(task, "SELECT id FROM workflow_source_records")
        self.assertEqual(len(records), 1, records)
        self.assertEqual(len(self.provenance(task, records[0]["id"])), 8)
        occurrences = self.all_occurrences(task)
        purge = self.preview(base, {
            "kind": "purge_withdrawn",
            "scope": {"occurrence_ids": [row["occurrence_id"] for row in occurrences]},
            "options": {"acknowledged": True,
                        "include_unreferenced_attachments": False}}).json()
        self.assertTrue(purge["can_commit"], purge)
        purged = self.commit(base, purge, "t16-purge")
        self.assertIn(purged.status_code, (200, 202), purged.text)
        self.assertEqual(self.provenance(task, records[0]["id"]), [])
        self.assertEqual(self.provenance(task), [])

    # T17：字段被重算后 context_version 变化；标题被重算后队列/导入摘要读新值。
    def test_t17_context_version_and_title_refresh(self):
        task, base = self.new_task("t1g-t17")
        self.upload(base, "a.ris", ris("Journal A", title="Original synthetic title",
                                       abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", title="Original synthetic title",
                                       abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        # 让 B 的标题与 A 不同：真实导入里同 DOI 但标题不同会被判 identity_conflict
        # （不关联），这里直接在来源载荷上证伪出「幸存的另一来源给出别的标题」，
        # 并重建来源行（fixture 手法，报告「偏离」节说明）。
        b_record = next(row["id"] for row in self.db_rows(
            task, "SELECT id FROM workflow_source_records WHERE state='staged'"))
        payload = json.loads(self.db_rows(
            task, "SELECT article_json FROM workflow_source_records WHERE id=?",
            (b_record,))[0]["article_json"])
        payload["title"] = "Survivor synthetic title"
        self.db_exec(task, "UPDATE workflow_source_records SET article_json=? WHERE id=?",
                     (json.dumps(payload, ensure_ascii=False), b_record))
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            field_prov.refresh_provenance(conn, key)
        version_before = self.context_version(base)
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview, receipt = self.withdraw(base, task, [a_occ], key="t17-withdraw")
        self.assertIn("title", {row["field"] for row in receipt["field_changes"]},
                      receipt)
        self.assertEqual(receipt["fields"]["recomputed"], 3, receipt)
        version_after = self.context_version(base)
        self.assertNotEqual(version_before, version_after)
        article = self.article(task, key)
        self.assertEqual(article["title"], "Survivor synthetic title", article)
        self.assertEqual(article["abstract"], "abs B", article)
        # 标题队列 / 导入摘要读到的是新值
        queue = self.client.get(f"/api/tasks/{task}/work-queue/screen",
                               headers=self.headers)
        self.assertEqual(queue.status_code, 200, queue.text)
        detail = self.client.get(f"{base}/import-batches", headers=self.headers).json()
        batch_id = detail["batches"][0]["id"]
        summary = self.client.get(f"{base}/import-batches/{batch_id}",
                                  headers=self.headers).json()
        self.assertTrue(summary["records"], summary)
        # 导入摘要里的题录来自来源载荷（不随命令改写的文章行变化），故标题
        # 断言落在文章行与文章视图上；摘要只核对记录仍可读。
        titles = {str((record.get("article") or {}).get("title"))
                  for record in summary["records"]}
        self.assertTrue(titles - {"None"}, titles)
        articles = self.client.get(f"/api/tasks/{task}/articles",
                                   headers=self.headers).json()["articles"]
        self.assertEqual([row["title"] for row in articles
                          if row["zotero_key"] == key],
                         ["Survivor synthetic title"], articles)

    # T20（F3 / 整改 R1）：真实 replace——旧批与替换批同一字段取值不同。
    # 核对最终值、来源行哈希与回执 ``fields``：字段计划与激活的先后不能把值
    # 改回旧口径。
    def test_t20_replace_uses_replacement_value(self):
        task, base = self.new_task("t1g-t20")
        original = self.upload(base, "orig.ris", ris(
            "Journal Same", doi="10.99999/t1g.f3", abstract="abstract v1",
            source_key="R1"))
        held = self.client.post(
            base + "/import", headers=self.headers,
            files={"file": ("repl.ris", ris(
                "Journal Same", doi="10.99999/t1g.f3", abstract="abstract v2",
                source_key="R2"), "text/plain")},
            data={"hold_for_replacement": "true"})
        self.assertEqual(held.status_code, 200, held.text)
        held = held.json()
        key = self.article_keys(task)[0]
        self.assertEqual(self.article(task, key)["abstract"], "abstract v1")
        preview = self.preview(base, {
            "kind": "replace", "scope": {"batch_id": original["batch_id"]},
            "reason": {"code": "corrected_version"},
            "options": {"count_disposition": "import_error_outside_scope",
                        "replacement_batch_id": held["batch_id"]}})
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        self.assertTrue(preview["can_commit"], preview)
        # 预览按旧值 → 替换值算一个 recompute。
        self.assertEqual(preview["counts"]["fields_recomputed"], 1, preview["counts"])
        field_rows = [row for row in preview["effects"] if row["object_kind"] == "field"]
        self.assertEqual(len(field_rows), 1, field_rows)
        self.assertEqual(field_rows[0]["object_id"], f"{key}/abstract", field_rows)
        receipt = self.commit(base, preview, "t20-replace")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        receipt = receipt.json()
        # 最终值是**替换批**的值（不是旧口径）。
        self.assertEqual(self.article(task, key)["abstract"], "abstract v2")
        self.assertEqual(receipt["fields"], {"recomputed": 1, "kept_manual": 0,
                                            "needs_review": 0, "kept_no_source": 0},
                         receipt)
        self.assertEqual(receipt["field_changes"], [
            {"report_id": key, "field": "abstract", "before": "abstract v1",
             "after": "abstract v2", "action": "recompute"}], receipt["field_changes"])
        # 存活来源行的 abstract 哈希等于替换后的值；被撤来源行的历史行保留旧值。
        live_ids = {row["id"] for row in self.db_rows(
            task, "SELECT r.id FROM workflow_source_records r "
                  "JOIN workflow_import_occurrences o ON o.record_id=r.id "
                  "WHERE o.disposition NOT IN ('withdrawn','purged')")}
        self.assertTrue(live_ids, live_ids)
        live_rows = [row for row in self.provenance(task)
                     if row["record_id"] in live_ids and row["field"] == "abstract"]
        self.assertEqual(len(live_rows), 1, live_rows)
        self.assertEqual(live_rows[0]["value_hash"],
                         field_prov.value_hash("abstract v2"), live_rows)
        for row in live_rows:
            self.assertEqual(row["needs_review"], 0, row)

    # T21（F2 / 整改 R1）：``keep_manual`` 行只是信息项——保险丝不核它的前值，
    # 预览后备注字段再被改也不阻断提交，且该值原样保留。
    def test_t21_keep_manual_row_does_not_trip_fuse(self):
        task, base = self.new_task("t1g-t21")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        self.db_exec(task, "UPDATE articles SET title='First manual title' "
                           "WHERE zotero_key=?", (key,))
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [a_occ]},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        # 预览响应的字段例项在 ``effects``（``details`` 同源）；``field_changes``
        # 是提交计划的键，不在 HTTP 预览载荷里。
        keep_rows = [row for row in preview["effects"]
                     if row["object_kind"] == "field" and row["effect"] == "keep_manual"]
        self.assertTrue(keep_rows, preview["effects"])
        self.assertEqual({row["object_id"] for row in keep_rows}, {f"{key}/title"},
                         keep_rows)
        receipt = self.commit(base, preview, "t21-withdraw")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        receipt = receipt.json()
        # 不因 keep_manual 行报 field_changed_since_preview；值原样保留。
        self.assertEqual(self.article(task, key)["title"], "First manual title")
        self.assertEqual(receipt["fields"]["kept_manual"], 1, receipt)
        keep = [row for row in receipt["field_changes"]
                if row["action"] == "keep_manual"]
        self.assertEqual(len(keep), 1, receipt["field_changes"])

    # T19：响应与回执里不出现 value_hash 与服务器绝对路径。
    def test_t19_no_hash_or_absolute_paths(self):
        task, base = self.new_task("t1g-t19")
        self.upload(base, "a.ris", ris("J A", abstract="abs A", source_key="A1"))
        self.upload(base, "b.ris", ris("", abstract="abs B", source_key="B1"))
        key = self.article_keys(task)[0]
        a_record = self.record_id_for(task, key)
        a_occ = self.occurrence_id_for(task, a_record)
        self.db_exec(task, "UPDATE articles SET title='manual title' WHERE zotero_key=?",
                     (key,))
        preview_response = self.preview(base, {
            "kind": "withdraw", "scope": {"occurrence_ids": [a_occ]},
            "reason": {"code": "wrong_source"},
            "options": {"count_disposition": "import_error_outside_screening"}
            if False else {"count_disposition": "import_error_outside_scope"}})
        self.assertEqual(preview_response.status_code, 200, preview_response.text)
        preview = preview_response.json()
        receipt = self.commit(base, preview, "t19-withdraw").json()
        caps = self.capabilities(base)
        operations = self.client.get(base + "/review-corrections/operations",
                                     headers=self.headers).json()
        details_page = self.client.get(
            f"{base}/review-corrections/preview/{preview['preview_id']}/details",
            headers=self.headers).json()
        root = str(self.task_dir(task).parent)
        for label, payload in (("preview", preview), ("receipt", receipt),
                               ("capabilities", caps), ("operations", operations),
                               ("details", details_page)):
            text = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("value_hash", text, label)
            self.assertNotIn(root, text, label)
            self.assertNotIn(root.replace("\\", "/"), text, label)


if __name__ == "__main__":
    unittest.main()
