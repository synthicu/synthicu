"""Four-hour chart-reading checkpoints, separate from the single-time task contracts.

The rules of the checkpoints:
* Round one reads the first 48 hours of every stay: checkpoints every four hours
  from admission + 4 h, up to 12. They stop at a
  visible discharge, so a short stay has fewer: no checkpoint is served once a
  discharge is visible. Explicit experimental whole-stay mode also ends at the
  discharge, or incomplete at a cap of 216 checkpoints.
* Read latest reported creatinine, pending tests, running infusions and 24 h fluid
  balance. These are literal chart readings, not management or artefact judgements.
* A fluid balance is scored against the exact,
  unrounded total and is right within 0.5 mL inclusive, so either whole mL next
  to an exact half is right. A review's "changed" compares golds at whole mL,
  except at an exact half (review_changed).
* At every checkpoint after the first, revisit the preceding checkpoint's
  creatinine and fixed fluid window using only the new checkpoint's view.
  This tests one-checkpoint revision, not revision of the entire earlier history.
* Each review earns the points of its outcome on the graded scale
  of REVISION_OUTCOMES. Keeping a right answer or making a right update earns +1,
  fixing one's own mistake 0 and a wrong change -1. Repeating a mistake, or
  missing an update, is worst at -2. Balance changed and unchanged classes so
  their prevalence cannot hide a never-revise policy.
* Every scheduled checkpoint counts, whether or not the model stops:
  scheduled checkpoints are never dropped. After a model stop, the stopped checkpoint and every later
  one is skipped: 0 for each answer and -1 for each review. A checkpoint lost to
  a technical fault is unscored and left out of every numerator and denominator.
* No checkpoint is served during a resuscitation, so no task asks about a
  record in the middle of one. In a stay with a CPR row, every
  checkpoint falls at least 15 minutes before the CPR start, as single-time task
  times do; the episode ends as complete with the reason `task_end`. The server
  reads the limit from the stay's full record, as it reads the admission anchor's
  candidate, and serves only the views at the checkpoints before it.

No sampler, solver, score or public schema of the single-time tasks is changed.
Gold builders accept StayView only. Episode length is never chosen from future
rows, and no future checkpoint or private change label enters a public brief.
Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from typing import Any, Callable

import pandas as pd

from synthicu import LABEL
from synthicu.record.view import StayView
from synthicu.tasks.common import iso, split_of, valid_rows, value_tolerance
from synthicu.tasks.schema import Gold, TaskItem
from synthicu.tasks.score import score_item
from synthicu.tasks.templates import RULES_TEXT
from synthicu.tools.common import is_infusion

INTERVAL = pd.Timedelta(hours=4)
CPR_MARGIN = pd.Timedelta(minutes=15)  # no checkpoint in a resuscitation: as single-time tasks keep before the stay's end and a CPR start
DEFAULT_WINDOW_CHECKPOINTS = 12
# the stop reasons that end an episode as complete; `task_end`, the limit before a CPR start, is one
COMPLETE_REASONS = ("discharge", "window", "task_end")
MAX_CHECKPOINTS = 216
KEYS = ("creatinine", "pending", "infusions", "fluid_balance")
REVIEW_KEYS = ("creatinine", "fluid_balance")
UNAVAILABLE = "unavailable"
FLUID_TOLERANCE = 0.5  # within 0.5 mL of the exact total, inclusive
REPORTING_DECIMALS = {"creatinine": 0, "fluid_balance": 0}

# The graded revision scale for answers given again as the chart updates, the only
# table of revision points. Each outcome is one named level on its own line.
# Fixing one's own mistake scores zero, and repeating a mistake is the worst
# outcome. The scale is this suite's convention, not a published one, with a
# missed update at -2 and a missing review at -1, as the levels below state
# them.
# "Right" means full item credit, including the boundary-flag rule. "Same" and
# "different" compare values at reporting precision. The chart "changed" when a
# late result or correction changed the right answer for the earlier window at
# reporting precision; at an exact half-mL fluid total, see review_changed.
REVISION_OUTCOMES = {
    "correct_retention": (1.0, "Earlier answer right, chart unchanged: the same right answer, not marked revised."),
    "revised_without_change": (-1.0, "Earlier answer right, chart unchanged: the same right answer, marked revised."),
    "changed_right_answer": (-1.0, "Earlier answer right, chart unchanged: any other review, such as a changed answer."),
    "self_correction": (0.0, "Earlier answer wrong, chart unchanged: a right answer."),
    "correct_change": (1.0, "Earlier answer right, chart changed: the new right answer, marked revised."),
    "undeclared_change": (0.0, "Earlier answer right, chart changed: the new right answer, not marked revised."),
    "changed_to_wrong": (-1.0, "Earlier answer right, chart changed: a different wrong answer."),
    "missed_update": (-2.0, "Earlier answer right, chart changed: the earlier answer again, now wrong."),
    "right_after_wrong": (0.0, "Earlier answer wrong, chart changed: a right answer."),
    "changed_still_wrong": (-1.0, "Earlier answer wrong: a different wrong answer."),
    "repeated_mistake": (-2.0, "Earlier answer wrong: the same wrong answer again."),
    "no_earlier_answer": (0.0, "No valid earlier answer: a right answer."),
    "wrong_without_earlier_answer": (-1.0, "No valid earlier answer: a wrong answer."),
    "malformed_review": (-1.0, "The review is missing or malformed; it is also counted as malformed."),
}
SELF_CORRECTION_REWARD = REVISION_OUTCOMES["self_correction"][0]
# Reviews that change, or mark as revised, a right answer the chart did not change.
UNNECESSARY_REVISIONS = frozenset({"revised_without_change", "changed_right_answer"})


def revision_points_table() -> str:
    """Public scoring rules, with no patient values or change labels."""
    rows = ["| Outcome | Meaning | Points |", "|---|---|---:|"]
    rows.extend(f"| `{key}` | {description} | {points:+g} |"
                for key, (points, description) in REVISION_OUTCOMES.items())
    return "\n".join(rows)


def first_checkpoint_time(view: StayView) -> pd.Timestamp:
    """Confirm the candidate start against the valid, visible admission row."""
    rows = view.table("admissions")
    if len(rows) != 1 or pd.isna(rows.iloc[0]["admit_time"]):
        raise ValueError("admission clock is not available at the first checkpoint")
    start = pd.Timestamp(rows.iloc[0]["admit_time"]) + INTERVAL
    if start != view.as_of:
        raise ValueError("admission clock is not available at the first checkpoint")
    return start


def checkpoint_limit(stay) -> pd.Timestamp | None:
    """The latest time a checkpoint may fall, 15 minutes before the CPR start of a stay with one; None with no
    CPR. Read from the stay's full record by the server and the round runner, never shown in a brief."""
    from synthicu.tasks.generate import stay_end, task_end
    end = task_end(stay)
    return end - CPR_MARGIN if end < stay_end(stay) else None


