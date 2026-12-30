"""Agent tools: raw chart data from the StayView at the episode clock T.

`call_tool(view, name, args)` returns a JSON-able dict. Rules:
- every datum comes from the StayView; nothing is read from the full record or the oracle;
- time arguments may narrow a window but never move past T; a request past T returns an error
  object, as does any other bad call;
- windows are half-open, (start, end], so start = T - 24 h gives the usual "last 24 hours";
- times are ISO 8601 UTC with a trailing Z; row, order and specimen ids are opaque keyed hashes
  (common.public_id), so they cannot be inverted to find rows not yet visible;
- outputs carry raw chart data only: no computed scores, no "latest" or "worst" summaries.
  get_fluid_balance adds the plain totals of the current, valid entries in the window;
- as a second line of defence after the view, rows timed after T are dropped and any other time
  after T is blanked, except already visible prescription intentions (start and planned end).

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import difflib
import logging
import re
import weakref
from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from synthicu import LABEL, schema
from synthicu.export import codes as C
from synthicu.export.dictionary import OMISSION_CODES
from synthicu.items import CONDITIONS, DRUGS, FLUID_CATEGORIES, ITEMS, ORGANISMS, PROCEDURES, SPECIMENS
from synthicu.record.view import StayView
from synthicu.tools import schemas as S
from synthicu.tools.prescriptions import (
    STATE_ORDER, course_due_fields, course_starts, dose_timing, holds_by_prescription, omissions_by_prescription,
    prescription_state,
)
from synthicu.tools.common import (
    ToolError, drop_future, id_key_scope, is_infusion, is_na, iso, plain, public_id, split_list, text, to_timestamp,
)

log = logging.getLogger(__name__)

# "pain": the pain score that is charted with an observation set. It is among the categories that get_vitals
# returns by default.
VITAL_CATEGORIES = ("vitals", "neuro", "anthropometry", "pain", "renal", "review", "gastrointestinal", "events", "chest_drain", "lumbar_puncture")  # renal: CRRT circuit events; review: restart reviews; gastrointestinal: the nasogastric aspirate's pH; chest_drain and lumbar_puncture: the bedside procedures' checks
RESPIRATORY_CATEGORIES = ("respiratory",)
GAS_CATEGORIES = ("gas",)
WEIGHT_ITEMS = ("weight_estimated", "weight_measured")

_ITEM_ORDER = {k: i for i, k in enumerate(ITEMS)}
_DRUG_ORDER = {k: i for i, k in enumerate(DRUGS)}
_SORT = ["event_time", "available_time", "row_id"]

ORDER_STATES = ("pending", "resulted", "cancelled")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def call_tool(view: StayView, name: str, args: dict | None = None, *, id_key: str | bytes | None = None) -> dict:
    """Run one tool against the view at T. Bad calls return {"error": ...}; they never raise.

    id_key: the secret for opaque ids (tools.common.public_id); default SYNTHICU_ID_KEY, else a
    random key per process.
    """
    with id_key_scope(id_key):
        return _call(view, name, args)


def _call(view: StayView, name: str, args: dict | None) -> dict:
    fn = _DISPATCH.get(name)
    if fn is None:
        return _error(view, name, f"unknown tool {name!r}; tools: {', '.join(S.TOOL_NAMES)}")
    if isinstance(args, dict):
        args = {k: v for k, v in args.items() if v is not None}  # null means "use the default"
    problems = S.validate_args(name, args)
    if problems:
        return _error(view, name, "; ".join(problems))
    try:
        body = fn(view, dict(args or {}))
    except ToolError as exc:
        return _error(view, name, str(exc))
    except Exception as exc:  # noqa: BLE001 - a bug must not crash the server or echo data in a message
        log.exception("tool %s failed on stay %s at %s", name, view.stay_id, iso(view.as_of))
        return _error(view, name, f"internal error ({type(exc).__name__}); the call was not completed")
    return {**_header(view, name), **body}


def _header(view: StayView, name: str) -> dict:
    return {"tool": name, "stay_id": view.stay_id, "as_of": iso(view.as_of), "label": LABEL}


def _error(view: StayView, name: str, message: str) -> dict:
    return {"error": message, **_header(view, name)}


# ---------------------------------------------------------------------------
# Windows and row access
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    start: pd.Timestamp | None
    end: pd.Timestamp
    filter_on: str

    def describe(self) -> dict:
        return {"start": iso(self.start), "end": iso(self.end), "filter_on": self.filter_on, "start_exclusive": True}


def _window(view: StayView, args: dict) -> Window:
    t = view.as_of
    end = to_timestamp(args["end"]) if "end" in args else t
    # Messages name only as_of, never the requested time, so that no error object carries a time after T.
    if end > t:
        raise ToolError(f"end is after as_of {iso(t)}; the chart cannot be read past the episode clock")
    start = to_timestamp(args["start"]) if "start" in args else None
    if start is not None:
        if start > t:
            raise ToolError(f"start is after as_of {iso(t)}; the chart cannot be read past the episode clock")
        if start >= end:
            raise ToolError(f"start {iso(start)} must be before end {iso(end)}")
    return Window(start, end, args.get("filter_on", "event_time"))


def _in_window(times: pd.Series, w: Window) -> pd.Series:
    """(start, end] membership; missing times are outside every window."""
    mask = times.notna() & (times <= w.end)
    if w.start is not None:
        mask &= times > w.start
    return mask.fillna(False).astype(bool)


def _sanitize(df: pd.DataFrame, t: pd.Timestamp) -> pd.DataFrame:
    return drop_future(df, t)


# Cleaned tables are cached per view object: a view is not changed once made, and the server reuses
# views across the steps of an episode. StayView is an unhashable dataclass, so the cache is keyed
# by id() and each entry is dropped by weakref.finalize when its view is freed.
_CACHE: dict[int, dict] = {}


def _store(view: StayView) -> dict | None:
    key = id(view)
    store = _CACHE.get(key)
    if store is None:
        try:
            weakref.finalize(view, _CACHE.pop, key, None)
        except TypeError:  # not weak-referenceable: no caching
            return None
        store = _CACHE[key] = {}
    return store


def _cached(view: StayView, key: tuple, build: Callable[[], Any]) -> Any:
    store = _store(view)
    if store is None:
        return build()
    if key not in store:
        store[key] = build()
    return store[key]


def _rows(view: StayView, table: str, history: bool) -> pd.DataFrame:
    """Current valid rows, or with history every visible version flagged `superseded`.

    The returned frame is shared through the per-view cache; callers filter it and never mutate it.
    """
    return _cached(view, ("rows", table, history), lambda: _build_rows(view, table, history))


def _build_rows(view: StayView, table: str, history: bool) -> pd.DataFrame:
    if history:
        df = view.visible[table].copy()
        if "superseded" not in df.columns:
            df["superseded"] = False
        later = {}
        for rid, sup in zip(df["row_id"], df["supersedes_row_id"]):
            if not is_na(sup):
                later.setdefault(str(sup), str(rid))
        df["superseded_by"] = df["row_id"].map(lambda r: later.get(str(r)))
    else:
        df = view.table(table).copy()
        df["superseded"] = False
        df["superseded_by"] = None
    # A link to a version that is not visible at T would reveal that the version exists.
    if not df.empty:
        visible_ids = set(view.visible[table]["row_id"].dropna().astype(str))
        hidden = ~df["supersedes_row_id"].astype("string").isin(visible_ids).fillna(False).astype(bool)
        df.loc[hidden, "supersedes_row_id"] = pd.NA
    return drop_future(df, view.as_of, table=table)


def _pid(view: StayView, kind: str, raw: Any) -> str | None:
    return public_id(view.stay_id, kind, raw)


def _common(view: StayView, table: str, r: dict, history: bool, *, format_time=iso) -> dict:
    d = {"row_id": _pid(view, table, r["row_id"]),
         "event_time": format_time(r["event_time"]), "available_time": format_time(r["available_time"])}
    return d


def _tail(view: StayView, table: str, r: dict, history: bool, d: dict) -> dict:
    """Status, version links and history flags, appended to a row dict."""
    d["status"] = text(r.get("status"))
    sup = _pid(view, table, r.get("supersedes_row_id"))
    if sup is not None:
        d["supersedes_row_id"] = sup
    if history:
        d["superseded"] = bool(r.get("superseded", False))
        by = r.get("superseded_by")
        if by is not None and not is_na(by):
            d["superseded_by"] = _pid(view, table, by)
    return d


def _records(df: pd.DataFrame) -> list[dict]:
    return df.to_dict("records") if not df.empty else []


def _sorted(df: pd.DataFrame, cols: list[str] | None = None) -> pd.DataFrame:
    cols = cols or _SORT
    return df.sort_values(cols, kind="stable", na_position="last") if not df.empty else df


# ---------------------------------------------------------------------------
# Item helpers
# ---------------------------------------------------------------------------


def _category(key: str) -> str | None:
    it = ITEMS.get(key)
    return it.category if it is not None else None


def _item_name(key: str) -> str:
    it = ITEMS.get(key)
    return it.name if it is not None else key


def _item_unit(key: str) -> str | None:
    it = ITEMS.get(key)
    return (it.unit or None) if it is not None else None


def _ordered_keys(keys) -> list[str]:
    return sorted({str(k) for k in keys}, key=lambda k: (_ITEM_ORDER.get(k, len(_ITEM_ORDER)), k))


_TOOL_FOR_CATEGORY = {
    **{c: "get_vitals" for c in VITAL_CATEGORIES},
    **{c: "get_respiratory_support" for c in RESPIRATORY_CATEGORIES},
    **{c: "get_blood_gases" for c in GAS_CATEGORIES},
}


def _item_tool(key: str) -> str:
    it = ITEMS.get(key)
    if it is None:
        return "get_vitals"
    if it.table == "lab_results":
        return "get_blood_gases" if it.category in GAS_CATEGORIES else "get_labs"
    return _TOOL_FOR_CATEGORY.get(it.category, "get_vitals")


def _check_items(requested: list[str], tool: str, table: str, view: StayView) -> list[str]:
    present = set(view.visible[table]["item_key"].dropna().astype(str))
    out = []
    for key in requested:
        if key in ITEMS:
            if ITEMS[key].table != table:
                raise ToolError(f"item {key!r} is shown by {_item_tool(key)}, not {tool}")
        elif key not in present:
            hint = difflib.get_close_matches(key, list(ITEMS), n=3)
            more = f"; did you mean {', '.join(hint)}?" if hint else "."
            raise ToolError(f"unknown item {key!r}{more} Use search_items to find item keys.")
        if key not in out:
            out.append(key)
    return out


def _value(view: StayView, table: str, r: dict, item_unit: str | None) -> dict:
    d = {"value_num": plain(r.get("value_num"))}
    vt = text(r.get("value_text"))
    if vt is not None:
        d["value_text"] = vt
    unit = text(r.get("unit"))
    if unit is not None and unit != item_unit:
        d["unit"] = unit
    return d


def _time_formatter() -> Callable[[Any], str | None]:
    """Format each distinct timestamp once within a call, without retaining a view or its rows."""
    times = {}

    def format_time(value):
        if value not in times:
            times[value] = iso(value)
        return times[value]

    return format_time


def _chart_row(view: StayView, r: dict, item_unit: str | None, history: bool, *, format_time=iso) -> dict:
    d = _common(view, "chart_events", r, history, format_time=format_time)
    d.update(_value(view, "chart_events", r, item_unit))
    src = text(r.get("source"))
    if src is not None:
        d["source"] = src
    comment = text(r.get("comment"))
    if comment is not None:
        d["comment"] = comment
    return _tail(view, "chart_events", r, history, d)


def _lab_row(view: StayView, r: dict, item_unit: str | None, history: bool, *, format_time=iso) -> dict:
    d = _common(view, "lab_results", r, history, format_time=format_time)
    d["specimen_id"] = _pid(view, "specimen", r.get("specimen_id"))
    d.update(_value(view, "lab_results", r, item_unit))
    lo, hi = plain(r.get("ref_low")), plain(r.get("ref_high"))
    if lo is not None:
        d["ref_low"] = lo
    if hi is not None:
        d["ref_high"] = hi
    flag = text(r.get("abnormal_flag"))
    if flag is not None:
        d["abnormal_flag"] = flag
    comment = text(r.get("comment"))
    if comment is not None:
        d["comment"] = comment
    return _tail(view, "lab_results", r, history, d)


def _grouped(view: StayView, args: dict, tool: str, table: str, default: Callable[[str], bool], row_fn) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    max_rows = int(args.get("max_rows", S.DEFAULT_MAX_ROWS))
    df = _rows(view, table, history)
    requested = args.get("items")
    if requested is not None:
        keys = _check_items(list(requested), tool, table, view)
        df = df[df["item_key"].isin(keys)]
    else:
        keys = []
        df = df[df["item_key"].astype(str).map(default).astype(bool)] if not df.empty else df
    df = df[_in_window(df[w.filter_on], w)] if not df.empty else df
    # Sorting the selected table once preserves the same order within each item, including ties.
    # Select the tail before converting to records, so small limits do not format a full history.
    grouped = _sorted(df).groupby("item_key", sort=False, observed=True)
    counts = grouped.size().to_dict()
    rows = {}
    format_time = _time_formatter()
    for r in _records(grouped.tail(max_rows)):
        key = r["item_key"]
        rows.setdefault(key, []).append(row_fn(view, r, _item_unit(key), history, format_time=format_time))
    groups = []
    for key in _ordered_keys(list(df["item_key"].dropna().unique()) + keys):
        shown = rows.get(key, [])
        n_rows = int(counts.get(key, 0))
        unit = _item_unit(key)
        groups.append(
            {
                "item_key": key,
                "name": _item_name(key),
                "unit": unit,
                "n_rows": n_rows,
                "truncated": bool(n_rows > len(shown)),
                "rows": shown,
            }
        )
    return {"window": w.describe(), "items": groups}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def get_stay_summary(view: StayView, args: dict) -> dict:
    t = view.as_of
    pats = _records(_sanitize(view.table("patients"), t))
    adms = _records(_sanitize(view.table("admissions"), t))
    dis = _records(_sanitize(view.table("discharges"), t))
    patient = None
    if pats:
        p = pats[-1]
        comorb = split_list(p.get("comorbidities"))
        patient = {
            "patient_id": text(p.get("patient_id")),
            "sex": text(p.get("sex")),
            "age_years": plain(p.get("age_years")),
            "height_cm": plain(p.get("height_cm")),
            "comorbidities": [{"key": k, "name": CONDITIONS.get(k, k)} for k in comorb],
            "premorbid_creatinine": None,
        }
        pc = plain(p.get("premorbid_creatinine_umol_l"))
        if pc is not None:
            patient["premorbid_creatinine"] = {
                "value_num": pc,
                "unit": "umol/L",
                "date": iso(p.get("premorbid_creatinine_date")),
            }
    admission = None
    if adms:
        a = adms[0]
        admission = {"admit_time": iso(a.get("admit_time")), "admit_source": text(a.get("admit_source"))}
    discharge = None
    if dis:
        d = dis[-1]
        discharge = {"discharge_time": iso(d.get("event_time")), "discharge_status": text(d.get("discharge_status")),
                     "available_time": iso(d.get("available_time"))}

    conds = []
    for r in _records(_sorted(_rows(view, "conditions", False))):
        key = text(r.get("condition_key"))
        conds.append(
            _tail(view, "conditions", r, False, {
                "row_id": _pid(view, "conditions", r["row_id"]),
                "condition_key": key,
                "name": CONDITIONS.get(key or "", key),
                "onset_time": iso(r.get("onset_time")),
                "clinical_status": text(r.get("clinical_status")),
                "verification": text(r.get("verification")),
                "event_time": iso(r.get("event_time")),
                "available_time": iso(r.get("available_time")),
            })
        )
    procs = []
    for r in _records(_sorted(_rows(view, "procedures", False), ["start_time", "event_time", "row_id"])):
        key = text(r.get("procedure_key"))
        # A sided row (left or right) carries its side, from the same as-of row; a row with no side
        # keeps its bytes as before, with no key
        side = text(r.get("laterality"))
        procs.append(
            _tail(view, "procedures", r, False, {
                "row_id": _pid(view, "procedures", r["row_id"]),
                "procedure_key": key,
                "name": PROCEDURES.get(key or "", key),
                "start_time": iso(r.get("start_time")),
                "end_time": iso(r.get("end_time")),
                **({"laterality": side} if side is not None else {}),
                "event_time": iso(r.get("event_time")),
                "available_time": iso(r.get("available_time")),
            })
        )
    chart = _rows(view, "chart_events", False)
    weights = []
    for r in _records(_sorted(chart[chart["item_key"].isin(WEIGHT_ITEMS)])):
        key = str(r["item_key"])
        row = _chart_row(view, r, _item_unit(key), False)
        weights.append({"item_key": key, "name": _item_name(key), "unit": _item_unit(key), **row})
    return {
        "patient": patient,
        "admission": admission,
        "discharge": discharge,
        "conditions": conds,
        "procedures": procs,
        "weights": weights,
        "allergies": _allergy_status(view),
    }


def _allergy_status(view: StayView) -> dict:
    """Only current, valid allergy rows already visible at the episode clock."""
    rows = []
    for r in _records(_sorted(_rows(view, "allergies", False))):
        key = text(r.get("allergy_key"))
        rows.append(_tail(view, "allergies", r, False, {
            **_common(view, "allergies", r, False),
            "allergy_key": key,
            "drug_class": key if key != "no_known_drug_allergies" else None,
            "reaction": text(r.get("reaction")),
            "criticality": text(r.get("criticality")),
            "verification": text(r.get("verification")),
            "recorder_role": text(r.get("recorder_role")),
        }))
    status = "no_status_recorded_yet"
    if rows:
        status = ("no_known_drug_allergies" if all(r["allergy_key"] == "no_known_drug_allergies" for r in rows)
                  else "labels_recorded")
    return {
        "status": status,
        "pharmacist_confirmed": bool(rows) and all(
            r["verification"] == "confirmed" and r["recorder_role"] == "pharmacist" for r in rows
        ),
        "rows": rows,
    }


def get_vitals(view: StayView, args: dict) -> dict:
    def default(k: str) -> bool:
        cat = _category(k)
        return cat in VITAL_CATEGORIES or cat is None

    return _grouped(view, args, "get_vitals", "chart_events", default, _chart_row)


def get_respiratory_support(view: StayView, args: dict) -> dict:
    return _grouped(view, args, "get_respiratory_support", "chart_events", lambda k: _category(k) in RESPIRATORY_CATEGORIES, _chart_row)


def get_labs(view: StayView, args: dict) -> dict:
    return _grouped(view, args, "get_labs", "lab_results", lambda k: _category(k) not in GAS_CATEGORIES, _lab_row)


def get_blood_gases(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    max_samples = int(args.get("max_samples", S.DEFAULT_MAX_SAMPLES))
    df = _rows(view, "lab_results", history)
    if not df.empty:
        df = df[df["item_key"].astype(str).map(lambda k: _category(k) in GAS_CATEGORIES).astype(bool)]
    if df.empty:
        return {"window": w.describe(), "n_samples": 0, "truncated": False, "samples": []}
    spec = df["specimen_id"].astype("string").fillna("row:" + df["row_id"].astype(str))
    df = df.assign(_spec=spec)
    # Display and order by the earliest draw and result times. An availability
    # window selects a whole sample when any retained row arrived within it.
    first = df.groupby("_spec", sort=False).agg(ev=("event_time", "min"), av=("available_time", "min"))
    if w.filter_on == "event_time":
        first = first[_in_window(first["ev"], w)]
    else:
        arrived = df.loc[_in_window(df["available_time"], w), "_spec"]
        first = first[first.index.isin(arrived)]
    first = first.assign(_key=first.index.astype(str)).sort_values(["ev", "av", "_key"], kind="stable")
    n_samples = len(first)
    keep = first.tail(max_samples)
    part_all = _sorted(df[df["_spec"].isin(keep.index)])
    groups = {}
    for r in _records(part_all):
        groups.setdefault(r["_spec"], []).append(r)
    samples = []
    format_time = _time_formatter()
    for key, ev, av in zip(keep.index, keep["ev"], keep["av"]):
        recs = groups[key]
        current_types = [
            text(r.get("value_text")) for r in recs
            if r["item_key"] == "gas_sample_type" and not r.get("superseded") and r.get("status") not in schema.INVALID_STATUSES
        ]
        current_types = [x for x in current_types if x]
        analytes = []
        for r in recs:
            if r["item_key"] == "gas_sample_type":
                continue
            ikey = str(r["item_key"])
            unit = _item_unit(ikey)
            row = _lab_row(view, r, unit, history, format_time=format_time)
            row.pop("specimen_id", None)
            analytes.append({"item_key": ikey, "name": _item_name(ikey), "unit": unit, **row})
        analytes.sort(key=lambda a: (_ITEM_ORDER.get(a["item_key"], 999), a["event_time"] or "", a["available_time"] or ""))
        raw_spec = recs[0]["specimen_id"]
        sample = {
            "specimen_id": _pid(view, "specimen", raw_spec) if not is_na(raw_spec) else None,
            "sample_type": current_types[-1] if current_types else None,
            "event_time": format_time(ev),
            "available_time": format_time(av),
            "analytes": analytes,
        }
        if history:
            sample["sample_type_rows"] = [
                _lab_row(view, r, None, history, format_time=format_time)
                for r in recs if r["item_key"] == "gas_sample_type"
            ]
        samples.append(sample)
    return {"window": w.describe(), "n_samples": int(n_samples), "truncated": n_samples > len(samples), "samples": samples}


def _meds(view: StayView, args: dict, infusions: bool) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    df = _rows(view, "medication_administrations", history)
    prescription_ids = set(_rows(view, "prescriptions", True)["row_id"])
    starts = _cached(view, ("course_starts",), lambda: course_starts(view))
    if not df.empty:
        is_inf = pd.Series([is_infusion(k, r, d, u)
                            for k, r, d, u in zip(df["drug_key"], df["rate"], df["dose"], df["dose_unit"])],
                           index=df.index, dtype=bool)
        df = df[is_inf] if infusions else df[~is_inf]
    drugs = args.get("drugs")
    if drugs is not None:
        known = set(DRUGS) | set(view.visible["medication_administrations"]["drug_key"].dropna().astype(str))
        for d in drugs:
            if d not in known:
                hint = difflib.get_close_matches(d, list(DRUGS), n=3)
                more = f"; did you mean {', '.join(hint)}?" if hint else "."
                raise ToolError(f"unknown drug {d!r}{more} Use search_items to find drug keys.")
        df = df[df["drug_key"].isin(list(drugs))]
    if not df.empty:
        if w.filter_on == "event_time":
            # A segment or dose covers [start, stop]; it belongs to (ws, we] when start <= we and stop > ws.
            # A giving with no visible end is still running and covers up to T, including timed doses.
            start = df["start_time"].fillna(df["event_time"])
            stop = df["end_time"].fillna(view.as_of)
            stop = stop.where(stop >= start, start)
            mask = start.notna() & (start <= w.end)
            if w.start is not None:
                mask &= stop > w.start
            df = df[mask.fillna(False).astype(bool)]
        else:
            df = df[_in_window(df["available_time"], w)]
    groups = []
    keys = sorted({str(k) for k in df["drug_key"].dropna()}, key=lambda k: (_DRUG_ORDER.get(k, 999), k)) if not df.empty else []
    records = {}
    for r in _records(_sorted(df, ["start_time", "event_time", "available_time", "row_id"])):
        records.setdefault(r["drug_key"], []).append(r)
    for key in keys:
        rows = []
        for r in records.get(key, []):
            d = _common(view, "medication_administrations", r, history)
            rx = text(r.get("prescription_id"))
            d["prescription_id"] = _pid(view, "prescriptions", rx) if rx in prescription_ids else None
            d["route"] = text(r.get("route"))
            rate = plain(r.get("rate"))
            if rate is not None or infusions:
                d["rate"] = rate
                d["rate_unit"] = text(r.get("rate_unit"))
            dose = plain(r.get("dose"))
            # The amount of a segment still running at T may be its total over the whole segment,
            # which would encode when it stops; it is shown only once the segment has ended.
            running = infusions and is_na(r.get("end_time"))
            if running:
                dose = None
            if (dose is not None or not infusions) and not running:
                d["dose"] = dose
                d["dose_unit"] = text(r.get("dose_unit"))
            wkg = plain(r.get("weight_used_kg"))
            if wkg is not None:
                d["weight_used_kg"] = wkg
            d["start_time"] = iso(r.get("start_time"))
            d["end_time"] = iso(r.get("end_time"))
            # A regular dose shows when it fell due once that time has passed (the view hides it before).
            if not is_na(r.get("due_time")):
                d["due_time"] = iso(r["due_time"])
                d["timing"] = dose_timing(r.get("start_time"), r["due_time"], starts.get(rx))
            d["running"] = d["end_time"] is None
            rows.append(_tail(view, "medication_administrations", r, history, d))
        name = DRUGS[key][0] if key in DRUGS else key
        groups.append({"drug_key": key, "name": name, ("segments" if infusions else "administrations"): rows})
    return {"window": w.describe(), "drugs": groups}


def get_infusions(view: StayView, args: dict) -> dict:
    return _meds(view, args, infusions=True)


def get_medications(view: StayView, args: dict) -> dict:
    return _meds(view, args, infusions=False)


def get_prescriptions(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    df = _rows(view, "prescriptions", False)
    visible_ids = set(_rows(view, "prescriptions", True)["row_id"])
    drug = args.get("drug")
    if drug is not None:
        if drug not in DRUGS and drug not in set(df["drug_key"].dropna()):
            raise ToolError(f"unknown drug {drug!r}; use search_items to find drug keys")
        df = df[df["drug_key"] == drug]
    df = _sorted(df[_in_window(df[w.filter_on], w)])
    holds = holds_by_prescription(view)
    omissions = omissions_by_prescription(view)
    due_fields = course_due_fields(view)
    visible_holds = set(view.table("prescription_holds")["row_id"].astype(str))
    rows = []
    for r in _records(df):
        own_holds = holds.get(str(r["row_id"]), [])
        state = prescription_state(r, own_holds, view.as_of)
        if not args.get("history", False) and state in ("stopped", "completed"):
            continue
        key = str(r["drug_key"])
        d = _common(view, "prescriptions", r, False)
        d.update({k: plain(r.get(k)) for k in (
            "drug_key", "kind", "route", "dose", "dose_unit", "interval_h", "max_per_24h", "max_unit",
            "lockout_min", "rate_min", "rate_max", "rate_unit", "weight_kg", "preparation", "conc_value",
            "conc_unit", "additive_drug_key", "additive_dose", "additive_unit", "target", "indication",
            "protocol_key", "start_time", "planned_end_time", "schedule",
        )})
        d.update(name=DRUGS[key][0] if key in DRUGS else key, state=state)
        if not is_na(r.get("stop_time")):
            d.update(stop_time=iso(r["stop_time"]), stop_reason=text(r.get("stop_reason")))
        prior = text(r.get("replaces_row_id"))
        d["replaces_row_id"] = _pid(view, "prescriptions", prior) if prior in visible_ids else None
        d["holds"] = []
        for h in own_holds:
            hold = {"row_id": _pid(view, "prescription_holds", h["row_id"]),
                    "start_time": iso(h["start_time"]), "reason": text(h.get("reason"))}
            if not is_na(h.get("end_time")):
                hold["end_time"] = iso(h["end_time"])
            d["holds"].append(hold)
        if r.get("kind") == "regular":
            # The missed doses charted by T. A hold is named only when its row is visible.
            d["omissions"] = []
            for o in omissions.get(str(r["row_id"]), []):
                code = text(o.get("omission_code"))
                omission = {"row_id": _pid(view, "dose_omissions", o["row_id"]), "due_time": iso(o["due_time"]),
                            "omission_code": code, "reason": OMISSION_CODES.get(code, code),
                            "charted_at": iso(o["available_time"])}
                hold_id = text(o.get("hold_id"))
                if hold_id in visible_holds:
                    omission["hold_id"] = _pid(view, "prescription_holds", hold_id)
                d["omissions"].append(omission)
            # The due times of the course in the 24 h
            # before as_of while this prescription was the active one, given or not, and the next due time after
            # as_of on the prescription active at as_of. The next due time is an intention known at as_of.
            due = due_fields.get(str(r["row_id"]), {})
            d["due_times"] = [iso(x) for x in due.get("due_times", [])]
            d["next_due_time"] = iso(due["next_due_time"]) if due.get("next_due_time") is not None else None
        rows.append(_tail(view, "prescriptions", r, False, d))
    rows.sort(key=lambda r: (STATE_ORDER[r["state"]], r["name"].casefold()))
    return {"window": w.describe(), "prescriptions": rows}


def get_fluid_balance(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    include_entries = bool(args.get("include_entries", True))
    max_entries = int(args.get("max_entries", S.DEFAULT_MAX_ENTRIES))
    df = _rows(view, "fluid_io", history)
    if not df.empty:
        df = _sorted(df[_in_window(df[w.filter_on], w)])
    counted = (
        df[~df["superseded"].astype(bool) & ~df["status"].isin(schema.INVALID_STATUSES)] if not df.empty else df
    )
    total = {"in": 0.0, "out": 0.0}
    by_cat: dict[str, dict[str, float]] = {"in": {}, "out": {}}
    for r in _records(counted):
        direction = text(r.get("direction")) or "unknown"
        cat = text(r.get("category")) or "unknown"
        vol = plain(r.get("volume_ml"))
        if vol is None:
            continue
        total[direction] = total.get(direction, 0.0) + float(vol)
        by_cat.setdefault(direction, {})
        by_cat[direction][cat] = by_cat[direction].get(cat, 0.0) + float(vol)
    totals = {
        "in_ml": plain(round(total.get("in", 0.0), 3)),
        "out_ml": plain(round(total.get("out", 0.0), 3)),
        "in_minus_out_ml": plain(round(total.get("in", 0.0) - total.get("out", 0.0), 3)),
        "by_category_ml": {
            d: {c: plain(round(v, 3)) for c, v in sorted(cats.items(), key=lambda kv: _cat_order(d, kv[0]))}
            for d, cats in by_cat.items()
        },
        "n_entries_counted": int(len(counted)),
        # entries whose period began before the window start are counted whole; tools return plain sums only
        "n_counted_straddling_start": int(_straddles(counted, w).sum()) if not counted.empty else 0,
    }
    out = {"window": w.describe(), "totals": totals, "n_entries": int(len(df))}
    if include_entries:
        shown = df.tail(max_entries) if not df.empty else df
        entries = []
        for r in _records(shown):
            d = {
                "row_id": _pid(view, "fluid_io", r["row_id"]),
                "direction": text(r.get("direction")),
                "category": text(r.get("category")),
                "volume_ml": plain(r.get("volume_ml")),
                "period_start": iso(r.get("period_start")),
                "period_end": iso(r.get("event_time")),
                "event_time": iso(r.get("event_time")),
                "available_time": iso(r.get("available_time")),
            }
            if w.start is not None and not is_na(r.get("period_start")) and r["period_start"] < w.start:
                d["straddles_window_start"] = True
            d = _tail(view, "fluid_io", r, history, d)
            if history:
                d["counted_in_totals"] = not d["superseded"] and d["status"] not in schema.INVALID_STATUSES
            entries.append(d)
        out["entries_truncated"] = bool(len(df) > len(shown))
        out["entries"] = entries
    return out


def _straddles(df: pd.DataFrame, w: Window) -> pd.Series:
    if w.start is None or df.empty:
        return pd.Series(False, index=df.index)
    return (df["period_start"].notna() & (df["period_start"] < w.start)).fillna(False).astype(bool)


def _cat_order(direction: str, cat: str) -> tuple[int, str]:
    cats = FLUID_CATEGORIES.get(direction, ())
    return (cats.index(cat) if cat in cats else len(cats), cat)


def _order_state(r: dict) -> str:
    if not is_na(r.get("cancelled_time")):
        return "cancelled"
    if not is_na(r.get("result_time")):
        return "resulted"
    return "pending"


def _order_name(order_type: str | None, key: str | None) -> str | None:
    return C.order_name(order_type, key)


def order_status(r: dict) -> str | None:
    """The row status of an order as shown at T.

    The view masks future cancellation times but not the status column, so a 'cancelled' status
    whose cancellation time is not yet visible would reveal a future cancellation. It is shown as
    'final' until the cancellation is visible.
    """
    status = text(r.get("status"))
    if status == "cancelled" and is_na(r.get("cancelled_time")):
        return "final"
    return status


def _order_dict(view: StayView, r: dict) -> dict:
    otype, key = text(r.get("order_type")), text(r.get("order_key"))
    d = {
        "order_id": _pid(view, "orders", r["row_id"]),
        "order_type": otype,
        "order_key": key,
        "name": _order_name(otype, key),
        "specimen_id": _pid(view, "specimen", r.get("specimen_id")),
        "order_time": iso(r.get("event_time")),
        "available_time": iso(r.get("available_time")),
        "collect_time": iso(r.get("collect_time")),
        "result_time": iso(r.get("result_time")),
        "cancelled_time": iso(r.get("cancelled_time")),
        "state": _order_state(r),
        "status": order_status(r),
    }
    return d


def _orders_df(view: StayView) -> pd.DataFrame:
    # Cancelled orders stay (state `cancelled`). An order marked entered in error is left out: it is neither pending,
    # resulted nor cancelled, and view.pending() leaves it out too, so the states agree with it.
    return _cached(view, ("orders",), lambda: _sanitize(
        view.current["orders"][view.current["orders"]["status"] != "entered_in_error"].copy(), view.as_of))


def _micro_stage(view: StayView, r: dict, history: bool) -> dict:
    d = {
        "row_id": _pid(view, "micro_results", r["row_id"]),
        "stage": text(r.get("stage")),
        "event_time": iso(r.get("event_time")),
        "available_time": iso(r.get("available_time")),
    }
    vt = text(r.get("value_text"))
    if vt is not None:
        d["value_text"] = vt
    org = text(r.get("organism_key"))
    if org is not None:
        d["organism_key"] = org
        d["organism"] = ORGANISMS.get(org, org)
    sus = split_list(r.get("susceptibilities"))
    if sus:
        parsed = []
        for s in sus:
            drug, _, res = s.partition(":")
            parsed.append({"drug_key": drug, "name": DRUGS[drug][0] if drug in DRUGS else drug, "result": res or None})
        d["susceptibilities"] = parsed
    comment = text(r.get("comment"))
    if comment is not None:
        d["comment"] = comment
    return _tail(view, "micro_results", r, history, d)


def get_microbiology(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    micro = _rows(view, "micro_results", history)
    orders = _orders_df(view)
    orders = orders[orders["order_type"] == "micro"] if not orders.empty else orders
    specs: dict[str, dict] = {}

    def entry(raw_spec: str) -> dict:
        if raw_spec not in specs:
            specs[raw_spec] = {"raw": raw_spec, "stages": [], "orders": [], "types": [], "times": [], "avail": []}
        return specs[raw_spec]

    for r in _records(_sorted(micro, ["event_time", "available_time", "row_id"])):
        raw = text(r.get("specimen_id")) or f"row:{r['row_id']}"
        e = entry(raw)
        e["stages"].append(r)
        e["types"].append(text(r.get("specimen_type")))
        e["times"].append(r.get("event_time"))
        e["avail"].append(r.get("available_time"))
    for r in _records(_sorted(orders)):
        raw = text(r.get("specimen_id")) or f"order:{r['row_id']}"
        e = entry(raw)
        e["orders"].append(r)
        e["types"].append(text(r.get("order_key")))
        e["avail"].append(r.get("available_time"))
    out = []
    for raw, e in specs.items():
        collect = next((o.get("collect_time") for o in e["orders"] if not is_na(o.get("collect_time"))), None)
        if collect is None and e["times"]:
            collect = min(e["times"])
        order_time = min((o.get("event_time") for o in e["orders"]), default=None)
        stime = collect if collect is not None else order_time
        if w.filter_on == "event_time":
            inside = stime is not None and bool(_in_window(pd.Series([pd.Timestamp(stime)]), w).iloc[0])
        else:
            inside = bool(_in_window(pd.Series(pd.to_datetime(e["avail"])), w).any()) if e["avail"] else False
        if not inside:
            continue
        stype = next((t for t in e["types"] if t), None)
        out.append(
            (
                stime,
                {
                    "specimen_id": _pid(view, "specimen", raw) if not raw.startswith(("row:", "order:")) else None,
                    "specimen_type": stype,
                    "name": SPECIMENS.get(stype or "", stype),
                    "collect_time": iso(collect),
                    "orders": [_order_dict(view, o) for o in e["orders"]],
                    "stages": [_micro_stage(view, r, history) for r in e["stages"]],
                },
            )
        )
    out.sort(key=lambda x: (pd.Timestamp(x[0]) if x[0] is not None else pd.Timestamp.max, x[1]["specimen_id"] or ""))
    return {"window": w.describe(), "specimens": [x[1] for x in out]}


def get_imaging_reports(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    df = _rows(view, "imaging_reports", history)
    df = _sorted(df[_in_window(df[w.filter_on], w)]) if not df.empty else df
    reports = []
    for r in _records(df):
        d = _common(view, "imaging_reports", r, history)
        d["modality"] = text(r.get("modality"))
        d["text"] = text(r.get("text"))
        d["coded_findings"] = split_list(r.get("coded_findings"))
        reports.append(_tail(view, "imaging_reports", r, history, d))
    return {"window": w.describe(), "reports": reports}


def get_notes(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    history = bool(args.get("include_history", False))
    max_notes = int(args.get("max_notes", S.DEFAULT_MAX_NOTES))
    df = _rows(view, "notes", history)
    if not df.empty:
        types = args.get("note_types")
        if types is not None:
            df = df[df["note_type"].isin(list(types))]
        df = _sorted(df[_in_window(df[w.filter_on], w)])
    shown = df.tail(max_notes) if not df.empty else df
    notes = []
    for r in _records(shown):
        d = _common(view, "notes", r, history)
        d["note_type"] = text(r.get("note_type"))
        d["author_role"] = text(r.get("author_role"))
        d["text"] = text(r.get("text"))
        notes.append(_tail(view, "notes", r, history, d))
    return {"window": w.describe(), "n_notes": int(len(df)), "truncated": bool(len(df) > len(shown)), "notes": notes}


def get_orders(view: StayView, args: dict) -> dict:
    w = _window(view, args)
    df = _orders_df(view)
    if not df.empty:
        types = args.get("order_types")
        if types is not None:
            df = df[df["order_type"].isin(list(types))]
        df = _sorted(df[_in_window(df[w.filter_on], w)])
    rows = [_order_dict(view, r) for r in _records(df)]
    want = args.get("status")
    if want is not None:
        rows = [r for r in rows if r["state"] == want]
    return {"window": w.describe(), "orders": rows}


def get_pending(view: StayView, args: dict) -> dict:
    df = _sanitize(view.pending().copy(), view.as_of)
    types = args.get("order_types")
    if types is not None and not df.empty:
        df = df[df["order_type"].isin(list(types))]
    micro = view.table("micro_results")
    out = []
    for r in _records(_sorted(df)):
        d = _order_dict(view, r)
        if d["order_type"] == "micro" and not micro.empty and not is_na(r.get("specimen_id")):
            st = _sorted(_sanitize(micro[micro["specimen_id"] == r["specimen_id"]], view.as_of))
            d["stages_so_far"] = [
                {"stage": text(s.get("stage")), "available_time": iso(s.get("available_time")), "status": text(s.get("status"))}
                for s in _records(st)
            ]
        out.append(d)
    return {"n_pending": len(out), "pending": out}


# ---------------------------------------------------------------------------
# search_items
# ---------------------------------------------------------------------------

SYNONYMS: dict[str, tuple[str, ...]] = {
    "hr": ("pulse", "heart rate"),
    "sbp_art": ("systolic", "arterial blood pressure", "abp", "art bp", "invasive blood pressure"),
    "dbp_art": ("diastolic", "arterial blood pressure", "abp", "art bp", "invasive blood pressure"),
    "map_art": ("map", "mean arterial pressure", "mean blood pressure", "abp mean", "invasive blood pressure"),
    "sbp_nibp": ("systolic", "nibp", "cuff pressure", "blood pressure"),
    "dbp_nibp": ("diastolic", "nibp", "cuff pressure", "blood pressure"),
    "map_nibp": ("map", "nibp mean", "mean arterial pressure", "blood pressure"),
    "rr": ("respiratory rate", "breathing rate", "resp rate"),
    "spo2": ("oxygen saturation", "sats", "pulse oximetry", "sao2 pulse"),
    "temp": ("temperature", "fever"),
    "gcs_total": ("glasgow coma scale", "gcs", "consciousness"),
    "gcs_eye": ("glasgow coma scale", "gcs"),
    "gcs_verbal": ("glasgow coma scale", "gcs"),
    "gcs_motor": ("glasgow coma scale", "gcs"),
    "rass": ("richmond agitation sedation scale", "sedation score"),
    "pain_score": ("pain", "analgesia"),
    "review_circulation": ("restart review", "circulation review", "medicine restart"),
    "review_gut": ("restart review", "gut route review", "enteral route", "medicine restart"),
    "review_inhaler": ("restart review", "inhaler review", "inhaler device", "medicine restart"),
    "niv_ipap": ("bipap", "non-invasive ventilation", "niv", "inspiratory pressure"),
    "niv_epap": ("bipap", "non-invasive ventilation", "niv", "expiratory pressure"),
    "cam_icu": ("delirium", "confusion assessment method"),
    "weight_estimated": ("weight", "body weight", "admission weight"),
    "weight_measured": ("weight", "body weight", "daily weight"),
    "o2_device": ("oxygen device", "oxygen delivery", "ventilation", "mask", "nasal cannula"),
    "o2_flow": ("oxygen flow", "litres of oxygen"),
    "fio2": ("inspired oxygen", "fraction of inspired oxygen", "oxygen concentration"),
    "hfnc_flow": ("high flow", "high-flow nasal oxygen", "hfno", "optiflow"),
    "peep": ("positive end expiratory pressure",),
    "cpap": ("continuous positive airway pressure",),
    "vt_set": ("tidal volume",),
    "vt_measured": ("measured tidal volume", "exhaled tidal volume"),
    "rr_set": ("ventilator rate", "set rate"),
    "vent_mode": ("ventilator mode", "mode of ventilation"),
    "prone": ("proning", "prone position"),
    "gas_sample_type": ("arterial", "venous", "abg", "vbg", "blood gas"),
    "gas_ph": ("ph", "acidosis", "blood gas", "abg"),
    "gas_pao2": ("po2", "pao2", "oxygen tension", "blood gas"),
    "gas_paco2": ("pco2", "paco2", "carbon dioxide", "blood gas"),
    "gas_hco3": ("bicarbonate", "bicarb", "hco3", "blood gas"),
    "gas_be": ("base excess", "base deficit", "blood gas"),
    "gas_lactate": ("lactate", "lactic acid", "blood gas"),
    "gas_sao2": ("oxygen saturation", "co-oximetry", "blood gas"),
    "gas_k": ("potassium", "blood gas"),
    "gas_na": ("sodium", "blood gas"),
    "gas_glucose": ("glucose", "blood gas"),
    "gas_hb": ("haemoglobin", "hemoglobin", "blood gas"),
    "na": ("sodium",),
    "k": ("potassium",),
    "cl": ("chloride",),
    "urea": ("bun", "blood urea nitrogen"),
    "creatinine": ("creat", "renal function", "kidney function"),
    "glucose": ("blood sugar",),
    "mg": ("magnesium",),
    "phosphate": ("phosphorus",),
    "adj_calcium": ("calcium", "corrected calcium"),
    "bilirubin": ("total bilirubin", "bili"),
    "alt": ("alanine aminotransferase", "liver enzymes"),
    "alp": ("alkaline phosphatase", "liver enzymes"),
    "crp": ("c-reactive protein", "c reactive protein"),
    "hb": ("haemoglobin", "hemoglobin", "full blood count", "fbc"),
    "wbc": ("white cell count", "white blood cells", "leukocytes", "wcc", "full blood count", "fbc"),
    "neutrophils": ("neutrophil count", "full blood count", "fbc"),
    "platelets": ("plt", "platelet count", "full blood count", "fbc"),
    "inr": ("prothrombin", "pt", "coagulation", "clotting"),
    "aptt_ratio": ("aptt", "aptr", "coagulation", "clotting"),
    "fibrinogen": ("coagulation", "clotting"),
    "cap_glucose": ("capillary blood glucose", "cbg", "bm", "finger prick glucose"),
    "cap_ketones": ("ketones", "beta-hydroxybutyrate", "bhb", "capillary ketones"),
    "noradrenaline": ("norepinephrine", "vasopressor", "levophed"),
    "adrenaline": ("epinephrine", "vasopressor", "inotrope"),
    "vasopressin": ("argipressin", "vasopressor"),
    "dobutamine": ("inotrope",),
    "metaraminol": ("vasopressor",),
    # further drugs and procedures
    "atracurium": ("neuromuscular blocker", "neuromuscular blockade", "paralysis", "muscle relaxant"),
    "morphine": ("opioid", "analgesia", "end of life"),
    "morphine_pca": ("opioid", "analgesia", "patient-controlled analgesia", "pca"),
    "morphine_oral": ("opioid", "analgesia", "oramorph"),
    "epidural_levobupivacaine_fentanyl": ("epidural", "opioid", "analgesia", "local anaesthetic"),
    "furosemide": ("diuretic", "frusemide", "loop diuretic"),
    # the drugs of a rapid sequence induction
    "ketamine": ("induction", "anaesthetic", "rapid sequence induction", "rsi"),
    "propofol_bolus": ("induction", "anaesthetic", "propofol", "rapid sequence induction", "rsi"),
    "adrenaline_bolus": ("cardiac arrest", "resuscitation", "epinephrine", "adrenaline"),
    # comfort care at end of life
    "morphine_bolus": ("opioid", "end of life", "comfort", "morphine"), "alfentanil_bolus": ("opioid", "end of life", "comfort", "alfentanil"),
    "midazolam_bolus": ("benzodiazepine", "end of life", "comfort", "midazolam"),
    "morphine_sc_driver": ("opioid", "syringe driver", "end of life", "morphine"),
    "alfentanil_sc_driver": ("opioid", "syringe driver", "end of life", "alfentanil"),
    "midazolam_sc_driver": ("benzodiazepine", "syringe driver", "end of life", "midazolam"),
    "morphine_sc": ("opioid", "end of life", "morphine"), "alfentanil_sc": ("opioid", "end of life", "alfentanil"),
    "midazolam_sc": ("benzodiazepine", "end of life", "midazolam"),
    "rocuronium": ("neuromuscular blocker", "muscle relaxant", "paralysis", "rapid sequence induction", "rsi"),
    "fentanyl_bolus": ("opioid", "fentanyl", "anaesthetic", "tracheostomy"),
    "glycopyrronium_sc": ("antisecretory", "secretions", "end of life", "glycopyrronium"),
    "insulin_soluble": ("insulin", "actrapid", "hyperkalaemia", "insulin dextrose"),
    "glucose_50": ("dextrose 50%", "50% glucose", "hyperkalaemia", "insulin dextrose"),
    "calcium_gluconate": ("calcium", "hyperkalaemia"),
    "salbutamol": ("bronchodilator", "nebuliser", "albuterol", "hyperkalaemia"),
    "propofol": ("sedation",),
    "alfentanil": ("opioid", "analgesia", "sedation"),
    "midazolam": ("benzodiazepine", "sedation"),
    "insulin_fixed": ("insulin", "fixed rate insulin", "frii"),
    "insulin_variable": ("insulin", "variable rate insulin", "vrii", "sliding scale"),
    "insulin_sc_basal": ("insulin", "subcutaneous insulin", "basal insulin"),
    "hartmanns": ("compound sodium lactate", "ringer's lactate", "lactated ringer", "crystalloid", "fluid bolus"),
    "plasmalyte": ("plasma-lyte", "balanced crystalloid", "crystalloid", "fluid bolus"),
    "saline_09": ("normal saline", "sodium chloride 0.9%", "nacl", "crystalloid", "fluid bolus"),
    "glucose_10": ("dextrose 10%", "10% glucose"),
    "kcl": ("potassium chloride", "potassium replacement"),
    "mgso4": ("magnesium", "magnesium replacement"),
    "phosphate_iv": ("phosphate replacement",),
    "furosemide_infusion": ("furosemide", "loop diuretic", "diuretic infusion"),
    "oxycodone": ("opioid", "oxynorm", "analgesia"),
    "ondansetron": ("antiemetic", "zofran", "anti-sickness"),
    "cyclizine": ("antiemetic", "valoid", "anti-sickness"),
    "macrogol": ("laxative", "laxido", "movicol"),
    "pabrinex": ("thiamine", "vitamin b", "iv vitamins"),
    "thiamine": ("vitamin b1", "thiamin"),
    "red_cells": ("blood transfusion", "packed red cells", "prbc"),
    "platelet_transfusion": ("platelets", "platelet transfusion", "blood product"),
    "ffp": ("plasma", "fresh frozen plasma", "blood product"),
    "glucose_10_bolus": ("dextrose 10%", "10% glucose", "hypoglycaemia treatment"),
    "enteral_feed": ("nasogastric feed", "ng feed", "tube feed", "nutrition"),
    "piptaz": ("piperacillin", "tazobactam", "tazocin", "zosyn", "antibiotic"),
    "meropenem": ("carbapenem", "antibiotic"),
    "coamoxiclav": ("co-amoxiclav", "amoxicillin clavulanate", "augmentin", "antibiotic"),
    "clarithromycin": ("macrolide", "antibiotic"),
    "vancomycin": ("glycopeptide", "antibiotic"),
    "levofloxacin": ("fluoroquinolone", "antibiotic"),
    "hydrocortisone": ("steroid", "corticosteroid"),
    "enoxaparin": ("low molecular weight heparin", "lmwh", "thromboprophylaxis"),
    "heparin_sc": ("unfractionated heparin", "ufh", "heparin", "thromboprophylaxis"),
    "argatroban": ("direct thrombin inhibitor", "anticoagulant", "heparin-induced thrombocytopenia", "hit"),
    "fentanyl": ("opioid", "analgesia"),
    "fentanyl_pca": ("opioid", "analgesia", "patient-controlled analgesia", "pca"),
    "fentanyl_infusion": ("opioid", "analgesia", "end of life"),
    "omeprazole": ("proton pump inhibitor", "ppi"),
    "paracetamol": ("acetaminophen",),
    "arterial_line": ("art line", "arterial catheter"),
    "central_line": ("cvc", "central venous catheter"),
    "intubation": ("ett", "endotracheal tube", "intubated"),
    "extubation": ("extubated",),
    "tracheostomy": ("trache", "trachy", "tracheostomy tube"),
    "decannulation": ("trache", "tracheostomy removal", "decannulated"),
    "transfer_ct": ("ct", "ct scan", "transfer", "computed tomography"),
    "prone_session": ("prone", "proning"),
    "crrt": ("cvvhdf", "renal replacement therapy", "rrt", "dialysis", "haemofiltration", "filter"),
    "urinary_catheter": ("foley", "catheter"),
    "dialysis_catheter": ("vascath", "dialysis line", "haemodialysis catheter"),
    "blood_culture": ("cultures", "bacteraemia", "blood cultures"),
    "sputum_culture": ("cultures", "respiratory culture", "tracheal aspirate"),
    "urine_culture": ("cultures", "msu", "urinalysis culture"),
    "urine": ("urine output", "uo", "diuresis"),
    "rrt_net": ("ultrafiltration", "net removal", "net fluid removal", "crrt fluid removal"),
    "drain": ("drain output", "surgical drain"),
    "ng": ("nasogastric output", "ng aspirate"),
    "crystalloid": ("fluids", "intravenous fluid"),
    "feed": ("enteral feed", "nutrition"),
    "aki": ("acute kidney injury", "acute renal failure"),
    "dnacpr": ("resuscitation", "dnar", "do not resuscitate", "dnr"),
    "treatment_limits": ("ceiling of care", "limits of treatment", "escalation"),
    "withdrawal_discussion": ("withdrawal", "family discussion", "end of life"),
    "end_of_life_care": ("palliative", "comfort care", "withdrawal"),
    "icu_acquired_weakness": ("weakness", "critical illness polyneuropathy"),
    "hospital_acquired_infection": ("infection", "nosocomial", "hospital acquired"),
    "ready_for_ward": ("ward", "discharge", "step down", "delayed discharge"),
    "ards": ("acute respiratory distress syndrome",),
    "dka": ("diabetic ketoacidosis", "ketoacidosis"),
    "pneumonia_cap": ("pneumonia", "community acquired pneumonia", "cap"),
    "copd": ("chronic obstructive pulmonary disease",),
    "ckd": ("chronic kidney disease", "chronic renal failure"),
    "t1dm": ("type 1 diabetes", "diabetes"),
    "t2dm": ("type 2 diabetes", "diabetes"),
}

KINDS = ("chart_item", "lab_item", "drug", "condition", "procedure", "organism", "specimen", "fluid_category")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9%.]+", " ", s.lower()).strip()


def _catalogue() -> list[dict]:
    entries = []
    for key, it in ITEMS.items():
        kind = "chart_item" if it.table == "chart_events" else "lab_item"
        entries.append(
            {
                "key": key, "kind": kind, "name": it.name, "unit": it.unit or None, "tool": _item_tool(key),
                "codes": C.item_codes(key), "mimic_itemid": C.ITEM_MIMIC.get(key),
            }
        )
    for key, (name, route, unit) in DRUGS.items():
        entries.append(
            {
                "key": key, "kind": "drug", "name": name, "unit": unit, "route": route,
                "tool": "get_infusions" if "/" in unit else "get_medications",
                "codes": C.DRUG_CODES.get(key, []), "mimic_itemid": C.DRUG_MIMIC.get(key),
            }
        )
    for key, name in CONDITIONS.items():
        codes = C.condition_codes(key) if key != "dka" else C.DKA_CODES_BY_TYPE["t1dm"] + C.DKA_CODES_BY_TYPE["t2dm"]
        entries.append({"key": key, "kind": "condition", "name": name, "unit": None, "tool": "get_stay_summary", "codes": codes, "mimic_itemid": None})
    for key, name in PROCEDURES.items():
        entries.append(
            {"key": key, "kind": "procedure", "name": name, "unit": None, "tool": "get_stay_summary",
             "codes": C.PROCEDURE_CODES.get(key, []), "mimic_itemid": C.PROCEDURE_MIMIC.get(key)}
        )
    for key, name in ORGANISMS.items():
        entries.append(
            {"key": key, "kind": "organism", "name": name, "unit": None, "tool": "get_microbiology",
             "codes": C.ORGANISM_CODES.get(key, []), "mimic_itemid": C.ORGANISM_MIMIC.get(key)}
        )
    for key, name in SPECIMENS.items():
        entries.append(
            {"key": key, "kind": "specimen", "name": name, "unit": None, "tool": "get_microbiology",
             "codes": C.SPECIMEN_CODES.get(key, []) + C.SPECIMEN_PROCEDURE_CODES.get(key, []), "mimic_itemid": None}
        )
    for direction, cats in FLUID_CATEGORIES.items():
        for cat in cats:
            entries.append(
                {"key": cat, "kind": "fluid_category", "name": f"Fluid {direction}: {cat.replace('_', ' ')}", "unit": "mL",
                 "direction": direction, "tool": "get_fluid_balance",
                 "codes": C.FLUID_CODES.get(cat, []) if direction == "out" else [],
                 "mimic_itemid": C.FLUID_MIMIC.get(cat) if direction == "out" else None}
            )
    for e in entries:
        e["synonyms"] = SYNONYMS.get(e["key"], ())
    return entries


_CATALOGUE = _catalogue()


def _match_score(e: dict, q: str, qn: str) -> int:
    codes = {c.code.lower() for c in e["codes"]}
    if q.lower() == e["key"].lower() or q.lower() in codes or (e["mimic_itemid"] is not None and q == str(e["mimic_itemid"])):
        return 100
    names = [_norm(e["name"])] + [_norm(s) for s in e["synonyms"]]
    if qn in names:
        return 90
    if any(n.startswith(qn) for n in names):
        return 70
    hay = " ".join(names + [_norm(e["key"])] + [_norm(c.display) for c in e["codes"]])
    if qn and qn in hay:
        return 50
    tokens = qn.split()
    if tokens and all(tok in hay.split() for tok in tokens):
        return 30
    return 0


def _visible_counts(view: StayView) -> dict[tuple[str, str], int]:
    return _cached(view, ("counts",), lambda: _build_visible_counts(view))


def _build_visible_counts(view: StayView) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    t = view.as_of

    def add(kind: str, series: pd.Series) -> None:
        for k, n in series.dropna().astype(str).value_counts().items():
            out[(kind, str(k))] = out.get((kind, str(k)), 0) + int(n)

    add("chart_item", _sanitize(view.table("chart_events"), t)["item_key"])
    add("lab_item", _sanitize(view.table("lab_results"), t)["item_key"])
    add("drug", _sanitize(view.table("medication_administrations"), t)["drug_key"])
    add("condition", _sanitize(view.table("conditions"), t)["condition_key"])
    add("procedure", _sanitize(view.table("procedures"), t)["procedure_key"])
    micro = _sanitize(view.table("micro_results"), t)
    add("organism", micro["organism_key"])
    orders = _orders_df(view)
    add("specimen", orders[orders["order_type"] == "micro"]["order_key"] if not orders.empty else orders["order_key"])
    add("fluid_category", _sanitize(view.table("fluid_io"), t)["category"])
    pats = _sanitize(view.table("patients"), t)
    for comorb in pats["comorbidities"].dropna():
        for k in split_list(comorb):
            out[("condition", k)] = out.get(("condition", k), 0) + 1
    return out


def search_items(view: StayView, args: dict) -> dict:
    q = str(args["query"]).strip()
    if not q:
        raise ToolError("query must not be empty")
    kinds = set(args.get("kinds") or KINDS)
    max_results = int(args.get("max_results", S.DEFAULT_MAX_RESULTS))
    qn = _norm(q)
    scored = []
    for e in _CATALOGUE:
        if e["kind"] not in kinds:
            continue
        s = _match_score(e, q, qn)
        if s:
            scored.append((s, KINDS.index(e["kind"]), e["key"], e))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    counts = _visible_counts(view)
    results = []
    for s, _, _, e in scored[:max_results]:
        r = {"key": e["key"], "kind": e["kind"], "name": e["name"], "unit": e["unit"], "tool": e["tool"]}
        for extra in ("route", "direction"):
            if extra in e:
                r[extra] = e[extra]
        r["codes"] = C.describe(e["codes"])
        if e["mimic_itemid"] is not None:
            r["mimic_itemid"] = e["mimic_itemid"]
        r["n_visible"] = counts.get((e["kind"], e["key"]), 0)
        results.append(r)
    return {"query": q, "n_matches": len(scored), "results": results}


_DISPATCH: dict[str, Callable[[StayView, dict], dict]] = {
    "get_stay_summary": get_stay_summary,
    "get_vitals": get_vitals,
    "get_labs": get_labs,
    "get_blood_gases": get_blood_gases,
    "get_respiratory_support": get_respiratory_support,
    "get_infusions": get_infusions,
    "get_medications": get_medications,
    "get_prescriptions": get_prescriptions,
    "get_fluid_balance": get_fluid_balance,
    "get_microbiology": get_microbiology,
    "get_imaging_reports": get_imaging_reports,
    "get_notes": get_notes,
    "get_orders": get_orders,
    "get_pending": get_pending,
    "search_items": search_items,
}

if set(_DISPATCH) != set(S.TOOL_NAMES):  # pragma: no cover - a programming error caught at import
    raise RuntimeError("tool schemas and dispatch table disagree")
