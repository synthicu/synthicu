# Server

Synthetic data. Clinically unreviewed.

`synthicu serve --cohort data/v0 --host 127.0.0.1 --port 8000` runs a FastAPI server over one cohort. It uses Synthetic Hospital v1.3's envelope, so a harness written for Synthetic Hospital's `/env` endpoints can drive it with few changes. An episode is one ICU stay viewed at a clock time T; every tool answers from the record as it stood at T.

In Python: `synthicu.tools.server.create_app(cohort_path, scorer_token=None, task_source=None, *, autostart=None, id_key=None, env_current=True, seed=None)` returns the app; `serve(cohort_path, host, port, scorer_token=None, task_source=None, id_key=None, env_current=True, *, seed=None)` runs it with uvicorn.

## Deploying

- **Never give an agent the cohort folder or any file from it. Give it only the tools.** `visible/` holds each stay's whole record, including entries from after the question's time. `tasks.jsonl` holds every task's answer. These files are only for the server, so they must never be on an agent's mount, or anywhere that a tool that runs code can read. The server itself needs only `visible/`, `manifest.json` and `tasks.jsonl` from the cohort folder. A private development cohort also holds `oracle/` (latent state, true values, the mess log, outcomes). The server never reads it, but any harness that mounts the cohort folder for an agent with file access exposes it. At start-up the server logs a warning (`ORACLE DATA INSIDE THE COHORT PATH ...`, logger `synthicu.tools.server`) when it finds a folder named `oracle` or a file named `oracle_*` under the cohort path; it still serves.
- **Set `SYNTHICU_ID_KEY`** to at least 32 random bytes (for example `python -c "import secrets; print(secrets.token_hex(32))"`) and keep it from the agent. Row, order and specimen ids are an HMAC-SHA256 of the raw id under this key, so they cannot be inverted to find rows that are not yet visible. Without the variable each server process makes a random key: ids are stable within the process but change on restart, so ids an agent saw before a restart no longer match. `create_app(..., id_key=...)` overrides both. The FHIR export uses the same scheme (`stay_bundle(..., key=...)`, `export_cohort(..., key=...)`); with the same key, bundles and the server show the same ids. Keys shorter than 16 bytes are logged as a warning.
- **`SYNTHICU_SCORER_TOKEN`** is the harness's secret (see Credentials).

## Credentials

| Header | Held by | Allows |
|---|---|---|
| `X-Scorer-Token` | the harness or verifier (secret from `SYNTHICU_SCORER_TOKEN`, or `scorer_token=`) | everything, including rewards |
| `X-Episode-Token` (or `Authorization: Bearer <token>`) | the policy; returned by `/env/reset` as `agent_token` | `step` and `state` for its own episode; rewards are withheld |

An empty scorer token passed to `create_app()` disables every scorer-guarded endpoint
(503). `serve()` with no non-empty supplied token makes a random token and writes
it to a new `synthicu-scorer-*.token` file in the system temporary directory.
Keep that directory outside the served cohort. The file belongs to the server
process's user and has mode `0600` from creation. Standard output reports only its path, never the
token; standard error receives no token either. The harness reads the file
privately. If the file cannot be created or written, the server does not start.
Each start creates a new file and never overwrites an earlier one. The file
remains after shutdown; the operator must remove it when it is no longer needed
and must keep it outside any agent mount. A token supplied through
`SYNTHICU_SCORER_TOKEN` or `scorer_token=` is neither printed nor copied to a file.

When the runner uses this server, its score summary, scoring rows and full
JSONL traces belong under the run's `private/` directory (`0700`, with `0600`
files). Its projected `results.json` and plain run/storage metadata do not
authorise an agent mount of the run folder. Keep that folder and the scorer
credential with the trusted harness; see [RUNNER.md](RUNNER.md) for the output
boundary and resume rules.

## Endpoints

