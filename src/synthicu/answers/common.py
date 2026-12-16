"""Shared readers for the answers engine: pure functions of a StayView.

Conventions:
- `at` is the evaluation time, by default the view's as_of. A row counts only when its event_time is at or before
  `at`. Evaluating a later view with `at` set to an earlier T gives the window "as recorded later" (revision_check).
- Rows come from `view.table()`, which already drops entered-in-error rows and applies the amendments visible at
  as_of. Chart, gas and laboratory rows whose comment marks an artefact (ARTEFACT_RE) are not scored.
- Canonical units are UK SI; PaO2 is converted to mmHg only for P/F and for the Severinghaus saturation.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

import numpy as np
import pandas as pd

from synthicu import units
from synthicu.answers.boundary import Alternative, Answer, resolve
from synthicu.chart_comments import ARTEFACT_RE, HAEMOLYSED_RE
from synthicu.record.view import StayView

HOUR = pd.Timedelta(hours=1)
DAY = pd.Timedelta(hours=24)
MINUTE = pd.Timedelta(minutes=1)
HOUR_NS = HOUR.value
EPS = 1e-6  # tolerance for threshold comparisons (3.7 + 0.3 must equal 4.0)


# Analytic imprecision (CV) once used for threshold margins. Threshold margins are now retired:
# values are scored as charted, and no answer reads these. They are
# kept as a record. These are stated
# defaults for modern analysers, not the desirable-imprecision quality targets (I% = 0.5 x CVi) of the Ricos
# biological-variation database, which overstate real imprecision (bilirubin 10.9%). Sources and limits:
# - platelets 2.5%: within-run CV at 233 x10^9/L on one haematology analyser (Velizarova M et al. J Med Biochem
#   2021;40:367-377, doi:10.5937/jomb0-28836, Table 1; between-batch CV in the same study was 6.1%);
# - creatinine 2%, bilirubin 3%, PaO2 2%, lactate (gas analyser) 3%: stated defaults within the 2 to 5% that the
#   range usually quoted for modern analysers, and the 2 to 4% that
#   is quoted for gas-analyser lactate (unverified). No measured source was read.
ANALYTIC_CV: dict[str, float] = {
    "creatinine": 0.02,
    "bilirubin": 0.03,
    "platelets": 0.025,
    "gas_pao2": 0.02,
    "gas_lactate": 0.03,
}
# Desirable imprecision I% of the Ricos biological-variation database: kept for reference only; not used.
QUALITY_TARGET_CV: dict[str, float] = {
    "creatinine": 0.0298,
    "bilirubin": 0.109,
    "platelets": 0.046,
    "gas_lactate": 0.136,
    "k": 0.023,
    "na": 0.003,
    "cl": 0.006,
    "urea": 0.0605,
    "glucose": 0.028,
    "gas_ph": 0.001,
    "gas_hco3": 0.024,
    "gas_paco2": 0.024,
    "albumin": 0.016,
    "hb": 0.0143,
    "wbc": 0.0573,
}

# Sedation for GCS purposes: a hypnotic infusion running. Opioid infusions alone do not count.
HYPNOTICS = ("propofol", "midazolam", "dexmedetomidine", "lorazepam", "ketamine", "thiopental")
DELIRIUM_DRUGS = ("haloperidol", "quetiapine", "olanzapine", "risperidone")

SUPPORT_INVASIVE = frozenset({"invasive_ventilation"})
SUPPORT_POSITIVE_PRESSURE = frozenset({"invasive_ventilation", "niv", "cpap", "hfnc"})
MECHANICAL_CIRCULATORY_SUPPORT = ("iabp", "va_ecmo", "lvad", "impella", "microaxial_flow_pump")
RESPIRATORY_ECMO = ("vv_ecmo", "va_ecmo")  # SOFA-2 footnote: ECMO scores respiratory 4, VA-ECMO cardiovascular 4 too


# ---------------------------------------------------------------------------
# Comparisons and small conversions
# ---------------------------------------------------------------------------


def lt(a: float, b: float) -> bool:
    return a < b - EPS


def le(a: float, b: float) -> bool:
    return a <= b + EPS


def gt(a: float, b: float) -> bool:
    return a > b + EPS


def ge(a: float, b: float) -> bool:
    return a >= b - EPS


def text(x: Any) -> str:
    """String value of a cell, '' for NA."""
    if x is None:
        return ""
    try:
        if pd.isna(x):
            return ""
    except (TypeError, ValueError):
        pass
    return str(x)


def num(x: Any) -> float | None:
    """Float value of a cell, None for NA."""
    if x is None:
        return None
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        return None
    return float(x)


def iso(t: Any) -> str | None:
    if t is None:
        return None
    try:
        if pd.isna(t):
            return None
    except (TypeError, ValueError):
        pass
    return pd.Timestamp(t).isoformat()


def eval_time(view: StayView, at: Any = None) -> pd.Timestamp:
    """Evaluation time: the view's as_of unless `at` is given; never after as_of."""
    t = view.as_of if at is None else pd.Timestamp(at)
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    if t > view.as_of:
        raise ValueError(f"evaluation time {t} is after the view's as_of {view.as_of}")
    return t


def same_value(a: Any, b: Any, tol: float = 1e-9) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= tol + 1e-9
    return a == b


def prune_numeric(default: Any, alts: list[Alternative], tol: float) -> list[Alternative]:
    """Alternatives within the registered tolerance of the default count as the same value."""
    out = []
    for a in alts:
        if isinstance(default, (int, float)) and isinstance(a.value, (int, float)) and abs(float(a.value) - float(default)) <= tol + 1e-9:
            out.append(Alternative(a.rule, default, a.reason))
        else:
            out.append(a)
    return out


def _ns(t: Any) -> int:
    return pd.Timestamp(t).value


# ---------------------------------------------------------------------------
# Per-call cache and fast item access
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemArrays:
    """One item's usable rows as arrays, ordered by event_time."""

    t: np.ndarray  # event_time, int64 ns, non-decreasing
    v: np.ndarray  # value_num (NaN when absent)
    txt: tuple[str, ...]
    rid: tuple[str, ...]

    def span(self, at: pd.Timestamp, start: pd.Timestamp | None = None) -> tuple[int, int]:
        """Index range of rows with start < event_time <= at."""
        hi = int(np.searchsorted(self.t, at.value, side="right"))
        lo = 0 if start is None else int(np.searchsorted(self.t, start.value, side="right"))
        return lo, max(lo, hi)


