/** Viewer-only projections of the server's current, cutoff-filtered visible DTO.
 * No source history, hidden tables, prescribing rules or inferred treatment.
 */
import { compareTimes, timeDifferenceMicros, selectWindowRows, observationCandidates, documentedFluidBalance, resolveWindow, shiftWindow } from './review_model.js';
import { isNumber } from './chart_helpers.js';

export const COLUMN_HOURS = Object.freeze([1, 2, 4, 6, 8, 12, 24]);
export const GRID_SPANS = Object.freeze([24, 42, 48, 72, 84, 96, 144, 168, 192, 252, 288, 336, 504]);
const HOUR = 3_600_000;
const INVALID = new Set(['cancelled', 'entered_in_error']);
// The proposed defaults and display membership live here together.
// These are display groups, not clinical classifications or prescribing advice.
const observations = (label, keys) => ({ label, kind: 'observations', keys });
const medicines = (label, keys, dosesOnly = false) => ({ label, kind: 'medicines', keys, dosesOnly });
const FLUIDS = ['hartmanns', 'plasmalyte', 'saline_09', 'glucose_10', 'glucose_50', 'enteral_feed'];
const INSULIN = ['insulin_fixed', 'insulin_variable', 'insulin_sc_basal', 'insulin_soluble'];
const SEDATION = ['propofol', 'alfentanil', 'midazolam', 'morphine', 'morphine_pca', 'morphine_oral', 'epidural_levobupivacaine_fentanyl', 'paracetamol'];
export const GRID_BANDS = Object.freeze({
  vitals: observations('Vitals', ['temp', 'hr', 'sbp_art', 'dbp_art', 'map_art', 'sbp_nibp', 'dbp_nibp', 'map_nibp', 'rr_total', 'rr', 'spo2']),
  heart: observations('Heart rate', ['hr']),
  vasopressors: medicines('Vasopressors', ['noradrenaline', 'metaraminol', 'vasopressin']),
  respiratory: observations('Respiratory', ['o2_device', 'fio2', 'o2_flow', 'hfnc_flow', 'cpap', 'rr_total', 'prone']),
  ventilation: observations('Ventilation', ['rr_set', 'peep', 'vt_set', 'vent_mode']),
  gases: { label: 'Blood gases', kind: 'gases' },
  fluids: medicines('Fluids and feed', FLUIDS),
  boluses: medicines('Fluid boluses', ['hartmanns', 'plasmalyte', 'saline_09', 'glucose_10', 'glucose_50'], true),
  insulin: medicines('Insulin', INSULIN),
  io: { label: 'Intake and output by category', kind: 'fluids' },
  renalIo: { label: 'Intake, output and daily running total', kind: 'fluids' },
  neuro: observations('Neurology', ['gcs_eye', 'gcs_verbal', 'gcs_motor', 'gcs_total', 'rass', 'cam_icu', 'pain_score']),
  sedation: medicines('Sedation and analgesia', SEDATION),
  lactate: observations('Lactate', ['gas_lactate']),
  furosemide: medicines('Furosemide', ['furosemide']),
  crrt: { label: 'CRRT', kind: 'procedures', keys: ['crrt'] },
  renalLabs: observations('Renal and chemistry results', ['creatinine', 'urea', 'k', 'mg', 'phosphate', 'albumin']),
  glucose: observations('Glucose and ketones', ['cap_glucose', 'glucose', 'gas_glucose', 'cap_ketones']),
  hydrocortisone: medicines('Hydrocortisone', ['hydrocortisone']),
  neuroLabs: observations('Sodium and magnesium', ['na', 'mg']),
  atracurium: medicines('Atracurium', ['atracurium']),
  infection: observations('Temperature and inflammatory markers', ['temp', 'wbc', 'neutrophils', 'crp']),
  cultures: { label: 'Cultures', kind: 'cultures' },
  antimicrobials: medicines('Antimicrobials', ['meropenem', 'piptaz', 'coamoxiclav', 'clarithromycin']),
  paracetamol: medicines('Paracetamol', ['paracetamol']),
  all: medicines('All medicines', null),
});
export const GRID_PAGES = Object.freeze([
  { key: 'vitals', label: 'Vitals', width: 1, span: 24, bands: ['vitals', 'vasopressors', 'respiratory', 'ventilation', 'gases', 'fluids', 'insulin', 'io', 'neuro', 'sedation'] },
  { key: 'respiratory', label: 'Respiratory', width: 1, span: 24, bands: ['vitals', 'respiratory', 'ventilation', 'gases'] },
  { key: 'cardiac', label: 'Cardiac', width: 2, span: 48, bands: ['vitals', 'vasopressors', 'lactate', 'boluses', 'furosemide'] },
  { key: 'renal', label: 'GI, renal and glucose', width: 1, span: 24, bands: ['vitals', 'fluids', 'crrt', 'renalIo', 'renalLabs', 'glucose', 'insulin', 'hydrocortisone'] },
  { key: 'neuro', label: 'Neuro', width: 8, span: 192, bands: ['vitals', 'neuro', 'neuroLabs', 'sedation', 'atracurium'] },
  { key: 'infection', label: 'Infection', width: 24, span: 504, bands: ['vitals', 'infection', 'cultures', 'antimicrobials', 'hydrocortisone', 'paracetamol'] },
  { key: 'medicines', label: 'All medicines', width: 12, span: 504, bands: ['vitals', 'all'] },
].map(page => Object.freeze({ ...page, bands: Object.freeze(page.bands) })));
export const gridPage = key => GRID_PAGES.find(page => page.key === key) || GRID_PAGES[0];
export function gridWidth(route, chart = {}) {
  if (COLUMN_HOURS.includes(Number(route.gridWidth))) return Number(route.gridWidth);
  const page = gridPage(route.gridPage);
  return page.width;
}
function defaultGridEnd(chart) {
  const discharge = chart.patient?.discharge;
  const ended = discharge && !INVALID.has(discharge.status)
    && [0, -1].includes(compareTimes(discharge.event_time, chart.cutoff))
    && [0, -1].includes(compareTimes(discharge.available_time, chart.cutoff));
  return ended ? discharge.event_time : chart.cutoff;
}
export function gridWindow(chart, route) {
  const defaultEnd = defaultGridEnd(chart);
  const resolved = resolveWindow(chart, { range: GRID_SPANS.includes(Number(route.range)) ? route.range : gridPage(route.gridPage).span, windowEnd: route.windowEnd || defaultEnd }, GRID_SPANS);
  const atDefault = compareTimes(resolved.end, defaultEnd) === 0;
  const admission = chart.patient?.admit_time;
  // Bound the default, not deliberate navigation to earlier source records.
  const start = atDefault && compareTimes(admission, resolved.start) > 0 && compareTimes(admission, resolved.end) <= 0 ? admission : resolved.start;
  return Object.freeze({ ...resolved, start, atDefault });
}
export function shiftGridWindow(chart, route, direction) {
  const current = gridWindow(chart, route);
  const next = shiftWindow(chart, { range: current.rangeHours, windowEnd: current.end }, direction, GRID_SPANS);
  return gridWindow(chart, { ...route, range: current.rangeHours, windowEnd: next.end });
}

