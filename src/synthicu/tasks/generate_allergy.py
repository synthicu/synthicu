"""Independent allergy-task sampling, including pharmacist-review boundaries.

The builder keeps the smaller eligible labelled or NKDA group and samples
an equal number from the larger group on its own stream. In each selected stay it draws
one clock after clerking and includes clocks one minute before and after each
in-stay pharmacist review. Confirmation-only
reviews supply controls alongside late-found labels. Both questions use each
eligible clock. All answers come from the view at that clock.
Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import logging
import random

import pandas as pd

from synthicu import schema
from synthicu.record.store import Cohort, StayRecord
from synthicu.record.view import make_view
from synthicu.tasks.allergy_text import FAMILY, KEYS
from synthicu.tasks.common import Question, Solution, ViewAt
from synthicu.tasks.families import solve

MINUTE = pd.Timedelta(minutes=1)
NKDA = "no_known_drug_allergies"


def _window(stay: StayRecord) -> tuple[pd.DataFrame, pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp] | None:
    from synthicu.tasks.generate import stay_end

    rows = stay.tables["allergies"]
    rows = rows[~rows["status"].isin(schema.INVALID_STATUSES) & rows["allergy_key"].isin(schema.ALLERGY_KEYS)]
    clerking = rows[rows["recorder_role"] == "doctor"]["available_time"].dropna()
    if clerking.empty:
        return None
    first = max(stay.admit_time, clerking.min())
    end = stay_end(stay)
    lo = first.floor("min") + MINUTE
    hi = (end - pd.Timedelta(nanoseconds=1)).floor("min")
    if pd.isna(first) or pd.isna(end) or lo > hi:
        return None
    return rows, first, end, lo, hi


def selected_stays(cohort: Cohort, seed: int) -> set[str]:
    """Equal labelled and NKDA groups, bounded by the smaller eligible group.

    Classify the full cohort, even when the caller builds only a stay subset.
    This is a sampling decision, not an answer route: gold still reads only T.
    Labels must have been current and valid at some point within the stay.
    An empty group skips this family with a warning, not the whole task build.
    """
    labelled, nkda = [], []
    for sid in sorted(cohort.stay_ids()):
        stay = cohort.stay(sid)
        window = _window(stay)
        if window is None:
            continue
        rows, _, end, _, _ = window
        # Eligibility starts at clerking; a label recorded earlier in this stay
        # still belongs in the labelled stratum, even if later removed.
        times = {stay.admit_time, *rows.loc[(rows.available_time > stay.admit_time) &
                                          (rows.available_time < end), "available_time"]}
        known_negative = False
        for at in sorted(times):
            keys = set(make_view(stay, at).table("allergies")["allergy_key"]) & set(schema.ALLERGY_KEYS)
            if keys - {NKDA}:
                labelled.append(sid)
                break
            known_negative |= NKDA in keys
        else:
            if known_negative:
                nkda.append(sid)
    if not labelled or not nkda:
        logging.getLogger(__name__).warning(
            "allergy family skipped: labelled and NKDA stays are both required")
        return set()
    rng = random.Random(f"synthicu-tasks-allergy-stays:{seed}")
    if len(nkda) < len(labelled):
        return set(nkda) | set(rng.sample(labelled, len(nkda)))
    return set(labelled) | set(rng.sample(nkda, len(labelled)))


def questions(stay: StayRecord, seed: int, views: ViewAt) -> list[tuple[Question, Solution, str]]:
    """Questions for an already selected stay; clocks retain the original stream."""
    window = _window(stay)
    if window is None:
        return []
    rows, first, end, lo, hi = window
    rng = random.Random(f"synthicu-tasks-allergy:{seed}:{stay.stay_id}")
    rng.random()  # Preserve the draw formerly used by the half-stay selection gate.
    times = {lo + rng.randrange(int((hi - lo) / MINUTE) + 1) * MINUTE}
    reviews = rows.loc[rows["recorder_role"] == "pharmacist", "available_time"].dropna().unique()
    for review in reviews:
        review = pd.Timestamp(review)
        if first < review < end:
            times.update((review - MINUTE, review + MINUTE))
    result = []
    for at in sorted(times):
        if not first < at < end:
            continue
        for key in KEYS:
            question = Question(FAMILY, FAMILY, stay.stay_id, at, key)
            solution = solve(question, views)
            if solution is not None:
                result.append((question, solution, "other"))
    return result
