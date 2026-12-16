"""SOFA-2 (Ranzani et al., JAMA 2025) at T: worst values in (T - 24 h, T], per-organ components.

Source: Ranzani OT, Singer M, Salluh JIF, et al. Development and Validation of the Sequential Organ Failure
Assessment (SOFA)-2 Score. JAMA 2025;334(23):2090-2103, doi:10.1001/jama.2025.20516, read for
its Table 2 and footnotes a to o.

Default rule and alternatives:
- window: worst value in (T - 24 h, T]. The paper scores the worst value of 24 h (checked against the paper); the
  rolling rather than calendar window is the project's choice.
- brain: GCS 15 / 13-14 / 9-12 / 6-8 / 3-5; drugs for delirium give at least 1. Under a hypnotic
  infusion: the last recorded GCS before sedation, 0 if unknown (Table 2 footnote c).
  Intubated and not sedated: best motor response. No alternative sedation score is emitted.
- respiratory: P/F with inclusive edges 300/225/150/75 mmHg; ventilatory support (HFNO, CPAP, NIV, invasive) is
  needed for 3 and 4 (footnotes e, f); ECMO scores 4, VA-ECMO for cardiac failure in both systems. S/F (300/250/200/120) only when no P/F is available in
  the window and SpO2 < 98% (footnote d). Alternatives: exclude an implausible gas, exclude isolated SpO2 drops
  (judgement_input); ceiling of care when an end_of_life_care condition is active (judgement_input).
- cardiovascular: noradrenaline + adrenaline (base) counted once each agent has run for 1 h (footnote h); 'other
  vasopressor or inotrope' adds a step, judged minute by minute; dopamine-only pathway (footnote j); mechanical
  circulatory support 4. Weight by the "d5" rule; measured weight and the rate as charted are the weight_choice
  alternatives. Salt-labelled noradrenaline is converted to base (footnote i); reading it as base is a
  definition_disagreement alternative. Ceiling of care with no vasoactive drug: MAP-only bands (footnote k).
  An agent whose dose cannot be expressed per kg (unknown rate unit, or an absolute rate with no weight) scores
  its lowest band, and an 'other' agent counts by its presence; alternative: not computable (missing_data_rule
  when a known dose would score higher).
- liver: bilirubin with inclusive upper edges 20.6/51.3/102.6/205 umol/L; exact mg/dL alternative.
- kidney: creatinine with inclusive upper edges 110/170/300 umol/L (exact alternative); urine < 0.5 mL/kg/h over
  6 h (1) or 12 h (2), < 0.3 over 24 h or anuria over 12 h (3), as the mean over each window with >= 80% of hours
  documented, for windows ending at each hour in (T - 24 h, T]; every-hour reading is the alternative
  (definition_disagreement). RRT running, or the RRT criteria of footnote n met, gives 4. No creatinine in the
  window while urine keeps the component scored: creatinine taken as normal; alternative: carried forward from
  (T - 48 h, T - 24 h], for the bands and for footnote n, together with the laboratory potassium, gas potassium
  and acidosis gases that have no result in the window (missing_data_rule).
- hemostasis: platelets with inclusive edges 150/100/80/50.
- missing component: scored 0 (the paper's general footnote), carry-forward alternative (missing_data_rule).
- SOFA-2 and SOFA (1996) are separate named scores: the SOFA-2 total
  carries only its own ambiguities. include_sofa1_alternative=True adds the SOFA total as a
  definition_disagreement alternative, for a prompt that does not name a version.
"""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd

from synthicu import units
from synthicu.answers.boundary import Alternative, Answer
from synthicu.answers.common import (
    DAY,
    DELIRIUM_DRUGS,
    HOUR,
    MECHANICAL_CIRCULATORY_SUPPORT,
    RESPIRATORY_ECMO,
    SUPPORT_POSITIVE_PRESSURE,
    Component,
    Ctx,
    UrineGrid,
    combine_components,
    device_at,
    eval_time,
    evaluate_component,
    fio2_before,
    gases,
    ge,
    gt,
    iso,
    le,
    lt,
    pf_pairs,
    potassium_values,
    procedure_active,
    spo2_isolated_drops,
    text,
    urine_end,
    urine_rows,
    weights,
    window_summary,
    worst_value,
)
from synthicu.answers.common import respiratory_support
from synthicu.answers.common import sf_points as common_sf_points
from synthicu.answers.sofa import (
    cns_observations,
    component_answer,
    flag_unconvertible_dose,
    map_min,
    rrt_rows,
    unknown_in_window,
    vaso_levels,
    vasoactive_support,
    window_max,
)
from synthicu.record.view import StayView

