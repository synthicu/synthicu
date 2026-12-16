"""SOFA (Vincent 1996) at T: worst values in (T - 24 h, T], per-organ components with boundary alternatives.

Source: Vincent JL, Moreno R, Takala J, et al. Intensive Care Med 1996;22:707-710, doi:10.1007/BF01709751,
read for its criteria, the UK SI table and its ambiguities.

Default rule and alternatives:
- respiration: P/F (mmHg) from each arterial gas with the FiO2 charted nearest before it within 1 h. "Respiratory
  support" is invasive ventilation, NIV (including BiPAP) or continuous CPAP running at the gas time;
  HFNC and other oxygen do not count (this suite's convention). A gas whose PaO2 is implausibly low for the charted SpO2: alternative excludes it
  (judgement_input). Values count as charted, without threshold-margin alternatives.
- coagulation: lowest charted platelets.
- liver: highest bilirubin scored from the commonly used SI table; alternative: exact conversion (factor 17.1) with
  the lower-bound-inclusive mg/dL cut-offs (definition_disagreement).
- cardiovascular: lowest MAP and the highest dose of each adrenergic agent, counted once the agent has run for at
  least 1 h ("adrenergic agents administered for at least 1 h"); per-kg doses by the "d5" weight rule. Alternatives:
  measured weight, the rate as charted (weight_choice); no minimum duration as in mimic-code; unlisted agents
  (vasopressin, metaraminol, phenylephrine, angiotensin II) counted as noradrenaline equivalents
  (definition_disagreement; the literal reading gives them no points: flag cv_unlisted_agent); isolated low
  arterial MAP excluded (judgement_input). An agent whose dose cannot be expressed per kg (unknown rate unit, or
  an absolute rate with no weight) scores its lowest band; alternative: not computable (missing_data_rule
  when a known dose would score higher).
- CNS: lowest GCS; an observation under a hypnotic infusion or with verbal "T" scores the last assessable GCS
  before it (normal if none). Alternatives: assume normal; the observed GCS with verbal "T" as 1 (judgement_input).
  Tracheostomy: a verbal
  "T" observation with a tracheostomy in, the patient charted awake (RASS -1 or above in the hour before) and
  drug-unconfounded (no sedative infusion in the 4 hours before), and its eye and motor known, scores its eye and motor
  with the verbal that Meredith 1998 predicts from them (V = -0.3756 + 0.5713 M + 0.4233 E; the rounding and the 1 to
  5 limit are our policy), flagged judgement_input ("verbal predicted"); the alternatives are the last assessable GCS as
  before and ICNARC's clinical verbal estimate (5 at E4 M6, 1 with a motor of 3 or less, else 3). An estimate. An
  endotracheal tube is unchanged.
- renal: highest creatinine (SI table; exact alternative) and the urine criterion only when the 24 h urine window
  is fully documented; alternative: pro-rate when at least 80% is documented (missing_data_rule). RRT is not in
  the 1996 table; alternative: RRT running scores 4 (definition_disagreement). No creatinine in the window while
  urine keeps the component scored: creatinine taken as normal; alternative: carried forward from
  (T - 48 h, T - 24 h] (missing_data_rule).
- missing component: scored normal and flagged missing_data_rule; alternative carries the component
  forward from (T - 48 h, T - 24 h].
- SOFA and SOFA-2 are separate named scores: the SOFA total carries only
  its own ambiguities. include_sofa2_alternative=True adds the SOFA-2 total as a definition_disagreement
  alternative, for a prompt that does not name a version.
"""

from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from synthicu import units
from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    DAY,
    HOUR,
    HYPNOTICS,
    SUPPORT_INVASIVE,
    Component,
    Ctx,
    GcsObs,
    MinuteGrid,
    UrineGrid,
    combine_components,
    counted_dose,
    eval_time,
    evaluate_component,
    gcs_observations,
    ge,
    gt,
    infusion_segments,
    iso,
    lt,
    map_isolated_drops,
    pf_pairs,
    procedure_active,
    respiratory_support,
    sedated_at,
    urine_end,
    urine_rows,
    weights,
    window_summary,
    worst_sf,
    _procedures,
    worst_value,
)
from synthicu.answers.vasoactive import NE_FACTORS_GORADIA, dose_arrays, is_vasoactive, running_vasoactives
from synthicu.record.view import StayView

