"""Family 6, trend: the latest valid value at or before T minus the first valid value charted after the window
start (T minus the window hours). Validity as for latest values; an implausible latest value (the uncommented-jump rule) makes it
a boundary item whose alternative uses the valid value before it.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from synthicu.tasks.common import (
    Question,
    Solution,
    ViewAt,
    decimals,
    gold_from_values,
    item_table,
    latest_valid,
    rnd,
    row_tags,
    txt,
    valid_rows,
    value_tolerance,
)


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    t, ws = q.as_of, q.window_start
    if ws is None:
        return None
    view = view_at(t)
    rows = valid_rows(view, q.key, t)
    rows = rows[rows["event_time"] > ws]
    if len(rows) < 2:
        return None
    lv = latest_valid(view, q.key, t)
    if lv is None or txt(lv.row["row_id"]) != txt(rows.iloc[-1]["row_id"]):
        return None
    first = rows.iloc[0]
    d = decimals(q.key)
    value = rnd(lv.value - float(first["value_num"]), d)
    alts, reasons, prov = [], [], [txt(first["row_id"]), txt(lv.row["row_id"])]
    tags = row_tags(view, item_table(q.key), lv.row) | lv.skipped
    if lv.implausible:
        tags.add("artefact")
        reasons.append("judgement_input")
        alts.append(rnd(float(lv.prev["value_num"]) - float(first["value_num"]), d))
        prov.append(txt(lv.prev["row_id"]))
    return Solution("number", gold_from_values(value, alts, reasons, value_tolerance(q.key),
        rule_reasons=[("uncommented_jump", "judgement_input") for _ in alts]), prov, sorted(tags))
