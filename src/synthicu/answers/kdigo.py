"""KDIGO 2012 AKI stage at T: creatinine stage, urine-output stage, combined stage; RRT gives stage 3.

Source: KDIGO Clinical Practice Guideline for Acute Kidney Injury. Kidney Int Suppl 2012;2(1):1-138,
recommendations 2.1.1 and 2.1.2, read for the definition, the staging, the baseline and their ambiguities.
Baseline back-calculation: ADQI (Bellomo 2004), MDRD.

Default rule:
- creatinine stage of the latest creatinine at or before T. Absolute criterion: a rise of >= 26.5 umol/L over the
  lowest value in the previous 48 h (strictly earlier values, inclusive edge). Ratio to baseline: >= 1.5 stage 1,
  >= 2.0 stage 2, >= 3.0 stage 3. A value >= 353.6 umol/L gives stage 3 only when the absolute or the ratio
  criterion is also met (KDIGO text).
- baseline: the recorded premorbid value is the only baseline. When absent,
  the default remains the lowest so far in the stay. Alternatives (baseline_choice):
  lowest strictly earlier value in the 7 days before the index sample, first ICU value,
  back-calculated from an eGFR of 75 mL/min/1.73 m2 with MDRD-186
  (ADQI; mimic-code) and MDRD-175 (IDMS), no race term.
- urine-output stage over windows ending at the latest charted urine hour: < 0.5 mL/kg/h over 6 h
  (stage 1) and 12 h (stage 2), < 0.3 over 24 h or anuria over 12 h (stage 3), as volume / weight / documented
  hours, each row divided by the weight in force at its hour (the "d5" rule). A window needs >= 80% of its hours
  documented; "insufficient data" when no window qualifies. Alternatives: the full window
  documented as in mimic-code, and 50% documented (missing_data_rule); every documented hour below the threshold
  instead of the mean (definition_disagreement); measured weight, admission weight and
  predicted body weight (weight_choice).
- RRT (a CRRT or other RRT procedure) running at T gives stage 3. RRT started earlier in the stay and stopped by T
  is a definition_disagreement alternative giving 3.
- values are scored as charted; analytic uncertainty does not create alternative stages.
- the default baseline has no 7-day limit; the rolling 7-day minimum is an alternative.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

import pandas as pd

from synthicu import units
from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    Ctx,
    UrineGrid,
    eval_time,
    ge,
    iso,
    item_rows,
    lt,
    patient_info,
    procedure_running,
    urine_end,
    urine_rows,
    weights,
    window_summary,
)
from synthicu.record.view import StayView

ABS_RISE_UMOL = 26.5  # 0.3 mg/dL as printed by KDIGO (0.3 x 88.4 = 26.52)
STAGE3_UMOL = 353.6  # 4.0 mg/dL
BASELINE_RULES = ("premorbid", "lowest_in_stay", "first_icu", "backcalc_mdrd186", "backcalc_mdrd175", "lowest_prior_7d")
WEIGHT_RULES = ("d5", "measured", "admission", "pbw")
RRT_KEYS = ("crrt", "ihd", "rrt", "sled", "pd")
UO_CRITERIA = ((6, 0.5, 1, "lt"), (12, 0.5, 2, "lt"), (24, 0.3, 3, "lt"), (12, 0.0, 3, "anuria"))


def backcalc_baseline_umol(age: float | None, sex: str | None, constant: float = 186.0, egfr: float = 75.0) -> float | None:
    """Creatinine (umol/L) giving eGFR 75 with the 4-variable MDRD equation, no race term:
    SCr = [eGFR / (constant x age^-0.203 x 0.742 if female)]^(-1/1.154) mg/dL."""
    if age is None or sex not in ("male", "female") or age <= 0:
        return None
    k = constant * age**-0.203 * (0.742 if sex == "female" else 1.0)
    return units.creatinine_mgdl_to_umol((egfr / k) ** (-1.0 / 1.154))


@dataclass(frozen=True)
class CrValue:
    time: pd.Timestamp
    value: float
    row_id: str


def creatinine_series(ctx: Ctx, at: pd.Timestamp) -> list[CrValue]:
    df = item_rows(ctx, "creatinine", at)
    return [CrValue(pd.Timestamp(r.event_time), float(r.value_num), str(r.row_id)) for r in df.itertuples()]


def baselines(ctx: Ctx, series: list[CrValue]) -> dict[str, float | None]:
    """Every baseline (the default and each baseline_choice alternative) that can be computed from the view."""
    p = patient_info(ctx)
    adm = ctx.view.admit_time
    icu = [c for c in series if pd.isna(adm) or c.time >= adm] or series
    # The rolling minimum before the index sample, strictly earlier rows. No external code
    # or benchmark files are needed for this baseline_choice alternative.
    prior7 = [] if not series else [c.value for c in series if series[-1].time - pd.Timedelta(days=7) <= c.time < series[-1].time]
    return {
        "premorbid": p.premorbid_creatinine,
        "lowest_in_stay": min((c.value for c in series), default=None),
        "first_icu": icu[0].value if icu else None,
        "backcalc_mdrd186": backcalc_baseline_umol(p.age, p.sex, 186.0),
        "backcalc_mdrd175": backcalc_baseline_umol(p.age, p.sex, 175.0),
        "lowest_prior_7d": min(prior7, default=None),
    }


def default_baseline_rule(b: dict[str, float | None]) -> str | None:
    for rule in ("premorbid", "lowest_in_stay"):
        if b.get(rule) is not None:
            return rule
    return None


def creatinine_stage(value: float, low48: float | None, baseline: float | None) -> tuple[int, dict]:
    """KDIGO creatinine stage of one value given the lowest value in the previous 48 h and a baseline."""
    rise = None if low48 is None else value - low48
    ratio = None if not baseline else value / baseline
    abs_met = rise is not None and ge(rise, ABS_RISE_UMOL)
    stage = 1 if abs_met else 0
    if ratio is not None:
        stage = 3 if ge(ratio, 3.0) else max(stage, 2) if ge(ratio, 2.0) else max(stage, 1) if ge(ratio, 1.5) else stage
    if ge(value, STAGE3_UMOL) and (abs_met or (ratio is not None and ge(ratio, 1.5))):
        stage = 3
    return stage, {"rise_48h_umol": None if rise is None else round(rise, 1), "ratio_to_baseline": None if ratio is None else round(ratio, 3)}


def cr_stage_at(series: list[CrValue], at: pd.Timestamp, baseline: float | None, scale: float = 1.0) -> tuple[int | None, dict]:
    """Creatinine stage of the latest value at or before `at` (None when there is no creatinine)."""
    vals = [c for c in series if c.time <= at]
    if not vals:
        return None, {}
    idx = vals[-1]
    prior = [c.value for c in vals[:-1] if idx.time - pd.Timedelta(hours=48) <= c.time < idx.time]
    low48 = min(prior) if prior else None
    stage, d = creatinine_stage(idx.value * scale, low48, baseline)
    return stage, {"value": idx.value, "row_id": idx.row_id, "time": iso(idx.time), "lowest_prior_48h": low48, "baseline": None if baseline is None else round(baseline, 1), **d}


def uo_stage(
    ctx: Ctx, at: pd.Timestamp, w_at: Callable[[pd.Timestamp], float | None], min_coverage: float = 0.8, method: str = "mean"
) -> tuple[int | None, dict]:
    """Urine-output stage for windows ending at the urine anchor (`urine_end`). None (insufficient data) when no
    window has `min_coverage` of its hours documented and a known weight, except proven anuria needs no weight
    (anuria stages on volume alone). method "mean": volume /
    weight / documented hours below the threshold; "every_hour": every documented hour below it."""
    rows = urine_rows(ctx, at)
    end = urine_end(at, rows)
    grid = UrineGrid(rows, end, 24, w_at)
    stage, usable = 0, False
    windows: dict[str, Any] = {}
    for hours, thr, st, kind in UO_CRITERIA:
        win = grid.window(24, hours)
        key = f"anuria_{hours}h" if kind == "anuria" else f"{hours}h"
        info = window_summary(win)
        anuria_met = kind == "anuria" and win["volume_ml"] <= 1e-9
        if win["coverage"] < min_coverage - 1e-9 or win["documented_h"] <= 0 or (win["ml_kg_h"] is None and not anuria_met):
            info["status"] = "insufficient_data"
            windows[key] = info
            continue
        usable = True
        if kind == "anuria":
            met = anuria_met
        elif method == "every_hour":
            met = bool(win["hourly_ml_kg_h"]) and all(lt(r, thr) for r in win["hourly_ml_kg_h"])
        else:
            met = lt(win["ml_kg_h"], thr)
        info["met"] = bool(met)
        windows[key] = info
        if met:
            stage = max(stage, st)
    if not usable:
        return None, {"window_end": iso(end), "windows": windows, "status": "insufficient_data"}
    return stage, {"window_end": iso(end), "windows": windows, "status": "ok"}


def weight_fn(ctx: Ctx, at: pd.Timestamp, rule: str) -> Callable[[pd.Timestamp], float | None]:
    w = weights(ctx, at)
    return lambda t: w.choice(rule, t)


@dataclass
class KdigoEval:
    """Everything kdigo() computes at one time: the default value, the rules evaluated and the details."""

    value: int | None
    baseline_rule: str | None
    weight_rule: str
    cr: int | None
    cr_detail: dict
    uo: int | None
    uo_detail: dict
    baselines: dict[str, float | None]
    rrt_running: list[str]
    rrt_earlier: list[str]
    others: list[Alternative]
    margin: dict


def rrt_started_before(ctx: Ctx, t: pd.Timestamp) -> list[str]:
    """Row ids of RRT procedures started in this stay at or before t that are no longer running at t."""
    p = ctx.table("procedures")
    if p.empty:
        return []
    p = p[p["procedure_key"].isin(RRT_KEYS) & p["start_time"].notna() & (p["start_time"] <= t) & p["end_time"].notna() & (p["end_time"] <= t)]
    return sorted(str(r) for r in p["row_id"])


def evaluate(
    ctx: Ctx,
    at: Any,
    *,
    baseline_rule: str | None = None,
    baseline_alternatives: Iterable[str] = BASELINE_RULES,
    weight_rule: str = "d5",
    min_coverage: float = 0.8,
    margin_sd: float = 1.0,
) -> KdigoEval:
    """KDIGO at time `at` (not after the view's as_of) with one shared Ctx, so callers that evaluate many times
    (the tasks module's first-time scan) reuse its caches. kdigo() builds its Answer from this."""
    if baseline_rule is not None and baseline_rule not in BASELINE_RULES:
        raise ValueError(f"unknown baseline rule {baseline_rule!r}")
    if weight_rule not in WEIGHT_RULES:
        raise ValueError(f"unknown weight rule {weight_rule!r}")
    t = eval_time(ctx.view, at)
    series = creatinine_series(ctx, t)
    b = baselines(ctx, series)
    rule = "premorbid" if b.get("premorbid") is not None else baseline_rule or default_baseline_rule(b)
    base = None if rule is None else b.get(rule)
    cr, cr_detail = cr_stage_at(series, t, base)
    uo, uo_detail = uo_stage(ctx, t, weight_fn(ctx, t, weight_rule), min_coverage)
    rrt = procedure_running(ctx, RRT_KEYS, t)
    rrt_earlier = [] if rrt else rrt_started_before(ctx, t)

    def combine(c: int | None, u: int | None) -> int | None:
        if rrt:
            return 3
        if c is None and u is None:
            return None
        return max(c or 0, u or 0)

    value = combine(cr, uo)
    others: list[Alternative] = []
    for alt in (() if b.get("premorbid") is not None else baseline_alternatives):
        if alt != rule and b.get(alt) is not None:
            s, _ = cr_stage_at(series, t, b[alt])
            others.append(Alternative(f"baseline:{alt}", combine(s, uo), "baseline_choice"))
    w = weights(ctx, t)
    for wr in ("measured", "admission", "pbw"):
        if wr == weight_rule or (wr == "measured" and not w.measured) or (wr == "pbw" and w.pbw is None):
            continue
        s, _ = uo_stage(ctx, t, weight_fn(ctx, t, wr), min_coverage)
        others.append(Alternative(f"weight:{wr}", combine(cr, s), "weight_choice"))
    for label, cov in (("urine:require_full_window (mimic-code)", 1.0), ("urine:require_50pct_documented", 0.5)):
        if abs(cov - min_coverage) > 1e-9:
            s_cov, _ = uo_stage(ctx, t, weight_fn(ctx, t, weight_rule), min_coverage=cov)
            others.append(Alternative(label, combine(cr, s_cov), "missing_data_rule"))
    s_every, _ = uo_stage(ctx, t, weight_fn(ctx, t, weight_rule), min_coverage, method="every_hour")
    others.append(Alternative("urine:every_hour_below_threshold", combine(cr, s_every), "definition_disagreement"))
    if rrt_earlier:  # RRT initiated earlier in this stay
        others.append(Alternative("rrt_initiated_this_stay", 3, "definition_disagreement"))
    # Keep margin_sd as a compatible argument. This suite's house rule scores
    # recorded values directly, without analytic-CV perturbations.
    return KdigoEval(value, rule, weight_rule, cr, cr_detail, uo, uo_detail, b, rrt, rrt_earlier, others, {})


def kdigo_rules(ctx: Ctx, at: Any, margin_sd: float = 1.0) -> tuple[int | None, dict[str, tuple[int | None, str]]]:
    """Per-time KDIGO evaluator for the tasks module: kdigo(view, at=at) under the
    default rule and under each alternative rule it evaluates, as (value, {rule: (value, reason)}), with
    kdigo()'s rule labels (the same as components["alternative_rules"]). Pass one Ctx for many times."""
    e = evaluate(ctx, at, margin_sd=margin_sd)
    return e.value, {a.rule: (a.value, str(a.reason)) for a in e.others}


def kdigo(
    view: StayView,
    at: Any = None,
    *,
    baseline_rule: str | None = None,
    baseline_alternatives: Iterable[str] = BASELINE_RULES,
    weight_rule: str = "d5",
    min_coverage: float = 0.8,
    margin_sd: float = 1.0,
) -> Answer:
    """KDIGO stage (0 to 3) at T: the highest of the creatinine stage, the urine-output stage and RRT running at
    T. None when neither creatinine nor a usable urine window exists ("insufficient data"). RRT started earlier
    in the stay but stopped by T is a definition_disagreement alternative giving 3."""
    ctx = Ctx(view)
    e = evaluate(
        ctx, eval_time(view, at), baseline_rule=baseline_rule, baseline_alternatives=baseline_alternatives, weight_rule=weight_rule, min_coverage=min_coverage, margin_sd=margin_sd
    )
    t = eval_time(view, at)
    components = {
        "stage": e.value,
        # resolve() lists one alternative per distinct value; every rule evaluated is kept here.
        "alternative_rules": [{"rule": a.rule, "value": a.value, "reason": a.reason} for a in e.others],
        "creatinine_stage": e.cr,
        "creatinine": e.cr_detail,
        "baseline_rule": e.baseline_rule,
        "baselines": {k: None if v is None else round(v, 1) for k, v in e.baselines.items()},
        "urine_output_stage": "insufficient_data" if e.uo is None else e.uo,
        "urine_output": e.uo_detail,
        "weight_rule": e.weight_rule,
        "rrt_row_ids": e.rrt_running,
        "rrt_earlier_row_ids": e.rrt_earlier,
    }
    return resolve(
        "kdigo",
        t,
        Alternative(f"kdigo2012:baseline_{e.baseline_rule}:weight_{e.weight_rule}", e.value),
        e.others,
        components=components,
        margin=e.margin,
        note="KDIGO 2012 stage at T." + (" Insufficient data." if e.value is None else ""),
        premorbid_recorded=e.baselines.get("premorbid") is not None,
    )
