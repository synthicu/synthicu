"""Shared pieces of the tasks module: questions, solutions, times, validity rules and tags.

Rules:
- Gold comes only from views: make_view(stay, T) and, for update and revision items, a view at the earlier time.
  A solver receives `view_at(t)`, a function returning the view it may use for time t; the generator and the
  engine agent pass make_view, the future-peeking agent passes make_view at t + 48 h.
- A result is valid when the record itself does not mark it otherwise: the view drops entered-in-error rows and
  applies amendments; a row with no value (withheld), a row whose comment says haemolysed and a row whose comment
  marks an artefact are left out. A result reported as "<N" or ">N" is valid and has the value N (`reported_limit`).
- The uncommented-jump rule (JUMP_RULES) is disabled by default for round one.
  Its optional setting retains the rule for future context-aware work.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from synthicu import LABEL
from synthicu.chart_comments import ARTEFACT_RE, HAEMOLYSED_RE
from synthicu.items import ITEMS
from synthicu.record.view import StayView
from synthicu.tasks.schema import Gold

HOUR = pd.Timedelta(hours=1)
NOT_MET = "not_met"
NONE_ITEM = "none"
FUTURE_SHIFT = pd.Timedelta(hours=48)
TIME_TOLERANCE_MIN = 60.0  # times to the hour

ViewAt = Callable[[pd.Timestamp], StayView]


# ---------------------------------------------------------------------------
# Questions and solutions
# ---------------------------------------------------------------------------


@dataclass
class Question:
    """What an item asks, in structured form. The prompt is rendered from it and parsed back into it."""

    family: str
    kind: str  # e.g. "latest_value", "score", "first_time", "update", "pending", "trend", "revision"
    stay_id: str
    as_of: pd.Timestamp
    key: str = ""  # item key, answer name or criterion kind
    window_start: pd.Timestamp | None = None
    params: dict = field(default_factory=dict)  # component, hours, t1


@dataclass
class Solution:
    answer_type: str
    gold: Gold
    provenance: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Times and small helpers
# ---------------------------------------------------------------------------


def ts(x: Any) -> pd.Timestamp:
    t = pd.Timestamp(x)
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    return t


def iso(t: Any) -> str | None:
    """ISO 8601 UTC with a trailing Z (the form the tools use)."""
    if t is None or (not isinstance(t, str) and pd.isna(t)):
        return None
    return ts(t).strftime("%Y-%m-%dT%H:%M:%SZ")


def txt(x: Any) -> str:
    if x is None:
        return ""
    try:
        if pd.isna(x):
            return ""
    except (TypeError, ValueError):
        pass
    return str(x)


def split_of(stay_id: str) -> str:
    """About 80% train and 20% test by a stable hash of the stay id (not by the seed)."""
    h = int(hashlib.sha256(f"synthicu-split:{stay_id}".encode()).hexdigest()[:8], 16)
    return "train" if h % 100 < 80 else "test"


def decimals(key: str) -> int:
    d = ITEMS[key].decimals if key in ITEMS else None
    return 1 if d is None else int(d)


STEP_SHARE = 0.49  # of a reporting step: under one half, so no answer is within it of two neighbouring values


def step_tolerance(d: int) -> float:
    """Just under half a reporting step of 10 ** -d: a value read exactly is within it, the neighbouring value is
    not, and no answer is within it of both (at exactly half a step, 94.5 passed for 94 and for 95)."""
    return round(STEP_SHARE * 10 ** (-d), 6)


def value_tolerance(key: str) -> float:
    """The tolerance of a charted value: just under half its reporting step."""
    return step_tolerance(decimals(key))


def rnd(v: float, d: int) -> float:
    out = round(float(v), d)
    return 0.0 if out == 0 else out


def nice_number(v: Any) -> Any:
    if isinstance(v, float) and math.isfinite(v) and v.is_integer() and abs(v) < 1e15:
        return float(v)
    return v


# ---------------------------------------------------------------------------
# Validity of results
# ---------------------------------------------------------------------------

LATE_LAG = {"chart_events": pd.Timedelta(minutes=60), "lab_results": pd.Timedelta(hours=4), "fluid_io": pd.Timedelta(minutes=60)}


def item_table(key: str) -> str:
    return ITEMS[key].table


_LIMIT_RE = re.compile(r"([<>])\s*(\d+(?:\.\d+)?)")


def reported_limit(text: Any) -> tuple[str, float] | None:
    """The sign and the N of a result reported as "<N" or ">N": a valid result with the value N. Any other text, such
    as "Sample haemolysed: potassium not reported", is no result."""
    m = _LIMIT_RE.fullmatch(txt(text).strip())
    return (m[1], float(m[2])) if m else None


def series_upto(view: StayView, key: str, at: pd.Timestamp) -> pd.DataFrame:
    """Current rows of one item (entered-in-error dropped, amendments applied) with event_time <= at. A numeric result
    reported as "<N" or ">N" gets the number N here, once for every question that reads valid rows."""
    df = view.series(key)
    if df.empty:
        return df
    df = df[df["event_time"] <= at].reset_index(drop=True)
    if ITEMS[key].decimals is not None:
        for i in df.index[df["value_num"].isna()]:
            if limit := reported_limit(df.at[i, "value_text"]):
                df.at[i, "value_num"] = limit[1]
    return df


def _flags(df: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    com = df["comment"].astype("string").fillna("")
    haem = com.str.contains(HAEMOLYSED_RE).fillna(False).astype(bool)
    art = com.str.contains(ARTEFACT_RE).fillna(False).astype(bool)
    numeric = ITEMS[df["item_key"].iloc[0]].decimals is not None if len(df) else True
    if numeric:
        missing = df["value_num"].isna()
    else:
        missing = df["value_text"].astype("string").fillna("").str.strip() == ""
    return haem, art, missing.astype(bool)


def valid_rows(view: StayView, key: str, at: pd.Timestamp) -> pd.DataFrame:
    """Valid rows of one item up to `at`, ordered by event time."""
    df = series_upto(view, key, at)
    if df.empty:
        return df
    haem, art, missing = _flags(df)
    return df[~(haem | art | missing)].reset_index(drop=True)


@dataclass
class Latest:
    row: Any  # the latest valid row (a namedtuple-like pandas Series)
    prev: Any | None  # the valid row before it, or None
    value: Any
    implausible: bool
    skipped: set[str]  # kinds of later rows left out: haemolysed, withheld, artefact


def latest_valid(view: StayView, key: str, at: pd.Timestamp) -> Latest | None:
    """The latest valid value of an item at `at`, the valid value before it, and whether it is implausible."""
    allrows = series_upto(view, key, at)
    if allrows.empty:
        return None
    haem, art, missing = _flags(allrows)
    ok = ~(haem | art | missing)
    v = allrows[ok].reset_index(drop=True)
    if v.empty:
        return None
    last = v.iloc[-1]
    prev = v.iloc[-2] if len(v) > 1 else None
    later = (allrows["event_time"] >= last["event_time"]) & ~ok
    skipped = set()
    if bool((later & haem).any()):
        skipped.add("haemolysed")
    if bool((later & missing).any()):
        skipped.add("withheld")
    if bool((later & art).any()):
        skipped.add("artefact")
    numeric = ITEMS[key].decimals is not None
    value = float(last["value_num"]) if numeric else txt(last["value_text"])
    imp = numeric and prev is not None and jump_implausible(key, last, prev)
    return Latest(last, prev, value, bool(imp), skipped)


# Unflagged implausible values: (lookback, kind, limit, upper). kind "drop": latest at least `limit` below the
# previous valid value; "abs": differs by at least `limit`; "rise": at least `limit` above; "rel": differs by at
# least `limit` x the previous value. `upper` is (threshold, inclusive), or None for no upper bound.
UNCOMMENTED_JUMP_ENABLED = False

JUMP_RULES: dict[str, tuple[pd.Timedelta, str, float, tuple[float, bool] | None]] = {
    "spo2": (2 * HOUR, "drop", 8.0, (88.0, False)),
    "map_art": (2 * HOUR, "drop", 15.0, None),
    "sbp_art": (2 * HOUR, "drop", 15.0, None),
    "hr": (2 * HOUR, "abs", 30.0, None),
    "rr": (2 * HOUR, "abs", 12.0, None),
    "temp": (6 * HOUR, "drop", 1.5, (35.5, True)),
    "k": (30 * HOUR, "abs", 1.0, None),
    "na": (30 * HOUR, "abs", 8.0, None),
    "cl": (30 * HOUR, "abs", 8.0, None),
    "glucose": (30 * HOUR, "rise", 10.0, None),
    "creatinine": (30 * HOUR, "rel", 0.35, None),
    "hb": (30 * HOUR, "abs", 25.0, None),
    "platelets": (30 * HOUR, "rel", 0.4, None),
}


def jump_implausible(key: str, last: Any, prev: Any) -> bool:
    if not UNCOMMENTED_JUMP_ENABLED:
        return False
    rule = JUMP_RULES.get(key)
    if rule is None or prev is None:
        return False
    lookback, kind, limit, upper = rule
    if pd.Timestamp(last["event_time"]) - pd.Timestamp(prev["event_time"]) > lookback:
        return False
    v, p = float(last["value_num"]), float(prev["value_num"])
    if upper is not None:
        threshold, inclusive = upper
        if not (v <= threshold if inclusive else v < threshold):
            return False
    if kind == "drop":
        return p - v >= limit - 1e-9
    if kind == "rise":
        return v - p >= limit - 1e-9
    if kind == "abs":
        return abs(v - p) >= limit - 1e-9
    if kind == "rel":
        return p > 0 and abs(v - p) / p >= limit - 1e-9
    return False


# ---------------------------------------------------------------------------
# Tags from visible data
# ---------------------------------------------------------------------------


def row_tags(view: StayView, table: str, row: Any) -> set[str]:
    out: set[str] = set()
    lag = pd.Timestamp(row["available_time"]) - pd.Timestamp(row["event_time"])
    if lag >= LATE_LAG.get(table, HOUR):
        out.add("late_entry")
    st = txt(row.get("status"))
    if st in ("amended", "corrected") or txt(row.get("supersedes_row_id")):
        vis = view.visible[table]
        sup = txt(row.get("supersedes_row_id"))
        if st in ("amended", "corrected"):
            out.add("amended")
        elif sup and not vis[vis["row_id"] == sup].empty:
            out.add("amended")
    if "corrected entry" in txt(row.get("comment")).lower():
        out.add("entered_in_error")
    return out


def item_history_tags(view: StayView, key: str, since: pd.Timestamp) -> set[str]:
    """Entered-in-error rows of the item charted since `since` (visible at the view's as_of)."""
    tbl = view.current[item_table(key)]
    df = tbl[(tbl["item_key"] == key) & (tbl["event_time"] >= since)]
    return {"entered_in_error"} if (df["status"] == "entered_in_error").any() else set()


def weight_discrepancy(view: StayView, at: pd.Timestamp, limit: float = 0.05) -> bool:
    ce = view.table("chart_events")
    est = ce[(ce["item_key"] == "weight_estimated") & (ce["event_time"] <= at)]["value_num"].dropna()
    meas = ce[(ce["item_key"] == "weight_measured") & (ce["event_time"] <= at)]["value_num"].dropna()
    if est.empty or meas.empty:
        return False
    e, m = float(est.iloc[0]), float(meas.iloc[-1])
    return e > 0 and abs(m - e) / e >= limit - 1e-9


def window_late_fluid(view: StayView, start: pd.Timestamp, end: pd.Timestamp) -> bool:
    f = view.table("fluid_io")
    f = f[(f["event_time"] > start) & (f["event_time"] <= end)]
    return bool(((f["available_time"] - f["event_time"]) >= LATE_LAG["fluid_io"]).any())


def window_artefact(view: StayView, start: pd.Timestamp, end: pd.Timestamp) -> bool:
    for table in ("chart_events", "lab_results"):
        df = view.table(table)
        df = df[(df["event_time"] > start) & (df["event_time"] <= end)]
        if df.empty:
            continue
        if df["comment"].astype("string").fillna("").str.contains(ARTEFACT_RE).fillna(False).any():
            return True
    return False


def collect_row_ids(obj: Any, out: set[str] | None = None) -> set[str]:
    """Every value under a key named row_id or *_row_id(s) in an Answer's components."""
    out = set() if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and (k == "row_id" or k.endswith("row_id")) and isinstance(v, str):
                out.add(v)
            elif isinstance(k, str) and (k == "row_ids" or k.endswith("row_ids")) and isinstance(v, (list, tuple)):
                out.update(x for x in v if isinstance(x, str))
            else:
                collect_row_ids(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            collect_row_ids(v, out)
    return out


def gold_from_values(
    default: Any, alternatives: list[Any], reasons: list[str], tolerance: float | None,
    *, rule_reasons: list[tuple[str, str | None]] | None = None, answer_name: str | None = None,
    premorbid_recorded: bool | None = None, boundary_classes: list[str] | None = None,
) -> Gold:
    """Keep the existing key and classify all differing rules before deduplication.

    The value/tolerance filter controls accepted alternative values only. Rules
    that reach the same value still contribute their distinct boundary classes.
    An Answer can supply classes computed before its own value deduplication.
    """
    if rule_reasons is not None and len(rule_reasons) != len(alternatives):
        raise ValueError("alternative rules must align with alternative values")
    pairs = [(rule, reason) for value, (rule, reason) in zip(alternatives, rule_reasons or [])
             if value != default and reason is not None]
    explained = {reason for _, reason in pairs}
    reasons = sorted(set(reasons))
    classes = []
    if reasons and boundary_classes is not None:
        classes = list(boundary_classes)
    elif reasons:
        # Imported here, not at module level: serving and scoring load this module without the answers engine
        # (serving must not need it). Only task generation reaches this path.
        from synthicu.answers.boundary import boundary_classes_for
        classes = boundary_classes_for(
            pairs, extra_reasons=[reason for reason in reasons if reason not in explained],
            answer_name=answer_name, premorbid_recorded=premorbid_recorded)
    alts: list[Any] = []
    for a in alternatives:
        if a is None or _same(a, default, tolerance) or any(_same(a, b, tolerance) for b in alts):
            continue
        alts.append(a)
    return Gold(codified=not reasons, value=default, tolerance=tolerance, alternatives=alts,
                boundary_reasons=reasons, boundary_classes=classes)


def _same(a: Any, b: Any, tol: float | None) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= (tol or 0.0) + 1e-9
    return a == b


__all__ = ["LABEL", "Question", "Solution", "ViewAt", "iso", "ts", "split_of", "latest_valid", "valid_rows", "JUMP_RULES"]