SOFA_RESPIRATORY_SUPPORT = SUPPORT_INVASIVE | frozenset({"niv", "cpap"})
SUPPORT_RULES = {"invasive": SUPPORT_INVASIVE, "positive_pressure": SOFA_RESPIRATORY_SUPPORT}
UNLISTED_SOFA1 = ("vasopressin", "metaraminol", "phenylephrine", "angiotensin_ii")
UNIT_TABLES = ("si", "exact")
RRT_KEYS = ("crrt", "ihd", "rrt", "sled", "pd")
COMPONENTS = ("respiration", "coagulation", "liver", "cardiovascular", "cns", "renal")
DOSE_BANDED_SOFA1 = ("noradrenaline", "adrenaline", "dopamine", "dobutamine")  # agents of the 1996 table
DOSE_PRESENT = 1e-12  # stands for "running, dose not known": above 0 and below every band edge


# ---------------------------------------------------------------------------
# Band functions (Vincent 1996, with the UK SI table)
# ---------------------------------------------------------------------------


def resp_points(pf_mmhg: float, supported: bool) -> int:
    """>=400: 0; <400: 1; <300: 2; <200 with respiratory support: 3; <100 with support: 4 (mmHg)."""
    if supported and lt(pf_mmhg, 100):
        return 4
    if supported and lt(pf_mmhg, 200):
        return 3
    if lt(pf_mmhg, 300):
        return 2
    if lt(pf_mmhg, 400):
        return 1
    return 0


def resp_points_kpa(pf_kpa: float, supported: bool) -> int:
    """UK kPa table: >=53.3: 0; <53.3: 1; <40.0: 2; <26.7 with support: 3; <13.3 with
    support: 4. Near 26.7 kPa it disagrees with the mmHg table (26.67 kPa = 200.02 mmHg)."""
    if supported and lt(pf_kpa, 13.3):
        return 4
    if supported and lt(pf_kpa, 26.7):
        return 3
    if lt(pf_kpa, 40.0):
        return 2
    if lt(pf_kpa, 53.3):
        return 1
    return 0


def platelet_points(plt: float) -> int:
    """>=150: 0; <150: 1; <100: 2; <50: 3; <20: 4 (x10^9/L, strict bands)."""
    return 4 if lt(plt, 20) else 3 if lt(plt, 50) else 2 if lt(plt, 100) else 1 if lt(plt, 150) else 0


def bilirubin_points(umol: float, table: str = "si") -> int:
    """SI table: <20: 0; 20-32: 1; 33-101: 2; 102-204: 3; >204: 4 umol/L.
    Exact: umol/L / 17.1 to mg/dL with cut-offs >=1.2, >=2.0, >=6.0, >=12.0 (mimic-code closes the gaps)."""
    if table == "exact":
        mg = units.bilirubin_umol_to_mgdl(umol)
        return 4 if ge(mg, 12.0) else 3 if ge(mg, 6.0) else 2 if ge(mg, 2.0) else 1 if ge(mg, 1.2) else 0
    if table != "si":
        raise ValueError(f"unknown unit table {table!r}")
    return 4 if gt(umol, 204) else 3 if ge(umol, 102) else 2 if ge(umol, 33) else 1 if ge(umol, 20) else 0


def creatinine_points(umol: float, table: str = "si") -> int:
    """SI table: <110: 0; 110-170: 1; 171-299: 2; 300-440: 3; >440: 4 umol/L.
    Exact: umol/L / 88.4 to mg/dL with cut-offs >=1.2, >=2.0, >=3.5, >=5.0."""
    if table == "exact":
        mg = units.creatinine_umol_to_mgdl(umol)
        return 4 if ge(mg, 5.0) else 3 if ge(mg, 3.5) else 2 if ge(mg, 2.0) else 1 if ge(mg, 1.2) else 0
    if table != "si":
        raise ValueError(f"unknown unit table {table!r}")
    return 4 if gt(umol, 440) else 3 if ge(umol, 300) else 2 if ge(umol, 171) else 1 if ge(umol, 110) else 0


def urine_points(ml_per_day: float) -> int:
    """<500 mL/day: 3; <200 mL/day: 4."""
    return 4 if lt(ml_per_day, 200) else 3 if lt(ml_per_day, 500) else 0


def gcs_points(gcs: float) -> int:
    """15: 0; 13-14: 1; 10-12: 2; 6-9: 3; <6: 4."""
    g = round(gcs)
    return 0 if g >= 15 else 1 if g >= 13 else 2 if g >= 10 else 3 if g >= 6 else 4


