"""排序模式在记住的词数上重排：结果必须和原来每次重新分词的做法逐位相同。

对照的老路就是 :meth:`coscreen.al.ranker.ActiveLearningRanker.rank` 不传
``kept_words`` 的那条。每种模型预设、每种查询策略、各种边角输入（空文本、重复的
文献、只有一类的标签、全是不确定的标签）都要对上。
"""
from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from coscreen.al import rank_from_counts
from coscreen.al.features import TfidfVectorizer, tokenize
from coscreen.al.kept_words import KeptWords
from coscreen.al.ranker import ActiveLearningRanker
from coscreen.al.word_counts import WordCounts
from coscreen.models import Article

WORDS = ("trial", "patients", "effect", "study", "learning", "teaching", "students",
         "review", "meta", "analysis", "school", "teachers", "语言", "教学", "学生",
         "教师", "实验", "研究", "效果", "课堂", "the", "of", "and", "with")
PROFILES = (None, "legacy", "tuned", "svm", "cjk")
STRATEGIES = ("max", "uncertainty", "mixed")


def _text(rng: random.Random, empty: bool = False) -> str:
    if empty:
        return rng.choice(("", "   ", "the of and"))
    parts = [rng.choice(WORDS) for _ in range(rng.randint(1, 25))]
    return " ".join(parts)


def _corpus(seed: int, size: int = 60, empties: bool = True):
    """一篇篇文献（可以有空文本、重复的键、内容相同的文献）和它们的决定。"""
    rng = random.Random(seed)
    articles, keys = [], []
    for index in range(size):
        key = f"K{index:03d}"
        keys.append(key)
        empty = empties and rng.random() < 0.12
        articles.append(Article(
            zotero_key=key, title=_text(rng, empty), abstract=_text(rng, empty),
            authors=_text(rng, empty), journal=_text(rng, empty), raw={}))
        if rng.random() < 0.08:                      # 同一个键再出现一次，内容以后面的为准
            articles.append(Article(
                zotero_key=key, title=_text(rng), abstract="", authors="",
                journal="", raw={}))
        elif rng.random() < 0.08:                    # 另一条文献，内容和前一条相同
            other = f"D{index:03d}"
            keys.append(other)
            articles.append(Article(
                zotero_key=other, title=articles[-1].title, abstract=articles[-1].abstract,
                authors=articles[-1].authors, journal=articles[-1].journal, raw={}))
    decisions = {}
    for key in keys:
        roll = rng.random()
        if roll < 0.3:
            decisions[key] = "include"
        elif roll < 0.6:
            decisions[key] = "exclude"
        elif roll < 0.7:
            decisions[key] = "maybe"
    return articles, decisions


def _counts(articles, vectorizer, directory: Path | None):
    """按排序器自己的划分（键去重、后面的覆盖前面的内容）取出每条文献的训练文本。"""
    by_key = {article.zotero_key: article for article in articles}
    ordered = list(dict.fromkeys(article.zotero_key for article in articles))
    texts = [ActiveLearningRanker._text(by_key[key]) for key in ordered]
    if directory is None:
        return WordCounts.of_sequences(vectorizer._ngrams(vectorizer._tokenize(t)) for t in texts)
    kept = KeptWords(directory / "word_counts.cache")
    return kept.counts(texts, vectorizer, "ranking")


def _both(articles, decisions, profile, strategy, seed, directory, min_labeled=5):
    vectorizer = TfidfVectorizer()
    if profile is not None:
        from coscreen.al.profiles import PROFILES

        vectorizer = TfidfVectorizer(**PROFILES[profile].feature_params)
    old = ActiveLearningRanker(strategy=strategy, seed=seed, min_labeled=min_labeled, profile=profile)
    new = ActiveLearningRanker(strategy=strategy, seed=seed, min_labeled=min_labeled, profile=profile)
    counts = _counts(articles, vectorizer, directory)
    try:
        expected = old.rank(articles, decisions)
    except Exception as error:  # noqa: BLE001 - 老路抛什么，新路也得抛同一个
        expected = error
    try:
        actual = new.rank(articles, decisions, kept_words=_Feeding(counts))
    except Exception as error:  # noqa: BLE001
        actual = error
    return expected, actual


class _Feeding:
    """把已经数好的词数交给排序器（文件那部分另有测试）。"""

    def __init__(self, counts: WordCounts) -> None:
        self._kept = counts

    def counts(self, texts, vectorizer, purpose):  # noqa: ARG002 - 排序器约定的样子
        return self._kept


def _assert_same(test: unittest.TestCase, expected, actual) -> None:
    if isinstance(expected, Exception):
        test.assertIsInstance(actual, type(expected), f"老路抛 {expected!r}")
        test.assertEqual(str(actual), str(expected))
        return
    test.assertNotIsInstance(actual, Exception, repr(actual))
    test.assertIsNotNone(actual)
    test.assertEqual(expected.order, actual.order)
    test.assertEqual(expected.scores, actual.scores)          # 逐位相同才算相等
    test.assertEqual(list(expected.scores), list(actual.scores))
    test.assertEqual(vars(expected), vars(actual))


