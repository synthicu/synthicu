import { COLUMN_HOURS, GRID_PAGES, gridPage, gridWidth, gridWindow, timeColumns, columnRows, cellValues, outsideReference, referenceDirection, doseSummary, pageBands, pressureSeries, medicineRoutes, infusionColumns, continuousIntervals, infectionGraphs, visibleRows } from './timeline_model.js';
import { renderMedicationTimeline, bindMedicationTimeline, medicationDateVisibility } from './medication_view.js';
import { compareTimes, timeDifferenceMicros } from './review_model.js';
import { inspector, bindInspectors, disposeInspectors } from './timeline_popovers.js';
export { inspector, bindInspectors, disposeInspectors } from './timeline_popovers.js';
import { isNumber, itemReferenceRange, observationLabel } from './chart_helpers.js';
import { displayCode, displayUnit, displayObservation, displayMedication, formatItemNumber, compareKeys } from './dictionary.js';

const missing = '<span class="tg-missing" aria-label="No available documentation">·</span>';
const code = (c, table, field, value, row = {}) => displayCode(c.chart.dictionary, table, field, value, row, observationLabel);
const value = (c, row) => displayObservation(c.chart.dictionary, row, { number: c.number });
const date = time => `${Number(time.slice(8,10))}/${Number(time.slice(5,7))}`;
const clock = time => time.slice(11, 16);
const stamp = (c, time) => `${c.fmt(time)} UTC`;
const unit = (c, row) => displayUnit(c.chart.dictionary, row) ?? (isNumber(row.value_num) ? 'Unit not documented' : 'Text observation');
const cellValue = (c, row) => isNumber(row.value_num) ? formatItemNumber(c.chart.dictionary, row, row.value_num, c.number) : value(c, row);
const rangeMark = row => referenceDirection(row) === 'high' ? '<span aria-label="Above reference range">↑</span>' : referenceDirection(row) === 'low' ? '<span aria-label="Below reference range">↓</span>' : '';
const reading = (c, row) => `<span class="tg-reading ${outsideReference(row) ? 'tg-outside' : ''}">${c.esc(cellValue(c, row))}${rangeMark(row)}</span>`;
export function rawValues(c, rows, table) {
  return rows.map(row => `<div class="tg-source ${outsideReference(row) ? 'tg-outside' : ''}">
    <b>${c.esc(code(c, table, 'item_key', row.item_key, row))}</b><strong>${c.esc(value(c, row))}${rangeMark(row)}</strong>
    <time>${c.esc(row.event_time)}</time><small>Available ${c.esc(row.available_time)}</small>
    <small>${row.superseded ? 'Superseded source · ' : ''}${c.esc(code(c, table, 'status', row.status, row))}${row.specimen_id ? ' · Specimen ' + c.esc(row.specimen_id) : ''}</small>
    <small>Reference: ${c.esc(itemReferenceRange(c.chart.dictionary, row, c.number))}</small>
    ${row.comment ? `<p>${c.esc(row.comment)}</p>` : ''}${c.link(table, row, 'Open source record')}</div>`).join('');
}
function medicineDetail(c, row) {
  return `<div class="tg-source"><strong>${c.esc(displayMedication(c.chart.dictionary, row, c.number))}</strong>
    <span>${c.esc(code(c, 'medication_administrations', 'route', row.route, row) ?? 'Route not supplied')}</span>
    <time>Event ${c.esc(row.event_time)}</time><small>Available ${c.esc(row.available_time)}</small>
    <small>Start ${c.esc(row.start_time || row.event_time)} · End ${c.esc(row.end_time || 'unknown')}</small>
    ${row.comment ? `<p>${c.esc(row.comment)}</p>` : ''}${c.link('medication_administrations', row, 'Open source record')}</div>`;
}
function observationCell(c, rows, table, id, pair = null, coarse = false, columns = 1, repeatedText = false) {
  if (!rows.length) return missing;
  const parts = (pair ? pair.map(key => rows.filter(row => row.item_key === key)) : [rows]).map(records => {
    const candidates = cellValues(records);
    // Equal-time conflicting values have no clinical winner. When the compact
    // summary requires one value, use an unresolved mark and retain every source.
    const shown = !coarse && records.length <= 2 && !repeatedText ? records
      : candidates.ambiguous ? [] : candidates.groups.length ? [candidates.groups[0].row] : [];
    return { records, shown, ambiguous: candidates.ambiguous };
  });
  const shown = parts.flatMap(part => part.shown), hidden = rows.filter(row => !shown.includes(row));
  const ambiguous = parts.some(part => part.ambiguous), hiddenAbnormal = hidden.some(outsideReference);
  const textOnly = !pair && rows.every(row => !isNumber(row.value_num) && !/[0-9]/.test(cellValue(c, row)));
  const readings = part => part.shown.map(row => reading(c, row)).join(textOnly ? ' · ' : '')
    || (part.ambiguous ? '<span class="tg-unresolved" aria-label="Latest conflicting values not established">?</span>' : '·');
  const values = pair ? parts.map((part, index) => `<span class="tg-pressure-component">${index ? '/' : ''}<span class="${part.shown.length > 1 ? 'tg-pressure-stack' : ''}">${readings(part)}</span></span>`).join('') : readings(parts[0]);
  const summary = `<span class="tg-cell-values${textOnly ? ' tg-text-value' : ''}${pair ? ' tg-paired-values' : shown.length > 1 ? ' tg-stacked-values' : ''}">${values}</span>`
    + (hidden.length ? `<sup class="tg-multi${hiddenAbnormal ? ' tg-hidden-abnormal' : ''}" aria-label="${hidden.length} hidden source values${hiddenAbnormal ? '; includes a value outside its source reference range' : ''}">•</sup>` : '')
    + (ambiguous ? '<sup class="tg-conflict" aria-label="Conflicting values">!</sup>' : '');
  return inspector(c, id, summary,
    `<p>${columns > 1 ? `Same text documented in each of ${columns} consecutive columns. ` : ''}${rows.length} values.${pair ? ' Systolic and diastolic components are selected independently; compare their exact source times below.' : ''}</p>`
      + (ambiguous ? '<p>Conflicting same-event candidates. No precedence established.</p>' : '') + rawValues(c, rows, table),
    `${parts.some(part => part.ambiguous && !part.shown.length) ? 'Latest conflicting values not established' : columns > 1 ? `Same text documented in ${columns} consecutive columns` : pair ? 'Systolic and diastolic values' : coarse || rows.length > 2 ? 'Latest recorded value in this column' : 'Recorded values in this column'}${rows.length > 1 ? `; ${rows.length} values` : ''}. Hover or focus for every value and time.`);
}
function dosesCell(c, rows, id, units = []) {
  if (!rows.length) return '';
  const summary = doseSummary(rows);
  const totals = summary.totals.map(part => {
    const sample = rows.find(row => (row.dose_unit ?? null) === part.unit && (row.route ?? null) === part.route);
    const label = displayUnit(c.chart.dictionary, sample, 'dose_unit') ?? 'Unit not supplied';
    const amount = part.missing ? 'Total incomplete' : part.count > 1 && part.unit === null ? 'Total unavailable' : c.number(part.total);
    return { text: `${amount} ${label}`, amount: `${amount}${units.length > 1 ? ` [${units.indexOf(part.unit) + 1}]` : ''}` };
  });
  const totalText = totals.map(part => part.text).join('; ');
  const marks = rows.map(row => {
    const amount = Number.isFinite(row.dose) ? row.dose.toLocaleString('en-GB', {maximumFractionDigits:12}) : '?';
    const label = row.dose_unit === 'application' || row.dose_unit === 'applications' ? `${amount}x` : amount;
    const identity = units.length > 1 ? ` [${units.indexOf(row.dose_unit ?? null) + 1}]` : '';
    return `<span class="tg-dose-item"><span class="tg-dose-label">${c.esc(label + identity)}</span><span class="tg-dose-mark" aria-hidden="true">■</span></span>`;
  }).join('');
  return inspector(c, id, `<span class="tg-dose-items">${marks}</span>`,
    `<p>${summary.count} doses · Total ${c.esc(totalText)}</p>` + rows.map(row => medicineDetail(c, row)).join(''), `${summary.count} dose${summary.count === 1 ? '' : 's'}: ${totalText}. Hover or focus for each dose.`, 'tg-dose');
}
function heading(c, label, detail = '', fullLabel = label) {
  const accessibleLabel = c.esc(fullLabel + (detail ? ' · ' + detail : ''));
  return `<th scope="row" class="tg-pinned" title="${accessibleLabel}" aria-label="${accessibleLabel}"><span class="tg-row-label"><strong>${c.esc(label)}</strong>${detail ? `<small>${c.esc(detail)}</small>` : ''}</span></th>`;
}
function textRuns(cells) {
  const runs = [];
  for (const cell of cells) {
    const row = cell.rows[0];
    // Join observations, never infer a carried value through an empty column.
    // Distinct or ambiguous source values keep their own column and inspector.
    const textKey = value => value && !isNumber(value.value_num) && value.value_text
      ? JSON.stringify([value.item_key, value.value_text, value.unit, value.status, value.comment]) : null;
    const firstKey = textKey(row), key = firstKey && cell.rows.every(value => textKey(value) === firstKey) ? firstKey : null;
    const previous = runs.at(-1);
    if (key && previous?.key === key) {
      previous.columns += 1; previous.rows.push(...cell.rows);
    } else runs.push({ key, columns: 1, rows: [...cell.rows] });
  }
  return runs;
}
function observations(c, band, columns, window, nextId, compact) {
  return pressureSeries(band.rows).map(series => {
    const label = series.label || code(c, series.table, 'item_key', series.item, series.rows[0]);
    const detail = `${series.gasType ? `${code(c, 'lab_results', 'value_text', series.gasType, { item_key: 'gas_sample_type' })} · ` : ''}${unit(c, series.rows[0])}`;
    const buckets = columnRows(series.rows, columns, window);
    const cells = columns.map(col => ({ col, rows: buckets.get(col.key) }));
    const coarse = columns.length && timeDifferenceMicros(columns[0].end, columns[0].start) > 3_600_000_000;
    if (compact) return `<article class="tg-card"><h3>${c.esc(label)}<small>${c.esc(detail)}</small></h3>${cells.filter(cell => cell.rows.length).map(({ col, rows }) => `<div class="tg-card-cell"><time>${date(col.start)} ${clock(col.start)}</time>${observationCell(c, rows, series.table, nextId(), series.pair, coarse)}</div>`).join('')}</article>`;
    return `<tr data-grid-row="${c.esc(label)}">${textRuns(cells).map(({ rows, columns: count, key }) => `<td${count > 1 ? ` colspan="${count}" class="tg-text-run"` : ''}>${observationCell(c, rows, series.table, nextId(), series.pair, coarse, count, !!key)}</td>`).join('')}${heading(c, label, detail)}</tr>`;
  }).join('');
}
function positionInGrid(time, columns) {
  return Math.max(0, Math.min(100, timeDifferenceMicros(time, columns[0].start) / timeDifferenceMicros(columns.at(-1).end, columns[0].start) * 100));
}
function graphs(c, columns, window, nextId, compact) {
  return infectionGraphs(c.chart, window).map(plot => {
    const rows = plot.groups.flatMap(group => group.rows), values = rows.flatMap(row => [row.value_num, row.ref_low, row.ref_high].filter(isNumber));
    const low = Math.min(...values), high = Math.max(...values), padding = (high - low || Math.abs(high) || 1) * .1;
    const min = low - padding, max = high + padding, y = value => 8 + (max - value) / (max - min) * 58;
    const x = time => positionInGrid(time, columns) * 10;
    const bands = plot.groups.map((group, index) => group.rows.map(row => {
      if (!isNumber(row.ref_low) && !isNumber(row.ref_high)) return '';
      const col = columns.find(col => compareTimes(row.event_time, col.start) >= 0 && compareTimes(row.event_time, col.end) < 0);
      if (!col) return '';
      const top = y(isNumber(row.ref_high) ? row.ref_high : max), bottom = y(isNumber(row.ref_low) ? row.ref_low : min);
      return `<rect class="infection-reference infection-series-${index}" x="${x(col.start)}" y="${top}" width="${x(col.end) - x(col.start)}" height="${Math.max(0, bottom - top)}"><title>${c.esc(code(c, group.table, 'item_key', row.item_key, row) + ': ' + itemReferenceRange(c.chart.dictionary, row, c.number))}</title></rect>`;
    }).join('')).join('');
    const lines = plot.groups.map((group, index) => {
      const times = new Map();
      for (const row of group.rows) {
        if (!times.has(row.event_time)) times.set(row.event_time, []);
        times.get(row.event_time).push(row);
      }
      let previous = null;
      return [...times.values()].map(candidates => {
        const selection = cellValues(candidates);
        if (selection.ambiguous) { previous = null; return ''; }
        const row = candidates[0], segment = previous ? `<line class="infection-line infection-series-${index}" x1="${x(previous.event_time)}" y1="${y(previous.value_num)}" x2="${x(row.event_time)}" y2="${y(row.value_num)}"/>` : '';
        previous = row;
        return segment;
      }).join('');
    }).join('');
    const points = plot.groups.map((group, index) => group.rows.map(row => inspector(c, nextId(), '<span class="infection-dot" aria-hidden="true"></span>',
      rawValues(c, [row], group.table), `${code(c, group.table, 'item_key', row.item_key, row)}: ${value(c, row)} at ${row.event_time}`,
      `infection-point infection-series-${index}`, `left:${positionInGrid(row.event_time, columns)}%;top:${y(row.value_num)}px`)).join('')).join('');
    const legend = plot.groups.map((group, index) => `<span class="infection-series-${index}">${c.esc(code(c, group.table, 'item_key', group.item, group.rows[0]))}${index ? ' · dashed' : ''}</span>`).join(' · ');
    const graph = `<div class="infection-plot" data-infection-plot="${c.esc(plot.label)}"><svg viewBox="0 0 1000 76" preserveAspectRatio="none" aria-hidden="true">${columns.map(col => `<line class="infection-grid" x1="${x(col.start)}" x2="${x(col.start)}" y1="0" y2="76"/>`).join('')}${bands}${lines}</svg>${points}</div>`;
    const label = `${plot.label} · ${displayUnit(c.chart.dictionary, rows[0]) ?? 'Unit not recorded'}`;
    const limits = `${c.number(low)} to ${c.number(high)}`;
    if (compact) return `<article class="tg-card infection-card"><h3>${c.esc(label)}<small>${c.esc(limits)}</small></h3><p>${legend}</p><p class="pv-help">${shortAxis(columns[0].start)} to ${shortAxis(columns.at(-1).end)} UTC</p>${graph}</article>`;
    return `<tr class="infection-graph-row"><td colspan="${columns.length}" class="tg-track-cell">${graph}</td><th scope="row" class="tg-pinned">${c.esc(label)}<small>${c.esc(limits)}</small><div class="infection-legend">${legend}</div></th></tr>`;
  }).join('');
}
const shortAxis = time => time.slice(5, 16).replace('T', ' ');
function intervalTrack(c, bars, columns, nextId, table = 'procedures') {
  return `<div class="tg-procedure-track">${bars.map(bar => {
    const left = positionInGrid(bar.start, columns), right = positionInGrid(bar.end, columns);
    const label = code(c, table, 'procedure_key', bar.row.procedure_key, bar.row);
    return inspector(c, nextId(), `${c.esc(label)}${bar.unknownEnd ? ' ?' : ''}`,
      `<p>Start ${c.esc(bar.sourceStart)} · End ${c.esc(bar.sourceEnd || 'unknown')}</p>${c.link(table, bar.row, 'Open procedure')}`,
      `${label} source interval`, 'tg-procedure-bar', `left:${left}%;width:${Math.max(.1, right-left)}%`);
  }).join('')}</div>`;
}
function medicineUnits(c, rows, field) {
  const units = [...new Set(rows.map(row => row[field] ?? null))];
  const text = units.map((raw, index) => {
    const row = rows.find(row => (row[field] ?? null) === raw);
    return `${units.length > 1 ? `[${index + 1}] ` : ''}${displayUnit(c.chart.dictionary, row, field) ?? 'Unit not supplied'}`;
  }).join('; ');
  return { units, text };
}
function infusionCell(c, snapshot, id, units) {
  if (!snapshot.records.length) return '';
  const changes = snapshot.changes.filter(bar => !bar.unknownEnd || snapshot.rates.some(row => row.row_id === bar.row.row_id));
  const displayed = [...new Map([...changes.map(bar => bar.row), ...snapshot.rates].map(row => [row.row_id,row])).values()];
  const rates = displayed.map(row => `${c.number(row.rate)}${units.length > 1 ? ` [${units.indexOf(row.rate_unit ?? null) + 1}]` : ''}`).join(' | ');
  const changed = snapshot.changes.length > 0;
  const detail = `<p>Rate immediately before the column's right edge, or at the selected window end if earlier. No rate is carried past a documented end or last known event.</p>
    ${changed ? `<p>${snapshot.changes.length} start/rate change records in this column.</p>` : ''}
    ${snapshot.stops.length ? '<p>Recorded stop in this column.</p>' : ''}
    ${snapshot.unknown.length ? '<p>End unknown. The mark is at the last known event; ongoing treatment is not established.</p>' : ''}
    ${snapshot.ambiguous ? '<p>Conflicting or concurrent source rates. No precedence established.</p>' : ''}
    ${snapshot.records.map(bar => medicineDetail(c, bar.row)).join('')}`;
  return inspector(c, id, `<span class="tg-rate">${displayed.length ? displayed.map(row => `<span class="tg-rate-change">${c.esc(c.number(row.rate))}${units.length > 1 ? ` [${units.indexOf(row.rate_unit ?? null)+1}]` : ''}</span>`).join('') : snapshot.unknown.length ? '?' : '·'}</span>${changed ? '<sup class="tg-multi" aria-label="Start or rate change">•</sup>' : ''}${snapshot.ambiguous ? '<sup class="tg-conflict" aria-label="Conflicting rates">!</sup>' : ''}`,
    detail, `Recorded changes and column-end rates ${rates || 'not established'}. Hover or focus for every change and source interval.`, 'tg-infusion');
}
function medicines(c, band, columns, window, nextId, compact) {
  return [...band.rows].sort((a, b) => compareKeys(c.chart.dictionary, 'drugs', a.drug, b.drug)).flatMap(medicineRoutes).map(group => {
    const drug = code(c, 'medication_administrations', 'drug_key', group.drug);
    const route = code(c, 'medication_administrations', 'route', group.route) ?? 'Route not supplied';
    const label = `${drug} · ${route}`;
    const rateUnits = medicineUnits(c, group.bars.map(bar => bar.row), 'rate_unit');
    const doseUnits = medicineUnits(c, group.doses, 'dose_unit');
    const shortRoute = ({ 'Intravenous infusion': 'IV inf.', Intravenous: 'IV', Nasogastric: 'NG', Subcutaneous: 'SC' })[route] || route;
    const detail = `${shortRoute} · ` + [rateUnits.text && `${doseUnits.text ? 'Rate ' : ''}${rateUnits.text}`, doseUnits.text && `${rateUnits.text ? 'Dose ' : ''}${doseUnits.text}`].filter(Boolean).join(' · ');
    const buckets = columnRows(group.doses, columns, window);
    const snapshots = infusionColumns(group.bars, columns, window);
    const cells = snapshots.map(snapshot => ({ col: snapshot.col, body: infusionCell(c, snapshot, nextId(), rateUnits.units) + dosesCell(c, buckets.get(snapshot.col.key), nextId(), doseUnits.units) }));
    if (compact) return `<article class="tg-card"><h3>${c.esc(label)}<small>${c.esc(detail)}</small></h3>${cells.filter(cell => cell.body).map(cell => `<div class="tg-card-cell"><time>${date(cell.col.start)} ${clock(cell.col.start)}</time>${cell.body}</div>`).join('')}</article>`;
    const spans = continuousIntervals(group.bars).filter(span => compareTimes(span.start, span.end) < 0).map(span => {
      const left = positionInGrid(span.start, columns), right = positionInGrid(span.end, columns);
      return `<span aria-hidden="true" class="tg-running-bar" style="left:${left}%;width:${Math.max(.12, right-left)}%"></span>`;
    }).join('');
    const unknown = group.bars.filter(bar => bar.unknownEnd).map(bar => `<span class="tg-unknown-end" aria-label="Unknown end" style="left:${positionInGrid(bar.end, columns)}%">?</span>`).join('');
    return `<tr data-grid-row="${c.esc(label)}" data-grid-drug="${c.esc(group.drug)}" data-grid-route="${c.esc(group.route || '')}"><td colspan="${columns.length}" class="tg-track-cell"><div class="tg-medication-track" style="grid-template-columns:repeat(${columns.length},var(--tg-column-width,49px))">${spans}${unknown}${cells.map(cell => `<div class="tg-rate-cell" data-column="${cell.col.start}">${cell.body || missing}</div>`).join('')}</div></td>${heading(c, drug, detail, label)}</tr>`;
  }).join('');
}
function cultures(c, band, columns, window, nextId, compact) {
  return band.rows.map(group => {
    const label = code(c, 'micro_results', 'specimen_type', group.key);
    const buckets = columnRows(group.samples, columns, window);
    const cells = columns.map(col => {
      const body = buckets.get(col.key).map(sample => inspector(c, nextId(), `<span class="tg-culture-mark" aria-hidden="true">◇</span>`,
        `<p>Sample ${c.esc(sample.rows[0].specimen_id || 'identifier not supplied')} · ${c.esc(sample.event_time)}</p>` + sample.rows.map(row => `<div class="tg-source"><strong>${c.esc(code(c, 'micro_results', 'stage', row.stage, row))}</strong><span>${c.esc(code(c, 'micro_results', 'organism_key', row.organism_key, row))}</span><span>${c.esc(code(c, 'micro_results', 'susceptibilities', row.susceptibilities, row))}</span><p>${c.esc(row.value_text)}</p><small>Available ${c.esc(row.available_time)}</small>${c.link('micro_results', row, 'Open culture record')}</div>`).join(''), `${label} sample at ${stamp(c, sample.event_time)}. Hover or focus for results.`, 'tg-culture')).join('');
      return compact ? (body ? `<div class="tg-card-cell"><time>${date(col.start)}</time>${body}</div>` : '') : `<td>${body || missing}</td>`;
    }).join('');
    return compact ? `<article class="tg-card"><h3>${c.esc(label)}</h3>${cells}</article>` : `<tr>${cells}${heading(c, label, 'One mark per sample')}</tr>`;
  }).join('');
}

