"""文献去重 —— 两层去重（精确 DOI/Key + 模糊标题/作者候选）与传递闭包。

（模块头的分层规则以本 docstring 为准——历史引用的外部 "SPEC.md §4" 锚点
从未入库，review67 L-10 改为就地说明。）

第 1 层 精确（自动合并仅保留可机器核验的证据，U1-P1/U1-P3，与 Web 导入的
    受保护核验/人工候选哲学对齐）：
    a) 规范化 DOI 非空且相等，且该 DOI 不是期刊样式 DOI（含 "(issn)" 的
       整刊标识，见 :func:`is_journal_pattern_doi`；r17：ERIC 等来源给整期
       每篇文献填同一 DOI，不能作为文章身份）；或
    b) zotero_key 相等且 DOI/标题/年份不冲突（双方 DOI 均非空时以 DOI
       裁决；否则要求标题规范化后**完全相等**、首作者兼容且年份兼容
       （r8 #8/#15），R6-D1——一词之差如 women/men、phase2/phase3 不再凭
       token_set_ratio>=90 自动合并，同键同题同作者异年也不再静默覆盖）。
    键相等但 DOI 不等、标题不完全相等或首作者不兼容 → key_conflict_pairs
    候选（不合并，由 stabilize_conflicting_keys 消歧键后各自入库）。
第 2 层 模糊（U1-P1/U1-P10）：仅对精确层存活且双方身份 DOI（:func:`_identity_doi`
    口径，review67 M-05：期刊样式 DOI 视同缺 DOI，不再把整刊样式 DOI 的记录
    排除出模糊候选扫描）均为空的条目做 O(n^2) 两两扫描，标题相似度
    （rapidfuzz.fuzz.token_set_ratio，NFKC/casefold/标点折叠形式）>= 90 且
    第一作者门（first_author_surname 相似度 >= 80，任一侧作者缺失则门控
    不通过）达标。模糊证据只报告 fuzzy_pairs 候选，不再自动合并——由调用方
    进入人工确认（Web/活体综述候选清单、CLI 打印）。候选边经并查集生成树
    去重（每连通分量至多 n-1 条边）并有总量上限 FUZZY_PAIR_LIMIT，n 条同
    模板标题不再产生 O(n^2) 条驻留内存的配对。
传递闭包：A~B、B~C 时 B、C 均指向最终保留的 A（并查集实现，根即保留条目）；
    仅精确层参与并查集。

比较用规范化统一委托 coscreen.normalize（DOI 走 normalize_doi，与解析层
存储形态同一口径，U1-P5/U1-P8/U1-P9）；标题/作者的比较形式在 normalize
中同样是纯函数，行为保持确定、可复现。

复杂度说明：模糊层仍需比较所有可能匹配的候选对，但通过 RapidFuzz 原生批量
计算和分块控制内存；候选配对本身经生成树去重后至多 n-1 条（复审 #4/#10）；
文献数量不再作为跳过模糊去重的理由。
"""

from __future__ import annotations

import hashlib
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from collections.abc import Callable, Iterable, Sequence
import unicodedata

from rapidfuzz import fuzz, process

from coscreen import config, dedup_gpu, runtime_switches
from coscreen.models import Article, compute_content_hash
from coscreen.normalize import (
    _first_author_head,
    _strip_name_suffixes,
    first_author_given_names,
    first_author_surname,
    given_names_compatible,
    normalize_doi,
    normalize_title,
    years_compatible,
)

#: 每次交给 RapidFuzz 的标题查询分块行数；分块限制临时矩阵内存，不限制总量。
FUZZY_CHUNK_SIZE = 64

#: 共用的一份比较（TitleComparisons._compare）每一行块最多交给 RapidFuzz 多少列。只按行分块时
#: 一块是 64 行 × 全部列，分数矩阵和它的非零下标随清单的长短涨（同模板成片时最明显：10 万条
#: 约 24 MB + 98 MB，复核实测整个进程峰值 393 MB）。再按列分块，一块最多 64 × 4096：分数约 1 MB、
#: 下标约 4 MB（10 万条同模板时实测整个进程峰值 216 MB，旧法 155 MB）。比出来的相似对和不分列时
#: 逐对相同，比较的总对数不变。
FUZZY_COLUMN_CHUNK = 4096

#: 模糊候选对总量上限（复审 #4/#10：n 条同模板标题曾产生 n(n-1)/2 条
#: DuplicatePair 全量驻留内存，n=2000 实测 1,999,000 对/386MB，n=10000
#: 外推约 5 千万对/数 GB 可 OOM）。候选边经并查集生成树去重后至多 n-1 条，
#: 本上限是对极端输入的最终防线：超出即截断并在报告 note 中显式警告。
FUZZY_PAIR_LIMIT = 50000

#: 一次导入里共用的一份比较（TitleComparisons）最多记下多少对「标题相似」。旧法一条相似对
#: 都不留，确认的边一到 FUZZY_PAIR_LIMIT 就停；共用的一份要把相似对记下来才够几遍查重
#: 各取各的，所以单设一道上限。标题成片同模板时相似对按平方涨：5000 条同模板约 1250 万对，
#: 不设上限时全记下来峰值 2.7 GB（旧法 44 MB）。按现在的记法（每个位置一个集合）记到
#: 50 万对，5000 条同模板时整个进程的峰值约 110 MB（实测，每个数字一个独立进程）。库更大时
#: 一块比较的分数矩阵和它的非零下标另算，不归这道上限管，但按列分块之后有它自己的上限
#: （FUZZY_COLUMN_CHUNK）：10 万条同模板时整个进程的峰值约 216 MB（旧法 155 MB），比旧法多的是
#: 作废之前已经记进邻接表的那几十万对。到了上限这份共用的就作废，这一遍照原来那样自己比：
#: 结果相同，耗时和旧法相当。
FUZZY_SHARED_PAIR_LIMIT = 500_000

#: DuplicatePair.method 的合法取值
METHODS = ("exact_doi", "exact_key", "fuzzy", "exact_key_conflict")


@dataclass
class DuplicatePair:
    """一条重复/候选关系：dup_key 指向最终保留条目 kept_key。

    kept_index/dup_index 为 find_duplicates 输入列表中的下标（-1 表示未提供，
    如外部手工构造的配对），供 stabilize_conflicting_keys 重建合并组。
    method 为 "exact_doi" | "exact_key" | "fuzzy" | "exact_key_conflict"；
    fuzzy 与 exact_key_conflict 是待人工确认的候选，不是已合并证据。
    """

    kept_key: str
    dup_key: str
    method: str
    kept_index: int = -1
    dup_index: int = -1


@dataclass
class DedupReport:
    """去重报告：总数、保留数、精确合并清单与候选清单。

    exact_pairs 为已自动合并的证据事件；fuzzy_pairs（标题相似）与
    key_conflict_pairs（键相等但 DOI/标题冲突）为待人工确认的候选，
    不参与自动合并。note 为兼容报告保留的扩展字段。
    """

    total: int = 0
    unique: int = 0
    exact_pairs: list[DuplicatePair] = field(default_factory=list)
    fuzzy_pairs: list[DuplicatePair] = field(default_factory=list)
    key_conflict_pairs: list[DuplicatePair] = field(default_factory=list)
    note: str = ""

    def n_duplicates(self) -> int:
        """按记录口径返回重复数（total − unique）。

        事件清单可能对同一条重复双计（同 DOI 且同键的行同时产生
        exact_doi 与 exact_key 两条事件，U1-P4/U1-P12）；此处以记录数
        为准，保证 identified − duplicates_removed = screened 可勾稽。
        """
        return max(0, self.total - self.unique)


# ---------------------------------------------------------------------------
# 比较用规范化（委托 coscreen.normalize，保持确定性）
# ---------------------------------------------------------------------------

def _norm_title(title: str) -> str:
    """标题比较形式：与 normalize_title_candidate 同口径（review67 L-09）。

    修复前只做「小写 + 空白折叠」，CJK 标题的全/半角标点差异（'数字阅读
    （综述）' vs '数字阅读(综述)'）使同文标题判不等：同键 → exact_key_
    conflict 误报、异键 → token_set_ratio 75<90 模糊层零候选，与 Web 导入
    复核的 NFKC 标题分组双口径并存。现统一委托 NFKC + casefold + 标点/符号
    折叠（精确层标题全等、模糊层相似度、内容匹配键、元数据改写提示共用）。
    """
    return normalize_title_candidate(title)


#: 「同一个标题只规范化一次」的备忘，只在 :func:`titles_normalized_once` 那一段里有值。
#: 规范化对标题里每个字符查一次类别，大库导入时同一条标题会被几次查重各算一遍。
_title_memo = threading.local()


@contextmanager
def titles_normalized_once():
    """这一段里同一个标题只规范化一次，再来了直接给上一次的结果。

    规范化是纯函数：同一个标题字符串什么时候算都是同一个结果，所以记下来再给
    和现算逐字相同。备忘按线程各一份（导入在哪个线程做就只在那个线程里有效），
    出了这一段就丢掉，不跨导入留着。
    """
    outer = getattr(_title_memo, "titles", None)
    _title_memo.titles = {}
    try:
        yield
    finally:
        _title_memo.titles = outer


#: ASCII 段的「标点/符号 → 空格」对照表，按与逐字符循环相同的类别规则预生成：
#: 类别以 P 或 S 开头的换成空格，其余原样。纯 ASCII 题名用它一次扫描替换
#: （C 级），与逐字符循环逐字相同。
_ASCII_PUNCT_TO_SPACE = {
    _code: (" " if unicodedata.category(chr(_code)).startswith(("P", "S")) else chr(_code))
    for _code in range(128)
}


def normalize_title_candidate(title: str) -> str:
    """Canonical title key for human-review candidates (not an automatic match)."""
    memo = getattr(_title_memo, "titles", None)
    if memo is not None:
        known = memo.get(title)
        if known is not None:
            return known
    text = title or ""
    if runtime_switches.IMPORT_PREPARE_LEAN and text.isascii():
        # 纯 ASCII 输入：NFKC 是恒等变换，逐字符类别替换用预生成的对照表
        # 一次扫描完成，结果与逐字符循环逐字相同。
        normalized = text.casefold().translate(_ASCII_PUNCT_TO_SPACE)
    else:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        normalized = "".join(
            " " if unicodedata.category(char).startswith(("P", "S")) else char
            for char in normalized)
    result = " ".join(normalized.split())
    if memo is not None:
        memo[title] = result
    return result


def find_title_candidate_groups(articles: list[Article]) -> list[list[Article]]:
    """Group identical normalized titles for user review in linear time."""
    by_title: dict[str, list[Article]] = {}
    keys_by_title: dict[str, set[str]] = {}
    for article in articles:
        title_key = normalize_title_candidate(article.title)
        if title_key:
            seen = keys_by_title.setdefault(title_key, set())
            if article.zotero_key not in seen:
                by_title.setdefault(title_key, []).append(article)
                seen.add(article.zotero_key)
    return [group for group in by_title.values() if len(group) > 1]


