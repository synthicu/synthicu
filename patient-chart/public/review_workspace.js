/** Integrated review uses one already filtered DTO and one explicit display clock. */
import {
  compareTimes,
  numericSeriesKey,
  recordRefKey,
  selectWindowRows,
  timeDifferenceMicros,
  windowCursorTime,
  observationCandidates,
} from "./review_model.js";
import { dictionaryLabel, displayCode, displayUnit, displayMedication, formatItemNumber, recordTitle, compareKeys } from "./dictionary.js";
import { observationCandidateMarkup } from "./chart_helpers.js";

const LABELS = {
  patients: "Patient",
  admissions: "Admissions",
  discharges: "Discharges",
  chart_events: "Observations",
  lab_results: "Laboratory",
  orders: "Orders",
  micro_results: "Microbiology",
  imaging_reports: "Imaging",
  medication_administrations: "Administrations",
  fluid_io: "Fluid volumes",
  procedures: "Procedures",
  conditions: "Conditions",
  allergies: "Allergies",
  notes: "Notes",
};
const PAGE_SIZE = 40,
  POINT_LIMIT = 600,
  LANE_LIMIT = 120;
const tableLabel=(c,table)=>dictionaryLabel(c.chart.dictionary,"tables",table,key=>LABELS[key] || key);
const seriesLabel=(c,series)=>recordTitle(c.chart.dictionary,{item_key:series.itemKey},series.table,c.human);
const seriesUnit=(c,series)=>displayUnit(c.chart.dictionary,series.rows[0] || {item_key:series.itemKey,unit:series.unit},"unit",series.table) ?? "Unit not supplied";
const sourceStatus=(c,entry)=>displayCode(c.chart.dictionary,entry.table,"status",entry.row.status,entry.row,c.human);
const NEAREST_DOMAINS = Object.freeze([
  "medication_administrations",
  "notes",
  "micro_results",
  "imaging_reports",
  "orders",
  "procedures",
  "fluid_io",
]);
const INVALID = new Set(["cancelled", "entered_in_error"]);
const stamp = (value) => Date.parse(value);
const axisField = (route) =>
  route.reviewAxis === "available" ? "available_time" : "event_time";
const axisName = (route) =>
  route.reviewAxis === "available" ? "Information availability" : "Event time";
const windowOf = (c) => ({ start: c.windowStart(), end: c.windowEnd() });
const byTime = (field) => (a, b) =>
  compareTimes(a.row[field], b.row[field]) ||
  compareTimes(a.row.available_time, b.row.available_time) ||
  recordRefKey(a.ref).localeCompare(recordRefKey(b.ref));
function parseArray(value) {
  try {
    const result = JSON.parse(value || "[]");
    return Array.isArray(result) ? result : [];
  } catch {
    return [];
  }
}
function controlId(token, prefix = "series") {
  let hash = 2166136261;
  for (const character of token)
    hash = Math.imul(hash ^ character.charCodeAt(0), 16777619);
  return "rw-" + prefix + "-" + (hash >>> 0).toString(36);
}
function sourceHref(c, entry) {
  return (
    c.link(entry.table, entry.row, "Source").match(/\bhref="([^"]*)"/)?.[1] ||
    "#"
  );
}
const sourceRef = (table, row) => ({
  stayId: row.stay_id,
  table,
  rowId: row.row_id,
});
function sourceSummary(c, table, row) {
  if (["chart_events", "lab_results"].includes(table)) return c.valueOf(row);
  if (table === "medication_administrations") {
    return `${displayMedication(c.chart.dictionary,row,c.number)} · ${displayCode(c.chart.dictionary,table,"route",row.route,row,c.human) ?? "Route unavailable"}`;
  }
  if (table === "fluid_io")
    return `${typeof row.volume_ml === "number" ? c.number(row.volume_ml) + " mL" : "Volume unavailable"} · ${row.direction === "in" ? "Intake" : row.direction === "out" ? "Output" : "Direction unavailable"}`;
  const text = row.text || row.value_text || row.comment || "";
  return String(text).length > 170
    ? String(text).slice(0, 170) + "…"
    : String(text);
}
function pinButton(
  c,
  entry,
  compact = false,
  scope = compact ? "plot" : "feed",
) {
  const pinned = Boolean(c.isPinned?.(entry.ref));
  return `<button type="button" id="${controlId(recordRefKey(entry.ref), "pin-" + scope)}" class="rw-pin ${compact ? "rw-pin-compact" : ""}" data-rw-pin="${c.esc(JSON.stringify(entry.ref))}" aria-pressed="${pinned}" aria-label="${pinned ? "Kept · Remove" : "Keep"} ${c.esc(c.titleOf(entry.row))} ${pinned ? "from" : "in"} reading tray">${pinned ? "Kept" : "Keep"}</button>`;
}

