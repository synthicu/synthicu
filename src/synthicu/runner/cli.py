"""run-agent command wiring, kept separate from the shared CLI."""

from __future__ import annotations

import asyncio
import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from synthicu.runner.config import ExplicitAPIKeyRequired, RunConfig, private_round
from synthicu.runner.safety import Redactor


def protect_parser(parser):
    """Argument errors occur before credentials can be registered: echo nothing."""
    def error(message):
        parser.exit(2, "run-agent arguments invalid; no input echoed. Use --help.\n")
    parser.error = error


def add_parser(sub):
    parser = sub.add_parser("run-agent", help="evaluate a model through the agent environment (defaults to mock)")
    protect_parser(parser)
    parser.add_argument("--config", help="path to a JSON file of RunConfig settings; never put credentials in it")
    parser.add_argument("--tier", choices=("smaller", "base", "larger"), help="tier in the separate round-plan config (private runner only)")
    parser.add_argument("--stays", type=int, help="frozen stay count for the selected round tier (private runner only)")
    for field in ("provider", "model", "base_url", "api_key_env", "cohort", "tasks", "server_url", "server_revision",
                  "out", "split", "reasoning_effort", "mock_script", "user_messages", "round_id", "id_key_env",
                  "openai_output_field", "openai_api", "reasoning_context", "service_tier", "episode_type",
                  "round_spend_record"):
        parser.add_argument("--" + field.replace("_", "-"), default=None)
    for field in ("seed", "per_family", "max_tool_calls", "max_turns", "max_tokens", "max_output_tokens", "retries",
                  "rate_retries", "workers", "requests_per_minute", "tokens_per_minute", "input_tokens_per_minute",
                  "output_tokens_per_minute", "expected_output_tokens", "long_context_tokens"):
        parser.add_argument("--" + field.replace("_", "-"), type=int, default=None)
    for field in ("max_seconds", "request_timeout", "backoff_seconds", "temperature", "input_price", "output_price",
                  "cache_read_price", "cache_write_price", "max_cost_usd", "rate_wait_timeout", "long_input_price",
                  "long_output_price", "long_cache_read_price", "long_cache_write_price",
                  "pilot_spend_usd", "preview_spend_usd"):
        parser.add_argument("--" + field.replace("_", "-"), type=float, default=None)
    parser.add_argument("--family", action="append", dest="families", default=None)
    parser.add_argument("--all-tasks", action="store_true", help="every selected task rather than a sample per family")
    parser.add_argument("--resume", action="store_true", default=None)
    parser.add_argument("--freeze-round-plan", action="store_true", default=None,
                        help="freeze selection and create its zero-spend record without running episodes (private runner only)")
    for field in ("prompt_caching", "openai_send_store", "openai_send_parallel"):
        parser.add_argument("--" + field.replace("_", "-"), action=argparse.BooleanOptionalAction, default=None)


