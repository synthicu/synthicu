# Dataset datasheet for v1

**Synthetic data. Clinically unreviewed.**

This datasheet follows the
seven lifecycle sections in [Gebru et al., Datasheets for Datasets](https://arxiv.org/abs/1803.09010).
It describes release v1 of SynthICU. Its tag is in the release
information of the [public README][readme], which says where to find its date and commit;
`PUBLIC_TREE_MANIFEST.json` gives its source revision.

**What this datasheet may state about generation.** The generator, its
configuration and its settings stay private. This datasheet states only:

- the five admission-pathway design shares, as the registered round-one analysis
  plan (DOI 10.17605/OSF.IO/B4CPH) states them:
  septic shock 35%, postoperative 25%, ARDS 20%, DKA 15% and AKI 5%. These are design shares, not measured prevalence.
- counts that anyone can compute from the published practice cohorts;
- the analysis plan's own numbers.

Every other generator setting stays private: configuration values, case mix
beyond those design shares, distributions, sampling parameters, chart-mess
frequencies and tuning results.

## 1 Motivation

SynthICU is intended for evaluating and training language-model agents
that read adult general ICU charts. Its central question is whether an agent
can use the information available at a particular time, compute defined
answers, and recognise where the rules leave uncertainty.

The documented design combines longitudinal charting, separate event and
availability times, corrections that appear only when made, deliberately
introduced chart imperfections, and code-computed answers. These features
support controlled study of chart-reading behaviour without requiring
credentialed patient data. The generator uses rules and a seed;
no language model generates the dataset. Models used by an evaluation runner
read the record; no model generates it. [README][readme]

Creating organisation, funder, grant identifiers and conflicts of interest: Not
supplied in this version. Author credit is in `CITATION.cff`. This datasheet supplies no personal
details and does not infer institutional sponsorship from repository ownership.

## 2 Composition

The represented unit is a synthetic adult ICU stay with related patient,
admission, chart, laboratory, medication, fluid, procedure, condition, note and
other record entries. The dictionary also documents prescriptions, holds,
omissions, allergies and usual medicines. Records contain coded categories,
numbers, times, identifiers and some text. The two shipped practice cohorts hold
30 stays (`data/dev`) and 300 stays (`data/v0`). In each shipped cohort, `visible/`
holds 18 tables and `dictionary.json`; the cohort's `manifest.json` gives each
table's row count and hash, and `PUBLIC_TREE_MANIFEST.json` gives the size of every
shipped file except itself and `SHA256SUMS`. The task file holds 730 items in the shipped `data/dev` cohort and
7,019 items in the shipped `data/v0` cohort. The practice task files were built with a default target of one `update` and one `revision` question per stay. This is a build setting, not a per-stay count or cap: the build can add an optional second `revision` question to a stay. `data/dev` has 30 `update` and 44 `revision` items over 30 stays, and `data/v0` has 300 `update` and 425 `revision` items over 300 stays; for round one's part 1, the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) states that "Each stay offers K = 4 `update` and 4 `revision` questions". The stays are adult general ICU stays;
the specialist exclusions are listed in [Contributing](../../CONTRIBUTING.md).
Development examples are not release denominators.

In the shipped practice cohorts, timestamps fall in 2150 to 2152; the only earlier dates are premorbid creatinine
results, which fall in 2149. Timestamps have no timezone annotation but mean UTC. Clinical units follow UK conventions; display names and units are supplied by a dictionary shipped
with the visible tables. Demographic fields include age and sex. Their
distributions and the case mix are generator settings and stay private,
apart from the design shares listed above.
No population-representativeness claim is established by these docs.
[Dictionary][dictionary]

Every visible table has event and availability times. Admissions become
visible at admission and discharges at discharge; a running infusion's future
end is masked. Missing values, artefacts, delayed entries, amended results
and conflicting weights are deliberate features. Their frequencies are
generator settings and stay private. Known limitations of the record are listed
in [Known limitations](KNOWN_LIMITATIONS.md).

The current source includes nine single-time task families: first time, latest value,
medication, pending, revision, score at time, trend, update and allergy. Procedure
laterality and the current chart contract are integrated; a recorded side does not
resolve a missing side. Both shipped task files have items in all nine families;
each cohort's `tasks.summary.json` gives the count for each family. The chart
contract version is `visible-patient-v8`.

Targets include separately named SOFA and SOFA-2 scores and other
code-computed answers. Boundary items allow listed alternatives rather than
presenting every answer as certain. Each item in a shipped task file carries a
`split:train` or `split:test` tag. Items are assigned to a split by stay, from a
stable hash of the stay id (`split_of` in `src/synthicu/tasks/common.py`), and
`tasks.summary.json` gives the split sizes.
[README][readme]

## 3 Generation process

The acquisition process is rule-based generation rather than
collection of patient charts. Notes use deterministic templates. This
datasheet does not claim that generated records reproduce a hospital's
population, workflow or physiology.

In `PUBLIC_TREE_MANIFEST.json`, `tooling_sha256`, `rehearsal_report_sha256` and `review_record_sha256` bind release-process records that are not published. `cohort_measurement_sources` maps each recorded cohort run to its source commit. Use the matching candidate record for generation dates, if reported.

The configuration and sampling parameters stay
private. Both practice cohorts use seed 20261007; each `manifest.json` records
it. `data/v0` is one of the three cohorts the generator's clinical targets were
tuned on, so a realism check on it is in-sample. Six of the 30 `data/dev` stays are the same as `data/v0` stays. This datasheet is not a release
generation attestation. [README][readme]

The design reflects human choices about clinical conventions
and tuning, including areas left for further judgement. Such decisions
describe how the simulation was constructed; they do not establish independent
clinical validation. Contributor roles, compensation, institutional or ethics
review, and the rationale for any consent determination: Not supplied in this version.
The synthetic design alone is not a legal or ethics determination.

Introduced imperfections are recorded in a hidden log. Its existence explains
the design but does not authorise exposing it to an evaluated agent. The
records come from rule-based generation, as above, not from patient charts. This datasheet does not report a check of the shipped cohorts for accidental real-person content.
Third-party material and any restrictions on it are covered in
[section 6](DATASHEET.md#6-distribution).
[README][readme]

## 4 Processing and labels

Consumers should preserve the distinction between when something happened and
when it became available. A retrospective complete chart is not equivalent to
the time-limited observation supplied to an agent. Each shipped cohort holds
`visible/`, `manifest.json`, `tasks.jsonl` and `tasks.summary.json`; the
generator's hidden files and its configuration are not shipped.

The dictionary supplies names, units, vocabulary mappings and display order.
Use it from the same visible folder as the tables, match on coded keys rather
than display names, and preserve nulls separately from empty strings. Its
version does not change for every vocabulary edit, so a matching version
string alone does not establish that files belong together. Do not round stored
values or laboratory reference limits below their documented precision.
[Dictionary][dictionary]

Answer conventions include explicit missing-data rules and boundary flags.
A matching boundary answer earns half credit without the flag and full credit
with it; flagging a codified item halves its matched credit. Only boolean
`true` raises the flag. The labels have had no clinical review.

The installation guide separates an exact dependency snapshot from flexible
installation. It explicitly leaves release-result reproduction unverified.
An environment self-check is not a cohort, manifest or answer comparison.
[Reproduce the public v1 release](PUBLIC_REPRODUCIBILITY.md) gives the checks a
reader can run and the fingerprints of the shipped cohorts; for the release's own results, use a
separately published exact-candidate record if one is available. [Install][install]

## 5 Uses

Intended research includes time-aware chart retrieval, calculation under
documented conventions, handling incomplete or amended records, and identifying
answer uncertainty. Training use requires a declared split and protection
against evaluation contamination. The splits are those of the shipped task
files ([section 2](DATASHEET.md#2-composition)). This datasheet does not list completed experiments, publications or model results.
The [leaderboard method](LEADERBOARD_method.md) states what round one publishes and when.

The dataset is clinically unreviewed. It is not a physiology model or a source
of management gold. Do not use it for clinical decisions, causal inference
or treatment-effect questions. Synthetic regularities and templated wording
may create shortcuts; success here does not establish safety or usefulness
with real patients. This datasheet gives no generalisation or
subgroup-performance evidence. [README][readme]

The runner's default mock submits a fixed zero. Its score is a smoke check,
not a model result or a useful clinical baseline. [Runner][runner]

## 6 Distribution

This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. Licence files and per-asset coverage are in `LICENSE`, `LICENSE-DATA` and `NOTICE`. Third-party material, rights and access conditions: the Python packages this code needs are installed separately under their own licences, and the code includes LOINC, RxNorm and ICD-10-CM codes with display text, and UCUM unit codes, which keep their own terms and may not be the most current. Hosting location: <https://github.com/synthicu/synthicu>. See CITATION.cff for the version citation; cite a DOI only if one is published for the matching release.
A reserved DOI is not a published archive. This datasheet grants no new distribution rights.

A trusted chart service reads record rows from `visible/`. Give an agent being tested
only the tools, not these files. Other cohort files must not be assumed safe
to expose. The runner's model-facing surface contains the
public brief, task inputs, tool schemas and observations; it excludes gold,
provenance, private mappings, scores and scorer credentials. A runnable
harness package and an agent-visible package have different boundaries.
[Dictionary][dictionary]; [Runner][runner]

The release identifies its files and their hashes in `PUBLIC_TREE_MANIFEST.json` and `SHA256SUMS`.
Check the listed files and archives against trusted copies of `PUBLIC_TREE_MANIFEST.json` and `SHA256SUMS`; `SHA256SUMS` does not list itself. Get the manifest's SHA-256 from <https://synthicu.ai/>. Use a separately published exact-candidate record for test and baseline evidence if one is available.

## 7 Maintenance

Responsible maintainer, support contact, hosting commitment, funding horizon,
update cadence and end-of-support policy: Use the repository issue tracker for non-sensitive issues and the private route in SECURITY.md, once it is enabled and verified, for sensitive reports; this document makes no support or update commitment.
Reporting faults: [Reporting faults privately](../../SECURITY.md). Submitting changes:
[Contributing](../../CONTRIBUTING.md). Reviewing downstream contributions,
issuing corrections and notifying users: Use the public contribution guidance for proposed changes; record the released revision and the date of each subsequent correction, and explain which earlier results remain comparable when relevant.

Record the released revision and the date of each
subsequent correction. Changes to generation rules, answer conventions,
dictionary contents or splits need an explanation of which earlier results
remain comparable. Archive and deprecation policy: This datasheet makes no archive-retention or deprecation commitment.

This datasheet makes no claim of clinical review, release clearance or completed
reproducibility validation.

[readme]: PUBLIC_README_v1.md
[install]: ../INSTALL.md
[dictionary]: ../DICTIONARY.md
[runner]: ../RUNNER.md
