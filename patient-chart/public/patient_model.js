/** Read-only projections of current visible rows. Synthetic data. Clinically unreviewed. */
import { compareTimes, timeDifferenceMicros, observationCandidates, availableSourceRows, documentedFluidBalance } from './review_model.js';
import { visibleRows, cultureSamples, gasGroups } from './timeline_model.js';
import { isNumber } from './chart_helpers.js';
import { compareColumnKeys } from './dictionary.js';

const HOUR = 3600000, DAY = 24 * HOUR;
const before = (a, b) => [0, -1].includes(compareTimes(a, b));
const sum = rows => rows.length ? rows.reduce((n, row) => n + row.volume_ml, 0) : null;
export const FLUID_CATEGORIES = Object.freeze([
  ['in', 'crystalloid', 'Crystalloid'], ['in', 'drug_carrier', 'Drug carrier'], ['in', 'feed', 'Feed'], ['in', 'glucose', 'Glucose'],
  ['out', 'urine', 'Urine'], ['out', 'ng', 'NG'], ['out', 'drain', 'Drain'], ['out', 'rrt_net', 'RRT net'],
]);

export function latestMeasurement(chart, key, end = chart.cutoff) {
  const keys = key === 'weight' ? ['weight', 'weight_estimated', 'weight_measured'] : [key];
  return observationCandidates(visibleRows(chart, 'chart_events').filter(row => keys.includes(row.item_key)
    && before(row.event_time, end) && before(row.available_time, end)));
}
export function patientFacts(chart) {
  const height = latestMeasurement(chart, 'height');
  const source = visibleRows(chart, 'patients').filter(row => isNumber(row.height_cm));
  const fallback = observationCandidates(source.map(row => ({ ...row, value_num: row.height_cm, unit: 'cm' })));
  const end = chart.patient?.discharge?.event_time;
  const discharge = chart.patient?.discharge;
  const clock = discharge && !['cancelled', 'entered_in_error'].includes(discharge.status)
    && before(end, chart.cutoff) && before(discharge.available_time, chart.cutoff) ? end : chart.cutoff;
  const elapsed = timeDifferenceMicros(clock, chart.patient?.admit_time);
  const known = elapsed !== null && elapsed >= 0;
  return { weight: latestMeasurement(chart, 'weight'), height: height.groups.length ? height : fallback,
    day: known ? stayDay(chart.patient.admit_time, clock) : null, since: known ? sinceAdmission(elapsed) : null };
}
/** Current allergy status is independent of the selected display window. The
 * server supplies current rows only; history must never revive a clerking row. */
export function allergyRows(chart) {
  const rows = chart.patient?.allergies ?? chart.tables?.allergies ?? [];
  return visibleRows({ ...chart, tables: { allergies: rows } }, 'allergies');
}
/** Day 1 is the calendar day of ICU admission; the count changes at midnight UTC, the chart's clock
 * (this suite's convention). */
export function stayDay(admit, clock) {
  return Math.floor(Date.parse(clock) / DAY) - Math.floor(Date.parse(admit) / DAY) + 1;
}
/** Whole days and hours since admission, for example { days: 0, hours: 15 }. */
export function sinceAdmission(elapsedMicros) {
  const hours = Math.floor(elapsedMicros / (HOUR * 1000));
  return { days: Math.floor(hours / 24), hours: hours % 24 };
}
export function sinceText({ days, hours }) {
  return `${days} ${days === 1 ? 'day' : 'days'}, ${hours} ${hours === 1 ? 'hour' : 'hours'}`;
}
export function availableHistory(chart, table) {
  return availableSourceRows(chart, table).filter(row => row.stay_id === chart.patient?.stay_id
    && before(row.event_time, chart.cutoff) && before(row.available_time, chart.cutoff));
}
export function recentResults(chart) {
  return ['lab_results', 'micro_results', 'imaging_reports'].flatMap(table => availableHistory(chart, table)
    .filter(row => { const age = timeDifferenceMicros(chart.cutoff, row.available_time); return age !== null && age >= 0 && age < DAY * 1000; })
    .map(row => ({ table, row })))
    .sort((a, b) => compareTimes(b.row.available_time, a.row.available_time) || a.row.row_id.localeCompare(b.row.row_id));
}

/** No duration limit. Only current, available orders prove a pending collection.
 * An explicit specimen identifier joins an order to its reports, never time or type.
 */