class RankingOnKeptWordsTest(unittest.TestCase):
    def test_every_preset_and_strategy_gives_the_same_result_as_counting_again(self) -> None:
        for seed in (1, 2, 3):
            articles, decisions = _corpus(seed)
            for profile in PROFILES:
                for strategy in STRATEGIES:
                    with self.subTest(seed=seed, profile=profile, strategy=strategy):
                        expected, actual = _both(articles, decisions, profile, strategy, seed, None)
                        _assert_same(self, expected, actual)

    def test_the_same_words_read_from_a_file_give_the_same_result(self) -> None:
        articles, decisions = _corpus(7, size=80)
        for profile in PROFILES:
            for fresh in (True, False):
                with self.subTest(profile=profile, fresh=fresh), tempfile.TemporaryDirectory() as folder:
                    # fresh=True：文件是空的，这一次现算；fresh=False：上一次已经存好
                    if not fresh:
                        _both(articles, decisions, profile, "max", 7, Path(folder))
                    expected, actual = _both(articles, decisions, profile, "max", 7, Path(folder))
                    _assert_same(self, expected, actual)

    def test_labels_of_one_class_only(self) -> None:
        for only in ("include", "exclude"):
            articles, decisions = _corpus(11)
            decisions = {key: only for key, decision in decisions.items()
                         if decision in ("include", "exclude")}
            for profile in PROFILES:
                with self.subTest(only=only, profile=profile):
                    expected, actual = _both(articles, decisions, profile, "max", 11, None)
                    _assert_same(self, expected, actual)

    def test_nothing_left_to_rank(self) -> None:
        for profile in PROFILES:
            articles, decisions = _corpus(13, size=30)
            decisions = {article.zotero_key: "include" for article in articles}
            with self.subTest(profile=profile):
                expected, actual = _both(articles, decisions, profile, "max", 13, None)
                _assert_same(self, expected, actual)

    def test_too_few_labels_gives_none_both_ways(self) -> None:
        articles, decisions = _corpus(17)
        includes = [key for key, value in decisions.items() if value == "include"][:3]
        decisions = {key: "include" for key in includes}
        for profile in PROFILES:
            with self.subTest(profile=profile):
                expected, actual = _both(articles, decisions, profile, "max", 17, None)
                self.assertIsNone(expected)
                self.assertIsNone(actual)

    def test_texts_without_any_word(self) -> None:
        for profile in ("legacy", "tuned"):
            with self.subTest(profile=profile):
                articles = [Article(zotero_key=f"K{index}", title="", abstract="",
                                    authors="", journal="", raw={})
                            for index in range(12)]
                decisions = {f"K{index}": "include" if index % 2 else "exclude"
                             for index in range(8)}
                expected, actual = _both(articles, decisions, profile, "max", 3, None)
                _assert_same(self, expected, actual)

    def test_one_labelled_and_one_candidate(self) -> None:
        articles = [
            Article(zotero_key="A", title="trial patients", abstract="study", authors="",
                    journal="", raw={}),
            Article(zotero_key="B", title="teaching students", abstract="课堂", authors="",
                    journal="", raw={}),
        ]
        for profile in ("legacy", "tuned"):
            with self.subTest(profile=profile):
                expected, actual = _both(articles, {"A": "include"}, profile, "max", 5, None,
                                         min_labeled=1)
                _assert_same(self, expected, actual)

    def test_long_texts_with_often_repeated_words(self) -> None:
        """很多词、次数很大：带补偿的求和和逐项累加都要照原来的次序。"""
        rng = random.Random(23)
        articles = []
        for index in range(40):
            text = " ".join(rng.choice(WORDS) for _ in range(400))
            articles.append(Article(zotero_key=f"L{index}", title=text, abstract=text,
                                    authors=text, journal=text, raw={}))
        decisions = {f"L{index}": ("include" if index % 3 else "exclude")
                     for index in range(0, 40, 2)}
        for profile in PROFILES:
            with self.subTest(profile=profile):
                expected, actual = _both(articles, decisions, profile, "mixed", 23, None)
                _assert_same(self, expected, actual)

    def test_a_word_in_every_text_is_left_out_where_common_words_are_cut(self) -> None:
        """有的预设不收太常见的词（出现在 95% 以上的文献里）。每篇都带同一个词，有几篇
        只有这一个词（对这样的预设它们是没有词的文献）。"""
        corpus, decisions = _corpus(29)
        articles = [Article(zotero_key=article.zotero_key, title="study " + article.title,
                            abstract="study " + article.abstract, authors="study " + article.authors,
                            journal="study " + article.journal, raw={}) for article in corpus]
        for article in articles[:6]:
            article.title = article.abstract = article.authors = article.journal = "study"
        for profile in PROFILES:
            with self.subTest(profile=profile):
                # 先确认这件事真的发生了：不收常见词的预设，词表里没有这个每篇都有的词
                # （``study`` 不是停用词，不会被当成虚词去掉）
                old = ActiveLearningRanker(strategy="max", seed=29, profile=profile)
                old.rank(articles, decisions)
                if profile is not None:             # 默认设置不留分词器在排序器手上
                    self.assertEqual("study" in old._vectorizer.vocab, profile == "legacy",
                                     f"{profile}: the vocabulary keeps 'study'")
                expected, actual = _both(articles, decisions, profile, "max", 29, None)
                _assert_same(self, expected, actual)


