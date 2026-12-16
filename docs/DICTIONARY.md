# Dictionary (`visible/dictionary.json`)

Synthetic data. Clinically unreviewed.

`dictionary.json` gives a display name for every coded key in the visible tables, with units, groupings and a display order. A chart interface that reads only `visible/` needs nothing else to show "Arterial mean pressure, mmHg" where the table holds `map_art`, `mm[Hg]`.

This page covers names, units and vocabularies. It does not describe what the rows mean or how the tables join.

## Where it comes from

- Each cohort holds `<cohort>/visible/dictionary.json` beside the parquet tables. The generator writes it when it makes a cohort. The public release ships two practice cohorts, `data/dev` and `data/v0`, each with this file, and cannot make new ones.
- Each parquet table carries the label "Synthetic data. Clinically unreviewed." under the key `label` in its schema metadata. The data are those that pandas writes with no label.
- `synthicu dictionary --cohort <dir>` writes it into a cohort that already exists, without regenerating. `synthicu dictionary --out <file>` writes it to any path.
- The file is static. One version of the code writes the same bytes for every cohort and every seed, because the file is built from the item list and the table schema, never from patient data.
- Take the dictionary and the tables from the same `visible/` folder. A dictionary written by older code can lack a key that newer tables hold, and `dictionary_version` does not change when keys are added or removed.
- An interface reads `visible/` and nothing else. No other file in a cohort folder is safe to show.
- A cohort made before this file existed has none. It still loads. Add the file with the command above.

## Format

- JSON, UTF-8, keys sorted, two-space indentation, one trailing newline.
- Top level: `dictionary_version` (a string, now `"1"`), `label`, `description` and one object per vocabulary, called a section here. Every top-level value that is an object is a section. Every top-level string is information about the file. Ignore a top-level key you do not know.
- A section maps a key to an entry. Every entry has `name` (the text to show) and `display_order` (1, 2, 3 and so on). Sort by `display_order` for a sensible clinical order: the JSON keys themselves are in alphabetical order.
- Some entries have more fields. They are listed under Sections.
- A section lists the whole vocabulary, not what occurs in a cohort. Some keys are in no row of a given cohort. Build pickers, legends and filters from the keys in the data and take the names from the section.
- `dictionary_version` changes when a section or field is renamed, removed or changes meaning. Nothing else changes it. New fields and new sections do not.
- The content can change with no change of version: a key can be added or removed, a `name` or `description` reworded and a `display_order` moved. The names are due a clinician's review, so expect them to change.
- So match on keys, never on names. Do not keep a copy of a name or a `display_order`: read them from the file each time.
- If a key is not in its section, show the raw key.
- If one entry is not as this page describes, show the raw key for that entry and keep using the rest of the file. That covers a `name` that is missing, not a string, empty, on more than one line or longer than Text form allows. Do not refuse the whole file for one bad entry.
- If `dictionary_version` is not a version you know, do not use the file: show raw keys.

## Which column uses which section

The section `coded_columns` holds this table in machine-readable form. Its keys are `table.column`. `vocabulary` names the section that decodes the column.