/** UTC midnight multiples. Inclusive window end, half-open columns. */
export function timeColumns(start, end, width) {
  if (!COLUMN_HOURS.includes(width) || compareTimes(start, end) === null || compareTimes(start, end) > 0) return [];
  const a = Date.parse(start), b = Date.parse(end), step = width * HOUR;
  if (b - a > 504 * HOUR) return [];
  const columns = [];
  for (let value = Math.floor(a / step) * step; value <= b; value += step)
    columns.push({ key: String(value), start: new Date(value).toISOString(), end: new Date(value + step).toISOString() });
  return columns;
}

/** Defence in depth. Correction chains are resolved by the server BEFORE this
 * projection; never resurrect an earlier version by selecting from history. */
export function visibleRows(chart, table) {
  return (chart.tables?.[table] || []).filter(row => !INVALID.has(row.status)
    && (chart.patient?.stay_id == null || row.stay_id === chart.patient.stay_id)
    && [0, -1].includes(compareTimes(row.available_time, chart.cutoff))
    && [0, -1].includes(compareTimes(row.event_time, chart.cutoff)));
}
export function columnRows(rows, columns, window, field = 'event_time') {
  const result = new Map(columns.map(column => [column.key, []]));
  if (!columns.length) return result;
  const step = Date.parse(columns[0].end) - Date.parse(columns[0].start);
  for (const row of selectWindowRows(rows, window, field)) {
    const key = String(Math.floor(Date.parse(row[field]) / step) * step);
    result.get(key)?.push(row);
  }
  for (const values of result.values()) values.sort((a, b) => compareTimes(a[field], b[field]) || compareTimes(a.available_time, b.available_time) || a.row_id.localeCompare(b.row_id));
  return result;
}
export function cellValues(rows) {
  return { ...observationCandidates(rows), multiple: rows.length > 1, records: rows };
}
/** A column of 12 hours or more shows the highest temperature of the column, not the last
 * (this suite's convention). Rows reach here already filtered to the cutoff. */
