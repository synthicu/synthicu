import { patientFacts, allergyRows, sinceText, recentResults, microbiologyList, intakeOutput, resultsGrid, resultHistories, RESULT_GROUPS } from './patient_model.js';
import { inspector, rawValues, bindInspectors } from './timeline_grid.js';
import { referenceDirection } from './timeline_model.js';
import { displayCode, displayObservation, displayUnit, formatItemNumber } from './dictionary.js';
import { isNoGrowth } from './chart_helpers.js';

const code = (c, table, field, key, row = {}) => displayCode(c.chart.dictionary, table, field, key, row, field === 'susceptibilities' ? String : c.human);
const none = '<span aria-label="Not recorded">·</span>';
const computedNumber = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2, useGrouping: false });
const amount = (c, value) => value === null ? none : c.esc(computedNumber.format(value));
const signedAmount = (c, value) => value === null ? none : `${value > 0 ? '+' : ''}${amount(c, value)}`;
const shortDate = time => `${time.slice(8,10)}/${time.slice(5,7)}`;
const resultDate = time => `${shortDate(time)}/${time.slice(2,4)}`;
const shortTime = time => time.slice(11, 16);
const routeGroups = route => {
  try { const groups = JSON.parse(route.group || '[]'); return new Set(Array.isArray(groups) ? groups : []); }
  catch { return new Set(); }
};
const observation = (c, row) => displayObservation(c.chart.dictionary, row, { number: c.number });
const counted = (count, noun) => `${count} ${noun}${count === 1 ? '' : 's'}`;

// Display names from the visible contract, not inferred diagnoses.
const allergyLabels = { penicillin: 'Penicillin', sulfonamide: 'Sulfonamide / trimethoprim',
  no_known_drug_allergies: 'No known drug allergies', rash_not_immediate: 'Rash (not immediate)' };
export function renderAllergyStatus(c) {
  if (c.chart.capabilities?.allergies === false) return 'Not supplied by this source';
  const rows = allergyRows(c.chart);
  if (!rows.length) return 'No status recorded yet';
  const label = (field, value, row) => {
    const displayed = displayCode(c.chart.dictionary, 'allergies', field, value, row, String);
    return displayed === value && Object.hasOwn(allergyLabels, value) ? allergyLabels[value] : displayed;
  };
  return rows.map(row => {
    const name = label('allergy_key', row.allergy_key, row) || 'Label not recorded';
    const reaction = row.reaction ? label('reaction', row.reaction, row)
      : row.allergy_key === 'no_known_drug_allergies' ? '' : 'Reaction not recorded';
    const verification = row.verification === 'confirmed' ? 'Confirmed'
      : row.verification === 'unconfirmed' ? 'Unconfirmed'
        : row.verification ? `Verification: ${row.verification}` : 'Verification not recorded';
    const recorder = row.recorder_role ? ` · ${row.recorder_role}` : '';
    return `<span class="allergy-status">${c.esc(name)}${reaction ? ` · ${c.esc(reaction)}` : ''}<small>${c.esc(verification + recorder)} · ${c.esc(c.fmt(row.available_time))} UTC</small></span>`;
  }).join('');
}

export function renderPatientBar(c) {
  if (!c.chart?.patient) return '';
  const facts = patientFacts(c.chart);
  const measurement = selection => selection.groups.length ? selection.groups.map(({ row }) =>
    `<span>${c.esc(observation(c, row))}<small>${c.esc(c.fmt(row.event_time))}</small></span>`).join(' / ') : 'Not recorded';
  return `<section class="patient-bar" aria-label="Patient summary"><div class="patient-identity-slot"></div>
    <dl><div><dt>Weight</dt><dd>${measurement(facts.weight)}</dd></div><div><dt>Height</dt><dd>${measurement(facts.height)}</dd></div>
    <div><dt>Day of stay</dt><dd>${facts.day === null ? 'Not recorded' : `Day ${facts.day}<small>${c.esc(sinceText(facts.since))} since admission</small>`}</dd></div>
    <div><dt>Resuscitation status</dt><dd>Not shown here; see the record</dd></div>
    <div><dt>Allergies</dt><dd class="patient-allergies">${renderAllergyStatus(c)}</dd></div>
    ${['Isolation', 'Nil by mouth'].map(label => `<div><dt>${label}</dt><dd>Not shown here; see the record</dd></div>`).join('')}</dl>
    <button class="recent-results-link" data-section="recent">${counted(recentResults(c.chart).length, 'result')} in last 24 h</button></section>`;
}

