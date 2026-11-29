"""纳入集合（IRL-1 B4b-1 / 裁定 D1-11、D1-72）：稿件、Table 1、证据地图共用的
同一份「纳入报告 / 纳入研究」集合。

**为什么单独成模块**：这三处输出此前各按自己的口径取文献（稿件用全库非重复
题录、Table 1 用编码队列、证据地图用全库非重复题录），同一任务能给出三组
不同的篇数。本模块把「纳入集合」收敛为一个函数：

* ``included_report_ids(db)``：**仓库既有的「全文都纳入」口径**——即
  ``coscreen.coding.coding_queue(db)``（复筛 ``include``；复筛尚无可纳入项时
  按既有回退到初筛纳入并排除已被复筛处置者），再排除当前已确认重复的题录。
  可用属主库作为身份目录，避免成员目录同步之前显示旧的去重状态。
* 已归档报告（``review_correction_report_archive``，D1-72）由**调用方**用
  主线的归档键辅助读出后传入（``exclude`` 参数）：读失败要译成 503
  ``storage_unavailable``，而 HTTP 信封属于端点层，不在本模块。
* ``included_study_ids(db, report_ids)``：只含**至少有一篇未归档纳入报告**的
  研究（研究的全部纳入报告都归档 → 该研究不再是纳入研究；D1-72 与 B4a 的
  ``included_studies.all`` 同口径）。

本模块只读，不建表、不迁移、不写库。
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Iterable

from coscreen import coding as coding_mod
from coscreen import review_workflow as workflow

#: 纳入集合的口径名（报告里与响应里都用这个字符串，便于前端与验收对照）。
INCLUDED_SET_CALIBER = "coding_queue_stage2_include_excluding_archived"
_IDENTITY_QUERY_BATCH_SIZE = 500


def included_report_ids(db: str | Path,
                        exclude: Iterable[str] | None = None, *,
                        identity_db: str | Path | None = None,
                        mode: str | None = None) -> list[str]:
    """纳入报告键（按文献导入顺序），排除 ``exclude`` 里的已归档报告键。

    ``coding_queue`` 的缺省模式即「复筛纳入；复筛尚无可纳入时回退初筛纳入并
    排除已被复筛处置者」；可指定 ``mode='stage1'``。去重状态取 ``identity_db``
    或缺省的筛选库。库缺表/不可读时抛 sqlite 异常，
    由端点层译成 503（不在这里吞成空集）。
    """
    archived = {str(key) for key in (exclude or ())}
    queue = coding_mod.coding_queue(str(db), mode)
    # Decision lists preserve historical decisions even after title review marks
    # an article as duplicate. Current included-only outputs must use the live
    # article identity; frozen-snapshot callers do not use this helper.
    with closing(workflow.connect(identity_db or db, read_only=True)) as conn:
        # Keep all batches on one read snapshot, as with the former single query.
        conn.execute('BEGIN')
        candidates = list(dict.fromkeys(queue))
        active = set()
        # Even an empty queue must check the identity schema and propagate errors.
        if not candidates:
            conn.execute('SELECT zotero_key FROM articles WHERE is_duplicate_of IS NULL AND 0')
        for offset in range(0, len(candidates), _IDENTITY_QUERY_BATCH_SIZE):
            batch = candidates[offset:offset + _IDENTITY_QUERY_BATCH_SIZE]
            placeholders = ','.join('?' for _ in batch)  # Only question marks; keys are bound.
            active.update(row[0] for row in conn.execute(
                f'SELECT zotero_key FROM articles WHERE is_duplicate_of IS NULL '
                f'AND zotero_key IN ({placeholders})', batch))
    return [key for key in queue if key in active and key not in archived]


def included_study_ids(db: str | Path, report_ids: Iterable[str]) -> list[str]:
    """至少有一篇未归档纳入报告的研究键（升序去重）。

    关系来源与 ``coscreen.review_analysis.list_studies`` 同一张表
    （``review_reports``）；报告不在 ``report_ids`` 里的关联不计。
    """
    wanted = {str(key) for key in report_ids}
    if not wanted or not Path(db).is_file():
        return []
    with closing(workflow.connect(db, read_only=True)) as conn:
        if not workflow.has_table(conn, 'review_reports'):
            return []
        rows = conn.execute(
            'SELECT DISTINCT study_id, zotero_key FROM review_reports').fetchall()
    studies = {str(row[0]) for row in rows if str(row[1]) in wanted}
    return sorted(studies)


def included_article_rows(db: str | Path, report_ids: Iterable[str]) -> list[dict]:
    """纳入报告的文献行（``list_articles(include_duplicates=True)`` 的顺序）。

    只为保持稿件历史口径的字段形状（``_manuscript_ref_dict`` 接受 Article
    对象），调用方自行转换。缺库时返回空列表。
    """
    from coscreen import db as db_mod

    wanted = {str(key) for key in report_ids}
    if not wanted:
        return []
    return [article for article in
            db_mod.list_articles(db, include_duplicates=True)
            if article.zotero_key in wanted]


def report_study_map(db: str | Path) -> dict[str, list[str]]:
    """``{report_id: [study_id, …]}``（升序去重），供 Table 1 的研究维度。

    读不到 ``review_reports``（旧库/缺表）→ 空映射（不伪造关联）；真正的读
    障碍（锁忙/坏库）照常上抛，由端点层译成 503。
    """
    if not Path(db).is_file():
        return {}
    with closing(workflow.connect(db, read_only=True)) as conn:
        if not workflow.has_table(conn, 'review_reports'):
            return {}
        rows = conn.execute(
            'SELECT zotero_key, study_id FROM review_reports').fetchall()
    mapping: dict[str, list[str]] = {}
    for report, study in rows:
        mapping.setdefault(str(report), []).append(str(study))
    return {key: sorted(set(values)) for key, values in mapping.items()}
