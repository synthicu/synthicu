import { isNumber, observationGroup, observationLabel, itemReferenceRange, observationCandidateMarkup, observationCountLabel, medicationWindowRows, medicationValue } from "./chart_helpers.js";
import { renderMedicationChart, bindMedicationChart } from './medication_view.js';
import { renderTimelineGrid, bindTimelineGrid } from './timeline_grid.js';
import { dictionaryLabel, displayCode, displayUnit, displayObservation, displayMedication, formatItemNumber,
  compareKeys, compareColumnKeys, categoryForItem, tableForRow, realDictionary } from "./dictionary.js";
import {
  bucketRowsByHour,
  bucketRowsByKey,
  selectWindowRows,
  documentedFluidBalance,
  compareTimes,
  availableSourceRows,
  distinctObservations,
  observationCandidates,
  hasAmbiguousObservations,
  windowCursorTime,
} from "./review_model.js";

const HOUR = 3_600_000;
const INVALID = new Set(["cancelled", "entered_in_error"]);
const GROUPS = [
  "Cardiovascular",
  "Respiratory",
  "Neurology",
  "Renal & body measurements",
  "Temperature & metabolism",
  "Other recorded observations",
];
const stamp = (value) => (value ? new Date(value).getTime() : NaN);
export const seriesToken = (key, unit) =>
  JSON.stringify([key ?? "", unit ?? null]);

export function selectedSeries(value, available = null) {
  try {
    const parsed = JSON.parse(value || "[]");
    if (!Array.isArray(parsed)) return [];
    const result = [];
    for (const pair of parsed) {
      if (
        !Array.isArray(pair) ||
        pair.length !== 2 ||
        typeof pair[0] !== "string" || (pair[1] !== null && typeof pair[1] !== "string")
      )
        continue;
      const token = seriesToken(...pair);
      if (
        (!available || available.has(token)) &&
        !result.some((x) => seriesToken(...x) === token)
      )
        result.push(pair);
      if (result.length === 4) break;
    }
    return result;
  } catch {
    return [];
  }
}

export function hourColumns(start, end) {
  const a = stamp(start),
    b = stamp(end),
    result = [];
  if (!Number.isFinite(a) || !Number.isFinite(b) || b < a || b - a > 73 * HOUR)
    return result;
  for (let value = Math.floor(a / HOUR) * HOUR; value <= b; value += HOUR) {
    result.push({
      key: String(value),
      start: value,
      end: value + HOUR,
      time: new Date(value).toISOString(),
    });
  }
  return result;
}

export function groupSeries(rows, dictionary = null) {
  const result = new Map();
  for (const row of rows) {
    const token = seriesToken(row.item_key, row.unit);
    if (!result.has(token))
      result.set(token, {
        token,
        key: row.item_key || "Unspecified observation",
        unit: row.unit ?? null,
        rows: [],
      });
    result.get(token).rows.push(row);
  }
  for (const value of result.values())
    value.rows.sort(
      (a, b) =>
        stamp(a.event_time) - stamp(b.event_time) ||
        stamp(a.available_time) - stamp(b.available_time),
    );
  return [...result.values()].sort(
    (a, b) => compareKeys(dictionary,"items",a.key,b.key) || String(a.unit).localeCompare(String(b.unit)),
  );
}

export function laboratoryColumnKey(row, joins = {}) {
  const linked=joins[row.row_id];
  return JSON.stringify([row.event_time,row.specimen_id || "",linked?.panel_key || "",linked?.order_row_id || (row.specimen_id ? "" : row.row_id)]);
}
export function laboratoryColumns(rows, joins = {}) {
  const result = new Map();
  for (const row of rows) {
    const key = laboratoryColumnKey(row,joins);
    if (!result.has(key))
      result.set(key, {
        key,
        time: row.event_time,
        specimen: row.specimen_id || "",
        panel: joins[row.row_id]?.panel_key || "",
        order: joins[row.row_id]?.order_row_id || "",
        rows: [],
      });
    result.get(key).rows.push(row);
  }
  return [...result.values()].sort(
    (a, b) =>
      stamp(a.time) - stamp(b.time) || a.specimen.localeCompare(b.specimen),
  );
}

export function medicationGroups(rows, dictionary = null) {
  const result = new Map();
  for (const row of rows) {
    const key = JSON.stringify([row.drug_key ?? null, row.route ?? null]);
    if (!result.has(key))
      result.set(key, {
        key,
        drug: row.drug_key ?? "Unspecified medicine",
        route: row.route ?? "Route not documented",
        rows: [],
      });
    result.get(key).rows.push(row);
  }
  return [...result.values()].sort(
    (a, b) => compareKeys(dictionary,"drugs",a.drug,b.drug) || compareKeys(dictionary,"routes",a.route,b.route),
  );
}

function stringList(value) {
  try {
    const parsed = JSON.parse(value || "[]");
    return Array.isArray(parsed)
      ? parsed.filter((x) => typeof x === "string")
      : [];
  } catch {
    return [];
  }
}
const none =
  '<span class="tv-missing" aria-label="No available documentation">—</span>';
const minute = (c, value) => c.fmt(value, true);
const displayLabel = (c,key) => displayCode(c.chart.dictionary,c.route.section === "labs" ? "lab_results" : "chart_events","item_key",key,{item_key:key},observationLabel);
const code = (c,table,field,value,row={}) => displayCode(c.chart.dictionary,table,field,value,row,
  ["order_key","drug_key"].includes(field) ? observationLabel : c.human);
const itemNumber = (c,row,value) => formatItemNumber(c.chart.dictionary,row,value,c.number);
const valueOf = (c,row) => displayObservation(c.chart.dictionary,row,{number:c.number});
const seriesUnit = (c,s) => {
  const unit=displayUnit(c.chart.dictionary,s.rows[0] || {unit:s.unit});
  return unit === null ? (s.rows.some(r=>isNumber(r.value_num)) ? "Unit not documented" : "Text observation") : unit;
};
function groupedSeries(c,series,table) {
  const groups=new Map();
  for(const s of series) {
    const legacy=table==='chart_events' ? observationGroup(s.key,c.chart.dictionary?.items?.[s.key]) : '';
    const group=categoryForItem(c.chart.dictionary,s.rows[0],legacy,table);
    if(!groups.has(group.key))groups.set(group.key,{...group,values:[]});
    groups.get(group.key).values.push(s);
  }
  return [...groups.values()].sort((a,b)=>realDictionary(c.chart.dictionary)
    ? compareKeys(c.chart.dictionary,'item_categories',a.key,b.key)
    : GROUPS.indexOf(a.key)-GROUPS.indexOf(b.key));
}
const day = (value) =>
  value ? `${new Date(value).toISOString().slice(8,10)}/${new Date(value).toISOString().slice(5,7)}` : "";
