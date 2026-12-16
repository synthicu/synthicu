"""Single-file HTML viewer for one stay. Synthetic data. Clinically unreviewed.

The page embeds every visible-table row of the stay with its event and available times and
reproduces synthicu.record.view in JavaScript (asof.js), so the as-of slider shows the record
exactly as an agent would see it at T. Codified answers are precomputed here at every slider
hour with synthicu.answers.registry.REGISTRY; an answer whose import or function fails is shown
as "not available".

The file holds the whole stay, including rows that become visible only later. It is a tool for
people. Never give it to an agent as context.

This module never imports synthicu.oracle. The oracle overlay arrives as plain data through
build_viewer_from_cohort(overlay=...), normally from synthicu.devtools.overlay.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from synthicu import LABEL, __version__, items, schema
from synthicu.export.dictionary import DEVICE_NAMES, IMAGING_MODALITIES, NOTE_TYPES
from synthicu.record.store import Cohort, StayRecord
from synthicu.record.view import make_view

ASSETS = Path(__file__).resolve().parent
PAYLOAD_VERSION = 1
_UNITS_NS = (60 * 10**9, 10**9, 10**6, 1)  # minute, second, millisecond, nanosecond
_MAX_SAFE_INTEGER = 2**53 - 1


# ----------------------------------------------------------------------------- public API


def build_viewer(cohort_path: str | Path, stay_id: str, out: str | Path, with_oracle: bool = False) -> Path:
    """Write the viewer for one stay of a saved cohort. with_oracle adds the developer overlay, or stops with NOT_PUBLIC without it."""
    cohort = Cohort.load(cohort_path)
    overlay = None
    if with_oracle:
        # Developer path only: devtools reads the oracle tables and hands over plain data.
        from synthicu.cli import require_module

        require_module("synthicu.devtools.overlay")  # the public tree leaves the overlay out: one fixed line
        from synthicu.devtools.overlay import load_overlay

        overlay = load_overlay(cohort_path, stay_id)
    return build_viewer_from_cohort(cohort, stay_id, out, overlay=overlay)


def build_viewer_from_cohort(
    cohort: Cohort,
    stay_id: str,
    out: str | Path,
    overlay: Mapping[str, Any] | None = None,
    *,
    registry: Mapping[str, Any] | None = None,
    answers: bool = True,
) -> Path:
    """Write the viewer for one stay of an in-memory cohort.

    overlay: plain oracle data from synthicu.devtools.overlay.load_overlay, or None (default).
    registry: answer registry to use instead of synthicu.answers.registry.REGISTRY (tests).
    answers: False skips the codified-answer precomputation.
    """
    html = render_html(cohort.stay(stay_id), overlay=overlay, registry=registry, answers=answers)
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(html.encode("utf-8"))
    return path


def render_html(
    stay: StayRecord,
    overlay: Mapping[str, Any] | None = None,
    *,
    registry: Mapping[str, Any] | None = None,
    answers: bool = True,
) -> str:
    payload = build_payload(stay, overlay=overlay, registry=registry, answers=answers)
    return _assemble(payload, with_overlay=overlay is not None)


def extract_payload(html: str) -> dict:
    """The embedded data of a viewer file (tests and tools)."""
    m = re.search(r'<script id="synthicu-data" type="application/json">(.*?)</script>', html, re.DOTALL)
    if not m:
        raise ValueError("no synthicu-data block")
    return json.loads(m.group(1))


def resolve_ref(parts: list, x: Any) -> Any:
    """Undo _Interner: replace {"$ref": i} by parts[i], recursively (tests and tools)."""
    if isinstance(x, dict):
        if set(x) == {REF}:
            return resolve_ref(parts, parts[x[REF]])
        return {k: resolve_ref(parts, v) for k, v in x.items()}
    if isinstance(x, list):
        return [resolve_ref(parts, v) for v in x]
    return x


def answer_at(payload: dict, key: str, hour_index: int) -> dict | None:
    """The answer `key` at slider hour `hour_index` as a plain dict, or None when not available."""
    a = payload["answers"]
    if not a.get("available"):
        return None
    idx = a["grid"].get(key, [])[hour_index]
    return None if idx < 0 else resolve_ref(a["parts"], {REF: idx})


def pick_sample_stay(cohort: Cohort) -> str | None:
    """A stay charted with infection and vasopressor-dependent hypotension and given noradrenaline,
    chosen from visible data only.

    Prefers the highest charted noradrenaline rate; ties go to the lowest stay id.
    """
    cond = cohort.tables["conditions"]
    septic = set(cond.loc[cond["condition_key"] == "infection_vasopressor_hypotension", "stay_id"].dropna().astype(str))
    meds = cohort.tables["medication_administrations"]
    na = meds[(meds["drug_key"] == "noradrenaline") & meds["stay_id"].astype(str).isin(septic)]
    if na.empty:
        return None
    peak = na.groupby("stay_id")["rate"].max().fillna(0.0)
    ranked = sorted(peak.items(), key=lambda kv: (-float(kv[1]), str(kv[0])))
    return str(ranked[0][0])


# ----------------------------------------------------------------------------- time axis


@dataclasses.dataclass(frozen=True)
class TimeAxis:
    """Times as numbers: (t - base) / unit. The unit is the coarsest one that keeps every time exact."""

    base_ns: int
    unit_ns: int

    def enc(self, ts: Any) -> int | float | None:
        if ts is None or (not isinstance(ts, str) and pd.isna(ts)):
            return None
        return self._enc_offset(_ns(ts) - self.base_ns)

    def _enc_offset(self, v: int) -> int | float:
        # Check before division: a float can round an out-of-range offset back to the limit.
        if abs(v) > _MAX_SAFE_INTEGER * self.unit_ns:
            raise ValueError("time offset exceeds JavaScript safe integer range: +/-(2^53 - 1) units")
        q, r = divmod(v, self.unit_ns)
        return int(q) if r == 0 else v / self.unit_ns

    def enc_series(self, s: pd.Series) -> list:
        mask = s.notna().to_numpy()
        out: list = [None] * len(s)
        if mask.any():
            vals = s[mask].astype("datetime64[ns]").astype("int64").to_numpy()
            for i, v in zip(np.flatnonzero(mask), vals):
                out[int(i)] = self._enc_offset(int(v) - self.base_ns)
        return out


def _ns(ts: Any) -> int:
    t = pd.Timestamp(ts)
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    return int(t.value)


def _time_columns(table: str) -> list[str]:
    return [c for c, dt in schema.dtypes(table).items() if dt == schema.TS]


def _last_available(stay: StayRecord) -> pd.Timestamp:
    """Latest available_time of any row, ignoring missing values (a row with none is never visible)."""
    last = stay.admit_time
    for df in stay.tables.values():
        if not df.empty:
            m = df["available_time"].max()
            if pd.notna(m) and m > last:
                last = pd.Timestamp(m)
    return last


def hour_grid(stay: StayRecord) -> pd.DatetimeIndex:
    """Slider times: every hour from the first whole hour at or after admission to the end of the record."""
    start = stay.admit_time.ceil("h")
    end = max(_last_available(stay), start).ceil("h")
    return pd.date_range(start, end, freq="h")


def _make_axis(stay: StayRecord, hours: pd.DatetimeIndex, extra_ns: list[int]) -> TimeAxis:
    base = int(stay.admit_time.floor("h").value)
    vals = [np.asarray(extra_ns, dtype="int64")] if extra_ns else []
    for name in schema.VISIBLE_TABLES:
        df = stay.tables[name]
        for col in _time_columns(name):
            s = df[col].dropna()
            if len(s):
                vals.append(s.astype("datetime64[ns]").astype("int64").to_numpy())
    vals.append(np.asarray([int(t.value) for t in hours], dtype="int64"))
    allv = np.concatenate(vals) if vals else np.zeros(0, dtype="int64")
    for unit in _UNITS_NS:
        # Compare remainders before subtracting so an int64 span cannot wrap around.
        if not len(allv) or bool(np.all(allv % unit == base % unit)):
            axis = TimeAxis(base, unit)
            if len(allv):
                axis._enc_offset(int(allv.min()) - base)
                axis._enc_offset(int(allv.max()) - base)
            return axis
    return TimeAxis(base, 1)


# ----------------------------------------------------------------------------- plain values


def _num(x: Any) -> int | float | None:
    if x is None or x is pd.NA:
        return None
    f = float(x)
    if not math.isfinite(f):
        return None
    if f.is_integer() and abs(f) < 2**53:
        return int(f)
    return f


def _plain(x: Any, depth: int = 0) -> Any:
    """JSON-safe copy of an answer value or component."""
    if depth > 12:
        return str(x)[:200]
    if x is None or isinstance(x, (bool, str)):
        return x
    if x is pd.NA or x is pd.NaT:
        return None
    if isinstance(x, np.bool_):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return _num(x)
    if isinstance(x, pd.Timestamp):
        return x.isoformat()
    if isinstance(x, pd.Timedelta):
        return f"{x.total_seconds() / 3600:g} h"
    if hasattr(x, "isoformat") and callable(x.isoformat):
        return x.isoformat()
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {f.name: _plain(getattr(x, f.name), depth + 1) for f in dataclasses.fields(x)}
    if isinstance(x, Mapping):
        return {str(k): _plain(v, depth + 1) for k, v in x.items()}
    if isinstance(x, (set, frozenset)):
        return [_plain(v, depth + 1) for v in sorted(x, key=repr)]
    if isinstance(x, (list, tuple)):
        return [_plain(v, depth + 1) for v in x]
    if isinstance(x, np.ndarray):
        return [_plain(v, depth + 1) for v in x.tolist()]
    if isinstance(x, pd.Series):
        return [_plain(v, depth + 1) for v in x.tolist()]
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    return str(x)[:200]


def _encode_table(df: pd.DataFrame, table: str, axis: TimeAxis) -> dict:
    """Column-wise rows. A column whose rows all hold one value is written once as {"k": value}."""
    cols: dict[str, Any] = {}
    for col, dt in schema.dtypes(table).items():
        s = df[col]
        if dt == schema.TS:
            vals = axis.enc_series(s)
        elif dt == "float64":
            vals = [_num(v) for v in s.to_numpy(dtype="float64", na_value=np.nan)]
        elif dt == "Int64":
            vals = [None if pd.isna(v) else int(v) for v in s]
        elif dt == "boolean":
            vals = [None if pd.isna(v) else bool(v) for v in s]
        else:
            vals = [None if pd.isna(v) else str(v) for v in s]
        if len(vals) > 1 and all(v == vals[0] and type(v) is type(vals[0]) for v in vals):
            cols[col] = {"k": vals[0]}
        else:
            cols[col] = vals
    return {"n": len(df), "cols": cols}


# ----------------------------------------------------------------------------- answers


def _load_registry() -> tuple[Mapping[str, Any] | None, str | None]:
    try:
        from synthicu.answers.registry import REGISTRY
    except Exception as exc:  # a registry failure must not break the viewer
        return None, f"{type(exc).__name__}: {exc}"[:300]
    return REGISTRY, None


def _answer_dict(ans: Any) -> dict:
    if isinstance(ans, Mapping):
        src = dict(ans)
        get = src.get
    else:
        get = lambda k, d=None: getattr(ans, k, d)
    d = {
        "value": _plain(get("value")),
        "codified": bool(get("codified", True)),
        "reasons": [str(r) for r in (get("reasons") or [])],
        "alternatives": [
            {
                "rule": str(a.get("rule") if isinstance(a, Mapping) else getattr(a, "rule", "")),
                "value": _plain(a.get("value") if isinstance(a, Mapping) else getattr(a, "value", None)),
                "reason": _plain(a.get("reason") if isinstance(a, Mapping) else getattr(a, "reason", None)),
            }
            for a in (get("alternatives") or [])
        ],
        "components": _plain(get("components") or {}),
        "margin": _plain(get("margin") or {}),
        "note": str(get("note") or ""),
    }
    return d


REF = "$ref"


class _Interner:
    """Hash-consing of JSON values: each distinct object or list of some size is stored once.

    Answers at consecutive hours share most of their components (a SOFA organ score that did not
    change, the same alternative rules), so storing each distinct sub-object once and pointing to
    it with {"$ref": i} keeps the file small. The page resolves refs with resolveRef() in app.js
    and Python with resolve_ref(). Parts only point to earlier parts.
    """

    def __init__(self, min_len: int = 40):
        self.parts: list[Any] = []
        self._index: dict[str, int] = {}
        self.min_len = min_len

    def _key(self, x: Any) -> str:
        return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)

    def add(self, x: Any, root: bool = False) -> Any:
        if isinstance(x, dict):
            y: Any = {k: self.add(v) for k, v in x.items()}
        elif isinstance(x, list):
            y = [self.add(v) for v in x]
        else:
            return x
        key = self._key(y)
        if not root and len(key) < self.min_len:
            return y
        i = self._index.get(key)
        if i is None:
            i = len(self.parts)
            self._index[key] = i
            self.parts.append(y)
        return i if root else {REF: i}


def _no_answers(error: str) -> dict:
    return {"available": False, "error": error, "specs": [], "parts": [], "grid": {}, "errors": {}}


def _precompute_answers(stay: StayRecord, hours: pd.DatetimeIndex, registry: Mapping[str, Any] | None) -> dict:
    """Every registered answer at every slider hour.

    grid[key][h] is the index in `parts` of the answer at hours[h], or -1 when the function
    raised (errors[key] keeps the first message). Parts are interned (see _Interner).
    """
    error = None
    if registry is None:
        registry, error = _load_registry()
    if registry is None:
        return _no_answers(error or "no registry")
    specs = []
    try:
        entries = list(registry.items())  # registry order is the display order
    except Exception as exc:
        return _no_answers(f"registry unreadable: {exc}"[:300])
    for key, spec in entries:
        key = str(key)
        specs.append(
            (
                key,
                getattr(spec, "fn", None),
                {
                    "key": key,
                    "name": str(getattr(spec, "name", None) or key),
                    "answer_type": _plain(getattr(spec, "answer_type", None)),
                    "tolerance": _plain(getattr(spec, "tolerance", None)),
                    "release": _plain(getattr(spec, "release", None)),
                },
            )
        )
    interner = _Interner()
    grid: dict[str, list[int]] = {key: [] for key, _, _ in specs}
    errors: dict[str, str] = {}
    for t in hours:
        try:
            view = make_view(stay, t)
        except Exception as exc:  # pragma: no cover - the view is a shared contract
            for key, _, _ in specs:
                grid[key].append(-1)
                errors.setdefault(key, f"view failed: {type(exc).__name__}: {exc}"[:300])
            continue
        for key, fn, _ in specs:
            try:
                if fn is None:
                    raise TypeError("spec has no fn")
                d = _answer_dict(fn(view))
                json.dumps(d, allow_nan=False)  # must be plain JSON
                idx = interner.add(d, root=True)
            except Exception as exc:
                grid[key].append(-1)
                errors.setdefault(key, f"{type(exc).__name__}: {exc}"[:300])
                continue
            grid[key].append(idx)
    return {
        "available": True,
        "error": None,
        "specs": [meta for _, _, meta in specs],
        "parts": interner.parts,
        "grid": grid,
        "errors": errors,
    }


# ----------------------------------------------------------------------------- overlay


def _records(x: Any) -> list[dict]:
    if x is None:
        return []
    if isinstance(x, pd.DataFrame):
        return x.to_dict(orient="records")
    if isinstance(x, Mapping):
        return [dict(x)]
    return [dict(r) for r in x]


def _has_time(v: Any) -> bool:
    return v is not None and (isinstance(v, str) or not pd.isna(v))


def _overlay_times(overlay: Mapping[str, Any]) -> list[int]:
    out = []
    for key, col in (("truth", "time"), ("latent", "time"), ("outcome", "outcome_time")):
        for r in _records(overlay.get(key)):
            v = r.get(col)
            if _has_time(v):
                out.append(_ns(v))
    return out


def _encode_overlay(overlay: Mapping[str, Any], axis: TimeAxis) -> dict:
    truth: dict[str, list] = {}
    for r in _records(overlay.get("truth")):
        t, v = axis.enc(r.get("time")), _num(r.get("value"))
        if t is None or v is None:
            continue
        truth.setdefault(str(r.get("item_key")), []).append([t, _num(round(v, 4))])
    for pts in truth.values():
        pts.sort(key=lambda p: p[0])
    latent_rows = sorted((r for r in _records(overlay.get("latent")) if _has_time(r.get("time"))), key=lambda r: _ns(r["time"]))
    latent = {
        "time": [axis.enc(r.get("time")) for r in latent_rows],
        "phase": [None if r.get("phase") is None or pd.isna(r.get("phase")) else str(r.get("phase")) for r in latent_rows],
    }
    for k in ("I", "C", "R", "K", "P", "N", "M"):
        latent[k] = [_num(r.get(k)) for r in latent_rows]
    mess = []
    for r in _records(overlay.get("mess")):
        ids = r.get("row_ids")
        ids = [] if ids is None or (not isinstance(ids, (list, tuple)) and pd.isna(ids)) else ids
        if isinstance(ids, str):
            ids = [i for i in re.split(r"[;,]", ids) if i]
        mess.append(
            {
                "mess_id": _plain(r.get("mess_id")),
                "mess_type": _plain(r.get("mess_type")),
                "table": _plain(r.get("table")),
                "row_ids": [str(i) for i in ids],
                "true_value": _plain(r.get("true_value")),
                "charted_value": _plain(r.get("charted_value")),
                "flagged_in_chart": _plain(r.get("flagged_in_chart")),
                "detail": _plain(r.get("detail")),
            }
        )
    outcome = _records(overlay.get("outcome"))
    outcome = outcome[0] if outcome else None
    if outcome is not None:
        outcome = {k: (axis.enc(v) if k == "outcome_time" else _plain(v)) for k, v in outcome.items()}
    params = _records(overlay.get("params"))
    params = _plain(params[0]) if params else None
    return {"truth": truth, "latent": latent, "mess": mess, "outcome": outcome, "params": params}


# ----------------------------------------------------------------------------- payload and page


def _dictionary() -> dict:
    return {
        "items": {
            k: {"name": i.name, "unit": i.unit, "table": i.table, "category": i.category, "decimals": i.decimals}
            for k, i in items.ITEMS.items()
        },
        "drugs": {k: {"name": v[0], "route": v[1], "unit": v[2]} for k, v in items.DRUGS.items()},
        "vasoactive": list(items.VASOACTIVE),
        "devices": {k: DEVICE_NAMES.get(k, k) for k in items.O2_DEVICES},
        "procedures": dict(items.PROCEDURES),
        "conditions": dict(items.CONDITIONS),
        "specimens": dict(items.SPECIMENS),
        "organisms": dict(items.ORGANISMS),
        "note_types": dict(NOTE_TYPES),
        # the display names of imaging keys, for an order and for a report
        "imaging": dict(IMAGING_MODALITIES),
    }


def build_payload(
    stay: StayRecord,
    overlay: Mapping[str, Any] | None = None,
    *,
    registry: Mapping[str, Any] | None = None,
    answers: bool = True,
) -> dict:
    hours = hour_grid(stay)
    axis = _make_axis(stay, hours, _overlay_times(overlay) if overlay is not None else [])
    payload: dict[str, Any] = {
        "label": LABEL,
        "version": PAYLOAD_VERSION,
        "generator": f"synthicu {__version__} viewer",
        "stay_id": stay.stay_id,
        # times are (t - base) / unit; base_ms is a whole number because base is a whole hour
        "axis": {"base_ns": str(axis.base_ns), "unit_ns": str(axis.unit_ns)},
        "base_ms": axis.base_ns // 10**6,
        "unit_ms": axis.unit_ns // 10**6 if axis.unit_ns % 10**6 == 0 else axis.unit_ns / 10**6,
        "admit": axis.enc(stay.admit_time),
        "hours": [axis.enc(t) for t in hours],
        "table_order": list(schema.VISIBLE_TABLES),
        "future_mask": {k: list(v) for k, v in schema.FUTURE_MASK.items()},
        "invalid_statuses": list(schema.INVALID_STATUSES),
        "tables": {name: _encode_table(stay.tables[name], name, axis) for name in schema.VISIBLE_TABLES},
        "dict": _dictionary(),
        "answers": _precompute_answers(stay, hours, registry) if answers else _no_answers("not computed for this file"),
        "overlay": _encode_overlay(overlay, axis) if overlay is not None else None,
    }
    return payload


def _asset(name: str) -> str:
    text = (ASSETS / name).read_text(encoding="utf-8")
    if name.endswith(".js") and re.search(r"</script", text, re.IGNORECASE):
        raise ValueError(f"{name} must not contain a closing script tag")
    return text


def _json_for_script(payload: dict) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


_TOKEN = re.compile(r"@@([A-Z_]+)@@")


def _assemble(payload: dict, with_overlay: bool) -> str:
    """Fill the template in one pass, so text inside the data can never be taken for a token."""
    html = _asset("template.html")
    parts = {
        "TITLE": _escape(f"Synthetic ICU stay {payload['stay_id']}"),
        "LABEL": _escape(LABEL),
        "STAY": _escape(payload["stay_id"]),
        "CSS": _asset("style.css"),
        "DATA": _json_for_script(payload),
        "ASOF_JS": _asset("asof.js"),
        "OVERLAY_JS": _asset("overlay.js") if with_overlay else "",
        "APP_JS": _asset("app.js"),
    }
    found = _TOKEN.findall(html)
    unknown = sorted(set(found) - set(parts))
    if unknown:
        raise ValueError(f"template has unknown tokens {unknown}")
    for name in ("CSS", "DATA", "ASOF_JS", "OVERLAY_JS", "APP_JS"):
        if found.count(name) != 1:
            raise ValueError(f"template must contain @@{name}@@ exactly once")
    return _TOKEN.sub(lambda m: parts[m.group(1)], html)


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
