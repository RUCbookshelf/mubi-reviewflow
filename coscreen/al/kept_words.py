"""按文本记住分词的结果：一个任务一个库文件，同一段文本只分一次词。

排序要用的词数（:class:`~coscreen.al.word_counts.WordCounts`）在这里按文本的内容
摘要存取：文献没改，摘要不变，分词就不用重做；文献改了，摘要变了，自然重新分。
内存里留着的几份词数也按内容认（这些文本合起来的指纹），不靠文献库的版本号。
文件是任务目录里的 ``word_counts.cache``（一个 SQLite 库；后缀不叫库，换数据文件夹
的时候它就只被照抄、不当成产品数据库核对），可以随时删掉重建，不进任务包。

- 一个后端里只有算排序的那个线程写它。分词的时候不开着文件，一批分完了才打开、
  写一下、关上：Windows 下打开着的文件不能删除、改名，任务目录要挪走的时候才不会
  被它挡住。挪之前调用方先调 :func:`stand_aside`：等文件关了，算排序的线程就不再
  去开那个目录里的文件；挪完了或者没挪成，再调 :func:`resume`。
- 文件坏了：挪到一边（``word_counts.cache.broken``）重新建。开不了、写不进去
  （任务目录只读、正被别的进程占着）：这一次直接分词，结果只放在内存里，下一次
  照常来试。
- 分词规则改了（产品升级）而旧记录还在：规则有版本号（``TOKENIZE_RULES_VERSION``，
  改规则的人加一），记录按版本分开，旧版本的记录不会被用（用到这个文件的时候顺手
  删掉）；另外每次用的时候抽几段文本重新分词对一遍，对不上就把这种分词设置的
  记录全部作废、重新建。

文件里两张表：``words``（每个词一个编号，只增不删）和 ``texts``（分词设置、文本
摘要、这段文本的词和次数）。词数里的编号就是 ``words`` 里的编号。
"""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from coscreen.al.features import TOKENIZE_RULES_VERSION, TfidfVectorizer
from coscreen.al.word_counts import WordCounts

__all__ = ["FolderSetAside", "KeptWords", "kept_words_path", "resume", "stand_aside"]

logger = logging.getLogger(__name__)

