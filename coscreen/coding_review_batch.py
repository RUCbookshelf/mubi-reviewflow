"""Batch save of coding review results for the coding review desk.

Adopting many matching cells in one click sends one request with all the
cells. Every cell goes through the same storage rule as the single-cell
save, and the whole batch shares one team write window: when any cell is
refused the window rolls back, so the shared store keeps all cells or none.

The request body model and the sentences the route answers with live here,
so the route registration stays one small block in the API file.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

#: One request records at most this many cells; the page splits larger
#: adoption runs into several requests.
MAX_BATCH_CELLS = 500

#: One cell cites the coder records of at most this many coders.
MAX_BATCH_RATER_RECORD_IDS = 100

#: Sentences the batch route answers 400 with. Each of these answers carries
#: the failing cell as ``{"error": <sentence>, "cell": {"index", "item_key",
#: "field_key"}}`` with ``index`` counted from zero.
DUPLICATE_CELL_MESSAGE = "The same item and field appear twice in this batch."
TARGET_MESSAGE = "Coding item or field does not belong to this task."
VALUE_MESSAGE = "Value does not match the canonical coding field."
RATIONALE_MESSAGE = "A review rationale is required for every cell."


class BatchConsensusCellIn(BaseModel):
    """One cell of a batch save; unknown keys are refused, as in the other write bodies."""

    model_config = ConfigDict(extra="forbid")

    item_key: str = Field(min_length=1, max_length=300)
    field_key: str = Field(min_length=1, max_length=200)
    value: Any
    rater_record_ids: list[PositiveInt] = Field(
        default_factory=list, max_length=MAX_BATCH_RATER_RECORD_IDS)
    rationale: str = Field(default="", max_length=4000)
    source: dict[str, Any] = Field(default_factory=dict)


class BatchConsensusIn(BaseModel):
    """Body of a batch save; ``reason`` fills the cells that lack their own rationale."""

    model_config = ConfigDict(extra="forbid")

    cells: list[BatchConsensusCellIn] = Field(
        min_length=1, max_length=MAX_BATCH_CELLS)
    reason: str = Field(default="", max_length=4000)


def team_only_http(task_id: str) -> HTTPException:
    """Coding review writes are provided in team tasks only; refuse others with 400."""
    return HTTPException(400, {
        "error_code": "coding_review_team_only",
        "message_key": "coding.review_team_only",
        "params": {"task_id": task_id},
        "details": "Coding review is only available in team tasks.",
        "message": "编码核对只在团队任务里提供。",
    })


def cell_payload(index: int, cell: BatchConsensusCellIn) -> dict:
    """Place of one cell in the batch, for error answers that must point at it."""
    return {"index": index, "item_key": cell.item_key, "field_key": cell.field_key}


def cell_rationale(cell: BatchConsensusCellIn, reason: str) -> str:
    """The cell's own rationale when it is not blank, else the batch reason."""
    return cell.rationale if cell.rationale.strip() else reason


def batch_receipt_payload(body: BatchConsensusIn) -> dict:
    """Content digest input of the whole batch, for the write window's receipt.

    The same body under the same request number replays the first answer; a
    different body under the same number is refused before anything is
    written.
    """
    return {
        "cells": [cell.model_dump() for cell in body.cells],
        "reason": body.reason,
    }
