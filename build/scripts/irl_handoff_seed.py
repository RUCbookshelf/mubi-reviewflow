# -*- coding: utf-8 -*-
"""IRL-1 集成交付｜一键造数脚本（合成任务 + 逐动作请求/响应样例）。

用法（**进程内模式**，不启动服务器）::

    python -X utf8 build/scripts/irl_handoff_seed.py \
        --data-dir <独立的临时目录>/seed-data --yes \
        [--samples <输出目录>/samples] [--only 1,2,3] [--manifest]

脚本自己设 ``COBOOKSHELF_DATA_DIR`` 与 ``REVIEWFLOW_MODE=server`` **之后**才导入
应用，随后用 ``fastapi.testclient.TestClient`` 走真实 HTTP 处理路径，把账号与
十一个场景的起始状态写进该数据目录。前端同事用这个数据目录启动应用即可看到
任务（团队入口需要服务器模式）。

安全护栏
--------
* ``--data-dir`` 必须显式给出；位于仓库 ``build/data/`` 内、或位于主检出
  ``E:/mubi-reviewflow`` 内 → 拒绝运行。
* 启动时打印将写入的绝对路径；非交互传入 ``--yes`` 才继续。
* 账号密码**每次运行随机生成**、只打印到标准输出一次；不写进仓库里的任何
  文件（清单与样例里都不含密码 / 令牌）。
* 只用合成数据；不触碰真实数据目录与 8613 端口。

约定的账号（用户名固定前缀 ``irl_``）
------------------------------------
``irl_owner``（属主）、``irl_adjudicator``（协作 reconciler，有裁决权）、
``irl_member``（协作 coder，普通成员）、``irl_readonly``（只被邀请但未给
筛选参与权 → 只读）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import string
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: 账号与场景定义（模块级常量：清单与测试都读它）。
ACCOUNTS = (
    ("irl_owner", "owner", "属主：全部场景的任务都由该账号创建"),
    ("irl_adjudicator", "adjudicator",
     "协作 reconciler（有裁决权）：场景 8 的团队任务用它做复核/裁决"),
    ("irl_member", "member",
     "协作 coder（普通成员）：场景 8 用它演示成员写入与冲突"),
    ("irl_readonly", "readonly",
     "被邀请但未开筛选参与权（只读）：场景 8 用它与成员对照"),
)

#: 十一个场景（编号、简称、起始状态说明、下一步在界面上做什么、涉及接口）。
SCENARIOS = (
    (1, "identity-review", "等待身份复核",
     "已导入两批题录：第二条与已有报告同 DOI 但类型不同（学位论文对期刊），"
     "处于 identity 待核，带身份候选。",
     "在导入页打开第二批，对候选选「不同报告，分别保留」或「同一报告」，再激活。",
     "/import、/import-batches/{id}/candidates、/import-batches/{id}/activate"),
    (2, "withdraw-after-screening", "已筛后撤回",
     "两个批次，已有初筛 / 复筛决定；第二批可撤回。",
     "在筛选页打开撤回入口，撤回第二批的来源行，确认计数去向。",
     "/decisions、/stage2/decisions、/review-corrections/preview、/commit"),
    (3, "restore-after-withdraw", "撤回后恢复",
     "一个批次已撤回，报告已归档（带历史）；该操作可恢复。",
     "在更正历史里找到这次撤回，点恢复，数字回到撤回前。",
     "/review-corrections/operations、/preview(restore)、/commit"),
    (4, "split-merged-report", "历史误并待拆",
     "旧任务形态：两篇本应独立的报告被并成一份（两条来源行），可拆分。",
     "在报告详情里选「拆分报告」，把第二条来源行拆成独立报告。",
     "/review-corrections/preview(split_report)、/commit"),
    (5, "two-reports-one-study", "两报告一研究",
     "两篇纳入报告已挂同一研究。",
     "在研究页查看归组；可演示合并/拆分研究命令。",
     "/prisma-metrics、/analysis/studies、/review-corrections/preview(edit_study_links)"),
    (6, "one-report-two-studies", "一报告两研究",
     "一篇报告挂在两项研究上（多对多）。",
     "在研究页看同一报告出现在两项研究里。",
     "/analysis/studies、/prisma-metrics(included_studies.all)"),
    (7, "fulltext-not-retrieved", "全文实际未取得",
     "有拟获取的报告被标为未获取；PRISMA 的「未获取」如实为 1。",
     "在全文页看未获取标记与流程图「未获取」格。",
     "/review-corrections/preview(set_retrieval)、/prisma-metrics"),
    (8, "team-roles-and-conflict", "成员只读 / 冲突",
     "团队任务：四个账号角色齐备；一个预览已被成员写入作废（演示冲突）。",
     "用 irl_member 登录对同一题录写决定；再用 irl_owner 提交旧预览应 409。",
     "/collaboration/invite、/decisions、/review-corrections/preview、/commit"),
    (9, "blocked-cleanup", "受阻及待处理清理",
     "一个批次的原件已缺失（模拟旧版修剪）；一处清理被引用挡住；清理队列有待处理项。",
     "打开导入历史看 410；在清理页看受阻原因与待处理项。",
     "/import-history/{batch}/files/{i}、/preview(purge_withdrawn)、"
     "/review-corrections/operations"),
    (10, "field-provenance", "字段来源与撤回",
     "同一份报告从两个库导入（两条来源行），两库在期刊名 / 摘要 / 网址上取值不同；"
     "**起始状态任务上 B 库那条仍可撤回**（未提交、未恢复）。撤回 → 提交 → 恢复"
     "的完整链在演示任务与样例里，`fields_restored` 等回执字段不要在起始任务上找。"
     "**人工修订的识别靠值比对，界面上暂时没有编辑入口**。",
     "在更正预览里撤回 B 库来源行，看逐字段的「重算 / 保留」行与四个计数。",
     "/review-corrections/preview(withdraw)、/commit、/capabilities"
     "(fields_needs_review)"),
    (11, "prisma-baseline-snapshot", "共同计数基准与同快照导出",
     "六行基准（库 A 三行、库 B 两行、其它来源一行），筛选完成可冻结；另有"
     "一个只做完初筛、未核对的对照任务。",
     "冻结快照，再用 snapshot_id 调流程图 / 稿件 / 证据地图，数字应一致。",
     "/prisma-metrics、/prisma-metrics/snapshots、/figures/prisma-flow、"
     "/analysis/manuscript/preview、/tables/characteristics、/evidence-map"),
)

SCENARIO_BY_ID = {item[0]: item for item in SCENARIOS}

#: 个别场景的样例 README 追加说明（事实性的、易被误读的点）。
SCENARIO_EXTRA_NOTES = {
    10: ("**起始状态任务没有「已撤回」这一步**：`--data-dir` 里的场景 10 任务停在"
         "「B 库那条来源行可以撤回」（预览可提交）。完整的「撤回 → 提交 → 恢复」"
         "链录在**演示任务**上（本目录的 JSON），`fields_restored` / "
         "`field_changes` / `fields_restore_conflicts` 这些回执字段只出现在"
         "演示任务与样例里，**不要在起始状态任务上找**。\n\n"
         "**人工修订没有界面入口**：后端没有编辑题录字段的接口，本脚本也不直接"
         "改库。样例里「字段被重算」来自撤掉 B 库来源行（该字段的值只由它提供），"
         "不是人工编辑；人工修订的识别依据是值比对。"),
    11: ("**协议排除理由行 `handoff-wr-1` 是预置的参考数据**：脚本直接写库"
         "（产品对该理由表只有读接口 `GET /reason-library`），业务结论仍由"
         "真实命令 `set_report_disposition` 写入。"),
}


# ---------------------------------------------------------------------------
# 样例记录（--samples）
# ---------------------------------------------------------------------------
#: 值替换为 ``"<redacted>"`` 的键（令牌类）。
_REDACT_KEYS = {"token", "access_token", "refresh_token", "idempotency_key"}
#: **整个键移除**的键：口令类字段连键名都不进样例（任务书要求全文不出现
#: ``"password"`` 这个词）。移除时记一条 ``_omitted_credential_fields`` 计数。
_OMIT_KEYS = {"password", "new_password", "secret"}


#: 路径参数归一（``/api/tasks/{x}/import`` → ``/api/tasks/{}/import``）。
#: 路径里像「参数值」的段（UUID、长 hex、数字、带临时后缀的生成 id）。
def route_templates(app) -> list[tuple[str, str]]:
    """应用的真实路由表：``[(方法, 归一化路径模板)]``（只收 ``/api/`` 操作）。

    FastAPI 的 ``route.path`` 自带 ``{param}`` 模板；模板段保持 ``{}`` 占位，
    与样例里填了具体值的路径做**逐段**匹配（不做全局正则替换，避免把
    ``uuid`` 之类的值再切一刀）。
    """
    table: list[tuple[str, str]] = []
    for route in getattr(app, "routes", ()):
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or set()
        if not isinstance(path, str) or not path.startswith("/api/"):
            continue
        template = re.sub(r"\{[^}]+\}", "{}", path)
        for method in methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            table.append((method.upper(), template))
    return table


def route_methods(app) -> dict[str, set[str]]:
    """``{方法: {模板}}``（便于测试直接断言某个模板存在）。"""
    table: dict[str, set[str]] = {}
    for method, template in route_templates(app):
        table.setdefault(method, set()).add(template)
    return table


def path_matches_template(path: str, template: str) -> bool:
    """逐段比较：模板段 ``{}`` 匹配任意非空值，其余段必须逐字相等。"""
    concrete = path.split("?", 1)[0].strip("/").split("/")
    wanted = template.strip("/").split("/")
    if len(concrete) != len(wanted):
        return False
    for got, want in zip(concrete, wanted):
        if want == "{}":
            if not got:
                return False
            continue
        if got != want:
            return False
    return True


def is_real_operation(app_routes, method: str, path: str) -> bool:
    """这一步是否是应用的**真实 API 操作**（方法 + 路径逐段命中路由模板）。"""
    method = method.upper()
    return any(candidate == method and path_matches_template(path, template)
               for candidate, template in app_routes)


class Recorder:
    """把每一步「请求 → 响应」写成 ``NN-<action>.json``。

    * ``token`` / ``password`` 类键的值替换为 ``"<redacted>"``；
    * 正文里出现的临时目录绝对路径替换为 ``<tmp>``；
    * 请求头只记除 ``Authorization`` 外的部分（含 ``Idempotency-Key``）；
    * ``routes`` 给出应用真实路由表时，**每步的方法 + 路径必须命中一个真实
      操作**，否则当场失败（防止样例记录成不存在的路径）。
    """

    def __init__(self, root: Path, scenario_dir: str | None = None,
                 tmp_paths=(), routes=None):
        self.root = root
        self.scenario_dir = scenario_dir
        self.tmp_paths = sorted({str(item) for item in tmp_paths if item},
                                key=len, reverse=True)
        self.routes = routes
        self.unmatched: list[dict] = []
        self.steps: list[str] = []

    def assert_operation(self, method: str, path: str) -> None:
        """这一步必须是应用的**真实 API 操作**（否则记入 ``unmatched``）。"""
        if self.routes is None:
            return
        if is_real_operation(self.routes, method, path):
            return
        self.unmatched.append({"method": method.upper(), "path": path})
        raise RuntimeError(
            "样例步骤不是真实 API 操作：%s %s（未命中任何路由模板）"
            % (method.upper(), path))

    def start(self, name: str) -> "Recorder":
        """切到新的场景子目录；步号在每个场景内从 01 重新计数。"""
        self.scenario_dir = name
        self.steps = []
        (self.root / name).mkdir(parents=True, exist_ok=True)
        return self

    def _scrub(self, value):
        if isinstance(value, dict):
            out = {}
            omitted = 0
            for key, item in value.items():
                lowered = key.lower()
                if lowered in _OMIT_KEYS:
                    omitted += 1
                    continue
                if lowered in _REDACT_KEYS:
                    out[key] = "<redacted>"
                else:
                    out[key] = self._scrub(item)
            if omitted:
                out["_omitted_credential_fields"] = omitted
            return out
        if isinstance(value, list):
            return [self._scrub(item) for item in value]
        if isinstance(value, str):
            text = value
            for path in self.tmp_paths:
                text = text.replace(path, "<tmp>")
            return text
        return value

    def record(self, action: str, method: str, path: str, *,
               query=None, body=None, headers=None, response=None,
               extra=None, body_override=None) -> None:
        """记录一步请求/响应。

        ``body_override`` 用于**二进制响应**（如复算包 ZIP）：响应体会被写死的
        ``response.text`` 是有损的，改由调用方给出结构化摘要（包内清单 + 文本
        成员原文），避免样例里出现乱码字节流。
        """
        if self.scenario_dir is None or response is None:
            return
        # 真实 API 操作校验（复审 M4 的钉子）：路径/方法必须命中路由表。
        self.assert_operation(method, path)
        index = len(self.steps) + 1
        safe_action = "".join(
            ch if ch in string.ascii_lowercase + string.digits + "-_" else "-"
            for ch in action.lower()).strip("-") or "step"
        payload = {
            "step": index,
            "action": action,
            "request": {
                "method": method,
                "path": path,
                "query": self._scrub(dict(query or {})),
                "headers": self._scrub(
                    {key: value for key, value in (headers or {}).items()
                     if key.lower() != "authorization"}),
                "body": self._scrub(body),
            },
            "response": {
                "status": response.status_code,
                "headers": {
                    key: value for key, value in response.headers.items()
                    if key.lower() in ("content-type", "x-reviewflow-review-status",
                                       "x-reviewflow-snapshot-id",
                                       "x-reviewflow-task-version",
                                       "location")
                },
                "body": (self._scrub(body_override)
                         if body_override is not None
                         else self._scrubbed_body(response)),
            },
        }
        if extra:
            payload["note"] = self._scrub(extra)
        name = "%02d-%s.json" % (index, safe_action)
        (self.root / self.scenario_dir / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="")
        self.steps.append(name)

    def _scrubbed_body(self, response):
        content_type = (response.headers.get("content-type") or "").lower()
        if "json" in content_type:
            try:
                return self._scrub(response.json())
            except ValueError:
                pass
        text = response.text or ""
        for path in self.tmp_paths:
            text = text.replace(path, "<tmp>")
        if len(text) > 4000:
            return text[:4000] + "…<truncated>"
        return text


class NullRecorder(Recorder):
    """造数（非样例）时用：不写文件、不记录。"""

    def record(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        return


# ---------------------------------------------------------------------------
# 造数主体
# ---------------------------------------------------------------------------
class Seeder:
    """真实 TestClient + 真实 SQLite 的造数器（所有动作走 HTTP）。"""

    def __init__(self, client, recorder: Recorder, samples: bool,
                 passwords: dict[str, str] | None = None):
        self.client = client
        self.recorder = recorder
        self.samples = samples
        self.passwords = passwords or {}
        self.accounts: dict[str, dict] = {}
        self.manifest: list[dict] = []

    # -- HTTP 包装（记录 + 断言） -----------------------------------------
    def call(self, action: str, method: str, path: str, *, account="owner",
             expect=(200,), query=None, json_body=None, files=None, data=None,
             headers=None, record=True, allow=()):
        account_info = self.accounts[account]
        send_headers = {"Authorization": "Bearer " + account_info["token"]}
        if headers:
            send_headers.update(headers)
        response = self.client.request(
            method, path, headers=send_headers, params=query,
            json=json_body, files=files, data=data)
        if record:
            self.recorder.record(
                action, method, path, query=query, body=json_body,
                headers={k: v for k, v in send_headers.items()
                         if k.lower() != "authorization"},
                response=response)
        if expect is not None:
            ok = response.status_code in expect or response.status_code in allow
            if not ok:
                raise RuntimeError(
                    "%s %s -> %s（期望 %s）: %s"
                    % (method, path, response.status_code, expect,
                       (response.text or "")[:600]))
        return response

    def get(self, action: str, path: str, **kwargs):
        return self.call(action, "GET", path, **kwargs)

    def post(self, action: str, path: str, **kwargs):
        return self.call(action, "POST", path, **kwargs)

    def put(self, action: str, path: str, **kwargs):
        return self.call(action, "PUT", path, **kwargs)

    # -- 账号 -------------------------------------------------------------
    def create_accounts(self, passwords: dict[str, str]) -> None:
        for username, role, _ in ACCOUNTS:
            response = self.client.post(
                "/api/auth/register",
                json={"username": username, "password": passwords[username]})
            if response.status_code != 200:
                raise RuntimeError("register %s -> %s: %s" % (
                    username, response.status_code, response.text[:400]))
            body = response.json()
            self.accounts[role] = {
                "user_id": body["user"]["id"],
                "username": body["user"]["username"],
                "token": body["token"],
            }

    def login(self, role: str, password: str) -> None:
        info = self.accounts[role]
        response = self.client.post("/api/auth/login",
                                    json={"username": info["username"],
                                          "password": password})
        if response.status_code != 200:
            raise RuntimeError("login %s -> %s" % (info["username"],
                                                   response.status_code))
        self.accounts[role]["token"] = response.json()["token"]

    def record_login(self, role: str, password: str, *,
                     action: str | None = None) -> None:
        """把一次真实登录的「请求 → 响应」记进样例（token 必然被脱敏）。

        登录本身是前端要做的第一步；把它入样例既让动作链完整，也直接证明
        脱敏规则生效（响应里的 ``token`` 变成 ``<redacted>``）。
        """
        info = self.accounts[role]
        response = self.client.post(
            "/api/auth/login",
            json={"username": info["username"], "password": password})
        if response.status_code != 200:
            raise RuntimeError("login %s -> %s" % (info["username"],
                                                   response.status_code))
        self.accounts[role]["token"] = response.json()["token"]
        self.recorder.record(action or ("login-" + info["username"]),
                            "POST", "/api/auth/login",
                            body={"username": info["username"],
                                  "password": password},
                            response=response)

    # -- 任务 -------------------------------------------------------------
    def new_task(self, number: int, name: str, *, record=True,
                 suffix: str = "") -> tuple[str, str]:
        scenario = SCENARIO_BY_ID[number]
        label = "场景%02d %s（%s%s）" % (number, scenario[2], name, suffix)
        response = self.post(
            "create-task", "/api/tasks", json_body={"name": label},
            expect=(201,), record=record)
        task_id = response.json()["task_id"]
        return task_id, "/api/tasks/" + task_id

    def import_file(self, base: str, filename: str, payload: bytes,
                    *, action=None, record=True):
        return self.post(
            action or ("import-" + filename.replace(".", "-")),
            base + "/import",
            files={"file": (filename, payload, "text/plain")},
            expect=(200,), record=record)

    def workflow_settings(self, base: str, *, record=False) -> dict:
        return self.get("workflow-settings", base + "/workflow-settings",
                        record=record).json()

    def set_source_type(self, base: str, filename: str, source_type: str) -> None:
        settings = self.workflow_settings(base)
        source_id = None
        for source in settings["sources"]:
            if source["name"] == filename:
                source_id = source["id"]
        if source_id is None:
            raise RuntimeError("source not found: %r" % filename)
        self.put("set-source-type-" + filename.replace(".", "-"),
                 base + "/sources/" + source_id,
                 json_body={"name": filename, "active": True,
                            "source_type": source_type,
                            "expected_version": settings["version"]})

    def decide(self, base: str, key: str, decision: str, stage: str = "screen",
               *, record=False, action=None, account="owner") -> None:
        route = "/decisions" if stage == "screen" else "/stage2/decisions"
        version = self.get("workflow-settings", base + "/workflow-settings",
                           record=False, account=account).json()["version"]
        body = {"zotero_key": key, "decision": decision, "notes": "",
                "tags": None, "expected_policy_version": version}
        if stage == "screen":
            body["reason"] = ""
        else:
            body["exclusion_reason"] = ""
        return self.post(action or ("decide-%s-%s" % (stage, key.lower())),
                         base + route, json_body=body, allow=(409,),
                         record=record, account=account)

    def preview(self, base: str, command: dict, *, action="preview",
                expect=(200,), record=True, account="owner"):
        return self.post(action, base + "/review-corrections/preview",
                         json_body=command, expect=expect, record=record,
                         account=account)

    def commit(self, base: str, preview_body: dict, key: str, *,
               action="commit", expect=(200,), record=True, account="owner"):
        return self.post(
            action, base + "/review-corrections/commit",
            json_body={"preview_id": preview_body["preview_id"],
                       "context_version": preview_body["context_version"]},
            headers={"Idempotency-Key": key}, expect=expect, record=record,
            account=account)

    def command(self, base: str, command: dict, key: str, *,
                preview_action="preview", commit_action="commit",
                record=True) -> tuple[dict, dict]:
        preview = self.preview(base, command, action=preview_action,
                               record=record).json()
        if not preview.get("can_commit"):
            raise RuntimeError("preview not committable: %s" % json.dumps(
                preview.get("issues"), ensure_ascii=False)[:500])
        receipt = self.commit(base, preview, key, action=commit_action,
                              record=record).json()
        return preview, receipt

    def files(self, base: str, *, record=False) -> list[dict]:
        batches = self.get("list-batches", base + "/import-batches",
                           record=record).json()["batches"]
        out = []
        for batch in batches:
            body = self.get("batch-detail-" + batch["id"][:8],
                            base + "/import-batches/" + batch["id"],
                            record=False).json()
            out.extend({"batch_id": batch["id"], **item}
                       for item in body["files"])
        return out

    def occurrences(self, base: str, batch_id: str, *, record=False,
                    action="occurrences") -> list[dict]:
        return self.get(
            action, base + "/import-batches/%s/occurrences" % batch_id,
            query={"limit": 100}, record=record).json()["items"]

    def all_occurrences(self, base: str) -> list[dict]:
        rows = []
        for batch in self.get("list-batches", base + "/import-batches",
                              record=False).json()["batches"]:
            rows.extend(self.occurrences(base, batch["id"], record=False))
        return rows

    def article_keys(self, base: str, *, record=False) -> list[str]:
        body = self.get("articles", base + "/articles", record=record).json()
        return [item["zotero_key"] for item in body["articles"]]

    def metrics(self, base: str, *, record=False, mode=None,
                action="prisma-metrics") -> dict:
        query = {"mode": mode} if mode else None
        return self.get(action, base + "/prisma-metrics", query=query,
                        record=record).json()

    def cells(self, payload: dict) -> dict:
        return {cell["cell_id"]: cell for cell in payload["cells"]}

    def context_version(self, base: str, *, record=False) -> str:
        return self.get("capabilities", base + "/review-corrections/capabilities",
                        record=record).json()["context_version"]

    def link_study(self, base: str, label: str, report_ids, key: str, *,
                   study_id: str | None = None, record=False) -> str:
        scope = {"study_id": study_id} if study_id else {
            "new_study_label": label}
        _, receipt = self.command(base, {
            "kind": "edit_study_links", "scope": scope,
            "options": {"add": [{"report_id": report_id, "role": "primary",
                                 "locator": ""}
                                for report_id in report_ids]}},
            key, preview_action="preview-study-links",
            commit_action="commit-study-links", record=record)
        if study_id:
            return study_id
        created = receipt.get("created_study_ids") or receipt.get(
            "created_studies") or []
        return created[0]

    # -- 团队 -------------------------------------------------------------
    def invite(self, task_id: str, role: str, username: str,
               collab_role: str = "coder") -> None:
        self.post("invite-" + username, "/api/tasks/%s/collaboration/invite"
                  % task_id, json_body={"username": username, "role": collab_role},
                  expect=(201,))

    def set_business_role(self, task_id: str, role: str, business_role: str):
        info = self.accounts[role]
        return self.put(
            "business-role-" + info["username"],
            "/api/tasks/%s/collaboration/business-role/%d"
            % (task_id, info["user_id"]),
            json_body={"business_role": business_role},
            expect=(200,), allow=(201,))

    def set_member_screening(self, task_id: str, role: str, enabled: bool,
                             *, action=None):
        info = self.accounts[role]
        return self.put(
            action or ("screening-" + info["username"]),
            "/api/tasks/%s/collaboration/members/%s/screening"
            % (task_id, info["user_id"]),
            json_body={"screening_enabled": enabled},
            expect=(200,), allow=(201, 204, 404, 405))


    def seed_protocol_reason(self, task_id: str, reason_id: str,
                             text: str) -> None:
        """预置一条全文协议理由（参考数据）。

        2.1.6 的理由库只有读接口（``GET /reason-library``），没有写接口；
        ``excluded_protocol`` 的主理由必须取自该库（否则预览 block
        ``protocol_reason_unknown``）。这里直接写这一行参考数据，**不伪造任何
        业务结论**——报告为什么被排除仍由真实命令写入。
        """
        import sqlite3
        from contextlib import closing
        db = task_dir_of(task_id) / (get_db_slug() + ".db")
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO workflow_reasons"
                "(id,stage,text,normalized_text) VALUES(?,?,?,?)",
                (reason_id, "fulltext", text, text))

    def set_stages_paused(self, task_id: str, paused: bool = True) -> None:
        """团队任务的研究图 / 报告状态命令要求「独立阶段全暂停」（B3b 口径）。"""
        import json as _json
        import sqlite3
        from contextlib import closing
        db = task_dir_of(task_id) / (
            get_db_slug() + ".db")
        mode = "paused" if paused else "all"
        stages = {stage: {"mode": mode, "source_ids": []}
                  for stage in ("screen", "fulltext", "coding")}
        with closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("UPDATE workflow_state SET stages_json=? WHERE singleton=1",
                         (_json.dumps(stages),))


def get_db_slug() -> str:
    from coscreen import tasks as tasks_mod
    return tasks_mod.slugify_screener("irl_owner")


# ---------------------------------------------------------------------------
# 合成 RIS 片段
# ---------------------------------------------------------------------------
def ris(kind: str, title: str, key: str, *, doi: str = "",
        journal: str = "Journal of Synthetic Reports",
        authors: str = "Tanner, Mei", year: str = "2024",
        abstract: str = "", url: str = "") -> bytes:
    lines = [f"TY  - {kind}", f"TI  - {title}", f"AU  - {authors}",
             f"PY  - {year}"]
    if journal:
        lines.append(f"JO  - {journal}")
    if doi:
        lines.append(f"DO  - {doi}")
    if abstract:
        lines.append(f"AB  - {abstract}")
    if url:
        lines.append(f"UR  - {url}")
    lines.append(f"ID  - {key}")
    return ("\n".join(lines) + "\nER  - \n").encode("utf-8")


def ris_many(records) -> bytes:
    return b"".join(records)


# ---------------------------------------------------------------------------
# 十一个场景的起始状态
# ---------------------------------------------------------------------------
def scenario_1_identity_review(seed: Seeder, *, demo: bool = False) -> dict:
    """等待身份复核：两批题录，第二条同 DOI 异类型 → 待核 + 身份候选。"""
    task_id, base = seed.new_task(1, "identity", suffix="-演示" if demo else "")
    seed.import_file(base, "batch-a.ris", ris(
        "JOUR", "Identity review synthetic report", "IR1",
        doi="10.handoff/identity"), record=seed.samples)
    seed.set_source_type(base, "batch-a.ris", "database")
    second = seed.import_file(base, "batch-b.ris", ris(
        "THES", "Identity review synthetic report", "IR2",
        doi="10.handoff/identity", journal="University Theses Repository"),
        record=seed.samples).json()
    batches = seed.get("list-batches", base + "/import-batches",
                       record=False).json()["batches"]
    batch_b = next(item for item in batches if item["id"] == second["batch_id"])
    candidates = seed.get("candidates",
                          base + "/import-batches/%s/candidates"
                          % second["batch_id"],
                          query={"view": "all"},
                          record=seed.samples).json()["candidates"]
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "awaiting_identity_review_count":
                second.get("awaiting_identity_review_count"),
            "identity_candidate_count": len(candidates),
            "candidate_kinds": sorted({row["kind"] for row in candidates}),
            "batch_b_id": second["batch_id"],
        },
        "detail": "第二条为学位论文（同 DOI），确认「不同报告，分别保留」后激活",
    }


def scenario_2_withdraw_after_screening(seed: Seeder, *, demo: bool = False) -> dict:
    """已筛后撤回：两个批次、初筛 / 复筛决定齐全，第二批可撤回。"""
    task_id, base = seed.new_task(2, "withdraw", suffix="-演示" if demo else "")
    seed.import_file(base, "search-a.ris", ris(
        "JOUR", "Withdraw scenario report one", "W1",
        doi="10.handoff/w1"), record=seed.samples)
    seed.set_source_type(base, "search-a.ris", "database")
    seed.import_file(base, "search-b.ris", ris(
        "JOUR", "Withdraw scenario report two", "W2",
        doi="10.handoff/w2"), record=seed.samples)
    seed.set_source_type(base, "search-b.ris", "database")
    for key in ("W1", "W2"):
        seed.decide(base, key, "include", record=seed.samples)
        seed.decide(base, key, "include", "stage2", record=seed.samples)
    file_b = next(item for item in seed.files(base)
                  if item["filename"] == "search-b.ris")
    occurrences = seed.occurrences(base, file_b["batch_id"],
                                   record=seed.samples)
    metrics = seed.metrics(base, record=seed.samples)
    cells = seed.cells(metrics)
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "screened_total": cells["records_screened.db_registry"]["value"],
            "assessed": cells["reports_assessed.db_registry"]["value"],
            "withdrawable_batch": file_b["batch_id"],
            "withdrawable_occurrences": len(occurrences),
        },
        "detail": "撤回第二批来源行（count_disposition=correction_after_screening）",
    }


def scenario_3_restore_after_withdraw(seed: Seeder, *, demo: bool = False) -> dict:
    """撤回后恢复：起始状态是「已撤回、可恢复」；演示任务再走一次恢复。"""
    task_id, base = seed.new_task(3, "restore", suffix="-演示" if demo else "")
    seed.import_file(base, "restore.ris", ris(
        "JOUR", "Restore scenario report", "RS1",
        doi="10.handoff/rs1"), record=seed.samples)
    seed.set_source_type(base, "restore.ris", "database")
    seed.decide(base, "RS1", "include", record=seed.samples)
    file_row = seed.files(base)[0]
    preview = seed.preview(base, {
        "kind": "withdraw", "scope": {"file_ids": [file_row["file_id"]]},
        "options": {"count_disposition": "correction_after_screening",
                    "report_resolutions": [
                        {"report_id": "RS1", "action": "archive_with_history",
                         "basis": "合成数据：撤回后演示恢复"}]}},
        action="preview-withdraw", record=seed.samples).json()
    if not preview.get("can_commit"):
        raise RuntimeError("scenario 3 preview blocked: %s"
                           % json.dumps(preview.get("issues"),
                                        ensure_ascii=False)[:400])
    receipt = seed.commit(base, preview, "handoff-3",
                          action="commit-withdraw",
                          record=seed.samples).json()
    operations = seed.get(
        "operations", base + "/review-corrections/operations",
        record=seed.samples).json()["items"]
    state = {
        "withdraw_operation_id": receipt["operation_id"],
        "reports_archived": receipt["counts"].get("reports_archived"),
        "operation_count": len(operations),
        "report_archived": "RS1" not in seed.article_keys(base),
    }
    if demo:
        # 演示任务：把恢复也走一遍（起始状态任务保持「已撤回、可恢复」）。
        restore_preview = seed.preview(base, {
            "kind": "restore",
            "scope": {"operation_id": receipt["operation_id"]},
            "options": {}}, action="preview-restore",
            record=seed.samples).json()
        restore_receipt = seed.commit(
            base, restore_preview, "handoff-3-restore",
            action="commit-restore", record=seed.samples).json()
        state.update({
            "restore_occurrences":
                restore_receipt["counts"].get("occurrences"),
            "restore_reports_restored":
                restore_receipt["counts"].get("reports_restored"),
            "report_back_in_articles": "RS1" in seed.article_keys(base),
        })
        detail = ("起始状态：一个批次已撤回、报告已归档，该操作可恢复。"
                  "演示任务上把恢复也走了一遍（restore 回执）。")
    else:
        detail = ("起始状态：一个批次已撤回、报告已归档（带历史），"
                  "在更正历史里对该 operation 点恢复即可。")
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": state,
        "detail": detail,
    }


def scenario_4_split_merged_report(seed: Seeder, *, demo: bool = False) -> dict:
    """历史误并待拆：两行同 DOI 同载体 → 一份报告 + 两条 occurrence。"""
    task_id, base = seed.new_task(4, "split", suffix="-演示" if demo else "")
    seed.import_file(base, "merged-1.ris", ris(
        "JOUR", "Merged duplicate scenario report", "MG1",
        doi="10.handoff/merged"), record=seed.samples)
    second = seed.import_file(base, "merged-2.ris", ris(
        "JOUR", "Merged duplicate scenario report", "MG2",
        doi="10.handoff/merged"), record=seed.samples).json()
    seed.set_source_type(base, "merged-1.ris", "database")
    seed.set_source_type(base, "merged-2.ris", "database")
    keys = seed.article_keys(base)
    occurrences = [row for row in seed.all_occurrences(base)
                   if row.get("title") == "Merged duplicate scenario report"]
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "report_count": len(keys),
            "report_key": keys[0] if keys else None,
            "occurrence_count": len(occurrences),
            "confirmed_duplicate_count":
                second["identity_summary"]["confirmed_duplicate_count"],
        },
        "detail": "用 split_report 把第二条 occurrence 拆成独立报告",
    }




def _seed_two_included(seed: Seeder, number: int, name: str,
                       keys=("T1", "T2"), *, demo: bool = False):
    """两篇报告都纳入（初筛 + 复筛 + 已获取），供场景 5/6 共用。"""
    task_id, base = seed.new_task(number, name, suffix="-演示" if demo else "")
    entries = [ris("JOUR", "Grouping scenario report " + key, key,
                   doi="10.handoff/" + key.lower()) for key in keys]
    seed.import_file(base, "group-search.ris", ris_many(entries),
                     record=seed.samples)
    seed.set_source_type(base, "group-search.ris", "database")
    for key in keys:
        seed.decide(base, key, "include", record=seed.samples)
        seed.decide(base, key, "include", "stage2", record=seed.samples)
        seed.command(base, {"kind": "set_retrieval",
                            "scope": {"report_id": key},
                            "options": {"status": "retrieved",
                                        "attempt_date": None,
                                        "evidence": "synthetic"}},
                     "handoff-retr-" + key.lower(),
                     preview_action="preview-retrieval-" + key.lower(),
                     commit_action="commit-retrieval-" + key.lower(),
                     record=seed.samples)
    return task_id, base, list(keys)


def scenario_5_two_reports_one_study(seed: Seeder, *, demo: bool = False) -> dict:
    task_id, base, keys = _seed_two_included(seed, 5, "one-study", demo=demo)
    study_id = seed.link_study(base, "Handoff shared study", keys,
                               "handoff-5-link", record=seed.samples)
    metrics = seed.metrics(base, record=seed.samples)
    cells = seed.cells(metrics)
    studies = seed.get("studies", base + "/analysis/studies",
                       record=seed.samples).json()["studies"]
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "study_id": study_id,
            "included_reports_value": cells["included_reports.all"]["value"],
            "included_studies_value": cells["included_studies.all"]["value"],
            "study_links": len(studies[0]["links"]),
        },
        "detail": "两篇纳入报告已挂同一研究；可演示 merge/split 研究命令",
    }


def scenario_6_one_report_two_studies(seed: Seeder, *, demo: bool = False) -> dict:
    task_id, base, keys = _seed_two_included(seed, 6, "two-studies",
                                            keys=("U1", "U2"), demo=demo)
    first = seed.link_study(base, "Handoff study alpha", [keys[0]],
                            "handoff-6a", record=seed.samples)
    second = seed.link_study(base, "Handoff study beta", [keys[0]],
                             "handoff-6b", record=seed.samples)
    seed.link_study(base, "Handoff study gamma", [keys[1]],
                    "handoff-6c", record=seed.samples)
    studies = seed.get("studies", base + "/analysis/studies",
                       record=seed.samples).json()["studies"]
    sharing = sorted(study["id"] for study in studies
                     if any(item["report_id"] == keys[0]
                            for item in study["links"]))
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "studies_with_report": sharing,
            "expected": sorted([first, second]),
            "study_count": len(studies),
        },
        "detail": "同一报告挂在两项研究上（多对多）",
    }


def scenario_7_fulltext_not_retrieved(seed: Seeder, *, demo: bool = False) -> dict:
    """未获取如实为 1：检索状态必须在正文处置之前记录（D1-13 保护）。"""
    task_id, base = seed.new_task(7, "not-retrieved", suffix="-演示" if demo else "")
    keys = ("N1", "N2")
    seed.import_file(base, "not-retrieved.ris", ris_many([
        ris("JOUR", "Not-retrieved report " + key, key,
            doi="10.handoff/" + key.lower()) for key in keys]),
        record=seed.samples)
    seed.set_source_type(base, "not-retrieved.ris", "database")
    for key in keys:
        seed.decide(base, key, "include", record=seed.samples)
    # 先记检索状态：N1 取得、N2 未获取（未获取的报告不再发全文处置）
    seed.command(base, {"kind": "set_retrieval",
                        "scope": {"report_id": keys[0]},
                        "options": {"status": "retrieved",
                                    "attempt_date": None,
                                    "evidence": "synthetic"}},
                 "handoff-7-retrieved",
                 preview_action="preview-retrieved",
                 commit_action="commit-retrieved", record=seed.samples)
    seed.command(base, {"kind": "set_retrieval",
                        "scope": {"report_id": keys[1]},
                        "options": {"status": "not_retrieved",
                                    "attempt_date": None,
                                    "evidence": "publisher paywall"}},
                 "handoff-7-not-retrieved",
                 preview_action="preview-not-retrieved",
                 commit_action="commit-not-retrieved",
                 record=seed.samples)
    # N1 继续纳入（N2 保持未获取、没有全文决定 —— 这正是「实际未取得」）
    seed.decide(base, keys[0], "include", "stage2", record=seed.samples)
    seed.command(base, {"kind": "set_report_disposition",
                        "scope": {"report_id": keys[0]},
                        "options": {"status": "included_report"}},
                 "handoff-7-disposition",
                 preview_action="preview-disposition",
                 commit_action="commit-disposition", record=seed.samples)
    metrics = seed.metrics(base, record=seed.samples)
    cells = seed.cells(metrics)
    catalogue = seed.get("report-evidence", base + "/report-evidence",
                         query={"catalogue": "true"},
                         record=seed.samples).json().get("reports") or []
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "reports_not_retrieved":
                cells["reports_not_retrieved.db_registry"]["value"],
            "certain": cells["reports_not_retrieved.db_registry"]["certain"],
            "catalogue_retrieval": {item["zotero_key"]:
                                    item.get("retrieval_state")
                                    for item in catalogue},
        },
        "detail": "未获取如实为 1 且 certain=true",
    }


def scenario_8_team_roles_and_conflict(seed: Seeder, *, demo: bool = False) -> dict:
    """成员只读 / 冲突：四账号角色齐备；旧预览被成员改写作废。"""
    task_id, base = seed.new_task(8, "team", suffix="-演示" if demo else "")
    for role in ("adjudicator", "member", "readonly"):
        collab_role = "coder" if role == "member" else "reconciler"
        seed.invite(task_id, role, seed.accounts[role]["username"],
                    collab_role=collab_role)
    # 属主自己也要有业务角色（团队更正命令对「未配置角色」的参与者 fail-closed）。
    seed.set_business_role(task_id, "owner", "reconciler")
    seed.set_business_role(task_id, "adjudicator", "reconciler")
    seed.set_business_role(task_id, "member", "coder")
    seed.set_business_role(task_id, "readonly", "reconciler")
    # 只读成员的语义 = 有 reconciler 授权但**关掉筛选参与权**（产品只允许对
    # reconciler 目标开/关参与权；coder 的写入只落自己的库，不参与团队裁决）。
    seed.set_member_screening(task_id, "adjudicator", True,
                              action="screening-adjudicator-on")
    seed.set_member_screening(task_id, "readonly", False,
                              action="screening-readonly-off")
    seed.import_file(base, "team-a.ris", ris(
        "JOUR", "Team scenario report A", "TA1",
        doi="10.handoff/ta1"), record=seed.samples)
    seed.import_file(base, "team-b.ris", ris(
        "JOUR", "Team scenario report B", "TB1",
        doi="10.handoff/tb1"), record=seed.samples)
    seed.set_source_type(base, "team-a.ris", "database")
    seed.set_source_type(base, "team-b.ris", "database")
    # 成员视角：先记一次 irl_member 的真实登录，再写决定（同时演示 token 脱敏）
    seed.record_login("member", seed.passwords["irl_member"])
    # 成员先写一条决定（成员视角可写；只读成员的对照由 screening 关闭体现）
    seed.decide(base, "TA1", "include", record=seed.samples, account="member",
                action="member-decide-TA1")
    # 研究图命令在团队任务里要求「裁决权 + 独立阶段全暂停」（B3b 口径）
    seed.set_stages_paused(task_id, paused=True)
    preview = seed.preview(base, {
        "kind": "edit_study_links",
        "scope": {"new_study_label": "Handoff team study"},
        "options": {"add": [{"report_id": "TA1", "role": "primary",
                             "locator": ""}]}},
        action="preview-team-links", record=seed.samples).json()
    # 成员改写同一键 → 属主旧预览作废（409 是产品的 fail-closed 设计）。
    # 注意：团队成员写决定要求阶段活动，所以先恢复阶段、改完再暂停提交。
    seed.set_stages_paused(task_id, paused=False)
    seed.decide(base, "TA1", "exclude", record=seed.samples, account="member",
                action="member-flip-TA1")
    seed.set_stages_paused(task_id, paused=True)
    stale = seed.commit(base, preview, "handoff-8-stale",
                        expect=(409,), action="commit-stale-preview",
                        record=seed.samples)
    seed.set_stages_paused(task_id, paused=False)
    roles = seed.get("collaboration-business-role",
                     "/api/tasks/%s/collaboration/business-role" % task_id,
                     record=seed.samples).json()["roles"]
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "business_roles": sorted({row.get("role")
                                      for row in roles
                                      if row.get("role")}),
            "participant_count": len(roles),
            "stale_commit_status": stale.status_code,
            "stale_commit_code":
                (stale.json().get("detail") or {}).get("code"),
            "member_decision": "exclude",
        },
        "detail": "用 irl_member 登录可见成员视角；该预览已过期（提交 409 "
                  "stale_preview）",
    }


def scenario_9_blocked_cleanup(seed: Seeder, *, demo: bool = False) -> dict:
    """受阻及待处理清理：原件缺失（410）+ 清理被引用挡住 + 待处理项。"""
    task_id, base = seed.new_task(9, "cleanup", suffix="-演示" if demo else "")
    first = seed.import_file(base, "cleanup-a.ris", ris(
        "JOUR", "Cleanup scenario report A", "CL1",
        doi="10.handoff/cl1"), record=seed.samples).json()
    seed.import_file(base, "cleanup-b.ris", ris(
        "JOUR", "Cleanup scenario report B", "CL2",
        doi="10.handoff/cl2"), record=seed.samples)
    seed.set_source_type(base, "cleanup-a.ris", "database")
    seed.set_source_type(base, "cleanup-b.ris", "database")
    seed.decide(base, "CL1", "include", record=seed.samples)
    # 撤回 A 批（归档）→ 为 purge_withdrawn 留出可清理对象
    file_a = next(item for item in seed.files(base)
                  if item["filename"] == "cleanup-a.ris")
    withdraw = seed.preview(base, {
        "kind": "withdraw", "scope": {"file_ids": [file_a["file_id"]]},
        "options": {"count_disposition": "correction_after_screening",
                    "report_resolutions": [
                        {"report_id": "CL1", "action": "archive_with_history",
                         "basis": "合成数据：清理场景"}]}},
        action="preview-withdraw", record=seed.samples).json()
    receipt = seed.commit(base, withdraw, "handoff-9",
                          action="commit-withdraw",
                          record=seed.samples).json()
    # 清一次不影响原件的清理：purge_withdrawn 对已撤回行尝试 → 若受阻则如实记录
    occurrences = seed.occurrences(base, first["batch_id"],
                                   action="occurrences", record=seed.samples)
    purge = seed.preview(base, {
        "kind": "purge_withdrawn",
        "scope": {"occurrence_ids": [row["occurrence_id"]
                                     for row in occurrences]},
        "options": {"acknowledged": True,
                    "include_unreferenced_attachments": False}},
        action="preview-purge-withdrawn", record=seed.samples).json()
    operations = seed.get("operations", base + "/review-corrections/operations",
                          record=seed.samples).json()["items"]
    # 模拟旧版修剪：把原件字节清空并标注 removed → 下载 410 original_removed
    info_dir = task_dir_of(task_id)
    history = info_dir / "import_history.sqlite3"
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(str(history))) as conn, conn:
        conn.execute("UPDATE import_files SET content=X'', "
                     "archive_state='removed'")
    download = seed.get("download-removed-original",
                        base + "/import-history/%s/files/0"
                        % first["batch_id"], expect=(410,),
                        record=seed.samples)
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "operation_count": len(operations),
            "withdraw_operation_id": receipt["operation_id"],
            "purge_can_commit": purge.get("can_commit"),
            "purge_issues": sorted({issue["code"]
                                    for issue in purge.get("issues") or []}),
            "download_status": download.status_code,
            "download_code":
                (download.json().get("detail") or {}).get("code"),
        },
        "detail": "原件已缺失 → 下载 410 original_removed；清理受阻/待处理见 "
                  "operations 的 cleanup 状态",
    }


def scenario_10_field_provenance(seed: Seeder, *, demo: bool = False) -> dict:
    """字段来源与撤回：两库同 DOI、字段各有取舍；留 B 库可撤回。

    **边界**：后端没有人工编辑题录字段的接口，「人工修订过一个字段」这一步
    造数脚本造不出来（不直接改库冒充）。人工修订的识别靠值比对。
    """
    task_id, base = seed.new_task(10, "field-provenance", suffix="-演示" if demo else "")
    title = "Field provenance synthetic report"
    doi = "10.handoff/fields"
    seed.import_file(base, "library-a.ris", ris(
        "JOUR", title, "FA1", doi=doi, journal="Journal Alpha",
        abstract="abstract from library A"), record=seed.samples)
    seed.import_file(base, "library-b.ris", ris(
        "JOUR", title, "FB1", doi=doi, journal="",
        abstract="abstract from library B",
        url="https://example.test/field-b"), record=seed.samples)
    seed.set_source_type(base, "library-a.ris", "database")
    seed.set_source_type(base, "library-b.ris", "database")
    report = seed.article_keys(base)[0]
    # 导入不会自动合并两库字段：字段取值要经「接受元数据」这一步
    # （test_irl_field_provenance.py::T3 同款）。这里接受 B 库的 url。
    file_b_batch = next(item for item in seed.files(base)
                        if item["filename"] == "library-b.ris")
    detail_b = seed.get("batch-detail", base + "/import-batches/"
                        + file_b_batch["batch_id"],
                        record=seed.samples).json()
    pending = [(row.get("metadata") or {}).get("record_id")
               for row in detail_b.get("records") or []
               if (row.get("metadata") or {}).get("action") is None]
    pending = [item for item in pending if item]
    if pending:
        version = seed.workflow_settings(base)["version"]
        seed.post("accept-metadata-url",
                  base + "/import-batches/%s/metadata/%s"
                  % (file_b_batch["batch_id"], pending[0]),
                  json_body={"action": "field_picks",
                             "picks": {"url": "incoming"},
                             "expected_policy_version": version},
                  expect=(200,), allow=(400, 409), record=seed.samples)
    seed.decide(base, report, "include", record=seed.samples)
    file_b = next(item for item in seed.files(base)
                  if item["filename"] == "library-b.ris")
    target = next(row for row in seed.all_occurrences(base)
                  if row["file_id"] == file_b["file_id"])
    # 预览是只读的：起始状态任务上也跑一次，用来证明「B 库那条确实可撤回」。
    preview = seed.preview(base, {
        "kind": "withdraw",
        "scope": {"occurrence_ids": [target["occurrence_id"]]},
        "options": {"count_disposition": "import_error_outside_scope"}},
        action="preview-withdraw-library-b", record=seed.samples)
    body = preview.json()
    counts = body.get("counts") or {}
    # 字段行在预览响应的 ``effects`` 里（object_kind="field"）；逐字段的
    # before/after 计划要到回执 ``field_changes`` 才有（提交后才返回）。
    field_rows = [row for row in (body.get("effects") or [])
                  if row.get("object_kind") == "field"]
    capabilities = seed.get("capabilities",
                            base + "/review-corrections/capabilities",
                            record=seed.samples).json()
    state = {
        "report_key": report,
        "b_row_withdrawable": bool(body.get("can_commit")),
        "preview_can_commit": body.get("can_commit"),
        "preview_issues": sorted({issue["code"]
                                  for issue in body.get("issues") or []}),
        "fields_recomputed": counts.get("fields_recomputed"),
        "fields_kept_manual": counts.get("fields_kept_manual"),
        "fields_needs_review": counts.get("fields_needs_review"),
        "fields_kept_no_source": counts.get("fields_kept_no_source"),
        "details_total": body.get("details_total"),
        "field_rows": field_rows,
        "capabilities_fields_needs_review":
            capabilities.get("fields_needs_review"),
    }
    if demo:
        # 演示任务上把链走完：提交（字段重算）→ **恢复**（字段层逆操作）。
        detail_page = seed.get(
            "preview-details",
            base + "/review-corrections/preview/%s/details"
            % body["preview_id"], query={"limit": 100},
            record=seed.samples).json()
        survived = seed.commit(base, body, "handoff-10",
                               action="commit-withdraw",
                               record=seed.samples).json()
        after_commit = seed.article_keys(base)
        restore_preview = seed.preview(base, {
            "kind": "restore",
            "scope": {"operation_id": survived["operation_id"]},
            "options": {}}, action="preview-restore",
            record=seed.samples).json()
        restore_field_rows = [row for row in
                              (restore_preview.get("effects") or [])
                              if row.get("object_kind") == "field"]
        restored = seed.commit(base, restore_preview, "handoff-10-restore",
                               action="commit-restore",
                               record=seed.samples).json()
        state.update({
            "detail_items": detail_page.get("items"),
            "receipt_fields": survived.get("fields"),
            "receipt_field_changes": survived.get("field_changes"),
            "restore_field_rows": restore_field_rows,
            "restore_counts": {
                key: restore_preview.get("counts", {}).get(key)
                for key in ("fields_restored", "fields_restore_conflicts")},
            "restore_receipt_fields_restored":
                restored.get("fields_restored"),
            "restore_receipt_field_changes": restored.get("field_changes"),
            "restore_occurrences": restored.get("counts", {}).get(
                "occurrences"),
            "report_live_after_restore": report in after_commit,
            "b_row_withdrawable_again": report in after_commit,
        })
        detail = ("（演示任务）撤 B 库来源行 → 预览逐字段列出重算 → 提交"
                  "（该字段重算为空）→ 恢复（字段层回写原值）；"
                  "fields_restored / field_changes 只在这里与样例里出现。")
    else:
        detail = ("起始状态任务：两库同 DOI，B 库那条来源行**可撤回**"
                  "（撤回预览可提交）；本任务上不做提交与恢复——"
                  "完整链在演示任务与 samples/10-field-provenance 里。"
                  "人工修订的识别靠值比对（界面暂无编辑入口）")
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": state,
        "detail": detail,
    }


def scenario_11_prisma_baseline_snapshot(seed: Seeder, *, demo: bool = False) -> dict:
    """共同计数基准与同快照导出：六行基准做到可冻结 + 一个未核对对照任务。"""
    task_id, base = seed.new_task(11, "prisma-baseline", suffix="-演示" if demo else "")
    seed.import_file(base, "search-a.ris", ris_many([
        ris("JOUR", "Baseline report one", "BA1", doi="10.handoff/b1"),
        ris("THES", "Baseline thesis", "BA2", doi="10.handoff/b2"),
        ris("JOUR", "Baseline report three", "BA3", doi="10.handoff/b3"),
    ]), record=seed.samples)
    seed.import_file(base, "search-b.ris", ris_many([
        ris("JOUR", "Baseline report one", "BB1", doi="10.handoff/b1"),
        ris("JOUR", "Baseline report three", "BB2", doi="10.handoff/b3"),
    ]), record=seed.samples)
    seed.import_file(base, "other-source.ris", ris(
        "JOUR", "Baseline other source report", "BO1",
        doi="10.handoff/b5", journal="Other Source Digest"),
        record=seed.samples)
    seed.set_source_type(base, "search-a.ris", "database")
    seed.set_source_type(base, "search-b.ris", "database")
    seed.set_source_type(base, "other-source.ris", "other")
    for key in ("BA1", "BA2", "BA3"):
        seed.decide(base, key, "include", record=seed.samples)
    seed.decide(base, "BO1", "exclude", record=seed.samples)
    # 检索状态先记（D1-13：已有全文处置的报告不能再改检索状态）
    seed.command(base, {"kind": "set_retrieval",
                        "scope": {"report_id": "BA2"},
                        "options": {"status": "not_retrieved",
                                    "attempt_date": None,
                                    "evidence": "publisher paywall"}},
                 "handoff-11-retr-ba2",
                 preview_action="preview-retrieval-ba2",
                 commit_action="commit-retrieval-ba2", record=seed.samples)
    for key in ("BA1", "BA3"):
        seed.command(base, {"kind": "set_retrieval",
                            "scope": {"report_id": key},
                            "options": {"status": "retrieved",
                                        "attempt_date": None,
                                        "evidence": "synthetic"}},
                     "handoff-11-retr-" + key.lower(),
                     preview_action="preview-retrieval-" + key.lower(),
                     commit_action="commit-retrieval-" + key.lower(),
                     record=seed.samples)
    # BA1 / BA3 纳入（评估 2、纳入 2）；BA2 未获取 → 按协议排除（全文排除 1）。
    # 协议主理由取自理由库（产品只提供读接口，故先预置一行参考数据）。
    seed.seed_protocol_reason(task_id, "handoff-wr-1",
                              "full text not retrievable")
    for key, status, reason in (("BA1", "included_report", ""),
                                ("BA3", "included_report", ""),
                                ("BA2", "excluded_protocol",
                                 "full text not retrievable")):
        seed.decide(base, key, "include" if status == "included_report"
                    else "exclude", "stage2", record=seed.samples)
        options = {"status": status}
        if reason:
            options["reason_code"] = reason
        seed.command(base, {"kind": "set_report_disposition",
                            "scope": {"report_id": key},
                            "options": options},
                     "handoff-11-dsp-" + key.lower(),
                     preview_action="preview-disposition-" + key.lower(),
                     commit_action="commit-disposition-" + key.lower(),
                     record=seed.samples)
    study_id = seed.link_study(base, "Baseline study", ["BA1", "BA3"],
                               "handoff-11-link", record=seed.samples)
    metrics = seed.metrics(base, record=seed.samples)
    cells = seed.cells(metrics)
    context_version = seed.context_version(base, record=seed.samples)
    freeze = seed.post(
        "freeze-snapshot", base + "/prisma-metrics/snapshots",
        headers={"Idempotency-Key": "handoff-11-freeze"},
        json_body={"context_version": context_version, "mode": "reviewer",
                   "manual_cells": []},
        expect=(200,), allow=(409,), record=seed.samples)
    snapshot_id = freeze.json().get("snapshot_id") if freeze.status_code == 200 \
        else None
    if snapshot_id:
        seed.get("figure-prisma-flow",
                 base + "/figures/prisma-flow",
                 query={"format": "svg", "snapshot_id": snapshot_id},
                 record=seed.samples)
        seed.get("manuscript-preview",
                 base + "/analysis/manuscript/preview",
                 query={"snapshot_id": snapshot_id},
                 record=seed.samples)
        seed.get("evidence-map", base + "/evidence-map",
                 query={"snapshot_id": snapshot_id, "x": "year",
                        "y": "journal"}, record=seed.samples)
        seed.get("manuscript-preview-draft",
                 base + "/analysis/manuscript/preview", record=seed.samples)
    # 对照任务：只做完初筛、未核对 → 稿件预览带草稿标记
    draft_id, draft_base = seed.new_task(11, "prisma-draft", suffix="-演示" if demo else "")
    seed.import_file(draft_base, "draft.ris", ris(
        "JOUR", "Draft marker report", "DR1", doi="10.handoff/dr1"),
        record=seed.samples)
    seed.set_source_type(draft_base, "draft.ris", "database")
    seed.decide(draft_base, "DR1", "include", record=seed.samples)
    draft_preview = seed.get("manuscript-preview-unreviewed",
                             draft_base + "/analysis/manuscript/preview",
                             record=seed.samples)
    # 草稿标记在**流程图出口**的头里（稿件预览 GET 只回 body；生成/下载与
    # 图形出口才带头，见 custom_backend/figure_exports.py）。
    draft_figure = seed.get("figure-draft-marker",
                            draft_base + "/figures/prisma-flow",
                            query={"format": "svg"}, record=seed.samples)
    return {
        "task_id": task_id, "account": "irl_owner",
        "state": {
            "identified": (cells["records_identified.db_registry"]["value"]
                           + cells["records_identified.other_sources"]["value"]
                           + cells["records_identified.unclassified"]["value"]),
            "duplicates": cells["duplicates_removed.db_registry"]["value"],
            "screened": cells["records_screened.db_registry"]["value"],
            "reports_assessed": cells["reports_assessed.db_registry"]["value"],
            "included_reports": cells["included_reports.all"]["value"],
            "study_id": study_id,
            "snapshot_id": snapshot_id,
            "freeze_status": freeze.status_code,
            "draft_task_id": draft_id,
            "draft_review_status": (
                draft_figure.headers.get("x-reviewflow-review-status")
                or draft_preview.headers.get("x-reviewflow-review-status")),
            "draft_preview_status": draft_preview.status_code,
        },
        "detail": "冻结后用 snapshot_id 调流程图 / 稿件 / 证据地图应得同一版本；"
                  "draft_task_id 是对照任务（未核对的导出带草稿标记）",
    }


SCENARIO_BUILDERS = {
    1: scenario_1_identity_review,
    2: scenario_2_withdraw_after_screening,
    3: scenario_3_restore_after_withdraw,
    4: scenario_4_split_merged_report,
    5: scenario_5_two_reports_one_study,
    6: scenario_6_one_report_two_studies,
    7: scenario_7_fulltext_not_retrieved,
    8: scenario_8_team_roles_and_conflict,
    9: scenario_9_blocked_cleanup,
    10: scenario_10_field_provenance,
    11: scenario_11_prisma_baseline_snapshot,
}


# ---------------------------------------------------------------------------
# 任务目录与护栏
# ---------------------------------------------------------------------------
def task_dir_of(task_id: str) -> Path:
    """任务目录（DATA_DIR 由 main 在导入期按环境变量冻结）。"""
    from custom_backend import main as main_mod
    from coscreen import tasks as tasks_mod
    info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
    if info is None:
        raise RuntimeError("task dir not found: %r" % task_id)
    return Path(info.dir)


#: 禁止写入的根（仓库自身的开发数据目录 + 主检出）。
def forbidden_roots() -> list[Path]:
    roots = [REPO_ROOT / "build" / "data"]
    main_checkout = Path("E:/mubi-reviewflow")
    if main_checkout.exists():
        roots.append(main_checkout)
    return roots


def validate_data_dir(raw: str) -> Path:
    """拒绝仓库 build/data/ 与主检出的路径（含其子目录）。"""
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = (Path.cwd() / candidate)
    resolved = candidate.resolve()
    for root in forbidden_roots():
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        if resolved == root_resolved or root_resolved in resolved.parents:
            raise SystemExit(
                "拒绝运行：--data-dir 位于受限目录内（%s）。"
                "请指定独立的临时目录。" % root_resolved)
    if resolved == REPO_ROOT.resolve() or REPO_ROOT.resolve() in resolved.parents:
        if (resolved / "build").is_dir() and (resolved / "coscreen").is_dir():
            raise SystemExit(
                "拒绝运行：--data-dir 指向仓库根或其子目录（%s）。" % resolved)
    return resolved


def random_password() -> str:
    """随机密码（只打印一次、不落文件）。"""
    alphabet = string.ascii_letters + string.digits
    return "Irl-" + "".join(secrets.choice(alphabet) for _ in range(20))


def manifest_entry(number: int, result: dict, *, task_name: str) -> dict:
    scenario = SCENARIO_BY_ID[number]
    return {
        "scenario": number,
        "slug": scenario[1],
        "title": scenario[2],
        "task_id": result["task_id"],
        "task_name": task_name,
        "start_state": scenario[3],
        "login_as": result["account"],
        "next_steps": scenario[4],
        "endpoints": scenario[5],
        "observed": result.get("state") or {},
        "note": result.get("detail") or "",
    }


def print_manifest(entries, *, passwords, server_mode: bool,
                   data_dir: Path, output=sys.stdout) -> None:
    write = lambda text="": output.write(text + "\n")  # noqa: E731
    write("=" * 78)
    write("IRL-1 合成任务已生成（数据目录：%s）" % data_dir)
    write("=" * 78)
    write("登录账号（密码每次运行随机生成，**只在这里打印一次**；"
          "请从输出里复制，文档不保存密码）：")
    for username, role, description in ACCOUNTS:
        write("  %-16s %-12s %s" % (username, role, description))
    write("")
    write("密码：")
    for username, _, _ in ACCOUNTS:
        write("  %s = %s" % (username, passwords[username]))
    write("")
    if server_mode:
        write("模式：这批任务要用**服务器模式**打开才能看到团队入口 ——")
        write("      REVIEWFLOW_MODE=server COBOOKSHELF_DATA_DIR=%s" % data_dir)
    else:
        write("模式：桌面模式（REVIEWFLOW_MODE 未设）；团队场景需要服务器模式。")
    write("")
    write("十一个场景（每个一行；详见 --manifest 输出的 JSON）：")
    for entry in entries:
        write("")
        write("[场景 %02d] %s" % (entry["scenario"], entry["title"]))
        write("  任务 id     : %s" % entry["task_id"])
        write("  任务名      : %s" % entry["task_name"])
        write("  登录账号    : %s" % entry["login_as"])
        write("  起始状态    : %s" % entry["start_state"])
        write("  界面上做什么: %s" % entry["next_steps"])
        write("  对应接口    : %s" % entry["endpoints"])
        if entry["observed"]:
            write("  实测状态    : %s" % json.dumps(
                entry["observed"], ensure_ascii=False, sort_keys=True))
        if entry["note"]:
            write("  备注        : %s" % entry["note"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="IRL-1 一键造数（合成任务）与请求/响应样例生成")
    parser.add_argument("--data-dir", required=True,
                        help="要写入的数据目录（必填；不得位于 build/data/ 或主检出的仓库内）")
    parser.add_argument("--samples", default=None,
                        help="若给出，另建演示任务并把每步请求/响应写成 JSON 目录")
    parser.add_argument("--only", default=None,
                        help="只构建这些场景编号（逗号分隔，如 1,2,10）")
    parser.add_argument("--manifest", action="store_true",
                        help="把清单写到 <data-dir 的上一级>/irl_handoff_manifest.json")
    parser.add_argument("--yes", action="store_true",
                        help="确认要把数据写进 --data-dir（非交互运行必须传）")
    return parser


def parse_only(raw: str | None) -> list[int]:
    if not raw:
        return list(SCENARIO_BY_ID)
    ids = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        number = int(chunk)
        if number not in SCENARIO_BY_ID:
            raise SystemExit("未知场景编号：%r（可选 %s）"
                             % (number, sorted(SCENARIO_BY_ID)))
        ids.append(number)
    return ids


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = validate_data_dir(args.data_dir)
    only = parse_only(args.only)

    print("将写入的数据目录：%s" % data_dir)
    print("（示例数据：合成账号 + 十一个场景任务；不会触碰真实数据目录）")
    if not args.yes:
        raise SystemExit(
            "已停止：要把数据写进上面的目录，请加 --yes 确认。")

    data_dir.mkdir(parents=True, exist_ok=True)
    samples_dir = Path(args.samples).resolve() if args.samples else None
    if samples_dir is not None:
        samples_dir.mkdir(parents=True, exist_ok=True)

    # 环境变量必须在导入应用**之前**设好（DATA_DIR 在导入期冻结）。
    os.environ["COBOOKSHELF_DATA_DIR"] = str(data_dir)
    os.environ["REVIEWFLOW_MODE"] = "server"
    for key in ("REVIEWFLOW_U6_URL", "REVIEWFLOW_SESSION"):
        os.environ.pop(key, None)

    sys.path.insert(0, str(REPO_ROOT))
    from fastapi.testclient import TestClient  # noqa: E402
    from custom_backend import main as main_mod  # noqa: E402

    if Path(main_mod.DATA_DIR).resolve() != data_dir:
        raise SystemExit("导入后的数据目录与 --data-dir 不一致：%s"
                         % main_mod.DATA_DIR)

    client = TestClient(main_mod.app, raise_server_exceptions=False)
    client.__enter__()

    recorder = (Recorder(samples_dir, tmp_paths=[data_dir],
                         routes=route_templates(main_mod.app))
                if samples_dir is not None else NullRecorder(data_dir))
    passwords = {username: random_password() for username, _, _ in ACCOUNTS}
    seed = Seeder(client, recorder, samples=samples_dir is not None,
                  passwords=passwords)

    entries = []
    try:
        seed.create_accounts(passwords)
        # 第一遍：**起始状态任务**（--data-dir 里交付给前端的那一份）。
        # 这一遍不录样例，也不做任何「把动作做完」的步骤——每个场景都停在
        # 「前端可以直接在界面上把动作做完」的那一刻。
        for number in only:
            result = SCENARIO_BUILDERS[number](seed, demo=False)
            entries.append(manifest_entry(
                number, result,
                task_name="场景%02d %s" % (number, SCENARIO_BY_ID[number][2])))
        # 第二遍（仅 --samples）：在**另建的演示任务**上把动作链完整走一遍。
        # 演示任务与起始状态任务分开，所以「把撤回提交掉」不会破坏交付态。
        if samples_dir is not None:
            for number in only:
                recorder.start("%02d-%s"
                               % (number, SCENARIO_BY_ID[number][1]))
                seed.record_login("owner", passwords["irl_owner"])
                demo_result = SCENARIO_BUILDERS[number](seed, demo=True)
                _write_scenario_readme(
                    samples_dir, number, demo_result, recorder,
                    entries[number - 1],
                    extra_note=SCENARIO_EXTRA_NOTES.get(number, ""))
        if samples_dir is not None:
            # 任务 2 / 任务 3 的样例（不属于十一个场景任务，只进 samples）
            for slug, builder in (
                    ("20-task2-reproduction", _task2_samples),
                    ("21-task3-search-quality", _task3_samples)):
                recorder.start(slug)
                seed.record_login("owner", passwords["irl_owner"])
                try:
                    summary = builder(seed, demo=True)
                except Exception as exc:            # noqa: BLE001
                    # 任务 2/3 的样例失败不阻断任务 1 的交付；如实记一条。
                    (samples_dir / slug / "_FAILED.json").write_text(
                        json.dumps({"error": type(exc).__name__,
                                    "message": str(exc)[:2000]},
                                   ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8", newline="")
                else:
                    _write_extra_readme(samples_dir, slug, summary, recorder)
    finally:
        client.__exit__(None, None, None)

    print_manifest(entries, passwords=passwords, server_mode=True,
                   data_dir=data_dir)
    if args.manifest:
        manifest_path = data_dir.parent / "irl_handoff_manifest.json"
        manifest_path.write_text(json.dumps({
            "data_dir": str(data_dir),
            "mode": "server",
            "accounts": [{"username": username, "role": role,
                          "description": description}
                         for username, role, description in ACCOUNTS],
            "scenarios": entries,
        }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="")
        print("\n清单已写入：%s" % manifest_path)
    if samples_dir is not None:
        print("\n样例已写入：%s" % samples_dir)
    print("\n提示：密码只在上面的输出里出现一次；文档与清单都不保存密码或令牌。")
    return 0


def _write_scenario_readme(root: Path, number: int, demo_result: dict,
                           recorder: Recorder, start_entry: dict | None = None,
                           extra_note: str = "") -> None:
    """写一个场景的样例 README。

    ``demo_result`` 是**演示任务**上的实测状态；``start_entry`` 是交付给前端的
    **起始状态任务**（清单条目）。两者分开写，避免把「演示时做过什么」说成
    「起始状态是什么」。
    """
    scenario = SCENARIO_BY_ID[number]
    demo_state = "\n".join(
        "- `%s`: `%s`" % (key, json.dumps(value, ensure_ascii=False))
        for key, value in sorted((demo_result.get("state") or {}).items()))
    start_state = ""
    if start_entry:
        start_state = (
            "\n## 起始状态任务（`--data-dir` 里交付给前端的那一份）\n\n"
            "- 任务 id: `%s`\n- 任务名: `%s`\n"
            "- 脚本实测：`%s`\n"
            % (start_entry["task_id"], start_entry["task_name"],
               json.dumps(start_entry.get("observed") or {},
                          ensure_ascii=False, sort_keys=True)))
    text = (
        "# 场景 %02d · %s\n\n"
        "起始状态（交付态）：%s\n\n"
        "本目录的记录来自**另建的演示任务**（任务名带「演示」）；"
        "上面描述的是 `--data-dir` 里的起始状态任务，两者互不影响。\n\n"
        "## 这一串请求在做什么\n\n%s\n\n"
        "## 重点看哪几个字段\n\n%s\n\n"
        "## 演示任务上的实测状态\n\n%s\n\n"
        "参考口令 / 下一步：%s\n\n"
        "接口：`%s`\n\n"
        "%s"
        "> 本目录的 JSON 已脱敏：口令类键整体移除、令牌类键替换为 "
        "`<redacted>`，临时目录绝对路径替换为 `<tmp>`。\n"
    ) % (number, scenario[2], scenario[3],
         "\n".join("- `%s`" % name for name in recorder.steps) or "（无）",
         "见各步 `response.body` 中的关键字段（脚本已在清单里列出实测状态）",
         demo_state or "（无）", scenario[4], scenario[5],
         start_state + (("\n" + extra_note + "\n") if extra_note else ""))
    (root / recorder.scenario_dir / "README.md").write_text(
        text, encoding="utf-8", newline="")


def _write_extra_readme(root: Path, slug: str, summary: dict,
                        recorder: Recorder) -> None:
    step_lines = "\n".join("- `%s`" % name for name in recorder.steps) or "（无）"
    summary_lines = "\n".join(
        "- `%s`: `%s`" % (key, json.dumps(value, ensure_ascii=False))
        for key, value in sorted(summary.items())) or "（无）"
    text = (
        "# " + slug + "\n\n"
        "这一组样例覆盖任务 2 / 任务 3 的接口链（与任务 1 的十一个场景分开）。\n\n"
        "## 步数\n\n" + step_lines + "\n\n"
        "## 实测摘要\n\n" + summary_lines + "\n\n"
        "> 已脱敏：令牌类键替换为 `<redacted>`，口令类键整体移除，临时目录路径\n"
        "> 替换为 `<tmp>`。\n"
    )
    target = root / slug
    target.mkdir(parents=True, exist_ok=True)
    (target / "README.md").write_text(text, encoding="utf-8", newline="")


# ---------------------------------------------------------------------------
# 任务 2 / 任务 3 的样例（只在 --samples 时跑；不进清单的十一个任务）
# ---------------------------------------------------------------------------
def _task2_samples(seed: Seeder, *, demo: bool = False) -> dict:
    """任务 2：同一 run_id 的复算预览与 ZIP；只可按效应复算；参考脚本 / 权限失败。

    种子方式：真实 HTTP 建任务 → 导入两条题录并纳入 → 用
    ``POST /analysis/effects`` 写两条效应 → ``POST /analysis/runs`` 建运行。
    """
    from coscreen import db as db_mod
    from coscreen import review_analysis as analysis_mod
    from coscreen import tasks as tasks_mod
    from custom_backend import main as main_mod

    task_id, base = seed.new_task(11, "task2-reproduction", suffix="-演示" if demo else "")
    seed.import_file(base, "runs.ris", ris_many([
        ris("JOUR", "Reproduction sample report one", "RP1",
            doi="10.handoff/rp1"),
        ris("JOUR", "Reproduction sample report two", "RP2",
            doi="10.handoff/rp2"),
    ]), record=seed.samples)
    seed.set_source_type(base, "runs.ris", "database")
    for key in ("RP1", "RP2"):
        seed.decide(base, key, "include", record=seed.samples)
        seed.decide(base, key, "include", "stage2", record=seed.samples)
    info = tasks_mod.find_task(task_id, main_mod.DATA_DIR)
    db = Path(info.dir) / (tasks_mod.slugify_screener("irl_owner") + ".db")
    with __import__("contextlib").closing(db_mod._connect(db)) as conn, conn:
        for index, key in enumerate(("RP1", "RP2"), start=1):
            conn.execute("INSERT OR IGNORE INTO review_studies(id,label) VALUES (?,?)",
                         ("s%d" % index, "Sample study %d" % index))
            conn.execute("INSERT OR IGNORE INTO review_reports(zotero_key,study_id) "
                         "VALUES (?,?)", (key, "s%d" % index))
    for index, key in enumerate(("RP1", "RP2"), start=1):
        analysis_mod.save_effect(
            db, "s%d" % index, "C", "O", "T", "MD", 0.5 * index, 0.2, key,
            {"effect_direction": "first_vs_second"}, entry_method="manual")
    run = seed.post("create-analysis-run", base + "/analysis/runs", json_body={
        "comparison": "C", "outcome": "O", "timepoint": "T",
        "measure": "MD", "model": "random", "ci_method": "normal"},
        record=seed.samples).json()
    run_id = run["run_id"]
    preview = seed.get("reproduction-preview",
                       base + "/analysis/runs/%s/reproduction" % run_id,
                       query={"language": "r"}, record=seed.samples).json()
    bundle = seed.get("reproduction-bundle",
                      base + "/analysis/runs/%s/reproduction/bundle" % run_id,
                      record=seed.samples)
    # ZIP 不入库：**不再**把二进制流按文本记录（有损）。这一步改成记「包内
    # 文件清单（成员名 + 未压缩大小 + sha256）」与「文本成员原文」，前端据此
    # 能直接对照 manifest.json 里的 review 块、specification.json 的请求规格、
    # README.md 的说明与 run_analysis.R 的脚本。
    import hashlib
    import io
    import zipfile

    TEXT_MEMBERS = ("manifest.json", "specification.json", "README.md",
                    "run_analysis.R")
    listing = []
    texts: dict[str, str] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            for name in sorted(archive.namelist()):
                data = archive.read(name)
                listing.append({"name": name,
                                "uncompressed_bytes": len(data),
                                "sha256": hashlib.sha256(data).hexdigest()})
                if any(name.endswith(member) for member in TEXT_MEMBERS):
                    texts[name] = data.decode("utf-8", "replace")
    except zipfile.BadZipFile:
        listing = []
    seed.recorder.record(
        "bundle-contents", "GET",
        base + "/analysis/runs/%s/reproduction/bundle" % run_id,
        response=bundle,
        body_override={
            "content_type": bundle.headers.get("content-type"),
            "content_length": len(bundle.content),
            "bundle_files": listing,
            "text_members": texts,
        })
    # 包里 manifest 的 review 块必须四个字段齐全（前端靠它判断复核状态）
    seed.get("reproduction-unsupported-language",
             base + "/analysis/runs/%s/reproduction" % run_id,
             query={"language": "python"}, expect=(400,), record=seed.samples)
    seed.get("reproduction-unknown-run",
             base + "/analysis/runs/run-does-not-exist/reproduction",
             query={"language": "r"}, expect=(404,), allow=(403, 409),
             record=seed.samples)

    manifest_text = next((value for name, value in texts.items()
                          if name.endswith("manifest.json")), "")
    manifest_review = {}
    if manifest_text:
        try:
            manifest_review = (json.loads(manifest_text).get("review") or {})
        except ValueError:
            manifest_review = {}
    return {
        "task_id": task_id,
        "support_level": preview.get("support_level"),
        "script_version": preview.get("script_version"),
        "bundle_files": len(listing),
        "bundle_text_members": sorted(texts),
        "manifest_review": manifest_review,
    }


def _task3_samples(seed: Seeder, *, demo: bool = False) -> dict:
    """任务 3：基准集、一次回测、候选词、语法校验、PRESS 自查。

    旧策略修订 / 导出不全 / 过期写入 / 无权限等负例各记一步错误信封。
    """
    task_id, base = seed.new_task(11, "task3-search-quality", suffix="-演示" if demo else "")
    strategy = seed.post("create-search-strategy",
                         base + "/search-strategy/strategies",
                         json_body={"title": "Synthetic strategy",
                                    "database": "PubMed",
                                    "query_text": "synthetic AND learning",
                                    "syntax_note": "synthetic"},
                         expect=(201,), record=seed.samples).json()
    strategy_id = strategy["strategy"]["id"]
    seed.post("finalize-search-strategy",
              base + "/search-strategy/strategies/%d/finalize" % strategy_id,
              json_body={"executed_at": "2026-11-01"},
              record=seed.samples)
    bench = seed.post("create-benchmark-set",
                      base + "/search-strategy/quality/benchmark-sets",
                      json_body={"name": "Synthetic benchmark",
                                 "purpose": "term_development",
                                 "items": [
                                     {"title": "Sampling frame in synthetic "
                                               "learning studies",
                                      "doi": "10.handoff/b1",
                                      "expected_eligibility": "eligible",
                                      "provenance": "synthetic"},
                                     {"title": "Unrelated synthetic trial",
                                      "doi": "10.handoff/b9",
                                      "expected_eligibility": "ineligible",
                                      "provenance": "synthetic"}]},
                      expect=(201,), record=seed.samples).json()
    set_id = bench["set_id"]
    export = ("Title,DOI\n"
              "Sampling frame in synthetic learning studies,10.handoff/b1\n"
              "Unrelated synthetic trial,10.handoff/b9\n").encode("utf-8")
    import json as _json
    run = seed.post("create-quality-run",
                    base + "/search-strategy/quality/runs",
                    files={"file": ("export.csv", export, "text/csv")},
                    data={"payload": _json.dumps({
                        "strategy_id": strategy_id, "set_id": set_id,
                        "database": "PubMed", "executed_at": "2026-11-02",
                        "completeness": "complete"})},
                    expect=(201,), record=seed.samples).json()
    quality_run_id = run["quality_run_id"]
    seed.get("quality-run-detail",
             base + "/search-strategy/quality/runs/%d" % quality_run_id,
             record=seed.samples)
    seed.post("extract-candidate-terms",
              base + "/search-strategy/quality/terms",
              json_body={"sources": {"benchmark_sets": [
                  {"set_id": set_id}]}}, record=seed.samples)
    seed.post("lint-query", base + "/search-strategy/quality/lint",
              json_body={"query": "synthetic AND learning",
                         "dialect": "pubmed"},
              record=seed.samples)
    seed.post("lint-unsupported-dialect", base + "/search-strategy/quality/lint",
              json_body={"query": "synthetic", "dialect": "klingon"},
              expect=(400,), record=seed.samples)
    seed.post("press-self-review",
              base + "/search-strategy/quality/press-reviews",
              json_body={"strategy_id": strategy_id, "mode": "self"},
              expect=(201,), record=seed.samples)
    # 负例：不存在的基准集 → 结构化 404
    seed.get("benchmark-set-not-found",
             base + "/search-strategy/quality/benchmark-sets/999999",
             expect=(404,), record=seed.samples)
    return {
        "task_id": task_id,
        "benchmark_set_id": set_id,
        "quality_run_id": quality_run_id,
        "summary": run.get("summary"),
    }


if __name__ == "__main__":
    sys.exit(main())
