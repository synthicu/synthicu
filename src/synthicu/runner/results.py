"""Closed public result projections and separate harness-private scoring output."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

from synthicu import LABEL
from synthicu.runner.trace import encode


RESULTS_SCHEMA_VERSION = 1

# Every entry comes from public task identity, execution or resource accounting.
# Rewards, scorer metrics and rolling checkpoint diagnostics are gold-derived.
# New result fields stay private until this contract explicitly admits them.
PUBLIC_ROW_FIELDS = (
    "task_id", "family", "run_id", "finished", "status", "submitted", "scored",
    "retryable", "evidence_complete", "tool_calls", "input_tokens", "output_tokens",
    "cost_estimate_usd", "latency_seconds", "active_seconds", "limiter_wait_seconds",
    "rerun_after", "malformed_first_try", "checkpoints_restored",
    "checkpoint_accounting_incomplete", "checkpoint_reruns", "stop_reason",
)
# The rolling step/state protocol already exposes these execution reasons.
# Keep future or unrecognised scorer text private, even under this field name.
PUBLIC_STOP_REASONS = ("discharge", "window", "checkpoint_limit", "abandoned")
PUBLIC_FAMILY_FIELDS = (
    "n", "scored_n", "unscored_n", "unfinished", "stopped", "not_run", "failures",
    "malformed_first_try", "tool_calls", "input_tokens", "output_tokens",
    "cost_estimate_usd", "latency_seconds",
)
PUBLIC_USAGE_FIELDS = (
    "input_tokens", "output_tokens", "cost_estimate_usd", "usage_estimated",
    "usage_may_be_incomplete", "charged_or_reserved_usd",
)
# Per-stay checkpoint counts of the stop rules: score-derived, so private, kept beside the reward.
SCORING_FIELDS = ("reward", "metrics", "checkpoints",
                  "scheduled_checkpoints", "finished_checkpoints", "skipped_checkpoints", "unscored_checkpoints")


def select(value, fields):
    return {field: value[field] for field in fields if field in value}


def public_row(result):
    row = select(result, PUBLIC_ROW_FIELDS)
    if row.get("stop_reason") not in PUBLIC_STOP_REASONS:
        row.pop("stop_reason", None)
    return row


def public_summary(report):
    # Even a family aggregate can reveal an item's gold when it has one member.
    # Keep all scoring aggregates in the private summary and scoring file.
    return {
        "label": LABEL, "run_id": report["run_id"], "stop": report["stop"],
        "family": {family: select(row, PUBLIC_FAMILY_FIELDS) for family, row in report["family"].items()},
        "all_attempts": select(report["all_attempts"], PUBLIC_USAGE_FIELDS),
    }


def private_directory(out):
    """Validate the private directory and restore owner-only access on resume."""
    private = out / "private"
    if private.is_symlink():
        raise ValueError("private results directory must be a real directory")
    private.mkdir(mode=0o700, exist_ok=True)
    if not private.is_dir():
        raise ValueError("private results directory must be a real directory")
    private.chmod(0o700)
    for path in private.iterdir():
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("private run files must be regular files")
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
    return private


def write_private_scoring(out, results, report, redactor):
    """Atomically replace the 0600 scoring file inside the run's 0700 directory.

    The JSONL traces remain the resume authority. This file can be rebuilt from
    completed traces without another provider call, just like results.json.
    """
    payload = {
        "label": LABEL, "private": True, "results_schema_version": RESULTS_SCHEMA_VERSION,
        "run_id": report["run_id"], "summary": report,
        "results": [select(row, PUBLIC_ROW_FIELDS + SCORING_FIELDS) for row in results],
    }
    write_private_json(out, "scoring.json", payload, redactor)


def write_private_json(out, filename, payload, redactor):
    """Write a private run-level file without a permissive temporary file."""
    if filename not in {"scoring.json", "summary.json"}:
        raise ValueError("unsupported private run file")
    private = private_directory(out)
    encoded = encode(redactor.clean(payload)) + "\n"
    descriptor, name = tempfile.mkstemp(prefix=f".{filename}-", suffix=".tmp", dir=private)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        temporary.replace(private / filename)
    finally:
        temporary.unlink(missing_ok=True)