class Ctx:
    """Per-call cache over a StayView. The view is never modified."""

    def __init__(self, view: StayView):
        self.view = view
        self._tables: dict[str, pd.DataFrame] = {}
        self._memo: dict[Any, Any] = {}

    def table(self, name: str) -> pd.DataFrame:
        if name not in self._tables:
            self._tables[name] = self.view.table(name)
        return self._tables[name]

    def memo(self, key: Any, fn: Callable[[], Any]) -> Any:
        if key not in self._memo:
            self._memo[key] = fn()
        return self._memo[key]

    def base(self, item_key: str, numeric: bool = True, drop_artefacts: bool = True) -> pd.DataFrame:
        """All usable rows of one item, ordered by event_time (cached)."""

        def build() -> pd.DataFrame:
            df = self.view.series(item_key)
            if len(df) and numeric:
                df = df[df["value_num"].notna()]
            if len(df) and drop_artefacts:
                com = df["comment"].astype("string").fillna("")
                df = df[~com.str.contains(ARTEFACT_RE).fillna(False).astype(bool)]
            return df.reset_index(drop=True)

        return self.memo(("base", item_key, numeric, drop_artefacts), build)

    def arrays(self, item_key: str, numeric: bool = True, drop_artefacts: bool = True) -> ItemArrays:
        def build() -> ItemArrays:
            df = self.base(item_key, numeric, drop_artefacts)
            if df.empty:
                return ItemArrays(np.zeros(0, np.int64), np.zeros(0), (), ())
            return ItemArrays(
                df["event_time"].to_numpy(dtype="datetime64[ns]").astype(np.int64),
                df["value_num"].to_numpy(dtype=float, na_value=np.nan),
                tuple(text(x) for x in df["value_text"]),
                tuple(text(x) for x in df["row_id"]),
            )

        return self.memo(("arrays", item_key, numeric, drop_artefacts), build)


def item_rows(
    ctx: Ctx,
    item_key: str,
    at: pd.Timestamp,
    start: pd.Timestamp | None = None,
    *,
    numeric: bool = True,
    drop_artefacts: bool = True,
) -> pd.DataFrame:
    """Rows of one item with start < event_time <= at, ordered by event_time (artefact-commented rows dropped)."""
    df = ctx.base(item_key, numeric, drop_artefacts)
    if df.empty:
        return df
    lo, hi = ctx.arrays(item_key, numeric, drop_artefacts).span(at, start)
    if lo == 0 and hi == len(df):
        return df
    return df.iloc[lo:hi].reset_index(drop=True)


def worst_value(ctx: Ctx, key: str, ws: pd.Timestamp, at: pd.Timestamp, highest: bool) -> tuple[float, str, pd.Timestamp] | None:
    """Highest (or lowest) value of an item in (ws, at]; ties go to the earliest row."""
    a = ctx.arrays(key)
    lo, hi = a.span(at, ws)
    if hi <= lo:
        return None
    seg = a.v[lo:hi]
    i = int(np.argmax(seg) if highest else np.argmin(seg)) + lo
    return float(a.v[i]), a.rid[i], pd.Timestamp(int(a.t[i]))


# ---------------------------------------------------------------------------
# Patient and weights
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PatientInfo:
    sex: str | None
    age: float | None
    height_cm: float | None
    comorbidities: frozenset[str]
    premorbid_creatinine: float | None
    premorbid_date: pd.Timestamp | None


def patient_info(ctx: Ctx) -> PatientInfo:
    def build() -> PatientInfo:
        p = ctx.table("patients")
        if p.empty:
            return PatientInfo(None, None, None, frozenset(), None, None)
        r = p.iloc[-1]
        com = frozenset(c.strip() for c in text(r["comorbidities"]).split(";") if c.strip())
        d = r["premorbid_creatinine_date"]
        return PatientInfo(
            sex=text(r["sex"]) or None,
            age=num(r["age_years"]),
            height_cm=num(r["height_cm"]),
            comorbidities=com,
            premorbid_creatinine=num(r["premorbid_creatinine_umol_l"]),
            premorbid_date=None if pd.isna(d) else pd.Timestamp(d),
        )

    return ctx.memo("patient", build)


def predicted_body_weight(sex: str | None, height_cm: float | None) -> float | None:
    """ARDSNet predicted body weight: male 50 + 0.91 x (height - 152.4); female 45.5 + 0.91 x (height - 152.4).
    Check: a 175 cm man gives 70.57 kg."""
    if height_cm is None or sex not in ("male", "female"):
        return None
    return (50.0 if sex == "male" else 45.5) + 0.91 * (height_cm - 152.4)


@dataclass(frozen=True)
class Weights:
    """Charted weights visible up to the evaluation time."""

    admission: float | None
    admission_row: str | None
    measured: tuple[tuple[pd.Timestamp, pd.Timestamp, float, str], ...]  # (event, available, kg, row_id)
    pbw: float | None

    def latest_measured(self) -> tuple[float, str] | None:
        if not self.measured:
            return None
        last = max(self.measured, key=lambda m: (m[0], m[1]))
        return last[2], last[3]

    def d5(self, t: pd.Timestamp) -> float | None:
        """The "d5" rule: the charted admission weight until a measured weight is charted (event and available
        by t); then the latest such measured weight."""
        rows = [m for m in self.measured if m[1] <= t and m[0] <= t]
        if rows:
            return max(rows, key=lambda m: (max(m[0], m[1]), m[0]))[2]
        return self.admission

    def choice(self, rule: str, t: pd.Timestamp) -> float | None:
        """Weight at t under a rule: "d5"; "admission" (throughout); "measured" (the latest measured weight,
        throughout; "d5" when none); "pbw" (predicted body weight)."""
        if rule == "d5":
            return self.d5(t)
        if rule == "admission":
            return self.admission if self.admission is not None else self.d5(t)
        if rule == "measured":
            m = self.latest_measured()
            return m[0] if m else self.d5(t)
        if rule == "pbw":
            return self.pbw
        raise ValueError(f"unknown weight rule {rule!r}")


