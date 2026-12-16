# Rolling runner client

Synthetic data. Clinically unreviewed.

`run-agent --episode-type rolling` runs rolling episodes. It uses the
`/rolling/*` protocol and the existing runner's provider adapters,
caps, retries, rate limiter, spend guard and private evidence format.

```sh
SYNTHICU_SCORER_TOKEN=mock-local-only synthicu run-agent --episode-type rolling --provider mock \
  --cohort data/dev --out data/quickstart/runs/rolling-smoke
```

As for the single-time runner, supply the scorer credential through its existing
environment setting. Credentials never belong in a config or command argument.
This command uses a fixed mock policy, with no provider call. Its answers are
smoke inputs, not a clinical or chart-reading baseline.

Rolling mode selects every stay in the managed visible cohort. It needs no
single-time task file and copies none. Split, family and sample filters are
refused. `window_checkpoints` is fixed at 12: admission + 4 h through + 48 h.
The server can finish earlier when a discharge becomes visible or 15 minutes before a CPR start. No checkpoint
is scheduled after a visible discharge. A reset refused
with HTTP 422 is reported as `checkpoint_unavailable`, unscored: the stay
has already left, its admission anchor is unavailable at the first checkpoint,
or that checkpoint falls later than 15 minutes before a CPR start. The runner does not guess which. Such a stay has no scheduled
checkpoint and is out of every denominator. Remote rolling runs and
whole-stay mode are outside this client.

## Checkpoint context and limits

Every checkpoint creates a new model adapter and a new conversation. The first
user message contains the current public questions, their as-of time and exactly
the preceding submission as `previous_submission` (null at checkpoint 1).
Earlier messages, tool observations and provider reasoning items do not cross
the boundary. Script hooks restart their result count at each checkpoint.

Both OpenAI models retain the delivered Responses transport. Native output
items are replayed within a checkpoint; closing its adapter drops that state.
The service tier and reasoning-context settings, model version evidence,
Anthropic accounting and redaction rules remain the shared runner's rules.

Action, turn, token and active-time caps restart at each checkpoint.
`max_tool_calls` counts every call, including the submission, and must be at
least 2 for rolling runs. The model is told one fewer reading action, leaving
its last allowed call for submission. For example, a cap of 3 allows 2 reads
and a submission. Reading past that stated budget still ends the checkpoint
as `tool_limit` under the shared loop.

The rate limiter and spend guard are shared across the run. An accepted
malformed item is still a submitted checkpoint: the server scores its items independently and
returns that exact submission in the next brief. The single-time malformed
submission correction rule is unchanged.

## Stops

Every scheduled checkpoint counts.

A model fault is a checkpoint with no accepted submission because of a cap, no
tool call, a refusal, the output limit or a second malformed `submit_answer`. The harness
closes the episode with `reason: model_stop`. The server then scores that
checkpoint and every later scheduled one as skipped: 0 for each answer and -1
for each review, as for a missing review. A skipped checkpoint is not counted as
malformed. The stay's checkpoint score is its mean over the scheduled
checkpoints, skips included. A model that answers checkpoints 1 to 3 perfectly
and then stops at 4 of 12 scores 3/12, not 1.

Anything else that stops a checkpoint is a technical fault: a provider error, a
tier mismatch, `replay_integrity`, a harness error, an uncertain tool outcome,
a spend stop, or an accepted submission lost to a round evidence failure. A
technical fault is not scored. The harness closes with `reason: technical` and
`from_index` set to the fault checkpoint when the fault is final or the stay is rerun. The server drops any scored result
from that checkpoint on and counts it and every later scheduled checkpoint as
unscored. Unscored checkpoints are out of every score's numerator and denominator; they stay in the scheduled count, where they are unresolved under the 2% rule.

On the round path (`rolling_episode(..., rerun=True)`) the first technical
fault gets one rerun: one fresh episode of the whole stay, at an episode
boundary, with new model contexts from checkpoint 1. If the rerun finishes, its
scores stand. The first attempt stays in the trace, unscored, after a
`stay_rerun` event; rerun events carry `stay_attempt: 2`. The result records
`stay_rerun` with the first fault's status and checkpoint. If the rerun also
fails at checkpoint k, checkpoints 1 to k-1 keep their scores and k onwards are
unresolved. A spend stop gets no rerun: the run has stopped.

