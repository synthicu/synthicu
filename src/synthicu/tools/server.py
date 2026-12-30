"""HTTP server with Synthetic Hospital's envelope.

    GET  /health                      liveness
    GET  /agent/tools                 tool definitions [{name, description, parameters}]
    POST /agent/tools                 call one tool in an episode (session_id = episode id)
    POST /env/reset                   start an episode: a task, or a stay and a clock T     [scorer token]
    GET  /env/current                 the autostart episode's brief (no authentication)
    POST /env/step                    one action; submit_answer ends the episode
    GET  /env/state/{episode_id}      budget, trace and outcome
    POST /env/close                   abandon an episode (reward 0 if not submitted)        [scorer token]
    GET  /score/tasks                 families and the metric each reward is taken from     [scorer token]
    GET  /score/instances             task ids without gold                                 [scorer token]
    POST /score                       score one response, reward in [0, 1]                  [scorer token]
    POST /score/batch                 score up to 256 responses                             [scorer token]

Credentials, as in Synthetic Hospital: the scorer token (header X-Scorer-Token) is held by the
harness or verifier; the per-episode agent token (header X-Episode-Token, or Authorization:
Bearer <token>) lets the policy step its own episode but never see a reward. There is no
/env/oracle route: the server never returns task gold or oracle data.

An episode holds a stay id and a clock T. Every observation comes from synthicu.tools.call_tool
on the StayView at T. Episode state lives in memory. Everything shown about a task (brief,
instances, score responses) comes from TaskItem.public(); gold stays inside the task source.

Opaque ids use the key SYNTHICU_ID_KEY when set, otherwise a random key per process (create_app's
id_key overrides both). A cohort path that also holds oracle data is served but logged as a
warning at start-up. The server needs only visible/, manifest.json and tasks.jsonl. Never give any of them
to an agent: visible/ holds later rows, and tasks.jsonl holds the answers. Agents get only the tools.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import secrets
import tempfile
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from synthicu import LABEL, __version__
from synthicu.record.store import Cohort, StayRecord
from synthicu.record.view import StayView, make_view
from synthicu.tasks.schema import FAMILIES, Response
from synthicu.json_depth import exceeds_json_depth
from synthicu.tasks.score import flag_not_boolean, flag_raised, text_of
from synthicu.tools import schemas as S
from synthicu.tools.common import MIN_KEY_BYTES, ToolError, as_key, id_key_source, iso, process_id_key, to_timestamp
from synthicu.tools.task_source import TaskSource
from synthicu.tools.tools import call_tool

log = logging.getLogger(__name__)

TOKEN_ENV = "SYNTHICU_SCORER_TOKEN"
DEFAULT_BUDGET = 40  # Synthetic Hospital's default
MAX_BUDGET = 500
MAX_OBS_CHARS = 24000
TRUNCATION_MARK = "\n[OUTPUT TRUNCATED]"
SPLIT = "v0"  # reported for tasks without a split:<name> tag
REQUIRED_PUBLIC = ("task_id", "family", "stay_id", "as_of", "prompt", "answer_type")
VIEW_CACHE_SIZE = 128
PUBLIC_TASK_FIELDS = ("task_id", "family", "stay_id", "as_of", "window_start", "prompt", "answer_type")

FAMILY_NOTES = {
    "latest_value": "latest charted value at T",
    "score_at_time": "codified score or derived value at T",
    "first_time": "first time a criterion was met up to T",
    "update": "newly visible results between S and T that change a criterion",
    "pending": "tests ordered and not resulted at T",
    "trend": "change in an item over a window",
    "revision": "a window's fluid balance as recorded at two times",
    "allergy": "drug allergy labels recorded on the chart at T",
    "medication": "what the drug chart shows at T: prescriptions, doses given, infusions and due doses",
}

INSTRUCTIONS = """You are reading the chart of one adult intensive care stay in a synthetic electronic health record. Synthetic data. Clinician-designed.

The chart is shown as it stood at the episode clock (as_of). You see only what had been recorded by then; later entries do not exist for you, and a tool asked for a window that ends after as_of returns an error.

Times are ISO 8601 UTC. Every entry has an event_time (when it happened, was measured or was drawn) and an available_time (when it became visible in the chart). Results can arrive late, be amended or corrected, or be marked entered in error, and laboratory comments (for example "Haemolysed") matter. Use include_history to see earlier versions. Tools return chart data and plain fluid totals; they compute no scores.