def cv_points(levels: dict[str, float], map_min_value: float | None) -> int:
    """MAP <70: 1; dopamine <=5 or dobutamine (any dose): 2; dopamine >5 or adrenaline <=0.1 or noradrenaline
    <=0.1: 3; dopamine >15 or adrenaline >0.1 or noradrenaline >0.1: 4 (ug/kg/min). Highest band applies."""
    dop = levels.get("dopamine", 0.0)
    dob = levels.get("dobutamine", 0.0)
    adr = levels.get("adrenaline", 0.0)
    nor = levels.get("noradrenaline", 0.0)
    s = 1 if map_min_value is not None and lt(map_min_value, 70) else 0
    if dob > 0 or dop > 0:
        s = max(s, 2)
    if gt(dop, 5) or adr > 0 or nor > 0:
        s = max(s, 3)
    if gt(dop, 15) or gt(adr, 0.1) or gt(nor, 0.1):
        s = max(s, 4)
    return s


# ---------------------------------------------------------------------------
# Readers shared with SOFA-2
# ---------------------------------------------------------------------------


class CnsObs:
    """A GCS observation with its sedation state and the last assessable observation before it."""

    __slots__ = ("obs", "sedated", "unassessable", "pre")

    def __init__(self, obs: GcsObs, sedated: bool, unassessable: bool, pre: GcsObs | None):
        self.obs, self.sedated, self.unassessable, self.pre = obs, sedated, unassessable, pre


def cns_observations(ctx: Ctx, at: pd.Timestamp) -> list[CnsObs]:
    """GCS observations up to `at`. An observation is unassessable when a hypnotic infusion is running or the
    verbal score is "T"."""

    def build() -> list[CnsObs]:
        segs = infusion_segments(ctx, at, HYPNOTICS)
        out, last = [], None
        for o in gcs_observations(ctx, at):
            sed = sedated_at(segs, o.time)
            un = sed or o.intubated
            out.append(CnsObs(o, sed, un, last))
            if not un and o.total is not None:
                last = o
        return out

    return ctx.memo(("cns", at), build)


def map_min(ctx: Ctx, ws: pd.Timestamp, at: pd.Timestamp, exclude_drops: bool = False) -> tuple[float, str, pd.Timestamp] | None:
    """Lowest invasive or non-invasive MAP in (ws, at] (comment-flagged artefacts already removed; isolated
    arterial drops removed when exclude_drops)."""
    best = None
    for key in ("map_art", "map_nibp"):
        a = ctx.arrays(key)
        lo, hi = a.span(at, ws)
        drops = map_isolated_drops(ctx, key, at) if exclude_drops and key == "map_art" else set()
        for i in range(lo, hi):
            if a.rid[i] in drops:
                continue
            if best is None or a.v[i] < best[0]:
                best = (float(a.v[i]), a.rid[i], pd.Timestamp(int(a.t[i])))
    return best


def rrt_rows(ctx: Ctx, ws: pd.Timestamp, at: pd.Timestamp) -> list[str]:
    return procedure_active(ctx, RRT_KEYS, ws, at)


def vaso_levels(
    ctx: Ctx, ws: pd.Timestamp, at: pd.Timestamp, weight_rule: str, hold: int, convert_salts: bool = True
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], int]:
    """Counted per-minute dose arrays over a grid starting 1 h before ws (so an agent started before the window
    can already count at its start), the counted minutes of each agent whose dose cannot be expressed per kg (an
    absolute rate with no weight, or an unknown rate unit), and the index of ws. A minute counts
    when the agent's run meets the duration rule, whether or not its dose is known."""
    grid = MinuteGrid(ws - HOUR, at)
    raw = dose_arrays(ctx, grid, at, weight_rule, convert_salts)
    counted: dict[str, np.ndarray] = {}
    unknown: dict[str, np.ndarray] = {}
    for k, v in raw.items():
        nan = np.isnan(v)
        run = counted_dose(np.where(nan | (v > 0), 1.0, 0.0), hold) > 0
        counted[k] = np.where(run & ~nan, v, 0.0)
        unknown[k] = run & nan
    return counted, unknown, grid.index(ws)


def unknown_in_window(unknown: dict[str, np.ndarray], i0: int) -> set[str]:
    """Agents with a counted minute in the window whose dose cannot be expressed per kg."""
    return {d for d, m in unknown.items() if bool(m[i0:].any())}


