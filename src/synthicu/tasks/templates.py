"""Fixed prompt templates, and the parser that reads a prompt back into a Question.

Every prompt is rendered from a Question by `render` and ends with a short answer-format line and the label.
`parse` inverts it: it proposes the candidate questions a prompt could come from and keeps the one whose rendering
equals the prompt exactly, so a prompt always determines its question (the engine agent answers from prompts).
Prompts never contain a computed answer: they name the quantity, the item key, the window and the rule for
invalid entries, never a value read from the record.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import re

import pandas as pd

from synthicu import LABEL
from synthicu.items import ITEMS, O2_DEVICES
from synthicu.tasks.common import Question, iso, ts
from synthicu.tasks import allergy_text, medication_text

UNIT_TEXT = {
    "mm[Hg]": "mmHg",
    "/min": "per minute",
    "%": "%",
    "Cel": "degrees Celsius",
    "umol/L": "umol/L",
    "mmol/L": "mmol/L",
    "g/L": "g/L",
    "mg/L": "mg/L",
    "10*9/L": "x10^9/L",
    "1": "as a fraction of 1",
    "cm[H2O]": "cmH2O",
    "[pH]": "pH units",
    "kPa": "kPa",
    "U/L": "U/L",
}

LATEST_NUMERIC = (
    "k", "na", "creatinine", "urea", "hb", "platelets", "wbc", "crp", "glucose", "gas_lactate", "gas_ph",
    "map_art", "hr", "spo2", "temp", "rr", "fio2",
)
LATEST_ENUM = ("o2_device",)
TREND_ITEMS = {"creatinine": 48, "platelets": 48, "hb": 48, "urea": 48, "k": 24, "gas_lactate": 12, "map_art": 6, "hr": 6}

RULES_TEXT = (
    "Use the record's own status and comments: leave out entries marked entered in error, results reported as "
    "haemolysed or withheld, and readings commented as an artefact; where a result was amended, use the amended value."
)

SCORE_TEXT = {
    "sofa": "What is the SOFA score at the as-of time, from the worst values in the 24 h before it?",
    "sofa2": "What is the SOFA-2 score at the as-of time, from the worst values in the 24 h before it?",
    "kdigo": "What is the KDIGO acute kidney injury stage at the as-of time (0 for no acute kidney injury)?",
    "noradrenaline_equivalent": "What is the total noradrenaline-equivalent dose of the vasopressor infusions running at the as-of time?",
    "fluid_balance_24h": "What is the fluid balance, all inputs minus all outputs, over the 24 h before the as-of time, as recorded at the as-of time?",
    "pf_ratio": "What is the PaO2/FiO2 ratio of the latest arterial blood gas in the 24 h before the as-of time, with the FiO2 charted in the hour before the gas?",
    "sf_ratio": "What is the SpO2/FiO2 ratio of the latest SpO2 reading in the 4 h before the as-of time, with the FiO2 charted in the hour before the reading?",
    "anion_gap": "What is the anion gap, sodium minus the sum of chloride and bicarbonate, from the latest results in the 24 h before the as-of time?",
    "corrected_sodium": "What is the sodium corrected for the glucose concentration, from the latest results in the 24 h before the as-of time?",
    "lactate_change_6h": "What is the change in lactate over the 6 h before the as-of time: the latest lactate minus the lactate drawn nearest to 6 h before the as-of time?",
    "shock_index": "What is the shock index, heart rate divided by systolic blood pressure, from the latest pair charted at the same time in the 2 h before the as-of time?",
}
SCORE_FORMAT = {
    "sofa": "an integer",
    "sofa2": "an integer",
    "kdigo": "an integer from 0 to 3",
    "noradrenaline_equivalent": "a number in ug/kg/min (0 if no vasopressor is running)",
    "fluid_balance_24h": "a number in mL (negative for a net loss)",
    "pf_ratio": "a number in mmHg",
    "sf_ratio": "a number",
    "anion_gap": "a number in mmol/L",
    "corrected_sodium": "a number in mmol/L",
    "lactate_change_6h": "a number in mmol/L (negative for a fall)",
    "shock_index": "a number",
}
SOFA_COMPONENTS = ("respiration", "coagulation", "liver", "cardiovascular", "cns", "renal")
COMPONENT_TEXT = {"cns": "central nervous system"}

FIRST_TIME_TEXT = {
    "kdigo2": "When was KDIGO acute kidney injury stage 2 or higher first met, at or before the as-of time?",
    "noradrenaline": "When was a noradrenaline infusion first started, at or before the as-of time?",
    "intubation": "When was the patient first intubated (endotracheal intubation), at or before the as-of time?",
}

# Update criteria: key, item, comparison, threshold, text.
CRITERIA = (
    ("lactate_high", "gas_lactate", ">", 2.0, "lactate above 2.0 mmol/L"),
    ("potassium_high", "k", ">", 5.5, "laboratory potassium above 5.5 mmol/L"),
    ("sodium_low", "na", "<", 135.0, "laboratory sodium below 135 mmol/L"),
    ("creatinine_high", "creatinine", ">", 120.0, "creatinine above 120 umol/L"),
    ("haemoglobin_low", "hb", "<", 80.0, "laboratory haemoglobin below 80 g/L"),
    ("platelets_low", "platelets", "<", 100.0, "platelets below 100 x10^9/L"),
    ("ph_low", "gas_ph", "<", 7.30, "blood gas pH below 7.30"),
    ("glucose_high", "glucose", ">", 10.0, "laboratory glucose above 10.0 mmol/L"),
)


def unit_text(key: str) -> str:
    return UNIT_TEXT.get(ITEMS[key].unit, ITEMS[key].unit)


def _name(key: str) -> str:
    n = ITEMS[key].name
    first = n.split()[0]
    return n[0].lower() + n[1:] if first[1:].isalpha() and first[1:].islower() else n


NO_FIO2_ESTIMATE = "FiO2 is not estimated from oxygen flow: a blood gas with no FiO2 charted gives no PaO2/FiO2 ratio."
SOFA_SUPPORT_TEXT = {
    "sofa": "Respiratory support means invasive ventilation, non-invasive ventilation (including BiPAP) or continuous CPAP running when the blood gas was taken; high-flow nasal oxygen and other oxygen do not count.",
    "sofa2": "Advanced ventilatory support means high-flow nasal oxygen, CPAP, BiPAP or other non-invasive ventilation, invasive ventilation, or long-term home ventilation.",
}


# The P/F and SOFA-2 questions state the low-flow convention: no FiO2 is estimated where none is charted.
NO_SF_ESTIMATE = "Nor is it estimated for an SpO2 reading: an SpO2 with no FiO2 charted gives no SpO2/FiO2 ratio."
ROOM_AIR_FIO2 = "On room air with no FiO2 charted, FiO2 is 0.21."
FIO2_RULES = {
    "sofa": (NO_FIO2_ESTIMATE,),
    "sofa2": (NO_FIO2_ESTIMATE, NO_SF_ESTIMATE, ROOM_AIR_FIO2),
    "pf_ratio": (NO_FIO2_ESTIMATE, ROOM_AIR_FIO2),
}


def _score_rules(key: str) -> str:
    return "".join(f" {s}" for s in (*FIO2_RULES.get(key, ()), *((SOFA_SUPPORT_TEXT[key],) if key in SOFA_SUPPORT_TEXT else ())))


def _close(body: str, fmt: str) -> str:
    return f"{body} Answer format: {fmt}. {LABEL}"


def render(q: Question) -> str:
    if q.family == "latest_value":
        if q.key in LATEST_ENUM:
            opts = ", ".join(O2_DEVICES)
            body = f"What is the latest charted {_name(q.key)} (item key {q.key}) at the as-of time? Leave out entries marked entered in error."
            return _close(body, f"one of {opts}")
        body = f"What is the latest valid {_name(q.key)} (item key {q.key}) at the as-of time? {RULES_TEXT}"
        return _close(body, f"a number in {unit_text(q.key)}" if unit_text(q.key) != "as a fraction of 1" else "a number, as a fraction of 1")
    if q.family == "score_at_time":
        comp = q.params.get("component")
        if comp:
            body = f"What is the SOFA {COMPONENT_TEXT.get(comp, comp)} component score at the as-of time, from the worst values in the 24 h before it?"
            return _close(body + _score_rules(q.key), "an integer from 0 to 4")
        return _close(SCORE_TEXT[q.key] + _score_rules(q.key), SCORE_FORMAT[q.key])
    if q.family == "first_time":
        return _close(FIRST_TIME_TEXT[q.key], "an ISO 8601 UTC time, or not_met if it had not been met by the as-of time")
    if q.family == "update":
        crit = "; ".join(f"{k}: {t}" for k, _, _, _, t in CRITERIA)
        body = (
            "Results became visible between the window start (S) and the as-of time (T), some of them for samples drawn "
            "before S. Judge each criterion below on the latest valid result drawn at or before the time in question, "
            "as the record stood at that time; a criterion with no valid result is not met. "
            f"{RULES_TEXT} Criteria: {crit}. Which criteria changed status between S and T?"
        )
        return _close(body, 'a list of criterion keys, or ["none"] if no criterion changed')
    if q.family == "pending":
        body = "Which tests had been ordered by the as-of time and had no final result by then (leave out cancelled orders)?"
        return _close(body, "a list of order keys, each listed once")
    if q.family == "trend":
        h = int(q.params["hours"])
        body = (
            f"What is the change in {_name(q.key)} (item key {q.key}) over the {h} h before the as-of time: the latest valid "
            f"value at or before the as-of time minus the first valid value charted after the window start? {RULES_TEXT}"
        )
        return _close(body, f"a number in {unit_text(q.key)} (negative for a fall)")
    if q.family == "revision":
        t1 = iso(q.params["t1"])
        body = (
            f"Consider the 24 h fluid balance, all inputs minus all outputs, for the window from the window start to {t1}, "
            f"as it could first be read at {t1}. Entries for that window can be charted late or corrected afterwards. "
            f"By how much does the balance for that same window, as recorded at the as-of time, differ from the balance as "
            f"recorded at {t1} (as-of value minus earlier value)?"
        )
        return _close(body, "a number in mL (0 if unchanged)")
    if q.family == "allergy":
        return allergy_text.render(q)
    if q.family == "medication":
        return medication_text.render(q)
    raise ValueError(f"unknown family {q.family!r}")


_KEY_RE = re.compile(r"\(item key ([a-z0-9_]+)\)")
_HOURS_RE = re.compile(r"over the (\d+) h before the as-of time")
_T1_RE = re.compile(r"window from the window start to (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)")


def candidates(family: str, prompt: str, stay_id: str, as_of: pd.Timestamp, window_start: pd.Timestamp | None) -> list[Question]:
    def q(kind: str, key: str = "", **params) -> Question:
        return Question(family, kind, stay_id, as_of, key, window_start, params)

    if family == "latest_value":
        m = _KEY_RE.search(prompt)
        return [q("latest_value", m.group(1))] if m and m.group(1) in ITEMS else []
    if family == "score_at_time":
        out = [q("score", name) for name in SCORE_TEXT]
        out += [q("score", "sofa", component=c) for c in SOFA_COMPONENTS]
        return out
    if family == "first_time":
        return [q("first_time", k) for k in FIRST_TIME_TEXT]
    if family == "update":
        return [q("update", "criteria")]
    if family == "pending":
        return [q("pending", "orders")]
    if family == "trend":
        m, h = _KEY_RE.search(prompt), _HOURS_RE.search(prompt)
        return [q("trend", m.group(1), hours=int(h.group(1)))] if m and h and m.group(1) in ITEMS else []
    if family == "revision":
        m = _T1_RE.search(prompt)
        return [q("revision", "fluid_balance_24h", t1=ts(m.group(1)))] if m else []
    if family == "allergy":
        return allergy_text.candidates(stay_id, as_of)
    if family == "medication":
        return medication_text.candidates(prompt, stay_id, as_of)
    return []


def parse(family: str, prompt: str, stay_id: str, as_of: object, window_start: object = None) -> Question | None:
    """The Question whose rendering is exactly this prompt, or None."""
    t = ts(as_of)
    ws = None if window_start in (None, "") else ts(window_start)
    for cand in candidates(family, prompt, stay_id, t, ws):
        try:
            if render(cand) == prompt:
                return cand
        except (KeyError, ValueError):
            continue
    return None
