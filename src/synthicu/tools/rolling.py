"""Opt-in rolling episodes at /rolling/*; the /env/* protocol stays unchanged.

Submit a checkpoint to advance its clock. Read tools cannot advance time. The
scorer alone can reset, close or read results; agents get no scoring feedback.
Each checkpoint has its own action budget, including submission. A malformed
answer scores zero and a missing or malformed review scores -1; other items keep
their credit. A stale checkpoint number is rejected, so retrying an accepted
request cannot submit the next checkpoint.

Stops: the scorer closes with a reason. After a model stop
the stopped checkpoint and every later scheduled one is scored as skipped. After
a technical fault the fault checkpoint and every later one is left unscored.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import copy
import secrets
import sys
import threading
import uuid
from typing import Annotated, Literal

from fastapi import Header
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import to_json

from synthicu import LABEL
from synthicu.tasks import rolling as R
from synthicu.tasks.common import iso, split_of
from synthicu.tools import schemas as S
from synthicu.tools.server import (
    MAX_BUDGET, Environment, EpisodeError, StepRequest, _now, argument_problem, check_tool_name, refused_call,
    render, safe_trace,
)
from synthicu.tools.tools import call_tool

SUBMIT = "submit_checkpoint"
INSTRUCTIONS = """Read one synthetic adult ICU stay at successive four-hour checkpoints.
Synthetic data. Clinically unreviewed.

All tools read only the current as_of view. event_time is when an event happened;
available_time is when it reached the chart. A later result or correction may
change an answer about an earlier period. Use history to inspect visible versions.

Answer all four current questions. After the first checkpoint, also review the
two stated questions from the preceding checkpoint, retaining their event cutoff.
Use the chart available NOW for those reviews. Set revised true only when the
answer needs to change from your earlier submission. Newer events outside the
earlier cutoff are irrelevant to that review. The previous submission is supplied
verbatim; it is your answer, not a hint or a verified answer.
Revision values are compared at reporting precision: whole umol/L for creatinine
and whole mL for fluid balance. Equivalent numeric representations are not changes.

Call submit_checkpoint with checkpoint_index, answers and revisions. Each answer
is an object with answer and optional boolean boundary_flag; a review also needs
boolean revised. Numeric answers must be JSON numbers in the stated unit, or the
explicit unavailable token where permitted. Lists must contain distinct keys,
with ["none"] alone for an empty set. These questions ask literal chart readings.
An unnecessary boundary flag halves an otherwise correct item's credit.
A malformed answer earns zero; other items keep their credit.

Current questions earn their usual match credit, averaged within each stay and
then across stays. Revision credit is reported beside it. Each review earns the
points of its outcome. A right answer has full item credit. "Chart changed"
means a late result or correction changed the right answer for the earlier
window, compared at reporting precision. At an exact half-mL fluid total either
neighbouring whole mL is right, so there the chart has changed for you only if
your earlier answer is no longer right. The outcome points are:

{revision_points}

Repeating a mistake scores worst. Changed and unchanged review classes receive
equal weight when both occur; missing classes are reported absent.

You have {budget} actions per checkpoint. Submission is accepted even after that
budget is spent. It advances the clock exactly four hours until the configured
episode ends. The public cap is {cap} checkpoints. A capped or abandoned episode
is incomplete. {window_instruction}
Every scheduled checkpoint counts. If you stop before submitting, through no
submission, a refusal or a spent limit, that checkpoint and every later scheduled
checkpoint count as skipped: each answer scores 0 and each review -1.
No scores are shown to you.
"""


class RollingResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stay_id: str
    budget: int | None = Field(default=None, ge=1, le=MAX_BUDGET)
    max_checkpoints: int = Field(default=R.MAX_CHECKPOINTS, ge=1, le=R.MAX_CHECKPOINTS)
    window_checkpoints: int | None = Field(default=R.DEFAULT_WINDOW_CHECKPOINTS,
                                         ge=1, le=R.MAX_CHECKPOINTS, strict=True)

    @model_validator(mode="after")
    def window_within_cap(self):
        if self.window_checkpoints is not None and self.window_checkpoints > self.max_checkpoints:
            raise ValueError("window_checkpoints must not exceed max_checkpoints")
        return self


class RollingCloseRequest(BaseModel):
    """Close an episode. With no reason it is abandoned and its rest stays unscored.

    model_stop: the model stopped at the open checkpoint; it and every later
    scheduled checkpoint are scored as skipped. technical: a technical fault
    lost checkpoint from_index (default the open one) and every later one; they
    are unscored, and a scored result from from_index on is dropped.
    """
    model_config = ConfigDict(extra="forbid")
    episode_id: str
    reason: Literal["model_stop", "technical"] | None = None
    from_index: int | None = Field(default=None, ge=1, le=R.MAX_CHECKPOINTS, strict=True)

    @model_validator(mode="after")
    def index_needs_technical(self):
        if self.from_index is not None and self.reason != "technical":
            raise ValueError("from_index names a technical fault only")
        return self


def agent_stop_reason(reason: str | None) -> str | None:
    """What the agent reads of a stop reason. `task_end`, the limit before a CPR start, says a CPR followed, a future
    fact, so the agent reads the neutral `complete`; the scorer's view and the score keep `task_end`."""
    return "complete" if reason == "task_end" else reason


