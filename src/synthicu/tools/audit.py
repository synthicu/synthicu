"""Checks on anything served to agents: tool outputs, server responses and FHIR bundles.

`audit(obj, as_of)` lists problems:
- a timestamp after T except a prescription's planned end and next due time in their exact tool/FHIR locations;
- an oracle table name, or an oracle-only column name used as a key or quoted in text
  (names from synthicu.schema.ORACLE_SCHEMA; this module never imports synthicu.oracle);
- a text field that states a computed score (binding rule 6).

Used by the tests; cheap enough to call on any response.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import re
from typing import Any, Iterator

import pandas as pd

from synthicu import schema

# ISO 8601 date-times with a zone, and plain "YYYY-MM-DD HH:MM" times (tz-naive means UTC),
# so a time written into note text is checked too.
ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)")

SCORE_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"\bq?SOFA(?:[\s-]?2)?\b"),  # case-sensitive: "sofa bed" is furniture
    re.compile(r"\bsofa\s+(?:score|total|of\s+\d)", re.I),
    re.compile(r"\bKDIGO\b", re.I),
    re.compile(r"\bNEWS\s?2\b|\bNEWS\s+score\b"),
    re.compile(r"\bsepsis[\s-]?3\b", re.I),
    re.compile(r"\b(?:mild|moderate|severe)\s+ARDS\b", re.I),
    re.compile(r"\bARDS\s+(?:severity|grade|category)\b", re.I),
    re.compile(r"\bAKI\s+stage\b|\bstage\s*[123]\s+(?:AKI|acute kidney injury)\b", re.I),
)


def oracle_table_names() -> set[str]:
    return set(schema.ORACLE_SCHEMA)


def oracle_only_columns() -> set[str]:
    """Oracle column names that no visible table uses."""
    visible = set(schema.COMMON)
    for cols in schema.SPECIFIC.values():
        visible |= set(cols)
    oracle = set()
    for cols in schema.ORACLE_SCHEMA.values():
        oracle |= set(cols)
    return oracle - visible


# Distinctive oracle names that must not appear even inside text (short generic ones such as
# "time", "value" or the driver letters are checked as keys only). oracle_phase is a reserved name,
# checked in text like the others; it is not a column (the phase column lives in oracle_latent).
_DISTINCTIVE = {c for c in oracle_only_columns() if "_" in c} | oracle_table_names() | {"oracle_phase"}
_ORACLE_WORD = re.compile(r"\boracle\b", re.I)


def iter_strings(obj: Any) -> Iterator[tuple[str, str]]:
    """(path, string) for every string value, recursively."""
    stack: list[tuple[str, Any]] = [("$", obj)]
    while stack:
        path, o = stack.pop()
        if isinstance(o, str):
            yield path, o
        elif isinstance(o, dict):
            for k, v in o.items():
                stack.append((f"{path}.{k}", v))
        elif isinstance(o, (list, tuple)):
            for i, v in enumerate(o):
                stack.append((f"{path}[{i}]", v))


def iter_keys(obj: Any) -> Iterator[tuple[str, str]]:
    stack: list[tuple[str, Any]] = [("$", obj)]
    while stack:
        path, o = stack.pop()
        if isinstance(o, dict):
            for k, v in o.items():
                yield path, str(k)
                stack.append((f"{path}.{k}", v))
        elif isinstance(o, (list, tuple)):
            for i, v in enumerate(o):
                stack.append((f"{path}[{i}]", v))


def timestamps(obj: Any) -> Iterator[tuple[str, pd.Timestamp]]:
    """(path, UTC tz-naive Timestamp) for every ISO date-time found in any string."""
    for path, s in iter_strings(obj):
        for m in ISO_RE.finditer(s):
            t = pd.Timestamp(m.group(1))
            if t.tzinfo is not None:
                t = t.tz_convert("UTC").tz_localize(None)
            yield path, t


def score_mentions(text: str) -> list[str]:
    return [m.group(0) for p in SCORE_PATTERNS for m in p.finditer(text)]


def _intention_paths(obj: Any, path: str = "$") -> set[str]:
    """Only the planned end and the next due time of a prescription may exceed the episode clock.

    Match its exact tool/FHIR locations, never arbitrary start/end fields or note text. Every
    prescription starts at or before the minute it is written, so
    its start is no longer an intention that can lie after T. The next due time of a regular course
    is an intention known at T: it reads only the course's anchor, schedule and interval.
    """
    paths = set()
    stack = [(path, obj)]
    while stack:
        path, obj = stack.pop()
        if isinstance(obj, dict):
            if obj.get("tool") == "get_prescriptions":
                for i, row in enumerate(obj.get("prescriptions", [])):
                    if isinstance(row, dict):
                        paths.add(f"{path}.prescriptions[{i}].planned_end_time")
                        paths.add(f"{path}.prescriptions[{i}].next_due_time")
            if obj.get("resourceType") == "MedicationRequest":
                for i, dosage in enumerate(obj.get("dosageInstruction", [])):
                    if isinstance(dosage, dict):
                        paths.add(f"{path}.dosageInstruction[{i}].timing.repeat.boundsPeriod.end")
            stack.extend((f"{path}.{k}", value) for k, value in obj.items())
        elif isinstance(obj, (list, tuple)):
            stack.extend((f"{path}[{i}]", value) for i, value in enumerate(obj))
    return paths


def audit(obj: Any, as_of: Any | None = None, *, check_keys: bool = True, check_scores: bool = True) -> list[str]:
    """Problems found in a served object; empty when it is clean.

    check_keys=False for FHIR resources, whose element names (such as "value") are fixed by the
    FHIR specification and cannot carry oracle data. check_scores=False for objects that are not
    chart content (for example a task prompt, which may name the score it asks for).
    """
    problems = []
    if as_of is not None:
        t = pd.Timestamp(as_of)
        if t.tzinfo is not None:
            t = t.tz_convert("UTC").tz_localize(None)
        intentions = _intention_paths(obj)
        for path, ts in timestamps(obj):
            if ts > t and path not in intentions:
                problems.append(f"{path}: timestamp {ts.isoformat()} is after as_of {t.isoformat()}")
    if check_keys:
        bad_keys = oracle_only_columns() | oracle_table_names()
        for path, k in iter_keys(obj):
            if k in bad_keys:
                problems.append(f"{path}: oracle name {k!r} used as a key")
    for path, s in iter_strings(obj):
        low = s.lower()
        for name in _DISTINCTIVE:
            if name in low:
                problems.append(f"{path}: oracle name {name!r} in text")
        if _ORACLE_WORD.search(s):
            problems.append(f"{path}: the word 'oracle' in served text")
        if check_scores:
            for m in score_mentions(s):
                problems.append(f"{path}: states a computed score ({m!r})")
    return problems
