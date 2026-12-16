"""Registry of codified answers. Other modules (viewer, tasks) import REGISTRY; keep the interface stable.

Every fn takes a StayView (plus optional keyword options) and returns synthicu.answers.boundary.Answer built
with boundary.resolve. `answer_type` is one of synthicu.tasks.schema.ANSWER_TYPES; `tolerance` is the absolute
tolerance for numeric answers (None for exact); `release` is "first" or "second".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from synthicu.answers.ards import ards_berlin, ards_global
from synthicu.answers.boundary import Answer
from synthicu.answers.derived import anion_gap, corrected_sodium, lactate_change_6h, pf_ratio, sf_ratio, shock_index
from synthicu.answers.dka import dka_resolution
from synthicu.answers.fluids import fluid_balance_24h
from synthicu.answers.kdigo import kdigo, kdigo_rules
from synthicu.answers.news2 import news2
from synthicu.answers.revision import Revision, revision_check
from synthicu.answers.sepsis import sepsis3, sepsis3_at_t, septic_shock, septic_shock_at_t
from synthicu.answers.sofa import sofa
from synthicu.answers.sofa2 import sofa2
from synthicu.answers.vasoactive import noradrenaline_equivalent
from synthicu.record.view import StayView


@dataclass(frozen=True)
class AnswerSpec:
    name: str
    fn: Callable[..., Answer]
    answer_type: str
    tolerance: float | None
    release: str  # "first" | "second"


_SPECS: list[AnswerSpec] = [
    AnswerSpec("sofa", sofa, "integer", 0, "first"),
    AnswerSpec("sofa2", sofa2, "integer", 0, "first"),
    AnswerSpec("kdigo", kdigo, "integer", 0, "first"),
    AnswerSpec("noradrenaline_equivalent", noradrenaline_equivalent, "number", 0.01, "first"),
    AnswerSpec("fluid_balance_24h", fluid_balance_24h, "number", 50.0, "first"),
    AnswerSpec("pf_ratio", pf_ratio, "number", 5.0, "first"),
    AnswerSpec("sf_ratio", sf_ratio, "number", 5.0, "first"),
    AnswerSpec("anion_gap", anion_gap, "number", 0.5, "first"),
    AnswerSpec("corrected_sodium", corrected_sodium, "number", 1.0, "first"),
    AnswerSpec("lactate_change_6h", lactate_change_6h, "number", 0.2, "first"),
    AnswerSpec("shock_index", shock_index, "number", 0.05, "first"),
    AnswerSpec("news2", news2, "integer", 0, "second"),
    AnswerSpec("ards_berlin", ards_berlin, "enum", None, "second"),
    AnswerSpec("ards_global", ards_global, "enum", None, "second"),
    AnswerSpec("sepsis3", sepsis3, "enum", None, "second"),
    AnswerSpec("septic_shock", septic_shock, "enum", None, "second"),
    # The same criteria met at T itself, beside met by T; the question says which.
    AnswerSpec("sepsis3_at_t", sepsis3_at_t, "enum", None, "second"),
    AnswerSpec("septic_shock_at_t", septic_shock_at_t, "enum", None, "second"),
    AnswerSpec("dka_resolution", dka_resolution, "enum", None, "second"),
]

REGISTRY: dict[str, AnswerSpec] = {s.name: s for s in _SPECS}


def compute(name: str, view: StayView, **options) -> Answer:
    """Run one registered answer on a view."""
    return REGISTRY[name].fn(view, **options)


# Not registered answers but helpers for other modules: kdigo_rules(ctx, at) is the per-time KDIGO evaluator for
# the tasks module; revision_check compares a window recorded at two times.
__all__ = ["AnswerSpec", "REGISTRY", "compute", "revision_check", "Revision", "kdigo_rules"]