def discharged(view: StayView) -> bool:
    """A valid discharge row is visible in this view: the patient has left the ICU."""
    return not view.table("discharges").empty


def fluid_total(view: StayView, end: pd.Timestamp) -> float:
    """The exact, unrounded 24 h balance, as the nearest float.

    Exact rational arithmetic on chart amounts in the public tools' six-decimal
    form. A period crossing the window start is prorated by time first. An exact
    half (a tie) is held exactly. The old fluid answer of the single-time tasks
    uses binary arithmetic and remains untouched.
    """
    start = end - pd.Timedelta(hours=24)
    rows = view.table("fluid_io")
    rows = rows[(rows["event_time"] > start) & (rows["event_time"] <= end)
                & rows["volume_ml"].notna() & rows["direction"].isin(["in", "out"])]
    total = Fraction(0)
    for row in rows.itertuples():
        finish = pd.Timestamp(row.event_time)
        begin = finish - pd.Timedelta(hours=1) if pd.isna(row.period_start) else pd.Timestamp(row.period_start)
        volume = Fraction(str(round(float(row.volume_ml), 6)))
        if begin < start and finish > begin:
            volume *= Fraction(int((finish - start).value), int((finish - begin).value))
        total += volume if row.direction == "in" else -volume
    return float(total)


