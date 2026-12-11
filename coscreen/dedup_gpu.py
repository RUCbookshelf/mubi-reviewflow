"""查重里「标题像不像」的两两比较，有可用的显卡时在显卡上算（可选，不在依赖清单里）。

一次导入里没有 DOI 的候选满五万条、装着能用的显卡计算库、开关开着、自检通过，这一遍的
两两比较就在显卡上一次算完；其余情况一律照原来的办法用处理器（那段代码原样不动）。
两条路算出来的「哪两行标题相似」逐对相同、先后顺序相同，所以作者门、同组冗余边、上限
截断还是用原来的那段循环，只是「这一行和哪些列相似」换个来源。

怎么算（推导和逐对验证见验证报告）：

1. 每一行对它后面的每一列做两个点乘（显卡最擅长的运算）：
   ``M`` = 两个标题公共词的（词长 + 1）之和的三倍，整数，精确；
   ``common`` = 两个标题「相邻两个字符」计数公共部分的一个上界。
2. 只看长度的两项相似度和「一边的词全是公共词就给 100」，都等价于整数比较
   ``33 * V >= 27 * U + 6``（V 是公共词的（词长 + 1）之和，U 是这个标题自己的）。成立的直接留下。
3. 剩下的配对：插入或删除一个字符最多改变三个「相邻字符对」，所以编辑距离有一个下界；
   下界已经超过允许值的，第三项一定不到 90，扔掉。拿不准的（下面叫「漏网」）才真的算编辑距离，
   再用和 RapidFuzz 一模一样的公式判断。这一步也是精确的。

保护（哪一条触发，这一遍都改用处理器从头算，不让用户等一条更慢的路）：

- 漏网的配对超过 :data:`SURVIVOR_LIMIT`（「筛子」怕的是用词高度雷同的标题）；
- 记下的相似对超过调用方给的 ``pair_limit``；
- 显存不够（显卡是和别的程序共用的，不去抢）、任何一块出错、苹果系统、库没装、导入失败。
  显卡那条路上没料到的异常也一样退回处理器，导入不会因此失败。

显卡计算库用到的时候才导入。这个进程里第一次用之前先自检：拿一份固定的小样本
（:mod:`coscreen.dedup_gpu_sample`）显卡和处理器各算一遍，逐对、按顺序比，还和写死在代码里的
期望值比；不一样，这个进程里就不再用显卡，理由写进日志。
"""

from __future__ import annotations

import logging
import math
import sys
import threading
import time
from collections.abc import Sequence

import numpy as np

from coscreen import runtime_switches
from coscreen.dedup_gpu_sample import EXPECTED_PAIRS, RAW_TITLES, TITLES as SAMPLE_TITLES

logger = logging.getLogger(__name__)

#: 这一遍里没有 DOI 的候选到多少条才请显卡。验证里 1 万条算上加载显卡库只有 3 倍左右，
#: 2 万条 12–13 倍，5 万条 49–56 倍；用户定的是 5 万条。
MIN_CANDIDATES = 50_000

#: 漏网的配对（筛子拿不准、要真的算编辑距离的）最多允许多少对。依据：合成库里漏网极少
#: （5 万条 4,618 对、10 万条 19,026 对，每百万对里约 4 对）；显卡算一对漏网约每秒 1–1.7 万对，
#: 100 万对最多约 100 秒，而处理器 5 万条要 350 秒、10 万条 1,300 秒——到这个数还比处理器快 3 倍以上。
#: 用词高度雷同的标题会让漏网按平方涨（反例：2,000 条里八成的配对漏网），再多的就不值得了。
SURVIVOR_LIMIT = 1_000_000

#: 漏网配对两个串加起来的总字符数上限。编辑距离的花费和「长度的乘积」成正比：验证里一份
#: 带超长词的样本 11.8 万对漏网用了 62 秒。正常标题一对几十到一百多个字符，100 万对也远到不了这个数。
SURVIVOR_CHARS = 200_000_000

#: 一遍里最多记下多少对「标题相似」（两个整数一对，500 万对约 80 MB）。超过就交回处理器：
#: 那已经是成片同模板的标题，交回处理器算出来的结果一样。
PAIR_LIMIT = 5_000_000