function controlId(prefix, value) {
  let hash = 2166136261;
  for (const char of String(value))
    hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  return `tv-${prefix}-${(hash >>> 0).toString(36)}`;
}
function sourceHref(c, table, row) {
  // Reuse the root's already HTML-escaped route attribute. No URL or relationship
  // is reconstructed from clinical fields in this projection.
  return (
    c.link(table, row, "Source record").match(/\bhref="([^"]*)"/)?.[1] || "#"
  );
}
function pointLink(c, table, row, x, y) {
  const label = `${displayLabel(c,row.item_key)}: ${valueOf(c,row)}, event ${c.fmt(row.event_time)} UTC, available ${c.fmt(row.available_time)} UTC. Open source record.`;
  return `<a class="tv-point-link" data-route data-record="${c.esc(row.row_id)}" href="${sourceHref(c, table, row)}" aria-label="${c.esc(label)}"><circle cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="4" class="tv-point-hit"/><circle cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="4" class="tv-trend-point"/><title>${c.esc(label)}</title></a>`;
}
function description(c, text) {
  return `<p class="compact-notice tv-notice">${c.esc(text)}</p>`;
}
function disclosure(c, title, content) {
  return `<details class="tv-disclosure"><summary>${c.esc(title)}</summary>${content}</details>`;
}
function viewEnd(c) {
  return c.windowEnd ? c.windowEnd() : c.chart.cutoff;
}
function windowRows(c, rows) {
  return selectWindowRows(rows, { start: c.windowStart(), end: viewEnd(c) });
}
function windowLabel(c) {
  return `${c.fmt(c.windowStart())} – ${c.fmt(viewEnd(c))} UTC`;
}

function alternateViews(c, grid, records) {
  const compact =
    c.compact ??
    (typeof matchMedia === "function" &&
      matchMedia("(max-width:700px)").matches);
  return c.route.view === "list" || (c.route.view !== "matrix" && compact)
    ? records
    : grid;
}

function orderedColumns(c, columns) {
  return c.route.sort === "oldest" ? columns : [...columns].reverse();
}

