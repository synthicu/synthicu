"""Task generation: `generate_tasks(cohort_path, out, seed) -> Path`.

Per stay, deterministic for a seed (a per-stay random stream from the seed and the stay id):
- time points T are chosen from the full visible record (the StayRecord, which holds rows that become visible
  later; never served): early (first 24 h), worst (the noradrenaline segment with the highest rate, else the
  lowest P/F gas, else the highest lactate or creatinine) and recovery (the last 24 h before discharge), plus a
  morning window for update and pending items, a late or corrected fluid entry for revision items and a row with
  record-level mess (haemolysed, withheld, amended, entered in error, artefact comment) for one latest-value item;
- the medication family comes last in each stay, from its own random stream (generate_medication);
- every gold comes from synthicu.tasks.families.solve with make_view (the view at T, and for update and revision
  items the view at the earlier time), never from the StayRecord;
- tags come from those views only, plus "phase:<early|worst|recovery|other>" and "split:<train|test>" (a stable
  hash of the stay id, about 80/20).

Writes JSONL of TaskItem.to_dict() and a summary JSON next to it (<name>.summary.json).

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import random
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from synthicu import LABEL, schema
from synthicu.record.store import Cohort, StayRecord
from synthicu.record.view import StayView, make_view
from synthicu.tasks.common import HOUR, Question, Solution, iso, split_of, txt
from synthicu.tasks import generate_allergy, generate_medication
from synthicu.tasks.families import solve
from synthicu.tasks.schema import FAMILIES, TaskItem
from synthicu.tasks.templates import LATEST_ENUM, LATEST_NUMERIC, SOFA_COMPONENTS, TREND_ITEMS, render

CODE = {"latest_value": "LV", "score_at_time": "SC", "first_time": "FT", "update": "UP", "pending": "PE", "trend": "TR", "revision": "RV",
        "allergy": "AL", "medication": "MD"}
MIN = pd.Timedelta(minutes=1)

LATEST_WEIGHTS = {
    "k": 3, "creatinine": 3, "na": 2, "hb": 2, "platelets": 2, "gas_lactate": 2, "glucose": 1, "urea": 1, "wbc": 1, "crp": 1,
    "gas_ph": 1, "map_art": 3, "hr": 2, "spo2": 2, "temp": 2, "rr": 1, "fio2": 1, "o2_device": 2,
}
SCORE_PREFS = {
    "early": ["sofa", "kdigo", "fluid_balance_24h", "anion_gap", "corrected_sodium", "shock_index", "sofa2", "lactate_change_6h", "pf_ratio", "sf_ratio"],
    "worst": ["noradrenaline_equivalent", "sofa", "pf_ratio", "sofa2", "kdigo", "lactate_change_6h", "sf_ratio", "shock_index"],
    "recovery": ["kdigo", "fluid_balance_24h", "sofa2", "sofa", "sf_ratio", "noradrenaline_equivalent", "anion_gap", "corrected_sodium", "shock_index"],
}
MESS_KEYS = set(LATEST_NUMERIC)


class Views:
    """make_view per time, cached (one stay)."""

    def __init__(self, stay: StayRecord):
        self.stay = stay
        self._c: dict[pd.Timestamp, StayView] = {}

    def __call__(self, t: Any) -> StayView:
        t = pd.Timestamp(t)
        if t not in self._c:
            self._c[t] = make_view(self.stay, t)
        return self._c[t]


def _minute(t: pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(t).floor("min")


def _u(rng: random.Random, a_h: float, b_h: float) -> pd.Timedelta:
    return pd.Timedelta(minutes=int(round(rng.uniform(a_h, b_h) * 60)))


def stay_end(stay: StayRecord) -> pd.Timestamp:
    d = stay.tables["discharges"]
    if not d.empty and pd.notna(d["event_time"].iloc[0]):
        return pd.Timestamp(d["event_time"].iloc[0])
    return stay.last_available_time


def task_end(stay: StayRecord) -> pd.Timestamp:
    """The end of the record that a task may ask about: the stay's end, or the start of CPR when it comes before.
    Every family keeps its times at least 15 minutes before it, as
    before the stay's end, so no task is asked during a resuscitation."""
    end = stay_end(stay)
    p = stay.tables.get("procedures")
    if p is not None and not p.empty:
        cpr = p[p["procedure_key"] == "cpr"]
        if not cpr.empty:
            end = min(end, pd.Timestamp(cpr["start_time"].min()))
    return end


