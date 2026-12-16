"""Rolling HTTP client and checkpoint lifecycle, using the shared bounded model loop.

Only confirmed submissions cross checkpoint boundaries. Scores and transition
responses stay in the harness. Synthetic data. Clinically unreviewed.

Stops: every scheduled checkpoint counts. A model fault scores the stopped checkpoint
and every later one as skipped. A technical fault leaves the fault checkpoint
and every later one unscored; on the round path the whole stay first gets one
fresh episode, and only a failed rerun keeps its checkpoints before the fault.
"""

from __future__ import annotations

import copy
import json
import time
from collections import defaultdict

from synthicu import LABEL
from synthicu.runner.adapters import MockModel
from synthicu.runner.environment import EnvironmentClient, EnvironmentError
from synthicu.runner.observations import server_text
from synthicu.runner.trace import Trace, fingerprint


SUBMIT = "submit_checkpoint"
COUNTS = ("scheduled_checkpoints", "finished_checkpoints", "skipped_checkpoints", "unscored_checkpoints")
FINISHED_ONLY = "score on finished stays only"


def public_brief(brief):
    """The complete context allowed into one checkpoint, without an episode token."""
    return {"instructions": brief["instructions"], "intro": LABEL + "\nRead the current rolling checkpoint.",
            "task_inputs": {**brief["task_inputs"], "stay_id": brief["stay_id"]},
            "previous_submission": copy.deepcopy(brief["previous_submission"]), "tools": brief["tools"]}


def transition(response):
    observation = copy.deepcopy(response["observation"])
    following = observation.pop("next_checkpoint", None)
    return observation, following


class RollingClient(EnvironmentClient):
    def __init__(self, *args, stay_ids, **kwargs):
        super().__init__(*args, **kwargs)
        self.stay_ids = stay_ids

    @classmethod
    def from_environment(cls, environment, stay_ids):
        """Share one managed frozen server with its single-time task client."""
        return cls(environment._client, environment._token, environment._redactor,
                   row_map=environment._row_map, stay_ids=stay_ids)

    async def instances(self, split):
        if split is not None or self.stay_ids is None:
            raise ValueError("rolling runs require all stays of a managed local cohort")
        return [{"gt_id": sid, "task": "rolling"} for sid in self.stay_ids]

    async def reset(self, stay_id, budget):
        brief = await self._request("POST", "/rolling/reset", json={
            "stay_id": stay_id, "budget": budget, "window_checkpoints": 12, "max_checkpoints": 12})
        self._redactor.hold(brief["agent_token"])
        return brief

    async def step(self, ep, name, arguments):
        return await self._request("POST", "/rolling/step", episode_token=ep["agent_token"],
                                   json={"episode_id": ep["episode_id"], "name": name, "arguments": arguments})

    async def close(self, ep, reason=None, from_index=None):
        body = {"episode_id": ep["episode_id"]}
        if reason is not None:
            body["reason"] = reason
        if from_index is not None:
            body["from_index"] = from_index
        return await self._request("POST", "/rolling/close", json=body)

    async def result(self, ep, prediction=None):
        return await self._request("GET", "/rolling/score/" + ep["episode_id"])


class RollingMockModel(MockModel):
    """A fixed smoke policy, never a chart-reading or scoring baseline."""
    def __init__(self):
        super().__init__([])

    async def complete(self, system, messages, tools, max_tokens, timeout):
        if not self.seen:
            brief = json.loads(messages[0]["content"].rsplit("\n", 1)[1])
            values = {"creatinine": "unavailable", "fluid_balance": 0, "pending": ["none"], "infusions": ["none"]}
            submission = {"checkpoint_index": brief["checkpoint_index"],
                          "answers": {key: {"answer": value} for key, value in values.items()},
                          "revisions": {key: {"answer": values[key], "revised": False} for key in brief["reviews"]}}
            self.script = [
                {"calls": [{"id": "read", "name": "get_stay_summary", "arguments": {}}]},
                {"calls": [{"id": "submit", "name": SUBMIT, "arguments": submission}]},
            ]
        return await super().complete(system, messages, tools, max_tokens, timeout)


class CheckpointTrace:
    def __init__(self, trace, index, attempt=1):
        self.trace, self.index, self.attempt = trace, index, attempt

    def request_id(self):
        return self.trace.request_id()

    def write(self, event, **fields):
        event = {"episode_start": "checkpoint_start", "episode_error": "checkpoint_error"}.get(event, event)
        # A stay rerun writes into the same trace; its events carry the attempt.
        rerun = {"stay_attempt": self.attempt} if self.attempt > 1 else {}
        self.trace.write(event, **{**fields, "checkpoint_index": self.index, **rerun})

    def finish(self, result):
        # Scoring is deferred until the rolling episode finishes. Never publish
        # an independent score or mark the stay's trace complete here.
        self.write("checkpoint_end", **{**result, "scored": False, "reward": None})


