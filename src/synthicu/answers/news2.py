"""NEWS2 (Royal College of Physicians 2017) at T from the latest value of each reading.

Source: the RCP's NEWS2 chart and clinical response, read for their table and their ambiguities. The choices
this build makes are listed below.
Synthetic data. Clinically unreviewed.

- The score takes the latest value in (T - 24 h, T] of each of the six readings: respiration rate, SpO2, systolic
  pressure, pulse, temperature and consciousness. The age of a reading is not flagged.
- Air or oxygen comes from the device in force at the SpO2 reading. A device with a FiO2 of 0.21
  charted in the hour before is air.
- SpO2 Scale 2 needs a documented order: an oxygen prescription in force at the SpO2 reading whose target is an
  SpO2 of 88 to 92%. Without one, Scale 1.
- No score for a patient on invasive ventilation at T or one under 16 (NEWS2 is not designed for them):
  the value is none, codified.
- A value between two grid points is scored after rounding half up, as charted, without the other grid point as an
  alternative (no threshold margin).
- Boundary items: confusion that may not be new; a reading that looks like an
  unflagged artefact; arterial and non-invasive pressures at one minute that score differently; no device
  known.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import (
    EPS,
    Ctx,
    device_at,
    eval_time,
    fio2_before,
    iso,
    le,
    map_isolated_drops,
    oxygen_flow_after_device_row,
    patient_info,
    spo2_isolated_drops,
    text,
)
from synthicu.record.view import StayView

LOOKBACK = pd.Timedelta(hours=24)  # the latest value of each reading in (T - 24 h, T]
VITAL_KEYS = {"rr": ("rr",), "spo2": ("spo2",), "sbp": ("sbp_art", "sbp_nibp"), "hr": ("hr",), "temp": ("temp",)}
GCS_KEYS = ("gcs_total", "gcs_eye", "gcs_verbal", "gcs_motor")
PARAMETERS = ("rr", "spo2", "sbp", "hr", "temp", "consciousness")
SCALE2_TARGET = (88.0, 92.0)
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:to|-|–)\s*(\d+(?:\.\d+)?)")


# ---------------------------------------------------------------------------
# The NEWS2 scoring table. Each takes a value on the chart's grid (whole numbers; 0.1 degree for temperature).
# ---------------------------------------------------------------------------


def rr_points(v: float) -> int:
    return 3 if le(v, 8) else 1 if le(v, 11) else 0 if le(v, 20) else 2 if le(v, 24) else 3


def spo2_scale1_points(v: float) -> int:
    return 3 if le(v, 91) else 2 if le(v, 93) else 1 if le(v, 95) else 0


def spo2_scale2_points(v: float, oxygen: bool) -> int:
    if le(v, 83):
        return 3
    if le(v, 85):
        return 2
    if le(v, 87):
        return 1
    if le(v, 92) or not oxygen:
        return 0
    return 1 if le(v, 94) else 2 if le(v, 96) else 3


def sbp_points(v: float) -> int:
    return 3 if le(v, 90) else 2 if le(v, 100) else 1 if le(v, 110) else 0 if le(v, 219) else 3


def pulse_points(v: float) -> int:
    return 3 if le(v, 40) else 1 if le(v, 50) else 0 if le(v, 90) else 1 if le(v, 110) else 2 if le(v, 130) else 3


def temp_points(v: float) -> int:
    return 3 if le(v, 35.0) else 1 if le(v, 36.0) else 0 if le(v, 38.0) else 1 if le(v, 39.0) else 2


GRID = {"rr": 1.0, "spo2": 1.0, "sbp": 1.0, "hr": 1.0, "temp": 0.1}


def banded(value: float, step: float, points: Callable[[float], int]) -> tuple[int, list[int]]:
    """Points of a value and the points of other readings of it. A value on the chart's grid has one reading. A
    value between two grid points (a rate of 11.5, 38.05 degrees) is scored after rounding half up, and the
    grid points either side are its other readings."""
    q = round(value / step, 6)  # 38.05 / 0.1 is 380.49999999999994 in binary
    if abs(q - round(q)) < 1e-6:
        return points(round(round(q) * step, 1)), []
    lo, hi = round(math.floor(q) * step, 1), round(math.ceil(q) * step, 1)
    default = points(round(math.floor(q + 0.5) * step, 1))
    return default, sorted({points(lo), points(hi)} - {default})


def risk_band(total: int, red: bool) -> str:
    """NEWS2 clinical risk: low, low_medium (a single parameter scores 3), medium (5 or 6) or high (7 or more)."""
    if total >= 7:
        return "high"
    if total >= 5:
        return "medium"
    return "low_medium" if red else "low"


# ---------------------------------------------------------------------------
# Reading the chart
# ---------------------------------------------------------------------------


@dataclass
class Reading:
    value: float
    item_key: str
    row_id: str
    time: pd.Timestamp


def _rows_at(ctx: Ctx, key: str, m_ns: int, numeric: bool = True) -> list[tuple[float | None, str, str]]:
    """(value_num, value_text, row_id) of one item's usable rows charted at one minute (artefact comments dropped)."""
    a = ctx.arrays(key, numeric=numeric)
    lo = int(np.searchsorted(a.t, m_ns, side="left"))
    hi = int(np.searchsorted(a.t, m_ns, side="right"))
    return [(None if np.isnan(a.v[i]) else float(a.v[i]), a.txt[i], a.rid[i]) for i in range(lo, hi)]