function recent(c) {
  const rows = recentResults(c.chart);
  return `<p class="pv-help">Results made available in the 24 hours ending at ${c.esc(c.fmt(c.chart.cutoff))} UTC. Includes available amendments and earlier versions.</p>
    ${c.table(['Available UTC', 'Result', 'Event UTC', 'Status'], rows.map(({ row, table }) => `<tr><td>${c.esc(c.fmt(row.available_time))}</td><td>${c.link(table, row, c.titleOf(row))}<br>${c.esc(row.item_key ? observation(c, row) : row.value_text || row.text || '')}</td><td>${c.esc(c.fmt(row.event_time))}</td><td>${c.esc(code(c, table, 'status', row.status, row))}</td></tr>`), 'Results available in the last 24 hours')}`;
}
function cultures(c) {
  const samples = microbiologyList(c.chart);
  const fields = row => {
    const stage = String(row.stage || '').toLowerCase();
    const organism = row.organism_key || (['identification', 'susceptibility', 'final'].includes(stage) ? 'Organism not recorded' : '');
    const sensitivities = row.susceptibilities || (!isNoGrowth(row.organism_key) && ['susceptibility', 'final'].includes(stage) ? 'Sensitivities not recorded' : '');
    return (organism ? `<span>${c.esc(row.organism_key ? code(c, 'micro_results', 'organism_key', row.organism_key, row) : organism)}</span>` : '')
      + (sensitivities ? `<span>${c.esc(row.susceptibilities ? code(c, 'micro_results', 'susceptibilities', row.susceptibilities, row) : sensitivities)}</span>` : '');
  };
  const specimen = sample => sample.rows.length ? code(c, 'micro_results', 'specimen_type', sample.type)
    : [...new Set(sample.orders.map(row => code(c, 'orders', 'order_key', row.order_key, row) || 'Specimen type not recorded'))].join(' / ');
  const line = sample => `<tr data-culture="${c.esc(sample.key)}"><td><time>${c.esc(c.fmt(sample.event_time))}</time></td><td><time>${c.esc(c.fmt(sample.updated))}</time></td>
    <th scope="row">${c.esc(specimen(sample))}<small>${c.esc(sample.specimen_id || 'No specimen identifier')}</small></th><td>
    ${!sample.rows.length ? `<div class="culture-stage"><strong>Pending</strong>${sample.orders.map(row => `<small>Collected ${c.esc(c.fmt(row.collect_time))} · ${c.link('orders', row, 'Source')}</small>`).join('')}</div>` : ''}
    ${sample.rows.map(row => `<div class="culture-stage"><strong>${c.esc(code(c, 'micro_results', 'stage', row.stage, row))}</strong>
      ${fields(row)}
      ${row.value_text ? `<span>${c.esc(row.value_text)}</span>` : ''}${row.comment ? `<span>${c.esc(row.comment)}</span>` : ''}
      <small>Updated ${c.esc(c.fmt(row.available_time))} · ${c.link('micro_results', row, 'Source')}</small></div>`).join('')}</td></tr>`;
  return `<div class="pv-toolbar"><span>${counted(samples.length, 'culture')} · Whole stay · Newest collection first</span><button class="text-button" data-section="micro">Detailed microbiology</button></div>
    ${samples.length ? `<div class="table-scroll culture-list" tabindex="0" role="region" aria-label="All available cultures"><table><caption class="sr-only">Whole-stay microbiology, all available stages and sensitivities</caption><thead><tr><th scope="col">Collected UTC</th><th scope="col">Latest update UTC</th><th scope="col">Specimen</th><th scope="col">Stages, organism and sensitivities</th></tr></thead><tbody>${samples.map(line).join('')}</tbody></table></div>` : c.empty('No cultures available')}`;
}

