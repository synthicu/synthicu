"""The Answer type shared by every codified answer function.

An answer is codified when every reasonable alternative rule gives the same value.
Otherwise it is a boundary item: its reasons and alternatives are listed and it is
not scored as right or wrong.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

import pandas as pd

REASONS = (
    "definition_disagreement",
    "missing_data_rule",
    "baseline_choice",
    "weight_choice",
    "judgement_input",
    "threshold_margin",
    "late_entry",
)
# Reasons kept in the vocabulary that no answer may raise. Threshold margin is retired for round one:
# values are scored as charted. It stays in REASONS;
# resolve() refuses it.
RETIRED_REASONS = frozenset({"threshold_margin"})

BOUNDARY_CLASSES = ("record_cannot_settle", "rules_allow_two")

# Component names and exclusion wrappers already used by the answer builders.
# Do not strip an arbitrary new rule prefix and accidentally classify its tail.
_COMPONENT_PREFIXES = frozenset({
    "respiration", "respiratory", "coagulation", "liver", "cardiovascular", "cns",
    "renal", "brain", "kidney", "hemostasis", "creatinine",
})
_EXCLUSION_PREFIXES = frozenset({
    "exclude_implausible_gas", "exclude_isolated_spo2_drops", "exclude_isolated_low_map",
})


def _reason_class(reason):
    if reason in ("judgement_input", "missing_data_rule"):
        return "record_cannot_settle"
    if reason in ("definition_disagreement", "baseline_choice", "weight_choice"):
        return "rules_allow_two"
    raise ValueError("unmapped boundary reason")


def _baseline_class(premorbid_recorded):
    if type(premorbid_recorded) is not bool:
        raise ValueError("baseline boundary classification needs recorded-premorbid context")
    return None if premorbid_recorded else "record_cannot_settle"


def _rule_class(rule, reason, *, answer_name, premorbid_recorded):
    if not isinstance(rule, str) or not rule or not isinstance(reason, str):
        raise ValueError("boundary classification needs a rule and reason")
    record, rules = BOUNDARY_CLASSES
    while True:
        if reason == "judgement_input":
            if re.fullmatch(r"sedation:(?:assume_normal|observed|observed_gcs)", rule):
                # SOFA-2's sedated alternatives are removed upstream. Its
                # retained non-sedated intubation alternatives share these
                # labels and take the judgement-input default, as does SOFA.
                return record
            if "uncommented_jump" in rule:
                return None  # This rule is off for round one.
            if re.fullmatch(r"exclude_implausible_gas(?::previous_gas)?", rule):
                return record
        elif reason == "missing_data_rule":
            if re.fullmatch(r"missing_but_supported:(?:not_computable|sf_ratio_sofa2_bands)", rule):
                return record
            if rule == "carry_forward_T-48h_to_T-24h":
                return record
            if re.fullmatch(r"urine:(?:require_full_window \(mimic-code\)|require_50pct_documented|prorate_if_80pct_documented)", rule):
                return record
            if rule == "dose_unconvertible:not_computable":
                return record
        elif reason == "threshold_margin" and re.fullmatch(r"threshold_margin:.+", rule):
            return None  # A removed sub-case, not an accepted resolve() reason.
        elif reason == "definition_disagreement":
            if rule == "support:positive_pressure":
                return None  # Codified by the breathing-support convention.
            if rule in ("rrt_initiated_this_stay", "rrt_scores_4"):
                return rules
            if re.fullmatch(r"(?:unit_table(?::\w+)?|pf_table:kpa)", rule):
                return rules
            if re.search(r"unlisted_agents_as_noradrenaline_equivalent|no_minimum_duration", rule):
                return rules
            if rule == "urine:every_hour_below_threshold":
                return rules
            if rule == "dose_running_or_spanning_window":
                return None  # Codified: a started dose counts in full.
        elif reason == "baseline_choice" and re.fullmatch(r"baseline:.+", rule):
            return _baseline_class(premorbid_recorded)
        elif reason == "weight_choice":
            if re.fullmatch(r"weight:(?:pbw|predicted_body_weight)", rule):
                return rules
            if re.fullmatch(r"weight:(?:measured|admission|as_charted)", rule):
                return record
        prefix, separator, remainder = rule.partition(":")
        if separator and prefix in _COMPONENT_PREFIXES | _EXCLUSION_PREFIXES:
            rule = remainder
            continue
        return _reason_class(reason)


def boundary_classes_for(
    rules: Iterable[tuple[str, str]],
    *,
    extra_reasons: Iterable[str] = (),
    answer_name: str | None = None,
    premorbid_recorded: bool | None = None,
) -> list[str]:
    """Classify the listed sub-cases, then use the reason-code defaults.

    Callers must supply every differing rule/reason pair before value deduplication.
    A label outside the explicit mapping retains its answer and takes its reason's
    default class. Unknown reasons still raise; each needs its own decision.
    `answer_name` is the hook for a mapping row that is split by answer. Under the
    current mapping the SOFA and the SOFA-2 sedation probes both give
    record_cannot_settle, so it changes no class today; the row that may be split
    is SOFA-2 intubated and not sedated.
    """
    classes = set()
    for pair in rules:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError("boundary classification needs rule/reason pairs")
        value = _rule_class(*pair, answer_name=answer_name, premorbid_recorded=premorbid_recorded)
        if value is not None:
            classes.add(value)
    for reason in extra_reasons:
        if reason == "baseline_choice":
            value = _baseline_class(premorbid_recorded)
            if value is not None:
                classes.add(value)
        elif reason in ("judgement_input", "missing_data_rule", "definition_disagreement", "weight_choice"):
            classes.add(_reason_class(reason))
        else:
            raise ValueError("unmapped extra boundary reason")
    return sorted(classes)


@dataclass
class Alternative:
    rule: str
    value: Any
    reason: str | None = None  # the boundary reason this alternative represents; None for the default rule


@dataclass
class Answer:
    name: str
    as_of: pd.Timestamp
    value: Any  # value under the default rule; None if not computable
    components: dict = field(default_factory=dict)
    codified: bool = True
    reasons: list[str] = field(default_factory=list)
    alternatives: list[Alternative] = field(default_factory=list)
    margin: dict = field(default_factory=dict)
    note: str = ""
    boundary_classes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["as_of"] = pd.Timestamp(self.as_of).isoformat()
        return d


def resolve(
    name: str,
    as_of: pd.Timestamp,
    default: Alternative,
    others: list[Alternative],
    components: dict | None = None,
    margin: dict | None = None,
    extra_reasons: list[str] | None = None,
    note: str = "",
    *,
    premorbid_recorded: bool | None = None,
) -> Answer:
    """Build an Answer from a default rule and alternative rules.

    Codified when every alternative gives the default value and no extra reason applies.
    `extra_reasons` covers reasons that do not come from an alternative value (for example
    judgement_input on a definition that always needs judgement).
    Classify every differing rule before deduplicating its value: two rules that
    produce the same alternative answer can carry different boundary classes.
    """
    for r in [alt.reason for alt in others if alt.reason is not None] + list(extra_reasons or []):
        if r not in REASONS:
            raise ValueError(f"unknown boundary reason {r!r}")
        if r in RETIRED_REASONS:
            raise ValueError(f"retired boundary reason {r!r}")
    differing = [a for a in others if a.value != default.value]
    reasons = sorted({a.reason for a in differing if a.reason} | set(extra_reasons or []))
    # One rule for extras on both paths (tasks.common.gold_from_values does the same): an
    # extra reason that no differing alternative carries takes its reason default.
    pairs = [(a.rule, a.reason) for a in differing if a.reason]
    explained = {reason for _, reason in pairs}
    boundary_classes = boundary_classes_for(
        pairs, extra_reasons=[r for r in (extra_reasons or []) if r not in explained], answer_name=name,
        premorbid_recorded=premorbid_recorded,
    ) if reasons else []
    alts = [default]
    seen = {repr(default.value)}
    for a in differing:
        if repr(a.value) not in seen:
            alts.append(a)
            seen.add(repr(a.value))
    return Answer(
        name=name,
        as_of=pd.Timestamp(as_of),
        value=default.value,
        components=dict(components or {}),
        codified=not reasons,
        reasons=reasons,
        alternatives=alts if reasons else [default],
        margin=dict(margin or {}),
        note=note,
        boundary_classes=boundary_classes,
    )
