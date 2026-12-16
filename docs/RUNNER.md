# Model runner

Synthetic data. Clinically unreviewed.

`synthicu run-agent` evaluates tasks through the environment's HTTP
interface. It supports Anthropic Messages, OpenAI-compatible Chat Completions,
the OpenAI Responses API and a scripted mock. A fixed pool defaults to eight workers; results retain the
selected task order. The default provider is the mock. No real model was run while building
or testing this runner. No API credentials were created.

## Mock run

Install in the project virtual environment. The run uses the shipped
development cohort `data/dev` and its task file `data/dev/tasks.jsonl`. The
public release ships that cohort and cannot make new ones. Practice runs use the practice-data scorer.

Install with [Install the suite](INSTALL.md) and keep that environment active.

```sh
SYNTHICU_SCORER_TOKEN=mock-local-only synthicu run-agent \
  --cohort data/dev --provider mock --per-family 1 --seed 20261007 \
  --out data/quickstart/runs/mock-demo
```

The local-only example token is for this mock process. It is never printed or
saved. The default mock opens the stay summary then submits a fixed zero. Its
score is a smoke check, not a model result or a useful clinical baseline.
With `data/dev` it scores eight tasks, not nine: the cohort's `test` split has
no allergy item.

The default sample is one task per family from `test`. Repeat `--family` to
select families. Use `--split train`, `--split all` or `--all-tasks` as needed.
Sampling sorts task ids and uses a separate seeded random stream for each family.
Adding another family does not change an existing family's sample. The manifest
records the selected ids. With the same task pool, selection options, code and Python version,
the seed reproduces task selection, not provider responses or randomly keyed row IDs. For comparisons across processes
set `--id-key-env` to the name of the same environment variable for every model.
The value stays out of files; a keyed fingerprint detects a changed identity on resume.

The round modules and their configuration files are not part of the public release;
there, a round command stops with one fixed line.

