"""Durable JSONL attempts and atomic completed-episode records, always redacted."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

from synthicu import LABEL
from synthicu.runner.observations import server_text
from synthicu.runner.retention import ROW_SOURCE_FIELDS
from synthicu.runner.safety import Redactor


# The only events that a run's accounting reads back: spend, rate windows,
# provider failures and the incomplete-usage flag.
ACCOUNTING_EVENTS = frozenset({"request_start", "model_response", "model_error", "episode_error", "error"})


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def fingerprint(value) -> str:
    # --- "surrogatepass" hashes a lone surrogate half (a broken tool-call id) instead of raising.
    # For valid text it gives the same bytes as strict UTF-8, so every existing hash is unchanged.
    return hashlib.sha256(encode(value).encode("utf-8", "surrogatepass")).hexdigest()


# --- Digest fields begin: the runner's own digests are never redacted. Only these exact fields, and only when the
# value is 64 lower-case hex characters, as the runner's own SHA-256 is; any other value is redacted as before. None of
# them can hold text from a model, a tool or the chart.
DIGEST = re.compile(r"[0-9a-f]{64}")
DIGEST_FIELDS = ("run_id", "brief_sha256", "submission_sha256")  # top level of a trace event or a run file
TOOL_MESSAGE_DIGEST = "sha256"  # each entry of a request_start's tool_messages


def _is_digest(value) -> bool:
    return type(value) is str and DIGEST.fullmatch(value) is not None


def clean_keeping_digests(redactor: Redactor, value):
    """redactor.clean(value), then the listed digest fields put back exactly as the runner computed them."""
    safe = redactor.clean(value)
    if not isinstance(value, dict) or not isinstance(safe, dict):
        return safe
    for field in DIGEST_FIELDS:
        if field in value and field in safe and _is_digest(value[field]):
            safe[field] = value[field]
    messages, cleaned = value.get("tool_messages"), safe.get("tool_messages")
    if (value.get("event") == "request_start" and isinstance(messages, list) and isinstance(cleaned, list)
            and len(messages) == len(cleaned)):
        for entry, kept in zip(messages, cleaned):
            if (isinstance(entry, dict) and isinstance(kept, dict) and TOOL_MESSAGE_DIGEST in kept
                    and _is_digest(entry.get(TOOL_MESSAGE_DIGEST))):
                kept[TOOL_MESSAGE_DIGEST] = entry[TOOL_MESSAGE_DIGEST]
    return safe
# --- Digest fields end


def output_directory(value: str) -> Path:
    root = (Path.cwd() / "data").resolve()
    out = Path(value).resolve()
    if out == root or not out.is_relative_to(root):
        raise ValueError("run output must be a subdirectory of this project's data directory")
    out.mkdir(parents=True, exist_ok=True)
    return out


@contextmanager
def run_lock(out: Path, *, inode=None):
    """Advisory process lock; it releases on interruption, with no stale lock deletion.

    Yields the open lock file, so a round run can record the inode of the file it holds.
    With inode (as round reconciliation uses it) the lock file must already exist as a regular file
    with that inode: it is opened without creating it or following a symlink, and that same
    open file is locked, so a file swapped in at the path is never the one locked.
    """
    import fcntl

    if inode is None:
        fh = (out / ".lock").open("a")
    else:
        try:
            fh = os.fdopen(os.open(out / ".lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
        except OSError:
            raise ValueError("the run lock file is not the one the run took; if the folder and its lock "
                             "cannot be put back as the run left them, the remedy is a new round id") from None
        info = os.fstat(fh.fileno())
        if type(inode) is not int or not stat.S_ISREG(info.st_mode) or info.st_ino != inode:
            fh.close()
            raise ValueError("the run lock file is not the one the run took; if the folder and its lock "
                             "cannot be put back as the run left them, the remedy is a new round id")
    with fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another runner is using this output directory") from None
        try:
            yield fh
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def write_json(path: Path, value, redactor: Redactor):
    """Write the redacted value to path atomically, through a new temporary file beside it.

    The temporary name is unique and created with O_EXCL, so no existing file is overwritten,
    and only that file is removed if the write fails. Its mode follows the umask."""
    while True:
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            continue
        break
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
            fh.write(encode(clean_keeping_digests(redactor, value)) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


class Trace:
    def __init__(self, out: Path, task_id: str, redactor: Redactor):
        self.redactor = redactor
        stem = fingerprint(task_id)
        self.final = out / f"{stem}.jsonl"
        # Preserve an interrupted attempt rather than replacing it on resume.
        attempt = 1
        while (out / f"{stem}.{attempt}.partial.jsonl").exists():
            attempt += 1
        self.path = out / f"{stem}.{attempt}.partial.jsonl"
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            # Even a restrictive umask must leave a resumable owner-readable file.
            os.fchmod(descriptor, 0o600)
            # --- Broken Unicode: json.dumps leaves a lone surrogate half raw only inside a JSON string, so
            # "backslashreplace" writes it as its JSON escape; the line stays UTF-8 and reads back to the same text.
            # Valid text is written byte for byte as before.
            self.fh = os.fdopen(descriptor, "w", encoding="utf-8", errors="backslashreplace")
        except BaseException:
            os.close(descriptor)
            self.path.unlink(missing_ok=True)
            raise
        self.requests = 0
        self._rows = {}  # public row id -> source metadata already written in this attempt

    def request_id(self):
        self.requests += 1
        return f"{self.path.name}:{self.requests}"

    def write(self, event: str, **fields):
        value = {"event": event, "label": LABEL, **fields}
        safe = clean_keeping_digests(self.redactor, value)
        safe["redacted"] = safe != value
        # Lines keep each object's key order, unlike encode(): an observation keeps
        # the server's order, so expand() can rebuild the server text exactly.
        self.fh.write(json.dumps(self._compact(safe), ensure_ascii=False, allow_nan=False) + "\n")
        self.fh.flush()
        os.fsync(self.fh.fileno())

    def _compact(self, event):
        """Leave out copies that this attempt's trace already holds; expand() rebuilds them.

        It compares redacted values, as written, so a rebuilt copy is exact.
        """
        if event["event"] == "tool_result":
            observation, text = event.get("observation"), event.get("server_observation_text")
            if observation is not None and isinstance(text, str) and text == server_text(observation):
                del event["server_observation_text"]
            message = event.get("agent_message")
            if (isinstance(message, dict) and isinstance(message.get("content"), str)
                    and message["content"] == event.get("observation_text")):
                del message["content"]
        elif event["event"] == "tool_evidence" and isinstance(event.get("row_map"), dict):
            for pid, entry in event["row_map"].items():
                if not all(field in entry for field in ROW_SOURCE_FIELDS):
                    continue
                source = {field: entry[field] for field in ROW_SOURCE_FIELDS}
                first = self._rows.setdefault(pid, source)
                if first is not source and first == source:
                    event["row_map"][pid] = {k: v for k, v in entry.items() if k not in ROW_SOURCE_FIELDS}
        return event

    def finish(self, result):
        self.write("episode_end", **result)
        self.fh.close()
        self.path.replace(self.final)

    def close(self):
        self.fh.close()


def jsonl_lines(text: str) -> list[str]:
    """The lines of a JSON-lines file, split on "\n" only.

    str.splitlines() also splits on U+2028, U+2029, U+0085 and other separators, which JSON keeps raw inside a string
    (ensure_ascii=False), so one such character in a reply made a trace unreadable. The empty piece after a final
    newline is dropped; any other blank line is refused, as `completed` refused it before."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if any(not line.strip() for line in lines):
        raise ValueError("a JSON-lines file holds a blank line")
    return lines