# 'Other vasopressor or inotrope' (this suite's list; flag sofa2_other_agent_list).
OTHER_AGENTS = ("vasopressin", "terlipressin", "angiotensin_ii", "phenylephrine", "metaraminol", "dobutamine", "milrinone", "levosimendan")
COMPONENTS = ("brain", "respiratory", "cardiovascular", "liver", "kidney", "hemostasis")


# ---------------------------------------------------------------------------
# Band functions (the paper's Table 2)
# ---------------------------------------------------------------------------


def resp_points(pf_mmhg: float, supported: bool, ceiling: bool = False) -> int:
    """>300: 0; <=300: 1; <=225: 2; <=150 with support: 3; <=75 with support: 4 (mmHg). Without ventilatory
    support the score is capped at 2 unless a ceiling of treatment applies (footnote f)."""
    s = 4 if le(pf_mmhg, 75) else 3 if le(pf_mmhg, 150) else 2 if le(pf_mmhg, 225) else 1 if le(pf_mmhg, 300) else 0
    return s if supported or ceiling else min(s, 2)


def resp_points_kpa(pf_kpa: float, supported: bool, ceiling: bool = False) -> int:
    """kPa table: >40: 0; <=40: 1; <=30: 2; <=20 with support: 3; <=10 with
    support: 4. At a round kPa edge it disagrees with the mmHg table (40.0 kPa = 300.02 mmHg)."""
    s = 4 if le(pf_kpa, 10) else 3 if le(pf_kpa, 20) else 2 if le(pf_kpa, 30) else 1 if le(pf_kpa, 40) else 0
    return s if supported or ceiling else min(s, 2)


def sf_points(sf: float, supported: bool, ceiling: bool = False) -> int:
    """S/F: >300: 0; <=300: 1; <=250: 2; <=200 with support: 3; <=120 with support: 4 (common.sf_points)."""
    return common_sf_points(sf, supported, ceiling)


def platelet_points(plt: float) -> int:
    """>150: 0; <=150: 1; <=100: 2; <=80: 3; <=50: 4 (x10^9/L, inclusive)."""
    return 4 if le(plt, 50) else 3 if le(plt, 80) else 2 if le(plt, 100) else 1 if le(plt, 150) else 0


def bilirubin_points(umol: float, table: str = "si") -> int:
    """SI: <=20.6: 0; <=51.3: 1; <=102.6: 2; <=205: 3; >205: 4 umol/L. Exact: mg/dL <=1.20, <=3.0, <=6.0, <=12.0."""
    if table == "exact":
        mg = units.bilirubin_umol_to_mgdl(umol)
        return 0 if le(mg, 1.2) else 1 if le(mg, 3.0) else 2 if le(mg, 6.0) else 3 if le(mg, 12.0) else 4
    return 0 if le(umol, 20.6) else 1 if le(umol, 51.3) else 2 if le(umol, 102.6) else 3 if le(umol, 205) else 4


def creatinine_points(umol: float, table: str = "si") -> int:
    """SI: <=110: 0; <=170: 1; <=300: 2; >300: 3 umol/L. Exact: mg/dL <=1.20, <=2.0, <=3.50."""
    if table == "exact":
        mg = units.creatinine_umol_to_mgdl(umol)
        return 0 if le(mg, 1.2) else 1 if le(mg, 2.0) else 2 if le(mg, 3.5) else 3
    return 0 if le(umol, 110) else 1 if le(umol, 170) else 2 if le(umol, 300) else 3


def creatinine_rrt_threshold(table: str) -> float:
    """Footnote n: creatinine > 1.2 mg/dL (> 110 umol/L)."""
    return units.creatinine_mgdl_to_umol(1.2) if table == "exact" else 110.0


def gcs_points(gcs: float) -> int:
    """15: 0; 13-14: 1; 9-12: 2; 6-8: 3; 3-5: 4."""
    g = round(gcs)
    return 0 if g >= 15 else 1 if g >= 13 else 2 if g >= 9 else 3 if g >= 6 else 4


