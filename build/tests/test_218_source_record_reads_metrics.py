# -*- coding: utf-8 -*-
"""PRISMA 分来源明细、研究身份、来源迁移里读两份副本的地方走统一入口。

走真实库和真实的导入接口：经 /import 造一个任务（题目彼此差别明显、带 DOI
的几十条，全部自动激活、各有一行文献），然后：

- PRISMA 分来源明细的 CSV 导出、研究身份的 ``occurrence_item``（直接调）、
  来源迁移的 ``_safe_original_json``（好行）：把**已激活且自己有文献行**的
  记录的两列改成空串，再取一遍，输出逐字节相同；
- ``_safe_original_json`` 的坏行回退（original_json 解不出来退 article_json，
  再不行空 dict）和改动前一样；两列是空串又没有文献行可现建（键临时改到
  没有文献行的地方，等价于暂存记录被清空后的形态）照老回退回空 dict；
- 明细导出对两份副本的取数是分批的：统一入口被调用的次数不随记录条数
  增长（每批一次、一次带上整批编号），不是每条记录查一次。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_FIXTURE = tempfile.TemporaryDirectory(prefix="rf_slim5b_metrics_reads_")
os.environ["COBOOKSHELF_DATA_DIR"] = _FIXTURE.name

from fastapi.testclient import TestClient  # noqa: E402

from coscreen import db as db_mod  # noqa: E402
from coscreen import import_sources  # noqa: E402
from coscreen import review_identity as identity  # noqa: E402
from coscreen import review_imports  # noqa: E402
from coscreen import review_workflow as workflow  # noqa: E402
from coscreen import runtime_switches  # noqa: E402
from coscreen import tasks as tasks_mod  # noqa: E402
from custom_backend import auth as auth_mod  # noqa: E402
from custom_backend import main as main_mod  # noqa: E402

COUNT = 24


def _entry(number: int) -> str:
    """一条合成题录：题目、DOI、键彼此都不同（不会被查重扣下）。"""
    title = "Metrics reads synthetic report number %d about tides" % number
    return ("TY  - JOUR\nTI  - %s\nAU  - Doe, Jane\nPY  - 2024\n"
            "JO  - Journal of Synthetic Metrics\nID  - slim5b-key-%04d\n"
            "DO  - 10.9999/metrics.%04d\nER  - \n" % (title, number, number))


def _record_ids(db: Path) -> list:
    with closing(workflow.connect(db)) as conn:
        return [row[0] for row in conn.execute(
            "SELECT id FROM workflow_source_records ORDER BY filename,row_index,id")]


class MetricsReadsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        user = auth_mod.create_user("slim5b-" + uuid.uuid4().hex[:6],
                                    "Slim5b-Metrics-Reads-2026")
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(
            user["id"], user["username"])}
        response = cls.client.post("/api/tasks", headers=cls.headers,
                                   json={"name": "slim5b-metrics-" + uuid.uuid4().hex[:6]})
        assert response.status_code == 201, response.text
        cls.task_id = response.json()["task_id"]
        info = tasks_mod.find_task(cls.task_id, main_mod.DATA_DIR)
        cls.base = "/api/tasks/%s" % cls.task_id
        cls.db = Path(info.dir) / (tasks_mod.slugify_screener(user["username"]) + ".db")
        db_mod.init_db(cls.db)
        # 一次导入一个文件：COUNT 条彼此不同的题录，全部自动激活、各有一行文献。
        # （「列空又没有文献行」的回退用 test_05 里把一条记录的键临时改到没有文献行
        # 的地方来验证，不依赖能不能经接口造出待审记录。）
        main_payload = "".join(_entry(number) for number in range(1, COUNT + 1)).encode("utf-8")
        # 夹具导入激活的这一步把激活写空开关临时关着：两列照旧存着内容；
        # 后面的清空（_clear_active_copies）与逐字节比较照默认开关跑。
        with mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False):
            uploaded = cls.client.post(cls.base + "/import", headers=cls.headers,
                                       files={"file": ("metrics-main.ris", main_payload,
                                                       "text/plain")})
        assert uploaded.status_code == 200, uploaded.text
        with closing(workflow.connect(cls.db)) as conn:
            cls.total = conn.execute("SELECT COUNT(*) FROM workflow_source_records").fetchone()[0]
            cls.active = conn.execute(
                "SELECT COUNT(*) FROM workflow_source_records WHERE state='active'").fetchone()[0]
            #: 能现建的记录：已激活、且自己有文献行（键 = staged_key）——清空两列后
            #: 现建出来的才和存着的逐字段相同。链到别人文献上而没有自己行的记录
            #: （如自动判重的来源行）现建出来可能不同，不清。
            cls.clearable = conn.execute(
                "SELECT COUNT(*) FROM workflow_source_records r WHERE state='active' "
                "AND EXISTS(SELECT 1 FROM articles a WHERE a.zotero_key=r.staged_key)"
            ).fetchone()[0]
            cls.first_active_id = conn.execute(
                "SELECT id FROM workflow_source_records WHERE state='active' ORDER BY id LIMIT 1"
            ).fetchone()[0]
        assert cls.active >= COUNT, "expected %d active records, got %d" % (COUNT, cls.active)
        assert cls.clearable >= COUNT, "expected %d rebuildable records, got %d" % (
            COUNT, cls.clearable)
        cls.before = cls.snapshot()
        cls.record_ids = _record_ids(cls.db)

    # -- 夹具 ---------------------------------------------------------------

    @classmethod
    def _dumps(cls, value) -> bytes:
        return json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")

    @classmethod
    def _clear_active_copies(cls) -> None:
        with closing(workflow.connect(cls.db)) as conn, conn:
            changed = conn.execute(
                "UPDATE workflow_source_records SET original_json='', article_json='' "
                "WHERE state='active' AND EXISTS("
                "SELECT 1 FROM articles a WHERE a.zotero_key=workflow_source_records.staged_key)"
            ).rowcount
        assert changed == cls.clearable, "cleared %d rows, expected %d" % (changed, cls.clearable)

    @classmethod
    def snapshot(cls) -> dict:
        """同一时刻的四份输出：明细 CSV、逐条 occurrence、好行的安全解码。"""
        body = cls.client.get(cls.base + "/prisma-metrics/records", headers=cls.headers)
        assert body.status_code == 200, body.text
        snap = {"csv": body.content, "occurrences": []}
        with closing(workflow.connect(cls.db)) as conn:
            rows = conn.execute(
                "SELECT * FROM workflow_import_occurrences ORDER BY occurrence_id").fetchall()
            for row in rows:
                snap["occurrences"].append(cls._dumps(identity.occurrence_item(conn, row)))
            active_row = conn.execute("SELECT * FROM workflow_source_records WHERE id=?",
                                      (cls.first_active_id,)).fetchone()
            snap["safe_active"] = cls._dumps(import_sources._safe_original_json(active_row, conn))
            snap["safe_active_columns"] = (active_row["original_json"],
                                           active_row["article_json"])
        return snap

    # -- 明细导出只要原始副本：另一份不解析 ----------------------------------

    def test_00_metric_records_parses_one_copy_per_record(self):
        """CSV 导出走 ``record_copies(..., only='original_json')``：两列都有内容时
        每条记录只解析原始副本一份，不是两份都解析（CSV 逐字节不变）。"""
        real = review_imports.record_copies
        counts = []
        real_loads = json.loads

        def counting(conn, record_ids=None, **kwargs):
            loads = {"n": 0}

            def counting_loads(text, *args, **kwargs_):
                loads["n"] += 1
                return real_loads(text, *args, **kwargs_)

            with mock.patch("json.loads", counting_loads):
                copies = real(conn, record_ids, **kwargs)
            counts.append(loads["n"])
            return copies

        review_imports.record_copies = counting
        self.addCleanup(setattr, review_imports, "record_copies", real)
        body = self.client.get(self.base + "/prisma-metrics/records", headers=self.headers)
        self.assertEqual(body.status_code, 200, body.text)
        self.assertEqual(body.content, self.before["csv"])
        # 跑在最前面，两列都还存着内容：只要原始副本时每条记录恰好解析一次。
        self.assertEqual([self.total], counts,
                         "expected exactly one parsed copy per record, got %s for %d records"
                         % (counts, self.total))

    # -- 已激活记录的两列清空前后，输出逐字节相同 ---------------------------

    def test_01_prisma_records_csv_byte_identical(self):
        self._clear_active_copies()
        body = self.client.get(self.base + "/prisma-metrics/records", headers=self.headers)
        self.assertEqual(body.status_code, 200, body.text)
        self.assertEqual(body.content, self.before["csv"],
                         "PRISMA records CSV changed after the copies were cleared")

    def test_02_occurrence_item_byte_identical(self):
        self._clear_active_copies()
        with closing(workflow.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT * FROM workflow_import_occurrences ORDER BY occurrence_id").fetchall()
            after = [self._dumps(identity.occurrence_item(conn, row)) for row in rows]
        self.assertEqual(after, self.before["occurrences"],
                         "occurrence_item output changed after the copies were cleared")

    def test_03_safe_original_json_good_row_byte_identical(self):
        self._clear_active_copies()
        snap = self.snapshot()
        self.assertEqual(snap["safe_active"], self.before["safe_active"],
                         "_safe_original_json on a good row changed after the copies were cleared")
        self.assertEqual(snap["safe_active_columns"], ("", ""))

    def test_04_metric_records_fetches_copies_in_batches(self):
        self._clear_active_copies()
        calls, sizes = [], []
        real = review_imports.record_copies

        def counting(conn, record_ids=None, **kwargs):
            wanted = [record_ids] if isinstance(record_ids, str) else list(record_ids or [])
            calls.append(len(wanted))
            sizes.extend(wanted)
            return real(conn, wanted, **kwargs)

        review_imports.record_copies = counting
        self.addCleanup(setattr, review_imports, "record_copies", real)
        body = self.client.get(self.base + "/prisma-metrics/records", headers=self.headers)
        self.assertEqual(body.status_code, 200, body.text)
        self.assertEqual(body.content, self.before["csv"])
        # 整批循环必须批量取：入口被调用一次、一次带上全部编号（每批 _COPY_BATCH
        # 条），语句数不随条数增长；一条一查的实现在这里会得到 total 次调用。
        self.assertEqual(len(calls), 1,
                         "record_copies called %d times for %d records"
                         % (len(calls), self.total))
        self.assertEqual(sizes, self.record_ids)

    # -- 坏行与没有文献行的回退，和改动前一样 --------------------------------

    def test_05_safe_original_json_fallbacks_unchanged(self):
        self._clear_active_copies()
        _, working_text = self.before["safe_active_columns"]
        self.assertTrue(working_text)
        with closing(workflow.connect(self.db)) as conn, conn:
            # 坏行：original_json 解不出来 → 退回 article_json（另一份同源副本）。
            conn.execute("UPDATE workflow_source_records SET original_json='{not json', "
                         "article_json=? WHERE id=?", (working_text, self.first_active_id))
            row = conn.execute("SELECT * FROM workflow_source_records WHERE id=?",
                               (self.first_active_id,)).fetchone()
            fallback = import_sources._safe_original_json(row, conn)
            self.assertEqual(self._dumps(fallback), self._dumps(json.loads(working_text)))
            # 两份都解不出来 → 空 dict（老回退）。
            conn.execute("UPDATE workflow_source_records SET original_json='{not json', "
                         "article_json='{also bad' WHERE id=?", (self.first_active_id,))
            row = conn.execute("SELECT * FROM workflow_source_records WHERE id=?",
                               (self.first_active_id,)).fetchone()
            self.assertEqual(import_sources._safe_original_json(row, conn), {})
            # 两列是空串、又没有文献行可现建（把键临时改到没有文献行的地方，等价于
            # 暂存记录被清空后的形态）→ 入口报 CopiesNotStored，照老回退回空 dict。
            conn.execute("UPDATE workflow_source_records SET original_json='', article_json='', "
                         "staged_key='slim5b-missing-row', canonical_key='slim5b-missing-row' "
                         "WHERE id=?", (self.first_active_id,))
            row = conn.execute("SELECT * FROM workflow_source_records WHERE id=?",
                               (self.first_active_id,)).fetchone()
            self.assertEqual(import_sources._safe_original_json(row, conn), {})


if __name__ == "__main__":
    unittest.main()
