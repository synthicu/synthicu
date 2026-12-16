"""Family 5, pending: tests ordered by T with no final result and no cancellation by T (view.pending()).

The answer is the sorted list of distinct order keys. Items with nothing pending are not generated (no empty gold).

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from synthicu.tasks.common import Question, Solution, ViewAt, gold_from_values, txt


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    view = view_at(q.as_of)
    p = view.pending()
    keys = sorted({txt(k) for k in p["order_key"] if txt(k)})
    if not keys:
        return None
    tags = set()
    types = set(p["order_type"].astype("string").fillna(""))
    if "micro" in types:
        tags.add("pending_micro")
    if "imaging" in types:
        tags.add("pending_imaging")
    uncollected = p["collect_time"].isna()
    if uncollected.any():
        tags.add("not_collected")
    return Solution("list", gold_from_values(keys, [], [], None), sorted(txt(r) for r in p["row_id"]), sorted(tags))