/** Explicit pairs are bounded and validated; a missing preference starts with
 * one observation and one laboratory series when those are available. */
export function reviewSelection(value, series) {
  const tokens = new Set(series.map((s) => s.token));
  if (!value) {
    const initial = [];
    for (const table of ["chart_events", "lab_results"]) {
      const candidates = series.filter(
        (s) => s.table === table && s.rows.length,
      );
      const preferred =
        table === "chart_events"
          ? ["heart_rate", "hr", "map"]
          : ["creatinine", "creatinine_umol_l", "lactate"];
      const first =
        preferred
          .map((key) =>
            candidates.find((s) => String(s.itemKey).toLowerCase() === key),
          )
          .find(Boolean) || candidates[0];
      if (first) initial.push(first.token);
    }
    if (!initial.length && series[0]) initial.push(series[0].token);
    return initial;
  }
  const selected = [];
  for (const candidate of parseArray(value)) {
    if (
      !Array.isArray(candidate) ||
      candidate.length !== 3 ||
      typeof candidate[0] !== "string" || typeof candidate[1] !== "string" || (candidate[2] !== null && typeof candidate[2] !== "string")
    )
      continue;
    const token = numericSeriesKey(...candidate);
    if (tokens.has(token) && !selected.includes(token)) selected.push(token);
    if (selected.length === 4) break;
  }
  return selected;
}

/** Deterministic endpoint-preserving display limit; never used for calculations. */
export function limitMarkers(rows, maximum) {
  if (maximum <= 0) return [];
  if (maximum === 1) return rows.length ? [rows[0]] : [];
  if (rows.length <= maximum) return rows;
  return Array.from(
    { length: maximum },
    (_, i) => rows[Math.round((i * (rows.length - 1)) / (maximum - 1))],
  );
}

/** Pure current-record projection. Historical notes remain explicitly accessible
 * through the source reader; they are not silently merged into this feed. */
export function reviewProjection(c) {
  const window = windowOf(c),
    field = axisField(c.route),
    available = c.index.entries;
  const included = new Set(
    selectWindowRows(
      available.map((e) => e.row),
      window,
      field,
    ),
  );
  const windowEntries = available.filter((entry) => included.has(entry.row));
  const coverage = [...c.index.byTable]
    .map(([table, rows]) => ({
      table,
      available: rows.length,
      inWindow: windowEntries.filter((entry) => entry.table === table).length,
    }))
    .filter((group) => group.available);
  const allDomains = !c.route.reviewTypes;
  const chosenTypes = new Set(
    parseArray(c.route.reviewTypes).filter((value) =>
      Object.hasOwn(LABELS, value),
    ),
  );
  const entries = windowEntries
    .filter((entry) => allDomains || chosenTypes.has(entry.table))
    .sort(byTime(field));
  const series = [...c.index.numericSeries.values()].map((value) => ({
    ...value,
    storedRows: selectWindowRows(value.storedRows || value.rows, window, field),
    rows: selectWindowRows(value.rows, window, field).sort(
      (a, b) =>
        compareTimes(a[field], b[field]) ||
        compareTimes(a.event_time, b.event_time),
    ),
  })).sort((a,b)=>compareKeys(c.chart.dictionary,"tables",a.table,b.table)||compareKeys(c.chart.dictionary,"items",a.itemKey,b.itemKey)||String(a.unit).localeCompare(String(b.unit)));
  const selected = reviewSelection(c.route.reviewSeries, series);
  const pageCount = Math.max(1, Math.ceil(entries.length / PAGE_SIZE));
  const page = Math.min(
    pageCount,
    Math.max(1, Math.floor(Number(c.route.reviewPage)) || 1),
  );
  return {
    window,
    field,
    coverage,
    allDomains,
    chosenTypes,
    entries,
    windowEntries,
    series,
    selected,
    page,
    pageCount,
    shown: [...entries]
      .reverse()
      .slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
  };
}

