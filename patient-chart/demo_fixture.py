"""Wholly invented, isolated UI demonstration records; never a cohort generator.

These values are hand-authored solely to exercise chart controls and availability
boundaries. They are not clinical examples, reviewed records or reference answers.
"""
from chart_data import CONTRACT

DEMO_CUTOFF = "2025-01-15T10:00:00Z"
DEMO_LATE_CUTOFF = "2025-01-15T18:00:00Z"
DEMO_STAY = "DEMO-STAY-001"
SECOND_STAY = "DEMO-STAY-002"


def make_demo_tables():
    tables = {key: [] for key in CONTRACT}

    def add(table, row_id, event="2025-01-15T00:00:00Z", available=None, stay=DEMO_STAY, **fields):
        row = {key: None for key in CONTRACT[table]}
        row.update(row_id=row_id, stay_id=stay, event_time=event,
                   available_time=available or event, status="final")
        row.update(fields)
        tables[table].append(row)
        return row

    add("patients", "demo-person-1", patient_id="DEMO-PERSON-001", sex="male", age_years=61,
        height_cm=174.0, comorbidities="demonstration_record", premorbid_creatinine_umol_l=82.0,
        premorbid_creatinine_date="2024-12-01T08:00:00Z")
    add("admissions", "demo-admission-1", admit_source="ED", admit_time="2025-01-15T00:00:00Z")
    add("patients", "demo-person-2", event="2025-01-15T02:00:00Z", stay=SECOND_STAY,
        patient_id="DEMO-PERSON-002", sex="female", age_years=44, height_cm=162.0,
        comorbidities=None, premorbid_creatinine_umol_l=None, premorbid_creatinine_date=None)
    add("admissions", "demo-admission-2", event="2025-01-15T02:00:00Z", stay=SECOND_STAY,
        admit_source="ward", admit_time="2025-01-15T02:00:00Z")

    measurements = [
        ("heart_rate", "bpm", [98, 100, 102, 96, 95, 91, 93, 90, 92, 88]),
        ("map", "mmHg", [72, 70, 71, 73, 76, 74, 77, 78, 75, 76]),
        ("systolic_bp", "mmHg", [108, 106, 110, 112, 115, 116, 118, 117, 116, 120]),
        ("diastolic_bp", "mmHg", [58, 59, 60, 61, 62, 60, 62, 64, 60, 61]),
        ("respiratory_rate", "/min", [22, 21, 22, 20, 20, 19, 20, 18, 19, 18]),
        ("spo2", "%", [95, 96, 96, 97, 96, 97, 97, 98, 97, 97]),
        ("temperature", "°C", [37.5, 37.4, 37.5, 37.6, 37.4, 37.3, 37.4, 37.3, 37.2, 37.2]),
        ("fio2", "%", [35, 35, 35, 35, 30, 30, 30, 30, 30, 30]),
        ("peep", "cmH₂O", [5, 5, 5, 5, 5, 5, 5, 5, 5, 5]),
    ]
    for item, unit, values in measurements:
        for index, number in enumerate(values, start=1):
            if item == "temperature" and index in (4, 7):
                continue  # Honest gaps exercise the flowsheet.
            event = f"2025-01-15T{index:02d}:00:00Z"
            add("chart_events", f"demo-{item}-{index}", event=event, item_key=item,
                value_num=float(number), unit=unit, source="monitor", comment="Invented UI demonstration measurement.")
    add("chart_events", "demo-support-1", event="2025-01-15T06:00:00Z",
        item_key="respiratory_support", value_text="Recorded demonstration support", source="nurse")
    add("chart_events", "demo-gcs-1", event="2025-01-15T09:00:00Z", item_key="gcs", value_num=15.0,
        source="nurse", comment="Source-style observation; not a newly calculated score.")
    add("chart_events", "demo-glucose-1", event="2025-01-15T09:00:00Z", item_key="blood_glucose",
        value_num=6.4, unit="mmol/L", source="nurse")
    add("chart_events", "demo-second-hr", event="2025-01-15T09:00:00Z", stay=SECOND_STAY,
        item_key="heart_rate", value_num=76.0, unit="bpm", source="monitor")
    add("chart_events", "demo-future-observation", event="2025-01-15T14:00:00Z", item_key="heart_rate",
        value_num=86.0, unit="bpm", source="monitor", comment="FUTURE_OBSERVATION_SENTINEL")

    add("orders", "demo-order-lab", event="2025-01-15T05:00:00Z", order_type="lab",
        order_key="blood_chemistry", specimen_id="demo-specimen-lab", collect_time="2025-01-15T05:30:00Z",
        result_time="2025-01-15T06:30:00Z")
    lab_values = [("sodium", 139, "mmol/L", 135, 145), ("potassium", 4.1, "mmol/L", 3.5, 5.0),
                  ("creatinine", 94, "µmol/L", 60, 110), ("haemoglobin", 108, "g/L", 120, 170),
                  ("white_cell_count", 12.4, "10^9/L", 4, 11), ("platelets", 188, "10^9/L", 150, 400)]
    for key, value, unit, low, high in lab_values:
        add("lab_results", f"demo-lab-{key}", event="2025-01-15T05:30:00Z", available="2025-01-15T06:30:00Z",
            specimen_id="demo-specimen-lab", item_key=key, value_num=float(value), unit=unit,
            ref_low=float(low), ref_high=float(high), abnormal_flag="L" if value < low else "H" if value > high else "")
    add("lab_results", "demo-creatinine-earlier", event="2025-01-15T00:30:00Z", available="2025-01-15T01:30:00Z",
        specimen_id="demo-specimen-arrival", item_key="creatinine", value_num=101.0, unit="µmol/L", ref_low=60.0, ref_high=110.0)
    add("orders", "demo-order-pending", event="2025-01-15T09:00:00Z", order_type="lab", order_key="repeat_chemistry",
        specimen_id="demo-specimen-future", collect_time="2025-01-15T11:00:00Z", result_time="2025-01-15T14:00:00Z")
    add("lab_results", "demo-lab-future", event="2025-01-15T11:00:00Z", available="2025-01-15T14:00:00Z",
        specimen_id="demo-specimen-future", item_key="creatinine", value_num=89.0, unit="µmol/L", comment="FUTURE_LAB_SENTINEL")
    add("orders", "demo-order-cancel", event="2025-01-15T09:15:00Z", status="cancelled", order_type="gas",
        order_key="repeat_gas", cancelled_time="2025-01-15T15:00:00Z")

    add("orders", "demo-order-micro", event="2025-01-15T04:00:00Z", order_type="micro", order_key="blood_culture",
        specimen_id="demo-specimen-micro", collect_time="2025-01-15T04:15:00Z", result_time="2025-01-15T17:00:00Z")
    add("micro_results", "demo-micro-gram", event="2025-01-15T04:15:00Z", available="2025-01-15T09:00:00Z",
        specimen_id="demo-specimen-micro", specimen_type="blood", stage="gram", status="preliminary",
        value_text="Demonstration preliminary microscopy recorded. Identification not yet reported.")
    add("micro_results", "demo-micro-identification", event="2025-01-15T04:15:00Z", available="2025-01-15T13:00:00Z",
        specimen_id="demo-specimen-micro", specimen_type="blood", stage="identification", status="preliminary",
        organism_key="DEMO_ORGANISM_ONLY", value_text="FUTURE_ORGANISM_SENTINEL — invented organism label for UI behaviour.")
    add("micro_results", "demo-micro-susceptibility", event="2025-01-15T04:15:00Z", available="2025-01-15T17:00:00Z",
        specimen_id="demo-specimen-micro", specimen_type="blood", stage="susceptibility", organism_key="DEMO_ORGANISM_ONLY",
        susceptibilities="demo_agent_a:S;demo_agent_b:R", value_text="FUTURE_SUSCEPTIBILITY_SENTINEL — invented UI-only entries.")
    add("orders", "demo-order-urine", event="2025-01-15T08:00:00Z", order_type="micro", order_key="urine_culture",
        specimen_id="demo-specimen-urine", collect_time="2025-01-15T08:20:00Z")

    add("orders", "demo-order-image", event="2025-01-15T02:00:00Z", order_type="imaging", order_key="chest_radiograph",
        result_time="2025-01-15T03:30:00Z")
    add("imaging_reports", "demo-image-1", event="2025-01-15T03:00:00Z", available="2025-01-15T03:30:00Z", modality="radiograph",
        text="Invented UI report. This demonstration text has not undergone clinical review. No image file or reliable order identifier is supplied.",
        coded_findings="demonstration_only")
    add("orders", "demo-order-image-pending", event="2025-01-15T09:30:00Z", order_type="imaging", order_key="abdominal_ultrasound")

    add("medication_administrations", "demo-med-antimicrobial", event="2025-01-15T06:00:00Z", drug_key="ceftriaxone", route="IV",
        dose=2.0, dose_unit="g", start_time="2025-01-15T06:00:00Z", end_time="2025-01-15T06:30:00Z")
    add("medication_administrations", "demo-med-steroid", event="2025-01-15T08:00:00Z", drug_key="hydrocortisone", route="IV",
        dose=50.0, dose_unit="mg", start_time="2025-01-15T08:00:00Z", end_time="2025-01-15T08:05:00Z")
    add("medication_administrations", "demo-med-infusion", event="2025-01-15T06:00:00Z", drug_key="demonstration_infusion", route="IV",
        dose=80.0, dose_unit="mg", rate=10.0, rate_unit="mg/h", start_time="2025-01-15T06:00:00Z", end_time="2025-01-15T14:00:00Z")
    add("medication_administrations", "demo-med-second", event="2025-01-15T08:00:00Z", stay=SECOND_STAY,
        drug_key="paracetamol", route="oral", dose=1.0, dose_unit="g", start_time="2025-01-15T08:00:00Z")

    for hour in range(1, 11):
        start = f"2025-01-15T{hour-1:02d}:00:00Z"
        end = f"2025-01-15T{hour:02d}:00:00Z"
        add("fluid_io", f"demo-fluid-in-{hour}", event=end, direction="in", category="iv_fluid", volume_ml=75.0, period_start=start)
        if hour != 4:  # Missing output documentation is not zero output.
            add("fluid_io", f"demo-fluid-out-{hour}", event=end, direction="out", category="urine", volume_ml=float(40 + hour * 2), period_start=start)
    add("fluid_io", "demo-fluid-enteral", event="2025-01-15T09:00:00Z", direction="in", category="enteral", volume_ml=120.0, period_start="2025-01-15T08:00:00Z")
    add("fluid_io", "demo-fluid-drain-zero", event="2025-01-15T09:00:00Z", direction="out", category="drain", volume_ml=0.0, period_start="2025-01-15T08:00:00Z")
    add("fluid_io", "demo-fluid-missing", event="2025-01-15T10:00:00Z", direction="out", category="drain", volume_ml=None, period_start="2025-01-15T09:00:00Z")

    add("procedures", "demo-procedure-1", event="2025-01-15T01:00:00Z", procedure_key="arterial_line_procedure",
        start_time="2025-01-15T01:00:00Z", end_time="2025-01-15T01:20:00Z")
    add("procedures", "demo-procedure-2", event="2025-01-15T01:30:00Z", procedure_key="airway_procedure",
        start_time="2025-01-15T01:30:00Z", end_time="2025-01-15T16:00:00Z")
    add("conditions", "demo-condition-1", event="2025-01-15T00:20:00Z", condition_key="demonstration_recorded_problem",
        onset_time="2025-01-15T00:00:00Z", clinical_status="active", verification="working")

    add("notes", "demo-note-admission", event="2025-01-15T00:45:00Z", available="2025-01-15T01:00:00Z",
        note_type="admission", author_role="doctor", text="Invented demonstration admission note.\n\nThis is an isolated user-interface fixture. All measurements and narrative were written solely to exercise the chart. They are not existing synthetic cohort records and have not been clinically reviewed.\n\nThe chart preserves source values and documentation timing. No automated summary or clinical recommendation is supplied.")
    add("notes", "demo-note-round-1", event="2025-01-15T08:30:00Z", available="2025-01-15T09:00:00Z",
        note_type="ward_round", author_role="doctor", text="Invented morning ward-round note, original available version.\n\nDemonstration chart reviewed for interface navigation. The original text remains available in the version history when a later correction becomes available.\n\nNo treatment interpretation should be inferred from these dummy entries.")
    add("notes", "demo-note-round-2", event="2025-01-15T08:30:00Z", available="2025-01-15T12:00:00Z", status="corrected",
        supersedes_row_id="demo-note-round-1", note_type="ward_round", author_role="doctor",
        text="FUTURE_NOTE_AMENDMENT_SENTINEL — invented corrected ward-round note. This correction becomes visible at 12:00 UTC, while its clinical event time remains 08:30 UTC. The earlier version is retained in history.")
    add("notes", "demo-note-nurse", event="2025-01-15T09:00:00Z", available="2025-01-15T09:10:00Z", note_type="nursing_shift", author_role="nurse",
        text="Invented nursing documentation. The fluid screen intentionally contains a gap, a documented zero and a missing volume to exercise distinct presentation states.\n\nThe running demonstration infusion has no known stop time at the selected early cutoff.")
    add("notes", "demo-note-procedure", event="2025-01-15T01:20:00Z", available="2025-01-15T02:00:00Z", note_type="procedure", author_role="doctor",
        text="Invented procedure note. No device site or reliable active-device state is supplied by this fixture contract.")
    add("notes", "demo-note-family", event="2025-01-15T09:15:00Z", available="2025-01-15T09:20:00Z", note_type="family_communication", author_role="nurse",
        text="Invented family-communication note. This non-contactable demonstration does not contain any real relative, address, telephone number or national identifier.")
    add("notes", "demo-note-second", event="2025-01-15T08:00:00Z", stay=SECOND_STAY, note_type="progress", author_role="doctor",
        text="Second invented demonstration record. Most sections intentionally have no documented rows. Missing records must not be interpreted as normal findings or absence of disease.")
    add("discharges", "demo-discharge-future", event="2025-01-16T12:00:00Z", discharge_status="alive")
    return tables