class CheckpointEnvironment:
    """Bind the existing runner loop to exactly one current checkpoint."""
    def __init__(self, client, ep, brief, trace, redactor, run_id, task_id):
        self.client, self.ep, self.brief = client, ep, brief
        self.trace, self.redactor, self.run_id, self.task_id = trace, redactor, run_id, task_id
        self.committed, self.following, self.done = False, None, False

    async def reset(self, task_id, budget):
        return {**self.ep, **public_brief(self.brief), "submit_tool": SUBMIT}

    async def step(self, ep, name, arguments):
        # The accepted payload and the retained payload must be identical even
        # when a faulty provider echoes credential-shaped text in its answer.
        arguments = self.redactor.clean(arguments)
        response = await self.client.step(self.ep, name, arguments)
        acknowledgement, following = transition(response)
        if name == SUBMIT and acknowledgement.get("status") == "submitted":
            self.committed, self.following, self.done = True, following, response["done"]
            # Durable confirmation precedes any further model request. This also
            # detects a crash between acknowledgement and checkpoint_end.
            self.trace.write("checkpoint_commit", run_id=self.run_id, task_id=self.task_id,
                             brief_sha256=fingerprint(self.redactor.clean(public_brief(self.brief))),
                             submission=arguments, server_response=response)
            # The full response is private above. The old context must not see
            # the next checkpoint, including its time, questions or schema.
            return {**response, "done": True, "observation": acknowledgement,
                    "observation_text": server_text(acknowledgement)}
        return response

    def private_evidence(self, ep, observation, agent_content):
        return self.client.private_evidence(ep, observation, agent_content)

    async def close(self, ep):
        # A spend stop must not abandon the rolling episode. The outer lifecycle
        # decides whether this was a resumable stop or a terminal model outcome.
        return None

    async def result(self, ep, prediction):
        return {"reward": None, "metrics": {}, "submitted": self.committed}

    def release(self, ep):
        pass  # the token is held through the entire rolling episode


def progress(out, task_id, run_id):
    """Read only this stay's confirmed checkpoints and bounded failure history."""
    from synthicu.runner.core import RERUN_AFTER  # core imports this module lazily

    commits, ends, failures = {}, {}, defaultdict(list)
    stem = fingerprint(task_id)
    paths = sorted(out.glob(stem + ".*.partial.jsonl"), key=lambda p: int(p.name.split(".")[1]))
    for path in paths:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue  # read_events has already rejected non-tail corruption
                kind = event.get("event")
                if kind not in ("checkpoint_commit", "checkpoint_end", "checkpoint_error"):
                    continue
                if event.get("task_id") != task_id or event.get("run_id") != run_id:
                    raise ValueError("rolling progress belongs to another run")
                index = event["checkpoint_index"]
                if type(index) is not int or not 1 <= index <= 12:
                    raise ValueError("invalid rolling checkpoint in saved progress")
                if kind == "checkpoint_commit":
                    if index in commits:
                        raise ValueError("duplicate confirmed rolling checkpoint")
                    commits[index] = event
                elif kind == "checkpoint_end":
                    ends[index] = event
                elif event.get("status") in RERUN_AFTER:
                    # The one-rerun rule's own list (core.RERUN_AFTER), rate stops included.
                    failures[index].append(event["status"])
    if sorted(commits) != list(range(1, len(commits) + 1)):
        raise ValueError("saved rolling submissions are not contiguous")
    return commits, ends, failures