def flag_unconvertible_dose(comp: Component) -> Component:
    """An agent whose dose cannot be expressed per kg scores its lowest band. When a known dose
    could score higher, the component is a missing_data_rule boundary item with a "not computable" alternative."""
    if comp.detail.get("dose_unconvertible_changes_score"):
        comp.extra.add("missing_data_rule")
        comp.alts.append(Alternative("dose_unconvertible:not_computable", None, "missing_data_rule"))
    return comp


def window_max(arr: np.ndarray | None, i0: int) -> float:
    if arr is None or len(arr) <= i0:
        return 0.0
    return float(arr[i0:].max())


# ---------------------------------------------------------------------------
# Component cores: core(ws, at, **params) -> (points or None, detail)
# ---------------------------------------------------------------------------


def resp_core(ctx: Ctx, support: str) -> Callable[..., tuple[int | None, dict]]:
    def core(
        ws: pd.Timestamp,
        at: pd.Timestamp,
        pao2_scale: float = 1.0,
        support: str = support,
        exclude_implausible: bool = False,
        pf_table: str = "mmhg",
        sf_when_no_pf: bool = False,
    ):
        pairs = pf_pairs(ctx, at, ws)
        flagged = [p for p in pairs if p.implausible is not None]
        if exclude_implausible:
            pairs = [p for p in pairs if p.implausible is None]
        if not pairs:
            if sf_when_no_pf:  # S/F with the SOFA-2 bands and gate (SOFA-2 footnote d)
                r = worst_sf(ctx, ws, at, SUPPORT_RULES[support])
                if r is not None:
                    return r[0], {**r[1], "bands": "sofa2_sf", "support_rule": support}
            return None, {}
        devices = SUPPORT_RULES[support]
        best = None
        for p in pairs:
            pf = p.pf_mmhg * pao2_scale
            sup = p.device in devices
            pts = resp_points_kpa(pf / units.MMHG_PER_KPA, sup) if pf_table == "kpa" else resp_points(pf, sup)
            if best is None or pts > best[0] or (pts == best[0] and pf < best[1]):
                best = (pts, pf, p)
        pts, _, p = best
        detail: dict[str, Any] = {
            "value": round(p.pf_mmhg, 1),
            "unit": "mmHg",
            "value_kpa": round(p.pf_mmhg / units.MMHG_PER_KPA, 2),
            "worst_gas": p.summary(),
            "n_gases": len(pairs),
            "support_rule": support,
        }
        if flagged:
            detail["implausible_gases"] = [{"gas_specimen_id": f.gas.specimen_id, **(f.implausible or {})} for f in flagged]
        return pts, detail

    return core


def coag_core(ctx: Ctx, points: Callable[[float], int] = platelet_points) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, plt_scale: float = 1.0):
        w = worst_value(ctx, "platelets", ws, at, highest=False)
        if w is None:
            return None, {}
        return points(w[0] * plt_scale), {"value": w[0], "unit": "10^9/L", "row_id": w[1], "time": iso(w[2])}

    return core


def liver_core(ctx: Ctx, table: str, points: Callable[[float, str], int] = bilirubin_points) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, bili_scale: float = 1.0, table: str = table):
        w = worst_value(ctx, "bilirubin", ws, at, highest=True)
        if w is None:
            return None, {}
        return points(w[0] * bili_scale, table), {"value": w[0], "unit": "umol/L", "row_id": w[1], "time": iso(w[2]), "unit_table": table}

    return core


