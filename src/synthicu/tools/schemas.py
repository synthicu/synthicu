"""JSON schemas for the agent tools.

Every tool answers from the episode's view of one ICU stay at the clock time as_of (T).
Time arguments may narrow a window but never move past T. The descriptions are the agent's only
documentation, so they state the time rules and defaults plainly.

TOOL_SCHEMAS uses Synthetic Hospital's ToolDefinition shape ({name, description, parameters});
`function_schemas` wraps them in the OpenAI function-calling shape used by /env/reset.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import copy

from synthicu.export.dictionary import NOTE_TYPES

DEFAULT_MAX_ROWS = 24
MAX_ROWS_LIMIT = 5000
DEFAULT_MAX_NOTES = 10
DEFAULT_MAX_SAMPLES = 24
DEFAULT_MAX_ENTRIES = 48
DEFAULT_MAX_RESULTS = 25

SUBMIT_TOOL = "submit_answer"

_START = {
    "type": "string",
    "description": (
        "Window start, ISO 8601 UTC (for example 2150-03-01T08:00:00Z). Default: no lower bound, so everything "
        "visible is included, even entries timed before ICU admission (for example a dose given in the emergency department)."
    ),
}
_END = {
    "type": "string",
    "description": "Window end, ISO 8601 UTC, at or before as_of. Default: as_of. A time after as_of is an error.",
}
_FILTER_ON = {
    "type": "string",
    "enum": ["event_time", "available_time"],
    "description": (
        "Which time the window applies to: event_time (when it was measured, drawn, given or ordered; the default) "
        "or available_time (when it became visible in the chart)."
    ),
}
_HISTORY = {
    "type": "boolean",
    "description": (
        "Also return earlier versions that were amended or corrected, and entries marked entered_in_error or "
        "cancelled. Default false: only the current, valid version of each entry."
    ),
}


def _max(default: int, what: str = "rows per item", fields: str = "n_rows and truncated") -> dict:
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": MAX_ROWS_LIMIT,
        "description": (
            f"Maximum {what} returned; the most recent are kept, and {fields} show what was left out. "
            f"Default {default}."
        ),
    }


def _items(default_desc: str) -> dict:
    return {
        "type": "array",
        "items": {"type": "string"},
        "description": f"Item keys to return (find them with search_items). Default: {default_desc}.",
    }


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    out = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        out["required"] = required
    return out


TIME_RULES = (
    "All data come from the chart as it stood at as_of; nothing recorded later is visible. "
    "Times are ISO 8601 UTC with a trailing Z: event_time (when it happened, was measured or was drawn) and "
    "available_time (when it became visible in the chart). "
    "Each chart row has event_time and available_time; some tools "
    "rename or group them: orders show order_time, holds start_time and end_time, omissions due_time and "
    "charted_at, microbiology collect_time per specimen with both times on each stage."
)

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "get_stay_summary",
        "description": (
            "Patient and stay overview at as_of: sex, age, height, comorbidities, premorbid creatinine when charted, "
            "admission time and source, discharge when it has happened, conditions recorded so far, procedures and "
            "lines, and every current charted estimated and measured weight, oldest first. A procedure row with a charted side carries laterality, left or right; other rows have no such field. The final field, allergies, has status "
            "labels_recorded, no_known_drug_allergies or no_status_recorded_yet (before the clerking is available). "
            "Its rows are the current valid allergy records, with allergy_key, drug_class, reaction, criticality, "
            "verification and recorder_role, opaque row ids and chart times. A no-known-allergies row has null "
            "drug_class, reaction and criticality. pharmacist_confirmed is true only when every current row is "
            "confirmed by a pharmacist; it is false with no rows. A late-found label appears only when the "
            "pharmacist's row becomes available. " + TIME_RULES
        ),
        "parameters": _obj({}),
    },
    {
        "name": "get_vitals",
        "description": (
            "Charted vital signs and observations: heart rate, invasive and non-invasive blood pressure, respiratory "
            "rate, SpO2, temperature, GCS (verbal 'T' with a tube: value_num of the total "
            "then counts 1 for speech, and value_text shows the T), RASS, CAM-ICU, the pain score, weights, the pH of a "
            "nasogastric aspirate and CRRT circuit events (a new circuit's prime, a clot, the 72-hour change, the end). Urine output is in "
            "get_fluid_balance; ventilator and oxygen settings are in get_respiratory_support. Grouped by item, "
            "oldest first, with source (monitor, nurse, device, doctor), status and comments. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "items": _items("all vital-sign and observation items"),
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
                "max_rows": _max(DEFAULT_MAX_ROWS),
            }
        ),
    },
    {
        "name": "get_labs",
        "description": (
            "Laboratory results (chemistry, haematology, coagulation and point-of-care capillary glucose and ketones). "
            "Blood gas analytes are in get_blood_gases. Grouped by item, oldest first. event_time is the draw time and "
            "available_time the result time; rows carry the reference range, an abnormal flag, the specimen id, "
            "status (final, amended, corrected) and laboratory comments such as 'Haemolysed'. A withheld result has "
            "no value_num. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "items": _items("all laboratory items except blood gas analytes"),
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
                "max_rows": _max(DEFAULT_MAX_ROWS),
            }
        ),
    },
    {
        "name": "get_blood_gases",
        "description": (
            "Blood gas samples, one entry per sample with its charted sample type (arterial or venous) and analytes: "
            "pH, PaO2, PaCO2 (kPa), bicarbonate, base excess, lactate, SaO2 and potassium, sodium, glucose and "
            "haemoglobin on the gas. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
                "max_samples": _max(DEFAULT_MAX_SAMPLES, "samples", "n_samples and truncated"),
            }
        ),
    },
    {
        "name": "get_respiratory_support",
        "description": (
            "Charted respiratory support: oxygen device, oxygen flow, FiO2 (a fraction), HFNC flow, PEEP, CPAP, NIV "
            "pressures, pressure support (ps_level), set and measured tidal volume (vt_set, vt_measured), set and total "
            "respiratory rate, ventilation mode and prone position. All items come back, grouped by item, oldest first: "
            "on a long stay pass a start time. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
                "max_rows": _max(DEFAULT_MAX_ROWS),
            }
        ),
    },
    {
        "name": "get_prescriptions",
        "description": (
            "Prescribed medicines and their state at as_of: active, on_hold, stopped, completed "
            "(planned end reached) or not_started. Includes dose, interval, daily maximum, infusion "
            "range, preparation, indication, replacement link and visible holds. A regular prescription "
            "also has its due-dose schedule (round: on the drug round; own_clock: at whole intervals from its "
            "first dose) and its omissions: the due doses not given that were charted by as_of, each with "
            "due_time, omission_code, reason, charted_at and, for a dose withheld in a hold, the hold's id. "
            "It also has due_times: when its course's doses fell due in the 24 h before as_of while it was "
            "active (started, not stopped, planned end not reached), whether or not they were given or charted "
            "as missed; and, on the prescription active or on hold at as_of, next_due_time: the first due time after as_of (null before the "
            "course's first dose, if the dose would fall at or after the planned end or if none falls in the 48 h after as_of). "
            "An oxygen prescription has its SpO2 target range in the text of target. Intended start, planned end and next due time may be after as_of; actual "
            "stops, stop reasons and hold ends remain hidden until they happen. Ordered active, on_hold, stopped, completed, not_started, then by "
            "drug display name. Windows select authoring event_time or available_time; they do not "
            "move the state clock. " + TIME_RULES
        ),
        "parameters": _obj({
            "start": _START, "end": _END, "filter_on": _FILTER_ON,
            "history": {"type": "boolean", "description": "Include stopped and completed prescriptions. Default false. "
                        "Correction history and invalid rows remain excluded."},
            "drug": {"type": "string", "description": "One exact drug key. Default: all prescriptions."},
        }),
    },
    {
        "name": "get_infusions",
        "description": (
            "Continuous infusions (vasopressors, inotropes, sedation, insulin, glucose 10%, enteral feed, and any fluid "
            "run at a rate without a set volume) as constant-rate segments with rate, rate unit and the weight used for "
            "per-kg rates and the public prescription_id. A rate change ends one "
            "segment and starts the next. end_time is null while a segment is still running at as_of. An event-time "
            "window selects segments that overlap it. With filter_on=available_time, the window selects when the row "
            "became visible. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "drugs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Drug keys to return (find them with search_items). Default: all infusions.",
                },
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
            }
        ),
    },
    {
        "name": "get_medications",
        "description": (
            "Intermittent doses and boluses (antibiotics, steroids, anticoagulants, electrolytes, fluid boluses, "
            "blood products and others) with dose, unit, route, administration times and public prescription_id. A dose of a "
            "regular prescription has due_time, when it fell due, once that time is at or before as_of, and timing: early "
            "(given before it fell due), on_time (up to 60 minutes after) or late; timing is null on the first dose of "
            "a course, which starts its clock. A giving has running=true and end_time=null while its end is not "
            "visible at as_of, then running=false once its end is visible. A rate-bearing dose with dose_unit "
            "remains here when its amount is masked. Continuous infusions are in get_infusions. An event-time "
            "window selects administrations that overlap it; a running dose covers from its start to as_of. "
            "With filter_on=available_time, the window selects when the row became visible. The running flag "
            "always describes the state at as_of, even when the window ends earlier. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "drugs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Drug keys to return (find them with search_items). Default: all intermittent doses.",
                },
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
            }
        ),
    },
    {
        "name": "get_fluid_balance",
        "description": (
            "Fluid intake and output entries (crystalloid, colloid, blood, feed, oral, drug carriers and glucose in; urine, "
            "drains, chest drains, pleural aspirate, nasogastric and RRT net ultrafiltration out), each with its period, "
            "and the plain totals of the current, valid entries in the window: total in, total out, in minus out, and totals by category. An entry "
            "belongs to the window when its period end (event_time) is after start and at or before end; with "
            "filter_on=available_time, when it became visible in that window. An entry whose period began before "
            "start is counted whole and marked straddles_window_start. Entries charted late or corrected later "
            "appear only once visible. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
                "include_entries": {"type": "boolean", "description": "Return the entries as well as the totals. Default true."},
                "max_entries": _max(DEFAULT_MAX_ENTRIES, "entries (the totals cover every current, valid entry in the window, shown or not)",
                                    "n_entries and entries_truncated (with include_entries)"),
            }
        ),
    },
    {
        "name": "get_microbiology",
        "description": (
            "Microbiology specimens (blood, sputum, urine, pleural fluid and CSF) with the order and every result stage visible "
            "so far: Gram stain, identification, susceptibilities and final report. A specimen with no stages yet is "
            "still awaiting a result. The window applies to the collection time, or to the order time of a specimen not yet "
            "collected. With filter_on=available_time, it selects a specimen whose order or any stage became visible in it. " + TIME_RULES
        ),
        "parameters": _obj({"start": _START, "end": _END, "filter_on": _FILTER_ON, "include_history": _HISTORY}),
    },
    {
        "name": "get_imaging_reports",
        "description": (
            "Imaging reports (chest X-rays, CT scans and bedside heart and lung ultrasound): modality, time performed (event_time), time reported (available_time), "
            "report text and coded findings. " + TIME_RULES
        ),
        "parameters": _obj({"start": _START, "end": _END, "filter_on": _FILTER_ON, "include_history": _HISTORY}),
    },
    {
        "name": "get_notes",
        "description": (
            "Clinical notes: admission, ward round, nursing shift, procedure, discharge and the other kinds that note_types "
            "lists. event_time is the "
            "time the note describes and available_time when it was signed. Oldest first. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "note_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(NOTE_TYPES)},
                    "description": "Note types to return. Default: all.",
                },
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
                "include_history": _HISTORY,
                "max_notes": _max(DEFAULT_MAX_NOTES, "notes", "n_notes and truncated"),
            }
        ),
    },
    {
        "name": "get_orders",
        "description": (
            "Orders for laboratory tests, blood gases, microbiology, imaging and ECGs, each with its state at as_of: "
            "pending (no result and not cancelled), resulted or cancelled; an order marked entered in error is left out. "
            "Collection, result and cancellation times "
            "are shown only once they have happened. The window applies to the order time or, with filter_on=available_time, "
            "to when the order became visible. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "order_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["lab", "gas", "micro", "imaging", "ecg"]},
                    "description": "Order types to return. Default: all.",
                },
                "status": {
                    "type": "string",
                    "enum": ["pending", "resulted", "cancelled"],
                    "description": "Return only orders in this state at as_of. Default: all.",
                },
                "start": _START,
                "end": _END,
                "filter_on": _FILTER_ON,
            }
        ),
    },
    {
        "name": "get_pending",
        "description": (
            "Tests ordered by as_of that have no result and have not been cancelled by as_of. For microbiology the "
            "result stages already visible (for example a Gram stain) are listed; the order stays pending until its "
            "final result. " + TIME_RULES
        ),
        "parameters": _obj(
            {
                "order_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["lab", "gas", "micro", "imaging", "ecg"]},
                    "description": "Order types to return. Default: all.",
                }
            }
        ),
    },
    {
        "name": "search_items",
        "description": (
            "Find item, drug, condition, procedure, organism, specimen and fluid-category keys by name, synonym or "
            "code (LOINC, RxNorm, ICD-10-CM or MIMIC-IV itemid). Returns each match's key, display name, "
            "unit, the tool that shows it, its verified codes and how many entries are visible in this chart."
        ),
        "parameters": _obj(
            {
                "query": {"type": "string", "description": "Name, synonym, key or code, for example 'lactate', 'MAP', 'norepinephrine' or '14682-9'."},
                "kinds": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["chart_item", "lab_item", "drug", "condition", "procedure", "organism", "specimen", "fluid_category"],
                    },
                    "description": "Kinds to search. Default: all.",
                },
                "max_results": {"type": "integer", "minimum": 1, "maximum": 200, "description": f"Default {DEFAULT_MAX_RESULTS}."},
            },
            required=["query"],
        ),
    },
]

TOOL_NAMES: tuple[str, ...] = tuple(t["name"] for t in TOOL_SCHEMAS)
TIME_ARG_TOOLS: tuple[str, ...] = tuple(t["name"] for t in TOOL_SCHEMAS if "end" in t["parameters"]["properties"])

NUMERIC_ANSWER_GUIDANCE = (
    "Put one value in the JSON field answer. For a numeric question, send a number or a string containing one "
    "number, optionally followed by the unit printed in Answer format. Use that exact unit spelling; there is "
    "no unit conversion. Lists, ranges and competing values score zero. Digits in the unit are not another value."
)

_ANSWER_BY_TYPE: dict[str, dict] = {
    "number": {"anyOf": [{"type": "number"}, {"type": "string"}], "description": NUMERIC_ANSWER_GUIDANCE},
    "integer": {"anyOf": [{"type": "integer"}, {"type": "string"}], "description": "The answer as a whole number. " + NUMERIC_ANSWER_GUIDANCE},
    "time": {"type": "string", "description": "The answer as an ISO 8601 UTC time, for example 2150-03-01T14:00:00Z."},
    "list": {"type": "array", "items": {"type": "string"}, "description": "The answer as a list of keys or names."},
    "enum": {"type": "string", "description": "The answer as one of the options the question names."},
    "text": {"type": "string", "description": "The answer as short text."},
}
_ANSWER_ANY = {
    "anyOf": [{"type": "number"}, {"type": "string"}, {"type": "array", "items": {"type": "string"}}],
    "description": "The answer: a number, an ISO 8601 UTC time, a key or short text, or a list of keys, as the question asks. " + NUMERIC_ANSWER_GUIDANCE,
}


# What an agent is told about the boundary flag: the same words in the server's instructions and in the submit
# tool's description. The examples name the boundary reasons the answers engine can give an
# answer, in plain words: definition_disagreement, baseline_choice, weight_choice, missing_data_rule and
# judgement_input. threshold_margin is not among them (see below). Entries charted late are not
# among them either: a late entry changes what the record shows and leaves no rule open. The last sentence states
# the cost of a flag on a codified item.
# These words follow synthicu.answers.boundary.REASONS.
# STRICT_FROM_RECORD tells the agent to answer only from what the chart records. It gives no cut-off example,
# because threshold margin is codified (a value is scored as charted). The flag-cost warning stays in FLAG_GUIDANCE.
STRICT_FROM_RECORD = (
    "Answer only from what the chart records. Do not estimate or assume a value the chart does not hold, such as "
    "FiO2 from an oxygen flow. If the answer needs one, give your best answer and set the flag."
)
FLAG_GUIDANCE = (
    "Set boundary_flag to true when the published rules leave the answer open, and still give your best answer. "
    + STRICT_FROM_RECORD + " "
    "Other examples: the answer depends on the choice of definition, baseline, weight or missing-data rule; it "
    "depends on a clinical judgement, such as whether a value is an artefact. A flag on an answer that the rules "
    "settle halves the credit for that item, so raise the flag only when you think it more likely that the rules "
    "leave the answer open than that they settle it."
)


def submit_tool_schema(answer_type: str | None = None) -> dict:
    """The submit tool (Synthetic Hospital ToolDefinition shape), with the answer typed when known."""
    answer = copy.deepcopy(_ANSWER_BY_TYPE.get(answer_type or "", _ANSWER_ANY))
    return {
        "name": SUBMIT_TOOL,
        "description": "Submit the final answer and end the episode. " + FLAG_GUIDANCE,
        "parameters": _obj(
            {
                "answer": answer,
                "boundary_flag": {
                    "type": "boolean",
                    "description": "True if the answer depends on a choice the published rules leave open, or on a value the chart does not record. Default false. Send a JSON boolean: any other value is read as false.",
                },
                "note": {"type": "string", "description": "Optional short reason, for example which choice the answer depends on."},
            },
            required=["answer"],
        ),
    }


def tool_definitions(include_submit: bool = True) -> list[dict]:
    """Tool schemas in Synthetic Hospital's ToolDefinition shape (GET /agent/tools)."""
    out = copy.deepcopy(TOOL_SCHEMAS)
    if include_submit:
        out.append(submit_tool_schema())
    return out