_ROWS = 512               # 每一块的行数（是处理器那边的 64 行的整倍数）
_CELL_LIMIT = 60_000_000  # 每一块列的浮点数上限（约 240 MB）
_BATCH = 4096             # 一次一起算编辑距离的配对数
_INF = 1 << 20
_MARGIN = 512 * 2**20     # 除了算得出来的那些以外，再给显卡驱动留的余量


class Unavailable(Exception):
    """这一遍用不了显卡。``args[0]`` 是理由；``notable`` 为真表示值得提醒用户（库装着却没用上）。"""

    def __init__(self, reason: str, notable: bool = False) -> None:
        super().__init__(reason)
        self.notable = notable


class TitleRows:
    """一遍已经比完的标题：哪两行相似。行号、列号都是调用方给的那个清单里的下标。"""

    def __init__(self, rows: np.ndarray, columns: np.ndarray) -> None:
        self._rows = rows        # 升序；同一行里列也升序
        self._columns = columns
        #: 相似的配对数
        self.pairs = int(len(rows))

    def block(self, start: int, end: int) -> tuple[np.ndarray, np.ndarray]:
        """行在 ``[start, end)`` 里的配对：(行下标, 列下标) 两个数组，按 (行, 列) 升序。

        行下标相对 ``start``（0 起），和 RapidFuzz 对这一块的 ``nonzero()`` 同一个口径。"""
        low, high = np.searchsorted(self._rows, [start, end])
        return self._rows[low:high] - start, self._columns[low:high]

    def later(self, start: int, end: int) -> list[np.ndarray]:
        """``[start, end)`` 每一行：和它相似、排在它后面的各列，给的是相对 ``start`` 的偏移（升序）。"""
        low, high = np.searchsorted(self._rows, [start, end])
        rows, columns = self._rows[low:high], self._columns[low:high]
        return [columns[rows == index] - start for index in range(start, end)]


# ---------------------------------------------------------------------------
# 显卡上的那一段：只用 numpy 和显卡计算库
# ---------------------------------------------------------------------------

def _torch():
    """用到才导入显卡计算库；装不了、没有显卡、苹果系统都回 Unavailable。"""
    if sys.platform == "darwin":
        raise Unavailable("macOS has no CUDA")
    try:
        import torch
    except Exception as exc:  # 没装，或者装坏了
        raise Unavailable(f"the graphics library does not import ({type(exc).__name__})") from exc
    if not torch.cuda.is_available():
        raise Unavailable("the graphics library is installed but no usable card was found", notable=True)
    return torch


def _encode(titles: Sequence[str]) -> dict:
    """比较形式的标题 → 词的编号、每个词出现在哪些标题里、每个标题的常数、字符对的特征。"""
    vocabulary: dict[str, int] = {}
    token_sets = []
    for title in titles:
        words = set(title.split())
        for word in words:
            vocabulary.setdefault(word, len(vocabulary))
        token_sets.append(words)
    words = list(vocabulary)
    count = len(titles)
    size_vocabulary = len(words)
    word_len = np.array([len(word) for word in words], dtype=np.int64)
    widest = max(map(len, token_sets))
    tokens = np.full((count, max(widest, 1)), -1, dtype=np.int64)
    for row, words_ in enumerate(token_sets):
        ids = sorted(vocabulary[word] for word in words_)
        tokens[row, :len(ids)] = ids
    present = tokens >= 0
    flat_word = tokens[present]
    flat_row = np.nonzero(present)[0]
    order = np.lexsort((flat_row, flat_word))
    postings = flat_row[order]                       # 每个词出现在哪些标题里（升序）
    posting_ptr = np.concatenate([[0], np.cumsum(np.bincount(flat_word, minlength=max(size_vocabulary, 1)))])
    lengths = np.where(present, word_len[tokens], 0)
    unit = (lengths + present).sum(axis=1)           # 每个标题的 sum(len(word) + 1)
    # 每个词「前后各补一个空格」后的相邻字符对。编号是精确的（不做哈希：并了桶只会让「相差多少」变小，方向就反了）
    pair_ids: dict[tuple[str, str], int] = {}
    coded = []
    for word in words:
        padded = " " + word + " "
        ids = []
        for first, second in zip(padded, padded[1:]):
            index = pair_ids.get((first, second))
            if index is None:
                index = pair_ids[(first, second)] = len(pair_ids)
            ids.append(index)
        coded.append(np.array(ids, dtype=np.int64))
    width = max(len(pair_ids), 1)
    title_pairs = [np.concatenate([coded[word] for word in row if word >= 0]) if row.max() >= 0 else np.zeros(0, dtype=np.int64)
                   for row in tokens]
    return {"token_sets": token_sets, "tokens": tokens, "word_len": word_len, "unit": unit,
            "postings": postings, "posting_ptr": posting_ptr, "title_pairs": title_pairs,
            "width": width, "largest_word": max((len(word) for word in words), default=0)}