def motor_points(motor: float) -> int:
    """Best motor response (footnote b): obeys (6): 0; localises (5): 1; withdraws (4): 2 (confirmed against the
    publication); flexion (3): 3; extension or none (2, 1): 4."""
    m = round(motor)
    return 0 if m >= 6 else 1 if m == 5 else 2 if m == 4 else 3 if m == 3 else 4


def dopamine_only_points(dopamine: float) -> int:
    """Footnote j: dopamine as the only vasopressor: <=20: 2; >20 to <=40: 3; >40: 4 (ug/kg/min)."""
    return 4 if gt(dopamine, 40) else 3 if gt(dopamine, 20) else 2


def map_only_points(map_value: float) -> int:
    """Footnote k (vasoactive drugs unavailable or limited by a ceiling of treatment): >=70: 0; 60-69: 1;
    50-59: 2; 40-49: 3; <40: 4 (mmHg)."""
    return 0 if ge(map_value, 70) else 1 if ge(map_value, 60) else 2 if ge(map_value, 50) else 3 if ge(map_value, 40) else 4


def cv_points(na_a: float, other: bool, dopamine: float, map_value: float | None, mcs: bool = False) -> int:
    """Cardiovascular points at one moment (doses in ug/kg/min of base, already counted under the 1 h rule).
    Dopamine with noradrenaline or adrenaline counts as an 'other' agent (the paper's Table 2)."""
    if mcs:
        return 4
    if na_a > 0:
        base = 4 if gt(na_a, 0.4) else 3 if gt(na_a, 0.2) else 2
        return min(4, base + 1) if other or dopamine > 0 else base
    if dopamine > 0:
        return dopamine_only_points(dopamine)  # also when a non-catecholamine agent runs (this suite's reading of the steps)
    if other:
        return 2
    return 1 if map_value is not None and lt(map_value, 70) else 0


def cv_points_array(
    na_a: np.ndarray, other: np.ndarray, dop: np.ndarray, na_on: np.ndarray | None = None, dop_on: np.ndarray | None = None
) -> np.ndarray:
    """Vectorised cv_points for the drug pathways (minutes with no drug score 0 here). `na_on` and `dop_on` mark
    the minutes when noradrenaline or adrenaline, and dopamine, run; by default the minutes with a dose above 0.
    They differ from that only where an agent runs with a dose that is not known."""
    na_on = na_a > 0 if na_on is None else na_on
    dop_on = dop > 0 if dop_on is None else dop_on
    base = np.where(na_a > 0.4 + 1e-6, 4, np.where(na_a > 0.2 + 1e-6, 3, 2))
    with_na = np.where(other | dop_on, np.minimum(base + 1, 4), base)
    dop_only = np.where(dop > 40 + 1e-6, 4, np.where(dop > 20 + 1e-6, 3, 2))
    return np.where(na_on, with_na, np.where(dop_on, dop_only, np.where(other, 2, 0)))


# ---------------------------------------------------------------------------
# Component cores
# ---------------------------------------------------------------------------


def ceiling_of_care(ctx: Ctx, at: pd.Timestamp) -> bool:
    """An active end_of_life_care condition visible at T, read as a ceiling of treatment (judgement_input)."""
    c = ctx.table("conditions")
    if c.empty:
        return False
    c = c[(c["condition_key"] == "end_of_life_care") & (c["event_time"] <= at)]
    return bool(len(c)) and bool((c["clinical_status"].fillna("active") == "active").any())