| Column | Section | How to read the cell |
|---|---|---|
| `patients.sex` | `sexes` | |
| `patients.comorbidities` | `conditions` | `;`-separated keys; may be empty |
| `admissions.admit_source` | `admit_sources` | |
| `discharges.discharge_status` | `discharge_statuses` | |
| `chart_events.item_key` | `items` | |
| `chart_events.value_text` | per item | see Text values |
| `chart_events.unit` | `units` | |
| `chart_events.source` | `chart_sources` | |
| `lab_results.item_key` | `items` | |
| `lab_results.value_text` | per item | see Text values; free text when the item has no `value_text_vocabulary` |
| `lab_results.unit` | `units` | |
| `lab_results.abnormal_flag` | `abnormal_flags` | the empty string is a key |
| `orders.order_type` | `order_types` | |
| `orders.order_key` | `order_keys` | |
| `micro_results.specimen_type` | `specimens` | |
| `micro_results.stage` | `micro_stages` | |
| `micro_results.organism_key` | `organisms` | |
| `micro_results.susceptibilities` | `drugs` | `;`-separated pairs `drug:code`; the code is in `susceptibility_codes` |
| `imaging_reports.modality` | `imaging_modalities` | |
| `imaging_reports.coded_findings` | `imaging_findings` | `;`-separated keys |
| `medication_administrations.drug_key` | `drugs` | |
| `medication_administrations.route` | `routes` | |
| `medication_administrations.dose_unit` | `units` | |
| `medication_administrations.rate_unit` | `units` | |
| `fluid_io.direction` | `fluid_directions` | |
| `fluid_io.category` | `fluid_categories` | |
| `procedures.procedure_key` | `procedures` | |
| `procedures.laterality` | `lateralities` | |
| `conditions.condition_key` | `conditions` | |
| `conditions.clinical_status` | `condition_clinical_statuses` | |
| `conditions.verification` | `condition_verifications` | |
| `notes.note_type` | `note_types` | |
| `notes.author_role` | `author_roles` | |
| `prescriptions.drug_key` | `drugs` | |
| `prescriptions.additive_drug_key` | `drugs` | |
| `prescriptions.route` | `routes` | |
| `prescriptions.kind` | `prescription_kinds` | |
| `prescriptions.stop_reason` | `prescription_stop_reasons` | |
| `prescriptions.schedule` | `prescription_schedules` | |
| `prescriptions.protocol_key` | `prescription_protocols` | |
| `prescriptions.dose_unit` | `units` | |
| `prescriptions.rate_unit` | `units` | |
| `prescriptions.max_unit` | `units` | |
| `prescriptions.conc_unit` | `units` | |
| `prescriptions.additive_unit` | `units` | |
| `prescriptions.target_unit` | `units` | |
| `prescription_holds.reason` | `prescription_hold_reasons` | |
| `dose_omissions.omission_code` | `omission_codes` | |
| `allergies.allergy_key` | `allergy_keys` | |
| `allergies.reaction` | `allergy_reactions` | |
| `allergies.criticality` | `allergy_criticalities` | |
| `allergies.verification` | `allergy_verifications` | |
| `allergies.recorder_role` | `allergy_recorders` | |
| `usual_medicines.medicine_key` | `usual_medicine_keys` | |
| `usual_medicines.dose_unit` | `usual_medicine_units` | |
| `usual_medicines.route` | `usual_medicine_routes` | |
| `usual_medicines.frequency` | `usual_medicine_frequencies` | |
| `usual_medicines.indication` | `usual_medicine_indications` | |
| `usual_medicines.verification` | `allergy_verifications` | |
| `usual_medicines.recorder_role` | `allergy_recorders` | |
| `usual_medicines.icu_plan` | `usual_medicine_icu_plans` | |
| `status` in every table | `row_statuses` | |

Fields of a `coded_columns` entry: `vocabulary` (the section), `list_separator` (the cell holds several keys), `pair_separator` and `pair_vocabulary` (each list element is `key`, separator, `code`), `vocabulary_per_item` (see Text values).

`vocabulary_per_item` means the section depends on the row's item: it names the item field that holds the section, `value_text_vocabulary`. An item without that field has no coded text. In `lab_results.value_text`, text on such an item is free text, for example `<1` or a note that a sample could not be reported: show it as written and do not look it up. The entry in `coded_columns` carries no marker for this, so apply the rule from the item.

A null cell in a coded column has no key: show it as blank. `value_text` is null on a row that holds a number. There is one exception: the Glasgow Coma Scale rows of a patient with an endotracheal or a tracheostomy tube hold a number and a text (see Text values). A medicine row holds a dose or a rate: `dose_unit` is null when it has no `dose`, and `rate_unit` when it has no `rate`. `organism_key` and `susceptibilities` are null until that stage of the culture has reported, and `susceptibilities` stays null when nothing grew. The empty string is not null: it is a key in `units` and `abnormal_flags`, and an empty list in `comorbidities`.

