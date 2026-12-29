"""The fuzzy title comparison on the graphics card (optional): when it is used, how it steps aside, and
that the answer is the same pair by pair in the same order.

Two groups.

The first group needs no graphics library. The card kernel is replaced by a stand-in that gives the
processor's own answer in the card's format (or fails on purpose), so what is under test is everything
around it: the minimum of 50,000 candidates, the switch, the self check done once per process, every way
of stepping back to the processor, and that ``find_duplicates`` and the shared comparison hand out the
same pairs, the same truncation and the same progress as with the card switched off.

The second group runs the real kernel and is skipped when no graphics library can be reached: in this
process, or through the interpreter named by ``REVIEWFLOW_TEST_GPU_PYTHON`` (a Python that has the
library and a usable card). It compares the card with RapidFuzz on the fixed sample, on the two-sided
form, on a library with a large vocabulary, on fifty thousand and one hundred thousand titles and on
titles in Chinese without spaces.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

os.environ["COBOOKSHELF_DATA_DIR"] = tempfile.mkdtemp(prefix="rf_dedup_gpu_")
os.environ["REVIEWFLOW_MODE"] = "server"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from rapidfuzz import fuzz, process  # noqa: E402

from coscreen import config, dedup, dedup_gpu, runtime_switches  # noqa: E402
from coscreen.dedup_gpu_sample import EXPECTED_PAIRS, TITLES as SAMPLE_TITLES  # noqa: E402
from coscreen.models import Article  # noqa: E402

REAL_SCAN = dedup_gpu._scan
#: A small stand-in for the minimum, so the cases that need no large library stay quick.
SMALL = 200
EMPTY = (np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64))
SURNAMES = ["Smith", "Chen", "Kim", "Garcia", "Muller", "Li", "Okafor", "Novak", "van Dijk", "de la Cruz"]
OPENERS = ["基于深度学习的", "面向边缘计算的", "结合注意力机制的", "大数据环境下的", "基于知识图谱的", "融合多模态信息的",
           "面向智慧城市的", "基于强化学习的", "跨语言视角下的", "面向老年用户的", "基于联邦学习的", "复杂网络环境下的"]
CORES = ["中文文本分类", "图像识别", "情感分析", "命名实体识别", "推荐系统", "舆情监测", "医学影像分割", "语音识别",
         "故障诊断", "时间序列预测", "知识抽取", "问答系统", "数据挖掘", "脆弱性评估", "路径规划", "异常检测"]
TAILS = ["研究", "方法研究", "综述", "应用研究", "关键技术分析", "——以新闻为例", "", "实证分析"]
CHARS = ("的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经"
         "十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙叶")


def normalized(titles):
    return [dedup.normalize_title_candidate(title) for title in titles]


def processor_pairs(titles, columns=None):
    """RapidFuzz's own answer, in the shape the card hands back: (rows, columns) sorted by row then column."""
    every = list(titles) if columns is None else [*titles, *columns]
    found_rows, found_columns = [], []
    for start in range(0, len(titles), 512):
        end = min(start + 512, len(titles))
        scores = process.cdist(titles[start:end], every[start if columns is None else len(titles):],
                               scorer=fuzz.token_set_ratio, score_cutoff=config.FUZZY_TITLE_THRESHOLD, workers=-1)
        hit_rows, hit_columns = scores.nonzero()
        if columns is None:
            ahead = hit_columns > hit_rows
            hit_rows, hit_columns = hit_rows[ahead] + start, hit_columns[ahead] + start
        found_rows.append(hit_rows)
        found_columns.append(hit_columns)
    rows = np.concatenate(found_rows) if found_rows else EMPTY[0]
    columns_out = np.concatenate(found_columns) if found_columns else EMPTY[1]
    order = np.lexsort((columns_out, rows))
    return rows[order], columns_out[order]


def library(count, seed, planted=60, wall=0):
    """Titles of 9–16 words from a small vocabulary, with near-duplicates planted (same title, a word swapped,
    words reordered, a word dropped, a word added; some with the author changed or missing) and ``wall``
    titles that are all the same."""
    rng = random.Random(seed)
    letters = "abcdefghij"
    vocabulary = ["".join(rng.choice(letters) for _ in range(rng.randint(2, 9))) for _ in range(260)]
    titles = [" ".join(rng.choice(vocabulary) for _ in range(rng.randint(9, 16))) for _ in range(count)]
    authors = [f"{rng.choice(SURNAMES)}, {rng.choice('ABCDE')}" if rng.random() < 0.92 else ""
               for _ in range(count)]
    known = []
    # Sources are never targets, so a planted pair stays what it was when it was planted.
    # The wall of identical titles sits at the end and takes no part in the planting.
    own = count - wall
    targets = rng.sample(range(own), min(planted, own))
    spare = [number for number in range(own) if number not in set(targets)]
    for number, target in enumerate(targets):
        source = rng.choice(spare)
        words = titles[source].split()
        kind = number % 7
        if kind == 0:
            title = titles[source]
        elif kind == 1:
            changed = list(words)
            changed[rng.randrange(len(changed))] = rng.choice(vocabulary)
            title = " ".join(changed)
        elif kind == 2:
            title = " ".join(rng.sample(words, len(words)))
        elif kind == 3:
            title = " ".join(words[:-1])
        elif kind == 4:
            title = " ".join(words + [rng.choice(vocabulary) for _ in range(3)])
        elif kind == 5:
            title, authors[target] = titles[source], ""
        else:
            title, authors[target] = titles[source], f"{rng.choice(SURNAMES)}, X"
        titles[target] = title
        if kind in (0, 2, 3, 4):
            authors[target] = authors[source]
        known.append((min(source, target), max(source, target), kind))
    for number in range(count - wall, count):
        titles[number] = "the same title as every other one in the wall"
        authors[number] = "Wall, W"
    articles = [Article(zotero_key=f"K{number}", title=title, authors=authors[number])
                for number, title in enumerate(titles)]
    return articles, known