| Method and path | Auth | Body or query | Returns |
|---|---|---|---|
| `GET /health` | none | | status, label, stay count |
| `GET /agent/tools` | none | | tool definitions `[{name, description, parameters}]`, 15 chart tools plus `submit_answer` |
| `POST /agent/tools` | episode or scorer | `{session_id: <episode_id>, tool_name, arguments}` | `{session_id, tool_name, result, api_call_count, remaining_calls}` |
| `POST /env/reset` | scorer | `{gt_id or task_id}`, or `{task: <family>, split, seed}`, or `{stay_id, as_of}`; optional `budget` (default 40) | the brief: `episode_id, agent_token, gt_id, task, split, variant, patient_id, encounter_id, budget, remaining, submit_tool, instructions, intro, task_inputs, tools` |
| `GET /env/current` | none | | the autostart episode's brief, agent token included (see below); 404 without autostart; absent with `env_current=False` |
| `POST /env/step` | episode or scorer | `{episode_id, name, arguments}` | `{episode_id, step, tool_name, observation, observation_text, remaining, reward, done, info}` |
| `GET /env/state/{episode_id}` | episode or scorer | | budget, steps, trace, done, submitted, reward (withheld from the agent), stay and clock |
| `POST /env/close` | scorer | `{episode_id}` | final state; an unsubmitted task episode scores 0 (an exploration episode has no reward) |
| `GET /score/tasks` | scorer | | task families and their reward metric |
| `GET /score/instances` | scorer | `task, split, limit, offset` | task ids, family, split, stay and clock, never gold |
| `POST /score` | scorer | `{gt_id, prediction: {answer, boundary_flag, note}}` | `{gt_id, task, split, patient_id, encounter_id, variant, reward, reward_metric, metrics}` |
| `POST /score/batch` | scorer | `{items: [...]}`, at most 256 | per-item results |

Episode rules, as in Synthetic Hospital: an in-budget non-submit call reaching episode execution costs one action, including on a tool error; once the budget is spent only `submit_answer` is accepted; `submit_answer` ends the episode and the task source scores it (a malformed answer scores 0); a finished episode answers 409. A bad call includes arguments that cannot be kept and sent back: text that is not valid UTF-8, nesting more than 32 levels deep and, in single-time episodes, NaN or an infinite number. These limits are for tool arguments, not for submissions, and those arguments are left out of the trace. Two kinds of request get 422 instead. They use no server action and add no server trace entry: a tool name that is not valid UTF-8, or a correctly indexed rolling submission that fails the copy or serialization preflight. The same submission preflight applies at every open checkpoint, including the last, before looking for the next checkpoint. They do not cover every way that a later reply could fail.

Sampling (`reset` with `task` and no task id) uses the request's seed when supplied, including zero. Otherwise it uses an explicitly configured seed from `create_app` or `serve`. A managed runner server receives `RunConfig.seed`. If neither seed is supplied, each reset draws a fresh seed. The sampling reset reply includes the effective `seed`. To replay a selection across resets or restarts, reuse the effective seed, family, split and task pool with the same server code and Python version. Fresh draws may still select the same task by chance. Resets by task id and free exploration do not add a seed field. Without `split` sampling draws from the train split, as Synthetic Hospital does, or from every split when the family has no train task; a task's split is its public `split:<name>` tag (`v0` when it has none).

The server fixes its effective id key at app creation. The 16-byte warning measures a text key after UTF-8 encoding, and an empty explicit key is an error.

### `GET /env/current` without authentication

Kept as in Synthetic Hospital, for one-episode containers such as Harbor tasks, where the agent container reads its brief here and holds no other credential. It returns the brief of the episode started by `create_app(..., autostart={...})`: the same fields as `/env/reset`, **including the episode's agent token**, and never the reward, metrics or gold. Anyone who can reach the port can therefore step and submit that one episode (but not see its reward or touch any other episode). Without `autostart` the route answers 404, so the default `synthicu serve` answers without a token only on `GET /health` (status, stay count and whether tasks and a scorer token are set), `GET /agent/tools` and FastAPI's own schema and documentation pages (`GET /openapi.json`, `/docs`, `/docs/oauth2-redirect` and `/redoc`). Expose an autostart server only on a network that only the agent can reach, or pass `env_current=False` (also accepted by `serve()`), which removes the route; the harness can still drive the autostart episode with the scorer token (`app.state.env.autostart_id`).

## Example