Columns not listed hold ids, numbers, times or free text: `comment`, note and report `text`, `micro_results.value_text` (the Gram stain or culture wording) and prescription `preparation`, `target` and `indication`. `prescription_id`, `replaces_row_id` and `hold_id` are links, not vocabulary keys.

## Column labels and fixed units

The file names the tables, the coded columns and their keys. It does not label the other columns: those labels are the interface's job. The numeric columns have these units.

| Column | Unit |
|---|---|
| `patients.age_years` | years |
| `patients.height_cm` | cm |
| `patients.premorbid_creatinine_umol_l` | µmol/L; null when none is on record |
| `chart_events.value_num` | the row's `unit` |
| `lab_results.value_num` | the row's `unit` |
| `lab_results.ref_low`, `lab_results.ref_high` | the row's `unit`; either can be null |
| `medication_administrations.dose` | the row's `dose_unit` |
| `medication_administrations.rate` | the row's `rate_unit` |
| `medication_administrations.weight_used_kg` | kg: the weight a dose by weight was worked out from; null otherwise |
| `fluid_io.volume_ml` | mL, for the period from `period_start` to `event_time` |
| `prescriptions.dose` | the row's `dose_unit` |
| `prescriptions.interval_h` | hours |
| `prescriptions.max_per_24h` | the row's `max_unit`, in each 24 hours |
| `prescriptions.lockout_min` | minutes |
| `prescriptions.rate_min`, `prescriptions.rate_max` | the row's `rate_unit` |
| `prescriptions.weight_kg` | kg |
| `prescriptions.conc_value` | the row's `conc_unit` |
| `prescriptions.additive_dose` | the row's `additive_unit` |
| `prescriptions.target_low`, `prescriptions.target_high` | the row's `target_unit` |
| `usual_medicines.dose` | the row's `dose_unit`; null on a row of no regular medicines |

Times are UTC and carry no zone.

## Sections