On a plain run there is no in-run rerun. A retryable provider failure or a tier
mismatch gets the existing one fresh attempt on resume, at the unfinished
checkpoint, and stays unscored until then. A spend stop keeps the episode
resumable. A technical fault that is not retryable, such as a second failure,
is final: the checkpoints before it keep their scores and the rest are
unresolved.

## Private evidence and resume

Each stay has one trace per attempt. `checkpoint_start` resets conversation
indices, while request IDs remain unique within the attempt. The existing
`trace.expand()` rebuilds retained tool messages and row maps. Every rolling
read has the same full observation, bounded agent message, effective window,
private source join and returned model information as a single-time read.
Submissions are labelled `no_record_read`.

`checkpoint_commit` durably records the accepted submission and the full server
transition response. That response includes the next brief and stays private.
The finishing context receives only the current acknowledgement, with no next
checkpoint. A `checkpoint_end` is an accounting record, not an independently
scored episode. Only the final `/rolling/score` response supplies metrics.

On `--resume`, the runner verifies its existing code, dataset, config and ID-key
identity. It starts a fresh local server, restores confirmed submissions through
`/rolling/step` and compares the public briefs and transitions with the retained
records. Restored checkpoints make no provider calls. The first unfinished
checkpoint then starts with a new context and its preceding submission.
Replays have separate `checkpoint_replay` events and add no model usage.

The full spend and rate history, including uncertain reservations, is retained.
An operator can raise the operational spend cap on resume as in the single-time
runner. A confirmed submission with no final checkpoint evidence is retained
but stops unscored as `checkpoint_evidence_incomplete`, before another provider
call. Investigate the preserved trace rather than repeat an acknowledged model
checkpoint. Unconfirmed interrupted requests retain their uncertainty; the
fresh server is restored only as far as confirmed submissions.

Submissions pass through the existing redactor before being sent, so the exact
accepted and saved payloads agree. Episode credentials remain held until the
whole stay's final trace write and cleaned result, then leave the live pattern.
All output stays under the existing private `data/` output boundary.

`private/summary.json` has a separate `rolling` block with the checkpoint and
balanced revision means across stays, complete and incomplete stay counts and
stays without checkpoints. Beside the scores it has the scheduled, finished, skipped
and unresolved checkpoints, the unresolved share and its over-2% flag, and the
scheduled and finished stays. A checkpoint is finished when it has an accepted
submission, malformed or not. A finished stay has every scheduled checkpoint
finished. A separate block, `finished_stays_only`, labelled "score on finished
stays only", gives the checkpoint and revision means on finished stays. It is
never the headline. A stay with no counts (an unscored stay awaiting
`--resume`) sets the flag. This local rolling telemetry and its coverage flag are
not leaderboard eligibility; the flag can also fire on an unknown schedule. `private/scoring.json` retains the server's full per-stay
metrics, including the four counts, rewards, checkpoint diagnostics and unfiltered
stop reason, with the full summary. Both files have mode `0600` inside the `0700`
private directory.
`results.json` uses the closed public allowlist in [RUNNER.md](RUNNER.md):
execution and resource accounting only, including restored checkpoint counts
and rerun reasons. The public `stop_reason` retains only the existing step/state
values `discharge`, `window`, `checkpoint_limit` and `abandoned`; unknown values
stay private. It contains no reward, scorer metric, checkpoint diagnostic
or score-derived aggregate. Completed and resumed stays use the same projection.
All complete and partial JSONL traces also live under `private/`, use mode
`0600` and remain the resume authority. Only projected `results.json`, plain
`run.json`/`storage.json` metadata and the process lock remain in the run root.
The full run folder and printed scores stay with the trusted harness; this
layout does not authorise publication or an agent mount. Changed-code runs
still need a new output directory; old root traces are not silently migrated.
The generic runner tables report `mean_reward` as a percentage: each scored stay's
checkpoint mean, skips included, so it agrees with the rolling checkpoint mean. A
stay is scored when it has at least one scored checkpoint. Revision points remain
separate from the checkpoint reward.
All-attempt token and spend totals include preserved partial attempts.

## Local checks

Maintainers ran further checks that are not shipped; the public tree ships
[tests/test_public_release.py](../tests/test_public_release.py).
These are software checks, not live-model or clinical validation. A claim that
rests on them should record the exact tested commit, commands, results and
limitations.
