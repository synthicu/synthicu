# SynthICU

**Synthetic data. Clinically unreviewed.**

SynthICU is rule-based: its ICU stays are fictional, and they are not made from patient records.

This is release v1 of SynthICU, as its [release information](#release-information) identifies it; the Python package inside it is version 0.1.0.

A rule-based suite for researching how language-model agents read adult general intensive care charts. It ships fictional ICU stays, serves the record as it was available at a chosen time and computes answers under documented rules. The stays and their templated notes come from a rule-based generator that is not part of the public release. The shipped cohorts were generated offline from rules and a seed.

This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. This is not clinical validation. See the [licence and citation FAQ](FAQ.md#18-how-do-i-cite-it-and-what-is-the-licence).


## What is public and what is not

This release includes the test harness, the practice-data scorer, the practice data and the Inspect kit. The red-team round's question builder and scorer stay private because they read the answer keys.

## What the suite provides

- Time-aware chart access. Event time records when something happened; availability time records when it became visible. An as-of view exposes only information available by the requested time and handles visible corrections. Deliberately broken versions of the as-of cut and the correction rules (for example, a one-minute shift in the cut, or a correction applied before it was charted) were each caught.
- Deliberate chart imperfections, including missing observations, late entries, artefacts and amended results. These are generated features, not permission to disregard unintended software faults.
- Code-computed answers, including SOFA, SOFA-2 and KDIGO, with explicit boundary flags where the implemented rules allow more than one answer.
- Nine task families in this release: first time, latest value, medication, pending, revision, score at time, trend, update and allergy.
- Local tools, an HTTP service and chart viewers. A FHIR export exists. The exporter targets FHIR R4 4.0.1. Full R4 4.0.1, profile, terminology and UK Core conformance are not established; no HL7 validator was run. In the recorded practice-cohort check at an earlier source revision, all 2,310 tested bundles and their resources passed the `fhir.resources` R4B (FHIR 4.3.0) model checks. Selected scripted R4 Vital Signs checks passed for six profiles and for the pulse-oximetry (SpO2) subset of oxygen-saturation observations. Laboratory arterial oxygen-saturation (SaO2) observations did not meet that profile's required `vital-signs` category check. The release's [FHIR validation record](FHIR_VALIDATION.md) gives the details. This README does not claim equivalence with every external agent system.

The simulated courses are pre-generated. An agent reads a chart; it does not manage a patient through treatment. The main source implementation is the boundary for the instructions here. Open development branches and proposed features are not included merely because a document describes them.

## Intended use and limits

Use the suite for research on chart reading, time-aware retrieval, calculation under stated definitions, correction handling and tool reliability. It can support controlled software comparisons, provided each comparison records its code, data, task and configuration versions.

Do not use it for patient care, clinical advice, treatment selection, causal inference, treatment-effect estimation or clinical safety certification. It is not a physiology model or a source of treatment-decision ground truth. General adult ICU is the scope; liver failure, transplant and hepatobiliary scenarios are excluded.

The generator uses a limited set of scripts and templated language. Its sampling is engineered rather than representative of a hospital population. Scores measure agreement with implemented rules, not independent clinical truth. They do not establish real-world clinical performance or fairness. Synthetic records include severe illness and death.

## Evidence and comparison limits

This is not the first clinical benchmark or leaderboard. This release holds rule-built longitudinal ICU charts, an as-of view and corrections hidden until they are charted. It makes no performance or superiority claim.

**Performance evidence: none in this README.** Round-one results, when published, follow the [leaderboard method](LEADERBOARD_method.md).

## Your first hour: choose the route before running anything

This is a static documentation walkthrough, not a timed or executed acceptance test.
Use the example only with the source supplied by the release. Do not substitute
restricted material for missing assets.

| Step | Route and expected outcome | Stop or limitation |
|---|---|---|
| Install | Obtain the release source named in the [release information](#release-information) and follow [Install](../INSTALL.md), choosing one exact or flexible route. Keep that environment active. | An allowed Python version is not a tested-platform claim. |
| First run | Run the [packaged quickstart](#packaged-quickstart-no-generation) on the shipped `data/dev` cohort. Then follow [First local chart](../QUICKSTART.md) to open one stay of the same cohort. | Completion alone is not a clean check or reproduction of released results. Do not write over the shipped cohorts, a downloaded release or an existing example. |
| Read a chart | Use the quickstart's viewer command, open its named HTML output, then read the [record explainer](CLINICIAN_RECORD_EXPLAINER.md). | The local API is a different interface. The developer chart is not an isolated evaluated-agent environment. |
| Score a model | First distinguish the documented local baseline check below from [running your own model](OUTSIDE_EVALUATOR.md). | Baselines do not call your model. The Inspect kit's model mode (in `integrations/inspect/`) is the supported way to run a model on the practice tasks (tested with Inspect's mock model, and run once with a real model on three practice tasks), and the release also supplies `run-agent` provider routes, which have not been tested with real models in this public configuration. The release does not supply separately cleared saved-response replay. |
| Cite the suite | Read the citation section below and retain exact source/data/task identities. | Until the citation is supplied, do not invent authors, a DOI or a release identity. |

The reproducibility guide is a later, version-matched workflow, not a prerequisite
to viewing one local chart. Full test suites and a new provider run are not required
for the first-chart route.

## Packaged quickstart: no generation

The public tree ships two practice cohorts under `data/`, both from seed 20261007: the 30-stay development cohort `data/dev` and the 300-stay cohort `data/v0`. The release cannot make new cohorts: the generator is not part of it. `data/v0` is the first of the three cohorts the generator's clinical targets were tuned on, so treat any realism check on it as in-sample. The other two tuning cohorts stay private. From the root of the exported tree, with the environment from [Install](../INSTALL.md) active, these four commands need no generation, API key or model call:

```sh
synthicu --help
synthicu dictionary --out data/quickstart/dictionary.json
synthicu baselines --cohort data/dev --tasks data/dev/tasks.jsonl
python -m pytest -q tests/test_public_release.py --basetemp=data/quickstart/pytest
```

The last command is the shipped smoke check; it needs the test dependencies that [Install](../INSTALL.md) documents. It keeps pytest's temporary files in `data/quickstart/pytest` and clears that folder at each run, so keep nothing else there. If you installed the wheel rather than a checkout, add them with `python -m pip install '<wheel file>[dev]'`, naming the wheel from the [release information](#release-information). Keep the shipped cohorts unchanged.

Installation and this quickstart do not establish browser compatibility, paid-provider behaviour or clinical validity.

## Check your download

Cohorts are checked by hash, not rebuilt. From the root of the exported tree, this checks the listed tree files against `SHA256SUMS`, leaving out the two archive rows:

```sh
grep -v -E '  [^/]+\.(whl|tar\.gz)$' SHA256SUMS | sha256sum -c -
```

On a Mac, use `shasum -a 256 -c -` in place of `sha256sum -c -`. Plain `sha256sum -c SHA256SUMS` fails inside the tree, because the two archives sit beside it, not in it. The [reproducibility guide](PUBLIC_REPRODUCIBILITY.md#3-check-your-download) shows how to check the archives and each cohort's fingerprint.

## Go further with the shipped cohort

These commands use the shipped `data/dev` cohort and its task file. They do not download a dataset, use a model provider or need real patient data. Write outputs under `data/quickstart/` and keep the shipped cohorts unchanged.

To open a chart, follow [Open one stay](../QUICKSTART.md#3-open-one-stay). Its example writes `data/quickstart/S00002.html`; opening that file is separate from starting the API service below. The [record explainer](CLINICIAN_RECORD_EXPLAINER.md) explains the two chart times and why missing does not mean normal.

The baseline command in the packaged quickstart runs the baseline agents on the shipped task file. The task file contains answer-bearing evaluation material. Keep it with the evaluator, not in an evaluated agent's filesystem or prompt. Baseline results are software checks, not clinical validation or evidence of a completed model evaluation.

To score answers you already hold against the shipped task file, put your existing responses file at `data/quickstart/responses.jsonl` or replace that path in the command. The preceding steps do not create the file:

```sh
synthicu score --tasks data/dev/tasks.jsonl --responses data/quickstart/responses.jsonl
```

`synthicu score` does not run a model. The [reproducibility guide](PUBLIC_REPRODUCIBILITY.md#6-exercise-the-practice-data-scorer-with-local-baselines) gives the responses format and how each line is read. Pass only task ids from the shipped task file: a response with an unknown task id is ignored without a warning. Use the task file of the cohort your answers came from, such as `data/v0/tasks.jsonl` for `data/v0`. Task ids repeat across the two cohorts with different questions, and the scorer matches by id alone, so the wrong file gives a wrong score without a warning.

To start the local SynthICU API service (not a browser chart):

```sh
synthicu serve --cohort data/dev --host 127.0.0.1 --port 8000
```

Keep this development service local. Starting it does not establish authentication, public-hosting safety or an isolated evaluation environment. Consult the matching [server guide](../SERVER.md) for the API and [dictionary](../DICTIONARY.md) for fields, units and visibility metadata.

To open the patient chart, a browser page that reads only the visible tables:

```sh
python patient-chart/server.py --visible-dir "$PWD/data/dev/visible" --database data/quickstart/chart.sqlite3 --port 8790
```

`--visible-dir` must be an absolute path to a cohort's `visible` folder. Run `python patient-chart/server.py --help` for the other options. Keep it local.

These are documentation examples, not a release acceptance test.

## Terms used here

- **As-of view:** the record as it was available at a chosen time.
- **Codified item:** a task whose answer the implemented rules fix to one value.
- **Boundary item:** a task where the rules allow more than one answer. The task file holds a default answer and the alternatives. The **boundary flag** (`boundary_flag: true` in a response) says that the answer sits at such a boundary.
- **Task gold:** the answers in a task file. They belong with the evaluator, never with the agent.
- **Task projection:** what an evaluated agent may see of a task: each line of a cohort's `tasks.jsonl` without `gold` and `provenance_row_ids`, keeping only its `split:` tags, as `TaskItem.public()` returns it.
- **Oracle:** the generator's hidden state behind each stay. It is not part of the public release.
- **Score headings:** `cod acc %` is codified accuracy; `unnec flags` counts flags raised on codified items and `unnec %` gives them as a percentage of codified items; `bnd flag %` is the share of boundary items flagged; `bnd alt %` is the mean best match score across boundary items; `reward %` is the mean reward.
- **Baseline agents:** `engine` answers with the suite's own answer code, so it must score 100% on codified items: a consistency check, not a model. `last_value` takes the latest charted value without status, comment or amendment handling. `future` is the engine reading the record 48 hours later, to show what leakage would gain. The do-nothing agents never open the record; their scores show how much a family can be guessed without reading.

## Data custody and evaluation separation

The generated records are fictional. No real patient records, and no external benchmark's cases, answer keys or scoring files, belong in this repository or in the example above. Separate calibration inputs or human-study responses are not part of the synthetic release by implication.

Keep the evaluator and the evaluated agent separate:

- Give the agent only the authorised task projection and time-filtered chart interface or approved as-of export.
- Do not give it raw full-history tables merely because their directory is called `visible`. Those tables can contain information unavailable at the task time.
- Keep task gold, hidden generator state, oracle material and developer reports outside the agent's access. A developer viewer with an oracle overlay is not an agent interface.
- Never give an evaluated agent the viewer HTML from `synthicu viewer`, or a screenshot of it: its Answers tab shows the computed answers at every hour, with or without the oracle overlay, and the file holds rows that become visible only later.
- Public task answers are sampled computed answers, not an hourly export of every registered answer. Do not treat a task file as a complete answer set.
- Do not put secrets, restricted evaluation material or real patient information in prompts, logs, screenshots, repositories or exported bundles.

The examples above run local baseline, scoring and viewing work only. External model adapters are separate integrations: using one requires a deliberate choice of provider, credentials, data handling and cost controls. Nothing in this quick start enables or authorises paid calls.

For reproducible research, record the source revision, exact dependency versions and the hashes of the cohort and task files you used. Cohorts are checked by hash, not rebuilt: see [Check your download](#check-your-download). Keep public development work distinct from any separately governed evaluation.

## Licence and distribution

This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. This statement does not establish completed rights clearance. Licence files and asset coverage are in `LICENSE`, `LICENSE-DATA` and `NOTICE`. Repository visibility does not grant distribution rights for other assets.

## Cite the version you actually used

See CITATION.cff for the version citation; cite a DOI only if one is published for the matching release. Do not invent authors, a publication date or an archival
identifier. Keep a record of the exact source commit, permitted data/task versions
and access date. A citation does not establish clinical or rights clearance.

## Release information

- Public source address: <https://github.com/synthicu/synthicu>.
- v1 tag: v0.1.0. Use the public release tag to identify the published commit, the release page for its publication date, and PUBLIC_TREE_MANIFEST.json for the source revision.
- Data: the two practice cohorts ship in this tree under `data/`; `PUBLIC_TREE_MANIFEST.json` and `SHA256SUMS` list the hashes. To download the checked archives, use the assets on the matching GitHub release and verify them against SHA256SUMS.
- Package: the matching GitHub release also carries `synthicu-0.1.0-py3-none-any.whl`. Get the SHA-256 of `PUBLIC_TREE_MANIFEST.json` from <https://synthicu.ai/>.
- Datasheet, changelog and known limitations: the [datasheet](DATASHEET.md), the [changelog](../../CHANGELOG.md) and the [known limitations](KNOWN_LIMITATIONS.md).
- Licence files and notices: `LICENSE`, `LICENSE-DATA` and `NOTICE` at the root of this tree.
- See CITATION.cff for the version citation; cite a DOI only if one is published for the matching release.
- Maintainer contact: The repository issue tracker for non-sensitive project issues; see SECURITY.md for sensitive faults.
- Issue reporting: the repository issue tracker; for a sensitive fault, [Reporting faults privately](../../SECURITY.md).

An old test count or a successful local example is not release clearance.


Synthetic data. Clinically unreviewed.