Each tool call, your answer included, costs one action from your budget of {budget}. Finish by calling {submit_tool} with your answer before the budget is spent. """ + S.FLAG_GUIDANCE


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class ResetRequest(BaseModel):
    gt_id: str | int | None = Field(default=None, description="Task id to play (Synthetic Hospital's name); task_id is an alias")
    task_id: str | None = Field(default=None, description="Task id to play")
    task: str | None = Field(default=None, description="Task family; required when sampling, checked when a task id is given")
    split: str | None = Field(default=None, description="Sampling pool (a task's split:<name> tag); default train, "
                                                        "or every split when the family has no train task")
    seed: int | None = Field(default=None, description="Sampling seed; defaults to the configured run seed or a fresh seed returned in the reply")
    budget: int | None = Field(default=None, ge=1, le=MAX_BUDGET, description=f"Action budget (default {DEFAULT_BUDGET})")
    stay_id: str | None = Field(default=None, description="Free exploration without a task: the stay to open")
    as_of: str | None = Field(default=None, description="Free exploration: the clock T, ISO 8601 UTC")


class StepRequest(BaseModel):
    episode_id: str
    name: str = Field(..., description="Tool name")
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolCallRequest(BaseModel):
    session_id: str = Field(default="", description="The episode id from /env/reset")
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class EpisodeRef(BaseModel):
    episode_id: str


class ScoreRequest(BaseModel):
    gt_id: str | int | None = Field(default=None, description="Task id (task_id is an alias)")
    task_id: str | None = None
    prediction: dict[str, Any] = Field(default_factory=dict, description="{answer, boundary_flag, note}")
    task: str | None = Field(default=None, description="Optional; must match the task's family")
    reward_metric: str | None = Field(default=None, description="Accepted for compatibility; the task source decides")


class ScoreBatchRequest(BaseModel):
    items: list[ScoreRequest] = Field(..., max_length=256)


# ---------------------------------------------------------------------------
# Environment state
# ---------------------------------------------------------------------------


class EpisodeError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def render(obs: Any, limit: int) -> str:
    text = json.dumps(obs, separators=(",", ":"), ensure_ascii=False, default=str)
    if len(text) > limit:
        text = text[:limit] + TRUNCATION_MARK
    return text


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


MAX_ARGUMENT_DEPTH = 32  # every valid call nests under 6 levels


def argument_problem(value: Any, *, finite: bool = True) -> str | None:
    """Why tool arguments cannot be kept, copied or sent back as JSON, or None when they can.

    Refused: nesting deeper than MAX_ARGUMENT_DEPTH, a string or key that is not valid UTF-8 (a lone
    surrogate) and, with finite, a number that is NaN or infinite. Walks without recursion."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeEncodeError:
                return "arguments must be valid UTF-8 text"
        elif isinstance(item, float):
            if finite and not math.isfinite(item):
                return "arguments must not hold NaN or infinite numbers"
        elif isinstance(item, (dict, list)):
            if depth > MAX_ARGUMENT_DEPTH:
                return f"arguments must not be nested more than {MAX_ARGUMENT_DEPTH} levels deep"
            if isinstance(item, dict):
                stack.extend((k, depth) for k in item)
                stack.extend((v, depth + 1) for v in item.values())
            else:
                stack.extend((v, depth + 1) for v in item)
    return None


def safe_trace(trace: list, *, finite: bool = True) -> list:
    """The trace as stored, except that arguments that cannot be sent back as JSON are left out."""
    if not any(isinstance(e, dict) and "arguments" in e and argument_problem(e["arguments"], finite=finite) for e in trace):
        return trace
    return [{k: v for k, v in e.items() if k != "arguments"}
            if isinstance(e, dict) and "arguments" in e and argument_problem(e["arguments"], finite=finite) else e for e in trace]


class _BoundedJsonRoute(APIRoute):
    """Refuse JSON request bodies nested deeper than MAX_JSON_DEPTH on every Python version."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            body = await request.body()
            if body and exceeds_json_depth(body):
                return JSONResponse(status_code=400, content={"detail": "There was an error parsing the body"})
            return await original(request)

        return handler


async def validation_error(request, exc: RequestValidationError):
    """FastAPI's 422, except that an error whose input cannot be sent as JSON (NaN, an infinite number, deep
    nesting or invalid UTF-8) is answered without its input and context instead of failing with 500."""
    try:
        detail = jsonable_encoder(exc.errors())
        json.dumps(detail, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, RecursionError, UnicodeEncodeError):
        def part(x):
            return x if isinstance(x, int) or (isinstance(x, str) and argument_problem(x) is None) else "?"
        detail = [{"type": str(e.get("type")), "loc": [part(x) for x in e.get("loc", ())], "msg": str(e.get("msg"))}
                  for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})
    return await request_validation_exception_handler(request, exc)


def check_tool_name(name: str) -> None:
    """Refuse a tool name that is not valid UTF-8 before anything is stored or an action is used."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise EpisodeError(422, "tool name must be valid UTF-8 text") from exc


def refused_call(name: str, stay_id: str, as_of: pd.Timestamp, problem: str) -> dict:
    """The tool error for arguments that argument_problem refuses, in call_tool's error form."""
    return {"error": problem, "tool": name, "stay_id": stay_id, "as_of": iso(as_of), "label": LABEL}