function toolbar(c, section, extra = "") {
  const selected = ["matrix", "list"].includes(c.route.view)
    ? c.route.view
    : "auto";
  return `<div class="workspace-toolbar tv-toolbar"><div class="tv-primary-tools">${c.rangeControl()}<div class="view-tabs tv-view-tabs" role="group" aria-label="Chart layout">${[
    ["auto", "Auto"],
    ["matrix", "Time grid"],
    ["list", section === "labs" ? "Specimens" : "Records"],
  ]
    .map(
      ([key, label]) =>
        `<button type="button" id="tv-view-${section}-${key}" data-tv-view="${key}" aria-pressed="${selected === key}" class="${selected === key ? "selected" : ""}">${label}</button>`,
    )
    .join(
      "",
    )}</div><label class="tv-order-control">Columns<select id="tv-column-order" data-tv-sort aria-label="Columns, time column order"><option value="newest" ${c.route.sort !== "oldest" ? "selected" : ""}>Newest first</option><option value="oldest" ${c.route.sort === "oldest" ? "selected" : ""}>Oldest first</option></select></label>${extra}</div><span class="tv-window">${c.esc(windowLabel(c))}</span></div>`;
}
function wrap(c, section, content) {
  const view = ["matrix", "list"].includes(c.route.view)
    ? c.route.view
    : "auto";
  return `<section class="time-workspace tv-${section}" data-time-section="${section}" data-time-view="${view}" aria-label="${c.esc(c.human(section))} time review">${content}</section>`;
}
function panelHeading(title, meta = "") {
  return `<div class="tv-panel-heading"><h2>${title}</h2>${meta ? `<span>${meta}</span>` : ""}</div>`;
}
function matrix(c, headers, body, caption, labelWidth = "normal") {
  const count = (headers.match(/<th\b/g) || []).length - 1;
  const labelPixels = labelWidth === "wide" ? 230 : 208;
  return `<div class="tv-matrix-viewport tv-label-${labelWidth}" role="region" tabindex="0" aria-label="${c.esc(caption)}. Scroll horizontally for time columns."><table class="matrix tv-matrix" style="width:${labelPixels + count * 98}px"><colgroup><col style="width:${labelPixels}px">${Array.from({length:count}, () => '<col style="width:98px">').join('')}</colgroup><caption class="sr-only">${c.esc(caption)}</caption><thead><tr>${headers}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function hourHeader(c, column) {
  return `<th scope="col"><strong>${c.esc(minute(c, column.time))}</strong><span>${day(column.time)}</span></th>`;
}
function recordStatus(c, row) {
  return row.status && row.status !== "final"
    ? `<span class="tv-record-status ${INVALID.has(row.status) ? "tv-invalid" : ""}">${c.esc(code(c,tableForRow(row),"status",row.status,row))}</span>`
    : "";
}
function sourceTail(c, row) {
  return `<span class="tv-record-source">Available ${c.esc(c.fmt(row.available_time))} UTC</span>`;
}
function allRecords(c, table, label) {
  const records = availableSourceRows(c.chart,table),
    pageSize = 100;
  const pages = Math.max(1, Math.ceil(records.length / pageSize));
  const requested = Math.floor(Number(c.route.page));
  const page = Number.isFinite(requested)
    ? Math.min(pages, Math.max(1, requested))
    : 1;
  const start = (page - 1) * pageSize;
  const navigation =
    pages > 1
      ? `<div class="tv-record-pagination"><button id="tv-source-prev" type="button" data-tv-page="${page - 1}" ${page === 1 ? "disabled" : ""}>Previous records</button><span>Source records ${start + 1}–${Math.min(start + pageSize, records.length)} of ${records.length}</span><button id="tv-source-next" type="button" data-tv-page="${page + 1}" ${page === pages ? "disabled" : ""}>Next records</button></div>`
      : "";
  return `<details id="tv-all-records" class="tv-disclosure tv-all-records" ${c.route.page ? "open" : ""}><summary>${c.esc(`All cutoff-visible ${label} (${records.length})`)}</summary>${navigation}${c.genericTable(table, records.slice(start, start + pageSize))}</details>`;
}

function comparePicker(c, series, selected) {
  const tokens = new Set(selected.map((pair) => seriesToken(...pair)));
  const numeric = series.filter((s) =>
    s.rows.some((r) => isNumber(r.value_num) && !INVALID.has(r.status)),
  );
  if (!numeric.length) return "";
  return `<details class="tv-compare-picker"><summary id="tv-compare-toggle">Compare <span>${tokens.size}/4</span></summary><fieldset><legend>Select up to four series. Units remain separate.</legend>${numeric.map((s) => `<label><input type="checkbox" id="${controlId("pick", s.token)}" data-tv-series="${c.esc(s.token)}" ${tokens.has(s.token) ? "checked" : ""} ${tokens.size >= 4 && !tokens.has(s.token) ? "disabled" : ""}><span>${c.esc(displayLabel(c,s.key))}<small>${c.esc(seriesUnit(c,s))}</small></span></label>`).join("")}${tokens.size ? '<button id="tv-clear-comparison" type="button" data-tv-clear-series>Clear comparison</button>' : ""}<button id="tv-close-comparison" type="button" data-tv-close-picker>Done</button></fieldset></details>`;
}
function compareCheckbox(c, s, selected, scope = "grid") {
  if (!s.rows.some((r) => isNumber(r.value_num) && !INVALID.has(r.status)))
    return "";
  const chosen = selected.some((pair) => seriesToken(...pair) === s.token);
  return `<label class="tv-check-target"><input id="${controlId(scope, s.token)}" type="checkbox" class="tv-row-check" data-tv-series="${c.esc(s.token)}" aria-label="Compare ${c.esc(displayLabel(c,s.key))}, ${c.esc(seriesUnit(c,s) || "No unit")}" ${chosen ? "checked" : ""} ${selected.length >= 4 && !chosen ? "disabled" : ""}></label>`;
}
function ambiguityNote(c, rows) {
  return hasAmbiguousObservations(rows)
    ? '<small class="candidate-notice">Ambiguous same-event observations · inspect source records</small>' : "";
}
function seriesHeading(c, s, selected) {
  return `<th scope="row" class="tv-pinned"><div class="tv-label-with-check">${compareCheckbox(c, s, selected)}<span><strong>${c.esc(displayLabel(c,s.key))}</strong><small>${c.esc(seriesUnit(c,s))}</small>${ambiguityNote(c,s.rows)}</span></div></th>`;
}
function resultCell(c, row, table, options = {}) {
  const { showTime = true, showRange = false } = options;
  return `<div class="tv-cell-entry ${INVALID.has(row.status) ? "tv-invalid-entry" : ""}">${c.link(table, row, valueOf(c,row))}${row.abnormal_flag != null ? `<span class="${row.abnormal_flag === "" ? "tv-record-status" : "tv-source-flag"}" title="Source-provided flag">${c.esc(code(c,"lab_results","abnormal_flag",row.abnormal_flag,row))}</span>` : ""}${showTime ? `<small>${c.esc(minute(c, row.event_time))}</small>` : ""}${showRange && (isNumber(row.ref_low) || isNumber(row.ref_high)) ? `<small>Ref ${c.esc(itemReferenceRange(c.chart.dictionary,row,c.number))}</small>` : ""}${row.comment ? '<span class="tv-comment-dot" aria-label="Source comment available in record details" title="Source comment available">●</span>' : ""}${recordStatus(c, row)}</div>`;
}

function comparison(c, series, selection, table) {
  if (!selection.length) return "";
  const chosen = selection
    .map((pair) => series.find((s) => s.token === seriesToken(...pair)))
    .filter(Boolean);
  const start = c.stamp(c.windowStart()),
    end = c.stamp(viewEnd(c)),
    width = 640;
  const plots = chosen
    .map((s, index) => {
      const stored = s.rows.filter((r) => isNumber(r.value_num) && !INVALID.has(r.status));
      const points = distinctObservations(stored).map(group => group.row);
      if (!points.length) return "";
      const low = Math.min(...points.map((r) => r.value_num)),
        high = Math.max(...points.map((r) => r.value_num));
      const padding =
        high === low ? Math.max(Math.abs(high) * 0.04, 1) : (high - low) * 0.12;
      const yMin = low - padding,
        yMax = high + padding;
      const x = (t) =>
        56 + ((c.stamp(t) - start) / Math.max(end - start, 1)) * 564;
      const y = (n) => 112 - ((n - yMin) / Math.max(yMax - yMin, 1)) * 84;
      const id = `tv-comparison-${index}`;
      return `<figure class="tv-small-trend"><figcaption id="${id}"><strong>${c.esc(displayLabel(c,s.key))}</strong><span>${c.esc(seriesUnit(c,s))} · ${c.esc(itemNumber(c,points[0],low))}–${c.esc(itemNumber(c,points[0],high))}</span></figcaption><svg viewBox="0 0 ${width} 150" role="group" aria-labelledby="${id}" aria-describedby="tv-trend-explanation"><path d="M56 20V116H620" class="tv-axis"/>${[0, 0.25, 0.5, 0.75, 1].map((f) => `<line x1="${56 + 564 * f}" x2="${56 + 564 * f}" y1="20" y2="116" class="tv-grid-line"/>`).join("")}<text x="48" y="${(y(high) + 4).toFixed(2)}" text-anchor="end">${c.esc(itemNumber(c,points[0],high))}</text>${high !== low ? `<text x="48" y="${(y(low) + 4).toFixed(2)}" text-anchor="end">${c.esc(itemNumber(c,points[0],low))}</text>` : ""}<line x1="620" x2="620" y1="20" y2="116" class="tv-cursor-line"/>${points.map((r) => pointLink(c, table, r, x(r.event_time), y(r.value_num))).join("")}<text x="56" y="140">${c.esc(minute(c, c.windowStart()))}</text><text x="338" y="140" text-anchor="middle">${c.esc(minute(c, new Date(start + (end - start) / 2).toISOString()))}</text><text x="620" y="140" text-anchor="end">${c.esc(minute(c, viewEnd(c)))} UTC</text></svg><div class="tv-cursor-value" data-tv-nearest="${c.esc(s.token)}"><strong>Nearest recorded observations and same-event candidates</strong><div data-tv-inspect-description aria-live="polite">${observationCandidateMarkup(c,table,observationCandidates(stored,{time:viewEnd(c)}))}</div><small>No value is estimated at the cursor.</small></div><p class="tv-sample-count">${observationCountLabel(points.length,stored.length)}</p>${disclosure(
        c,
        `Stored values (${stored.length})`,
        c.table(
          ["Event (UTC)", "Value / unit", "Available (UTC)", "Source"],
          stored.map(
            (r) =>
              `<tr><td>${c.esc(c.fmt(r.event_time))}</td><td>${c.esc(valueOf(c,r))}</td><td>${c.esc(c.fmt(r.available_time))}</td><td>${c.link(table, r, "Open record")}</td></tr>`,
          ),
          `${displayLabel(c,s.key)} exact trend values`,
        ),
      )}</figure>`;
    })
    .join("");
  return `<section class="tv-comparison" aria-label="Selected trends with a shared time axis">${panelHeading("Selected trends", `${chosen.length} series · separate units`)}<div class="tv-shared-cursor"><label for="tv-time-cursor">Inspect time <output id="tv-cursor-output">${c.esc(c.fmt(viewEnd(c)))} UTC</output></label><input id="tv-time-cursor" type="range" min="0" max="${Math.max(1, Math.ceil((end - start) / 60000))}" step="1" value="${Math.max(1, Math.ceil((end - start) / 60000))}" aria-describedby="tv-trend-explanation"></div><p id="tv-trend-explanation" class="tv-help">Recorded samples only; gaps are not connected. All graphs use the same time axis and independent labelled value scales.</p><div class="tv-trend-grid">${plots}</div></section>`;
}

function vitals(c) {
  const rows = windowRows(c, c.filtered(c.active("chart_events")));
  const series = groupSeries(rows,c.chart.dictionary);
  const selected = selectedSeries(
    c.route.selected,
    new Set(
      series
        .filter((s) =>
          s.rows.some((r) => isNumber(r.value_num) && !INVALID.has(r.status)),
        )
        .map((s) => s.token),
    ),
  );
  const columns = orderedColumns(c, hourColumns(c.windowStart(), viewEnd(c)));
  const hourly = new Map(
    series.map((s) => [s.token, bucketRowsByHour(s.rows, columns)]),
  );
  const collapsed = new Set(stringList(c.route.group));
  const grouped = groupedSeries(c,series,"chart_events");
  const headers = `<th scope="col" class="tv-pinned">Observation <small>Recorded unit</small></th>${columns.map((col) => hourHeader(c, col)).join("")}`;
  const body = grouped
    .map(
      ({key:name,label,values}) =>
        `<tr class="tv-system-row"><th colspan="${columns.length + 1}" scope="rowgroup"><button type="button" id="${controlId("group-grid", name)}" data-tv-group="${c.esc(name)}" aria-expanded="${!collapsed.has(name)}"><span aria-hidden="true">${collapsed.has(name) ? "▸" : "▾"}</span> ${c.esc(label)} <small>${values.length}</small></button></th></tr>${collapsed.has(name) ? "" : values.map((s) => `<tr>${seriesHeading(c, s, selected)}${columns.map((col) => `<td>${(hourly.get(s.token).get(col.key) || []).map((r) => resultCell(c, r, "chart_events")).join("") || none}</td>`).join("")}</tr>`).join("")}`,
    )
    .join("");
  const mobile = grouped
    .map(
      ({key:name,label,values}) =>
        `<section class="tv-record-group"><h3><button type="button" id="${controlId("group-record", name)}" data-tv-group="${c.esc(name)}" aria-expanded="${!collapsed.has(name)}">${collapsed.has(name) ? "▸" : "▾"} ${c.esc(label)} <span>${values.length}</span></button></h3>${
          collapsed.has(name)
            ? ""
            : values
                .map(
                  (s) =>
                    `<article class="tv-series-record"><div class="tv-record-title"><div class="tv-selection-label">${compareCheckbox(c, s, selected, "record")}<strong>${c.esc(displayLabel(c,s.key))}</strong></div><span>${c.esc(seriesUnit(c,s))}</span></div>${ambiguityNote(c,s.rows)}<div class="tv-time-chips">${[
                      ...s.rows,
                    ]
                      .reverse()
                      .map(
                        (r) =>
                          `<div><time>${c.esc(minute(c, r.event_time))}<small>${day(r.event_time)}</small></time>${c.link("chart_events", r, valueOf(c,r))}${recordStatus(c, r)}</div>`,
                      )
                      .join("")}</div></article>`,
                )
                .join("")
        }</section>`,
    )
    .join("");
  return wrap(
    c,
    "vitals",
    toolbar(c, "vitals", comparePicker(c, series, selected)) +
      description(
        c,
        "Recorded observations · Blank cells mean no documentation",
      ) +
      (rows.length
        ? alternateViews(
            c,
            `<section class="tv-panel tv-grid-view">${panelHeading(realDictionary(c.chart.dictionary) ? "Observations by source category" : "Systems flowsheet", `${rows.length} records · UTC`)}${matrix(c, headers, body, "Hourly observations grouped by recorded display category")}</section>`,
            `<div class="tv-list-view">${mobile}</div>`,
          )
        : c.empty("No observations in this window")) +
      comparison(c, series, selected, "chart_events") +
      allRecords(c, "chart_events", "observation records") +
      disclosure(
        c,
        "Reading the flowsheet",
        "<p>Groups use dictionary categories when available; legacy labels retain their established display grouping. Each link opens the complete source record, including event and availability times. Repeated measurements remain separate. Comparison graphs never join across undocumented periods.</p>",
      ),
  );
}

function labs(c) {
  const rows = windowRows(c, c.filtered(c.data("lab_results")));
  const series = groupSeries(rows,c.chart.dictionary),
    joins = c.chart.joins?.labs || {},
    columns = orderedColumns(c, laboratoryColumns(rows,joins));
  const selected = selectedSeries(
    c.route.selected,
    new Set(
      series
        .filter((s) =>
          s.rows.some((r) => isNumber(r.value_num) && !INVALID.has(r.status)),
        )
        .map((s) => s.token),
    ),
  );
  const cells = new Map(
    series.map((s) => [
      s.token,
      bucketRowsByKey(s.rows, (r) =>
        laboratoryColumnKey(r,joins),
      ),
    ]),
  );
  const headers = `<th scope="col" class="tv-pinned">Analyte / unit</th>${columns.map((col) => `<th scope="col"><strong>${day(col.time)}</strong><span>${c.esc(minute(c, col.time))}</span>${col.panel ? `<span class="tv-panel-label">${c.esc(code(c,"orders","order_key",col.panel))}</span>` : ""}<small class="tv-specimen-label" title="${c.esc(col.specimen || "Specimen identifier not supplied")}">${c.esc(col.specimen || "Unlinked specimen")}</small></th>`).join("")}`;
  const body = groupedSeries(c,series,"lab_results").map(group =>
    (group.label ? `<tr class="tv-system-row"><th scope="rowgroup" colspan="${columns.length+1}">${c.esc(group.label)}</th></tr>` : "") +
    group.values.map(s=>`<tr>${seriesHeading(c, s, selected)}${columns.map((col) => `<td>${(cells.get(s.token).get(col.key) || []).map((r) => resultCell(c, r, "lab_results", { showTime: false, showRange: true })).join("") || none}</td>`).join("")}</tr>`).join("")
  ).join("");
  const specimenList = [...columns]
    .sort(
      (a, b) =>
        c.stamp(b.time) - c.stamp(a.time) ||
        a.specimen.localeCompare(b.specimen),
    )
    .map(
      (col) =>
        `<section class="tv-specimen-record"><div class="tv-record-group-heading"><h3>${c.esc(col.panel ? code(c,"orders","order_key",col.panel) : "Collection")}</h3><span>${c.esc(col.specimen || "Specimen not linked")}</span><time>${c.esc(c.fmt(col.time))} UTC</time></div>${col.rows.slice().sort((a,b)=>compareKeys(c.chart.dictionary,"items",a.item_key,b.item_key)).map((r) => `<article class="tv-lab-record"><div><strong>${c.link("lab_results", r)}</strong>${realDictionary(c.chart.dictionary) ? `<small>${c.esc(categoryForItem(c.chart.dictionary,r,"","lab_results").label)}</small>` : ""}<span>${recordStatus(c, r)}${sourceTail(c, r)}</span></div><div class="tv-lab-value">${c.esc(valueOf(c,r))}${r.abnormal_flag ? `<b class="tv-source-flag">${c.esc(code(c,"lab_results","abnormal_flag",r.abnormal_flag,r))}</b>` : ""}<small>${isNumber(r.ref_low) || isNumber(r.ref_high) ? `Ref ${c.esc(itemReferenceRange(c.chart.dictionary,r,c.number))}` : "Reference not supplied"}</small></div>${r.comment ? `<p class="tv-lab-comment">${c.esc(r.comment)}</p>` : ""}</article>`).join("")}</section>`,
    )
    .join("");
  return wrap(
    c,
    "labs",
    toolbar(c, "labs", comparePicker(c, series, selected)) +
      description(c, "Collection, specimen and validated panel context · Source ranges and flags") +
      (rows.length
        ? alternateViews(
            c,
            `<section class="tv-panel tv-grid-view">${panelHeading("Laboratory history", `${series.length} series · ${columns.length} source columns`)}${matrix(c, headers, body, "Laboratory values by analyte, event time and specimen")}</section>`,
            `<div class="tv-list-view">${specimenList}</div>`,
          )
        : c.empty("No laboratory results in this window")) +
      comparison(c, series, selected, "lab_results") +
      c.searchControls("Search tests, specimens or recorded text") +
      allRecords(c, "lab_results", "laboratory records") +
      disclosure(
        c,
        "Reading laboratory results",
        "<p>Panel names appear only from a unique server-validated order relationship. Distinct specimens and order panels stay separate even at the same time. Unlinked records are not merged by timestamp alone. Select a result for full source comments, reference limits and availability. Analytes with different units are separate rows and separate comparisons; no conversion or critical threshold is inferred.</p>",
      ),
  );
}

function medicationCell(c, row) {
  const rate=isNumber(row.rate), carry=stamp(row.start_time || row.event_time)<stamp(c.windowStart());
  return `<div class="tv-cell-entry tv-med-entry ${INVALID.has(row.status) ? "tv-invalid-entry" : ""}">${c.link("medication_administrations",row,displayMedication(c.chart.dictionary,row,c.number))}<span>${rate ? "Recorded rate" : "Recorded dose"}${carry ? " · Carry-in interval" : ""}</span>${rate&&isNumber(row.dose)?`<span>Dose ${c.esc(c.number(row.dose))} ${c.esc(displayUnit(c.chart.dictionary,row,"dose_unit") ?? "Unit not supplied")}</span>`:""}<small>Start ${c.esc(minute(c,row.start_time || row.event_time))}${row.end_time ? ` · End ${c.esc(minute(c,row.end_time))}` : " · End not known at cutoff"}</small>${recordStatus(c,row)}</div>`;
}
export function medicationHourBuckets(rows, columns, start, end) {
  return new Map(columns.map(column=>[column.key,medicationWindowRows(rows,new Date(Math.max(column.start,stamp(start))).toISOString(),new Date(Math.min(column.end-1,stamp(end))).toISOString())]));
}

function medicines(c) {
  const rows = medicationWindowRows(c.filtered(c.data("medication_administrations")),c.windowStart(),viewEnd(c)),
    groups = medicationGroups(rows,c.chart.dictionary);
  const columns = orderedColumns(c, hourColumns(c.windowStart(), viewEnd(c)));
  const hourly = new Map(
    groups.map((g) => [g.key, medicationHourBuckets(g.rows, columns,c.windowStart(),viewEnd(c))]),
  );
  const headers = `<th scope="col" class="tv-pinned">Medicine / route</th>${columns.map((col) => hourHeader(c, col)).join("")}`;
  const body = groups
    .map(
      (g) =>
        `<tr><th scope="row" class="tv-pinned"><strong>${c.esc(code(c,"medication_administrations","drug_key",g.drug))}</strong><small>${c.esc(code(c,"medication_administrations","route",g.route))} · ${g.rows.length} record${g.rows.length === 1 ? "" : "s"}</small></th>${columns.map((col) => `<td>${(hourly.get(g.key).get(col.key) || []).map((r) => medicationCell(c, r)).join("") || none}</td>`).join("")}</tr>`,
    )
    .join("");
  const list = [...rows]
    .sort((a, b) => c.stamp(b.event_time) - c.stamp(a.event_time))
    .map(
      (r) =>
        `<article class="tv-med-record"><div class="tv-record-title"><strong>${c.link("medication_administrations", r)}</strong><time>${c.esc(minute(c, r.event_time))}<small>${day(r.event_time)}</small></time></div><div class="tv-med-facts"><span>${c.esc(code(c,"medication_administrations","route",r.route,r) ?? "Route not recorded")}</span><strong>${c.esc(displayMedication(c.chart.dictionary,r,c.number))}</strong>${isNumber(r.rate) ? `<span>Recorded rate${isNumber(r.dose) ? ` · Dose ${c.esc(c.number(r.dose))} ${c.esc(displayUnit(c.chart.dictionary,r,"dose_unit") ?? "Unit not supplied")}` : " · Dose not recorded"}</span>` : ""}</div><div class="tv-record-meta"><span>Start ${c.esc(c.fmt(r.start_time))}</span><span>End ${r.end_time ? c.esc(c.fmt(r.end_time)) : "not known at cutoff"}${stamp(r.start_time || r.event_time)<stamp(c.windowStart()) ? " · Carry-in interval" : ""}</span>${recordStatus(c, r)}${sourceTail(c, r)}</div></article>`,
    )
    .join("");
  return wrap(
    c,
    "medicines",
    toolbar(c, "medicines") +
      description(
        c,
        "Recorded administration intervals overlapping the window · Carry-in shown · Unknown ends do not prove ongoing treatment",
      ) +
      (rows.length
        ? alternateViews(
            c,
            `<section class="tv-panel tv-grid-view">${panelHeading("Administration timeline", `${groups.length} medicine / route rows`)}${matrix(c, headers, body, "Medication source intervals by medicine, route and overlapping clock hour", "wide")}</section>`,
            `<div class="tv-list-view tv-med-records">${list}</div>`,
          )
        : c.empty("No administration records in this window")) +
      c.searchControls("Search medicines, routes or source status") +
      allRecords(c, "medication_administrations", "administration records") +
      disclosure(
        c,
        "Prescription and administration limitations",
        "<p>Source prescriptions and explicit giving links are shown in the Medication chart. A due time shows once it has passed; missed doses are shown in the Medication chart from their charted omission records. Source record status is not an explicit given, withheld or not-documented state. Repeated rates remain individual records; no rate change is inferred. An unavailable end time does not independently prove that treatment is ongoing. Future infusion totals remain masked. These records never add volume to fluid accounting.</p>",
      ),
  );
}

function volume(c, value) {
  return value === null ? none : c.esc(c.number(value));
}
function cumulativeVisible(c, result, hour) {
  return result.records.some((r) => {
    const order = compareTimes(r.event_time, hour.end);
    return order === -1 || order === 0;
  });
}
function fluidContributors(c, result) {
  return c.table(
    ["Category / direction", "Recorded interval (UTC)", "Volume", "Source"],
    result.records.map(
      (r) =>
        `<tr><th scope="row">${c.esc(code(c,"fluid_io","category",r.category,r))}<small>${r.direction === "in" ? "Intake" : "Output"}</small></th><td>${c.esc(c.fmt(r.period_start))} – ${c.esc(c.fmt(r.event_time))}</td><td>${c.esc(c.number(r.volume_ml))} mL</td><td>${c.link("fluid_io", r, "Open record")}</td></tr>`,
    ),
    "Accepted fluid source volumes",
  );
}
function cumulativePlot(c, result) {
  const hours = result.hours.filter((h) => cumulativeVisible(c, result, h));
  if (!hours.length) return "";
  const min = Math.min(0, ...hours.map((h) => h.cumulative)),
    max = Math.max(0, ...hours.map((h) => h.cumulative));
  const start = c.stamp(c.windowStart()),
    end = c.stamp(viewEnd(c));
  const x = (t) => 60 + ((c.stamp(t) - start) / Math.max(end - start, 1)) * 650;
  const padding = Math.max(max - min, 1) * 0.1;
  const y = (value) =>
    134 - ((value - (min - padding)) / (max - min + 2 * padding)) * 108;
  return `<figure class="tv-fluid-trend"><figcaption><strong>Cumulative documented amount</strong><span>Intake minus output · mL · partial records</span></figcaption><svg viewBox="0 0 730 176" role="img" aria-label="Cumulative accepted fluid amounts at hourly boundaries; exact values are in the table below"><path d="M60 20V140H710" class="tv-axis"/><line x1="60" x2="710" y1="${y(0)}" y2="${y(0)}" class="tv-grid-line"/><text x="52" y="${(y(max) + 4).toFixed(2)}" text-anchor="end">${c.esc(c.number(max))}</text>${max !== min ? `<text x="52" y="${(y(min) + 4).toFixed(2)}" text-anchor="end">${c.esc(c.number(min))}</text>` : ""}${hours.map((h) => `<circle cx="${x(h.end).toFixed(2)}" cy="${y(h.cumulative).toFixed(2)}" r="4" class="tv-trend-point"><title>${c.esc(c.fmt(h.end))}: ${c.esc(c.number(h.cumulative))} mL, partial documented amount</title></circle>`).join("")}<text x="60" y="166">${c.esc(minute(c, c.windowStart()))}</text><text x="710" y="166" text-anchor="end">${c.esc(minute(c, viewEnd(c)))} UTC</text></svg><p class="tv-help">Points show accepted documented amounts, not a continuous or complete physiological balance. No missing volumes are estimated.</p></figure>`;
}
function fluids(c) {
  const result = documentedFluidBalance(c.data("fluid_io"), {
      start: c.windowStart(),
      end: viewEnd(c),
    }),
    categories = new Map();
  for (const row of result.records) {
    const key = JSON.stringify([row.direction, row.category]);
    if (!categories.has(key))
      categories.set(key, {
        key,
        direction: row.direction,
        category: row.category,
        rows: [],
      });
    categories.get(key).rows.push(row);
  }
  const columns = orderedColumns(c, result.hours);
  const headers = `<th scope="col" class="tv-pinned">Category / mL</th>${columns.map((h) => `<th scope="col"><strong>${c.esc(minute(c, h.start))}</strong><span>to ${c.esc(minute(c, h.end))}</span><small>${day(h.start)}</small></th>`).join("")}<th scope="col">Window total</th>`;
  let body = "";
  for (const direction of ["in", "out"]) {
    const groups = [...categories.values()]
      .filter((g) => g.direction === direction)
      .sort((a,b)=>compareKeys(c.chart.dictionary,"fluid_categories",a.category,b.category));
    body += `<tr class="tv-system-row"><th scope="rowgroup" colspan="${result.hours.length + 2}">${direction === "in" ? "Intake" : "Output"}</th></tr>`;
    if (!groups.length)
      body += `<tr><th scope="row" class="tv-pinned">No accepted ${direction === "in" ? "intake" : "output"} records</th>${columns.map(() => `<td>${none}</td>`).join("")}<td>${none}</td></tr>`;
    for (const g of groups) {
      body += `<tr><th scope="row" class="tv-pinned">${c.esc(code(c,"fluid_io","category",g.category))}<small>${g.rows.length} records</small></th>${columns
        .map((h) => {
          const records = h.records.filter(
            (r) => r.direction === g.direction && r.category === g.category,
          );
          const longer = h.unallocated.filter(
            (r) => r.direction === g.direction && r.category === g.category,
          );
          return `<td>${records.length ? records.map((r) => `<div class="tv-cell-entry">${c.link("fluid_io", r, `${c.number(r.volume_ml)} mL`)}</div>`).join("") : none}${longer.length ? `<span class="tv-interval-note">${longer.length} longer interval${longer.length === 1 ? "" : "s"} ended</span>` : ""}</td>`;
        })
        .join(
          "",
        )}<td class="tv-window-total">${c.esc(c.number(g.rows.reduce((sum, r) => sum + r.volume_ml, 0)))}</td></tr>`;
    }
  }
  for (const [key, title] of [
    ["intake", "Within-bin intake"],
    ["output", "Within-bin output"],
    ["balance", "Paired-bin difference"],
    ["completedIntake", "Completed intake · whole intervals"],
    ["completedOutput", "Completed output · whole intervals"],
  ]) {
    const values = columns.map((hour) => hour[key]).filter(isNumber);
    const windowTotal = values.length
      ? values.reduce((sum, value) => sum + value, 0)
      : null;
    body += `<tr class="tv-total-row"><th scope="row" class="tv-pinned">${title}</th>${columns.map((h) => `<td>${volume(c, h[key])}</td>`).join("")}<td>${volume(c, windowTotal)}</td></tr>`;
  }
  body += `<tr class="tv-total-row tv-cumulative-row"><th scope="row" class="tv-pinned">Cumulative documented amount<small>Intake − output · partial</small></th>${columns.map((h) => `<td>${cumulativeVisible(c, result, h) ? c.esc(c.number(h.cumulative)) : none}</td>`).join("")}<td>${result.records.length ? c.esc(c.number(result.hours.at(-1)?.cumulative || 0)) : none}</td></tr>`;
  const metrics = `<div class="tv-fluid-totals">${[
    ["Recorded intake", result.intake],
    ["Recorded output", result.output],
    ["Documented difference", result.balance],
  ]
    .map(
      ([title, value]) =>
        `<div><span>${title}</span><strong>${value === null ? "Not documented" : `${c.esc(c.number(value))}<small>mL</small>`}</strong></div>`,
    )
    .join("")}</div>`;
  const list = [...result.hours]
    .reverse()
    .map(
      (h) =>
        `<article class="tv-fluid-hour"><div class="tv-record-title"><strong>${c.esc(minute(c, h.start))}–${c.esc(minute(c, h.end))} <small>${day(h.start)}</small></strong><span class="tv-partial-badge">Partial</span></div><dl><div><dt>Intake</dt><dd>${h.intake === null ? "Not documented" : `${c.esc(c.number(h.intake))} mL`}</dd></div><div><dt>Output</dt><dd>${h.output === null ? "Not documented" : `${c.esc(c.number(h.output))} mL`}</dd></div><div><dt>Difference</dt><dd>${h.balance === null ? "Unavailable" : `${c.esc(c.number(h.balance))} mL`}</dd></div><div><dt>Completed intake</dt><dd>${h.completedIntake === null ? "Not documented" : `${c.esc(c.number(h.completedIntake))} mL`}</dd></div><div><dt>Completed output</dt><dd>${h.completedOutput === null ? "Not documented" : `${c.esc(c.number(h.completedOutput))} mL`}</dd></div><div><dt>Cumulative</dt><dd>${cumulativeVisible(c, result, h) ? `${c.esc(c.number(h.cumulative))} mL` : "Not documented"}</dd></div></dl>${h.records.length || h.unallocated.length ? disclosure(c, `${h.records.length + h.unallocated.length} contributing records`, [...h.records, ...h.unallocated].map((r) => `<p>${c.link("fluid_io", r, `${code(c,"fluid_io","category",r.category,r)} · ${c.number(r.volume_ml)} mL`)}<small>${c.esc(c.fmt(r.period_start))} – ${c.esc(c.fmt(r.event_time))}${h.unallocated.includes(r) ? " · Longer interval; not assigned an hourly volume" : ""}</small></p>`).join("")) : '<p class="tv-help">No accepted intervals ended here.</p>'}</article>`,
    )
    .join("");
  const hourly = c.table(
    [
      "Interval (UTC)",
      "Intake mL",
      "Output mL",
      "Paired-bin difference mL",
      "Cumulative mL",
      "Records",
    ],
    result.hours.map(
      (h) =>
        `<tr><th scope="row">${c.esc(c.fmt(h.start))} – ${c.esc(minute(c, h.end))}</th><td>${volume(c, h.intake)}</td><td>${volume(c, h.output)}</td><td>${volume(c, h.balance)}</td><td>${cumulativeVisible(c, result, h) ? c.esc(c.number(h.cumulative)) : none}</td><td>${[...h.records, ...h.unallocated].map((r) => c.link("fluid_io", r, `${code(c,"fluid_io","category",r.category,r)} · ${c.number(r.volume_ml)} mL`)).join("<br>") || "None"}</td></tr>`,
    ),
    "Exact hourly documented fluid totals",
  );
  const exclusions = result.excluded.length
    ? disclosure(
        c,
        `Excluded from arithmetic (${result.excluded.length})`,
        c.table(
          ["Record", "Reason"],
          result.excluded.map(
            (x) =>
              `<tr><td>${c.link("fluid_io", x.row)}</td><td>${c.esc(x.reason)}</td></tr>`,
          ),
          "Excluded fluid records",
        ),
      )
    : "";
  return wrap(
    c,
    "fluids",
    toolbar(c, "fluids") +
      metrics +
      description(c, "Partial documented volumes · Missing is not zero") +
      '<p class="tv-help">Paired-bin difference totals include only bins with documented intake and output. Missing directions are not treated as zero, so this total can differ from the window’s documented difference.</p>' +
      alternateViews(
        c,
        `<section class="tv-panel tv-grid-view">${panelHeading("Fluid categories by hour", "mL · completed intervals only")}${matrix(c, headers, body, "Fluid categories by accounting hour and window totals", "wide")}</section>`,
        `<div class="tv-list-view tv-fluid-hour-list">${list}</div>`,
      ) +
      cumulativePlot(c, result) +
      disclosure(c, "Exact hourly totals and source links", hourly) +
      disclosure(
        c,
        `Accepted source volumes (${result.records.length})`,
        fluidContributors(c, result),
      ) +
      exclusions +
      allRecords(c, "fluid_io", "fluid records") +
      disclosure(
        c,
        "Accounting rules and limitations",
        "<p>Only fluid_io.volume_ml contributes. The full interval must fit this window. Clock-hour bins are clipped at partial window boundaries. A volume appears in an hourly cell only when its full interval fits that clock-hour bin. Longer completed intervals enter window and cumulative totals, with no hourly allocation. Completed intake/output attribute each entire amount once at its interval end; they are not within-hour flow estimates and conserve the accepted window totals. Same-category overlaps are excluded. No rate integration, medication-dose volume, cumulative counter, insensible estimate or irrigation convention is invented. Unknown cross-category duplication and missing documentation prevent a complete physiological balance.</p>",
      ),
  );
}

export function renderTimeView(section, c) {
  if (!c?.chart) return null;
  return ({ vitals, labs, medicines, fluids, timegrid: renderTimelineGrid, medicationchart: renderMedicationChart }[section] || (() => null))(c);
}

function navigateInteraction(root, c, change, trigger) {
  const positions = [...root.querySelectorAll(".tv-matrix-viewport")].map(
    (el) => [el.scrollLeft, el.scrollTop],
  );
  const keepPicker = Boolean(trigger?.closest(".tv-compare-picker")?.open);
  const focus = trigger?.id || "";
  c.navigate(change, { preserveScroll: true, focus });
  root.querySelectorAll(".tv-matrix-viewport").forEach((el, index) => {
    const position = positions[index];
    if (position) {
      el.scrollLeft = position[0];
      el.scrollTop = position[1];
    }
  });
  if (keepPicker) {
    const picker = root.querySelector(".tv-compare-picker");
    if (picker) picker.open = true;
  }
  if (focus) {
    const target =
      root.querySelector(`#${focus}`) ||
      (keepPicker ? root.querySelector("#tv-compare-toggle") : null);
    const destination =
      target?.disabled && target.matches("[data-tv-page]")
        ? root.querySelector("[data-tv-page]:not(:disabled)")
        : target;
    destination?.focus({ preventScroll: true });
  }
}