export const HIGHEST_FROM_HOURS = 12;
export const HIGHEST_ITEMS = Object.freeze(['temp']);
export function showsHighest(item, columns) {
  if (!HIGHEST_ITEMS.includes(item) || !columns.length) return false;
  return Date.parse(columns[0].end) - Date.parse(columns[0].start) >= HIGHEST_FROM_HOURS * HOUR;
}
/** The reading or readings with the highest number in the column; hover still lists every row. */
export function highestValues(rows) {
  const numeric = rows.filter(row => isNumber(row.value_num) && !INVALID.has(row.status));
  if (!numeric.length) return cellValues(rows);
  const top = Math.max(...numeric.map(row => row.value_num));
  return { ...cellValues(numeric.filter(row => row.value_num === top)), multiple: rows.length > 1, records: rows };
}
export function outsideReference(row) {
  return referenceDirection(row) !== '';
}
export function referenceDirection(row) {
  if (!isNumber(row.value_num)) return '';
  if (isNumber(row.ref_low) && row.value_num < row.ref_low) return 'low';
  if (isNumber(row.ref_high) && row.value_num > row.ref_high) return 'high';
  return '';
}
export function doseSummary(rows) {
  const totals = new Map();
  for (const row of rows) {
    // Do not convert or combine incompatible/unknown units or routes.
    const key = JSON.stringify([row.dose_unit ?? null, row.route ?? null]);
    if (!totals.has(key)) totals.set(key, { unit: row.dose_unit ?? null, route: row.route ?? null, total: 0, count: 0, missing: false });
    const part = totals.get(key);
    part.count++;
    if (isNumber(row.dose)) part.total += row.dose;
    else part.missing = true;
  }
  return { count: rows.length, totals: [...totals.values()] };
}

/** A rate identifies an infusion. An interval on a single dose (including a
 * fluid bolus) does not turn it into a continuous infusion. Unknown ends stop
 * at the row's last documented event/start, never at arrival or the cutoff. */
export function sourceIntervals(rows, window, cutoff) {
  const result = [];
  const ceiling = compareTimes(window.end, cutoff) <= 0 ? window.end : cutoff;
  for (const row of rows) {
    const start = row.start_time || row.event_time;
    if (compareTimes(start, ceiling) === null || compareTimes(start, ceiling) > 0) continue;
    const knownEnd = row.end_time && [0, -1].includes(compareTimes(row.end_time, cutoff)) && compareTimes(row.end_time, start) >= 0;
    const lastKnown = compareTimes(row.event_time, start) > 0 ? row.event_time : start;
    const end = knownEnd ? row.end_time : lastKnown;
    if (compareTimes(end, window.start) < 0 || (compareTimes(end, window.start) === 0 && compareTimes(start, end) < 0)) continue;
    const left = compareTimes(start, window.start) < 0 ? window.start : start;
    const right = compareTimes(end, ceiling) > 0 ? ceiling : end;
    result.push({ row, start: left, end: right, sourceStart: start, sourceEnd: knownEnd ? row.end_time : null,
      unknownEnd: !knownEnd, carryIn: compareTimes(start, window.start) < 0,
      clippedEnd: compareTimes(end, ceiling) > 0 });
  }
  return result.sort((a, b) => compareTimes(a.start, b.start) || a.row.row_id.localeCompare(b.row.row_id));
}

/** Preserve distinct routes and unit identities; never add concurrent rates. */
export function medicineRoutes(group) {
  const routes = new Map();
  const target = row => {
    const key = row.route ?? null;
    if (!routes.has(key)) routes.set(key, { drug: group.drug, route: key, bars: [], doses: [] });
    return routes.get(key);
  };
  for (const bar of group.bars) target(bar.row).bars.push(bar);
  for (const row of group.doses) target(row).doses.push(row);
  return [...routes.values()];
}

/** Exact end-of-column snapshot, immediately before its exclusive right edge.
 * The inclusive final window instant has its own boundary column. Unknown
 * ends remain evidence only through the last known event, never carried on.
 */
