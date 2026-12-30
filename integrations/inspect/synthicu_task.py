"""Inspect adapter for the SynthICU public practice evaluator.

Synthetic data. Clinician-designed.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import stat
from tempfile import TemporaryDirectory
from pathlib import Path
import secrets
from weakref import WeakValueDictionary

from fastapi.testclient import TestClient
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import ChatMessageTool, ChatMessageUser, ModelOutput, get_model
from inspect_ai.scorer import Score, mean, scorer
from inspect_ai.solver import solver
from inspect_ai.tool import ToolCall, ToolInfo
from inspect_ai.util import LimitExceededError

from synthicu.runner.observations import ObservationLimitError, observation_text

SUBMIT = "submit_answer"
LABEL = "Synthetic data. Clinician-designed."
_RELEASE_ROOT = Path(__file__).resolve().parents[2]
_HARNESSES = WeakValueDictionary()  # Registry arguments must not contain runtime credentials or app objects.


class Harness:
    """Trusted, in-process ASGI client; there is no listening socket."""

    def __init__(self, app, scorer_token, *, _snapshot=None):
        self._snapshot = _snapshot  # Keep the private verified copy alive for the ASGI app.
        self.app = app
        self._scorer_token = scorer_token

    def _request(self, method, route, **kwargs):
        # Short-lived clients allow parallel Inspect samples without sharing
        # HTTP session state. The harness itself owns its locked episodes.
        with TestClient(self.app) as client:
            reply = client.request(method, route, **kwargs)
            if not reply.is_success:
                raise RuntimeError(f"SynthICU {route} returned HTTP {reply.status_code}")
            return reply.json()

    def instances(self, family, split, limit):
        filters = {k: v for k, v in {"task": family, "split": split}.items() if v}
        return self._request("GET", "/score/instances", params={**filters, "limit": limit},
                             headers={"X-Scorer-Token": self._scorer_token})

    def reset(self, task_id, budget):
        return self._request("POST", "/env/reset", json={"task_id": task_id, "budget": budget},
                             headers={"X-Scorer-Token": self._scorer_token})

    def step(self, episode, token, name, args):
        return self._request("POST", "/env/step",
                             json={"episode_id": episode, "name": name, "arguments": args},
                             headers={"X-Episode-Token": token})

    def close(self, episode):
        return self._request("POST", "/env/close", json={"episode_id": episode},
                             headers={"X-Scorer-Token": self._scorer_token})


def _scripted_output(turn):
    """Offline wiring check, deliberately not a competitive baseline."""
    if turn == 0:
        name, args = "get_stay_summary", {}
    else:
        name, args = SUBMIT, {"answer": "unknown", "boundary_flag": False}
    output = ModelOutput.from_content("scripted/synthicu", "")
    output.message.tool_calls = [ToolCall(id=f"script-{turn}", function=name, arguments=args)]
    return output


def _inspect_tools(definitions):
    """Translate the public /env/reset function-calling envelope to Inspect ToolInfo."""
    if not isinstance(definitions, list):
        raise ValueError("Expected a list of harness tool definitions")
    tools, names = [], set()
    for envelope in definitions:
        if (not isinstance(envelope, dict) or set(envelope) != {"type", "function"}
                or envelope["type"] != "function" or not isinstance(envelope["function"], dict)):
            raise ValueError("Invalid harness function envelope")
        definition = envelope["function"]
        if set(definition) != {"name", "description", "parameters"}:
            raise ValueError("Invalid harness function fields")
        name, description, parameters = (definition[k] for k in ("name", "description", "parameters"))
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
                or name in names or not isinstance(description, str) or not description.strip()
                or not isinstance(parameters, dict) or parameters.get("type") != "object"
                or not isinstance(parameters.get("properties"), dict)
                or set(parameters) - {"type", "properties", "required", "additionalProperties"}):
            raise ValueError("Invalid or duplicate harness function definition")
        properties, required = parameters["properties"], parameters.get("required", [])
        if (any(not isinstance(k, str) or not isinstance(v, dict) for k, v in properties.items())
                or not isinstance(required, list)
                or any(not isinstance(k, str) or k not in properties for k in required)
                or len(required) != len(set(required))
                or not isinstance(parameters.get("additionalProperties", True), (bool, dict))):
            raise ValueError("Invalid harness function parameter schema")
        tools.append(ToolInfo(name=name, description=description, parameters=parameters))
        names.add(name)
    if SUBMIT not in names:
        raise ValueError("Harness did not offer the public submission tool")
    return tools


def _finite_reward(closed):
    return (isinstance(closed, dict) and type(closed.get("reward")) in (float, int)
            and math.isfinite(closed["reward"]))


def _malformed(closed):
    """The server's own mark on the submission: its form could not be read. Nothing else of the trace is copied."""
    return any(step.get("malformed") is True for step in closed.get("trace", []) if step.get("tool_name") == SUBMIT)