def _minutes(ctx: Ctx, keys: tuple[str, ...], start: pd.Timestamp, at: pd.Timestamp, numeric: bool = True) -> set[int]:
    out: set[int] = set()
    for k in keys:
        a = ctx.arrays(k, numeric=numeric)
        lo, hi = a.span(at, start)
        out.update(int(x) for x in a.t[lo:hi])
    return out


@dataclass
class Consciousness:
    alert: bool
    source: str
    row_ids: list[str]
    confusion_only: bool = False  # E4 V4 M6 with no positive CAM-ICU: confusion that may not be new


def consciousness_at(ctx: Ctx, m_ns: int) -> Consciousness | None:
    """Alert or CVPU from the rows charted at one minute. A GCS of 15 is alert and below 15 is CVPU;
    with the verbal part "T" the patient is alert when the eyes score 4 and the motor part 6. A positive CAM-ICU
    is new confusion (CVPU) whatever the GCS. With no GCS, a RASS of 0 or above is alert and -1 or below is CVPU.
    None when the minute holds none of these."""
    cam = [txt.lower() for _, txt, _ in _rows_at(ctx, "cam_icu", m_ns, numeric=False)]
    cam_rows = [rid for _, _, rid in _rows_at(ctx, "cam_icu", m_ns, numeric=False)]
    cam_positive = "positive" in cam
    parts: dict[str, tuple[float | None, str, str]] = {}
    for k in GCS_KEYS:
        rows = _rows_at(ctx, k, m_ns, numeric=False)
        if rows:
            parts[k] = rows[-1]
    rows = [p[2] for p in parts.values()]
    if parts:
        eye, motor = (parts.get(k, (None, "", ""))[0] for k in ("gcs_eye", "gcs_motor"))
        vnum, vtxt, _ = parts.get("gcs_verbal", (None, "", ""))
        tnum, ttxt, _ = parts.get("gcs_total", (None, "", ""))
        m = re.match(r"^\s*(\d+)\s*T\s*$", ttxt or "", re.IGNORECASE)
        if (vtxt or "").strip().upper() == "T" or m:
            em = int(eye + motor) if eye is not None and motor is not None else (int(m.group(1)) if m else None)
            if em is not None:
                return Consciousness(em == 10 and not cam_positive, "gcs_verbal_t", rows + cam_rows)
        else:
            total = tnum if tnum is not None else (eye + vnum + motor if None not in (eye, vnum, motor) else None)
            if total is not None:
                confusion = (not cam_positive) and eye == 4 and vnum == 4 and motor == 6
                return Consciousness(abs(total - 15) < EPS and not cam_positive, "gcs", rows + cam_rows, confusion)
    rass = _rows_at(ctx, "rass", m_ns)
    if rass:
        alert = rass[-1][0] >= 0 and not cam_positive
        return Consciousness(alert, "rass", [rass[-1][2]] + cam_rows)
    if cam_positive:
        return Consciousness(False, "cam_icu", cam_rows)
    return None


