"""Table schemas shared by every module.

Every visible table has the COMMON columns.
All timestamps are tz-naive pandas datetimes that mean UTC.
"""

from __future__ import annotations

import pandas as pd

TS = "datetime64[ns]"

STATUSES = ("preliminary", "final", "amended", "corrected", "entered_in_error", "cancelled")
INVALID_STATUSES = ("entered_in_error", "cancelled")

COMMON: dict[str, str] = {
    "row_id": "string",
    "stay_id": "string",
    "event_time": TS,
    "available_time": TS,
    "status": "string",
    "supersedes_row_id": "string",
}

# Table-specific columns. List-valued fields are semicolon-separated strings.
SPECIFIC: dict[str, dict[str, str]] = {
    "patients": {
        "patient_id": "string",
        "sex": "string",  # "male" | "female"
        "age_years": "Int64",
        "height_cm": "float64",
        "comorbidities": "string",  # keys from items.CONDITIONS, ";"-separated
        "premorbid_creatinine_umol_l": "float64",
        "premorbid_creatinine_date": TS,
    },
    "admissions": {
        "admit_source": "string",  # "ED" | "ward" | "theatre"
        "admit_time": TS,
    },
    "discharges": {
        "discharge_status": "string",  # "alive" | "died"
    },
    "chart_events": {
        "item_key": "string",
        "value_num": "float64",
        "value_text": "string",
        "unit": "string",
        "source": "string",  # "monitor" | "nurse" | "device" | "doctor"
        "comment": "string",
    },
    "lab_results": {
        "specimen_id": "string",
        "item_key": "string",
        "value_num": "float64",
        "value_text": "string",
        "unit": "string",
        "ref_low": "float64",
        "ref_high": "float64",
        "abnormal_flag": "string",  # "H" | "L" | ""
        "comment": "string",
    },
    "orders": {
        "order_type": "string",  # "lab" | "gas" | "micro" | "imaging" | "ecg"
        "order_key": "string",
        "specimen_id": "string",
        "collect_time": TS,
        "result_time": TS,
        "cancelled_time": TS,
    },
    "micro_results": {
        "specimen_id": "string",
        "specimen_type": "string",
        "stage": "string",  # "gram" | "identification" | "susceptibility" | "final"
        "organism_key": "string",
        "susceptibilities": "string",  # "drug:S;drug:R"
        "value_text": "string",
        "comment": "string",
    },
    "imaging_reports": {
        "modality": "string",
        "text": "string",
        "coded_findings": "string",  # ";"-separated keys
    },
    "medication_administrations": {
        "drug_key": "string",
        "route": "string",
        "dose": "float64",
        "dose_unit": "string",
        "rate": "float64",
        "rate_unit": "string",
        "weight_used_kg": "float64",
        "start_time": TS,
        "end_time": TS,
    },
    "fluid_io": {
        "direction": "string",  # "in" | "out"
        "category": "string",  # items.FLUID_CATEGORIES
        "volume_ml": "float64",
        "period_start": TS,  # event_time is the period end
    },
    "procedures": {
        "procedure_key": "string",
        "start_time": TS,
        "end_time": TS,
        "laterality": "string",  # "left" | "right" | null: the side, charted with the row
    },
    "conditions": {
        "condition_key": "string",
        "onset_time": TS,
        "clinical_status": "string",  # "active" | "resolved"
        "verification": "string",  # "working" | "confirmed"
    },
    "notes": {
        "note_type": "string",  # "admission" | "ward_round" | "nursing_shift" | "procedure" | "discharge"
        "author_role": "string",
        "text": "string",
    },
    "prescriptions": {
        "drug_key": "string", "kind": "string", "route": "string",
        "dose": "float64", "dose_unit": "string", "interval_h": "float64",
        "max_per_24h": "float64", "max_unit": "string", "lockout_min": "float64",
        "rate_min": "float64", "rate_max": "float64", "rate_unit": "string",
        "weight_kg": "float64", "preparation": "string", "conc_value": "float64", "conc_unit": "string",
        "additive_drug_key": "string", "additive_dose": "float64", "additive_unit": "string",
        "target": "string", "indication": "string", "protocol_key": "string",
        "start_time": TS, "planned_end_time": TS, "stop_time": TS, "stop_reason": "string",
        "replaces_row_id": "string",
        "schedule": "string",  # regular only: "round" or "own_clock"
        # protocol "spo2_target" only (the oxygen prescription); empty on a comfort-care order
        "target_low": "float64", "target_high": "float64", "target_unit": "string",
    },
    "prescription_holds": {
        "prescription_id": "string", "start_time": TS, "end_time": TS, "reason": "string",
    },
    # A due dose of a regular course that was not given, with the reason charted.
    "dose_omissions": {
        "prescription_id": "string", "due_time": TS, "omission_code": "string", "hold_id": "string",
    },
    # Drug allergy labels as the chart records them. One row for each
    # label, or one of no known drug allergies; a confirmation by the pharmacist supersedes the clerking row.
    "allergies": {
        "allergy_key": "string",  # ALLERGY_KEYS
        "reaction": "string",  # ALLERGY_REACTIONS; empty for no known drug allergies
        "criticality": "string",  # "non_severe" (every v1 label); empty for no known drug allergies
        "verification": "string",  # "unconfirmed" at clerking, "confirmed" by the pharmacist
        "recorder_role": "string",  # "doctor" (the clerking) or "pharmacist"
    },
    # Usual medicines: the patient's regular medicines before the
    # admission as the chart records them. One row for each medicine, or one of no regular medicines; the pharmacist's
    # reconciliation supersedes each clerking row and adds a medicine that the clerking missed.
    "usual_medicines": {
        "medicine_key": "string",  # USUAL_MEDICINE_KEYS
        "dose": "float64",
        "dose_unit": "string",  # USUAL_MEDICINE_UNITS
        "route": "string",  # USUAL_MEDICINE_ROUTES
        "frequency": "string",  # USUAL_MEDICINE_FREQUENCIES
        "time_of_day": "string",  # a clock time (HH:MM) for a basal insulin, else empty
        "indication": "string",  # USUAL_MEDICINE_INDICATIONS
        "verification": "string",  # "unconfirmed" at clerking, "confirmed" by the pharmacist
        "recorder_role": "string",  # "doctor" (the clerking) or "pharmacist"
        "icu_plan": "string",  # USUAL_MEDICINE_ICU_PLANS, the ICU team's decision at the review, else empty
    },
}