def cv_core(ctx: Ctx) -> Callable[..., tuple[int | None, dict]]:
    def core(
        ws: pd.Timestamp,
        at: pd.Timestamp,
        weight_rule: str = "d5",
        duration: str = "agent_1h",
        unlisted: str = "ignore",
        exclude_map_drops: bool = False,
    ):
        counted, unknown, i0 = vaso_levels(ctx, ws, at, weight_rule, 60 if duration == "agent_1h" else 1)
        zero = np.zeros(max(len(next(iter(counted.values()))) if counted else 0, 0))
        nor = counted.get("noradrenaline", zero)
        unk = unknown_in_window(unknown, i0)
        unlisted_running = sorted(d for d in UNLISTED_SOFA1 if window_max(counted.get(d), i0) > 0 or d in unk)
        banded = unk & set(DOSE_BANDED_SOFA1)
        if unlisted == "as_ne" and unlisted_running:
            nor = nor + sum(NE_FACTORS_GORADIA[d] * counted[d] for d in unlisted_running)
            if unk & set(unlisted_running):
                banded = banded | {"noradrenaline"}
        levels = {
            "noradrenaline": window_max(nor, i0),
            "adrenaline": window_max(counted.get("adrenaline"), i0),
            "dopamine": window_max(counted.get("dopamine"), i0),
            "dobutamine": window_max(counted.get("dobutamine"), i0),
        }
        mp = map_min(ctx, ws, at, exclude_map_drops)
        any_drug = any(window_max(a, i0) > 0 for a in counted.values()) or bool(unk)
        if mp is None and not any_drug:
            return None, {}
        if mp is None and not banded and not any(window_max(a, i0) > 0 for a in counted.values()):
            # Only an infusion whose dose cannot be scored (an unlisted agent with no convertible rate) and no MAP:
            # support, not data, so the component is missing and supported. The
            # unlisted-agent alternatives (as noradrenaline equivalents) still score it from its lowest band.
            return None, {"dose_unconvertible": sorted(unk), "cv_unlisted_agent": unlisted_running}
        map_value = None if mp is None else mp[0]
        # An agent that runs with a dose that cannot be expressed per kg scores its lowest band
        # (the floor). The ceiling is the score if that dose were in the highest band.
        score = cv_points({**levels, **{d: max(levels[d], DOSE_PRESENT) for d in banded}}, map_value)
        ceiling = cv_points({**levels, **{d: math.inf for d in banded}}, map_value)
        detail: dict[str, Any] = {
            "value": map_value,
            "map_min": map_value,
            "map_row_id": None if mp is None else mp[1],
            "doses_ug_kg_min": {k: round(v, 4) for k, v in levels.items() if v > 0},
            "duration_rule": duration,
            "weight_rule": weight_rule,
        }
        if unlisted_running:
            detail["cv_unlisted_agent"] = unlisted_running
        if unk:
            detail["dose_unconvertible"] = sorted(unk)
        if ceiling > score:
            detail["dose_unconvertible_changes_score"] = True
        return score, detail

    return core


def vasoactive_support(ctx: Ctx, ws: pd.Timestamp, at: pd.Timestamp) -> dict | None:
    """Evidence that the circulation is supported in (ws, at]: any vasoactive infusion
    with a positive rate running at some time in the window, whatever its duration or units."""
    segs = [x for x in infusion_segments(ctx, at) if is_vasoactive(x.drug) and (x.end is None or x.end > ws)]
    # Rate is constant between starts and ends. Resolve zero overrides before asking whether any part of the
    # window was supported, including a positive rate that begins exactly at T.
    cuts = {ws, at} | {x.start for x in segs if ws < x.start <= at} | {x.end for x in segs if x.end is not None and ws < x.end <= at}
    live = {s.row_id: s for t in cuts for s in running_vasoactives(ctx, t).values()}
    if not live:
        return None
    return {"agents": sorted({x.drug for x in live.values()}), "row_ids": sorted(live)}


# Meredith W, Rutledge R, Fakhry SM, Emery S, Kromhout-Schiro S. The conundrum of the Glasgow Coma Scale in
# intubated patients: a linear regression prediction of the Glasgow verbal score from the Glasgow eye and motor scores.
# J Trauma 1998;44(5):839-45. Verbal = -0.3756 + 0.5713 x motor + 0.4233 x eye.
MEREDITH = (-0.3756, 0.5713, 0.4233)


def meredith_verbal(eye: int, motor: int) -> int:
    """The verbal score Meredith 1998 predicts from the eye and motor scores, rounded and kept to 1 to 5."""
    a, b, c = MEREDITH
    return int(min(5, max(1, round(a + b * motor + c * eye))))


def icnarc_verbal(eye: int, motor: int) -> int:
    """ICNARC's clinical estimate of the verbal score with a tube (CMP v4: 5 oriented, 3 questionable, 1 unresponsive),
    read from eye and motor: 5 at E4 M6, 1 with a motor of 3 or less, else 3."""
    if motor <= 3:
        return 1
    return 5 if eye == 4 and motor == 6 else 3


# As ICNARC's CMP requires, the verbal is predicted only for a
# patient charted awake and drug-unconfounded: a RASS of AWAKE_RASS or above in the hour before, and no sedative
# infusion in the SEDATIVE_FREE_H hours before. Estimates.
AWAKE_RASS, AWAKE_RASS_WITHIN, SEDATIVE_FREE_H = -1, HOUR, 4


