"""Importing: with the switch on one import computes each thing once — a title is
normalized once, the title-by-title comparison runs once and every matching pass takes
its share — and the results are the same item by item as with the switch off (the way it
works today).

Every case runs the same imports twice through the real routes (server mode): once with
the switch off and once with it on, each into a fresh task. After every import it compares

- what the matching produced on the inside: the exact pairs, the fuzzy pairs, the title
  groups, the groups over the whole task, the duplicates inside the batch and those
  already in the task;
- what was written: the staged records, the candidates and their members, the articles,
  the title reviews, the occurrences and the identity events;
- the answer the page uses to draw the import report, and the numbers kept in the import
  history.

Some cases compare the matching layer alone with random lists of references. The cases that
need the switch skip under ``REVIEWFLOW_FAST_PATHS=off``.

A second switch (``IMPORT_DEDUP_NEW_ONLY``) lets a later import match only the new references
against the library: the previous import wrote down which library titles are similar, inside
the transaction that wrote the library. Those cases run a third line with both switches on and
compare it with the other two the same way, and check that the third line really compared
fewer pairs and that what it wrote down is every similar pair among the library rows.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import random
import re
import sqlite3
import tempfile
import textwrap
import threading
import time
import unittest
import uuid
from collections import deque
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from unittest import mock

fixture = tempfile.TemporaryDirectory(prefix="rf_import_dedup_once_")
os.environ["COBOOKSHELF_DATA_DIR"] = fixture.name
os.environ["REVIEWFLOW_MODE"] = "server"

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import custom_backend.main as main_mod  # noqa: E402
from custom_backend import auth as auth_mod
from custom_backend import review_imports_api as api_mod
from custom_backend.main import app, DATA_DIR
from coscreen import (dedup as dedup_mod, import_history, import_title_pairs, review_imports as store,
                      runtime_switches, tasks as tasks_mod)
from coscreen.models import Article

once = unittest.skipUnless(runtime_switches.IMPORT_DEDUP_ONCE, "IMPORT_DEDUP_ONCE is off")
#: 再导入只比新进的：要两个开关都开着。
incremental = unittest.skipUnless(runtime_switches.IMPORT_DEDUP_ONCE and runtime_switches.IMPORT_DEDUP_NEW_ONLY,
                                  "IMPORT_DEDUP_NEW_ONLY is off")
PATIENCE = float(os.environ.get("RF_DEDUP_ONCE_PATIENCE", "120"))
UNFINISHED = ("queued", "running")
#: 每次运行都不一样的编号（记录、批次、候选、这次导入自己）。
GENERATED_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
#: 任务名里带着随机的一段，它会出现在导入历史记下的路径里。
TASK_NAME = re.compile(r"import-once-[0-9a-f]{8}(?:-[0-9a-f]{4})*")
#: 任何地方出现的编号。
ANY_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
#: 导入历史里记的失败原因的开头：「状态码: {'code': '错误码' …」。
REFUSED = re.compile(r"(\d+): \{'code': '([^']+)'")

#: 导入写到的表（每次导入后整表比一遍）。
TABLES = (
    "articles", "title_duplicate_reviews", "title_duplicate_members", "workflow_sources",
    "workflow_source_details", "workflow_source_records", "workflow_import_batches",
    "workflow_import_files", "workflow_import_members", "workflow_import_metadata",
    "workflow_import_candidates", "workflow_import_candidate_members",
    "workflow_import_batch_meta", "workflow_import_file_meta",
    "workflow_import_occurrences", "workflow_import_identity_events",
)


def ref(key, title, authors="Smith, John", year=2021, doi="") -> str:
    lines = ["TY  - JOUR", f"ID  - {key}", f"TI  - {title}", f"AU  - {authors}", f"PY  - {year}"]
    if doi:
        lines.append(f"DO  - {doi}")
    lines.append("ER  - ")
    return "\n".join(lines) + "\n\n"


def ris(*references) -> bytes:
    return "".join(references).encode("utf-8")


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def pairs(items) -> list:
    return [(p.kept_key, p.dup_key, p.method, p.kept_index, p.dup_index) for p in items]


def report_shape(report) -> dict:
    return {"total": report.total, "unique": report.unique, "note": report.note,
            "exact": pairs(report.exact_pairs), "fuzzy": pairs(report.fuzzy_pairs),
            "conflict": pairs(report.key_conflict_pairs)}


def wall(count):
    """``count`` 条成片同模板的标题（复审用的那种）：每两条都标题相似、作者相同、没有 DOI。"""
    return [Article(zotero_key=f"E{index}", title=f"Editorial notes from the board: volume {index}",
                    authors="Board, The", year=2021) for index in range(count)]


def positions_of(shared, articles) -> list:
    """这些对象各自登记在哪个位置（同一个位置出现几次都照实列；order_of 遇到两次会回 None）。"""
    return [shared._by_article[id(article)] for article in articles]


def plain(value):
    """Only what stays the same from one run to the next (generated ids and times are dropped)."""
    private = {"import_id", "batch_id", "id", "owner_id", "history_id", "file_id", "created_at",
              "imported_at", "finished_at", "started_at", "completed_at", "updated_at"}
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items() if key not in private and not key.endswith("_at")}
    if isinstance(value, str):
        value = TASK_NAME.sub("import-once-task", value)
        if GENERATED_ID.fullmatch(value):
            return "<id>"
        failed = REFUSED.match(value)
        # 留在导入历史里的失败原因：只比状态码和错误码（里面带的来源清单次序随编号变）。
        return f"{failed[1]} {failed[2]}" if failed else value
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


def canonical(value) -> str:
    """比之前把两份都写成一行文字：里面不管哪里出现编号和任务名，都换成同一个记号。"""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return TASK_NAME.sub("<task>", ANY_ID.sub("<id>", text))


@contextmanager
def rewritten(function, old, new):
    """把函数 ``function`` 就地换成改过一处的版本：源码里 ``old`` 换成 ``new``。

    换的是同一个函数对象的代码，别处已经拿住它的引用（包着一层记账的包装、别的模块
    用 import 拿走的名字）也会用到改过的；出了这一段换回来。
    """
    target = getattr(function, "__wrapped__", function)
    source = textwrap.dedent(inspect.getsource(target))
    assert source.count(old) == 1, (target.__name__, source.count(old))
    namespace = dict(target.__globals__)
    exec(compile(source.replace(old, new), f"<rewritten {target.__name__}>", "exec"), namespace)
    rebuilt = getattr(namespace[target.__name__], "__wrapped__", namespace[target.__name__])
    code, target.__code__ = target.__code__, rebuilt.__code__
    try:
        yield
    finally:
        target.__code__ = code


#: 把共用的一份比较（和再导入只比新进的）改坏 25 处，每一处对应一条必须变红的检查。
BREAKAGES = [
    ("the shared rows point one column off", dedup_mod.TitleComparisons, "similar_rows",
     "j - start for j in", "j - start + 1 for j in",
     "test_one_file_with_duplicates_inside"),
    ("a group's new positions are not compared among themselves", dedup_mod.TitleComparisons, "cover",
     "jobs.append((fresh, None))", "pass",
     "test_one_file_with_duplicates_inside"),
    ("new positions are not compared with the other group", dedup_mod.TitleComparisons, "cover",
     "jobs.append((fresh_first, kept_second + fresh_second))", "pass",
     "test_against_what_the_task_already_has"),
    ("the switch cannot switch the shared comparison off", api_mod.ImportRuntime, "process",
     "if runtime_switches.IMPORT_DEDUP_ONCE else None", "if True else None",
     "test_one_file_with_duplicates_inside"),
    ("a title is not remembered inside the scope", dedup_mod, "normalize_title_candidate",
     "memo[title] = result", "pass",
     "test_a_title_is_normalized_once_inside_the_scope"),
    ("the remembered titles are kept after the scope has ended", dedup_mod, "titles_normalized_once",
     "_title_memo.titles = outer", "pass",
     "test_two_scopes_nested_share_one_memo"),
    ("the duplicates inside the batch are looked for in the whole task", api_mod.ImportRuntime, "legacy_plan",
     "find_duplicates(incoming, include_fuzzy=False,", "find_duplicates(existing + incoming, include_fuzzy=False,",
     "test_a_task_where_every_reference_has_a_doi"),
    ("the second matching also runs when the task already has research", api_mod.ImportRuntime, "process",
     "compared=shared, known=known) if not protected else None", "compared=shared, known=known)",
     "test_a_task_that_already_has_research"),
    ("the batch is compared all over again in the second matching", api_mod.ImportRuntime, "legacy_plan",
     "keys=[batch_identity.get(id(article), ('object', id(article))) for article in selected]",
     "keys=[('object', id(article)) for article in selected]",
     "test_the_shared_way_compares_each_pair_once_and_no_more"),
    ("an identity whose title or author changed is taken for the same position", dedup_mod.TitleComparisons, "register",
     "if position is not None and not self._alike(position, article):", "if False:",
     "test_an_identity_whose_title_or_author_changed_is_not_taken_for_the_same_position"),
    ("an article the shared comparison does not know is silently taken for another one", dedup_mod.TitleComparisons, "order_of",
     "order = [by_article[id(article)] for article in articles]",
     "order = [by_article.get(id(article), 0) for article in articles]",
     "test_an_article_the_shared_comparison_does_not_know_makes_the_pass_compare_by_itself"),
    ("a position that appears twice in one list is taken for the last one", dedup_mod.TitleComparisons, "order_of",
     "return order if len(set(order)) == len(order) else None", "return order",
     "test_one_position_twice_in_one_list_makes_the_pass_compare_by_itself"),
    ("the second matching reads the rows by the order of the first", dedup_mod.TitleComparisons, "cover",
     "self._index_of = {position: index for index, position in enumerate(order)}",
     "self._index_of = self._index_of or {position: index for index, position in enumerate(order)}",
     "test_more_into_a_task_that_keeps_rows_marked_as_duplicates"),
    ("the shared comparison keeps every similar pair", dedup_mod.TitleComparisons, "_compare",
     "if self._pairs + len(hit_rows) > FUZZY_SHARED_PAIR_LIMIT:", "if False:",
     "test_a_wall_of_near_identical_titles_makes_the_shared_comparison_give_up"),
    ("a block compares every column at once", dedup_mod.TitleComparisons, "_compare",
     "for left in range(0, len(block), FUZZY_COLUMN_CHUNK):\n            scores = process.cdist(\n                row_titles[start:end],\n                block[left:left + FUZZY_COLUMN_CHUNK],",
     "for left in (0,):\n            scores = process.cdist(\n                row_titles[start:end],\n                block[left:],",
     "test_titles_are_compared_in_blocks_of_columns"),
    # ---- 再导入只比新进的 ----
    ("remembered pairs are used although a library row changed", import_title_pairs, "_usable",
     "if state is None or not _current(state, rows_digest(articles)):", "if state is None:",
     "test_importing_more_after_the_library_changed_still_writes_what_a_full_run_writes"),
    ("the fingerprint of the library rows ignores the titles", import_title_pairs, "rows_digest",
     "norm, identity = _norm_title(title), _identity_doi(doi)", 'norm, identity = "", _identity_doi(doi)',
     "test_importing_more_after_the_library_changed_still_writes_what_a_full_run_writes"),
    ("remembered pairs are marked compared but not kept", dedup_mod.TitleComparisons, "remember",
     "        near[first].add(second)\n        near[second].add(first)", "        pass",
     "test_matching_only_the_new_ones_gives_what_matching_everything_gives"),
    ("remembered positions are left to be compared again", dedup_mod.TitleComparisons, "remember",
     "        self._compared[(first, first)] = (members[first], members[first])", "        pass",
     "test_importing_more_compares_only_the_new_ones_and_writes_what_matching_everything_writes"),
    ("a library row that was never compared is ignored", import_title_pairs, "pairs_among",
     "        if position is None:\n            return None", "        if position is None:\n            continue",
     "test_matching_only_the_new_ones_gives_what_matching_everything_gives"),
    ("more similar pairs than the limit are remembered", import_title_pairs, "pairs_among",
     "    return pairs if len(pairs) <= MAX_PAIRS else None", "    return pairs",
     "test_matching_only_the_new_ones_gives_what_matching_everything_gives"),
    ("the library's similar pairs are never remembered", api_mod.ImportRuntime, "process",
     "if shared is not None and not protected:", "if False:",
     "test_importing_more_compares_only_the_new_ones_and_writes_what_matching_everything_writes"),
    ("the similar pairs are not kept while the task has kept none before", import_title_pairs, "_keep",
     "if state is not None and _current(state, digest):", "if _current(state, digest):",
     "test_importing_more_compares_only_the_new_ones_and_writes_what_matching_everything_writes"),
    ("the first matching compares the library with itself again", store, "prepare",
     "            known.seed(compared, reps[:active_reps])", "            pass",
     "test_importing_more_compares_only_the_new_ones_and_writes_what_matching_everything_writes"),
    ("the second matching compares the new ones with the whole library again", api_mod.ImportRuntime, "legacy_plan",
     "            known.seed(compared, existing)", "            pass",
     "test_importing_more_after_the_library_changed_still_writes_what_a_full_run_writes"),
    ("the processor's own comparison reads the wrong columns", dedup_mod, "find_duplicates",
     "else process.cdist(\n                    titles[start:end], titles[start:],",
     "else process.cdist(\n                    titles[start:end], titles[:start],",
     "test_one_file_with_duplicates_inside"),
]


def check_named(name):
    """名字对应的那条检查（两个测试类里找）。找不到就当场报错，不算「变红」。"""
    for cls in (ImportOnceCases, MatchingLayerCases):
        if hasattr(cls, name):
            return getattr(cls, name)
    raise LookupError(name)


class MatchingBase(unittest.TestCase):
    """两条线各走一遍、比对的工具。测试用例在下面的两个类里。"""
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.users = []
        for index in range(2):
            user = auth_mod.create_user(f"importonce{index}{uuid.uuid4().hex[:6]}@example.test", "Import-2026!")
            cls.users.append({"user_id": user["id"], "username": user["username"],
                              "token": auth_mod.create_access_token(user["id"], user["username"])})

    @classmethod
    def tearDownClass(cls):
        main_mod.import_jobs.wait_until_idle(PATIENCE)
        cls.client.__exit__(None, None, None)
        fixture.cleanup()

    def setUp(self):
        self.jobs = main_mod.import_jobs
        self.runtime = app.state.review_imports
        self.assertTrue(self.jobs.wait_until_idle(PATIENCE), "an earlier import is still running")
        self.lock = threading.Lock()
        self.seen = {"prepare": [], "title_groups": [], "legacy": [], "legacy_find": []}
        self.counters = {"covers": 0, "work": 0}

        def watch(module, name, record):
            step = getattr(module, name)

            def wrapped(*args, **kwargs):
                answer = step(*args, **kwargs)
                with self.lock:
                    record(args, answer)
                return answer
            patched = mock.patch.object(module, name, new=wrapped)
            patched.start()
            self.addCleanup(patched.stop)

        def record_find(_, answer):
            kept, report = answer
            return {"kept": [a.zotero_key for a in kept], "report": report_shape(report)}

        watch(store, "find_duplicates", lambda args, answer: self.seen["prepare"].append(record_find(args, answer)))
        watch(api_mod, "find_duplicates", lambda args, answer: self.seen["legacy_find"].append(record_find(args, answer)))
        step_groups = self.runtime.title_groups

        def groups(article_list, incoming_keys, fuzzy_pairs):
            answer = step_groups(article_list, incoming_keys, fuzzy_pairs)
            with self.lock:
                self.seen["title_groups"].append({
                    "articles": [a.zotero_key for a in article_list], "incoming": sorted(incoming_keys),
                    "fuzzy": pairs(fuzzy_pairs), "groups": answer})
            return answer
        patched = mock.patch.object(self.runtime, "title_groups", new=groups)
        patched.start()
        self.addCleanup(patched.stop)
        step_plan = self.runtime.legacy_plan

        def plan(conn, bid, existing, incoming, batch, new_record_ids, *args, **kwargs):
            answer = step_plan(conn, bid, existing, incoming, batch, new_record_ids, *args, **kwargs)
            with self.lock:
                self.seen["legacy"].append(self.legacy_shape(answer, self.labels(conn)))
            return answer
        patched = mock.patch.object(self.runtime, "legacy_plan", new=plan)
        patched.start()
        self.addCleanup(patched.stop)
        self.compare = self.cdist_calls()

    def cdist_calls(self):
        """数 RapidFuzz 被叫去比了多少对（行数 × 列数），以及共用的一份被用了几次。"""
        original, cover = dedup_mod.process.cdist, dedup_mod.TitleComparisons.cover
        # 包了一层记账之前的原函数：改坏检查要改的是它。
        self.real = {(dedup_mod.TitleComparisons, "cover"): cover}

        def counted(*args, **kwargs):
            with self.lock:
                self.counters["work"] += len(args[0]) * len(args[1])
            return original(*args, **kwargs)

        def covered(inner, *args, **kwargs):
            with self.lock:
                self.counters["covers"] += 1
            return cover(inner, *args, **kwargs)
        for patched in (mock.patch.object(dedup_mod.process, "cdist", new=counted),
                        mock.patch.object(dedup_mod.TitleComparisons, "cover", new=covered)):
            patched.start()
            self.addCleanup(patched.stop)

    @staticmethod
    def legacy_shape(answer, labels) -> dict:
        return {"articles": [a.zotero_key for a in answer["articles"]], "pairs": pairs(answer["pairs"]),
                "groups": answer["groups"],
                "all_title_groups": [[a.zotero_key for a in g] for g in answer["all_title_groups"]],
                "eligible": sorted(labels.get(r, r) for r in answer["eligible_record_ids"]),
                "transfer": sorted(labels.get(c, c) for c in answer["transfer_candidate_ids"]),
                "within": report_shape(answer["within"]), "report": report_shape(answer["report"]),
                "previous": report_shape(answer["previous"]), "fuzzy": report_shape(answer["fuzzy"]),
                "existing_keys": sorted(answer["existing_keys"]),
                "incoming": [a.zotero_key for a in answer["incoming"]]}

    # ----- 接口 -----
    def auth(self, index=0):
        return {"Authorization": "Bearer " + self.users[index]["token"]}

    def task(self) -> str:
        response = self.client.post("/api/tasks", json={"name": f"import-once-{uuid.uuid4().hex[:8]}"},
                                    headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["task_id"]

    def upload(self, task_id, items):
        batch = len(items) > 1
        route = "/import-batch" if batch else "/import"
        field = "files" if batch else "file"
        return self.client.post(f"/api/tasks/{task_id}{route}", headers=self.auth(), data={"job_id": str(uuid.uuid4())},
                                files=[(field, (name, content, "text/plain")) for name, content in items])

    def sync(self, task_id, items) -> dict:
        answer = self.upload(task_id, items)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def begin(self, task_id, items) -> str:
        """后台导入：收下文件就回任务号。"""
        batch = len(items) > 1
        route = "/import-batch" if batch else "/import"
        field = "files" if batch else "file"
        response = self.client.post(f"/api/tasks/{task_id}{route}", headers=self.auth(),
                                    data={"job_id": str(uuid.uuid4()), "in_background": "true"},
                                    files=[(field, (name, content, "text/plain")) for name, content in items])
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["job_id"]

    def keys(self, task_id) -> list:
        response = self.client.get(f"/api/tasks/{task_id}/articles", headers=self.auth())
        self.assertEqual(response.status_code, 200, response.text[:300])
        return [row["zotero_key"] for row in response.json()["articles"]]

    def vote(self, task_id, key):
        answer = self.client.post(f"/api/tasks/{task_id}/decisions", headers=self.auth(),
                                  json={"zotero_key": key, "decision": "include", "reason": ""})
        self.assertEqual(answer.status_code, 200, answer.text)

    # ----- 导入之后看到的一切 -----
    def labels(self, conn) -> dict:
        """把这次导入生成的编号（记录、候选、批次、标题复核）换成按内容定的名字。"""
        names = {row["id"]: f"record:{row['source_id']}:{row['row_index']}"
                 for row in conn.execute("SELECT id,source_id,row_index FROM workflow_source_records")}
        names.update({row[0]: f"batch:{index}" for index, row in enumerate(
            conn.execute("SELECT id FROM workflow_import_batches ORDER BY created_at"))})
        for candidate in conn.execute("SELECT c.id,c.kind,c.status FROM workflow_import_candidates c").fetchall():
            members = sorted((m[0], names.get(m[1], m[1])) for m in conn.execute(
                "SELECT ref_type,ref_id FROM workflow_import_candidate_members WHERE candidate_id=?", (candidate["id"],)))
            names[candidate["id"]] = "candidate:" + digest([candidate["kind"], candidate["status"], members])
        for review in conn.execute("SELECT review_id FROM title_duplicate_reviews").fetchall():
            members = sorted((m[0], m[1]) for m in conn.execute(
                "SELECT zotero_key,imported_in_batch FROM title_duplicate_members WHERE review_id=?", (review[0],)))
            names[review[0]] = "review:" + digest(members)
        for row in conn.execute("SELECT occurrence_id,batch_id,file_index,record_id,row_index FROM workflow_import_occurrences").fetchall():
            names[row[0]] = "occurrence:" + digest([names.get(row[1]), row[2], names.get(row[3]), row[4]])
        return names

    def tables(self, conn, names) -> dict:
        dropped = {"owner_id", "history_id", "file_id", "search_run_id", "signature", "decided_by"}
        seen = {}
        for table in TABLES:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            rows = []
            for row in conn.execute(f"SELECT * FROM {table}"):
                item = {}
                for column in row.keys():
                    if column in dropped or column.endswith("_at"):
                        continue
                    if table == "workflow_import_identity_events" and column == "id":
                        continue
                    value = row[column]
                    item[column] = names.get(value, value) if isinstance(value, str) else value
                rows.append(json.dumps(item, sort_keys=True, ensure_ascii=False, default=str))
            seen[table] = sorted(rows)
        return seen

    def snapshot(self, task_id) -> dict:
        info = tasks_mod.find_task(task_id, DATA_DIR)
        database = info.dir / (tasks_mod.slugify_screener(self.users[0]["username"]) + ".db")
        with closing(sqlite3.connect(database)) as conn:
            conn.row_factory = sqlite3.Row
            names = self.labels(conn)
            tables = self.tables(conn, names)
        history, _ = import_history.list_imports(self.runtime.history_path(info), task_id=task_id,
                                                 screener=self.users[0]["username"], limit=50)
        kept = [{"result": plain(row["result"]), "files": [(f["name"], f["sha256"]) for f in row["files"]]}
                for row in history]
        kept.sort(key=canonical)
        with self.lock:
            seen = {name: list(items) for name, items in self.seen.items()}
        return {"inside": seen, "tables": tables, "history": kept}

    def both_ways(self, steps, *, before=None, also=None, incremental=False, after_step=None):
        """``steps`` 每一步是一次导入：{"items": [...], "background": 是否后台, "during": 比对期间做的事}。
        每条线做进一个新的任务：开关全关一条、开关全开一条；``incremental`` 时再加一条「再导入只比
        新进的」也开着的。``before`` 在第一条导入之前做（同样带着那一边的开关）；``also`` 是每一步
        导入时一并带上的设置；``after_step(task_id, 序号)`` 在每一步之后做（也带着那一边的开关）。
        回每条线上每一步的 (快照, 计数)：(关, 开) 或者 (关, 开, 只比新进)。"""
        ways = [("off", False, False), ("on", True, False)] + ([("new", True, True)] if incremental else [])
        lines, self.task_ids = {}, {}
        for name, once_on, new_on in ways:
            def setting():
                return mock.patch.multiple(runtime_switches, IMPORT_DEDUP_ONCE=once_on, IMPORT_DEDUP_NEW_ONLY=new_on)
            task_id = self.task_ids[name] = self.task()
            taken = []
            if before is not None:
                with setting(), (also() if also else nullcontext()):
                    before(task_id)
            for index, step in enumerate(steps):
                with self.lock:
                    self.seen = {"prepare": [], "title_groups": [], "legacy": [], "legacy_find": []}
                    self.counters = {"covers": 0, "work": 0}
                during = step["during"](task_id) if step.get("during") else nullcontext()
                extra = also() if also else nullcontext()
                with setting(), extra, during:
                    if step.get("background"):
                        answer = self.settled(task_id, self.begin(task_id, step["items"]))["result"]
                    else:
                        answer = self.sync(task_id, step["items"])
                with self.lock:
                    counters = dict(self.counters)
                snapshot = self.snapshot(task_id)
                snapshot["answer"] = plain(answer)
                taken.append((snapshot, counters))
                if after_step is not None:
                    with setting():
                        after_step(task_id, index)
            lines[name] = taken
        return tuple(lines[name] for name, _, _ in ways)

    def settled(self, task_id, job_id) -> dict:
        deadline = time.monotonic() + PATIENCE
        while time.monotonic() < deadline:
            response = self.client.get(f"/api/tasks/{task_id}/import-jobs/{job_id}", headers=self.auth())
            self.assertEqual(response.status_code, 200, response.text)
            state = response.json()
            if state["status"] not in UNFINISHED:
                return state
            time.sleep(0.05)
        self.fail(f"import {job_id} did not settle")

    def dump_text(self, name, text) -> None:
        folder = Path(os.environ["RF_DEDUP_ONCE_DUMP"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")

    def dump(self, part, index, was, now) -> None:
        """两边对不上时把两份各写一行（环境变量指的目录里），好逐行看。"""
        folder = Path(os.environ["RF_DEDUP_ONCE_DUMP"])
        folder.mkdir(parents=True, exist_ok=True)
        for side, value in (("off", was), ("on", now)):
            (folder / f"{self.id().rsplit('.', 1)[-1]}-{index}-{part}-{side}.json").write_text(
                canonical(value), encoding="utf-8")

    def assertTotals(self, snapshot) -> None:
        """第二次匹配的三份结果各管各的范围（和开关无关）：「本批内部」只看本批进来的那几条，
        「全部」是任务里已有的加本批，「仅已有」只有任务里已有的那几条。"""
        legacy = snapshot["inside"]["legacy"][0]
        existing, incoming = len(legacy["existing_keys"]), len(legacy["incoming"])
        self.assertEqual(legacy["within"]["total"], incoming, "the duplicates inside the batch")
        self.assertEqual(legacy["report"]["total"], existing + len(legacy["articles"]), "everything")
        self.assertEqual(legacy["previous"]["total"], existing, "what the task already had")
        self.assertEqual(legacy["previous"]["fuzzy"], [], "the exact-only look at the task has no fuzzy pairs")

    def assertSame(self, *lines, covers, storing=0):
        """每条线和第一条线逐步比：里面算出来的、写下去的、回给页面的、记进历史的都一样。
        第一条线开关全关（共用的一份一次没用）；其余每条线用了 ``covers`` 次。``storing``：最后一条线
        （再导入只比新进的）每一步里有几次导入写库时记了相似对——每记一次，就把两遍都没比到的对补齐，
        多用一次 ``covers``。"""
        first = lines[0]
        for line in lines[1:]:
            self.assertEqual(len(line), len(first))
            for index, ((was, _), (now, _)) in enumerate(zip(first, line)):
                for part in ("inside", "tables", "answer", "history"):
                    if canonical(was[part]) != canonical(now[part]) and os.environ.get("RF_DEDUP_ONCE_DUMP"):
                        self.dump(part, index, was[part], now[part])
                    self.assertEqual(canonical(was[part]), canonical(now[part]),
                                     f"step {index}: {part} differs between the switch off and on")
        for line in lines:
            extra = storing if line is lines[-1] and len(lines) > 2 else 0
            for index, (_, counters) in enumerate(line):
                if line is first:
                    self.assertEqual(counters["covers"], 0, f"step {index}: the switch was off")
                else:
                    self.assertEqual(counters["covers"], covers + extra, f"step {index}: the switch was on")
                    if covers:
                        self.assertGreater(counters["work"], 0, f"step {index}: nothing was compared with the switch on")
        for line in lines:
            for snapshot, _ in line:
                if snapshot["inside"]["legacy"]:
                    self.assertTotals(snapshot)

    @contextmanager
    def catalogue_moves(self, task_id, changes):
        """比对的时候，``changes`` 里的几次（同步的）导入依次落进同一个任务。"""
        waiting = deque(changes)
        state = {"changing": False}
        step = self.runtime.legacy_plan

        def moved(*args, **kwargs):
            if waiting and not state["changing"]:
                item = waiting.popleft()
                state["changing"] = True
                try:
                    self.sync(task_id, [item])
                finally:
                    state["changing"] = False
            return step(*args, **kwargs)

        with mock.patch.object(self.runtime, "legacy_plan", new=moved):
            yield

    # ----- 只比算法层 -----
    def random_references(self, rng, count, start):
        words = ("effect of exercise on blood pressure in adults with chronic therapy "
                 "trial review outcome patients surgery meta analysis study").split()
        out = []
        for index in range(start, start + count):
            title = " ".join(rng.choice(words) for _ in range(rng.randint(4, 12)))
            if out and rng.random() < 0.2:
                title = rng.choice(out).title
            authors = rng.choice(["Smith, John", "Smith, J.", "Jones, Amy", "Wu, Li", "", "O'Neil, Kate"])
            doi = f"10.1/x{index}" if rng.random() < 0.3 else ""
            out.append(Article(zotero_key=f"K{index}", title=title, authors=authors, year=2020, doi=doi))
        return out


class MatchingLayerCases(MatchingBase):
    """只比算法层。"""

    @once
    def test_each_pass_takes_from_the_shared_comparison_what_it_would_have_found_alone(self) -> None:
        for seed in range(150):
            rng = random.Random(seed)
            library = self.random_references(rng, rng.randint(2, 90), 0)
            marked = [a for a in library if rng.random() < 0.15]
            marked_ids = {id(a) for a in marked}
            staged = self.random_references(rng, rng.randint(0, 12), 5000)
            incoming = self.random_references(rng, rng.randint(0, 25), 1000)
            reps = [a for a in library if id(a) not in marked_ids] + staged
            alone = [report_shape(dedup_mod.find_duplicates(list(reps))[1]),
                     report_shape(dedup_mod.find_duplicates(list(library) + list(incoming))[1])]
            shared = dedup_mod.TitleComparisons()
            shared.register(reps[:len(reps) - len(staged)], "active")
            shared.register(staged, "staged", keys=[("record", index) for index in range(len(staged))])
            together = [report_shape(dedup_mod.find_duplicates(reps, compared=shared)[1])]
            shared.register(marked, "shadow")
            shared.register(library, "active")
            shared.register(incoming, "batch", keys=[("batch", index) for index in range(len(incoming))])
            together.append(report_shape(dedup_mod.find_duplicates(library + incoming, compared=shared)[1]))
            self.assertEqual(together, alone, f"seed {seed}")

    @once
    def test_an_article_the_shared_comparison_does_not_know_makes_the_pass_compare_by_itself(self) -> None:
        rng = random.Random(7)
        known = self.random_references(rng, 12, 0)
        unknown = self.random_references(rng, 4, 9000)
        shared = dedup_mod.TitleComparisons()
        shared.register(known, "active")
        mixed = known + unknown
        self.assertEqual(shared.order_of(known), list(range(len(known))))
        # 清单里特意不带 0 号位置：不然「当成 0 号」会撞上「同一位置出现两次」那道保险，也回 None。
        self.assertIsNone(shared.order_of([known[1], unknown[0]]),
                          "an article the shared comparison does not know is not mapped to any position")
        self.assertEqual(report_shape(dedup_mod.find_duplicates(mixed, compared=shared)[1]),
                         report_shape(dedup_mod.find_duplicates(list(mixed))[1]))

    @once
    def test_a_wall_of_near_identical_titles_makes_the_shared_comparison_give_up(self) -> None:
        """相似对按平方涨。记到上限这份共用的就作废：这一遍照原来那样自己比（结果相同），
        记下的不超过上限，之后每一遍也都自己比。上限用的是真实的那一个。"""
        board = wall(1200)
        limit = dedup_mod.FUZZY_SHARED_PAIR_LIMIT
        self.assertGreater(len(board) * (len(board) - 1) // 2, limit, "the wall must be able to overflow the limit")
        shared = dedup_mod.TitleComparisons()
        shared.register(board, "active")
        seen = [0]
        real_compare = dedup_mod.TitleComparisons._compare

        def watching(inner, rows, columns, step):
            answer = real_compare(inner, rows, columns, step)
            seen[0] = max(seen[0], inner._pairs)
            return answer
        with mock.patch.object(dedup_mod, "FUZZY_PAIR_LIMIT", 300), \
                mock.patch.object(dedup_mod.TitleComparisons, "_compare", watching):
            alone = report_shape(dedup_mod.find_duplicates(list(board))[1])
            together = report_shape(dedup_mod.find_duplicates(board, compared=shared)[1])
        self.assertEqual(together, alone)
        self.assertEqual(len(alone["fuzzy"]), 300, "the old way stops at its own limit")
        self.assertTrue(shared.given_up, "the shared comparison is given up")
        self.assertLessEqual(seen[0], limit, "never more similar pairs than the limit")
        self.assertEqual(sum(len(near) for near in shared._near), 0, "nothing stays behind")
        self.assertIsNone(shared.order_of(board[:2]), "every later pass compares by itself")

    @once
    def test_a_large_wall_still_stops_at_the_pair_limit_with_the_switch_on(self) -> None:
        """1 万多条同模板、上限调小：「确认的边到上限就停」在开关打开时也还在——两种走法
        比较的对数都远少于全比一遍，新法至多多出一块（作废之前比的那一块）。"""
        board = wall(12000)
        everything = len(board) * (len(board) - 1) // 2
        shared = dedup_mod.TitleComparisons()
        shared.register(board, "active")
        real, before_giving_up = dedup_mod.process.cdist, 800_000

        def bounded(*args, **kwargs):
            # 防线要是没了，别让这个用例把内存吃光：共用的一份作废之前，比较的对数有上限。
            if not shared.given_up and self.counters["work"] + len(args[0]) * len(args[1]) > before_giving_up:
                raise AssertionError("the shared comparison went on comparing a wall of titles")
            return real(*args, **kwargs)
        with mock.patch.object(dedup_mod, "FUZZY_PAIR_LIMIT", 300), \
                mock.patch.object(dedup_mod, "FUZZY_SHARED_PAIR_LIMIT", 4000), \
                mock.patch.object(dedup_mod.process, "cdist", new=bounded):
            self.counters = {"covers": 0, "work": 0}
            alone = report_shape(dedup_mod.find_duplicates(list(board))[1])
            alone_work = self.counters["work"]
            self.counters["work"] = 0
            together = report_shape(dedup_mod.find_duplicates(board, compared=shared)[1])
            together_work = self.counters["work"]
        self.assertEqual(together, alone)
        self.assertEqual(len(alone["fuzzy"]), 300)
        self.assertLess(alone_work, everything // 10, "the old way stops at the limit")
        self.assertLess(together_work, everything // 5, "so does the new way")
        self.assertLessEqual(together_work, alone_work * 2, "the new way does not do much more than the old way")
        self.assertTrue(shared.given_up)

    @once
    def test_titles_are_compared_in_blocks_of_columns(self) -> None:
        """一块比较的列数有上限：分数矩阵和它的非零下标不随清单的长短涨（同模板成片时最吃内存）。
        按列分块前后结果逐对相同，比较的总对数不变。"""
        rng = random.Random(41)
        articles = wall(150) + [Article(zotero_key=f"K{index}", title=" ".join(rng.sample(WORDS, 9)),
                                        authors="Kim, Ann", year=2020) for index in range(150)]
        alone = report_shape(dedup_mod.find_duplicates(list(articles))[1])
        self.assertEqual(len(alone["fuzzy"]), 149, "the wall really has a hit in every block")
        shapes, real = [], dedup_mod.process.cdist

        def recording(*args, **kwargs):
            shapes.append((len(args[0]), len(args[1])))
            return real(*args, **kwargs)

        def compared(width):
            """按 ``width`` 列一块比一遍，回 (结果, RapidFuzz 每次被叫去比的行数 × 列数)。"""
            shared = dedup_mod.TitleComparisons()
            shared.register(articles, "active")
            shapes.clear()
            with mock.patch.object(dedup_mod, "FUZZY_COLUMN_CHUNK", width), \
                    mock.patch.object(dedup_mod.process, "cdist", new=recording):
                report = report_shape(dedup_mod.find_duplicates(list(articles), compared=shared)[1])
            return report, list(shapes)

        whole, whole_shapes = compared(10_000)
        self.assertEqual(whole, alone, "one block per row block gives what matching on its own gives")
        self.assertEqual(max(columns for _, columns in whole_shapes), 300, "without the column block a row block takes every column")
        blocked, blocked_shapes = compared(40)
        self.assertEqual(max(columns for _, columns in blocked_shapes), 40, "no block is wider than the column block")
        self.assertGreater(len(blocked_shapes), len(whole_shapes))
        self.assertEqual((blocked, sum(rows * columns for rows, columns in blocked_shapes)),
                         (alone, sum(rows * columns for rows, columns in whole_shapes)),
                         "the same pairs and the same number of comparisons, only in smaller blocks")

    @once
    def test_matching_only_the_new_ones_gives_what_matching_everything_gives(self) -> None:
        """再导入只比新进的（算法层）。上一次导入全量比完，把库里文献行之间标题相似的对记下来；
        这一次灌回去，两遍匹配都只比新进的。100 个随机种子：结果和各次各算逐对相同、比较的对数更少；
        记下来的正好是库里文献行之间全部相似的对；库里的行变了就不用；记不全、对太多就不记；
        候选清单被截断的时候也一样。"""
        rng = random.Random(11)
        words = ("effect of exercise on blood pressure in adults with chronic therapy trial review outcome "
                 "patients surgery meta analysis study").split()

        def references(count, start):
            out = []
            for index in range(start, start + count):
                title = " ".join(rng.choice(words) for _ in range(rng.randint(4, 12)))
                if out and rng.random() < 0.25:
                    title = rng.choice(out).title + (" an update" if rng.random() < 0.5 else "")
                out.append(Article(zotero_key=f"K{index}", title=title, year=2020,
                                   authors=rng.choice(["Smith, John", "Smith, J.", "Jones, Amy", "Wu, Li", "", "O'Neil, Kate"])))
            return out

        def rows_of(articles):
            return [{"zotero_key": a.zotero_key, "title": a.title, "doi": a.doi} for a in articles]

        def two_passes(library, marked, staged, incoming, known):
            """一次导入的两遍匹配，登记次序和真实流程一样。回 (共用的那份, 两遍的结果)。"""
            canonical = [a for a in library if id(a) not in marked]
            shared = dedup_mod.TitleComparisons()
            shared.register(canonical, "active")
            if known is not None:
                self.assertTrue(known.seed(shared, canonical), "the first matching takes the remembered pairs")
            shared.register(staged + incoming, "staged", keys=[("record", 5000 + i) for i in range(len(staged))]
                            + [("record", 9000 + i) for i in range(len(incoming))])
            first = report_shape(dedup_mod.find_duplicates(canonical + staged + incoming, compared=shared)[1])
            shared.register([a for a in library if id(a) in marked], "shadow")
            shared.register(library, "active")
            if known is not None:
                self.assertTrue(known.seed(shared, library), "so does the second matching")
            shared.register(incoming, "batch", keys=[("record", 9000 + i) for i in range(len(incoming))])
            second = report_shape(dedup_mod.find_duplicates(library + incoming, compared=shared)[1])
            return shared, first, second

        everything = new_only = cut = with_pairs = 0
        for seed in range(100):
            older, batch = references(rng.randint(0, 25), 0), references(rng.randint(0, 8), 1000)
            previous, _, _ = two_passes(older, {id(a) for a in older if rng.random() < 0.2}, [], batch, None)
            rows = rows_of(older + batch)
            state = {"schema": import_title_pairs.SCHEMA, "threshold": dedup_mod.config.FUZZY_TITLE_THRESHOLD,
                     "digest": import_title_pairs.rows_digest(rows)}
            state["pairs"] = import_title_pairs.pairs_among(previous, [older, batch], rows)
            self.assertIsNotNone(state["pairs"], f"seed {seed}: every library row was compared")
            # 记下来的正好是库里文献行之间全部相似的对：另起一份、全部登记后全量比一遍来核对。
            copies = [Article.from_dict(a.to_dict()) for a in older + batch]
            truth = dedup_mod.TitleComparisons()
            truth.register(copies, "active")
            dedup_mod.find_duplicates(copies, compared=truth)
            keys = [a.zotero_key for a in copies]
            with_pairs += any(truth.neighbours(index) for index in range(len(keys)))
            self.assertEqual({tuple(sorted(pair)) for pair in state["pairs"]},
                             {tuple(sorted((keys[i], keys[j]))) for i in range(len(keys)) for j in truth.neighbours(i) if i < j},
                             f"seed {seed}: the remembered pairs are exactly the similar pairs among the library rows")
            library = [Article.from_dict(a.to_dict()) for a in older + batch]
            staged, incoming = references(rng.randint(0, 5), 5000), references(rng.randint(0, 10), 7000)
            for article in incoming[: len(incoming) // 3 if library else 0]:
                article.zotero_key = library[rng.randrange(len(library))].zotero_key
            marked = {id(a) for a in library if rng.random() < 0.2}
            known = import_title_pairs._usable(state, library)
            self.counters = {"covers": 0, "work": 0}
            new = two_passes(library, marked, staged, incoming, known)
            new_only += self.counters["work"]
            self.counters = {"covers": 0, "work": 0}
            full = two_passes(library, marked, staged, incoming, None)
            everything += self.counters["work"]
            self.assertEqual(new[1:], full[1:], f"seed {seed}: matching only the new ones")
            canonical = [a for a in library if id(a) not in marked]
            self.assertEqual(full[1], report_shape(dedup_mod.find_duplicates(list(canonical) + list(staged) + list(incoming))[1]),
                             f"seed {seed}: the first pass on its own")
            self.assertEqual(full[2], report_shape(dedup_mod.find_duplicates(list(library) + list(incoming))[1]),
                             f"seed {seed}: the second pass on its own")
            if seed % 4 == 0 and rows:  # 候选清单被截断的时候：记着的仍是全部相似的对，所以截在同一个地方
                with mock.patch.object(dedup_mod, "FUZZY_PAIR_LIMIT", 2):
                    short = two_passes(library, marked, staged, incoming, known)
                    cut += int("上限" in short[1]["note"] or "上限" in short[2]["note"])
                    self.assertEqual(short[1:], two_passes(library, marked, staged, incoming, None)[1:],
                                     f"seed {seed}: cut off at the limit")
            if rows:  # 库里的行改了（题名、DOI、键、删一行）：记着的对不能再用。
                first = rows[0]
                for how, changed in (("title", [dict(first, title="Something altogether different")] + rows[1:]),
                                     ("doi", [dict(first, doi="10.1/changed")] + rows[1:]),
                                     ("key", [dict(first, zotero_key="K-changed")] + rows[1:]),
                                     ("a deleted row", rows[1:])):
                    self.assertIsNone(import_title_pairs._usable(state, changed), f"seed {seed}: {how}: must start over")
                self.assertIsNotNone(import_title_pairs._usable(state, rows), f"seed {seed}: unchanged rows still match")
        self.assertLess(new_only, everything, "matching only the new ones compares fewer pairs")
        self.assertGreater(with_pairs, 30, "most of the seeds really have similar titles to remember")
        self.assertGreater(cut, 0, "some of the seeds really were cut off at the limit")
        # 有一行对不到这次导入比过的位置就不记；相似对超过上限也不记。
        board = wall(6)                                          # 六条两两相似：15 对
        seen = dedup_mod.TitleComparisons()
        seen.register(board, "active")
        dedup_mod.find_duplicates(board, compared=seen)
        self.assertEqual(len(import_title_pairs.pairs_among(seen, [board], rows_of(board))), 15)
        with mock.patch.object(import_title_pairs, "MAX_PAIRS", 14):
            self.assertIsNone(import_title_pairs.pairs_among(seen, [board], rows_of(board)),
                              "more similar pairs than the limit: nothing is remembered")
        self.assertIsNone(import_title_pairs.pairs_among(
            seen, [board], rows_of(board) + [{"zotero_key": "K-new", "title": "A title never compared here", "doi": ""}]),
            "a library row that was never compared: nothing is remembered")

    @once
    def test_one_position_twice_in_one_list_makes_the_pass_compare_by_itself(self) -> None:
        """同一个身份的几个对象（题名、作者一样，键不同）共用一个位置。一份清单里它出现两次
        的话「排在后面的列」会错位，所以不让共用：这一遍照原来那样自己比。"""
        trio = [Article(zotero_key=key, title="Guidelines for the care of older patients", authors="Chen, Lin", year=2020)
                for key in ("K0", "A1", "A2")]
        shared = dedup_mod.TitleComparisons()
        shared.register(trio, "staged", keys=[("record", 7)] * 3)
        self.assertEqual(shared.order_of(trio[:1]), [0], "one object of the position is fine")
        self.assertIsNone(shared.order_of(trio[:2]), "the same position twice is not allowed")
        self.assertIsNone(shared.order_of(trio))
        self.assertFalse(shared.given_up, "nothing was given up: the pass just compares by itself")
        self.assertEqual(report_shape(dedup_mod.find_duplicates(trio, compared=shared)[1]),
                         report_shape(dedup_mod.find_duplicates(list(trio))[1]))

    @once
    def test_an_identity_whose_title_or_author_changed_is_not_taken_for_the_same_position(self) -> None:
        """暂存行和本批的那条记录是同一个身份；题名或作者后来不一样了就不能共用位置。"""
        kept = Article(zotero_key="S1", title="Guidelines for the care of older patients", authors="Chen, Lin", year=2020)
        same = Article(zotero_key="K9", title="Guidelines for the care of older patients", authors="Chen, Lin", year=2020)
        retitled = Article(zotero_key="K9", title="Guidelines for the care of older patients: an update", authors="Chen, Lin", year=2020)
        reauthored = Article(zotero_key="K9", title="Guidelines for the care of older patients", authors="Jones, Amy", year=2020)
        other = Article(zotero_key="K5", title="Guidelines for the care of older patients: an update", authors="Chen, Lin", year=2020)
        for changed, label in ((retitled, "title"), (reauthored, "author")):
            shared = dedup_mod.TitleComparisons()
            shared.register([kept], "staged", keys=[("record", "S1")])
            shared.register([other], "active")
            self.assertEqual(report_shape(dedup_mod.find_duplicates([kept, other], compared=shared)[1]),
                             report_shape(dedup_mod.find_duplicates([kept, other])[1]), label)
            shared.register([changed], "batch", keys=[("record", "S1")])
            self.assertEqual(len(set(positions_of(shared, [kept, changed, other]))), 3, label)
            self.assertEqual(report_shape(dedup_mod.find_duplicates([changed, kept, other], compared=shared)[1]),
                             report_shape(dedup_mod.find_duplicates([changed, kept, other])[1]), label)
        shared = dedup_mod.TitleComparisons()
        shared.register([kept], "staged", keys=[("record", "S1")])
        shared.register([same], "batch", keys=[("record", "S1")])
        self.assertEqual(positions_of(shared, [kept, same]), [0, 0], "same title and author: one position")
        self.assertIsNone(shared.order_of([kept, same]), "the same position twice in one list: the pass compares by itself")

    @once
    def test_a_title_is_normalized_once_inside_the_scope(self) -> None:
        # 纯 ASCII 题名走快速路径后 NFKC 不再被调用（结果逐字相同），
        # 所以盯的是备忘条数而不是某次规范化调用。
        with dedup_mod.titles_normalized_once():
            first = dedup_mod.normalize_title_candidate("Effect: of Exercise!")
            memo = dedup_mod._title_memo.titles
            self.assertEqual(len(memo), 1, "the first call normalizes and remembers")
            second = dedup_mod.normalize_title_candidate("Effect: of Exercise!")
            self.assertEqual(first, second)
            self.assertEqual(len(memo), 1, "the second call reuses the remembered key")
            self.assertEqual(list(memo.values()), [first])
        third = dedup_mod.normalize_title_candidate("Effect: of Exercise!")
        self.assertEqual(third, first)
        self.assertIsNone(dedup_mod._title_memo.titles, "outside the scope nothing is remembered")

    @once
    def test_two_scopes_nested_share_one_memo(self) -> None:
        with dedup_mod.titles_normalized_once():
            with dedup_mod.titles_normalized_once():
                dedup_mod.normalize_title_candidate("One: two")
            self.assertEqual(dedup_mod.normalize_title_candidate("One: two"), "one two")
        self.assertIsNone(getattr(dedup_mod._title_memo, "titles", None), "the memo is dropped with the scope")

    @once
    def test_the_shared_way_compares_each_pair_once_and_no_more(self) -> None:
        """一次导入里库中文献被两两比较的次数：关着时每次模糊查重各比一遍，开着时只比一遍。"""
        base = ris(*[ref(f"B{index}", f"Study of topic {index} number {index} in context") for index in range(70)])
        off, on = self.both_ways([{"items": [("base.ris", base)]}])
        self.assertSame(off, on, covers=2)
        (was, was_counters), (now, now_counters) = off[0], on[0]
        self.assertGreater(was_counters["work"], now_counters["work"] * 1.6,
                           (was_counters, now_counters))


WORDS = ("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau "
         "upsilon phi chi psi omega amber cobalt ivory jade lilac ochre sepia teal umber violet indigo mauve").split()


def shelf(count, prefix, *, doi=False, seed=1) -> list:
    """``count`` 条互不相像的文献，每条是 [键, 题名, 作者, DOI]。"""
    rng = random.Random(seed)
    out = []
    for index in range(count):
        title = " ".join(rng.sample(WORDS, 9))
        out.append([f"{prefix}{index}", title, f"{prefix}person{index}, Kim",
                    f"10.7/{prefix.lower()}{index}" if doi else ""])
    return out


def entry(item, key=None, *, authors=None, suffix="", doi=None) -> str:
    """一条文献；或者照着 ``item`` 换个键、换作者、在题名后面添几个词。"""
    return ref(item[0] if key is None else key, item[1] + suffix,
               authors=item[2] if authors is None else authors,
               doi=item[3] if doi is None else doi)


def entries(items) -> list:
    return [entry(item) for item in items]


class ImportOnceCases(MatchingBase):
    def assertTouched(self, snapshot, *, fuzzy=True, groups=True) -> None:
        """这个场景确实走到了模糊对、标题组（不是空比一场）。"""
        inside = snapshot["inside"]
        legacy = inside["legacy"][0]
        self.assertEqual(bool(inside["prepare"][0]["report"]["fuzzy"]), fuzzy, "fuzzy pairs of the first matching")
        self.assertEqual(bool(legacy["fuzzy"]["fuzzy"]), fuzzy, "fuzzy pairs of the second matching")
        self.assertEqual(bool(legacy["all_title_groups"]), groups, "title groups over the whole task")

    @once
    def test_one_file_with_duplicates_inside(self) -> None:
        base = shelf(4, "D", seed=3)
        inside = ris(
            entry(base[0]),
            ref("A2", base[0][1], doi="10.5/a2"),                         # 同题、另一个键、有 DOI
            entry(base[0], "A3", suffix=": a systematic review"),         # 同作者、标题相似
            entry(base[1]),
            entry(base[1], "A5", authors="Jones, Amy"),                    # 同题、作者不同
            ref("B1", "Retracted paper on vaccines and autism", doi="10.9/b"),
            ref("B2", "Retracted paper on vaccines and autism", doi="10.9/b"),
            ref("B3", "Vaccines and autism: a retracted paper", doi="10.9/b"),
            entry(base[2]), entry(base[3]),
            ref("D9", "Something altogether different about methodology"),
        )
        off, on = self.both_ways([{"items": [("one.ris", inside)]}])
        self.assertSame(off, on, covers=2)
        self.assertTouched(off[0][0])
        self.assertEqual(len(off[0][0]["tables"]["workflow_source_records"]), 11)
        self.assertGreater(off[0][1]["work"], on[0][1]["work"] * 1.5, "the batch must not be compared twice")

    @once
    def test_several_files_at_once(self) -> None:
        first = ris(*entries(shelf(9, "P", seed=4)), ref("PZ", "A paper with a DOI about omega", authors="Two, Bo", doi="10.3/pz"),
                   ref("PX", "Shared report on the outcome measure", authors="One, Jo"))
        second = ris(*entries(shelf(6, "Q", seed=5)),
                     ref("QZ", "A paper with a DOI about omega", authors="Two, Bo", doi="10.3/pz"),
                     ref("QX", "Shared report on the outcome measure: an update", authors="One, Jo"),
                     ref("QY", "Shared report on the outcome measure: an overview", authors="One, Jo"))
        third = ris(ref("RX1", "Shared report on the outcome measure: a second look", authors="One, Jo"),
                    ref("RX2", "Shared report on the outcome measure", authors="Three, Tri"),
                    *entries(shelf(4, "R", seed=6)))
        off, on = self.both_ways([{"items": [("a.ris", first), ("b.ris", second), ("c.ris", third)]}])
        self.assertSame(off, on, covers=2)
        self.assertTouched(off[0][0])
        self.assertEqual(len(off[0][0]["answer"]["cross_file_duplicates"]), 1, off[0][0]["answer"]["cross_file_duplicates"])
        self.assertEqual(off[0][0]["answer"]["total_parsed"], 26)

    @once
    def test_against_what_the_task_already_has(self) -> None:
        """DOI 相同、标题相同、标题相似；也是「第二次导入」和「把同一份再导一次」。"""
        base = shelf(30, "L", seed=7)
        base[3][3] = "10.7/old3"
        more = ris(
            entry(base[3], "N1"),                                  # DOI 相同
            entry(base[1], "N2"),                                  # 标题相同、作者相同，另一个键
            entry(base[5], "N3", suffix=": a review"),             # 标题相似
            entry(base[7], "N4", authors="Other, Ann"),            # 标题相同、作者不同
            ref("N5", "Something altogether different about methodology"),
        )
        off, on = self.both_ways([{"items": [("base.ris", ris(*entries(base)))]}, {"items": [("more.ris", more)]},
                                 {"items": [("more.ris", more)]}])
        self.assertSame(off, on, covers=2)
        self.assertTouched(off[1][0])
        self.assertEqual(len(off[1][0]["tables"]["articles"]), 34, "30 already there and 4 newly activated")
        self.assertLessEqual(on[1][1]["work"], off[1][1]["work"] * 0.55, (off[1][1], on[1][1]))

    @once
    def test_a_task_where_every_reference_has_a_doi(self) -> None:
        base = shelf(25, "L", doi=True, seed=2)
        more = ris(*entries(shelf(8, "M", doi=True, seed=15)), entry(base[2], "M0"))
        off, on = self.both_ways([{"items": [("base.ris", ris(*entries(base)))]}, {"items": [("more.ris", more)]}])
        self.assertSame(off, on, covers=0)
        self.assertTouched(off[1][0], fuzzy=False, groups=False)
        self.assertEqual(off[1][0]["answer"]["exact_match_hits"], 1, "the DOI match is still found")
        self.assertEqual((off[1][1]["work"], on[1][1]["work"]), (0, 0),
                         "every reference has an identity DOI, so nothing is compared by title")

    @once
    def test_candidates_left_over_from_an_earlier_batch_and_staged_rows_in_conflict(self) -> None:
        base = shelf(12, "L", seed=8)
        conflict = ris(
            # 键在库里、题目却不一样：身份待核，留在暂存区，候选挂起。
            ref("L3", "A completely different paper about statistics", authors=base[3][2]),
            # 和库里的一条标题相似：进标题复核。
            entry(base[5], "X2", suffix=": a meta-analysis"),
            ref("X3", "Something altogether different about methodology"),
        )
        again = ris(
            ref("L6", "A completely different paper about statistics", authors=base[6][2]),
            ref("L4", "Another completely different paper about statistics"),
            entry(base[5], "X9", suffix=": an overview of reviews"),
            *entries(shelf(3, "Z", seed=9)),
        )
        off, on = self.both_ways([{"items": [("base.ris", ris(*entries(base)))]}, {"items": [("conflict.ris", conflict)]},
                                 {"items": [("again.ris", again)]}])
        self.assertSame(off, on, covers=2)
        self.assertTrue(off[1][0]["tables"]["workflow_import_candidates"], "the second import must leave a pending candidate")
        self.assertTouched(off[1][0], groups=False)
        kept = [row for row in off[2][0]["tables"]["workflow_import_candidates"] if row in off[1][0]["tables"]["workflow_import_candidates"]]
        self.assertTrue(kept, "the candidate left by the second import is still there after the third")

    @once
    def test_a_task_that_already_has_research(self) -> None:
        items = shelf(8, "L", seed=10)
        base = ("base.ris", ris(*entries(items)))
        last = ris(entry(items[1], "Y1", suffix=": a review"),
                   entry(items[3], "Y2", doi="10.7/y2"),
                   ref("Y3", "Something altogether different about methodology"))

        remembered = {}

        def researched(task_id):
            self.sync(task_id, [base])
            remembered["state"] = self.stored(task_id)[0]
            self.vote(task_id, self.keys(task_id)[0])
        off, on, new = self.both_ways([{"items": [("last.ris", last)]},
                                 {"items": [("more.ris", ris(*entries(shelf(3, "W", seed=16))))]}], before=researched,
                                      incremental=True)
        self.assertSame(off, on, new, covers=1)
        self.assertTrue(off[0][0]["answer"]["staged"], "with research in the task an import is only staged")
        self.assertEqual(off[0][0]["inside"]["legacy"], [], "the second matching does not run on that path")
        self.assertTrue(off[0][0]["inside"]["prepare"][0]["report"]["fuzzy"])
        self.assertEqual(len(off[0][0]["tables"]["articles"]), 8, "nothing is activated on that path")
        # 任务里有研究了，导入只暂存、不写文献行：这一遍照样拿上一次导进来时记下的，只比新进的。
        self.assertLess(new[0][1]["work"], on[0][1]["work"], "a staged import uses what the earlier import remembered")
        self.assertIsNotNone(remembered["state"], "the import before the task had research remembered the library")
        self.assertEqual(self.stored(self.task_ids["new"])[0], remembered["state"],
                         "a staged import leaves what was remembered as it was")

    @once
    def test_background_import_matched_again_because_the_catalogue_changed(self) -> None:
        held = shelf(6, "A", seed=11)
        first = ("a.ris", ris(*entries(held)))
        last = ris(*entries(shelf(5, "B", seed=12)), entry(held[1], "B9", suffix=": a review"))

        def during(task_id):
            return self.catalogue_moves(task_id, [("c.ris", ris(*entries(shelf(3, "C", seed=13)),
                                                          entry(held[3], "C9", suffix=": an update")))])

        def started(task_id):
            self.sync(task_id, [first])
        off, on, new = self.both_ways([{"items": [("last.ris", last)], "background": True, "during": during}],
                                 before=started, incremental=True)
        self.assertSame(off, on, new, covers=6, storing=2)   # 重算写库一次、插进来的那次导入一次
        self.assertEqual(len(off[0][0]["inside"]["legacy"]), 3, "matched once more, and the import that came in between")
        self.assertTrue(off[0][0]["inside"]["legacy"][0]["fuzzy"]["fuzzy"])
        self.assertEqual(len(off[0][0]["tables"]["articles"]), 16)

    @once
    def test_importing_the_same_file_again(self) -> None:
        items = shelf(14, "L", seed=14)
        same = ris(*entries(items), entry(items[9], "L9b", suffix=": a review"))
        bigger = same + ris(entry(items[1], "NEW1", suffix=": an update"))
        off, on = self.both_ways([{"items": [("same.ris", same)]}, {"items": [("same.ris", same)]},
                                 {"items": [("bigger.ris", bigger)]}])
        self.assertSame(off, on, covers=2)
        self.assertTrue(off[0][0]["inside"]["legacy"][0]["fuzzy"]["fuzzy"])
        self.assertEqual(off[1][0]["tables"]["articles"], off[0][0]["tables"]["articles"], "importing it again adds nothing")
        self.assertLessEqual(on[1][1]["work"], off[1][1]["work"] * 0.55, (off[1][1], on[1][1]))

    @once
    def test_when_the_fuzzy_list_is_cut_off_at_its_limit(self) -> None:
        alike = ris(*[ref(f"T{index}", f"Editorial notes from the board: volume {index}", authors="Boss, Big") for index in range(16)])
        off, on = self.both_ways([{"items": [("alike.ris", alike)]}],
                                 also=lambda: mock.patch.object(dedup_mod, "FUZZY_PAIR_LIMIT", 3))
        self.assertSame(off, on, covers=2)
        cut = off[0][0]["inside"]
        self.assertIn("上限", cut["prepare"][0]["report"]["note"], "the first matching must be cut off")
        self.assertIn("上限", cut["legacy"][0]["fuzzy"]["note"], "the second matching must be cut off")
        self.assertEqual(len(cut["prepare"][0]["report"]["fuzzy"]), 3)
        self.assertEqual(off[0][0]["answer"]["note"], cut["prepare"][0]["report"]["note"])

    def mark_as_duplicate(self, task_id, duplicate, keeper) -> None:
        """把一条文献标成另一条的重复（像标题复核判了「重复」之后库里那样）。"""
        info = tasks_mod.find_task(task_id, DATA_DIR)
        with closing(sqlite3.connect(info.dir / (tasks_mod.slugify_screener(self.users[0]["username"]) + ".db"))) as conn, conn:
            conn.execute("UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?", (keeper, duplicate))

    @once
    def test_more_into_a_task_that_keeps_rows_marked_as_duplicates(self) -> None:
        """任务里有被标成重复的行：第一次比对不带它们，第二次带。两次的候选次序因此不一样。"""
        items = shelf(10, "L", seed=17)
        base = ("base.ris", ris(*entries(items)))
        more = ris(entry(items[2], "M1", suffix=": a review"),
                   entry(items[5], "M2", suffix=": an update"),
                   ref("M3", "Something altogether different about methodology"))

        def marked(task_id):
            self.sync(task_id, [base])
            self.mark_as_duplicate(task_id, items[2][0], items[0][0])
            self.mark_as_duplicate(task_id, items[7][0], items[1][0])
        off, on = self.both_ways([{"items": [("more.ris", more)]}], before=marked)
        self.assertSame(off, on, covers=2)
        inside = off[0][0]["inside"]
        first = {pair[:3] for pair in inside["prepare"][0]["report"]["fuzzy"]}
        second = {pair[:3] for pair in inside["legacy"][0]["fuzzy"]["fuzzy"]}
        self.assertIn(("L5", "M2", "fuzzy"), first, "a row that is still active is matched both times")
        self.assertIn(("L5", "M2", "fuzzy"), second)
        self.assertNotIn(("L2", "M1", "fuzzy"), first, "the row marked as a duplicate is not in the first matching")
        self.assertIn(("L2", "M1", "fuzzy"), second, "the row marked as a duplicate is in the second matching")

    def stored(self, task_id):
        """属主库里记着的「库里文献行之间哪些标题相似」；没记就回 None。"""
        info = tasks_mod.find_task(task_id, DATA_DIR)
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (import_title_pairs.KEY,)).fetchone()
            rows = conn.execute("SELECT zotero_key,title,doi FROM articles").fetchall()
        return (None if row is None else json.loads(row[0])), rows

    def owner_db(self, task_id):
        return tasks_mod.find_task(task_id, DATA_DIR).dir / (tasks_mod.slugify_screener(self.users[0]["username"]) + ".db")

    def owner_sql(self, task_id, statement, args=()):
        with closing(sqlite3.connect(self.owner_db(task_id))) as conn, conn:
            conn.execute(statement, args)

    @incremental
    def test_importing_more_compares_only_the_new_ones_and_writes_what_matching_everything_writes(self) -> None:
        """三条线：开关全关、只开第一部分、再导入只比新进的也开着。连着导三次：里面算出来的（连下标）、
        写下去的 16 张表、回给页面的、导入历史都一样；第三条线比较的对数确实少，库里记着相似对。"""
        base = shelf(12, "L", seed=21)
        first = ris(*entries(base), ref("LA", base[3][1], authors="Other, Ann"),     # 标题和 L3 完全一样、作者不同
                    entry(base[6], "LB", suffix=": a review"))                       # 和 L6 标题相似
        more = ris(entry(base[2], "N1", suffix=": an update"), entry(base[9], "N2"),  # 和 L9 标题完全一样
                   entry(base[4], "N3", suffix=": an update"), ref("N4", base[2][1] + ": an update"),
                   ref("N5", "Something altogether different about methodology"), ref("N6", base[7][1], authors="Other, Ann"))
        again = ris(entry(base[5], "Z1", suffix=": a meta-analysis"), ref("Z2", base[11][1]), *entries(shelf(2, "Y", seed=22)))
        off, on, new = self.both_ways([{"items": [("first.ris", first)]}, {"items": [("more.ris", more)]},
                                      {"items": [("again.ris", again)]}], incremental=True)
        self.assertSame(off, on, new, covers=2, storing=1)
        for name in ("off", "on"):
            self.assertIsNone(self.stored(self.task_ids[name])[0], f"{name}: nothing is remembered")
        state, rows = self.stored(self.task_ids["new"])
        self.assertIsNotNone(state, "the first import remembers which library titles are similar")
        self.assertEqual(state["digest"], import_title_pairs.rows_digest([dict(zip(("zotero_key", "title", "doi"), row)) for row in rows]))
        # 记下来的正好是库里文献行之间全部相似的对：另起一份全量比一遍来核对。
        library = [Article(zotero_key=row[0], title=row[1], authors="X, Y", year=2020, doi=row[2]) for row in rows]
        truth = dedup_mod.TitleComparisons()
        truth.register(library, "active")
        dedup_mod.find_duplicates(library, compared=truth)
        self.assertEqual({tuple(sorted(pair)) for pair in state["pairs"]},
                         {tuple(sorted((library[i].zotero_key, library[j].zotero_key)))
                          for i in range(len(library)) for j in truth.neighbours(i) if i < j})
        # 第二、三步：库里已有的之间不再比，只比新进的。
        # 第二、三步只比新进的：库里的行一行都不再互相比。比较的对数正好是「新进 × 库里每一行」加「新进 × 新进」。
        # 第二步新进 6 条里有 1 条（N2）和 L9 题名、作者都一样，被认成同一篇文献的另一次出现，不另算一条新进的。
        for step, fresh in ((1, 5), (2, 4)):
            library = len(new[step - 1][0]["tables"]["articles"])
            self.assertEqual(new[step][1]["work"], fresh * library + fresh * fresh,
                             f"step {step + 1}: only the new ones are compared, with every library row and with each other")
            self.assertLess(new[step][1]["work"], on[step][1]["work"])
            self.assertTrue(new[step][0]["inside"]["legacy"][0]["fuzzy"]["fuzzy"] or new[step][0]["inside"]["prepare"][0]["report"]["fuzzy"],
                            "the step really has similar titles to find")

    @incremental
    def test_importing_more_after_the_library_changed_still_writes_what_a_full_run_writes(self) -> None:
        """第一步之后分别动一下库，再导第二批：把一行标成重复（不影响「像不像」，还是只比新进的）；
        改一行的题名、改一行的 DOI、删掉一行（记着的对不准了，这一步照旧全量比）；把记着的删掉
        （相当于上一次没记成）。五种都和开关全关时一样。"""
        # 这份用例会在两步导入之间用 SQL 直接删一行文献行。新格式（激活后两列写空）下那样
        # 会留下「已激活 + 两列空 + 没有文献行」的库，下一次导入补空那一步会报
        # CopiesNotStored。所以本用例的导入照老格式落盘：激活写空的开关在本用例内临时
        # 关掉（三条线一致，断言一条不少）。
        copies_stored = mock.patch.object(runtime_switches, "ACTIVATED_COPIES_NOT_STORED", False)
        copies_stored.start()
        self.addCleanup(copies_stored.stop)
        # 产品里「打开任务时整理任务库」默认是开的：导入一结束就会排一个后台整理作业，
        # 它会把已激活记录的两列真的清掉。本用例比的是「一次完整导入写下什么」，和
        # 整理无关——照上面关 ACTIVATED_COPIES_NOT_STORED 的写法，在本用例里显式
        # 把整理关掉（别的用例不动）。
        compaction_off = mock.patch.object(runtime_switches, "COMPACT_LIBRARY_ON_OPEN", False)
        compaction_off.start()
        self.addCleanup(compaction_off.stop)
        base = shelf(12, "L", seed=23)
        first = ("first.ris", ris(*entries(base), entry(base[5], "LB", suffix=": a review")))
        more = ris(entry(base[2], "N1", suffix=": an update"), entry(base[7], "N2"), ref("N3", base[4][1]),
                   ref("N4", "Something altogether different about methodology"))
        steps = [{"items": [first]}, {"items": [("more.ris", more)]}]
        off, on, new = self.both_ways(steps, incremental=True,
                                      after_step=lambda task_id, index: self.owner_sql(
                                          task_id, "UPDATE articles SET is_duplicate_of=? WHERE zotero_key=?", (base[0][0], base[9][0])))
        self.assertSame(off, on, new, covers=2, storing=1)
        # 库里 13 行：12 行还在筛的、1 行被标成重复的；新进 4 条里有 1 条（N2）和 L7 题名、作者都一样，不另算一条新进的。
        # 只比了「新进 × 还在筛的 12 行」「新进 × 被标成重复的那行」「新进 × 新进」，库里已有的之间一次都不比——
        # 第二遍里被标成重复的那一行第一遍没参加，要靠记下的才不用再比。
        self.assertEqual(new[1][1]["work"], 3 * 12 + 3 * 1 + 3 * 3,
                         "only the new ones are compared, with every library row and with each other")
        self.assertLess(new[1][1]["work"], on[1][1]["work"], "rows marked as duplicates do not make it start over")
        off, on, new = self.both_ways(steps, incremental=True,
                                      after_step=lambda task_id, index: self.owner_sql(
                                          task_id, "UPDATE articles SET title=? WHERE zotero_key=?",
                                          ("Something altogether different about methodology", base[5][0])))
        self.assertSame(off, on, new, covers=2, storing=1)
        self.assertEqual(new[1][1]["work"], on[1][1]["work"], "an edited row makes it match everything again")
        off, on, new = self.both_ways(steps, incremental=True,
                                      after_step=lambda task_id, index: self.owner_sql(
                                          task_id, "UPDATE articles SET doi=? WHERE zotero_key=?", ("10.9/edited", base[11][0])))
        self.assertSame(off, on, new, covers=2, storing=1)
        self.assertEqual(new[1][1]["work"], on[1][1]["work"], "an edited DOI makes it match everything again")
        off, on, new = self.both_ways(steps, incremental=True,
                                      after_step=lambda task_id, index: self.owner_sql(
                                          task_id, "DELETE FROM articles WHERE zotero_key=?", (base[11][0],)))
        self.assertSame(off, on, new, covers=2, storing=1)
        self.assertEqual(new[1][1]["work"], on[1][1]["work"], "a deleted row makes it match everything again")
        off, on, new = self.both_ways(steps, incremental=True,
                                      after_step=lambda task_id, index: self.owner_sql(
                                          task_id, "DELETE FROM meta WHERE key=?", (import_title_pairs.KEY,)))
        self.assertSame(off, on, new, covers=2, storing=1)
        self.assertEqual(new[1][1]["work"], on[1][1]["work"], "nothing remembered: it matches everything again")

    @incremental
    def test_importing_more_after_the_candidate_list_was_cut_off(self) -> None:
        """上一次导入的候选清单被截断了（相似对到了上限）：记下来的仍是库里文献行之间全部相似的对，
        所以下一次照旧只比新进的，候选清单截在同一个地方，和开关全关时一样。"""
        base = shelf(8, "L", seed=24)
        first = ris(*entries(base), *[entry(base[index], f"P{index}", suffix=": a review") for index in range(4)])
        more = ris(entry(base[5], "Q1", suffix=": an update"), entry(base[1], "Q2", suffix=": an update"),
                   ref("Q3", "Something altogether different about methodology"))
        kept = {}

        def after_first(task_id, index):
            if index == 0 and task_id == self.task_ids.get("new"):
                kept["state"] = self.stored(task_id)[0]
        off, on, new = self.both_ways([{"items": [("first.ris", first)]}, {"items": [("more.ris", more)]}], incremental=True,
                                      after_step=after_first, also=lambda: mock.patch.object(dedup_mod, "FUZZY_PAIR_LIMIT", 3))
        self.assertSame(off, on, new, covers=2, storing=1)
        for step in (0, 1):
            self.assertIn("上限", off[step][0]["answer"]["note"], f"step {step}: the candidate list is cut off")
        self.assertEqual(len(off[1][0]["inside"]["prepare"][0]["report"]["fuzzy"]), 3)
        self.assertEqual(len(kept["state"]["pairs"]), 4,
                         "what is remembered is every similar pair, not only the ones the cut-off list reports")
        self.assertLess(new[1][1]["work"], on[1][1]["work"], "the library is still not matched with itself again")

    @incremental
    def test_an_import_that_died_after_remembering_leaves_the_task_as_it_was(self) -> None:
        """写库的事务里、相似对刚记完的时候进程断了：文献行和记着的一起回滚（同一个事务）。接着再做一次，
        用的还是断掉之前记下的那一份，结果和一次做成的、和开关全关时都一样。导入历史里会多一条没做完的，
        所以历史不比。"""
        base = shelf(10, "L", seed=25)
        first = ("first.ris", ris(*entries(base), entry(base[3], "LB", suffix=": a review")))
        more = [("more.ris", ris(entry(base[5], "N1", suffix=": an update"),
                                 ref("N2", "Something altogether different about methodology")))]
        off, on, new = self.both_ways([{"items": [first]}, {"items": more}], incremental=True)
        self.assertSame(off, on, new, covers=2, storing=1)
        task_id = self.task()
        real, seen = import_title_pairs.keep, {}

        def dying(conn, shared, *lists):
            real(conn, shared, *lists)
            seen["in the transaction"] = conn.execute("SELECT value FROM meta WHERE key = ?", (import_title_pairs.KEY,)).fetchone()[0]
            raise RuntimeError("the process died right after remembering")

        def one_step(items):
            with self.lock:
                self.seen = {"prepare": [], "title_groups": [], "legacy": [], "legacy_find": []}
                self.counters = {"covers": 0, "work": 0}
            answer = self.sync(task_id, items)
            taken = self.snapshot(task_id)
            taken["answer"] = plain(answer)
            return taken, dict(self.counters)

        with mock.patch.multiple(runtime_switches, IMPORT_DEDUP_ONCE=True, IMPORT_DEDUP_NEW_ONLY=True):
            self.sync(task_id, [first])
            before = self.snapshot(task_id)["tables"], self.stored(task_id)
            with mock.patch.object(import_title_pairs, "keep", new=dying):
                try:
                    answer = self.upload(task_id, more)
                except RuntimeError:  # 服务器把异常直接抛给测试客户端的情况
                    answer = None
            self.assertTrue(answer is None or answer.status_code != 200, "the interrupted import does not report success")
            self.assertIsNotNone(seen["in the transaction"], "the similar pairs were written before the process died")
            self.assertNotEqual(json.loads(seen["in the transaction"]), before[1][0],
                                "and written afresh: the second import changes the library")
            self.assertEqual((self.snapshot(task_id)["tables"], self.stored(task_id)), before,
                             "the rows and what was remembered roll back together")
            again, work = one_step(more)
        for part in ("inside", "tables", "answer"):
            self.assertEqual(canonical(again[part]), canonical(new[1][0][part]), f"{part}: like an import that went through")
            self.assertEqual(canonical(again[part]), canonical(off[1][0][part]), f"{part}: like the switch off")
        self.assertEqual(work, new[1][1], "it compares only the new ones, as an import that went through does")

    @once
    def test_breaking_the_shared_comparison_makes_its_check_go_red(self) -> None:
        """把共用的一份比较改坏（见 BREAKAGES），对上来的那条检查必须变红。"""
        red = {}
        for label, owner, name, old, new, check in BREAKAGES:
            with self.subTest(label):
                check, before = check_named(check), self.real.get((owner, name), getattr(owner, name))
                try:
                    with rewritten(before, old, new):
                        # 要的是那条检查自己断言不成立；别的异常不算（多半是检查没搭对）。
                        with self.assertRaises(AssertionError, msg=f"nothing noticed: {label}") as caught:
                            check(self)
                finally:
                    # 改坏的那一处可能把「出作用域就丢」弄丢了：别让它连累后面的用例。
                    dedup_mod._title_memo.titles = None
                self.assertIs(self.real.get((owner, name), getattr(owner, name)), before,
                              "the function object must be put back")
                red[label] = f"AssertionError: {str(caught.exception)[:200]}"
        if os.environ.get("RF_DEDUP_ONCE_DUMP"):
            self.dump_text("breakages.json", json.dumps(red, indent=1, ensure_ascii=False))