```bash
umask 077  # the header files below are readable by you only, so no token ever appears in a process list
rm -f scorer.header episode.header  # a new file takes the umask; a file that already exists keeps its old permissions
printf 'X-Scorer-Token: %s\n' "$SYNTHICU_SCORER_TOKEN" > scorer.header  # the token the server started with; if none was set, use the token in the synthicu-scorer-*.token file whose path the server printed
curl -s -X POST localhost:8000/env/reset -H @scorer.header -H 'Content-Type: application/json' \
  -d '{"stay_id": "S00001", "as_of": "2151-08-02T12:00:00Z", "budget": 10}'
# -> {"episode_id": "...", "agent_token": <the episode's agent token>, "tools": [...], ...}
printf 'X-Episode-Token: %s\n' '<agent_token>' > episode.header  # the episode's token, kept out of the process list the same way
curl -s -X POST localhost:8000/env/step -H @episode.header -H 'Content-Type: application/json' \
  -d '{"episode_id": "<episode_id>", "name": "get_labs", "arguments": {"items": ["creatinine"]}}'
```

Synthetic Hospital is a separate project; this server copies its interface for compatibility and implies no endorsement. Synthetic Hospital's Python client (`eval.env_client.SyntheticHospitalEnv`) is intended to work unchanged for `reset(gt_id=...)`, `reset(task=..., seed=...)`, `step` and `close`; its `instances()` call works with `task=<family>`. Check compatibility against the client version you use.

## Tools

All answer from the view at T. Times are ISO 8601 UTC with a trailing Z. Windows are `(start, end]`, `end` defaults to T, and a window that ends after T is an error. Ids are opaque keyed hashes (see Deploying). Tools return raw chart data and compute no scores; `get_fluid_balance` adds plain totals of all current valid entries in the window, even if its entry list is omitted or truncated.

`get_stay_summary`, `get_vitals`, `get_labs`, `get_blood_gases`, `get_respiratory_support`, `get_infusions`, `get_medications`, `get_prescriptions`, `get_fluid_balance`, `get_microbiology`, `get_imaging_reports`, `get_notes`, `get_orders`, `get_pending`, `search_items`. Schemas: `synthicu.tools.schemas`; behaviour: `synthicu.tools.tools.call_tool(view, name, args)`.

### Allergy status in the stay summary

`get_stay_summary` appends `allergies` after `weights`. All earlier fields retain their content and order.
The field reads the current valid rows of the `allergies` table at the episode clock T:

- `status` is `labels_recorded`, `no_known_drug_allergies` or `no_status_recorded_yet`. Before the clerking
  row is available, or when there are no current valid rows, it is `no_status_recorded_yet`. An empty table
  is not evidence of no known drug allergies.
- `rows` holds each current record, ordered by event time, availability time and row id. Each has
  `allergy_key`, `drug_class`, `reaction`, `criticality`, `verification` and `recorder_role`, with an opaque
  `row_id`, `event_time`, `available_time` and record `status`. `supersedes_row_id` appears only when its
  target is visible. The drug class is `penicillin` or `sulfonamide` (which includes a trimethoprim label).
  A row of no known drug allergies has null drug class, reaction and criticality. No rows are returned
  before the status is recorded.
- `pharmacist_confirmed` is true only when there is at least one current row and every current row has
  `verification=confirmed` and `recorder_role=pharmacist`. The row fields retain individual confirmation
  states when only part of the status has been reviewed.

At the clerking row's availability time, its unconfirmed status first appears. At the pharmacist row's
availability time, it replaces the clerking row. A late-found penicillin label remains absent until
that pharmacist row is available, whether the earlier status was no known drug allergies or sulfonamide
alone. A stay without a pharmacist review remains unconfirmed. Superseded, cancelled and entered-in-error
rows are excluded; removing an invalid current row does not revive the row it superseded.

### Prescriptions

`get_prescriptions` accepts `start`, `end`, `filter_on`, `history` (default false) and one optional exact `drug` key. The window selects authoring `event_time` or chart `available_time`, with the same `(start, end]` bounds as other tools. State is always at the episode clock T, even with an earlier window end. Without a window it returns every current valid prescription still active, on hold or not yet started. `history=true` also includes stopped and completed courses; it does not include superseded corrections or invalid rows. Each regular prescription also has `due_times`, when its course's doses fell due in the 24 h before T while it was active (started, not stopped, planned end not reached), given or not, and the prescription active or on hold at T has `next_due_time`, the first due time after T within a 48-hour lookahead (null before the course's first giving, and null when no due time falls within 48 hours after T). The next due time, intended `start_time` and `planned_end_time` may be shown after T if known at T. The 48-hour lookahead applies to the next due time. These are charted intentions, not future observations.

