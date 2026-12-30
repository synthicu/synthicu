"""Offline Inspect -> real ASGI harness -> real scorer tests.

Synthetic data. Clinician-designed.
"""
import asyncio
import contextlib
import hashlib
import inspect
import itertools
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from inspect_ai import eval
from inspect_ai.model import ModelCost, ModelInfo, ModelOutput, ModelUsage, get_model, set_model_info
from inspect_ai.tool import ToolCall
import pandas as pd

from synthicu.record.store import Cohort
from synthicu.runner import adapters as runner_adapters
from synthicu.runner.config import RunConfig
from synthicu.runner.core import run as run_agent
from synthicu.tasks.score import score_item
from synthicu.tasks.source import JsonlTaskSource
from synthicu.tools import server
from synthicu.tools.server import create_app

import synthicu_task as adapter


KIT = Path(adapter.__file__).resolve()


def invented_tables():
    # Visible times are tz-naive UTC (synthicu.schema.coerce refuses an offset).
    start = "2150-01-01T00:00:00"
    common = {"stay_id": "invented-stay", "event_time": start,
              "available_time": start, "status": "final"}
    tables = {
        "admissions": pd.DataFrame([{**common, "row_id": "invented-admission",
                                     "admit_time": start, "admit_source": "ED"}]),
        "chart_events": pd.DataFrame([{**common, "row_id": "invented-vital",
                                      "item_key": "hr", "value_num": 73.0,
                                      "unit": "/min", "source": "monitor"}]),
    }
    return tables


def invented_tasks(directory):
    task = {"task_id": "invented-task", "family": "latest_value", "stay_id": "invented-stay",
            "as_of": "2150-01-01T01:00:00", "prompt": "Read the charted heart rate.", "answer_type": "number",
            "gold": {"codified": True, "value": 73.0}}
    tasks = Path(directory) / "tasks.jsonl"
    tasks.write_text(json.dumps(task) + "\n", encoding="utf-8")
    return tasks


def repository_reward(tasks, answer):
    """The repository's own scorer on the same item and answer."""
    item = JsonlTaskSource(tasks).get_task("invented-task")
    return score_item(item, {"answer": answer, "boundary_flag": False})["reward"]


def invented_harness(directory, tasks=None):
    tasks = invented_tasks(directory) if tasks is None else tasks
    # An invented fixture string, not a credential.
    scorer_fixture = "local-invented-scorer-fixture-not-a-real-credential"
    app = create_app(Cohort(invented_tables()), scorer_token=scorer_fixture, task_source=JsonlTaskSource(tasks),
                     id_key=b"i" * 32, env_current=False)
    return adapter.Harness(app, scorer_fixture)


def scripted_answer(answer):
    def output(turn):
        calls = (
            ("get_vitals", {"items": ["hr"]}) if not turn
            else ("submit_answer", {"answer": answer, "boundary_flag": False})
        )
        message = ModelOutput.from_content("scripted/invented", "")
        message.message.tool_calls = [ToolCall(id=f"local-{turn}", function=calls[0], arguments=calls[1])]
        return message
    return output


def invented_boundary_task(directory):
    """One invented boundary item: a main answer and one accepted alternative."""
    task = {"task_id": "invented-boundary-task", "family": "latest_value", "stay_id": "invented-stay",
            "as_of": "2150-01-01T01:00:00", "prompt": "Read the charted heart rate.", "answer_type": "number",
            "gold": {"codified": False, "value": 73.0, "alternatives": [74.0]}}
    tasks = Path(directory) / "tasks.jsonl"
    tasks.write_text(json.dumps(task) + "\n", encoding="utf-8")
    return tasks


def scripted_submission(arguments):
    """Read the chart once, then submit exactly these arguments."""
    def output(turn):
        name, args = ("get_vitals", {"items": ["hr"]}) if not turn else ("submit_answer", arguments)
        message = ModelOutput.from_content("scripted/invented", "")
        message.message.tool_calls = [ToolCall(id=f"local-{turn}", function=name, arguments=args)]
        return message
    return output