export function infusionColumns(bars, columns, window) {
  const within = (time, col) => compareTimes(time, col.start) >= 0 && compareTimes(time, col.end) < 0
    && compareTimes(time, window.start) >= 0 && compareTimes(time, window.end) <= 0;
  return columns.map(col => {
    const clipped = compareTimes(window.end, col.end) < 0;
    const end = clipped ? window.end : col.end;
    const active = bars.filter(bar => (clipped ? compareTimes(bar.sourceStart, end) <= 0 : compareTimes(bar.sourceStart, end) < 0)
      && (bar.unknownEnd ? compareTimes(bar.end, end) >= 0 : clipped ? compareTimes(bar.sourceEnd, end) > 0 : compareTimes(bar.sourceEnd, end) >= 0));
    const changes = bars.filter(bar => within(bar.sourceStart, col));
    const unknown = bars.filter(bar => bar.unknownEnd && within(bar.end, col));
    const stops = bars.filter(bar => bar.sourceEnd && within(bar.sourceEnd, col)
      && !bars.some(next => compareTimes(next.sourceStart, bar.sourceEnd) === 0));
    const records = bars.filter(bar => active.includes(bar) || changes.includes(bar) || unknown.includes(bar) || stops.includes(bar)
      || (compareTimes(bar.start, col.end) < 0 && compareTimes(bar.end, col.start) > 0));
    const rates = [...new Map(active.map(bar => [JSON.stringify([bar.row.rate, bar.row.rate_unit ?? null]), bar.row])).values()];
    return { col, end, rates, changes, stops, unknown, records, ambiguous: rates.length > 1 };
  });
}

/** Join only touching/overlapping documented intervals. Keep the source rows
 * separately for inspection; do not bridge a gap or extrapolate an unknown end.
 */
export function continuousIntervals(bars) {
  const spans = [];
  for (const bar of [...bars].sort((a, b) => compareTimes(a.start, b.start))) {
    const previous = spans.at(-1);
    if (previous && compareTimes(bar.start, previous.end) <= 0) {
      if (compareTimes(bar.end, previous.end) > 0) previous.end = bar.end;
    } else spans.push({ start: bar.start, end: bar.end });
  }
  return spans;
}

/** Pair the display only. Each component keeps its own candidates and times. */
export function pressureSeries(groups) {
  const result = [], used = new Set();
  const names = { sbp_art: ['dbp_art', 'Arterial BP'], dbp_art: ['sbp_art', 'Arterial BP'], sbp_nibp: ['dbp_nibp', 'Cuff BP'], dbp_nibp: ['sbp_nibp', 'Cuff BP'] };
  for (const group of groups) {
    if (used.has(group)) continue;
    if (!names[group.item]) { result.push({ ...group, label: { map_art: 'Arterial mean', map_nibp: 'Cuff mean' }[group.item] }); continue; }
    const [other, label] = names[group.item];
    const companion = groups.find(candidate => candidate.item === other && candidate.table === group.table && candidate.unit === group.unit);
    used.add(group); if (companion) used.add(companion);
    const pair = group.item.endsWith('_art') ? ['sbp_art', 'dbp_art'] : ['sbp_nibp', 'dbp_nibp'];
    result.push({ ...group, label, pair, rows: [...group.rows, ...(companion?.rows || [])] });
  }
  return result;
}

function series(rows, table, keys = null) {
  const groups = new Map();
  for (const row of rows) {
    if (keys && !keys.includes(row.item_key)) continue;
    const key = JSON.stringify([table, row.item_key, row.unit ?? null]);
    if (!groups.has(key)) groups.set(key, { key, table, item: row.item_key, unit: row.unit ?? null, rows: [] });
    groups.get(key).rows.push(row);
  }
  return [...groups.values()].sort((a, b) => (keys ? keys.indexOf(a.item) - keys.indexOf(b.item) : a.item.localeCompare(b.item)) || a.key.localeCompare(b.key));
}
export function gasGroups(rows) {
  const types = new Map();
  for (const row of rows.filter(row => row.item_key === 'gas_sample_type' && row.specimen_id)) {
    const key = JSON.stringify([row.stay_id, row.specimen_id]);
    if (!types.has(key)) types.set(key, new Set());
    types.get(key).add(row.value_text);
  }
  const groups = new Map();
  for (const row of rows.filter(row => row.item_key?.startsWith('gas_'))) {
    const candidates = types.get(JSON.stringify([row.stay_id, row.specimen_id]));
    const type = candidates?.size === 1 ? [...candidates][0] : 'Sample type not established';
    if (!groups.has(type)) groups.set(type, []);
    groups.get(type).push(row);
  }
  return [...groups].sort(([a], [b]) => String(a).localeCompare(String(b))).flatMap(([type, values]) =>
    series(values, 'lab_results').map(group => ({ ...group, gasType: type, key: JSON.stringify([type, group.key]) })));
}
export function cultureSamples(rows) {
  const groups = new Map();
  for (const row of rows) {
    const key = JSON.stringify([row.specimen_type, row.specimen_id || row.row_id]);
    if (!groups.has(key)) groups.set(key, { key, type: row.specimen_type, event_time: row.event_time, available_time: row.available_time, row_id: row.row_id, rows: [] });
    const sample = groups.get(key);
    if (compareTimes(row.event_time, sample.event_time) < 0) sample.event_time = row.event_time;
    sample.rows.push(row);
  }
  for (const sample of groups.values()) sample.rows.sort((a, b) => compareTimes(a.available_time, b.available_time));
  return [...groups.values()];
}