export function microbiologyList(chart) {
  const samples = cultureSamples(visibleRows(chart, 'micro_results')).map(sample => ({ ...sample,
    specimen_id: sample.rows[0].specimen_id, orders: [], updated: sample.rows.at(-1).available_time }));
  const reported = new Set(samples.map(sample => sample.specimen_id).filter(Boolean)), pending = new Map();
  for (const order of visibleRows(chart, 'orders')) {
    if (order.order_type !== 'micro' || !before(order.collect_time, chart.cutoff)
      || order.specimen_id && reported.has(order.specimen_id)) continue;
    const key = 'pending:' + JSON.stringify(order.specimen_id ? ['specimen', order.specimen_id] : ['order', order.row_id]);
    const updated = compareTimes(order.collect_time, order.available_time) > 0 ? order.collect_time : order.available_time;
    if (!pending.has(key)) pending.set(key, { key, specimen_id: order.specimen_id,
      event_time: order.collect_time, updated, rows: [], orders: [] });
    const sample = pending.get(key);
    sample.orders.push(order);
    if (compareTimes(order.collect_time, sample.event_time) < 0) sample.event_time = order.collect_time;
    if (compareTimes(updated, sample.updated) > 0) sample.updated = updated;
  }
  return samples.concat([...pending.values()])
    .sort((a, b) => compareTimes(b.event_time, a.event_time) || compareTimes(b.updated, a.updated) || a.key.localeCompare(b.key));
}

/** Account over the whole stay first, so a cross-midnight overlap cannot hide.
 * Daily/hourly amounts require full containment. Since-admission amounts count
 * each accepted interval once on completion, including cross-midnight ones.
 */
export function intakeOutput(chart, width = 24) {
  width = width === 1 ? 1 : 24;
  const start = chart.patient?.admit_time, end = chart.cutoff;
  if (compareTimes(start, end) === null || compareTimes(start, end) >= 0) return { columns: [], categories: FLUID_CATEGORIES, excluded: [] };
  const source = visibleRows(chart, 'fluid_io');
  const whole = documentedFluidBalance(source, { start, end }, { totalsOnly: true });
  const categories = [...FLUID_CATEGORIES];
  for (const row of source) if (!categories.some(([direction, category]) => direction === row.direction && category === row.category))
    categories.push([row.direction, row.category, row.category]);
  const columns = [], step = width * HOUR;
  const records = [...whole.records].sort((a, b) => compareTimes(a.event_time, b.event_time));
  let cursor = 0, runningIn = null, runningOut = null;
  for (let at = Math.floor(Date.parse(start) / step) * step; at < Date.parse(end); at += step) {
    const from = new Date(at).toISOString(), to = new Date(at + step).toISOString();
    const left = compareTimes(from, start) < 0 ? start : from, right = compareTimes(to, end) > 0 ? end : to;
    const totals = documentedFluidBalance(whole.records, { start: left, end: right }, { totalsOnly: true });
    const midnight = new Date(Math.floor(at / DAY) * DAY).toISOString();
    const dayStart = compareTimes(midnight, start) < 0 ? start : midnight;
    // Reuse the accepted whole-stay inventory and exact containment rule.
    // Cross-midnight intervals stay in admission totals, never apportioned
    // to either day's running total. Missing intake/output stays unknown.
    const dayTotals = width === 24 ? totals
      : documentedFluidBalance(whole.records, { start: dayStart, end: right }, { totalsOnly: true });
    while (cursor < records.length && before(records[cursor].event_time, right)) {
      const row = records[cursor++];
      if (row.direction === 'in') runningIn = (runningIn ?? 0) + row.volume_ml;
      if (row.direction === 'out') runningOut = (runningOut ?? 0) + row.volume_ml;
    }
    const weights = latestMeasurement(chart, 'weight', right);
    const weight = !weights.ambiguous && weights.groups.length === 1 && weights.groups[0].row.unit === 'kg'
      && weights.groups[0].row.value_num > 0 ? weights.groups[0].row : null;
    const urine = totals.records.filter(row => row.direction === 'out' && row.category === 'urine');
    const urineHours = urine.reduce((n, row) => n + timeDifferenceMicros(row.event_time, row.period_start) / (HOUR * 1000), 0);
    const amounts = categories.map(([direction, category]) => {
      const rows = totals.records.filter(row => row.direction === direction && row.category === category);
      return { direction, category, rows, volume: sum(rows) };
    });
    columns.push({ start: from, end: right, left, ...totals, amounts, weight,
      dayIntake: dayTotals.intake, dayOutput: dayTotals.output, dayBalance: dayTotals.balance,
      perKg: weight && totals.intake !== null ? totals.intake / weight.value_num : null,
      urinePerKg: weight && urine.length ? sum(urine) / weight.value_num : null,
      urineHours, urineRate: weight && urineHours > 0 ? sum(urine) / weight.value_num / urineHours : null,
      cumulative: runningIn !== null && runningOut !== null ? runningIn - runningOut : null });
  }
  return { columns, categories, excluded: whole.excluded, records: whole.records };
}

