"""Revision check: does an answer for a window change when entries for that window arrive later?

Used by the tasks module for late-entry revision items. Both views must be of the same
stay; the later view is evaluated at the earlier view's as_of, so it reports the same window as recorded later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from synthicu.answers.boundary import Answer
from synthicu.answers.common import iso, same_value
from synthicu.record.view import StayView


@dataclass
class Revision:
    """One answer for the window ending at T1, as recorded at T1 and as recorded at T2."""

    name: str
    window_end: pd.Timestamp
    recorded_later: pd.Timestamp
    value_now: Any
    value_later: Any
    changed: bool  # the values differ (beyond floating-point noise)
    material: bool  # the values differ by more than the tolerance registered for the answer (50 mL for a 24 h fluid balance)
    difference: float | None
    # The tolerance registered for the answer, which `material` used. The name is kept. It is the tolerance of a
    # score item. A revision task item asks for the difference and is scored within 0.49 mL.
    scoring_tolerance: float | None
    answer_now: Answer
    answer_later: Answer
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "window_end": iso(self.window_end),
            "recorded_later": iso(self.recorded_later),
            "value_now": self.value_now,
            "value_later": self.value_later,
            "changed": self.changed,
            "material": self.material,
            "difference": self.difference,
            "scoring_tolerance": self.scoring_tolerance,
            "reasons": list(self.reasons),
        }


def _registered_tolerance(fn: Callable[..., Answer]) -> float | None:
    from synthicu.answers.registry import REGISTRY

    spec = next((s for s in REGISTRY.values() if s.fn is fn), None)
    return None if spec is None or spec.tolerance is None else float(spec.tolerance)


def revision_check(fn: Callable[..., Answer], view_now: StayView, view_later: StayView, *, tolerance: float | None = None, **options: Any) -> Revision:
    """Compare fn on view_now with fn on view_later evaluated at view_now.as_of: the same window, as recorded
    later (a late entry; the revision task family).

    `changed` is True when the two values differ at all; `material` when they differ by more than `tolerance`
    (default: the registered tolerance of fn, 0 when fn is not registered). `reasons` is ["late_entry"] when
    changed.

    `material` and `scoring_tolerance` use the tolerance registered for the answer itself, 50 mL for
    `fluid_balance_24h`. That is the tolerance of a score item. A revision task item asks for the difference
    between the two values and is scored within 0.49 mL, so a change that is not
    material here still makes "0, unchanged" a wrong answer there. The tasks module reads only the two values.
    """
    if view_now.stay_id != view_later.stay_id:
        raise ValueError("revision_check needs two views of the same stay")
    if view_later.as_of < view_now.as_of:
        raise ValueError("view_later must not be earlier than view_now")
    tol = _registered_tolerance(fn) if tolerance is None else float(tolerance)
    t = view_now.as_of
    a_now = fn(view_now, **options)
    a_later = fn(view_later, at=t, **options)
    v1, v2 = a_now.value, a_later.value
    numeric = isinstance(v1, (int, float)) and isinstance(v2, (int, float)) and not isinstance(v1, bool) and not isinstance(v2, bool)
    diff = round(float(v2) - float(v1), 6) if numeric else None
    changed = not same_value(v1, v2)
    material = changed and (not numeric or abs(diff) > (tol or 0.0) + 1e-9)
    return Revision(
        name=a_now.name,
        window_end=t,
        recorded_later=view_later.as_of,
        value_now=v1,
        value_later=v2,
        changed=bool(changed),
        material=bool(material),
        difference=diff,
        scoring_tolerance=tol,
        answer_now=a_now,
        answer_later=a_later,
        reasons=["late_entry"] if changed else [],
    )
