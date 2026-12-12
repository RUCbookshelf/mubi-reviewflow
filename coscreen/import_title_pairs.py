"""再导入时模糊查重只比「这次新进的 × 库里已有的」。

一次导入里最花时间的是库里已有文献互相比标题（N × N / 2 对），而只要库里的文献行没变，
这些对的结果和上一次一模一样。所以每次导入写库的同一个事务里，把「库里哪些文献行之间
标题相似」记进属主库的 meta 表；下一次导入开头读出来，交给一次导入里共用的那份比较
（:meth:`coscreen.dedup.TitleComparisons.remember`），这一次就只比新进的。

结果和全量重算逐对相同，靠的是这几件事：

- 两条标题像不像只取决于这两条标题。记下来的对按库里的键存，用之前先核对库里的文献行
  还是记的时候那些（键、规范化后的标题、身份 DOI 逐行哈希）。对不上就一个都不用。
- 灌进去的对在共用的那份比较里就是邻接表的一部分：回放、作者门、同组冗余边、上限截断
  还是 find_duplicates 里原来那段代码。
- 记的时候有一行对不到这次导入比过的位置（或者相似对太多），就不记；下一次照旧全量比。
  和写库同一个事务：写到一半中断了，库和这份记录要么都变、要么都没变。
- 这里所有 SQL 都在调用方给的那个连接上执行，读用的是导入开头那份快照。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Sequence

from coscreen import config
from coscreen.dedup import TitleComparisons, _identity_doi, _norm_title
from coscreen.models import Article
from coscreen.review_imports import title_dedup_rows

logger = logging.getLogger(__name__)

#: 属主库 meta 表里记这件事的键。
KEY = "import_title_pairs"

#: 这份记录怎么写的；改了记法就换个数，旧记录自然作废。
SCHEMA = 1

#: 最多记多少对相似对（按库里的键存，一对约占 40 个字符）。真实文献库里相似对很稀
#: （几万条文献通常只有成千上百对），到了这个数说明标题成片同模板，记下来又大又没用，
#: 不如下一次照旧全量比。
MAX_PAIRS = 200_000

# 和 coscreen.db 的 get_meta / set_meta 是同样两条语句，只是走调用方的连接（同一个事务）。
_READ = "SELECT value FROM meta WHERE key = ?"
_WRITE = ("INSERT INTO meta (key, value) VALUES (?, ?) "
          "ON CONFLICT(key) DO UPDATE SET value=excluded.value")


def _fields(item) -> tuple[str, str, str]:
    if isinstance(item, Article):
        return item.zotero_key, item.title, item.doi
    return item["zotero_key"], item["title"], item["doi"]


def rows_digest(items) -> str:
    """库里文献行的指纹：键、规范化后的标题、身份 DOI，按键排序后逐行连起来哈希。

    模糊查重里和「已有文献之间」有关的结果只取决于这三样：是不是候选（身份 DOI 为空、
    规范化标题非空）、两条标题像不像。作者门每次拿文献行上现在的作者现算；一条文献有没有
    被标成重复只决定它参不参加这一遍，不影响像不像。所以指纹一样，记着的对就还准。
    """
    lines = []
    for key, title, doi in sorted(_fields(item) for item in items):
        norm, identity = _norm_title(title), _identity_doi(doi)
        lines.append(f"{len(key)}:{key}{len(norm)}:{norm}{len(identity)}:{identity}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


class Remembered:
    """上一次导入记下的相似对（按库里的键）。"""

    def __init__(self, pairs: Sequence[tuple[str, str]]) -> None:
        self.pairs = list(pairs)

    def seed(self, shared: TitleComparisons, articles: Sequence[Article]) -> bool:
        """交给这次导入共用的那份比较。``articles`` 是这次已经登记成位置的库里已有文献；
        对不上号的对不灌。回 False：没灌成，这一遍照旧全量比。"""
        order = shared.order_of(articles)
        if order is None:
            return False
        position_of = {article.zotero_key: position for article, position in zip(articles, order)}
        pairs = []
        for first, second in self.pairs:
            one, other = position_of.get(first), position_of.get(second)
            if one is not None and other is not None:
                pairs.append((one, other))
        return shared.remember(order, pairs)


def _current(state: dict, digest: str) -> bool:
    return (state.get("schema") == SCHEMA and state.get("threshold") == config.FUZZY_TITLE_THRESHOLD
            and state.get("digest") == digest)


def _usable(state: dict | None, articles: Sequence[Article]) -> Remembered | None:
    """记录还在、记法和阈值没变、库里的文献行还是那些，才拿出来用。"""
    if state is None or not _current(state, rows_digest(articles)):
        return None
    pairs = state.get("pairs")
    if not isinstance(pairs, list) or len(pairs) > MAX_PAIRS:
        return None
    for pair in pairs:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(key, str) for key in pair)):
            return None
    return Remembered(pair for pair in pairs)


def _read(conn: sqlite3.Connection) -> dict | None:
    try:
        row = conn.execute(_READ, (KEY,)).fetchone()
    except sqlite3.Error:
        return None  # 很老的库可能没有 meta 表：照旧全量比
    if row is None:
        return None
    try:
        state = json.loads(row[0])
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def remembered(conn: sqlite3.Connection, articles: Sequence[Article]) -> Remembered | None:
    """这次导入开头调用（``conn`` 是读库里文献行用的那份快照）。回 None 就照旧全量比。"""
    return _usable(_read(conn), articles)


def keep(conn: sqlite3.Connection, shared: TitleComparisons, *article_lists: Sequence[Article]) -> None:
    """写库之后、提交之前，在写库的那个连接上调用：记下库里文献行之间哪些标题相似。

    ``article_lists`` 是这次导入里登记过位置的全部文献（库里原有的和本批进来的），库里的
    文献行按规范化标题对到它们的位置上。任何一步做不下去就不记（下一次导入照旧全量比）；
    绝不因为它让这次导入失败。
    """
    try:
        _keep(conn, shared, article_lists)
    except Exception:
        logger.exception("Could not remember which library titles are similar")


def _keep(conn: sqlite3.Connection, shared: TitleComparisons, article_lists) -> None:
    # 指纹和相似对只看键、题名、DOI 三列（见 rows_digest）：写库事务里不必把
    # 摘要、原始 JSON 这些大列也读出来。
    rows = title_dedup_rows(conn)
    digest = rows_digest(rows)
    state = _read(conn)
    if state is not None and _current(state, digest):
        return  # 文献行没变，记着的还准
    pairs = pairs_among(shared, article_lists, rows)
    if pairs is None:
        return
    conn.execute(_WRITE, (KEY, json.dumps(
        {"schema": SCHEMA, "threshold": config.FUZZY_TITLE_THRESHOLD, "digest": digest, "pairs": pairs},
        ensure_ascii=False, separators=(",", ":"))))


def pairs_among(shared: TitleComparisons, article_lists, rows) -> list[list[str]] | None:
    """库里每一对标题相似的文献行，按库里的键给。有一行对不到这次导入比过的位置、共用的一份
    比较已经作废、或者相似对超过 :data:`MAX_PAIRS`，就回 None。"""
    if shared.given_up:
        return None
    by_title: dict[str, int] = {}
    for articles in article_lists:
        for article in articles:
            found = shared.order_of([article])
            if found is not None:
                by_title.setdefault(_norm_title(article.title), found[0])
    rows_at: dict[int, list[str]] = {}
    for row in rows:
        if _identity_doi(row["doi"]):
            continue
        title = _norm_title(row["title"])
        if not title:
            continue
        position = by_title.get(title)
        if position is None:
            return None
        rows_at.setdefault(position, []).append(row["zotero_key"])
    # 这一次导入的两遍匹配没比到的对（比如被标成重复的行之间）在这里补齐；补不齐就不记。
    if not shared.cover(sorted(rows_at)):
        return None
    pairs: list[list[str]] = []
    for position, keys in sorted(rows_at.items()):
        # 规范化标题一样的几行对应同一个位置：它们两两都像（一样就是 100 分），而一个位置不是
        # 它自己的邻居，所以要单独记。
        pairs.extend([first, second] for index, first in enumerate(keys) for second in keys[index + 1:])
        for other in shared.neighbours(position):
            if other in rows_at and other > position:
                pairs.extend([first, second] for first in keys for second in rows_at[other])
    return pairs if len(pairs) <= MAX_PAIRS else None