export const RESULT_GROUPS = Object.freeze([
  ['blood', 'Blood count', ['hb', 'wbc', 'neutrophils', 'platelets', 'hct', 'mcv', 'lymphocytes', 'monocytes', 'eosinophils', 'basophils', 'rbc', 'mch', 'mchc', 'rdw']],
  ['clotting', 'Clotting', ['inr', 'aptt', 'aptt_ratio', 'pt', 'fibrinogen']],
  ['biochemistry', 'Biochemistry', ['na', 'k', 'cl', 'urea', 'creatinine', 'mg', 'phosphate', 'calcium', 'adj_calcium', 'ca', 'crp', 'bicarbonate', 'egfr', 'aki_alert', 'amylase']],
  ['liver', 'Liver', ['bilirubin', 'bili', 'alt', 'ast', 'alp', 'ggt', 'albumin']],
  ['gases', 'Gases', []], ['glucose', 'Glucose and ketones', ['glucose', 'cap_glucose', 'cap_ketones', 'ketones']], ['other', 'Other', []],
]);
// Display membership only. A group never creates an absent result or derives
// an AKI alert, eGFR, differential or other value from neighbouring records.
export const CORE_BLOOD_GROUPS = Object.freeze(['blood', 'clotting', 'biochemistry', 'liver']);
export function resultGroup(row) {
  return row.item_key?.startsWith('gas_') ? 'gases' : RESULT_GROUPS.find(([, , keys]) => keys.includes(row.item_key))?.[0] || 'other';
}
export function resultHistories(chart, table) {
  const rows = availableHistory(chart, table), byId = new Map(rows.map(row => [row.row_id, row])), edges = new Map();
  for (const row of rows) {
    if (!edges.has(row.row_id)) edges.set(row.row_id, new Set());
    if (!row.supersedes_row_id) continue;
    if (!edges.has(row.supersedes_row_id)) edges.set(row.supersedes_row_id, new Set());
    edges.get(row.row_id).add(row.supersedes_row_id);
    edges.get(row.supersedes_row_id).add(row.row_id);
  }
  const result = new Map();
  for (const row of rows) {
    if (result.has(row.row_id)) continue;
    const ids = new Set(), pending = [row.row_id];
    while (pending.length) {
      const id = pending.pop();
      if (ids.has(id)) continue;
      ids.add(id);
      for (const next of edges.get(id) || []) if (!ids.has(next)) pending.push(next);
    }
    const history = [...ids].map(id => byId.get(id)).filter(Boolean)
      .sort((a, b) => compareTimes(a.available_time, b.available_time) || a.row_id.localeCompare(b.row_id));
    for (const id of ids) result.set(id, history);
  }
  return result;
}
export function resultHistory(chart, table, row) {
  return resultHistories(chart, table).get(row.row_id) || [];
}
export function resultsGrid(chart, group = 'all', gas = '') {
  const labs = visibleRows(chart, 'lab_results');
  const types = new Map(gasGroups(labs).flatMap(series => series.rows.map(row => [row.row_id, series.gasType])));
  const entries = [...labs.map(row => ({ row, table: 'lab_results' })), ...visibleRows(chart, 'chart_events')
    .filter(row => ['cap_glucose', 'cap_ketones'].includes(row.item_key)).map(row => ({ row, table: 'chart_events' }))]
    .filter(({ row }) => (group === 'all' || (group === 'core' ? CORE_BLOOD_GROUPS.includes(resultGroup(row)) : resultGroup(row) === group)) && (!gas || types.get(row.row_id) === gas));
  const columns = new Map(), series = new Map();
  for (const { row, table } of entries) {
    // A column is a time coordinate, never an inferred specimen or panel.
    // Independent rows at that instant keep every value and source reference.
    const columnKey = row.event_time;
    if (!columns.has(columnKey)) columns.set(columnKey, { key: columnKey, time: row.event_time });
    const type = types.get(row.row_id) || '', key = JSON.stringify([table, row.item_key, row.unit ?? null, type]);
    if (!series.has(key)) series.set(key, { key, table, item: row.item_key, unit: row.unit, gasType: type, group: resultGroup(row), cells: new Map(), row });
    const cells = series.get(key).cells;
    if (!cells.has(columnKey)) cells.set(columnKey, []);
    cells.get(columnKey).push(row);
  }
  const order = RESULT_GROUPS.map(([key]) => key);
  return { columns: [...columns.values()].sort((a, b) => compareTimes(b.time, a.time) || a.key.localeCompare(b.key)),
    series: [...series.values()].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group)
      || a.gasType.localeCompare(b.gasType) || compareColumnKeys(chart.dictionary, a.table, 'item_key', a.item, b.item) || a.key.localeCompare(b.key)) };
}
