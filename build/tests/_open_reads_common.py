# -*- coding: utf-8 -*-
"""打开任务时几个读取接口共用的合成任务。

只被「打开任务不再随文献库变慢」的测试文件在设置好 ``COBOOKSHELF_DATA_DIR`` 之后导入；
本模块自身不建数据目录、不改环境、不产生用例。

搭任务全部走真实接口（注册账号、新建任务、导入、保存、暂时跳过、记全文未获取、归档）。
个人任务里有：两个来源（复筛阶段只收第一个来源）、标题复核未结的一组、判定为重复的一条、
已归档的报告、暂时跳过的一条、全文记为未获取的一条、没有标题的一条，以及一部分决定。
团队任务有负责人和一位筛选员，两个人都投过票。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from coscreen import db as db_mod
from coscreen import tasks as tasks_mod
from custom_backend import auth as auth_mod
from custom_backend import main as main_mod

PASSWORD = "Open-Reads-2026"

#: 第一个来源里的报告：(键, 标题, DOI)。没有标题的那条标题给 None。
FIRST = (
    ("S1", "Aspirin after knee replacement improves mobility in adults", "10.1/s1"),
    ("S2", "Coffee consumption and liver fibrosis in cohort studies", "10.1/s2"),
    ("S3", "Text-message reminders for hypertension control", "10.1/s3"),
    ("S4", "Yoga for chronic low back pain in office workers", "10.1/s4"),
    ("T1", "Urban green space and childhood asthma exacerbations", "10.1/t1"),
    ("T2", "Urban green space and childhood asthma exacerbations", "10.1/t2"),
    ("U1", "Metformin in non-diabetic adults with fatty liver disease", "10.1/u1"),
    ("U2", "Metformin in non-diabetic adults with fatty liver disease", "10.1/u2"),
    ("L1", None, "10.1/l1"),
)
SECOND = (
    ("B1", "Peer support for first-episode psychosis: a cohort analysis", "10.1/b1"),
    ("B2", "Surgical versus conservative care for rotator cuff tears", "10.1/b2"),
    ("B3", "Vitamin D supplementation during pregnancy and offspring wheeze", "10.1/b3"),
)
SINGLE = (("N1", "Sleep quality among shift nurses: a cross-sectional survey", "10.1/n1"),)
#: 后来再导入的文献：一篇，以及十篇备用的（题目互不相同，也不像搭任务用的那些）。
LATER = (("X1", "Machine learning triage of chest radiographs in emergency departments", "10.1/x1"),)
LATER_TITLES = (
    "Machine learning triage of chest radiographs in emergency departments",
    "Coaching programs for first-generation college students",
    "Urban farming and food security in mid-sized cities",
    "Remote monitoring of patients after cardiac surgery",
    "School meal programs and pupil attention in classrooms",
    "Bike lanes and commuter safety in dense cities",
    "Housing vouchers and child health outcomes",
    "Peer mentoring for new hires in hospitals",
    "Citizen science projects in coastal monitoring",
    "Language immersion and executive function in children",
)
TEAM = tuple((f"K{index}", title, f"10.1/k{index}") for index, title in enumerate((
    "Community health worker visits and infant vaccination coverage",
    "Telemedicine follow-up after heart failure admission",
    "Mindfulness training for burnout in resident physicians",
    "Antibiotic stewardship in primary care clinics",
    "High-intensity interval training in adolescents with obesity",
    "Green prescribing for isolation in older adults",
), start=1)) + (
    ("P1", "Falls prevention exercises for older adults at home", "10.1/p1"),
    ("P2", "Falls prevention exercises for older adults at home", "10.1/p2"),
)


def ris(records) -> bytes:
    lines = []
    for key, title, doi in records:
        lines += ["TY  - JOUR", f"ID  - {key}"]
        if title:
            lines.append(f"TI  - {title}")
        lines += ["AU  - Open, Author", "PY  - 2024", "JO  - Journal of Open Reads",
                  f"DO  - {doi}", "ER  - ", ""]
    return ("\n".join(lines)).encode("utf-8")


class Actor:
    def __init__(self, user):
        self.user_id = user["id"]
        self.username = user["username"]
        self.token = auth_mod.create_access_token(user["id"], user["username"])
        self.headers = {"Authorization": "Bearer " + self.token}


class Builder:
    """页面上的动作，一个方法一个。"""

    def __init__(self, client):
        self.client = client

    def actor(self, label):
        return Actor(auth_mod.create_user(f"openreads{label}{uuid.uuid4().hex[:6]}", PASSWORD))

    def call(self, who, method, path, *, json_body=None, files=None, params=None, extra=None):
        return self.client.request(method, path, json=json_body, files=files, params=params,
                                   headers={**who.headers, **(extra or {})})

    def new_task(self, owner, label):
        response = self.call(owner, "POST", "/api/tasks", json_body={"name": f"openreads-{label}-{uuid.uuid4().hex[:6]}"})
        assert response.status_code == 201, response.text
        task_id = response.json()["task_id"]
        info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
        library = Path(info.dir) / f"{tasks_mod.slugify_screener(owner.username)}.db"
        db_mod.init_db(library)
        return task_id, f"/api/tasks/{task_id}", library

    def import_reports(self, who, base, name, records):
        """导入一个文件；返回它登记成的来源的编号。"""
        response = self.call(who, "POST", base + "/import",
                             files={"file": (name, ris(records), "text/plain")})
        assert response.status_code == 200, response.text
        settings = self.settings(who, base)
        source = next(item for item in settings["sources"] if item["name"] == name)
        response = self.call(who, "PUT", base + f"/sources/{source['id']}",
                             json_body={"name": name, "active": True, "source_type": "database",
                                        "expected_version": settings["version"]})
        assert response.status_code == 200, response.text
        return source["id"]

    def settings(self, who, base):
        response = self.call(who, "GET", base + "/workflow-settings")
        assert response.status_code == 200, response.text
        return response.json()

    def save_stages(self, who, base, change):
        """改阶段的设置；``change(stages)`` 改，不改就原样再存一次。"""
        settings = self.settings(who, base)
        stages = {name: {"mode": value["mode"], "source_ids": value["source_ids"]}
                  for name, value in settings["stages"].items()}
        change(stages)
        response = self.call(who, "PUT", base + "/workflow-settings",
                             json_body={"expected_version": settings["version"], "stages": stages,
                                        "evidence_required_field_ids": settings["evidence_required_field_ids"]})
        assert response.status_code == 200, response.text

    def decide(self, who, base, key, decision, stage="screen", reason=""):
        policy = self.settings(who, base)["version"]
        route = "decisions" if stage == "screen" else "stage2/decisions"
        return self.call(who, "POST", f"{base}/{route}",
                         json_body={"zotero_key": key, "decision": decision,
                                    "reason": reason or ("Not relevant" if decision == "exclude" else ""),
                                    "notes": "", "tags": None, "expected_policy_version": policy})

    def skip(self, who, base, key, stage="screen"):
        return self.call(who, "POST", f"{base}/work-queue/{stage}/skip", json_body={"zotero_key": key})

    def correct(self, who, base, command, tag):
        """一条更正命令：先预览，再提交。返回提交那一下的回答。"""
        preview = self.call(who, "POST", base + "/review-corrections/preview", json_body=command)
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["can_commit"], body
        return self.call(who, "POST", base + "/review-corrections/commit",
                         json_body={"preview_id": body["preview_id"], "context_version": body["context_version"]},
                         extra={"Idempotency-Key": f"openreads-{tag}-{uuid.uuid4().hex}"})

    def set_retrieval(self, who, base, key):
        response = self.correct(who, base, {"kind": "set_retrieval", "scope": {"report_id": key},
                                            "options": {"status": "not_retrieved", "attempt_date": None,
                                                        "evidence": "synthetic"}}, "retrieval")
        assert response.status_code == 200, response.text

    def file_of(self, who, base, report_id):
        """一篇报告所在的导入文件的编号。"""
        batches = self.call(who, "GET", base + "/import-batches").json()["batches"]
        for batch in batches:
            body = self.call(who, "GET", f"{base}/import-batches/{batch['id']}").json()
            for item in body["files"]:
                found = self.call(who, "GET",
                                  f"{base}/import-batches/{batch['id']}/occurrences",
                                  params={"file_id": item["file_id"], "limit": 50}).json()["items"]
                if any(row.get("report_id") == report_id for row in found):
                    return item["file_id"]
        raise AssertionError(f"no import file holds {report_id}")

    def archive(self, who, base, report_id):
        """撤回这篇报告所在的来源并把它归档；返回这次操作的编号。"""
        response = self.correct(who, base, {
            "kind": "withdraw", "scope": {"file_ids": [self.file_of(who, base, report_id)]},
            "options": {"count_disposition": "import_error_outside_scope",
                        "report_resolutions": [{"report_id": report_id,
                                                "action": "archive_with_history", "basis": "outside scope"}]}},
                                "archive")
        assert response.status_code == 200, response.text
        return response.json()["operation_id"]

    def restore(self, who, base, operation_id):
        response = self.correct(who, base, {"kind": "restore", "scope": {"operation_id": operation_id},
                                            "options": {}}, "restore")
        assert response.status_code == 200, response.text

    def review_of(self, library, key):
        """只读取证：``key`` 所在的标题复核的编号。"""
        with closing(sqlite3.connect(library.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            return conn.execute("SELECT review_id FROM title_duplicate_members WHERE zotero_key=?", (key,)).fetchone()[0]

    def settle_title_review(self, who, base, review_id, decision, keeper=""):
        response = self.call(who, "POST", base + f"/title-duplicate-reviews/{review_id}",
                             json_body={"decision": decision, "keeper_key": keeper})
        assert response.status_code == 200, response.text

    def invite(self, owner, base, member, *, role="coder", business="coder", owner_business=None):
        response = self.call(owner, "POST", base + "/collaboration/invite",
                             json_body={"username": member.username, "role": role})
        assert response.status_code == 201, response.text
        if owner_business is not None:
            response = self.call(owner, "PUT", base + f"/collaboration/business-role/{owner.user_id}",
                                 json_body={"business_role": owner_business})
            assert response.status_code == 200, response.text
        response = self.call(owner, "PUT", base + f"/collaboration/business-role/{member.user_id}",
                             json_body={"business_role": business})
        assert response.status_code == 200, response.text

    def open(self, who, task_id):
        """打开任务：先刷新任务列表，再看团队面板。"""
        listed = self.call(who, "GET", "/api/tasks", params={"include_archived": "true"})
        assert listed.status_code == 200, listed.text
        response = self.call(who, "GET", f"/api/tasks/{task_id}/team-progress")
        assert response.status_code == 200, response.text


class PersonalTask:
    """搭好的个人任务。"""

    def __init__(self, builder, label="personal"):
        self.builder = builder
        self.owner = builder.actor(label + "owner")
        self.task_id, self.base, self.library = builder.new_task(self.owner, label)
        self.source_a = builder.import_reports(self.owner, self.base, "first.ris", FIRST)
        self.source_b = builder.import_reports(self.owner, self.base, "second.ris", SECOND)
        builder.import_reports(self.owner, self.base, "single.ris", SINGLE)
        # U2 是 U1 的重复；T1、T2 的标题复核留着不结。
        builder.settle_title_review(self.owner, self.base, builder.review_of(self.library, "U2"),
                                    "duplicate", keeper="U1")
        for key, decision in (("S1", "include"), ("S2", "exclude"), ("S3", "include"), ("U1", "exclude"),
                              ("L1", "exclude"), ("B1", "include"), ("B2", "exclude")):
            response = builder.decide(self.owner, self.base, key, decision)
            assert response.status_code == 200, (key, response.text)
        response = builder.decide(self.owner, self.base, "S3", "include", stage="fulltext")
        assert response.status_code == 200, response.text
        assert builder.skip(self.owner, self.base, "S4").status_code == 200
        builder.set_retrieval(self.owner, self.base, "S1")
        self.archived_operation = builder.archive(self.owner, self.base, "N1")
        builder.save_stages(self.owner, self.base, lambda stages: stages["fulltext"].update(
            mode="selected", source_ids=[self.source_a]))


class TeamTask:
    """搭好的团队任务：负责人和一位筛选员，两个人都在 K1、K2、K3 上投过票。"""

    def __init__(self, builder):
        self.builder = builder
        self.owner = builder.actor("teamowner")
        self.member = builder.actor("teammember")
        self.task_id, self.base, self.library = builder.new_task(self.owner, "team")
        builder.import_reports(self.owner, self.base, "team.ris", TEAM)
        builder.open(self.owner, self.task_id)
        builder.invite(self.owner, self.base, self.member, owner_business="coder")
        builder.open(self.member, self.task_id)
        self.votes = {"K1": "include", "K2": "include", "K3": "exclude"}
        for key, decision in self.votes.items():
            for who in (self.owner, self.member):
                response = builder.decide(who, self.base, key, decision)
                assert response.status_code == 200, (who.username, key, response.text)
        for who in (self.owner, self.member):
            response = builder.decide(who, self.base, "K2", "include", stage="fulltext")
            assert response.status_code == 200, (who.username, response.text)
        response = builder.decide(self.owner, self.base, "K4", "include")
        assert response.status_code == 200, response.text


def filter_body(**extra):
    return {"source_id": None, "order": "import",
            "query": {"positive": [], "negative": [], "text": ""}, "filters": {},
            "facet_query": {}, "page_size": 60, **extra}


def reads(source_id=None, *, counts=False):
    """量过的那几个读取接口：{名字: (方法, 路径, 请求体)}。``counts`` 加上只取计数的看法。"""
    out = {f"queue {stage}": ("GET", f"/work-queue/{stage}", None) for stage in ("screen", "fulltext", "coding")}
    if counts:
        out.update({f"counts {stage}": ("GET", f"/work-queue/{stage}?view=counts", None)
                    for stage in ("screen", "fulltext", "coding")})
    out["queue screen random"] = ("GET", "/work-queue/screen?order=random", None)
    if source_id:
        out["queue screen one source"] = ("GET", f"/work-queue/screen?source_id={source_id}", None)
    out["overview"] = ("GET", "/workspace-overview", None)
    out["decisions screen"] = ("GET", "/decisions", None)
    out["decisions fulltext"] = ("GET", "/stage2/decisions", None)
    out["progress"] = ("GET", "/progress", None)
    out["list screen"] = ("POST", "/work-queue/screen/filter", filter_body())
    out["list fulltext"] = ("POST", "/work-queue/fulltext/filter", filter_body())
    out["list screen text"] = ("POST", "/work-queue/screen/filter",
                               filter_body(query={"positive": [], "negative": [], "text": "for"}))
    if source_id:
        out["list screen one source"] = ("POST", "/work-queue/screen/filter", filter_body(source_id=source_id))
    out["fulltext worklist"] = ("POST", "/fulltext-worklist/query", filter_body())
    return out


def answer(client, who, base, read):
    """一次读取的原样回答 (状态码, 回答的字节)。工作区概览带着回答的时刻，比较前去掉它。"""
    method, path, payload = read
    response = client.request(method, base + path, json=payload, headers=who.headers)
    content = response.content
    if path == "/workspace-overview" and response.status_code == 200:
        parsed = response.json()
        parsed.pop("as_of", None)
        content = json.dumps(parsed, sort_keys=True).encode("utf-8")
    return response.status_code, content


def answers(client, who, base, source_id=None, *, counts=False):
    return {name: answer(client, who, base, read)
            for name, read in reads(source_id, counts=counts).items()}


def edit(library, *statements):
    """外部工具直接改库：不经产品代码。``statements`` 是 (语句, 参数)。"""
    with closing(sqlite3.connect(library, timeout=15)) as conn:
        for statement in statements:
            conn.execute(*statement)
        conn.commit()