def worst_time(stay: StayRecord, rng: random.Random) -> pd.Timestamp | None:
    """The hour of the highest noradrenaline rate, else the lowest P/F gas, else the highest lactate or creatinine
    (read from the full record; generation only)."""
    m = stay.tables["medication_administrations"]
    na = m[(m["drug_key"] == "noradrenaline") & (m["rate"] > 0) & m["start_time"].notna()]
    if len(na):
        r = na.sort_values(["rate", "start_time"], ascending=[False, True]).iloc[0]
        dur = (r["end_time"] - r["start_time"]) / HOUR if pd.notna(r["end_time"]) else 1.0
        return pd.Timestamp(r["start_time"]) + _u(rng, 0.25, max(0.3, min(2.0, dur)))
    labs = stay.tables["lab_results"]
    ce = stay.tables["chart_events"]
    # Match the gas reader's view: supersession precedes invalid-status removal,
    # so an invalid replacement cannot restore the type row it superseded.
    superseded = set(labs["supersedes_row_id"].dropna())
    type_rows = labs[(labs["item_key"] == "gas_sample_type") & ~labs["row_id"].isin(superseded)
                     & ~labs["status"].isin(schema.INVALID_STATUSES)]
    sample_types = dict(zip(type_rows["specimen_id"], type_rows["value_text"].str.lower()))
    pao2 = labs[(labs["item_key"] == "gas_pao2") & labs["value_num"].notna()].sort_values("event_time")
    fio2 = ce[(ce["item_key"] == "fio2") & ce["value_num"].notna()].sort_values("event_time")
    had_pf = False
    if len(pao2) and len(fio2):
        mg = pd.merge_asof(pao2[["event_time", "available_time", "value_num", "specimen_id"]], fio2[["event_time", "value_num"]].rename(columns={"value_num": "fio2"}),
                           on="event_time", direction="backward", tolerance=HOUR)
        mg = mg[mg["fio2"].notna() & (mg["fio2"] > 0)]
        had_pf = len(mg) > 0
        # A missing or empty type reads as arterial, matching Gas.arterial.
        mg = mg[mg["specimen_id"].map(sample_types).fillna("arterial").isin(["", "arterial"])]
        if len(mg):
            r = mg.assign(pf=mg["value_num"] / mg["fio2"]).sort_values(["pf", "event_time"]).iloc[0]
            return pd.Timestamp(r["available_time"]) + _u(rng, 0.1, 1.0)
    for key in ("gas_lactate", "creatinine"):
        x = labs[(labs["item_key"] == key) & labs["value_num"].notna()]
        if len(x):
            r = x.sort_values(["value_num", "event_time"], ascending=[False, True]).iloc[0]
            return pd.Timestamp(r["available_time"]) + _u(rng, 0.1, 1.5)
    if had_pf:
        # Preserve the previous draw count if the arterial filter removes the
        # only P/F anchor and neither fallback is present.
        _u(rng, 0.1, 1.0)
    return None


def phase_times(stay: StayRecord, rng: random.Random) -> list[tuple[str, pd.Timestamp]]:
    adm, end = stay.admit_time, task_end(stay)
    span = (end - adm) / HOUR
    if span < 6:
        return []
    lo, hi = adm + 3 * HOUR, end - 15 * MIN
    out: list[tuple[str, pd.Timestamp]] = []

    def add(name: str, t: pd.Timestamp | None) -> None:
        if t is None:
            return
        t = _minute(min(max(t, lo), hi))
        if all(abs((t - u) / HOUR) >= 3 for _, u in out):
            out.append((name, t))

    add("early", adm + _u(rng, 4, min(24.0, span - 1)))
    add("worst", worst_time(stay, rng))
    add("recovery", end - _u(rng, 1, max(1.5, min(24.0, span - 4))))
    return sorted(out, key=lambda x: x[1])