def latest_vital_key(ctx: Ctx, key: str, at: pd.Timestamp, start: pd.Timestamp) -> Reading | None:
    """The latest usable reading of one item in (start, at]; rows with an artefact comment are not used."""
    a = ctx.arrays(key)
    lo, hi = a.span(at, start)
    return Reading(float(a.v[hi - 1]), key, a.rid[hi - 1], pd.Timestamp(int(a.t[hi - 1]))) if hi > lo else None


def latest_vital(ctx: Ctx, name: str, at: pd.Timestamp, start: pd.Timestamp) -> Reading | None:
    """The latest reading of a parameter in (start, at]; for the systolic pressure the arterial reading wins at a
    minute that has both."""
    best: Reading | None = None
    for key in VITAL_KEYS[name]:
        a = ctx.arrays(key)
        lo, hi = a.span(at, start)
        if hi > lo and (best is None or int(a.t[hi - 1]) > best.time.value):
            best = Reading(float(a.v[hi - 1]), key, a.rid[hi - 1], pd.Timestamp(int(a.t[hi - 1])))
    return best


def latest_consciousness(ctx: Ctx, at: pd.Timestamp, start: pd.Timestamp) -> tuple[Consciousness, pd.Timestamp] | None:
    for m in sorted(_minutes(ctx, (*GCS_KEYS, "rass", "cam_icu"), start, at, numeric=False), reverse=True):
        c = consciousness_at(ctx, m)
        if c is not None:
            return c, pd.Timestamp(m)
    return None


@dataclass
class Oxygen:
    oxygen: bool
    device: str | None
    detail: dict = field(default_factory=dict)
    device_unknown: bool = False  # no device row and no airway procedure: missing_data_rule


def oxygen_at(ctx: Ctx, t: pd.Timestamp) -> Oxygen:
    """Air or oxygen at a reading: the device in force. A device is oxygen unless the FiO2
    charted in the hour before is 0.21 (high-flow or NIV on air); a device charted with
    a flow and no FiO2 (nasal cannula, mask) is oxygen. Room air is air unless an oxygen flow is charted after
    the room-air row. With no device known, a FiO2 above 0.21 in that hour is oxygen, and otherwise air with
    oxygen as the alternative."""
    dev = device_at(ctx, t)
    f = fio2_before(ctx, t)
    detail: dict[str, Any] = {"device": dev, "fio2": None if f is None else f.value}
    if dev is None:
        if f is not None and f.value > 0.21 + EPS:
            return Oxygen(True, None, detail)
        return Oxygen(False, None, detail, device_unknown=True)
    if dev == "room_air":
        if oxygen_flow_after_device_row(ctx, t):
            detail["oxygen_flow_after_device_row"] = True
            return Oxygen(True, dev, detail)
        return Oxygen(False, dev, detail)
    if f is not None and f.source == "charted" and f.value <= 0.21 + EPS:
        detail["device_on_air"] = True
        return Oxygen(False, dev, detail)
    return Oxygen(True, dev, detail)


def oxygen_target(r: Any) -> tuple[float, float] | None:
    """The SpO2 target range of an oxygen prescription: the structured fields `target_low`, `target_high` and
    `target_unit` (%) when present, else the range in the target's text ("SpO2 88 to 92%")."""
    lo, hi = getattr(r, "target_low", None), getattr(r, "target_high", None)
    if lo is not None and hi is not None and not pd.isna(lo) and not pd.isna(hi) and text(getattr(r, "target_unit", "%")) in ("%", ""):
        return float(lo), float(hi)
    m = _RANGE.search(text(r.target))
    if m and "spo2" in text(r.target).lower().replace(" ", ""):
        return float(m.group(1)), float(m.group(2))
    return None


def scale2_order(ctx: Ctx, t: pd.Timestamp) -> str | None:
    """Row id of an oxygen prescription in force at t whose target is an SpO2 of 88 to 92% (Scale 2
    needs a documented order)."""
    rx = ctx.table("prescriptions")
    if rx.empty:
        return None
    rx = rx[rx["drug_key"].astype("string").fillna("") == "oxygen"]
    for r in rx.itertuples():
        start = r.start_time if not pd.isna(r.start_time) else r.event_time
        if pd.isna(start) or pd.Timestamp(start) > t or (not pd.isna(r.stop_time) and pd.Timestamp(r.stop_time) <= t):
            continue
        if oxygen_target(r) == SCALE2_TARGET:
            return text(r.row_id)
    return None