def chinese_titles(count, seed, planted=80):
    """Chinese titles without any space: an opener, a subject, a two-character term and a tail, with
    near-duplicates planted (one character changed, dropped or added, the same title, another tail)."""
    rng = random.Random(seed)
    titles = [rng.choice(OPENERS) + rng.choice(CORES) + rng.choice(CHARS) + rng.choice(CHARS) + rng.choice(TAILS)
              for _ in range(count)]
    known = []
    targets = rng.sample(range(count), min(planted, count))
    spare = [number for number in range(count) if number not in set(targets)]
    for number, target in enumerate(targets):
        source = rng.choice(spare)
        title = titles[source]
        kind = number % 5
        if kind == 1:
            at = rng.randrange(len(title))
            title = title[:at] + rng.choice(CHARS) + title[at + 1:]
        elif kind == 2:
            at = rng.randrange(len(title))
            title = title[:at] + title[at + 1:]
        elif kind == 3:
            at = rng.randrange(len(title))
            title = title[:at] + rng.choice(CHARS) + title[at:]
        elif kind == 4:
            title = title + rng.choice(TAILS)
        titles[target] = title
        known.append((min(source, target), max(source, target), kind))
    return titles, known


def outcome(articles, compared=None, progress_callback=None):
    kept, report = dedup.find_duplicates(articles, compared=compared, progress_callback=progress_callback)
    return ([(pair.kept_index, pair.dup_index) for pair in report.fuzzy_pairs], report.note,
            [(pair.kept_index, pair.dup_index) for pair in report.exact_pairs],
            [(pair.kept_index, pair.dup_index) for pair in report.key_conflict_pairs])


class FakeCard:
    """Stands in for the card kernel. ``fails`` is raised on every call; ``answer`` (if given) makes the answer;
    otherwise the processor's answer in the card's format is returned. Every call is recorded."""

    def __init__(self, answer=None, fails=None):
        self.answer, self.fails, self.calls = answer, fails, []

    def __call__(self, titles, columns=None, *, pair_limit, **_):
        titles = list(titles)
        columns = None if columns is None else list(columns)
        self.calls.append((len(titles), None if columns is None else len(columns), pair_limit))
        if self.fails is not None:
            raise self.fails
        if self.answer is not None:
            return self.answer(titles, columns)
        return processor_pairs(titles, columns)


def exact_except_the_sample(titles, columns):
    """The processor's answer for everything except the fixed sample, which gets nothing (a wrong answer)."""
    return EMPTY if columns is None and len(titles) == len(SAMPLE_TITLES) else processor_pairs(titles, columns)


class CardCase(unittest.TestCase):
    def setUp(self):
        dedup_gpu._forget_self_check()
        self.addCleanup(dedup_gpu._forget_self_check)
        self.card = FakeCard()
        patcher = mock.patch.object(dedup_gpu, "_scan", self.card)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.enterContext(mock.patch.object(dedup_gpu, "MIN_CANDIDATES", SMALL))
        self.switched_off = mock.patch.object(runtime_switches, "FUZZY_SCAN_ON_GPU", False)


on = unittest.skipUnless(runtime_switches.FUZZY_SCAN_ON_GPU, "the card switch is off in this environment")
AT_LEAST = list(range(0, 50_000, 64))[1:] + [50_000]