async def rolling_episode(client, make_model, item, config, hooks, out, redactor, run_id, limiter, spend,
                          *, rerun=False):
    """One stay. ``rerun`` is the round path's once-only rerun of the whole stay.

    A model fault (finished and scored, with no accepted submission) closes the
    episode as a model stop: the server scores the rest of the schedule as
    skipped. Anything else that stops a checkpoint is a technical fault,
    including an accepted submission lost to a round evidence failure. With
    ``rerun``, the first technical fault starts one fresh episode of the whole
    stay; the first attempt stays in the trace, unscored. A technical fault that
    is final (a failed rerun, a stopped run, or a non-retryable fault on a plain
    run) keeps the checkpoints before it and leaves the rest unscored. A
    retryable fault on a plain run stays unscored for its --resume.
    """
    from synthicu.runner.core import episode, not_started

    commits, ends, failures = progress(out, item["gt_id"], run_id)
    trace = Trace(out, item["gt_id"], redactor)
    ep, current, final_score, earlier = None, None, None, []
    start = time.monotonic()
    result = not_started(item, run_id)
    result.update(status="error", checkpoints_restored=len(commits), checkpoint_accounting_incomplete=False)
    trace.write("episode_start", task_id=item["gt_id"], family="rolling", run_id=run_id, episode_type="rolling")
    try:
        attempt, done = 1, False
        while True:
            fault = None
            ep = await client.reset(item["gt_id"], config.max_tool_calls - 1)
            brief, done = ep, False
            for index, saved in sorted(commits.items()):
                if fingerprint(redactor.clean(public_brief(brief))) != saved["brief_sha256"]:
                    raise ValueError("rolling resume brief changed; preserve traces and investigate")
                response = await client.step(ep, SUBMIT, saved["submission"])
                ack, following = transition(response)
                old_ack, old_following = transition(saved["server_response"])
                new_next = redactor.clean(public_brief(following)) if following else None
                old_next = public_brief(old_following) if old_following else None
                if ack != old_ack or new_next != old_next or response["done"] != saved["server_response"]["done"]:
                    raise ValueError("rolling resume transition changed; preserve traces and investigate")
                trace.write("checkpoint_replay", checkpoint_index=index, submission_sha256=fingerprint(saved["submission"]))
                brief, done = following, response["done"]
            if any(index not in ends for index in commits):
                result.update(status="checkpoint_evidence_incomplete", checkpoint_accounting_incomplete=True)
                raise EnvironmentError("confirmed checkpoint lacks final evidence; preserve traces and investigate")
            while not done:
                index = brief["task_inputs"]["checkpoint_index"]
                cp_trace = CheckpointTrace(trace, index, attempt)
                checkpoint = CheckpointEnvironment(client, ep, brief, cp_trace, redactor, run_id, item["gt_id"])
                model = make_model()
                try:
                    # A rerun is the stay's one fresh attempt: a provider fault in it is final.
                    current = await episode(checkpoint, model, item, config, hooks, cp_trace, redactor, run_id,
                                            limiter, spend, *((len(failures[index]), failures[index])
                                                              if attempt == 1 else (1, ())))
                finally:
                    if hasattr(model, "aclose"):
                        await model.aclose()
                ends[index] = current
                if checkpoint.committed:
                    commits[index] = True  # the acknowledged submission stays, even if this stay stops here
                # Advance only after a durable commit, a scored and finished checkpoint and, in a round,
                # complete evidence. A round evidence failure after an accepted submission stops the stay.
                if (not checkpoint.committed or not current["scored"] or not current["finished"]
                        or (config.round_id and not current["evidence_complete"])):
                    result.update(status=current["status"], finished=current["finished"], retryable=current["retryable"])
                    if current["finished"] and current["scored"] and not checkpoint.committed:
                        # A model fault: this checkpoint and every later one count as skipped.
                        await client.close(ep, "model_stop")
                        final_score = await client.result(ep)
                    else:
                        fault = index
                    break
                brief, done = checkpoint.following, checkpoint.done
            if fault is not None and rerun and attempt == 1 and not spend.stopped.is_set():
                # One fresh episode of the whole stay, at an episode boundary. The first
                # attempt stays in the trace, unscored, and its spend stays counted.
                await client.close(ep, "technical", fault)
                trace.write("stay_rerun", after=result["status"], checkpoint_index=fault)
                result["stay_rerun"] = {"after": result["status"], "checkpoint_index": fault}
                client.release(ep)
                earlier.extend(ends.values())
                ep, commits, ends, attempt = None, {}, {}, 2
                continue
            if fault is not None and (rerun or not result["retryable"]):
                # Final: the checkpoints before the fault keep their scores; the rest are unresolved.
                await client.close(ep, "technical", fault)
                final_score = await client.result(ep)
                if rerun and not spend.stopped.is_set():
                    result.update(finished=True, retryable=False)
            break
        if done:
            final_score = await client.result(ep)
            result.update(status="submitted", finished=True, retryable=False)
        if final_score is not None:
            metrics = final_score["metrics"]
            scored = metrics["checkpoints"] > 0
            result.update(scored=scored, metrics=metrics, checkpoints=final_score["checkpoints"],
                          reward=metrics["checkpoint_score"] if scored else None,
                          stop_reason=final_score["stop_reason"], **{key: metrics[key] for key in COUNTS})
        result.update(submitted=bool(commits), evidence_complete=all(e.get("evidence_complete", False) for e in ends.values()),
                      checkpoint_accounting_incomplete=any(index not in ends for index in commits))
    except EnvironmentError as exc:
        # A 422 at reset means no first checkpoint can be served (discharge or
        # unavailable admission anchor). Do not invent a zero-scored episode:
        # the stay has no scheduled checkpoint and is out of every denominator.
        if ep is None and attempt == 1 and exc.status == 422:
            result.update(status="checkpoint_unavailable", finished=True, retryable=False,
                          **dict.fromkeys(COUNTS, 0))
        trace.write("error", error=type(exc).__name__)
    except Exception as exc:
        trace.write("error", error=type(exc).__name__)
    finally:
        spent = [*earlier, *ends.values()]
        for field in ("tool_calls", "input_tokens", "output_tokens", "active_seconds", "limiter_wait_seconds"):
            result[field] = sum(e.get(field, 0) for e in spent)
        costs = [e["cost_estimate_usd"] for e in spent]
        result["cost_estimate_usd"] = None if any(c is None for c in costs) else sum(costs)
        result["checkpoint_reruns"] = {str(index): e["rerun_after"] for index, e in sorted(ends.items())
                                       if e.get("rerun_after")}
        result["rerun_after"] = [reason for reasons in result["checkpoint_reruns"].values() for reason in reasons]
        result["latency_seconds"] = time.monotonic() - start
        result["evidence_complete"] &= not result["checkpoint_accounting_incomplete"]
        try:
            if result["finished"]:
                trace.finish(result)
            else:
                trace.write("episode_error", **result)
            cleaned = redactor.clean(result)
        finally:
            trace.close()
            if ep is not None:
                client.release(ep)
    return cleaned