def _record(state, closed):
    state.store.set("synthicu_public_reward", float(closed["reward"]))
    state.store.set("synthicu_public_submitted", bool(closed["submitted"]))
    state.store.set("synthicu_public_malformed", _malformed(closed))


@solver
def play(harness_id: str, budget: int, max_turns: int, agent: str):
    harness = _HARNESSES[harness_id]
    if agent == "model" and harness._snapshot is None:
        raise ValueError("Model mode requires verified public inputs")

    async def solve(state, generate):
        named = f"{state.model.api}/{state.model.name}"
        if agent == "scripted" and named != "mockllm/model":
            # The script would answer in the model's place, and the log would give its score to the model.
            raise ValueError(f"No question was asked and nothing is scored: {named} would not be called. "
                             "To evaluate a model, add -T agent=model. To check the kit alone, use --model mockllm/model.")
        brief = await asyncio.to_thread(harness.reset, str(state.sample_id), budget)
        episode = brief["episode_id"]
        limited = False
        try:
            if brief["submit_tool"] != SUBMIT:
                raise RuntimeError("Only the public single-time harness is supported")
            state.messages = [ChatMessageUser(content=f'{LABEL}\n\n{brief["instructions"]}\n\n{brief["intro"]}')]
            tools = _inspect_tools(brief["tools"])
            names = {tool.name for tool in tools}
            done, remaining = False, budget
            for turn in range(max_turns):
                # The submission is one of the calls, as in the package's runner: the last one is kept for it.
                offered = tools if remaining > 1 else [tool for tool in tools if tool.name == SUBMIT]
                output = (_scripted_output(turn) if agent == "scripted"
                          else await get_model().generate(state.messages, tools=offered, cache=False))
                state.output = output
                state.messages.append(output.message)
                calls = output.message.tool_calls or []
                if not calls:
                    break
                for call in calls:
                    if done:
                        message = "The episode has finished; no further call was executed."
                    elif call.function != SUBMIT and remaining <= 1:
                        message = "Chart action budget spent; submit your answer."
                    elif call.function not in names:
                        # Unknown names are not dispatched; the agent sees only a fixed message.
                        message = "That tool is not available."
                    else:
                        response = await asyncio.to_thread(
                            harness.step, episode, brief["agent_token"], call.function, call.arguments
                        )
                        remaining, done = response["remaining"], response["done"]
                        try:
                            # A long result is shortened as the package's runner does it: the oldest rows go,
                            # and a note says how to ask for them. The server's own text loses the newest rows.
                            message = observation_text(response["observation"], response["observation_text"],
                                                       call.function, call.arguments)
                        except ObservationLimitError:
                            # Also as in that runner: the question ends here without a score and the run goes on.
                            state.store.set("synthicu_public_unscored", "observation_limit")
                            return state
                    state.messages.append(ChatMessageTool(
                        tool_call_id=call.id, function=call.function, content=message
                    ))
                if done:
                    break
        except LimitExceededError:
            # An Inspect message, token, cost or turn limit raised inside the loop ends the episode as the
            # harness closes it, not as an error: zero and not submitted, unless an answer was already
            # submitted, which keeps its score. Any other error stays an error.
            limited = True
            raise
        finally:
            closed = await asyncio.to_thread(harness.close, episode)
            if limited and _finite_reward(closed):
                _record(state, closed)
        if not _finite_reward(closed):
            raise RuntimeError("Harness did not return a finite practice-task reward")
        _record(state, closed)
        return state
    return solve


