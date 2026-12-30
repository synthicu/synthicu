"""Task item, gold and response types."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

FAMILIES = ("latest_value", "score_at_time", "first_time", "update", "pending", "trend", "revision", "allergy", "medication")
ANSWER_TYPES = ("number", "integer", "enum", "time", "list", "text")
# The private tag of a latest-value key whose result the chart writes as "<N" or ">N" (tasks.common.reported_limit).
# The key is N, and the scorer also takes the chart's own form.
LIMIT_TAGS = {"<": "below_limit", ">": "above_limit"}


@dataclass
class Gold:
    codified: bool
    value: Any
    tolerance: float | None = None  # absolute tolerance for numbers; minutes for times
    alternatives: list[Any] = field(default_factory=list)
    boundary_reasons: list[str] = field(default_factory=list)
    boundary_classes: list[str] = field(default_factory=list)

    def __post_init__(self):
        allowed = {"record_cannot_settle", "rules_allow_two"}
        if (not isinstance(self.boundary_classes, list)
                or any(not isinstance(value, str) or value not in allowed for value in self.boundary_classes)):
            raise ValueError("invalid boundary classes")
        self.boundary_classes = [] if self.codified else sorted(set(self.boundary_classes))


@dataclass
class TaskItem:
    task_id: str
    family: str
    stay_id: str
    as_of: str  # ISO 8601, UTC
    prompt: str
    answer_type: str
    gold: Gold
    window_start: str | None = None
    provenance_row_ids: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    def public(self) -> dict:
        """What an agent may see: everything except gold, provenance and tags.

        Tags such as "amended", "haemolysed" or "late_entry" would hint at the answer, so they
        are kept for reporting only. The split tag is the one exception.
        """
        d = asdict(self)
        d.pop("gold")
        d.pop("provenance_row_ids")
        d["tags"] = [t for t in self.tags if t.startswith("split:")]
        return d

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Response:
    task_id: str
    answer: Any
    boundary_flag: bool = False
    note: str = ""