def mornings(stay: StayRecord, rng: random.Random) -> list[pd.Timestamp]:
    adm, end = stay.admit_time, task_end(stay)
    days = pd.date_range(adm.normalize(), end.normalize(), freq="D")
    out = []
    for d in days:
        s = d + pd.Timedelta(hours=5) + _u(rng, 0, 1.5)
        if s >= adm + 6 * HOUR and s + 5 * HOUR <= end:
            out.append(_minute(s))
    return out


def mess_rows(stay: StayRecord) -> list[tuple[str, pd.Timestamp, pd.Timestamp | None]]:
    """(item_key, available_time, available_time of a later superseding row) for rows with record-level mess."""
    out = []
    for table in ("lab_results", "chart_events"):
        df = stay.tables[table]
        if df.empty:
            continue
        df = df[df["item_key"].isin(MESS_KEYS)]
        com = df["comment"].astype("string").fillna("").str.lower()
        sup_by = {txt(s): pd.Timestamp(a) for s, a in zip(df["supersedes_row_id"], df["available_time"]) if txt(s)}
        flagged = df[com.str.contains("haemoly|damp|corrected entry") | df["row_id"].isin(list(sup_by))]
        for r in flagged.itertuples():
            out.append((txt(r.item_key), pd.Timestamp(r.available_time), sup_by.get(txt(r.row_id))))
    return sorted(out, key=lambda x: (x[1], x[0]))


def _weighted(rng: random.Random, weights: dict[str, float]) -> str:
    keys = sorted(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys], k=1)[0]


# Decoys: a second, different pending or revision item in a share of
# stays, so that the id counter 02 of these families has ordinary support and an item that takes it is not marked by
# its counter alone. Each comes from its own stream, after the first item of its family, so no other draw moves and no
# ordinary id changes. The shares are this suite's choice.
SECOND_SHARE = {"pending": 0.5, "revision": 0.5}
SECOND_APART = 12 * HOUR  # the second item's clock is at least this far from the first's: another result, not a series


def second_pending(stay: StayRecord, seed: int, tp: pd.Timestamp, first: Solution, attempt) -> None:
    """A second pending item in `SECOND_SHARE["pending"]` of stays: at a morning on another day, its final clock at
    least `SECOND_APART` from the first item's, kept only when its answer differs from the first's (another pending
    result). The gap and the day are read on the final clocks, after the morning's offset, so a first item at the phase
    fallback cannot leave the two under 12 hours apart. Three draws for every stay that has a
    first pending item, from its own stream."""
    r = random.Random(f"synthicu-tasks-second-pending:{seed}:{stay.stay_id}")
    u_has, u_day, u_min = r.random(), r.random(), r.random()
    if u_has >= SECOND_SHARE["pending"]:
        return
    lo, hi = stay.admit_time + 3 * HOUR, stay_end(stay) - 15 * MIN
    clocks = [_minute(m - pd.Timedelta(minutes=int(u_min * 51)))
              for m in mornings(stay, random.Random(f"synthicu-tasks-second-mornings:{seed}:{stay.stay_id}"))]
    others = [t for t in clocks if t.normalize() != tp.normalize() and abs(t - tp) >= SECOND_APART and lo < t < hi]
    if not others:
        return
    t = others[int(u_day * len(others))]
    q = Question("pending", "pending", stay.stay_id, t, "orders")
    sol = solve(q, attempt.views)
    if sol is not None and sol.gold != first.gold:
        attempt.keep(q, sol, "other")