@scorer(metrics=[mean()])
def practice_reward():
    async def score(state, target):
        unscored = state.store.get("synthicu_public_unscored")
        if unscored is not None:
            # Inspect keeps this in the log and leaves it out of the mean.
            return Score.unscored(reason=unscored, metadata={"submitted": False},
                                  explanation="A chart result was too long and could not be shortened, "
                                              "so the model never got it.")
        reward = state.store.get("synthicu_public_reward")
        if reward is None:
            raise RuntimeError("No scored SynthICU episode is available")
        return Score(value=reward, metadata={"submitted": state.store.get("synthicu_public_submitted"),
                                             "malformed": state.store.get("synthicu_public_malformed")})
    return score


def build_task(harness, *, family=None, split=None, limit=10, budget=40, max_turns=40, agent="scripted"):
    if not 1 <= limit <= 5000 or not 1 <= budget <= 100 or not 1 <= max_turns <= 100:
        raise ValueError("Invalid limit, action budget, or turn cap")
    if agent not in {"scripted", "model"}:
        raise ValueError("agent must be scripted or model")
    if agent == "model" and harness._snapshot is None:
        raise ValueError("Model mode requires verified public inputs")
    rows = harness.instances(family, split, limit)
    if not rows:
        raise ValueError("No matching public practice tasks")
    samples = [Sample(id=row["gt_id"], input=LABEL, metadata={"family": row["task"], "split": row["split"]})
               for row in rows]
    harness_id = secrets.token_hex(16)
    _HARNESSES[harness_id] = harness
    return Task(dataset=samples, solver=play(harness_id, budget, max_turns, agent), scorer=practice_reward())


def _public_cohort_path(cohort):
    # Inspect builds file tasks with the task folder as its working directory.
    # Anchor public paths to the release containing this adapter instead.
    # Refuse redirected or non-practice paths; this is not a hash verifier.
    if cohort not in ("data/dev", "data/v0"):
        raise ValueError("Use data/dev or data/v0 from a verified public distribution")
    path = _RELEASE_ROOT / cohort
    parts = (path.parent, path, path / "visible", path / "tasks.jsonl", path / "manifest.json")
    if any(part.is_symlink() for part in parts):
        raise ValueError("Symlinked practice inputs are not supported")
    if (not (path / "visible").is_dir() or not (path / "tasks.jsonl").is_file()
            or not (path / "manifest.json").is_file()):
        raise ValueError("Verified distribution must contain visible tables, a manifest and a public practice task file")
    if any(p.name not in {"visible", "tasks.jsonl", "tasks.summary.json", "manifest.json"} for p in path.iterdir()):
        raise ValueError("Use the clean published practice folder: it may hold only visible/, manifest.json, "
                         "tasks.jsonl and tasks.summary.json")
    if any(p.is_symlink() for p in (path / "visible").iterdir()):
        raise ValueError("Symlinked practice tables are not supported")
    return path