function seriesPicker(c, projection) {
  const selected = new Set(projection.selected);
  return `<details class="rw-series-picker"><summary id="rw-series-toggle">Numeric series <span>${selected.size}/4</span></summary><div class="rw-series-menu"><fieldset><legend>Choose up to four source series. Each keeps its own units.</legend>${projection.series.map((s) => `<label><input id="${controlId(s.token)}" type="checkbox" data-rw-series="${c.esc(s.token)}" ${selected.has(s.token) ? "checked" : ""} ${selected.size === 4 && !selected.has(s.token) ? "disabled" : ""}><span>${c.esc(seriesLabel(c,s))}<small>${c.esc(tableLabel(c,s.table))} · ${c.esc(seriesUnit(c,s))} · ${s.rows.length} in window</small></span></label>`).join("")}</fieldset><div class="rw-picker-actions"><button type="button" data-rw-clear-series>Clear</button><button type="button" data-rw-close-series>Done</button></div></div></details>`;
}
function axisControls(c) {
  return `<div class="view-tabs rw-axis-control" role="group" aria-label="Shared review time axis"><button id="rw-axis-event" type="button" data-rw-axis="event" aria-pressed="${c.route.reviewAxis !== "available"}">Event time</button><button id="rw-axis-available" type="button" data-rw-axis="available" aria-pressed="${c.route.reviewAxis === "available"}">Available time</button></div>`;
}
function coordinate(window, time) {
  return (
    140 +
    ((stamp(time) - stamp(window.start)) /
      Math.max(1, stamp(window.end) - stamp(window.start))) *
      604
  );
}
function axis(c, projection, height = 116) {
  const start = stamp(projection.window.start),
    end = stamp(projection.window.end);
  return `<path d="M140 18V${height}H744" class="rw-axis"/>${[0, 0.25, 0.5, 0.75, 1].map((f) => `<line x1="${140 + 604 * f}" x2="${140 + 604 * f}" y1="18" y2="${height}" class="rw-grid-line"/>`).join("")}<line data-rw-cursor-line x1="744" x2="744" y1="18" y2="${height}" class="rw-cursor-line"/><text data-rw-axis-time="start" x="140" y="${height + 22}">${c.esc(c.fmt(projection.window.start, true))}</text><text data-rw-axis-time="middle" x="442" y="${height + 22}" text-anchor="middle">${c.esc(c.fmt(new Date(start + (end - start) / 2).toISOString(), true))}</text><text data-rw-axis-time="end" x="744" y="${height + 22}" text-anchor="end">${c.esc(c.fmt(projection.window.end, true))} UTC</text>`;
}
function point(c, entry, x, y, summary) {
  return `<a class="rw-source-point" data-route data-record="${c.esc(entry.row.row_id)}" href="${sourceHref(c, entry)}" aria-label="${c.esc(summary)}"><circle class="rw-point-hit" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="4"/><circle class="rw-point ${INVALID.has(entry.row.status) ? "rw-invalid-point" : ""}" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="4"/><title>${c.esc(summary)}</title></a>`;
}
function numericPlots(c, projection) {
  const plots = projection.selected
    .map((token) => projection.series.find((s) => s.token === token))
    .filter(Boolean);
  if (!plots.length)
    return '<p class="rw-empty">Choose an observation or laboratory series to compare recorded samples.</p>';
  return `<div class="rw-plots">${plots
    .map((series, index) => {
      const rows = series.rows;
      const heading = `<figcaption id="rw-plot-label-${index}"><strong>${c.esc(seriesLabel(c,series))}</strong><span>${c.esc(tableLabel(c,series.table))} · ${c.esc(seriesUnit(c,series))}</span></figcaption>`;
      if (!rows.length)
        return `<figure class="rw-plot">${heading}<p class="rw-empty">No numeric records in this window. The selection is retained.</p></figure>`;
      let low = Infinity,
        high = -Infinity;
      for (const row of rows) {
        low = Math.min(low, row.value_num);
        high = Math.max(high, row.value_num);
      }
      const padding =
        high === low ? Math.max(Math.abs(high) * 0.04, 1) : (high - low) * 0.12;
      const y = (value) =>
        110 - ((value - (low - padding)) / (high - low + 2 * padding)) * 80;
      const drawn = limitMarkers(rows, POINT_LIMIT);
      return `<figure class="rw-plot">${heading}<svg data-rw-numeric-plot viewBox="0 0 760 150" role="group" aria-labelledby="rw-plot-label-${index}" aria-describedby="rw-plot-help">${axis(c, projection)}<text data-rw-axis-value x="132" y="${(y(high) + 4).toFixed(2)}" text-anchor="end">${c.esc(formatItemNumber(c.chart.dictionary,rows[0],high,c.number,series.table))}</text>${low !== high ? `<text data-rw-axis-value x="132" y="${(y(low) + 4).toFixed(2)}" text-anchor="end">${c.esc(formatItemNumber(c.chart.dictionary,rows[0],low,c.number,series.table))}</text>` : ""}${drawn.map((row) => point(c, { table: series.table, row, ref: sourceRef(series.table, row) }, coordinate(projection.window, row[projection.field]), y(row.value_num), `${seriesLabel(c,series)} ${c.valueOf(row)}. Event ${c.fmt(row.event_time)}; available ${c.fmt(row.available_time)} UTC. Open source.`)).join("")}</svg><div class="rw-sample-inspector" data-rw-nearest="${c.esc(series.token)}" aria-live="polite">${candidateInspector(c,series,projection,projection.window.end)}</div><p class="rw-marker-count">${drawn.length} of ${rows.length} distinct observation${rows.length===1?"":"s"} plotted · ${series.storedRows.length} stored record${series.storedRows.length===1?"":"s"}${drawn.length < rows.length ? " · Display limit; every source remains in the record feed" : ""}.</p></figure>`;
    })
    .join("")}</div>`;
}
function candidateInspector(c, series, projection, cursorTime) {
  const selection = observationCandidates(series.storedRows,{time:cursorTime,field:projection.field});
  return `<span class="rw-nearest-label">Nearest recorded observations and same-event candidates · ${c.esc(axisName(c.route))}</span>${observationCandidateMarkup(c,series.table,selection,{extra:row => `<small data-rw-distance>${c.esc(distanceText(row[projection.field],cursorTime))}</small>${pinButton(c,{table:series.table,row,ref:sourceRef(series.table,row)},true)}`})}<small>No value is estimated at the cursor.</small>`;
}
function distanceText(sourceTime, cursorTime) {
  const difference = timeDifferenceMicros(sourceTime, cursorTime);
  if (difference === null) return "Time distance unavailable";
  if (difference === 0) return "At cursor time";
  const magnitude = Math.abs(difference),
    hours = Math.floor(magnitude / 3_600_000_000);
  const minutes = Math.floor((magnitude % 3_600_000_000) / 60_000_000),
    seconds = (magnitude % 60_000_000) / 1_000_000;
  const parts = [];
  if (hours) parts.push(`${hours} h`);
  if (minutes) parts.push(`${minutes} min`);
  if (seconds)
    parts.push(`${seconds.toFixed(6).replace(/0+$/, "").replace(/\.$/, "")} s`);
  return `${parts.join(" ")} ${difference < 0 ? "before" : "after"} cursor`;
}