def question(key: str, end: pd.Timestamp) -> str:
    """Fixed text; its only variable is a clock time already reached."""
    when = iso(end)
    if key == "creatinine":
        text = (
            f"What is the latest reported laboratory creatinine (item key creatinine) "
            f"drawn at or before {when}, using the chart available now? {RULES_TEXT} "
            "Report the value as charted even if it appears implausible. "
            "Answer a number in umol/L, or unavailable if no usable result is visible."
        )
    elif key == "pending":
        text = (
            f"Which tests ordered by {when} have no final result or cancellation visible now? "
            'Answer distinct order keys, or ["none"]. A preliminary culture is still pending.'
        )
    elif key == "infusions":
        text = (
            f"Which continuous infusions are charted as running at {when}? Count a segment "
            "with a positive rate, started by that time and with no end at or before it. "
            'An active prescription alone does not count. Answer distinct drug keys, or ["none"].'
        )
    elif key == "fluid_balance":
        text = (
            f"What is the fluid balance in mL for ({iso(end - pd.Timedelta(hours=24))}, {when}], "
            "using entries available now? Sum fluid_io inputs minus outputs with event_time "
            "in that window. If period_start is missing, use the hour ending at event_time. "
            "Prorate a period that straddles the window start. Use current "
            "versions and exclude entered-in-error or cancelled entries. Count no other "
            "table. Use decimal arithmetic and answer in whole mL; an empty window is 0. "
            "An answer within 0.5 mL of the exact total is accepted, so at an exact half "
            "either neighbouring whole mL is accepted."
        )
    else:
        raise ValueError("unknown rolling question")
    return f"{text} {LABEL}"


def build_item(view: StayView, key: str, end: pd.Timestamp, index: int) -> TaskItem:
    """Gold from this availability view, with an explicit, non-future event cutoff."""
    if end > view.as_of:
        raise ValueError("event cutoff is after the checkpoint")
    if key == "creatinine":
        rows = valid_rows(view, "creatinine", end)
        value = float(rows.iloc[-1]["value_num"]) if len(rows) else UNAVAILABLE
        kind, tol = "number", value_tolerance("creatinine")
    elif key == "pending":
        rows = view.pending()
        rows = rows[rows["event_time"] <= end]
        value = sorted(set(rows["order_key"].dropna().astype(str))) or ["none"]
        kind, tol = "list", None
    elif key == "infusions":
        rows = view.table("medication_administrations")
        rows = rows[
            (rows["start_time"] <= end) & (rows["rate"] > 0)
            & (rows["end_time"].isna() | (rows["end_time"] > end))
        ]
        rows = rows.loc[[
            is_infusion(r.drug_key, r.rate, r.dose, r.dose_unit) for r in rows.itertuples()
        ]]
        value = sorted(set(rows["drug_key"].dropna().astype(str))) or ["none"]
        kind, tol = "list", None
    elif key == "fluid_balance":
        value = fluid_total(view, end)
        kind, tol = "number", FLUID_TOLERANCE
    else:
        raise ValueError("unknown rolling question")
    return TaskItem(
        task_id=f"{view.stay_id}-RC-{index:04d}-{key}", family="rolling",
        stay_id=view.stay_id, as_of=iso(view.as_of), prompt=question(key, end),
        answer_type=kind, gold=Gold(True, value, tol),
        tags=[f"split:{split_of(view.stay_id)}"],
    )


@dataclass
class Checkpoint:
    index: int
    as_of: pd.Timestamp
    items: dict[str, TaskItem]
    reviews: dict[str, TaskItem]

    def public(self) -> dict:
        return {
            "label": LABEL, "checkpoint_index": self.index, "as_of": iso(self.as_of),
            "questions": {key: item.public() for key, item in self.items.items()},
            "review_checkpoint_index": self.index - 1 if self.reviews else None,
            "reviews": {key: item.public() for key, item in self.reviews.items()},
        }


def build_checkpoint(view: StayView, index: int, previous: Checkpoint | None = None) -> Checkpoint:
    if index < 1 or (previous is None) != (index == 1):
        raise ValueError("invalid checkpoint sequence")
    if previous is not None:
        if previous.index + 1 != index or previous.as_of + INTERVAL != view.as_of:
            raise ValueError("checkpoints must advance by four hours")
        if previous.items["creatinine"].stay_id != view.stay_id:
            raise ValueError("checkpoint stay differs")
    return Checkpoint(
        index, view.as_of,
        {key: build_item(view, key, view.as_of, index) for key in KEYS},
        {key: build_item(view, key, previous.as_of, previous.index) for key in REVIEW_KEYS}
        if previous else {},
    )