function fluids(c, band, columns, window, nextId, compact) {
  const sumDirection = (rows, direction) => {
    const selected = rows.filter(row => row.direction === direction);
    return selected.length ? selected.reduce((sum, row) => sum + row.volume_ml, 0) : null;
  };
  const hours = band.days.flatMap(day => day.hours.map(hour => ({ ...hour, day: day.start.slice(0, 10) })))
    .filter(hour => compareTimes(hour.end, window.start) > 0)
    .map(hour => {
      const records = hour.records.filter(row => compareTimes(row.period_start, window.start) >= 0);
      const intake = sumDirection(records, 'in'), output = sumDirection(records, 'out');
      return { ...hour, records, amounts: { intake, output, balance: intake !== null && output !== null ? intake - output : null } };
    });
  const accepted = band.days.flatMap(day => day.records).filter(row => compareTimes(row.period_start, window.start) >= 0);
  const hourlyTotal = key => {
    const amounts = hours.map(hour => hour.amounts[key]).filter(isNumber);
    return amounts.length ? amounts.reduce((sum, amount) => sum + amount, 0) : null;
  };
  const categories = [...new Map(accepted.map(row => [JSON.stringify([row.direction, row.category]), row])).values()];
  const definitions = categories.map(row => ({ label: `${row.direction === 'in' ? 'Intake' : 'Output'} · ${code(c, 'fluid_io', 'category', row.category, row)}`, key: [row.direction, row.category] }));
  definitions.push({ label: 'Hourly intake', key: 'intake' }, { label: 'Hourly output', key: 'output' }, { label: 'Hourly net', key: 'balance' });
  if (band.key === 'renalIo') definitions.push({ label: 'Daily running documented net', key: 'cumulative' });
  const rows = definitions.map(definition => {
    const cells = columns.map(col => {
      // Hourly accounting keeps its interval-end convention. Unlike point
      // samples, a volume for 08:00–09:00 belongs to the 08:00 clock interval.
      const matches = hours.filter(hour => compareTimes(hour.start, col.start) >= 0 && compareTimes(hour.start, col.end) < 0);
      const entries = matches.map(hour => {
        const records = hour.records.filter(row => !Array.isArray(definition.key) || (row.direction === definition.key[0] && row.category === definition.key[1]));
        const amount = Array.isArray(definition.key) ? (records.length ? records.reduce((sum, row) => sum + row.volume_ml, 0) : null)
          : definition.key === 'cumulative' ? hour.cumulative : hour.amounts[definition.key];
        if (amount === null || (definition.key === 'cumulative' && !band.days.find(day => day.start.startsWith(hour.day))?.records.some(row => compareTimes(row.event_time, hour.end) <= 0))) return '';
        return `<span class="tg-fluid-amount"><span class="sr-only">${hour.day} ${clock(hour.start)}–${clock(hour.end)} </span><strong>${c.esc(c.number(amount))}</strong>${definition.key === 'cumulative' ? '<span class="sr-only"> partial documented total</span>' : ''}</span>`;
      }).filter(Boolean);
      const details = matches.flatMap(hour => [...hour.records, ...hour.unallocated]).map(row => `<div class="tg-source">${c.esc(code(c, 'fluid_io', 'category', row.category, row))} · ${c.esc(c.number(row.volume_ml))} mL<time>${c.esc(row.period_start)} to ${c.esc(row.event_time)}</time>${c.link('fluid_io', row, 'Open fluid record')}</div>`).join('');
      const body = entries.length ? inspector(c, nextId(), entries.join(''), details || '<p>No contributing records in this hour.</p>', `${definition.label}, hourly amounts in ${date(col.start)} ${clock(col.start)} column`) : missing;
      return compact ? (entries.length ? `<div class="tg-card-cell"><time>${date(col.start)}</time>${body}</div>` : '') : `<td>${body}</td>`;
    }).join('');
    const total = Array.isArray(definition.key) ? accepted.filter(row => row.direction === definition.key[0] && row.category === definition.key[1]).reduce((sum, row) => sum + row.volume_ml, 0)
      : hourlyTotal(definition.key);
    const detail = total === null ? 'mL · partial documented amounts' : `Window total ${c.number(total)} mL`;
    return compact ? `<article class="tg-card"><h3>${c.esc(definition.label)}<small>${c.esc(detail)}</small></h3>${cells}</article>` : `<tr>${cells}${heading(c, definition.label, detail)}</tr>`;
  }).join('');
  const excluded = [...new Map(band.days.flatMap(day => day.excluded).filter(entry => compareTimes(entry.row.event_time, window.start) > 0 && compareTimes(entry.row.period_start, window.end) < 0).map(entry => [entry.row.row_id, entry])).values()];
  const longer = band.days.flatMap(day => day.hours.flatMap(hour => hour.unallocated)).filter(row => compareTimes(row.event_time, window.start) > 0);
  const notes = `<p>Partial documented volumes. Missing is not zero. Whole intervals only; no rate integration or medication volumes. Daily totals reset at 00:00 UTC and include earlier documented hours of that day.</p>${longer.length ? `<p>${longer.length} longer intervals enter daily totals without an hourly allocation.</p>` : ''}${excluded.map(entry => `<p>${c.link('fluid_io', entry.row, 'Excluded record')}: ${c.esc(entry.reason)}</p>`).join('')}`;
  const disclosure = inspector(c, nextId(), 'Accounting and excluded intervals', notes, 'Fluid accounting details');
  return rows + (compact ? disclosure : `<tr><td colspan="${columns.length + 1}">${disclosure}</td></tr>`);
}