/** One current source per selected nonnumeric domain. Equal-distance ties choose
 * the earlier selected-clock time, then earlier availability, then source ref.
 * Proximity is mechanical; status and source text are not ranked clinically.
 */
export function nearestDomainSources(projection, cursorTime) {
  const domains = NEAREST_DOMAINS.filter(
    (table) => projection.allDomains || projection.chosenTypes.has(table),
  );
  const chosen = new Map(),
    wanted = new Set(domains);
  const from = compareTimes(cursorTime, projection.window.start),
    to = compareTimes(cursorTime, projection.window.end);
  if (from === null || to === null || from < 0 || to > 0)
    return {
      entries: [],
      domainCount: domains.length,
      omittedCount: domains.length,
    };
  for (const entry of projection.entries) {
    if (!wanted.has(entry.table)) continue;
    const event = entry.row[projection.field];
    const fromStart = compareTimes(event, projection.window.start),
      fromEnd = compareTimes(event, projection.window.end);
    const distance = timeDifferenceMicros(event, cursorTime);
    if (
      fromStart === null ||
      fromEnd === null ||
      fromStart < 0 ||
      fromEnd > 0 ||
      distance === null
    )
      continue;
    const old = chosen.get(entry.table),
      candidate = { entry, distance: Math.abs(distance) };
    if (
      !old ||
      candidate.distance < old.distance ||
      (candidate.distance === old.distance &&
        byTime(projection.field)(entry, old.entry) < 0)
    )
      chosen.set(entry.table, candidate);
  }
  const entries = domains.flatMap((table) =>
    chosen.has(table) ? [chosen.get(table).entry] : [],
  );
  return {
    entries,
    domainCount: domains.length,
    omittedCount: domains.length - entries.length,
  };
}

