"""Reduce public observations without cutting recent rows or JSON mid-field."""

from __future__ import annotations

import copy
import json


MAX_OBSERVATION_CHARS = 24000  # Episode-server contract, shared by every model.
SERVER_MARK = "\n[OUTPUT TRUNCATED]"
TIME_FIELDS = ("event_time", "available_time", "start_time", "collect_time", "order_time", "period_end")


class ObservationLimitError(ValueError):
    """The retained row and paging contract cannot fit the observation limit."""


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def server_text(observation):
    """The episode server's text for a decoded observation (``render(obs, 24000)``).

    Traces omit the server text when it equals this, and readers rebuild it
    from the kept observation.
    """
    text = compact(observation)
    if len(text) > MAX_OBSERVATION_CHARS:
        text = text[:MAX_OBSERVATION_CHARS] + SERVER_MARK
    return text


def _rows(value, filter_on, path=""):
    """Treat timestamped containers (for example gas samples) as whole rows."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key != "observation_truncation":
                yield from _rows(child, filter_on, path + "/" + key)
    elif isinstance(value, list):
        if value and all(isinstance(r, dict) for r in value) and any(
                any(r.get(k) for k in TIME_FIELDS) for r in value):
            for i, row in enumerate(value):
                when = row.get(filter_on) or next((row[k] for k in TIME_FIELDS if row.get(k)), "")
                yield (str(when), str(row.get("available_time") or ""), path, i, value, row)
        else:
            for i, child in enumerate(value):
                yield from _rows(child, filter_on, path + f"/{i}")


def _strings(value, path=""):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "observation_truncation":
                continue
            if isinstance(child, str) and len(child) > 64:
                yield (len(child), path + "/" + key, value, key)
            else:
                yield from _strings(child, path + "/" + key)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            if isinstance(child, str) and len(child) > 64:
                yield (len(child), path + f"/{i}", value, i)
            else:
                yield from _strings(child, path + f"/{i}")


def _mark_reduced_lists(value):
    if isinstance(value, dict):
        for rows, count, flag in (("rows", "n_rows", "truncated"), ("samples", "n_samples", "truncated"),
                                  ("notes", "n_notes", "truncated"), ("entries", "n_entries", "entries_truncated")):
            if isinstance(value.get(rows), list) and isinstance(value.get(count), int):
                if len(value[rows]) < value[count]:
                    value[flag] = True
        for key, child in value.items():
            if key != "observation_truncation":
                _mark_reduced_lists(child)
    elif isinstance(value, list):
        for child in value:
            _mark_reduced_lists(child)


def _metadata_fields(value, filter_on, row_ids, path=""):
    """Collections outside retained rows that can be shortened as one field.

    Many short values can exceed the allowance even when no long string is
    left. Keep row containers, their contents and the paging window intact.
    """
    if id(value) in row_ids:
        return
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("observation_truncation", "window"):
                continue
            child_path = path + "/" + key
            if isinstance(child, (dict, list)) and id(child) not in row_ids and not any(_rows(child, filter_on)):
                size = len(compact(child))
                if size > 64:
                    yield (size, child_path, value, key)
            else:
                yield from _metadata_fields(child, filter_on, row_ids, child_path)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from _metadata_fields(child, filter_on, row_ids, path + f"/{i}")


def observation_text(observation, server_text, tool_name, arguments):
    """Keep complete recent rows and explain how to retrieve the omitted rows.

    The full server observation is never mutated. Small results retain the
    server's exact text. This path uses only the public response, no task gold.
    """
    limit = MAX_OBSERVATION_CHARS
    if server_text.endswith(SERVER_MARK):
        limit = min(limit, len(server_text) - len(SERVER_MARK))
    original = compact(observation)
    if len(original) <= limit:
        return server_text
    reduced = copy.deepcopy(observation) if isinstance(observation, dict) else {"data": copy.deepcopy(observation)}
    filter_on = arguments.get("filter_on", "event_time")
    paging = (f"Repeat {tool_name} with a narrower start/end window using {filter_on}. "
              "Page backwards by setting end to next_end (inclusive); deduplicate row_id/specimen_id at the boundary. "
              "Keep the original start, item/drug filters and include_history setting; narrow items/drugs and "
              "reduce the tool's documented max_rows/max_samples/max_notes limit if needed.")
    if "window" not in reduced:
        paging = (f"Use the documented selectors for {tool_name}. For a summary without window arguments, "
                  "use the specialised record tools with narrower start/end windows and item/drug filters.")
    marker = {"rows_omitted": 0, "fields_truncated": [], "filter_on": filter_on,
              "next_end": None, "paging": paging}
    reduced["observation_truncation"] = marker
    candidates = sorted(_rows(reduced, filter_on), key=lambda r: r[:4])
    remaining = len(candidates)
    size = len(compact(reduced))
    for _, _, _, _, sequence, row in candidates:
        if size <= limit - 128 or remaining <= 1:
            break
        index = next(i for i, value in enumerate(sequence) if value is row)
        size -= len(compact(row)) + (1 if len(sequence) > 1 else 0)
        del sequence[index]
        marker["rows_omitted"] += 1
        remaining -= 1
    kept = list(_rows(reduced, filter_on))
    marker["next_end"] = min((r[0] for r in kept if r[0]), default=None)
    row_ids = {id(r[-1]) for r in kept}
    _mark_reduced_lists(reduced)
    text = compact(reduced)
    # A single long note or non-row field may exceed the whole allowance. Keep
    # its row identity/times and explicitly mark any shortened string fields.
    while len(text) > limit:
        strings = list(_strings(reduced))
        if not strings:
            metadata = list(_metadata_fields(reduced, filter_on, row_ids))
            if not metadata:
                # An irreducible row/window cannot be represented within the
                # contract. Stop explicitly instead of silently losing rows or
                # returning oversized JSON that appears to be a complete page.
                raise ObservationLimitError("Observation cannot fit without removing retained rows or paging guidance")
            _, path, parent, key = max(metadata, key=lambda field: (field[0], field[1]))
            marker["fields_truncated"].append(path)
            parent[key] = "[FIELD TRUNCATED]"
            text = compact(reduced)
            continue
        _, path, parent, key = max(strings, key=lambda s: (s[0], s[1]))
        if path not in marker["fields_truncated"]:
            marker["fields_truncated"].append(path)
        keep = max(0, len(parent[key]) - (len(text) - limit) - 128)
        parent[key] = parent[key][:keep] + " [FIELD TRUNCATED]"
        text = compact(reduced)
    return text
