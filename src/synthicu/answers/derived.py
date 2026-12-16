"""Derived values at T: P/F, S/F, anion gap, corrected sodium, lactate change over 6 h, shock index.

Sources and rules:
- P/F: latest arterial gas at or before T, paired with the FiO2 charted nearest before it within 1 h;
  PaO2 in kPa converted with 7.50062 mmHg/kPa; answer in mmHg.
- S/F: latest SpO2 at or before T with the FiO2 charted nearest before it within 1 h; S/F is valid only for
  SpO2 <= 97% (global ARDS definition, Matthay 2024) and SOFA-2 uses it only below 98%.
- Anion gap: Na - (Cl + HCO3), laboratory values first, inputs drawn within 1 h of one another;
  with potassium, Na + K - (Cl + HCO3), and the albumin correction of Figge et al. Crit Care Med
  1998;26:1807-1810 (doi:10.1097/00003246-199811000-00019), adjusted gap = observed + 0.25 x (40 - albumin g/L),
  are reported in the components.
- Corrected sodium: Katz 1973 (NEJM 289:843, doi:10.1056/NEJM197310182891607): + 1.6 mmol/L per 100 mg/dL glucose
  above 100 mg/dL; alternative Hillier 1999 (Am J Med 106:399, doi:10.1016/s0002-9343(99)00055-8): 2.4.
  In SI: 100 mg/dL = 5.55 mmol/L, so Na + 1.6 x (glucose - 5.55) / 5.55.
- Lactate change: latest lactate at or before T minus the lactate nearest to T - 6 h within +/- 1 h.
- Shock index: HR / SBP from the latest pair charted at the same time (Allgower and Burri 1967).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from synthicu import units
from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    Ctx,
    LabValue,
    device_at,
    eval_time,
    fio2_before,
    iso,
    item_rows,
    lab_values,
    map_isolated_drops,
    pf_pairs,
    prune_numeric,
    spo2_isolated_drops,
)
from synthicu.record.view import StayView

GLUCOSE_REF_MMOL = 100.0 / units.GLUCOSE_MGDL_PER_MMOL  # 5.55 mmol/L (100 mg/dL)
ALBUMIN_NORMAL_G_L = 40.0


def _none(name: str, t: pd.Timestamp, rule: str, note: str, components: dict | None = None) -> Answer:
    return resolve(name, t, Alternative(rule, None), [], components=components or {}, note=note)


# ---------------------------------------------------------------------------
# P/F and S/F
# ---------------------------------------------------------------------------


def pf_ratio(view: StayView, at: Any = None, *, lookback_h: float = 24.0, tolerance: float = 5.0, unit: str = "mmHg") -> Answer:
    """P/F ratio of the latest arterial gas at or before T with a FiO2 charted within 1 h before it.

    The value is in mmHg by default (registered tolerance 5 mmHg); unit="kPa" gives kPa (tolerance scaled to
    0.67 kPa). The components always give both units (pf_mmhg, pf_kpa). A gas whose PaO2 is
    implausibly low for the charted SpO2 (Severinghaus saturation more than 10 points below the SpO2; the 'venous
    gas labelled arterial' pattern) makes the answer a judgement_input boundary item; the alternative is the
    previous plausible gas. Gases older than `lookback_h` are not used.
    """
    if unit not in ("mmHg", "kPa"):
        raise ValueError("unit must be 'mmHg' or 'kPa'")
    scale = 1.0 if unit == "mmHg" else 1.0 / units.MMHG_PER_KPA
    digits = 1 if unit == "mmHg" else 2
    t = eval_time(view, at)
    ctx = Ctx(view)
    pairs = pf_pairs(ctx, t, t - pd.Timedelta(hours=lookback_h))
    if not pairs:
        return _none("pf_ratio", t, "latest_arterial_gas:fio2_within_1h", "No arterial gas with a FiO2 charted within 1 h before it.", {"unit": unit})
    p = pairs[-1]
    value = round(p.pf_mmhg * scale, digits)
    components: dict[str, Any] = {**p.summary(), "unit": unit}
    others: list[Alternative] = []
    extra: list[str] = []
    if p.implausible is not None:
        extra.append("judgement_input")
        components["implausible"] = p.implausible
        prev = [q for q in pairs[:-1] if q.implausible is None]
        others.append(Alternative("exclude_implausible_gas:previous_gas", round(prev[-1].pf_mmhg * scale, digits) if prev else None, "judgement_input"))
    return resolve(
        "pf_ratio",
        t,
        Alternative("latest_arterial_gas:fio2_within_1h", value),
        prune_numeric(value, others, tolerance * scale),
        components=components,
        extra_reasons=extra,
        note=f"PaO2 / FiO2 fraction in {unit} (PaO2 kPa x 7.50062 = mmHg).",
    )


def sf_ratio(view: StayView, at: Any = None, *, max_age_h: float = 4.0, tolerance: float = 5.0) -> Answer:
    """SpO2/FiO2 ratio of the latest SpO2 at or before T (within `max_age_h`) with a FiO2 charted within 1 h
    before it. SpO2 above 97% leaves the ratio uninterpretable (global ARDS definition): reported with the
    flag sf_valid False. An isolated SpO2 drop (probe-off pattern) is a judgement_input boundary item."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    df = item_rows(ctx, "spo2", t, t - pd.Timedelta(hours=max_age_h))
    # The FiO2 must be charted within 1 h before the SpO2, as for P/F.
    rows = list(df.itertuples())
    for r in reversed(rows):
        f = fio2_before(ctx, pd.Timestamp(r.event_time))
        if f is None:
            continue
        spo2 = float(r.value_num)
        value = round(spo2 / f.value, 1)
        components = {
            "spo2": spo2,
            "spo2_row_id": r.row_id,
            "spo2_time": iso(r.event_time),
            "fio2": f.value,
            "fio2_source": f.source,
            "fio2_row_id": f.row_id,
            "device": device_at(ctx, pd.Timestamp(r.event_time)),
            "sf_valid": spo2 <= 97,
        }
        others, extra = [], []
        if str(r.row_id) in spo2_isolated_drops(ctx, t):
            extra.append("judgement_input")
            components["isolated_drop"] = True
        return resolve(
            "sf_ratio", t, Alternative("latest_spo2:fio2_within_1h", value), prune_numeric(value, others, tolerance), components=components, extra_reasons=extra, note="SpO2 (%) / FiO2 fraction."
        )
    return _none("sf_ratio", t, "latest_spo2:fio2_within_1h", "No SpO2 with a FiO2 charted within 1 h before it.")


# ---------------------------------------------------------------------------
# Chemistry
# ---------------------------------------------------------------------------


# Inputs must be drawn within this interval of one another (inclusive).
PAIRING_INTERVAL = pd.Timedelta(hours=1)


def _keys(*candidates: str) -> tuple[str, ...]:
    """Item keys in order of preference that exist in the item dictionary (laboratory before gas)."""
    from synthicu.items import ITEMS

    return tuple(k for k in candidates if k in ITEMS)


# Laboratory first, then gas. A laboratory bicarbonate item is used if the dictionary gains one.
NA_KEYS = _keys("na", "gas_na")
CL_KEYS = _keys("cl")
HCO3_KEYS = _keys("bicarbonate", "hco3", "gas_hco3")
GLUCOSE_KEYS = _keys("glucose", "gas_glucose")
K_KEYS = _keys("k", "gas_k")


def _usable(ctx: Ctx, keys: tuple[str, ...], t: pd.Timestamp, start: pd.Timestamp) -> list[LabValue]:
    """Values of the keys in (start, t]; haemolysed potassium dropped where a clean value exists."""
    vals = lab_values(ctx, keys, t, start)
    if any(k in ("k", "gas_k") for k in keys):
        clean = [v for v in vals if not v.haemolysed]
        vals = clean or vals
    return vals


def _lab_first(vals: list[LabValue], keys: tuple[str, ...]) -> LabValue | None:
    """The latest value of the first key, in order of preference, that has any value."""
    for key in keys:
        own = [v for v in vals if v.item_key == key]
        if own:
            return own[-1]
    return None


def _spread(vals: dict[str, LabValue]) -> pd.Timedelta:
    times = [v.time for v in vals.values()]
    return max(times) - min(times)


def _latest_coherent_set(cands: dict[str, list[LabValue]], keys: dict[str, tuple[str, ...]], interval: pd.Timedelta) -> dict[str, LabValue] | None:
    """The latest set with every analyte drawn within `interval` of one another: for each anchor time a (every draw
    time, latest first), the lab-first latest value of each analyte drawn in [a - interval, a]."""
    anchors = sorted({v.time for vs in cands.values() for v in vs}, reverse=True)
    for a in anchors:
        pick = {}
        for name, vs in cands.items():
            v = _lab_first([x for x in vs if a - interval <= x.time <= a], keys[name])
            if v is None:
                break
            pick[name] = v
        else:
            return pick
    return None


def _lab_set(ctx: Ctx, t: pd.Timestamp, keys: dict[str, tuple[str, ...]], max_age: pd.Timedelta) -> tuple[dict[str, LabValue], dict[str, LabValue] | None, dict]:
    """Default inputs: for each analyte, the latest value of the first key that has any value in
    (t - max_age, t]. Also returns the latest set drawn within PAIRING_INTERVAL of one another (or None) and a
    description of the pairing."""
    start = t - max_age
    cands = {name: _usable(ctx, ks, t, start) for name, ks in keys.items()}
    if any(not v for v in cands.values()):
        return {}, None, {"pairing": "missing", "missing": sorted(n for n, v in cands.items() if not v)}
    default = {name: _lab_first(vs, keys[name]) for name, vs in cands.items()}
    spread = _spread(default)
    specimens = {v.specimen_id for v in default.values()}
    if spread <= PAIRING_INTERVAL:
        how = "same_specimen" if len(specimens) == 1 and "" not in specimens else f"within_{PAIRING_INTERVAL // pd.Timedelta(minutes=1)}_min"
        return default, default, {"pairing": how, "spread_min": round(spread / pd.Timedelta(minutes=1), 1)}
    coherent = _latest_coherent_set(cands, keys, PAIRING_INTERVAL)
    return default, coherent, {"pairing": "spread_exceeds_interval", "spread_min": round(spread / pd.Timedelta(minutes=1), 1)}


def _inputs(vals: dict[str, LabValue]) -> dict[str, Any]:
    return {k: {"value": v.value, "item_key": v.item_key, "time": iso(v.time), "row_id": v.row_id, "specimen_id": v.specimen_id} for k, v in vals.items()}


def _set_potassium(ctx: Ctx, t: pd.Timestamp, vals: dict[str, LabValue], max_age: pd.Timedelta) -> LabValue | None:
    """The potassium of one set of anion-gap inputs: drawn so that all four draw times fit one inclusive
    1-hour set, laboratory before gas. None when the set itself spans more than 1 h or holds no potassium, so a
    potassium of one set never joins the values of another. The window is applied before the haemolysis preference
    for haemolysed results, so a clean potassium outside the set cannot displace an eligible result."""
    if _spread(vals) > PAIRING_INTERVAL:
        return None
    start = max(t - max_age, max(v.time for v in vals.values()) - PAIRING_INTERVAL - pd.Timedelta(1))
    end = min(t, min(v.time for v in vals.values()) + PAIRING_INTERVAL)
    return _lab_first(_usable(ctx, K_KEYS, end, start), K_KEYS)


def anion_gap(view: StayView, at: Any = None, *, max_age_h: float = 24.0, tolerance: float = 0.5) -> Answer:
    """Anion gap (mmol/L) = Na - (Cl + HCO3) at T.

    Each input is the latest value of the first key that has any value in the last `max_age_h` hours: laboratory
    sodium before gas sodium; laboratory chloride; laboratory bicarbonate if the item dictionary has one, else gas
    bicarbonate. The three must be drawn within 1 h of one another (PAIRING_INTERVAL). Otherwise the answer is a
    missing_data_rule boundary item whose alternative is the latest set drawn within 1 h (or None when there is
    none). The gap with potassium and the albumin-corrected gap (Figge 1998) are reported in the components; they
    are different quantities, not boundary alternatives. A potassium joins only the 1-hour set it was drawn with:
    the default's when its three inputs form one, and the alternative set's own (`set_within_1h_potassium`).
    """
    t = eval_time(view, at)
    ctx = Ctx(view)
    keys = {"na": NA_KEYS, "cl": CL_KEYS, "hco3": HCO3_KEYS}
    max_age = pd.Timedelta(hours=max_age_h)
    vals, coherent, pairing = _lab_set(ctx, t, keys, max_age)
    if not vals:
        return _none("anion_gap", t, "na_minus_cl_hco3:lab_first", "Sodium, chloride or bicarbonate not available.", pairing)

    def gap(v: dict[str, LabValue]) -> float:
        return round(v["na"].value - (v["cl"].value + v["hco3"].value), 1)

    ag = gap(vals)
    components: dict[str, Any] = {"na": vals["na"].value, "cl": vals["cl"].value, "hco3": vals["hco3"].value, "inputs": _inputs(vals), **pairing, "row_ids": sorted(v.row_id for v in vals.values())}
    # The potassium must fit the same inclusive one-hour set as the default inputs; none when they span more.
    k = _set_potassium(ctx, t, vals, max_age)
    if k is not None:
        components["with_potassium"] = round(ag + k.value, 1)
        components["k"] = k.value
    alb = lab_values(ctx, ("albumin",), t, t - pd.Timedelta(hours=72))
    if alb:
        components["albumin_corrected"] = round(ag + 0.25 * (ALBUMIN_NORMAL_G_L - alb[-1].value), 1)
        components["albumin"] = alb[-1].value
        if k is not None:
            components["with_potassium_albumin_corrected"] = round(ag + k.value + 0.25 * (ALBUMIN_NORMAL_G_L - alb[-1].value), 1)
    others: list[Alternative] = []
    extra: list[str] = []
    if pairing["pairing"] == "spread_exceeds_interval":
        extra.append("missing_data_rule")
        others.append(Alternative("require_inputs_within_1h", None if coherent is None else gap(coherent), "missing_data_rule"))
        if coherent is not None:
            components["set_within_1h"] = _inputs(coherent)
            # The alternative set reports its own potassium from that
            # set, as that alternative's component. Values only, as for the default's potassium.
            ck = _set_potassium(ctx, t, coherent, max_age)
            if ck is not None:
                alt_gap = gap(coherent)
                own = {"k": ck.value, "with_potassium": round(alt_gap + ck.value, 1)}
                if alb:
                    own["with_potassium_albumin_corrected"] = round(alt_gap + ck.value + 0.25 * (ALBUMIN_NORMAL_G_L - alb[-1].value), 1)
                components["set_within_1h_potassium"] = own
    return resolve(
        "anion_gap",
        t,
        Alternative("na_minus_cl_hco3:lab_first", ag),
        prune_numeric(ag, others, tolerance),
        components=components,
        extra_reasons=extra,
        note="Na - (Cl + HCO3), mmol/L; laboratory values first; inputs within 1 h of one another.",
    )


def corrected_sodium(view: StayView, at: Any = None, *, max_age_h: float = 24.0, tolerance: float = 1.0) -> Answer:
    """Sodium corrected for glucose (mmol/L), Katz 1973: Na + 1.6 x (glucose - 5.55) / 5.55 when glucose exceeds
    5.55 mmol/L; Hillier 1999 (factor 2.4) is the definition_disagreement alternative.

    Inputs as for the anion gap: laboratory sodium and glucose before gas values, drawn within 1 h
    of each other; otherwise a missing_data_rule boundary item whose alternative uses the latest pair drawn
    within 1 h (or None).
    """
    t = eval_time(view, at)
    ctx = Ctx(view)
    keys = {"na": NA_KEYS, "glucose": GLUCOSE_KEYS}
    vals, coherent, pairing = _lab_set(ctx, t, keys, pd.Timedelta(hours=max_age_h))
    if not vals:
        return _none("corrected_sodium", t, "katz_1973", "Sodium or glucose not available.", pairing)

    def corrected(v: dict[str, LabValue], factor: float) -> float:
        excess = max(v["glucose"].value - GLUCOSE_REF_MMOL, 0.0) / GLUCOSE_REF_MMOL
        return round(v["na"].value + factor * excess, 1)

    katz, hillier = corrected(vals, 1.6), corrected(vals, 2.4)
    components = {
        "na": vals["na"].value,
        "glucose": vals["glucose"].value,
        "inputs": _inputs(vals),
        **pairing,
        "row_ids": sorted(v.row_id for v in vals.values()),
        "katz_1973": katz,
        "hillier_1999": hillier,
    }
    others = [Alternative("hillier_1999:2.4_per_100mg_dl", hillier, "definition_disagreement")]
    extra: list[str] = []
    if pairing["pairing"] == "spread_exceeds_interval":
        extra.append("missing_data_rule")
        others.append(Alternative("require_inputs_within_1h", None if coherent is None else corrected(coherent, 1.6), "missing_data_rule"))
    return resolve(
        "corrected_sodium",
        t,
        Alternative("katz_1973:1.6_per_100mg_dl", katz),
        prune_numeric(katz, others, tolerance),
        components=components,
        extra_reasons=extra,
        note="Measured sodium plus 1.6 mmol/L per 5.55 mmol/L of glucose above 5.55 mmol/L; laboratory values first.",
    )


def lactate_change_6h(view: StayView, at: Any = None, *, window_h: float = 6.0, match_h: float = 1.0, tolerance: float = 0.2) -> Answer:
    """Change in lactate (mmol/L): the latest lactate at or before T minus the lactate drawn nearest to T - 6 h
    (within +/- 1 h, before the latest). Laboratory and gas lactate are the same item (gas_lactate).
    Values count as charted, without analytic-variation alternatives."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    vals = lab_values(ctx, ("gas_lactate",), t, drop_artefacts=True)
    if not vals:
        return _none("lactate_change_6h", t, "latest_minus_nearest_to_T-6h", "No lactate at or before T.")
    latest = vals[-1]
    target = t - pd.Timedelta(hours=window_h)
    # strictly before the latest's timestamp, as the docstring says: a sample at that same time is not earlier
    cands = [v for v in vals[:-1] if v.time < latest.time and abs(v.time - target) <= pd.Timedelta(hours=match_h)]
    if not cands:
        return _none("lactate_change_6h", t, "latest_minus_nearest_to_T-6h", "No lactate before the latest within 1 h of T - 6 h.", {"latest": latest.value, "latest_row_id": latest.row_id})
    earlier = min(cands, key=lambda v: (abs(v.time - target), v.time))
    delta = round(latest.value - earlier.value, 2)
    return resolve(
        "lactate_change_6h",
        t,
        Alternative("latest_minus_nearest_to_T-6h", delta),
        [],
        components={
            "latest": latest.value,
            "latest_time": iso(latest.time),
            "latest_row_id": latest.row_id,
            "earlier": earlier.value,
            "earlier_time": iso(earlier.time),
            "earlier_row_id": earlier.row_id,
            "relative_change": None if earlier.value == 0 else round(delta / earlier.value, 3),
        },
        note="Latest lactate minus the lactate nearest to T - 6 h.",
    )


# ---------------------------------------------------------------------------
# Haemodynamics
# ---------------------------------------------------------------------------


def shock_index(view: StayView, at: Any = None, *, max_age_h: float = 2.0, tolerance: float = 0.05) -> Answer:
    """Shock index = heart rate / systolic pressure from the latest HR and SBP charted at the same time (within
    `max_age_h` of T). Invasive SBP preferred, non-invasive as fallback. An arterial SBP at least 15 mmHg below
    its neighbours, or the latest one 15 mmHg below the one before (the damping pattern), makes it a
    judgement_input boundary item with the non-invasive pressure as alternative."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    start = t - pd.Timedelta(hours=max_age_h)
    hr = item_rows(ctx, "hr", t, start)
    if hr.empty:
        return _none("shock_index", t, "hr_over_sbp_same_time", "No heart rate in the window.")
    for key in ("sbp_art", "sbp_nibp"):
        sbp = item_rows(ctx, key, t, start)
        if sbp.empty:
            continue
        m = hr.merge(sbp, on="event_time", suffixes=("_hr", "_sbp"))
        m = m[m["value_num_sbp"] > 0]
        if m.empty:
            continue
        r = m.sort_values("event_time").iloc[-1]
        value = round(float(r["value_num_hr"]) / float(r["value_num_sbp"]), 2)
        components = {
            "hr": float(r["value_num_hr"]),
            "sbp": float(r["value_num_sbp"]),
            "sbp_item": key,
            "time": iso(r["event_time"]),
            "row_ids": sorted([str(r["row_id_hr"]), str(r["row_id_sbp"])]),
        }
        others: list[Alternative] = []
        extra: list[str] = []
        if key == "sbp_art" and str(r["row_id_sbp"]) in map_isolated_drops(ctx, "sbp_art", t):
            extra.append("judgement_input")
            components["isolated_drop"] = True
            nib = item_rows(ctx, "sbp_nibp", t, start)
            nm = hr.merge(nib, on="event_time", suffixes=("_hr", "_sbp"))
            nm = nm[nm["value_num_sbp"] > 0]
            if len(nm):
                rr = nm.sort_values("event_time").iloc[-1]
                others.append(Alternative("non_invasive_sbp", round(float(rr["value_num_hr"]) / float(rr["value_num_sbp"]), 2), "judgement_input"))
        return resolve("shock_index", t, Alternative("hr_over_sbp_same_time", value), prune_numeric(value, others, tolerance), components=components, extra_reasons=extra, note="HR / SBP.")
    return _none("shock_index", t, "hr_over_sbp_same_time", "No heart rate and systolic pressure charted at the same time.")


__all__ = ["pf_ratio", "sf_ratio", "anion_gap", "corrected_sodium", "lactate_change_6h", "shock_index"]