def completed(out: Path, task_id: str, run_id: str):
    path = out / (fingerprint(task_id) + ".jsonl")
    if not path.exists():
        return None
    try:
        # Decoded from bytes, so a bare CR is never a line break.
        lines = [json.loads(line) for line in jsonl_lines(path.read_bytes().decode("utf-8"))]
        end = lines[-1]
        if (end["event"] == "episode_end" and end["task_id"] == task_id and end["run_id"] == run_id
                and end["finished"] is True):
            return end
    except (ValueError, KeyError, IndexError, TypeError):
        pass
    raise ValueError("invalid completed episode trace; preserve it and use a new output directory")


def promote_finished(out: Path, task_id: str, run_id: str) -> bool:
    """Finish the rename a stop interrupted. The caller holds the run lock.

    `Trace.finish` writes and syncs the episode's last event, then renames the attempt file to its final name. A stop
    between the two left a finished attempt under its partial name, so a resume asked (and a provider billed) the
    question again. A partial attempt whose last line is this task's finished `episode_end` for this run_id is renamed
    to the final name. Nothing else is changed: an attempt with any other last line stays as it is."""
    stem = fingerprint(task_id)
    final = out / f"{stem}.jsonl"
    if final.exists() or final.is_symlink():
        return False
    found = []
    for path in sorted(out.glob(f"{stem}.*.partial.jsonl")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            end = json.loads(jsonl_lines(path.read_bytes().decode("utf-8"))[-1])
        except (ValueError, IndexError):
            continue
        if (isinstance(end, dict) and end.get("event") == "episode_end" and end.get("task_id") == task_id
                and end.get("run_id") == run_id and end.get("finished") is True):
            found.append(path)
    if len(found) > 1:
        raise ValueError("more than one finished attempt of one episode; preserve them and use a new output directory")
    if not found:
        return False
    found[0].replace(final)
    return True


def read_events(out: Path, *, cut_finals: frozenset = frozenset()):
    """The accounting events of every attempt, plus the partial-tail and truncation flags.

    Each line is still parsed, so a corrupt trace is refused, but only
    ACCOUNTING_EVENTS stay in memory: one line is read at a time.
    A final trace named in `cut_finals` (a killed invocation's, under killed_answers "complete", whose
    last line is cut) has its cut last line set apart as a partial attempt's is; by default none is.
    """
    events, partial_tail, truncated = [], False, False
    for path in sorted(out.glob("*.jsonl")):
        last = None
        with path.open("rb") as fh:
            line = fh.readline()
            while line:
                following = fh.readline()
                try:
                    event = json.loads(line)
                except ValueError:
                    if not following and (".partial." in path.name or path.name in cut_finals):
                        partial_tail = True
                        truncated = True
                    else:
                        raise ValueError("corrupt trace; preserve it and use a new output directory") from None
                else:
                    last = event
                    if isinstance(event, dict) and event.get("event") in ACCOUNTING_EVENTS:
                        events.append(event)
                line = following
        if ".partial." in path.name and (last or {}).get("event") != "episode_error":
            partial_tail = True
    return events, partial_tail, truncated


def expand(events):
    """Rebuild every copy that a version 2 trace leaves out, for one attempt file.

    Returns new events in the version 1 shape: each request's complete tool
    messages, each tool result's server text and message content, and the
    source metadata of every row_map entry. Version 1 events pass unchanged.
    Raises ValueError if a request hash or a row's first entry does not match.
    """
    out, prepared, rows = [], {}, {}
    for original in events:
        event = copy.deepcopy(original)
        kind = event.get("event")
        if kind == "checkpoint_start":
            prepared.clear()  # message indices restart in each fresh checkpoint context
        if kind == "tool_result":
            if "server_observation_text" not in event:
                event["server_observation_text"] = server_text(event["observation"])
            message = event.get("agent_message")
            if isinstance(message, dict) and "content" not in message:
                message["content"] = event["observation_text"]
            if event.get("agent_message_index") is not None:
                prepared[event["agent_message_index"]] = message
        elif kind == "request_start" and isinstance(event.get("tool_messages"), list):
            delivered = []
            for entry in event["tool_messages"]:
                if "message" not in entry:
                    message = prepared.get(entry.get("message_index"))
                    if message is None or fingerprint(message) != entry.get("sha256"):
                        raise ValueError("a request's tool message does not match this trace")
                    entry = {"message_index": entry["message_index"], "message": copy.deepcopy(message)}
                delivered.append(entry)
            event["tool_messages"] = delivered
        elif kind == "tool_evidence" and isinstance(event.get("row_map"), dict):
            for pid, entry in event["row_map"].items():
                if all(field in entry for field in ROW_SOURCE_FIELDS):
                    rows.setdefault(pid, {field: entry[field] for field in ROW_SOURCE_FIELDS})
                elif pid in rows:
                    event["row_map"][pid] = {**rows[pid], **entry}
                else:
                    raise ValueError("a row map entry has no first source entry in this trace")
        out.append(event)
    return out


def charged_cost(events):
    """Successful usage replaces a reservation; uncertain requests keep theirs."""
    requests = {e["request_id"]: e["reserved_cost_usd"] for e in events if e["event"] == "request_start"}
    for event in events:
        if event["event"] in ("model_response", "model_error") and event.get("request_id"):
            actual = event.get("accounted_cost_usd")
            if actual is not None:
                requests[event["request_id"]] = actual
    return None if any(v is None for v in requests.values()) else sum(requests.values())


def storage_report(out: Path, selected):
    """Actual uncompressed UTF-8 bytes, including every preserved episode attempt.

    Run-level files are excluded so the measurement has no self-reference.
    Filenames bind attempts to tasks without reopening large traces again.
    """
    sizes = {path.name: path.stat().st_size for path in out.glob("*.jsonl")}
    episodes = []
    for item in selected:
        stem = fingerprint(item["gt_id"])
        attempts = [{"file": name, "bytes": size, "partial": name != stem + ".jsonl"}
                    for name, size in sorted(sizes.items())
                    if name == stem + ".jsonl" or name.startswith(stem + ".")]
        episodes.append({"task_id": item["gt_id"], "trace_bytes": sum(a["bytes"] for a in attempts),
                         "attempts": attempts})
    return {"unit": "bytes", "encoding": "UTF-8", "compression": "none",
            "scope": "episode traces including partial attempts; excludes run-level JSON and lock",
            "total_trace_bytes": sum(e["trace_bytes"] for e in episodes), "episodes": episodes}
