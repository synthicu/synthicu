"""Cohort storage for visible tables.

Also the cohort manifest: one writer, a reader that checks it. They
sit here, not in the generator, so a command that only touches the visible export does not load
the generator.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from synthicu import LABEL, ChartSetError, schema

MANIFEST_NAME = "manifest.json"
LABEL_KEY = b"label"  # the schema metadata key of every Parquet file of a cohort


def write_parquet(df: pd.DataFrame, path: str | Path) -> None:
    """Write one table of a cohort as `DataFrame.to_parquet(path, index=False)` does (pyarrow, snappy), with the label
    under the key `label` in its schema metadata, so that every output carries the label. The column
    chunks are the bytes that pandas writes; only the metadata in the footer differs."""
    table = pa.Table.from_pandas(df, preserve_index=False)
    table = table.replace_schema_metadata({**(table.schema.metadata or {}), LABEL_KEY: LABEL.encode()})
    pq.write_table(table, path, compression="snappy")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_manifest(root: str | Path, manifest: dict) -> None:
    """Write <root>/manifest.json: sorted keys, two-space indentation.

    The text goes to a new temporary file with a unique name beside the manifest and is then moved
    over it, so a write that fails leaves the old manifest whole and no other file is touched. It is
    the only record of a cohort's configuration."""
    target = Path(root) / MANIFEST_NAME
    text = json.dumps(manifest, indent=2, sort_keys=True, default=str)
    tmp = _exclusive_temporary(target)
    try:
        tmp.write_text(text)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)  # still there only when the write or the move failed


def _exclusive_temporary(target: Path) -> Path:
    """A new empty file beside target, under a name no file had: O_EXCL refuses an existing name, so no file is
    overwritten. The mode follows the umask, as for an ordinary open."""
    while True:
        tmp = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
        try:
            os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        except FileExistsError:
            continue
        return tmp


