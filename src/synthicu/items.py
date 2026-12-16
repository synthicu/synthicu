"""Item dictionary. Keys are shared by every module.

Codes (LOINC, SNOMED CT, ICD-10, MIMIC-IV itemids) live in `synthicu.export.codes`, taken from
each code system's published release; only codes marked verified there are exported.
New chart item keys may be appended below the shared keys.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ItemDef:
    key: str
    name: str  # UK display name
    unit: str  # UCUM; "" for text items
    table: str  # "chart_events" | "lab_results"
    category: str
    decimals: int | None  # reporting precision; None for text items
    low: float | None = None  # plausible range; a charted value may lie outside it
    high: float | None = None


def _c(key, name, unit, category, decimals, low=None, high=None) -> ItemDef:
    return ItemDef(key, name, unit, "chart_events", category, decimals, low, high)


def _l(key, name, unit, category, decimals, low=None, high=None) -> ItemDef:
    return ItemDef(key, name, unit, "lab_results", category, decimals, low, high)


_ITEMS: list[ItemDef] = [
    # Vitals and observations
    _c("hr", "Heart rate", "/min", "vitals", 0, 20, 250),
    _c("sbp_art", "Arterial systolic pressure", "mm[Hg]", "vitals", 0, 40, 260),
    _c("dbp_art", "Arterial diastolic pressure", "mm[Hg]", "vitals", 0, 15, 150),
    _c("map_art", "Arterial mean pressure", "mm[Hg]", "vitals", 0, 25, 180),
    _c("sbp_nibp", "Non-invasive systolic pressure", "mm[Hg]", "vitals", 0, 40, 260),
    _c("dbp_nibp", "Non-invasive diastolic pressure", "mm[Hg]", "vitals", 0, 15, 150),
    _c("map_nibp", "Non-invasive mean pressure", "mm[Hg]", "vitals", 0, 25, 180),
    _c("rr", "Respiratory rate", "/min", "vitals", 0, 4, 60),
    _c("spo2", "SpO2", "%", "vitals", 0, 60, 100),
    _c("temp", "Temperature", "Cel", "vitals", 1, 33.0, 42.0),
    _c("gcs_eye", "GCS eye", "{score}", "neuro", 0, 1, 4),
    _c("gcs_verbal", "GCS verbal", "{score}", "neuro", 0, 1, 5),  # value_text "T" when intubated
    _c("gcs_motor", "GCS motor", "{score}", "neuro", 0, 1, 6),
    _c("gcs_total", "GCS total", "{score}", "neuro", 0, 3, 15),  # value_text e.g. "10T" when intubated
    _c("rass", "RASS", "{score}", "neuro", 0, -5, 4),
    _c("cam_icu", "CAM-ICU", "", "neuro", None),  # value_text "positive" | "negative" | "unable_to_assess"
    _c("weight_estimated", "Weight (estimated)", "kg", "anthropometry", 1, 30, 250),
    _c("weight_measured", "Weight (measured)", "kg", "anthropometry", 1, 30, 250),
    # Respiratory support
    _c("o2_device", "Oxygen device", "", "respiratory", None),  # see O2_DEVICES
    _c("o2_flow", "Oxygen flow", "L/min", "respiratory", 0, 0, 70),
    _c("fio2", "FiO2", "1", "respiratory", 2, 0.21, 1.0),
    _c("hfnc_flow", "HFNC flow", "L/min", "respiratory", 0, 10, 70),
    _c("peep", "PEEP", "cm[H2O]", "respiratory", 0, 0, 24),
    _c("cpap", "CPAP", "cm[H2O]", "respiratory", 0, 0, 20),
    _c("vt_set", "Set tidal volume", "mL", "respiratory", 0, 200, 900),
    _c("vt_measured", "Measured tidal volume", "mL", "respiratory", 0, 50, 1500),
    _c("ps_level", "Pressure support above PEEP", "cm[H2O]", "respiratory", 0, 0, 30),
    _c("rr_set", "Set respiratory rate", "/min", "respiratory", 0, 6, 40),
    _c("rr_total", "Total respiratory rate", "/min", "respiratory", 0, 4, 60),
    _c("vent_mode", "Ventilation mode", "", "respiratory", None),
    _c("prone", "Prone position", "", "respiratory", None),  # value_text "on" | "off"
    # Blood gas (one specimen_id per sample)
    _l("gas_sample_type", "Gas sample type", "", "gas", None),  # value_text "arterial" | "venous"
    _l("gas_ph", "pH", "[pH]", "gas", 2, 6.8, 7.8),
    _l("gas_pao2", "PaO2", "kPa", "gas", 1, 2.5, 80),
    _l("gas_paco2", "PaCO2", "kPa", "gas", 1, 2.0, 16),
    _l("gas_hco3", "Bicarbonate (gas)", "mmol/L", "gas", 1, 3, 45),
    _l("gas_be", "Base excess", "mmol/L", "gas", 1, -30, 20),
    _l("gas_lactate", "Lactate", "mmol/L", "gas", 1, 0.3, 25),
    _l("gas_sao2", "SaO2", "%", "gas", 1, 40, 100),
    _l("gas_k", "Potassium (gas)", "mmol/L", "gas", 1, 2.0, 8.5),
    _l("gas_na", "Sodium (gas)", "mmol/L", "gas", 0, 110, 175),
    _l("gas_glucose", "Glucose (gas)", "mmol/L", "gas", 1, 1.0, 60),
    _l("gas_hb", "Haemoglobin (gas)", "g/L", "gas", 0, 40, 200),
    # Chemistry
    _l("na", "Sodium", "mmol/L", "chemistry", 0, 110, 175),
    _l("k", "Potassium", "mmol/L", "chemistry", 1, 2.0, 8.5),
    _l("cl", "Chloride", "mmol/L", "chemistry", 0, 80, 135),
    _l("urea", "Urea", "mmol/L", "chemistry", 1, 1.0, 80),
    _l("creatinine", "Creatinine", "umol/L", "chemistry", 0, 20, 1500),
    _l("glucose", "Glucose", "mmol/L", "chemistry", 1, 1.0, 60),
    _l("mg", "Magnesium", "mmol/L", "chemistry", 2, 0.3, 2.5),
    _l("phosphate", "Phosphate", "mmol/L", "chemistry", 2, 0.2, 4.0),
    _l("adj_calcium", "Adjusted calcium", "mmol/L", "chemistry", 2, 1.5, 3.5),
    _l("albumin", "Albumin", "g/L", "chemistry", 0, 10, 55),
    _l("bilirubin", "Bilirubin", "umol/L", "chemistry", 0, 2, 80),
    _l("alt", "ALT", "U/L", "chemistry", 0, 5, 400),
    _l("alp", "ALP", "U/L", "chemistry", 0, 20, 600),
    _l("crp", "CRP", "mg/L", "chemistry", 0, 0, 500),
    # Haematology and coagulation
    _l("hb", "Haemoglobin", "g/L", "haematology", 0, 40, 200),
    _l("wbc", "White cell count", "10*9/L", "haematology", 1, 0.2, 60),
    _l("neutrophils", "Neutrophils", "10*9/L", "haematology", 1, 0.0, 55),
    _l("platelets", "Platelets", "10*9/L", "haematology", 0, 5, 900),
    _l("inr", "INR", "{INR}", "coagulation", 1, 0.8, 6),
    _l("aptt_ratio", "APTT ratio", "{ratio}", "coagulation", 2, 0.7, 4),
    _l("fibrinogen", "Fibrinogen", "g/L", "coagulation", 1, 0.5, 10),
    # Point of care
    _l("cap_glucose", "Capillary glucose", "mmol/L", "poc", 1, 1.0, 40),
    _l("cap_ketones", "Capillary ketones", "mmol/L", "poc", 1, 0.0, 9.0),
]

ITEMS: dict[str, ItemDef] = {i.key: i for i in _ITEMS}

O2_DEVICES = ("room_air", "nasal_cannula", "face_mask", "venturi", "hfnc", "cpap", "niv", "invasive_ventilation")

# Drugs: key -> (display name, usual route, rate unit or dose unit)
DRUGS: dict[str, tuple[str, str, str]] = {
    "noradrenaline": ("Noradrenaline", "iv_infusion", "ug/kg/min"),
    "adrenaline": ("Adrenaline", "iv_infusion", "ug/kg/min"),
    "vasopressin": ("Vasopressin", "iv_infusion", "U/min"),
    "dobutamine": ("Dobutamine", "iv_infusion", "ug/kg/min"),
    "metaraminol": ("Metaraminol", "iv_infusion", "mg/h"),
    "propofol": ("Propofol", "iv_infusion", "mg/h"),  # mg/h, as it is prescribed and given
    "alfentanil": ("Alfentanil", "iv_infusion", "mg/h"),  # mg/h, as it is prescribed and given
    "midazolam": ("Midazolam", "iv_infusion", "mg/h"),
    "insulin_fixed": ("Insulin fixed-rate infusion", "iv_infusion", "U/h"),
    "insulin_variable": ("Insulin variable-rate infusion", "iv_infusion", "U/h"),
    "insulin_sc_basal": ("Insulin basal (subcutaneous)", "sc", "U"),
    "hartmanns": ("Hartmann's solution", "iv", "mL"),
    "plasmalyte": ("Plasma-Lyte 148", "iv", "mL"),
    "saline_09": ("Sodium chloride 0.9%", "iv", "mL"),
    "glucose_10": ("Glucose 10%", "iv_infusion", "mL/h"),
    "kcl": ("Potassium chloride", "iv", "mmol"),
    "mgso4": ("Magnesium sulfate", "iv", "mmol"),
    "phosphate_iv": ("Phosphate (IV)", "iv", "mmol"),
    "red_cells": ("Red cells", "iv", "unit"),
    "platelet_transfusion": ("Platelets", "iv", "unit"),  # one adult dose
    "ffp": ("Fresh frozen plasma", "iv", "mL"),
    "glucose_10_bolus": ("Glucose 10% (bolus)", "iv", "mL"),  # JBDS treatment of a low glucose
    "enteral_feed": ("Enteral feed", "ng", "mL/h"),
    "piptaz": ("Piperacillin-tazobactam", "iv", "g"),
    "meropenem": ("Meropenem", "iv", "g"),
    "coamoxiclav": ("Co-amoxiclav", "iv", "g"),
    "clarithromycin": ("Clarithromycin", "iv", "mg"),
    "vancomycin": ("Vancomycin", "iv", "g"),
    "hydrocortisone": ("Hydrocortisone", "iv", "mg"),
    "enoxaparin": ("Enoxaparin", "sc", "mg"),
    "omeprazole": ("Omeprazole", "iv", "mg"),
    "paracetamol": ("Paracetamol", "iv", "g"),
}

VASOACTIVE = ("noradrenaline", "adrenaline", "vasopressin", "dobutamine", "metaraminol")
ANTIBIOTICS = ("piptaz", "meropenem", "coamoxiclav", "clarithromycin", "vancomycin", "benzylpenicillin", "amoxicillin",
               "flucloxacillin", "levofloxacin")

FLUID_CATEGORIES = {
    "in": ("crystalloid", "colloid", "blood", "feed", "drug_carrier", "glucose", "oral"),  # oral: oral intake on the fluid chart
    "out": ("urine", "drain", "ng", "rrt_net"),
}

PROCEDURES = {
    "arterial_line": "Arterial line",
    "central_line": "Central venous catheter",
    "intubation": "Endotracheal intubation",
    "extubation": "Extubation",
    "prone_session": "Prone positioning session",
    "crrt": "Continuous renal replacement therapy (CVVHDF)",
    "urinary_catheter": "Urinary catheter",
}

CONDITIONS = {
    "sepsis": "Sepsis",
    "septic_shock": "Septic shock",
    "pneumonia_cap": "Community-acquired pneumonia",
    "ards": "Acute respiratory distress syndrome",
    "aki": "Acute kidney injury",
    "dka": "Diabetic ketoacidosis",
    "t1dm": "Type 1 diabetes",
    "t2dm": "Type 2 diabetes",
    "copd": "COPD",
    "ckd": "Chronic kidney disease",
    "hypertension": "Hypertension",
    "heart_failure": "Heart failure",
    "immunosuppression": "Immunosuppression",
    "anastomotic_leak": "Anastomotic leak",
    "intra_abdominal_sepsis": "Intra-abdominal sepsis",
    "urosepsis": "Urinary sepsis",
    "post_op_elective": "Post-operative, elective major surgery",
    "refeeding_risk": "Refeeding syndrome risk",  # a risk, not a diagnosis
    "end_of_life_care": "End-of-life care",
}

SPECIMENS = {"blood_culture": "Blood culture", "sputum_culture": "Sputum culture", "urine_culture": "Urine culture"}

ORGANISMS = {
    "e_coli": "Escherichia coli",
    "k_pneumoniae": "Klebsiella pneumoniae",
    "s_aureus_mssa": "Staphylococcus aureus (MSSA)",
    "s_aureus_mrsa": "Staphylococcus aureus (MRSA)",
    "s_pneumoniae": "Streptococcus pneumoniae",
    "p_aeruginosa": "Pseudomonas aeruginosa",
    "e_faecalis": "Enterococcus faecalis",
    "h_influenzae": "Haemophilus influenzae",
    "b_fragilis": "Bacteroides fragilis",
    "no_growth": "No growth",
}

IMAGING_FINDINGS = (
    "clear",
    "bilateral_opacities",
    "unilateral_opacity",
    "effusion",
    "atelectasis",
    "line_tip_svc",
    "ett_position_ok",
    "ng_position_ok",
)


def item(key: str) -> ItemDef:
    try:
        return ITEMS[key]
    except KeyError as exc:
        raise KeyError(f"unknown item {key!r}") from exc


# Keys appended below the shared ones.
PROCEDURES["transfer_ct"] = "Transfer for CT scan"
PROCEDURES["dialysis_catheter"] = "Dialysis catheter"  # venous access for CRRT; not a central_line
CONDITIONS.update({  # non-criterial working diagnoses charted from evidence
    "suspected_infection": "Suspected infection",
    "infection_vasopressor_hypotension": "Infection with vasopressor-dependent hypotension",
    "urinary_tract_infection": "Urinary tract infection",
    "intra_abdominal_infection": "Intra-abdominal infection",
    "treatment_limits": "Treatment escalation limits agreed",
})

# A decision that cardiopulmonary resuscitation will not be attempted.
CONDITIONS["dnacpr"] = "DNACPR decision"


# Two rows that give a decision of the team a reason in the record. Neither is a computed answer.
CONDITIONS["withdrawal_discussion"] = "Withdrawal of treatment under discussion with family"
CONDITIONS["icu_acquired_weakness"] = "ICU-acquired weakness"
# The team's decision not to prone a patient who meets
# the proning profile, with its reason. One row for each reason; neither is a computed answer.
CONDITIONS["not_for_proning_hypoxaemia"] = "Not for proning (hypoxaemia not judged severe enough)"
CONDITIONS["not_for_proning_risk"] = "Not for proning (risks judged to outweigh benefit)"
# Documented decision against further prone positioning.
CONDITIONS["not_for_proning_no_response"] = "Not for proning (no response to two sessions)"
# The background list: the past-history comorbidities. Each can also be charted at admission as a
# past-history condition row. All are already conditions above.
PAST_HISTORY = ("hypertension", "t1dm", "t2dm", "ckd", "copd", "heart_failure", "immunosuppression")
# Respiratory support: neuromuscular block, bilevel non-invasive ventilation and tracheostomy.
# Atracurium: a neuromuscular blocker given as an infusion.
DRUGS["atracurium"] = ("Atracurium", "iv_infusion", "mg/kg/h")
# Bilevel non-invasive ventilation: the two pressures that the machine files beside the FiO2.
_NIV_ITEMS = [
    _c("niv_ipap", "NIV inspiratory pressure (IPAP)", "cm[H2O]", "respiratory", 0, 4, 30),
    _c("niv_epap", "NIV expiratory pressure (EPAP)", "cm[H2O]", "respiratory", 0, 2, 15),
]
_ITEMS.extend(_NIV_ITEMS)
ITEMS.update({i.key: i for i in _NIV_ITEMS})
# Tracheostomy: the procedure, the removal of the tube, the oxygen mask that goes over the tube once
# the patient is off the ventilator, and the finding on a chest film.
PROCEDURES["tracheostomy"] = "Tracheostomy"
PROCEDURES["decannulation"] = "Removal of tracheostomy tube"
O2_DEVICES = (*O2_DEVICES, "tracheostomy_mask")
IMAGING_FINDINGS = (*IMAGING_FINDINGS, "tracheostomy_tube_ok")


# A pain score of 0 to 3 (none, mild, moderate, severe).
_PAIN_ITEMS = [_c("pain_score", "Pain score", "{score}", "pain", 0, 0, 3)]
_ITEMS.extend(_PAIN_ITEMS)
ITEMS.update({i.key: i for i in _PAIN_ITEMS})
# The reviews that a restart of a usual medicine follows, charted by the doctor: ready or not_ready. The
# circulation and the gut route are two of those reviews.
_REVIEW_ITEMS = [_c("review_circulation", "Restart review: circulation", "", "review", None),
                 _c("review_gut", "Restart review: gut route", "", "review", None),
                 # the patient can use the recorded inhaler device
                 _c("review_inhaler", "Restart review: inhaler device", "", "review", None),
                 # the inserting doctor's check of a transduced venous waveform on a new central line
                 _c("cvc_waveform_check", "Central line check: transduced waveform", "", "review", None),
                 ]
_ITEMS.extend(_REVIEW_ITEMS)
ITEMS.update({i.key: i for i in _REVIEW_ITEMS})
# The doctor's events: one row a family meeting, value_text its purpose.
# A cardiac arrest, its rhythm at the start and at the last check, and each shock, value_text its energy.
_EVENT_ITEMS = [_c("family_meeting", "Family meeting", "", "events", None),
                _c("arrest_rhythm", "Cardiac arrest rhythm", "", "events", None),
                _c("defibrillation", "Defibrillation shock", "", "events", None),
                # the referral of severe hypoxaemia to an ECMO centre, and the centre's answer
                _c("ecmo_referral", "ECMO referral", "", "events", None),
                _c("ecmo_decision", "ECMO centre decision", "", "events", None),
                # the nurse's symptom check at comfort care, and the end-of-life events (monitor off, death verified)
                _c("comfort_check", "Comfort check", "", "events", None),
                _c("end_of_life_event", "End-of-life event", "", "events", None)]
_ITEMS.extend(_EVENT_ITEMS)
ITEMS.update({i.key: i for i in _EVENT_ITEMS})
# Morphine by a patient-controlled pump: one row for each reading of the pump, with the dose taken since the
# reading before. Oral morphine: a dose as needed. The epidural: an infusion of a fixed mixture, in mL/h.
DRUGS["morphine_pca"] = ("Morphine (patient-controlled analgesia)", "pca", "mg")
DRUGS["morphine_oral"] = ("Morphine oral solution", "oral", "mg")
DRUGS["epidural_levobupivacaine_fentanyl"] = ("Epidural levobupivacaine 0.1% with fentanyl 2 micrograms/mL", "epidural", "mL/h")
# General care: diuresis, end-of-life care, CT and discharge to the ward.

# Furosemide and morphine infusion.
DRUGS["furosemide"] = ("Furosemide", "iv", "mg")
# The drugs of a rapid sequence induction at an intubation in the ICU. A propofol bolus has its own key,
# as the morphine forms do, so the sedation infusion keeps its own.
DRUGS["ketamine"] = ("Ketamine", "iv", "mg")
DRUGS["propofol_bolus"] = ("Propofol (induction bolus)", "iv", "mg")
DRUGS["rocuronium"] = ("Rocuronium", "iv", "mg")
DRUGS["morphine"] = ("Morphine infusion", "iv_infusion", "mg/h")

# Soluble insulin, glucose 50%, calcium gluconate and nebulised salbutamol.
DRUGS["insulin_soluble"] = ("Insulin soluble (intravenous dose)", "iv", "U")
DRUGS["glucose_50"] = ("Glucose 50%", "iv", "mL")
DRUGS["calcium_gluconate"] = ("Calcium gluconate 10%", "iv", "mL")
DRUGS["salbutamol"] = ("Salbutamol nebuliser", "nebulised", "mg")

# A non-criterial name, as `suspected_infection` is, so that no chart row states a computed answer.
CONDITIONS["hospital_acquired_infection"] = "Suspected hospital-acquired infection"
# A patient whom the team would send to the ward and who waits for a ward bed.
CONDITIONS["ready_for_ward"] = "Ready for the ward, waiting for a bed"

# CT: the scans and what a report can code.
CT_MODALITIES = {"ct_head": "CT head", "ct_chest": "CT chest", "ct_abdomen_pelvis": "CT abdomen and pelvis"}
IMAGING_FINDINGS = (*IMAGING_FINDINGS, "no_acute_intracranial_abnormality", "no_pulmonary_embolus",
                    "no_acute_abdominal_abnormality", "free_fluid", "intra_abdominal_collection",
                    "mediastinal_collection", "perinephric_stranding")


# The suspected source of an infection. Non-criterial names, so that no chart row states a computed answer.
SOURCE_CONDITIONS = {
    "suspected_chest_infection": "Suspected chest infection",
    "suspected_aspiration": "Suspected aspiration pneumonia",
    "suspected_abdominal_infection": "Suspected intra-abdominal infection",
    "suspected_urinary_infection": "Suspected urinary tract infection",
    "suspected_mediastinal_infection": "Suspected mediastinal infection",
    "suspected_infection_source_unclear": "Suspected infection, source unclear",
}
CONDITIONS.update(SOURCE_CONDITIONS)
# Oxygen
DRUGS["oxygen"] = ("Oxygen", "inhaled", "%")
# Glucose 20%.
DRUGS["glucose_20"] = ("Glucose 20%", "iv_infusion", "mL/h")
# Sodium glycerophosphate
DRUGS["sodium_glycerophosphate"] = ("Sodium glycerophosphate", "iv", "mmol")
# The epidural catheter, from its
# insertion in theatre to its removal, so that the timing of enoxaparin around the removal is on the chart.
PROCEDURES["epidural_catheter"] = "Epidural catheter"
# Fentanyl
DRUGS["fentanyl"] = ("Fentanyl", "iv", "ug")
# Fentanyl PCA, fentanyl infusion and subcutaneous heparin
DRUGS["fentanyl_pca"] = ("Fentanyl (patient-controlled analgesia)", "pca", "ug")
DRUGS["fentanyl_infusion"] = ("Fentanyl infusion", "iv_infusion", "ug/h")
DRUGS["heparin_sc"] = ("Heparin sodium (subcutaneous)", "sc", "U")
# A potassium binder by mouth, and mealtime insulin for a patient who eats.
DRUGS["sodium_zirconium_cyclosilicate"] = ("Sodium zirconium cyclosilicate", "oral", "g")
DRUGS["insulin_aspart"] = ("Insulin aspart (with meals)", "sc", "U")
# Senna and lactulose.
DRUGS["senna"] = ("Senna", "ng", "mg")
DRUGS["lactulose"] = ("Lactulose", "ng", "mL")
# A usual medicine restarted: the patient's own prednisolone,
# by mouth or by the nasogastric tube, as sodium zirconium cyclosilicate is.
DRUGS["prednisolone"] = ("Prednisolone", "oral", "mg")
# Usual medicines restarted: the patient's own atorvastatin and omeprazole, by
# mouth or by a checked nasogastric tube (route `oral`). The ICU's own omeprazole is intravenous (`omeprazole`).
DRUGS["atorvastatin"] = ("Atorvastatin", "oral", "mg")
DRUGS["omeprazole_oral"] = ("Omeprazole (oral)", "oral", "mg")
# A usual medicine restarted: the patient's own bisoprolol, by mouth or by the tube.
DRUGS["bisoprolol"] = ("Bisoprolol", "oral", "mg")
# Usual medicines restarted: the patient's own inhalers. Beclometasone with formoterol
# 100/6 is ordered as micrograms of beclometasone, the salbutamol inhaler likewise.
DRUGS["tiotropium"] = ("Tiotropium inhaler", "inhaled", "ug")
DRUGS["beclometasone_formoterol"] = ("Beclometasone/formoterol 100/6 (dose as beclometasone)", "inhaled", "ug")
DRUGS["salbutamol_inhaler"] = ("Salbutamol inhaler", "inhaled", "ug")
# A usual medicine restarted: the patient's own furosemide by mouth or by the tube. The
# ICU's own furosemide is intravenous (`furosemide`).
DRUGS["furosemide_oral"] = ("Furosemide (oral)", "oral", "mg")
DRUGS["oxycodone"] = ("Oxycodone", "oral", "mg")
# Antiemetics and a laxative.
DRUGS["ondansetron"] = ("Ondansetron", "iv", "mg")
DRUGS["cyclizine"] = ("Cyclizine", "iv", "mg")
DRUGS["macrogol"] = ("Macrogol (Laxido)", "oral", "sachet")
DRUGS["furosemide_infusion"] = ("Furosemide (infusion)", "iv_infusion", "mg/h")
# Benzylpenicillin, amoxicillin and flucloxacillin
DRUGS["benzylpenicillin"] = ("Benzylpenicillin", "iv", "g")
DRUGS["amoxicillin"] = ("Amoxicillin", "iv", "g")
DRUGS["flucloxacillin"] = ("Flucloxacillin", "iv", "g")
# Levofloxacin
DRUGS["levofloxacin"] = ("Levofloxacin", "iv", "mg")

# The filter: the CRRT prescription, the circuit's anticoagulants and the calcium checks of regional citrate.
DRUGS["crrt_cvvhdf"] = ("CRRT (CVVHDF)", "extracorporeal", "mL/kg/h")
DRUGS["heparin_crrt"] = ("Heparin sodium (CRRT circuit)", "extracorporeal", "U/h")
DRUGS["epoprostenol"] = ("Epoprostenol (CRRT circuit)", "extracorporeal", "ng/kg/min")
DRUGS["citrate_crrt"] = ("Citrate, Prismocitrate 18/0 (CRRT circuit)", "extracorporeal", "mmol/L")
DRUGS["calcium_chloride_crrt"] = ("Calcium chloride 14.7% (CRRT return line, compensation)", "iv_infusion", "%")
DRUGS["argatroban"] = ("Argatroban", "iv_infusion", "ug/kg/min")  # after a suspected HIT
_FILTER_ITEMS = [
    _l("gas_ica", "Ionised calcium (gas)", "mmol/L", "citrate_checks", 2, 0.4, 2.0),
    _l("crrt_postfilter_ica", "Post-filter ionised calcium (CRRT circuit)", "mmol/L", "citrate_checks", 2, 0.05, 1.5),
    _l("ca_total", "Calcium (total, uncorrected)", "mmol/L", "chemistry", 2, 1.0, 4.5),
    _c("crrt_circuit", "CRRT circuit event", "", "renal", None),
]
ITEMS.update({i.key: i for i in _FILTER_ITEMS})
CONDITIONS["suspected_hit"] = "Suspected heparin-induced thrombocytopenia"
# The vancomycin level.
ITEMS["vancomycin_level"] = _l("vancomycin_level", "Vancomycin level", "mg/L", "chemistry", 1, 1.0, 80.0)
# Triglycerides.
ITEMS["triglycerides"] = _l("triglycerides", "Triglycerides", "mmol/L", "chemistry", 1, 0.1, 50.0)

# Nasogastric tube
PROCEDURES["ng_tube"] = "Nasogastric tube"
PROCEDURES["cpr"] = "Cardiopulmonary resuscitation"  # display text only, as prone_session
PROCEDURES["peripheral_cannula"] = "Peripheral venous cannula"  # display text only
PROCEDURES["surgical_drain"] = "Surgical drain"  # the drain placed in theatre, display text only
# Adrenaline 1 mg by intravenous bolus in a cardiac arrest; its own key, as the induction bolus has
DRUGS["adrenaline_bolus"] = ("Adrenaline (cardiac arrest bolus)", "iv", "mg")

# The comfort set: IV boluses, subcutaneous syringe drivers and subcutaneous doses.
DRUGS["morphine_bolus"] = ("Morphine (IV bolus)", "iv", "mg")
DRUGS["alfentanil_bolus"] = ("Alfentanil (IV bolus)", "iv", "mg")
DRUGS["midazolam_bolus"] = ("Midazolam (IV bolus)", "iv", "mg")
DRUGS["morphine_sc_driver"] = ("Morphine (subcutaneous syringe driver)", "sc", "mg/h")
DRUGS["alfentanil_sc_driver"] = ("Alfentanil (subcutaneous syringe driver)", "sc", "mg/h")
DRUGS["midazolam_sc_driver"] = ("Midazolam (subcutaneous syringe driver)", "sc", "mg/h")
DRUGS["morphine_sc"] = ("Morphine (subcutaneous dose)", "sc", "mg")
DRUGS["alfentanil_sc"] = ("Alfentanil (subcutaneous dose)", "sc", "mg")
DRUGS["midazolam_sc"] = ("Midazolam (subcutaneous dose)", "sc", "mg")
_NG_ITEMS = [_c("ng_aspirate_ph", "Nasogastric aspirate pH", "[pH]", "gastrointestinal", 1, 1.0, 9.0),
             # the doctor's read of a film that confirms the tube: value_text "in_stomach"
             _c("ng_film_read", "Nasogastric tube film read", "", "gastrointestinal", None)]
_ITEMS.extend(_NG_ITEMS)
ITEMS.update({i.key: i for i in _NG_ITEMS})
# The tip of a dialysis catheter in the neck on a chest film; never `line_tip_svc`, which is a central line's
IMAGING_FINDINGS = (*IMAGING_FINDINGS, "dialysis_line_tip")
# The doctor's review of a deterioration, value_text the decision it ends in
_REVIEW_EVENT_ITEMS = [_c("deterioration_review", "Doctor's review of a deterioration", "", "events", None)]
_ITEMS.extend(_REVIEW_EVENT_ITEMS)
ITEMS.update({i.key: i for i in _REVIEW_EVENT_ITEMS})
# The steps toward a decannulation, value_text the step
_TRACH_STEP_ITEMS = [_c("tracheostomy_weaning", "Tracheostomy weaning step", "", "events", None)]
_ITEMS.extend(_TRACH_STEP_ITEMS)
ITEMS.update({i.key: i for i in _TRACH_STEP_ITEMS})
# The work-up of suspected DIC: a blood film, a haemolysis screen beside the LDH, and haematology's review
_DIC_ITEMS = [_l("haptoglobin", "Haptoglobin", "g/L", "haematology", 2, 0.0, 6.0),
              _l("reticulocytes", "Reticulocytes", "%", "haematology", 1, 0.1, 30.0),
              _l("blood_film", "Blood film", "", "haematology", None),
              _c("haematology_review", "Haematology review", "", "events", None)]
_ITEMS.extend(_DIC_ITEMS)
ITEMS.update({i.key: i for i in _DIC_ITEMS})
# The doctor's read of a 12-lead ECG, value_text the rhythm, the comment the rate and the likely cause
_ECG_ITEMS = [_c("ecg_rhythm", "ECG rhythm (doctor's read)", "", "events", None)]
_ITEMS.extend(_ECG_ITEMS)
ITEMS.update({i.key: i for i in _ECG_ITEMS})
# The filter's net fluid removal target, set on the round and lowered or paused by the nurse
_CRRT_TARGET_ITEMS = [_c("crrt_net_target", "CRRT net fluid removal target", "mL/h", "renal", 0, 0, 200)]
_ITEMS.extend(_CRRT_TARGET_ITEMS)
ITEMS.update({i.key: i for i in _CRRT_TARGET_ITEMS})
CONDITIONS["suspected_dic"] = "Suspected disseminated intravascular coagulation"
DRUGS["fentanyl_bolus"] = ("Fentanyl (procedure bolus)", "iv", "ug")  # at a bedside tracheostomy
DRUGS["glycopyrronium_sc"] = ("Glycopyrronium (subcutaneous)", "sc", "ug")  # antisecretory at end of life

# Bedside point-of-care
# ultrasound by the ICU team. Each scan is a procedure row and an imaging report of its own modality, with these findings.
PROCEDURES["pocus_heart"] = "Point-of-care echocardiography (focused)"
PROCEDURES["pocus_lung"] = "Point-of-care lung ultrasound"
POCUS_MODALITIES = {"pocus_heart": "Point-of-care echocardiography (focused)", "pocus_lung": "Point-of-care lung ultrasound"}
POCUS_FINDINGS = ("lv_normal", "lv_impaired_mild", "lv_impaired_moderate", "lv_impaired_severe", "lv_not_seen", "rv_normal",
                  "rv_dilated", "pericardial_effusion_small", "ivc_small_collapsing", "ivc_full", "ivc_indeterminate",
                  "lung_sliding_present", "lung_sliding_absent", "b_lines_bilateral", "b_lines_focal", "consolidation",
                  "effusion_small", "effusion_moderate", "effusion_large")
IMAGING_FINDINGS = (*IMAGING_FINDINGS, *POCUS_FINDINGS)
# The pleura and the lumbar puncture: the procedures, what a film shows, the fluid chart's drain output, the
# laboratory tests of pleural fluid and CSF (with the paired serum), the nurse's drain checks and the working diagnoses.
PROCEDURES["pleural_tap"] = "Pleural aspiration (thoracentesis)"
PROCEDURES["chest_drain"] = "Chest drain (intercostal, Seldinger)"
# the words a note's "Lines and devices" list uses where the label has a comma
DEVICE_NOTE_WORDS = {"chest_drain": "chest drain"}
PROCEDURES["lumbar_puncture"] = "Lumbar puncture"
IMAGING_FINDINGS = (*IMAGING_FINDINGS, "pneumothorax", "chest_drain_in_situ")
FLUID_CATEGORIES["out"] = (*FLUID_CATEGORIES["out"], "chest_drain", "pleural_aspirate")  # a therapeutic tap's fluid
SPECIMENS["pleural_fluid"] = "Pleural fluid"
SPECIMENS["csf"] = "Cerebrospinal fluid"
CONDITIONS["pleural_effusion"] = "Pleural effusion"
CONDITIONS["pneumothorax"] = "Pneumothorax"
CONDITIONS["pleural_infection"] = "Pleural infection"
CONDITIONS["suspected_cns_infection"] = "Suspected central nervous system infection"
_PLEURA_CSF_ITEMS = [
    _l("pleural_appearance", "Pleural fluid appearance", "", "pleural_fluid", None),
    _l("pleural_ph", "Pleural fluid pH", "[pH]", "pleural_fluid", 2, 6.0, 8.0),
    _l("pleural_protein", "Pleural fluid protein", "g/L", "pleural_fluid", 0, 1, 90),
    _l("pleural_ldh", "Pleural fluid LDH", "U/L", "pleural_fluid", 0, 10, 20000),
    _l("pleural_glucose", "Pleural fluid glucose", "mmol/L", "pleural_fluid", 1, 0.1, 30),
    _l("pleural_wcc", "Pleural fluid white cell count", "10*6/L", "pleural_fluid", 0, 0, 200000),
    _l("pleural_neutrophil_pct", "Pleural fluid neutrophils", "%", "pleural_fluid", 0, 0, 100),
    _l("ldh", "Lactate dehydrogenase (LDH)", "U/L", "chemistry", 0, 50, 5000),
    _l("total_protein", "Total protein", "g/L", "chemistry", 0, 20, 110),
    _l("csf_wcc", "CSF white cell count", "10*6/L", "csf", 0, 0, 20000),
    _l("csf_rbc", "CSF red cell count", "10*6/L", "csf", 0, 0, 100000),
    _l("csf_protein", "CSF protein", "g/L", "csf", 2, 0.05, 10),
    _l("csf_glucose", "CSF glucose", "mmol/L", "csf", 1, 0.1, 25),
    _l("csf_viral_pcr", "CSF viral PCR (HSV 1 and 2, VZV, enterovirus)", "", "csf", None),
    _c("chest_drain_air_leak", "Chest drain air leak", "", "chest_drain", None),
    _c("chest_drain_swing", "Chest drain swing", "", "chest_drain", None),
    # the doctor's look at the aspirate at the needle; the laboratory reports its own later
    _c("pleural_aspirate_appearance", "Pleural aspirate appearance at the bedside", "", "chest_drain", None),
    _c("csf_opening_pressure", "CSF opening pressure", "cm[H2O]", "lumbar_puncture", 0, 3, 60),
]
_ITEMS.extend(_PLEURA_CSF_ITEMS)
ITEMS.update({i.key: i for i in _PLEURA_CSF_ITEMS})
# Aciclovir
DRUGS["aciclovir"] = ("Aciclovir", "iv", "mg")
# Pabrinex and thiamine
DRUGS["pabrinex"] = ("Pabrinex I and II (vitamins B and C)", "iv", "pair")
DRUGS["thiamine"] = ("Thiamine", "oral", "mg")