def second_revision(stay: StayRecord, seed: int, t1: pd.Timestamp, first: Solution, attempt) -> None:
    """A second revision item in `SECOND_SHARE["revision"]` of stays: the 24-hour fluid balance at another late or
    corrected fluid entry, its first clock at least `SECOND_APART` from the first item's, kept only when its answer differs
    from the first's (another revised value). Four draws for every stay that has a first revision item, from its own
    stream."""
    r = random.Random(f"synthicu-tasks-second-revision:{seed}:{stay.stay_id}")
    u_has, u_row, u_at, u_gap = r.random(), r.random(), r.random(), r.random()
    if u_has >= SECOND_SHARE["revision"]:
        return
    adm, end = stay.admit_time, stay_end(stay)
    f = stay.tables["fluid_io"]
    late = f[((f["available_time"] - f["event_time"]) >= HOUR) | f["supersedes_row_id"].notna()]
    late = late[(late["event_time"] >= adm + 2 * HOUR) & (late["available_time"] <= end - 3 * HOUR)]
    cands = []
    for _, row in late.iterrows():
        orig = f[f["row_id"] == txt(row["supersedes_row_id"])] if txt(row["supersedes_row_id"]) else None
        ev = pd.Timestamp(orig["event_time"].iloc[0]) if orig is not None and len(orig) else pd.Timestamp(row["event_time"])
        av = pd.Timestamp(row["available_time"])
        if av - ev > 2 * MIN:
            c = _minute(ev + (av - ev) * (0.05 + 0.9 * u_at))
            if abs(c - t1) >= SECOND_APART:
                cands.append(c)
    if not cands:
        return
    c1 = sorted(cands)[int(u_row * len(cands))]
    c2 = _minute(min(c1 + pd.Timedelta(minutes=int(round((3 + 9 * u_gap) * 60))), end - 5 * MIN))
    if c2 <= c1:
        return
    q = Question("revision", "revision", stay.stay_id, c2, "fluid_balance_24h", c1 - pd.Timedelta(hours=24), {"t1": c1})
    sol = solve(q, attempt.views)
    if sol is not None and sol.gold != first.gold:
        attempt.keep(q, sol, "other")


def first_time_at(stay: StayRecord, rng: random.Random, key: str) -> pd.Timestamp | None:
    """The clock of a first-time question, drawn evenly from admission plus 3 hours to 15 minutes before the
    stay's end (the clock limits of every other family, `phase_times`), and for KDIGO stage 2 to 96 hours after admission
    at most (to bound the scan, as before). One draw for each question asked."""
    adm, end = stay.admit_time, task_end(stay)
    lo, hi = adm + 3 * HOUR, end - 15 * MIN
    if key == "kdigo2":
        hi = min(hi, adm + 96 * HOUR)
    u = rng.random()
    if hi <= lo:
        return None
    return _minute(lo + (hi - lo) * u)