def rolling_summary(results, *, ids=True):
    """Per-stay rolling scores and the counts of stopped, skipped and unscored checkpoints.

    The headline means are over stays with a scored checkpoint; each stay's
    checkpoint score is its mean over scheduled checkpoints, skips included and
    unscored ones out. Unresolved checkpoints are scheduled ones that are neither
    finished nor skipped. The 2% flag is unresolved over scheduled checkpoints; a
    stay whose schedule is unknown (an unscored stay awaiting --resume) sets it.
    A stay with no scheduled checkpoint is out of every count. The score on
    finished stays only is labelled as such and is never the headline. With
    ids false (a round's public summary), stays without checkpoints are counted,
    not named.
    """
    scored = [r for r in results if r.get("scored")]

    def mean(rows, key):
        values = [r["metrics"][key] for r in rows if r["metrics"].get(key) is not None]
        return sum(values) / len(values) if values else None

    known = [r for r in results if r.get("scheduled_checkpoints") is not None]
    total = {key: sum(r[key] for r in known) for key in COUNTS[:3]}
    unresolved = total["scheduled_checkpoints"] - total["finished_checkpoints"] - total["skipped_checkpoints"]
    unknown = len(results) - len(known)
    stays = [r for r in known if r["scheduled_checkpoints"] > 0]
    finished = [r for r in stays if r["finished_checkpoints"] == r["scheduled_checkpoints"]]
    unavailable = [r["task_id"] for r in results if r["status"] == "checkpoint_unavailable"]
    return {"checkpoint_score": mean(scored, "checkpoint_score"), "revision_score": mean(scored, "revision_score"),
            "complete_stays": sum(bool(r["metrics"].get("complete")) for r in scored),
            "incomplete_stays": sum(not r["metrics"].get("complete", False) for r in scored),
            "stays_without_checkpoints": unavailable if ids else len(unavailable),
            "checkpoints": sum(r["metrics"].get("checkpoints", 0) for r in scored),
            **total, "unresolved_checkpoints": unresolved,
            "unresolved_share": unresolved / total["scheduled_checkpoints"] if total["scheduled_checkpoints"] else 0.0,
            "over_two_percent": unresolved * 50 > total["scheduled_checkpoints"] or bool(unknown),
            "scheduled_stays": len(stays), "finished_stays": len(finished), "stays_with_unknown_schedule": unknown,
            "finished_stays_only": {"label": FINISHED_ONLY, "stays": len(finished),
                                    "checkpoints": sum(r["scheduled_checkpoints"] for r in finished),
                                    "checkpoint_score": mean(finished, "checkpoint_score"),
                                    "revision_score": mean(finished, "revision_score")}}