| Section | Holds | Fields besides `name` and `display_order` |
|---|---|---|
| `tables` | the 18 visible tables | |
| `coded_columns` | which section decodes which column | see above |
| `items` | chart and laboratory items (`item_key`) | `unit`, `display_unit`, `table`, `category`, `decimals`, `value_text_vocabulary` |
| `item_categories` | groups of items, such as `vitals` and `chemistry` | `table` |
| `units` | units as charted, such as `mm[Hg]` (see Units) | `display` |
| `chart_sources` | who or what charted an observation | |
| `oxygen_devices` | values of the item `o2_device` | |
| `ventilation_modes` | values of the item `vent_mode` | |
| `cam_icu_results` | values of the item `cam_icu` | |
| `prone_positions` | values of the item `prone` (`on`, `off`) | |
| `gcs_verbal_text` | the text value `T` of `gcs_verbal` | `description` |
| `gcs_total_text` | text values of `gcs_total`, `2T` to `10T` | `description` |
| `gas_sample_types` | values of the item `gas_sample_type` | |
| `crrt_circuit_events` | values of the item `crrt_circuit`: `primed_heparin`, `primed_saline`, `clotted`, `changed_at_limit`, `returned` | |
| `restart_review_results` | values of the items `review_circulation`, `review_gut` and `review_inhaler`: the doctor's review that a held usual medicine can restart | |
| `line_check_results` | values of the item `cvc_waveform_check`: the inserting doctor's check of a transduced venous waveform on a new central line before its first noradrenaline | |
| `ng_film_reads` | values of the item `ng_film_read`: the doctor's read of a chest film that confirms a nasogastric tube's position | |
| `family_meeting_purposes` | values of the item `family_meeting`: what a meeting with the family was for | |
| `arrest_rhythms` | values of the item `arrest_rhythm`: the heart rhythm at the start of a cardiac arrest and at the last check | |
| `deterioration_review_decisions` | values of the item `deterioration_review`: the decision a doctor's review of a deterioration ends in | |
| `tracheostomy_weaning_steps` | values of the item `tracheostomy_weaning`: the steps toward taking a tracheostomy out, the cuff down, the cap trial and the sign-off | |
| `defibrillation_energies` | values of the item `defibrillation`: the energy of each shock in a cardiac arrest | |
| `ecmo_referrals` | values of the item `ecmo_referral`: a referral of severe hypoxaemia to an ECMO centre | |
| `ecmo_decisions` | values of the item `ecmo_decision`: the ECMO centre's answer and its reason | |
| `comfort_checks` | values of the item `comfort_check`: the nurse's symptom check at comfort care | |
| `end_of_life_events` | values of the item `end_of_life_event`: monitoring stopped at comfort care, and the doctor's confirmation of death | |
| `pleural_appearances` | values of `pleural_appearance` and `pleural_aspirate_appearance`: how pleural fluid from a tap looks | |
| `pcr_results` | values of the item `csf_viral_pcr`: the viral PCR of CSF from a lumbar puncture | |
| `blood_film_findings` | values of the item `blood_film`: whether a blood film shows fragmented red cells | |
| `haematology_reviews` | values of the item `haematology_review`: an urgent review or advice from haematology during the work-up of suspected DIC | |
| `ecg_rhythms` | values of the item `ecg_rhythm`: the rhythm on a 12-lead ECG as the doctor reads it; its comment gives the rate and the likely cause | |
| `air_leak_results` | values of the item `chest_drain_air_leak`: the nurse's check of a chest drain for bubbling | |
| `yes_no` | values of the item `chest_drain_swing`: whether the fluid in a chest drain's tube swings with breathing | |
| `abnormal_flags` | `H`, `L` and the empty string | `description` |
| `order_types` | `lab`, `gas`, `micro`, `imaging`, `ecg` | |
| `order_keys` | panels, single tests, cultures, imaging and `ecg_12_lead` | `order_type`, optional `items` |
| `drugs` | medicines and fluids (`drug_key`) | `usual_route`, `usual_unit` |
| `routes` | routes of administration | `abbreviation` |
| `fluid_directions` | `in`, `out` | |
| `fluid_categories` | fluid intake and output categories | `direction` |
| `procedures` | procedures and lines | |
| `lateralities` | `left`, `right` (null when a procedure has no side charted) | |
| `conditions` | diagnoses and comorbidities | |
| `condition_clinical_statuses` | `active`, `resolved` | |
| `condition_verifications` | `working`, `confirmed` | |
| `specimens` | culture specimen types | |
| `organisms` | organisms and `no_growth` | |
| `micro_stages` | stages of a culture report | |
| `susceptibility_codes` | `S`, `R` | |
| `imaging_modalities` | `cxr`, `ct_head`, `ct_chest`, `ct_abdomen_pelvis`, `pocus_heart` and `pocus_lung` | |
| `imaging_findings` | coded findings of a chest X-ray, CT, or bedside cardiac or lung POCUS | |
| `note_types` | types of note | |
| `author_roles` | `doctor`, `nurse`, `nurse_specialist`, `physiotherapist`, `dietitian`, `pharmacist`, `speech_therapist`, `occupational_therapist`, `outreach_nurse` | |
| `admit_sources` | where the patient was admitted from | |
| `discharge_statuses` | `alive`, `died` | |
| `row_statuses` | the `status` of any row | `invalid` |
| `sexes` | `male`, `female` | |
| `prescription_kinds` | kinds of prescription | |
| `prescription_stop_reasons` | why a prescription stopped | |
| `prescription_hold_reasons` | why givings are held | |
| `prescription_schedules` | when the due doses of a regular course fall | |
| `omission_codes` | why a due dose was not given | |
| `prescription_protocols` | named prescription protocols | |
| `allergy_keys` | drug allergy labels, and no known drug allergies | |
| `allergy_reactions` | the recorded reaction of a label | |
| `allergy_criticalities` | how severe the recorded reaction was | |
| `allergy_verifications` | `unconfirmed`, `confirmed` | |
| `allergy_recorders` | who recorded the row | |
| `usual_medicine_keys` | the usual medicines before admission, and no regular medicines | |
| `usual_medicine_units` | the unit of a usual medicine's dose | |
| `usual_medicine_routes` | the route of a usual medicine | |
| `usual_medicine_frequencies` | how often a usual medicine is taken | |
| `usual_medicine_indications` | what a usual medicine is for | |
| `usual_medicine_icu_plans` | the ICU team's decision about a usual medicine at the review: continued, withheld for the ICU stay, or held and restarted after recorded reviews | |