class Environment:
    """Episodes over one cohort. Thread-safe; all state in memory."""

    def __init__(self, cohort: Cohort, task_source: TaskSource | None, default_budget: int, max_obs_chars: int,
                 id_key: bytes | None = None, *, seed: int | None = None):
        self.cohort = cohort
        self.task_source = task_source
        self.id_key = id_key  # None: SYNTHICU_ID_KEY or the process key (tools.common)
        self.seed = seed
        self._splits: dict[str, str] = {}
        self._patients: dict[str, tuple] = {}  # stay: (a time at which the chart shows its patient id, the id)
        self.default_budget = default_budget
        self.max_obs_chars = max_obs_chars
        self.stay_ids = set(cohort.stay_ids())
        self.episodes: dict[str, dict] = {}
        self.autostart_id: str | None = None
        self._lock = threading.RLock()  # guards the episode and view dicts
        self._ep_locks: dict[str, threading.Lock] = {}  # one per episode: steps of one episode run in order
        self._views: OrderedDict[tuple[str, pd.Timestamp], StayView] = OrderedDict()

    # -- views ---------------------------------------------------------------
    def view(self, stay_id: str, as_of: pd.Timestamp) -> StayView:
        key = (stay_id, as_of)
        with self._lock:
            if key in self._views:
                self._views.move_to_end(key)
                return self._views[key]
        v = make_view(self.cohort.stay(stay_id), as_of)
        with self._lock:
            self._views[key] = v
            while len(self._views) > VIEW_CACHE_SIZE:
                self._views.popitem(last=False)
        return v

    def patient_id(self, stay_id: str, as_of: pd.Timestamp) -> str | None:
        # The list of questions asks this once for each question, so without an open chart only the one table is cut.
        with self._lock:
            since, pid = self._patients.get(stay_id, (None, None))
            view = self._views.get((stay_id, as_of))
        if since is not None and as_of >= since:  # an id once on the chart stays on it
            return pid
        if view is None:
            rows = self.cohort.tables["patients"]
            rows = rows[rows["stay_id"] == stay_id].reset_index(drop=True)
            view = make_view(StayRecord(stay_id, {"patients": rows}), as_of)
        pats = view.table("patients")
        if pats.empty or pd.isna(pats["patient_id"].iloc[0]):
            return None
        self._patients[stay_id] = (as_of, str(pats["patient_id"].iloc[0]))
        return self._patients[stay_id][1]

    # -- tasks -----------------------------------------------------------------
    def _source(self) -> TaskSource:
        if self.task_source is None:
            raise EpisodeError(503, "no task source is configured; reset with stay_id and as_of to explore a stay")
        return self.task_source

    def public(self, task_id: str) -> dict:
        """The agent-visible part of a task, TaskItem.public(). The only way the server reads a task."""
        try:
            item = self._source().get_task(task_id)
        except KeyError as exc:  # TaskNotFound is a KeyError
            raise EpisodeError(404, f"task {task_id!r} not found") from exc
        pub = item.public()
        missing = [k for k in REQUIRED_PUBLIC if pub.get(k) is None]
        if missing:
            raise EpisodeError(500, f"task {task_id!r}: public() lacks {missing}")
        return pub

    @staticmethod
    def split_of(pub: dict) -> str:
        """The task's split from its public split:<name> tag; SPLIT when it has none."""
        for t in pub.get("tags") or []:
            if isinstance(t, str) and t.startswith("split:"):
                return t.split(":", 1)[1]
        return SPLIT

    def task_split(self, task_id: str) -> str:
        with self._lock:
            if task_id in self._splits:
                return self._splits[task_id]
        sp = self.split_of(self.public(task_id))
        with self._lock:
            self._splits[task_id] = sp
        return sp

    def task_ids(self, family: str | None, split: str | None) -> list[str]:
        ids = sorted(self._source().task_ids(family))
        return ids if split is None else [t for t in ids if self.task_split(t) == split]

    def _sampling_seed(self, seed: int | None) -> int:
        seed = self.seed if seed is None else seed
        # Stay within the exact integer range of JSON clients using JavaScript.
        return secrets.randbits(53) if seed is None else seed

    def sample(self, family: str | None, split: str | None, seed: int | None) -> str:
        """Seeded choice of a task. Without split: the train split, as Synthetic Hospital samples, or every
        split when the family has no train task. Without a request or run seed, draw a fresh seed."""
        pool = self.task_ids(family, split if split is not None else "train")
        if not pool and split is None:
            pool = self.task_ids(family, None)
        if not pool:
            what = " ".join(x for x in (f"of family {family}" if family else "", f"in split {split}" if split else "") if x)
            raise EpisodeError(404, f"no tasks {what}".strip())
        return random.Random(self._sampling_seed(seed)).choice(pool)

    @staticmethod
    def brief_fields(pub: dict) -> dict:
        return {k: pub.get(k) for k in PUBLIC_TASK_FIELDS}

    # -- episodes ----------------------------------------------------------------
    def reset(self, req: ResetRequest) -> dict:
        task_id = req.task_id if req.task_id is not None else (str(req.gt_id) if req.gt_id is not None else None)
        sampling_seed = None
        budget = req.budget or self.default_budget
        if task_id is None and req.task is None and req.stay_id is None:
            raise EpisodeError(422, "give gt_id (or task_id), or task (with optional seed) to sample one, or stay_id and as_of")
        if task_id is not None or req.task is not None:
            if req.task is not None and req.task not in FAMILIES:
                raise EpisodeError(422, f"unknown task family {req.task!r}; one of {list(FAMILIES)}")
            if task_id is None:
                sampling_seed = self._sampling_seed(req.seed)
                task_id = self.sample(req.task, req.split, sampling_seed)
            pub = self.public(task_id)
            if req.task is not None and req.task != pub["family"]:
                raise EpisodeError(422, f"task {task_id!r} belongs to family {pub['family']!r}, not {req.task!r}")
            stay_id, as_of_raw, answer_type = str(pub["stay_id"]), pub["as_of"], pub["answer_type"]
            public, split = self.brief_fields(pub), self.split_of(pub)
        else:
            if req.as_of is None:
                raise EpisodeError(422, "free exploration needs as_of with stay_id")
            stay_id, as_of_raw, public, answer_type, split = req.stay_id, req.as_of, None, None, SPLIT
        if stay_id not in self.stay_ids:
            raise EpisodeError(404, f"stay {stay_id!r} is not in this cohort")
        try:
            as_of = to_timestamp(as_of_raw)
        except ToolError as exc:
            raise EpisodeError(422, str(exc)) from exc
        stay = self.cohort.stay(stay_id)
        if as_of < stay.admit_time:
            # The admission time comes from the full record and can be hidden at as_of, so the error never names it.
            raise EpisodeError(422, f"as_of {iso(as_of)} is before the stay's admission")
        self.view(stay_id, as_of).prewarm()
        instructions = INSTRUCTIONS.format(budget=budget, submit_tool=S.SUBMIT_TOOL)
        intro = self._intro(stay_id, as_of, public)
        task_inputs = {"stay_id": stay_id, "as_of": iso(as_of), **({k: v for k, v in public.items() if k not in ("stay_id", "as_of")} if public else {})}
        if public and public.get("window_start"):
            task_inputs["window_start"] = iso(to_timestamp(public["window_start"]))
        ep = {
            "episode_id": str(uuid.uuid4()),
            "agent_token": secrets.token_urlsafe(24),
            "gt_id": task_id,
            "seed": sampling_seed,
            "task": public["family"] if public else "explore",
            "split": split,
            "variant": None,
            "patient_id": self.patient_id(stay_id, as_of),
            "encounter_id": stay_id,
            "stay_id": stay_id,
            "as_of": as_of,
            "budget": budget,
            "steps": 0,
            "done": False,
            "submitted": False,
            "reward": None,
            "metrics": None,
            "trace": [],
            "created_at": _now(),
            "brief": {
                "instructions": instructions,
                "intro": intro,
                "task_inputs": task_inputs,
                "tools": S.function_schemas(answer_type),
            },
        }
        with self._lock:
            self.episodes[ep["episode_id"]] = ep
            self._ep_locks[ep["episode_id"]] = threading.Lock()
        return self.reset_view(ep)

    @staticmethod
    def _intro(stay_id: str, as_of: pd.Timestamp, public: dict | None) -> str:
        head = f"Stay {stay_id}. The chart is shown as of {iso(as_of)}."
        if public is None:
            return head + f" No task is attached to this episode: explore the chart. {S.SUBMIT_TOOL} ends the episode without a score."
        parts = [head]
        if public.get("window_start"):
            parts.append(f"Window start: {iso(to_timestamp(public['window_start']))}.")
        parts.append(str(public.get("prompt") or "").strip())
        parts.append(f"Answer type: {public.get('answer_type')}.")
        return " ".join(p for p in parts if p)

    @staticmethod
    def reset_view(ep: dict) -> dict:
        """The agent-facing brief, with a replay seed when a task was sampled."""
        return {
            "episode_id": ep["episode_id"],
            "agent_token": ep["agent_token"],
            "gt_id": ep["gt_id"],
            **({"seed": ep["seed"]} if ep.get("seed") is not None else {}),
            "task": ep["task"],
            "split": ep["split"],
            "variant": ep["variant"],
            "patient_id": ep["patient_id"],
            "encounter_id": ep["encounter_id"],
            "budget": ep["budget"],
            "remaining": max(ep["budget"] - ep["steps"], 0),
            "submit_tool": S.SUBMIT_TOOL,
            "instructions": ep["brief"]["instructions"],
            "intro": ep["brief"]["intro"],
            "task_inputs": ep["brief"]["task_inputs"],
            "tools": ep["brief"]["tools"],
        }

    def load(self, episode_id: str) -> dict:
        with self._lock:
            ep = self.episodes.get(episode_id)
        if ep is None:
            raise EpisodeError(404, f"episode {episode_id} not found")
        return ep

    def authorize(self, episode_id: str, scorer_ok: bool, agent_token: str | None) -> bool:
        """True for a privileged (scorer) caller, False for this episode's agent; else 401."""
        if scorer_ok:
            return True
        if agent_token and agent_token.isascii():  # compare_digest requires ASCII text
            ep = self.load(episode_id)
            if secrets.compare_digest(agent_token, ep["agent_token"]):
                return False
        raise EpisodeError(401, "missing or invalid X-Scorer-Token / X-Episode-Token")

    def _score_response(self, task_id: str, answer: Any, raw_flag: Any, note: Any) -> tuple[float, dict]:
        """Reward and metrics for one answer, the same way for submit_answer and for POST /score. The flag is read
        by synthicu.tasks.score.flag_raised: only the boolean true raises it. Null, a missing key and every value
        that is not a boolean are "not raised" and the answer is still scored; a value that is neither a boolean
        nor null is recorded as flag_not_boolean."""
        resp = Response(task_id=task_id, answer=answer, boundary_flag=flag_raised(raw_flag), note=text_of(note or ""))
        result = self._source().score(task_id, resp)
        reward = max(0.0, min(1.0, float(result.get("reward", 0.0))))
        metrics = dict(result.get("metrics", {}))
        metrics.setdefault("reward_metric", result.get("reward_metric", "task_score"))
        if flag_not_boolean(raw_flag):
            metrics["flag_not_boolean"] = True
        return reward, metrics

    def _score(self, ep: dict, arguments: dict) -> tuple[float, dict, bool]:
        # boundary_flag and note are not checked against the schema: each is read as every scoring path reads it
        # (the flag by flag_raised; the note, which plays no part in the score, is turned into text). The
        # other arguments are checked: a missing or mistyped answer or an unknown argument makes the call malformed.
        checked = {k: v for k, v in arguments.items() if k not in ("boundary_flag", "note")} if isinstance(arguments, dict) else arguments
        malformed = not isinstance(arguments, dict) or "answer" not in arguments or bool(S.validate_args(S.SUBMIT_TOOL, checked))
        if ep["gt_id"] is None:
            return 0.0, {"scored": False, "reason": "episode has no task"}, malformed
        if malformed:
            return 0.0, {"malformed": True}, True
        reward, metrics = self._score_response(ep["gt_id"], arguments.get("answer"), arguments.get("boundary_flag"), arguments.get("note"))
        return reward, metrics, False

    def _episode_lock(self, episode_id: str) -> threading.Lock:
        self.load(episode_id)  # 404 for an unknown episode
        with self._lock:
            return self._ep_locks[episode_id]

    def step(self, episode_id: str, name: str, arguments: dict | None, privileged: bool) -> dict:
        check_tool_name(name)
        # Per-episode lock: steps of one episode run in order; different episodes run in parallel.
        with self._episode_lock(episode_id):
            ep = self.load(episode_id)
            if ep["done"]:
                raise EpisodeError(409, "episode is finished; call reset")
            remaining = ep["budget"] - ep["steps"]
            base = {"episode_id": episode_id, "tool_name": name, "reward": 0.0, "done": False}
            arguments = arguments or {}

            if name == S.SUBMIT_TOOL:
                reward, metrics, malformed = self._score(ep, arguments)
                scored = ep["gt_id"] is not None
                ep.update({"done": True, "submitted": True, "steps": ep["steps"] + 1,
                           "reward": reward if scored else None, "metrics": metrics})
                ep["trace"].append({"step": ep["steps"], "tool_name": name, "submitted": True,
                                    "forced": remaining <= 0, "malformed": malformed})
                obs = {"status": "submitted", "malformed": malformed}
                info = {"forced": remaining <= 0, "malformed": malformed, "steps": ep["steps"]}
                if privileged:
                    info.update({"reward_metric": metrics.get("reward_metric"), "metrics": metrics})
                return {**base, "step": ep["steps"], "observation": obs, "observation_text": render(obs, self.max_obs_chars),
                        "remaining": max(remaining - 1, 0), "reward": (reward if scored else None) if privileged else None,
                        "done": True, "info": info}

            problem = argument_problem(arguments)
            if remaining <= 0:
                obs = {"error": f"Action budget of {ep['budget']} spent. Only {S.SUBMIT_TOOL} is accepted now; submit your best answer."}
            else:
                if problem is None:
                    view = self.view(ep["stay_id"], ep["as_of"])
                    obs = call_tool(view, name, arguments, id_key=self.id_key)
                else:  # refused like any bad call: it costs one action and its arguments are not kept
                    obs = refused_call(name, ep["stay_id"], ep["as_of"], problem)
                ep["steps"] += 1
                remaining -= 1
            kept = {"arguments": arguments} if problem is None else {}
            ep["trace"].append({"step": ep["steps"], "tool_name": name, **kept,
                                "error": obs.get("error") if isinstance(obs, dict) else None})
            return {**base, "step": ep["steps"], "observation": obs, "observation_text": render(obs, self.max_obs_chars),
                    "remaining": remaining, "info": {"steps": ep["steps"]}}

    def close(self, episode_id: str) -> dict:
        with self._episode_lock(episode_id):
            ep = self.load(episode_id)
            if not ep["done"]:
                ep["done"] = True
                ep["reward"] = 0.0 if ep["gt_id"] is not None else None
            return self.state_view(ep)

    @staticmethod
    def state_view(ep: dict, privileged: bool = True) -> dict:
        view = {k: ep[k] for k in ("episode_id", "gt_id", "task", "split", "patient_id", "encounter_id",
                                   "budget", "steps", "done", "submitted", "reward", "trace", "created_at")}
        view["trace"] = safe_trace(ep["trace"])
        view["stay_id"] = ep["stay_id"]
        view["as_of"] = iso(ep["as_of"])
        if not privileged:
            view["reward"] = None
        return view

    def score_one(self, req: ScoreRequest) -> dict:
        task_id = req.task_id if req.task_id is not None else (str(req.gt_id) if req.gt_id is not None else None)
        if task_id is None:
            raise EpisodeError(422, "give gt_id (or task_id)")
        pub = self.public(task_id)
        if req.task is not None and req.task != pub["family"]:
            raise EpisodeError(422, f"task {task_id!r} belongs to family {pub['family']!r}, not {req.task!r}")
        stay_id = str(pub["stay_id"])
        pred = req.prediction or {}
        if "answer" not in pred:  # the one way a prediction is malformed here; the flag and the note never make it so
            reward, metrics = 0.0, {"malformed": True, "reward_metric": "task_score"}
        else:
            reward, metrics = self._score_response(task_id, pred.get("answer"), pred.get("boundary_flag"), pred.get("note"))
        return {
            "gt_id": task_id,
            "task": pub["family"],
            "split": self.split_of(pub),
            "patient_id": self.patient_id(stay_id, to_timestamp(pub["as_of"])) if stay_id in self.stay_ids else None,
            "encounter_id": stay_id,
            "variant": None,
            "reward": reward,
            "reward_metric": metrics.get("reward_metric", "task_score"),
            "metrics": metrics,
        }


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


