# -*- coding: utf-8 -*-
"""两版编码冻结的逐格对比（纯函数，无 I/O）。

输入两版冻结（``coscreen.coding_consensus.get_freeze`` 回的记录），按
「文献 × 字段」逐格比，产出对比回话：

- ``summary``：没变 / 改了 / 新增 / 去掉 各多少格；
- ``cells``：只列有变化的格，按（文献键, 字段键）排序；超过 ``cell_limit``
  条时只回前 ``cell_limit`` 条并标 ``truncated``（``total_changes`` 仍是
  真实总数）；
- ``same_chain``：新版的 ``previous_freeze_id`` 是否正好指向旧版；
- ``base`` / ``head``：两版的基本信息（编号、名字、第几版、冻结时间、冻结人）。

值的相同判定：多选按多重集合（顺序不同算相同）；数值按数值（``12`` 与
``12.0`` 算相同）；其余按原值相等。理由不参与比较——只改了理由、值没变
的格算没变。冻结快照里每个（文献, 字段）只有一条记录；若传入的清单出现
重复键，靠后的记录覆盖靠前的。

本模块不读库、不调接口、不打印，不依赖任何第三方库；同一份输入永远得到
同一份输出。
"""
from __future__ import annotations

from typing import Any

#: 有变化的格最多回多少条；超出的只计入 total_changes 并标 truncated。
CELL_LIMIT = 2000

_INFO_KEYS = ("id", "name", "version", "created_at", "frozen_by")


def _values_equal(left: Any, right: Any) -> bool:
    """按字段语义判值相同：多选按多重集合、数值按数值、其余原值相等。"""
    if isinstance(left, list) and isinstance(right, list):
        try:
            # 多重集合比：元素个数与各元素的份数都要一样（"a","a","b" 和
            # "a","b","b" 不同），顺序不算（"a","b" 和 "b","a" 相同）。
            return sorted(left) == sorted(right)
        except TypeError:  # 选项里混着不可比的类型时退回按表现次序比
            return sorted(left, key=repr) == sorted(right, key=repr)
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left == right


def _half(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "value": record.get("value"),
        "rationale": record.get("rationale"),
        "consensus_id": record.get("id"),
    }


def compare_freeze_snapshots(
    base: dict[str, Any], head: dict[str, Any], *, cell_limit: int = CELL_LIMIT,
) -> dict[str, Any]:
    """比两版冻结，回对比回话（形状见模块 docstring）。"""
    base_cells = {(r["item_key"], r["field_key"]): r for r in base["records"]}
    head_cells = {(r["item_key"], r["field_key"]): r for r in head["records"]}
    cells: list[dict[str, Any]] = []
    unchanged = 0
    for key in sorted(set(base_cells) | set(head_cells)):
        old, new = base_cells.get(key), head_cells.get(key)
        if old is not None and new is not None:
            if _values_equal(old.get("value"), new.get("value")):
                unchanged += 1
                continue
            change = "changed"
        elif new is not None:
            change = "added"
        else:
            change = "removed"
        cells.append({
            "item_key": key[0],
            "field_key": key[1],
            "change": change,
            "base": _half(old),
            "head": _half(new),
        })
    counts = {"changed": 0, "added": 0, "removed": 0}
    for cell in cells:
        counts[cell["change"]] += 1
    return {
        "base": {key: base[key] for key in _INFO_KEYS},
        "head": {key: head[key] for key in _INFO_KEYS},
        "same_chain": head.get("previous_freeze_id") == base.get("id"),
        "summary": {"unchanged": unchanged, **counts},
        "cells": cells[:cell_limit],
        "truncated": len(cells) > cell_limit,
        "total_changes": len(cells),
    }