def weights(ctx: Ctx, at: pd.Timestamp) -> Weights:
    def build() -> Weights:
        est = item_rows(ctx, "weight_estimated", at, drop_artefacts=False)
        meas = item_rows(ctx, "weight_measured", at, drop_artefacts=False)
        if len(est):
            adm, adm_row = float(est["value_num"].iloc[0]), text(est["row_id"].iloc[0])
        elif len(meas):
            adm, adm_row = float(meas["value_num"].iloc[0]), text(meas["row_id"].iloc[0])
        else:
            adm, adm_row = None, None
        measured = tuple(
            (pd.Timestamp(r.event_time), pd.Timestamp(r.available_time), float(r.value_num), text(r.row_id)) for r in meas.itertuples()
        )
        p = patient_info(ctx)
        return Weights(adm, adm_row, measured, predicted_body_weight(p.sex, p.height_cm))

    return ctx.memo(("weights", at), build)


# ---------------------------------------------------------------------------
# Respiratory support, procedures, FiO2, gases
# ---------------------------------------------------------------------------


def device_at(ctx: Ctx, t: pd.Timestamp) -> str | None:
    """The oxygen device charted most recently at or before t (a state item); falls back to the latest
    intubation or extubation procedure."""
    a = ctx.arrays("o2_device", numeric=False)
    _, hi = a.span(t)
    for i in range(hi - 1, -1, -1):
        if a.txt[i]:
            return a.txt[i]

    def procs() -> list[tuple[int, str]]:
        p = ctx.table("procedures")
        if p.empty:
            return []
        p = p[p["procedure_key"].isin(["intubation", "extubation"]) & p["start_time"].notna()]
        return sorted((_ns(r.start_time), text(r.procedure_key)) for r in p.itertuples())

    last = None
    for ts_ns, key in ctx.memo("airway_procs", procs):
        if ts_ns <= t.value:
            last = key
    return "invasive_ventilation" if last == "intubation" else None


def _procedures(ctx: Ctx) -> list[tuple[str, str, int, int | None]]:
    def build() -> list[tuple[str, str, int, int | None]]:
        p = ctx.table("procedures")
        if p.empty:
            return []
        p = p[p["start_time"].notna()]
        return [(text(r.row_id), text(r.procedure_key), _ns(r.start_time), None if pd.isna(r.end_time) else _ns(r.end_time)) for r in p.itertuples()]

    return ctx.memo("procedures", build)


def procedure_active(ctx: Ctx, keys: Iterable[str], start: pd.Timestamp, end: pd.Timestamp) -> list[str]:
    """Row ids of procedures in `keys` running at any time in (start, end]; a masked end time means running."""
    ks = set(keys)
    return [rid for rid, key, s, e in _procedures(ctx) if key in ks and s <= end.value and (e is None or e > start.value)]


def procedure_running(ctx: Ctx, keys: Iterable[str], t: pd.Timestamp) -> list[str]:
    """Row ids of procedures in `keys` running at t."""
    ks = set(keys)
    return [rid for rid, key, s, e in _procedures(ctx) if key in ks and s <= t.value and (e is None or e > t.value)]


def normalise_fio2(v: float | None) -> float | None:
    """FiO2 as a fraction. Values in (20, 100] are percent; values in (1, 20] are discarded as O2-flow
    mis-entries (mimic-code convention). No value is read as below air: a fraction
    in [0.20, 0.21) and a per cent in (20, 21) both give 0.21."""
    if v is None or math.isnan(v):
        return None
    if 0.2 - EPS <= v <= 1.0 + EPS:
        return min(max(v, 0.21), 1.0)
    if 20.0 < v <= 100.0:
        return max(v / 100.0, 0.21)
    return None


@dataclass(frozen=True)
class Fio2:
    value: float
    time: pd.Timestamp | None
    row_id: str | None
    source: str  # "charted" | "room_air"


def oxygen_flow_after_device_row(ctx: Ctx, t: pd.Timestamp, max_gap: pd.Timedelta = HOUR) -> bool:
    """Whether an oxygen flow above 0 is charted within max_gap before t and after the latest device row at or
    before t: the chart then says the patient is on oxygen whatever that device row says."""
    dev = ctx.arrays("o2_device", numeric=False)
    _, hi = dev.span(t)
    last = max((int(dev.t[i]) for i in range(hi) if dev.txt[i]), default=None)
    fl = ctx.arrays("o2_flow")
    lo, hi = fl.span(t, t - max_gap - pd.Timedelta(1))
    return any(fl.v[i] > 0 and (last is None or fl.t[i] > last) for i in range(lo, hi))


def fio2_before(ctx: Ctx, t: pd.Timestamp, max_gap: pd.Timedelta = HOUR) -> Fio2 | None:
    """The FiO2 charted nearest before t within max_gap; 0.21 when none is charted and the device at t is room
    air, unless an oxygen flow above 0 is charted in that time after the device row."""
    a = ctx.arrays("fio2")
    lo, hi = a.span(t, t - max_gap - pd.Timedelta(1))
    for i in range(hi - 1, lo - 1, -1):
        v = normalise_fio2(float(a.v[i]))
        if v is not None:
            return Fio2(v, pd.Timestamp(int(a.t[i])), a.rid[i], "charted")
    if device_at(ctx, t) == "room_air" and not oxygen_flow_after_device_row(ctx, t, max_gap):
        return Fio2(0.21, None, None, "room_air")
    return None


@dataclass
class Gas:
    specimen_id: str
    time: pd.Timestamp
    available: pd.Timestamp
    sample_type: str | None
    values: dict[str, float] = field(default_factory=dict)
    rows: dict[str, str] = field(default_factory=dict)

    def get(self, key: str) -> float | None:
        return self.values.get(key)

    @property
    def arterial(self) -> bool:
        """A gas without a sample-type row is read as arterial."""
        return (self.sample_type or "arterial") == "arterial"


