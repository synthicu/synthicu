import { medicationChart, medicationOrders } from './medication_model.js';
import { COLUMN_HOURS, timeColumns } from './timeline_model.js';
import { compareTimes, timeDifferenceMicros } from './review_model.js';
import { displayCode, displayMedication } from './dictionary.js';
import { inspector, bindInspectors } from './timeline_popovers.js';

const states = { active: 'Active', on_hold: 'On hold', stopped: 'Stopped', completed: 'Completed (planned end)', not_started: 'Not started' };
// A giving against its due time. The letter sits beside the giving's mark; the words are on hover and focus.
const timings = { start: ['S', 'Start dose of the course'], early: ['E', 'Given early'], on_time: ['✓', 'Given on time'], late: ['L', 'Given late'] };
const code = (c, table, field, value, row = {}) => displayCode(c.chart.dictionary, table, field, value, row, c.human) || 'Not recorded';
function amount(c, value, unit) { return value == null ? '' : `${c.number(value)} ${unit || 'unit not recorded'}`; }
const doseNumber = value => Number.isFinite(value) ? new Intl.NumberFormat('en-GB', { maximumSignificantDigits: 21 }).format(value) : '';
const doseLabel = row => row.dose === 1 && ['application', 'applications'].includes(row.dose_unit)
  ? '1x' : doseNumber(row.dose);
export const MEDICATION_COLUMN_WIDTH = 24;
// Reserve two 24 px columns for a bold d/m label and its gap. This also
// handles a partial first day whose next midnight is only one column away.
export function medicationDateVisibility(columns) {
  let previousLabel = -Infinity;
  return columns.map((column, index) => {
    const firstOfDay = index === 0 || column.start.slice(0, 10) !== columns[index - 1].start.slice(0, 10);
    const show = firstOfDay && index - previousLabel >= 2;
    if (show) previousLabel = index;
    return show;
  });
}
/** A source-time anchor and its independently bounded inspection target.
 * Columns stay 24 px. Overlapping targets take separate content-sized rows.
 */
