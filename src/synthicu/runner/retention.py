"""Private round evidence. Nothing in this module is added to an agent response."""

from __future__ import annotations

import copy
import json
from collections import OrderedDict, defaultdict

import pandas as pd

from synthicu.tools.common import is_na, public_id, text


# Version 2 keeps each copy once in a trace; trace.expand rebuilds the version 1 shape.
EVIDENCE_VERSION = 2
ROW_FIELDS = frozenset({"row_id", "order_id", "prescription_id", "hold_id",
                        "replaces_row_id", "supersedes_row_id", "superseded_by"})
# Source metadata of a row_map entry. A trace keeps it the first time an attempt
# serves the row; later entries for the row keep only their paths.
ROW_SOURCE_FIELDS = ("table", "internal_row_id", "event_time", "available_time", "status", "supersedes_row_id")


def references(value, fields=ROW_FIELDS):
    """Public identifier occurrences, addressed by JSON pointer, not by text search."""
    found = defaultdict(list)

    def visit(node, path):
        if isinstance(node, dict):
            for key, child in node.items():
                pointer = path + "/" + key.replace("~", "~0").replace("/", "~1")
                if key in fields and isinstance(child, str) and child:
                    found[child].append(pointer)
                else:
                    visit(child, pointer)
        elif isinstance(node, list):
            for index, child in enumerate(node):
                visit(child, path + f"/{index}")

    visit(value, "")
    return dict(found)


def source_time(value):
    """Preserve source precision; the public tools may display only seconds."""
    if is_na(value):
        return None
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is not None:
        timestamp = timestamp.tz_convert("UTC").tz_localize(None)
    return timestamp.isoformat() + "Z"


def effective_window(as_of, name, observation, *, refused=False):
    """Record the executed window, never infer a successful read from rejected args.

    ``refused`` means the server received the call and answered HTTP 4xx.
    """
    if observation is None:
        return {"as_of": as_of, "kind": "rejected" if refused else "not_executed", "window": None}
    # The rolling server accepts a checkpoint with malformed items and scores the
    # rest. That acknowledgement is a submission, not a rejected call.
    accepted_checkpoint = name == "submit_checkpoint" and observation.get("status") == "submitted"
    if observation.get("error") or (observation.get("malformed") and not accepted_checkpoint):
        return {"as_of": as_of, "kind": "rejected", "window": None}
    if isinstance(observation.get("window"), dict):
        return {"as_of": as_of, "kind": "window", "window": copy.deepcopy(observation["window"])}
    if name in ("submit_answer", "submit_checkpoint"):
        return {"as_of": as_of, "kind": "no_record_read", "window": None}
    # Summary, pending orders and catalogue queries use the complete view at T.
    return {"as_of": as_of, "kind": "as_of_view", "window": {"start": None, "end": as_of}}


class PrivateRowMap:
    """Resolve only observed identifiers against the managed synthetic source.

    The index includes source metadata, not the masked view. It lives only in
    the harness. The server and adapters never receive this object or its output.
    """

    def __init__(self, cohort, id_key):
        self._cohort, self._id_key = cohort, id_key
        self._cache = OrderedDict()

    def _index(self, stay_id):
        if stay_id in self._cache:
            self._cache.move_to_end(stay_id)
            return self._cache[stay_id]
        rows, specimens = {}, {}
        fields = ["row_id", "event_time", "available_time", "status", "supersedes_row_id"]
        for table, frame in self._cohort.stay(stay_id).tables.items():
            for rid, event, available, status, supersedes in frame[fields].itertuples(index=False, name=None):
                pid = public_id(stay_id, table, rid, key=self._id_key)
                if pid is None or pid in rows:
                    raise ValueError("missing or ambiguous source row identity")
                rows[pid] = {"table": table, "internal_row_id": str(rid),
                             "event_time": source_time(event), "available_time": source_time(available),
                             "status": text(status), "supersedes_row_id": text(supersedes)}
            if "specimen_id" in frame:
                for raw in frame["specimen_id"].dropna().unique():
                    pid = public_id(stay_id, "specimen", raw, key=self._id_key)
                    if pid is not None:
                        if pid in specimens and specimens[pid] != str(raw):
                            raise ValueError("ambiguous source specimen identity")
                        specimens[pid] = str(raw)
        self._cache[stay_id] = (rows, specimens)
        while len(self._cache) > 8:
            self._cache.popitem(last=False)
        return rows, specimens

    def capture(self, ep, observation, agent_content):
        stay_id = ep["task_inputs"]["stay_id"]
        raw_refs = references(observation)
        raw_specimens = references(observation, {"specimen_id"})
        try:
            delivered = json.loads(agent_content) if agent_content is not None else None
        except ValueError:
            delivered = None
        agent_refs = references(delivered)
        agent_specimens = references(delivered, {"specimen_id"})
        rows, specimens = self._index(stay_id) if raw_refs or raw_specimens else ({}, {})
        missing = sorted((raw_refs.keys() | agent_refs.keys()) - rows.keys())
        missing_specimens = sorted((raw_specimens.keys() | agent_specimens.keys()) - specimens.keys())
        return {
            "mapping_status": "incomplete" if missing or missing_specimens else "complete",
            "stay_id": stay_id,
            "row_map": {pid: {**rows[pid], "raw_paths": raw_refs.get(pid, []),
                               "agent_paths": agent_refs.get(pid, [])}
                        for pid in sorted(raw_refs.keys() | agent_refs.keys()) if pid in rows},
            # A specimen is a grouping identifier, not one source row.
            "specimen_map": {pid: {"internal_specimen_id": specimens[pid],
                                    "raw_paths": raw_specimens.get(pid, []),
                                    "agent_paths": agent_specimens.get(pid, [])}
                             for pid in sorted(raw_specimens.keys() | agent_specimens.keys()) if pid in specimens},
            "unmapped_row_ids": missing, "unmapped_specimen_ids": missing_specimens,
        }