export function renderTimelineGrid(c) {
  const page = gridPage(c.route.gridPage), width = gridWidth(c.route, c.chart), window = gridWindow(c.chart, c.route);
  const columns = timeColumns(window.start, window.end, width);
  const prescriptions = page.key === 'medicines' ? visibleRows(c.chart, 'prescriptions') : [];
  const prescriptionIds = new Set(prescriptions.map(row => row.row_id));
  const sourceChart = prescriptions.length ? {...c.chart, tables:{...c.chart.tables,
    medication_administrations:visibleRows(c.chart, 'medication_administrations').filter(row => !prescriptionIds.has(row.prescription_id))}} : c.chart;
  const bands = pageBands(sourceChart, page, window);
  const mar = prescriptions.length ? renderMedicationTimeline(c, {embedded:true,columns,window,width}) : '';
  const compact = c.route.view === 'list' || (c.route.view !== 'matrix' && c.compact);
  let serial = 0;
  const nextId = () => `tg-${page.key}-${++serial}`;
  let folded = page.key === 'medicines' ? ['medicines:vitals'] : [];
  try { const parsed = JSON.parse(c.route.group || JSON.stringify(folded)); if (Array.isArray(parsed)) folded = parsed; } catch { /* malformed route uses expanded bands */ }
  const tabs = `<div id="tg-page" class="tg-page-tabs" role="tablist" aria-label="Time grid page">${GRID_PAGES.map(item => `<button type="button" role="tab" id="tg-page-${item.key}" data-tg-page="${item.key}" aria-controls="tg-panel" aria-selected="${page.key === item.key}" tabindex="${page.key === item.key ? 0 : -1}">${item.label}</button>`).join('')}</div>`;
  const controls = `<div class="tg-toolbar"><label>Column<select id="tg-width" aria-label="Hours per column">${COLUMN_HOURS.map(hours => `<option value="${hours}" ${width === hours ? 'selected' : ''}>${hours} hour${hours === 1 ? '' : 's'} per column</option>`).join('')}</select></label>
    ${c.windowControl?.() || ''}<div role="group" aria-label="Time grid layout" class="tv-view-tabs">${[['auto', 'Auto'], ['matrix', 'Grid'], ['list', 'Records']].map(([key, label]) => `<button type="button" id="tg-view-${key}" data-tg-view="${key}" aria-pressed="${(c.route.view || 'auto') === key}">${label}</button>`).join('')}</div>
    <details class="tg-guide"><summary>Key</summary><div><p>↑ above the upper source limit · ↓ below the lower source limit · • multiple values or a rate start/change · ! conflicting candidates · ■ dose · ? unknown end.</p><p>Columns wider than one hour show the most recent value. One-hour columns show up to two values; beyond that they show the most recent value. A corner mark means more values are available, and turns red if a hidden value is outside its source reference range. Equal-time conflicts remain marked without choosing a winner. Text may shorten in a cell; every complete value and time remains available on hover or keyboard focus. Units are in row labels. Pause over a value to preview every exact value and time. Moving away closes the preview. Click to pin it while following source links; click again, click outside or press Escape to close. Opening another value replaces it. Keyboard focus also opens a value; Tab reaches its source links. Infusion rates are those in force immediately before the column end. Blank cells mean missing documentation. Unknown ends stop at the last known event and do not prove ongoing treatment.</p><p>${c.esc(stamp(c, window.start))} to ${c.esc(stamp(c, window.end))}</p></div></details>
    <button class="text-button reading-toggle" data-reading>${c.reading ? 'Exit reading' : 'Focus reading'}</button></div>`;
  const bandControls = [];
  const body = bands.map(band => {
    const closed = folded.includes(`${page.key}:${band.key}`);
    const toggle = `<button type="button" id="tg-fold-${band.key}" data-tg-fold="${page.key}:${band.key}" aria-expanded="${!closed}"><span aria-hidden="true">${closed ? '+' : '−'}</span> ${c.esc(band.label)}</button>`;
    if (!compact) bandControls.push(toggle);
    let content = '';
    if (!closed) {
      if (['observations', 'gases'].includes(band.kind)) content = (page.key === 'infection' && band.key === 'infection' ? graphs(c, columns, window, nextId, compact) : '') + observations(c, band, columns, window, nextId, compact);
      if (band.kind === 'medicines') content = medicines(c, band, columns, window, nextId, compact);
      if (band.kind === 'cultures') content = cultures(c, band, columns, window, nextId, compact);
      if (band.kind === 'fluids') content = fluids(c, band, columns, window, nextId, compact);
      if (band.kind === 'procedures') content = compact
        ? band.rows.map(bar => `<article class="tg-card"><h3>CRRT</h3><p>${c.esc(bar.start)} to ${c.esc(bar.end)}${bar.unknownEnd ? ' · End unknown' : ''}</p>${c.link('procedures', bar.row, 'Open procedure')}</article>`).join('')
        : `<tr><td colspan="${columns.length}" class="tg-track-cell">${intervalTrack(c, band.rows, columns, nextId, 'procedures')}</td>${heading(c, 'CRRT', 'Recorded procedure intervals')}</tr>`;
    }
    return compact ? `<section class="tg-band" data-grid-band="${band.key}"><h2>${toggle}</h2>${content}</section>` : `<tbody data-grid-band="${band.key}" aria-labelledby="tg-fold-${band.key}"><tr class="tg-band-heading"><th colspan="${columns.length + 1}" scope="rowgroup"><span class="tg-band-label">${c.esc(band.label)}</span></th></tr>${content}</tbody>`;
  }).join('');
  const columnPixels = page.key === 'medicines' ? 24 : 43;
  const visibleDates = page.key === 'medicines' ? medicationDateVisibility(columns) : null;
  const grid = `<div class="tg-viewport${mar ? ' tg-mar-context' : ''}" role="region" tabindex="0" aria-label="${c.esc(page.label)} time grid. Scroll for time columns and bands."><table class="tg-table" style="--tg-column-width:${columnPixels}px;width:calc(var(--tg-label-width, 15rem) + ${columns.length} * var(--tg-column-width))"><caption class="sr-only">${c.esc(page.label)} · ${width} hours per column · UTC</caption><colgroup>${columns.map(() => `<col style="width:${columnPixels}px">`).join('')}<col style="width:var(--tg-label-width, 15rem)"></colgroup><thead><tr>${columns.map((col,index) => {
    const newDay = index === 0 || col.start.slice(0,10) !== columns[index-1].start.slice(0,10);
    const day = `<strong class="tg-date">${(visibleDates ? visibleDates[index] : newDay) ? date(col.start) : '&nbsp;'}</strong>`;
    const header = page.key === 'medicines' ? `${day}<span class="sr-only">${clock(col.start)}</span>` : `${day}<strong>${clock(col.start)}</strong>`;
    return `<th scope="col" class="${newDay ? 'tg-new-day' : ''}" data-grid-column="${col.start}" title="${c.esc(col.start + ' to ' + col.end)}">${header}</th>`;
  }).join('')}<th scope="col" class="tg-pinned">${c.esc(page.label)}<small>${width} h · UTC</small></th></tr></thead>${body}</table></div>`;
  return `<section class="time-workspace tg-workspace" data-time-section="timegrid" aria-label="Organ time grid">${tabs}<div id="tg-panel" role="tabpanel" aria-labelledby="tg-page-${page.key}">${controls}${!compact && bandControls.length ? `<div class="tg-band-controls" role="group" aria-label="Fold chart bands">${bandControls.join('')}</div>` : ''}${bands.length ? (compact ? `<div class="tg-records">${body}</div>` : `${grid}`) : mar ? '' : c.empty('No documentation in this page and window')}${mar}</div></section>`;
}