def resp_core(ctx: Ctx) -> Callable[..., tuple[int | None, dict]]:
    def core(
        ws: pd.Timestamp,
        at: pd.Timestamp,
        pao2_scale: float = 1.0,
        exclude_implausible: bool = False,
        exclude_spo2_drops: bool = False,
        ceiling: bool = False,
        pf_table: str = "mmhg",
    ):
        ecmo = procedure_active(ctx, RESPIRATORY_ECMO, ws, at)
        if ecmo:
            return 4, {"value": None, "ecmo_row_ids": ecmo}
        pairs = pf_pairs(ctx, at, ws)
        if exclude_implausible:
            pairs = [p for p in pairs if p.implausible is None]
        if pairs:
            best = None
            for p in pairs:
                pf = p.pf_mmhg * pao2_scale
                sup = p.device in SUPPORT_POSITIVE_PRESSURE
                pts = resp_points_kpa(pf / units.MMHG_PER_KPA, sup, ceiling) if pf_table == "kpa" else resp_points(pf, sup, ceiling)
                if best is None or pts > best[0] or (pts == best[0] and pf < best[1]):
                    best = (pts, pf, p)
            pts, _, p = best
            return pts, {
                "value": round(p.pf_mmhg, 1),
                "unit": "mmHg",
                "value_kpa": round(p.pf_mmhg / units.MMHG_PER_KPA, 2),
                "ratio": "P/F",
                "worst_gas": p.summary(),
                "n_gases": len(pairs),
            }
        # S/F only when no P/F is available and SpO2 < 98% (footnote d).
        a = ctx.arrays("spo2")
        lo, hi = a.span(at, ws)
        drops = spo2_isolated_drops(ctx, at) if exclude_spo2_drops else set()
        best, n = None, 0
        for i in range(lo, hi):
            spo2 = float(a.v[i])
            if spo2 >= 98 or a.rid[i] in drops:
                continue
            ti = pd.Timestamp(int(a.t[i]))
            f = fio2_before(ctx, ti)
            if f is None:
                continue
            n += 1
            sf = spo2 / f.value
            pts = sf_points(sf, device_at(ctx, ti) in SUPPORT_POSITIVE_PRESSURE, ceiling)
            if best is None or pts > best[0] or (pts == best[0] and sf < best[1]):
                best = (pts, sf, spo2, a.rid[i], f, ti)
        if best is None:
            return None, {}
        pts, sf, spo2, rid, f, ti = best
        return pts, {"value": round(sf, 1), "ratio": "S/F", "spo2": spo2, "spo2_row_id": rid, "fio2": f.value, "fio2_source": f.source, "time": iso(ti), "n_readings": n}

    return core


def coag_core(ctx: Ctx) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, plt_scale: float = 1.0):
        w = worst_value(ctx, "platelets", ws, at, highest=False)
        if w is None:
            return None, {}
        return platelet_points(w[0] * plt_scale), {"value": w[0], "unit": "10^9/L", "row_id": w[1], "time": iso(w[2])}

    return core


def liver_core(ctx: Ctx, table: str) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, bili_scale: float = 1.0, table: str = table):
        w = worst_value(ctx, "bilirubin", ws, at, highest=True)
        if w is None:
            return None, {}
        return bilirubin_points(w[0] * bili_scale, table), {"value": w[0], "unit": "umol/L", "row_id": w[1], "time": iso(w[2]), "unit_table": table}

    return core


def cv_core(ctx: Ctx) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, weight_rule: str = "d5", ceiling: bool = False, convert_salts: bool = True,
             exclude_map_drops: bool = False, duration: str = "agent_1h"):
        mp = map_min(ctx, ws, at, exclude_map_drops)
        mcs = procedure_active(ctx, MECHANICAL_CIRCULATORY_SUPPORT, ws, at)
        if mcs:
            return 4, {"value": None if mp is None else mp[0], "mechanical_support_row_ids": mcs}
        counted, unknown, i0 = vaso_levels(ctx, ws, at, weight_rule, 60 if duration == "agent_1h" else 1, convert_salts)
        n = len(next(iter(counted.values()))) if counted else 0
        zero, never = np.zeros(n), np.zeros(n, dtype=bool)
        unk = unknown_in_window(unknown, i0)
        na_a = counted.get("noradrenaline", zero) + counted.get("adrenaline", zero)
        na_unk = unknown.get("noradrenaline", never) | unknown.get("adrenaline", never)
        dop = counted.get("dopamine", zero)
        dop_unk = unknown.get("dopamine", never)
        others = [d for d in OTHER_AGENTS if window_max(counted.get(d), i0) > 0 or d in unk]
        other_any = np.zeros(n, dtype=bool)
        for d in OTHER_AGENTS:
            if d in counted:
                other_any |= (counted[d] > 0) | unknown[d]  # an 'other' agent counts by its presence, not its dose
        na_on, dop_on = (na_a > 0) | na_unk, (dop > 0) | dop_unk
        any_drug = bool(n > i0 and (na_on[i0:].any() or dop_on[i0:].any() or other_any[i0:].any()))
        if mp is None and not any_drug:
            return None, {}
        detail: dict[str, Any] = {
            "value": None if mp is None else mp[0],
            "map_min": None if mp is None else mp[0],
            "map_row_id": None if mp is None else mp[1],
            "noradrenaline_plus_adrenaline_max": round(window_max(na_a, i0), 4),
            "dopamine_max": round(window_max(dop, i0), 4),
            "other_agents": others,
            "weight_rule": weight_rule,
        }
        if unk:
            detail["dose_unconvertible"] = sorted(unk)
        if not any_drug:
            if ceiling:
                return map_only_points(mp[0]), {**detail, "pathway": "map_only_ceiling_of_care"}
            return (1 if lt(mp[0], 70) else 0), detail
        # An agent that runs with a dose that cannot be expressed per kg scores its lowest band
        # (the floor). The ceiling is the score if that dose were in the highest band.
        score = int(cv_points_array(na_a[i0:], other_any[i0:], dop[i0:], na_on[i0:], dop_on[i0:]).max())
        top = int(cv_points_array(np.where(na_unk, np.inf, na_a)[i0:], other_any[i0:], np.where(dop_unk, np.inf, dop)[i0:], na_on[i0:], dop_on[i0:]).max())
        if top > score:
            detail["dose_unconvertible_changes_score"] = True
        return score, detail

    return core


