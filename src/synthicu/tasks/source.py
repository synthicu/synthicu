"""The real TaskSource for the server: items from `<cohort>/tasks.jsonl`, scored by synthicu.tasks.score.

synthicu.tools.server looks for `load_task_source(cohort_path)` here. The source hands the server whole TaskItems
(the server sends agents only the public fields) and returns only the reward and metrics from scoring.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from synthicu.tasks.schema import FAMILIES, Gold, Response, TaskItem
from synthicu.tools.task_source import TaskNotFound

TASKS_FILE = "tasks.jsonl"


def item_from_dict(d: dict) -> TaskItem:
    g = d["gold"]
    gold = Gold(
        codified=bool(g["codified"]),
        value=g["value"],
        tolerance=g.get("tolerance"),
        alternatives=list(g.get("alternatives") or []),
        boundary_reasons=list(g.get("boundary_reasons") or []),
        boundary_classes=g.get("boundary_classes", []),
    )
    return TaskItem(
        task_id=str(d["task_id"]),
        family=str(d["family"]),
        stay_id=str(d["stay_id"]),
        as_of=str(d["as_of"]),
        prompt=str(d["prompt"]),
        answer_type=str(d["answer_type"]),
        gold=gold,
        window_start=d.get("window_start"),
        provenance_row_ids=list(d.get("provenance_row_ids") or []),
        tags=list(d.get("tags") or []),
    )


class JsonlTaskSource:
    """TaskSource over a tasks.jsonl file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._items: dict[str, TaskItem] = {}
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                it = item_from_dict(json.loads(line))
                if it.family not in FAMILIES:
                    raise ValueError(f"{self.path}: unknown family {it.family!r}")
                self._items[it.task_id] = it

    def __len__(self) -> int:
        return len(self._items)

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
        return {"reward": res["reward"], "reward_metric": "task_score", "metrics": res["metrics"]}


def load_task_source(cohort_path: Any) -> JsonlTaskSource | None:
    """The task source for a cohort directory, or None when it has no tasks.jsonl."""
    try:
        path = Path(cohort_path) / TASKS_FILE
    except TypeError:
        return None
    return JsonlTaskSource(path) if path.is_file() else None