#: 现在的文件格式；改了格式就把旧文件整个挪开。
_FORMAT = "1"
#: 第一次建的时候每批分多少段文本：分完一批写一批，内存里只放一批的词。
_BATCH = 2_000
#: 每次读的时候抽几段文本重新分词对一遍。
_PROBES = 6
#: 每种分词设置在内存里留最近用过的这么几份词数（一份十万篇文献的词数有几百 MB，
#: 所以只留两份：几个筛选员的文献一样时用的是同一份，不会换来换去）。
_REMEMBERED = 2
_PAIR = np.dtype("<i4")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS words (id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS texts (
    kind TEXT NOT NULL, digest BLOB NOT NULL, entries BLOB NOT NULL,
    PRIMARY KEY (kind, digest)) WITHOUT ROWID;
"""

# 哪些任务的文件正开着、哪些任务目录被告知要挪走了。同一个任务的文件可能有几个
# KeptWords 实例在用（内存里留的那几个被挤出去以后，算排序的线程手上还拿着一个），
# 所以记在模块里，不记在实例上。
_REGISTRY_LOCK = threading.Lock()
_OPENING: set[str] = set()
_ASIDE: set[str] = set()


def kept_words_path(task_dir: os.PathLike | str) -> Path:
    """任务目录里记分词结果的那个文件。"""
    return Path(task_dir) / "word_counts.cache"


class FolderSetAside(RuntimeError):
    """这个任务的目录要挪走了：不再去开它里面的文件。这一次算排序到这里为止。"""


def _key(task_dir: os.PathLike | str) -> str:
    return os.path.normcase(str(kept_words_path(task_dir)))


def stand_aside(task_dir: os.PathLike | str, timeout: float) -> bool:
    """任务目录要挪走（删除任务、彻底删除）：等它的文件用完，之后算排序的不再去开它。

    文件只在写的时候开着，一批写完就关，所以等不了多久。返回是不是等到了（没等到
    就是还有文件开着，这时候挪目录在 Windows 上会失败）。挪完了或者没挪成，调用方
    都要调 :func:`resume`。
    """
    key = _key(task_dir)
    with _REGISTRY_LOCK:
        _ASIDE.add(key)
    deadline = time.monotonic() + timeout
    while True:
        with _REGISTRY_LOCK:
            if key not in _OPENING:
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def resume(task_dir: os.PathLike | str) -> None:
    """任务目录又可以用了（没删成，或者从回收站恢复了）。"""
    with _REGISTRY_LOCK:
        _ASIDE.discard(_key(task_dir))


def _digest(text: str) -> bytes:
    """文本的内容摘要：同一段文本永远同一个值。"""
    return hashlib.blake2b(text.encode("utf-8"), digest_size=16).digest()


def _fingerprint(digests: Sequence[bytes]) -> bytes:
    """这些文本合起来的指纹：文献换了、改了、顺序变了，指纹就变。"""
    return hashlib.blake2b(b"".join(digests), digest_size=16).digest()


def _setting(purpose: str, vectorizer: TfidfVectorizer) -> str:
    """用途（给谁用的文本）加文本里的分词规则版本加分词设置（n-gram、中文是否按二字组）：
    不同的互不相干。"""
    low, high = vectorizer.ngram_range
    return f"{purpose}:{TOKENIZE_RULES_VERSION}:{low}:{high}:{int(vectorizer.cjk_bigram)}"


def _base_code(error: sqlite3.DatabaseError) -> int | None:
    """这个错误的基本错误码。

    SQLite 给的常是带细节的扩展码（「被占着」有被占着的几种来由，都是 5 加上 256 的
    倍数），基本码才说明是哪一种错。
    """
    code = getattr(error, "sqlite_errorcode", None)
    return None if code is None else code & 0xFF


def _broken_code(error: sqlite3.DatabaseError) -> bool:
    """这个错误是不是「这个文件根本不是（或不再是）一个库」。"""
    code = _base_code(error)
    names = (getattr(sqlite3, "SQLITE_NOTADB", None), getattr(sqlite3, "SQLITE_CORRUPT", None))
    return code is not None and code in names


#: 「文件正被别的进程占着」的基本错误码（Python 3.11 起才带在错误上；更早的版本认不出来）。
_BUSY_CODES = tuple(code for code in (getattr(sqlite3, "SQLITE_BUSY", None),
                                     getattr(sqlite3, "SQLITE_LOCKED", None))
                    if code is not None)


class KeptWords:
    """一个任务的分词结果：任务目录里的一个文件，加上内存里最近用过的那几份词数。"""

    def __init__(self, path: os.PathLike | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        # 每种分词设置最近用过的几份词数，按这些文本合起来的指纹记
        self._kept: dict[str, OrderedDict[bytes, WordCounts]] = {}
        self._ordered: tuple[int, np.ndarray] | None = None

    def counts(self, texts: Sequence[str], vectorizer: TfidfVectorizer,
               purpose: str) -> WordCounts:
        """这几段文本按这个分词设置数好的词；这些文本上次数过就直接给上一次的。

        ``texts`` 要给全这个用途下的全部文本（任务里的全部文献）：文件里只留这些，
        别的当作过时删掉。认文本只认内容——哪一份文献库、什么版本都不用管：文本
        一样，词数就一样。

        文件用不了（只读、被占着、坏了）就现算一份：和读出来的一样用，只是下次
        还得现算。任务目录要挪走了，抛 :class:`FolderSetAside`。
        """
        setting = _setting(purpose, vectorizer)
        digests = [_digest(text) for text in texts]
        fingerprint = _fingerprint(digests)
        with self._lock:
            recent = self._kept.setdefault(setting, OrderedDict())
            counted = recent.get(fingerprint)
            if counted is not None:
                recent.move_to_end(fingerprint)
                return counted
            built = self._read(setting, digests, vectorizer, texts)
            if built is None:
                return WordCounts.of_sequences(
                    vectorizer._ngrams(vectorizer._tokenize(text)) for text in texts)
            recent[fingerprint] = built
            while len(recent) > _REMEMBERED:
                recent.popitem(last=False)
            return built

    # ------------------------------------------------------------------
    # 内部：文件
    # ------------------------------------------------------------------

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """开一下文件：用完就关。任务目录要挪走了就不再开。"""
        key = os.path.normcase(str(self.path))
        with _REGISTRY_LOCK:
            if key in _ASIDE:
                raise FolderSetAside("任务目录要挪走了，不再打开记分词结果的文件")
            _OPENING.add(key)
        try:
            connection = sqlite3.connect(str(self.path), timeout=30.0)
            try:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=NORMAL")
                connection.executescript(_SCHEMA)
                yield connection
                connection.commit()
            except BaseException:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
                raise
            finally:
                connection.close()
        finally:
            with _REGISTRY_LOCK:
                _OPENING.discard(key)

    def _set_aside(self) -> bool:
        """把坏文件挪开（连同它的日志），下一次重新建。挪不动就当它不存在。"""
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(self.path) + suffix)
            if not source.exists():
                continue
            try:
                os.replace(source, Path(str(self.path) + suffix + ".broken"))
            except OSError:
                return False
        return True

    def _read(self, setting: str, digests: Sequence[bytes], vectorizer: TfidfVectorizer,
              texts: Sequence[str]) -> WordCounts | None:
        """读出这些文本的词数；文件用不了返回 ``None``（调用方现算）。"""
        for attempt in (0, 1):
            try:
                return self._load(setting, digests, vectorizer, texts)
            except OSError as error:
                logger.warning("the word counts file cannot be used; counting the words again "
                               "this time: %s", error)
                return None
            except sqlite3.DatabaseError as error:
                if _base_code(error) in _BUSY_CODES:
                    # 另一个进程正写着这个文件：这一次直接分词，下次照常来读
                    logger.warning("the word counts file is busy; counting the words again this time")
                    return None
                if attempt or not _broken_code(error) or not self._set_aside():
                    logger.warning("the word counts file cannot be read; counting the words "
                                   "again this time", exc_info=True)
                    return None
                logger.warning("the word counts file is broken; starting it again")
        return None

    def _load(self, setting: str, digests: Sequence[bytes], vectorizer: TfidfVectorizer,
              texts: Sequence[str]) -> WordCounts:
        with self._open() as connection:
            stored = connection.execute(
                "SELECT value FROM meta WHERE key='format'").fetchone()
            if stored is None:
                connection.execute("INSERT INTO meta(key, value) VALUES ('format', ?)",
                                   (_FORMAT,))
            elif stored[0] != _FORMAT:
                connection.execute("DELETE FROM texts")
                connection.execute("DELETE FROM words")
                connection.execute("UPDATE meta SET value=? WHERE key='format'",
                                   (_FORMAT,))
                self._ordered = None    # 词的编号从头再来，字母顺序重查
            self._drop_other_rules(connection)
            known = self._known(connection, setting)
            if known and not self._probes_agree(connection, setting, known, vectorizer, texts, digests):
                # 分词规则和记录对不上：这种设置的记录全部作废，重来
                connection.execute("DELETE FROM texts WHERE kind=?", (setting,))
                known = set()
        missing = [index for index, digest in enumerate(digests) if digest not in known]
        if missing:
            for begin in range(0, len(missing), _BATCH):
                self._add(setting, vectorizer, texts, digests, missing[begin:begin + _BATCH])
            with self._open() as connection:
                self._forget_the_rest(connection, setting, digests)
            self._ordered = None
        with self._open() as connection:
            return self._assemble(connection, setting, digests)

    def _known(self, connection: sqlite3.Connection, setting: str) -> set[bytes]:
        """这种分词设置下，文件里有哪些文本（只取摘要，不取记录）。"""
        return {row[0] for row in connection.execute(
            "SELECT digest FROM texts WHERE kind=?", (setting,))}

    def _drop_other_rules(self, connection: sqlite3.Connection) -> None:
        """别的分词规则版本留下的记录不会再被用到：删掉，文件不白白变大。
        记录的名字是「用途:规则版本:n-gram 下限:n-gram 上限:中文是否二字组」。"""
        connection.execute(
            "DELETE FROM texts WHERE CAST(substr(kind, instr(kind, ':') + 1, "
            "instr(substr(kind, instr(kind, ':') + 1), ':') - 1) AS INTEGER) != ?",
            (TOKENIZE_RULES_VERSION,))

    def _probes_agree(self, connection: sqlite3.Connection, setting: str, known: set[bytes],
                      vectorizer: TfidfVectorizer, texts: Sequence[str],
                      digests: Sequence[bytes]) -> bool:
        """抽几段文本重新分词，和记录对一遍。"""
        known_indices = [index for index, digest in enumerate(digests) if digest in known]
        chosen = np.linspace(0, len(known_indices) - 1, num=min(_PROBES, len(known_indices))).astype(int)
        for index in sorted({int(known_indices[position]) for position in chosen}):
            counted = Counter(vectorizer._ngrams(vectorizer._tokenize(texts[index])))
            stored = connection.execute(
                "SELECT entries FROM texts WHERE kind=? AND digest=?",
                (setting, digests[index])).fetchone()[0]
            if self._kept_entries(connection, stored) != list(counted.items()):
                return False
        return True

    def _kept_entries(self, connection: sqlite3.Connection, blob: bytes) -> list[tuple[str, int]]:
        connection.execute("CREATE TEMP TABLE IF NOT EXISTS asked (id INTEGER PRIMARY KEY)")
        connection.execute("DELETE FROM asked")
        pairs = np.frombuffer(blob, dtype=_PAIR).reshape(-1, 2)
        connection.executemany("INSERT INTO asked(id) VALUES (?)",
                               ((int(identifier),) for identifier in pairs[:, 0]))
        names = dict(connection.execute(
            "SELECT words.id, words.text FROM words JOIN asked ON words.id = asked.id"))
        return [(names[int(identifier)], int(count)) for identifier, count in pairs]

    def _add(self, setting: str, vectorizer: TfidfVectorizer, texts: Sequence[str],
             digests: Sequence[bytes], part: Sequence[int]) -> None:
        """把这些文本分词（这时不开着文件），再打开文件：词记进 ``words``，每段文本的
        词和次数记进 ``texts``。"""
        counted = WordCounts.of_sequences(
            vectorizer._ngrams(vectorizer._tokenize(texts[index])) for index in part)
        with self._open() as connection:
            connection.execute(
                "CREATE TEMP TABLE IF NOT EXISTS wanted (text TEXT PRIMARY KEY) WITHOUT ROWID")
            connection.executemany(
                "INSERT INTO wanted(text) VALUES (?)",
                ((word,) for word in counted.words or ()))
            connection.execute("INSERT OR IGNORE INTO words(text) SELECT text FROM wanted")
            numbers = dict(connection.execute(
                "SELECT words.text, words.id FROM words JOIN wanted ON words.text = wanted.text"
            ).fetchall())
            numbered = np.fromiter((numbers[word] for word in counted.words or ()),
                                   dtype=np.int64, count=counted.size)
            pairs = np.column_stack((
                numbered[counted.terms] if counted.size else np.zeros(0, dtype=np.int64),
                counted.counts.astype(np.int64))).astype(_PAIR)
            connection.executemany(
                "INSERT OR REPLACE INTO texts(kind, digest, entries) VALUES (?, ?, ?)",
                ((setting, digests[index],
                  pairs[counted.starts[position]:counted.starts[position + 1]].tobytes())
                 for position, index in enumerate(part)))

    def _forget_the_rest(self, connection: sqlite3.Connection, setting: str,
                         digests: Sequence[bytes]) -> None:
        """这个用途下不在这些文本里的记录删掉（文献改了、删了之后留下的）。"""
        connection.execute(
            "CREATE TEMP TABLE IF NOT EXISTS current (digest BLOB PRIMARY KEY) WITHOUT ROWID")
        connection.executemany("INSERT INTO current(digest) VALUES (?)",
                               ((digest,) for digest in set(digests)))
        connection.execute(
            "DELETE FROM texts WHERE kind=? AND digest NOT IN (SELECT digest FROM current)",
            (setting,))

    def _assemble(self, connection: sqlite3.Connection, setting: str,
                  digests: Sequence[bytes]) -> WordCounts:
        """把这些文本的记录从文件里顺着读出来，直接放进数组（不先把全部记录攒在内存里）。"""
        sizes = dict(connection.execute(
            "SELECT digest, length(entries) FROM texts WHERE kind=?", (setting,)).fetchall())
        lengths = np.fromiter((sizes.get(digest, 0) // 8 for digest in digests),
                              dtype=np.int64, count=len(digests))
        starts = np.zeros(len(digests) + 1, dtype=np.int64)
        np.cumsum(lengths, out=starts[1:])
        terms = np.empty(int(starts[-1]), dtype=np.int64)
        counts = np.empty(terms.shape, dtype=np.float64)
        places: dict[bytes, list[int]] = {}
        for position, digest in enumerate(digests):
            if lengths[position]:
                places.setdefault(digest, []).append(position)
        for digest, blob in connection.execute(
                "SELECT digest, entries FROM texts WHERE kind=?", (setting,)):
            for position in places.get(digest, ()):     # 内容相同的几段文本共用一份记录
                begin, end = starts[position], starts[position + 1]
                pairs = np.frombuffer(blob, dtype=_PAIR).reshape(-1, 2)
                terms[begin:end] = pairs[:, 0]
                counts[begin:end] = pairs[:, 1]
        size = int(terms.max()) + 1 if len(terms) else 0
        return WordCounts(starts, terms, counts, size,
                          order=lambda: self._alphabetical(_appearing(terms, size)))

    def _alphabetical(self, appearing: np.ndarray) -> np.ndarray:
        """这些文本里出现的词（``appearing``，编号从小到大）按词的字母顺序排好之后的编号。

        词的字母顺序就是 SQLite 按文本排序的顺序（都是按码点从小到大），顺着索引读
        出来就是，不用排。别的分词设置用过的词、删掉的文本留下的词不在这些文本里，
        不算进来。词的总数变了就重读一遍。
        """
        with self._lock:
            try:
                with self._open() as connection:
                    total = int(connection.execute("SELECT COUNT(*) FROM words").fetchone()[0])
                    if self._ordered is None or self._ordered[0] != total:
                        ids = np.fromiter(
                            (row[0] for row in connection.execute("SELECT id FROM words ORDER BY text")),
                            dtype=np.int64, count=total)
                        # 编号从 1 起、中间有空号：每个编号在字母顺序里排第几，没用的记 -1
                        ranks = np.full(int(ids.max()) + 1 if len(ids) else 0, -1, dtype=np.int64)
                        ranks[ids] = np.arange(len(ids))
                        self._ordered = (total, ranks)
            except (OSError, sqlite3.DatabaseError) as error:
                raise RuntimeError("分词结果的文件读不了，查不到词的字母顺序") from error
            ranks = self._ordered[1]
            if appearing.size and (appearing[-1] >= ranks.size or np.any(ranks[appearing] < 0)):
                raise RuntimeError("分词结果的文件里少了这些文本用到的词，查不到词的字母顺序")
            return appearing[np.argsort(ranks[appearing], kind="stable")]


def _appearing(terms: np.ndarray, size: int) -> np.ndarray:
    """这些词数里出现过的编号，从小到大。"""
    appearing = np.zeros(size, dtype=bool)
    appearing[terms] = True
    return np.flatnonzero(appearing)
