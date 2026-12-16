"""Vasoactive doses: per-kg dose arrays for the scores and the noradrenaline-equivalent dose at T.

Noradrenaline equivalents (NE): Goradia S, Sardaneh AA, Narayan SW, Penm J, Patanwala AE. Vasopressor dose
equivalence: a scoping review and suggested formula. J Crit Care 2021;61:233-240.
doi:10.1016/j.jcrc.2020.11.002 (abstract checked through PubMed on 7 Oct 2026):

    NE = noradrenaline + adrenaline + phenylephrine/10 + dopamine/100 + metaraminol/8
         + vasopressin x 2.5 + angiotensin II x 10
    (all in ug/kg/min, except vasopressin in units/min)

The mimic-code concept norepinephrine_equivalent_dose.sql uses the same factors but has
no metaraminol or angiotensin II term, and the metaraminol factor rests on one study (ratio 8.3). A running
metaraminol or angiotensin II infusion therefore makes the answer a definition_disagreement boundary item.
A vasopressor with no published factor makes it a judgement_input boundary item. Inotropes
(dobutamine, milrinone, levosimendan) are not vasopressors and are outside the formula.

Weights (the "d5" rule): a per-kg dose at time t is the absolute dose (charted rate x the pump's
weight_used_kg) divided by the weight at t: the charted admission weight until a measured weight is charted.
Alternatives (weight_choice): the latest measured weight in the view applied to every time ("measured"), and the
per-kg rate exactly as charted with the pump's weight ("as_charted").
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    ABS_UNITS,
    PER_KG_UNITS,
    UNITS_PER_MIN,
    Ctx,
    MinuteGrid,
    Segment,
    Weights,
    eval_time,
    infusion_segments,
    iso,
    latest_active_segments,
    prune_numeric,
    weights,
)
from synthicu.record.view import StayView

# Factor per ug/kg/min of the agent (vasopressin: per unit/min). Goradia et al. 2021.
NE_FACTORS_GORADIA: dict[str, float] = {
    "noradrenaline": 1.0,
    "adrenaline": 1.0,
    "phenylephrine": 0.1,
    "dopamine": 0.01,
    "metaraminol": 1.0 / 8.0,
    "vasopressin": 2.5,
    "angiotensin_ii": 10.0,
}
# mimic-code norepinephrine_equivalent_dose.sql: vasopressin x 2.5/60 per unit/hour (= 2.5 per unit/min).
NE_FACTORS_MIMIC: dict[str, float] = {k: v for k, v in NE_FACTORS_GORADIA.items() if k not in ("metaraminol", "angiotensin_ii")}

INOTROPES = ("dobutamine", "milrinone", "levosimendan")
VASOPRESSORS_WITHOUT_FACTOR = ("terlipressin", "methylene_blue")

# Salt forms charted under their own drug key: (base drug, mg base per mg charted). SOFA-2 footnote i:
# 1 mg base = 2 mg bitartrate monohydrate = 1.89 mg anhydrous bitartrate = 1.22 mg hydrochloride.
SALTS: dict[str, tuple[str, float]] = {
    "noradrenaline_tartrate": ("noradrenaline", 0.5),
    "noradrenaline_bitartrate_monohydrate": ("noradrenaline", 0.5),
    "noradrenaline_bitartrate": ("noradrenaline", 1.0 / 1.89),
    "noradrenaline_hydrochloride": ("noradrenaline", 1.0 / 1.22),
}

VASOACTIVE_ALL = tuple(NE_FACTORS_GORADIA) + INOTROPES + VASOPRESSORS_WITHOUT_FACTOR
WEIGHT_RULES = ("d5", "measured", "as_charted")


def canonical_drug(key: str) -> tuple[str, float]:
    """Base drug key and the base-per-charted factor (1.0 for base forms)."""
    return SALTS.get(key, (key, 1.0))


def is_vasoactive(key: str) -> bool:
    return canonical_drug(key)[0] in VASOACTIVE_ALL


def rate_unit_known(unit: str) -> bool:
    """Whether the engine can read a rate unit. The units of the vasoactive drugs in
    items.DRUGS are all known."""
    return unit in UNITS_PER_MIN or unit in PER_KG_UNITS or unit in ABS_UNITS


def weight_array(w: Weights, grid: MinuteGrid, rule: str) -> np.ndarray:
    """Per-minute weight (kg). "d5": the admission weight until a measured weight is charted (from the later of
    its event and available times). "measured": the latest measured weight in the view, throughout (the "d5" weight where none).
    NaN where no weight is known."""
    d5 = np.full(grid.n, np.nan)
    if w.admission is not None:
        d5[:] = w.admission
    for event, avail, kg, _ in sorted(w.measured, key=lambda m: (max(m[0], m[1]), m[0])):
        if max(event, avail) <= grid.end:
            d5[grid.index(max(event, avail)) :] = kg
    if rule == "measured":
        m = w.latest_measured()
        if m is not None:
            return np.full(grid.n, m[0])
    return d5


def per_kg_value(seg: Segment, salt: float, d5: Any, div: Any, rule: str = "d5") -> Any:
    """Dose of one segment in ug/kg/min of base (units/min for unit-dosed drugs).

    Under "d5" and "measured" a per-kg rate is turned into an absolute dose with the pump's weight
    (weight_used_kg; the "d5" weight when not charted) and divided by `div`. Under "as_charted" the charted per-kg
    rate is kept. An absolute rate (ug/min, mg/h) is divided by `div`. NaN where a needed weight is unknown.
    None for a rate unit the engine does not know (rate_unit_known is False).
    """
    if seg.unit in UNITS_PER_MIN:
        return seg.rate * UNITS_PER_MIN[seg.unit]
    if seg.unit in PER_KG_UNITS:
        charted = seg.rate * PER_KG_UNITS[seg.unit] * salt
        if rule == "as_charted":
            return charted
        used = np.asarray(seg.weight_used if seg.weight_used else d5, dtype=float)
        with np.errstate(invalid="ignore", divide="ignore"):
            ratio = used / np.asarray(div, dtype=float)
        return charted * np.where(np.isfinite(ratio), ratio, 1.0)
    if seg.unit in ABS_UNITS:
        abs_ug_min = seg.rate * ABS_UNITS[seg.unit] * salt
        with np.errstate(invalid="ignore", divide="ignore"):
            out = abs_ug_min / np.asarray(div, dtype=float)
        return np.where(np.isfinite(out), out, np.nan)
    return None


def dose_arrays(ctx: Ctx, grid: MinuteGrid, at: pd.Timestamp, rule: str = "d5", convert_salts: bool = True) -> dict[str, np.ndarray]:
    """Per-minute dose of each vasoactive drug on the grid (ug/kg/min of base; vasopressin units/min).
    NaN marks minutes where the agent runs but its dose cannot be expressed per kg: an absolute rate with no
    weight charted, or a rate unit the engine does not know. With convert_salts=False a
    salt-labelled dose is read as base (the alternative to SOFA-2 footnote i)."""
    if rule not in WEIGHT_RULES:
        raise ValueError(f"unknown weight rule {rule!r}")

    def build() -> dict[str, np.ndarray]:
        w = weights(ctx, at)
        d5 = weight_array(w, grid, "d5")
        div = weight_array(w, grid, "measured" if rule == "measured" else "d5")
        segs = [s for s in infusion_segments(ctx, at) if is_vasoactive(s.drug) and (s.end is None or s.end > grid.g0)]
        by_drug: dict[str, list[Segment]] = {}
        for s in segs:
            by_drug.setdefault(canonical_drug(s.drug)[0], []).append(s)

        def value(seg: Segment, i0: int, i1: int) -> Any:
            salt = canonical_drug(seg.drug)[1] if convert_salts else 1.0
            v = per_kg_value(seg, salt, d5[i0:i1], div[i0:i1], rule)
            return np.nan if v is None else v  # unknown rate unit: running, dose not known

        return {drug: grid.fill(items, value) for drug, items in by_drug.items()}

    return ctx.memo(("dose_arrays", grid.g0, grid.end, at, rule, convert_salts), build)


# ---------------------------------------------------------------------------
# Noradrenaline-equivalent dose at T
# ---------------------------------------------------------------------------


def dose_at(seg: Segment, t: pd.Timestamp, w: Weights, rule: str = "d5") -> float | None:
    """Dose of one segment at t in ug/kg/min of base (units/min for vasopressin) under a weight rule."""
    salt = canonical_drug(seg.drug)[1]
    d5 = w.d5(t)
    div = d5
    if rule == "measured":
        m = w.latest_measured()
        div = m[0] if m else d5
    v = per_kg_value(seg, salt, np.nan if d5 is None else d5, np.nan if div is None else div, rule)
    if v is None:
        return None
    f = float(np.asarray(v))
    return None if np.isnan(f) else f


def running_vasoactives(ctx: Ctx, t: pd.Timestamp) -> dict[str, Segment]:
    """Vasoactive infusions running at t, one per base drug (the segment started last wins)."""
    live = latest_active_segments(infusion_segments(ctx, t), t, lambda drug: canonical_drug(drug)[0])
    return {drug: s for drug, s in live.items() if is_vasoactive(s.drug) and s.rate > 0}


def ne_total(running: dict[str, Segment], t: pd.Timestamp, w: Weights, rule: str, factors: dict[str, float]) -> tuple[float | None, list[str]]:
    tot, missing = 0.0, []
    for drug, s in running.items():
        if drug not in factors:
            continue
        d = dose_at(s, t, w, rule)
        if d is None:
            missing.append(drug)
            continue
        tot += factors[drug] * d
    return (None if missing else tot), missing


def noradrenaline_equivalent(view: StayView, at: Any = None, *, tolerance: float = 0.01) -> Answer:
    """Noradrenaline-equivalent dose (ug/kg/min) of the vasopressor infusions running at T (Goradia 2021).

    Weight by the "d5" rule (the admission weight until a measured weight is charted); measured-weight and as-charted alternatives (weight_choice). Metaraminol or
    angiotensin II running: mimic-code formula alternative (definition_disagreement). A vasopressor without a
    published factor: judgement_input. Alternatives within `tolerance` of the default count as equal.
    """
    t = eval_time(view, at)
    ctx = Ctx(view)
    w = weights(ctx, t)
    running = running_vasoactives(ctx, t)
    default, missing = ne_total(running, t, w, "d5", NE_FACTORS_GORADIA)
    agents = {}
    for drug, s in running.items():
        d = dose_at(s, t, w, "d5")
        f = NE_FACTORS_GORADIA.get(drug)
        agents[drug] = {
            "row_id": s.row_id,
            "drug_key": s.drug,
            "rate": s.rate,
            "rate_unit": s.unit,
            "weight_used_kg": s.weight_used,
            "started": iso(s.start),
            "dose": None if d is None else round(d, 4),
            "dose_unit": "U/min" if drug == "vasopressin" else "ug/kg/min",
            "factor": f,
            "contribution": None if d is None or f is None else round(f * d, 4),
        }
    unknown = sorted(d for d in running if d in VASOPRESSORS_WITHOUT_FACTOR)
    components = {
        "unit": "ug/kg/min",
        "agents": agents,
        "inotropes_not_counted": sorted(d for d in running if d in INOTROPES),
        "agents_without_factor": unknown,
        "weight_d5_kg": w.d5(t),
        "weight_measured_kg": (w.latest_measured() or (None,))[0],
        "row_ids": sorted(s.row_id for s in running.values()),
    }
    if default is None:
        unknown_units = {d: running[d].unit for d in missing if not rate_unit_known(running[d].unit)}
        return resolve(
            "noradrenaline_equivalent",
            t,
            Alternative("goradia_2021:weight_d5", None),
            [],
            components={**components, "unconvertible_agents": missing, "unknown_rate_units": unknown_units},
            extra_reasons=["judgement_input"] if unknown else [],
            note=(
                "A rate unit is not recognised, so the dose cannot be converted."
                if unknown_units
                else "No weight is charted, so an absolute dose cannot be expressed per kg."
            ),
        )
    value = round(default, 4)
    others: list[Alternative] = []
    for rule in ("measured", "as_charted"):
        v, _ = ne_total(running, t, w, rule, NE_FACTORS_GORADIA)
        if v is not None:
            others.append(Alternative(f"weight:{rule}", round(v, 4), "weight_choice"))
    if any(d in running for d in ("metaraminol", "angiotensin_ii")):
        v, _ = ne_total(running, t, w, "d5", NE_FACTORS_MIMIC)
        if v is not None:
            others.append(Alternative("formula:mimic_code_ned", round(v, 4), "definition_disagreement"))
    return resolve(
        "noradrenaline_equivalent",
        t,
        Alternative("goradia_2021:weight_d5", value),
        prune_numeric(value, others, tolerance),
        components=components,
        extra_reasons=["judgement_input"] if unknown else [],
        note="Goradia 2021 noradrenaline equivalents of infusions running at T; per kg of the latest measured weight charted by T, else the admission weight.",
    )