def _load_cohort(cohort_path: Any) -> Cohort:
    if isinstance(cohort_path, Cohort):
        return cohort_path
    path = Path(cohort_path)
    if not (path / "visible").is_dir():
        raise FileNotFoundError(f"no cohort at {path} (expected {path / 'visible'})")
    return Cohort.load(path)


def oracle_paths(cohort_path: Any) -> list[Path]:
    """Oracle folders and files under a cohort directory (names only; nothing is read).

    The server never reads them, but a harness that mounts the cohort folder for an agent with file
    access would expose them. Symlinks are not followed.
    """
    if isinstance(cohort_path, Cohort):
        return []
    root = Path(cohort_path)
    hits: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        for d in sorted(dirnames):
            if d == "oracle" or d.startswith("oracle_"):
                hits.append(Path(dirpath) / d)
        dirnames[:] = [d for d in dirnames if not (d == "oracle" or d.startswith("oracle_"))]
        hits += [Path(dirpath) / f for f in sorted(filenames) if f.startswith("oracle_")]
    return hits


def create_app(
    cohort_path: Any,
    scorer_token: str | None = None,
    task_source: TaskSource | None = None,
    *,
    default_budget: int = DEFAULT_BUDGET,
    max_obs_chars: int = MAX_OBS_CHARS,
    autostart: dict | None = None,
    id_key: str | bytes | None = None,
    env_current: bool = True,
    seed: int | None = None,
) -> FastAPI:
    """Build the app over one cohort.

    cohort_path: a cohort directory (with visible/*.parquet) or a Cohort object. The server needs only
    visible/, manifest.json and tasks.jsonl. Never give any of them to an agent: visible/ holds later
    rows, and tasks.jsonl holds the answers. Oracle data found under the path is logged as a warning.
    scorer_token: the X-Scorer-Token secret; None reads SYNTHICU_SCORER_TOKEN; an empty token disables
    every scorer-guarded endpoint (503), as in Synthetic Hospital.
    task_source: where tasks come from (synthicu.tools.task_source.TaskSource); None allows only
    free-exploration episodes.
    autostart: a reset request (for example {"task_id": "..."}) started at creation and served by
    GET /env/current without authentication (one episode per container, as in Harbor tasks).
    id_key: the secret for opaque ids; None uses SYNTHICU_ID_KEY, else a random key per process.
    The effective key is fixed at app creation and short keys produce a warning.
    seed: the run's task-sampling seed when a reset request does not supply one.
    Without either seed, each sampling reset draws and returns a fresh seed for replay.
    env_current: False removes GET /env/current, which hands the autostart episode's agent token to
    any caller (Synthetic Hospital's behaviour).
    """
    cohort = _load_cohort(cohort_path)
    token = scorer_token if scorer_token is not None else os.environ.get(TOKEN_ENV, "")
    found = oracle_paths(cohort_path)
    if found:
        shown = ", ".join(str(p) for p in found[:5]) + (f" and {len(found) - 5} more" if len(found) > 5 else "")
        log.warning(
            "ORACLE DATA INSIDE THE COHORT PATH: %s. The server never reads it, but anything that mounts %s for an "
            "agent exposes hidden state and outcomes. The server needs only visible/, manifest.json and tasks.jsonl. "
            "Never give any of them to an agent: visible/ holds later rows, and tasks.jsonl holds the answers.",
            shown, cohort_path,
        )
    key = as_key(id_key) if id_key is not None else process_id_key()
    if id_key is not None and len(key) < MIN_KEY_BYTES:
        log.warning("The supplied id key is shorter than %d bytes; use a longer random key", MIN_KEY_BYTES)
    env = Environment(cohort, task_source, default_budget, max_obs_chars, key, seed=seed)
    log.info("opaque ids: HMAC-SHA256 with the key from %s", id_key_source(id_key))

    app = FastAPI(
        title="Synthetic ICU EHR",
        description="Synthetic ICU stays served as of a clock time. Synthetic data. Clinician-designed.",
        version=__version__,
    )
    app.router.route_class = _BoundedJsonRoute
    app.state.env = env
    app.add_exception_handler(RequestValidationError, validation_error)

    def scorer_ok(x_scorer_token: str | None) -> bool:
        return bool(token and x_scorer_token and x_scorer_token.isascii()
                    and secrets.compare_digest(x_scorer_token.encode(), token.encode()))

    def require_scorer(x_scorer_token: str | None) -> None:
        if not token:
            raise HTTPException(503, f"scorer endpoints disabled ({TOKEN_ENV} is empty)")
        if not scorer_ok(x_scorer_token):
            raise HTTPException(401, "missing or invalid X-Scorer-Token")

    def agent_token(x_episode_token: str | None, authorization: str | None) -> str | None:
        if x_episode_token:
            return x_episode_token
        if authorization and authorization.lower().startswith("bearer "):
            return authorization[7:].strip()
        return None

    def run(fn, *a):
        try:
            return fn(*a)
        except EpisodeError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    if autostart is not None:
        view = env.reset(ResetRequest(**autostart))
        env.autostart_id = view["episode_id"]
        log.info("autostart episode %s (stay %s)", view["episode_id"], view["encounter_id"])

    @app.get("/health")
    def health():
        return {"status": "ok", "label": LABEL, "stays": len(env.stay_ids), "tasks": env.task_source is not None,
                "scorer": bool(token)}

    @app.get("/agent/tools")
    def get_tools():
        return S.tool_definitions(include_submit=True)

    @app.post("/agent/tools")
    def execute_tool(req: ToolCallRequest,
                     x_scorer_token: str | None = Header(default=None),
                     x_episode_token: str | None = Header(default=None),
                     authorization: str | None = Header(default=None)):
        run(check_tool_name, req.tool_name)
        if req.tool_name not in S.TOOL_NAMES and req.tool_name != S.SUBMIT_TOOL:
            raise HTTPException(400, f"Unknown tool: {req.tool_name}")
        if not req.session_id:
            raise HTTPException(400, "session_id is required: pass the episode_id from /env/reset")
        run(env.authorize, req.session_id, scorer_ok(x_scorer_token), agent_token(x_episode_token, authorization))
        out = run(env.step, req.session_id, req.tool_name, req.arguments, False)
        ep = run(env.load, req.session_id)
        return {
            "session_id": req.session_id,
            "tool_name": req.tool_name,
            "result": out["observation"],
            "api_call_count": ep["steps"],
            "remaining_calls": max(ep["budget"] - ep["steps"], 0),
        }

    @app.post("/env/reset")
    def env_reset(req: ResetRequest, x_scorer_token: str | None = Header(default=None)):
        require_scorer(x_scorer_token)
        return run(env.reset, req)

    if env_current:
        @app.get("/env/current")
        def env_current_route():
            """The autostart episode's brief, agent token included, without authentication (as in Synthetic
            Hospital: a container started for one episode is that episode's agent). Never the reward or gold."""
            if env.autostart_id is None:
                raise HTTPException(404, "no autostart episode")
            return env.reset_view(run(env.load, env.autostart_id))

    @app.post("/env/step")
    def env_step(req: StepRequest,
                 x_scorer_token: str | None = Header(default=None),
                 x_episode_token: str | None = Header(default=None),
                 authorization: str | None = Header(default=None)):
        privileged = run(env.authorize, req.episode_id, scorer_ok(x_scorer_token), agent_token(x_episode_token, authorization))
        return run(env.step, req.episode_id, req.name, req.arguments, privileged)

    @app.get("/env/state/{episode_id}")
    def env_state(episode_id: str,
                  x_scorer_token: str | None = Header(default=None),
                  x_episode_token: str | None = Header(default=None),
                  authorization: str | None = Header(default=None)):
        privileged = run(env.authorize, episode_id, scorer_ok(x_scorer_token), agent_token(x_episode_token, authorization))
        return env.state_view(run(env.load, episode_id), privileged=privileged)

    @app.post("/env/close")
    def env_close(req: EpisodeRef, x_scorer_token: str | None = Header(default=None)):
        require_scorer(x_scorer_token)
        return run(env.close, req.episode_id)

    @app.get("/score/tasks")
    def score_tasks(x_scorer_token: str | None = Header(default=None)):
        require_scorer(x_scorer_token)
        return [{"task": f, "reward_metric": "task_score", "note": FAMILY_NOTES.get(f)} for f in FAMILIES]

    @app.get("/score/instances")
    def score_instances(task: str | None = Query(default=None), split: str | None = Query(default=None),
                        limit: int | None = Query(default=None, ge=1), offset: int = Query(default=0, ge=0),
                        x_scorer_token: str | None = Header(default=None)):
        require_scorer(x_scorer_token)
        if task is not None and task not in FAMILIES:
            raise HTTPException(422, f"unknown task family {task!r}; one of {list(FAMILIES)}")
        ids = run(env.task_ids, task, split)[offset:][:limit]
        out = []
        for tid in ids:
            pub = run(env.public, tid)
            sid = str(pub["stay_id"])
            out.append({"gt_id": tid, "task": pub["family"], "split": env.split_of(pub),
                        "patient_id": env.patient_id(sid, to_timestamp(pub["as_of"])) if sid in env.stay_ids else None,
                        "encounter_id": sid, "as_of": iso(to_timestamp(pub["as_of"])), "answer_type": pub["answer_type"]})
        return out

    @app.post("/score")
    def score(req: ScoreRequest, x_scorer_token: str | None = Header(default=None)):
        require_scorer(x_scorer_token)
        return run(env.score_one, req)

    @app.post("/score/batch")
    def score_batch(req: ScoreBatchRequest, x_scorer_token: str | None = Header(default=None)):
        require_scorer(x_scorer_token)
        items = []
        for it in req.items:
            tid = it.task_id if it.task_id is not None else (str(it.gt_id) if it.gt_id is not None else None)
            try:
                items.append({"gt_id": tid, "ok": True, "result": env.score_one(it), "error": None})
            except EpisodeError as exc:
                items.append({"gt_id": tid, "ok": False, "result": None, "error": exc.detail})
        return {"items": items}

    from synthicu.tools.rolling import install_routes

    install_routes(app, env, require_scorer, scorer_ok, agent_token, run)
    return app