class DispatchTests(CardCase):
    """Around the kernel: when the card is asked, when it is not, and how it steps aside."""

    def titles(self, count, seed=1):
        return normalized([article.title for article in library(count, seed)[0]])

    @on
    def test_below_the_minimum_the_card_is_not_asked(self):
        self.assertIsNone(dedup_gpu.compare_titles(self.titles(SMALL - 1), SMALL - 1))
        self.assertEqual(self.card.calls, [])
        self.assertEqual(dedup_gpu._CHECKED, {})            # the self check is not even run

    @on
    def test_the_minimum_is_fifty_thousand(self):
        with mock.patch.object(dedup_gpu, "MIN_CANDIDATES", 50_000):
            self.assertEqual(dedup_gpu.compare_titles(["a b"] * 49_999, 49_999), None)
            self.assertEqual(self.card.calls, [])
            seen = FakeCard(answer=lambda titles, columns: processor_pairs(titles, columns)
                            if columns is None and len(titles) == len(SAMPLE_TITLES) else EMPTY)
            with mock.patch.object(dedup_gpu, "_scan", seen):
                rows = dedup_gpu.compare_titles(["a b"] * 50_000, 50_000)
        self.assertIsInstance(rows, dedup_gpu.TitleRows)
        self.assertEqual(seen.calls[1], (50_000, None, dedup_gpu.PAIR_LIMIT))
        self.assertEqual(len(seen.calls), 2)               # the self check, then this pass

    @on
    def test_fifty_thousand_titles_go_through_find_duplicates_unharmed(self):
        articles, _ = library(50_000, seed=11, planted=0)
        seen = FakeCard(answer=lambda titles, columns: processor_pairs(titles, columns)
                        if columns is None and len(titles) == len(SAMPLE_TITLES) else EMPTY)
        with mock.patch.object(dedup_gpu, "_scan", seen), mock.patch.object(dedup_gpu, "MIN_CANDIDATES", 50_000):
            progress = []
            kept, report = dedup.find_duplicates(
                articles, progress_callback=lambda stage, done, total: progress.append((stage, done, total)))
        self.assertEqual([call[:2] for call in seen.calls], [(len(SAMPLE_TITLES), None), (50_000, None)])
        self.assertEqual(report.fuzzy_pairs, [])
        self.assertEqual(report.note, "")
        self.assertEqual(len(kept), 50_000)
        fuzzy = [done for stage, done, total in progress if stage == "fuzzy"]
        self.assertEqual(fuzzy, AT_LEAST)                  # every chunk of 64 rows is still reported
        self.assertTrue(all(total == 50_000 for stage, done, total in progress if stage == "fuzzy"))

    @on
    def test_switch_off_keeps_everything_on_the_processor(self):
        with self.switched_off:
            self.assertIsNone(dedup_gpu.compare_titles(self.titles(SMALL + 50), SMALL + 50))
        self.assertEqual(self.card.calls, [])
        self.assertEqual(dedup_gpu._CHECKED, {})

    def test_both_switches_can_be_turned_off_by_the_environment(self):
        for name, value in (("REVIEWFLOW_FUZZY_SCAN_ON_GPU", "off"), ("REVIEWFLOW_FAST_PATHS", "off")):
            with self.subTest(variable=name), mock.patch.dict(os.environ, {name: value}):
                self.assertFalse(runtime_switches._switch("FUZZY_SCAN_ON_GPU"))
        with mock.patch.dict(os.environ, {"REVIEWFLOW_FUZZY_SCAN_ON_GPU": "on", "REVIEWFLOW_FAST_PATHS": "on"}):
            self.assertTrue(runtime_switches._switch("FUZZY_SCAN_ON_GPU"))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REVIEWFLOW_FUZZY_SCAN_ON_GPU", None)
            self.assertTrue(runtime_switches._switch("FUZZY_SCAN_ON_GPU"))
        self.assertTrue(hasattr(runtime_switches, "FUZZY_SCAN_ON_GPU"))

    @on
    @mock.patch.object(sys, "platform", "linux")  # Exercise the CUDA probe even on macOS.
    def test_a_missing_library_is_not_an_error(self):
        titles = self.titles(SMALL + 50)
        real_torch = dedup_gpu._torch
        with mock.patch.object(dedup_gpu, "_scan", REAL_SCAN), mock.patch.dict(sys.modules, {"torch": None}), \
                mock.patch.object(dedup_gpu, "_torch", wraps=real_torch) as asked:
            try:
                first = dedup_gpu.compare_titles(titles, len(titles))
                second = dedup_gpu.compare_titles(titles, len(titles))
            except Exception as exc:  # the point of the case: nothing may be raised
                self.fail(f"a missing graphics library raised {exc!r}")
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(asked.call_count, 1)              # looked once in this process, then remembered
        self.assertIn("does not import", dedup_gpu._CHECKED["reason"])

    @on
    def test_apple_computers_stay_on_the_processor(self):
        titles = self.titles(SMALL + 50)
        with mock.patch.object(dedup_gpu, "_scan", REAL_SCAN), mock.patch.object(sys, "platform", "darwin"):
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
        self.assertEqual(dedup_gpu._CHECKED["reason"], "macOS has no CUDA")

    @on
    def test_no_usable_card_stays_on_the_processor(self):
        titles = self.titles(SMALL + 50)
        missing = mock.patch.object(dedup_gpu, "_torch", side_effect=dedup_gpu.Unavailable(
            "the graphics library is installed but no usable card was found", notable=True))
        with mock.patch.object(dedup_gpu, "_scan", REAL_SCAN), missing, self.assertLogs("coscreen.dedup_gpu", "WARNING"):
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
        self.assertIn("no usable card", dedup_gpu._CHECKED["reason"])

    @on
    def test_a_failed_self_check_is_remembered_for_the_process(self):
        wrong = FakeCard(answer=exact_except_the_sample)
        titles = self.titles(SMALL + 50)
        with mock.patch.object(dedup_gpu, "_scan", wrong), self.assertLogs("coscreen.dedup_gpu", "WARNING") as logs:
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
        self.assertEqual(len(wrong.calls), 1)              # the sample once; the pass itself was never trusted
        self.assertIn("differs from the processor's", dedup_gpu._CHECKED["reason"])
        self.assertTrue(any("stays on the processor in this process" in line for line in logs.output))

    @on
    @mock.patch.object(sys, "platform", "linux")  # Exercise the CUDA probe even on macOS.
    def test_a_driver_raising_at_the_self_check_keeps_the_import_on_the_processor(self):
        """`torch.cuda.is_available()` 自己抛错（驱动初始化出事）也是「这个进程里不用显卡」：
        一次真实的查重照常完成、结果就是处理器那一路，理由记下来了。"""
        articles, _ = library(SMALL + 400, seed=16)
        with self.switched_off:
            expected = outcome(articles)

        class Driver:
            class cuda:
                @staticmethod
                def is_available():
                    raise RuntimeError("driver boom")

        with mock.patch.object(dedup_gpu, "_scan", REAL_SCAN), \
                mock.patch.dict(sys.modules, {"torch": Driver}), \
                self.assertLogs("coscreen.dedup_gpu", "WARNING"):
            self.assertEqual(outcome(articles), expected)
        self.assertIn("asking the graphics library about the card failed (RuntimeError)",
                      dedup_gpu._CHECKED["reason"])

    @on
    def test_an_unexpected_self_check_failure_returns_none_without_raising(self):
        """自检的固定样本上出没料到的错（不是 Unavailable）：compare_titles 回 None、不抛。"""
        titles = self.titles(SMALL + 50)
        boom = FakeCard(fails=RuntimeError("unexpected self check boom"))
        try:
            with mock.patch.object(dedup_gpu, "_scan", boom), \
                    self.assertLogs("coscreen.dedup_gpu", "WARNING"):
                answer = dedup_gpu.compare_titles(titles, len(titles))
        except Exception as exc:  # the point of the case: nothing may be raised
            self.fail(f"an unexpected self-check failure raised {exc!r}")
        self.assertIsNone(answer)
        self.assertEqual(len(boom.calls), 1)
        self.assertIn("the self check failed on the card (RuntimeError)", dedup_gpu._CHECKED["reason"])

    @on
    def test_an_unexpected_self_check_failure_is_not_asked_again(self):
        """自检抛错之后这一进程记住了：再调用也不再去碰显卡。"""
        titles = self.titles(SMALL + 50)
        boom = FakeCard(fails=RuntimeError("unexpected self check boom"))
        with mock.patch.object(dedup_gpu, "_scan", boom), \
                self.assertLogs("coscreen.dedup_gpu", "WARNING"):
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
        self.assertEqual(len(boom.calls), 1)
        self.assertIn("the self check failed on the card (RuntimeError)", dedup_gpu._CHECKED["reason"])

    @on
    def test_a_processor_that_changed_its_answer_stops_the_card(self):
        titles = self.titles(SMALL + 50)
        with mock.patch.object(dedup_gpu, "EXPECTED_PAIRS", EXPECTED_PAIRS[:-1]):
            self.assertIsNone(dedup_gpu.compare_titles(titles, len(titles)))
        self.assertEqual(self.card.calls, [])              # the card was never asked
        self.assertIn("differs from the expectation fixed in the code", dedup_gpu._CHECKED["reason"])

    @on
    def test_the_self_check_is_done_once_and_the_card_is_used_after_it(self):
        titles = self.titles(SMALL + 50)
        with self.assertLogs("coscreen.dedup_gpu", "INFO") as logs:
            first = dedup_gpu.compare_titles(titles, len(titles))
            second = dedup_gpu.compare_titles(titles, len(titles))
        self.assertIsInstance(first, dedup_gpu.TitleRows)
        self.assertIsInstance(second, dedup_gpu.TitleRows)
        self.assertEqual(self.card.calls[0], (len(SAMPLE_TITLES), None, dedup_gpu.PAIR_LIMIT))
        self.assertEqual(len(self.card.calls), 3)          # the sample once, then one call per pass
        self.assertIsNone(dedup_gpu._CHECKED["reason"])
        self.assertEqual(sum("ran on the graphics card" in line for line in logs.output), 2)
        self.assertEqual(sum("self check passed" in line for line in logs.output), 1)

    @on
    def test_every_way_of_stepping_aside_gives_the_processor_answer(self):
        articles, _ = library(SMALL + 400, seed=4)
        with self.switched_off:
            expected = outcome(articles)
        failures = [dedup_gpu.Unavailable("the sieve lets more than 1000000 pairs through", notable=True),
                    dedup_gpu.Unavailable("more than 5000000 pairs of similar titles in this pass"),
                    dedup_gpu.Unavailable("the card ran out of memory", notable=True),
                    dedup_gpu.Unavailable("the card path failed (RuntimeError)", notable=True),
                    RuntimeError("something nobody expected")]
        for failure in failures:
            with self.subTest(failure=str(failure)):
                dedup_gpu._forget_self_check()

                def broken(titles, columns=None, *, pair_limit, **_):
                    if columns is None and len(titles) == len(SAMPLE_TITLES):
                        return processor_pairs(titles, columns)
                    raise failure

                with mock.patch.object(dedup_gpu, "_scan", broken), \
                        self.assertLogs("coscreen.dedup_gpu", "INFO") as logs:
                    self.assertEqual(outcome(articles), expected)
                self.assertTrue(any("ran on the processor instead of the card" in line for line in logs.output))
        self.assertNotEqual(expected[0], [])

    @on
    def test_sieve_leaks_too_long_together_step_back_to_the_processor(self):
        """「漏网配对的总长度」这条保护线（``SURVIVOR_CHARS``）触发时：这一遍退回处理器，
        结果就是处理器那一路，理由照实记进日志。"""
        articles, _ = library(SMALL + 400, seed=18)
        with self.switched_off:
            expected = outcome(articles)
        reason = (f"the pairs the sieve let through are too long together "
                  f"({dedup_gpu.SURVIVOR_CHARS + 1} characters)")

        def leaking(titles, columns=None, *, pair_limit, **_):
            if columns is None and len(titles) == len(SAMPLE_TITLES):
                return processor_pairs(titles, columns)
            raise dedup_gpu.Unavailable(reason, notable=True)

        dedup_gpu._forget_self_check()
        with mock.patch.object(dedup_gpu, "_scan", leaking), \
                self.assertLogs("coscreen.dedup_gpu", "INFO") as logs:
            self.assertEqual(outcome(articles), expected)
        self.assertTrue(any("too long together" in line for line in logs.output))
        self.assertGreater(len(expected[0]), 5)

    @on
    @mock.patch.object(sys, "platform", "linux")  # Exercise the CUDA probe even on macOS.
    def test_status_survives_a_driver_that_raises(self):
        """只读诊断命令：显卡库的调用出任何错都回「不能用、为什么」，不把栈甩出来。"""
        class Driver:
            class cuda:
                @staticmethod
                def is_available():
                    raise RuntimeError("driver boom")

        with mock.patch.object(dedup_gpu, "_scan", REAL_SCAN), mock.patch.dict(sys.modules, {"torch": Driver}):
            state = dedup_gpu.status()
        self.assertFalse(state["card"])
        self.assertIn("RuntimeError", state["reason"])

    @on
    @mock.patch.object(sys, "platform", "linux")  # Exercise the CUDA probe even on macOS.
    def test_status_says_why_without_touching_anything(self):
        with mock.patch.object(dedup_gpu, "MIN_CANDIDATES", 50_000), mock.patch.object(dedup_gpu, "_scan", REAL_SCAN), \
                mock.patch.dict(sys.modules, {"torch": None}):
            state = dedup_gpu.status()
        self.assertEqual(state["switch_on"], True)
        self.assertEqual(state["min_candidates"], 50_000)
        self.assertFalse(state["card"])
        self.assertIn("does not import", state["reason"])