function nearestSourcesPanel(c, projection) {
  const cursor =
    windowCursorTime(
      projection.window,
      c.route.reviewCursor == null || c.route.reviewCursor === ""
        ? Number.MAX_SAFE_INTEGER
        : Number(c.route.reviewCursor),
    ) || projection.window.end;
  const result = nearestDomainSources(projection, cursor);
  return `<details id="rw-nearest-sources" class="rw-nearest-sources"><summary>Source records nearest this time <span>${result.entries.length} of ${result.domainCount} selected domains</span></summary><p class="rw-help">Time proximity only, using ${c.esc(axisName(c.route).toLowerCase())}. Each card is one current source within the viewing window; status does not establish relevance or an ongoing state. ${result.omittedCount} selected domains have no eligible source and are omitted.</p><div class="rw-nearest-domain-grid">${result.entries.map((entry) => `<article class="rw-nearest-domain" data-rw-domain-nearest="${entry.table}"><header><strong>${c.esc(tableLabel(c,entry.table))}</strong><span data-rw-domain-distance>${c.esc(distanceText(entry.row[projection.field], cursor))}</span></header><div data-rw-domain-source>${c.link(entry.table, entry.row, c.titleOf(entry.row))}</div><p data-rw-domain-summary>${c.esc(sourceSummary(c, entry.table, entry.row))}</p><dl><div><dt>Event (UTC)</dt><dd data-rw-domain-event>${c.esc(entry.row.event_time)}</dd></div><div><dt>Available (UTC)</dt><dd data-rw-domain-available>${c.esc(entry.row.available_time)}</dd></div><div><dt>Source status</dt><dd data-rw-domain-status>${c.esc(sourceStatus(c,entry))}</dd></div></dl>${pinButton(c, entry, false, "domain")}</article>`).join("")}</div>${result.entries.length ? "" : '<p class="rw-empty">No eligible records in the selected domains and window.</p>'}</details>`;
}
function cursorControl(c, projection) {
  const maximum = Math.max(
    1,
    Math.ceil(
      (stamp(projection.window.end) - stamp(projection.window.start)) / 60000,
    ),
  );
  const requested = Number(c.route.reviewCursor);
  const value =
    c.route.reviewCursor !== "" &&
    c.route.reviewCursor != null &&
    Number.isFinite(requested)
      ? Math.max(0, Math.min(maximum, requested))
      : maximum;
  return `<div class="rw-time-cursor"><label for="rw-time-cursor"><strong>Inspect shared time</strong><output id="rw-cursor-output">${c.esc(c.fmt(projection.window.end))} UTC</output></label><input id="rw-time-cursor" type="range" min="0" max="${maximum}" step="1" value="${value}" aria-describedby="rw-plot-help"></div>`;
}
function domainCoverage(c, projection) {
  return `<details class="rw-coverage"><summary>Domain coverage · ${projection.windowEntries.length} in window / ${c.index.entries.length} current records at cutoff</summary><p>Filter the record feed and domain markers below. Numeric plots keep the selected series.</p><div class="rw-domain-filters" role="group" aria-label="Record domains">${projection.coverage.map((group) => `<button type="button" id="rw-domain-${group.table}" data-rw-domain="${group.table}" aria-pressed="${projection.allDomains || projection.chosenTypes.has(group.table)}"><strong>${c.esc(tableLabel(c,group.table))}</strong><span>${group.inWindow} in window / ${group.available} at cutoff</span></button>`).join("")}<button type="button" data-rw-all-domains>Show all domains</button></div><p>Counts describe current source rows supplied at the cutoff. Historical note versions open in Notes; this is not a complete release or correction history.</p></details>`;
}
function eventLanes(c, projection) {
  const groups = projection.coverage.filter(
    (g) =>
      g.inWindow &&
      (projection.allDomains || projection.chosenTypes.has(g.table)),
  );
  if (!groups.length) return "";
  const height = 38 + groups.length * 30;
  return `<section class="rw-events-strip" aria-label="Cross-domain records on the shared time axis"><h2>Source records across domains</h2><div class="rw-event-lanes" tabindex="0" role="region" aria-label="Source timeline. Scroll horizontally for time points."><svg viewBox="0 0 760 ${height + 26}" role="group" aria-label="${c.esc(axisName(c.route))} by source domain; open source points or use the record feed">${groups
    .map((group, index) => {
      const entries = projection.entries.filter((e) => e.table === group.table),
        drawn = limitMarkers(entries, LANE_LIMIT),
        y = 25 + index * 30;
      return `<text x="120" y="${y + 4}" text-anchor="end">${c.esc(tableLabel(c,group.table))}</text><line x1="140" x2="744" y1="${y}" y2="${y}" class="rw-grid-line"/>${drawn.map((entry) => point(c, entry, coordinate(projection.window, entry.row[projection.field]), y, `${tableLabel(c,group.table)}: ${c.titleOf(entry.row)}. ${axisName(c.route)} ${c.fmt(entry.row[projection.field])} UTC. Open source.`)).join("")}<text x="126" y="${y + 15}" class="rw-lane-count" text-anchor="end">${drawn.length}/${entries.length} markers</text>`;
    })
    .join(
      "",
    )}<line data-rw-lane-cursor x1="744" x2="744" y1="8" y2="${height - 10}" class="rw-cursor-line"/><text x="140" y="${height + 12}">${c.esc(c.fmt(projection.window.start, true))}</text><text x="744" y="${height + 12}" text-anchor="end">${c.esc(c.fmt(projection.window.end, true))} UTC</text></svg></div><p class="rw-help">Up to ${LANE_LIMIT} markers per domain; the feed contains every matching record. Co-display establishes timing only.</p></section>`;
}
function feed(c, projection) {
  const count = projection.entries.length,
    first = count ? (projection.page - 1) * PAGE_SIZE + 1 : 0,
    last = Math.min(projection.page * PAGE_SIZE, count);
  return `<section class="rw-record-feed" aria-labelledby="rw-feed-heading"><header><h2 id="rw-feed-heading">Records in the viewing window</h2><span>${first}–${last} of ${count} shown · ${count - (last - first + (count ? 1 : 0))} on other pages</span></header><p class="rw-help">Newest ${projection.field === "event_time" ? "event" : "availability"} first. ${projection.windowEntries.length - count} in-window records hidden by domain filters. Each source retains both timestamps.</p><div class="rw-feed-records">${projection.shown.map((entry) => `<article class="rw-feed-row ${INVALID.has(entry.row.status) ? "rw-invalid-row" : ""}"><div class="rw-feed-title"><span class="rw-kind">${c.esc(tableLabel(c,entry.table))}</span>${c.link(entry.table, entry.row, c.titleOf(entry.row))}${pinButton(c, entry)}</div>${sourceSummary(c, entry.table, entry.row) ? `<p>${c.esc(sourceSummary(c, entry.table, entry.row))}</p>` : ""}<div class="rw-feed-times"><time>Event ${c.esc(c.fmt(entry.row.event_time))}</time><time>Available ${c.esc(c.fmt(entry.row.available_time))}</time><span>${c.esc(sourceStatus(c,entry))}</span></div></article>`).join("") || '<p class="rw-empty">No matching source records in this window.</p>'}</div><div class="rw-pagination"><button id="rw-prev-page" type="button" data-rw-page="${projection.page - 1}" ${projection.page === 1 ? "disabled" : ""}>Newer records</button><span>Page ${projection.page} of ${projection.pageCount}</span><button id="rw-next-page" type="button" data-rw-page="${projection.page + 1}" ${projection.page === projection.pageCount ? "disabled" : ""}>Older records</button></div></section>`;
}

