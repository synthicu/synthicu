"""Codes for exports and for search_items, keyed by the keys in synthicu.items.

Source: a code reference checked on 7 Oct 2026. Only codes it flags as seen in
mimic-code [mc], the MIMIC-IV on FHIR IG [ig] or an authoritative web page [web] are
included. Codes flagged UNVERIFIED or PARTIAL, [ricu]-only mappings and "nearest" stand-ins whose
equivalence is unverified are left out; the display text is used instead. Each Code carries the
flag it was taken under.

No SNOMED CT code is exported in v1. Items, conditions, procedures,
cultures and organisms that had only a SNOMED CT code are exported by their display text; those with
a LOINC or ICD-10-CM code keep it.

ICD-10-CM codes appear in MIMIC in its undotted form; they are written here in the
dotted form used with the FHIR system http://hl7.org/fhir/sid/icd-10-cm, as FHIR examples use it.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from dataclasses import dataclass

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
UCUM = "http://unitsofmeasure.org"

SYSTEM_NAMES = {LOINC: "LOINC", SNOMED: "SNOMED CT", RXNORM: "RxNorm", ICD10CM: "ICD-10-CM"}


@dataclass(frozen=True)
class Code:
    system: str
    code: str
    display: str
    source: str  # verification flag: "mc", "ig" or "web"

    def coding(self) -> dict:
        return {"system": self.system, "code": self.code, "display": self.display}


def _loinc(code: str, display: str, source: str) -> Code:
    return Code(LOINC, code, display, source)


def _rx(code: str, display: str, source: str = "mc") -> Code:
    return Code(RXNORM, code, display, source)


def _cm(code: str, display: str) -> Code:
    return Code(ICD10CM, code, display, "ig")


# ---------------------------------------------------------------------------
# Chart and laboratory items
# ---------------------------------------------------------------------------

BLOOD_PRESSURE_CODES = [_loinc("85354-9", "Blood pressure panel with all children optional", "web")]
HEIGHT_CODES = [_loinc("8302-2", "Body height", "web")]

ITEM_CODES: dict[str, list[Code]] = {
    # vitals and observations
    "hr": [_loinc("8867-4", "Heart rate", "mc")],
    "sbp_art": [_loinc("8480-6", "Systolic blood pressure", "mc")],
    "dbp_art": [_loinc("8462-4", "Diastolic blood pressure", "mc")],
    "map_art": [_loinc("8478-0", "Mean blood pressure", "mc")],
    "sbp_nibp": [_loinc("8480-6", "Systolic blood pressure", "mc"),
                 _loinc("76534-7", "Systolic blood pressure by Noninvasive", "mc")],
    "dbp_nibp": [_loinc("8462-4", "Diastolic blood pressure", "mc"),
                 _loinc("76535-4", "Diastolic blood pressure by Noninvasive", "mc")],
    "map_nibp": [_loinc("76536-2", "Mean blood pressure by Noninvasive", "mc")],
    "rr": [_loinc("9279-1", "Respiratory rate", "mc")],
    "spo2": [
        _loinc("59408-5", "Oxygen saturation in Arterial blood by Pulse oximetry", "mc"),
        _loinc("2708-6", "Oxygen saturation in Arterial blood", "mc"),
    ],
    "temp": [_loinc("8310-5", "Body temperature", "mc")],
    "gcs_eye": [_loinc("9267-6", "Glasgow coma score eye opening", "mc")],
    "gcs_verbal": [_loinc("9270-0", "Glasgow coma score verbal", "mc")],
    "gcs_motor": [_loinc("9268-4", "Glasgow coma score motor", "mc")],
    "gcs_total": [_loinc("9269-2", "Glasgow coma score total", "web")],
    "weight_estimated": [_loinc("29463-7", "Body weight", "mc"),
                         _loinc("8335-2", "Body weight Estimated", "web")],
    "weight_measured": [_loinc("29463-7", "Body weight", "mc")],
    # respiratory support
    "o2_flow": [_loinc("19941-4", "Oxygen gas flow Oxygen delivery system", "mc")],
    "fio2": [_loinc("3150-0", "Inhaled oxygen concentration", "mc")],
    "hfnc_flow": [_loinc("19941-4", "Oxygen gas flow Oxygen delivery system", "mc")],
    "peep": [_loinc("20077-4", "Positive end expiratory pressure setting Ventilator", "mc")],
    "vt_set": [_loinc("20112-9", "Tidal volume setting Ventilator", "mc")],
    "rr_set": [_loinc("19834-1", "Breath rate setting Ventilator", "mc")],
    "rr_total": [_loinc("9279-1", "Respiratory rate", "mc")],
    "vent_mode": [_loinc("20124-4", "Ventilation mode Ventilator", "mc")],
    # blood gas analytes that do not depend on the sample type
    "gas_k": [_loinc("6298-4", "Potassium [Moles/volume] in Blood", "mc")],
    "gas_na": [_loinc("2947-0", "Sodium [Moles/volume] in Blood", "mc")],
    "gas_glucose": [_loinc("15074-8", "Glucose [Moles/volume] in Blood", "web")],
    "gas_hb": [_loinc("718-7", "Hemoglobin [Mass/volume] in Blood", "mc")],
    # laboratory
    "na": [_loinc("2951-2", "Sodium [Moles/volume] in Serum or Plasma", "mc")],
    "k": [_loinc("2823-3", "Potassium [Moles/volume] in Serum or Plasma", "mc")],
    "cl": [_loinc("2075-0", "Chloride [Moles/volume] in Serum or Plasma", "mc")],
    "urea": [_loinc("22664-7", "Urea [Moles/volume] in Serum or Plasma", "web")],
    "creatinine": [_loinc("14682-9", "Creatinine [Moles/volume] in Serum or Plasma", "web")],
    "glucose": [_loinc("14749-6", "Glucose [Moles/volume] in Serum or Plasma", "web")],
    "mg": [_loinc("2601-3", "Magnesium [Moles/volume] in Serum or Plasma", "web")],
    "phosphate": [_loinc("14879-1", "Phosphate [Moles/volume] in Serum or Plasma", "web")],
    "adj_calcium": [_loinc("29265-6", "Calcium [Moles/volume] corrected for albumin in Serum or Plasma", "web")],
    "albumin": [_loinc("1751-7", "Albumin [Mass/volume] in Serum or Plasma", "mc")],
    "bilirubin": [_loinc("14631-6", "Bilirubin.total [Moles/volume] in Serum or Plasma", "web")],
    "alt": [_loinc("1742-6", "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma", "mc")],
    "alp": [_loinc("6768-6", "Alkaline phosphatase [Enzymatic activity/volume] in Serum or Plasma", "mc")],
    "crp": [_loinc("1988-5", "C reactive protein [Mass/volume] in Serum or Plasma", "mc")],
    # checked on the NLM Clinical Tables LOINC search, 22 Oct 2026
    "triglycerides": [_loinc("14927-8", "Triglyceride [Moles/volume] in Serum or Plasma", "web")],
    "hb": [_loinc("718-7", "Hemoglobin [Mass/volume] in Blood", "mc")],
    "wbc": [_loinc("6690-2", "Leukocytes [#/volume] in Blood by Automated count", "mc")],
    "neutrophils": [_loinc("751-8", "Neutrophils [#/volume] in Blood by Automated count", "mc")],
    "platelets": [_loinc("777-3", "Platelets [#/volume] in Blood by Automated count", "mc")],
    "inr": [_loinc("6301-6", "INR in Platelet poor plasma by Coagulation assay", "mc")],
    "aptt_ratio": [_loinc("63561-5", "aPTT actual/normal in Platelet poor plasma by Coagulation assay", "web")],
    "fibrinogen": [_loinc("3255-7", "Fibrinogen [Mass/volume] in Platelet poor plasma by Coagulation assay", "mc")],
    "cap_glucose": [_loinc("14743-9", "Glucose [Moles/volume] in Capillary blood by Glucometer", "web")],
    "cap_ketones": [_loinc("66441-7", "Beta hydroxybutyrate [Moles/volume] in Blood by Test strip", "web")],
}

# Blood gas analytes whose LOINC depends on the charted sample type. "unknown" is used when
# no sample type is charted for the specimen. None means no verified code: display text only.
GAS_CODES_BY_SAMPLE: dict[str, dict[str, Code | None]] = {
    "gas_ph": {
        "arterial": _loinc("2744-1", "pH of Arterial blood", "mc"),
        "venous": _loinc("2746-6", "pH of Venous blood", "web"),
        "unknown": None,
    },
    "gas_pao2": {"arterial": _loinc("2703-7", "Oxygen [Partial pressure] in Arterial blood", "mc"), "venous": None, "unknown": None},
    "gas_paco2": {
        "arterial": _loinc("2019-8", "Carbon dioxide [Partial pressure] in Arterial blood", "mc"),
        "venous": None,
        "unknown": None,
    },
    "gas_hco3": {
        "arterial": _loinc("1960-4", "Bicarbonate [Moles/volume] in Arterial blood", "mc"),
        "venous": _loinc("1959-6", "Bicarbonate [Moles/volume] in Blood", "mc"),
        "unknown": _loinc("1959-6", "Bicarbonate [Moles/volume] in Blood", "mc"),
    },
    "gas_be": {
        "arterial": _loinc("1925-7", "Base excess in Arterial blood by calculation", "mc"),
        "venous": _loinc("11555-0", "Base excess in Blood by calculation", "mc"),
        "unknown": _loinc("11555-0", "Base excess in Blood by calculation", "mc"),
    },
    "gas_lactate": {
        "arterial": _loinc("2518-9", "Lactate [Moles/volume] in Arterial blood", "mc"),
        "venous": _loinc("32693-4", "Lactate [Moles/volume] in Blood", "mc"),
        "unknown": _loinc("32693-4", "Lactate [Moles/volume] in Blood", "mc"),
    },
    "gas_sao2": {"arterial": _loinc("2708-6", "Oxygen saturation in Arterial blood", "mc"), "venous": None, "unknown": None},
}

# MIMIC-IV itemids (chartevents or labevents), for search_items and a later MIMIC-style export.
ITEM_MIMIC: dict[str, int] = {
    "hr": 220045, "sbp_art": 220050, "dbp_art": 220051, "map_art": 220052,
    "sbp_nibp": 220179, "dbp_nibp": 220180, "map_nibp": 220181, "rr": 220210, "spo2": 220277,
    "temp": 223762, "gcs_eye": 220739, "gcs_verbal": 223900, "gcs_motor": 223901, "rass": 228096,
    "cam_icu": 228332, "weight_estimated": 226512, "weight_measured": 224639,
    "o2_device": 226732, "o2_flow": 223834, "fio2": 223835, "hfnc_flow": 223834, "peep": 220339,
    "cpap": 227583, "vt_set": 224684, "rr_set": 224688, "rr_total": 224690, "vent_mode": 223849,
    "gas_sample_type": 52033, "gas_ph": 50820, "gas_pao2": 50821, "gas_paco2": 50818, "gas_hco3": 50803,
    "gas_be": 50802, "gas_lactate": 50813, "gas_sao2": 50817, "gas_k": 50822, "gas_na": 50824,
    "gas_glucose": 50809, "gas_hb": 50811,
    "na": 50983, "k": 50971, "cl": 50902, "urea": 51006, "creatinine": 50912, "glucose": 50931,
    "mg": 50960, "phosphate": 50970, "albumin": 50862, "bilirubin": 50885, "alt": 50861, "alp": 50863,
    "crp": 50889, "hb": 51222, "wbc": 51301, "neutrophils": 52075, "platelets": 51265, "inr": 51237,
    "fibrinogen": 51214, "cap_glucose": 225664,
}  # fmt: skip

# ---------------------------------------------------------------------------
# Fluid outputs, keyed by fluid_io category
# ---------------------------------------------------------------------------

FLUID_CODES: dict[str, list[Code]] = {
    "urine": [_loinc("9187-6", "Urine output", "mc")],
    "drain": [_loinc("9179-3", "Fluid output peritoneal drain", "mc")],
    "ng": [_loinc("9149-6", "Fluid output gastric tube", "mc")],
}
FLUID_MIMIC: dict[str, int] = {"urine": 226559, "drain": 226599, "ng": 226575, "rrt_net": 224191}

# ---------------------------------------------------------------------------
# Medicines: RxNorm from the MIT-LCP mapping file [mc]; midazolam and omeprazole replace codes that
# RxNorm made obsolete; the replacements were checked on RxNav [web]
# ---------------------------------------------------------------------------

DRUG_CODES: dict[str, list[Code]] = {
    "noradrenaline": [_rx("1745276", "norepinephrine Injection")],
    "adrenaline": [_rx("1660013", "epinephrine Injection")],
    "vasopressin": [_rx("2103181", "vasopressin (USP) Injection")],
    "dobutamine": [_rx("1812167", "dobutamine Injection")],
    "propofol": [_rx("1808216", "propofol Injection")],
    "midazolam": [_rx("379133", "midazolam Injectable Solution", "web")],
    "insulin_fixed": [_rx("2179743", "insulin, regular, human Injection")],
    "insulin_variable": [_rx("2179743", "insulin, regular, human Injection")],
    "kcl": [_rx("1860131", "potassium chloride Injection")],
    "mgso4": [_rx("1656665", "magnesium sulfate Injection")],
    "piptaz": [_rx("1659133", "piperacillin / tazobactam Injection [Zosyn]")],
    "meropenem": [_rx("1722933", "meropenem Injection")],
    "vancomycin": [_rx("1807507", "vancomycin Injection")],
    "enoxaparin": [_rx("362788", "enoxaparin Injectable Solution [Lovenox]")],
    "omeprazole": [_rx("1161026", "omeprazole Injectable Product", "web")],
    "paracetamol": [_rx("1803956", "acetaminophen Injection")],
}
DRUG_MIMIC: dict[str, int] = {
    "noradrenaline": 221906, "adrenaline": 221289, "vasopressin": 222315, "dobutamine": 221653,
    "propofol": 222168, "midazolam": 221668, "insulin_fixed": 223258, "insulin_variable": 223258,
    "hartmanns": 225828, "saline_09": 225158, "glucose_10": 220950, "kcl": 225166, "mgso4": 222011,
    "red_cells": 225168, "piptaz": 225893, "meropenem": 225883, "vancomycin": 225798,
    "enoxaparin": 225906, "omeprazole": 227694, "paracetamol": 228315,
}  # fmt: skip

# ---------------------------------------------------------------------------
# Conditions: ICD-10-CM from the MIMIC FHIR IG [ig]; no SNOMED CT in v1
# ---------------------------------------------------------------------------

CONDITION_CODES: dict[str, list[Code]] = {
    "sepsis": [_cm("A41.9", "Sepsis, unspecified organism")],
    "septic_shock": [_cm("R65.21", "Severe sepsis with septic shock")],
    "pneumonia_cap": [_cm("J18.9", "Pneumonia, unspecified organism")],
    "ards": [_cm("J80", "Acute respiratory distress syndrome")],
    "aki": [_cm("N17.9", "Acute kidney failure, unspecified")],
    "t2dm": [_cm("E11.9", "Type 2 diabetes mellitus without complications")],
    "copd": [_cm("J44.9", "Chronic obstructive pulmonary disease, unspecified")],
    "ckd": [_cm("N18.9", "Chronic kidney disease, unspecified")],
    "hypertension": [_cm("I10", "Essential (primary) hypertension")],
    "heart_failure": [_cm("I50.9", "Heart failure, unspecified")],
}
# Diabetic ketoacidosis is coded by diabetes type (the chart's comorbidity list decides).
DKA_CODES_BY_TYPE: dict[str, list[Code]] = {
    "t1dm": [_cm("E10.10", "Type 1 diabetes mellitus with ketoacidosis without coma")],
    "t2dm": [_cm("E11.10", "Type 2 diabetes mellitus with ketoacidosis without coma")],
}

# ---------------------------------------------------------------------------
# Procedures
# ---------------------------------------------------------------------------

PROCEDURE_CODES: dict[str, list[Code]] = {}  # SNOMED CT only, dropped for v1: display text
PROCEDURE_MIMIC: dict[str, int] = {
    "arterial_line": 225752, "central_line": 224263, "intubation": 224385, "extubation": 227194,
    "crrt": 225809, "urinary_catheter": 229351,
}  # fmt: skip
# prone_session, transfer_ct and dialysis_catheter have no verified procedure code:
# display text only. MIMIC-IV has itemid 224270 Dialysis Catheter; it is not added.
# The FHIR export leaves out the `ng_tube` rows until a
# verified SNOMED CT code for the nasogastric tube exists. They stay in the visible tables and the CSV export. The pH check
# of its aspirate (`ng_aspirate_ph`) is exported as any other uncoded observation, by its display text.
# The bedside procedures likewise, until verified codes exist (their imaging reports and results are exported).
FHIR_EXCLUDED_PROCEDURES = frozenset({"ng_tube", "pocus_heart", "pocus_lung", "pleural_tap", "chest_drain", "lumbar_puncture"})

# ---------------------------------------------------------------------------
# Microbiology
# ---------------------------------------------------------------------------

SPECIMEN_CODES: dict[str, list[Code]] = {
    "blood_culture": [_loinc("600-7", "Bacteria identified in Blood by Culture", "web")],
    "sputum_culture": [_loinc("624-7", "Bacteria identified in Sputum by Respiratory culture", "web")],
    "urine_culture": [_loinc("630-4", "Bacteria identified in Urine by Culture", "web")],
}
SPECIMEN_PROCEDURE_CODES: dict[str, list[Code]] = {}  # SNOMED CT only, dropped for v1: the LOINC culture codes stay
SPECIMEN_MIMIC: dict[str, dict[str, int]] = {
    "blood_culture": {"spec_itemid": 70012, "test_itemid": 90201},
    "sputum_culture": {"spec_itemid": 70062, "test_itemid": 90055},
    "urine_culture": {"test_itemid": 90039},
}

ORGANISM_CODES: dict[str, list[Code]] = {}  # SNOMED CT only, dropped for v1: display text
ORGANISM_MIMIC: dict[str, int] = {
    "e_coli": 80002, "k_pneumoniae": 80004, "s_aureus_mssa": 80023, "s_aureus_mrsa": 80023,
    "s_pneumoniae": 80076, "p_aeruginosa": 80026, "e_faecalis": 80172, "h_influenzae": 80198,
    "b_fragilis": 80121,
}  # fmt: skip

# ---------------------------------------------------------------------------
# Imaging
# ---------------------------------------------------------------------------

CHEST_XRAY_CODES: list[Code] = [
    _loinc("36589-0", "Portable XR Chest AP single view", "web"),
]


# Display names for order keys that are panels rather than single items.
# Text only: no verified panel codes.
ORDER_PANEL_NAMES: dict[str, str] = {
    "u_and_e": "Urea and electrolytes",
    "lft": "Liver function tests",
    "bone": "Bone profile",
    "magnesium": "Magnesium",
    "glucose_lab": "Glucose (laboratory)",
    "crp": "C-reactive protein",
    "fbc": "Full blood count",
    "coag": "Coagulation screen",
    # the calcium checks of regional citrate
    "ionised_calcium": "Ionised calcium (blood gas)",
    "postfilter_calcium": "Post-filter ionised calcium (CRRT circuit)",
    "total_calcium": "Calcium (total, uncorrected)",
    "vancomycin": "Vancomycin level",
    "triglycerides": "Triglycerides",
    "pleural_fluid_ph": "Pleural fluid pH (blood gas analyser)",
    "pleural_fluid_chemistry": "Pleural fluid protein, LDH and glucose",
    "pleural_fluid_cells": "Pleural fluid appearance and cell count",
    "serum_ldh_protein": "Serum LDH and total protein",
    "csf_cells": "CSF cell count",
    "csf_chemistry": "CSF protein and glucose",
    "csf_viral_pcr": "CSF viral PCR",
    "blood_film": "Blood film",
    "ecg_12_lead": "12-lead ECG",
    "haemolysis_screen": "Haemolysis screen (LDH, haptoglobin, reticulocytes)",
    "pocus_heart": "Point-of-care echocardiography (focused)",
    "pocus_lung": "Point-of-care lung ultrasound",
    "blood_gas": "Blood gas",
    "blood_gas_arterial": "Arterial blood gas",
    "blood_gas_venous": "Venous blood gas",
    "cxr": "Chest X-ray",
    # CT scans
    "ct_head": "CT head",
    "ct_chest": "CT chest",
    "ct_abdomen_pelvis": "CT abdomen and pelvis",
}


def order_name(order_type: str | None, key: str | None) -> str | None:
    """Display name for an order key: a panel, a single item, a culture or an imaging study."""
    from synthicu.items import ITEMS, SPECIMENS

    if key is None:
        return None
    if key in ORDER_PANEL_NAMES:
        return ORDER_PANEL_NAMES[key]
    if key in ITEMS:
        return ITEMS[key].name
    if key in SPECIMENS:
        return SPECIMENS[key]
    if order_type == "imaging" and is_chest_xray(key):
        return "Chest X-ray"
    if order_type == "gas":
        return "Blood gas"
    return key.replace("_", " ")


def is_chest_xray(modality: str | None) -> bool:
    m = (modality or "").lower().replace("-", "_").replace(" ", "_")
    return m in {"cxr", "xr_chest", "chest_xray", "chest_x_ray", "portable_cxr"} or ("chest" in m and "x" in m)


def gas_codes(item_key: str, sample_type: str | None) -> list[Code]:
    """Verified codes for a blood gas analyte given the charted sample type."""
    if item_key in GAS_CODES_BY_SAMPLE:
        st = (sample_type or "unknown").lower()
        code = GAS_CODES_BY_SAMPLE[item_key].get(st if st in ("arterial", "venous") else "unknown")
        return [code] if code is not None else []
    return list(ITEM_CODES.get(item_key, []))


def item_codes(item_key: str) -> list[Code]:
    """Every verified code for an item (for gases: the arterial and venous variants)."""
    out = list(ITEM_CODES.get(item_key, []))
    for code in GAS_CODES_BY_SAMPLE.get(item_key, {}).values():
        if code is not None and code not in out:
            out.append(code)
    return out


def condition_codes(condition_key: str, comorbidities: list[str] | tuple[str, ...] = ()) -> list[Code]:
    if condition_key == "dka":
        for kind in ("t1dm", "t2dm"):
            if kind in comorbidities:
                return list(DKA_CODES_BY_TYPE[kind])
        return []
    return list(CONDITION_CODES.get(condition_key, []))


def codings(codes: list[Code]) -> list[dict]:
    return [c.coding() for c in codes]


def describe(codes: list[Code]) -> list[dict]:
    """Codes as plain dicts for tool output: {system_name, system, code, display}."""
    return [{"system": SYSTEM_NAMES.get(c.system, c.system), "code": c.code, "display": c.display} for c in codes]