def awake_and_unsedated(ctx: Ctx, t: pd.Timestamp, at: pd.Timestamp) -> bool:
    """A RASS of -1 or above charted in the hour before `t` (the latest one), and no hypnotic infusion with a
    positive rate at any time in the 4 hours before it."""
    a = ctx.arrays("rass")
    lo, hi = a.span(t, t - AWAKE_RASS_WITHIN)
    if hi <= lo or a.v[hi - 1] < AWAKE_RASS:
        return False
    since = t - pd.Timedelta(hours=SEDATIVE_FREE_H)
    return not any(s.drug in HYPNOTICS and s.rate > 0 and s.start <= t and (s.end is None or s.end > since)
                   for s in infusion_segments(ctx, at, HYPNOTICS))


def tracheostomy_in(ctx: Ctx, t: pd.Timestamp) -> bool:
    """A tracheostomy row started by `t` with no removal (decannulation) after it and by `t`."""
    starts = [s for _, key, s, _ in _procedures(ctx) if key == "tracheostomy" and s <= t.value]
    if not starts:
        return False
    last = max(starts)
    return not any(key == "decannulation" and last < s <= t.value for _, key, s, _ in _procedures(ctx))


def cns_core(ctx: Ctx) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, sedation_rule: str = "pre_sedation", trach_rule: str = "predicted"):
        if trach_rule not in ("predicted", "icnarc", "last_assessable"):
            raise ValueError(f"unknown tracheostomy rule {trach_rule!r}")
        rows = [c for c in cns_observations(ctx, at) if c.obs.time > ws]
        best, predicted_any = None, False
        for c in rows:
            eye = None if c.obs.total is None or c.obs.motor is None else c.obs.total - 1 - c.obs.motor
            if (trach_rule in ("predicted", "icnarc") and c.unassessable and not c.sedated and c.obs.intubated and eye is not None
                    and 1 <= eye <= 4 and 1 <= c.obs.motor <= 6 and tracheostomy_in(ctx, c.obs.time)
                    and awake_and_unsedated(ctx, c.obs.time, at)):
                # Awake and drug-unconfounded with a tracheostomy, the verbal predicted from eye and motor
                if trach_rule == "predicted":
                    g, src = eye + c.obs.motor + meredith_verbal(eye, c.obs.motor), "verbal_predicted"
                else:
                    g, src = eye + c.obs.motor + icnarc_verbal(eye, c.obs.motor), "verbal_estimated_icnarc"
                predicted_any = True
            elif not c.unassessable:
                if c.obs.total is None:
                    continue
                g, src = c.obs.total, "observed"
            elif sedation_rule == "pre_sedation":
                g, src = (c.pre.total, "last_assessable_before") if c.pre is not None else (15, "assumed_normal_no_prior")
            elif sedation_rule == "normal":
                g, src = 15, "assumed_normal"
            elif sedation_rule == "observed":
                g, src = (c.obs.total, "observed_verbal_T_as_1") if c.obs.total is not None else (15, "assumed_normal_no_total")
            else:
                raise ValueError(f"unknown sedation rule {sedation_rule!r}")
            pts = gcs_points(g)
            if best is None or pts > best[0]:
                best = (pts, g, src, c)
        if best is None:
            return None, {}
        pts, g, src, c = best
        return pts, {
            "value": g,
            "gcs_source": src,
            "time": iso(c.obs.time),
            "sedated": c.sedated,
            "intubated": c.obs.intubated,
            "n_observations": len(rows),
            "any_unassessable": any(r.unassessable for r in rows),
            **({"verbal_predicted": True, "flag": "verbal predicted"} if predicted_any else {}),
        }

    return core


