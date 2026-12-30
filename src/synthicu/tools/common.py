"""Helpers shared by the agent-facing tools, the server and the exports.

- Times leave this package as ISO 8601 UTC strings with a trailing Z.
- Row, order and specimen identifiers leave it as opaque ids (`public_id`): an HMAC-SHA256 of the
  stay, the kind and the raw id under a secret key. Raw ids are sequential, so an id that could be
  recomputed from a guessed raw id would show gaps, and a gap reveals a row that exists but is not
  yet visible at T (an amendment, a late entry). An unkeyed hash can be inverted that way;
  the keyed one cannot without the key.
- The key is SYNTHICU_ID_KEY when that is set (stable across processes, so exports are
  reproducible), otherwise random per process. Ids are stable within a process. `id_key_scope`
  and the `key` arguments choose another key for one call (the server and the FHIR export).

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import hmac
import logging
import math
import os
import secrets
from typing import Any, Iterator

import numpy as np
import pandas as pd


class ToolError(ValueError):
    """A bad tool call. Tools turn it into an error object; it never escapes call_tool."""


# Prefix of the opaque id for each kind of identifier.
ID_PREFIX = {
    "patients": "pat",
    "admissions": "adm",
    "discharges": "dis",
    "chart_events": "ce",
    "lab_results": "lab",
    "orders": "ord",
    "micro_results": "mic",
    "imaging_reports": "img",
    "medication_administrations": "med",
    "prescriptions": "rx",
    "prescription_holds": "rh",
    "dose_omissions": "dom",
    "fluid_io": "fio",
    "procedures": "pro",
    "conditions": "con",
    "notes": "note",
    "specimen": "spc",
    "comorbidity": "com",
    "premorbid": "pmc",
}


def is_na(v: Any) -> bool:
    if v is None or v is pd.NA or v is pd.NaT:
        return True
    if isinstance(v, (float, np.floating)):
        return math.isnan(float(v))
    if isinstance(v, (pd.Timestamp, np.datetime64)):
        return pd.isna(v)
    return False


ID_KEY_ENV = "SYNTHICU_ID_KEY"
ID_SCHEME = "hmac-sha256-v2"
MIN_KEY_BYTES = 16

log = logging.getLogger(__name__)
_process_key: bytes | None = None
_scoped_key: contextvars.ContextVar[bytes | None] = contextvars.ContextVar("synthicu_id_key", default=None)


def as_key(key: str | bytes) -> bytes:
    """A key as bytes; reject empty keys and warn once per short byte length."""
    b = key.encode("utf-8") if isinstance(key, str) else bytes(key)
    if not b:
        raise ValueError("the id key must not be empty")
    if len(b) < MIN_KEY_BYTES:
        _warn_short(len(b))
    return b


@functools.lru_cache(maxsize=None)
def _warn_short(n: int) -> None:
    log.warning("the id key is %d bytes; use at least %d random bytes (for example secrets.token_hex(32)), "
                "or the ids can be inverted by guessing the key", n, MIN_KEY_BYTES)


def process_id_key() -> bytes:
    """SYNTHICU_ID_KEY when set; otherwise a random 32-byte key made once per process."""
    global _process_key
    env = os.environ.get(ID_KEY_ENV)
    if env:
        return as_key(env)
    if _process_key is None:
        _process_key = secrets.token_bytes(32)
    return _process_key


def id_key_source(key: str | bytes | None = None) -> str:
    """Where the key for ids comes from, for manifests and logs (never the key itself)."""
    if key is not None:
        return "argument"
    return ID_KEY_ENV if os.environ.get(ID_KEY_ENV) else "random per process"


def current_id_key() -> bytes:
    return _scoped_key.get() or process_id_key()


@contextlib.contextmanager
def id_key_scope(key: str | bytes | None) -> Iterator[None]:
    """Use `key` for every public_id in this context (thread- and task-local); None changes nothing."""
    if key is None:
        yield
        return
    token = _scoped_key.set(as_key(key))
    try:
        yield
    finally:
        _scoped_key.reset(token)


@functools.lru_cache(maxsize=64)
def _mac(key: bytes) -> "hmac.HMAC":
    return hmac.new(key, ID_SCHEME.encode("ascii") + b"\x1f", hashlib.sha256)


def public_id(stay_id: str, kind: str, raw: Any, key: str | bytes | None = None) -> str | None:
    """Opaque id for a raw identifier of one stay: <prefix>-<12 hex of HMAC-SHA256>. None for a missing raw id.

    Stable for a given key; without the key it cannot be recomputed from a guessed raw id.
    """
    if is_na(raw) or raw == "":
        return None
    mac = _mac(as_key(key) if key is not None else current_id_key()).copy()
    mac.update(f"{stay_id}\x1f{kind}\x1f{raw}".encode("utf-8"))
    return f"{ID_PREFIX.get(kind, 'id')}-{mac.hexdigest()[:12]}"


def to_timestamp(value: Any) -> pd.Timestamp:
    """Parse a time to a tz-naive UTC Timestamp. Raises ToolError on bad input."""
    if isinstance(value, pd.Timestamp):
        t = value
    else:
        if not isinstance(value, str) or not value.strip():
            raise ToolError(f"expected an ISO 8601 time string, got {value!r}")
        try:
            t = pd.Timestamp(value.strip())
        except (ValueError, TypeError) as exc:
            raise ToolError(f"cannot parse time {value!r}; use ISO 8601, e.g. 2150-03-01T08:00:00Z") from exc
    if pd.isna(t):
        raise ToolError(f"cannot parse time {value!r}")
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    return t


def iso(ts: Any) -> str | None:
    """ISO 8601 UTC with a trailing Z, second resolution; None for a missing time."""
    if is_na(ts):
        return None
    t = pd.Timestamp(ts)
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def plain(v: Any) -> Any:
    """A JSON-able Python value from a pandas or numpy scalar. Missing values become None."""
    if is_na(v):
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        f = float(v)
        if math.isinf(f):
            return None
        return int(f) if f.is_integer() and abs(f) < 2**53 else round(f, 6)
    if isinstance(v, (pd.Timestamp, np.datetime64)):
        return iso(v)
    return v


def text(v: Any) -> str | None:
    """A non-empty string or None."""
    if is_na(v):
        return None
    s = str(v)
    return s if s != "" else None


def split_list(v: Any) -> list[str]:
    """Split a ';'-separated list field."""
    s = text(v)
    if s is None:
        return []
    return [p.strip() for p in s.split(";") if p.strip()]


def is_infusion(drug_key: Any, rate: Any, dose: Any = None, dose_unit: Any = None) -> bool:
    """Continuous infusion (shown by get_infusions) or intermittent dose (get_medications).

    - a giving with a dose unit and no rate is a dose, including circuit heparin boluses;
    - otherwise a drug whose usual unit in items.DRUGS is a rate (it contains '/', for example ug/kg/min or
      mL/h) is an infusion;
    - otherwise a row with a rate and neither an amount nor a dose unit is an infusion
      (for example a maintenance crystalloid run at mL/h);
    - otherwise it is a dose, even when charted with a rate (a 500 mL bolus over 30 minutes).
      The dose unit preserves that classification when the view masks the amount.
    """
    from synthicu.items import DRUGS

    if is_na(rate) and text(dose_unit) is not None:
        return False
    key = text(drug_key)
    if key in DRUGS and "/" in DRUGS[key][2]:
        return True
    return not is_na(rate) and is_na(dose) and text(dose_unit) is None


def drop_future(df: pd.DataFrame, t: pd.Timestamp, *, table: str | None = None) -> pd.DataFrame:
    """Use the same projection on supplied frames as on a stay, including dependent values."""
    from synthicu.record.view import project

    return df if df.empty else project(df, table, t)
