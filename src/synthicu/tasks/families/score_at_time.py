"""Family 2, score at T: the first-release answers in synthicu.answers.registry.REGISTRY, and SOFA components.

Gold is the Answer itself: codified, value, the registered tolerance, the Answer's alternative values and
Answer.reasons. A SOFA component is read from the SOFA total's components, which hold each component's score, its
alternatives (only those that differ) and its flags; this is what sofa(view, component=...) resolves (tested).

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import pandas as pd

from synthicu.answers.registry import REGISTRY
from synthicu.tasks.common import (
    Question,
    Solution,
    ViewAt,
    collect_row_ids,
    gold_from_values,
    weight_discrepancy,
    window_artefact,
    window_late_fluid,
)

WEIGHT_DEPENDENT = {"noradrenaline_equivalent", "kdigo", "sofa", "sofa2"}
FLUID_DEPENDENT = {"fluid_balance_24h", "kdigo"}


def answer_for(q: Question, view_at: ViewAt):
    """The registry Answer an item reads (the SOFA total for a component item)."""
    view = view_at(q.as_of)
    return REGISTRY[q.key].fn(view, at=q.as_of)


def solve(q: Question, view_at: ViewAt, answer=None) -> Solution | None:
    spec = REGISTRY[q.key]
    ans = answer if answer is not None else answer_for(q, view_at)
    comp = q.params.get("component")
    if comp:
        c = ans.components.get(comp)
        if not isinstance(c, dict) or c.get("score") is None:
            return None
        alts = c.get("alternatives", [])
        reasons = sorted({a["reason"] for a in alts if a.get("reason")} | set(c.get("flags", [])))
        gold = gold_from_values(int(c["score"]),
            [int(a["score"]) if a.get("score") is not None else None for a in alts], reasons, 0,
            rule_reasons=[(a["rule"], a.get("reason")) for a in alts], answer_name=ans.name)
        prov = sorted(collect_row_ids(c))
        answer_type = "integer"
    else:
        if ans.value is None:
            return None
        if spec.answer_type == "integer":
            value = int(ans.value)
            alts = [int(a.value) for a in ans.alternatives[1:] if a.value is not None]
        else:
            value = float(ans.value)
            alts = [float(a.value) for a in ans.alternatives[1:] if a.value is not None]
        gold = gold_from_values(value, alts, list(ans.reasons), spec.tolerance,
                                boundary_classes=ans.boundary_classes)
        prov = sorted(collect_row_ids(ans.components))
        answer_type = spec.answer_type
    view = view_at(q.as_of)
    t = q.as_of
    tags: set[str] = set()
    if q.key in WEIGHT_DEPENDENT and weight_discrepancy(view, t):
        tags.add("weight_discrepancy")
    if q.key in FLUID_DEPENDENT and window_late_fluid(view, t - pd.Timedelta(hours=24), t):
        tags.add("late_entry")
    if window_artefact(view, t - pd.Timedelta(hours=24), t):
        tags.add("artefact")
    if _missing(ans, comp):
        tags.add("missing_window")
    if any(st == "amended" for st in _statuses(view, prov)):
        tags.add("amended")
    return Solution(answer_type, gold, prov, sorted(tags))


def _missing(ans, comp: str | None) -> bool:
    comps = ans.components
    if ans.name in ("sofa", "sofa2"):
        names = [comp] if comp else [k for k, v in comps.items() if isinstance(v, dict) and "score" in v]
        return any(isinstance(comps.get(n), dict) and comps[n].get("missing") for n in names)
    if ans.name == "kdigo":
        return comps.get("urine_output_stage") == "insufficient_data"
    return False


def _statuses(view, row_ids: list[str]) -> list[str]:
    if not row_ids:
        return []
    ids = set(row_ids)
    out = []
    for table in ("lab_results", "chart_events", "fluid_io"):
        df = view.current[table]
        hit = df[df["row_id"].isin(ids)]
        out.extend(str(s) for s in hit["status"].dropna())
    return out