class InspectPublicPracticeTest(unittest.TestCase):
    def test_correct_and_incorrect_scripted_answers_use_public_reward(self):
        for answer, expected in ((73.0, 1.0), (1.0, 0.0)):
            with self.subTest(answer=answer), tempfile.TemporaryDirectory() as directory:
                harness = invented_harness(directory)
                task = adapter.build_task(harness, limit=1, budget=2)
                with (patch.object(adapter, "_scripted_output", scripted_answer(answer)),
                      patch.object(adapter, "get_model", side_effect=AssertionError("unexpected model call"))):
                    log, = eval(task, model="mockllm/model", display="none",
                                log_dir=str(Path(directory) / "logs"))
                self.assertEqual(log.status, "success", log.error)
                sample, = log.samples
                score, = sample.scores.values()
                self.assertEqual(score.value, expected)
                self.assertEqual(score.value, repository_reward(Path(directory) / "tasks.jsonl", answer))
                self.assertTrue(score.metadata["submitted"])
                outputs = [message.text for message in sample.messages if message.role == "tool"]
                self.assertEqual(len(outputs), 2)
                self.assertIn("73", outputs[0])
                self.assertNotIn("reward", outputs[1])
                self.assertNotIn("metrics", outputs[1])
                self.assertNotIn("local-invented-scorer-fixture", str(sample.messages))
                self.assertNotIn("agent_token", str(sample.messages))

    def test_non_submission_remains_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            task = adapter.build_task(invented_harness(directory), limit=1)
            with (patch.object(adapter, "_scripted_output",
                               return_value=ModelOutput.from_content("scripted/invented", "")),
                  patch.object(adapter, "get_model", side_effect=AssertionError("unexpected model call"))):
                log, = eval(task, model="mockllm/model", display="none",
                            log_dir=str(Path(directory) / "logs"))
            self.assertEqual(log.status, "success", log.error)
            score, = log.samples[0].scores.values()
            self.assertEqual(score.value, 0.0)
            self.assertFalse(score.metadata["submitted"])


class InspectBoundaryAnswerTest(unittest.TestCase):
    """A boundary item through Inspect, compared with the repository's own score_item on the same arguments."""

    FLAGS = {"flag given": {"boundary_flag": True}, "flag missing": {},
             "flag false": {"boundary_flag": False}, "flag not a boolean": {"boundary_flag": "true"}}

    def run_submission(self, directory, tasks, arguments):
        harness = invented_harness(directory, tasks)
        task = adapter.build_task(harness, limit=1, budget=2)
        with (patch.object(adapter, "_scripted_output", scripted_submission(arguments)),
              patch.object(adapter, "get_model", side_effect=AssertionError("unexpected model call"))):
            log, = eval(task, model="mockllm/model", display="none", log_dir=str(Path(directory) / "logs"))
        self.assertEqual(log.status, "success", log.error)
        score, = log.samples[0].scores.values()
        self.assertTrue(score.metadata["submitted"])
        return score.value

    def test_main_and_alternative_answers_with_each_flag_state(self):
        expected = {"flag given": 1.0, "flag missing": 0.5, "flag false": 0.5, "flag not a boolean": 0.5}
        for answer in (73.0, 74.0, 1.0):
            for state, flag in self.FLAGS.items():
                arguments = {"answer": answer, **flag}
                with self.subTest(answer=answer, flag=state), tempfile.TemporaryDirectory() as directory:
                    tasks = invented_boundary_task(directory)
                    value = self.run_submission(directory, tasks, arguments)
                    item = JsonlTaskSource(tasks).get_task("invented-boundary-task")
                    self.assertEqual(value, score_item(item, arguments)["reward"])
                    self.assertEqual(value, expected[state] if answer != 1.0 else 0.0)

    def test_flag_on_a_codified_item_halves_the_reward(self):
        for state, flag in self.FLAGS.items():
            arguments = {"answer": 73.0, **flag}
            with self.subTest(flag=state), tempfile.TemporaryDirectory() as directory:
                tasks = invented_tasks(directory)
                value = self.run_submission(directory, tasks, arguments)
                item = JsonlTaskSource(tasks).get_task("invented-task")
                self.assertEqual(value, score_item(item, arguments)["reward"])
                self.assertEqual(value, 0.5 if state == "flag given" else 1.0)


