"""Four deterministic rolling policies plus a tool-only consistency control.

Run: python -m synthicu.tasks.rolling_baselines --cohort data/dev --out data/rolling.json

Agents receive a public checkpoint, their own earlier answer and a tool callable.
They never receive gold, StayRecord or future views. The runner builds gold once
per checkpoint. No model or network call is made.
Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import re
from fractions import Fraction
from pathlib import Path
from typing import Callable

import pandas as pd

from synthicu import LABEL
from synthicu.record.store import Cohort
from synthicu.record.view import make_view
from synthicu.tasks import rolling as R
from synthicu.tasks.common import iso
from synthicu.tools.tools import call_tool

AGENTS = ("do_nothing", "latest_value", "never_revise", "always_revise")
CONTROL = "chart_reader"


def _fluid_total(call: Callable, end: pd.Timestamp, *, latest=False) -> Fraction:
    """The exact 24 h balance from public tool output; latest skips the proration."""
    start = end - pd.Timedelta(hours=24)
    fluid = call("get_fluid_balance", {"start": iso(start), "end": iso(end), "max_entries": 5000})
    if fluid["n_entries"] != len(fluid["entries"]):
        raise ValueError("baseline fluid window was truncated")
    amounts = []
    for row in fluid["entries"]:
        if row["direction"] not in ("in", "out") or row.get("volume_ml") is None:
            continue
        finish = pd.Timestamp(row["event_time"])
        begin = pd.Timestamp(row["period_start"]) if row.get("period_start") else finish - pd.Timedelta(hours=1)
        left = pd.Timestamp(iso(start))
        fraction = (Fraction(int((finish - left).value), int((finish - begin).value))
                    if not latest and begin < left and finish > begin else Fraction(1))
        amounts.append(Fraction(str(row["volume_ml"])) * fraction * (1 if row["direction"] == "in" else -1))
    return sum(amounts, Fraction(0))


def _read(call: Callable, end: pd.Timestamp, keys=R.KEYS, *, latest=False) -> dict:
    """Independent arithmetic on public tool outputs, not the gold functions."""
    values = {}
    if "creatinine" in keys:
        labs = call("get_labs", {"items": ["creatinine"], "end": iso(end), "max_rows": 5000,
                                 "include_history": latest})
        group = labs["items"][0]
        if group["truncated"]:
            raise ValueError("baseline laboratory window was truncated")
        usable = [
            row for row in group["rows"] if row.get("value_num") is not None
            and (latest or not re.search(r"haemoly|hemoly|damp|artefact|artifact|spurious|probe off|erroneous|unreliable",
                                        row.get("comment") or "", re.I))
        ]
        # Tool order already resolves equal event/availability times by source row id.
        values["creatinine"] = usable[-1]["value_num"] if usable else R.UNAVAILABLE
    if "pending" in keys:
        values["pending"] = sorted({row["order_key"] for row in call("get_pending", {})["pending"]}) or ["none"]
    if "infusions" in keys:
        drugs = call("get_infusions", {"end": iso(end)})["drugs"]
        values["infusions"] = sorted({
            drug["drug_key"] for drug in drugs
            if any(row.get("running") and (row.get("rate") or 0) > 0 for row in drug["segments"])
        }) or ["none"]
    if "fluid_balance" in keys:
        # Whole mL, an exact half to the even neighbour: either neighbour is accepted.
        values["fluid_balance"] = float(round(_fluid_total(call, end, latest=latest)))
    return {key: {"answer": value, "boundary_flag": False} for key, value in values.items()}


class Baseline:
    """latest_value substitutes today's reading for the fixed earlier question.

    never_revise and always_revise use the same correct tool reader for current
    questions, isolating their revision policy. The first retains its previous
    answer; the second recomputes the earlier window but always declares revision,
    including when its value is identical. chart_reader is an extra consistency
    control that recomputes and declares only actual changes. Both keep an earlier
    fluid answer that is still within 0.5 mL of the exact total, so a half-mL tie
    never makes them change a right answer.
    """

    def __init__(self, name: str):
        if name not in (*AGENTS, CONTROL):
            raise ValueError("unknown rolling baseline")
        self.name = name
        self.prior: dict = {}

    def answer(self, public: dict, call: Callable) -> dict:
        index = public["checkpoint_index"]
        end = pd.Timestamp(public["as_of"]).tz_convert("UTC").tz_localize(None)
        keys = tuple(public["reviews"])
        if self.name == "do_nothing":
            # Deliberate abstention; in particular this policy never invokes call.
            return {"checkpoint_index": index, "answers": {}, "revisions": {}}
        current = _read(call, end, latest=self.name == "latest_value")
        reviews = {}
        if keys:
            if self.name == "never_revise":
                reviews = {key: {**self.prior[key], "revised": False} for key in keys}
            else:
                revised = (copy.deepcopy({key: current[key] for key in keys}) if self.name == "latest_value"
                           else self._recompute(call, end - R.INTERVAL, keys))
                for key, response in revised.items():
                    reviews[key] = {**response, "revised": self.name == "always_revise"
                                    or response["answer"] != self.prior[key]["answer"]}
        self.prior = copy.deepcopy(current)
        return {"checkpoint_index": index, "answers": current, "revisions": reviews}

    def _recompute(self, call: Callable, end: pd.Timestamp, keys: tuple) -> dict:
        """The earlier window on the chart available now, keeping a still-right fluid answer."""
        values = _read(call, end, tuple(key for key in keys if key != "fluid_balance"))
        if "fluid_balance" in keys:
            total, earlier = _fluid_total(call, end), self.prior["fluid_balance"]["answer"]
            still_right = abs(Fraction(str(earlier)) - total) <= Fraction(1, 2)
            values["fluid_balance"] = {"answer": earlier if still_right else float(round(total)),
                                       "boundary_flag": False}
        return {key: values[key] for key in keys}


def _add_stay_means(metrics: dict, summaries: list[dict]) -> None:
    """Weight each stay once; show the denominator when a class is absent."""
    fields = ("checkpoint_score", "revision_score", "changed_score", "unchanged_score")
    values = {key: [row[key] for row in summaries if row[key] is not None]
              for key in fields if key in metrics}
    metrics["per_stay_means"] = {key: math.fsum(xs) / len(xs) if xs else None for key, xs in values.items()}
    metrics["per_stay_counts"] = {key: len(xs) for key, xs in values.items()}


def evaluate(cohort: Cohort, *, window_checkpoints: int | None = R.DEFAULT_WINDOW_CHECKPOINTS) -> dict:
    if window_checkpoints is not None and (
        type(window_checkpoints) is not int or not 1 <= window_checkpoints <= R.MAX_CHECKPOINTS
    ):
        raise ValueError(f"window_checkpoints must be an integer from 1 to {R.MAX_CHECKPOINTS}")
    totals = {name: [] for name in (*AGENTS, CONTROL)}
    all_results = {name: [] for name in totals}
    stays, without = [], []
    for sid in cohort.stay_ids():
        stay = cohort.stay(sid)
        views = {}

        def view_at(at, stay=stay, views=views):
            # One view per checkpoint: advance builds the next one, the loop reuses it.
            if at not in views:
                views.clear()
                views[at] = make_view(stay, at)
            return views[at]

        first = view_at(stay.admit_time + R.INTERVAL)
        R.first_checkpoint_time(first)
        limit = R.checkpoint_limit(stay)  # the limit before a CPR start, as the server serves them
        if R.discharged(first) or (limit is not None and first.as_of > limit):
            # No checkpoint is served after a discharge, nor one from 15 minutes before a CPR; no episode.
            without.append(sid)
            continue
        agents = {name: Baseline(name) for name in totals}
        results = {name: [] for name in totals}
        prior = {name: None for name in totals}
        previous, cp = None, R.build_checkpoint(first, 1)
        while cp is not None:
            view, cache = view_at(cp.as_of), {}
            public = cp.public()

            def call(name, args, view=view, cache=cache):
                key = json.dumps([name, args], sort_keys=True)
                if key not in cache:
                    cache[key] = call_tool(view, name, args, id_key=b"rolling-baseline")
                output = cache[key]
                if "error" in output:
                    raise ValueError(f"baseline tool failed: {output['error']}")
                return copy.deepcopy(output)

            for name, agent in agents.items():
                submission = agent.answer(public, call)
                result = R.score_checkpoint(cp, submission, previous, prior[name])
                results[name].append(result)
                prior[name] = submission
            control = results[CONTROL][-1]
            if control["checkpoint_score"] != 1 or any(e["reward"] != 1 for e in control["revisions"]):
                raise AssertionError(f"tool reader disagrees with gold: {sid} checkpoint {cp.index}: {control}")
            reason, following = R.advance(cp, view_at, window=window_checkpoints, limit=limit)
            previous, cp = cp, following
        complete = reason in R.COMPLETE_REASONS
        summary = {"stay_id": sid, "checkpoints": len(results[CONTROL]), "complete": complete,
                   "stop_reason": reason, "agents": {}}
        for name in totals:
            metrics = R.aggregate(results[name], complete=complete)
            summary["agents"][name] = metrics
            totals[name].append(metrics)
            all_results[name].extend(results[name])
        stays.append(summary)
    agents = {}
    for name, records in all_results.items():
        metrics = R.aggregate(records, complete=all(s["complete"] for s in stays))
        _add_stay_means(metrics, totals[name])
        metrics["mean_stay_score"] = metrics["per_stay_means"]["checkpoint_score"]
        for key in R.REVIEW_KEYS:
            _add_stay_means(metrics["revision_by_key"][key], [s["revision_by_key"][key] for s in totals[name]])
        metrics["whole_stay_exact"] = math.fsum(x["whole_stay_exact"] for x in totals[name]) / len(stays) if stays else None
        agents[name] = metrics
    return {"label": LABEL, "stays": len(stays), "checkpoints": sum(s["checkpoints"] for s in stays),
            "interval_hours": 4, "window_checkpoints": window_checkpoints, "agents": agents, "by_stay": stays,
            "stays_without_checkpoints": without}


def leaderboard_summary(report: dict) -> dict:
    """One vote per stay; exact scores remain in the detailed result file."""
    return {
        "label": report["label"], "stays": report["stays"], "checkpoints": report["checkpoints"],
        "window_checkpoints": report["window_checkpoints"],
        "agents": {name: {key: metrics["per_stay_means"][key]
                           for key in ("checkpoint_score", "revision_score")}
                   for name, metrics in report["agents"].items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--window-checkpoints", type=int, metavar="N", default=R.DEFAULT_WINDOW_CHECKPOINTS,
                        help="Window of up to N checkpoints (round-one default: 12); a visible discharge ends it sooner.")
    args = parser.parse_args()
    report = evaluate(Cohort.load(args.cohort), window_checkpoints=args.window_checkpoints)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(leaderboard_summary(report), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
