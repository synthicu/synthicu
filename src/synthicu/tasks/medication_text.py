"""Prompts of the medication family: render and the parse
candidates. `templates.render` and `templates.parse` call these for family "medication".

A prompt names a drug by its display name and key, the kind of prescription where a drug has more than one,
and for one template the due time of a dose. It names no other value read from the record.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import re

import pandas as pd

from synthicu import LABEL
from synthicu.items import DRUGS
from synthicu.tasks.common import Question, iso, ts

FAMILY = "medication"
# The 18 templates, in the family's order.
KEYS = (
    "active_list", "state", "stops_24h", "replaced_24h", "replacement_change", "antibiotic_day",
    "last_given", "doses_24h", "total_24h",
    "running_list", "rate_now", "pump_ml_h", "infused_24h", "rate_since",
    "missed_24h", "dose_outcome", "overdue", "next_due",
)
DRUG_KEYS = {"state", "replacement_change", "antibiotic_day", "last_given", "doses_24h", "total_24h", "rate_now",
             "pump_ml_h", "infused_24h", "rate_since", "dose_outcome", "next_due"}
KIND_KEYS = {"active_list", "state", "replacement_change"}
LIST_KINDS = ("regular", "infusion")
STATE_KINDS = ("regular", "infusion", "protocol", "pca")
STATES = ("active", "on_hold", "stopped", "completed", "not_started")
CHANGE_FIELDS = ("dose", "interval_h", "rate_min", "rate_max", "weight_kg", "conc_value", "route")
TIMINGS = ("early", "on_time", "late")
NOT_GIVEN = "not_given"
NONE_DUE = "none_due"
NONE_LIST = 'or ["none"] if there is none'
# Units of the infused amounts asked for: an infusion charted per hour gives an amount in the unit before "/h".
INFUSED_UNIT = {"insulin_variable": "units", "insulin_fixed": "units", "propofol": "mg"}


def drug_text(key: str) -> str:
    name = DRUGS[key][0] if key in DRUGS else key
    return f"{name} (drug key {key})"


def dose_unit(key: str) -> str:
    return DRUGS[key][2] if key in DRUGS else ""


def _close(body: str, fmt: str) -> str:
    return f"{body} Answer format: {fmt}. {LABEL}"


def render(q: Question) -> str:
    k, p = q.key, q.params
    drug = drug_text(p["drug"]) if k in DRUG_KEYS else ""
    if k == "active_list":
        if p["kind"] == "regular":
            body = ("Which drugs have a regular prescription that is active or on hold at the as-of time? A prescription "
                    "counts from its start time until it is stopped or its planned end is reached, whether or not a dose "
                    "has been given.")
        else:
            body = ("Which drugs have an infusion prescription (kind infusion, protocol or pca) that is active or on hold "
                    "at the as-of time? A prescription counts from its start time until it is stopped or its planned end "
                    "is reached, whether or not the infusion is running. Leave out the oxygen prescription.")
        return _close(body, f"a list of drug keys, {NONE_LIST}")
    if k == "state":
        body = (f"What is the state at the as-of time of the latest {p['kind']} prescription of {drug}? The states are "
                "active, on_hold, stopped, completed (its planned end has been reached) and not_started.")
        return _close(body, "one of " + ", ".join(STATES))
    if k == "stops_24h":
        body = ("Which prescriptions were stopped in the 24 h before the as-of time, and why? Leave out once-only "
                "prescriptions and prescriptions stopped because a new prescription replaced them (stop reason changed).")
        return _close(body, f"a list of strings of the form drug_key:stop_reason, {NONE_LIST}")
    if k == "replaced_24h":
        body = ("Which drugs had a prescription replaced by a new prescription (a change of dose, range, weight or "
                "preparation) in the 24 h before the as-of time? Count a replacement at the start time of the new "
                "prescription. Leave out the oxygen prescription.")
        return _close(body, f"a list of drug keys, {NONE_LIST}")
    if k == "replacement_change":
        body = (f"The latest {p['kind']} prescription of {drug} at the as-of time replaced an earlier prescription. "
                "Which of these fields differ between the two: " + ", ".join(CHANGE_FIELDS) + "?")
        return _close(body, "a list of field names")
    if k == "antibiotic_day":
        body = (f"On which day of its course is {drug} at the as-of time? The calendar day of the first dose of the current "
                "course is day 1. The current course is the active prescription and the prescriptions of the same drug "
                "that it replaced; an earlier course of the drug that it did not replace does not count.")
        return _close(body, "an integer")
    if k == "last_given":
        body = f"When was the latest dose of {drug} given, at or before the as-of time? Give the time the dose started."
        return _close(body, f"an ISO 8601 UTC time, or {NOT_GIVEN} if no dose had been given by the as-of time")
    if k == "doses_24h":
        return _close(f"How many doses of {drug} were started in the 24 h before the as-of time?", "an integer")
    if k == "total_24h":
        body = (f"What total dose of {drug} was started in the 24 h before the as-of time? Count each dose in full at the "
                "time it started, even if it was still running at the as-of time.")
        return _close(body, f"a number in {dose_unit(p['drug'])}")
    if k == "running_list":
        body = ("Which continuous infusions are running at the as-of time? Leave out an infusion that has stopped, even "
                "if its prescription is still active.")
        return _close(body, f"a list of drug keys, {NONE_LIST}")
    if k == "rate_now":
        body = f"What is the infusion rate of {drug} at the as-of time? Answer 0 if it is not running."
        return _close(body, f"a number in {dose_unit(p['drug'])}")
    if k == "pump_ml_h":
        body = (f"At what rate in mL/h does the syringe of {drug} run at the as-of time? Work it out from the charted rate, "
                "the dosing weight charted on the infusion and the strength of the preparation on its prescription.")
        return _close(body, "a number in mL/h")
    if k == "infused_24h":
        body = (f"How much {drug} was infused in the 24 h before the as-of time? Use each charted rate for the time it ran "
                "inside the window, with the dosing weight charted on the infusion where the rate is per kg, and count an "
                "infusion that is still running up to the as-of time.")
        return _close(body, f"a number in {INFUSED_UNIT[p['drug']]}")
    if k == "rate_since":
        body = (f"Since when has {drug} run at the infusion rate it has at the as-of time? A new segment or a new "
                "prescription at the same rate is not a change of rate.")
        return _close(body, "an ISO 8601 UTC time")
    if k == "missed_24h":
        body = ("Which regular doses that fell due in the 24 h before the as-of time are charted as not given, and with "
                "which omission code?")
        return _close(body, f"a list of strings of the form drug_key:omission_code, {NONE_LIST}")
    if k == "dose_outcome":
        body = (f"What happened to the dose of {drug} due at {iso(p['due'])}: was it given early, on time or late, or "
                "was it not given? If it was not given, answer its omission code.")
        return _close(body, "one of " + ", ".join(TIMINGS) + " or an omission code")
    if k == "overdue":
        body = ("Which regular doses of the courses that are active or on hold at the as-of time fell due in the 24 h "
                "before it, 60 minutes or more before it, and are charted neither as given nor as not given? Count only "
                "doses after the first dose of a course, leave out doses due while the prescription is on hold and give "
                "each drug once.")
        return _close(body, f"a list of drug keys, {NONE_LIST}")
    if k == "next_due":
        body = f"When does the next dose of {drug} fall due after the as-of time?"
        return _close(body, f"an ISO 8601 UTC time, or {NONE_DUE} if no further dose falls due")
    raise ValueError(f"unknown medication template {k!r}")


_DRUG_RE = re.compile(r"\(drug key ([a-z0-9_]+)\)")
# every kind a question can name, prn and once included
_KIND_RE = re.compile(r"(?:latest|have an?) (regular|infusion|protocol|pca|prn|once) prescription")
_DUE_RE = re.compile(r" due at (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)")


def candidates(prompt: str, stay_id: str, as_of: pd.Timestamp) -> list[Question]:
    """One candidate question per template, with the drug, kind and due time read from the prompt."""
    m_drug, m_kind, m_due = _DRUG_RE.search(prompt), _KIND_RE.search(prompt), _DUE_RE.search(prompt)
    out = []
    for k in KEYS:
        params: dict = {}
        if k in DRUG_KEYS:
            if not m_drug:
                continue
            params["drug"] = m_drug.group(1)
        if k in KIND_KEYS:
            if not m_kind:
                continue
            params["kind"] = m_kind.group(1)
        if k == "dose_outcome":
            if not m_due:
                continue
            params["due"] = ts(m_due.group(1))
        out.append(Question(FAMILY, FAMILY, stay_id, as_of, k, None, params))
    return out
