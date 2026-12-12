"""Importing: the step that writes down which library titles are similar reads only
what it looks at.

After an import the server writes down, inside the transaction that wrote the library,
which of the library titles are similar, so the next import only has to compare the new
references (coscreen.import_title_pairs). What it writes down depends on three columns
of the library rows only — zotero_key, title, doi (rows_digest, pairs_among) — so the
read behind it must fetch exactly those three columns and not the whole table with the
abstract and the raw JSON: the step runs while the write lock is held.

The test imports references through the real routes (server mode), traces the SQL the
recording step executes (a sqlite3 trace callback around the same call the import makes)
and checks

- the step does not read every column of the articles table and reads exactly the three
  columns it looks at;
- what it wrote down is what the whole table gives: the fingerprint over all columns and
  the similar pairs from a fresh full comparison.

The statement checks are red on code that read every column.

Every case needs the import dedup switches on (they are on unless turned off).
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_title_pairs_columns_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import custom_backend.main as main_mod  # noqa: E402
from custom_backend import auth as auth_mod
from custom_backend.main import app, DATA_DIR
from coscreen import dedup as dedup_mod, import_title_pairs, runtime_switches, tasks as tasks_mod
from coscreen.models import Article

needs_dedup = unittest.skipUnless(
    runtime_switches.IMPORT_DEDUP_ONCE and runtime_switches.IMPORT_DEDUP_NEW_ONLY,
    "the import dedup switches are off")
PATIENCE = float(os.environ.get("RF_DEDUP_ONCE_PATIENCE", "120"))

#: 「记相似对」那一步该执行的窄读，和不该再出现的整表读。
NARROW = "SELECT zotero_key,title,doi FROM articles ORDER BY import_order,zotero_key"
FULL = "SELECT * FROM articles ORDER BY import_order,zotero_key"


def ref(key, title, authors="Smith, John", year=2021, doi="") -> str:
    lines = ["TY  - JOUR", f"ID  - {key}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}"]
    if doi:
        lines.append(f"DO  - {doi}")
    lines.append("ER  - ")
    return "\n".join(lines) + "\n\n"


class PairRecordingColumns(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        user = auth_mod.create_user(f"paircols{uuid.uuid4().hex[:6]}@example.test", "Import-2026!")
        cls.username = user["username"]
        cls.headers = {"Authorization": "Bearer " + auth_mod.create_access_token(user["id"], user["username"])}

    @classmethod
    def tearDownClass(cls):
        main_mod.import_jobs.wait_until_idle(PATIENCE)
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    # ----- 接口 -----
    def task(self) -> str:
        response = self.client.post("/api/tasks", json={"name": f"pair-columns-{uuid.uuid4().hex[:8]}"},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def upload(self, task_id, content) -> dict:
        response = self.client.post(f"/api/tasks/{task_id}/import", headers=self.headers,
                                    data={"job_id": str(uuid.uuid4())},
                                    files=[("file", ("first.ris", content, "text/plain"))])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def owner_db(self, task_id):
        info = tasks_mod.find_task(task_id, DATA_DIR)
        return info.dir / (tasks_mod.slugify_screener(self.username) + ".db")

    def stored(self, task_id):
        """属主库里记着的「库里文献行之间哪些标题相似」，以及全列读出的库行。"""
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT value FROM meta WHERE key = ?",
                               (import_title_pairs.KEY,)).fetchone()
            full = [dict(item) for item in conn.execute(FULL)]
        return (None if row is None else json.loads(row[0])), full

    def import_with_trace(self, content):
        """把真实导入里「记相似对」那一步的 SQL 一句句记下来（只挂这一步，导入其他
        步骤本来就要读全列）。回（任务号，语句列表）。"""
        real_keep = import_title_pairs.keep
        statements = []

        def traced(conn, shared, *article_lists):
            conn.set_trace_callback(statements.append)
            try:
                return real_keep(conn, shared, *article_lists)
            finally:
                conn.set_trace_callback(None)

        task_id = self.task()
        with mock.patch.object(import_title_pairs, "keep", new=traced):
            self.upload(task_id, content)
        return task_id, statements

    def sample(self) -> bytes:
        """题目彼此差别明显的一批：两对相似（改写、同题不同作者各一），一条带 DOI
        （指纹里有它、相似对里没有它）。"""
        return "".join([
            ref("P1", "Improving throughput of distributed queues under load"),
            ref("P2", "Improving throughput of distributed queues under load: a meta-analysis"),
            ref("P3", "A census of marsh bird populations along the Atlantic coast"),
            ref("P4", "Randomized trial of cardiac rehabilitation after stroke", doi="10.1/pairs"),
            ref("P5", "Field notes on alpine glacier retreat in the nineties"),
            ref("P6", "Improving throughput of distributed queues under load", authors="Other, Ann"),
        ]).encode("utf-8")

    @needs_dedup
    def test_the_pair_recording_step_reads_only_the_three_columns_it_looks_at(self) -> None:
        task_id, statements = self.import_with_trace(self.sample())
        self.assertIn(NARROW, statements, statements)
        self.assertNotIn(FULL, statements, statements)
        self.assertFalse(any("SELECT * FROM articles" in item for item in statements), statements)
        # 真的记下了相似对（否则窄读有没有都测不出来）。
        state, _ = self.stored(task_id)
        self.assertIsNotNone(state, "the import wrote the similar pairs down")
        self.assertIn(tuple(sorted(("P1", "P6"))), {tuple(sorted(pair)) for pair in state["pairs"]})
        self.assertIn(tuple(sorted(("P1", "P2"))), {tuple(sorted(pair)) for pair in state["pairs"]})

    @needs_dedup
    def test_what_it_writes_down_is_what_the_whole_table_writes(self) -> None:
        task_id, _ = self.import_with_trace(self.sample())
        state, full = self.stored(task_id)
        self.assertIsNotNone(state, "the import wrote the similar pairs down")
        # 记下的指纹和拿全列算出的一样。
        self.assertEqual(state["digest"], import_title_pairs.rows_digest(full))
        self.assertEqual(state["threshold"], dedup_mod.config.FUZZY_TITLE_THRESHOLD)
        # 记下的就是库里文献行之间全部相似的对：另起一份全量比一遍来核对。
        library = [Article(zotero_key=row["zotero_key"], title=row["title"], authors="X, Y",
                           year=2020, doi=row["doi"]) for row in full]
        truth = dedup_mod.TitleComparisons()
        truth.register(library, "active")
        dedup_mod.find_duplicates(library, compared=truth)
        self.assertEqual({tuple(sorted(pair)) for pair in state["pairs"]},
                         {tuple(sorted((library[i].zotero_key, library[j].zotero_key)))
                          for i in range(len(library)) for j in truth.neighbours(i) if i < j})
