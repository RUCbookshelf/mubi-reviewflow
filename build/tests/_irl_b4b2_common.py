# -*- coding: utf-8 -*-
"""B4b-2 共用测试辅助（夹具配方沿用既有 irl 套件：B4a 对账 / B1 身份 /
B2 团队更正 / B3a 研究关系）。

只被 B4b-2 的三个测试文件在设置好 ``COBOOKSHELF_DATA_DIR`` 之后导入；
本模块自身不建数据目录、不改环境、不产生用例。
"""
from __future__ import annotations

import gc
import importlib
import inspect
import json
import os
import sqlite3
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from custom_backend import auth as auth_mod
from custom_backend import main as main_mod
from coscreen import db as db_mod
from coscreen import review_analysis as analysis
from coscreen import review_workflow as workflow
from coscreen import tasks as tasks_mod

#: 共同计数基准夹具（B4b-2 任务书 §2.1：A 库 3 行 + B 库 2 行 + 其他来源 1 行）。
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "irl_common_counts"

_TEAM_UPSERT_LIBRARY = (
    "INSERT INTO team_vote_revision_meta (singleton, format_version,"
    " library_id, seeded_stage1, seeded_stage2, advances)"
    " VALUES (1, 2, ?, 0, 0, 0) ON CONFLICT(singleton) DO UPDATE SET"
    " library_id=excluded.library_id")
_TEAM_LATCH = "UPDATE workflow_state SET team_latched=1 WHERE singleton=1"


