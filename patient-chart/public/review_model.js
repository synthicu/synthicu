/** Pure projections over one already server-filtered chart DTO.
 * No fetch, persistence, clinical inference, or reconstruction occurs here.
 * The server cutoff is authoritative; a viewing window only selects its rows.
 * @typedef {{stayId:string, table:string, rowId:string}} SourceRef
 * @typedef {{start:string,end:string,rangeHours:number,atCutoff:boolean,adjustments:readonly string[]}} ResolvedWindow
 * @typedef {{row_id:string,stay_id:string,event_time:string,available_time:string,status:string,[key:string]:unknown}} SourceRow
 * @typedef {{table:string,row:SourceRow,ref:SourceRef,history:boolean}} SourceEntry
 */

export const WINDOW_HOURS = Object.freeze([6, 12, 24, 48, 72]);
const HOUR_US = 3_600_000_000n;
const INVALID = new Set(["cancelled", "entered_in_error"]);
const TABLES = Object.freeze([
  "patients",
  "admissions",
  "discharges",
  "chart_events",
  "lab_results",
  "orders",
  "micro_results",
  "imaging_reports",
  "medication_administrations",
  "prescriptions",
  "prescription_holds",
  "dose_omissions",
  "allergies",
  "fluid_io",
  "procedures",
  "conditions",
  "notes",
]);
const SPECIMEN_TABLES = new Set(["orders", "lab_results", "micro_results"]);
const NUMERIC_TABLES = new Set(["chart_events", "lab_results"]);

// Canonical UTC timestamps come from the DTO. Reject noncanonical route inputs
// rather than silently rounding fractional seconds or accepting calendar overflow.
function micros(value) {
  if (typeof value !== "string") return null;
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?Z$/.exec(
    value,
  );
  if (!match) return null;
  const milliseconds = Date.parse(match[1] + "Z");
  if (
    !Number.isFinite(milliseconds) ||
    new Date(milliseconds).toISOString().slice(0, 19) !== match[1]
  )
    return null;
  return BigInt(milliseconds) * 1000n + BigInt((match[2] || "").padEnd(6, "0"));
}
function iso(value) {
  let seconds = value / 1_000_000n,
    fraction = value % 1_000_000n;
  if (fraction < 0n) {
    seconds -= 1n;
    fraction += 1_000_000n;
  }
  const base = new Date(Number(seconds * 1000n)).toISOString().slice(0, 19);
  return base + (fraction ? "." + String(fraction).padStart(6, "0") : "") + "Z";
}

/** Exact comparison for canonical UTC timestamps; null means invalid input. */
export function compareTimes(a, b) {
  const first = micros(a),
    second = micros(b);
  return first === null || second === null
    ? null
    : first < second
      ? -1
      : first > second
        ? 1
        : 0;
}

/** @returns {ResolvedWindow} */
export function resolveWindow(chart, { range = "12", windowEnd = "" } = {}, allowedHours = WINDOW_HOURS) {
  const cutoff = micros(chart?.cutoff);
  if (cutoff === null) throw new TypeError("A valid chart cutoff is required.");
  const adjustments = [];
  const requestedHours = Number(range);
  const rangeHours = allowedHours.includes(requestedHours)
    ? requestedHours
    : (allowedHours.includes(12) ? 12 : allowedHours[0]);
  if (!allowedHours.includes(requestedHours)) adjustments.push("invalid-range");
  let end = windowEnd ? micros(windowEnd) : cutoff;
  if (end === null) {
    end = cutoff;
    adjustments.push("invalid-end");
  }
  if (end > cutoff) {
    end = cutoff;
    adjustments.push("future-end");
  }
  return Object.freeze({
    start: iso(end - BigInt(rangeHours) * HOUR_US),
    end: iso(end),
    rangeHours,
    atCutoff: end === cutoff,
    adjustments: Object.freeze(adjustments),
  });
}

