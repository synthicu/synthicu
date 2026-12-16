# SynthICU practice tasks in Inspect

Synthetic data. Clinically unreviewed.

This optional integration runs the package's public practice questions in
Inspect. Each question shows the chart as it stood at one fixed time, and the
practice-data scorer scores the answer. It does not reproduce the
leaderboard's method or the rolling evaluation (`docs/ROLLING.md`), and it is
not a clinical validation. The kit has been tested with Inspect's mock model,
and run once with a real model, through Inspect's OpenAI provider, on three
practice tasks. It runs from the root of a
compatible SynthICU public distribution.

## Prerequisites

Work from the root of a hash-verified SynthICU **public practice distribution**.
The release root is the folder that holds `integrations/inspect/`. It must have
the permitted practice visible tables, manifest and scored task file together
in data/dev or data/v0. The integration does not retrieve or generate assets or
read a substitute task file. If the task file did not ship with the cohort,
stop: the workflow is not available for that distribution.

What each mode checks:

- Scripted mode (the default) checks only how the cohort folder is laid out.
  The cohort must be `data/dev` or `data/v0` under the release root, with no
  symbolic links at the cohort path, its parent data directory, the required
  manifest and task file, the visible directory or its immediate entries, and
  hold only `visible/`, `manifest.json`, `tasks.jsonl` and
  optionally `tasks.summary.json`. It does not check the files' bytes or where
  they came from. It calls no model, but the stay summaries it reads are kept
  in the Inspect log.
- Model mode checks the same layout. It also checks every file it reads
  against a release inventory manifest that you name and a SHA-256 pin for
  that manifest that you supply, then reads only its own verified copy.

Neither mode can prove that a cohort is the public one. Another cohort laid
out the same way runs in scripted mode, and in model mode too if you give a
manifest and pin that match it. Supply only the public practice cohort that
ships with the release. A score from any cohort other than a published
practice cohort is not a SynthICU practice score.

Inspect changes directory to the task file's folder while it builds and runs a
task. The task therefore reads `cohort` and a relative `trusted_manifest`
against the release root, not against the folder you run from.

## Install

