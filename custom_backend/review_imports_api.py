"""Protected import orchestration and authenticated batch review routes."""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from coscreen import db as db_mod, import_history, import_sources, review_imports as store, review_workflow as workflow
from coscreen import import_review_undo as review_undo
from coscreen import import_title_pairs
from coscreen import review_field_provenance as review_field_prov
from coscreen import runtime_switches
from coscreen.dedup import TitleComparisons, find_duplicates, find_title_candidate_groups, titles_normalized_once
from coscreen.models import Article

logger = logging.getLogger(__name__)


class _NoFolder:
    """同步导入、别的入口的导入用的：三个钩子都不做事，任务目录随便碰。"""

    def hold(self, _task_id: str) -> None:
        return None

    def release(self, _task_id: str) -> None:
        return None

    def available(self, _task_id: str) -> bool:
        return True

    def history_saved(self, _history_id: str) -> None:
        return None

    def history_id(self) -> str | None:
        return None


#: 写库之前发现这两样在比对期间变了：后台导入按最新的库重算一遍再写（只重来一次）。
_MOVED_ON = ("import_catalogue_changed", "workflow_version_conflict")
#: 重算过的那次导入：导入历史的那一行和导入报告里都带上这个，如实说明。
RECHECKED = dict(import_history.MATCHED_AGAIN)

#: 导入开始前等「正在做的任务库整理」最多多久（custom_backend.library_compaction）：
#: 同步导入在请求里等，所以短，等不完回 409；后台导入在后台线程里等，可以久一点。
SYNC_COMPACTION_WAIT_SECONDS = 5.0
BACKGROUND_COMPACTION_WAIT_SECONDS = 600.0


def _moved_on(exc: BaseException) -> bool:
    return (isinstance(exc, HTTPException) and exc.status_code == 409
            and isinstance(exc.detail, dict) and exc.detail.get("code") in _MOVED_ON)


def _history_row_exists(history_path, history_id, task_id, owner_name) -> bool:
    """导入历史里还有没有这一行（重算的那一遍想接着用它，历史里才只留一行）。
    问不出来就当没有：另起一行，照常做完。"""
    if not history_id:
        return False
    try:
        return import_history.has_import(history_path, task_id=task_id, screener=owner_name,
                                         import_id=history_id)
    except Exception:  # noqa: BLE001 - 历史里多一行也比导入做不成强
        logger.exception('could not look up the history row %s', history_id)
        return False


def _storage_unavailable(exc):
    """S1 站点收口（review_imports_api 12 站）：裸 sqlite3.DatabaseError（含
    coscreen.review_imports.StorageUnavailable 标记子类）→ typed 503。

    信封形状沿用本域既有先例（eric_incremental_api._resolve_eric_strategy 的
    storage_unavailable 503 dict：error_code/message_key/params），按任务口径
    补齐 retryable；不引 team_http_errors 的十语/recovery 全装（零超范围）。
    字符串诊断仍经 `from exc` 保留在服务端日志/异常链。
    """
    return HTTPException(503, {
        'error_code': 'storage_unavailable',
        'message_key': 'import_review.storage_unavailable',
        'params': {},
        'retryable': True,
    })


class VersionBody(BaseModel):
    expected_policy_version: int | None = None


class CandidateBody(VersionBody):
    status: Literal['duplicate', 'not_duplicate', 'undecided']
    keeper_key: str | None = None
    keeper_record_id: str | None = None
    #: 冲突字段选择：{字段: "keeper" | 被合并记录 id}，仅对两边都有值的冲突生效。
    conflict_picks: dict[str, str] | None = None
    #: 仅存储用于审计关联 AI 预填与人的最终选择。
    ai_suggestion_id: str | None = None
    #: 人工确认的依据自由文本（任务书 §3.1 第 5 条；可选）。
    basis: str | None = Field(default=None, max_length=2000)


class MetadataBody(VersionBody):
    model_config = ConfigDict(extra='forbid')
    action: Literal['keep_existing', 'accept_incoming', 'field_picks']
    #: 逐字段采用：{字段: "keep" | "incoming"}，缺省=keep。
    picks: dict[str, Literal['keep', 'incoming']] | None = None

    @field_validator('picks')
    @classmethod
    def _known_metadata_fields(cls, value):
        for field in value or {}:
            if field not in store.METADATA_FIELDS:
                raise ValueError('Unknown metadata field: %s' % field)
        return value


class BulkItem(BaseModel):
    kind: Literal['candidate', 'metadata']
    id: str = Field(min_length=1, max_length=128)
    keeper_key: str | None = None
    keeper_record_id: str | None = None
    conflict_picks: dict[str, str] | None = None
    ai_suggestion_id: str | None = None
    ai_preview_digest: str | None = Field(default=None, max_length=64)


class BulkBody(VersionBody):
    actions: list[BulkItem] = Field(min_length=1, max_length=100)


def _receipt_progress(owner_db) -> tuple[dict, bool]:
    """导入回执的进度（T1-F 小整改/D1-72）：归档键读得到 → 与 /progress 同
    口径排除已归档报告；读失败不 503（导入提交已成功）→ 旧口径快照，由调用
    方在进度块旁标注 ``archive_state_unknown: true``。归档标记只写属主库，
    导入目标即属主库（fresh.owner_db），成员发起的导入同样读属主库口径。
    """
    from coscreen import review_corrections as _corrections
    try:
        archived = _corrections.archived_report_keys_for(owner_db)
    except _corrections.ArchiveUnavailable:
        return db_mod.get_progress(owner_db), True
    if not archived:
        return db_mod.get_progress(owner_db), False
    return _corrections.get_progress_excluding(owner_db, archived), False


