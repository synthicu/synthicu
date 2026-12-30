# Test your own model

Synthetic data. Clinician-designed.

First [install](INSTALL.md) SynthICU. A hosted model costs money, and one question can take 40 calls, so set a spending limit with your provider.

## Install the kit

Inspect needs its own environment and Python 3.12:

```sh
python3.12 -m venv .venv/kit && . .venv/kit/bin/activate
python -m pip install -r requirements-lock.txt
python -m pip install --no-deps --no-build-isolation .
python -m pip install -r integrations/inspect/requirements.txt
```

Also install your provider's Python package, such as `openai`, and set its key. In a new terminal, type `. .venv/kit/bin/activate` first.

## Ask ten questions

The kit first checks the practice files. Copy the SHA-256 of `PUBLIC_TREE_MANIFEST.json` from <https://synthicu.ai/>.

```sh
export INSPECT_MODEL=openai/your-model MANIFEST_SHA256=the-value-from-the-site
inspect eval integrations/inspect/synthicu_task.py@synthicu_practice --model "$INSPECT_MODEL" \
  -T agent=model -T cohort=data/dev -T limit=5000 --sample-shuffle 7 --limit 10 \
  -T trusted_manifest=PUBLIC_TREE_MANIFEST.json -T trusted_manifest_sha256="$MANIFEST_SHA256" \
  --no-fail-on-error --max-retries 2 --timeout 600
```

- For your own OpenAI-compatible server, set `LOCAL_BASE_URL` (it ends in `/v1`) and `LOCAL_API_KEY`, install `openai` and use the model name `openai-api/local/your-model`.
- For all 730 questions, leave out `--limit 10`.
- `data/v0` has 7,021 questions and one run takes at most 5,000. So use `-T cohort=data/v0`, leave out `--limit 10` and run each type by itself with `-T family=`: `allergy`, `first_time`, `latest_value`, `medication`, `pending`, `revision`, `score_at_time`, `trend` and `update`. Write one sentence for each type.

If a run stops, `inspect eval-retry logs/<file>` goes on where it ended. After each run, see how many questions were scored and what doing nothing earns on them:

```sh
python - <<'PY'
from inspect_ai.log import list_eval_logs, read_eval_log
from synthicu.tasks.score import do_nothing_line

log = read_eval_log(list_eval_logs("logs")[0])
samples = log.samples or []
scored = [s.id for s in samples if s.scores and not s.scores["practice_reward"].reason]
print("Asked", len(samples), "scored", len(scored))
print(do_nothing_line(log.eval.task_args.get("cohort", "data/dev") + "/tasks.jsonl", scored))
PY
```

Inspect's mean leaves out questions that ended in an error.

## Keep the answers away

Give a model only the kit's tools. The `data` and `logs` folders and the chart page hold answers. If your model can run code, run it where it can't read them.

Ask one question at a time. Other questions about the same stay give answers away.

## How a score is made

Each question earns 0 to 1. Whole numbers must match exactly. Other numbers and times have a small tolerance, and lists earn part marks. A wrong unit scores 0.

Sometimes the published rules leave the answer open. The model can then set `boundary_flag` to `true`:

| Right answer | No flag | Flag |
|---|---|---|
| The rules settle it | 1 | 0.5 |
| The rules leave it open | 0.5 | 1 |

## What to say with a score

> On N scored of M asked practice questions of data/dev in SynthICU 0.1.1, model X scored Y%. Doing nothing scores Z% on the same questions. This shows no clinical skill, and it cannot be compared with a sealed round, because the practice questions are public.

## Use your own program

`synthicu serve --cohort data/dev` gives the same tools, questions and scores over HTTP. `synthicu serve --help` says how to start.

If you have the answers already, `synthicu score --tasks data/dev/tasks.jsonl --responses answers.jsonl` scores them. Each line of the file holds one answer: `{"task_id": "S00001-LV-01", "answer": 94}`. A question without a line scores 0.