## Reading the fields

- **The row is authoritative.** Show the unit and route on the row. A drug's `usual_route` and `usual_unit` are defaults only: the same drug can be charted as a dose in one row and a rate in another.
- **Units.** `unit` is the unit as charted. It is UCUM except for some medicine and blood product units. `U`, `U/h`, `U/min` and `U/mL` on a medicine are units of that medicine (insulin, vasopressin), which UCUM writes another way; `U/L` on an enzyme result is UCUM. `unit` is a unit of blood product, or a unit of insulin in a usual medicine. `sachet`, `pair`, `puff` and `microgram` are the words charted for a dose, not UCUM codes. `display_unit` on an item, and `display` in `units`, is the form to show (`mmHg`, `µmol/L`, `units/h`). An empty display form means show no unit: scores, pH, ratios and FiO2 (a fraction, so 0.4 means 40%). The `name` of a unit is the unit in words, for a tooltip or a screen reader. `units` has an entry for the empty string, used by items that hold only text.
- **Decimals.** `decimals` is the number of decimal places an item is reported to. It is `null` for a text item. What it guarantees is under Decimals and reference limits.
- **Text values.** A row of `chart_events` or `lab_results` holds a number in `value_num` or text in `value_text`. One kind of row holds both: the Glasgow Coma Scale rows of a patient with an endotracheal or a tracheostomy tube (see the next point). When an item has `value_text_vocabulary`, that names the section holding its text values, as for `o2_device`, `vent_mode`, `cam_icu`, `prone`, `gas_sample_type` and the Glasgow Coma Scale text written for a patient with an endotracheal or a tracheostomy tube (`T` for the verbal score, `7T` for a total of eye plus motor). Text on an item without `value_text_vocabulary` is free text, for example a result reported as `<1`.
- **Glasgow Coma Scale with a tube.** The verbal response cannot be tested. The `gcs_verbal` row holds the number 1 and the text `T`. The `gcs_total` row holds a number and a text. The text is the sum of eye and motor with `T`, from `2T` to `10T`. The number is that sum plus 1, because it counts the verbal score as 1: a row with the text `7T` holds the number 8. For a tube-associated GCS, display `value_text`. The patient chart's timeline currently displays `value_num` when both are present. Do not read the number as the patient's level of consciousness: it is charted so that the total is always a number.
- **Orders.** `items` lists the laboratory item keys reported on a panel or gas order. A single test ordered on its own lists itself. Cultures, imaging and `ecg_12_lead` have no `items`. The row's `order_type` is authoritative.
- **Row statuses.** `invalid` is true for `entered_in_error` and `cancelled`: such a row is not a valid entry. `supersedes_row_id` on a row names the row it replaces.
- **Flags.** `abnormal_flags` has an entry for the empty string: not flagged. That covers a value within the row's reference range, a row with no range and a row with no numeric value, such as a result reported as text.
- **Comorbidities** use the keys in `conditions`.

## Decimals and reference limits

Guaranteed for version `"1"`:

- Every number in `value_num` of `chart_events` and `lab_results` has at most `decimals` decimal places for its item. It can have fewer: a weight of 80 kg on an item with one place.
- Every reference limit of a laboratory row (`ref_low`, `ref_high`) has at most `decimals` decimal places for its item.
- An item whose `decimals` is `null` holds text only. Its rows hold no number and no reference limit.

How to show them:

