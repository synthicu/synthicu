"""Family 7, revision: a window's 24 h fluid balance as recorded at T1 and as recorded at T2 (the item's as_of).

revision_check(fluid_balance_24h, view at T1, view at T2) gives both; the answer is the difference, as-of value
minus earlier value, in mL. The tolerance is just under half a millilitre, as for a charted value reported
to the whole number, not the 50 mL registered for a balance.
At a half-mL gold, the fractional answer passes but neither neighbouring whole mL does.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import pandas as pd

from synthicu.answers.fluids import fluid_balance_24h
from synthicu.answers.registry import revision_check
from synthicu.tasks.common import Question, Solution, ViewAt, gold_from_values, rnd, step_tolerance

TOLERANCE_ML = step_tolerance(0)  # 0.49 mL: fluid volumes are charted to the millilitre


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    t1, t2 = q.params["t1"], q.as_of
    if t1 >= t2:
        return None
    rev = revision_check(fluid_balance_24h, view_at(t1), view_at(t2))
    if rev.value_now is None or rev.value_later is None:
        return None
    value = rnd(float(rev.value_later) - float(rev.value_now), 1)
    now_rows = set(rev.answer_now.components.get("row_ids", []))
    later_rows = set(rev.answer_later.components.get("row_ids", []))
    prov = sorted(later_rows ^ now_rows)
    tags = set()
    v2 = view_at(t2)
    f = v2.visible["fluid_io"]
    win = f[(f["event_time"] > t1 - pd.Timedelta(hours=24)) & (f["event_time"] <= t1)]
    if (win["available_time"] > t1).any():  # visible at T2: entries for the window charted after T1
        tags.add("late_entry")
    if (win["status"] == "amended").any() or win["supersedes_row_id"].notna().any():
        tags.add("amended")
    return Solution("number", gold_from_values(value, [], [], TOLERANCE_ML), prov, sorted(tags))