class ElementaryFunctionsTest(unittest.TestCase):
    """对数、指数和求和都用原来的做法：这一步快起来靠的是整批做同样的算式。"""

    def test_each_logarithm_and_exponential_is_the_one_math_gives(self) -> None:
        import math

        import numpy as np

        values = np.array([0.5, 2.0, 3.0, 1000.0, 12345.678, 7.0 / 3.0, 1e10])
        self.assertEqual(rank_from_counts.log_each(values).tolist(),
                         [math.log(x) for x in values.tolist()])
        self.assertEqual(rank_from_counts.exp_each(-values).tolist(),
                         [math.exp(-x) for x in values.tolist()])
        self.assertEqual(rank_from_counts.log_each(np.zeros(0)).tolist(), [])

    def test_each_row_adds_up_the_way_sum_does(self) -> None:
        import numpy as np

        rng = random.Random(5)
        for width in (1, 3, 9, 130, 400):    # 9 是带补偿那一步的块大小，130 和 400 越过了成组求和的块
            rows = [[rng.uniform(-1e5, 1e5) * 10.0 ** rng.randint(-8, 8) for _ in range(width)]
                    for _ in range(20)]
            table = np.array([row + [0.0] * (450 - width) for row in rows])
            expected = [sum(value * value for value in row) for row in rows]
            self.assertEqual(rank_from_counts._sum_along_rows(table * table).tolist(), expected,
                             f"rows of {width} values")

    def test_the_way_rows_add_up_follows_the_way_sum_adds(self) -> None:
        import numpy as np

        row = np.array([[1e16, 1.0, -1e16]])
        with mock.patch.object(rank_from_counts, "_SUM_COMPENSATES", False):
            self.assertEqual(rank_from_counts._sum_along_rows(row).tolist(), [0.0])
        with mock.patch.object(rank_from_counts, "_SUM_COMPENSATES", True):
            self.assertEqual(rank_from_counts._sum_along_rows(row).tolist(), [1.0])


class WordCountsTest(unittest.TestCase):
    def test_words_are_numbered_by_first_appearance_and_counted_once(self) -> None:
        counted = WordCounts.of_sequences([["b", "a", "b"], [], ["c", "a"], ["a"]])
        self.assertEqual(counted.n, 4)
        self.assertEqual(counted.starts.tolist(), [0, 2, 2, 4, 5])
        self.assertEqual(counted.terms.tolist(), [0, 1, 2, 1, 1])
        self.assertEqual(counted.counts.tolist(), [2.0, 1.0, 1.0, 1.0, 1.0])
        self.assertEqual(counted.size, 3)
        self.assertEqual([counted.words[i] for i in counted.alphabetical], ["a", "b", "c"])

    def test_entries_of_given_rows_keep_their_order(self) -> None:
        import numpy as np

        counted = WordCounts.of_sequences([["x"], ["y", "z"], ["x", "x"]])
        entry, owner = counted.entries(np.array([2, 0, 1]))   # 第 2、0、1 段：x / x / y、z
        self.assertEqual(counted.terms[entry].tolist(), [0, 0, 1, 2])
        self.assertEqual(owner.tolist(), [0, 1, 2, 2])

    def test_renumbered_by_first_appearance_over_these_texts(self) -> None:
        import numpy as np

        kept = WordCounts(np.array([0, 1, 3, 4]), np.array([7, 3, 7, 9]),
                          np.array([1.0, 1.0, 2.0, 1.0]), 10)
        renumbered = kept.in_first_appearance_order()
        self.assertEqual(renumbered.terms.tolist(), [0, 1, 0, 2])
        self.assertEqual(renumbered.size, 3)
        with self.assertRaises(RuntimeError):
            renumbered.alphabetical

    def test_tokenising_the_same_text_twice_gives_the_same_words(self) -> None:
        text = "Co-teaching in EFL classrooms: 教师 professional development"
        first = WordCounts.of_sequences([tokenize(text)])
        second = WordCounts.of_sequences([tokenize(text)])
        self.assertEqual(first.terms.tolist(), second.terms.tolist())
        self.assertEqual(first.words, second.words)