def function_schemas(answer_type: str | None = None, include_submit: bool = True) -> list[dict]:
    """OpenAI-style function schemas, as /env/reset returns them."""
    defs = copy.deepcopy(TOOL_SCHEMAS)
    if include_submit:
        defs.append(submit_tool_schema(answer_type))
    return [{"type": "function", "function": d} for d in defs]


def schema_for(name: str) -> dict:
    for t in TOOL_SCHEMAS:
        if t["name"] == name:
            return t["parameters"]
    if name == SUBMIT_TOOL:
        return submit_tool_schema()["parameters"]
    raise KeyError(name)


def validate_args(name: str, args: object) -> list[str]:
    """Check arguments against a tool's schema. Returns a list of problems (empty when valid).

    Covers the subset of JSON Schema these schemas use: object, string, integer, number, boolean,
    array of strings, enum, minimum, maximum, required and additionalProperties false.
    """
    schema = schema_for(name)
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return [f"arguments must be a JSON object, got {type(args).__name__}"]
    problems = []
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in args:
            problems.append(f"missing required argument {key!r}")
    for key, value in args.items():
        if key not in props:
            allowed = ", ".join(sorted(props)) or "none"
            problems.append(f"unknown argument {key!r}; allowed: {allowed}")
            continue
        problems.extend(_check(key, value, props[key]))
    return problems


