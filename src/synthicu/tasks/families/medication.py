"""Family 8, medication: what a clinician reads off the drug chart at T (18 question templates).

Rules:
- Gold comes only from the view `view_at(T)`. Rows are read as the tools read them (`tools.common.drop_future`
  at the view's own time; prescription state from `tools.prescriptions`), and the clock of every window and
  state is the question's T. So the future agent of the baselines, which reads the view at T + 48 h, differs
  only where a row is charted after T.
- A giving is a row of `medication_administrations` that `is_infusion` reads as a dose; a segment is one it reads
  as an infusion. A segment runs at T when it started at or before T, has not ended by T and has a rate above 0.
- The 24 h window is (T - 24 h, T]; a giving belongs to it by its start time.
- The oxygen prescription is left out of the prescription lists and
  states.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from synthicu.items import ANTIBIOTICS
from synthicu.record.view import StayView
from synthicu.tasks.common import Question, Solution, ViewAt, gold_from_values, iso, step_tolerance, txt
from synthicu.tasks.medication_text import CHANGE_FIELDS, INFUSED_UNIT, LIST_KINDS, NONE_DUE, NOT_GIVEN, dose_unit
from synthicu.tools.common import drop_future, is_infusion, is_na
from synthicu.tools.prescriptions import (
    ON_TIME, Course, active_holds, dose_timing, holds_by_prescription, prescription_state, regular_courses,
)

DAY = pd.Timedelta(hours=24)
HOUR = pd.Timedelta(hours=1)
MIN = pd.Timedelta(minutes=1)
NONE = "none"
OXYGEN = "oxygen"
KIND_GROUPS = {"regular": ("regular",), "infusion": ("infusion", "protocol", "pca")}
TIME_TOL = 5.0  # minutes: medication times count within 5 minutes
# The 24 h total: half of a dose step, by unit (g doses have one decimal; mg and mmol are whole).
TOTAL_TOL = {"g": step_tolerance(1)}
TOTAL_TOL_DEFAULT = step_tolerance(0)
# Decimals of the charted rates.
RATE_DECIMALS = {"noradrenaline": 2, "adrenaline": 2, "dobutamine": 2, "vasopressin": 2, "atracurium": 2,
                 "propofol": 1, "alfentanil": 1, "metaraminol": 1, "insulin_fixed": 1, "insulin_variable": 1, "midazolam": 1, "morphine": 1,
                 "epoprostenol": 1, "argatroban": 1, "citrate_crrt": 1, "vancomycin": 1, "saline_09": 1}
PUMP_DRUGS = ("noradrenaline", "metaraminol", "vasopressin", "propofol", "alfentanil")
PUMP_TOL = 0.05  # mL/h: half of a pump step of 0.1 mL/h
INFUSED_TOL = {"insulin_variable": 0.5, "insulin_fixed": 0.5, "propofol": 5.0}  # this suite's convention
BOUNDARY = "definition_disagreement"


# ---------------------------------------------------------------------------
# The record as the tools show it
# ---------------------------------------------------------------------------


def prescriptions(view: StayView, t: pd.Timestamp) -> pd.DataFrame:
    """Prescriptions visible in the view and written by T, with their state at T."""
    rx = drop_future(view.table("prescriptions"), view.as_of, table="prescriptions")
    rx = rx[rx["event_time"] <= t].copy()
    holds = holds_by_prescription(view)
    rx["state"] = [prescription_state(r, holds.get(str(r["row_id"]), []), t) for r in rx.to_dict("records")]
    return rx.reset_index(drop=True)


def administrations(view: StayView, t: pd.Timestamp) -> pd.DataFrame:
    """Visible givings and segments that started by T, with `inf` (a segment) and the end as known at T."""
    m = drop_future(view.table("medication_administrations"), view.as_of, table="medication_administrations")
    m = m[m["start_time"].notna() & (m["start_time"] <= t)].copy()
    m["inf"] = pd.array(
        [is_infusion(k, r, d, u) for k, r, d, u in zip(m["drug_key"], m["rate"], m["dose"], m["dose_unit"])],
        dtype=bool,
    )
    # An end after T is not known at T: the view hides it, and the future agent's view shows it.
    m["end_t"] = m["end_time"].where(m["end_time"] <= t)
    return m.reset_index(drop=True)


def givings(view: StayView, t: pd.Timestamp, drug: str) -> pd.DataFrame:
    m = administrations(view, t)
    return m[(m["drug_key"] == drug) & ~m["inf"]].sort_values(["start_time", "row_id"]).reset_index(drop=True)


def segments(view: StayView, t: pd.Timestamp, drug: str | None = None) -> pd.DataFrame:
    m = administrations(view, t)
    m = m[m["inf"]]
    if drug is not None:
        m = m[m["drug_key"] == drug]
    return m.sort_values(["start_time", "row_id"]).reset_index(drop=True)


def running(view: StayView, t: pd.Timestamp, drug: str | None = None) -> pd.DataFrame:
    s = segments(view, t, drug)
    return s[s["end_t"].isna() & (s["rate"] > 0)].reset_index(drop=True)


def omissions(view: StayView, t: pd.Timestamp) -> pd.DataFrame:
    """Dose omissions charted by T."""
    o = drop_future(view.table("dose_omissions"), view.as_of, table="dose_omissions")
    return o[o["event_time"] <= t].reset_index(drop=True)


def courses(view: StayView, t: pd.Timestamp) -> list[Course]:
    """Regular courses with the givings that started by T (the view's courses, cut at T)."""
    out = []
    for c in regular_courses(view):
        c.rows = [r for r in c.rows if r["event_time"] <= t]
        if not c.rows:
            continue
        c.givings = c.givings[c.givings["start_time"] <= t].reset_index(drop=True)
        c.anchor = c.givings["start_time"].iloc[0] if len(c.givings) else pd.NaT
        stop = c.rows[-1].get("stop_time")
        c.stop = stop if not is_na(stop) and stop <= t else pd.NaT
        out.append(c)
    return out


def course_active(c: Course, t: pd.Timestamp, view: StayView) -> dict | None:
    """The course's prescription that is active or on hold at T, or None when the course has stopped, completed
    (its planned end reached) or not started."""
    row = None if not is_na(c.stop) else c.row_at(t)
    if row is None:
        return None
    holds = holds_by_prescription(view).get(str(row["row_id"]), [])
    return row if prescription_state(row, holds, t) in ("active", "on_hold") else None


def _num(x: Any) -> float:
    return float(round(float(x), 6))


def _list(values: list[str]) -> list[str]:
    return sorted(set(values)) or [NONE]


def _ids(df: pd.DataFrame) -> list[str]:
    return [txt(x) for x in df["row_id"]]


# ---------------------------------------------------------------------------
# The prescription chart
# ---------------------------------------------------------------------------


def active_list(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    rx = prescriptions(view, t)
    rx = rx[rx["kind"].isin(KIND_GROUPS[q.params["kind"]]) & rx["state"].isin(["active", "on_hold"]) & (rx["drug_key"] != OXYGEN)]
    return Solution("list", gold_from_values(_list([txt(d) for d in rx["drug_key"]]), [], [], None), _ids(rx), [])


def latest_of(view: StayView, t: pd.Timestamp, drug: str, kind: str) -> dict | None:
    rx = prescriptions(view, t)
    rx = rx[(rx["drug_key"] == drug) & (rx["kind"] == kind)]
    if rx.empty:
        return None
    return rx.sort_values(["event_time", "row_id"]).iloc[-1].to_dict()


def state(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    r = latest_of(view, t, q.params["drug"], q.params["kind"])
    if r is None:
        return None
    tags = ["hold"] if r["state"] == "on_hold" else []
    return Solution("enum", gold_from_values(r["state"], [], [], None), [txt(r["row_id"])], tags)


def stops_24h(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    rx = prescriptions(view, t)
    s = rx[rx["stop_time"].notna() & (rx["stop_time"] > t - DAY) & (rx["stop_time"] <= t) & (rx["kind"] != "once")
           & (rx["stop_reason"].astype("string").fillna("") != "changed")]
    pairs = [f"{txt(d)}:{txt(r)}" for d, r in zip(s["drug_key"], s["stop_reason"])]
    return Solution("list", gold_from_values(_list(pairs), [], [], None), _ids(s), [])


def _replacements(view: StayView, t: pd.Timestamp) -> pd.DataFrame:
    rx = prescriptions(view, t)
    ids = set(_ids(rx))
    rep = rx[rx["replaces_row_id"].astype("string").isin(ids).fillna(False).astype(bool) & (rx["start_time"] <= t)]
    return rep[rep["drug_key"] != OXYGEN]


def replaced_24h(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    rep = _replacements(view, t)
    rep = rep[rep["start_time"] > t - DAY]
    return Solution("list", gold_from_values(_list([txt(d) for d in rep["drug_key"]]), [], [], None), _ids(rep), [])


def _same(a: Any, b: Any) -> bool:
    if is_na(a) and is_na(b):
        return True
    if is_na(a) or is_na(b):
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return txt(a) == txt(b)


def replacement_change(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    r = latest_of(view, t, q.params["drug"], q.params["kind"])
    if r is None or r["drug_key"] == OXYGEN:
        return None
    rx = prescriptions(view, t).set_index("row_id")
    prior = txt(r.get("replaces_row_id"))
    if not prior or prior not in rx.index:
        return None
    old = rx.loc[prior].to_dict()
    fields = [f for f in CHANGE_FIELDS if not _same(old.get(f), r.get(f))]
    if not fields:
        return None
    return Solution("list", gold_from_values(fields, [], [], None), [txt(r["row_id"]), prior], [])


def antibiotic_day(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    drug = q.params["drug"]
    if drug not in ANTIBIOTICS:
        return None
    rx = prescriptions(view, t)
    act = rx[(rx["drug_key"] == drug) & (rx["kind"] == "regular") & rx["state"].isin(["active", "on_hold"])]
    if act.empty:
        return None
    cur = act.sort_values(["event_time", "row_id"]).iloc[-1].to_dict()
    by_id = {txt(r["row_id"]): r for r in rx.to_dict("records")}
    chain, x = [txt(cur["row_id"])], cur
    while (p := txt(x.get("replaces_row_id"))) in by_id and p not in chain and by_id[p]["drug_key"] == drug:
        chain.append(p)
        x = by_id[p]
    g = givings(view, t, drug)
    mine = g[g["prescription_id"].astype("string").isin(chain).fillna(False).astype(bool)]
    if mine.empty:
        return None
    first = mine["start_time"].min()
    day = int((t.normalize() - first.normalize()).days) + 1
    # Codified: the prompt defines the current course, so an earlier course of
    # the same drug that this one did not replace does not count and gives no alternative.
    return Solution("integer", gold_from_values(day, [], [], 0), chain + [txt(mine["row_id"].iloc[0])], [])


# ---------------------------------------------------------------------------
# Doses given
# ---------------------------------------------------------------------------


def last_given(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    g = givings(view, t, q.params["drug"])
    if g.empty:
        return Solution("time", gold_from_values(NOT_GIVEN, [], [], TIME_TOL), [], [])
    r = g.iloc[-1]
    tags = ["late_entry"] if r["available_time"] - r["start_time"] >= HOUR else []
    return Solution("time", gold_from_values(iso(r["start_time"]), [], [], TIME_TOL), [txt(r["row_id"])], tags)


def doses_24h(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    g = givings(view, t, q.params["drug"])
    g = g[g["start_time"] > t - DAY]
    return Solution("integer", gold_from_values(int(len(g)), [], [], 0), _ids(g), [])


def total_24h(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    """Each dose that started in the window counts in full at its start time, even if it was still running at the
    as-of time. The question states this rule, so the item is
    codified: a dose that started before the window does not count, and a running dose is not prorated.

    The view masks the dose of a giving still running at T (a bag's additive, or a dose charted with a rate).
    The record then cannot give the full started dose, so the item is not asked.
    The provenance lists only the doses that started in the window."""
    drug = q.params["drug"]
    g = givings(view, t, drug)
    lo = t - DAY
    inw = g[g["start_time"] > lo]
    if (inw["dose"].isna() & inw["end_t"].isna()).any():
        return None
    inw = inw[inw["dose"].notna()]
    default = float(inw["dose"].sum())
    tol = TOTAL_TOL.get(dose_unit(drug), TOTAL_TOL_DEFAULT)
    return Solution("number", gold_from_values(round(default, 2), [], [], tol), _ids(inw), [])


# ---------------------------------------------------------------------------
# Infusions
# ---------------------------------------------------------------------------


def running_list(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    run = running(view, t)
    return Solution("list", gold_from_values(_list([txt(d) for d in run["drug_key"]]), [], [], None), _ids(run), [])


def _segment_now(view: StayView, t: pd.Timestamp, drug: str) -> dict | None:
    run = running(view, t, drug)
    return run.iloc[-1].to_dict() if len(run) else None


def rate_now(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    drug = q.params["drug"]
    seg = _segment_now(view, t, drug)
    tol = step_tolerance(RATE_DECIMALS.get(drug, 0))
    if seg is None:
        return Solution("number", gold_from_values(0.0, [], [], tol), [], [])
    return Solution("number", gold_from_values(_num(seg["rate"]), [], [], tol), [txt(seg["row_id"])], [])


def pump_rate(rate: float, unit: str, weight: Any, conc: float) -> float | None:
    """mL/h of a pump from the charted rate, the dosing weight and the strength (amount per mL)."""
    if conc is None or is_na(conc) or conc <= 0:
        return None
    per_kg = "/kg/" in unit
    if per_kg and (is_na(weight) or not weight):
        return None
    amount_h = rate * (60.0 if unit.endswith("/min") else 1.0) * (float(weight) if per_kg else 1.0)
    return amount_h / float(conc)


def pump_ml_h(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    drug = q.params["drug"]
    seg = _segment_now(view, t, drug)
    if drug not in PUMP_DRUGS or seg is None:
        return None
    rx = drop_future(view.table("prescriptions"), view.as_of, table="prescriptions").set_index("row_id")
    pid = txt(seg.get("prescription_id"))
    if pid not in rx.index:
        return None
    ml = pump_rate(float(seg["rate"]), txt(seg["rate_unit"]), seg.get("weight_used_kg"), rx.loc[pid, "conc_value"])
    if ml is None:
        return None
    return Solution("number", gold_from_values(round(ml, 2), [], [], PUMP_TOL), [txt(seg["row_id"]), pid], [])


def infused_24h(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    drug = q.params["drug"]
    if drug not in INFUSED_UNIT:
        return None
    s = segments(view, t, drug)
    lo = t - DAY
    total, prov = 0.0, []
    for r in s.to_dict("records"):
        end = t if is_na(r["end_t"]) else r["end_t"]
        start = max(r["start_time"], lo)
        if end <= start or is_na(r["rate"]):
            continue
        unit = txt(r["rate_unit"])
        per_kg = "/kg/" in unit
        if per_kg and is_na(r.get("weight_used_kg")):
            return None
        hours = (end - start) / HOUR
        total += float(r["rate"]) * hours * (60.0 if unit.endswith("/min") else 1.0) * (float(r["weight_used_kg"]) if per_kg else 1.0)
        prov.append(txt(r["row_id"]))
    return Solution("number", gold_from_values(round(total, 2), [], [], INFUSED_TOL[drug]), prov, [])


def rate_since(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    drug = q.params["drug"]
    seg = _segment_now(view, t, drug)
    if seg is None:
        return None
    s = segments(view, t, drug)
    cur, prov = seg, [txt(seg["row_id"])]
    seen: set[int] = set()
    while True:
        prev = s[(s["end_t"] == cur["start_time"]) & (s["rate"] == cur["rate"])
                 & ~s.index.isin(seen)]
        if prev.empty:
            break
        seen.add(prev.index[-1])
        cur = prev.iloc[-1].to_dict()
        prov.append(txt(cur["row_id"]))
    return Solution("time", gold_from_values(iso(cur["start_time"]), [], [], TIME_TOL), prov, [])


# ---------------------------------------------------------------------------
# Due doses
# ---------------------------------------------------------------------------


def _drug_of(view: StayView) -> dict[str, str]:
    rx = drop_future(view.table("prescriptions"), view.as_of, table="prescriptions")
    return {txt(r): txt(d) for r, d in zip(rx["row_id"], rx["drug_key"])}


def missed_24h(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    o = omissions(view, t)
    o = o[(o["due_time"] > t - DAY) & (o["due_time"] <= t)]
    drug = _drug_of(view)
    pairs = [f"{drug.get(txt(p), '')}:{txt(c)}" for p, c in zip(o["prescription_id"], o["omission_code"])]
    return Solution("list", gold_from_values(_list(pairs), [], [], None), _ids(o), [])


def dose_outcome(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    drug, due = q.params["drug"], q.params["due"]
    if due > t:
        return None
    for c in courses(view, t):
        if c.drug != drug:
            continue
        g = c.givings[c.givings["due_time"] == due]
        if len(g):
            r = g.iloc[0]
            timing = dose_timing(r["start_time"], due, c.first_due)
            if timing is None:
                return None  # a first dose has no timing
            return Solution("enum", gold_from_values(timing, [], [], None), [txt(r["row_id"])], [])
        o = omissions(view, t)
        o = o[o["prescription_id"].astype("string").isin(c.ids).fillna(False).astype(bool) & (o["due_time"] == due)]
        if len(o):
            r = o.iloc[0]
            return Solution("enum", gold_from_values(txt(r["omission_code"]), [], [], None), [txt(r["row_id"])], ["omission"])
    return None


def _in_hold(view: StayView, rx_id: str, d: pd.Timestamp) -> bool:
    return bool(active_holds(holds_by_prescription(view).get(rx_id, []), d))


def overdue_doses(view: StayView, t: pd.Timestamp) -> list[tuple[str, pd.Timestamp]]:
    """(drug, due time) of the doses after the first of a course active or on hold at T that fell due in
    (T - 24 h, T - 60 min] (60 minutes before T included), not in a hold, with no visible giving for that due time
    and no omission charted by T. The prompt states both the 60-minute edge and the course scope."""
    om = omissions(view, t)
    out = []
    for c in courses(view, t):
        if course_active(c, t, view) is None or is_na(c.anchor):
            continue
        given = set(c.givings["due_time"].dropna())
        missed = set(om[om["prescription_id"].astype("string").isin(c.ids).fillna(False).astype(bool)]["due_time"])
        for d in c.due_times(t):
            if d == c.first_due or not (t - DAY < d <= t - ON_TIME) or d in given or d in missed:
                continue
            row = c.row_at(d)
            if row is None or _in_hold(view, txt(row["row_id"]), d):
                continue
            out.append((c.drug, d))
    return out


def overdue(q: Question, view: StayView, t: pd.Timestamp) -> Solution:
    found = overdue_doses(view, t)
    return Solution("list", gold_from_values(_list([d for d, _ in found]), [], [], None), [], [])


def next_due_time(view: StayView, t: pd.Timestamp, drug: str) -> tuple[pd.Timestamp, Course, dict] | None:
    for c in courses(view, t):
        row = course_active(c, t, view)
        if c.drug != drug or row is None or is_na(c.anchor):
            continue
        nxt = next((d for d in c.due_times(t + 2 * DAY) if d > t), None)
        if nxt is not None:
            return nxt, c, row
    return None


def next_due(q: Question, view: StayView, t: pd.Timestamp) -> Solution | None:
    found = next_due_time(view, t, q.params["drug"])
    if found is None:
        return None
    nxt, c, row = found
    planned = row.get("planned_end_time")  # the plan of the prescription active at T governs
    alts, reasons = [], []
    if not is_na(planned) and planned <= nxt:  # the course may complete before this dose
        alts, reasons = [NONE_DUE], [BOUNDARY]
    return Solution("time", gold_from_values(iso(nxt), alts, reasons, TIME_TOL,
        rule_reasons=[("planned_course_ends_before_next_dose", BOUNDARY) for _ in alts]), [txt(row["row_id"])], [])


SOLVERS: dict[str, Callable[[Question, StayView, pd.Timestamp], Solution | None]] = {
    "active_list": active_list, "state": state, "stops_24h": stops_24h, "replaced_24h": replaced_24h,
    "replacement_change": replacement_change, "antibiotic_day": antibiotic_day,
    "last_given": last_given, "doses_24h": doses_24h, "total_24h": total_24h,
    "running_list": running_list, "rate_now": rate_now, "pump_ml_h": pump_ml_h, "infused_24h": infused_24h,
    "rate_since": rate_since,
    "missed_24h": missed_24h, "dose_outcome": dose_outcome, "overdue": overdue, "next_due": next_due,
}


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    t = q.as_of
    return SOLVERS[q.key](q, view_at(t), t)


__all__ = ["solve", "SOLVERS", "LIST_KINDS", "prescriptions", "administrations", "givings", "segments", "running",
           "courses", "overdue_doses", "next_due_time", "pump_rate"]