class InspectContractTest(unittest.TestCase):
    def test_reset_shape_preserves_required_and_strict_object(self):
        parameters = {"type": "object", "properties": {"answer": {"type": "number"}},
                      "required": ["answer"], "additionalProperties": False}
        tools = adapter._inspect_tools([
            {"type": "function", "function": {"name": "submit_answer",
                                           "description": "Submit an invented answer.",
                                           "parameters": parameters}}
        ])
        self.assertEqual([tool.name for tool in tools], ["submit_answer"])
        self.assertEqual(tools[0].parameters.required, ["answer"])
        self.assertEqual(tools[0].parameters.additionalProperties, False)

    def test_model_builder_needs_verified_inputs_before_loading_instances(self):
        harness = adapter.Harness(None, "invented")
        with patch.object(harness, "instances", side_effect=AssertionError("instances read")):
            with self.assertRaisesRegex(ValueError, "verified public inputs"):
                adapter.build_task(harness, agent="model")


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX descriptor checks")
class ReleaseByteGateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.cohort = root / "data/dev"
        (self.cohort / "visible").mkdir(parents=True)
        self.manifest = root / "PUBLIC_TREE_MANIFEST.json"
        self.files = {"manifest.json": b"{}", "tasks.jsonl": b"{}\n",
                      "visible/chart_events.parquet": b"invented opaque bytes",
                      "visible/dictionary.json": b'{"fixture":"invented"}'}
        records = {}
        for name, payload in self.files.items():
            (self.cohort / name).write_bytes(payload)
            records[f"data/dev/{name}"] = {
                "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()
            }
        self.manifest.write_text(json.dumps({"files": records}))
        self.pin = hashlib.sha256(self.manifest.read_bytes()).hexdigest()

    def verify(self, digest):
        return adapter._verified_snapshot(self.cohort, self.manifest, digest, cohort="data/dev")

    def test_trusted_inventory_snapshot_remains_bound_to_verified_bytes(self):
        with patch.object(adapter, "_RELEASE_ROOT", self.cohort.parents[1]):
            self.assertEqual(adapter._public_cohort_path("data/dev"), self.cohort)
            self.cohort.rename(self.cohort.with_name("v0"))
            self.assertEqual(adapter._public_cohort_path("data/v0"), self.cohort.with_name("v0"))
            self.cohort.with_name("v0").rename(self.cohort)
            for alias in ("./data/dev", "data/../data/dev", str(self.cohort)):
                with self.subTest(alias=alias), self.assertRaises(ValueError):
                    adapter._public_cohort_path(alias)
        with self.verify(self.pin) as snapshot:
            (self.cohort / "tasks.jsonl").write_bytes(b"[]\n")
            for name, payload in self.files.items():
                self.assertEqual((Path(snapshot) / name).read_bytes(), payload)

    def test_missing_or_incorrect_independent_pin_is_refused(self):
        with self.assertRaisesRegex(ValueError, "lowercase hex"):
            self.verify("A" * 64)
        for digest in (None, "0" * 64):
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                self.verify(digest)

    def test_different_bytes_or_extra_file_is_refused(self):
        (self.cohort / "tasks.jsonl").write_bytes(b"[]\n")
        with self.assertRaisesRegex(ValueError, "bytes differ"):
            self.verify(self.pin)
        (self.cohort / "tasks.jsonl").write_bytes(self.files["tasks.jsonl"])
        (self.cohort / "tasks.summary.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "inventory differs"):
            self.verify(self.pin)


@contextlib.contextmanager
def working_directory(path):
    before = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(before)


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX descriptor checks")
class StagedReleaseRootTest(unittest.TestCase):
    """The README commands, run from a staged release root through Inspect's file loader.

    Inspect changes directory to the task file's folder while it builds and runs
    the task, so these load the file by its release-relative path.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        kit = self.root / "integrations/inspect"
        kit.mkdir(parents=True)
        shutil.copyfile(KIT, kit / KIT.name)
        cohort = self.root / "data/dev"
        Cohort(invented_tables()).save(cohort)
        self.tasks = invented_tasks(cohort)
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.logs = Path(logs.name)

    def run_readme_command(self, model, **task_args):
        with working_directory(self.root):
            log, = eval("integrations/inspect/synthicu_task.py@synthicu_practice", model=model,
                        task_args={"cohort": "data/dev", "limit": 1, **task_args},
                        display="none", log_dir=str(self.logs))
            self.assertEqual(Path(os.getcwd()).resolve(), Path(self.root).resolve())  # macOS: the temporary folder is a link
        self.assertEqual(log.status, "success", log.error)
        sample, = log.samples
        score, = sample.scores.values()
        return score

    def model_score(self, *calls):
        """The score of the one question in model mode, when the mock model makes these calls: (name, arguments)."""
        records = {}
        for path in sorted((self.root / "data/dev").rglob("*")):
            if path.is_file():
                payload = path.read_bytes()
                records[path.relative_to(self.root).as_posix()] = {
                    "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
        manifest = self.root / "PUBLIC_TREE_MANIFEST.json"
        manifest.write_text(json.dumps({"files": records}))
        usage = ModelUsage(input_tokens=1, output_tokens=1, total_tokens=2)
        outputs = [ModelOutput.for_tool_call("mockllm/model", *call) for call in calls]
        for output in outputs:
            output.usage = usage  # Set so mockllm does not fetch a tokenizer.
        return self.run_readme_command(
            get_model("mockllm/model", custom_outputs=outputs), agent="model",
            trusted_manifest="PUBLIC_TREE_MANIFEST.json",
            trusted_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest())

    def test_scripted_command_from_release_root(self):
        score = self.run_readme_command("mockllm/model")
        self.assertTrue(score.metadata["submitted"])
        self.assertEqual(score.value, repository_reward(self.tasks, "unknown"))

    def test_scripted_mode_refuses_a_model_that_it_would_not_call(self):
        # Without -T agent=model the script answers, so another model's name must never get a score.
        called = []
        other = get_model("mockllm/other-model", custom_outputs=lambda *args: called.append(1))
        with working_directory(self.root):
            log, = eval("integrations/inspect/synthicu_task.py@synthicu_practice", model=other,
                        task_args={"cohort": "data/dev", "limit": 1}, display="none", log_dir=str(self.logs))
        self.assertEqual((log.status, called), ("error", []))
        self.assertIn("-T agent=model", log.error.message)
        self.assertFalse(log.results and log.results.scores)
        self.assertFalse(any(sample.scores for sample in log.samples or []))

    def test_an_unreadable_submission_is_marked_and_a_wrong_one_is_not(self):
        for arguments, malformed in (({"val": 73.0}, True), ({"answer": 1.0, "boundary_flag": False}, False)):
            score = self.model_score(("submit_answer", arguments))
            self.assertEqual((score.value, score.metadata), (0.0, {"submitted": True, "malformed": malformed}))

    def test_model_command_from_release_root_with_relative_manifest(self):
        score = self.model_score(("get_vitals", {"items": ["hr"]}),
                                 ("submit_answer", {"answer": 73.0, "boundary_flag": False}))
        self.assertTrue(score.metadata["submitted"])
        self.assertEqual(score.value, 1.0)
        self.assertEqual(score.value, repository_reward(self.tasks, 73.0))

    def test_an_inspect_limit_ends_the_episode_with_the_harness_zero(self):
        records = {}
        for path in sorted((self.root / "data/dev").rglob("*")):
            if path.is_file():
                payload = path.read_bytes()
                records[path.relative_to(self.root).as_posix()] = {
                    "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
        manifest = self.root / "PUBLIC_TREE_MANIFEST.json"
        manifest.write_text(json.dumps({"files": records}))
        usage = ModelUsage(input_tokens=1000, output_tokens=10, total_tokens=1010)

        def chart_reads(messages, tools, tool_choice, config):
            output = ModelOutput.for_tool_call("mockllm/model", "get_vitals", {"items": ["hr"]})
            output.usage = usage  # Set so mockllm does not fetch a tokenizer.
            return output

        for limit in ({"message_limit": 4}, {"token_limit": 2500}):
            with self.subTest(**limit), working_directory(self.root):
                log, = eval("integrations/inspect/synthicu_task.py@synthicu_practice",
                            model=get_model("mockllm/model", custom_outputs=chart_reads),
                            task_args={"cohort": "data/dev", "limit": 1, "agent": "model",
                                       "trusted_manifest": "PUBLIC_TREE_MANIFEST.json",
                                       "trusted_manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest()},
                            display="none", log_dir=str(self.logs), **limit)
                self.assertEqual(log.status, "success", log.error)
                sample, = log.samples
                self.assertIsNotNone(sample.limit)
                self.assertIsNone(sample.error)
                score, = sample.scores.values()
                self.assertEqual(score.value, 0.0)
                self.assertFalse(score.metadata["submitted"])



def mock_replies(*, submit=True, usage=64):
    """A mock model that reads the chart, then submits the right answer (or keeps reading).

    Every reply carries `usage` input and `usage` output tokens, so mockllm fetches no tokenizer.
    """
    def generate(messages, tools, tool_choice, config):
        if submit and any(message.role == "assistant" for message in messages):
            output = ModelOutput.for_tool_call("mockllm/model", "submit_answer",
                                               {"answer": 73.0, "boundary_flag": False})
        else:
            output = ModelOutput.for_tool_call("mockllm/model", "get_vitals", {"items": ["hr"]})
        output.usage = ModelUsage(input_tokens=usage, output_tokens=usage, total_tokens=2 * usage)
        return output
    return generate


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX descriptor checks")
class InspectLimitOrderTest(unittest.TestCase):
    """Where an Inspect limit falls against the submission, in model and scripted mode.

    The mock reads the chart once and submits the right answer in its second reply. The conversation then
    holds: 1 task brief, 2 first reply, 3 its tool reply, 4 the submission, 5 the submission's tool reply.
    Each reply uses 128 tokens. The kit runs a tool call before it records the call's reply.
    """

    setUp = StagedReleaseRootTest.setUp

    def run_limited(self, model=None, agent="model", **limits):
        args = {"cohort": "data/dev", "limit": 1, "agent": agent}
        if agent == "model":
            records = {}
            for path in sorted((self.root / "data/dev").rglob("*")):
                if path.is_file():
                    payload = path.read_bytes()
                    records[path.relative_to(self.root).as_posix()] = {
                        "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
            manifest = self.root / "PUBLIC_TREE_MANIFEST.json"
            manifest.write_text(json.dumps({"files": records}))
            args.update(trusted_manifest="PUBLIC_TREE_MANIFEST.json",
                        trusted_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest())
        model = model or get_model("mockllm/model", custom_outputs=mock_replies())
        with working_directory(self.root):
            log, = eval("integrations/inspect/synthicu_task.py@synthicu_practice", model=model, task_args=args,
                        display="none", log_dir=str(self.logs), **limits)
        self.assertEqual(log.status, "success", log.error)
        sample, = log.samples
        self.assertIsNone(sample.error)
        score, = sample.scores.values()
        return (sample.limit.type if sample.limit else None), score

    def assert_outcome(self, outcome, limit, submitted, value):
        stopped, score = outcome
        self.assertEqual(stopped, limit)
        self.assertEqual(score.metadata["submitted"], submitted)
        self.assertEqual(score.value, value)

    def test_message_limit_before_at_and_after_the_submission(self):
        right = repository_reward(self.tasks, 73.0)
        self.assertEqual(right, 1.0)
        cases = (
            (3, "message", False, 0.0),  # the limit is reached before the model is asked for the submission
            (4, "message", True, right),  # the submission is the last message that fits; its reply trips the limit
            (5, None, True, right),  # the submission and its reply fit
        )
        for limit, stopped, submitted, value in cases:
            with self.subTest(message_limit=limit):
                self.assert_outcome(self.run_limited(message_limit=limit), stopped, submitted, value)

    def test_message_limit_in_scripted_mode(self):
        placeholder = repository_reward(self.tasks, "unknown")
        cases = ((3, "message", False, 0.0), (4, "message", True, placeholder), (5, None, True, placeholder))
        for limit, stopped, submitted, value in cases:
            with self.subTest(message_limit=limit):
                self.assert_outcome(self.run_limited(agent="scripted", message_limit=limit),
                                    stopped, submitted, value)

    def test_token_limit_before_at_and_after_the_submission(self):
        right = repository_reward(self.tasks, 73.0)
        cases = (
            (128, "token", False, 0.0),  # reached by the first reply: no further model call
            (255, "token", False, 0.0),  # crossed by the reply that holds the submission: that reply is not used
            (256, None, True, right),  # the submission's reply reaches the limit exactly: it stands
            (257, None, True, right),
        )
        for limit, stopped, submitted, value in cases:
            with self.subTest(token_limit=limit):
                self.assert_outcome(self.run_limited(token_limit=limit), stopped, submitted, value)

    def test_turn_limit_before_and_at_the_submission(self):
        right = repository_reward(self.tasks, 73.0)
        for limit, stopped, submitted, value in ((1, "turn", False, 0.0), (2, None, True, right)):
            with self.subTest(turn_limit=limit):
                self.assert_outcome(self.run_limited(turn_limit=limit), stopped, submitted, value)

    def test_cost_limit_before_at_and_after_the_submission(self):
        # An invented price per million tokens that makes each reply cost exactly 0.125.
        set_model_info("mockllm/model", ModelInfo(cost=ModelCost(
            input=976.5625, output=976.5625, input_cache_write=0.0, input_cache_read=0.0)))
        self.addCleanup(set_model_info, "mockllm/model", ModelInfo())
        right = repository_reward(self.tasks, 73.0)
        cases = ((0.125, "cost", False, 0.0), (0.24, "cost", False, 0.0), (0.25, None, True, right),
                 (0.26, None, True, right))
        for limit, stopped, submitted, value in cases:
            with self.subTest(cost_limit=limit):
                self.assert_outcome(self.run_limited(cost_limit=limit), stopped, submitted, value)

    def test_runs_with_no_submission_score_the_harness_zero(self):
        text_only = ModelOutput.from_content("mockllm/model", "No tool call.")
        text_only.usage = ModelUsage(input_tokens=1, output_tokens=1, total_tokens=2)
        self.assert_outcome(self.run_limited(get_model("mockllm/model", custom_outputs=[text_only])),
                            None, False, 0.0)
        # Reads the chart on every turn until the turn cap ends the loop.
        reads_only = get_model("mockllm/model", custom_outputs=mock_replies(submit=False))
        self.assert_outcome(self.run_limited(reads_only), None, False, 0.0)


class InspectTimeLimitTest(unittest.TestCase):
    """A time or working limit ends the sample as an error with no score, and the run fails by default."""

    def test_time_and_working_limits_end_as_errors(self):
        real_step = adapter.Harness.step

        def slow_on(slow):
            def step(harness, episode, token, name, args):
                if (name == "submit_answer") == (slow == "submission"):
                    time.sleep(2)
                return real_step(harness, episode, token, name, args)
            return step

        for limit, slow in itertools.product(("time_limit", "working_limit"), ("chart read", "submission")):
            slow_step = slow_on(slow)
            with self.subTest(limit=limit, during=slow), tempfile.TemporaryDirectory() as directory:
                task = adapter.build_task(invented_harness(directory), limit=1, budget=2)
                with (patch.object(adapter.Harness, "step", slow_step),
                      patch.object(adapter, "_scripted_output", scripted_answer(73.0))):
                    log, = eval(task, model="mockllm/model", display="none",
                                log_dir=str(Path(directory) / "logs"), **{limit: 1})
                self.assertEqual(log.status, "error")
                sample, = log.samples
                self.assertEqual(sample.limit.type, limit.removesuffix("_limit"))
                self.assertIsNotNone(sample.error)
                self.assertFalse(sample.scores)


def without_row_names(text):
    """A result without the part of each row name that is new in every run."""
    return re.sub(r'"([a-z]+)-[0-9a-f]{12}"', r'"\1"', text)


class SameAsTheRunnerTest(unittest.TestCase):
    """The same chart, questions and calls through the kit and through the package's runner, `synthicu run-agent`.

    The chart holds a heart rate for each of 300 hours: 73 in every row, but for its time. All of them together are too
    long for one result. Two questions ask for the heart rate, a day apart.
    """

    ALL_ROWS = ("get_vitals", {"items": ["hr"], "max_rows": 5000})
    LATEST_ROWS = ("get_vitals", {"items": ["hr"]})
    ANSWER = ("submit_answer", {"answer": 73.0, "boundary_flag": False})
    SCORER_FIXTURE = "local-invented-scorer-fixture-only"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        tables, hours = invented_tables(), pd.date_range("2150-01-01", periods=300, freq="h").strftime("%Y-%m-%dT%H:%M:%S")
        rate = tables["chart_events"].iloc[0].to_dict()
        tables["chart_events"] = pd.DataFrame([{**rate, "row_id": f"invented-vital-{n}", "event_time": t, "available_time": t}
                                               for n, t in enumerate(hours)])
        Cohort(tables).save(self.root / "cohort")
        task = json.loads(invented_tasks(self.root / "cohort").read_text())
        self.last = {"first": hours[-25], "second": hours[-1]}  # question -> its newest row
        (self.root / "cohort/tasks.jsonl").write_text(
            "".join(json.dumps({**task, "task_id": n, "as_of": t}) + "\n" for n, t in self.last.items()))

    def through_the_kit(self, calls, limit):
        """For each question the results that the model reads and its score; then Inspect's log."""
        def output(turn):
            message = ModelOutput.from_content("scripted/invented", "")
            message.message.tool_calls = [ToolCall(id=f"local-{turn}", function=calls[turn][0], arguments=calls[turn][1])]
            return message

        app = create_app(self.root / "cohort", scorer_token=self.SCORER_FIXTURE, env_current=False,
                         task_source=JsonlTaskSource(self.root / "cohort/tasks.jsonl"))
        with patch.object(adapter, "_scripted_output", output):
            log, = eval(adapter.build_task(adapter.Harness(app, self.SCORER_FIXTURE), budget=limit),
                        model="mockllm/model", display="none", log_dir=str(self.root / "logs"))
        self.assertEqual(log.status, "success", log.error)
        read = {s.id: ([m.text for m in s.messages if m.role == "tool"], s.scores["practice_reward"]) for s in log.samples}
        return read, log

    def through_the_runner(self, calls, limit):
        read = {}

        class Reader:
            async def complete(self, system, messages, tools, max_tokens, timeout):
                turn = sum(m["role"] == "assistant" for m in messages)
                question = json.loads(messages[0]["content"].rsplit("\n", 1)[1])["task_id"]
                read[question] = [m["content"] for m in messages if m["role"] == "tool"]
                return runner_adapters.Reply("", [runner_adapters.ToolCall(f"local-{turn}", *calls[turn])], 1, 1)

        config = RunConfig(cohort="cohort", out=f"data/runs/{len(calls)}", split=None, per_family=None, workers=1,
                           max_tool_calls=limit)
        with working_directory(self.root), patch.dict(os.environ, SYNTHICU_SCORER_TOKEN=self.SCORER_FIXTURE):
            report = asyncio.run(run_agent(config, model_factory=Reader))
            rows = json.loads(Path(config.out, "private/scoring.json").read_text())["results"]
        return {row["task_id"]: (read[row["task_id"]], row["reward"]) for row in rows}, report["family"]["all"]

    def test_the_model_reads_the_same_text(self):
        """A result that is too long keeps its newest rows and says how to get the others. One that fits is not touched."""
        served = []
        real_step = adapter.Harness.step

        def step(*args):
            served.append(real_step(*args))
            return served[-1]

        with patch.object(adapter.Harness, "step", step):
            kit, _ = self.through_the_kit([self.ALL_ROWS, self.LATEST_ROWS, self.ANSWER], 40)
        runner, _ = self.through_the_runner([self.ALL_ROWS, self.LATEST_ROWS, self.ANSWER], 40)
        for question, newest in self.last.items():
            with self.subTest(question=question):
                (long, short, _), score = kit[question]
                self.assertEqual([without_row_names(t) for t in (long, short)], [without_row_names(t) for t in runner[question][0]])
                self.assertEqual((score.value, runner[question][1]), (1.0, 1.0))
                self.assertLessEqual(len(long), server.MAX_OBS_CHARS)
                rows, = [item["rows"] for item in json.loads(long)["items"]]
                self.assertEqual(rows[-1]["event_time"], newest + "Z")
                self.assertGreater(json.loads(long)["observation_truncation"]["rows_omitted"], 0)
                self.assertIn(short, [reply["observation_text"] for reply in served])

    def test_a_result_that_cannot_be_shortened_leaves_the_question_without_a_score(self):
        """The question ends with a named reason and is left out of the mean. The other question is asked and scored."""
        real_call = server.call_tool

        def call_tool(view, name, arguments, **more):
            if view.as_of < pd.Timestamp(self.last["second"]):
                return {"window": {}, "rows": [{"row_id": "invented", "event_time": self.last["first"], "values": list(range(15000))}]}
            return real_call(view, name, arguments, **more)

        with patch.object(server, "call_tool", call_tool):
            kit, log = self.through_the_kit([self.LATEST_ROWS, self.ANSWER], 40)
            runner, report = self.through_the_runner([self.LATEST_ROWS, self.ANSWER], 40)
        read, score = kit["first"]
        self.assertEqual((read, score.reason, score.metadata), ([], "observation_limit", {"submitted": False}))
        self.assertTrue(math.isnan(score.value))
        self.assertEqual([sample.error for sample in log.samples], [None, None])
        self.assertEqual(kit["second"][1].value, 1.0)
        result, = log.results.scores
        self.assertEqual((result.metrics["mean"].value, result.scored_samples, result.unscored_samples), (1.0, 1, 1))
        self.assertEqual({question: reward for question, (_, reward) in runner.items()}, {"first": None, "second": 1.0})
        self.assertEqual((report["mean_reward"], report["scored_n"], report["unscored_n"]), (100.0, 1, 1))

    def test_the_limit_on_calls_is_the_same(self):
        """40 calls and as many turns, and the submission is one of the calls."""
        for builder in (adapter.build_task, adapter.synthicu_practice):
            default = inspect.signature(builder).parameters
            self.assertEqual((default["budget"].default, default["max_turns"].default),
                             (RunConfig().max_tool_calls, RunConfig().max_turns))
        calls = [self.LATEST_ROWS] * 2 + [self.ANSWER]
        kit, _ = self.through_the_kit(calls, 3)
        runner, _ = self.through_the_runner(calls, 3)
        self.assertEqual([(kit[question][1].value, runner[question][1]) for question in self.last], [(1.0, 1.0)] * 2)

    def test_the_two_differences_that_the_page_names(self):
        """Past the limit on calls only the kit takes an answer. After a malformed submission only the runner does."""
        for name, calls, limit, rewards in (
                ("past the limit", [self.LATEST_ROWS] * 3 + [self.ANSWER], 3, (1.0, 0.0)),
                ("malformed first", [("submit_answer", {"value": 73.0}), self.ANSWER], 40, (0.0, 1.0))):
            with self.subTest(name):
                kit, _ = self.through_the_kit(calls, limit)
                runner, _ = self.through_the_runner(calls, limit)
                for question in self.last:
                    read, score = kit[question]
                    self.assertEqual((score.value, runner[question][1]), rewards)
                    self.assertLess(sum('"tool":"get_vitals"' in text for text in read), 3)  # the last call is kept for the answer


if __name__ == "__main__":
    unittest.main()