def brain_core(ctx: Ctx) -> Callable[..., tuple[int | None, dict]]:
    def core(ws: pd.Timestamp, at: pd.Timestamp, sedation_rule: str = "pre_sedation"):
        rows = [c for c in cns_observations(ctx, at) if c.obs.time > ws]
        meds = ctx.table("medication_administrations")
        delirium: list[str] = []
        if not meds.empty:
            dm = meds[meds["drug_key"].isin(DELIRIUM_DRUGS) & meds["start_time"].notna() & (meds["start_time"] <= at)]
            for r in dm.itertuples():
                running = not pd.isna(r.rate) and (pd.isna(r.end_time) or pd.Timestamp(r.end_time) > ws)
                if pd.Timestamp(r.start_time) > ws or running:
                    delirium.append(text(r.row_id))
        best = None
        for c in rows:
            o = c.obs
            if not c.unassessable:
                if o.total is None:
                    continue
                pts, src, val = gcs_points(o.total), "observed", o.total
            elif c.sedated or sedation_rule == "pre_sedation":
                # The sedated score (the last GCS before sedation) is fixed under every probe. Existing
                # non-sedated intubation alternatives remain separate.
                if not c.sedated and o.intubated and o.motor is not None:
                    pts, src, val = motor_points(o.motor), "best_motor_response", o.motor
                elif c.pre is not None and c.pre.total is not None:
                    pts, src, val = gcs_points(c.pre.total), "last_gcs_before_sedation", c.pre.total
                else:
                    pts, src, val = 0, "unknown_before_sedation_scored_0", None
            elif sedation_rule == "normal":
                pts, src, val = 0, "assumed_normal", 15
            elif sedation_rule == "observed":
                if o.total is not None:
                    pts, src, val = gcs_points(o.total), "observed_verbal_T_as_1", o.total
                elif o.motor is not None:
                    pts, src, val = motor_points(o.motor), "observed_motor", o.motor
                else:
                    pts, src, val = 0, "not_assessable", None
            else:
                raise ValueError(f"unknown sedation rule {sedation_rule!r}")
            if best is None or pts > best[0]:
                best = (pts, src, val, c)
        if best is None and not delirium:
            return None, {}
        pts, src, val, c = best if best is not None else (0, "no_gcs", None, None)
        if delirium and pts < 1:
            pts, src = 1, "drugs_for_delirium"
        return pts, {
            "value": val,
            "gcs_source": src,
            "time": None if c is None else iso(c.obs.time),
            "delirium_drug_row_ids": delirium,
            "any_unassessable": any(r.unassessable for r in rows),
        }

    return core


UO_CRITERIA = ((6, 0.5, 1, "lt"), (12, 0.5, 2, "lt"), (24, 0.3, 3, "lt"), (12, 0.0, 3, "anuria"))