function fluidGraph(c, columns) {
  // Plot the same accepted column totals shown in the table. Missing values
  // leave gaps; no interpolation or volume integration is performed here.
  const measures = c.route.selected === 'daily'
    ? [['dayIntake', 'Day-to-date intake'], ['dayOutput', 'Day-to-date output'], ['dayBalance', 'Day-to-date net'], ['cumulative', 'Net since admission']]
    : [['intake', 'Total intake'], ['output', 'Total output'], ['balance', 'Net for period'], ['cumulative', 'Net since admission']];
  return `<div class="io-graphs" aria-label="Documented intake and output graphs">${measures.map(([key, label]) => {
    const numeric = columns.map(column => column[key]).filter(value => typeof value === 'number' && Number.isFinite(value));
    const low = Math.min(0, ...numeric), high = Math.max(0, ...numeric), span = high - low || 1;
    const y = value => 4 + (high - value) / span * 92, zero = y(0);
    return `<figure class="io-graph"><figcaption>${label} <small>mL · Missing is not zero</small></figcaption><div class="io-graph-scroll" tabindex="0" role="region" aria-label="${label}, newest on the right"><div class="io-graph-columns" style="width:${columns.length * 80}px">${columns.map(column => {
      const value = column[key], present = typeof value === 'number' && Number.isFinite(value);
      return `<div class="io-graph-column" data-io-graph-column="${column.start}"><span class="io-graph-value">${['balance', 'dayBalance', 'cumulative'].includes(key) ? signedAmount(c, value) : amount(c, value)}</span><svg viewBox="0 0 80 100" aria-hidden="true"><line x1="0" x2="80" y1="${zero}" y2="${zero}" class="io-zero"/>${present ? `<rect x="18" y="${Math.min(zero, y(value))}" width="44" height="${Math.max(1, Math.abs(zero - y(value)))}" class="io-volume"/>` : ''}</svg><time><strong>${shortDate(column.start)}</strong><span>${shortTime(column.left)} – ${shortTime(column.end)}</span></time></div>`;
    }).join('')}</div></div></figure>`;
  }).join('')}</div>`;
}