SPECIFIC["medication_administrations"]["prescription_id"] = "string"
SPECIFIC["medication_administrations"]["due_time"] = TS  # regular givings only: the due dose given
PRESCRIPTION_SCHEDULES = ("round", "own_clock")
PRESCRIPTION_PROTOCOLS = ("vriii_unit", "spo2_target", "crrt")  # crrt: the filter prescription  # `protocol_key` (spo2_target: the oxygen prescription)
# Recognised omission codes.

OMISSION_CODES = ("away", "withheld_prescriber", "withheld_nurse", "unavailable", "refused", "asleep",
                  "route_unavailable", "nil_by_mouth", "enteral_not_tolerated", "other", "given_as_once",
                  "self_administered", "on_pass")

PRESCRIPTION_KINDS = ("regular", "prn", "once", "infusion", "protocol", "pca")
PRESCRIPTION_STOP_REASONS = ("course_complete", "changed", "not_needed", "infusion_off", "no_longer_ventilated",
                             "end_of_life", "transferred", "died", "given", "comfort_care",
                             "suspected_hit")  # the last: a filter circuit stopped for a suspected HIT
PRESCRIPTION_HOLD_REASONS = ("platelets_low", "inr_high", "epidural_removal", "allergy",  # allergy: a drug-allergy label found at a giving
                             "anastomotic_leak")
ALLERGY_KEYS = ("penicillin", "sulfonamide", "no_known_drug_allergies")
ALLERGY_REACTIONS = ("rash_not_immediate",)
ALLERGY_CRITICALITIES = ("non_severe",)
ALLERGY_VERIFICATIONS = ("unconfirmed", "confirmed")
ALLERGY_RECORDERS = ("doctor", "pharmacist")
# Usual medicines: the 32 medicines of the list and the row of no regular medicines
USUAL_MEDICINE_KEYS = ("amlodipine", "ramipril", "lisinopril", "losartan", "indapamide", "bendroflumethiazide", "doxazosin",
                       "bisoprolol", "furosemide_oral", "spironolactone", "sacubitril_valsartan", "dapagliflozin", "metformin",
                       "gliclazide", "sitagliptin", "empagliflozin", "insulin_glargine", "insulin_degludec", "insulin_aspart",
                       "atorvastatin", "tiotropium", "beclometasone_formoterol", "salbutamol", "carbocisteine", "prednisolone",
                       "methotrexate", "folic_acid", "azathioprine", "adalimumab", "alfacalcidol", "sevelamer", "omeprazole",
                       "no_regular_medicines")
