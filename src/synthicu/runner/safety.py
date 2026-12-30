"""One redaction boundary for every persisted value, including raw model arguments.

Redactor.describe() is the sole supported inspection API.
Never print internal values, patterns, containers or debugger locals.
Safe text forms prevent accidental disclosure, not deliberate Python access.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import wraps
from urllib.parse import quote

from synthicu.json_depth import exceeds_json_depth


MASK = "[REDACTED]"
ENVIRONMENT_SECRET_MIN_LENGTH = 8  # shorter values taken only from the environment are not masked
SECRET_NAME = re.compile(r"api.?key|_key$|token|secret|password|authorization|credential|salt", re.I)
SECRET_FIELD = re.compile(r"^(?:.*[_-])?(?:api[_-]?key|token|secret|password|authorization|credentials?)$", re.I)
KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
BEARER = re.compile(r"(?i)\bBearer\s+[^\s\"'\\,}]+")
# Also cover credential assignments inside broken JSON and free-text errors. A match
# starts at the key word: any name prefix (my_token) stays as text either way, and a
# prefix group made each long word run cost the square of its length.
SECRET_ASSIGNMENT = re.compile(
    r'''(?i)(["']?(?:api[_-]?key|token|secret|password|authorization|credentials?)["']?\s*[:=]\s*)'''
    r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,}\]]+)''')


# The episode server's tokens (secrets.token_urlsafe) and their base64 form use only these.
TOKEN_CHARACTERS = "A-Za-z0-9_+/=-"
TOKEN_FORM = re.compile(f"[{TOKEN_CHARACTERS}]+")


_FAILURES = {
    "operation": "redactor operation failed; secret details withheld",
    "ledger_missing": "redaction state is missing; use a new output directory",
    "ledger_invalid": "redaction state is invalid; use a new output directory",
    "ledger_identity": "redaction state belongs to a different run; use a new output directory",
    "ledger_version": "redaction state version is unsupported; use a new output directory",
    "ledger_directory": "redaction state directory must be a real directory; use a new output directory",
    "ledger_file": "redaction state file must be a regular file without a symlink; use a new output directory",
    "ledger_read": "redaction state could not be read; use a new output directory",
    "ledger_write": "redaction state could not be saved; use a new output directory",
    "ledger_unavailable": "redaction state is unavailable after a failure; use a new output directory",
    "ledger_mask": "resumed redaction could not be applied; redaction stopped",
}


class _RedactionError(ValueError):
    """Only an allowlisted code crosses a secret-operation boundary."""

    def __init__(self, code):
        self.code = code if type(code) is str and code in _FAILURES else "operation"
        super().__init__(_FAILURES[self.code])


class RedactorFormatError(ValueError):
    """Stop the run while retaining redaction for its final writes."""

    reason = "redactor_format"

    def __init__(self):
        super().__init__("invalid redactor format specification; run stopped")


def _secret_operation(function=None, *, failure="operation"):
    if function is None:
        return lambda wrapped: _secret_operation(wrapped, failure=failure)

    @wraps(function)
    def guarded(*args, **kwargs):
        code = failure
        format_fault = False
        try:
            return function(*args, **kwargs)
        except Exception as error:
            format_fault = type(error) is RedactorFormatError
            if type(error) is _RedactionError:
                candidate = getattr(error, "code", None)
                if type(candidate) is str and candidate in _FAILURES:
                    code = candidate
                del candidate
            if not format_fault and args and isinstance(args[0], Redactor):
                args[0]._failed = True
        # Raise outside the handler: even __context__ must not retain an error
        # whose arguments or regex attributes hold the original secret. Do not
        # add our own copy of inputs to traceback tools which capture locals.
        del args, kwargs
        if format_fault:
            raise RedactorFormatError()
        raise _RedactionError(code)
    return guarded


class _NoExport:
    __slots__ = ()

    def __reduce__(self):
        raise TypeError("secret holders cannot be copied or serialised")

    def __reduce_ex__(self, protocol):
        return self.__reduce__()

    def __getstate__(self):
        return self.__reduce__()

    def __copy__(self):
        return self.__reduce__()

    def __deepcopy__(self, memo):
        return self.__reduce__()

    def __str__(self):
        return self.__repr__()

    @_secret_operation
    def __format__(self, spec):
        try:
            return format(str(self), spec)
        except Exception:
            pass
        del spec
        raise RedactorFormatError()


class _SecretHolder(_NoExport):
    """No inspectable raw storage attribute.

    A closure keeps ordinary member inspection safe as well as vars/JSON. Its
    contents remain accessible to deliberate Python code, like a compiled
    pattern's private storage. Only named internal methods read the contents.
    """

    __slots__ = ("_read",)

    def __init__(self, values):
        self._read = lambda: values

    def __len__(self):
        return len(self._read())

    def __contains__(self, value):
        return value in self._read()

    def __iter__(self):
        raise TypeError("secret holders cannot be iterated")


class _SecretSet(_SecretHolder):
    __slots__ = ()

    def __init__(self, values=()):
        super().__init__(set(values))

    def __repr__(self):
        return f"SecretSet(count={len(self)})"

    def add(self, value):
        self._read().add(value)

    def update(self, values):
        self._read().update(values)

    def union(self, values):
        return _SecretSet(self._read().union(values))

    def isdisjoint(self, values):
        return self._read().isdisjoint(values)

    def difference_update(self, values):
        self._read().difference_update(values)

    def iter_values(self):
        return iter(self._read())


class _SecretCounts(_SecretHolder):
    __slots__ = ()

    def __init__(self):
        super().__init__(Counter())

    def __repr__(self):
        return f"SecretCounts(count={len(self)})"

    def update(self, values):
        self._read().update(values)

    def release(self, key):
        counts = self._read()
        if counts[key] > 1:
            counts[key] -= 1
            return False
        counts.pop(key, None)
        return True

    def keys(self):
        return self._read().keys()

    def references(self):
        return sum(self._read().values())


class _SecretGroups(_SecretHolder):
    __slots__ = ()

    def __init__(self):
        super().__init__({})

    def __repr__(self):
        return f"SecretGroups(lengths={len(self)}, count={self.count()})"

    def count(self):
        return sum(map(len, self._read().values()))

    def keys(self):
        return self._read().keys()

    def items(self):
        return self._read().items()

    def get(self, key):
        return self._read()[key]

    def put(self, key, values):
        self._read()[key] = _SecretSet(values)

    def add(self, key, value):
        self._read().setdefault(key, _SecretSet()).add(value)


class _SecretPattern(_NoExport):
    __slots__ = ("_compiled", "length")

    def __init__(self, compiled):
        self._compiled = compiled
        self.length = len(compiled.pattern)

    def __repr__(self):
        return f"SecretPattern(length={self.length})"

    def sub(self, replacement, value):
        return self._compiled.sub(replacement, value)

    def span(self, value, position):
        """Start and end of the leftmost match at or after position, or None. Positions only, no match object."""
        found = self._compiled.search(value, position)
        return None if found is None else found.span()


@_secret_operation
def forms(value: str) -> set[str]:
    """Compute raw forms for internal use, never for inspection or retained storage."""
    if type(value) is not str:
        raise TypeError("secret must be text")
    return {value, json.dumps(value)[1:-1], quote(value, safe=""),
            base64.b64encode(value.encode()).decode()}


@_secret_operation
def longest_first(values, compiler=None) -> _SecretPattern | None:
    """One pattern for all values that matches the longest value at each position.

    It is built as a trie, so a match costs about the same however many values
    there are. A plain alternation tries every value at every position.
    compiler defaults to _compile_uncached; either compiler calls re.compile.
    """
    compiler = _compile_uncached if compiler is None else compiler
    values = values if isinstance(values, _SecretSet) else _SecretSet(values)
    root: dict = {}
    for value in values.iter_values():
        if type(value) is not str:
            raise TypeError("secret must be text")
        node = root
        for char in value:
            node = node.setdefault(char, {})
        node[""] = {}  # a value ends here

    def branch(node):
        parts = []
        for char in sorted(key for key in node if key):
            run, child = char, node[char]
            while "" not in child and len(child) == 1:  # one path: one literal
                (char, child), = child.items()
                run += char
            parts.append(re.escape(run) + branch(child))
        if not parts:
            return ""
        body = parts[0] if len(parts) == 1 else "(?:" + "|".join(parts) + ")"
        return f"(?:{body})?" if "" in node else body  # greedy: a longer value first

    if not root:
        return None
    try:
        return _SecretPattern(compiler(branch(root)))
    except (RecursionError, re.error):  # very deep nesting: the same matches, more slowly
        pass
    return _SecretPattern(compiler("|".join(map(re.escape, sorted(values.iter_values(),
                                                                  key=lambda v: (-len(v), v))))))


def _compile_uncached(text: str) -> re.Pattern:
    """re.compile, then empty the re module's cache, so only the Redactor keeps the compiled pattern.

    For the run-wide tier. Each copy can be megabytes, and the re cache kept up to
    512 of them, so an arm's memory grew without limit. The pattern and its matches
    are unchanged; other callers only recompile.
    """
    compiled = re.compile(text)
    re.purge()
    return compiled


def _compile_cached(text: str) -> re.Pattern:
    """re.compile, for the small episode tier.

    That tier holds the open episodes' forms and the released forms that are not token-shaped, a few
    kilobytes. The re cache keeps at most 512 copies, so its memory stays bounded without a purge, and the
    other callers of re keep their cached patterns at every hold and release.
    """
    return re.compile(text)


class Redactor(_NoExport):
    """Masks registered secrets, then key, bearer and credential-assignment patterns.

    Run-wide secrets (credential environment values, the provider key, the
    scorer token and the id key) are added for the whole run. An episode token
    is held from its reset until its episode's last write, then released.
    Two compiled patterns mask the run-wide and held secrets, longest first, so a
    write's cost does not grow with their number. The run-wide tier holds the
    added forms and is rebuilt only when they change; the episode tier holds the
    held forms and the released forms that are not token-shaped, and is rebuilt
    at each hold and release, so neither costs as much as the run-wide forms
    do. Together they mask exactly as one pattern over both: the leftmost
    match, the longest at that start. A released token is still masked wherever
    it appears: long runs of token characters are checked against a set of
    released forms, at a cost that does not grow with the set.
    """

    @_secret_operation
    def __init__(self):
        self._fixed = _SecretSet()  # run-wide forms: add() and add_number()
        self._moved = _SecretSet()  # released forms that are not token-shaped; never in _fixed
        self._numbers = _SecretSet()  # numeric secrets, held like the others
        self._held = _SecretCounts()
        self._released = _SecretGroups()
        self._pattern: _SecretPattern | None = None  # run-wide tier: _fixed
        self._episode: _SecretPattern | None = None  # episode tier: _held and _moved
        self._runs: _SecretPattern | None = None
        self._lengths: list[int] = []
        self._stale = False  # the episode tier and released runs need a rebuild
        self._fixed_stale = False  # the run-wide tier needs a rebuild too
        self._failed = False
        self._ledger = None
        # --- A secret-named environment value shorter than ENVIRONMENT_SECRET_MIN_LENGTH is not a
        # secret here; masking it changed answers, row ids and the runner's own hashes. A value added on purpose
        # (add, add_number, hold, credential) is masked at any length.
        for name, value in os.environ.items():
            if SECRET_NAME.search(name) and len(value) >= ENVIRONMENT_SECRET_MIN_LENGTH:
                self.add(value)

    def __repr__(self):
        counts = self.describe()
        return f"Redactor(fixed={counts['fixed']}, held={counts['held']}, released={counts['released']})"

    def describe(self) -> dict[str, int]:
        """The sole supported inspection API. No secret, digest, salt or pattern."""
        return {"fixed": len(self._fixed) + len(self._moved), "held": len(self._held),
                "released": self._released.count(),
                "held_references": self._held.references(),
                "pattern_length": sum(tier.length for tier in (self._pattern, self._episode) if tier is not None),
                "released_lengths": len(self._released), "stale": int(self._stale), "failed": int(self._failed),
                "persisted_forms": self._ledger.count() if self._ledger is not None else 0}

    @_secret_operation
    def resume_state(self, out, run_id: str, *, resume: bool):
        """Attach the private hash ledger under the caller's run lock."""
        from synthicu.runner.redaction_state import TokenLedger
        self._ledger = TokenLedger(out, run_id, resume=resume)

    @_secret_operation
    def add(self, value: str) -> None:
        """A run-wide secret."""
        values = forms(value)
        if value:
            self._fixed.update(values)
            self._moved.difference_update(values)
            self._fixed_stale = True
            self._stale = True

    def add_number(self, value: int) -> None:
        """Register an exact integer representation of secret bytes.

        Numeric JSON values need the same boundary as strings. Unregistered
        numbers, including ordinary counts and costs, retain their type.
        """
        # Not a secret operation itself: a non-integer raises TypeError;
        # the value is stored in a secret holder and through add(), which is one.
        if type(value) is not int:
            raise TypeError("numeric secret must be an integer")
        self._numbers.add(value)
        self.add(str(value))

    @_secret_operation
    def hold(self, value: str) -> None:
        """An episode secret, in the episode tier until release()."""
        values = forms(value)
        if value:
            # Durable before the reset response reaches any episode/model/write.
            # Includes in-flight tokens: a crash need not reach release().
            if self._ledger is not None:
                self._ledger.remember(values)
            self._held.update(values)
            self._stale = True

    @_secret_operation
    def release(self, value: str) -> None:
        """Take a held secret out of the episode tier's held forms; it stays masked.

        A token-shaped form moves to the released set. Any other form stays in
        the episode tier for the rest of the run, so the run-wide tier is not
        rebuilt.
        """
        values = forms(value)
        if not value:
            return
        for form in values:
            if not self._held.release(form):
                continue
            if form in self._fixed:
                continue
            if TOKEN_FORM.fullmatch(form):
                self._released.add(len(form), form)
            else:
                self._moved.add(form)
        self._stale = True

    @_secret_operation
    def _refresh(self):
        if self._fixed_stale:
            self._pattern = longest_first(self._fixed, _compile_uncached)
            self._fixed_stale = False
        self._episode = longest_first(self._moved.union(self._held.keys()), _compile_cached)
        self._lengths = sorted(self._released.keys(), reverse=True)
        self._runs = (_SecretPattern(re.compile(f"[{TOKEN_CHARACTERS}]{{{self._lengths[-1]},}}"))
                      if self._lengths else None)
        self._stale = False

    @_secret_operation
    def _mask_tiers(self, value):
        """Mask with both tiers as one pattern over their union would.

        From the current position the earliest match start across the tiers
        wins; at equal starts the longer match wins (equal spans are the same
        mask); the scan resumes at the match end. Each tier's own match is
        already the longest at its leftmost start, so this is the single
        pattern's leftmost-longest result. An error fails the Redactor.
        """
        fixed, episode = self._pattern, self._episode
        if episode is None or fixed is None:
            tier = fixed if episode is None else episode
            return value if tier is None else tier.sub(MASK, value)
        pieces, done = [], 0
        a, b = fixed.span(value, 0), episode.span(value, 0)
        while a is not None or b is not None:
            if b is None or a is not None and (a[0] < b[0] or a[0] == b[0] and a[1] >= b[1]):
                start, end = a
            else:
                start, end = b
            pieces += [value[done:start], MASK]
            done = resume = end
            if a is not None and a[0] < resume:  # a match that starts inside the mask is not the next one
                a = fixed.span(value, resume)
            if b is not None and b[0] < resume:
                b = episode.span(value, resume)
        return "".join(pieces) + value[done:]

    def _mask_released(self, match):
        run = match.group()
        if all(self._released.get(n).isdisjoint(run[i:i + n] for i in range(len(run) - n + 1))
               for n in self._lengths):
            return run
        pieces, start, i = [], 0, 0
        while i < len(run):
            n = next((n for n in self._lengths if run[i:i + n] in self._released.get(n)), 0)
            if n:  # the longest released form at the leftmost position, as the pattern does
                pieces += [run[start:i], MASK]
                i = start = i + n
            else:
                i += 1
        return "".join(pieces) + run[start:]

    def text(self, value: str) -> str:
        if self._failed:
            raise ValueError("redactor operation failed; secret details withheld")
        if self._ledger is not None:
            value = self._ledger.mask(value)
        if self._stale:
            self._refresh()
        value = self._mask_tiers(value)
        if self._runs is not None:
            value = self._runs.sub(self._mask_released, value)
        value = KEY_PATTERN.sub(MASK, value)
        value = BEARER.sub("Bearer " + MASK, value)
        return SECRET_ASSIGNMENT.sub(lambda m: m[1] + '"' + MASK + '"', value)

    def _clean_string(self, value: str) -> str:
        cleaned = self.text(value)
        # JSON arguments remain byte-for-byte intact unless redaction is needed.
        if exceeds_json_depth(cleaned):
            return cleaned
        try:
            parsed = json.loads(cleaned)
        except (ValueError, RecursionError):
            return cleaned
        if isinstance(parsed, (dict, list)):
            safe = self._clean_container(parsed)
            if safe != parsed:
                return json.dumps(safe, ensure_ascii=False)
        return cleaned

    def _clean_container(self, root):
        out = {} if isinstance(root, dict) else []
        stack = [(root, out)]
        while stack:
            src, dst = stack.pop()
            if isinstance(src, dict):
                for k, v in src.items():
                    key_text = str(k)
                    clean_key = self.text(key_text)
                    if SECRET_FIELD.fullmatch(key_text):
                        dst[clean_key] = MASK
                    elif isinstance(v, dict):
                        child = {}
                        dst[clean_key] = child
                        stack.append((v, child))
                    elif isinstance(v, (list, tuple)):
                        child = []
                        dst[clean_key] = child
                        stack.append((v, child))
                    elif type(v) is int and v in self._numbers:
                        dst[clean_key] = MASK
                    elif isinstance(v, str):
                        dst[clean_key] = self._clean_string(v)
                    else:
                        dst[clean_key] = v
            else:
                for v in src:
                    if isinstance(v, dict):
                        child = {}
                        dst.append(child)
                        stack.append((v, child))
                    elif isinstance(v, (list, tuple)):
                        child = []
                        dst.append(child)
                        stack.append((v, child))
                    elif type(v) is int and v in self._numbers:
                        dst.append(MASK)
                    elif isinstance(v, str):
                        dst.append(self._clean_string(v))
                    else:
                        dst.append(v)
        return out

    def clean(self, value):
        if type(value) is int and value in self._numbers:
            return MASK
        if isinstance(value, str):
            return self._clean_string(value)
        if isinstance(value, (dict, list, tuple)):
            return self._clean_container(value)
        return value