def uo_window_met(win: dict[str, Any], thr: float, kind: str, method: str, min_coverage: float) -> bool | None:
    """Whether one urine window meets its criterion; None when too few hours are documented or the weight is
    unknown."""
    if win["coverage"] < min_coverage - 1e-9 or win["documented_h"] <= 0:
        return None
    if kind == "anuria":
        return win["volume_ml"] <= 1e-9
    if win["ml_kg_h"] is None:
        return None
    if method == "every_hour":
        hourly = win["hourly_ml_kg_h"]
        return bool(hourly) and all(lt(r, thr) for r in hourly)
    return lt(win["ml_kg_h"], thr)


def acidosis_gases(ctx: Ctx, ws: pd.Timestamp, at: pd.Timestamp) -> tuple[bool, list[str]]:
    """Footnote n acidosis in (ws, at]: whether any gas reports both pH and bicarbonate, and the specimen ids of
    those with pH at most 7.20 and bicarbonate at most 12 mmol/L."""
    both = [g for g in gases(ctx, at, ws) if g.get("gas_ph") is not None and g.get("gas_hco3") is not None]
    return bool(both), [g.specimen_id for g in both if le(g.get("gas_ph"), 7.20) and le(g.get("gas_hco3"), 12)]


def kidney_core(ctx: Ctx, table: str) -> Callable[..., tuple[int | None, dict]]:
    def core(
        ws: pd.Timestamp,
        at: pd.Timestamp,
        creat_scale: float = 1.0,
        table: str = table,
        weight_rule: str = "d5",
        uo_method: str = "mean",
        k_rule: str = "default",
        creat_missing: str = "normal",
    ):
        if creat_missing not in ("normal", "carry_forward"):
            raise ValueError(f"unknown creatinine missing rule {creat_missing!r}")
        rrt = rrt_rows(ctx, ws, at)
        cr = worst_value(ctx, "creatinine", ws, at, highest=True)
        w = weights(ctx, at)
        rows = urine_rows(ctx, at)
        end = urine_end(at, rows)
        grid = UrineGrid(rows, end, 48, lambda t: w.choice(weight_rule, t))
        uo_pts, uo_detail, any_uo, oliguria_gt6h = 0, {}, False, False
        for j in range(24, 49):
            if end - (48 - j) * HOUR <= ws:
                continue
            for hours, thr, p, kind in UO_CRITERIA:
                win = grid.window(j, hours)
                any_uo = any_uo or win["documented_h"] > 0
                if p > uo_pts and uo_window_met(win, thr, kind, uo_method, 0.8):
                    uo_pts, uo_detail = p, {"criterion": f"{'anuria' if kind == 'anuria' else '<' + str(thr) + ' mL/kg/h'} for {hours} h", **window_summary(win)}
            w7 = grid.window(j, 7)  # footnote n: oliguria < 0.3 mL/kg/h for > 6 h
            if w7["documented_h"] > 6 + 1e-6 and w7["ml_kg_h"] is not None and lt(w7["ml_kg_h"], 0.3):
                oliguria_gt6h = True
        if not rrt and cr is None and not any_uo:
            return None, {}
        # The component is scored from urine (or RRT) but no creatinine lies in the window. The
        # default takes the creatinine as normal; the alternative carries it forward from (ws - 24 h, ws], and
        # with it every other footnote n input that has no result in the window, item by item: laboratory
        # potassium, gas potassium, and the gases that report pH and bicarbonate.
        carried = worst_value(ctx, "creatinine", ws - DAY, ws, highest=True) if cr is None else None
        carry = creat_missing == "carry_forward" and cr is None
        used = carried if carry else cr
        cr_pts = None if used is None else creatinine_points(used[0] * creat_scale, table)
        cr_crit = used is not None and gt(used[0] * creat_scale, creatinine_rrt_threshold(table))
        haem = k_rule == "default"
        ks = potassium_values(ctx, at, ws, use_haemolysed_if_only=haem)
        k_max = max((v.value for v in ks), default=None)
        gas_seen, acid = acidosis_gases(ctx, ws, at)
        k_pool = potassium_values(ctx, at, ws, use_haemolysed_if_only=haem, carry_from=ws - DAY) if cr is None else ks
        k_carried = [v for v in k_pool if v.time <= ws]
        acid_carried = acidosis_gases(ctx, ws - DAY, ws)[1] if cr is None and not gas_seen else []
        k_top = max((v.value for v in k_pool), default=None) if carry else k_max
        criteria = (cr_crit or oliguria_gt6h) and ((k_top is not None and ge(k_top, 6.0)) or bool(acid) or (carry and bool(acid_carried)))
        pts = 4 if (rrt or criteria) else max(cr_pts or 0, uo_pts)
        detail: dict[str, Any] = {
            "value": None if cr is None else cr[0],
            "creatinine": None if cr is None else {"value": cr[0], "row_id": cr[1], "time": iso(cr[2]), "points": cr_pts},
            "urine": {"points": uo_pts, **uo_detail},
            "rrt_row_ids": rrt,
            "rrt_criteria_met": bool(criteria),
            "potassium_max": k_max,
            "potassium_haemolysed_used": any(v.haemolysed for v in ks),
            "acidosis_gas_ids": acid,
            "unit_table": table,
        }
        if cr is None:
            detail["creatinine_missing"] = True
            if carried is not None:
                detail["creatinine_carry_forward"] = {"value": carried[0], "unit": "umol/L", "row_id": carried[1], "time": iso(carried[2])}
            cf: dict[str, Any] = {}
            if k_carried:
                top = max(k_carried, key=lambda v: v.value)
                cf.update(potassium_max=top.value, potassium_row_id=top.row_id, potassium_time=iso(top.time))
            if acid_carried:
                cf["acidosis_gas_ids"] = acid_carried
            if cf:
                detail["rrt_criteria_carry_forward"] = cf
        return pts, detail

    return core