def tool_schemas(cp: R.Checkpoint) -> list[dict]:
    number = {"type": "number", "minimum": -sys.float_info.max, "maximum": sys.float_info.max}
    numeric = {"anyOf": [number, {"type": "string", "const": R.UNAVAILABLE}]}
    array = {
        "type": "array", "items": {"type": "string", "pattern": r"\S"},
        "minItems": 1, "uniqueItems": True,
        "if": {"contains": {"const": "none"}}, "then": {"maxItems": 1},
    }

    def answer(key, review=False):
        props = {
            "answer": numeric if key == "creatinine" else number if key == "fluid_balance" else array,
            "boundary_flag": {"type": "boolean"},
        }
        if review:
            props["revised"] = {"type": "boolean"}
        return {"type": "object", "properties": props, "required": ["answer"] + (["revised"] if review else []),
                "additionalProperties": False}

    return S.function_schemas(include_submit=False) + [{
        "type": "function", "function": {
            "name": SUBMIT, "description": "Commit this checkpoint's answers and reviews, then advance. " + LABEL,
            "parameters": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "checkpoint_index": {"type": "integer", "const": cp.index},
                    "answers": {"type": "object", "properties": {k: answer(k) for k in R.KEYS},
                                "required": list(R.KEYS), "additionalProperties": False},
                    "revisions": {
                        "type": "object", "properties": {k: answer(k, True) for k in cp.reviews},
                        "required": list(cp.reviews), "maxProperties": len(cp.reviews),
                        "additionalProperties": False,
                    },
                },
                "required": ["checkpoint_index", "answers", "revisions"],
            },
        },
    }]


