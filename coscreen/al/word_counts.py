"""每段文本只分一次词：记住文本里出现过的词和各出现几次，之后的排序只用记住的结果。

排序模式每次重排都把全部文献重新分词、重新向量化；分词占了九成以上的时间
（10 万条文献一次约 90 秒），而分词只取决于文本本身。这里把分词的结果按文本
记住。

:data:`WordCounts` 把一组文本记成几个平铺的数组：每段文本里出现过的词（按在
文本里第一次出现的先后）和各出现几次。词的编号见各个来处的说明；
:attr:`WordCounts.alphabetical` 给出词的字母顺序（排序模式的词表按它排）。

本模块只整理数组，不做任何计算；怎么用见 :mod:`coscreen.al.rank_from_counts`。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

import numpy as np

__all__ = ["WordCounts"]


class WordCounts:
    """一组文本各自出现过的词和次数。

    属性：

    - ``n``：文本数；
    - ``starts``：``n + 1`` 个位置，第 i 段文本的词在 ``terms`` 的
      ``starts[i]`` 到 ``starts[i + 1]`` 之间；
    - ``terms``：每个词的编号；
    - ``counts``：这个词在这段文本里出现几次；
    - ``size``：编号的最大值加一（编号不一定是连着的）。

    同一段文本里词只记一次，位置按它在文本里第一次出现的先后。空文本不占位置。
    """

    def __init__(self, starts: np.ndarray, terms: np.ndarray, counts: np.ndarray,
                 size: int, alphabetical: np.ndarray | None = None,
                 order: Callable[[], np.ndarray] | None = None) -> None:
        self.n = len(starts) - 1
        self.starts = starts
        self.terms = terms
        self.counts = counts
        self.size = size
        #: 现算的那份带着每个编号对应的词；从文件读出来的不带（词留在文件里）。
        self.words: list[str] | None = None
        self._alphabetical = alphabetical
        self._order = order

    @classmethod
    def of_sequences(cls, terms_of_text: Iterable[Sequence[str]]) -> WordCounts:
        """现算：每段文本的词按出现的先后给出。词的编号按第一次出现的先后分配。"""
        ids: list[int] = []
        counts: list[float] = []
        starts: list[int] = [0]
        known: dict[str, int] = {}
        for terms in terms_of_text:
            seen: dict[str, list] = {}
            for term in terms:
                entry = seen.get(term)
                if entry is None:
                    index = known.get(term)
                    if index is None:
                        index = known[term] = len(known)
                    entry = seen[term] = [index, 0.0]
                entry[1] += 1.0
            for index, count in seen.values():
                ids.append(index)
                counts.append(count)
            starts.append(len(ids))
        words = list(known)
        counted = cls(
            np.array(starts, dtype=np.int64), np.array(ids, dtype=np.int64),
            np.array(counts, dtype=np.float64), len(words),
            alphabetical=np.array(sorted(range(len(words)), key=words.__getitem__),
                                  dtype=np.int64))
        counted.words = words
        return counted

    @property
    def alphabetical(self) -> np.ndarray:
        """出现的词的编号，按词的字母顺序排好（第一次要用的时候才去查）。"""
        if self._alphabetical is None:
            if self._order is None:
                raise RuntimeError("这份词数的编号不是按字母顺序排的，查不到词的字母顺序")
            self._alphabetical = self._order()
        return self._alphabetical

    def entries(self, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """给定几段文本（按给出的先后）：它们的词在平铺数组里的位置，以及每个位置属于第几段。"""
        lengths = self.starts[rows + 1] - self.starts[rows]
        owner = np.repeat(np.arange(len(rows)), lengths)
        place = np.arange(int(lengths.sum())) - np.repeat(np.cumsum(lengths) - lengths, lengths)
        return np.repeat(self.starts[rows], lengths) + place, owner

    def take(self, rows: np.ndarray) -> WordCounts:
        """只取这几段文本（按给出的先后）的一份词数；词的编号不变。"""
        entry, _ = self.entries(rows)
        starts = np.zeros(len(rows) + 1, dtype=np.int64)
        np.cumsum(self.starts[rows + 1] - self.starts[rows], out=starts[1:])
        return WordCounts(starts, self.terms[entry], self.counts[entry], self.size,
                          alphabetical=self._alphabetical, order=self._order)

    def in_first_appearance_order(self) -> WordCounts:
        """同样几段文本的词数，词的编号改成按它们在这里第一次出现的先后（从 0 起）。

        主题聚类的相似度矩阵按这个编号给列排序；这份词数没有字母顺序可查。
        """
        if len(self.terms):
            words, first = np.unique(self.terms, return_index=True)
            numbering = np.empty(self.size, dtype=np.int64)
            numbering[words[np.argsort(first, kind="stable")]] = np.arange(len(words))
            return WordCounts(self.starts, numbering[self.terms], self.counts, len(words))
        return WordCounts(self.starts, self.terms, self.counts, 0)
