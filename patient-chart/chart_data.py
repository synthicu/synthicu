"""Patient-only visible-table adapter. No imports from the upstream application.

The contract below is transcribed only from the permitted visible schema. Supplying
an explicit generated-cohort ``visible`` directory is an operator provenance
assertion, not proof that arbitrary text is safe. Unknown contracts fail closed.
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any

from descriptive_dictionary import DictionaryError, validate_dictionary, dictionary_for_rows

CONTRACT_VERSION = "visible-patient-v8"
SOURCE_LABEL = "Synthetic data. Clinician-designed."
COMMON = {"row_id": "string", "stay_id": "string", "event_time": "timestamp", "available_time": "timestamp", "status": "string", "supersedes_row_id": "string"}
SPECIFIC = {
    "patients": {"patient_id": "string", "sex": "string", "age_years": "integer", "height_cm": "number", "comorbidities": "string", "premorbid_creatinine_umol_l": "number", "premorbid_creatinine_date": "timestamp"},
    "admissions": {"admit_source": "string", "admit_time": "timestamp"},
    "discharges": {"discharge_status": "string"},
    "chart_events": {"item_key": "string", "value_num": "number", "value_text": "string", "unit": "string", "source": "string", "comment": "string"},
    "lab_results": {"specimen_id": "string", "item_key": "string", "value_num": "number", "value_text": "string", "unit": "string", "ref_low": "number", "ref_high": "number", "abnormal_flag": "string", "comment": "string"},
    "orders": {"order_type": "string", "order_key": "string", "specimen_id": "string", "collect_time": "timestamp", "result_time": "timestamp", "cancelled_time": "timestamp"},
    "micro_results": {"specimen_id": "string", "specimen_type": "string", "stage": "string", "organism_key": "string", "susceptibilities": "string", "value_text": "string", "comment": "string"},
    "imaging_reports": {"modality": "string", "text": "string", "coded_findings": "string"},
    "medication_administrations": {"drug_key": "string", "route": "string", "dose": "number", "dose_unit": "string", "rate": "number", "rate_unit": "string", "weight_used_kg": "number", "start_time": "timestamp", "end_time": "timestamp"},
    "fluid_io": {"direction": "string", "category": "string", "volume_ml": "number", "period_start": "timestamp"},
    "procedures": {"procedure_key": "string", "start_time": "timestamp", "end_time": "timestamp"},
    "conditions": {"condition_key": "string", "onset_time": "timestamp", "clinical_status": "string", "verification": "string"},
    "notes": {"note_type": "string", "author_role": "string", "text": "string"},
}
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
LEGACY_CONTRACT = deepcopy(CONTRACT)
SPECIFIC["medication_administrations"]["prescription_id"] = "string"
SPECIFIC["prescriptions"] = {
    "drug_key": "string", "kind": "string", "route": "string",
    "dose": "number", "dose_unit": "string", "interval_h": "number",
    "max_per_24h": "number", "max_unit": "string", "lockout_min": "number",
    "rate_min": "number", "rate_max": "number", "rate_unit": "string",
    "weight_kg": "number", "preparation": "string", "conc_value": "number", "conc_unit": "string",
    "additive_drug_key": "string", "additive_dose": "number", "additive_unit": "string",
    "target": "string", "indication": "string", "protocol_key": "string",
    "start_time": "timestamp", "planned_end_time": "timestamp", "stop_time": "timestamp",
    "stop_reason": "string", "replaces_row_id": "string",
}
SPECIFIC["prescription_holds"] = {
    "prescription_id": "string", "start_time": "timestamp", "end_time": "timestamp", "reason": "string",
}
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
V3_CONTRACT = deepcopy(CONTRACT)
# Each regular course is on the drug round or its own clock, and each regular giving has the
# time it fell due (contract v4). Both are loaded; the chart shows them from contract v6.
SPECIFIC["prescriptions"]["schedule"] = "string"
SPECIFIC["medication_administrations"]["due_time"] = "timestamp"
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
V4_CONTRACT = deepcopy(CONTRACT)
# The oxygen prescription states its SpO2 target range (contract v5). Loaded; the chart shows the range in
# the prescription's target text as before.
SPECIFIC["prescriptions"].update({"target_low": "number", "target_high": "number", "target_unit": "string"})
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
V5_CONTRACT = deepcopy(CONTRACT)
# Contract v6: the due doses of a regular course that were not given, with the reason charted. The
# Medication chart shows them, and the due time and timing of each giving, in their own lanes.
SPECIFIC["dose_omissions"] = {
    "prescription_id": "string", "due_time": "timestamp", "omission_code": "string", "hold_id": "string",
}
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
V6_CONTRACT = deepcopy(CONTRACT)
# Contract v7: recorded drug allergy status, including explicit pharmacist confirmations.
SPECIFIC["allergies"] = {
    "allergy_key": "string", "reaction": "string", "criticality": "string",
    "verification": "string", "recorder_role": "string",
}
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
V7_CONTRACT = deepcopy(CONTRACT)
# Contract v8: each procedure row carries its side, `laterality` (left, right or null). The
# chart shows a charted side after the procedure's name.
SPECIFIC["procedures"]["laterality"] = "string"
CONTRACT = {name: {**COMMON, **fields} for name, fields in SPECIFIC.items()}
CONTRACTS = {"visible-patient-v2": LEGACY_CONTRACT, "visible-patient-v3": V3_CONTRACT, "visible-patient-v4": V4_CONTRACT,
             "visible-patient-v5": V5_CONTRACT, "visible-patient-v6": V6_CONTRACT,
             "visible-patient-v7": V7_CONTRACT, CONTRACT_VERSION: CONTRACT}
# Visible tables that the chart does not chart yet, each named. The chart sets them aside unread. Any
# other table outside the contract still fails closed. Allergies are part of v7, not an unread exception.
# `usual_medicines` waits until agents can read the usual medicines too.
NOT_CHARTED_YET = frozenset({"usual_medicines"})
STATUSES = frozenset(("preliminary", "final", "amended", "corrected", "entered_in_error", "cancelled"))
INVALID_STATUSES = frozenset(("entered_in_error", "cancelled"))
MAX_ROWS_PER_TABLE = 500_000
MAX_ROWS_TOTAL = 2_000_000
MAX_FILE_BYTES = 256 * 1024 * 1024
# The old in-memory limits remain for invented/legacy dictionary inputs. File
# imports use bounded batches and a disk index, never a larger in-memory cap.
MAX_ROWS_PER_STAY = 500_000  # All tables together, including correction history.
MAX_STAYS = 10_000  # Bounds the in-memory stay counts and scheduler summaries.
PARQUET_BATCH_ROWS = 512
MAX_ROW_GROUP_BYTES = MAX_FILE_BYTES
MAX_INDEX_BYTES = 8 * 1024 * 1024 * 1024

class ContractError(ValueError):
    """Safe, non-patient-bearing exception for rejected sources or requests."""


def parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        if getattr(value, "nanosecond", 0):
            raise ContractError("Sub-microsecond timestamps are unsupported.")
        result = value
    elif isinstance(value, str) and 10 <= len(value) <= 40:
        if re.search(r"[.,]\d{7,}", value):
            raise ContractError("Sub-microsecond timestamps are unsupported.")
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ContractError("Invalid UTC timestamp.") from None
        if "T" not in value and " " not in value:
            raise ContractError("A complete timestamp is required.")
    else:
        raise ContractError("Invalid UTC timestamp.")
    if result.tzinfo is None:
        # Upstream visible timestamps are explicitly UTC-naive.
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def iso_time(value: Any) -> str:
    return parse_time(value).isoformat(timespec="microseconds").replace(".000000", "").replace("+00:00", "Z")


def _value(value: Any, kind: str, field: str) -> Any:
    if value is None:
        return None
    if kind == "string":
        if not isinstance(value, str) or len(value) > (100_000 if field in ("text", "comment") else 4096):
            raise ContractError("A patient field has an unsupported type or length.")
        if "\x00" in value:
            raise ContractError("A patient field contains an unsupported character.")
        return value
    if kind == "timestamp":
        return iso_time(value)
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int) or not -(2**63) <= value < 2**63:
            raise ContractError("An integer patient field is invalid.")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ContractError("A numeric patient field is invalid.")
    return float(value)


def validate_tables(raw: Any, contract_version=CONTRACT_VERSION) -> dict[str, list[dict[str, Any]]]:
    """Validate exact field sets and primitive types, returning a detached DTO source. The named tables that the
    chart does not chart yet (`NOT_CHARTED_YET`) are set aside unread; any other unknown table fails closed."""
    contract = CONTRACTS.get(contract_version)
    if isinstance(raw, dict):
        raw = {table: rows for table, rows in raw.items() if table not in NOT_CHARTED_YET}
    if contract is None or not isinstance(raw, dict) or set(raw) != set(contract):
        raise ContractError("Unsupported patient table contract.")
    result: dict[str, list[dict[str, Any]]] = {}
    total = 0
    for table, fields in contract.items():
        rows = raw[table]
        if not isinstance(rows, list) or len(rows) > MAX_ROWS_PER_TABLE:
            raise ContractError("Unsupported patient table size or type.")
        total += len(rows)
        if total > MAX_ROWS_TOTAL:
            raise ContractError("Patient source exceeds the supported row limit.")
        clean = []
        ids = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) != set(fields):
                raise ContractError("Unsupported patient field contract.")
            out = {key: _value(row[key], kind, key) for key, kind in fields.items()}
            if any(out[key] is None or out[key] == "" for key in ("row_id", "stay_id", "event_time", "available_time", "status")):
                raise ContractError("A required patient provenance field is missing.")
            if len(out["row_id"]) > 256 or len(out["stay_id"]) > 256:
                raise ContractError("A patient identifier is too long.")
            if out["status"] not in STATUSES or out["row_id"] in ids:
                raise ContractError("Invalid patient status or duplicate row identifier.")
            ids.add(out["row_id"])
            clean.append(out)
        # Corrections may only refer to a same-stay row in the same table and may
        # not predate the row they replace. Reject cycles as well as dangling IDs.
        by_id = {row["row_id"]: row for row in clean}
        for row in clean:
            target = row["supersedes_row_id"]
            visited = {row["row_id"]}
            while target is not None:
                previous = by_id.get(target)
                if previous is None or previous["stay_id"] != row["stay_id"] or target in visited:
                    raise ContractError("Unsupported patient correction relationship.")
                if parse_time(previous["available_time"]) > parse_time(row["available_time"]):
                    raise ContractError("Unsupported patient correction chronology.")
                visited.add(target)
                target = previous["supersedes_row_id"]
        result[table] = clean
    return result


def visible_root(directory: str | Path) -> Path:
    """Resolve legitimate ancestor aliases, but never a linked visible directory."""
    root = Path(directory).expanduser()
    if not root.is_absolute() or root.name != "visible":
        raise ContractError("Select an absolute generated-cohort visible directory.")
    if root.is_symlink():
        raise ContractError("The visible directory must not be a symlink.")
    try:
        root = root.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ContractError("The visible directory must resolve to a local directory.") from None
    if root.name != "visible" or not root.is_dir():
        raise ContractError("The resolved patient source must be a visible directory.")
    return root


@contextmanager
def visible_file(path, limit=MAX_FILE_BYTES):
    """Open a regular allowlisted file without following a final file link."""
    if path.is_symlink():
        raise ContractError("A required patient table is missing or unsupported: file symlink rule.")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except PermissionError:
        raise ContractError("The selected patient export cannot be opened by this process: file access denied.") from None
    except OSError:
        raise ContractError("A required patient table is missing or unsupported: regular file rule.") from None
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ContractError("A required patient table is missing or unsupported: regular file rule.")
        if before.st_size > limit:
            raise ContractError("Patient file exceeds the supported file-size limit.")
        yield stream
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ContractError("Patient source changed during validation.")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


# Standalone visible-file reader. The repository parity test checks these
# clocks against schema.ACTUAL_STARTS. Premorbid data is masked as a pair.
ACTUAL_STARTS = {
    "admissions": "admit_time",
    "medication_administrations": "start_time",
    "procedures": "start_time",
    "prescription_holds": "start_time",
    "dose_omissions": "due_time",
    "fluid_io": "period_start",
    "conditions": "onset_time",
}


def _row_clocks(table, row):
    clocks = (parse_time(row["event_time"]), parse_time(row["available_time"]))
    actual = row.get(ACTUAL_STARTS.get(table))
    return clocks if actual is None else (*clocks, parse_time(actual))


class IndexedTables(Mapping):
    """Private temporary, immutable normalized rows with table/stay indexes.

    Only an explicit table lookup materializes a table (compatibility for small
    callers). The chart and snapshot path use iter_rows/stay_tables throughout.
    No source file is reread after import. SQLite bounds its page cache on disk.
    """
    def __init__(self, contract_version=CONTRACT_VERSION, *, file_import=True):
        self.contract_version = contract_version
        self.contract = CONTRACTS[contract_version]
        self._folder = tempfile.TemporaryDirectory(prefix="patient-chart-index-")
        self._db = sqlite3.connect(Path(self._folder.name) / "rows.sqlite3", check_same_thread=False)
        self._db.execute("PRAGMA cache_size=-2048")
        self._db.execute("PRAGMA temp_store=FILE")
        self._db.execute("CREATE TABLE rows (table_name TEXT, position INTEGER, stay TEXT, row_id TEXT, payload TEXT, PRIMARY KEY(table_name, position), UNIQUE(table_name, row_id))")
        self._db.execute("CREATE INDEX stay_rows ON rows(stay, table_name, position)")
        self._counts = dict.fromkeys(self.contract, 0)
        self._stay_counts = {}
        self._bounds = {}
        self._admitted = set()
        self._file_import = file_import
        self._sealed = False
        self._lock = threading.RLock()

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None
            self._folder.cleanup()

    def __del__(self):
        if getattr(self, "_db", None) is not None:
            self.close()

    def __iter__(self):
        return iter(self.contract)

    def __len__(self):
        return len(self.contract)

    def __getitem__(self, table):
        return list(self.iter_rows(table))

    def __eq__(self, other):
        if not isinstance(other, Mapping) or set(self) != set(other):
            return False
        return all(self[table] == other[table] for table in self)

    def append(self, table, row):
        if self._sealed:
            raise ContractError("The patient index is immutable.")
        fields = self.contract[table]
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ContractError("Unsupported patient field contract.")
        out = {key: _value(row[key], kind, key) for key, kind in fields.items()}
        if any(out[key] is None or out[key] == "" for key in ("row_id", "stay_id", "event_time", "available_time", "status")):
            raise ContractError("A required patient provenance field is missing.")
        if len(out["row_id"]) > 256 or len(out["stay_id"]) > 256:
            raise ContractError("A patient identifier is too long.")
        if out["status"] not in STATUSES:
            raise ContractError("Invalid patient status or duplicate row identifier.")
        count = self._stay_counts.get(out["stay_id"], 0) + 1
        if self._file_import and count == 1 and len(self._stay_counts) >= MAX_STAYS:
            raise ContractError("Patient source exceeds the supported stay-count limit.")
        if self._file_import and count > MAX_ROWS_PER_STAY:
            raise ContractError("Patient source exceeds the per-stay row limit (all tables and history).")
        self._stay_counts[out["stay_id"]] = count
        try:
            self._db.execute("INSERT INTO rows VALUES (?,?,?,?,?)", (table, self._counts[table], out["stay_id"], out["row_id"], _canonical(out)))
        except sqlite3.IntegrityError:
            raise ContractError("Invalid patient status or duplicate row identifier.") from None
        self._counts[table] += 1
        eligible = max(_row_clocks(table, out))
        latest = max([eligible] + [parse_time(out[key]) for key, kind in fields.items()
                                  if kind == "timestamp" and out[key] is not None])
        review = parse_time(out["available_time"])
        bounds = self._bounds.setdefault(out["stay_id"], {"earliest": eligible, "latest": latest, "start": None, "review": review})
        bounds["earliest"] = min(bounds["earliest"], eligible)
        bounds["latest"] = max(bounds["latest"], latest)
        bounds["review"] = max(bounds["review"], review)
        if table == "admissions":
            self._admitted.add(out["stay_id"])
            if out["status"] not in INVALID_STATUSES:
                bounds["start"] = min(bounds["start"], eligible) if bounds["start"] is not None else eligible

    def iter_payloads(self, table, stay=None):
        if table not in self.contract:
            raise KeyError(table)
        sql = "SELECT payload FROM rows WHERE table_name=?"
        args = (table,)
        if stay is not None:
            sql += " AND stay=?"
            args += (stay,)
        with self._lock:
            cursor = self._db.execute(sql + " ORDER BY position", args)
            try:
                for (payload,) in cursor:
                    yield payload
            finally:
                cursor.close()

    def iter_rows(self, table, stay=None):
        for payload in self.iter_payloads(table, stay):
            yield json.loads(payload)

    def stay_tables(self, stay):
        return {table: list(self.iter_rows(table, stay)) for table in self}

    def finish(self):
        # Validate corrections across batches, including rows in stays without
        # an admission. Global row-id uniqueness was enforced by SQLite.
        self._db.commit()
        for stay in self._stay_counts:
            for table in self:
                rows = {r["row_id"]: r for r in self.iter_rows(table, stay)}
                done = set()
                for row in rows.values():
                    current, path = row, set()
                    while current["row_id"] not in done:
                        key = current["row_id"]
                        if key in path:
                            raise ContractError("Unsupported patient correction relationship.")
                        path.add(key)
                        target = current["supersedes_row_id"]
                        if target is None:
                            break
                        previous = rows.get(target)
                        if previous is None:
                            raise ContractError("Unsupported patient correction relationship.")
                        if parse_time(previous["available_time"]) > parse_time(current["available_time"]):
                            raise ContractError("Unsupported patient correction chronology.")
                        current = previous
                    done.update(path)
        self._sealed = True
        self._bounds = {stay: {key: iso_time(value) if value is not None else None for key, value in bounds.items()}
                        for stay, bounds in self._bounds.items()}
        self._db.execute("PRAGMA query_only=ON")
        return self

    def check_disk_limit(self):
        if self._file_import:
            pages = self._db.execute("PRAGMA page_count").fetchone()[0]
            size = self._db.execute("PRAGMA page_size").fetchone()[0]
            if pages * size > MAX_INDEX_BYTES:
                raise ContractError("Patient source exceeds the temporary index size limit.")


def load_visible_directory(directory: str | Path) -> IndexedTables:
    """Validate the 17 exact v8 patient filenames in bounded batches, indexing on disk.

    Only CONTRACT filenames are opened; no directory scan, manifest read or
    producer import is needed. The visible directory and file links are refused.
    """
    root = visible_root(directory)
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise ContractError("Reading the patient export requires the optional pyarrow package.") from None
    loaded = IndexedTables()
    try:
        for table, fields in CONTRACT.items():
            with visible_file(root / f"{table}.parquet", MAX_FILE_BYTES) as stream:
                source = pq.ParquetFile(stream, thrift_string_size_limit=1024 * 1024, thrift_container_size_limit=100_000)
                arrow_schema = source.schema_arrow
                if len(arrow_schema.names) != len(set(arrow_schema.names)) or set(arrow_schema.names) != set(fields):
                    raise ContractError("Unsupported patient Parquet field contract.")
                for field in arrow_schema:
                    dtype = field.type
                    kind = fields[field.name]
                    acceptable = ((kind == "string" and (pa.types.is_string(dtype) or pa.types.is_large_string(dtype)))
                        or (kind == "timestamp" and pa.types.is_timestamp(dtype) and dtype.tz in (None, "UTC"))
                        or (kind == "integer" and pa.types.is_int64(dtype))
                        or (kind == "number" and pa.types.is_float64(dtype)))
                    if not acceptable:
                        raise ContractError("Unsupported patient Parquet type contract.")
                for index in range(source.num_row_groups):
                    if source.metadata.row_group(index).total_byte_size > MAX_ROW_GROUP_BYTES:
                        raise ContractError("Patient Parquet row group exceeds the decoded-size limit.")
                for batch in source.iter_batches(batch_size=PARQUET_BATCH_ROWS, columns=list(fields), use_threads=False):
                    for index, field in enumerate(batch.schema):
                        if fields[field.name] == "timestamp" and field.type.unit == "ns":
                            try:
                                checked = batch.column(index).cast(pa.timestamp("us", tz=field.type.tz), safe=True)
                            except pa.ArrowInvalid:
                                raise ContractError("Sub-microsecond timestamps are unsupported.") from None
                            batch = batch.set_column(index, field.name, checked)
                    for row in batch.to_pylist():
                        loaded.append(table, row)
                    loaded.check_disk_limit()
                if loaded._counts[table] != source.metadata.num_rows:
                    raise ContractError("Patient Parquet row count does not match its metadata.")
        return loaded.finish()
    except BaseException as error:
        loaded.close()
        if isinstance(error, ContractError):
            raise
        if isinstance(error, PermissionError):
            raise ContractError("The selected patient export cannot be opened by this process: file access denied.") from None
        if isinstance(error, Exception):
            raise ContractError("Unable to read the selected patient export safely: Parquet decoding rule.") from None
        raise


CAPABILITIES = {
    "vitals": True, "laboratoryResults": True, "laboratoryReferenceRanges": True,
    "laboratoryPanels": True, "microbiology": True, "microbiologySusceptibilities": True,
    "orders": True, "imagingReports": True, "imagingOrderLinks": True, "imagingImages": False,
    "notes": True, "noteVersions": True, "correctionHistory": True, "lifecycleHistory": True,
    "procedures": True, "devices": False, "deviceSites": False, "deviceActiveStatus": False,
    "medicationAdministrations": True, "prescriptions": True, "medicationOrders": True,
    "administrationOrderLinks": True, "dueTimes": True, "doseOmissions": True, "fluidVolumes": True, "fluidRates": False,
    "fluidCounters": False, "allergies": True, "recordedConditions": True, "encounterHistory": False,
}
LIMITATIONS = [
    "Historical views use recorded availability and explicit correction versions. Unversioned overwritten text or states cannot be reconstructed.",
    "Source prescriptions and explicit giving links are separate from locally authored intent. A giving's due time shows once it has passed, and a missed dose only from its charted omission record, once available; absent givings do not establish omitted doses.",
    "Procedure start/end fields are recorded intervals. An end does not establish physical device removal; sites and a verified device inventory are absent.",
    "Imaging links require a unique same-stay order with collection equal to report event and result equal to report availability. Unmatched or ambiguous records remain unlinked.",
    "Laboratory panels require a unique same-stay specimen relationship to an available lab or gas order. Equal timestamps alone never form a panel.",
    "Microbiology stages share explicit specimen context and are not inferred correction versions. No drug classes are supplied.",
    "Fluid volumes are attributed to their recorded interval end without invented within-interval allocation. Medication carrier volumes must not be added again from administration records.",
    "Future actual timestamps and paired latent values are masked before serialization. Unversioned prior states are not reconstructed.",
    "Rows with event times after the cutoff are withheld conservatively. Availability, event time and display window have different roles.",
    "Missing source records, allergies or personal identities mean not supplied, not negative clinical findings.",
]

# The medication line for a stored snapshot whose contract has no omission records (v2 to v5).
OLDER_MEDICATION_LIMITATION = ("Source prescriptions and explicit giving links are separate from locally authored intent. This stored "
    "source has no omission records; absent givings do not establish omitted doses.")


def fictional_identity(stay_id: str) -> dict[str, str]:
    digest = hashlib.sha256(("patient-chart-display-only-v1:" + stay_id).encode()).hexdigest().upper()
    words = ("Atlas", "Comet", "Orbit", "Quartz", "Nimbus", "Juniper", "Cobalt", "Lantern")
    return {"name": f"Fictional {words[int(digest[:2], 16) % len(words)]} {digest[2:6]}", "label": "Fictional display identity"}


class ChartStore:
    def __init__(self, raw_tables: dict | IndexedTables, demo: bool = False, dictionary=None, *, contract_version=CONTRACT_VERSION):
        self._indexed = isinstance(raw_tables, IndexedTables)
        if self._indexed:
            if not raw_tables._sealed or raw_tables.contract_version != contract_version:
                raise ContractError("Unsupported patient table contract.")
            self._tables = raw_tables
        else:
            self._tables = validate_tables(raw_tables, contract_version)
        self.contract_version = contract_version
        self.contract = CONTRACTS[contract_version]
        try:
            self._dictionary = validate_dictionary(dictionary)
        except DictionaryError as error:
            raise ContractError(str(error)) from None
        self.demo = bool(demo)
        if self._indexed:
            self._stay_ids = sorted(raw_tables._admitted)
            self._bounds = {stay: raw_tables._bounds[stay] for stay in self._stay_ids}
            self._stay_cache = (None, None)
            self._cache_lock = threading.RLock()
            return
        self._by_stay: dict[str, dict[str, list[dict]]] = {}
        self._row_times = {}
        for table, rows in self._tables.items():
            for row in rows:
                self._by_stay.setdefault(row["stay_id"], {key: [] for key in self.contract})[table].append(row)
                self._row_times[(table, row["row_id"])] = _row_clocks(table, row)
        self._stay_ids = sorted({row["stay_id"] for row in self._tables["admissions"]})
        self._bounds, self._revelation_times = {}, {}
        for stay in self._stay_ids:
            source = self._by_stay[stay]
            times = set()
            for table, rows in source.items():
                for row in rows:
                    eligible = max(self._row_times[(table, row["row_id"])])
                    times.add(eligible)
                    # These are scheduler boundaries only, never future-event labels.
                    for key, kind in SPECIFIC[table].items():
                        # .get: a stored older contract (v2, v3) lacks the later fields.
                        if kind == "timestamp" and row.get(key) is not None:
                            times.add(max(eligible, parse_time(row[key])))
            starts = [max(self._row_times[("admissions", row["row_id"])]) for row in source["admissions"] if row["status"] not in INVALID_STATUSES]
            ordered = sorted(times)
            self._revelation_times[stay] = ordered
            self._bounds[stay] = {"earliest": iso_time(ordered[0]), "start": iso_time(min(starts)) if starts else None, "latest": iso_time(ordered[-1]), "review": max((row["available_time"] for rows in source.values() for row in rows), key=parse_time)}

    def _stay_store(self, stay_id):
        # Return a stable local object. Another request may replace the one-stay
        # cache, but cannot switch the source beneath a request already using it.
        with self._cache_lock:
            if self._stay_cache[0] != stay_id:
                store = ChartStore(self._tables.stay_tables(stay_id), self.demo,
                                   self._dictionary, contract_version=self.contract_version)
                self._stay_cache = (stay_id, store)
            return self._stay_cache[1]

    def snapshot_tables(self):
        """Detached dictionaries or an immutable disk index. Never a chart API."""
        if self._indexed:
            return self._tables
        return deepcopy(self._tables)

    def snapshot_dictionary(self) -> dict:
        return deepcopy(self._dictionary)

    def stay_bounds(self, stay_id: str) -> dict:
        """Scheduler metadata; do not render latest as knowledge at replay time."""
        if stay_id not in self._bounds:
            raise LookupError("Unknown stay.")
        return dict(self._bounds[stay_id])

    def default_cutoff(self, stay_id: str | None = None) -> str:
        # Ordinary review uses the selected stay; fixed/replay modes supply a clock.
        if stay_id is None:
            if not self._stay_ids:
                return "1970-01-01T00:00:00Z"
            stay_id = self._stay_ids[0]
        return self.stay_bounds(stay_id)["review"]

    def next_available(self, stay_id: str, after: Any, ceiling: Any) -> str | None:
        if self._indexed:
            return self._stay_store(stay_id).next_available(stay_id, after, ceiling)
        if stay_id not in self._revelation_times:
            raise LookupError("Unknown stay.")
        times = self._revelation_times[stay_id]
        index = bisect_right(times, parse_time(after))
        return iso_time(times[index]) if index < len(times) and times[index] <= parse_time(ceiling) else None

    def _safe_row(self, table: str, original: dict, as_of: datetime, visible_ids: set) -> dict:
        # Explicit outbound allowlist even though the immutable import was validated.
        row = {key: original[key] for key in self.contract[table]}
        if row["supersedes_row_id"] not in visible_ids:
            row["supersedes_row_id"] = None
        if table == "orders":
            cancelled = row["cancelled_time"]
            if cancelled is not None and parse_time(cancelled) > as_of and row["status"] == "cancelled":
                # Supplied source convention, not invented lifecycle history.
                row["status"] = "final"
            # specimen_id exists at order creation; it is not proof of collection.
        if table == "patients":
            date = row["premorbid_creatinine_date"]
            value = row["premorbid_creatinine_umol_l"]
            if date is None or value is None or parse_time(date) > as_of:
                row["premorbid_creatinine_date"] = None
                row["premorbid_creatinine_umol_l"] = None
        if table == "medication_administrations" and row["end_time"] is not None and parse_time(row["end_time"]) > as_of:
            # Even a dose without a rate can be cut by a later stop (record/view.py).
            row["dose"] = None
        if table == "prescriptions" and (row["stop_time"] is None or parse_time(row["stop_time"]) > as_of):
            row["stop_reason"] = None
        for key, kind in SPECIFIC[table].items():
            if table == "prescriptions" and key in ("start_time", "planned_end_time"):
                continue  # Known intentions are not future actual events.
            if kind == "timestamp" and row.get(key) is not None and parse_time(row[key]) > as_of:
                row[key] = None
        return row

    def _filtered(self, stay_id: str, cutoff: Any, names=None) -> tuple[dict, dict]:
        if self._indexed:
            return self._stay_store(stay_id)._filtered(stay_id, cutoff, names)
        as_of = parse_time(cutoff)
        current, history = {}, {}
        source = self._by_stay.get(stay_id, {key: [] for key in CONTRACT})
        for table, rows in source.items():
            if names is not None and table not in names:
                continue
            eligible = [row for row in rows if max(self._row_times[(table, row["row_id"])]) <= as_of]
            visible_ids = {row["row_id"] for row in eligible}
            by_id = {row["row_id"]: row for row in rows}
            superseded = set()
            # Traverse explicit ancestry before any display-window filtering. An
            # intermediate row can be outside that window (or event-ineligible).
            for row in eligible:
                target = row["supersedes_row_id"]
                while target is not None:
                    previous = by_id[target]
                    if self._row_times[(table, target)][1] <= as_of and target in visible_ids:
                        superseded.add(target)
                    target = previous["supersedes_row_id"]
            visible = [self._safe_row(table, row, as_of, visible_ids) for row in eligible]
            visible.sort(key=lambda row: (*self._row_times[(table, row["row_id"])][:2], row["row_id"]))
            current[table] = [row for row in visible if row["row_id"] not in superseded]
            chain_ids = superseded | {row["row_id"] for row in eligible if row["supersedes_row_id"] is not None}
            history[table] = [{**row, "superseded": row["row_id"] in superseded} for row in visible
                              if table == "notes" or row["row_id"] in chain_ids or row["status"] in INVALID_STATUSES
                              or (table == "conditions" and row["clinical_status"] == "resolved")]
        return current, history

    @staticmethod
    def _prescription_links(tables, history):
        # Never disclose a target absent from this DTO, including a future,
        # cross-stay, invalid or window-filtered prescription. Corrections remain
        # source history; explicit links to their visible versions are retained.
        targets = {(r["stay_id"], r["row_id"]) for r in
                   tables.get("prescriptions", []) + history.get("prescriptions", [])
                   if r["status"] not in INVALID_STATUSES}
        for collection in (tables, history):
            for table, field in (("prescriptions", "replaces_row_id"),
                                 ("medication_administrations", "prescription_id"),
                                 ("prescription_holds", "prescription_id"),
                                 ("dose_omissions", "prescription_id")):
                for row in collection.get(table, []):
                    if field in row and (row["stay_id"], row[field]) not in targets:
                        row[field] = None
        # An omission withheld in a hold names it only while the hold is in this DTO.
        holds = {(r["stay_id"], r["row_id"]) for r in tables.get("prescription_holds", []) + history.get("prescription_holds", [])
                 if r["status"] not in INVALID_STATUSES}
        for collection in (tables, history):
            for row in collection.get("dose_omissions", []):
                if row["hold_id"] is not None and (row["stay_id"], row["hold_id"]) not in holds:
                    row["hold_id"] = None

    def _patient(self, stay_id: str, tables: dict) -> dict | None:
        admissions = [row for row in tables["admissions"] if row["status"] not in INVALID_STATUSES]
        if not admissions:
            return None
        admission = max(admissions, key=lambda row: (parse_time(row["available_time"]), row["row_id"]))
        people = [row for row in tables["patients"] if row["status"] not in INVALID_STATUSES]
        person = max(people, key=lambda row: (parse_time(row["available_time"]), row["row_id"])) if people else {}
        discharges = [row for row in tables.get("discharges", []) if row["status"] not in INVALID_STATUSES]
        discharge = max(discharges, key=lambda row: (parse_time(row["available_time"]), row["row_id"])) if discharges else None
        return {"stay_id": stay_id, "identity": fictional_identity(stay_id), "patient_id": person.get("patient_id"), "age_years": person.get("age_years"), "sex": person.get("sex"), "admit_time": admission["admit_time"], "admit_source": admission["admit_source"],
                "discharge": {key: discharge[key] for key in ("row_id", "event_time", "available_time", "discharge_status")} if discharge else None}

    def patients(self, cutoff: Any = None) -> list[dict]:
        if cutoff is not None:
            parse_time(cutoff)
        result = []
        for stay_id in self._stay_ids:
            selected_cutoff = cutoff if cutoff is not None else self.default_cutoff(stay_id)
            names = {"admissions", "patients", "discharges"}
            if self._indexed:
                raw = {table: list(self._tables.iter_rows(table, stay_id)) if table in names else [] for table in self.contract}
                index = ChartStore(raw, self.demo, contract_version=self.contract_version)
                tables, _ = index._filtered(stay_id, selected_cutoff, names=names)
            else:
                tables, _ = self._filtered(stay_id, selected_cutoff, names=names)
            patient = self._patient(stay_id, tables)
            if patient:
                result.append(patient)
        return result

    @staticmethod
    def _joins(tables: dict) -> tuple[dict, dict]:
        # All inputs are already availability-filtered, corrected and masked.
        orders = [row for row in tables["orders"] if row["status"] not in INVALID_STATUSES]
        specimen, images = {}, {}
        for row in orders:
            if row["order_type"] in ("lab", "gas", "laboratory") and row["specimen_id"]:
                specimen.setdefault((row["stay_id"], row["specimen_id"]), []).append(row)
            if row["order_type"] == "imaging" and row["collect_time"] and row["result_time"]:
                images.setdefault((row["stay_id"], row["collect_time"], row["result_time"]), []).append(row)
        joins = {"labs": {}, "imaging": {}}
        diagnostics = {name: {"matched": 0, "unmatched": 0, "ambiguous": 0} for name in joins}
        for name, table in (("labs", "lab_results"), ("imaging", "imaging_reports")):
            reverse = {}
            for row in tables[table]:
                matches = (specimen.get((row["stay_id"], row["specimen_id"]), []) if name == "labs" else images.get((row["stay_id"], row["event_time"], row["available_time"]), []))
                if len(matches) == 1:
                    order = matches[0]
                    entry = {"order_row_id": order["row_id"]}
                    if name == "labs":
                        entry.update(panel_key=order["order_key"], specimen_id=row["specimen_id"])
                    joins[name][row["row_id"]] = entry
                    reverse.setdefault(order["row_id"], []).append(row["row_id"])
                else:
                    diagnostics[name]["ambiguous" if len(matches) > 1 else "unmatched"] += 1
            # A report-order pair must also be unique in the reverse direction.
            if name == "imaging":
                for linked in reverse.values():
                    if len(linked) > 1:
                        for row_id in linked:
                            del joins[name][row_id]
                            diagnostics[name]["ambiguous"] += 1
            diagnostics[name]["matched"] = len(joins[name])
        return joins, diagnostics

    @staticmethod
    def _lifecycle(history: dict) -> list[dict]:
        changes = []
        for table, rows in history.items():
            for row in rows:
                kind = None
                if table == "orders" and row["status"] == "cancelled":
                    kind = "order_cancelled"
                elif table == "conditions" and row["clinical_status"] == "resolved":
                    kind = "condition_resolved"
                elif row["supersedes_row_id"] is not None:
                    kind = "error_correction" if row["status"] in ("amended", "corrected", "entered_in_error") else "record_replacement"
                if kind:
                    changes.append({"table": table, "row_id": row["row_id"], "previous_row_id": row["supersedes_row_id"], "kind": kind, "at": max((row["available_time"], row["cancelled_time"]), key=parse_time) if table == "orders" and row["cancelled_time"] else row["available_time"], "status": row["status"]})
        return sorted(changes, key=lambda change: (parse_time(change["at"]), change["table"], change["row_id"]))

    def chart(self, stay_id: str, cutoff: Any, mode: str = "review", *, window_start=None, window_end=None) -> dict:
        tables, history = self._filtered(stay_id, cutoff)
        patient = self._patient(stay_id, tables)
        if patient is None:
            raise LookupError("Patient is unavailable at this cutoff.")
        if "allergies" in self.contract:
            # Patient-bar status is as of the cutoff, independent of the display window.
            # These rows have already passed availability, event and supersession checks.
            patient["allergies"] = [row for row in tables["allergies"] if row["status"] not in INVALID_STATUSES]
        joins, diagnostics = self._joins(tables)
        lifecycle = self._lifecycle(history)
        dictionary = dictionary_for_rows(self._dictionary, tables, history)
        if window_start is not None or window_end is not None:
            start = parse_time(window_start) if window_start is not None else None
            end = parse_time(window_end) if window_end is not None else parse_time(cutoff)
            if end > parse_time(cutoff) or (start is not None and start > end):
                raise ContractError("Invalid chart display window.")
            def in_window(row):
                event = parse_time(row["event_time"])
                return (start is None or event >= start) and event <= end
            tables = {table: [row for row in rows if in_window(row)] for table, rows in tables.items()}
            history = {table: [row for row in rows if in_window(row)] for table, rows in history.items()}
            # A windowed DTO cannot contain links to records it did not return.
            joins, diagnostics = self._joins(tables)
            lifecycle = self._lifecycle(history)
        self._prescription_links(tables, history)
        capabilities, limitations = dict(CAPABILITIES), list(LIMITATIONS)
        if "allergies" not in self.contract:
            capabilities["allergies"] = False
        if self.contract_version == "visible-patient-v2":
            capabilities.update(prescriptions=False, medicationOrders=False, administrationOrderLinks=False)
        # A stored snapshot keeps its own contract: before v4 no due times, before v6 no omission records.
        if self.contract_version in ("visible-patient-v2", "visible-patient-v3"):
            capabilities.update(dueTimes=False)
        if "dose_omissions" not in self.contract:
            capabilities.update(doseOmissions=False)
            limitations[1] = OLDER_MEDICATION_LIMITATION
        return {"patient": patient, "cutoff": iso_time(cutoff), "mode": mode, "demo": self.demo,
                "source_label": SOURCE_LABEL, "tables": tables, "history": history,
                "history_scope": {"notes": "all_available_versions", "other_tables": "explicit_correction_chains_and_invalid_or_resolved_rows"},
                "lifecycle": lifecycle, "joins": joins, "join_diagnostics": diagnostics,
                "dictionary": dictionary, "capabilities": capabilities, "limitations": limitations}
