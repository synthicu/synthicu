"""CSV export of the visible tables.

`export_csv(cohort_path, out)` writes one CSV per visible table, each starting with the line
"# Synthetic data. Clinically unreviewed." so a file copied out of its folder keeps the label
(read with `pandas.read_csv(path, comment="#")`, or skip the first line). Times are ISO 8601 UTC
with a trailing Z; missing values are empty. Oracle tables are never written.

This is the whole visible record, including rows not yet available at any given T: it is for
analysis and checking, not for agents. Agents get the record as of T through the tools or the
as-of FHIR export.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from synthicu import LABEL, schema
from synthicu.record.store import Cohort

HEADER = f"# {LABEL}\n"


def table_csv(df: pd.DataFrame, table: str) -> str:
    """One table as CSV text with the label line first; columns in schema order."""
    out = schema.coerce(table, df).copy()
    for col, dt in schema.dtypes(table).items():
        if dt == schema.TS:
            out[col] = out[col].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return HEADER + out.to_csv(index=False, lineterminator="\n")


def export_csv(cohort_path: Any, out: Any) -> dict:
    """Write <out>/<table>.csv for every visible table and a manifest.json. Returns the manifest."""
    cohort = cohort_path if isinstance(cohort_path, Cohort) else Cohort.load(cohort_path)
    root = Path(out)
    root.mkdir(parents=True, exist_ok=True)
    files = []
    for table in schema.VISIBLE_TABLES:
        df = cohort.tables[table]
        name = f"{table}.csv"
        (root / name).write_text(table_csv(df, table), encoding="utf-8")
        files.append({"table": table, "file": name, "rows": int(len(df))})
    manifest = {
        "label": LABEL,
        "format": "CSV per visible table; first line is the label as a '#' comment; times ISO 8601 UTC",
        "note": "The whole visible record, including rows not yet available at any given time. Not for agents.",
        "files": files,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