def read_manifest(root: str | Path) -> dict | None:
    """The manifest of a cohort folder, or None when the folder has none. A manifest that cannot be
    read, or is not a JSON object, raises ValueError naming the file."""
    file = Path(root) / MANIFEST_NAME
    if not file.exists():
        return None
    try:
        manifest = json.loads(file.read_text())
    except (OSError, ValueError) as exc:  # ValueError covers bad JSON and bad encoding
        raise ValueError(f"{file} cannot be read as JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"{file} is not a JSON object")
    return manifest


def manifest_modules(manifest: dict) -> dict:
    """The modules a cohort was made with. A manifest with no `modules` key reads as {}."""
    return dict(manifest.get("modules") or {})


def manifest_versions(manifest: dict) -> dict | None:
    """The version block of a cohort, or None for a manifest with no `versions` key: made before v1."""
    versions = manifest.get("versions")
    return dict(versions) if isinstance(versions, dict) else None


def record_dictionary_hash(cohort_path: str | Path, dictionary_file: str | Path, manifest: dict | None = None) -> bool:
    """Set the sha256 of the cohort's dictionary file in its manifest. Returns whether the
    manifest changed.

    For `synthicu dictionary --cohort`, which rewrites the file without regenerating: the manifest
    then reads as a regenerate would leave it, byte for byte. `manifest` is the result of
    read_manifest when the caller has read it already. A cohort with no manifest, or one whose
    manifest has no sha256 map (written by Cohort.save alone), is left as it is."""
    root = Path(cohort_path)
    manifest = read_manifest(root) if manifest is None else manifest
    if manifest is None:
        return False
    hashes = manifest.get("sha256")
    target = Path(dictionary_file)
    key, digest = str(target.relative_to(root)), sha256_file(target)
    if not isinstance(hashes, dict) or hashes.get(key) == digest:
        return False
    hashes[key] = digest
    write_manifest(root, manifest)
    return True


def table_files(root: str | Path) -> dict[str, Path]:
    """The Parquet file of each visible table of a cohort folder. A folder without one of them stops with its name:
    read as an empty table it would only look like a worse agent."""
    root = Path(root)
    files = {t: root / "visible" / f"{t}.parquet" for t in schema.VISIBLE_TABLES}
    if not (root / "visible").is_dir():
        if (root / files["admissions"].name).is_file():
            raise ChartSetError(f"{root} holds the tables themselves. Use the folder above it, {root.parent}.")
        raise ChartSetError(f"No charts in {root}: it has no visible/ folder.")
    missing = [f"visible/{f.name}" for f in files.values() if not f.is_file()]
    if missing:
        more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
        raise ChartSetError(f"The charts in {root} are not whole. Missing: {', '.join(missing[:5])}{more}. "
                            "Restore the complete set first.")
    return files


def check_same_set(cohort_path: str | Path, items: Iterable, tasks_path: str | Path | None = None) -> None:
    """Stop when questions were not made from these charts.

    Practice sets share stay numbers, question ids and many times, so none of these can tell. Each question names the
    chart rows that its key rests on. Here every one of them must exist and have been available at the time of the
    question, and the stay must exist. A name that is not a row of the question's own stay tells nothing and is passed
    over. Only three columns of each table are read. A stay that is the same in both sets passes, and its score is
    right with either."""
    root, items = Path(cohort_path), list(items)
    needs = {it.task_id: [r for r in it.provenance_row_ids if str(r).startswith(f"{it.stay_id}-")] for it in items}
    wanted = pa.array(sorted({r for rows in needs.values() for r in rows}), pa.string())
    available: dict[str, pd.Timestamp] = {}
    stays: set[str] = set()
    for name, file in table_files(root).items():
        rows = pq.read_table(file, columns=["row_id", "stay_id", "available_time"])
        if name == "admissions":
            stays = set(rows["stay_id"].to_pylist())
        rows = rows.filter(pc.is_in(rows["row_id"].cast(pa.string()), value_set=wanted)).to_pandas()
        available.update(zip(rows["row_id"], pd.to_datetime(rows["available_time"])))
    for it in items:
        asked = pd.Timestamp(it.as_of)
        asked = asked.tz_convert("UTC").tz_localize(None) if asked.tzinfo is not None else asked
        if it.stay_id not in stays or not all(r in available and available[r] <= asked for r in needs[it.task_id]):
            origin = _set_with(items, root, tasks_path)
            if origin is not None:
                raise ChartSetError(f"Questions came from {origin.name}, charts from {root.resolve().name}. Use {origin} for both.")
            raise ChartSetError(f"The questions do not belong to the charts in {root}: {it.task_id} rests on a record "
                                "that they do not hold. Use the questions and the charts of one set.")


def _set_with(items: list, root: Path, tasks_path: str | Path | None) -> Path | None:
    """The set that holds all these questions: the folder of the question file, or one beside the charts."""
    asked = {it.task_id: (it.as_of, it.prompt) for it in items}
    beside = sorted(p for p in root.parent.iterdir() if p.is_dir())
    for folder in ([Path(tasks_path).parent] if tasks_path is not None else []) + beside:
        file = folder / "tasks.jsonl"
        if folder.resolve() == root.resolve() or not (folder / "visible").is_dir() or not file.is_file():
            continue
        try:
            with file.open(encoding="utf-8") as fh:
                there = {d["task_id"]: (d["as_of"], d["prompt"]) for d in map(json.loads, filter(str.strip, fh))}
        except (OSError, ValueError, KeyError, TypeError):  # not a set of ours: it only means no name to give
            continue
        if all(there.get(tid) == q for tid, q in asked.items()):
            return folder
    return None


@dataclass
class StayRecord:
    """Every visible-table row of one stay, including rows not yet available at any given T.

    Never hand a StayRecord to an agent; use synthicu.record.view.make_view.
    """

    stay_id: str
    tables: dict[str, pd.DataFrame]

    @property
    def admit_time(self) -> pd.Timestamp:
        adm = self.tables["admissions"]
        if adm.empty:
            raise ValueError(f"{self.stay_id}: no admission row")
        return pd.Timestamp(adm["admit_time"].iloc[0])

    @property
    def last_available_time(self) -> pd.Timestamp:
        """Latest available_time of any row: the end of the record."""
        times = [df["available_time"].max() for df in self.tables.values() if not df.empty]
        return pd.Timestamp(max(times))


class Cohort:
    """All visible tables of a generated cohort."""

    def __init__(self, tables: dict[str, pd.DataFrame], manifest: dict | None = None):
        self.tables = {
            t: schema.coerce(t, tables[t]) if t in tables else schema.empty(t)
            for t in schema.VISIBLE_TABLES
        }
        self.manifest = dict(manifest or {})
        self.manifest.setdefault("label", LABEL)
        self._groups: dict[str, dict[str, pd.DataFrame]] | None = None

    def stay_ids(self) -> list[str]:
        return sorted(self.tables["admissions"]["stay_id"].dropna().unique().tolist())

    def _build_groups(self) -> None:
        groups: dict[str, dict[str, pd.DataFrame]] = {}
        for t, df in self.tables.items():
            for sid, part in df.groupby("stay_id", sort=False):
                groups.setdefault(str(sid), {})[t] = part.reset_index(drop=True)
        self._groups = groups

    def stay(self, stay_id: str) -> StayRecord:
        if self._groups is None:
            self._build_groups()
        assert self._groups is not None
        if stay_id not in self._groups:
            raise KeyError(f"unknown stay {stay_id!r}")
        parts = self._groups[stay_id]
        return StayRecord(
            stay_id=stay_id,
            tables={t: parts.get(t, schema.empty(t)) for t in schema.VISIBLE_TABLES},
        )

    def save(self, path: str | Path) -> None:
        root = Path(path)
        (root / "visible").mkdir(parents=True, exist_ok=True)
        for t, df in self.tables.items():
            write_parquet(df, root / "visible" / f"{t}.parquet")
        write_manifest(root, self.manifest)

    @classmethod
    def load(cls, path: str | Path, *, whole: bool = True) -> "Cohort":
        """The cohort in a folder. It stops when a table is missing (`table_files`). With whole=False a missing table
        reads as an empty one, for a report that says itself what it lacks."""
        root = Path(path)
        files = table_files(root) if whole else {t: root / "visible" / f"{t}.parquet" for t in schema.VISIBLE_TABLES}
        tables = {t: pd.read_parquet(f) if f.exists() else schema.empty(t) for t, f in files.items()}
        manifest_file = root / MANIFEST_NAME
        manifest = json.loads(manifest_file.read_text()) if manifest_file.exists() else {}
        return cls(tables, manifest)