Each entry has its opaque keyed `row_id`, `drug_key`, display `name`, `state`, record `status`, authoring and availability times, dose and unit, interval, daily maximum and unit, infusion range and unit, weight, preparation and concentration, additive, target, indication, protocol and PCA lockout. Intended `start_time` and `planned_end_time` remain visible even after T. Actual `stop_time` and `stop_reason` are absent until the stop. `replaces_row_id` is an opaque public id, shown only when its target is visible. `holds` lists valid holds visible by T, with start and reason and an end only after resumption.

A regular prescription also has `schedule` (`round` or `own_clock`; null on the other kinds) and `omissions`: the due doses of that prescription that were not given, as charted by T. Each has its opaque keyed `row_id`, `due_time`, `omission_code`, `reason` (the display name of the code in `visible/dictionary.json`) and `charted_at`, its availability time. An omission is listed only from the minute it is charted. A dose withheld in a hold names the hold's public id in `hold_id`, the same id as in `holds`.

State precedence is actual stop (`stopped`), planned end reached (`completed`), future intended start (`not_started`), current half-open hold (`on_hold`), then `active`. A recorded stop stays `stopped` even with reason `course_complete` or `given`. Planned completion is not evidence that a dose was given or the course actually stopped. Entries sort active, on hold, stopped, completed, not started, then by display name; authoring time, availability and raw row id break ties deterministically before public ids are formed.

`get_medications` and `get_infusions` add the opaque `prescription_id` on each giving or segment. It is null if no visible target exists, including older exports without prescriptions.

Each giving in `get_medications` also has `running`. It is `true` while the end is not visible at T, with `end_time: null`, and `false` once the end is visible. The hidden end is never returned. This covers timed antibiotics, blood products and rate-bearing doses with a `dose_unit` whose amount is masked. A visible intermittent dose amount stays readable; a masked amount stays null. In an event-time window, a running giving overlaps from its start to T, including windows that begin after the giving started. For example, a bolus started at 10:00 and still running at T = 10:15 appears in the 10:05 to 10:15 window. A completed giving is excluded when its end equals the window's exclusive start. With `filter_on=available_time`, the window selects the row's chart availability. The flag describes the state at T even when the window ends earlier.

The v0 gold path reads views through the answers engine and task-family solvers. It does not call `get_medications` or `get_infusions` or consume their output. The medication family shares classification and prescription helpers with the tools, but reads the view directly (`tasks/families/medication.py`); score tasks call the answer registry (`tasks/families/score_at_time.py`).

A giving of a regular prescription in `get_medications` adds `due_time`, the time the dose fell due, and `timing`: `early` when it started before the due time, `on_time` up to 60 minutes after it and `late` after that. The first giving of a course gives its start dose: it starts the course's clock and its `timing` is null. An early dose falls due after it is given, so at a T between the two its due time is still in the future: the view hides it (`FUTURE_MASK`), and the giving shows neither field until T reaches the due time. Other givings have neither field.

## FHIR export

