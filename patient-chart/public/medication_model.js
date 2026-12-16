/** Prescription state and recorded intervals from the cutoff-filtered DTO only. */
import { compareTimes, timeDifferenceMicros } from './review_model.js';
import { visibleRows, sourceIntervals } from './timeline_model.js';

export const MEDICATION_GROUPS = Object.freeze([
  ['infusion', 'Infusions'], ['regular', 'Regular'], ['prn', 'As needed'],
  ['once', 'Once only'], ['protocol', 'Protocols'], ['pca', 'PCA'],
]);
const by = (time, cutoff) => time != null && [0, -1].includes(compareTimes(time, cutoff));
const within = (time, window) => [0, 1].includes(compareTimes(time, window.start)) && [0, -1].includes(compareTimes(time, window.end));
const ON_TIME_MICROS = 60 * 60 * 1_000_000;
/** A course is a regular prescription and the replacements of the same drug before it. */
export function courseStart(row, prescriptions) {
  let first = row;
  const seen = new Set([row.row_id]);
  for (;;) {
    const prior = prescriptions.find(rx => rx.row_id === first.replaces_row_id && rx.stay_id === first.stay_id
      && rx.kind === 'regular' && rx.drug_key === first.drug_key);
    if (!prior || seen.has(prior.row_id)) return first.start_time;
    seen.add(prior.row_id);
    first = prior;
  }
}
/** A giving against its due time: 'start' for the start dose of a course, which is due at the course's
 * first start; otherwise early, on time (up to 60 minutes after) or late. Null while the due time is unknown at
 * the cutoff: the source hides it until it passes, and nothing is computed in its place. */
export function doseTiming(giving, courseFirstStart, cutoff) {
  if (!by(giving.due_time, cutoff)) return null;
  if (courseFirstStart != null && compareTimes(giving.due_time, courseFirstStart) === 0) return 'start';
  if (compareTimes(giving.start_time, giving.due_time) < 0) return 'early';
  return timeDifferenceMicros(giving.start_time, giving.due_time) <= ON_TIME_MICROS ? 'on_time' : 'late';
}
export function prescriptionState(row, holds, cutoff) {
  if (by(row.stop_time, cutoff)) return 'stopped';
  if (by(row.planned_end_time, cutoff)) return 'completed';
  if (compareTimes(row.start_time, cutoff) > 0) return 'not_started';
  if (holds.some(hold => by(hold.start_time, cutoff) && (!hold.end_time || compareTimes(hold.end_time, cutoff) > 0))) return 'on_hold';
  return 'active';
}
/** Read-only order lists at the cutoff, independent of the chosen timeline window.
 * Group names describe recorded kinds; they do not supply a missing schedule.
 */