# ---------------------------------------------------------------------------
# Scoring the readings
# ---------------------------------------------------------------------------


@dataclass
class Scored:
    total: int
    points: dict[str, int]
    detail: dict[str, Any]
    others: list[Alternative]  # other readings of these values
    extra: set[str]
    red: bool


def score_readings(ctx: Ctx, at: pd.Timestamp, vitals: dict[str, Reading], cons: Consciousness) -> Scored:
    """Score the readings by the NEWS2 scoring table, with their other readings as alternatives. Air or oxygen and the
    SpO2 scale are read at the SpO2 reading."""
    spo2_time = vitals["spo2"].time
    ox = oxygen_at(ctx, spo2_time)
    order = scale2_order(ctx, spo2_time)
    scale = 2 if order else 1
    pts: dict[str, int] = {}
    variants: list[tuple[str, str, str, int]] = []  # (rule, parameter, reason, points)
    detail: dict[str, Any] = {}

    def spo2_points(v: float, oxygen: bool) -> int:
        return spo2_scale2_points(v, oxygen) if scale == 2 else spo2_scale1_points(v)

    fns: dict[str, Callable[[float], int]] = {"rr": rr_points, "spo2": lambda v: spo2_points(v, ox.oxygen), "sbp": sbp_points, "hr": pulse_points, "temp": temp_points}
    for name in ("rr", "spo2", "sbp", "hr", "temp"):
        r = vitals[name]
        p, _ = banded(r.value, GRID[name], fns[name])
        pts[name] = p
        detail[name] = {"value": r.value, "item_key": r.item_key, "row_id": r.row_id, "time": iso(r.time), "points": p}
    pts["consciousness"] = 0 if cons.alert else 3
    detail["consciousness"] = {"level": "alert" if cons.alert else "cvpu", "source": cons.source, "row_ids": cons.row_ids, "points": pts["consciousness"]}
    if cons.confusion_only:
        variants.append(("consciousness:confusion_not_new", "consciousness", "judgement_input", 0))
    pts["oxygen"] = 2 if ox.oxygen else 0
    detail["oxygen"] = {**ox.detail, "on_oxygen": ox.oxygen, "points": pts["oxygen"]}
    if scale == 2:
        detail["scale2_order_row_id"] = order
    detail["scale"] = scale

    total = sum(pts.values())
    others = [Alternative(rule, total - pts[param] + p, reason) for rule, param, reason, p in variants]
    if ox.device_unknown:
        # One uncertain fact, so one alternative: oxygen adds its 2 points and, on Scale 2, rescores the SpO2 as on
        # oxygen.
        spo2_on_oxygen = banded(vitals["spo2"].value, GRID["spo2"], lambda v: spo2_points(v, True))[0]
        others.append(Alternative("oxygen:no_device_charted_read_as_oxygen", total - pts["oxygen"] - pts["spo2"] + 2 + spo2_on_oxygen, "missing_data_rule"))
    extra: set[str] = set()
    sbp = vitals["sbp"]
    if sbp.item_key == "sbp_art":
        nib = vital_at_key(ctx, "sbp_nibp", sbp.time.value)
        if nib is not None:
            detail["sbp"]["non_invasive"] = nib.value
            others.append(Alternative("sbp:non_invasive", total - pts["sbp"] + banded(nib.value, 1.0, sbp_points)[0], "definition_disagreement"))
        if sbp.row_id in map_isolated_drops(ctx, "sbp_art", at):
            extra.add("judgement_input")
            detail["sbp"]["isolated_drop"] = True
            # With the damped arterial reading left out: the latest clean non-invasive systolic in (T - 24 h, T]
            # (the latest value, whatever its age), else no aggregate.
            cuff = latest_vital_key(ctx, "sbp_nibp", at, at - LOOKBACK)
            if cuff is not None:
                detail["sbp"]["latest_clean_cuff"] = {"value": cuff.value, "row_id": cuff.row_id, "time": iso(cuff.time)}
            others.append(Alternative("sbp:exclude_damped_reading", None if cuff is None else total - pts["sbp"] + banded(cuff.value, 1.0, sbp_points)[0], "judgement_input"))
    if vitals["spo2"].row_id in spo2_isolated_drops(ctx, at):
        extra.add("judgement_input")
        detail["spo2"]["isolated_drop"] = True
        others.append(Alternative("spo2:exclude_probe_off_reading", None, "judgement_input"))
    red = any(p == 3 for p in pts.values())
    return Scored(total, pts, detail, others, extra, red)


