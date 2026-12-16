"""Dictionary export: display names, units and groupings for every coded key in the visible tables.

`synthicu generate` writes it to <cohort>/visible/dictionary.json and `synthicu dictionary` writes
it without regenerating. A chart interface that may read only the visible export uses it to show
"Arterial mean pressure, mmHg" where the table holds "map_art, mm[Hg]". docs/DICTIONARY.md
describes the file.

The dictionary is static. It is built from the shared contracts (items.py, schema.py,
export/codes.py) and the names in this file, never from cohort data, so it is the same for every
cohort. This module is the single place that builds it. Each choice is stated where it is made in
this file.

Left out on purpose: ItemDef.low and high (plausibility bounds), reference ranges
(each result row carries its own), drug classes, terminology codes (they stay in the FHIR export)
and anything about how a stay was generated.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from synthicu import LABEL, schema
from synthicu.export.codes import ORDER_PANEL_NAMES
from synthicu.items import (CONDITIONS, DRUGS, FLUID_CATEGORIES, IMAGING_FINDINGS, ITEMS, O2_DEVICES, ORGANISMS, POCUS_MODALITIES,
                            PROCEDURES, SPECIMENS)

DICTIONARY_VERSION = "1"
FILE_NAME = "dictionary.json"
DESCRIPTION = ("Display names, units and groupings for the coded keys in the visible tables. "
               "Static: the same for every cohort. The row stays authoritative for its unit and route.")

# ----------------------------------------------------------------------------- names
# Source had display names only for items, drugs, procedures, conditions, specimens, organisms,
# order panels, oxygen devices and note types. Every other name below was written for this file:
# short plain clinical names, UK usage, clinically unreviewed.

TABLE_NAMES = {
    "patients": "Patient details",
    "admissions": "Admission",
    "discharges": "Discharge",
    "chart_events": "Observations and charting",
    "lab_results": "Laboratory and blood gas results",
    "orders": "Orders",
    "micro_results": "Microbiology results",
    "imaging_reports": "Imaging reports",
    "medication_administrations": "Medicines given",
    "fluid_io": "Fluid intake and output",
    "procedures": "Procedures",
    "conditions": "Conditions",
    "notes": "Notes",
    "prescriptions": "Prescriptions",
    "prescription_holds": "Prescription holds",
    "dose_omissions": "Dose omissions",
    "allergies": "Allergies",
    "usual_medicines": "Usual medicines before admission",
}

ITEM_CATEGORY_NAMES = {
    "vitals": "Vital signs",
    "neuro": "Neurological observations",
    "anthropometry": "Weight",
    "respiratory": "Respiratory support",
    "pain": "Pain assessment",  # pain relief after elective surgery
    "gas": "Blood gases",
    "chemistry": "Biochemistry",
    "haematology": "Haematology",
    "coagulation": "Coagulation",
    "poc": "Point-of-care tests",
    "renal": "Renal replacement",  # the CRRT circuit events
    "citrate_checks": "Ionised calcium checks of regional citrate",  # the calcium checks of a citrate circuit
    "review": "Restart reviews of usual medicines",  # the reviews a restart of a usual medicine follows
    "gastrointestinal": "Nasogastric tube checks",  # the position checks of a nasogastric tube
    "events": "Family meetings, resuscitation, ECMO referral and comfort care",  # the doctor's events
    "pleural_fluid": "Pleural fluid",
    "csf": "Cerebrospinal fluid",
    "chest_drain": "Chest drain and pleural tap observations",
    "lumbar_puncture": "Lumbar puncture",
}

# Unit as charted -> (name in words, display form). The keys are UCUM, except U, U/h and U/min on
# drugs (units of insulin or vasopressin; UCUM's U is the enzyme unit, right for U/L) and unit (a
# unit of blood product). The display forms equal the viewer's unit map (viewer/app.js) for every
# shared unit.
# Escapes: µ micro sign, ° degree sign, × multiplication sign, ⁹ superscript
# nine, ₂ subscript two.
UNITS: dict[str, tuple[str, str]] = {
    "": ("no unit", ""),
    "/min": ("per minute", "/min"),
    "mm[Hg]": ("millimetres of mercury", "mmHg"),
    "%": ("per cent", "%"),
    "Cel": ("degrees Celsius", "°C"),
    "{score}": ("score", ""),
    "kg": ("kilograms", "kg"),
    "L/min": ("litres per minute", "L/min"),
    "1": ("fraction", ""),
    "cm[H2O]": ("centimetres of water", "cmH₂O"),
    "mL": ("millilitres", "mL"),
    "[pH]": ("pH", ""),
    "kPa": ("kilopascals", "kPa"),
    "mmol/L": ("millimoles per litre", "mmol/L"),
    "g/L": ("grams per litre", "g/L"),
    "umol/L": ("micromoles per litre", "µmol/L"),
    "U/L": ("units per litre", "U/L"),
    "mg/L": ("milligrams per litre", "mg/L"),
    "10*9/L": ("ten to the power nine per litre", "×10⁹/L"),
    "10*6/L": ("ten to the power six per litre (cells per microlitre)", "×10⁶/L"),  # fluid cell counts
    "{INR}": ("international normalised ratio", ""),
    "{ratio}": ("ratio", ""),
    "ug/kg/min": ("micrograms per kilogram per minute", "µg/kg/min"),
    "ug/kg/h": ("micrograms per kilogram per hour", "µg/kg/h"),
    "mg/kg/h": ("milligrams per kilogram per hour", "mg/kg/h"),
    "mg/h": ("milligrams per hour", "mg/h"),
    "U/min": ("units per minute", "units/min"),
    "U/h": ("units per hour", "units/h"),
    "U": ("units", "units"),
    "mL/h": ("millilitres per hour", "mL/h"),
    "mmol": ("millimoles", "mmol"),
    "g": ("grams", "g"),
    "mg": ("milligrams", "mg"),
    "ug": ("micrograms", "ug"),  # fentanyl IV
    "ug/h": ("micrograms per hour", "ug/h"),  # the fentanyl infusion of comfort care
    "unit": ("unit of blood product", "unit"),
    "sachet": ("sachet", "sachet"),  # macrogol (Laxido), one sachet a dose
    "pair": ("pair", "pair"),  # Pabrinex, one pair of ampoules (I and II) a dose
    "ug/mL": ("micrograms per millilitre", "ug/mL"),
    "mg/mL": ("milligrams per millilitre", "mg/mL"),
    "U/mL": ("units per millilitre", "U/mL"),
    "mL/kg/h": ("millilitres per kilogram per hour", "mL/kg/h"),  # the CRRT dose
    "ng/kg/min": ("nanograms per kilogram per minute", "ng/kg/min"),  # epoprostenol
}

# chart_events.source
CHART_SOURCES = {"monitor": "Monitor", "nurse": "Nurse", "device": "Device", "doctor": "Doctor"}

# Oxygen devices and note types. The viewer reads these two from here.
DEVICE_NAMES = {
    "room_air": "Room air",
    "nasal_cannula": "Nasal cannula",
    "face_mask": "Face mask",
    "venturi": "Venturi mask",
    "hfnc": "High-flow nasal oxygen",
    "cpap": "CPAP",
    "niv": "Non-invasive ventilation",
    "invasive_ventilation": "Invasive ventilation",
    "tracheostomy_mask": "Tracheostomy mask",  # oxygen over a tracheostomy tube, off the ventilator
}
NOTE_TYPES = {
    "admission": "Admission note",
    "ward_round": "Ward round note",
    "nursing_shift": "Nursing shift note",
    "procedure": "Procedure note",
    "discharge": "Discharge summary",
    # the note types of v1
    "progress": "Progress note",
    "operation_note": "Operation note",
    "surgical_round": "Surgical ward round note",
    "pain_team": "Acute pain team review",
    "palliative_care": "Palliative care team review",
    "physiotherapy": "Physiotherapy note",
    "dietetics": "Dietetic review",
    "pharmacy": "Pharmacy note",
    "microbiology": "Microbiology advice",
    "speech_therapy": "Speech and language therapy note",
    "occupational_therapy": "Occupational therapy note",
    "family_meeting": "Family meeting note",
    "escalation": "Escalation and resuscitation decision",
    "end_of_life": "End-of-life care note",
    "verification_of_death": "Verification of death",
    "cardiac_arrest": "Cardiac arrest note",
}

# Coded text values (value_text) of chart and laboratory items: item key -> section name.
VALUE_TEXT_VOCABULARY = {
    "o2_device": "oxygen_devices",
    "vent_mode": "ventilation_modes",
    "cam_icu": "cam_icu_results",
    "prone": "prone_positions",
    "gcs_verbal": "gcs_verbal_text",
    "gcs_total": "gcs_total_text",
    "gas_sample_type": "gas_sample_types",
    "crrt_circuit": "crrt_circuit_events",
    "review_circulation": "restart_review_results",
    "review_gut": "restart_review_results",
    "review_inhaler": "restart_review_results",
    "cvc_waveform_check": "line_check_results",
    "family_meeting": "family_meeting_purposes",
    "arrest_rhythm": "arrest_rhythms",
    "defibrillation": "defibrillation_energies",
    "ecmo_referral": "ecmo_referrals",
    "ecmo_decision": "ecmo_decisions",
    "comfort_check": "comfort_checks",
    "end_of_life_event": "end_of_life_events",
    "ng_film_read": "ng_film_reads",
    "deterioration_review": "deterioration_review_decisions",
    "tracheostomy_weaning": "tracheostomy_weaning_steps",
    "pleural_appearance": "pleural_appearances",
    "pleural_aspirate_appearance": "pleural_appearances",
    "csf_viral_pcr": "pcr_results",
    "blood_film": "blood_film_findings",
    "haematology_review": "haematology_reviews",
    "ecg_rhythm": "ecg_rhythms",
    "chest_drain_air_leak": "air_leak_results",
    "chest_drain_swing": "yes_no",
}
VENTILATION_MODES = {"volume_assist_control": "Volume assist-control", "pressure_support": "Pressure support"}
CAM_ICU_RESULTS = {"positive": "Positive", "negative": "Negative", "unable_to_assess": "Unable to assess"}
PRONE_POSITIONS = {"on": "Prone", "off": "Not prone"}
RESTART_REVIEW_RESULTS = {"ready": "Ready", "not_ready": "Not ready"}  # a review a restart follows
FAMILY_MEETING_PURPOSES = {"talks_begin": "End-of-life or limitation talks begin", "escalation_decision": "DNACPR or treatment limit agreed",
                           "withdrawal_agreed": "Withdrawal of treatment agreed", "tracheostomy": "Tracheostomy discussed",
                           "update": "Family update"}  # plain labels, no raw keys on screen
ARREST_RHYTHMS = {"pea": "Pulseless electrical activity", "asystole": "Asystole", "vf": "Ventricular fibrillation",
                  "pulseless_vt": "Pulseless ventricular tachycardia"}
DEFIBRILLATION_ENERGIES = {"150_j": "Shock, 150 J", "200_j": "Shock, 200 J"}  # biphasic
DETERIORATION_REVIEW_DECISIONS = {"gas": "Blood gas taken and treatment continued", "watch": "Treatment continued, reviewed again",
                                  "dnacpr_and_ceiling": "DNACPR and a ceiling of treatment written"}
TRACHEOSTOMY_WEANING_STEPS = {"cuff_deflated": "Cuff deflated", "cap_trial": "Speaking valve or cap trial",
                              "decannulation_agreed": "Decannulation agreed by therapy and medical team"}
COMFORT_CHECKS = {"settled": "Settled", "breathless": "Distressed: breathless", "agitated": "Distressed: agitated",
                  "secretions": "Noisy breathing: secretions"}  # secretions: the antisecretory drug at end of life
END_OF_LIFE_EVENTS = {"monitor_off": "Monitoring stopped", "death_verified": "Death verified"}
ECMO_REFERRALS = {"referred": "Referred to the ECMO centre"}
ECMO_DECISIONS = {"declined_shock": "Declined: shock too severe", "declined_multi_organ_failure": "Declined: multi-organ failure",
                  "declined_ventilated_too_long": "Declined: ventilated too long",
                  "declined_irreversible_lung_disease": "Declined: lung disease not reversible"}
LINE_CHECK_RESULTS = {"venous": "Venous waveform"}  # a transduced check of a new central line
NG_FILM_READS = {"in_stomach": "In the stomach: the tube can be used"}  # the doctor's read of the film
PLEURAL_APPEARANCES = {"clear_straw": "Clear, straw coloured", "cloudy_straw": "Cloudy, straw coloured", "turbid": "Turbid",
                       "pus": "Pus"}
PCR_RESULTS = {"not_detected": "Not detected"}
BLOOD_FILM_FINDINGS = {"fragmented_red_cells": "Fragmented red cells (schistocytes) seen",
                       "no_fragmented_red_cells": "No fragmented red cells seen"}  # the work-up of suspected DIC
HAEMATOLOGY_REVIEWS = {"urgent_review": "Urgent haematology review", "advice": "Haematology advice"}
ECG_RHYTHMS = {"sinus_tachycardia": "Sinus tachycardia"}
AIR_LEAK_RESULTS = {"not_bubbling": "Not bubbling (no air leak)", "bubbling": "Bubbling (air leak)"}
YES_NO = {"yes": "Yes", "no": "No"}
LATERALITIES = {"left": "Left", "right": "Right"}  # procedures.laterality
GAS_SAMPLE_TYPES = {"arterial": "Arterial", "venous": "Venous"}
# CRRT circuit events: priming and circuit end.
CRRT_CIRCUIT_EVENTS = {
    "primed_heparin": "New circuit, primed with heparin 5,000 units",
    "primed_saline": "New circuit, primed with saline only (suspected HIT)",
    "clotted": "Circuit clotted", "changed_at_limit": "Circuit changed at its 72-hour limit",
    "returned": "Blood returned, CRRT stopped",
}
# A tracheostomy tube gives the same text.
GCS_TUBE = "Verbal response not testable with an endotracheal or a tracheostomy tube in place."
# Such a row also holds a number in value_num.
GCS_TUBE_VERBAL_NUMBER = "The number of the row is 1."
GCS_TUBE_TOTAL_NUMBER = "The number of the row counts the verbal score as 1."
GCS_EYE_MOTOR_TOTALS = range(2, 11)  # eye 1 to 4 plus motor 1 to 6, charted as "<sum>T"

ABNORMAL_FLAGS = {
    "H": ("High", "Above the reference range on the row."),
    "L": ("Low", "Below the reference range on the row."),
    "": ("Not flagged", "Within the reference range on the row, or the row has no range or no numeric value."),
}

ORDER_TYPES = {"lab": "Laboratory", "gas": "Blood gas", "micro": "Microbiology", "imaging": "Imaging", "ecg": "ECG"}  # ecg: the 12-lead ECG
ECG_ORDER_KEYS = ("ecg_12_lead",)

# Laboratory panels: order key to the items reported on it.
PANEL_ITEMS: dict[str, tuple[str, ...]] = {
    "u_and_e": ("na", "k", "cl", "urea", "creatinine"),
    "lft": ("bilirubin", "alt", "alp", "albumin"),
    "bone": ("adj_calcium", "phosphate"),
    "magnesium": ("mg",),
    "glucose_lab": ("glucose",),
    "crp": ("crp",),
    "fbc": ("hb", "wbc", "neutrophils", "platelets"),
    "coag": ("inr", "aptt_ratio", "fibrinogen"),
    "ionised_calcium": ("gas_ica",),  # the calcium checks of a citrate circuit
    "postfilter_calcium": ("crrt_postfilter_ica",),
    "total_calcium": ("ca_total",),
    "vancomycin": ("vancomycin_level",),
    "triglycerides": ("triglycerides",),  # on long propofol
    # pleural fluid and CSF: one order for each analyser
    "pleural_fluid_ph": ("pleural_ph",),
    "pleural_fluid_chemistry": ("pleural_protein", "pleural_ldh", "pleural_glucose"),
    "pleural_fluid_cells": ("pleural_appearance", "pleural_wcc", "pleural_neutrophil_pct"),
    "serum_ldh_protein": ("ldh", "total_protein"),
    "csf_cells": ("csf_wcc", "csf_rbc"),
    "csf_chemistry": ("csf_protein", "csf_glucose"),
    "csf_viral_pcr": ("csf_viral_pcr",),
    "blood_film": ("blood_film",),  # the work-up of suspected DIC
    "haemolysis_screen": ("ldh", "haptoglobin", "reticulocytes"),
}
GAS_ORDER_KEYS = ("blood_gas", "blood_gas_arterial", "blood_gas_venous")
IMAGING_MODALITIES = {k: ORDER_PANEL_NAMES[k] for k in ("cxr", "ct_head", "ct_chest", "ct_abdomen_pelvis")}
# The bedside scans of the ICU team. No order: the team scans at the bedside, and the report is its own.
IMAGING_MODALITIES.update(POCUS_MODALITIES)

# medication_administrations.route -> (name, abbreviation)
ROUTES = {
    "iv": ("Intravenous", "IV"),
    "iv_infusion": ("Intravenous infusion", "IV infusion"),
    "iv_additive": ("Added to an intravenous fluid bag", "IV additive"),
    "sc": ("Subcutaneous", "SC"),
    "ng": ("Nasogastric", "NG"),
    # pain relief after elective surgery
    "oral": ("Oral", "PO"),
    "pca": ("Intravenous, patient-controlled", "PCA"),
    "epidural": ("Epidural infusion", "Epidural"),
    "extracorporeal": ("Into the CRRT circuit", "CRRT"),  # the CRRT circuit
    # the first treatment of a raised potassium: salbutamol by nebuliser
    "nebulised": ("Nebulised", "Neb"),
    # the oxygen prescription
    "inhaled": ("Inhaled", "Inh"),
}

# Procedures in clinical order: lines and catheters, the airway, positioning, renal replacement,
# transfers. items.PROCEDURES is append-only, so its own order would put a line added later after
# "Transfer for CT scan". A key listed here that items.py does not hold is skipped. A key that is
# not listed here follows the listed ones, in source order.
PROCEDURE_ORDER = ("arterial_line", "central_line", "peripheral_cannula", "dialysis_catheter", "urinary_catheter", "epidural_catheter", "surgical_drain", "ng_tube",
                   "chest_drain", "intubation", "extubation", "tracheostomy", "decannulation", "pleural_tap", "lumbar_puncture",
                   "pocus_heart", "pocus_lung", "prone_session", "crrt", "transfer_ct", "cpr")  # the chest drain with the devices, then the bedside procedures

FLUID_DIRECTIONS = {"in": "Intake", "out": "Output"}
FLUID_CATEGORY_NAMES = {
    "crystalloid": "Crystalloid",
    "colloid": "Colloid",
    "blood": "Blood products",
    "feed": "Enteral feed",
    "drug_carrier": "Drug infusions and carrier fluid",
    "glucose": "Glucose infusion",
    "oral": "Oral fluids",
    "urine": "Urine",
    "drain": "Drain",
    "ng": "Nasogastric losses",
    "rrt_net": "Net fluid removal by renal replacement therapy",
    "chest_drain": "Chest drain",
    "pleural_aspirate": "Pleural aspirate (therapeutic tap)",
}

CONDITION_CLINICAL_STATUSES = {"active": "Active", "resolved": "Resolved"}
# Drug allergy labels.
ALLERGY_KEYS = {"penicillin": "Penicillin", "sulfonamide": "Sulfonamide (co-trimoxazole or trimethoprim)",
                "no_known_drug_allergies": "No known drug allergies"}
ALLERGY_REACTIONS = {"rash_not_immediate": "Rash, not immediate"}
ALLERGY_CRITICALITIES = {"non_severe": "Non-severe reaction"}
ALLERGY_VERIFICATIONS = {"unconfirmed": "Unconfirmed (recorded at clerking)", "confirmed": "Confirmed by the pharmacist"}
ALLERGY_RECORDERS = {"doctor": "Doctor (clerking)", "pharmacist": "Pharmacist"}
# Usual medicines before the admission.
USUAL_MEDICINE_KEYS = {
    "amlodipine": "Amlodipine",
    "ramipril": "Ramipril",
    "lisinopril": "Lisinopril",
    "losartan": "Losartan",
    "indapamide": "Indapamide",
    "bendroflumethiazide": "Bendroflumethiazide",
    "doxazosin": "Doxazosin",
    "bisoprolol": "Bisoprolol",
    "furosemide_oral": "Furosemide",
    "spironolactone": "Spironolactone",
    "sacubitril_valsartan": "Sacubitril with valsartan",
    "dapagliflozin": "Dapagliflozin",
    "metformin": "Metformin",
    "gliclazide": "Gliclazide",
    "sitagliptin": "Sitagliptin",
    "empagliflozin": "Empagliflozin",
    "insulin_glargine": "Insulin glargine (dose in units)",
    "insulin_degludec": "Insulin degludec (dose in units)",
    "insulin_aspart": "Insulin aspart (dose in units)",
    "atorvastatin": "Atorvastatin",
    "tiotropium": "Tiotropium",
    "beclometasone_formoterol": "Beclometasone with formoterol inhaler",
    "salbutamol": "Salbutamol inhaler",
    "carbocisteine": "Carbocisteine",
    "prednisolone": "Prednisolone",
    "methotrexate": "Methotrexate",
    "folic_acid": "Folic acid",
    "azathioprine": "Azathioprine",
    "adalimumab": "Adalimumab",
    "alfacalcidol": "Alfacalcidol",
    "sevelamer": "Sevelamer",
    "omeprazole": "Omeprazole",
    "no_regular_medicines": "No regular medicines",
}
USUAL_MEDICINE_UNITS = {"mg": "mg", "microgram": "microgram", "unit": "unit", "puff": "puff"}
USUAL_MEDICINE_ROUTES = {"oral": "By mouth", "inhaled": "Inhaled", "subcutaneous": "Subcutaneous"}
USUAL_MEDICINE_FREQUENCIES = {"once_daily": "Once daily", "twice_daily": "Twice daily", "three_times_daily": "Three times daily",
                              "once_weekly": "Once weekly", "every_2_weeks": "Every 2 weeks", "at_night": "At night",
                              "with_meals": "With meals", "as_needed": "As needed"}
USUAL_MEDICINE_INDICATIONS = {"hypertension": "Hypertension", "t1dm": "Type 1 diabetes", "t2dm": "Type 2 diabetes",
                              "ckd": "Chronic kidney disease", "copd": "COPD", "heart_failure": "Heart failure",
                              "immunosuppression": "Immunosuppression", "prednisolone": "Stomach protection with prednisolone",
                              "other": "Other"}
USUAL_MEDICINE_ICU_PLANS = {"continued": "Continued in the ICU", "withheld_icu_stay": "Withheld for the ICU stay",
                            "restart_on_review": "Held; restarted after recorded reviews"}  # the reviews a restart follows
CONDITION_VERIFICATIONS = {"working": "Working diagnosis", "confirmed": "Confirmed"}

# The stage names and the susceptibility wording follow the viewer page (viewer/app.js).
MICRO_STAGES = {"gram": "Gram stain", "identification": "Identification", "susceptibility": "Susceptibilities",
                "final": "Final report"}
SUSCEPTIBILITY_CODES = {"S": "Sensitive", "R": "Resistant"}

IMAGING_FINDING_NAMES = {
    "clear": "Clear lung fields",
    "bilateral_opacities": "Bilateral opacities",
    "unilateral_opacity": "Unilateral opacity",
    "effusion": "Pleural effusion",
    "atelectasis": "Atelectasis",
    "line_tip_svc": "Central venous catheter tip in the superior vena cava",
    "dialysis_line_tip": "Dialysis catheter tip in the superior vena cava",  # a dialysis catheter in the neck
    "ett_position_ok": "Endotracheal tube in a satisfactory position",
    "ng_position_ok": "Nasogastric tube in a satisfactory position",
    "tracheostomy_tube_ok": "Tracheostomy tube in a satisfactory position",
    # CT reports
    "no_acute_intracranial_abnormality": "No acute intracranial abnormality",
    "no_pulmonary_embolus": "No pulmonary embolus",
    "no_acute_abdominal_abnormality": "No acute abdominal abnormality",
    "free_fluid": "Free intra-abdominal fluid",
    "intra_abdominal_collection": "Intra-abdominal collection",
    "mediastinal_collection": "Mediastinal collection",
    "perinephric_stranding": "Perinephric fat stranding",
    # bedside point-of-care ultrasound by the ICU team
    "lv_normal": "Left ventricle: normal size and systolic function",
    "lv_impaired_mild": "Left ventricle: mildly impaired systolic function",
    "lv_impaired_moderate": "Left ventricle: moderately impaired systolic function",
    "lv_impaired_severe": "Left ventricle: severely impaired systolic function",
    "lv_not_seen": "Left ventricle: not seen well",
    "rv_normal": "Right ventricle: not dilated",
    "rv_dilated": "Right ventricle: dilated",
    "pericardial_effusion_small": "Small pericardial effusion",
    "ivc_small_collapsing": "Inferior vena cava: small and collapsing",
    "ivc_full": "Inferior vena cava: full, little variation",
    "ivc_indeterminate": "Inferior vena cava: indeterminate",
    "lung_sliding_present": "Lung sliding present",
    "lung_sliding_absent": "Lung sliding absent",
    "b_lines_bilateral": "B-lines in both lungs",
    "b_lines_focal": "Focal B-lines",
    "consolidation": "Consolidation",
    "effusion_small": "Pleural effusion: small",
    "effusion_moderate": "Pleural effusion: moderate",
    "effusion_large": "Pleural effusion: large",
    "pneumothorax": "Pneumothorax",
    "chest_drain_in_situ": "Chest drain in place",
}

AUTHOR_ROLES = {"doctor": "Doctor", "nurse": "Nurse",
                # the other professions who write in the record
                "nurse_specialist": "Nurse specialist", "physiotherapist": "Physiotherapist", "dietitian": "Dietitian",
                "pharmacist": "Pharmacist", "speech_therapist": "Speech and language therapist",
                "occupational_therapist": "Occupational therapist", "outreach_nurse": "Outreach nurse"}
ADMIT_SOURCES = {"ED": "Emergency department", "ward": "Ward", "theatre": "Theatre"}
DISCHARGE_STATUSES = {"alive": "Alive", "died": "Died"}
ROW_STATUS_NAMES = {
    "preliminary": "Preliminary",
    "final": "Final",
    "amended": "Amended",
    "corrected": "Corrected",
    "entered_in_error": "Entered in error",
    "cancelled": "Cancelled",
}
SEXES = {"male": "Male", "female": "Female"}
PRESCRIPTION_KINDS = {"regular": "Regular", "prn": "As needed", "once": "Once", "infusion": "Infusion",
                      "protocol": "By protocol", "pca": "Patient-controlled analgesia"}
PRESCRIPTION_STOP_REASONS = {"course_complete": "Course complete", "changed": "Changed", "not_needed": "Not needed",
                             "infusion_off": "Infusion off", "no_longer_ventilated": "No longer ventilated",
                             "end_of_life": "End of life", "transferred": "Transferred", "died": "Died",
                             "given": "Given", "comfort_care": "Comfort care",
                             "suspected_hit": "Suspected heparin-induced thrombocytopenia"}
PRESCRIPTION_HOLD_REASONS = {"platelets_low": "Low platelets", "inr_high": "Raised INR",
                             "epidural_removal": "Around the removal of an epidural catheter",
                             "allergy": "A drug allergy label on the chart",
                             "anastomotic_leak": "An anastomotic leak on the chart"}
PRESCRIPTION_SCHEDULES = {"round": "On the drug round", "own_clock": "On the course's own clock"}
PRESCRIPTION_PROTOCOLS = {"vriii_unit": "Unit variable-rate insulin rule", "spo2_target": "Oxygen to an SpO2 target range",
                          "crrt": "Continuous renal replacement (CVVHDF)"}
OMISSION_CODES = {
    "away": "Patient away from the unit", "withheld_prescriber": "Withheld on the prescriber's instruction",
    "withheld_nurse": "Withheld by the nurse on clinical grounds", "unavailable": "Medicine not available",
    "refused": "Patient refused", "asleep": "Patient asleep", "route_unavailable": "Route not available",
    "nil_by_mouth": "Nil by mouth", "enteral_not_tolerated": "Enteral route not tolerated", "other": "Other reason",
    "given_as_once": "Already given as a once-only or as-needed dose", "self_administered": "Self-administered",
    "on_pass": "Patient on leave from the unit",
}

# Coded columns: (table, column, column name, how to decode it). `vocabulary` names the section
# that holds the keys; list_separator marks a cell that holds several keys.
_CODED_COLUMNS: tuple[tuple[str, str, str, dict], ...] = (
    ("patients", "sex", "Sex", {"vocabulary": "sexes"}),
    ("patients", "comorbidities", "Comorbidities", {"vocabulary": "conditions", "list_separator": ";"}),
    ("admissions", "admit_source", "Admitted from", {"vocabulary": "admit_sources"}),
    ("discharges", "discharge_status", "Status at discharge", {"vocabulary": "discharge_statuses"}),
    ("chart_events", "item_key", "Item", {"vocabulary": "items"}),
    ("chart_events", "value_text", "Text value", {"vocabulary_per_item": "value_text_vocabulary"}),
    ("chart_events", "unit", "Unit", {"vocabulary": "units"}),
    ("chart_events", "source", "Charted by", {"vocabulary": "chart_sources"}),
    ("lab_results", "item_key", "Item", {"vocabulary": "items"}),
    ("lab_results", "value_text", "Text value", {"vocabulary_per_item": "value_text_vocabulary"}),
    ("lab_results", "unit", "Unit", {"vocabulary": "units"}),
    ("lab_results", "abnormal_flag", "Flag", {"vocabulary": "abnormal_flags"}),
    ("orders", "order_type", "Order type", {"vocabulary": "order_types"}),
    ("orders", "order_key", "Order", {"vocabulary": "order_keys"}),
    ("micro_results", "specimen_type", "Specimen", {"vocabulary": "specimens"}),
    ("micro_results", "stage", "Stage", {"vocabulary": "micro_stages"}),
    ("micro_results", "organism_key", "Organism", {"vocabulary": "organisms"}),
    ("micro_results", "susceptibilities", "Susceptibilities",
     {"vocabulary": "drugs", "list_separator": ";", "pair_separator": ":", "pair_vocabulary": "susceptibility_codes"}),
    ("imaging_reports", "modality", "Modality", {"vocabulary": "imaging_modalities"}),
    ("imaging_reports", "coded_findings", "Coded findings", {"vocabulary": "imaging_findings", "list_separator": ";"}),
    ("medication_administrations", "drug_key", "Medicine", {"vocabulary": "drugs"}),
    ("medication_administrations", "route", "Route", {"vocabulary": "routes"}),
    ("medication_administrations", "dose_unit", "Dose unit", {"vocabulary": "units"}),
    ("medication_administrations", "rate_unit", "Rate unit", {"vocabulary": "units"}),
    ("fluid_io", "direction", "Direction", {"vocabulary": "fluid_directions"}),
    ("fluid_io", "category", "Category", {"vocabulary": "fluid_categories"}),
    ("procedures", "procedure_key", "Procedure", {"vocabulary": "procedures"}),
    ("procedures", "laterality", "Side", {"vocabulary": "lateralities"}),
    ("conditions", "condition_key", "Condition", {"vocabulary": "conditions"}),
    ("conditions", "clinical_status", "Clinical status", {"vocabulary": "condition_clinical_statuses"}),
    ("conditions", "verification", "Verification", {"vocabulary": "condition_verifications"}),
    ("notes", "note_type", "Note type", {"vocabulary": "note_types"}),
    ("notes", "author_role", "Author", {"vocabulary": "author_roles"}),
    ("prescriptions", "drug_key", "Medicine", {"vocabulary": "drugs"}),
    ("prescriptions", "additive_drug_key", "Bag additive", {"vocabulary": "drugs"}),
    ("prescriptions", "route", "Route", {"vocabulary": "routes"}),
    ("prescriptions", "kind", "Prescription kind", {"vocabulary": "prescription_kinds"}),
    ("prescriptions", "stop_reason", "Stop reason", {"vocabulary": "prescription_stop_reasons"}),
    ("prescriptions", "schedule", "Due-dose schedule", {"vocabulary": "prescription_schedules"}),
    ("prescriptions", "protocol_key", "Protocol", {"vocabulary": "prescription_protocols"}),
    ("prescriptions", "dose_unit", "Dose unit", {"vocabulary": "units"}),
    ("prescriptions", "rate_unit", "Rate unit", {"vocabulary": "units"}),
    ("prescriptions", "max_unit", "Daily maximum unit", {"vocabulary": "units"}),
    ("prescriptions", "conc_unit", "Concentration unit", {"vocabulary": "units"}),
    ("prescriptions", "additive_unit", "Additive unit", {"vocabulary": "units"}),
    ("prescriptions", "target_unit", "Target unit", {"vocabulary": "units"}),
    ("prescription_holds", "reason", "Hold reason", {"vocabulary": "prescription_hold_reasons"}),
    ("dose_omissions", "omission_code", "Omission reason", {"vocabulary": "omission_codes"}),
    ("allergies", "allergy_key", "Allergy", {"vocabulary": "allergy_keys"}),
    ("allergies", "reaction", "Reaction", {"vocabulary": "allergy_reactions"}),
    ("allergies", "criticality", "Criticality", {"vocabulary": "allergy_criticalities"}),
    ("allergies", "verification", "Verification", {"vocabulary": "allergy_verifications"}),
    ("allergies", "recorder_role", "Recorded by", {"vocabulary": "allergy_recorders"}),
    ("usual_medicines", "medicine_key", "Medicine", {"vocabulary": "usual_medicine_keys"}),
    ("usual_medicines", "dose_unit", "Dose unit", {"vocabulary": "usual_medicine_units"}),
    ("usual_medicines", "route", "Route", {"vocabulary": "usual_medicine_routes"}),
    ("usual_medicines", "frequency", "How often", {"vocabulary": "usual_medicine_frequencies"}),
    ("usual_medicines", "indication", "Indication", {"vocabulary": "usual_medicine_indications"}),
    ("usual_medicines", "verification", "Verification", {"vocabulary": "allergy_verifications"}),
    ("usual_medicines", "recorder_role", "Recorded by", {"vocabulary": "allergy_recorders"}),
    ("usual_medicines", "icu_plan", "ICU plan", {"vocabulary": "usual_medicine_icu_plans"}),
)


# ----------------------------------------------------------------------------- sections


def _require(keys: Iterable[str], names: Mapping, what: str) -> list[str]:
    """The keys as a list. A key without an entry in `names` is an error, so a key added to a
    shared contract cannot reach the export unnamed."""
    keys = list(dict.fromkeys(keys))
    missing = [k for k in keys if k not in names]
    if missing:
        raise KeyError(f"dictionary: no display name for {what} {missing}")
    return keys


def _named(keys: Iterable[str], names: Mapping[str, str], what: str) -> dict[str, dict]:
    """{key: {name, display_order}} in the order of `keys`, which come from a shared contract."""
    return {k: {"name": names[k], "display_order": i} for i, k in enumerate(_require(keys, names, what), 1)}


def _listed(names: Mapping[str, str], first: Iterable[str] = ()) -> dict[str, dict]:
    """The same for a vocabulary that is one {key: name} mapping, here or in items.py. Keys named
    in `first` are ordered first, as listed there; the others follow in source order. A key in
    `first` that the mapping does not hold is skipped."""
    first = [k for k in dict.fromkeys(first) if k in names]
    keys = first + [k for k in names if k not in first]
    return {k: {"name": names[k], "display_order": i} for i, k in enumerate(keys, 1)}


def _units() -> dict[str, dict]:
    _require([it.unit for it in ITEMS.values()] + [unit for _, _, unit in DRUGS.values()], UNITS, "unit")
    return {u: {"name": name, "display": display, "display_order": i} for i, (u, (name, display)) in enumerate(UNITS.items(), 1)}


def _items() -> dict[str, dict]:
    out = {}
    for i, it in enumerate(ITEMS.values(), 1):
        entry = {"name": it.name, "unit": it.unit, "display_unit": UNITS[it.unit][1], "table": it.table,
                 "category": it.category, "decimals": it.decimals, "display_order": i}
        if it.key in VALUE_TEXT_VOCABULARY:
            entry["value_text_vocabulary"] = VALUE_TEXT_VOCABULARY[it.key]
        elif it.decimals is None:
            raise KeyError(f"dictionary: text item {it.key!r} has no value_text vocabulary")
        out[it.key] = entry
    return out


def _item_categories() -> dict[str, dict]:
    tables: dict[str, str] = {}
    for it in ITEMS.values():
        if tables.setdefault(it.category, it.table) != it.table:
            raise ValueError(f"dictionary: item category {it.category!r} spans two tables")
    out = _named(tables, ITEM_CATEGORY_NAMES, "item category")
    for key, entry in out.items():
        entry["table"] = tables[key]
    return out


def _order_keys() -> dict[str, dict]:
    gas_items = [k for k, it in ITEMS.items() if it.category == "gas"]
    out: dict[str, dict] = {}
    for key, name in ORDER_PANEL_NAMES.items():
        if key in PANEL_ITEMS:
            out[key] = {"name": name, "order_type": "lab", "items": list(PANEL_ITEMS[key])}
        elif key in GAS_ORDER_KEYS:
            out[key] = {"name": name, "order_type": "gas", "items": list(gas_items)}
        elif key in IMAGING_MODALITIES:
            out[key] = {"name": name, "order_type": "imaging"}
        elif key in ECG_ORDER_KEYS:
            out[key] = {"name": name, "order_type": "ecg"}
        else:
            raise KeyError(f"dictionary: order key {key!r} has a name but no kind")
    unnamed = [k for k in PANEL_ITEMS if k not in out]
    if unnamed:
        raise KeyError(f"dictionary: no display name for panel {unnamed}")
    for key, it in ITEMS.items():  # one laboratory test ordered on its own (capillary glucose, ketones)
        if it.table == "lab_results" and it.category != "gas" and key not in out:
            out[key] = {"name": it.name, "order_type": "lab", "items": [key]}
    for key, name in SPECIMENS.items():
        out[key] = {"name": name, "order_type": "micro"}
    for i, entry in enumerate(out.values(), 1):
        entry["display_order"] = i
    return out


def _drugs() -> dict[str, dict]:
    _require((route for _, route, _ in DRUGS.values()), ROUTES, "route")
    # The usual route and unit are defaults; the row's own route and unit are what was charted.
    return {k: {"name": name, "usual_route": route, "usual_unit": unit, "display_order": i}
            for i, (k, (name, route, unit)) in enumerate(DRUGS.items(), 1)}


def _fluid_categories() -> dict[str, dict]:
    direction = {}
    for d, cats in FLUID_CATEGORIES.items():
        for c in cats:
            if direction.setdefault(c, d) != d:
                raise ValueError(f"dictionary: fluid category {c!r} is listed under both directions")
    out = _named(direction, FLUID_CATEGORY_NAMES, "fluid category")
    for key, entry in out.items():
        entry["direction"] = direction[key]
    return out


def _gcs_total_text() -> dict[str, dict]:
    return {f"{n}T": {"name": f"{n}T", "description": f"Eye and motor scores only. {GCS_TUBE} {GCS_TUBE_TOTAL_NUMBER}",
                      "display_order": i}
            for i, n in enumerate(GCS_EYE_MOTOR_TOTALS, 1)}


def _row_statuses() -> dict[str, dict]:
    out = _named(schema.STATUSES, ROW_STATUS_NAMES, "row status")
    for key, entry in out.items():
        entry["invalid"] = key in schema.INVALID_STATUSES  # a row with this status is not a valid entry
    return out


def _coded_columns(sections: Mapping[str, dict]) -> dict[str, dict]:
    rows = list(_CODED_COLUMNS) + [(t, "status", "Row status", {"vocabulary": "row_statuses"}) for t in schema.VISIBLE_TABLES]
    out = {}
    for i, (table, column, name, spec) in enumerate(rows, 1):
        if schema.dtypes(table).get(column) != "string":
            raise KeyError(f"dictionary: {table}.{column} is not a text column of the visible schema")
        for field in ("vocabulary", "pair_vocabulary"):
            if field in spec and spec[field] not in sections:
                raise KeyError(f"dictionary: {table}.{column} names an unknown section {spec[field]!r}")
        out[f"{table}.{column}"] = {"name": name, **spec, "display_order": i}
    return out


def build_dictionary() -> dict:
    """The whole dictionary as plain data. Top level: dictionary_version, label, description and one
    section per vocabulary, each mapping a key to an object with at least `name`."""
    units = _units()  # first: _items looks units up, and an unnamed unit must stop with the message that names it
    sections: dict[str, dict] = {
        "tables": _named(schema.VISIBLE_TABLES, TABLE_NAMES, "table"),
        "items": _items(),
        "item_categories": _item_categories(),
        "units": units,
        "chart_sources": _listed(CHART_SOURCES),
        "oxygen_devices": _named(O2_DEVICES, DEVICE_NAMES, "oxygen device"),
        "ventilation_modes": _listed(VENTILATION_MODES),
        "cam_icu_results": _listed(CAM_ICU_RESULTS),
        "prone_positions": _listed(PRONE_POSITIONS),
        "restart_review_results": _listed(RESTART_REVIEW_RESULTS),
        "line_check_results": _listed(LINE_CHECK_RESULTS),
        "family_meeting_purposes": _listed(FAMILY_MEETING_PURPOSES),
        "arrest_rhythms": _listed(ARREST_RHYTHMS),
        "defibrillation_energies": _listed(DEFIBRILLATION_ENERGIES),
        "deterioration_review_decisions": _listed(DETERIORATION_REVIEW_DECISIONS),
        "tracheostomy_weaning_steps": _listed(TRACHEOSTOMY_WEANING_STEPS),
        "ecmo_referrals": _listed(ECMO_REFERRALS),
        "ecmo_decisions": _listed(ECMO_DECISIONS),
        "comfort_checks": _listed(COMFORT_CHECKS),
        "end_of_life_events": _listed(END_OF_LIFE_EVENTS),
        "ng_film_reads": _listed(NG_FILM_READS),
        "pleural_appearances": _listed(PLEURAL_APPEARANCES),
        "pcr_results": _listed(PCR_RESULTS),
        "blood_film_findings": _listed(BLOOD_FILM_FINDINGS),
        "haematology_reviews": _listed(HAEMATOLOGY_REVIEWS),
        "ecg_rhythms": _listed(ECG_RHYTHMS),
        "air_leak_results": _listed(AIR_LEAK_RESULTS),
        "yes_no": _listed(YES_NO),
        "gcs_verbal_text": {"T": {"name": "T (tube in place)", "description": f"{GCS_TUBE} {GCS_TUBE_VERBAL_NUMBER}", "display_order": 1}},
        "gcs_total_text": _gcs_total_text(),
        "gas_sample_types": _listed(GAS_SAMPLE_TYPES),
        "crrt_circuit_events": _listed(CRRT_CIRCUIT_EVENTS),
        "abnormal_flags": {k: {"name": name, "description": text, "display_order": i}
                           for i, (k, (name, text)) in enumerate(ABNORMAL_FLAGS.items(), 1)},
        "order_types": _listed(ORDER_TYPES),
        "order_keys": _order_keys(),
        "drugs": _drugs(),
        "routes": {k: {"name": name, "abbreviation": abbr, "display_order": i} for i, (k, (name, abbr)) in enumerate(ROUTES.items(), 1)},
        "fluid_directions": _named(FLUID_CATEGORIES, FLUID_DIRECTIONS, "fluid direction"),
        "fluid_categories": _fluid_categories(),
        "procedures": _listed(PROCEDURES, first=PROCEDURE_ORDER),
        "lateralities": _named(schema.LATERALITIES, LATERALITIES, "laterality"),
        "conditions": _listed(CONDITIONS),
        "condition_clinical_statuses": _listed(CONDITION_CLINICAL_STATUSES),
        "condition_verifications": _listed(CONDITION_VERIFICATIONS),
        "specimens": _listed(SPECIMENS),
        "organisms": _listed(ORGANISMS),
        "micro_stages": _listed(MICRO_STAGES),
        "susceptibility_codes": _listed(SUSCEPTIBILITY_CODES),
        "imaging_modalities": _listed(IMAGING_MODALITIES),
        "imaging_findings": _named(IMAGING_FINDINGS, IMAGING_FINDING_NAMES, "imaging finding"),
        "note_types": _listed(NOTE_TYPES),
        "author_roles": _listed(AUTHOR_ROLES),
        "admit_sources": _listed(ADMIT_SOURCES),
        "discharge_statuses": _listed(DISCHARGE_STATUSES),
        "row_statuses": _row_statuses(),
        "sexes": _listed(SEXES),
        "prescription_kinds": _named(schema.PRESCRIPTION_KINDS, PRESCRIPTION_KINDS, "prescription kind"),
        "prescription_stop_reasons": _named(schema.PRESCRIPTION_STOP_REASONS, PRESCRIPTION_STOP_REASONS, "prescription stop reason"),
        "prescription_hold_reasons": _named(schema.PRESCRIPTION_HOLD_REASONS, PRESCRIPTION_HOLD_REASONS, "prescription hold reason"),
        "prescription_schedules": _named(schema.PRESCRIPTION_SCHEDULES, PRESCRIPTION_SCHEDULES, "prescription schedule"),
        "omission_codes": _named(schema.OMISSION_CODES, OMISSION_CODES, "omission code"),
        "prescription_protocols": _named(schema.PRESCRIPTION_PROTOCOLS, PRESCRIPTION_PROTOCOLS, "prescription protocol"),
        "allergy_keys": _named(schema.ALLERGY_KEYS, ALLERGY_KEYS, "allergy"),
        "allergy_reactions": _named(schema.ALLERGY_REACTIONS, ALLERGY_REACTIONS, "allergy reaction"),
        "allergy_criticalities": _named(schema.ALLERGY_CRITICALITIES, ALLERGY_CRITICALITIES, "allergy criticality"),
        "allergy_verifications": _named(schema.ALLERGY_VERIFICATIONS, ALLERGY_VERIFICATIONS, "allergy verification"),
        "allergy_recorders": _named(schema.ALLERGY_RECORDERS, ALLERGY_RECORDERS, "allergy recorder"),
        "usual_medicine_keys": _named(schema.USUAL_MEDICINE_KEYS, USUAL_MEDICINE_KEYS, "usual medicine"),
        "usual_medicine_units": _named(schema.USUAL_MEDICINE_UNITS, USUAL_MEDICINE_UNITS, "usual medicine unit"),
        "usual_medicine_routes": _named(schema.USUAL_MEDICINE_ROUTES, USUAL_MEDICINE_ROUTES, "usual medicine route"),
        "usual_medicine_frequencies": _named(schema.USUAL_MEDICINE_FREQUENCIES, USUAL_MEDICINE_FREQUENCIES, "usual medicine frequency"),
        "usual_medicine_indications": _named(schema.USUAL_MEDICINE_INDICATIONS, USUAL_MEDICINE_INDICATIONS, "usual medicine indication"),
        "usual_medicine_icu_plans": _named(schema.USUAL_MEDICINE_ICU_PLANS, USUAL_MEDICINE_ICU_PLANS, "usual medicine ICU plan"),
    }
    for item_key, section in VALUE_TEXT_VOCABULARY.items():
        if item_key not in ITEMS or section not in sections:
            raise KeyError(f"dictionary: value_text vocabulary {item_key!r} -> {section!r} does not resolve")
    sections["coded_columns"] = _coded_columns(sections)
    return {"dictionary_version": DICTIONARY_VERSION, "label": LABEL, "description": DESCRIPTION, **sections}


# ----------------------------------------------------------------------------- coverage


def uncovered(tables: Mapping[str, Any], dictionary: Mapping | None = None) -> list[tuple[str, str]]:
    """(`table.column`, value) for every value in a coded column that the dictionary cannot decode.

    `tables` maps a visible table name to its data frame. Only the columns listed in
    `coded_columns` are read, so no hidden table is ever looked at; a table that is not given is
    skipped. `dictionary` is the result of build_dictionary() when the caller has it. Text on an
    item with no `value_text_vocabulary` is free text and is not reported; for an item that has
    one, the value is reported as `item_key=value`."""
    d = build_dictionary() if dictionary is None else dictionary
    out = set()
    for key, spec in d["coded_columns"].items():
        table, column = key.split(".")
        df = tables.get(table)
        if df is None:
            continue
        df = df[df[column].notna()]
        if "vocabulary_per_item" in spec:
            for item_key, value in set(zip(df["item_key"], df[column])):
                section = d["items"].get(item_key, {}).get(spec["vocabulary_per_item"])
                if section is not None and value not in d[section]:  # no section: free text for this item
                    out.add((key, f"{item_key}={value}"))
            continue
        for cell in df[column].unique():
            parts = [p for p in cell.split(spec["list_separator"]) if p] if "list_separator" in spec else [cell]
            for part in parts:
                if "pair_separator" in spec:
                    part, _, code = part.partition(spec["pair_separator"])
                    if code not in d[spec["pair_vocabulary"]]:
                        out.add((key, code))
                if part not in d[spec["vocabulary"]]:
                    out.add((key, part))
    return sorted(out)


def require_covered(tables: Mapping[str, Any], dictionary: Mapping | None = None) -> None:
    """Raise KeyError naming the table, column and key of every coded value with no entry.

    `synthicu generate` calls this on the assembled visible tables before it writes anything, so a
    key the generator wrote as a literal cannot reach a cohort unnamed."""
    missing = uncovered(tables, dictionary)
    if missing:
        listed = "; ".join(f"{column} {value!r}" for column, value in missing[:20])
        more = f" and {len(missing) - 20} more" if len(missing) > 20 else ""
        raise KeyError(f"dictionary: no entry for {listed}{more}. Each key needs a display name, in items.py or "
                       "export/dictionary.py")


# ----------------------------------------------------------------------------- writing


def dictionary_json() -> str:
    """The file's text: sorted keys, two-space indentation, one trailing newline. Deterministic."""
    return json.dumps(build_dictionary(), indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def write_dictionary(path: str | Path, text: str | None = None) -> Path:
    """Write the dictionary to `path` as UTF-8. Returns the path. `text` is the result of
    dictionary_json() when the caller built it earlier."""
    text = dictionary_json() if text is None else text
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))
    return target


def cohort_dictionary_path(cohort_path: str | Path) -> Path:
    """Where the dictionary sits in a cohort folder: <cohort>/visible/dictionary.json."""
    return Path(cohort_path) / "visible" / FILE_NAME
