"""Deterministic chart reader. Synthetic data. Clinically unreviewed.

Only ``read(public_task, call)`` and JSON public tool observations enter the policy.
Run this file with Python -I -S for the pipe worker. The worker installs an audit
guard after loading its standard library, before receiving a task. No project
module, file, credential, scorer or cross-episode state is available to it.

Clinical rules: the published definitions each score cites (SOFA, SOFA-2, KDIGO and the
others), this suite's answer conventions and the definitions in each public prompt.
This is an independent implementation, not an adapter around the answer engine.

These conventions apply:
values are scored as charted, with no threshold-margin
flag; a recorded premorbid creatinine is the only KDIGO baseline
when there is one; the uncommented-jump rule is off; original SOFA counts
invasive ventilation, NIV and CPAP as respiratory support; a sedated
SOFA-2 brain score is the last assessable GCS before sedation, else 0;
and a total dose counts each dose started in the window in full.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys


LABEL = "Synthetic data. Clinically unreviewed."
HOUR = 3600.0
DAY = 24 * HOUR
READ_TOOLS = frozenset({
    "get_stay_summary", "get_vitals", "get_labs", "get_blood_gases",
    "get_respiratory_support", "get_prescriptions", "get_infusions",
    "get_medications", "get_fluid_balance", "get_pending", "search_items",
})
TASK_FIELDS = frozenset({"family", "prompt", "as_of", "window_start", "answer_type"})
LABS = frozenset("na k cl urea creatinine glucose mg phosphate adj_calcium bilirubin alt alp crp hb wbc "
                 "neutrophils platelets inr aptt_ratio fibrinogen cap_glucose cap_ketones".split())
RESP = frozenset("o2_device o2_flow fio2 hfnc_flow peep cpap vt_set rr_set vent_mode prone niv_ipap niv_epap".split())
ART = re.compile(r"damp|artefact|artifact|spurious|probe off|erroneous|unreliable", re.I)
HAEM = re.compile(r"haemoly|hemoly", re.I)
HYPNOTICS = frozenset("propofol midazolam dexmedetomidine lorazepam ketamine thiopental".split())
PRESSORS = frozenset("noradrenaline adrenaline dopamine dobutamine metaraminol vasopressin phenylephrine "
                     "angiotensin_ii terlipressin milrinone levosimendan".split())
RRT = frozenset({"crrt", "ihd", "rrt", "sled", "pd"})
INVASIVE = frozenset({"invasive_ventilation"})
SOFA1_SUPPORT = INVASIVE | {"niv", "cpap", "bipap"}  # positive pressure, not HFNC
ADVANCED = SOFA1_SUPPORT | {"hfnc"}
UNCOMMENTED_JUMP = False  # the uncommented-jump flag is off for round one; jump() still serves the isolated-drop check below


def time(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def iso(value):
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def present(values):
    return sorted(set(values)) or ["none"]


def number(row):
    return row.get("value_num")


def current(rows, at, known):
    """Resolve versions at the requested knowledge time, then apply the event cut."""
    visible = [r for r in rows if time(r.get("available_time")) is not None
               and time(r["available_time"]) <= known]
    replaced = {r.get("supersedes_row_id") for r in visible}
    return [r for r in visible if r.get("row_id") not in replaced
            and r.get("status") not in ("entered_in_error", "cancelled")
            and time(r.get("event_time")) is not None and time(r["event_time"]) <= at]


def jump(key, rows):
    """Visible neighbouring-value judgement, with the limits below for each item.

    The isolated-drop judgement uses it. As a flag on a charted value it
    applies only when UNCOMMENTED_JUMP is on (off for round one)."""
    if len(rows) < 2 or number(rows[-1]) is None or number(rows[-2]) is None:
        return False
    v, p = number(rows[-1]), number(rows[-2])
    hours = (time(rows[-1]["event_time"]) - time(rows[-2]["event_time"])) / HOUR
    if key == "spo2":
        return hours <= 2 and v < 88 and p - v >= 8 - 1e-9
    if key in ("map_art", "sbp_art"):
        return hours <= 2 and p - v >= 15 - 1e-9
    if key == "temp":
        return hours <= 6 and v <= 35.5 and p - v >= 1.5 - 1e-9
    if key in ("hr", "rr"):
        return hours <= 2 and abs(v - p) >= (30 if key == "hr" else 12) - 1e-9
    if hours > 30:
        return False
    if key in ("creatinine", "platelets"):
        return abs(v - p) >= p * (0.35 if key == "creatinine" else 0.4) - 1e-9
    if key == "glucose":
        return v - p >= 10 - 1e-9
    limits = {"k": 1, "na": 8, "cl": 8, "hb": 25}
    return key in limits and abs(v - p) >= limits[key] - 1e-9


def isolated_drop(key, rows, index):
    """Isolated drop: use both neighbours when both have already been charted."""
    if not jump(key, rows[:index + 1]):
        return False
    if index == len(rows) - 1:
        return True
    row, following = rows[index], rows[index + 1]
    return (time(following["event_time"]) - time(row["event_time"]) <= 2 * HOUR
            and number(following) - number(row) >= (8 if key == "spo2" else 15) - 1e-9)


def cached(method):
    """Memoise repeated chart calculations within this episode only."""
    def wrapped(self, *args, **kwargs):
        key = (method.__name__, args, tuple(sorted(kwargs.items())))
        if key not in self.memo:
            self.memo[key] = method(self, *args, **kwargs)
        return self.memo[key]
    return wrapped


class Chart:
    """A cache of public observations for one episode, with no backing record."""

    def __init__(self, task, call):
        if set(task) - TASK_FIELDS:
            raise ValueError("non-public task fields")
        self.task, self.call, self.t = dict(task), call, time(task["as_of"])
        self.cache = {}
        self.memo = {}
        self.evidence = []

    def fetch(self, name, *, paged=False, **args):
        if name not in READ_TOOLS:
            raise ValueError("non-public tool")
        key = json.dumps([name, args], sort_keys=True)
        if key not in self.cache:
            # Match JSON transport even for an in-process public-tool callback.
            result = self.call(name, json.loads(json.dumps(args)))
            if not isinstance(result, dict) or result.get("error"):
                raise ValueError("public tool failed")
            self.cache[key] = result
        result = self.cache[key]
        marker = result.get("observation_truncation")
        if marker and (not paged or marker.get("fields_truncated") or marker.get("reason")):
            raise ValueError("public observation cannot be completed: truncated fields or unpageable tool")
        return result

    @cached
    def pages(self, name, field, limit=None, **args):
        """Complete both tool row limits and the main runner's text reduction.

        Cursors are inclusive. Keep all selectors, history and the original start
        across pages. Empty groups are legitimate after text reduction. A field
        cut, absent cursor or stalled timestamp fails closed, never a partial answer.
        """
        result, seen, previous = [], set(), None
        while True:
            page = self.fetch(name, paged=True, **args, **({limit: 5000} if limit else {}))
            marker = page.get("observation_truncation", {})
            edges = []
            clock = args.get("filter_on", "event_time")
            if field == "items":
                rows = [{**r, "item_key": g["item_key"], "unit": r.get("unit", g.get("unit"))}
                        for g in page["items"] for r in g["rows"]]
                cut = any(g["truncated"] for g in page["items"])
                edges = [min(time(r[clock]) for r in g["rows"])
                         for g in page["items"] if g["truncated"] and g["rows"]
                         and (not marker or g.get("n_rows", 0) > 5000)]
            elif field == "samples":
                rows = [{**r, "specimen_id": s["specimen_id"], "sample_type": s["sample_type"]}
                        for s in page["samples"] for r in s["analytes"]]
                cut = page["truncated"]
            elif field == "entries":
                rows, cut = page[field], page["entries_truncated"]
            elif field == "prescriptions":
                rows, cut = page[field], False
            elif field in ("segments", "administrations"):
                rows = [{**r, "drug_key": g["drug_key"]} for g in page["drugs"] for r in g[field]]
                cut = False
            else:
                raise ValueError("unsupported public page")
            fresh = [r for r in rows if r["row_id"] not in seen]
            result.extend(fresh)
            seen.update(r["row_id"] for r in rows)
            if not cut and not marker:
                break
            if marker:
                if not marker.get("next_end") or marker.get("filter_on") != clock:
                    raise ValueError("public page cannot be completed: missing or inconsistent cursor")
                edges.append(time(marker["next_end"]))
            elif field != "items" and rows:
                edges.append(min(time(r[clock]) for r in rows))
            # Use the most recent incomplete edge. A less recent cursor could
            # skip rows from another group already cut by the tool's own limit.
            edge = max(edges) if edges else None
            if edge is None or (previous is not None and edge >= previous) or not fresh:
                raise ValueError("public page cannot be completed at this timestamp")
            previous = edge
            args = {**args, "end": iso(edge)}
        # Keep response order on ties: public IDs are opaque, not temporal tie-breaks.
        return sorted(result, key=lambda r: (time(r["event_time"]), time(r["available_time"])))

    @cached
    def series(self, key, at=None, known=None, start=None, valid=True):
        at, known = self.t if at is None else at, self.t if known is None else known
        if key.startswith("gas_"):
            name, field, limit = "get_blood_gases", "samples", "max_samples"
        else:
            name = "get_labs" if key in LABS else ("get_respiratory_support" if key in RESP else "get_vitals")
            field, limit = "items", "max_rows"
        selectors = {"include_history": True}
        score = self.task["family"] == "score_at_time"
        sofa_score = score and "SOFA" in self.task["prompt"]
        if name in ("get_labs", "get_vitals"):
            # Public item selectors avoid spending the budget on unrelated rows.
            if sofa_score:
                keys = ("bilirubin", "creatinine", "k", "platelets") if name == "get_labs" else (
                    ("gcs_eye", "gcs_motor", "gcs_total") if key.startswith("gcs_") else
                    ("map_art", "map_nibp", "spo2"))
            elif self.task["family"] == "update" and name == "get_labs":
                keys = ("creatinine", "glucose", "hb", "k", "na", "platelets")
            else:
                keys = (key,)
            selectors["items"] = keys
        if score and (name == "get_blood_gases" or
                      (sofa_score and name in ("get_labs", "get_vitals") and not key.startswith("gcs_"))):
            # Scores use the current knowledge cut, at most two days of values
            # (including prior-day carry). Four extra hours retain neighbours.
            # Resolve versions server-side BEFORE this event window; update and
            # first-time tasks still retrieve history. GCS retains all history
            # for a pre-sedation assessment, as do respiratory state and KDIGO Cr.
            selectors.update(start=iso(self.t - 52 * HOUR), include_history=False)
        rows = self.pages(name, field, limit, **selectors)
        rows = current([r for r in rows if r["item_key"] == key], at, known)
        if start is not None:
            rows = [r for r in rows if time(r["event_time"]) > start]
        if valid:
            rows = [r for r in rows if (number(r) is not None or r.get("value_text"))
                    and not ART.search(r.get("comment", "")) and not HAEM.search(r.get("comment", ""))]
        return rows

    def last(self, key, at=None, hours=None, known=None):
        at = self.t if at is None else at
        rows = self.series(key, at, known, start=at - hours * HOUR if hours is not None else None)
        return rows[-1] if rows else None

    def value(self, key, at=None, hours=None, default=None):
        r = self.last(key, at, hours)
        return number(r) if r and number(r) is not None else default

    def summary(self):
        return self.fetch("get_stay_summary")

    @cached
    def meds(self, infusions=True, drug=None):
        rows = self.pages("get_infusions" if infusions else "get_medications",
                          "segments" if infusions else "administrations", include_history=True,
                          **({"drugs": (drug,)} if drug else {}))
        rows = [r for r in rows if drug is None or r["drug_key"] == drug]
        return current(rows, self.t, self.t)

    @cached
    def fluids(self, at=None, known=None):
        selectors = {"include_history": True}
        if self.task["family"] == "score_at_time":
            # Earliest SOFA-2 hourly endpoint: T-24h, less 3h anchor and
            # a 24h urine window. Keep 52h, with versions resolved at T.
            selectors.update(start=iso(self.t - 52 * HOUR), include_history=False)
        return current(self.pages("get_fluid_balance", "entries", "max_entries", **selectors),
                       self.t if at is None else at, self.t if known is None else known)

    @cached
    def running(self, at=None, drug=None):
        at = self.t if at is None else at
        return [r for r in self.meds(drug=drug) if time(r["start_time"]) <= at
                and (r.get("end_time") is None or time(r["end_time"]) > at) and (r.get("rate") or 0) > 0]

    def cite(self, *rows):
        for r in rows:
            if r:
                self.evidence.append({k: r[k] for k in ("row_id", "item_key", "drug_key", "event_time",
                                                       "available_time", "value_num", "rate", "volume_ml") if k in r})

    @cached
    def weight(self, at, policy="default"):
        rows = self.summary()["weights"]
        estimates = [r for r in rows if r["item_key"] == "weight_estimated" and number(r)]
        measured = [r for r in rows if r["item_key"] == "weight_measured" and number(r)]
        admission = (estimates or measured or [{}])[0].get("value_num")
        if policy == "admission":
            return admission
        if policy == "pbw":
            p = self.summary()["patient"] or {}
            return (50 if p.get("sex") == "male" else 45.5) + 0.91 * (p["height_cm"] - 152.4) if p.get("height_cm") else admission
        if policy != "measured":
            measured = [r for r in measured if time(r["event_time"]) <= at and time(r["available_time"]) <= at]
        return measured[-1]["value_num"] if measured else admission

    @cached
    def device(self, at):
        r = self.last("o2_device", at)
        if r:
            return r.get("value_text")
        procedures = [r for r in self.summary()["procedures"] if time(r["start_time"]) <= at
                      and r["procedure_key"] in ("intubation", "extubation")]
        return "invasive_ventilation" if procedures and procedures[-1]["procedure_key"] == "intubation" else "room_air"

    @cached
    def fio2(self, at):
        for row in reversed(self.series("fio2", at, start=at - HOUR - 1e-6)):
            f = number(row)
            if 0.2 - 1e-6 <= f <= 1 + 1e-6 or 20 < f <= 100:
                return min(1, max(0.21, f / 100 if f > 20 else f))
        device = self.last("o2_device", at)
        flow = [r for r in self.series("o2_flow", at, start=at - HOUR - 1e-6)
                if not device or time(r["event_time"]) >= time(device["event_time"])]
        return 0.21 if self.device(at) == "room_air" and not any(number(r) > 0 for r in flow) else None

    @cached
    def gases(self, at, hours=24):
        out = []
        for r in self.series("gas_pao2", at, start=at - hours * HOUR):
            f = self.fio2(time(r["event_time"]))
            if r.get("sample_type") not in (None, "arterial") or not f:
                continue
            p = number(r) * (1 if r["unit"] == "mm[Hg]" else 7.50062)
            near = self.series("spo2", min(self.t, time(r["event_time"]) + HOUR),
                               start=time(r["event_time"]) - HOUR - 1e-6)
            spo = min(near, key=lambda x: abs(time(x["event_time"]) - time(r["event_time"]))) if near else None
            implausible = bool(spo and p > 0 and number(spo) - 100 / (23400 / (p**3 + 150 * p) + 1) > 10)
            out.append((r, p / f, implausible))
        return out

    def fluid_total(self, start, end, known=None):
        value = 0.0
        for r in self.fluids(end, known):
            finish = time(r["event_time"])
            if not start < finish <= end:
                continue
            begin = time(r.get("period_start")) or finish - HOUR
            fraction = 1 if finish <= begin else min(1, (finish - start) / (finish - begin))
            value += (r.get("volume_ml") or 0) * fraction * (1 if r["direction"] == "in" else -1)
        return value

    @cached
    def urine(self, at, hours, weight="default", coverage=0.8, every=False, anchor=True):
        rows = [r for r in self.fluids(at) if r["direction"] == "out" and r["category"] == "urine"]
        floor = math.floor(at / HOUR) * HOUR
        latest = max((time(r["event_time"]) for r in rows), default=floor)
        end = latest if anchor and abs(latest - floor) <= 3 * HOUR else floor
        start = end - hours * HOUR
        pieces = []
        for r in rows:
            b = time(r["event_time"])
            a = time(r.get("period_start"))
            a = b - HOUR if a is None else a
            left, right = max(a, start), min(b, end)
            if right <= left or b <= a:
                continue
            w = self.weight(b, weight)
            if not w:
                continue
            pieces.append((left, right, r["volume_ml"] / ((b - a) / HOUR), w))
        intervals, duration, volume, perkg = sorted(pieces), 0.0, 0.0, 0.0
        edge = start
        for a, b, rate, w in intervals:
            duration += max(0, b - max(a, edge)) / HOUR
            edge = max(edge, b)
            volume += rate * (b - a) / HOUR
            perkg += rate / w * (b - a) / HOUR
        if duration < hours * coverage - 1e-7 or duration == 0:
            return None
        rate = max((r / w for _, _, r, w in pieces), default=0) if every else perkg / duration
        return rate, volume, duration


def dose(c, row, at, policy="default"):
    unit, value = row["rate_unit"], row["rate"]
    if unit in ("U/min", "units/min"):
        return value
    w = c.weight(at, policy)
    if "/kg/" in unit:
        if policy != "as_charted" and w:
            value *= (row.get("weight_used_kg") or c.weight(at)) / w
        if unit.startswith("mg"):
            value *= 1000
        if unit.endswith("/h"):
            value /= 60
        return value
    if not w:
        return None
    return value * (1000 if unit.startswith("mg") else 1) / (60 if unit.endswith("/h") else 1) / w


def norequivalent(c, at, policy="default", extended=True):
    factors = {"noradrenaline": 1, "adrenaline": 1, "phenylephrine": 0.1, "dopamine": 0.01,
               "vasopressin": 2.5, "metaraminol": 0.125, "angiotensin_ii": 10}
    latest = {r["drug_key"]: r for r in sorted(c.running(at), key=lambda x: time(x["start_time"]))}
    return sum((dose(c, r, at, policy) or 0) * factors[k] for k, r in latest.items()
               if k in factors and (extended or k not in ("metaraminol", "angiotensin_ii")))


def kdigo(c, at, baseline="default", weight="default", coverage=0.8, every=False, initiated=False):
    rows = c.series("creatinine", at)
    p = c.summary()["patient"] or {}
    prem = (p.get("premorbid_creatinine") or {}).get("value_num")
    minimum = min((number(r) for r in rows), default=None)
    base = prem if prem is not None else minimum
    if prem is not None:
        pass  # a recorded premorbid value is the only baseline
    elif baseline == "minimum":
        base = minimum
    elif baseline == "first":
        base = number(rows[0]) if rows else None
    elif baseline in ("186", "175") and p.get("age_years"):
        base = (75 / (float(baseline) * p["age_years"]**-0.203
                      * (0.742 if p.get("sex") == "female" else 1))) ** (-1 / 1.154) * 88.4
    stage = 0
    if rows and base:
        r, value = rows[-1], number(rows[-1])
        previous = [number(x) for x in rows if time(r["event_time"]) - 48 * HOUR <= time(x["event_time"]) < time(r["event_time"])]
        rise = bool(previous and value - min(previous) >= 26.5 - 1e-6)
        ratio = value / base
        stage = 3 if ratio >= 3 - 1e-6 or (value >= 353.6 - 1e-6 and (rise or ratio >= 1.5 - 1e-6)) else (
            2 if ratio >= 2 - 1e-6 else (1 if rise or ratio >= 1.5 - 1e-6 else 0))
    for hours, threshold, score in ((6, 0.5, 1), (12, 0.5, 2), (24, 0.3, 3), (12, 1e-12, 3)):
        u = c.urine(at, hours, weight, coverage, every)
        if u and u[0] < threshold - (1e-9 if threshold > 0.01 else 0):
            stage = max(stage, score)
    if any(r["procedure_key"] in RRT and time(r["start_time"]) <= at
           and (initiated or r.get("end_time") is None or time(r["end_time"]) > at) for r in c.summary()["procedures"]):
        stage = 3
    return stage


KDIGO_RULES = [{"baseline": b} for b in ("minimum", "first", "186", "175")] + [
    {"weight": w} for w in ("measured", "admission", "pbw")] + [
    {"coverage": 1.0}, {"coverage": 0.5}, {"every": True}, {"initiated": True}]


def kidney_result(c, first=False):
    if not first:
        value = kdigo(c, c.t)
        options = [kdigo(c, c.t, **rule) for rule in KDIGO_RULES]
        flag = any(x != value for x in options)
        c.evidence.append({"kdigo": value, "alternate_stages": options})
        return value, flag
    admit = time(c.summary()["admission"]["admit_time"])
    points = {time(r["event_time"]) for r in c.series("creatinine")}
    points.update(time(r["start_time"]) for r in c.summary()["procedures"] if r["procedure_key"] in RRT)
    points.update(range(math.ceil(admit / HOUR) * 3600, int(c.t) + 1, 3600))
    firsts = [None] * (len(KDIGO_RULES) + 1)
    for at in sorted(p for p in points if p <= c.t):
        for i, rule in enumerate([{}] + KDIGO_RULES):
            if firsts[i] is None and kdigo(c, at, **rule) >= 2:
                firsts[i] = at
        if all(x is not None for x in firsts):
            break
    value = firsts[0]
    flag = any((x is None) != (value is None) or (x is not None and value is not None and abs(x - value) > HOUR)
               for x in firsts[1:])
    c.evidence.append({"first_times": ["not_met" if x is None else iso(x) for x in firsts]})
    return "not_met" if value is None else iso(value), flag


def band(value, edges, descending=False, inclusive=False):
    if value is None:
        return 0
    if descending:
        return sum(value <= x if inclusive else value < x for x in edges)
    return sum(value >= x if inclusive else value > x for x in edges)


def sofa(c, version=1, component=None):
    """Independent component calculations with explicit alternate readings."""
    at, lo = c.t, c.t - DAY
    scores, flags = {}, {}

    def laboratory(key, thresholds, alternate, desc=False, inclusive=False):
        rows = c.series(key, start=lo)
        old = c.series(key, at=lo, start=lo - DAY)
        v = (min if desc else max)((number(r) for r in rows), default=None)
        f = lambda x: band(x, thresholds, desc, inclusive)
        val = f(v)
        # Scored as charted: no analytic-variation alternative.
        alt = [alternate(v)] if v is not None else [
            f((min if desc else max)((number(r) for r in old), default=None))]
        return val, any(a != val for a in alt)

    scores["coagulation"], flags["coagulation"] = laboratory(
        "platelets", [150, 100, 50, 20] if version == 1 else [150, 100, 80, 50],
        lambda v: band(v, [150, 100, 50, 20] if version == 1 else [150, 100, 80, 50], True, version == 2),
        True, version == 2)
    scores["liver"], flags["liver"] = laboratory(
        "bilirubin", [20, 33, 102, 204.000001] if version == 1 else [20.6, 51.3, 102.6, 205],
        lambda v: band(v / 17.1, [1.2, 2, 6, 12] if version == 1 else [1.2, 3, 6, 12],
                       inclusive=version == 1), inclusive=version == 1)

    support = SOFA1_SUPPORT if version == 1 else ADVANCED  # SOFA-2 footnote g

    def resp_value(gases, kpa=False):
        values = []
        for r, pf, _ in gases:
            supported = c.device(time(r["event_time"])) in support
            edges = ([53.3, 40, 26.7, 13.3] if version == 1 else [40, 30, 20, 10]) if kpa else (
                [400, 300, 200, 100] if version == 1 else [300, 225, 150, 75])
            val = band(pf / (7.50062 if kpa else 1), edges, True, version == 2)
            values.append(val if supported else min(2, val))
        return max(values, default=0)

    gases = c.gases(at)
    sf_values, sf_clean = [], []
    spo2 = c.series("spo2")
    for i, r in enumerate(spo2):
        if time(r["event_time"]) <= lo:
            continue
        f = c.fio2(time(r["event_time"]))
        if f and number(r) < 98:
            val = band(number(r) / f, [300, 250, 200, 120], True, True)
            val = val if c.device(time(r["event_time"])) in support else min(2, val)
            sf_values.append(val)
            if not isolated_drop("spo2", spo2, i):
                sf_clean.append(val)
    sv = max(sf_values, default=0)
    val = resp_value(gases)
    options = [resp_value(gases, kpa=True), resp_value([x for x in gases if not x[2]])]
    if not gases:
        if version == 2 and sf_values:
            val = sv
            options = [max(sf_clean, default=0)]
        else:
            options = [sv, resp_value(c.gases(lo))]
            supported = (c.device(lo) != "room_air"
                         or any(r.get("value_text") != "room_air" for r in c.series("o2_device", start=lo))
                         or any(number(r) > 0.21 for r in c.series("fio2", start=lo))
                         or any(number(r) > 0 for r in c.series("o2_flow", start=lo)))
            if supported:
                options.append(None)
    scores["respiration"], flags["respiration"] = val, any(x != val for x in options)

    # The minute samples follow the stated one-hour run rule, including rate changes.
    meds = [r for r in c.meds() if r["drug_key"] in PRESSORS and (r.get("rate") or 0) > 0
            and (r.get("end_time") is None or time(r["end_time"]) > lo - HOUR)]
    by_drug = {}
    for r in meds:
        by_drug.setdefault(r["drug_key"], []).append(r)
    qualified = set()
    for rows in by_drug.values():
        run, left, right = [], None, None
        for r in sorted(rows, key=lambda x: time(x["start_time"])):
            a, b = time(r["start_time"]), min(at, time(r.get("end_time")) or at)
            if right is not None and a > right:
                if right - left >= HOUR:
                    qualified.update(x["row_id"] for x in run)
                run, left, right = [], None, None
            run.append(r)
            left, right = a if left is None else left, max(right or b, b)
        if right is not None and right - left >= HOUR:
            qualified.update(x["row_id"] for x in run)
    maps = c.series("map_art", start=lo) + c.series("map_nibp", start=lo)
    mapscore = int(any(number(r) < 70 for r in maps))

    def cardiovascular(minimum=True, unlisted=False, policy="default"):
        best = mapscore
        for minute in range(int(lo), int(at), 60):
            running = {}
            for r in meds:
                if minimum and r["row_id"] not in qualified:
                    continue
                if time(r["start_time"]) <= minute < (time(r.get("end_time")) or at + 1):
                    key = r["drug_key"]
                    if key not in running or time(r["start_time"]) > time(running[key]["start_time"]):
                        running[key] = r
            doses = {k: dose(c, r, minute, policy) or 0 for k, r in running.items()}
            if version == 1:
                n = max(doses.get("noradrenaline", 0), doses.get("adrenaline", 0))
                if unlisted:
                    n += sum(doses.get(k, 0) * f for k, f in
                             (("vasopressin", 2.5), ("metaraminol", 0.125), ("phenylephrine", 0.1), ("angiotensin_ii", 10)))
                d = doses.get("dopamine", 0)
                s = 4 if n > 0.1 + 1e-9 or d > 15 else (3 if n > 0 or d > 5 else (
                    2 if d > 0 or doses.get("dobutamine", 0) > 0 else mapscore))
            else:
                n = doses.get("noradrenaline", 0) + doses.get("adrenaline", 0)
                other = any(v > 0 for k, v in doses.items() if k not in ("noradrenaline", "adrenaline"))
                s = min(4, (4 if n > 0.4 + 1e-9 else (3 if n > 0.2 + 1e-9 else 2)) + other) if n > 0 else (
                    2 if other else mapscore)
            best = max(best, s)
        return best
    val = cardiovascular()
    options = [cardiovascular(False), cardiovascular(policy="measured"), cardiovascular(policy="as_charted")]
    if version == 1:
        options.extend([cardiovascular(unlisted=True), cardiovascular(False, True)])
    scores["cardiovascular"], flags["cardiovascular"] = val, any(x != val for x in options)
    arterial = c.series("map_art")
    suspect = {r["row_id"] for i, r in enumerate(arterial) if isolated_drop("map_art", arterial, i)}
    if suspect:
        clean = [number(r) for r in maps if r["row_id"] not in suspect]
        if val == 1 and not any(v < 70 for v in clean):
            flags["cardiovascular"] = True
            c.evidence.append({"judgement": "A13 isolated arterial MAP drop", "rows": sorted(suspect)})

    # Assessability follows hypnosis and the charted T, not the stay's diagnosis.
    allgcs = c.series("gcs_total")
    observed, pre, normal = [], [], []
    for r in [r for r in allgcs if time(r["event_time"]) > lo]:
        when, v = time(r["event_time"]), number(r)
        tagged = "T" in r.get("value_text", "")
        sedated = any(x["drug_key"] in HYPNOTICS for x in c.running(when))
        if tagged:
            eye, mot = c.value("gcs_eye", when), c.value("gcs_motor", when)
            v = eye + mot + 1 if eye is not None and mot is not None else v
        gcs_band = lambda v: band(v, [15, 13, 10 if version == 1 else 9, 6], True)
        obs = gcs_band(v)
        default = obs
        if sedated or tagged:
            earlier = [x for x in allgcs if time(x["event_time"]) < when and "T" not in x.get("value_text", "")
                       and not any(m["drug_key"] in HYPNOTICS for m in c.running(time(x["event_time"])))]
            default = gcs_band(number(earlier[-1])) if earlier else 0
            if version == 2 and tagged and not sedated:
                mot = c.value("gcs_motor", when)
                default = {6: 0, 5: 1, 4: 2, 3: 3, 2: 4, 1: 4}.get(mot, 0)
        if version == 2 and sedated:
            # SOFA-2 Table 2, footnote c: the sedated score is fixed; no alternative.
            obs = default
        observed.append(obs)
        pre.append(default)
        normal.append(default if version == 2 and sedated else (0 if tagged or sedated else obs))
    scores["cns"] = max(pre, default=0)
    flags["cns"] = any(x != scores["cns"] for x in (max(observed, default=0), max(normal, default=0)))
    if not pre:
        old = c.series("gcs_total", lo, start=lo - DAY)
        flags["cns"] = any(number(r) is not None and number(r) < 15 for r in old)

    thresholds = [110, 171, 300, 440.000001] if version == 1 else [110, 170, 300]
    creatinine = c.series("creatinine", start=lo)
    cr = max((number(r) for r in creatinine), default=None)
    cr_band = lambda v: band(v, thresholds, inclusive=version == 1)
    cr_options = [band(cr / 88.4, [1.2, 2, 3.5, 5] if version == 1 else [1.2, 2, 3.5],
                       inclusive=version == 1)] if cr is not None else [
        cr_band(max((number(r) for r in c.series("creatinine", lo, start=lo - DAY)), default=None))]
    renal_options, val = [], cr_band(cr)
    if version == 1:
        u = c.urine(at, 24, coverage=1)
        us = 4 if u and u[1] < 200 else (3 if u and u[1] < 500 else 0)
        val = max(val, us)
        renal_options.extend(max(x, us) for x in cr_options)
        alt = c.urine(at, 24)
        renal_options.append(max(val, 4 if alt and alt[1] * 24 / alt[2] < 200 else
                                 (3 if alt and alt[1] * 24 / alt[2] < 500 else 0)))
    else:
        potassium = c.series("k", start=lo) + c.series("gas_k", start=lo)
        high_k = any(number(r) >= 6 for r in potassium)
        acid = any(number(r) <= 7.2 and c.value("gas_hco3", time(r["event_time"]), 0.01, 99) <= 12
                   for r in c.series("gas_ph", start=lo))
        def urinary(weight="default", every=False):
            points, oliguria = 0, False
            for when in range(math.floor(lo / HOUR + 1) * 3600, int(at) + 1, 3600):
                for h, threshold, score in ((6, 0.5, 1), (12, 0.5, 2), (24, 0.3, 3), (12, 1e-12, 3)):
                    u = c.urine(when, h, weight=weight, every=every)
                    if u and u[0] < threshold - (1e-9 if threshold > 0.01 else 0):
                        points = max(points, score)
                seven = c.urine(when, 7, weight=weight, every=every)
                oliguria |= bool(seven and seven[2] > 6 and seven[0] < 0.3 - 1e-9)
            return points, oliguria

        def renal(points, creatinine_value, urine):
            u_points, oliguria = urine
            qualifies = (creatinine_value is not None and creatinine_value > 110) or oliguria
            return 4 if qualifies and (high_k or acid) else max(points, u_points)

        default_urine = urinary()
        val = renal(val, cr, default_urine)
        renal_options.extend(renal(cr_band(cr), cr, urinary(weight=w)) for w in ("measured", "admission", "pbw"))
        renal_options.append(renal(cr_band(cr), cr, urinary(every=True)))
        renal_options.extend(renal(x, cr, default_urine) for x in cr_options)
    rrt = any(r["procedure_key"] in RRT and time(r["start_time"]) <= at
              and (r.get("end_time") is None or time(r["end_time"]) > lo) for r in c.summary()["procedures"])
    if rrt:
        if version == 2:
            val, renal_options = 4, []
        else:
            renal_options.append(4)
    scores["renal"], flags["renal"] = val, any(x != val for x in renal_options)
    c.evidence.append({"renal_alternatives": renal_options})
    c.evidence.append({"components": scores, "component_flags": flags})
    return (scores[component], flags[component]) if component else (sum(scores.values()), any(flags.values()))


def derived(c, prompt):
    t = c.t
    if "noradrenaline-equivalent" in prompt:
        value = norequivalent(c, t)
        alt = [norequivalent(c, t, policy=p) for p in ("measured", "as_charted")] + [norequivalent(c, t, extended=False)]
        return value, any(abs(x - value) > 0.01 for x in alt)
    if "fluid balance" in prompt:
        return c.fluid_total(t - DAY, t), False
    if "PaO2/FiO2" in prompt:
        g = c.gases(t)
        if not g:
            raise ValueError("no arterial gas with paired FiO2")
        c.cite(g[-1][0])
        earlier = [x for x in g if not x[2]]
        return g[-1][1], bool(g[-1][2] and (not earlier or abs(earlier[-1][1] - g[-1][1]) > 5))
    if "SpO2/FiO2" in prompt:
        rows = c.series("spo2", start=t - 4 * HOUR)
        rows = [r for r in rows if c.fio2(time(r["event_time"]))]
        r = rows[-1]
        c.cite(r)
        allrows = c.series("spo2")
        index = next(i for i, x in enumerate(allrows) if x["row_id"] == r["row_id"])
        return number(r) / c.fio2(time(r["event_time"])), isolated_drop("spo2", allrows, index)
    if "anion gap" in prompt or "sodium corrected" in prompt:
        sodium = c.last("na", hours=24) or c.last("gas_na", hours=24)
        if "anion gap" in prompt:
            others = [c.last("cl", hours=24), c.last("gas_hco3", hours=24)]
            value = number(sodium) - sum(number(r) for r in others)
            flag = False
        else:
            others = [c.last("glucose", hours=24) or c.last("gas_glucose", hours=24)]
            correction = max(0, (number(others[0]) - 5.5506) / 5.5506)
            value = round(number(sodium) + 1.6 * correction, 1)
            flag = abs(round(number(sodium) + 2.4 * correction, 1) - value) > 1 + 1e-9
        rows = [sodium] + others
        c.cite(*rows)
        return value, flag or max(time(r["event_time"]) for r in rows) - min(time(r["event_time"]) for r in rows) > HOUR
    if "change in lactate" in prompt:
        rows = c.series("gas_lactate")
        a = rows[-1]
        near = [r for r in rows[:-1] if abs(time(r["event_time"]) - (t - 6 * HOUR)) <= HOUR]
        b = min(near, key=lambda r: abs(time(r["event_time"]) - (t - 6 * HOUR)))
        c.cite(a, b)
        value = round(number(a) - number(b), 2)
        return value, False  # scored as charted (no threshold margin)
    if "shock index" in prompt:
        hr = c.series("hr", start=t - 2 * HOUR)
        candidates = []
        for key in ("sbp_art", "sbp_nibp"):
            for s in c.series(key, start=t - 2 * HOUR):
                h = [r for r in hr if r["event_time"] == s["event_time"]]
                if h:
                    candidates.append((key == "sbp_art", time(s["event_time"]), h[-1], s))
        _, _, h, s = max(candidates, key=lambda x: x[:2])
        c.cite(h, s)
        return number(h) / number(s), jump("sbp_art", c.series("sbp_art", at=time(s["event_time"])))
    raise ValueError("unrecognised score prompt")


def medication(c, p):
    t, lo = c.t, c.t - DAY
    dm, km = re.search(r"\(drug key (\w+)\)", p), re.search(r"latest (\w+) prescription", p)
    drug, kind = dm[1] if dm else None, km[1] if km else None
    rx = c.pages("get_prescriptions", "prescriptions", history=True)
    by_id = {r["row_id"]: r for r in rx}
    same = [r for r in rx if r["drug_key"] == drug and (kind is None or r["kind"] == kind)]
    latest = max(same, key=lambda r: time(r["event_time"])) if same else None
    if p.startswith("Which drugs have"):
        kinds = {"regular"} if "a regular prescription" in p else {"infusion", "protocol", "pca"}
        return present(r["drug_key"] for r in rx if r["kind"] in kinds and r["state"] in ("active", "on_hold")
                       and r["drug_key"] != "oxygen"), False
    if p.startswith("What is the state"):
        c.cite(latest)
        return latest["state"], False
    if p.startswith("Which prescriptions were stopped"):
        return present(r["drug_key"] + ":" + r.get("stop_reason", "") for r in rx
                       if lo < (time(r.get("stop_time")) or 0) <= t and r["kind"] != "once"
                       and r.get("stop_reason") != "changed"), False
    if p.startswith("Which drugs had a prescription replaced"):
        return present(r["drug_key"] for r in rx if r.get("replaces_row_id") in by_id
                       and lo < time(r["start_time"]) <= t and r["drug_key"] != "oxygen"), False
    if p.startswith("The latest"):
        old = by_id[latest["replaces_row_id"]]
        fields = re.search(r"between the two: (.+?)\?", p)[1].split(", ")
        c.cite(old, latest)
        return [f for f in fields if old.get(f) != latest.get(f)], False
    if p.startswith("Which regular doses that fell"):
        return present(r["drug_key"] + ":" + o["omission_code"] for r in rx for o in r.get("omissions", [])
                       if lo < time(o["due_time"]) <= t), False
    if p.startswith("When does the next"):
        r = next(r for r in same if r.get("next_due_time"))
        c.cite(r)
        return r["next_due_time"], bool(r.get("planned_end_time") and time(r["planned_end_time"]) <= time(r["next_due_time"]))
    if p.startswith("Which regular doses of the courses"):
        given = c.meds(False)
        overdue = []
        for cur in rx:
            if cur["kind"] != "regular" or cur["state"] not in ("active", "on_hold"):
                continue
            chain, r = [], cur
            while r and r["row_id"] not in chain and r["drug_key"] == cur["drug_key"]:
                chain.append(r["row_id"])
                r = by_id.get(r.get("replaces_row_id"))
            first = min(time(by_id[k]["start_time"]) for k in chain)
            done = {time(g["due_time"]) for g in given if g.get("prescription_id") in chain and g.get("due_time")}
            done.update(time(o["due_time"]) for k in chain for o in by_id[k].get("omissions", []))
            for k in chain:
                r = by_id[k]
                for due in map(time, r.get("due_times", [])):
                    held = any(time(h["start_time"]) <= due < (time(h.get("end_time")) or math.inf) for h in r["holds"])
                    if lo < due <= t - HOUR and due != first and due not in done and not held:
                        overdue.append(cur["drug_key"])
        return present(overdue), False
    if p.startswith("What happened to the dose"):
        due = re.search(r"due at (\S+): was", p)[1]
        for g in c.meds(False, drug):
            if g.get("due_time") == due:
                c.cite(g)
                return g["timing"], False
        return next(o["omission_code"] for r in same for o in r.get("omissions", []) if o["due_time"] == due), False
    if p.startswith(("When was the latest dose", "How many doses", "What total dose", "On which day")):
        rows = c.meds(False, drug)
        if p.startswith("When was"):
            return max((r["start_time"] for r in rows), default="not_given"), False
        if p.startswith("On which"):
            cur = max((r for r in same if r["state"] in ("active", "on_hold")), key=lambda r: time(r["event_time"]))
            chain = []
            while cur and cur["row_id"] not in chain and cur["drug_key"] == drug:
                chain.append(cur["row_id"])
                cur = by_id.get(cur.get("replaces_row_id"))
            start = min(time(r["start_time"]) for r in rows if r.get("prescription_id") in chain)
            return math.floor(t / DAY) - math.floor(start / DAY) + 1, False
        window = [r for r in rows if lo < time(r["start_time"]) <= t]
        if p.startswith("How many"):
            return len(window), False
        # Each dose that started in the window counts in full; one that started before it does not.
        return sum(r.get("dose") or 0 for r in window), False
    running = c.running(drug=drug)
    if p.startswith("Which continuous"):
        return present(r["drug_key"] for r in running), False
    r = max(running, key=lambda x: time(x["start_time"])) if running else None
    if p.startswith("What is the infusion rate"):
        c.cite(r)
        return r["rate"] if r else 0, False
    if p.startswith("At what rate in mL/h"):
        c.cite(r, by_id[r["prescription_id"]])
        amount = r["rate"] * (60 if r["rate_unit"].endswith("/min") else 1)
        amount *= r["weight_used_kg"] if "/kg/" in r["rate_unit"] else 1
        return amount / by_id[r["prescription_id"]]["conc_value"], False
    if p.startswith("How much"):
        total = 0
        for s in c.meds(drug=drug):
            hours = max(0, min(time(s.get("end_time")) or t, t) - max(time(s["start_time"]), lo)) / HOUR
            total += hours * (s.get("rate") or 0) * (60 if s["rate_unit"].endswith("/min") else 1) * (
                s["weight_used_kg"] if "/kg/" in s["rate_unit"] else 1)
        return total, False
    if p.startswith("Since when"):
        rows, seen = c.meds(drug=drug), set()
        while r["row_id"] not in seen:
            seen.add(r["row_id"])
            prev = [s for s in rows if s.get("end_time") == r["start_time"] and s["rate"] == r["rate"]
                    and time(s["start_time"]) < time(r["start_time"])]
            if not prev:
                return r["start_time"], False
            r = max(prev, key=lambda s: time(s["start_time"]))
    raise ValueError("unrecognised medication prompt")


def read(task, call):
    c = Chart(task, call)
    family, prompt, t = task["family"], task["prompt"], c.t
    flag = False
    if family in ("latest_value", "trend"):
        key = re.search(r"\(item key (\w+)\)", prompt)[1]
        rows = c.series(key)
        latest = rows[-1]
        value = number(latest) if number(latest) is not None else latest["value_text"]
        flag = UNCOMMENTED_JUMP and jump(key, rows)
        c.cite(latest)
        if family == "trend":
            first = next(r for r in rows if time(r["event_time"]) > time(task["window_start"]))
            value -= number(first)
            c.cite(first)
    elif family == "pending":
        value = present(r["order_key"] for r in c.fetch("get_pending")["pending"])
    elif family == "revision":
        end = time(re.search(r"window start to (\S+),", prompt)[1])
        start = time(task["window_start"])
        before, after = c.fluid_total(start, end, end), c.fluid_total(start, end)
        value = round(after - before, 1)
        c.evidence.append({"earlier_balance": before, "later_balance": after})
    elif family == "update":
        criteria = (("lactate_high", "gas_lactate", 2, True), ("potassium_high", "k", 5.5, True),
                    ("sodium_low", "na", 135, False), ("creatinine_high", "creatinine", 120, True),
                    ("haemoglobin_low", "hb", 80, False), ("platelets_low", "platelets", 100, False),
                    ("ph_low", "gas_ph", 7.3, False), ("glucose_high", "glucose", 10, True))
        states, alternatives = [], []
        for at in (time(task["window_start"]), t):
            state, alt = {}, {}
            for key, item, threshold, above in criteria:
                rows = c.series(item, at, known=at)
                v = number(rows[-1]) if rows else None
                u = number(rows[-2]) if UNCOMMENTED_JUMP and jump(item, rows) else v
                state[key] = v is not None and (v > threshold + 1e-9 if above else v < threshold - 1e-9)
                alt[key] = u is not None and (u > threshold + 1e-9 if above else u < threshold - 1e-9)
                c.cite(rows[-1] if rows else None)
            states.append(state)
            alternatives.append(alt)
        value = present(k for k in states[0] if states[0][k] != states[1][k])
        flag = value != present(k for k in alternatives[0] if alternatives[0][k] != alternatives[1][k])
    elif family == "first_time":
        if "KDIGO" in prompt:
            value, flag = kidney_result(c, first=True)
        else:
            rows = c.meds(drug="noradrenaline") if "noradrenaline" in prompt else [
                r for r in c.summary()["procedures"] if r["procedure_key"] == "intubation"]
            if "noradrenaline" in prompt:
                rows = [r for r in rows if (r.get("rate") or 0) > 0]
            value = min((r["start_time"] for r in rows), default="not_met")
    elif family == "medication":
        value, flag = medication(c, prompt)
    elif family == "score_at_time":
        if "SOFA" in prompt:
            m = re.search(r"SOFA (.+) component", prompt)
            component = m[1].replace("central nervous system", "cns") if m else None
            value, flag = sofa(c, 2 if "SOFA-2" in prompt else 1, component)
        elif "KDIGO" in prompt:
            value, flag = kidney_result(c)
        else:
            value, flag = derived(c, prompt)
    else:
        raise ValueError("unrecognised task family")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite reader result")
        value = round(value, 6)
    return {"answer": value, "boundary_flag": bool(flag),
            "note": json.dumps({"label": LABEL, "evidence": c.evidence}, sort_keys=True)}


def install_firewall():
    """Deny runtime I/O, imports and code execution after standard-library bootstrap.

    Defence for this reviewed deterministic program, not a general hostile-Python
    sandbox. The broker separately enforces the public episode capability.
    """
    # Preload datetime's optional formatter before imports are closed.
    dt.datetime.now(dt.timezone.utc).strftime("%Y")

    def audit(event, args):
        if event in ("open", "import", "exec", "compile", "sys._getframe", "code.__new__", "function.__new__") \
                or event.startswith(("os.", "socket.", "subprocess.", "ctypes.", "shutil.")):
            raise PermissionError("reader firewall: " + event)
    sys.addaudithook(audit)


def main():
    install_firewall()
    task = json.loads(sys.stdin.readline())

    def call(name, arguments):
        print(json.dumps({"call": name, "arguments": arguments}), flush=True)
        return json.loads(sys.stdin.readline())

    prediction = read(task, call)
    print(json.dumps({"prediction": prediction}, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