export function renderReviewWorkspace(c) {
  if (!c.chart || !c.index) return "";
  const projection = reviewProjection(c);
  return `<section class="review-workspace" aria-label="Integrated source review"><div class="workspace-toolbar rw-toolbar">${c.rangeControl()}${axisControls(c)}${seriesPicker(c, projection)}</div><p class="rw-scope"><strong>${c.esc(axisName(c.route))} window</strong> ${c.esc(c.fmt(projection.window.start))} – ${c.esc(c.fmt(projection.window.end))} UTC <span>Source available by ${c.esc(c.fmt(c.chart.cutoff))} UTC</span></p>${cursorControl(c, projection)}<p id="rw-plot-help" class="rw-help">Shared time axis; each numeric series has a separate labelled value scale. Recorded samples are unconnected. Nearest-source inspection does not interpolate or imply a clinical relationship.</p>${numericPlots(c, projection)}${nearestSourcesPanel(c, projection)}${domainCoverage(c, projection)}${eventLanes(c, projection)}${feed(c, projection)}</section>`;
}

function navigate(c, change, trigger, keepPicker = false) {
  c.navigate(change, { preserveScroll: true, focus: trigger?.id || "" });
  const picker = document.querySelector(".rw-series-picker");
  if (keepPicker && picker) picker.open = true;
  if (keepPicker && !document.getElementById(trigger?.id || ""))
    document.getElementById("rw-series-toggle")?.focus({ preventScroll: true });
}
function updateSourceAnchor(c, anchor, entry) {
  if (!anchor || !entry) return;
  const holder = document.createElement("span");
  holder.innerHTML = c.link(entry.table, entry.row, "Source");
  anchor.setAttribute("href", holder.querySelector("a").getAttribute("href"));
  anchor.dataset.record = entry.row.row_id;
}
let numericPlotObserver = null;

