"""DKA resolution at T (JBDS 02, revision of 2021, with the pathway of March 2023).

Source: the JBDS guideline, read for its criteria, its ambiguities and where this build differs from it.
The rule as the code applies it is stated below, with each choice beside the code that makes it.
The answer follows the reference: it reads the record.
Synthetic data. Clinically unreviewed.

- DKA: each criterion of the diagnosis met on a result in the view at some time so far (the build's reading):
  glucose above 11 mmol/L or known diabetes; capillary ketones above 3 mmol/L; a pH below 7.3 or a
  bicarbonate below 15 mmol/L. Otherwise `not_dka`.
- Resolved: the latest capillary ketones below 0.6 mmol/L and the latest blood gas pH above 7.3.
- The two other wordings of the guideline and the readings of the diagnosis are boundary alternatives.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.answers.common import Ctx, eval_time, gases, iso, lab_values, patient_info
from synthicu.answers.derived import HCO3_KEYS
from synthicu.record.view import StayView

GLUCOSE_KEYS = ("cap_glucose", "glucose", "gas_glucose")
DIABETES = ("t1dm", "t2dm")
PAIRING = pd.Timedelta(hours=1)  # "each criterion at one time": within 1 h of one another


@dataclass(frozen=True)
class Value:
    time: pd.Timestamp
    value: float
    row_id: str
    venous: bool | None = None  # for gas values: the sample type


def glucose_values(ctx: Ctx, t: pd.Timestamp) -> list[Value]:
    return [Value(v.time, v.value, v.row_id) for v in lab_values(ctx, GLUCOSE_KEYS, t)]


def ketone_values(ctx: Ctx, t: pd.Timestamp) -> list[Value]:
    return [Value(v.time, v.value, v.row_id) for v in lab_values(ctx, ("cap_ketones",), t)]


def _gas_values(ctx: Ctx, t: pd.Timestamp, key: str) -> list[Value]:
    out = []
    for g in gases(ctx, t):
        v = g.get(key)
        if v is not None:
            out.append(Value(g.time, v, g.rows.get(key, ""), (g.sample_type or "") == "venous"))
    return out


def ph_values(ctx: Ctx, t: pd.Timestamp) -> list[Value]:
    return _gas_values(ctx, t, "gas_ph")


def bicarbonate_values(ctx: Ctx, t: pd.Timestamp) -> list[Value]:
    """Laboratory bicarbonate if the item dictionary has one, and gas bicarbonate."""
    out = _gas_values(ctx, t, "gas_hco3")
    lab = [k for k in HCO3_KEYS if k != "gas_hco3"]
    out += [Value(v.time, v.value, v.row_id) for v in lab_values(ctx, lab, t)] if lab else []
    return sorted(out, key=lambda v: (v.time, v.row_id))


def known_diabetes(ctx: Ctx, t: pd.Timestamp) -> bool:
    if set(DIABETES) & patient_info(ctx).comorbidities:
        return True
    c = ctx.table("conditions")
    if c.empty:
        return False
    return bool(((c["condition_key"].astype("string").fillna("").isin(DIABETES)) & (c["event_time"] <= t)).any())


# ---------------------------------------------------------------------------
# Diagnosis
# ---------------------------------------------------------------------------


@dataclass
class Diagnosis:
    met: bool
    detail: dict


def diagnosis(ctx: Ctx, t: pd.Timestamp, *, glucose_rule: str = "guideline", acid_sample: str = "any", timing: str = "any_time") -> Diagnosis:
    """The three criteria of the diagnosis. glucose_rule "guideline" accepts known diabetes in place of a glucose above
    11 (the full guideline); "pathway" needs the glucose. acid_sample "venous" reads venous gases only. timing
    "one_time" needs the three drawn within 1 h of one another; "any_time" takes each at any time so far."""

    def build() -> Diagnosis:
        glu = [v for v in glucose_values(ctx, t) if v.value > 11.0]
        ket = [v for v in ketone_values(ctx, t) if v.value > 3.0]
        acid = [v for v in ph_values(ctx, t) if v.value < 7.3 - 1e-9] + [v for v in bicarbonate_values(ctx, t) if v.value < 15.0 - 1e-9]
        if acid_sample == "venous":
            acid = [v for v in acid if v.venous is not False]
        diabetes = known_diabetes(ctx, t)
        detail: dict[str, Any] = {
            "glucose_above_11": iso(glu[0].time) if glu else None,
            "known_diabetes": diabetes,
            "ketones_above_3": iso(ket[0].time) if ket else None,
            "ph_below_7_3_or_bicarbonate_below_15": iso(min(v.time for v in acid)) if acid else None,
        }
        glucose_ok = bool(glu) or (glucose_rule == "guideline" and diabetes)
        if not (glucose_ok and ket and acid):
            return Diagnosis(False, detail)
        if timing == "one_time":
            # All three within 1 h of one another: the span of the whole set, not each result against the ketones
            # alone. Known diabetes stands in for the glucose under the guideline's rule.
            glucose_free = glucose_rule == "guideline" and diabetes
            for k in ket:
                for a in acid:
                    lo, hi = min(k.time, a.time), max(k.time, a.time)
                    if hi - lo > PAIRING:
                        continue
                    if glucose_free or any(max(hi, g.time) - min(lo, g.time) <= PAIRING for g in glu):
                        return Diagnosis(True, detail)
            return Diagnosis(False, detail)
        return Diagnosis(True, detail)

    return ctx.memo(("dka_diagnosis", t, glucose_rule, acid_sample, timing), build)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def status(ketones: float | None, ph: float | None, hco3: float | None, wording: str = "main_text") -> str | None:
    """Resolved or not under one wording of the source. main_text: ketones below 0.6 and pH above 7.3. box3:
    ketones below 0.6 and either pH above 7.3 or bicarbonate above 18. chart_p49: pH above 7.3 or ketones below 0.3.
    None when an input that the wording needs is missing."""
    ph_ok = None if ph is None else ph > 7.3 + 1e-9
    if wording == "main_text":
        if ketones is None or ph is None:
            return None
        return "resolved" if ketones < 0.6 - 1e-9 and ph_ok else "not_resolved"
    if wording == "box3":
        if ketones is None or (ph is None and hco3 is None):
            return None
        alt = bool(ph_ok) or (hco3 is not None and hco3 > 18.0 + 1e-9)
        return "resolved" if ketones < 0.6 - 1e-9 and alt else "not_resolved"
    if ph is None and ketones is None:
        return None
    return "resolved" if bool(ph_ok) or (ketones is not None and ketones < 0.3 - 1e-9) else "not_resolved"


def dka_resolution(view: StayView, at: Any = None) -> Answer:
    """DKA resolution at T (JBDS): `not_dka` unless the three criteria of the
    diagnosis have been met on results in the view; then `resolved` when the latest capillary ketones are below
    0.6 mmol/L and the latest blood gas pH is above 7.3, else `not_resolved`. No age limit on either result.

    Boundary flags: the box 3 wording (pH above 7.3 or bicarbonate above 18) and the example chart's wording (pH
    above 7.3 or ketones below 0.3), both definition_disagreement inside the source; the latest pH from an
    arterial gas where the venous pH differs; a missing pH; and the readings of the diagnosis (glucose by the
    pathway alone, venous samples alone, each criterion at one time)."""
    t = eval_time(view, at)
    ctx = Ctx(view)
    dx = diagnosis(ctx, t)
    components: dict[str, Any] = {"diagnosis": dx.detail}
    rule = "jbds:ketones_below_0.6_and_ph_above_7.3:latest"
    note = "DKA resolution (JBDS 02): ketones below 0.6 mmol/L and pH above 7.3."
    dx_alts = [
        ("diagnosis:glucose_above_11_required (pathway)", {"glucose_rule": "pathway"}, "definition_disagreement"),
        ("diagnosis:venous_samples_only", {"acid_sample": "venous"}, "definition_disagreement"),
        ("diagnosis:criteria_within_1h_of_one_another", {"timing": "one_time"}, "definition_disagreement"),
    ]
    ket = ketone_values(ctx, t)
    phs = ph_values(ctx, t)
    hco3 = bicarbonate_values(ctx, t)
    k = ket[-1] if ket else None
    p = phs[-1] if phs else None
    h = hco3[-1] if hco3 else None
    values = {w: status(k and k.value, p and p.value, h and h.value, w) for w in ("main_text", "box3", "chart_p49")}
    if dx.met:
        components["latest"] = {
            "ketones": None if k is None else {"value": k.value, "time": iso(k.time), "row_id": k.row_id},
            "ph": None if p is None else {"value": p.value, "time": iso(p.time), "row_id": p.row_id, "venous": p.venous},
            "bicarbonate": None if h is None else {"value": h.value, "time": iso(h.time), "row_id": h.row_id},
        }
    default = values["main_text"] if dx.met else "not_dka"
    others: list[Alternative] = []
    extra: list[str] = []
    if dx.met:
        if default is None:
            default = "not_resolved"
            extra.append("missing_data_rule")
            others.append(Alternative("ph_not_measured:not_computable", None, "missing_data_rule"))
        if values["box3"] is not None:
            others.append(Alternative("box3:ph_above_7.3_or_bicarbonate_above_18", values["box3"], "definition_disagreement"))
        if values["chart_p49"] is not None:
            others.append(Alternative("example_chart:ph_above_7.3_or_ketones_below_0.3", values["chart_p49"], "definition_disagreement"))
        if p is not None and p.venous is False:
            venous = [x for x in phs if x.venous]
            v = status(k and k.value, venous[-1].value if venous else None, None)
            components["latest"]["ph"]["arterial"] = True
            others.append(Alternative("venous_ph_only", v, "definition_disagreement"))
    for r, kw, reason in dx_alts:
        alt_dx = diagnosis(ctx, t, **kw)
        if alt_dx.met != dx.met:
            others.append(Alternative(r, (values["main_text"] or "not_resolved") if alt_dx.met else "not_dka", reason))
    return resolve("dka_resolution", t, Alternative(rule, default), others, components=components, extra_reasons=extra, note=note)


__all__ = ["dka_resolution", "diagnosis", "status"]