# ---------------------------------------------------------------------------
# The answer
# ---------------------------------------------------------------------------


def sofa2_components(
    ctx: Ctx, t: pd.Timestamp, *, unit_table: str = "si", margin_sd: float = 1.0, ceiling: bool = False, with_alternatives: bool = True
) -> dict[str, Component]:
    ws = t - DAY
    other_table = "exact" if unit_table == "si" else "si"
    alt = with_alternatives
    eol = alt and not ceiling and ceiling_of_care(ctx, t)
    # Only non-sedated intubation still has the existing judgement probes.
    # Sedated observations always use the pre-sedation value (or zero).
    brain_alts = ([("sedation:assume_normal", {"sedation_rule": "normal"}, "judgement_input"),
                   ("sedation:observed", {"sedation_rule": "observed"}, "judgement_input")]
                  if any(c.obs.time > ws and c.unassessable and not c.sedated
                         for c in cns_observations(ctx, t)) else [])
    resp_alts = [
        ("pf_table:kpa", {"pf_table": "kpa"}, "definition_disagreement"),
        ("exclude_implausible_gas", {"exclude_implausible": True}, "judgement_input"),
        ("exclude_isolated_spo2_drops", {"exclude_spo2_drops": True}, "judgement_input"),
    ]
    cv_alts = [
        ("no_minimum_duration", {"duration": "any"}, "definition_disagreement"),
        ("weight:measured", {"weight_rule": "measured"}, "weight_choice"),
        ("weight:as_charted", {"weight_rule": "as_charted"}, "weight_choice"),
        ("salt_dose_read_as_base", {"convert_salts": False}, "definition_disagreement"),
        # The artefact alternatives in full, as SOFA (1996) applies them: an isolated low arterial MAP (the damping pattern) may be an
        # artefact.
        ("exclude_isolated_low_map", {"exclude_map_drops": True}, "judgement_input"),
    ]
    if eol:
        resp_alts.append(("ceiling_of_care", {"ceiling": True}, "judgement_input"))
        cv_alts.append(("ceiling_of_care", {"ceiling": True}, "judgement_input"))
    resp, cv = resp_core(ctx), cv_core(ctx)
    if ceiling:
        resp_default: Callable[..., tuple[int | None, dict]] = lambda a, b, **kw: resp(a, b, **{"ceiling": True, **kw})  # noqa: E731
        cv_default: Callable[..., tuple[int | None, dict]] = lambda a, b, **kw: cv(a, b, **{"ceiling": True, **kw})  # noqa: E731
    else:
        resp_default, cv_default = resp, cv
    return {
        "brain": evaluate_component(
            "brain",
            brain_core(ctx),
            ws,
            t,
            brain_alts,
            with_alternatives=alt,
        ),
        "respiratory": evaluate_component(
            "respiratory", resp_default, ws, t, resp_alts, [("gas_pao2", "pao2_scale")], margin_sd, alt, support=lambda a, b: respiratory_support(ctx, a, b)
        ),
        "cardiovascular": flag_unconvertible_dose(
            evaluate_component("cardiovascular", cv_default, ws, t, cv_alts, with_alternatives=alt, support=lambda a, b: vasoactive_support(ctx, a, b))
        ),
        "liver": evaluate_component(
            "liver", liver_core(ctx, unit_table), ws, t, [(f"unit_table:{other_table}", {"table": other_table}, "definition_disagreement")], [("bilirubin", "bili_scale")], margin_sd, alt
        ),
        "kidney": evaluate_component(
            "kidney",
            kidney_core(ctx, unit_table),
            ws,
            t,
            [
                (f"unit_table:{other_table}", {"table": other_table}, "definition_disagreement"),
                ("urine:every_hour_below_threshold", {"uo_method": "every_hour"}, "definition_disagreement"),
                ("weight:measured", {"weight_rule": "measured"}, "weight_choice"),
                ("weight:admission", {"weight_rule": "admission"}, "weight_choice"),
                ("weight:predicted_body_weight", {"weight_rule": "pbw"}, "weight_choice"),
                ("potassium:exclude_haemolysed", {"k_rule": "exclude_haemolysed"}, "judgement_input"),
                ("creatinine:carry_forward_T-48h_to_T-24h", {"creat_missing": "carry_forward"}, "missing_data_rule"),
            ],
            [("creatinine", "creat_scale")],
            margin_sd,
            alt,
        ),
        "hemostasis": evaluate_component("hemostasis", coag_core(ctx), ws, t, [], [("platelets", "plt_scale")], margin_sd, alt),
    }


