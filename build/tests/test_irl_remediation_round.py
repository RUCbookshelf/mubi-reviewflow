# -*- coding: utf-8 -*-
"""IRL-1 T1-D｜B2 复审 FAIL/须修项的整改回归（单人路径）。

覆盖（发现编号见每条用例 docstring）：

  F-A  撤回未激活行离开待激活；普通激活不得复活；restore 唯一回逆
  F-B  split_report assignments 逐对象归属校验（越权/报告键 → 422）
  F-C  purge_original 后两条下载路径都 410 original_removed
  F-D  归档键读取失败 → 503 storage_unavailable（单人）
  N-C1 工作存储写入使旧预览失效（参数化每个存储）
  N-P1 预览详情 240 行全部可达；1200 行分页无缺失无重复（N-P2 游标）
  N-F2b 激活后来路状态刷新为 complete
  N-R1 人工补录题录不计入两个待核计数
  N-S1 附件清理包含性校验（越界不删）
  C-B4 M5/M8 变异：awaiting 行不得进入标题/模糊组
  C-B1 b4 变异：拆出不复制原报告决定
  C-R2 replace 新旧同报告沿用原 report_id
  S-1  同摘要另一行不阻断 purge_original

全部走真实 HTTP 与真实 SQLite（合成数据、临时任务目录）。
运行：``pytest build/tests/test_irl_remediation_round.py -q``。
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

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_irl1_t1d_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from custom_backend.main import app  # noqa: E402
from coscreen import import_history  # noqa: E402
from coscreen import review_corrections as corrections  # noqa: E402
from coscreen import review_imports as store  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend.security import login_limiter, rate_limit_key  # noqa: E402

#: 单进程注册限流按直连对端计数（5 次/分钟）；整目录合跑时多个套件累计会
#: 撞 429。注册前复位本对端的 register 桶（与 test_r7_g01_bcrypt.py 同一
#: 惯例；``reset`` 只 pop 该对端的一次桶，无其它副作用）。
_REGISTER_PEER_KEY = rate_limit_key("register", "testclient", None)


def _reset_register_limit() -> None:
    login_limiter.reset(_REGISTER_PEER_KEY)


def ris(kind: str, title: str, journal: str, *, doi: str = "",
        authors: str = "Tanner, Mei", year: str = "2024",
        source_key: str | None = None) -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}",
             f"JO  - {journal}"]
    if doi:
        lines.append(f"DO  - {doi}")
    if source_key:
        lines.append(f"ID  - {source_key}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def many_ris(count: int, prefix: str) -> bytes:
    out = []
    for i in range(count):
        out.append("\n".join([
            "TY  - JOUR", f"TI  - {prefix} synthetic report {i}",
            "AU  - Tanner, Mei", "PY  - 2024", "JO  - Journal Bulk",
            f"DO  - 10.99999/{prefix}.{i}", f"ID  - {prefix}K{i}", "ER  - ", ""]))
    return "\n".join(out).encode("utf-8")


class Helpers:
    #: 单进程注册限流按来源 IP 计数：整模块只注册一次，各类共用同一身份。
    _SHARED = {}

    @classmethod
    def setUpClass(cls):
        if 'client' not in Helpers._SHARED:
            client = TestClient(app)
            client.__enter__()
            _reset_register_limit()
            out = client.post("/api/auth/register",
                              json={"username": "irl1t1d-shared@example.test",
                                    "password": "Irl1-T1D-Tests-2026"})
            assert out.status_code == 200, out.text
            body = out.json()
            Helpers._SHARED['client'] = client
            Helpers._SHARED['user'] = {"user_id": body["user"]["id"],
                                       "username": body["user"]["username"]}
            Helpers._SHARED['headers'] = {"Authorization": "Bearer " + body["token"]}
        cls.client = Helpers._SHARED['client']
        cls.user = Helpers._SHARED['user']
        cls.headers = Helpers._SHARED['headers']

    @classmethod
    def tearDownClass(cls):
        # 共享 client 由模块末尾统一关闭。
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

    def upload(self, base: str, name: str, payload: bytes, **data):
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")}, data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def upload_batch(self, base: str, files: list[tuple[str, bytes]], **data):
        response = self.client.post(
            base + "/import-batch", headers=self.headers,
            files=[("files", (name, payload, "text/plain")) for name, payload in files],
            data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def files(self, base: str) -> list[dict]:
        batches = self.client.get(base + "/import-batches", headers=self.headers).json()["batches"]
        out = []
        for batch in batches:
            detail = self.client.get(f"{base}/import-batches/{batch['id']}",
                                     headers=self.headers).json()
            out.extend({'batch_id': batch['id'], **item} for item in detail["files"])
        return out

    def occurrences(self, task_id: str, batch_id: str) -> list[dict]:
        response = self.client.get(
            f"/api/tasks/{task_id}/import-batches/{batch_id}/occurrences?limit=100",
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def preview(self, base: str, command: dict):
        return self.client.post(base + "/review-corrections/preview",
                                headers=self.headers, json=command)

    def commit(self, base: str, preview: dict, key: str):
        return self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": key},
            json={"preview_id": preview["preview_id"],
                  "context_version": preview["context_version"]})

    def decide(self, base: str, key: str, decision: str = "include", stage: str = "screen"):
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def article_keys(self, task_id: str) -> list[str]:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return [a["zotero_key"] for a in response.json()["articles"]]

    def db_rows(self, task_id: str, sql: str, params=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def make_staged(self, base: str, task: str, name: str = "staged.ris"):
        """先给已激活报告一条决定（任务变 researched/受保护），再导入 → 暂存。"""
        first = self.upload(base, "active.ris",
                            ris("JOUR", "Active synthetic report", "Journal A",
                                doi="10.99999/t1d.active", source_key="A0"))
        self.decide(base, self.article_keys(task)[0])
        staged = self.upload(base, name,
                             ris("JOUR", "Staged synthetic report", "Journal B",
                                 doi="10.99999/t1d.staged", source_key="S0"))
        self.assertEqual(staged["batch_id"], staged["batch_id"])
        return first, staged


class FailARegression(Helpers, unittest.TestCase):
    """F-A / D1-29：撤回未激活行离开待激活，普通激活不得复活。"""

    def test_withdraw_staged_leaves_pending_and_blocks_activate(self):
        task, base = self.new_task("irl-fa-withdraw")
        first, staged = self.make_staged(base, task)
        batch_id = staged["batch_id"]
        before = self.client.get(f"{base}/import-batches/{batch_id}", headers=self.headers).json()
        self.assertEqual(before["pending_records"], 1, before)
        self.assertEqual(before["review_counts"]["attention"], 1, before)
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "fa-key-1")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        operation_id = receipt.json()["operation_id"]
        # 源记录离开待激活
        rows = self.db_rows(task, "SELECT state FROM workflow_source_records WHERE id IN "
                                  "(SELECT record_id FROM workflow_import_occurrences WHERE batch_id=?)",
                            (batch_id,))
        self.assertEqual([row["state"] for row in rows], ["withdrawn"], rows)
        after = self.client.get(f"{base}/import-batches/{batch_id}", headers=self.headers).json()
        self.assertEqual(after["pending_records"], 0, after)
        self.assertEqual(after["review_counts"]["attention"], 0, after)
        self.assertEqual(after["view_total"], 0, after)
        history = self.client.get(f"{base}/import-history", headers=self.headers).json()
        self.assertEqual(history["pending_import_records"], 0, history)
        articles_before = self.article_keys(task)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        activated = self.client.post(f"{base}/import-batches/{batch_id}/activate",
                                     headers=self.headers,
                                     json={"expected_policy_version": version})
        self.assertEqual(activated.status_code, 200, activated.text)
        self.assertEqual(activated.json().get("activated_new", 0), 0, activated.text)
        self.assertEqual(self.article_keys(task), articles_before)
        # restore 是唯一回逆路径：回到可激活
        restore = self.preview(base, {"kind": "restore",
                                      "scope": {"operation_id": operation_id},
                                      "options": {}}).json()
        self.assertTrue(restore["can_commit"], restore)
        self.assertEqual(self.commit(base, restore, "fa-key-2").status_code, 200)
        rows = self.db_rows(task, "SELECT state FROM workflow_source_records WHERE id IN "
                                  "(SELECT record_id FROM workflow_import_occurrences WHERE batch_id=?)",
                            (batch_id,))
        self.assertEqual([row["state"] for row in rows], ["staged"], rows)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        activated = self.client.post(f"{base}/import-batches/{batch_id}/activate",
                                     headers=self.headers,
                                     json={"expected_policy_version": version})
        self.assertEqual(activated.status_code, 200, activated.text)
        self.assertEqual(activated.json()["activated_new"], 1, activated.text)


class FailBRegression(Helpers, unittest.TestCase):
    """F-B / D1-30：split_report assignments 逐对象归属校验。"""

    def _two_reports_with_decisions(self, task, base):
        self.upload_batch(base, [
            ("a.ris", ris("JOUR", "Split source report", "Journal S",
                          doi="10.99999/t1d.split.a", source_key="SA")),
            ("b.ris", ris("JOUR", "Foreign report", "Journal S",
                          doi="10.99999/t1d.split.b", source_key="SB")),
        ])
        keys = {a["title"]: a["zotero_key"] for a in
                self.client.get(f"{base}/articles", headers=self.headers).json()["articles"]}
        key_a, key_b = keys["Split source report"], keys["Foreign report"]
        self.decide(base, key_a)
        self.decide(base, key_b)
        return key_a, key_b

    def test_split_rejects_foreign_decision(self):
        task, base = self.new_task("irl-fb-foreign")
        key_a, key_b = self._two_reports_with_decisions(task, base)
        occurrence = self.occurrences(task, self.files(base)[0]["batch_id"])
        occurrence = next(o for o in self.occurrences(
            task, self.files(base)[0]["batch_id"]) if o["report_id"] == key_a)
        command = {"kind": "split_report", "scope": {"report_id": key_a},
                   "options": {"occurrence_ids": [occurrence["occurrence_id"]],
                               "assignments": [{"object_kind": "decision",
                                                "object_id": key_b,
                                                "action": "move_to_split"}]}}
        response = self.preview(base, command)
        self.assertEqual(response.status_code, 422, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "invalid_command", detail)
        self.assertEqual(detail["params"].get("object_id"), key_b, detail)
        # 另一份报告的决定仍在
        rows = self.db_rows(task, "SELECT zotero_key FROM decisions ORDER BY zotero_key")
        self.assertIn(key_b, [r["zotero_key"] for r in rows], rows)

    def test_split_rejects_report_key_as_object_id(self):
        task, base = self.new_task("irl-fb-reportkey")
        key_a, key_b = self._two_reports_with_decisions(task, base)
        occurrence = next(o for o in self.occurrences(
            task, self.files(base)[0]["batch_id"]) if o["report_id"] == key_a)
        # 用报告键当 object_id：decisions 主键就是 zotero_key，若归属==A 则合法；
        # 这里故意用 B 的报告键，必须 422（禁止按报告键整表搬移别的报告）。
        command = {"kind": "split_report", "scope": {"report_id": key_a},
                   "options": {"occurrence_ids": [occurrence["occurrence_id"]],
                               "assignments": [{"object_kind": "annotation",
                                                "object_id": key_b,
                                                "action": "move_to_split"}]}}
        response = self.preview(base, command)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["params"].get("reason"), "object_not_found")


class FailCRegression(Helpers, unittest.TestCase):
    """F-C / D1-31：purge_original 后两条下载路径都 410 original_removed。"""

    def test_purge_original_downloads_410_for_history_and_batch_ids(self):
        task, base = self.new_task("irl-fc-410")
        staged = self.upload(base, "purge.ris",
                             ris("JOUR", "Purge synthetic report", "Journal P",
                                 doi="10.99999/t1d.purge", source_key="P0"))
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {"kind": "purge_original",
                                      "scope": {"file_ids": [file_id]},
                                      "options": {"acknowledged": True}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "fc-key-1")
        self.assertIn(receipt.status_code, (200, 202), receipt.text)
        history = self.client.get(f"{base}/import-history", headers=self.headers).json()
        history_id = history["imports"][0]["id"]
        self.assertEqual(history["imports"][0]["files"][0]["size"], 0, history)
        for ref in (history_id, staged["batch_id"]):
            download = self.client.get(f"{base}/import-history/{ref}/files/0",
                                       headers=self.headers)
            self.assertEqual(download.status_code, 410, (ref, download.text))
            self.assertEqual(download.json()["detail"]["code"], "original_removed")

    def test_zero_byte_policy_is_symmetric_across_both_download_paths(self):
        """D1-68/NF-5：0 字节原件的判据在两条下载路径上一致。

        判据只看**显式** ``archive_state``：
          * 未标记的 0 字节行 → 历史 id 路径 200（原样返回空载荷）；
            batch id 路径**不得**判成 410（它对历史库只按 import_id 定位，
            未登记时走既有 404）；
          * 标记 ``removed`` 的 0 字节行 → 两条路径都 410 original_removed。
        此前 batch id 路径按 ``length(content)`` 判，对未标记的 0 字节行会
        返回 410，与历史 id 路径的 200 自相矛盾。
        """
        task, base = self.new_task("irl-fc-symmetric")
        uploaded = self.upload(base, "zerobyte.ris",
                               ris("JOUR", "Zero byte synthetic report", "Journal Z",
                                   doi="10.99999/t1d.zero", source_key="ZB"))
        history = self.client.get(f"{base}/import-history",
                                  headers=self.headers).json()
        history_id = history["imports"][0]["id"]
        refs = (history_id, uploaded["batch_id"])
        history_db = self.task_dir(task) / "import_history.sqlite3"
        from custom_backend.main import DATA_DIR, _history_payload_missing
        info = tasks_mod.find_task(task, DATA_DIR)

        def download(ref):
            return self.client.get(f"{base}/import-history/{ref}/files/0",
                                   headers=self.headers)

        # 1) 未标记的空载荷：历史 id 路径 200/0 字节；batch id 路径不倒转成 410。
        with closing(sqlite3.connect(history_db)) as conn, conn:
            conn.execute("UPDATE import_files SET content=X''")
        self.assertFalse(_history_payload_missing(info, history_id, 0))
        first = download(history_id)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.content, b"")
        self.assertNotEqual(download(uploaded["batch_id"]).status_code, 410)
        # 2) 显式标记 removed：两条路径都必须 410 original_removed。
        with closing(sqlite3.connect(history_db)) as conn, conn:
            conn.execute("UPDATE import_files SET archive_state='removed'")
        self.assertTrue(_history_payload_missing(info, history_id, 0))
        for ref in refs:
            response = download(ref)
            self.assertEqual(response.status_code, 410, (ref, response.text))
            self.assertEqual(response.json()["detail"]["code"], "original_removed", ref)

class FailDRegression(Helpers, unittest.TestCase):
    """F-D / D1-32：归档键读取失败 → 503（不得当作无归档）。

    T1-D2（D1-68 附注 NF-2）：原用例只在**函数级**替换
    ``archived_report_keys_for``，绕过了该函数内部的 fail-open 回退，因此
    「把 except 改回 return set()」的变异在全套用例下仍是绿的。这里补两条
    **存储级**用例：真实的库内读取障碍（归档表存在但缺 ``report_id`` 列），
    以及 helper 自身的读失败契约。变异 m-b 在这两条下必须变红。
    """

    #: 活动视图端点：归档报告不得出现在任何一个里（D1-33/D1-68 矩阵）。
    ACTIVE_VIEWS = ("/articles", "/work-queue/screen", "/work-queue/fulltext",
                    "/work-queue/coding", "/coding/queue")

    def _break_archive_table(self, task: str) -> None:
        """在属主库里把归档表换成「同名同表但没 report_id 列」的坏结构。

        表仍被 ``has_table`` 判为存在，SELECT report_id 触发真实
        ``OperationalError``（不是函数级 mock）。同库其它表照常可读。
        """
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.executescript(
                "ALTER TABLE review_correction_report_archive "
                "RENAME TO review_correction_report_archive_old;"
                "CREATE TABLE review_correction_report_archive("
                " operation_id TEXT NOT NULL, basis TEXT NOT NULL DEFAULT '',"
                " archived_at TEXT NOT NULL);"
                "INSERT INTO review_correction_report_archive("
                " operation_id,basis,archived_at)"
                " SELECT operation_id,basis,archived_at"
                " FROM review_correction_report_archive_old;"
                "DROP TABLE review_correction_report_archive_old;")

    def test_archive_helper_raises_on_storage_fault(self):
        task, base = self.new_task("irl-fd-helper")
        self.upload(base, "one.ris", ris("JOUR", "Archive helper report", "Journal Z",
                                         doi="10.99999/t1d.arch.", source_key="Z9"))
        # 表存在但结构坏了 → 必须抛 ArchiveUnavailable（不得回退成空集）。
        self._break_archive_table(task)
        with self.assertRaises(corrections.ArchiveUnavailable):
            corrections.archived_report_keys_for(self.owner_db(task))
        # 反例守住：库文件不存在 / 归档表不存在 → 空集（旧任务无归档语义）。
        self.assertEqual(corrections.archived_report_keys_for(
            self.task_dir(task) / "no-such.db"), set())
        fresh, fresh_base = self.new_task("irl-fd-helper-fresh")
        self.upload(fresh_base, "one.ris", ris("JOUR", "Archive helper fresh",
                                               "Journal Z", source_key="Z8"))
        with closing(sqlite3.connect(self.owner_db(fresh))) as conn, conn:
            conn.execute("DROP TABLE review_correction_report_archive")
        self.assertEqual(corrections.archived_report_keys_for(self.owner_db(fresh)),
                         set())

    def test_archive_storage_fault_returns_503_on_every_active_view(self):
        task, base = self.new_task("irl-fd-storage")
        self.make_staged(base, task)
        archived_key = self.article_keys(task)[0]
        self._break_archive_table(task)
        # 「读不出来的库也照常回答」这个开关开着时，读筛选员库出错的视图回的是全站统一的那句
        # 「可能正被占用」（原因代码 screening_library_busy）；其余视图、以及开关关着时，
        # 照旧是 storage_unavailable。两种情况都是 503，都不带归档的那一篇。
        for switched_on, codes in ((True, {"storage_unavailable", "screening_library_busy"}),
                                   (False, {"storage_unavailable"})):
            with mock.patch.object(runtime_switches, "UNREADABLE_LIBRARIES_ANSWERED", switched_on):
                for path in self.ACTIVE_VIEWS:
                    response = self.client.get(base + path, headers=self.headers)
                    self.assertEqual(response.status_code, 503, (switched_on, path, response.text))
                    self.assertNotIn(archived_key, response.text, path)
                    detail = response.json()["detail"]
                    if isinstance(detail, dict):
                        self.assertIn(detail.get("error_code"), codes, (switched_on, path, detail))

    def test_archive_read_failure_returns_503(self):
        """调用点译码：函数级注入仍保持 503（存储级用例见上两条）。"""
        task, base = self.new_task("irl-fd-503")
        self.upload(base, "one.ris", ris("JOUR", "Archive probe report", "Journal Z",
                                         doi="10.99999/t1d.arch", source_key="Z0"))
        def boom(*_args, **_kwargs):
            raise corrections.ArchiveUnavailable("injected failure")
        with mock.patch.object(corrections, "archived_report_keys_for", boom):
            articles = self.client.get(f"{base}/articles", headers=self.headers)
            queue = self.client.get(f"{base}/work-queue/screen", headers=self.headers)
        self.assertEqual(articles.status_code, 503, articles.text)
        self.assertEqual(articles.json()["detail"]["error_code"], "storage_unavailable")
        self.assertEqual(queue.status_code, 503, queue.text)


class ActiveViewMatrixRegression(Helpers, unittest.TestCase):
    """D1-68 / D1-33：「活动视图 × 端点」矩阵——归档后逐个不出现，恢复后回来。"""

    ACTIVE_VIEWS = FailDRegression.ACTIVE_VIEWS

    def _view_keys(self, base: str, path: str) -> list[str]:
        response = self.client.get(base + path, headers=self.headers)
        self.assertEqual(response.status_code, 200, (path, response.text))
        body = response.json()
        rows = body.get("articles") if path == "/articles" else body.get("queue")
        return [row["zotero_key"] for row in rows]

    def test_archived_report_absent_from_every_active_view(self):
        task, base = self.new_task("irl-matrix")
        uploaded = self.upload(base, "matrix.ris",
                               ris("JOUR", "Matrix synthetic report", "Journal M",
                                   doi="10.99999/t1d.matrix", source_key="MX"))
        key = self.article_keys(task)[0]
        self.decide(base, key, "include", "screen")
        self.decide(base, key, "include", "fulltext")
        for path in self.ACTIVE_VIEWS:
            self.assertIn(key, self._view_keys(base, path), path)
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "correction_after_screening",
                        "report_resolutions": [{"report_id": key,
                                                "action": "archive_with_history",
                                                "basis": "matrix"}]}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "matrix-archive")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        operation_id = receipt.json()["operation_id"]
        for path in self.ACTIVE_VIEWS:
            self.assertNotIn(key, self._view_keys(base, path), path)
        # 编码队列的进度必须与已过滤队列同口径（不得把归档报告算进 total）。
        coding = self.client.get(base + "/coding/queue", headers=self.headers).json()
        self.assertEqual(coding["total"], 0, coding)
        self.assertEqual(coding["progress"]["total"], 0, coding)
        restore = self.preview(base, {"kind": "restore",
                                      "scope": {"operation_id": operation_id},
                                      "options": {}}).json()
        self.assertTrue(restore["can_commit"], restore)
        self.assertEqual(self.commit(base, restore, "matrix-restore").status_code, 200)
        for path in self.ACTIVE_VIEWS:
            self.assertIn(key, self._view_keys(base, path), path)
        self.assertEqual(
            self.client.get(base + "/coding/queue",
                            headers=self.headers).json()["progress"]["total"], 1)
        self.assertEqual(uploaded["batch_id"], uploaded["batch_id"])


class Nc1Regression(Helpers, unittest.TestCase):
    """N-C1 / D1-34：任何工作存储写入都让旧预览失效。"""

    def test_annotation_write_invalidates_preview(self):
        task, base = self.new_task("irl-nc1-anno")
        _, staged = self.make_staged(base, task)
        file_id = self.files(base)[0]["file_id"]
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"file_ids": [file_id]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertTrue(preview["can_commit"], preview)
        active_key = self.article_keys(task)[0]
        added = self.client.post(f"{base}/highlights", headers=self.headers,
                                 json={"zotero_key": active_key,
                                       "events": [{"page": 1, "text": "note",
                                                   "color": "jade",
                                                   "rects": [[0.1, 0.1, 0.2, 0.2]]}]})
        self.assertEqual(added.status_code, 200, added.text)
        stale = self.commit(base, preview, "nc1-anno")
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "stale_preview")

    def _stores(self, task, base):
        """(名字, 写一次的函数)；14 个「预览会计数的工作存储」逐一并列。

        直接写存储表（不经产品端点），只验证「该存储的写入是否进入
        context_version」这一件事；端点级失效由 test_annotation_write_invalidates_preview
        与既有 kit 覆盖。D1-68/NF-4：原用例只覆盖前 6 个，现按
        ``review_corrections._DIGEST_SQL`` 全量补满（17 个，B3b-2 续加迁移 15 的
        检索/处置/样本范围三表），逐存储做
        「预览后写入 → 提交 409 stale_preview」。
        """
        active_key = self.article_keys(task)[0]
        stamp = "2026-11-25T00:00:00"

        def direct(*statements):
            def run():
                with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
                    conn.execute("PRAGMA foreign_keys=OFF")
                    for sql, params in statements:
                        conn.execute(sql, params)
            return run

        return [
            ("decisions", direct(
                ("INSERT OR REPLACE INTO decisions(zotero_key,decision,exclusion_reason,"
                 "notes,tags,screened_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                 (active_key, "exclude", "", "", "", stamp, stamp),))),
            ("stage2_decisions", direct(
                ("INSERT OR REPLACE INTO stage2_decisions(zotero_key,decision,exclusion_reason,"
                 "notes,tags,screened_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                 (active_key, "include", "", "", "", stamp, stamp),))),
            ("highlights", direct(
                ("INSERT INTO highlights(zotero_key,page,text,color,note,created_at) "
                 "VALUES(?,1,'n','jade','',?)", (active_key, stamp)))),
            ("fulltexts", direct(
                ("INSERT OR REPLACE INTO fulltexts(zotero_key,filename,path,sha256,n_pages,"
                 "added_at) VALUES(?,'x.pdf','pdfs/x.pdf','sha',0,?)",
                 (active_key, stamp)))),
            ("coding_values", direct(
                ("INSERT INTO coding_dimensions(name,dtype,options_json,multi_select,unit,"
                 "description,section,position,created_at) "
                 "VALUES('F','text','[]',0,'','','',2,'t')", ()),
                ("INSERT INTO coding_values(dimension_id,zotero_key,value,updated_at) "
                 "VALUES(1,?, 'v',?)", (active_key, stamp)))),
            ("coding_notes", direct(
                ("INSERT INTO coding_notes(dimension_id,zotero_key,text,created_at,updated_at) "
                 "VALUES(1,?,'n',?,?)", (active_key, stamp, stamp)))),
            ("review_reports", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1s','s')", ()),
                ("INSERT OR REPLACE INTO review_reports(zotero_key,study_id) "
                 "VALUES(?,'nc1s')", (active_key,)))),
            ("review_studies", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1new','new label')",
                 ()))),
            ("review_study_aliases", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1s','s')", ()),
                ("INSERT INTO review_study_aliases(study_id,merged_from,split_to,"
                 "operation_id,created_at) VALUES('nc1s','nc1x',NULL,'op-nc1',?)",
                 (stamp,)))),
            ("analysis_run_report_dependencies", direct(
                ("INSERT OR REPLACE INTO analysis_run_report_dependencies("
                 "run_id,report_id,study_id,evidence_version) "
                 "VALUES('nc1-dep-run',?,'nc1s',1)", (active_key,)))),
            ("analysis_run_review_status", direct(
                ("INSERT OR REPLACE INTO analysis_run_review_status("
                 "run_id,status,marked_at,reason,cleared_at,cleared_by,operation_id) "
                 "VALUES('nc1-rev-run','requires_review',?,'study_graph_changed','','','op')",
                 (stamp,)))),
            ("review_effects", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1s','s')", ()),
                ("INSERT INTO review_effects(study_id,comparison,outcome,timepoint,measure,"
                 "estimate,se,source_key,input_json,entry_method,selected,source_locator) "
                 "VALUES('nc1s','c','o','t','RR',1,1,?,'{}','manual',1,'')",
                 (active_key,)))),
            ("review_rob", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1s','s')", ()),
                ("INSERT OR REPLACE INTO review_rob(study_id,comparison,outcome,timepoint,"
                 "framework,reviewer,domains_json,overall,overall_rationale,source_key,"
                 "source_locator,updated_at) "
                 "VALUES('nc1s','c','o','t','RoB2','me','{}','low','x',?,'',?)",
                 (active_key, stamp)))),
            ("review_dta_results", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1s','s')", ()),
                ("INSERT OR REPLACE INTO review_dta_results(study_id,index_test,"
                 "target_condition,threshold,reference_standard,tp,fp,fn,tn,source_key,"
                 "source_locator) VALUES('nc1s','i','t','th','r',1,0,0,0,?,'')",
                 (active_key,)))),
            ("review_qual_findings", direct(
                ("INSERT OR REPLACE INTO review_studies(id,label) VALUES('nc1s','s')", ()),
                ("INSERT INTO review_qual_findings(study_id,source_key,finding,illustration,"
                 "locator,credibility,reviewer,created_at) "
                 "VALUES('nc1s',?,'f','i','l','credible','me',?)",
                 (active_key, stamp)))),
            ("analysis_runs", direct(
                ("INSERT INTO analysis_runs(run_id,created_at,specification_json,"
                 "input_snapshot_json,result_json,software_version) "
                 "VALUES('nc1-run',?,'{}','{}','{}','x')", (stamp,)))),
            ("title_duplicate_reviews", direct(
                ("INSERT OR REPLACE INTO title_duplicate_reviews(review_id,normalized_title,"
                 "status,members_json,keeper_key,decision_by,created_at,updated_at) "
                 "VALUES('nc1-td','t','not_duplicate','[]',?,'me',?,?)",
                 (active_key, stamp, stamp)))),
            ("title_duplicate_members", direct(
                ("INSERT OR REPLACE INTO title_duplicate_reviews(review_id,normalized_title,"
                 "status,members_json,keeper_key,decision_by,created_at,updated_at) "
                 "VALUES('nc1-td','t','not_duplicate','[]',?,'me',?,?)",
                 (active_key, stamp, stamp)),
                ("INSERT OR REPLACE INTO title_duplicate_members(review_id,zotero_key,"
                 "imported_in_batch) VALUES('nc1-td',?,0)", (active_key,)))),
            # 整改 R2：coding_dimensions 原先不在 _DIGEST_SQL 里（D-1 结构层
            # 盲区），现在纳入摘要，这里同步登记该存储。
            ("coding_dimensions", direct(
                ("INSERT OR REPLACE INTO coding_dimensions(id,name,dtype,options_json,"
                 "multi_select,unit,description,section,position,created_at) "
                 "VALUES(9,'R2Dim','text','[]',0,'','','',9,?)", (stamp,)))),
            # B3b-2：报告级检索/处置/样本范围（迁移 15）也进摘要。
            ("review_report_retrieval", direct(
                ("INSERT OR REPLACE INTO review_report_retrieval("
                 "report_id,status,attempt_date,evidence,updated_at,operation_id,actor_id) "
                 "VALUES(?, 'not_retrieved', NULL, '', ?, 'op-nc1', 'me')",
                 (active_key, stamp)))),
            ("review_report_disposition", direct(
                ("INSERT OR REPLACE INTO review_report_disposition("
                 "report_id,status,study_id,primary_report_id,reason_code,note,"
                 "updated_at,operation_id,actor_id) "
                 "VALUES(?, 'awaiting_classification', NULL, NULL, '', '', ?, "
                 "'op-nc1', 'me')", (active_key, stamp)))),
            ("review_report_sample_scopes", direct(
                ("INSERT INTO review_report_sample_scopes("
                 "report_id,study_id,scope_json,version,created_at,actor_id) "
                 "VALUES(?, 'nc1s', '{\"independence\":\"independent\"}', 1, ?, 'me')",
                 (active_key, stamp)))),
        ]

    def test_each_work_store_write_invalidates_preview(self):
        task, base = self.new_task("irl-nc1-stores")
        _, staged = self.make_staged(base, task)
        file_id = self.files(base)[0]["file_id"]
        # B3b-1：新增的 4 张研究图/依赖表由迁移 12/17 建；参数化写入前先跑迁移链。
        store.migrate(self.owner_db(task))
        stores = self._stores(task, base)
        # D1-68：与 _DIGEST_SQL 的表逐一对照，防止再漏存储。
        self.assertEqual({name for name, _ in stores},
                         {table for table, _c, _m in corrections._DIGEST_SQL},
                         "参数化用例必须覆盖 _DIGEST_SQL 的每一个存储")
        # 18 = 14 B2 工作存储 + 4 B3b-1 研究图/依赖表；B3b-2 再续 3 张报告状态表；
        # 整改 R2 再加 coding_dimensions（D-1 结构层盲区）。
        self.assertEqual(len(stores), 22, len(stores))
        self.assertEqual(len(stores), len(corrections._DIGEST_SQL), len(stores))
        for index, (name, write) in enumerate(stores):
            preview = self.preview(base, {
                "kind": "withdraw", "scope": {"file_ids": [file_id]},
                "options": {"count_disposition": "import_error_outside_scope"}}).json()
            self.assertTrue(preview["can_commit"], (name, preview))
            write()
            stale = self.commit(base, preview, f"nc1-{name}-{index}")
            self.assertEqual(stale.status_code, 409, (name, stale.text))
            self.assertEqual(stale.json()["detail"]["code"], "stale_preview", name)


class NpRegression(Helpers, unittest.TestCase):
    """N-P1 / N-P2 / D1-35：预览详情每一行都可达，仍有行就给游标。"""

    def _bulk_staged(self, base: str, task: str, count: int, prefix: str):
        self.make_staged(base, task)
        return self.upload(base, f"bulk-{prefix}.ris", many_ris(count, prefix))

    def _page_all(self, base: str, preview: dict, *, start: str | None = None) -> list[dict]:
        items: list[dict] = []
        cursor = start if start is not None else preview.get("details_next_cursor")
        self.assertIsNotNone(cursor, preview)
        guard = 0
        while cursor:
            response = self.client.get(
                f"{base}/review-corrections/preview/{preview['preview_id']}/details"
                f"?limit=100&cursor={cursor}", headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            items.extend(body["items"])
            cursor = body["next_cursor"]
            guard += 1
            self.assertLess(guard, 100, "分页未收敛")
        return items

    def test_preview_details_reachable_240(self):
        task, base = self.new_task("irl-np1-240")
        bulk = self._bulk_staged(base, task, 240, "NP240")
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"batch_id": bulk["batch_id"]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        self.assertEqual(preview["counts"]["occurrences"], 240, preview["counts"])
        self.assertIsNotNone(preview["details_next_cursor"], preview)
        self.assertEqual(preview["details_total"], 240, preview)
        self.assertEqual(len(preview["effects"]), 50, "内联只回 50 条例项")
        items = self._page_all(base, preview)
        # 内联 50 条 + 游标续拉 190 条 = 240（同一序列，无缺失无重复）。
        self.assertEqual(len(preview["effects"]) + len(items), 240,
                         (len(preview["effects"]), len(items)))
        seqs = [item["seq"] for item in items]
        self.assertEqual(seqs, list(range(51, 241)), "无缺失无重复")

    def test_preview_details_pages_1200_rows_without_loss(self):
        # 1200 行超出契约单次范围上限（1000），无法经真实命令生成；这里直接
        # 在预览详情表落 1200 行（同一存储/同一端点），验证端点可翻到尽头。
        task, base = self.new_task("irl-np2-1200")
        bulk = self._bulk_staged(base, task, 2, "NP12")
        preview = self.preview(base, {
            "kind": "withdraw", "scope": {"batch_id": bulk["batch_id"]},
            "options": {"count_disposition": "import_error_outside_scope"}}).json()
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute("DELETE FROM review_correction_preview_details WHERE preview_id=?",
                         (preview["preview_id"],))
            conn.executemany(
                "INSERT INTO review_correction_preview_details(preview_id,seq,object_kind,"
                "object_id,effect,label) VALUES(?,?,?,?,?,?)",
                [(preview["preview_id"], seq, "report", "r-%d" % seq, "keep", "")
                 for seq in range(1, 1201)])
        from custom_backend.review_corrections_api import _encode_cursor
        cursor = _encode_cursor({'p': preview["preview_id"],
                                 'v': preview["context_version"], 'n': 50})
        seen, guard = [], 0
        while cursor:
            response = self.client.get(
                f"{base}/review-corrections/preview/{preview['preview_id']}/details"
                f"?limit=100&cursor={cursor}", headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            seen.extend(item["seq"] for item in body["items"])
            cursor = body["next_cursor"]
            guard += 1
            self.assertLess(guard, 100, "分页未收敛")
        self.assertEqual(seen, list(range(51, 1201)), "1200 行无缺失无重复")


class Nf2bRegression(Helpers, unittest.TestCase):
    """N-F2b / D1-36：激活后来路状态刷新为 complete。"""

    def test_provenance_complete_after_activation(self):
        task, base = self.new_task("irl-nf2b")
        # 待核：同题不同载体 → awaiting
        self.upload(base, "thesis.ris", ris("THES", "Provenance synthetic report",
                                            "University Press"))
        second = self.upload(base, "journal.ris",
                             ris("JOUR", "Provenance synthetic report", "Journal P"))
        items = self.occurrences(task, second["batch_id"])
        self.assertEqual(items[0]["provenance_status"], "partial", items)
        # 人工确认不同报告 → 激活 → 来路刷新 complete
        candidates = self.client.get(
            f"{base}/import-batches/{second['batch_id']}/candidates?view=all",
            headers=self.headers).json()["candidates"]
        conflict = next(c for c in candidates if c["kind"] == "identity_conflict")
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        decided = self.client.post(
            f"{base}/import-batches/{second['batch_id']}/candidates/{conflict['id']}",
            headers=self.headers, json={"status": "not_duplicate",
                                        "expected_policy_version": version})
        self.assertEqual(decided.status_code, 200, decided.text)
        version = self.client.get(base + "/workflow-settings", headers=self.headers).json()["version"]
        self.client.post(f"{base}/import-batches/{second['batch_id']}/activate",
                         headers=self.headers, json={"expected_policy_version": version})
        items = self.occurrences(task, second["batch_id"])
        self.assertEqual(items[0]["disposition"], "active", items)
        self.assertEqual(items[0]["provenance_status"], "complete", items)
        detail = self.client.get(f"{base}/import-batches/{second['batch_id']}",
                                 headers=self.headers).json()
        self.assertEqual(detail["unknown_provenance_count"], 0, detail)


class Nr1Regression(Helpers, unittest.TestCase):
    """N-R1 / D1-37：人工补录题录永不计入两个待核计数。"""

    def test_recovery_occurrence_not_counted_as_pending(self):
        task, base = self.new_task("irl-nr1")
        self.upload(base, "base.ris", ris("JOUR", "Recovery base report", "Journal R",
                                          doi="10.99999/t1d.rec", source_key="R0"))
        key = self.article_keys(task)[0]
        before_caps = self.client.get(base + "/review-corrections/capabilities",
                                      headers=self.headers).json()
        before_hist = self.client.get(f"{base}/import-history", headers=self.headers).json()
        recovery = self.client.post(
            base + "/review-corrections/recovery-occurrences",
            headers={**self.headers, "Idempotency-Key": "nr1-1"},
            json={"report_id": key, "title": "Typed recovery", "authors": "Tanner, Mei",
                  "year": 2019, "item_type": "THES", "doi": None, "basis": "原件丢失"})
        self.assertEqual(recovery.status_code, 200, recovery.text)
        after_caps = self.client.get(base + "/review-corrections/capabilities",
                                     headers=self.headers).json()
        after_hist = self.client.get(f"{base}/import-history", headers=self.headers).json()
        self.assertEqual(after_caps["pending_identity_review"],
                         before_caps["pending_identity_review"], (before_caps, after_caps))
        self.assertEqual(after_hist["pending_import_records"],
                         before_hist["pending_import_records"], (before_hist, after_hist))


class Ns1Regression(Helpers, unittest.TestCase):
    """N-S1 / D1-38：附件清理包含性校验，越界不删。"""

    def test_attachment_cleanup_outside_task_is_refused(self):
        task, base = self.new_task("irl-ns1")
        # 先触发一次预览，确保更正命令的表（含清理队列）已迁移建好。
        self.upload(base, "seed.ris", ris("JOUR", "Seed for queue tables", "Journal Q",
                                          doi="10.99999/t1d.seed", source_key="Q0"))
        seed_file = self.files(base)[0]["file_id"]
        self.preview(base, {"kind": "purge_original",
                            "scope": {"file_ids": [seed_file]},
                            "options": {"acknowledged": True}})
        outside = Path(_FIXTURE.name) / "outside-attachment.pdf"
        outside.write_bytes(b"%PDF-1.4 synthetic")
        self.assertTrue(outside.is_file())
        with self.assertRaises(ValueError):
            corrections._cleanup_target("attachment", str(outside),
                                        history_path=self.task_dir(task) / "import_history.sqlite3",
                                        owner_db=self.owner_db(task))
        self.assertTrue(outside.is_file(), "越界目标不得被删除")
        # 端到端：队列里放一条越界 attachment → run_cleanup 记 failed，文件仍在
        operation_id = "op-ns1"
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.execute(
                "INSERT INTO review_correction_purge_queue(operation_id,target_kind,target_id,"
                "state,attempts,last_error,updated_at) VALUES(?, 'attachment', ?, 'pending',0,'','t')",
                (operation_id, str(outside)))
        with closing(sqlite3.connect(self.owner_db(task))) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=OFF")
            outcome = corrections.run_cleanup(
                conn, operation_id,
                history_path=self.task_dir(task) / "import_history.sqlite3",
                owner_db=self.owner_db(task))
        self.assertEqual(outcome["status"], "cleanup_failed", outcome)
        self.assertTrue(any("attachment_path_outside_task" in err for err in outcome["errors"]),
                        outcome)
        self.assertTrue(outside.is_file(), "越界目标不得被删除")


class CoverageRegression(Helpers, unittest.TestCase):
    """C-B4 / C-B1 / C-R2 / S-1：覆盖缺口与建议项。"""

    def test_awaiting_record_not_in_title_or_fuzzy_groups(self):
        """C-B4：M5/M8 变异——awaiting 行不得进入标题/模糊组。

        场景：已有一篇 active（JOUR/Journal A/2024），导入一条与之身份冲突的
        THES 同题（→ awaiting），再导入一条 JOUR 同题、带独立来源键、仅第一
        作者不同的新记录（→ 弱相似，会成为标题/模糊组成员）。若 awaiting 过滤
        失效，awaiting 记录会被拉进 fuzzy/title 组（M5/M8 变异下实测如此）。

        第三条必须落在 D1-69 的弱相似轴上（仅作者不同）：类型/载体/年份任一
        冲突都会被 T1-E 的统一内容分类判成 ``identity_conflict``（同题同作者
        但不同刊 = 载体冲突 → 待核），那样第三条自己也会待核、不再产生标题组，
        本用例就失去判别力（夹具空转）。断言本身未变。
        """
        task, base = self.new_task("irl-cb4")
        self.upload(base, "base.ris", ris("JOUR", "Awaiting group title", "Journal A",
                                          source_key="G0"))
        self.upload(base, "thes.ris", ris("THES", "Awaiting group title", "Journal A"))
        self.upload(base, "new.ris", ris("JOUR", "Awaiting group title", "Journal C",
                                         authors="Okafor, Ada", source_key="G1",
                                         year="2019"))
        awaiting = self.db_rows(
            task, "SELECT r.id FROM workflow_source_records r "
                  "JOIN workflow_import_occurrences o ON o.record_id=r.id "
                  "WHERE o.disposition='awaiting_identity_review'")
        self.assertEqual(len(awaiting), 1, awaiting)
        awaiting_id = awaiting[0]["id"]
        rows = self.db_rows(
            task, "SELECT c.kind FROM workflow_import_candidate_members m "
                  "JOIN workflow_import_candidates c ON c.id=m.candidate_id "
                  "WHERE m.ref_type='record' AND m.ref_id=?", (awaiting_id,))
        kinds = {row["kind"] for row in rows}
        # 身份冲突候选是它的合法待核入口；标题/模糊组一律不得包含它。
        self.assertTrue(kinds <= {"identity_conflict"}, kinds)
        self.assertNotIn("fuzzy", kinds, kinds)
        self.assertNotIn("title", kinds, kinds)

    def test_split_does_not_copy_original_decision(self):
        """C-B1：b4 变异——拆出只移动指定对象，不复制原报告的工作。"""
        task, base = self.new_task("irl-cb1")
        uploaded = self.upload(base, "one.ris",
                               ris("JOUR", "Move decision report", "Journal M",
                                   doi="10.99999/t1d.move", source_key="M0"))
        key = self.article_keys(task)[0]
        self.decide(base, key)
        occurrence = self.occurrences(task, uploaded["batch_id"])[0]
        preview = self.preview(base, {
            "kind": "split_report", "scope": {"report_id": key},
            "options": {"occurrence_ids": [occurrence["occurrence_id"]],
                        "assignments": [{"object_kind": "decision",
                                         "object_id": key,
                                         "action": "move_to_split"}]}}).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "cb1-key").json()
        new_key = receipt["created_report_ids"][0]
        rows = self.db_rows(task, "SELECT zotero_key, decision FROM decisions")
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["zotero_key"], new_key, rows)

    def test_replace_keeps_same_report_id(self):
        """C-R2：replace 新旧同报告沿用原 report_id。"""
        task, base = self.new_task("irl-cr2")
        doi = "10.99999/t1d.replace"
        self.upload(base, "orig.ris", ris("JOUR", "Replace same report", "Journal X",
                                          doi=doi, source_key="X0"))
        original_key = self.article_keys(task)[0]
        corrected = ("\n".join([
            "TY  - JOUR", "TI  - Replace same report", "AU  - Tanner, Mei",
            "PY  - 2024", "JO  - Journal X", "DO  - " + doi,
            "AB  - Corrected abstract", "ER  - ", ""])).encode("utf-8")
        replacement = self.upload(base, "rep.ris", corrected, hold_for_replacement="true")
        command = {"kind": "replace", "scope": {"batch_id": replacement["batch_id"]},
                   "reason": {"code": "corrected_version"},
                   "options": {"count_disposition": "import_error_outside_scope",
                               "replacement_batch_id": replacement["batch_id"]}}
        # replace 的 scope 应是旧批；用旧批 id 重新预览
        files = self.files(base)
        first_batch = files[0]["batch_id"]
        command["scope"] = {"batch_id": first_batch}
        preview = self.preview(base, command).json()
        self.assertTrue(preview["can_commit"], preview)
        receipt = self.commit(base, preview, "cr2-key")
        self.assertEqual(receipt.status_code, 200, receipt.text)
        keys = self.article_keys(task)
        self.assertEqual(keys, [original_key], keys)

    def test_same_digest_does_not_block_purge_original(self):
        """S-1 / D1-39：同摘要另一行不阻断清理（信息提示而已）。"""
        task, base = self.new_task("irl-s1")
        payload = ris("JOUR", "Digest shared report", "Journal D",
                      doi="10.99999/t1d.dig", source_key="D0")
        first = self.upload(base, "shared.ris", payload)
        second = self.upload(base, "shared.ris", payload)
        self.assertEqual(second["batch_id"], second["batch_id"])
        files = self.files(base)
        target = files[0]["file_id"]
        preview = self.preview(base, {"kind": "purge_original",
                                      "scope": {"file_ids": [target]},
                                      "options": {"acknowledged": True}}).json()
        self.assertTrue(preview["can_commit"], preview)
        self.assertNotIn("purge_blocked",
                         [issue["code"] for issue in preview["issues"]], preview)
        receipt = self.commit(base, preview, "s1-key")
        self.assertIn(receipt.status_code, (200, 202), receipt.text)


def tearDownModule():
    client = Helpers._SHARED.get('client')
    if client is not None:
        client.__exit__(None, None, None)
        Helpers._SHARED.clear()
    _FIXTURE.cleanup()