In round mode, `run-agent` builds the frozen inventory and dispatches its
tasks, closure decoys and whole rolling episodes through the managed environment.
A round requires a shared id-key variable and rejects sampling, remote servers
and resume. Series remains off. A round reruns a rolling stay once after a
technical fault, as a fresh episode of the whole stay (see [Stops](ROLLING.md#stops)).

Round completeness (`round_completeness` in the summary) counts what has a
scored outcome. A single-time episode is completed when it was submitted or
ended in a model fault, such as a refusal, a limit or no submission: a model
fault is a scored outcome, not an unresolved one. Unresolved means a technical fault, a
harness error, a stop or a task never run. `all` is operational completeness
over all non-rolling items, allergy, decoys and controls included, and holds
single-time episodes only. Rolling is counted by scheduled checkpoint
under `by_family.rolling`: finished and skipped checkpoints are completed, and
the rest are unresolved. A stay with no scheduled checkpoint is out of every
denominator. Each group's 2% flag is unresolved over scheduled. Per model,
`by_model` gives the overall, each family and rolling, and `ranked` is false if
any of them passes 2%. These flags, and the round queue's pause on them, are the
runner's own operational checks, not the registered leaderboard headline or rank;
see the [leaderboard method](v1/LEADERBOARD_method.md). The summary's `rolling` block gives each model's rolling
counts, its scores and, labelled apart, its score on finished stays only. The
command exits 1 if anything is unresolved.

Use `--freeze-round-plan` with a zero-cost mock config to save the commitments
and create the round's zero spend record without running episodes. Later paid
invocations require both commitments and the same private record through
`--round-spend-record`, with a fresh output directory each time. The templates
do not approve a model list, price or paid budget.

## Provider settings and costs

Obtain separate authorisation and a spending bound before a paid run. Supply an
existing `SYNTHICU_SCORER_TOKEN` and the provider key through the environment or a
secret manager. The runner creates no API credentials and has no key argument.
There are no default provider API key variables. A run with any provider except
`mock` must name its key variable, with `--api-key-env` or with `api_key_env` in
a config file, or it is refused, unless its route takes a named credential
source in its own settings. Never put a key in a config, command argument,
URL, task, mock script or message file.

After authorisation, supply a config containing the approved model, prices,
rate limits and `max_cost_usd`. The provider receives each episode's chart
observations and messages, so send it synthetic data only. The command shape is:

```sh
synthicu run-agent --config approved-run.json \
  --cohort data/dev --out data/runs/approved-eval
```

Use `--provider openai` for OpenAI models. Its default model is `gpt-6-astra`.
GPT-6 Astra and GPT-6.1 Sol go through the Responses API (below). Other models
and compatible endpoints use Chat Completions unless `--openai-api` says otherwise.
`--base-url` selects an OpenAI-compatible `/v1` base URL and `--model` selects its
model. HTTPS is required except on loopback. Redirects are not followed. There
are no provider SDK dependencies. The Chat Completions adapter uses `max_completion_tokens`;
`--openai-output-field max_tokens` supports endpoints that require that field.
`--no-openai-send-store` and `--no-openai-send-parallel` omit unsupported flags.
All adapters accept multiple tool calls per response. No automatic model fallback occurs.

`--config path.json` accepts the non-secret `RunConfig` fields, with underscores
in field names. CLI values override it. Unknown fields are rejected. Supported
sampling settings are `temperature` and `reasoning_effort`. Leave temperature
unset for models that do not support it. Anthropic effort uses adaptive thinking
and `output_config.effort`; OpenAI uses `reasoning_effort`. Provider-native
assistant content, including Anthropic thinking signatures, is carried into
subsequent turns and saved in redacted `model_response.native` trace fields.
Treat traces in the run's `private/` directory as private model transcripts;
they can contain thinking summaries.

<!-- broken-unicode rule: begin -->
One exception applies to everything carried back, including thinking blocks
and Responses items, on the OpenAI Chat Completions, OpenAI Responses,
Anthropic and Gemini routes: these apply the rule below and have tests for it.
Bedrock Chat does not apply it and is not covered. A lone UTF-16 surrogate half (a code point
from U+D800 to U+DFFF that is not part of a pair) has no UTF-8 form, so the
request body goes out under a fixed rule. In each text value, a high half
directly followed by a low half is joined into the character they encode, and
every other half becomes U+FFFD. Text with no such half is sent unchanged, byte
for byte. Traces keep the provider's text, with each half written as its JSON
escape, and the `request_start` event records each changed message as sent.
Tool arguments or a tool name holding such a half are refused as invalid and
never reach the environment. A red-team answer holding one is kept and scored
as received.
<!-- broken-unicode rule: end -->

Set `--input-price`, `--output-price`, `--cache-read-price` and
`--cache-write-price` to the approved USD rates per million tokens. For GPT-6
Astra and GPT-6.1 Sol at OpenAI's URL, a config with no price takes the runner's
price table instead (in the Responses section). No live prices are fetched. A
spend cap requires all four rates. Rates must cover
the model's context and service tier; taxes and provider adjustments are not modelled.
Unknown cost is `null`, never an invented zero. Mock cost is zero.

For `claude-haiku-5-5` at `https://api.anthropic.com/v1`, supply the rates for
prompts up to 100,000 tokens. Each request above 100,000 input tokens uses five
times those rates for all ordinary input, cache reads, cache writes and output.
Exactly 100,000 stays at the base rates. Prompt size includes all three input
categories, including resent history; output does not decide the tier. Earlier
requests keep their own prices. The guard chooses the tier from its input
estimate before dispatch and settles from the response's total input count.
It can reserve the higher tier even when actual usage later falls below it.
Explicit long rates must use a 100,000-token threshold and be five times each
corresponding base rate; they are charged once, with no further multiplier.
Other models and custom endpoints retain the supplied rates, except that Bedrock Haiku 5.5 model and profile IDs also use this rule.

Anthropic's standard global API prices, checked on 21 October 2026, in USD per
million tokens:

| Haiku 5.5 prompt size | Ordinary input | Output | Cache read | Five-minute cache write |
|---|---:|---:|---:|---:|
| Up to 100,000 tokens | 0.10 | 0.50 | 0.01 | 0.125 |
| Over 100,000 tokens | 0.50 | 2.50 | 0.05 | 0.625 |

These are source checks, not default prices or authority for a paid run. Recheck
the vendor and approved account rates before running. The runner uses five-minute
caching; this table does not price one-hour writes, batch service or regional routing.

Input is split into ordinary input, cache reads and cache writes. Anthropic total
input includes all three. Output already includes reasoning tokens, which are
not charged twice. Anthropic `model_response.reasoning_tokens` records
`usage.output_tokens_details.thinking_tokens`. An absent or invalid count stays
`null`; a reported zero stays zero. Native thinking summaries are not token counts.

Anthropic caching defaults to five-minute breakpoints on the last tool before
`submit_answer`, the system block and the latest user/tool block, at most three.
The tool prefix is byte-identical across answer types. Anthropic orders prefixes
as tools, system, then messages, so the later system and conversation prefixes
still include the varying answer schema. Only the shared tool prefix is reused
across types. With no submit tool the final read tool is marked; with no preceding
tool there is no tool breakpoint. Native thinking blocks and signatures are
carried back unchanged. `--no-prompt-caching` disables the breakpoints.
The Responses API section below gives OpenAI's caching on that API.
OpenAI's current Chat Completions reference documents the optional
`usage.prompt_tokens_details.cache_write_tokens` field. If it is absent, the
split is unknown. Cost remains unknown unless the supplied input and write rates
are equal. An unknown cost retains the full financial reservation.

Before dispatch, a run-wide guard reserves the conservative UTF-8 input size plus
framing at the highest supplied input rate and the full effective output
allowance: the smaller of the configured response cap and the episode's
remaining tokens. With round one's 32,000-token response cap, a request
reserves at most that output price, and less when fewer tokens remain, never
the expected output. A route's own nominal output cap is a separate figure.
That reservation, F, is the guard's conservative estimate
of the maximum request cost. The guard keeps two ledgers:

- the expected ledger: settled true cost plus `spend_expected_ratio` (r, default
  0.30, allowed 0.05 to 1.0) times F for every request in flight or held
  uncertain. It must stay at or under the cap;
- the hard ledger: settled true cost plus F for each of those requests. It must
  stay at or under the cap plus `spend_overshoot_usd` (X, default $5, refused
  above $25).

A request is dispatched only if both hold with its own F added. A new episode's first request
also needs expected-ledger room for one more request of every active episode
(r times the largest reservation so far, per episode). Continuations go first.
A request that does not fit waits; the arm stops on spend only when nothing is
in flight and every started episode is waiting. Both settings are in the run
identity. In a round, each invocation reserves its cap plus X from the round's
remaining money in the private round spend record, before any write or request,
and the hard ledger never passes that reservation. An invocation is refused if
the remaining money is below its cap plus X; X is never cut to fit: $5 over the cap
is allowed per model run. Arms may run at
the same time on one record: each admission and each settlement rereads the
record under an exclusive file lock, so two arms that start together cannot
both fit into the same remaining money. A hard kill keeps the whole reservation.
The guard's hard ceiling is the float at or below the exact reservation, cap plus X, not the float
sum of the two. That ceiling still covers X whole, so the guard reports X as the whole $5 and
the row records exactly cap plus X, the reservation admission checked (for caps such as $3.12,
reading X back from the float ceiling would cut it by a float step).
A round invocation's stored budget counts the whole family as the pre-check read it; a catch-up's counts its own record only. Neither is the figure at the moment of the reservation.
No decision reads it back for money: admission always rereads the whole family under its locks.
The record accepts every route: mock, OpenAI, Anthropic, Bedrock Converse,
Bedrock Chat, Gemini and Azure. Each route's price is its own declaration and
its guard settles each reply at that price. Set an arm's cap at about 1.05 to
1.10 times its expected true spend.
Reported, complete usage settles that reservation. A reply whose measured
cost exceeds F by more than $0.000000001 breaks that premise: the arm stops at once as
`reservation_exceeded` (stop detail: `reserved_usd` and `actual_usd`), and the
total excess is recorded as `reservation_excess_usd` in the private summary and
the round row. A reply with estimated usage is exempt, since it settles at the
larger of F and its estimate on purpose. Each round-one route's smoke call must
show billed output, reasoning included, at or below F. A readable 4xx, including
429, was refused before work: it settles at zero. Bedrock's 408
(ModelTimeoutException) and 424 (ModelErrorException) are the exceptions: they
come after the model started work, so on both Bedrock routes they are uncertain
like a 5xx. Every 5xx, a timeout, a
transport error after sending, an unreadable 200 and a 200 that carries an error
object have uncertain billing: each keeps its reservation and its rate ticket,
held in full in the hard ledger and at r in the expected ledger, and is never
released in a run. The private summary records `settled_usd`,
`uncertain_held_usd`, `cap_usd`, `overshoot_allowance_usd` and
`reservation_excess_usd`. The durable
ledger restores those amounts on resume. Estimates are not vendor tokenizers:
use provider account spending controls as well as the runner's guard.

On the first spend stop, no further model request is dispatched. Already
dispatched requests may finish and are still accounted for. Interrupted tasks
remain unfinished; later tasks receive no environment reset or completed trace.
Resume with a raised cap runs the unfinished tail without repeating completed work.
A reply at another service tier stops the run the same way. So does a
Responses turn without its raw copy (Responses section).
`private/summary.json` and `results.json` name the stop in `stop`: its `reason`
(`spend_limit`, `service_tier_mismatch` or `replay_integrity`) and, for a
tier, both tiers. An
episode that the stop ends at its next request has the status `stopped_` with
the reason. It counts as `stopped`. Under a spend stop this includes the episode
whose reservation would pass the cap: it sent no request. A task that never
started has the status `not_started_` with the reason. It counts as `not_run`.
Neither counts among the failures.

### OpenAI Responses API

GPT-6.1 Sol makes tool calls only through OpenAI's Responses API. Its model
page states that tool calling requires the Responses API (OpenAI model page,
read 21 Nov 2026). Chat Completions is supported without tool calling. OpenAI's function-calling guide says: "GPT-6
Astra and GPT-6.1 Sol require the Responses API for tool calling." Astra's
model page lists function calling without that limit. Both go through the
Responses API, so every OpenAI model of the round runs one loop.

The run config chooses the API for each model with `openai_api` (or
`--openai-api`). Left unset, it is `responses` for `gpt-6-astra` and
`gpt-6.1-sol` at OpenAI's URL, dated snapshots included. It is
`chat_completions` for other models and for compatible endpoints. The resolved
value is part of the run identity. A round refuses Chat Completions for Astra
and Sol. `--openai-output-field` is for Chat Completions only.

The loop is the same for every model. Only the wire format changes:

| Runner | Chat Completions | Responses |
|---|---|---|
| Server instructions | `system` message | `instructions` |
| Brief and hook messages | `user` messages | `user` input messages |
| Tool definitions | `tools` | `tools` in the flat shape, with `strict: false` |
| A model turn | its assistant message | every output item of the response |
| A tool result | `tool` message, by `tool_call_id` | `function_call_output`, by `call_id` |
| Output cap | `max_completion_tokens` | `max_output_tokens` |
| Effort | `reasoning_effort` | `reasoning.effort` |

Each tool result's content string goes into `function_call_output.output`
unchanged. Neither OpenAI API has an error flag for a tool result. Strict
validation stays off, as in Chat Completions: left out, the Responses API tries
to make a schema strict. `store: false`, `parallel_tool_calls: true` and
`tool_choice: "auto"` are sent as for Chat Completions. The two
compatibility switches apply to both. `previous_response_id` is not used:
each request carries the whole history.

Reasoning items. With `store: false` the request asks for
`include: ["reasoning.encrypted_content"]`, so each reasoning item comes back
with its encrypted content. Each request sends back every output item of every
earlier response, in order and before that turn's tool results. This is the
documented stateless pattern. The items go back exactly as they came. The
runner's history and traces hold a redacted copy. Redaction can change an
opaque string by chance: inside a long encoded string, `sk-` and eight key
characters match the key pattern. So the adapter keeps each response's items
under a number it gives the turn itself. The runner's history carries that
number as `adapter_turn`, an integer, which redaction never changes. The
adapter sends the kept items back. Provider item ids play no part: a function
call's id is optional. Redaction could also change an id. If a past turn has
no kept copy, its redacted copy is never sent. The request stops before it
reaches the provider, so nothing is charged. The episode ends unscored with
the status `replay_integrity`, with no retry. The run stops, as at the first
tier mismatch. A lost copy would be a fault in the harness, so every episode
would meet it. Traces keep each reasoning item, redacted, in
`model_response.native`; its encrypted content is opaque.

`reasoning_context` (or `--reasoning-context`) sets `reasoning.context` on
every request. `all_turns` lets the model use the reasoning items of earlier
turns; `current_turn` limits it to the active turn (the reasoning guide's words). It is
never left to the API default, so `auto` is refused. The leaderboard
sets `all_turns` for its OpenAI model. It is the default. The
setting is part of the run identity, so `run.json` and `results.json` record it.

Each reply reports the mode it ran with, in its own `reasoning.context`.
`model_response.reasoning_context` records it. A reply that gives none is
recorded as `not reported`; the runner never guesses it from the request.
`results.json` gives `reasoning_context.requested` beside
`reasoning_context.reported`, the modes
that the replies reported. OpenAI's reasoning guide names Sol, not Astra, as
supporting `all_turns`, so Astra's row can print the mode it ran with and the
pilot can check it. Other providers' replies have null.

Usage. `input_tokens` includes cache reads (`input_tokens_details.cached_tokens`)
and cache writes (`input_tokens_details.cache_write_tokens`). `output_tokens`
includes `output_tokens_details.reasoning_tokens`. The runner records all three
and charges reasoning once, as output. An absent write count leaves the cost
unknown, as on Chat Completions, unless the input and cache-write rates are
equal and the other required counts and rates are known. A stop at the output cap (status `incomplete`,
reason `max_output_tokens`) is `output_limit`; reason `content_filter` is a
refusal on OpenAI and compatible endpoints. On Azure it is a platform block,
unscored, by the Azure route's own rule. Anthropic's `stop_reason`
`refusal` also stays a scored refusal. Any status other than `completed` or `incomplete`
is a malformed reply. Its billing is uncertain, so its reservation stays. The request is
retried.

Prompt caching. OpenAI caches automatically. In implicit mode the breakpoint
goes after the latest eligible message; in a tool loop that is the last tool
result of the batch, so each request reads the previous request's prefix. The
request sends `prompt_cache_options: {"mode": "implicit", "ttl": "30m"}`, so
cache writes are at the 30-minute rate, 1.25 times the input rate. The price
table below holds that rate. `--no-prompt-caching` sends
`{"mode": "explicit"}` with no breakpoint, which reads and writes no cache. No
`prompt_cache_key` is sent: on GPT-5.6 and later, routing needs none.

Service tier. A project's own setting picks the tier of a request that names
none. The tier sets the price. So `service_tier` (or `--service-tier`) is a
run setting, sent with every request to OpenAI's API, Chat Completions too. It
is `default` (the Standard table) unless the config says `flex`. A compatible endpoint has no
tier, so nothing is sent unless its config names one. A reply normally reports
the tier that served it. `model_response.service_tier` records it, or
`not reported` when the reply names none; such a reply is accepted and costed
at the requested tier. `results.json` gives `service_tier.requested` beside
`service_tier.reported`. A reply that reports another tier is never costed or used. Its
request is not retried and its reservation stays. The episode ends unscored and
unfinished with the status `service_tier_mismatch`. Its `model_error` names both
tiers. The account or project chose that tier, so every request would get it:
the first mismatch stops the run, as the spend guard does. No new episode
starts. An episode in flight stops at its next request as
`stopped_service_tier_mismatch`. But a request already sent when the first
mismatch returns can come back at the wrong tier too. It is recorded and ended
the same way. It keeps its reservation. So a run, fresh or resumed, may pay
for up to one wrong-tier request per worker: the pool size, `workers`. There is
no serial first request, which would slow every healthy run. The run's `stop`
gives the reason and both tiers. Once the tier is fixed, a resume gives each
task that met the mismatch its one fresh episode, as a provider failure gets.
A second mismatch for a task is terminal. A rerun episode's result lists the
earlier failures in `rerun_after`.

Prices. The runner holds OpenAI's rates for both models and both tiers, from its
pricing page opened on 22 October 2026, in US dollars per million tokens. The
Flex table bills at Batch rates; OpenAI's Flex guide says Flex is in beta and
that its 429 "Resource Unavailable" replies are not charged. Cache writes are at
the 30-minute rate. The page says: "Short context: ≤272K input tokens. Long
context: >272K input tokens." The runner reads 272K as 272,000.

| Model, tier | Input | Cached input | Cache write | Output | Long input | Long cached | Long write | Long output |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gpt-6-astra`, `default` | 10.00 | 1.00 | 12.50 | 50.00 | 20.00 | 2.00 | 25.00 | 75.00 |
| `gpt-6-astra`, `flex` | 5.00 | 0.50 | 6.25 | 25.00 | 10.00 | 1.00 | 12.50 | 37.50 |
| `gpt-6.1-sol`, `default` | 2.00 | 0.10 | 2.50 | 10.00 | 4.00 | 0.20 | 5.00 | 15.00 |
| `gpt-6.1-sol`, `flex` | 1.00 | 0.05 | 1.25 | 5.00 | 2.00 | 0.10 | 2.50 | 7.50 |

A config that gives no price takes the row of its model and requested tier, at
OpenAI's URL only. A config that gives any price replaces the whole row. Its
rates must be those of its tier. Its long-context step is
then `--long-context-tokens` with `--long-input-price`, `--long-output-price`,
`--long-cache-read-price` and `--long-cache-write-price`, all or none. A request
with more input tokens than the step pays the long rates on every token,
reasoning included. The spend guard reserves at the long rates once its byte
estimate passes the step. The byte estimate is at least the token count, so a
request that passes the step is always reserved at the long rates. A paid round
of a model with a step must have its long rates.

Rate limits, retries and budgets are unchanged: the transport uses the OpenAI
profile and rules.

## Rate limits and retries

The following profiles were checked against official references on 20 October
2026. They apply only to recognised model names at the official API base URL.
Explicit settings override them. They are published standard-tier profiles, not
a claim about the operator's account or project.

| Provider profile | Requests/min | Input tokens/min | Output tokens/min | Combined tokens/min |
|---|---:|---:|---:|---:|
| OpenAI Astra/Sol/Terra, Build | 5,000 | unset | unset | 1,000,000 |
| Anthropic current Opus/Sonnet 4.x/5.x and Haiku 4.5/5.5, Start | 1,000 | 2,000,000 | 400,000 | unset |
| Anthropic Fable/Mythos 5.x, Start | 1,000 | 500,000 | 100,000 | unset |
| Mock or unknown/custom endpoint | unset | unset | unset | unset |

The exact supported names are in `rate_defaults`. Evaluation accounts, project
limits and long-context limits can be lower. Check the account console before a
paid run. Unknown endpoints/models need explicit limits for round mode. These
limits are shared by this run's workers, not by independent runner processes.

`--requests-per-minute`, `--input-tokens-per-minute`,
`--output-tokens-per-minute` and `--tokens-per-minute` control a shared rolling
60-second window. Rate admission estimates input as UTF-8 bytes / 2.5 plus small
framing, a ratio calibrated on replayed requests. This estimate never consumes
the episode token budget. Anthropic reserves `--expected-output-tokens` (default
1,024, a harness estimate) rather than the response cap. Actual usage adjusts the
input/output reservations; confirmed cache reads do not consume Anthropic input
capacity, except for its documented legacy Haiku 3.5 case.
Admission still estimates the whole prompt, including cache reads. Only after
the response does settlement remove confirmed cached input from that reservation.

OpenAI documents TPM admission as the greater of estimated input and requested
output cap, so its combined reservation follows that rule. Cached input still
counts towards its TPM limit. Except on the Bedrock routes, an estimate larger
than a window waits a full window and is admitted alone. It never becomes a
`rate_limit_request_too_large` model score. The provider may still reject it;
no local estimator guarantees that a request fits an account's real limit.

Waiting for the harness limiter pauses the task clock. `--rate-wait-timeout`
defaults to 600 seconds per admission; an exhausted wait leaves the task
unfinished and unscored. Recent rate reservations survive resume.

There are two retry budgets. One rule serves every route.

- A 429 or throttling refusal has its own budget, `rate_retries` (`--rate-retries`):
  6 by default, and 8 for an OpenAI arm on the Flex tier, which answers capacity
  shortfalls with 429. It waits for the provider's hint (`Retry-After` in seconds
  or as an HTTP date, or `retry-after-ms`), at most 120 seconds a wait. Without a
  hint it waits 2 seconds and doubles each time, at most 60 seconds a wait (2, 4,
  8, 16, 32, 60: about two minutes; this schedule scales with `backoff_seconds`,
  default 1.0). The 429 settles at $0 and frees its reservation and rate tokens
  before the wait. A wait ends early when the arm stops, on cancellation or at
  the episode deadline. Once the budget is spent the arm stops with the route's
  rate reason (`openai-rate-exhausted`, `anthropic-rate-exhausted`,
  `bedrock-rate-exhausted`, `bedrock-chat-rate-exhausted`, `gemini-rate-exhausted`
  or `azure-rate-limit`). A billing or quota refusal (`insufficient_quota`,
  `credit_balance_exhausted`, a Bedrock Chat hard quota, `gemini-quota`,
  `azure-quota`) stops the arm at once, with no wait.
- Uncertain outcomes (every 5xx, a timeout, a transport error after sending) and
  other retryable failures use `--retries` (default 3), with exponential backoff
  from `backoff_seconds` and numeric `Retry-After`, bounded at 60 seconds per
  delay. 30 uncertain outcomes in a row, in any episodes, stop the arm as
  `uncertain_errors`. From 200 uncertain outcomes in one invocation, the arm
  also stops as `uncertain_errors` when they are more than 20% of that
  invocation's outcomes (replies plus uncertain outcomes). "In a row" is the
  arm's completion order across workers, so the run can mix failures of
  different workers, before any of them retries. Each uncertain attempt counts
  once, and a later counted reply adds one more outcome. Every count starts at zero each time the runner is started.
  A counted reply resets the in-a-row count. The stop detail keeps the last
  status and outcome.
  A readable 4xx neither adds to the run nor resets it. Every uncertain outcome
  keeps its full reservation, so these numbers bound how long a failing route
  runs; the overshoot allowance alone bounds the money.

Backoff consumes active task time.
After those retries, a transient provider failure leaves the episode unfinished
and unscored.
Resume grants one fresh episode attempt, as it does after a service-tier
mismatch. Every route's rate stop counts as such a failure, Gemini's and Bedrock
Chat's included, and so does a rolling checkpoint's. `azure-rate-limit` alone
stays eligible for every catch-up; Azure runs only on the paid-round path, which
never reads earlier failures. The rerun's result names the earlier failure in `rerun_after`. A
second exhausted failure is terminal and skipped thereafter, but still unscored. Permanent HTTP errors are terminal
and unscored on the first attempt. Refusals are model outcomes and get no rerun.
Environment mutations are never retried.

Billing stops on a compatible endpoint (`--provider openai` with another
`--base-url`). Without a stop, a provider that refuses every request for lack of
credit would end each task unscored, one by one, through the whole schedule.
So HTTP 402 stops the run at once, as the spend guard does: no retry, no new
episode, with the fixed line `Model arm stopped: compatible-billing; HTTP
status 402.` A provider's own exhausted-balance codes stop it too, but only the
codes the config lists in `billing_stop_codes` (up to 16 distinct plain codes;
refused on the direct routes). The runner compares each listed code exactly with the
reply's `error.code`, `error.type` and top-level `code` fields, at any error
status, and reads nothing else from the body. A match stops the run with
`Model arm stopped: compatible-billing-code; provider code <code>.` An
unlisted code keeps its status rule: 429 and 5xx are retried as above. A paid
round on a compatible endpoint refuses to start unless the config lists the
codes, even as an empty list, so each provider's stop rule is a written choice.
An unset list is left out of the run identity, so earlier runs keep theirs.

Episode defaults are 40 tool attempts, 40 model turns, 1,000,000 cumulative
input-plus-output tokens, 32,000 output tokens per response, 1,800 active seconds
and 600 seconds per provider request. Actual model usage consumes the token
budget; missing usage is marked estimated. An output-length stop is reported as
`output_limit`, and partial calls in that response are not executed. Model
action/token limits or prose without a submission remain scored failures.
An active deadline during an uncertain provider request/backoff follows the
provider-failure policy. Finalisation has its own bound: up to 60 additional
seconds on the managed in-process server, and the smaller of the request
time-out and 5 seconds on a remote or other out-of-process server. An
in-process server handler may finish after cancellation.

The cumulative token cap counts the whole resent conversation on every request,
including cache reads. It is not a count of unique conversation tokens or only
newly generated tokens.

## Environment boundary

By default the runner starts an in-process FastAPI app, reached through httpx's
ASGI HTTP transport. It copies only `visible/`, `manifest.json` and `tasks.jsonl`
into a temporary cohort directory, with `env_current=False`. Visible files must
be recognised tables or the dictionary; extra files and symlinks are refused.
The original cohort is untouched. The temporary copy is removed on normal exit.

The harness alone resets, closes and scores episodes. Tool execution uses only
the episode token. The model sees the public brief, task inputs, tool schemas,
its own responses and agent tool observations. It receives no private retention
map, source-row metadata, scorer token,
reward, metrics, gold, provenance, hinting tags or filesystem access. No oracle
module is imported by the runner. This is a text/tool API boundary, not a sandbox
for untrusted executable adapters. The harness and server are trusted code.

For an existing server use `--server-url` and `--server-revision`. The revision
must identify an immutable dataset. The runner checks OpenAPI and the route to
refuse a server exposing `/env/current`. The operator must serve a visible-only
cohort, build with `create_app(cohort_path, task_source=load_task_source(cohort_path),
env_current=False)` (`load_task_source` is in `synthicu.tasks.source`) and keep its
task file and scorer credential private. Without `task_source` the app serves
free exploration only and the runner's first task listing gets HTTP 503. A remote filesystem cannot be inspected by the
runner. `synthicu serve` retains its existing defaults; it is not a secure launch
shortcut for this remote mode.
Round mode requires the managed local environment so that the harness can enforce
the shared id key.
Paid remote-server resumes are refused before credential lookup, server access
or provider creation. Mock remote resumes are covered by local transport tests.

## Correcting a malformed submission

On a single-time item, the runner gives one corrective tool reply for the first
malformed `submit_answer` in an episode that reaches its argument check. It names a public shape fault, such as a missing
answer, an unknown argument, an unsupported JSON type or unreadable JSON.
Unknown argument names and values are not echoed. The reply never uses gold,
tolerance, boundary status or any other hidden task field. A rolling episode has
no correction turn: an accepted `submit_checkpoint` is scored as submitted.

This check matches the server's broad submission contract, except that the runner also
refuses non-finite numbers (NaN, Infinity) and the repeated argument names it can detect. It does not tighten
validation to the narrower answer type advertised for an individual task. For
example, a numeric string, an unreadable numeric string or an empty list reaches
the existing scorer unchanged. Valid but wrong answers remain final. The scorer
still reads a non-boolean boundary flag as false and converts a note to text.

The first malformed call is rejected before dispatch because the current server
would close on any submission. Its trace has `sent_to_environment: false`,
`environment_accepted: false` and no invented server observation. The second
malformed call ends as `malformed_submission`; the harness closes the episode
with zero reward, no metrics and `submitted: false`. A valid correction follows
the original submission and scoring path without changing its arguments.

Both malformed calls count as tool attempts. Additional model requests use the
existing turn, token, time, rate and spend controls, including resent history.
No budget is extended. If a limit is reached after the corrective reply, the
episode ends under that limit's existing scoring policy. Calls in a batch run in
order; calls after a second malformed submission are recorded but not executed.

## Observation size

The runner uses the server's text unchanged when it fits. Above the server's
24,000-character limit, its own presentation path removes complete oldest rows
before newer rows. It leaves the full public observation in the trace, subject to trace redaction.
Rows stay in their original order, and gas samples remain intact with their
analytes. The selected `filter_on` clock determines recency.

The model receives valid JSON with `observation_truncation.rows_omitted`,
`next_end` and explicit `paging` guidance. To retrieve older omitted rows, repeat
the tool with a narrower window ending at `next_end`. The end is inclusive:
deduplicate `row_id` or `specimen_id` at the boundary. Keep the original lower
bound, filters and history setting. Narrow item/drug filters or the tool's
documented row limit if the boundary page is still too large.

If a single newest row or non-row field exceeds the allowance, its long text
fields are shortened and named in `fields_truncated`; its row identity and times
remain. A summary without paging arguments directs the model to specialised
record tools. If collections of short metadata values still exceed the limit,
the fallback shortens those metadata fields and names them in `fields_truncated`.
It preserves the retained rows in their original containers, the window,
`rows_omitted`, `next_end` and the normal paging advice. If a retained row or the
paging metadata cannot fit even after these reductions, the episode ends with
`stopped_observation_limit`. This is an unscored harness stop, not a model
failure. Its `tool_result` trace keeps the server observation and original
rendering, records the known environment acceptance and names the
`observation_limit` error. It does not misreport that reply as an interrupted
request or send an empty page to the model. Private evidence is not collected
for this undelivered observation; `evidence_complete` is false. The full server
rendering and task projections are unchanged.

## Script hooks and raw attempts

`--user-messages path.json` accepts a map from task ids (or `*` for all tasks) to
lists of messages. For example:

```json
{"*": [{"after_tool_result": 0, "content": "Read the chart first."},
       {"after_tool_result": 1, "content": "Use the units in the question."}]}
```

Zero means after the brief, before the first model response. Positive numbers
refer to tool results in order, including rejected calls. Matching messages keep
file order, with `*` messages before task-specific messages. Only messages whose
turn is reached are delivered and recorded. A batch executes in order; providers
receive all its tool results before its user text, as their APIs require. Trace
events retain each message's exact logical delivery point. No red-team cases
are supplied.

`--mock-script path.json` supplies a list of replies, reused from the start for
each task. Each reply has optional `text`, `input_tokens`, `output_tokens`, `model_id` and
`calls`, where each call has `id`, `name` and `arguments`. Arguments may be an
object or a raw JSON string. Tests use only synthetic fixtures and these scripts
or in-memory HTTP responses.

## Traces, summaries and resume

Output must be under this checkout's `data/` directory, which Git ignores apart from
the shipped cohorts `data/dev` and `data/v0`. Each episode has
a JSONL trace. `tool_attempt` events are flushed before any parsing, validation
or budget rejection. They retain the exact name and argument string or object
received from the provider, except for credential redaction. A `tool_result`
event pairs by turn and call index. `sent_to_environment` reports dispatch;
`environment_accepted` is true for a successful tool or valid submission, false
for a rejection or an unsent call and null when transport interruption makes
acceptance unknown. All calls in a response are recorded, even those after a
submission or limit. A process kill may leave an unmatched attempt in a partial
file; its outcome is unknown and it is not replayed.

Traces also hold the public brief, delivered messages, assistant text, answer,
reward, scorer metrics, tokens, cost estimate, latency and safe error categories.
Credential values, credential-bearing fields and recognisable key or bearer
strings are redacted before persistence, including raw arguments and errors.
Run-wide secrets are registered for the whole run: credential environment
values, the provider key, the scorer token and the id key. Each episode token is
held from its reset until its episode's last write and result, then released.
Up to two compiled patterns mask the registered secrets: one for the run-wide
secrets, and one for the held episode tokens and any released forms that are not
token-shaped. Together they use the earliest match and, at the same start, the
longest, as one pattern over both sets would. Each is normally built as a trie,
with a slower fallback for very deep nesting. Releases keep the episode pattern
small. A released token stays masked if it appears
again in the same run. Each run of token characters is checked, window by
window, against the set of tokens released so far: one window size for each
length of released form (two for the server's tokens: raw and base64), with a
second pass only when a window matches. The set grows by one token per episode
and lives in memory only. Across a resume the runner also recognises previously
held tokens through `private/redaction.json`: a per-run random salt and keyed
BLAKE2b digests, grouped by form length and character set. It records every form
(raw, JSON-escaped, URL-quoted and base64) before a reset returns to the episode.
The ledger never contains a raw token or a reversible encoding of one. In-flight
tokens are recorded too, so an interrupted episode need not reach release.
Earlier tokens are matched by hashing text windows, longest first. This costs
more than the in-memory set check and grows with text length and the number of
distinct form lengths, not the number of saved tokens. A closed episode's token
is never sent again. The managed server returns an
episode's token only in its reset response; the runner keeps it out of the
agent's brief and out of the trace.
Events say `redacted: true` when changed.

`Redactor.describe()` is the sole supported inspection API. It returns numeric
counts and lengths only, including the combined length of the compiled patterns, held reference
count and persisted form count. Never print internals, raw patterns, credential
values or debugger locals. The redactor, its secret containers, compiled pattern
holders and ledger have count-only or length-only text forms, including logging
and `vars(redactor)`. JSON inspection with `default=str`, `default=repr` or a
sets-as-lists fallback also shows only counts. Secret holders are ordinary objects,
not container subclasses. Iteration, including `list(holder)` and JSON's
`default=list`, raises a fixed `TypeError`; membership and length finish normally.
Pickling, copying and deep-copying these holders raise a
fixed error. Runner workers share one redactor through asyncio tasks; none needs
it serialised. Registration and compilation failures discard exception text,
arguments and chaining, and leave the redactor unable to clean further output.
Malformed format specifications raise `RedactorFormatError` with fixed text.
The runner stops through its shared run-stop control with reason `redactor_format`.
The affected episode is `stopped_redactor_format`, unstarted tasks are
`not_started_redactor_format` and the last error names the format fault.
Redaction remains operational for final traces, summaries and `results.json`;
it is never bypassed. Do not enable traceback tools that show locals
(such as pytest `-l`, rich `show_locals` or Sentry local-variable capture) in the
harness. The failure wrappers discard their input arguments, but callers' frames
can still hold secrets.
This prevents accidental disclosure through ordinary inspection. Python code
with deliberate access to memory remains inside the trusted harness boundary.

The hash ledger is private: mode 0600 in a 0700 directory, saved by atomic replace
with file and directory synchronisation under the existing run lock. Missing,
invalid, symlinked or mismatched state refuses resume; it is never rebuilt from
trace text. Fixed messages distinguish missing state, invalid contents, unsupported
versions, a different run, unsafe paths and read or write failures, without echoing
paths or contents. Use a new output directory after such an error. A write failure
stops further cleaning and prevents that reset token
from reaching a model. Keep this state with the run. Salts are not credentials,
but the file still reveals token lengths and allows guesses to be checked. It
must remain private. The ledger recognises only tokens the harness received and
successfully recorded; it cannot reconstruct a token from a lost reset response
or defend against deliberate rewriting of the run directory.

Raw API error bodies and headers are not stored. Traces can retain the returned
model version and classified provider error codes. Credential safety takes precedence over verbatim logging.

### Round-one retention format

`run.json` and each single-time `episode_start` identify `evidence_version: 2`;
a rolling `episode_start` does not carry it. Evidence is
in the existing private episode JSONL files under the run output directory.
It is never written to `visible/`, the temporary served cohort, a brief, a tool
schema, a tool response or a provider message. Keep the entire output directory
private. Do not mount it for an agent or serve it as chart content. This map uses
only repository-internal synthetic source rows. It reads no oracle, benchmark
case or separate research material.

Version 1 wrote some strings many times over. Version 2 writes each copy once.
A trace leaves out four kinds of copy. A reader rebuilds each one exactly from
what is kept:

| Left out | Kept instead | Rebuilt from |
|---|---|---|
| `tool_result.server_observation_text`, when it equals the server's render of `observation`: compact JSON, cut at 24,000 characters with the end mark | nothing | `observation`, which keeps the server's key order |
| `tool_result.agent_message.content`, when it equals `observation_text` | nothing | `observation_text` |
| each tool message copied into `request_start.tool_messages` | its `message_index` and `sha256`, the SHA-256 of the message as the runner hashes JSON (`trace.fingerprint`) | the `agent_message` of the `tool_result` with that `agent_message_index` in the same file, whose hash must match |
| a row's source metadata in `row_map`, after the first time the attempt serves the row | the entry's `raw_paths` and `agent_paths` | the row's first `row_map` entry in the same file |

Read evidence through `synthicu.runner.trace.expand(events)`. It takes the
parsed events of one trace file (one attempt) and returns them in the version 1
shape. It raises `ValueError` if a hash does not match or a row has no
first entry. The writer compares redacted values as written, so a rebuilt copy
equals what version 1 wrote. Trace lines keep each object's key order. The
run-level JSON files keep sorted keys.

Join `tool_attempt`, `tool_result` and `tool_evidence` by trace file, `turn` and
`call_index`. `call_id` alone is insufficient: a provider can reuse it. Each
attempt also names the `request_id` of the model response that produced it.
Attempts still include malformed, rejected, over-budget and post-submission
calls, with the original argument object or JSON string subject to redaction.

The output and delivery fields are deliberately separate:

| `tool_result` field | Meaning |
|---|---|
| `observation` | Full structured public tool output from the server, before the runner's size reduction. This is a JSON value, not the original HTTP byte stream. |
| `server_observation_text` | Server-rendered text, including its end-cut marker if oversized. It is not necessarily valid JSON. Left out when it equals the render of `observation`. |
| `observation_text` | The existing bounded runner text, redacted when written like every traced value. The 24,000-character allowance and reduction rules are unchanged. |
| `agent_message` | The exact prepared logical tool message: role, call id, complete bounded/redacted content and error flag. Includes harness-generated rejection messages when there is no server observation. Its `content` is left out when it equals `observation_text`. |
| `agent_message_index` | Position in the runner's canonical conversation, before provider-specific grouping of tool blocks. |

Prepared is not proof of receipt. Every `request_start.tool_messages` names
each tool message passed to that model invocation, by its canonical message
index and the SHA-256 of the message. This includes prior history and every
request retry. The
Chat Completions adapter carries each content string into its tool message, the
Responses transport into a `function_call_output` and Anthropic into a
tool-result block. Provider-specific wrappers and cache markers do not change
those strings. No headers or credentials are retained. A matching
`model_response` confirms a response; a transport error or interruption leaves
remote receipt uncertain. A final submission acknowledgement or a result at a
limit may be prepared without another model invocation. It has no delivery
entry. Interrupted tool attempts have a null payload, not an invented observation.

Each `tool_evidence` contains:

- `row_map`: keyed by the served public row id. The row's first entry in a
  trace file has `table`, `internal_row_id`, `event_time`, `available_time`,
  `status` and `supersedes_row_id`. Its later entries keep only their paths.
  Times preserve source precision as UTC ISO strings. Status
  and the supersedes link are the source values, before as-of masking. The
  supersedes value is an internal id in the same table and stay, or null. They
  must not be used as agent observations.
- `raw_paths` and `agent_paths` inside each entry: JSON pointers to occurrences
  in the full structured output and the parsed prepared payload. An empty
  `agent_paths` means that the bounded payload omitted this id. Row identities
  and row-reference fields are covered, including order, prescription, hold,
  replacement and correction links. Only referenced ids are persisted.
- `specimen_map`: the corresponding public-to-internal specimen grouping ids
  and occurrence paths. A specimen is not one source row; its explicitly served
  analyte and stage rows join through `row_map`. Summaries or derived values
  without a public row id do not acquire an invented source attribution.
- `effective_time`: the episode `as_of`, a `kind` and the executed `window`.
  Windowed reads copy the server's effective start, end, filter clock and
  start-exclusivity, after defaults and any server bounds. Current tools default
  the end to `T`, accept earlier ends and **reject**, rather than clamp, requests
  beyond `T`. Rejections and unexecuted calls have no effective window. A call
  that the server receives and refuses, with an error observation or an HTTP
  4xx, is `rejected`. A call that the runner never sends is `not_executed`.
  Summary, pending and catalogue reads are labelled `as_of_view`; submission is
  `no_record_read`. Lost or interrupted dispatched calls are `outcome_unknown`.
- `mapping_status`: `complete`, `incomplete`, `error`, `interrupted` or
  `unavailable_remote`. Missing public ids are explicit. A managed round stops
  unfinished if a completed result cannot be mapped. Its already saved full
  result remains available. Non-round runs report `evidence_complete: false`
  without changing their model budget or scoring behaviour. Remote servers have
  no private source map; round mode already requires the managed local server.

The index uses the exact key of the managed server. Its key is never persisted.
It cannot reconstruct an older run's random ids; retain that run's map. The
immutable dataset fingerprint in `run.json` binds the map to the source cohort.
Use `(stay_id, table, internal_row_id)` to join, not an internal id alone.

Some served rows have no public id, so they have no `row_map` entry. Join them
this way:

- `get_pending` lists a microbiology order's stages in `stages_so_far`, each
  with its stage, available time and status. Map the order's `specimen_id`
  through `specimen_map`. The stage is the `micro_results` row of that stay,
  specimen and stage that is current at `T`. A current row is available by
  `T`, is not superseded by a row available by `T` and is not entered in error
  or cancelled. Its available time and status are the served ones.
- The stay summary's `patient`, `admission` and `discharge` objects join by
  stay. Each is the stay's current row at `T` in `patients`, `admissions` or
  `discharges`. The summary shows the last current patient and discharge rows
  and the first admission row.

The dev cohort has one such row for each stay and one for each specimen and
stage.

Each provider request has its requested model in `request_start.requested_model`.
The provider's returned version is `model_response.model_id`, or
`model_error.model_id` if a JSON response names a model but is rejected or cannot
be parsed as a successful reply. A missing version is null; the requested alias
is never substituted. Error bodies are otherwise discarded. Tool attempts join
to the returned version by `request_id`. An OpenAI-compatible response may also
return `system_fingerprint`, which marks the backend version. It is kept in
`model_response.system_fingerprint`, or null when it is absent. Anthropic and
scripted replies have null. The Responses API documents no fingerprint or other
version field, so its replies have null unless a compatible server returns one.
`model_response.service_tier` is the tier that an OpenAI reply reports, or
`not reported`; the Responses section gives the requested tier and the rule for
a reply at another tier. It is null for scripted replies and for Anthropic,
whose tier is in `usage`. The existing `returned_models` list is
only a run-level summary of successful responses, not the per-call record.

`storage.json` reports actual uncompressed UTF-8 `trace_bytes` per task, each
attempt filename relative to `private/` and its byte count, plus
`total_trace_bytes`. Storage is not a result, so it has its own file. It is not
in `private/summary.json` or `results.json`.
Only `results.json` has the public results schema described below. Storage includes
full outputs, delivery records, maps and preserved partial attempts. It excludes
the run-level JSON files and the lock. An unstarted task has zero trace
bytes. Resume preserves previous attempt files and recomputes the sizes; it does
not rewrite completed evidence. A process kill can prevent this report from
being refreshed, so inspect the preserved files themselves in that case.

Trace sizes depend on the reads, returned rows, history, retries and timing
metadata.

`run.json` records settings, dataset and package fingerprints, the sample and
script hooks. Its `operational_history` logs changes to spend cap, workers,
rate limits, rate-wait timeout and expected output estimate on resume.
`results.json` uses `results_schema_version: 1`. Its public rows have a closed
allowlist shared by single-time and rolling runs:

| Fields | Source |
|---|---|
| `task_id`, `family`, `run_id` | Public task identity and run fingerprint |
| `finished`, `status`, `submitted`, `scored`, `retryable`, `evidence_complete` | Harness execution and evidence coverage; `scored` records whether the outcome counts in scoring (a single-time item with no submission counts, as zero), never the outcome itself |
| `tool_calls`, `input_tokens`, `output_tokens`, `cost_estimate_usd`, `latency_seconds`, `active_seconds`, `limiter_wait_seconds` | Resource accounting |
| `rerun_after`, `malformed_first_try` | Provider-failure history and the public submission-shape check |
| `checkpoints_restored`, `checkpoint_accounting_incomplete`, `checkpoint_reruns` | Rolling execution accounting, present only when the stay has started |
| `stop_reason` | Rolling execution reason already exposed by the step/state protocol: only `discharge`, `window`, `checkpoint_limit` or `abandoned`; other values stay private |

Unknown result fields are omitted unless explicitly added to this allowlist.
No row contains an answer, reward, scorer metric, checkpoint score or diagnostic
derived from gold. The public `summary` also excludes all score-derived
aggregates: even an aggregate for a one-task family can reveal its gold. It
retains family coverage, status counts, usage and spend, plus all-attempt usage
and the run stop. Existing run metadata, returned model IDs, reasoning context,
service tier and operational settings remain in `results.json`.

The run root contains `results.json`, `run.json`, `storage.json` and the process
lock `.lock`. Score output and all complete or partial JSONL traces live under
`private/`, a real directory with mode `0700`. Its files have mode `0600`.
Trace files use exclusive creation with that mode; completed traces are renamed
within the same private directory.

Full scorer metrics, rewards and rolling checkpoint diagnostics are in
**`private/scoring.json`**, alongside a copy of the full summary and the same
execution fields. It is marked `private: true`, written atomically with mode
`0600` in a `0700` directory and must stay with the trusted harness. It does not
replace or remove existing private evidence. Submitted answers, full
observations, source-row maps and full episode results remain in the private
JSONL traces. The separate **`private/summary.json`** holds the full score summary
and is also written atomically with mode `0600`. Both result files and the
private summary are rebuilt from those traces on resume; completed tasks make
no new provider calls. An upgrade from older package code still requires a new
output directory, under the identity rule below.

**The full run directory and the printed score table remain harness-private.**
The root's projected results and plain run/storage metadata do not make that
directory suitable for an agent mount or public upload. Redaction and file
modes do not approve publication of a particular run's metadata or task
identifiers. Keep `private/`, including its score files and transcripts, with
the trusted harness.

`private/summary.json` and the printed table use the scorer's reward, codified accuracy
and boundary metrics. `n` includes all selected tasks; `scored_n`, `unscored_n`
and `unfinished` show coverage. Infrastructure failures and unstarted tasks have
`reward: null` and are excluded from reward percentages. An entirely unscored
set has a null mean reward. Do not rank incomplete runs as completed rounds.
A model fault (a refusal, a limit, no submission) is scored, not unscored.
Missing metrics are counted. An absent answer or a second malformed submission
has no accuracy metrics and remains a scored zero. Each episode result includes
the boolean `malformed_first_try`, even when a later correction succeeds. Family
rows and the printed failure table count these episodes in a separate column
beside failures. Unstarted tasks record false. Like the other family totals,
these counts cover the latest episode attempt; earlier attempts stay in their
partial traces. If a
submit response is lost but the server confirms a reward,
that reward is retained with missing metrics and an unfinished episode. Family
resource totals cover the latest attempt. `all_attempts`
also includes preserved failed attempts and marks incomplete or estimated usage.

Repeat the same command with `--resume` to skip completed episodes. Finished
model limits and terminal provider failures are skipped too. Unfinished tasks
restart with a fresh reset and preserve numbered partial traces under `private/`.
Complete traces are renamed atomically. A spend stop never writes a completed
trace.

A raised `--max-cost-usd`, changed worker count or changed rate settings can
take effect in the same output directory. Those operational changes are logged,
not included in the run fingerprint. Changed package code, data bytes, model,
model-facing budgets, retry policy, hooks or task selection still require a new
directory. This includes upgrading an older runner: old traces are not silently
migrated to a different scaffold. A truncated or unknown financial ledger
refuses spend-limited resume. A process lock prevents concurrent writers.
Resume is at episode boundaries, not within a live model conversation.
The redaction hash ledger is required for every existing run being resumed.
Older outputs without it cannot resume. Paid remote-server resume remains
disabled as described above, even with a complete ledger.
At the start and end of a run the runner reads the traces back for its
accounting. It parses every line, so a corrupt trace is still refused (the one
exception is a cut-off last line of an unfinished `.partial.` trace, which is marked
as truncated), but it keeps only the `request_start`, `model_response`, `model_error`,
`episode_error` and `error` events in memory.
CLI exit codes are 0 for finished scored evaluations (including model limits), 1 for unfinished
or unscored episodes and 2 for setup failure.

## Sources and checks

Anthropic accounting references checked on 21 October 2026:

- [Pricing](https://platform.claude.com/docs/en/about-claude/pricing#long-context-pricing)
  and [Haiku 5.5](https://platform.claude.com/docs/en/models/haiku-5-5/overview#pricing):
  the threshold, all-input prompt count and both rate tiers in the table above.
- [Model IDs](https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions):
  Haiku 5.5 uses the pinned dateless ID, not an assumed dated alias.
- [Extended thinking usage](https://platform.claude.com/docs/en/build-with-claude/extended-thinking#budget-rules-and-tuning):
  the documented output thinking count, already included in billed output.
- [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#structuring-your-prompt):
  prefix order, cumulative hashes and the four-breakpoint limit.

Current rate and cache references checked on 20 October 2026:

- [Anthropic rate limits](https://platform.claude.com/docs/en/api/rate-limits):
  separate input/output limits, cache-read treatment and published Start profiles.
- [OpenAI rate limits](https://developers.openai.com/api/docs/guides/rate-limits):
  Build profiles and the maximum-of-input/output-cap rule.
- [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create):
  `usage.prompt_tokens_details.cache_write_tokens` is documented as optional.
  The [prompt-caching guide](https://developers.openai.com/api/docs/guides/prompt-caching)
  explains disjoint ordinary input, cache reads and cache writes.

OpenAI Responses references opened on 22 October 2026:

- [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create):
  request fields, input and output items, statuses and `usage`. No fingerprint field.
- [Reasoning guide](https://developers.openai.com/api/docs/guides/reasoning):
  stateless use with `store: false`, encrypted reasoning items replayed with
  the whole history, reasoning tokens billed as output.
- [Function-calling guide](https://developers.openai.com/api/docs/guides/function-calling):
  the statement on Astra and Sol, function tools, `function_call_output` and
  reasoning items passed back with tool outputs.
- [Prompt-caching guide](https://developers.openai.com/api/docs/guides/prompt-caching):
  implicit and explicit modes, eligible messages, the 30-minute lifetime and
  the usage fields of cache reads and writes.
- [Pricing](https://developers.openai.com/api/docs/pricing) and the
  [GPT-6.1 Sol model page](https://developers.openai.com/api/docs/models/gpt-6.1-sol):
  the short and long rates of Astra and Sol (read 21 Nov 2026). The runner
  sends both models through the Responses API.

Maintainers ran replay and regression checks that are not shipped in this
release. These checks involve no external benchmark cases or real patient data.
Paid API behaviour and live remote deployments have not been checked.
The public release ships `tests/test_public_release.py` and the Inspect kit's
own test.
