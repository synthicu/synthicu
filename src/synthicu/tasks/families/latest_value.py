"""Family 1, latest value: the latest valid charted value of an item at T.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

from synthicu.tasks.common import Question, Solution, ViewAt, decimals, gold_from_values, item_history_tags, item_table, latest_valid, reported_limit, rnd, row_tags, txt, value_tolerance
from synthicu.tasks.schema import LIMIT_TAGS
from synthicu.tasks.templates import LATEST_ENUM


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    t = q.as_of
    view = view_at(t)
    lv = latest_valid(view, q.key, t)
    if lv is None:
        return None
    table = item_table(q.key)
    tags = row_tags(view, table, lv.row) | lv.skipped | item_history_tags(view, q.key, t - _lookback(q.key))
    prov = [txt(lv.row["row_id"])]
    if q.key in LATEST_ENUM:
        return Solution("enum", gold_from_values(lv.value, [], [], None), prov, sorted(tags))
    if limit := reported_limit(lv.row["value_text"]):
        tags.add(LIMIT_TAGS[limit[0]])
    d = decimals(q.key)
    value = rnd(lv.value, d)
    alts, reasons = [], []
    if lv.implausible:
        tags.add("artefact")
        reasons.append("judgement_input")
        alts.append(rnd(float(lv.prev["value_num"]), d))
        prov.append(txt(lv.prev["row_id"]))
    return Solution("number", gold_from_values(value, alts, reasons, value_tolerance(q.key),
        rule_reasons=[("uncommented_jump", "judgement_input") for _ in alts]), prov, sorted(tags))


def _lookback(key: str):
    import pandas as pd

    return pd.Timedelta(hours=30) if item_table(key) == "lab_results" else pd.Timedelta(hours=4)