export function medicationPointLayout(columns, times) {
  const trackWidth = columns.length * MEDICATION_COLUMN_WIDTH, targetWidth = 24, occupied = [];
  const duration = columns.length ? timeDifferenceMicros(columns.at(-1).end, columns[0].start) : 0;
  const points = times.map(time => {
    const anchor = duration ? Math.max(0, Math.min(trackWidth, trackWidth * timeDifferenceMicros(time, columns[0].start) / duration)) : 0;
    const left = Math.max(0, Math.min(trackWidth - targetWidth, Math.floor(anchor - targetWidth / 2)));
    const column = Math.min(Math.max(0, columns.length - 1), Math.floor(anchor / MEDICATION_COLUMN_WIDTH));
    let lane = occupied.findIndex(intervals => intervals.every(([a, b]) => left + targetWidth <= a || left >= b));
    if (lane < 0) { lane = occupied.length; occupied.push([]); }
    occupied[lane].push([left, left + targetWidth]);
    return { time, column, anchor, left, width: targetWidth, lane };
  });
  return { trackWidth, minimumOverflow: Math.max(0, targetWidth - trackWidth), points };
}
export function prescriptionSummary(c, row) {
  const dose = amount(c, row.dose, row.dose_unit);
  const rate = row.rate_min != null || row.rate_max != null
    ? `${row.rate_min == null ? '?' : c.number(row.rate_min)}${row.rate_max === row.rate_min ? '' : '–' + (row.rate_max == null ? '?' : c.number(row.rate_max))} ${row.rate_unit || 'unit not recorded'}` : '';
  return [dose, rate, code(c, 'prescriptions', 'route', row.route, row),
    row.interval_h != null ? `${row.kind === 'prn' ? 'At least' : 'Every'} ${c.number(row.interval_h)} h${row.kind === 'prn' ? ' between doses' : ''}` : '',
    row.lockout_min != null ? `Lockout ${c.number(row.lockout_min)} min` : '',
    row.max_per_24h != null ? `Maximum ${amount(c, row.max_per_24h, row.max_unit)} / 24 h` : '',
  ].filter(Boolean).join(' · ');
}
function givingDetail(c, row, timing = null) {
  // A due time after the cutoff is masked by the source; this view never shows one either.
  const known = row.due_time != null && [0, -1].includes(compareTimes(row.due_time, c.chart.cutoff));
  const due = known ? `<small>Due ${c.esc(row.due_time)}${timing ? ` · ${c.esc(timings[timing][1])}` : ''}</small>` : '';
  return `<div class="tg-source"><strong>${c.esc(code(c, 'medication_administrations', 'drug_key', row.drug_key, row))}</strong><b>${c.esc(displayMedication(c.chart.dictionary, row, c.number))}</b><time>Start ${c.esc(row.start_time)}</time><small>End ${c.esc(row.end_time || 'not known at cutoff')}</small>${due}<small>Available ${c.esc(row.available_time)}</small>${c.link('medication_administrations', row, 'Open giving source')}</div>`;
}
function omissionDetail(c, omission) {
  const { row, hold } = omission;
  // Times read as elsewhere in the chart ("21 Dec 2150, 08:00 UTC"); the exact source time stays in datetime.
  return `<div class="tg-source"><strong>Missed dose</strong><b>${c.esc(code(c, 'dose_omissions', 'omission_code', row.omission_code, row))}</b><time datetime="${c.esc(row.due_time)}">Due ${c.esc(c.fmt(row.due_time))} UTC</time><small>Charted <time datetime="${c.esc(row.available_time)}">${c.esc(c.fmt(row.available_time))} UTC</time></small>${hold ? `<small>${c.link('prescription_holds', hold, 'During a hold')}</small>` : ''}${c.link('dose_omissions', row, 'Open missed-dose source')}</div>`;
}
export function renderMedicationTimeline(c, options = {}) {
  const window = options.window || { start: c.windowStart(), end: c.windowEnd() };
  const width = options.width || (COLUMN_HOURS.includes(Number(c.route.gridWidth)) ? Number(c.route.gridWidth) : options.embedded ? 12 : 1);
  const columns = options.columns || timeColumns(window.start, window.end, width), model = medicationChart(c.chart, window);
  if (!columns.length) return c.empty('No medication chart period available');
  let expanded = [];
  try { const value = JSON.parse(c.route.group || '[]'); if (Array.isArray(value)) expanded = value; } catch { /* folded by default */ }
  let serial = 0;
  const nextId = () => `rx-inspect-${++serial}`;
  const pos = time => Math.max(0, Math.min(100, 100 * timeDifferenceMicros(time, columns[0].start) / timeDifferenceMicros(columns.at(-1).end, columns[0].start)));
  const span = item => `left:${pos(item.start)}%;width:${Math.max(.25, pos(item.end) - pos(item.start))}%`;
  const renderRow = entry => {
    const { row, state } = entry, folded = state === 'stopped' && !expanded.includes(row.row_id);
    const name = code(c, 'prescriptions', 'drug_key', row.drug_key, row);
    const stop = state === 'stopped' ? `${c.fmt(row.stop_time)} · ${code(c, 'prescriptions', 'stop_reason', row.stop_reason, row)}` : '';
    const label = `<strong>${c.link('prescriptions', row, name)}</strong><span class="rx-state rx-${state}">${states[state]}</span>`;
    const summary = `<small>${c.esc(prescriptionSummary(c, row))}</small><small>Start ${c.esc(c.fmt(row.start_time))} UTC</small>
      <small>Target: ${c.esc(row.target || 'Not recorded')}</small><small>Indication: ${c.esc(row.indication || 'Not recorded')}</small>
      ${row.protocol_key ? `<small>Protocol: ${c.esc(code(c, 'prescriptions', 'protocol_key', row.protocol_key, row))}</small>` : ''}
      ${row.preparation ? `<small>${c.esc(row.preparation)}</small>` : ''}
      ${row.additive_drug_key ? `<small>Added: ${c.esc(code(c, 'prescriptions', 'additive_drug_key', row.additive_drug_key, row))} ${c.esc(amount(c, row.additive_dose, row.additive_unit))}</small>` : ''}
      ${row.planned_end_time ? `<small>Planned end ${c.esc(c.fmt(row.planned_end_time))} UTC</small>` : ''}
      ${row.schedule ? `<small>Due doses: ${c.esc(code(c, 'prescriptions', 'schedule', row.schedule, row))}</small>` : ''}
      ${entry.replacement ? `<small>Replaces ${c.link('prescriptions', entry.replacement, code(c, 'prescriptions', 'drug_key', entry.replacement.drug_key, entry.replacement) + ' · ' + c.fmt(entry.replacement.start_time))}</small>` : ''}`;
    const fold = state === 'stopped' ? `<small class="rx-stop">${c.esc(stop)}</small><button type="button" id="rx-fold-${c.esc(row.row_id)}" data-rx-fold="${c.esc(row.row_id)}" aria-expanded="${!folded}">${folded ? 'Show' : 'Fold'} stopped prescription</button>` : '';
    // The target may move slightly at a track edge; the thin source anchor does
    // not move. Normal grid rows grow with wrapped values, including collisions.
    const pointStyle = 'position:relative;left:0;top:0;width:24px;margin-left:0;height:auto';
    const pointGrid = (items, timeOf, render, kind) => {
      if (!items.length) return '';
      const layout = medicationPointLayout(columns, items.map(timeOf));
      return `<div class="rx-point-grid rx-${kind}-points" data-rx-minimum-overflow="${layout.minimumOverflow}" style="display:grid;position:relative;grid-template-columns:repeat(${layout.trackWidth},1px);grid-auto-rows:auto;row-gap:4px;align-items:start">${items.map((item, index) => {
        const point = layout.points[index];
        return `<div class="rx-point-cell" data-rx-time="${c.esc(point.time)}" data-rx-source-column="${point.column}" style="position:relative;grid-column:${point.left + 1}/span ${point.width};grid-row:${point.lane + 1};width:${point.width}px;min-width:0">${render(item, index)}<span class="rx-source-anchor" data-rx-anchor="${point.anchor}" aria-hidden="true" style="position:absolute;left:${point.anchor - point.left}px;top:0;pointer-events:none"></span></div>`;
      }).join('')}</div>`;
    };
    const bands = pointGrid(entry.bands, bar => bar.sourceStart, (bar, index) => inspector(c, nextId(), `<span class="rx-rate-value">${c.esc(doseNumber(bar.row.rate))}${index === entry.bands.length - 1 ? ` <small>${c.esc(bar.row.rate_unit || 'unit not recorded')}</small>` : ''}${bar.unknownEnd ? ' ?' : ''}</span>`, givingDetail(c, bar.row), `Infusion rate ${amount(c, bar.row.rate, bar.row.rate_unit)}`, 'rx-rate', pointStyle), 'rate');
    const holds = pointGrid(entry.holdSpans, hold => hold.start, hold => inspector(c, nextId(), 'Held by provider', `<p>${c.esc(code(c, 'prescription_holds', 'reason', hold.row.reason, hold.row))}</p><p>Start ${c.esc(hold.row.start_time)} · End ${c.esc(hold.row.end_time || 'not known at cutoff')}</p>${c.link('prescription_holds', hold.row, 'Open hold source')}`, 'Prescription hold', 'rx-hold', pointStyle), 'hold');
    const marks = pointGrid(entry.marks, giving => giving.start_time, giving => {
      const timing = entry.timing[giving.row_id] || null, [letter, words] = timing ? timings[timing] : ['', ''];
      const rate = Number.isFinite(giving.rate), bolus = !rate && row.kind === 'infusion';
      return inspector(c, nextId(), `<span class="rx-dose-value">${c.esc(rate ? doseNumber(giving.rate) : doseLabel(giving))}</span><span class="rx-dose-mark${bolus ? ' rx-bolus-mark' : ''}" aria-hidden="true">${rate ? '│' : bolus ? '^' : '■'}</span>${letter ? `<small class="rx-timing" aria-hidden="true">${letter}</small>` : ''}`, givingDetail(c, giving, timing),
        `Giving ${amount(c, giving.rate ?? giving.dose, giving.rate != null ? giving.rate_unit : giving.dose_unit)} at ${giving.start_time}${timing ? `. ${words}` : ''}`,
        `rx-giving${timing ? ` rx-${timing}` : ''}`, pointStyle);
    }, 'giving');
    // Separate labelled lanes below the givings: known due times (◇) and recorded missed doses (□).
    const lanes = [];
    if (row.kind === 'regular' && c.chart.capabilities?.dueTimes !== false) lanes.push(['due', 'Due', pointGrid(entry.due, due => due.time, due => inspector(c, nextId(), '◇',
      givingDetail(c, due.row, due.timing), `Dose due at ${due.time}${due.timing ? `. ${timings[due.timing][1]}` : ''}`, 'rx-due', pointStyle), 'due')]);
    if (row.kind === 'regular' && c.chart.capabilities?.doseOmissions !== false) lanes.push(['missed', 'Missed', pointGrid(entry.omissions, omission => omission.time, omission => inspector(c, nextId(), '□',
      omissionDetail(c, omission), `Missed dose due ${c.fmt(omission.time)} UTC: ${code(c, 'dose_omissions', 'omission_code', omission.row.omission_code, omission.row)}`, 'rx-missed', pointStyle), 'missed')]);
    const laneHtml = lanes.map(([kind, name, items]) => `<div class="rx-lane" data-rx-lane="${kind}" role="group" aria-label="${kind === 'due' ? 'Due times' : 'Missed doses'}" style="position:relative;height:auto;min-height:24px;margin-top:4px"><span class="rx-lane-label" aria-hidden="true">${name}</span>${items}</div>`).join('');
    const actualStop = row.stop_time && compareTimes(row.stop_time, c.chart.cutoff) <= 0 ? row.stop_time : null;
    const knownEnd = [actualStop, row.planned_end_time && compareTimes(row.planned_end_time, c.chart.cutoff) <= 0 ? row.planned_end_time : null, c.chart.cutoff]
      .filter(Boolean).sort(compareTimes)[0];
    const start = compareTimes(row.start_time, window.start) < 0 ? window.start : row.start_time;
    const end = compareTimes(knownEnd, window.end) > 0 ? window.end : knownEnd;
    const prescribed = compareTimes(start, end) <= 0 ? `<span class="rx-prescribed" role="img" aria-label="Recorded prescription from ${c.esc(row.start_time)}${actualStop ? `, stopped ${c.esc(actualStop)}` : ', no actual stop known at cutoff'}" style="${span({ start, end })}"></span>` : '';
    const markers = [row.start_time, actualStop].filter(time => time && compareTimes(time, window.start) >= 0 && compareTimes(time, window.end) <= 0)
      .map(time => `<span class="rx-prescription-boundary" aria-hidden="true" style="left:${pos(time)}%"></span>`).join('');
    const intervals = entry.bands.map(bar => `<span class="rx-rate-segment" aria-hidden="true" style="position:absolute;${span(bar)};top:14px"></span>`).join('')
      + entry.holdSpans.map(hold => `<span class="rx-hold-segment" aria-hidden="true" style="position:absolute;${span(hold)};top:20px"></span>`).join('');
    const track = folded ? '<span class="rx-folded">Recorded history folded</span>' : `<div class="rx-track" style="min-height:85px;padding-top:24px;--rx-columns:${columns.length}">${prescribed}${markers}${intervals}${holds}${bands}${marks}${laneHtml}${!entry.marks.length && !entry.bands.length && !entry.holdSpans.length && !entry.omissions.length ? '<span class="rx-empty">No giving or hold in this period</span>' : ''}</div>`;
    if (options.embedded) return `<div class="rx-prescription-track" data-prescription="${c.esc(row.row_id)}" data-prescription-kind="${c.esc(row.kind)}" data-prescription-state="${state}"><div class="rx-prescription-heading">${label}${fold}<details class="rx-prescription-info"><summary>Prescription details</summary>${summary}</details></div>${track}</div>`;
    return `<tr data-prescription="${c.esc(row.row_id)}" data-prescription-state="${state}"><th scope="row" class="rx-label">${label}${folded ? '' : summary}${fold}</th><td colspan="${columns.length}" class="tg-track-cell">${track}</td></tr>`;
  };
  const drugGroups = new Map();
  for (const entry of model.groups.flatMap(group => group.rows)) {
    const key = JSON.stringify([entry.row.drug_key, entry.row.route]);
    if (!drugGroups.has(key)) drugGroups.set(key, []);
    drugGroups.get(key).push(entry);
  }
  const body = options.embedded ? `<tbody>${[...drugGroups.values()].map(entries => {
    const row = entries[0].row;
    const units = [...new Set(entries.flatMap(entry => [entry.row.dose_unit, entry.row.rate_unit,
      ...entry.givings.flatMap(giving => [giving.dose_unit, giving.rate_unit])]).filter(Boolean))];
    return `<tr data-grid-drug="${c.esc(row.drug_key)}" data-grid-route="${c.esc(row.route || '')}"><td colspan="${columns.length}" class="tg-track-cell">${entries.map(renderRow).join('')}</td><th scope="row" class="rx-label rx-label-right"><strong>${c.esc(code(c, 'prescriptions', 'drug_key', row.drug_key, row))}</strong><small>${c.esc(code(c, 'prescriptions', 'route', row.route, row))} · ${c.esc(units.join(' · ') || 'Unit not recorded')}</small></th></tr>`;
  }).join('')}</tbody>` : model.groups.map(group => `<tbody data-prescription-kind="${group.kind}"><tr class="tg-band-heading"><th colspan="${columns.length + 1}" scope="rowgroup">${group.label} · ${group.rows.length}</th></tr>${group.rows.map(renderRow).join('')}</tbody>`).join('');
  const visibleDates = medicationDateVisibility(columns);
  const timeHeaders = columns.map((col, index) => {
    const current = new Date(col.start);
    const showDate = !options.embedded || visibleDates[index];
    return `<th scope="col" data-rx-column="${col.start}" title="${c.esc(col.start)}"><strong class="rx-date">${showDate ? `${current.getUTCDate()}/${current.getUTCMonth() + 1}` : ''}</strong><small${options.embedded ? ' class="sr-only"' : ''}>${col.start.slice(11, 16)}</small></th>`;
  }).join('');
  const labelHeader = '<th scope="col" class="rx-label-header">Prescription and state at cutoff</th>';
  const timeCols = columns.map(() => `<col style="width:${MEDICATION_COLUMN_WIDTH}px">`).join('');
  const columnsHtml = options.embedded ? `${timeCols}<col style="width:330px">` : `<col style="width:330px">${timeCols}`;
  return `<section class="rx-workspace time-workspace" data-time-section="medicationtimeline" aria-label="All medicines administration record">${options.embedded ? '' : `<div class="rx-toolbar"><h2>All medicines</h2>${c.rangeControl()}<label>Column <select id="rx-width" aria-label="Medication chart hours per column">${COLUMN_HOURS.map(hours => `<option value="${hours}" ${width === hours ? 'selected' : ''}>${hours} h</option>`).join('')}</select></label></div>`}
    <p class="pv-help">State at ${c.esc(c.fmt(c.chart.cutoff))} UTC · ■ giving, number above (S start dose, E early, ✓ on time, L late) · ^ bolus · ◇ recorded due time · □ recorded missed dose · grey band: prescription · blue band: recorded rate · dotted span: hold · ? end unknown</p>
    <div class="rx-viewport" role="region" tabindex="0" aria-label="Prescription rows and UTC time grid"><table class="rx-table${options.embedded ? ' rx-table-embedded' : ''}" style="width:calc(330px + ${columns.length} * ${MEDICATION_COLUMN_WIDTH}px)"><caption class="sr-only">Prescriptions, givings, holds, due times and missed doses. ${width} hours per column.</caption><colgroup>${columnsHtml}</colgroup><thead><tr>${options.embedded ? timeHeaders + labelHeader : labelHeader + timeHeaders}</tr></thead>${body}</table>${!model.groups.length ? c.empty('No prescriptions available in this source at this time') : ''}</div>
    <details class="pv-accounting"><summary>Reading this medication chart</summary><p>All available prescriptions stay listed; the time window selects givings and holds. Planned completion is not proof of an actual stop. Unknown infusion ends stop at the last known event, with no extrapolation. PCA marks are recorded pump totals, not individual presses. Select or focus a mark for its time, amount and source. A regular prescription has a Due lane: ◇ marks a due time recorded on a giving, shown once that time has passed, and the giving's mark shows S for the start dose of a course, E for a dose given early, ✓ on time (up to 60 minutes after) and L late. ${c.chart.capabilities?.doseOmissions === false ? 'This stored source has no omission records, so missed doses are not shown.' : 'The Missed lane shows □ for each missed dose from its charted omission record, from the minute it was charted, with the reason on hover or focus.'} A gap alone does not prove an omitted dose; a recorded interval does not generate extra due marks.</p>${model.unlinked.length ? `<p>${model.unlinked.length} giving records have no current linked prescription. ${model.unlinked.map(row => c.link('medication_administrations', row, 'Giving source')).join(' · ')}</p>` : ''}</details></section>`;
}
export function bindMedicationTimeline(root, c, { inspectors = true } = {}) {
  const view = root.querySelector('.rx-workspace:not(.rx-orders)');
  if (!view) return;
  view.querySelector('#rx-width')?.addEventListener('change', event => c.navigate({ gridWidth: event.target.value }, { preserveScroll: true, focus: 'rx-width' }));
  view.querySelectorAll('[data-rx-fold]').forEach(button => button.addEventListener('click', () => {
    let groups = c.route.gridPage === 'medicines' ? ['medicines:vitals'] : []; try { const value = JSON.parse(c.route.group || JSON.stringify(groups)); if (Array.isArray(value)) groups = value; } catch { /* default */ }
    const key = button.dataset.rxFold;
    c.navigate({ group: JSON.stringify(groups.includes(key) ? groups.filter(value => value !== key) : [...groups, key]) }, { preserveScroll: true, focus: button.id });
  }));
  if (inspectors) bindInspectors(view, root);
}