The export targets FHIR R4 4.0.1. v1 claims only what was checked on the practice cohorts, full
and as-of, at an earlier source revision; the release's [FHIR validation record](v1/FHIR_VALIDATION.md) gives
the counts. Every tested bundle and resource passed the `fhir.resources` R4B models (FHIR 4.3.0)
for all eleven resource types. The model checks used R4B; the selected scripted rules were derived
from R4 4.0.1. Observations that carry a code of the seven
[R4 core Vital Signs profiles](https://hl7.org/fhir/R4/observation-vitalsigns.html) passed the
selected scripted checks recorded for those profiles for heart rate, respiratory rate, body
temperature, body height, body weight, blood pressure and pulse oximetry (SpO2). Laboratory
arterial oxygen saturation (SaO2) observations carry the oxygen saturation code 2708-6 without the
vital-signs category, so they do not meet that profile. Full R4 4.0.1 conformance is not
established, and no HL7 validator was run.
It makes no UK Core conformance claim and emits no `meta.profile`. UK Core STU2
(`fhir.r4.ukcore.stu2` 2.0.2) is a later comparator, checked for information only.
Local `fhir.resources` R4B model validation is a structural check. It does not establish
R4 profile or terminology conformance. The manual R4 release check below remains required.

The FHIR export adds `MedicationRequest` to full and as-of bundles and links each giving through `MedicationAdministration.request`. The request uses `intent=order`, authoring time, verified medication codes or text alone, dose, route, interval, PRN flag, rate range and daily maximum. Its timing bounds retain the intended start and planned end. A not-yet-started order has FHIR status `active` with its future intended start; an actual hold has `on-hold` and a text reason. Replacement orders use `priorPrescription`, indication uses `reasonCode` and target uses `note`. Actual stop reasons appear only after the stop. A missed dose is a `MedicationAdministration` with status `not-done`, `statusReason` its omission code in the local system `urn:synthicu:omission-code`, `effectiveDateTime` its due time and `request` its prescription; an as-of bundle holds it from the minute it is charted. FHIR R4 has no element for the time a given dose fell due, so the export leaves it out. All references resolve to visible resources; corrections follow the existing FHIR version-chain convention. See [MedicationRequest](https://hl7.org/fhir/R4/medicationrequest-definitions.html) and [Dosage](https://hl7.org/fhir/R4/dosage-definitions.html).

A giving marked entered in error is a `MedicationAdministration` with status `entered-in-error`. Otherwise, a giving whose end is not visible at T, an infusion segment or a timed dose such as a red cell unit, has status `in-progress` and `effectivePeriod.start` alone. Once its end is visible it is `completed` with the full period. One exception: a giving that is not an infusion, with no visible end, is `completed` once its start plus its dose divided by its rate is at or before T. This needs a start (or the event time, if no start is recorded), a finite dose in mL that is not negative and a finite rate in mL/h above zero. Its `effectivePeriod` still holds the start alone. This is a rule for the exported status, not proof that the dose was finished.

meta.versionId and meta.lastUpdated give the source row's version and available time at T, not a history across bundles: a later as-of bundle can change Patient.deceasedDateTime, a Procedure's end, and request, administration and order status under the same meta, and a receiving server sets its own.

No UK Core claim in v1: medicines carry RxNorm (15 codes: 13 from the MIT-LCP mapping, not rechecked, and 2, for midazolam and omeprazole, that replace codes RxNorm made obsolete and are recorded as checked against RxNorm) or text, never dm+d; dm+d needs product equivalence checked in a licensed dm+d release.

MedicationAdministration has no dosage.text, and route.text holds the route key (for example iv_additive), not its display name.

Conditions carry ICD-10-CM where verified and text otherwise. No SNOMED CT code is exported in v1, so UK Core's SNOMED CT UK preference is not met.

Blood pressure pairs use 85354-9 with 8480-6 and 8462-4 components in mm[Hg]. Cuff
components also retain 76534-7 and 76535-4. Pairing uses the same family, minute and
source. Valid rows pair with valid rows. Rows entered in error or cancelled pair only
with each other, so an invalid half never hides a valid one. Repeated readings within
a group pair in root-row order. A reading with no partner is its own panel. Its
missing component carries `dataAbsentReason` `unknown`, which R4 allows (rule vs-3).
This covers planted duplicates, readings whose partner was marked in error and
readings whose partner is not yet visible at T. So the export carries every row the
chart shows. MAP stays separate.

Panel ids hold across clocks, as a FHIR server keeps an Observation's id for its life.
The id is the chain root of the component that became visible first, or the
systolic's when both became visible together. So a diastolic shown alone keeps its id
when its systolic arrives. A row in error and its replacement share a chain root, but
the replacement is its own chain, so ids stay unique. A half later marked in
error leaves its pair, and each half then has its own panel under its own chain root.
Every current row id remains an identifier. `meta.versionId`
counts the changes to a panel's components, values and status up to T.
`meta.lastUpdated` and `issued` give the time of the last change. Both come only from
rows visible at T. An id can still end when two panels merge, for example when both
halves of a reading are marked in error at different times. This release has no FHIR
search API, so it offers no `component-code` or `code` search over the exported
Observations.

### Manual R4 validator handoff before release

Maintainer only: needs files not in the public release. The historical checks made
at an earlier source revision are recorded in the release's
[FHIR validation record](v1/FHIR_VALIDATION.md); it is not a fresh conformance
check of any public export.

This is a required manual step outside CI. A contract test checks the supported core vital-sign codes,
units and [mad-1](https://hl7.org/fhir/R4/medicationadministration-definitions.html#MedicationAdministration.dosage)
on a fixed, invented stay at +2 h, +36 h and the full record; it is not a full validator.

From the candidate release commit, a maintainer writes the three fixture bundles (early, late and full)
to `data/fhir-r4-release/` and records their hashes.

Use an approved local HL7 `validator_cli.jar`. Record its version and SHA256, Java
version, command, tested commit, bundle hashes, package versions, terminology access
and every error and warning. Run each of the three bundles with R4 explicitly selected:

```bash
run="data/fhir-r4-release/validation-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir "$run" || exit 1  # a new folder for each run, so no earlier result or log is overwritten
for name in early late full; do
  java -jar "$FHIR_VALIDATOR_JAR" "data/fhir-r4-release/$name.json" \
    -version 4.0.1 -output "$run/$name-validation.json" \
    > "$run/$name-validation.log" 2>&1
  printf '%s exit=%s\n' "$name" "$?"
done
```

Because bundles declare no `meta.profile`, also extract their supported vital-sign
Observations and run each against its core profile with `-version 4.0.1 -profile
http://hl7.org/fhir/StructureDefinition/<profile>`. Use `heartrate` for 8867-4,
`resprate` for 9279-1, `oxygensat` for 2708-6, `bodytemp` for 8310-5, `bodyheight`
for 8302-2, `bodyweight` for 29463-7 and `bp` for 85354-9. Preserve the original
Observations and their identifiers; record any reference-resolution limits of
the extracted resources. Check both BP components and all administrations' mad-1
outcomes in the complete bundles. Record unavailable terminology checks as unresolved.
Do not accept licences or bypass access gates to complete them. UK Core findings
are informational only. Keep the retained results with the release's validation record.

## Differences from Synthetic Hospital

Compared with Synthetic Hospital v1.3, as read on 7 October 2026:

- An episode has a clock T and a stay (`encounter_id`); there is no user login, RBAC or FHIR read API on this server. FHIR is an export (`synthicu export-fhir`).
- Task ids are strings, not integers. `split` comes from the task's `split:<name>` tag (`train` or `test` for generated tasks). `variant` is always null.
- There is no `/env/oracle/{id}`: the server never returns task gold or oracle data.
- `POST /agent/tools` needs an episode (`session_id` = `episode_id`) and its agent token or the scorer token, because every tool call needs a clock.
- Episodes live in memory (no Redis), so they do not survive a restart and are not shared between worker processes.
- Reset prewarms every current and history table in the episode's view before returning its brief. Rolling episodes do this at reset and before returning each next checkpoint. While that view remains in the 128-view cache, agent reads use its prepared tables without scanning the full stay. A view rebuilt after cache eviction is lazy again, so a later agent call can scan a full stay table on its first read. This residual is not a claim of timing isolation; no timing study was run for this change.
- `reset` also accepts `{stay_id, as_of}` for exploration without a task; such an episode has no reward.
- `observation_text` is compact JSON. Above 24,000 characters it is cut there and a short marker is added, so a cut text is no longer valid JSON (Synthetic Hospital v1.3: cut at 8,000).

## Task source

The server gets tasks from a `TaskSource` (`synthicu.tools.task_source`): `get_task(task_id) -> TaskItem`, `task_ids(family=None) -> list[str]`, and `score(task_id, Response) -> {"reward": float in [0, 1], "metrics": {...}}`. The server reads a task only through `TaskItem.public()`: the brief, `/score/instances` and `/score` responses are built from it, and gold stays inside the task source. Of `public()`'s fields the brief shows `task_id, family, stay_id, as_of, window_start, prompt, answer_type`; of its tags only the split, as the `split` field. `StubTaskSource` is a small in-memory source for tests; it scores with the same function as the real source. When `synthicu.tasks.source.load_task_source(cohort_path)` exists, `serve()` uses it automatically.

### Scoring and the boundary flag

The final answer goes in the named JSON field `answer`, the existing field of `submit_answer` and each `prediction`. For example, `{"answer": 4.2}` and `{"answer": "4.2 mmol/L"}` are equivalent when the prompt's Answer format asks for mmol/L. Numeric task schemas allow a number or a string. An integer task still requires an exact whole number. A JSON integer keeps its exact value, but a JSON number with a decimal point or an exponent is read as a float first, so digits beyond a float's precision are lost: send the answer as a string to keep every digit.

A numeric string contains one value, optionally followed by the unit printed in Answer format or one of its admitted spellings in [`UNIT_SPELLINGS`](../src/synthicu/tasks/score.py), subject to that table's public item-key restrictions. Signs, decimal points, scientific notation and correctly grouped thousands commas are accepted. A list, range or alternative such as `"4.2 or 9"` scores 0. Any other unit also scores 0, with no conversion, including when the value is zero. Unit matching ignores letter case, even where case alone marks a different prefix (M for mega, m for milli), so `4.2 MMOL/L` and `4.2 Mmol/L` are both read as mmol/L. Digits inside the listed unit, such as `x10^9/L`, `cmH2O` or `as a fraction of 1`, are part of the unit. Other prose is outside this answer format. Omit the unit for a task with no listed unit.

Give a time answer as one calendar date and time, such as `2151-01-04T00:03:00Z`. An answer in any other form may score 0.

If the numeric answer itself is JSON text, the scorer decodes it once and reads only its `answer` field. Numbers in other fields do not supply an answer or raise the boundary flag. A missing `answer` field, duplicate JSON fields or malformed JSON and an answer containing an object or list score 0. The parser reads `NaN` and `Infinity` as numbers, so they do not count as malformed. There is no separate `value` or `unit` argument: include any unit inside the answer string. Direct object-valued answers remain malformed on `submit_answer`; this does not introduce a typed value-and-unit contract. Numeric and time tolerances, list F1 and boundary credit are unchanged.

Both task sources score with `synthicu.tasks.score.score_item`. The rule is:

- Codified item: the match of the answer, times one half when `boundary_flag` is raised.
- Boundary item: half for an answer that matches the default or a listed alternative, and the other half for the flag on such an answer.

Only the JSON boolean `true` raises the flag. Every scoring path reads the flag the same way: `submit_answer` through `POST /env/step` and `POST /agent/tools`, `POST /score`, `POST /score/batch` and a responses file. Every other value is "not raised" and the answer is still scored: `false`, `null`, a missing key, every string and every number. When the value is neither a boolean nor null the metrics carry `flag_not_boolean: true`. The schema of the tool still gives `boundary_flag` the type boolean.

What makes a response malformed (reward 0, `malformed: true`):

- `submit_answer`: no `answer`; an answer that is not a number, a string or a list of strings (so null, a boolean and an object are malformed); an argument the tool does not have. A `note` that is not a string, null included, is turned into text and the answer is scored.
- `POST /score` and `POST /score/batch`: a prediction with no `answer` key. A note that is not a string is turned into text and the answer is scored, as in a responses file.

An answer the scorer cannot read is a wrong answer on every route, reward 0 and no error: an integer too large for a float (10^309 and above), an answer nested deeper than Python can walk and a time too far from the gold or too fine to subtract. These are the cases found and tested so far. A body that the server cannot parse as JSON is refused with an HTTP error and no score.

### What the agent is told about the flag

The instructions of an episode and the description of `submit_answer` carry one text (`FLAG_GUIDANCE` in `synthicu.tools.schemas`):

- Set `boundary_flag` to true when the published rules leave the answer open, and still give the best answer.
- Answer strictly from the record: "Answer only from what the chart records. Do not estimate or assume a value the chart does not hold, such as FiO2 from an oxygen flow. If the answer needs one, give your best answer and set the flag."
- Other examples, one for each boundary reason the answers engine can still give: the choice of definition, baseline, weight or missing-data rule; a clinical judgement, such as whether a value is an artefact. There is no cut-off example: threshold margin is codified, and a value is scored as charted.
- The cost: a flag on an answer that the rules settle halves the credit for that item, so the flag should be raised only when the agent thinks it more likely that the rules leave the answer open than that they settle it. This assumes the answer is as likely to match either way. In general, the flag pays when the chance that the item is a boundary item and the answer matches exceeds the chance that it is codified and the answer matches.

The text does not ask for a flag on entries charted late: no answer has that as a boundary reason, and items whose prompt speaks of late entries are codified.