- Show a value to exactly `decimals` places, so 7.3 on an item with two places reads 7.30. Nothing is lost or invented: the stored number has no further places.
- Show a reference limit the same way, so 0.7 on an item with two places reads 0.70.
- Never round a value or a reference limit to fewer places than `decimals`. The flag on a row was set against the stored limits, so a rounded limit can disagree with the flag beside it.
- If a number does have more places than `decimals`, the dictionary and the tables are out of step (see Where it comes from). Show the stored number in full. Do not round it.
- `decimals` covers items only. It says nothing about `dose`, `rate`, `weight_used_kg`, `volume_ml` or the columns of `patients`.

## Text form

Guaranteed for version `"1"`, so a strict reader can set its limits once. The text fields are the ones to show to a person:

| Field | Where | Can be empty | Longest |
|---|---|---|---|
| `name` | every entry | no | 80 characters |
| `abbreviation` | entries of `routes` | no | 16 characters |
| `display` | entries of `units` | yes | 16 characters |
| `display_unit` | entries of `items` | yes | 16 characters |
| `description` | the top level and some entries | no | 400 characters |
| `label` | the top level | no | 80 characters |

- Each is one line: no line break of any kind.
- None holds a control character, a tab included.
- None starts or ends with a space.
- Length is counted in Unicode code points. The file is UTF-8 and the text can hold characters outside ASCII, such as µ, ° and ×.
- An empty `display` or `display_unit` means show no unit (see Units). No other text field is empty.
- The longest today, with the limit after it: `name` 62 of 80, `abbreviation` 11 of 16, `display` 9 of 16, `display_unit` 6 of 16, `description` 163 of 400 at the top level and 161 in an entry, `label` 38 of 80.
- Every other string in the file is one of three things, none of them text to show: a key or a reference to a key (`unit`, `table`, `category`, `vocabulary` and so on), a separator (`list_separator`, `pair_separator`: today `;` and `:`) or the version (`dictionary_version`). A key can be the empty string. Do not check a separator or the version as a key.

A reader that meets a text field outside it treats that one entry as bad: see Format.

## What is not in the file

- No value limits and no reference ranges. A laboratory row carries its own reference range (`ref_low`, `ref_high`) and flag.
- No drug classes and no grouping of items by organ system. Neither is decided yet.
- No terminology codes (LOINC, RxNorm, ICD-10-CM). Those are in the FHIR export.
- Nothing about how a stay was generated.

## Prescription vocabularies

The tables include `prescriptions`, `prescription_holds` and `dose_omissions`. Prescription drug and additive keys use `drugs`; routes use `routes`. Dose, rate, maximum, concentration and additive units use `units`. Concentration units include `ug/mL`, `mg/mL` and `U/mL`.

The fixed lists are `prescription_kinds` (`regular`, `prn`, `once`, `infusion`, `protocol`, `pca`), `prescription_stop_reasons` (`course_complete`, `changed`, `not_needed`, `infusion_off`, `no_longer_ventilated`, `end_of_life`, `transferred`, `died`, `given`, `comfort_care`, `suspected_hit`), `prescription_hold_reasons` (`platelets_low`, `inr_high`, `epidural_removal`, `allergy`, `anastomotic_leak`), `prescription_schedules` (`round`, `own_clock`) and `omission_codes` (`away`, `withheld_prescriber`, `withheld_nurse`, `unavailable`, `refused`, `asleep`, `route_unavailable`, `nil_by_mouth`, `enteral_not_tolerated`, `other`, `given_as_once`, `self_administered`, `on_pass`). `medication_administrations.due_time` is a time, not a key: the due dose that a regular giving gives. `prescription_protocols` names `vriii_unit`, the existing unit variable-rate insulin rule, `spo2_target`, the oxygen prescription (route `inhaled`; `target_low` and `target_high` are numbers in `target_unit` when a target is prescribed; comfort-care orders have no target), and `crrt`, continuous renal replacement (CVVHDF). Every corresponding column is listed in `coded_columns` and checked for coverage before export.

## Names

Names of items, medicines, procedures, conditions, specimens and organisms come from the project's item list. Order panel names come from the project's export code list. Oxygen devices and note types also had existing display names. The other names (routes, fluid categories, ventilation modes, imaging findings, statuses and so on) were written for this file in plain UK clinical usage. No clinician has reviewed them.