function fluids(c) {
  const width = c.route.gridWidth === '1' ? 1 : 24, model = intakeOutput(c.chart, width);
  const columns = model.columns;
  if (!columns.length) return c.empty('No accounting period available');
  const open = routeGroups(c.route);
  const category = (column, direction, key) => column.amounts.find(entry => entry.direction === direction && entry.category === key);
  const total = (label, key, unit = 'mL') => `<tr id="io-total-${key}" class="io-total" data-io-row="${key}" tabindex="-1"><th scope="row">${label}<small>${unit}</small></th>${columns.map(col => `<td title="${c.esc(col[key] === null ? 'Not recorded' : col[key] + ' ' + unit)}">${['balance', 'dayBalance', 'cumulative'].includes(key) ? signedAmount(c, col[key]) : amount(c, col[key])}${key === 'intake' ? `<small>${amount(c, col.perKg)} mL/kg</small>` : ''}</td>`).join('')}</tr>`;
  const sourceRow = (row, reason = '') => `<div class="io-source">${c.link('fluid_io', row, c.number(row.volume_ml) + ' mL')}<span>${c.esc(c.fmt(row.period_start))} to ${c.esc(c.fmt(row.event_time))} UTC</span>${reason ? `<small>${c.esc(reason)}</small>` : ''}</div>`;
  const categoryRow = ([direction, key, label]) => {
    const token = `${direction}:${key}`, expanded = open.has(token), id = `io-${direction}-${key}`;
    const title = code(c, 'fluid_io', 'category', key) || label;
    const summary = `<tr data-io-category="${c.esc(token)}"><th scope="row"><button id="${c.esc(id)}" title="${c.esc(title)}" data-io-fold="${c.esc(token)}" aria-expanded="${expanded}">${expanded ? '−' : '+'} ${c.esc(label === key ? title : label)}</button></th>
      ${columns.map(col => `<td title="${c.esc(title)}">${amount(c, category(col, direction, key).volume)}${key === 'urine' && direction === 'out' ? `<small>${amount(c, col.urinePerKg)} mL/kg</small><small>${amount(c, col.urineRate)} mL/kg/h</small>` : ''}</td>`).join('')}</tr>`;
    const details = expanded ? `<tr class="io-details"><th scope="row">${c.esc(title)} sources</th><td colspan="${columns.length}">${model.records.filter(row => row.direction === direction && row.category === key).map(row => sourceRow(row,
      !columns.some(col => category(col, direction, key).rows.includes(row)) ? 'Crosses a column boundary. In admission total only; no split.' : '')).join('') || 'No accepted source volumes'}
      ${model.excluded.filter(entry => entry.row.direction === direction && entry.row.category === key).map(entry => sourceRow(entry.row, 'Excluded: ' + entry.reason)).join('')}</td></tr>` : '';
    return summary + details;
  };
  const table = `<div class="table-scroll io-viewport" role="region" tabindex="0" aria-label="Intake and output summary"><table class="io-table" style="width:calc(170px + ${columns.length} * 80px)"><caption class="sr-only">Documented intake and output by ${width === 24 ? 'UTC day' : 'hour'}</caption>
    <colgroup><col style="width:170px">${columns.map(() => '<col style="width:80px">').join('')}</colgroup><thead><tr><th scope="col">Documented volumes</th>${columns.map(col => `<th scope="col" data-io-column="${col.start}" title="${c.esc(col.left + ' to ' + col.end)}"><strong>${shortDate(col.start)}${width === 24 ? ` – ${shortDate(col.end)}` : ''}</strong><small>${shortTime(col.left)} – ${shortTime(col.end)}</small></th>`).join('')}</tr></thead>
    <tbody class="io-in"><tr class="pv-band"><th colspan="${columns.length + 1}" scope="rowgroup">In</th></tr>${model.categories.filter(([d]) => d === 'in').map(categoryRow).join('')}${total('Total intake', 'intake')}</tbody>
    <tbody class="io-out"><tr class="pv-band"><th colspan="${columns.length + 1}" scope="rowgroup">Out</th></tr>${model.categories.filter(([d]) => d === 'out').map(categoryRow).join('')}${total('Total output', 'output')}</tbody><tbody>${total(width === 24 ? 'Net for day' : 'Net for hour', 'balance')}${c.route.selected === 'daily' ? total('Day-to-date intake', 'dayIntake') + total('Day-to-date output', 'dayOutput') + total('Day-to-date net', 'dayBalance') : ''}${total('Net since admission', 'cumulative')}</tbody></table></div>`;
  const graph = c.route.view === 'graph';
  return `<div class="pv-toolbar"><label>Columns <select id="io-width" aria-label="Intake and output columns"><option value="24" ${width === 24 ? 'selected' : ''}>24 hours</option><option value="1" ${width === 1 ? 'selected' : ''}>1 hour</option></select></label><div role="group" aria-label="Intake and output layout"><button id="io-table-view" data-io-view="matrix" aria-pressed="${!graph}">Table</button><button id="io-graph-view" data-io-view="graph" aria-pressed="${graph}">Graph</button></div><button id="io-expand-all" data-io-expand="all">Expand all</button><button id="io-collapse-all" data-io-expand="none">Collapse all</button><button id="io-net-admit" data-io-jump="cumulative">Net Since Admit</button><button id="io-daily-totals" data-io-daily aria-pressed="${c.route.selected === 'daily'}">Daily Running Totals</button><span>UTC · Newest on right · Documented mL · Missing is not zero</span><button class="text-button" data-section="fluids">Detailed fluid review</button></div>
    ${graph ? fluidGraph(c, columns) : table}
    <details class="pv-accounting"><summary>Accounting and weight basis</summary><p>Partial documented volumes. Missing is not zero. No proration, rate integration or medication volumes. Each day runs 00:00 to 24:00 UTC; edge periods stop at admission and the cutoff. Net requires both intake and output documentation. A whole interval must fit a column to enter that column's total. Daily Running Totals accumulate completed whole intervals within that UTC day, reset at midnight and exclude cross-midnight intervals. Accepted longer intervals enter the admission net once at their end. Same-category overlaps and invalid volumes are excluded.</p>
    <p>Per-kg amounts use the latest unambiguous positive kg weight available by the column end. Urine mL/kg/h divides by recorded urine interval hours only, not hours with missing documentation. Computed amounts display up to two decimal places; their unrounded values are in cell titles. Source records retain their original values.</p>
    ${columns.map(col => `<p>${c.esc(col.start)}: ${col.weight ? `${c.esc(observation(c, col.weight))} at ${c.esc(col.weight.event_time)}` : 'Weight unavailable'}; ${c.esc(c.number(col.urineHours))} recorded urine hours.</p>`).join('')}
    ${model.excluded.map(entry => sourceRow(entry.row, entry.reason)).join('')}</details>`;
}