class ImportRuntime:
    def __init__(self, app, parse_upload, progress, fuzzy_progress, stabilize, title_groups, history_path, touch,
                 folder=None):
        self.app = app
        self.parse_upload, self.progress, self.fuzzy_progress = parse_upload, progress, fuzzy_progress
        self.stabilize, self.title_groups = stabilize, title_groups
        self.history_path, self.touch = history_path, touch
        # 后台导入交进来的一组钩子（custom_backend.import_jobs.FolderHooks）：管线要碰
        # 任务目录的时候说一声，删除任务好和它错开。没交进来（同步导入）就什么都不做。
        self.folder = folder if folder is not None else _NoFolder()

    @property
    def workflow(self):
        return self.app.state.review_workflow

    def _compaction_jobs(self):
        """任务库整理的管理员（``custom_backend.library_compaction``，``main.py`` 挂在
        应用上）。没挂就没有这道闸门。"""
        return getattr(getattr(self.app, "state", None), "library_compaction_jobs", None)

    def _task_info(self, task_id: str, user: dict):
        """这个任务的信息（目录、任务号）。任务已经不在了（或者查不了）就是 ``None``：
        导入自己走到查任务那一步会按原来的错报出去。"""
        try:
            return self.workflow.context(task_id, user).info
        except Exception:  # noqa: BLE001
            return None

    def authorize(self, task_id, user, screener):
        with self.workflow.write_guard(task_id, user, 'screen') as ctx:
            if screener and screener != ctx.owner['owner_username']:
                raise HTTPException(403, 'Imports are written only to the verified task owner catalogue.')
            if ctx.info.degraded:
                raise HTTPException(409, 'Task is read-only.')
            return ctx

    @staticmethod
    def _checked_sources(files: list, source_ids: list[str] | None) -> list[str]:
        """收文件之前先查两样（同步做法和后台做法一样）：文件的个数，来源清单和文件对得上。"""
        if not files or len(files) > 20:
            raise HTTPException(400, 'Choose between 1 and 20 import files.')
        source_ids = source_ids if source_ids is not None else ['auto'] * len(files)
        if len(source_ids) != len(files) or any(not isinstance(s, str) or not s for s in source_ids):
            raise HTTPException(400, 'source_ids must be a JSON array aligned with uploaded files.')
        return source_ids

    @staticmethod
    def _parsed(name: str, articles: list, path: Path, source_id: str) -> dict:
        """一个解析好的文件：文章、刚解析出来的原样（重算的时候照它重做一遍）、原件、来源。"""
        originals = [a.to_dict() for a in articles]
        for article in articles:
            article.raw['source_file'] = name
        return {'name': name, 'articles': articles, 'originals': originals, 'raw_path': path,
                'source_id': None if source_id == 'auto' else source_id,
                'digest': hashlib.sha256(path.read_bytes()).hexdigest()}

    async def upload(self, task_id: str, user: dict, files: list, *, batch: bool,
                     source_ids: list[str] | None, job_id: str | None, screener: str | None,
                     search_run_id: str | None = None,
                     hold_for_replacement: bool = False) -> dict:
        source_ids = self._checked_sources(files, source_ids)
        # D1-16：显式检索运行号（可空）只由 /import、/import-batch 透传；
        # 其他入口的自动接线不在本阶段。参数逐调用传递（运行时实例是
        # app.state 共享单例，不能把请求态挂在 self 上）。
        search_run_id = search_run_id or None
        hold_for_replacement = bool(hold_for_replacement)
        # Synchronous worker authorization: never hold a threading.RLock across await.
        ctx = await asyncio.to_thread(self.authorize, task_id, user, screener)
        tmpdir = Path(tempfile.mkdtemp(prefix='reviewflow_import_'))
        imported = False
        gated = False
        try:
            jobs = self._compaction_jobs()
            if jobs is not None:
                # 导入和任务库整理不同时动一间库：正在做的整理等它做完（等不完 409），
                # 整个导入期间排队里的整理不出队。会等，所以放线程里。
                await asyncio.to_thread(jobs.begin_import, task_id,
                                        SYNC_COMPACTION_WAIT_SECONDS)
                gated = True
            self.progress(job_id, task_id, user['user_id'], 'parse', 2)
            parsed = []
            for i, upload in enumerate(files):
                name, articles, path = await self.parse_upload(upload, tmpdir, i)
                parsed.append(self._parsed(name, articles, path, source_ids[i]))
                self.progress(job_id, task_id, user['user_id'], 'parse', min(9, 2 + 7 * (i + 1) // len(files)))
            result = await asyncio.to_thread(self.complete, job_id, task_id, user, parsed, batch, screener,
                                             search_run_id, hold_for_replacement)
            imported = True
            return result
        except Exception as exc:
            self.progress(job_id, task_id, user['user_id'], 'error', 100, error=str(exc))
            raise
        finally:
            if gated:
                jobs.end_import(ctx.info, user, imported)
            shutil.rmtree(tmpdir, ignore_errors=True)

    def complete(self, job_id, task_id, user, parsed, batch, screener, search_run_id=None,
                 hold_for_replacement=False, *, run=None) -> dict:
        """解析之后的全部：查重、写库、收尾。同步做法和后台做法走的都是这一段，
        所以两边的结果一样；出错时抛的也是同一个错。"""
        result = (run or self.process)(task_id, user, parsed, batch, job_id, screener,
                                       search_run_id, hold_for_replacement)
        # 复审 B3：文件级解析告警（截断/嵌合拆分/编码回退）随 API 响应
        # 返回，Web 端不再只看到「少一条」；逐条去重保持出现顺序。
        parse_warnings: list[str] = []
        for entry in parsed:
            for article in entry['articles']:
                for warning in (article.raw.get('_parse_warnings') or []):
                    if warning not in parse_warnings:
                        parse_warnings.append(warning)
        if parse_warnings:
            result['parse_warnings'] = parse_warnings
        self.progress(job_id, task_id, user['user_id'], 'complete', 100, staged=result['staged'], batch_id=result['batch_id'])
        return result

    async def receive(self, task_id, user, files, *, batch, source_ids, job_id, screener,
                      folder: Path, receive_upload) -> list[dict]:
        """后台做法的前一半，在请求里做：检查、收下文件，不解析。

        收文件时的检查（文件数、扩展名、大小、编码）和同步做法是同一个函数
        （``receive_upload``），拒收时回的还是原来的状态码和那句话。过了才落盘。
        """
        source_ids = self._checked_sources(files, source_ids)
        # Synchronous worker authorization: never hold a threading.RLock across await.
        await asyncio.to_thread(self.authorize, task_id, user, screener)
        self.progress(job_id, task_id, user['user_id'], 'parse', 2)
        received = []
        for i, upload in enumerate(files):
            name, path = await receive_upload(upload, folder, i)
            received.append({'name': name, 'path': path, 'size': path.stat().st_size,
                             'source_id': None if source_ids[i] == 'auto' else source_ids[i]})
        return received

    def run_stored(self, task_id, user, received, *, batch, job_id, screener, parse_stored,
                   search_run_id=None, hold_for_replacement=False, before_retry=None) -> dict:
        """后台做法的后一半，在后台线程里做：解析收下来的文件，然后走和同步一样的
        查重、写库（:meth:`complete`）。写库前发现文献目录在比对期间变了，按最新的
        库重算一遍再写，只重来一次。"""
        jobs = self._compaction_jobs()
        info = self._task_info(task_id, user) if jobs is not None else None
        gated = imported = False
        try:
            if info is not None:
                # 和同步导入同一个闸门（见 upload）：这里在后台线程里，等得久一点。
                jobs.begin_import(task_id, BACKGROUND_COMPACTION_WAIT_SECONDS)
                gated = True
            parsed = []
            for i, item in enumerate(received):
                parsed.append(self._parsed(item['name'], parse_stored(item['name'], item['path']),
                                           item['path'], item['source_id']))
                self.progress(job_id, task_id, user['user_id'], 'parse', min(9, 2 + 7 * (i + 1) // len(received)))
            result = self.complete(job_id, task_id, user, parsed, batch, screener, search_run_id,
                                   hold_for_replacement,
                                   run=lambda *args: self.rechecked(*args, before_retry=before_retry))
            imported = True
            return result
        except Exception as exc:
            self.progress(job_id, task_id, user['user_id'], 'error', 100, error=str(exc))
            raise
        finally:
            if gated:
                jobs.end_import(info, user, imported)

    def rechecked(self, task_id, user, files, batch, job_id, screener, search_run_id=None,
                  hold_for_replacement=False, *, before_retry=None) -> dict:
        """:meth:`process` 跑一遍；写库前发现文献目录（或者设置版本）在比对期间变了，
        就按最新的库再跑一遍。第二遍用的文章照刚解析出来的原样重做：第一遍里比对和
        来源归属都改过手里那一份。再变就按原来的错报出去（同步做法就是这样）。

        导入历史只留一行，而且只落定一次：第一遍被拒的那一下不把这一行写成失败（它还写着
        「准备中」，中途来看的人不会以为导入失败了），重算那一遍做完才把最终结果写进去。
        任务目录里的记录两遍都记着，见 ``custom_backend.import_jobs``。
        """
        sources = [entry['source_id'] for entry in files]
        try:
            return self._while_held(self.process, task_id, user, files, batch, job_id, screener,
                                    search_run_id, hold_for_replacement, leave_row_open=True)
        except HTTPException as exc:
            if not _moved_on(exc):
                raise
            first, refused = self.folder.history_id(), exc
        again = [{'name': entry['name'],
                  'articles': [self._with_source_file(original, entry['name'])
                               for original in entry['originals']],
                  'originals': entry['originals'], 'raw_path': entry['raw_path'],
                  'source_id': source_id, 'digest': entry['digest']}
                 for entry, source_id in zip(files, sources)]
        try:
            if before_retry is not None:
                before_retry(refused)
            return self._while_held(self.process, task_id, user, again, batch, job_id, screener,
                                    search_run_id, hold_for_replacement, reuse_history=first)
        except BaseException:
            # 第二遍还没碰到导入历史那一行就停了（任务正被删除、登录过期……）：那一行不能一直
            # 写着「准备中」，把第一遍被拒这件事落定上去。第二遍自己已经落定的行不动。
            self._settle_open_row(task_id, user, first,
                                  {'status': 'failed', 'error': str(refused), 'rechecked': dict(RECHECKED)})
            raise

    def _settle_open_row(self, task_id, user, history_id, note: dict) -> None:
        """导入历史里这一行要是还写着「准备中」，照实落定（见 ``import_history.settle_unfinished_import``）。"""
        if not history_id:
            return
        try:
            if not self.folder.available(task_id):
                return  # 任务目录正被删除：不去碰它（那会把目录重新建出来）
            info = self.workflow.context(task_id, user).info
            import_history.settle_unfinished_import(self.history_path(info), history_id, note)
        except Exception:  # noqa: BLE001 - 导入本身已经出错了，这里只记下来
            logger.exception('Unable to settle the history row %s of the matched-again import', history_id)

    @staticmethod
    def _with_source_file(original: dict, name: str) -> Article:
        article = Article.from_dict(original)
        article.raw['source_file'] = name
        return article

    def _while_held(self, process, task_id, user, files, batch, job_id, screener, search_run_id,
                    hold_for_replacement, **options) -> dict:
        try:
            return process(task_id, user, files, batch, job_id, screener, search_run_id,
                           hold_for_replacement, **options)
        finally:
            # 比对那一段放开过，写库那一段又占上：不管走到哪一步出的错，这里都放开。
            self.folder.release(task_id)

    def process(self, task_id, user, files, batch, job_id, screener,
                search_run_id=None, hold_for_replacement=False, *, reuse_history=None,
                leave_row_open=False):
        """解析之后的查重和写库。``reuse_history`` 只有后台导入重算的那一遍才给：
        导入历史接着用第一遍那一行，所以历史里只留一行（同步导入永远是新的一行）。
        ``leave_row_open`` 只有重算之前的那一遍才给：被拒的那一下不把导入历史那一行
        写成失败，留给重算那一遍落定（见 :meth:`rechecked`）。"""
        snapshot = sqlite3.connect(':memory:')
        snapshot.row_factory = sqlite3.Row
        # 开关开着：这次导入里同一个标题只规范化一次，标题的两两比较放在一份里，
        # 几次查重共用。关着：这两样都不做，照原来的做法。
        titles = ExitStack()
        if runtime_switches.IMPORT_DEDUP_ONCE:
            titles.enter_context(titles_normalized_once())
        shared = TitleComparisons() if runtime_switches.IMPORT_DEDUP_ONCE else None
        try:
            # 后台导入从这时起占着任务目录（要读属主库、往导入历史里写原件）；同步导入
            # 和别的入口这里什么都不做。任务正在被删除的话后台导入到这里就停。
            self.folder.hold(task_id)
            with self.workflow.write_guard(task_id, user, 'screen') as ctx:
                if screener and screener != ctx.owner['owner_username']:
                    raise HTTPException(403, 'Only owner catalogue imports are permitted.')
                if ctx.info.degraded:
                    raise HTTPException(409, 'Task is read-only.')
                try:  # S1 站①（原 141 行）：store.migrate（coscreen.review_imports.migrate 函数体站点已同抛标记）
                    store.migrate(ctx.owner_db)
                except sqlite3.DatabaseError as exc:
                    raise _storage_unavailable(exc) from exc
                valid_sources = {s['id'] for s in workflow.sources(ctx.owner_db)} | {workflow.UNASSIGNED}
                if any(f['source_id'] and f['source_id'] not in valid_sources for f in files):
                    raise HTTPException(400, 'Unknown source ID. Create or select a task source before importing.')
                try:  # S1 站②（原 145 行）：写连接打开 + has_research（函数体站点 L222 经此入口）
                    with closing(workflow.connect(ctx.owner_db)) as conn, conn:
                        protected = store.has_research(ctx.info.dir, conn)
                except sqlite3.DatabaseError as exc:
                    raise _storage_unavailable(exc) from exc
                try:  # S1 站③（原 147 行）：只读快照连接 + backup
                    with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                        conn.backup(snapshot)
                except sqlite3.DatabaseError as exc:
                    raise _storage_unavailable(exc) from exc
                version, revision = snapshot.execute('SELECT version,catalog_revision FROM workflow_state WHERE singleton=1').fetchone()
                info, owner_name = ctx.info, ctx.owner['owner_username']
            # All matching and initial legacy duplicate preparation uses this
            # consistent detached snapshot, with no task lock or live write lock.
            existing = [Article.from_dict(r) for r in store.active_rows(snapshot)]
            incoming = [article for f in files for article in f['articles']]
            self.stabilize(existing, incoming)
            # 再导入时只比新进的：库里的文献行还是上次记的时候那些，就把记着的「哪些标题相似」拿出来；
            # 对不上（第一次导入、被改过、上次没记成）known 是 None，照旧全量比。
            known = (import_title_pairs.remembered(snapshot, existing)
                     if shared is not None and runtime_switches.IMPORT_DEDUP_NEW_ONLY else None)
            bid = uuid.uuid4().hex
            import_sources.prepare_files(snapshot, files)
            # The original bytes commit first. Failed/stale jobs remain explicitly
            # failed/prepared in history; no active rows exist before this succeeds.
            history_path = self.history_path(info)
            reused = reuse_history if _history_row_exists(history_path, reuse_history, task_id, owner_name) else None
            hid = reused or import_history.save_import(history_path, task_id=task_id, screener=owner_name,
                import_type='batch' if batch else 'single', stats={'batch_id': bid, 'staged': True, 'status': 'preparing', 'screening_ready': False},
                files=[(f['name'], f['raw_path']) for f in files])
            self.folder.history_saved(hid)
            committed = False
            try:
                # 从这里到写库之前只算在内存里的那一份快照上，不碰任务目录：后台导入
                # 在这一段放开任务目录（删除任务可以在这几分钟里进行，写库前它会发现）。
                self.folder.release(task_id)
                self.progress(job_id, task_id, user['user_id'], 'fuzzy', 10)
                plan = store.prepare(snapshot, files, batch_id=bid, history_id=hid, owner_id=user['user_id'],
                    import_type='batch' if batch else 'single', protected=protected, title_groups=self.title_groups,
                    progress_callback=lambda stage, done, total: self.fuzzy_progress(job_id, task_id, user['user_id'], stage, done, total),
                    search_run_id=search_run_id, hold_for_replacement=hold_for_replacement,
                    compared=shared, known=known)
                # r10-U2（批准单 §六 F56 缓解半步）：95% 之后原本三次全库
                # find_duplicates 与写库事务之间没有任何进度打点，前端长期停在
                # 95% 且文案仍讲上一步。这里把三次匹配按 95→97 细分打点：
                # 打点只在**百分比变化**时落盘（同一百分比不重复写），且只在本
                # 线程内同步调用（无新增线程/无锁）——长任务路径不被高频写文件
                # 反噬。写库事务本身仍是一个打点（97），不细化事务内部。
                legacy_progress = self._legacy_progress(job_id, task_id, user['user_id'])
                legacy = self.legacy_plan(snapshot, bid, existing, incoming, batch, plan['new_record_ids'],
                                          progress_callback=legacy_progress, compared=shared, known=known) if not protected else None
                # 比对都做完了：共用的一份比较不再需要，写库之前就放掉它攥着的那些文献对象，不然写库
                # 那一段要带着它们做垃圾回收。只有写库之后还要用它记「库里文献行之间哪些标题相似」
                # （会写文献行的时候）才留到那一步。
                if not (shared is not None and runtime_switches.IMPORT_DEDUP_NEW_ONLY
                        and not protected and not hold_for_replacement):
                    shared = None
                self.progress(job_id, task_id, user['user_id'], 'save', 97)
                # 写库这一段又占上任务目录；删除任务已经在进行的话后台导入到这里就停。
                self.folder.hold(task_id)
                with self.workflow.write_guard(task_id, user, 'screen', expected_version=version) as fresh:
                    current = workflow.settings(fresh.owner_db)
                    if current['catalog_revision'] != revision:
                        raise HTTPException(409, {'code': 'import_catalogue_changed', 'version': current['version'],
                            'workflow_settings': self.workflow.settings(fresh), 'message': 'Catalogue changed during matching; retry the import.'})
                    with closing(workflow.connect(fresh.owner_db)) as conn, conn:
                        conn.execute('BEGIN IMMEDIATE')
                        try:  # S1 站⑫（原 186 行）：has_research 提交事务入口（§2.2 L222 定性点名 process:146/186）
                            protected = store.has_research(fresh.info.dir, conn) or protected
                        except sqlite3.DatabaseError as exc:
                            raise _storage_unavailable(exc) from exc
                        self.copy_prepared(snapshot, conn, bid, plan['new_record_ids'])
                        conn.execute('UPDATE workflow_import_batches SET protected=? WHERE id=?', (int(protected), bid))
                        activation = {'activated_new': 0, 'activated_source_records': 0}
                        if not protected and not hold_for_replacement:
                            # hold_for_replacement（契约 §2 replace 前置）：暂存批
                            # 只解析/比对，不激活；普通激活接口也拒绝（见
                            # review_imports.activate）。
                            activation = self.initial_save(conn, fresh.owner_db, bid, legacy)
                        store.refresh_statuses(conn)
                        # T1-G / D1-82 §4.3 收口点①：导入结束（含激活）后，在同一
                        # 事务里按最终文章值为本批来源行刷新字段来源。
                        review_field_prov.refresh_for_batch(conn, bid)
                        # sec29b（W2 写闸热路径一·导入提交）：条件推进。复用
                        # review_workflow_api.WorkflowRuntime.bump_version——
                        # self.workflow 即 app.state.review_workflow 同一实例，
                        # 无需跨模块 import。write_guard(expected_version=version)
                        # 的前置比对只做快失败；快照读版本与提交 UPDATE 之间的
                        # 跨进程推进窗口由 AND version=? 原子兜底：rowcount=0 →
                        # 409 workflow_version_conflict，随 with conn 回滚本事务
                        # 全部导入写入（与已修 settings PUT 同语义）。
                        self.workflow.bump_version(conn, expected_version=version, ctx=fresh)
                        result = self.compat_result(conn, bid, files, batch, legacy if not protected else None, plan, activation)
                        result['import_id'] = hid
                        result['policy_version'] = conn.execute('SELECT version FROM workflow_state WHERE singleton=1').fetchone()[0]
                        if shared is not None and not protected:
                            # 和写库同一个事务：记下库里文献行之间哪些标题相似，下一次导入只比新进的。
                            import_title_pairs.keep(conn, shared, existing, incoming)
                        if reused:
                            result['rechecked'] = dict(RECHECKED)
                    shared = None
                    committed = True
                    self.workflow.notify(fresh, 'import-staged' if result['staged'] else 'import-activated')
                # T1-F 小整改/D1-72：回执进度与 /progress 同口径（读失败
                # 不回滚已提交的导入——按旧口径快照 + archive_state_unknown）。
                result['progress'], _arch_unknown = _receipt_progress(fresh.owner_db)
                if _arch_unknown:
                    result['archive_state_unknown'] = True
                # A history refresh is a derived summary. Readers also hydrate
                # authoritative status by batch_id, covering a crash here.
                try:
                    import_history.update_import_stats(self.history_path(info), hid, result)
                except Exception:
                    logger.exception('Unable to refresh import history summary for %s', hid)
                try:
                    self.touch(info)
                except Exception:
                    logger.exception('Unable to update task timestamp after committed import %s', bid)
                return result
            except Exception as exc:
                # 任务目录正在被删除（或者已经不在了）就不去改导入历史：那会把目录重新建出来。
                # 第一遍被拒、跟着要重算的那一下也不写：这一行还写着「准备中」，等重算那一遍落定。
                if (not committed and self.folder.available(task_id)
                        and not (leave_row_open and _moved_on(exc))):
                    failed = {'batch_id': bid, 'staged': True, 'status': 'failed', 'screening_ready': False, 'error': str(exc)}
                    if reused:
                        failed['rechecked'] = dict(RECHECKED)
                    try:
                        import_history.update_import_stats(self.history_path(info), hid, failed)
                    except Exception:
                        logger.exception('Unable to record failed import %s', hid)
                raise
        finally:
            snapshot.close()
            titles.close()

    @staticmethod
    def copy_prepared(snapshot, conn, bid, new_ids):
        # 表名只来自本函数内的固定枚举：每个分支各写一条字面量 SELECT/INSERT，
        # INSERT 的占位符个数等于该表当前 workflow schema 的列数；行值仍走参数绑定。
        def copy(table, params):
            if table == 'workflow_sources':
                rows = snapshot.execute('SELECT * FROM workflow_sources WHERE 1=1', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_sources VALUES(?,?,?,?,?)', tuple(row))
            elif table == 'workflow_source_details':
                rows = snapshot.execute('SELECT * FROM workflow_source_details WHERE 1=1', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_source_details VALUES(?,?,?,?,?,?,?)', tuple(row))
            elif table == 'workflow_import_batches':
                rows = snapshot.execute('SELECT * FROM workflow_import_batches WHERE id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_import_batches VALUES(?,?,?,?,?,?,?)', tuple(row))
            elif table == 'workflow_import_files':
                rows = snapshot.execute('SELECT * FROM workflow_import_files WHERE batch_id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_import_files VALUES(?,?,?,?,?)', tuple(row))
            elif table == 'workflow_source_records':
                rows = snapshot.execute('SELECT * FROM workflow_source_records WHERE id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_source_records '
                                 'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)', tuple(row))
            elif table == 'workflow_import_metadata':
                rows = snapshot.execute('SELECT * FROM workflow_import_metadata WHERE record_id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_import_metadata VALUES(?,?,?,?,?,?,?,?)', tuple(row))
            elif table == 'workflow_import_members':
                rows = snapshot.execute('SELECT * FROM workflow_import_members WHERE batch_id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_import_members VALUES(?,?,?)', tuple(row))
            elif table == 'workflow_import_candidates':
                # IRL-1 v11 追加 match_reason_codes/conflict_fields/match_policy_version
                # 三列（ALTER TABLE 追加在末尾），位置顺序与 SELECT * 一致。
                rows = snapshot.execute('SELECT * FROM workflow_import_candidates WHERE id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_import_candidates '
                                 'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', tuple(row))
            elif table == 'workflow_import_candidate_members':
                rows = snapshot.execute('SELECT * FROM workflow_import_candidate_members WHERE candidate_id=?', params).fetchall()
                for row in rows:
                    conn.execute('INSERT OR IGNORE INTO workflow_import_candidate_members VALUES(?,?,?)', tuple(row))
            else:
                raise ValueError('unknown import table')
        copy('workflow_sources', ())
        copy('workflow_source_details', ())
        copy('workflow_import_batches', (bid,))
        copy('workflow_import_files', (bid,))
        # New rows appear in parse order; target records always precede links.
        for rid in new_ids:
            copy('workflow_source_records', (rid,))
            copy('workflow_import_metadata', (rid,))
        copy('workflow_import_members', (bid,))
        for row in snapshot.execute('''SELECT DISTINCT c.id FROM workflow_import_candidates c
                JOIN workflow_import_candidate_members cm ON cm.candidate_id=c.id
                JOIN workflow_import_members m ON m.record_id=cm.ref_id AND cm.ref_type='record' WHERE m.batch_id=?''', (bid,)):
            copy('workflow_import_candidates', (row[0],))
            copy('workflow_import_candidate_members', (row[0],))
        # IRL-1（迁移 10/11）：occurrence 与身份事件也在快照里算好，随本批
        # 一起落库；事件 id 是 AUTOINCREMENT，按列名复制（不复制 id）。
        # 逐 new_id 取行：无 IN(?) 动态占位符，SQL 文本恒为常量。
        for row in snapshot.execute('SELECT * FROM workflow_import_batch_meta WHERE batch_id=?', (bid,)).fetchall():
            conn.execute('''INSERT OR IGNORE INTO workflow_import_batch_meta
                (batch_id,search_run_id,hold_for_replacement,parse_failed_count,created_at)
                VALUES(?,?,?,?,?)''', (row['batch_id'], row['search_run_id'],
                                       row['hold_for_replacement'], row['parse_failed_count'],
                                       row['created_at']))
        for row in snapshot.execute('SELECT * FROM workflow_import_file_meta WHERE batch_id=?', (bid,)).fetchall():
            conn.execute('''INSERT OR IGNORE INTO workflow_import_file_meta
                (batch_id,file_index,file_id,search_run_id,archive_state,created_at)
                VALUES(?,?,?,?,?,?)''', (row['batch_id'], row['file_index'], row['file_id'],
                                         row['search_run_id'], row['archive_state'], row['created_at']))
        # 本批 occurrence 一律落库（含重导复用既有 record 的行），事件按
        # batch_id 收域——同一 record 在后续批次有独立 occurrence。
        for row in snapshot.execute('SELECT * FROM workflow_import_occurrences WHERE batch_id=?',
                                    (bid,)).fetchall():
            conn.execute('''INSERT OR IGNORE INTO workflow_import_occurrences
                (occurrence_id,batch_id,file_index,record_id,row_index,source_id,search_run_id,
                 disposition,disposition_reason,legacy_outcome,provenance_status,disposition_at,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (row['occurrence_id'], row['batch_id'], row['file_index'], row['record_id'],
                 row['row_index'], row['source_id'], row['search_run_id'], row['disposition'],
                 row['disposition_reason'], row['legacy_outcome'], row['provenance_status'],
                 row['disposition_at'], row['created_at']))
        for row in snapshot.execute('SELECT * FROM workflow_import_identity_events WHERE batch_id=?',
                                    (bid,)).fetchall():
            conn.execute('''INSERT INTO workflow_import_identity_events
                (occurrence_id,batch_id,record_id,action,identity_token,peer_record_id,
                 reason_codes,conflict_fields,policy_version,actor_id,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                (row['occurrence_id'], row['batch_id'], row['record_id'], row['action'],
                 row['identity_token'], row['peer_record_id'], row['reason_codes'],
                 row['conflict_fields'], row['policy_version'], row['actor_id'],
                 row['created_at']))

    def _legacy_progress(self, job_id, task_id, user_id):
        """F56：三次 legacy 匹配的 95→97 细分打点。

        返回**按调用槽位**取回调的工厂：legacy_plan 的三次 find_duplicates 各取
        一个槽（0/1/2），槽内按 done/total 再细分。若三个槽共用一个回调，三次
        调用的起止比例都落在同一格，整段 95→97 只会打出一个 96——细分形同虚设
        （该实现曾如此，故这里改成显式槽位）。按百分比去重，同一百分比不重复
        落盘，长任务不被高频写文件反噬；区间硬限 95–97，不与 save 阶段的 97
        主打点冲突。
        """
        seen = {'percent': 94}
        def slot(index, slots=3):
            def report(stage, done, total):
                ratio = 1.0 if not total else min(1.0, max(0.0, done / total))
                percent = 95 + int(2 * (index + ratio) / slots)
                percent = max(95, min(97, percent))
                # 只前进：进度条一旦到 96 不得被后续槽位的低值改写回 95（去重
                # 按「严格递增」而非「与上一次不同」——后者会把 97 回写成 96）。
                if percent <= seen['percent']:
                    return
                seen['percent'] = percent
                self.progress(job_id, task_id, user_id, 'save', percent)
            return report
        return slot

    def legacy_plan(self, conn, bid, existing, incoming, batch, new_record_ids, progress_callback=None,
                    compared=None, known=None):
        """``compared``：一次导入里共用的那份两两比较（开关开着时传进来）。传了的话
        「活动文献 + 本批」这一次模糊查重只补比新进的部分，结果和各次各算各的相同。
        ``known``：上一次导入记下的库里文献行之间哪些标题相似，传了的话这一次连已有的之间也不重比。"""
        new_ids = set(new_record_ids)
        batch_rows = conn.execute('''SELECT r.* FROM workflow_import_members m
            JOIN workflow_source_records r ON r.id=m.record_id
            WHERE m.batch_id=? ORDER BY m.file_index,r.row_index''', (bid,)).fetchall()
        if len(batch_rows) != len(incoming):
            raise ValueError('Import source membership no longer matches the parsed records.')
        # Newly created, self-contained title/fuzzy candidates retain the legacy
        # initial review flow. Older staged candidates and identity conflicts
        # must keep their records outside the active catalogue.
        transferable = {}
        for candidate in store.candidate_rows(conn, bid, include_members=False):
            if candidate['kind'] == 'identity_conflict' or candidate['status'] != 'pending':
                continue
            members = {r[0] for r in conn.execute('''SELECT ref_id FROM workflow_import_candidate_members
                WHERE candidate_id=? AND ref_type='record' ''', (candidate['id'],))}
            if members and members <= new_ids:
                transferable[candidate['id']] = members
        # A title group touching an identity-blocked member must stay staged as
        # a whole. Removing it from the transferable set can block another group,
        # so propagate until all remaining legacy groups are self-contained.
        while True:
            ignored = set(transferable)
            excluded = {cid for cid, members in transferable.items()
                        if any(store.dependency_blocked(conn, rid, ignored_candidates=ignored)
                               for rid in members)}
            if not excluded:
                break
            for cid in excluded:
                del transferable[cid]
        eligible_ids = set()
        for row in batch_rows:
            if row['id'] not in new_ids:
                continue
            if store.dependency_blocked(conn, row['id'], ignored_candidates=set(transferable)):
                continue
            key, root = store.record_target(conn, row['id'])
            # A prior batch's reviewed but still unactivated root retains its
            # identity and explicit activation boundary; don't create an alias.
            if key is None and root not in new_ids:
                continue
            eligible_ids.add(row['id'])
        batch_identity = None
        if compared is not None:
            # 本批每条记录对应的身份：已经激活的按它并进去的那条活动行，否则按这条暂存记录。
            batch_identity = {id(article): (('active', row['canonical_key'])
                                            if row['state'] == 'active' and row['canonical_key'] else ('record', row['id']))
                              for row, article in zip(batch_rows, incoming)}
        existing_keys = {a.zotero_key for a in existing}
        incoming = [article for row, article in zip(batch_rows, incoming)
                    if row['id'] in eligible_ids or
                    (row['state'] == 'active' and article.zotero_key in existing_keys)]
        # F56：三次匹配各占一个进度槽（0/1/2），槽内再按 done/total 细分 95→97。
        (kept, within) = find_duplicates(incoming, include_fuzzy=False,
            progress_callback=progress_callback(0) if progress_callback else None)
        selected = kept if batch else incoming
        exact, report = find_duplicates(existing + selected, include_fuzzy=False,
            progress_callback=progress_callback(1) if progress_callback else None)
        if compared is not None:
            # 被标成重复的活动行前一次没参加，单独成一组。本批记录按各自的暂存记录登记：
            # 和前一次比过的是同一个位置，这一次不用再比（题名或作者对不上的才另算）。
            shadow = {row[0] for row in conn.execute('SELECT zotero_key FROM articles WHERE is_duplicate_of IS NOT NULL')}
            compared.register([a for a in existing if a.zotero_key in shadow], 'shadow')
            compared.register(existing, 'active')
            if known is not None:
                # 库里已有的文献行之间早就比过（被标成重复的也一样）：这一次只比本批的。
                known.seed(compared, existing)
            compared.register(selected, 'batch',
                              keys=[batch_identity.get(id(article), ('object', id(article))) for article in selected])
        _, fuzzy = find_duplicates(existing + selected, compared=compared,
            progress_callback=progress_callback(2) if progress_callback else None)
        existing_keys = {a.zotero_key for a in existing}
        groups = self.title_groups(exact, {a.zotero_key for a in selected} - existing_keys, fuzzy.fuzzy_pairs)
        _, previous = find_duplicates(existing, include_fuzzy=False)
        incoming_keys = {item.zotero_key for item in incoming}
        all_title_groups = [g for g in find_title_candidate_groups(existing + incoming)
                            if len(g) > 1 and any(a.zotero_key in incoming_keys for a in g)]
        return {'articles': selected, 'pairs': report.exact_pairs, 'groups': groups, 'all_title_groups': all_title_groups,
                'eligible_record_ids': eligible_ids, 'transfer_candidate_ids': set(transferable),
                'within': within, 'report': report, 'previous': previous,
                'fuzzy': fuzzy, 'existing_keys': existing_keys, 'incoming': incoming}

    @staticmethod
    def initial_save(conn, db, bid, legacy):
        # The owner transaction repeats the full dependency check before any
        # active insert. Only this batch's eligible legacy title groups may be
        # transferred; unresolved staged dependencies are never bypassed.
        ignored = legacy['transfer_candidate_ids']
        for rid in legacy['eligible_record_ids']:
            if store.dependency_blocked(conn, rid, ignored_candidates=ignored):
                raise ValueError('A staged import dependency still requires review; retry after reviewing it.')
        canonical_before = conn.execute('SELECT COUNT(*) FROM articles WHERE is_duplicate_of IS NULL').fetchone()[0]
        summary = db_mod.upsert_articles(db, legacy['articles'], legacy['pairs'], legacy['groups'], conn=conn, preserve_existing=True)
        linked = 0
        for row in conn.execute('''SELECT DISTINCT r.* FROM workflow_source_records r JOIN workflow_import_members m ON m.record_id=r.id
                WHERE m.batch_id=? AND r.state='staged' ORDER BY r.created_at,m.file_index,r.row_index''', (bid,)).fetchall():
            if row['id'] not in legacy['eligible_record_ids']:
                continue
            # Resolve the reviewed root before considering any physical key.
            # An incoming alias must never replace its staged canonical identity.
            key, root = store.record_target(conn, row['id'])
            if key is None:
                root_row = conn.execute('SELECT incoming_key FROM workflow_source_records WHERE id=?', (root,)).fetchone()
                if root_row and conn.execute('SELECT 1 FROM articles WHERE zotero_key=?', (root_row[0],)).fetchone():
                    key = store.canonical(conn, root_row[0])
            if key is None:
                continue
            key = store.canonical(conn, key)
            conn.execute('UPDATE workflow_source_records SET canonical_key=? WHERE id=?', (key, row['id']))
            store.proposal(conn, row['id'], key)
            proposal = conn.execute('SELECT action FROM workflow_import_metadata WHERE record_id=?', (row['id'],)).fetchone()
            if proposal and proposal[0] is None:
                continue
            workflow.associate_sources(db, [key], [row['source_id']], conn=conn)
            conn.execute("UPDATE workflow_source_records SET state='active' WHERE id=?", (row['id'],))
            store.blank_activated_copies(conn, [row['id']])
            linked += 1
        # Delete only the self-contained new candidates transferred to legacy
        # title review. Older/blocked groups keep every member and decision.
        for cid in legacy['transfer_candidate_ids']:
            conn.execute('DELETE FROM workflow_import_candidate_members WHERE candidate_id=?', (cid,))
            conn.execute('DELETE FROM workflow_import_candidates WHERE id=?', (cid,))
        workflow.bump_catalog_revision(db, conn=conn)
        canonical_after = conn.execute('SELECT COUNT(*) FROM articles WHERE is_duplicate_of IS NULL').fetchone()[0]
        return {'activated_new': canonical_after - canonical_before, 'activated_source_records': linked,
                'n_imported': summary.n_imported, 'n_duplicates': summary.n_duplicates,
                'n_new': summary.n_new, 'n_existing': summary.n_existing}

    @staticmethod
    def compat_result(conn, bid, files, batch, legacy, plan, activation):
        summary = store.batch_summary(conn, bid)
        summary['source_files'] = summary.pop('files')
        parsed = sum(len(f['articles']) for f in files)
        rows = conn.execute('''SELECT DISTINCT r.* FROM workflow_source_records r JOIN workflow_import_members m ON m.record_id=r.id WHERE m.batch_id=?''', (bid,)).fetchall()
        exact_rows = [r for r in rows if r['outcome'] in ('exact_doi','exact_key','exact_staged','metadata')]
        n_new = activation.get('n_new', activation['activated_new'])
        existing_count = activation.get('n_existing', sum(r['canonical_key'] is not None for r in rows))
        title_pending = conn.execute("SELECT COUNT(*) FROM title_duplicate_reviews WHERE status IN ('pending','undecided')").fetchone()[0]
        title_pending_records = conn.execute("SELECT COUNT(DISTINCT m.zotero_key) FROM title_duplicate_members m JOIN title_duplicate_reviews r ON r.review_id=m.review_id WHERE r.status IN ('pending','undecided') AND m.imported_in_batch=1").fetchone()[0]
        groups = legacy['groups'] if legacy else []
        result = {**summary, **activation,
            'exact_match_hits': len(exact_rows), 'exact_duplicate_groups': len({r['canonical_key'] or r['target_record_id'] for r in exact_rows}),
            'exact_duplicate_excess': max(0, parsed - summary['canonical_unique']),
            'fuzzy_candidate_excess': plan['fuzzy_candidate_excess'],
            'duplicates_against_db': sum(r['canonical_key'] is not None and r['outcome'] != 'new' for r in rows),
            'title_candidate_groups_including_exact': len(groups) if legacy else summary['candidate_groups'],
            'title_candidate_excess_including_exact': sum(len(g['members']) - 1 for g in groups),
            'title_review_groups': len(groups) if legacy else summary['candidate_groups'],
            'title_review_pending': title_pending,
            'title_review_pending_records': title_pending_records,
            'title_review_excess': sum(len(g['members']) - 1 for g in groups),
            'note': plan['note'], 'screening_ready': not summary['staged'] and title_pending == 0
            and summary['pending_candidate_groups'] == 0}
        # 契约 §1：上传摘要必须区分「确认合并／待确认／已激活／仍在暂存／
        # 无法解析」。计数全部按本批 occurrence 口径给出；解析失败数未知时
        # 为 null（绝不伪零）。
        counts = summary.get('disposition_counts') or {}
        result['identity_summary'] = {
            'confirmed_duplicate_count': counts.get('confirmed_duplicate', 0),
            'awaiting_identity_review_count': counts.get('awaiting_identity_review', 0),
            'activated_count': counts.get('active', 0),
            'staged_count': counts.get('staged', 0),
            'parse_failed_count': summary.get('parse_failed_count'),
        }
        # 旧字段 `n_duplicates` 保持兼容（02 契约 §1、旧版导入历史页读它）。
        # 受保护（researched）路径不跑 `initial_save`，`activation` 里根本没有
        # `n_duplicates`，旧字段只能落缺省 0——但本批 occurrence 的处置投影仍是
        # 权威事实。这里仅在受保护路径（`legacy is None`）按
        # `disposition_counts.confirmed_duplicate` 派生同一个旧字段，使两条路径
        # 的语义一致；旧（非保护）路径的计数保持原样，不做任何改写。
        # 待核（awaiting_identity_review）不计入重复。
        protected_path = legacy is None
        confirmed_duplicates = int(counts.get('confirmed_duplicate', 0) or 0)
        if legacy:
            metric_report = legacy['within'] if batch else legacy['report']
            incoming_keys = {a.zotero_key for a in legacy['incoming']}
            hits = [pair for pair in metric_report.exact_pairs if batch or pair.dup_key in incoming_keys]
            previous_excess = 0 if batch else legacy['previous'].total - legacy['previous'].unique
            # U1-P12：exact_match_hits 按记录去重（distinct dup_key），与
            # 行口径（:327 exact_rows）及 total-unique 口径一致，不再按
            # 事件计数翻倍。
            result.update(exact_match_hits=len({pair.dup_key for pair in hits}), exact_duplicate_groups=len({pair.kept_key for pair in hits}),
                          exact_duplicate_excess=max(0, metric_report.total-metric_report.unique-previous_excess),
                          fuzzy_candidate_excess=sum(pair.dup_key in incoming_keys for pair in legacy['fuzzy'].fuzzy_pairs),
                          title_candidate_groups_including_exact=len(legacy['all_title_groups']),
                          title_candidate_excess_including_exact=sum(len(group)-1 for group in legacy['all_title_groups']))
        if batch:
            within = legacy['within'] if legacy else None
            cross = []
            within_counts = {i: 0 for i in range(len(files))}
            # 跨文件重复的标题走统一入口，一次批量取（列空串时按文献行现建）。
            cross_copies = store.record_copies(conn, [r['id'] for r in exact_rows if r['target_record_id']])
            for row in exact_rows:
                if row['target_record_id']:
                    target = conn.execute('SELECT filename FROM workflow_source_records WHERE id=?', (row['target_record_id'],)).fetchone()
                    if target and target[0] != row['filename']:
                        cross.append({'kept_from': target[0], 'dup_from': row['filename'], 'method': 'exact',
                                      'title': cross_copies[row['id']]['article_json'].get('title','')})
                    elif target:
                        index = next((i for i,f in enumerate(files) if f['name']==row['filename']), 0)
                        within_counts[index] += 1
            result.update(files=[{'name': f['name'], 'parsed': len(f['articles']), 'duplicates_within': within_counts[i],
                                  'source_id': f['source_id'], 'sha256': f['digest']} for i,f in enumerate(files)],
                          total_parsed=parsed, cross_file_duplicates=cross,
                          exact_duplicates=(within.total-within.unique if within
                                            else max(0,parsed-summary['canonical_unique'])),
                          unique_after_dedup=within.unique if within else summary['canonical_unique'],
                          imported=activation.get('n_imported',0), new=n_new, existing=existing_count)
            if protected_path:
                # 受保护路径：旧字段从 occurrence 处置派生（同族字段一并如实）。
                result['n_duplicates'] = confirmed_duplicates
                result['exact_duplicates'] = max(int(result.get('exact_duplicates') or 0),
                                                 confirmed_duplicates)
        else:
            result.update(n_parsed=parsed, n_imported=activation.get('n_imported',0),
                          n_duplicates=(confirmed_duplicates if protected_path
                                        else activation.get('n_duplicates', 0)),
                          n_new=n_new, n_existing=existing_count,
                          unique_after_exact_dedup=max(0, parsed-result['exact_duplicate_excess']) if legacy else summary['canonical_unique'])
            if protected_path:
                result['exact_duplicates'] = confirmed_duplicates
        return result


def register_review_import_routes(app, require_user, **dependencies):
    runtime = ImportRuntime(app, **dependencies)
    app.state.review_imports = runtime

    def read_context(task_id, user):
        ctx = runtime.workflow.context(task_id, user)
        if ctx.owner is None:
            raise HTTPException(403, 'Import provenance requires verified task ownership.')
        with runtime.workflow.lock(ctx.info.task_id):
            # S1 站④（§2.1 表 row4，原 497/498 两裸调用同包一捕；5 个读/写
            # 端点直接调 read_context，store.migrate 与 review_undo.migrate 的
            # 函数体站点亦已同抛标记子类）。
            try:
                store.migrate(ctx.owner_db)
                review_undo.migrate(ctx.owner_db)
            except sqlite3.DatabaseError as exc:
                raise _storage_unavailable(exc) from exc
        return ctx

    def translate(exc):
        if isinstance(exc, KeyError):
            raise HTTPException(404, str(exc)) from exc
        # 合并/元数据的结构化错误：只新增 message_key 载荷，旧错误仍为纯文本 409。
        if isinstance(exc, store.MergeError):
            raise HTTPException(exc.status, {'error_code': exc.message_key.replace('.', '_'),
                                             'message_key': exc.message_key,
                                             'params': exc.params,
                                             'detail': str(exc)}) from exc
        raise HTTPException(409, str(exc)) from exc

    @app.get('/api/tasks/{task_id}/import-review-summary')
    def review_summary(task_id: str, user: dict = Depends(require_user)):
        """Distinct task-wide checklist counts; reimports do not double count."""
        ctx = read_context(task_id,user)
        try:  # S1 站⑤（原 516 行）：ro 连接 + 计数查询（坏库首查才爆，整块包）
            with closing(workflow.connect(ctx.owner_db,read_only=True)) as conn:
                source = conn.execute('SELECT COUNT(*) FROM workflow_source_records').fetchone()[0]
                staged = conn.execute("SELECT COUNT(*) FROM workflow_source_records WHERE state='staged'").fetchone()[0]
                metadata = conn.execute('SELECT COUNT(*) FROM workflow_import_metadata WHERE action IS NULL').fetchone()[0]
                candidates = conn.execute("SELECT COUNT(*) FROM workflow_import_candidates WHERE status IN ('pending','undecided')").fetchone()[0]
                return {'source_records':source, 'pending_records':staged,
                        'metadata_review_count':metadata, 'pending_candidate_groups':candidates,
                        'can_manage':ctx.can_manage}
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc

    @app.get('/api/tasks/{task_id}/import-batches')
    def batches(task_id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), user: dict = Depends(require_user)):
        ctx = read_context(task_id, user)
        try:  # S1 站⑥（原 528 行）
            with closing(workflow.connect(ctx.owner_db, read_only=True)) as conn:
                ids = conn.execute('SELECT id FROM workflow_import_batches ORDER BY created_at DESC,id LIMIT ? OFFSET ?', (limit,offset)).fetchall()
                total = conn.execute('SELECT COUNT(*) FROM workflow_import_batches').fetchone()[0]
                return {'batches': [store.batch_summary(conn,r[0]) for r in ids], 'total': total,
                        'next_offset': offset+limit if offset+limit<total else None, 'can_manage':ctx.can_manage}
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc

    @app.get('/api/tasks/{task_id}/import-batches/{batch_id}')
    def detail(task_id: str, batch_id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0,ge=0),
               view: Literal['all','attention','completed'] = Query('all'), user: dict = Depends(require_user)):
        from custom_backend.import_review_presentation import review_projection, present_record
        ctx = read_context(task_id,user)
        try:  # S1 站⑦（原 539 行）：内层 (KeyError,ValueError)→translate 译 404/409 不变
            with closing(workflow.connect(ctx.owner_db,read_only=True)) as conn:
                try:
                    result = store.batch_summary(conn,batch_id)
                    # T1-F 二轮/D1-72：current_screening_total 是当前数字（前端
                    # 渲染「进入筛选（非重复总数）」）——与 /articles、/progress
                    # 同口径排除已归档报告。沿用导入回执同一条属主库归档键读取
                    # 路径；读失败经本端点既有的 sqlite3.DatabaseError 兜底 →
                    # _storage_unavailable 结构化 503（不伪装成未过滤数字）。
                    from coscreen import review_corrections as _corrections
                    _archived = _corrections.archived_report_keys_for(ctx.owner_db)
                    if _archived:
                        result["current_screening_total"] = (
                            _corrections.get_progress_excluding(
                                ctx.owner_db, _archived)["total"])
                except (KeyError, ValueError) as exc:
                    # b15·F4-77：batch_summary 沿 record_target→canonical 解析文章身份，
                    # 文章行缺失或 is_duplicate_of 成环时抛的是 **ValueError**，此前的
                    # `except KeyError` 漏捕，GET 详情整页 500（同一状态的 POST undo
                    # 经 mutate 的 except (ValueError,KeyError) 译成 409）。读路径按写
                    # 路径同一口径收口：KeyError → 404（批次不存在），ValueError →
                    # 409（数据需刷新/库外改写需重做），README 提示由前端展示原文由
                    # translate 统一给出。canonical 解析失败的可用性降级见
                    # import_review_undo.available（F4-82）。
                    translate(exc)
                projection = review_projection(conn, batch_id)
                rows = projection[view]
                result['records'] = [present_record(conn,r,projection['classification'][r['id']]) for r in rows[offset:offset+limit]]
                result['review_counts'] = projection['review_counts']
                result['policy_version'] = conn.execute('SELECT version FROM workflow_state WHERE singleton=1').fetchone()[0]
                result['view'] = view
                result['view_total'] = len(rows)
                result['next_offset'] = offset+limit if offset+limit<len(rows) else None
                result['can_manage'] = ctx.can_manage
                # 契约 §1：详情携带读版本，与 occurrence 游标同源。
                from coscreen import review_identity as identity
                result['context_version'] = identity.context_version(conn)
                result['undo'] = review_undo.available(conn, batch_id, str(user['user_id'])) if ctx.can_manage else {'available': False}
                last_review = conn.execute('SELECT after_json FROM workflow_import_undo ORDER BY id DESC LIMIT 1').fetchone()
                legacy_seq = conn.execute('SELECT COALESCE(MAX(seq),0) FROM title_duplicate_undo').fetchone()[0]
                result['legacy_undo_allowed'] = not last_review or legacy_seq > json.loads(last_review[0]).get('legacy_seq',0)
                return result
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc

    @app.get('/api/tasks/{task_id}/import-batches/{batch_id}/candidates')
    def candidates(task_id: str, batch_id: str, limit: int = Query(50,ge=1,le=200), offset: int = Query(0,ge=0),
                   view: Literal['all','attention','completed'] = Query('all'), user: dict = Depends(require_user)):
        ctx=read_context(task_id,user)
        try:  # S1 站⑧（原 571 行）
            with closing(workflow.connect(ctx.owner_db,read_only=True)) as conn:
                try:
                    store.batch_summary(conn,batch_id)
                except KeyError as exc:
                    translate(exc)
                selected=store.candidate_rows(conn,batch_id,include_members=False)
                if view!='all':
                    selected=[c for c in selected if (c['status'] in ('pending','undecided'))==(view=='attention')]
                total=len(selected)
                from custom_backend.import_review_presentation import present_candidates
                rows=present_candidates(conn,selected[offset:offset+limit],batch_id=batch_id)
                return {'candidates':rows, 'total':total, 'next_offset':offset+limit if offset+limit<total else None}
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc

    def mutate(task_id, batch_id, user, body, operation, reason, undo_kind=None, subject=None):
        with runtime.workflow.write_guard(task_id,user,'screen',expected_version=body.expected_policy_version) as ctx:
            if ctx.info.degraded:
                raise HTTPException(409,'Task is read-only.')
            # S1 站⑨（§2.1 表 row9，原 588/589 两裸 migrate 同包一捕；两函数体
            # 站点亦已同抛标记子类）。
            try:
                store.migrate(ctx.owner_db)
                review_undo.migrate(ctx.owner_db)
            except sqlite3.DatabaseError as exc:
                raise _storage_unavailable(exc) from exc
            try:  # S1 站⑩（原 591 行连接 + 事务体）：DatabaseError → 503 typed，
                  # (ValueError,KeyError)→translate 译 404/409 面保持原样
                with closing(workflow.connect(ctx.owner_db)) as conn, conn:
                    conn.execute('BEGIN IMMEDIATE')
                    store.batch_summary(conn,batch_id)
                    snapshot = review_undo.snapshot(conn, undo_kind, subject) if undo_kind else None
                    before_changes = conn.total_changes
                    extra=operation(conn,ctx) or {}
                    changed = conn.total_changes != before_changes
                    if changed:
                        # sec29b（W2 写闸热路径二·评审 mutate）：条件推进——
                        # 语义同 review_workflow_api.bump_version（settings PUT/
                        # save_source 已修路径），runtime.workflow 即同一
                        # WorkflowRuntime 实例，直接复用其 helper。
                        # expected_policy_version 给定时提交处 AND version=?
                        # 原子复核，rowcount=0 → 409 workflow_version_conflict，
                        # 随 with conn 回滚本事务评审写入；None 缺省走 helper
                        # 的无条件推进分支，保持旧行为（内部流程兼容）。
                        runtime.workflow.bump_version(conn, expected_version=body.expected_policy_version, ctx=ctx)
                    result={**store.batch_summary(conn,batch_id),**extra}
                    result['policy_version']=conn.execute('SELECT version FROM workflow_state WHERE singleton=1').fetchone()[0]
                    if changed and undo_kind:
                        review_undo.remember(conn,batch_id,str(user['user_id']),undo_kind,subject,snapshot,result['policy_version'])
                    if reason == 'import-activated':
                        review_undo.activate(conn, batch_id)
                    from custom_backend.import_review_actions import review_updates
                    if undo_kind:
                        actions = json.loads(subject) if undo_kind == 'bulk' else [{'kind': undo_kind, 'id': subject}]
                        result['review_updates'] = review_updates(conn, batch_id, actions)
                    elif reason == 'import-review-undone':
                        kind, subject_id = extra['kind'], extra['subject_id']
                        actions = json.loads(subject_id) if kind == 'bulk' else [{'kind': kind, 'id': subject_id}]
                        result['review_updates'] = review_updates(conn, batch_id, actions)
                    result['can_manage'] = ctx.can_manage
                    result['undo'] = review_undo.available(conn,batch_id,str(user['user_id']))
                    last_review = conn.execute('SELECT after_json FROM workflow_import_undo ORDER BY id DESC LIMIT 1').fetchone()
                    legacy_seq = conn.execute('SELECT COALESCE(MAX(seq),0) FROM title_duplicate_undo').fetchone()[0]
                    result['legacy_undo_allowed'] = not last_review or legacy_seq > json.loads(last_review[0]).get('legacy_seq',0)
            except sqlite3.DatabaseError as exc:
                # S1 站⑩续：事务体内裸 DatabaseError（含 coscreen 标记子类）→
                # typed 503（with conn 回滚语义不变）；不得并入下方
                # (ValueError,KeyError)→translate（那会降成 409）。
                raise _storage_unavailable(exc) from exc
            except (ValueError,KeyError) as exc:
                translate(exc)
            if changed:
                runtime.workflow.notify(ctx,reason)
            return result

    @app.post('/api/tasks/{task_id}/import-batches/{batch_id}/candidates/{review_id}')
    def decide(task_id: str, batch_id: str, review_id: str, body: CandidateBody, user: dict=Depends(require_user)):
        return mutate(task_id,batch_id,user,body,lambda conn,ctx:store.decide_candidate(conn,batch_id,review_id,body.status,
            str(user['user_id']),body.keeper_key,body.keeper_record_id,
            conflict_picks=body.conflict_picks, ai_suggestion_id=body.ai_suggestion_id,
            basis=body.basis),'import-candidate-reviewed','candidate',review_id)

    @app.post('/api/tasks/{task_id}/import-batches/{batch_id}/metadata/{record_id}')
    def metadata(task_id: str,batch_id: str,record_id: str,body: MetadataBody,user: dict=Depends(require_user)):
        return mutate(task_id,batch_id,user,body,lambda conn,ctx:store.decide_metadata(conn,batch_id,record_id,body.action,
            str(user['user_id']), picks=body.picks),'import-metadata-reviewed','metadata',record_id)

    @app.post('/api/tasks/{task_id}/import-batches/{batch_id}/undo')
    def undo(task_id: str,batch_id: str,body: VersionBody,user: dict=Depends(require_user)):
        return mutate(task_id,batch_id,user,body,lambda conn,ctx:review_undo.restore(conn,batch_id,str(user['user_id'])),'import-review-undone')

    @app.post('/api/tasks/{task_id}/import-batches/{batch_id}/bulk-review')
    def bulk_review(task_id: str,batch_id: str,body: BulkBody,user: dict=Depends(require_user)):
        from custom_backend.import_review_actions import apply_bulk, bulk_subject
        is_preview = any(a.ai_preview_digest is not None or
                         (runtime_switches.IMPORT_AI_BATCH_REVIEW and a.ai_suggestion_id is not None)
                         for a in body.actions)
        if is_preview:
            from custom_backend.import_ai_batch import apply_review_batch
            actions = [a.model_dump() for a in body.actions]
            return mutate(task_id, batch_id, user, body,
                          lambda conn, ctx: apply_review_batch(
                              conn, ctx, batch_id, actions, user, body.expected_policy_version,
                              app.state.import_ai_review_profile),
                          'import-bulk-reviewed', 'bulk', bulk_subject(actions))
        actions = [a.model_dump(exclude={'ai_preview_digest'}) for a in body.actions]
        return mutate(task_id,batch_id,user,body,lambda conn,ctx:apply_bulk(conn,batch_id,actions,str(user['user_id'])),
                      'import-bulk-reviewed','bulk',bulk_subject(actions))

    @app.post('/api/tasks/{task_id}/import-batches/{batch_id}/activate')
    def activate(task_id: str,batch_id: str,body: VersionBody,user: dict=Depends(require_user)):
        return mutate(task_id,batch_id,user,body,lambda conn,ctx:store.activate(conn,ctx.owner_db,batch_id),'import-activated')

    @app.get('/api/tasks/{task_id}/import-batches/{batch_id}/export')
    def export(task_id: str,batch_id: str,user: dict=Depends(require_user)):
        ctx=read_context(task_id,user)
        try:  # S1 站⑪（原 662 行）：ro 连接 + 导出行查询整块包
            with closing(workflow.connect(ctx.owner_db,read_only=True)) as conn:
                try:
                    store.batch_summary(conn,batch_id)
                except KeyError as exc:
                    translate(exc)
                rows=conn.execute('''SELECT m.file_index,r.*,COALESCE(f.filename,r.filename) AS batch_filename
                    FROM workflow_import_members m JOIN workflow_source_records r ON r.id=m.record_id
                    LEFT JOIN workflow_import_files f ON f.batch_id=m.batch_id AND f.file_index=m.file_index
                    WHERE m.batch_id=? ORDER BY m.file_index,r.row_index''',(batch_id,)).fetchall()
                output=io.StringIO(newline='')
                fields=['batch_id','file_index','record_id','source_id','filename','digest','row_index','incoming_key','staged_key',
                        'canonical_key','target_record_id','outcome','state','candidate_statuses','metadata_action','original_json']
                writer=csv.DictWriter(output,fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    # 列里有内容时原样用列里的文本（导出逐字节不变）；空串时按
                    # 文献行现建、再按导入写列所用的同一序列化函数写成文本。
                    # 两列都补齐后交给 public_record，读路径不再直接 json.loads 列。
                    row=dict(row)
                    if not row['article_json']:
                        row['article_json']=store.dumps(store.working_copy(conn,row['id']))
                    if not row['original_json']:
                        row['original_json']=store.dumps(store.original_copy(conn,row['id']))
                    public=store.public_record(conn,row)
                    data={field:row[field] for field in fields if field in row.keys()}
                    data.update(batch_id=batch_id,record_id=row['id'],filename=row['batch_filename'],
                                candidate_statuses=store.dumps(public['candidate_statuses']),
                                metadata_action=public['metadata']['action'] if public['metadata'] else '')
                    # Prevent spreadsheet formula execution while preserving exact
                    # originals in the JSON column and archived source bytes.
                    writer.writerow({k:("'"+str(v) if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v) for k,v in data.items()})
        except sqlite3.DatabaseError as exc:
            raise _storage_unavailable(exc) from exc
        return Response('\ufeff'+output.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="import-{batch_id}.csv"'})
