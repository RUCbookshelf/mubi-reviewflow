"""分词结果按文本记住：同一段文本只分一次，文献改了才重新分，文件坏了不耽误排序，
分词规则升级后旧记录不会被当成现在的。"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from coscreen.al import kept_words
from coscreen.al.features import ENGLISH_STOPWORDS, TOKENIZE_RULES_VERSION, TfidfVectorizer, tokenize
from coscreen.al.kept_words import KeptWords, kept_words_path
from coscreen.al.word_counts import WordCounts

TEXTS = [
    "Effect of co-teaching on students 语言 学习",
    "Trial of teaching students 语言 学习",
    "the of and",
    "",
    "Trial of teaching students 语言 学习",      # 和第二段相同：只分一次，只存一份
    "研究 课堂 教学 效果",
]

# 分词规则钉在一组固定文本上：规则一变这里就红。是有意的改动就更新这里的预期，并给
# TOKENIZE_RULES_VERSION 加一（任务目录里记着的分词结果靠它区分新旧）。
# 停用词表本身也钉着：多一个词、少一个词都算规则变了（固定文本里未必正好有那个词）。
RULES = [
    ("The effect of co-teaching on students",
     ["effect", "coteaching", "effect_coteaching", "students", "coteaching_students"]),
    ("café cafe\u0301", ["café", "café", "café_café"]),               # 两种写法归一成同一个
    ("İstanbul", ["i\u0307stanbul"]),
    ("covid-19 10.5% p<0.001", ["covid19", "105", "covid19_105", "p0001", "105_p0001"]),
    ("机器学习 machine learning",
     ["机器", "器学", "学习", "machine", "learning", "machine_learning"]),
    ("研究", ["研究"]),
    ("機械学習 하이드로겐", ["機械", "械学", "学習", "하이드로겐"]),
    ("don't can't it's", ["dont", "cant", "dont_cant"]),
    ("ﬁne ① ★emoji★", ["ﬁne", "①", "ﬁne_①", "emoji", "①_emoji"]),
    ("扩展A: \U00034400\U00034401 兼容:\uf900\uf901 扩展B:\U00020000\U00020001 部首:\u2e80\U000031c0",
     ["扩展", "兼容", "容豈", "豈更", "扩展", "b", "\U00020000\U00020001", "部首", "首\u2e80",
      "\u2e80\U000031c0"]),
    ("Ελληνικά Русский", ["ελληνικά", "русский", "ελληνικά_русский"]),
    ("COVID-19_Vaccine 2020", ["covid19vaccine", "2020", "covid19vaccine_2020"]),
]


def _fresh(texts, vectorizer=None) -> WordCounts:
    """不用文件、现算的词数（老路）。"""
    vectorizer = vectorizer or TfidfVectorizer()
    return WordCounts.of_sequences(
        vectorizer._ngrams(vectorizer._tokenize(text)) for text in texts)


def _as_counted(counted: WordCounts, names: dict) -> list[list[tuple[str, int]]]:
    """一份词数按文本列出来：每段文本里（词，次数），按第一次出现的先后。"""
    return [[(names[int(number)], int(count)) for number, count in zip(
        counted.terms[counted.starts[row]:counted.starts[row + 1]],
        counted.counts[counted.starts[row]:counted.starts[row + 1]])]
        for row in range(counted.n)]


class KeptWordsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.folder = Path(self._folder.name)
        self.path = kept_words_path(self.folder)
        self.assertEqual(self.path.name, "word_counts.cache")

    def _names(self) -> dict:
        with KeptWords(self.path)._open() as connection:
            return dict(connection.execute("SELECT id, text FROM words"))

    def _stored(self) -> int:
        with KeptWords(self.path)._open() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM texts").fetchone()[0])

    def _kinds(self) -> list[str]:
        with KeptWords(self.path)._open() as connection:
            return [row[0] for row in connection.execute("SELECT DISTINCT kind FROM texts")]

    def test_the_words_are_the_ones_counting_again_gives(self) -> None:
        counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        expected = _fresh(TEXTS)
        self.assertEqual(_as_counted(counted, self._names()), _as_counted(expected, expected.words))

    def test_the_alphabetical_order_is_read_from_the_file(self) -> None:
        counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        names = self._names()
        present = np.unique(counted.terms)
        ordered = [number for number in counted.alphabetical if number in set(present.tolist())]
        self.assertEqual([names[number] for number in ordered],
                         sorted({names[number] for number in present}))
        self.assertEqual(len(ordered), len(present))

    def test_a_text_is_tokenised_once_and_then_left_alone(self) -> None:
        tokenize = TfidfVectorizer._tokenize
        with mock.patch.object(TfidfVectorizer, "_tokenize", autospec=True, wraps=tokenize) as counting:
            KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertEqual(counting.call_count, len(TEXTS))
        grown = TEXTS + ["A new abstract about 教师 and 课堂"]
        with mock.patch.object(TfidfVectorizer, "_tokenize", autospec=True, wraps=tokenize) as counting:
            KeptWords(self.path).counts(grown, TfidfVectorizer(), "ranking")
        # 新的那一段分一次；抽查只挑少数几段重分，不会把全部重新分一遍
        self.assertGreaterEqual(counting.call_count, 1)
        self.assertLessEqual(counting.call_count, 1 + 6)

    def test_the_same_texts_give_the_kept_words_without_touching_the_file(self) -> None:
        kept = KeptWords(self.path)
        counted = kept.counts(TEXTS, TfidfVectorizer(), "ranking")
        with mock.patch.object(KeptWords, "_read", side_effect=AssertionError("又去读文件了")):
            again = kept.counts(TEXTS, TfidfVectorizer(), "ranking")
            self.assertIs(kept.counts(list(TEXTS), TfidfVectorizer(), "ranking"), counted)
        self.assertIs(again, counted)
        edited = list(TEXTS)
        edited[1] = "A completely new abstract about 教师"
        with mock.patch.object(KeptWords, "_read", wraps=kept._read) as reading:
            changed = kept.counts(edited, TfidfVectorizer(), "ranking")     # 有一段改了：重读
            kept.counts(TEXTS, TfidfVectorizer(), "ranking")                # 改回原样：原来那份还在
            kept.counts(TEXTS, TfidfVectorizer(), "topic")                  # 别的用途：各记各的
        self.assertEqual(reading.call_count, 2)
        self.assertEqual(_as_counted(changed, self._names()),
                         _as_counted(_fresh(edited), _fresh(edited).words))
        # 内存里每种设置只留最近用过的几份；挤出去的那份再来就重读
        many = [TEXTS + [f"extra abstract {index}"] for index in range(kept_words._REMEMBERED)]
        for texts in many:
            kept.counts(texts, TfidfVectorizer(), "ranking")
        with mock.patch.object(KeptWords, "_read", wraps=kept._read) as reading:
            for texts in many:
                kept.counts(texts, TfidfVectorizer(), "ranking")
            self.assertEqual(reading.call_count, 0)
            kept.counts(edited, TfidfVectorizer(), "ranking")
        self.assertEqual(reading.call_count, 1)

    def test_a_changed_text_is_counted_again_and_the_old_record_is_dropped(self) -> None:
        KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertEqual(self._stored(), len(set(TEXTS)))
        edited = list(TEXTS)
        edited[0] = "A completely new abstract about 教师"       # 原来那段别处也没有了
        self.assertEqual(len(set(edited)), len(set(TEXTS)))
        KeptWords(self.path).counts(edited, TfidfVectorizer(), "ranking")
        self.assertEqual(self._stored(), len(set(edited)))     # 旧的那份没了

    def test_a_record_that_no_longer_matches_the_tokeniser_is_rebuilt(self) -> None:
        KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        with KeptWords(self.path)._open() as connection:
            connection.execute("UPDATE texts SET entries = X'0100000001000000'")
        counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertEqual(_as_counted(counted, self._names()), _as_counted(_fresh(TEXTS), _fresh(TEXTS).words))

    def test_a_file_that_is_not_a_database_is_moved_aside_and_made_again(self) -> None:
        self.path.write_bytes(b"this is not a database" * 100)
        counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertTrue(Path(str(self.path) + ".broken").exists())
        self.assertEqual(_as_counted(counted, self._names()), _as_counted(_fresh(TEXTS), _fresh(TEXTS).words))

    def test_moving_the_data_folder_just_copies_the_file(self) -> None:
        """换数据文件夹的时候，产品数据库要逐个打开核对、改里面的路径；这个文件可以
        随时重建，只照抄——坏了也不挡住搬家，到了新地方自己重做（见上一条）。"""
        from coscreen import local_storage

        self.assertNotIn(self.path.suffix, local_storage._DATABASE_SUFFIXES)

    def test_a_folder_that_cannot_be_written_to_still_gives_the_right_words(self) -> None:
        with mock.patch.object(KeptWords, "_open", side_effect=OSError("read-only")):
            counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertEqual(_as_counted(counted, counted.words), _as_counted(_fresh(TEXTS), _fresh(TEXTS).words))

    def test_nothing_stays_open_after_reading(self) -> None:
        """Windows 下打开着的文件不能改名：用完必须关。"""
        KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        moved = Path(str(self.path) + ".moved")
        os.replace(self.path, moved)
        os.replace(moved, self.path)

    def test_the_file_is_not_open_while_the_words_are_being_counted(self) -> None:
        """分词很慢，这时候不开着文件：一批分完才打开写一下。"""
        tokenize = TfidfVectorizer._tokenize
        key = os.path.normcase(str(self.path))
        seen = []

        def watching(vectorizer, text):
            seen.append(key in kept_words._OPENING)
            return tokenize(vectorizer, text)

        with mock.patch.object(TfidfVectorizer, "_tokenize", watching):
            KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertEqual(seen, [False] * len(TEXTS))
        self.assertNotIn(key, kept_words._OPENING)

    def test_a_task_folder_that_is_moved_away_is_left_alone(self) -> None:
        KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertTrue(kept_words.stand_aside(self.folder, 1.0))
        # 说了一声之后：这个目录里的文件不再打开，算排序到此为止（内存里没有的实例也是）
        with self.assertRaises(kept_words.FolderSetAside):
            KeptWords(self.path).counts(TEXTS + ["one more abstract about 教师"],
                                        TfidfVectorizer(), "ranking")
        with self.assertRaises(kept_words.FolderSetAside):
            KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        kept_words.resume(self.folder)            # 没删成：照常可以用
        KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        fresh = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        self.assertTrue(kept_words.stand_aside(self.folder, 1.0))
        with self.assertRaises(kept_words.FolderSetAside):
            fresh.alphabetical                   # 字母顺序是用的时候才去读文件，这时候也不去开
        kept_words.resume(self.folder)
        counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        names = self._names()
        self.assertEqual([names[int(number)] for number in counted.alphabetical],
                         sorted({names[number] for number in counted.terms.tolist()}))

    def test_standing_aside_waits_until_the_file_is_closed(self) -> None:
        opened, finish = threading.Event(), threading.Event()
        answers = []

        def using():
            with KeptWords(self.path)._open():
                opened.set()
                finish.wait(10.0)

        holder = threading.Thread(target=using)
        holder.start()
        self.addCleanup(finish.set)
        self.assertTrue(opened.wait(10.0))
        waiting = threading.Thread(target=lambda: answers.append(
            kept_words.stand_aside(self.folder, 5.0)))
        waiting.start()
        time.sleep(0.2)
        self.assertTrue(waiting.is_alive(), "文件还开着，得等")
        finish.set()
        holder.join(10.0)
        waiting.join(10.0)
        self.assertEqual(answers, [True])
        # 等不到就说等不到（调用方那边挪目录会失败，任务原样保留）
        kept_words.resume(self.folder)
        opened.clear()
        finish.clear()
        holder = threading.Thread(target=using)
        holder.start()
        self.assertTrue(opened.wait(10.0))
        self.assertFalse(kept_words.stand_aside(self.folder, 0.1))
        finish.set()
        holder.join(10.0)
        kept_words.resume(self.folder)

    def test_different_settings_and_purposes_are_kept_apart(self) -> None:
        plain = TfidfVectorizer()
        pairs = TfidfVectorizer(ngram_range=(1, 2))
        kept = KeptWords(self.path)
        words = kept.counts(TEXTS, plain, "ranking")
        both = kept.counts(TEXTS, pairs, "ranking")
        topic = kept.counts(TEXTS, plain, "topic")
        self.assertGreater(int(both.starts[-1]), int(words.starts[-1]))     # 多了二元组
        self.assertEqual(_as_counted(topic, self._names()), _as_counted(words, self._names()))
        self.assertEqual(self._stored(), 3 * len(set(TEXTS)))
        rules = TOKENIZE_RULES_VERSION
        self.assertEqual(sorted(self._kinds()),
                         [f"ranking:{rules}:1:1:1", f"ranking:{rules}:1:2:1", f"topic:{rules}:1:1:1"])

    def test_the_tokenizer_rules_are_pinned_to_their_version(self) -> None:
        """规则变了这里先红：是有意的改动就更新预期，并给 TOKENIZE_RULES_VERSION 加一。"""
        for text, tokens in RULES:
            with self.subTest(text=text):
                self.assertEqual(
                    tokenize(text), tokens,
                    "分词规则变了。如果是有意的：更新这里的预期，并给 features.TOKENIZE_RULES_VERSION "
                    "加一（任务目录里记着的分词结果靠它区分新旧）。")
        singly = {
            RULES[4][0]: ["机", "器", "学", "习", "machine", "learning", "machine_learning"],
            RULES[5][0]: ["研", "究"],
            RULES[6][0]: ["機", "械", "学", "習", "하이드로겐"],
        }
        for text, tokens in singly.items():
            with self.subTest(text=text, cjk_bigram=False):
                self.assertEqual(tokenize(text, cjk_bigram=False), tokens)
        with self.subTest(ngram_range=(1, 2)):
            pairs = TfidfVectorizer(ngram_range=(1, 2))
            self.assertEqual(pairs._ngrams(pairs._tokenize("don't can't")),
                             ["dont", "cant", "dont_cant", "dont cant", "cant dont_cant"])
        self.assertEqual(sorted(ENGLISH_STOPWORDS), [
            "a", "about", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
            "can", "for", "from", "he", "her", "his", "if", "in", "into", "is", "it", "its",
            "no", "not", "of", "on", "or", "our", "she", "that", "the", "their", "these",
            "they", "this", "those", "to", "was", "we", "were", "will", "with", "you", "your",
        ])

    def test_records_of_other_tokenizer_rules_are_not_used_even_when_the_spot_check_misses(self) -> None:
        """分词规则升级了（版本加一），而抽查的那几段文本正好没变：旧记录也不会被用，
        也就不会留着。"""
        KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
        tokenize_with = TfidfVectorizer._tokenize

        def upgraded(self, text):
            # 升级后的规则只改了第二段文本的分词
            return [] if text == TEXTS[1] else tokenize_with(self, text)

        with mock.patch.object(kept_words, "TOKENIZE_RULES_VERSION", TOKENIZE_RULES_VERSION + 1), \
                mock.patch.object(TfidfVectorizer, "_tokenize", upgraded), \
                mock.patch.object(KeptWords, "_probes_agree", return_value=True):
            counted = KeptWords(self.path).counts(TEXTS, TfidfVectorizer(), "ranking")
            expected = _fresh(TEXTS)
        self.assertEqual(_as_counted(counted, self._names()), _as_counted(expected, expected.words))
        self.assertEqual(sorted(self._kinds()), [f"ranking:{TOKENIZE_RULES_VERSION + 1}:1:1:1"])
        self.assertEqual(self._stored(), len(set(TEXTS)))        # 旧版本的记录删掉了


if __name__ == "__main__":
    unittest.main()