function results(c) {
  const group = c.route.type === 'core' || RESULT_GROUPS.some(([key]) => key === c.route.type) ? c.route.type : 'all';
  const gas = group === 'gases' && ['arterial', 'venous', 'Sample type not established'].includes(c.route.selected) ? c.route.selected : '';
  const model = resultsGrid(c.chart, group, gas);
  const histories = new Map(['lab_results', 'chart_events'].map(table => [table, resultHistories(c.chart, table)]));
  let serial = 0;
  const cell = (series, rows) => {
    if (!rows?.length) return none;
    const history = [...new Map(rows.flatMap(row => histories.get(series.table).get(row.row_id) || []).map(row => [row.row_id, row])).values()];
    const marked = rows.some(row => row.comment || row.supersedes_row_id || ['amended', 'corrected'].includes(row.status)) || history.length > rows.length;
    const summary = rows.map(row => {
      const direction = referenceDirection(row);
      return `<span class="result-reading ${direction ? 'tg-outside' : ''}">${c.esc(typeof row.value_num === 'number' ? formatItemNumber(c.chart.dictionary, row, row.value_num, c.number) : observation(c, row))}${direction ? `<span aria-label="${direction === 'high' ? 'Above' : 'Below'} reference range">${direction === 'high' ? '↑' : '↓'}</span>` : ''}</span>`;
    }).join('') + (marked ? '<sup class="result-amendment" aria-label="Comment or amendment">▤</sup>' : '');
    return inspector(c, `result-${++serial}`, summary, rawValues(c, rows, series.table)
      + (marked ? `<h3>Available history and comments</h3>${rawValues(c, history, series.table)}` : ''), 'Result values, source ranges, comments and available history');
  };
  const groups = [['all', 'All results'], ['core', 'Core bloods'], ...RESULT_GROUPS.map(([key, label]) => [key, label])];
  const nav = `<nav class="results-groups" aria-label="Result groups">${groups.map(([key, label]) => `<button id="results-${key}" data-result-group="${key}" aria-pressed="${group === key}">${label}</button>`).join('')}</nav>`;
  const gasControl = group === 'gases' ? `<label>Sample <select id="results-gas" aria-label="Gas sample type">${[['', 'All sample types'], ['arterial', 'Arterial'], ['venous', 'Venous'], ['Sample type not established', 'Type not established']].map(([key, label]) => `<option value="${key}" ${gas === key ? 'selected' : ''}>${label}</option>`).join('')}</select></label>` : '';
  const label = series => `${code(c, series.table, 'item_key', series.item, series.row)}${series.gasType ? ' · ' + code(c, 'lab_results', 'value_text', series.gasType, { item_key: 'gas_sample_type' }) : ''}`;
  const folded = routeGroups(c.route);
  const sections = group === 'core' ? [
    ['blood', 'FULL BLOOD COUNT', ['blood']], ['clotting', 'COAGULATION SCREEN', ['clotting']],
    ['biochemistry', 'CORE BIOCHEMISTRY', ['biochemistry', 'liver']],
  ] : RESULT_GROUPS.map(([key, name]) => [key, name.toUpperCase(), [key]]);
  const groupBody = (key, name, members, compact = false) => {
    const series = model.series.filter(s => members.includes(s.group));
    if (!series.length) return '';
    const closed = folded.has(`results:${key}`);
    const toggle = `<button id="results-fold-${key}" data-result-fold="results:${key}" aria-expanded="${!closed}">${closed ? '+' : '−'} ${name}</button>`;
    if (compact) return `<section class="results-card-group"><h2>${toggle}</h2>${closed ? '' : series.map(s => `<article><h3>${c.esc(label(s))} <small>${c.esc(displayUnit(c.chart.dictionary, s.row) || '')}</small></h3>${model.columns.filter(col => s.cells.has(col.key)).map(col => `<div class="result-card-value"><time>${c.esc(c.fmt(col.time))}</time>${cell(s, s.cells.get(col.key))}</div>`).join('')}</article>`).join('')}</section>`;
    return `<tbody data-result-band="${key}"><tr class="tg-band-heading"><th scope="rowgroup" colspan="${model.columns.length + 1}">${toggle}</th></tr>${closed ? '' : series.map(s => `<tr data-result-row="${c.esc(s.item)}"><th scope="row" class="tg-pinned" title="${c.esc(label(s))}">${c.esc(label(s))}<small>${c.esc(displayUnit(c.chart.dictionary, s.row) || '')}</small></th>${model.columns.map(col => `<td>${cell(s, s.cells.get(col.key))}</td>`).join('')}</tr>`).join('')}</tbody>`;
  };
  const table = `<div class="tg-viewport results-viewport" tabindex="0" role="region" aria-label="Results grid, newest collection on the left"><table class="tg-table results-table" style="width:calc(200px + ${model.columns.length} * 80px)"><caption class="sr-only">Results by collection time, newest on the left</caption><colgroup><col style="width:200px">${model.columns.map(() => '<col style="width:80px">').join('')}</colgroup>
    <thead><tr><th scope="col" class="tg-pinned">Result / unit</th>${model.columns.map(col => `<th scope="col" data-result-column="${c.esc(col.time)}" title="${c.esc(col.time + ' · Independent results at this time; no panel relationship inferred')}"><strong>${resultDate(col.time)}</strong><span>${shortTime(col.time)}</span></th>`).join('')}</tr></thead>
    ${sections.map(section => groupBody(...section)).join('')}</table></div>`;
  const cards = () => `<div class="results-records">${sections.map(section => groupBody(...section, true)).join('')}</div>`;
  return `<div class="pv-toolbar"><span>Newest on left · UTC · ↑ high · ↓ low · ▤ comment/amendment</span>${gasControl}<button class="text-button" data-section="labs">Detailed laboratory</button><label>Layout <select id="results-layout" aria-label="Results layout"><option value="auto" ${c.route.view !== 'matrix' ? 'selected' : ''}>Auto</option><option value="matrix" ${c.route.view === 'matrix' ? 'selected' : ''}>Grid</option></select></label></div>
    <div class="results-layout">${nav}${model.series.length ? c.compact && c.route.view !== 'matrix' ? cards() : table : c.empty('No results available in this group')}</div>`;
}

