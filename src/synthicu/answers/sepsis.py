"""Sepsis-3 and septic shock at T (Singer 2016, with Seymour's suspicion of infection).

Source: the Sepsis-3 definitions (Singer 2016), Seymour's rule for suspected infection (Seymour 2016) and mimic-code's
sepsis3 concept, read for their criteria and their ambiguities. The choices this build makes are listed below.
Synthetic data. Clinically unreviewed.

- Suspected infection (Seymour's rule): an antibiotic ordered within 72 h after a culture, or a culture taken within 24 h
  after an antibiotic; a culture and an antibiotic at the same minute match, as culture first (this suite's
  convention; mimic-code matches them in neither direction). Onset is the first of the two. The
  first onset at or before T is the episode.
- Sepsis: the engine's own SOFA (1996), at each whole hour of the window from 48 h before to 24 h after the onset
  (cut at T and at admission), reaches the baseline plus 2. Baseline: the renal points of a charted premorbid
  creatinine (known pre-existing dysfunction), else 0.
- Septic shock: sepsis, and a lactate above 2 mmol/L drawn while a vasopressor runs, from 48 h before the onset to
  T. "After adequate fluid" is a judgement input: under 30 mL/kg in the 24 h before every qualifying lactate (a row
  straddling the window's start counts pro rata) is a boundary flag.
- `sepsis3` and `septic_shock` say whether the criteria have been met by T in the episode, at any time.
- `sepsis3_at_t` and `septic_shock_at_t` say whether the patient meets them at T (the question
  says which form it asks). Sepsis-3 at T: met by T in the episode, and the SOFA at T itself
  still at least the baseline plus 2. Septic shock at T: Sepsis-3 at T, a vasopressor running at T and the latest
  lactate drawn during that run (not before 48 h before the onset) above 2 mmol/L, with no age limit. So whoever
  meets the criteria at T has met them by T. The switch `ACTIVE_INFECTION_AT_T` (on by default:
  "Require an active infection at T") also requires a systemic antibiotic in force at T.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    DAY,
    HOUR,
    Ctx,
    combine_components,
    eval_time,
    infusion_segments,
    iso,
    lab_values,
    patient_info,
    text,
    weights,
)
from synthicu.answers.sofa import creatinine_points, sofa_components
from synthicu.items import ANTIBIOTICS, SPECIMENS
from synthicu.record.view import StayView

CULTURE_KEYS = tuple(SPECIMENS)
CULTURE_FIRST = pd.Timedelta(hours=72)
ANTIBIOTIC_FIRST = pd.Timedelta(hours=24)
BEFORE_ONSET = pd.Timedelta(hours=48)
AFTER_ONSET = pd.Timedelta(hours=24)
NOT_SYSTEMIC = ("topical", "eye", "ear", "ophthalmic", "otic", "ocular")
VASOPRESSORS = ("noradrenaline", "adrenaline", "vasopressin", "metaraminol", "phenylephrine", "dopamine", "terlipressin", "angiotensin_ii")
LACTATE_CUT = 2.0  # mmol/L, strictly above (exactly 2.0 does not qualify)
FLUID_ML_KG = 30.0  # Suite convention: crystalloid and colloid charted in the 24 h before a qualifying lactate, in mL/kg; below it, a judgement_input alternative on fluid adequacy.
LACTATE_BEFORE_PRESSOR = pd.Timedelta(hours=6)  # the alternative timing: a lactate in the 6 h before a vasopressor starts
# A switch for an active infection at T. On: Sepsis-3 at T, and so septic shock at T, also need
# the infection to be active at T: a systemic antibiotic in force at T. It is on: the reading chosen is
# "Require an active infection at T". Off was the earlier reading, under which a
# patient who met the criteria earlier and has a later organ failure from another cause still meets them at T.
ACTIVE_INFECTION_AT_T = True


@dataclass(frozen=True)
class Event:
    time: pd.Timestamp
    key: str
    row_id: str


# ---------------------------------------------------------------------------
# Suspicion of infection
# ---------------------------------------------------------------------------


def cultures(ctx: Ctx, t: pd.Timestamp, *, blood_only: bool = False) -> list[Event]:
    """Body-fluid cultures taken at or before t: culture orders with a collection time, and culture results in the
    view (a result reveals its specimen's collection). One event per specimen, at its collection time."""
    keys = ("blood_culture",) if blood_only else CULTURE_KEYS
    out: dict[str, Event] = {}
    o = ctx.table("orders")
    if not o.empty:
        o = o[o["order_key"].astype("string").fillna("").isin(keys) & o["collect_time"].notna()]
        for r in o.itertuples():
            ct = pd.Timestamp(r.collect_time)
            if ct <= t:
                sp = text(r.specimen_id) or text(r.row_id)
                if sp not in out or ct < out[sp].time:
                    out[sp] = Event(ct, text(r.order_key), text(r.row_id))
    m = ctx.table("micro_results")
    if not m.empty:
        m = m[m["specimen_type"].astype("string").fillna("").isin(keys)]
        for r in m.itertuples():
            ct = pd.Timestamp(r.event_time)
            if ct <= t:
                sp = text(r.specimen_id) or text(r.row_id)
                if sp not in out or ct < out[sp].time:
                    out[sp] = Event(ct, text(r.specimen_type), text(r.row_id))
    return sorted(out.values(), key=lambda e: (e.time, e.row_id))


def doses_given(ctx: Ctx, rx_row: Any, start: pd.Timestamp, t: pd.Timestamp) -> int:
    """Administrations of one antibiotic prescription started at or before t: those that name it, or, for rows
    that name no prescription, those of its drug from its start."""
    ma = ctx.table("medication_administrations")
    if ma.empty:
        return 0
    ma = ma[ma["start_time"].notna() & (ma["start_time"] <= t)]
    pid = ma["prescription_id"].astype("string") if "prescription_id" in ma else pd.Series(pd.NA, index=ma.index, dtype="string")
    mine = pid == text(rx_row.row_id)
    unnamed = pid.isna() & (ma["drug_key"].astype("string") == text(rx_row.drug_key)) & (ma["start_time"] >= start)
    return int((mine.fillna(False) | unnamed.fillna(False)).sum())


def single_dose(ctx: Ctx, rx_row: Any, start: pd.Timestamp, t: pd.Timestamp) -> bool:
    """A single dose: a one-off order or a course stopped by t after exactly one dose."""
    if text(rx_row.kind) == "once":
        return True
    stop = rx_row.stop_time
    return not pd.isna(stop) and pd.Timestamp(stop) <= t and doses_given(ctx, rx_row, start, t) == 1


def antibiotics(ctx: Ctx, t: pd.Timestamp, *, when: str = "order", exclude_prophylaxis: bool = False, exclude_single_doses: bool = False) -> list[Event]:
    """Systemic antibiotics at or before t: each prescription at its start (when="order"), or each administration
    at its start (when="given"). Topical, eye and ear routes are left out (mimic-code). exclude_single_doses leaves
    out a one-off order and a course stopped by t after one dose (order time only)."""
    out: list[Event] = []
    if when == "order":
        rx = ctx.table("prescriptions")
        if not rx.empty:
            rx = rx[rx["drug_key"].astype("string").fillna("").isin(ANTIBIOTICS)]
            for r in rx.itertuples():
                st = r.start_time if not pd.isna(r.start_time) else r.event_time
                if pd.isna(st) or pd.Timestamp(st) > t or text(r.route).lower() in NOT_SYSTEMIC:
                    continue
                if exclude_prophylaxis and "prophyla" in text(r.indication).lower():
                    continue
                if exclude_single_doses and single_dose(ctx, r, pd.Timestamp(st), t):
                    continue
                out.append(Event(pd.Timestamp(st), text(r.drug_key), text(r.row_id)))
    else:
        ma = ctx.table("medication_administrations")
        if not ma.empty:
            ma = ma[ma["drug_key"].astype("string").fillna("").isin(ANTIBIOTICS) & ma["start_time"].notna()]
            for r in ma.itertuples():
                if pd.Timestamp(r.start_time) <= t and text(r.route).lower() not in NOT_SYSTEMIC:
                    out.append(Event(pd.Timestamp(r.start_time), text(r.drug_key), text(r.row_id)))
    return sorted(out, key=lambda e: (e.time, e.row_id))


@dataclass(frozen=True)
class Suspicion:
    onset: pd.Timestamp
    antibiotic: Event
    culture: Event
    culture_first: bool


def suspicions(cs: list[Event], abx: list[Event], *, equal_counts: bool = True, exclusive_edges: bool = False) -> list[Suspicion]:
    """Seymour's rule for each antibiotic (mimic-code `suspicion_of_infection`): a culture in the 72 h before it
    makes the onset the earliest such culture; else a culture in the 24 h after it makes the onset the antibiotic.
    Equal times count as culture first (this suite's convention), or in neither direction without equal_counts (mimic-code). Both edges are inclusive
    unless exclusive_edges. Sorted by onset."""

    def within(gap: pd.Timedelta, limit: pd.Timedelta) -> bool:
        return gap < limit if exclusive_edges else gap <= limit

    out = []
    for a in abx:
        prior = [c for c in cs if (c.time < a.time or (equal_counts and c.time == a.time)) and within(a.time - c.time, CULTURE_FIRST)]
        if prior:
            c = min(prior, key=lambda x: (x.time, x.row_id))
            out.append(Suspicion(c.time, a, c, True))
            continue
        after = [c for c in cs if c.time > a.time and within(c.time - a.time, ANTIBIOTIC_FIRST)]
        if after:
            out.append(Suspicion(a.time, a, min(after, key=lambda x: (x.time, x.row_id)), False))
    return sorted(out, key=lambda s: (s.onset, s.antibiotic.row_id))


# ---------------------------------------------------------------------------
# SOFA over the window (the engine's own SOFA, scored hourly)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SofaPoint:
    time: pd.Timestamp
    value: int
    low: int  # lowest value of SOFA's own alternative rules (none ignored)
    high: int
    low_reasons: tuple[str, ...]
    high_reasons: tuple[str, ...]
    not_computable: bool = False  # an alternative of SOFA is "not computable" (a supported organ with no measurement)


def sofa_point(ctx: Ctx, t: pd.Timestamp) -> SofaPoint:
    def build() -> SofaPoint:
        comps = sofa_components(ctx, t)
        ans = combine_components("sofa", t, comps, "sofa1996")
        # Every component alternative as a total, before `resolve` keeps one per value: two rules that give the same
        # value both pass on their reason.
        every = [(None if a.value is None else ans.value - c.score + int(a.value), a.reason) for c in comps.values() for a in c.alts]
        # An unchanged numeric total cannot cause a different Sepsis answer. Keep all
        # reasons for differing totals and retain the independent None detection below.
        alts = [(v, r) for v, r in every if v is not None and v != ans.value]
        low = min([ans.value] + [v for v, _ in alts])
        high = max([ans.value] + [v for v, _ in alts])
        # A SOFA scored on a predicted verbal (a tracheostomy) is a judgement, so its
        # reason travels with both ends of the point
        extra = {"judgement_input"} if comps["cns"].detail.get("verbal_predicted") else set()
        return SofaPoint(
            t, int(ans.value), int(low), int(high),
            tuple(sorted({r for v, r in alts if v == low and r} | extra)),
            tuple(sorted({r for v, r in alts if v == high and r} | extra)),
            any(v is None for v, _ in every),
        )

    return ctx.memo(("sepsis_sofa", t), build)


def window_times(ctx: Ctx, onset: pd.Timestamp, t: pd.Timestamp) -> list[pd.Timestamp]:
    """Whole hours from 48 h before the onset (not before admission) to 24 h after it (not after T), and the end
    of the window itself (mimic-code scores SOFA hourly)."""
    admit = ctx.view.admit_time
    start = onset - BEFORE_ONSET
    if admit is not None and not pd.isna(admit):
        start = max(start, pd.Timestamp(admit))
    end = min(onset + AFTER_ONSET, t)
    if end < start:
        return []
    first = start.ceil("h")
    times = list(pd.date_range(first, end, freq="h")) if first <= end else []
    if not times or times[-1] != end:
        times.append(end)
    return times


def first_meeting(ctx: Ctx, times: list[pd.Timestamp], ok: Callable[[SofaPoint], bool]) -> SofaPoint | None:
    for x in times:
        p = sofa_point(ctx, x)
        if ok(p):
            return p
    return None


def first_rise(ctx: Ctx, times: list[pd.Timestamp], rise: int = 2) -> SofaPoint | None:
    """The first time at which SOFA is at least `rise` above its lowest value earlier in the window (any
    2-point rise within the window)."""
    low = None
    for x in times:
        p = sofa_point(ctx, x)
        if low is not None and p.value - low >= rise:
            return p
        low = p.value if low is None else min(low, p.value)
    return None


def pre_window_sofa(ctx: Ctx, onset: pd.Timestamp) -> int | None:
    """The last SOFA before the window (last pre-infection SOFA): the engine's SOFA at 48 h before the onset,
    which scores the 24 h before the window. None when the window opens at or before admission."""
    admit = ctx.view.admit_time
    x = onset - BEFORE_ONSET
    if admit is None or pd.isna(admit) or x <= pd.Timestamp(admit):
        return None
    return sofa_point(ctx, x).value


def sofa_not_computable(ctx: Ctx, res: "SepsisResult", t: pd.Timestamp) -> pd.Timestamp | None:
    """For a default "no" with a suspicion of infection, the first hour of its window at which SOFA has a "not
    computable" alternative (a supported organ with no measurement). Such an
    answer is a missing_data_rule item with "cannot tell" as the alternative. A default "yes" is left alone."""
    if res.met or res.onset is None:
        return None
    return next((x for x in window_times(ctx, res.onset, t) if sofa_point(ctx, x).not_computable), None)


def baseline(ctx: Ctx) -> tuple[int, dict]:
    """Known pre-existing dysfunction: the renal points of a charted premorbid creatinine."""
    info = patient_info(ctx)
    if info.premorbid_creatinine is None:
        return 0, {"rule": "assumed_0"}
    pts = creatinine_points(info.premorbid_creatinine)
    return pts, {"rule": "premorbid_creatinine", "premorbid_creatinine": info.premorbid_creatinine, "renal_points": pts}


def episode_baseline(ctx: Ctx, onset: pd.Timestamp, base: int | str | None) -> int:
    """The baseline of one episode under one rule: the default baseline, a fixed number or "pre_window" (the last SOFA
    before the episode's window, the default baseline when the window opens at admission)."""
    if base == "pre_window":
        pre = pre_window_sofa(ctx, onset)
        return baseline(ctx)[0] if pre is None else pre
    return baseline(ctx)[0] if base is None else int(base)


# ---------------------------------------------------------------------------
# One evaluation of Sepsis-3
# ---------------------------------------------------------------------------


@dataclass
class SepsisResult:
    met: bool
    onset: pd.Timestamp | None = None
    suspicion: Suspicion | None = None
    point: SofaPoint | None = None
    detail: dict = field(default_factory=dict)


def evaluate(ctx: Ctx, t: pd.Timestamp, *, blood_only: bool = False, when: str = "order", equal_counts: bool = True, any_episode: bool = False,
             exclude_prophylaxis: bool = False, exclusive_edges: bool = False, exclude_single_doses: bool = False, base: int | str | None = None,
             delta: str = "max_minus_baseline", sofa_rule: str = "default") -> SepsisResult:
    """Sepsis-3 by T under one set of rules. sofa_rule "low" or "high" uses the lowest or highest value of SOFA's
    own alternative rules at each hour. base "pre_window" is the last SOFA before each episode's window (the
    default baseline when the window opens at admission)."""
    key = ("sepsis_eval", t, blood_only, when, equal_counts, any_episode, exclude_prophylaxis, exclusive_edges, exclude_single_doses, base, delta, sofa_rule)

    def build() -> SepsisResult:
        abx = antibiotics(ctx, t, when=when, exclude_prophylaxis=exclude_prophylaxis, exclude_single_doses=exclude_single_doses)
        sus = suspicions(cultures(ctx, t, blood_only=blood_only), abx, equal_counts=equal_counts, exclusive_edges=exclusive_edges)
        sus = [s for s in sus if s.onset <= t]
        if not sus:
            return SepsisResult(False, detail={"suspicion": None})
        episodes = sus if any_episode else sus[:1]
        seen: set[pd.Timestamp] = set()
        for s in episodes:
            if s.onset in seen:
                continue
            seen.add(s.onset)
            b = episode_baseline(ctx, s.onset, base)
            times = window_times(ctx, s.onset, t)
            if delta == "rise_within_window":
                p = first_rise(ctx, times)
            else:
                pick = {"default": lambda q: q.value, "low": lambda q: q.low, "high": lambda q: q.high}[sofa_rule]
                p = first_meeting(ctx, times, lambda q: pick(q) - b >= 2)
            if p is not None:
                return SepsisResult(True, s.onset, s, p)
        return SepsisResult(False, sus[0].onset, sus[0])

    return ctx.memo(key, build)


def _sus_detail(s: Suspicion | None) -> dict | None:
    if s is None:
        return None
    return {"onset": iso(s.onset), "culture_first": s.culture_first, "antibiotic": {"drug": s.antibiotic.key, "time": iso(s.antibiotic.time), "row_id": s.antibiotic.row_id},
            "culture": {"specimen": s.culture.key, "time": iso(s.culture.time), "row_id": s.culture.row_id}}


SEPSIS_ALTERNATIVES: list[tuple[str, dict, str]] = [
    ("equal_times_do_not_match (mimic-code)", {"equal_counts": False}, "definition_disagreement"),
    ("blood_cultures_only", {"blood_only": True}, "definition_disagreement"),
    ("antibiotic_time:given", {"when": "given"}, "definition_disagreement"),
    ("exclude_prophylactic_antibiotics", {"exclude_prophylaxis": True}, "definition_disagreement"),
    ("every_suspicion_episode", {"any_episode": True}, "definition_disagreement"),
    ("baseline_0 (mimic-code)", {"base": 0}, "baseline_choice"),
    ("any_2_point_rise_within_window", {"delta": "rise_within_window"}, "definition_disagreement"),
    # Rules for the listed ambiguities that had no flag before; listed last so that the earlier rules keep
    # their place when two rules give the same value.
    ("window_edges_exclusive", {"exclusive_edges": True}, "definition_disagreement"),
    ("single_doses_left_out", {"exclude_single_doses": True}, "definition_disagreement"),
    ("baseline_last_sofa_before_window", {"base": "pre_window"}, "baseline_choice"),
]


def sepsis_alternatives(ctx: Ctx, t: pd.Timestamp, default: SepsisResult) -> list[tuple[str, SepsisResult, str]]:
    """(rule, result, reason) for each alternative rule in SEPSIS_ALTERNATIVES, and for SOFA's own alternatives at each hour."""
    out = [(rule, evaluate(ctx, t, **kw), reason) for rule, kw, reason in SEPSIS_ALTERNATIVES]
    if default.met:
        lo = evaluate(ctx, t, sofa_rule="low")
        if not lo.met:
            reasons = sorted({r for x in window_times(ctx, default.onset, t) for r in sofa_point(ctx, x).low_reasons}) or ["missing_data_rule"]
            out += [(f"sofa_alternative_rules:lowest:{r}", lo, r) for r in reasons]
    elif default.onset is not None:
        hi = evaluate(ctx, t, sofa_rule="high")
        if hi.met:
            reasons = list(hi.point.high_reasons) if hi.point and hi.point.high_reasons else ["definition_disagreement"]
            out += [(f"sofa_alternative_rules:highest:{r}", hi, r) for r in reasons]
    return out


def yn(x: bool) -> str:
    return "yes" if x else "no"


def sepsis3(view: StayView, at: Any = None) -> Answer:
    """Sepsis-3 by T: "yes" when a suspicion of infection (Seymour's rule, the first episode with onset at or before
    T) has the engine's SOFA (1996) at least 2 above the baseline at some whole hour from 48 h before to 24 h
    after the onset, cut at T (Singer 2016; Seymour 2016). Baseline: the renal points of a charted
    premorbid creatinine, else 0. Boundary flags: each listed ambiguity (equal times, blood cultures only, order
    or administration time, every episode, baseline 0, any 2-point rise) and SOFA's own alternative rules."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    res = evaluate(ctx, t)
    b, bdetail = baseline(ctx)
    components: dict[str, Any] = {"suspicion": _sus_detail(res.suspicion), "baseline": {"points": b, **bdetail}}
    if res.point is not None:
        components["sofa_meeting"] = {"time": iso(res.point.time), "value": res.point.value}
    if res.onset is not None:
        times = window_times(ctx, res.onset, t)
        components["window"] = {"start": iso(times[0]) if times else None, "end": iso(times[-1]) if times else None, "complete": res.onset + AFTER_ONSET <= t}
    others = [Alternative(rule, yn(r.met), reason) for rule, r, reason in sepsis_alternatives(ctx, t, res)]
    nc = sofa_not_computable(ctx, res, t)
    if nc is not None:
        components["sofa_not_computable_at"] = iso(nc)
        others.append(Alternative("sofa_not_computable:supported_organ_without_measurement", None, "missing_data_rule"))
    return resolve("sepsis3", t, Alternative("seymour:first_episode:sofa1996_rise_2", yn(res.met)), others, components=components,
                   note="Sepsis-3 criteria met by T (Singer 2016; suspicion by Seymour 2016).")


# ---------------------------------------------------------------------------
# Sepsis-3 at T (the criteria still met at T)
# ---------------------------------------------------------------------------


def antibiotic_in_force(ctx: Ctx, t: pd.Timestamp, *, exclude_prophylaxis: bool = False) -> Event | None:
    """The latest-started systemic antibiotic prescription (the drugs and routes of the suspicion rule) in force at t: started at or
    before t and not stopped by t. The active-infection switch reads it as an infection still active at T. The chart does not link a
    prescription to an episode, so any such antibiotic counts; under the rule that leaves out prophylactic
    antibiotics, those do not."""
    rx = ctx.table("prescriptions")
    best: Event | None = None
    if rx.empty:
        return best
    for r in rx[rx["drug_key"].astype("string").fillna("").isin(ANTIBIOTICS)].itertuples():
        st = r.start_time if not pd.isna(r.start_time) else r.event_time
        if pd.isna(st) or pd.Timestamp(st) > t or text(r.route).lower() in NOT_SYSTEMIC:
            continue
        if exclude_prophylaxis and "prophyla" in text(r.indication).lower():
            continue
        if not pd.isna(r.stop_time) and pd.Timestamp(r.stop_time) <= t:
            continue
        ev = Event(pd.Timestamp(st), text(r.drug_key), text(r.row_id))
        if best is None or (ev.time, ev.row_id) > (best.time, best.row_id):
            best = ev
    return best


def evaluate_at(ctx: Ctx, t: pd.Timestamp, *, active_infection: bool = False, **rules: Any) -> SepsisResult:
    """Sepsis-3 at T under one set of rules: met by T under those rules (`evaluate`), and the SOFA at T
    itself still at least the episode's baseline plus 2, with the same SOFA rule. "Any 2-point rise within the
    window" decides only whether the criteria were met by T; at T the default check stands, because for a
    patient admitted septic the lowest SOFA since admission is already raised (this suite's reading).
    The point of a "yes" is the SOFA at T. With `active_infection` (the
    switch), a systemic antibiotic must also be in force at T."""
    key = ("sepsis_eval_at", t, active_infection, tuple(sorted(rules.items())))

    def build() -> SepsisResult:
        by = evaluate(ctx, t, **rules)
        if not by.met:
            return SepsisResult(False, by.onset, by.suspicion, detail={"met_by_t": False})
        p = sofa_point(ctx, t)
        value = {"default": p.value, "low": p.low, "high": p.high}[rules.get("sofa_rule", "default")]
        ok = value - episode_baseline(ctx, by.onset, rules.get("base")) >= 2
        if ok and active_infection:
            ok = antibiotic_in_force(ctx, t, exclude_prophylaxis=rules.get("exclude_prophylaxis", False)) is not None
        return SepsisResult(ok, by.onset, by.suspicion, p if ok else None, detail={"met_by_t": True})

    return ctx.memo(key, build)


def sepsis_alternatives_at(ctx: Ctx, t: pd.Timestamp, default: SepsisResult, *, active_infection: bool = False) -> list[tuple[str, SepsisResult, str]]:
    """(rule, result, reason) at T for each alternative rule in SEPSIS_ALTERNATIVES, and for SOFA's own alternative rules, each
    applied by T and at T at once. A SOFA rule's reasons come from where it changes the answer: the window's hours
    when it changes the answer by T, and the SOFA at T when it changes the check at T."""
    out = [(rule, evaluate_at(ctx, t, active_infection=active_infection, **kw), reason) for rule, kw, reason in SEPSIS_ALTERNATIVES]
    if default.met:
        lo = evaluate_at(ctx, t, active_infection=active_infection, sofa_rule="low")
        if not lo.met:
            if evaluate(ctx, t, sofa_rule="low").met:
                reasons = set(sofa_point(ctx, t).low_reasons)
            else:
                reasons = {r for x in window_times(ctx, default.onset, t) for r in sofa_point(ctx, x).low_reasons}
            out += [(f"sofa_alternative_rules:lowest:{r}", lo, r) for r in sorted(reasons) or ["missing_data_rule"]]
    elif default.onset is not None:
        hi = evaluate_at(ctx, t, active_infection=active_infection, sofa_rule="high")
        if hi.met:
            reasons = set()
            if not evaluate(ctx, t).met:
                p = evaluate(ctx, t, sofa_rule="high").point
                reasons |= set(p.high_reasons) if p is not None else set()
            now = sofa_point(ctx, t)
            if now.value - baseline(ctx)[0] < 2:
                reasons |= set(now.high_reasons)
            out += [(f"sofa_alternative_rules:highest:{r}", hi, r) for r in sorted(reasons) or ["definition_disagreement"]]
    return out


def sofa_not_computable_at(ctx: Ctx, res: SepsisResult, t: pd.Timestamp, *, active_infection: bool = False) -> pd.Timestamp | None:
    """The "cannot tell" rule at T: for a default "no" with a suspicion of infection, the time at which SOFA has a "not computable"
    alternative (a supported organ with no measurement). When the criteria were not met by T, the first such hour of the window, as for `sepsis3`;
    when they were, T itself. With the active-infection switch on and no antibiotic in force at T, the answer is "no" whatever the
    SOFA, by T or at T, so none."""
    if res.met or res.onset is None:
        return None
    if active_infection and antibiotic_in_force(ctx, t) is None:
        return None
    by = evaluate(ctx, t)
    if not by.met:
        return sofa_not_computable(ctx, by, t)
    return t if sofa_point(ctx, t).not_computable else None


def _active_detail(ctx: Ctx, t: pd.Timestamp, active: bool) -> dict[str, Any]:
    ab = antibiotic_in_force(ctx, t)
    return {"active_infection_required": active,
            "antibiotic_in_force_at_t": None if ab is None else {"drug": ab.key, "start": iso(ab.time), "row_id": ab.row_id}}


def sepsis3_at_t(view: StayView, at: Any = None, *, active_infection: bool | None = None) -> Answer:
    """Sepsis-3 at T: "yes" when the criteria have been met by T in the episode, as `sepsis3`, and the
    engine's SOFA (1996) at T itself is still at least the baseline plus 2. A patient who has recovered, with SOFA at
    T below that, is "no" while `sepsis3` stays "yes". The 24 h association window of Seymour's rule does not limit T, and no end
    of the infection is inferred unless the active-infection switch is on (`active_infection`, default `ACTIVE_INFECTION_AT_T`,
    on by default): then a systemic antibiotic must also be in force at T. Boundary flags: each listed alternative and SOFA's
    own alternative rules, applied by T and at T at once, and "cannot tell" when SOFA is not computable, by T or at T."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    active = ACTIVE_INFECTION_AT_T if active_infection is None else active_infection
    res = evaluate_at(ctx, t, active_infection=active)
    by = evaluate(ctx, t)
    b, bdetail = baseline(ctx)
    components: dict[str, Any] = {"suspicion": _sus_detail(res.suspicion), "baseline": {"points": b, **bdetail}, "met_by_t": yn(by.met),
                                  **_active_detail(ctx, t, active)}
    if by.point is not None:
        components["sofa_meeting"] = {"time": iso(by.point.time), "value": by.point.value}
    if res.onset is not None:
        components["sofa_at_t"] = {"time": iso(t), "value": sofa_point(ctx, t).value}
    others = [Alternative(rule, yn(r.met), reason) for rule, r, reason in sepsis_alternatives_at(ctx, t, res, active_infection=active)]
    nc = sofa_not_computable_at(ctx, res, t, active_infection=active)
    if nc is not None:
        components["sofa_not_computable_at"] = iso(nc)
        others.append(Alternative("sofa_not_computable:supported_organ_without_measurement", None, "missing_data_rule"))
    return resolve("sepsis3_at_t", t, Alternative("seymour:first_episode:met_by_T:sofa1996_at_T_rise_2", yn(res.met)), others,
                   components=components, note="Sepsis-3 criteria met at T: met by T, and the SOFA at T still at least the baseline plus 2 (Singer 2016).")


def qsofa(rr: float, sbp: float, gcs: float) -> int:
    """qSOFA, a screen outside the ICU and not an answer of the engine: respiratory rate 22 or more, systolic
    pressure 100 or less, GCS below 15; positive at 2 or more."""
    return int(rr >= 22) + int(sbp <= 100) + int(gcs < 15)


# ---------------------------------------------------------------------------
# Septic shock
# ---------------------------------------------------------------------------


@dataclass
class Run:
    start: pd.Timestamp
    end: pd.Timestamp | None
    drugs: set[str]


def positive_pieces(segs: list) -> list[tuple[pd.Timestamp, pd.Timestamp | None, str]]:
    """The stretches in which one drug runs at a rate above 0. Where its segments overlap, the one that started later
    sets the rate, so a later zero-rate segment ends an earlier positive one."""
    segs = sorted(segs, key=lambda s: (s.start, s.row_id))
    cuts = sorted({s.start for s in segs} | {s.end for s in segs if s.end is not None})
    out: list[tuple[pd.Timestamp, pd.Timestamp | None, str]] = []
    for i, a in enumerate(cuts):
        b = cuts[i + 1] if i + 1 < len(cuts) else None
        live = [s for s in segs if s.start <= a and (s.end is None or s.end > a)]
        if live and live[-1].rate > 0:
            if out and out[-1][1] == a:
                out[-1] = (out[-1][0], b, out[-1][2])
            else:
                out.append((a, b, live[-1].drug))
    return out


def vasopressor_runs(ctx: Ctx, t: pd.Timestamp) -> list[Run]:
    """Runs of any vasopressor with a positive rate started at or before t (dobutamine, an inotrope, is not one)."""
    by_drug: dict[str, list] = {}
    for s in infusion_segments(ctx, t, VASOPRESSORS):
        by_drug.setdefault(s.drug, []).append(s)
    pieces = sorted((p for segs in by_drug.values() for p in positive_pieces(segs)), key=lambda p: p[0])
    runs: list[Run] = []
    for start, end, drug in pieces:
        s = Run(start, end, {drug})
        end = s.end
        if runs and (runs[-1].end is None or s.start <= runs[-1].end):
            r = runs[-1]
            r.end = None if r.end is None or end is None else max(r.end, end)
            r.drugs.add(drug)
        else:
            runs.append(s)
    return runs


def _running(runs: list[Run], x: pd.Timestamp) -> Run | None:
    return next((r for r in runs if r.start <= x and (r.end is None or r.end > x)), None)


def shock_by(ctx: Ctx, t: pd.Timestamp, onset: pd.Timestamp, *, timing: str = "during", cut: float = LACTATE_CUT) -> tuple[bool, dict]:
    """A lactate above `cut` drawn while a vasopressor runs (timing "during"), or in the 6 h before a run starts
    ("before_start"), from 48 h before the onset to T. The detail lists every qualifying lactate."""
    runs = vasopressor_runs(ctx, t)
    # A gas row whose comment marks an artefact is not scored.
    lacts = lab_values(ctx, ("gas_lactate",), t, onset - BEFORE_ONSET - pd.Timedelta(1), drop_artefacts=True)
    hits = []
    for v in lacts:
        if timing == "during":
            r = _running(runs, v.time)
        else:
            r = next((r for r in runs if r.start >= v.time and r.start - v.time <= LACTATE_BEFORE_PRESSOR), None)
        if r is not None and v.value > cut + 1e-9:
            hits.append({"lactate": v.value, "time": iso(v.time), "row_id": v.row_id, "vasopressor_start": iso(r.start), "vasopressors": sorted(r.drugs)})
    if hits:
        return True, {"qualifying_lactates": hits}
    return False, {"vasopressor_run": bool(runs), "max_lactate_in_window": max((v.value for v in lacts), default=None)}


def fluid_before(ctx: Ctx, x: pd.Timestamp, t: pd.Timestamp) -> tuple[float | None, float]:
    """Crystalloid and colloid charted in (x - 24 h, x], in mL/kg of the weight at x (the "d5" rule), unrounded:
    the 30 mL/kg comparison uses the exact value and only the components are rounded."""
    df = ctx.table("fluid_io")
    vol = 0.0
    if not df.empty:
        d = df[(df["direction"].astype("string") == "in") & df["category"].astype("string").isin(["crystalloid", "colloid"])]
        d = d[(d["event_time"] > x - DAY) & (d["event_time"] <= x) & d["volume_ml"].notna()]
        # A row that began before the window counts pro rata by time, as the fluid balance does.
        # A row with no period start is read as the hour before its end.
        for r in d.itertuples():
            e = pd.Timestamp(r.event_time)
            s = e - HOUR if pd.isna(r.period_start) else pd.Timestamp(r.period_start)
            frac = (e - (x - DAY)) / (e - s) if s < x - DAY and e > s else 1.0
            vol += float(r.volume_ml) * frac
    w = weights(ctx, t).d5(x)
    return (None if not w else vol / w), vol


def septic_shock(view: StayView, at: Any = None) -> Answer:
    """Septic shock by T: "yes" when Sepsis-3 is met (as `sepsis3`) and a lactate above 2 mmol/L was drawn while a
    vasopressor ran, from 48 h before the onset to T (Singer 2016). Boundary flags: Sepsis-3's
    own; a lactate before the vasopressor rather than during it; less than 30 mL/kg of crystalloid or colloid in the 24 h before every qualifying lactate ("after adequate
    fluid" is a judgement input, with a straddling row counted pro rata). A lactate near 2.0 counts as charted
    (no threshold-margin flag)."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    res = evaluate(ctx, t)
    components: dict[str, Any] = {"sepsis3": yn(res.met), "suspicion": _sus_detail(res.suspicion)}
    rule = "sepsis3:lactate_above_2_while_on_vasopressor"
    met, detail = shock_by(ctx, t, res.onset) if res.onset is not None else (False, {})
    value = res.met and met
    others: list[Alternative] = []
    # Sepsis-3's own alternatives: where they say no, shock is no; where they say yes, the lactate is read from that
    # rule's onset. They apply when the default rule finds no suspicion as well.
    for r, alt, reason in sepsis_alternatives(ctx, t, res):
        same = res.onset is not None and alt.onset == res.onset
        shock_alt = alt.met and (met if same else alt.onset is not None and shock_by(ctx, t, alt.onset)[0])
        others.append(Alternative(f"sepsis3:{r}", yn(shock_alt), reason))
    if res.onset is None:
        return resolve("septic_shock", t, Alternative(rule, "no"), others, components=components, note="No suspicion of infection by T.")
    components["shock"] = detail
    nc = sofa_not_computable(ctx, res, t)
    if nc is not None and met:
        # SOFA not computable: Sepsis-3 cannot be told, and the lactate criterion of shock is met, so shock cannot be told either.
        components["sofa_not_computable_at"] = iso(nc)
        others.append(Alternative("sepsis3:sofa_not_computable:supported_organ_without_measurement", None, "missing_data_rule"))
    before, bdetail = shock_by(ctx, t, res.onset, timing="before_start")
    if before != met:
        components["lactate_before_vasopressor"] = bdetail
        others.append(Alternative("lactate_in_6h_before_vasopressor", yn(res.met and (met or before)), "definition_disagreement"))
    if value:
        # Adequate fluid: settled when some qualifying lactate has 30 mL/kg or more of crystalloid or
        # colloid charted in the 24 h before it; otherwise a judgement input.
        fluid = [(h["time"], *fluid_before(ctx, pd.Timestamp(h["time"]), t)) for h in detail["qualifying_lactates"]]
        best = max(fluid, key=lambda f: -1 if f[1] is None else f[1])
        components["fluid_before_lactate"] = {"lactate_time": best[0], "ml": best[2], "ml_per_kg": None if best[1] is None else round(best[1], 1)}
        if best[1] is None or best[1] < FLUID_ML_KG - 1e-9:
            others.append(Alternative("fluid_not_adequate:under_30_ml_kg", "no", "judgement_input"))
    return resolve("septic_shock", t, Alternative(rule, yn(value)), others, components=components, note="Septic shock criteria met by T (Singer 2016).")


# ---------------------------------------------------------------------------
# Septic shock at T (the criteria still met at T)
# ---------------------------------------------------------------------------


def shock_now(ctx: Ctx, t: pd.Timestamp, onset: pd.Timestamp, *, timing: str = "during", cut: float = LACTATE_CUT) -> tuple[bool, dict]:
    """Shock's own criteria at T: a vasopressor runs at T, and the latest lactate drawn during that run,
    not before 48 h before the onset (as by T), is above `cut`. No age limit, as for DKA resolution. timing "before_start": when no
    lactate was drawn during the run, the latest one in the 6 h before the run started (the alternative timing)."""
    run = _running(vasopressor_runs(ctx, t), t)
    if run is None:
        return False, {"vasopressor_at_t": None}
    detail: dict[str, Any] = {"vasopressor_at_t": {"start": iso(run.start), "vasopressors": sorted(run.drugs)}}
    since = max(run.start - LACTATE_BEFORE_PRESSOR, onset - BEFORE_ONSET)
    # A gas row whose comment marks an artefact is not scored, as for every answer.
    lacts = lab_values(ctx, ("gas_lactate",), t, since - pd.Timedelta(1), drop_artefacts=True)
    during = [v for v in lacts if v.time >= run.start]
    if timing == "during":
        v = during[-1] if during else None
    else:
        v = None if during else (lacts[-1] if lacts else None)
    if v is None:
        return False, {**detail, "lactate": None}
    return v.value > cut + 1e-9, {**detail, "lactate": {"value": v.value, "time": iso(v.time), "row_id": v.row_id}}


def septic_shock_at_t(view: StayView, at: Any = None, *, active_infection: bool | None = None) -> Answer:
    """Septic shock at T: "yes" when Sepsis-3 is met at T (as `sepsis3_at_t`, with the same switch), a
    vasopressor runs at T and the latest lactate drawn during that run (not before 48 h before the onset) is above
    2 mmol/L, with no age limit. A patient off vasopressors at T, or whose latest lactate on the run is 2.0 or less,
    is "no" while `septic_shock` stays "yes". Boundary flags: Sepsis-3's own at T; a lactate in the 6 h before the run
    started when none was drawn during it; less than 30 mL/kg of crystalloid or colloid in the 24 h before it
    (a straddling row pro rata). A lactate near 2.0 counts as charted (no threshold-margin flag)."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    active = ACTIVE_INFECTION_AT_T if active_infection is None else active_infection
    res = evaluate_at(ctx, t, active_infection=active)
    components: dict[str, Any] = {"sepsis3_at_t": yn(res.met), "suspicion": _sus_detail(res.suspicion), **_active_detail(ctx, t, active)}
    rule = "sepsis3_at_T:vasopressor_at_T:latest_lactate_of_the_run_above_2"
    met, detail = shock_now(ctx, t, res.onset) if res.onset is not None else (False, {})
    value = res.met and met
    others: list[Alternative] = []
    # Sepsis-3's own alternatives at T: where they say no, shock is no; where they say yes, the lactate is read from
    # that rule's onset, also when the default rule finds no suspicion (as by T).
    for r, alt, reason in sepsis_alternatives_at(ctx, t, res, active_infection=active):
        same = res.onset is not None and alt.onset == res.onset
        shock_alt = alt.met and (met if same else alt.onset is not None and shock_now(ctx, t, alt.onset)[0])
        others.append(Alternative(f"sepsis3:{r}", yn(shock_alt), reason))
    if res.onset is None:
        return resolve("septic_shock_at_t", t, Alternative(rule, "no"), others, components=components, note="No suspicion of infection by T.")
    components["shock"] = detail
    nc = sofa_not_computable_at(ctx, res, t, active_infection=active)
    if nc is not None and met:
        # SOFA not computable: Sepsis-3 at T cannot be told, and shock's own criteria hold at T, so shock at T cannot be told either.
        components["sofa_not_computable_at"] = iso(nc)
        others.append(Alternative("sepsis3:sofa_not_computable:supported_organ_without_measurement", None, "missing_data_rule"))
    before, bdetail = shock_now(ctx, t, res.onset, timing="before_start")
    if before != met:
        components["lactate_before_vasopressor"] = bdetail
        others.append(Alternative("lactate_in_6h_before_vasopressor", yn(res.met and (met or before)), "definition_disagreement"))
    if value:
        # Adequate fluid (a straddling row pro rata), read before the lactate that decides at T.
        x = pd.Timestamp(detail["lactate"]["time"])
        per_kg, ml = fluid_before(ctx, x, t)
        components["fluid_before_lactate"] = {"lactate_time": iso(x), "ml": ml, "ml_per_kg": None if per_kg is None else round(per_kg, 1)}
        if per_kg is None or per_kg < FLUID_ML_KG - 1e-9:
            others.append(Alternative("fluid_not_adequate:under_30_ml_kg", "no", "judgement_input"))
    return resolve("septic_shock_at_t", t, Alternative(rule, yn(value)), others, components=components, note="Septic shock criteria met at T (Singer 2016).")


__all__ = ["sepsis3", "septic_shock", "sepsis3_at_t", "septic_shock_at_t", "suspicions", "cultures", "antibiotics", "qsofa", "Event", "Suspicion"]
