"""Fluid balance over a window, as recorded at T.

Rule:
- balance = sum of `fluid_io` volumes with direction "in" minus those with direction "out" (urine, drains,
  nasogastric, RRT net ultrafiltration), in mL, for rows whose period lies in (T - hours, T] as recorded at T.
- a row whose period straddles the window start counts pro rata by time.
- infusions charted only in medication_administrations are not added: fluid_io is the fluid chart, and drug
  carrier volume is charted there under the category drug_carrier.
- entered-in-error rows are excluded and amended rows replace the originals (the view does this).
- `revision_check` in revision.py compares the same window as recorded at T and as recorded later.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import HOUR, Ctx, eval_time, iso, text
from synthicu.record.view import StayView


def fluid_totals(ctx: Ctx, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, Any]:
    """Volumes in (start, end] by direction and category, rows straddling `start` pro rata."""
    df = ctx.table("fluid_io")
    totals: dict[str, Any] = {"in": 0.0, "out": 0.0, "by_category": {}, "row_ids": [], "n_rows": 0}
    if df.empty:
        return totals
    df = df[df["volume_ml"].notna() & (df["event_time"] <= end) & (df["event_time"] > start)]
    for r in df.itertuples():
        e = pd.Timestamp(r.event_time)
        s = e - HOUR if pd.isna(r.period_start) else pd.Timestamp(r.period_start)
        frac = 1.0
        if s < start and e > s:
            frac = (e - start) / (e - s)
        v = float(r.volume_ml) * frac
        d = text(r.direction)
        if d not in ("in", "out"):
            continue
        totals[d] += v
        key = f"{d}:{text(r.category)}"
        totals["by_category"][key] = totals["by_category"].get(key, 0.0) + v
        totals["row_ids"].append(text(r.row_id))
        totals["n_rows"] += 1
    totals["by_category"] = {k: round(v, 1) for k, v in sorted(totals["by_category"].items())}
    return totals


def fluid_balance(view: StayView, at: Any = None, *, hours: float = 24.0, window_end: Any = None) -> Answer:
    """Fluid balance (mL, in minus out) over (end - hours, end] as recorded in the view.

    `window_end` (default: the evaluation time) lets a later view report an earlier window as recorded later.
    """
    t = eval_time(view, at)
    end = t if window_end is None else min(pd.Timestamp(window_end), t)
    start = end - pd.Timedelta(hours=hours)
    ctx = Ctx(view)
    tot = fluid_totals(ctx, start, end)
    value = round(tot["in"] - tot["out"], 1)
    adm = view.admit_time
    components = {
        "window": {"start": iso(start), "end": iso(end), "hours": hours},
        "in_ml": round(tot["in"], 1),
        "out_ml": round(tot["out"], 1),
        "by_category": tot["by_category"],
        "n_rows": tot["n_rows"],
        "row_ids": sorted(tot["row_ids"]),
        "window_starts_before_admission": bool(not pd.isna(adm) and start < adm),
        "recorded_as_of": iso(view.as_of),
    }
    return resolve(
        "fluid_balance_24h" if hours == 24 else f"fluid_balance_{hours:g}h",
        t,
        Alternative("in_minus_out_as_recorded_at_T", value),
        [Alternative("no_charted_rows:cannot_be_worked_out", None, "missing_data_rule")] if hours == 24 and tot["n_rows"] == 0 else [],
        components=components,
        note="Fluid balance as recorded at T; later entries can revise it (see revision_check).",
    )


def fluid_balance_24h(view: StayView, at: Any = None, **kw: Any) -> Answer:
    """24 h fluid balance over (T - 24 h, T], in mL, as recorded at T."""
    return fluid_balance(view, at, hours=24.0, **kw)
