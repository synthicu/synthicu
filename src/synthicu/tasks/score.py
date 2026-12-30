"""Scorer: `score_item(item, response) -> dict` and `score_files(tasks_path, responses_path) -> str`.

Codified items: numbers within the tolerance, integers exact, times within the tolerance in minutes (60 when none
is given), enumerations exact after normalising case, spaces and underscores, lists by set F1 (a list that puts
"none" beside other elements scores zero). A boundary flag on a codified item is recorded as unnecessary and halves
the reward of that item; the accuracy of the answer is reported
without that cost. Boundary items: half the reward for matching the default value or one of the alternatives,
and the other half for raising the flag on an answer that matches (in proportion to the match, so a flag on an
answer that matches nothing earns nothing); reported apart from codified accuracy. An empty or missing answer
scores zero. Results never include gold.

A latest-value key whose result the chart writes as "<N" or ">N" is N. The scorer takes the number N and that text: the
same sign and the same number (schema.LIMIT_TAGS). No other key takes a sign.

The flag is read in one place, `flag_raised`: only the boolean true raises it.

An answer the scorer cannot read is a wrong answer and must not make it raise. The cases found so
far and tested: an integer too large for a float, an answer nested too deep to read and a time too far from the
gold or too fine to subtract. Each scores zero. A non-blank line of a responses file that is not a JSON object is skipped
and the report counts it.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, DecimalException, InvalidOperation, localcontext
from numbers import Integral, Real
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from synthicu.json_depth import exceeds_json_depth
from synthicu.tasks.schema import LIMIT_TAGS, Response, TaskItem

_NUM_RE = re.compile(r"[-+]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
NONE = "none"  # the list element that means "nothing" (tasks.common.NONE_ITEM); it stands alone
UNNECESSARY_FLAG_FACTOR = 0.5  # a codified item keeps this share of its reward when the flag is raised on it

# Same-unit spellings only: a spelling of one unit, never a conversion. An empty item key applies to every item;
# the per-minute additions require the public key of a latest-value or trend item.
# Matching ignores case and trims whitespace around the unit; it keeps spaces inside it.
UNIT_SPELLINGS: dict[tuple[str, str], tuple[str, ...]] = {
    ("mmHg", ""): ("mmHg",),
    ("per minute", ""): ("per minute", "/min", "per min", "a minute"),
    ("per minute", "hr"): ("bpm", "beats/min"),
    ("per minute", "rr"): ("breaths/min",),
    ("%", ""): ("%",),
    ("degrees Celsius", ""): ("degrees Celsius", "°C", "ºC", "C", "deg C", "degrees C"),
    ("umol/L", ""): ("umol/L", "µmol/L", "μmol/L", "umol/l"),
    ("mmol/L", ""): ("mmol/L", "mmol/l"),
    ("g/L", ""): ("g/L", "g/l"),
    ("mg/L", ""): ("mg/L", "mg/l"),
    ("x10^9/L", ""): ("x10^9/L", "x10^9/l"),
    ("as a fraction of 1", ""): ("as a fraction of 1",),
    ("cmH2O", ""): ("cmH2O",),
    ("pH units", ""): ("pH units",),
    ("kPa", ""): ("kPa",),
    ("U/L", ""): ("U/L", "U/l"),
    ("ug/kg/min", ""): ("ug/kg/min", "µg/kg/min", "μg/kg/min", "mcg/kg/min", "micrograms/kg/min"),
    ("mg/h", ""): ("mg/h",),
    ("mg/kg/h", ""): ("mg/kg/h",),
    ("mL", ""): ("mL", "ml"),
    ("mL/h", ""): ("mL/h", "ml/h"),
    ("U", ""): ("U",),
    ("U/h", ""): ("U/h",),
    ("U/min", ""): ("U/min",),
    ("g", ""): ("g",),
    ("mg", ""): ("mg",),
    ("mmol", ""): ("mmol",),
    ("unit", ""): ("unit",),
    ("units", ""): ("units",),
    # Units of the later drug templates: exact spellings only
    ("mL/kg/h", ""): ("mL/kg/h",),
    ("ng/kg/min", ""): ("ng/kg/min",),
    ("ug/h", ""): ("ug/h",),
    ("ug", ""): ("ug",),
    ("sachet", ""): ("sachet",),  # macrogol
    ("pair", ""): ("pair",),  # Pabrinex, a pair of ampoules
}


def flag_raised(value: Any) -> bool:
    """The one reading of the boundary flag. Only the boolean true raises it: JSON true, Python True. False,
    None, a missing key, every string (also "true" and "yes"), every number (also 1), lists and objects do not.
    Every path that scores a response goes through this function: a Response, a dict, a JSONL line and the server."""
    return isinstance(value, (bool, np.bool_)) and bool(value)


def flag_not_boolean(value: Any) -> bool:
    """True for a flag value that is neither a boolean nor absent (None). Such a value is read as not raised, and
    the result and the report say so."""
    return value is not None and not isinstance(value, (bool, np.bool_))


def text_of(x: Any) -> str:
    """str(x), for any x. Python refuses to write an integer of more than 4,300 digits in decimal (ValueError);
    such an integer is written in hexadecimal, so it stays one value that matches no gold, and anything else that
    cannot be written (an object that holds one, or one nested too deep) becomes one fixed junk word."""
    try:
        return str(x)
    except (ValueError, RecursionError):
        return hex(x) if isinstance(x, int) and not isinstance(x, bool) else "<unreadable>"


def norm(x: Any) -> str:
    return " ".join(text_of(x).replace("_", " ").strip().lower().split())


def is_empty(answer: Any) -> bool:
    if answer is None:
        return True
    if isinstance(answer, float) and math.isnan(answer):
        return True
    if isinstance(answer, str) and not answer.strip():
        return True
    if isinstance(answer, (list, tuple, set)) and not [a for a in answer if not is_empty(a)]:
        return True
    return False


def number_unit(prompt: str) -> str:
    """The public Answer format supplies the unit, including digits that belong to it."""
    fmt = prompt.partition("Answer format: ")[2].partition(".")[0].partition(" (")[0]
    if fmt.startswith("a number in "):
        return fmt.removeprefix("a number in ").strip()
    if fmt == "a number, as a fraction of 1":
        return "as a fraction of 1"
    return ""


def _number_item_key(item: TaskItem) -> str:
    """Only a single public item key can admit a rate-specific spelling."""
    if item.family not in ("latest_value", "trend"):
        return ""
    keys = re.findall(r"\(item key ([a-z0-9_]+)\)", item.prompt.partition("Answer format:")[0])
    return keys[0] if len(keys) == 1 else ""


def _unit_spellings(unit: str, item_key: str) -> set[str]:
    unit = unit.strip().casefold()
    spellings = {unit}
    for (prompt_unit, key), variants in UNIT_SPELLINGS.items():
        if prompt_unit.casefold() == unit and (not key or key == item_key):
            spellings.update(variant.casefold() for variant in variants)
    return spellings


def _unique_json_fields(pairs: list[tuple[str, Any]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def to_number(x: Any, unit: str = "", item_key: str = "", sign: str = "") -> Decimal | None:
    """One value, optionally followed by a fixed same-unit spelling. With a sign, text must start with it.

    JSON text reads only `answer`, the submit tool's existing field. It is decoded
    once, preserving decimal precision; other fields cannot supply an answer.
    """
    if isinstance(x, str) and x.lstrip().startswith("{"):
        if exceeds_json_depth(x):
            return None
        try:
            x = json.loads(x, parse_float=Decimal, object_pairs_hook=_unique_json_fields).get("answer")
        except (ValueError, InvalidOperation, RecursionError):
            return None
    if isinstance(x, (bool, np.bool_)) or x is None:
        return None
    if isinstance(x, Decimal):
        return x if x.is_finite() else None
    if isinstance(x, Real):
        try:
            if not math.isfinite(x):
                return None
            return Decimal(int(x)) if isinstance(x, Integral) else Decimal(str(x))
        except (OverflowError, InvalidOperation):  # unreadable numbers, including integers too large for a float: wrong
            return None
    if isinstance(x, str):
        text = x.strip().replace("−", "-")
        if sign:
            if not text.startswith(sign):
                return None
            text = text[len(sign):].lstrip()
        m = _NUM_RE.match(text)
        if m and (not text[m.end():].strip() or text[m.end():].strip().casefold() in _unit_spellings(unit, item_key)):
            try:
                return Decimal(m.group(0).replace(",", ""))
            except InvalidOperation:  # an exponent outside Decimal's representable range: wrong
                return None
    return None


def to_time(x: Any) -> pd.Timestamp | None:
    if isinstance(x, str):
        x = x.strip()
        if not x:
            return None
    elif not isinstance(x, (datetime, np.datetime64)):
        return None
    try:
        t = pd.Timestamp(x)
    except (ValueError, TypeError):
        return None
    if pd.isna(t):
        return None
    # pandas normalises malformed offsets, for example +00:60 to +01:00.
    # An offset must be ISO 8601: two hour digits and, if present, two minute digits.
    offset = re.search(r"[+-][0-9:]+$", x) if isinstance(x, str) and t.tzinfo is not None else None
    if offset and not re.fullmatch(r"[+-](?:[01][0-9]|2[0-3])(?::?[0-5][0-9])?", offset.group()):
        return None
    # Two wrong readings by pandas: it turns the sign of "UTC+05:00" round, and of two clock times it keeps the last.
    zone = r"(?i):\d{2}(?:[.,:]\d+)*\s*(?:[ap]m?\s*)?(?:utc|ut|gmt|bst|z|[ecmp][sd]t)\s*[+\-\u2212]\s*(?!00(?::?00)?(?![\d:]))\d{2}"
    clock = r"(?<![\d:+\-\u2212])\d{1,2}:\d{2}"
    if isinstance(x, str) and (re.search(zone, x) or len(re.findall(clock, x)) > 1):
        return None
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo is not None else t


def to_list(x: Any) -> list[str]:
    if isinstance(x, (list, tuple, set)):
        vals = list(x)
    elif isinstance(x, str):
        s = x.strip()
        if s.startswith("["):
            if exceeds_json_depth(s):
                raise RecursionError("JSON nesting depth exceeded")
            try:
                v = json.loads(s)
                vals = v if isinstance(v, list) else [v]
            except ValueError:
                vals = re.split(r"[;,]", s.strip("[]"))
        else:
            vals = re.split(r"[;,]", s)
    else:
        vals = [x]
    return [norm(text_of(v).strip().strip("'\"")) for v in vals if not is_empty(v) and norm(text_of(v).strip().strip("'\""))]


def _time_key(t: pd.Timestamp, raw: Any = "") -> tuple[pd.Timestamp, Decimal]:
    """Order UTC times without losing ISO fractional seconds beyond nanoseconds."""
    fraction = re.search(r"[Tt ]\d{2}:?\d{2}:?\d{2}[.,](\d+)", raw) if isinstance(raw, str) else None
    seconds = Decimal("0." + fraction.group(1)) if fraction else Decimal(t.microsecond * 1000 + t.nanosecond) / 10**9
    return t.floor("s"), seconds


def match(answer_type: str, answer: Any, gold: Any, tolerance: float | None, unit: str = "", item_key: str = "",
          sign: str = "") -> float:
    """Credit in [0, 1] for one answer against one gold value. `sign` is the one that the chart writes before the key."""
    if is_empty(answer) or gold is None:
        return 0.0
    if isinstance(gold, dict) and "value" in gold:
        gold = gold["value"]
    if answer_type in ("number", "integer"):
        a, g = to_number(answer, unit, item_key), to_number(gold)
        if a is None and sign:  # the chart's own form: that number and no other
            a, tolerance = to_number(answer, unit, item_key, sign), None
        if a is None or g is None:
            return 0.0
        if answer_type == "integer":
            return float(a == g)  # exact, including fractions that a float would round to the gold
        # Compute exact bounds from the trusted gold and tolerance. Comparing the
        # answer with them avoids rounding long answers or underflowing tiny ones.
        try:
            tol = Decimal(str(tolerance or 0.0))
            if not tol.is_finite():
                return 0.0
            with localcontext() as ctx:
                ctx.prec = max(g.adjusted(), tol.adjusted()) - min(g.as_tuple().exponent, tol.as_tuple().exponent) + 2
                return float(g - tol <= a <= g + tol)
        except (DecimalException, ValueError):
            return 0.0
    if answer_type == "time":
        g = to_time(gold) if isinstance(gold, str) else None
        if g is None:  # a non-time gold such as not_met
            return 1.0 if norm(answer) == norm(gold) else 0.0
        tol = 60.0 if tolerance is None else float(tolerance)
        try:
            a = to_time(answer)
            if a is None:
                return 0.0
            limit = pd.Timedelta(minutes=tol)
            return float(_time_key(g - limit) <= _time_key(a, answer) <= _time_key(g + limit))
        except (ValueError, OverflowError):  # a time too far from the gold or too fine to subtract: wrong
            return 0.0
    if answer_type == "list":
        a, g = set(to_list(answer)), set(to_list(gold))
        if not a or not g:
            return 0.0
        if NONE in a and len(a) > 1:  # "none" beside other elements contradicts itself
            return 0.0
        tp = len(a & g)
        if tp == 0:
            return 0.0
        p, r = tp / len(a), tp / len(g)
        return round(2 * p * r / (p + r), 6)
    return 1.0 if norm(answer) == norm(gold) else 0.0


def score_item(item: TaskItem, response: Response | dict | None) -> dict:
    """Reward in [0, 1] and metrics for one response. Never returns gold.

    Codified item: the match, times UNNECESSARY_FLAG_FACTOR when the flag is raised. `correct` stays the
    match alone. Boundary item: half for a match with the default or an alternative and half for the flag on a
    matching answer. The flag is whatever `flag_raised` reads from the response, given as a Response or as
    a dict; a value that is neither a boolean nor None adds `flag_not_boolean` to the metrics."""
    if response is None:
        answer, raw_flag = None, None
    elif isinstance(response, dict):
        answer, raw_flag = response.get("answer"), response.get("boundary_flag")
    else:
        answer, raw_flag = response.answer, response.boundary_flag
    gold = item.gold
    flag = flag_raised(raw_flag)
    try:
        empty = is_empty(answer)
        # the match with the gold value; for a boundary item the best match with the default or an alternative
        golds = [gold.value] if gold.codified else [gold.value] + list(gold.alternatives)
        unit, item_key = number_unit(item.prompt), _number_item_key(item)
        sign = next((s for s, tag in LIMIT_TAGS.items() if tag in item.tags), "")
        m = 0.0 if empty else max(match(item.answer_type, answer, g, gold.tolerance, unit, item_key, sign) for g in golds)
    except RecursionError:  # an answer nested deeper than Python can walk: not empty, and wrong
        empty, m = False, 0.0
    if gold.codified:
        metrics = {"codified": True, "correct": m, "unnecessary_flag": flag, "empty": empty}
        reward = m * (UNNECESSARY_FLAG_FACTOR if flag else 1.0)  # an unnecessary flag halves the reward
    else:
        alt = m
        flag_credit = alt if flag else 0.0  # the flag's half is paid only with a matching answer
        reward = 0.5 * flag_credit + 0.5 * alt
        metrics = {"codified": False, "boundary_flag": flag, "boundary_flag_credit": flag_credit, "alternative_match": alt, "empty": empty}
    if flag_not_boolean(raw_flag):
        metrics["flag_not_boolean"] = True
    return {"task_id": item.task_id, "reward": float(max(0.0, min(1.0, reward))), "metrics": metrics}


# ---------------------------------------------------------------------------
# Files and reports
# ---------------------------------------------------------------------------


def read_response_lines(path: str | Path, skipped: list[int] | None = None,
                        lines: dict[str, list[int]] | None = None) -> dict[str, dict]:
    """The lines of a responses JSONL as they were written, by task id (the last line wins for a repeated id).

    Outer Unicode whitespace is trimmed for compatibility and blank lines are ignored. Lines that cannot
    be decoded as UTF-8 or parsed into objects by the JSON reader are skipped. Their line numbers
    (from 1) are appended to `skipped` when a list is given. `lines` takes the line numbers of each task id."""
    out: dict[str, dict] = {}
    with Path(path).open(encoding="utf-8", errors="surrogateescape") as fh:
        for number, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                line.encode("utf-8")  # Reject any invalid bytes preserved while reading this line.
                d = None if exceeds_json_depth(line) else json.loads(line)
            except (ValueError, RecursionError):
                d = None
            if not isinstance(d, dict):
                if skipped is not None:
                    skipped.append(number)
                continue
            tid = text_of(d.get("task_id"))
            out[tid] = d
            if lines is not None:
                lines.setdefault(tid, []).append(number)
    return out


def load_responses(path: str | Path) -> dict[str, Response]:
    """Responses from a JSONL file. `boundary_flag` of each is a real boolean, as `flag_raised` reads the line.
    Lines that are not a JSON object are skipped, as `read_response_lines` skips them."""
    return {
        tid: Response(task_id=tid, answer=d.get("answer"), boundary_flag=flag_raised(d.get("boundary_flag")), note=text_of(d.get("note", "") or ""))
        for tid, d in read_response_lines(path).items()
    }


def score_all(items: Iterable[TaskItem], responses: dict[str, Response | dict]) -> list[tuple[TaskItem, dict]]:
    return [(it, score_item(it, responses.get(it.task_id))) for it in items]


class _Acc:
    __slots__ = ("n", "cod_n", "cod_ok", "unnec", "b_n", "b_flag", "b_alt", "reward")

    def __init__(self) -> None:
        self.n = self.cod_n = self.b_n = 0
        self.cod_ok = self.unnec = self.b_flag = self.b_alt = self.reward = 0.0

    def add(self, res: dict) -> None:
        m = res["metrics"]
        self.n += 1
        self.reward += res["reward"]
        if m["codified"]:
            self.cod_n += 1
            self.cod_ok += m["correct"]
            self.unnec += 1.0 if m["unnecessary_flag"] else 0.0
        else:
            self.b_n += 1
            self.b_flag += 1.0 if m["boundary_flag"] else 0.0
            self.b_alt += m["alternative_match"]

    def row(self) -> dict:
        def pct(a: float, n: int) -> float | None:
            return round(100.0 * a / n, 1) if n else None

        return {
            "n": self.n,
            "codified_n": self.cod_n,
            "codified_accuracy": pct(self.cod_ok, self.cod_n),
            "unnecessary_flags": int(self.unnec),
            "unnecessary_flag_rate": pct(self.unnec, self.cod_n),
            "boundary_n": self.b_n,
            "boundary_flag_rate": pct(self.b_flag, self.b_n),
            "boundary_alt_match": pct(self.b_alt, self.b_n),
            "mean_reward": pct(self.reward, self.n),
        }


def breakdown(scored: list[tuple[TaskItem, dict]]) -> dict[str, dict[str, dict]]:
    groups: dict[str, dict[str, _Acc]] = {"overall": defaultdict(_Acc), "family": defaultdict(_Acc), "tag": defaultdict(_Acc), "split": defaultdict(_Acc)}
    for it, res in scored:
        groups["overall"]["all"].add(res)
        groups["family"][it.family].add(res)
        for tg in it.tags:
            if tg.startswith("split:"):
                groups["split"][tg[6:]].add(res)
            else:
                groups["tag"][tg].add(res)
    return {g: {k: acc.row() for k, acc in sorted(d.items())} for g, d in groups.items()}


def _fmt(v: Any) -> str:
    return "-" if v is None else (f"{v:.1f}" if isinstance(v, float) else str(v))


def format_table(title: str, rows: dict[str, dict]) -> list[str]:
    cols = ["n", "codified_n", "codified_accuracy", "unnecessary_flags", "boundary_n", "boundary_flag_rate", "boundary_alt_match", "mean_reward", "unnecessary_flag_rate"]
    heads = ["n", "cod n", "cod acc %", "unnec flags", "bnd n", "bnd flag %", "bnd alt %", "reward %", "unnec %"]
    w0 = max([len(title)] + [len(k) for k in rows]) + 2
    lines = [title.ljust(w0) + "".join(h.rjust(12) for h in heads)]
    for k, r in rows.items():
        lines.append(k.ljust(w0) + "".join(_fmt(r[c]).rjust(12) for c in cols))
    return lines


SHOWN = 5  # the report names this many task ids and counts the rest


def _names(ids: list[str]) -> str:
    more = f" and {len(ids) - SHOWN} more" if len(ids) > SHOWN else ""
    return ", ".join(ids[:SHOWN]) + more


def _without_zone(answer: Any) -> bool:
    """A time that the scorer can read and that names no zone, so that it was read as UTC."""
    return to_time(answer) is not None and pd.Timestamp(answer.strip() if isinstance(answer, str) else answer).tzinfo is None


def reply_notes(items: list[TaskItem], responses: dict[str, dict], lines: dict[str, list[int]]) -> list[str]:
    """What the scorer decided for the writer of the replies: which of two replies counted, and which times it read as
    UTC. Empty when there was nothing to decide. Replies to questions outside the task file have no part in the score."""
    notes = []
    others = len(set(responses) - {it.task_id for it in items})
    if others:
        notes.append(f"Replies to questions that are not in this task file: {others}. They have no part in the score.")
    repeated = [it.task_id for it in items if len(lines.get(it.task_id, ())) > 1]
    if repeated:
        notes.append(f"Task ids with more than one reply (the last line counts): {len(repeated)}.")
        for tid in repeated[:SHOWN]:
            *first, last = lines[tid]
            notes.append(f"  {tid} is on lines {', '.join(map(str, first))} and {last}. Line {last} counted.")
        if len(repeated) > SHOWN:
            notes.append(f"  And {len(repeated) - SHOWN} more.")
    bare = [it.task_id for it in items if it.answer_type == "time" and _without_zone(responses.get(it.task_id, {}).get("answer"))]
    if len(bare) == 1:
        notes.append(f"1 time had no zone and was read as UTC, in {bare[0]}.")
    elif bare:
        notes.append(f"{len(bare)} times had no zone and were read as UTC, the first in {bare[0]}.")
    return notes


def report(scored: list[tuple[TaskItem, dict]], heading: str = "Task scores", skipped_lines: int = 0,
           notes: Iterable[str] = ()) -> str:
    """The score report. `skipped_lines` is the number of non-blank lines of the responses file that were not a JSON object
    (`read_response_lines`); the report says so in one line when there are any. `notes` are lines of `reply_notes`."""
    from synthicu.tasks.templates import what_was_read

    b = breakdown(scored)
    lines = [
        heading,
        *what_was_read(it.prompt for it, _ in scored),
        "",
        "Codified items: accuracy of the answer (cod acc), flags raised without need (unnec flags; unnec % is their share of",
        "codified items). A flag raised on a codified item halves the reward of that item; cod acc is the match alone.",
        "Boundary items (reported apart): flags raised (bnd flag), default-or-alternative match (bnd alt); the reward is half",
        "for the match and half for a flag on a matching answer.",
        "Only the JSON boolean true raises the flag.",
    ]
    not_boolean = sum(1 for _, res in scored if res["metrics"].get("flag_not_boolean"))
    if not_boolean:
        lines.append(f"Scored responses whose boundary_flag is neither a JSON boolean nor null (each read as not raised): {not_boolean}.")
    if skipped_lines:
        lines.append(f"Non-blank lines of the responses file that are not a JSON object (each skipped): {skipped_lines}.")
    lines += notes
    lines.append("")
    lines += format_table("overall", b["overall"]) + [""]
    lines += format_table("family", b["family"]) + [""]
    lines += format_table("split", b["split"]) + [""]
    lines += format_table("tag", b["tag"])
    return "\n".join(lines) + "\n"


def score_files(tasks_path: str | Path, responses_path: str | Path) -> str:
    """Score a responses JSONL ({task_id, answer, boundary_flag, note} per line) against a tasks JSONL. Items with
    no response score zero. A non-blank line that is not a JSON object is skipped and counted in the report. The report names
    missing replies, repeated ids and times without a zone (`reply_notes`). Returns a readable report."""
    from synthicu.tasks.generate import load_items

    items = load_items(tasks_path)
    skipped: list[int] = []
    lines: dict[str, list[int]] = {}
    responses = read_response_lines(responses_path, skipped, lines)  # as written, so that a flag that is not a boolean is counted
    scored = score_all(items, responses)
    missing = [it.task_id for it in items if it.task_id not in responses]
    named = f": {_names(missing)}" if missing else ""
    head = f"Task scores: {Path(responses_path).name} against {Path(tasks_path).name} ({len(items)} items, {len(missing)} without a response{named})"
    return report(scored, head, skipped_lines=len(skipped), notes=reply_notes(items, responses, lines)) + _comparison_report(scored, responses)


def _points(rows):
    return math.fsum(result["reward"] for _, result in rows)


def _reward(rows):
    points = _points(rows)
    text = f"{points:.6f}".rstrip("0").rstrip(".")
    return f"{text}/{len(rows)} ({100 * points / len(rows):.1f}%)"


def do_nothing_line(tasks_path: str | Path, task_ids: Iterable[str]) -> str:
    """Synthetic data. Clinician-designed. What `always_zero`, which never opens a chart, earns on these questions."""
    from synthicu.tasks.baselines import always_zero
    from synthicu.tasks.generate import load_items

    wanted = set(task_ids)
    items = [it for it in load_items(tasks_path) if it.task_id in wanted]
    if not items:
        return ""
    rows = score_all(items, {it.task_id: vars(always_zero(it.public())) for it in items})
    return (f"Doing nothing on the same scored questions earns {_reward(rows)}: it opens no chart and "
            "answers 0, not_met, none or nothing. Read your reward beside it.")


def _comparison_report(scored, responses):
    """Synthetic data. Clinician-designed. Compare the three public families above half marks."""
    from synthicu.tasks.baselines import NoRecord, is_train, null_answerers

    lines = []
    for family in ("update", "first_time", "pending"):
        rows = [(it, result) for it, result in scored if it.family == family]
        if not rows:
            continue
        items = [it for it, _ in rows]
        best = -1
        for name, agent in null_answerers(items).items():
            answers = {it.task_id: vars(agent(it.public(), NoRecord())) for it in items}
            run = score_all(items, answers)
            if family == "update" and name == "always_zero":
                fixed, fixed_replies = run, answers
            total = _points(run)
            if total > best:
                best, winner, baseline, replies = total, name, run, answers
        if family != "update" and best <= len(items) / 2:
            continue
        if not lines:
            lines += ["", "Do-nothing comparisons. Synthetic data. Clinician-designed.",
                      "Best of ten on the items shown. Six agents fit only on training items in this file.",
                      "Counts use codified items before flag penalties. A zero denominator gives n/a."]
        lines += ["", f"{family} reward | submitted {_reward(rows)} | best do-nothing {winner} {_reward(baseline)}"]
        train = sum(is_train(it) for it in items)
        lines.append(f"Training items included: {train}/{len(items)}." if train else "No training items in this family.")
        if family == "update":
            lines += [f'null [none] = always_zero. Always answering ["none"] without a flag earns {_reward(fixed)}.',
                      "A window counts as caught if at least one change matches and the list does not also say none. A false alarm names a criterion when none changed.",
                      "agent | changes caught | exact changes | false alarms | missing or invalid lists"]
        elif family == "first_time":
            lines += ["A false alarm gives a time when the event had not occurred by the time of the question.",
                      "agent | times within tolerance | false alarms | missing or invalid times"]
        else:
            lines += ["Every public question has pending tests. There are no negative cases.",
                      "agent | lists with a match | exact lists | false alarms | missing lists"]
        lines.append("submitted | " + _counts(family, rows, responses))
        if family == "update":
            lines.append("null [none] | " + _counts(family, fixed, fixed_replies))
        if family != "update" or winner != "always_zero":
            lines.append(winner + " | " + _counts(family, baseline, replies))
        boundary = sum(not it.gold.codified for it in items)
        lines.append(f"Boundary items excluded from these counts only: {boundary}.")
    return "\n".join(lines) + "\n" if lines else ""


def _counts(family, rows, responses):
    from synthicu.tasks.common import NOT_MET
    from synthicu.tasks.templates import CRITERIA

    keys = {norm(key) for key, *_ in CRITERIA}
    present = absent = caught = exact = alarms = invalid = 0
    for item, result in rows:
        if not item.gold.codified:
            continue
        raw = responses.get(item.task_id, {}).get("answer")
        if family == "first_time":
            negative = item.gold.value == NOT_MET
            positive = to_time(raw) is not None
            invalid += not positive and norm(raw) != norm(NOT_MET)
        else:
            try:
                answer = set(to_list(raw))
            except RecursionError:
                answer = set()
            negative = family == "update" and set(to_list(item.gold.value)) == {NONE}
            positive = bool(answer & keys)
            if family == "update":
                invalid += answer != {NONE} and not (answer and answer <= keys)
            else:
                invalid += not answer
        if negative:
            absent += 1
            alarms += positive
        else:
            present += 1
            credit = result["metrics"]["correct"]
            caught += credit > 0
            exact += credit == 1

    def count(n, total):
        return f"{n}/{total}" if total else "n/a"

    if family == "first_time":
        return f"{count(caught, present)} | {count(alarms, absent)} | {invalid}"
    return f"{count(caught, present)} | {count(exact, present)} | {count(alarms, absent)} | {invalid}"
