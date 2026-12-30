"""One cap on how deep JSON may nest, for the server, the runner and the scorer. It loads no other part of the package, so a
command that only reads files does not load the scorer. Synthetic data. Clinician-designed."""

from __future__ import annotations

import json
import re
from typing import Any

MAX_JSON_DEPTH = 8000  # explicit cap above 5,000-level test inputs and below CPython 3.12's C recursion limit
# A string token is possessive and its closing quote optional, so it never fails and never backtracks: an
# unclosed string or a lone trailing backslash costs linear time, not quadratic (possessive needs Python 3.11).
_JSON_STRUCT_RE = re.compile(r'"(?:[^"\\]++|\\[\s\S])*+"?|[\[\]{}]')
_JSON_STRUCT_BYTES_RE = re.compile(rb'"(?:[^"\\]++|\\[\s\S])*+"?|[\[\]{}]')


def exceeds_json_depth(raw: Any, max_depth: int = MAX_JSON_DEPTH) -> bool:
    """True when JSON text or a parsed container nests arrays or objects deeper than `max_depth` levels.

    Scans structural brackets outside JSON strings (or walks containers on an explicit stack) without recursion so
    every Python version enforces the same cap."""
    if isinstance(raw, (dict, list, tuple)):
        if max_depth < 1:
            return True
        stack: list[tuple[Any, int]] = [(raw, 1)]
        while stack:
            node, depth = stack.pop()
            children = node.values() if isinstance(node, dict) else node
            for child in children:
                if isinstance(child, (dict, list, tuple)):
                    if depth >= max_depth:
                        return True
                    stack.append((child, depth + 1))
        return False
    if not isinstance(raw, (str, bytes)):
        return False  # a scalar (None, a number, a bool) nests nothing; red-team arguments can be any of these
    if isinstance(raw, bytes):
        if len(raw) <= max_depth:
            return False
        enc = json.detect_encoding(raw)
        if enc == "utf-8":
            depth = 0
            for m in _JSON_STRUCT_BYTES_RE.finditer(raw):
                tok = m.group(0)
                if tok in (b"[", b"{"):
                    depth += 1
                    if depth > max_depth:
                        return True
                elif tok in (b"]", b"}") and depth > 0:
                    depth -= 1
            return False
        try:
            raw = raw.decode(enc)
        except UnicodeDecodeError:
            return False
    if len(raw) <= max_depth:
        return False
    depth = 0
    for m in _JSON_STRUCT_RE.finditer(raw):
        tok = m.group(0)
        if tok == "[" or tok == "{":
            depth += 1
            if depth > max_depth:
                return True
        elif (tok == "]" or tok == "}") and depth > 0:
            depth -= 1
    return False