def _features(data: dict, count: int) -> np.ndarray:
    """(2 * width, count) 的浮点矩阵：上半是「这个字符对出现过没有」，下半是「多出来的次数开平方」。"""
    width, title_pairs = data["width"], data["title_pairs"]
    features = np.zeros((2 * width, count), dtype=np.float32)
    step = max(1, 4_000_000 // width)                # 每一段的计数约 32 MB
    for begin in range(0, count, step):
        end = min(begin + step, count)
        sizes = [len(pairs) for pairs in title_pairs[begin:end]]
        owner = np.repeat(np.arange(end - begin), sizes)
        flat = np.concatenate(title_pairs[begin:end])
        counts = np.bincount(owner * width + flat, minlength=(end - begin) * width).reshape(end - begin, width)
        features[:width, begin:end] = (counts >= 1).T
        features[width:, begin:end] = np.sqrt(np.maximum(counts - 1, 0)).T
    return features


def _set_precision(torch, mode: str):
    """tf32：显卡的 11 位尾数快速格式（小的整数点乘是精确的）；ieee：普通的单精度。回原来的设置。"""
    try:
        previous = torch.backends.cuda.matmul.fp32_precision
        torch.backends.cuda.matmul.fp32_precision = mode
        return ("fp32_precision", previous)
    except (AttributeError, TypeError):
        previous = torch.backends.cuda.matmul.allow_tf32
        torch.backends.cuda.matmul.allow_tf32 = mode == "tf32"
        return ("allow_tf32", previous)


def _restore_precision(torch, saved) -> None:
    try:
        setattr(torch.backends.cuda.matmul, saved[0], saved[1])
    except (AttributeError, TypeError):  # pragma: no cover - 显卡库的版本在两次调用之间不会变
        pass


def _ranges(flat: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> np.ndarray:
    """把 flat[starts[i]:ends[i]] 这些长短不一的段一次取出来（不写 Python 循环）。"""
    lengths = ends - starts
    offsets = np.repeat(starts - np.concatenate([[0], np.cumsum(lengths)[:-1]]), lengths)
    return flat[np.arange(int(lengths.sum())) + offsets]


def _pair_scan(data: dict, torch, device, row_count: int, column_start: int, total: int, ahead_only: bool,
               pair_limit: int, survivors_limit: int) -> tuple[np.ndarray, np.ndarray]:
    """第 1–3 步。回 (相似的配对, 漏网的配对)，都是 (行, 列) 两列的 int64 数组，按 (行, 列) 升序。
    相似的配对里列是给出去的下标；漏网的配对里列是整份清单里的下标（后面要用词集）。"""
    tokens, width = data["tokens"], data["width"]
    word_len = data["word_len"]
    unit = data["unit"].astype(np.float64)

    def to_gpu(array):
        return torch.from_numpy(array).to(device)

    feature_gpu = to_gpu(data["features"])                                    # (2 * width, count)
    threshold_gpu = to_gpu((27.0 * unit + 6.0).astype(np.float32))            # 33 * V >= 27 * U + 6
    row_gpu = to_gpu((3.0 * unit).astype(np.float32))                         # 3 * ceil((Ua + Ub - 2) / 10) = floor((3Ua + 3Ub + 21) / 10)
    size_gpu = to_gpu((unit * 0.998 - 2.0).astype(np.float32))                # 一共 -4，再给开平方那一步每边 0.2% 的余量
    postings, posting_ptr = data["postings"], data["posting_ptr"]
    kept, survivors, kept_total, survivor_total = [], [], 0, 0
    column_offset = 0 if ahead_only else column_start    # 给出去的列下标：自己比自己时就是清单里的下标
    for start in range(0, row_count, _ROWS):
        end = min(start + _ROWS, row_count)
        block_tokens = tokens[start:end]
        local = np.unique(block_tokens[block_tokens >= 0])
        size = max(len(local), 1)
        positions = np.searchsorted(local, block_tokens)
        valid = block_tokens >= 0
        rows_index = np.broadcast_to(np.arange(end - start)[:, None], positions.shape)
        indicator = np.zeros((end - start, size), dtype=np.float32)
        indicator.reshape(-1)[rows_index[valid] * size + positions[valid]] = 1.0
        row_weight = to_gpu(indicator)
        if len(local):
            row_weight *= to_gpu((3.0 * (word_len[local] + 1)).astype(np.float32))[None, :]
        row_bigram = feature_gpu[:, start:end].t().contiguous()
        rows_threshold = threshold_gpu[start:end, None]
        rows_row = row_gpu[start:end, None]
        rows_size = size_gpu[start:end, None]
        first_column = start if ahead_only else column_start    # 自己比自己：只看排在每一行后面的列
        # 从第一列起，每一列里有这个块的哪些词：(词在这一块里的序号, 列)，按列排好，整块只搬上显卡一次
        if len(local):
            where = _ranges(postings, posting_ptr[local], posting_ptr[local + 1])
            place = np.repeat(np.arange(len(local)), posting_ptr[local + 1] - posting_ptr[local])
            shown = where >= first_column
            column = where[shown] - first_column
            place = place[shown]
            order = np.argsort(column, kind="stable")
            column, place = column[order], place[order]
        else:
            column = place = np.zeros(0, dtype=np.int64)
        place_gpu, column_gpu = to_gpu(place), to_gpu(column)
        # 一块的列数：列的稠密矩阵（词数 × 列数）和这一块的中间结果（行数 × 列数）都不超过 _CELL_LIMIT 个浮点数
        chunk = max(1, min(total - column_start, _CELL_LIMIT // size, _CELL_LIMIT // _ROWS))
        for begin in range(first_column, total, chunk):
            column_end = min(begin + chunk, total)
            tile = column_end - begin
            columns_gpu = torch.zeros((size, tile), dtype=torch.float32, device=device)
            low, high = np.searchsorted(column, [begin - first_column, column_end - first_column])
            if high > low:
                index = place_gpu[low:high] * tile + (column_gpu[low:high] - (begin - first_column))
                columns_gpu.view(-1).index_fill_(0, index, 1.0)
            shared = (row_weight @ columns_gpu) * 11.0                          # 33 * V
            common = row_bigram @ feature_gpu[:, begin:column_end]
            accepted = (shared >= rows_threshold) | (shared >= threshold_gpu[begin:column_end][None, :])
            allowance = torch.div(rows_row + row_gpu[begin:column_end][None, :] + 21.0, 10.0, rounding_mode="floor")
            through = (rows_size + size_gpu[begin:column_end][None, :]).sub_(common, alpha=2.0) <= allowance
            if ahead_only:
                later = torch.arange(tile, device=device) + begin > torch.arange(start, end, device=device)[:, None]
                accepted &= later
                through &= later
            found = accepted.nonzero(as_tuple=False)
            kept_total += found.shape[0]
            if kept_total > pair_limit:
                raise Unavailable(f"more than {pair_limit} pairs of similar titles in this pass")
            if found.shape[0]:
                found[:, 0] += start
                found[:, 1] += first_column - column_offset
                kept.append(found.cpu().numpy())
            rest = through & ~accepted
            rest_count = int(rest.sum().item())
            survivor_total += rest_count
            if survivor_total > survivors_limit:
                raise Unavailable(f"the sieve lets more than {survivors_limit} pairs through", notable=True)
            if rest_count:
                # 漏网的先按整份清单里的下标记，后面要用它们的词集
                found = rest.nonzero(as_tuple=False)
                found[:, 0] += start
                found[:, 1] += first_column
                survivors.append(found.cpu().numpy())
            del columns_gpu, shared, common, accepted, allowance, through, rest
        del row_weight, row_bigram, place_gpu, column_gpu
    def stack(parts):
        if not parts:
            return np.zeros((0, 2), dtype=np.int64)
        joined = np.concatenate(parts)
        return joined[np.lexsort((joined[:, 1], joined[:, 0]))]
    return stack(kept), stack(survivors)


def _indel_distances(strings: list[tuple[str, str]], torch, device) -> np.ndarray:
    """每一对 (A, B) 的编辑距离（只许插入和删除）：按反对角线递推，一批配对同时算。"""
    result = np.empty(len(strings), dtype=np.int64)
    order = np.argsort([len(a) + len(b) for a, b in strings], kind="stable")
    for begin in range(0, len(order), _BATCH):
        chosen = order[begin:begin + _BATCH]
        left = [strings[k][0] for k in chosen]
        right = [strings[k][1] for k in chosen]
        batch = len(chosen)
        pmax = max(map(len, left))
        tmax = max(max(map(len, right)), 1)
        pattern = np.zeros((batch, pmax + 1), dtype=np.int32)
        text = np.zeros((batch, tmax), dtype=np.int32)
        for row, (a, b) in enumerate(zip(left, right)):
            if a:
                pattern[row, 1:len(a) + 1] = np.frombuffer(a.encode("utf-32-le"), dtype=np.int32)
            if b:
                text[row, :len(b)] = np.frombuffer(b.encode("utf-32-le"), dtype=np.int32)
        pattern_gpu = torch.from_numpy(pattern).to(device)
        text_gpu = torch.from_numpy(text).to(device)
        plen = torch.tensor([len(a) for a in left], device=device)
        tlen = torch.tensor([len(b) for b in right], device=device)
        columns = pmax + 1
        position = torch.arange(columns, device=device)
        previous2 = torch.full((batch, columns), _INF, dtype=torch.int32, device=device)
        previous2[:, 0] = 0                                     # 对角线 0：D[0][0]
        previous = torch.full((batch, columns), _INF, dtype=torch.int32, device=device)
        previous[:, 0] = 1                                      # 对角线 1：D[0][1]
        if columns > 1:
            previous[:, 1] = 1                                  # 对角线 1：D[1][0]
        scores = torch.full((batch,), -1, dtype=torch.int32, device=device)
        scores = torch.where(plen + tlen < 2, (plen + tlen).to(torch.int32), scores)   # 有一个是空串：距离就是另一个的长度
        infinite = torch.full((batch, 1), _INF, dtype=torch.int32, device=device)
        for step in range(2, pmax + tmax + 1):
            index = (step - 1 - position).clamp(0, tmax - 1)
            letters = text_gpu.gather(1, index.expand(batch, columns))
            cost = (pattern_gpu != letters).to(torch.int32) * 2
            above = torch.cat([infinite, previous[:, :-1]], dim=1)
            diagonal = torch.cat([infinite, previous2[:, :-1]], dim=1)
            current = torch.minimum(torch.minimum(above + 1, previous + 1), diagonal + cost)
            if step <= pmax:
                current[:, step:] = _INF                        # 第 0 列左边的格子不存在
                current[:, step] = torch.where(plen >= step, step, _INF)      # D[step][0]
            current[:, 0] = torch.where(tlen >= step, step, _INF)             # D[0][step]
            finished = (plen + tlen == step).nonzero().squeeze(1)
            if finished.numel():
                scores[finished] = current[finished].gather(1, plen[finished][:, None]).squeeze(1)
            previous2, previous = previous, current
        result[chosen] = scores.cpu().numpy()
        del pattern_gpu, text_gpu, previous, previous2, current
    return result


def _scan(titles: Sequence[str], columns: Sequence[str] | None = None, *, pair_limit: int,
          survivors_limit: int = SURVIVOR_LIMIT, survivors_chars: int = SURVIVOR_CHARS) -> tuple[np.ndarray, np.ndarray]:
    """``titles``（比较形式）每一行对每一列：标题相似（>= 90）的配对，(行, 列) 两个数组，按 (行, 列) 升序。

    ``columns`` 不给：行和列都是 ``titles``，只要排在每一行后面的列（和处理器的分块一个口径）。
    给了：每一行对 ``columns`` 的每一列都要，列下标是 ``columns`` 里的下标。

    用不了显卡、哪一条保护触发了，抛 :class:`Unavailable`。
    """
    torch = _torch()
    row_count = len(titles)
    ahead_only = columns is None
    column_start = 0 if ahead_only else row_count
    total = row_count if ahead_only else row_count + len(columns)
    every = list(titles) if ahead_only else [*titles, *columns]
    saved = None
    try:
        device = torch.device("cuda")
        data = _encode(every)
        width, largest_word = data["width"], data["largest_word"]
        count = len(every)
        needed = (2 * width * count * 4 + 9 * _CELL_LIMIT * 4 + 8 * _ROWS * max(width, 1) * 4
                  + _BATCH * 4096 * 4 * 8 + _MARGIN)
        free_bytes = torch.cuda.mem_get_info(device)[0]
        if needed > free_bytes:
            raise Unavailable(f"the card has {free_bytes / 2**30:.1f} GB free and this pass needs about {needed / 2**30:.1f} GB",
                              notable=True)
        saved = _set_precision(torch, "tf32" if largest_word <= 681 else "ieee")   # 3 * (len + 1) 要在 11 位尾数里保持精确
        data["features"] = _features(data, count)
        kept, survivors = _pair_scan(data, torch, device, row_count, column_start, total, ahead_only,
                                     pair_limit, survivors_limit)
        del data["features"]
        # ---- 漏网的配对：真的算编辑距离，再用 token_set_ratio 第三项的公式
        token_sets = data["token_sets"]
        strings, facts, chars = [], [], 0
        for i, j in survivors:
            set_i, set_j = token_sets[i], token_sets[j]
            left, right = " ".join(sorted(set_i - set_j)), " ".join(sorted(set_j - set_i))
            sect = len(" ".join(set_i & set_j))
            strings.append((left, right))
            chars += len(left) + len(right)
            sect_ab = sect + (sect != 0) + len(left)
            sect_ba = sect + (sect != 0) + len(right)
            facts.append((sect_ab + sect_ba, math.ceil((sect_ab + sect_ba) * (1 - 90 / 100))))
        if chars > survivors_chars:
            raise Unavailable(f"the pairs the sieve let through are too long together ({chars} characters)", notable=True)
        distances = _indel_distances(strings, torch, device) if strings else np.zeros(0, dtype=np.int64)
        third = []
        for (i, j), (length_sum, cutoff), distance in zip(survivors, facts, distances):
            if token_sets[i] and token_sets[j] and distance <= cutoff:
                score = 100 - 100 * int(distance) / length_sum
                if score >= 90:
                    third.append((int(i), int(j)))
    except Unavailable:
        raise
    except getattr(torch.cuda, "OutOfMemoryError", RuntimeError) as exc:
        raise Unavailable("the card ran out of memory", notable=True) from exc
    except Exception as exc:
        raise Unavailable(f"the card path failed ({type(exc).__name__})", notable=True) from exc
    finally:
        if saved is not None:
            _restore_precision(torch, saved)
        torch.cuda.empty_cache()                # 显卡是和别的程序共用的：用完就还回去
    if third:
        extra = np.array(third, dtype=np.int64)
        extra[:, 1] -= 0 if ahead_only else row_count     # 给出去的列下标是 columns 里的下标
        rows = np.concatenate([kept[:, 0], extra[:, 0]])
        columns_out = np.concatenate([kept[:, 1], extra[:, 1]])
        order = np.lexsort((columns_out, rows))
        return rows[order], columns_out[order]
    return kept[:, 0].copy(), kept[:, 1].copy()


# ---------------------------------------------------------------------------
# 自检和分派
# ---------------------------------------------------------------------------

_CHECK_LOCK = threading.Lock()
_CHECKED: dict[str, str | None] = {}      # 这个进程里自检做过之后：{"reason": None（通过）或理由}


def _processor_pairs(titles: Sequence[str]) -> list[tuple[int, int]]:
    """处理器（RapidFuzz）在固定样本上的答案：和 find_duplicates 自己比时同一种取法。"""
    from rapidfuzz import fuzz, process

    from coscreen import config

    scores = process.cdist(titles, titles, scorer=fuzz.token_set_ratio, score_cutoff=config.FUZZY_TITLE_THRESHOLD,
                           workers=-1)
    hit_rows, hit_columns = scores.nonzero()
    ahead = hit_columns > hit_rows
    return list(zip(hit_rows[ahead].tolist(), hit_columns[ahead].tolist()))


def _run_self_check() -> str | None:
    """回 None 表示可以用显卡；否则回不能用的理由。"""
    try:
        from coscreen.dedup import normalize_title_candidate

        titles = [normalize_title_candidate(title) for title in RAW_TITLES]
    except Exception as exc:  # pragma: no cover - 产品自己的规范化函数不会坏
        return f"the fixed sample could not be normalized ({type(exc).__name__})"
    if titles != list(SAMPLE_TITLES):
        return "title normalization changed since the fixed sample was written"
    try:
        processor = _processor_pairs(titles)
    except Exception as exc:
        return f"the processor could not compare the fixed sample ({type(exc).__name__})"
    if processor != list(EXPECTED_PAIRS):
        return "the processor's answer on the fixed sample differs from the expectation fixed in the code"
    try:
        rows, columns = _scan(titles, None, pair_limit=PAIR_LIMIT)
    except Unavailable as exc:
        return str(exc)
    if list(zip(rows.tolist(), columns.tolist())) != list(EXPECTED_PAIRS):
        return "the card's answer on the fixed sample differs from the processor's"
    return None


def _self_check() -> str | None:
    """这个进程里第一次用显卡之前做一次自检，结果记住；之后不再重做（没通过也不再试）。"""
    with _CHECK_LOCK:
        if "reason" not in _CHECKED:
            _CHECKED["reason"] = _run_self_check()
            if _CHECKED["reason"] is None:
                logger.info("The graphics card is usable for the fuzzy title comparison (self check passed).")
            else:
                logger.warning("Fuzzy title comparison stays on the processor in this process: %s", _CHECKED["reason"])
        return _CHECKED["reason"]


def _forget_self_check() -> None:
    """只给测试用：把自检的结果忘掉，下一次用显卡之前重新自检。"""
    with _CHECK_LOCK:
        _CHECKED.clear()


def compare_titles(titles: Sequence[str], candidates: int, *, columns: Sequence[str] | None = None,
                   pair_limit: int = PAIR_LIMIT) -> TitleRows | None:
    """这一遍标题的两两比较：能用显卡就在显卡上一次算完，回 :class:`TitleRows`；否则回 None，调用方照原来的办法比。

    ``titles`` 是比较形式的标题（规范化之后），``candidates`` 是这一次比较里有资格的候选数（调用方现成的数）。
    ``columns`` 给了就是每一行对它比（新进的 × 已有的那种），不给就是自己和自己比、只要排在后面的列。
    这个函数不抛异常：哪一条保护触发了、中间出了什么错，都回 None，理由写进日志。
    """
    if not runtime_switches.FUZZY_SCAN_ON_GPU or candidates < MIN_CANDIDATES:
        return None
    reason = _self_check()
    if reason is not None:
        return None
    started = time.perf_counter()
    try:
        rows, columns_out = _scan(titles, columns, pair_limit=pair_limit)
    except Unavailable as exc:
        level = logging.WARNING if exc.notable else logging.INFO
        logger.log(level, "Fuzzy title comparison ran on the processor instead of the card (%d candidates): %s",
                   candidates, exc)
        return None
    except Exception as exc:   # 显卡那条路上任何没料到的错：一样退回处理器，不让导入失败
        logger.warning("Fuzzy title comparison ran on the processor instead of the card (%d candidates): "
                       "unexpected %s", candidates, type(exc).__name__)
        return None
    result = TitleRows(rows, columns_out)
    logger.info("Fuzzy title comparison ran on the graphics card: %d candidates, %d similar pairs, %.2f s",
                candidates, result.pairs, time.perf_counter() - started)
    return result


def status() -> dict[str, object]:
    """只读：这个环境里查重的标题比较能不能用显卡、为什么。不碰数据目录。"""
    answer: dict[str, object] = {"switch_on": bool(runtime_switches.FUZZY_SCAN_ON_GPU), "min_candidates": MIN_CANDIDATES,
                                 "platform": sys.platform}
    if sys.platform == "darwin":
        answer.update(card=False, reason="macOS has no CUDA")
        return answer
    try:
        import torch
    except Exception as exc:
        answer.update(card=False, reason=f"the graphics library does not import ({type(exc).__name__})")
        return answer
    answer["library"] = getattr(torch, "__version__", "unknown")
    if not torch.cuda.is_available():
        answer.update(card=False, reason="the graphics library is installed but no usable card was found")
        return answer
    answer["card_name"] = torch.cuda.get_device_name(0)
    answer["card_memory_free_gb"] = round(torch.cuda.mem_get_info()[0] / 2**30, 1)
    reason = _self_check()
    answer.update(card=reason is None, reason=reason or "self check passed")
    return answer