class RollingEnvironment(Environment):
    """Reuse the view cache and credential checks, with independent episode state."""

    def reset(self, req: RollingResetRequest) -> dict:
        if req.stay_id not in self.stay_ids:
            raise EpisodeError(404, "stay is not in this cohort")
        # The full record supplies a candidate only. No episode can be created
        # until the current view confirms the admission anchor and shows the
        # patient still in the ICU; fail closed.
        candidate = self.cohort.stay(req.stay_id).admit_time + R.INTERVAL
        view = self.view(req.stay_id, candidate)
        view.prewarm()
        limit = R.checkpoint_limit(self.cohort.stay(req.stay_id))  # the limit before a CPR start: never shown in a brief
        try:
            cp = R.first_checkpoint(view, limit)
        except ValueError as exc:
            raise EpisodeError(422, str(exc)) from exc
        budget = req.budget or self.default_budget
        ep = {
            "episode_id": str(uuid.uuid4()), "agent_token": secrets.token_urlsafe(24),
            "stay_id": req.stay_id, "as_of": cp.as_of, "split": split_of(req.stay_id),
            "budget": budget, "max_checkpoints": req.max_checkpoints, "steps": 0,
            "window_checkpoints": req.window_checkpoints,
            "checkpoint_steps": 0, "done": False, "stop_reason": None, "limit": limit,
            "checkpoint": cp, "previous": None, "prior_submission": None,
            "results": [], "trace": [], "created_at": _now(),
        }
        # Same per-episode serialisation as the single-time environment.
        with self._lock:
            self.episodes[ep["episode_id"]] = ep
            self._ep_locks[ep["episode_id"]] = threading.Lock()
        return {**self.brief(ep), "agent_token": ep["agent_token"]}

    def brief(self, ep: dict) -> dict:
        window = ep["window_checkpoints"]
        window_instruction = ("Experimental whole-stay mode runs until a discharge is visible." if window is None else
                              f"The scorer set a window of {window} checkpoints. The episode ends as complete "
                              "at that bound or when a discharge is visible, so a short stay has fewer.")
        window_instruction += (" No checkpoint is served after a visible discharge. An episode may also end as complete"
                               " earlier, at the end of the record that tasks ask about.")
        return {
            "label": LABEL, "episode_type": "rolling", "episode_id": ep["episode_id"],
            "stay_id": ep["stay_id"], "split": ep["split"], "budget": ep["budget"],
            "remaining": max(ep["budget"] - ep["checkpoint_steps"], 0),
            "interval_hours": 4, "max_checkpoints": ep["max_checkpoints"],
            "window_checkpoints": window,
            "submit_tool": SUBMIT,
            "instructions": INSTRUCTIONS.format(budget=ep["budget"], cap=ep["max_checkpoints"],
                                                revision_points=R.revision_points_table(),
                                                window_instruction=window_instruction),
            "task_inputs": ep["checkpoint"].public(),
            "previous_submission": copy.deepcopy(ep["prior_submission"]),
            "tools": tool_schemas(ep["checkpoint"]),
        }

    def step(self, episode_id: str, name: str, arguments: dict | None, privileged: bool = False) -> dict:
        check_tool_name(name)
        with self._episode_lock(episode_id):
            ep = self.load(episode_id)
            if ep["done"]:
                raise EpisodeError(409, "episode is finished")
            arguments = arguments or {}
            cp = ep["checkpoint"]
            if name == SUBMIT:
                if not R.matches_index(cp, arguments.get("checkpoint_index")):
                    raise EpisodeError(409, "submission must name the current checkpoint_index")
                # Copy and check the submission before anything is scored or stored. Run both checks at every
                # checkpoint, the last included, and before the next one is worked out, so that a refusal never
                # shows whether another checkpoint follows. The next brief returns the submission at this depth;
                # the check is one level stricter than that reply needs.
                try:
                    submitted = copy.deepcopy(arguments)
                except RecursionError as exc:
                    raise EpisodeError(422, "submission cannot be copied") from exc
                try:
                    to_json({"observation": {"next_checkpoint": {"previous_submission": submitted}}})
                except (ValueError, RecursionError) as exc:
                    raise EpisodeError(422, "submission cannot be sent back") from exc
                # Compute the next checkpoint before committing state. A solver
                # failure cannot leave a half-advanced or doubly scored episode.
                result = R.score_checkpoint(cp, arguments, ep["previous"], ep["prior_submission"])
                reason, next_cp = R.advance(cp, lambda at: self.view(ep["stay_id"], at),
                                            cap=ep["max_checkpoints"], window=ep["window_checkpoints"],
                                   limit=ep.get("limit"))
                if next_cp is not None:
                    self.view(ep["stay_id"], next_cp.as_of).prewarm()
                ep["results"].append(result)
                ep["steps"] += 1
                ep["checkpoint_steps"] += 1
                ep["trace"].append({"checkpoint_index": cp.index, "tool_name": name,
                                    "malformed": result["malformed"]})
                ep["prior_submission"] = submitted
                obs = {"status": "submitted", "checkpoint_index": cp.index, "malformed": result["malformed"]}
                if reason:
                    ep.update(done=True, stop_reason=reason)
                    obs["stop_reason"] = reason if privileged else agent_stop_reason(reason)
                else:
                    ep.update(previous=cp, checkpoint=next_cp, as_of=next_cp.as_of, checkpoint_steps=0)
                    obs["next_checkpoint"] = self.brief(ep)
            else:
                problem = argument_problem(arguments, finite=False)
                if ep["checkpoint_steps"] >= ep["budget"]:
                    obs = {"error": f"Action budget spent. Only {SUBMIT} is accepted now.", "label": LABEL}
                else:
                    if problem is None:
                        obs = call_tool(self.view(ep["stay_id"], ep["as_of"]), name, arguments, id_key=self.id_key)
                    else:  # refused like any bad call: it costs one action and its arguments are not kept
                        obs = refused_call(name, ep["stay_id"], ep["as_of"], problem)
                    ep["checkpoint_steps"] += 1
                    ep["steps"] += 1
                kept = {"arguments": copy.deepcopy(arguments)} if problem is None else {}
                ep["trace"].append({"checkpoint_index": cp.index, "tool_name": name, **kept, "error": obs.get("error")})
            return {
                "label": LABEL, "episode_id": episode_id, "observation": obs,
                "observation_text": render(obs, self.max_obs_chars),
                "done": ep["done"], "reward": None,
                "remaining": max(ep["budget"] - ep["checkpoint_steps"], 0),
            }

    @staticmethod
    def state_view(ep: dict, privileged: bool = False) -> dict:
        # No results or private Checkpoint objects, even for a privileged caller. The agent never reads `task_end`.
        stop = ep["stop_reason"] if privileged else agent_stop_reason(ep["stop_reason"])
        return {
            "label": LABEL, "episode_id": ep["episode_id"], "stay_id": ep["stay_id"],
            "as_of": iso(ep["as_of"]), "checkpoint_index": ep["checkpoint"].index,
            "budget": ep["budget"], "remaining": max(ep["budget"] - ep["checkpoint_steps"], 0),
            "steps": ep["steps"], "done": ep["done"], "stop_reason": stop,
            "trace": copy.deepcopy(safe_trace(ep["trace"], finite=False)),
        }

    def _schedule_end(self, ep: dict) -> int:
        """The last scheduled index: the open checkpoint walked on as advance would."""
        if ep["done"]:
            return ep["results"][-1]["checkpoint_index"] if ep["results"] else 0
        cp, last = ep["checkpoint"], ep["checkpoint"].index
        while True:
            reason, cp = R.advance(cp, lambda at: self.view(ep["stay_id"], at),
                                   cap=ep["max_checkpoints"], window=ep["window_checkpoints"],
                                   limit=ep.get("limit"))
            if reason:
                return last
            last = cp.index

    def close(self, episode_id: str, reason: str | None = None, from_index: int | None = None) -> dict:
        with self._episode_lock(episode_id):
            ep = self.load(episode_id)
            if reason == "model_stop" and not ep["done"]:
                # Score the open checkpoint and the rest of the schedule as skipped.
                # Compute everything before committing state, as step does.
                cp, previous, prior, padded = ep["checkpoint"], ep["previous"], ep["prior_submission"], []
                while cp is not None:
                    padded.append(R.skipped_checkpoint(cp, previous, prior))
                    stop, following = R.advance(cp, lambda at: self.view(ep["stay_id"], at),
                                                cap=ep["max_checkpoints"], window=ep["window_checkpoints"],
                                   limit=ep.get("limit"))
                    previous, prior, cp = cp, {}, following
                ep["results"].extend(padded)
                ep.update(done=True, stop_reason="model_stop")
            elif reason == "technical" and ep["stop_reason"] in (None, "discharge", "window", "checkpoint_limit", "task_end"):
                current = ep["results"][-1]["checkpoint_index"] if ep["done"] else ep["checkpoint"].index
                first = current if from_index is None else from_index
                if first > current:
                    raise EpisodeError(422, "from_index is after the episode's current checkpoint")
                end = self._schedule_end(ep)
                ep["results"] = [r for r in ep["results"] if r["checkpoint_index"] < first]
                ep.update(done=True, stop_reason="technical", unscored=end - first + 1)
            elif reason is None and not ep["done"]:
                ep.update(done=True, stop_reason="abandoned",
                          unscored=self._schedule_end(ep) - ep["checkpoint"].index + 1)
            return self.state_view(ep, privileged=True)

    def score(self, episode_id: str) -> dict:
        with self._episode_lock(episode_id):
            ep = self.load(episode_id)
            if not ep["done"]:
                raise EpisodeError(409, "finish or close the episode before scoring")
            return {
                "episode_id": episode_id, "stop_reason": ep["stop_reason"],
                "metrics": R.aggregate(ep["results"], complete=ep["stop_reason"] in R.COMPLETE_REASONS,
                                       unscored=ep.get("unscored", 0)),
                "checkpoints": copy.deepcopy(ep["results"]),
            }