def _norm_doi(doi: str) -> str:
    """DOI 比较形式：统一走 normalize.normalize_doi（U1-P5/U1-P8/U1-P9）。

    与解析层存储形态同一口径（剥前缀/删不可见字符/NFKC 折叠全角/去尾部
    标点），未规范化的 DOI 不再同时关闭精确与模糊两条路径。
    """
    return normalize_doi(doi or "")


#: 期刊样式 DOI 的标志片段（ERIC 等来源给整刊/整期写的 DOI，如
#: ``10.1002/(issn)1545-7249``）。normalize_doi 已转小写，见下。
_PATTERN_DOI_MARKER = "(issn)"


def is_journal_pattern_doi(doi: str) -> bool:
    """DOI 是否为「期刊样式」而非单篇文章 DOI（r17，纯函数、可复用）。

    某些来源（实测 ERIC 导出的 TESOL Quarterly 记录）给同一期的**每一篇**
    不同文献都填同一个出版社/期刊级 DOI，形如 ``10.1002/(issn)1545-7249``。
    它是期刊标识而非文章标识，不能承担「同一文献」的身份判定——否则同刊
    不同文献会被静默合并或误报「信息差异」。

    判定口径：先走 :func:`_norm_doi`（NFKC 折叠全角括号、删不可见字符、
    小写化），再看规范化结果是否含 ``"(issn)"`` 片段。小写化使判定对
    ``"(ISSN)"``/``"(Issn)"`` 等大小写变体不敏感；``（ISSN）`` 经 NFKC
    折叠为半角后同样命中。空 DOI 返回 False（空值本就不参与身份判定）。
    """
    return _PATTERN_DOI_MARKER in _norm_doi(doi)


def _identity_doi(doi: str) -> str:
    """DOI 身份比较键：期刊样式 DOI 一律返回 ""（视同缺 DOI）。

    样式 DOI 仍原样保留在文献记录、导出与展示中，只是不再作为身份键参与
    exact_doi 配对、键合并裁决、库内 DOI 归属与元数据补全提示。集中在此
    一处判定，避免各消费点口径分叉。
    """
    normalized = _norm_doi(doi)
    return "" if _PATTERN_DOI_MARKER in normalized else normalized


def _first_author_token(authors: str) -> str:
    """第一作者比较形式：委托 normalize.first_author_surname（U1-P2/U1-P11）。

    识别 'Last, First' 与 'First Last' 两种顺序、剥离 van/de/der 等助词、
    机构作者按整串比；空作者返回 ""，由模糊层门控视为不通过。
    """
    return first_author_surname(authors)


def _caseless_alt_reading(authors: str, other: str) -> tuple[str, str] | None:
    """全小写一侧的备选读法（末词为姓、其余为名）；不满足条件返回 None。

    条件（评审 R2/R3）：本侧整体无大写（无大小写信号），且**对面一侧含大写
    字母**（由对面提供「谁是大写姓氏」的证据）。任一侧带逗号时不做（姓前
    形态无歧义）。两侧都全小写 -> None：'wu li' 与 'li wu' 是不同作者的
    姓名倒序，不得静默合并。首段提取与 first_author_surname 同口径
    （normalize._first_author_head：全角分隔符拆分 + 'et al.' 剥离，
    review67 M-06/M-07）。
    """
    head = _first_author_head(authors)
    other_head = _first_author_head(other)
    if not head or "," in head or "," in other_head:
        return None
    if head != head.lower():
        return None
    if other_head == other_head.lower():
        return None
    words = _strip_name_suffixes([w for w in head.split() if w])
    if len(words) < 2:
        return None
    return (" ".join(words[-1:]).lower().strip(".,:"), " ".join(words[:-1]).lower())


def _first_authors_compatible(a: Article, b: Article) -> bool:
    """首作者是否兼容（R6-D1 + 评审 R1 返修·FB2 + R6-D3/D4 名的区分度）。

    - 双方姓氏均在：相似度达标才兼容（Smith vs Jones 不兼容）；
    - **姓氏相同时名的区分度（R6-D4）**：双侧均含全名词且不一致则不兼容
      （"Smith, John" vs "Smith, Jane" 不再坍缩为同一文献）；一侧只有缩写
      或缺名时按首字母/元数据补全口径兼容；
    - **单侧缺作者视为兼容（元数据补全口径）**：旧版本库（2.1.3 的 CSV
      "Author" 列不映射，U2-P1）行 authors 为空，同键 + 标题完全相等的
      重导不得因作者缺失被判为不同文献（基线 4a06688 的 _key_merge_confirmed
      同样为 True——标题 token>=100 即合并，作者不参与裁决）。库行缺作者
      而本批带作者时由 stabilize 发"元数据补全"警告，不改变合并行为；
    - 双方均无作者视为兼容——无作者元数据记录重导的常见形态；
    - **全小写一侧的双读容忍（评审 R2/R3）**：'John Wu' vs 'john wu' 这类
      一侧无大小写信号的写法，该侧姓与名的归属无法从字面断定——**对面一侧
      的大写提供证据时**才试该侧的备选读法；两侧都全小写时不启用
      （'wu li' vs 'li wu' 是不同作者的姓名倒序）。
    """
    surname_a = _first_author_token(a.authors)
    surname_b = _first_author_token(b.authors)
    if not surname_a or not surname_b:
        # 任一侧缺作者：不能证明"作者不同"，按元数据补全处理（不阻断合并）
        return True
    if fuzz.ratio(surname_a, surname_b) < config.FUZZY_AUTHOR_THRESHOLD:
        alt_a = _caseless_alt_reading(a.authors, b.authors)
        if alt_a is not None and (
                fuzz.ratio(alt_a[0], surname_b) >= config.FUZZY_AUTHOR_THRESHOLD
                and given_names_compatible(
                    alt_a[1], first_author_given_names(b.authors))):
            return True
        alt_b = _caseless_alt_reading(b.authors, a.authors)
        if alt_b is not None and (
                fuzz.ratio(surname_a, alt_b[0]) >= config.FUZZY_AUTHOR_THRESHOLD
                and given_names_compatible(
                    first_author_given_names(a.authors), alt_b[1])):
            return True
        return False
    return given_names_compatible(
        first_author_given_names(a.authors), first_author_given_names(b.authors))


def _key_merge_confirmed(a: Article, b: Article) -> bool:
    """键相等时是否允许自动合并（U1-P3，R6-D1 收紧；r8 #8/#15 年份门）。

    - 双方规范化 DOI 均非空时以 DOI 裁决（相等才合并）。期刊样式 DOI
      （见 :func:`is_journal_pattern_doi`）不承担身份裁决，视同缺 DOI
      落入标题/作者/年份门——同刊不同文献的同键记录不再因整刊 DOI 相等
      被静默合并；
    - 否则要求**标题规范化后完全相等**、**首作者兼容**且**年份兼容**
      （双侧均明确且不同 -> 不合并，r8 #8/#15：同键同题同作者异年
      静默覆盖 year 并继承既有筛选决策的路径收口）才允许自动合并。
      此前"标题 token_set_ratio >= 90 即合并"的口径对一词之差几乎不敏感
      （women/men=98.41、phase2/3=93.18、retraction 前缀=100、词序反转=100），
      同键 + 双方 DOI 为空时不同文献被静默合并并覆盖；现一律改报
      exact_key_conflict 候选（两条都进筛选，不覆盖）。
    - 与 Web 导入路径（review_imports）对 identity_conflict 的判定共用本
      谓词，两处口径不分叉。
    """
    doi_a, doi_b = _identity_doi(a.doi), _identity_doi(b.doi)
    if doi_a and doi_b:
        return doi_a == doi_b
    title_a, title_b = _norm_title(a.title), _norm_title(b.title)
    if not title_a or not title_b:
        return False
    if title_a != title_b:
        return False
    if not years_compatible(a.year, b.year):
        return False
    return _first_authors_compatible(a, b)


# ---------------------------------------------------------------------------
# 并查集：根节点（最小索引）即该组最终保留的条目 → 天然实现传递闭包
# ---------------------------------------------------------------------------

class _UnionFind:
    def __init__(self, n: int) -> None:
        self._parent = list(range(n))

    def find(self, i: int) -> int:
        parent = self._parent
        root = i
        while parent[root] != root:
            root = parent[root]
        while parent[i] != root:  # 路径压缩
            parent[i], i = root, parent[i]
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        # 较小索引者为根 → 输入顺序靠前的条目保留。根选择只按索引，
        # **不做**按大小/按秩的合并策略：最小索引根是「保留输入顺序靠前
        # 条目」产品语义的承载，让大树的根胜出会破坏它——防长链退化由
        # 路径压缩单独承担（复审 D-05-03 口径：均摊近 O(1)；门禁墙钟
        # 参照：模糊层 4M 次 find 曾占 ~0.6s+、find_duplicates 主循环
        # 放大）。原注释声称同侧按树的大小选根，而实现从未比较大小、
        # 大小数组只写不读——死状态已删，注释如实对齐实现。
        if ra < rb:
            self._parent[rb] = ra
        else:
            self._parent[ra] = rb


# ---------------------------------------------------------------------------
# 一次导入共用的一份两两比较
# ---------------------------------------------------------------------------

class _Columns:
    """find_duplicates 模糊层里的一行：``nonzero()`` 给出这一行里非零的列。"""

    __slots__ = ("_offsets",)

    def __init__(self, offsets) -> None:
        self._offsets = offsets

    def nonzero(self):
        return (self._offsets,)


#: 没有相似列的行，所有这样的行共用一个。
_NO_COLUMNS = _Columns(())


def _card_rows(on_card: dedup_gpu.TitleRows, start: int, end: int) -> list[_Columns]:
    """显卡已经比完的 ``[start, end)`` 这几行：每一行和哪些列标题相似，和 RapidFuzz 那几行非零的列
    同一个样子（排在每一行后面的列，相对 ``start`` 的偏移，升序）。"""
    return [_NO_COLUMNS if len(later) == 0 else _Columns(later.tolist())
            for later in on_card.later(start, end)]