def gases(ctx: Ctx, at: pd.Timestamp, start: pd.Timestamp | None = None) -> list[Gas]:
    """Blood gases (one per specimen) drawn in (start, at], ordered by draw time. A row with no specimen id is a
    gas of its own: rows are combined only when their specimen id ties them to one specimen."""

    def build_all() -> list[Gas]:
        labs = ctx.table("lab_results")
        if labs.empty:
            return []
        keys = labs["item_key"].astype("string").fillna("")
        g = labs[keys.str.startswith("gas_").fillna(False).astype(bool)]
        if g.empty:
            return []
        out: list[Gas] = []
        gkey = [text(s) or f"row:{text(r)}" for s, r in zip(g["specimen_id"], g["row_id"])]
        for k, part in g.assign(_gkey=gkey).groupby("_gkey", sort=False):
            gas = Gas(str(k), pd.Timestamp(part["event_time"].min()), pd.Timestamp(part["available_time"].max()), None)
            for r in part.itertuples():
                key = text(r.item_key)
                if key == "gas_sample_type":
                    gas.sample_type = text(r.value_text).lower() or None
                    gas.rows[key] = text(r.row_id)
                elif not pd.isna(r.value_num) and not ARTEFACT_RE.search(text(r.comment)):
                    gas.values[key] = float(r.value_num)
                    gas.rows[key] = text(r.row_id)
            out.append(gas)
        out.sort(key=lambda x: (x.time, x.specimen_id))
        return out

    return [g for g in ctx.memo("gases_all", build_all) if g.time <= at and (start is None or g.time > start)]


def severinghaus_sat(pao2_kpa: float) -> float:
    """SaO2 (%) from PaO2: S = 100 / (23400 / (P^3 + 150 P) + 1), P in mmHg. Severinghaus JW, J Appl Physiol
    1979;46:599-602, doi:10.1152/jappl.1979.46.3.599 (equation 1, checked via PubMed)."""
    p = units.kpa_to_mmhg(pao2_kpa)
    if p <= 0:
        return 0.0
    return 100.0 / (23400.0 / (p**3 + 150.0 * p) + 1.0)


IMPLAUSIBLE_SAT_GAP = 10.0  # percentage points: a PaO2 implausibly low for the charted SpO2


def spo2_near(ctx: Ctx, t: pd.Timestamp, at: pd.Timestamp, max_gap: pd.Timedelta = HOUR) -> tuple[float, pd.Timestamp, str] | None:
    """The SpO2 charted nearest to t within max_gap and not after `at`; ties go to the earlier reading."""
    a = ctx.arrays("spo2")
    lo, hi = a.span(min(at, t + max_gap), t - max_gap - pd.Timedelta(1))
    if hi <= lo:
        return None
    d = np.abs(a.t[lo:hi] - t.value)
    i = int(np.argmin(d)) + lo
    return float(a.v[i]), pd.Timestamp(int(a.t[i])), a.rid[i]


def gas_implausible(ctx: Ctx, gas: Gas, at: pd.Timestamp) -> dict | None:
    """A gas whose PaO2 is implausibly low for the charted SpO2: the Severinghaus saturation of the PaO2 is more
    than IMPLAUSIBLE_SAT_GAP points below the nearest SpO2 (the 'venous gas labelled arterial' pattern)."""
    pao2 = gas.get("gas_pao2")
    if pao2 is None:
        return None
    sp = spo2_near(ctx, gas.time, at)
    if sp is None:
        return None
    pred = severinghaus_sat(pao2)
    if pred < sp[0] - IMPLAUSIBLE_SAT_GAP:
        return {"spo2": sp[0], "spo2_row_id": sp[2], "predicted_sao2": round(pred, 1), "pao2_kpa": pao2}
    return None


@dataclass
class PfPair:
    gas: Gas
    fio2: Fio2
    pf_mmhg: float
    device: str | None
    implausible: dict | None

    def summary(self) -> dict:
        return {
            "gas_specimen_id": self.gas.specimen_id,
            "gas_time": iso(self.gas.time),
            "pao2_kpa": self.gas.get("gas_pao2"),
            "pao2_row_id": self.gas.rows.get("gas_pao2"),
            "fio2": self.fio2.value,
            "fio2_source": self.fio2.source,
            "fio2_row_id": self.fio2.row_id,
            "fio2_time": iso(self.fio2.time),
            "pf_mmhg": round(self.pf_mmhg, 1),
            "pf_kpa": round(self.pf_mmhg / units.MMHG_PER_KPA, 2),
            "device": self.device,
        }


def pf_pairs(ctx: Ctx, at: pd.Timestamp, start: pd.Timestamp | None, max_gap: pd.Timedelta = HOUR) -> list[PfPair]:
    """Arterial gases in (start, at] paired with the FiO2 charted nearest before each within max_gap."""

    def build() -> list[PfPair]:
        out = []
        for g in gases(ctx, at, start):
            pao2 = g.get("gas_pao2")
            if not g.arterial or pao2 is None:
                continue
            f = fio2_before(ctx, g.time, max_gap)
            if f is None:
                continue
            out.append(PfPair(g, f, units.pf_ratio_mmhg(pao2, f.value), device_at(ctx, g.time), gas_implausible(ctx, g, at)))
        return out

    return ctx.memo(("pf_pairs", at, start, max_gap), build)


def isolated_drops(
    ctx: Ctx,
    item_key: str,
    at: pd.Timestamp,
    min_drop: float,
    below: float | None = None,
    gap: pd.Timedelta = 2 * HOUR,
    include_latest: bool = True,
) -> set[str]:
    """Row ids of readings that look like an unflagged artefact (judgement_input).
    A reading's neighbours are the adjacent readings within `gap` on either side that exist; it qualifies when it
    has at least one and lies at least `min_drop` below each of them (and below `below` when given).
    The latest reading at `at` has no later neighbour yet; with include_latest it
    counts against the previous reading alone (a sudden drop a clinician would verify)."""

    def build() -> set[str]:
        a = ctx.arrays(item_key)
        _, hi = a.span(at)
        # An exact duplicate (the same minute and value) is one observation, never its own neighbour
        # (it is one reading charted twice). Each observation keeps the row ids of all its copies.
        obs: list[tuple[int, float, list[str]]] = []
        seen: dict[tuple[int, float], int] = {}
        for i in range(hi):
            k = (int(a.t[i]), float(a.v[i]))
            if k in seen:
                obs[seen[k]][2].append(a.rid[i])
            else:
                seen[k] = len(obs)
                obs.append((k[0], k[1], [a.rid[i]]))
        out: set[str] = set()
        g = gap.value
        n = len(obs)
        for i in range(n):
            t, v, rids = obs[i]
            if below is not None and not v < below:
                continue
            near = []
            if i > 0 and t - obs[i - 1][0] <= g:
                near.append(obs[i - 1][1])
            if i < n - 1:
                if obs[i + 1][0] - t <= g:
                    near.append(obs[i + 1][1])
            elif not include_latest:
                continue
            if near and all(x >= v + min_drop for x in near):
                out.update(rids)
        return out

    return ctx.memo(("isolated_drops", item_key, at, min_drop, below, gap, include_latest), build)