function orderFrequency(c, row) {
  return [code(c, 'prescriptions', 'kind', row.kind, row),
    row.interval_h != null ? `${row.kind === 'prn' ? 'At least' : 'Every'} ${c.number(row.interval_h)} h${row.kind === 'prn' ? ' between doses' : ''}` : '',
    row.schedule ? code(c, 'prescriptions', 'schedule', row.schedule, row) : '',
    row.lockout_min != null ? `Lockout ${c.number(row.lockout_min)} min` : '',
    row.max_per_24h != null ? `Maximum ${amount(c, row.max_per_24h, row.max_unit)} / 24 h` : '',
  ].filter(Boolean).join(' · ');
}
function orderAmount(c, row) {
  const dose = amount(c, row.dose, row.dose_unit);
  const rate = row.rate_min != null || row.rate_max != null
    ? `${row.rate_min == null ? '?' : c.number(row.rate_min)}${row.rate_max === row.rate_min ? '' : '–' + (row.rate_max == null ? '?' : c.number(row.rate_max))} ${row.rate_unit || 'unit not recorded'}` : '';
  return [dose, rate].filter(Boolean).join(' · ') || 'Not recorded';
}
/** Current source prescriptions, never a log of administrations or an editing surface. */
export function renderMedicationChart(c) {
  const model = medicationOrders(c.chart), history = c.route.type === 'history';
  const groups = history ? [{ key: 'history', label: 'Stopped and completed orders', rows: model.history }] : model.groups;
  const renderOrder = ({ row, state, holds, replacement }) => {
    const name = code(c, 'prescriptions', 'drug_key', row.drug_key, row);
    const notes = [row.preparation, row.indication ? `Indication: ${row.indication}` : '', row.target ? `Target: ${row.target}` : '',
      row.protocol_key ? `Protocol: ${code(c, 'prescriptions', 'protocol_key', row.protocol_key, row)}` : '',
      row.additive_drug_key ? `Added: ${code(c, 'prescriptions', 'additive_drug_key', row.additive_drug_key, row)} ${amount(c, row.additive_dose, row.additive_unit)}` : '',
    ].filter(Boolean);
    const holdDetails = state === 'on_hold' ? holds.map(hold => `<small class="rx-order-hold">${c.link('prescription_holds', hold, code(c, 'prescription_holds', 'reason', hold.reason, hold))} · Start ${c.esc(c.fmt(hold.start_time))} UTC${hold.end_time && compareTimes(hold.end_time, c.chart.cutoff) <= 0 ? ` · End ${c.esc(c.fmt(hold.end_time))} UTC` : ''}</small>`).join('') : '';
    const ended = state === 'stopped' ? `<small>Stopped ${c.esc(c.fmt(row.stop_time))} UTC · ${c.esc(code(c, 'prescriptions', 'stop_reason', row.stop_reason, row))}</small>` : '';
    return `<tr data-prescription="${c.esc(row.row_id)}" data-prescription-kind="${c.esc(row.kind)}" data-prescription-state="${state}" class="rx-order rx-${state}"><th scope="row"><strong>${state === 'on_hold' ? '<span class="rx-held-label">[Held by provider]</span> ' : ''}${c.link('prescriptions', row, name)}</strong>${notes.map(note => `<small>${c.esc(note)}</small>`).join('')}${replacement ? `<small>Replaces ${c.link('prescriptions', replacement, code(c, 'prescriptions', 'drug_key', replacement.drug_key, replacement) + ' · ' + c.fmt(replacement.start_time))}</small>` : ''}</th><td data-order-field="amount">${c.esc(orderAmount(c, row))}</td><td data-order-field="route">${c.esc(code(c, 'prescriptions', 'route', row.route, row))}</td><td data-order-field="frequency">${c.esc(orderFrequency(c, row))}</td><td data-order-field="start"><time datetime="${c.esc(row.start_time)}">${c.esc(c.fmt(row.start_time))} UTC</time>${row.planned_end_time ? `<small>Planned end ${c.esc(c.fmt(row.planned_end_time))} UTC</small>` : ''}</td><td data-order-field="status"><span class="rx-state rx-${state}">${states[state]}</span>${holdDetails}${ended}</td></tr>`;
  };
  const count = groups.reduce((total, group) => total + group.rows.length, 0);
  return `<section class="rx-workspace rx-orders" data-time-section="medicationchart" aria-label="Medication chart active orders"><div class="rx-toolbar"><h2>Medication chart</h2><div role="group" aria-label="Medication order list"><button type="button" id="rx-orders-active" data-rx-orders-tab="active" aria-pressed="${!history}">Active orders</button><button type="button" id="rx-orders-history" data-rx-orders-tab="history" aria-pressed="${history}">History</button></div></div><p class="pv-help">Read-only prescriptions at ${c.esc(c.fmt(c.chart.cutoff))} UTC. Givings, holds and recorded rates are in All medicines; individual administrations are in Doses given.</p>${count ? `<div class="rx-orders-viewport" role="region" tabindex="0" aria-label="${history ? 'Medication order history' : 'Active medication orders'}"><table class="rx-orders-table"><caption class="sr-only">${history ? 'Stopped and completed prescriptions' : 'Current prescriptions including held and not-started orders'}</caption><thead><tr>${['Medicine / preparation', 'Dose / rate', 'Route', 'Frequency / recorded kind', 'Start', 'Status'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead>${groups.filter(group => group.rows.length).map(group => `<tbody data-order-group="${group.key}"><tr class="rx-order-group"><th colspan="6" scope="rowgroup">${group.label} · ${group.rows.length}</th></tr>${group.rows.map(renderOrder).join('')}</tbody>`).join('')}</table></div>` : c.empty(history ? 'No stopped or completed prescriptions available' : 'No active prescriptions available')}<p class="pv-help">Planned completion is not proof of an actual stop. Frequency, preparation and end times appear only when recorded; no expiry or missing schedule is inferred.</p></section>`;
}
export function bindMedicationChart(root, c) {
  const view = root.querySelector('.rx-orders');
  if (!view) return;
  view.querySelectorAll('[data-rx-orders-tab]').forEach(button => button.addEventListener('click', () => {
    c.navigate({ type: button.dataset.rxOrdersTab === 'history' ? 'history' : '' }, { preserveScroll: true, focus: button.id });
  }));
}
