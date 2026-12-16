"""Where the server gets task items and how it scores a response.

The server depends only on the TaskSource protocol below; the tasks module provides the real
implementation later (for example a source built from tasks.jsonl and synthicu.tasks.score).
The server never reads gold itself: it asks the source for the agent-visible part of an item
(TaskItem.public()) and hands responses to `score`, which returns a reward in [0, 1].

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import random
from typing import Protocol, runtime_checkable

from synthicu.tasks.schema import FAMILIES, Response, TaskItem


class TaskNotFound(KeyError):
    pass


@runtime_checkable
class TaskSource(Protocol):
    def get_task(self, task_id: str) -> TaskItem:
        """The task item with this id. Raises TaskNotFound (a KeyError) when there is none."""
        ...

    def score(self, task_id: str, response: Response) -> dict:
        """Score one response: {"reward": float in [0, 1], "metrics": {...}}. Must not return gold."""
        ...

    def task_ids(self, family: str | None = None) -> list[str]:
        """Every task id, optionally of one family, in a stable order."""
        ...


def sample_task_id(source: TaskSource, family: str | None, seed: int | None) -> str:
    """Pick a task deterministically from a seed (same seed, same task)."""
    ids = sorted(source.task_ids(family))
    if not ids:
        raise TaskNotFound(f"no tasks{' of family ' + family if family else ''}")
    return random.Random(seed).choice(ids)


class StubTaskSource:
    """A small in-memory TaskSource for tests and smoke runs.

    Items are TaskItem objects with gold. Scoring is synthicu.tasks.score.score_item, the scorer
    the real task source uses, so the two cannot drift: a flag on a codified
    item halves its reward, a boundary item pays half for a match and half for the flag on a
    matching answer, and only the boolean true raises the flag.
    """

    def __init__(self, items: list[TaskItem] | None = None):
        self._items: dict[str, TaskItem] = {}
        for it in items or []:
            self.add(it)

    def add(self, item: TaskItem) -> None:
        if item.family not in FAMILIES:
            raise ValueError(f"unknown family {item.family!r}")
        self._items[item.task_id] = item

    def get_task(self, task_id: str) -> TaskItem:
        try:
            return self._items[task_id]
        except KeyError as exc:
            raise TaskNotFound(task_id) from exc

    def task_ids(self, family: str | None = None) -> list[str]:
        return sorted(t for t, it in self._items.items() if family is None or it.family == family)

    def score(self, task_id: str, response: Response) -> dict:
        from synthicu.tasks.score import score_item

        res = score_item(self.get_task(task_id), response)
        return {"reward": res["reward"], "metrics": res["metrics"]}