export function bindTimelineGrid(root, c) {
  disposeInspectors();
  const grid = root.querySelector('.tg-workspace');
  if (!grid) return;
  const navigate = (change, id) => c.navigate(change, { preserveScroll: true, focus: id });
  const choosePage = key => {
    const page = gridPage(key);
    navigate({ gridPage: page.key, gridWidth: '', range: String(page.span), record: '', table: '' }, `tg-page-${key}`);
  };
  grid.querySelectorAll('[data-tg-page]').forEach(button => {
    button.addEventListener('click', () => choosePage(button.dataset.tgPage));
    button.addEventListener('keydown', event => {
      const keys = GRID_PAGES.map(page => page.key), index = keys.indexOf(button.dataset.tgPage);
      const next = { ArrowRight: (index + 1) % keys.length, ArrowLeft: (index + keys.length - 1) % keys.length, Home: 0, End: keys.length - 1 }[event.key];
      if (next !== undefined) { event.preventDefault(); choosePage(keys[next]); }
    });
  });
  grid.querySelector('#tg-width').addEventListener('change', event => navigate({ gridWidth: event.target.value, range: String(Math.min(504, Number(event.target.value) * (gridPage(c.route.gridPage).key === 'medicines' ? 42 : 24))) }, 'tg-width'));
  grid.querySelectorAll('[data-tg-view]').forEach(button => button.addEventListener('click', () => navigate({ view: button.dataset.tgView }, button.id)));
  grid.querySelectorAll('[data-tg-fold]').forEach(button => button.addEventListener('click', () => {
    let groups = gridPage(c.route.gridPage).key === 'medicines' ? ['medicines:vitals'] : [];
    try { const value = JSON.parse(c.route.group || JSON.stringify(groups)); if (Array.isArray(value)) groups = value; } catch { /* ignore malformed route */ }
    const key = button.dataset.tgFold;
    navigate({ group: JSON.stringify(groups.includes(key) ? groups.filter(value => value !== key) : [...groups, key]) }, button.id);
  }));
  bindMedicationTimeline(grid, c, {inspectors:false});
  bindInspectors(grid, root);
  grid.querySelectorAll('.tg-viewport,.rx-viewport').forEach(viewport => { viewport.scrollLeft = viewport.scrollWidth - viewport.clientWidth; });
}