/** Reuse conservative hourly accounting per UTC day, including earlier hours
 * of a partial first day for its running total. No medication integration. */
export function fluidDays(rows, window) {
  const result = [];
  for (let day = Math.floor(Date.parse(window.start) / (24 * HOUR)) * 24 * HOUR; day < Date.parse(window.end); day += 24 * HOUR) {
    const start = new Date(day).toISOString();
    const dayEnd = new Date(day + 24 * HOUR).toISOString();
    const end = compareTimes(dayEnd, window.end) > 0 ? window.end : dayEnd;
    const balance = documentedFluidBalance(rows, { start, end });
    result.push({ ...balance, start, end });
  }
  return result;
}

export function pageBands(chart, page, window) {
  const points = table => selectWindowRows(visibleRows(chart, table), window);
  const labs = points('lab_results'), observations = points('chart_events');
  const meds = visibleRows(chart, 'medication_administrations');
  return page.bands.map(key => {
    const band = { ...GRID_BANDS[key], key, rows: [] };
    if (band.kind === 'observations') band.rows = [...series(observations, 'chart_events', band.keys), ...series(labs, 'lab_results', band.keys)]
      .sort((a, b) => band.keys.indexOf(a.item) - band.keys.indexOf(b.item));
    if (band.kind === 'gases') band.rows = gasGroups(labs);
    if (band.kind === 'medicines') {
      const selected = meds.filter(row => !band.keys || band.keys.includes(row.drug_key));
      const bars = band.dosesOnly ? [] : sourceIntervals(selected.filter(row => isNumber(row.rate)), window, chart.cutoff);
      const doses = selectWindowRows(selected.filter(row => !isNumber(row.rate)), window);
      const groups = new Map();
      for (const drug of [...bars.map(bar => bar.row.drug_key), ...doses.map(row => row.drug_key)])
        if (!groups.has(drug)) groups.set(drug, { key: drug, drug, bars: [], doses: [] });
      for (const bar of bars) groups.get(bar.row.drug_key).bars.push(bar);
      for (const row of doses) groups.get(row.drug_key).doses.push(row);
      band.rows = [...groups.values()];
    }
    if (band.kind === 'procedures') band.rows = sourceIntervals(visibleRows(chart, 'procedures').filter(row => band.keys.includes(row.procedure_key)), window, chart.cutoff);
    if (band.kind === 'cultures') {
      const samples = cultureSamples(visibleRows(chart, 'micro_results'));
      const groups = new Map();
      for (const sample of selectWindowRows(samples, window)) {
        if (!groups.has(sample.type)) groups.set(sample.type, { key: sample.type, samples: [] });
        groups.get(sample.type).samples.push(sample);
      }
      band.rows = [...groups.values()];
    }
    if (band.kind === 'fluids') {
      band.days = fluidDays(visibleRows(chart, 'fluid_io'), window);
      // Show a band for documentation even when arithmetic must exclude it.
      band.rows = points('fluid_io');
    }
    return band;
  }).filter(band => band.rows.length);
}

/** Numeric graph series preserve table, unit, event and availability identity. */
export function infectionGraphs(chart, window) {
  const rows = ['chart_events', 'lab_results'].flatMap(table => series(selectWindowRows(visibleRows(chart, table), window), table, ['temp', 'wbc', 'neutrophils', 'crp']));
  return [['Temperature', ['temp']], ['WCC and neutrophils', ['wbc', 'neutrophils']], ['CRP', ['crp']]].flatMap(([label, keys]) => {
    const units = new Map();
    for (const group of rows.filter(group => keys.includes(group.item))) {
      // Missing units do not establish comparability between different items.
      const identity = group.unit == null || group.unit === '' ? group.key : group.unit;
      if (!units.has(identity)) units.set(identity, []);
      const numeric = group.rows.filter(row => isNumber(row.value_num));
      if (numeric.length) units.get(identity).push({ ...group, rows: [...numeric].sort((a, b) => compareTimes(a.event_time, b.event_time) || a.row_id.localeCompare(b.row_id)) });
    }
    return [...units.values()].filter(groups => groups.length).map(groups => ({ label, unit: groups[0].unit, groups }));
  });
}