def ris(kind: str, title: str, key: str, *, doi: str = "",
        journal: str = "Journal of Synthetic Reports",
        authors: str = "Tanner, Mei", year: str = "2024") -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}",
             f"PY  - {year}", f"JO  - {journal}", f"ID  - {key}"]
    if doi:
        lines.append(f"DO  - {doi}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


class Base(unittest.TestCase):
    """真实 TestClient + 真实 SQLite 的共用底座（单人任务；团队配方见下）。"""

    _SHARED = {}

    @classmethod
    def setUpClass(cls):
        if 'client' not in Base._SHARED:
            client = TestClient(main_mod.app)
            client.__enter__()
            name = "b4b2-" + uuid.uuid4().hex[:6]
            user = auth_mod.create_user(name, "B4b2-Cross-Stage-2026")
            Base._SHARED['client'] = client
            Base._SHARED['user'] = {"user_id": user["id"],
                                    "username": user["username"]}
            Base._SHARED['headers'] = {
                "Authorization": "Bearer " + auth_mod.create_access_token(
                    user["id"], user["username"])}
        cls.client = Base._SHARED['client']
        cls.user = Base._SHARED['user']
        cls.headers = Base._SHARED['headers']

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    # -- 单人任务夹具 -----------------------------------------------------
    def new_task(self, name: str):
        response = self.client.post("/api/tasks", headers=self.headers,
                                    json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        db = Path(info.dir) / (
            tasks_mod.slugify_screener(self.user["username"]) + ".db")
        db_mod.init_db(db)
        return task_id, f"/api/tasks/{task_id}", db

    def upload(self, base: str, name: str, payload: bytes, **data) -> dict:
        response = self.client.post(base + "/import", headers=self.headers,
                                    files={"file": (name, payload, "text/plain")},
                                    data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def import_ris(self, base: str, name: str, entries) -> dict:
        """一次上传一个 RIS；``entries`` = [(kind, title, key, doi)]。"""
        payload = "".join(ris(kind, title, key, doi=doi).decode("utf-8")
                          for kind, title, key, doi in entries)
        return self.upload(base, name, payload.encode("utf-8"))

    def fixture_payload(self, filename: str) -> bytes:
        return (FIXTURE_DIR / filename).read_bytes()

    def source_id_of(self, base: str, filename: str) -> str:
        body = self.client.get(base + "/workflow-settings",
                               headers=self.headers).json()
        for source in body["sources"]:
            if source["name"] == filename:
                return source["id"]
        raise AssertionError("source not found for %r" % filename)

    def set_source_type(self, base: str, filename: str, source_type: str) -> None:
        source_id = self.source_id_of(base, filename)
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.put(base + "/sources/" + source_id,
                                   headers=self.headers,
                                   json={"name": filename, "active": True,
                                         "source_type": source_type,
                                         "expected_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    def decide(self, base: str, key: str, decision: str,
               stage: str = "screen") -> None:
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.client.get(base + "/workflow-settings",
                                  headers=self.headers).json()["version"]
        response = self.client.post(base + route, headers=self.headers,
                                    json={"zotero_key": key, "decision": decision,
                                          "reason": "", "notes": "", "tags": None,
                                          "expected_policy_version": version})
        self.assertEqual(response.status_code, 200, response.text)

    # -- 更正命令 ---------------------------------------------------------
    def preview(self, base: str, command: dict):
        return self.client.post(base + "/review-corrections/preview",
                                headers=self.headers, json=command)

    def commit(self, base: str, preview_body: dict, key: str):
        return self.client.post(
            base + "/review-corrections/commit",
            headers={**self.headers, "Idempotency-Key": key},
            json={"preview_id": preview_body["preview_id"],
                  "context_version": preview_body["context_version"]})

    def command(self, base: str, command: dict, key: str):
        """预览 + 提交的**原始响应**；返回 ``(preview_response, receipt_response)``。

        只做 HTTP 调用，**不在本函数断言**（复审 R1 建议 2）：``200`` 与
        ``can_commit`` 的判断由调用点（各用例或 :meth:`require_command`）做，
        失败信息带调用处定位（见 :meth:`_call_site`）。
        """
        preview = self.preview(base, command)
        if preview.status_code != 200:
            return preview, None
        receipt = self.commit(base, preview.json(), key)
        return preview, receipt

    def _call_site(self) -> str:
        """失败的**调用处**（跳过本辅助模块自身的帧），用于断言消息定位。"""
        for entry in inspect.stack()[1:]:
            name = os.path.basename(entry.filename)
            if name != "_irl_b4b2_common.py":
                return "%s:%d in %s" % (name, entry.lineno, entry.function)
        return "<unknown>"

    def require_command(self, base: str, command: dict, key: str):
        """``command`` + 200/can_commit 断言；返回 ``(preview, receipt)`` JSON。

        断言消息带调用处（``_call_site``）与原始响应体，失败能直接定位到
        用例的那一行，而不是落在辅助模块里。
        """
        where = self._call_site()
        body, receipt = self.command(base, command, key)
        self.assertEqual(body.status_code, 200,
                         "%s: 预览失败 %s" % (where, body.text))
        preview = body.json()
        self.assertTrue(preview["can_commit"],
                        "%s: 预览不可提交 %s" % (where, preview))
        self.assertIsNotNone(receipt, "%s: 预览未通过，提交未发出" % where)
        self.assertEqual(receipt.status_code, 200,
                         "%s: 提交失败 %s" % (where, receipt.text))
        return preview, receipt.json()

    def set_retrieval(self, base: str, report_id: str, status: str, key: str,
                      evidence: str = "synthetic") -> None:
        self.require_command(base, {"kind": "set_retrieval",
                                    "scope": {"report_id": report_id},
                                    "options": {"status": status,
                                                "attempt_date": None,
                                                "evidence": evidence}}, key)

    def set_disposition(self, base: str, report_id: str, status: str, key: str,
                        **extra) -> dict:
        options = {"status": status}
        options.update(extra)
        _, receipt = self.require_command(
            base, {"kind": "set_report_disposition",
                   "scope": {"report_id": report_id},
                   "options": options}, key)
        return receipt

    def link_study(self, base: str, label: str, report_ids, key: str,
                   study_id: str | None = None, role: str = "primary") -> str:
        """经 edit_study_links 建研究/挂报告；返回研究 id。"""
        scope = {"study_id": study_id} if study_id else {"new_study_label": label}
        _, receipt = self.require_command(base, {
            "kind": "edit_study_links", "scope": scope,
            "options": {"add": [{"report_id": report_id, "role": role,
                                 "locator": ""} for report_id in report_ids]}}, key)
        if study_id:
            return study_id
        created = receipt.get("created_study_ids") or receipt.get("created_studies")
        self.assertTrue(created, receipt)
        return created[0]

    def unlink_report(self, base: str, study_id: str, report_id: str, key: str) -> None:
        self.require_command(base, {
            "kind": "edit_study_links", "scope": {"study_id": study_id},
            "options": {"remove": [{"report_id": report_id}]}}, key)

    # -- 读端点 -----------------------------------------------------------
    def metrics(self, base: str, **params) -> dict:
        response = self.client.get(base + "/prisma-metrics", headers=self.headers,
                                   params=params or None)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def cells(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell for cell in payload["cells"]}

    def cell_ids(self, base: str, cell_id: str) -> set:
        """GET prisma-metrics 的格不带 items——id 集合一律走记录端点。"""
        response = self.client.get(
            base + "/prisma-metrics/records", headers=self.headers,
            params={"cell_id": cell_id, "limit": 100})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["next_cursor"], cell_id)
        return {item["object_id"] for item in body["items"]}

    def context_version(self, base: str) -> str:
        return self.client.get(base + "/review-corrections/capabilities",
                               headers=self.headers).json()["context_version"]

    def files(self, base: str) -> list[dict]:
        batches = self.client.get(base + "/import-batches",
                                  headers=self.headers).json()["batches"]
        out = []
        for batch in batches:
            body = self.client.get(f"{base}/import-batches/{batch['id']}",
                                   headers=self.headers).json()
            out.extend({'batch_id': batch['id'], **item} for item in body["files"])
        return out

    def all_occurrences(self, base: str) -> list[dict]:
        rows = []
        for item in self.files(base):
            response = self.client.get(
                f"{base}/import-batches/{item['batch_id']}/occurrences?limit=100",
                headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            rows.extend(response.json()["items"])
        return rows

    def occurrences_of_title(self, base: str, title: str) -> list[dict]:
        return [row for row in self.all_occurrences(base)
                if row.get("title") == title]

    def article_keys(self, base: str) -> set:
        response = self.client.get(base + "/articles", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return {a["zotero_key"] for a in response.json()["articles"]}

    def catalogue(self, base: str, include_archived: bool = False) -> dict:
        query = "/report-evidence?catalogue=true"
        if include_archived:
            query += "&include_archived=true"
        response = self.client.get(base + query, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return {item["zotero_key"]: item
                for item in response.json()["reports"]}

    def studies(self, base: str, include_archived: bool = False) -> list[dict]:
        query = "/analysis/studies"
        if include_archived:
            query += "?include_archived=true"
        response = self.client.get(base + query, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["studies"]

    def db_rows(self, db, sql: str, params=()) -> list[dict]:
        with closing(sqlite3.connect(str(db))) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    # -- 团队任务配方（P16/P19：真实成员库、真实 source 登记、真实 HTTP） --
    def team_task(self, name: str, *, reports=("T1", "T2"),
                  member_name: str = "b4b2m"):
        """真实建队并返回团队任务的句柄。

        造数分工（复审 R1 建议 1 要求写明，避免后来者误读）：
        * ``_TEAM_UPSERT_LIBRARY`` / ``_TEAM_LATCH`` 是**预置团队元数据**
          （库身份行、属主锁存），与 ``test_irl_prisma_reconcile.py``、
          ``test_irl_corrections_team.py`` 既有夹具同款，不是业务数据；
        * 下面「把属主库的规范键同步进成员库」那一段写的是**同步键**
          （``articles.zotero_key``），不是造业务数据——产品的键控写发现按
          注册库找键，成员库没有这些键时成员写决定会被判为未知报告。真实
          导入路径（成员自己导入）由既有套件覆盖；这里只对齐键面。
        """
        collab = importlib.import_module("coscreen.task_collaboration")
        tf = importlib.import_module("coscreen.team_terminal_facts")
        tr = importlib.import_module("coscreen.team_terminal_registry")
        receipts = importlib.import_module("coscreen.team_flow_receipts")
        tsl = importlib.import_module("custom_backend.team_source_lifecycle")
        coding_evidence = importlib.import_module("coscreen.coding_evidence")

        response = self.client.post(
            "/api/tasks", headers=self.headers,
            json={"name": name + "-" + uuid.uuid4().hex[:6]})
        self.assertEqual(response.status_code, 201, response.text)
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        task_dir = Path(info.dir)
        owner = self.user
        member = auth_mod.create_user(member_name + "-" + uuid.uuid4().hex[:5],
                                      "B4b2-Member-2026")
        member_info = {"user_id": member["id"], "username": member["username"]}
        collab_path = collab.shared_store_path(task_dir)
        if not collab_path.is_file():
            collab.initialize_task_store(
                task_dir, task_id=task_id, owner_user_id=owner["user_id"],
                owner_username=owner["username"])
        collab.set_business_role(collab_path, actor_user_id=owner["user_id"],
                                 user_id=owner["user_id"],
                                 business_role="reconciler", task_id=task_id)
        # reconciler 属主按「参与开关」放行筛选写入（裁决/管理面用）
        collab.set_member_screening(collab_path,
                                    actor_user_id=owner["user_id"],
                                    user_id=owner["user_id"], enabled=True,
                                    task_id=task_id)
        collab.grant_role(collab_path, actor_user_id=owner["user_id"],
                          user_id=member_info["user_id"], role="coder",
                          task_id=task_id)
        collab.set_business_role(collab_path, actor_user_id=owner["user_id"],
                                 user_id=member_info["user_id"],
                                 business_role="coder", task_id=task_id)
        slug = tasks_mod.slugify_screener
        owner_db = task_dir / (slug(owner["username"]) + ".db")
        member_db = task_dir / (slug(member_info["username"]) + ".db")
        db_mod.init_db(owner_db)
        workflow.migrate(owner_db)
        tf.prepare_team_terminal_facts(owner_db)
        receipts.prepare_team_flow_receipts(owner_db)
        with closing(sqlite3.connect(str(owner_db), timeout=15)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(_TEAM_UPSERT_LIBRARY, ("%032x" % owner["user_id"],))
            conn.execute(_TEAM_LATCH)
        coding_evidence.ensure_fields(owner_db)
        db_mod.init_db(member_db)
        workflow.migrate(member_db)
        tf.prepare_team_terminal_facts(member_db)
        receipts.prepare_team_flow_receipts(member_db)
        with closing(sqlite3.connect(str(member_db), timeout=15)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            # 成员库的 library 身份是成员自己的 uid（键控写发现按库找键）
            conn.execute(_TEAM_UPSERT_LIBRARY,
                         ("%032x" % member_info["user_id"],))
        coding_evidence.ensure_fields(member_db)
        tr.prepare_team_terminal_registry(collab_path)
        with closing(sqlite3.connect(str(collab_path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        tf.prepare_team_terminal_facts(collab_path)
        library = "%032x" % member_info["user_id"]
        token = tsl.make_source_identity(
            task_dir=task_dir, source_path=member_db,
            source_user_id=member_info["user_id"], source_library_id=library)
        writer = sqlite3.connect(str(collab_path), timeout=15)
        writer.row_factory = sqlite3.Row
        try:
            writer.execute("BEGIN IMMEDIATE")
            tr.register_source_on(
                writer, task_instance_id=row["task_instance_id"],
                source_user_id=member_info["user_id"],
                source_library_id=library, source_path_identity=token,
                registration_id="reg-b4b2-" + member_info["username"])
            writer.commit()
        finally:
            writer.close()
        base = f"/api/tasks/{task_id}"
        member_headers = {
            "Authorization": "Bearer " + auth_mod.create_access_token(
                member_info["user_id"], member_info["username"])}
        if reports:
            entries = [("JOUR", "Team synthetic " + key, key,
                        "10.6/" + key.lower()) for key in reports]
            self.import_ris(base, "team.ris", entries)
            self.set_source_type(base, "team.ris", "database")
            # 同步键（不是造业务数据）：键控写发现按「注册库找键」——把属主
            # 库的规范键对到成员库的 articles 键面，成员写决定才认得出报告。
            with closing(sqlite3.connect(str(owner_db))) as conn:
                rows = conn.execute(
                    "SELECT zotero_key,title FROM articles "
                    "WHERE is_duplicate_of IS NULL ORDER BY import_order").fetchall()
            with closing(sqlite3.connect(str(member_db))) as conn, conn:
                for index, (key, title) in enumerate(rows):
                    conn.execute(
                        "INSERT OR IGNORE INTO articles(zotero_key,title,"
                        "is_duplicate_of,import_order) VALUES(?,?,NULL,?)",
                        (key, title, index))
        return {"task_id": task_id, "base": base, "owner_db": owner_db,
                "member_db": member_db, "member": member_info,
                "member_headers": member_headers}