def _unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate trusted manifest field")
        result[name] = value
    return result


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _verified_snapshot(path, manifest_path, expected_digest, *, cohort):
    """Snapshot exactly the manifest-authorised cohort bytes consumed by the app."""
    if not manifest_path or not expected_digest:
        raise ValueError("Model mode requires a trusted release manifest and independent SHA-256")
    if not _digest(expected_digest):
        raise ValueError("Trusted release manifest SHA-256 must be 64 lowercase hex characters")
    manifest_path = _RELEASE_ROOT / manifest_path
    if (manifest_path.is_symlink() or not manifest_path.is_file()
            or manifest_path.resolve().is_relative_to(path.resolve())):
        raise ValueError("Trusted release manifest must be a regular file outside the cohort")
    raw = manifest_path.read_bytes()
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), expected_digest):
        raise ValueError("Trusted release manifest SHA-256 mismatch")
    manifest = json.loads(raw, object_pairs_hook=_unique_fields)
    records = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(records, dict):
        raise ValueError("Trusted release manifest must declare a files map")
    prefix = cohort + "/"
    wanted = {name[len(prefix):]: record for name, record in records.items()
              if name.startswith(prefix)}
    if not {"manifest.json", "tasks.jsonl"} <= wanted.keys():
        raise ValueError("Trusted manifest does not authorise scored practice tasks for this cohort")
    tables = set()
    for name, record in wanted.items():
        if re.fullmatch(r"visible/[a-z][a-z0-9_]*\.parquet", name):
            tables.add(name)
        elif name not in {"manifest.json", "tasks.jsonl", "tasks.summary.json",
                          "visible/dictionary.json"}:
            raise ValueError("Trusted manifest lists non-practice files for this cohort")
        if (not isinstance(record, dict) or not _digest(record.get("sha256"))
                or type(record.get("bytes")) is not int or record["bytes"] < 0):
            raise ValueError("Invalid trusted practice file record")
    actual = {file.name for file in path.iterdir() if file.name != "visible"}
    actual.update(f"visible/{file.name}" for file in (path / "visible").iterdir())
    if not tables or actual != wanted.keys():
        raise ValueError("Practice inventory differs from the trusted release manifest")
    snapshot = TemporaryDirectory(prefix="inspect-synthicu-")
    try:
        dest = Path(snapshot.name)
        (dest / "visible").mkdir()
        # Use fixed directories and regular files, and hash the actual bytes
        # copied rather than reopening the input by path after verification.
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        data_fd = os.open(path.parent, flags)
        try:
            cohort_fd = os.open(path.name, flags, dir_fd=data_fd)
            try:
                visible_fd = os.open("visible", flags, dir_fd=cohort_fd)
                try:
                    for name, record in wanted.items():
                        parent_fd = visible_fd if name.startswith("visible/") else cohort_fd
                        _copy_verified(dest, name, record, parent_fd)
                finally:
                    os.close(visible_fd)
            finally:
                os.close(cohort_fd)
        finally:
            os.close(data_fd)
        return snapshot
    except BaseException:
        snapshot.cleanup()
        raise


def _copy_verified(dest, name, record, parent_fd):
    fd = os.open(Path(name).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    with os.fdopen(fd, "rb") as source, (dest / name).open("xb") as target:
        status = os.fstat(source.fileno())
        if not stat.S_ISREG(status.st_mode) or status.st_size != record["bytes"]:
            raise ValueError("Practice file type or size differs from trusted manifest")
        digest, count = hashlib.sha256(), 0
        while chunk := source.read(1024 * 1024):
            count += len(chunk)
            if count > record["bytes"]:
                raise ValueError("Practice file size differs from trusted manifest")
            digest.update(chunk)
            target.write(chunk)
        if count != record["bytes"] or not hmac.compare_digest(digest.hexdigest(), record["sha256"]):
            raise ValueError("Practice file bytes differ from trusted manifest")


@task
def synthicu_practice(cohort: str = "data/dev", family: str | None = None, split: str | None = None,
                      limit: int = 10, budget: int = 40, max_turns: int = 40, agent: str = "scripted",
                      trusted_manifest: str | None = None, trusted_manifest_sha256: str | None = None):
    if agent not in {"scripted", "model"}:
        raise ValueError("agent must be scripted or model")
    path = _public_cohort_path(cohort)
    snapshot = (_verified_snapshot(path, trusted_manifest, trusted_manifest_sha256, cohort=cohort)
                if agent == "model" else None)
    try:
        from synthicu.tasks.source import JsonlTaskSource
        from synthicu.tools.server import create_app

        verified_path = Path(snapshot.name) if snapshot is not None else path
        token = secrets.token_urlsafe(32)
        app = create_app(verified_path, scorer_token=token,
                         task_source=JsonlTaskSource(verified_path / "tasks.jsonl"),
                         env_current=False, id_key=secrets.token_bytes(32))
        return build_task(Harness(app, token, _snapshot=snapshot), family=family, split=split,
                          limit=limit, budget=budget, max_turns=max_turns, agent=agent)
    except BaseException:
        if snapshot is not None:
            snapshot.cleanup()
        raise