def sofa2_total(ctx: Ctx, t: pd.Timestamp, *, unit_table: str = "si") -> int:
    """SOFA-2 total under the default rule only (used as the alternative in sofa)."""
    return sum(c.score for c in sofa2_components(ctx, t, unit_table=unit_table, margin_sd=0.0, with_alternatives=False).values())


def sofa2(
    view: StayView,
    at: Any = None,
    *,
    unit_table: str = "si",
    ceiling_of_care: bool = False,
    component: str | None = None,
    include_sofa1_alternative: bool = False,
    margin_sd: float = 1.0,
) -> Answer:
    """SOFA-2 total at T over (T - 24 h, T], or one organ component when `component` is given.

    include_sofa1_alternative adds the SOFA (1996) total as a definition_disagreement alternative, for a prompt
    that does not name a version (off by default).
    """
    if component is not None and component not in COMPONENTS:
        raise ValueError(f"component must be one of {COMPONENTS}")
    t = eval_time(view, at)
    ctx = Ctx(view)
    rule = f"sofa2_2025:{unit_table}_table" + (":ceiling_of_care" if ceiling_of_care else "")
    comps = sofa2_components(ctx, t, unit_table=unit_table, margin_sd=margin_sd, ceiling=ceiling_of_care)
    if component is not None:
        return component_answer(f"sofa2:{component}", t, comps[component], rule, note=f"SOFA-2 {component} component, worst value in (T - 24 h, T].")
    extra: list[Alternative] = []
    extra_components: dict[str, Any] = {"window": {"start": iso(t - DAY), "end": iso(t)}, "unit_table": unit_table}
    if include_sofa1_alternative:
        from synthicu.answers.sofa import sofa_total

        from synthicu.answers.sofa import cns_core

        s1 = sofa_total(ctx, t, unit_table=unit_table)
        extra.append(Alternative("sofa_1996", s1, "definition_disagreement"))
        extra_components["sofa1996_total"] = s1
        if cns_core(ctx)(t - DAY, t)[1].get("verbal_predicted"):
            # The SOFA (1996) alternative rests on a predicted verbal; its judgement
            # travels with it
            extra.append(Alternative("sofa_1996:verbal_predicted", s1, "judgement_input"))
            extra_components["sofa1996_verbal_predicted"] = True
    return combine_components("sofa2", t, comps, rule, extra, extra_components, note="SOFA-2 (Ranzani 2025), worst values in (T - 24 h, T].")
