"""Family 3, first time: the first time a criterion was met up to T, read from the record as it stood at T.

- noradrenaline: the earliest start of a noradrenaline infusion segment with a positive rate.
- intubation: the earliest start of an intubation procedure.
- kdigo2: the first candidate time t <= T at which the KDIGO stage of kdigo(view_T, at=t) is 2 or more.
  Candidates are every clock hour from admission (urine-output windows end on the hour), every
  creatinine draw time and every RRT start: between candidates the stage cannot change. Each rule kdigo evaluates
  (baselines, weights, urine coverage and every-hour) gets its own first time; the item is codified
  when every rule gives the same first time (within the time tolerance), otherwise a boundary item whose
  alternatives are the other first times and whose reasons are those rules' reasons. The per-time values come from
  the answers module's `kdigo_rules(ctx, at)` (kdigo()'s value and components["alternative_rules"], built on the
  same evaluation as kdigo()) with one shared Ctx.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import pandas as pd

from synthicu.answers.common import Ctx, patient_info
from synthicu.answers.kdigo import RRT_KEYS
from synthicu.answers.registry import kdigo_rules
from synthicu.tasks.common import NOT_MET, TIME_TOLERANCE_MIN, Question, Solution, ViewAt, gold_from_values, iso, txt
from synthicu.tasks.schema import Gold


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    t = q.as_of
    view = view_at(t)
    if q.key == "noradrenaline":
        m = view.table("medication_administrations")
        m = m[(m["drug_key"] == "noradrenaline") & (m["rate"] > 0) & m["start_time"].notna() & (m["start_time"] <= t)]
        if m.empty:
            return Solution("time", Gold(True, NOT_MET, TIME_TOLERANCE_MIN), [], [])
        r = m.sort_values(["start_time", "row_id"]).iloc[0]
        return Solution("time", Gold(True, iso(r["start_time"]), TIME_TOLERANCE_MIN), [txt(r["row_id"])], _tags(view, t))
    if q.key == "intubation":
        p = view.table("procedures")
        p = p[(p["procedure_key"] == "intubation") & p["start_time"].notna() & (p["start_time"] <= t)]
        if p.empty:
            return Solution("time", Gold(True, NOT_MET, TIME_TOLERANCE_MIN), [], [])
        r = p.sort_values(["start_time", "row_id"]).iloc[0]
        return Solution("time", Gold(True, iso(r["start_time"]), TIME_TOLERANCE_MIN), [txt(r["row_id"])], [])
    if q.key == "kdigo2":
        return _kdigo2(view, t)
    raise ValueError(f"unknown first-time criterion {q.key!r}")


def _tags(view, t) -> list[str]:
    from synthicu.tasks.common import weight_discrepancy

    return ["weight_discrepancy"] if weight_discrepancy(view, t) else []


# ---------------------------------------------------------------------------
# KDIGO stage 2 or more
# ---------------------------------------------------------------------------


def kdigo_candidates(view, t: pd.Timestamp) -> list[pd.Timestamp]:
    adm = view.admit_time
    start = adm if not pd.isna(adm) else t - pd.Timedelta(hours=24)
    cands = set()
    h = start.ceil("h")
    while h <= t:
        cands.add(h)
        h += pd.Timedelta(hours=1)
    labs = view.table("lab_results")
    cr = labs[(labs["item_key"] == "creatinine") & (labs["event_time"] <= t) & labs["value_num"].notna()]
    cands.update(pd.Timestamp(x) for x in cr["event_time"])
    p = view.table("procedures")
    p = p[p["procedure_key"].isin(RRT_KEYS) & p["start_time"].notna() & (p["start_time"] <= t)]
    cands.update(pd.Timestamp(x) for x in p["start_time"])
    return sorted(c for c in cands if c <= t)


def kdigo_first_times(view, t: pd.Timestamp) -> tuple[pd.Timestamp | None, dict[str, pd.Timestamp | None], dict[str, str]]:
    """First candidate time with stage >= 2 under the default rule and under each alternative rule. A rule that
    kdigo() does not list at a candidate gives the default value there (kdigo lists only rules that apply).
    The scan stops once the default and every rule seen so far have met the criterion: a rule first listed later
    took the default's values before, so its first time is the default's."""
    ctx = Ctx(view)
    default: pd.Timestamp | None = None
    firsts: dict[str, pd.Timestamp | None] = {}
    reasons: dict[str, str] = {}
    for c in kdigo_candidates(view, t):
        value, rules = kdigo_rules(ctx, c)
        met = value is not None and value >= 2
        for r, (v, reason) in rules.items():
            if r not in firsts:
                firsts[r] = default  # the default's values until now
                reasons[r] = reason
            if firsts[r] is None and v is not None and v >= 2:
                firsts[r] = c
        for r in firsts:
            if r not in rules and firsts[r] is None and met:
                firsts[r] = c
        if met and default is None:
            default = c
        if default is not None and all(v is not None for v in firsts.values()):
            break
    return default, firsts, reasons


def _kdigo2(view, t: pd.Timestamp) -> Solution:
    default, first, reasons = kdigo_first_times(view, t)
    prov: list[str] = []
    dval = NOT_MET if default is None else iso(default)
    alts, why, rule_reasons = [], [], []
    for r, ft in first.items():
        v = NOT_MET if ft is None else iso(ft)
        if _differs(v, dval):
            alts.append(v)
            why.append(reasons[r])
            rule_reasons.append((r, reasons[r]))
    gold = gold_from_values(dval, alts, why, TIME_TOLERANCE_MIN, rule_reasons=rule_reasons,
                            answer_name="kdigo", premorbid_recorded=patient_info(Ctx(view)).premorbid_creatinine is not None)
    if not gold.codified:
        gold.alternatives = _dedupe_times(gold.alternatives, dval)
    if default is not None:
        labs = view.table("lab_results")
        cr = labs[(labs["item_key"] == "creatinine") & (labs["event_time"] <= default)]
        if len(cr):
            prov.append(txt(cr.sort_values("event_time").iloc[-1]["row_id"]))
    tags = _tags(view, t)
    return Solution("time", gold, prov, tags)


def _differs(a: str, b: str) -> bool:
    if a == b:
        return False
    if NOT_MET in (a, b):
        return True
    return abs((pd.Timestamp(a) - pd.Timestamp(b)).total_seconds()) > TIME_TOLERANCE_MIN * 60 + 1e-6


def _dedupe_times(alts: list[str], default: str) -> list[str]:
    out: list[str] = []
    for a in sorted(alts, key=lambda x: (x == NOT_MET, x)):
        # Overlapping windows can have different endpoints. Only identical
        # alternatives cover exactly the same answers.
        if _differs(a, default) and a not in out:
            out.append(a)
    return out


__all__ = ["solve", "kdigo_candidates", "kdigo_first_times"]
