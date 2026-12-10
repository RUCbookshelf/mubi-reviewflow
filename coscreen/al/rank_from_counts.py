"""在记住的词数上重排：和 :meth:`coscreen.al.ranker.ActiveLearningRanker.rank` 同样的
算式、同样的加法次序，只是每段文本的分词不再重做，逐条循环换成整批数组运算。

给定相同的输入，每个分数、结果的每个字段都与原来的算法逐位相同。为此这里照着
原来的写法做三件事：

- **求和的次序照旧**：一段文本的词按第一次出现的先后，训练文献按传入的先后。
  原来用 :func:`sum` 求的地方（:func:`_sum_along_rows`，和它在运行的这个 Python 上
  的做法一样），原来用 ``+=`` 求的地方逐项累加；
- **对数和指数就用原来的** :mod:`math` 函数逐个算（:func:`log_each`、
  :func:`exp_each`）：数组的版本在个别输入上可能差最后一位，这里不冒这个险；
- **支持向量机**仍交给原来那个分类器，只是把每段文本的向量直接拼成它要的稀疏
  矩阵，省掉分词和逐条向量化。

需要 numpy；``svm``/``cjk`` 预设另需 scipy（随 :mod:`coscreen.al.svm` 延迟导入）。
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from coscreen.al.features import TfidfVectorizer
from coscreen.al.ranker import ActiveLearningRanker, RankingResult
from coscreen.al.strategies import query_order
from coscreen.al.word_counts import WordCounts

__all__ = ["exp_each", "log_each", "rank_from_counts", "tf_idf_values", "unit_values"]

#: 一段文本的词数相差不大的放在一起做成一张表；一张表最多这么多格。
_BAND_CELLS = 2_000_000

#: :func:`sum` 对一串浮点数是不是带补偿地累加（CPython 3.12 起是，以前是直接累加）。
#: 直接累加时这三项抵消为 0，带补偿时中间那一项留得下来。
_SUM_COMPENSATES = sum((1e16, 1.0, -1e16)) == 1.0


def log_each(values: np.ndarray) -> np.ndarray:
    """逐个求对数，每一个都和 :func:`math.log` 的结果逐位相同。"""
    return np.fromiter(map(math.log, values.tolist()), dtype=np.float64, count=len(values))


def exp_each(values: np.ndarray) -> np.ndarray:
    """逐个求指数，每一个都和 :func:`math.exp` 的结果逐位相同。"""
    return np.fromiter(map(math.exp, values.tolist()), dtype=np.float64, count=len(values))


def _bands(starts: np.ndarray, rows: np.ndarray) -> list[np.ndarray]:
    """把这几段文本按词数从少到多分成几组，每组做成一张表不超过 :data:`_BAND_CELLS` 格。"""
    lengths = starts[rows + 1] - starts[rows]
    order = np.argsort(lengths, kind="stable")
    ordered, lengths = rows[order], lengths[order]
    bands: list[np.ndarray] = []
    begin = 0
    for end in range(1, len(rows) + 1):
        if end == len(rows) or (end - begin + 1) * int(lengths[end]) > _BAND_CELLS:
            bands.append(ordered[begin:end])
            begin = end
    return bands


def _table(counts: WordCounts, band: np.ndarray, values: np.ndarray,
           dtype=np.float64) -> tuple[np.ndarray, np.ndarray]:
    """一组文本各自的值排成一张表（词数不够的补 0），以及表里每一格对应的词的位置。"""
    lengths = counts.starts[band + 1] - counts.starts[band]
    width = max(1, int(lengths.max()))
    owner = np.repeat(np.arange(len(band)), lengths)
    place = np.arange(int(lengths.sum())) - np.repeat(np.cumsum(lengths) - lengths, lengths)
    entry = np.repeat(counts.starts[band], lengths) + place
    table = np.zeros((len(band), width), dtype=dtype)
    table[owner, place] = values[entry]
    return table, entry


def _sum_along_rows(values: np.ndarray) -> np.ndarray:
    """沿表的每一行求和，结果和 :func:`sum` 对这一行浮点数的求法相同。

    带补偿的累加（Neumaier）：每加一项，把加不准的那点另记一笔，最后一起加上；
    记的那一笔自己是直接累加的。补在后面的 0 不改变结果。
    """
    running = np.cumsum(values, axis=1)
    if not _SUM_COMPENSATES:
        return running[:, -1]
    previous = np.zeros_like(running)
    previous[:, 1:] = running[:, :-1]
    lower = np.where(np.abs(previous) >= np.abs(values), (previous - running) + values,
                     (values - running) + previous)
    return running[:, -1] + np.cumsum(lower, axis=1)[:, -1]


def _running_total(terms: np.ndarray, first: float) -> np.ndarray:
    """沿表的每一行累加：((first + 第一项) + 第二项) + …，和原来的循环一样。"""
    table = np.empty((terms.shape[0], terms.shape[1] + 1))
    table[:, 0] = first
    table[:, 1:] = terms
    return np.cumsum(table, axis=1)[:, -1]


def unit_values(counts: WordCounts, weight: np.ndarray) -> np.ndarray:
    """每段文本的值各自除以自己（带补偿的）平方和的平方根，逐位等于 ``transform`` 的做法。"""
    unit = np.zeros_like(weight)
    for band in _bands(counts.starts, np.arange(counts.n, dtype=np.int64)):
        table, entry = _table(counts, band, weight)
        norm = np.sqrt(_sum_along_rows(table * table))
        owner = np.repeat(np.arange(len(band)), counts.starts[band + 1] - counts.starts[band])
        with np.errstate(divide="ignore", invalid="ignore"):
            unit[entry] = np.where(norm[owner] > 0.0, weight[entry] / norm[owner], 0.0)
    return unit


def tf_idf_values(counts: WordCounts, vectorizer: TfidfVectorizer,
                  fitted_rows: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """每段文本的词按这个分词设置算出的单位向量（词表外的词算 0），词表里每个词一列。

    词表照 ``vectorizer.fit`` 在 ``fitted_rows`` 这些文本上的做法建：出现在它们里的
    词、各出现在几段里，太常见的词不收，按字母顺序从 0 起编号。返回每个词位置的
    值、它所在的列（词表外的是 -1）、词表的大小；值逐位等于 ``fit_transform`` 的结果。
    """
    entry_fitted, _ = counts.entries(fitted_rows)
    frequency = np.bincount(counts.terms[entry_fitted], minlength=counts.size)
    present = counts.alphabetical[frequency[counts.alphabetical] > 0]
    present = present[frequency[present] <= vectorizer.max_df * len(fitted_rows)]
    size = len(present)
    column_of_term = np.full(counts.size, -1, dtype=np.int64)
    column_of_term[present] = np.arange(size)
    inverse = log_each((1 + len(fitted_rows)) / (1 + frequency[present])) + 1.0
    weight_of_term = np.zeros(counts.size)
    weight_of_term[present] = inverse

    column = column_of_term[counts.terms]
    inside = column >= 0
    base = (1.0 + log_each(counts.counts)) if vectorizer.sublinear_tf else counts.counts
    weight = np.where(inside, base * weight_of_term[counts.terms], 0.0)
    return unit_values(counts, weight), column, size


def _posterior(low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """``exp(high - logsumexp(low, high))``，两个对数值里的较大者放在前面算。"""
    top = np.where(low >= high, low, high)
    return exp_each(high - (top + log_each(exp_each(low - top) + exp_each(high - top))))


def _sparse_matrix(unit: np.ndarray, column: np.ndarray,
                   entry: np.ndarray, owner: np.ndarray, rows: int, size: int):
    """这几段文本的单位向量拼成稀疏矩阵：每行按词表的列号从小到大，和原来一样。"""
    from scipy.sparse import csr_matrix

    known = column[entry] >= 0
    entry, owner = entry[known], owner[known]
    kept = unit[entry] != 0.0
    entry, owner = entry[kept], owner[kept]
    order = np.lexsort((column[entry], owner))
    entry, owner = entry[order], owner[order]
    indptr = np.concatenate(([0], np.cumsum(np.bincount(owner, minlength=rows))))
    return csr_matrix((unit[entry], column[entry].astype(np.int32), indptr.astype(np.int64)),
                      shape=(rows, size))


def rank_from_counts(ranker: ActiveLearningRanker, counts: WordCounts,
                     ordered_keys: Sequence[str], train_keys: Sequence[str],
                     cand_keys: Sequence[str], y: list[int]) -> RankingResult:
    """:meth:`~coscreen.al.ranker.ActiveLearningRanker.rank` 的后半段，在记住的词数上做。

    ``counts`` 的第 i 段文本是 ``ordered_keys[i]`` 那条文献的训练文本，按排序器的
    分词设置（含 n-gram）数好的词；``train_keys``、``cand_keys``、``y`` 是原来那套
    划分。结果与原来逐位相同。
    """
    vectorizer = ranker._vectorizer if ranker._profile_conf is not None else TfidfVectorizer()
    row_of = {key: row for row, key in enumerate(ordered_keys)}
    rows_train = np.fromiter((row_of[key] for key in train_keys), dtype=np.int64,
                             count=len(train_keys))
    rows_cand = np.fromiter((row_of[key] for key in cand_keys), dtype=np.int64,
                            count=len(cand_keys))
    unit, column, size = tf_idf_values(counts, vectorizer, rows_train)
    entry_train, owner_train = counts.entries(rows_train)
    entry_cand, owner_cand = counts.entries(rows_cand)

    if ranker._classifier_kind == "svm":
        weights = ranker._balancer.compute(y) if ranker._balancer is not None else None
        ranker._classifier.fit(
            _sparse_matrix(unit, column, entry_train, owner_train, len(train_keys), size),
            y, sample_weight=weights)
        scores_list = ranker._classifier.predict_proba(
            _sparse_matrix(unit, column, entry_cand, owner_cand, len(cand_keys), size))
        scores = dict(zip(cand_keys, scores_list))
    else:
        alpha = 1.0 if ranker._classifier is None else ranker._classifier.alpha
        weights = (None if ranker._balancer is None
                   else np.asarray(ranker._balancer.compute(y), dtype=np.float64))
        inside = column >= 0
        labels = np.asarray(y, dtype=np.int64)
        class_count: list[float] = []
        log_probability: list[np.ndarray] = []
        for label in (0, 1):
            documents = labels == label           # 这一类里的训练文献
            if weights is None:
                class_count.append(float(np.count_nonzero(documents)))
            else:
                class_count.append(float(np.cumsum(weights[documents])[-1])
                                   if documents.any() else 0.0)
            chosen = documents[owner_train]       # 这些文献的词
            entries, owner = entry_train[chosen], owner_train[chosen]
            known = inside[entries]
            entries, owner, columns = entries[known], owner[known], column[entries][known]
            addend = unit[entries] if weights is None else unit[entries] * weights[owner]
            total = np.bincount(columns, weights=addend, minlength=size)
            # 原来按每个词第一次出现的先后把这些合计加起来
            seen, first = np.unique(columns, return_index=True)
            denominator = sum(total[seen[np.argsort(first)]].tolist()) + alpha * size
            log_probability.append(
                (log_each(total + alpha) - math.log(denominator)) if size else np.zeros(0))
        total_weight = class_count[0] + class_count[1]
        if total_weight <= 0.0:
            raise ValueError("sample_weight 全为零，无法拟合")
        priors = [math.log(count / total_weight) if count else -math.inf
                  for count in class_count]

        scores_of_row = np.empty(counts.n)
        for band in _bands(counts.starts, rows_cand):
            if not size:
                # 词表是空的：每条文献只剩先验那两项
                scores_of_row[band] = _posterior(np.full(len(band), priors[0]),
                                                  np.full(len(band), priors[1]))
                continue
            table, _ = _table(counts, band, unit)
            places, _ = _table(counts, band, column, dtype=np.int64)
            low = _running_total(table * log_probability[0][places], priors[0])
            high = _running_total(table * log_probability[1][places], priors[1])
            scores_of_row[band] = _posterior(low, high)
        scores = {key: float(scores_of_row[row_of[key]]) for key in cand_keys}

    n_include = sum(1 for label in y if label == 1)
    n_exclude = len(y) - n_include
    model_meta = ranker._model_meta(size, n_include, n_exclude)
    order = query_order(cand_keys, scores, ranker.strategy, ranker.seed)
    return RankingResult(
        order=order,
        scores=scores,
        strategy=ranker.strategy,
        seed=ranker.seed,
        n_labeled=len(train_keys),
        model_meta=model_meta,
    )
