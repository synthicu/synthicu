"""Command line. Each subcommand imports its module lazily; every command but selfcheck also imports the runner
to set up its arguments."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from synthicu import ChartSetError

# One fixed line for a command whose module the public tree leaves out (it holds the minimum code to run the suite).
NOT_PUBLIC = "this command is not part of the public release"


def require_module(name: str) -> None:
    """Stop with NOT_PUBLIC when a command's module is absent (the public tree). It looks for the file and imports
    nothing, not even the module's package, so a command that runs its tool in a child process still loads none of it."""
    parts = name.split(".")
    base = Path(__file__).resolve().parent.joinpath(*parts[1:])
    if not (base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()):
        raise SystemExit(NOT_PUBLIC)


def say(text: str) -> None:
    """A line for the person who waits. It goes to stderr at once, so what a script reads from stdout stays as it is."""
    print(text, file=sys.stderr, flush=True)


@contextmanager
def still_working(every: float = 30.0):
    """Say now and then that the work goes on."""
    start, over = time.monotonic(), threading.Event()

    def tell() -> None:
        while not over.wait(every):
            say(f"Still working, {time.monotonic() - start:.0f} seconds so far.")

    teller = threading.Thread(target=tell, daemon=True)
    teller.start()
    try:
        yield
    finally:
        over.set()
        teller.join()  # so no such line comes after the end


def say_how_long(stay_id: str, stay) -> None:
    """Say at once that the chart is being made, and then how long that takes on this computer.

    Nearly all of the time goes into the answers of each hour. An hour of one practice stay costs seven times as much as
    an hour of another, so the length of the stay does not tell. The middle hour is made once for the clock alone.
    """
    from synthicu.viewer.build import _precompute_answers, hour_grid

    hours = hour_grid(stay)
    say(f"Making the chart of {stay_id}, which has {len(hours)} hourly views.")
    start, middle = time.monotonic(), len(hours) // 2
    _precompute_answers(stay, hours[middle:middle + 1], None)
    say(f"That takes about {max(1, round((time.monotonic() - start) * len(hours) / 60))} min on this computer.")


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except ChartSetError as exc:  # one line that names the file or the two sets, and no traceback
        raise SystemExit(str(exc)) from None