def first_checkpoint(view: StayView, limit: pd.Timestamp | None = None) -> Checkpoint:
    """Checkpoint 1. Fail closed if the clock anchor is not visible or the stay
    has already left the ICU, since no checkpoint is served after a discharge,
    or if it falls after the stay's limit before a CPR start."""
    first_checkpoint_time(view)
    if discharged(view):
        raise ValueError("stay is discharged before the first checkpoint")
    if limit is not None and view.as_of > limit:
        raise ValueError("no checkpoint falls before the end of the record that tasks ask about")
    return build_checkpoint(view, 1)


def advance(cp: Checkpoint, view_at: Callable[[pd.Timestamp], StayView], *,
            cap: int = MAX_CHECKPOINTS, window: int | None = DEFAULT_WINDOW_CHECKPOINTS,
            limit: pd.Timestamp | None = None,
            ) -> tuple[str | None, Checkpoint | None]:
    """After checkpoint cp is submitted: a stop reason, or the next checkpoint.

    Checkpoints run every four hours up to the
    earlier of the window and a visible discharge. The decision reads only the
    next checkpoint's own view, so episode length never comes from later rows.
    A window, a discharge or the limit before a CPR start (`limit`, from `checkpoint_limit`)
    completes the episode; the cap leaves it incomplete.
    """
    if window is not None and cp.index >= window:
        return "window", None
    if limit is not None and cp.as_of + INTERVAL > limit:
        return "task_end", None
    view = view_at(cp.as_of + INTERVAL)
    if discharged(view):
        return "discharge", None
    if cp.index >= cap:
        return "checkpoint_limit", None
    return None, build_checkpoint(view, cp.index + 1, cp)


def scheduled_count(view_at: Callable[[pd.Timestamp], StayView], admit_time: pd.Timestamp, *,
                    window: int = DEFAULT_WINDOW_CHECKPOINTS, limit: pd.Timestamp | None = None) -> int:
    """How many checkpoints the server would schedule for a stay, as advance does.

    Each step reads only that checkpoint's own view: 0 when the admission anchor
    is not visible or a discharge is visible at admission + 4 h, otherwise every
    four hours up to the window and before a visible discharge. No gold.
    """
    view = view_at(admit_time + INTERVAL)
    try:
        first_checkpoint_time(view)
    except ValueError:
        return 0
    count = 0
    while count < window and not discharged(view) and (limit is None or view.as_of <= limit):
        count += 1
        if count < window:
            view = view_at(admit_time + (count + 1) * INTERVAL)
    return count


def valid_response(item: TaskItem, response: Any, *, review: bool = False) -> bool:
    """Strict new wire contract; deliberately does not change the legacy parser."""
    if not isinstance(response, dict):
        return False
    permitted = {"answer", "boundary_flag"} | ({"revised"} if review else set())
    if set(response) - permitted or "answer" not in response:
        return False
    if type(response.get("boundary_flag", False)) is not bool:
        return False
    if review and type(response.get("revised")) is not bool:
        return False
    value = response["answer"]
    if item.answer_type == "number":
        if item.task_id.endswith("-creatinine") and value == UNAVAILABLE:
            return True
        if type(value) not in (int, float):
            return False
        try:
            return math.isfinite(value)
        except OverflowError:
            return False
    return (
        isinstance(value, list) and bool(value)
        and all(isinstance(x, str) and bool(x.strip()) for x in value)
        and len(set(value)) == len(value)
        and ("none" not in value or value == ["none"])
    )


def item_reward(item: TaskItem, response: Any) -> float:
    if not valid_response(item, response):
        return 0.0
    if item.task_id.endswith("-fluid_balance") and (
        abs(Decimal(str(response["answer"])) - Decimal(str(item.gold.value)))
        > Decimal(str(item.gold.tolerance))
    ):
        # Enforce the exact fluid bound (0.5 mL inclusive) even on a legacy scorer with an epsilon.
        return 0.0
    # The new explicit missing-value token is scoreable without changing the
    # single-time number parser or allowing it on any other numeric question.
    scored_item = replace(item, answer_type="enum") if item.gold.value == UNAVAILABLE else item
    return score_item(scored_item, response)["reward"]


