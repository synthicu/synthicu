# v1 known limitations

Synthetic data. Clinically unreviewed.

This summary identifies limitations; it does not establish release acceptance or clinical validation. It describes the source of this release; its tag, and where to find its date and commit, are in the release information of the [public README](PUBLIC_README_v1.md#release-information).

A proposed repair is not evidence of a released capability. Earlier findings have not all been rechecked against the release; omission from this summary does not close them.

## What the suite does not establish

- The records are synthetic adult general ICU records, not a representative patient sample. Case mix, frequencies, timing distributions and correlations are modelling choices unless separately supported by evidence.
- The generator is not a physiological, pharmacokinetic or causal model, and it has not been checked as one. Its medication, ventilation, circulation, renal, nutrition and procedure rules are not clinical recommendations or management gold.
- Performance on chart-reading tasks does not establish clinical competence, safety, treatment benefit or suitability for patient care. Human realism and clinician studies remain separate evidence, not results supplied by this document.
- Source integration, constructed tests, complete-suite execution, browser/accessibility acceptance, privacy checks and clinical review are distinct. None substitutes for the others. Skipped, failed and unrun checks do not establish a pass.
- This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. The public harness uses the practice-data scorer. Licence files and per-asset scope are in `LICENSE`, `LICENSE-DATA` and `NOTICE`. This summary does not establish third-party rights checks and grants no new rights.

## Current scope and pending corrections

| Area | Limitation and inference to avoid |
| --- | --- |
| Case mix | Selected adult general ICU pathways do not cover all critical-care populations, operations or disease combinations. The dictionary is a vocabulary, not proof that every label occurs. Scenario and subgroup counts are not given here. |
| Notes | Template-generated notes and consistency checks do not establish realistic narrative variation or complete clinical grounding. Identity, side, mobility and time-expression errors may remain. |
| Comfort care | Symptom-directed treatment and charting are simplified. Drain-output and palliative-driver charting may be incomplete. Continued chart rows or a stopped monitor do not independently establish the patient's care goals. Do not infer an accepted clinical ceiling or cessation rule. This behaviour has had no clinical review. |
| Nutrition and route suitability | A recorded enteral route does not prove that a formulation is tube-suitable or that swallowing is safe after tube removal. Nil-by-mouth and tracheostomy entries may be inconsistent. Formulation coverage remains limited. |
| Arrest and recovery | Final arrest-rhythm representation is simplified. Administrative end of stay is not hospital survival, recovery readiness or a death confirmed by an independent source. Post-ICU outcomes and readmissions are not established. Endpoint and timing conventions are not confirmed here. |
| Procedures and devices | Recorded procedure laterality is integrated: a known side is recorded, and a missing side stays unknown. This does not establish complete insertion safety, device care or complication modelling. Dictionary and chart agreement and browser behaviour are not established here. |
| Tasks | The source has nine single-time families, including allergy. Code-computed targets and boundary alternatives are definitions within this suite, not universally correct clinical answers. Splits and exclusions are not given here. |
| Practice tasks | The practice task files were built with a default target of one `update` and one `revision` question per stay. This is a build setting, not a per-stay count or cap: the build can add an optional second `revision` question to a stay. `data/dev` has 30 `update` and 44 `revision` items over 30 stays, and `data/v0` has 300 `update` and 425 `revision` items over 300 stays; for round one's part 1, the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) states that "Each stay offers K = 4 `update` and 4 `revision` questions". |
| ARDS rule-out shortcut | An ARDS rule-out shortcut may remain. |
| Pilot and model results | Small development checks are descriptive feasibility evidence, not a model ranking or clinical validation. Declaration checkers check supplied structure, not the authenticity of evidence or completion of a paid evaluation. A result claim needs accepted run settings, denominators, failure coverage and uncertainty. |
| Public results | Some evaluation material has separate publication restrictions. A complete run directory is not a public dataset, and scoring information must remain separate from agent observations. The [leaderboard method](LEADERBOARD_method.md#publication-at-launch-and-later) states what round one publishes. |

## Clinical-model boundaries

The following qualifications remain relevant even where individual source defects have been repaired. They describe limits of interpretation, not acceptable substitutes for correcting an included defect.

- **Circulation and fluids:** selected vasopressor responses do not establish comprehensive inotropic support, individual perfusion targets or regional perfusion. Bolus and fluid-balance rules are not a full fluid-responsiveness assessment or closed whole-body water budget. Weight trajectories and removal settings are not measured delivered clearance or clinically tested de-resuscitation plans.
- **Sedation, pain and delirium:** assessment proxies and bounded response clocks do not establish individualised titration, complete non-verbal pain assessment, product-specific duration rules or a complete delirium-management bundle. Episode termination is not a guarantee of recovery.
- **Respiratory support:** ventilation and non-invasive support use simplified mechanics, pressure response and timing. Low support does not prove airway patency or decannulation readiness. Timing distributions are not measured UK-wide care latencies.
- **Electrolytes, glucose and renal support:** monitoring and rescue pathways are bounded. They do not establish complete sodium/calcium accounting, dysnatraemia management, product-specific insulin transitions, delivered renal replacement dose or universal drug-clearance calculations.
- **Blood products and anticoagulation:** represented administration and laboratory gates do not establish complete major-haemorrhage, coagulation, contraindication, mechanical-prophylaxis or linked reassessment pathways. Fixed response assumptions are not treatment-effect estimates.
- **Nutrition and devices:** feeding waits, escalation, tube checks and structured device records are partial. They do not establish comprehensive energy/protein provision, parenteral nutrition, aspiration prevention, swallowing recovery or complete device history.
- **Observations and laboratories:** recorded samples are not continuous monitoring. Delays, amendments and repeats do not supply a complete specimen-rejection, communication, acknowledgement or action audit trail.
- **Excluded follow-on scope:** theatre tracheostomy, one shared daily fluid aim, new atrial-fibrillation episodes and deliberate labelled copy-forward slips are not established v1 capabilities. Cryoprecipitate management is not comprehensive. These omissions must not be read as appropriate clinical practice.

## Answer and interface boundaries

List answers earn partial credit for overlap with the answer key (set F1). So a do-nothing agent that never opens a chart scores 32.3% on the shipped `data/v0` practice cohort: that is `prompt_best` in the 5-fold table that `synthicu baselines` prints. Read every score beside the do-nothing score for the same cohort and table.

| Area | Qualification |
| --- | --- |
| Time and revisions | Event time and availability time differ. Retrospective complete records are not equivalent to an agent's time-limited view. Equal-time precedence, revision persistence and at-time versus historical interpretation require the exact documented convention. |
| Numeric answers | Input selection, pairing, units, rounding, missing-data rules and boundary flags determine the result. Ratios and correction formulas are not comprehensive clinical models. Temporal coherence is not proof of specimen or analyser identity. |
| Scores and prompts | A task's codified rule may differ from other accepted clinical definitions. An isolated prompt does not establish the full delivery instructions or coverage of alternative answers. |
| Fluid and medication summaries | As-recorded totals are not necessarily physiological totals. Compatible units and supported input contracts are prerequisites for interpreting combined rates or summaries. |
| Large records | Tool row limits and observation reduction can omit content. A time-window request is not a guarantee that every tied row is retrievable, and transport limits are not necessarily an episode-wide deadline. |
| Record loading | A loader is not an export-completeness or cryptographic-manifest validator. Cached views assume stable backing data; they are not immutable transactional snapshots. |
| FHIR and terminology | Every tested bundle and resource passed the `fhir.resources` R4B models (FHIR 4.3.0) at an earlier source revision. The model checks used R4B; selected scripted rules were derived from R4 4.0.1. Full R4 4.0.1 conformance was not established. The selected scripted checks recorded for seven R4 Vital Signs profiles were run by script, not by the HL7 validator. Laboratory arterial oxygen saturation (SaO2) observations carry the oxygen saturation code without the vital-signs category, so they do not meet that profile; pulse oximetry (SpO2) observations passed. The release's [FHIR validation record](FHIR_VALIDATION.md) gives the counts. Terminology and edition-specific codes are not validated. The reported checks do not establish the status mappings or synthetic identifiers for this release. |
| Calibration reports | A report's presence does not authenticate its inputs, validate every duplicate/hash relationship or demonstrate real-world calibration. |
| Chart and devices | Desktop and mobile behaviour, browser coverage, fonts, density, accessibility and performance are not established by the evidence summarised here. A source review or isolated screenshot is not all-browser acceptance. |
| Glasgow Coma Scale with a tube | For a patient with an endotracheal or tracheostomy tube, the patient chart's timeline shows the stored number, not the `T` text: the verbal row shows 1 and a total charted as `7T` shows 8. Read `value_text` for these rows, as the [dictionary](../DICTIONARY.md#reading-the-fields) says. Do not read the number as the level of consciousness. |

## Deliberate answer conventions

These are conventions chosen for the v1 key. An answer built on another reasonable convention can be scored wrong on the items named. Counts are from the development cohorts `data/dev` (30 stays) and `data/v0` (300 stays), as shipped.

- **No FiO2 estimate from low-flow oxygen.** On a nasal cannula or other low-flow device no FiO2 is estimated from the oxygen flow. For each gas or SpO2 reading, use the latest usable FiO2 charted at the reading's time or within the previous hour, inclusive. If none exists, use 0.21 only when the latest device at the reading's time is room air and no positive oxygen-flow reading in that same hour is later than the device row; otherwise the reading gives no ratio. The P/F and SOFA-2 questions say that FiO2 is not estimated, and the SOFA questions say so for the blood gas. An answer that estimates FiO2 as 0.21 + 0.04 x the latest positive flow since the cannula started is scored wrong on 34 of the 380 v0 items that use this FiO2 (P/F, SOFA, SOFA respiration and SOFA-2) and on 4 of the 42 `data/dev` items.
- **Predicted body weight is the metric form.** Male 50 + 0.91 x (height - 152.4 cm), female 45.5 + 0.91 x (height - 152.4 cm). The form in inches differs by less than 0.25 kg. Predicted body weight enters the key only as a weight alternative for urine output (KDIGO and the SOFA-2 kidney component); no question names it. No item in `data/dev` or `data/v0` depends on the form.
- **Lactate change uses the earlier of two equally near draws.** Of two draws equally near 6 h before the as-of time, the key uses the earlier. No item in `data/dev` or `data/v0` asks for a lactate change.

## Outstanding evidence

Release-result reproduction, complete terminology verification and independent clinical review are not established here. The as-of view's time cut and correction rules have been checked with deliberately broken versions, and the leakage tests caught each one. These tests run in the private development tree; the public export does not include them. This is not a full mutation analysis of every tool: per-tool masking was not mutated, the tools' second time cut has no test of its own, and a future fact restated in free text without a time would not be caught by the automated audit.

See the [datasheet](DATASHEET.md), [dictionary](../DICTIONARY.md), [installation guide](../INSTALL.md), [runner guide](../RUNNER.md) and [public overview](OVERVIEW.md).