// X coordinates remain 140..744 for every plot and source lane. Only the
// vertical layout and SVG-unit text/marker sizes adapt to the rendered width.
function fitNumericPlots(workspace) {
  let localObserver = null;
  const plots = [...workspace.querySelectorAll("[data-rw-numeric-plot]")];
  const originalY = new WeakMap();
  for (const svg of plots) {
    for (const element of svg.querySelectorAll(
      "circle, [data-rw-axis-value]",
    )) {
      originalY.set(
        element,
        Number(
          element.getAttribute(
            element.tagName.toLowerCase() === "circle" ? "cy" : "y",
          ),
        ),
      );
    }
  }
  const size = () => {
    if (!workspace.isConnected) {
      localObserver?.disconnect();
      if (numericPlotObserver === localObserver) numericPlotObserver = null;
      return;
    }
    const rootSize =
      parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const fontPixels = Math.max(12, rootSize * 0.75);
    const radiusPixels = Math.max(3, rootSize * 0.1875);
    for (const svg of plots) {
      const width = svg.getBoundingClientRect().width;
      if (!width) continue;
      const geometry = `${width.toFixed(2)}:${fontPixels}:${radiusPixels}`;
      if (svg.dataset.rwGeometry === geometry) continue;
      svg.dataset.rwGeometry = geometry;
      const scale = width / 760;
      const top = (fontPixels + 6) / scale;
      const plotHeight =
        Math.max(width < 600 ? 98 : 80, fontPixels * 4) / scale;
      const bottom = top + plotHeight;
      const labelY = bottom + (fontPixels * 1.8) / scale;
      const totalHeight = labelY + (fontPixels * 0.45 + 6) / scale;
      const mapY = (value) => top + ((value - 18) / 98) * plotHeight;
      svg.setAttribute("viewBox", `0 0 760 ${totalHeight}`);
      svg.style.setProperty("--rw-axis-font-size", `${fontPixels / scale}px`);
      svg
        .querySelector(".rw-axis")
        .setAttribute("d", `M140 ${top}V${bottom}H744`);
      for (const line of svg.querySelectorAll(
        ".rw-grid-line, [data-rw-cursor-line]",
      )) {
        line.setAttribute("y1", top);
        line.setAttribute("y2", bottom);
      }
      for (const circle of svg.querySelectorAll("circle")) {
        circle.setAttribute("cy", mapY(originalY.get(circle)));
        circle.setAttribute("r", radiusPixels / scale);
      }
      for (const label of svg.querySelectorAll("[data-rw-axis-value]")) {
        label.setAttribute(
          "y",
          mapY(originalY.get(label) - 4) + (fontPixels * 0.32) / scale,
        );
        label.setAttribute(
          "x",
          width < 600 ? 8 / scale : 140 - (radiusPixels + 5) / scale,
        );
        label.setAttribute("text-anchor", width < 600 ? "start" : "end");
      }
      const timeLabels = [...svg.querySelectorAll("[data-rw-axis-time]")];
      for (const label of timeLabels) {
        label.setAttribute("y", labelY);
        label.style.display = "";
      }
      // At enlarged text sizes two endpoint labels are clearer than collisions.
      const boxes = timeLabels.map((label) => label.getBoundingClientRect());
      if (
        boxes[0].right + 8 > boxes[1].left ||
        boxes[1].right + 8 > boxes[2].left
      ) {
        timeLabels[1].style.display = "none";
      }
    }
  };
  size();
  if (typeof ResizeObserver === "function") {
    localObserver = new ResizeObserver(size);
    numericPlotObserver = localObserver;
    localObserver.observe(workspace);
    for (const svg of plots) localObserver.observe(svg);
  }
}