/** Move exactly one displayed span; later moves stop at the server cutoff. */
export function shiftWindow(chart, options, direction, allowedHours = WINDOW_HOURS) {
  if (direction !== -1 && direction !== 1)
    throw new TypeError("Window direction must be -1 or 1.");
  const current = resolveWindow(chart, options, allowedHours);
  return resolveWindow(chart, {
    range: current.rangeHours,
    windowEnd: iso(
      micros(current.end) + BigInt(direction * current.rangeHours) * HOUR_US,
    ),
  }, allowedHours);
}

/** Inclusive point display boundaries; does not mutate or re-authorize rows.
 * @param {readonly SourceRow[]} rows
 * @param {Pick<ResolvedWindow,'start'|'end'>} window
 */
export function selectWindowRows(rows, window, field = "event_time") {
  if (field !== "event_time" && field !== "available_time")
    throw new TypeError("Unsupported window time field.");
  const start = micros(window?.start),
    end = micros(window?.end);
  if (start === null || end === null || start > end) return [];
  return rows.filter((row) => {
    const value = micros(row[field]);
    return value !== null && value >= start && value <= end;
  });
}

/** This counts source availability timestamps, not all observed DTO changes. */
export function selectAvailableSince(
  index,
  since,
  { includeNoteHistory = false } = {},
) {
  const start = micros(since),
    end = micros(index?.cutoff);
  if (start === null || end === null || start > end) return [];
  const entries = includeNoteHistory
    ? [
        ...index.entries.filter((entry) => entry.table !== "notes"),
        ...index.historyNotes,
      ]
    : index.entries;
  return entries
    .filter((entry) => {
      const value = micros(entry.row.available_time);
      return value !== null && value > start && value <= end;
    })
    .sort(
      (a, b) =>
        compareTimes(b.row.available_time, a.row.available_time) ||
        compareTimes(b.row.event_time, a.row.event_time) ||
        recordRefKey(a.ref).localeCompare(recordRefKey(b.ref)),
    );
}

/** @param {SourceRef} ref */
export function recordRefKey(ref) {
  return JSON.stringify([ref.stayId, ref.table, ref.rowId]);
}
export const numericSeriesKey = (table, itemKey, unit) =>
  JSON.stringify([table, itemKey ?? "", unit ?? null]);
const chronological = (a, b) =>
  compareTimes(a.event_time, b.event_time) ||
  compareTimes(a.available_time, b.available_time) ||
  a.row_id.localeCompare(b.row_id);
function entryFor(table, row, history = false) {
  return Object.freeze({
    table,
    row,
    history,
    ref: Object.freeze({ stayId: row.stay_id, table, rowId: row.row_id }),
  });
}

/** Merge currently displayed rows with available historical extras. Current
 * records win duplicate IDs; this never changes primary current-only views. */
export function availableSourceRows(chart, table) {
  const rows=new Map();
  for(const row of chart?.tables?.[table] || [])rows.set(row.row_id,row);
  for(const row of chart?.history?.[table] || [])if(!rows.has(row.row_id))rows.set(row.row_id,row);
  return [...rows.values()];
}

/** Exact numeric equivalence excludes ONLY row_id. Every other own field,
 * including availability, status, correction links and comments, is significant.
 * Grouping never modifies source rows; records preserves all provenance IDs. */
function observationKey(row) {
  return JSON.stringify(Object.keys(row).filter(key => key !== "row_id").sort()
    .map(key => [key, typeof row[key], Object.is(row[key], -0) ? "-0" : row[key]]));
}
export function distinctObservations(rows) {
  const groups = [], numeric = new Map();
  for (const row of rows) {
    if (typeof row.value_num !== "number" || !Number.isFinite(row.value_num)) {
      groups.push({ row, records: [row] });
      continue;
    }
    const key = observationKey(row);
    if (numeric.has(key)) numeric.get(key).records.push(row);
    else { const group = { row, records: [row] }; numeric.set(key, group); groups.push(group); }
  }
  return groups;
}

