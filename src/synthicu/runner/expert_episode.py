"""Public capability broker for the deterministic expert reader.

Synthetic data. Clinically unreviewed.

The caller owns the episode and credentials. Only whitelisted public tool
observations cross the worker pipe. Scoring is a separate caller operation after
the worker exits. This module imports no record, task, answer or oracle code.
"""

from __future__ import annotations

import json
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time

from synthicu.runner.expert_reader import READ_TOOLS, TASK_FIELDS


def validate_request(message):
    if set(message) != {"call", "arguments"} or message["call"] not in READ_TOOLS:
        raise PermissionError("reader requested a non-public capability")
    args = message["arguments"]
    if not isinstance(args, dict) or set(args) & {
        "episode_id", "task_id", "stay_id", "as_of", "scorer_token", "agent_token",
        "gold", "oracle", "manifest", "tags", "path", "url",
    }:
        raise PermissionError("reader requested a privileged argument")
    return message["call"], args


def run_episode(task, call, *, timeout=180, budget=40):
    """Return (prediction, public transcript) from a fresh isolated Python worker.

    ``task`` is restricted to the public question fields. ``call`` must be the
    caller's episode-bound public tool transport, never a scorer transport.
    Runtime audit denial complements this broker, it is not an OS sandbox for
    arbitrary adversarial Python programs.
    """
    if set(task) - TASK_FIELDS:
        raise ValueError("non-public task fields")
    worker = Path(__file__).with_name("expert_reader.py").resolve()
    transcript = []
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryDirectory(prefix="expert-reader-") as empty:
        with tempfile.TemporaryFile(mode="w+t") as errors:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", str(worker)], cwd=empty,
                env={"LANG": "C.UTF-8"}, close_fds=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                text=True, bufsize=1,
            )
            try:
                proc.stdin.write(json.dumps(task, allow_nan=False) + "\n")
                proc.stdin.flush()
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    for step in range(budget + 1):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise TimeoutError("expert reader exceeded episode timeout")
                        line = proc.stdout.readline()
                        if not line:
                            errors.seek(0)
                            raise RuntimeError("expert reader exited: " + errors.read()[-4000:])
                        message = json.loads(line)
                        if set(message) == {"prediction"}:
                            result = message["prediction"]
                            if set(result) != {"answer", "boundary_flag", "note"} or type(result["boundary_flag"]) is not bool:
                                raise ValueError("malformed reader prediction")
                            proc.stdin.close()
                            proc.wait(timeout=max(0.01, deadline - time.monotonic()))
                            if proc.returncode != 0:
                                raise RuntimeError("expert reader failed after prediction")
                            return result, transcript
                        if step == budget:
                            raise RuntimeError("expert reader exceeded tool budget")
                        name, args = validate_request(message)
                        observation = call(name, args)
                        transcript.append({"name": name, "arguments": args, "observation": observation})
                        proc.stdin.write(json.dumps(observation, allow_nan=False) + "\n")
                        proc.stdin.flush()
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
                if not proc.stdin.closed:
                    proc.stdin.close()