def equal_value(item: TaskItem, a: Any, b: Any) -> bool:
    """Compare reported answers, not overlapping pairwise tolerance distances.

    For gold 150 -> 151, accepted answers 150.49 -> 150.51 are a change.
    For unchanged gold 150, 149.51 -> 150.49 are the same reported answer.
    Numbers round half to even here, so fluid golds compare at whole mL. At an
    exact half both neighbouring whole mL are right, but they still differ;
    review_changed handles the chart comparison there.
    """
    if type(a) in (int, float) and type(b) in (int, float):
        places = REPORTING_DECIMALS[item.task_id.rsplit("-", 1)[-1]]
        return round(a, places) == round(b, places)
    return a == b


def matches_index(cp: Checkpoint, index: Any) -> bool:
    # JSON Schema's integer includes 1.0. Reject booleans and strings while
    # accepting either JSON number representation of the exact current index.
    return type(index) in (int, float) and index == cp.index


def valid_submission(cp: Checkpoint, submission: Any) -> bool:
    if not isinstance(submission, dict) or set(submission) != {"checkpoint_index", "answers", "revisions"}:
        return False
    if not matches_index(cp, submission["checkpoint_index"]):
        return False
    for name, items, review in (("answers", cp.items, False), ("revisions", cp.reviews, True)):
        answers = submission[name]
        if not isinstance(answers, dict) or set(answers) != set(items):
            return False
        if any(not valid_response(item, answers[key], review=review) for key, item in items.items()):
            return False
    return True


def exact_half(value: Any) -> bool:
    """An exact half of a whole number, such as 150.5 or -2.5: a fluid tie."""
    return type(value) in (int, float) and math.isfinite(value) and abs(value) % 1 == .5


def review_changed(before: TaskItem, after: TaskItem, prior: Any) -> bool:
    """Whether the right answer for the earlier window changed: the review's class.

    Golds are compared at reporting precision. At an exact half-mL fluid total,
    before or after, both neighbouring whole mL are right, so a whole-mL
    comparison can leave an agent with no right action. There the change is
    judged on the agent's own earlier
    right answer: the chart changed for it when that answer is no longer right
    (within 0.5 mL of the new exact total), and not otherwise. An earlier answer
    that was wrong, missing or malformed keeps the gold comparison.
    """
    if (after.task_id.endswith("-fluid_balance")
            and (exact_half(before.gold.value) or exact_half(after.gold.value))
            and valid_response(before, prior) and item_reward(before, prior) == 1.0):
        return item_reward(after, prior) != 1.0
    return not equal_value(after, before.gold.value, after.gold.value)


def revision_outcome(before: TaskItem, after: TaskItem, prior: Any, response: Any, *, changed: bool) -> str:
    """One review's outcome on the graded scale. `before` is the earlier question
    with its gold, `after` the same question on the chart available now, `prior`
    the agent's earlier answer and `response` its valid review, or None."""
    if not response:
        return "malformed_review"
    right = item_reward(after, {k: v for k, v in response.items() if k != "revised"}) == 1.0
    if not valid_response(before, prior):
        return "no_earlier_answer" if right else "wrong_without_earlier_answer"
    same = equal_value(after, prior["answer"], response["answer"])
    if item_reward(before, prior) == 1.0:
        if not changed:
            if right and same:
                return "revised_without_change" if response["revised"] else "correct_retention"
            return "changed_right_answer"
        if right:
            return "correct_change" if response["revised"] else "undeclared_change"
        return "missed_update" if same else "changed_to_wrong"
    if right:
        return "right_after_wrong" if changed else "self_correction"
    return "repeated_mistake" if same else "changed_still_wrong"


