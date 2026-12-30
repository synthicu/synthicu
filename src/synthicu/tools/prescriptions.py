"""Prescription state from an already masked view. Synthetic data. Clinician-designed."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from synthicu.record.view import StayView
from synthicu.tools.common import drop_future, is_na, text


STATE_ORDER = {s: i for i, s in enumerate(("active", "on_hold", "stopped", "completed", "not_started"))}
# A due dose after the first is on time up to 60 minutes after its due time and late after that.
ON_TIME = pd.Timedelta(minutes=60)


def holds_by_prescription(view: StayView) -> dict[str, list[dict]]:
    """Current valid holds, with future starts excluded and future ends masked."""
    holds = drop_future(view.table("prescription_holds"), view.as_of, table="prescription_holds")
    groups: dict[str, list[dict]] = {}
    for row in holds.sort_values(["start_time", "available_time", "row_id"], kind="stable").to_dict("records"):
        groups.setdefault(str(row["prescription_id"]), []).append(row)
    return groups


def active_holds(holds: list[dict], t: pd.Timestamp) -> list[dict]:
    return [h for h in holds if not is_na(h.get("start_time")) and h["start_time"] <= t
            and (is_na(h.get("end_time")) or h["end_time"] > t)]


def prescription_state(row: dict[str, Any], holds: list[dict], t: pd.Timestamp) -> str:
    """Actual stop wins; otherwise planned completion, intended start and half-open holds.

    Completed means the planned end has been reached, not proof of a giving or actual stop.
    A recorded stop remains stopped even when its reason is course_complete or given.
    """
    if not is_na(row.get("stop_time")) and row["stop_time"] <= t:
        return "stopped"
    if not is_na(row.get("planned_end_time")) and row["planned_end_time"] <= t:
        return "completed"
    if not is_na(row.get("start_time")) and row["start_time"] > t:
        return "not_started"
    return "on_hold" if active_holds(holds, t) else "active"


def omissions_by_prescription(view: StayView) -> dict[str, list[dict]]:
    """Current valid dose omissions visible at T, by prescription, in order of due time."""
    rows = drop_future(view.table("dose_omissions"), view.as_of, table="dose_omissions")
    groups: dict[str, list[dict]] = {}
    for row in rows.sort_values(["due_time", "available_time", "row_id"], kind="stable").to_dict("records"):
        groups.setdefault(str(row["prescription_id"]), []).append(row)
    return groups


def course_starts(view: StayView) -> dict[str, pd.Timestamp]:
    """The first start time of the course of each current valid regular prescription.

    A course is a regular prescription and the replacements of the same drug that follow it; a replacement
    by another drug starts a new course. Every prescription starts at or before it is written, so the start
    read here is never after T.
    """
    rx = view.table("prescriptions")
    regular = {str(r["row_id"]): r for r in rx[rx["kind"] == "regular"].to_dict("records")}
    out = {}
    for rid, row in regular.items():
        first, seen = row, {rid}
        while (prior := text(first.get("replaces_row_id"))) in regular and prior not in seen \
                and regular[prior]["drug_key"] == first["drug_key"]:
            seen.add(prior)
            first = regular[prior]
        out[rid] = first["start_time"]
    return out


def dose_timing(start: Any, due: Any, course_start: Any) -> str | None:
    """`early`, `on_time` or `late` against the due time: before it, up to 60 minutes after it, or later.

    The first giving of a course gives its start dose, due at the course's first start time, and has no
    timing. Nothing is classified while the due time is hidden (it is after T) or the course is not visible.
    """
    if is_na(start) or is_na(due) or is_na(course_start) or due == course_start:
        return None
    if start < due:
        return "early"
    return "on_time" if start <= due + ON_TIME else "late"


# ---------------------------------------------------------------------------
# Due times of a regular course, from the masked view only
# ---------------------------------------------------------------------------

DAY = pd.Timedelta(hours=24)


def round_settings() -> dict:
    """The drug-round settings: the round map and the drug maps.

    The round times are ward policy, the same for every stay, so the tools read them from `tools.drug_rounds`.
    """
    from synthicu.tools.drug_rounds import ROUNDS

    return ROUNDS


def _clock_at_or_after(t: pd.Timestamp, hours) -> pd.Timestamp:
    """The first time at or after `t` when the clock reads one of `hours` on the hour."""
    day = t.normalize()
    return min(c for d in (0, 1) for h in hours if (c := day + pd.Timedelta(days=d, hours=int(h))) >= t)


def _round_hours(rounds: dict, drug: str, interval_h: float) -> list | None:
    """The clock hours of a course on the round: the drug's own times for its interval, else the interval's map
    (enoxaparin daily at 18:00, insulin aspart with meals)."""
    key = f"{float(interval_h):g}"
    return rounds["drug_maps"].get(drug, {}).get(key) or rounds["maps"].get(key)


def _half_gap(rounds: dict, drug: str, interval_h: float) -> pd.Timedelta:
    """Half the interval: for a drug with its own times, the shortest gap between them
    (insulin aspart with meals, 4 hours), else the interval."""
    own = rounds["drug_maps"].get(drug, {}).get(f"{float(interval_h):g}")
    gap = float(interval_h)
    if own and len(own) >= 2:
        hs = sorted(own)
        gap = float(min([b - a for a, b in zip(hs, hs[1:])] + [hs[0] + 24 - hs[-1]]))
    return pd.Timedelta(minutes=round(gap * 30))


def later_due_times(anchor: pd.Timestamp, schedule: str | None, interval_h: float, drug: str, until: pd.Timestamp,
                    rounds: dict | None = None) -> list[pd.Timestamp]:
    """The due times after the first dose of a course, up to `until`.

    They read only the anchor (the start of the course's first giving), the schedule and the interval of the
    course's first prescription: on its own clock, the anchor plus whole intervals; on the round, the first round
    time at least half the interval (`_half_gap`) after the anchor and then every round time.
    """
    rounds = rounds or round_settings()
    # Explicit NaN and missing intervals share the float64 representation, so both remain missing.
    if is_na(anchor) or schedule not in ("round", "own_clock") or is_na(interval_h):
        return []
    minutes = float(interval_h) * 60
    if not math.isfinite(minutes) or round(minutes) <= 0:
        raise ValueError("prescription interval must round to a finite, positive number of minutes")
    step = pd.Timedelta(minutes=round(minutes))
    out: list[pd.Timestamp] = []
    if schedule == "own_clock":
        t = anchor + step
        while t <= until:
            out.append(t)
            t += step
        return out
    hours = _round_hours(rounds, drug, interval_h)
    if not hours:
        return []
    t = _clock_at_or_after(anchor + _half_gap(rounds, drug, interval_h), hours)
    while t <= until:
        out.append(t)
        t = _clock_at_or_after(t + pd.Timedelta(minutes=1), hours)
    return out


class Course:
    """A regular course as the view at T shows it: a regular prescription and the replacements of the same drug
    that follow it, its givings visible at T and its due times."""

    def __init__(self, rows: list[dict], givings: pd.DataFrame, as_of: pd.Timestamp):
        self.rows = sorted(rows, key=lambda r: (r["start_time"], str(r["row_id"])))
        self.first = self.rows[0]
        self.ids = [str(r["row_id"]) for r in self.rows]
        self.drug = str(self.first["drug_key"])
        self.schedule = text(self.first.get("schedule")) or None
        self.interval_h = self.first.get("interval_h")
        self.first_due = self.first["start_time"]
        self.givings = givings.sort_values(["start_time", "row_id"], kind="stable").reset_index(drop=True)
        self.anchor = self.givings["start_time"].iloc[0] if len(self.givings) else pd.NaT
        last = self.rows[-1]
        stop = last.get("stop_time")
        self.stop = stop if not is_na(stop) and stop <= as_of else pd.NaT

    def row_at(self, t: pd.Timestamp) -> dict | None:
        """The prescription of the course that is active at `t` (started, not yet stopped)."""
        for r in self.rows:
            stop = r.get("stop_time")
            if r["start_time"] <= t and (is_na(stop) or t < stop):
                return r
        return None

    def due_times(self, until: pd.Timestamp) -> list[pd.Timestamp]:
        """Every due time of the course up to `until`: the first dose at the course's first start, then the
        later ones from the anchor. Nothing falls due at or after a stop that the view shows."""
        out = [self.first_due] if self.first_due <= until else []
        out += later_due_times(self.anchor, self.schedule, self.interval_h, self.drug, until)
        if not is_na(self.stop):
            out = [d for d in out if d < self.stop]
        return out


def regular_courses(view: StayView) -> list[Course]:
    """The regular courses of the stay as the view shows them, with their visible givings."""
    rx = drop_future(view.table("prescriptions"), view.as_of, table="prescriptions")
    regular = {str(r["row_id"]): r for r in rx[rx["kind"] == "regular"].to_dict("records")}
    groups: dict[str, list[dict]] = {}
    for rid, row in regular.items():
        first, seen = row, {rid}
        while (prior := text(first.get("replaces_row_id"))) in regular and prior not in seen \
                and regular[prior]["drug_key"] == first["drug_key"]:
            seen.add(prior)
            first = regular[prior]
        groups.setdefault(str(first["row_id"]), []).append(row)
    meds = drop_future(view.table("medication_administrations"), view.as_of, table="medication_administrations")
    out = []
    for root in sorted(groups):
        rows = groups[root]
        ids = {str(r["row_id"]) for r in rows}
        out.append(Course(rows, meds[meds["prescription_id"].astype("string").isin(ids)], view.as_of))
    return out


def course_due_fields(view: StayView) -> dict[str, dict]:
    """For each regular prescription id: `due_times`, the due times of its course in the 24 h before as_of that
    fall while this prescription is active (started, not stopped and its planned end not reached), and
    `next_due_time`, the first due time of its course after as_of, on the prescription that is active or on hold at
    as_of (null without a first giving to anchor the course).

    The next due time is an intention known at as_of, like a planned end: it reads only the anchor, the
    schedule and the interval, never a later giving, omission or stop. A dose at or beyond the current
    prescription’s planned end is outside that prescription."""
    t = view.as_of
    holds = holds_by_prescription(view)
    out: dict[str, dict] = {}
    for c in regular_courses(view):
        due = c.due_times(t + 2 * DAY)
        current = c.row_at(t) if is_na(c.stop) else None
        if current is not None and prescription_state(current, holds.get(str(current["row_id"]), []), t) not in ("active", "on_hold"):
            current = None
        nxt = next((d for d in due if d > t), None) if current is not None and not is_na(c.anchor) else None
        if nxt is not None:
            end = current.get("planned_end_time")
            if not is_na(end) and nxt >= end:
                nxt = None
        for r in c.rows:
            stop, planned = r.get("stop_time"), r.get("planned_end_time")
            mine = [d for d in due if t - DAY < d <= t and r["start_time"] <= d and (is_na(stop) or d < stop)
                    and (is_na(planned) or d < planned)]
            out[str(r["row_id"])] = {"due_times": mine, "next_due_time": nxt if current is r else None}
    return out