def renal_core(ctx: Ctx, table: str) -> Callable[..., tuple[int | None, dict]]:
    def core(
        ws: pd.Timestamp,
        at: pd.Timestamp,
        creat_scale: float = 1.0,
        table: str = table,
        uo_rule: str = "full_24h",
        rrt_rule: str = "ignore",
        creat_missing: str = "normal",
    ):
        if creat_missing not in ("normal", "carry_forward"):
            raise ValueError(f"unknown creatinine missing rule {creat_missing!r}")
        cr = worst_value(ctx, "creatinine", ws, at, highest=True)
        rows = urine_rows(ctx, at)
        w = weights(ctx, at)
        grid = UrineGrid(rows, urine_end(at, rows), 24, w.d5)
        win = grid.window(24, 24)
        uo_ml_day = None
        if uo_rule == "full_24h" and win["documented_h"] >= 24 - 1e-6:
            uo_ml_day = win["volume_ml"]
        elif uo_rule == "prorate_80" and win["coverage"] >= 0.8 - 1e-9 and win["documented_h"] > 0:
            uo_ml_day = win["volume_ml"] * 24.0 / win["documented_h"]
        rrt = rrt_rows(ctx, ws, at) if rrt_rule == "scores_4" else []
        if cr is None and uo_ml_day is None and not rrt:
            return None, {"urine_24h": window_summary(win)}
        # The component is scored from urine (or RRT) but no creatinine lies in the window. The
        # default takes the creatinine as normal; the alternative carries it forward from (ws - 24 h, ws].
        carried = worst_value(ctx, "creatinine", ws - DAY, ws, highest=True) if cr is None else None
        used = carried if creat_missing == "carry_forward" and cr is None else cr
        pts_cr = creatinine_points(used[0] * creat_scale, table) if used is not None else 0
        pts_uo = urine_points(uo_ml_day) if uo_ml_day is not None else 0
        detail: dict[str, Any] = {
            "value": None if cr is None else cr[0],
            "creatinine": None if cr is None else {"value": cr[0], "unit": "umol/L", "row_id": cr[1], "time": iso(cr[2]), "points": pts_cr},
            "urine_24h": {**window_summary(win), "used": uo_ml_day is not None, "ml_per_day": None if uo_ml_day is None else round(uo_ml_day, 1), "points": pts_uo},
            "unit_table": table,
            "uo_rule": uo_rule,
        }
        if cr is None:
            detail["creatinine_missing"] = True
            if carried is not None:
                detail["creatinine_carry_forward"] = {"value": carried[0], "unit": "umol/L", "row_id": carried[1], "time": iso(carried[2])}
        if rrt:
            detail["rrt_row_ids"] = rrt
        return max(pts_cr, pts_uo, 4 if rrt else 0), detail

    return core


# ---------------------------------------------------------------------------
# The answer
# ---------------------------------------------------------------------------


def sofa_components(
    ctx: Ctx, t: pd.Timestamp, *, unit_table: str = "si", support: str = "positive_pressure", margin_sd: float = 1.0, with_alternatives: bool = True
) -> dict[str, Component]:
    ws = t - DAY
    other_table = "exact" if unit_table == "si" else "si"
    alt = with_alternatives
    return {
        "respiration": evaluate_component(
            "respiration",
            resp_core(ctx, support),
            ws,
            t,
            [
                ("pf_table:kpa", {"pf_table": "kpa"}, "definition_disagreement"),
                ("exclude_implausible_gas", {"exclude_implausible": True}, "judgement_input"),
            ],
            [("gas_pao2", "pao2_scale")],
            margin_sd,
            alt,
            support=lambda a, b: respiratory_support(ctx, a, b),
            support_alt_specs=[("missing_but_supported:sf_ratio_sofa2_bands", {"sf_when_no_pf": True}, "missing_data_rule")],
        ),
        "coagulation": evaluate_component("coagulation", coag_core(ctx), ws, t, [], [("platelets", "plt_scale")], margin_sd, alt),
        "liver": evaluate_component(
            "liver",
            liver_core(ctx, unit_table),
            ws,
            t,
            [(f"unit_table:{other_table}", {"table": other_table}, "definition_disagreement")],
            [("bilirubin", "bili_scale")],
            margin_sd,
            alt,
        ),
        "cardiovascular": flag_unconvertible_dose(
            evaluate_component(
                "cardiovascular",
                cv_core(ctx),
                ws,
                t,
                [
                    ("weight:measured", {"weight_rule": "measured"}, "weight_choice"),
                    ("weight:as_charted", {"weight_rule": "as_charted"}, "weight_choice"),
                    ("no_minimum_duration (mimic-code)", {"duration": "any"}, "definition_disagreement"),
                    ("unlisted_agents_as_noradrenaline_equivalent", {"unlisted": "as_ne"}, "definition_disagreement"),
                    # The two readings above together. In the first hour of a run of an unlisted agent
                    # (metaraminol before the central line is in) neither reading alone scores the agent, so the
                    # component looked codified. A reader who counts the agent from its start scores it.
                    ("unlisted_agents_as_noradrenaline_equivalent, no_minimum_duration", {"unlisted": "as_ne", "duration": "any"},
                     "definition_disagreement"),
                    ("exclude_isolated_low_map", {"exclude_map_drops": True}, "judgement_input"),
                ],
                with_alternatives=alt,
                support=lambda a, b: vasoactive_support(ctx, a, b),
            )
        ),
        "cns": _flag_predicted_verbal(evaluate_component(
            "cns",
            cns_core(ctx),
            ws,
            t,
            [
                ("sedation:assume_normal", {"sedation_rule": "normal"}, "judgement_input"),
                ("sedation:observed_gcs", {"sedation_rule": "observed"}, "judgement_input"),
                ("tracheostomy:last_assessable_before", {"trach_rule": "last_assessable"}, "judgement_input"),
                ("tracheostomy:icnarc_clinical_verbal", {"trach_rule": "icnarc"}, "judgement_input"),
            ],
            with_alternatives=alt,
        )),
        "renal": evaluate_component(
            "renal",
            renal_core(ctx, unit_table),
            ws,
            t,
            [
                (f"unit_table:{other_table}", {"table": other_table}, "definition_disagreement"),
                ("urine:prorate_if_80pct_documented", {"uo_rule": "prorate_80"}, "missing_data_rule"),
                ("rrt_scores_4", {"rrt_rule": "scores_4"}, "definition_disagreement"),
                ("creatinine:carry_forward_T-48h_to_T-24h", {"creat_missing": "carry_forward"}, "missing_data_rule"),
            ],
            [("creatinine", "creat_scale")],
            margin_sd,
            alt,
        ),
    }


