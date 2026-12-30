"""FHIR R4 export, validated with the fhir.resources R4B models.

`stay_bundle(stay, as_of=None)` builds one Bundle for a stay. With as_of it holds only what the
StayView at T shows; without it, the whole record. `export_cohort(cohort_path, out, as_of=None)`
writes one Bundle per stay plus a manifest.

Mapping:
- Patient: synthetic identifier only; the name is "Synthetic patient <id>" (family "Synthetic",
  given the id) with use anonymous, so name searches work but no realistic name exists.
- Encounter: the ICU stay; finished once the discharge is visible.
- Observation: chart events, laboratory results, fluid entries, height and the premorbid
  creatinine. effectiveDateTime = event_time, issued = available_time, categories laboratory
  (laboratory and gas results), survey (GCS, RASS, CAM-ICU) and vital-signs (every other
  flowsheet row, including respiratory support).
- DiagnosticReport: one per microbiology specimen (its stages are Observations; the report is
  preliminary until the final stage) and one per imaging report, with a conclusion.
- ServiceRequest: orders; active while pending at T, completed once resulted, revoked once cancelled.
- MedicationRequest: visible prescriptions, status at T and intended dosage timing.
- MedicationAdministration: request links to its prescription; effectivePeriod from start and end; rateQuantity for infusions.
  A giving is completed once its recorded end is visible at T; before then it is in-progress (a push ends 1 minute
  after its start). With no visible end, a once bag can complete at its start plus visible volume/rate; an
  unended infusion stays in-progress. An inferred end is not added to effectivePeriod.
  A missed dose (dose_omissions) is a MedicationAdministration with status not-done, statusReason its
  omission code (a local code system), effectiveDateTime the time it fell due and request its prescription. FHIR R4
  has no element for the time a given dose fell due, so a giving's due time is not exported.
- Procedure, Condition (stay conditions and comorbidities), DocumentReference (notes as text/plain).
- Versions: rows linked by supersedes_row_id are versions of one resource. Its id comes from the
  first row of the chain; the content, status and meta.versionId come from the version current
  at T. Entered-in-error versions are kept with that status.
- meta.versionId and meta.lastUpdated give the source row's version and available time at T,
  not a history across bundles: a later as-of bundle can change Patient.deceasedDateTime,
  a Procedure's end, and request, administration and order status under the same meta,
  and a receiving server sets its own.
- Blood pressure: one panel per visible systolic/diastolic pair of the same family, minute and
  source. Valid rows pair with valid rows, and rows entered in error or cancelled with each other.
  A reading with no partner (an uneven group, or a partner not yet visible) is its own panel with
  the missing component marked by dataAbsentReason, so every visible row is carried. Its id is the
  chain root of the component visible first (the systolic on a tie), so it holds across clocks.
  meta.versionId counts the changes to its components, values and status up to T, and lastUpdated
  and issued give the time of the last change, from rows visible at T. Every current row id
  remains an identifier.
- Codes only where synthicu.export.codes marks them verified against their code system; otherwise text.
- Ids are the opaque ids the tools show (synthicu.tools.common.public_id, a keyed HMAC); with the
  same key a bundle and a server show the same ids. Every resource carries the label
  "Synthetic data. Clinician-designed." as a meta tag.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import base64
import json
import math
import re
from itertools import zip_longest
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from synthicu import LABEL, schema
from synthicu.export import codes as C
from synthicu.export.dictionary import OMISSION_CODES
from synthicu.items import CONDITIONS, DRUGS, ITEMS, ORGANISMS, PAST_HISTORY, PROCEDURES, SPECIMENS
from synthicu.record.store import Cohort, StayRecord
from synthicu.record.view import StayView, make_view
from synthicu.tools.prescriptions import active_holds, holds_by_prescription, prescription_state
from synthicu.tools.common import (
    ID_SCHEME, as_key, current_id_key, drop_future, id_key_source, is_infusion, is_na, iso, plain, public_id, split_list,
    text, to_timestamp,
)

FHIR_BASE = "https://synthicu.invalid/fhir"
OBS_CAT = "http://terminology.hl7.org/CodeSystem/observation-category"
INTERP = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
DIAG_SECTION = "http://terminology.hl7.org/CodeSystem/v2-0074"
COND_CLINICAL = "http://terminology.hl7.org/CodeSystem/condition-clinical"
COND_VER = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
COND_CAT = "http://terminology.hl7.org/CodeSystem/condition-category"
ALLERGY_CLINICAL = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"
ALLERGY_VER = "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"
ABSENT = "http://terminology.hl7.org/CodeSystem/data-absent-reason"
LABEL_SYSTEM = "urn:synthicu:label"
ID_SYSTEM = "urn:synthicu:id"
ROW_SYSTEM = "urn:synthicu:row"
SPECIMEN_SYSTEM = "urn:synthicu:specimen"
AGE_EXTENSION = "urn:synthicu:fhir:extension:age-at-admission"
OMISSION_SYSTEM = "urn:synthicu:omission-code"  # the fixed list `omission_codes`; no external code is verified

LABEL_TAG = {"system": LABEL_SYSTEM, "code": "synthetic-clinician-designed", "display": LABEL}
PRESSURE_KEYS = ("sbp_art", "dbp_art", "sbp_nibp", "dbp_nibp")

OBS_STATUS = {
    "preliminary": "preliminary",
    "final": "final",
    "amended": "amended",
    "corrected": "corrected",
    "entered_in_error": "entered-in-error",
    "cancelled": "cancelled",
}
REPORT_STATUS = {**OBS_STATUS}
RESOURCE_ORDER = (
    "Patient", "Encounter", "Condition", "AllergyIntolerance", "Procedure", "ServiceRequest", "Observation",
    "DiagnosticReport", "MedicationRequest", "MedicationAdministration", "DocumentReference",
)  # fmt: skip

_ID_OK = re.compile(r"[^A-Za-z0-9\-.]")


# ---------------------------------------------------------------------------
# Small builders
# ---------------------------------------------------------------------------


def fhir_id(raw: Any) -> str:
    """A valid FHIR id from a synthetic identifier ([A-Za-z0-9-.]{1,64})."""
    s = _ID_OK.sub("-", str(raw))[:64]
    return s or "x"


def _meta(version: int | None = None, last_updated: Any = None) -> dict:
    m: dict[str, Any] = {}
    if version is not None:
        m["versionId"] = str(version)
    if last_updated is not None and iso(last_updated) is not None:
        m["lastUpdated"] = iso(last_updated)
    m["tag"] = [dict(LABEL_TAG)]
    return m


def _cc(codes: list[C.Code], label: str | None) -> dict:
    out: dict[str, Any] = {}
    if codes:
        out["coding"] = C.codings(codes)
    if label:
        out["text"] = label
    return out or {"text": "unknown"}


def _ucum(unit: str | None, drug: bool = False) -> str | None:
    """UCUM code for a unit string; None when it is not UCUM (for example 'unit' of red cells).

    Item units are already UCUM (items.py). Drug amounts in 'U' (insulin, vasopressin) are
    international units, [iU] in UCUM. 'U/L' on enzymes is UCUM's enzyme unit and is kept.
    'unit', 'units', 'sachet' and 'pair' are not UCUM codes.
    """
    if not unit:
        return None
    u = unit.strip()
    if u in ("unit", "units", "sachet", "pair"):
        return None
    if drug and (u == "U" or u.startswith("U/")):
        return "[iU]" + u[1:]
    return u


def _quantity(value: Any, unit: str | None, drug: bool = False) -> dict:
    q: dict[str, Any] = {"value": plain(value)}
    if unit:
        q["unit"] = unit
        code = _ucum(unit, drug)
        if code is not None:
            q["system"] = C.UCUM
            q["code"] = code
    return q


def _category(code: str, display: str) -> list[dict]:
    return [{"coding": [{"system": OBS_CAT, "code": code, "display": display}]}]


_CATS = {
    "vital-signs": "Vital Signs",
    "laboratory": "Laboratory",
    "survey": "Survey",
}


def _obs_category(item_key: str | None, table: str) -> str:
    """laboratory for laboratory and gas results; survey for GCS, RASS and CAM-ICU; vital-signs for
    every other flowsheet row (vitals, weights, respiratory support)."""
    if table == "lab_results":
        return "laboratory"
    it = ITEMS.get(item_key or "")
    if it is not None and it.category == "neuro":
        return "survey"
    return "vital-signs"


def _ref(resource_type: str, rid: str, display: str | None = None) -> dict:
    r = {"reference": f"{resource_type}/{rid}"}
    if display:
        r["display"] = display
    return r


def _note(*texts: str | None) -> list[dict] | None:
    notes = [{"text": t} for t in texts if t]
    return notes or None


def _clean(d: dict) -> dict:
    """Drop None values and empty lists or dicts, recursively."""
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            v = _clean(v)
        elif isinstance(v, list):
            v = [_clean(x) if isinstance(x, dict) else x for x in v if x is not None]
        if v is None or v == [] or v == {}:
            continue
        out[k] = v
    return out


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


def _chains(visible: pd.DataFrame) -> dict[str, tuple[str, int]]:
    """Map each visible row id to (root row id, version number) by following supersedes links."""
    if visible.empty:
        return {}
    return _chain_links(list(zip(visible["row_id"].astype(str), visible["supersedes_row_id"])))


def _chain_links(links: list[tuple[str, Any]]) -> dict[str, tuple[str, int]]:
    """_chains over (row id, supersedes_row_id) pairs."""
    ids = {rid for rid, _ in links}
    parent = {}
    for rid, sup in links:
        if not is_na(sup) and str(sup) in ids and str(sup) != rid:
            parent[rid] = str(sup)
    out = {}
    for rid, _ in links:
        root, depth, seen = rid, 1, {rid}
        while root in parent and parent[root] not in seen:
            root = parent[root]
            seen.add(root)
            depth += 1
        out[rid] = (root, depth)
    return out


def _current_rows(view: StayView, table: str) -> list[tuple[dict, str, int]]:
    """Current rows at T with the raw id their resource is named after and its version, oldest first.

    Usually one current row per chain, named after the chain's first row. When two current rows
    share a chain (an entered-in-error row and a replacement row both superseding one original),
    the entered-in-error row keeps the original's resource, which FHIR then shows as
    entered-in-error, and the replacement becomes a new resource named after its own row
    so that ids stay unique. Without an invalid row, the latest version keeps the chain.
    """
    cur = view.current[table]
    if cur.empty:
        return []
    return _current_from(cur.to_dict("records"), _chains(view.visible[table]))


def _current_from(current: list[dict], chains: dict[str, tuple[str, int]]) -> list[tuple[dict, str, int]]:
    """_current_rows over the given current rows and the chains of the visible rows."""
    groups: dict[str, list[tuple[dict, int]]] = {}
    for r in current:
        root, version = chains.get(str(r["row_id"]), (str(r["row_id"]), 1))
        groups.setdefault(root, []).append((r, version))
    out = []
    for root, items in groups.items():
        if len(items) == 1:
            out.append((items[0][0], root, items[0][1]))
            continue
        invalid = [x for x in items if text(x[0].get("status")) in schema.INVALID_STATUSES]
        latest = lambda xs: max(xs, key=lambda x: (x[0]["available_time"], str(x[0]["row_id"])))  # noqa: E731
        keeper = latest(invalid) if invalid else latest(items)
        out.append((keeper[0], root, keeper[1]))
        for r, _ in items:
            if r is not keeper[0]:
                out.append((r, str(r["row_id"]), 1))
    out.sort(key=lambda x: (x[0]["event_time"], x[0]["available_time"], str(x[0]["row_id"])))
    return out


def _pressure_panels(current: list[tuple[dict, str, int]], rows: dict[str, dict]) -> dict[str, tuple]:
    """Blood pressure panels from the current rows at one clock: name -> (family, minute, systolic, diastolic).

    Rows pair within one family, minute and source: valid rows with valid rows, and rows entered in
    error or cancelled with each other, each side in root-row order. A reading left without a partner
    is its own panel. The component that became visible first names the panel by its root, the
    systolic on a tie. `current` is as from _current_rows; `rows` maps each visible row id to its row.
    """
    groups: dict[tuple, dict[str, list]] = {}
    for row in current:
        r = row[0]
        key = text(r.get("item_key")) or ""
        if key not in PRESSURE_KEYS:
            continue
        pressure, family = key.split("_")
        invalid = text(r.get("status")) in schema.INVALID_STATUSES
        group = (family, pd.Timestamp(r["event_time"]).floor("min"), text(r.get("source")), invalid)
        groups.setdefault(group, {"sbp": [], "dbp": []})[pressure].append(row)
    panels: dict[str, tuple] = {}
    for (family, minute, _, _), group in groups.items():
        for side in group.values():
            side.sort(key=lambda item: (rows[item[1]]["event_time"], rows[item[1]]["available_time"], item[1]))
        for systolic, diastolic in zip_longest(group["sbp"], group["dbp"]):
            first = min((rows[x[1]]["available_time"], i, x[1]) for i, x in enumerate((systolic, diastolic)) if x)
            if first[2] in panels:  # roots of current rows are unique; never drop a reading silently
                raise ValueError(f"two blood pressure panels named {first[2]}")
            panels[first[2]] = (family, minute, systolic, diastolic)
    return panels


def _pressure_history(visible: list[dict], rows: dict[str, dict], chains: dict[str, tuple[str, int]],
                      final: dict[str, tuple]) -> dict[str, tuple[int, Any]]:
    """versionId and lastUpdated of each panel at T: (number of changes, time of the last change).

    A reading is the chains whose pressure versions share a family and minute. Its panels are rebuilt
    at each time one of its rows became visible, from the rows visible then, all of them visible at T.
    A panel changes when its components, values or status change, that is when its current rows do.
    """
    members: dict[str, list[dict]] = {}
    for r in visible:
        members.setdefault(chains[str(r["row_id"])][0], []).append(r)
    link: dict = {}

    def find(x):
        while link.get(x, x) != x:
            x = link[x]
        return x

    for root, versions in members.items():
        for r in versions:
            key = text(r.get("item_key")) or ""
            if key in PRESSURE_KEYS:
                a = find(("chain", root))
                b = find(("time", key.split("_")[1], pd.Timestamp(r["event_time"]).floor("min")))
                link.setdefault(a, a)
                link.setdefault(b, b)
                link[b] = a
    readings: dict = {}
    for name in final:
        readings.setdefault(find(("chain", chains[name][0])), []).append(name)
    reading_rows: dict = {}
    for root, versions in members.items():
        if ("chain", root) in link:
            reading_rows.setdefault(find(("chain", root)), []).extend(versions)
    state = lambda panel: tuple(None if x is None else str(x[0]["row_id"]) for x in panel[2:])  # noqa: E731
    out = {}
    for reading, names in readings.items():
        rs = reading_rows[reading]
        times = sorted({r["available_time"] for r in rs})
        seen: dict[str, list] = {name: [] for name in names}
        for t in times[:-1]:
            vis = [r for r in rs if r["available_time"] <= t]
            gone = {str(r["supersedes_row_id"]) for r in vis if not is_na(r.get("supersedes_row_id"))}
            links = _chain_links([(str(r["row_id"]), r.get("supersedes_row_id")) for r in vis])
            then = _pressure_panels(_current_from([r for r in vis if str(r["row_id"]) not in gone], links), rows)
            for name in names:
                seen[name].append((t, state(then[name]) if name in then else None))
        for name in names:
            seen[name].append((times[-1], state(final[name])))
            version, updated, last = 0, None, None
            for t, s in seen[name]:
                if s is not None and s != last:
                    version, updated = version + 1, t
                last = s
            out[name] = (version, updated)
    return out


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


class _Builder:
    def __init__(self, stay: StayRecord, view: StayView, as_of: pd.Timestamp | None, key: bytes):
        self.stay = stay
        self.view = view
        self.as_of = as_of
        self.key = key
        self.sid = stay.stay_id
        self.enc_id = fhir_id(self.sid)
        self.patient_id: str | None = None
        self.comorbidities: list[str] = []
        self.resources: list[dict] = []

    def pid(self, kind: str, raw: Any) -> str:
        return public_id(self.sid, kind, raw, key=self.key) or fhir_id(f"{kind}-{raw}")

    def subject(self) -> dict:
        return _ref("Patient", self.patient_id or fhir_id(f"pat-{self.sid}"))

    def encounter(self) -> dict:
        return _ref("Encounter", self.enc_id)

    def add(self, res: dict) -> None:
        self.resources.append(_clean(res))

    # -- Patient and Encounter -------------------------------------------------
    def patient(self) -> None:
        rows = self.view.table("patients").to_dict("records")
        if not rows:
            return
        p = rows[-1]
        self.patient_id = fhir_id(p.get("patient_id") or f"pat-{self.sid}")
        self.comorbidities = split_list(p.get("comorbidities"))
        adm = self.view.table("admissions")
        admit = adm["admit_time"].iloc[0] if not adm.empty else None
        age = plain(p.get("age_years"))
        res = {
            "resourceType": "Patient",
            "id": self.patient_id,
            "meta": _meta(1, p.get("available_time")),
            "identifier": [{"system": f"{ID_SYSTEM}:patient", "value": str(p.get("patient_id"))}],
            "name": [{"use": "anonymous", "text": f"Synthetic patient {p.get('patient_id')}",
                      "family": "Synthetic", "given": [str(p.get("patient_id"))]}],
            "gender": text(p.get("sex")) if text(p.get("sex")) in ("male", "female") else "unknown",
            "extension": [{"url": AGE_EXTENSION, "valueAge": {"value": age, "unit": "a", "system": C.UCUM, "code": "a"}}]
            if age is not None
            else None,
        }
        if age is not None and admit is not None and not is_na(admit):
            res["birthDate"] = f"{pd.Timestamp(admit).year - int(age):04d}"
        dis = self.view.table("discharges").to_dict("records")
        if dis and text(dis[-1].get("discharge_status")) == "died":
            res["deceasedDateTime"] = iso(dis[-1].get("event_time"))
        self.add(res)

    def encounter_resource(self) -> None:
        adm = self.view.table("admissions").to_dict("records")
        if not adm:
            return
        a = adm[0]
        dis = self.view.table("discharges").to_dict("records")
        d = dis[-1] if dis else None
        res = {
            "resourceType": "Encounter",
            "id": self.enc_id,
            "meta": _meta(1 if d is None else 2, (d or a).get("available_time")),
            "identifier": [{"system": f"{ID_SYSTEM}:stay", "value": self.sid}],
            "status": "finished" if d is not None else "in-progress",
            "class": {"system": ACT_CODE, "code": "IMP", "display": "inpatient encounter"},
            "type": [{"text": "Adult general intensive care stay"}],
            "subject": self.subject(),
            "period": {"start": iso(a.get("admit_time")), "end": iso(d.get("event_time")) if d else None},
            "hospitalization": {
                "admitSource": {"text": text(a.get("admit_source"))} if text(a.get("admit_source")) else None,
                "dischargeDisposition": {"text": text(d.get("discharge_status"))} if d and text(d.get("discharge_status")) else None,
            },
        }
        self.add(res)

    # -- Observations ----------------------------------------------------------
    def _obs_value(self, res: dict, r: dict, unit: str | None) -> None:
        vnum = plain(r.get("value_num"))
        vtext = text(r.get("value_text"))
        if vnum is not None:
            res["valueQuantity"] = _quantity(vnum, unit)
            if vtext is not None and vtext != str(vnum):
                res.setdefault("note", []).append({"text": f"Charted as: {vtext}"})
        elif vtext is not None:
            res["valueString"] = vtext
        else:
            res["dataAbsentReason"] = {"coding": [{"system": ABSENT, "code": "error", "display": "Error"}], "text": "No value reported"}

    def chart_and_lab_observations(self) -> None:
        gas_type: dict[str, str] = {}
        labs_cur = self.view.current["lab_results"]
        if not labs_cur.empty:
            st = labs_cur[(labs_cur["item_key"] == "gas_sample_type") & ~labs_cur["status"].isin(schema.INVALID_STATUSES)]
            for spec, val in zip(st["specimen_id"], st["value_text"]):
                if not is_na(spec) and text(val):
                    gas_type[str(spec)] = str(val).lower()
        for table in ("chart_events", "lab_results"):
            kind = table
            rows = _current_rows(self.view, table)
            if table == "chart_events":
                self.blood_pressure_observations(rows)
            for r, root, version in rows:
                key = str(r.get("item_key"))
                if table == "chart_events" and key in PRESSURE_KEYS:
                    continue  # carried in a blood pressure panel
                it = ITEMS.get(key)
                name = it.name if it else key
                unit = text(r.get("unit")) or (it.unit if it and it.unit else None)
                if table == "lab_results" and it is not None and it.category == "gas":
                    codes = C.gas_codes(key, gas_type.get(str(r.get("specimen_id"))))
                else:
                    codes = list(C.ITEM_CODES.get(key, []))
                status = OBS_STATUS.get(text(r.get("status")) or "final", "unknown")
                res = {
                    "resourceType": "Observation",
                    "id": self.pid(kind, root),
                    "meta": _meta(version, r.get("available_time")),
                    "identifier": [{"system": ROW_SYSTEM, "value": self.pid(kind, r["row_id"])}],
                    "status": status,
                    "category": _category(_obs_category(key, table), _CATS[_obs_category(key, table)]),
                    "code": _cc(codes, name),
                    "subject": self.subject(),
                    "encounter": self.encounter(),
                    "effectiveDateTime": iso(r.get("event_time")),
                    "issued": iso(r.get("available_time")),
                }
                self._obs_value(res, r, unit)
                if table == "lab_results":
                    lo, hi = plain(r.get("ref_low")), plain(r.get("ref_high"))
                    if lo is not None or hi is not None:
                        rr = {}
                        if lo is not None:
                            rr["low"] = _quantity(lo, unit)
                        if hi is not None:
                            rr["high"] = _quantity(hi, unit)
                        res["referenceRange"] = [rr]
                    flag = text(r.get("abnormal_flag"))
                    if flag in ("H", "L"):
                        res["interpretation"] = [{"coding": [{"system": INTERP, "code": flag, "display": "High" if flag == "H" else "Low"}]}]
                    spec = text(r.get("specimen_id"))
                    if spec:
                        res["specimen"] = {"identifier": {"system": SPECIMEN_SYSTEM, "value": self.pid("specimen", spec)}}
                comment = text(r.get("comment"))
                if comment:
                    res.setdefault("note", []).append({"text": comment})
                if status == "entered-in-error":
                    res.pop("dataAbsentReason", None)
                self.add(res)

    def blood_pressure_observations(self, rows: list[tuple[dict, str, int]]) -> None:
        """One 85354-9 panel per reading: visible current pressures paired within one family, minute and source.

        Every visible pressure row is carried, as the chart and the native tools show it.
        Valid rows pair with valid rows, and rows entered in error or cancelled
        with each other, so an invalid half never hides a valid one. A reading left without a partner
        (an uneven group, or a partner not yet visible at T) is its own panel, with the missing
        component marked by dataAbsentReason, which R4 allows (vital signs rule vs-3). Repeated
        readings in a group pair in root-row order, so an amendment's later availability does not
        reorder its pair. Every current row id remains an identifier.

        Ids are stable across clocks: the component that became visible
        first names the panel by its chain root, the systolic on a tie, so a panel keeps its id when
        its partner arrives. A row in error and its replacement share a chain root, but the
        replacement is its own chain, so ids stay unique. meta.versionId counts the changes to
        the panel's components, values and status up to T, and meta.lastUpdated and issued give the
        time of the last change. No future row takes part in pairing, identity or version.
        """
        visible = self.view.visible["chart_events"]
        if visible.empty:
            return
        records = visible.to_dict("records")
        by_id = {str(r["row_id"]): r for r in records}
        panels = _pressure_panels(rows, by_id)
        history = _pressure_history(records, by_id, _chains(visible), panels)
        # A panel must not promote an invalid or unfinished component to a final result.
        precedence = ("entered-in-error", "cancelled", "unknown", "preliminary", "corrected", "amended", "final")
        for name, (family, minute, systolic, diastolic) in panels.items():
            version, updated = history[name]
            pair = [x for x in (systolic, diastolic) if x is not None]
            statuses = {OBS_STATUS.get(text(r.get("status")) or "final", "unknown") for r, _, _ in pair}
            res = {
                "resourceType": "Observation",
                "id": self.pid("chart_events", name),
                "meta": _meta(version, updated),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("chart_events", r["row_id"])}
                               for r, _, _ in pair],
                "status": next(s for s in precedence if s in statuses),
                "category": _category("vital-signs", _CATS["vital-signs"]),
                "code": _cc(C.BLOOD_PRESSURE_CODES, "Arterial blood pressure" if family == "art" else "Non-invasive blood pressure"),
                "subject": self.subject(), "encounter": self.encounter(),
                "effectiveDateTime": iso(minute), "issued": iso(updated), "component": [],
            }
            for pressure, item in (("sbp", systolic), ("dbp", diastolic)):
                key = f"{pressure}_{family}"
                component = {"code": _cc(C.ITEM_CODES[key], ITEMS[key].name)}
                if item is None:
                    component["dataAbsentReason"] = {"coding": [{"system": ABSENT, "code": "unknown", "display": "Unknown"}],
                                                     "text": "No valid paired reading"}
                    res["component"].append(component)
                    continue
                r = item[0]
                self._obs_value(component, r, text(r.get("unit")) or ITEMS[key].unit)
                if "valueString" in component:
                    component.setdefault("note", []).append({"text": f"Charted as: {component.pop('valueString')}"})
                    component["dataAbsentReason"] = {"coding": [{"system": ABSENT, "code": "error"}],
                                                     "text": "No numeric pressure reported"}
                notes = component.pop("note", [])
                if text(r.get("comment")):
                    notes.append({"text": text(r["comment"])})
                for note in notes:
                    res.setdefault("note", []).append({"text": f"{ITEMS[key].name}: {note['text']}"})
                res["component"].append(component)
            self.add(res)

    def fluid_observations(self) -> None:
        for r, root, version in _current_rows(self.view, "fluid_io"):
            direction, cat = text(r.get("direction")) or "", text(r.get("category")) or ""
            codes = list(C.FLUID_CODES.get(cat, [])) if direction == "out" else []
            label = f"Fluid {'output' if direction == 'out' else 'intake'}: {cat.replace('_', ' ')}"
            res = {
                "resourceType": "Observation",
                "id": self.pid("fluid_io", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("fluid_io", r["row_id"])}],
                "status": OBS_STATUS.get(text(r.get("status")) or "final", "unknown"),
                "category": _category("vital-signs", _CATS["vital-signs"]),
                "code": _cc(codes, label),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "effectivePeriod": {"start": iso(r.get("period_start")), "end": iso(r.get("event_time"))},
                "issued": iso(r.get("available_time")),
                "valueQuantity": _quantity(r.get("volume_ml"), "mL"),
            }
            if plain(r.get("volume_ml")) is None:
                res.pop("valueQuantity")
                res["dataAbsentReason"] = {"coding": [{"system": ABSENT, "code": "unknown", "display": "Unknown"}]}
            self.add(res)

    def patient_observations(self) -> None:
        rows = self.view.table("patients").to_dict("records")
        if not rows:
            return
        p = rows[-1]
        adm = self.view.table("admissions")
        admit = adm["admit_time"].iloc[0] if not adm.empty else p.get("event_time")
        if plain(p.get("height_cm")) is not None:
            self.add({
                "resourceType": "Observation",
                "id": self.pid("patients", f"{p['row_id']}:height"),
                "meta": _meta(1, p.get("available_time")),
                "status": "final",
                "category": _category("vital-signs", _CATS["vital-signs"]),
                "code": _cc(C.HEIGHT_CODES, "Height"),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "effectiveDateTime": iso(admit),
                "issued": iso(p.get("available_time")),
                "valueQuantity": _quantity(p.get("height_cm"), "cm"),
            })
        if plain(p.get("premorbid_creatinine_umol_l")) is not None:
            self.add({
                "resourceType": "Observation",
                "id": self.pid("premorbid", p["row_id"]),
                "meta": _meta(1, p.get("available_time")),
                "status": "final",
                "category": _category("laboratory", _CATS["laboratory"]),
                "code": _cc(list(C.ITEM_CODES["creatinine"]), "Creatinine (premorbid, outpatient record)"),
                "subject": self.subject(),
                "effectiveDateTime": iso(p.get("premorbid_creatinine_date")) or iso(admit),
                "issued": iso(p.get("available_time")),
                "valueQuantity": _quantity(p.get("premorbid_creatinine_umol_l"), "umol/L"),
                "note": [{"text": "Premorbid value from the outpatient record, visible from ICU admission."}],
            })

    # -- Conditions and procedures --------------------------------------------
    def conditions(self) -> None:
        visible = self.view.visible["conditions"]
        available = dict(zip(visible["row_id"].astype(str), visible["available_time"]))
        chains = _chains(visible)
        current = _current_rows(self.view, "conditions")
        # A past-history row is its comorbidity's problem-list item, exported once with the row's recorded
        # time; the patient table's entry is exported only for a comorbidity with no such row, so none is doubled
        past = {}
        for r, root, version in current:
            key = text(r.get("condition_key")) or ""
            if key in PAST_HISTORY and key in self.comorbidities and text(r.get("status")) != "entered_in_error":
                past.setdefault(key, (r, root, version))
        rows = self.view.table("patients").to_dict("records")
        if rows:
            p = rows[-1]
            for key in self.comorbidities:
                r, root, version = past.get(key, (None, None, 1))
                recorded = p.get("available_time") if r is None else available[chains[str(r["row_id"])][0]]
                self.add({
                    "resourceType": "Condition",
                    "id": self.pid("comorbidity", key),
                    "meta": _meta(version, p.get("available_time") if r is None else r.get("available_time")),
                    "identifier": None if r is None else [{"system": ROW_SYSTEM, "value": self.pid("conditions", r["row_id"])}],
                    "clinicalStatus": {"coding": [{"system": COND_CLINICAL, "code": "active", "display": "Active"}]},
                    "verificationStatus": {"coding": [{"system": COND_VER, "code": "confirmed", "display": "Confirmed"}]},
                    "category": [{"coding": [{"system": COND_CAT, "code": "problem-list-item", "display": "Problem List Item"}]}],
                    "code": _cc(C.condition_codes(key, self.comorbidities), CONDITIONS.get(key, key)),
                    "subject": self.subject(),
                    "recordedDate": iso(recorded),
                })
        exported = {id(v[0]) for v in past.values()} if rows else set()
        for r, root, version in current:
            if id(r) in exported:
                continue
            key = text(r.get("condition_key")) or ""
            status = text(r.get("status"))
            clinical = text(r.get("clinical_status")) or "active"
            ver = {"working": "provisional", "confirmed": "confirmed"}.get(text(r.get("verification")) or "", "provisional")
            if status == "entered_in_error":
                ver = "entered-in-error"
            res = {
                "resourceType": "Condition",
                "id": self.pid("conditions", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("conditions", r["row_id"])}],
                "clinicalStatus": None
                if ver == "entered-in-error"
                else {"coding": [{"system": COND_CLINICAL, "code": clinical if clinical in ("active", "resolved", "inactive") else "active",
                                  "display": clinical.capitalize()}]},
                "verificationStatus": {"coding": [{"system": COND_VER, "code": ver, "display": ver.replace("-", " ").capitalize()}]},
                "category": [{"coding": [{"system": COND_CAT, "code": "encounter-diagnosis", "display": "Encounter Diagnosis"}]}],
                "code": _cc(C.condition_codes(key, self.comorbidities), CONDITIONS.get(key, key)),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "onsetDateTime": iso(r.get("onset_time")),
                "recordedDate": iso(available[chains[str(r["row_id"])][0]]),
            }
            self.add(res)

    def allergies(self) -> None:
        """Each current row of `allergies`: an AllergyIntolerance with the chart's verification.
        A label is a medication allergy of low criticality with its reaction; no known drug allergies is its own
        statement. No clinical code: the label's name is the text, as for other items without a verified code.

        A label that the clerking missed supersedes the clerking's row of no known drug allergies in
        the chart. In FHIR it is its own resource, named after its own row, and the clerking's statement stays its own
        resource as a new version, refuted and inactive."""
        visible = self.view.visible["allergies"]
        first = {str(x["row_id"]): x for x in visible.to_dict("records")} if not visible.empty else {}
        for r, root, version in _current_rows(self.view, "allergies"):
            old = first.get(root)
            if old is not None and text(old.get("allergy_key")) != text(r.get("allergy_key")):
                self._allergy(old, root, version, refuted_at=r.get("available_time"))
                self._allergy(r, str(r["row_id"]), 1)
            else:
                self._allergy(r, root, version)

    def _allergy(self, r: dict, root: str, version: int, refuted_at: Any = None) -> None:
        """One AllergyIntolerance from row `r`, named after `root`. With `refuted_at` the row's statement is refuted
        then, and inactive."""
        names = {"penicillin": "Penicillin", "sulfonamide": "Sulfonamide (co-trimoxazole or trimethoprim)",
                 "no_known_drug_allergies": "No known drug allergies"}
        key = text(r.get("allergy_key")) or ""
        ver = ("refuted" if refuted_at is not None else "entered-in-error" if text(r.get("status")) == "entered_in_error"
               else (text(r.get("verification")) or "unconfirmed"))
        label = key != "no_known_drug_allergies"
        clinical = "inactive" if refuted_at is not None else "active"
        res = {
            "resourceType": "AllergyIntolerance",
            "id": self.pid("allergies", root),
            "meta": _meta(version, refuted_at if refuted_at is not None else r.get("available_time")),
            "identifier": [{"system": ROW_SYSTEM, "value": self.pid("allergies", r["row_id"])}],
            "clinicalStatus": None if ver == "entered-in-error"
            else {"coding": [{"system": ALLERGY_CLINICAL, "code": clinical, "display": clinical.capitalize()}]},
            "verificationStatus": {"coding": [{"system": ALLERGY_VER, "code": ver, "display": ver.replace("-", " ").capitalize()}]},
            "type": "allergy" if label else None,
            "category": ["medication"],
            "criticality": "low" if label else None,
            "code": {"text": names.get(key, key)},
            "patient": self.subject(),
            "encounter": self.encounter(),
            "recordedDate": iso(r.get("available_time")),
            "reaction": [{"manifestation": [{"text": "Rash, not immediate"}], "severity": "mild"}]
            if label and text(r.get("reaction")) == "rash_not_immediate" else None,
        }
        self.add(res)

    def procedures(self) -> None:
        for r, root, version in _current_rows(self.view, "procedures"):
            key = text(r.get("procedure_key")) or ""
            if key in C.FHIR_EXCLUDED_PROCEDURES:
                continue  # no verified code yet
            status = text(r.get("status"))
            end = r.get("end_time")
            fstatus = "entered-in-error" if status == "entered_in_error" else ("completed" if not is_na(end) else "in-progress")
            self.add({
                "resourceType": "Procedure",
                "id": self.pid("procedures", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("procedures", r["row_id"])}],
                "status": fstatus,
                "code": _cc(list(C.PROCEDURE_CODES.get(key, [])), PROCEDURES.get(key, key)),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "performedPeriod": {"start": iso(r.get("start_time") if not is_na(r.get("start_time")) else r.get("event_time")),
                                    "end": iso(end)},
                # the side as text only; no new code until one is verified
                "bodySite": [{"text": side.capitalize()}] if (side := text(r.get("laterality"))) else None,
            })

    # -- Orders, microbiology and imaging --------------------------------------
    def _order_codes(self, otype: str | None, key: str | None) -> tuple[list[C.Code], str]:
        key = key or ""
        label = C.order_name(otype, key) or "Order"
        if otype == "micro" or key in SPECIMENS:
            return list(C.SPECIMEN_CODES.get(key, [])) + list(C.SPECIMEN_PROCEDURE_CODES.get(key, [])), label
        if otype == "imaging":
            return (list(C.CHEST_XRAY_CODES) if C.is_chest_xray(key) else []), label
        if key in ITEMS and ITEMS[key].category != "gas":
            return list(C.item_codes(key)), label
        return [], label

    def service_requests(self) -> dict[str, str]:
        """Orders; returns specimen raw id -> ServiceRequest id for micro reports."""
        by_specimen: dict[str, str] = {}
        for r, root, version in _current_rows(self.view, "orders"):
            otype, key = text(r.get("order_type")), text(r.get("order_key"))
            codes, label = self._order_codes(otype, key)
            if not is_na(r.get("cancelled_time")):
                status = "revoked"
            elif not is_na(r.get("result_time")):
                status = "completed"
            elif text(r.get("status")) == "entered_in_error":
                status = "entered-in-error"
            else:
                status = "active"
            rid = self.pid("orders", root)
            self.add({
                "resourceType": "ServiceRequest",
                "id": rid,
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("orders", r["row_id"])}],
                "status": status,
                "intent": "order",
                "category": [{"text": {"lab": "Laboratory", "gas": "Blood gas", "micro": "Microbiology", "imaging": "Imaging"}.get(otype or "", otype or "Order")}],
                "code": _cc(codes, label),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "authoredOn": iso(r.get("event_time")),
                "occurrenceDateTime": iso(r.get("collect_time")),
                "specimen": None,
                "note": _note(
                    f"Collected {iso(r.get('collect_time'))}" if not is_na(r.get("collect_time")) else None,
                    f"Resulted {iso(r.get('result_time'))}" if not is_na(r.get("result_time")) else None,
                    f"Cancelled {iso(r.get('cancelled_time'))}" if not is_na(r.get("cancelled_time")) else None,
                ),
            })
            spec = text(r.get("specimen_id"))
            if otype == "micro" and spec:
                by_specimen.setdefault(spec, rid)
        return by_specimen

    def microbiology(self, order_by_specimen: dict[str, str]) -> None:
        stages = _current_rows(self.view, "micro_results")
        by_spec: dict[str, list[tuple[dict, str, int]]] = {}
        for item in stages:
            spec = text(item[0].get("specimen_id")) or f"row:{item[0]['row_id']}"
            by_spec.setdefault(spec, []).append(item)
        for spec, rows in by_spec.items():
            stype = next((text(r.get("specimen_type")) for r, _, _ in rows if text(r.get("specimen_type"))), None) or ""
            spec_codes = list(C.SPECIMEN_CODES.get(stype, []))
            spec_name = SPECIMENS.get(stype, stype or "Culture")
            result_refs, summary = [], []
            valid = [x for x in rows if text(x[0].get("status")) not in schema.INVALID_STATUSES]
            for r, root, version in rows:
                stage = text(r.get("stage")) or "result"
                org = text(r.get("organism_key"))
                res = {
                    "resourceType": "Observation",
                    "id": self.pid("micro_results", root),
                    "meta": _meta(version, r.get("available_time")),
                    "identifier": [{"system": ROW_SYSTEM, "value": self.pid("micro_results", r["row_id"])}],
                    "status": OBS_STATUS.get(text(r.get("status")) or "final", "unknown"),
                    "category": _category("laboratory", _CATS["laboratory"]),
                    "code": _cc(spec_codes, f"{spec_name}: {stage}"),
                    "subject": self.subject(),
                    "encounter": self.encounter(),
                    "effectiveDateTime": iso(r.get("event_time")),
                    "issued": iso(r.get("available_time")),
                    "specimen": {"identifier": {"system": SPECIMEN_SYSTEM, "value": self.pid("specimen", spec)}},
                }
                line = None
                if org:
                    # The coded category can cover several distinct laboratory reports.
                    wording = text(r.get("value_text")) or ORGANISMS.get(org, org)
                    res["valueCodeableConcept"] = _cc(list(C.ORGANISM_CODES.get(org, [])), wording)
                    line = f"{stage.capitalize()}: {wording}"
                elif text(r.get("value_text")):
                    res["valueString"] = text(r.get("value_text"))
                    line = f"{stage.capitalize()}: {text(r.get('value_text'))}"
                else:
                    res["dataAbsentReason"] = {"coding": [{"system": ABSENT, "code": "unknown", "display": "Unknown"}]}
                comps = []
                for s in split_list(r.get("susceptibilities")):
                    drug, _, result = s.partition(":")
                    dname = DRUGS[drug][0] if drug in DRUGS else drug
                    comp = {"code": {"text": f"{dname} susceptibility"}, "valueString": result or "unknown"}
                    if result in ("S", "R", "I"):
                        comp["interpretation"] = [{"coding": [{"system": INTERP, "code": result,
                                                               "display": {"S": "Susceptible", "R": "Resistant", "I": "Intermediate"}[result]}]}]
                    comps.append(comp)
                if comps:
                    res["component"] = comps
                    line = (line or stage.capitalize()) + "; " + ", ".join(f"{c['code']['text'].replace(' susceptibility', '')} {c['valueString']}" for c in comps)
                if text(r.get("comment")):
                    res["note"] = [{"text": text(r.get("comment"))}]
                if res["status"] == "entered-in-error":
                    res.pop("dataAbsentReason", None)
                self.add(res)
                result_refs.append(_ref("Observation", res["id"]))
                if line and res["status"] not in ("entered-in-error", "cancelled"):
                    summary.append(line)
            if not valid:
                continue
            final = any(text(r.get("stage")) == "final" and text(r.get("status")) in ("final", "amended", "corrected", None) for r, _, _ in valid)
            last = max(valid, key=lambda x: (x[0]["available_time"], str(x[0]["row_id"])))[0]
            first = min(rows, key=lambda x: (x[0]["event_time"], str(x[0]["row_id"])))[0]
            rep = {
                "resourceType": "DiagnosticReport",
                "id": self.pid("specimen", f"{spec}:report"),
                "meta": _meta(len(valid), last.get("available_time")),
                "status": "final" if final else "preliminary",
                "category": [{"coding": [{"system": DIAG_SECTION, "code": "MB", "display": "Microbiology"}]}],
                "code": _cc(spec_codes, spec_name),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "effectiveDateTime": iso(first.get("event_time")),
                "issued": iso(last.get("available_time")),
                "result": result_refs,
                "conclusion": ". ".join(summary) if summary else None,
                "basedOn": [_ref("ServiceRequest", order_by_specimen[spec])] if spec in order_by_specimen else None,
                "specimen": None,
            }
            self.add(rep)

    def imaging(self) -> None:
        for r, root, version in _current_rows(self.view, "imaging_reports"):
            modality = text(r.get("modality"))
            codes = list(C.CHEST_XRAY_CODES) if C.is_chest_xray(modality) else []
            findings = split_list(r.get("coded_findings"))
            status = REPORT_STATUS.get(text(r.get("status")) or "final", "unknown")
            self.add({
                "resourceType": "DiagnosticReport",
                "id": self.pid("imaging_reports", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("imaging_reports", r["row_id"])}],
                "status": status,
                "category": [{"coding": [{"system": DIAG_SECTION, "code": "RAD", "display": "Radiology"}]}],
                # A report with no verified code carries the display name of its modality, as the order of the
                # same scan does: "CT chest", where the raw key "ct_chest" stood
                # before.
                "code": _cc(codes, "Chest X-ray" if codes else (C.order_name("imaging", modality) or "Imaging")),
                "subject": self.subject(),
                "encounter": self.encounter(),
                "effectiveDateTime": iso(r.get("event_time")),
                "issued": iso(r.get("available_time")),
                "conclusion": text(r.get("text")),
                "conclusionCode": [{"text": f.replace("_", " ")} for f in findings] or None,
            })

    # -- Medications and notes -------------------------------------------------
    def medication_requests(self) -> dict[str, str]:
        rows = _current_rows(self.view, "prescriptions")
        # References follow the same version chains as their emitted target resources.
        ids = {str(r["row_id"]): self.pid("prescriptions", root) for r, root, _ in rows}
        roots = {root: self.pid("prescriptions", root) for _, root, _ in rows}
        for raw, (root, _) in _chains(self.view.visible["prescriptions"]).items():
            if raw not in ids and root in roots:
                ids[raw] = roots[root]
        holds = holds_by_prescription(self.view)
        for r, root, version in rows:
            key = text(r.get("drug_key")) or ""
            name = DRUGS[key][0] if key in DRUGS else key
            own_holds = holds.get(str(r["row_id"]), [])
            state = prescription_state(r, own_holds, self.view.as_of)
            status = {"on_hold": "on-hold", "not_started": "active"}.get(state, state)
            if r.get("status") in schema.INVALID_STATUSES:
                status = "entered-in-error" if r["status"] == "entered_in_error" else "cancelled"
            reason = None
            if status == "on-hold":
                reason = "; ".join(text(h.get("reason")) or "On hold"
                                   for h in active_holds(own_holds, self.view.as_of))
            elif status == "stopped":
                reason = text(r.get("stop_reason"))
            repeat = {"boundsPeriod": {"start": iso(r.get("start_time")), "end": iso(r.get("planned_end_time"))}}
            if not is_na(r.get("interval_h")):
                repeat.update(frequency=1, period=plain(r["interval_h"]), periodUnit="h")
            dose_rate = {}
            if not is_na(r.get("dose")):
                dose_rate["doseQuantity"] = _quantity(r["dose"], text(r.get("dose_unit")), drug=True)
            rate_range = {edge: _quantity(r[col], text(r.get("rate_unit")), drug=True)
                          for edge, col in (("low", "rate_min"), ("high", "rate_max")) if not is_na(r.get(col))}
            if rate_range:
                dose_rate["rateRange"] = rate_range
            dosage = {"route": {"text": text(r.get("route"))}, "timing": {"repeat": repeat},
                      "asNeededBoolean": True if r.get("kind") == "prn" else None,
                      "doseAndRate": [dose_rate] if dose_rate else None}
            if not is_na(r.get("max_per_24h")):
                dosage["maxDosePerPeriod"] = {"numerator": _quantity(r["max_per_24h"], text(r.get("max_unit")), drug=True),
                                             "denominator": _quantity(24, "h")}
            prior = ids.get(text(r.get("replaces_row_id")))
            self.add({
                "resourceType": "MedicationRequest", "id": self.pid("prescriptions", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("prescriptions", r["row_id"])}],
                "status": status, "statusReason": {"text": reason} if reason else None, "intent": "order",
                "subject": self.subject(), "encounter": self.encounter(),
                "authoredOn": iso(r.get("event_time")),
                "medicationCodeableConcept": _cc(list(C.DRUG_CODES.get(key, [])), name),
                "dosageInstruction": [dosage],
                "reasonCode": [{"text": text(r.get("indication"))}] if text(r.get("indication")) else None,
                "priorPrescription": _ref("MedicationRequest", prior) if prior else None,
                "note": _note(text(r.get("target"))),
            })
        return ids

    def medications(self, prescription_ids: dict[str, str]) -> None:
        for r, root, version in _current_rows(self.view, "medication_administrations"):
            key = text(r.get("drug_key")) or ""
            name = DRUGS[key][0] if key in DRUGS else key
            status = text(r.get("status"))
            start = r.get("start_time") if not is_na(r.get("start_time")) else r.get("event_time")
            end = r.get("end_time")
            rate, dose = r.get("rate"), r.get("dose")
            infusion = is_infusion(key, rate, dose, r.get("dose_unit"))
            # a bag's additive while the bag runs: its dose and end are masked at T, so it is
            # in progress, with a start and no dosage (FHIR R4 mad-1 asks a dosage for a dose or a rate)
            if status == "entered_in_error":
                fstatus = "entered-in-error"
            elif not is_na(end):
                fstatus = "completed"
            else:
                fstatus = "in-progress"
                # A once bag may omit its end. Use only visible volume and rate in their
                # canonical units. A future recorded end also masks dose, so it cannot be replaced
                # by an earlier calculated end. Keep the recorded effectivePeriod unchanged.
                if (not infusion and text(r.get("dose_unit")) == "mL" and text(r.get("rate_unit")) == "mL/h"
                        and not is_na(dose) and not is_na(rate) and not is_na(start)
                        and math.isfinite(dose) and math.isfinite(rate) and dose >= 0 and rate > 0):
                    calculated_end = pd.Timestamp(start) + pd.Timedelta(hours=dose / rate)
                    # The view masks only ends strictly after T, so equality is completed too.
                    if calculated_end <= self.view.as_of:
                        fstatus = "completed"
            dosage: dict[str, Any] = {"route": {"text": text(r.get("route"))} if text(r.get("route")) else None}
            # The amount of an infusion segment still running at T may encode when it stops, so it is left out.
            running = infusion and is_na(end)
            if plain(r.get("dose")) is not None and not running:
                dosage["dose"] = _quantity(r.get("dose"), text(r.get("dose_unit")), drug=True)
            if plain(r.get("rate")) is not None:
                dosage["rateQuantity"] = _quantity(r.get("rate"), text(r.get("rate_unit")), drug=True)
            if "dose" not in dosage and "rateQuantity" not in dosage:
                dosage = None  # mad-1: no dosage of a route alone
            res = {
                "resourceType": "MedicationAdministration",
                "id": self.pid("medication_administrations", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("medication_administrations", r["row_id"])}],
                "status": fstatus,
                "medicationCodeableConcept": _cc(list(C.DRUG_CODES.get(key, [])), name),
                "subject": self.subject(),
                "context": self.encounter(),
                "request": _ref("MedicationRequest", prescription_ids[text(r.get("prescription_id"))])
                if text(r.get("prescription_id")) in prescription_ids else None,
                "dosage": dosage,
                "note": _note(f"Rate based on weight {plain(r.get('weight_used_kg'))} kg"
                              if plain(r.get("weight_used_kg")) is not None else None),
                # The start alone while the giving runs at T; the end once it is visible.
                "effectivePeriod": {"start": iso(start), "end": iso(end)},
            }
            self.add(res)

    def omissions(self, prescription_ids: dict[str, str]) -> None:
        """A due dose that was not given: status not-done at the time it fell due, from the minute it is
        charted (the view holds it only from its available_time). The medicine is that of its prescription."""
        drugs = {str(r["row_id"]): text(r.get("drug_key")) for r in self.view.visible["prescriptions"].to_dict("records")}
        for r, root, version in _current_rows(self.view, "dose_omissions"):
            rx = text(r.get("prescription_id"))
            key = drugs.get(rx) or ""
            name = DRUGS[key][0] if key in DRUGS else key or None
            code = text(r.get("omission_code"))
            reason = OMISSION_CODES.get(code, code) if code else None
            self.add({
                "resourceType": "MedicationAdministration",
                "id": self.pid("dose_omissions", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("dose_omissions", r["row_id"])}],
                "status": "entered-in-error" if text(r.get("status")) == "entered_in_error" else "not-done",
                "statusReason": [{"coding": [{"system": OMISSION_SYSTEM, "code": code, "display": reason}], "text": reason}]
                if code else None,
                "medicationCodeableConcept": _cc(list(C.DRUG_CODES.get(key, [])), name or "Medicine not recorded"),
                "subject": self.subject(),
                "context": self.encounter(),
                "effectiveDateTime": iso(r.get("due_time")),
                "request": _ref("MedicationRequest", prescription_ids[rx]) if rx in prescription_ids else None,
            })

    def notes(self) -> None:
        for r, root, version in _current_rows(self.view, "notes"):
            body = text(r.get("text")) or ""
            status = text(r.get("status"))
            ntype = text(r.get("note_type")) or "note"
            self.add({
                "resourceType": "DocumentReference",
                "id": self.pid("notes", root),
                "meta": _meta(version, r.get("available_time")),
                "identifier": [{"system": ROW_SYSTEM, "value": self.pid("notes", r["row_id"])}],
                "status": "entered-in-error" if status == "entered_in_error" else "current",
                "docStatus": {"amended": "amended", "corrected": "amended", "preliminary": "preliminary",
                              "entered_in_error": "entered-in-error"}.get(status or "", "final"),
                "type": {"text": ntype.replace("_", " ").capitalize() + " note"},
                "category": [{"text": "Clinical note"}],
                "subject": self.subject(),
                "date": iso(r.get("available_time")),
                "description": f"{ntype.replace('_', ' ').capitalize()} note by {text(r.get('author_role')) or 'clinician'}",
                "content": [{"attachment": {"contentType": "text/plain", "language": "en-GB",
                                            "data": base64.b64encode(body.encode("utf-8")).decode("ascii"),
                                            "title": f"{ntype.replace('_', ' ').capitalize()} note",
                                            "creation": iso(r.get("available_time"))}}],
                "context": {"encounter": [self.encounter()],
                            "period": {"start": iso(r.get("event_time")), "end": iso(r.get("event_time"))}},
            })

    def build(self) -> list[dict]:
        self.patient()
        if self.patient_id is None:
            return []
        self.encounter_resource()
        self.conditions()
        self.allergies()
        self.procedures()
        orders = self.service_requests()
        self.patient_observations()
        self.chart_and_lab_observations()
        self.fluid_observations()
        self.microbiology(orders)
        self.imaging()
        prescription_ids = self.medication_requests()
        self.medications(prescription_ids)
        self.omissions(prescription_ids)
        self.notes()
        rank = {t: i for i, t in enumerate(RESOURCE_ORDER)}
        return sorted(self.resources, key=lambda r: rank.get(r["resourceType"], 99))  # stable within a type


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def resolve_as_of(stay: StayRecord, as_of: Any) -> pd.Timestamp | None:
    """None for the whole record; an ISO time; or an offset after admission such as '+24h' or '36h'."""
    if as_of is None or (isinstance(as_of, str) and not as_of.strip()):
        return None
    if isinstance(as_of, str):
        m = re.fullmatch(r"\+?\s*(\d+(?:\.\d+)?)\s*h", as_of.strip().lower())
        if m:
            return stay.admit_time + pd.Timedelta(hours=float(m.group(1)))
    return to_timestamp(as_of if isinstance(as_of, (str, pd.Timestamp)) else pd.Timestamp(as_of))


def stay_bundle(stay_record: StayRecord, as_of: Any = None, *, bundle_type: str = "collection", validate: bool = True,
                key: str | bytes | None = None) -> dict:
    """One FHIR R4 Bundle for a stay; with as_of, only what the StayView at T shows.

    bundle_type "collection" (default) or "transaction" (entries carry PUT requests so the bundle
    can be posted to a FHIR server). validate=True checks every resource and the bundle against the
    fhir.resources R4B models and raises on the first invalid one.
    key: the secret for resource ids, the same scheme as the tools (tools.common.public_id). Default
    SYNTHICU_ID_KEY, else a random key per process; give a key (or set the variable) for
    reproducible files, or to match the ids a server shows.
    """
    if bundle_type not in ("collection", "transaction"):
        raise ValueError("bundle_type must be 'collection' or 'transaction'")
    id_key = as_key(key) if key is not None else current_id_key()
    t = resolve_as_of(stay_record, as_of)
    if t is None:
        view = make_view(stay_record, pd.Timestamp.max)
    else:
        v = make_view(stay_record, t)
        # the same second line of defence as the tools: nothing timed after T (tools.common.drop_future)
        view = StayView(v.stay_id, v.as_of, {k: drop_future(df, t, table=k) for k, df in v.current.items()},
                        {k: drop_future(df, t, table=k) for k, df in v.visible.items()})
    resources = _Builder(stay_record, view, t, id_key).build()
    stamp = t if t is not None else stay_record.last_available_time
    entries = []
    for res in resources:
        e: dict[str, Any] = {"fullUrl": f"{FHIR_BASE}/{res['resourceType']}/{res['id']}", "resource": res}
        if bundle_type == "transaction":
            e["request"] = {"method": "PUT", "url": f"{res['resourceType']}/{res['id']}"}
        entries.append(e)
    bundle = {
        "resourceType": "Bundle",
        "id": fhir_id(f"{stay_record.stay_id}-{'asof-' + stamp.strftime('%Y%m%dT%H%M') if t is not None else 'full'}"),
        "meta": {"tag": [dict(LABEL_TAG)]},
        "identifier": {"system": f"{ID_SYSTEM}:bundle", "value": f"{stay_record.stay_id}|{iso(t) if t is not None else 'full'}"},
        "type": bundle_type,
        "timestamp": iso(stamp),
        "entry": entries,
    }
    if validate:
        validate_bundle(bundle)
    return bundle


class FHIRValidationDependencyError(ImportError):
    """The FHIR R4B validation dependencies could not be loaded."""


def _require_validation_dependencies() -> None:
    """Load every exported resource model before an export can write anything."""
    try:
        from fhir.resources.R4B import get_fhir_model_class

        # Model imports are lazy. Importing R4B alone does not check their dependencies.
        for resource_type in (*RESOURCE_ORDER, "Bundle"):
            get_fhir_model_class(resource_type)
    except ImportError as exc:
        raise FHIRValidationDependencyError(
            "FHIR validation requires fhir.resources with its R4B models. "
            "Install or repair it with `python -m pip install 'fhir.resources>=7,<8.4'`, "
            "or use `synthicu export-fhir --no-validate` to skip validation."
        ) from exc


def validate_resource(res: dict) -> None:
    from fhir.resources.R4B import get_fhir_model_class

    get_fhir_model_class(res["resourceType"]).model_validate(res)


def validate_bundle(bundle: dict) -> None:
    """Validate every entry and the bundle with the fhir.resources R4B models."""
    from fhir.resources.R4B import get_fhir_model_class

    for e in bundle.get("entry", []):
        validate_resource(e["resource"])
    get_fhir_model_class("Bundle").model_validate(bundle)


def iter_resources(bundle: dict) -> Iterable[dict]:
    for e in bundle.get("entry", []):
        yield e["resource"]


def export_cohort(cohort_path: Any, out: Any, as_of: Any = None, *, bundle_type: str = "collection", validate: bool = True,
                  key: str | bytes | None = None) -> dict:
    """Write one Bundle per stay to out/<stay_id>.json and a manifest.json. Returns the manifest, with the stays that were
    not yet admitted at T.

    as_of: None (whole record), an ISO time (stays not yet admitted at T are skipped) or an offset
    after each stay's admission such as '+24h'. key: as for stay_bundle; one key for the whole export.
    """
    if validate:
        _require_validation_dependencies()
    id_key = as_key(key) if key is not None else current_id_key()
    cohort = cohort_path if isinstance(cohort_path, Cohort) else Cohort.load(cohort_path)
    root = Path(out)
    root.mkdir(parents=True, exist_ok=True)
    files, skipped = [], []
    for sid in cohort.stay_ids():
        stay = cohort.stay(sid)
        t = resolve_as_of(stay, as_of)
        if t is not None and t < stay.admit_time:
            skipped.append(sid)
            continue
        bundle = stay_bundle(stay, t, bundle_type=bundle_type, validate=validate, key=id_key)
        name = f"{fhir_id(sid)}.json"
        (root / name).write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        files.append({"stay_id": sid, "file": name, "as_of": iso(t), "n_resources": len(bundle["entry"])})
    manifest = {
        "label": LABEL,
        "format": "FHIR R4 Bundle per stay (validated with fhir.resources R4B)" if validate else "FHIR R4 Bundle per stay",
        "bundle_type": bundle_type,
        "id_scheme": ID_SCHEME,
        "id_key": id_key_source(key),  # where the key came from, never the key
        "as_of": as_of if as_of is None or isinstance(as_of, str) else iso(as_of),
        "files": files,
        "skipped_not_admitted": skipped,
    }
    filed = dict(manifest)
    if as_of is not None:  # an admission after T is a later fact: the caller learns which stays, the folder does not
        del filed["skipped_not_admitted"]
        filed["not_yet_admitted"] = "left out of this export and not named"
    (root / "manifest.json").write_text(json.dumps(filed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest
