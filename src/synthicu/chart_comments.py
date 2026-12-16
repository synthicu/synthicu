"""Comment patterns that mark a chart, gas or laboratory row as unscored. Part of synthicu. Synthetic data.
Clinically unreviewed.

The answers engine (answers/common.py) and the task code (tasks/common.py) both read these. They live here, outside
the answers engine, so the task, scoring and serving code import nothing from it.
"""

from __future__ import annotations

import re

ARTEFACT_RE = re.compile(r"damp|artefact|artifact|spurious|probe off|erroneous|unreliable", re.IGNORECASE)
HAEMOLYSED_RE = re.compile(r"haemoly|hemoly", re.IGNORECASE)