class TitleComparisons:
    """一次导入里几次查重共用的一份「标题两两比较」，每一对只比一次。

    一次导入里模糊查重会跑两次，喂进去的清单不一样（全部活动文献加暂存行、活动
    文献加本批）。模糊层花时间的是两两比较，而两条标题像不像只取决于这两条标题，
    和别的文献在不在清单里无关，所以可以只比一遍、各次查重各取各的。

    - 文献按身份登记成一个「位置」：活动行按它的键，暂存行按记录编号，本批记录按
      对象。同一个身份在几份清单里是不同的对象，也只算一个位置。
    - 每个位置属于一个组（组由调用方定）。一次查重把它这次的候选按顺序交进来
      （:meth:`cover`），候选里出现的各组之间（含组自己内部）还没比过的对都在这里
      比掉。只算这一次清单里出现的位置：比过而这次没出现的先挪出账，以后再出现
      就当新的从头比，不会漏。
    - :func:`find_duplicates` 带 ``compared=`` 时，模糊层每一行「和哪些列标题相似」
      向这里要；作者门、同组冗余边、上限截断还是它自己做，和它自己调 RapidFuzz
      逐条相同。

    这里只记「标题相似」的对。作者门是两条作者串的纯函数，由 find_duplicates
    照原样做。有一份清单里的文献没登记过，find_duplicates 就照原来那样自己比。

    记下的相似对到 :data:`FUZZY_SHARED_PAIR_LIMIT` 这份比较就作废（``given_up``）：
    邻接表整个清掉，之后每一遍 find_duplicates 都照原来那样自己比。

    候选满五万条、有能用的显卡时，:meth:`_compare` 的两两比较在显卡上一次算完（:mod:`coscreen.dedup_gpu`）；
    结果逐对、按顺序相同，所以记法、上限和进度都和处理器的路一样。
    """

    def __init__(self) -> None:
        # 位置 -> 身份、组，以及第一次登记的那条文献（规范化标题和第一作者用到才算）
        self._position: dict[tuple, int] = {}
        self._group: list[str] = []
        self._first: list[Article] = []
        self._title: list[str | None] = []
        self._author: list[str | None] = []
        # 位置 -> 和它标题相似的位置（两边互相都记）
        self._near: list[set[int]] = []
        # 已经记下的相似对数（不分方向）
        self._pairs = 0
        # 相似对多到记不下：这份比较作废，之后的每一遍都照原来那样自己比
        self.given_up = False
        # 交进来过的文献对象都留着一个引用：这次导入里它们的对象编号不会被别的对象再用
        self._objects: list[Article] = []
        self._by_article: dict[int, int] = {}
        # (组, 组) -> 两组里已经互相比过的位置
        self._compared: dict[tuple[str, str], tuple[list[int], list[int]]] = {}
        # 最近一次 cover 的候选次序：位置 -> 在那次候选里的下标
        self._index_of: dict[int, int] = {}

    def register(self, articles: Sequence[Article], group: str,
                 keys: Sequence[object] | None = None) -> None:
        """登记一批文献，都属于 ``group``。``keys`` 是各条的身份；不给就按活动行（用它的键）。"""
        for index, article in enumerate(articles):
            key = ("active", article.zotero_key) if keys is None else keys[index]
            position = self._position.get(key)
            if position is not None and not self._alike(position, article):
                # 同一个身份、题名或作者却不一样（比如暂存行的题目后来被改过）：
                # 不能当作同一个位置，这条按它自己的对象另算。
                key, position = ("object", id(article)), None
            if position is None:
                position = len(self._group)
                self._position[key] = position
                self._group.append(group)
                self._first.append(article)
                self._title.append(None)
                self._author.append(None)
                self._near.append(set())
            self._objects.append(article)
            self._by_article[id(article)] = position

    def _alike(self, position: int, article: Article) -> bool:
        """这条文献和这个位置比起来是不是同一对「题名 + 第一作者」。

        模糊层只看这两样：都一样，这条文献在这份比较里就可以用这个位置的结果。
        字面就一样的（同一份快照里读出来的同一条）不必再规范化。
        """
        first = self._first[position]
        if first.title == article.title and first.authors == article.authors:
            return True
        return (self._title_of(position) == _norm_title(article.title)
                and self._author_of(position) == _first_author_token(article.authors))

    def order_of(self, articles: Sequence[Article]) -> list[int] | None:
        """这几条文献各自的位置；这份比较已经作废、有一条没登记过、或者同一个位置出现了
        两次，都回 None（find_duplicates 就照原来那样自己比）。"""
        if self.given_up:
            return None
        by_article = self._by_article
        try:
            order = [by_article[id(article)] for article in articles]
        except KeyError:
            return None
        # 同一个身份的两个对象共用一个位置。一份清单里它要是出现两次，「排在后面的列」会
        # 错位（算法层构造得出来：三个对象共用一个位置，模糊对和各次各算的不同）。真实导入
        # 里精确层先把它并成一个存活条目，走不到这里；这是明摆着的一道保险。
        return order if len(set(order)) == len(order) else None

    def cover(self, order: Sequence[int], progress_callback=None, total: int = 0) -> bool:
        """让 ``order``（一次查重的候选，按这次查重的顺序）里的每一对都比过。

        ``progress_callback`` 照 find_duplicates 的口径报 (阶段, 已完成, ``total``)，
        只升不降；比完一定报到 ``total``。

        回 True：``order`` 里的每一对都比过了。回 False：相似对多到记不下，这份比较
        已经作废（见 :meth:`_give_up`），调用方这一遍要照原来那样自己比。
        """
        self._index_of = {position: index for index, position in enumerate(order)}
        group_of, compared = self._group, self._compared
        present: dict[str, list[int]] = {}
        for position in order:
            present.setdefault(group_of[position], []).append(position)
        # 每一组对各记一本账：两边哪些位置早就互相比过。上一次比过、这一次没出现的
        # 位置不在这本账里（这一轮它不用和谁比）；以后再出现就当作新的，从头和对面
        # 比一遍，所以不会漏。
        jobs: list[tuple[list[int], list[int] | None]] = []
        groups = sorted(present)

        def sides(first: str, second: str) -> tuple[list[int], list[int], list[int], list[int]]:
            """这一组对的账：两边各哪些位置早就互相比过（只算这次出现的），哪些是这次新来的。"""
            old_first, old_second = compared.get((first, second), ((), ()))
            shown_first, shown_second = set(present[first]), set(present[second])
            kept_first = [p for p in old_first if p in shown_first]
            kept_second = [q for q in old_second if q in shown_second]
            known_first, known_second = set(kept_first), set(kept_second)
            fresh_first = [p for p in present[first] if p not in known_first]
            fresh_second = [q for q in present[second] if q not in known_second]
            return kept_first, kept_second, fresh_first, fresh_second

        for low, first in enumerate(groups):
            kept, _, fresh, _ = sides(first, first)
            if len(fresh) > 1:
                jobs.append((fresh, None))
            if fresh and kept:
                jobs.append((fresh, kept))
            compared[(first, first)] = (kept + fresh, kept + fresh)
            for second in groups[low + 1:]:
                kept_first, kept_second, fresh_first, fresh_second = sides(first, second)
                if fresh_first and (kept_second or fresh_second):
                    jobs.append((fresh_first, kept_second + fresh_second))
                if fresh_second and kept_first:
                    jobs.append((fresh_second, kept_first))
                compared[(first, second)] = (kept_first + fresh_first, kept_second + fresh_second)
        chunks = sum((len(rows) + FUZZY_CHUNK_SIZE - 1) // FUZZY_CHUNK_SIZE for rows, _ in jobs)
        done = [0]

        def step() -> None:
            done[0] += 1
            if progress_callback and chunks:
                progress_callback("fuzzy", total * done[0] // chunks, total)

        for rows, columns in jobs:
            if not self._compare(rows, columns, step):
                self._give_up()
                return False
        if progress_callback:
            progress_callback("fuzzy", total, total)
        return True

    def _give_up(self) -> None:
        """相似对多到记不下：这份共用的比较作废。记下的一半不能用来回放（会漏对），
        所以整个清掉；之后每一遍 find_duplicates 都照原来那样自己比。"""
        self.given_up = True
        for near in self._near:
            near.clear()
        self._pairs = 0
        self._compared.clear()
        self._index_of = {}

    def _compare(self, rows: list[int], columns: list[int] | None, step: Callable[[], None]) -> bool:
        """``rows`` 的每一行对 ``columns`` 的每一列；``columns`` 是 None 时列就是行自己，
        只看排在每一行后面的（分块和 find_duplicates 自己比时一样）。行按 FUZZY_CHUNK_SIZE、列再按
        FUZZY_COLUMN_CHUNK 分块：一块的分数矩阵和它的非零下标不随清单的长短涨，比出来的相似对和
        不分列时逐对相同（比较的总对数也不变）。

        这一份里的候选满五万条、有能用的显卡时（:mod:`coscreen.dedup_gpu`），两两比较先在显卡上一次算完，
        由 :meth:`_write_from_card` 一个行块一个行块地记；下面按列分块的循环一个字不走。显卡算出来的和
        这条处理器路径逐对、按顺序相同，所以记进邻接表的对数和内容、上限的判断、step() 的次数两条路一样。

        回 False：这一块写进去就会超过 FUZZY_SHARED_PAIR_LIMIT。写之前先数，所以邻接表不会超；
        这一行块里前面几列块已经写进去的，由调用方作废这份比较时一起清掉。
        """
        near = self._near
        row_titles = [self._title_of(position) for position in rows]
        column_titles = row_titles if columns is None else [self._title_of(position) for position in columns]
        # 显卡上算这一份时相似对一旦会超过剩下的额度就回 None（不会只取半块），这里照原来的列块循环自己比。
        on_card = dedup_gpu.compare_titles(
            row_titles, len(rows) if columns is None else len(rows) + len(columns),
            columns=None if columns is None else column_titles,
            pair_limit=max(FUZZY_SHARED_PAIR_LIMIT - self._pairs, 0))
        if on_card is not None:
            return self._write_from_card(rows, columns, on_card, step)
        for start in range(0, len(rows), FUZZY_CHUNK_SIZE):
            end = start + FUZZY_CHUNK_SIZE
            block = row_titles[start:] if columns is None else column_titles
            for left in range(0, len(block), FUZZY_COLUMN_CHUNK):
                scores = process.cdist(
                    row_titles[start:end],
                    block[left:left + FUZZY_COLUMN_CHUNK],
                    scorer=fuzz.token_set_ratio,
                    score_cutoff=config.FUZZY_TITLE_THRESHOLD,
                    workers=-1,
                )
                hit_rows, hit_columns = scores.nonzero()
                hit_columns += left  # 回到这一块列里的下标（从 start 起）
                if columns is None:
                    ahead = hit_columns > hit_rows
                    hit_rows, hit_columns = hit_rows[ahead], hit_columns[ahead]
                if self._pairs + len(hit_rows) > FUZZY_SHARED_PAIR_LIMIT:
                    return False
                self._pairs += len(hit_rows)
                for local_i, local_j in zip(hit_rows.tolist(), hit_columns.tolist()):
                    mine = near[rows[start + local_i]]
                    if columns is None:
                        other = rows[start + local_j]
                    else:
                        other = columns[local_j]
                    mine.add(other)
                    near[other].add(rows[start + local_i])
            step()
        return True

    def _write_from_card(self, rows: list[int], columns: list[int] | None, on_card: dedup_gpu.TitleRows,
                         step: Callable[[], None]) -> bool:
        """显卡已经比完的这一份记进邻接表：一个行块整块取一次结果，不按列分块。记法、上限的判断和
        step() 的次数和 :meth:`_compare` 的处理器那一路相同——后半段两边写的是同一件事，改一边要改另一边。

        回 False 的意思同 :meth:`_compare`：这一行块写进去就会超过 FUZZY_SHARED_PAIR_LIMIT。
        """
        near = self._near
        for start in range(0, len(rows), FUZZY_CHUNK_SIZE):
            end = start + FUZZY_CHUNK_SIZE
            # 显卡给的是整份清单里的下标。这里行从这一行块的开头起数；列在 _compare 那边自己比自己时
            # 也是（列块从行块的开头切起），两边不一样比时列从 columns 的开头数。
            hit_rows, hit_columns = on_card.block(start, end)
            if columns is None:
                hit_columns = hit_columns - start
            if self._pairs + len(hit_rows) > FUZZY_SHARED_PAIR_LIMIT:
                return False
            self._pairs += len(hit_rows)
            for local_i, local_j in zip(hit_rows.tolist(), hit_columns.tolist()):
                mine = near[rows[start + local_i]]
                if columns is None:
                    other = rows[start + local_j]
                else:
                    other = columns[local_j]
                mine.add(other)
                near[other].add(rows[start + local_i])
            step()
        return True

    def _title_of(self, position: int) -> str:
        title = self._title[position]
        if title is None:
            title = self._title[position] = _norm_title(self._first[position].title)
        return title

    def _author_of(self, position: int) -> str:
        author = self._author[position]
        if author is None:
            author = self._author[position] = _first_author_token(self._first[position].authors)
        return author

    def first_authors(self, order: Sequence[int]) -> list[str]:
        """这些位置各自的第一作者比较形式（和 find_duplicates 自己算的同一个函数）。"""
        return [self._author_of(position) for position in order]

    def similar_rows(self, order: Sequence[int], start: int, end: int) -> list[_Columns]:
        """``order[start:end]`` 每一行：和它标题相似、且在 ``order`` 里排在它后面的各列,
        给的是相对 ``start`` 的偏移（升序），和 RapidFuzz 那一行里非零的列同一个样子。"""
        index_of, near = self._index_of, self._near
        rows = []
        for i in range(start, end):
            found = near[order[i]]
            if not found:
                rows.append(_NO_COLUMNS)
                continue
            later = [j - start for j in (index_of.get(other, -1) for other in found) if j > i]
            later.sort()
            rows.append(_NO_COLUMNS if not later else _Columns(later))
        return rows

    # ---- 再导入时只比新进的（coscreen.import_title_pairs）----
    # 下面两个方法不改任何比较：只是把上一次导入记下来的结果交给这份比较，和让调用方读它。

    def remember(self, positions: Sequence[int], pairs: Iterable[tuple[int, int]]) -> bool:
        """上一次导入记下来的：``positions`` 两两都比过了，其中标题相似的是 ``pairs``。

        灌进邻接表，账上记成「都比过」，这样 :meth:`cover` 只去比这次新来的位置。回放的时候
        它们和刚刚比出来的对没有任何区别，所以结果和全量重算相同。写进去会超过
        :data:`FUZZY_SHARED_PAIR_LIMIT` 就什么都不改、回 False（调用方照旧全量比）。
        """
        near = self._near
        fresh = [(first, second) for first, second in pairs if second not in near[first]]
        if self._pairs + len(fresh) > FUZZY_SHARED_PAIR_LIMIT:
            return False
        for first, second in fresh:
            near[first].add(second)
            near[second].add(first)
        self._pairs += len(fresh)
        members: dict[str, list[int]] = {}
        for position in positions:
            members.setdefault(self._group[position], []).append(position)
        groups = sorted(members)
        for low, first in enumerate(groups):
            self._compared[(first, first)] = (members[first], members[first])
            for second in groups[low + 1:]:
                self._compared[(first, second)] = (members[first], members[second])
        return True

    def neighbours(self, position: int) -> Sequence[int]:
        """和这个位置标题相似的位置（两个方向都有）。"""
        return self._near[position]


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def find_duplicates(
    articles: list[Article], *, include_fuzzy: bool = True,
    progress_callback: Callable[[str, int, int], None] | None = None,
    compared: TitleComparisons | None = None,
) -> tuple[list[Article], DedupReport]:
    """返回 (去重后保留的 Article 列表, 报告)。不修改输入。

    - 自动合并仅凭两类可机器核验的证据：规范化 DOI 非空且相等（期刊样式
      DOI 除外，见 :func:`is_journal_pattern_doi`）；zotero_key 相等且
      DOI/标题不冲突。生成的 auto-* 内部键不视为来源标识。
    - 模糊层证据只进 fuzzy_pairs 候选，不自动合并（U1-P1/U1-P10）；键冲突
      进 key_conflict_pairs 候选（U1-P3）。二者均需人工确认。
    - 保留条目按输入顺序排列；每组重复只保留输入顺序靠前的首条。
    - include_fuzzy=False 时跳过模糊扫描，供精确核验流程使用。
    - progress_callback(stage, completed, total) 用于报告分块匹配进度。
    - compared 给了一次导入里共用的一份两两比较（:class:`TitleComparisons`）且这份
      清单里的文献都登记过时，模糊层不再自己比对，每一行「和哪些列标题相似」从那份
      结果里取；其余步骤相同。清单里有一条没登记过，或者相似对多到那份比较记不下
      （它随即作废），就照原来那样自己比。
    - DuplicatePair.kept_key 始终指向最终保留条目（含传递闭包情形）；
      候选对（fuzzy/exact_key_conflict）指向配对中输入顺序靠前的一方。
    - 自己比的这一遍，候选满五万条且有能用的显卡时，两两比较在显卡上一次算完
      （:mod:`coscreen.dedup_gpu`）；算出来的「哪两行标题相似」和处理器逐对、按顺序相同，
      所以下面的作者门、同组冗余边、上限截断原样照用。用不了显卡就是原来的处理器路径。
    """
    n = len(articles)
    uf = _UnionFind(n)
    exact_events: list[tuple[int, int, str]] = []  # (组内代表索引, 重复索引, method)
    conflict_events: list[tuple[int, int, str]] = []
    fuzzy_events: list[tuple[int, int, str]] = []

    # ---- 第 1 层：精确去重（规范化 DOI 非空相等，或键相等且不冲突）----
    # 期刊样式 DOI（"(issn)" 整刊标识）不是文章身份键：不建立 exact_doi
    # 配对，否则同刊不同文献会被并成一条（r17，实测 ERIC 整期同 DOI）。
    doi_first: dict[str, int] = {}
    key_first: dict[str, int] = {}
    for i, art in enumerate(articles):
        doi = _identity_doi(art.doi)
        if doi:
            leader = doi_first.get(doi)
            if leader is None:
                doi_first[doi] = i
            else:
                uf.union(leader, i)
                exact_events.append((leader, i, "exact_doi"))
        key = art.zotero_key
        # auto-* 是缺少来源 Key 时创建的内部主键，不能作为自动去重证据。
        generated_key = isinstance(art.raw, dict) and bool(art.raw.get("_generated_key"))
        if not generated_key and not key.startswith("auto-"):
            leader = key_first.get(key)
            if leader is None:
                key_first[key] = i
            elif _key_merge_confirmed(articles[leader], art):
                uf.union(leader, i)
                exact_events.append((leader, i, "exact_key"))
            else:
                # 键相等但 DOI 不等或标题相似度不足：候选待确认，不合并
                conflict_events.append((leader, i, "exact_key_conflict"))

    if progress_callback:
        progress_callback("exact", n, n)

    # ---- 第 2 层：模糊扫描（仅存活条目、双方身份 DOI 均为空；只出候选）----
    # 资格口径（review67 M-05）：用 _identity_doi 而非 _norm_doi——期刊样式
    # DOI（"(issn)" 整刊标识）视同缺 DOI。修复前只看 DOI 字面非空，ERIC 等
    # 来源给每条记录都填整刊 DOI 时，全部记录被排除出模糊候选扫描（同题同
    # 作者异键零候选，静默漏报），与 _identity_doi 的「视同缺 DOI/避免各
    # 消费点口径分叉」承诺分叉。
    # 候选边经并查集生成树去重（复审 #4/#10）：同一连通分量只保留至多
    # n-1 条边（每合并两个分量记一条），消费方（候选复核组/标题审阅组）
    # 只依赖连通性，生成树与完全图等价；内存从 O(n^2) 条配对降为 O(n)。
    note = ""
    survivors = [i for i in range(n) if uf.find(i) == i]
    fuzzy_candidates = [
        i for i in survivors
        if not _identity_doi(articles[i].doi) and _norm_title(articles[i].title)
    ] if include_fuzzy else []
    total_candidates = len(fuzzy_candidates)
    if total_candidates >= 2:
        order = compared.order_of([articles[i] for i in fuzzy_candidates]) if compared is not None else None
        reached = [0]

        def report(stage: str, done: int, total: int) -> None:
            # 共用的一份比到一半作废、退回自己比之后，进度从已经报过的地方接着走，不往回退。
            reached[0] = max(reached[0], done)
            progress_callback(stage, reached[0], total)

        if order is not None:
            # 每一对只比一遍：还没比过的在这一步比掉，比过的直接复用。
            if compared.cover(order, progress_callback and report, total_candidates):
                first_authors = compared.first_authors(order)
            else:
                # 相似对多到记不下：这一遍照原来那样自己比。
                order = None
        if order is None:
            titles = [_norm_title(articles[i].title) for i in fuzzy_candidates]
            first_authors = [_first_author_token(articles[i].authors) for i in fuzzy_candidates]
            # 候选满五万条、有能用的显卡：这一遍的两两比较先在显卡上一次算完，下面照原样过作者门、
            # 并查集和上限，只是「这一行和哪些列标题相似」换个来源。没用上（回 None）就是原来的处理器路径。
            on_card = dedup_gpu.compare_titles(titles, total_candidates)
        else:
            on_card = None
        candidate_uf = _UnionFind(n)  # 候选分组并查集（与精确层 uf 相互独立）
        truncated = False
        stop = False
        for start in range(0, total_candidates, FUZZY_CHUNK_SIZE):
            if stop:
                break
            end = min(start + FUZZY_CHUNK_SIZE, total_candidates)
            if order is None:
                scores = (_card_rows(on_card, start, end) if on_card is not None else process.cdist(
                    titles[start:end], titles[start:],
                    scorer=fuzz.token_set_ratio,
                    score_cutoff=config.FUZZY_TITLE_THRESHOLD,
                    workers=-1,
                ))
            else:
                scores = compared.similar_rows(order, start, end)
            for local_i, row in enumerate(scores):
                if stop:
                    break
                i_pos = start + local_i
                i = fuzzy_candidates[i_pos]
                # cdist zeroes scores below score_cutoff. Only visit title candidates.
                for local_j in row.nonzero()[0]:
                    j_pos = start + int(local_j)
                    if j_pos <= i_pos:
                        continue
                    j = fuzzy_candidates[j_pos]
                    # 作者门（U1-P2/U1-P11）：任一侧第一作者缺失/不可解析
                    # 即不通过——缺作者不等于作者相同，双空也不再放行。
                    if not first_authors[i_pos] or not first_authors[j_pos]:
                        continue
                    if fuzz.ratio(first_authors[i_pos], first_authors[j_pos]) < config.FUZZY_AUTHOR_THRESHOLD:
                        continue
                    if candidate_uf.find(i) == candidate_uf.find(j):
                        continue  # 同组冗余边：连通性已具备，不重复入清单
                    if len(fuzzy_events) >= FUZZY_PAIR_LIMIT:
                        # 真实截断：第 LIMIT+1 条合格边被丢弃才置位（review67
                        # L-07——修复前在追加第 LIMIT 条边后即置位，边数恰好
                        # 等于上限时事件序列与不设限逐条相同却误报「已截断」，
                        # CLI 以「警告：」打印误导用户）。置位后即停：其余相似
                        # 标题组未全部展开。
                        truncated = True
                        stop = True
                        break
                    candidate_uf.union(i, j)
                    # 候选待确认（不 union 精确层）：写入 fuzzy_events 供人工清单使用
                    fuzzy_events.append((i, j, "fuzzy"))
            if progress_callback and order is None:
                # 走共用的一份时，进度由 cover 报过了
                report("fuzzy", end, total_candidates)
        if truncated:
            note = (
                f"模糊候选对数达到 {FUZZY_PAIR_LIMIT} 上限，已截断：仅保留最先"
                f"确认的 {len(fuzzy_events)} 条候选边，其余相似标题组未全部展开，"
                "请分批导入或人工核对"
            )
    elif progress_callback:
        progress_callback("fuzzy", total_candidates, total_candidates)

    # ---- 汇总：根节点为保留条目（仅精确层合并）----
    kept = [articles[i] for i in range(n) if uf.find(i) == i]
    report = DedupReport(total=n, unique=len(kept), note=note)

    def to_pair(leader: int, dup: int, method: str) -> DuplicatePair:
        return DuplicatePair(
            kept_key=articles[uf.find(leader)].zotero_key,
            dup_key=articles[dup].zotero_key,
            method=method,
            kept_index=leader,
            dup_index=dup,
        )

    report.exact_pairs = [to_pair(leader, dup, m) for leader, dup, m in exact_events]
    report.fuzzy_pairs = [to_pair(leader, dup, m) for leader, dup, m in fuzzy_events]
    report.key_conflict_pairs = [to_pair(leader, dup, m) for leader, dup, m in conflict_events]
    return kept, report


# ---------------------------------------------------------------------------
# 键消歧（U1-P3/U1-P6）：复用后端 _stabilize_generated_import_keys 的思路
# ---------------------------------------------------------------------------

def merged_group_roots(count: int, pairs: Sequence[DuplicatePair]) -> list[int]:
    """返回 0..count-1 每个下标所在精确合并组的根下标（根=组内最小下标）。

    仅 method 为 exact_doi/exact_key 的事件参与组重建（fuzzy 与
    exact_key_conflict 是候选，不是合并证据）；下标越界或未提供（-1）
    的配对忽略。供调用方按"组根"做记录级统计（U1-P4 的 total-unique
    口径在 living_review 等按行消费场景的落地）。
    """
    uf = _UnionFind(count)
    for pair in pairs:
        if pair.method in ("exact_doi", "exact_key") and 0 <= pair.kept_index < count and 0 <= pair.dup_index < count:
            uf.union(pair.kept_index, pair.dup_index)
    return [uf.find(i) for i in range(count)]


def _stable_content_id(art: Article) -> str:
    """记录级稳定内容标识（U2-P5/#18：_record_id 消费）：优先解析器写入的
    raw["_record_id"]（内容稳定、含同文件 #N occurrence，不随文件字节漂移），
    其次 raw["_fallback_id"]（v2.1.3 逐字一致形态，旧库行回退），否则
    DOI|标题|作者|年份。同一文件/同内容重导得到同一标识。"""
    raw = art.raw if isinstance(art.raw, dict) else {}
    base_id = str(raw.get("_record_id") or "").strip()
    if not base_id:
        base_id = str(raw.get("_fallback_id") or "").strip()
    if not base_id:
        # 题名段取匹配键（剥首尾标点）：入库题名保留来源标点（display_title），
        # 直接用 art.title 会让同一文献的消歧后缀随题名形态变化
        base_id = f"{art.doi}|{normalize_title(art.title)}|{art.authors}|{art.year}"
    return base_id


# 消歧键总长上限（G-02）：与 custom_backend/main.py 的 _KEY_RE
# （^[^/\\\x00]{1,300}$）、DecisionIn.zotero_key（max_length=300）及
# csv_parser.is_legal_source_key 的 300 上限三处同口径。超过该长度的键
# SQLite 可入库、文章列表可见，但决策/全文/编码端点全部 422/400 拒绝，
# 文献成为不可推进的死锁行——新生成的消歧键必须自我约束在该上限内。
# 公开别名供 db.py 的存量超长键迁移（MM6-03）共用同一常量，口径不分叉。
KEY_MAX_LEN = 300
_DISAMBIG_KEY_MAX_LEN = KEY_MAX_LEN


def _suffixed_disambig_key(base: str, suffix: str, serial: int | None = None) -> str:
    """base + "-" + suffix（serial 重试再追加 "-" + serial），总长 ≤300。

    G-02：base_key 长 288-300（合法来源键）时直接拼接得到 301-313 字符，
    serial 重试更长。拼接前按尾长截断 base 前缀；后缀哈希覆盖**完整**
    base 与内容标识（见 _disambiguation_key），截断不损失唯一性。serial
    重试形态按其自身尾长重算截断，含 serial 的最长形态同样 ≤300。
    只约束新生成键的长度，不触碰库内既有（含历史超长）键（R1）。
    """
    tail = f"-{suffix}" if serial is None else f"-{suffix}-{serial}"
    return f"{base[: _DISAMBIG_KEY_MAX_LEN - len(tail)]}{tail}"


# 历史消歧形态识别（MM6-03 存量迁移用）：<base> + "-" + 12hex 后缀，
# 可选再缀 "-<serial>"（serial ≥2 的重试形态，历史总长可达 ~316）。
_LEGACY_DISAMBIG_TAIL_RE = re.compile(
    r"^(?P<base>.+)-(?P<suffix>[0-9a-f]{12})(?:-(?P<serial>[1-9]\d*))?$"
)

#: 梯度判定常数：历史公式的后缀是 sha256(base|content_id)[:12]；后缀里的
#: content_id 不随键保存，因此**单键**无法区分「真消歧后缀」与「来源键自带
#: 的 -12hex 尾段」（r9 夜扫 b12·F3-37）。本模块保留单键公式（MM6-04 的
#: 重导沿用链依赖它），并在迁移层用 :func:`fresh_key_for_overlong` 消解
#: 折叠：见 db.migrate_overlong_keys 的「同目标」分支。
def fresh_key_for_overlong(key: str, serial: int | None = None) -> str:
    """按**全键**哈希生成超长键的合规目标（单键确定性、可重算，F3-37）。

    与 :func:`compliant_key_for_overlong` 的非消歧分支同一公式；单独暴露，
    供迁移在「多个超长键折叠到同一目标」时改用——每个目标只依赖自己的键，
    不再随库内是否有同前缀的兄弟键而变（修前第二条只能靠 serial 变成
    ``…-2``）。
    """
    fresh = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return _suffixed_disambig_key(key, fresh, serial)


def compliant_key_for_overlong(key: str, serial: int | None = None) -> str:
    """把超长键（>KEY_MAX_LEN）改写为现行公式的合规键（≤300，MM6-03）。

    - 键尾可解析为历史消歧后缀形态（``base-<12hex>[-serial]``）时：按
      **现行公式**重算——base 前缀截断、尾后缀原样保留（``_suffixed_
      disambig_key`` 形态）。迁移目标因此与重导管线的截断候选键一致，
      迁移后的行重导继续走更新路径（与 MM6-04 的沿用链衔接）。
    - 其余超长键（非消歧形态的历史来源键）：整体作 base、键全文的
      sha256 前 12 位作后缀（确定性、可重算），截断拼接。
    - serial 供迁移的目标键碰撞重试（与导入侧 serial 重试同形态）。

    单键不可判定性（r9 夜扫 b12·F3-37）：``base`` 尾段的 12hex 也可能只是
    来源键内容里恰好出现的字符，此时按历史形态截断会让「仅第 288 位之后
    不同」的两条键折叠到同一目标。content_id 不在键里，单键无从证明——
    迁移层改用 :func:`fresh_key_for_overlong` 消解该折叠（见
    ``db.migrate_overlong_keys``）；本函数保留历史形态，MM6-04 沿用链不变。

    len(key) ≤ KEY_MAX_LEN 时原样返回（幂等守卫，调用方不应依赖）。
    """
    if len(key) <= _DISAMBIG_KEY_MAX_LEN:
        return key
    match = _LEGACY_DISAMBIG_TAIL_RE.match(key)
    if match is not None:
        retry = int(match.group("serial")) if serial is None and match.group("serial") else serial
        return _suffixed_disambig_key(
            match.group("base"), match.group("suffix"), retry)
    return fresh_key_for_overlong(key, serial)




def _known_rows(index: dict[str, object], key: str) -> tuple[Article, ...]:
    """按库内键取候选行（兼容单值 dict 与「同键多行」分组 dict）。

    r9 夜扫 b04·F3-35：``known_by_key`` 原先用 setdefault 只保留每个键的首行，
    同键其余行的「同键是否同一文献」判定永远不参与，本应走更新路径的记录被
    误判键冲突、加后缀成新行。索引改为 key -> 行列表；本函数把两种形态归一
    （既有调用/测试仍可传 dict[str, Article]）。
    """
    value = index.get(key)
    if value is None:
        return ()
    if isinstance(value, Article):
        return (value,)
    return tuple(value)  # type: ignore[arg-type]


def _known_row(index: dict[str, object], key: str) -> Article | None:
    """按库内键取**首选**行（首个活动行；无活动行时取首行），无则 None。"""
    rows = _known_rows(index, key)
    for row in rows:
        if not getattr(row, "is_duplicate_of", None):
            return row
    return rows[0] if rows else None


def _known_confirms(index: dict[str, object], key: str, art: Article) -> bool:
    """该键下的**任一行**是否与本条记录确认为同一文献（b04·F3-35）。"""
    return any(_key_merge_confirmed(row, art) for row in _known_rows(index, key))


def _canonical_known_key(index: dict[str, object], key: str) -> str:
    """库内键按 is_duplicate_of 链解析到「筛选可见」的保留键（b04·F3-36）。

    重复标记行（标题重复复审把别的成员定为 keeper 后留下的旧行）在筛选/
    进度里不可见；本批记录若沿用它的键，刷新会写进不可见行、keeper 永远
    陈旧。链解析到无标记的保留行；环/缺行时返回原位（保守：不改身份）。
    """
    seen: set[str] = set()
    current = key
    while current and current not in seen:
        seen.add(current)
        rows = _known_rows(index, current)
        if not rows:
            return current
        nxt = getattr(rows[0], "is_duplicate_of", None)
        if not nxt:
            return current
        current = nxt
    return key


def _disambiguation_key(
    key: str, art: Article, occupied: set[str],
    known_by_key: dict[str, object],
) -> str:
    """为冲突键生成确定性消歧键：键 + "-" + sha256(键|稳定内容标识)[:12]。

    总长受 _DISAMBIG_KEY_MAX_LEN（300）约束：base 超 287 时拼接前截断
    （G-02 死锁修复；≤287 的键生成结果与历史公式逐字节一致）。

    候选键探测按**历史公式优先**（MM6-04）：base 超 287 时先用完整 base
    按修复前公式 ``base + "-" + suffix``（不截断，可达 301-313 字符）探测
    ``known_by_key``——库内持修复前 313 消歧键的同一文献重导时命中并沿用
    （走 upsert 更新而非再插新行），修复前「截断候选 ≠ 库内旧键 → 重导
    新增一行」的断链不再发生；未命中才用截断键。serial 重试形态同法。

    后缀命中**库内同一文献的既往消歧行**（_key_merge_confirmed 成立）则
    直接沿用——重导同一文件时后缀与首导一致，走 upsert 更新而非再插新行
    （重导幂等；复审 #2/#9 场景的跨批次稳定性）。仍冲突时按 serial 递增。
    """
    suffix = hashlib.sha256(
        f"{key}|{_stable_content_id(art)}".encode("utf-8")
    ).hexdigest()[:12]
    candidate = _suffixed_disambig_key(key, suffix)
    # MM6-04：历史公式（完整 base 拼接、不截断）候选先行探测。base ≤287
    # 时历史公式与现行公式逐字节一致（legacy == candidate），探测自然
    # 跳过——短键管线形态不变（R2）。
    legacy = _legacy_disambig_candidate(key, suffix)
    if legacy != candidate:
        # b04·F3-35：同键多行时逐行探测，任一行是同一文献即沿用。
        if _known_confirms(known_by_key, legacy, art):
            return legacy  # 库内持修复前超长消歧键的同一文献：沿用走更新路径
    if _known_confirms(known_by_key, candidate, art):
        return candidate  # 同一文献首导时的消歧键：沿用走更新路径
    serial = 2
    while candidate in occupied:
        candidate = _suffixed_disambig_key(key, suffix, serial)
        legacy = _legacy_disambig_candidate(key, suffix, serial)
        if legacy != candidate:
            if _known_confirms(known_by_key, legacy, art):
                return legacy  # serial 形态的历史键同理沿用
        serial += 1
    return candidate


def _legacy_disambig_candidate(key: str, suffix: str, serial: int | None = None) -> str:
    """修复前（G-02 之前）的消歧键公式：完整 base 拼接、不截断。

    base ≤287 时与 :func:`_suffixed_disambig_key` 逐字节一致；base ≥288
    时得到 301+ 字符的历史形态（MM6-04 探测/迁移的兼容口径）。
    """
    return f"{key}-{suffix}" if serial is None else f"{key}-{suffix}-{serial}"


def _is_generated_key_article(art: Article) -> bool:
    """是否为无来源 Key 的内部生成键（auto-*）记录。

    解析器对无 Key 行写入 raw["_generated_key"]=True；库内旧行以
    "auto-" 前缀识别（2.1.3 及更早的行没有该 raw 标记）。
    """
    raw = art.raw if isinstance(art.raw, dict) else {}
    return bool(raw.get("_generated_key")) or art.zotero_key.startswith("auto-")


def _content_match_key(art: Article) -> tuple[str, str, str, object]:
    """内容匹配键（R6-D2 方案2 + R6-D4 名的区分度）：标题+姓氏+名+年份。"""
    year = art.year
    if year is not None:
        try:
            year = int(year)
        except (TypeError, ValueError):
            year = str(year).strip()
    return (_norm_title(art.title), _first_author_token(art.authors),
            first_author_given_names(art.authors), year)


def stabilize_conflicting_keys(
    articles: list[Article],
    pairs: list[DuplicatePair],
    *,
    known: list[Article] | None = None,
    warnings: list[str] | None = None,
) -> list[tuple[str, str]]:
    """为"键相同但未合并"的条目就地生成消歧键，返回 (旧键, 新键) 列表。

    - 从 pairs 中 method 为 exact_doi/exact_key 的事件按下标重建合并组
      （fuzzy/exact_key_conflict 候选对不参与组重建，但键会同步刷新）；
    - **组保留键全集进占用集**（复审 #2/#9）：每个精确组按组根顺序决策，
      组代表保留原键，组内每个成员的字面键只要不与其他组/库内冲突都
      计入占用集——两个不同组各有一成员持同一字面键时，后到组的该成员
      加确定性后缀，绝不互相覆盖；
    - **成员消歧加后缀而非改名为组键**（复审 #9）：被其他组占用或与库内
      同键条目冲突的成员，后缀自己的键成为独立行（由 is_duplicate_of
      标记），不再坍缩到组代表的键上覆盖代表行内容；
    - **生成键身份连续**（R6-D2 方案2，R1 铁律；评审 R1 返修·FB1/FB3）：
      无来源 Key 的记录入库前在库内既有行中匹配（不看键形），优先级为
      raw["_fallback_id"]（字节相同文件的同一行）→ content_hash（2.1.3
      起即持久化的 sha1(doi|title)，不受 authors 缺失/年份抽取口径漂移
      影响）→（规范化标题+首作者姓氏+年份）。命中沿用库内键走 UPDATE
      路径；与库内行同组合并的生成键成员同样沿用库内键。既有库主键
      永不重写。r8 补充：内容层的同内容键**逐候选尝试**（首个 DOI 冲突
      的库内行跳过后试同键其他行，#3）；入批 DOI 已属于另一条库内行时
      不沿用内容层命中的目标（以 DOI 归属为准并显式警告，#2）。
    - **沿用库内键的字段保留（r8 #1/#7/#13）**：combined 与分离两条
      沿用路径上，本批缺失的字段（doi/authors/year/journal/url/abstract）
      保留库内非空值并显式警告——沿用的语义是「同一文献的元数据更新」，
      绝不让稀疏重导把库内元数据清空；回填 DOI 后按同公式重算
      content_hash。
    - ``warnings``（可选出参）：收集需向用户显式提示的事件——多条本批
      记录内容匹配到同一库内行（后写覆盖前写，R3 显式警告不改变行为）、
      库内行缺作者而本批补全元数据（FB2/FB5）、沿用库内键时的字段保留
      提示（r8 #1/#7/#13）。
    """
    n = len(articles)
    uf = _UnionFind(n)
    for pair in pairs:
        if pair.method in ("exact_doi", "exact_key") and 0 <= pair.kept_index < n and 0 <= pair.dup_index < n:
            uf.union(pair.kept_index, pair.dup_index)

    def _warn(message: str) -> None:
        # 去重：同一事件经不同路径（预扫描/组循环）只提示一次
        if warnings is not None and message not in warnings:
            warnings.append(message)

    def _metadata_completion_note(key: str, db_art: Article, art: Article) -> None:
        """库内行缺作者而本批记录带作者：按元数据补全处理并显式警告（FB2）。"""
        if not _first_author_token(db_art.authors) and _first_author_token(art.authors):
            _warn(
                f"库内行 {key} 缺作者，本批导入补全了该行元数据"
                "（同一文献，保留键走更新路径）"
            )

    def _metadata_replacement_note(key: str, db_art: Article, art: Article) -> None:
        """并入库内行时该行的非空元数据会被本批值改写：显式列出改动（评审 R2）。

        exact_doi 组把本批记录并入库内行后，upsert 用本批值覆盖该行的
        title/authors/year（`_preserve_library_metadata` 只补空字段）——库内行
        与本批记录内容不同（同 DOI 但题名/作者/年可证不同）时，用户必须知道
        另一篇文献的元数据将被替换，而不是只收到一句"某个键未被沿用"。
        """
        changes: list[str] = []
        if (_norm_title(db_art.title) and _norm_title(art.title)
                and _norm_title(db_art.title) != _norm_title(art.title)):
            changes.append(f"title {db_art.title!r} → {art.title!r}")
        if (_first_author_token(db_art.authors) and _first_author_token(art.authors)
                and not _first_authors_compatible(db_art, art)):
            changes.append(f"authors {db_art.authors!r} → {art.authors!r}")
        if not years_compatible(db_art.year, art.year):
            changes.append(f"year {db_art.year} → {art.year}")
        if changes:
            _warn(
                f"库内行 {key} 将按本批记录改写元数据（同一 DOI 但内容不同）："
                f"{'；'.join(changes)}——请人工核对是否同一文献"
            )

    def _preserve_library_metadata(key: str, db_art: Article, art: Article) -> None:
        """沿用库内键走更新路径时，本批缺失的字段保留库内非空值（r8 #1/#7/#13）。

        生产调用点（cli/living_review）均为 combined 形态（known 在 articles
        内），字段保留曾只写在 ``j is None`` 分离分支里（死代码）：稀疏重导
        （同键同题但缺 AU/PY/JO/DOI 的记录）经 upsert 全列覆写把库内非空
        authors/year/journal/doi/abstract/url 清成空值且零警告。现同一保留
        逻辑在分离与 combined 两条沿用路径上生效：本批为空的字段回填库内
        既有值并显式警告，本批非空字段照常更新（合法的元数据补全/修正不
        受影响——R2：不得把稀疏更新变成拒绝）。

        回填 DOI 后按同公式重算 content_hash（r8 #13）：解析时按「无 DOI」
        算出的摘要与落库字段不一致，会使后续 content_hash 层身份匹配失效。

        保留集（评审 R3 收口加入 title）：doi/**title**/authors/year/journal/
        url/abstract。此前 title 不在集内，「库内 Real Title + 本批同 DOI 但
        无 TI」的重导会把库内标题清成空串且无任何提示（实测 title=''、
        stderr 空）——标题是文献最基本的身份字段，缺失时必须保留库内值。
        item_type/source_format/raw_json 仍由 upsert 全列覆写（「RIS 全字段行
        → 同 key 的稀疏 CSV」会把两者改写为 CSV 形态、raw_json 缩短），
        如实登记为残余。本批非空值一律优先，合法的元数据补全不受影响。
        """
        preserved: list[str] = []
        for field_name in ("doi", "title", "authors", "year", "journal", "url",
                           "abstract"):
            db_value = getattr(db_art, field_name, None)
            if db_value and not getattr(art, field_name, None):
                setattr(art, field_name, db_value)
                preserved.append(field_name)
        if preserved:
            _warn(
                f"沿用库内键 {key} 时，本批缺失的字段"
                f"（{', '.join(preserved)}）保留了库内既有值——"
                "请人工复核元数据是否需要更新"
            )
        # 题名按匹配键（剥首尾标点）入哈希，与解析器算 content_hash 的输入同一
        # 口径——入库题名保留来源标点后直接用 art.title 会算出不同的摘要
        fresh_hash = compute_content_hash(art.doi, normalize_title(art.title))
        if art.content_hash != fresh_hash:
            art.content_hash = fresh_hash

    known_by_key: dict[str, list[Article]] = {}
    if known:
        for art in known:
            # b04·F3-35：同键多行全部保留（不再 setdefault 丢弃后到行）——
            # 「同键是否同一文献」的裁决必须看该键的**全部**库内行，否则
            # 本应走更新路径的记录被误判键冲突、加后缀成新行。
            known_by_key.setdefault(art.zotero_key, []).append(art)
    known_ids = {id(art) for art in known or ()}

    # ---- 生成键身份匹配：沿用库内键，保持跨公式版本的身份连续 ----
    # 2.1.3 旧行的 authors 可能为空（CSV "Author" 列不映射，U2-P1）、年份
    # 取值口径不同（extract_year 括号/句末优先），故（标题+姓氏+年份）只是
    # 最后一级；content_hash 与 _fallback_id 不受两者影响（FB1/FB3）。
    fallback_index: dict[str, str] = {}   # raw["_fallback_id"] -> 库内键
    record_id_index: dict[str, str] = {}  # raw["_record_id"] -> 库内键（U2-P5）
    hash_index: dict[str, str] = {}       # content_hash -> 库内键
    doi_index: dict[str, str] = {}        # 规范化身份 DOI -> 库内键（r8 #2 归属检查）
    # 期刊样式 DOI 不进归属索引：它不是文章身份，库内多行持有同一整刊 DOI
    # 是来源元数据形态，不能据此把记录改挂到「另一条库内行」或触发
    # _metadata_replacement_note 的同一 DOI 改写提示（r17）。
    # 内容键 -> 库内键全集（r8 #3：首个候选 DOI 冲突时试同键其他行）
    content_index: dict[tuple[str, str, str, object], list[str]] = {}
    # b04·F3-36：身份索引优先登记**未标记重复**的库内行。标题重复复审把后
    # 导入成员定为 keeper 后，先导入的重复标记行因 import_order 靠前而首见，
    # 重导的无来源键记录沿用该行 → 刷新写进筛选不可见的行、keeper 元数据
    # 永远陈旧。两遍构建：先活动行（每层 setdefault 首见），再重复标记行
    # 兜底——库里只有重复标记行时仍走沿用路径（零新增行，行为不变）。
    # 重复标记来自 Article 的 is_duplicate_of 字段（list_articles 填充）。
    ordered_known = [
        art for art in (known or ())
        if not getattr(art, "is_duplicate_of", None)
    ] + [
        art for art in (known or ())
        if getattr(art, "is_duplicate_of", None)
    ]
    for art in ordered_known:
        key_text = art.zotero_key
        raw = art.raw if isinstance(art.raw, dict) else {}
        record_id = str(raw.get("_record_id") or "").strip()
        if record_id:
            record_id_index.setdefault(record_id, key_text)
        fallback_id = str(raw.get("_fallback_id") or "").strip()
        if fallback_id:
            fallback_index.setdefault(fallback_id, key_text)
        if art.content_hash:
            hash_index.setdefault(art.content_hash, key_text)
        doi_text = _identity_doi(art.doi)
        if doi_text:
            doi_index.setdefault(doi_text, key_text)
        match_key = _content_match_key(art)
        if match_key[0]:  # 空标题不参与内容匹配（空标题无区分度）
            bucket = content_index.setdefault(match_key, [])
            if key_text not in bucket:
                bucket.append(key_text)
    key_positions: dict[str, int] = {}
    for i, art in enumerate(articles):
        key_positions.setdefault(art.zotero_key, i)

    def _match_legacy_key(art: Article) -> str | None:
        """按分层在库内既有行中匹配旧身份，返回库内目标键；无命中返回 None。

        层级：raw["_record_id"]（内容稳定、含 #N occurrence，不随文件字节
        漂移——U2-P5/#18 的重导出零新增）→ raw["_fallback_id"]（v2.1.3
        逐字一致形态，字节相同文件的同一行）→ content_hash（2.1.3 起持久
        化，不受 authors 缺失/年份口径漂移影响；复审 D2 回归修复：哈希命中
        **必须叠加首作者兼容门**——content_hash 只含 doi|title，同题不同
        作者会命中，直接沿用会把 2.1.3 的同题坍缩重新引入；不兼容时显式
        警告并落后续层，绝不静默沿用。r8 复审：双方年份均明确且不同时同样
        不静默沿用（沿用会使新记录继承旧记录挂同一键上的筛选决策）；
        _fallback_id/_record_id 层不设年份门（FB3 年份抽取口径漂移验收
        依赖同文件行沿用）→（规范化标题+首作者姓氏+名+年份；r8 #3：该键
        的全部库内行按序尝试，首个 DOI 冲突的候选跳过后继续试同键其他行，
        全部不可用才告警放弃）。
        """
        raw = art.raw if isinstance(art.raw, dict) else {}
        record_id = str(raw.get("_record_id") or "").strip()
        if record_id and record_id in record_id_index:
            return record_id_index[record_id]
        fallback_id = str(raw.get("_fallback_id") or "").strip()
        if fallback_id and fallback_id in fallback_index:
            return fallback_index[fallback_id]
        if art.content_hash and art.content_hash in hash_index:
            key_text = hash_index[art.content_hash]
            db_art = _known_row(known_by_key, key_text)
            if db_art is not None and not _first_authors_compatible(art, db_art):
                _warn(
                    f"记录与库内行 {key_text} 的内容哈希相同（标题一致），但首作者"
                    "不兼容，未沿用库内键（视为不同文献，各自成行）"
                )
            elif db_art is not None and not years_compatible(art.year, db_art.year):
                # r8 复审：双方年份均明确且不同 → 不静默沿用（沿用会使新记录
                # 继承旧记录挂同一键上的筛选决策，实测 2021 记录静默继承 2020
                # 的 include）。_fallback_id/_record_id 层不设此门（FB3 年份
                # 抽取口径漂移验收依赖同文件行沿用）。
                _warn(
                    f"记录与库内行 {key_text} 的内容哈希相同（标题一致），但年份"
                    f"不同（{db_art.year} ≠ {art.year}），未沿用库内键——请人工"
                    "核对是否同一文献（不自动继承既有筛选决策）"
                )
            else:
                return key_text
        doi_new = _identity_doi(art.doi)
        match_key = _content_match_key(art)
        for key_text in content_index.get(match_key, ()) if match_key[0] else ():
            # r8 #3：同内容键的全部库内行按序尝试——首个候选因 DOI 冲突或
            # 作者/年份不兼容不可用时，不再整桶放弃（空 DOI 的同内容行
            # 本可兼容沿用，曾被静默跳过导致新增第 3 行）。
            # b04·F3-35：键下可能有多行，逐行判定（不再只看首行）。
            for db_art in _known_rows(known_by_key, key_text):
                doi_known = _identity_doi(db_art.doi)
                if doi_known and doi_new and doi_known != doi_new:
                    continue  # DOI 冲突：该库内行是另一文献，试同键其他行
                if (_first_authors_compatible(art, db_art)
                        and years_compatible(art.year, db_art.year)):
                    return key_text
        if match_key[0] and content_index.get(match_key):
            _warn(
                f"记录与库内行 {content_index[match_key][0]} 的标题/作者/年份匹配"
                "层命中但身份不兼容，未沿用库内键（视为不同文献，各自成行）"
            )
        return None

    adopted_targets: dict[str, list[int]] = {}  # 库内键 -> 命中的本批下标
    # （review67 L-08：此处原有一个 seen_doi 集合，注释声称承担 r8 #2 的跨行
    # DOI 归属检查，实际定义后从未被读取——该检查由 doi_index/_doi_owned_
    # elsewhere 与下方 final_doi_owner 扫描承担。死状态已删。）

    def _doi_owned_elsewhere(art: Article, target: str) -> str | None:
        """入批 DOI 是否已属于**另一条**库内行或本批已接受的其他键（r8 #2）。

        生成键路径与来源键路径共用同一守卫：带来源键的记录（ID K1）此前
        完全绕过检查，库内 K1 无 DOI、K2 持 10.1/x 时仍把 DOI 写进 K1 →
        两行同 DOI 且零警告（评审 R2）。返回归属键或 None。
        """
        doi_new = _identity_doi(art.doi)
        if not doi_new:
            return None
        owner = doi_index.get(doi_new)
        if owner is not None and owner != target:
            return owner
        return None

    def _warn_doi_owner(target: str, owner: str) -> None:
        _warn(
            f"记录的 DOI 已属于库内另一行 {owner}，键 {target} 未被采用为该"
            "记录的身份（以 DOI 归属为准，请人工核对是否同一文献）"
        )

    for i, art in enumerate(articles):
        if not _is_generated_key_article(art):
            continue
        if id(art) in known_ids:
            # 评审 R2 返修·FB-A/FB-C：库内旧行（auto-* 同样命中
            # _is_generated_key_article）不参与本批身份匹配——它们经
            # hash/content 索引与自身或彼此互相命中时，会被计入
            # adopted_targets（把库内行当"本批记录"误报坍缩警告：1 旧 +
            # 1 新报"本批 2 条"、库内两条同哈希行 + 无关导入也告警），
            # 且形成与 exact_pairs 无关的阴影合并组。仅本批（非库内）
            # 生成键记录需要沿用库内键。
            continue
        target = _match_legacy_key(art)
        if target is None:
            continue
        # b04·F3-36：身份索引命中重复标记行时改挂其 keeper（链解析）——重导
        # 刷新写进筛选可见的保留行，keeper 元数据不再长期陈旧；标记行本身
        # 保持原样。无标记（常态）时该解析恒等，行为不变。
        target = _canonical_known_key(known_by_key, target)
        db_art = _known_row(known_by_key, target)
        if db_art is not None:
            doi_known, doi_new = _identity_doi(db_art.doi), _identity_doi(art.doi)
            if doi_known and doi_new and doi_known != doi_new:
                continue  # DOI 冲突：不同文献，不沿用库内键
            owner = _doi_owned_elsewhere(art, target)
            if owner is not None:
                # r8 #2：入批 DOI 已属于另一条库内行时不沿用本目标，由 DOI
                # 相等的 exact 证据把记录链到归属行（与 Web prepare 同一
                # 身份选择）。归属行元数据将被本批改写时显式列出改动。
                _warn_doi_owner(target, owner)
                owner_art = _known_row(known_by_key, owner)
                if owner_art is not None:
                    _metadata_replacement_note(owner, owner_art, art)
                continue            # 评审 R2 返修·FB-B：content/_fallback 分层命中沿用库内键且库行
            # 缺作者时，同样发"元数据补全"警告（与来源键路径同一口径，
            # 不静默改写库行 authors）。
            _metadata_completion_note(target, db_art, art)
        # 记账所有命中（含 _fallback_id 层）：不同分层（同文件行 vs 哈希/
        # 内容）仍可能命中同一库内行，坍缩警告按目标键计数（FB5）——
        # 只统计本批命中（库内行已在上面跳过）。
        adopted_targets.setdefault(target, []).append(i)
        j = key_positions.get(target)
        if j is not None and j != i:
            # 库内行同在本列表（combined 调用形态）：并组，走更新路径
            uf.union(j, i)
        elif j is None:
            # 分离传参形态（known 不在 articles 内）：直接沿用库内键。
            # r8 #1/#7/#13：沿用的语义是「同一文献的元数据更新」——本批
            # 为空的字段保留库内非空值并显式警告，交人工复核；回填 DOI
            # 后重算 content_hash。
            db_art = _known_row(known_by_key, target)
            if db_art is not None:
                _preserve_library_metadata(target, db_art, art)
            art.zotero_key = target
    for target, hits in adopted_targets.items():
        if len(hits) > 1:
            # 多条本批记录匹配到同一库内行：保留 2.1.3 的坍缩语义（不新增
            # 行，满足零新增行验收），但必须显式警告后写覆盖前写（R3）。
            _warn(
                f"本批 {len(hits)} 条记录内容匹配到同一库内行 {target}："
                "后写将覆盖前写（沿用旧版坍缩语义，零新增行）；"
                "若非同一文献请人工核对"
            )

    # ---- 组键决策：保留键全集进占用集 + 确定性后缀 ----
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)

    occupied: dict[str, int] = {}  # 最终保留键（含成员保留键全集）-> 组根下标
    final_key: dict[int, str] = {}  # 组根下标 -> 最终键
    renames: list[tuple[str, str]] = []
    for root in sorted(groups):
        rep = articles[root]
        key = rep.zotero_key
        # b04·F3-35：同键多行时不再只看首行——该键下**任一行**与本组代表
        # 确认为同一文献即保留原键走更新路径（此前首行不兼容就整键判冲突，
        # 本应更新的记录被加后缀成新行）。库内已有确认行时，即使该键已被
        # 本批先到组占用也按「同一文献的更新」处理：库内每个键只可能有一
        # 物理行，两组合写同一行正是更新语义（真实库中该形态只在此处由
        # 对同一键的重复行构造得出；不同文献的键冲突仍走下方改名）。
        known_rows = known_by_key.get(key)
        confirmed_known = bool(known_rows) and _known_confirms(known_by_key, key, rep)
        if (known_rows and not confirmed_known) or (key in occupied and not confirmed_known):
            # 与库内同键条目冲突，或被本批先到组占用：加确定性后缀
            chosen = _disambiguation_key(key, rep, set(occupied), known_by_key)
            renames.append((key, chosen))
            rep.zotero_key = chosen
        else:
            chosen = key
            if known_rows:
                # 与库内同键条目兼容（同一文献）保留原键：库行缺作者时
                # 本批元数据补全，显式警告（FB2）
                preferred = _known_row(known_by_key, key)
                if preferred is not None:
                    _metadata_completion_note(key, preferred, rep)
        occupied[chosen] = root
        final_key[root] = chosen

        for i in groups[root]:
            if i == root:
                continue
            art = articles[i]
            if (_is_generated_key_article(art) and id(articles[root]) in known_ids
                    and id(art) not in known_ids):
                # 生成键成员并入**库内行**为根的组（DOI/内容匹配）：沿用
                # 库内键走更新路径（身份连续，不计入消歧清单）。库内行自身
                # 绝不改键（R1：既有库主键永不重写）。
                #
                # b04·F3-36：组长是「已标重复」的库内行（标题重复复审把后导
                # 入成员定为 keeper 后留下的旧行）时，沿用的键必须链解析到
                # 其 keeper——否则刷新写进筛选不可见的行、keeper 元数据永远
                # 陈旧。无标记（常态）时解析恒等，行为不变。
                adopt_key = _canonical_known_key(known_by_key, final_key[root])
                if adopt_key != art.zotero_key:
                    art.zotero_key = adopt_key
                # r8 #1/#7/#13（combined 形态）：沿用库内键走更新路径时，
                # 本批缺失的字段保留库内非空值（否则 upsert 全列覆写把库内
                # authors/year/journal/doi 清空且零警告）。
                db_keep = _known_row(known_by_key, art.zotero_key)
                if db_keep is not None and db_keep is not art:
                    _preserve_library_metadata(art.zotero_key, db_keep, art)
                continue
            # 以下两种情况必须改名，否则 upsert 主键会覆盖别的行：
            # 1) 本条目的字面键被批内其他合并组占用为保留键；
            # 2) 本条目的字面键在库内（known）对应的是"另一篇文献"（DOI/
            #    标题/作者冲突）。库内同键若与本条目是同一文献，则保留成员
            #    原键：upsert 走既有行的更新路径，重复关系由 is_duplicate_of
            #    标记表达。改名一律加后缀成为独立行，绝不改名为组键。
            keeper = occupied.get(art.zotero_key)
            db_art = _known_row(known_by_key, art.zotero_key)
            occupied_elsewhere = (
                (keeper is not None and keeper != root)
                or (bool(known_by_key.get(art.zotero_key))
                    and not _known_confirms(known_by_key, art.zotero_key, art))
            )
            if occupied_elsewhere:
                new_key = _disambiguation_key(
                    art.zotero_key, art, set(occupied), known_by_key)
                renames.append((art.zotero_key, new_key))
                art.zotero_key = new_key
                occupied[new_key] = root
            else:
                # 保留自己的键：重复成员单独成行，由 is_duplicate_of 标记；
                # 该键计入本组保留键全集，阻止后续组再占用。
                if db_art is not None:
                    # 与库内同键条目兼容保留原键（更新路径）：库行缺作者时
                    # 本批元数据补全，显式警告（FB2）
                    _metadata_completion_note(art.zotero_key, db_art, art)
                    if id(art) not in known_ids and db_art is not art:
                        # r8 #1/#7/#13（combined 形态，来源键路径）：本批
                        # 成员保留库内同键（同一文献，upsert 走更新路径），
                        # 本批缺失的字段保留库内非空值，不被全列覆写清空。
                        _preserve_library_metadata(art.zotero_key, db_art, art)
                occupied.setdefault(art.zotero_key, root)

    # ---- r8 #2（来源键路径收口，评审 R2）：库内两行同 DOI 的静默形态 ----
    # 带来源键的记录（ID K1）不经过上面的生成键身份匹配，其 DOI 写入由
    # 键级合并 + upsert 完成——库内 K1 无 DOI、K2 持 10.1/x 时插入同 DOI
    # 记录，K1 被 exact_key 更新后与 K2 同 DOI（K2 未被 exact_doi 并组，
    # 因为库内行参与列表且 K2 的 DOI 与本批未标记冲突），零警告。此处按
    # 最终键域统一检查：同一 DOI 落到了两行且无 is_duplicate_of 关系时，
    # 显式警告并点名两行（不改变合并/更新行为——R2：不以拒绝替代提示；
    # 该形态与 Web prepare 的 by_doi 归属选择的分叉在此披露，人工可复核）。
    final_doi_owner: dict[str, str] = {}
    for key_text, rows in known_by_key.items():
        for db_art in rows:
            doi_known = _identity_doi(db_art.doi)
            if doi_known and id(db_art) in known_ids:
                final_doi_owner.setdefault(doi_known, key_text)
    # 已由精确证据打成重复的行（dup_key -> kept_key）：DOI 重复是正常结构
    # （同一论文的两个来源各一行），不是 #2 的静默缺陷。
    duplicate_targets = {
        pair.dup_key: pair.kept_key for pair in pairs
        if pair.method in ("exact_doi", "exact_key") and pair.dup_key != pair.kept_key
    }
    for i, art in enumerate(articles):
        if id(art) in known_ids:
            continue
        doi_new = _identity_doi(art.doi)
        if not doi_new:
            continue
        owner = final_doi_owner.get(doi_new)
        if owner is None:
            final_doi_owner[doi_new] = art.zotero_key
            continue
        if owner == art.zotero_key:
            continue
        # 评审 R3：只在两条都是**非重复主行**时告警——同一论文的两个来源
        # （PubMed K1 + Embase K2 同 DOI）由 exact_doi 打成 is_duplicate_of
        # 属正常结构；逐条告警会把真问题淹没在噪音里（实测同一文件 4 条
        # 同 DOI 记录曾产生 3 条一模一样的假警告）。
        if (duplicate_targets.get(art.zotero_key) == owner
                or duplicate_targets.get(owner) == art.zotero_key):
            continue
        _warn(
            f"库内行 {owner} 已持有 DOI {doi_new}，本批记录以 {art.zotero_key} "
            "入库并写入同一 DOI——两行均为非重复主行（本记录按来源键定为"
            "另一文献，与 Web 导入按 DOI 归属的选择不同）请人工核对"
        )

    # 同步全部配对的键（含 fuzzy/exact_key_conflict 候选对）。改名后自指的
    # 配对（双方归一到同一键，如同键同 DOI 的自然坍缩/生成键沿用库内键）
    # 从清单剔除：它们不产生标记，留下只会让"精确重复 N"与"重复标记 N"
    # 两条口径失真（复审 #9：自指配对曾使重复标记被静默跳过且无迹可查）。
    refreshed: list[DuplicatePair] = []
    for pair in pairs:
        if 0 <= pair.kept_index < n:
            pair.kept_key = articles[uf.find(pair.kept_index)].zotero_key
        if 0 <= pair.dup_index < n:
            pair.dup_key = articles[pair.dup_index].zotero_key
        both_indexed = 0 <= pair.kept_index < n and 0 <= pair.dup_index < n
        if not (both_indexed and pair.kept_key == pair.dup_key):
            refreshed.append(pair)
    pairs[:] = refreshed
    return renames