def execute(args):
    from synthicu.runner.core import format_summary, run
    from synthicu.tasks.score import do_nothing_line

    redactor = Redactor()
    try:
        settings = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else {}
        if not isinstance(settings, dict):
            raise ValueError("config must be a JSON object")
        if settings.get("round_plan") is not None or args.freeze_round_plan or args.tier is not None or args.stays is not None:
            private_round("round_plan", "RoundPlan")  # the public tree stops here with one fixed line
        plan = settings.get("round_plan")
        if isinstance(plan, dict) and plan.get("part_two") is not None:
            # A follow-on round config runs on its own cohort and task file only; an override is refused, not applied.
            own_cohort = settings.get("cohort", RunConfig.model_fields["cohort"].default)
            own_tasks = settings.get("tasks")
            problem = private_round("round_plan", "part_two_input_problem")(
                "run-agent", own_cohort=own_cohort, own_tasks=own_tasks,
                cohort=own_cohort if args.cohort is None else args.cohort,
                tasks=own_tasks if args.tasks is None else args.tasks)
            if problem:
                raise ValueError(problem)
        settings.update({k: v for k, v in vars(args).items()
                         if k not in ("cmd", "config", "all_tasks", "tier", "stays") and v is not None})
        if args.tier is not None or args.stays is not None:
            plan = settings.get("round_plan")
            if not isinstance(plan, dict):
                raise ValueError("tier and stays require a separate round-plan config")
            if args.tier is not None:
                plan["tier"] = args.tier
            if args.stays is not None:
                plan["tiers"][plan.get("tier", "smaller")]["stays"] = args.stays
        if args.all_tasks:
            settings["per_family"] = None
        if settings.get("split") == "all":
            settings["split"] = None
        settings.setdefault("out", "data/runs/" + settings.get("provider", "mock"))
        config = RunConfig.model_validate(settings)
        if config.round_plan is not None:
            config.require_round_setup()
        config.require_explicit_api_key()
        if config.round_plan is not None:
            register_round_salt = private_round("round_plan", "register_round_salt")
            register_round_salt(config.round_plan, redactor)
        report = asyncio.run(run(config, redactor=redactor))
        print(redactor.text(format_summary(report)))
        results = Path(config.out) / "results.json"
        if not config.server_url and config.episode_type != "rolling" and config.round_plan is None and results.is_file():
            rows = json.loads(results.read_text(encoding="utf-8"))["results"]
            print(redactor.text(do_nothing_line(config.tasks or Path(config.cohort) / "tasks.jsonl",
                                                (row["task_id"] for row in rows if row.get("scored", True)))))
        if report.get("frozen_round"):
            return 0
        if "round_completeness" in report:
            unresolved = private_round("round_run", "unresolved")
            return int(unresolved(report["round_completeness"]))
        return 1 if report["family"]["all"]["unfinished"] or report["family"]["all"].get("unscored_n") else 0
    except ValidationError as exc:
        # Pydantic's default text includes the raw rejected input, possibly a key.
        # Locations include arbitrary extra keys and can themselves be secrets.
        errors = "; ".join(sorted({e["type"] for e in exc.errors()}))
        print(redactor.text("run-agent configuration error: " + errors), file=sys.stderr)
    except ExplicitAPIKeyRequired as exc:
        print(str(exc), file=sys.stderr)
    except (ValueError, OSError, KeyError) as exc:
        # JSON decoder and OS exceptions can echo file contents or paths, so only a plain ValueError (the
        # runner's own checks, such as the output folder) shows its reason, after redaction.
        reason = ": " + redactor.text(str(exc)) if type(exc) is ValueError else ""
        print(f"run-agent could not load or validate the run{reason}; check paths, credentials, settings and resume "
              f"identity ({type(exc).__name__})", file=sys.stderr)
    except Exception as exc:
        print(f"run-agent failed ({type(exc).__name__}); no raw request or error body was logged", file=sys.stderr)
    return 2


def add_reconcile_parser(sub):
    parser = sub.add_parser("round-reconcile",
                            help="settle a hard-killed round invocation from its own traces (not in the public release)")
    protect_parser(parser)
    parser.add_argument("--round-id", required=True, help="the round label of the spend record")
    parser.add_argument("--out", required=True, help="the killed invocation's output directory below data/")


def execute_reconcile(args):
    from synthicu import LABEL

    try:
        reconcile = private_round("round_spend", "reconcile_killed_invocation")
        report = reconcile(args.round_id, args.out)
    except (ValueError, OSError) as exc:
        # Only the reconcile step's own fixed reasons are shown; paths and file contents are not echoed.
        reason = ": " + str(exc) if type(exc) is ValueError else ""
        print(f"round-reconcile refused{reason}; the spend record is unchanged ({type(exc).__name__})",
              file=sys.stderr)
        return 2
    print(f"{LABEL}\nround-reconcile: reconciled invocation {report['invocation']}: charged or reserved "
          f"USD {report['charged_or_reserved_usd']:.6f}; released USD {report['released_usd']:.6f}.")
    if report["over_allocation_usd"] > 0:
        # Known charges above the allocation stay on the record; the next invocation sees less allowance.
        print(f"round-reconcile: charges exceed the allocation by USD {report['over_allocation_usd']:.6f}; "
              "nothing is released.")
    return 0