USUAL_MEDICINE_UNITS = ("mg", "microgram", "unit", "puff")
USUAL_MEDICINE_ROUTES = ("oral", "inhaled", "subcutaneous")
USUAL_MEDICINE_FREQUENCIES = ("once_daily", "twice_daily", "three_times_daily", "once_weekly", "every_2_weeks", "at_night",
                              "with_meals", "as_needed")
USUAL_MEDICINE_INDICATIONS = ("hypertension", "t1dm", "t2dm", "ckd", "copd", "heart_failure", "immunosuppression",
                              "prednisolone", "other")
USUAL_MEDICINE_ICU_PLANS = ("continued", "withheld_icu_stay", "restart_on_review")  # the ICU plan at the review; restart_on_review: a gated medicine held for its reviews

LATERALITIES = ("left", "right")  # procedures.laterality

VISIBLE_TABLES: tuple[str, ...] = tuple(SPECIFIC)

# Datetime columns, other than event_time and available_time, that may hold information
# about the future. The view masks any value after T to NaT. An early dose falls due after it is
# given, so its due time is hidden until it passes.
FUTURE_MASK: dict[str, list[str]] = {
    "orders": ["collect_time", "result_time", "cancelled_time"],
    "medication_administrations": ["end_time", "due_time"],
    "procedures": ["end_time"],
    "prescriptions": ["stop_time"],
    "prescription_holds": ["end_time"],
}

ORACLE_SCHEMA: dict[str, dict[str, str]] = {
    "oracle_params": {"stay_id": "string", "script": "string", "params_json": "string"},
    "oracle_latent": {
        "stay_id": "string",
        "time": TS,
        "I": "float64",
        "C": "float64",
        "R": "float64",
        "K": "float64",
        "P": "float64",
        "N": "float64",
        "M": "float64",
        "phase": "string",  # "early" | "peak" | "recovery" | "deterioration" | "end_of_life"
    },
    "oracle_truth": {"stay_id": "string", "time": TS, "item_key": "string", "value": "float64"},
    "oracle_mess": {
        "mess_id": "string",
        "stay_id": "string",
        "mess_type": "string",
        "table": "string",
        "row_ids": "string",
        "true_value": "float64",
        "charted_value": "float64",
        "flagged_in_chart": "boolean",
        "detail": "string",
    },
    "oracle_outcome": {
        "stay_id": "string",
        "script": "string",
        "outcome": "string",  # "survived" | "died"
        "outcome_time": TS,
        "cause": "string",
    },
    # the hidden decision trace: each review of a monitoring
    # sample and each respiratory decision on a gas, with the sample it was tied to and the result it read
    "oracle_decisions": {
        "stay_id": "string",
        "time": TS,
        "decision": "string",
        "tied_to": TS,
        "evidence_item": "string",
        "evidence_sampled": TS,
        "evidence_available": TS,
        "decision_outcome": "string",
    },
}


def columns(table: str) -> list[str]:
    if table in SPECIFIC:
        return list(COMMON) + list(SPECIFIC[table])
    if table in ORACLE_SCHEMA:
        return list(ORACLE_SCHEMA[table])
    raise KeyError(table)


def dtypes(table: str) -> dict[str, str]:
    if table in SPECIFIC:
        return {**COMMON, **SPECIFIC[table]}
    return dict(ORACLE_SCHEMA[table])


def empty(table: str) -> pd.DataFrame:
    return coerce(table, pd.DataFrame(columns=columns(table)))


def coerce(table: str, df: pd.DataFrame) -> pd.DataFrame:
    """Add missing columns, order them, cast dtypes. Unknown columns are an error."""
    want = dtypes(table)
    extra = set(df.columns) - set(want)
    if extra:
        raise ValueError(f"{table}: unknown columns {sorted(extra)}")
    out = df.copy()
    for col in want:
        if col not in out.columns:
            out[col] = pd.NA
    out = out[list(want)]
    for col, dt in want.items():
        if dt == TS:
            out[col] = pd.to_datetime(out[col], errors="raise")
            if getattr(out[col].dt, "tz", None) is not None:
                raise ValueError(f"{table}.{col}: timestamps must be tz-naive UTC")
            out[col] = out[col].astype("datetime64[ns]")
        elif dt == "float64":
            # pandas 3: astype("float64") rejects pd.NA in object columns; to_numeric maps it to NaN.
            out[col] = pd.to_numeric(out[col], errors="raise").astype("float64")
        else:
            out[col] = out[col].astype(dt)
    return out.reset_index(drop=True)