def _flag_predicted_verbal(comp: Component) -> Component:
    """A component scored on a predicted verbal is a judgement_input boundary item, whatever its alternatives give."""
    if comp.detail.get("verbal_predicted"):
        comp.extra.add("judgement_input")
    return comp


def sofa_total(ctx: Ctx, t: pd.Timestamp, *, unit_table: str = "si", support: str = "positive_pressure") -> int:
    """SOFA total under the default rule only (used as the alternative in sofa2)."""
    return sum(c.score for c in sofa_components(ctx, t, unit_table=unit_table, support=support, margin_sd=0.0, with_alternatives=False).values())


def component_answer(name: str, t: pd.Timestamp, comp: Component, default_rule: str, note: str = "") -> Answer:
    """An Answer for one organ component (its own alternatives and flags)."""
    others = [Alternative(a.rule, None if a.value is None else int(a.value), a.reason) for a in comp.alts]
    return resolve(
        name,
        t,
        Alternative(default_rule, comp.score),
        others,
        components={comp.name: comp.as_dict()},
        margin={comp.name: comp.margin} if comp.margin else {},
        extra_reasons=sorted(comp.extra),
        note=note,
    )


def sofa(
    view: StayView,
    at: Any = None,
    *,
    unit_table: str = "si",
    support: str = "positive_pressure",
    component: str | None = None,
    include_sofa2_alternative: bool = False,
    margin_sd: float = 1.0,
) -> Answer:
    """SOFA (1996) total at T over (T - 24 h, T], or one organ component when `component` is given.

    Options: unit_table "si" (default) or "exact"; support "positive_pressure" (default, excluding HFNC)
    or the explicit legacy "invasive" setting;
    include_sofa2_alternative adds the SOFA-2 total as a definition_disagreement alternative, for a prompt that
    does not name a version (off by default). The margin_sd argument remains accepted for
    compatibility but does not perturb charted values or add boundary alternatives.
    """
    if unit_table not in UNIT_TABLES:
        raise ValueError(f"unit_table must be one of {UNIT_TABLES}")
    if support not in SUPPORT_RULES:
        raise ValueError(f"support must be one of {tuple(SUPPORT_RULES)}")
    if component is not None and component not in COMPONENTS:
        raise ValueError(f"component must be one of {COMPONENTS}")
    t = eval_time(view, at)
    ctx = Ctx(view)
    rule = f"sofa1996:{unit_table}_table:{support}_support"
    comps = sofa_components(ctx, t, unit_table=unit_table, support=support, margin_sd=margin_sd)
    if component is not None:
        return component_answer(f"sofa:{component}", t, comps[component], rule, note=f"SOFA (1996) {component} component, worst value in (T - 24 h, T].")
    extra: list[Alternative] = []
    extra_components: dict[str, Any] = {"window": {"start": iso(t - DAY), "end": iso(t)}, "unit_table": unit_table, "support_rule": support}
    if include_sofa2_alternative:
        from synthicu.answers.sofa2 import sofa2_total

        s2 = sofa2_total(ctx, t, unit_table=unit_table)
        extra.append(Alternative("sofa2_2025", s2, "definition_disagreement"))
        extra_components["sofa2_total"] = s2
    return combine_components("sofa", t, comps, rule, extra, extra_components, note="SOFA (Vincent 1996), worst values in (T - 24 h, T].")