Use a fresh virtual environment for the kit, apart from the one you use for
release checks. Inspect adds about 50 packages that are not in the release
lock. From the release root, with CPython 3.12 (see `docs/INSTALL.md` for the
exact build), replace the two example paths. Get `synthicu-0.1.0-py3-none-any.whl`
from the assets on the matching GitHub release named in the
[release information](../../docs/v1/PUBLIC_README_v1.md#release-information).
From the root of a verified release checkout, you can use
`python -m pip install --no-deps .` in place of the wheel install command.
Keep the trailing `&&` so a failing step stops the rest whether you paste the
block at once or line by line.

    unset PYTHONPATH PYTHONHOME &&
    python3.12 -m venv /path/to/kit-venv &&
    . /path/to/kit-venv/bin/activate &&
    python -m pip install --require-hashes --no-deps -r requirements-lock.txt &&
    python -m pip install --no-deps /path/to/synthicu-0.1.0-py3-none-any.whl &&
    check_status=0 &&
    { check_output=$(synthicu selfcheck --lock requirements-lock.txt 2>&1) || check_status=$?; } &&
    printf '%s\n' "$check_output" | awk -v status="$check_status" '
      { print }
      $0 == "Environment differs from the lock:" { listing = 1; next }
      listing && /^- / {
        differences++
        if ($0 ~ /^- (python-version: expected 3\.12\.14, installed 3\.12\.[0-9]+|platform-(system|machine): expected [A-Za-z0-9_]+, installed [A-Za-z0-9_]+)$/) patch++
        next
      }
      { listing = 0 }
      END {
        print "Self-check exit code:", status
        if (status == 1 && differences > 0 && differences == patch) exit 0
        exit status
      }' &&
    python -c "from pathlib import Path; from synthicu.selfcheck import read_lock; print('\n'.join(f'{k}=={v}' for k, v in sorted(read_lock(Path('requirements-lock.txt')).packages.items())))" > /path/to/kit-venv/lock-constraints.txt &&
    python -m pip install -c /path/to/kit-venv/lock-constraints.txt -r integrations/inspect/requirements.txt &&
    python -m pip check

With the published wheel, two steps need a connection: the first and last
`pip install`, which read the package index. Installing from the checkout can
also need a connection for build dependencies. Use the wheel for the offline steps below.

Self-check runs before Inspect is installed. It exits 0 only when the reported
interpreter, platform and installed dependency versions match the lock (CPython
3.12.14 on Linux x86_64).
If only the CPython 3.12 patch, the operating system or the machine differs,
the block prints those differences and the exit code and goes on. This is
meant to let it finish on macOS 12 or later (Apple silicon or Intel) as well as
Linux. It has finished on one Mac (Apple silicon, macOS 27.2); Intel Macs and
older macOS releases are untested. When checked by download, every locked wheel
and every wheel Inspect added was published for CPython 3.12 on macOS 12 or
later (pyarrow has no macOS 11 wheel).
Any package difference, or any other self-check failure, stops the block. The constraints file holds every locked version
without its hashes, so pip stops rather than change a locked version while it
adds Inspect. After that step, `synthicu selfcheck` lists Inspect's packages as
"not in lock" and exits 1. A Python patch or platform difference recorded
before installing Inspect can appear again. Any new version mismatch means the install went wrong. Do
not install Inspect into the environment you use for release checks.

To install offline, add `--no-index --find-links /path/to/kit-wheelhouse` to
the first and last `pip install`. Keep that wheelhouse for the kit alone. Make
it on a connected machine of the same platform as the offline one (CPython
3.12 on the same operating system and machine, with an operating system
release, and on Linux a glibc, no newer than the offline one's; pip picks
wheels for the release it runs on): run the block above there, which makes the
constraints file, then, from the release root in that kit environment, run

    python -m pip download --only-binary=:all: --require-hashes --no-deps -r requirements-lock.txt -d /path/to/kit-wheelhouse &&
    python -m pip download --only-binary=:all: -c /path/to/kit-venv/lock-constraints.txt -r integrations/inspect/requirements.txt -d /path/to/kit-wheelhouse

and copy the wheelhouse to the offline machine. The block makes its own
constraints file there. The locked wheels are checked against their hashes at
install; Inspect's are not, because the lock does not list them.

## One command

Offline scripted wiring check from the public release root, in the kit
environment (no model requests):

    inspect eval integrations/inspect/synthicu_task.py@synthicu_practice --model mockllm/model -T cohort=data/dev -T limit=2

The script reads the stay summary and submits a fixed placeholder. This is not
a meaningful score baseline. To evaluate an authorised model with Inspect tool
calling, set `INSPECT_MODEL`, `TRUSTED_MANIFEST`, and `TRUSTED_MANIFEST_SHA256`
to your model ID, manifest path, and independently verified digest, then run:

    inspect eval integrations/inspect/synthicu_task.py@synthicu_practice --model "$INSPECT_MODEL" -T agent=model -T cohort=data/dev -T limit=10 -T trusted_manifest="$TRUSTED_MANIFEST" -T trusted_manifest_sha256="$TRUSTED_MANIFEST_SHA256"

Model mode also needs your model provider's Python package in the kit
environment, for example `openai` for an `openai/...` model. Install it with
the same constraints file as the install block above.

Use the release inventory manifest from the authorised publication, kept
outside the cohort, and its SHA-256 from a separately trusted publication
(<https://synthicu.ai/> for v0.1.0) or
operator-controlled pin. Do not derive the pin from the candidate copy to pass
this check. The manifest must list the exact files for the selected cohort
under its release-relative path, with byte lengths and SHA-256 hashes. The
adapter verifies the manifest pin, inventory and consumed file bytes and loads
only the verified private copy. A missing trusted pin, missing scored tasks,
unexpected file or byte mismatch stops model mode. The pin establishes
integrity relative to your trusted source, not authorisation on its own.
Model-mode verification requires POSIX descriptor-based file access.

The manifest is read and hashed before its pin is checked, and parsed only
after the pin matches. A relative manifest path is resolved from the release
root; an absolute path is used as supplied. Either may point outside the
release folder, but the manifest must be a regular, non-symlink file outside
the cohort. Supply only a manifest you intend the kit to read. Its path is
a task argument, so it appears in the Inspect log.

Model mode sends the public task brief and chart observations to the configured
provider. Arrange your own permission and limits before that choice. Model mode
with `mockllm/model` makes no provider calls, but Inspect downloads a
tokenizer on first use, because the mock supplies no token usage. Where that
download is blocked, every sample errors with the download failure and the
log's status is `error`. To check model mode with no
network, run the offline tests below instead: one of them runs this command
through Inspect's file loader with a scripted mock model that supplies token
usage. Inspect exits 0 even when a sample errors and its display reports the
task as interrupted, so read the log's status, not the exit code.
The integration itself starts no HTTP listener; the ASGI requests are
in-process.

Give an agent only the tools, never the cohort folder or any file from it.
`visible/` holds each stay's whole record, including entries from after the
question's time, and `tasks.jsonl` holds every task's answer, so neither may
be anywhere that a tool that runs code can read. The kit gives the model the
task brief, the harness's chart tools, its submission tool and their replies.
It gives no file, folder, path or environment value. A user can add a tool by
changing the task file or by replacing its solver, for example with Inspect's
`--solver` option. A tool that runs code as your user can read the cohort
folder in the release root. In model mode it can also read the kit's verified
copy of the cohort, which the kit keeps in a new folder whose name starts
`inspect-synthicu-` in the system temporary folder and removes when Inspect
ends normally or stops on Ctrl-C. If the process is killed or terminated, for
example by `kill`, `timeout` or a closed terminal, the folder can be left
behind, readable by your user. If it is, delete it. The kit does not prevent
either.
Inspect's logs, by default `logs/` in the folder you run from, and any
`synthicu run-agent` output folder can hold earlier answers with their scores
and chart entries from other questions, which can be later than this
question's time. If you add a tool that runs code, run it where it can read
none of these folders, nor your credentials.

Inspect's ordinary evaluation logs can contain chart observations, model
responses and the task arguments; keep them under your own custody. By
default Inspect writes them to `logs/` in the folder you run from. The
`--log-dir` option, or `INSPECT_LOG_DIR` set in the environment or in a `.env`
file in that folder or a folder above it, changes that.

Optional task parameters, with their defaults and allowed values:

- `cohort`: `data/dev` (default) or `data/v0`.
- `agent`: `scripted` (default) or `model`.
- `family` and `split`: none by default; each filters the public task list.
- `limit`: 10 (1 to 5000); caps the selected tasks in harness order.
- `budget`: 12 (1 to 100); caps chart actions.
- `max_turns`: 16 (1 to 100); bounds the Inspect loop.
- `trusted_manifest` and `trusted_manifest_sha256`: none; model mode needs both.

The public harness retains control of the episode clock and the score. Inspect
reports the raw mean practice-task reward; an episode closed without a
submission gets the harness's zero and is marked not submitted. Infrastructure
failures are errors, not model scores. The Inspect loop is its own agent
policy, separate from the package's runner, `synthicu run-agent`
(`docs/RUNNER.md`).

## Inspect's limits

The kit runs each tool call before it records the call's reply in the
conversation. A submission that has reached the harness when Inspect stops a
sample for a message, token, cost or turn limit is scored, and one that has not
gets the harness's zero and is marked not submitted. In each case the log's
status stays `success`. What each limit does, as the offline tests check it
with Inspect's mock model:

- `--message-limit`: Inspect counts every message, the task brief included. It
  stops the sample when the next message would take the count over the limit,
  and in model mode it does not ask the model for a reply once the count has
  reached the limit. If the submission is the last message that fits, it is run
  and scored, and the log still marks the sample as stopped by the message
  limit, because the submission's reply does not fit. If the limit is reached
  earlier, the episode closes as a non-submission. Scripted mode follows the
  same rule. In a reply with several tool calls, a submission after the call
  that reached the limit may still run and be scored.
- `--token-limit` and `--cost-limit`: Inspect checks the total after each reply
  and before each model call. A reply that takes the total over the limit is
  not used, so a submission in it is not run: zero, not submitted. Once the
  total has reached the limit, no further model call is made. A submission
  whose reply brings the total exactly to the limit stands and is scored, and
  the sample is not marked as stopped.
- `--turn-limit`: a submission in one of the model's first N replies stands.
  A reply after the Nth is not used: zero, not submitted.
- `--time-limit` and `--working-limit`: the sample ends as an error with no
  score, whether the limit falls during a chart read or during the submission,
  and by default Inspect then fails the run. This kit does not change that.

Scripted mode calls no model, so token, cost and turn limits do not reach it.
The tests do not check a limit that falls while the harness is closing the
episode, a reply that holds several tool calls, or a token limit counted on
output tokens only.

## Offline integration tests

    python -m unittest discover -s integrations/inspect -p 'test_*.py'

Run from the release root in the kit environment. These tests use a one-stay
invented cohort and temporary task files, no remote provider, no real model and
no practice cohort. They run Inspect with a scripted agent or Inspect's mock
model against the real local harness and practice-data scorer, and check:

- right and wrong answers; a boundary item's main answer, its accepted
  alternative and a wrong answer, each with the flag given, missing, false and
  not a boolean; and a flag on a codified item. Each Inspect score equals the
  package's own `score_item` on the same item and arguments.
- runs with no submission: the harness's zero, marked not submitted.
- each limit at the points listed above, with the score of each submitted
  answer equal to `score_item`.
- the scripted and model commands above, through Inspect's file loader from a
  staged temporary release root.
- the nested function schema and the byte gate, with invented metadata and
  files.