export function renderPatientView(c) {
  const render = { results, intake: fluids, cultures, recent }[c.route.section];
  const controls = ['results','intake'].includes(c.route.section) ? `<div class="pv-time-navigation" role="group" aria-label="Time columns"><button type="button" data-time-scroll="-1" aria-label="Scroll time columns left">←</button><button type="button" data-time-scroll="1" aria-label="Scroll time columns right">→</button></div>` : '';
  return render ? `<section class="patient-view" aria-label="${c.esc(c.route.section)}">${controls}${render(c)}</section>` : null;
}
export function bindTimeColumnNavigation(view) {
  const graphs = [...view.querySelectorAll('.io-graph-scroll')];
  let alignedLeft = graphs[0]?.scrollLeft || 0;
  const alignGraphs = left => {
    const maximum = Math.max(0, Math.min(...graphs.map(pane => pane.scrollWidth - pane.clientWidth)));
    alignedLeft = Math.max(0, Math.min(maximum, left));
    for (const pane of graphs) {
      if (Math.abs(pane.scrollLeft - alignedLeft) > .5) pane.scrollTo({left:alignedLeft,behavior:'auto'});
    }
  };
  // Each graph has the same 80px time columns. A manual scroll or a time arrow
  // moves all four plots to the same time coordinate, including at either end.
  graphs.forEach(pane => pane.addEventListener('scroll', () => {
    if (Math.abs(pane.scrollLeft - alignedLeft) > .5) alignGraphs(pane.scrollLeft);
  }));
  view.querySelectorAll('[data-time-scroll]').forEach(button => button.addEventListener('click', () => {
    const direction = Number(button.dataset.timeScroll);
    if (graphs.length) {
      const step = Math.max(80, Math.floor(Math.min(...graphs.map(pane => pane.clientWidth)) / 80) * 80);
      alignGraphs(graphs[0].scrollLeft + direction * step);
    } else {
      const viewport = view.querySelector('.results-viewport,.io-viewport');
      if (viewport) viewport.scrollBy({left:direction*Math.max(80,viewport.clientWidth-200),behavior:'auto'});
    }
  }));
}
export function bindPatientViews(root, c) {
  const view = root.querySelector('.patient-view');
  if (!view) return;
  bindTimeColumnNavigation(view);
  bindInspectors(view, root);
  const navigate = (change, focus) => c.navigate(change, { preserveScroll: true, focus });
  view.querySelector('#io-width')?.addEventListener('change', e => navigate({ gridWidth: e.target.value }, 'io-width'));
  view.querySelector('[data-io-daily]')?.addEventListener('click', () => navigate({ selected: c.route.selected === 'daily' ? '' : 'daily' }, 'io-daily-totals'));
  view.querySelectorAll('[data-io-view]').forEach(button => button.addEventListener('click', () => navigate({ view: button.dataset.ioView }, button.id)));
  view.querySelectorAll('[data-io-expand]').forEach(button => button.addEventListener('click', () => {
    const groups = button.dataset.ioExpand === 'all'
      ? intakeOutput(c.chart, c.route.gridWidth === '1' ? 1 : 24).categories.map(([direction, key]) => `${direction}:${key}`) : [];
    navigate({ group: JSON.stringify(groups), view: 'matrix' }, button.id);
  }));
  view.querySelectorAll('[data-io-jump]').forEach(button => button.addEventListener('click', () => {
    const id = `io-total-${button.dataset.ioJump}`;
    if (c.route.view === 'graph') { navigate({ view: 'matrix' }, id); return; }
    const target = view.querySelector(`#${id}`);
    target?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    target?.focus({ preventScroll: true });
  }));
  view.querySelectorAll('[data-io-fold]').forEach(button => button.addEventListener('click', () => {
    const expanded = [...view.querySelectorAll('[data-io-fold][aria-expanded=true]')].map(el => el.dataset.ioFold);
    const key = button.dataset.ioFold;
    navigate({ group: JSON.stringify(expanded.includes(key) ? expanded.filter(k => k !== key) : [...expanded, key]) }, button.id);
  }));
  view.querySelectorAll('[data-result-group]').forEach(button => button.addEventListener('click', () => navigate({ type: button.dataset.resultGroup, selected: '' }, button.id)));
  view.querySelectorAll('[data-result-fold]').forEach(button => button.addEventListener('click', () => {
    const groups = routeGroups(c.route), key = button.dataset.resultFold;
    groups.has(key) ? groups.delete(key) : groups.add(key);
    navigate({ group: JSON.stringify([...groups]) }, button.id);
  }));
  view.querySelector('#results-gas')?.addEventListener('change', e => navigate({ selected: e.target.value }, 'results-gas'));
  view.querySelector('#results-layout')?.addEventListener('change', e => navigate({ view: e.target.value }, 'results-layout'));
}
