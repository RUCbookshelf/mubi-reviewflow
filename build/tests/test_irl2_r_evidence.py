"""任务 2 T2-B：独立 R 对照证据的可复核性（不需要 R，也不需要重跑）。

证据文件由 ``make_evidence.py``（草稿工具，不入库）在真实 R 环境生成，放在
``build/tests/fixtures/irl2/r-evidence/``。它们**不是**断言的输入源——数值
断言在 ``test_irl2_r_reproduction.py`` 里独立重跑；这里只保证：

1. 每个证据文件结构完整（环境版本、脚本版本、逐项结果、容差档、摘要）；
2. 每条记录都是 ``passed``，没有 ``failed``；
3. 引用的 R/metafor 版本与证据里记录的一致；
4. 证据里不含本机绝对路径（不得泄露私人路径）；
5. 每个 ``VERIFIED_PROFILES`` 条目都能追到一份对应证据（T2-B 晋升提交后）。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "build" / "tests" / "fixtures" / "irl2" / "r-evidence"
sys.path.insert(0, str(REPO))

from coscreen import reproduction  # noqa: E402

_REQUIRED_KEYS = ("schema", "case", "run_id", "snapshot_hash", "support_level",
                  "measure", "model", "ci_method", "script_version", "generated_at",
                  "environment", "status", "summary", "items")


def _evidence_files() -> list[Path]:
    return sorted(path for path in EVIDENCE.glob("*.json") if path.name != "index.json")


def test_evidence_directory_exists_and_has_index():
    assert EVIDENCE.is_dir(), EVIDENCE
    index = json.loads((EVIDENCE / "index.json").read_text(encoding="utf-8"))
    assert index["schema"] == "reviewflow.reproduction.evidence-index/1"
    listed = {case["path"] for case in index["cases"]}
    assert listed == {path.name for path in _evidence_files()}


def test_index_sha256_matches_files_on_disk():
    """索引里的 SHA-256 必须与磁盘字节一致（证据自校验）。"""
    import hashlib

    index = json.loads((EVIDENCE / "index.json").read_text(encoding="utf-8"))
    for case in index["cases"]:
        path = EVIDENCE / case["path"]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == case["sha256"], case["path"]


def test_evidence_files_are_lf_and_utf8():
    for path in _evidence_files() + [EVIDENCE / "index.json"]:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, path.name
        raw.decode("utf-8")


def test_every_evidence_record_passed_with_complete_fields():
    files = _evidence_files()
    assert files, "no evidence records"
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        for key in _REQUIRED_KEYS:
            assert key in payload, (path.name, key)
        assert payload["status"] == "passed", (path.name, payload["status"])
        assert payload["summary"]["passed"] is True, path.name
        assert payload["summary"]["n_failed"] == 0, path.name
        assert payload["environment"]["r"], path.name
        assert payload["environment"]["metafor"], path.name
        assert payload["items"], path.name
        for item in payload["items"]:
            assert item["tolerance_profile"], (path.name, item["item"])
            assert item["pass"] is True, (path.name, item["item"], item["abs_diff"])


def test_evidence_names_no_absolute_local_path():
    pattern = re.compile(r"(?:[A-Za-z]:[\\/]|/home/|/Users/)")
    for path in _evidence_files() + [EVIDENCE / "index.json"]:
        text = path.read_text(encoding="utf-8")
        assert not pattern.search(text), path.name


def test_profile_promotion_traces_to_evidence():
    """晋升条目必须能追到一份通过的证据（空表时此项自动成立）。"""
    if not reproduction.VERIFIED_PROFILES:
        return
    by_file = {path.name: json.loads(path.read_text(encoding="utf-8"))
               for path in _evidence_files()}
    for entry in reproduction.VERIFIED_PROFILES:
        evidence_ref = entry[8] if len(entry) > 8 else None
        assert evidence_ref, entry
        name = Path(evidence_ref).name
        assert name in by_file, (entry, name)
        record = by_file[name]
        assert record["status"] == "passed", name
        assert record["algorithm_version"] == entry[0], (name, entry)
        assert record["measure"] == entry[1], (name, entry)
        assert record["model"] == entry[2], (name, entry)
        assert record["ci_method"] == entry[3], (name, entry)
        assert record["script_version"] == entry[4], (name, entry)
        assert entry[5] in record["environment"]["r"], (name, entry)
        assert record["environment"]["metafor"] == entry[6], (name, entry)
        assert record["summary"]["passed"] is True, name
        # 条目记录的实测最大差不得低于证据里的实际最大相对差（否则是虚报）。
        recorded = float(entry[9])
        measured = record["summary"]["max_rel_diff"]
        assert recorded >= measured, (name, recorded, measured)