export function bindTimeViews(root, c) {
  bindTimelineGrid(root, c);
  bindMedicationChart(root, c);
  const workspace = root.querySelector("[data-time-section]");
  if (!workspace) return;
  workspace
    .querySelectorAll("[data-tv-page]")
    .forEach((button) =>
      button.addEventListener("click", () =>
        navigateInteraction(root, c, { page: button.dataset.tvPage }, button),
      ),
    );
  workspace
    .querySelector("[data-tv-sort]")
    ?.addEventListener("change", (event) =>
      navigateInteraction(root, c, { sort: event.target.value }, event.target),
    );
  workspace
    .querySelectorAll("[data-tv-view]")
    .forEach((button) =>
      button.addEventListener("click", () =>
        navigateInteraction(root, c, { view: button.dataset.tvView }, button),
      ),
    );
  workspace.querySelectorAll("[data-tv-group]").forEach((button) =>
    button.addEventListener("click", () => {
      const groups = new Set(stringList(c.route.group));
      if (groups.has(button.dataset.tvGroup))
        groups.delete(button.dataset.tvGroup);
      else groups.add(button.dataset.tvGroup);
      navigateInteraction(
        root,
        c,
        { group: JSON.stringify([...groups]) },
        button,
      );
    }),
  );
  workspace.querySelectorAll("[data-tv-series]").forEach((input) =>
    input.addEventListener("change", () => {
      const table =
        workspace.dataset.timeSection === "labs"
          ? "lab_results"
          : "chart_events";
      const available = new Set(
        groupSeries(windowRows(c, c.filtered(c.data(table))))
          .filter((s) =>
            s.rows.some((r) => isNumber(r.value_num) && !INVALID.has(r.status)),
          )
          .map((s) => s.token),
      );
      let selected = selectedSeries(c.route.selected, available);
      const pair = JSON.parse(input.dataset.tvSeries),
        token = seriesToken(...pair);
      selected = selected.filter((item) => seriesToken(...item) !== token);
      if (input.checked && selected.length < 4) selected.push(pair);
      navigateInteraction(
        root,
        c,
        { selected: JSON.stringify(selected) },
        input,
      );
    }),
  );
  workspace
    .querySelectorAll("[data-tv-clear-series]")
    .forEach((button) =>
      button.addEventListener("click", () =>
        navigateInteraction(root, c, { selected: "[]" }, button),
      ),
    );
  workspace
    .querySelector("[data-tv-close-picker]")
    ?.addEventListener("click", (event) => {
      event.target.closest("details").open = false;
      workspace
        .querySelector("#tv-compare-toggle")
        ?.focus({ preventScroll: true });
    });
  const slider = workspace.querySelector("#tv-time-cursor");
  if (slider) {
    const table =
      workspace.dataset.timeSection === "labs" ? "lab_results" : "chart_events";
    const rows = windowRows(c, c.filtered(c.data(table))).filter(
      (r) => isNumber(r.value_num) && !INVALID.has(r.status),
    );
    slider.addEventListener("input", () => {
      const end = c.stamp(viewEnd(c)),
        start = c.stamp(c.windowStart());
      const cursorTime = windowCursorTime({start:c.windowStart(),end:viewEnd(c)},slider.value) || viewEnd(c);
      const time = c.stamp(cursorTime);
      const fraction = (time - start) / Math.max(end - start, 1),
        x = 56 + fraction * 564;
      workspace.querySelectorAll(".tv-cursor-line").forEach((line) => {
        line.setAttribute("x1", x);
        line.setAttribute("x2", x);
      });
      workspace.querySelector("#tv-cursor-output").textContent =
        `${c.fmt(cursorTime)} UTC`;
      slider.setAttribute(
        "aria-valuetext",
        `${c.fmt(cursorTime)} UTC`,
      );
      workspace.querySelectorAll("[data-tv-nearest]").forEach((output) => {
        const available = rows.filter(
          (r) => seriesToken(r.item_key, r.unit) === output.dataset.tvNearest,
        );
        output.querySelector("[data-tv-inspect-description]").innerHTML =
          observationCandidateMarkup(c,table,observationCandidates(available,{time:cursorTime}));
      });
    });
  }
}