def vital_at_key(ctx: Ctx, key: str, m_ns: int) -> Reading | None:
    rows = [r for r in _rows_at(ctx, key, m_ns) if r[0] is not None]
    return Reading(rows[-1][0], key, rows[-1][2], pd.Timestamp(m_ns)) if rows else None


def latest_values(ctx: Ctx, at: pd.Timestamp, start: pd.Timestamp) -> tuple[dict[str, Reading], tuple[Consciousness, pd.Timestamp] | None, list[str]]:
    """The latest value of each reading in (start, at], the latest consciousness with its minute,
    and the readings that have no value in the window."""
    vitals: dict[str, Reading] = {}
    missing: list[str] = []
    for name in ("rr", "spo2", "sbp", "hr", "temp"):
        r = latest_vital(ctx, name, at, start)
        if r is None:
            missing.append(name)
        else:
            vitals[name] = r
    c = latest_consciousness(ctx, at, start)
    if c is None:
        missing.append("consciousness")
    return vitals, c, missing


# ---------------------------------------------------------------------------
# The answer
# ---------------------------------------------------------------------------


def news2(view: StayView, at: Any = None) -> Answer:
    """NEWS2 (RCP 2017) at T: the score of the latest value of each reading in (T - 24 h, T], SpO2 Scale 1 unless
    an oxygen prescription with an SpO2 target of 88 to 92% is in force (RCP 2017; the module docstring
    lists this build's choices).

    None, codified, for a patient on invasive ventilation at T or under 16 (NEWS2 does not apply) and when a
    reading has no value in the window (not computable). The age of a reading is not flagged.
    """
    t = eval_time(view, at)
    ctx = Ctx(view)
    start = t - LOOKBACK
    rule = "news2:latest_value_of_each_reading:scale_by_order"
    note = "NEWS2 (RCP 2017) from the latest value of each reading in (T - 24 h, T]."
    components: dict[str, Any] = {"window": {"start": iso(start), "end": iso(t)}}
    dev = device_at(ctx, t)
    age_years = patient_info(ctx).age
    if dev == "invasive_ventilation" or (age_years is not None and age_years < 16):
        components["does_not_apply"] = "invasive_ventilation" if dev == "invasive_ventilation" else "under_16"
        return resolve("news2", t, Alternative(rule, None), [], components=components,
                       note=note + " NEWS2 does not apply: " + ("the patient is on invasive ventilation at T." if dev == "invasive_ventilation" else "the patient is under 16."))
    vitals, cons, missing = latest_values(ctx, t, start)
    if missing:
        components["no_value_in_window"] = missing
        return resolve("news2", t, Alternative(rule, None), [], components=components, note=note + " Not computable: no value of " + ", ".join(missing) + " in the window.")
    c, c_time = cons  # type: ignore[misc]
    s = score_readings(ctx, t, vitals, c)
    times = [r.time for r in vitals.values()] + [c_time]
    components.update({
        "total": s.total,
        "points": s.points,
        "parameters": s.detail,
        "red_parameter": s.red,
        "risk": risk_band(s.total, s.red),
        "scale": s.detail["scale"],
        "newest_reading_age_min": round((t - max(times)) / pd.Timedelta(minutes=1), 1),
        "oldest_reading_age_min": round((t - min(times)) / pd.Timedelta(minutes=1), 1),
    })
    components["parameters"]["consciousness"]["time"] = iso(c_time)
    return resolve("news2", t, Alternative(rule, s.total), s.others, components=components, extra_reasons=sorted(s.extra), note=note)


__all__ = ["news2", "rr_points", "spo2_scale1_points", "spo2_scale2_points", "sbp_points", "pulse_points", "temp_points", "risk_band", "banded"]