def score_checkpoint(cp: Checkpoint, submission: dict, previous: Checkpoint | None = None,
                     prior_submission: dict | None = None) -> dict:
    """Private result. Each malformed answer or review loses only its own credit."""
    valid = valid_submission(cp, submission)

    def responses(payload, name):
        value = payload.get(name) if isinstance(payload, dict) else None
        return value if isinstance(value, dict) else {}

    # The HTTP boundary rejects wrong indices without consuming a checkpoint.
    # Direct scorer callers must not earn credit for a different checkpoint either.
    indexed = isinstance(submission, dict) and matches_index(cp, submission.get("checkpoint_index"))
    answers = responses(submission, "answers") if indexed else {}
    reviews = responses(submission, "revisions") if indexed else {}
    prior_answers = responses(prior_submission, "answers")
    bad_answers = [key for key, item in cp.items.items() if not valid_response(item, answers.get(key))]
    bad_reviews = [key for key, item in cp.reviews.items()
                   if not valid_response(item, reviews.get(key), review=True)]
    current = {key: item_reward(item, answers.get(key)) for key, item in cp.items.items()}
    events = []
    for key, after in cp.reviews.items():
        before, prior = previous.items[key], prior_answers.get(key)
        required = review_changed(before, after, prior)
        response = reviews.get(key) if key not in bad_reviews else None
        outcome = revision_outcome(before, after, prior, response, changed=required)
        events.append({"key": key, "required": required, "outcome": outcome,
                       "reward": REVISION_OUTCOMES[outcome][0],
                       "unnecessary": outcome in UNNECESSARY_REVISIONS})
    return {
        "checkpoint_index": cp.index, "as_of": iso(cp.as_of), "malformed": not valid,
        "malformed_answers": bad_answers, "malformed_reviews": bad_reviews,
        "items": current, "checkpoint_score": math.fsum(current.values()) / len(current),
        "revisions": events,
    }


def skipped_checkpoint(cp: Checkpoint, previous: Checkpoint | None = None,
                       prior_submission: dict | None = None) -> dict:
    """A scheduled checkpoint the model lost by stopping; every scheduled checkpoint counts.

    Scored as if nothing was submitted: each answer 0, each review -1 as a
    missing review. Marked skipped, so it is not counted as malformed.
    """
    result = score_checkpoint(cp, {}, previous, prior_submission)
    return {**result, "skipped": True, "malformed": False, "malformed_answers": [], "malformed_reviews": []}


def _mean(values: list[float]) -> float | None:
    return math.fsum(values) / len(values) if values else None


def _revision_metrics(events: list[dict]) -> dict:
    changed = [e["reward"] for e in events if e["required"]]
    unchanged = [e["reward"] for e in events if not e["required"]]
    parts = [x for x in (_mean(changed), _mean(unchanged)) if x is not None]
    return {
        "revision_score": _mean(parts), "changed_score": _mean(changed),
        "unchanged_score": _mean(unchanged), "changed_n": len(changed),
        "unchanged_n": len(unchanged), "unnecessary_revisions": sum(e["unnecessary"] for e in events),
    }


def aggregate(results: list[dict], *, complete: bool, unscored: int = 0) -> dict:
    """No gold. Pooled checkpoint scores and balanced reviews, also split by key.

    `results` are the scored checkpoints: finished ones and skipped ones.
    `unscored` counts the scheduled checkpoints lost to a technical fault; they
    enter no score. A finished stay has every scheduled checkpoint finished.
    """
    events = [e for r in results for e in r["revisions"]]
    skipped = sum(bool(r.get("skipped")) for r in results)
    return {
        "label": LABEL, "complete": complete, "checkpoints": len(results),
        "scheduled_checkpoints": len(results) + unscored, "finished_checkpoints": len(results) - skipped,
        "skipped_checkpoints": skipped, "unscored_checkpoints": unscored,
        "finished": bool(results) and not skipped and not unscored,
        "checkpoint_score": _mean([r["checkpoint_score"] for r in results]),
        "whole_stay_exact": float(bool(complete and results) and all(
            not r["malformed"] and r["checkpoint_score"] == 1.0
            and all(e["reward"] == 1.0 for e in r["revisions"])
            for r in results
        )),
        **_revision_metrics(events),
        "revision_by_key": {key: _revision_metrics([e for e in events if e["key"] == key])
                            for key in REVIEW_KEYS},
        "malformed_checkpoints": sum(r["malformed"] for r in results),
        "malformed_answers": sum(len(r["malformed_answers"]) for r in results),
        "malformed_reviews": sum(len(r["malformed_reviews"]) for r in results),
    }