/** One-pass conflict summary for flowsheets. Compare exact event instants and
 * recorded values/units, without repeated nearest-cursor scans or numeric dedup. */
export function hasAmbiguousObservations(rows) {
  const values = new Map();
  for (const row of rows) {
    if (INVALID.has(row.status)) continue;
    const event = micros(row.event_time);
    if (event === null) continue;
    const key = String(event), value = JSON.stringify([row.value_num ?? null,row.value_text ?? null,row.unit ?? null]);
    if (values.has(key) && values.get(key) !== value) return true;
    values.set(key,value);
  }
  return false;
}

/** Select observations, never a clinical winner among same-event candidates.
 * latest selects the latest event; a cursor uses its explicit axis, including
 * all equally near anchors. Each anchor expands to all same-event candidates
 * in these already cutoff/window-filtered rows. Availability positions therefore
 * remain inspectable without making later arrival clinical precedence.
 * Correction resolution belongs to the server's current-row projection. */
export function observationCandidates(rows, { time = null, field = "event_time" } = {}) {
  if (!["event_time", "available_time"].includes(field)) throw new TypeError("Unsupported observation axis.");
  const groups = distinctObservations(rows.filter(row => !INVALID.has(row.status) && micros(row.event_time) !== null));
  const cursor = time === null ? null : micros(time);
  if (time !== null && cursor === null) return { groups: [], ambiguous: false };
  let anchors = [], best = null;
  for (const group of groups) {
    const value = micros(group.row[time === null ? "event_time" : field]);
    if (value === null) continue;
    const distance = cursor === null ? -value : value > cursor ? value - cursor : cursor - value;
    if (best === null || distance < best) { best = distance; anchors = [group]; }
    else if (distance === best) anchors.push(group);
  }
  const events = new Set(anchors.map(group => String(micros(group.row.event_time))));
  const candidates = groups.filter(group => events.has(String(micros(group.row.event_time))));
  return { groups: candidates, ambiguous: hasAmbiguousObservations(candidates.map(group => group.row)) };
}

/** One ephemeral index per DTO. Collection arrays are detached and frozen;
 * source row references are retained unchanged. Treat returned Maps as readonly.
 * byRef includes current rows plus available source-history refs, current wins.
 * entries is current-only; historyByTable and historyNotes expose available versions.
 */
export function buildChartIndex(chart) {
  const byTable = new Map(),
    byRef = new Map(),
    bySpecimen = new Map(),
    numericSeries = new Map();
  const entries = [],
    historyByTable = new Map();
  const stayId = chart?.patient?.stay_id;
  if (!stayId || micros(chart?.cutoff) === null)
    throw new TypeError("A valid patient chart is required.");
  // Allergy source references retain available history, not future versions.
  // Current status still comes from the server's resolved patient projection.
  const sourceVisible = (table, row) => row.stay_id === stayId &&
    (table !== "allergies" || [row.event_time, row.available_time]
      .every(time => [0, -1].includes(compareTimes(time, chart.cutoff))));
  for (const table of TABLES) {
    const rows = (chart.tables?.[table] || []).filter(
      (row) => sourceVisible(table, row),
    );
    byTable.set(table, Object.freeze(rows));
    for (const row of rows) {
      const entry = entryFor(table, row),
        key = recordRefKey(entry.ref);
      entries.push(entry);
      byRef.set(key, entry);
      if (
        SPECIMEN_TABLES.has(table) &&
        typeof row.specimen_id === "string" &&
        row.specimen_id
      ) {
        if (!bySpecimen.has(row.specimen_id))
          bySpecimen.set(row.specimen_id, []);
        bySpecimen.get(row.specimen_id).push(entry);
      }
      if (
        NUMERIC_TABLES.has(table) &&
        !INVALID.has(row.status) &&
        typeof row.value_num === "number" &&
        Number.isFinite(row.value_num)
      ) {
        const token = numericSeriesKey(table, row.item_key, row.unit);
        if (!numericSeries.has(token))
          numericSeries.set(token, {
            token,
            table,
            itemKey: row.item_key || "",
            unit: row.unit ?? null,
            rows: [],
          });
        numericSeries.get(token).rows.push(row);
      }
    }
  }
  for (const table of TABLES) {
    const seen=new Set(), historicalEntries=[];
    for (const row of [...(chart.history?.[table] || []),...(byTable.get(table) || [])]) {
      if(!sourceVisible(table,row))continue;
      const historical=entryFor(table,row,true), key=recordRefKey(historical.ref);
      if(seen.has(key))continue;
      seen.add(key);
      const entry=byRef.get(key)||historical;
      historicalEntries.push(entry);
      if(!byRef.has(key))byRef.set(key,entry);
    }
    historyByTable.set(table,Object.freeze(historicalEntries));
  }
  for (const [key, value] of bySpecimen)
    bySpecimen.set(key, Object.freeze(value));
  for (const [key, series] of numericSeries)
    numericSeries.set(
      key,
      Object.freeze({
        ...series,
        rows: Object.freeze(distinctObservations(series.rows.sort(chronological)).map(group => group.row)),
        storedRows: Object.freeze([...series.rows]),
      }),
    );
  return Object.freeze({
    stayId,
    cutoff: chart.cutoff,
    byTable,
    byRef,
    bySpecimen,
    numericSeries,
    entries: Object.freeze(entries),
    historyByTable,
    historyNotes: historyByTable.get("notes"),
  });
}

