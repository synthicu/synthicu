"""Generation of the medication family, about 8 items a stay.

Per stay, deterministic for a seed:
- the phase times T of the other families (`generate.phase_times` with a fresh copy of their stream, so the same
  times), with one prescription-chart item and one giving or infusion item at each;
- anchored times, drawn from the full record (generation only) 0 to 12 hours after an event becomes visible:
  a stop or a replacement, a due dose with its outcome (given, or a charted omission) and a time inside an overdue
  window;
- every other draw comes from the stream "synthicu-tasks-medication:<seed>:<stay>", so no draw of the other
  families moves and their items stay byte-identical;
- unsafe times are left out: a start, stop, hold start or hold end of the drug asked about at the same
  minute as T, and for infusion items a segment of that drug that ended in the 15 minutes before T while no
  segment of it runs at T;
- answer classes are drawn so that a drug's name does not tell its answer: stopped beside active, given beside
  not given, zero beside positive, every outcome of a due dose.

Gold always comes from `families.solve` on the view at T.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import random
from typing import Any, Callable

import pandas as pd

from synthicu.items import ANTIBIOTICS, DRUGS
from synthicu.record.store import StayRecord
from synthicu.record.view import StayView
from synthicu.tasks.common import Question, Solution, txt
from synthicu.tasks.families import medication as M
from synthicu.tasks.families import solve
from synthicu.tasks.medication_text import FAMILY, INFUSED_UNIT, LIST_KINDS, STATE_KINDS
from synthicu.tools.common import drop_future, is_na
from synthicu.tools.prescriptions import dose_timing, regular_courses

HOUR = pd.Timedelta(hours=1)
MIN = pd.Timedelta(minutes=1)
CHART = ("active_list", "state", "antibiotic_day", "next_due")
GIVEN = ("last_given", "doses_24h", "total_24h", "running_list", "rate_now", "pump_ml_h", "infused_24h", "rate_since")
FLUIDS = {"hartmanns", "plasmalyte", "saline_09", "red_cells", "platelet_transfusion", "ffp", "glucose_10_bolus", "glucose_50", M.OXYGEN}
TOTAL_DRUGS = ("paracetamol", "kcl", "mgso4", "phosphate_iv", "furosemide", "morphine_oral", "morphine_pca")
INFUSION_KEYS = {"running_list", "rate_now", "pump_ml_h", "infused_24h", "rate_since"}
POSITIVE_SHARE = 0.75  # the given-in-window questions: a drug given in the window (or at all) is drawn three times in four when one exists
RUNNING_SHARE = 0.6  # rate now: a drug that runs at T is drawn three times in five when one exists
CONTROL_SHARE = 0.5  # the overdue question: in a stay with no overdue window, a phase time as a control, where nothing is overdue
ANCHOR_SPAN_H = 12.0


def _drug_rate_unit(key: str) -> bool:
    return key in DRUGS and "/" in DRUGS[key][2]


def unsafe(view: StayView, t: pd.Timestamp, drug: str | None = None, infusion: bool = False) -> bool:
    """True when a start, stop, hold start or hold end of the drug (any drug when None) falls at the minute of T,
    or, for an infusion item, a segment of the drug ended in the 15 minutes before T."""
    rx = drop_future(view.table("prescriptions"), view.as_of, table="prescriptions")
    if drug is not None:
        rx = rx[rx["drug_key"] == drug]
    if ((rx["start_time"] == t) | (rx["stop_time"] == t)).any():
        return True
    h = drop_future(view.table("prescription_holds"), view.as_of, table="prescription_holds")
    h = h[h["prescription_id"].astype("string").isin(set(rx["row_id"].astype(str))).fillna(False).astype(bool)]
    if ((h["start_time"] == t) | (h["end_time"] == t)).any():
        return True
    m = M.administrations(view, t)
    if drug is not None:
        m = m[m["drug_key"] == drug]
    if ((m["start_time"] == t) | (m["end_t"] == t)).any():
        return True
    if infusion:
        # A segment that ended in the last 15 minutes with no segment of the same drug running now: either a stop
        # or a rate change charted a few minutes late (the next segment shows only when charted).
        seg = m[m["inf"]]
        ended = seg[(seg["end_t"] > t - 15 * MIN) & (seg["end_t"] <= t)]
        runs = set(seg[seg["end_t"].isna() & (seg["rate"] > 0)]["drug_key"])
        if (~ended["drug_key"].isin(runs)).any():
            return True
    return False


def _pick(rng: random.Random, classes: dict[str, list[Any]], weights: dict[str, float] | None = None) -> Any | None:
    """A class first (by weight among the classes that have members, evenly when no weights), then a member."""
    present = sorted(k for k, v in classes.items() if v)
    if not present:
        return None
    w = [(weights or {}).get(k, 1.0) for k in present]
    k = rng.choices(present, weights=w, k=1)[0]
    return rng.choice(classes[k])


def questions(stay: StayRecord, seed: int, views: Callable[[Any], StayView]) -> list[tuple[Question, Solution, str]]:
    from synthicu.tasks.generate import phase_times, task_end

    sid = stay.stay_id
    phases = phase_times(stay, random.Random(f"synthicu-tasks:{seed}:{sid}"))
    if not phases:
        return []
    rng = random.Random(f"synthicu-tasks-medication:{seed}:{sid}")
    adm, end = stay.admit_time, task_end(stay)
    lo, hi = adm + 3 * HOUR, end - 15 * MIN
    out: list[tuple[Question, Solution, str]] = []

    def q(t: pd.Timestamp, key: str, **params) -> Question:
        return Question(FAMILY, FAMILY, sid, t, key, None, params)

    def attempt(question: Question, phase: str) -> Solution | None:
        sol = solve(question, views)
        if sol is not None:
            out.append((question, sol, phase))
        return sol

    def clip(t: pd.Timestamp) -> pd.Timestamp | None:
        t = pd.Timestamp(t).floor("min")
        return t if lo <= t <= hi else None

    chart, given = list(CHART), list(GIVEN)
    rng.shuffle(chart)
    rng.shuffle(given)
    for i, (phase, t) in enumerate(phases):
        view = views(t)
        for order in (chart[i % len(chart):] + chart[:i % len(chart)], given[i % len(given):] + given[:i % len(given)]):
            for key in order:
                question = _at_time(rng, view, t, key, q)
                if question is not None and attempt(question, phase) is not None:
                    break
    full = views(end)
    # A stop or a replacement.
    rx = stay.tables["prescriptions"]
    events: list[tuple[str, pd.Timestamp, dict]] = []
    for r in rx.to_dict("records"):
        reason = txt(r.get("stop_reason"))
        if not is_na(r.get("stop_time")) and r["kind"] != "once" and reason not in ("changed", "transferred", "died"):
            events.append(("stops_24h", r["stop_time"], {}))
        if txt(r.get("replaces_row_id")) and r["drug_key"] != M.OXYGEN:
            key = "replacement_change" if rng.random() < 0.5 else "replaced_24h"
            params = {"drug": r["drug_key"], "kind": r["kind"]} if key == "replacement_change" else {}
            events.append((key, max(r["start_time"], r["available_time"]), params))
    _anchored(rng, events, views, q, attempt, clip, unsafe_drug=lambda p: p.get("drug"))
    # A due dose with its outcome, the class first; then a charted omission.
    firsts = {txt(c.givings["row_id"].iloc[0]) for c in regular_courses(full) if len(c.givings)}
    course_start = {}
    for c in regular_courses(full):
        for rid in c.ids:
            course_start[rid] = c.first_due
    drug_of = {txt(r["row_id"]): r["drug_key"] for r in rx.to_dict("records")}
    ma = stay.tables["medication_administrations"]
    dues: dict[str, list[tuple[str, pd.Timestamp, pd.Timestamp, str]]] = {"early": [], "on_time": [], "late": [], "missed": []}
    for r in ma[ma["due_time"].notna()].to_dict("records"):
        if txt(r["row_id"]) in firsts:
            continue
        timing = dose_timing(r["start_time"], r["due_time"], course_start.get(txt(r["prescription_id"])))
        if timing:
            dues[timing].append((r["drug_key"], r["due_time"], max(r["available_time"], r["due_time"]), "dose_outcome"))
    om = stay.tables["dose_omissions"]
    for o in om.to_dict("records"):
        drug = drug_of.get(txt(o["prescription_id"]))
        if drug:
            dues["missed"].append((drug, o["due_time"], max(o["available_time"], o["due_time"]), "dose_outcome"))
    # One item after a charted omission, when the stay has one.
    charted = [(o["due_time"], o["available_time"]) for o in om.to_dict("records")]
    rng.shuffle(charted)
    for due, seen in charted[:3]:
        t = clip(seen + pd.Timedelta(minutes=rng.randint(0, int(ANCHOR_SPAN_H * 60))))
        if t is None or t - due >= pd.Timedelta(hours=24) or unsafe(views(t), t):
            continue
        if attempt(q(t, "missed_24h"), "other") is not None:
            break
    for _ in range(3):
        ev = _pick(rng, dues)
        if ev is None:
            break
        drug, due, seen, key = ev
        t = clip(seen + pd.Timedelta(minutes=rng.randint(0, 360)))
        if t is None or t - due >= pd.Timedelta(hours=24):
            continue
        view = views(t)
        if unsafe(view, t, drug):
            continue
        if attempt(q(t, "dose_outcome", drug=drug, due=due), "other") is not None:
            break
    # A time inside an overdue window, or now and then a phase time as a control.
    windows = []
    for c in regular_courses(full):
        g = c.givings
        for r in g.iloc[1:].to_dict("records"):
            seen = max(r["start_time"], r["available_time"])
            if not is_na(r["due_time"]) and seen > r["due_time"] + 61 * MIN:
                windows.append((r["due_time"] + 61 * MIN, seen - MIN))
        o = om[om["prescription_id"].astype("string").isin(c.ids).fillna(False).astype(bool)]
        for r in o.to_dict("records"):
            if r["available_time"] > r["due_time"] + 61 * MIN:
                windows.append((r["due_time"] + 61 * MIN, r["available_time"] - MIN))
    for _ in range(3 if windows or rng.random() < CONTROL_SHARE else 0):
        if not windows:
            t = rng.choice(phases)[1]
        else:
            a, b = rng.choice(windows)
            t = clip(a + (b - a) * rng.random())
        if t is None or unsafe(views(t), t):
            continue
        if attempt(q(t, "overdue"), "other") is not None:
            break
    return out


def _anchored(rng, events, views, q, attempt, clip, unsafe_drug) -> None:
    if not events:
        return
    order = list(range(len(events)))
    rng.shuffle(order)
    for i in order[:3]:
        key, seen, params = events[i]
        t = clip(seen + pd.Timedelta(minutes=rng.randint(0, int(ANCHOR_SPAN_H * 60))))
        if t is None or t < seen:
            continue
        if unsafe(views(t), t, unsafe_drug(params)):
            continue
        if attempt(q(t, key, **params), "other") is not None:
            return


def _at_time(rng: random.Random, view: StayView, t: pd.Timestamp, key: str, q) -> Question | None:
    """A question of template `key` at a phase time T, or None when the stay has nothing safe to ask."""
    if key == "active_list":
        return None if unsafe(view, t) else q(t, key, kind=rng.choice(LIST_KINDS))
    if key == "running_list":
        return None if unsafe(view, t, infusion=True) else q(t, key)
    rx = M.prescriptions(view, t)
    rx = rx[rx["drug_key"] != M.OXYGEN]
    if key == "state":
        classes: dict[str, list] = {}
        for (drug, kind), g in rx[rx["kind"].isin(STATE_KINDS)].groupby(["drug_key", "kind"]):
            st = g.sort_values(["event_time", "row_id"]).iloc[-1]["state"]
            classes.setdefault(st, []).append((drug, kind))
        for _ in range(3):
            pick = _pick(rng, classes)
            if pick is not None and not unsafe(view, t, pick[0]):
                return q(t, key, drug=pick[0], kind=pick[1])
        return None
    if key == "antibiotic_day":
        drugs = sorted(set(rx[rx["drug_key"].isin(ANTIBIOTICS) & rx["state"].isin(["active", "on_hold"])]["drug_key"]))
        drugs = [d for d in drugs if not unsafe(view, t, d)]
        return q(t, key, drug=rng.choice(drugs)) if drugs else None
    if key == "next_due":
        drugs = []
        for c in M.courses(view, t):
            if M.course_active(c, t, view) is None or is_na(c.anchor) or unsafe(view, t, c.drug):
                continue
            given = set(c.givings["due_time"].dropna())
            om = M.omissions(view, t)
            missed = set(om[om["prescription_id"].astype("string").isin(c.ids).fillna(False).astype(bool)]["due_time"])
            if any(d != c.first_due and d not in given and d not in missed for d in c.due_times(t)
                   if d > t - pd.Timedelta(hours=24)):
                continue  # an earlier dose still has no outcome
            drugs.append(c.drug)
        return q(t, key, drug=rng.choice(sorted(set(drugs)))) if drugs else None
    if key in ("last_given", "doses_24h", "total_24h"):
        inter = rx[~rx["kind"].isin(["infusion", "protocol"]) & ~rx["drug_key"].isin(FLUIDS)]
        drugs = sorted(set(inter["drug_key"]))
        if key == "total_24h":
            drugs = [d for d in drugs if d in TOTAL_DRUGS]
        else:
            drugs = [d for d in drugs if d != "morphine_pca"]
        drugs = [d for d in drugs if not unsafe(view, t, d)]
        pos, neg = [], []
        for d in drugs:
            g = M.givings(view, t, d)
            has = len(g) if key == "last_given" else int((g["start_time"] > t - pd.Timedelta(hours=24)).sum())
            (pos if has else neg).append(d)
        if not pos and key != "last_given":
            return None  # a zero is asked only beside a stay time where some dose was given (answer balance)
        d = _pick(rng, {"pos": pos, "neg": neg}, {"pos": POSITIVE_SHARE, "neg": 1 - POSITIVE_SHARE})
        return q(t, key, drug=d) if d else None
    inf_rx = rx[rx["kind"].isin(["infusion", "protocol"])]
    run = set(M.running(view, t)["drug_key"])
    if key == "rate_now":
        drugs = [d for d in sorted(set(inf_rx["drug_key"])) if _drug_rate_unit(d) and not unsafe(view, t, d, infusion=True)]
        if not any(x in run for x in drugs):
            return None  # 0 is asked only beside a time where an infusion runs (answer balance)
        d = _pick(rng, {"run": [x for x in drugs if x in run], "off": [x for x in drugs if x not in run]},
                  {"run": RUNNING_SHARE, "off": 1 - RUNNING_SHARE})
        return q(t, key, drug=d) if d else None
    if key == "pump_ml_h":
        drugs = [d for d in sorted(run) if d in M.PUMP_DRUGS and not unsafe(view, t, d, infusion=True)]
        return q(t, key, drug=rng.choice(drugs)) if drugs else None
    if key == "infused_24h":
        drugs = [d for d in sorted(set(inf_rx["drug_key"])) if d in INFUSED_UNIT and not unsafe(view, t, d, infusion=True)]
        return q(t, key, drug=rng.choice(drugs)) if drugs else None
    if key == "rate_since":
        drugs = [d for d in sorted(run) if _drug_rate_unit(d) and not unsafe(view, t, d, infusion=True)]
        return q(t, key, drug=rng.choice(drugs)) if drugs else None
    raise ValueError(key)


__all__ = ["questions", "unsafe"]
