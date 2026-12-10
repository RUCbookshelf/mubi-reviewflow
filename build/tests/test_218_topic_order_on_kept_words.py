"""主题聚类在记住的词数上做：矩阵逐位相同，走出来的顺序和原来一样，可以先给前面的。"""
from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from coscreen import topic_order
from coscreen.al.features import TfidfVectorizer
from coscreen.al.kept_words import KeptWords, kept_words_path
from coscreen.al.word_counts import WordCounts

WORDS = ("trial", "patients", "effect", "study", "learning", "teaching", "students",
         "review", "meta", "analysis", "school", "teachers", "语言", "教学", "学生",
         "教师", "实验", "研究", "效果", "课堂", "the", "of", "and", "with")


def _texts(seed: int, size: int) -> list[str]:
    rng = random.Random(seed)
    texts = []
    for _ in range(size):
        if rng.random() < 0.1:
            texts.append(rng.choice(("", "   ", "the of and")))
        else:
            texts.append(" ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 30))))
    return texts


def _counted(texts: list[str]) -> WordCounts:
    vectorizer = TfidfVectorizer()
    return WordCounts.of_sequences(
        vectorizer._ngrams(vectorizer._tokenize(text)) for text in texts)


def _reference(texts: list[str], seed: int) -> tuple[list[str], np.ndarray]:
    """老路：现算向量、建矩阵、整个走一遍。"""
    vectors = topic_order.vectorize(texts)
    matrix = topic_order._cosine_matrix(vectors)
    keys = [f"K{index}" for index in range(len(texts))]
    order = topic_order.cluster_order(dict(zip(keys, vectors)), (), seed, keys)
    return [int(key[1:]) for key in order], matrix


def _assert_same_matrix(test: unittest.TestCase, mine, theirs) -> None:
    test.assertEqual(mine.shape, theirs.shape)
    test.assertTrue(np.array_equal(mine.indptr, theirs.indptr))
    test.assertTrue(np.array_equal(mine.indices, theirs.indices))
    test.assertTrue(np.array_equal(mine.data, theirs.data), "矩阵的值要逐位相同")


def _left_over(matrix, visited: list[int]) -> list[int]:
    """没走到的行按原先后面接上：有词的在先、没有词的在后（整个顺序也是这么收尾的）。"""
    without = np.flatnonzero(np.diff(matrix.indptr) == 0).tolist()
    seen = set(visited)
    return ([row for row in range(matrix.shape[0]) if row not in seen and row not in without]
            + without)


class MatrixFromKeptWordsTest(unittest.TestCase):
    def test_the_matrix_is_the_same_bit_for_bit(self) -> None:
        for seed in (1, 2, 3, 4):
            texts = _texts(seed, 70)
            with self.subTest(seed=seed):
                _, theirs = _reference(texts, seed)
                _assert_same_matrix(self, topic_order.matrix_from_counts(_counted(texts)), theirs)

    def test_no_text_has_words(self) -> None:
        texts = ["", "the of and", ""]
        _, theirs = _reference(texts, 1)
        mine = topic_order.matrix_from_counts(_counted(texts))
        _assert_same_matrix(self, mine, theirs)
        self.assertEqual(topic_order.walk(mine, 1), ([0, 1, 2], True))

    def test_words_read_from_a_file_and_only_some_of_the_texts(self) -> None:
        """文件里词的编号是全部文献的编号；只取其中几段时，按它们自己第一次出现的先后重排。"""
        texts = _texts(5, 90)
        with tempfile.TemporaryDirectory() as folder:
            kept = KeptWords(kept_words_path(Path(folder)))
            counted = kept.counts(texts, TfidfVectorizer(), "topic")
            rows = np.array([index for index in range(len(texts)) if index % 3], dtype=np.int64)
            mine = topic_order.matrix_from_counts(counted.take(rows).in_first_appearance_order())
        _, theirs = _reference([texts[index] for index in rows.tolist()], 5)
        _assert_same_matrix(self, mine, theirs)


class WalkTest(unittest.TestCase):
    def test_the_whole_walk_is_the_old_order(self) -> None:
        for size, limit in ((60, 5000), (40, 7), (2, 5000), (1, 5000)):
            for seed in (1, 2, 3):
                with self.subTest(size=size, limit=limit, seed=seed):
                    texts = _texts(seed, size)
                    with mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", limit):
                        expected, matrix = _reference(texts, seed)
                        actual, complete = topic_order.walk(matrix, seed)
                    self.assertTrue(complete)
                    self.assertEqual(actual, expected)

    def test_the_first_rows_are_the_start_of_the_whole_walk(self) -> None:
        for seed in (4, 5):
            texts = _texts(seed, 80)
            for limit in (5000, 9):
                with self.subTest(seed=seed, limit=limit):
                    with mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", limit):
                        expected, matrix = _reference(texts, seed)
                        whole, complete = topic_order.walk(matrix, seed)
                        head, head_complete = topic_order.walk(matrix, seed, first=6)
                    self.assertTrue(complete)
                    self.assertFalse(head_complete)
                    self.assertEqual(whole, expected)
                    self.assertEqual(head[:7], whole[:7])
                    self.assertEqual(sorted(head), list(range(len(texts))))   # 还是全部行号的一个排列
                    # 没走到的按原先后接在后面
                    self.assertEqual(head[7:], _left_over(matrix, head[:7]))

    def test_walking_for_a_while_stops_and_still_gives_a_permutation(self) -> None:
        texts = _texts(6, 50)
        _, matrix = _reference(texts, 6)
        whole, _ = topic_order.walk(matrix, 6)
        part, complete = topic_order.walk(matrix, 6, seconds=0.0)
        self.assertFalse(complete)
        self.assertEqual(sorted(part), list(range(len(texts))))
        # 走到的那一段是整个顺序的开头；没走到的（含没有词的）按原先后接在后面
        shared = 0
        while shared < len(part) and part[shared] == whole[shared]:
            shared += 1
        self.assertGreaterEqual(shared, 2)
        self.assertLess(shared, len(part))
        self.assertEqual(part[shared:], _left_over(matrix, part[:shared]))

    def test_walking_for_a_while_still_walks_at_least_the_given_steps(self) -> None:
        texts = _texts(6, 50)
        _, matrix = _reference(texts, 6)
        whole, _ = topic_order.walk(matrix, 6)
        part, complete = topic_order.walk(matrix, 6, seconds=0.0, at_least=10)
        self.assertFalse(complete)
        self.assertEqual(part[:11], whole[:11])     # 走满至少的步数才停
        self.assertEqual(sorted(part), list(range(len(texts))))

    def test_walking_in_pieces_gives_the_same_order_as_walking_once(self) -> None:
        for size, limit in ((60, 5000), (60, 9)):       # 行数不多（一次算出相似度）和行数多（每步现算）
            texts = _texts(8, size)
            _, matrix = _reference(texts, 8)
            with self.subTest(limit=limit), mock.patch.object(topic_order, "_DENSE_SIMILARITY_LIMIT", limit):
                expected, complete = topic_order.walk(matrix, 8)
                self.assertTrue(complete)
                self.assertEqual(topic_order.walks_at_once(matrix), limit == 5000)
                going = topic_order.Walking(matrix, 8)
                for _ in range(size):
                    going.go(matrix, steps=7)
                    self.assertEqual(sorted(going.order()), list(range(size)))   # 走到哪儿都是一个排列
                self.assertTrue(going.done)
                self.assertEqual(going.order(), expected)
                going.go(matrix)                        # 走完了再叫它走，不变
                self.assertEqual(going.order(), expected)


if __name__ == "__main__":
    unittest.main()
