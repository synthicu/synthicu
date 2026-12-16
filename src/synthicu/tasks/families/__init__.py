"""Task families. Each module's solve(question, view_at) returns a Solution (gold, provenance,
tags) computed only from the views view_at gives, or None when the question has no answer in the record.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from synthicu.tasks.common import Question, Solution, ViewAt
from synthicu.tasks.families import allergy, first_time, latest_value, medication, pending, revision, score_at_time, trend, update

SOLVERS = {
    "latest_value": latest_value.solve,
    "score_at_time": score_at_time.solve,
    "first_time": first_time.solve,
    "update": update.solve,
    "pending": pending.solve,
    "trend": trend.solve,
    "revision": revision.solve,
    "allergy": allergy.solve,
    "medication": medication.solve,
}


def solve(q: Question, view_at: ViewAt) -> Solution | None:
    return SOLVERS[q.family](q, view_at)
