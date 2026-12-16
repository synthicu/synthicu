# First local chart

Synthetic data. Clinically unreviewed.

This guide opens one stay of a shipped practice cohort. It is not a model
evaluation or a clinical check.

## 1. Obtain the source and choose the environment

You need Git, the source supplied with the release and a suitable Python
installation. Obtain the source at the release tag named in the
[release information](v1/PUBLIC_README_v1.md#release-information) from
<https://github.com/synthicu/synthicu>. Enter the source checkout's root before
continuing. If access fails, stop rather than substituting restricted material.

Follow [Install the suite](INSTALL.md), choosing exactly one installation route.
Its exact snapshot is CPython 3.12.14 on Linux x86_64. The flexible route resolves
within package bounds; it does not establish tested support for every allowed
version or platform. The shell examples use a POSIX shell. Windows activation and
platform validation are not provided by this guide.

Keep the chosen virtual environment active and run the remaining commands from
the checkout root. Record the source commit with `git rev-parse HEAD` if you need
to compare or report results.

## 2. Use a shipped cohort

A cohort is a set of fictional ICU stays. No real patient file or credentialed
clinical dataset is needed. The release ships two practice cohorts, `data/dev`
(30 stays) and `data/v0` (300 stays), and cannot make new ones. `data/v0` is
one of the three cohorts the generator's clinical targets were tuned on. These
examples use `data/dev`.

Keep the shipped cohorts unchanged. Write your outputs under `data/quickstart/`,
which version control ignores in the public tree. The viewer command below writes to
a fixed file there and replaces what an earlier run wrote.

## 3. Open one stay

Write a chart viewer for stay `S00002` of `data/dev`:

```sh
synthicu viewer --cohort data/dev --stay S00002 --out data/quickstart/S00002.html
```

This stay took about 35 seconds in a test run. Larger stays take much longer,
and the command prints nothing while it runs: `S00030` took over 30 minutes.

Open `data/quickstart/S00002.html` in your browser. The static viewer presents one
stay, with an hourly as-of slider. Event time is when something happened;
availability time is when its entry became visible. See the
[clinical glossary](v1/GLOSSARY.md) for unfamiliar terms.

This developer viewing example is not an isolated agent evaluation. Do not expose
the whole cohort directory or answer-bearing task files to an evaluated agent.

## 4. Choose any further work separately

- **Local API:** [Server](SERVER.md) documents
  `synthicu serve --cohort data/dev --host 127.0.0.1 --port 8000`.
  This starts an API service, not the chart page above. Keep it local. Read the
  credential and deployment sections before using an evaluator or exposing it.
- **Baseline check:** `synthicu baselines --cohort data/dev --tasks data/dev/tasks.jsonl`
  runs the baseline agents on the shipped task file. That file contains answers
  and belongs with the evaluator, not the agent.
- **Tests:** the [public reproducibility guide](v1/PUBLIC_REPRODUCIBILITY.md#5-run-the-shipped-public-checks) describes local checks. Installing the `dev` extra provides test tools. Tests and hosted CI are not needed merely to read a chart.
- **Reproduction:** the [public reproducibility guide](v1/PUBLIC_REPRODUCIBILITY.md)
  separates source and environment checks, checks of your download by hash,
  tests, scoring and comparison with released results. Cohorts are checked by
  hash, not rebuilt.

## 5. If your next goal is a model score or citation

The baseline command checks the evaluator's local software; it does not run
your chosen model. Follow the [outside-evaluator guide](v1/OUTSIDE_EVALUATOR.md)
for the additional provider, access, budget and reporting requirements. The release does not supply a cleared response-replay workflow. Do not upload an entire evaluator run directory to fill that gap.

If you already hold answers, replace the quoted example path with your existing
responses file and run:

```sh
synthicu score --tasks data/dev/tasks.jsonl --responses "path/to/responses.jsonl"
```

This scores your answers against the shipped task file and prints a report. It does not run a model. The
[reproducibility guide](v1/PUBLIC_REPRODUCIBILITY.md#6-exercise-the-practice-data-scorer-with-local-baselines)
gives the responses format and how each line is read. Pass only task ids from
the shipped task file: a response with an unknown task id is ignored without a
warning. Use the task file of the cohort your answers came from, such as
`data/v0/tasks.jsonl` for `data/v0`. Task ids repeat across the two cohorts with
different questions, and the scorer matches by id alone, so the wrong file
gives a wrong score without a warning.

Citation: Nagendran, Myura. SynthICU: synthetic ICU records and a scoring harness for testing clinical AI agents. Version 0.1.0. Retain the
source commit and permitted data/task versions, and use the final release citation
when available; do not invent a DOI or authors. See the
[public README citation guidance](v1/PUBLIC_README_v1.md#cite-the-version-you-actually-used).

## If you cannot finish

For installation failures, record the operating system, Python version, source
commit, installation route and redacted error. For a missing command, check that
the installed environment is active. For a missing chart, check the cohort path
(`data/dev`), the stay id and that the output file was created. A wrong cohort
path can show as `KeyError: unknown stay`.

Report a reproducible software or documentation issue through the repository
issue tracker if you have access. Include expected and actual behaviour. Do not
post credentials, real patient information, restricted task material or private
traces. For a sensitive fault, use the private route in
[Reporting faults privately](../SECURITY.md).

These are documentation examples, not evidence that the commands or release checks have passed.