class SameAnswerTests(CardCase):
    """With the stand-in giving the processor's answer, everything around the card hands out the same result."""

    def both(self, articles, **kwargs):
        with self.switched_off:
            return outcome(articles, **kwargs)

    def shared(self, articles, two_groups=False):
        """A fresh shared comparison with every article registered (active, or half active and half staged)."""
        fresh = dedup.TitleComparisons()
        half = len(articles) // 2
        if two_groups:
            fresh.register(articles[:half], "active")
            fresh.register(articles[half:], "staged", keys=[("record", number) for number in range(half)])
        else:
            fresh.register(articles, "active")
        return fresh

    @staticmethod
    def written(fresh):
        """What a shared comparison wrote: the pairs it counted and every pair in its adjacency table."""
        return fresh._pairs, sorted({(min(p, q), max(p, q)) for p in range(len(fresh._near)) for q in fresh._near[p]})

    @on
    def test_shared_comparison_in_column_chunks(self):
        """The processor path cuts every block of rows into chunks of columns. With a small chunk size it must
        give exactly what the card gives: the same pairs written, the same count, the same events."""
        for two_groups in (False, True):
            with self.subTest(two_groups=two_groups), mock.patch.object(dedup, "FUZZY_COLUMN_CHUNK", 100):
                articles, _ = library(SMALL + 450, seed=17)
                with self.switched_off:
                    fresh = self.shared(articles, two_groups)
                    expected = outcome(articles, compared=fresh)
                    written = self.written(fresh)             # the processor path, in chunks of 100 columns
                shared = self.shared(articles, two_groups)
                self.assertEqual(outcome(articles, compared=shared), expected)
                self.assertEqual(self.written(shared), written)
                self.assertGreater(written[0], 10)

    @on
    def test_find_duplicates_gives_the_same_pairs_in_the_same_order(self):
        for seed in range(1, 7):
            with self.subTest(seed=seed):
                articles, known = library(SMALL + 400, seed=seed, wall=12)
                expected = self.both(articles)
                self.assertEqual(outcome(articles), expected)
                self.assertGreater(len(expected[0]), 5)
                similar = {(i, j) for i, j in zip(*processor_pairs(normalized([a.title for a in articles])))}
                self.assertTrue({(i, j) for i, j, _ in known if _ in (0, 2, 3, 4)} <= similar)

    @on
    def test_truncation_is_the_same(self):
        articles, _ = library(SMALL + 400, seed=8, wall=40)
        with mock.patch.object(dedup, "FUZZY_PAIR_LIMIT", 3):
            expected = self.both(articles)
            self.assertEqual(outcome(articles), expected)
        self.assertIn("已截断", expected[1])

    @on
    def test_progress_is_reported_the_same_way(self):
        articles, _ = library(SMALL + 450, seed=9)
        seen = []
        dedup.find_duplicates(articles, progress_callback=lambda stage, done, total: seen.append((stage, done, total)))
        with self.switched_off:
            reference = []
            dedup.find_duplicates(articles, progress_callback=lambda stage, done, total: reference.append((stage, done, total)))
        self.assertEqual(seen, reference)
        self.assertEqual(seen[0], ("exact", len(articles), len(articles)))
        self.assertEqual(seen[-1], ("fuzzy", len(articles), len(articles)))
        self.assertEqual(len(seen), 1 + (len(articles) + 63) // 64)

    @on
    def test_a_callback_that_stops_the_work_stops_it_the_same_way(self):
        articles, _ = library(SMALL + 450, seed=10)

        class Cancelled(Exception):
            pass

        def callback(stage, done, total):
            if stage == "fuzzy" and done >= 128:
                raise Cancelled(done)

        with self.assertRaises(Cancelled) as stopped:
            dedup.find_duplicates(articles, progress_callback=callback)
        self.assertEqual(stopped.exception.args, (128,))
        with self.switched_off, self.assertRaises(Cancelled) as reference:
            dedup.find_duplicates(articles, progress_callback=callback)
        self.assertEqual(reference.exception.args, (128,))

    @on
    def test_the_shared_comparison_takes_its_rows_from_the_card(self):
        articles, _ = library(SMALL + 400, seed=11)
        with self.switched_off:
            expected = outcome(articles, compared=self.shared(articles))      # the processor, shared too
        shared = self.shared(articles)
        self.assertEqual(outcome(articles, compared=shared), expected)
        self.assertEqual(self.card.calls[1], (len(articles), None, dedup.FUZZY_SHARED_PAIR_LIMIT))
        self.assertFalse(shared.given_up)

    @on
    def test_new_against_existing_counts_both_sides_towards_the_minimum(self):
        articles, _ = library(2 * SMALL + 200, seed=12)
        expected = self.both(articles)
        shared = self.shared(articles, two_groups=True)
        self.assertEqual(outcome(articles, compared=shared), expected)
        half = len(articles) // 2
        cross = [call for call in self.card.calls[1:] if call[1] is not None]
        self.assertEqual([call[:2] for call in cross], [(half, half)])
        self.assertLessEqual(cross[0][2], dedup.FUZZY_SHARED_PAIR_LIMIT)

    @on
    def test_a_shared_comparison_below_the_minimum_stays_on_the_processor(self):
        articles, _ = library(2 * SMALL + 200, seed=13)
        half = len(articles) // 2
        for minimum, asked in ((len(articles) + 1, []), (half + 1, [(half, half)])):
            with self.subTest(minimum=minimum):
                dedup_gpu._forget_self_check()
                with self.switched_off:
                    expected = outcome(articles, compared=self.shared(articles, two_groups=True))
                with mock.patch.object(dedup_gpu, "MIN_CANDIDATES", minimum):
                    self.assertEqual(outcome(articles, compared=self.shared(articles, two_groups=True)), expected)
                self.assertEqual([call[:2] for call in self.card.calls[1:]], asked)   # at the lower minimum only the cross job
        self.assertEqual(self.card.calls[0][0], len(SAMPLE_TITLES))   # and the self check ran before it

    @on
    def test_a_shared_comparison_that_cannot_keep_its_pairs_gives_up_the_same_way(self):
        articles, _ = library(SMALL + 400, seed=14, wall=60)
        with mock.patch.object(dedup, "FUZZY_SHARED_PAIR_LIMIT", 500):
            with self.switched_off:
                expected = outcome(articles, compared=self.shared(articles))  # gives up on the processor, then compares by itself
            shared = self.shared(articles)
            self.assertEqual(outcome(articles, compared=shared), expected)
            self.assertTrue(shared.given_up)
            # the card itself refusing to keep that many pairs ends the same way
            dedup_gpu._forget_self_check()

            def refusing(titles, columns=None, *, pair_limit, **_):
                rows, columns_out = processor_pairs(titles, columns)
                if len(rows) > pair_limit:
                    raise dedup_gpu.Unavailable(f"more than {pair_limit} pairs of similar titles in this pass")
                return rows, columns_out

            with mock.patch.object(dedup_gpu, "_scan", refusing), \
                    self.assertLogs("coscreen.dedup_gpu", "INFO") as logs:
                other = self.shared(articles)
                self.assertEqual(outcome(articles, compared=other), expected)
            self.assertTrue(other.given_up)
            self.assertTrue(any("instead of the card" in line for line in logs.output))

    @on
    def test_shared_progress_is_reported_the_same_way(self):
        articles, _ = library(SMALL + 450, seed=15)
        seen = []
        dedup.find_duplicates(articles, compared=self.shared(articles),
                              progress_callback=lambda stage, done, total: seen.append((stage, done, total)))
        with self.switched_off:
            reference = []
            dedup.find_duplicates(articles, compared=self.shared(articles),
                                  progress_callback=lambda stage, done, total: reference.append((stage, done, total)))
        self.assertEqual(seen, reference)
        self.assertEqual(seen[-1], ("fuzzy", len(articles), len(articles)))


class ShapeTests(unittest.TestCase):
    def test_rows_hand_back_chunks_and_later_columns(self):
        rows = dedup_gpu.TitleRows(np.array([1, 1, 2, 5]), np.array([3, 4, 4, 0]))
        self.assertEqual(rows.pairs, 4)
        block_rows, block_columns = rows.block(0, 3)
        self.assertEqual(block_rows.tolist(), [1, 1, 2])
        self.assertEqual(block_columns.tolist(), [3, 4, 4])
        self.assertEqual(rows.block(2, 6)[0].tolist(), [0, 3])            # rows counted from the start of the chunk
        self.assertEqual(rows.block(2, 6)[1].tolist(), [4, 0])
        self.assertEqual([later.tolist() for later in rows.later(0, 3)], [[], [3, 4], [4]])
        self.assertEqual([later.tolist() for later in rows.later(1, 3)], [[2, 3], [3]])

    def test_the_limits_are_the_agreed_ones(self):
        self.assertEqual(dedup_gpu.MIN_CANDIDATES, 50_000)
        self.assertEqual(dedup_gpu.SURVIVOR_LIMIT, 1_000_000)
        self.assertEqual(dedup_gpu.PAIR_LIMIT, 5_000_000)
        self.assertGreater(dedup_gpu.SURVIVOR_CHARS, 0)

    def test_the_card_library_stays_out_of_the_dependencies_and_the_installers(self):
        for name in ("build/requirements-app.txt", "build/requirements-test.txt", "build/build_linux.sh",
                     "build/build_macos.sh", "build/build_windows.bat", "build/installer.iss", "build/installer.nsi"):
            with self.subTest(file=name):
                text = (ROOT / name).read_text(encoding="utf-8", errors="replace").lower()
                self.assertNotIn("torch", text)
                self.assertNotIn("cuda", text)


# --------------------------------------------------------------------------- the real card
def _card_in_this_process() -> bool:
    try:
        import torch
    except Exception:
        return False
    return bool(torch.cuda.is_available())


IN_PROCESS = _card_in_this_process()
#: A Python that has the graphics library and a usable card; the kernel is run there when this process has none.
OTHER_PYTHON = os.environ.get("REVIEWFLOW_TEST_GPU_PYTHON", "")
RUNNER = textwrap.dedent('''
    import json
    import sys
    import numpy as np
    from coscreen import dedup_gpu
    titles = np.load(sys.argv[1], allow_pickle=False).tolist()
    try:
        if sys.argv[2] == "-":
            rows, columns = dedup_gpu._scan(titles, None, pair_limit=int(sys.argv[4]), survivors_limit=int(sys.argv[5]))
        else:
            split = int(sys.argv[2])
            rows, columns = dedup_gpu._scan(titles[:split], titles[split:], pair_limit=int(sys.argv[4]),
                                            survivors_limit=int(sys.argv[5]))
    except dedup_gpu.Unavailable as exc:
        print(json.dumps({"unavailable": str(exc)}), flush=True)
        raise SystemExit(0)
    np.savez(sys.argv[3], rows=rows, columns=columns)
    print(json.dumps({"pairs": int(len(rows))}), flush=True)
''')


def card_pairs(titles, columns=None, pair_limit=None, survivors_limit=None):
    """The real kernel's answer. In this process when it can run here, otherwise in the other interpreter.
    When the kernel refuses the pass it raises :class:`dedup_gpu.Unavailable` with the reason, as in the product."""
    pair_limit = dedup_gpu.PAIR_LIMIT if pair_limit is None else pair_limit
    survivors_limit = dedup_gpu.SURVIVOR_LIMIT if survivors_limit is None else survivors_limit
    if IN_PROCESS:
        return dedup_gpu._scan(titles, columns, pair_limit=pair_limit, survivors_limit=survivors_limit)
    if not OTHER_PYTHON:
        raise unittest.SkipTest("no graphics library: this case needs one")
    with tempfile.TemporaryDirectory(prefix="rf_dedup_gpu_card_") as folder:
        folder = Path(folder)
        source, target, runner = folder / "titles.npy", folder / "pairs.npz", folder / "run_card.py"
        runner.write_text(RUNNER, encoding="utf-8", newline="\n")
        every = list(titles) if columns is None else [*titles, *columns]
        np.save(source, np.array(every, dtype=np.str_))
        split = "-" if columns is None else str(len(titles))
        # Whatever the caller put on the path stays after the work tree (on one machine a shim that keeps numpy
        # from asking a service that stands still); the runner itself only needs the work tree on it.
        on_path = [str(ROOT)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else [])
        environment = dict(os.environ, PYTHONPATH=os.pathsep.join(on_path), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        finished = subprocess.run([OTHER_PYTHON, "-B", "-X", "utf8", str(runner), str(source), split, str(target),
                                   str(pair_limit), str(survivors_limit)], env=environment, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=1800)
        line = [line for line in finished.stdout.splitlines() if line.startswith("{")]
        if finished.returncode != 0 or not line:
            raise AssertionError(f"the card process failed ({finished.returncode}):\n{finished.stderr[-3000:]}\n"
                                 f"{finished.stdout[-1000:]}")
        answer = json.loads(line[-1])
        if "unavailable" in answer:
            raise dedup_gpu.Unavailable(answer["unavailable"])
        with np.load(target) as loaded:
            return loaded["rows"], loaded["columns"]


def listed(rows, columns):
    return sorted(zip(rows.tolist(), columns.tolist()))


def sampled_reference(titles, blocks):
    """RapidFuzz's answer for ``blocks`` chunks of 64 rows spread over the list, each against the rows after it."""
    count = len(titles)
    step = max(((count - 1) // blocks) // 64 * 64, 64)
    starts = sorted({start - start % 64 for start in range(0, count, step)})
    reference = []
    for start in starts:
        scores = process.cdist(titles[start:start + 64], titles[start:], scorer=fuzz.token_set_ratio,
                               score_cutoff=config.FUZZY_TITLE_THRESHOLD, workers=-1)
        hit_rows, hit_columns = scores.nonzero()
        for row, column in zip(hit_rows.tolist(), hit_columns.tolist()):
            if column > row:
                reference.append((start + row, start + column))
    return reference, {start + offset for start in starts for offset in range(min(64, count - start))}


needs_card = unittest.skipUnless(IN_PROCESS or OTHER_PYTHON, "no graphics library: the card cases need one")


@needs_card
class CardTests(unittest.TestCase):
    """The real kernel against RapidFuzz."""

    def test_the_fixed_sample_is_the_same_pair_by_pair_in_the_same_order(self):
        rows, columns = card_pairs(list(SAMPLE_TITLES))
        self.assertEqual(list(zip(rows.tolist(), columns.tolist())), list(EXPECTED_PAIRS))

    def test_the_fixed_sample_two_sided(self):
        rows, columns = card_pairs(list(SAMPLE_TITLES[:200]), list(SAMPLE_TITLES[100:]))
        scores = process.cdist(SAMPLE_TITLES[:200], SAMPLE_TITLES[100:], scorer=fuzz.token_set_ratio,
                               score_cutoff=config.FUZZY_TITLE_THRESHOLD, workers=-1)
        hit_rows, hit_columns = scores.nonzero()
        self.assertEqual(listed(rows, columns), sorted(zip(hit_rows.tolist(), hit_columns.tolist())))

    def test_a_large_vocabulary_with_words_out_of_order(self):
        rng = random.Random(7)
        letters = "abcdefghijklmnopqrstuvwxyz"
        words = list(dict.fromkeys("".join(rng.choice(letters) for _ in range(rng.randint(3, 12))) for _ in range(3000)))
        weights = [1.0 / (number + 1) for number in range(len(words))]
        stop = ["the", "of", "and", "in", "a", "on", "for", "with", "to", "study", "review"]
        titles = [" ".join(rng.choices(stop, k=rng.randint(1, 4)) + rng.choices(words, weights=weights, k=rng.randint(8, 16)))
                  for _ in range(2000)]
        for number in rng.sample(range(len(titles)), 150):
            chosen = titles[number].split()
            titles[rng.randrange(len(titles))] = " ".join(chosen[:-1] if number % 2 else chosen[:4] + chosen[6:])
        titles = normalized(titles)
        rows, columns = card_pairs(titles)
        self.assertEqual(listed(rows, columns), listed(*processor_pairs(titles)))
        self.assertGreater(len(rows), 20)

    def test_titles_in_chinese_without_spaces(self):
        titles, known = chinese_titles(2000, seed=3)
        titles = normalized(titles)
        rows, columns = card_pairs(titles)
        reference = processor_pairs(titles)
        self.assertEqual(listed(rows, columns), listed(*reference))
        self.assertGreater(len(reference[0]), 20)

    def test_dense_titles_whose_sieve_leaks_are_still_right(self):
        """Words that all look alike defeat the sieve: most pairs need the exact distance, and it must still agree."""
        rng = random.Random(3)
        words = [f"word{number:04d}" for number in range(40_000)]
        titles = [" ".join(rng.sample(words, 12)) for _ in range(600)]
        for number in range(560, 600):                  # near-duplicates that only the exact distance can decide
            chosen = titles[number - 400].split()
            if number % 2:
                chosen[number % 12] = rng.choice(words)
            else:
                chosen = chosen[:-1]
            titles[number] = " ".join(chosen)
        titles = normalized(titles)
        rows, columns = card_pairs(titles)
        reference = processor_pairs(titles)
        self.assertEqual(listed(rows, columns), listed(*reference))
        self.assertGreater(len(reference[0]), 10)

    def test_too_many_pairs_the_sieve_cannot_decide_step_back_to_the_processor(self):
        rng = random.Random(3)
        words = [f"word{number:04d}" for number in range(40_000)]
        titles = normalized([" ".join(rng.sample(words, 12)) for _ in range(1500)])
        with self.assertRaises(dedup_gpu.Unavailable) as refused:
            card_pairs(titles, survivors_limit=1000)
        self.assertIn("lets more than 1000 pairs through", str(refused.exception))

    def test_too_many_similar_pairs_step_back_to_the_processor(self):
        titles = normalized(["the same title as every other one"] * 300
                           + [f"a different title number {number}" for number in range(300)])
        with self.assertRaises(dedup_gpu.Unavailable) as refused:
            card_pairs(titles, pair_limit=1000)
        self.assertIn("more than 1000 pairs of similar titles", str(refused.exception))

    def _large_english(self, count, seed):
        articles, known = library(count, seed=seed, planted=500)
        titles = normalized([article.title for article in articles])
        rows, columns = card_pairs(titles)
        self.assertEqual(rows.tolist(), sorted(rows.tolist()))
        for low in range(len(rows)):
            if low and rows[low] == rows[low - 1]:
                self.assertGreater(columns[low], columns[low - 1])
        mine = list(zip(rows.tolist(), columns.tolist()))
        reference, compared_rows = sampled_reference(titles, 24)
        self.assertEqual([pair for pair in mine if pair[0] in compared_rows], reference)
        sure = {(i, j) for i, j, kind in known if kind in (0, 2, 3, 4)}
        self.assertTrue(sure <= set(mine))
        for i, j in mine[:2000]:
            self.assertGreaterEqual(fuzz.token_set_ratio(titles[i], titles[j]), config.FUZZY_TITLE_THRESHOLD)

    def test_fifty_thousand_titles(self):
        self._large_english(50_000, seed=21)

    def test_one_hundred_thousand_titles(self):
        self._large_english(100_000, seed=22)


if __name__ == "__main__":
    unittest.main()
