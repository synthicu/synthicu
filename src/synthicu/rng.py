"""Seed derivation. One master seed; a stable seed per stay; independent named streams per stay."""

from __future__ import annotations

import hashlib

import numpy as np

STREAMS = (
    "baseline",
    "drivers",
    "physiology_noise",
    "protocol_jitter",
    "charting",
    "mess",
    "notes",
    "charting_pattern",
    "team_plan",
    "pressure_watch",
    "respiratory_plan",
    "care_plan",
    "bedside_course",
    "general_plan",
    "general_course",
    "glucose_course",
    "breathing_trial",
    "late_illness",
    "patient_traits",
    "prescribing",
    "rounds",
    "oxygen_target",
    "substrate",
    "electrolyte_course",
    "electrolyte_care",
    "thromboprophylaxis",
    "medicine_chart",
    "renal_replacement",
    "vancomycin",
    "clot_lapse",
    "meals",
    "potassium_rrt",
    "antibiotic_choice",
    "anticoagulation",
    "late_meals",
    "turnaround",
    "arterial_line",
    "culture_growth",
    "antibiotic_timing",
    "refeeding_markers",
    "triglycerides",
    "levofloxacin_susceptibility",
    "allergy",
    "paracetamol_room_wait",
    "late_results",
    "note_times",
    "cxr_wording",
    "prescription_stop_lag",
    "bp_shape",
    "induction",
    "usual_medicines",
    "output_noise",
    "poc_interval",
    "first_dose_lag",
    "line_removal",
    "norad_step",
    "prone_handover",
    "prone_decision",
    "restart_reviews",
    "mg_tail",
    "neuro_variety",
    "feed_steps",
    "bolus_duration",
    "condition_documentation",
    "kidney_plan",
    "drug_history_tail",
    "restart_dose_wait",
    "venous_access",
    "line_check",
    "hc_room_wait",
    "past_history",
    "ng_tube",
    "urine_var",
    "fluid_plan",
    "norad_wean",
    "circ_plan",
    "nutrition",
    "transfusion",
    "kidney_course",
    "dka_course",
    "sedation_plan",
    "vent_settings",
    "weaning",
    "analgesia",
    "artefact_response",
    "end_of_life",
    "family_meetings",
    "arrests",
    "ecmo_referral",
    "late_infection",
    "procedure_plan",
    "procedure_course",
    "note_style",
    "note_text",
    "note_schedule",
    "note_slips",
    "late_entry_acute",
    "haemolysis_repeat",
    "chest_films",
    "tracheostomy_list",
    "cultures_r4",
    "feed_restart",
    "weight_basis",
    "ward_lines",
    "cannulas",
    "note_arrest",
    "death_verification",
    "procedure_times",
    "line_sites",
    "catheter_removal",
    "arrest_gas",
    "family_roster",
    "surgical_drains",
    "withdrawal_lead_in",
    "deterioration_review",
    "decannulation_steps",
    "survivor_talks",
    "ards_volume",
    "tracheostomy_care",
    "crrt_net",
    "diet",
    "postop_bundle",
    "trach_discharge",
    "dic_workup",
    "ecg",
    "driver_dose",
    "blocker_offset",
    "pneumothorax_rise",
    "first_drink",
    "deep_low_recheck",
    "rsi_block",
)


def derive_seed(*parts: object) -> int:
    """Stable 64-bit seed from parts with a stable str(), such as strings and integers (independent of Python's hash randomisation)."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def stream(master_seed: int, stay_index: int, name: str) -> np.random.Generator:
    """Independent generator for one named stream of one stay."""
    if name not in STREAMS:
        raise ValueError(f"unknown stream {name!r}; add it to STREAMS")
    return np.random.Generator(np.random.PCG64(derive_seed(master_seed, stay_index, name)))


def substream(parent_seed: int, *parts: object) -> np.random.Generator:
    """Further split, for components that need their own draws inside a stream."""
    return np.random.Generator(np.random.PCG64(derive_seed(parent_seed, *parts)))


def weighted_key(gen: np.random.Generator, weights: dict) -> str:
    """One key of `weights`, drawn with its weight. The keys are taken in sorted order, so the draw does
    not depend on the order of the dict: a configuration read back from a manifest, which stores its keys
    sorted, gives the same stay as the original configuration."""
    keys = sorted(weights)
    p = np.array([weights[k] for k in keys], dtype=float)
    return keys[int(gen.choice(len(keys), p=p / p.sum()))]