def credential(name: str, redactor: Redactor) -> str:
    try:
        value = os.environ.get(name, "") if type(name) is str else ""
    except Exception:
        value = ""
    if not value:
        # Do not echo an arbitrary user-supplied environment name in an error.
        raise ValueError("required credential environment variable is empty; set SYNTHICU_SCORER_TOKEN to any "
                         "word and put a model's key in the variable that --api-key-env names")
    if len(value) >= ENVIRONMENT_SECRET_MIN_LENGTH:  # a short word also stands in charts and questions
        redactor.add(value)
    return value


# The provider's own wait hint on a 429 or throttling refusal, for every route
# alike. Header text is never retained.

def _hint_seconds(value, scale=1.0):
    try:
        seconds = float(value) * scale
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) else None


def rate_hint(headers, *, now=None):
    """Seconds to wait, from Retry-After (seconds or HTTP date) or retry-after-ms.

    The longer of the two when both are valid. 0.0 means no usable hint, and the
    caller's own backoff applies. Not capped here: the runner caps a hint at
    RATE_HINT_CAP_SECONDS. Header text is never retained.
    """
    found = []
    value = headers.get("retry-after") if headers is not None else None
    if value is not None:
        seconds = _hint_seconds(value)
        if seconds is None and isinstance(value, str):
            try:
                when = parsedate_to_datetime(value)
            except (TypeError, ValueError, IndexError, OverflowError):
                when = None
            if when is not None and when.tzinfo is not None:
                seconds = (when - (now or datetime.now(timezone.utc))).total_seconds()
        if seconds is not None:
            found.append(seconds)
    value = headers.get("retry-after-ms") if headers is not None else None
    if value is not None:
        seconds = _hint_seconds(value, 0.001)
        if seconds is not None:
            found.append(seconds)
    return max(0.0, max(found)) if found else 0.0