def _check(key: str, value: object, spec: dict) -> list[str]:
    if "anyOf" in spec:
        if any(not _check(key, value, s) for s in spec["anyOf"]):
            return []
        return [f"{key}: value does not match any allowed type"]
    t = spec.get("type")
    if value is None:
        return [f"{key}: null is not allowed; omit the argument instead"]
    if t == "string":
        if not isinstance(value, str):
            return [f"{key}: expected a string"]
    elif t == "boolean":
        if not isinstance(value, bool):
            return [f"{key}: expected true or false"]
    elif t == "integer":
        if isinstance(value, bool) or not (isinstance(value, int) or (isinstance(value, float) and value.is_integer())):
            return [f"{key}: expected an integer"]
    elif t == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return [f"{key}: expected a number"]
    elif t == "array":
        if not isinstance(value, list):
            return [f"{key}: expected a list"]
        item_spec = spec.get("items", {})
        out = []
        for v in value:
            out.extend(_check(f"{key}[]", v, item_spec))
        return out
    if "enum" in spec and value not in spec["enum"]:
        return [f"{key}: {value!r} is not one of {spec['enum']}"]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in spec and value < spec["minimum"]:
            return [f"{key}: must be at least {spec['minimum']}"]
        if "maximum" in spec and value > spec["maximum"]:
            return [f"{key}: must be at most {spec['maximum']}"]
    return []