def _default_task_source(cohort_path: Any) -> TaskSource | None:
    """The tasks module's source for a cohort, when that module provides one (plug-in point)."""
    try:
        from synthicu.tasks import source as task_source_module  # type: ignore[attr-defined]
    except ImportError:
        return None
    loader = getattr(task_source_module, "load_task_source", None)
    return loader(cohort_path) if loader is not None else None


def serve(cohort_path: Any, host: str = "127.0.0.1", port: int = 8000, scorer_token: str | None = None,
          task_source: TaskSource | None = None, id_key: str | bytes | None = None, env_current: bool = True,
          *, seed: int | None = None) -> None:
    """Run uvicorn. Save a generated scorer token in a new owner-only file."""
    import uvicorn

    token = scorer_token if scorer_token is not None else os.environ.get(TOKEN_ENV, "")
    if not token:
        token = secrets.token_urlsafe(24)
        # mkstemp creates exclusively with mode 0600, without a permissive
        # creation window or following a pre-existing file/symlink. Keep the
        # credential out of both console streams.
        descriptor, name = tempfile.mkstemp(prefix="synthicu-scorer-", suffix=".token")
        path = Path(name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
                os.fchmod(fh.fileno(), 0o600)
                fh.write(token + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        print(f"Scorer token file: {path}")
    if task_source is None:
        task_source = _default_task_source(cohort_path)
    if not logging.getLogger().handlers:  # make the start-up warnings visible on the console
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(name)s: %(message)s")
    app = create_app(cohort_path, scorer_token=token, task_source=task_source, id_key=id_key,
                     env_current=env_current, seed=seed)
    print(f"Synthetic ICU EHR server on http://{host}:{port} ({LABEL})")
    uvicorn.run(app, host=host, port=port)
