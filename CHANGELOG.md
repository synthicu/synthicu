# v1 changelog

Synthetic data. Clinically unreviewed.

This selected change account includes source integrated through 6 November 2026; integration is not clinical validation.

Later changes, up to the release identified in the [public README's release information](docs/v1/PUBLIC_README_v1.md#release-information), are not described here. This is selected development history, not a list of what the public release ships.

## Changes integrated on 6 November 2026

- Integrated further generator realism changes across the bounded synthetic care pathways.
- Updated chart-grounded notes, shared as-of state and consistency checks. Some identity, side, mobility and time-expression errors may remain.
- Added recorded procedure laterality and chart-contract v8 integration, together with comfort-care drain-check handling.
- Added allergy questions, giving nine single-time task families in the current source, and configurable per-stay update/revision counts.
- Updated chart presentation and rolling-stop handling. These changes alone do not establish browser or accessibility support.
- Added runner key-selection and provider-stop safeguards. Their existence does not establish that a paid run occurred or authorise spending.
- Added preflight, aggregate-reconciliation and candidate-bound evidence declaration checks. Structural consistency does not authenticate underlying evidence or complete release gates.

## Earlier selected integrated capabilities

### Generator realism

- Corrected pre-admission visibility, line charting and dialysis-catheter representation.
- Added a local profiler for charting calibration.
- Built the first clinical-tuning decisions into the synthetic generator.
- Merged further generator repairs and tuning.
- Added noradrenaline-syringe and insulin modelling.
- Added medication-timing calibration with synthetic fixture tests.
- Added scheduled dose rounds and early, late and missed-dose modelling.
- Merged changes to start timing, admission weight, order sets and suspected infection source.
- Added oxygen-prescription handling.
- Added substrate-glucose modelling alongside variable-rate insulin.
- Added phosphate and magnesium replacement modelling.
- Corrected breathing-trial timing.
- Changed red-cell ordering.
- Corrected the low-pressure treatment measure.
- Updated citrate and electrolyte-recheck handling.
- Changed the DKA stop-reason representation.
- Changed the ARDS, AKI and septic-shock condition rows.
- Changed small recurring patterns in generated records.
- Merged changes for access, insulin, bowel treatment, line removal and monitoring.
- Merged kidney-injury and related generator changes.
- Added admission past-history charting.
- Merged bed-wait, prone-turn, intubation and plan changes.
- Added nasogastric-tube placement and position-check modelling.
- Merged fluid, kidney and circulation changes with a variability report.

### Notes

- Added the v1 note engine, new note types and note-consistency lint.

### Procedures

- Added bedside ultrasound, pleural-tap, chest-drain and lumbar-puncture modelling.

### Chart

- Added a persistent desktop and phone patient chart with replay and pinned dictionaries.
- Added display names for coded keys in the visible-data dictionary.
- Added a compact organ time grid with paired blood pressure and infusion columns.
- Added a compact patient bar and everyday chart-review views.
- Added prescriptions linked to administrations.
- Exposed prescriptions through chart tools and FHIR bundles.
- Added a prescription medication chart with cutoff-aware administrations.
- Added due-dose and missed-dose support in tools, FHIR export and the chart.
- Added time-visible allergy status to the stay summary.
- Updated viewer time limits and decision wording.

### Tasks and scoring

- Fixed an answer-engine unit fault and flagged missing creatinine.
- Added do-nothing baselines and revised unnecessary-flag scoring.
- Added NEWS2, ARDS, Sepsis-3/shock and DKA-resolution answer modules.
- Added the medication task family.
- Added rolling episodes with four-hour checkpoints and availability-aware revision scoring.
- Added the two-clock experiment implementation; no performance claim is carried here.
- Added exact numeric and time-bound checks to the practice-data scorer.
- Added a deterministic expert-reader baseline (code, not a clinician) that uses the public tools, with bounded observations.
- Merged the subsequent answer-rule changes and fixes.
- Added opt-in stateless item series.
- Updated the Sepsis-3-now active-infection rule.
- Added first-time questions at drawn times across stays.
- Fixed arterial worst-phase selection and clarified task-decision text.

### Runner and tools

- Added a model runner with isolated environments and redacted traces.
- Added lazy record-view and generation/lint performance changes.
- Added runner spend, retry and observation controls.
- Fixed audit exit codes and added targeted leakage checks.
- Added client-compatibility work for the Synthetic Hospital and MedAgentBench interfaces. The MedAgentBench part, a FHIR read server, is not in the public release.
- Added Anthropic thinking, shared tool-cache and per-request pricing support.
- Allowed one correction of a malformed runner submission.
- Merged v1 FHIR export and dictionary fixes.
- Changed runner redaction to avoid slowing as a run progresses.
- Added the OpenAI Responses transport.
- Added pandas 3.1 compatibility and lifted the dependency upper bound.
- Updated runner observation fallback and server sampling.
- Updated base FHIR export and exposed CLI worker control.


## Documentation and evidence boundary

Design documents and planned follow-on features are not shipped capabilities.

No clinical validation, completed human study, paid model result, complete external FHIR validation or release-result reproduction is claimed here. Merged tests are not evidence they ran on the final candidate; skipped or absent checks are not passes.

See [known limitations](docs/v1/KNOWN_LIMITATIONS.md), the [datasheet](docs/v1/DATASHEET.md), [installation guide](docs/INSTALL.md) and [runner guide](docs/RUNNER.md).
