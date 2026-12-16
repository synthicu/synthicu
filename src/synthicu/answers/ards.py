"""ARDS at T: the Berlin definition (2012) and the global definition (2023), each as a category.

Source: the Berlin definition (ARDS Definition Task Force 2012) and the global definition (Matthay 2024), read for
their criteria and their ambiguities. The choices this build makes are listed below. Synthetic data.
Clinically unreviewed.

- Oxygenation: the latest arterial gas in (T - 24 h, T] with a FiO2 charted in the hour before it (as `pf_ratio`
  reads it), with the device and the end-expiratory pressure of the gas's minute: the latest PEEP, CPAP or NIV EPAP
  (or HFNC flow) charted in the hour before the gas. The global definition uses the SpO2/FiO2 ratio (SpO2 97% or
  less) only when no gas is paired in the window.
- Imaging, origin and timing are read from the visible chart: a chest image reported by T must have shown
  bilateral opacities at some time in the stay (this suite's convention). Anything the chart cannot settle is a boundary flag. The answers never read the
  hidden diagnosis or the team's charted condition `ards`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from synthicu import units
from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    HOUR,
    Ctx,
    PfPair,
    device_at,
    eval_time,
    fio2_before,
    iso,
    item_rows,
    le,
    patient_info,
    pf_pairs,
    spo2_isolated_drops,
    text,
)
from synthicu.record.view import StayView

LOOKBACK = pd.Timedelta(hours=24)  # P/F, as pf_ratio
SF_LOOKBACK = pd.Timedelta(hours=4)  # S/F, as sf_ratio
TIMING_WINDOW = pd.Timedelta(days=7)  # timing: the first week of the stay
CHEST_MODALITIES = ("cxr", "ct_chest")
NOT_FULLY_EXPLAINED_BY = ("effusion", "atelectasis", "unilateral_opacity")  # Berlin and global definitions: effusions, collapse
PRESSURE_ITEM = {"invasive_ventilation": "peep", "cpap": "cpap", "niv": "niv_epap", "hfnc": "hfnc_flow"}
RANK = {"none": 0, "non_intubated": 1, "mild": 1, "moderate": 2, "severe": 3}
BERLIN = ("none", "mild", "moderate", "severe")
GLOBAL = ("none", "mild", "moderate", "severe", "non_intubated")


def pf_category(pf_mmhg: float) -> str:
    """Berlin and global P/F bands in mmHg: severe <= 100 < moderate <= 200 < mild <= 300 < none."""
    return "severe" if le(pf_mmhg, 100) else "moderate" if le(pf_mmhg, 200) else "mild" if le(pf_mmhg, 300) else "none"


def pf_category_kpa(pf_kpa: float) -> str:
    """The kPa bands for Berlin: 13.3, 26.7 and 40.0 kPa (rounded from 100, 200 and 300 mmHg)."""
    return "severe" if le(pf_kpa, 13.3) else "moderate" if le(pf_kpa, 26.7) else "mild" if le(pf_kpa, 40.0) else "none"


def sf_category(sf: float) -> str:
    """Global S/F bands for an intubated patient: severe <= 148 < moderate <= 235 < mild <= 315 < none."""
    return "severe" if le(sf, 148) else "moderate" if le(sf, 235) else "mild" if le(sf, 315) else "none"


def estimated_fio2(flow_l_min: float) -> float:
    """Global definition footnote: FiO2 = 0.21 + 0.03 x oxygen flow (L/min), for low-flow oxygen."""
    return 0.21 + 0.03 * flow_l_min


# ---------------------------------------------------------------------------
# Readings
# ---------------------------------------------------------------------------


@dataclass
class Reading:
    kind: str  # "pf" | "sf"
    value: float  # P/F in mmHg or S/F
    time: pd.Timestamp
    device: str | None
    pressure: float | None  # PEEP, CPAP or EPAP in cmH2O, or the HFNC flow in L/min
    detail: dict = field(default_factory=dict)
    implausible: bool = False


def pressure_at(ctx: Ctx, device: str | None, t: pd.Timestamp) -> float | None:
    """The latest PEEP (CPAP, NIV EPAP or HFNC flow for those devices) charted in [t - 1 h, t] (the hour of the
    FiO2 pairing, both ends included)."""
    key = PRESSURE_ITEM.get(device or "")
    if key is None:
        return None
    rows = item_rows(ctx, key, t, t - HOUR - pd.Timedelta(1))
    return None if rows.empty else float(rows["value_num"].iloc[-1])


def pf_reading(ctx: Ctx, p: PfPair) -> Reading:
    pressure = pressure_at(ctx, p.device, p.gas.time)
    return Reading("pf", p.pf_mmhg, p.gas.time, p.device, pressure, {**p.summary(), "pressure": pressure}, p.implausible is not None)


def sf_reading(ctx: Ctx, t: pd.Timestamp) -> Reading | None:
    """The latest SpO2 of 97% or less in (T - 4 h, T] with a FiO2 charted in the hour before it."""
    return next(sf_readings(ctx, t), None)


def sf_readings(ctx: Ctx, t: pd.Timestamp):
    """Each SpO2 of 97% or less in (T - 4 h, T] with a FiO2 charted in the hour before it, latest first."""
    df = item_rows(ctx, "spo2", t, t - SF_LOOKBACK)
    drops = spo2_isolated_drops(ctx, t)
    for r in reversed(list(df.itertuples())):
        spo2 = float(r.value_num)
        if spo2 > 97:
            continue
        rt = pd.Timestamp(r.event_time)
        f = fio2_before(ctx, rt)
        if f is None:
            continue
        dev = device_at(ctx, rt)
        pressure = pressure_at(ctx, dev, rt)
        detail = {"spo2": spo2, "spo2_row_id": text(r.row_id), "spo2_time": iso(rt), "fio2": f.value, "fio2_row_id": f.row_id, "sf": round(spo2 / f.value, 1),
                  "device": dev, "pressure": pressure}
        yield Reading("sf", spo2 / f.value, rt, dev, pressure, detail, text(r.row_id) in drops)


# ---------------------------------------------------------------------------
# Settings that changed shortly before a reading (Matthay 2024: at least 30 min after a change)
# ---------------------------------------------------------------------------

STABLE_AFTER = pd.Timedelta(minutes=30)  # Matthay 2024, Table 1 footnote: at least 30 min after a change
SETTING_ITEMS = ("fio2", "peep", "cpap", "niv_epap", "hfnc_flow")


def setting_changes(ctx: Ctx, t: pd.Timestamp) -> list[pd.Timestamp]:
    """Times at or before t at which a setting changed: a FiO2, PEEP, CPAP, NIV EPAP or HFNC flow charted with a value
    other than the one charted before it (the first value and a re-entry of the same value are not changes), and the
    start or end of a prone session."""

    def build() -> list[pd.Timestamp]:
        out: list[pd.Timestamp] = []
        for key in SETTING_ITEMS:
            rows = item_rows(ctx, key, t)
            prev = None
            for r in rows.itertuples():
                v = float(r.value_num)
                if prev is not None and abs(v - prev) > 1e-9:
                    out.append(pd.Timestamp(r.event_time))
                prev = v
        pr = ctx.table("procedures")
        if not pr.empty:
            pr = pr[pr["procedure_key"].astype("string").fillna("") == "prone_session"]
            for r in pr.itertuples():
                for x in (r.start_time, r.end_time):
                    if not pd.isna(x) and pd.Timestamp(x) <= t:
                        out.append(pd.Timestamp(x))
        return sorted(out)

    return ctx.memo(("ards_setting_changes", t), build)


def change_before(ctx: Ctx, t: pd.Timestamp, x: pd.Timestamp) -> pd.Timestamp | None:
    """The latest setting change in the 30 min before a reading at x (x - 30 min, x], or None when the reading is
    stable."""
    hits = [c for c in setting_changes(ctx, t) if x - STABLE_AFTER < c <= x]
    return hits[-1] if hits else None


# ---------------------------------------------------------------------------
# Categories of one reading
# ---------------------------------------------------------------------------


@dataclass
class Graded:
    category: str
    others: list[tuple[str, str, str]] = field(default_factory=list)  # (rule, category, reason)


def berlin_of(r: Reading) -> Graded:
    """Berlin oxygenation category of a P/F reading. Moderate and severe need PEEP of 5 or more on invasive
    ventilation; CPAP or NIV of 5 or more qualifies for mild only."""
    grade = pf_category(r.value)
    kpa = pf_category_kpa(r.value / units.MMHG_PER_KPA)
    if r.device == "invasive_ventilation" or r.device in ("cpap", "niv"):
        if r.pressure is None:
            g = grade if r.device == "invasive_ventilation" or grade in ("none", "mild") else "none"
            return Graded("none", [("pressure_not_charted:assume_5_or_more", g, "missing_data_rule")])
        if r.pressure < 5:
            return Graded("none")
        out = Graded(grade)
        if r.device != "invasive_ventilation" and grade in ("moderate", "severe"):
            out = Graded("none", [("non_invasive_pressure_graded_by_pf", grade, "definition_disagreement")])
        if kpa != grade:
            k = kpa if r.device == "invasive_ventilation" or kpa in ("none", "mild") else "none"
            out.others.append(("pf_table:kpa", k, "definition_disagreement"))
        return out
    return Graded("none")


def global_of(r: Reading) -> Graded:
    """Global category of a P/F or S/F reading: intubated with PEEP of 5 or more is graded; HFNC of 30 L/min
    or more, or CPAP or NIV of 5 or more, is the ungraded non-intubated category."""
    meets = le(r.value, 300) if r.kind == "pf" else le(r.value, 315)
    if r.device == "invasive_ventilation":
        grade = pf_category(r.value) if r.kind == "pf" else sf_category(r.value)
        if r.pressure is None:
            return Graded("none", [("pressure_not_charted:assume_5_or_more", grade, "missing_data_rule")])
        return Graded(grade if r.pressure >= 5 else "none")
    if r.device in ("hfnc", "cpap", "niv"):
        need = 30.0 if r.device == "hfnc" else 5.0
        cat = "non_intubated" if meets else "none"
        if r.pressure is None:
            return Graded("none", [("pressure_not_charted:assume_enough", cat, "missing_data_rule")])
        return Graded(cat if r.pressure >= need else "none")
    return Graded("none")


# ---------------------------------------------------------------------------
# Imaging, origin and timing
# ---------------------------------------------------------------------------


def _findings(x: Any) -> set[str]:
    return {f.strip() for f in text(x).split(";") if f.strip()}


def chest_images(ctx: Ctx, t: pd.Timestamp) -> list[tuple[pd.Timestamp, str, set[str]]]:
    im = ctx.table("imaging_reports")
    if im.empty:
        return []
    im = im[im["modality"].astype("string").fillna("").isin(CHEST_MODALITIES) & (im["event_time"] <= t)]
    return sorted((pd.Timestamp(r.event_time), text(r.row_id), _findings(r.coded_findings)) for r in im.itertuples())


@dataclass
class Clinical:
    met: bool  # the chart supports the criteria other than oxygenation
    flags: list[tuple[str, str]]  # (rule, reason): a criterion the chart cannot settle; its alternative is "none"
    missing: bool  # no chest image: the alternative is the oxygenation category
    detail: dict


def clinical_criteria(ctx: Ctx, t: pd.Timestamp) -> Clinical:
    """Imaging, origin and timing as the visible chart shows them. Imaging: any chest image
    of the stay reported by T that codes bilateral opacities; the latest such image is read for its other
    findings."""
    images = chest_images(ctx, t)
    detail: dict[str, Any] = {}
    if not images:
        detail["imaging"] = "no chest image by T"
        return Clinical(False, [], True, detail)
    bilateral = [i for i in images if "bilateral_opacities" in i[2]]
    if not bilateral:
        when, rid, found = images[-1]
        detail["imaging"] = {"row_id": rid, "time": iso(when), "findings": sorted(found), "bilateral_opacities_reported": False}
        return Clinical(False, [], False, detail)
    when, rid, found = bilateral[-1]
    detail["imaging"] = {"row_id": rid, "time": iso(when), "findings": sorted(found), "bilateral_opacities_reported": True}
    if images[-1][1] != rid:
        detail["imaging"]["later_image_without_bilateral_opacities"] = images[-1][1]
    flags: list[tuple[str, str]] = []
    if found & set(NOT_FULLY_EXPLAINED_BY):
        flags.append(("imaging:opacities_may_be_explained_by_" + "_or_".join(sorted(found & set(NOT_FULLY_EXPLAINED_BY))), "judgement_input"))
    if heart_failure_charted(ctx, t):
        detail["heart_failure"] = True
        flags.append(("origin:cardiac_failure_may_explain", "judgement_input"))
    admit = ctx.view.admit_time
    first = bilateral[0]
    if admit is not None and not pd.isna(admit) and first[0] - pd.Timestamp(admit) > TIMING_WINDOW:
        detail["first_bilateral_image_days_after_admission"] = round((first[0] - pd.Timestamp(admit)) / pd.Timedelta(days=1), 1)
        flags.append(("timing:insult_not_known", "judgement_input"))
    return Clinical(True, flags, False, detail)


def heart_failure_charted(ctx: Ctx, t: pd.Timestamp) -> bool:
    if "heart_failure" in patient_info(ctx).comorbidities:
        return True
    c = ctx.table("conditions")
    if c.empty:
        return False
    c = c[(c["condition_key"].astype("string").fillna("") == "heart_failure") & (c["event_time"] <= t)]
    return len(c) > 0


# ---------------------------------------------------------------------------
# The two answers
# ---------------------------------------------------------------------------


def _answer(name: str, view: StayView, at: Any, definition: str) -> Answer:
    t = eval_time(view, at)
    ctx = Ctx(view)
    grade = berlin_of if definition == "berlin" else global_of
    pairs = pf_pairs(ctx, t, t - LOOKBACK)
    sf = sf_reading(ctx, t) if definition == "global" else None
    rule = f"{definition}:latest_gas:peep_of_its_minute"
    note = "ARDS, Berlin 2012." if definition == "berlin" else "ARDS, global definition 2023 (Matthay 2024)."
    components: dict[str, Any] = {"definition": definition}
    reading: Reading | None = pf_reading(ctx, pairs[-1]) if pairs else None
    if reading is None and sf is not None:
        reading = sf
        rule = f"{definition}:latest_sf:no_gas_in_24h"
    if reading is None:
        dev = device_at(ctx, t)
        components["device"] = dev
        supported = dev in ("invasive_ventilation", "cpap", "niv") or (definition == "global" and dev == "hfnc")
        if supported:
            return resolve(name, t, Alternative(rule, None), [], components=components, note=note + " No oxygenation reading on the support.")
        return resolve(name, t, Alternative(rule, "none"), [], components=components, note=note + " Not on the support that the definition requires.")
    g = grade(reading)
    components["reading"] = {"kind": reading.kind, "value": round(reading.value, 1), **reading.detail}
    components["oxygenation"] = g.category
    clinical = clinical_criteria(ctx, t)
    components.update(clinical.detail)

    def final(cat: str) -> str:
        return cat if clinical.met else "none"

    # Each alternative is kept first as its oxygenation category (None: cannot tell), before the imaging, origin and
    # timing criteria are applied, so that a missing image can be assumed for every one of them.
    raw: list[tuple[str, str | None, str]] = list(g.others)
    margin: dict[str, Any] = {}
    extra: list[str] = []
    if reading.implausible:
        extra.append("judgement_input")
        if reading.kind == "pf":
            prev = [p for p in pairs[:-1] if p.implausible is None]
            raw.append(("exclude_implausible_gas:previous_gas", grade(pf_reading(ctx, prev[-1])).category if prev else None, "judgement_input"))
        else:
            raw.append(("exclude_probe_off_reading", None, "judgement_input"))
    if reading.kind == "pf":
        worst = max((grade(pf_reading(ctx, p)).category for p in pairs), key=lambda c: RANK[c])
        components["worst_in_24h"] = worst
        if RANK[worst] > RANK[g.category]:
            raw.append(("worst_reading_in_24h", worst, "definition_disagreement"))
        if definition == "global":
            s = sf_reading(ctx, t)
            if s is not None:
                components["sf_reading"] = s.detail
                raw.append(("sf_ratio_reading", global_of(s).category, "definition_disagreement"))
    if definition == "global":
        # Global definition: a reading less than 30 min after a setting change is a
        # judgement input; the alternative is the latest reading taken 30 min or more after the last change.
        changed = change_before(ctx, t, reading.time)
        if changed is not None:
            components["setting_change_within_30_min"] = iso(changed)
            if reading.kind == "pf":
                earlier = (pf_reading(ctx, p) for p in reversed(pairs) if p.gas.time < reading.time)
            else:
                earlier = (x for x in sf_readings(ctx, t) if x.time < reading.time)
            stable = next((x for x in earlier if change_before(ctx, t, x.time) is None), None)
            components["latest_stable_reading"] = None if stable is None else {"kind": stable.kind, "time": iso(stable.time), "value": round(stable.value, 1)}
            raw.append(("global:latest_reading_30_min_after_a_change", None if stable is None else global_of(stable).category, "judgement_input"))
    value = final(g.category)
    others: list[Alternative] = [Alternative(r, None if c is None else final(c), reason) for r, c, reason in raw]
    if g.category != "none" or any(c not in (None, "none") for _, c, _ in raw):
        if clinical.missing:
            others.append(Alternative("imaging:no_chest_image:assume_bilateral", g.category, "missing_data_rule"))
            # With the image missing too, every other reading of the oxygenation is also read with the image assumed:
            # a missing image must not remove an alternative that would stand if the image were present (the
            # pressure, NIV, S/F, worst-gas, margin and stable-reading alternatives alike).
            for r, c, reason in raw:
                if c is not None and c != g.category:
                    others.append(Alternative(f"{r}+imaging:no_chest_image:assume_bilateral", c, reason))
                    others.append(Alternative(f"imaging:no_chest_image:assume_bilateral+{r}", c, "missing_data_rule"))
        for r, reason in clinical.flags:
            others.append(Alternative(r, "none", reason))
    return resolve(name, t, Alternative(rule, value), others, components=components, margin=margin, extra_reasons=extra, note=note)


def ards_berlin(view: StayView, at: Any = None) -> Answer:
    """ARDS by the Berlin definition (2012) at T: none, mild, moderate or severe (ARDS Definition Task Force 2012).

    The P/F of the latest arterial gas in (T - 24 h, T] with a FiO2 in the hour before it, in mmHg, with the PEEP
    charted in the hour before the gas. Mild needs PEEP or CPAP of 5 or more; moderate and severe need PEEP of 5 or
    more on invasive ventilation. A chest image of the stay must have reported bilateral opacities by T.
    Boundary flags: the kPa table, the worst gas of 24 h, a pressure not charted, NIV with a P/F of 200 or less,
    findings or a history that may explain the opacities, an unknown insult and an implausible gas."""
    return _answer("ards_berlin", view, at, "berlin")


def ards_global(view: StayView, at: Any = None) -> Answer:
    """ARDS by the global definition (2023) at T: none, mild, moderate, severe, or non_intubated (that category has
    no grades) (Matthay 2024).

    Intubated with PEEP of 5 or more: graded by P/F, or by S/F (SpO2 97% or less) when no gas is paired in 24 h.
    HFNC of 30 L/min or more, or CPAP or NIV of 5 or more, with P/F 300 or less or S/F 315 or less: non_intubated.
    The resource-limited category is not computed. Imaging, origin and timing as for Berlin."""
    return _answer("ards_global", view, at, "global")


__all__ = ["ards_berlin", "ards_global", "pf_category", "pf_category_kpa", "sf_category", "estimated_fio2", "BERLIN", "GLOBAL"]