export function bindReviewWorkspace(root, c) {
  // A new render owns a new observer; a detached workspace also self-cleans.
  numericPlotObserver?.disconnect();
  numericPlotObserver = null;
  const workspace = root.querySelector(".review-workspace");
  if (!workspace) return;
  const projection = reviewProjection(c);
  fitNumericPlots(workspace);
  workspace.querySelectorAll("[data-rw-axis]").forEach((button) =>
    button.addEventListener("click", () =>
      navigate(
        c,
        {
          reviewAxis: button.dataset.rwAxis,
          reviewPage: "",
          reviewCursor: "",
        },
        button,
      ),
    ),
  );
  workspace.querySelectorAll("[data-rw-series]").forEach((input) =>
    input.addEventListener("change", () => {
      let selected = projection.selected.filter(
        (token) => token !== input.dataset.rwSeries,
      );
      if (input.checked && selected.length < 4)
        selected.push(input.dataset.rwSeries);
      navigate(
        c,
        {
          reviewSeries: JSON.stringify(
            selected.map((token) => JSON.parse(token)),
          ),
        },
        input,
        true,
      );
    }),
  );
  workspace
    .querySelector("[data-rw-clear-series]")
    ?.addEventListener("click", (event) =>
      navigate(c, { reviewSeries: "[]" }, event.target, true),
    );
  workspace
    .querySelector("[data-rw-close-series]")
    ?.addEventListener("click", () => {
      workspace.querySelector(".rw-series-picker").open = false;
      workspace
        .querySelector("#rw-series-toggle")
        .focus({ preventScroll: true });
    });
  workspace.querySelectorAll("[data-rw-domain]").forEach((button) =>
    button.addEventListener("click", () => {
      const types = new Set(
        projection.allDomains
          ? projection.coverage.map((group) => group.table)
          : projection.chosenTypes,
      );
      if (types.has(button.dataset.rwDomain))
        types.delete(button.dataset.rwDomain);
      else types.add(button.dataset.rwDomain);
      navigate(
        c,
        { reviewTypes: JSON.stringify([...types]), reviewPage: "" },
        button,
      );
    }),
  );
  workspace
    .querySelector("[data-rw-all-domains]")
    ?.addEventListener("click", (event) =>
      navigate(c, { reviewTypes: "", reviewPage: "" }, event.target),
    );
  workspace.addEventListener("click", event => {
    const button = event.target.closest("[data-rw-pin]");
    if (button && workspace.contains(button)) c.togglePin?.(JSON.parse(button.dataset.rwPin),button);
  });
  workspace.querySelectorAll("[data-rw-page]").forEach((button) =>
    button.addEventListener("click", () => {
      navigate(c, { reviewPage: button.dataset.rwPage }, button);
      if (document.getElementById(button.id)?.disabled)
        document
          .querySelector("[data-rw-page]:not(:disabled)")
          ?.focus({ preventScroll: true });
    }),
  );
  const slider = workspace.querySelector("#rw-time-cursor");
  const inspect = () => {
    const start = stamp(projection.window.start),
      end = stamp(projection.window.end),
      cursorTime =
        windowCursorTime(projection.window, slider.value) ||
        projection.window.end,
      time = stamp(cursorTime);
    const fraction = (time - start) / Math.max(1, end - start);
    workspace.querySelector("#rw-cursor-output").textContent =
      c.fmt(cursorTime) + " UTC";
    slider.setAttribute(
      "aria-valuetext",
      axisName(c.route) + " " + c.fmt(cursorTime) + " UTC",
    );
    workspace.querySelectorAll("[data-rw-cursor-line]").forEach((line) => {
      line.setAttribute("x1", 140 + fraction * 604);
      line.setAttribute("x2", 140 + fraction * 604);
    });
    workspace.querySelectorAll("[data-rw-lane-cursor]").forEach((line) => {
      line.setAttribute("x1", 140 + fraction * 604);
      line.setAttribute("x2", 140 + fraction * 604);
    });
    workspace.querySelectorAll("[data-rw-nearest]").forEach((inspector) => {
      const series = projection.series.find(
        (value) => value.token === inspector.dataset.rwNearest,
      );
      inspector.innerHTML = candidateInspector(c,series,projection,cursorTime);
    });
    const nearby = nearestDomainSources(projection, cursorTime);
    for (const entry of nearby.entries) {
      const card = workspace.querySelector(
        `[data-rw-domain-nearest="${entry.table}"]`,
      );
      if (!card) continue;
      const anchor = card.querySelector("[data-rw-domain-source] a");
      updateSourceAnchor(c, anchor, entry);
      anchor.textContent = c.titleOf(entry.row);
      card.querySelector("[data-rw-domain-distance]").textContent =
        distanceText(entry.row[projection.field], cursorTime);
      card.querySelector("[data-rw-domain-summary]").textContent =
        sourceSummary(c, entry.table, entry.row);
      card.querySelector("[data-rw-domain-event]").textContent =
        entry.row.event_time;
      card.querySelector("[data-rw-domain-available]").textContent =
        entry.row.available_time;
      card.querySelector("[data-rw-domain-status]").textContent = sourceStatus(c,entry);
      const pin = card.querySelector("[data-rw-pin]"),
        pinned = Boolean(c.isPinned?.(entry.ref));
      pin.id = controlId(recordRefKey(entry.ref), "pin-domain");
      pin.dataset.rwPin = JSON.stringify(entry.ref);
      pin.textContent = pinned ? "Kept" : "Keep";
      pin.setAttribute("aria-pressed", String(pinned));
      pin.setAttribute(
        "aria-label",
        `${pinned ? "Kept · Remove" : "Keep"} ${c.titleOf(entry.row)} ${pinned ? "from" : "in"} reading tray`,
      );
    }
  };
  slider.addEventListener("input", inspect);
  slider.addEventListener("change", () =>
    c.navigate(
      { reviewCursor: slider.value },
      { replace: true, preserveScroll: true, focus: "rw-time-cursor" },
    ),
  );
  inspect();
}