/** Current numeric source series in an inclusive event window, no unit merging. */
export function groupNumericSeries(index, window) {
  return [...index.numericSeries.values()]
    .map((series) => ({
      ...series,
      rows: selectWindowRows(series.rows, window),
      storedRows: selectWindowRows(series.storedRows, window),
    }))
    .filter((series) => series.rows.length);
}

/** Prebucket rows once for wall-clock hourly columns. Rows must already be
 * selected for the exact visible window; milliseconds are sufficient for hours.
 */
export function bucketRowsByHour(rows, columns) {
  const result = new Map(columns.map((column) => [column.key, []]));
  for (const row of rows) {
    const time = Date.parse(row.event_time);
    if (!Number.isFinite(time)) continue;
    const key = String(Math.floor(time / 3_600_000) * 3_600_000);
    result.get(key)?.push(row);
  }
  return result;
}

/** One pass supports specimen-column and other explicit display-key indexing. */
export function bucketRowsByKey(rows, keyForRow) {
  const result = new Map();
  for (const row of rows) {
    const key = keyForRow(row);
    if (!result.has(key)) result.set(key, []);
    result.get(key).push(row);
  }
  return result;
}

/** Same conservative volume rules as fluidBalance, with exact interval edges.
 * This projection is required for independently selected microsecond windows:
 * Date-based interval classification can cross a boundary after truncation.
 * Only fluid source volume_ml contributes; source rows are never modified.
 */
