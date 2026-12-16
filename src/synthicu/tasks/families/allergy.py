"""Recorded allergy status from the as-of view.

Unconfirmed labels are still recorded labels. This asks what the chart says,
not whether the patient has a confirmed clinical allergy.
Synthetic data. Clinically unreviewed.
"""

from synthicu.schema import ALLERGY_KEYS
from synthicu.tasks.common import NONE_ITEM, Question, Solution, ViewAt, txt
from synthicu.tasks.schema import Gold

NKDA = "no_known_drug_allergies"


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    rows = view_at(q.as_of).table("allergies")
    rows = rows[rows["allergy_key"].isin(ALLERGY_KEYS)]
    if rows.empty:
        return None  # No status on the chart is not a negative answer.
    classes = sorted({txt(key) for key in rows["allergy_key"] if key != NKDA})
    provenance = sorted({txt(rid) for rid in rows["row_id"] if txt(rid)})
    if q.key == "recorded":
        return Solution("enum", Gold(True, "yes" if classes else "no"), provenance, [])
    if q.key == "classes":
        return Solution("list", Gold(True, classes or [NONE_ITEM]), provenance, [])
    raise ValueError("unknown allergy question")