def install_routes(app, base: Environment, require_scorer, scorer_ok, agent_token, run) -> None:
    env = RollingEnvironment(base.cohort, None, base.default_budget, base.max_obs_chars, base.id_key)
    app.state.rolling_env = env
    # Keep app.routes flat, like every existing route in this server. Recent
    # FastAPI versions retain include_router entries as nested router objects.

    @app.post("/rolling/reset", tags=["rolling"])
    def reset(req: RollingResetRequest, x_scorer_token: Annotated[str | None, Header()] = None) -> dict:
        require_scorer(x_scorer_token)
        return run(env.reset, req)

    @app.post("/rolling/step", tags=["rolling"])
    def step(req: StepRequest, x_scorer_token: Annotated[str | None, Header()] = None,
             x_episode_token: Annotated[str | None, Header()] = None,
             authorization: Annotated[str | None, Header()] = None) -> dict:
        privileged = run(env.authorize, req.episode_id, scorer_ok(x_scorer_token),
                         agent_token(x_episode_token, authorization))
        return run(env.step, req.episode_id, req.name, req.arguments, privileged)

    @app.get("/rolling/state/{episode_id}", tags=["rolling"])
    def state(episode_id: str, x_scorer_token: Annotated[str | None, Header()] = None,
              x_episode_token: Annotated[str | None, Header()] = None,
              authorization: Annotated[str | None, Header()] = None) -> dict:
        privileged = run(env.authorize, episode_id, scorer_ok(x_scorer_token), agent_token(x_episode_token, authorization))
        return env.state_view(run(env.load, episode_id), privileged)

    @app.post("/rolling/close", tags=["rolling"])
    def close(req: RollingCloseRequest, x_scorer_token: Annotated[str | None, Header()] = None) -> dict:
        require_scorer(x_scorer_token)
        return run(env.close, req.episode_id, req.reason, req.from_index)

    @app.get("/rolling/score/{episode_id}", tags=["rolling"])
    def score(episode_id: str, x_scorer_token: Annotated[str | None, Header()] = None) -> dict:
        require_scorer(x_scorer_token)
        return run(env.score, episode_id)