export function medicationOrders(chart) {
  const prescriptions = visibleRows(chart, 'prescriptions');
  const holds = visibleRows(chart, 'prescription_holds');
  const entries = prescriptions.map(row => {
    const pauses = holds.filter(hold => hold.prescription_id === row.row_id && hold.stay_id === row.stay_id);
    return { row, state: prescriptionState(row, pauses, chart.cutoff),
      holds: pauses.filter(hold => by(hold.start_time, chart.cutoff) && (!hold.end_time || compareTimes(hold.end_time, chart.cutoff) > 0)),
      replacement: prescriptions.find(previous => previous.row_id === row.replaces_row_id && previous.stay_id === row.stay_id) || null };
  }).sort((a, b) => String(a.row.drug_key).localeCompare(String(b.row.drug_key))
    || compareTimes(a.row.start_time, b.row.start_time) || a.row.row_id.localeCompare(b.row.row_id));
  const history = entries.filter(entry => ['stopped', 'completed'].includes(entry.state));
  const current = entries.filter(entry => !['stopped', 'completed'].includes(entry.state));
  const definitions = [['scheduled', 'Scheduled', ['regular', 'once', 'protocol']],
    ['continuous', 'Continuous', ['infusion']], ['prn', 'As needed', ['prn', 'pca']]];
  const groups = definitions.map(([key, label, kinds]) => ({ key, label, rows: current.filter(entry => kinds.includes(entry.row.kind)) }));
  const other = current.filter(entry => !definitions.some(([, , kinds]) => kinds.includes(entry.row.kind)));
  if (other.length) groups.push({ key: 'other', label: 'Other recorded kinds', rows: other });
  return { groups: groups.filter(group => group.rows.length), history };
}
export function medicationChart(chart, window) {
  const prescriptions = visibleRows(chart, 'prescriptions');
  const holds = visibleRows(chart, 'prescription_holds');
  const administrations = visibleRows(chart, 'medication_administrations');
  const omitted = visibleRows(chart, 'dose_omissions');
  const linked = (rows, rx) => rows.filter(row => row.prescription_id === rx.row_id && row.stay_id === rx.stay_id);
  const rows = prescriptions.map(row => {
    const pauses = linked(holds, row), givings = linked(administrations, row);
    const state = prescriptionState(row, pauses, chart.cutoff);
    const first = row.kind === 'regular' ? courseStart(row, prescriptions) : null;
    const timed = givings.filter(giving => by(giving.due_time, chart.cutoff))
      .map(giving => ({ row: giving, time: giving.due_time, timing: doseTiming(giving, first, chart.cutoff) }));
    return { row, state, holds: pauses, givings,
      replacement: prescriptions.find(previous => previous.row_id === row.replaces_row_id && previous.stay_id === row.stay_id) || null,
      marks: givings.filter(giving => [0, 1].includes(compareTimes(giving.start_time, window.start)) && [0, -1].includes(compareTimes(giving.start_time, window.end)))
        .sort((a, b) => compareTimes(a.start_time, b.start_time) || a.row_id.localeCompare(b.row_id)),
      bands: sourceIntervals(givings.filter(giving => Number.isFinite(giving.rate)), window, chart.cutoff),
      holdSpans: pauses.flatMap(hold => {
        const start = compareTimes(hold.start_time, window.start) < 0 ? window.start : hold.start_time;
        const knownEnd = by(hold.end_time, chart.cutoff) ? hold.end_time : null;
        const end = knownEnd && compareTimes(knownEnd, window.end) < 0 ? knownEnd : window.end;
        return compareTimes(start, end) < 0 ? [{ row: hold, start, end, open: !knownEnd }] : [];
      }),
      // Due times and missed doses come only from source records, each from the moment the
      // cutoff reaches it (a due time once it has passed, an omission once charted). Never from a gap.
      timing: Object.fromEntries(timed.map(due => [due.row.row_id, due.timing])),
      due: timed.filter(due => within(due.time, window))
        .sort((a, b) => compareTimes(a.time, b.time) || a.row.row_id.localeCompare(b.row.row_id)),
      omissions: linked(omitted, row).filter(omission => by(omission.due_time, chart.cutoff) && within(omission.due_time, window))
        .map(omission => ({ row: omission, time: omission.due_time,
          hold: pauses.find(hold => hold.row_id === omission.hold_id) || null }))
        .sort((a, b) => compareTimes(a.time, b.time) || a.row.row_id.localeCompare(b.row.row_id)),
    };
  });
  rows.sort((a, b) => (a.state === 'stopped') - (b.state === 'stopped')
    || String(a.row.drug_key).localeCompare(String(b.row.drug_key))
    || compareTimes(a.row.start_time, b.row.start_time) || a.row.row_id.localeCompare(b.row.row_id));
  const groups = MEDICATION_GROUPS.map(([kind, label]) => ({ kind, label, rows: rows.filter(entry => entry.row.kind === kind) }));
  const other = rows.filter(entry => !MEDICATION_GROUPS.some(([kind]) => kind === entry.row.kind));
  if (other.length) groups.push({ kind: 'other', label: 'Other recorded kinds', rows: other });
  return { groups: groups.filter(group => group.rows.length),
    unlinked: administrations.filter(giving => !prescriptions.some(rx => rx.row_id === giving.prescription_id && rx.stay_id === giving.stay_id)) };
}