def spo2_isolated_drops(ctx: Ctx, at: pd.Timestamp) -> set[str]:
    """SpO2 probe-off pattern: a reading below 88% at least 8 points below its neighbours."""
    return isolated_drops(ctx, "spo2", at, min_drop=8.0, below=88.0)


def map_isolated_drops(ctx: Ctx, key: str, at: pd.Timestamp) -> set[str]:
    """Arterial damping pattern: a pressure at least 15 mmHg below its neighbours."""
    return isolated_drops(ctx, key, at, min_drop=15.0)


# ---------------------------------------------------------------------------
# Infusions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Segment:
    row_id: str
    drug: str
    start: pd.Timestamp
    end: pd.Timestamp | None  # None: running, or the end is masked because it lies after as_of
    rate: float
    unit: str
    weight_used: float | None

    def active(self, t: pd.Timestamp) -> bool:
        return self.start <= t and (self.end is None or self.end > t)


def infusion_segments(ctx: Ctx, at: pd.Timestamp, drugs: Iterable[str] | None = None) -> list[Segment]:
    """Constant-rate infusion segments (rate charted) started at or before `at`."""

    def build() -> list[Segment]:
        df = ctx.table("medication_administrations")
        if df.empty:
            return []
        df = df[df["rate"].notna() & df["start_time"].notna()]
        out = [
            Segment(
                row_id=text(r.row_id),
                drug=text(r.drug_key),
                start=pd.Timestamp(r.start_time),
                end=None if pd.isna(r.end_time) else pd.Timestamp(r.end_time),
                rate=float(r.rate),
                unit=text(r.rate_unit),
                weight_used=num(r.weight_used_kg),
            )
            for r in df.itertuples()
        ]
        out.sort(key=lambda s: (s.start, s.row_id))
        return out

    ds = None if drugs is None else set(drugs)
    return [s for s in ctx.memo("segments", build) if s.start <= at and (ds is None or s.drug in ds)]


PER_KG_UNITS = {"ug/kg/min": 1.0, "mcg/kg/min": 1.0, "ug/kg/h": 1 / 60, "mg/kg/h": 1000 / 60, "mg/kg/min": 1000.0, "ng/kg/min": 1e-3}
ABS_UNITS = {"ug/min": 1.0, "mcg/min": 1.0, "ug/h": 1 / 60, "mg/h": 1000 / 60, "mg/min": 1000.0}
UNITS_PER_MIN = {"U/min": 1.0, "units/min": 1.0, "[iU]/min": 1.0, "U/h": 1 / 60, "units/h": 1 / 60, "[iU]/h": 1 / 60}


def latest_active_segments(
    segs: list[Segment], t: pd.Timestamp, drug_key: Callable[[str], str] = lambda drug: drug
) -> dict[str, Segment]:
    """Latest active segment per drug, including zero rates that override an earlier segment."""
    out: dict[str, Segment] = {}
    for s in sorted(segs, key=lambda s: (s.start, s.row_id)):
        if s.active(t):
            out[drug_key(s.drug)] = s
    return out


def sedated_at(segs: list[Segment], t: pd.Timestamp) -> bool:
    return any(s.drug in HYPNOTICS and s.rate > 0 for s in latest_active_segments(segs, t).values())


class MinuteGrid:
    """Sample i covers [g0 + i min, g0 + (i + 1) min) for i in [0, n); the grid ends at `end`."""

    def __init__(self, g0: pd.Timestamp, end: pd.Timestamp):
        self.g0 = pd.Timestamp(g0).floor("min")
        self.end = pd.Timestamp(end)
        self.n = max(0, int(math.ceil((self.end - self.g0) / MINUTE - 1e-9)))

    def index(self, t: pd.Timestamp) -> int:
        """Index of the first sample starting at or after t."""
        v = (pd.Timestamp(t) - self.g0) / MINUTE
        return int(min(max(math.ceil(v - 1e-9), 0), self.n))

    def fill(self, segs: list[Segment], value: Callable[[Segment, int, int], Any]) -> np.ndarray:
        """Piecewise-constant array; later-starting segments overwrite earlier ones."""
        arr = np.zeros(self.n, dtype=float)
        for s in sorted(segs, key=lambda x: (x.start, x.row_id)):
            i0 = self.index(s.start)
            i1 = self.n if s.end is None else self.index(s.end)
            if i1 <= i0:
                continue
            v = value(s, i0, i1)
            if v is not None:
                arr[i0:i1] = v
        return arr


def counted_dose(arr: np.ndarray, hold: int = 60) -> np.ndarray:
    """Doses of one agent that count toward a score: every minute of a continuous run (dose > 0 without a break,
    rate changes allowed) that has lasted at least `hold` minutes by the end of the grid ("adrenergic agents
    administered for at least 1 h", SOFA 1996; "continuous IV infusion for >= 1 h", SOFA-2 footnote h).
    A run still shorter than `hold` at T does not count yet. With hold <= 1 every minute counts
    (mimic-code)."""
    if hold <= 1 or len(arr) == 0:
        return arr
    on = arr > 0
    out = np.zeros_like(arr)
    i, n = 0, len(arr)
    while i < n:
        if not on[i]:
            i += 1
            continue
        j = i
        while j < n and on[j]:
            j += 1
        if j - i >= hold:
            out[i:j] = arr[i:j]
        i = j
    return out


# ---------------------------------------------------------------------------
# Urine output
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UrineRow:
    row_id: str
    start: pd.Timestamp
    end: pd.Timestamp
    volume: float


def urine_rows(ctx: Ctx, at: pd.Timestamp) -> list[UrineRow]:
    """Urine rows (fluid_io, direction out, category urine) with period end at or before `at`.
    A missing period start is read as one hour before the period end."""

    def build() -> list[UrineRow]:
        df = ctx.table("fluid_io")
        if df.empty:
            return []
        df = df[(df["direction"] == "out") & (df["category"] == "urine") & (df["event_time"] <= at) & df["volume_ml"].notna()]
        out = []
        for r in df.itertuples():
            end = pd.Timestamp(r.event_time)
            start = end - HOUR if pd.isna(r.period_start) else pd.Timestamp(r.period_start)
            out.append(UrineRow(text(r.row_id), start, end, float(r.volume_ml)))
        out.sort(key=lambda u: (u.end, u.row_id))
        return out

    return ctx.memo(("urine_rows", at), build)