def _main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="synthicu", description="Synthetic ICU EHR. Synthetic data. Clinician-designed.")
    sub = p.add_subparsers(dest="cmd", required=True)

    ck = sub.add_parser("selfcheck", help="compare the installed environment with a dependency lock")
    ck.add_argument("--lock", type=Path, default=Path("requirements-lock.txt"),
                    help="hashed dependency lock (default: requirements-lock.txt in the current directory)")

    g = sub.add_parser("generate", help="generate a cohort (not in the public release)")
    g.add_argument("--n", type=int, default=300)
    g.add_argument("--seed", type=int, default=20261007)
    g.add_argument("--out", default="data/v0")
    g.add_argument("--workers", type=int, default=None,
                   help="maximum generator processes (default: min(8, CPU count); 1 runs serially)")

    lt = sub.add_parser("lint", help="coherence checks on a cohort (not in the public release)")
    lt.add_argument("--cohort", default="data/v0")

    tk = sub.add_parser("tasks", help="generate task items")
    tk.add_argument("--cohort", default="data/v0")
    tk.add_argument("--out", default=None, help="default: tasks.jsonl in the cohort folder")
    tk.add_argument("--update-per-stay", type=int, default=1, help="target update items per stay (positive integer)")
    tk.add_argument("--revision-per-stay", type=int, default=1, help="target revision items per stay (positive integer)")
    tk.add_argument("--seed", type=int, default=20261007)

    sc = sub.add_parser("score", help="score responses against task gold")
    sc.add_argument("--tasks", required=True)
    sc.add_argument("--responses", required=True,
                    help="one JSON object a line: task_id, answer, boundary_flag. A question in --tasks without a line scores 0")

    bl = sub.add_parser("baselines", help="run the baseline agents and print scores")
    bl.add_argument("--cohort", default="data/v0")
    bl.add_argument("--tasks", default=None, help="default: tasks.jsonl in the cohort folder")

    fx = sub.add_parser("export-fhir", help="write FHIR R4 bundles")
    fx.add_argument("--cohort", default="data/v0")
    fx.add_argument("--out", required=True)
    fx.add_argument("--as-of", default=None)
    fx.add_argument("--no-validate", action="store_true",
                    help="skip FHIR R4B model validation (validation is enabled by default)")

    dc = sub.add_parser("dictionary", help="write the display dictionary for the visible tables (static; no regeneration)")
    dc_target = dc.add_mutually_exclusive_group(required=True)
    dc_target.add_argument("--cohort", default=None,
                           help="write <cohort>/visible/dictionary.json and set its sha256 in the cohort's manifest, if the manifest lists hashes")
    dc_target.add_argument("--out", default=None, help="write to this file")

    vw = sub.add_parser("viewer", help="write a single-file HTML viewer for one stay")
    vw.add_argument("--cohort", default="data/v0")
    vw.add_argument("--stay", required=True)
    vw.add_argument("--out", required=True)
    vw.add_argument("--with-oracle", action="store_true")
    vw.add_argument("--with-answers", action="store_true",
                    help="add what our rules answer at every hour: a minute for a short stay, 40 for one of three weeks")

    sv = sub.add_parser("serve", help="run the HTTP server", formatter_class=argparse.RawDescriptionHelpFormatter, description=(
        "Give your own program the chart tools, the questions and the scores over HTTP.\n\n"
        "1. Set SYNTHICU_SCORER_TOKEN to a word of your own and start the server. /docs on it lists every request.\n"
        "2. POST /env/reset with the header X-Scorer-Token and {\"task_id\": \"S00001-LV-01\"} gives the question and an agent_token.\n"
        "3. POST /env/step with the header X-Episode-Token: <agent_token> and {\"episode_id\", \"name\", \"arguments\"} calls a tool.\n"
        "   GET /agent/tools lists them. Only submit_answer ends the question: when `remaining` is 0, ask for the answer once and stop.\n"
        "   Give the model `observation`, which can hold 150,000 characters. `observation_text` is cut at 24,000 and loses the newest rows.\n"
        "4. GET /env/state/<episode_id> with X-Scorer-Token gives the reward.\n\n"
        "Give a model the agent_token only: never the scorer token and never the cohort folder, which holds the answers."))
    sv.add_argument("--cohort", default="data/v0", help="default: data/v0")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)

    pf = sub.add_parser("profile", help="aggregate calibration profile of a real demo dataset or a synthetic cohort (not in the public release)")
    pf.add_argument("--source", required=True, choices=["eicu-demo", "mimic-iv-demo", "synthetic"])
    pf.add_argument("--path", required=True, help="the dataset folder or the cohort folder")
    pf.add_argument("--out", required=True, help="folder for the aggregate files (for real data, refused in a git work tree unless git ignores it)")
    pf.add_argument("--date", required=True, help="YYYY-MM-DD, written into the outputs; no clock is read")

    cr = sub.add_parser("calibration-report", help="Markdown gap report: real profiles against a synthetic profile (not in the public release)")
    cr.add_argument("--real", required=True, action="append", help="a profile folder of a real dataset; repeat for more")
    cr.add_argument("--synthetic", required=True, help="the profile folder of a synthetic cohort")
    cr.add_argument("--out", required=True, help="the Markdown file to write")

    tr = sub.add_parser("tuning-report", help="developer tool: measure every clinical tuning target on one or more cohorts "
                                              "(reads the oracle tables; never give the output to an agent) (not in the public release)")
    tr.add_argument("--cohort", required=True, action="append", help="a cohort folder; repeat to pool several")
    tr.add_argument("--before", default=None, help="a cohort folder generated before the change, shown beside each value")
    tr.add_argument("--out", required=True, help="the Markdown file to write")
    tr.add_argument("--json", default=None, help="also write the report as JSON to this file")

    argv = sys.argv[1:] if argv is None else argv
    # A broken or missing runtime dependency is what selfcheck is meant to report.
    # Keep that path usable before the runner (and its dependencies) can import.
    if argv[:1] != ["selfcheck"]:
        from synthicu.runner.cli import add_parser, add_reconcile_parser

        add_parser(sub)
        add_reconcile_parser(sub)
        if argv[:1] == ["run-agent"]:
            from synthicu.runner.cli import protect_parser

            protect_parser(p)
    args = p.parse_args(argv)

    if args.cmd == "selfcheck":
        from synthicu.selfcheck import check_environment

        return check_environment(args.lock)
    elif args.cmd == "run-agent":
        from synthicu.runner.cli import execute

        return execute(args)
    elif args.cmd == "round-reconcile":
        from synthicu.runner.cli import execute_reconcile

        return execute_reconcile(args)
    elif args.cmd == "generate":
        if args.workers is not None and args.workers < 1:
            g.error("--workers must be at least 1")
        require_module("synthicu.generator.cohort")  # the generator stays private: one fixed line
        from synthicu.generator.cohort import generate_cohort

        generate_cohort(n=args.n, seed=args.seed, out=args.out, workers=args.workers)
    elif args.cmd == "lint":
        import json

        require_module("synthicu.generator.lint")  # the generator stays private: one fixed line
        from synthicu.generator.lint import run_lint

        report = run_lint(args.cohort)
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    elif args.cmd == "tasks":
        from synthicu.tasks.generate import generate_tasks

        generate_tasks(cohort_path=args.cohort, out=args.out or Path(args.cohort) / "tasks.jsonl", seed=args.seed,
                       update_per_stay=args.update_per_stay, revision_per_stay=args.revision_per_stay)
    elif args.cmd == "score":
        from synthicu.tasks.score import score_files

        print(score_files(args.tasks, args.responses))
    elif args.cmd == "baselines":
        from synthicu.tasks.baselines import run_baselines

        print(run_baselines(args.cohort, args.tasks or Path(args.cohort) / "tasks.jsonl"))
    elif args.cmd == "export-fhir":
        from synthicu.export.fhir import FHIRValidationDependencyError, export_cohort

        try:
            manifest = export_cohort(cohort_path=args.cohort, out=args.out, as_of=args.as_of,
                                     validate=not args.no_validate)
        except FHIRValidationDependencyError as exc:
            fx.error(str(exc))
        if manifest["id_key"] == "random per process":
            print("warning: FHIR ids change between command runs because SYNTHICU_ID_KEY is unset or empty; "
                  "set it to the same private value for each run to keep ids stable.", file=sys.stderr)
    elif args.cmd == "dictionary":
        from synthicu.export.dictionary import cohort_dictionary_path, write_dictionary

        if args.cohort is not None:
            # record.store holds the manifest helpers, so this command loads no generator module.
            from synthicu.record.store import read_manifest, record_dictionary_hash

            target = cohort_dictionary_path(args.cohort)
            if not target.parent.is_dir():
                dc.error(f"{args.cohort} is not a cohort folder (no visible/ inside)")
            try:  # read before the dictionary is written, so a bad manifest leaves the folder as it was
                manifest = read_manifest(args.cohort)
            except ValueError as exc:
                dc.error(f"{exc}. Nothing was written")
            try:
                print(write_dictionary(target))
            except OSError as exc:
                dc.error(f"cannot write the dictionary: {exc}")
            try:
                changed = record_dictionary_hash(args.cohort, target, manifest)
            except OSError as exc:
                dc.error(f"{target} is written but manifest.json could not be updated: {exc}")
            if changed:
                print("manifest.json: sha256 of visible/dictionary.json updated")
        else:
            separators = tuple(sep for sep in ("/", os.sep, os.altsep) if sep)
            if not args.out or args.out.endswith(separators) or Path(args.out).is_dir():
                dc.error(f"--out needs a file path, not a folder or an empty path (got {args.out!r})")
            try:
                target = write_dictionary(args.out)
            except OSError as exc:
                dc.error(f"cannot write the dictionary: {exc}")
            print(target)
            resolved = target.resolve()
            cohort = resolved.parent.parent
            if resolved == cohort_dictionary_path(cohort) and (cohort / "manifest.json").exists():
                # The file is a cohort's own dictionary, and --out does not touch the manifest that hashes it.
                print(f"note: manifest.json in {cohort} was not updated. Use `synthicu dictionary --cohort {cohort}` "
                      "to write a cohort's dictionary and keep its sha256 in step, if the manifest lists hashes.", file=sys.stderr)
    elif args.cmd == "profile":
        require_module("synthicu.calibration.profile")
        from synthicu.calibration.profile import run_profile
        from synthicu.calibration.reading import SourceError

        try:
            for file in run_profile(args.source, args.path, args.out, args.date):
                print(file)
        except (ValueError, SourceError, OSError) as exc:
            pf.error(str(exc))
    elif args.cmd == "calibration-report":
        require_module("synthicu.calibration.report")
        from synthicu.calibration.report import write_report

        try:
            print(write_report(args.real, args.synthetic, args.out))
        except (ValueError, OSError) as exc:
            cr.error(str(exc))
    elif args.cmd == "tuning-report":
        # The report reads the oracle tables, so its code is in synthicu.devtools. This module may not
        # import that package, so the report runs as its own Python process,
        # as `python -m synthicu.devtools.tuning_report` does, on the copy of the package this one is from.
        import subprocess

        child = [sys.executable, *(["-B"] if sys.dont_write_bytecode else []), "-m", "synthicu.devtools.tuning_report"]
        require_module(child[-1])
        for cohort in args.cohort:
            child += ["--cohort", cohort]
        if args.before is not None:
            child += ["--before", args.before]
        child += ["--out", args.out]
        if args.json is not None:
            child += ["--json", args.json]
        env = dict(os.environ)
        package_root = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = os.pathsep.join(x for x in (package_root, env.get("PYTHONPATH")) if x)
        return subprocess.run(child, env=env, check=False).returncode
    elif args.cmd == "viewer":
        if args.with_oracle:
            require_module("synthicu.devtools.overlay")
            import subprocess

            return subprocess.run([sys.executable, "-m", "synthicu.devtools.overlay", "--cohort", str(args.cohort),
                                   "--stay", args.stay, "--out", str(args.out)], check=False).returncode
        from synthicu.record.store import Cohort
        from synthicu.viewer.build import build_viewer_from_cohort

        cohort = Cohort.load(args.cohort)
        if args.with_answers:
            with still_working():
                say_how_long(args.stay, cohort.stay(args.stay))
                build_viewer_from_cohort(cohort, args.stay, args.out)
        else:
            build_viewer_from_cohort(cohort, args.stay, args.out, answers=False)
        say(f"Done. Open {args.out} in a web browser.")
    elif args.cmd == "serve":
        from synthicu.tools.server import serve

        serve(cohort_path=args.cohort, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
