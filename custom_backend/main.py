"""Co-Bookshelf FastAPI 后端（custom_backend.main:app）。

把 coscreen 包的真实功能映射为带鉴权的 REST API：

- 认证：JWT（HS256，24h）+ bcrypt 用户表（custom_backend/auth.py）；
- 除 /api/auth/login、/api/auth/register、/api/health 外，全部端点要求
  ``Authorization: Bearer <token>``；
- 输入校验：Pydantic 模型（422）+ 业务层 ValueError（400/409）；
- 上传：magic bytes + 扩展名白名单 + 100MB 上限 + 文件名清洗（security.py）；
- 错误：全局兜底只回 500 通用文案，完整堆栈仅记服务端日志；
- 路径：任务/文件路径一律由服务端从白名单目录构造，并做 realpath 逃逸校验；
- 数据目录：``data/``（环境变量 ``COBOOKSHELF_DATA_DIR`` 覆盖，供测试隔离）。

生产部署：uvicorn 应置于 nginx/Caddy 等 TLS 反向代理之后（HTTPS 终止在代理层），
例如::

    uvicorn custom_backend.main:app --host 0.0.0.0 --port 8613 --no-proxy-headers
    # R6-S1：--no-proxy-headers 保证 request.client.host 恒为直连对端（见 custom_backend/start.sh 注释）。
    # r6 #41/#43（注释降级声明）：限流计数、SSE 事件票据、任务列表读互斥
    # 均为**进程内**状态，生产示例去掉 --workers 2 改单 worker（官方启动器
    # build/launcher.py / start.sh 即单进程）——多 worker 下票据跨 worker
    # 无效（换票与连流分落两 worker 时 401）、限流阈值按**进程数放大且方向
    # 是放宽**（N 个 worker ⇒ 同一来源合计 N×5 次/分钟，攻击者得利）、
    # DELETE 看不到其他 worker 的在途列表读；确需多 worker 时上述互斥须由部署方
    # 自行承担或改为共享存储实现，不在本口径内。
"""

from __future__ import annotations

from typing import Annotated, Literal

import asyncio
import errno
import json
import hashlib
import csv
import io
import logging
import math
import os
import re
import shutil
import sqlite3
import time
import uuid
import tempfile
import threading
import traceback
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import pandas as pd
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, StrictBool, StrictStr
from starlette.concurrency import run_in_threadpool

from coscreen import coding as coding_mod
from coscreen import task_collaboration as collaboration_mod
from coscreen import review_analysis as analysis_mod
from coscreen import review_report_links as report_links_mod
from coscreen import advanced_analysis as advanced_mod
from coscreen import network_analysis as network_mod
from coscreen import dose_analysis as dose_mod
from coscreen import ipd_analysis as ipd_mod
from coscreen import config
from coscreen import db as db_mod
from coscreen import runtime_switches
from coscreen import import_history as import_history_mod
from coscreen import dta_analysis as dta_mod
from coscreen import qualitative_analysis as qual_mod
from coscreen import request_connections
from coscreen import request_memory
from coscreen import tasks as tasks_mod
from coscreen.pool_compatibility import NON_DIRECTIONAL_MEASURES
from coscreen.al.ranker import ActiveLearningRanker
# 仅类型导入：coscreen.al.svm 模块级零 sklearn 加载（延迟导入不变量）。
# ImportError 兜底：svm.py 被回退（无该符号）时 app 必须仍可导入——
# 撤修复红证要以干净的 failed/200 形态复现，而非 ImportError 收集错误。
try:
    from coscreen.al.svm import SingleClassTrainingError
except ImportError:  # pragma: no cover - 仅撤修复时可达
    SingleClassTrainingError = None
from coscreen.al.stop import current_streak as al_current_streak
from coscreen.al.stop import suggest_stop as al_suggest_stop
from coscreen.dedup import (
    find_duplicates,
    find_title_candidate_groups,
    normalize_title_candidate,
)
from coscreen.export import (
    export_articles_ris,
    export_coding_matrix,
    export_decisions,
    export_highlights_markdown,
    export_stage2_decisions,
    load_decisions_csv,
)
from coscreen.fulltext import (
    HighlightSourceChanged,
    get_fulltext,
    get_highlights_with_rects,
    get_stage2_progress,
    list_stage2_decisions,
    load_pdf_bytes,
    preview_pdf_matches,
    save_pdf,
    save_stage2,
    stage2_progress_without,
)
from coscreen.parsers import ParseError, parse_file
from coscreen.stats import (
    agreement_payload,
    exclusion_reason_distribution_multi,
    light_kappa,
    merge_coding,
    merge_decisions_multi,
    pairwise_kappa,
    summarize_coding,
    summarize_multi,
)
from coscreen.stats.prisma_form import (
    ATTRIBUTION,
    DB_SOURCE_TYPES,
    DTA_REASON_VOCABULARY,
    OTHER_SOURCE_TYPES,
    PrismaFormData,
    IdentifiedRow,
    ReasonRow,
    REVIEW_MODES,
    SOURCES_SCOPES,
    form_to_dict,
    form_json,
    prisma_form_dot,
    validate,
)
from coscreen.security import sanitize_component

from custom_backend import auth
from custom_backend import pilot_screening_api
from custom_backend import task_writes
from custom_backend.article_tags_api import article_tag_export_layout, tags_unavailable_error
from custom_backend.article_titles import article_titles
from custom_backend.article_catalog import forget_folder as forget_remembered_catalog
from custom_backend.list_projection import forget_folder as forget_remembered_lists
from custom_backend.events import BUS, notify_tasks_changed
from custom_backend.ranking_jobs import RankingJobs
from custom_backend.update_check import check_latest_release, current_version
from custom_backend.source_provenance import source_articles
from custom_backend.security import (
    AUTH_JSON_BODY_LIMIT_BYTES,  # noqa: F401  上限常量随模块口径导出
    MAX_UPLOAD_BYTES,  # noqa: F401  上限常量随模块口径导出
    TEXT_EXTENSIONS,
    AuthBodyLimitMiddleware,
    EventTicketStore,
    UploadRejected,
    UploadSizeLimitMiddleware,
    apply_security_headers,
    check_extension,
    check_pdf_bytes,
    check_text_bytes,
    clean_upload_name,
    cors_response_headers,
    is_within,
    login_limiter,
    rate_limit_key,
    stem_of,
)
from custom_backend.security import SecurityHeadersMiddleware
from coscreen.data_directory_lease import hold_data_directory

logger = logging.getLogger("cobookshelf.api")

# ---------------------------------------------------------------------------
# 应用与中间件
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.environ.get("COBOOKSHELF_DATA_DIR", "data"))
if os.environ.get("REVIEWFLOW_MODE") == "server" and not DATA_DIR.is_absolute():
    raise RuntimeError("Server mode requires an absolute COBOOKSHELF_DATA_DIR")

_DECISION_RE = re.compile(r"^(include|exclude|maybe)$")
_KEY_RE = re.compile(r"^[^/\\\x00]{1,300}$")            # zotero_key / 通用 id
_TASK_ID_RE = re.compile(r"^[^/\\\x00]{1,200}$")        # 任务目录名（find_task 再兜底）


def _cors_origins() -> list[str]:
    """CORS 白名单：环境变量 ``COBOOKSHELF_CORS_ORIGINS``（逗号分隔）。"""
    raw = os.environ.get(
        "COBOOKSHELF_CORS_ORIGINS",
        "http://localhost:8614,http://127.0.0.1:8614,"
        "http://localhost:8615,http://127.0.0.1:8615",
    )
    return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    with hold_data_directory(DATA_DIR):
        # 上一个进程没做完的后台导入如实标成「已中断」，页面看得到一句话说明。
        interrupted_by_restart(tasks_mod.tasks_root(DATA_DIR))
        with _app.state.abstract_translation.lifespan():
            yield


app = FastAPI(
    title="Co-Bookshelf API",
    version=current_version(),
    docs_url=None,
    redoc_url=None,
    openapi_url=None,  # 产品化：不对外暴露接口文档
    lifespan=_app_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    # 流程图选项的头与快照/状态头一样要让跨源前端读得到（回退提示靠它）。
    expose_headers=["X-ReviewFlow-Snapshot-Id", "X-ReviewFlow-Review-Status",
                    "X-ReviewFlow-Figure-Language", "X-ReviewFlow-Figure-Layout",
                    "X-ReviewFlow-Figure-Language-Fallback"],
    max_age=600,
)
app.add_middleware(SecurityHeadersMiddleware)


class TaskLockMiddleware:
    """请求期任务锁：``/api/tasks/{task_id}/**`` 处理期间持有 ``{taskId}.lock``。

    此前生产代码从不 acquire_task_lock，delete_task 的"任务被其他窗口使用"
    防线是死代码（审查 P1-3）。现按路径统一 acquire/release：另一存活后端
    进程正在处理同一任务时返回 409（同进程并发请求按引用计数共享一把锁，
    锁只在最后一个在途请求结束后释放）。

    - **U5-P1 锁别名**：锁键与锁文件一律用 ``find_task`` 解析出的规范
      ``info.task_id``（来自 task.json），Windows 上 ``task.`` 与 ``task``
      会解析到同一任务目录——URL 里的别名不再派生第二个锁文件；
    - **U5-P4 鉴权前置**：无有效 Bearer 凭据的请求**不取锁**直接放行给
      端点（由 require_user 统一回 401），消除未认证的 409 占用状态预言机
      与未认证锁文件操作；
    - **L-01 参与者前置（r7-lunafix）**：U5-P4 只挡了「未认证」——持**有效**
      JWT 的非参与者仍能在 require_user 发 403 之前按 URL task_id 取锁
      （请求体读取早于依赖鉴权，慢速小体即可长时间占锁，多进程部署下合法
      属主经另一进程得 409）。现取锁前先跑与 require_user **同一套**
      ``_task_visible_to`` 判定：检查不过（非参与者/不可见/legacy 口径/
      属主暂不可解析）一律不取锁、放行给下游 401/403/404/409/503 路径；
      合法参与者的取锁与 409 语义逐字不变。预检本身要读任务目录内的
      task.json 与 collaboration.db——计数在 ``find_task`` **之前**、与
      「删除中」判定**同临界区**按 URL task_id 登记 ``_precheck_readers``
      （DELETE 的读排空按本任务别名族等空：预检的文件句柄同样会让
      Windows 上 shutil.move 半删，R6-S2 三轮口径；不可见请求的计数保持
      贯穿下游——下游 require_user 会重开同样的任务文件），读放线程池
      执行（同步 SQLite 的 busy_timeout 不占事件循环）。
    - **U5-P2/R6-S2 在途计数（写口径）**：``inflight()`` 只统计**写方法**
      （POST/PUT/PATCH/DELETE）——此前把 GET 也计入，前端后台轮询进行中
      会让 DELETE 误报 409「任务有操作进行中」；DELETE 端点据此对同进程
      并发写操作（导入进行中删除任务）回 409；
    - **R6-S2 删除中标记**：DELETE 端点在检查在途计数**之前**先置
      ``deleting`` 标记（``_begin_delete``/``_end_delete``，进程内注册表），
      中间件对删除中任务的一切后续请求（含 GET）直接 409——收掉「检查
      通过到 shutil.move 之间」的窗口：此前暂停 move 期间并发 GET /articles
      仍 200、随后任务目录消失，并发导入可把数据写进已移入 .trash 的库。
      跨进程场景仍由锁文件互斥兜底（本进程 DELETE 全程持锁；**仅任务级
      请求**——全局列表读不取任务锁文件，见下条与 r6 #43 降级声明）；
    - **R6-S2 三轮（读排空 + 全局列表互斥）**：move 前有界排空在途**读**
      （读请求持 SQLite/文件句柄，Windows 上未排空即 move 会触发
      shutil.move 的 copytree+rmtree 回退半删）；全局 ``GET /api/tasks``
      列表按实际任务目录登记元数据和协作库读取。DELETE 只等待目标目录的
      列表读取。任务创建仍通过 ``try_enter_list_read`` 保护全注册表查重与任务初始化。
    - **r6 #43（注释降级声明）**：``_list_readers``/``_precheck_readers``/
      ``_held``/``_deleting`` 均为**进程内**状态——多 worker（uvicorn
      ``--workers``>1 / 多实例）部署下，DELETE 落在 A worker 时看不到
      B worker 的在途列表读（r6 用真实 2-worker uvicorn 实测：同一时刻
      A 读到 1、B 读到 0），且列表读不获取任务锁文件，「跨进程由锁文件
      兜底」对列表读不成立。官方部署形态为单进程（build/launcher.py 单
      uvicorn / start.sh），模块 docstring 生产示例亦已改单 worker；多
      worker 部署需自行接受该互斥缺口、改单 worker，或后续把列表读改为
      跨进程租约（独立工程，不在本轮）。
    """

    _PATH_RE = re.compile(r"^/api/tasks/([^/]+)")
    _WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
    #: 不在任何任务路径上、也不写任何任务数据的写路由（只是取一张事件流的票）。
    #: 其余不在任务路径上的写请求都让所有任务记住的结果作废
    #: （custom_backend.task_writes）；这几条每次打开页面都会发，不必算写入。
    _NO_TASK_DATA_ROUTES = frozenset({"/api/events/ticket"})
    #: DELETE 置 deleting 标记后等待在途**读**请求排空的上限秒数（评审二轮：
    #: 读请求持有 SQLite 文件句柄，不排空就在 Windows 上触发 shutil.move 的
    #: copytree+rmtree 回退——半删原目录 + .trash 全量副本 + 500）。
    READ_DRAIN_TIMEOUT = 5.0
    # 规范 task_id -> [在途请求数(全部方法), 锁路径, 在途写请求数]：
    # 同任务并发请求共享一把锁，最后一个在途请求结束时释放（无论谁最初
    # 获取）；第三位只计写方法，供 DELETE 端点与 coscreen 层删除防线使用。
    _held: dict[str, list] = {}
    # 删除进行中的规范 task_id（R6-S2）：置位期间中间件对该任务的一切
    # 请求（含 GET）回 409，move 完成或删除失败后清除。
    _deleting: set[str] = set()
    # 任务创建会扫描全注册表。列表的文件读则按实际目录计数。
    _list_readers: int = 0
    _list_task_readers: dict[str, int] = {}
    _finished_deletes: int = 0
    LIST_DELETE_BUSY = "任务列表暂时不可用（正在执行删除），请稍后重试"
    # 取锁前可见性预检（L-01）的在途读数：键为 **URL** task_id 经
    # ``_url_task_key`` 规范后的键（Windows：长目录名——8.3 短名/大小写/
    # 尾点别名与规范 id 同键，r10；POSIX：原样 URL）。在 find_task 之前
    # 登记，覆盖 task.json 读＋协作库读＋锁文件创建的整个预检段；不可见
    # 请求保持计数贯穿下游 require_user 的重读。delete_task 的读排空按
    # 本任务别名族归一等空（precheck_readers_for；POSIX 字面匹配）。预检
    # 打开任务目录内的 collaboration.db——该句柄未释放时 shutil.move
    # 同样半删（R6-S2 的 Windows WinError 32 路径）。
    _precheck_readers: dict[str, int] = {}
    _guard = threading.Lock()

    def __init__(self, app):  # noqa: ANN001  ASGI 约定
        self.app = app

    @classmethod
    def inflight(cls, task_id: str) -> int:
        """该（规范）任务当前在本进程内的**在途写请求**数（无则 0）。

        只计 POST/PUT/PATCH/DELETE：读请求与后台轮询不占用删除配额，
        DELETE 不再因 GET 轮询误报 409（R6-S2）。
        """
        with cls._guard:
            entry = cls._held.get(task_id)
            return entry[2] if entry else 0

    @classmethod
    def read_inflight(cls, task_id: str, *, directory_name: str | None = None) -> int:
        """该任务当前在本进程内的**在途读请求**数（总在途 − 写在途）。

        DELETE 不以读请求作为 409 依据（R6-S2），但 move 前必须等它排空
        （见 DELETE 端点）——否则打开的 SQLite 句柄会触发 shutil.move 的
        copytree+rmtree 回退（Windows 上数据破坏）。
        """
        with cls._guard:
            entry = cls._held.get(task_id)
            request_readers = max(0, entry[0] - entry[2]) if entry else 0
            directory_key = os.path.normcase(directory_name or task_id)
            return request_readers + cls._list_task_readers.get(directory_key, 0)

    @classmethod
    def try_enter_list_read(cls) -> bool:
        """全局任务列表读的**准入**（R6-S2 三轮；与 deleting 同临界区原子判定）。

        创建任务时的重名检查会打开各任务的 task.json。准入规则与
        ``_begin_delete`` 使用同一把 ``_guard``：

        - 任一任务删除进行中 → 返回 False（调用方有界等待后重试，等待上限
          超过删除自身的排空超时 + 余量，删除失败/完成后标志即清）；
        - 否则计入在途列表读并返回 True——DELETE 的排空据此等待，
          「已过检查未计数」的窗口因同临界区而不存在。
        """
        with cls._guard:
            if cls._deleting:
                return False
            cls._list_readers += 1
            return True

    @classmethod
    def exit_list_read(cls) -> None:
        with cls._guard:
            cls._list_readers = max(0, cls._list_readers - 1)

    @classmethod
    def list_readers(cls) -> int:
        with cls._guard:
            return cls._list_readers

    @classmethod
    def finished_deletes(cls) -> int:
        with cls._guard:
            return cls._finished_deletes

    @classmethod
    @contextmanager
    def list_task_read(cls, directory_name: str, finished_deletes: int):
        directory_key = os.path.normcase(directory_name)
        with cls._guard:
            if cls._deleting or finished_deletes != cls._finished_deletes:
                raise HTTPException(503, cls.LIST_DELETE_BUSY)
            cls._list_task_readers[directory_key] = cls._list_task_readers.get(directory_key, 0) + 1
        try:
            yield
        finally:
            with cls._guard:
                remaining = cls._list_task_readers[directory_key] - 1
                if remaining:
                    cls._list_task_readers[directory_key] = remaining
                else:
                    del cls._list_task_readers[directory_key]

    @classmethod
    def wait_for_list_snapshot(cls) -> int:
        deadline = time.monotonic() + cls.READ_DRAIN_TIMEOUT + 1.0
        while True:
            with cls._guard:
                if not cls._deleting:
                    return cls._finished_deletes
            if time.monotonic() >= deadline:
                raise HTTPException(503, cls.LIST_DELETE_BUSY)
            time.sleep(0.02)

    @classmethod
    def check_list_after_projection(cls, finished_deletes: int) -> None:
        with cls._guard:
            if cls._deleting or finished_deletes != cls._finished_deletes:
                raise HTTPException(503, cls.LIST_DELETE_BUSY)

    @classmethod
    def precheck_readers(cls, task_id: str) -> int:
        """该任务当前在本进程内**取锁前可见性预检**的在途读数（URL 键）。

        L-01 预检读 collaboration.db（同步 SQLite，句柄随读打开/关闭）；
        delete_task 的读排空必须把它与本进程在途读一并等空（R6-S2：读
        句柄未排空就在 Windows 上 move → copytree+rmtree 半删）。计数在
        ``find_task`` **之前**按 URL task_id 登记——任务目录内的一切预检
        文件读（task.json/collaboration.db/锁文件创建）都落在计数窗口内。
        """
        with cls._guard:
            return cls._precheck_readers.get(task_id, 0)

    @classmethod
    def precheck_readers_for(cls, task_id: str) -> int:
        """该任务（含其 URL 别名族键）的在途预检读数——DELETE 排空按任务等空。

        预检按 ``_url_task_key`` 规范后的 URL 键计数——Windows 上 8.3 短名
        （``AVERYL~1``）、``task.``/``task..``/``TASK`` 等别名与规范 id 解析
        到同一任务目录（U5-P1/r10），登记时已折叠为长目录名，尾点/空格＋
        大小写归一的 needle 兜底匹配同一任务的残留别名键；POSIX 文件系统
        大小写敏感且尾点/空格是不同文件，find_task 只按字面命中——精确
        匹配即可（避免把仅大小写不同的**另一任务**误等进排空）。
        """
        with cls._guard:
            if os.name != "nt":
                return cls._precheck_readers.get(task_id, 0)
            needle = task_id.rstrip(". ").lower()
            return sum(count for key, count in cls._precheck_readers.items()
                       if key.rstrip(". ").lower() == needle)

    @classmethod
    def any_precheck_readers(cls) -> int:
        """全部在途预检读总数（不限任务键；排空诊断/泄漏观测用）。"""
        with cls._guard:
            return sum(cls._precheck_readers.values())

    @staticmethod
    def _release_precheck(key: str) -> None:
        """注销一个预检在途计数（恰好一次；登记/注销异常安全由调用方的
        try/finally + 置 None 保证，见 ``__call__``）。"""
        with TaskLockMiddleware._guard:
            left = TaskLockMiddleware._precheck_readers.get(key, 1) - 1
            if left > 0:
                TaskLockMiddleware._precheck_readers[key] = left
            else:
                TaskLockMiddleware._precheck_readers.pop(key, None)

    @classmethod
    def _begin_delete(cls, task_id: str) -> None:
        with cls._guard:
            cls._deleting.add(task_id)

    @classmethod
    def _end_delete(cls, task_id: str) -> None:
        with cls._guard:
            cls._deleting.discard(task_id)
            cls._finished_deletes += 1

    @classmethod
    def deleting(cls, task_id: str) -> bool:
        """这个任务此刻是不是正在被删除（进程内的标记；``task_id`` 是规范编号）。"""
        with cls._guard:
            return task_id in cls._deleting

    @staticmethod
    def _bearer_token(scope) -> str | None:  # noqa: ANN001
        """从 ASGI scope 提取 Bearer 令牌；无/形状不符返回 None。"""
        for key, value in scope.get("headers") or []:
            if key.lower() == b"authorization":
                try:
                    authorization = value.decode("latin-1")
                except (UnicodeDecodeError, AttributeError):
                    return None
                if not authorization.lower().startswith("bearer "):
                    return None
                token = authorization[7:].strip()
                return token or None
        return None

    @staticmethod
    def _origin_of(scope) -> str | None:  # noqa: ANN001
        for key, value in scope.get("headers") or []:
            if key.lower() == b"origin":
                try:
                    return value.decode("ascii")
                except (UnicodeDecodeError, AttributeError):
                    return None
        return None

    @classmethod
    def _busy_response(cls, scope, detail: str) -> JSONResponse:  # noqa: ANN001
        """409 早拒响应（R6-S5：同样带安全头；跨域白名单补 CORS 头）。"""
        response = JSONResponse(status_code=409, content={"detail": detail})
        headers = apply_security_headers(list(response.raw_headers))
        headers.extend(cors_response_headers(cls._origin_of(scope), _cors_origins()))
        response.raw_headers = headers
        return response

    @staticmethod
    def _visible_to_payload(info, payload) -> bool:  # noqa: ANN001
        """L-01：取锁前的参与者/可见性预检（与 require_user 同一套判定）。

        判定不过时中间件**不取锁**、直接放行下游（401/403/404/409/503 由
        require_user / 路由按既有口径发出）：

        - ``sub`` 形状非法 → False（下游统一 401）；
        - 属主/参与者不可见 → False（下游 403；server 模式 legacy 任务由
          require_user 按统一口径回 409 迁移指引——中间件不复制该状态分支，
          只保证「检查不过不取锁」）；
        - 属主解析异常（``OwnerUnavailableError``，含库损坏子类）→ False：
          该请求在下游必然以 503/409 终止、不会触达业务写入，不取锁即放行
          （fail-open 到「无锁」，端点侧授权门仍然完整）。
        """
        try:
            user_id = int(payload["sub"])
        except (KeyError, TypeError, ValueError):
            return False
        try:
            return _task_visible_to(info, {"user_id": user_id})
        except collaboration_mod.OwnerUnavailableError:
            return False

    @staticmethod
    def _url_task_key(task_id: str) -> str:
        """URL task_id 的预检计数/删除匹配键：Windows 先规范为长目录名。

        r10 复审（阻断）：Win32 卷启用 8.3 短名时（C: 系统卷默认启用）API
        真实接受 ``AVERYL~1`` 这类短名 URL——``tasks_root/{短名}`` 经 Win32
        路径解析命中同一长名任务目录（find_task 因此拿到同一任务的规范
        task.json）。若登记/匹配只做尾点/空格＋大小写归一，短名键与 DELETE
        排空用的规范长名互不可见：不可见请求的下游重读（require_user 重开
        task.json/collaboration.db）持句柄贯穿 ``shutil.move`` → WinError 32
        半删/500（复审探针每任务 12 并发非参与者短名 GET：10/10 DELETE
        500，基线 5cb6314 为 0/10）。

        实现：``Path(tasks_root/{task_id}).resolve().name`` 实测把已存在
        目录的真实短名还原为长名（``AVERYL~1`` → ``averylongtaskname-…``），
        同时顺带折叠大小写/尾点别名到在磁盘上的真实名字；目录不存在（幽灵
        任务）或解析异常时**原样返回**——幽灵请求保持基线放行语义（find_task
        未命中即注销放行）。解析结果必须仍落在 tasks_root 内（``..``、
        ``a\\..`` 等字面上跳被父目录校验拒绝，回退原样），避免把任务根
        之外的目录名登记进任务计数表。POSIX 无 8.3 别名且 resolve 会改写
        symlink 目标名——原样返回，行为不变。
        """
        if os.name != "nt":
            return task_id
        root = tasks_mod.tasks_root(DATA_DIR)
        try:
            resolved = (root / task_id).resolve()
            if (resolved.parent == root.resolve()
                    and resolved.name not in {"", ".", ".."}):
                return resolved.name
        except (OSError, ValueError, RuntimeError):
            pass
        return task_id

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope["type"] != "http" or scope.get("method") not in self._WRITE_METHODS:
            await self._with_task_lock(scope, receive, send, None)
            return
        # 写请求在流水上记一笔（custom_backend.task_writes）：记住的结果——比如团队
        # 任务的全队工作域——据此知道这个任务写过了、该重算了。请求走到处理代码
        # 之前先绑到任务上；不在任何任务路径上的写请求让所有任务的结果作废。
        span = task_writes.begin()
        token = task_writes.hold(span)
        try:
            await self._with_task_lock(scope, receive, send, span)
        finally:
            task_writes.release(token)
            task_writes.end(span)

    async def _with_task_lock(self, scope, receive, send, span):  # noqa: ANN001
        if scope["type"] != "http" or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return
        if re.fullmatch(r"/api/tasks/[^/]+/import-progress/[0-9a-fA-F-]{36}",
                        scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        match = self._PATH_RE.match(scope.get("path", ""))
        if not match:
            if span is not None and scope.get("path") not in self._NO_TASK_DATA_ROUTES:
                task_writes.outside(span)
            await self.app(scope, receive, send)
            return
        # U5-P4：先做凭据存在性+有效性检查，未认证请求不触碰任务锁。
        token = self._bearer_token(scope)
        payload = None if token is None else auth.decode_access_token(token)
        if payload is None:
            await self.app(scope, receive, send)  # 端点 require_user 统一回 401
            return
        task_id = match.group(1)
        canonical = None
        entry = None
        early_response = None
        is_write = scope.get("method", "") in self._WRITE_METHODS
        # L-01（r7-lunafix）＋R6-S2 复审：取锁前先过与 require_user 同一套
        # 「任务可见性/参与者」判定——非参与者（含 sub 形状非法、属主暂不
        # 可解析）不取锁，直接走下游 401/403/404/409/503 路径；合法参与者
        # 照旧取锁，锁语义不变。预检会读任务目录内的 task.json 与
        # collaboration.db，因此：
        # - 计数在 find_task **之前**、与「删除中」判定同一临界区登记
        #   （_precheck_readers，URL 键——Windows 先经 _url_task_key 规范为
        #   长目录名（r10：8.3 短名别名与规范 id 同键，尾点/空格/大小写
        #   顺带折叠）；删除中——按平台别名族归一匹配，Windows 尾点/空格/
        #   大小写、POSIX 字面——不登记也不读任何任务文件，直接 409）；
        # - 整个登记段包在 try/finally 里（r9 复审：find_task/线程池预检
        #   抛异常或协程取消时计数不得残留——残留会让该进程后续所有
        #   DELETE 永久等满 5s 回 409）；
        # - 可见请求：计数保持到 _held 在途计数建立**之后**注销——预检段
        #   的一切任务目录文件操作（task.json 读、协作库读、锁文件创建）
        #   都落在计数窗口内；
        # - **不可见**请求：计数保持贯穿下游 await self.app（r9 复审：下游
        #   require_user 会重开 task.json/collaboration.db——基线中这类请求
        #   持锁计数、DELETE 排空等它们 ≤5s 后受控 409；放行前注销会留下
        #   未计数的重读窗口，WinError 32 半删）；幽灵任务（无目录可碰）
        #   与基线一致不计数；
        # - 协作库读放线程池（busy_timeout 的同步 SQLite 读不占事件循环）。
        precheck_key = None
        # r10：URL task_id → 登记/匹配键（Windows 规范为长目录名——短名
        # 别名与 DELETE 排空的规范键同族；resolve 是纯路径解析，句柄即时
        # 开关、不计入读排空也不在 _guard 内做）。POSIX 原样。
        task_key = self._url_task_key(task_id)
        try:
            with self._guard:
                if self._deleting:
                    if os.name == "nt":
                        needle = task_key.rstrip(". ").lower()
                        deleting_hit = any(
                            d.rstrip(". ").lower() == needle
                            for d in self._deleting)
                    else:  # POSIX：大小写敏感、尾点/空格是不同文件——字面匹配
                        deleting_hit = task_key in self._deleting
                else:
                    deleting_hit = False
                if not deleting_hit:
                    precheck_key = task_key
                    self._precheck_readers[precheck_key] = (
                        self._precheck_readers.get(precheck_key, 0) + 1)
            if not deleting_hit:
                info = tasks_mod.find_task(task_id, DATA_DIR)
                if info is None:
                    # 幽灵任务：无任务目录文件可碰，注销后放行下游 404
                    #（基线对 find_task 未命中者从不取锁/计数）。
                    self._release_precheck(precheck_key)
                    precheck_key = None
                    await self.app(scope, receive, send)
                    return
                # U5-P1：规范名（task.json 里的 task_id）作锁键；锁文件落在
                # 规范任务目录（tasks_root/{info.task_id}），URL 尾点等别名
                # 不再派生出 `{task_id}..lock` 之类的第二把锁。
                canonical = info.task_id
                visible = await run_in_threadpool(
                    self._visible_to_payload, info, payload)
                if not visible:
                    # 不可见：不取锁、**保持计数**贯穿下游（401/403/404/409/
                    # 503 由 require_user/路由按既有口径发出）。删除已开始的
                    # 复检保持「删除中一律 409」的既有口径（原实现 deleting
                    # 检查先于 require_user，本分支与其一致）。
                    with self._guard:
                        recheck_deleting = canonical in self._deleting
                    if recheck_deleting:
                        self._release_precheck(precheck_key)
                        precheck_key = None
                        early_response = "任务正在被删除，请稍后重试。"
                    else:
                        try:
                            await self.app(scope, receive, send)
                        finally:
                            self._release_precheck(precheck_key)
                            precheck_key = None
                        return
                with self._guard:  # 锁内不做 await（事件循环单线程，await 让位时会死锁）
                    if canonical in self._deleting:
                        # R6-S2：删除进行中——一切请求（含 GET）直接 409，
                        # 不再进入端点读到「半消失」的任务目录。
                        early_response = "任务正在被删除，请稍后重试。"
                    else:
                        entry = self._held.get(canonical)
                        if entry is None:
                            # 锁文件获取放到 _guard 外做会引入竞态；acquire 内部
                            # 对同进程同锁幂等（_HELD_LOCKS），不会自锁。
                            lock_path = tasks_mod.acquire_task_lock(
                                canonical, DATA_DIR,
                                task_dir=tasks_mod.tasks_root(DATA_DIR) / canonical,
                            )
                            if lock_path is None:
                                early_response = (
                                    "任务正被其他窗口（另一个后端进程）使用，请稍后重试。")
                            else:
                                entry = [0, lock_path, 0]
                                self._held[canonical] = entry
                        if entry is not None:
                            entry[0] += 1
                            if is_write:
                                entry[2] += 1
                # _held 在途计数已建立（或已定 409 早拒）——注销预检计数，
                # 后续由 _held/finally 接管排空语义。
                self._release_precheck(precheck_key)
                precheck_key = None
            else:
                early_response = "任务正在被删除，请稍后重试。"
        finally:
            # r9 复审：find_task/线程池预检抛异常或协程取消时计数必须注销，
            # 否则残留计数会让本进程后续所有 DELETE 永久等满排空超时回 409。
            if precheck_key is not None:
                self._release_precheck(precheck_key)
        if early_response is not None:
            await self._busy_response(scope, early_response)(scope, receive, send)
            return
        if span is not None and canonical is not None:
            task_writes.bind(span, canonical)
        try:
            await self.app(scope, receive, send)
        finally:
            if entry is not None:
                with self._guard:
                    entry[0] -= 1
                    if is_write:
                        entry[2] = max(0, entry[2] - 1)
                    last = entry[0] <= 0
                    if last and canonical is not None:
                        self._held.pop(canonical, None)
                if last:
                    tasks_mod.release_task_lock(entry[1])


#: 共用数据库连接的路由（模块级常量供回归测试核对）。只列从头到尾只读写
#: 任务目录里数据库的路由：它们不删除、不改名、不替换任何文件——Windows 下
#: 被打开的文件不能删除或改名，所以删除任务、改名、导入导出等路由不在表内，
#: 照旧每个查询各开各的连接。
_SHARED_CONNECTION_ROUTES: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = (
    (frozenset({"GET", "POST"}), re.compile(r"^/api/tasks/[^/]+/(stage2/)?decisions$")),
    (frozenset({"POST"}), re.compile(r"^/api/tasks/[^/]+/(stage2/)?decisions/batch$")),
    (frozenset({"GET"}), re.compile(r"^/api/tasks/[^/]+/progress$")),
    (frozenset({"GET"}), re.compile(r"^/api/tasks/[^/]+/work-items/(screen|fulltext|coding)/[^/]+$")),
    (frozenset({"GET", "POST"}), re.compile(r"^/api/tasks/[^/]+/work-queue/(screen|fulltext|coding)(/(filter|skip))?$")),
    (frozenset({"GET", "PUT"}), re.compile(r"^/api/tasks/[^/]+/workflow-settings$")),
    (frozenset({"GET"}), re.compile(r"^/api/tasks/[^/]+/(reason-library|al/status|screening/daily-status|workspace-overview|criteria-panel|articles)$")),
)


class SharedConnectionsMiddleware:
    """筛选类请求共用数据库连接（见 ``coscreen.request_connections``），并把
    查过的任务事实记住到请求结束（见 ``coscreen.request_memory``）。

    请求进入时建立本请求的连接组；响应开始返回时连接全部关闭。此后端点
    不再运行，流式响应的后台生成和收尾任务再开的只是普通连接——请求一
    结束，任何文件都不会再被它占着。两件事各有开关，路由是同一批。
    """

    def __init__(self, app, routes: tuple = _SHARED_CONNECTION_ROUTES) -> None:  # noqa: ANN001
        self.app, self.routes = app, routes

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        shared, remembered = request_connections.ENABLED, request_memory.ENABLED
        if (scope["type"] != "http" or not (shared or remembered)
                or not any(scope.get("method") in methods and pattern.match(scope.get("path", ""))
                           for methods, pattern in self.routes)):
            await self.app(scope, receive, send)
            return
        with (request_connections.shared_connections() if shared else nullcontext()), \
                (request_memory.remembering() if remembered else nullcontext()):
            async def send_then_release(message) -> None:  # noqa: ANN001
                if message["type"] == "http.response.start":
                    request_connections.release()
                await send(message)

            await self.app(scope, receive, send_then_release)


#: U5-P3：multipart 上传在请求体解析/落盘前的预检（字节数 + 文件 part 数）。
#: **上限取各端点真实限制 + multipart 开销余量**（boundary/文件名/表单字段），
#: 只提前拒绝超限流量，不收紧也不放宽端点既有校验：
#: - 文本导入/PDF 全文：security.MAX_UPLOAD_BYTES（100MB/文件）；
#: - import-batch：20 文件 × 100MB（review_imports_api 的文件数上限）；
#: - 合并/一致性/仲裁：2..9 文件 × 100MB（端点文件数校验）；
#: - trace 导入包：端点守卫 MAX_TRACE_BODY_BYTES = MAX_PACKAGE_BYTES(128MB)+1MB，
#:   预检取同值（129MB）——再大的包会在解析后才 413（评审三轮对齐）；
#: - 编码证据：coscreen/coding_evidence.MAX_UPLOAD_BYTES=10MB；
#: 文件 part 数（第三列）= 各端点声明的文件数上限；超出者其内容不再进入
#: 解析器（security._MultipartPartCounter 在 receive 层流式拦截）。字段
#: part 的数量（16）与单字段大小（1MB+余量）上限为全局常量，见
#: security.MAX_FIELD_PARTS / MAX_FIELD_PART_BYTES（R6-S3：字段在端点校验
#: 前整体进内存，本产品全部端点表单字段 ≤4 个，16 为 4 倍余量）。
from coscreen.research_trace_export import MAX_PACKAGE_BYTES as _TRACE_PACKAGE_MAX_BYTES
from coscreen.coding_evidence import MAX_UPLOAD_BYTES as _CODING_EVIDENCE_MAX_BYTES

_UPLOAD_SLACK_BYTES = 1024 * 1024
_BATCH_IMPORT_MAX_FILES = 20
_MULTI_CSV_MAX_FILES = 9
#: 与 custom_backend.research_trace_api.MAX_TRACE_BODY_BYTES 同值（129MB）；
#: 不直接 import 该模块是保持 main 顶层依赖不变（其路由为按需加载）。
_TRACE_BODY_MAX_BYTES = _TRACE_PACKAGE_MAX_BYTES + 1024 * 1024

#: 预检规则表（模块级常量供回归测试核对：新增上传端点必须补对应规则）
_UPLOAD_SIZE_RULES: list[tuple[re.Pattern[str], int, int]
                         | tuple[re.Pattern[str], int, int, int]] = [
    # sec29·发现3：多文件规则的尾元素=单文件字节上限（与端点 check_size
    # 的单文件语义一致——只是从「整读入内存后拒绝」提前到 receive 层流式
    # 拒绝，诚实申报总 CL 的巨单文件不再可达端点）；单文件规则维持 3 元，
    # 中间件缺省取=limit，行为不变。
    (re.compile(r"^/api/tasks/[^/]+/import-batch$"),
     _BATCH_IMPORT_MAX_FILES * MAX_UPLOAD_BYTES + 8 * _UPLOAD_SLACK_BYTES,
     _BATCH_IMPORT_MAX_FILES,
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES),
    (re.compile(r"^/api/tasks/[^/]+/screening-arbitrations$"),
     _MULTI_CSV_MAX_FILES * MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES,
     _MULTI_CSV_MAX_FILES,
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES),
    (re.compile(r"^/api/tasks/[^/]+/screening-arbitrations/hub/preview$"),
     _MULTI_CSV_MAX_FILES * MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES,
     _MULTI_CSV_MAX_FILES,
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES),
    (re.compile(r"^/api/merge/decisions$"),
     _MULTI_CSV_MAX_FILES * MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES,
     _MULTI_CSV_MAX_FILES,
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES),
    (re.compile(r"^/api/coding/agreement$"),
     _MULTI_CSV_MAX_FILES * MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES,
     _MULTI_CSV_MAX_FILES,
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES),
    (re.compile(r"^/api/tasks/[^/]+/import$"),
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES, 1),
    (re.compile(r"^/api/tasks/[^/]+/fulltext/[^/]+/upload$"),
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES, 1),
    (re.compile(r"^/api/tasks/[^/]+/coding/(submission-)?evidence/uploads$"),
     _CODING_EVIDENCE_MAX_BYTES + _UPLOAD_SLACK_BYTES, 1),
    (re.compile(r"^/api/tasks/[^/]+/trace/imports/(preview|commit)$"),
     _TRACE_BODY_MAX_BYTES, 1),
    # IRL-3 检索质检：基准回测运行的 RIS/CSV 导入（与任务上传同限）
    (re.compile(r"^/api/tasks/[^/]+/search-strategy/quality/runs$"),
     MAX_UPLOAD_BYTES + _UPLOAD_SLACK_BYTES, 1),
]

app.add_middleware(
    UploadSizeLimitMiddleware,
    rules=_UPLOAD_SIZE_RULES,
    # 未认证的 multipart 在解析/落盘前直接 401（全部上传端点都要求登录）
    token_validator=lambda token: auth.decode_access_token(token) is not None,
    # R6-S5：早拒响应对跨域前端（8614/8615 独立前端）补 CORS 简单响应头，
    # 否则浏览器把上传 401/411/413 吞成网络错误，掩盖真实原因。
    cors_origins=_cors_origins(),
)

# U5-P2/R6-S2：任务删除的同进程在途防线——coscreen 层通过该钩子读取当前
# 任务的**在途写请求**数（DELETE 请求自身占 1，>1 即还有导入/分析等写操作
# 在跑；GET 轮询不计入，避免误报 409）。
tasks_mod.register_inflight_counter(TaskLockMiddleware.inflight)

# MM2-02：/api/auth/login|register 是全站仅有的两个未认证写端点，此前对
# 请求体完全没有上限——20MB 畸形体被整包读入、422 原样回显（放大反射），
# 且 handler 内的登录限流对校验失败请求不可达。4KB 上限在 ASGI 层预检
# （Content-Length 超限不读体直接 413；chunked 有界读取后精确判定）。
# 注册在 UploadSizeLimitMiddleware 之后（外一层）：重复 Content-Length
# 等头结构异常仍由内层上传中间件按 400 口径拒绝，两者职责不重叠。
app.add_middleware(
    AuthBodyLimitMiddleware,
    paths=[r"^/api/auth/login$", r"^/api/auth/register$", r"^/api/auth/reset$"],
    limit=AUTH_JSON_BODY_LIMIT_BYTES,
    cors_origins=_cors_origins(),
)

# 复审（#43 顺序）：TaskLockMiddleware 在 UploadSizeLimitMiddleware **之外**
# 注册（后 add 者为外层）——删除进行中的任务级 409 语义优先于上传预检的
# 401/411/413/415（规则端点非 multipart 的 415 不得抢在删除互斥 409 前）。
app.add_middleware(TaskLockMiddleware)

# 共用连接的请求组在任务锁之外（最外层）：取锁前的参与者预检也读协作库，
# 与端点里的读取共用同一个连接。响应开始返回即整组关闭（见类说明）。
app.add_middleware(SharedConnectionsMiddleware)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """全局兜底：完整堆栈只进服务端日志，响应只给通用文案（任务书第 9 条）。"""
    logger.error(
        "Unhandled error on %s %s\n%s", request.method, request.url.path,
        "".join(traceback.format_exception(exc)),
    )
    return JSONResponse(status_code=500, content={"detail": "服务暂时无法完成请求，请稍后重试。"})


#: 422 校验错误回显的体积上限（MM2-02）：FastAPI 默认把 pydantic 错误里的
#: ``input`` 原样回显——20MB 畸形字段曾得到约 20MB 的 422 响应（放大反射）。
#: 超过该 repr 长度的 ``input``/``ctx`` 值替换为占位符；正常小输入的回显
#: 保持不变（校验 UX 不受影响）。
_MAX_VALIDATION_ECHO_CHARS = 1024

#: 回显值递归清洗（list/dict/tuple 容器）的深度上限：请求体 JSON 正常嵌套
#: 极浅。**超限的容器子树必须整体替换为占位字符串，绝不能原样放行**——
#: 复审 R2 实测：深度放行时 9 层列表 [[…[NaN]…]] 的 repr 仅 21 字符，
#: 长度裁剪不设防，嵌套的非有限浮点逃逸 → JSONResponse(allow_nan=False)
#: 序列化崩溃 → 500。
_ECHO_SANITIZE_MAX_DEPTH = 8
_DEEP_ECHO_PLACEHOLDER = "<deep nesting omitted>"


def _sanitize_nonfinite_echo(value, _depth: int = 0):  # noqa: ANN001
    """把回显值里的非有限浮点（含容器内嵌套）替换为占位字符串。

    只影响 422 回显的呈现，不改变任何校验判定（MM9-04）：
    - ``nan``/``inf``/``-inf`` -> ``"<non-finite nan>"`` 等字符串（任意
      可达深度；非有限浮点检查在最前，标量不受深度上限影响）；
    - 其余标量原样返回；容器递归清洗（错误 ``input`` 可能是整个畸形体）；
    - 深度超限的容器子树整体替换为 ``<deep nesting omitted>``（展示层
      占位；该形状在本产品的合法请求体中不存在，见上）。
    """
    if isinstance(value, float) and not math.isfinite(value):
        return f"<non-finite {value!r}>"
    if isinstance(value, (dict, list, tuple)):
        if _depth >= _ECHO_SANITIZE_MAX_DEPTH:
            return _DEEP_ECHO_PLACEHOLDER
        if isinstance(value, dict):
            return {key: _sanitize_nonfinite_echo(item, _depth + 1)
                    for key, item in value.items()}
        cleaned = [_sanitize_nonfinite_echo(item, _depth + 1) for item in value]
        return tuple(cleaned) if isinstance(value, tuple) else cleaned
    return value


def _clip_validation_echo(value):  # noqa: ANN001
    """超大校验回显值替换为占位符（正常小值原样返回）。

    MM9-04：非有限浮点先替换为安全占位字符串再做长度裁剪——
    ``repr(nan)`` 仅 3 字符，长度裁剪必然放行原值，随后
    ``JSONResponse(allow_nan=False)`` 序列化崩溃把 422 变成 500。
    """
    value = _sanitize_nonfinite_echo(value)
    try:
        size = len(repr(value))
    except Exception:  # pragma: no cover - repr 失败的极端对象
        return "<omitted>"
    if size > _MAX_VALIDATION_ECHO_CHARS:
        return f"<{size} chars omitted>"
    return value


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(request: Request, exc: RequestValidationError) -> Response:
    if '/analysis/ipd/' in request.url.path:
        return JSONResponse(status_code=422, content={'detail': [
            {key: error[key] for key in ('loc', 'msg', 'type')} for error in exc.errors()
        ]})
    # MM2-02：超大 input/ctx 不回显（曾 20MB 畸形字段 → 20MB 422 响应）。
    clipped = []
    for error in exc.errors():
        item = {key: (_clip_validation_echo(value) if key == "input" else value)
                for key, value in error.items()}
        # ctx 里也可能嵌套携带原值（如 string_too_long 的 ctx）
        ctx = item.get("ctx")
        if isinstance(ctx, dict):
            item["ctx"] = {key: _clip_validation_echo(value)
                           for key, value in ctx.items()}
        clipped.append(item)
    return await request_validation_exception_handler(
        request, RequestValidationError(clipped))


@app.exception_handler(UploadRejected)
async def _upload_rejected_handler(request: Request, exc: UploadRejected) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": str(exc)})


#: 协作库永久损坏（非 SQLite/镜像残缺）时的修复指引文案（R6-C4/#30）。
#: desktop 模式下该故障映射 409 并给出删文件重建指引（而非误导性的 503
#: “稍后重试”）；已注册 interface_locale.js 十语言双键。
COLLABORATION_STORE_CORRUPT_MESSAGE = (
    "任务的协作权限库（collaboration.db）已损坏。请先备份任务数据，"
    "再删除或改名该文件后重启应用修复。")


@app.exception_handler(collaboration_mod.OwnerUnavailableError)
async def _collaboration_owner_unavailable_handler(
    request: Request, exc: collaboration_mod.OwnerUnavailableError
) -> JSONResponse:
    """属主解析异常（锁超时/读失败/库损坏）-> 503 重试语义（U4-P1）。

    不得折叠成“无 owner=legacy”：server 模式下 legacy 会走 409 迁移口径，
    desktop 模式下 legacy 保持可管理（fail-open）；解析失败必须显式重试。
    例外（R6-C4/#30）：**永久损坏**（CollaborationStoreCorruptError）在
    desktop 模式映射 409 + 修复指引（备份后删/改名 collaboration.db）——
    “稍后重试”对损坏无益；server 模式维持 fail-closed 503。
    """
    if isinstance(exc, collaboration_mod.CollaborationStoreCorruptError) and not _server_mode():
        logger.error("Collaboration store corrupted on %s %s: %s",
                     request.method, request.url.path, exc)
        return JSONResponse(status_code=409,
                            content={"detail": COLLABORATION_STORE_CORRUPT_MESSAGE})
    logger.warning("Collaboration owner unavailable on %s %s: %s",
                   request.method, request.url.path, exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "任务属主状态暂时无法确认（协作库锁定或读取失败），请稍后重试。"},
        headers={"Retry-After": "5"},
    )


#: D1-49(a)：409 恢复指引（同一报告跨两研究）。
_SAME_REPORT_GUIDANCE = (
    "该报告对这两项研究都声明了"
    "独立子研究（sample_scope.independence=independent）或归到同一研究后再合并。")

#: D1-49(b)：409 恢复指引（前端按 detail.code 国际化，guidance 为默认文案）。
_DEPENDENT_INPUTS_GUIDANCE = (
    "把相互关联的报告归到同一项研究，或为相关效应登记 cluster/sample 效应设计后"
    "改用依赖模型分析（dependent GLS / 多水平 REML）。")


@app.exception_handler(analysis_mod.SameReportCrossStudyInputs)
async def _same_report_cross_study_handler(
        request: Request, exc: analysis_mod.SameReportCrossStudyInputs) -> JSONResponse:
    """D1-49(a)：同一报告跨两个不同研究各贡献选中效应 → 结构化 409。

    读路径（selected_effects 的各调用方）与写路径（POST /analysis/runs）共用；
    params.pairs 逐对给出两条效应的 result_id、报告键与两个研究 id。同一份报告
    对这两个研究都有 sample_scope.independence="independent" 声明时放行。
    """
    return JSONResponse(status_code=409, content={"detail": {
        "code": "same_report_cross_study",
        "params": {"pairs": exc.pairs, "guidance": _SAME_REPORT_GUIDANCE}}})


@app.exception_handler(analysis_mod.DependentSynthesisInputs)
async def _dependent_synthesis_inputs_handler(
        request: Request, exc: analysis_mod.DependentSynthesisInputs) -> JSONResponse:
    """标准独立综合输入守卫（D1-49b）→ 结构化 409（契约 detail.code + params）。

    读路径（synthesize / leave-one-out / 敏感性等 selected_effects 调用方）
    与写路径（POST /analysis/runs）共用同一映射；params.pairs 逐对给出两条
    效应/报告/研究 id 与关系类型，params.guidance 给恢复指引。
    """
    return JSONResponse(status_code=409, content={"detail": {
        "code": "dependent_inputs_undeclared",
        "params": {"pairs": exc.pairs, "guidance": _DEPENDENT_INPUTS_GUIDANCE}}})


# ---------------------------------------------------------------------------
# 鉴权依赖与请求模型
# ---------------------------------------------------------------------------

def _is_store_recovery_request(request: Request) -> bool:
    """协作库恢复动作（repair / rebind）的路由判定（R6-C4/#30、R6-C2/#31）。

    这两条端点是 corrupt/legacy 状态下恢复管理权的唯一受支持出口，必须在
    fail-closed 闸门之下对参与证据持有人开放（端点内再自证身份并写审计日志）。"""
    path = request.url.path.rstrip('/')
    return path.endswith(('/collaboration/repair', '/collaboration/rebind'))


#: 两条批量提交决定的接口（初筛、复筛）。
_DECISION_BATCH_PATH = re.compile(r"^/api/tasks/[^/]+/(stage2/)?decisions/batch$")


async def note_decision_batch_ids(request: Request) -> None:
    """批量提交决定的请求：先把请求体里每一条的请求编号读出来，这里不核对。

    编号在请求体里，而查任务在登录核对（``require_user``）里就做了；要让「编号不是 UUID」
    排在查任务之前回答，只能在登录核对之前读出来。请求体读不出来、或者形状不对的，
    留给接口自己的校验。"""
    if request.method != "POST" or not _DECISION_BATCH_PATH.match(request.url.path):
        return
    try:
        items = json.loads(await request.body())["items"]
    except (ValueError, KeyError, TypeError):
        return
    if isinstance(items, list):
        request.state.decision_batch_ids = [
            item["request_id"] for item in items
            if isinstance(item, dict) and item.get("request_id")]


def require_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict:
    """校验 Bearer JWT；缺失/无效一律 401（带 WWW-Authenticate）。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            401, "未登录或缺少访问令牌。", headers={"WWW-Authenticate": "Bearer"}
        )
    payload = auth.decode_access_token(authorization[7:].strip())
    if payload is None:
        raise HTTPException(
            401, "访问令牌无效或已过期，请重新登录。", headers={"WWW-Authenticate": "Bearer"}
        )
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        # sub 形状非法（正常签发不会出现）——按无效令牌处理而非 500
        raise HTTPException(
            401, "访问令牌无效或已过期，请重新登录。", headers={"WWW-Authenticate": "Bearer"}
        ) from None
    username = str(payload["username"])
    if "pv" in payload:
        # 2.1.5 记住我/authb：带 pv 令牌逐请求核对 users.pwd_version，改密/
        # 重置后 +1 即全量吊销。authb 补两件（复审 L1/L3）：异形 pv 按无效
        # 令牌 401（不冒 500）；核验行与 sub 交叉校验（删号同名重建的旧令
        # 牌 pv 恰同值会复活——id 不匹配即拒）。
        try:
            pv = int(payload["pv"])
        except (TypeError, ValueError):
            raise HTTPException(
                401, "访问令牌无效或已过期，请重新登录。",
                headers={"WWW-Authenticate": "Bearer"}
            ) from None
        row = auth.get_user(username)
        if (row is None or row.get("id") != user_id
                or pv != row.get("pwd_version", 1)):
            raise HTTPException(
                401, "访问令牌无效或已过期，请重新登录。",
                headers={"WWW-Authenticate": "Bearer"}
            )
    if auth.screener_storage_conflict(username):
        raise HTTPException(409, "多个旧账号映射到同一个筛选员数据库。已暂停访问，请先人工核对并拆分数据。")
    if any(name and name != username for name in request.query_params.getlist("screener")):
        # 2.1.5 C2：每日打卡状态 / 目标建议允许**任务负责人**读取成员的只读
        # 数字摘要（产品口径：本人或负责人可读）。仅放行这两条 GET 路径；其余
        # 端点（决策/导出/进度等）维持"只能访问自己的筛选员数据库"的既有口径。
        _daily_read = request.method == "GET" and request.url.path.endswith(
            ("/screening/daily-status", "/screening/daily-status/suggestion"))
        _owner_ok = False
        if _daily_read:
            _task_id = request.path_params.get("task_id")
            if _task_id:
                try:
                    _info = _task_or_404(_task_id)
                except HTTPException:  # 任务不存在/路径异常：维持隐私守卫 403
                    _info = None
                if _info is not None:
                    # 属主状态暂时不可确认/协作库永久损坏：与端点级属主闸
                    # （_require_task_owner）同口径交给全局处理器映射 503/409，
                    # 不把可重试故障吞成硬 403。
                    try:
                        _store = _collaboration_store(_info)
                    except HTTPException:
                        _store = None
                    if _store is not None:
                        _owner = collaboration_mod.get_owner(
                            _store, task_id=_info.task_id)
                        _owner_ok = bool(_owner and _owner["owner_user_id"] == user_id)
        if not _owner_ok:
            raise HTTPException(403, "只能访问自己的筛选员数据库。")
    user = {"user_id": user_id, "username": username}
    request_id = request.headers.get("X-Request-ID")
    if request_id is not None:
        try:
            request_id = str(uuid.UUID(request_id))
        except (ValueError, AttributeError) as exc:
            raise HTTPException(400, "X-Request-ID must be a UUID.") from exc
        user["_trace_request_id"] = request_id
    # 批量提交决定：每一条的请求编号（note_decision_batch_ids 先读出来的）也在这里核对，
    # 同样排在查任务之前。
    for value in getattr(request.state, "decision_batch_ids", ()):
        try:
            uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(400, "X-Request-ID must be a UUID.") from exc
    task_id = request.path_params.get("task_id")
    if task_id:
        info = _task_or_404(task_id)
        try:
            visible = _task_visible_to(info, user)
        except collaboration_mod.CollaborationStoreCorruptError:
            # R6-C4/#30：协作库**永久损坏**的任务无法核验属主/角色。
            # - 恢复动作（repair / rebind）对"可能的参与者"在**两种模式**下放行
            #   ——修复前 server 模式所有任务级请求在到达端点前就被全局处理器
            #   折成 503，修库/认领端点自身也不可达，任务永久不可管理；
            # - desktop 模式其余请求按 legacy 口径放行（可见可管理降级），
            #   非参与者 403；server 模式其余请求维持 fail-closed（交全局处理器）。
            if _is_store_recovery_request(request):
                # 恢复端点自证：参与者放行；非参与者给端点自己的 403 文案，不再
                # 落到全局 503（第 3 轮：503 会让端点内“仅任务参与者可…”永远不可达，
                # 且把“你不是参与者”误报成“稍后重试”）。
                if _probable_task_participant(info, user):
                    return user
                raise HTTPException(403, "仅任务参与者可执行协作库修复或重新登记属主。")
            if not _server_mode() and _probable_task_participant(info, user):
                visible = True
            else:
                raise
        except collaboration_mod.OwnerUnavailableError:
            raise  # 全局处理器映射 503 重试语义（U4-P1）
        if not visible:
            # 统一 legacy 口径（U4-P1/P6）：server 模式下无属主记录的任务不再
            # 误报“不是参与者”（403），而是与列表隐藏、协作管理一致地 409
            # 提示属主迁移；desktop 模式下 legacy 任务可见，不会进入此分支。
            owner = (collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
                     if _server_mode() else None)
            if owner is None and _server_mode():
                if _is_store_recovery_request(request):
                    # r6 #31：属主重新登记是 legacy 409 指引指向的受支持出口，
                    # 该入口对"可能的参与者"开放（端点内自证并写审计日志），
                    # 不得被 fail-closed 闸门一并封死；其余账号 403。
                    if _probable_task_participant(info, user):
                        return user
                    raise HTTPException(403, "仅任务参与者可重新登记属主。")
                raise _legacy_owner_migration_error()
            # 2.1.5 W3：检索式管理与 living-review 兼容层的端点错误体统一为
            # {error_code, message_key, params}；其余既有端点保持历史裸文案。
            if any(marker in request.url.path for marker in
                   ("/search-strategy/", "/living-review/")):
                raise HTTPException(403, {
                    "error_code": "task_forbidden",
                    "message_key": "search_strategy.task_forbidden",
                    "params": {},
                })
            # 2.1.5 G2/W2：筛选训练端点同口径结构化（契约 §3 pilot.* 错误形状）。
            if "/pilot/" in request.url.path:
                raise HTTPException(403, {
                    "error_code": "task_forbidden",
                    "message_key": "pilot.task_forbidden",
                    "params": {},
                })
            raise HTTPException(403, "当前账号不是该任务的参与者。")
    return user


from custom_backend.local_storage_api import register_local_storage_routes

register_local_storage_routes(app, require_user, DATA_DIR)


def _server_mode() -> bool:
    return os.environ.get("REVIEWFLOW_MODE", "desktop") == "server"


class CredentialsIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    # 2.1.5 记住我：true → 7 天令牌（载荷带 pv 版本戳，改密/重置即时吊销）。
    remember: bool = False


class PasswordResetIn(BaseModel):
    """找回密码（2.1.5）：用户名+重置码+新密码（码经管理员/本机工具线下获取）。"""
    username: str = Field(min_length=3, max_length=64)
    code: str = Field(min_length=16, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class TaskCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class TaskUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    archived: bool | None = None


class DecisionCriterionIn(BaseModel):
    version_id: str = Field(min_length=1, max_length=100)
    clause_id: str = Field(min_length=1, max_length=100)


class DecisionIn(BaseModel):
    expected_policy_version: int | None = Field(default=None, ge=1)
    require_unreviewed: bool = False
    preview_token: str | None = Field(default=None, min_length=1, max_length=128)
    zotero_key: str = Field(min_length=1, max_length=300)
    decision: str = Field(pattern="^(include|exclude|maybe)$")
    reason: str = Field(default="", max_length=2000)
    notes: str = Field(default="", max_length=8000)
    criterion: DecisionCriterionIn | None = None


class BatchDecisionPreviewIn(BaseModel):
    stage: Literal["screen", "fulltext"]
    keys: list[str] = Field(min_length=1, max_length=50)
    source_id: str | None = Field(default=None, max_length=128)


#: 一次批量提交最多几条判定：和预览接口一次给的令牌一样多。超了由接口回 400（和一条判定
#: 被拒时同一个形式），不是请求体形状不对的 422。
_DECISION_BATCH_MAX_ITEMS = 50


class DecisionBatchItemIn(BaseModel):
    # The request id of this one decision: what the single routes read from X-Request-ID.
    request_id: str = Field(min_length=1, max_length=128)
    body: DecisionIn


class DecisionBatchIn(BaseModel):
    items: list[DecisionBatchItemIn] = Field(min_length=1)


class TitleDuplicateDecisionIn(BaseModel):
    decision: Literal["duplicate", "not_duplicate", "undecided", "merge_selected", "reopen"]
    member_keys: list[str] | None = Field(default=None, max_length=500)
    keeper_key: str = Field(default="", max_length=300)


class DimensionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    dtype: str = Field(pattern="^(choice|text|numeric)$")
    options: list[str] = Field(default_factory=list, max_length=100)
    multi_select: bool = False
    unit: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=2000)
    section: str = Field(default="", max_length=200)


class DimensionUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    dtype: str | None = Field(default=None, pattern="^(choice|text|numeric)$")
    options: list[str] | None = Field(default=None, max_length=100)
    multi_select: bool | None = None
    unit: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    section: str | None = Field(default=None, max_length=200)
    position: int | None = Field(default=None, ge=0, le=100000)


class CodingValueIn(BaseModel):
    draft: bool = False
    expected_policy_version: int | None = Field(default=None, ge=1)
    dim_id: int = Field(ge=1, le=10**9)
    zotero_key: str = Field(min_length=1, max_length=300)
    value: str = Field(default="", max_length=4000)


class StudyLinkIn(BaseModel):
    report_id: str = Field(min_length=1, max_length=300)
    role: Literal["primary", "supplementary", "other"] = "primary"
    locator: str = Field(default="", max_length=500)
    basis: str = Field(default="", max_length=2000)


class StudyIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=300)
    reports: list[str] = Field(min_length=1, max_length=100)
    links: list[StudyLinkIn] | None = Field(default=None, max_length=100)


class EffectIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD|HR|RATE_RATIO|FISHER_Z|MEAN|LOGIT_PROP|LOG_RATE|SMCR|SMCC|LOG_ROM|PAIRED_OR|PAIRED_RD|PHI|R_EQUIV_APPROX)$")
    estimate: float
    se: float
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)
    append: bool = False
    standardizer: str | None = Field(default=None, pattern="^(control_arm_sd|pooled_within_group_sd)$")
    effect_direction: Literal["first_vs_second", "second_vs_first"] | None = None
    se_scale: Literal["log", "natural"] | None = None


class EffectDirectionConfirmationIn(BaseModel):
    effect_direction: Literal["first_vs_second", "second_vs_first"]
    source_locator: str = Field(default="", max_length=500)


class EffectSelectIn(BaseModel):
    # D1-48：选择理由可选（旧前端不传照常工作）。
    reason: str | None = Field(default=None, min_length=1, max_length=4000)
    expected_selected_result_id: int | None = Field(default=None, ge=0)
    expected_selected_reason: str | None = Field(default=None, max_length=4000)


class ArmEffectIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD)$")
    source_key: str = Field(min_length=1, max_length=300)
    arms: dict[str, int | float]
    source_locator: str = Field(default="", max_length=500)
    append: bool = False
    effect_direction: Literal["first_vs_second", "second_vs_first"]


class MultiArmEffectIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD)$")
    effect_direction: Literal["first_vs_second", "second_vs_first"]
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)
    append: bool = False
    intervention_arms: list[dict[str, object]] = Field(min_length=1)
    comparator_arms: list[dict[str, object]] = Field(min_length=1)
    combination_rationale: str = Field(min_length=1, max_length=2000)


class BinaryArmsIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)
    arms: dict[str, object]


class SingleGroupCountIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    kind: str = Field(pattern="^(proportion|rate)$")
    events: int = Field(ge=0)
    total: int | None = Field(default=None, ge=1)
    person_time: float | None = Field(default=None, gt=0)
    time_unit: str = Field(default="", max_length=100)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)
    append: bool = False


class OrwinIn(BaseModel):
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD|HR|RATE_RATIO|FISHER_Z)$")
    target_effect: float
    missing_effect: float


class TrimFillIn(BaseModel):
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD|HR|RATE_RATIO|FISHER_Z)$")
    side: str = Field(pattern="^(left|right)$")
    estimator: str = Field(pattern="^(L0|R0|Q0)$")
    pooling_method: str = Field(pattern="^(FE|DL|REML)$")


class EffectCalculateIn(BaseModel):
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD)$")
    events_t: int | None = None
    total_t: int | None = None
    events_c: int | None = None
    total_c: int | None = None
    n_t: int | None = None
    mean_t: float | None = None
    sd_t: float | None = None
    n_c: int | None = None
    mean_c: float | None = None
    sd_c: float | None = None


class SynthesisRunIn(BaseModel):
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(min_length=1, max_length=30)
    model: str = Field(min_length=1, max_length=30)
    ci_method: str = Field(min_length=1, max_length=30)
    coding_freeze_id: int | None = Field(default=None, gt=0)


class BusinessRoleIn(BaseModel):
    """单一有效业务角色配置（2.1.6 FLOW II-A；属主管理门下 PUT）。

    fix-r1 R11：非法字符串（空串/空白/超长/未知值）一律由端点返回 400
    ``team.role.invalid``，不设 Literal/min/max 让 pydantic 提前 422；非字符串/
    缺失＝畸形载荷仍 422（StrictStr）。"""
    business_role: StrictStr


class SettledRuleIn(BaseModel):
    """「新成员来了，哪些文献算已经定下来」的档位（属主管理门下 PUT）。

    不认识的值（空串/空白/超长/别的词）由端点回 400 ``team.settled_rule.invalid``，
    不设 Literal 让 pydantic 提前 422；非字符串/缺失仍是 422（StrictStr）。"""
    settled_rule: StrictStr


class CollaborationMemberScreeningIn(BaseModel):
    screening_enabled: StrictBool


class CollaborationInviteIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    role: Literal["coder", "reconciler"] = "coder"


class EffectDesignIn(BaseModel):
    cluster_id: str = Field(min_length=1, max_length=200)
    sample_id: str = Field(min_length=1, max_length=200)
    structure_note: str = Field(min_length=1, max_length=1000)
    expected_revision: int = Field(ge=0)


class FormatEffectIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    source_key: str = Field(min_length=1, max_length=300)
    format_name: str = Field(pattern="^(correlation_r_n|hazard_ratio_ci|survival_logrank_oe_v|rate_ratio_events_time|generic_ci|generic_wald_p|paired_md_sd_diff|paired_md_correlation|parallel_change_sd|parallel_change_correlations|crossover_2x2_md|single_group_standardized_change|single_mean_sd_n|single_proportion_events_n|single_rate_events_time|single_mean_direct|single_proportion_direct|single_rate_direct|independent_t_n|independent_p_n|independent_f_n|independent_d_n|cluster_trial_design_effect|cluster_trial_variable_size_design_effect|zero_cell_binary|ratio_of_means_two_arm|glass_delta_two_arm|binary_correlation_conversion)$")
    standardizer: str | None = Field(default=None, pattern="^(pretest_sd|change_sd)$")
    values: dict[str, object]
    source_locator: str = Field(default="", max_length=500)
    append: bool = False
    effect_direction: Literal["first_vs_second", "second_vs_first", "not_applicable"] | None = None


class ZeroCellPreviewIn(BaseModel):
    events_t: int = Field(ge=0)
    total_t: int = Field(ge=1)
    events_c: int = Field(ge=0)
    total_c: int = Field(ge=1)
    measure: str = Field(pattern="^(OR|RR)$")
    correction: str | float


class BayesianNormalMetaIn(BaseModel):
    comparison: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    timepoint: str = Field(min_length=1)
    measure: str = Field(min_length=1)
    mu_prior_mean: float
    mu_prior_sd: float = Field(gt=0)
    tau_prior_scale: float = Field(gt=0)


class MultilevelRandomIn(BaseModel):
    result_ids: list[int] = Field(min_length=5, max_length=500)
    comparison: str = Field(min_length=1)
    measure: str = Field(min_length=1)
    construct_confirmed: bool
    sampling_error_assumption: str = Field(pattern="^(independent_within_studies|supplied_known_within_study_covariance)$")
    within_study_covariances: dict[str, list[list[float]]] | None = None


class MetaModeratorIn(BaseModel):
    dimension_id: int = Field(ge=1)
    kind: str = Field(pattern="^(continuous|categorical)$")
    reference: str | None = Field(default=None, max_length=4000)


class MultiMetaRegressionIn(BaseModel):
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD|HR|RATE_RATIO|FISHER_Z)$")
    moderators: list[MetaModeratorIn] = Field(min_length=1, max_length=20)
    interactions: list[tuple[int, int]] = Field(default_factory=list, max_length=20)
    ci_method: str = Field(pattern="^(normal|knha)$")
    vcov_type: Literal['cr0','cr1','cr2'] | None = None
    model: Literal['fixed','dl','reml'] | None = None
    level: float | None = Field(default=None,gt=0,lt=1,allow_inf_nan=False)


class DependentSynthesisBlockIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    result_ids: list[int] = Field(min_length=1, max_length=20)
    covariance: list[list[float]] = Field(min_length=1, max_length=20)
    covariance_source_note: str = Field(min_length=1, max_length=2000)


class DependentSynthesisIn(BaseModel):
    blocks: list[DependentSynthesisBlockIn] = Field(min_length=2, max_length=100)
    model: Literal['fixed', 'random_reml_un']


class NetworkContrastIn(BaseModel):
    treatment: str = Field(min_length=1, max_length=200)
    comparator: str = Field(min_length=1, max_length=200)
    estimate: float


class NetworkStudyIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD)$")
    contrasts: list[NetworkContrastIn] = Field(min_length=1, max_length=20)
    covariance: list[list[float]] = Field(min_length=1, max_length=20)
    covariance_scale: str = Field(pattern="^(log|natural)$")


class NetworkArmsIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(MD|RR|OR)$")
    reference: str = Field(min_length=1, max_length=200)
    arms: list[dict] = Field(min_length=3, max_length=20)


class DtaThresholdIn(BaseModel):
    index_test: str = Field(min_length=1, max_length=300)
    target_condition: str = Field(min_length=1, max_length=300)
    reference_standard: str | None = Field(default=None, max_length=300)
    threshold_by_study: dict[str, float | str] | None = None


class RobSensitivityIn(BaseModel):
    comparison: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    timepoint: str = Field(min_length=1)
    measure: str = Field(min_length=1)
    framework: str = Field(min_length=1)
    exclude_judgements: list[str] = Field(min_length=1)
    model: str
    ci_method: str


class RobIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(default="", max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    framework: str
    domains: dict[str, dict[str, str]]
    overall: str
    overall_rationale: str = Field(min_length=1, max_length=4000)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)


class DtaResultIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    index_test: str = Field(min_length=1, max_length=300)
    target_condition: str = Field(min_length=1, max_length=300)
    threshold: str = Field(min_length=1, max_length=100)
    reference_standard: str = Field(min_length=1, max_length=300)
    # F-06: 计数上限对齐 SQLite INTEGER（2**63-1）；越界此前穿过校验后在
    # INSERT 处 OverflowError → 500，现在请求层即 422（域层 save_result 同口径）。
    tp: int = Field(ge=0, le=2**63 - 1)
    fp: int = Field(ge=0, le=2**63 - 1)
    fn: int = Field(ge=0, le=2**63 - 1)
    tn: int = Field(ge=0, le=2**63 - 1)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=500)


class DoseCurveIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD|RATE_RATIO)$")
    reference_dose: float
    dose_unit: str = Field(min_length=1, max_length=100)
    contrasts: list[dict[str, float]] = Field(min_length=2, max_length=100)
    covariance: list[list[float]] = Field(min_length=2, max_length=100)
    source_key: str = Field(min_length=1, max_length=300)
    source_locator: str = Field(default="", max_length=1000)


class DoseNonlinearIn(BaseModel):
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD|RATE_RATIO)$")
    knots: list[float] = Field(min_length=3, max_length=3)
    prediction_reference_dose: float | None = None


class IpdSurvivalIn(BaseModel):
    participants: list[dict[str, object]] = Field(min_length=4, max_length=100000)
    study_sources: dict[str, str] = Field(min_length=1)
    ties: str = Field(pattern="^(efron|breslow)$")


class IpdAdjustedSurvivalIn(IpdSurvivalIn):
    covariate_center: float
    covariate_scale: float = Field(gt=0)


class IpdInteractionIn(BaseModel):
    rows: list[dict[str, object]] = Field(min_length=4, max_length=100000)
    study_sources: dict[str, str] = Field(min_length=2)
    covariate_center: float


class IpdStudyIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    measure: str = Field(pattern="^(RR|OR|RD|MD|SMD)$")
    effect_direction: Literal["first_vs_second", "second_vs_first"]
    source_key: str = Field(min_length=1, max_length=300)
    participants: list[dict] = Field(min_length=4, max_length=100000)


class QualFindingIn(BaseModel):
    study_id: str = Field(min_length=1, max_length=200)
    source_key: str = Field(min_length=1, max_length=300)
    finding: str = Field(min_length=1, max_length=8000)
    illustration: str = Field(default="", max_length=8000)
    locator: str = Field(default="", max_length=300)
    credibility: str = Field(pattern="^(unequivocal|credible|unsupported)$")


class QualCategoryIn(BaseModel):
    label: str = Field(min_length=1, max_length=1000)
    finding_ids: list[int] = Field(min_length=1, max_length=500)


class QualSynthesisIn(BaseModel):
    finding: str = Field(min_length=1, max_length=8000)
    category_ids: list[int] = Field(min_length=1, max_length=500)


class HighlightEventIn(BaseModel):
    kind: str = Field(default="highlight", pattern="^(highlight|note)$")
    page: int = Field(ge=1, le=100000)
    text: str = Field(default="", max_length=8000)
    color: str = Field(default="jade", pattern="^(jade|amber|terra)$")
    note: str = Field(default="", max_length=4000)
    # MM5-13：每个 rect 恰 4 个浮点分量，语义同读取端/前端：[x0, y0, x1, y1]
    # 两角点（fulltext.get_highlights_with_rects 存取、index.html 以 min/max
    # 归一），不是 (x, y, w, h)。长度约束在写路由显式 400（评审按 400 验收）；
    # 空 rects（不附坐标的高亮）仍允许，前端正常路径恒发 4 元素。
    rects: list[list[float]] = Field(default_factory=list, max_length=200)


class HighlightsIn(BaseModel):
    zotero_key: str = Field(min_length=1, max_length=300)
    events: list[HighlightEventIn] = Field(min_length=1, max_length=500)
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class HighlightNoteUpdateIn(BaseModel):
    model_config = {"extra": "forbid"}

    zotero_key: str = Field(min_length=1, max_length=300)
    note: str = Field(max_length=4000)
    expected_note: str = Field(max_length=4000)
    expected_policy_version: int | None = Field(default=None, ge=1)


class SchemeImportIn(BaseModel):
    scheme: dict
    replace: bool = True


class ALSettingsIn(BaseModel):
    """主动学习（AI 排序）设置：全部可选，缺省字段不覆盖已存值。"""

    strategy: str | None = Field(default=None, pattern="^(max|uncertainty|mixed|cluster)$")
    seed: int | None = Field(default=None, ge=-(2**31), le=2**31)
    # Retain the old request field for compatibility; the server default governs training.
    min_labeled: int | None = Field(default=None, ge=1, le=1000, description="Legacy field; ignored. Training uses the system default.")
    stop_threshold: int | None = Field(default=None, ge=0, le=10000)
    reorder_interval: int | None = Field(default=None, ge=1, le=1000, strict=True)


class PrismaGenerateIn(BaseModel):
    """任务书契约：``POST /api/prisma/generate`` 的请求体为 ``{"form": {...}}``。"""

    form: PrismaFormIn


class PrismaRowIn(BaseModel):
    source_type: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=300)
    n: int = Field(ge=0, le=10**9)


class PrismaReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)
    n: int = Field(ge=0, le=10**9)


class PrismaFormIn(BaseModel):
    review_mode: str = Field(default="new", pattern="^(new|updated|dta)$")
    sources_scope: str = Field(default="db_reg", pattern="^(db_reg|db_reg_other)$")
    identified_rows_db: list[PrismaRowIn] = Field(default_factory=list, max_length=50)
    identified_rows_other: list[PrismaRowIn] = Field(default_factory=list, max_length=50)
    duplicates_removed: int = Field(default=0, ge=0, le=10**9)
    automation_ineligible: int = Field(default=0, ge=0, le=10**9)
    removed_other: int = Field(default=0, ge=0, le=10**9)
    removed_other_note: str = Field(default="", max_length=200)
    records_screened: int = Field(default=0, ge=0, le=10**9)
    records_excluded_screening: int = Field(default=0, ge=0, le=10**9)
    screening_exclusion_reasons: list[PrismaReasonIn] = Field(default_factory=list, max_length=100)
    human_excluded_n: int | None = Field(default=None, ge=0, le=10**9)
    automation_excluded_n: int | None = Field(default=None, ge=0, le=10**9)
    reports_sought_db: int = Field(default=0, ge=0, le=10**9)
    reports_not_retrieved_db: int = Field(default=0, ge=0, le=10**9)
    reports_assessed_db: int = Field(default=0, ge=0, le=10**9)
    exclusion_reasons_db: list[PrismaReasonIn] = Field(default_factory=list, max_length=100)
    studies_included: int = Field(default=0, ge=0, le=10**9)
    reports_of_included_studies: int = Field(default=0, ge=0, le=10**9)
    reports_sought_other: int = Field(default=0, ge=0, le=10**9)
    reports_not_retrieved_other: int = Field(default=0, ge=0, le=10**9)
    reports_assessed_other: int = Field(default=0, ge=0, le=10**9)
    exclusion_reasons_other: list[PrismaReasonIn] = Field(default_factory=list, max_length=100)
    previous_studies: int = Field(default=0, ge=0, le=10**9)
    previous_reports: int = Field(default=0, ge=0, le=10**9)
    new_studies: int = Field(default=0, ge=0, le=10**9)
    new_reports: int = Field(default=0, ge=0, le=10**9)
    total_studies: int = Field(default=0, ge=0, le=10**9)
    total_reports: int = Field(default=0, ge=0, le=10**9)
    studies_included_meta_analysis: int | None = Field(default=None, ge=0, le=10**9)


# ---------------------------------------------------------------------------
# 公共助手
# ---------------------------------------------------------------------------

def _bad(message: str | ValueError, status: int = 400) -> HTTPException:
    from coscreen.pool_compatibility import PoolCompatibilityError

    if isinstance(message, PoolCompatibilityError):
        return HTTPException(status, {'code':'incompatible_effect_pool', 'message':str(message),
                                      'reasons':message.reasons})
    return HTTPException(status, str(message))


def _rob_contract_error(exc) -> HTTPException:
    status = 409 if exc.code == "revision_conflict" else 403 if exc.code == "reviewer_forbidden" else 400
    return HTTPException(status, {"error_code": exc.code, "message_key": "analysis.rob." + exc.code,
                                  "params": exc.details, "details": str(exc), "message": str(exc)})


#: 旧 RoB 保存（PUT /analysis/risk-of-bias）的机器码表。键是
#: ``coscreen.review_analysis.save_rob`` 的**消息原文**；第三项为带参域名
#: 前缀（None=整串精确匹配）。message_key 用独立命名空间
#: ``analysis.rob.legacy_save.<code>``：v2 的 ``analysis.rob.<code>`` 已注册
#: 十语言，复用会让 errOf 命中词典、把 ``message`` 换成 v2 文案，从而令旧
#: 编辑器 serverError() 的英文匹配失效。新键未注册时 RFServerMessage 返回
#: null，errOf 回退原文——旧客户端行为逐字不变。
_LEGACY_ROB_SAVE_ERRORS = (
    ("unsupported risk-of-bias framework", "unsupported_framework", None),
    ("all result, reviewer, judgement and source fields are required", "fields_required", None),
    ("invalid overall judgement", "invalid_overall", None),
    ("overall rationale is required", "overall_rationale_required", None),
    ("all framework domains are required for a completed assessment", "domains_incomplete", None),
    ("source report must be linked to this study", "source_unlinked", None),
    ("invalid domain judgement: ", "invalid_judgement", "domain"),
    ("domain rationale is required: ", "domain_rationale_required", "domain"),
)


def _legacy_rob_save_error(exc: ValueError) -> HTTPException:
    """旧 RoB 保存的 ValueError -> 五键结构（status 仍 400）。

    ``message``/``details`` 逐字保留 ``save_rob`` 原文（含 ``": {域名}"`` 后缀），
    只增量补 error_code/message_key/params；未知异常原样交 ``_bad`` 维持旧行为。
    域名只按**首个** ``": "`` 切分——QUADAS-2 的 applicability 域名自身含
    ``": "``（``applicability: patient selection``），rsplit 会截断。
    """
    text = str(exc)
    for literal, code, param in _LEGACY_ROB_SAVE_ERRORS:
        if param is None:
            if text != literal:
                continue
            params: dict = {}
        elif text.startswith(literal):
            params = {param: text[len(literal):]}
        else:
            continue
        return HTTPException(400, {"error_code": code,
                                   "message_key": "analysis.rob.legacy_save." + code,
                                   "params": params, "details": text, "message": text})
    return _bad(exc)


def _dimension_name_taken(exc: ValueError) -> HTTPException | None:
    """维度重名的 400：带消息代码和那个已经被占用的名称（页面按界面语言显示，词典
    workflow_locale.js）。不是重名返回 ``None``。"""
    if not isinstance(exc, coding_mod.DimensionNameTakenError):
        return None
    return HTTPException(400, {
        "error_code": "coding_dimension_name_taken",
        "message_key": "coding.dimension_name_taken",
        "params": {"name": exc.name},
        "message": str(exc),
    })


def _dim_error(exc: ValueError) -> HTTPException:
    """编码维度的业务错误：维度不存在 -> 404，重名 -> 带着那个名称的 400，其余（如选项冲突）-> 400。"""
    return _dimension_name_taken(exc) or _bad(str(exc), 404 if "不存在" in str(exc) else 400)


#: server 模式下 legacy（无属主记录）任务管理操作的 409 文案（U4-P1/P6 复审
#: #31：409 原文案要求“完成属主迁移”，但产品内并无属主迁移流程——文案改为
#: 给出真实可行的操作。r8（r6 #31 收口）：协作属主重新登记端点
#: （POST /api/tasks/{task_id}/collaboration/rebind）落地后，文案同步指向该
#: 受支持入口（历史参与者可恢复管理权），保留 desktop 删除/重建备选。
#: 已注册 interface_locale.js 十语言双键（errOf 经 payload.message -> T() 命中）。
LEGACY_OWNER_UNSET_MESSAGE = (
    "旧任务缺少协作属主记录，服务器模式下无法管理；"
    "该任务的历史参与者可通过协作属主重新登记恢复管理，"
    "也可在单机模式下打开同一数据目录完成删除或重建。")


def _legacy_owner_migration_error() -> HTTPException:
    """server 模式下 legacy（无属主记录）任务的统一 409 口径（U4-P1/P6）。

    与列表隐藏、协作管理、仲裁端点一致；文案给出可行操作（历史参与者经
    rebind 端点重新登记属主，或 desktop 模式删除/重建，见
    LEGACY_OWNER_UNSET_MESSAGE）而非指向不存在的迁移流程。
    """
    return HTTPException(409, {"error_code": "collaboration_owner_unset",
                                "message_key": "coding.collaboration_owner_unset", "params": {},
                                "details": "Legacy task has no registered collaboration owner",
                                "message": LEGACY_OWNER_UNSET_MESSAGE})


def _task_or_404(task_id: str) -> tasks_mod.TaskInfo:
    """按 id 取任务；id 形状或目录逃逸校验失败一律 404（不泄露文件系统信息）。"""
    if not _TASK_ID_RE.match(task_id or "") or Path(task_id).name != task_id:
        raise _bad("任务不存在。", 404)
    info = tasks_mod.find_task(task_id, DATA_DIR)
    if info is None:
        raise _bad("任务不存在。", 404)
    # 根目录交给 is_within 解析：筛选类请求里它一次请求只解析一次。
    if not is_within(info.dir, tasks_mod.tasks_root(DATA_DIR)):
        raise _bad("任务不存在。", 404)
    return info


def _guard_missing_screening_library(info: tasks_mod.TaskInfo, screener: str, slug: str) -> None:
    """Require the original library when independent task records establish its identity."""
    from contextlib import closing

    from coscreen.team_terminal_registry import (
        TerminalRegistryPayloadInvalid,
        TerminalRegistryUnavailable,
        active_source_on,
        read_task_discovery_header_on,
    )

    store = _collaboration_store(info)
    try:
        owner = collaboration_mod.get_owner(store, task_id=info.task_id)
        if owner is None:
            return
        owner_id = owner["owner_user_id"]
        is_owner = tasks_mod.slugify_screener(owner["owner_username"]).casefold() == slug.casefold()
        account = None if is_owner else auth.get_user(screener)
        with closing(sqlite3.connect(store.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            recorded = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'team_task_protocol'"
            ).fetchone()
            header = read_task_discovery_header_on(conn, task_id=info.task_id) if recorded else None
            if header is not None and header.binding.owner_user_id != owner_id:
                raise collaboration_mod.OwnerUnavailableError("protocol and task owner disagree")
            registered = header is not None and (is_owner or (
                account is not None and active_source_on(
                    conn, task_instance_id=header.binding.task_instance_id,
                    source_user_id=account["id"]) is not None))
        if not registered and not (is_owner and collaboration_mod.has_non_owner_grants(
                store, task_id=info.task_id, owner_user_id=owner_id)):
            return
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except (collaboration_mod.OwnerUnavailableError, TerminalRegistryPayloadInvalid,
            TerminalRegistryUnavailable) as exc:
        raise HTTPException(503, "任务属主状态暂时无法确认，请稍后重试。") from exc
    raise HTTPException(503, {
        "error_code": "screening_library_missing",
        "message": "资料库缺失。请恢复原库后重试。",
    })


def _screener_db(info: tasks_mod.TaskInfo, screener: str, *, ensure: bool = True) -> Path:
    """筛选员 -> ``{task_dir}/{slug}.db``（懒建库；路径白名单校验）。

    - ``ensure=False`` 供只读状态查询使用（R6-U4/#24）：不建库、不跑自愈
      DDL，写路径保持懒建。
    - r6 #29：slug 撞任务目录保留库名（collaboration.db）且该路径已是协作
      权限库（可读出属主）时拒绝（409 撞名改名指引）——升级前已存在的撞名
      授权成员会把整套筛选表灌进协作库（实测 2→50 张表）。仅当该文件确为
      协作库时拒绝：legacy 时代以同名落库的个人数据库（无属主记录）保持
      历史可用（R2：不新增对合法存量输入的拒绝）。
    - 包 S3（首开/升级热路径）：``init_db`` 是每个请求的懒建/自愈入口，
      坏库字节（``sqlite3.DatabaseError``）/IO 读失败此前逃逸成全局 500。
      捕获面收口到 ``DatabaseError``（含 ``OperationalError`` 子类）与
      ``OSError`` → 标准 503 词条（G/I/L/main503-r2 同款）；正常建库/升级
      路径零行为变化。"""
    slug = tasks_mod.slugify_screener(screener)
    db = info.dir / f"{slug}.db"
    if not is_within(db, info.dir):
        raise _bad("非法筛选员名。", 400)
    if f"{slug}.db".casefold() == collaboration_mod.DB_FILENAME.casefold() and db.is_file():
        try:
            reserved_owner = collaboration_mod.get_owner(db, task_id=info.task_id)
        except collaboration_mod.CollaborationStoreCorruptError:
            raise  # 全局处理器：desktop 409 修库指引 / server 503 fail-closed
        except collaboration_mod.OwnerUnavailableError as exc:
            raise HTTPException(503, "任务属主状态暂时无法确认，请稍后重试。") from exc
        if reserved_owner is not None:
            raise HTTPException(
                409, {"error_code": "collaboration_reserved_name",
                      "message_key": "coding.collaboration_reserved_name", "params": {},
                      "details": "Username collides with the reserved collaboration database filename",
                      "message": COLLABORATION_RESERVED_NAME_MESSAGE})
    if ensure:
        # 文件在、可是空的：往下走会把它当成新库补齐表，读出来就是「这个人一条记录都没有」。
        unreadable = library_unreadable.empty_file_refusal(db)
        if unreadable is not None:
            raise unreadable
        try:
            if not db.exists():
                _guard_missing_screening_library(info, screener, slug)
            db_mod.init_db(db)  # 幂等：确保表齐全（首次使用即建库）
        except sqlite3.ProgrammingError:
            raise  # 调用写法缺陷不伪装成库不可用（tables_api 复审 #05 先例）
        except OSError as exc:
            # 包 S3：init_db 的 IO/读失败 → 标准 503（不再全局 500）。
            raise screener_library_busy_http() from exc
        except sqlite3.DatabaseError as exc:
            # 文件本身坏了（不是数据库、损坏、缺表）：说「文件坏了，恢复原来的库文件」；
            # 被占用、认不出的还是下面那句「可能正被占用，稍后重试」。
            unreadable = library_unreadable.member_refusal(exc)
            if unreadable is not None:
                raise unreadable from exc
            # 包 S3：坏库字节/锁忙/语句级失败 → 标准 503（I+L 同款口径）。
            raise screener_library_busy_http() from exc
    return db


def _import_history_db(info: tasks_mod.TaskInfo) -> Path:
    path = info.dir / "import_history.sqlite3"
    if not is_within(path, info.dir):
        raise _bad("非法任务路径。", 400)
    return path


def _pdfs_dir(info: tasks_mod.TaskInfo) -> Path:
    d = info.dir / "pdfs"
    if not is_within(d, info.dir):
        raise _bad("非法路径。", 400)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _article_dump(art) -> dict:
    """Article -> JSON dict（raw 展开为对象，避免双重编码）。"""
    d = art.to_dict()
    try:
        d["raw"] = json.loads(d.get("raw") or "{}")
    except (ValueError, TypeError):
        d["raw"] = {}
    return d


def _run_export(exporter, suffix: str) -> bytes:
    """把 coscreen 导出函数的落盘产物读为字节（临时目录，用后即删）。"""
    workdir = Path(tempfile.mkdtemp(prefix="cobook_export_"))
    try:
        out = exporter(workdir / f"export{suffix}")
        return Path(out).read_bytes()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _file_response(data: bytes, media_type: str, filename: str) -> Response:
    safe_name = clean_upload_name(filename, "download")
    ascii_name = safe_name.encode("ascii", "ignore").decode("ascii") or "download"
    # U5-P6：非 ASCII 文件名必须百分号编码后再进头部（starlette 只接受
    # latin-1，中文任务名/文献名直接拼接会 UnicodeEncodeError -> 500）。
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; "
                f"filename*=UTF-8''{quote(safe_name, safe='')}"
            )
        },
    )


def _frame_rows(frame: pd.DataFrame, limit: int = 2000) -> list[dict]:
    """DataFrame -> JSON 安全行列表（NaN/numpy 已处理，行数封顶）。"""
    text = frame.head(limit).to_json(orient="records", force_ascii=False)
    return json.loads(text) if text else []


def _upload_text_frame(filename: str, data: bytes) -> pd.DataFrame:
    """上传字节 -> 决策 DataFrame（列校验用 coscreen.load_decisions_csv）。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="cobook_upload_"))
    try:
        path = tmpdir / clean_upload_name(filename, "decisions.csv")
        path.write_bytes(data)
        return load_decisions_csv(path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _upload_matrix_frame(data: bytes) -> pd.DataFrame:
    """上传字节 -> 编码矩阵 DataFrame（宽表；zotero_key 必需由 merge_coding 校验）。"""
    return pd.read_csv(
        BytesIO(data), dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )


# ---------------------------------------------------------------------------
# 健康检查与认证
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict:
    """存活探针（公开；不含任何用户或系统信息）。"""
    return {"status": "ok"}


@app.get("/api/runtime")
def runtime() -> dict:
    return {"version": current_version(), "mode": "server" if _server_mode() else "desktop",
            "storage": "server" if _server_mode() else "local",
            "restart_supported": not _server_mode() and _desktop_restart_callback is not None,
            "instance_id": _desktop_instance_id,
            # The page reads this once when it enters the app (switch-then-save, skip without reload).
            "decision_save_in_background": runtime_switches.DECISION_SAVE_IN_BACKGROUND,
            # The page reads this once as well: may it submit the decisions ticked in the list in
            # batches of 50? The two batch routes work either way.
            "decision_batch_submit": runtime_switches.DECISION_BATCH_SUBMIT,
            # Reported for troubleshooting only: activated source records keep no stored
            # payload copies; the reads rebuild them from the article row.
            "activated_copies_not_stored": runtime_switches.ACTIVATED_COPIES_NOT_STORED,
            # The page reads this once as well: may it show the article tags (the block on the
            # reading card, the tags on the list rows and in the filter panel)? Off, unreadable
            # or an older server: the page shows nothing of the tags.
            "article_tags": runtime_switches.ARTICLE_TAGS,
            # The page reads this once as well: may it show the task library tidying (the block in
            # the task settings, the line under a refused import)? Off, unreadable or an older
            # server: the page shows nothing of it and asks nothing of it.
            "library_compaction": runtime_switches.COMPACT_LIBRARY_ON_OPEN,
            # The page reads this once as well: may it show the entry button of the coding review
            # desk and open the desk? Off: no entry and the desk does not open. An answer without
            # the item (an older server), or none that can be read: the page shows the entry.
            "coding_review_page": runtime_switches.CODING_REVIEW_PAGE,
            **({"import_ai_batch_review": True} if runtime_switches.IMPORT_AI_BATCH_REVIEW else {}),
            **({"pdfcraft": True} if runtime_switches.PDFCRAFT else {}),
            # The page reads this once as well: may it show the team consensus review of risk of
            # bias (its entry in the analysis page, the notice and the button on the personal tool,
            # the appraisal button)? Off hides them and redirects the review to the personal tool.
            # An older server or an unreadable response leaves them visible.
            "team_rob_page": runtime_switches.TEAM_ROB_PAGE, **({"arbitration_hub": True} if runtime_switches.ARBITRATION_HUB else {})}


_desktop_restart_callback = None
_desktop_instance_id = uuid.uuid4().hex


def configure_desktop_restart(callback) -> None:
    """Install the local desktop server's graceful shutdown callback."""
    global _desktop_restart_callback
    _desktop_restart_callback = callback


@app.post("/api/app/restart")
def restart_desktop_app(user: dict = Depends(require_user)) -> dict:
    return _request_desktop_action("restart")


@app.post("/api/app/shutdown")
def shutdown_desktop_app(user: dict = Depends(require_user)) -> dict:
    return _request_desktop_action("shutdown")


def _request_desktop_action(action: str) -> dict:
    """Gracefully stop our worker; the supervisor decides whether to relaunch."""
    if _server_mode() or _desktop_restart_callback is None:
        raise HTTPException(404, "Software restart is available only in the desktop app.")
    request_file = os.environ.get("REVIEWFLOW_RESTART_REQUEST_FILE")
    if not request_file:
        raise HTTPException(503, "Desktop restart supervisor is unavailable.")
    try:
        marker = Path(request_file)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(action, encoding="ascii")
    except OSError as exc:
        raise HTTPException(503, "Could not request an app restart.") from exc
    threading.Timer(1.0, _desktop_restart_callback).start()
    return {"accepted": True}


@app.get("/api/app-update/check")
def app_update_check() -> dict:
    """Check the public stable GitHub Release; server deployments cannot self-update."""
    if _server_mode():
        return {"supported": False, "current_version": current_version(), "has_update": False}
    return {"supported": True, **check_latest_release()}


@app.post("/api/auth/register")
def register(body: CredentialsIn, request: Request) -> dict:
    # U5-P5/R6-S1：按直连对端 IP 分桶（XFF 一律不信任，IPv6 归一 /64），
    # 见 rate_limit_key；429 文案标明计数维度，方便运维定位（反代部署应由
    # 反代层 limit_req）。
    # 语义如实记录（r6 #39/#45 后更正——旧注释「peek 先挡/失败补记/成功
    # 清零」与本实现不符）：peer 维用 check() 原子占位（防并发放大）；
    # 注册**失败**（重名/校验类 AuthError）refund 退回**本次占位**——重名
    # 重试不占额的宽容语义保留，且重名检查已前移到 auth.create_user 的
    # bcrypt 之前（失败路径不烧 rounds=12 哈希，无限轰炸不再消耗 CPU）；
    # 注册**成功计入 peer 配额**（不退款）：注册走 bcrypt，成功量也须有
    # 上限（复审 #41「连续 6 次成功注册全 200」旁路），5 次/分钟/对端。
    peer_key = rate_limit_key(
        "register",
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
    )
    allowed, retry_after = login_limiter.check(peer_key)
    if not allowed:
        raise HTTPException(
            429, "注册尝试过于频繁，请稍后再试（按连接来源 IP 计数）。",
            headers={"Retry-After": str(retry_after)})
    try:
        user = auth.create_user(body.username, body.password)
    except auth.AuthError as exc:
        login_limiter.refund(peer_key)  # 注册失败（重名/校验）退回占位
        raise _bad(str(exc)) from exc
    # 注册**成功计入 peer 配额**（不退款）：注册走 bcrypt，成功量也须有
    # 上限（复审 #41「连续 6 次成功注册全 200」旁路），5 次/分钟/对端。
    # authb（复审 L7/M1）：新签令牌恒带 pv（可吊销）；响应不回显
    # pwd_version（那是「改密次数」计数，未登记契约=信息泄露）。
    return {"token": auth.create_access_token(
                user["id"], user["username"], pwd_version=1),
            "user": user}


@app.post("/api/auth/login")
def login(body: CredentialsIn, request: Request) -> dict:
    # 复审（鉴权重回归收口）：双维限流——
    # - peer 维（对端 IP，IPv6 归一 /64）：check() **原子占位**（占位与
    #   判定同临界区，防并发放大；防 bcrypt 口令猜解耗 CPU），成功仅退回
    #   本次占位；peer 维**先行判定**（双桶皆满时按 peer 维文案，回归钉
    #   钉住该顺序）；
    # - 账号维（对端+用户名 / r6 #46 增全局用户名键）：只计**失败**；成功
    #   即清零该账号的失败桶（handoff「只对失败尝试计数，成功即清零」按
    #   账号维度成立）——他人成功登录不再清空受害者的失败记录，「4 错+1
    #   成功循环」旁路由此闭合；同一账号 5 次失败后被锁定（含正确密码
    #   429，防猜解）。
    # r6 #46（账号维 429 生效顺序）：账号桶此前只按「peer+用户名」分键，
    #   与 peer 桶按同一批失败事件 1:1 增长（len(acct) ≤ len(peer) 恒成立），
    #   peer 维先判时「按账号计数」分支在真实路径不可达（死分支，r6 实测
    #   自然序列只出 peer 维文案）。补 **全局用户名键**（跨对端生效）：
    #   攻击者轮换源 IP/对端绕过各 peer 桶后，同一账号 5 次失败仍触发账号
    #   维 429，分支可达；peer 维仍先行，单对端场景的文案顺序不变。
    #   DoS 面**升级**如实登记（r6 #46 第二/三轮实测，非「同量级」）：
    #   单对端锁需占用同出口 IP 的 5 次配额（换网络即恢复）；全局键下攻击者
    #   用 5 个不同来源各打 1 次即把 login:acct=<name> 打满，第 6 个来源起
    #   该账号即 429（含正确密码）。
    #   缓解**仅部分有效**，不得写成已闭环（三轮评审宁可中继/代理放大：
    #   真实端点 12s 间隔、单 IP 累计 6 次全部 401，peer 桶只到 5 从未触发
    #   429，受害者第 6 次后仍 429「按账号计数」）：
    #   - 已做：全局键命中时**不退** peer 占位（refund 只给 account_key 命中，
    #     见下）——同一来源反复锁号会吃满自己的 peer 桶，1 分钟最多 5 次；
    #   - 未闭合：攻击者**轮换来源**（或多跳中继/僵尸网络）即可绕开该代价，
    #     全局账号锁定仍可被低成本持续续锁。这是「使账号维分支可达」的必然
    #     代价；是否可接受属产品裁决（本组不擅自核销），残余在此显式登记。
    peer_key = rate_limit_key(
        "login",
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
    )
    username_key = str(body.username).strip().lower()
    account_key = f"{peer_key}|acct={username_key}"
    global_account_key = f"login:acct={username_key}"
    allowed, retry_after = login_limiter.check(peer_key)
    if not allowed:
        raise HTTPException(
            429, "登录尝试过于频繁，请 1 分钟后再试（按连接来源 IP 计数）。",
            headers={"Retry-After": str(retry_after)})
    account_allowed, account_retry = login_limiter.peek(account_key)
    if not account_allowed:
        login_limiter.refund(peer_key)
        raise HTTPException(
            429, "该账号登录失败次数过多，请 1 分钟后再试（按账号计数）。",
            headers={"Retry-After": str(account_retry)})
    global_allowed, global_retry = login_limiter.peek(global_account_key)
    if not global_allowed:
        # r6 #46：全局键命中**不退** peer 占位（本次 check 已计入），同一来源
        # 反复锁号会吃满自己的 peer 桶；**但轮换来源/中继仍可绕开**（见函数
        # 上方注释的残余登记，不宣称已闭环）。本对端账号桶命中仍退款（同一
        # 对端被自己打满时不额外罚，与既有语义一致）。
        raise HTTPException(
            429, "该账号登录失败次数过多，请 1 分钟后再试（按账号计数）。",
            headers={"Retry-After": str(global_retry)})
    user = auth.authenticate(body.username, body.password)
    if user is None:
        login_limiter.record(account_key)
        login_limiter.record(global_account_key)
        raise _bad("用户名或密码错误。", 401)
    # U4-P2：历史上已注册、但用户名与任务目录保留库名（collaboration.db）
    # 相撞的账号：不阻断登录、不破坏数据，在响应中给出改名指引。
    warnings = []
    if auth.reserved_screener_collision(user["username"]):
        warnings.append(
            "您的用户名与任务协作数据库保留文件名（collaboration.db）冲突，"
            "团队协作功能不可用；请改用其他用户名注册新账号使用协作功能，"
            "本账号的历史数据保持不变。"
        )
    login_limiter.refund(peer_key)
    login_limiter.reset(account_key)
    login_limiter.reset(global_account_key)
    # 2.1.5 记住我/authb（M1）：一切新签令牌恒带 pv（可被改密/重置吊销——
    # 重置是产品唯一凭据补救动作，短令牌重置后仍存活 24h 属实质缺口）；
    # remember 只改时长。响应剥 pwd_version（L7：改密计数不入契约面）。
    hours = auth.TOKEN_TTL_HOURS * 7 if body.remember else None
    token = auth.create_access_token(
        user["id"], user["username"], ttl_hours=hours,
        pwd_version=user.get("pwd_version", 1))
    return {"token": token,
            "user": {"id": user["id"], "username": user["username"]},
            "warnings": warnings,
            "expires_in": (hours if hours is not None else auth.TOKEN_TTL_HOURS) * 3600}


@app.post("/api/auth/reset")
def password_reset(body: PasswordResetIn, request: Request) -> dict:
    """找回密码（2.1.5，双模式重置码；用户裁定 2026-11-11）。

    服务器部署=管理员跑 build/scripts/reset_code.py 取码线下转交；单机=
    安装目录 windows_start.py --reset-user 弹码。限流/防枚举对齐 login：
    peer check 占位+账号/全局键 peek；用户不存在与码不匹配同一文案，
    不存在路径跑 dummy_verify 等时；新密码规则先行校验（不烧码）；成功
    set_password（哈希+pwd_version+1，全部带 pv 令牌即时失效）。

    authb 复审补三件：①用户名 strip 后才进码库（空白键错位曾让合法请求
    401 还烧限流桶）；②set_password 异常时 rearm 码（烧码后置——先消费
    后落库无事务，库锁曾让码烧掉而口令未改）；③成功后 revoke_all_codes
    回收兄弟码（否则泄露的兄弟码在余下 15 分钟内仍可再改密）。限流残余
    如实登记（对齐 login 侧 r6#46 口径）：全局账号键 reset:acct=<name>
    跨来源生效，未认证者在任意来源各 1 次共 5 次错码即可让本人持正确码
    也 429（60 秒）；轮换来源可持续续锁覆盖 15 分钟码窗——使「跨来源锁
    定」可达的必然代价，产品取舍已接受，不宣称闭环。
    """
    from custom_backend import auth_recovery

    peer_key = rate_limit_key(
        "reset",
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
    )
    allowed, retry_after = login_limiter.check(peer_key)
    if not allowed:
        raise HTTPException(
            429, "重置尝试过于频繁，请 1 分钟后再试（按连接来源 IP 计数）。",
            headers={"Retry-After": str(retry_after)})
    username_key = str(body.username).strip().lower()
    account_key = f"{peer_key}|reset:acct={username_key}"
    global_key = f"reset:acct={username_key}"
    account_allowed, account_retry = login_limiter.peek(account_key)
    if not account_allowed:
        login_limiter.refund(peer_key)
        raise HTTPException(
            429, "该账号重置失败次数过多，请 1 分钟后再试（按账号计数）。",
            headers={"Retry-After": str(account_retry)})
    global_allowed, global_retry = login_limiter.peek(global_key)
    if not global_allowed:
        raise HTTPException(
            429, "该账号重置失败次数过多，请 1 分钟后再试（按账号计数）。",
            headers={"Retry-After": str(global_retry)})
    try:
        auth.validate_password(body.new_password)  # 规则先行：不烧码
    except auth.AuthError as exc:
        login_limiter.refund(peer_key)  # 校验类失败不占额（register 同口径）
        raise _bad(str(exc)) from exc
    user = auth.get_user(body.username)
    canonical = str(body.username).strip()
    if user is not None:
        ok = auth_recovery.consume_reset_code(canonical, body.code)
    else:
        auth_recovery.dummy_verify(body.code)  # 等时垫，结果不使用
        ok = False
    if not ok:
        login_limiter.record(account_key)
        login_limiter.record(global_key)
        raise _bad("用户名或重置码无效。", 401)
    try:
        auth.set_password(user["id"], body.new_password)
    except Exception:
        # authb（复审 M6）：烧码后置——落库失败把码还回去（过期侧无意义），
        # 用户可同码重试，不再「码已烧而口令未改」。异常仍上抛按 5xx 兜底。
        auth_recovery.rearm_reset_code(body.code)
        raise
    # authb（复审 M4）：回收该用户其余活码——重置成功即止损，兄弟码不得
    # 在余下 TTL 内再次改密。
    auth_recovery.revoke_all_codes(canonical)
    login_limiter.refund(peer_key)
    login_limiter.reset(account_key)
    login_limiter.reset(global_key)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: dict = Depends(require_user)) -> dict:
    return {"user_id": user["user_id"], "username": user["username"]}


#: U5-P10：SSE 事件流短期票据（60 秒一次性，r6 #41 对齐 handoff「票据 60s
#: 一次性」——此前 300s；EventSource 无法设 Authorization 头）
_event_tickets = EventTicketStore(ttl_seconds=60)


@app.post("/api/events/ticket")
def issue_event_ticket(user: dict = Depends(require_user)) -> dict:
    """凭 Bearer 换一次性短期票据（60 秒），供 EventSource 连接 /api/events。

    取代把 24h JWT 放进 URL 查询参数的旧方案（完整凭据进入反代/访问日志
    与浏览器历史）；票据一次性、短时效，泄露不可重放。
    """
    ticket, expires_in = _event_tickets.issue(user["user_id"], user["username"])
    return {"ticket": ticket, "expires_in": expires_in}


@app.get("/api/events")
async def task_events(request: Request,
                      ticket: str | None = Query(default=None),
                      token: str | None = Query(default=None),
                      authorization: str | None = Header(default=None)):
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    # r6 #41（query token 下线时间表：先 Deprecation 头、后 410）：
    # 只要 URL 里出现 `?token=` 就 410——**不看请求是否另带 Bearer、也不看
    # 是否另带 ticket**（r8 复审实测：上一版把本判定放在 `else:` 分支里，
    # `?ticket=<有效票>&token=<24h JWT>` 先走 ticket 分支即 200，token 的
    # 410 被整体跳过——并存即可绕开下线）。各类凭证的失效语义必须独立生效，
    # 不能用「另一类凭证有效」把本类的下线决定短路掉；故本判定前移到凭证
    # 分派之前，对所有并存组合都成立。
    #
    # 已知后果（**未获产品签署，待裁决**，不在本组擅自核销）：v2.1.3
    # 已发布标签页仍用 `/api/events?token=`（git show v2.1.3:custom_frontend/
    # index.html 实测），升级后未刷新的标签页会撞 410 → 只剩 30s 轮询、
    # 协作通知实时性丢失，刷新页面即恢复。handoff
    # （docs/handoff/r6-review-fixes/upload-security.md:39）要求
    # 「先 Deprecation 头、后 410」的时间表，本组无法自行证明「后 410」
    # 的时点已到；若产品要求保留一个版本周期的 200+Deprecation，改回
    # 本节为加头放行即可（r7 的既有实现形态）。出货前端只用 `?ticket=`
    # （custom_frontend/index.html:5571-5575：先 POST 换票再
    # `EventSource('/api/events?ticket=' + ...)`，URL 中从不带 token），
    # 因此本判定不会影响现行 SSE 客户端。
    if token is not None:
        raise HTTPException(
            410,
            "事件流 token 查询参数已下线（410 Gone）：完整 JWT 进 URL 会"
            "泄漏到反代/访问日志与浏览器历史；请先 POST /api/events/ticket"
            " 换取一次性短期票据，再以 ?ticket= 连接 /api/events。",
            headers={
                "Deprecation": "true",
                "Warning": '299 reviewflow "token query parameter is removed'
                           ' (410); use POST /api/events/ticket"',
            })
    if ticket is not None:
        # U5-P10：短期一次性票据（POST /api/events/ticket 换取）。签发时已
        # 走完整 require_user 校验，这里只恢复身份并立即消费（防重放）。
        payload = _event_tickets.consume(ticket)
        if payload is None:
            raise HTTPException(401, "事件票据无效或已过期，请重新获取。",
                                headers={"WWW-Authenticate": "Bearer"})
        user = {"user_id": payload["user_id"], "username": payload["username"]}
    else:
        # EventSource cannot set a Bearer header. Reuse all normal auth checks.
        user = require_user(request, authorization)

    async def stream():
        queue = BUS.subscribe(user["user_id"])
        try:
            yield "retry: 10000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                else:
                    yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        finally:
            BUS.unsubscribe(user["user_id"], queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers=headers)


# ---------------------------------------------------------------------------
# 任务 CRUD
# ---------------------------------------------------------------------------

def _team_active_screeners(info: tasks_mod.TaskInfo) -> list[dict] | None:
    """team 任务的当前筛选职责/角色配置投影（2.1.6 FLOW II-A，窄范围新增键）。

    personal/legacy 不强行套成员表（返回 None=键不出现）。读取失败按
    「暂不可读不归零」原则**省略键**（列表端点绝不因单任务投影失败 500），
    不返回误导性空名单。fix-r1 R9：已确认 team 后协作库不可读（数据层返回
    None）同样省略键——真实空名册在数据层不可能（属主恒在名册），绝不伪装
    ``active_screeners: []``；账户库查询/映射的已知存储异常按条目降级为
    ``username: null``（成员保留，user_id 为稳定身份），不以缺账号/查询失败
    判定成员无效。字段合同见 TEAM_FLOW_ROLE_FRONTEND_HANDOFF。
    """
    try:
        if not _task_is_team(info):
            return None
        roster = collaboration_mod.active_screening_roster(
            _collaboration_store(info), task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        logger.warning("active_screeners 投影跳过（协作库损坏）：%s", info.task_id)
        return None
    except collaboration_mod.OwnerUnavailableError:
        logger.warning("active_screeners 投影跳过（暂不可读）：%s", info.task_id)
        return None
    except HTTPException as exc:
        # _task_is_team/roster 对暂不可读已映射 503——列表端点不因单任务
        # 投影失败整体失败（省略键，绝不伪装成空名单）。
        logger.warning("active_screeners 投影跳过（%s）：%s", exc.status_code, info.task_id)
        return None
    if roster is None:
        # R9：库不存在/属主绑定不匹配＝名册不可读（可读名册恒含属主），
        # 省略键——与"真实空名册"（数据层不可能出现）明确区分。
        logger.warning("active_screeners 投影省略（协作库不可读/绑定异常）：%s", info.task_id)
        return None
    projected = []
    for entry in roster:
        username = None
        try:
            account = auth.get_user_by_id(entry["user_id"])
            username = account["username"] if account else None
        except (sqlite3.Error, OSError) as exc:
            # R9：账户库锁忙/暂时不可读等已知存储异常→该条目 username 降级
            # 为 null（成员保留）；不是成员无效，也不拖垮任务列表。
            logger.warning("active_screeners 用户名解析降级（user_id=%s）：%s",
                           entry["user_id"], exc)
        projected.append({
            "user_id": entry["user_id"],
            "username": username,
            "slug": tasks_mod.slugify_screener(username) if username else None,
            "is_owner": entry["is_owner"],
            "role": entry["role"],
            "source": entry["source"],
            "required": entry["required_screener"],
            "config": entry["config"],
        })
    return projected


def _read_task_roster_snapshot(info: tasks_mod.TaskInfo) -> tuple[str, list[dict]]:
    """Materialize collaboration facts in one read transaction; never authorize.

    The first sqlite_master SELECT establishes the collaboration snapshot, not
    BEGIN or response time. Owner workflow, accounts and task.json are separate
    stores: this deliberately makes no cross-store atomicity claim.
    """
    import stat

    if (not isinstance(info.task_id, str) or info.task_id != info.task_id.strip()
            or not 1 <= len(info.task_id) <= 200
            or any(ch in info.task_id for ch in "/\\\x00")):
        return "unknown", []
    try:
        task_dir = Path(info.dir).resolve()
        collab_path = (task_dir / collaboration_mod.DB_FILENAME).resolve()
        if not is_within(collab_path, task_dir):
            return "unknown", []
        collab_uri = collab_path.as_uri() + "?mode=ro"
    except (ValueError, TypeError):
        # Only path construction/encoding of supplied data is downgraded here.
        return "unknown", []
    try:
        file_stat = collab_path.stat()
    except FileNotFoundError:
        # Compatibility with uninitialized legacy tasks, not historical proof.
        return "compatibility", []
    if not stat.S_ISREG(file_stat.st_mode):
        return "unknown", []

    # A disappearance after stat reaches connect(mode=ro) and is unavailable;
    # it must not be reinterpreted as a legacy task or create a new main DB.
    # 包 main503-r2：站内收口 sqlite3.DatabaseError（坏库字节等连接级失败）
    # ——与 _task_roster_projection 外层既有降级同口径（status=unavailable、
    # 省略 active_screeners），不新增 503、不改可见性/授权/返回数据语义。
    try:
        conn = sqlite3.connect(collab_uri, uri=True, timeout=0.25)
    except sqlite3.DatabaseError as exc:
        logger.warning("roster snapshot storage failure (unavailable): %r", exc)
        return "unavailable", []
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN DEFERRED")
            cursor.execute("SELECT name, type FROM sqlite_master "
                           "WHERE name LIKE 'collaboration_%'")
            structures = dict(cursor.fetchall())
            if structures.get("collaboration_task") != "table":
                return ("unknown" if structures else "compatibility"), []
            cursor.execute("SELECT singleton, task_id, owner_user_id, "
                           "owner_username, created_at FROM collaboration_task")
            owners = cursor.fetchall()
            if len(owners) != 1:
                return "unknown", []
            singleton, bound_task, owner_id, owner_name, created_at = owners[0]
            if (type(singleton) is not int or singleton != 1
                    or bound_task != info.task_id
                    or type(owner_id) is not int or owner_id <= 0
                    or not isinstance(owner_name, str)
                    or not 1 <= len(owner_name) <= 64
                    or owner_name != owner_name.strip()
                    or any(ch in owner_name for ch in "/\\\x00")
                    or not isinstance(created_at, str) or not created_at):
                return "unknown", []
            if structures.get("collaboration_role_grants") != "table":
                return "unknown", []
            cursor.execute("SELECT user_id, role FROM collaboration_role_grants")
            grants = cursor.fetchall()
            if any(type(uid) is not int or uid <= 0
                   or role not in ("coder", "reconciler") for uid, role in grants):
                return "unknown", []
            # Optional old-version tables remain optional. Present but broken
            # structures/data are not silently interpreted as default settings.
            if "collaboration_business_role" in structures:
                if structures["collaboration_business_role"] != "table":
                    return "unknown", []
                cursor.execute("SELECT user_id, business_role "
                               "FROM collaboration_business_role")
                choices = cursor.fetchall()
                if (len({row[0] for row in choices}) != len(choices)
                        or any(type(uid) is not int or uid <= 0
                               or role not in ("coder", "reconciler")
                               for uid, role in choices)):
                    return "unknown", []
            if "collaboration_settings" in structures:
                if structures["collaboration_settings"] != "table":
                    return "unknown", []
                cursor.execute("SELECT key, value FROM collaboration_settings")
                settings = cursor.fetchall()
                if (len({row[0] for row in settings}) != len(settings)
                        or any(not isinstance(key, str) or not isinstance(value, str)
                               for key, value in settings)):
                    return "unknown", []
            if "collaboration_member_settings" in structures:
                if structures["collaboration_member_settings"] != "table":
                    return "unknown", []
                cursor.execute("SELECT user_id, screening_enabled "
                               "FROM collaboration_member_settings")
                member_settings = cursor.fetchall()
                if (len({row[0] for row in member_settings}) != len(member_settings)
                        or any(type(uid) is not int or uid <= 0
                               or type(enabled) is not int or enabled not in (0, 1)
                               for uid, enabled in member_settings)):
                    return "unknown", []
            # Validate SQLite data shapes above instead of catching arbitrary
            # TypeError/ValueError from role-resolution code (which can be bugs).
            state = collaboration_mod.read_team_role_state_on(
                conn, task_id=info.task_id)
            if state["classification"] != "owner_match":
                return "unknown", []
            participants = state["participants"]
            expected_ids = {owner_id} | {row[0] for row in grants}
            if ({entry["user_id"] for entry in participants} != expected_ids
                    or len(participants) != len(expected_ids)
                    or state["owner"]["owner_user_id"] != owner_id):
                return "unknown", []
            if any(uid != owner_id for uid, role in grants):
                # Grants prove team even before latch commit or owner DB creation.
                return "available", participants

            try:
                owner_path = (task_dir / (
                    tasks_mod.slugify_screener(owner_name) + ".db")).resolve()
                if (owner_path == collab_path
                        or not is_within(owner_path, task_dir)):
                    return "unknown", []
                owner_uri = owner_path.as_uri() + "?mode=ro"
            except (ValueError, TypeError):
                return "unknown", []
            try:
                owner_stat = owner_path.stat()
            except FileNotFoundError:
                return "compatibility", []
            if not stat.S_ISREG(owner_stat.st_mode):
                return "unknown", []
            # 包 main503-r2：同款站内收口（外层降级口径不变）。
            try:
                owner_conn = sqlite3.connect(owner_uri, uri=True, timeout=0.25)
            except sqlite3.DatabaseError as exc:
                logger.warning("roster snapshot storage failure (unavailable): %r", exc)
                return "unavailable", []
            try:
                owner_cursor = owner_conn.cursor()
                try:
                    owner_cursor.execute("BEGIN DEFERRED")
                    owner_cursor.execute("SELECT type FROM sqlite_master "
                                         "WHERE name='workflow_state'")
                    workflow = owner_cursor.fetchone()
                    if workflow is None:
                        return "compatibility", []
                    if workflow[0] != "table":
                        return "unknown", []
                    owner_cursor.execute("SELECT singleton, team_latched "
                                         "FROM workflow_state")
                    rows = owner_cursor.fetchall()
                    if (len(rows) != 1 or type(rows[0][0]) is not int
                            or rows[0][0] != 1):
                        return "unknown", []
                    latch = rows[0][1]
                    if latch is None:
                        return "compatibility", []
                    if type(latch) is not int or latch not in (0, 1):
                        return "unknown", []
                    return ("available", participants) if latch == 1 else (
                        "not_applicable", [])
                finally:
                    owner_cursor.close()
            finally:
                try:
                    owner_conn.close()
                except sqlite3.Error:
                    logger.warning("roster owner connection cleanup failed")
                    raise
        finally:
            cursor.close()
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            logger.warning("roster collaboration connection cleanup failed")
            raise


def _readonly_roster_usernames(user_ids: list[int]) -> dict[int, str]:
    """Best-effort names, one short read-only connection; IDs remain authoritative.

    No auth connector/migrations/permission changes. SQLite may create normal
    WAL sidecars on Windows; mode=ro does not promise zero filesystem writes.
    """
    import stat

    try:
        try:
            users_path = (auth.data_dir() / "users.db").resolve()
            users_uri = users_path.as_uri() + "?mode=ro"
        except (ValueError, TypeError):
            logger.warning("roster account path is unconfirmed")
            return {}
        try:
            users_stat = users_path.stat()
        except FileNotFoundError:
            return {}
        if not stat.S_ISREG(users_stat.st_mode):
            return {}
        conn = sqlite3.connect(users_uri, uri=True, timeout=0.25)
        try:
            cursor = conn.cursor()
            try:
                cursor.execute("BEGIN DEFERRED")
                usernames = {}
                # 900 stays below SQLite's traditional 999 parameter limit.
                for start in range(0, len(user_ids), 900):
                    chunk = user_ids[start:start + 900]
                    cursor.execute("SELECT id, username FROM users WHERE id IN ("
                                   + ",".join("?" for uid in chunk) + ")", chunk)
                    for uid, username in cursor.fetchall():
                        if (type(uid) is int and uid in chunk
                                and isinstance(username, str) and username
                                and "\x00" not in username):
                            usernames[uid] = username
                return usernames
            finally:
                cursor.close()
        finally:
            try:
                conn.close()
            except sqlite3.Error:
                logger.warning("roster account connection cleanup failed")
                raise
    except sqlite3.ProgrammingError:
        raise
    except (sqlite3.Error, OSError):
        logger.warning("roster account names unavailable; preserving member IDs")
        return {}


def _capture_task_roster_snapshot(info: tasks_mod.TaskInfo) -> tuple[str, list[dict]]:
    """Read task-owned data and classify storage failures for display."""
    try:
        status, participants = _read_task_roster_snapshot(info)
    except sqlite3.ProgrammingError:
        raise
    except sqlite3.Error as exc:
        # Only missing schema is unknown; busy, I/O and corrupt DBs unavailable.
        message = str(exc).lower()
        status = ("unknown" if "no such column" in message
                  or "no such table" in message else "unavailable")
        logger.warning("roster snapshot storage failure (%s)", status)
        return status, []
    except OSError:
        logger.warning("roster snapshot filesystem unavailable")
        return "unavailable", []
    if status in ("unknown", "unavailable"):
        logger.warning("roster snapshot is %s", status)
    return status, participants


def _task_roster_projection(
    info: tasks_mod.TaskInfo, *, snapshot: tuple[str, list[dict]] | None = None,
) -> dict:
    """Display-only roster/status; never feed these five states into access gates."""
    status, participants = (_capture_task_roster_snapshot(info)
                            if snapshot is None else snapshot)
    if status != "available":
        return {"active_screeners_status": status}
    usernames = _readonly_roster_usernames([
        entry["user_id"] for entry in participants])
    projected = []
    for entry in participants:
        username = usernames.get(entry["user_id"])
        projected.append({
            "user_id": entry["user_id"],
            "username": username,
            "slug": tasks_mod.slugify_screener(username) if username else None,
            "is_owner": entry["is_owner"],
            "role": entry["role"],
            "source": entry["source"],
            "required": entry["required_screener"],
            "config": entry["config"],
        })
    return {"active_screeners_status": "available", "active_screeners": projected}


def _task_payload_fields(info: tasks_mod.TaskInfo, *, degraded: bool | None = None) -> dict:
    """Capture the task-owned fields shared by listing and mutation responses.

    The caller overrides the task.json degradation flag if the collaboration
    database is corrupt. The account-backed roster is projected separately.
    """
    return {
        "task_id": info.task_id,
        "name": info.display_name,
        "description": info.description,
        "screeners": tasks_mod.screener_options(info, DATA_DIR),
        "created_at": info.created_at,
        "last_used_at": info.last_used_at,
        "archived": info.archived,
        "degraded": info.degraded if degraded is None else degraded,
    }


def _task_payload(info: tasks_mod.TaskInfo) -> dict:
    payload = _task_payload_fields(info)
    payload.update(_task_roster_projection(info))
    return payload


@app.get("/api/tasks")
def list_all_tasks(
    background_tasks: BackgroundTasks,
    include_archived: bool = False,
    user: dict = Depends(require_user),
) -> dict:
    finished_deletes = TaskLockMiddleware.wait_for_list_snapshot()
    infos = tasks_mod.list_tasks(
        DATA_DIR,
        include_archived=include_archived,
        task_read_guard=lambda directory: TaskLockMiddleware.list_task_read(
            directory.name, finished_deletes),
    )

    rows = []
    for info in infos:
        # Protect task-owned files while checking visibility and capturing the row.
        with TaskLockMiddleware.list_task_read(info.dir.name, finished_deletes):
            try:
                visible, card = _listing_visibility(info, user)
                degraded = info.degraded
            except collaboration_mod.OwnerUnavailableError as exc:
                # In desktop mode, show a repairable entry to likely participants.
                visible = (isinstance(exc, collaboration_mod.CollaborationStoreCorruptError)
                           and not _server_mode()
                           and _probable_task_participant(info, user))
                card = None
                degraded = True
            if not visible:
                continue
            payload = _task_payload_fields(info, degraded=degraded)
            if card is not None:
                payload["owner_record"] = card
            roster = _capture_task_roster_snapshot(info)
        # Resolving display names only opens the account database. At this point
        # deletion can proceed without risking further reads of the moved task.
        payload.update(_task_roster_projection(info, snapshot=roster))
        rows.append(payload)
    # Preserve the existing retry response when a directory move can have
    # invalidated any row assembled before it.
    TaskLockMiddleware.check_list_after_projection(finished_deletes)
    # F2 触点之一：发出任务列表后清扫过期回收站条目。
    background_tasks.add_task(_sweep_trash_logged)
    return {"tasks": rows}


@app.post("/api/tasks", status_code=201)
def create_task(
    body: TaskCreateIn,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_user),
) -> dict:
    # R6-C1（复审收口：create_task 口）：保留名 'collaboration' 撞协作库文件名
    # （slug 同名 collaboration.db），撞名账号一旦成为属主会把整套筛选表灌进
    # 协作库（实测 2→50 张表）并使成员请求 500——与 invite/roles 同文案拒绝。
    if auth.reserved_screener_collision(user["username"]):
        # r6 #34：补 message（前端 errOf 仅在 payload.message 存在时走 T()，
        # 否则对象回退 JSON.stringify 直出原始 JSON）；文案复用已注册十语言
        # 的 COLLABORATION_RESERVED_NAME_MESSAGE。
        raise HTTPException(409, {"error_code": "collaboration_reserved_name",
                                  "message_key": "coding.collaboration_reserved_name", "params": {},
                                  "detail": "该用户名与系统保留的协作库名冲突，无法创建任务。",
                                  "message": COLLABORATION_RESERVED_NAME_MESSAGE})
    # R6-S2（复审洞 b）：create_task 内部 list_tasks 会读全部 task.json（查重
    # 名），与 GET /api/tasks 同样纳入删除互斥门，不读半删目录。
    deadline = time.monotonic() + TaskLockMiddleware.READ_DRAIN_TIMEOUT + 1.0
    while not TaskLockMiddleware.try_enter_list_read():
        if time.monotonic() >= deadline:
            raise HTTPException(503, "任务列表暂时不可用（正在执行删除），请稍后重试")
        time.sleep(0.02)
    try:
        info = tasks_mod.create_task(body.name, body.description, DATA_DIR)
        try:
            collaboration_mod.initialize_task_store(
                info.dir, task_id=info.task_id, owner_user_id=user["user_id"],
                owner_username=user["username"],
            )
            tasks_mod.register_screener(info.task_id, user["username"], DATA_DIR)
        except (sqlite3.Error, OSError) as exc:
            # R6-C2（复审）：initialize_task_store 半途失败会留下无协作库的
            # 「幽灵任务」目录（列表隐藏/删除 409/重名重建 409）。回滚刚建
            # 的任务目录后以可操作 500 失败，不留半初始化状态。
            shutil.rmtree(info.dir, ignore_errors=True)
            raise HTTPException(500, f"任务初始化失败已回滚，请重试：{exc}") from exc
        # P18 需求 2：新建可信 fresh 的显式准备与登记——collab 装 F2/F1/
        # receipts schema 并登记 creation_path="trusted_new_task" protocol 行
        # （coverage=new_covered），与带历史 task-package 导入（协议行随包
        # 保留原 instance/library）区分。准备/登记失败不回滚任务创建（任务
        # 本体已成立；后续可经 legacy adoption 显式补登记），仅如实记日志。
        try:
            _register_fresh_team_protocol(info, user)
        except Exception as exc:  # noqa: BLE001 - 登记失败不造幽灵回滚
            logger.warning("fresh team protocol registration deferred: "
                           "task=%s actor=%s: %s", info.task_id,
                           user["user_id"], exc)
        info = tasks_mod.find_task(info.task_id, DATA_DIR) or info
    except ValueError as exc:
        raise _bad(str(exc), 409) from exc
    finally:
        TaskLockMiddleware.exit_list_read()
    payload = _task_payload(info)
    background_tasks.add_task(_sweep_trash_logged)
    return payload


def _archived_report_keys_for_view(info: tasks_mod.TaskInfo, db: Path,
                                   user: dict) -> set[str]:
    """活动视图用的归档报告键（服务器模式下成员视角读属主库）。

    IRL-1 B2/D1-32/F-E：归档标记只写属主库，团队成员的库永远空集——
    成员视角必须按**属主库**的归档键过滤。读失败 = 未知：本函数抛
    503 ``storage_unavailable``，绝不静默当作无归档（否则归档报告会被
    放回一个仍可写入的活动视图）。

    ``list_articles`` 与 ``coding_queue_ep`` 此前各有一段逐字相同的「解析
    属主库 → 读归档键 → 译 503」；抽到此处后两个端点共用同一份口径
    （纯重构：同样的 503 载荷、同样的 ``message_key``，行为不变）。
    """
    from coscreen import review_corrections as _corrections
    whose = user["username"]
    try:
        if _server_mode():
            owner = collaboration_mod.get_owner(_collaboration_store(info),
                                                task_id=info.task_id)
            if owner is not None and owner["owner_user_id"] != user["user_id"]:
                source = info.dir / (
                    f"{tasks_mod.slugify_screener(owner['owner_username'])}.db")
                whose = str(owner["owner_username"])
            else:
                source = db
        else:
            source = db
    except collaboration_mod.OwnerUnavailableError as exc:
        # D1-76/复审应修 A：协作库本身损坏/锁忙、Owner 读取失败——不是某个
        # 筛选员库文件坏了，照旧按下面的通用 503 回答，不冒领「文件坏了」。
        raise HTTPException(503, {"error_code": "storage_unavailable",
                                  "message_key": "import_review.storage_unavailable",
                                  "params": {}, "retryable": True}) from exc
    try:
        return _corrections.archived_report_keys_for(source)
    except _corrections.ArchiveUnavailable as exc:
        # 库文件本身读不出来（不是数据库、损坏、缺表、空文件）：照实说
        # 「文件坏了，恢复原来的库文件」，params.libraries 说明是谁的库；
        # 被占用等其余原因还是原来的通用 503。开关关着 / 桌面模式回到原句。
        unreadable = library_unreadable.own_library_refusal(Path(source))
        if unreadable is not None:
            raise library_unreadable.unreadable_http(
                params={"libraries": [str(whose)]}) from exc
        # 属主库自身不可解析与归档表读失败同译：一律结构化 503
        # storage_unavailable，文本 503 不再从这条路径漏出（读端点全部同形）。
        raise HTTPException(503, {"error_code": "storage_unavailable",
                                  "message_key": "import_review.storage_unavailable",
                                  "params": {}, "retryable": True}) from exc


def _not_retrieved_report_keys_for_view(info: tasks_mod.TaskInfo, db: Path,
                                        user: dict) -> set[str]:
    """记为全文未获取的报告键（与归档键同一视角：服务器模式下读属主库）。

    检索记录是任务事实，只写属主库；读失败 = 未知：同归档键一样抛结构化
    503 ``storage_unavailable``，不静默当作没有未获取的报告。
    """
    from custom_backend.fulltext_retrieval import RetrievalUnavailable, not_retrieved_keys
    try:
        if _server_mode():
            owner = collaboration_mod.get_owner(_collaboration_store(info),
                                                task_id=info.task_id)
            if owner is not None and owner["owner_user_id"] != user["user_id"]:
                source = info.dir / (
                    f"{tasks_mod.slugify_screener(owner['owner_username'])}.db")
            else:
                source = db
        else:
            source = db
        return not_retrieved_keys(source)
    except (RetrievalUnavailable,
            collaboration_mod.OwnerUnavailableError) as exc:
        raise HTTPException(503, {"error_code": "storage_unavailable",
                                  "message_key": "import_review.storage_unavailable",
                                  "params": {}, "retryable": True}) from exc


def _stage2_progress_with_retrieval(info: tasks_mod.TaskInfo, db: Path, user: dict,
                                    archived: set[str]) -> dict:
    """单人/成员库口径的复筛进度块，全文未获取的报告同时离开总数与已完成。

    与已归档报告同一做法（总数与已完成一起缩小）；``not_retrieved`` 是离开的
    篇数，只在大于 0 时带上（没有这类报告时结果与原先逐字节相同）。

    进度在决定表上数之后（开关 ``PROGRESS_FROM_DECISIONS``）：只数一遍，归档和
    全文未获取各自去掉多少都从这一次里算；库没有文献目录版本时照旧分两次数。
    """
    unacquired = _not_retrieved_report_keys_for_view(info, db, user)
    if runtime_switches.PROGRESS_FROM_DECISIONS:
        once = stage2_progress_without(db, set(archived), unacquired)
        if once is not None:
            return once
    exclude = set(archived) | unacquired
    progress = (get_stage2_progress(db, exclude_keys=exclude) if exclude
                else get_stage2_progress(db))
    if unacquired:
        before = (get_stage2_progress(db, exclude_keys=set(archived)) if archived
                  else get_stage2_progress(db))
        progress["not_retrieved"] = before["total"] - progress["total"]
    return progress


def _frozen_snapshot_or_error(info: tasks_mod.TaskInfo, user: dict,
                              snapshot_id: str, *, mode: str = "reviewer",
                              ctx=None) -> dict:
    """按 id 读冻结 PRISMA 快照（带权限与可重现性校验），绝不回退当前值。

    * 快照不存在 / 模式不符 → 404 ``not_found``（team 快照只能配 ``mode=team``）；
    * 快照行缺逐格（残缺/不可重现）→ 409 ``snapshot_expired``。

    B4b-1 整改 R1：``mode`` 与 ``GET prisma-metrics`` 同一套约定；团队读门由
    调用方在任何 404 之前执行（``prisma_task_metrics.require_team_read``），
    本函数只管「该模式的快照存在且可重现」。权限沿用任务可见性
    （``_task_or_404`` 已在调用点执行）；快照位于属主库，同一任务内可读。
    """
    from contextlib import closing

    from coscreen import review_prisma_snapshots as _snapshots
    from coscreen import review_workflow as _workflow

    ctx = ctx or app.state.review_workflow.context(info.task_id, user)
    try:
        # 只读连接必须给 sqlite3.Row（快照读原语按列名取值）；_connect 的元组
        # 行会在这里 TypeError。
        with closing(_workflow.connect(ctx.owner_db, read_only=True)) as conn:
            frozen = _snapshots.load_snapshot(conn, snapshot_id)
    except sqlite3.DatabaseError as exc:
        logger.warning("冻结快照读取失败（降级 503）：%r", exc)
        raise screener_library_busy_http() from exc
    if frozen is None or frozen.get("mode") != mode:
        raise HTTPException(404, {"error_code": "not_found",
                                  "message_key": "prisma_metrics.not_found",
                                  "params": {"snapshot_id": snapshot_id},
                                  "details": None,
                                  "message": "快照不存在或不属于所请求的导出模式。"})
    if not frozen.get("cells"):
        raise HTTPException(409, {
            "error_code": "snapshot_expired",
            "message_key": "prisma_metrics.snapshot_expired",
            "params": {"snapshot_id": snapshot_id},
            "retryable": False,
            "message": "该快照已不可重现，请选择仍可读取的历史版本或重新预览。"})
    return frozen



def _current_output_state(info: tasks_mod.TaskInfo, user: dict, db: Path,
                          *, mode: str = "reviewer") -> dict:
    """当前派生输出的版本 / 状态 / 问题 / 逐格（同一 ``summary`` 载荷，只调用一次）。

    与 B4a ``GET prisma-metrics`` 同一判定与同一函数，因此导出的「实际版本」、
    图形计数与指标页显示永远同源；未冻结/数据已变 → ``snapshot_id`` 为
    ``None``（如实表示「当前派生」，不伪装成某份快照）。

    R1：``mode`` 透传（team 任务配 team 口径）；**只**捕获环境读不到的两类
    （``sqlite3.Error`` / ``OSError``）——标记失败不阻断导出，但编程错误必须
    以 500 暴露、不被吞成「无版本」。额外容忍「该任务未登记到本 runtime」
    这一既有直调用例的接缝（调用方只 patch ``_task_or_404``）：明细如实缺省。
    """
    from custom_backend import prisma_task_metrics as ptm

    # S3（R2）：降级缝 fail-closed——``review_status`` 取不到时给显式的
    # ``unknown``，让稿件/图形按草稿标注，而不是静默按「无标记」出数。
    empty = {"snapshot_id": None, "review_status": "unknown", "issues": [],
             "cells": None, "fields": None, "included_set_caliber": None,
             "report_ids": None, "study_ids": None}
    try:
        ctx = app.state.review_workflow.context(info.task_id, user)
    except HTTPException as exc:
        # 该任务在本 runtime 里不可解析（既有直调用例只 patch 了 _task_or_404、
        # 任务目录未注册到 runtime）。非 404 照常透出；404 时退到**只读兜底
        # ctx**（属主库 = 筛选员库）——这样仍能算出与接口同一份 cells/状态，
        # 不把可算的情形误标 unknown（S3 的 fail-closed 只留给真正读不到）。
        if exc.status_code != 404:
            raise
        logger.warning("状态探针退到只读兜底 ctx（runtime 未登记该任务）：%r", exc)
        # 该接缝只存在于「调用方绕过 runtime、直接 patch _task_or_404」的既有
        # 单测/直调里（生产上二者绑同一任务目录）；此处按旧口径出数并标 unknown
        # 草稿，而**生产降级**（sqlite/OS 读不到）走 fail-closed 占位。
        return {**empty, "legacy_fallback": True}
    try:
        payload = ptm.summary(ctx, mode, runtime=app.state.review_workflow)
    except HTTPException:
        raise
    except (sqlite3.Error, OSError) as exc:
        logger.warning("导出状态探针失败（%s: %s，如实置空）：%r",
                       type(exc).__name__, exc, exc)
        return empty
    return {"snapshot_id": payload.get("snapshot_id"),
            "review_status": payload.get("review_status"),
            "issues": list(payload.get("issues") or []),
            "cells": list(payload.get("cells") or []),
            "fields": payload.get("fields"),
            "included_set_caliber": payload.get("included_set_caliber"),
            "report_ids": payload.get("report_ids"),
            "study_ids": payload.get("study_ids")}


def _team_output_report_ids(state: dict) -> list[str]:
    """A team projection with unknown membership cannot be an empty set."""
    reports = state.get("report_ids")
    if not isinstance(reports, list):
        raise HTTPException(409, {
            "error_code": "team_included_set_unavailable",
            "message_key": "prisma_metrics.team_included_set_unavailable",
            "params": {"review_status": state.get("review_status")},
            "retryable": False,
            "message": "团队纳入报告集合尚未确定，请先完成团队筛选。"})
    return [str(key) for key in reports]


def _receipt_progress(info: tasks_mod.TaskInfo, db: Path, user: dict, *,
                      stage2: bool = False) -> tuple[dict, bool]:
    """写操作回执的进度（T1-F 小整改/D1-72）：归档键读得到 → 与 /progress
    同口径排除已归档报告（总数与已完成同时排除）；**读失败不 503**——写
    已经成功，回执必须如实报成功：按旧口径出快照，由调用方在进度块旁标注
    ``archive_state_unknown: true``（读成功不带该字段，旧客户端零影响）。
    返回 (progress, archive_state_unknown)。"""
    from coscreen import review_corrections as _corrections
    # 团队任务：回执进度与 /progress、工作队列同一资格口径（成员加入前已封存
    # 的报告同样计入总数）；按键通道不可用时沿用下方的成员库读数。
    from custom_backend.team_progress import queue_member_progress, screening_stage_block
    if db.parent == info.dir and db.name == f"{tasks_mod.slugify_screener(user['username'])}.db":
        _scoped = queue_member_progress(app.state.review_workflow, info, user, actor_db=db)
        if _scoped is not None:
            return screening_stage_block(_scoped["fulltext" if stage2 else "screen"]), False
    try:
        _archived = _archived_report_keys_for_view(info, db, user)
    except HTTPException:
        # D1-76：辅助已把属主库不可解析（OwnerUnavailableError 等）统一译成
        # 503；这里一律按「读失败」处理——写已成功，回执不得 503。
        return (get_stage2_progress(db) if stage2 else db_mod.get_progress(db)), True
    if stage2:
        # 全文未获取的报告与 /progress 同口径离开复筛的总数与已完成。
        try:
            return _stage2_progress_with_retrieval(info, db, user, _archived), False
        except HTTPException:
            return (get_stage2_progress(db, exclude_keys=_archived) if _archived
                    else get_stage2_progress(db)), True
    if not _archived:
        return db_mod.get_progress(db), False
    return _corrections.get_progress_excluding(db, _archived), False


def _collaboration_store(info: tasks_mod.TaskInfo) -> Path:
    path = collaboration_mod.shared_store_path(info.dir)
    if not is_within(path, info.dir):
        raise _bad("非法任务路径。", 400)
    return path


def _team_role_http(exc: collaboration_mod.TeamRoleGateError) -> HTTPException:
    """team 业务角色门的结构化映射（RoB/筛选开关同形：error_code+message_key+params）。"""
    return HTTPException(exc.status, {
        "error_code": exc.code, "message_key": exc.message_key,
        "params": exc.params, "details": str(exc), "message": str(exc)})


def _task_is_team(info: tasks_mod.TaskInfo) -> bool:
    """task_kind==team 的只读判定（角色门/投影用；不进 context 热路径）。

    team_latched 为 append-only——撤销全员的已 latch 团队仍是 team，不能用
    "当前还有 grant" 替代。永久损坏交全局处理器，锁超时/读失败 503。"""
    try:
        return app.state.review_workflow.is_team(info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "任务协作状态暂时无法确认，请稍后重试。") from exc


def _screening_allowed(info: tasks_mod.TaskInfo, user: dict) -> bool:
    """该成员当前是否可写初筛/复筛（裁决员「参与筛选」开关）。

    personal/legacy：属主、coder、legacy（无协作库）恒为 True（旧语义零变化）；
    team（2.1.6 FLOW II-A）：按单一有效业务角色——coder True、reconciler
    （含属主）按参与开关、未配置/双角色冲突 False（fail-closed）。
    异常口径对齐协作模块契约：永久损坏交全局处理器（desktop 409 修复指引 /
    server 503）、锁超时/读失败映射 503——绝不折叠成 403 或静默放行。
    """
    try:
        return collaboration_mod.screening_allowed(
            _collaboration_store(info), user["user_id"], task_id=info.task_id,
            team=_task_is_team(info))
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "筛选参与权状态暂时无法确认，请稍后重试。") from exc


def _appraisal_team_role_gate(info: tasks_mod.TaskInfo, user: dict) -> None:
    """评价写（PUT appraisal）的团队角色门（2.1.6 FLOW II-A，注入 appraisal_api）。

    评价是编码者业务写：team 任务须当前有效 coder（属主同规则——owner
    reconciler 不得凭管理身份写评价；未配置/冲突给 team.role.* 结构化
    409/403）。personal/legacy/未关联筛选的手工分析路径零变化（gate 直接
    返回）。非参与者 403 与既有任务可见性口径衔接。
    """
    if not _task_is_team(info):
        return
    try:
        if not collaboration_mod.authorize_team_action(
                _collaboration_store(info), user["user_id"], "coding:submit",
                task_id=info.task_id):
            raise HTTPException(403, "仅当前任务的编码者可以保存评价。")
    except collaboration_mod.TeamRoleGateError as exc:
        raise _team_role_http(exc) from exc


def _screening_gate(info: tasks_mod.TaskInfo, user: dict) -> None:
    """筛选写端点的资格门：team 缺角色/冲突给结构化 409，其余沿用布尔 403。"""
    if not _task_is_team(info):
        if not _screening_allowed(info, user):
            raise _screening_disabled_error()
        return
    try:
        permission = collaboration_mod.team_screening_permission(
            _collaboration_store(info), user_id=user["user_id"], task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "筛选参与权状态暂时无法确认，请稍后重试。") from exc
    if permission["allowed"]:
        return
    if permission["reason"] in ("unconfigured", "conflict"):
        detail = ("该成员的业务角色尚未配置，请先在成员管理中选择编码者或仲裁者。"
                  if permission["reason"] == "unconfigured" else
                  "该成员同时持有编码者与仲裁者授权，请先选择单一有效业务角色。")
        exc_class = (collaboration_mod.TeamRoleUnconfigured
                     if permission["reason"] == "unconfigured"
                     else collaboration_mod.TeamRoleConflict)
        raise _team_role_http(exc_class(
            detail, params={"participant": user["user_id"]}))
    raise _screening_disabled_error()


def _screening_allowed_for_read(info: tasks_mod.TaskInfo, user: dict) -> bool:
    """只读端点（progress）的软判定：无法确认时按「不限制」降级，绝不阻断读取。"""
    try:
        return _screening_allowed(info, user)
    except HTTPException:
        return True
    except collaboration_mod.OwnerUnavailableError:
        return True


def _collaboration_owner_store(
    task_id: str, user: dict, *, desktop_team_ok: bool = False,
) -> tuple[tasks_mod.TaskInfo, Path]:
    """协作管理入口的属主闸门；返回 (规范任务信息, 协作库路径)。

    U4-P4：协作管理（邀请/授权/撤销/列表）整体仅服务器模式开放——门禁
    收口在本助手内，覆盖按用户名与按 user_id 的全部入口。
    fix-r1 R7：``desktop_team_ok=True`` 的调用方（业务角色 GET/PUT、reconciler
    参与开关）在 desktop 模式对**已确认 team** 的任务放行进入属主校验——
    desktop 存量 team 必须可达角色配置；属主/身份检查（非属主 403、legacy
    409）全部保留，其余协作管理端点维持 server-only 404（不笼统放开），
    desktop 逐条 session 另属后续批次。
    R6-C3/#35：调用方一律以返回的 info.task_id 作为 grant/revoke/list 的
    task_id（尾点别名与规范 id 同任务同键，修复前别名路径 500/折叠 legacy）。
    """
    if not _server_mode():
        if not desktop_team_ok:
            raise HTTPException(404, "团队协作仅在服务器模式下开放。")
        info = _task_or_404(task_id)
        if not _task_is_team(info):
            # 仅放开已确认 team 的角色/参与配置管理；personal/legacy/非 team
            # 的 desktop 任务维持 404（与协作管理整体口径一致）。
            raise HTTPException(404, "团队协作仅在服务器模式下开放。")
        return _collaboration_owner_store_checked(info, user)
    info = _task_or_404(task_id)
    return _collaboration_owner_store_checked(info, user)


def _collaboration_owner_store_checked(
    info: tasks_mod.TaskInfo, user: dict,
) -> tuple[tasks_mod.TaskInfo, Path]:
    """_collaboration_owner_store 的属主校验段（任务已解析；fix-r1 拆分，
    行为与原内联段逐行一致）。"""
    path = _collaboration_store(info)
    try:
        owner = collaboration_mod.get_owner(path, task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise  # 全局处理器：desktop 409 修复指引 / server 503 fail-closed
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "任务属主状态暂时无法确认，请稍后重试。") from exc
    if owner is None:
        raise _legacy_owner_migration_error()
    if owner["owner_user_id"] != user["user_id"]:
        raise HTTPException(403, "Only the task owner can manage collaborators.")
    return info, path


def _probable_task_participant(info: tasks_mod.TaskInfo, user: dict) -> bool:
    """协作库不可读（损坏）或无属主记录时的参与证据判定（r6 #30/#31）。

    协作库读不出属主/角色时无法核验身份，以任务侧留存的两类证据代替：
    task.json 登记的筛选员名单含该用户（创建任务/邀请成员都会登记），或
    任务目录内存在其 ``{slug}.db`` 个人库（成员访问过工作队列即生成）。
    仅用于损坏库可见性/修库/属主重新登记的闸门，不构成正常路径的权限判定。"""
    if user["username"] in info.screeners:
        return True
    slug_db = info.dir / f"{tasks_mod.slugify_screener(user['username'])}.db"
    return is_within(slug_db, info.dir) and slug_db.is_file()


def _task_visible_to(info: tasks_mod.TaskInfo, user: dict, *, for_listing: bool = False) -> bool:
    """任务对当前用户是否可见：属主/协作者可见，legacy 无属主任务保持可见。

    desktop 模式下 legacy 任务维持历史可见性（单机安装的向后兼容，有意
    保留并在 task_collaboration 模块披露）；server 模式下不可见——任务列表
    除外：参加过它的人在那里看到一张「待找回」卡片（:func:`_listing_visibility`）。
    属主解析失败（OwnerUnavailableError）向上抛出：单任务请求映射 503
    重试语义，任务列表由调用方按不可见降级。
    """
    if for_listing:
        return _listing_visibility(info, user)[0]
    try:
        path = _collaboration_store(info)
    except HTTPException:
        return False
    owner = collaboration_mod.get_owner(path, task_id=info.task_id)
    participation = None
    if owner is not None:
        participation = (owner["owner_user_id"] == user["user_id"]
                         or collaboration_mod.is_participant(path, user["user_id"],
                                                             task_id=info.task_id))
    return not _server_mode() if participation is None else participation


def _listing_visibility(info: tasks_mod.TaskInfo, user: dict) -> tuple[bool, str | None]:
    """任务列表里这一行给不给这个人看，以及它是不是「待找回」卡片。

    没有属主记录（或协作库还没建）的任务在服务器上本来谁也看不到。创建于团队
    功能上线之前的老任务就这样找不回来，重新登记负责人的入口也就点不到。所以
    参加过它的人（:func:`_probable_task_participant`）在列表里看到一张「待找回」
    卡片（第二项是 ``"owner_missing"``），卡片上只有「重新登记负责人」；任务本身
    照旧打不开（单任务请求的可见性不变），登记了负责人才恢复。其余人照旧看不到。
    任务目录里的协作库是别的任务的（手工拷贝、恢复来的）时不发卡片：这种库在本任务
    里登记不成负责人，不发一张点了也不成的卡片。
    """
    try:
        path = _collaboration_store(info)
    except HTTPException:
        return False, None
    participation = collaboration_mod.read_task_participation(
        path, user["user_id"], task_id=info.task_id)
    if participation is not None:
        return participation, None
    if not _server_mode():
        return True, None
    if collaboration_mod.store_bound_to_another_task(path, task_id=info.task_id):
        return False, None
    if _probable_task_participant(info, user):
        return True, "owner_missing"
    return False, None


def _require_task_owner(task_id: str, user: dict) -> tasks_mod.TaskInfo:
    """任务改名/描述/归档/删除的属主闸门。

    已登记属主的任务仅属主可改（非属主 403）。legacy 任务（创建于协作库
    机制之前、迁移路径未定）按模式区分（U4-P6）：server 模式 fail-closed
    ——与列表隐藏、协作管理 409 同口径，提示走属主迁移流程；desktop 模式
    维持既有可管理性（单机向后兼容，见 task_collaboration 模块披露）。
    属主解析失败（OwnerUnavailableError）映射 503，不折叠成 legacy；协作库
    **永久损坏**（CollaborationStoreCorruptError）交全局处理器（desktop 409
    修复指引 / server 503，R6-C4/#30）。
    """
    info = _task_or_404(task_id)
    try:
        owner = collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "任务属主状态暂时无法确认，请稍后重试。") from exc
    if owner is None:
        if _server_mode():
            raise _legacy_owner_migration_error()
        return info
    if owner["owner_user_id"] != user["user_id"]:
        raise HTTPException(403, "Only the task owner can modify or delete this task.")
    return info


def _run_coding_freeze(info: tasks_mod.TaskInfo, user: dict,
                       freeze_id: int | None) -> dict | None:
    if freeze_id is None:
        return None
    from coscreen.coding_consensus import get_freeze
    if type(freeze_id) is not int or freeze_id <= 0:
        raise _bad("Invalid coding freeze ID.")
    store = _collaboration_store(info)
    # 2.1.6 FLOW II-A：team 按有效角色（consensus:read→reconciler）；冻结
    # 引用是共识定稿提交路径的组成部分（写路径），不套 R-1 管理读例外。
    if _task_is_team(info):
        try:
            if not collaboration_mod.authorize_team_action(
                    store, user["user_id"], "consensus:read", task_id=info.task_id):
                raise HTTPException(403, "Task coding access denied.")
        except collaboration_mod.TeamRoleGateError as exc:
            raise _team_role_http(exc) from exc
    elif not collaboration_mod.authorize_action(
            store, user["user_id"], "consensus:read", task_id=info.task_id):
        raise HTTPException(403, "Task coding access denied.")
    freeze = get_freeze(store, freeze_id)
    if freeze is None:
        raise _bad("Coding freeze not found.", 404)
    return {key: freeze[key] for key in ("id", "name", "version", "content_sha256")}


def _repair_legacy_team_registration(info, user) -> dict | None:
    from custom_backend.team_screening_write import prepare_legacy_team_registration
    from custom_backend.team_source_lifecycle import verify_repaired_team_protocol

    try:
        prepared = prepare_legacy_team_registration(app.state.review_workflow, info, user)
        if (prepared is not None and not prepared["unverified_participants"]
                and not prepared["unconfigured_participants"]
                and not prepared["unverified_screeners"]):
            verified = verify_repaired_team_protocol(app.state.review_workflow, info, user)
            prepared["coverage_state"] = verified["coverage_state"]
        return prepared
    except HTTPException:
        raise
    except (RuntimeError, OSError, sqlite3.DatabaseError) as exc:
        raise _team_management_http_error(exc) from exc


@app.post("/api/tasks/{task_id}/collaboration/repair")
def collaboration_repair_store(task_id: str, user: dict = Depends(require_user),
                               legacy_registration: bool = False) -> dict:
    """受支持的修库动作（R6-C4/#30）：把**永久损坏**的 collaboration.db 原地
    改名隔离（collaboration.db.corrupt-{时间戳}，备份保留、不删除任何数据），
    任务随即可按 legacy 口径继续管理——desktop 模式立即可见可管理；server
    模式可再经 rebind 端点由历史参与者重新登记属主。

    授权：协作库不可读时无法核验属主/角色，以参与证据代替
    （_probable_task_participant：task.json 筛选员登记或任务目录内个人库）。
    未登记的旧团队由负责人原地修复协议登记。legacy_registration=true 只允许该动作。"""
    if legacy_registration:
        info, _ = _collaboration_owner_store(task_id, user, desktop_team_ok=True)
        if _task_is_team(info) and (prepared := _repair_legacy_team_registration(info, user)) is not None:
            return prepared
        raise HTTPException(409, "此任务无待维修的旧团队登记。")
    info = _task_or_404(task_id)
    store = _collaboration_store(info)
    corrupt = False
    try:
        owner = collaboration_mod.get_owner(store, task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        corrupt = True
    except collaboration_mod.OwnerUnavailableError:
        raise  # 全局处理器：503 重试语义（锁/暂时读失败）
    if not corrupt:
        if owner is not None and _task_is_team(info):
            prepared = _repair_legacy_team_registration(info, user)
            if prepared is not None:
                return prepared
        raise HTTPException(409, "协作权限库未损坏（或任务未启用协作），无需修复。")
    if not _probable_task_participant(info, user):
        raise HTTPException(403, "仅任务参与者可执行协作库修复。")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = store.with_name(f"{store.name}.corrupt-{stamp}")
    suffix = 1
    while backup.exists():
        backup = store.with_name(f"{store.name}.corrupt-{stamp}-{suffix}")
        suffix += 1
    try:
        store.rename(backup)
    except OSError as exc:
        raise HTTPException(
            409, f"协作库隔离失败（文件可能被占用），请关闭占用该文件的窗口后重试：{exc}") from exc
    logger.warning("Corrupt collaboration store quarantined: task=%s actor=%s backup=%s",
                   info.task_id, user["user_id"], backup.name)
    return {"repaired": True, "task_id": info.task_id, "backup": backup.name}


class CollaborationRebindIn(BaseModel):
    confirm: bool = False


@app.post("/api/tasks/{task_id}/collaboration/rebind")
def collaboration_rebind_owner(task_id: str, body: CollaborationRebindIn,
                               user: dict = Depends(require_user)) -> dict:
    """属主修复入口（R6-C2/#31）：legacy（无属主记录）任务由历史参与者重新
    登记协作属主，恢复 server 模式下的管理权（改名/归档/删除/协作管理）。

    授权口径：协作库无属主记录时无法核验历史属主，以参与证据代替
    （_probable_task_participant）；能在服务器上通过该闸门的即该任务的历史
    参与者（创建者恒在 task.json screeners 登记内）。desktop 模式 legacy 任务
    本就可管理，不开放（404，与协作管理端点同口径）。已有属主/重复认领 409；
    撞保留名的账号不得成为属主（其个人库路径与协作库同文件，#29 同根）。"""
    if not _server_mode():
        raise HTTPException(404, "团队协作仅在服务器模式下开放。")
    info = _task_or_404(task_id)
    store = _collaboration_store(info)
    if auth.reserved_screener_collision(user["username"]):
        # 撞保留名账号的个人库路径与协作库同文件，不得成为属主（r6 #29 同根）。
        raise HTTPException(409, {"error_code": "collaboration_reserved_name",
                                  "message_key": "coding.collaboration_reserved_name", "params": {},
                                  "details": "Username collides with the reserved collaboration database filename",
                                  "message": COLLABORATION_RESERVED_NAME_MESSAGE})
    try:
        owner = collaboration_mod.get_owner(store, task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError as exc:
        raise HTTPException(
            409, {"error_code": "collaboration_store_corrupt",
                  "message_key": "coding.collaboration_store_corrupt", "params": {},
                  "details": "Task collaboration store is unreadable; repair it first "
                             "(POST /api/tasks/{task_id}/collaboration/repair)",
                  "message": COLLABORATION_STORE_CORRUPT_MESSAGE}) from exc
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "任务属主状态暂时无法确认，请稍后重试。") from exc
    if owner is not None:
        raise HTTPException(409, "任务已登记协作属主，无需重新登记；如需变更属主请联系当前属主操作。")
    if not _probable_task_participant(info, user):
        raise HTTPException(403, "仅任务参与者可重新登记属主。")
    if not body.confirm:
        raise HTTPException(400, "请显式确认（confirm=true）后重新登记属主。")
    with app.state.review_workflow.lock(info.task_id):
        try:
            registered = collaboration_mod.initialize_task_store(
                info.dir, task_id=info.task_id, owner_user_id=user["user_id"],
                owner_username=user["username"])
        except ValueError as exc:
            # 库里已经有属主行：两个人同时点、别人先登记成了；或者这个库是从别的任务
            # 拷贝来的（属主行是别的任务的）——后一种在本任务里登记不成，要说清楚。
            if collaboration_mod.store_bound_to_another_task(store, task_id=info.task_id):
                raise HTTPException(
                    409, "这个任务的协作库登记在别的任务名下，没法在这里登记负责人，需要管理员修复数据。"
                    ) from exc
            raise HTTPException(
                409, "任务已登记协作属主，无需重新登记；如需变更属主请联系当前属主操作。") from exc
        tasks_mod.register_screener(info.task_id, user["username"], DATA_DIR)
        # 重建协作库后既有任务的历史仍待核实。以旧库流程登记可核实来源；
        # 登记暂不可用时保留已恢复的管理权。
        try:
            from custom_backend.team_screening_write import prepare_legacy_team_registration

            prepare_legacy_team_registration(app.state.review_workflow, info, user)
        except Exception as exc:  # noqa: BLE001 - 登记失败不撤销已成立 rebind
            logger.warning("rebind team protocol registration deferred: "
                           "task=%s actor=%s: %s", info.task_id,
                           user["user_id"], exc)
    logger.warning("Legacy task ownership rebound: task=%s actor=%s username=%s",
                   info.task_id, user["user_id"], user["username"])
    # r6 第二轮复查（属主转移可见性）：认领闸门只能区分"历史参与者"，无法区分
    # 原属主与任一经邀请成员——文件级故障后一次 rebind 即可易主。除服务端审计
    # 日志外，向任务名单内的每个账号广播可见事件，使易主对同任务参与者可观察。
    for username in list(info.screeners):
        account = auth.get_user(username)
        if account is not None:
            BUS.publish(account["id"], {"type": "task-ownership-changed",
                                        "task_id": info.task_id,
                                        "task_name": info.display_name,
                                        "new_owner_username": user["username"]})
    return {"task_id": info.task_id, "owner": registered}


# Keep these names available from the application for existing callers.
from custom_backend.team_http_errors import (
    COLLABORATION_RESERVED_NAME_MESSAGE,
    SCREENER_LIBRARY_UNAVAILABLE_MESSAGE,
    screener_library_busy_http,
)
from custom_backend import library_unreadable


#: 裁决员「参与筛选」开关关闭时的 403 引导文案（team.screening_not_enabled）。
#: 形状对齐 coding.collaborator_not_found 先例；十语言词条已注册
#: interface_locale.js，前端 errOf 按 message_key 渲染。
SCREENING_NOT_ENABLED_MESSAGE = (
    "你尚未获得参与本任务筛选的权限，请联系任务负责人开启「允许参与筛选」后再试。")


def _coding_evidence_read(fn, *args, **kwargs):
    """S2 调用点收口：coding_evidence 公共入口 → typed 503（I+L 同款）。

    勘察结论（REPORT §2.8）：19 站逐个包收益低——公共入口统一出
    ``coding_evidence.StorageUnavailable``（DatabaseError 子类，既有捕获面
    零漂移），API 侧只在**无局部 sqlite 感知 try** 的调用点包这一层。
    ``ProgrammingError`` 是调用写法缺陷（先例 tables_api 复审 #05、
    screening_arbitration:498），原样上抛；``IntegrityError`` 是确定性
    业务冲突（调用方既有 400/409 映射），同样原样上抛——两者都不伪装成
    "库暂时不可用"。``OSError`` 与 DatabaseError 同口径（G/I 线）。
    """
    try:
        return fn(*args, **kwargs)
    except (sqlite3.ProgrammingError, sqlite3.IntegrityError):
        raise
    except OSError as exc:
        raise screener_library_busy_http() from exc
    except sqlite3.DatabaseError as exc:
        raise screener_library_busy_http() from exc


def _screening_disabled_error() -> HTTPException:
    """结构化 403（error_code + message_key），与 coding.collaborator_not_found 同形。"""
    return HTTPException(403, {
        "error_code": "screening_not_enabled",
        "message_key": "team.screening_not_enabled",
        "params": {},
        "details": "Screening participation is not enabled for this member",
        "message": SCREENING_NOT_ENABLED_MESSAGE,
    })


def _reject_reserved_screener_collision(target: dict) -> None:
    """邀请/授权目标账号的保留名校验（存量账号同口径，U4-P2 复审 #29/#34）。"""
    if auth.reserved_screener_collision(target["username"]):
        raise HTTPException(409, {"error_code": "collaboration_reserved_name",
                                  "message_key": "coding.collaboration_reserved_name", "params": {},
                                  "details": "Username collides with the reserved collaboration database filename",
                                  "message": COLLABORATION_RESERVED_NAME_MESSAGE})


# ---------------------------------------------------------------------------
# P18（C12 作者侧）：管理端点统一管理协调器接线
# ---------------------------------------------------------------------------

#: 四入口词 → P14 ``run_team_management`` action 参数的归并映射表（P14 遗留 b
#: 的 P18 落地）：invite 归并到 add（授权即进名册）；screening-toggle
#: 归并到 toggle；revoke 归并到 remove；business-role 归并到 business_role。
#: 本表是入口词归并的唯一权威——各端点不得各自硬编码 action 字符串。
TEAM_MANAGEMENT_ACTION_ALIASES = {
    "invite": "add",
    "screening-toggle": "toggle",
    "toggle": "toggle",
    "revoke": "remove",
    "business-role": "business_role",
    "business_role": "business_role",
}


def _team_management_action(entry_word: str) -> str:
    """四入口词归并查表（P14 遗留 b）；未知入口词显式拒绝（不静默猜测）。"""
    action = TEAM_MANAGEMENT_ACTION_ALIASES.get(entry_word)
    if action is None:
        raise ValueError(f"unknown team management entry word: {entry_word!r}")
    return action


def _team_management_http_error(exc: Exception) -> HTTPException:
    """P14 协调器/窗口 typed 异常 → 结构化 HTTP（P1 换接统一映射）。

    修复前：``TeamManagementError`` 除 not_owner/invalid_* 外一律 503 裸字符串
    （``retirement_source_unavailable`` 等确定性永久条件被说成"暂时不可用"，
    且无 ``error_code``/``recovery``），receipts/F1/registry 族落 catch-all
    503 并裸泄异常串。P1（survey §5.2）换接
    ``custom_backend.team_http_errors``：确定性族=409 不可重试 + ``error_code``
    + recovery 键（R5 落点），暂时族=503 typed。

    修轮（复审备注 a，P15-D1 口径统一）：``connection_contract`` 是借用合同
    违约＝编程错误，与 arbitration 适配器一致**原样上抛**（本函数返回 None 时
    由调用方 ``_run_team_management_entry`` 顶层 ``raise`` 交全局 fail-closed），
    不再伪装成可重试 503 业务态。判定复用 ``typed_team_http`` 的 reason 口径，
    不重复实现词表。
    """
    from custom_backend.team_http_errors import (
        CONTRACT_OF_BREACH_REASON,
        typed_team_http,
    )

    if isinstance(exc, HTTPException):
        return exc
    if getattr(exc, "reason", None) == CONTRACT_OF_BREACH_REASON:
        raise exc  # 编程违约：不伪装业务错误（P15-D1 口径，两适配器统一）
    mapped = typed_team_http(exc)
    if mapped is not None:
        return mapped
    from custom_backend.team_screening_write import TeamFlowUnavailableError
    if isinstance(exc, TeamFlowUnavailableError):
        return HTTPException(503, {
            "error_code": getattr(exc, "code", "team.flow.unavailable"),
            "message_key": getattr(exc, "message_key",
                                   "team.flow.unavailable"),
            "params": getattr(exc, "params", {}),
            "details": str(exc), "message": str(exc),
        })
    if isinstance(exc, ValueError) and str(exc).startswith(
            "target user is not a current task participant"):
        # 确定性客户端错误（task_collaboration.py:1663 字面，P15-D1 同款字面
        # 匹配先例）：给非参与者配角色=永久性请求违约，400 非可重试（R5 口径），
        # 不得落"稍后再试"兜底。
        return HTTPException(400, {
            "error_code": "business_role_target_not_participant",
            "message_key": "team.business_role_target_not_participant",
            "params": {}, "details": str(exc),
            "message": "目标用户不是当前任务成员，业务角色选项不能授予成员资格。",
            "retryable": False,
        })
    return HTTPException(503, {
        "error_code": "team_management_unavailable",
        "message_key": "team.management_unavailable",
        "params": {}, "details": str(exc),
        "message": "团队管理操作暂时不可用，请稍后重试。",
        "retryable": True,
    })


def _run_team_management_entry(entry_word: str, info, user, *, target_user_id: int,
                               payload: dict | None,
                               x_request_id: str | None = None) -> dict:
    """四管理端点的统一协调器入口（P18 需求 1）。

    - 入口词经 :data:`TEAM_MANAGEMENT_ACTION_ALIASES` 归并（遗留 b）；
    - ``workflow_runtime`` 显式注入（``app.state.review_workflow``，P17 遗留 c
      的协调器侧）：不依赖被调方惰性解析；
    - 请求指纹（X-Request-Id 或服务端 uuid4 + canonical JSON sha256）与成员
      写同约定（C09 回执幂等/冲突）；
    - 返回信封 ``membership_committed`` 只反映 collab 单目标事务的提交事实
      （角色与 F1/F2/revision/receipt 同一 collab commit）；外部副作用（账号/
      源准备）不进入该承诺——角色失败时 ``membership_committed is False``，
      绝不声称先前账号创建也被回滚（不伪跨库原子）。
    """
    # 包 A（方案 A）：属主管理写入口的锁外自动准备（幂等；非属主不可达——
    # 管理端点仅属主可写。被邀**目标**库仍由各入口的 _prepare_invited_member_
    # storage 负责，此处只补属主自身这一缺口）。协调器写窗在其内部——锁外。
    _ensure_owner_team_storage(info, user)
    from custom_backend import team_source_lifecycle as team_lifecycle
    action = _team_management_action(entry_word)
    payload_id, payload_sha = member_request_fingerprint(
        x_request_id, {"task_id": info.task_id, "route": "team-management",
                       "entry": entry_word, "target_user_id": target_user_id,
                       "payload": dict(payload or {})})
    try:
        outcome = team_lifecycle.run_team_management(
            app.state.review_workflow,  # workflow_runtime 显式注入（遗留 c）
            info, user, action=action, target_user_id=target_user_id,
            payload=payload, request_id=payload_id, request_sha256=payload_sha)
    except Exception as exc:  # noqa: BLE001 - typed 映射；未知类型如实 503
        if isinstance(exc, collaboration_mod.CollaborationStoreCorruptError):
            raise
        if isinstance(exc, HTTPException):
            # S-1（修轮）：P10 窗口自身的结构化 409（write_plan_drift/
            # catalog_sync_stale 等）与 403/400 原样透传——绝不改铸 503。
            # drift 家族统一按 P15/P17 惯例回 409 task_mode_changed 信封
            # （保留原 code 供诊断）。
            if exc.status_code == 409 and isinstance(exc.detail, dict) \
                    and exc.detail.get("code") in (
                        "write_plan_drift", "catalog_sync_stale"):
                raise HTTPException(409, {
                    "code": "task_mode_changed",
                    "message_key": "team.flow.task_mode_changed",
                    "params": {},
                    "details": str(exc.detail.get("code")),
                }) from exc
            raise
        http_error = _team_management_http_error(exc)
        if http_error.status_code >= 500:
            # 角色提交失败（拒绝/不可用）：503 家族一律携带部分真相信封——
            # ``membership_committed is False``，且绝不声称先前账号创建被回滚
            # （外部副作用不进入角色原子性承诺）。
            base = (http_error.detail
                    if isinstance(http_error.detail, dict) else {})
            raise HTTPException(503, {
                "error_code": "team_management_uncommitted",
                "message_key": "team.management_uncommitted",
                "params": {},
                "details": str(exc),
                "message": "角色提交未完成；已完成的准备不会被回滚。",
                **base,
                **_management_partial_truth_body(
                    {"request_id": payload_id, "entry": entry_word,
                     "action": action}, None),
            }) from exc
        raise http_error from exc
    return {
        "entry": entry_word,
        "action": action,
        "request_id": payload_id,
        "membership_committed": outcome.get("outcome") == "committed",
        "idempotent": bool(outcome.get("idempotent", False)),
        "outcome": outcome,
    }


def _management_partial_truth_body(envelope: dict, prepare: dict | None) -> dict:
    """角色提交失败时的部分真相信封（P18 断言锚）：外部副作用不进入角色
    原子性承诺——``membership_committed is False``，且账号/库准备事实按实际
    观察上报（先前已创建的账号/库不会被声称「已回滚」）。"""
    body = {
        "membership_committed": False,
        "role_committed": False,
        "request_id": envelope.get("request_id"),
        "entry": envelope.get("entry"),
        "action": envelope.get("action"),
    }
    if prepare is not None:
        body["account_created"] = prepare.get("account_created", False)
        body["library_prepared"] = prepare.get("library_prepared", False)
    return body


def _member_source_registration(info, user, target: dict,
                                prepare: dict | None = None,
                                coordinator: dict | None = None) -> dict:
    """R7：入场响应统一携带 ``source_registration``（P18/legacy 两分支同形）。

    优先使用协调器 ``add`` 分支已给出的登记事实（``coordinator``）；否则尝试
    P2 固定签名 ``ensure_member_source_registered(runtime, info, user,
    target_uid)``（幂等）；P2 未就绪（ImportError/AttributeError）时降级为
    本地事实视图（依 ``prepare`` 结果）。**统一形状**：``status`` ∈
    ``{"active", "pending"}``（P2 的 ``unavailable`` 归一化为 ``pending`` +
    ``issue``），``active`` 时携带 ``registration_id/generation/
    source_library_id``。

    本助手**绝不抛**：任何解析/调用异常只在响应中如实呈现（不阻断已提交的
    角色与准备事实）。``source_registration`` 是新增字段（R7 裁定 (a)），
    不破坏旧客户端。
    """

    def _normalize(result: dict) -> dict:
        if result.get("status") == "unavailable":
            return {"status": "pending",
                    "issue": result.get("issue", "registration_unavailable")}
        return result

    if isinstance(coordinator, dict) and coordinator.get("status"):
        return _normalize(dict(coordinator))
    target_uid = target.get("id")
    try:
        from custom_backend import team_source_lifecycle as team_lifecycle
        ensure_registered = getattr(
            team_lifecycle, "ensure_member_source_registered", None)
        if ensure_registered is not None:
            result = ensure_registered(
                app.state.review_workflow, info, dict(user), target_uid)
            if isinstance(result, dict):
                return _normalize(result)
            return {"status": "pending",
                    "issue": "source_registration_invalid_result"}
    except (ImportError, AttributeError) as exc:
        fallback_issue = f"hook_unavailable:{type(exc).__name__}"
    except Exception as exc:  # noqa: BLE001 - 登记失败不阻断入场响应
        logger.warning("member source registration failed (non-blocking): "
                       "task=%s member=%s: %s", info.task_id,
                       target.get("username"), exc)
        return {"status": "pending",
                "issue": f"source_registration_failed:{type(exc).__name__}"}
    else:  # pragma: no cover - getattr 命中时上方必已 return
        fallback_issue = "hook_unavailable"
    # P2 未就绪：本地事实视图（与 P18 分支同形 status/issue 键；绝不自造 active）
    if prepare is None:
        return {"status": "pending", "issue": "member_library_unprepared",
                "fallback": fallback_issue}
    if not prepare.get("library_prepared"):
        return {"status": "pending",
                "issue": "member_library_prepare_failed",
                "prepare_error": prepare.get("prepare_error"),
                "fallback": fallback_issue}
    return {"status": "pending",
            "issue": "source_registration_not_attempted",
            "fallback": fallback_issue}


def _prepare_invited_member_storage(info, target: dict) -> dict:
    """P18 成员准备期（invite/grant 角色提交后、锁外；P17 遗留 c）。

    显式注入宿主解析器并调用 appraisal 的 prepare 入口
    （``prepare_appraisal_storage_for``，appraisal_api=688140ba），再经 P14
    ``prepare_team_protocol_storage`` 在成员个人库准备 F1/receipts schema。
    全部准备为幂等显式步骤：任何失败只如实置 ``library_prepared=False`` 并
    记录 ``prepare_error``——不回滚已提交的角色（collab commit 独立完成），
    也不假装跨库原子。业务请求（成员写）不经此处、不顺手 prepare。
    """
    from custom_backend import team_source_lifecycle as team_lifecycle
    from custom_backend.appraisal_api import prepare_appraisal_storage_for
    slug = tasks_mod.slugify_screener(target["username"])
    member_db = info.dir / f"{slug}.db"
    existed_before = member_db.exists()
    library_prepared = False
    prepare_error = None
    try:
        # P17 遗留 c：appraisal prepare 入口显式调用（宿主 screener_db 注入）。
        prepare_appraisal_storage_for(info, target["username"], _screener_db)
        team_lifecycle.prepare_team_protocol_storage(
            collab_path=_collaboration_store(info), source_paths=(member_db,))
        if runtime_switches.INVITED_MEMBER_WORKFLOW and not existed_before:
            from coscreen import binary_reset, coding_evidence, review_workflow

            # 邀请建立的空库立即完成成员的首次准备。服务重启后就认不出它是
            # 新库了。已有库和替换过的文件仍留给常规的升级、备份流程。
            if review_workflow.is_fresh_database(member_db):
                review_workflow.migrate(member_db)
                binary_reset.migrate(member_db, task_id=info.task_id, actor_id=target["id"])
                coding_evidence.ensure_fields(member_db)
        library_prepared = True
    except Exception as exc:  # noqa: BLE001 - 准备失败不回滚角色、不阻断响应
        logger.warning("member storage prepare failed: task=%s member=%s: %s",
                       info.task_id, target["username"], exc)
        prepare_error = f"{type(exc).__name__}: {exc}"
    return {
        "account_created": (not existed_before) and member_db.exists(),
        "library_prepared": library_prepared,
        "prepare_error": prepare_error,
    }


#: 包 A（用户裁定方案 A，2026-11-20；复审 D1 增补）：属主自动准备的 schema
#: 清单。属主成员库（F1+receipts+appraisal，5 表）与协作库 F2 registry+
#: F1+receipts（6 表）——与 _prepare_invited_member_storage 两步准备实际安装
#: 的表集一致；另含协作库业务角色两表（collaboration_business_role/_events，
#: initialize_task_store 的 _SCHEMA 不含、team 协调器借用写者
#: （_management_conn require_business 预检）要求**已存在且不建表**——
#: set_business_role 仅非借用分支自 ensure，全新 collab 缺表即 503 不随重试
#: 收敛（复审 D1 证伪「set_business_role 自 ensure 兜底」旧判断），故由
#: 准备层经 task_collaboration 自身 ensure 路径幂等补齐，零手写 DDL。
_OWNER_MEMBER_TEAM_TABLES = (
    "team_flow_receipts", "team_flow_receipts_meta",
    "team_terminal_seals", "team_terminal_facts_meta", "appraisal_records")
_OWNER_COLLAB_TEAM_TABLES = (
    "team_task_protocol", "team_source_registry",
    "team_flow_receipts", "team_flow_receipts_meta",
    "team_terminal_seals", "team_terminal_facts_meta",
    "collaboration_business_role", "collaboration_business_role_events")


def _sqlite_tables_present(path) -> set:
    """只读列出库中表名（sqlite_master 纯读；文件缺失返回空集）。

    包 main503-r2（词条口径统一，结构不改）：本函数不设站内 try——唯一调用方
    ``_owner_team_storage_missing`` 向上经 ``_ensure_owner_team_storage`` 的
    ``except (sqlite3.Error, OSError)``（DatabaseError ⊂ Error）映射为既有
    typed 503（``team_owner_storage_unprepared``），details 如实携带异常族；
    站内再加捕获只会改变错误对象/诊断链，不改变用户可见词条，故保持原状。
    """
    import sqlite3 as _sqlite3
    if not path.is_file():
        return set()
    conn = _sqlite3.connect(str(path), timeout=5)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    finally:
        conn.close()
    return {row[0] for row in rows}


def _owner_team_storage_missing(info, owner_username: str) -> list[str]:
    """属主成员库/协作库缺哪些团队 schema 表（空列表=已备齐）。

    只读检查（两个短连接的 sqlite_master 查询）；既不建表也不取任何任务锁。
    """
    slug = tasks_mod.slugify_screener(owner_username)
    owner_db = info.dir / f"{slug}.db"
    missing: list[str] = []
    for path, expected in ((owner_db, _OWNER_MEMBER_TEAM_TABLES),
                           (_collaboration_store(info), _OWNER_COLLAB_TEAM_TABLES)):
        missing.extend(sorted(set(expected) - _sqlite_tables_present(path)))
    return missing


def _ensure_owner_team_storage(info, user) -> bool:
    """包 A（用户裁定方案 A）：属主首次团队操作的自动准备（幂等、锁外）。

    实证缺口（2026-11-20 目检）：桌面模式创建的任务切服务器模式后，属主本人
    的成员库不经任何入口获得团队准备——invite/grant 只准备**被邀成员**库
    （``_prepare_invited_member_storage``），属主自身无触发点；属主首次团队
    操作两次 503（business_role 表缺 + 五张团队表缺，离线手工补齐已验证修法
    有效）。本函数即修法的产品化：actor 为该任务属主且其库缺团队 schema 时，
    执行与邀请流程同款的两步准备——appraisal ensure（宿主 ``_screener_db``
    注入）+ P14 ``prepare_team_protocol_storage``（collab 幂等复装 + 属主
    成员库 F1/receipts）。

    契约：
    - **幂等**：schema 备齐时零 DDL 直接跳过（已有表不重复迁移）；
    - **锁外显式步骤**（P18 位形）：必须在任务锁/写窗**外**调用——本函数
      不自取任何锁，DDL 由各 prepare 自持短连接完成；
    - **非属主 no-op**：成员写保持「不经此、不顺手 prepare」既有口径；
    - **失败如实 typed 503**（``team_owner_storage_unprepared``）：不吞、
      不降级、不回滚已装 schema（prepare 自身幂等，重试安全）；就绪检查
      读失败同样 typed 503（复审 D2：不逃逸为全局 500）。

    复审 D1 增补：除与邀请流程同款的两步（appraisal ensure + P14
    ``prepare_team_protocol_storage``）外，另经 task_collaboration 自身
    ensure 路径（``_write`` BEGIN IMMEDIATE 事务内 ``_ensure_business_role_
    schema``）在协作库幂等补齐业务角色两表——team 协调器借用写者预检要求
    表已存在且不建表，全新 collab 缺表时 PUT business-role 即 503 不随重试
    收敛（基线 create/invite 准备路径不含该两表，记遗留，见包报告）。
    """
    try:
        owner = collaboration_mod.get_owner(
            _collaboration_store(info), task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise  # 全局处理器（desktop 409 修复指引 / server 503 fail-closed）
    except collaboration_mod.OwnerUnavailableError:
        return False  # 协作库暂不可读：不在此新增失败面，后续入口自行处理
    if owner is None or owner.get("owner_user_id") != user["user_id"]:
        return False  # 非属主 / legacy 无属主绑定：no-op
    owner_username = owner.get("owner_username")
    if not isinstance(owner_username, str) or not owner_username:
        return False  # 属主名缺失交由既有 roster 口径处理，不在此报错
    try:
        missing = _owner_team_storage_missing(info, owner_username)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except (sqlite3.Error, OSError) as exc:
        # 复审 D2：就绪检查的只读查询异常 → typed 503（不逃逸全局 500）。
        logger.warning("owner storage readiness check failed: task=%s owner=%s: %s",
                       info.task_id, owner_username, exc)
        raise HTTPException(503, {
            "error_code": "team_owner_storage_unprepared",
            "message_key": "team.owner_storage_unprepared",
            "params": {},
            "details": f"readiness check failed: {type(exc).__name__}: {exc}",
            "message": "属主成员库团队存储状态暂时无法确认，请稍后重试。",
        }) from exc
    if not missing:
        return False  # 已备齐：幂等跳过
    from custom_backend import team_source_lifecycle as team_lifecycle
    from custom_backend.appraisal_api import prepare_appraisal_storage_for
    slug = tasks_mod.slugify_screener(owner_username)
    owner_db = info.dir / f"{slug}.db"
    collab_path = _collaboration_store(info)
    try:
        # 与 _prepare_invited_member_storage 同款两步（缺库时 _screener_db
        # ensure=True 按产品标准原语建属主库，appraisal ensure 幂等）。
        prepare_appraisal_storage_for(info, owner_username, _screener_db)
        team_lifecycle.prepare_team_protocol_storage(
            collab_path=collab_path, source_paths=(owner_db,))
        # 复审 D1：协作库业务角色两表——经 task_collaboration 自身 ensure
        # 路径安装（_write BEGIN IMMEDIATE 事务内逐条 CREATE IF NOT EXISTS，
        # 与非借用 set_business_role 同一安装器），零手写 DDL。
        with collaboration_mod._write(collab_path) as _role_conn:
            collaboration_mod._ensure_business_role_schema(_role_conn)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - typed 503 如实上报，不吞
        logger.warning("owner storage auto-prepare failed: task=%s owner=%s: %s",
                       info.task_id, owner_username, exc)
        raise HTTPException(503, {
            "error_code": "team_owner_storage_unprepared",
            "message_key": "team.owner_storage_unprepared",
            "params": {},
            "details": f"{type(exc).__name__}: {exc}",
            "message": "属主成员库团队存储准备失败，请稍后重试（准备幂等，重试安全）。",
        }) from exc
    return True


def _register_fresh_team_protocol(info, user) -> dict:
    """为新建任务显式准备存储并登记可信来源（P18 需求 2）。

    在 collab 上装 F2 registry+receipts+F1 facts（P14 显式 prepare），随后以
    借用写连接登记 protocol 行（``creation_path="trusted_new_task"`` →
    coverage_state=new_covered）。owner_library_id 取新任务负责人个人库的
    真实 ledger 身份。幂等：已有同绑定 protocol 行原样保留（不换 instance）。
    负责人的个人库同时登记成完成记录的来源（开关 ``COMPLETION_RECORDS_FINDABLE``）：
    完成记录写在投最后一票那个人的库里，负责人投的最后一票也要找得到。
    """
    import sqlite3 as _sqlite3
    from contextlib import closing as _closing
    from custom_backend import team_source_lifecycle as team_lifecycle
    from coscreen import team_terminal_registry as _registry
    from coscreen.team_vote_ledger import library_identity_header_on
    collab_path = _collaboration_store(info)
    team_lifecycle.prepare_team_protocol_storage(
        collab_path=collab_path, source_paths=())
    owner_uid = int(user["user_id"])
    slug = tasks_mod.slugify_screener(user["username"])
    owner_db = info.dir / f"{slug}.db"
    # S-3（修轮）：owner_library_id 必须是 owner 个人库的**真实** P04 账本身份
    # （init_db 安装账本时生成新 UUID；registry 身份守卫使登记后不可改）。
    # 库未建时以产品标准原语 init_db 幂等建库（与成员库准备同款），再读真实
    # 身份登记——绝不登记猜想的占位值（旧 uid-hex 回退会与真实身份永久背离，
    # 且账本已装库不覆写）。读取失败如实上抛（登记失败交调用方记日志不回滚）。
    # 包 main503-r2：两段存储访问整体收口 sqlite3.DatabaseError -> typed 503
    # 标准词条（连接级与语句级坏库/锁忙同族；坏库 connect 常成功、首条语句
    # 才抛「file is not a database」）。创建入口记录失败后可继续；
    # ValueError（身份缺失）不属本捕获面，原样上抛。
    try:
        if not owner_db.is_file():
            from coscreen import db as _cdb
            _cdb.init_db(owner_db)
        conn = _sqlite3.connect(str(owner_db), timeout=15)
        try:
            conn.row_factory = sqlite3.Row  # C02 借用合同：Row 工厂＋活动事务
            conn.execute("BEGIN")
            header = library_identity_header_on(conn)
        finally:
            conn.close()
        owner_library = (header.library_id if header is not None else None)
        if not owner_library:
            raise ValueError(
                "owner ledger identity unavailable after init_db: "
                f"{owner_db.name}")
        instance = f"{info.task_id}-inst-{uuid.uuid4().hex[:12]}"
        conn = _sqlite3.connect(str(collab_path), timeout=15)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT task_instance_id FROM main.team_task_protocol"
                " WHERE task_id = ?", (info.task_id,)).fetchone()
            if existing is not None:
                result = {"registered": False,
                          "task_instance_id": existing["task_instance_id"],
                          "reason": "protocol_already_registered"}
                if runtime_switches.COMPLETION_RECORDS_FINDABLE:
                    # 协议行早就有（这里再进来）：负责人的库还没登记就补上。
                    # 和下面一样只记日志：这里进来时协议行本来就成事了。
                    try:
                        result["source_registration"] = _register_owner_library_on(
                            conn, info, existing["task_instance_id"], owner_uid=owner_uid,
                            owner_db=owner_db, owner_library=owner_library)
                    except Exception as exc:  # noqa: BLE001 - 已成的协议行不因它回滚
                        logger.warning("owner library registration deferred: task=%s actor=%s: %s",
                                       info.task_id, owner_uid, exc)
                conn.commit()
                return result
            record = _registry.register_protocol_on(
                conn, task_id=info.task_id, task_instance_id=instance,
                owner_user_id=owner_uid, owner_library_id=owner_library,
                creation_path="trusted_new_task")
            result = {"registered": True,
                      "task_instance_id": record["task_instance_id"],
                      "creation_path": "trusted_new_task",
                      "owner_library_id": owner_library}
            if runtime_switches.COMPLETION_RECORDS_FINDABLE:
                # 负责人的库和成员的库一样上来源清单：完成记录写在投最后一票那个人的
                # 个人库里，负责人投的最后一票要找得到。协议行已经写成了，这一步
                # 失败只记日志（下一次名单管理时会再补）。
                try:
                    result["source_registration"] = _register_owner_library_on(
                        conn, info, record["task_instance_id"], owner_uid=owner_uid,
                        owner_db=owner_db, owner_library=owner_library)
                except Exception as exc:  # noqa: BLE001 - 协议行已成，不因它回滚
                    logger.warning("owner library registration deferred: task=%s actor=%s: %s",
                                   info.task_id, owner_uid, exc)
            conn.commit()
            return result
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise screener_library_busy_http() from exc


def _register_owner_library_on(conn, info, instance: str, *, owner_uid: int,
                               owner_db, owner_library: str) -> dict:
    """在借用的协作库连接上把负责人自己的库登记成来源（已经登记就原样返回）。"""
    from coscreen import team_terminal_registry as registry
    from custom_backend import team_source_lifecycle as team_lifecycle
    existing = registry.active_source_on(
        conn, task_instance_id=instance, source_user_id=owner_uid)
    if existing is not None:
        return {"status": "active", "idempotent": True,
                "registration_id": existing["registration_id"]}
    record = registry.register_source_on(
        conn, task_instance_id=instance, source_user_id=owner_uid,
        source_library_id=owner_library,
        source_path_identity=team_lifecycle.make_source_identity(
            task_dir=info.dir, source_path=owner_db, source_user_id=owner_uid,
            source_library_id=owner_library))
    return {"status": "active", "idempotent": False,
            "registration_id": record["registration_id"]}


def _member_still_engaged(info, path, user, target_user_id: int) -> bool:
    """撤销后目标是否仍在名册（属主或有剩余 grant）；读取失败保守 True。"""
    target = auth.get_user_by_id(target_user_id)
    if not target:
        return True
    try:
        owner = collaboration_mod.get_owner(path, task_id=info.task_id)
        remaining = collaboration_mod.list_role_grants(
            path, actor_user_id=user["user_id"], task_id=info.task_id)
        return (owner is not None and owner["owner_user_id"] == target_user_id) \
            or any(g["user_id"] == target_user_id for g in remaining)
    except (collaboration_mod.OwnerUnavailableError, PermissionError, ValueError):
        return True  # 读取失败时保守不回收（保持登记，可重试收敛）


def _post_revoke_file_cleanup(info, path, user, target_user_id: int,
                              revoked_truthy: bool) -> dict:
    """撤销后的旧文件收尾（P18 需求 2/3）：commit 后可选，不影响名册语义。

    - ``revoked_truthy`` 为假（revoke:false——目标本无该 grant）时**零新增文件
      动作**：不回收 screener 登记、不改名隔离个人库；
    - 收尾（unregister/quarantine rename）只在协调器 commit 之后执行，失败
      仅记日志——活动名单语义以 collab 提交事实为准，rename 成功与否不改变
      响应中的名册/撤销事实。
    """
    cleanup = {"screener_unregistered": False, "member_db_renamed": False,
               "cleanup_error": None}
    if not revoked_truthy:
        return cleanup
    if _member_still_engaged(info, path, user, target_user_id):
        return cleanup
    target = auth.get_user_by_id(target_user_id)
    if target is None:
        return cleanup
    try:
        tasks_mod.unregister_screener(info.task_id, target["username"], DATA_DIR)
        cleanup["screener_unregistered"] = True
    except (ValueError, OSError) as exc:
        cleanup["cleanup_error"] = f"unregister: {exc}"
    try:
        cleanup["member_db_renamed"] = _quarantine_member_db(
            info, target["username"])
    except OSError as exc:
        cleanup["cleanup_error"] = f"quarantine: {exc}"
    return cleanup


@app.post("/api/tasks/{task_id}/collaboration/invite", status_code=201)
def collaboration_invite(task_id: str, body: CollaborationInviteIn,
                         x_request_id: str | None = Header(default=None, max_length=128),
                         user: dict = Depends(require_user)) -> dict:
    if not _server_mode():
        raise HTTPException(404, "团队协作仅在服务器模式下开放。")
    info, path = _collaboration_owner_store(task_id, user)
    target = auth.get_user(body.username)
    if target is None:
        raise HTTPException(404, "该账号不存在。请对方先在此服务器注册。")
    _reject_reserved_screener_collision(target)
    if _task_is_team(info):
        # P18：team 任务四管理入口统一走 P14 协调器——owner 先授权（collab
        # 单目标事务：角色+F1/F2/revision/receipt 同 commit），后账号/源准备
        # （锁外显式 prepare）；返回区分三段事实，不伪跨库原子。
        envelope = _run_team_management_entry(
            "invite", info, user, target_user_id=target["id"],
            payload={"role": body.role, "username": target["username"]},
            x_request_id=x_request_id)
        if not envelope["membership_committed"]:
            raise HTTPException(503, {"error_code": "team_management_uncommitted",
                                      "message_key": "team.management_uncommitted",
                                      "params": {}, "details": "role commit failed",
                                      "message": "角色提交未完成；已完成的准备不会被回滚。",
                                      **_management_partial_truth_body(envelope, None)})
        prepare = _prepare_invited_member_storage(info, target)
        tasks_mod.register_screener(info.task_id, target["username"], DATA_DIR)
        notify_tasks_changed(target["id"], "invited", info.display_name, info.task_id)
        grant = envelope["outcome"]["result"]["writer"]
        return {"grant": {**grant, "username": target["username"]},
                "membership_committed": True,
                "role_committed": True,
                "account_created": prepare["account_created"],
                "library_prepared": prepare["library_prepared"],
                "prepare_error": prepare["prepare_error"],
                # R7：两分支同形新增字段（优先协调器 add 分支已给出的登记
                # 事实；缺失时经 P2 接口补登记，未就绪降级 pending）。
                "source_registration": _member_source_registration(
                    info, user, target, prepare,
                    coordinator=grant.get("source_registration"))}
    # 旧维护路径保留（personal/首邀未 latch 任务；角色/latch 字节不变）。
    with app.state.review_workflow.lock(info.task_id):
        grant = collaboration_mod.grant_role(
            path, actor_user_id=user["user_id"], user_id=target["id"],
            role=body.role, task_id=info.task_id)
        app.state.review_workflow.latch_team(info.task_id, user)
    tasks_mod.register_screener(info.task_id, target["username"], DATA_DIR)
    notify_tasks_changed(target["id"], "invited", info.display_name, info.task_id)
    # R7：legacy 分支补齐 ``source_registration``（与 P18 分支同形）——
    # 该路径不准备成员库，故如实 pending（成员首次团队写经咽喉 auto-prepare
    # 自愈并在准备成功后就地补登记 F2）。
    return {"grant": {**grant, "username": target["username"]},
            "source_registration": _member_source_registration(
                info, user, target, None)}


# ---------------------------------------------------------------------------
# P24（C12 作者侧）：postcommit SSE 事件、任务卡活动投影接缝与 unknown 收口
# ---------------------------------------------------------------------------

#: C11 契约：写后通知复用 ``task-workflow-changed``，``change_kind`` 只允许
#: 这四种语义（事件不含个人票；任务卡活动投影按窄 change_kind 消费）。
TEAM_WORKFLOW_CHANGE_KINDS = frozenset({"vote", "completion", "roster", "arbitration"})


def _team_unknown_outcome_http(envelope) -> HTTPException:
    """P24 前置 d（P16 复审裁定）：``outcome != 'committed'`` 的 mutate 信封
    → 显式结构化 409（P17 已立惯例，appraisal/coding_consensus 同码同形）。

    修复前 P16 路由把 unknown 信封吞成 ``saved: True`` + null 业务载荷——
    客户端误信已保存或误判失败重放。幂等 receipt 保证同 request_id 重试安全。
    """
    request_id = envelope.get("request_id") if isinstance(envelope, dict) else None
    details = (envelope.get("error") if isinstance(envelope, dict) else None
               ) or "commit outcome could not be determined"
    return HTTPException(409, {
        "code": "team_flow_unknown_outcome",
        "message_key": "team.flow.unknown_outcome",
        "params": {"request_id": request_id},
        "details": details,
        "message": "提交结果暂不可判定（可能已提交）；请使用相同请求编号重试以确认结果。",
        "retryable": True,
    })


def _notify_team_workflow_changed(info: tasks_mod.TaskInfo, user: dict, *, stage: str,
                                  item_keys, change_kind: str, reason: str) -> None:
    """P24 需求 3：成功实际 commit 且写窗（锁）已释后的 ``task-workflow-changed``。

    - 只在 mutate 信封 ``outcome == 'committed'`` 返回**之后**调用（P13 窗口
      已退出、锁已释放）；失败/rollback 路径从不经过本函数；
    - 通知失败只记日志，绝不重放 writer（BUS.publish 线程安全、满队丢旧）；
    - 名单=窄投影：参与者快照读取失败时只发操作者本人（不回滚已提交业务写）；
    - 事件不含个人票（无 decision/value/votes 字段）。
    """
    if change_kind not in TEAM_WORKFLOW_CHANGE_KINDS:
        raise ValueError(
            f"change_kind must be one of {sorted(TEAM_WORKFLOW_CHANGE_KINDS)}")
    event = {"type": "task-workflow-changed", "task_id": info.task_id,
             "stage": stage, "item_keys": [str(k) for k in item_keys],
             "change_kind": change_kind, "reason": reason}
    try:
        participant_ids = collaboration_mod.list_participant_ids(
            _collaboration_store(info), actor_user_id=user["user_id"],
            task_id=info.task_id)
    except (collaboration_mod.OwnerUnavailableError,
            collaboration_mod.CollaborationStoreCorruptError,
            PermissionError, ValueError) as exc:
        logger.warning("task %s workflow-changed 名单窄投影降级（只发操作者）：%s",
                       info.task_id, exc)
        participant_ids = [user["user_id"]]
    for uid in participant_ids:
        try:
            BUS.publish(uid, event)
        except Exception as exc:  # noqa: BLE001 —— 通知失败不重放 writer
            logger.warning("task %s workflow-changed 通知失败（不重放）：%s",
                           info.task_id, exc)


def _member_mutate_notified(runtime, info, user, *, op_name: str, stage: str,
                            key: str, expected_version, request_id: str,
                            request_sha256: str, writer, change_kind: str,
                            reason: str | None = None):
    """P24 接线（main.py 路由侧）：P16 ``member_mutate`` 的信封感知后继。

    与 ``member_mutate`` 同参构造服务端 ``TeamOperation``（客户端载荷绝不充当
    路由键），差异三点：
    1. unknown 信封 → 409 ``team_flow_unknown_outcome``（前置 d，P17 惯例）；
    2. 成功 commit 且锁释后发 ``task-workflow-changed`` SSE（需求 3）；
    3. 返回 ``(业务载荷, envelope_headers)``——路由层把 P15 信封头
       （X-Request-Id/X-Receipt-Id/X-Idempotent-Replay）透传到真实 HTTP 响应
       （前置 c/S3）。writer 结果进 receipt 前递归字符串键化（P07 契约，
       与 member_mutate 的 canonical_writer 同实现口径）。
    """
    # 包 A（方案 A）：属主首次团队写触发的锁外自动准备（幂等；非属主 no-op，
    # 成员写保持「不顺手 prepare」口径）。P13 写窗/任务锁在 runtime.mutate
    # 内部——本调用天然锁外（P18 成员准备同款位形）；失败如实 typed 503。
    _ensure_owner_team_storage(info, user)
    from coscreen.team_flow_types import TeamOperation

    def _string_keys(value):
        if isinstance(value, dict):
            return {k if isinstance(k, str) else str(k): _string_keys(v)
                    for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_string_keys(item) for item in value]
        return value

    envelope = runtime.mutate(
        info.task_id, user,
        operation=TeamOperation(name=op_name, stage=stage,
                                expected_version=expected_version),
        item_keys=(key,), request_id=request_id, request_sha256=request_sha256,
        writer=lambda ctx: _string_keys(writer(ctx)))
    if not isinstance(envelope, dict) or envelope.get("outcome") != "committed":
        raise _team_unknown_outcome_http(envelope)
    result = envelope.get("result")
    payload = (result["writer"]
               if isinstance(result, dict) and "writer" in result else result)
    headers = envelope.get("headers") if isinstance(envelope, dict) else None
    # 锁外通知：mutate 返回即 P13 写窗已退出（成功 commit）；失败/unknown
    # 从不走到这里。通知失败在 _notify_team_workflow_changed 内部消化。
    # 幂等重放（同 request_id 命中既有回执）不重复广播——重放只回放业务
    # 结果，不重放事件（消费端按事件刷新，重放会造成伪活动脉冲）。
    if not envelope.get("idempotent"):
        _notify_team_workflow_changed(info, user, stage=stage, item_keys=(key,),
                                      change_kind=change_kind,
                                      reason=reason or op_name)
        if op_name == "member_vote":
            if _sealed_only(envelope.get("seals"), key):
                # 这次写入只保存了这个条目的决定（连同它自己的封存）：记住的全队
                # 工作域只需更新这一条。别的写入说不清改了什么，留给整个重算。
                task_writes.note_saved(stage, key)
            else:
                task_writes.note_unknown()
    elif op_name == "member_vote":
        task_writes.note_untouched()       # 重放已有的回执：这次什么也没写
    return payload, dict(headers) if isinstance(headers, dict) else {}


def _sealed_only(seals, key: str) -> bool:
    """这次写入追加的封存记录都是关于 ``key`` 的（没有追加也是）。"""
    return all(isinstance(item, dict) and item.get("item_key") == key
               for item in (seals or ()))


def _unreadable_owner_library(info, store, owner, own_db, exc=None):
    """负责人自己的库文件读不出来时那句 503；不是这种情况给 ``None``。

    ``exc`` 是下面某一步报上来的 503：这时看这个文件现在是不是真的读不出来。没给
    ``exc`` 时只认空文件——下面的步骤会把它当成新库补齐表，要赶在那之前认出来。
    只管团队任务；个人任务照原来的做法。"""
    if not library_unreadable.member_answer_on():
        return None
    unreadable = (library_unreadable.unreadable_file(own_db) if exc is not None
                  else library_unreadable.empty_file(own_db))
    if not unreadable:
        return None
    try:
        if not collaboration_mod.has_non_owner_grants(
                store, task_id=info.task_id, owner_user_id=owner["owner_user_id"]):
            return None
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except collaboration_mod.OwnerUnavailableError:
        return None
    return library_unreadable.unreadable_http()


def _saying_own_library_unreadable(step, info, store, owner, owner_db, *, own: bool):
    """跑 ``step``；它因为属主库读不出来而报 503（或读错误）时，换成「文件坏了」那句。

    谁来问都一样：坏的是属主库，成员也照实听到「文件坏了，恢复原来的库文件」，
    不再听到「可能正被占用」。``owner_db`` 是属主库的路径（负责人问时与问的人
    自己的库是同一份）。"""
    del own
    try:
        return step()
    except (HTTPException, sqlite3.DatabaseError) as exc:
        if isinstance(exc, HTTPException) and exc.status_code != 503:
            raise
        refusal = library_unreadable.own_library_refusal(Path(owner_db))
        if refusal is None:
            raise
        raise refusal from exc


@app.get("/api/tasks/{task_id}/team-progress")
def team_progress(task_id: str, user: dict = Depends(require_user)) -> dict:
    if not _server_mode():
        raise HTTPException(404, "团队进度仅在服务器模式下开放。")
    info = _task_or_404(task_id)
    store = _collaboration_store(info)
    # R6-C3/#35：属主/参与者/授权查询统一 info.task_id（尾点别名同键，
    # 修复前别名路径被折叠成 legacy -> 409 误报）。
    owner = collaboration_mod.get_owner(store, task_id=info.task_id)
    if owner is None:
        raise _legacy_owner_migration_error()
    try:
        ids = collaboration_mod.list_participant_ids(
            store, actor_user_id=user["user_id"], task_id=info.task_id)
    except PermissionError as exc:
        raise HTTPException(403, "当前账号不是该任务的参与者。") from exc
    except collaboration_mod.CollaborationStoreCorruptError:
        raise  # 全局处理器：desktop 409 修复指引 / server 503 fail-closed
    except collaboration_mod.OwnerUnavailableError as exc:
        # R6-C6：读取失败绝不返回伪空表（统计清零）——503 重试语义。
        # D1-76/复审应修 A：与本端点其余归档/属主读取路径同形，统一结构化信封。
        raise HTTPException(503, {"error_code": "storage_unavailable",
                                  "message_key": "import_review.storage_unavailable",
                                  "params": {}, "retryable": True}) from exc
    accounts = [account for uid in ids
                if (account := auth.get_user_by_id(uid)) is not None]
    user_ids = {account["username"]: account["id"] for account in accounts}
    from custom_backend.team_progress import list_team_progress
    can_manage = owner["owner_user_id"] == user["user_id"]
    own_db = info.dir / f"{tasks_mod.slugify_screener(user["username"])}.db"
    # 属主库的路径：负责人问时就是 own_db；成员问时按属主用户名定位（修复：
    # 属主库读不出来时谁来问都照实说「文件坏了」，不再把成员挡在「可能正被
    # 占用」那句上）。
    owner_db = (own_db if can_manage
                else info.dir / f"{tasks_mod.slugify_screener(owner["owner_username"])}.db")
    if can_manage:
        # 负责人自己的库文件读不出来（空文件、坏文件）：照实说「文件坏了，恢复原来的库文件」，
        # 不给一份看上去「这个人一条记录都没有」的进度，也不往坏文件里补表。空文件要赶在
        # 下面各步之前认出来（它们会把它当成新库补齐表）。
        unreadable_own = _unreadable_owner_library(info, store, owner, owner_db)
        if unreadable_own is not None:
            raise unreadable_own
        # 包 A（方案 A）：属主首次团队读触发的自动准备（幂等、无写窗无任务
        # 锁——读路径天然锁外；失败如实 typed 503）。非属主读保持纯读。
        _saying_own_library_unreadable(
            lambda: _ensure_owner_team_storage(info, user),
            info, store, owner, owner_db, own=True)

    def read_team_tail():
        # 冻结裁定（问题①）：只读仲裁会话汇总随行输出（member.arbitration.*；
        # 缺会话/缺映射 = 两阶段零值；绝不带队列条目/votes/筛选员姓名）。
        # IRL-1 T1-F/D1-72：team-progress 与单人 /progress 同口径——属主库归档
        # 键读失败按 D1-32 译成本端点既有的 503 storage_unavailable 信封（成员
        # 视角与属主视角都按属主库归档键排除，口径一致）。
        from coscreen import review_corrections as _corrections
        team = _task_is_team(info)
        # 团队任务：成员三段读数与工作队列、/progress 同一资格口径（全队工作域一次
        # 读取，各成员按工作角色与本人决定计数；成员加入前已封存的报告同样计入）。
        # 按键通道不可用时 queue_domains 为 None，沿用按成员库计数的既有读数。
        _queue_domains = None
        if team:
            from custom_backend.team_progress import queue_stage_domains
            _queue_domains = queue_stage_domains(app.state.review_workflow, info.task_id, user)
        try:
            members = list_team_progress(info.task_id, list(user_ids), DATA_DIR,
                                         owner_db=_coding_owner_db(info),
                                         collaboration_store=store,
                                         arbitration_user_ids=user_ids, arbitration_in_workflow=team,
                                         queue_domains=_queue_domains, answer_unreadable=team)
        except (_corrections.ArchiveUnavailable,
                collaboration_mod.OwnerUnavailableError) as exc:
            raise HTTPException(503, {"error_code": "storage_unavailable",
                                      "message_key": "import_review.storage_unavailable",
                                      "params": {}, "retryable": True}) from exc
        return team, members

    team, members = _saying_own_library_unreadable(
        read_team_tail, info, store, owner, owner_db, own=can_manage)
    grants = collaboration_mod.list_role_grants(store, actor_user_id=owner['owner_user_id'], task_id=info.task_id)
    # R2：属主读取前完成一次性回填（升级前 reconciler -> 开），再批量取开关；
    # 非 reconciler（含属主）恒为 True，不受该开关约束。回填只在属主请求时
    # 触发，成员侧 team-progress 维持纯读（未迁移库按「升级前默认开」判定）。
    if can_manage:
        try:
            collaboration_mod.ensure_screening_backfill(store, task_id=info.task_id)
        except ValueError:
            pass  # 属主已在上方确认存在；绑定不匹配等确定性否定无回填对象
        except collaboration_mod.OwnerUnavailableError:
            # 回填写锁忙/暂时失败：本次读降级为「未迁移默认开」，绝不把
            # team-progress 读变成 503（标记写入可在下次属主请求重试）。
            logger.warning("Screening backfill deferred for task %s (store busy)", info.task_id)
    screening_flags = collaboration_mod.list_screening_flags(store, task_id=info.task_id)
    business_roles = {}
    repair = None
    if team:
        from custom_backend.team_screening_write import team_panel_configuration

        try:
            business_roles, repair = team_panel_configuration(
                store, info.task_id, include_repair=can_manage)
        except (RuntimeError, OSError, sqlite3.DatabaseError) as exc:
            raise _team_management_http_error(exc) from exc
    # P24 需求 3（team-progress 当前补充）：窄活动名单投影与历史口径并存——
    # ``members``/``grants`` 等历史身份视图字节不变（历史身份/raw 导出不全局
    # 删），新增键只给"当前在册"窄投影（与任务卡 active_screeners 同源同形；
    # 读取失败按 _task_roster_projection 的省略键口径，绝不伪装空名单）。
    roster_projection = _task_roster_projection(info)
    for member in members:
        uid = user_ids[member["username"]]
        member.update(user_id=uid, roles=sorted({g['role'] for g in grants if g['user_id'] == uid}),
                      screening_enabled=screening_flags.get(uid, True))
        if uid in business_roles:
            role = business_roles[uid]
            member.update(business_role=role["role"], business_role_config=role["config"],
                          business_screening_enabled=role["screening_enabled"])
    # 谁的库文件和登记的对不上（换过文件），团队面板要说出来、负责人要有出口。只在这次
    # 请求里算（每间库一次很小的只读查询），不进保存、取队列那些每次都走的路径。
    source_mismatches: list = []
    if team:
        from custom_backend.team_source_reregister import list_library_mismatches

        source_mismatches = list_library_mismatches(app.state.review_workflow, info)
    return {"members": members, "team": team, "legacy_registration": repair,
            "can_manage": can_manage, "owner_user_id": owner["owner_user_id"],
            "grants": grants if can_manage else [],
            # 「新成员来了，哪些文献算已经定下来」的当前档位：团队面板上那一行用它；
            # 这一项关着（或者不是团队任务）的时候不给，页面上就不出现这一行。
            "settled_rule": _team_settled_rule_view(info, team),
            "source_mismatches": source_mismatches,
            **roster_projection}


def _team_settled_rule_view(info: tasks_mod.TaskInfo, team: bool) -> dict | None:
    """团队任务当前的档位（服务器模式、这一项开着才有）；别的时候是 None。"""
    if not team or not runtime_switches.SETTLED_RULE_SETTING:
        return None
    from custom_backend import team_source_lifecycle as team_lifecycle
    return {"settled_rule": team_lifecycle.settled_rule_of(info),
            "default_settled_rule": team_lifecycle.DEFAULT_SETTLED_RULE,
            "settled_rule_options": list(team_lifecycle.SETTLED_RULES)}


@app.put("/api/tasks/{task_id}/collaboration/members/{target_user_id}/screening")
def collaboration_set_member_screening(
    task_id: str, target_user_id: int, body: CollaborationMemberScreeningIn,
    x_request_id: str | None = Header(default=None, max_length=128),
    user: dict = Depends(require_user),
) -> dict:
    """负责人按成员开关裁决员的初筛/复筛参与权（R2）。

    仅属主可写（`_collaboration_owner_store`：非属主 403、legacy 409；
    fix-r1 R7：desktop 已确认 team 可达；desktop 非 team 404）；目标无
    reconciler 授权 -> 400。写操作留痕（updated_by/updated_at）。fix-r1 R5：
    写入与筛选业务写共享 canonical task 锁（write_guard 同锁），消灭
    "检查后关参与、在途筛选写仍落盘"窗口。异常口径对齐协作模块：锁/读失败
    503、永久损坏交全局处理器。

    P18：team 任务统一经 P14 协调器（screening-toggle→toggle 归并）；旧维护
    路径对非 team 任务原样保留。
    """
    info, path = _collaboration_owner_store(task_id, user, desktop_team_ok=True)
    target = auth.get_user_by_id(target_user_id)
    if target is None:
        raise HTTPException(400, {"error_code": "collaborator_not_found",
                                  "message_key": "coding.collaborator_not_found", "params": {},
                                  "details": "Account ID does not exist",
                                  "message": "Account ID does not exist"})
    if _task_is_team(info):
        envelope = _run_team_management_entry(
            "screening-toggle", info, user, target_user_id=target_user_id,
            payload={"enabled": body.screening_enabled},
            x_request_id=x_request_id)
        if not envelope["membership_committed"]:
            raise HTTPException(503, {"error_code": "team_management_uncommitted",
                                      "message_key": "team.management_uncommitted",
                                      "params": {}, "details": "toggle commit failed",
                                      "message": "开关提交未完成；已完成的准备不会被回滚。",
                                      **_management_partial_truth_body(envelope, None)})
        settings = envelope["outcome"]["result"]["writer"]
        return {"member": {**settings, "username": target["username"]},
                "membership_committed": True}
    try:
        with app.state.review_workflow.lock(info.task_id):
            settings = collaboration_mod.set_member_screening(
                path, actor_user_id=user["user_id"], user_id=target_user_id,
                enabled=body.screening_enabled, task_id=info.task_id)
    except PermissionError as exc:
        raise HTTPException(403, "Only the task owner can manage collaborators.") from exc
    except ValueError as exc:
        raise _bad(str(exc), 400) from exc
    return {"member": {**settings, "username": target["username"]}}



def _quarantine_member_db(info: tasks_mod.TaskInfo, username: str) -> bool:
    """把被撤销成员的个人库改名隔离（r6 #37，尽力而为、不删数据）。

    改名后文件不再匹配 screener_options 的 ``{slug}.db`` 兜底 glob，被撤成员
    不再以乱理 slug 形态出现在筛选员名单；数据保留（``{slug}.db.revoked-{ts}``，
    可手工改回），再次邀请时按原名新建个人库。文件被占用（Windows 上连接未
    释放）等失败不删数据、返回 False（P18：调用方据此如实上报 rename 成败，
    名单语义不受影响）。"""
    slug = tasks_mod.slugify_screener(username)
    db = info.dir / f"{slug}.db"
    if not db.is_file() or db.is_symlink() or not is_within(db, info.dir):
        return False
    if f"{slug}.db".casefold() == collaboration_mod.DB_FILENAME.casefold():
        return False  # 保留名（协作库本身）不适用本路径
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = db.with_name(f"{db.name}.revoked-{stamp}")
    suffix = 1
    while target.exists():
        target = db.with_name(f"{db.name}.revoked-{stamp}-{suffix}")
        suffix += 1
    try:
        db.rename(target)
        for sidecar in ("-journal", "-wal", "-shm"):
            side = db.with_name(db.name + sidecar)
            if side.is_file():
                side.rename(target.with_name(target.name + sidecar))
    except OSError:
        return False
    return True


@app.delete("/api/tasks/{task_id}/collaboration/roles/{target_user_id}/{role}")
def collaboration_revoke_role(task_id: str, target_user_id: int,
                              role: Literal["coder", "reconciler"],
                              x_request_id: str | None = Header(default=None, max_length=128),
                              user: dict = Depends(require_user)) -> dict:
    info, path = _collaboration_owner_store(task_id, user)
    if _task_is_team(info):
        # P18：team 任务撤销统一经协调器（revoke→remove）。旧文件收尾只在
        # commit 后可选执行（_post_revoke_file_cleanup）；revoke:false（目标
        # 本无该 grant）不新增任何文件动作；rename 成败不影响名册语义。
        envelope = _run_team_management_entry(
            "revoke", info, user, target_user_id=target_user_id,
            payload={"role": role}, x_request_id=x_request_id)
        if not envelope["membership_committed"]:
            raise HTTPException(503, {"error_code": "team_management_uncommitted",
                                      "message_key": "team.management_uncommitted",
                                      "params": {}, "details": "revoke commit failed",
                                      "message": "撤销提交未完成；已完成的准备不会被回滚。",
                                      **_management_partial_truth_body(envelope, None)})
        writer = envelope["outcome"]["result"]["writer"]
        revoked = bool(writer.get("revoked"))
        cleanup = _post_revoke_file_cleanup(info, path, user, target_user_id,
                                            revoked_truthy=revoked)
        if revoked:
            notify_tasks_changed(target_user_id, "revoked", info.display_name, info.task_id)
        return {"revoked": revoked,
                "membership_committed": True,
                "roster_revision": envelope["outcome"].get("roster_revision"),
                "file_cleanup": cleanup}
    # 旧维护路径保留（字节不变）。
    with app.state.review_workflow.lock(info.task_id):
        app.state.review_workflow.latch_team(info.task_id, user)
        revoked = collaboration_mod.revoke_role(
            path, actor_user_id=user["user_id"], user_id=target_user_id,
            role=role, task_id=info.task_id)
    if revoked:
        # R6-C1（复审）：撤销时回收 task.json 的 screeners 登记——此前撤销
        # 后登记残留，被撤成员仍出现在筛选员名单。
        # G-03/r6 #32：仅当该成员已无任何角色 grant（且不是属主）时才回收——
        # 修复前无条件回收，coder+reconciler 双角色成员撤销其一即被整体剔除。
        target = auth.get_user_by_id(target_user_id)
        if target:
            still_engaged = True
            try:
                owner = collaboration_mod.get_owner(path, task_id=info.task_id)
                remaining = collaboration_mod.list_role_grants(
                    path, actor_user_id=user["user_id"], task_id=info.task_id)
                still_engaged = (
                    owner is not None and owner["owner_user_id"] == target_user_id
                ) or any(g["user_id"] == target_user_id for g in remaining)
            except (collaboration_mod.OwnerUnavailableError, PermissionError, ValueError):
                still_engaged = True  # 读取失败时保守不回收（保持登记，可重试收敛）
            if not still_engaged:
                try:
                    tasks_mod.unregister_screener(info.task_id, target["username"], DATA_DIR)
                except (ValueError, OSError):
                    pass  # 回收失败不阻断撤销结果（幂等可重试）
                # r6 #37：全无 grant 后隔离其个人库文件名——screener_options 会把
                # 任务目录内现存 {slug}.db 以 slug 本名兜底呈现（剥 @ 的乱理形态，
                # 如 member@example.test -> memberexample.test），修复前被撤成员
                # 以乱理 slug 残留在筛选员名单。改名保留数据（可手工改回），再
                # 邀请时按同名新建个人库。
                _quarantine_member_db(info, target["username"])
        notify_tasks_changed(target_user_id, "revoked", info.display_name, info.task_id)
    return {"revoked": revoked}


@app.get("/api/tasks/{task_id}/collaboration/business-role")
def collaboration_business_roles(task_id: str,
                                 user: dict = Depends(require_user)) -> dict:
    """单一有效业务角色清单（2.1.6 FLOW II-A；属主管理门，纯读不建表）。

    属主与全部当前 grant 持有者逐人给出有效角色派生（choice/grant/未配置/
    冲突）与 grants 来源；已移除者的残留 choice 不出现（choice 不授成员权）。
    """
    info, path = _collaboration_owner_store(task_id, user, desktop_team_ok=True)
    try:
        rows = collaboration_mod.list_business_roles(
            path, actor_user_id=user["user_id"], task_id=info.task_id)
    except collaboration_mod.CollaborationStoreCorruptError:
        raise
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "业务角色状态暂时无法确认，请稍后重试。") from exc
    for row in rows:
        account = auth.get_user_by_id(row["user_id"])
        row["username"] = account["username"] if account else None
    return {"roles": rows}


@app.put("/api/tasks/{task_id}/collaboration/business-role/{target_user_id}")
def collaboration_set_business_role(task_id: str, target_user_id: int,
                                    body: BusinessRoleIn,
                                    x_request_id: str | None = Header(default=None, max_length=128),
                                    user: dict = Depends(require_user)) -> dict:
    """配置单一有效业务角色（属主管理门；单事务原子互斥 + append-only 审计）。

    - 目标须为属主本人或当前 grant 持有者——choice 不授予已移除/未知账号
      成员权（400 team.role.invalid，params.participant 区分）；
    - 成员切换到尚无 grant 的角色=本次显式授权：同一事务补齐 grant+choice+
      审计，旧 grant 保留为历史但不再绕过有效单选；
    - 属主选择 reconciler 后可经成员参与开关端点配置自己的开关（同角色同权）；
    - SSE 向全部参与者广播 team-role-changed（canonical task_id）；
    - fix-r1 R7：desktop 已确认 team 可达（desktop_team_ok）；fix-r1 R11：
      非法 business_role 字符串（空串/空白/超长/未知值）端点 400
      ``team.role.invalid``（回显截断至 64 字符），非字符串/缺失 422。
    - P18：team 任务统一经 P14 协调器（business-role→business_role 归并）；
      owner 未选业务角色时配置仍可用（协调器不要求既有 choice）；旧路径对
      非 team 任务原样保留。
    """
    info, path = _collaboration_owner_store(task_id, user, desktop_team_ok=True)
    if body.business_role not in ("coder", "reconciler"):
        # R11：不在 pydantic 层拦非法值——统一约定 400 结构化（Literal 曾把
        # 非法值拦成 422）。回显截断，不回显无限长输入。
        raise HTTPException(400, {
            "error_code": "team.role.invalid", "message_key": "team.role.invalid",
            "params": {"participant": target_user_id,
                       "role": body.business_role[:64]},
            "details": "business_role must be 'coder' or 'reconciler'",
            "message": "业务角色必须是编码者（coder）或仲裁者（reconciler）。"})
    if _task_is_team(info):
        envelope = _run_team_management_entry(
            "business-role", info, user, target_user_id=target_user_id,
            payload={"business_role": body.business_role},
            x_request_id=x_request_id)
        if not envelope["membership_committed"]:
            raise HTTPException(503, {"error_code": "team_management_uncommitted",
                                      "message_key": "team.management_uncommitted",
                                      "params": {}, "details": "business role commit failed",
                                      "message": "业务角色提交未完成；已完成的准备不会被回滚。",
                                      **_management_partial_truth_body(envelope, None)})
        result = envelope["outcome"]["result"]["writer"]
        event = {"type": "team-role-changed", "reason": "role.changed",
                 "task_id": info.task_id, "task_name": info.display_name}
        try:
            participant_ids = collaboration_mod.list_participant_ids(
                path, actor_user_id=user["user_id"], task_id=info.task_id)
        except (collaboration_mod.OwnerUnavailableError,
                collaboration_mod.CollaborationStoreCorruptError, PermissionError, ValueError):
            participant_ids = [user["user_id"]]  # 广播失败不回滚已落库的配置
        for uid in participant_ids:
            BUS.publish(uid, event)
        target = auth.get_user_by_id(target_user_id)
        return {"role": {**result,
                         "username": target["username"] if target else None},
                "membership_committed": True}
    with app.state.review_workflow.lock(info.task_id):
        try:
            result = collaboration_mod.set_business_role(
                path, actor_user_id=user["user_id"], user_id=target_user_id,
                business_role=body.business_role, task_id=info.task_id)
        except collaboration_mod.CollaborationStoreCorruptError:
            raise
        except collaboration_mod.OwnerUnavailableError as exc:
            raise HTTPException(503, "业务角色状态暂时无法确认，请稍后重试。") from exc
        except ValueError as exc:
            raise HTTPException(400, {
                "error_code": "team.role.invalid", "message_key": "team.role.invalid",
                "params": {"participant": target_user_id}, "details": str(exc),
                "message": str(exc)})
    event = {"type": "team-role-changed", "reason": "role.changed",
             "task_id": info.task_id, "task_name": info.display_name}
    try:
        participant_ids = collaboration_mod.list_participant_ids(
            path, actor_user_id=user["user_id"], task_id=info.task_id)
    except (collaboration_mod.OwnerUnavailableError,
            collaboration_mod.CollaborationStoreCorruptError, PermissionError, ValueError):
        participant_ids = [user["user_id"]]  # 广播失败不回滚已落库的配置
    for uid in participant_ids:
        BUS.publish(uid, event)
    target = auth.get_user_by_id(target_user_id)
    return {"role": {**result,
                     "username": target["username"] if target else None}}


#: 「新成员来了，哪些文献算已经定下来」的档位：读、改都在这一条路径上。
_SETTLED_RULE_PATH = "/api/tasks/{task_id}/collaboration/settled-rule"
_SERVER_ONLY_COLLABORATION_MESSAGE = "团队协作仅在服务器模式下开放。"


def _settled_rule_view(task_id: str, user: dict) -> dict:
    """当前是哪一档、默认是哪一档、有哪几档（服务器模式的团队任务才有这一项）。

    全体参与者都能读：他们要知道自己是按哪条规矩筛的。没设过的任务回默认档。
    """
    from custom_backend import team_source_lifecycle as team_lifecycle
    if not _server_mode() or not runtime_switches.SETTLED_RULE_SETTING:
        raise HTTPException(404, _SERVER_ONLY_COLLABORATION_MESSAGE)
    info = _task_or_404(task_id)
    store = _collaboration_store(info)
    owner = collaboration_mod.get_owner(store, task_id=info.task_id)
    if owner is None:
        raise _legacy_owner_migration_error()
    try:
        collaboration_mod.list_participant_ids(
            store, actor_user_id=user["user_id"], task_id=info.task_id)
    except PermissionError as exc:
        raise HTTPException(403, "当前账号不是该任务的参与者。") from exc
    except collaboration_mod.CollaborationStoreCorruptError:
        raise  # 全局处理器：desktop 409 修复指引 / server 503 fail-closed
    except collaboration_mod.OwnerUnavailableError as exc:
        raise HTTPException(503, "任务属主状态暂时无法确认，请稍后重试。") from exc
    return {"settled_rule": team_lifecycle.settled_rule_of(info),
            "default_settled_rule": team_lifecycle.DEFAULT_SETTLED_RULE,
            "settled_rule_options": list(team_lifecycle.SETTLED_RULES)}


@app.put(_SETTLED_RULE_PATH)
def collaboration_set_settled_rule(task_id: str, body: SettledRuleIn,
                                   x_request_id: str | None = Header(default=None, max_length=128),
                                   user: dict = Depends(require_user)) -> dict:
    """换档（属主管理门；只有服务器模式的团队任务有这一项）。

    - 马上生效：之后算不算「定下来」、写不写完成记录都按新档位；
    - 改完按新档位把该有的完成记录补写一遍（照名单变化时的补写）；改松才可能
      有东西可写。补写没做成也不回滚档位：下一次名单变化时会再补，结果里如实说；
    - 谁、什么时候、从哪档改到哪档记在协作库的回执里；
    - SSE 向全部参与者广播 team-role-changed（reason ``settled-rule.changed``，
      团队面板跟着刷新），团队任务再照工作流变了的现成通知（task-workflow-changed）
      让开着的筛选页重新取队列；
    - 不认识的值 400 ``team.settled_rule.invalid``（回显截断到 64 个字符）。
    """
    from custom_backend import team_source_lifecycle as team_lifecycle
    info, path = _collaboration_owner_store(task_id, user)
    if not runtime_switches.SETTLED_RULE_SETTING:
        raise HTTPException(404, _SERVER_ONLY_COLLABORATION_MESSAGE)
    if body.settled_rule not in team_lifecycle.SETTLED_RULES:
        raise HTTPException(400, {
            "error_code": "team.settled_rule.invalid",
            "message_key": "team.settled_rule.invalid",
            "params": {"rule": body.settled_rule[:64]},
            "details": "settled_rule must be one of " + ", ".join(team_lifecycle.SETTLED_RULES),
            "message": "请选择这一项的三档之一。"})
    previous = team_lifecycle.settled_rule_of(info)
    view = {"previous_settled_rule": previous, "catch_up": None}
    if previous == body.settled_rule:
        return {**_settled_rule_view(task_id, user), **view}
    tasks_mod.update_task_metadata(info.task_id, DATA_DIR, settled_rule=body.settled_rule)
    fresh = _task_or_404(task_id)
    if _task_is_team(fresh):
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "route": "team-management",
                           "entry": "settled-rule",
                           "payload": {"settled_rule": body.settled_rule}})
        try:
            outcome = team_lifecycle.catch_up_settled_records(
                app.state.review_workflow, fresh, user, previous_rule=previous,
                request_id=payload_id, request_sha256=payload_sha)
        except Exception as exc:  # noqa: BLE001 - 档位已经改了：补写失败如实上报，不回滚
            logger.warning("settled rule changed but its catch-up failed: task=%s: %s",
                           info.task_id, exc)
            outcome = {"outcome": "failed", "error": f"{type(exc).__name__}: {exc}"}
        committed = outcome.get("outcome") == "committed"
        view["catch_up"] = {
            "committed": committed,
            "seals": [dict(item) for item in outcome.get("seals") or ()],
            "outcome": outcome.get("outcome"),
            "error": outcome.get("error"),
        }
    event = {"type": "team-role-changed", "reason": "settled-rule.changed",
             "task_id": info.task_id, "task_name": info.display_name}
    try:
        participant_ids = collaboration_mod.list_participant_ids(
            path, actor_user_id=user["user_id"], task_id=info.task_id)
    except (collaboration_mod.OwnerUnavailableError,
            collaboration_mod.CollaborationStoreCorruptError, PermissionError, ValueError):
        participant_ids = [user["user_id"]]  # 广播失败不回滚已经改好的档位
    for uid in participant_ids:
        BUS.publish(uid, event)
    # 开着的筛选页照「工作流变了」的现成通知重新取队列：换档和名单变化一样，
    # 会改每个人的待筛。只对团队任务发。
    if _task_is_team(fresh):
        _notify_team_workflow_changed(fresh, user, stage="screen", item_keys=(),
                                      change_kind="roster", reason="settled-rule.changed")
    return {**_settled_rule_view(task_id, user), **view}


@app.put("/api/tasks/{task_id}")
def update_task(
    task_id: str, body: TaskUpdateIn, user: dict = Depends(require_user)
) -> dict:
    info = _require_task_owner(task_id, user)
    try:
        if any(field is not None for field in (body.name, body.description, body.archived)):
            info = tasks_mod.update_task_metadata(
                task_id, DATA_DIR, name=body.name, description=body.description,
                archived=body.archived)
    except ValueError as exc:
        raise _bad(str(exc), 409) from exc
    return _task_payload(info)


def _sweep_trash_logged() -> None:
    """在任务列表、创建和删除成功响应发出后清扫过期回收站条目。

    清扫结果与异常只进入服务端日志。保留时长由 tasks_mod.sweep_trash 管理。
    """
    try:
        result = tasks_mod.sweep_trash(DATA_DIR)
    except Exception:  # noqa: BLE001  清扫绝不阻断业务触点
        logger.exception("回收站惰性清扫异常（忽略，触点请求不受影响）")
        return
    if result.get("disabled"):
        logger.info("回收站清扫：TTL=%s（<1，禁用自动清理=纯手工模式）",
                    result.get("ttl_days"))
    elif result.get("purged") or result.get("skipped"):
        logger.info("回收站清扫：彻底删除 %s 个、跳过 %s 个（TTL=%s 天）",
                    result.get("purged"), result.get("skipped"),
                    result.get("ttl_days"))


#: purge 确认串口径（契约 frontend_contract_2.1.5-task-delete.md）：
#: confirm = **规范任务 ID** 精确匹配（区分大小写；仅查询参数一种渠道）。
_PURGE_CONFIRM_EXPECTED = (
    "confirm 查询参数须与规范任务 ID 完全一致（区分大小写，不含引号）")


def _purge_confirm_error(info: tasks_mod.TaskInfo) -> HTTPException:
    """purge=true 但缺 confirm → 400 结构化（message_key，新增文案不裸奔）。"""
    return HTTPException(400, {
        "error_code": "purge_confirm_required",
        "message_key": "tasks.purge_confirm_required",
        "params": {"task_id": info.task_id, "expected": _PURGE_CONFIRM_EXPECTED},
        "detail": "彻底删除不可恢复，需在 confirm 查询参数中提供规范任务 ID 确认。",
        "message": "彻底删除不可恢复，需在 confirm 查询参数中提供规范任务 ID 确认。",
    })


def _purge_confirm_mismatch_error(info: tasks_mod.TaskInfo,
                                  confirm: str) -> HTTPException:
    """purge=true 且 confirm 不匹配规范 ID → 400 结构化（任务原样保留）。"""
    return HTTPException(400, {
        "error_code": "purge_confirm_mismatch",
        "message_key": "tasks.purge_confirm_mismatch",
        "params": {"task_id": info.task_id, "expected": _PURGE_CONFIRM_EXPECTED},
        "detail": "确认串与规范任务 ID 不匹配，已拒绝彻底删除（任务原样保留）。",
        "message": "确认串与规范任务 ID 不匹配，已拒绝彻底删除（任务原样保留）。",
    })


@app.delete("/api/tasks/{task_id}")
def delete_task(
    task_id: str,
    background_tasks: BackgroundTasks,
    purge: bool = False,
    confirm: str | None = None,
    user: dict = Depends(require_user),
) -> dict:
    info = _require_task_owner(task_id, user)
    # F1 彻底删除（契约 frontend_contract_2.1.5-task-delete.md）：purge=true
    # 必须携带 confirm=**规范任务 ID** 精确匹配（查询参数；DELETE 请求体在
    # 部分客户端会被剥掉，渠道写死查询参数）。**属主闸门先行**（非属主一律
    # 403，不向非属主泄露 confirm 口径），confirm 校验在其后：缺 → 400
    # tasks.purge_confirm_required；不匹配 → 400 tasks.purge_confirm_mismatch
    # ——两种 400 都发生在置删除标记/动目录之前，任务原样在位。
    if purge and confirm != info.task_id:
        if confirm is None:
            raise _purge_confirm_error(info)
        raise _purge_confirm_mismatch_error(info, confirm)
    # U5-P2/R6-S2：单进程部署下中间件对同任务并发只做引用计数，此前本进程
    # 持锁时 delete_task 照删不误——导入还在写库就能把任务目录搬进 .trash。
    # 顺序：①置「删除中」标记（中间件对后续一切请求——含 GET/导入——直接
    # 409）→ ②查在途写计数（DELETE 自身占 1，>1 说明还有导入/分析等写操作
    # 在跑；只读轮询不计入，不再误报）→ ③**排空在途读**（评审二轮实测回归：
    # 读请求持有 SQLite 文件句柄，未排空即 move 会在 Windows 上 os.rename
    # 失败→shutil.move 回退 copytree+rmtree→在打开的 .db 上半删原目录、
    # .trash 留全量副本、端点 500）→ ④真正 move。读排空有界：超时受控 409
    # （任务原样保留），绝不落入破坏性回退路径。purge 与普通删除走**同一套**
    # 属主校验与在途排空（一字不改），此后才分叉：普通=move 进 .trash；
    # purge=整目录清除不经 .trash（rename 到暂存+rmtree，见 tasks_mod.purge_task）。
    TaskLockMiddleware._begin_delete(info.task_id)
    try:
        _ranking_files_stand_aside(info)
        # 后台导入（custom_backend.import_jobs）：比对那几分钟不占任务目录，删除可以
        # 照常进行，它在写库前发现任务没了就停；正在往任务目录里写的那一段要等它写完，
        # 等不到就按在途写操作的规矩回 409（任务原样保留）。
        if not import_jobs.stand_aside(info.dir, TaskLockMiddleware.READ_DRAIN_TIMEOUT):
            raise _bad("任务有操作进行中（后台导入正在写入），请等待后再删除。", 409)
        inflight = TaskLockMiddleware.inflight(info.task_id)
        if inflight > 1:
            raise _bad(f"任务有操作进行中（{inflight - 1} 个写请求未完成），请等待后再删除。", 409)
        deadline = time.monotonic() + TaskLockMiddleware.READ_DRAIN_TIMEOUT
        directory_name = TaskLockMiddleware._url_task_key(task_id)
        while (TaskLockMiddleware.read_inflight(info.task_id, directory_name=directory_name) > 0
               or TaskLockMiddleware.list_readers() > 0
               # L-01：取锁前可见性预检（URL 键计数，按任务别名族归一）在途
               # 时不得 move——预检段的 task.json/collaboration.db 句柄未释放
               # 即 move 会重现 R6-S2 的 Windows 半删路径。按**本任务**等空
               # （r9 复审：整表等空会让无关任务的慢预检把本任务 DELETE
               # 拖满 5s 超时 409）。
               or TaskLockMiddleware.precheck_readers_for(info.task_id) > 0):
            # 本任务的列表读和创建任务的注册表扫描也必须排空。
            # 排不空时返回受控 409，并保留原目录。
            if time.monotonic() >= deadline:
                raise _bad("任务或任务列表仍有读取请求未完成，请稍后重试删除。", 409)
            time.sleep(0.02)
        # 任务库整理（custom_backend.library_compaction）：它动的是任务库，不占中间件的
        # 写计数。别的拒绝都过了、真的要动目录了，才请它在块与块之间停下来（排队里的
        # 当场停）——删除因为别的原因被拒时，整理照常做完。停不下来同样回 409。
        if not library_compaction_jobs.stand_aside(info.dir, TaskLockMiddleware.READ_DRAIN_TIMEOUT):
            raise _bad("任务有操作进行中（任务库正在后台整理），请等待后再删除。", 409)
        if purge:
            try:
                tasks_mod.purge_task(task_id, DATA_DIR)
            except tasks_mod.PurgePartialError as exc:
                # rename 已把目录移出注册表、暂存目录清理未竟：如实报告
                # 暂存目录名与剩余条目数（运维处置），受控 409。
                raise HTTPException(409, {
                    "error_code": "purge_partial",
                    "message_key": "tasks.purge_partial",
                    "params": {"staging": exc.staging.name,
                               "remaining": exc.remaining},
                    "detail": str(exc), "message": str(exc),
                }) from exc
            except OSError as exc:
                # 原子 rename 失败（如句柄未释放）：任务目录**原样保留**在
                # 注册表，绝不半删；受控 409。
                raise HTTPException(409, {
                    "error_code": "purge_busy",
                    "message_key": "tasks.purge_busy",
                    "params": {"reason": str(exc)},
                    "detail": f"任务目录正被占用，未能彻底删除（任务原样保留）：{exc}",
                    "message": f"任务目录正被占用，未能彻底删除（任务原样保留）：{exc}",
                }) from exc
            except ValueError as exc:
                raise _bad(str(exc), 409) from exc
        else:
            try:
                trash_path = tasks_mod.delete_task(task_id, DATA_DIR)
            except OSError as exc:
                cross_volume = exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17
                if cross_volume:
                    key = "tasks.trash_cross_volume"
                    message = "任务仍在原处。任务与回收站必须位于同一文件系统，请调整存储位置。"
                else:
                    key = "tasks.trash_move_failed"
                    message = "任务仍在原处。请检查任务占用和回收站访问权限后重试。"
                raise HTTPException(409, {"error_code": key.rsplit(".", 1)[-1],
                                          "message_key": key, "params": {},
                                          "detail": message, "message": message}) from exc
            except ValueError as exc:
                raise _bad(str(exc), 409) from exc
        # 目录已经挪走：这个任务没做完的后台导入如实标成「已中断」（只记在内存里，
        # 不再往那个目录写任何东西）。
        import_jobs.forget_task(info.dir)
        library_compaction_jobs.forget_task(info.dir)
    finally:
        TaskLockMiddleware._end_delete(info.task_id)
        _ranking_files_resume(info)
        import_jobs.resume(info.dir)
        _remembered_catalog_forget(info)
    background_tasks.add_task(_sweep_trash_logged)
    if purge:
        return {"deleted": True, "purged": True}
    return {"deleted": True, "trash": trash_path.name}


# ---------------------------------------------------------------------------
# 文献与导入
# ---------------------------------------------------------------------------

@app.get("/api/tasks/{task_id}/articles")
def list_articles(
    task_id: str,
    screener: str | None = None,
    include_duplicates: bool = False,
    user: dict = Depends(require_user),
) -> dict:
    info = _task_or_404(task_id)
    if _server_mode():
        owner = collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
        if owner is not None and owner["owner_user_id"] != user["user_id"]:
            owner_db = info.dir / f"{tasks_mod.slugify_screener(owner['owner_username'])}.db"
            own_db = info.dir / f"{tasks_mod.slugify_screener(user['username'])}.db"
            # 这位成员自己的库文件是空的：下面的同步会把它当成新库补齐表，看上去就像这个任务
            # 一篇文献都没有。先认出来，照实说「文件坏了，恢复原来的库文件」。
            unreadable_own = library_unreadable.empty_file_refusal(own_db)
            if unreadable_own is not None:
                raise unreadable_own
            # 负责人的库文件是空的：下面的目录同步一读它就落成服务器错误（500）。
            # 先认出来，照实说「文件坏了，恢复原来的库文件」——成员看到这句会去找
            # 负责人恢复库文件；这次读取不往坏文件里写一个字节。
            owner_refusal = library_unreadable.empty_file_refusal(owner_db)
            if owner_refusal is not None:
                raise owner_refusal
            if owner_db.is_file():
                from coscreen import review_workflow as store
                from custom_backend.shared_corpus import (ReservedScreenerCollisionError,
                                                          sync_shared_articles)
                # 决定列表带着文献目录的修订号以后：成员每打开一次文献列表都把属主的目录重写
                # 一遍的话，成员库的目录修订号跟着涨，页面就要白白把目录整份重新同步。
                # 属主的目录没变（修订号和上次同步时记下的相同）就不重写。修订号读不出来
                # （旧库里没有那张表、缺那一列、文件读不出来）就当不知道，照旧交给下面的
                # 同步去读写。开关 ``DECISIONS_VERSION`` 关着（总开关关着时也是）照原来的做法。
                owner_catalog_revision = None
                if runtime_switches.DECISIONS_VERSION:
                    try:
                        owner_catalog_revision = store.catalog_revision(owner_db)
                    except (sqlite3.DatabaseError, KeyError, TypeError, ValueError, IndexError):
                        owner_catalog_revision = None
                try:
                    # 同步往这个成员的库里写了属主的文献目录：这是一次写入。声明出来
                    # （custom_backend.task_writes），按写入失效的记住结果才知道。它只动了
                    # 成员的库、没动属主的：记一笔，只看属主库的记住结果不必为它重算。
                    # 同步自己说跳过了（属主的目录没变，回 None）时流水不为它前进；
                    # 真同步了（哪怕 0 行——负责人目录是空的，也建了库、写了同步标记）
                    # 都照算写了。
                    with task_writes.writing(info.task_id):
                        synced = sync_shared_articles(
                            info.dir, owner_username=owner["owner_username"],
                            member_username=user["username"],
                            catalog_revision=owner_catalog_revision,
                            initialize_member=lambda: _screener_db(info, user["username"]),
                        )
                        if synced is None:
                            task_writes.note_untouched()
                        else:
                            task_writes.note_member_library()
                except ReservedScreenerCollisionError:
                    # r6 #29：升级前已存在的撞名授权成员收敛为 409 撞名改名指引
                    # （修复前裸 ValueError -> 500）。
                    raise HTTPException(
                        409, {"error_code": "collaboration_reserved_name",
                              "message_key": "coding.collaboration_reserved_name", "params": {},
                              "details": "Username collides with the reserved collaboration database filename",
                              "message": COLLABORATION_RESERVED_NAME_MESSAGE})
                except HTTPException as exc:
                    # 同步没做成是因为这位成员自己的库文件读不出来：说「文件坏了，恢复原来的
                    # 库文件」，不说「目录同步暂不可用，稍后重试」。负责人自己的库文件读不
                    # 出来也一样照实说（params.libraries 说明是谁的库）；被占用等其余原因
                    # 照旧往上走。
                    unreadable_own = library_unreadable.own_library_refusal(own_db)
                    if unreadable_own is not None and exc.status_code == 503:
                        raise unreadable_own from exc
                    unreadable_owner = library_unreadable.own_library_refusal(owner_db)
                    if unreadable_owner is not None and exc.status_code == 503:
                        raise library_unreadable.unreadable_http(
                            params={"libraries": [str(owner["owner_username"])]}) from exc
                    raise
    db = _screener_db(info, screener or user["username"])
    articles = db_mod.list_articles(db, include_duplicates=include_duplicates)
    # IRL-1 B2/D1-32/F-E：撤回最后来源并选择归档的报告移出活动视图（历史读取
    # 仍经批次 occurrence 详情可用）。归档标记只写属主库，团队成员的库永远
    # 空集——成员视角必须按**属主库**的归档键过滤。读失败 = 未知：返回可重试
    # 503 storage_unavailable，绝不静默当作无归档（否则归档报告被放回）。
    _archived = _archived_report_keys_for_view(info, db, user)
    if _archived:
        articles = [a for a in articles if a.zotero_key not in _archived]
    review = db_mod.title_duplicate_review_progress(db)
    return {"articles": [_article_dump(a) for a in articles], "total": len(articles),
            "title_review_pending": review["pending_groups"],
            "title_review_progress": review}


async def _store_upload(upload: UploadFile, tmpdir: Path, idx: int) -> tuple[str, Path]:
    """收下一个上传文件：照导入原来的规矩检查（文件名、扩展名、大小、编码），过了才
    原样写到磁盘。不解析。返回 (清洗后的文件名, 落盘路径)。"""
    name = clean_upload_name(upload.filename or "", "import")
    data = await upload.read()
    check_extension(name, TEXT_EXTENSIONS)
    check_text_bytes(data)
    src = tmpdir / f"{idx}_{name}"  # 序号前缀防同名文件互相覆盖
    src.write_bytes(data)
    return name, src


def _parse_stored_upload(name: str, src: Path) -> list:
    """解析一个已经落盘的上传文件（后台导入用；同步导入在 _parse_upload_to_articles 里解析）。"""
    try:
        return parse_file(src)
    except ParseError as exc:
        raise _bad(f"解析失败（{name}）：{exc}") from exc


async def _parse_upload_to_articles(upload: UploadFile, tmpdir: Path, idx: int) -> tuple[str, list, Path]:
    """校验并把一个上传文件解析为 Article 列表（落盘到 tmpdir，调用方负责清理）。

    返回 (清洗后的文件名, 文章列表, 原件临时路径)；调用方负责清理 tmpdir。
    """
    name, src = await _store_upload(upload, tmpdir, idx)
    return name, _parse_stored_upload(name, src), src


_IMPORT_PROGRESS_DIR = Path(tempfile.gettempdir()) / "reviewflow_import_progress"


def _import_progress_path(job_id: str) -> Path:
    try:
        safe_id = str(uuid.UUID(job_id))
    except (ValueError, AttributeError) as exc:
        raise _bad("导入进度编号无效。", 400) from exc
    return _IMPORT_PROGRESS_DIR / f"{safe_id}.json"


def _set_import_progress(job_id: str | None, task_id: str, user_id: str,
                         phase: str, percent: int, **extra) -> None:
    if not job_id:
        return
    # 管线报的进度顺手记进内存（哪条线程报的都记）：别的任务的页面不读文件也看得到进行到哪了。
    import_jobs.note(job_id, phase, percent)
    path = _import_progress_path(job_id)
    payload = {"job_id": str(uuid.UUID(job_id)), "task_id": task_id,
               "user_id": user_id, "phase": phase,
               "percent": max(0, min(100, int(percent))), **extra}
    temp = path.with_suffix(f".{threading.get_ident()}.tmp")
    try:
        _IMPORT_PROGRESS_DIR.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    except OSError as exc:
        # Progress reporting must not interrupt an otherwise successful import.
        logger.debug("Unable to persist import progress %s: %s", job_id, exc)


def _fuzzy_progress(job_id: str | None, task_id: str, user_id: str,
                    stage: str, done: int, total: int,
                    start: int = 10, span: int = 85) -> None:
    if stage == "exact":
        percent = start
        phase = "exact"
    else:
        ratio = 1.0 if total <= 0 else min(1.0, done / total)
        percent = start + int(span * ratio)
        phase = "fuzzy"
    _set_import_progress(job_id, task_id, user_id, phase, percent,
                         completed=done, total=total)


def _keys_of(articles: list) -> set:
    return {a.zotero_key for a in articles}


def _stabilize_generated_import_keys(existing: list, incoming: list) -> None:
    """Keep legacy fallback keys when possible, while separating same-title rows.

    Generated ``auto-*`` values are storage identifiers, not evidence of a match.
    The source digest + row locator makes collision suffixes stable on re-import.
    U2-P5/#18：行身份优先 raw["_record_id"]（内容稳定、含 #N occurrence，
    不随文件字节漂移——「仅加一行注释的重导出」零新增）；旧 2.1.3 行无
    _record_id 时回退 _fallback_id 匹配（v2.1.3 逐字一致形态）。
    r8 #9：补 content_hash 身份层（与 CLI stabilize_conflicting_keys 分层
    对齐）——旧行只有 _fallback_id（2.1.3 形态）而重导出字节不同（_record_id
    同、_fallback_id 变）时，前两层落空，Web 曾生成新键插新行（CLI 沿用
    旧键零新增，双路径幂等口径分叉）。哈希命中叠加与 CLI 同口径的首作者/
    年份门（content_hash 只含 doi|title，同题异作者/异年是不同文献，不得
    静默沿用），不满足时落 base_key/后缀路径。
    """
    from coscreen.dedup import _first_authors_compatible  # noqa: SLF001  与 CLI 同一谓词，口径不分叉
    from coscreen.normalize import years_compatible

    occupied = {a.zotero_key for a in existing}
    existing_by_key: dict[str, object] = {}
    # 旧行可能只有 _fallback_id（2.1.3 形态）——双登记，命中任一即沿用其键
    key_by_identity: dict[str, str] = {}
    # content_hash（sha1(doi|title)，2.1.3 起持久化）-> 库内键（r8 #9）
    key_by_hash: dict[str, str] = {}
    for article in existing:
        raw = article.raw if isinstance(article.raw, dict) else {}
        identities = (str(raw.get("_record_id") or "").strip(),
                      str(raw.get("_fallback_id") or "").strip())
        for identity in identities:
            if identity and identity not in key_by_identity:
                key_by_identity[identity] = article.zotero_key
        content_hash = str(getattr(article, "content_hash", "") or "")
        if content_hash and content_hash not in key_by_hash:
            key_by_hash[content_hash] = article.zotero_key
        existing_by_key.setdefault(article.zotero_key, article)
    # 同批兄弟：content_hash -> 已处理的本批条目（IRL-1 D1-1 同批顺序无关）
    batch_by_hash: dict[str, object] = {}
    for article in incoming:
        if not article.raw.get("_generated_key"):
            continue
        raw = article.raw if isinstance(article.raw, dict) else {}
        base_key = str(article.raw.get("_fallback_key") or article.zotero_key)
        known_key = next(
            (key_by_identity[i] for i in
             (str(raw.get("_record_id") or "").strip(),
              str(raw.get("_fallback_id") or "").strip())
             if i and i in key_by_identity),
            None,
        )
        # r8 #9：content_hash 层（在 _record_id/_fallback_id 之后），带
        # CLI 同款首作者/年份门；不满足时视为未命中，落 base_key/后缀路径。
        # IRL-1（D1-1）：生成键自动复用还须「类型相容且载体相容」。同题同
        # 作者同年但 TY 不同（THES/JOUR）或期刊不同，只是**候选线索**，不再
        # 复用键：给该行独立键并留下 identity 复核提示，由 prepare 转为
        # awaiting_identity_review（不静默生成一份新报告）。
        hash_key = None
        if known_key is None:
            content_hash = str(getattr(article, "content_hash", "") or "")
            target = key_by_hash.get(content_hash) if content_hash else None
            if target is not None:
                db_art = existing_by_key.get(target)
                if db_art is not None and _first_authors_compatible(article, db_art):
                    from coscreen import review_identity as _identity  # noqa: PLC0415
                    # 类型/载体/年份任一项可证冲突 → 不复用键，转人工复核。
                    conflicts = _identity.publication_conflict_fields(article, db_art)
                    if conflicts:
                        raw["_identity_review_hint"] = {
                            "key": target,
                            "reason_codes": ["generated_key_publication_conflict"],
                            "conflict_fields": conflicts,
                        }
                    elif years_compatible(getattr(article, "year", None),
                                          getattr(db_art, "year", None)):
                        hash_key = target
        identity = str(raw.get("_record_id") or "").strip() \
            or str(raw.get("_fallback_id") or "").strip()
        if known_key:
            chosen = known_key
        elif hash_key:
            chosen = hash_key
        elif base_key not in occupied:
            chosen = base_key
        else:
            # IRL-1（D1-1/D1-2）：同批同内容但出版线索冲突（类型/载体/年份）
            # 的兄弟行同样不得「静默生成新键」——记下复核提示，由 prepare
            # 整组转为 awaiting_identity_review（组内有矛盾时整组待核）。
            sibling = batch_by_hash.get(str(getattr(article, "content_hash", "") or ""))
            if sibling is not None:
                from coscreen import review_identity as _identity  # noqa: PLC0415
                conflicts = _identity.publication_conflict_fields(article, sibling)
                if conflicts:
                    raw["_identity_review_hint"] = {
                        "key": sibling.zotero_key,
                        "reason_codes": ["generated_key_publication_conflict"],
                        "conflict_fields": conflicts,
                    }
            suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
            chosen = f"{base_key}-{suffix}"
            serial = 2
            while chosen in occupied:
                chosen = f"{base_key}-{suffix}-{serial}"
                serial += 1
        article.zotero_key = chosen
        occupied.add(chosen)
        if identity:
            key_by_identity[identity] = chosen
        content_hash = str(getattr(article, "content_hash", "") or "")
        if content_hash:
            batch_by_hash.setdefault(content_hash, article)


def _title_review_groups(exact_survivors: list, incoming_keys: set,
                         fuzzy_pairs: list | None = None) -> list[dict]:
    """Combine identical-title and fuzzy title/author links for human review."""
    eligible = exact_survivors
    articles_by_key = {article.zotero_key: article for article in eligible}
    parent = {key: key for key in articles_by_key}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[max(root_left, root_right)] = min(root_left, root_right)

    for group in find_title_candidate_groups(eligible):
        first_key = group[0].zotero_key
        for article in group[1:]:
            union(first_key, article.zotero_key)
    fuzzy_pairs = fuzzy_pairs or []
    for pair in fuzzy_pairs:
        if pair.kept_key in parent and pair.dup_key in parent:
            union(pair.kept_key, pair.dup_key)

    components: dict[str, list] = {}
    for key, article in articles_by_key.items():
        components.setdefault(find(key), []).append(article)

    fuzzy_keys = {key for pair in fuzzy_pairs for key in (pair.kept_key, pair.dup_key)}
    result = []
    for group in components.values():
        if len(group) < 2 or not any(a.zotero_key in incoming_keys for a in group):
            continue
        is_fuzzy = any(a.zotero_key in fuzzy_keys for a in group)
        members = []
        for article in group:
            raw = article.raw if isinstance(article.raw, dict) else {}
            def raw_value(*names):
                lowered = {str(k).lower(): v for k, v in raw.items()}
                for name in names:
                    value = lowered.get(name.lower())
                    if value not in (None, "", []):
                        return value
                return ""
            page_start = raw_value("start_page", "SP")
            page_end = raw_value("end_page", "EP")
            page_text = (f"{page_start}-{page_end}" if page_start and page_end
                         else raw_value("pages", "page", "start_page", "SP", "C7"))
            source_record = {k: v for k, v in raw.items() if not str(k).startswith("_")}
            members.append({
                "zotero_key": article.zotero_key,
                "title": article.title,
                "authors": article.authors,
                "year": article.year,
                "journal": article.journal,
                "volume": raw_value("volume", "VL"),
                "issue": raw_value("issue", "IS"),
                "pages": page_text,
                "doi": article.doi,
                "source_file": raw.get("source_file", ""),
                "imported_in_batch": article.zotero_key in incoming_keys,
                "match_kind": "fuzzy" if is_fuzzy else "title",
                "raw": source_record,
            })
        if is_fuzzy:
            digest = hashlib.sha256(
                "\0".join(sorted(a.zotero_key for a in group)).encode("utf-8")
            ).hexdigest()[:20]
            group_key = f"fuzzy:{digest}"
        else:
            group_key = normalize_title_candidate(group[0].title)
        result.append({
            "normalized_title": group_key,
            "members": members,
        })
    return result


def _exact_duplicate_metrics(report, incoming_keys: set | None = None,
                             previous_report=None) -> dict:
    hits = [p for p in report.exact_pairs
            if incoming_keys is None or p.dup_key in incoming_keys]
    groups = {p.kept_key for p in hits}
    previous_excess = (
        max(0, previous_report.total - previous_report.unique)
        if previous_report is not None else 0
    )
    return {
        # U1-P12：按记录去重计数（distinct dup_key）——同 DOI 且同键的一对
        # 重复行产生 exact_doi+exact_key 两条事件但只有 1 条记录，与
        # exact_duplicate_excess（total-unique 口径）一致，不再翻倍。
        "exact_match_hits": len({p.dup_key for p in hits}),
        "exact_duplicate_groups": len(groups),
        "exact_duplicate_excess": max(
            0, report.total - report.unique - previous_excess
        ),
    }


def _count_title_groups_with_incoming(groups: list[list], incoming_keys: set) -> tuple[int, int]:
    selected = []
    for group in groups:
        if len(group) > 1 and any(a.zotero_key in incoming_keys for a in group):
            selected.append(group)
    return len(selected), sum(len(g) - 1 for g in selected)


def _background_import_requested(in_background: bool) -> bool:
    """页面在表单里明说了「用后台的方式」，而且开关开着。老页面不带这个字段、开关
    关着，都是原来的同步做法。"""
    return bool(in_background and runtime_switches.IMPORT_IN_BACKGROUND
                and getattr(app.state, "start_background_import", None) is not None)


@app.post("/api/tasks/{task_id}/import")
async def import_articles(
    task_id: str, file: UploadFile = File(...), job_id: str | None = Form(default=None),
    source_id: str | None = Form(default=None), screener: str | None = None,
    search_run_id: str | None = Form(default=None),
    hold_for_replacement: bool = Form(default=False),
    in_background: bool = Form(default=False),
    user: dict = Depends(require_user),
) -> dict:
    source_ids = [source_id] if source_id else None
    if _background_import_requested(in_background):
        # 只收文件，立刻回 202 和任务号；解析、查重、写库在后台做（custom_backend.import_jobs）。
        return await app.state.start_background_import(task_id, user, [file], batch=False,
            source_ids=source_ids, job_id=job_id, screener=screener,
            search_run_id=search_run_id, hold_for_replacement=hold_for_replacement)
    return await app.state.review_imports.upload(task_id, user, [file], batch=False,
        source_ids=source_ids, job_id=job_id, screener=screener,
        search_run_id=search_run_id, hold_for_replacement=hold_for_replacement)


@app.post("/api/tasks/{task_id}/import-batch")
async def import_articles_batch(
    task_id: str, files: list[UploadFile] = File(...), job_id: str | None = Form(default=None),
    source_ids: str | None = Form(default=None), screener: str | None = None,
    search_run_id: str | None = Form(default=None),
    hold_for_replacement: bool = Form(default=False),
    in_background: bool = Form(default=False),
    user: dict = Depends(require_user),
) -> dict:
    try:
        selected_sources = json.loads(source_ids) if source_ids is not None else None
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "source_ids must be a JSON array aligned with files.") from exc
    if selected_sources is not None and not isinstance(selected_sources, list):
        raise HTTPException(400, "source_ids must be a JSON array aligned with files.")
    if _background_import_requested(in_background):
        return await app.state.start_background_import(task_id, user, files, batch=True,
            source_ids=selected_sources, job_id=job_id, screener=screener,
            search_run_id=search_run_id, hold_for_replacement=hold_for_replacement)
    return await app.state.review_imports.upload(task_id, user, files, batch=True,
        source_ids=selected_sources, job_id=job_id, screener=screener,
        search_run_id=search_run_id, hold_for_replacement=hold_for_replacement)


@app.get("/api/tasks/{task_id}/import-progress/{job_id}")
def import_progress(task_id: str, job_id: str,
                    user: dict = Depends(require_user)) -> dict:
    """Read-only import progress, stored in a temp file so API workers can share it."""
    _task_or_404(task_id)
    path = _import_progress_path(job_id)
    if not path.is_file():
        return {"job_id": job_id, "phase": "starting", "percent": 1}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"job_id": job_id, "phase": "starting", "percent": 1}
    if state.get("task_id") != task_id or state.get("user_id") != user["user_id"]:
        raise _bad("找不到此导入进度。", 404)
    return {key: value for key, value in state.items() if key != "user_id"}


@app.get("/api/tasks/{task_id}/title-duplicate-reviews")
def list_title_duplicate_reviews(
    task_id: str,
    screener: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    view: str = Query(default="attention", pattern="^(attention|all)$"),
    user: dict = Depends(require_user),
) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    groups, total = db_mod.list_title_duplicate_reviews(db, status=None if view == "all" else "pending", limit=limit, offset=offset)
    return {"groups": groups, "total": total, "offset": offset,
            "progress": db_mod.title_duplicate_review_progress(db),
            "undo_available": db_mod.title_duplicate_undo_available(db, user["username"])}


@app.post("/api/tasks/{task_id}/title-duplicate-reviews/{review_id}")
def decide_title_duplicate_review(
    task_id: str, review_id: str, body: TitleDuplicateDecisionIn,
    screener: str | None = None, user: dict = Depends(require_user),
) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        found = db_mod.decide_title_duplicate_review(
            db, review_id, body.decision, body.keeper_key, user["username"],
            member_keys=body.member_keys,
        )
    except ValueError as exc:
        raise _bad(str(exc), 400) from exc
    if not found:
        raise _bad("标题候选组不存在。", 404)
    tasks_mod.touch_task(info.task_id, DATA_DIR)
    # T1-F 小整改/D1-72：裁决回执的 screening 与 /progress 同口径；读失败
    # 不 503（写已成功），按旧口径快照 + archive_state_unknown。
    _screening, _arch_unknown = _receipt_progress(info, db, user)
    _payload = {"progress": db_mod.title_duplicate_review_progress(db),
                "screening": _screening,
                "undo_available": db_mod.title_duplicate_undo_available(db, user["username"])}
    if _arch_unknown:
        _payload["archive_state_unknown"] = True
    return _payload


@app.post("/api/tasks/{task_id}/title-duplicate-undo")
def undo_title_duplicate_review(
    task_id: str, screener: str | None = None, user: dict = Depends(require_user),
) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        restored = db_mod.undo_title_duplicate_review(db, user["username"])
    except ValueError as exc:
        raise _bad(str(exc), 409) from exc
    if not restored:
        raise _bad("没有可撤销的人工核验操作。", 404)
    tasks_mod.touch_task(info.task_id, DATA_DIR)
    # T1-F 小整改/D1-72：撤销回执同裁决口径。
    _screening, _arch_unknown = _receipt_progress(info, db, user)
    _payload = {"progress": db_mod.title_duplicate_review_progress(db),
                "screening": _screening}
    if _arch_unknown:
        _payload["archive_state_unknown"] = True
    return _payload


@app.get("/api/tasks/{task_id}/title-duplicate-reviews/export")
def export_title_duplicate_reviews(
    task_id: str, screener: str | None = None,
    user: dict = Depends(require_user),
) -> Response:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    groups, _ = db_mod.list_title_duplicate_reviews(
        db, status=None, limit=1_000_000, offset=0
    )
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "review_id", "status", "decision_by", "updated_at", "normalized_title",
        "keeper_key", "zotero_key",
        "imported_in_batch", "source_file", "title", "authors", "year", "journal",
        "volume", "issue", "pages", "doi", "original_record_json",
        # Member-level outcome: partial merges keep no group-level keeper_key.
        "member_role", "review_keeper", "merged_into_key",
    ])
    for group in groups:
        outcomes = db_mod.title_duplicate_member_roles(group)
        for member in group["members"]:
            role, merged_into = outcomes.get(member["zotero_key"], ("unreviewed", ""))
            # MM-05：公式注入防护（同仓其余 5 处 CSV 导出同款）——以 =/+/-/@/
            # Tab/CR 开头的字符串单元格补 ' 前缀；csv 引号转义不阻止 Excel
            # 解引号后按公式求值，跨用户场景（成员导入落属主库、属主导出）
            # 曾可注入。原始字节仍完整保留在 original_record_json 列。
            row = [
                group["review_id"], group["status"], group["decision_by"],
                group["updated_at"], group["normalized_title"],
                group["keeper_key"], member["zotero_key"],
                member["imported_in_batch"], member["source_file"], member["title"],
                member["authors"], member["year"], member["journal"],
                member["volume"], member["issue"], member["pages"], member["doi"],
                json.dumps(member["raw"], ensure_ascii=False),
                role, member.get("review_keeper", ""), merged_into,
            ]
            writer.writerow([
                ("'" + value if isinstance(value, str)
                 and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r"))
                 else value)
                for value in row
            ])
    data = ("\ufeff" + output.getvalue()).encode("utf-8")
    return _file_response(data, "text/csv; charset=utf-8", "title-duplicate-review.csv")


def _heal_import_history_owner(info: tasks_mod.TaskInfo, user: dict) -> None:
    """读取导入历史前的幂等自愈：先确认请求者是该任务的属主或参与者，再写。

    旧版任务包恢复把属主的历史键写成了库文件 slug。``require_user`` 已按
    同一判据拦过非参与者，这里在写之前再确认一次：协作库损坏或暂不可读时，
    desktop 模式的请求闸会按「可能参与者」放行读取，但那时核验不了身份，
    自愈一行都不写，读取照旧走各自的口径。普通用户名的历史键不会被改坏，
    没有历史库的任务也无从改起，这两类直接跳过。
    """
    if tasks_mod.slugify_screener(user["username"]) == user["username"]:
        return
    if not (info.dir / "import_history.sqlite3").is_file():
        return
    try:
        participant = _task_visible_to(info, user)
    except collaboration_mod.OwnerUnavailableError:
        # 含协作库永久损坏（CollaborationStoreCorruptError 是它的子类）。
        participant = False
    if participant:
        from custom_backend import task_package_api
        task_package_api.heal_import_history_owner(info, user)


@app.get("/api/tasks/{task_id}/import-history")
def list_import_history(
    task_id: str,
    screener: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: dict = Depends(require_user),
) -> dict:
    info = _task_or_404(task_id)
    _heal_import_history_owner(info, user)
    imports, next_offset = import_history_mod.list_imports(
        _import_history_db(info), task_id=task_id,
        screener=screener or user["username"],
        limit=limit, offset=offset,
    )
    # Original-file history remains durable; batch state comes from the owner
    # transaction so partial activation and crash-recovered imports stay honest.
    from contextlib import closing
    from coscreen import review_imports, review_workflow
    ctx = app.state.review_workflow.context(task_id, user)
    pending_import_records = 0
    if ctx.owner is not None:
        with closing(review_workflow.connect(ctx.owner_db, read_only=True)) as conn:
            if review_workflow.has_table(conn, "workflow_import_batches"):
                pending_import_records = conn.execute(
                    "SELECT COUNT(*) FROM workflow_source_records r WHERE r.state='staged' "
                    "AND NOT EXISTS(SELECT 1 FROM workflow_import_members m "
                    "JOIN workflow_import_batches b ON b.id=m.batch_id "
                    "WHERE m.record_id=r.id AND b.import_type='recovery')").fetchone()[0]
                for item in imports:
                    bid = item["result"].get("batch_id")
                    if bid:
                        try:
                            summary = review_imports.batch_summary(conn, bid)
                            summary["source_files"] = summary.pop("files")
                            item["result"].update(summary)
                            legacy_pending = conn.execute("SELECT 1 FROM title_duplicate_reviews WHERE status IN ('pending','undecided') LIMIT 1").fetchone()
                            item["result"]["screening_ready"] = not summary["staged"] and not summary["pending_candidate_groups"] and not legacy_pending
                        except KeyError:
                            # 批次还没写进属主库：这个进程正有一次后台导入在做这一行，它就还是
                            # 「准备中」（比对着、或者按最新的目录重算着）；其余的（导入没做完
                            # 就停了）照旧当失败。
                            if (item["result"].get("status") == "preparing"
                                    and import_jobs.working_on_history(task_id, item["id"])):
                                item["result"].update(screening_ready=False)
                            else:
                                item["result"].update(status="failed", screening_ready=False)
    return {"imports": imports, "next_offset": next_offset, "pending_import_records": pending_import_records}


def _import_original_removed(info, user: dict, import_ref: str, file_index: int) -> bool:
    """下载 410 判据：该文件的原件已被更正清理，或旧版本归档本就缺失。

    ``import_ref`` 既可能是工作流批次 id，也可能是独立历史库的导入 id
    （既有下载路径的历史命名沿用后者）。只按服务端文件定位，不借文件名
    推定归属；读失败按「不可判定」返回 False，保持既有 404 行为。
    """
    from contextlib import closing as _closing
    from coscreen import review_workflow as _workflow
    try:
        ctx = app.state.review_workflow.context(info.task_id, user)
    except HTTPException:
        return False
    if ctx.owner is None:
        return False
    batch_id, history_ref = import_ref, import_ref
    try:
        with _closing(_workflow.connect(ctx.owner_db, read_only=True)) as conn:
            row = conn.execute(
                "SELECT id,history_id FROM workflow_import_batches WHERE id=? OR history_id=?",
                (import_ref, import_ref)).fetchone()
            if row is not None:
                batch_id, history_ref = row[0], row[1]
            state = conn.execute(
                "SELECT m.archive_state FROM workflow_import_file_meta m "
                "WHERE m.batch_id=? AND m.file_index=?", (batch_id, file_index)).fetchone()
            located = state is not None or conn.execute(
                "SELECT 1 FROM workflow_import_files WHERE batch_id=? AND file_index=?",
                (batch_id, file_index)).fetchone() is not None
    except Exception:  # noqa: BLE001 - 判据不可得时退回既有 404
        return False
    if state is not None and state[0] in ("removed", "cleanup_pending", "missing"):
        return True
    # 工作流侧确实登记了这个文件、独立历史库里却已没有载荷（旧版修剪）。
    return located and _history_payload_missing(info, history_ref, file_index)


def _history_payload_missing(info, import_id: str, file_index: int) -> bool:
    """历史库里该 file 的载荷是否已不可用（D1-68/NF-5 口径统一）。

    判据与历史 id 下载路径（``import_history.get_import_file``）**同一口径**：
    只按**显式** ``archive_state`` 判（非 ``available`` 即已清理/缺失）或历史
    行确实不存在；**不按字节长度**判。0 字节但未标记的行是「本来就存了空载荷」
    的历史样例，两条路径都照原样返回（上传层本就拒空文件，此分支只为不误伤
    直呼存储层造出的合法零字节行）。

    读失败按「不可判定」返回 False，保持既有 404 行为。
    """
    from contextlib import closing as _closing
    path = _import_history_db(info)
    if not path.is_file():
        return False
    try:
        with _closing(import_history_mod._connect(path)) as conn:
            payload = conn.execute(
                "SELECT content IS NULL, archive_state FROM import_files "
                "WHERE import_id=? AND file_index=?",
                (import_id, file_index)).fetchone()
    except Exception:  # noqa: BLE001
        return False
    if payload is None:
        return True
    return bool(payload[0]) or (payload[1] or "available") != "available"


@app.get("/api/tasks/{task_id}/import-history/{batch_id}/files/{file_id}")
def download_import_file(
    task_id: str,
    batch_id: str,
    file_id: int,
    screener: str | None = None,
    user: dict = Depends(require_user),
) -> Response:
    info = _task_or_404(task_id)
    _heal_import_history_owner(info, user)
    found = import_history_mod.get_import_file(
        _import_history_db(info), task_id=task_id,
        screener=screener or user["username"], import_id=batch_id, file_index=file_id,
    )
    if found is None and _import_original_removed(info, user, batch_id, file_id):
        # IRL-1 B2（C07）：原件已被更正命令清理、或旧版本归档本就缺失——
        # 如实返回 410，不伪装成 404、也不静默当作可下载。
        raise HTTPException(410, {"code": "original_removed", "params": {
            "batch_id": batch_id, "file_id": file_id}})
    if found is None:
        raise _bad("导入原文件不存在。", 404)
    filename, content = found
    filename = clean_upload_name(filename, "import")
    ascii_name = filename.encode("ascii", "ignore").decode("ascii") or "import"
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": (
            f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, safe="")}'
        )},
    )


@app.get("/api/tasks/{task_id}/progress")
def progress(task_id: str, screener: str | None = None, user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    # 有人在看这个任务：任务库整理的管理员据此认「打开任务」（第一次、隔了一阵又来），
    # 在后台检查这间库要不要压缩；开关关着时这一行什么都不做。
    library_compaction_jobs.note_task_used(info, user)
    db = _screener_db(info, screener or user["username"])
    # 团队任务（读本人工作区）：三段读数与工作队列、保存门同一资格口径——按
    # 当前成员的工作角色、允许来源和实际决定计数，成员加入前已封存的报告同样
    # 计入；按键通道不可用时沿用下方的成员库读数（数值与旧版相同）。
    _scoped = None
    if not screener or screener == user["username"]:
        from custom_backend.team_progress import queue_member_progress, screening_stage_block
        _scoped = queue_member_progress(app.state.review_workflow, info, user, actor_db=db)
    if _scoped is not None:
        stage1 = screening_stage_block(_scoped["screen"])
        stage2 = screening_stage_block(_scoped["fulltext"])
        coding = _scoped["coding"]
    else:
        # IRL-1 T1-F/D1-72：活动视图口径——已归档报告（review_correction_report_archive）
        # 不计入任何当前数字；总数与已完成**同时**排除（不得出现 screened>total、
        # 「剩余 N 而队列为空」）。归档键按属主库读（成员视角同口径），读失败由
        # _archived_report_keys_for_view 抛 503 storage_unavailable，绝不静默放行。
        # 无归档键（空集）保持旧调用形状：行为逐字节不变。
        # 全文记为未获取的报告同口径：总数与已完成同时排除，另给篇数。
        _archived = _archived_report_keys_for_view(info, db, user)
        stage2 = _stage2_progress_with_retrieval(info, db, user, _archived)
        if _archived:
            from coscreen import review_corrections as _corrections
            stage1 = _corrections.get_progress_excluding(db, _archived)
        else:
            stage1 = db_mod.get_progress(db)
        if runtime_switches.PROGRESS_FROM_DECISIONS:
            # 编码队列只取键、不排顺序：进度是数出来的，与排好序的队列是同一批文献。
            coding = coding_mod.coding_progress_by_keys(db, owner_db=_coding_owner_db(info) or db,
                                                        excluded=_archived)
        elif _archived:
            _queue = [k for k in coding_mod.coding_queue(db) if k not in _archived]
            coding = coding_mod.coding_progress(db, owner_db=_coding_owner_db(info) or db,
                                                queue=_queue)
        else:
            coding = coding_mod.coding_progress(db, owner_db=_coding_owner_db(info) or db)
    return {
        "stage1": stage1,
        "stage2": stage2,
        "coding": coding,
        # 只读软判定：被关成员的筛选页据此渲染引导文案；读取永不因该开关被拦。
        "screening_enabled": _screening_allowed_for_read(info, user),
    }


# ---------------------------------------------------------------------------
# 初筛 / 复筛决策
# ---------------------------------------------------------------------------

def _trace_context(info, user, source="manual"):
    try:
        from coscreen.research_trace import TraceContext
    except Exception as exc:
        # Disabled users retain the ordinary save path if this optional module fails.
        # review67 L-01：legacy（无属主）任务 _coding_owner_db 返回 None，原集合
        # 直接纳 None 进 sqlite3.connect(None) → TypeError（非 sqlite3.Error，
        # 不被下方 503 兜底捕获，穿透成全局 500）。入集合前过滤 None；连接用
        # closing 显式关闭（with 语句对 sqlite3 连接只管事务不管关闭，遗留
        # 打开的句柄在 Windows 上会锁住库文件）。
        from contextlib import closing
        for path in {candidate for candidate in (_screener_db(info, user["username"]),
                                                _coding_owner_db(info))
                     if candidate is not None}:
            try:
                with closing(sqlite3.connect(path)) as conn:
                    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='trace_settings'").fetchone():
                        continue
                    row = conn.execute("SELECT status FROM trace_settings WHERE task_id=? AND actor_id=?",
                                       (info.task_id, str(user["user_id"]))).fetchone()
                    if row and row[0] == "recording":
                        raise HTTPException(503, "本次修改尚未保存。轨迹记录不可用，请重试或暂停记录后重新保存。") from exc
            except sqlite3.Error as db_exc:
                raise HTTPException(503, "本次修改尚未保存。无法确认轨迹记录状态。") from db_exc
        return None
    return TraceContext(task_id=info.task_id, actor_id=user["user_id"], source=source, request_id=user.get("_trace_request_id") or str(uuid.uuid4()))


def _decision_criterion(info, criterion):
    if criterion is None:
        return None
    from coscreen import protocol_versions
    with tasks_mod._task_json_lock(info.dir):
        raw = tasks_mod._read_task_json(info.dir) or {}
        try:
            current = protocol_versions.baseline(info.task_id, raw.get('protocol'))
        except ValueError as exc:
            raise _bad(str(exc), 409) from exc
        history = raw.get('protocol_history', [])
        if not isinstance(history, list):
            raise _bad('Protocol history is invalid.', 409)
        versions = [v for v in history if isinstance(v, dict) and v.get('version_id') == criterion.version_id]
        if current and current['version_id'] == criterion.version_id:
            versions.append(current)
        unique = {json.dumps(v, sort_keys=True, ensure_ascii=False) for v in versions}
        if len(unique) != 1:
            raise _bad('Protocol version is missing or inconsistent.', 409)
        version = json.loads(next(iter(unique)))
        try:
            version = protocol_versions.baseline(info.task_id, version)
        except ValueError as exc:
            raise _bad(str(exc), 409) from exc
        groups = version.get('criteria_clauses', {})
        matches = [(kind, clause) for kind in ('inclusion', 'exclusion')
                   for clause in groups.get(kind, [])
                   if isinstance(clause, dict) and clause.get('id') == criterion.clause_id]
        if len(matches) != 1 or not isinstance(matches[0][1].get('text'), str):
            raise _bad('Criterion does not belong to this protocol version.', 409)
        kind, clause = matches[0]
        return json.dumps({'version_id': criterion.version_id, 'clause_id': criterion.clause_id,
                           'kind': kind, 'text': clause['text']}, ensure_ascii=False, sort_keys=True)


def _decision_references(db, rows, table):
    from contextlib import closing
    table = {'decisions': 'decision_criteria', 'stage2_decisions': 'stage2_decision_criteria'}[table]
    with closing(db_mod._connect(db)) as conn:
        refs = dict(conn.execute(f'SELECT zotero_key, reference_json FROM {table}'))
    for row in rows:
        if row['zotero_key'] in refs:
            row['criterion'] = json.loads(refs[row['zotero_key']])
    return rows


def _save_decision_checked(db: Path, body: DecisionIn, saver, *, criterion=None, trace_context=None,
                           conn: sqlite3.Connection | None = None) -> None:
    if db_mod.has_pending_title_duplicate_review(db, body.zotero_key):
        raise _bad("请先完成该条目的标题重复核验，再进行文献初筛。", 409)
    try:
        # P16（C12 作者侧）：conn 为 team 窗口的 borrowed target 连接（A1 契约
        # ——校验/replay/undo 快照/journal/trace/业务 upsert 全落该连接，提交
        # 权归窗口）；缺省 None 保持旧 standalone saver 调用形状（零回归）。
        saver(db, body.zotero_key, body.decision, body.reason, body.notes,
              **({'criteria_reference': criterion} if criterion is not None else {}),
              **({'criterion_provided': True} if 'criterion' in body.model_fields_set else {}),
              **({"trace_context": trace_context} if trace_context is not None else {}),
              **({"conn": conn} if conn is not None else {}))
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        # 外键约束：zotero_key 不在 articles 表（防错库/伪造键）
        raise _bad("文献键不存在（请确认已导入该文献）。", 400) from exc


def _prepare_batch_preview(conn):
    # Triggers record every mutation, including undo and same-value updates.
    conn.execute("CREATE TABLE IF NOT EXISTS batch_decision_revisions (stage TEXT NOT NULL, zotero_key TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(stage,zotero_key))")
    conn.execute("CREATE TABLE IF NOT EXISTS batch_decision_previews (token TEXT PRIMARY KEY, task_id TEXT NOT NULL, actor_id TEXT NOT NULL, stage TEXT NOT NULL, zotero_key TEXT NOT NULL, source_id TEXT, revision INTEGER NOT NULL, expires REAL NOT NULL)")
    if "policy_version" not in {row[1] for row in conn.execute("PRAGMA table_info(batch_decision_previews)")}:
        conn.execute("ALTER TABLE batch_decision_previews ADD COLUMN policy_version INTEGER")
    # Fixed SQL: all trigger names, targets and stage labels are internal constants.
    statements = (
        "CREATE TRIGGER IF NOT EXISTS batch_rev_decisions_insert AFTER INSERT ON decisions BEGIN INSERT INTO batch_decision_revisions VALUES ('screen', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_decisions_update AFTER UPDATE ON decisions BEGIN INSERT INTO batch_decision_revisions VALUES ('screen', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_decisions_delete AFTER DELETE ON decisions BEGIN INSERT INTO batch_decision_revisions VALUES ('screen', OLD.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_decision_criteria_insert AFTER INSERT ON decision_criteria BEGIN INSERT INTO batch_decision_revisions VALUES ('screen', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_decision_criteria_update AFTER UPDATE ON decision_criteria BEGIN INSERT INTO batch_decision_revisions VALUES ('screen', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_decision_criteria_delete AFTER DELETE ON decision_criteria BEGIN INSERT INTO batch_decision_revisions VALUES ('screen', OLD.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_stage2_decisions_insert AFTER INSERT ON stage2_decisions BEGIN INSERT INTO batch_decision_revisions VALUES ('fulltext', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_stage2_decisions_update AFTER UPDATE ON stage2_decisions BEGIN INSERT INTO batch_decision_revisions VALUES ('fulltext', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_stage2_decisions_delete AFTER DELETE ON stage2_decisions BEGIN INSERT INTO batch_decision_revisions VALUES ('fulltext', OLD.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_stage2_decision_criteria_insert AFTER INSERT ON stage2_decision_criteria BEGIN INSERT INTO batch_decision_revisions VALUES ('fulltext', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_stage2_decision_criteria_update AFTER UPDATE ON stage2_decision_criteria BEGIN INSERT INTO batch_decision_revisions VALUES ('fulltext', NEW.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
        "CREATE TRIGGER IF NOT EXISTS batch_rev_stage2_decision_criteria_delete AFTER DELETE ON stage2_decision_criteria BEGIN INSERT INTO batch_decision_revisions VALUES ('fulltext', OLD.zotero_key, 1) ON CONFLICT(stage,zotero_key) DO UPDATE SET revision=revision+1; END",
    )
    for statement in statements:
        conn.execute(statement)


def _check_batch_preview(conn, body, stage, info, user, ctx):
    if not body.preview_token:
        return
    from coscreen import review_workflow as store
    row = conn.execute("SELECT task_id,actor_id,stage,zotero_key,source_id,revision,expires,policy_version FROM batch_decision_previews WHERE token=?", (body.preview_token,)).fetchone()
    if not row or tuple(row[:4]) != (info.task_id, str(user['user_id']), stage, body.zotero_key) or row[6] < time.time() or body.expected_policy_version is None or body.expected_policy_version != row[7]:
        raise _bad("预览已失效，请重新核对。", 409)
    current = conn.execute("SELECT revision FROM batch_decision_revisions WHERE stage=? AND zotero_key=?", (stage, body.zotero_key)).fetchone()
    if (current[0] if current else 0) != row[5]:
        raise _bad("判定已改变，请重新核对。", 409)
    source_id = row[4]
    if source_id is not None:
        inputs = getattr(ctx, "write_inputs", None)
        links = store.source_links(ctx.owner_db, conn=inputs.owner_conn if inputs is not None else None)
        if source_id not in (links.get(body.zotero_key) or {store.UNASSIGNED}) or source_id not in set(app.state.review_workflow.allowed_sources(ctx, stage)):
            raise _bad("来源范围已改变，请重新核对。", 409)


@app.post("/api/tasks/{task_id}/batch-decision-preview")
def batch_decision_preview(task_id: str, body: BatchDecisionPreviewIn, user: dict = Depends(require_user)) -> dict:
    from custom_backend.screening_read_service import authorized_queue_projection
    from coscreen import review_workflow as store
    from contextlib import closing
    if len(set(body.keys)) != len(body.keys) or any(not key or len(key) > 300 for key in body.keys):
        raise _bad("无效或重复的文献键。", 400)
    info = _task_or_404(task_id)
    _screening_gate(info, user)
    runtime = app.state.review_workflow
    with runtime.lock(info.task_id):
        with authorized_queue_projection(runtime, task_id, user, body.stage, body.source_id) as (ctx, rows, scope):
            if not set(body.keys).issubset({row['zotero_key'] for row in rows}):
                raise _bad("文献不在当前筛选范围内。", 409)
            actor_db, owner_db = ctx.actor_db, ctx.owner_db
            version = store.settings(owner_db)['version']
        with closing(db_mod._connect(actor_db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _prepare_batch_preview(conn)
            conn.execute("DELETE FROM batch_decision_previews WHERE expires < ?", (time.time(),))
            decision_sql = ("SELECT decision,exclusion_reason,notes,updated_at FROM decisions WHERE zotero_key=?" if body.stage == "screen" else "SELECT decision,exclusion_reason,notes,updated_at FROM stage2_decisions WHERE zotero_key=?")
            criterion_sql = ("SELECT reference_json FROM decision_criteria WHERE zotero_key=?" if body.stage == "screen" else "SELECT reference_json FROM stage2_decision_criteria WHERE zotero_key=?")
            items = []
            for key in body.keys:
                decision = conn.execute(decision_sql, (key,)).fetchone()
                revision = conn.execute("SELECT revision FROM batch_decision_revisions WHERE stage=? AND zotero_key=?", (body.stage, key)).fetchone()
                token = uuid.uuid4().hex + uuid.uuid4().hex
                conn.execute("INSERT INTO batch_decision_previews (token,task_id,actor_id,stage,zotero_key,source_id,revision,expires,policy_version) VALUES (?,?,?,?,?,?,?,?,?)", (token, info.task_id, str(user['user_id']), body.stage, key, body.source_id, revision[0] if revision else 0, time.time()+900, version))
                reference = conn.execute(criterion_sql, (key,)).fetchone()
                items.append({'zotero_key': key, 'decision': decision[0] if decision else None, 'reason': decision[1] if decision else '', 'notes': decision[2] if decision else '', 'updated_at': decision[3] if decision else None, 'criterion': json.loads(reference[0]) if reference else None, 'preview_token': token})
    return {'items': items, 'policy_version': version}


def _check_unreviewed(conn: sqlite3.Connection, body: DecisionIn, stage: str) -> None:
    if not body.require_unreviewed:
        return
    query = "SELECT 1 FROM decisions WHERE zotero_key=?" if stage == "screen" else "SELECT 1 FROM stage2_decisions WHERE zotero_key=?"
    if conn.execute(query,
                    (body.zotero_key,)).fetchone() is not None:
        raise _bad("该文献已有判定，请重新核对。", 409)


def _guarded_decision_save(conn, db, body, saver, *, stage, info, user, criterion):
    """Capture the journal row written by this save in the same transaction."""
    before = conn.execute("SELECT COALESCE(MAX(id), 0) FROM workspace_undo").fetchone()[0]
    _save_decision_checked(db, body, saver, criterion=criterion,
                           trace_context=_trace_context(info, user), conn=conn)
    rows = conn.execute(
        "SELECT id FROM workspace_undo WHERE id>? AND task_id=? AND actor_id=? "
        "AND stage=? AND zotero_key=? ORDER BY id",
        (before, info.task_id, str(user["user_id"]), stage, body.zotero_key),
    ).fetchall()
    if len(rows) > 1:
        raise RuntimeError("Unexpected multiple undo entries for one decision.")
    return rows[0][0] if rows else None


def _save_solo_decision(db, body, saver, *, stage, info, user, criterion, request_id, ctx):
    trace = _trace_context(info, user)
    if not body.require_unreviewed and not body.preview_token:
        _save_decision_checked(db, body, saver, criterion=criterion, trace_context=trace)
        task_writes.note_saved(stage, body.zotero_key)     # 只保存了这一个条目的决定
        return
    from contextlib import closing
    from custom_backend.workspace_undo_api import member_prepare_trace

    request_id, digest = member_request_fingerprint(request_id, body.model_dump(exclude_unset=True))
    member_prepare_trace(db, info.task_id, user["user_id"])
    with closing(db_mod._connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS screening_submission_receipts ("
            "task_id TEXT NOT NULL, actor_id TEXT NOT NULL, request_id TEXT NOT NULL, "
            "stage TEXT NOT NULL, digest TEXT NOT NULL, undo_entry_id INTEGER, PRIMARY KEY(task_id, actor_id, request_id))"
        )
        if "undo_entry_id" not in {r[1] for r in conn.execute("PRAGMA table_info(screening_submission_receipts)")}:
            conn.execute("ALTER TABLE screening_submission_receipts ADD COLUMN undo_entry_id INTEGER")
        identity = (info.task_id, str(user["user_id"]), request_id)
        row = conn.execute(
            "SELECT stage,digest,undo_entry_id FROM screening_submission_receipts "
            "WHERE task_id=? AND actor_id=? AND request_id=?", identity,
        ).fetchone()
        if row is not None:
            if tuple(row[:2]) != (stage, digest):
                raise _bad("该提交编号已用于另一项判定。", 409)
            task_writes.note_untouched()       # 重放已有的回执：这次什么也没写
            return row[2]
        _check_batch_preview(conn, body, stage, info, user, ctx)
        _check_unreviewed(conn, body, stage)
        entry_id = _guarded_decision_save(conn, db, body, saver, stage=stage, info=info, user=user, criterion=criterion)
        conn.execute("INSERT INTO screening_submission_receipts (task_id,actor_id,request_id,stage,digest,undo_entry_id) VALUES (?,?,?,?,?,?)",
                     (*identity, stage, digest, entry_id))
        task_writes.note_saved(stage, body.zotero_key)     # 只保存了这一个条目的决定
        return entry_id


#: 决定列表的版本号：票版本账本里两张决定表合用的计数牌现在的数（字面量语句）。
_ADVANCES_OF_LEDGER = "SELECT advances FROM team_vote_revision_meta WHERE singleton=1"

#: 文献目录的修订号：workflow_state 单行上的计数牌，articles 表每被改一次（更正、
#: 重新导入刷新、标重复、不经程序直接改库）触发器就加一。决定行上的标题是回话时
#: 从 articles 现读的，所以「没变」要看它（字面量语句）。
_CATALOG_REVISION_OF_STATE = "SELECT catalog_revision FROM workflow_state WHERE singleton=1"


def _decisions_version(db, table: str):
    """这间筛选员库此刻的决定版本、决定行数和目录修订，同一只读快照里读出。

    版本是票版本账本（coscreen.team_vote_ledger）的 advances 计数牌：两张决定表
    每被写一次就加一（页面存的、撤销、回导、不经程序直接改库都算）。读它走账本
    自己的完整校验；没装、装坏或读的时候出错都回 None。目录修订是 workflow_state
    单行上的计数牌，读不出来（表不在、出错）时是 None——目录读不出错不能把版本
    号也带成 None，另两个数照常给。
    """
    from contextlib import closing as _closing
    from coscreen import review_workflow as store
    from coscreen import team_vote_ledger
    try:
        if not db.is_file():
            return None, None, None
        with _closing(store.connect(db, read_only=True)) as conn:
            own = not conn.in_transaction
            if own:
                conn.execute("BEGIN")
            try:
                try:
                    catalog_row = conn.execute(_CATALOG_REVISION_OF_STATE).fetchone()
                    catalog = None if catalog_row is None or catalog_row[0] is None else int(catalog_row[0])
                except Exception:       # 目录读不出：只少这一项，别的不受影响
                    catalog = None
                if team_vote_ledger.ledger_state(conn) != "installed":
                    return None, None, catalog
                advances_row = conn.execute(_ADVANCES_OF_LEDGER).fetchone()
                if table == 'decisions':
                    count = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
                else:
                    count = conn.execute("SELECT COUNT(*) FROM stage2_decisions").fetchone()[0]
            finally:
                if own and conn.in_transaction:
                    conn.execute("ROLLBACK")
        return (None if advances_row is None else int(advances_row[0])), int(count), catalog
    except Exception:       # 账本没装、装坏、读取出错：版本给不出，不影响原来的回话
        return None, None, None


def _versioned_decisions(db, read_rows, table: str, since: int | None,
                         catalog_since: int | None = None):
    """决定列表的行、版本号、总数和目录修订；``rows`` 为 None 表示「没变」。

    开关 ``DECISIONS_VERSION`` 关着：照原来的做法回整份，``since`` 和
    ``catalog_since`` 都不看。开着：版本号是决定表那本账的计数牌，目录修订是
    文献目录的计数牌；请求带 ``since`` 且等于现在的版本号，并且带了
    ``catalog_since`` 且等于现在的目录修订时，连行都不读，回 (None, 版本号,
    现在的行数, 目录修订)。没带 ``catalog_since`` 的请求证明不了手上的标题
    是哪一版目录读出来的（老页面只比版本号），照旧回整份——目录修订自己都
    读不出来时例外：只比版本号。行和两个数必须对得上——行读完后再把两个数
    读一遍，任何一个变了（中间有人存了决定或改了题录）就把行和两个数整对
    重读；重读三遍还在变，就照实把最后一对交出去。版本读不出来：照旧回整份，
    version 是 null；目录读不出来：catalog 是 null，version 照常。
    """
    if not runtime_switches.DECISIONS_VERSION:
        rows = read_rows()
        return rows, None, len(rows), None
    version, total, catalog = _decisions_version(db, table)
    if version is None:
        rows = read_rows()
        return rows, None, len(rows), catalog
    if since is not None and since == version and (catalog is None or catalog_since == catalog):
        return None, version, total, catalog
    rows = None
    for _ in range(3):
        rows = read_rows()
        current, _count, current_catalog = _decisions_version(db, table)
        if current == version and current_catalog == catalog:
            return rows, version, len(rows), catalog
        version, catalog = current, current_catalog
    return rows, version, len(rows), catalog


@app.get("/api/tasks/{task_id}/decisions")
def list_decisions(task_id: str, screener: str | None = None, since: int | None = None,
                   catalog_revision: int | None = None,
                   user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    rows, version, total, catalog = _versioned_decisions(
        db, lambda: _decision_references(db, db_mod.list_decisions(db), 'decisions'),
        'decisions', since, catalog_revision)
    if rows is None:
        return {"decisions": [], "total": total, "version": version, "catalog_revision": catalog}
    titles = article_titles(db)
    payload = {
        "decisions": [{**r, "title": titles.get(r["zotero_key"], "")} for r in rows],
        "total": total,
    }
    if runtime_switches.DECISIONS_VERSION:
        payload["version"] = version      # 账本读不出来时是 null，其余照旧
        payload["catalog_revision"] = catalog   # 目录读不出来时是 null，其余照旧
    return payload


def _store_decision(task_id: str, body: DecisionIn, screener: str | None, x_request_id: str | None,
                    user: dict, *, stage: str):
    """保存一条决定：单条接口（POST /decisions、POST /stage2/decisions）和两个批量接口走的是同一段。

    ``stage`` 是 ``screen`` 或 ``fulltext``；``x_request_id`` 是这一条决定的请求编号（单条接口
    从 HTTP 头来，批量接口从条目里来）。权限、暂停 / 只读、maybe、训练闸、预览令牌、回执重放、
    撤销日志、团队任务的协作写入和通知都在这里，和单条接口原来写的一样；被拒时抛的也是原来
    那个 HTTPException。返回 ``(回执, 团队任务的头, info, db)``：回执是 ``{"saved": True}``，
    带了预览令牌或要求未判定的另有 ``undo_entry_id``。进度由调用方算。
    """
    screen = stage == "screen"
    info = _task_or_404(task_id)
    _screening_gate(info, user)
    if (body.require_unreviewed or body.preview_token) and (not x_request_id or (screener and screener != user["username"])):
        raise _bad("此提交需要请求编号及本人筛选库。", 400)
    criterion = _decision_criterion(info, body.criterion)
    db = _screener_db(info, screener or user["username"])
    runtime = app.state.review_workflow
    saver = db_mod.save_decision if screen else save_stage2
    if runtime.is_team(info.task_id):
        # P16（C12 作者侧）：真实 team 初筛保存经 P15 mutate——stage/key 由
        # 服务端路由代码导出（member_vote/screen + body.zotero_key），writer
        # 使用同一 ctx.write_inputs target（borrowed actor 连接）落真实
        # db_mod.save_decision；maybe/训练闸在窗口内以保留连接读取。
        # screener 伪装在此显式 403（solo 分支沿用既有口径）。
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "stage": stage,
                           "route": "decisions" if screen else "stage2-decisions",
                           # Keep the pre-upgrade fingerprint of a decision submitted without tags.
                           "body": {**body.model_dump(exclude={'criterion'} if 'criterion' not in body.model_fields_set else set()),
                                    "tags": None}})
        from custom_backend.workspace_undo_api import member_prepare_trace
        member_prepare_trace(_screener_db(info, user["username"]),
                             info.task_id, user["user_id"])

        def writer(ctx):
            conn = borrowed_target_conn(ctx)
            if ctx.actor_db.resolve() != db.resolve():
                raise HTTPException(403, "Screening is limited to your own workspace.")
            if screen:
                runtime.check_maybe(ctx, "screen", body.decision, body.zotero_key)
                # 2.1.5 W2 筛选训练 enforce_pass 闸（设计 §六）：与 W1 的 maybe 409 闸
                # 同入口共存（maybe 先拒、文案指训练；include/exclude 再判达标）。
                # 默认 false 零行为差异；负责人豁免；任何存储故障降级放行。
                blocked_set = pilot_screening_api.enforce_gate(ctx.info, user)
                if blocked_set is not None:
                    raise pilot_screening_api.enforce_error(blocked_set)
            else:
                runtime.check_maybe(ctx, "fulltext", body.decision)
            _check_batch_preview(conn, body, stage, ctx.info, user, ctx)
            _check_unreviewed(conn, body, stage)
            if body.require_unreviewed or body.preview_token:
                entry_id = _guarded_decision_save(conn, ctx.actor_db, body, saver,
                                                  stage=stage, info=ctx.info, user=user, criterion=criterion)
                return {"saved": True, "undo_entry_id": entry_id}
            _save_decision_checked(ctx.actor_db, body, saver,
                                   criterion=criterion,
                                   trace_context=_trace_context(ctx.info, user),
                                   conn=conn)
            return {"saved": True}
        # P24：信封感知接线（unknown→409 惯例、锁外 postcommit SSE、S3 头）。
        member_result, member_headers = _member_mutate_notified(
            runtime, info, user, op_name="member_vote", stage=stage,
            key=body.zotero_key,
            expected_version=body.expected_policy_version,
            request_id=payload_id, request_sha256=payload_sha,
            writer=writer, change_kind="vote")
    else:
        member_headers = {}
        with runtime.write_guard(task_id, user, stage, body.zotero_key,
                                               body.expected_policy_version) as workflow:
            if screen:
                runtime.check_maybe(workflow, "screen", body.decision,
                                              body.zotero_key, db=db)
                # 2.1.5 W2 筛选训练 enforce_pass 闸（设计 §六）：与 W1 的 maybe 409 闸
                # 同入口共存（maybe 先拒、文案指训练）；默认
                # false 零行为差异；负责人豁免；任何存储故障降级放行（可选模块不阻断）。
                blocked_set = pilot_screening_api.enforce_gate(info, user)
                if blocked_set is not None:
                    raise pilot_screening_api.enforce_error(blocked_set)
            else:
                runtime.check_maybe(workflow, "fulltext", body.decision)
            undo_entry_id = _save_solo_decision(db, body, saver, stage=stage, info=info,
                                user=user, criterion=criterion, request_id=x_request_id, ctx=workflow)
    tasks_mod.touch_task(info.task_id, DATA_DIR)
    _payload = {"saved": True}
    if body.require_unreviewed or body.preview_token:
        _payload["undo_entry_id"] = member_result.get("undo_entry_id") if runtime.is_team(info.task_id) else undo_entry_id
    return _payload, member_headers, info, db


def _decision_receipt(receipt: dict, member_headers: dict, info: tasks_mod.TaskInfo, db: Path,
                      user: dict, *, stage2: bool = False) -> dict | JSONResponse:
    """单条接口的回答：保存成功，带上进度；团队任务另带回执 / 幂等的头。"""
    # T1-F 小整改/D1-72：写回执进度与 /progress 同口径排除已归档报告；归档
    # 键读失败时写已成功、不得 503——按旧口径快照 + archive_state_unknown。
    # （复筛的回执同初筛口径，stage2 版。）
    _progress, _arch_unknown = _receipt_progress(info, db, user, stage2=stage2)
    _payload = {"saved": True, "progress": _progress}
    if "undo_entry_id" in receipt:
        _payload["undo_entry_id"] = receipt["undo_entry_id"]
    if _arch_unknown:
        _payload["archive_state_unknown"] = True
    if member_headers:
        # S3（P15 信封头透传）：真实 HTTP 响应携带回执/幂等头。
        return JSONResponse(_payload, headers=member_headers)
    return _payload


def _decision_batch(task_id: str, body: DecisionBatchIn, screener: str | None, user: dict, *, stage: str) -> dict:
    """一次提交多条决定：每一条都走单条接口那一段（``_store_decision``），一条被拒不影响别的条。

    请求本身不合法就整个拒、什么都不写：没登录、点名别人的筛选库（``require_user`` 对每条路由
    一样地回 403）、条数超限、重复的文献键、某一条的请求编号不是 UUID（和单条接口读 X-Request-ID
    时回同一句）、请求体形状不对（进不了这个函数）、不是这个任务的人。编号不对的 400 排在任务
    不存在的 404 和没有资格的 403 前面——单条接口也是这样：它的请求头在 ``require_user`` 里、
    查任务之前就核对了。"""
    keys = [item.body.zotero_key for item in body.items]
    if len(keys) > _DECISION_BATCH_MAX_ITEMS:
        raise _bad(f"一次最多提交 {_DECISION_BATCH_MAX_ITEMS} 条判定。", 400)
    if len(set(keys)) != len(keys):
        raise _bad("无效或重复的文献键。", 400)
    # 每一条的请求编号给研究轨迹用，单条接口用的是 X-Request-ID 请求头：那里不是 UUID 就回 400，
    # 是就写成规范形式再记。这里照它做。
    trace_ids = []
    for item in body.items:
        try:
            trace_ids.append(str(uuid.UUID(item.request_id)))
        except ValueError as exc:
            raise HTTPException(400, "X-Request-ID must be a UUID.") from exc
    info = _task_or_404(task_id)
    _screening_gate(info, user)
    results = []
    stored = None
    # 单条接口里，研究轨迹用的请求编号就是 X-Request-ID 请求头（``require_user`` 记在 user 里）。一次
    # 批量请求只有一个请求头，所以每一条改用它自己的请求编号（没有的照旧一条一个新编号）；不然几条
    # 决定共用一个编号，轨迹开着记录时从第二条起会被当成「同一个编号、内容不同」拒掉。
    trace_id_of_request = user.get("_trace_request_id")
    try:
        for index, item in enumerate(body.items):
            if item.request_id:
                user["_trace_request_id"] = trace_ids[index]
            else:
                user.pop("_trace_request_id", None)
            try:
                receipt, _member_headers, info, db = _store_decision(
                    task_id, item.body, screener, item.request_id, user, stage=stage)
            except HTTPException as exc:
                # 和单条接口被拒时给的一样：状态码，加上那个回答（{"detail": ...}）。
                results.append({"zotero_key": item.body.zotero_key, "request_id": item.request_id,
                                "saved": False, "status": exc.status_code, "error": {"detail": exc.detail}})
                continue
            results.append({"zotero_key": item.body.zotero_key, "request_id": item.request_id,
                            "saved": True, **receipt})
            stored = (info, db)
    finally:
        if trace_id_of_request is None:
            user.pop("_trace_request_id", None)
        else:
            user["_trace_request_id"] = trace_id_of_request
    info, db = stored or (info, _screener_db(info, screener or user["username"]))
    # 进度整批只算一次：和最后一条存完之后单条接口回答里的进度相同。
    _progress, _arch_unknown = _receipt_progress(info, db, user, stage2=stage == "fulltext")
    _payload = {"results": results, "progress": _progress}
    if _arch_unknown:
        _payload["archive_state_unknown"] = True
    return _payload


@app.post("/api/tasks/{task_id}/decisions")
def save_decision(task_id: str, body: DecisionIn, screener: str | None = None,
                  x_request_id: str | None = Header(default=None, max_length=128),
                  user: dict = Depends(require_user)) -> dict:
    _receipt, member_headers, info, db = _store_decision(task_id, body, screener, x_request_id, user, stage="screen")
    return _decision_receipt(_receipt, member_headers, info, db, user)


@app.post("/api/tasks/{task_id}/decisions/batch")
def save_decision_batch(task_id: str, body: DecisionBatchIn, screener: str | None = None,
                        ids: None = Depends(note_decision_batch_ids),
                        user: dict = Depends(require_user)) -> dict:
    """Save up to 50 decisions of the initial screening in one request; each one takes the path of
    POST /decisions, and one rejected item does not stop the others."""
    return _decision_batch(task_id, body, screener, user, stage="screen")


@app.get("/api/tasks/{task_id}/stage2/decisions")
def list_stage2(task_id: str, screener: str | None = None, since: int | None = None,
                catalog_revision: int | None = None,
                user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    rows, version, total, catalog = _versioned_decisions(
        db, lambda: _decision_references(db, list_stage2_decisions(db), 'stage2_decisions'),
        'stage2_decisions', since, catalog_revision)
    if rows is None:
        return {"decisions": [], "total": total, "version": version, "catalog_revision": catalog}
    titles = article_titles(db)
    payload = {
        "decisions": [{**r, "title": titles.get(r["zotero_key"], "")} for r in rows],
        "total": total,
    }
    # 历史照实保留；全文记为未获取的报告上留下的决定不计入当前统计，这里点名。
    unacquired = {r["zotero_key"] for r in rows} & _not_retrieved_report_keys_for_view(info, db, user)
    if unacquired:
        payload["not_counted"] = sorted(unacquired)
    if runtime_switches.DECISIONS_VERSION:
        payload["version"] = version      # 账本读不出来时是 null，其余照旧
        payload["catalog_revision"] = catalog   # 目录读不出来时是 null，其余照旧
    return payload


@app.post("/api/tasks/{task_id}/stage2/decisions")
def save_stage2_decision(task_id: str, body: DecisionIn, screener: str | None = None,
                         x_request_id: str | None = Header(default=None, max_length=128),
                         user: dict = Depends(require_user)) -> dict:
    _receipt, member_headers, info, db = _store_decision(task_id, body, screener, x_request_id, user, stage="fulltext")
    return _decision_receipt(_receipt, member_headers, info, db, user, stage2=True)


@app.post("/api/tasks/{task_id}/stage2/decisions/batch")
def save_stage2_decision_batch(task_id: str, body: DecisionBatchIn, screener: str | None = None,
                               ids: None = Depends(note_decision_batch_ids),
                               user: dict = Depends(require_user)) -> dict:
    """Save up to 50 decisions of the full-text screening in one request; each one takes the path
    of POST /stage2/decisions, and one rejected item does not stop the others."""
    return _decision_batch(task_id, body, screener, user, stage="fulltext")


# ---------------------------------------------------------------------------
# 主动学习（AI 排序）：排序 / 状态 / 设置
# ---------------------------------------------------------------------------

# 2.1.5 W6：第四类排序方式 cluster（近邻聚类）。唯一**不要求模型配置**的策略
# ——不训练、不读模型预设、不加载 sklearn、不写任何决定，只按题录文本
# 的词法相似度重排阅读顺序（coscreen/topic_order.py，与 ML 同一特征表示）。
_AL_STRATEGIES = ("max", "uncertainty", "mixed", "cluster")
_CLUSTER_STRATEGY = "cluster"


def _al_actor(screener, user):
    if screener and screener != user["username"]:
        raise HTTPException(403, "Machine Learning settings and labels are personal.")
    return user["username"]


def _save_al_settings(info, screener, settings):
    path = _al_settings_path(info, screener)
    fd, temp_name = tempfile.mkstemp(prefix="al-settings-", suffix=".json", dir=info.dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name): os.unlink(temp_name)


def _personal_al_profile(info, screener):
    stored = _load_al_settings(info, screener).get("profile")
    if stored is not None: return stored
    # Old task-wide preferences apply only to the verified owner until saved personally.
    owner = collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
    return _task_al_profile(info) if owner and owner["owner_username"] == screener else None


def _al_settings_path(info: tasks_mod.TaskInfo, screener: str) -> Path:
    """任务 + 筛选员 -> ``{task_dir}/al_settings_{slug}.json``（白名单校验）。"""
    slug = tasks_mod.slugify_screener(screener)
    path = info.dir / f"al_settings_{slug}.json"
    if not is_within(path, info.dir):
        raise _bad("非法筛选员名。", 400)
    return path


def _load_al_settings(info: tasks_mod.TaskInfo, screener: str) -> dict:
    """读 AL 设置（缺省取 coscreen.config）；形状非法的文件按默认值兜底。"""
    settings: dict = {
        "strategy": config.AL_DEFAULT_STRATEGY,
        "seed": int(config.AL_SEED),
        "min_labeled": int(config.AL_MIN_LABELED),
        "stop_threshold": int(config.AL_STOP_STREAK_EXCLUDE),
        "reorder_interval": int(config.AL_REORDER_INTERVAL),
    }
    path = _al_settings_path(info, screener)
    if path.exists():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = None
        if isinstance(stored, dict):
            if stored.get("profile") in {"legacy", "tuned", "cjk", "svm"}:
                settings["profile"] = stored["profile"]
            if stored.get("strategy") in _AL_STRATEGIES:
                settings["strategy"] = stored["strategy"]
            try:
                settings["seed"] = int(stored["seed"])
            except (KeyError, TypeError, ValueError):
                pass
            # Training readiness is system-managed, including for legacy tasks.
            interval = stored.get("reorder_interval")
            if type(interval) is int and 1 <= interval <= 1000:
                settings["reorder_interval"] = interval
            try:
                settings["stop_threshold"] = max(0, int(stored["stop_threshold"]))
            except (KeyError, TypeError, ValueError):
                pass
    return settings


def _al_stop_payload(db: Path, stop_threshold: int) -> dict:
    """停止建议：按时间先后取决策值 -> 尾部连续排除数 -> 是否建议暂停。

    开关 ``PROGRESS_FROM_DECISIONS`` 打开时，尾部连续排除数直接在决定表上数，
    不把全部决定读出来排序；结论与 ``al_current_streak`` 相同。
    """
    if runtime_switches.PROGRESS_FROM_DECISIONS:
        streak = db_mod.count_trailing_excludes(db)
    else:
        chrono = [str(r["decision"]) for r in db_mod.list_decisions_chrono(db)]
        streak = al_current_streak(chrono)
    return {
        "streak": streak,
        "threshold": int(stop_threshold),
        "suggest": al_suggest_stop(streak, int(stop_threshold)),
    }


def _al_n_labeled(db: Path) -> int:
    """可用标签数（include + exclude；maybe 不参与训练）。"""
    if runtime_switches.PROGRESS_FROM_DECISIONS:
        return db_mod.count_labeled(db)
    return sum(
        1 for r in db_mod.list_decisions(db)
        if r["decision"] in ("include", "exclude")
    )


# ---- 2.1.5 W6：近邻聚类排序（cluster）的接入层 ----
# 计算全在 coscreen/topic_order.py（纯函数、零 IO、零联网、零模型）；本段只负责
# 「按题录组装文本 → 取排序 → 只把顺序填回既有载荷」。任何异常都退回基准顺序
# （导入序）：排序是阅读便利，绝不能把队列变成 500。

def _topic_vectors(articles, keys):
    """按 ``keys`` 顺序取题录文本并向量化（与 ML 同一 TfidfVectorizer 特征）。"""
    from coscreen import topic_order

    by_key = {article.zotero_key: article for article in articles}
    texts = []
    for key in keys:
        article = by_key.get(key)
        texts.append(
            "" if article is None
            else topic_order.topic_text(
                article.title, article.abstract,
                # 现库 Article 无独立关键词字段（coscreen/models.py）；如原生
                # 记录里带了 keywords，一并计入题录文本。
                _topic_keywords(article.raw),
            )
        )
    return dict(zip(keys, topic_order.vectorize(texts)))


def _topic_keywords(raw) -> str:
    """原生记录中的关键词（若有）：list/tuple/str 均拼接为空格串，其余为空。"""
    if not isinstance(raw, dict):
        return ""
    value = raw.get("keywords")
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(v for v in value if isinstance(v, str))
    return ""


def _topic_cluster_order(articles, decided_keys, seed, keys):
    """聚类重排 ``keys``；出错或结果不是排列时退回原序（永不抛给调用方）。"""
    from coscreen import topic_order

    base = list(keys)
    try:
        vectors = _topic_vectors(articles, base)
        order = topic_order.cluster_order(vectors, decided_keys, seed, base)
    except Exception:  # noqa: BLE001 — 排序失败不得中断队列（失败优雅降级）
        logger.warning("topic cluster ordering failed; keeping base order",
                       exc_info=True)
        return base
    if len(order) != len(base) or sorted(order) != sorted(base):
        logger.warning("topic cluster ordering returned a non-permutation; "
                       "keeping base order")
        return base
    return order


def _cluster_queue_order(ctx, stage, keys):
    """工作队列排序钩子（2.1.5 W6）：该筛员策略为 cluster 时重排复筛队列。

    只对 ``fulltext`` 生效——初筛/首页的 AI 顺序由 ``/al/rank`` 下发、前端按
    已决冻结合并；复筛队列没有 AI 模式，故在这里接同一套聚类顺序（设计
    §二.5“同一策略枚举天然适用于复筛队列”）。其他阶段/策略返回 ``None``，
    队列保持既有导入序（W6 之前的行为逐位不变）。
    """
    if stage != "fulltext" or len(keys) <= 1:
        return None
    try:
        settings = _load_al_settings(ctx.info, ctx.user["username"])
        if settings["strategy"] != _CLUSTER_STRATEGY:
            return None
        articles = db_mod.list_articles(ctx.actor_db, include_duplicates=True)
        decided = {
            r["zotero_key"] for r in list_stage2_decisions(ctx.actor_db)
            if r["decision"] in ("include", "exclude")
        }
        return _topic_cluster_order(articles, decided, settings["seed"], list(keys))
    except Exception:  # noqa: BLE001 — 队列读取绝不因排序失败而 500
        logger.warning("full-text queue cluster ordering failed; base order kept",
                       exc_info=True)
        return None


# ---- 排序：在记住的词数上算（coscreen.al.kept_words），在后台算 ------------------
# 两个开关（coscreen.runtime_switches）：RANKING_FROM_KEPT_WORDS 管怎么算——每段文本
# 只分一次词，结果按文本记住，重排用整批运算做，和现算逐位相同；RANKING_IN_BACKGROUND
# 管在哪算——决定变了以后在后台重算，请求立即返回上一次算好的顺序
# （custom_backend.ranking_jobs）。都关着就是原来的做法：请求里现算，等算完才返回。

#: 排序模式的重排在后台算、按版本记住。
ranking_jobs = RankingJobs()

#: 主题聚类行数多的时候先给前面的这么多条；之后每回最多走这么久（秒），走不完的过一会儿接着走。
_CLUSTER_HEAD = 60
_CLUSTER_SECONDS = 20.0

#: 带 ``wait=1`` 的重排请求最多等这么久（秒）。
_AL_RANK_WAIT_SECONDS = 25.0

#: 每个任务记分词结果的地方（coscreen.al.kept_words.KeptWords），进程里只留最近用过的几个。
_KEPT_WORDS: dict[str, KeptWords] = {}
_KEPT_WORDS_LOCK = threading.Lock()


def _al_kept_words(info: tasks_mod.TaskInfo) -> KeptWords:
    from coscreen.al.kept_words import KeptWords, kept_words_path

    path = str(kept_words_path(info.dir))
    with _KEPT_WORDS_LOCK:
        kept = _KEPT_WORDS.get(path)
        if kept is None:
            if len(_KEPT_WORDS) >= 8:
                _KEPT_WORDS.pop(next(iter(_KEPT_WORDS)))
            kept = _KEPT_WORDS[path] = KeptWords(path)
        return kept


def _al_rank_words(info: tasks_mod.TaskInfo) -> KeptWords | None:
    """记分词结果的地方，给排序器在记住的词数上算。

    开关关着时是 ``None``：照原来的做法现算。记住的词数按文本的内容认，文献库是哪一份、
    什么版本都不用管。
    """
    if not runtime_switches.RANKING_FROM_KEPT_WORDS:
        return None
    return _al_kept_words(info)


def _ranking_files_stand_aside(info: tasks_mod.TaskInfo) -> None:
    """挪走任务目录之前调用（删除任务、彻底删除）。

    算排序的后台线程往任务目录里写两个文件：分词结果 ``word_counts.cache``（写完就
    关）和上一版排序 ``al_rank_<筛选员>.json``。让它让开：等文件写完关了，之后不再
    打开这个目录里的文件、不再往里写——不然 Windows 上目录挪不动。挪完了或者没挪成，
    都要再调 :func:`_ranking_files_resume`。
    """
    if runtime_switches.RANKING_FROM_KEPT_WORDS:
        from coscreen.al import kept_words

        kept_words.stand_aside(info.dir, TaskLockMiddleware.READ_DRAIN_TIMEOUT)
    if runtime_switches.RANKING_IN_BACKGROUND:
        from custom_backend.ranking_jobs import stand_aside

        stand_aside(info.dir, TaskLockMiddleware.READ_DRAIN_TIMEOUT)


def _ranking_files_resume(info: tasks_mod.TaskInfo) -> None:
    """任务目录又可以用了（没删成，或者之后从回收站恢复）；删掉了的话，给它记的排序结果都不要了。"""
    if runtime_switches.RANKING_FROM_KEPT_WORDS:
        from coscreen.al import kept_words

        kept_words.resume(info.dir)
    if runtime_switches.RANKING_IN_BACKGROUND:
        from custom_backend.ranking_jobs import resume

        resume(info.dir, ranking_jobs)


def _remembered_catalog_forget(info: tasks_mod.TaskInfo) -> None:
    """任务目录已经不在了（删除成了、彻底删除了）：给它记的文献目录、文献列表都不要了。"""
    if not os.path.isdir(info.dir):
        forget_remembered_catalog(info.dir)
        forget_remembered_lists(info.dir)


def _al_profile_of(info: tasks_mod.TaskInfo, screener_name: str, settings: dict) -> str | None:
    """这次重排用的模型预设；主题聚类不用模型，是 ``None``。"""
    if settings["strategy"] == _CLUSTER_STRATEGY:
        return None
    return _personal_al_profile(info, screener_name)


#: 排序算法的代号：算法改了就加一。记着的顺序是按算法算的，算法换了、数据没换，旧顺序
#: 不能再当成最新的。
_AL_RANK_METHOD = 1


def _al_rank_version(db: Path, settings: dict, profile: str | None) -> str | None:
    """排序要认的这一版数据：一串摘要（文献目录的版本、未结的标题复核、全部决定的摘要、
    排序设置、算法代号）。

    决定存了改了撤了、文献增删改了、标题复核定了、策略种子阈值预设换了，摘要就变。文献
    目录的版本靠不住、或者库读不了时是 ``None``：说不准是哪一版，只能现算。
    """
    try:
        stamp, digest = db_mod.ranking_version(db)
    except sqlite3.Error:
        return None
    if stamp is None:
        return None
    summary = json.dumps([stamp, digest, settings["strategy"], settings["seed"],
                          settings["min_labeled"], profile, _AL_RANK_METHOD], ensure_ascii=False)
    return hashlib.sha256(summary.encode("utf-8")).hexdigest()


def _al_candidates(articles, db: Path) -> list[str]:
    """主题聚类要排的那段，按导入顺序：未筛（没有决定）或 maybe。

    候选的口径和排序器一样。已决键由前端按原序冻结在队列前段，所以这里只排候选段——
    遍历顺序与“已决冻结 + 未决段重排”完全等价（冻结位不改变遍历序列）。
    """
    decisions = {r["zotero_key"]: r["decision"] for r in db_mod.list_decisions(db)}
    return [article.zotero_key for article in articles
            if decisions.get(article.zotero_key) not in ("include", "exclude")]


def _cluster_matrix(kept: KeptWords, articles, candidates):
    """主题聚类用的相似度矩阵，在记住的词数上建（coscreen.topic_order.matrix_from_counts）。

    每条候选文献一行，行号就是它在 ``candidates`` 里的位置。做不了返回 ``None``，
    调用方照原来的做法现算。
    """
    import numpy as np

    from coscreen import topic_order
    from coscreen.al.features import TfidfVectorizer
    from coscreen.al.kept_words import FolderSetAside

    try:
        by_key = {article.zotero_key: article for article in articles}
        ordered = list(by_key)
        counted = kept.counts(
            [topic_order.topic_text(by_key[key].title, by_key[key].abstract,
                                    _topic_keywords(by_key[key].raw)) for key in ordered],
            TfidfVectorizer(), "topic")
        row_of = {key: row for row, key in enumerate(ordered)}
        rows = np.array([row_of[key] for key in candidates], dtype=np.int64)
        return topic_order.matrix_from_counts(counted.take(rows).in_first_appearance_order())
    except FolderSetAside:
        raise                           # 任务目录要挪走了：不算了
    except Exception:  # noqa: BLE001 — 排序失败不得中断队列：退回现算
        logger.warning("topic cluster ordering on kept words failed; counting again",
                       exc_info=True)
        return None


def _cluster_keys(candidates, going) -> list[str] | None:
    """遍历的结果换回文献的键；不是候选键的一个排列就当没做成。"""
    order = [candidates[row] for row in going.order()]
    if sorted(order) != sorted(candidates):
        logger.warning("topic cluster ordering on kept words is not a permutation; "
                       "counting again")
        return None
    return order


def _cluster_order_on_words(kept: KeptWords, articles, candidates, seed: int):
    """主题聚类在记住的词数上整个走一遍，给出顺序；做不了返回 ``None``。"""
    from coscreen import topic_order

    matrix = _cluster_matrix(kept, articles, candidates)
    if matrix is None:
        return None
    going = topic_order.Walking(matrix, int(seed))
    going.go(matrix)
    return _cluster_keys(candidates, going)


def _al_rank_order(info: tasks_mod.TaskInfo, db: Path, screener_name: str, settings: dict,
                   kept: KeptWords | None = None) -> dict:
    """算一版排序里「顺序」的那部分，整个算完。停止建议每次请求现读，不在这里。

    ``kept`` 是记分词结果的地方（在记住的词数上算），不给就是原来的做法。
    """
    articles = db_mod.list_articles(db, include_duplicates=False)
    decisions = {
        r["zotero_key"]: r["decision"] for r in db_mod.list_decisions(db)
    }
    if settings["strategy"] == _CLUSTER_STRATEGY:
        candidates = _al_candidates(articles, db)
        order = (None if kept is None else
                 _cluster_order_on_words(kept, articles, candidates, settings["seed"]))
        if order is None:
            order = _topic_cluster_order(articles, (), settings["seed"], candidates)
        return {
            "available": True,
            "n_labeled": _al_n_labeled(db),
            "strategy": _CLUSTER_STRATEGY,
            "seed": int(settings["seed"]),
            "order": [{"zotero_key": key, "score": None} for key in order],
        }
    profile = _personal_al_profile(info, screener_name)
    if profile is not None:
        from coscreen.al.profiles import PROFILES

        if profile not in PROFILES:
            raise _bad(f"任务保存的 AI 模型预设无效：{profile}", 409)
    ranker = ActiveLearningRanker(
        strategy=settings["strategy"],
        seed=settings["seed"],
        min_labeled=settings["min_labeled"],
        profile=profile,
    )
    try:
        result = ranker.rank(articles, decisions, kept_words=kept)
    except ValueError as exc:
        # svm/cjk 预设 + 单类训练标签：用户补齐标签即可恢复 → 400。
        # isinstance 精确匹配（不吞 rank 路径其他 ValueError）；符号缺失
        # （svm.py 回退）时原样放行，红证以 500 形态干净复现。
        if SingleClassTrainingError is not None and isinstance(
                exc, SingleClassTrainingError):
            raise _bad(str(exc)) from exc
        raise
    if result is None:
        return {
            "available": False,
            "reason": "not_enough_labels",
            "n_labeled": _al_n_labeled(db),
            "strategy": settings["strategy"],
            "seed": int(settings["seed"]),
            "order": [],
        }
    return {
        "available": True,
        "n_labeled": result.n_labeled,
        "strategy": result.strategy,
        "seed": result.seed,
        "order": [
            {"zotero_key": k, "score": float(result.scores.get(k, 0.0))}
            for k in result.order
        ],
    }


def _al_rank_payload(db: Path, settings: dict, part: dict, *, pending: bool = False) -> dict:
    """一次重排请求的回答：算好的那部分，加上每次请求都现读的停止建议。"""
    payload = {
        "available": part["available"],
        "n_labeled": part["n_labeled"],
        "reorder_interval": settings["reorder_interval"],
        "min_labeled": int(settings["min_labeled"]),
        "strategy": part["strategy"],
        "seed": part["seed"],
        "order": part["order"],
        "stop_suggestion": _al_stop_payload(db, settings["stop_threshold"]),
    }
    if "reason" in part:
        payload["reason"] = part["reason"]
    if "complete" in part:
        payload["complete"] = part["complete"]
    if pending:
        payload["pending"] = True
    return payload


def _al_rank_here(info: tasks_mod.TaskInfo, db: Path, screener_name: str,
                  settings: dict) -> dict:
    """在请求里现算（开关关着，或者说不准是哪一版数据）。

    算的时候任务目录正好要挪走（删除任务）：按删除中的口径回绝，和任务锁中间件的
    那句话一样。
    """
    from coscreen.al.kept_words import FolderSetAside

    try:
        return _al_rank_order(info, db, screener_name, settings, _al_rank_words(info))
    except FolderSetAside:
        raise _bad("任务正在被删除，请稍后重试。", 409) from None


def _al_rank_now(task_id: str, screener: str | None, user: dict) -> dict:
    """开关关着时的做法，和原来一样：在请求里现算，等算完才返回。"""
    info = _task_or_404(task_id)
    screener_name = _al_actor(screener, user)
    db = _screener_db(info, screener_name)
    settings = _load_al_settings(info, screener_name)
    return _al_rank_payload(db, settings, _al_rank_here(info, db, screener_name, settings))


def _al_rank_compute(task_id: str, screener: str | None, user: dict, publish,
                     identity: str | None = None) -> tuple:
    """后台算一版：算的时候把数据重新读一遍。

    返回（算的是哪一版，算出来的那部分）。主题聚类一次走不完时后面再跟一个「接着走」
    的函数，见 :func:`_cluster_order_in_background`。算的时候任务目录正好要挪走
    （删除任务）：这一回什么都没算出来，第二项是 ``None``，手里有的照旧留着。
    排序设置换过了（和请求时的设置指纹 ``identity`` 对不上）也是这样：这一份是按原来
    的设置要的，按新设置的请求另算；不把新设置的顺序记到原来的设置名下。
    """
    from coscreen.al.kept_words import FolderSetAside

    info = _task_or_404(task_id)
    screener_name = _al_actor(screener, user)
    db = _screener_db(info, screener_name)
    settings = _load_al_settings(info, screener_name)
    profile = _al_profile_of(info, screener_name, settings)
    if (identity is not None
            and ranking_jobs.settings_identity(settings, profile, _AL_RANK_METHOD) != identity):
        return None, None
    kept = _al_rank_words(info)
    version = _al_rank_version(db, settings, profile)
    try:
        if kept is not None and version is not None and settings["strategy"] == _CLUSTER_STRATEGY:
            return _cluster_order_in_background(
                task_id, screener, user, info, db, screener_name, settings, kept, version, publish)
        return version, _al_rank_order(info, db, screener_name, settings, kept)
    except FolderSetAside:
        return version, None


def _cluster_order_in_background(task_id: str, screener: str | None, user: dict,
                                 info: tasks_mod.TaskInfo, db: Path, screener_name: str,
                                 settings: dict, kept: KeptWords, version: str, publish) -> tuple:
    """主题聚类在后台算：行数多的时候先给前面的那一段，再把整个顺序走完。

    走到时限还没走完的，返回的最后再跟一个「接着走」的函数：后台空下来再叫它（排在
    别的请求后面），每次接着走一段，直到走完。分几次走不改变结果，和一遍走完的顺序
    一样。行数不多的时候一遍就走完了，不用先给。``complete`` 说的是给出去的这一份
    是不是整个顺序。
    """
    from coscreen import topic_order

    articles = db_mod.list_articles(db, include_duplicates=False)
    candidates = _al_candidates(articles, db)
    matrix = _cluster_matrix(kept, articles, candidates) if candidates else None
    if matrix is None:
        # 做不了：照原来的做法现算（在后台线程里，等它算完）
        return version, _al_rank_order(info, db, screener_name, settings, kept)
    going = topic_order.Walking(matrix, int(settings["seed"]))
    n_labeled = _al_n_labeled(db)

    def part() -> dict:
        return {
            "available": True,
            "n_labeled": n_labeled,
            "strategy": _CLUSTER_STRATEGY,
            "seed": int(settings["seed"]),
            "complete": going.done,
            "order": [{"zotero_key": key, "score": None}
                      for key in _cluster_keys(candidates, going) or candidates],
        }

    if not topic_order.walks_at_once(matrix):
        going.go(matrix, steps=_CLUSTER_HEAD)      # 先给前面的这么多条
        publish(version, part())
    going.go(matrix, seconds=_CLUSTER_SECONDS)
    if going.done:
        return version, part()

    def going_on(publish) -> tuple:
        """接着走一段。数据已经不是这一版了就不走：新的那一版另有请求去算。"""
        current = _task_or_404(task_id)
        name = _al_actor(screener, user)
        base = _screener_db(current, name)
        now = _load_al_settings(current, name)
        if (now["strategy"] != _CLUSTER_STRATEGY
                or _al_rank_version(base, now, None) != version):
            return version, part()
        fresh = db_mod.list_articles(base, include_duplicates=False)
        if _al_candidates(fresh, base) != candidates:
            return version, part()
        again = _cluster_matrix(_al_rank_words(current), fresh, candidates)
        if again is None:
            return version, part()
        going.go(again, seconds=_CLUSTER_SECONDS)
        return (version, part()) if going.done else (version, part(), going_on)

    return version, part(), going_on


def _al_rank_answer(task_id: str, screener: str | None, user: dict) -> tuple[dict, tuple, str | None]:
    """开关开着时的做法：立即给记住的那一版，不是最新的就让后台去算。

    回答里 ``pending`` 是真的表示这一版还在算：给的是上一次的顺序（第一次时是一份
    空的），主题聚类只算出了前面一段时也是；``sequence`` 是这一份的编号，页面下一次
    等着时带着它来。说不准是哪一版数据的请求不排给后台，就在这个请求里现算。
    """
    info = _task_or_404(task_id)
    screener_name = _al_actor(screener, user)
    db = _screener_db(info, screener_name)
    settings = _load_al_settings(info, screener_name)
    n_labeled = _al_n_labeled(db)
    if (settings["strategy"] != _CLUSTER_STRATEGY
            and n_labeled < int(settings["min_labeled"])):
        return _al_rank_payload(db, settings, {
            "available": False, "reason": "not_enough_labels", "n_labeled": n_labeled,
            "strategy": settings["strategy"], "seed": int(settings["seed"]), "order": [],
        }), None, None
    profile = _al_profile_of(info, screener_name, settings)
    version = _al_rank_version(db, settings, profile)
    if version is None:
        # 说不准这是哪一版数据（库读不了、文献目录的版本靠不住）：没法记住、没法比对，
        # 照原来的做法在这个请求里现算。
        part = _al_rank_here(info, db, screener_name, settings)
        return _al_rank_payload(db, settings, part), None, None
    # 一套排序设置一份：设置换了，按原来的设置算的那一份不拿来当「上一次的顺序」
    identity = ranking_jobs.settings_identity(settings, profile, _AL_RANK_METHOD)
    key = (info.task_id, screener_name, identity)
    remembered, error, fresh, sequence = ranking_jobs.ask_noted(
        key, version, lambda publish: _al_rank_compute(task_id, screener, user, publish, identity),
        store=info.dir / f"al_rank_{tasks_mod.slugify_screener(screener_name)}.json", identity=identity)
    if error is not None: raise error
    if remembered is None:      # 第一次：什么都没有，页面照导入顺序显示
        payload = _al_rank_payload(db, settings, {
            "available": False, "reason": "pending", "n_labeled": n_labeled,
            "strategy": settings["strategy"], "seed": int(settings["seed"]), "order": [],
        }, pending=True)
    else:
        payload = _al_rank_payload(db, settings, remembered, pending=not fresh)
    if payload.get("pending"):
        payload["sequence"] = sequence      # 页面下一次等着的时候带着它来
    return payload, key, version if payload.get("pending") else None


@app.get("/api/tasks/{task_id}/al/rank")
async def al_rank(task_id: str, screener: str | None = None, wait: int = 1, seen: int | None = None,
                  user: dict = Depends(require_user)) -> dict:
    """对当前筛选员的待筛队列做主动学习重排（复用 coscreen.al 全套实现）。

    ``strategy="cluster"``（2.1.5 W6）走独立的近邻聚类分支：**不要求模型
    配置**、不训练、不查模型预设，标签再少也 ``available=True``；返回载荷
    键集与模型分支一致，只是 ``score`` 为 ``null``（聚类不产生“纳入概率”，
    不臆造分数）且 ``order`` 为聚类顺序。

    排序在后台算（开关 ``RANKING_IN_BACKGROUND``）时：最新的那一版还没有就
    让后台去算。``wait=1``（默认）等着它，最多等 25 秒；``wait=0`` 一律立即返回。
    没等到时返回的是上一次算好的顺序（第一次时是一份空的，``available`` 是
    假的），``pending`` 是真的，``sequence`` 是这一份的编号。主题聚类行数多的
    时候先给前面的那一段（``complete`` 是假的），后台接着把它走完。等着的请求
    在后台又给出一份时先带着它回来（主题聚类时就是前面的那一段），页面接着等；
    带着页面上那一份的编号来（``seen``）时，页面上那一份旧了也先回来。任务开始
    被删除时，等着的请求马上结束：它算一个在途的读请求，不结束的话删除要等它。
    """
    if not runtime_switches.RANKING_IN_BACKGROUND:
        return await run_in_threadpool(_al_rank_now, task_id, screener, user)
    payload, key, wanted = await run_in_threadpool(_al_rank_answer, task_id, screener, user)
    if wait and payload.get("pending") and key is not None:
        deadline = time.monotonic() + _AL_RANK_WAIT_SECONDS
        while time.monotonic() < deadline:
            if ranking_jobs.ready(key, wanted, seen, payload.get("sequence")) or TaskLockMiddleware.deleting(key[0]):
                break
            await asyncio.sleep(0.1)
        if not TaskLockMiddleware.deleting(key[0]):    # 正在删除的任务不再去碰它的目录
            payload, _, _ = await run_in_threadpool(_al_rank_answer, task_id, screener, user)
    return payload


@app.get("/api/tasks/{task_id}/al/status")
def al_status(task_id: str, screener: str | None = None,
              user: dict = Depends(require_user)) -> dict:
    """轻量状态：标签数是否够训练 + 当前连续排除数与停止建议。"""
    info = _task_or_404(task_id)
    screener_name = _al_actor(screener, user)
    db = _screener_db(info, screener_name)
    settings = _load_al_settings(info, screener_name)
    stop = _al_stop_payload(db, settings["stop_threshold"])
    n_labeled = _al_n_labeled(db)
    return {
        # cluster 不训练：无需标签即“可用”（2.1.5 W6）。
        "available": (settings["strategy"] == _CLUSTER_STRATEGY
                      or n_labeled >= int(settings["min_labeled"])),
        "n_labeled": n_labeled,
        "strategy": settings["strategy"],
        "last_streak": stop["streak"],
        "suggest_stop": stop["suggest"],
    }


@app.get("/api/tasks/{task_id}/al/settings")
def al_get_settings(task_id: str, screener: str | None = None,
                    user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    return _load_al_settings(info, _al_actor(screener, user))


@app.put("/api/tasks/{task_id}/al/settings")
def al_update_settings(task_id: str, body: ALSettingsIn,
                       screener: str | None = None,
                       user: dict = Depends(require_user)) -> dict:
    """更新 AL 设置（按任务 + 筛选员存 JSON；未提供的字段保留原值）。"""
    info = _task_or_404(task_id)
    screener_name = _al_actor(screener, user)
    path = _al_settings_path(info, screener_name)
    updates = {k: v for k, v in body.model_dump(exclude={"min_labeled"}).items() if v is not None}
    with tasks_mod._task_json_lock(info.dir):
        settings = _load_al_settings(info, screener_name)
        settings.update(updates)
        _save_al_settings(info, screener_name, settings)
    return settings


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

def _article_tag_export(db, source_db, keys: list[str]) -> dict | None:
    """导出页「带上标签」的准备数据：0/1 列名、每篇的 0/1、每篇的合并写法。

    导出的是请求人自己的标签（定义在任务属主的库、标记在本人的库），在这里
    一次读出、一次算好，交给导出函数接列；导出函数本身不读标签库。开关没开、
    或者任务里还没有能出列的标签（一个组都没建过）时回 None——导出和不带
    这个参数时逐字节相同。
    """
    if not runtime_switches.ARTICLE_TAGS:
        return None
    try:
        plan = article_tag_export_layout(source_db, db, keys)
    except (sqlite3.Error, OSError) as exc:
        # 本人的标记表坏了：和不带参数时一样不该回服务器错误，照标签接口的口径回 503。
        raise tags_unavailable_error(exc) from exc
    return plan if plan["columns"] else None


@app.get("/api/tasks/{task_id}/export/decisions")
def export_decisions_ep(task_id: str, screener: str | None = None, with_tags: bool = False,
                        user: dict = Depends(require_user)) -> Response:
    """导出初筛决定 CSV；``with_tags=true`` 时把本人的标签带上（每个标签一列
    0/1，最后一列合并写法「组名:标签名；…」）。"""
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    source_db = app.state.review_workflow.context(task_id, user).owner_db
    tag_export = (_article_tag_export(db, source_db,
                                      [d["zotero_key"] for d in db_mod.list_decisions(db)])
                  if with_tags else None)
    data = _run_export(lambda out: export_decisions(db, out, source_db=source_db,
                                                    tag_export=tag_export), ".csv")
    return _file_response(data, "text/csv; charset=utf-8", "decisions.csv")


@app.get("/api/tasks/{task_id}/export/stage2")
def export_stage2_ep(task_id: str, screener: str | None = None, with_tags: bool = False,
                     user: dict = Depends(require_user)) -> Response:
    """导出复筛决定 CSV；``with_tags=true`` 时同初筛导出带上本人的标签。"""
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    source_db = app.state.review_workflow.context(task_id, user).owner_db
    tag_export = (_article_tag_export(db, source_db,
                                      [d["zotero_key"] for d in list_stage2_decisions(db)])
                  if with_tags else None)
    data = _run_export(lambda out: export_stage2_decisions(db, out, source_db=source_db,
                                                           tag_export=tag_export), ".csv")
    return _file_response(data, "text/csv; charset=utf-8", "decisions2.csv")


@app.get("/api/tasks/{task_id}/export/matrix")
def export_matrix_ep(task_id: str, screener: str | None = None,
                     user: dict = Depends(require_user)) -> Response:
    info = _task_or_404(task_id)
    try:
        # 终审 #05（既有顺带修，2.1.4 起同源 500）：个人库被外部进程持锁/
        # 损坏时与 W7 表端点同口径 503（既有词条），不再落全局 500 兜底。
        # 库解析（ensure=True 会开库跑 WAL pragma）与导出读取一并纳入。
        # 复审 r2：ProgrammingError（调用写法缺陷）不吞——仲裁先例口径
        # （screening_arbitration.py:498/:520），缺陷照常上抛。
        db = _screener_db(info, screener or user["username"])
        # IRL-1 T1-F/D1-72：编码矩阵导出走活动视图口径——归档报告（含其编码
        # 值）不导出；归档键读失败由辅助抛 503。exclude_keys 缺省 None = 库级
        # 旧行为；已冻结快照/历史导出不受影响。
        _archived = _archived_report_keys_for_view(info, db, user)
        data = _run_export(
            lambda out: export_coding_matrix(db, out, exclude_keys=_archived or None),
            ".csv")
    except sqlite3.ProgrammingError:
        raise
    except sqlite3.DatabaseError as exc:
        logger.warning("编码矩阵导出读库失败（降级 503）：%r", exc)
        raise screener_library_busy_http() from exc
    return _file_response(data, "text/csv; charset=utf-8", "coding_matrix.csv")


@app.get("/api/tasks/{task_id}/export/ris")
def export_ris_ep(
    task_id: str,
    decision: str = Query(default="include", pattern="^(include|exclude|maybe)$"),
    source: str = Query(default="stage1", pattern="^(stage1|stage2)$"),
    screener: str | None = None,
    user: dict = Depends(require_user),
) -> Response:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    # IRL-1 T1-F 二轮/D1-72：题录导出是当前导出——归档报告不导出；归档键读
    # 失败同 /export/matrix（辅助抛结构化 503）。
    _archived = _archived_report_keys_for_view(info, db, user)
    data = _run_export(
        lambda out: export_articles_ris(db, out, decision_filter=decision,
                                        decision_source=source,
                                        exclude_keys=_archived or None),
        ".ris",
    )
    return _file_response(data, "application/x-research-info-systems; charset=utf-8", "included.ris")


@app.get("/api/tasks/{task_id}/export/highlights")
def export_highlights_ep(task_id: str, screener: str | None = None,
                         user: dict = Depends(require_user)) -> Response:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    # IRL-1 T1-F 二轮/D1-72：高亮导出是当前导出——归档报告（含高亮原文）不
    # 导出；归档键读失败同 /export/matrix（辅助抛结构化 503）。
    _archived = _archived_report_keys_for_view(info, db, user)
    data = _run_export(lambda out: export_highlights_markdown(db, out,
                                                              exclude_keys=_archived or None),
                       ".md")
    return _file_response(data, "text/markdown; charset=utf-8", "highlights.md")


# ---------------------------------------------------------------------------
# 合并与编码一致性（多文件上传）
# ---------------------------------------------------------------------------

async def _read_name_frame(upload: UploadFile, *, matrix: bool = False) -> tuple[str, pd.DataFrame]:
    """上传 -> (清洗后的名称主干, DataFrame)。

    ``matrix=False``：决策 CSV（load_decisions_csv 校验 zotero_key/decision 列）；
    ``matrix=True``：编码矩阵宽表（仅要求可读 CSV，列一致性交给 merge_coding）。
    CSV 解析失败（缺列 / 空文件 / 格式损坏）一律 400，绝不落到 500 兜底。
    """
    data = await upload.read()
    name = clean_upload_name(upload.filename or "", "upload")
    check_extension(name, TEXT_EXTENSIONS)
    check_text_bytes(data)
    try:
        frame = _upload_matrix_frame(data) if matrix else _upload_text_frame(name, data)
    except ValueError as exc:  # 含 pandas ParserError / EmptyDataError / 缺必需列
        raise _bad(f"无法解析 CSV「{name}」：{exc}") from exc
    return stem_of(name), frame


def _multi_merge_payload(merged: pd.DataFrame, finalized: dict | None = None) -> dict:
    """多人合并表 -> /api/merge/decisions 的响应体。

    CSV 上传与服务器端「全员决策」加载必须返回完全同形的 JSON（前端零改
    渲染），因此两条路径共用本函数。

    ``finalized``：本阶段已生效的裁决（会话里「已生效」标记读的同一份数据）。
    开关 ``ARBITRATION_MERGE_PAGE_DATA`` 打开且带了这份数据时，已生效的行多
    ``finalized``（真）和 ``finalized_decision``（include/exclude）两个键；
    没生效的行 ``finalized`` 为假、没有结论键。开关关着或不带：行和从前完全
    一样。
    """
    summary = summarize_multi(merged)
    names = [column[len("decision_"):] for column in merged.columns
             if column.startswith("decision_")]
    named_labels = {name: merged[f"decision_{name}"].tolist() for name in names}
    pair_results = pairwise_kappa(named_labels)
    light = light_kappa(named_labels)
    reasons = exclusion_reason_distribution_multi(merged)
    pairs = [
        {
            "a": a,
            "b": b,
            "kappa": round(res.kappa, 4),
            "n": res.n,
            "interpretation": res.interpretation,
        }
        for (a, b), res in pair_results.items()
    ]
    rows = _frame_rows(merged, limit=len(merged))
    # 开关打开就恒带这份数据（整队一条生效裁决都没有时是空字典）：用
    # ``is not None`` 判，没有生效裁决的行也要有 ``finalized: false``，
    # 与接口说明一致；开关关着或不带数据时行和从前完全一样。
    if finalized is not None and runtime_switches.ARBITRATION_MERGE_PAGE_DATA:
        for row in rows:
            sealed = finalized.get(str(row.get("zotero_key")))
            row["finalized"] = sealed is not None
            if sealed is not None:
                row["finalized_decision"] = str(sealed.get("decision") or "")
    return {
        "summary": {
            "n_total": summary.n_total,
            "n_agree": summary.n_agree,
            "n_conflict": summary.n_conflict,
            "n_incomplete": summary.n_incomplete,
            "agreement_rate": round(summary.agreement_rate, 4),
            "participation": summary.participation,
            "pairwise_agreement": {
                f"{a}↔{b}": round(v, 4) for (a, b), v in summary.pairwise_agreement.items()
            },
        },
        "light_kappa": None if light is None else round(light, 4),
        "pairwise_kappa": pairs,
        "exclusion_reasons": reasons,
        # ponytail: send the full preview; persist/page server-side if very large reviews outgrow JSON responses.
        "merged": rows,
        "n_rows_returned": len(merged),
    }


def _merge_package_error(exc: ValueError) -> HTTPException:
    """两份决策包一模一样的 400：开关打开时带结构化键，关着只有原来那句话。

    形状与会话层结构化拒绝同款（``error_code`` / ``message_key`` / ``params``
    / ``details`` / ``message``）；``params.labels`` 是先后两位筛选员的标签。
    开关 ``ARBITRATION_MERGE_PAGE_DATA`` 关着：和从前一样只有一句中文。
    """
    from coscreen.screening_arbitration import IdenticalDecisionPackages

    if isinstance(exc, IdenticalDecisionPackages) \
            and runtime_switches.ARBITRATION_MERGE_PAGE_DATA:
        return HTTPException(400, {
            "error_code": exc.code,
            "message_key": exc.message_key,
            "params": exc.params,
            "details": exc.details,
            "message": str(exc),
        })
    return _bad(str(exc))


def _merge_finalized_rows(store, stage: str) -> dict | None:
    """合并表的行要标「已生效」时的那份数据；开关关着回 None（不加任何键）。

    与逐条裁决会话里「已生效」标记读的是同一份数据（同一个函数），两处对
    同一批条目给出同一批键。
    """
    if not runtime_switches.ARBITRATION_MERGE_PAGE_DATA:
        return None
    from custom_backend.arbitration_session_api import _sealed_items_ro
    return _sealed_items_ro(store, stage)


@app.post("/api/merge/decisions")
async def merge_decisions_ep(
    files: list[UploadFile] = File(...),
    task_id: str | None = None,
    stage: Literal["stage1", "stage2"] = "stage1",
    user: dict = Depends(require_user),
) -> dict:
    """上传 2~9 位筛选员的决策 CSV -> 合并 + 一致率 + 两两 kappa + Light's kappa。

    请求带 ``task_id``（合并仲裁页的上传在任务里发生时）且开关打开时，已生效
    的行带 ``finalized`` / ``finalized_decision``（见 ``_multi_merge_payload``）；
    不带 ``task_id`` 的老调用回答和从前一样。
    """
    if not (2 <= len(files) <= 9):
        raise _bad("请同时上传 2~9 份决策 CSV 文件。")
    named: dict[str, pd.DataFrame] = {}
    for i, upload in enumerate(files, start=1):
        stem, frame = await _read_name_frame(upload)
        key = stem or f"筛选员{i}"
        if key in named:
            raise _bad(f"存在重名的筛选员文件：{key}（请用不同文件名区分）。")
        named[key] = frame
    try:
        from coscreen.screening_arbitration import merge_decision_packages
        merged = merge_decision_packages(named)
        finalized = None
        if task_id:
            finalized = _merge_finalized_rows(_arbitration_read_store(task_id, user), stage)
        return _multi_merge_payload(merged, finalized)
    except ValueError as exc:
        raise _merge_package_error(exc) from exc


def _arbitration_resolution_error(exc: ValueError) -> HTTPException:
    """仲裁结论契约错误的结构化 400（CSV 上传与 server-save 同口径）。

    r18：裁决值只接受 include/exclude、exclude 必须附理由。两类拒绝携带稳定
    ``error_code`` + ``message_key``（十语言源串在 ``message``），前端 errOf
    经 RFServerMessage 按键渲染引导文案；其余校验错误沿用既有纯字符串 400。
    两份决策包一模一样的拒绝是另一类（开关打开时同样结构化，见
    ``_merge_package_error``），两类各认各的、不混在一起。
    """
    from coscreen.screening_arbitration import (
        ArbitrationDecisionRejected, IdenticalDecisionPackages,
    )

    if isinstance(exc, IdenticalDecisionPackages) \
            and runtime_switches.ARBITRATION_MERGE_PAGE_DATA:
        return _merge_package_error(exc)
    if isinstance(exc, ArbitrationDecisionRejected):
        return HTTPException(400, {
            "error_code": exc.code,
            "message_key": exc.message_key,
            "params": exc.params,
            "details": exc.details,
            "message": str(exc),
        })
    return _bad(str(exc))


def _arbitration_store(task_id: str, user: dict) -> Path:
    """仲裁**业务写**的协作库授权（保存/会话/判定写回；2.1.6 FLOW II-A）。

    team 任务按单一有效业务角色收口：属主不凭管理身份直通——须已配置
    reconciler（未配置/冲突给 team.role.* 结构化 409、角色不符 403）；
    成员同规则（choice→单一 grant→冲突/未配置）。personal/legacy 保持旧
    语义字节不变（属主直通、成员 consensus:write）。管理/历史/汇总**读取**
    一律走 :func:`_arbitration_read_store`（R-1 读例外不得穿到写路径）。
    """
    info = _task_or_404(task_id)
    store = _collaboration_store(info)
    # R6-C3/#35：属主/授权查询统一 info.task_id（尾点别名同键）。
    owner = collaboration_mod.get_owner(store, task_id=info.task_id)
    if owner is None:
        if _server_mode():
            raise _legacy_owner_migration_error()
    elif _task_is_team(info):
        try:
            if not collaboration_mod.authorize_team_action(
                    store, user["user_id"], "consensus:write", task_id=info.task_id):
                raise HTTPException(403, "仅任务属主或仲裁员可以保存仲裁结果。")
        except collaboration_mod.TeamRoleGateError as exc:
            raise _team_role_http(exc) from exc
    elif owner["owner_user_id"] != user["user_id"] and not collaboration_mod.authorize_action(
            store, user["user_id"], "consensus:write", task_id=info.task_id):
        raise HTTPException(403, "仅任务属主或仲裁员可以保存仲裁结果。")
    return store


def _arbitration_read_store(task_id: str, user: dict) -> Path:
    """仲裁/共识级**读取**的协作库授权（R-1：管理读取与业务写显式分离）。

    消费者=纯读端点：latest/记录详情/server-merge 现取视图、SoF rob_tool
    汇总/预览/导出、评价一致性/grade-input 等跨人聚合读。team 任务：属主
    保留既有查看（无论角色配置状态）；成员须当前有效 reconciler（读拒绝沿
    各端点既有 403 形状，不抛 team.role.*）。personal/legacy 与
    _arbitration_store 旧判定同形（属主直通、成员 consensus 级角色）。
    legacy 409 / 暂不可读 503 / task 绑定口径与写门一致，不退化。
    """
    info = _task_or_404(task_id)
    store = _collaboration_store(info)
    owner = collaboration_mod.get_owner(store, task_id=info.task_id)
    if owner is None:
        if _server_mode():
            raise _legacy_owner_migration_error()
        return store
    if _task_is_team(info):
        if not collaboration_mod.authorize_team_read(
                store, user["user_id"], "consensus:read", task_id=info.task_id):
            raise HTTPException(403, "仅任务属主或仲裁员可以读取仲裁与共识汇总。")
        return store
    if owner["owner_user_id"] != user["user_id"] and not collaboration_mod.authorize_action(
            store, user["user_id"], "consensus:read", task_id=info.task_id):
        raise HTTPException(403, "仅任务属主或仲裁员可以读取仲裁与共识汇总。")
    return store


def _screening_pause_state(task_id: str, user: dict) -> tuple[list[str], bool]:
    """团队任务里还没暂停的筛选阶段和当前账号能不能暂停（只读，不拒绝）。

    非 team 任务没有暂停之说：阶段列表恒为空。``can_manage`` 与双盲守卫里
    用的是同一个值（只有任务属主能改流程设置）。
    """
    ctx = app.state.review_workflow.context(task_id, user)
    policies = app.state.review_workflow.settings(ctx)["stages"] if ctx.task_kind == "team" else {}
    not_paused = [stage for stage, policy in policies.items() if policy["mode"] != "paused"]
    return not_paused, bool(ctx.can_manage)


def _arbitration_double_blind_guard(task_id: str, user: dict) -> None:
    """团队任务独立筛选未全部暂停时，禁止读取/落盘全员合并快照。

    与 /al/shared-ranking（main.py 的共享排序守卫）同口径：team 任务且任一
    stage mode != "paused" -> 409。加载与服务器来源保存共用本守卫，避免
    保存路径绕过双盲；异常只含引导文案，不携带任何成员判定。
    """
    not_paused, can_manage = _screening_pause_state(task_id, user)
    if not_paused:
        raise screening_not_paused_error(
            "独立筛选尚未全部暂停，无法加载全员决策。"
            "请先暂停所有筛选阶段，或等待独立筛选完成后再进入合并仲裁。",
            not_paused, can_manage, _bad,
        )


async def _save_server_sourced_arbitration(
    task_id: str, store: Path, request: Request, user: dict,
) -> dict:
    """服务器来源的仲裁保存：不重传文件，由后端现取任务目录内的合并表。

    前端只提交 ``{stage, resolutions, server_source: true}``；合并表完全由
    服务端从各筛选员个人库只读重建（与 GET server-merge 同一函数），
    防止客户端伪造/替换合并输入。缺标记或形状不符一律 400。
    """
    try:
        payload = await request.json()
    except Exception as exc:  # JSON 解析失败 / 空体 / 非 UTF-8
        raise _bad("仲裁数据不是有效 JSON。") from exc
    if not isinstance(payload, dict):
        raise _bad("仲裁数据必须为 JSON 对象。")
    if payload.get("server_source") is not True:
        raise _bad("缺少服务器来源标记；请先从服务器加载全员决策再保存。")
    stage = payload.get("stage")
    if stage not in {"stage1", "stage2"}:
        raise _bad("stage 必须为 stage1 或 stage2。")
    choices = payload.get("resolutions")
    if not isinstance(choices, list):
        raise _bad("resolutions 必须为数组。")
    info = _task_or_404(task_id)
    from coscreen.screening_arbitration import (
        ScreenerLibraryUnavailableError, append_decision_arbitration,
        load_screener_decision_packages, merge_decision_packages,
    )
    from custom_backend.arbitration_session_api import seal_saved_arbitration
    try:
        named = load_screener_decision_packages(info.db_files, stage=stage)
        merged = merge_decision_packages(named)
        # 团队任务：先让这些裁决在团队流程里生效，再写这一页自己的记录。
        workflow = seal_saved_arbitration(
            app, info, user, stage=stage, store=store, merged=merged,
            resolutions=choices, votes_seen=payload.get("votes_seen"))
        saved = append_decision_arbitration(
            store, stage=stage, merged=merged, resolutions=choices,
            arbitrator_id=user["user_id"],
        )
    except ScreenerLibraryUnavailableError as exc:
        # 暂时不可读（锁忙/IO）：503 稍后重试，绝不落盘缺员合并表。
        raise screener_library_busy_http() from exc
    except sqlite3.OperationalError as exc:
        # review67 L-13：append_decision_arbitration 对协作库 BEGIN IMMEDIATE
        # 15s 锁忙超时原样抛 OperationalError，此前只捕 ValueError 落全局 500；
        # 对齐 arbitration_session 的 503 口径（同一底层故障、三条保存链一致）。
        logger.warning("仲裁决策写协作库失败（server-save 降级 503）：%r", exc)
        raise HTTPException(503, {
            "error_code": "arbitration_session_store_unavailable",
            "message_key": "team.arbitration_session_store_unavailable",
            "params": {}, "details": str(exc),
            "message": "仲裁会话存储暂时不可用，请稍后重试。"}) from exc
    except ValueError as exc:
        raise _arbitration_resolution_error(exc) from exc
    if workflow is not None:
        saved["workflow"] = workflow
    return saved


@app.post("/api/tasks/{task_id}/screening-arbitrations", status_code=201)
async def save_screening_arbitration(
    task_id: str,
    files: list[UploadFile] = File(...),
    stage: Literal["stage1", "stage2"] = Form(...),
    resolutions: str = Form(...),
    user: dict = Depends(require_user),
) -> dict:
    """上传 2-9 份决策 CSV 保存仲裁记录（离线流程，行为原样保留）。

    服务器来源的保存走 ``POST .../screening-arbitrations/server-save``：
    不重传文件，由后端从任务目录现取合并表。

    团队任务：保存的裁决同时在团队流程里生效（上传的表就是裁决员看到的
    票，票面已变的条目只保存、暂不生效），返回值多一个 ``workflow`` 字段
    列出已生效与暂未生效的条目；与已生效结论冲突时返回 409
    ``arbitration_item_finalized``。个人任务的返回值不变。
    """
    store = _arbitration_store(task_id, user)
    if not 2 <= len(files) <= 9:
        raise _bad("请上传 2 到 9 份决策 CSV。")
    try:
        choices = json.loads(resolutions)
    except json.JSONDecodeError as exc:
        raise _bad("仲裁数据不是有效 JSON。") from exc
    named: dict[str, pd.DataFrame] = {}
    for upload in files:
        name, frame = await _read_name_frame(upload)
        if name in named:
            raise _bad("筛选员文件名重复。")
        named[name] = frame
    from coscreen.screening_arbitration import (
        append_decision_arbitration, merge_decision_packages,
    )
    from custom_backend.arbitration_session_api import seal_saved_arbitration
    try:
        merged = merge_decision_packages(named)
        # 团队任务：上传的表就是裁决员看到的表；先让裁决在团队流程里生效，
        # 再写这一页自己的记录。
        workflow = seal_saved_arbitration(
            app, _task_or_404(task_id), user, stage=stage, store=store, merged=merged,
            resolutions=choices)
        saved = append_decision_arbitration(
            store, stage=stage, merged=merged, resolutions=choices,
            arbitrator_id=user["user_id"],
        )
    except sqlite3.OperationalError as exc:
        # review67 L-13：同 server-save——CSV 上传保存此前同样漏捕协作库锁忙
        # OperationalError 落全局 500，补齐 arbitration_session 的 503 口径
        # （同一底层故障三条保存链一致；事务回滚无部分写入）。
        logger.warning("仲裁决策写协作库失败（CSV 上传降级 503）：%r", exc)
        raise HTTPException(503, {
            "error_code": "arbitration_session_store_unavailable",
            "message_key": "team.arbitration_session_store_unavailable",
            "params": {}, "details": str(exc),
            "message": "仲裁会话存储暂时不可用，请稍后重试。"}) from exc
    except ValueError as exc:
        raise _arbitration_resolution_error(exc) from exc
    if workflow is not None:
        saved["workflow"] = workflow
    return saved


@app.post("/api/tasks/{task_id}/screening-arbitrations/server-save", status_code=201)
async def save_server_sourced_screening_arbitration(
    task_id: str,
    request: Request,
    user: dict = Depends(require_user),
) -> dict:
    """服务器来源的仲裁保存（R1）：只接受 JSON，合表由后端现取。

    请求体 ``{stage, resolutions, server_source: true}``；缺少服务器来源标记
    或形状不符一律 400。合表从任务目录内的个人库只读重建，客户端无法替换
    合并输入（防伪造）。

    团队任务：保存的裁决同时在团队流程里生效。请求可带 ``votes_seen``
    （``{zotero_key: {筛选员: 结论}}``，页面渲染时看到的票；每一票也可以写成
    ``{decision, reason}```），与实时票面不一致的条目只保存、暂不生效。返回值
    多一个 ``workflow`` 字段列出已生效与暂未生效的条目及原因；与已生效结论
    冲突时返回 409 ``arbitration_item_finalized``。个人任务的返回值不变。
    """
    if not _server_mode():
        raise _bad("团队协作仅在服务器模式下开放。", 404)
    store = _arbitration_store(task_id, user)
    _arbitration_double_blind_guard(task_id, user)
    return await _save_server_sourced_arbitration(task_id, store, request, user)


@app.get("/api/tasks/{task_id}/screening-arbitrations/latest")
def latest_screening_arbitration(
    task_id: str, stage: Literal["stage1", "stage2"] = "stage1",
    user: dict = Depends(require_user),
) -> dict:
    """该阶段最新的一份归档记录；没有记录时 404。

    团队任务里逐条仲裁每提交一批会多写一份只含那几条冲突的签核用记录；
    页面归档的完整记录与它并存时，这里返回最新的那份完整记录。
    """
    # 2.1.6 FLOW II-A：generic latest 是纯历史读——R-1 属主保留查看，走读门。
    store = _arbitration_read_store(task_id, user)
    from coscreen.screening_arbitration import latest_archived_decision_arbitration
    record = latest_archived_decision_arbitration(store, stage)
    if record is None:
        raise _bad("尚无仲裁记录。", 404)
    return record


@app.get("/api/tasks/{task_id}/screening-arbitrations/server-merge")
def server_merge_screening_arbitration(
    task_id: str,
    stage: Literal["stage1", "stage2"] = "stage1",
    user: dict = Depends(require_user),
) -> dict:
    """联网团队模式：一键读取任务目录内全部筛选员的决策，直接进入 κ+冲突仲裁。

    - 权限：现取合并**视图**是纯读——R-1 属主保留查看（读门），team 成员须
      当前有效 reconciler；legacy 409。保存仍走 _arbitration_store 写门。
    - 双盲守卫：team 任务且任一阶段未暂停 -> 409（不因读能力放松）；响应只有
      引导文案，绝不含任何成员判定内容。
    - 返回体与 POST /api/merge/decisions 完全同形（前端复用同一渲染）。
    - 仅服务器模式开放（desktop/离线团队协作入口 404，CSV 上传流程保留）。
    """
    if not _server_mode():
        raise _bad("团队协作仅在服务器模式下开放。", 404)
    store = _arbitration_read_store(task_id, user)  # 视图读取闸门（R-1：owner 保留）
    _arbitration_double_blind_guard(task_id, user)
    info = _task_or_404(task_id)
    from coscreen.screening_arbitration import (
        ScreenerLibraryUnavailableError, load_screener_decision_packages,
        merge_decision_packages,
    )
    try:
        named = load_screener_decision_packages(info.db_files, stage=stage)
        merged = merge_decision_packages(named)
        return _multi_merge_payload(merged, _merge_finalized_rows(store, stage))
    except ScreenerLibraryUnavailableError as exc:
        # 成员库被持锁/暂时不可读：503 重试语义，绝不返回缺员合并表。
        raise screener_library_busy_http() from exc
    except ValueError as exc:
        raise _merge_package_error(exc) from exc


@app.get("/api/tasks/{task_id}/screening-arbitrations/readiness")
def screening_arbitration_readiness(
    task_id: str,
    stage: Literal["stage1", "stage2"] = "stage1",
    user: dict = Depends(require_user),
) -> dict:
    """「够不够裁决的前提」的只读检查（合并仲裁那一族，和 server-merge 并排）。

    谁能调：任务属主与仲裁员（与会话、合并读取同一个读门）；不是团队任务
    照同族接口的口径回答（流程登记为假、没有暂停之说、冲突照数）；桌面模式
    和 server-merge 一样 404。开关 ``ARBITRATION_MERGE_PAGE_DATA`` 关着按
    「不可用」回（404，与「记录打架」两个接口关掉时同款）。只读：不打开
    会话、不写任何东西。

    回答四件是非题和一句「差什么」（``missing``，稳定代码，句子归页面）：
    流程登记了没有（``registered``）；必需筛选成员够不够两人
    （``required_screeners``）；哪些阶段还没暂停（``screening``）；还有几条
    冲突等着裁（``conflicts``：``count`` 是还没生效的，``vote_conflicts`` 是
    冲突总数，``in_effect`` 是其中裁决已生效的条数；一条不剩时 ``missing``
    里是 ``no_conflicts``，和本来就没有冲突时同一句）。
    """
    if not runtime_switches.ARBITRATION_MERGE_PAGE_DATA:
        raise HTTPException(404, {
            "error_code": "arbitration_readiness_off",
            "message_key": "team.arbitration_readiness_off",
            "message": "裁决前提检查暂未开放。",
        })
    if not _server_mode():
        raise _bad("团队协作仅在服务器模式下开放。", 404)
    store = _arbitration_read_store(task_id, user)
    info = _task_or_404(task_id)
    from custom_backend.arbitration_session_api import team_flow_readiness_ro
    from coscreen.arbitration_session import conflict_keys
    from coscreen.screening_arbitration import (
        IdenticalDecisionPackages, ScreenerLibraryUnavailableError,
    )

    missing: list[str] = []
    flow = team_flow_readiness_ro(store, info.task_id)
    if flow["state_unavailable"]:
        missing.append("team_arbitration_state_unavailable")
    elif not flow["registered"]:
        missing.append("task_not_registered")
    elif flow["required_ok"] < 2:
        missing.append("team_arbitration_roster_unavailable")
    not_paused, can_pause = _screening_pause_state(task_id, user)
    if not_paused:
        missing.append("arbitration_screening_not_paused")
    try:
        conflict_set = conflict_keys(info.db_files, stage)
    except ScreenerLibraryUnavailableError as exc:
        # 成员库被持锁/暂时不可读：503 重试语义（与同族读取一个口径）。
        raise screener_library_busy_http() from exc
    except IdenticalDecisionPackages as exc:
        raise _merge_package_error(exc) from exc
    except ValueError:
        # 连两份有票的决策包都凑不齐（正是这个接口要报告的那件事）：冲突按
        # 没有计，缺什么照常列出，不把「人不够」当成请求错误回给页面。
        conflict_set = set()
    vote_conflicts = len(conflict_set)
    # 已生效的裁决不算「等着裁的」：读合并表标「已生效」的同一份数据（键同为
    # 合并表的 zotero_key），只在冲突里数已生效——别的阶段的生效记录不相干，
    # 已生效的条目后来不再冲突也不会把数减成负的。
    sealed = _merge_finalized_rows(store, stage) or {}
    in_effect = sum(1 for key in conflict_set if key in sealed)
    waiting = vote_conflicts - in_effect
    if waiting <= 0:
        missing.append("no_conflicts")
    return {
        "stage": stage,
        "ready": not missing,
        "registered": bool(flow["registered"]),
        "required_screeners": {"ok": flow["required_ok"] >= 2,
                               "count": int(flow["required_ok"])},
        "screening": {"paused": not not_paused, "not_paused_stages": list(not_paused),
                      "who_can_pause": "owner", "can_pause": bool(can_pause)},
        "conflicts": {"count": int(waiting), "vote_conflicts": int(vote_conflicts),
                      "in_effect": int(in_effect)},
        "missing": missing,
    }


@app.get("/api/tasks/{task_id}/screening-arbitrations/{record_id}")
def screening_arbitration(task_id: str, record_id: int,
                          user: dict = Depends(require_user)) -> dict:
    # 纯历史读（按 id 取已存快照）——R-1 属主保留查看，走读门。
    store = _arbitration_read_store(task_id, user)
    from coscreen.screening_arbitration import get_decision_arbitration
    record = get_decision_arbitration(store, record_id)
    if record is None:
        raise _bad("仲裁记录不存在。", 404)
    return record


@app.post("/api/coding/agreement")
async def coding_agreement_ep(
    files: list[UploadFile] = File(...), user: dict = Depends(require_user)
) -> dict:
    """上传 2~9 位编码员的编码矩阵 CSV -> 逐维度一致性（kappa / Light / 并排冲突）。"""
    if not (2 <= len(files) <= 9):
        raise _bad("请同时上传 2~9 份编码矩阵 CSV 文件。")
    named: dict[str, pd.DataFrame] = {}
    for i, upload in enumerate(files, start=1):
        stem, frame = await _read_name_frame(upload, matrix=True)
        key = stem or f"编码员{i}"
        if key in named:
            raise _bad(f"存在重名的编码员文件：{key}（请用不同文件名区分）。")
        if "zotero_key" not in frame.columns:
            raise _bad(f"{key} 的矩阵缺少 zotero_key 列。")
        named[key] = frame
    try:
        merged = merge_coding(named)
        dtype_map = {}
        for dim, dtype in zip(merged["dimension"], merged["dtype"]):
            dtype_map.setdefault(str(dim), str(dtype))
        summary = summarize_coding(merged, dtype_map)
        payload = agreement_payload(summary)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    conflict_mask = merged["status"] == "conflict"
    return {
        **payload,
        "conflicts": _frame_rows(merged.loc[conflict_mask]),
        "merged_csv_b64_note": "合并明细可用 conflicts_csv / merged_coding_csv 的导出流程获取。",
    }


# ---------------------------------------------------------------------------
# PRISMA
# ---------------------------------------------------------------------------

@app.post("/api/prisma/generate")
def prisma_generate(body: PrismaGenerateIn, user: dict = Depends(require_user)) -> dict:
    """表单 -> 校验结果 + 官方结构 DOT + 数字 JSON（引擎口径 = coscreen.stats.prisma_form）。"""
    f = body.form
    allowed_db = set(DB_SOURCE_TYPES)
    allowed_other = set(OTHER_SOURCE_TYPES)
    for row in f.identified_rows_db:
        if row.source_type not in allowed_db:
            raise _bad(f"数据库/注册库来源类型 {row.source_type!r} 不合法。", 422)
    for row in f.identified_rows_other:
        if row.source_type not in allowed_other:
            raise _bad(f"其他来源类型 {row.source_type!r} 不合法。", 422)
    form = PrismaFormData(
        review_mode=f.review_mode,
        sources_scope=f.sources_scope,
        identified_rows_db=[IdentifiedRow(r.source_type, r.name, r.n) for r in f.identified_rows_db],
        identified_rows_other=[IdentifiedRow(r.source_type, r.name, r.n) for r in f.identified_rows_other],
        duplicates_removed=f.duplicates_removed,
        automation_ineligible=f.automation_ineligible,
        removed_other=f.removed_other,
        removed_other_note=f.removed_other_note.strip(),
        records_screened=f.records_screened,
        records_excluded_screening=f.records_excluded_screening,
        screening_exclusion_reasons=[ReasonRow(r.reason, r.n) for r in f.screening_exclusion_reasons],
        human_excluded_n=f.human_excluded_n,
        automation_excluded_n=f.automation_excluded_n,
        reports_sought_db=f.reports_sought_db,
        reports_not_retrieved_db=f.reports_not_retrieved_db,
        reports_assessed_db=f.reports_assessed_db,
        exclusion_reasons_db=[ReasonRow(r.reason, r.n) for r in f.exclusion_reasons_db],
        studies_included=f.studies_included,
        reports_of_included_studies=f.reports_of_included_studies,
        reports_sought_other=f.reports_sought_other,
        reports_not_retrieved_other=f.reports_not_retrieved_other,
        reports_assessed_other=f.reports_assessed_other,
        exclusion_reasons_other=[ReasonRow(r.reason, r.n) for r in f.exclusion_reasons_other],
        previous_studies=f.previous_studies,
        previous_reports=f.previous_reports,
        new_studies=f.new_studies,
        new_reports=f.new_reports,
        total_studies=f.total_studies,
        total_reports=f.total_reports,
        studies_included_meta_analysis=f.studies_included_meta_analysis,
    )
    result = validate(form)
    return {
        "ok": result.ok,
        "errors": [i.text for i in result.errors],
        "warnings": [i.text for i in result.warnings],
        "hints": [i.text for i in result.hints],
        # R6-F8（复审：恢复集成轮契约）：error 阻止导出——ok=False 时
        # dot/json 一律 None。r5 #51 的「官方模板被 error 误伤」动机已由
        # R13W warning 化修复闭环（官方模板实测 ok=True），对非法表单开放
        # 降级导出会让未获产品裁决的 API 客户端直接导出非法图。
        "dot": prisma_form_dot(form) if result.ok else None,
        "json": form_json(form) if result.ok else None,
        "form": form_to_dict(form),
    }


# ---------------------------------------------------------------------------
# 编码方案与编码值
# ---------------------------------------------------------------------------

@app.get("/api/tasks/{task_id}/coding/dimensions")
def coding_dimensions(task_id: str, screener: str | None = None,
                      user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    # R6-C3（复审扫尾）：读锁键一律用规范 task_id（尾点别名与写路径同键
    # 互斥，别名读不得绕过 schema_guard 写的进程内互斥读到迁移中途状态）。
    with app.state.review_workflow.lock(info.task_id):
        ctx = app.state.review_workflow.context(task_id, user)
        from coscreen import coding_evidence
        # S2 调用点收口（§2.8 279/403 站，main.py:5723/5724 对应现行
        # 5904/5905）：coding_evidence 公共入口现抛 StorageUnavailable
        # （DatabaseError 子类），此处是无局部兜底的端点体——统一译 typed 503。
        mapped, issues, required = _coding_evidence_read(
            coding_evidence.mapping, db, ctx.owner_db)
        dimensions = _coding_evidence_read(coding_evidence.field_rows, db)
        return {"dimensions": [{**d, "field_id": mapped.get(d["id"], d.get("field_id")), "required": mapped.get(d["id"]) in required} for d in dimensions], "mapping_issues": issues}


@app.post("/api/tasks/{task_id}/coding/dimensions", status_code=201)
def add_dimension(task_id: str, body: DimensionIn, screener: str | None = None,
                  user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        with app.state.review_workflow.schema_guard(task_id, user, db):
            dim_id = coding_mod.add_dimension(
                db, body.name, body.dtype, body.options,
                multi_select=body.multi_select, unit=body.unit,
                description=body.description, section=body.section,
                trace_context=_trace_context(info, user),
            )
    except ValueError as exc:
        raise _dimension_name_taken(exc) or _bad(str(exc)) from exc
    return {"id": dim_id, **coding_dimensions(task_id, screener, user)}


@app.put("/api/tasks/{task_id}/coding/dimensions/{dim_id}")
def update_dimension_ep(task_id: str, dim_id: int, body: DimensionUpdateIn,
                        screener: str | None = None, user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise _bad("没有需要更新的字段。")
    try:
        with app.state.review_workflow.schema_guard(task_id, user, db):
            coding_mod.update_dimension(db, dim_id, trace_context=_trace_context(info, user), **fields)
    except ValueError as exc:
        raise _dim_error(exc) from exc
    return {"updated": True, **coding_dimensions(task_id, screener, user)}


@app.delete("/api/tasks/{task_id}/coding/dimensions/{dim_id}")
def delete_dimension_ep(task_id: str, dim_id: int, screener: str | None = None,
                        user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        with app.state.review_workflow.schema_guard(task_id, user, db):
            coding_mod.delete_dimension(db, dim_id, trace_context=_trace_context(info, user))
    except ValueError as exc:
        raise _dim_error(exc) from exc
    return {"deleted": True, **coding_dimensions(task_id, screener, user)}


@app.post("/api/tasks/{task_id}/coding/values")
def save_coding_value(task_id: str, body: CodingValueIn, screener: str | None = None,
                      x_request_id: str | None = Header(default=None, max_length=128),
                      user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        runtime = app.state.review_workflow
        if runtime.is_team(info.task_id):
            # P16（C12 作者侧）：真实 team 编码保存经 P15 mutate（member_coding/
            # coding）；writer 使用同一 ctx.write_inputs target 落真实
            # coding_evidence.save_form（borrowed 连接，提交权归窗口）。
            payload_id, payload_sha = member_request_fingerprint(
                x_request_id, {"task_id": info.task_id, "route": "coding-value",
                               "body": body.model_dump()})

            from custom_backend.workspace_undo_api import member_prepare_trace
            member_prepare_trace(_screener_db(info, user["username"]),
                                 info.task_id, user["user_id"])

            def writer(ctx):
                conn = borrowed_target_conn(ctx)
                if ctx.actor_db.resolve() != db.resolve():
                    raise HTTPException(403, "Coding is limited to your own workspace.")
                from coscreen import coding_evidence
                context = _trace_context(ctx.info, user)
                if context is None:
                    raise HTTPException(503, "Undo is unavailable. Please try again.")
                coding_evidence.save_form(ctx.actor_db, body.zotero_key,
                    {body.dim_id: body.value}, notes=None, evidence=None,
                    trace_context=context, draft=body.draft, conn=conn)
                return runtime.coding_result(ctx, body.zotero_key, body.draft)
            # P24：信封感知接线（unknown→409、锁外 SSE、S3 头）。
            result, member_headers = _member_mutate_notified(
                runtime, info, user, op_name="member_coding",
                stage="coding", key=body.zotero_key,
                expected_version=body.expected_policy_version,
                request_id=payload_id,
                request_sha256=payload_sha,
                writer=writer, change_kind="vote")
        else:
            member_headers = {}
            with runtime.write_guard(task_id, user, "coding", body.zotero_key,
                                                   body.expected_policy_version) as ctx:
                if ctx.actor_db.resolve() != db.resolve():
                    raise HTTPException(403, "Coding is limited to your own workspace.")
                from coscreen import coding_evidence
                context = _trace_context(info, user)
                if context is None:
                    raise HTTPException(503, "Undo is unavailable. Please try again.")
                coding_evidence.save_form(db, body.zotero_key, {body.dim_id: body.value}, notes=None, evidence=None, trace_context=context, draft=body.draft)
                result = runtime.coding_result(ctx, body.zotero_key, body.draft)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise _bad("维度或文献不存在（请确认后重试）。", 400) from exc
    tasks_mod.touch_task(info.task_id, DATA_DIR)
    if member_headers:
        return JSONResponse(result, headers=member_headers)
    return result


@app.get("/api/tasks/{task_id}/coding/values/{zotero_key}")
def coding_values_for(task_id: str, zotero_key: str, screener: str | None = None,
                      user: dict = Depends(require_user)) -> dict:
    if not _KEY_RE.match(zotero_key or ""):
        raise _bad("非法文献键。", 400)
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    values = {str(k): v for k, v in coding_mod.get_coding_values(db, zotero_key).items()}
    note_map: dict[str, str] = {}
    for dim in coding_mod.list_dimensions(db):
        note = coding_mod.get_coding_note(db, int(dim["id"]), zotero_key)
        if note and (note.get("text") or "").strip():
            note_map[str(int(dim["id"]))] = note.get("text") or ""
    ctx = app.state.review_workflow.context(task_id, user)
    if ctx.actor_db.resolve() != db.resolve():
        raise HTTPException(403, "Coding evidence is limited to your own workspace.")
    return {"values": values, "notes": note_map, **app.state.review_workflow.evidence_state(ctx, zotero_key)}


@app.get("/api/tasks/{task_id}/workspace-worklist")
def workspace_worklist(task_id: str,
                       workspace: Literal["coding", "appraisal"],
                       scope: Literal["personal", "shared"] = "personal",
                       offset: int = Query(default=0, ge=0),
                       limit: int = Query(default=50, ge=1, le=100),
                       source_id: str | None = None,
                       status: Literal["no_scheme", "complete", "not_started", "missing_values", "missing_evidence", "saved", "consensus", "disagreement", "pending_review", "revision_mismatch"] | None = None,
                       user: dict = Depends(require_user)) -> dict:
    from custom_backend.workspace_worklist import personal_worklist, shared_coding_worklist
    if scope != "personal":
        if workspace != "coding":
            raise HTTPException(400, {"error_code": "workspace_scope_unsupported"})
        info = _task_or_404(task_id)
        if _coding_authorize(info, user, "coding:read_all") is not True or _coding_authorize(info, user, "consensus:read") is not True:
            raise HTTPException(403, "Task coding access denied.")
        owner_db = _coding_owner_db(info)
        if owner_db is None:
            raise _legacy_owner_migration_error()
        return shared_coding_worklist(app.state.review_workflow, task_id, user,
                                      offset, limit, source_id, status,
                                      _collaboration_store(info), coding_mod.list_dimensions(owner_db), owner_db)
    return personal_worklist(app.state.review_workflow, task_id, user, workspace,
                             offset, limit, source_id, status)


@app.get("/api/tasks/{task_id}/coding/queue")
def coding_queue_ep(task_id: str, screener: str | None = None,
                    user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        keys = coding_mod.coding_queue(db)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    # IRL-1 T1-D2/D1-68：已归档报告同样是本队列的活动视图排除项（与
    # /articles、各 work-queue 同口径）。归档标记只写属主库，团队成员的库
    # 永远空集——成员视角必须读**属主库**的归档键。读失败 = 未知：返回可
    # 重试 503 storage_unavailable，绝不静默当作无归档（否则归档报告会被
    # 放回一个仍可写入的编码队列）。
    _archived = _archived_report_keys_for_view(info, db, user)
    if _archived:
        keys = [k for k in keys if k not in _archived]
    by_key = {a.zotero_key: a for a in db_mod.list_articles(db, include_duplicates=True)}
    items = [
        {"zotero_key": k, "title": by_key[k].title, "year": by_key[k].year}
        for k in keys if k in by_key
    ]
    # 进度与队列同口径：把已过滤的键集交给 coding_progress（否则
    # progress.total 仍把归档报告算在队列里）。
    return {"queue": items, "total": len(items),
            "progress": coding_mod.coding_progress(
                db, owner_db=_coding_owner_db(info) or db,
                queue=[k for k in keys if k in by_key])}


@app.get("/api/tasks/{task_id}/coding/scheme")
def export_scheme_ep(task_id: str, screener: str | None = None,
                     user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    from coscreen import coding_evidence
    runtime = app.state.review_workflow
    # R6-C3（复审扫尾）：读锁键一律用规范 task_id（同上）。
    with runtime.lock(info.task_id):
        ctx = runtime.context(task_id, user)
        # S2 调用点收口（§2.8 279/403 站，main.py:5882/5883 对应现行
        # 6071/6072）：mapping/field_rows 坏库 → typed 503。
        mapping, _, _ = _coding_evidence_read(
            coding_evidence.mapping, db, ctx.owner_db)
        dims = _coding_evidence_read(coding_evidence.field_rows, db)
        scheme = coding_mod.export_scheme(db)
        for item, dim in zip(scheme['dimensions'], dims):
            if dim['id'] in mapping:
                item['field_id'] = mapping[dim['id']]
        return scheme


@app.post("/api/tasks/{task_id}/coding/scheme")
def import_scheme_ep(task_id: str, body: SchemeImportIn, screener: str | None = None,
                     user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    try:
        with app.state.review_workflow.schema_guard(task_id, user, db):
            n = coding_mod.import_scheme(db, body.scheme, replace=body.replace, trace_context=_trace_context(info, user, "import"))
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    except sqlite3.ProgrammingError:
        raise  # 调用写法缺陷不伪装成库不可用（tables_api 复审 #05 先例）
    except OSError as exc:
        # S2 调用点收口（§2.8 migrate 101-130 站，唯一生产调用 coding.py:908
        # ——方案导入体 ``evidence.migrate(db)`` 无局部兜底）：
        # coding_evidence 公共入口抛 StorageUnavailable（DatabaseError 子类），
        # 此端点此前只捕 ValueError → 全局 500；现 503 可重试。
        raise screener_library_busy_http() from exc
    except sqlite3.DatabaseError as exc:
        raise screener_library_busy_http() from exc
    return {"imported": n, **coding_dimensions(task_id, screener, user)}


# ---------------------------------------------------------------------------
# 研究级综述分析（每个筛选员的任务数据库独立）
# ---------------------------------------------------------------------------

@app.get("/api/analysis/measures")
def analysis_measure_registry(user: dict = Depends(require_user)) -> dict:
    from coscreen.measure_registry import registry_snapshot, CAUTIONS
    return {"measures": registry_snapshot(), "cautions": CAUTIONS}


@app.get("/api/tasks/{task_id}/analysis/studies")
def analysis_studies(task_id: str,
                     scope: Literal["personal", "shared"] = Query(default="personal"),
                     include_archived: bool = Query(default=False),
                     user: dict = Depends(require_user)) -> dict:
    # D1-8/D1-46：scope=shared 读属主库（团队共享图，成员须当前 reconciler），
    # personal 读本人筛选库；单人/legacy 任务两者指向同一文件，返回同一图。
    # 归档报告按 include_archived 过滤（reports[] 恒为在用报告）。
    from contextlib import closing
    from coscreen import review_corrections as corrections
    from coscreen import review_workflow as workflow_mod
    ctx = app.state.review_workflow.context(task_id, user)
    owner_db = _coding_owner_db(ctx.info)
    if scope == "shared" and owner_db is not None and owner_db != ctx.actor_db:
        if _coding_authorize(ctx.info, user, "coding:read_all") is not True:
            raise HTTPException(403, "Task access denied.")
        db = owner_db
    else:
        db = ctx.actor_db
    with closing(db_mod._connect(db)) as conn:
        if workflow_mod.has_table(conn, "workflow_state"):
            token = corrections.context_version(conn, ctx.info.dir, owner_db or db)["token"]
        else:
            # D1-60：库里没有工作流状态表（legacy/未迁移库）→ 如实给 null
            # （此库没有版本追踪），不得 500、不得给静默空串。
            token = None
    try:
        studies = analysis_mod.list_studies(db, include_archived=include_archived)
    except corrections.ArchiveUnavailable as exc:
        # D1-32「失败即关闭」：归档键读失败是**未知**，不是「没有归档」——
        # 必须译成可重试 503，绝不把归档报告当成在用报告返回。
        raise screener_library_busy_http() from exc
    return {"context_version": token, "scope": scope, "studies": studies}


@app.post("/api/tasks/{task_id}/analysis/studies")
def analysis_save_study(task_id: str, body: StudyIn, user: dict = Depends(require_user)) -> dict:
    from coscreen import review_corrections as corrections
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        analysis_mod.save_study(
            db, body.id, body.label, body.reports,
            links=[item.model_dump() for item in body.links] if body.links else None)
    except report_links_mod.ReviewReportsUpgradeError as exc:
        # D1-51：库需升级但升级失败 → 结构化 503；绝不退回旧 SQL 静默成功。
        # N-3：layout_conflict 须人工移除冲突对象，不可自动恢复 → 不可重试。
        raise HTTPException(503, {"error_code": "storage_unavailable",
                                  "message_key": "import_review.storage_unavailable",
                                  "params": {"reason": exc.code},
                                  "retryable": exc.code != report_links_mod.REASON_LAYOUT_CONFLICT}) from exc
    except ValueError as exc:
        raise _bad(exc) from exc
    try:
        return {"studies": analysis_mod.list_studies(db)}
    except corrections.ArchiveUnavailable as exc:
        # 保存已成功；读回态失败同样是「未知」——503 可重试，不让调用方
        # 误以为研究图为空（D1-32 同一口径）。
        raise screener_library_busy_http() from exc


@app.get("/api/tasks/{task_id}/analysis/summary")
def analysis_summary(task_id: str, dimension_id: int, kind: str = "categorical",
                     user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        if kind == "year":
            return analysis_mod.year_distribution(db, dimension_id)
        return analysis_mod.coding_summary(db, dimension_id, kind)
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/cross-tab")
def analysis_cross_tab(task_id: str, dimension_a: int, dimension_b: int,
                       user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        return analysis_mod.coding_cross_tab(db, dimension_a, dimension_b)
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/effects")
def analysis_effects(task_id: str, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"effects": analysis_mod.list_effects(db)}


@app.post("/api/tasks/{task_id}/analysis/effects/{result_id}/select")
def analysis_select_effect(task_id: str, result_id: int,
                           body: EffectSelectIn | None = None,
                           user: dict = Depends(require_user)) -> dict:
    # D1-48：reason 可选（旧前端不传 body 照常工作）；chosen_by 由服务端记录操作者。
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        selection = body or EffectSelectIn()
        analysis_mod.select_effect(db, result_id, reason=selection.reason, chosen_by=user["username"],
                                   expected_selected_result_id=selection.expected_selected_result_id,
                                   expected_selected_reason=selection.expected_selected_reason)
    except analysis_mod.EffectSelectionChanged as exc:
        raise HTTPException(409, {"code": "effect_selection_changed"}) from exc
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"effects": analysis_mod.list_effects(db)}


@app.post("/api/tasks/{task_id}/analysis/effects/{result_id}/direction")
def analysis_confirm_effect_direction(task_id: str, result_id: int,
                                      body: EffectDirectionConfirmationIn,
                                      user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        analysis_mod.confirm_effect_direction(
            db, result_id, body.effect_direction, body.source_locator,
            confirmed_by=user["username"],
            confirmed_at=datetime.now().isoformat(timespec="seconds"),
        )
    except ValueError as exc:
        # review67 L-04：404 不再钉死 core 异常文案全等（"effect result does not
        # exist" 一旦改写即静默降级 400）。改为按库内状态判定：失败后复查该
        # 效应是否仍存在，不存在 → 404；其余 ValueError 均为方向确认契约错误 → 400。
        if not any(effect["result_id"] == result_id
                   for effect in analysis_mod.list_effects(db)):
            raise _bad("effect result does not exist", 404) from exc
        raise _bad(exc) from exc
    return {"effects": analysis_mod.list_effects(db)}


@app.post("/api/tasks/{task_id}/analysis/calculate")
def analysis_calculate(task_id: str, body: EffectCalculateIn,
                       user: dict = Depends(require_user)) -> dict:
    _task_or_404(task_id)
    try:
        if body.measure in {"RR", "OR", "RD"}:
            if any(v is None for v in (body.events_t, body.total_t, body.events_c, body.total_c)):
                raise ValueError("both binary arms need events and totals")
            return analysis_mod.binary_effect(body.events_t, body.total_t, body.events_c, body.total_c, body.measure)
        if any(v is None for v in (body.n_t, body.mean_t, body.sd_t, body.n_c, body.mean_c, body.sd_c)):
            raise ValueError("both continuous arms need n, mean and SD")
        return analysis_mod.continuous_effect(body.n_t, body.mean_t, body.sd_t, body.n_c, body.mean_c, body.sd_c, body.measure)
    except ValueError as exc:
        raise _bad(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/effects")
def analysis_save_effect(task_id: str, body: EffectIn, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        values = body.model_dump(exclude={"standardizer", "effect_direction", "se_scale"})
        directional = body.measure not in NON_DIRECTIONAL_MEASURES
        if directional and body.effect_direction is None:
            raise ValueError("Choose how the effect direction maps to Comparison")
        if not directional and body.effect_direction is not None:
            raise ValueError("Effect direction is not applicable to this measure")
        if body.effect_direction:
            values["input_data"] = {"effect_direction": body.effect_direction}
        if body.measure in analysis_mod.RATIOS:
            if body.se_scale == "natural":
                raise ValueError("ratio SE must be supplied on the log analysis scale")
            values["input_data"] = {
                **values.get("input_data", {}),
                "se_scale": "log",
                "se_scale_declaration": "explicit" if body.se_scale == "log" else "legacy_implicit",
            }
        elif body.se_scale is not None:
            raise ValueError("se_scale is only supported for ratio measures")
        if body.measure == "SMD":
            if body.standardizer is None:
                raise ValueError("Choose the SMD standardizer: Hedges g (pooled SD) or Glass delta (control SD)")
            values["input_data"] = {**values.get("input_data", {}), "standardizer": body.standardizer,
                                    "bias_correction": "none" if body.standardizer == "control_arm_sd" else "hedges"}
        elif body.standardizer is not None:
            raise ValueError("standardizer is only supported for SMD")
        analysis_mod.save_effect(db, **values)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"effects": analysis_mod.list_effects(db)}


@app.post("/api/tasks/{task_id}/analysis/format-effects")
def analysis_save_format_effect(task_id: str, body: FormatEffectIn,
                                user: dict = Depends(require_user)) -> dict:
    if body.format_name == "binary_correlation_conversion":
        from coscreen.binary_correlation_conversion import calculate_binary_correlation_conversion as calculate_effect
    elif body.format_name == "zero_cell_binary":
        from coscreen.zero_cell_effects import calculate_zero_cell_effect as calculate_effect
    elif body.format_name == "survival_logrank_oe_v":
        from coscreen.survival_logrank_effect import calculate_survival_logrank_effect as calculate_effect
    elif body.format_name == "cluster_trial_design_effect":
        from coscreen.cluster_trial_effects import calculate_cluster_trial_effect as calculate_effect
    elif body.format_name == "cluster_trial_variable_size_design_effect":
        from coscreen.cluster_trial_variable_size import calculate_cluster_trial_variable_size_effect as calculate_effect
    elif body.format_name == "crossover_2x2_md":
        from coscreen.crossover_effects import calculate_crossover_effect as calculate_effect
    elif body.format_name in {"single_mean_direct", "single_proportion_direct", "single_rate_direct"}:
        from coscreen.single_group_direct import calculate_single_group_direct_effect as calculate_effect
    elif body.format_name == "glass_delta_two_arm":
        from coscreen.glass_delta_effect import calculate_glass_delta_effect as calculate_effect
    elif body.format_name == "ratio_of_means_two_arm":
        from coscreen.ratio_of_means_effect import calculate_ratio_of_means as calculate_effect
    elif body.format_name == "single_group_standardized_change":
        from coscreen.single_group_standardized_change import calculate_single_group_standardized_change as calculate_effect
    elif body.format_name.startswith("single_"):
        from coscreen.single_group_formats import calculate_single_group_effect as calculate_effect
    elif body.format_name in {"independent_t_n", "independent_p_n", "independent_f_n", "independent_d_n"}:
        from coscreen.test_statistic_effect_formats import calculate_test_statistic_effect as calculate_effect
    elif body.format_name.startswith(("paired_md_", "parallel_change_")):
        from coscreen.dependent_effect_formats import calculate_dependent_effect as calculate_effect
    else:
        from coscreen.effect_size_formats import calculate_effect

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        if body.standardizer is not None and body.format_name != "single_group_standardized_change":
            raise ValueError("standardizer is only supported for single-group standardized change")
        if body.format_name == "single_group_standardized_change":
            if body.standardizer is None:
                raise ValueError("choose the standardized-change denominator explicitly")
            result = calculate_effect(body.values, standardizer=body.standardizer)
            input_data = {**result["input_data"], "standardizer": body.standardizer,
                          "variance_method": result["variance_method"]}
            result.update(standardizer=body.standardizer, input_data=input_data)
        elif body.format_name == "zero_cell_binary":
            if set(body.values) != {"events_t", "total_t", "events_c", "total_c", "measure", "correction"}:
                raise ValueError("zero-cell values need events, totals, measure and explicit correction")
            result = calculate_effect(**body.values, source_key=body.source_key)
            if result["cell_status"] in {"double_zero", "all_event"}:
                raise ValueError("double-zero and all-event studies are uninformative for relative effects; save their original counts in the binary arm-data area")
            if not result["inverse_variance_ready"]:
                raise ValueError("selected correction does not yield a finite effect and SE; save original counts in the binary arm-data area")
            input_data = result
        else:
            result = (calculate_effect(body.values) if body.format_name in {"cluster_trial_design_effect", "cluster_trial_variable_size_design_effect", "survival_logrank_oe_v", "ratio_of_means_two_arm", "glass_delta_two_arm", "binary_correlation_conversion"}
                      else calculate_effect(body.format_name, body.values))
            input_data = result.get("input_data", body.values)
            if body.format_name in {"cluster_trial_design_effect", "cluster_trial_variable_size_design_effect"}:
                method_sources = ["Cochrane Handbook, chapter 23, sections 23.1.4–23.1.5 (cluster-trial design effects)."]
                if body.format_name == "cluster_trial_variable_size_design_effect":
                    method_sources.append("Eldridge et al. (2006), doi:10.1093/ije/dyl129; Rutterford et al. (2015), equation 17 (variable cluster sizes).")
                    if result.get("ci_method"):
                        method_sources.append("Donner & Klar (2000), Design and Analysis of Cluster Randomisation Trials in Health Research; Leyrat et al. (2018), doi:10.1093/ije/dyx169 (few-cluster interval).")
                input_data = {**input_data, "cluster_adjustment": result["cluster_adjustment"],
                              "assumptions": result["assumptions"], "method_sources": method_sources}
                result["input_data"] = input_data
            if body.format_name == "glass_delta_two_arm":
                input_data = {**input_data, "standardizer": result["standardizer"], "bias_correction": "none", "variance_method": "SMD1_LS"}
        directional = result["measure"] not in NON_DIRECTIONAL_MEASURES
        if directional:
            if body.effect_direction not in {"first_vs_second", "second_vs_first"}:
                raise ValueError("Choose how the effect direction maps to Comparison")
            input_data = {**input_data, "effect_direction": body.effect_direction}
            result["input_data"] = input_data
            result["effect_direction"] = body.effect_direction
        elif body.effect_direction not in {None, "not_applicable"}:
            raise ValueError("Effect direction is not applicable to this measure")
        result_id = analysis_mod.save_effect(db, body.study_id, body.comparison, body.outcome, body.timepoint,
                                             result["measure"], result["estimate"], result["se"],
                                             body.source_key, input_data,
                                             result.get("entry_method", body.format_name),
                                             append=body.append, source_locator=body.source_locator)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"effect": result, "result_id": result_id, "effects": analysis_mod.list_effects(db)}


@app.post("/api/tasks/{task_id}/analysis/zero-cell/preview")
def analysis_zero_cell_preview(task_id: str, body: ZeroCellPreviewIn,
                               user: dict = Depends(require_user)) -> dict:
    from coscreen.zero_cell_effects import calculate_zero_cell_effect
    _screener_db(_task_or_404(task_id), user["username"])
    try:
        return calculate_zero_cell_effect(**body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/arm-effects")
def analysis_save_arm_effect(task_id: str, body: ArmEffectIn,
                             user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        analysis_mod.save_arm_effect(db, **body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"effects": analysis_mod.list_effects(db)}


@app.post("/api/tasks/{task_id}/analysis/multi-arm-effects")
def analysis_save_multi_arm_effect(task_id: str, body: MultiArmEffectIn,
                                   user: dict = Depends(require_user)) -> dict:
    from coscreen import multi_arm_effects as multi_arm_mod

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        effect = multi_arm_mod.calculate_multi_arm_effect(
            body.measure, body.intervention_arms, body.comparator_arms, body.combination_rationale,
        )
        effect["input_data"]["effect_direction"] = body.effect_direction
        result_id = analysis_mod.save_effect(
            db, body.study_id, body.comparison, body.outcome, body.timepoint, body.measure,
            effect["estimate"], effect["se"], body.source_key, effect["input_data"],
            "multi-arm combination", append=body.append, source_locator=body.source_locator,
        )
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"effect": effect, "result_id": result_id, "effects": analysis_mod.list_effects(db)}


def _saved_synthesis_run(task_id: str, db, run_id: str, requested: dict, user=None) -> dict:
    """按 run_id 读保存运行并核对范围（只读；不重算、不按当前库补历史）。

    分层参数与保存运行不一致时返回 409 —— 绝不静默采用其中一份。归属校验
    只信 ``specification.project_id``（存在且不等于本任务即拒绝）；缺该键的
    旧运行（如 rob_v2）由筛选员库路径隔离兜底。
    """
    from contextlib import closing
    from coscreen.analysis_storage import load_analysis_run
    with closing(db_mod._connect(db)) as conn:
        run = load_analysis_run(conn, run_id)
    if run is None:
        raise HTTPException(404, {"error_code": "analysis_run_not_found",
                                  "message_key": "analysis.run_not_found", "params": {},
                                  "details": None, "message": "analysis run not found"})
    if user is not None:
        from custom_backend.analysis_review_guard import apply_review_uncertainty
        apply_review_uncertainty(app, task_id, user, db, run)
    specification = run.get("specification")
    if not isinstance(specification, dict):
        raise HTTPException(409, {"error_code": "analysis_run_input_unreadable",
                                  "message_key": "analysis.reproduction.analysis_run_input_unreadable",
                                  "params": {"unreadable": ["specification"]},
                                  "details": "stored analysis run has unparsable specification",
                                  "message": "stored analysis run has unparsable specification"})
    project_id = specification.get("project_id")
    mismatched = [field for field, value in requested.items()
                  if specification.get(field) != value]
    if mismatched or (project_id and project_id != task_id):
        params = {"mismatch_fields": mismatched}
        if project_id and project_id != task_id:
            params["expected_task_id"] = task_id
        raise HTTPException(409, {"error_code": "analysis_run_scope_mismatch",
                                  "message_key": "analysis.reproduction.scope_mismatch",
                                  "params": params,
                                  "details": "analysis run does not match the requested analysis scope",
                                  "message": "analysis run does not match the requested analysis scope"})
    if not isinstance(run.get("result"), dict):
        # 结果列不可解析时不能回放（也不能重算冒充保存结果）：与复算端点同码。
        raise HTTPException(409, {"error_code": "analysis_run_input_unreadable",
                                  "message_key": "analysis.reproduction.analysis_run_input_unreadable",
                                  "params": {"unreadable": ["result"]},
                                  "details": "stored analysis run has unparsable result",
                                  "message": "stored analysis run has unparsable result"})
    return run


def _guard_relations(info: tasks_mod.TaskInfo, db: Path) -> dict | None:
    """D1-59：综合输入守卫的关系来源固定为属主库。

    ``report_evidence_state``（个人行 actor=<用户> 与共享行 actor='*'）一律存
    放在属主库（custom_backend/report_evidence_api.py 只连 ctx.owner_db；
    legacy 无属主记录时 WorkflowContext 的 owner_db 也取 actor_db 兜底）——
    团队任务里成员自己的筛选员库读不到共享裁决，守卫必须改从属主库取关系，
    与效应/运行存放在哪个筛选员库无关。这里只读（mode=ro：不建库、零写入）
    算出关系索引，由各分析端点经 keyword-only ``relation_index`` 传给库层；
    库层不传时沿用「从传入连接算」的旧行为（向后兼容）。属主库不存在时返回
    None（尚无任何关系可读）；索引同时供读响应明示 relations_unreadable
    warn（D1-58，见 relation_index_issues）。
    """
    from contextlib import closing

    from coscreen import review_workflow

    owner = collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
    if owner is None:
        owner_db = db  # legacy（无属主记录）：筛选库即属主库（WorkflowContext 同口径）
    else:
        owner_db = _screener_db(info, str(owner["owner_username"]), ensure=False)
    if not Path(owner_db).is_file():
        return None
    with closing(review_workflow.connect(owner_db, read_only=True)) as conn:
        return analysis_mod.report_relation_index(conn)


def _run_review_fields(run: dict) -> dict:
    """冻结回放的复核状态附加字段（D1-75 / D2-29，只读，旧客户端零影响）。

    ``analysis_storage.load_analysis_run`` 直接返回 ``review_status`` /
    ``review_reason`` / ``review_marked_at``；旧路径缺这些键时按「无待复核」
    给 ``current``。读复核状态表出错时它给 ``current`` + ``review_status_unknown``
    ——「未知」不能当成「确认有效」，这里如实改标 ``unknown`` 并保留该标记。
    """
    if run.get("review_status_unknown"):
        return {"review_status": "unknown", "review_reason": None,
                "review_marked_at": None, "review_status_unknown": True}
    return {"review_status": run.get("review_status") or "current",
            "review_reason": run.get("review_reason") or None,
            "review_marked_at": run.get("review_marked_at") or None}


@app.get("/api/tasks/{task_id}/analysis/synthesis")
def analysis_synthesis(task_id: str, comparison: str, outcome: str, timepoint: str,
                       measure: str, model: str, ci_method: str, run_id: str | None = None,
                       user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    if run_id is not None:
        # 只读回放：给出 run_id 时直接返回保存结果，不重算；范围不符即 409。
        # 回放先于读关系索引（D1-75）：冻结回放是读历史，不受当前关系状态影响。
        run = _saved_synthesis_run(task_id, db, run_id, {
            "comparison": comparison, "outcome": outcome, "timepoint": timepoint,
            "measure": measure, "model": model, "ci_method": ci_method}, user)
        result = dict(run["result"])
        from custom_backend.heterogeneity_view import heterogeneity_intervals
        result["heterogeneity_intervals"] = heterogeneity_intervals(result)
        result.update(_run_review_fields(run))
        return result
    relations = _guard_relations(info, db)
    try:
        result = analysis_mod.synthesize(db, comparison, outcome, timepoint, measure, model, ci_method,
                                         relation_index=relations)
        from custom_backend.heterogeneity_view import heterogeneity_intervals
        result["heterogeneity_intervals"] = heterogeneity_intervals(result)
        issues = analysis_mod.relation_index_issues(relations or {})
        if issues:
            result["issues"] = issues  # D1-58：行损坏 → 依赖检查未能完整执行，读响应明示
        return result
    except ValueError as exc:
        raise _bad(exc) from exc


from coscreen.analysis_review_pending import StaleSourceRevision


def _analysis_source_revision(task_id, user):
    from contextlib import closing
    from coscreen import review_workflow, review_imports
    ctx = app.state.review_workflow.context(task_id, user)
    try:
        review_imports.migrate(ctx.owner_db)
        with closing(review_workflow.connect(ctx.owner_db, read_only=True)) as conn:
            row = conn.execute('SELECT catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
            if row is None:
                raise ValueError('task catalog revision is unavailable')
            return ctx.owner_db, int(row[0])
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise HTTPException(503, {'error_code': 'analysis_review_state_unavailable',
                                  'message_key': 'analysis_review_state_unavailable',
                                  'message': 'Analysis source state is unavailable'}) from exc


@app.post("/api/tasks/{task_id}/analysis/runs", responses={409: {"description": "Task facts changed during analysis; retry using current inputs."}, 503: {"description": "Analysis source state is unavailable."}})
def analysis_create_run(task_id: str, body: SynthesisRunIn,
                        user: dict = Depends(require_user)) -> dict:
    """Explicitly persist a synthesis; legacy GET remains recalculation-only."""
    from coscreen.analysis_storage import create_synthesis_run
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    owner_db, source_revision = _analysis_source_revision(task_id, user)
    relations = _guard_relations(info, db)
    try:
        specification = body.model_dump(exclude={"coding_freeze_id"})
        freeze = _run_coding_freeze(info, user, body.coding_freeze_id)
        return create_synthesis_run(db, specification, task_id, freeze,
                                     relation_index=relations, owner_db=owner_db,
                                     source_revision=source_revision)
    except StaleSourceRevision as exc:
        raise HTTPException(409, {'error_code': 'analysis_source_changed',
                                  'message_key': 'analysis_source_changed',
                                  'message': str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(400, {"error_code": "analysis_invalid_spec",
                                  "message_key": "analysis.invalid_spec", "params": {},
                                  "details": str(exc), "message": str(exc)}) from exc


@app.post("/api/tasks/{task_id}/analysis/dependent-gls/runs", responses={409: {"description": "Task facts or effect design changed during analysis."}, 503: {"description": "Analysis source state is unavailable."}})
def analysis_create_dependent_gls_run(task_id: str, body: dict,
                                      user: dict = Depends(require_user)) -> dict:
    from coscreen.dependent_effects import KernelError
    from coscreen.dependent_runs import create_dependent_gls_run
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    owner_db, source_revision = _analysis_source_revision(task_id, user)
    try:
        request = dict(body)
        freeze_id = request.pop("coding_freeze_id", None)
        freeze = _run_coding_freeze(info, user, freeze_id)
        return create_dependent_gls_run(db, task_id, request, freeze,
                                        owner_db=owner_db, source_revision=source_revision)
    except StaleSourceRevision as exc:
        raise HTTPException(409, {'error_code': 'analysis_source_changed',
                                  'message_key': 'analysis_source_changed',
                                  'message': str(exc)}) from exc
    except KernelError as exc:
        status = 409 if exc.code == "effect_design_conflict" else 400
        raise HTTPException(status, {"error_code": exc.code,
                                  "message_key": "analysis.dependent_gls_invalid", "params": exc.details,
                                  "details": str(exc), "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(400, {"error_code": "dependent_gls_invalid_spec",
                                  "message_key": "analysis.dependent_gls_invalid", "params": {},
                                  "details": str(exc), "message": str(exc)}) from exc


@app.post("/api/tasks/{task_id}/analysis/multilevel-reml/runs", responses={409: {"description": "Task facts or effect design changed during analysis."}, 503: {"description": "Analysis source state is unavailable."}})
def analysis_create_multilevel_run(task_id: str, body: dict,
                                   user: dict = Depends(require_user)) -> dict:
    from coscreen.dependent_effects import KernelError
    from coscreen.multilevel_runs import create_multilevel_run
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    owner_db, source_revision = _analysis_source_revision(task_id, user)
    request = dict(body)
    freeze_id = request.pop("coding_freeze_id", None)
    try:
        freeze = _run_coding_freeze(info, user, freeze_id)
        return create_multilevel_run(db, task_id, request, freeze,
                                     owner_db=owner_db, source_revision=source_revision)
    except StaleSourceRevision as exc:
        raise HTTPException(409, {'error_code': 'analysis_source_changed',
                                  'message_key': 'analysis_source_changed',
                                  'message': str(exc)}) from exc
    except KernelError as exc:
        status = 409 if exc.code == "effect_design_conflict" else 400
        raise HTTPException(status, {"error_code": exc.code,
                                  "message_key": "analysis.multilevel_invalid", "params": exc.details,
                                  "details": str(exc), "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(400, {"error_code": "multilevel_invalid_spec",
                                  "message_key": "analysis.multilevel_invalid", "params": {},
                                  "details": str(exc), "message": str(exc)}) from exc


@app.put("/api/tasks/{task_id}/analysis/effects/{result_id}/design")
def analysis_set_effect_design(task_id: str, result_id: int, body: EffectDesignIn,
                               user: dict = Depends(require_user)) -> dict:
    from contextlib import closing
    from coscreen.analysis_storage import set_effect_design
    db = _screener_db(_task_or_404(task_id), user["username"])
    with closing(db_mod._connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # review67 L-04：409 不再以 "revision conflict" 子串判 core 文案，
        # 改按库内状态预检（同一事务，参数绑定）：效应存在且
        # 其设计行当前修订号（无设计行视为 0）与 expected_revision 不一致 →
        # 结构化 409；core 的 ValueError 一律 → 400。效应不存在时不抢答 409，
        # 交给 core 报 unknown result ID（与原口径一致）。
        effect_exists = conn.execute(
            "SELECT 1 FROM review_effects WHERE result_id=?", (result_id,)).fetchone()
        current = conn.execute(
            "SELECT revision FROM review_effect_design WHERE result_id=?",
            (result_id,)).fetchone()
        if effect_exists is not None and body.expected_revision != (current[0] if current else 0):
            raise HTTPException(409, {"error_code": "effect_design_conflict",
                                      "message_key": "analysis.effect_design_invalid", "params": {},
                                      "details": "effect design revision conflict",
                                      "message": "effect design revision conflict"})
        try:
            return set_effect_design(conn, result_id, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(400, {"error_code": "effect_design_invalid",
                                      "message_key": "analysis.effect_design_invalid",
                                      "params": {}, "details": str(exc),
                                      "message": str(exc)}) from exc


@app.get("/api/tasks/{task_id}/analysis/report")
def analysis_synthesis_report(task_id: str, comparison: str, outcome: str, timepoint: str,
                              measure: str, model: str, ci_method: str,
                              format: str = Query(pattern="^(docx|pptx|tex)$"),
                              run_id: str | None = None,
                              user: dict = Depends(require_user)) -> Response:
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    if run_id is not None:
        # 只读回放：结果与来源标签都取自保存运行，不重算、不按当前库补历史。
        # 快照没有保存研究显示名，故以 study_id 作标签（不借用当前标题）。
        run = _saved_synthesis_run(task_id, db, run_id, {
            "comparison": comparison, "outcome": outcome, "timepoint": timepoint,
            "measure": measure, "model": model, "ci_method": ci_method}, user)
        result = dict(run["result"])
        snapshot = run.get("input_snapshot")
        if not isinstance(snapshot, dict):
            # 快照不可解析时不回放、也不重算冒充：与复算端点同码 409。
            raise HTTPException(409, {"error_code": "analysis_run_input_unreadable",
                                      "message_key": "analysis.reproduction.analysis_run_input_unreadable",
                                      "params": {"unreadable": ["input_snapshot"]},
                                      "details": "stored analysis run has unparsable input snapshot",
                                      "message": "stored analysis run has unparsable input snapshot"})
        source_articles = snapshot.get("source_articles") or {}
        result["effects"] = [dict(effect) for effect in result.get("effects") or []]
        for effect in result["effects"]:
            source = source_articles.get(effect.get("source_key")) or {}
            effect.update({
                "study_label": effect.get("study_id"),
                "source_title": source.get("title") or "",
                "source_authors": source.get("authors") or "",
                "source_year": source.get("year"),
                "source_journal": source.get("journal") or "",
                "source_doi": source.get("doi") or "",
            })
        from custom_backend.heterogeneity_view import heterogeneity_intervals
        result["heterogeneity_intervals"] = heterogeneity_intervals(result)
        result.update(_run_review_fields(run))
    else:
        relations = _guard_relations(info, db)
        try:
            result = analysis_mod.synthesize(db, comparison, outcome, timepoint, measure, model, ci_method,
                                             relation_index=relations)
            from custom_backend.heterogeneity_view import heterogeneity_intervals
            result["heterogeneity_intervals"] = heterogeneity_intervals(result)
        except ValueError as exc:
            raise _bad(exc) from exc

        labels = {study["id"]: study["label"] for study in analysis_mod.list_studies(db)}
        articles = {article.zotero_key: article for article in db_mod.list_articles(db)}
        for effect in result["effects"]:
            article = articles.get(effect["source_key"])
            effect.update({
                "study_label": labels.get(effect["study_id"], effect["study_id"]),
                "source_title": article.title if article else "",
                "source_authors": article.authors if article else "",
                "source_year": article.year if article else None,
                "source_journal": article.journal if article else "",
                "source_doi": article.doi if article else "",
            })

    from custom_backend.synthesis_report import build_docx, build_pptx, _heterogeneity_interval_note

    report = {"comparison": comparison, "outcome": outcome, "timepoint": timepoint,
              "measure": measure, "model": model, "ci_method": ci_method, "result": result,
              "heterogeneity_interval_note": _heterogeneity_interval_note(result)}
    if format == "tex":
        from custom_backend.analysis_audit_report import audit_response
        from custom_backend.synthesis_report import _citations, _number
        summary = ({"title": "Synthesis results", "columns": ["Measure", "Value"],
                    "rows": [["Pooled estimate", _number(result["pooled"])],
                             ["95% CI", f'{_number(result["ci_low"])} to {_number(result["ci_high"])}'],
                             ["Studies", result["n_studies"]],
                             ["Model / method", f'{result["model"]} / {result["method"]}']],
                    "note": "Study estimates and saved source inputs appear in the full audit below."},)
        return audit_response({**report, "citation_reminders": _citations(report)}, format,
                              "Synthesis report", summary, filename="reviewflow_synthesis")
    builder = build_docx if format == "docx" else build_pptx
    media_type = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                  if format == "docx" else
                  "application/vnd.openxmlformats-officedocument.presentationml.presentation")
    return Response(
        content=builder(report),
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=reviewflow_synthesis.{format}"},
    )


@app.get("/api/tasks/{task_id}/analysis/binary-pooling")
def analysis_binary_pooling(task_id: str, comparison: str, outcome: str, timepoint: str,
                            measure: str, method: str, user: dict = Depends(require_user),
                            format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    if method not in {"mh", "peto"} or measure not in {"RR", "OR", "RD"} or \
       (method == "peto" and measure != "OR"):
        raise _bad("MH supports RR, OR or RD; Peto supports OR only")
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    from coscreen.binary_arm_data import list_binary_arms
    chosen = (comparison, outcome, timepoint)
    raw_rows = [row for row in list_binary_arms(db)
                if (row["comparison"], row["outcome"], row["timepoint"]) == chosen]
    rows_by_study = {row["study_id"]: {**row, "input_data": row["arms"], "entry_method": "binary arms"}
                     for row in raw_rows}
    try:
        selected_rows = analysis_mod.selected_effects(db, *chosen, relation_index=relations)
    except ValueError as exc:
        raise _bad(exc) from exc
    for row in selected_rows:
        rows_by_study.setdefault(row["study_id"], row)
    rows = list(rows_by_study.values())
    if len(rows) < 2:
        raise _bad("at least two independent studies are required")
    if any(row["entry_method"] != "binary arms" or
           not isinstance(row["input_data"], dict) or
           set(row["input_data"]) != {"events_t", "total_t", "events_c", "total_c"}
           for row in rows):
        raise _bad("all selected studies need saved binary arm counts; manual estimates cannot be used")
    studies = [{"study_id": row["study_id"], **row["input_data"]} for row in rows]
    try:
        if method == "mh":
            from coscreen.mantel_haenszel import pool_mantel_haenszel
            result = pool_mantel_haenszel(studies, measure)
        else:
            from coscreen.peto import pool_peto
            result = pool_peto(studies)
    except ValueError as exc:
        raise _bad(exc) from exc
    result["sources"] = {row["study_id"]: row["source_key"] for row in rows}
    result['method_sources'] = [
        'Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., ch. 42, pp. 369–376; MH odds ratio and Peto one-step odds ratio.',
        'Harrer et al. (2022), Doing Meta-Analysis with R, ch. 4, pp. 115–119; verify the original book text. MH risk ratio and risk difference use their own estimator definitions.']
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Binary arm-count synthesis',
                     columns=['Method', 'Measure', 'Studies', 'Estimate', '95% CI low', '95% CI high'],
                     rows=[[result['method'], measure, result['n_studies'], result['pooled'],
                            result['ci_low'], result['ci_high']]],
                     note='Full selected arm counts, zero-information exclusions, source records and method references follow in the audit appendix. Verify the original methods and cite the reports.')
        return audit_response({**result, 'request':dict(comparison=comparison, outcome=outcome,
                              timepoint=timepoint, measure=measure, method=method), 'input_data':rows,
                              'source_articles':source_articles(db, rows)},
                              format, 'Binary pooling audit', tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/binary-arms")
def analysis_save_binary_arms(task_id: str, body: BinaryArmsIn,
                              user: dict = Depends(require_user)) -> dict:
    from coscreen.binary_arm_data import save_binary_arms, list_binary_arms
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        save_binary_arms(db, **body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"arms": list_binary_arms(db)}


@app.get("/api/tasks/{task_id}/analysis/binary-arms")
def analysis_list_binary_arms(task_id: str, user: dict = Depends(require_user)) -> dict:
    from coscreen.binary_arm_data import list_binary_arms
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"arms": list_binary_arms(db)}


@app.post("/api/tasks/{task_id}/analysis/single-group/counts")
def analysis_save_single_group_count(task_id: str, body: SingleGroupCountIn,
                                     user: dict = Depends(require_user)) -> dict:
    from coscreen.single_group_data import save_single_group_count, list_single_group_counts
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        result_id = save_single_group_count(db, **body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"result_id": result_id, "results": list_single_group_counts(db)}


@app.get("/api/tasks/{task_id}/analysis/single-group/counts")
def analysis_list_single_group_counts(task_id: str, user: dict = Depends(require_user)) -> dict:
    from coscreen.single_group_data import list_single_group_counts
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"results": list_single_group_counts(db)}


@app.post("/api/tasks/{task_id}/analysis/single-group/counts/{result_id}/select")
def analysis_select_single_group_count(task_id: str, result_id: int,
                                       user: dict = Depends(require_user)) -> dict:
    from coscreen.single_group_data import select_single_group_count, list_single_group_counts
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        select_single_group_count(db, result_id)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"results": list_single_group_counts(db)}


@app.get("/api/tasks/{task_id}/analysis/single-group/synthesis")
def analysis_single_group_synthesis(task_id: str, comparison: str, outcome: str,
                                    timepoint: str, kind: str,
                                    user: dict = Depends(require_user),
                                    format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.single_group_data import selected_single_group_counts
    from coscreen.single_group_glmm import pool_single_group_counts
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        rows = selected_single_group_counts(db, comparison, outcome, timepoint, kind)
        result = pool_single_group_counts(rows, kind)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = ([
        'Clopper & Pearson (1934), Biometrika 26:404–413, doi:10.1093/biomet/26.4.404; exact binomial interval for the common-proportion branch.',
        'Harrer et al. (2022), Doing Meta-Analysis with R, §§3.2.2 and 4.2.6; verify the original book text. Random branch: binomial-logit-normal GLMM with adaptive Gauss-Hermite quadrature.'
    ] if kind == 'proportion' else [
        'Garwood (1936), Biometrika 28:437–442, doi:10.1093/biomet/28.3-4.437; exact Poisson interval for the common-rate branch.',
        'Random branch: Poisson-log-normal GLMM with adaptive Gauss-Hermite quadrature; compare metafor rma.glmm documentation (https://wviechtb.github.io/metafor/reference/rma.glmm.html), verify the original method and person-time unit, and cite the method used.'
    ])
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Single-group event-count synthesis',
                     columns=['Branch', 'Method', 'Estimate', '95% CI low', '95% CI high', 'Status'],
                     rows=[[name, item.get('method') or item.get('model'), item.get('estimate'),
                            *(item.get('ci_95') or [None, None]), item.get('status', 'fitted')]
                           for name, item in [('Common parameter', result['fixed']),
                                              ('Random intercept', result['random'])]],
                     note=f"Kind={kind}; time unit={result['time_unit'] or 'not applicable'}. The common and random-intercept branches answer different questions; verify selected counts and cite the methods and source reports in the audit appendix.")
        return audit_response({**result, 'request':dict(comparison=comparison, outcome=outcome,
                              timepoint=timepoint, kind=kind),
                              'source_articles':source_articles(db, rows)}, format,
                              'Single-group count synthesis audit', tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/dependent-synthesis")
def analysis_dependent_synthesis(task_id: str, body: DependentSynthesisIn,
                                 user: dict = Depends(require_user),
                                 format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.dependent_synthesis import synthesize_dependent_effects
    from coscreen.pool_compatibility import require_compatible_effects

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        stored = analysis_mod.list_effects(db)
        result_ids = {result_id for block in body.blocks for result_id in block.result_ids}
        require_compatible_effects([row for row in stored if row["result_id"] in result_ids])
        result = synthesize_dependent_effects(
            stored, [block.model_dump() for block in body.blocks], body.model)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Cheung (2015), Meta-Analysis: A Structural Equation Modeling Approach, ch. 5, pp. 121–133; check the original book text and cite the applicable GLS or random-effects section.',
        'Within-study covariances and their source notes are analyst supplied; verify each covariance against the original report or prespecified assumption.']
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Dependent-outcome synthesis',
                     columns=['Outcome', 'Studies', 'Estimate', 'SE', '95% CI low', '95% CI high'],
                     rows=[[row['outcome'], row['n_studies'], row['estimate'], row['se'],
                            row['ci_lower'], row['ci_upper']] for row in result['estimates']],
                     note=f"Model={result['model']}; analysis scale={result['analysis_scale']}. Full covariance blocks, source notes, selected effects and method references follow in the audit appendix.")
        return audit_response({**result, 'request':body.model_dump(),
                              'source_articles':source_articles(db, result['input_snapshot']['effects'])}, format,
                              'Dependent-outcome synthesis audit', tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/multilevel/random-intercept")
def analysis_multilevel_random_intercept(task_id: str, body: MultilevelRandomIn,
                                         user: dict = Depends(require_user),
                                         format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.multilevel_random_intercept import fit_three_level_random_intercept
    from coscreen.pool_compatibility import require_compatible_effects
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        if not body.construct_confirmed:
            raise ValueError("confirm the included effects have the same clinical construct, units and direction")
        if len(set(body.result_ids)) != len(body.result_ids):
            raise ValueError("result IDs must be unique")
        if (body.sampling_error_assumption == "independent_within_studies") != (body.within_study_covariances is None):
            raise ValueError("supply complete within-study covariance exactly when that assumption is selected")
        stored = {row["result_id"]: row for row in analysis_mod.list_effects(db)}
        if any(result_id not in stored for result_id in body.result_ids):
            raise ValueError("each result ID must exist in this task")
        selected = [stored[result_id] for result_id in body.result_ids]
        if any(not row["selected"] for row in selected):
            raise ValueError("all included result variants must be selected")
        if any(row["measure"] != body.measure or row["comparison"] != body.comparison for row in selected):
            raise ValueError("all included effects must have the requested comparison and measure")
        require_compatible_effects(selected, body.measure)
        scale = "log" if body.measure in analysis_mod.RATIOS | {"LOG_RATE", "LOG_ROM", "PAIRED_OR"} else "logit" if body.measure == "LOGIT_PROP" else "fisher_z" if body.measure == "FISHER_Z" else "natural"
        effects = [{"study_id": row["study_id"], "source_id": row["source_key"],
                    "source_locator": row["source_locator"], "effect_id": str(row["result_id"]),
                    "estimate": math.log(row["estimate"]) if body.measure in analysis_mod.RATIOS else row["estimate"],
                    "variance": row["se"] ** 2} for row in selected]
        result = fit_three_level_random_intercept(effects, body.within_study_covariances)
        result["measure"] = body.measure
        result["analysis_scale"] = scale
        result["comparison"] = body.comparison
        result["included_results"] = [{key: row[key] for key in
                                      ("result_id", "study_id", "source_key", "source_locator", "outcome", "timepoint")}
                                     for row in selected]
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Cheung (2015), Meta-Analysis: A Structural Equation Modeling Approach, ch. 6, pp. 183–184, equations 6.1–6.7; verify the original book text.',
        'Cheung (2014), Psychological Methods 19:211–229, doi:10.1037/a0032968; three-level dependent-effects model.',
        'Konstantopoulos (2011), Research Synthesis Methods 2:61–76, doi:10.1002/jrsm.35; variance components in three-level meta-analysis.']
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Three-level random-intercept synthesis',
                     columns=['Effects', 'Studies', 'Common mean', 'SE', '95% CI low', '95% CI high', 'Study variance', 'Within-study effect variance'],
                     rows=[[result['n_effects'], result['n_studies'], result['estimate'], result['se'],
                            *result['ci_95'], result['variance_components']['study'],
                            result['variance_components']['effect_within_study']]],
                     note=f"REML; sampling error assumption={body.sampling_error_assumption}. Full selected effects, supplied covariance matrices, optimizer diagnostics, parameters and method sources follow in the appendix.")
        return audit_response({**result, 'request':body.model_dump(), 'source_effects':selected,
                               'source_articles':source_articles(db, selected)},
                              format, 'Three-level synthesis audit', tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/leave-one-out")
def analysis_leave_one_out(task_id: str, comparison: str, outcome: str, timepoint: str,
                           measure: str, model: str, ci_method: str,
                           user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        return {"results": analysis_mod.leave_one_out(db, comparison, outcome, timepoint,
                                                      measure, model, ci_method,
                                                      relation_index=relations)}
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/influence")
def analysis_influence(task_id: str, comparison: str, outcome: str, timepoint: str,
                       measure: str, model: str,
                       user: dict = Depends(require_user),
                       format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.influence_diagnostics import influence_diagnostics
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, comparison, outcome, timepoint, measure,
                                             relation_index=relations)
        result = {"model": model, "measure": measure,
                  "results": influence_diagnostics(rows, measure, model),
                  "method_sources": [
                      "Viechtbauer & Cheung (2010), Research Synthesis Methods 1:112–125, doi:10.1002/jrsm.11; study-level influence and deleted-residual diagnostics.",
                      "Harrer et al. (2022), Doing Meta-Analysis with R, §5.4.2, pp. 156–162; verify the original book text."]}
        if format:
            from custom_backend.analysis_audit_report import audit_response
            table = dict(title='Study-level influence diagnostics',
                         columns=['Study', 'Source', 'Deleted pooled estimate', 'Deleted tau-squared', 'Externally standardized residual', "Cook's distance"],
                         rows=[[row['study_id'], row['source_key'], row['leave_one_out_pooled_analysis'],
                                row['leave_one_out_tau2'], row['externally_standardized_residual'], row['cooks_distance']]
                               for row in result['results']],
                         note='Each study is deleted and the selected model refitted. Diagnostics are not automatic exclusion rules; verify source records and cite the methods.')
            return audit_response({**result, 'request':dict(comparison=comparison, outcome=outcome,
                                  timepoint=timepoint, measure=measure, model=model), 'input_data':rows,
                                   'source_articles':source_articles(db, rows)},
                                  format, 'Influence diagnostics audit', tables=[table])
        return result
    except ValueError as exc:
        raise _bad(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/bayesian/normal-meta")
def analysis_bayesian_normal_meta(task_id: str, body: BayesianNormalMetaIn,
                                  user: dict = Depends(require_user),
                                  format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.bayesian_normal_meta import fit_bayesian_normal_meta
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, body.comparison, body.outcome,
                                             body.timepoint, body.measure,
                                             relation_index=relations)
        result = fit_bayesian_normal_meta(rows, mu_prior_mean=body.mu_prior_mean,
                                          mu_prior_sd=body.mu_prior_sd,
                                          tau_prior_scale=body.tau_prior_scale)
        result["sources"] = [{"study_id": row["study_id"], "source_key": row["source_key"],
                              "source_locator": row["source_locator"], "result_id": row["result_id"]}
                             for row in rows]
        result['request'] = body.model_dump()
        result['method_sources'] = [
            'Grant & Di Tanna (2025), Bayesian Meta-Analysis, ch. 4.1 and §§4.2.1, 4.2.3, 4.4.4; verify the original book text.',
            'Prespecify and justify Normal μ and half-Normal τ priors; compare plausible prior choices before publication.',
        ]
        if format:
            from custom_backend.analysis_audit_report import audit_response
            table = dict(title='Bayesian posterior summary',
                columns=['Parameter','Mean','Median','95% credible interval'],
                rows=[[label,result[key]['mean'],result[key]['median'],result[key]['credible_interval_95']]
                      for key,label in [('mu','μ'),('tau','τ')]],
                note=f"Measure={body.measure}; analysis scale={result['analysis_scale']}; priors={result['priors']}. Posterior summaries condition on the selected independent effects and their known SEs. Full input effects, numerical integration diagnostics and citations follow in the audit appendix.")
            return audit_response({**result,'input_data':rows,
                                   'source_articles':source_articles(db, rows)},
                                  format,'Bayesian synthesis audit',tables=[table])
        return result
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/tau2/profile-interval")
def analysis_tau2_profile_interval(task_id: str, comparison: str, outcome: str,
                                   timepoint: str, measure: str,
                                   user: dict = Depends(require_user),
                                   format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.tau_profile_interval import profile_likelihood_tau2_interval
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, comparison, outcome, timepoint, measure,
                                             relation_index=relations)
        effects = [math.log(row["estimate"]) if measure in analysis_mod.RATIOS else row["estimate"]
                   for row in rows]
        result = profile_likelihood_tau2_interval(effects, [row["se"] ** 2 for row in rows])
        result["measure"] = measure
        result["scale"] = ("log" if measure in analysis_mod.RATIOS | {"LOG_RATE", "LOG_ROM", "PAIRED_OR"}
                           else "logit" if measure == "LOGIT_PROP"
                           else "fisher_z" if measure == "FISHER_Z" else "natural")
        result["sources"] = [{"study_id": row["study_id"], "source_key": row["source_key"],
                              "result_id": row["result_id"]} for row in rows]
        result['method_sources'] = [
            'Viechtbauer (2007), Statistics in Medicine 26:37–52, doi:10.1002/sim.2514; heterogeneity interval methods.',
            'Harrer et al. (2022), Doing Meta-Analysis with R, §4.1.2.1, pp. 102–104, provides REML context; verify the original book text. The interval here uses an asymptotic REML profile-likelihood cutoff.']
        if format:
            from custom_backend.analysis_audit_report import audit_response
            table = dict(title='REML profile-likelihood tau-squared interval',
                         columns=['Tau-squared estimate', '95% lower', '95% upper', 'Converged', 'Analysis scale'],
                         rows=[[result['estimate'], result['lower'], result['upper'],
                                result['converged'], result['scale']]],
                         note='Profile-likelihood interval for between-study variance; upper bound may be unavailable. Verify selected effects and cite the original method.')
            return audit_response({**result, 'request':dict(comparison=comparison, outcome=outcome,
                                  timepoint=timepoint, measure=measure), 'input_data':rows,
                                   'source_articles':source_articles(db, rows)},
                                  format, 'Tau-squared profile interval audit', tables=[table])
        return result
    except (ValueError, RuntimeError) as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/advanced/{method}")
def analysis_advanced(task_id: str, method: str, comparison: str, outcome: str,
                      timepoint: str, measure: str, dimension_id: int | None = None,
                      model: str | None = None, user: dict = Depends(require_user)) -> dict:
    methods = {"subgroup": advanced_mod.subgroup,
               "meta-regression": advanced_mod.meta_regression,
               "small-study-effects": advanced_mod.small_study_effects,
               "cumulative": advanced_mod.cumulative}
    if method not in methods:
        raise _bad("unknown advanced analysis method")
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    args = (db, comparison, outcome, timepoint, measure)
    try:
        if method in {"subgroup", "meta-regression", "cumulative"}:
            if dimension_id is None:
                raise ValueError("coding dimension is required")
            args += (dimension_id,)
        if method == "cumulative":
            if model is None:
                raise ValueError("choose a cumulative synthesis model explicitly")
            # MM5-06：model 白名单与 review_analysis.synthesize 同口径。修前未校验，
            # 未知值（如 "bogus"/"fixed "）在 cumulative 内部 KeyError 被全局兜底
            # 统一成 500；非法值必须走 ValueError -> 400。
            if model not in {"fixed", "random", "random_pm", "random_reml"}:
                raise ValueError("unsupported cumulative synthesis model")
            args += (model,)
        return methods[method](*args, relation_index=relations)
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/publication-bias")
def analysis_publication_bias(task_id: str, comparison: str, outcome: str, timepoint: str,
                              measure: str, method: str, user: dict = Depends(require_user),
                              format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.publication_bias import diagnose_publication_bias

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, comparison, outcome, timepoint, measure,
                                             relation_index=relations)
        result = diagnose_publication_bias(rows, measure, method)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = ([
        'Begg & Mazumdar (1994), Biometrics 50:1088–1101, doi:10.2307/2533446.',
    ] if method == 'rank_correlation' else [
        'Rosenthal (1979), Psychological Bulletin 86:638–641, doi:10.1037/0033-2909.86.3.638.',
    ])
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Publication-bias diagnostic',
            columns=['Method','Studies','Statistic','Value','p-value'],
            rows=[[result['method_name'],result['n_studies'],
                   result.get('statistic_name','Fail-safe N'),
                   result.get('statistic',result.get('fail_safe_n')),
                   result.get('p_value',result.get('combined_p_value'))]],
            note='This diagnostic does not establish publication bias. Full source effects, assumptions, parameters and citations follow in the audit appendix.')
        return audit_response({**result,'request':dict(comparison=comparison,outcome=outcome,
                              timepoint=timepoint,measure=measure,method=method),
                              'input_data':rows,'source_articles':source_articles(db, rows)},
                              format,'Publication-bias audit',tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/publication-bias/orwin")
def analysis_orwin(task_id: str, body: OrwinIn, user: dict = Depends(require_user),
                   format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.orwin_fail_safe import calculate_orwin_fail_safe
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, body.comparison, body.outcome, body.timepoint, body.measure,
                                             relation_index=relations)
        result = calculate_orwin_fail_safe(rows, body.measure, body.target_effect, body.missing_effect)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Orwin (1983), Journal of Educational Statistics 8:157–159, doi:10.3102/10769986008002157.',
        'Card (2012), Applied Meta-Analysis for Social Science Research, ch. 11, pp. 271–275; verify the original book text.',
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Orwin sensitivity count',
            columns=['Studies','Observed mean','Target effect','Missing-study mean','Fail-safe N'],
            rows=[[result['n_studies'],result['observed_mean'],result['target_effect'],
                   result['missing_effect'],result['fail_safe_n']]],
            note='Assumed missing-study mean and target are on the analysis scale. This count does not estimate actual missing studies. Full source effects, assumptions and citations follow in the audit appendix.')
        return audit_response({**result,'request':body.model_dump(),'input_data':rows,
                               'source_articles':source_articles(db, rows)},format,
                              'Orwin sensitivity audit',tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/publication-bias/trim-fill")
def analysis_trim_fill(task_id: str, body: TrimFillIn, user: dict = Depends(require_user),
                       format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, body.comparison, body.outcome, body.timepoint, body.measure,
                                             relation_index=relations)
        if body.estimator == "L0" and body.pooling_method == "FE":
            from coscreen.trim_fill import trim_and_fill
            result = trim_and_fill(rows, body.measure, body.side)
        else:
            from coscreen.trim_fill_extended import trim_and_fill_extended
            result = trim_and_fill_extended(rows, body.measure, body.side,
                                           estimator=body.estimator, pooling_method=body.pooling_method)
        result.update(request=body.model_dump(), input_data=rows, method_sources=[
            "Duval & Tweedie (2000), JASA 95:89–98, doi:10.1080/01621459.2000.10473905",
            "Duval & Tweedie (2000), Biometrics 56:455–463, doi:10.1111/j.0006-341X.2000.00455.x",
        ])
        if format:
            from custom_backend.analysis_audit_report import audit_response
            table = dict(title='Trim-and-fill sensitivity',
                columns=['Series','Pooled estimate','95% CI','τ²'],
                rows=[[label,item['pooled'],f"{item['ci_low']} to {item['ci_high']}",result.get(key)]
                      for label,item,key in [('Observed',result['observed'],'observed_tau2'),
                                             ('Filled',result['adjusted'],'adjusted_tau2')]],
                note=f"Estimator={body.estimator}; side={body.side}; pooling={body.pooling_method}; imputed studies={result['n_missing']}. Imputed studies are hypothetical; the filled value is a sensitivity estimate. Full source effects, imputation trace, parameters and citations follow in the audit appendix.")
            return audit_response({**result,'source_articles':source_articles(db, rows)},
                                  format,'Trim-and-fill audit',tables=[table])
        return result
    except (ValueError, RuntimeError) as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/publication-bias/pet-peese")
def analysis_pet_peese(task_id: str, comparison: str, outcome: str, timepoint: str,
                       measure: str, user: dict = Depends(require_user),
                       format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.pet_peese import diagnose_pet_peese
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, comparison, outcome, timepoint, measure,
                                             relation_index=relations)
        result = diagnose_pet_peese(rows, measure)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Stanley (2008), Oxford Bulletin of Economics and Statistics, doi:10.1111/j.1468-0084.2007.00487.x.',
        'Stanley & Doucouliagos (2014), Research Synthesis Methods, doi:10.1002/jrsm.1095.',
        'Harrer et al. (2022), Doing Meta-Analysis with R, ch. 9, p. 242; verify the original book text.',
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='PET and PEESE coefficients',
            columns=['Fit','Term','Estimate','SE','95% CI'],
            rows=[[name,term,item['estimate'],item['se'],
                   f"{item['ci_low']} to {item['ci_high']}"]
                  for name,fit in result['fits'].items()
                  for term,item in fit['coefficients'].items()],
            note='Separate inverse-variance WLS sensitivity fits; intercepts extrapolate to SE=0. They do not prove publication bias or provide a causal correction. Full source effects, model parameters and citations follow in the audit appendix.')
        return audit_response({**result,'request':dict(comparison=comparison,outcome=outcome,
                              timepoint=timepoint,measure=measure),
                              'input_data':rows,'source_articles':source_articles(db, rows)},
                              format,'PET and PEESE audit',tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/meta-regression/multiple")
def analysis_meta_regression_multiple(task_id: str, body: MultiMetaRegressionIn,
                                      user: dict = Depends(require_user),
                                      format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.meta_regression_model import fit_meta_regression

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    dims = {dim["id"]: dim for dim in coding_mod.list_dimensions(db)}
    ids = [item.dimension_id for item in body.moderators]
    if len(set(ids)) != len(ids) or any(dim_id not in dims for dim_id in ids):
        raise _bad("moderator dimensions must be distinct and exist in this task")
    try:
        rows = analysis_mod.selected_effects(db, body.comparison, body.outcome, body.timepoint, body.measure,
                                             relation_index=relations)
    except ValueError as exc:
        raise _bad(exc) from exc
    if body.vcov_type is None:
        if body.model is not None or body.level is not None:
            raise _bad("model and level here require an explicit robust vcov_type")
        if len(rows) < 10:
            raise _bad("meta-regression requires at least ten independent studies")
    elif body.model is None or body.level is None or body.ci_method != "normal":
        raise _bad("robust inference requires explicit model and level; do not combine it with Knapp-Hartung")
    covariates = {row["study_id"]: {} for row in rows}
    spec, references = {}, {}
    try:
        for item in body.moderators:
            key = f"d{item.dimension_id}"
            values = advanced_mod._characteristics(db, rows, item.dimension_id)
            spec[key] = item.kind
            if item.kind == "categorical":
                if not item.reference or not item.reference.strip():
                    raise ValueError(f"reference level required for {dims[item.dimension_id]['name']}")
                references[key] = item.reference.strip()
            elif item.reference is not None:
                raise ValueError("continuous moderator cannot have a reference level")
            for study_id, raw in values.items():
                if item.kind == "continuous":
                    try:
                        value = float(raw)
                    except ValueError as exc:
                        raise ValueError(f"non-numeric moderator in study {study_id}") from exc
                    if not math.isfinite(value):
                        raise ValueError(f"non-finite moderator in study {study_id}")
                else:
                    value = raw.strip()
                covariates[study_id][key] = value
        interactions = []
        for a, b in body.interactions:
            if a == b or a not in ids or b not in ids:
                raise ValueError("interactions require two distinct selected moderators")
            pair = (f"d{a}", f"d{b}")
            if pair in interactions or pair[::-1] in interactions:
                raise ValueError("duplicate interaction")
            interactions.append(pair)
        if body.vcov_type:
            from custom_backend.robust_regression_view import fit_robust_view
            result = fit_robust_view(rows,covariates,spec,references,interactions,
                measure=body.measure,model=body.model,vcov_type=body.vcov_type,level=body.level)
            result['request'] = body.model_dump()
        else:
            result = fit_meta_regression(rows, covariates, spec, references, interactions, body.ci_method)
            result['tau2_method'] = 'profile REML'
            result['method_sources'] = [
                'Harrer et al. (2022), Doing Meta-Analysis with R, ch. 8, pp. 199–215: study-level meta-regression and REML context; verify the original book.',
                'Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., ch. 22: moderator coding and interpretation; its worked random-effects example uses a different tau-squared estimator.',
                ('Knapp & Hartung (2003), DOI 10.1002/sim.1482: t-based inference. This implementation uses modified Knapp–Hartung with max(1, residual Q/df), equivalent to metafor test=adhoc, not its unmodified test=knha.'
                 if body.ci_method == 'knha' else 'Normal Wald coefficient intervals and tests; consider a modified Knapp–Hartung sensitivity analysis when appropriate.'),
            ]
    except ValueError as exc:
        raise _bad(exc) from exc
    result["moderator_labels"] = {f"d{dim_id}": dims[dim_id]["name"] for dim_id in ids}
    result["sources"] = [{key: row.get(key) for key in ("study_id", "source_key", "source_locator", "result_id")}
                         for row in rows]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        return audit_response({**result, 'request': body.model_dump(),
                               'source_effects': rows, 'coded_moderators': covariates,
                               'source_articles':source_articles(db, rows)},
                              format, 'Meta-regression audit')
    return result


@app.get("/api/tasks/{task_id}/analysis/network")
def analysis_network(task_id: str, outcome: str, timepoint: str, measure: str,
                     reference: str, user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        return network_mod.synthesize(db, outcome, timepoint, measure, reference,
                                      relation_index=relations)
    except ValueError as exc:
        raise _bad(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/network/studies")
def save_network_study_ep(task_id: str, body: NetworkStudyIn,
                          user: dict = Depends(require_user)) -> dict:
    from coscreen.network_gls import validate_study
    from coscreen.network_study_data import save_network_study

    db = _screener_db(_task_or_404(task_id), user["username"])
    study = body.model_dump()
    try:
        validate_study(study, body.measure)
        save_network_study(db, body.study_id, body.outcome, body.timepoint, body.measure,
                           study["contrasts"], body.covariance, body.covariance_scale,
                           body.source_key, source_locator=body.source_locator)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"study_id": body.study_id, "n_contrasts": len(body.contrasts)}


@app.post("/api/tasks/{task_id}/analysis/network/from-arms")
def save_network_from_arms_ep(task_id: str, body: NetworkArmsIn,
                              user: dict = Depends(require_user)) -> dict:
    from coscreen.network_arm_covariance import arm_summaries_to_network_study
    from coscreen.network_study_data import save_network_study
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        study = arm_summaries_to_network_study(body.study_id, body.arms,
                                               body.measure, body.reference)
        save_network_study(db, body.study_id, body.outcome, body.timepoint, body.measure,
                           study["contrasts"], study["covariance"],
                           study["covariance_scale"], body.source_key,
                           input_arms=body.arms, source_locator=body.source_locator)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"study": study, "source_key": body.source_key,
            "input_arms": body.arms}


@app.get("/api/tasks/{task_id}/analysis/network/studies")
def list_network_studies_ep(task_id: str, outcome: str, timepoint: str, measure: str,
                            user: dict = Depends(require_user)) -> dict:
    from coscreen.network_study_data import list_network_studies

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        return {"studies": list_network_studies(db, outcome, timepoint, measure)}
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/tasks/{task_id}/analysis/network/gls")
def analysis_network_gls_ep(task_id: str, outcome: str, timepoint: str, measure: str,
                            reference: str, model: str,
                            user: dict = Depends(require_user),
                            format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.network_study_data import list_network_studies

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        studies = list_network_studies(db, outcome, timepoint, measure)
        if model == "fixed":
            from coscreen.network_gls import synthesize_network
            result = synthesize_network(studies, measure, reference)
        elif model == "random_reml_common_tau":
            from coscreen.network_random import synthesize_network_random
            result = synthesize_network_random(studies, measure, reference)
        else:
            raise ValueError("network model must be fixed or random_reml_common_tau")
    except ValueError as exc:
        raise _bad(exc) from exc
    result["sources"] = {study["study_id"]: study["source_key"] for study in studies}
    result["method_sources"] = [
        "Harrer et al. (2022), Doing Meta-Analysis with R, ch. 12, pp. 336–338; verify the original book text.",
        "Hedges (2019), Handbook of Research Synthesis and Meta-Analysis, ch. 13, pp. 282–283.",
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        random_note = (f" Common-network REML τ²={result['random_effects']['tau2']} "
                       f"({result['random_effects']['scale']} variance scale)."
                       if result.get('random_effects') else '')
        table = dict(title='Network treatment estimates',
            columns=['Treatment','Comparator','Estimate',
                     f"SE ({result['estimates'][0]['se_scale']} scale)",'95% CI'],
            rows=[[row['treatment'],row['comparator'],row['estimate'],row['se'],
                   f"{row['ci_low']} to {row['ci_high']}"] for row in result['estimates']],
            note=f"Model={model}; reference={reference}; measure={measure}.{random_note} Residual Q is not a formal inconsistency test. Full contrast covariance, model diagnostics, parameters and citations follow in the audit appendix.")
        return audit_response({**result,'request':dict(outcome=outcome,timepoint=timepoint,
                              measure=measure,reference=reference,model=model),
                              'source_studies':studies,
                              'source_articles':source_articles(db, studies)},
                              format,'Network synthesis audit',tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/network/inconsistency")
def analysis_network_inconsistency_ep(task_id: str, outcome: str, timepoint: str,
                                      measure: str, model: Literal["fixed", "within_designs_moment", "preset"],
                                      user: dict = Depends(require_user),
                                      reference: str | None = None, tau2: float | None = None,
                                      format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.network_study_data import list_network_studies
    from coscreen.network_inconsistency import assess_network_inconsistency

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        studies = list_network_studies(db, outcome, timepoint, measure)
        if model == "fixed":
            if tau2 is not None:
                raise ValueError("Fixed-effect inconsistency does not accept a tau-squared input")
            result = assess_network_inconsistency(studies, measure)
        else:
            from coscreen.network_random_inconsistency import assess_network_random_inconsistency
            if not reference or not reference.strip():
                raise ValueError("Choose a reference treatment for random-effects inconsistency")
            if (model == "preset") != (tau2 is not None):
                raise ValueError("Provide tau-squared only for the explicit preset strategy")
            result = assess_network_random_inconsistency(studies, measure, reference, tau2=tau2)
        result["requested_model"] = model
        result["method_sources"] = [
            "Higgins et al. (2012), Research Synthesis Methods 3:98–110, doi:10.1002/jrsm.1044",
            "Jackson et al. (2012), Statistics in Medicine 31:3805–3820, doi:10.1002/sim.5453",
        ]
    except ValueError as exc:
        raise _bad(exc) from exc
    result["sources"] = {study["study_id"]: study["source_key"] for study in studies}
    result["source_locators"] = {study["study_id"]: study.get("source_locator", "") for study in studies}
    if format:
        from custom_backend.analysis_audit_report import audit_response
        h = result.get('heterogeneity')
        variance_note = (f" Within-designs or preset τ²={h['tau2']} ({h['source']}; "
                         f"{h['scale']} variance scale); whole-network REML τ²="
                         f"{h['consistency_reml']['tau2'] if h['consistency_reml']['tau2'] is not None else 'unavailable'}." if h else '')
        table = dict(title='Between-design inconsistency',
            columns=['Component','Q','df','p'],
            rows=[['Total',result['q_total'],result['df_total'],'—'],
                  ['Within designs',result['q_within_designs'],result['df_within_designs'],'—'],
                  ['Between designs',result['q_between_designs'],result['df_between_designs'],result['p_value']]],
            note=f"Model={model}; reference={reference}; preset tau-squared={tau2}.{variance_note} A non-significant result does not establish consistency or transitivity. Full source contrasts, covariance matrices and methods follow in the audit appendix.")
        return audit_response({**result,'request':dict(outcome=outcome,timepoint=timepoint,measure=measure,
                              model=model,reference=reference,tau2=tau2),'source_studies':studies,
                              'source_articles':source_articles(db, studies)},
                              format,'Network inconsistency audit',tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/network/node-split")
def analysis_network_node_split_ep(task_id: str, outcome: str, timepoint: str,
                                   measure: str, treatment: str, comparator: str, model: str,
                                   user: dict = Depends(require_user),
                                   format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.network_study_data import list_network_studies
    if model == "fixed":
        from coscreen.network_node_split import split_network_contrast as split
    elif model == "random":
        from coscreen.network_random_node_split import split_network_contrast_random as split
    else:
        raise _bad("model must be fixed or random")
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        studies = list_network_studies(db, outcome, timepoint, measure)
        result = split(studies, measure, treatment, comparator)
    except ValueError as exc:
        raise _bad(exc) from exc
    result["sources"] = {study["study_id"]: study["source_key"] for study in studies}
    result["source_locators"] = {study["study_id"]: study.get("source_locator", "") for study in studies}
    result["method_sources"] = [
        "Harrer et al. (2022), Doing Meta-Analysis with R, ch. 12, pp. 352–353; verify the original book text.",
        "Dias et al. (2010), Statistics in Medicine, doi:10.1002/sim.3767.",
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        partition_note = (f" Partition REML τ²: direct={result['direct']['tau2']}, "
                          f"indirect={result['indirect']['tau2']} "
                          f"({result['direct']['tau2_scale']} variance scale)."
                          if model == 'random' else '')
        table = dict(title='Direct and indirect evidence',
            columns=['Evidence','Estimate',f"SE ({result['direct']['se_scale']} scale)",
                     '95% CI','Study IDs'],
            rows=[[label,row['estimate'],row['se'],f"{row['ci_low']} to {row['ci_high']}",
                   ', '.join(row['study_ids'])] for label,row in
                  [('Direct',result['direct']),('Indirect',result['indirect'])]],
            note=f"Model={model}; treatment={treatment}; comparator={comparator}; disagreement p={result['disagreement']['p_value']}.{partition_note} This local diagnostic does not assess transitivity. Random effects use partition-specific REML tau-squared, unlike netmeta's full-network convention. Full source blocks, covariance, parameters and citations follow in the audit appendix.")
        return audit_response({**result,'request':dict(outcome=outcome,timepoint=timepoint,
                              measure=measure,treatment=treatment,comparator=comparator,model=model),
                              'source_studies':studies,
                              'source_articles':source_articles(db, studies)},
                              format,'Network node-split audit',tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/network/pscores")
def analysis_network_pscores_ep(task_id: str, outcome: str, timepoint: str, measure: str,
                                reference: str, benefit: str,
                                user: dict = Depends(require_user),
                                format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.network_study_data import list_network_studies
    from coscreen.network_random import synthesize_network_random
    from coscreen.network_pscores import rank_network_pscores

    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        studies = list_network_studies(db, outcome, timepoint, measure)
        result = rank_network_pscores(
            synthesize_network_random(studies, measure, reference), benefit=benefit)
    except ValueError as exc:
        raise _bad(exc) from exc
    result["sources"] = {study["study_id"]: study["source_key"] for study in studies}
    result["method_sources"] = [
        "Rücker & Schwarzer (2015), BMC Medical Research Methodology 15:58, doi:10.1186/s12874-015-0060-8.",
        "Harrer et al. (2022), Doing Meta-Analysis with R, ch. 12, pp. 348–349; verify the original book text.",
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Treatment P-scores',columns=['Rank','Treatment','P-score'],
            rows=[[row['rank'],row['treatment'],row['p_score']] for row in result['ranking']],
            note=f"Benefit={benefit}; reference={reference}; model={result['source_model']}. P-scores are not probabilities of being best. Full input contrasts/covariances, parameters and citations follow in the audit appendix.")
        return audit_response({**result,'request':dict(outcome=outcome,timepoint=timepoint,
                              measure=measure,reference=reference,benefit=benefit),
                              'source_studies':studies,
                              'source_articles':source_articles(db, studies)},
                              format,'Network P-score audit',tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/dose/curves")
def analysis_dose_curves(task_id: str, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"curves": dose_mod.list_curves(db)}


@app.post("/api/tasks/{task_id}/analysis/dose/curves")
def analysis_dose_save(task_id: str, body: DoseCurveIn,
                       user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        dose_mod.save_curve(db, **body.model_dump(exclude={"source_locator"}),
                            input_data={"source_locator":body.source_locator} if body.source_locator else None)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"curves": dose_mod.list_curves(db)}


@app.get("/api/tasks/{task_id}/analysis/dose/synthesis")
def analysis_dose_synthesis(task_id: str, outcome: str, timepoint: str,
                            measure: str, model: str,
                            user: dict = Depends(require_user),
                            format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        result = dose_mod.synthesize(db, outcome, timepoint, measure, model)
    except ValueError as exc:
        raise _bad(exc) from exc
    result["method_sources"] = [
        "Greenland & Longnecker (1992), American Journal of Epidemiology 135:1301–1309, doi:10.1093/oxfordjournals.aje.a116237; correlated dose contrasts.",
        "Crippa & Orsini (2016), BMC Medical Research Methodology 16:91, doi:10.1186/s12874-016-0189-0; two-stage GLS dose-response synthesis.",
    ]
    if model != "fixed":
        result["method_sources"].append(
            "Harrer et al. (2022), Doing Meta-Analysis with R, §§4.1.2.1–2, pp. 102–104; "
            "heterogeneity estimators and Hartung-Knapp intervals, not this exact dose-response combination."
        )
    if not format:
        return result
    from custom_backend.analysis_audit_report import audit_response
    curves = [row for row in dose_mod.list_curves(db)
              if (row["outcome"], row["timepoint"], row["measure"]) == (outcome, timepoint, measure)]
    by_study = {row["study_id"]:row for row in curves}
    interval = "normal 95%" if model == "fixed" else "modified HKSJ 95%"
    table = dict(title="Linear dose-response slopes", columns=["Study", "Slope", "SE", "Source", "Location"],
                 rows=[[row["study_id"], row["estimate"], row["se"], row["source_key"],
                        by_study[row["study_id"]]["input_data"].get("source_locator", "")]
                       for row in result["study_slopes"]],
                 note=f"{result['method']}; model={model}; {interval} pooled slope "
                      f"{result['pooled_slope']} [{result['ci_low']}, {result['ci_high']}]; "
                      f"τ²={result['tau2']}; {result['effect_scale']}; dose unit={result['dose_unit']}. "
                      "Check the source reports and full input covariance audit before citing this result.")
    return audit_response({**result, "request":dict(outcome=outcome, timepoint=timepoint,
                           measure=measure, model=model), "input_data":curves,
                           "source_articles":source_articles(db, curves)},
                          format, "Linear dose-response audit", tables=[table])


@app.post("/api/tasks/{task_id}/analysis/dose/nonlinear")
def analysis_dose_nonlinear(task_id: str, body: DoseNonlinearIn,
                            user: dict = Depends(require_user),
                            format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.dose_nonlinear import fit_nonlinear_dose_response
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        curves = [row for row in dose_mod.list_curves(db)
                  if (row["outcome"], row["timepoint"], row["measure"]) ==
                  (body.outcome, body.timepoint, body.measure)]
        result = fit_nonlinear_dose_response(curves, body.knots, body.prediction_reference_dose)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Crippa & Orsini (2016), BMC Medical Research Methodology 16:91, doi:10.1186/s12874-016-0189-0; three-knot two-stage spline and multivariate meta-analysis.',
        'Orsini et al. (2012), American Journal of Epidemiology 175:66–73, doi:10.1093/aje/kwr265; reference-centered nonlinear dose-response framework. The present three-knot random-effects fit is an extension, not a reproduction of their four-knot fixed-effect macro.',
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Nonlinear dose-response curve on analysis scale',
                     columns=['Dose', 'Estimate', '95% CI low', '95% CI high'],
                     rows=[[row['dose'], row['estimate'], row['ci_low'], row['ci_high']]
                           for row in result['curve']],
                     note=f"{result['method']}; knots={body.knots}; reference dose={result['reference_dose']} {result['dose_unit']}. Curve intervals describe the mean curve, not a new-study prediction interval. Verify and cite the methods and source studies in the full audit.")
        return audit_response({**result, 'request':body.model_dump(), 'input_data':curves,
                               'source_articles':source_articles(db, curves)},
                              format, 'Nonlinear dose-response audit', tables=[table])
    return result


@app.post("/api/tasks/{task_id}/analysis/ipd/study")
def analysis_ipd_study(task_id: str, body: IpdStudyIn,
                       user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        return ipd_mod.import_study(db, **body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/ipd/survival/stratified-cox")
def analysis_ipd_survival(task_id: str, body: IpdSurvivalIn,
                          user: dict = Depends(require_user),
                          format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.ipd_survival import fit_stratified_cox

    db = _screener_db(_task_or_404(task_id), user["username"])
    linked = {row["id"]: set(row["reports"]) for row in analysis_mod.list_studies(db)}
    if any(source not in linked.get(study_id, set())
           for study_id, source in body.study_sources.items()):
        raise _bad("each study source must be linked to its study in this task")
    try:
        result = fit_stratified_cox(body.participants, body.study_sources, ties=body.ties)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _ipd_cox_summary_report(result, body, format, db)


def _ipd_cox_summary_report(result: dict, body: IpdSurvivalIn, format: str | None, db):
    result['method_sources'] = [
        'Cox (1972), Regression Models and Life-Tables, DOI 10.1111/j.2517-6161.1972.tb00899.x.',
        'Efron (1977), The Efficiency of Cox’s Likelihood Function for Censored Data, DOI 10.1080/01621459.1977.10480613.' if body.ties == 'efron'
        else 'Breslow (1974), Covariance Analysis of Censored Survival Data, DOI 10.2307/2529620.',
        'Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., ch. 39, pp. 351–355; conceptual IPD framing. Check the original book and cite the methods used.',
        'Cochrane Handbook, ch. 26, Individual participant data; check proportional-hazards assumptions and cite the original guidance.',
    ]
    if not format:
        return result
    from custom_backend.analysis_audit_report import audit_response
    terms = [('Treatment', 'hazard_ratio', 'hr_ci_low', 'hr_ci_high')]
    if isinstance(body, IpdAdjustedSurvivalIn):
        terms.append(('Covariate', 'covariate_hazard_ratio', 'covariate_hr_ci_low', 'covariate_hr_ci_high'))
    table = dict(title='Study-stratified Cox model',
                 columns=['Term', 'Hazard ratio', '95% CI low', '95% CI high'],
                 rows=[[label, result[estimate], result[low], result[high]]
                       for label, estimate, low, high in terms],
                 note=f"{result['method']}; {body.ties} ties; 95% Wald intervals. Check Cox (1972), the selected tie method, Cochrane Handbook ch. 26 and the original study reports; participant rows are omitted.")
    return audit_response({**result, 'parameters':body.model_dump(exclude={'participants'}),
                           'participant_count':len(body.participants), 'participant_rows_saved':False,
                           'source_articles':source_articles(db, [
                               {'source_key': key} for key in body.study_sources.values()])},
                          format, 'IPD Cox aggregate audit', tables=[table])


@app.post("/api/tasks/{task_id}/analysis/ipd/survival/adjusted-stratified-cox")
def analysis_ipd_adjusted_survival(task_id: str, body: IpdAdjustedSurvivalIn,
                                   user: dict = Depends(require_user),
                                   format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.ipd_adjusted_cox import fit_adjusted_stratified_cox

    db = _screener_db(_task_or_404(task_id), user["username"])
    linked = {row["id"]: set(row["reports"]) for row in analysis_mod.list_studies(db)}
    if any(source not in linked.get(study_id, set())
           for study_id, source in body.study_sources.items()):
        raise _bad("each study source must be linked to its study in this task")
    try:
        result = fit_adjusted_stratified_cox(
            body.participants, body.study_sources,
            covariate_center=body.covariate_center,
            covariate_scale=body.covariate_scale, ties=body.ties)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _ipd_cox_summary_report(result, body, format, db)


@app.post("/api/tasks/{task_id}/analysis/ipd/interaction/logistic")
def analysis_ipd_interaction(task_id: str, body: IpdInteractionIn,
                             user: dict = Depends(require_user),
                             format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.ipd_interaction import fit_ipd_interaction

    db = _screener_db(_task_or_404(task_id), user["username"])
    linked = {row["id"]: set(row["reports"]) for row in analysis_mod.list_studies(db)}
    if any(source not in linked.get(study_id, set())
           for study_id, source in body.study_sources.items()):
        raise _bad("each study source must be linked to its study in this task")
    try:
        result = fit_ipd_interaction(body.rows, body.study_sources,
                                     covariate_center=body.covariate_center)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., ch. 39, pp. 354–355; check the original book and cite the method used.',
        'Tierney, Stewart & Clarke, Cochrane Handbook, ch. 26, Individual participant data; check and cite the original guidance.',
        'Hua et al. (2017), Statistics in Medicine 36:772–789, DOI 10.1002/sim.7171; within-trial and across-trial interactions must be separated.',
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='One-stage treatment-covariate interaction',
                     columns=['Term', 'Odds ratio', '95% CI low', '95% CI high'],
                     rows=[[label, result[key]['or'], *result[key]['ci95']]
                           for label, key in [('Treatment at reference', 'treatment_or_at_reference'),
                                              ('Within-study interaction', 'within_study_interaction_or_per_unit'),
                                              ('Across-study interaction', 'between_study_interaction_or_per_unit')]],
                     note='Wald intervals from a logistic model with study-specific intercepts. The across-study term is an ecological association. Verify source reports and cite Borenstein et al. (2021), Cochrane Handbook ch. 26, and Hua et al. (2017); participant rows are omitted.')
        return audit_response({**result, 'request':{'covariate_center':body.covariate_center,
                                                    'study_sources':body.study_sources,
                                                    'participant_count':len(body.rows)},
                               'source_articles':source_articles(db, [
                                   {'source_key': key} for key in body.study_sources.values()])},
                              format, 'IPD interaction aggregate audit', tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/risk-of-bias")
def analysis_rob(task_id: str, study_id: str | None = None, outcome: str | None = None,
                 user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"assessments": analysis_mod.list_rob(db, study_id, outcome),
            "frameworks": {k: sorted(v[0]) for k, v in analysis_mod.ROB.items()}}


@app.get("/api/analysis/risk-of-bias/mappings")
def analysis_rob_mappings(user: dict = Depends(require_user)) -> dict:
    from coscreen.risk_of_bias_contract import CONTRACT_VERSION, mapping_catalog
    return {"contract_version": CONTRACT_VERSION, "mappings": mapping_catalog()}


@app.get("/api/tasks/{task_id}/analysis/risk-of-bias/v2")
def analysis_rob_v2(task_id: str, user: dict = Depends(require_user)) -> dict:
    from contextlib import closing
    from coscreen.rob_storage import list_records
    from coscreen.risk_of_bias_contract import from_legacy_row
    db = _screener_db(_task_or_404(task_id), user["username"])
    with closing(db_mod._connect(db)) as conn:
        records = list_records(conn)
    return {"records": records,
            "legacy_pending": [from_legacy_row(row) for row in analysis_mod.list_rob(db)]}


@app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2")
def analysis_create_rob_v2(task_id: str, body: dict,
                           user: dict = Depends(require_user)) -> dict:
    from contextlib import closing
    from coscreen.rob_storage import save_record
    from coscreen.risk_of_bias_contract import RobContractError
    if body.get("record_kind", "independent") != "independent":
        raise HTTPException(403, {"error_code": "consensus_role_required",
                                  "message_key": "analysis.rob.consensus_role_required", "params": {},
                                  "details": "Consensus requires a shared task role", "message": "Consensus requires a shared task role"})
    db = _screener_db(_task_or_404(task_id), user["username"])
    with closing(db_mod._connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            return save_record(conn, body, actor_id=user["username"], expected_revision=0)
        except RobContractError as exc:
            raise _rob_contract_error(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2/chart")
def analysis_rob_v2_chart(task_id: str, body: dict,
                          user: dict = Depends(require_user)) -> dict:
    from contextlib import closing
    from coscreen.rob_storage import list_records
    from coscreen.risk_of_bias_contract import RobContractError, build_chart_data, from_legacy_row
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        refs = body["result_refs"]
        if not isinstance(refs, list) or not refs:
            raise ValueError("result_refs must be a nonempty list")
        effects = []
        with closing(db_mod._connect(db)) as conn:
            for ref in refs:
                rid, vid = int(ref["result_id"]), int(ref["effect_version_id"])
                row = conn.execute(
                    "SELECT result_id,effect_version_id,study_id,comparison,outcome,timepoint "
                    "FROM review_effect_versions WHERE result_id=? AND effect_version_id=?",
                    (rid, vid),
                ).fetchone()
                if row is not None:
                    effects.append(dict(zip(("result_id", "effect_version_id", "study_id",
                                             "comparison", "outcome", "timepoint"), row)))
            records = list_records(conn)
        records += [from_legacy_row(row) for row in analysis_mod.list_rob(db)]
        return build_chart_data(records, effects,
                                framework=body["framework"], tool_version=body["tool_version"],
                                variant=body["variant"], selector=body["selector"],
                                result_refs=refs, statistical_unit=body["statistical_unit"])
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RobContractError):
            raise _rob_contract_error(exc) from exc
        raise HTTPException(400, {"error_code": "rob_chart_invalid_request",
                                  "message_key": "analysis.rob.chart_invalid_request", "params": {},
                                  "details": str(exc), "message": str(exc)}) from exc


@app.patch("/api/tasks/{task_id}/analysis/risk-of-bias/v2/{record_id}")
def analysis_revise_rob_v2(task_id: str, record_id: str, body: dict,
                           expected_revision: int = Query(ge=1),
                           user: dict = Depends(require_user)) -> dict:
    from contextlib import closing
    from coscreen.rob_storage import save_record
    from coscreen.risk_of_bias_contract import RobContractError
    db = _screener_db(_task_or_404(task_id), user["username"])
    with closing(db_mod._connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            return save_record(conn, body, actor_id=user["username"],
                               expected_revision=expected_revision, record_id=record_id)
        except RobContractError as exc:
            raise _rob_contract_error(exc) from exc


@app.put("/api/tasks/{task_id}/analysis/risk-of-bias")
def analysis_save_rob(task_id: str, body: RobIn, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        from coscreen.risk_of_bias_contract import check_legacy_put_scope, RobContractError
        check_legacy_put_scope(
            analysis_mod.list_rob(db, body.study_id, body.outcome),
            {**body.model_dump(), "reviewer": user["username"]},
        )
        analysis_mod.save_rob(db, reviewer=user["username"], **body.model_dump())
    except RobContractError as exc:
        raise HTTPException(409, {"error_code": exc.code,
                                  "message_key": "analysis.rob_ambiguous_scope", "params": exc.details,
                                  "details": str(exc), "message": str(exc)}) from exc
    except ValueError as exc:
        raise _legacy_rob_save_error(exc) from exc
    return {"assessments": analysis_mod.list_rob(db, body.study_id, body.outcome)}


@app.post("/api/tasks/{task_id}/analysis/risk-of-bias/v2/sensitivity",
          responses={409: {"description": "Task facts changed during analysis."},
                     503: {"description": "Analysis source state is unavailable."}})
def analysis_rob_v2_sensitivity(task_id: str, body: dict,
                                user: dict = Depends(require_user)) -> dict:
    from coscreen.rob_v2_sensitivity import RobV2SensitivityError, analyze
    selector = body.get("selector")
    if not isinstance(selector, dict) or selector.get("kind") != "reviewer" or \
            selector.get("reviewer_id") != user["username"]:
        raise HTTPException(403, {"error_code": "rob_assessor_scope_denied",
                                  "message_key": "analysis.rob.assessor_scope_denied", "params": {},
                                  "details": "Select the authenticated reviewer in this task database",
                                  "message": "Select the authenticated reviewer in this task database"})
    db = _screener_db(_task_or_404(task_id), user["username"])
    owner_db, source_revision = _analysis_source_revision(task_id, user)
    try:
        return analyze(db, **body, owner_db=owner_db, source_revision=source_revision)
    except StaleSourceRevision as exc:
        raise HTTPException(409, {'error_code': 'analysis_source_changed',
                                  'message_key': 'analysis_source_changed',
                                  'message': str(exc)}) from exc
    except RobV2SensitivityError as exc:
        raise HTTPException(400, {"error_code": exc.code,
                                  "message_key": "analysis.rob." + exc.code,
                                  "params": exc.details, "details": str(exc),
                                  "message": str(exc)}) from exc
    except TypeError as exc:
        raise HTTPException(400, {"error_code": "rob_sensitivity_invalid_request",
                                  "message_key": "analysis.rob.invalid_request", "params": {},
                                  "details": str(exc), "message": str(exc)}) from exc


@app.post("/api/tasks/{task_id}/analysis/risk-of-bias/sensitivity")
def analysis_rob_sensitivity(task_id: str, body: RobSensitivityIn,
                             user: dict = Depends(require_user),
                             format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.rob_sensitivity import analyze
    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        result = analyze(db, body.comparison, body.outcome, body.timepoint, body.measure,
                         body.framework, user["username"], body.exclude_judgements,
                         body.model, body.ci_method, relation_index=relations)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Cochrane Handbook for Systematic Reviews of Interventions, chs. 7–8 and §10.14; prespecify the judgement-based exclusion rule and cite the assessment framework.',
        'Harrer et al. (2022), Doing Meta-Analysis with R, chs. 3–5; verify synthesis and interval methods in the original book.']
    if format:
        from custom_backend.analysis_audit_report import audit_response
        rows = analysis_mod.selected_effects(db, body.comparison, body.outcome,
                                             body.timepoint, body.measure,
                                             relation_index=relations)
        table = dict(title='Risk-of-bias exclusion sensitivity',
                     columns=['Analysis', 'Studies', 'Pooled', '95% CI low', '95% CI high', 'Excluded study IDs'],
                     rows=[[label, item['n_studies'], item['pooled'], item['ci_low'], item['ci_high'],
                            ', '.join(item['excluded_study_ids'])]
                           for label, item in [('All assessed studies', result['all_studies']),
                                               ('After exclusion', result['exclusion_sensitivity'])]],
                     note='Exclusion is a sensitivity analysis and does not prove that a difference was caused by bias. Verify assessments and cite both assessment and synthesis methods.')
        return audit_response({**result, 'request':body.model_dump(), 'input_data':rows,
                               'source_articles':source_articles(db, rows)},
                              format, 'Risk-of-bias sensitivity audit', tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/dta/results")
def analysis_dta_results(task_id: str, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"results": dta_mod.list_results(db)}


@app.post("/api/tasks/{task_id}/analysis/dta/results")
def analysis_dta_save(task_id: str, body: DtaResultIn, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        dta_mod.save_result(db, **body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"results": dta_mod.list_results(db)}


@app.get("/api/tasks/{task_id}/analysis/dta/synthesis")
def analysis_dta_synthesis(task_id: str, index_test: str, target_condition: str,
                           threshold: str | None = None, reference_standard: str | None = None,
                           user: dict = Depends(require_user),
                           format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        result = dta_mod.synthesize(db, index_test, target_condition, threshold, reference_standard)
    except ValueError as exc:
        raise _bad(exc) from exc
    from custom_backend.dta_views import hsroc_view
    from custom_backend.dta_likelihood_view import likelihood_ratio_view
    from custom_backend.dta_prediction_view import prediction_region_view
    result = {**result, 'hsroc': hsroc_view(result), 'likelihood_ratios': likelihood_ratio_view(result),
              'prediction_region': prediction_region_view(result),
              'method_sources':[
                  'Reitsma et al. (2005), J Clin Epidemiol 58:982–990, doi:10.1016/j.jclinepi.2005.02.022.',
                  'Cochrane Handbook for Systematic Reviews of Diagnostic Test Accuracy, ch. 10; verify the current original text.',
              ]}
    if format:
        from custom_backend.analysis_audit_report import audit_response
        tables = [dict(title='Bivariate diagnostic summary',
            columns=['Studies','Sensitivity','Specificity','SD logit sensitivity','SD logit specificity','Method'],
            rows=[[result['n_studies'],result['sensitivity'],result['specificity'],
                   result['tau_sensitivity'],result['tau_specificity'],result['method']]],
            note='Between-study SDs are on logit sensitivity and specificity scales. Summary values are model based. Full 2×2 source tables, covariance, parameter estimates, optional HSROC/LR output and citations follow in the audit appendix.')]
        if result['hsroc'].get('available'):
            tables.append(dict(title='HSROC presentation',columns=['Parameter','Value'],
                rows=[[key,result['hsroc'][key]] for key in ('lambda','theta','beta','variance_alpha','variance_theta')],
                note='Accuracy and threshold variances are on latent HSROC parameter scales. Descriptive HSROC transform: no HSROC parameter confidence interval or shape significance test. The bivariate prediction region, when available, is reported separately.'))
        if result['prediction_region'].get('available'):
            tables.append(dict(title='Conditional between-study prediction region',
                columns=['Level', 'Boundary points', 'χ² df', 'χ² critical value'],
                rows=[[result['prediction_region']['confidence_level'],
                       len(result['prediction_region']['points']),
                       result['prediction_region']['chi_square_df'],
                       result['prediction_region']['chi_square_critical_value']]],
                note='Latent study operating points conditional on fitted bivariate-normal parameters; not a confidence region for the pooled mean. Coordinates, covariance, source tables and citations follow in the audit appendix.'))
        return audit_response({**result,'request':dict(index_test=index_test,target_condition=target_condition,
                              threshold=threshold,reference_standard=reference_standard),
                               'source_articles':source_articles(db, result['studies'])},
                              format,'Diagnostic accuracy audit',tables=tables)
    return result


@app.post("/api/tasks/{task_id}/analysis/dta/threshold-meta-regression")
def analysis_dta_threshold_meta_regression(task_id: str, body: DtaThresholdIn,
                                           user: dict = Depends(require_user),
                                           format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    from coscreen.dta_threshold_model import synthesize
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        result = synthesize(db, body.index_test, body.target_condition,
                            body.reference_standard, body.threshold_by_study)
    except ValueError as exc:
        raise _bad(exc) from exc
    result['method_sources'] = [
        'Cochrane DTA Handbook, ch. 10, §§10.1.4.2 and 10.5.3.1, archived version 1.0; verify the original/current edition.',
        'Reitsma et al. (2005), J Clin Epidemiol 58:982–990, doi:10.1016/j.jclinepi.2005.02.022.',
    ]
    if format:
        from custom_backend.analysis_audit_report import audit_response
        table = dict(title='Threshold association',columns=['Coefficient','Estimate','SE','95% CI'],
            rows=[[key,item['estimate'],item['se'],item['ci_95']]
                  for key,item in result['fixed_effects'].items()],
            note='Study-level exploratory association, not a causal effect of changing cutoff. Check linearity and study comparability. Full source 2×2 tables, selected thresholds, parameters and citations follow in the audit appendix.')
        return audit_response({**result,'request':body.model_dump(),
                               'source_articles':source_articles(db, result['studies'])},format,
                              'Diagnostic threshold audit',tables=[table])
    return result


@app.get("/api/tasks/{task_id}/analysis/qual/findings")
def analysis_qual_findings(task_id: str, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"findings": qual_mod.list_findings(db)}


@app.post("/api/tasks/{task_id}/analysis/qual/findings")
def analysis_qual_save_finding(task_id: str, body: QualFindingIn,
                               user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        fid = qual_mod.add_finding(db, reviewer=user["username"], **body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"id": fid, "findings": qual_mod.list_findings(db)}


@app.get("/api/tasks/{task_id}/analysis/qual/categories")
def analysis_qual_categories(task_id: str, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"categories": qual_mod.list_categories(db)}


@app.post("/api/tasks/{task_id}/analysis/qual/categories")
def analysis_qual_save_category(task_id: str, body: QualCategoryIn,
                                user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        cid = qual_mod.add_category(db, body.label, body.finding_ids, user["username"])
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"id": cid, "categories": qual_mod.list_categories(db)}


@app.get("/api/tasks/{task_id}/analysis/qual/syntheses")
def analysis_qual_syntheses(task_id: str, user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    return {"syntheses": qual_mod.list_syntheses(db)}


@app.post("/api/tasks/{task_id}/analysis/qual/syntheses")
def analysis_qual_save_synthesis(task_id: str, body: QualSynthesisIn,
                                 user: dict = Depends(require_user)) -> dict:
    db = _screener_db(_task_or_404(task_id), user["username"])
    try:
        sid = qual_mod.add_synthesis(db, body.finding, body.category_ids, user["username"])
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"id": sid, "trace": qual_mod.trace_synthesis(db, sid)}


# ---------------------------------------------------------------------------
# 全文（PDF）与高亮
# ---------------------------------------------------------------------------

@app.get("/api/tasks/{task_id}/fulltext/{zotero_key}")
def fulltext_pdf(task_id: str, zotero_key: str, screener: str | None = None,
                 user: dict = Depends(require_user)) -> Response:
    if not _KEY_RE.match(zotero_key or ""):
        raise _bad("非法文献键。", 400)
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    meta = get_fulltext(db, zotero_key)
    if meta is None:
        raise _bad("该文献尚未上传 PDF。", 404)
    task_root = info.dir.resolve()
    stored_path = Path(meta.path)
    resolved = stored_path.resolve() if stored_path.is_absolute() else tasks_mod.resolve_fulltext_raw(
        meta.path, db, DATA_DIR, allowed_roots=(task_root,))
    # 终审 #39 r3：全文读取合法根收窄为**仅任务目录**（与 task_package 导出侧
    # 同口径）。旧口径还接受共享平铺池 {data_dir}/pdfs——自造/恶意导入库行
    # 可把行 path 指向池内他人文件，借本端点逐字节读出（r3 实测复现）。
    # 现行写入端（upload/pdf_fetch）都落在 info.dir/pdfs，正常文献不受影响；
    # 存量未迁移平铺池行将得到 404（先迁移到任务目录即恢复，契约已披露）。
    if resolved is None or not is_within(resolved, task_root):
        raise _bad("PDF 文件不存在或已移动。", 404)
    data = load_pdf_bytes(replace(meta, path=str(resolved)))
    if data is None:
        raise _bad("PDF 文件不存在或已移动。", 404)
    # A legacy task could point several libraries to one mutable file. Do not
    # let a replacement masquerade as the original research evidence.
    source = str(meta.sha256 or "").lower()
    if source and hashlib.sha256(data).hexdigest() != source:
        raise HTTPException(409, detail={
            "code": "fulltext_source_mismatch",
            "message": "PDF does not match the registered source. Please upload the original again.",
        })
    # U5-P6：inline PDF 的文件名同样走「ASCII 回退 + 百分号编码 UTF-8」双写
    # （对齐 download_import_file 的既有正确写法），中文文献键不再 500。
    display_name = clean_upload_name(meta.filename, "document.pdf")
    ascii_name = display_name.encode("ascii", "ignore").decode("ascii") or "document.pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "X-PDF-SHA256": source,
            "Content-Disposition": (
                f"inline; filename=\"{ascii_name}\"; "
                f"filename*=UTF-8''{quote(display_name, safe='')}"
            )
        },
    )


class PdfMatchPreviewIn(BaseModel):
    filenames: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(
        min_length=1, max_length=50)
    source_id: str | None = Field(default=None, max_length=128)


@app.post("/api/tasks/{task_id}/fulltext/pdf-matches")
def fulltext_pdf_match_preview(
    task_id: str, body: PdfMatchPreviewIn, user: dict = Depends(require_user),
) -> dict:
    from custom_backend.screening_read_service import authorized_queue_projection

    if any(not name.strip() or re.search(r"[\\/\x00-\x1f]", name)
           for name in body.filenames):
        raise _bad("请提供文件名。", 400)
    with authorized_queue_projection(
        app.state.review_workflow, task_id, user, "fulltext", body.source_id,
    ) as (_, rows, _):
        return {"matches": preview_pdf_matches(body.filenames, rows)}


@app.post("/api/tasks/{task_id}/fulltext/{zotero_key}/upload")
def upload_pdf(task_id: str, zotero_key: str, file: UploadFile = File(...),
               screener: str | None = None, user: dict = Depends(require_user),
               matched: bool = False, source_id: str | None = Query(default=None, max_length=128)) -> dict:
    if not _KEY_RE.match(zotero_key or ""):
        raise _bad("非法文献键。", 400)
    info = _task_or_404(task_id)
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    check_pdf_bytes(data)  # magic bytes + 100MB 上限（save_pdf 内还有一道校验）
    try:
        if matched:
            from coscreen import review_workflow
            from custom_backend.screening_read_service import authorized_queue_projection, screening_write_blocks

            with authorized_queue_projection(app.state.review_workflow, task_id, user,
                                             "fulltext", source_id) as (ctx, rows, scope):
                state = review_workflow.settings(ctx.owner_db)
                if info.degraded or state["stages"]["fulltext"]["mode"] == "paused":
                    raise _bad("当前复筛范围为只读。", 409)
                candidates = preview_pdf_matches([file.filename or ""], rows)[0]["candidates"]
                if not any(row["zotero_key"] == zotero_key for row in candidates):
                    raise _bad("PDF 匹配结果已变化，请重新预览。", 409)
                if scope is not None and screening_write_blocks(
                    ctx, scope, "fulltext", [zotero_key], state,
                ).get(zotero_key):
                    raise _bad("当前文献为只读。", 409)
                db = _screener_db(info, user["username"])
                meta = save_pdf(db, zotero_key, data, pdfs_dir=_pdfs_dir(info),
                                trace_context=_trace_context(info, user), create_only=True)
        else:
            db = _screener_db(info, screener or user["username"])
            meta = save_pdf(db, zotero_key, data, pdfs_dir=_pdfs_dir(info), trace_context=_trace_context(info, user))
    except FileExistsError as exc:
        raise _bad("该文献已有 PDF 附件。", 409) from exc
    except ValueError as exc:
        raise _bad(exc) from exc
    except sqlite3.IntegrityError as exc:
        # U5-P7：zotero_key 不在 articles 表时外键插入失败——按文献不存在
        # 映射 4xx（对齐 add_highlights 的既有处理），不再 500 刷服务端日志。
        raise _bad("文献键不存在（请确认已导入该文献）。", 400) from exc
    return {
        "zotero_key": meta.zotero_key,
        "filename": meta.filename,
        "sha256": meta.sha256,
        "n_pages": meta.n_pages,
        "added_at": meta.added_at,
    }


@app.get("/api/tasks/{task_id}/highlights/{zotero_key}")
def highlights_for(task_id: str, zotero_key: str, screener: str | None = None,
                   user: dict = Depends(require_user)) -> dict:
    if not _KEY_RE.match(zotero_key or ""):
        raise _bad("非法文献键。", 400)
    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    return {"highlights": get_highlights_with_rects(db, zotero_key)}


def _team_annotation_stored_key(db_path, highlight_id: int) -> str | None:
    """P20：写窗前解析 highlight 行的真实归属键（读本人成员库，零建库）。

    行缺/表未建/库未建 → None（按高亮不存在 404 处理，拒绝路径不建库、
    零 DDL、零写入）。保护键永远来自存储行——P20 断言锚：受保护阶段由
    highlight 归属决定，不来自客户端 zotero_key。
    """
    from contextlib import closing

    if not Path(db_path).is_file():
        return None
    try:
        with closing(db_mod._connect(db_path)) as conn:
            row = conn.execute(
                "SELECT zotero_key FROM highlights WHERE id=?",
                (highlight_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    key = row[0]
    return key if isinstance(key, str) and key else None


def _team_highlight_window_key(conn, *, op_name: str, highlight_id: int,
                               stored_key: str) -> None:
    """P20 写窗内权威复核：P11 同窗读取 ID 对应 key（artifact 解析）。

    在保留写窗口的 target 连接（与资格检查/业务写/提交同连接同事务）上以
    ``mutation_footprint_on`` 解析 highlight 行的真实单元格 ``(fulltext,
    zotero_key)``；不能确认完整 footprint、或与写窗前解析键不一致（含行
    被并发删除后同 id 复用改挂他键）→ 404 拒绝，绝不改按客户端键放行。
    通过即锚定：本次受保护单元格的 item_key == stored_key（存储行键）。
    """
    from coscreen.team_flow_types import TeamOperation
    from custom_backend.team_write_footprints import mutation_footprint_on

    footprint = mutation_footprint_on(
        conn, operation=TeamOperation(name=op_name, stage="fulltext"),
        artifact_id=highlight_id, request_keys=(stored_key,))
    if (not footprint.complete or len(footprint.cells) != 1
            or footprint.cells[0].item_key != stored_key):
        raise _bad("高亮不存在或已删除。", 404)


@app.post("/api/tasks/{task_id}/highlights")
def add_highlights(task_id: str, body: HighlightsIn, screener: str | None = None,
                   x_request_id: str | None = Header(default=None, max_length=128),
                   user: dict = Depends(require_user)) -> dict:
    # MM5-13：读取端（fulltext.get_highlights_with_rects）只保留 len==4 的 rect
    # （[x0,y0,x1,y1] 两角点），写入端必须在请求层显式 400 拒绝其它长度——修前
    # 3/5 分量 200 入库、读回 rects=[]，坐标被静默丢弃。文案按读取端真实语义
    # 表述，不得写成 (x, y, w, h)（评审第 2 轮：会诱导发送被接受但绘制错误的分量）。
    for event in body.events:
        for rect in event.rects:
            if len(rect) != 4:
                raise _bad("每个高亮坐标必须恰有 4 个浮点分量（x0, y0, x1, y1）。")
    info = _task_or_404(task_id)
    events = [ev.model_dump() for ev in body.events]
    runtime = app.state.review_workflow
    if runtime.is_team(info.task_id):
        # P20（C12 作者侧）：team 批注新增经 P15 mutate（member_annotation/
        # fulltext）——P12 addendum：角色+资格+链+同阶段历史门（已完成
        # fulltext 的键整批拒绝）；不继承 note 编辑的额外 policy 门，
        # expected_version 恒 None。写窗内经借用 target 连接落库（检查/
        # 写/提交同连接同事务）；screener 伪装显式 403。solo/legacy 分支
        # 保持既有锁内保存路径字节不变（P24 负责最终接线复核）。
        # ensure=False：拒绝路径不建库不迁移（保持 fix-r2 B1 口径）；成员
        # 库的真实 ensure/迁移由 P10 写窗在确认资格后完成。
        db = _screener_db(info, screener or user["username"], ensure=False)
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "stage": "fulltext",
                           "route": "highlights-add", "body": body.model_dump(exclude_none=True)})

        def writer(ctx):
            conn = borrowed_target_conn(ctx)
            if ctx.actor_db.resolve() != db.resolve():
                raise HTTPException(403, "Screening is limited to your own workspace.")
            from coscreen.fulltext import add_highlight_rects

            try:
                count = add_highlight_rects(ctx.actor_db, body.zotero_key, events,
                                            conn=conn, source_sha256=body.source_sha256)
            except HighlightSourceChanged as exc:
                raise HTTPException(409, detail={
                    "code": "fulltext_source_mismatch", "message": str(exc)}) from exc
            except ValueError as exc:
                raise _bad(exc) from exc
            except sqlite3.IntegrityError as exc:
                raise _bad("文献键不存在（请确认已导入该文献）。", 400) from exc
            return {"saved": count}

        # P24：信封感知接线（unknown→409、锁外 SSE、S3 头）。
        result, member_headers = _member_mutate_notified(
            runtime, info, user, op_name="member_annotation",
            stage="fulltext", key=body.zotero_key,
            expected_version=None,
            request_id=payload_id, request_sha256=payload_sha,
            writer=writer, change_kind="vote")
        highlights = get_highlights_with_rects(db, body.zotero_key)
        return JSONResponse({"saved": result["saved"], "highlights": highlights},
                            headers=member_headers)
    # fix-r1 R5：批注是筛选业务写——职责检查入 canonical task 锁内保存窗口
    # （与角色切换/参与开关/撤销同锁串行；此前本端点无任何筛选职责门）。
    # 不引入 write_guard（不新增 paused 等其它行为变化）。
    # fix-r2 B1：撤销窗口闭合——锁内先取 fresh 只读上下文（重验当前任务
    # 存在性与 owner/participant 身份；被撤成员 403，不依赖锁外 require_user
    # 已通过），再过筛选职责门，**之后**才解析/懒建成员库并保存。原锁外
    # _screener_db(ensure=True) 移除：拒绝路径不再创建/迁移成员库或重开
    # quarantine 后的旧路径。属主/personal/legacy 合法路径零变化。
    with app.state.review_workflow.lock(info.task_id):
        ctx = app.state.review_workflow.readonly_context(task_id, user)
        _screening_gate(ctx.info, user)
        db = _screener_db(ctx.info, screener or user["username"])
        try:
            from coscreen.fulltext import add_highlight_rects

            count = add_highlight_rects(db, body.zotero_key, events,
                                        source_sha256=body.source_sha256)
        except HighlightSourceChanged as exc:
            raise HTTPException(409, detail={
                "code": "fulltext_source_mismatch", "message": str(exc)}) from exc
        except ValueError as exc:
            raise _bad(exc) from exc
        except sqlite3.IntegrityError as exc:
            raise _bad("文献键不存在（请确认已导入该文献）。", 400) from exc
        highlights = get_highlights_with_rects(db, body.zotero_key)
    return {"saved": count, "highlights": highlights}


@app.patch("/api/tasks/{task_id}/highlights/{highlight_id}")
def update_highlight_note_ep(task_id: str, highlight_id: int, body: HighlightNoteUpdateIn,
                             screener: str | None = None,
                             x_request_id: str | None = Header(default=None, max_length=128),
                             user: dict = Depends(require_user)) -> dict:
    """Edit one actor-owned highlight without overwriting a newer comment."""
    from contextlib import closing

    if not _KEY_RE.match(body.zotero_key):
        raise _bad("非法文献键。", 400)
    info = _task_or_404(task_id)
    _screening_gate(info, user)
    note = body.note.strip()
    runtime = app.state.review_workflow
    if runtime.is_team(info.task_id):
        # P20（C12 作者侧）：team 批注编辑经 P15 mutate（member_annotation_note/
        # fulltext）——保原额外 policy 门（expected_policy_version 续传，
        # 版本冲突/paused/source 语义同旧 write_guard）。保护键来自存储行：
        # 写窗前读 + 写窗内 P11 artifact 权威复核（同连接同事务）；客户端
        # zotero_key 不参与资格判定，且与存储行不一致时维持原 404 语义。
        # 已完成 fulltext 的键在写窗前即被 stage_completed_read_only 整批
        # 拒绝（409，item_keys=存储行键）。solo/legacy 分支保持既有
        # write_guard 路径字节不变。
        db = _screener_db(info, screener or user["username"], ensure=False)
        stored_key = _team_annotation_stored_key(db, highlight_id)
        if stored_key is None:
            raise _bad("高亮不存在或已删除。", 404)
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "stage": "fulltext",
                           "route": "highlight-note-update",
                           "highlight_id": highlight_id,
                           "body": body.model_dump()})

        def writer(ctx):
            conn = borrowed_target_conn(ctx)
            if ctx.actor_db.resolve() != db.resolve():
                raise HTTPException(403, "Screening is limited to your own workspace.")
            _team_highlight_window_key(conn, op_name="member_annotation_note",
                                       highlight_id=highlight_id,
                                       stored_key=stored_key)
            previous = conn.execute(
                "SELECT note FROM highlights WHERE id=? AND zotero_key=?",
                (highlight_id, body.zotero_key),
            ).fetchone()
            if previous is None:
                raise _bad("高亮不存在或已删除。", 404)
            if (previous[0] or "") != body.expected_note:
                raise _bad("此批注已在其他窗口更新。请查看最新内容后再保存；当前草稿已保留。", 409)
            changed = conn.execute(
                "UPDATE highlights SET note=? WHERE id=? AND zotero_key=? AND COALESCE(note,'')=?",
                (note, highlight_id, body.zotero_key, body.expected_note),
            )
            if changed.rowcount != 1:
                raise _bad("批注已发生变化，请重新读取。", 409)
            return {"highlight": {"id": highlight_id,
                                  "zotero_key": body.zotero_key, "note": note}}

        # P24：信封感知接线（unknown→409、锁外 SSE、S3 头）。
        result, member_headers = _member_mutate_notified(
            runtime, info, user, op_name="member_annotation_note",
            stage="fulltext", key=stored_key,
            expected_version=body.expected_policy_version,
            request_id=payload_id, request_sha256=payload_sha,
            writer=writer, change_kind="vote")
        return JSONResponse(result, headers=member_headers)
    # require_user rejects foreign screener parameters, including repeated ones.
    # The workflow context derives actor_db from the verified token identity.
    with app.state.review_workflow.write_guard(
            task_id, user, "fulltext", body.zotero_key,
            body.expected_policy_version) as workflow:
        with closing(db_mod._connect(workflow.actor_db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute(
                "SELECT note FROM highlights WHERE id=? AND zotero_key=?",
                (highlight_id, body.zotero_key),
            ).fetchone()
            if previous is None:
                raise _bad("高亮不存在或已删除。", 404)
            if (previous[0] or "") != body.expected_note:
                raise _bad("此批注已在其他窗口更新。请查看最新内容后再保存；当前草稿已保留。", 409)
            changed = conn.execute(
                "UPDATE highlights SET note=? WHERE id=? AND zotero_key=? AND COALESCE(note,'')=?",
                (note, highlight_id, body.zotero_key, body.expected_note),
            )
            if changed.rowcount != 1:
                raise _bad("批注已发生变化，请重新读取。", 409)
    # Return this committed edit, not a later concurrent writer's reread value.
    return {"highlight": {"id": highlight_id, "zotero_key": body.zotero_key, "note": note}}


@app.delete("/api/tasks/{task_id}/highlights/{highlight_id}")
def delete_highlight_ep(task_id: str, highlight_id: int, screener: str | None = None,
                        x_request_id: str | None = Header(default=None, max_length=128),
                        user: dict = Depends(require_user)) -> dict:
    info = _task_or_404(task_id)
    from coscreen.fulltext import delete_highlight

    runtime = app.state.review_workflow
    if runtime.is_team(info.task_id):
        # P20（C12 作者侧）：team 批注删除经 P15 mutate（member_annotation/
        # fulltext 的 artifact 删除路径）——P12 addendum：角色+资格+链+同
        # 阶段历史门（已完成 fulltext 的键整批拒绝，杜绝「vote 受保护而
        # 注释历史可删」的缺口），无 policy 门（expected_version 恒 None，
        # 不继承 note 编辑的额外 policy）。保护键来自存储行：写窗前读 +
        # 写窗内 P11 artifact 权威复核。screener 伪装显式 403；ID 不存在
        # /跨任务/属他人 → 原 404/403 权限语义不变。solo/legacy 分支保持
        # 既有锁内删除路径字节不变。
        db = _screener_db(info, screener or user["username"], ensure=False)
        stored_key = _team_annotation_stored_key(db, highlight_id)
        if stored_key is None:
            raise _bad("高亮不存在或已删除。", 404)
        payload_id, payload_sha = member_request_fingerprint(
            x_request_id, {"task_id": info.task_id, "stage": "fulltext",
                           "route": "highlight-delete",
                           "highlight_id": highlight_id})

        def writer(ctx):
            conn = borrowed_target_conn(ctx)
            if ctx.actor_db.resolve() != db.resolve():
                raise HTTPException(403, "Screening is limited to your own workspace.")
            _team_highlight_window_key(conn, op_name="member_annotation",
                                       highlight_id=highlight_id,
                                       stored_key=stored_key)
            deleted = delete_highlight(ctx.actor_db, highlight_id, conn=conn)
            if not deleted:
                raise _bad("高亮不存在或已删除。", 404)
            return {"deleted": True}

        # P24：信封感知接线（unknown→409、锁外 SSE、S3 头）。
        result, member_headers = _member_mutate_notified(
            runtime, info, user, op_name="member_annotation",
            stage="fulltext", key=stored_key,
            expected_version=None,
            request_id=payload_id, request_sha256=payload_sha,
            writer=writer, change_kind="vote")
        return JSONResponse(result, headers=member_headers)
    # fix-r1 R5：同 add/update 批注——筛选职责检查入 canonical task 锁内
    # 保存窗口（此前本端点无任何筛选职责门）。
    # fix-r2 B1：同 add_highlights——锁内 fresh 只读上下文重验当前身份后
    # 再职责门，之后才解析/懒建成员库执行删除；锁外 _screener_db(ensure=True)
    # 移除，拒绝路径不建库。
    with app.state.review_workflow.lock(info.task_id):
        ctx = app.state.review_workflow.readonly_context(task_id, user)
        _screening_gate(ctx.info, user)
        db = _screener_db(ctx.info, screener or user["username"])
        deleted = delete_highlight(db, highlight_id)
        if not deleted:
            raise _bad("高亮不存在或已删除。", 404)
    return {"deleted": True}


# ---- Batch 11 wiring-prep endpoints (additive) ----
# 只读聚合端点（批次 11B）：把既有纯计算模块组合成"前端一次调用即得"的形态。
# 本段为纯追加：不修改上方任何既有行；两个端点均不写库。

class SensitivityComparisonIn(BaseModel):
    target: Literal['confidence', 'prediction']
    reference: str | None
    width_factor_threshold: float | None = Field(default=None, gt=1, allow_inf_nan=False)


class SensitivityViewIn(BaseModel):
    comparison: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    timepoint: str = Field(min_length=1)
    measure: str | None = None
    level: float = Field(default=0.95, gt=0, lt=1)
    comparison_view: SensitivityComparisonIn | None = None
    bootstrap_interval_type: Literal["percentile", "basic"] | None = None
    bootstrap_n: int | None = Field(default=None, ge=1, le=200000)
    seed: int | None = Field(default=None, ge=0)


class EntryGuidanceIn(BaseModel):
    available: list[str] = Field(min_length=1)


@app.post("/api/tasks/{task_id}/analysis/sensitivity-view")
def analysis_sensitivity_view(task_id: str, body: SensitivityViewIn,
                              user: dict = Depends(require_user),
                              format: str | None = Query(default=None, pattern="^(docx|pptx|csv|tex)$")) -> dict:
    """并排敏感性矩阵：模型 fixed/DL/REML × 区间方法 Wald/HKSJ/预测区间，
    附 τ² 三种区间、I² 及差异摘要；bootstrap 仅在显式给出 bootstrap_n+seed 时运行。
    只读：仅读取 selected_effects，不产生任何写库副作用。"""
    from coscreen.sensitivity_view import sensitivity_view

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        try:
            rows = analysis_mod.selected_effects(db, body.comparison, body.outcome,
                                                 body.timepoint, body.measure,
                                                 relation_index=relations)
        except analysis_mod.DependentSynthesisInputs:
            # D1-66：派生视图按节降级——该视图只有这一节，守卫命中不给整
            # 端点 409：返回 200 + 待复核标记（矩阵不可算，cells 为空）。
            return {"review_required": True,
                    "review_reason": ("待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）"),
                    "comparison": body.comparison, "outcome": body.outcome,
                    "timepoint": body.timepoint, "measure": body.measure,
                    "cells": [], "k": 0}
        if body.bootstrap_n is not None and body.bootstrap_interval_type is None:
            raise ValueError("Choose percentile or basic bootstrap intervals")
        if body.bootstrap_n is None and body.bootstrap_interval_type is not None:
            raise ValueError("Bootstrap interval type requires a replicate count and seed")
        result = sensitivity_view(rows, level=body.level,
                                  bootstrap_interval_type=body.bootstrap_interval_type or "percentile",
                                  bootstrap_n=body.bootstrap_n, seed=body.seed)
        result["sources"] = [{"study_id": row["study_id"], "source_key": row["source_key"],
                              "source_locator": row["source_locator"],
                              "result_id": row["result_id"]} for row in rows]
        if body.comparison_view and body.comparison_view.reference:
            from custom_backend.analysis_audit_report import sensitivity_differences
            result['comparison_view'] = sensitivity_differences(result, body.comparison_view.model_dump())
        if format:
            from custom_backend.analysis_audit_report import audit_response
            table = {
                'title': 'Sensitivity comparison',
                'columns': ['Model', 'Interval method', 'Estimate', 'Lower', 'Upper', 'Analysis-scale width'],
                'rows': [[cell['model'], cell['interval_method'], cell['estimate_display'],
                          *(cell['ci_display'] if cell['applicable'] else ['unavailable', 'unavailable']),
                          cell['width'] if cell['applicable'] else cell.get('reason', 'unavailable')]
                         for cell in result['cells']],
                'note': f"{result['k']} studies; {result['measure']}; level={body.level}; analysis scale={result['analysis_scale']}. "
                        'Wald/HKSJ confidence intervals and prediction intervals answer different questions. '
                        'The pooled-effect profile row uses random-effects ML, distinct from REML tau-squared profiling. '
                        'Cell-specific method sources, bootstrap settings, selected inputs and study sources are in the following audit appendix.',
            }
            profile = result['pooled_effect_profile']
            if profile['applicable']:
                table['rows'].append([profile['model'], profile['interval_method'], profile['estimate_display'],
                                      *profile['ci_display'], profile['width']])
            table['rows'] = [[f'{value:.6g}' if isinstance(value, float) else value for value in row] for row in table['rows']]
            tables = [table]
            if 'comparison_view' in result:
                comparison = result['comparison_view']
                tables.append(dict(title='Differences from selected reference',
                    columns=['Method','Estimate difference','Width / reference','Width factor','Threshold exceeded'],
                    rows=[[row['key'], *[f"{row[key]:.6g}" if row[key] is not None else 'unavailable'
                          for key in ['estimate_difference','width_ratio','width_factor']],
                          'Yes' if row['exceeds_threshold'] else 'No'] for row in comparison['rows']],
                    note=f"Reference={body.comparison_view.reference}; target={body.comparison_view.target}; "
                         f"threshold={body.comparison_view.width_factor_threshold}; scale={result['analysis_scale']}. " + comparison['note']))
            return audit_response({**result, 'request': body.model_dump(), 'source_effects': rows,
                                   'source_articles':source_articles(db, rows)},
                                  format, 'Method sensitivity audit', tables=tables)
        return result
    except ValueError as exc:
        raise _bad(exc) from exc


@app.post("/api/tasks/{task_id}/analysis/entry-guidance")
def analysis_entry_guidance(task_id: str, body: EntryGuidanceIn,
                            user: dict = Depends(require_user)) -> dict:
    """P4 引导式录入聚合：按 Tierney 精度阶梯返回候选录入路径与组合建议。
    纯静态规则引擎；连筛选库都不打开，端点零副作用。"""
    from coscreen.entry_guidance import recommend_entry_routes

    _task_or_404(task_id)  # 仅校验任务存在（含 404 路径）
    try:
        return recommend_entry_routes(body.available)
    except ValueError as exc:
        raise _bad(exc) from exc


# Optional route groups are isolated so a broken analysis cannot block core startup.
from importlib import import_module


def _coding_owner_db(info: tasks_mod.TaskInfo) -> Path | None:
    owner = collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
    return _screener_db(info, str(owner["owner_username"])) if owner else None


def _shared_rob_db(info: tasks_mod.TaskInfo) -> Path:
    owner_db = _coding_owner_db(info)
    if owner_db is None:
        # 复审（R6-C2 同口径）：与列表/协作/仲裁端点统一 legacy 409 口径
        # （此前是未注册词条的英文硬编码文案）。
        raise _legacy_owner_migration_error()
    return owner_db


def _coding_target(info: tasks_mod.TaskInfo, item_key: str, field_key: str) -> bool:
    owner_db = _coding_owner_db(info)
    if owner_db is None or not field_key.isdecimal():
        return False
    return db_mod.get_article(owner_db, item_key) is not None and any(
        str(field["id"]) == field_key for field in coding_mod.list_dimensions(owner_db))


def _coding_field(info: tasks_mod.TaskInfo, field_key: str) -> dict | None:
    owner_db = _coding_owner_db(info)
    if owner_db is None or not field_key.isdecimal():
        return None
    field = next((item for item in coding_mod.list_dimensions(owner_db)
                  if str(item["id"]) == field_key), None)
    return ({key: field[key] for key in ("id", "name", "dtype", "options", "multi_select", "unit")}
            if field is not None else None)


def _coding_fields(info: tasks_mod.TaskInfo) -> list[dict]:
    owner_db = _coding_owner_db(info)
    return [] if owner_db is None else coding_mod.list_dimensions(owner_db)


def _coding_member_store(info: tasks_mod.TaskInfo, username: str) -> str:
    return _screener_db(info, username, ensure=False).as_posix()


def _coding_value(info: tasks_mod.TaskInfo, field_key: str, value: object) -> dict | None:
    field = _coding_field(info, field_key)
    if field is None:
        return None
    if field["dtype"] == "choice":
        if field["multi_select"]:
            valid = (isinstance(value, list) and all(isinstance(item, str) for item in value)
                     and len(value) == len(set(value)) and all(item in field["options"] for item in value))
        else:
            valid = isinstance(value, str) and value in field["options"]
    elif field["dtype"] == "numeric":
        try:
            valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
        except OverflowError:
            valid = False
    else:
        valid = isinstance(value, str)
    return field if valid else None


def _coding_authorize(info: tasks_mod.TaskInfo, user: dict, action: str) -> bool:
    """按 action 注入的业务授权通道（coding_consensus / rob_shared）。

    2.1.6 FLOW II-A：team 任务按单一有效业务角色逐 action 判定（consensus
    write/freeze/read 属 reconciler、coding:submit 属 coder——不按所在模块
    统归 coder）。fix-r1 R8：**读 action**（coding:read_all / consensus:read）
    改走 :func:`task_collaboration.authorize_team_read`——R-1 属主合法管理/
    历史读恢复（未配/coder 属主 GET coding/freezes、共享 RoB 历史汇总不再
    403）；普通成员仍须当前有效单一 reconciler，普通 coder 隐私不放松。
    **写 action**（consensus:write/freeze、coding:submit）维持
    ``has_team_action_role`` 严格判定——读例外不得穿到业务写/resolve/freeze/
    submit。**纯布尔口径**不变：注入消费者存在 ``is not True`` 回退探测
    （rob_shared 先试 consensus:read 再试 coding:submit），抛角色门异常会
    打断回退造成回归——结构化 team.role.* 409/403 由直连调用点（写闸/
    仲裁门/appraisal/fresh_permission）给出，本通道保留消费者既有 403 形状。
    personal/legacy 保持 authorize_action 旧语义（属主直通，solo 零回归）。
    """
    store = _collaboration_store(info)
    if _task_is_team(info):
        if action in ("coding:read_all", "consensus:read"):
            return collaboration_mod.authorize_team_read(
                store, user_id=user["user_id"], action=action, task_id=info.task_id)
        return collaboration_mod.has_team_action_role(
            store, user_id=user["user_id"], action=action, task_id=info.task_id)
    return collaboration_mod.authorize_action(
        store, user["user_id"], action, task_id=info.task_id)

def _trace_authorize(info, user, action):
    # Trace is personal; membership grants no access to another actor's history.
    return _task_visible_to(info, user)


def _trace_personal_store(info, user):
    return _screener_db(info, user["username"])


def _team_trace_clear_entry(info, user, request):
    """P21（C11/C12）：团队多分区 trace 历史清空 seam（research_trace_api 注入）。

    在既有有副作用 context（personal/shared resolver ensure）之前接管 team
    分支；非 team 任务返回 None 交回 personal/legacy 原路。协调器内部经
    runtime.readonly_context（零建库）解析身份/两分区，复用同一 canonical
    task 锁与 collab BEGIN IMMEDIATE 屏障（见 team_completion_clear 模块头）。
    """
    from custom_backend.team_completion_clear import run_team_history_clear_http

    return run_team_history_clear_http(
        app.state.review_workflow, info, user, request=request)


def _team_trace_write_guard_entry(info, user, guard_request):
    """P21/D1：team 任务 trace 写入口（settings edit/imports restore）只读保护 seam。

    ``guard_request`` 单载荷双通道（{"settings_transition": (status, stages)}
    或 {"stage_keys": {...}}），域派生按真实转写足迹——见
    team_completion_clear.guard_team_trace_writes 文档。
    """
    from custom_backend.team_completion_clear import guard_team_trace_writes_http

    return guard_team_trace_writes_http(
        app.state.review_workflow, info, user, guard_request=guard_request)


def _trace_validate_subject(info, stage, subject_id):
    # review67 L-46：legacy（无属主）桌面任务 _coding_owner_db 返回 None，
    # get_article(None,…) → os.path.exists(None) 抛 TypeError → 500。守卫后
    # 与 research_trace_api 1378-1379 的 validate_subject 缺位分支同口径：
    # 无法确认来源引用归属 → 结构化 400（提示可保留未链接继续），不再 500。
    owner_db = _coding_owner_db(info)
    if owner_db is None:
        raise HTTPException(
            400, "We cannot confirm that the source reference belongs to this task. "
                 "You can keep it unlinked and continue.")
    return db_mod.get_article(owner_db, subject_id) is not None


# P16（C12 作者侧）：成员写 mutate 适配助手（stage/key 服务端导出、请求
# 指纹、borrowed target 连接锚）。save_decision/save_stage2_decision/
# save_coding_value 在 team 任务上经这些助手走 P15 WorkflowRuntime.mutate。
from custom_backend.workspace_undo_api import (
    borrowed_target_conn,
    member_mutate,
    member_request_fingerprint,
    register_workspace_undo_routes,
)
from custom_backend.review_workflow_api import register_review_workflow_routes

register_review_workflow_routes(app, require_user, _task_or_404, _screener_db, DATA_DIR, _task_visible_to,
                                queue_order=_cluster_queue_order)
from custom_backend.work_assignments_api import register_work_assignment_routes
register_work_assignment_routes(app, require_user, app.state.review_workflow)
from custom_backend.prisma_task_metrics import register_prisma_task_metrics
register_prisma_task_metrics(app, require_user)

# 任务 2（分析代码与 R 复算交接）：保存运行的 R 脚本预览与复算包下载。只读端点，
# 鉴权/隔离沿用既有运行端点；独立模块工厂 + 一行注册（位于分析运行端点之后、
# 任务 1 的导入注册区之前，避免并行任务线撞同一注册区）。
from custom_backend.reproduction_api import register_reproduction_routes

register_reproduction_routes(app, require_user, _task_or_404, _screener_db)

from custom_backend.review_imports_api import register_review_import_routes

# 导入在后台做（开关 IMPORT_IN_BACKGROUND）：文件收进任务目录，立刻回 202 和任务号，
# 解析、查重、写库在后台一次做一个（custom_backend.import_jobs）。管线要碰任务目录的
# 时候经由 FolderHooks 说一声，删除任务好和它错开。
from custom_backend.import_jobs import FolderHooks, ImportJobs, interrupted_by_restart, register_import_job_routes

#: 这个应用的后台导入：排队的顺序、每一个的状态（写在该任务目录的 import_jobs 里）。
import_jobs = ImportJobs()

register_review_import_routes(app, require_user, parse_upload=_parse_upload_to_articles,
    progress=_set_import_progress, fuzzy_progress=_fuzzy_progress, stabilize=_stabilize_generated_import_keys,
    title_groups=_title_review_groups, history_path=_import_history_db,
    touch=lambda info: tasks_mod.touch_task(info.task_id, DATA_DIR, throttle=0), folder=FolderHooks())

register_import_job_routes(app, require_user, jobs=import_jobs, runtime=app.state.review_imports,
    receive_upload=_store_upload, parse_stored=_parse_stored_upload, task_or_404=_task_or_404,
    progress_path=_import_progress_path)

# 任务库整理（压缩作业）的管理员：手动触发 + 读进度（custom_backend.library_compaction），
# 另外接在三处——打开任务（上面的进度接口）、导入（review_imports_api）、删除任务（上面）。
from custom_backend.library_compaction import LibraryCompactionJobs, register_library_compaction_routes


def _background_import_unfinished(task_dir) -> bool:
    """这个任务有没有后台导入没做完：任务库整理据此和导入错开。"""
    return import_jobs.unfinished_for(task_dir)


library_compaction_jobs = LibraryCompactionJobs(busy_check=_background_import_unfinished)
#: 导入运行时（review_imports_api）从这里找到它。
app.state.library_compaction_jobs = library_compaction_jobs
register_library_compaction_routes(app, require_user, jobs=library_compaction_jobs,
    task_or_404=_task_or_404, require_task_owner=_require_task_owner,
    task_visible_to=_task_visible_to)

from custom_backend.review_corrections_api import register_review_corrections_routes

register_review_corrections_routes(app, require_user, _task_or_404)


register_workspace_undo_routes(app, require_user, _task_or_404, _screener_db, _trace_context, DATA_DIR,
                               member_mutate_notified=_member_mutate_notified,
                               screening_allowed=_screening_allowed,
                               screening_disabled_error=_screening_disabled_error)

# AI 抽取建议（BYOK，B4 §2–§4）：钥匙只存 {DATA_DIR}/.ai_keys/ 保险柜（custom_backend/ai_keys.py），
# 出站仅 stdlib urllib；未配置钥匙时全部端点优雅降级（B4 §0 修订 R1，无 Key 零影响）。
from custom_backend.ai_suggest_api import register_ai_suggest_routes

register_ai_suggest_routes(app, require_user, _task_or_404, _screener_db, DATA_DIR)

# D1 导入复核 AI 助手（2.1.5 Wave D，BYOK）：复用上面 ai_suggest 的钥匙柜与出站
# 通道，只发题录/摘要级字段；任务级开关默认关、无钥匙 404 结构化 guidance；
# 建议只读，确认仍走导入复核既有动作端点；逐条审计表 import_ai_suggestions 幂等。
from custom_backend.import_ai_assist_api import register_import_ai_assist_routes

register_import_ai_assist_routes(app, require_user, _task_or_404, DATA_DIR)

# W1 Zotero 直连（B5）：只读本机回环 127.0.0.1:23119（Zotero 7 本地 API，无需
# 钥匙，绝不触碰 Zotero 云）；默认关——无任何后台/定时请求，仅用户在导入页显式
# 点击时出站；集合条目合成 RIS 虚拟文件经 app.state.review_imports.upload() 走
# 受保护导入（去重/待审/溯源全管线复用）；失败优雅降级 409 绝不 500。
from custom_backend.zotero_local_api import register_zotero_local_routes

register_zotero_local_routes(app, require_user, _task_or_404, _task_visible_to)

# R11 ERIC 教育检索（2.1.4）：官方 API api.ies.ed.gov（免 key，题录+摘要，1966+）。
# 默认关——无后台/定时请求，仅用户在导入页显式点击「预览命中」或「检索并导入」
# 时出站；出站仅 stdlib urllib（_NoRedirectHandler 先例、短超时、读取上限）；
# 检索结果合成 RIS 虚拟文件经 app.state.review_imports.upload() 走受保护导入
# （去重/待审/溯源全管线复用）；失败优雅降级 4xx 绝不 500。
from custom_backend.eric_search_api import register_eric_search_routes

register_eric_search_routes(app, require_user, _task_or_404, _task_visible_to)

# W4 ERIC 增量（2.1.5 Wave G2）：Living Review 多源化。增量入口仍是既有
# POST /living-review/check-now（按检索式库条目 database 分派，见上方
# _eric_check_now，不新增路径）；本模块只新增只读预览端点
# GET /living-review/preview（差集大小 + 前若干条新题录）。出站仅
# api.ies.ed.gov（PubMed 链路仍是 eutils）；显式手动触发、短超时、拒绝
# 重定向、读取上限全沿用 eric_search_api；失败 409 降级绝不 500。
from custom_backend.eric_incremental_api import register_eric_incremental_routes

register_eric_incremental_routes(app, require_user, _task_or_404, _task_visible_to)

# 2.1.5 B1 逐条盲裁决会话：权限/双盲/503 全部复用上方既有守卫函数。
from custom_backend.arbitration_session_api import register_arbitration_session_routes, screening_not_paused_error

register_arbitration_session_routes(app, require_user, _task_or_404, _arbitration_store, _arbitration_double_blind_guard, _coding_owner_db, _server_mode, _bad, SCREENER_LIBRARY_UNAVAILABLE_MESSAGE)

# 2.1.8：库文件换过以后团队任务会停住；负责人看清点、确认，按现在的文件重新登记。
# 两步接口在独立模块里（负责人闸门和别的协作管理接口同一道）。
from custom_backend.team_source_reregister import register_team_source_reregister_routes

register_team_source_reregister_routes(app, require_user, _collaboration_owner_store, _task_is_team)

# 2.1.8：「记录打架」（两份都算数、互相矛盾的完成记录）的清点与批量处理——负责人
# 先看清点、确认之后把没保留的那些作废留痕。两步接口在独立模块里。
from custom_backend.team_record_conflicts import register_team_record_conflict_routes

register_team_record_conflict_routes(app, require_user, _collaboration_owner_store, _task_is_team)

# P19（C12 作者侧）：team 逐条仲裁会话——独立守卫（不进 _arbitration_store
# 的全 stage loader/2–9 包门/legacy paused 规则；desktop team 同样可达），
# 协调器经 P10 写窗做单目标 collab commit（五工件同事务）。
from custom_backend.arbitration_session_api import register_team_arbitration_routes

def _team_account_username(user_id: int) -> str:
    """accounts 只读解析 username（uid → users.db 行；team 仲裁路径解析用）。"""
    import sqlite3 as _sqlite3
    from contextlib import closing as _closing
    from custom_backend import auth as _auth
    try:
        with _closing(_sqlite3.connect(
                f"file:{_auth._users_db()}?mode=ro", uri=True,  # noqa: SLF001 - 宿主账号存储
                timeout=15)) as conn:
            row = conn.execute(
                "SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
            return str(row[0]) if row is not None else ""
    except Exception:  # noqa: BLE001 - 不可读＝缺席（fail-closed）
        return ""


register_team_arbitration_routes(
    app, require_user, _task_or_404, _collaboration_store, _task_is_team,
    _bad, SCREENER_LIBRARY_UNAVAILABLE_MESSAGE,
    runtime_getter=lambda _info: app.state.review_workflow,
    username_of=_team_account_username)

# W2 PDF 自动获取（DOI→Unpaywall（email 参数）→开放 PDF→check_pdf_bytes→save_pdf
# 落盘+轨迹）：联网默认关（任务级 pdf_fetch_settings.json 缺省 enabled=false，
# 未启用一律 403 且零出站）；出站仅 stdlib urllib（_NoRedirectHandler 先例、
# 短超时、读取上限）；Crossref 元数据只读建议，绝不静默改库。
from custom_backend.pdf_fetch_api import register_pdf_fetch_routes

register_pdf_fetch_routes(app, require_user, _task_or_404, _screener_db, _pdfs_dir, _trace_context)

# W4 预置分类器（B3）：研究设计分类只读端点（GET /api/tasks/{id}/study-designs）。
# 纯本地正则启发式（coscreen/al/study_design.py，复用 evidence_mapper 规则），
# 零联网零写库；取数走工作流 runtime 的只读目录（不建成员筛选员库）；
# 全部导入/读库/分类异常降级为 200+available=false（绝不 500）。
from custom_backend.study_design_api import register_study_design_routes

register_study_design_routes(app, require_user, _task_or_404, _task_visible_to)

from custom_backend.report_evidence_api import register_report_evidence_routes
register_report_evidence_routes(app, require_user)

# 2.1.5 C1 评价双评一致性 / 导出 / GRADE 衔接：建在 Wave B 的 appraisal_api
# 之上；必须在 `GET .../appraisal/{article_key}` 通配路由**之前**注册，否则
# /agreement、/export、/grade-input 会被当作 article_key 吞掉。权限复用
# _arbitration_store（属主/裁决员），读全员库 503 口径复用筛选员库守则。
from custom_backend.appraisal_agreement_api import register_appraisal_agreement_routes
# 2.1.6 FLOW II-A（读写分离裁定）：agreement/export/grade-input 三端点均为
# 跨人评价**纯读**（SELECT 聚合，无持久化）——R-1 属主保留既有查看，注入
# 读门；未来若新增写端点必须换回 _arbitration_store 严格业务写门。
register_appraisal_agreement_routes(app, require_user, _task_or_404, _arbitration_read_store, _server_mode, _bad, SCREENER_LIBRARY_UNAVAILABLE_MESSAGE)

# B2 文献评价（2.1.5 Wave B）：工具注册表 + 按设计推荐 + 个人库
# {slug}.db 的 appraisal_records（新表、幂等、旧版忽略）；只读注册表，
# 失败降级为 available=false / 4xx，绝不 500。
from custom_backend.appraisal_api import register_appraisal_routes
register_appraisal_routes(app, require_user, _task_or_404, _task_visible_to,
                           _screener_db, team_role_gate=_appraisal_team_role_gate)

# 文献标签：标签组和每条文献本人的标签。定义放任务属主的文献库、标记放本人的文献库
# （{slug}.db 的新表，可加、幂等、旧版忽略）；写入走和保存决定同一道门。
from custom_backend.abstract_translations import register_translations
register_translations(app, DATA_DIR, _server_mode(), require_user, _require_task_owner)

from custom_backend.article_tags_api import register_article_tag_routes
register_article_tag_routes(app, require_user, _task_or_404, trace_context=_trace_context,
                           arbitration_store=_arbitration_store)

# C2 每日打卡与提醒（2.1.5 Wave C）：目标/连击纯计算（decisions 时间戳现算）、
# ICS 只读订阅（认证外、令牌即能力、摘要只含数字）、通知通道抽象（默认关、
# 负责人显式触发、出站只发数字）。每成员设置与令牌都是任务目录下可加 JSON
# （缺失/损坏降级默认值）；本波不做定时调度。
from custom_backend.streak_api import register_streak_routes
register_streak_routes(app, require_user, _task_or_404, _task_visible_to, _screener_db, _require_task_owner)

# D2 摘要关键词高亮（2.1.5 Wave D2）：本人关键词组/激活组的设置存储（个人库
# 新表，可加幂等）+ 纯函数规则计算。前端只按返回的偏移范围渲染 <mark>，
# 不再自行分词；读设置只用只读 URI，锁忙 503 / 损坏降级不 500。
from custom_backend.highlight_api import register_highlight_routes
register_highlight_routes(app, require_user, _task_or_404, _task_visible_to, _screener_db)

# W3 检索式管理（2.1.5 Wave G1）：任务级协作库 {task_dir}/search_strategies.sqlite3
# （translate 纯计算；preview-counts 仅 eutils/api.ies.ed.gov 两域、显式触发、
# 失败降级；草稿→定稿→历史 + 版本链；快照 append-only；W13 旧 saved_searches
# 一次性并入）。写权限=属主/can_manage，读=参与者。
from custom_backend.search_strategy_api import register_search_strategy_routes
register_search_strategy_routes(app, require_user, _task_or_404, _task_visible_to, _server_mode)

# IRL-3 检索质检（M1–M4）：数据落策略库（search_strategies.sqlite3，SCHEMA_VERSION=3）。
from custom_backend.search_quality_api import register_search_quality_routes
register_search_quality_routes(app, require_user, _task_or_404, _task_visible_to, _server_mode)

# W1 二选一存量重置摘要（2.1.5 W1）：只读端点；迁移本体在 coscreen.binary_reset
# （一次性、幂等、.pre-binary-reset.bak + 轨迹留痕）。属主读全员，成员只读本人。
from custom_backend.binary_reset_api import register_binary_reset_routes
register_binary_reset_routes(app, require_user, _task_or_404, _screener_db)

# W2 筛选训练（2.1.5 Wave G2）：pilot_* 七表落在任务协作库 collaboration.db
# （可加幂等、旧版忽略、与正式筛选库物理隔离——S5 零污染）；κ 复用
# coscreen.coding_agreement。enforce_pass 默认 false，开启后在 POST /decisions
# （stage1）写入口做 403 引导；负责人豁免、无已发布集/存储故障优雅放行。
from custom_backend.pilot_screening_api import register_pilot_screening_routes
register_pilot_screening_routes(app, require_user, _task_or_404, _task_visible_to,
                                _server_mode, _screener_db, auth.get_user_by_id)

# 2.1.5 W8：标准对照常驻卡（只读聚合，全员可读；无写入口、零出站）。
from custom_backend.criteria_panel_api import register_criteria_panel_routes
register_criteria_panel_routes(app, require_user, _task_or_404, _task_visible_to)

# 2.1.5 W5：全文规范归档导出 + 任务整包导出/导入（命名纯函数在
# coscreen.fulltext_archive；全离线、属主闸、整包 2GB 上限；上传预检规则随
# 模块追加两条，不改其他端点）。
from custom_backend.task_package_api import register_task_package_routes
register_task_package_routes(app, require_user, _task_or_404, _task_visible_to,
                             _server_mode, DATA_DIR, _UPLOAD_SIZE_RULES,
                             _prepare_invited_member_storage=_prepare_invited_member_storage,
                             task_lock=app.state.review_workflow.lock)

# 2.1.5 W7：表生成（Table 1 / SoF）——只读装配 + 文件流导出；纳入过滤/字段
# 勾选/排序与 docx 排版在本模块，编码值单一事实源 = coscreen.export.coding_matrix_table。
from custom_backend.tables_api import register_tables_routes
register_tables_routes(app, require_user, _task_or_404, _task_visible_to, _screener_db,
                       SCREENER_LIBRARY_UNAVAILABLE_MESSAGE, _arbitration_store,
                       _arbitration_read_store, _guard_relations)

# IRL-1 B4b-1：正文图形的同快照出口（SVG/PNG/PDF + X-ReviewFlow-Snapshot-Id）。
from custom_backend.figure_exports import register_figure_routes
register_figure_routes(app, require_user, _task_or_404, _screener_db)

# 2.1.5 W9：撤稿/更正关注（Crossref works 的 update-to/updated-by；显式手动
# 触发、分批游标、两表落协作库可加幂等、出站仅配置的 Crossref base）。
# 触发=属主/can_manage，runs/详情/徽标=全员可读。
from custom_backend.retraction_watch_api import register_retraction_routes
register_retraction_routes(app, require_user, _task_or_404, _task_visible_to,
                           _server_mode)

app.state.unavailable_analysis_extensions = []
for module_name, register_name, dependencies in [
    ("research_trace_api", "register_research_trace_routes",
     (app, require_user, _task_or_404, _trace_personal_store, _coding_owner_db,
      _trace_authorize, _trace_validate_subject,
      _team_trace_clear_entry, _team_trace_write_guard_entry)),
    ("study_intervals", "register_study_interval_routes", (app, require_user, _task_or_404)),
    ("nnt_view", "register_nnt_routes", (app, require_user, _task_or_404)),
    ("rosenberg_view", "register_rosenberg_routes", (app, require_user, _task_or_404, _screener_db, _bad,
                                                     _guard_relations)),
    ("peters_view", "register_peters_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("network_ranking_view", "register_network_ranking_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("subgroup_view", "register_subgroup_routes", (app, require_user, _task_or_404, _screener_db, _bad,
                                                   _guard_relations)),
    ("paired_binary_entry", "register_paired_binary_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("summary_stats_entry", "register_summary_stats_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("survival_summary_entry", "register_survival_summary_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("dta_exploratory_lr", "register_dta_exploratory_lr_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("dose_arm_entry", "register_dose_arm_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("bayesian_robust_view", "register_bayesian_robust_routes", (app, require_user, _task_or_404, _screener_db, _bad,
                                                                 _guard_relations)),
    ("ipd_extended_view", "register_ipd_extended_routes", (app, require_user, _task_or_404, _screener_db, _bad)),
    ("coding_consensus_api", "register_coding_consensus_routes",
     (app, require_user, _task_or_404, _collaboration_store, _coding_authorize,
      _coding_target, _bad, _coding_value, _coding_field, _trace_context,
      _team_account_username, _coding_fields, _coding_member_store)),
    ("rob_shared_api", "register_rob_shared_routes",
     (app, require_user, _task_or_404, _shared_rob_db, _coding_authorize,
      _rob_contract_error)),
    # 2.1.5 aiux 波 B/C：导入复核 AI 助手审计导出 + 记分卡（纯只读，参与者可读）。
    ("import_ai_report_api", "register_import_ai_report_routes", (app, require_user, _task_or_404)),
]:
    route_count = len(app.router.routes)
    try:
        extension = import_module('custom_backend.' + module_name)
        getattr(extension, register_name)(*dependencies)
    except Exception:
        # A registration failure may have added only part of a route group.
        del app.router.routes[route_count:]
        app.state.unavailable_analysis_extensions.append(module_name)
        logger.exception('Optional analysis extension unavailable: %s', module_name)


# ---- Batch W5 endpoints (additive) ----
# 方案设计器（Protocol Designer，衍生产品规格 §1）：保存 PICO 方案到 task.json 的
# "protocol" 字段并生成各数据库检索式。本段为纯追加，不修改上方任何既有行；
# 检索式生成是纯本地字符串计算（coscreen/protocol_designer.py，零副作用），不联网。

class ProtocolPICOIn(BaseModel):
    key: str = Field(min_length=1, max_length=50)
    label: str = Field(default="", max_length=100)
    value: str = Field(default="", max_length=2000)
    synonyms: list[str] = Field(default_factory=list, max_length=100)
    mesh_terms: list[str] = Field(default_factory=list, max_length=100)


class ProtocolKeyTermIn(BaseModel):
    """关键术语定义（2.1.5 W8；与 coscreen.protocol_designer.KeyTerm 同形）。"""

    term: str = Field(min_length=1, max_length=200)
    definition: str = Field(default="", max_length=2000)


class ProtocolIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    research_question: str = Field(default="", max_length=4000)
    pico: list[ProtocolPICOIn] = Field(min_length=1, max_length=20)
    inclusion_criteria: list[str] = Field(default_factory=list, max_length=100)
    exclusion_criteria: list[str] = Field(default_factory=list, max_length=100)
    # 2.1.5 W8：可加字段。None = 旧客户端未传（**继承既有值，不清空**）；
    # [] = 显式清空；列表 = 整组覆盖（与纳入/排除标准同语义）。
    key_terms: list[ProtocolKeyTermIn] | None = Field(default=None, max_length=200)
    date_from: str = Field(default="", max_length=20)
    date_to: str = Field(default="", max_length=20)
    criteria_ids: dict[str, list[str | None]] | None = None
    # Null/omitted keeps legacy unconditional writes; "" requires no current version.
    expected_protocol_version: str | None = Field(default=None, max_length=100)


def _task_protocol(task_id: str) -> dict | None:
    """读 task.json 的 "protocol" 字段；任务损坏降级视作未保存（None）。"""
    info = _task_or_404(task_id)
    raw = tasks_mod._read_task_json(info.dir)  # noqa: SLF001  与 update_task 同一条读路径
    if not raw:  # None（无文件）或 {}（损坏降级）
        return None
    return raw.get("protocol")


def _protocol_payload(body: ProtocolIn, previous: object) -> dict:
    from coscreen import protocol_designer
    from coscreen.protocol_designer import KeyTerm, PICOElement, ProtocolDocument
    pico = [PICOElement(
        key=p.key,
        label=(p.label or p.key).strip(),
        value=p.value.strip(),
        synonyms=[s.strip() for s in p.synonyms if s and s.strip()],
        mesh_terms=[m.strip() for m in p.mesh_terms if m and m.strip()],
    ) for p in body.pico]
    protocol = ProtocolDocument(
        title=body.title.strip(),
        research_question=body.research_question.strip(),
        pico=pico,
        inclusion_criteria=[c.strip() for c in body.inclusion_criteria if c and c.strip()],
        exclusion_criteria=[c.strip() for c in body.exclusion_criteria if c and c.strip()],
        # 2.1.5 W8：None（旧客户端未传该字段）→ 在建文档时留空，随后在锁内继承
        # 既有值（见下）；[] 仍是「清空」的显式语义。
        key_terms=[KeyTerm(term=k.term.strip(), definition=k.definition.strip())
                   for k in (body.key_terms or []) if k.term and k.term.strip()],
        search_strategies=protocol_designer.build_search_strategies(
            pico, date_from=body.date_from.strip(), date_to=body.date_to.strip()),
        created_at=datetime.now().isoformat(timespec="seconds"),
    )
    payload = protocol_designer.protocol_to_dict(protocol)
    if body.key_terms is None:
        inherited = previous.get("key_terms") if isinstance(previous, dict) else None
        payload["key_terms"] = [{"term": term.term, "definition": term.definition}
                                for term in protocol_designer.key_terms_from_dict(inherited)]
    return payload


@app.post("/api/tasks/{task_id}/protocol/impact-preview")
def preview_protocol_impact(task_id: str, body: ProtocolIn,
                            user: dict = Depends(require_user)) -> dict:
    """Compare proposed criteria without writing the task or member databases."""
    from coscreen import protocol_versions
    info = _require_task_owner(task_id, user)
    with tasks_mod._task_json_lock(info.dir):
        raw = tasks_mod._read_task_json(info.dir)
        if not raw:
            raise _bad("任务描述文件已损坏，无法预览方案。", 409)
        try:
            _, _, impact = protocol_versions.prepare_save(
                task_id, raw, _protocol_payload(body, raw.get("protocol")),
                body.criteria_ids, body.expected_protocol_version)
        except ValueError as exc:
            raise _bad(str(exc), 409) from exc
    # Only the requesting owner's own decisions are counted: team reviewers'
    # decisions must not be revealed by an editing or preview endpoint.
    changed_ids = {item['id'] for item in impact['deleted'] + impact['changed']}
    path = _screener_db(info, user['username'], ensure=False)
    affected = []
    if path.is_file() and changed_ids:
        from contextlib import closing
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                for stage, table in (('screen', 'decision_criteria'), ('fulltext', 'stage2_decision_criteria')):
                    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                        continue
                    for key, raw_ref in conn.execute(f'SELECT zotero_key, reference_json FROM {table}'):
                        ref = json.loads(raw_ref)
                        if not isinstance(ref, dict) or not isinstance(ref.get('clause_id'), str):
                            raise ValueError('Invalid criterion reference.')
                        if ref['clause_id'] in changed_ids:
                            affected.append({'stage': stage, 'zotero_key': key})
        except (sqlite3.Error, OSError, ValueError, TypeError):
            impact.update(affected_decisions=None, affected_decisions_status='unavailable')
        else:
            impact.update(affected_decisions=len(affected), affected_decisions_status='available_personal_only', affected_items=affected)
    else:
        impact.update(affected_decisions=0, affected_decisions_status='available_personal_only', affected_items=[])
    # New IDs in this dry run are provisional; the save receipt is authoritative.
    return {**impact, "provisional_ids": True}


@app.get("/api/tasks/{task_id}/protocol/versions")
def protocol_versions_list(task_id: str, user: dict = Depends(require_user)) -> dict:
    from coscreen import protocol_versions
    info = _task_or_404(task_id)
    raw = tasks_mod._read_task_json(info.dir)
    history = raw.get("protocol_history", []) if isinstance(raw, dict) else []
    if not isinstance(history, list):
        raise _bad("Protocol history is invalid.", 409)
    try:
        current = protocol_versions.baseline(task_id, raw.get("protocol")) if raw else None
    except ValueError as exc:
        raise _bad(str(exc), 409) from exc
    versions = list(history)
    if current and not any(isinstance(v, dict) and v.get("version_id") == current["version_id"] for v in versions):
        versions.append(current)
    return {"versions": versions}


@app.post("/api/tasks/{task_id}/protocol")
def create_protocol(task_id: str, body: ProtocolIn,
                    user: dict = Depends(require_user)) -> dict:
    """Save the protocol and preserve a versioned snapshot under the task lock."""
    from coscreen import protocol_versions
    info = _require_task_owner(task_id, user)
    # 读-改-写保留 task.json 的既有字段（display_name/screeners/...），仅设置 "protocol"；
    # 与 update_task 同一把路径级互斥锁，避免与并发的注册表写互相覆盖。
    with tasks_mod._task_json_lock(info.dir):  # noqa: SLF001  与 _mutate_task 同一把锁
        raw = tasks_mod._read_task_json(info.dir)  # noqa: SLF001
        if not raw:
            raise _bad("任务描述文件已损坏，无法保存方案。", 409)
        try:
            payload, history, impact = protocol_versions.prepare_save(
                task_id, raw, _protocol_payload(body, raw.get("protocol")),
                body.criteria_ids, body.expected_protocol_version)
        except ValueError as exc:
            raise _bad(str(exc), 409) from exc
        raw["protocol"] = payload
        raw["protocol_history"] = history
        tasks_mod._write_task_json(info.dir, raw)  # noqa: SLF001  原子写
    return {"protocol": payload, "sources": {}, "criteria_impact": impact}


@app.get("/api/tasks/{task_id}/protocol")
def get_protocol(task_id: str, user: dict = Depends(require_user)) -> dict:
    """读取已保存的方案（未保存过 -> 404）。"""
    protocol = _task_protocol(task_id)
    if not protocol:
        raise _bad("该任务尚未保存方案。", 404)
    return {"protocol": protocol}


@app.get("/api/tasks/{task_id}/protocol/export")
def export_protocol(task_id: str, user: dict = Depends(require_user),
                    format: str = Query(default="markdown",
                                        pattern="^(markdown|json)$")) -> Response:
    """导出方案为 Markdown（PROSPERO 注册可复制粘贴）或 JSON（机器可读）。"""
    from coscreen import protocol_designer

    protocol = _task_protocol(task_id)
    if not protocol:
        raise _bad("该任务尚未保存方案。", 404)
    if format == "markdown":
        try:
            markdown = protocol_designer.protocol_to_markdown(protocol)
        except ValueError as exc:
            raise _bad(exc, 400) from exc
        return _file_response(markdown.encode("utf-8"), "text/markdown; charset=utf-8",
                              f"{task_id}-protocol.md")
    return _file_response(
        json.dumps(protocol, ensure_ascii=False, indent=2).encode("utf-8"),
        "application/json", f"{task_id}-protocol.json")


# ---- Batch W8 endpoints (additive) ----
# 证据地图（Evidence Mapper，衍生产品规格 §6）：TF-IDF 聚类 + x×y 交叉计数
# 热图 + 研究缺口识别。本段为纯追加，不修改上方任何既有行；端点只读筛选员
# 库（不写库），计算 100% 本地（coscreen/evidence_mapper.py，导入零副作用）。

EvidenceMapDimension = Literal["year", "journal", "study_design", "population", "cluster"]


@app.get("/api/tasks/{task_id}/evidence-map")
def get_evidence_map(
    task_id: str,
    x: EvidenceMapDimension = Query(description="X 轴维度（行标签）"),
    y: EvidenceMapDimension = Query(description="Y 轴维度（列标签，须不同于 x）"),
    clusters: int = Query(default=8, ge=1, le=64, description="TF-IDF 主题聚类数"),
    snapshot_id: str | None = Query(default=None, max_length=128),
    mode: Literal["reviewer", "team"] = Query(default="reviewer"),
    user: dict = Depends(require_user),
) -> dict:
    """生成证据地图数据（规格 §6.3；纯本地计算，不联网、不写库）。

    B4b-1 / D1-72：证据地图是**当前分析类输出**，文献取**纳入集合**（纳入
    报告，排除已归档报告；归档键读失败 → 503 ``storage_unavailable``，不当
    「无归档」）。带 ``snapshot_id`` 时改用该冻结快照的 ``report_ids``（同一
    快照导出；缺失/残缺 → 404 / 409 ``snapshot_expired``，绝不回退当前值）。
    返回 {"matrix", "x_labels", "y_labels", "clusters", "gaps"}，并追加
    ``snapshot_id``（实际版本）与 ``included_report_ids``：matrix[i][j] 为
    (x_labels[i], y_labels[j]) 组合的文献数；gaps 为计数 0 的单元格（研究
    缺口）。维度取值非法 → 422；x==y → 400。
    """
    from coscreen import included_reports as included_mod
    from custom_backend import prisma_task_metrics as _ptm
    from coscreen.evidence_mapper import generate_evidence_map

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    view_ctx = app.state.review_workflow.context(task_id, user)
    # R1：团队读门先于任何 404（与 GET prisma-metrics 同一判定）。
    if mode == "team" and view_ctx.task_kind == "team":
        _ptm.require_team_read(view_ctx)
    review_status = "unknown"
    if snapshot_id is not None:
        frozen = _frozen_snapshot_or_error(info, user, snapshot_id,
                                           mode=mode, ctx=view_ctx)
        frozen_reports = frozen.get("report_ids")
        if not isinstance(frozen_reports, list):
            raise HTTPException(409, {
                "error_code": "snapshot_expired",
                "message_key": "prisma_metrics.snapshot_expired",
                "params": {"snapshot_id": snapshot_id,
                           "reason": "report_ids_unknown"},
                "retryable": False,
                "message": "该快照未确定纳入报告集合，不能用于同一快照导出。"})
        included_ids = [str(key) for key in frozen_reports]
        used_snapshot_id = snapshot_id
        review_status = frozen.get("review_status") or "current"
    else:
        state = _current_output_state(info, user, db, mode=mode)
        if mode == "team" and view_ctx.task_kind == "team":
            included_ids = _team_output_report_ids(state)
        else:
            archived = _archived_report_keys_for_view(info, db, user)
            included_ids = included_mod.included_report_ids(db, archived, identity_db=view_ctx.owner_db)
        used_snapshot_id = state.get("snapshot_id")
        review_status = state.get("review_status")
    wanted = set(included_ids)
    article_db = view_ctx.owner_db if mode == "team" and view_ctx.task_kind == "team" else db
    articles = [article for article in
                db_mod.list_articles(article_db, include_duplicates=True)
                if article.zotero_key in wanted]
    try:
        payload = generate_evidence_map(
            [article.to_dict() for article in articles], x, y,
            cluster_count=clusters)
    except ValueError as exc:
        raise _bad(exc) from exc
    payload = dict(payload)
    payload["snapshot_id"] = used_snapshot_id
    payload["included_report_ids"] = list(included_ids)
    # R1 / §5：草稿口径与快照口径要能被前端区分。
    payload["included_set_caliber"] = included_mod.INCLUDED_SET_CALIBER
    payload["mode"] = mode
    payload["review_status"] = review_status
    return payload


# ---- Batch W7 endpoints (additive) ----
# GRADE 证据质量评估器（衍生产品规格 §3）：auto-suggest 从既有合成/RoB/发表偏倚
# 结果自动预填降级因子，save 保存用户评估（可覆盖自动建议，服务端复算最终
# 质量），export 导出 GRADE 证据剖面 / Summary of Findings 表。本段为纯追加，
# 不修改上方任何既有行；核心计算在 coscreen/grade_assessor.py（纯计算、零
# 副作用、不联网），grade_assessments 表经 coscreen/db.py 的 _connect 自愈
# 机制创建（旧库无需手工迁移）。

class GradeAssessmentIn(BaseModel):
    comparison: str = Field(min_length=1, max_length=300)
    outcome: str = Field(min_length=1, max_length=300)
    timepoint: str = Field(min_length=1, max_length=100)
    outcome_type: Literal['critical', 'important', 'not_critical']
    initial_design: Literal['rct', 'observational', 'diagnostic']
    rob_downgrade: Literal['none', 'serious', 'very_serious', 'very_very_serious']
    inconsistency_downgrade: Literal['none', 'serious', 'very_serious', 'very_very_serious']
    indirectness_downgrade: Literal['none', 'serious', 'very_serious', 'very_very_serious']
    imprecision_downgrade: Literal['none', 'serious', 'very_serious', 'very_very_serious']
    publication_bias_downgrade: Literal['none', 'serious', 'very_serious', 'very_very_serious']
    large_effect_upgrade: Literal['none', 'plus_one', 'plus_two'] = 'none'
    dose_response_upgrade: Literal['none', 'plus_one', 'plus_two'] = 'none'
    plausible_confounding_upgrade: Literal['none', 'plus_one', 'plus_two'] = 'none'
    signal_sources: dict = Field(default_factory=dict)
    override_notes: str = Field(default='', max_length=4000)


_GRADE_DOWNGRADE_COLUMNS = ('rob_downgrade', 'inconsistency_downgrade',
                            'indirectness_downgrade', 'imprecision_downgrade',
                            'publication_bias_downgrade')
_GRADE_UPGRADE_COLUMNS = ('large_effect_upgrade', 'dose_response_upgrade',
                          'plausible_confounding_upgrade')


def _grade_levels(body: 'GradeAssessmentIn') -> tuple[dict, dict | None]:
    """请求体列名 → grade_assessor 因子名（升级因子全 none 时传 None）。"""
    downgrades = {'rob': body.rob_downgrade,
                  'inconsistency': body.inconsistency_downgrade,
                  'indirectness': body.indirectness_downgrade,
                  'imprecision': body.imprecision_downgrade,
                  'publication_bias': body.publication_bias_downgrade}
    upgrades = {'large_effect': body.large_effect_upgrade,
                'dose_response': body.dose_response_upgrade,
                'plausible_confounding': body.plausible_confounding_upgrade}
    nonzero = {factor: level for factor, level in upgrades.items() if level != 'none'}
    return downgrades, (nonzero or None)


def _grade_latest_rob_counts(db: Path, comparison: str, outcome: str,
                             timepoint: str, selected_study_ids: set[str]) -> dict | None:
    """按研究聚合 RoB overall（每研究取最新一条判定）→ overall_counts；无数据 None。"""
    rows = [row for row in analysis_mod.list_rob(db, outcome=outcome)
            if row['timepoint'] == timepoint and row['comparison'] in ('', comparison)
            and row['study_id'] in selected_study_ids]
    if not rows:
        return None
    latest: dict[str, dict] = {}
    for row in sorted(rows, key=lambda item: item['updated_at']):
        latest[row['study_id']] = row
    counts: dict[str, int] = {}
    for row in latest.values():
        counts[row['overall']] = counts.get(row['overall'], 0) + 1
    return {'overall_counts': counts}


def _grade_total_events(rows: list[dict]) -> int | None:
    """尽力从二分类效应 input_data 汇总事件总数；任一臂缺数则该研究不计，全缺返回 None。"""
    total, seen = 0, False
    for row in rows:
        data = row.get('input_data')
        if not isinstance(data, dict):
            continue
        arm_events = []
        for key in ('events_t', 'events_c'):
            value = data.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                arm_events = []
                break
            arm_events.append(value)
        if len(arm_events) == 2:
            seen = True
            total += sum(arm_events)
    return total if seen else None


@app.get("/api/tasks/{task_id}/analysis/grade/auto-suggest")
def grade_auto_suggest(task_id: str,
                       comparison: str = Query(min_length=1, max_length=300),
                       outcome: str = Query(min_length=1, max_length=300),
                       timepoint: str = Query(min_length=1, max_length=100),
                       initial_design: Literal['rct', 'observational', 'diagnostic'] = 'rct',
                       model: Literal['fixed', 'random', 'random_pm', 'random_reml'] = 'random',
                       user: dict = Depends(require_user)) -> dict:
    """从已有分析结果自动推导 GRADE 降级因子建议（纯本地计算，不联网）。"""
    from coscreen import grade_assessor

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    relations = _guard_relations(info, db)
    try:
        rows = analysis_mod.selected_effects(db, comparison, outcome, timepoint,
                                             relation_index=relations)
        if not rows:
            raise ValueError("该比较/结局/时间点下没有已选定的效应量，无法自动预填")
        measure = rows[0]["measure"]
        synthesis = analysis_mod.synthesize(db, comparison, outcome, timepoint,
                                            measure, model=model,
                                            relation_index=relations)
    except ValueError as exc:
        raise _bad(exc) from exc
    # 展示尺度 CI（比值类为自然尺度）优先；不可表示时退回分析尺度。
    ci_low = synthesis["ci_low"] if synthesis["ci_low"] is not None else synthesis["ci_analysis_low"]
    ci_high = synthesis["ci_high"] if synthesis["ci_high"] is not None else synthesis["ci_analysis_high"]
    if measure in analysis_mod.RATIOS:
        null_value = 1.0
    elif measure == "LOGIT_PROP":
        null_value = 0.5  # logit 尺度 0 对应比例 0.5
    else:
        null_value = 0.0
    imprecision = {"ci_low": ci_low, "ci_high": ci_high, "null_value": null_value}
    total_events = _grade_total_events(rows)
    if total_events is not None:
        imprecision["total_events"] = total_events
    try:  # Egger 回归：<10 项研究或单组指标不可用 → 发表偏倚留空由用户手动评估
        egger = advanced_mod.small_study_effects(db, comparison, outcome, timepoint, measure,
                                                 relation_index=relations)
        publication_bias = {"p_value": egger["egger_p"], "n_studies": egger["n_studies"]}
    except ValueError:
        publication_bias = None
    heterogeneity = {"i2_percent": synthesis["i2_percent"], "tau2": synthesis.get("tau2"),
                     "q_p": synthesis.get("q_p")}
    selected_study_ids = set(synthesis['study_ids'])
    rob_assessment = _grade_latest_rob_counts(db, comparison, outcome, timepoint,
                                              selected_study_ids)
    try:
        suggestion = grade_assessor.assess_grade(
            initial_design=initial_design,
            rob_assessment=rob_assessment,
            heterogeneity=heterogeneity, imprecision=imprecision,
            publication_bias=publication_bias)
    except ValueError as exc:
        raise _bad(exc) from exc
    rated = sum(rob_assessment['overall_counts'].values()) if rob_assessment else 0
    unrated = len(selected_study_ids) - rated
    suggestion['signal_sources']['rob'].update({
        'n_selected_studies': len(selected_study_ids),
        'n_rated_studies': rated,
        'n_unrated_studies': unrated,
        'coverage_complete': unrated == 0,
    })
    if unrated:
        suggestion['warnings'].append(
            f"偏倚风险评价仅覆盖 {rated}/{len(selected_study_ids)} 项已选研究；"
            "未评价研究未计入建议，请人工确认。")
    suggestion["synthesis"] = {
        "comparison": comparison, "outcome": outcome, "timepoint": timepoint,
        "measure": measure, "model": model, "ci_method": synthesis["ci_method"],
        "n_studies": synthesis["n_studies"], "pooled": synthesis["pooled"],
        "ci_low": synthesis["ci_low"], "ci_high": synthesis["ci_high"],
        "i2_percent": synthesis["i2_percent"], "total_events": total_events,
        "publication_bias_test_available": publication_bias is not None,
    }
    return suggestion


@app.post("/api/tasks/{task_id}/analysis/grade/save")
def grade_save(task_id: str, body: GradeAssessmentIn,
               user: dict = Depends(require_user)) -> dict:
    """保存用户的 GRADE 评估（可含对自动建议的覆盖）；服务端按同一规则复算最终质量。"""
    from contextlib import closing

    from coscreen import grade_assessor

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    downgrades, upgrades = _grade_levels(body)
    try:
        outcome = grade_assessor.final_quality(body.initial_design, downgrades, upgrades)
    except ValueError as exc:
        raise _bad(exc) from exc
    signals = {"initial_design": body.initial_design,
               "final_quality": outcome["final_quality"],
               "signals": body.signal_sources if isinstance(body.signal_sources, dict) else {}}
    # 列清单与冲突键都是本节固定常量（_GRADE_DOWNGRADE_COLUMNS / _GRADE_UPGRADE_COLUMNS），
    # 语句整体写成字面量；数据值一律走参数占位符。
    values = (task_id, body.comparison.strip(), body.outcome.strip(), body.timepoint.strip(),
              body.outcome_type,
              body.rob_downgrade, body.inconsistency_downgrade, body.indirectness_downgrade,
              body.imprecision_downgrade, body.publication_bias_downgrade,
              body.large_effect_upgrade, body.dose_response_upgrade,
              body.plausible_confounding_upgrade,
              json.dumps(signals, ensure_ascii=False), body.override_notes.strip(),
              user["username"], datetime.now().isoformat(timespec="seconds"))
    with closing(db_mod._connect(db)) as conn, conn:
        conn.execute(
            "INSERT INTO grade_assessments (task_id, comparison, outcome, timepoint, outcome_type, "
            "rob_downgrade, inconsistency_downgrade, indirectness_downgrade, imprecision_downgrade, "
            "publication_bias_downgrade, large_effect_upgrade, dose_response_upgrade, "
            "plausible_confounding_upgrade, signal_sources, override_notes, assessor, created_at) VALUES (?, "
            "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(task_id, comparison, outcome, "
            "timepoint, assessor) DO UPDATE SET outcome_type=excluded.outcome_type, "
            "rob_downgrade=excluded.rob_downgrade, inconsistency_downgrade=excluded.inconsistency_downgrade, "
            "indirectness_downgrade=excluded.indirectness_downgrade, "
            "imprecision_downgrade=excluded.imprecision_downgrade, "
            "publication_bias_downgrade=excluded.publication_bias_downgrade, "
            "large_effect_upgrade=excluded.large_effect_upgrade, "
            "dose_response_upgrade=excluded.dose_response_upgrade, "
            "plausible_confounding_upgrade=excluded.plausible_confounding_upgrade, "
            "signal_sources=excluded.signal_sources, override_notes=excluded.override_notes, "
            "created_at=excluded.created_at",
            values)
    return {"saved": True,
            "comparison": body.comparison.strip(), "outcome": body.outcome.strip(),
            "timepoint": body.timepoint.strip(), "downgrades": downgrades,
            "upgrades": {"large_effect": body.large_effect_upgrade,
                         "dose_response": body.dose_response_upgrade,
                         "plausible_confounding": body.plausible_confounding_upgrade},
            **outcome}


@app.get("/api/tasks/{task_id}/analysis/grade/export")
def grade_export(task_id: str,
                 format: str = Query(default="sof_table", pattern="^(sof_table)$"),
                 user: dict = Depends(require_user)) -> dict:
    """导出 GRADE 证据剖面 / Summary of Findings 表（结构化 JSON，可嵌入 Word/PPT）。"""
    from contextlib import closing

    from coscreen import grade_assessor

    info = _task_or_404(task_id)
    db = _screener_db(info, user["username"])
    # 属主库（团队任务里成员视角的关系来源固定读它）读不出来时照实说「文件坏
    # 了，恢复原库」，不让它落成服务器错误；问的人自己的库由 _screener_db 按
    # 同一句话拒绝。
    refusal = library_unreadable.own_library_refusal(Path(db))
    if refusal is not None:
        raise refusal
    owner = collaboration_mod.get_owner(
        collaboration_mod.shared_store_path(info.dir), task_id=info.task_id)
    if owner is not None:
        owner_refusal = library_unreadable.own_library_refusal(
            Path(_screener_db(info, str(owner["owner_username"]), ensure=False)))
        if owner_refusal is not None:
            raise owner_refusal
    relations = _guard_relations(info, db)
    columns = ("comparison", "outcome", "timepoint", "outcome_type",
               *_GRADE_DOWNGRADE_COLUMNS,
               *_GRADE_UPGRADE_COLUMNS, "signal_sources", "override_notes",
               "assessor", "created_at")
    with closing(db_mod._connect(db)) as conn:
        # 列清单为上方固定常量，语句整体写成字面量；task_id 走参数绑定。
        stored = conn.execute(
            "SELECT comparison, outcome, timepoint, outcome_type, rob_downgrade, inconsistency_downgrade, "
            "indirectness_downgrade, imprecision_downgrade, publication_bias_downgrade, large_effect_upgrade, "
            "dose_response_upgrade, plausible_confounding_upgrade, signal_sources, override_notes, assessor, "
            "created_at FROM grade_assessments WHERE task_id=? ORDER BY outcome, timepoint, comparison, "
            "assessor", (task_id,)).fetchall()
    if not stored:
        raise _bad("该任务尚无已保存的 GRADE 评估。", 404)
    assessments = []
    for row in stored:
        record = dict(zip(columns, row))
        try:
            signals = json.loads(record.get("signal_sources") or "{}")
        except ValueError:
            signals = {}
        if not isinstance(signals, dict):
            signals = {}
        signal_sources = signals.get("signals", {})
        if not isinstance(signal_sources, dict):
            signal_sources = {}
        stored_final = signals.get("final_quality")
        guard_note = None
        try:  # 研究数为尽力补充：效应量缺失时留空，不影响导出
            n_studies = len(analysis_mod.selected_effects(
                db, record["comparison"], record["outcome"], record["timepoint"],
                relation_index=relations))
        except analysis_mod.DependentSynthesisInputs:
            # D1-66：逐行降级——该节标待复核、研究数留空，导出照常 200。
            n_studies = None
            guard_note = ("待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）")
        except ValueError:
            n_studies = None
        row_assessment = {
            "comparison": record["comparison"], "outcome": record["outcome"],
            "timepoint": record["timepoint"], "outcome_type": record["outcome_type"],
            "signal_sources": signal_sources,
            "initial_design": signals.get("initial_design", "rct"),
            "downgrades": {"rob": record["rob_downgrade"],
                           "inconsistency": record["inconsistency_downgrade"],
                           "indirectness": record["indirectness_downgrade"],
                           "imprecision": record["imprecision_downgrade"],
                           "publication_bias": record["publication_bias_downgrade"]},
            "upgrades": {"large_effect": record["large_effect_upgrade"],
                         "dose_response": record["dose_response_upgrade"],
                         "plausible_confounding": record["plausible_confounding_upgrade"]},
            "final_quality": stored_final if stored_final in grade_assessor.GRADE_LEVELS else None,
            "n_studies": n_studies,
            "override_notes": record["override_notes"],
            "assessor": record["assessor"], "created_at": record["created_at"],
        }
        if guard_note:  # D1-66：仅守卫命中的行附带待复核标记（无关系时逐字节不变）
            row_assessment["review_note"] = guard_note
            row_assessment["review_required"] = True  # D1-71：行级标记 + 原因码
            row_assessment["review_reason_code"] = "dependent_inputs_undeclared"
        assessments.append(row_assessment)
    render_items = [dict(item) for item in assessments]
    for item in render_items:
        note = item.get("review_note")
        if note:  # D1-71：受影响行在 Comments 列带待复核，不以正常行出现
            item["comments"] = note
            if item.get("override_notes"):
                item["override_notes"] = note + "；" + str(item["override_notes"])
            # D1-73：受影响行的总体置信度与降级、升级计数一起置空——证据概要
            # 表该行只留 Comments 的待复核说明（build_sof_table 对带
            # review_required 的行渲染空格）；assessments 里保存的原值不变，
            # 修复关系后还能继续用。
            item["final_quality"] = None
            item["downgrades"] = None
            item["upgrades"] = None
    try:
        sof = grade_assessor.build_sof_table(render_items)
    except ValueError as exc:
        raise _bad(exc) from exc
    sof["n_assessments"] = len(assessments)
    sof["assessments"] = assessments
    return sof


# ---- Batch W6 endpoints (additive) ----
# 结构化数据提取模板（Data Extraction Templates，衍生产品规格 §2）：按研究设计的
# 提取表单一键映射为效应量入库。模板是代码不是数据（coscreen/extraction_templates.py，
# 零副作用纯计算）；效应量计算复用既有 arm-level / CI 换算实现，保存复用
# review_analysis.save_effect，入库前经 measure_registry.check_pool_compatibility 做
# 同池混指标校验。诊断 2×2 模板例外："DTA" 不是注册表已登记代码，按既有 DTA 架构
# 写入 review_dta_results（dta_analysis.save_result，bivariate 合成的输入）。

class ExtractionApplyIn(BaseModel):
    template_id: str = Field(min_length=1, max_length=100)
    study_id: str = Field(min_length=1, max_length=200)
    values: dict[str, float | int | str | bool | None] = Field(default_factory=dict)
    # review_effects 保存所需的分析层（comparison/outcome/timepoint）
    comparison: str = Field(default="", max_length=500)
    outcome: str = Field(default="", max_length=500)
    timepoint: str = Field(default="", max_length=500)
    effect_direction: str | None = Field(
        default=None, pattern="^(first_vs_second|second_vs_first|not_applicable)$")
    source_locator: str = Field(default="", max_length=500)
    # diagnostic_2x2 保存到 review_dta_results 所需的定位字段
    index_test: str = Field(default="", max_length=300)
    target_condition: str = Field(default="", max_length=300)
    threshold: str = Field(default="", max_length=300)
    reference_standard: str = Field(default="", max_length=300)


def _dta_count(values: dict, key: str) -> int:
    """提取值 -> 非负整数（DOR 信息性展示与 DTA 计数入库共用同一口径）。

    F-06：上限对齐 SQLite INTEGER（2**63-1）。整数判定只对 float 施加
    ``float(raw) != int(raw)`` —— 原实现对 int 也做该校验，2**63-1 被
    ``float(2**63-1) == 2**63`` 的舍入误判为"非整数"，与本端点主路径
    （DtaResultIn 直接入库 200）口径相反；而 2**63 恰为 float 可精确表示，
    反而穿过校验在 INSERT 处 OverflowError 500。

    b15·F4-43（含 F4-47）：本函数与 ``extraction_templates._coerce_number``
    是同一 apply 请求的两层校验——map 层刻意接受数字字符串与整数值浮点
    （``float(str(value).strip())``），保存层此前只认 ``int/float`` 实例，
    于是 schema 合法的 ``tp='3'`` 在 map 层算出 DOR、保存层随即以
    "TP 必须是非负整数" 拒绝（误导性 400，同一提交两层口径分裂）。此处按
    map 层同一口径放宽：数字字符串与整数值浮点一律接受，非整数/非有限/
    越界仍拒绝（R2：守卫放宽到合法域，不新增对合法输入的拒绝）。int 直传
    保持精确（不复经 float，F-06 的 2**63-1 边界不变）。
    """
    raw = values.get(key)
    if isinstance(raw, bool):
        raise ValueError(f"{key.upper()} 必须是非负整数")
    if isinstance(raw, int):
        count = raw
    else:
        try:
            number = raw if isinstance(raw, float) else float(str(raw).strip())
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(f"{key.upper()} 必须是非负整数") from exc
        if not math.isfinite(number) or not number.is_integer():
            raise ValueError(f"{key.upper()} 必须是非负整数")
        count = int(number)
    if count < 0:
        raise ValueError(f"{key.upper()} 必须是非负整数")
    if count > 2**63 - 1:
        raise ValueError(f"{key.upper()} 超出可存储的整数上限（2^63-1）")
    return count


@app.get("/api/tasks/{task_id}/extraction/templates")
def list_extraction_templates(task_id: str, user: dict = Depends(require_user)) -> dict:
    """返回所有内置提取模板（纯静态：不校验任务存在性、不触碰数据库）。"""
    from coscreen import extraction_templates

    return {"templates": [t.to_dict() for t in extraction_templates.TEMPLATES.values()]}


@app.post("/api/tasks/{task_id}/extraction/{article_key}/apply")
def apply_extraction(task_id: str, article_key: str, body: ExtractionApplyIn,
                     user: dict = Depends(require_user)) -> dict:
    """校验 -> map_to_effect 计算效应量 -> 保存（review_effects 或 review_dta_results）。"""
    from coscreen import extraction_templates
    from coscreen import measure_registry
    from coscreen.pool_compatibility import PoolCompatibilityError

    info = _task_or_404(task_id)
    template = extraction_templates.TEMPLATES.get(body.template_id)
    if template is None:
        raise _bad("未知的提取模板。", 400)
    db = _screener_db(info, user["username"])
    try:
        effect = extraction_templates.map_to_effect(template, body.values,
                                                    body.study_id.strip(), article_key)
    except ValueError as exc:
        raise _bad(exc) from exc

    if effect["measure"] == extraction_templates.DTA_ROUTING_CODE:
        # 诊断 2×2：写入既有 DTA 存储（bivariate 合成的输入），不进入 review_effects。
        # （DTA 是路由标签而非注册表 measure 代码，见 extraction_templates 模块说明。）
        if body.effect_direction not in {None, "not_applicable"}:
            raise _bad("诊断 2×2 模板不适用效应方向。", 400)
        try:
            dta_mod.save_result(db, body.study_id.strip(), body.index_test.strip(),
                                body.target_condition.strip(), body.threshold.strip(),
                                body.reference_standard.strip(),
                                _dta_count(body.values, "tp"), _dta_count(body.values, "fp"),
                                _dta_count(body.values, "fn"), _dta_count(body.values, "tn"),
                                article_key, source_locator=body.source_locator.strip())
        except ValueError as exc:
            raise _bad(exc) from exc
        return {"saved": True, "measure": extraction_templates.DTA_ROUTING_CODE,
                "estimate": effect.get("estimate"), "se": effect.get("se"),
                "se_scale": effect.get("se_scale"),
                "dor_unavailable": bool(effect.get("dor_unavailable")),
                "storage": "review_dta_results"}

    # 通用效应量路径：经现有 save_effect 入库
    comparison, outcome, timepoint = (body.comparison.strip(), body.outcome.strip(),
                                      body.timepoint.strip())
    if not all((comparison, outcome, timepoint)):
        raise _bad("提取结果入库需要比较方向、结局与时间点。", 400)
    # 混池护栏（measure_registry）：同一 comparison/outcome/timepoint 池内
    # 不得出现不同 family 的效应量（与 §2.6 的注册表交互约定一致）。
    pooled = [row["measure"] for row in analysis_mod.list_effects(db)
              if (row["comparison"], row["outcome"], row["timepoint"]) == (comparison, outcome, timepoint)]
    try:
        compatibility = measure_registry.check_pool_compatibility([*pooled, effect["measure"]])
    except ValueError as exc:
        raise _bad(exc) from exc
    if not compatibility["compatible"]:
        raise _bad(PoolCompatibilityError(compatibility["reasons"]))
    # 效应方向策略与既有 /analysis/effects、/analysis/format-effects 完全一致：
    # 方向性指标必须显式选择，非方向指标不适用。
    directional = effect["measure"] not in NON_DIRECTIONAL_MEASURES
    if directional and body.effect_direction not in {"first_vs_second", "second_vs_first"}:
        raise _bad("请显式选择效应方向（试验组 vs 对照组）如何对应到比较方向。", 400)
    if not directional and body.effect_direction not in {None, "not_applicable"}:
        raise _bad("该效应量不适用效应方向。", 400)
    input_data = dict(effect["input_data"])
    if directional:
        input_data["effect_direction"] = body.effect_direction
    if effect["measure"] in analysis_mod.RATIOS:
        input_data["se_scale"] = "log"
        input_data["se_scale_declaration"] = ("explicit" if effect.get("se_scale") == "log"
                                              else "legacy_implicit")
    try:
        result_id = analysis_mod.save_effect(
            db, body.study_id.strip(), comparison, outcome, timepoint,
            effect["measure"], effect["estimate"], effect["se"], article_key,
            input_data, effect["entry_method"], source_locator=body.source_locator.strip())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"saved": True, "measure": effect["measure"], "estimate": effect["estimate"],
            "se": effect["se"], "se_scale": effect.get("se_scale"),
            "storage": "review_effects", "result_id": result_id}


# ---- Batch W11 endpoints (additive) ----
# AL 模型升级 API（规格书 docs/handoff/2026-09-30-al-model-upgrade-spec.md §6）：
#   ① GET/PUT /api/tasks/{id}/al/profile[s]——模型预设（W9 coscreen/al/profiles.py，
#      纯数据零副作用模块，handler 内延迟导入）；
#   ② GET /api/tasks/{id}/al/stop-rules——停止规则注册表（W10
#      coscreen/al/stop_registry.py，纯数据）；
#   ③ GET /api/tasks/{id}/al/stop-certificate/check——召回证书检查（W4
#      coscreen/al/stop_certificate.py，纯函数）：只读筛选进度与未筛池，
#      判断是否到达 look 点并返回所需抽样条数与当前 k_t；不执行抽样
#      （§10 不变量 3：抽样是用户手动操作，抽验结果的证书判定走
#      RecallCertificate.should_stop，不在本端点内）；
#   ④ GET /api/tasks/{id}/al/shared-ranking——双盲共享排序（S2 全量模拟
#      9,600 场：共享排序双盲拓扑 0/15 零漏检，支配独立模型）：合并任务
#      目录下所有筛选员库的决策训练一个排序器，输出统一 top-N。
# 本段为纯追加，不修改上方任何既有行；全部端点 require_user 鉴权（对
# 路径含 task_id 的请求，鉴权层已统一做任务存在性/可见性校验）。

class ALProfileSetIn(BaseModel):
    """PUT /al/profile 请求体：profile 必须是 §4.1 固定的四个预设名之一。"""

    profile: Literal["legacy", "tuned", "cjk", "svm"]


def _task_al_profile(info: tasks_mod.TaskInfo) -> str | None:
    """读 task.json 的 "al_profile" 字段（未设置/损坏降级 -> None=旧版行为）。"""
    raw = tasks_mod._read_task_json(info.dir)  # noqa: SLF001  与 W5 protocol 同一条读路径
    if not raw:  # None（无文件）或 {}（损坏降级）
        return None
    stored = raw.get("al_profile")
    return stored if isinstance(stored, str) and stored else None


@app.get("/api/tasks/{task_id}/al/profiles")
def get_al_profiles(task_id: str, user: dict = Depends(require_user)) -> dict:
    """返回可用的 AL 模型预设列表与任务当前显式选择。"""
    from coscreen.al.profiles import DEFAULT_PROFILE, PROFILES

    info = _task_or_404(task_id)
    return {
        "default": DEFAULT_PROFILE,
        "al_profile": _personal_al_profile(info, user["username"]),
        "profiles": {
            name: {"name": p.name, "label": p.label, "description": p.description}
            for name, p in PROFILES.items()
        },
    }


@app.put("/api/tasks/{task_id}/al/profile")
def set_al_profile(task_id: str, body: ALProfileSetIn,
                   user: dict = Depends(require_user)) -> dict:
    """设置当前筛选员的 AL 模型预设（review67 L-03：改写失真 docstring）。

    实际行为：写入该筛选员的个人设置文件 ``al_settings_{slug}.json``
    （_save_al_settings 原子替换），并非 task.json 的 "al_profile" 字段；
    task.json 的 "al_profile" 仅作为旧任务级偏好的**只读回退**，且只对
    已验证属主生效（_personal_al_profile）。GET /al/profiles 返回的
    "al_profile" 也是按用户解析后的值。切换由用户显式操作（§0.4 第 4
    条无静默默认变更）；已有筛选标签不受影响，下一次重排起生效。
    task.json 缺失/损坏（info.degraded 降级只读）时统一 409 只读口径。
    """
    from coscreen.al.profiles import PROFILES

    info = _task_or_404(task_id)
    profile = PROFILES.get(body.profile)
    if profile is None:  # 双保险：Literal 已挡未知名，防 PROFILES 未来漂移
        raise _bad(f"未知的模型预设：{body.profile}", 422)
    if info.degraded: raise HTTPException(409, "Task is read only.")
    with tasks_mod._task_json_lock(info.dir):
        settings = _load_al_settings(info, user["username"])
        settings["profile"] = body.profile
        _save_al_settings(info, user["username"], settings)
    return {"al_profile": profile.name, "label": profile.label}


@app.get("/api/tasks/{task_id}/al/stop-rules")
def get_al_stop_rules(task_id: str, user: dict = Depends(require_user)) -> dict:
    """返回可用的停止规则列表（W10 注册表，纯静态：handler 不连库）。"""
    from coscreen.al.stop_registry import STOP_RULES

    return {"rules": STOP_RULES}


@app.get("/api/tasks/{task_id}/al/stop-certificate/check")
def check_stop_certificate(
    task_id: str,
    comparison: str,
    outcome: str,
    timepoint: str,
    screener: str | None = None,
    user: dict = Depends(require_user),
) -> dict:
    """检查当前是否满足召回证书的停止条件（只读，不执行抽样）。

    读当前筛选员的初筛进度（已筛数/纳入数）与未筛池，判断是否到达
    look 点（50%/70%/85%/95%）；到达时返回应随机抽验的条数
    m = ceil(池 × φ) 与当前容许剩余相关数 k_t = floor(found × (1-R)/R)。
    抽样本身由用户手动执行（§10 不变量 3），本端点不替用户选文献。
    comparison/outcome/timepoint 为评审问题上下文（与本库效应量定位
    三元组同构，便于前端把检查结果挂到对应比较/结局/时间点），原样
    回显，不参与证书数学。
    """
    from coscreen.al.stop_certificate import RecallCertificate

    info = _task_or_404(task_id)
    db = _screener_db(info, screener or user["username"])
    # T1-F 小整改/D1-72：证书数学用当前活动数字——与 /progress 同口径排除
    # 已归档报告；这是读接口，归档键读失败按 D1-32 结构化 503（不静默放行）。
    _archived = _archived_report_keys_for_view(info, db, user)
    if _archived:
        from coscreen import review_corrections as _corrections
        progress = _corrections.get_progress_excluding(db, _archived)
    else:
        progress = db_mod.get_progress(db)
    total = int(progress["total"])
    screened = int(progress["screened"])
    found_relevant = int(progress["include"])
    pool_size = total - screened
    fraction = (screened / total) if total > 0 else 0.0

    certificate = RecallCertificate()  # S1 推荐参数：R=0.95 α=0.05 φ=0.30
    k_t = certificate.threshold(found_relevant)
    # 浮点容差：screened/total 与 look 字面量可能差 1 ulp（如 17/20 vs 0.85）
    reached = [f for f in certificate.look_fractions
               if total > 0 and fraction >= f - 1e-9]
    at_look = bool(reached)
    look_fraction = max(reached) if reached else None
    upcoming = [f for f in certificate.look_fractions if fraction < f - 1e-9]
    next_look = min(upcoming) if upcoming else None
    required = certificate.required_sample_size(pool_size, k_t) if at_look else None

    if total == 0:
        message = "语料为空，尚无法评估停止条件。"
    elif at_look:
        message = (
            f"已到达检查点（{look_fraction:.0%}）：从未筛池 {pool_size} 条中随机抽取 "
            f"{required} 条人工判读；抽验量足且未发现新的相关文献时可停筛，"
            f"总召回 ≥{int(certificate.recall_target*100)}%（容许剩余相关 ≤ {k_t} 条）。"
            f"该声明的置信度按超几何上界随已发现相关数与实际抽验量变化"
            f"（k_t={k_t} 偏小时可能远低于 95%），并非固定 95%。"
        )
    else:
        message = (f"未到达检查点（当前已筛 {fraction:.1%}，下一检查点 "
                   f"{next_look:.0%}），请继续筛选。")

    return {
        "comparison": comparison,
        "outcome": outcome,
        "timepoint": timepoint,
        "certificate": {
            "recall_target": certificate.recall_target,
            "alpha": certificate.alpha,
            "sampling_fraction": certificate.sampling_fraction,
            "look_fractions": list(certificate.look_fractions),
        },
        "total_records": total,
        "screened_count": screened,
        "found_relevant": found_relevant,
        "pool_size": pool_size,
        "progress_fraction": fraction,
        "at_look_point": at_look,
        "look_fraction": look_fraction,
        "next_look_fraction": next_look,
        "k_t": k_t,
        "required_sample_size": required,
        "message": message,
    }


#: 共享排序的决策合并优先级：任一筛员纳入即按纳入训练（分歧键不静默
#: 丢弃；召回优先与产品哲学一致——证书目标是召回 ≥95%）。确定性合并，
#: 与库文件处理顺序无关。
_SHARED_DECISION_RANK = {"maybe": 0, "exclude": 1, "include": 2}


@app.get("/api/tasks/{task_id}/al/shared-ranking")
def get_shared_ranking(
    task_id: str,
    top: int | None = Query(default=None, ge=1, le=10000),
    screener: str | None = None,
    user: dict = Depends(require_user),
) -> dict:
    """双盲共享 AI 排序（S2 模拟：共享排序双盲拓扑最优，支配独立模型）。

    合并任务目录下所有筛选员库（{slug}.db，含当前用户）的决策
    （include > exclude > maybe），用合并标签训练**一个**排序器，
    返回统一排序供两个筛员共用。格式与现有 /al/rank 一致（附加
    al_profile/n_screeners/screeners 元数据）；top 省略时返回全量序。
    模型预设取 task.json 的 "al_profile"（PUT /al/profile 显式设置；
    未设置走旧版默认行为）。注意：既有 /al/rank 仍按各筛选员自己的
    标签独立排序（不在本段改动），需要共享模型时前端调本端点。
    """
    from coscreen.al.profiles import PROFILES

    info = _task_or_404(task_id)
    ctx = app.state.review_workflow.context(task_id, user)
    if ctx.task_kind == "team":
        # 2.1.6 FLOW II-A：共享标签写按有效角色（reconciler）收口。
        try:
            if not collaboration_mod.authorize_team_action(
                    ctx.collaboration_db, user["user_id"], "consensus:write", task_id=info.task_id):
                raise HTTPException(403, "Shared ranking requires an adjudicator.")
        except collaboration_mod.TeamRoleGateError as exc:
            raise _team_role_http(exc) from exc
    elif not collaboration_mod.authorize_action(ctx.collaboration_db, user["user_id"], "consensus:write", task_id=info.task_id):
        raise HTTPException(403, "Shared ranking requires an adjudicator.")
    if ctx.task_kind == "team" and any(v["mode"] != "paused" for v in app.state.review_workflow.settings(ctx)["stages"].values()):
        raise HTTPException(409, "Shared labels cannot be used during independent screening.")
    screener_name = _al_actor(screener, user)
    db = _screener_db(info, screener_name)
    settings = _load_al_settings(info, screener_name)
    stop_suggestion = _al_stop_payload(db, settings["stop_threshold"])
    articles = db_mod.list_articles(db, include_duplicates=False)

    # 1. 合并筛选员决策：本人库在前，其余按文件名排序（结果与顺序无关，
    #    见 _SHARED_DECISION_RANK 的确定性合并）；手工拷入的损坏/非筛选
    #    库文件跳过，不阻塞共享排序（单点故障约束）。
    merged: dict[str, str] = {}
    contributors: list[str] = []
    for db_file in [db, *sorted(p for p in info.db_files
                                if p.resolve() != db.resolve())]:
        try:
            rows = db_mod.list_decisions(db_file)
        except sqlite3.DatabaseError:
            continue
        contributed = False
        for row in rows:
            decision = str(row["decision"])
            if decision not in _SHARED_DECISION_RANK:
                continue
            contributed = True
            key = str(row["zotero_key"])
            current = merged.get(key)
            if current is None or (_SHARED_DECISION_RANK[decision]
                                   > _SHARED_DECISION_RANK[current]):
                merged[key] = decision
        if contributed:
            contributors.append(db_file.stem)

    # 2. 任务级模型预设（用户显式设置才生效；被篡改成未知名时显式 409，
    #    不静默回落——§0.4 第 4 条）
    if settings["strategy"] == _CLUSTER_STRATEGY:
        # 2.1.5 W6：共享排序同样支持 cluster——不训练、不需要模型预设；
        # 合并标签只用于筛出待筛候选（与 /al/rank 的 cluster 分支同口径，
        # 已决条目不进 order）。修复前该策略落到 query_order 抛
        # “未知查询策略”→ 500。
        seen: set[str] = set()
        base_keys: list[str] = []
        for article in articles:
            if article.zotero_key not in seen:
                seen.add(article.zotero_key)
                base_keys.append(article.zotero_key)
        candidates = [
            key for key in base_keys if merged.get(key) not in ("include", "exclude")
        ]
        order = _topic_cluster_order(articles, (), settings["seed"], candidates)
        entries = [{"zotero_key": key, "score": None} for key in order]
        if top is not None:
            entries = entries[:top]
        return {
            "available": True,
            "n_labeled": sum(1 for v in merged.values()
                             if v in ("include", "exclude")),
            "order": entries,
            "min_labeled": int(settings["min_labeled"]),
            "strategy": _CLUSTER_STRATEGY,
            "seed": int(settings["seed"]),
            "stop_suggestion": stop_suggestion,
            "al_profile": None,
            "n_screeners": len(contributors),
            "screeners": contributors,
        }
    profile = _personal_al_profile(info, screener_name)
    if profile is not None and profile not in PROFILES:
        raise _bad(f"任务保存的 AI 模型预设无效：{profile}", 409)

    # 3. 合并标签训练一个排序器（n_labeled 为合并后的训练标签数）
    ranker = ActiveLearningRanker(
        strategy=settings["strategy"],
        seed=settings["seed"],
        min_labeled=settings["min_labeled"],
        profile=profile,
    )
    try:
        result = ranker.rank(articles, merged)
    except ValueError as exc:
        # 与 /al/rank 同口径：svm/cjk 单类训练标签 → 400 非 500；
        # isinstance 精确匹配，符号缺失（svm.py 回退）时原样放行。
        if SingleClassTrainingError is not None and isinstance(
                exc, SingleClassTrainingError):
            raise _bad(str(exc)) from exc
        raise
    meta = {
        "min_labeled": int(settings["min_labeled"]),
        "strategy": settings["strategy"],
        "seed": int(settings["seed"]),
        "stop_suggestion": stop_suggestion,
        "al_profile": profile,
        "n_screeners": len(contributors),
        "screeners": contributors,
    }
    if result is None:
        return {
            "available": False,
            "reason": "not_enough_labels",
            "n_labeled": sum(1 for v in merged.values() if v in ("include", "exclude")),
            "order": [],
            **meta,
        }
    order = [
        {"zotero_key": key, "score": float(result.scores.get(key, 0.0))}
        for key in result.order
    ]
    if top is not None:
        order = order[:top]
    return {"available": True, "n_labeled": result.n_labeled, "order": order, **meta}


# ---- Batch W13 endpoints (additive) ----
# 活体综述监控器（Living Review Monitor，衍生产品规格 §5）：
# - 第一层（默认，100% 离线）：检索式记忆 + 手动增量导入（RIS/CSV）→ 去重 →
#   AL 热启动 → 重跑 Meta → 前后对比 + 变更报告，计算全部走
#   coscreen/living_review.py（纯计算模块）；
# - 第二层：save-search 生成 PubMed 可点击 URL（仅拼字符串，点击后的检索由
#   用户浏览器完成，后端不联网）；
# - 第三层（可选插件，默认关闭，W3 复活）：check-now 延迟导入
#   custom_backend/living_review_plugin.py 调 PubMed E-utilities（唯一联网
#   出口；显式 UA、短超时、读取上限、拒绝重定向），拉取结果合成虚拟 RIS
#   文件走 review_imports.upload() 受保护导入待审（不直接入库、不重算合并）；
#   失败统一 PubMedPluginError → 409 降级提示（不 500、不中断离线功能）；
#   enable-auto 只把开关写入 task.json 的 "living_review_auto" 字段，绝不
#   启动后台线程——「自动」由前端页面会话内定时器实现，应用关闭即停。
# 检索式与更新历史存 {task_dir}/living_review.json（读-改-写 + 原子写，与
# task.json 同一把路径级互斥锁）。本段为纯追加，不修改上方任何既有行。

_LIVING_REVIEW_DB_VALUES = ("pubmed", "embase", "cochrane", "manual")
_LR_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: 更新历史条数上限（最新在后写入，超限从头裁剪，防 living_review.json 无界增长）
_LR_HISTORY_LIMIT = 50

# 2.1.5 W3：已保存检索式改存统一检索式库（任务级 search_strategies.sqlite3）。
# 本段只做兼容层——旧 living_review.json 的 search_records 在首次访问时由
# coscreen.search_strategy 一次性并入（备份+幂等+留痕）；history 仍留旧文件。
from coscreen import search_strategy as search_strategy_core  # noqa: E402


class LivingReviewSearchIn(BaseModel):
    database: str = Field(pattern="^(pubmed|embase|cochrane|manual)$")
    query_string: str = Field(min_length=1, max_length=4000)
    last_run_date: str = Field(default="", max_length=10)
    total_hits_last: int = Field(default=0, ge=0, le=10**9)


class LivingReviewAutoIn(BaseModel):
    enabled: bool
    interval_days: int = Field(default=30, ge=1, le=3650)


class LivingReviewCheckIn(BaseModel):
    """check-now 请求体（W3 检索订阅复活，2.1.5 W4 多源分派）。

    - ``query_string``/``since_date``：本次增量拉取的检索式与起始日期；
      缺省时回退到任务已保存的第一条**同源**检索式（及其 last_run_date）。
      ``since_date`` 只对 PubMed 有意义（ERIC 无日期窗口，走 ID 差集）。
    - ``strategy_id``（2.1.5 W3）：统一检索式库条目 id；给出时按条目自带
      ``database`` 分派（PubMed/ERIC）；与显式 ``source`` 冲突时 400。
    - ``source``（2.1.5 W4，可选）：显式指定本次检查的源（``pubmed``/
      ``eric``）；不传时按条目自带 ``database``，再缺省按 PubMed 兼容路径。
      旧客户端不传即走 query_string/首条回退的既有行为（零回归）。
    - 结局层四字段（comparison/outcome/timepoint/measure）保留兼容旧客户端，
      受保护导入路径不重算合并（激活后由分析页单独运行），仅随历史条目回显。
    """

    strategy_id: int | None = Field(default=None, ge=1)
    source: Literal["pubmed", "eric"] | None = None
    query_string: str = Field(default="", max_length=4000)
    since_date: str = Field(default="", max_length=10)
    comparison: str = Field(default="", max_length=300)
    outcome: str = Field(default="", max_length=300)
    timepoint: str = Field(default="", max_length=100)
    measure: str = Field(default="", max_length=30)


def _pubmed_updates_to_ris(articles: list[dict]) -> str:
    """插件返回的 Article 形状 dict 列表 → RIS 文本（虚拟导入文件）。

    只写 ris_parser 会读回的标签：``ID  - PMID-<pmid>`` 作为全局稳定来源键
    （无空白、非纯数字序号，不会被解析器降级），使同一 PMID 在去重层按精确
    键识别为既有文献（不会作为不同文献重复入库）。行身份的三元组是
    ``(source_id, digest, row_index)``——source_id 由文件名决定（端点用固定
    名 ``pubmed-update.ris``），因此同一 PMID 集合重复拉取时复用既有源记录；
    PMID 集合变化会改变 digest，按「同一文件被改动后重导」的正常语义处理。
    多行文本（标题/摘要）折叠为单行：rispy 续行文法与本生成器的最小交集。
    """

    def one_line(value: object) -> str:
        return " ".join(str(value or "").split())

    lines: list[str] = []
    for article in articles:
        if not isinstance(article, dict):
            continue
        lines.append("TY  - JOUR")
        title = one_line(article.get("title"))
        if title:
            lines.append(f"TI  - {title}")
        for author in str(article.get("authors") or "").split(";"):
            author = author.strip()
            if author:
                lines.append(f"AU  - {author}")
        journal = one_line(article.get("journal"))
        if journal:
            lines.append(f"JO  - {journal}")
        try:
            year = int(article.get("year")) if article.get("year") else None
        except (TypeError, ValueError):
            year = None  # 年份形态异常时宁缺毋错，不阻断整批虚拟文件
        if year:
            lines.append(f"PY  - {year}")
        doi = one_line(article.get("doi"))
        if doi:
            lines.append(f"DO  - {doi}")
        abstract = one_line(article.get("abstract"))
        if abstract:
            lines.append(f"AB  - {abstract}")
        url = one_line(article.get("url"))
        if url:
            lines.append(f"UR  - {url}")
        key = one_line(article.get("zotero_key"))
        if key:
            lines.append(f"ID  - {key}")
        lines.append("ER  - ")
    return "\n".join(lines) + "\n"


def _living_review_store(info: tasks_mod.TaskInfo) -> Path:
    """检索式 + 更新历史的存储文件：``{task_dir}/living_review.json``。"""
    path = info.dir / "living_review.json"
    if not is_within(path, info.dir):
        raise _bad("非法路径。", 400)
    return path


def _read_living_review_state(info: tasks_mod.TaskInfo) -> dict:
    """读 living_review.json；不存在返回空骨架；损坏显式 409（不静默重置数据）。"""
    path = _living_review_store(info)
    if not path.is_file():
        return {"search_records": [], "history": []}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _bad("活体综述数据文件（living_review.json）已损坏。", 409)
    if not isinstance(state, dict):
        raise _bad("活体综述数据文件（living_review.json）已损坏。", 409)
    if not isinstance(state.get("search_records"), list):
        state["search_records"] = []
    if not isinstance(state.get("history"), list):
        state["history"] = []
    return state


def _mutate_living_review_state(info: tasks_mod.TaskInfo, mutate) -> dict:
    """living_review.json 的读-改-写骨架（与 task.json 同一把路径级互斥锁）。"""
    with tasks_mod._task_json_lock(info.dir):  # noqa: SLF001  与 _mutate_task 同一把锁
        state = _read_living_review_state(info)
        mutate(state)
        state["history"] = state["history"][-_LR_HISTORY_LIMIT:]
        tasks_mod._atomic_write_json(_living_review_store(info), state)  # noqa: SLF001  原子写
        return state


def _living_review_library(info: tasks_mod.TaskInfo):
    """2.1.5 W3 兼容层：打开统一检索式库；迁移/备份失败降级为可读 409（不 500）。"""
    try:
        return search_strategy_core.ensure_library(info.dir)
    except search_strategy_core.SearchStrategyError as exc:
        logger.warning("检索式库迁移失败（降级 503）：%s", exc)
        raise HTTPException(503, {
            "error_code": "storage_unavailable",
            "message_key": "search_strategy.storage_unavailable",
            "params": {},
        }) from exc
    except sqlite3.DatabaseError as exc:
        logger.warning("检索式库不可读（降级 503）：%s", exc)
        raise HTTPException(503, {
            "error_code": "storage_unavailable",
            "message_key": "search_strategy.storage_unavailable",
            "params": {},
        }) from exc


def _living_review_write_gate(info: tasks_mod.TaskInfo, user: dict) -> None:
    """兼容层 save-search 与统一库同一写闸（设计 §二.C：新增=属主/can_manage）。

    旧版 save-search 无写闸；2.1.5 W3 起成员不得经兼容层绕过
    ``POST /search-strategy/strategies`` 的权限闸。server 模式 legacy 任务
    维持既有 409 口径，desktop legacy 单机本人全权。
    """
    owner = collaboration_mod.get_owner(
        _collaboration_store(info), task_id=info.task_id)
    if owner is None:
        if _server_mode():
            # 与 /search-strategy 写闸同一错误码/形状（契约 §〇/§七）。
            raise HTTPException(409, {
                "error_code": "legacy_owner_unset",
                "message_key": "search_strategy.legacy_owner_unset",
                "params": {},
            })
        return
    if owner["owner_user_id"] != user["user_id"]:
        raise HTTPException(403, {
            "error_code": "write_forbidden",
            "message_key": "search_strategy.write_forbidden",
            "params": {},
        })


# review67 L-02：W13 遗留三件套 _lr_validate_measure/_lr_history_entry/
# _lr_ranker_for_task 已删除——检索式改存统一库、增量改走受保护导入后全仓
# 无任何调用方（grep 仅命中定义行）；现行链路 living_review_import_update
# 固定 409，PubMed/ERIC check-now 各自内联构造历史条目。


@app.get("/api/tasks/{task_id}/living-review/search-records")
def living_review_search_records(task_id: str,
                                 user: dict = Depends(require_user)) -> dict:
    """获取检索式列表和自动监控设置（纯读，不建筛选员库）。

    2.1.5 W3 兼容层：条目改读任务级统一检索式库（订阅视图），返回旧
    ``search_records`` 字段形状；旧 living_review.json 在首次访问时一次性
    并入（备份 + 幂等 + 留痕），本端点不再读写旧 ``search_records``。
    """
    info = _task_or_404(task_id)
    if not _task_visible_to(info, user):
        raise HTTPException(403, {
            "error_code": "task_forbidden",
            "message_key": "search_strategy.task_forbidden",
            "params": {},
        })
    conn = _living_review_library(info)
    try:
        records = search_strategy_core.compat_records(conn)
    finally:
        conn.close()
    raw = tasks_mod._read_task_json(info.dir) or {}  # noqa: SLF001
    auto = raw.get("living_review_auto")
    if not isinstance(auto, dict):
        auto = {}
    enabled = auto.get("enabled")
    interval_days = auto.get("interval_days", 30)
    return {
        "search_records": records,
        "living_review_auto": {
            "enabled": enabled if isinstance(enabled, bool) else False,
            "interval_days": (interval_days if isinstance(interval_days, int)
                              and not isinstance(interval_days, bool) else 30),
        },
    }


@app.post("/api/tasks/{task_id}/living-review/save-search")
def living_review_save_search(task_id: str, body: LivingReviewSearchIn,
                              user: dict = Depends(require_user)) -> dict:
    """保存/更新检索式（检索式记忆）——兼容层写入统一检索式库。

    旧客户端载荷与返回形状不变；条目落为 ``source=manual`` 草稿并立即
    订阅（活体综述面板的订阅视图立即可见）。同库同检索式的既有草稿就地
    更新；命中定稿/历史时只更新订阅游标与订阅位，绝不新建第二行、
    也不改写证据链（executed_at/hit_count 等由触发器锁定）。
    """
    info = _task_or_404(task_id)
    if not _task_visible_to(info, user):
        raise HTTPException(403, {
            "error_code": "task_forbidden",
            "message_key": "search_strategy.task_forbidden",
            "params": {},
        })
    _living_review_write_gate(info, user)
    if body.last_run_date and not _LR_DATE_RE.match(body.last_run_date):
        raise _bad("last_run_date 必须为 YYYY-MM-DD。", 400)
    conn = _living_review_library(info)
    try:
        record = search_strategy_core.compat_upsert(
            conn, database=body.database,
            query_string=body.query_string.strip(),
            last_run_date=body.last_run_date.strip(),
            total_hits_last=body.total_hits_last)
        records = search_strategy_core.compat_records(conn)
    except search_strategy_core.SearchStrategyError as exc:
        raise _bad(str(exc), 400) from exc
    finally:
        conn.close()
    return {"search_record": record, "search_records": records}


@app.get("/api/tasks/{task_id}/living-review/history")
def living_review_history(task_id: str,
                          user: dict = Depends(require_user)) -> dict:
    """获取历次更新的影响评估摘要（最新在前；纯读，不建筛选员库）。"""
    info = _task_or_404(task_id)
    state = _read_living_review_state(info)
    return {"history": list(reversed(state["history"]))}


@app.post("/api/tasks/{task_id}/living-review/enable-auto")
def living_review_enable_auto(task_id: str, body: LivingReviewAutoIn,
                              user: dict = Depends(require_user)) -> dict:
    """开启/关闭自动监控（显式操作，默认关闭）。

    只把设置写入 task.json 的 "living_review_auto" 字段——后端不启动任何
    后台线程/定时任务。「自动」的实现是前端 living_review.js 在**页面会话
    内**按间隔触发 check-now（应用关闭即停）；后端永远只在收到显式 HTTP
    请求时才联网拉取。
    """
    info = _task_or_404(task_id)
    settings = {"enabled": bool(body.enabled),
                "interval_days": int(body.interval_days)}
    # 读-改-写保留 task.json 既有字段（与 create_protocol 同一条写路径与锁）
    with tasks_mod._task_json_lock(info.dir):  # noqa: SLF001  与 _mutate_task 同一把锁
        raw = tasks_mod._read_task_json(info.dir)  # noqa: SLF001
        if not raw:
            raise _bad("任务描述文件已损坏，无法保存自动监控设置。", 409)
        raw["living_review_auto"] = settings
        tasks_mod._write_task_json(info.dir, raw)  # noqa: SLF001  原子写
    return {"living_review_auto": settings}


def _pubmed_unavailable(task_id: str, exc: Exception) -> HTTPException:
    """PubMedPluginError → 结构化 409，并按失败类型给**可执行**的指引。

    r8-r3 评审 high：原先所有失败都劝用户「稍后重试」，但体量类失败（响应
    超过读取上限、命中数过多、超时于大批量）重试永远不会成功——检索式命中
    量是常量。这里按异常文案分流：体量类给出缩小检索式/缩短日期窗口/分批
    导入三种可操作路径，网络类才建议重试。附带命中量上限说明，使「上限与
    命中量」的关系对用户可见。
    """
    text = str(exc)
    volume = any(marker in text for marker in ("读取上限", "超时", "timed out", "截断"))
    if volume:
        message = (
            f"PubMed 增量拉取未完成（{text}）。本次检索的命中量可能过大。"
            "可执行的处理：① 在检索式中加上限缩条件（如 AND review[pt]、"
            "限定 [tiab] 或日期范围）；② 把「上次检索日期」改近一些以缩小增量窗口；"
            "③ 直接从 PubMed 分批导出文件，经导入页受保护导入。")
        hint = "reduce_query_or_window"
    else:
        message = (
            f"PubMed 检索暂不可用（{text}）。离线功能不受影响：请稍后重试，"
            "或从 PubMed 导出文件后经导入页受保护导入。")
        hint = "retry_or_manual_import"
    from custom_backend.living_review_plugin import (
        EFETCH_PAGE_SIZE,
        MAX_RESPONSE_BYTES,
        RETMAX,
    )
    return HTTPException(409, {
        "code": "pubmed_unavailable",
        "message": message,
        "hint": hint,
        "limits": {
            "max_records_per_check": RETMAX,
            "efetch_page_size": EFETCH_PAGE_SIZE,
            "max_response_bytes": MAX_RESPONSE_BYTES,
        },
        "import_url": f"/api/tasks/{task_id}/import",
        "review_url": f"/api/tasks/{task_id}/import-batches",
    })


async def _eric_check_now(app, info: tasks_mod.TaskInfo, record, payload,
                          user: dict, query: str, owner_db) -> dict:
    """ERIC 增量链路（2.1.5 W4）：ID 差集 → 虚拟 RIS → 受保护导入待审。

    与 PubMed 分支同口径，但增量口径不同：ERIC API 没有日期过滤参数，因此
    增量 = 「检索式当前命中快照」减「任务目录已知 ERIC accession 键」
    （``coscreen.eric_incremental.diff_new_records``）。差集天然排除重复键、
    天然覆盖补录的旧文献；单次只比对 ``ERIC_INCREMENT_LIMIT``（500）条，
    超上限在响应里诚实披露（``scanned/limit/truncated/remaining`` + 结构化
    ``living_review.eric.truncated`` warning），不静默截断。

    断点续查（终审 #61 用户裁定）：上次截断的位置持久化在
    ``living_review.json`` 的 ``eric_scan`` 游标（既有存储落点，幂等），
    本次检查从断点继续（``start``），尾部未比对部分给 ``remaining_hits``
    「剩余 N 条」与 ``scan_next``；整段比完则游标清零、下次回到头部捕获
    新命中。失败零副作用：不写历史、不推进游标。

    - 待审口径：增量非空 → 合成虚拟 RIS（``eric-update.ris``，固定文件名
      复用来源身份）→ ``review_imports.upload()``；已有研究的任务 staged
      待审、绝不直入 articles，与手工上传/PubMed 增量同一条管线。
    - 命中数口径：游标 ``last_count = 增量条数``（设计 §二.3），不是上游
      numFound。
    - 文案：不新增自由文案——响应/历史条目给 ``message_key`` + ``params``
      （前端词典按 key 渲染），历史条目的旧 ``change_report`` 字段留空。
    """
    from custom_backend import eric_incremental_api as eric_inc
    from custom_backend.eric_search_api import EricSearchError

    query = (query or "").strip()
    if not query:
        raise HTTPException(400, {
            "error_code": "eric_source_required",
            "message_key": "living_review.eric_source_required",
            "params": {},
        })

    strategy_id = None
    if record is not None:
        strategy_id = record.get("id") or record.get("strategy_id")
    cursor_key = eric_inc.scan_cursor_key(
        int(strategy_id) if strategy_id is not None else None, query)
    # 游标按指纹绑定本次实际使用的检索式文本（条目 query_text 原地修改后
    # 旧断点不再适用，自动回到头部起查）。
    scan_start = eric_inc.read_scan_offset(
        _read_living_review_state(info), cursor_key, query=query)

    known = eric_inc.collect_known_eric_keys(owner_db)
    try:
        snapshot = await run_in_threadpool(
            eric_inc.fetch_eric_incremental, query, start=scan_start)
    except EricSearchError as exc:
        raise eric_inc.unavailable_error(info.task_id, exc) from exc
    increment = eric_inc.diff_new_records(snapshot["records"], known["keys"])

    name = eric_inc.VIRTUAL_FILENAME
    import_result = None
    if increment:
        virtual = UploadFile(file=BytesIO(
            eric_inc.increment_ris(increment).encode("utf-8")), filename=name)
        import_result = await app.state.review_imports.upload(
            info.task_id, user, [virtual], batch=False,
            source_ids=None, job_id=None, screener=None)

    when = datetime.now().isoformat(timespec="seconds")
    result = import_result or {}
    activated_new = int(result.get("n_new") or 0)
    pending_new = int(result.get("pending_records") or 0)
    staged = bool(result.get("staged"))
    duplicates = int(result.get("duplicates_against_db") or 0)
    batch_id = result.get("batch_id")
    disclosure = {
        "total_hits": snapshot["total_hits"],
        "scanned": snapshot["scanned"],
        "limit": snapshot["limit"],
        "baseline": bool(known["baseline"]),
        **eric_inc.remaining_hint(snapshot),
    }
    if not increment:
        message_key = eric_inc.KEY_NONE
        message_params = dict(disclosure)
    elif known["baseline"]:
        # 首查：建立基线键集，本次全部命中即增量（设计 §四 的前端提示依据）
        message_key = eric_inc.KEY_BASELINE
        message_params = {**disclosure, "increment": len(increment),
                          "staged": staged, "pending": pending_new,
                          "duplicates": duplicates, "batch_id": batch_id}
    elif staged:
        message_key = eric_inc.KEY_STAGED
        message_params = {"increment": len(increment), "pending": pending_new,
                          "duplicates": duplicates, "batch_id": batch_id}
    else:
        message_key = eric_inc.KEY_DIRECT
        message_params = {"increment": len(increment),
                          "activated_new": activated_new,
                          "duplicates": duplicates, "batch_id": batch_id}

    entry = {
        "when": when, "source": "eric", "label": name if increment else "",
        "comparison": payload.comparison, "outcome": payload.outcome,
        "timepoint": payload.timepoint, "measure": payload.measure,
        "fetched": len(increment),
        "n_new": activated_new,
        "pending_new": pending_new,
        "duplicates_removed": duplicates,
        "al_available": None, "conclusion_changed": False,
        "meta_before": None, "meta_after": None,
        # 结构化文案（本波新增源不用自由文案；旧字段留空保持历史条目形状）
        "change_report": "",
        "change_report_key": message_key,
        "change_report_params": message_params,
        "total_hits": snapshot["total_hits"],
        "scanned": snapshot["scanned"],
        "limit": snapshot["limit"],
        "truncated": snapshot["truncated"],
        "baseline": bool(known["baseline"]),
        # 断点续查（#61）：本次从哪条起比对 / 还剩多少条 / 下次从哪条继续。
        **eric_inc.remaining_hint(snapshot),
    }

    def _mutate(latest: dict) -> None:
        latest["history"].append(entry)
        # 游标推进与历史写入同一原子读-改-写（失败路径不会到这里）。
        # ``scan_next`` 用 get（测试替身的旧形状快照无此键 → 视作无断点）。
        eric_inc.apply_scan_cursor(
            latest, cursor_key, offset=int(snapshot.get("scan_next") or 0),
            total_hits=int(snapshot["total_hits"]), now=when, query=query)

    _mutate_living_review_state(info, _mutate)

    # 统一库游标推进：只在本次拉取可信时到达这里（失败/导入异常均已提前返回）。
    conn = _living_review_library(info)
    try:
        if strategy_id is not None:
            search_strategy_core.record_check(
                conn, int(strategy_id), fetched=len(increment), now=when)
        search_records = search_strategy_core.compat_records(conn)
    finally:
        conn.close()

    return {
        "checked": True, "source": "eric",
        "strategy_id": int(strategy_id) if strategy_id is not None else None,
        "query_string": snapshot["query"], "since_date": "",
        # 披露：ERIC 无日期窗口 + 单次比对上限 500（本波诚实披露字段）
        "baseline": bool(known["baseline"]),
        "total_hits": snapshot["total_hits"], "scanned": snapshot["scanned"],
        "limit": snapshot["limit"], "truncated": snapshot["truncated"],
        "unstable": snapshot["unstable"],
        # 断点续查（#61）：本次起点 / 剩余未比对 / 下次起点
        **eric_inc.remaining_hint(snapshot),
        "known_keys": known["eric_keys"],
        "fetched": len(increment),
        "virtual_file": name if increment else None,
        "activated_new": activated_new, "pending_new": pending_new,
        "already_present": duplicates, "staged": staged,
        "import": import_result,
        "import_url": f"/api/tasks/{info.task_id}/import",
        "review_url": f"/api/tasks/{info.task_id}/import-batches",
        "message_key": message_key, "message_params": message_params,
        "warnings": eric_inc.disclosure_warnings(snapshot, known),
        "history_entry": entry,
        "search_records": search_records,
        "outbound": ["api.ies.ed.gov"],
    }


@app.post("/api/tasks/{task_id}/living-review/check-now")
async def living_review_check_now(task_id: str,
                                  body: LivingReviewCheckIn | None = None,
                                  user: dict = Depends(require_user)) -> dict:
    """真实拉取增量 → 虚拟 RIS 文件 → 受保护导入（W3 PubMed / W4 多源）。

    按检索式库条目的 ``database`` 分派：``pubmed`` 走下方既有 E-utilities
    日期窗链路（本函数主体，2.1.5 W3 行为逐字节保留）；``eric`` 走
    :func:`_eric_check_now` 的 ID 差集链路（ERIC API 无日期过滤参数，见
    ``custom_backend/eric_incremental_api.py`` 模块文档）。其余库无公开
    增量 API → 409 ``source_unsupported``。

    治理红线（两源同口径）：本端点是唯一生产调用方，且只在收到本请求时
    才延迟导入并联网（默认关闭；无后台服务）。拉取结果不直接入库——合成
    虚拟 RIS 文件（PubMed ``PMID-…`` / ERIC ``EJ…`` 稳定键）走
    ``review_imports.upload()`` 与手工上传同一条受保护管线：staged 待审、
    元数据/候选核验、显式激活、溯源与撤销全继承。成功后追加 living_review
    历史并推进检索式游标（不覆盖用户录入的 total_hits_last）。

    降级契约：**插件**任何失败（不可达/超时/重定向被拒/坏响应）统一
    PubMedPluginError → 409 ``pubmed_unavailable``（ERIC 为 ``eric_unavailable``，
    同形）+ 手动导入指引，绝不 500、不中断离线功能。注意降级覆盖的是检索
    阶段；进入受保护导入管线后的失败与其他导入端点同语义（沿用管线既有
    错误映射）。
    """
    info = _task_or_404(task_id)
    ctx = app.state.review_imports.authorize(task_id, user, None)
    payload = body or LivingReviewCheckIn()
    requested_source = (payload.source or "").strip().lower() or None

    # 2.1.5 W3/W4：条目解析改走统一检索式库（旧 living_review.json 已一次性并入）。
    # - 显式 strategy_id：按条目自带 database 分派（PubMed/ERIC）；
    # - 未给 strategy_id 时按 query_string 在**指定源**的订阅条目中精确匹配：
    #   不传 source 时保持 HEAD 行为只在 PubMed 中匹配（旧 save-search 客户端
    #   的检索式不能被同文本的 Embase/ERIC 条目抢占）；显式 source=eric 才在
    #   ERIC 条目中匹配。
    # - 未匹配/未提供检索式时回退第一条订阅的**同源**条目（PubMed 分支为旧行为）。
    match_database = (None if payload.strategy_id is not None
                      else (requested_source or "pubmed"))
    conn = _living_review_library(info)
    cursor_revision = None
    try:
        # Both the strategy and its revision must come from the same snapshot.
        conn.execute("BEGIN")
        record = search_strategy_core.resolve_check_target(
            conn, strategy_id=payload.strategy_id,
            query_text=payload.query_string or "",
            database=match_database)
        if (record is None and payload.strategy_id is None
                and not (payload.query_string or "").strip()):
            fallback = next((row for row in search_strategy_core.compat_records(conn)
                             if row["database"] == (requested_source or "pubmed")
                             and str(row["query_string"]).strip()), None)
            if fallback is None:
                if requested_source == "eric":
                    raise HTTPException(400, {
                        "error_code": "eric_source_required",
                        "message_key": "living_review.eric_source_required",
                        "params": {},
                    })
                raise _bad("请先保存 PubMed 检索式（save-search）或在请求中提供 query_string。", 400)
            record = search_strategy_core.get_strategy(conn, fallback["strategy_id"])
        if record is not None:
            cursor_revision = search_strategy_core.read_cursor_revision(
                conn, int(record["id"]))
        conn.commit()
    except search_strategy_core.SearchStrategyError as exc:
        raise HTTPException(404, {
            "error_code": exc.code,
            "message_key": "search_strategy." + exc.code,
            "params": exc.params,
        }) from exc
    finally:
        conn.close()

    query = (payload.query_string or "").strip()
    database = requested_source or "pubmed"
    if record is not None:
        database = str(record.get("database") or "")
        if requested_source is not None and requested_source != database:
            # 条目自带源是权威（strategy_id 指向 ERIC 却声明 pubmed 是客户端错误）
            raise HTTPException(400, {
                "error_code": "source_conflict",
                "message_key": "living_review.source_conflict",
                "params": {"source": requested_source, "database": database},
            })
        saved_query = str(record.get("query_text") or "").strip()
        query = query or saved_query
        if query != saved_query:
            # 临时检索可借用条目的数据库，不能借用或推进条目的断点。
            record = None
    if database == "eric":
        # 2.1.5 W4：ERIC 走 ID 差集（无日期窗口），不进入下方 PubMed 日期校验。
        return await _eric_check_now(app, info, record, payload, user, query,
                                     ctx.owner_db)
    if database != "pubmed":
        # 其余库无公开增量 API（Embase/Cochrane/WoS/Other）。
        raise HTTPException(409, {
            "error_code": "source_unsupported",
            "message_key": "living_review.source_unsupported",
            "params": {"database": database},
        })
    since = (payload.since_date or "").strip()
    if not since and record is not None:
        # 订阅游标优先（旧客户端只录 last_run_date；executed_at 是定稿证据日期）
        since = str(record.get("last_run_date")
                    or record.get("executed_at") or "").strip()[:10]
    if since and not _LR_DATE_RE.match(since):
        raise _bad("since_date 必须为 YYYY-MM-DD。", 400)
    if not since:
        raise _bad("缺少增量起始日期：请提供 since_date，或先为检索式填写上次检索日期。", 400)

    # 默认关闭红线：插件只在本次显式请求内延迟导入；失败统一可捕获
    from custom_backend.living_review_plugin import (
        PubMedPluginError,
        fetch_pubmed_updates,
    )
    try:
        articles = await run_in_threadpool(fetch_pubmed_updates, query, since)
    except PubMedPluginError as exc:
        raise _pubmed_unavailable(task_id, exc) from exc

    # 截断即不完整（r8-r3 评审 medium）：一次检查最多 RETMAX 条，命中数超过
    # 该上限时拿到的只是前 RETMAX 条。此时若照常入库并把游标推进到今天，
    # 剩下的文献会被永久跳过（下一次从今天起算）。因此先判截断，直接给可执行
    # 指引，绝不写入半截增量。
    from custom_backend.living_review_plugin import RETMAX
    if len(articles) >= RETMAX:
        raise _pubmed_unavailable(task_id, PubMedPluginError(
            f"本次增量命中超过 {RETMAX} 条上限，结果被截断"))

    # 固定文件名（r8 评审 medium）：source 身份 = 完整文件名（import_sources.detect
    # 的 identity='filename:…'）。按秒时间戳命名会让每次检查都生成新 source_id，
    # 同一 PMID 反复新增 staged 源记录。固定名 + 固定内容 → 与手工重复上传同一
    # 文件完全同径（source_id/digest/row_index 三者相同 → 复用既有行，不新增）。
    # 增量集合变化时 digest 变化，与「手工重导一份改动过的文件」同语义（既有行
    # 保留、新行追加），此处如实记录而不宣称更强的不变量。
    name = "pubmed-update.ris"
    import_result = None
    if articles:
        virtual = UploadFile(file=BytesIO(
            _pubmed_updates_to_ris(articles).encode("utf-8")), filename=name)
        # 与手工上传同一条受保护管线（authorize/dedup/staged/溯源/历史）
        import_result = await app.state.review_imports.upload(
            task_id, user, [virtual], batch=False,
            source_ids=None, job_id=None, screener=None)

    when = datetime.now().isoformat(timespec="seconds")
    # 结果口径（r8 评审 medium）：只取管线返回的真实字段，不再用 len(articles)
    # 冒充「新增」。protected/staged 批次在激活前不推进筛选与合并，故
    # activated_new=0、pending_records>0；fresh 任务与手工上传同径直接激活。
    result = import_result or {}
    activated_new = int(result.get("n_new") or 0)
    pending_new = int(result.get("pending_records") or 0)
    staged = bool(result.get("staged"))
    duplicates = int(result.get("duplicates_against_db") or 0)
    if not articles:
        change_report = f"自 {since} 起 PubMed 无新增（检索式命中 0 条）。"
    elif staged:
        change_report = (
            f"PubMed 增量 {len(articles)} 条已进入受保护导入待审"
            f"（批 {result.get('batch_id')}：待审记录 {pending_new} 条，"
            f"与库内既有文献匹配 {duplicates} 条）；请到「导入核验」确认候选与"
            "元数据后激活。激活前不改变筛选队列与合并结果。")
    else:
        change_report = (
            f"PubMed 增量 {len(articles)} 条已直接导入"
            f"（新入库 {activated_new} 条，与库内既有文献匹配 {duplicates} 条）；"
            "本任务尚无研究记录，导入沿用首个来源的即时激活口径。"
            "合并结果需在分析页单独重跑。")

    def _mutate(latest: dict) -> None:
        latest["history"].append({
            "when": when, "source": "pubmed", "label": name,
            "comparison": payload.comparison, "outcome": payload.outcome,
            "timepoint": payload.timepoint, "measure": payload.measure,
            "fetched": len(articles),
            "n_new": activated_new,
            "pending_new": pending_new,
            "duplicates_removed": duplicates,
            "al_available": None, "conclusion_changed": False,
            "meta_before": None, "meta_after": None,
            "change_report": change_report,
        })

    state = _mutate_living_review_state(info, _mutate)

    # 统一库游标推进（2.1.5 W3；原 living_review.json 的 last_fetched_count/
    # last_checked_at/last_run_date 三列映射为 last_count/last_check_at/
    # executed_at）：只在本次拉取可信且未截断时推进——截断/插件失败/导入
    # 管线异常都在上方提前返回，不会走到这里。
    conn = _living_review_library(info)
    cursor_advanced = None
    try:
        if record is not None:
            cursor_advanced = search_strategy_core.record_check(
                conn, int(record["id"]), fetched=len(articles), now=when,
                expected_revision=cursor_revision)
        search_records = search_strategy_core.compat_records(conn)
    finally:
        conn.close()
    history_entry = next((entry for entry in reversed(state["history"])
                          if entry.get("label") == name), None)
    return {
        "checked": True, "source": "pubmed",
        "query_string": query, "since_date": since,
        "fetched": len(articles), "virtual_file": name,
        "activated_new": activated_new, "pending_new": pending_new,
        "already_present": duplicates, "staged": staged,
        "import": import_result,
        "import_url": f"/api/tasks/{task_id}/import",
        "review_url": f"/api/tasks/{task_id}/import-batches",
        "history_entry": history_entry,
        "search_records": search_records,
        "strategy_id": record.get("id") if record is not None else None,
        "cursor_advanced": cursor_advanced,
    }


# ---- Batch W12 endpoints (additive) ----
# 综述撰写器（Manuscript Builder，衍生产品规格 §4）：从本任务已积累的数据源
# （W5 方案 / 提取效应量 / RoB / W7 GRADE / 筛选流程计数 / 文献计量）按
# MANUSCRIPT_SECTIONS 模板逐节生成 PRISMA 2020 合规的综述稿件框架
# （Word / LaTeX / Markdown）。本段为纯追加，不修改上方任何既有行；核心计算
# 在 coscreen/manuscript_builder.py（纯计算、零副作用、不联网，规则驱动非
# LLM）。Discussion/Limitations/Conclusions 三节仅留占位（需作者手动撰写）。
# 合成 model/ci_method 是用户显式请求参数（默认 random/normal），并在稿件
# meta 与方法学段落中透明记录——不静默切换用户分析口径（约束 #4）。

class ManuscriptIn(BaseModel):
    """稿件生成请求（规格 §4.3：format/sections/include_figures/reference_style）。

    model/ci_method 为附加可选参数：生成稿件时对各效应量层重新合成所需
    （与 /analysis/grade/auto-suggest 的 model 查询参数同一做法，显式可覆盖、
    默认 random/normal，并在输出 meta 与方法学段落中如实记录）。

    ``snapshot_id``（B4b-1）：指定一份已冻结的 PRISMA 快照时，稿件的纳入
    报告/研究集合与该快照逐字一致（同一冻结版本），并在下载头
    ``X-ReviewFlow-Snapshot-Id`` 与预览 JSON 的 ``snapshot_id`` 回显；旧版
    无权、缺失或不再可重现 → 404 / 409 ``snapshot_expired``，绝不悄悄换成
    当前版本。``articles_scope="library"`` 取回旧行为（全库非重复题录，不做
    纳入过滤），缺省 ``"included"`` = 纳入集合（裁定 D1-11）。

    ``figure_layout`` / ``figure_lang``：结果流程图的选择。缺省 ``compact`` 与
    不给语言 = 英文紧凑图（稿件一直如此，正文只有英文）；``extended`` 为扩展
    版式。语言不可用时图回退英文（稿件不受影响），下载头
    ``X-ReviewFlow-Figure-Language`` / ``-Layout`` / ``-Language-Fallback``
    如实回显。
    """
    format: Literal["docx", "latex", "markdown"] = "docx"
    sections: list[str] = Field(default_factory=lambda: ["all"], max_length=25)
    include_figures: bool = True
    reference_style: Literal["ama", "vancouver", "apa"] = "ama"
    model: Literal["fixed", "random", "random_pm", "random_reml"] = "random"
    ci_method: Literal["normal", "hksj"] = "normal"
    snapshot_id: str | None = Field(default=None, max_length=128)
    articles_scope: Literal["included", "library"] = "included"
    mode: Literal["reviewer", "team"] = "reviewer"
    figure_lang: str | None = Field(default=None, max_length=32)
    figure_layout: Literal["compact", "extended"] = "compact"


def _manuscript_ref_dict(article) -> dict:
    """Article -> 参考文献条目 dict（卷/期/页从 raw 尽力提取，缺则留空不编造）。"""
    raw = article.raw if isinstance(article.raw, dict) else {}

    def first(keys: tuple[str, ...]) -> str:
        for key in keys:
            value = raw.get(key)
            if isinstance(value, (list, tuple)):
                value = next((item for item in value if str(item).strip()), "")
            text = str(value or "").strip()
            if text:
                return text
        return ""

    start = first(("pages", "start_page", "first_page", "SP"))
    end = first(("end_page", "EP"))
    pages = f"{start}-{end}" if start and end else start
    return {
        "zotero_key": article.zotero_key,
        "title": article.title or "",
        "authors": article.authors or "",
        "journal": article.journal or "",
        "year": article.year,
        "doi": article.doi or "",
        "volume": first(("volume", "VL")),
        "issue": first(("number", "issue", "IS")),
        "pages": pages,
    }


def _collect_manuscript_data(info: tasks_mod.TaskInfo, user: dict,
                             model: str, ci_method: str, *,
                             snapshot_id: str | None = None,
                             articles_scope: str = "included",
                             mode: str = "reviewer") -> dict:
    """汇总稿件全部数据源（纯读取：方案/文献/决策/效应量/RoB/GRADE/文献计量）。

    B4b-1 / 裁定 D1-11：研究特征与参考文献所用的 ``articles`` **默认取纳入
    集合**（纳入报告，排除已归档报告）；``articles_scope="library"`` 取回旧
    行为「全库非重复题录」。响应新增 ``included_report_ids`` /
    ``included_study_ids`` / ``snapshot_id``：三者与 Table 1、流程图引用同一
    份集合（``snapshot_id`` 非空即该集合来自这一份冻结版本）。

    归档键读失败（D1-32）→ 503 ``storage_unavailable``，绝不当作「没有归档」
    （由 ``_archived_report_keys_for_view`` 抛出结构化 503）。
    """
    from contextlib import closing

    from coscreen import __version__
    from coscreen import included_reports as included_mod
    from custom_backend import prisma_task_metrics as _ptm

    # R1：团队读门先于任何快照 404（与 GET prisma-metrics 同一判定）。只在
    # team 模式下解析 runtime context——reviewer 路径保持既有的「只 patch
    # _task_or_404 也能直调」兼容（既有用例依赖这一点）。
    view_ctx = None
    if mode == "team":
        view_ctx = app.state.review_workflow.context(info.task_id, user)
        if view_ctx.task_kind == "team":
            _ptm.require_team_read(view_ctx)

    raw_task = tasks_mod._read_task_json(info.dir) or {}  # noqa: SLF001  与 update_task 同一条读路径
    protocol = raw_task.get("protocol")
    try:
        db = _screener_db(info, user["username"])
        relations = _guard_relations(info, db)

        # --- 文献与 PRISMA 流程计数（当前筛选员库口径；含重复条目=检索识别数）---
        team_view = mode == "team" and view_ctx is not None and view_ctx.task_kind == "team"
        article_db = view_ctx.owner_db if team_view else db
        all_articles = db_mod.list_articles(article_db, include_duplicates=True)
        unique_articles = db_mod.list_articles(article_db, include_duplicates=False)
        state = None
        # 指定冻结快照时，纳入集合取该快照的 report_ids（同一冻结版本）；快照
        # 未确定报告集合（null）→ 明确失效，绝不换成当前版本。快照已冻结，
        # 不需要（也不应该）再读当前归档键——归档后的旧快照仍必须可读。
        resolved_snapshot_id = None
        if snapshot_id is not None:
            frozen = _frozen_snapshot_or_error(info, user, snapshot_id,
                                               mode=mode, ctx=view_ctx)
            frozen_reports = frozen.get("report_ids")
            if not isinstance(frozen_reports, list):
                raise HTTPException(409, {
                    "error_code": "snapshot_expired",
                    "message_key": "prisma_metrics.snapshot_expired",
                    "params": {"snapshot_id": snapshot_id,
                               "reason": "report_ids_unknown"},
                    "retryable": False,
                    "message": "该快照未确定纳入报告集合，不能用于同一快照导出。"})
            included_report_ids = [str(key) for key in frozen_reports]
            resolved_snapshot_id = snapshot_id
        else:
            # B4b-1 / D1-11 + D1-72：纳入集合 = 纳入报告（排除已归档报告）。
            # 归档键从属主库读（团队成员视角亦然），读失败 → 503（D1-32），
            # 不当「无归档」。
            if team_view:
                state = _current_output_state(info, user, db, mode=mode)
                included_report_ids = _team_output_report_ids(state)
            else:
                archived_for_view = _archived_report_keys_for_view(info, db, user)
                identity_db = (app.state.review_workflow.context(info.task_id, user).owner_db
                               if _server_mode() else db)
                included_report_ids = included_mod.included_report_ids(
                    db, archived_for_view, identity_db=identity_db)
        included_report_keys = set(included_report_ids)
        included_article_set = {article.zotero_key: article
                                for article in all_articles
                                if article.zotero_key in included_report_keys}
        if articles_scope == "library":
            article_rows = unique_articles  # 旧行为：全库非重复题录（不做纳入过滤）
        else:
            article_rows = [article for article in all_articles
                            if article.zotero_key in included_article_set]
        projected_studies = ((frozen if snapshot_id is not None else state) or {}).get("study_ids")
        if team_view and isinstance(projected_studies, list):
            included_study_ids = list(projected_studies)
        else:
            included_study_ids = included_mod.included_study_ids(
                article_db, included_report_ids)
        stage1 = db_mod.get_progress(db)
        stage2 = get_stage2_progress(db)
        # Identification belongs to the owner's catalogue, even when the
        # current reviewer stores their decisions in a separate personal DB.
        from custom_backend.prisma_task_metrics import identification_provenance
        owner = collaboration_mod.get_owner(_collaboration_store(info), task_id=info.task_id)
        owner_db = (_screener_db(info, str(owner['owner_username']), ensure=False)
                    if owner else db)
        provenance = identification_provenance(owner_db, include_pending=True)
        provenance_complete = (provenance['complete_provenance']
                               and not provenance['unidentified'])
        if not provenance_complete:
            # Compatibility field only: unresolved title candidates have no
            # is_duplicate_of mark and are not counted as confirmed removal.
            with closing(sqlite3.connect(db)) as _conn:
                marked_removed = _conn.execute(
                    "SELECT COUNT(*) FROM articles WHERE is_duplicate_of IS NOT NULL"
                ).fetchone()[0]
        prisma = {
            "identified": (sum(row['n'] for row in provenance['db_rows'])
                           if provenance_complete else None),
            # Retain the historical field for callers which inspect the
            # manuscript data object; rendering uses the verified value below.
            "duplicates_removed": (provenance['duplicate_count'] if provenance_complete
                                   else marked_removed),
            "verified_duplicates_removed": provenance['duplicate_count'],
            "identification_complete": provenance_complete,
            "identified_other": (sum(row['n'] for row in provenance['other_rows'])
                                 if provenance_complete else None),
            "personal_decisions": True,
            "screening_incomplete": bool(provenance['pending_titles'] or stage1['remaining'] or stage1['maybe']
                                          or stage2['remaining'] or stage2['maybe']),
            "records_screened": stage1["screened"],
            "records_excluded": stage1["exclude"],
            "records_included": (stage2["include"] if stage2["screened"] else stage1["include"]),
            "stage2_assessed": stage2["screened"],
            "stage2_included": stage2["include"],
        }
        # 同一快照 / 当前派生：流程图、正文计数都从**对账格**取（R1 第 2 条）。
        # ``prisma_fields`` / ``prisma_issues`` 是同一载荷的另两段，只给流程图的
        # 展示信息（逐来源行、排除理由行、归组待确认注记），不参与任何数字。
        prisma_cells = None
        prisma_fields = None
        data_has_cells = True
        review_status = None
        issues = []
        if snapshot_id is not None:
            prisma_cells = list(frozen.get("cells") or [])
            prisma_fields = frozen.get("fields")
            review_status = frozen.get("review_status") or "current"
            issues = list(frozen.get("issues") or [])
        else:
            # 一次取齐版本 / 状态 / 问题 / 逐格（同一 summary 载荷，不重复调用）。
            if state is None:
                state = _current_output_state(info, user, db, mode=mode)
            prisma_cells = state.get("cells")
            prisma_fields = state.get("fields")
            review_status = state.get("review_status") or "unknown"
            issues = state.get("issues") or []
            if state.get("legacy_fallback"):
                # 直调接缝：不给 cells 键，让 builder 用旧 prisma + 草稿标注。
                prisma_cells = None
                data_has_cells = False
            else:
                data_has_cells = True
            # S2（R2）：当前派生且与最近冻结一致时，实际版本也在这里一次带回，
            # 供 generate/preview 复用（不再二次调用状态探针）。
            resolved_snapshot_id = state.get("snapshot_id")
            # S3（R2）fail-closed 的落点在下游：``prisma_cells`` 键存在但为空时
            # manuscript_builder._prisma_counts 返回 None（正文留占位 + 草稿
            # 说明），因此不再清空旧 prisma——既有直调方（只读该字典的
            # 单测）保持可用，而稿件/图形/证据地图都不回退旧口径。

        # --- 提取与合成（已选定效应量按比较/结局/时间点分组，逐层重新合成）---
        effects = analysis_mod.list_effects(db)
        selected = [row for row in effects if row["selected"]]
        strata: dict[tuple[str, str, str], list[dict]] = {}
        for row in selected:
            strata.setdefault((row["comparison"], row["outcome"], row["timepoint"]), []).append(row)
        study_labels = {study["id"]: study["label"] for study in analysis_mod.list_studies(db)}
        syntheses = []
        for (comparison, outcome, timepoint), rows in sorted(strata.items()):
            measure = rows[0]["measure"]
            entry = {"comparison": comparison, "outcome": outcome, "timepoint": timepoint,
                     "measure": measure, "model": model, "ci_method": ci_method,
                     "result": None, "error": None, "egger": None, "egger_note": None}
            try:
                result = analysis_mod.synthesize(db, comparison, outcome, timepoint,
                                                 measure, model, ci_method,
                                                 relation_index=relations)
                for effect in result["effects"]:  # 森林图用研究标签而非裸 id
                    effect["study_label"] = study_labels.get(effect["study_id"],
                                                             effect["study_id"])
                entry["result"] = result
            except analysis_mod.DependentSynthesisInputs:
                # D1-66：逐层降级——该节标待复核，其余层照常（不整端点 409）。
                entry["error"] = ("待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）")
            except ValueError as exc:  # 层内不可合成（<2 项研究/混池等）→ 如实记为 error
                entry["error"] = str(exc)
            try:  # Egger：<10 项研究或单组指标不可用 → note 说明，发表偏倚节如实呈现
                entry["egger"] = advanced_mod.small_study_effects(
                    db, comparison, outcome, timepoint, measure,
                    relation_index=relations)
            except analysis_mod.DependentSynthesisInputs:
                # D1-66：同上，Egger 节降级为待复核说明。
                entry["egger_note"] = ("待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）")
            except ValueError as exc:
                entry["egger_note"] = str(exc)
            syntheses.append(entry)
        extraction = {
            "n_studies": len({row["study_id"] for row in effects}),
            "n_effects": len(effects),
            "measures": sorted({row["measure"] for row in effects}),
            "entry_methods": sorted({row["entry_method"] for row in effects
                                     if row.get("entry_method")}),
        }

        # --- RoB（每研究取最新一条 overall，与 GRADE auto-suggest 同一聚合口径）---
        rob_rows = analysis_mod.list_rob(db)
        latest_rob: dict[str, dict] = {}
        for row in sorted(rob_rows, key=lambda item: item["updated_at"]):
            latest_rob[row["study_id"]] = row
        overall_counts: dict[str, int] = {}
        for row in latest_rob.values():
            overall_counts[row["overall"]] = overall_counts.get(row["overall"], 0) + 1
        frameworks: dict[str, int] = {}
        for row in rob_rows:
            frameworks[row["framework"]] = frameworks.get(row["framework"], 0) + 1
        rob = ({"n_assessments": len(rob_rows), "frameworks": frameworks,
                "overall_counts": overall_counts} if rob_rows else None)

        # --- GRADE（读 W7 的 grade_assessments 表，复用 build_sof_table 组表）---
        from coscreen import grade_assessor
        grade = None
        with closing(db_mod._connect(db)) as conn:  # noqa: SLF001  与 W7 段同一连接工厂
            stored = conn.execute(
                "SELECT comparison,outcome,timepoint,rob_downgrade,inconsistency_downgrade,"
                "indirectness_downgrade,imprecision_downgrade,publication_bias_downgrade,"
                "large_effect_upgrade,dose_response_upgrade,plausible_confounding_upgrade,"
                "signal_sources,override_notes FROM grade_assessments WHERE task_id=? "
                "ORDER BY outcome,timepoint,comparison,assessor", (info.task_id,)).fetchall()
        if stored:
            assessments = []
            for row in stored:
                record = dict(zip(("comparison", "outcome", "timepoint",
                                   "rob_downgrade", "inconsistency_downgrade",
                                   "indirectness_downgrade", "imprecision_downgrade",
                                   "publication_bias_downgrade", "large_effect_upgrade",
                                   "dose_response_upgrade", "plausible_confounding_upgrade",
                                   "signal_sources", "override_notes"), row))
                try:
                    signals = json.loads(record.get("signal_sources") or "{}")
                except ValueError:
                    signals = {}
                if not isinstance(signals, dict):
                    signals = {}
                grade_note = None  # 须在 try 之前初始化（修前在 except 后无条件复位=死代码）
                try:
                    n_studies = len(analysis_mod.selected_effects(
                        db, record["comparison"], record["outcome"], record["timepoint"],
                        relation_index=relations))
                except analysis_mod.DependentSynthesisInputs:
                    # D1-66/D1-71：GRADE 节逐行降级——研究数留空并标待复核，稿件照常出。
                    n_studies = None
                    grade_note = ("待复核：同一样本的报告被挂在不同研究（dependent_inputs_undeclared）")
                except ValueError:
                    n_studies = None
                row_assessment = {
                    "comparison": record["comparison"], "outcome": record["outcome"],
                    "timepoint": record["timepoint"],
                    "initial_design": signals.get("initial_design", "rct"),
                    "downgrades": {"rob": record["rob_downgrade"],
                                   "inconsistency": record["inconsistency_downgrade"],
                                   "indirectness": record["indirectness_downgrade"],
                                   "imprecision": record["imprecision_downgrade"],
                                   "publication_bias": record["publication_bias_downgrade"]},
                    "upgrades": {"large_effect": record["large_effect_upgrade"],
                                 "dose_response": record["dose_response_upgrade"],
                                 "plausible_confounding": record["plausible_confounding_upgrade"]},
                    "final_quality": signals.get("final_quality"),
                    "n_studies": n_studies,
                    "override_notes": record["override_notes"],
                }
                if grade_note:  # D1-66：仅守卫命中的行标待复核（无关系时逐字节不变）
                    row_assessment["grade_review_note"] = grade_note
                assessments.append(row_assessment)
            render_items = [dict(item) for item in assessments]
            for item, raw in zip(render_items, assessments):
                note = raw.get("grade_review_note")
                if note:  # D1-71：受影响行在 Comments 列带待复核，不以正常行出现
                    item["comments"] = note
                    if item.get("override_notes"):
                        item["override_notes"] = note + "；" + str(item["override_notes"])
                    # D1-73：与单人分支同口径——稿件 GRADE 表该行总体置信度与
                    # 降级列一起留空；review_required 只加在渲染行上，原始
                    # assessments（含保存的原值）不带该标记。
                    item["review_required"] = True
                    item["final_quality"] = None
                    item["downgrades"] = None
                    item["upgrades"] = None
            try:
                sof = grade_assessor.build_sof_table(render_items)
            except ValueError:
                sof = None
            grade = {"n_assessments": len(assessments), "sof": sof}
    except OSError as exc:
        logger.warning("稿件数据汇总读库 I/O 失败（降级 503）：%r", exc)
        raise screener_library_busy_http() from exc
    except sqlite3.DatabaseError as exc:
        # 包 main503-r2：坏库字节/锁忙/读失败与 W7/导出同口径 503（G 线同款）。
        logger.warning("稿件数据汇总读库失败（降级 503）：%r", exc)
        raise screener_library_busy_http() from exc

    return {
        "task": {"task_id": info.task_id, "display_name": info.display_name},
        "protocol": protocol if isinstance(protocol, dict) else None,
        "prisma": prisma,
        "articles": [_manuscript_ref_dict(a) for a in article_rows],
        # B4b-1：纳入集合单列（研究特征/参考文献都只读集合内的条目）。
        "included_articles": [_manuscript_ref_dict(a)
                              for a in all_articles
                              if a.zotero_key in included_article_set],
        "included_report_ids": list(included_report_ids),
        "included_study_ids": list(included_study_ids),
        "snapshot_id": resolved_snapshot_id,
        "articles_scope": "library" if articles_scope == "library" else "included",
        # R1：流程图/正文计数走对账格；未核对的导出带 review_status 与 issues。
        **({"prisma_cells": prisma_cells} if data_has_cells else {}),
        "prisma_fields": prisma_fields,
        "prisma_issues": list(issues),
        "review_status": review_status,
        "issues": issues,
        "mode": mode,
        "included_set_caliber": included_mod.INCLUDED_SET_CALIBER,
        "extraction": extraction,
        "rob": rob,
        "syntheses": syntheses,
        "grade": grade,
        "software": {"name": "ReviewFlow", "version": __version__},
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def _figure_option_headers(figure_lang: str | None, figure_layout: str) -> dict:
    """稿件流程图选项的响应头：实际绘制的语言、回显的版式、回退标记——与正文
    图形出口（``figure_exports``）同一组头。"""
    from coscreen import manuscript_builder
    from custom_backend import figure_exports

    language, fell_back = manuscript_builder.resolve_figure_language(figure_lang)
    return figure_exports.figure_option_headers(language=language,
                                                layout=figure_layout,
                                                fell_back=fell_back)


def _build_manuscript_or_400(data: dict, sections: list[str], include_figures: bool,
                             reference_style: str, *, figure_lang: str | None = None,
                             figure_layout: str = "compact") -> dict:
    """``figure_lang`` / ``figure_layout`` 是结果流程图的选择，随数据交给构建器
    （``_section_results_flow`` 读 ``data["figure_lang"]`` / ``["figure_layout"]``）。"""
    from coscreen import manuscript_builder

    payload = {**data, "figure_lang": figure_lang, "figure_layout": figure_layout}
    try:
        return manuscript_builder.build_manuscript(
            payload, sections=sections, include_figures=include_figures,
            reference_style=reference_style)
    except manuscript_builder.ManuscriptError as exc:
        raise _bad(exc, 400) from exc


_MANUSCRIPT_MEDIA = {
    "docx": ("application/vnd.openxmlformats-officedocument."
             "wordprocessingml.document", "docx"),
    "latex": ("application/x-tex; charset=utf-8", "tex"),
    "markdown": ("text/markdown; charset=utf-8", "md"),
}


@app.post("/api/tasks/{task_id}/analysis/manuscript/generate")
def manuscript_generate(task_id: str, body: ManuscriptIn,
                        user: dict = Depends(require_user)) -> Response:
    """生成稿件框架（Word/LaTeX/Markdown，规则驱动非 LLM，纯本地计算不联网）。"""
    from coscreen import manuscript_builder

    if body.model == "fixed" and body.ci_method == "hksj":
        raise _bad("固定效应模型不支持 HKSJ 置信区间（与 /analysis/synthesis 同一约束）。", 400)
    info = _task_or_404(task_id)
    data = _collect_manuscript_data(
        info, user, body.model, body.ci_method,
        snapshot_id=body.snapshot_id, articles_scope=body.articles_scope,
        mode=body.mode)
    manuscript = _build_manuscript_or_400(data, body.sections, body.include_figures,
                                          body.reference_style,
                                          figure_lang=body.figure_lang,
                                          figure_layout=body.figure_layout)
    media_type, suffix = _MANUSCRIPT_MEDIA[body.format]
    if body.format == "docx":
        payload = manuscript_builder.render_docx(manuscript)
    elif body.format == "latex":
        payload = manuscript_builder.render_latex(manuscript).encode("utf-8")
    else:
        payload = manuscript_builder.render_markdown(manuscript).encode("utf-8")
    response = _file_response(payload, media_type,
                              f"{task_id}-manuscript.{suffix}")
    # 同一快照导出：回显实际使用的版本。S2（R2）：复用 _collect_manuscript_data
    # 已取回的同一载荷，不再二次调用 _current_output_state。
    used_snapshot_id = data.get("snapshot_id")
    current_status = data.get("review_status")
    if used_snapshot_id:
        response.headers["X-ReviewFlow-Snapshot-Id"] = str(used_snapshot_id)
    if current_status and not body.snapshot_id:
        response.headers["X-ReviewFlow-Review-Status"] = str(current_status)
    # 流程图实际使用的语言 / 版式。
    response.headers.update(_figure_option_headers(body.figure_lang, body.figure_layout))
    return response


@app.get("/api/tasks/{task_id}/analysis/manuscript/preview")
def manuscript_preview(task_id: str,
                       reference_style: str = Query(
                           default="ama", pattern="^(ama|vancouver|apa)$"),
                       model: str = Query(
                           default="random", pattern="^(fixed|random|random_pm|random_reml)$"),
                       ci_method: str = Query(
                           default="normal", pattern="^(normal|hksj)$"),
                       snapshot_id: str | None = Query(default=None, max_length=128),
                       articles_scope: str = Query(
                           default="included", pattern="^(included|library)$"),
                       mode: str = Query(
                           default="reviewer", pattern="^(reviewer|team)$"),
                       figure_lang: str | None = Query(default=None, max_length=32),
                       figure_layout: Literal["compact", "extended"] = "compact",
                       response: Response = None,
                       user: dict = Depends(require_user)) -> dict:
    """返回 Markdown 预览（全部章节；图表内联为 data-URI SVG，前端直接渲染）。"""
    from coscreen import manuscript_builder

    if model == "fixed" and ci_method == "hksj":
        raise _bad("固定效应模型不支持 HKSJ 置信区间（与 /analysis/synthesis 同一约束）。", 400)
    info = _task_or_404(task_id)
    data = _collect_manuscript_data(
        info, user, model, ci_method,
        snapshot_id=snapshot_id, articles_scope=articles_scope, mode=mode)
    manuscript = _build_manuscript_or_400(data, ["all"], True, reference_style,
                                          figure_lang=figure_lang,
                                          figure_layout=figure_layout)
    # S2（R2）：同上——同一载荷一次取齐，不重复调用。
    used_snapshot_id = data.get("snapshot_id")
    review_status = data.get("review_status")
    # 流程图实际使用的语言 / 版式。
    response.headers.update(_figure_option_headers(figure_lang, figure_layout))
    return {
        "markdown": manuscript_builder.render_markdown(manuscript),
        "meta": manuscript["meta"],
        # B4b-1：同一快照导出——纳入集合与版本随预览一起给出。
        "snapshot_id": used_snapshot_id,
        "included_report_ids": data.get("included_report_ids") or [],
        "included_study_ids": data.get("included_study_ids") or [],
        "articles_scope": data.get("articles_scope"),
        # R1：未核对导出的草稿语义与前端据以区分的口径标记。
        "mode": data.get("mode"),
        "review_status": review_status,
        "issues": data.get("issues") or [],
        "included_set_caliber": data.get("included_set_caliber"),
        "sections": [{"key": section["key"], "title": section["title"],
                      "source": section["source"],
                      "placeholder": section["placeholder"]}
                     for section in manuscript["sections"]],
    }


# Read-only workspace overview.
from custom_backend.screening_read_service import aggregate_fulltext_worklist
from custom_backend.workspace_overview_api import register_workspace_overview_routes

register_workspace_overview_routes(
    app, require_user,
    fulltext_aggregate=lambda task_id, user, source_id:
        aggregate_fulltext_worklist(app.state.review_workflow, task_id, user, source_id),
    account_lookup=auth.get_user_by_id,
)

from custom_backend.reading_personal_api import register_reading_personal_routes
register_reading_personal_routes(app, require_user, app.state.review_workflow)

from custom_backend.arbitration_hub import register_arbitration_hub
register_arbitration_hub(
    app, require_user=require_user, read_store=_arbitration_read_store, write_store=_arbitration_store,
    task_lookup=_task_or_404, server_mode=_server_mode, team_task=_task_is_team, owner_db=_coding_owner_db,
    server_merge=server_merge_screening_arbitration, merge_csv=merge_decisions_ep,
    collaboration=collaboration_mod, check_blind=_arbitration_double_blind_guard,
    fulltext_db=lambda info, user: _screener_db(info, user["username"], ensure=False),
)