def _validate_family_counts(update_per_stay: int, revision_per_stay: int) -> None:
    for name, value in (("update_per_stay", update_per_stay), ("revision_per_stay", revision_per_stay)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{name} must be a positive integer")


def _extra_family_event_times(
    stay: StayRecord, rng: random.Random, family: str, first: pd.Timestamp,
    last: pd.Timestamp, used: set[pd.Timestamp],
) -> list[pd.Timestamp]:
    """Draw one distinct checkpoint per eligible event before minute fallback.

    Use the legacy morning-result and late/corrected-fluid pools, without moving
    any legacy draw. Every preferred window contains its event's availability.
    """
    intervals = []
    if family == "update":
        available = stay.tables["lab_results"]["available_time"].dropna()
        for morning in mornings(stay, rng):
            for av in available[(available > morning) & (available <= morning + 5 * HOUR)]:
                av = pd.Timestamp(av)
                low = max(first, av.ceil("min"), (morning + 2 * HOUR).ceil("min"))
                high = min(last, _minute(morning + 5 * HOUR), av.ceil("min") + 3 * HOUR - MIN)
                if low <= high:
                    intervals.append((low, high))
    else:
        fluids = stay.tables["fluid_io"]
        late = fluids[((fluids["available_time"] - fluids["event_time"]) >= HOUR)
                      | fluids["supersedes_row_id"].notna()]
        late = late[(late["event_time"] >= stay.admit_time + 2 * HOUR)
                    & (late["available_time"] <= task_end(stay) - 3 * HOUR)]
        for _, row in late.iterrows():
            original_id = txt(row["supersedes_row_id"])
            original = fluids[fluids["row_id"] == original_id] if original_id else None
            ev = pd.Timestamp(original["event_time"].iloc[0]
                              if original is not None and len(original) else row["event_time"])
            av = pd.Timestamp(row["available_time"])
            if av - ev <= 2 * MIN:
                continue
            low = max(first, max(ev + MIN, av - 3 * HOUR).ceil("min") + 3 * HOUR)
            high = min(last, av.ceil("min") - MIN + 3 * HOUR)
            if low <= high:
                intervals.append((low, high))
    rng.shuffle(intervals)
    reserved = set(used)
    times = []
    for low, high in intervals:
        choices = [low + offset * MIN for offset in range(int((high - low) // MIN) + 1)
                   if low + offset * MIN not in reserved]
        if choices:
            chosen = rng.choice(choices)
            times.append(chosen)
            reserved.add(chosen)
    return times


def _extra_family_questions(
    stay: StayRecord, seed: int, family: str, target: int,
    existing: list[tuple[Question, Solution, str]],
) -> list[tuple[Question, Solution, str]]:
    """Fill a target from event pools and unused minutes in the task horizon.

    Extra updates compare a three-hour window. Extra revisions compare the record
    three hours apart, for the earlier time's 24-hour fluid window. Both use the
    existing family solver. Updates try morning results first. Revisions choose
    the late/corrected pool with the legacy 0.75 share, otherwise an unused random
    minute. Exhaust the finite minute set before reporting a shortfall. A
    family-specific stream keeps other families and lower targets stable.
    """
    used = {q.as_of for q, _, _ in existing if q.family == family}
    if len(used) >= target:
        return []
    end = task_end(stay)
    last = _minute(end - (5 * MIN if end == stay_end(stay) else 15 * MIN))
    first = (stay.admit_time + 3 * HOUR).ceil("min")
    offsets = list(range(max(0, int((last - first) // MIN) + 1)))
    rng = random.Random(f"synthicu-tasks-extra-{family}:{seed}:{stay.stay_id}")
    preferred = _extra_family_event_times(stay, rng, family, first, last, used)
    preferred_set = set(preferred)
    rng.shuffle(offsets)
    fallback = [first + offset * MIN for offset in offsets
                if first + offset * MIN not in preferred_set]
    if family == "revision":
        candidates = []
        event_index = minute_index = 0
        while event_index < len(preferred) and minute_index < len(fallback):
            if rng.random() < 0.75:
                candidates.append(preferred[event_index])
                event_index += 1
            else:
                candidates.append(fallback[minute_index])
                minute_index += 1
        candidates.extend(preferred[event_index:])
        candidates.extend(fallback[minute_index:])
    else:
        candidates = preferred + fallback
    out = []
    for t in candidates:
        if t in used:
            continue
        earlier = t - 3 * HOUR
        if family == "update":
            q = Question(family, family, stay.stay_id, t, "criteria", earlier)
        else:
            q = Question(family, family, stay.stay_id, t, "fluid_balance_24h",
                         earlier - 24 * HOUR, {"t1": earlier})
        # Do not retain all candidate views when a sparse stay exhausts its checkpoints.
        sol = solve(q, Views(stay))
        if sol is not None:
            out.append((q, sol, "other"))
            used.add(t)
            if len(used) >= target:
                break
    return out


def stay_questions_and_solutions(
    stay: StayRecord, seed: int, *, update_per_stay: int = 1, revision_per_stay: int = 1,
) -> list[tuple[Question, Solution, str]]:
    """Every (question, solution, phase) of one stay, in a fixed order."""
    _validate_family_counts(update_per_stay, revision_per_stay)
    rng = random.Random(f"synthicu-tasks:{seed}:{stay.stay_id}")
    views = Views(stay)
    sid, adm, end = stay.stay_id, stay.admit_time, task_end(stay)
    phases = phase_times(stay, rng)
    if not phases:
        return []
    out: list[tuple[Question, Solution, str]] = []

    def attempt(q: Question, phase: str) -> Solution | None:
        sol = solve(q, views)
        if sol is not None:
            out.append((q, sol, phase))
        return sol

    attempt.views = views  # the second pending and revision items solve on the same views
    attempt.keep = lambda q, sol, phase: out.append((q, sol, phase))

    used_latest: set[str] = set()
    sofa_done = False
    for i, (phase, t) in enumerate(phases):
        # latest value
        for _ in range(4):
            key = _weighted(rng, {k: w for k, w in LATEST_WEIGHTS.items() if k not in used_latest})
            if attempt(Question("latest_value", "latest_value", sid, t, key), phase):
                used_latest.add(key)
                break
        # score at T (first applicable answer in a shuffled preference order)
        prefs = list(SCORE_PREFS[phase])
        head, tail = prefs[:3], prefs[3:]
        rng.shuffle(head)
        for name in (head + tail)[:5]:
            q = Question("score_at_time", "score", sid, t, name)
            ans = None
            if name == "sofa" and not sofa_done:
                from synthicu.tasks.families.score_at_time import answer_for, solve as solve_score

                ans = answer_for(q, views)
                sol = solve_score(q, views, answer=ans)
                if sol is None:
                    continue
                out.append((q, sol, phase))
                comp = rng.choice(SOFA_COMPONENTS)
                qc = Question("score_at_time", "score", sid, t, "sofa", params={"component": comp})
                solc = solve_score(qc, views, answer=ans)
                if solc is not None:
                    out.append((qc, solc, phase))
                sofa_done = True
                break
            if attempt(q, phase):
                break
        # trend (two phases)
        if i < 2 or len(phases) < 3:
            for _ in range(3):
                key = rng.choice(sorted(TREND_ITEMS))
                h = TREND_ITEMS[key]
                if attempt(Question("trend", "trend", sid, t, key, t - pd.Timedelta(hours=h), {"hours": h}), phase):
                    break
    # first time: the kinds to ask, the criteria the full record shows first, and some never-met controls
    kinds = ["noradrenaline", "intubation", "kdigo2"]
    rng.shuffle(kinds)
    # Prefer criteria the full record shows at some point; keep some never-met controls (generation only).
    m = stay.tables["medication_administrations"]
    occurs = {
        "noradrenaline": bool(((m["drug_key"] == "noradrenaline") & (m["rate"] > 0)).any()),
        "intubation": bool((stay.tables["procedures"]["procedure_key"] == "intubation").any()),
        "kdigo2": True,
    }
    kinds = [k for k in kinds if occurs[k]] + [k for k in kinds if not occurs[k] and rng.random() < 0.3]
    # Each first-time question is asked at a time drawn evenly
    # across the stay, from its own stream, so no other draw moves. Before, it was asked at the last phase, and the amount of
    # record (elapsed time) predicted the answer.
    rng_ft = random.Random(f"synthicu-tasks-first-time:{seed}:{sid}")
    n_ft = 0
    for k in kinds:
        tk = first_time_at(stay, rng_ft, k)
        if tk is None:
            continue
        if attempt(Question("first_time", "first_time", sid, tk, k), "other"):
            n_ft += 1
        if n_ft >= 2:
            break
    # update and pending on a morning window
    morns = mornings(stay, rng)
    if morns:
        s = rng.choice(morns)
        tu = _minute(s + _u(rng, 2, 5))
        attempt(Question("update", "update", sid, tu, "criteria", s), "other")
        tp = _minute(s - pd.Timedelta(minutes=rng.randint(0, 50)))
        first_pe = attempt(Question("pending", "pending", sid, tp, "orders"), "other")
        if first_pe is None:
            first_pe = attempt(Question("pending", "pending", sid, phases[0][1], "orders"), phases[0][0])
            tp = phases[0][1]
    else:
        phase, t = phases[-1]
        attempt(Question("update", "update", sid, t, "criteria", _minute(t - _u(rng, 3, 6))), phase)
        tp = phases[0][1]
        first_pe = attempt(Question("pending", "pending", sid, tp, "orders"), phases[0][0])
    if first_pe is not None:
        second_pending(stay, seed, tp, first_pe, attempt)
    # revision: a window with a late or corrected fluid entry (or, sometimes, any window)
    f = stay.tables["fluid_io"]
    late = f[((f["available_time"] - f["event_time"]) >= HOUR) | f["supersedes_row_id"].notna()]
    late = late[(late["event_time"] >= adm + 2 * HOUR) & (late["available_time"] <= end - 3 * HOUR)]
    t1 = None
    if len(late) and rng.random() < 0.75:
        r = late.iloc[rng.randrange(len(late))]
        orig = f[f["row_id"] == txt(r["supersedes_row_id"])] if txt(r["supersedes_row_id"]) else None
        ev = pd.Timestamp(orig["event_time"].iloc[0]) if orig is not None and len(orig) else pd.Timestamp(r["event_time"])
        av = pd.Timestamp(r["available_time"])
        if av - ev > 2 * MIN:
            t1 = _minute(ev + (av - ev) * rng.uniform(0.05, 0.95))
    if t1 is None:
        t1 = phases[rng.randrange(len(phases))][1]
    # these two items keep 5 minutes before the stay's end; in an arrest stay, 15 minutes before the CPR
    last = end - 5 * MIN if end == stay_end(stay) else end - 15 * MIN
    t2 = _minute(min(t1 + _u(rng, 3, 12), last))
    if t2 > t1:
        first_rv = attempt(Question("revision", "revision", sid, t2, "fluid_balance_24h", t1 - pd.Timedelta(hours=24), {"t1": t1}), "other")
        if first_rv is not None:
            second_revision(stay, seed, t1, first_rv, attempt)
    # one latest-value item at a row with record-level mess
    rows = mess_rows(stay)
    if rows:
        key, av, sup = rows[rng.randrange(len(rows))]
        if sup is not None and sup > av + 2 * MIN and rng.random() < 0.6:
            tm = av + (sup - av) * rng.uniform(0.1, 0.9)  # before the correction is visible
        else:
            tm = av + _u(rng, 0.02, 0.7)
        tm = _minute(min(tm, last))
        if tm > adm:
            attempt(Question("latest_value", "latest_value", sid, tm, key), "other")
    # the medication family, from its own stream and after every other item
    out += generate_medication.questions(stay, seed, views)
    # Keep the legacy items, order and random streams intact, including a missing
    # legacy family item when its target remains one. Extras are opt-in and appended.
    for family, target in (("update", update_per_stay), ("revision", revision_per_stay)):
        if target > 1:
            out += _extra_family_questions(stay, seed, family, target, out)
    return out


def _phase_tag(phase: str) -> str:
    return f"phase:{phase}"


def stay_items(
    stay: StayRecord, seed: int, *, include_allergy: bool = True, update_per_stay: int = 1, revision_per_stay: int = 1,
) -> list[TaskItem]:
    split = split_of(stay.stay_id)
    items = []
    counts: Counter[str] = Counter()
    questions = stay_questions_and_solutions(
        stay, seed, update_per_stay=update_per_stay, revision_per_stay=revision_per_stay,
    )
    # Outside the legacy six-hour early return, with medication still last.
    # Existing questions, relative order, family counters and streams stay intact.
    allergy = generate_allergy.questions(stay, seed, Views(stay)) if include_allergy else []
    before_medication = next((i for i, (q, _, _) in enumerate(questions) if q.family == "medication"), len(questions))
    questions[before_medication:before_medication] = allergy
    for q, sol, phase in questions:
        counts[q.family] += 1
        tid = f"{stay.stay_id}-{CODE[q.family]}-{counts[q.family]:02d}"
        tags = sorted(set(sol.tags) | {_phase_tag(phase), f"split:{split}"})
        items.append(
            TaskItem(
                task_id=tid,
                family=q.family,
                stay_id=stay.stay_id,
                as_of=iso(q.as_of),
                prompt=render(q),
                answer_type=sol.answer_type,
                gold=sol.gold,
                window_start=iso(q.window_start) if q.window_start is not None else None,
                provenance_row_ids=sorted(set(sol.provenance)),
                tags=tags,
            )
        )
    return items


# ---------------------------------------------------------------------------
# Cohort level
# ---------------------------------------------------------------------------

_COHORT: Cohort | None = None


def _init_worker(path: str) -> None:
    global _COHORT
    _COHORT = Cohort.load(path)


def _work(args: tuple[str, int, int, int, bool]) -> list[dict]:
    sid, seed, update_per_stay, revision_per_stay, include_allergy = args
    assert _COHORT is not None
    return [it.to_dict() for it in stay_items(
        _COHORT.stay(sid), seed, include_allergy=include_allergy,
        update_per_stay=update_per_stay, revision_per_stay=revision_per_stay,
    )]


def summarise(
    items: Iterable[dict], seed: int, n_stays: int, *,
    update_per_stay: int = 1, revision_per_stay: int = 1,
) -> dict:
    _validate_family_counts(update_per_stay, revision_per_stay)
    items = list(items)
    fam: dict[str, dict[str, int]] = {f: {"n": 0, "codified": 0, "boundary": 0} for f in FAMILIES}
    tags: Counter[str] = Counter()
    types: Counter[str] = Counter()
    for it in items:
        f = fam[it["family"]]
        f["n"] += 1
        f["codified" if it["gold"]["codified"] else "boundary"] += 1
        tags.update(it["tags"])
        types[it["answer_type"]] += 1
    n = len(items)
    codified = sum(1 for it in items if it["gold"]["codified"])
    summary = {
        "label": LABEL,
        "seed": seed,
        "n_stays": n_stays,
        "n_stays_with_items": len({it["stay_id"] for it in items}),
        "n_items": n,
        "codified_share": round(codified / n, 4) if n else None,
        "by_family": fam,
        "answer_types": dict(sorted(types.items())),
        "tags": dict(sorted(tags.items())),
        "splits": {s: sum(1 for it in items if f"split:{s}" in it["tags"]) for s in ("train", "test")},
    }
    if update_per_stay != 1 or revision_per_stay != 1:
        summary["family_targets"] = {}
        for family, target in (("update", update_per_stay), ("revision", revision_per_stay)):
            counts = Counter(it["stay_id"] for it in items if it["family"] == family)
            summary["family_targets"][family] = {
                "requested_per_stay": target,
                "requested": n_stays * target,
                "served": sum(counts.values()),
                "shortfall": n_stays * target - sum(min(target, n) for n in counts.values()),
                "stays_below_target": n_stays - sum(n >= target for n in counts.values()),
            }
    return summary


def summary_path(out: str | Path) -> Path:
    out = Path(out)
    return out.with_name(out.stem + ".summary.json")


def generate_tasks(cohort_path: str | Path, out: str | Path, seed: int = 20261007, *, workers: int | None = None, stay_ids: list[str] | None = None, update_per_stay: int = 1, revision_per_stay: int = 1, omit_seed: bool = False) -> Path:
    """Generate task items for a cohort; deterministic for a seed (and independent of `workers`)."""
    _validate_family_counts(update_per_stay, revision_per_stay)
    cohort_path, out = Path(cohort_path), Path(out)
    cohort = Cohort.load(cohort_path)
    sids = stay_ids if stay_ids is not None else cohort.stay_ids()
    allergy_stays = generate_allergy.selected_stays(cohort, seed)
    if workers is None:
        workers = int(os.environ.get("SYNTHICU_TASK_WORKERS", "0")) or min(2, os.cpu_count() or 1)
    if workers > 1 and len(sids) > 4:
        ctx = mp.get_context("spawn")
        with ctx.Pool(workers, initializer=_init_worker, initargs=(str(cohort_path),)) as pool:
            parts = pool.map(_work, [(sid, seed, update_per_stay, revision_per_stay, sid in allergy_stays) for sid in sids], chunksize=1)
    else:
        parts = [[it.to_dict() for it in stay_items(
            cohort.stay(sid), seed, include_allergy=sid in allergy_stays,
            update_per_stay=update_per_stay, revision_per_stay=revision_per_stay,
        )] for sid in sids]
    items = [d for p in parts for d in p]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for d in items:
            fh.write(json.dumps(d, ensure_ascii=False, default=_json_default) + "\n")
    summary = summarise(items, seed, len(sids),
                        update_per_stay=update_per_stay, revision_per_stay=revision_per_stay)
    if omit_seed:
        del summary["seed"]
    summary_path(out).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out


def _json_default(x: Any) -> Any:
    if isinstance(x, pd.Timestamp):
        return iso(x)
    if hasattr(x, "item"):
        return x.item()
    raise TypeError(f"not JSON serialisable: {type(x).__name__}")


def load_items(path: str | Path) -> list[TaskItem]:
    from synthicu.tasks.source import item_from_dict

    out = []
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(item_from_dict(json.loads(line)))
    return out


__all__ = ["generate_tasks", "stay_items", "load_items", "summary_path", "LATEST_ENUM"]