URINE_ANCHOR_LAG = 3 * HOUR


def urine_end(at: pd.Timestamp, rows: list[UrineRow]) -> pd.Timestamp:
    """End of the urine-output windows at `at`: the latest charted urine period end at or before
    `at` when it lies within 3 h of the last full clock hour (so hours not yet charted at T do not count as
    missing); otherwise the last full clock hour."""
    hour = pd.Timestamp(at).floor("h")
    ends = [r.end for r in rows if r.end <= at]
    if ends:
        last = max(ends)
        if last >= hour - URINE_ANCHOR_LAG:
            return last
    return hour


class UrineGrid:
    """Hourly bins ending at `end`: bin k covers (end - (n - k) h, end - (n - k - 1) h].

    Rows count pro rata by time in each bin; documented time is the union of the row intervals. mL/kg divides
    each bin's share by the weight in force at the bin's end (`w_at`).
    """

    def __init__(self, rows: list[UrineRow], end: pd.Timestamp, n_hours: int, w_at: Callable[[pd.Timestamp], float | None]):
        self.end = pd.Timestamp(end)
        self.n = int(n_hours)
        e0 = self.end.value - self.n * HOUR_NS
        vol = np.zeros(self.n)
        intervals: list[list[tuple[int, int]]] = [[] for _ in range(self.n)]
        mlkg = np.zeros(self.n)
        wmiss = np.zeros(self.n)
        for r in rows:
            s_ns, e_ns = r.start.value, r.end.value
            if e_ns <= e0 or s_ns >= self.end.value or e_ns <= s_ns:
                continue
            dur = e_ns - s_ns
            k0 = max(0, (max(s_ns, e0) - e0) // HOUR_NS)
            k1 = min(self.n - 1, (min(e_ns, self.end.value) - e0 - 1) // HOUR_NS)
            for k in range(int(k0), int(k1) + 1):
                b0, b1 = e0 + k * HOUR_NS, e0 + (k + 1) * HOUR_NS
                ov = min(e_ns, b1) - max(s_ns, b0)
                if ov <= 0:
                    continue
                part = r.volume * ov / dur
                vol[k] += part
                intervals[k].append((max(s_ns, b0), min(e_ns, b1)))
                w = w_at(pd.Timestamp(b1))
                if w:
                    mlkg[k] += part / w
                else:
                    wmiss[k] = 1.0
        self.vol = vol
        doc = np.zeros(self.n)
        for k, spans in enumerate(intervals):
            right = e0 + k * HOUR_NS
            for left, end_ns in sorted(spans):
                doc[k] += max(0, end_ns - max(left, right)) / HOUR_NS
                right = max(right, end_ns)
        self.doc = doc
        self.mlkg = mlkg
        self._cv = np.concatenate([[0.0], np.cumsum(vol)])
        self._cd = np.concatenate([[0.0], np.cumsum(self.doc)])
        self._cm = np.concatenate([[0.0], np.cumsum(mlkg)])
        self._cw = np.concatenate([[0.0], np.cumsum(wmiss)])

    def window(self, end_idx: int, hours: int) -> dict[str, Any]:
        """Window of `hours` bins ending at bin boundary `end_idx` (n = the grid end)."""
        a, b = end_idx - hours, end_idx
        if a < 0:
            raise ValueError("window starts before the grid")
        doc_h = float(self._cd[b] - self._cd[a])
        res: dict[str, Any] = {
            "end": self.end - (self.n - end_idx) * HOUR,
            "hours": hours,
            "volume_ml": float(self._cv[b] - self._cv[a]),
            "documented_h": doc_h,
            "coverage": doc_h / hours,
            "weight_known": bool(self._cw[b] - self._cw[a] == 0),
        }
        res["ml_kg_h"] = float(self._cm[b] - self._cm[a]) / doc_h if doc_h > 0 and res["weight_known"] else None
        with np.errstate(invalid="ignore", divide="ignore"):
            hourly = self.mlkg[a:b] / self.doc[a:b]
        res["hourly_ml_kg_h"] = [float(x) for x, d in zip(hourly, self.doc[a:b]) if d > 0]
        return res


def window_summary(w: dict[str, Any]) -> dict[str, Any]:
    out = {
        "end": iso(w["end"]),
        "hours": w["hours"],
        "volume_ml": round(w["volume_ml"], 1),
        "documented_h": round(w["documented_h"], 2),
        "coverage": round(w["coverage"], 3),
    }
    if w.get("ml_kg_h") is not None:
        out["ml_kg_h"] = round(w["ml_kg_h"], 3)
    return out


# ---------------------------------------------------------------------------
# GCS
# ---------------------------------------------------------------------------

_GCS_T = re.compile(r"^\s*(\d+)\s*T\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class GcsObs:
    time: pd.Timestamp
    total: int | None  # observed total; with verbal "T" this is eye + motor + 1
    motor: int | None
    intubated: bool
    row_ids: tuple[str, ...]


def gcs_observations(ctx: Ctx, at: pd.Timestamp) -> list[GcsObs]:
    """GCS observations up to `at`, one per event time, from gcs_total and the three components."""

    def build() -> list[GcsObs]:
        frames = [item_rows(ctx, k, at, numeric=False) for k in ("gcs_total", "gcs_eye", "gcs_verbal", "gcs_motor")]
        frames = [f for f in frames if len(f)]
        if not frames:
            return []
        df = pd.concat(frames, ignore_index=True)
        out = []
        for t, part in df.groupby("event_time", sort=True):
            vals: dict[str, tuple[float | None, str]] = {}
            rows = []
            for r in part.itertuples():
                vals[text(r.item_key)] = (num(r.value_num), text(r.value_text))
                rows.append(text(r.row_id))
            motor = vals.get("gcs_motor", (None, ""))[0]
            eye = vals.get("gcs_eye", (None, ""))[0]
            vnum, vtxt = vals.get("gcs_verbal", (None, ""))
            intubated = vtxt.strip().upper() == "T"
            total: int | None = None
            em: int | None = None
            if "gcs_total" in vals:
                tnum, ttxt = vals["gcs_total"]
                m = _GCS_T.match(ttxt)
                if m:
                    intubated, em = True, int(m.group(1))
                elif tnum is not None and not intubated:
                    total = int(round(tnum))
            if intubated and eye is not None and motor is not None:
                em = int(eye + motor)
            if intubated and em is not None:
                total = em + 1
            if total is None and not intubated and None not in (eye, motor, vnum):
                total = int(eye + motor + vnum)  # type: ignore[operator]
            if total is None and motor is None:
                continue
            out.append(GcsObs(pd.Timestamp(t), total, None if motor is None else int(motor), intubated, tuple(rows)))
        return out

    return ctx.memo(("gcs", at), build)


# ---------------------------------------------------------------------------
# Laboratory helpers
# ---------------------------------------------------------------------------


def is_haemolysed(comment: Any) -> bool:
    return bool(HAEMOLYSED_RE.search(text(comment)))


@dataclass(frozen=True)
class LabValue:
    time: pd.Timestamp
    value: float
    row_id: str
    item_key: str
    specimen_id: str
    haemolysed: bool


def lab_values(ctx: Ctx, keys: Iterable[str], at: pd.Timestamp, start: pd.Timestamp | None = None, *, drop_artefacts: bool = True) -> list[LabValue]:
    """Values of the given lab items in (start, at], ordered by draw time. drop_artefacts leaves out rows whose comment
    marks an artefact, including laboratory rows."""
    out = []
    for key in keys:
        df = item_rows(ctx, key, at, start, drop_artefacts=drop_artefacts)
        for r in df.itertuples():
            out.append(LabValue(pd.Timestamp(r.event_time), float(r.value_num), text(r.row_id), key, text(r.specimen_id), is_haemolysed(r.comment)))
    out.sort(key=lambda v: (v.time, v.row_id))
    return out


def latest_preferred(ctx: Ctx, keys: tuple[str, ...], at: pd.Timestamp, start: pd.Timestamp | None) -> LabValue | None:
    """The latest value of the first key (in order of preference) that has any value in (start, at]."""
    for key in keys:
        vals = lab_values(ctx, (key,), at, start)
        if vals:
            return vals[-1]
    return None


def potassium_values(
    ctx: Ctx, at: pd.Timestamp, start: pd.Timestamp | None, *, use_haemolysed_if_only: bool = True, carry_from: pd.Timestamp | None = None
) -> list[LabValue]:
    """Potassium (laboratory and gas) in (start, at]. A haemolysed result is not used where another value exists
    in the window; when only haemolysed values exist they are used unless use_haemolysed_if_only is
    False. With `carry_from`, an item (laboratory or gas potassium) that has no value in (start, at] takes its
    values of (carry_from, start] (the carry-forward alternative)."""
    vals: list[LabValue] = []
    for key in ("k", "gas_k"):
        item = lab_values(ctx, (key,), at, start)
        if not item and carry_from is not None and start is not None:
            item = lab_values(ctx, (key,), start, carry_from)
        vals.extend(item)
    vals.sort(key=lambda v: (v.time, v.row_id))
    clean = [v for v in vals if not v.haemolysed]
    if clean:
        return clean
    return vals if use_haemolysed_if_only else []


# ---------------------------------------------------------------------------
# S/F (SOFA-2 footnote d) and evidence that an organ is supported
# ---------------------------------------------------------------------------


def sf_points(sf: float, supported: bool, ceiling: bool = False) -> int:
    """SpO2/FiO2 bands of SOFA-2 (footnote d): >300: 0; <=300: 1; <=250: 2; <=200 with support: 3;
    <=120 with support: 4. Without support the score is capped at 2 unless a ceiling of treatment applies."""
    s = 4 if le(sf, 120) else 3 if le(sf, 200) else 2 if le(sf, 250) else 1 if le(sf, 300) else 0
    return s if supported or ceiling else min(s, 2)


def worst_sf(
    ctx: Ctx,
    ws: pd.Timestamp,
    at: pd.Timestamp,
    support_devices: frozenset[str],
    *,
    ceiling: bool = False,
    exclude: set[str] | None = None,
) -> tuple[int, dict] | None:
    """Worst S/F score in (ws, at] by SOFA-2 footnote d: SpO2 < 98%, each with the FiO2
    charted within 1 h before it; points 3 and 4 need a device in `support_devices` at the reading."""
    a = ctx.arrays("spo2")
    lo, hi = a.span(at, ws)
    best, n = None, 0
    for i in range(lo, hi):
        spo2 = float(a.v[i])
        if spo2 >= 98 or (exclude and a.rid[i] in exclude):
            continue
        ti = pd.Timestamp(int(a.t[i]))
        f = fio2_before(ctx, ti)
        if f is None:
            continue
        n += 1
        sf = spo2 / f.value
        pts = sf_points(sf, device_at(ctx, ti) in support_devices, ceiling)
        if best is None or pts > best[0] or (pts == best[0] and sf < best[1]):
            best = (pts, sf, spo2, a.rid[i], f, ti)
    if best is None:
        return None
    pts, sf, spo2, rid, f, ti = best
    return pts, {"value": round(sf, 1), "ratio": "S/F", "spo2": spo2, "spo2_row_id": rid, "fio2": f.value, "fio2_source": f.source, "time": iso(ti), "n_readings": n}


def respiratory_support(ctx: Ctx, ws: pd.Timestamp, at: pd.Timestamp) -> dict | None:
    """Evidence in the chart that the lungs are supported at some time in (ws, at]: a
    charted FiO2 above 0.21, a charted oxygen flow above 0, or an oxygen device other than room air in force
    (HFNC, CPAP, NIV, invasive ventilation, or a low-flow device). None when there is no such evidence."""
    out: dict[str, Any] = {}
    f = ctx.arrays("fio2")
    lo, hi = f.span(at, ws)
    fio2 = [x for x in (normalise_fio2(float(v)) for v in f.v[lo:hi]) if x is not None]
    if fio2 and max(fio2) > 0.21 + EPS:
        out["fio2_max"] = round(max(fio2), 2)
    fl = ctx.arrays("o2_flow")
    lo, hi = fl.span(at, ws)
    if hi > lo and np.nanmax(fl.v[lo:hi]) > 0:
        out["o2_flow_max"] = float(np.nanmax(fl.v[lo:hi]))
    dev = ctx.arrays("o2_device", numeric=False)
    lo, hi = dev.span(at, ws)
    devices = {device_at(ctx, ws), device_at(ctx, at), *(dev.txt[i] for i in range(lo, hi))}
    # Ventilation charted only as intubation or extubation procedures inside the window counts too.
    devices |= {device_at(ctx, pd.Timestamp(s, unit="ns")) for _, key, s, _ in _procedures(ctx)
                if key in ("intubation", "extubation") and ws.value < s <= at.value}
    devices = {d for d in devices if d and d != "room_air"}
    if devices:
        out["devices"] = sorted(devices)
    return out or None


# ---------------------------------------------------------------------------
# Scored components with alternatives (SOFA, SOFA-2)
# ---------------------------------------------------------------------------


@dataclass
class Component:
    name: str
    score: int
    detail: dict = field(default_factory=dict)
    alts: list[Alternative] = field(default_factory=list)
    extra: set[str] = field(default_factory=set)
    margin: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        d: dict[str, Any] = {"score": self.score, **self.detail}
        alts = [{"rule": a.rule, "score": a.value, "reason": a.reason} for a in self.alts if a.value != self.score]
        if alts:
            d["alternatives"] = alts
        if self.extra:
            d["flags"] = sorted(self.extra)
        return d


Core = Callable[..., tuple[int | None, dict]]
AltSpec = tuple[str, dict, str]  # (rule name, keyword overrides for the core, boundary reason)
MarginSpec = tuple[str, str]  # (analyte key in ANALYTIC_CV, keyword of the core that scales the value)


# The alternatives that leave out readings the chart holds: the implausible gas, SOFA-2's isolated SpO2 drops and
# both scores' isolated low MAP. When one leaves a component without data, the missing-data and supported-organ rules apply inside it.
EXCLUSION_RULES = frozenset({"exclude_implausible_gas", "exclude_isolated_spo2_drops", "exclude_isolated_low_map"})


def evaluate_component(
    name: str,
    core: Core,
    ws: pd.Timestamp,
    at: pd.Timestamp,
    alt_specs: Iterable[AltSpec] = (),
    margin_specs: Iterable[MarginSpec] = (),
    margin_sd: float = 1.0,
    with_alternatives: bool = True,
    support: Callable[[pd.Timestamp, pd.Timestamp], dict | None] | None = None,
    support_alt_specs: Iterable[AltSpec] = (),
) -> Component:
    """Score one component over (ws, at] under the default rule and under each alternative rule.

    Missing data: a missing component scores 0 (normal); the alternative
    carries the same component forward from (ws - 24 h, ws] (missing_data_rule). When the two agree, or nothing
    can be carried forward, the component stays codified and is marked missing in its detail. But when `support`
    finds evidence that the organ is supported in the window, the component is a
    missing_data_rule boundary item with a "not computable" alternative (None) and the `support_alt_specs`
    alternatives. An exclusion alternative (EXCLUSION_RULES) that leaves the component missing treats the
    excluded data as absent, so the missing-data and supported-organ rules apply in full: 0 with the exclusion's reason, the carry-forward under the
    same rule and, with support, "not computable" and the support alternatives under it.
    Any other alternative rule that leaves the component missing scores it 0.
    Values count as charted (no threshold margins); margin_specs and margin_sd remain accepted for call compatibility
    but do not create alternative values or boundary reasons.
    """
    score, detail = core(ws, at)
    comp = Component(name, 0 if score is None else score)
    if not with_alternatives:
        return comp
    if score is None:
        comp.detail = {"source": "assumed_normal", "missing": True, **detail}
        evidence = support(ws, at) if support is not None else None
        if evidence:
            comp.detail["organ_supported"] = evidence
            comp.extra.add("missing_data_rule")
            comp.alts.append(Alternative("missing_but_supported:not_computable", None, "missing_data_rule"))
            for rule, params, reason in support_alt_specs:
                s_alt, d_alt = core(ws, at, **params)
                if s_alt is not None:
                    comp.alts.append(Alternative(rule, s_alt, reason))
                    comp.detail[rule] = {k: v for k, v in d_alt.items() if k in ("value", "ratio", "spo2", "fio2", "time", "spo2_row_id")}
        cf, cf_detail = core(ws - DAY, ws)
        if cf is not None:
            comp.alts.append(Alternative("carry_forward_T-48h_to_T-24h", cf, "missing_data_rule"))
            comp.detail["carry_forward"] = {"score": cf, **{k: v for k, v in cf_detail.items() if k in ("value", "row_id", "time")}}
    else:
        comp.detail = {"source": "observed", **detail}
    for rule, params, reason in alt_specs:
        s, _ = core(ws, at, **params)
        if s is None and score is not None and rule in EXCLUSION_RULES:
            comp.alts.append(Alternative(rule, 0, reason))
            evidence = support(ws, at) if support is not None else None
            if evidence:
                comp.alts.append(Alternative(f"{rule}:missing_but_supported:not_computable", None, "missing_data_rule"))
                for s_rule, s_params, s_reason in support_alt_specs:
                    s_alt, _ = core(ws, at, **{**params, **s_params})
                    if s_alt is not None:
                        comp.alts.append(Alternative(f"{rule}:{s_rule}", s_alt, s_reason))
            cf, _ = core(ws - DAY, ws, **params)
            if cf is not None:
                comp.alts.append(Alternative(f"{rule}:carry_forward_T-48h_to_T-24h", cf, "missing_data_rule"))
            continue
        comp.alts.append(Alternative(rule, 0 if s is None else s, reason))
    return comp


def combine_components(
    name: str,
    at: pd.Timestamp,
    comps: dict[str, Component],
    default_rule: str,
    extra_alts: Iterable[Alternative] = (),
    extra_components: dict | None = None,
    note: str = "",
) -> Answer:
    """Total of the component scores; each component alternative becomes a total alternative (one rule changed
    at a time)."""
    total = sum(c.score for c in comps.values())
    others = [
        Alternative(f"{c.name}:{a.rule}", None if a.value is None else total - c.score + int(a.value), a.reason)
        for c in comps.values()
        for a in c.alts
    ]
    others.extend(extra_alts)
    extra: set[str] = set()
    for c in comps.values():
        extra |= c.extra
    components: dict[str, Any] = {c.name: c.as_dict() for c in comps.values()}
    components["total"] = total
    if extra_components:
        components.update(extra_components)
    margin = {c.name: c.margin for c in comps.values() if c.margin}
    return resolve(name, at, Alternative(default_rule, total), others, components=components, margin=margin, extra_reasons=sorted(extra), note=note)
