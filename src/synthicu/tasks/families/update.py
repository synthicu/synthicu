"""Family 4, update: which stated criteria changed status between S and T because of newly visible results.

Each criterion is judged on the latest valid result drawn at or before the time in question, as the record
stood then: status at S from the view at S, status at T from the view at T. A criterion with no valid result is not
met. The answer is the sorted list of criterion keys whose status differs, or ["none"]. When a status at S or T
rests on a value the uncommented-jump rule marks implausible, and judging that value an artefact (using the valid value before
it) changes the list, the item is a boundary item (judgement_input) with that list as the alternative.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from synthicu.tasks.common import NONE_ITEM, Question, Solution, ViewAt, gold_from_values, latest_valid, txt
from synthicu.tasks.templates import CRITERIA


def _met(value: float | None, op: str, thr: float) -> bool:
    if value is None:
        return False
    return value > thr + 1e-9 if op == ">" else value < thr - 1e-9


def statuses(view, at) -> tuple[dict[str, bool], dict[str, bool], dict[str, str], bool]:
    """Status of each criterion as charted, status when implausible values are set aside, the row behind each
    status, and whether any implausible value was involved."""
    st, alt, rows, involved = {}, {}, {}, False
    for key, item, op, thr, _ in CRITERIA:
        lv = latest_valid(view, item, at)
        if lv is None:
            st[key] = alt[key] = False
            continue
        rows[key] = txt(lv.row["row_id"])
        st[key] = _met(lv.value, op, thr)
        if lv.implausible:
            involved = True
            alt[key] = _met(float(lv.prev["value_num"]), op, thr)
        else:
            alt[key] = st[key]
    return st, alt, rows, involved


def _answer(a: dict[str, bool], b: dict[str, bool]) -> list[str]:
    changed = sorted(k for k in a if a[k] != b[k])
    return changed or [NONE_ITEM]


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    s, t = q.window_start, q.as_of
    if s is None or s >= t:
        return None
    vs, vt = view_at(s), view_at(t)
    st_s, alt_s, rows_s, inv_s = statuses(vs, s)
    st_t, alt_t, rows_t, inv_t = statuses(vt, t)
    value = _answer(st_s, st_t)
    alts, reasons = [], []
    if inv_s or inv_t:
        a = _answer(alt_s, alt_t)
        if a != value:
            alts.append(a)
            reasons.append("judgement_input")
    changed = [k for k in value if k != NONE_ITEM]
    prov = sorted({rows_t[k] for k in changed if k in rows_t} | {rows_s[k] for k in changed if k in rows_s})
    tags = set()
    labs = vt.table("lab_results")
    new = labs[(labs["available_time"] > s) & (labs["available_time"] <= t)]
    items = {item for _, item, _, _, _ in CRITERIA}
    new = new[new["item_key"].isin(items)]
    if (new["event_time"] <= s).any():
        tags.add("late_entry")
    if (new["status"] == "amended").any():
        tags.add("amended")
    if new["comment"].astype("string").fillna("").str.contains("aemoly").fillna(False).any():
        tags.add("haemolysed")
    if inv_s or inv_t:
        tags.add("artefact")
    return Solution("list", gold_from_values(value, alts, reasons, None,
        rule_reasons=[("uncommented_jump", "judgement_input") for _ in alts]), prov, sorted(tags))