export function documentedFluidBalance(rows, window, { totalsOnly = false } = {}) {
  const start = micros(window?.start),
    end = micros(window?.end);
  if (
    start === null ||
    end === null ||
    start >= end ||
    (!totalsOnly && end - start > 72n * HOUR_US)
  ) {
    return {
      intake: null,
      output: null,
      balance: null,
      hours: [],
      records: [],
      excluded: [],
      partial: true,
    };
  }
  const seen = new Set(),
    included = [],
    excluded = [];
  for (const row of rows) {
    const from = micros(row.period_start),
      to = micros(row.event_time);
    if ((to !== null && to <= start) || (from !== null && from >= end))
      continue;
    let reason = "";
    if (seen.has(row.row_id)) reason = "Duplicate record identifier";
    else if (INVALID.has(row.status)) reason = "Invalidated source record";
    else if (from === null || to === null || from >= to)
      reason = "Interval not established";
    else if (from < start || to > end)
      reason = "Interval crosses accounting window";
    else if (!["in", "out"].includes(row.direction))
      reason = "Direction not supported";
    else if (
      typeof row.volume_ml !== "number" ||
      !Number.isFinite(row.volume_ml) ||
      row.volume_ml < 0
    )
      reason = "Volume not documented or unsupported";
    seen.add(row.row_id);
    if (reason) excluded.push({ row, reason });
    else included.push({ row, from, to });
  }
  const groups = new Map(),
    ambiguous = new Set();
  for (const entry of included) {
    const key = JSON.stringify([entry.row.direction, entry.row.category]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(entry);
  }
  for (const group of groups.values()) {
    group.sort((a, b) => (a.from < b.from ? -1 : a.from > b.from ? 1 : 0));
    let previous = null;
    for (const entry of group) {
      if (previous && entry.from < previous.to) {
        ambiguous.add(previous);
        ambiguous.add(entry);
      }
      if (!previous || entry.to > previous.to) previous = entry;
    }
  }
  const accepted = included.filter((entry) => !ambiguous.has(entry));
  for (const entry of ambiguous)
    excluded.push({
      row: entry.row,
      reason: "Overlapping intervals in the same category",
    });
  // Clock-hour bins are clipped at the selected boundaries. Accepted interval
  // amounts are never split: a whole interval fits one bin, or it is attributed
  // once to that bin's separately labelled completed-longer-interval amount.
  const hours = [];
  for (let from = start; !totalsOnly && from < end;) {
    const nextClockHour = (from / HOUR_US + 1n) * HOUR_US;
    const to = nextClockHour < end ? nextClockHour : end;
    hours.push({ start: iso(from), end: iso(to), intake: null, output: null,
      balance: null, cumulative: 0, records: [], unallocated: [] });
    from = to;
  }
  for (const entry of totalsOnly ? [] : accepted) {
    const hour = hours.find(bin => entry.to > micros(bin.start) && entry.to <= micros(bin.end));
    (entry.from >= micros(hour.start) ? hour.records : hour.unallocated).push(entry.row);
  }
  const sum = (records, direction) => {
    const values = records.filter((row) => row.direction === direction);
    return values.length
      ? values.reduce((total, row) => total + row.volume_ml, 0)
      : null;
  };
  let runningIn = 0,
    runningOut = 0;
  for (const hour of hours) {
    hour.intake = sum(hour.records, "in");
    hour.output = sum(hour.records, "out");
    hour.balance =
      hour.intake !== null && hour.output !== null
        ? hour.intake - hour.output
        : null;
    const completed = hour.records.concat(hour.unallocated);
    hour.completedIntake = sum(completed, "in");
    hour.completedOutput = sum(completed, "out");
    runningIn += sum(completed, "in") || 0;
    runningOut += sum(completed, "out") || 0;
    hour.cumulative = runningIn - runningOut;
  }
  const records = accepted.map((entry) => entry.row),
    intake = sum(records, "in"),
    output = sum(records, "out");
  return {
    intake,
    output,
    balance: intake !== null && output !== null ? intake - output : null,
    hours,
    records,
    excluded,
    partial: true,
  };
}

/** Signed exact microsecond difference when safely representable as a Number.
 * A display window is at most72 hours, well within that exact integer range.
 */
export function timeDifferenceMicros(a, b) {
  const first = micros(a),
    second = micros(b);
  if (first === null || second === null) return null;
  const difference = first - second;
  return difference > BigInt(Number.MAX_SAFE_INTEGER) ||
    difference < BigInt(Number.MIN_SAFE_INTEGER)
    ? null
    : Number(difference);
}

/** Preserve the exact window origin while converting a UI minute offset. */
export function windowCursorTime(window, minutes) {
  const start = micros(window?.start),
    end = micros(window?.end),
    value = Number(minutes);
  if (start === null || end === null || start > end || !Number.isFinite(value))
    return null;
  const offset = BigInt(Math.round(Math.max(0, value) * 60_000_000));
  return iso(start + offset > end ? end : start + offset);
}
