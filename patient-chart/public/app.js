import {
  human,
  stamp,
  isNumber,
  fluidBalance,
  observationGroup,
  observationLabel,
  itemReferenceRange,
  observationCandidateMarkup,
  observationCountLabel,
  medicationWindowRows,
  medicationValue,
  isNoGrowth,
  procedureSide,
  chartBrand,
  brandChrome,
  headerDisclaimer,
} from "./chart_helpers.js";
import { renderPatientBar, renderAllergyStatus, renderPatientView, bindPatientViews } from "./patient_views.js";
import { renderTimeView, bindTimeViews } from "./time_views.js";
import { gridPage, gridWindow, shiftGridWindow, GRID_SPANS } from "./timeline_model.js";
import { disposeInspectors } from "./timeline_grid.js";
import {
  renderDocumentView,
  bindDocumentViews,
  noteDestination,
} from "./document_views.js";
import { SessionWorkspace } from "./session_workspace.js";
import { searchChart, matchesClinicalQuery } from "./review_search.js";
import {
  buildChartIndex,
  availableSourceRows,
  recordRefKey,
  resolveWindow,
  shiftWindow,
  selectWindowRows,
  compareTimes,
  documentedFluidBalance,
  distinctObservations,
  observationCandidates,
} from "./review_model.js";
import {
  renderReviewWorkspace,
  bindReviewWorkspace,
} from "./review_workspace.js";
import { renderReviewTray, bindReviewTray } from "./review_tray.js";
import { dictionaryLabel, displayCode, displayUnit, displayObservation, displayMedication,
  dictionaryNotice as dictionaryMessage, formatItemNumber, recordTitle, tableForRow, fieldLabel, codedColumn, compareKeys, compareColumnKeys, realDictionary } from "./dictionary.js";

const sections = [
  ["sessions", "Local sessions", "person"],
  ["workflow", "Session workflow", "list"],
  ["review", "Chart review", "pulse"],
  ["tray", "Reading tray", "list"],
  ["overview", "Overview", "home"],
  ["timegrid", "Time grid", "grid"],
  ["results", "Results grid", "grid"],
  ["intake", "Intake and output", "drop"],
  ["cultures", "Microbiology list", "micro"],
  ["recent", "Recent results", "grid"],
  ["vitals", "Vitals & systems", "pulse"],
  ["labs", "Laboratory", "grid"],
  ["micro", "Microbiology", "micro"],
  ["orders", "Orders", "list"],
  ["imaging", "Imaging", "image"],
  ["notes", "Notes", "note"],
  ["devices", "Lines & airways", "device"],
  ["medicationchart", "Medication chart", "medicine"],
  ["medicines", "Doses given", "medicine"],
  ["fluids", "Fluid balance", "drop"],
  ["timeline", "Timeline", "clock"],
  ["details", "Patient details", "person"],
];
const tableNames = {
  patients: "Patient record",
  admissions: "Admission",
  discharges: "Discharge",
  chart_events: "Observation",
  lab_results: "Laboratory result",
  orders: "Order",
  micro_results: "Microbiology result",
  imaging_reports: "Imaging report",
  medication_administrations: "Medication administration",
  prescriptions: "Prescription",
  prescription_holds: "Prescription hold",
  dose_omissions: "Missed dose",
  fluid_io: "Fluid record",
  procedures: "Procedure",
  conditions: "Recorded condition",
  notes: "Note",
};
const tableLabel = key => dictionaryLabel(chart?.dictionary, "tables", key, value => Object.hasOwn(tableNames,value) ? tableNames[value] : human(value));
const destinations = {
  patients: "details",
  admissions: "details",
  discharges: "details",
  chart_events: "vitals",
  lab_results: "labs",
  orders: "orders",
  micro_results: "micro",
  imaging_reports: "imaging",
  medication_administrations: "medicines",
  prescriptions: "medicationchart",
  prescription_holds: "medicationchart",
  dose_omissions: "medicationchart",
  fluid_io: "fluids",
  procedures: "devices",
  conditions: "details",
  notes: "notes",
};
const labels = {
  row_id: "Record ID",
  stay_id: "Encounter ID",
  event_time: "Event time",
  available_time: "Available in chart",
  supersedes_row_id: "Replaces record",
  patient_id: "Source patient ID",
  age_years: "Age (years)",
  sex: "Recorded sex",
  height_cm: "Height (cm)",
  premorbid_creatinine_umol_l: "Premorbid creatinine (µmol/L)",
  premorbid_creatinine_date: "Premorbid creatinine date",
  ref_low: "Reference low",
  ref_high: "Reference high",
  value_num: "Numeric value",
  value_text: "Recorded text",
  specimen_id: "Specimen ID",
  collect_time: "Collection time",
  result_time: "Result time",
  cancelled_time: "Cancellation time",
  weight_used_kg: "Weight used (kg)",
  volume_ml: "Recorded volume (mL)",
  period_start: "Period start",
  start_time: "Start time",
  end_time: "End time",
  due_time: "Due time",
  coded_findings: "Source coded findings",
};
const displayNames = {
  heart_rate: "Heart rate",
  hr: "Heart rate",
  map: "MAP",
  systolic_bp: "Systolic BP",
  diastolic_bp: "Diastolic BP",
  spo2: "SpO₂",
  fio2: "FiO₂",
  peep: "PEEP",
  gcs: "GCS",
  rass: "RASS",
  respiratory_rate: "Respiratory rate",
  respiratory_support: "Respiratory support",
  temperature: "Temperature",
  blood_glucose: "Blood glucose",
  haemoglobin: "Haemoglobin",
  white_cell_count: "White cell count",
  iv_fluid: "IV fluid",
};
const paths = {
  home: "M3 10 12 3l9 7M5 9v12h14V9M9 21v-7h6v7",
  pulse: "M2 12h5l3-8 4 16 3-8h5",
  grid: "M3 3h18v18H3zM3 9h18M9 3v18M15 3v18M3 15h18",
  micro:
    "M12 3v3m0 12v3M3 12h3m12 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2M16 12a4 4 0 1 0-8 0 4 4 0 0 0 8 0",
  list: "M8 5h13M8 12h13M8 19h13M3 5h1M3 12h1M3 19h1",
  image: "M3 3h18v18H3zM3 17l5-5 4 4 4-6 5 8M8 7h.01",
  note: "M5 3h11l4 4v14H5zM9 11h7M9 15h7M9 7h3",
  device: "M12 3v6m0 6v6M3 12h6m6 0h6M15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0",
  medicine:
    "m7 17 10-10M5 19a5 5 0 0 1 0-7l7-7a5 5 0 0 1 7 7l-7 7a5 5 0 0 1-7 0",
  drop: "M12 3s7 8 7 12a7 7 0 0 1-14 0c0-4 7-12 7-12Z",
  clock: "M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0M12 7v5l4 2",
  person: "M16 7a4 4 0 1 0-8 0 4 4 0 0 0 8 0M4 21v-3a8 8 0 0 1 16 0v3",
  search: "M17 10a7 7 0 1 0-14 0 7 7 0 0 0 14 0m-2 5 6 6",
  chevron: "m9 5 7 7-7 7",
  close: "m6 6 12 12M6 18 18 6",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  arrow: "M5 12h14m-6-6 6 6-6 6",
};
const icon = (name) =>
  `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name] || paths.note}"/></svg>`;
const app = document.getElementById("app");
// Displayed name: read only from <meta name="chart-brand"> in index.html.
const brand = brandChrome(chartBrand(document));
document.title = brand.title;
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" })[
        c
      ],
  );
const pretty = (v) => dictionaryLabel(chart?.dictionary, "items", v,
  key => Object.hasOwn(displayNames,key) ? displayNames[key] : observationLabel(key));
const code = (table, field, value, row = {}) => displayCode(chart?.dictionary, table, field, value, row, human);
const unitOf = (row, field = "unit") => displayUnit(chart?.dictionary,row,field);
const itemNumber = (row,value) => formatItemNumber(chart?.dictionary,row,value,number);
const fmt = (v, short = false) =>
  !v
    ? "Not available"
    : !Number.isFinite(stamp(v))
      ? "Invalid timestamp"
      : new Intl.DateTimeFormat("en-GB", {
          timeZone: "UTC",
          ...(short
            ? { hour: "2-digit", minute: "2-digit" }
            : {
                day: "2-digit",
                month: "short",
                year: "numeric",
                hour: "2-digit",
                minute: "2-digit",
              }),
        }).format(new Date(v));
const number = (v) => (isNumber(v) ? String(v) : "Not documented");
const badge = (text, kind = "") =>
  `<span class="badge ${kind}">${esc(text)}</span>`;
const note = (text) => `<p class="compact-notice">${esc(text)}</p>`;
const empty = (title, text = "No records available at this cutoff.") =>
  `<div class="empty"><h3>${esc(title)}</h3><p>${esc(text)}</p></div>`;
const titleOf = (r,table = tableForRow(r)) => recordTitle(chart?.dictionary,r,table,pretty);
const valueOf = (r) => displayObservation(chart?.dictionary,r,{number});
const isTime = (k) =>
  k.endsWith("_time") || k.endsWith("_date") || k === "period_start";
const data = (t) => chart?.tables?.[t] || [];
const active = (t) =>
  data(t).filter((r) => !["cancelled", "entered_in_error"].includes(r.status));
let config = null,
  chart = null,
  index = null,
  pins = [],
  reading = false,
  patients = [],
  loading = true,
  error = "",
  controller = null,
  request = 0,
  route = readRoute(),
  ui = { picker: false, time: false, nav: false },
  sectionMemory = new Map();
const sessionUI = new SessionWorkspace({
  config: () => config,
  context: () => ({ ...context(), patients }),
  render: () => render(),
  changed: (change) => refreshSessionChart(change),
  navigateSession: (id, section = "workflow") => {
    sectionMemory.clear();
    pins = [];
    navigate(
      {
        ...resetSelection(),
        session: id,
        section,
        windowEnd: "",
        cutoff: "",
        patient: id ? sessionUI.session?.patient : route.patient,
      },
      { load: true },
    );
  },
  openWorkflow: () => {
    switchSection("workflow");
    requestAnimationFrame(() =>
      document
        .querySelector(".authored-editor")
        ?.scrollIntoView({ block: "start" }),
    );
  },
});
let sessionRefresh = 0;
async function refreshSessionChart({ clock = false } = {}) {
  const id = route.session;
  if (!id || id !== sessionUI.session?.id) return;
  if (clock) {
    const generation = ++sessionRefresh;
    const next = await getJSON(
      "/api/session/chart?id=" + encodeURIComponent(id),
    );
    if (route.session !== id || generation !== sessionRefresh) return;
    if (next.session?.revision < sessionUI.session.revision) return;
    if (next.authored)
      sessionUI.setBundle({
        ...next.authored,
        session: next.session,
        disclaimer: next.disclaimer,
      });
    chart = next;
    index = buildChartIndex(chart);
    route.cutoff = chart.cutoff;
    history.replaceState(history.state, "", routeURL());
  }
  rememberScroll();
  render();
}
function readRoute() {
  const p = new URLSearchParams(location.hash.slice(1));
  const keys = [
    "section",
    "session",
    "patient",
    "cutoff",
    "record",
    "table",
    "q",
    "type",
    "range",
    "gridPage",
    "gridWidth",
    "view",
    "selected",
    "group",
    "version",
    "compare",
    "page",
    "sort",
    "windowEnd",
    "axis",
    "reviewAxis",
    "reviewCursor",
    "anchor",
    "reviewSeries",
    "reviewTypes",
    "reviewPage",
  ];
  const r = Object.fromEntries(keys.map((k) => [k, p.get(k) || ""]));
  if (![...sections.map((s) => s[0]), "search"].includes(r.section))
    r.section = "review";
  if (r.section === "timegrid") {
    r.gridPage = gridPage(r.gridPage).key;
    if (!GRID_SPANS.includes(Number(r.range))) r.range = String(gridPage(r.gridPage).span);
  } else if (!["6", "12", "24", "48", "72"].includes(r.range)) r.range = "12";
  return r;
}
function routeURL(overrides = {}) {
  const p = new URLSearchParams();
  Object.entries({ ...route, ...overrides }).forEach(([k, v]) => {
    if (v) p.set(k, v);
  });
  return "#" + p;
}
function rememberScroll() {
  history.replaceState(
    {
      ...history.state,
      scroll: window.scrollY,
      mainScroll: document.querySelector(".chart-main")?.scrollTop || 0,
      disclosures: [...app.querySelectorAll("details")].map((e) => e.open),
      disclosureIds: [...app.querySelectorAll("details[id][open], .tg-inspect[id][open]")].map(
        (e) => e.id,
      ),
      pinnedInspectorId: app.querySelector('.tg-inspect[data-pinned]')?.id || '',
      tables: [
        ...app.querySelectorAll(".table-scroll, .tv-matrix-viewport, .tg-viewport, .rx-viewport"),
      ].map((e) => [e.scrollLeft, e.scrollTop]),
      timeCursor: document.getElementById("tv-time-cursor")?.value ?? null,
      focusId: document.activeElement?.id || "",
    },
    "",
    location.href,
  );
}
function restoreControlFocus({ record, occurrence, id }) {
  if (record) {
    const matches = [
      ...app.querySelectorAll('[data-record="' + CSS.escape(record) + '"]'),
    ];
    const original = matches[occurrence];
    // Grid and record layouts number their populated cells differently. Restore
    // the source occurrence, including its inspector, rather than a disclosure ID.
    const inspector = original?.closest(".tg-inspect");
    if (inspector) {
      inspector.dispatchEvent(new CustomEvent("tg-restore", {
        bubbles: true, detail: { pinned: inspector.hasAttribute("data-pinned") || history.state?.pinnedInspectorId === inspector.id },
      }));
    }
    const target = original?.checkVisibility()
      ? original
      : matches.find((el) => el.checkVisibility());
    target?.focus({ preventScroll: true });
  } else if (id) document.getElementById(id)?.focus({ preventScroll: true });
}
function resetSelection() {
  return {
    record: "",
    table: "",
    q: "",
    type: "",
    view: "",
    selected: "",
    group: "",
    version: "",
    compare: "",
    page: "",
    sort: "",
    gridPage: "",
    gridWidth: "",
    anchor: "",
    reviewSeries: "",
    reviewTypes: "",
    reviewPage: "",
    reviewAxis: "",
    reviewCursor: "",
  };
}
function navigate(
  change,
  { replace = false, load = false, focus = "", preserveScroll = false } = {},
) {
  rememberScroll();
  const oldScroll = window.scrollY;
  history[replace ? "replaceState" : "pushState"](
    {
      scroll: preserveScroll ? oldScroll : 0,
      ...(preserveScroll
        ? { disclosureIds: history.state?.disclosureIds || [] }
        : {}),
    },
    "",
    routeURL(change),
  );
  route = readRoute();
  ui = { picker: false, time: false, nav: false };
  if (load) loadChart();
  else {
    render();
    window.scrollTo(0, preserveScroll ? oldScroll : 0);
    if (focus) document.getElementById(focus)?.focus({ preventScroll: true });
    else if (route.record) focusDetail();
    else
      document.getElementById("page-heading")?.focus({ preventScroll: true });
  }
}
function switchSection(section) {
  rememberScroll();
  sectionMemory.set(route.section, {
    ...route,
    viewState: { ...history.state },
    scroll: window.scrollY,
  });
  const saved = sectionMemory.get(section);
  const selection = saved
    ? Object.fromEntries(
        [
          "q",
          "type",
          "view",
          "selected",
          "group",
          "version",
          "compare",
          "page",
          "sort",
          "gridPage",
          "gridWidth",
          "anchor",
          "reviewSeries",
          "reviewTypes",
          "reviewPage",
          "reviewAxis",
          "reviewCursor",
        ].map((k) => [k, saved[k] || ""]),
      )
    : resetSelection();
  navigate(
    { ...selection, section, record: "", table: "", ...(section === "timegrid" ? { range: saved?.range || String(gridPage(selection.gridPage).span) } : {}) },
    { focus: section === "search" ? "chart-search-input" : "" },
  );
  if (saved) {
    history.replaceState(
      { ...saved.viewState, focusId: "", focusRecord: "" },
      "",
      location.href,
    );
    restoreView();
    window.scrollTo(0, saved.scroll || 0);
  }
}
function link(table, row, text = titleOf(row,table)) {
  return `<a class="record-link" data-route data-record="${esc(row.row_id)}" href="${esc(routeURL({ table, record: row.row_id }))}">${esc(text)}</a>`;
}
function sourceCells(r) {
  return `${badge(code(tableForRow(r),"status",r.status) ?? "Not supplied")}<span class="sub">Available ${esc(fmt(r.available_time))}</span>`;
}
function fieldValue(k, v, row = {}, tableName = tableForRow(row)) {
  if (v === null || v === undefined)
    return '<span class="muted">Not available in this view</span>';
  if (isTime(k)) return `${esc(fmt(v))}<span class="sub exact-time">${esc(v)}</span>`;
  const display = codedColumn(chart?.dictionary,tableName,k) ? code(tableName,k,v,row) : v;
  const raw = v === "" ? '"" (empty string)' : String(v);
  return typeof v === "string" && display !== v && display !== null
    ? `${esc(display)}<span class="sub">Raw: ${esc(raw)}</span>`
    : esc(raw);
}
function recordFields(r,tableName = tableForRow(r)) {
  return `<dl class="record-fields">${Object.entries(r)
    .map(
      ([k, v]) =>
        `<div class="${["text", "comment", "value_text", "susceptibilities", "coded_findings"].includes(k) ? "wide" : ""}"><dt>${esc(fieldLabel(chart?.dictionary,tableName,k,key=>labels[key] || human(key)))}</dt><dd>${fieldValue(k, v, r, tableName)}</dd></div>`,
    )
    .join("")}</dl>`;
}
function panel(title, body, aside = "") {
  return `<section class="panel"><header class="panel-head"><h2>${esc(title)}</h2>${aside}</header>${body}</section>`;
}
function table(headers, rows, caption) {
  return rows.length
    ? `<div class="table-scroll" tabindex="0" role="region" aria-label="${esc(caption)}"><table><caption class="sr-only">${esc(caption)}</caption><thead><tr>${headers.map((h) => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`
    : empty("No available records");
}
function genericTable(name, rows = data(name)) {
  return table(
    ["Record", "Event", "Source status", "Available"],
    rows.map(
      (r) =>
        `<tr><th scope="row">${link(name, r)}</th><td>${esc(fmt(r.event_time))}</td><td>${badge(code(tableForRow(r),"status",r.status,r))}</td><td>${esc(fmt(r.available_time))}</td></tr>`,
    ),
    tableLabel(name),
  );
}
function rangeControl() {
  const hours = route.section === "timegrid" ? GRID_SPANS : [6, 12, 24, 48, 72];
  return `<label class="control-label">Window<select id="time-window-select" name="range" aria-label="Time window">${hours.map((h) => `<option value="${h}" ${route.range === String(h) ? "selected" : ""}>${h > 72 ? `${h / 24} days` : `${h} hours`}</option>`).join("")}</select></label>`;
}
function searchControls(placeholder, types = [], range = false) {
  const [sourceTable,field] = route.section === "orders" ? ["orders","order_type"] : ["chart_events","item_key"];
  types=[...types].sort((a,b)=>compareColumnKeys(chart?.dictionary,sourceTable,field,a,b));
  return `<form id="filters" class="workspace-toolbar"><label class="inline-search">${icon("search")}<input name="q" aria-label="Search this section" type="search" value="${esc(route.q)}" placeholder="${esc(placeholder)}"><button class="icon-button" aria-label="Search" type="submit">${icon("arrow")}</button></label>${types.length ? `<label class="control-label">Type<select name="type" aria-label="Record type"><option value="">All types</option>${types.map((t) => `<option value="${esc(t)}" ${route.type === t ? "selected" : ""}>${esc(code(sourceTable,field,t))}</option>`).join("")}</select></label>` : ""}${range ? rangeControl() : ""}${route.q || route.type ? '<button type="button" class="text-button" data-clear>Reset</button>' : ""}</form>`;
}
function filtered(rows) {
  return rows.filter(
    (r) =>
      (!route.type ||
        [
          r.note_type,
          r.order_type,
          r.specimen_type,
          r.drug_key,
          r.category,
          r.item_key,
        ].includes(route.type)) &&
      matchesClinicalQuery(r, route.q, chart?.dictionary),
  );
}

function reviewWindow() {
  if (route.section === "timegrid") return gridWindow(chart, route);
  return resolveWindow(chart, {
    range: route.range,
    windowEnd: route.windowEnd,
  });
}
function windowStart() {
  return reviewWindow().start;
}
function windowEnd() {
  return reviewWindow().end;
}
function timeRows(rows) {
  return selectWindowRows(rows, reviewWindow());
}
function resolveRef(table, rowId) {
  return (
    index?.byRef.get(
      recordRefKey({ stayId: chart?.patient?.stay_id, table, rowId }),
    )?.row || null
  );
}
function isPinned(ref, rowId) {
  const table = typeof ref === "string" ? ref : ref.table;
  const id = rowId ?? ref.rowId;
  return pins.some((p) => p.table === table && p.rowId === id);
}
function togglePin(table, rowId, trigger = "") {
  if (typeof table === "object") {
    trigger = rowId || "";
    rowId = table.rowId;
    table = table.table;
  }
  trigger = typeof trigger === "string" ? trigger : trigger?.id || "";
  if (!resolveRef(table, rowId)) return;
  const present = isPinned(table, rowId);
  if (!present && pins.length >= 6) {
    document.getElementById("announcer").textContent =
      "Reading tray full. Remove a reference before adding another.";
    return;
  }
  rememberScroll();
  pins = present
    ? pins.filter((p) => p.table !== table || p.rowId !== rowId)
    : [...pins, { table, rowId }];
  const scroll = window.scrollY;
  render();
  window.scrollTo(0, scroll);
  document
    .getElementById(trigger || "keep-record")
    ?.focus({ preventScroll: true });
  document.getElementById("announcer").textContent = present
    ? "Reference removed from reading tray."
    : "Source reference added to reading tray.";
}
function clearPins() {
  pins = [];
  render();
}
function windowRibbon() {
  const w = reviewWindow();
  if (route.section === "timegrid") return `<section class="tg-window" aria-label="Chart review period"><strong title="${esc(fmt(w.start) + ' to ' + fmt(w.end) + ' UTC')}">${esc(w.start.slice(5, 16).replace('T', ' '))} → ${esc(w.end.slice(5, 16).replace('T', ' '))} UTC</strong><div class="window-actions"><button id="window-previous" class="secondary" data-window-shift="-1" aria-label="Previous time window">←</button><button id="window-jump" class="secondary" data-window-jump>Go to time</button><button id="window-next" class="secondary" data-window-shift="1" aria-label="Next time window" ${w.atCutoff ? "disabled" : ""}>→</button><button id="window-latest" class="text-button" data-window-latest ${w.atDefault ? "disabled" : ""}>Default</button></div>${w.adjustments.length ? '<span class="sr-only" role="status">Period adjusted to the available chart boundary.</span>' : ''}</section>`;
  return `<section class="window-ribbon" aria-label="Chart review period"><div><span class="eyebrow">Viewing ${route.section === "review" && route.reviewAxis === "available" ? "availability times" : "recorded events"}</span><strong>${esc(fmt(w.start))} → ${esc(fmt(w.end))} UTC</strong><small>Available by chart cutoff above · Current available versions</small></div><div class="window-actions"><button id="window-previous" class="secondary" data-window-shift="-1" aria-label="Previous time window">←</button><button id="window-jump" class="secondary" data-window-jump>Go to time</button><button id="window-next" class="secondary" data-window-shift="1" aria-label="Next time window" ${w.atCutoff ? "disabled" : ""}>→</button><button id="window-latest" class="text-button" data-window-latest ${w.atCutoff ? "disabled" : ""}>At cutoff</button></div>${w.adjustments.length ? `<p class="window-adjustment" role="status">${esc(w.adjustments.map((code) => ({ "invalid-range": "Unsupported duration; showing 12 hours.", "invalid-end": "Invalid period end; showing the window ending at the chart cutoff.", "future-end": "Period end limited to the chart cutoff." })[code] || "Period adjusted.").join(" "))}</p>` : ""}</section>`;
}
function trend(rows, key, sourceTable = route.table) {
  const values = rows
    .filter((r) => r.item_key === key && isNumber(r.value_num))
    .sort((a, b) => stamp(a.event_time) - stamp(b.event_time));
  if (!values.length) return empty("No numeric values");
  const mixed = new Set(values.map((r) => r.unit ?? null)).size > 1;
  return `<div class="linked-trend"><h3>${esc(titleOf(values[0]))} <span class="unit">${mixed ? "Mixed units" : esc(unitOf(values[0]) ?? "")}</span></h3>${mixed ? note("Different source units are listed separately; no combined scale is drawn.") : sparkline(values, { large: true })}<p class="sub">${observationCountLabel(distinctObservations(values).length,values.length)} · ${esc(fmt(values[0].event_time))} – ${esc(fmt(values.at(-1).event_time))}${mixed ? "" : " · Range " + esc(number(Math.min(...values.map((r) => r.value_num)))) + "–" + esc(number(Math.max(...values.map((r) => r.value_num)))) + " " + esc(unitOf(values[0]) ?? "")}</p><details><summary>Exact values and times (${values.length})</summary>${table(
    ["Event time", "Value", "Available"],
    values.map(
      (r) =>
        `<tr><td>${esc(fmt(r.event_time))}</td><td>${link(sourceTable, r, valueOf(r))}</td><td>${esc(fmt(r.available_time))}</td></tr>`,
    ),
    "Trend values",
  )}</details></div>`;
}
function sparkline(rows, { large = false } = {}) {
  const valid = distinctObservations(rows.filter((r) => isNumber(r.value_num))).map(group => group.row);
  if (!valid.length || new Set(valid.map((r) => r.unit ?? null)).size > 1)
    return '<span class="sub">Trend unavailable</span>';
  const times = valid.map((r) => stamp(r.event_time)),
    values = valid.map((r) => r.value_num),
    lo = Math.min(...values),
    hi = Math.max(...values),
    a = Math.min(...times),
    b = Math.max(...times);
  const points = valid.map((r) => [
    8 + ((stamp(r.event_time) - a) / (b - a || 1)) * 164,
    34 - ((r.value_num - lo) / (hi - lo || 1)) * 25,
  ]);
  return `<svg class="sparkline ${large ? "large" : ""}" viewBox="0 0 180 42" role="img" aria-label="${esc(titleOf(valid[0]))}: recorded samples, exact values available in source records">${points.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="2.2" fill="currentColor"/>`).join("")}</svg>`;
}
function recency(value) {
  const minutes = Math.max(
    0,
    Math.floor((stamp(chart.cutoff) - stamp(value)) / 60000),
  );
  if (!Number.isFinite(minutes)) return "Time unavailable";
  if (minutes === 0) return "At cutoff";
  return `${minutes >= 60 ? Math.floor(minutes / 60) + " h " : ""}${minutes % 60 ? (minutes % 60) + " min " : ""}before cutoff`;
}
function smallLink(section, text) {
  return `<button class="text-button" data-section="${section}">${esc(text)} ${icon("chevron")}</button>`;
}
function context() {
  return {
    chart,
    patients,
    index,
    pins,
    resolveRef,
    isPinned,
    togglePin,
    clearPins,
    clinicalRecord: (row, table) => clinicalDetail(row, table, false),
    windowEnd,
    reviewWindow,
    icon,
    route,
    config,
    section: route.section,
    compact: matchMedia("(max-width:700px)").matches,
    data,
    active,
    esc,
    fmt,
    number,
    human: pretty,
    code,
    unitOf,
    itemNumber,
    stamp,
    isNumber,
    badge,
    note,
    empty,
    panel,
    table,
    link,
    titleOf,
    valueOf,
    sourceCells,
    navigate,
    trend,
    rangeControl,
    windowControl: windowRibbon,
    reading,
    searchControls,
    filtered,
    windowStart,
    timeRows,
    genericTable,
    recordFields,
  };
}

function sectionButton([id, label, name], mobile = false) {
  return `<button class="${mobile ? "bottom-item" : "nav-item"} ${route.section === id ? "selected" : ""}" data-section="${id}" ${route.section === id ? 'aria-current="page"' : ""}>${icon(name)}<span>${esc(mobile ? { review: "Review", overview: "Home", vitals: "Vitals", labs: "Labs" }[id] || label : label)}</span></button>`;
}
function encounterStatus() {
  const discharge = chart?.patient?.discharge;
  if (!discharge) return "";
  return `<div class="encounter-status" role="status"><strong>Recorded discharge: ${esc(code("discharges","discharge_status",discharge.discharge_status,discharge))}</strong> · Event ${esc(fmt(discharge.event_time))} · Available ${esc(fmt(discharge.available_time))} UTC</div>`;
}
function sourceHistory(row, tableName) {
  const rows = tableName === "allergies"
    ? (index?.historyByTable.get(tableName) || []).map(entry => entry.row)
    : availableSourceRows(chart, tableName),
    ids = new Set([row.row_id]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const r of rows) {
      if (
        ids.has(r.row_id) &&
        r.supersedes_row_id &&
        !ids.has(r.supersedes_row_id)
      ) {
        ids.add(r.supersedes_row_id);
        changed = true;
      }
      if (
        r.supersedes_row_id &&
        ids.has(r.supersedes_row_id) &&
        !ids.has(r.row_id)
      ) {
        ids.add(r.row_id);
        changed = true;
      }
    }
  }
  const linked = rows
    .filter((r) => ids.has(r.row_id))
    .sort((a, b) => stamp(a.available_time) - stamp(b.available_time));
  if (
    linked.length < 2 &&
    !["cancelled", "entered_in_error"].includes(row.status) &&
    row.clinical_status !== "resolved"
  )
    return "";
  return `<details class="source-history"><summary>Available source history · ${linked.length} records</summary><p class="sub">Only explicit source relationships connect versions. Lifecycle changes are distinct from error correction.</p><div class="source-history-list">${linked
    .map((r) => {
      const life = chart.lifecycle?.find(
        (e) => e.table === tableName && e.row_id === r.row_id,
      );
      return `<div class="source-history-item">${badge(life ? human(life.kind) : r.superseded ? "Superseded source" : "Available source")}${link(tableName, r, titleOf(r))}<small>${esc(code(tableForRow(r),"status",r.status,r))} · Available ${esc(fmt(r.available_time))}</small><p>${esc(r.value_num != null || r.value_text ? valueOf(r) : r.volume_ml != null ? r.volume_ml + " mL" : code("conditions","clinical_status",r.clinical_status,r) || r.text || titleOf(r))}</p></div>`;
    })
    .join("")}</div></details>`;
}
function placePatientIdentity() {
  const identity = app.querySelector('.patient-switch');
  const slot = matchMedia('(min-width:901px)').matches
    ? app.querySelector('.patient-identity-slot') : app.querySelector('.patient-context');
  if (!identity || !slot || identity.parentElement === slot) return;
  const focused = identity.contains(document.activeElement) ? document.activeElement : null;
  slot.prepend(identity);
  focused?.focus({ preventScroll: true });
}
window.addEventListener('resize', placePatientIdentity);
function patientContext() {
  const p = chart?.patient;
  return `<div class="patient-context"><button class="patient-switch" data-picker ${route.session ? "disabled" : ""} title="Choose patient"><span class="patient-avatar" aria-hidden="true">${icon("person")}</span><span><strong>${esc(p?.identity?.name || "Select patient")}</strong><small>${p?.age_years == null ? "Age unavailable" : esc(p.age_years) + " years"} · ${esc(p?.sex ? code("patients","sex",p.sex) : "Sex unavailable")} <span class="desktop-context">· Fictional display identity</span></small></span>${icon("chevron")}</button><div class="encounter-context"><span>Encounter <b>${esc(p?.stay_id || "—")}</b></span><small>Admitted ${esc(p?.admit_time ? fmt(p.admit_time) : "not available")}</small></div><div class="header-actions"><button id="header-tray" class="tray-count" data-section="tray" aria-label="Reading tray, ${pins.length} references">${icon("list")}<span>${pins.length}</span></button><button class="icon-button mobile-search" data-section="search" aria-label="Search chart">${icon("search")}</button><button class="header-search" data-section="search">${icon("search")}<span>Search this chart</span><kbd>/</kbd></button><button class="cutoff-button" data-time ${config?.mode === "fixed" || route.session ? "disabled" : ""} title="Change chart cutoff"><span>${icon("clock")}<b>${esc(chart ? fmt(chart.cutoff, true) : "—")} UTC</b></span><small>${chart?.cutoff?.slice(0, 10) || "Review cutoff"}${config?.mode === "fixed" ? " · Fixed" : ""}</small></button></div></div>`;
}
function dictionaryNotice() {
  const message = dictionaryMessage(chart?.dictionary);
  return message ? `<p class="dictionary-notice" role="note">${esc(message)}</p>` : "";
}
function renderShell() {
  return `<div class="chart-shell ${["timegrid", "results", "intake", "cultures", "recent"].includes(route.section) ? "time-grid-shell" : ""} ${route.record ? "with-detail" : ""} ${reading ? "reading-mode" : ""}"><aside class="sidebar"><a class="brand" href="${esc(routeURL({ section: "review", ...resetSelection() }))}" data-route>${brand.sidebar}</a>${renderPatientBar(context())}<div class="nav-group-label">PATIENT CHART</div><nav aria-label="Chart sections">${sections.filter(s => !["labs", "micro", "fluids", "recent"].includes(s[0])).map((s) => sectionButton(s)).join("")}<button class="nav-item" data-more>More chart views</button></nav><div class="sidebar-footer"><span class="status-dot"></span> ${route.session ? "Local authored session" : "Source review"}<small>Independent chart interface<br>All timestamps UTC</small></div></aside><div class="workspace"><header class="chart-header">${patientContext()}<div class="safety-line">${brand.header}${headerDisclaimer(brand.title, config?.disclaimer)}<span>${(chart?.demo ?? config?.demo) ? "Dummy records · cohort not connected" : "Patient-visible source"} <i>·</i> ${config?.mode === "fixed" ? "Fixed viewing boundary" : "Review mode"}</span></div>${chart?.patient ? `<div class="mobile-allergies" aria-label="Drug allergy status"><strong>Allergies</strong><div class="patient-allergies">${renderAllergyStatus(context())}</div></div>` : ""}${encounterStatus()}</header>${readingContext()}${dictionaryNotice()}${sessionUI.banner()}<main id="main" class="chart-main" tabindex="-1" aria-busy="${loading}">${mainContent()}</main></div><nav class="bottom-nav" aria-label="Mobile chart navigation">${[
    "review",
    "vitals",
    "labs",
    "notes",
  ]
    .map((id) =>
      sectionButton(
        sections.find((s) => s[0] === id),
        true,
      ),
    )
    .join(
      "",
    )}<button class="bottom-item ${!["review", "vitals", "labs", "notes"].includes(route.section) ? "selected" : ""}" data-more aria-label="More chart sections">${icon("more")}<span>More</span></button></nav></div>${route.record && !loading && !error ? recordDrawer() : ""}${dialogs()}`;
}
const descriptions = {
  timegrid: "Organ pages, recorded values and medicine intervals on a shared UTC grid.",
  review: "Observations, results and source events on one time window.",
  tray: "Compare source records kept during this chart review.",
  overview: "Recorded information at your selected cutoff.",
  vitals: "Aligned observations and linked trends.",
  labs: "Compare results across collection times.",
  micro: "Specimens, staged reports and recorded medicines.",
  orders: "Read-only requests and linked results.",
  imaging: "Requests and available report text.",
  notes: "Browse documentation and its available versions.",
  devices: "Recorded start and end intervals, with source limitations visible.",
  medicines: "Recorded administrations across time.",
  medicationchart: "Current medication orders and stopped-order history.",
  fluids: "Recorded interval volumes and partial balance.",
  timeline: "The chart over time.",
  details: "Patient and encounter source information.",
  search: "Search records available in this chart.",
};
function mainContent() {
  if (!loading && route.section === "sessions")
    return sessionUI.renderSessions({ ...context(), patients });
  if (!loading && route.section === "workflow" && !error)
    return sessionUI.renderWorkflow();
  if (error)
    return `<section class="error" role="alert"><h2>Unable to open this chart</h2><p>${esc(error)}</p><button data-retry>Try again</button></section>`;
  if (loading)
    return `<div class="loading" role="status"><div class="skeleton"></div><p>Loading the chart at the selected cutoff…</p></div>`;
  if (!chart)
    return empty(
      "No patient available",
      "No admission is available at this cutoff.",
    );
  const title =
    sections.find((s) => s[0] === route.section)?.[1] || "Chart search";
  const views = {
    review: () => renderReviewWorkspace(context()),
    tray: () => renderReviewTray(context()),
    overview,
    orders,
    devices,
    details,
    search: chartSearch,
  };
  const body =
    renderPatientView(context()) ??
    renderTimeView(route.section, context()) ??
    renderDocumentView(route.section, context()) ??
    (views[route.section] || overview)();
  if (["timegrid", "results", "intake", "cultures", "recent"].includes(route.section)) return `<h1 id="page-heading" class="sr-only" tabindex="-1">${esc(title)}</h1><span class="page-cutoff sr-only">As of ${esc(fmt(chart.cutoff))} UTC</span>${sourceDestinationBanner()}${body}`;
  return `<div class="page-heading"><div><h1 id="page-heading" tabindex="-1">${esc(title)}</h1><p>${esc(descriptions[route.section] || "")}</p></div><span class="page-cutoff">As of ${esc(fmt(chart.cutoff))} UTC</span><button class="text-button reading-toggle" data-reading>${reading ? "Exit reading view" : "Focus reading"}</button></div>${["review", "overview", "timegrid", "medicationchart", "vitals", "labs", "medicines", "fluids"].includes(route.section) ? windowRibbon() : ""}${sourceDestinationBanner()}${route.section === "notes" ? sessionUI.sourcePanel("note") : route.section === "orders" ? sessionUI.sourcePanel("diagnostic_order") : route.section === "medicines" ? sessionUI.sourcePanel("medication_order") : route.section === "timeline" ? sessionUI.timeline() : ""}${body}`;
}
function overview() {
  const observations = timeRows(active("chart_events")),
    keys = [...new Set(observations.map((r) => r.item_key))],
    priority = [
      "heart_rate",
      "hr",
      "map",
      "spo2",
      "respiratory_rate",
      "temperature",
      "fio2",
      "peep",
      "gcs",
    ];
  keys.sort(
    (a, b) => realDictionary(chart.dictionary) ? compareKeys(chart.dictionary,"items",a,b) :
      (priority.includes(a) ? priority.indexOf(a) : 100) -
      (priority.includes(b) ? priority.indexOf(b) : 100),
  );
  const chosen = keys.slice(0, 8);
  const observed = chosen.map((key) => {
    const rows = observations.filter((r) => r.item_key === key),
      selected = observationCandidates(rows),
      latest = selected.groups[0]?.row;
    if (!latest) return "";
    return `<article class="observation-tile"><div class="tile-heading"><strong>${esc(titleOf(latest,"chart_events"))}</strong></div>${observationCandidateMarkup(context(),"chart_events",selected)}${sparkline(rows)}</article>`;
  });
  const latestLabs = new Map();
  for (const row of timeRows(active("lab_results"))) {
    const key = JSON.stringify([row.item_key,row.unit]);
    if (!latestLabs.has(key)) latestLabs.set(key,[]);
    latestLabs.get(key).push(row);
  }
  const labs = [...latestLabs.values()].slice(0, 10).map(rows => observationCandidates(rows)),
    notes = timeRows(active("notes"))
      .slice()
      .sort((a, b) => stamp(b.available_time) - stamp(a.available_time))
      .slice(0, 3),
    overlappingMeds = medicationWindowRows(
      active("medication_administrations"),
      windowStart(),
      windowEnd(),
    ),
    meds = overlappingMeds.slice(-5).reverse(),
    fluids = documentedFluidBalance(data("fluid_io"), reviewWindow());
  return `<div class="workspace-toolbar overview-toolbar">${rangeControl()}<span class="sub">Selected window · no generated clinical summary</span></div><p class="overview-coverage">Showing ${chosen.length} of ${keys.length} observation types · ${labs.length} of ${latestLabs.size} latest analyte/unit groups · ${notes.length} of ${timeRows(active("notes")).length} notes · ${meds.length} of ${overlappingMeds.length} administration records in this window.</p><div class="observation-grid">${observed.join("") || empty("No observations in this window")}</div><div class="overview-columns"><div>${panel(
    "Laboratory · latest in window",
    table(
      ["Test", "Latest recorded observations"],
      labs.map((selection) => {
        const row = selection.groups[0].row;
        return `<tr><th scope="row">${esc(titleOf(row,"lab_results"))}</th><td>${observationCandidateMarkup(context(),"lab_results",selection)}</td></tr>`;
      }),
      "Latest available laboratory values",
    ),
    smallLink("labs", "Compare results"),
  )}${panel("Documentation · events in window", `<div class="document-summary">${notes.map((r) => `<a class="summary-note" href="${esc(routeURL({ section: "notes", selected: r.row_id, record: "", table: "", q: "", type: "" }))}" data-route><div><strong>${esc(code("notes","note_type",r.note_type,r))}</strong><time>${esc(fmt(r.available_time, true))}</time></div><p>${esc((r.text || "").slice(0, 160))}${(r.text || "").length > 160 ? "…" : ""}</p><small>${esc(code("notes","author_role",r.author_role,r))} · ${esc(code(tableForRow(r),"status",r.status,r))}</small></a>`).join("") || empty("No documentation available")}</div>`, smallLink("notes", "Read notes"))}</div><div>${panel("Fluid balance · selected window", `<div class="balance-strip"><div><span>Recorded in</span><strong>${fluids.intake === null ? "—" : number(fluids.intake)}<small> mL</small></strong></div><div><span>Recorded out</span><strong>${fluids.output === null ? "—" : number(fluids.output)}<small> mL</small></strong></div><div><span>Documented difference</span><strong>${fluids.balance === null ? "—" : number(fluids.balance)}<small> mL</small></strong></div></div><p class="inline-caveat">Partial documented amounts · missing is not zero</p>`, smallLink("fluids", "Contributors"))}${panel("Recorded administrations", `<div class="compact-record-list">${meds.map((r) => `<div>${link("medication_administrations", r)}<span>${esc(code("medication_administrations","route",r.route,r) ?? "—")}</span><strong>${esc(displayMedication(chart?.dictionary,r,number))}</strong><time>${esc(fmt(r.event_time, true))}</time></div>`).join("") || empty("No administrations in this window")}</div>`, smallLink("medicines", "Time view"))}${panel(
    "Chart context",
    `<dl class="context-grid"><div><dt>Recorded conditions</dt><dd>${
      active("conditions")
        .map(
          (r) =>
            link("conditions", r) +
            " " +
            badge(code("conditions","clinical_status",r.clinical_status,r) ?? "Status unavailable"),
        )
        .join(" · ") || "Not supplied"
    }</dd></div><div><dt>Allergies</dt><dd class="overview-allergies">${renderAllergyStatus(context())}</dd></div><div><dt>Microbiology</dt><dd>${data("micro_results").length} available report records ${smallLink("micro", "Open")}</dd></div></dl>`,
    smallLink("details", "Patient details"),
  )}</div></div>`;
}
function orders() {
  const rows = filtered(data("orders")).sort(
    (a, b) => stamp(b.event_time) - stamp(a.event_time),
  );
  return `${searchControls("Find an order or specimen", [...new Set(data("orders").map((r) => r.order_type))])}${panel(
    "Request register",
    table(
      [
        "Request / category",
        "Requested",
        "Collection",
        "Result time",
        "Source status",
        "Linked results",
      ],
      rows.map((r) => {
        const links = data("lab_results")
          .filter(
            (x) => chart.joins?.labs?.[x.row_id]?.order_row_id === r.row_id,
          )
          .map((x) => link("lab_results", x, titleOf(x)));
        links.push(
          ...data("imaging_reports")
            .filter(
              (x) =>
                chart.joins?.imaging?.[x.row_id]?.order_row_id === r.row_id,
            )
            .map((x) => link("imaging_reports", x, titleOf(x))),
        );
        links.push(
          ...data("micro_results")
            .filter((x) => r.specimen_id && x.specimen_id === r.specimen_id)
            .map((x) =>
              link("micro_results", x, "Specimen context · " + titleOf(x)),
            ),
        );
        return `<tr><th scope="row">${link("orders", r)}<span class="sub">${esc(code("orders","order_type",r.order_type,r))}</span></th><td>${esc(fmt(r.event_time))}</td><td>${esc(fmt(r.collect_time))}</td><td>${esc(fmt(r.result_time))}</td><td>${badge(code(tableForRow(r),"status",r.status,r))}</td><td>${links.join("<br>") || '<span class="muted">No verified link</span>'}</td></tr>`;
      }),
      "Existing requests",
    ),
  )}<details class="source-limitations"><summary>About order status and available links</summary>${note("Source row status does not establish completed care. Laboratory links require an unambiguous specimen/panel relationship. Imaging uses the validated exact collection/event and result/availability timestamp pair within this stay; ambiguous matches remain unlinked. Microbiology shares specimen context without a guessed one-to-one pairing. Current prescriptions are in Medication chart. Givings, holds and missed doses are in the time grid’s All medicines page.")}</details>`;
}
function devices() {
  return `<p class="inline-caveat">Source start/end intervals describe recorded placement or procedure spans. An unavailable end is unknown; an end at discharge does not establish physical removal.</p>${panel(
    "Recorded devices and procedures",
    table(
      [
        "Procedure / device",
        "Recorded start",
        "Recorded end",
        "Interval context",
        "Record status",
      ],
      data("procedures").slice().sort((a,b)=>compareColumnKeys(chart?.dictionary,"procedures","procedure_key",a.procedure_key,b.procedure_key)||stamp(a.event_time)-stamp(b.event_time)).map(
        (r) =>
          `<tr><th scope="row">${link("procedures", r)}${procedureSide(r) ? ` <span class="procedure-side">(${esc(procedureSide(r))})</span>` : ""}</th><td>${esc(fmt(r.start_time))}</td><td>${r.end_time ? esc(fmt(r.end_time)) : "End not available"}</td><td>${r.end_time && chart.patient.discharge && stamp(r.end_time) === stamp(chart.patient.discharge.event_time) ? "Ends at recorded discharge; removal not established" : r.end_time ? "Source-recorded interval ended; removal not established" : "No available end; current presence not established"}</td><td>${badge(code(tableForRow(r),"status",r.status,r))}</td></tr>`,
      ),
      "Recorded procedures",
    ),
  )}${panel(
    "Procedure documentation",
    genericTable(
      "notes",
      data("notes").filter((r) => r.note_type === "procedure"),
    ),
  )}${panel(
    "Available oxygen and ventilation context",
    genericTable(
      "chart_events",
      timeRows(active("chart_events")).filter((r) =>
        ["oxygen_device", "o2_device", "vent_mode", "ventilator_mode"].includes(
          r.item_key,
        ),
      ),
    ),
  )}<details class="source-limitations"><summary>Source limitations</summary>${note("No insertion site or physical removal event is inferred. Ventilation context uses recorded oxygen-device and ventilator-mode observations. Procedure notes are listed by type; the source does not establish a procedure-note relationship.")}</details>`;
}
function details() {
  const allergyCapability = chart.capabilities?.allergies === false
    ? "Allergy records are not supplied by this source."
    : "Allergy status is shown as recorded at the viewing time.";
  return `<div class="patient-details-grid">${panel("Patient source record", data("patients").map(row => recordFields(row)).join("") || empty("Demographics not supplied"))}${panel("Encounter", data("admissions").map(row => recordFields(row)).join("") || empty("Admission unavailable"))}${panel("Drug allergy status", `<div class="details-allergies">${renderAllergyStatus(context())}</div>`)}${panel("Recorded conditions", genericTable("conditions"))}${panel("Discharge records", data("discharges").map(row => recordFields(row)).join("") || empty("No discharge record available", "This does not establish admission status."))}</div><details class="source-limitations"><summary>Fictional identity and source capabilities</summary><p class="inline-caveat">Names are deterministic display identities. No clinical demographics, contact details or national identifiers are added. ${allergyCapability}</p><ul>${(chart.limitations || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ul></details>`;
}
function highlight(text, query) {
  const tokens = query
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 10)
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!tokens.length) return esc(text);
  const re = new RegExp("(" + tokens.join("|") + ")", "ig");
  return String(text)
    .split(re)
    .map((s, i) => (i % 2 ? `<mark>${esc(s)}</mark>` : esc(s)))
    .join("");
}
function chartSearch() {
  const page = Math.max(1, Number(route.page) || 1),
    result = searchChart(chart, route.q, {
      table: route.type,
      limit: 40,
      offset: (page - 1) * 40,
    });
  return `<form id="chart-search-form" class="chart-search-form"><label class="inline-search">${icon("search")}<input id="chart-search-input" type="search" aria-label="Search this chart" name="q" value="${esc(route.q)}" placeholder="Search notes, results, medicines, orders…" maxlength="200" autocomplete="off"><button type="submit">Search</button></label></form>${!route.q ? `<div class="search-start"><h2>Find information across the available chart</h2><p>Search clinical text, names and observations. All terms must match a word; terms of three or more characters also match word prefixes. Short and numeric terms match whole words. Results use the selected patient and cutoff.</p><span class="sub">Press / anywhere to search. Press Escape to close record detail.</span></div>` : `<div class="search-workbench"><aside class="search-facets"><h2>Record type</h2><button data-search-type="" aria-pressed="${!route.type}">All records <span>${result.facets.reduce((s, f) => s + f.count, 0)}</span></button>${result.facets.map((f) => `<button data-search-type="${esc(f.table)}" aria-pressed="${route.type === f.table}">${esc(tableLabel(f.table))}<span>${f.count}</span></button>`).join("")}</aside><section class="search-results" aria-label="Chart search results"><div class="result-count">${result.total} matching records · available by ${esc(fmt(chart.cutoff))} UTC</div>${result.hits.map((hit) => `<article class="search-result"><div><span class="sub">${esc(tableLabel(hit.table))}</span>${link(hit.table, hit.row, hit.title)}</div><p>${highlight(hit.excerpt, route.q)}</p><div class="search-result-meta"><span>Event ${esc(fmt(hit.row.event_time))}</span><span>Available ${esc(fmt(hit.row.available_time))}</span>${badge(code(hit.table,"status",hit.row.status,hit.row))}</div></article>`).join("") || empty("No matching records", "Try a different source term or remove the type filter.")}<div class="pagination"><button class="secondary" data-search-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>Previous</button><span>Page ${page} · ${result.total} results</span><button class="secondary" data-search-page="${page + 1}" ${page * 40 >= result.total ? "disabled" : ""}>Next</button></div></section></div>`}`;
}

function selectedRecord() {
  return resolveRef(route.table, route.record);
}
function clinicalDetail(r, sourceTable = route.table, includeTrend = true) {
  let body = "";
  if (["chart_events", "lab_results"].includes(sourceTable)) {
    body = `<div class="drawer-value">${esc(valueOf(r))}</div>${r.abnormal_flag ? badge("Source flag: " + code("lab_results","abnormal_flag",r.abnormal_flag,r), "amber") : ""}${r.ref_low != null || r.ref_high != null ? `<p class="sub">Source reference: ${esc(itemReferenceRange(chart.dictionary, r, number))} ${esc(unitOf(r) ?? "")}</p>` : ""}${r.comment ? `<p class="record-text">${esc(r.comment)}</p>` : ""}${includeTrend ? trend(active(sourceTable), r.item_key, sourceTable) : ""}`;
  } else if (sourceTable === "notes" || sourceTable === "imaging_reports") {
    body = `<p class="record-text">${highlight(r.text || "No text supplied", route.q)}</p>`;
  } else if (sourceTable === "medication_administrations") {
    body = `<div class="drawer-value">${esc(displayMedication(chart?.dictionary,r,number))}</div><dl class="clinical-fields">${["rate", "rate_unit", "dose", "dose_unit", "route", "weight_used_kg", "start_time", "end_time", "due_time", "prescription_id"].map((k) => {
      const name = codedColumn(chart?.dictionary, sourceTable, k)?.name;
      const heading = typeof name === "string" && name.trim() ? name : labels[k] || human(k);
      return `<div><dt>${esc(heading)}</dt><dd>${fieldValue(k, r[k], r, sourceTable)}</dd></div>`;
    }).join("")}</dl><p class="inline-caveat">Recorded administration. An explicit prescription link is shown when available. A due time shows once it has passed; missed doses are separate records in the time grid’s All medicines page.</p>`;
  } else if (sourceTable === "fluid_io") {
    body = `<div class="drawer-value">${esc(number(r.volume_ml))} <small>mL</small></div><p>${esc(code("fluid_io","direction",r.direction,r))} · ${esc(code("fluid_io","category",r.category,r))}</p><p class="sub">Interval ${esc(fmt(r.period_start))} → ${esc(fmt(r.event_time))}</p>`;
  } else if (sourceTable === "micro_results") {
    body = `<h3>${esc(code("micro_results","specimen_type",r.specimen_type,r))} · ${esc(code("micro_results","stage",r.stage,r))}</h3><p class="record-text">${highlight(r.value_text || "", route.q)}</p>${r.organism_key && !isNoGrowth(r.organism_key) ? `<h4>Recorded organism</h4><p>${esc(code("micro_results","organism_key",r.organism_key,r))}</p>` : ""}${r.susceptibilities ? `<h4>Reported susceptibility</h4><p class="record-text">${esc(code("micro_results","susceptibilities",r.susceptibilities,r))}</p>` : ""}`;
  }
  return body || `<p>${esc(titleOf(r))}</p>${recordFields(r)}`;
}
function recordDrawer() {
  const r = selectedRecord(),
    mobile = matchMedia("(max-width: 1199px)").matches,
    destination = destinations[route.table];
  return `<dialog id="record-dialog" class="record-drawer" aria-labelledby="detail-title" ${mobile ? 'aria-modal="true"' : ""}><header class="drawer-header"><div><span class="eyebrow">${esc(tableLabel(route.table) || "Record")}</span><h2 id="detail-title">${esc(r ? titleOf(r) : "Record unavailable")}</h2></div><button id="close-detail" class="icon-button" data-close aria-label="Close record detail">${icon("close")}</button></header><div class="drawer-patient">${esc(chart.patient.identity?.name)} · ${esc(chart.patient.stay_id)}<small>Cutoff ${esc(fmt(chart.cutoff))} UTC</small></div><div class="drawer-body">${r ? `<div class="record-timing"><span><b>Event</b>${esc(fmt(r.event_time))}</span><span><b>Available</b>${esc(fmt(r.available_time))}</span>${badge(code(tableForRow(r),"status",r.status,r))}</div>${clinicalDetail(r)}${r.specimen_id && r.order_type !== "imaging" ? relatedSpecimen(r) : ""}${sourceHistory(r, route.table)}<details class="source-record"><summary>Source fields & provenance</summary>${recordFields(r)}</details>` : empty("Record unavailable", "This record is not available for this patient and cutoff.")}</div><footer class="drawer-footer">${r ? `<button id="keep-record" class="secondary" data-pin-current aria-pressed="${isPinned(route.table, route.record)}">${isPinned(route.table, route.record) ? "Remove from tray" : "Keep in tray"}</button>${destination ? `<button class="secondary" data-open-section>Open ${esc(sections.find((s) => s[0] === destination)?.[1] || "section")}</button>` : ""}` : ""}<button class="text-button" data-close>Back to chart</button></footer></dialog>`;
}
function relatedSpecimen(r) {
  const entries = index?.bySpecimen.get(r.specimen_id) || [];
  const requests = entries.filter((e) => e.table === "orders"),
    results = entries.filter((e) => e.table !== "orders");
  return `<details class="related-records"><summary>Specimen context · ${requests.length} requests, ${results.length} result records</summary><p class="sub">Specimen ${esc(r.specimen_id)} · Linked only by the supplied identifier. ${results.length ? "No one-to-one request/result pairing is assumed." : "No linked result is available at this cutoff."}</p>${table(
    ["Source record", "Recorded event", "Available", "Status"],
    entries.map(
      ({ table: t, row }) =>
        `<tr><th scope="row">${link(t, row, tableLabel(t) + " · " + titleOf(row,t))}${row.row_id === r.row_id ? '<span class="sub">Selected source</span>' : ""}</th><td>${esc(fmt(row.event_time))}${row.collect_time ? `<span class="sub">Collection ${esc(fmt(row.collect_time))}</span>` : ""}${row.result_time ? `<span class="sub">Result ${esc(fmt(row.result_time))}</span>` : ""}${row.cancelled_time ? `<span class="sub">Cancellation ${esc(fmt(row.cancelled_time))}</span>` : ""}</td><td>${esc(fmt(row.available_time))}</td><td>${badge(code(t,"status",row.status,row))}</td></tr>`,
    ),
    "Supplied specimen relationships",
  )}</details>`;
}
function shiftCutoff(milliseconds) {
  const fraction = route.cutoff.match(/\.(\d+)Z$/)?.[1];
  const moved = new Date(stamp(route.cutoff) + milliseconds).toISOString();
  return fraction ? moved.replace(/\.\d{3}Z$/, "." + fraction + "Z") : moved;
}
function readingContext() {
  return `<div class="reading-context"><div><strong>${esc(chart?.patient?.identity?.name || "Patient chart")}</strong><span>${esc(chart?.patient?.stay_id || "")} · Cutoff ${esc(chart ? fmt(chart.cutoff) : "—")} UTC</span></div><button id="reading-controls" class="secondary" data-more>Chart controls</button>${reading ? '<button class="text-button" data-reading>Exit reading view</button>' : ""}</div>`;
}
function dialogs() {
  return `<dialog id="patient-dialog" class="utility-dialog" aria-labelledby="patient-dialog-title"><header><h2 id="patient-dialog-title">Choose patient</h2><button class="icon-button" data-dismiss aria-label="Close patient selection">${icon("close")}</button></header><p class="sub">${config?.mode === "fixed" ? "Admissions available within the fixed viewing boundary." : "Each stay opens at its own last available source record."}</p><label class="standalone-label">Patient<select id="patient-select" aria-label="Patient selection"><option value="">Select patient</option>${patients.map((p) => `<option value="${esc(p.stay_id)}" ${p.stay_id === route.patient ? "selected" : ""}>${esc(p.identity?.name || p.stay_id)} · ${esc(p.stay_id)}</option>`).join("")}</select></label></dialog><dialog id="time-dialog" class="utility-dialog" aria-labelledby="time-dialog-title"><header><h2 id="time-dialog-title">Chart availability cutoff</h2><button class="icon-button" data-dismiss aria-label="Close cutoff settings">${icon("close")}</button></header><p>Chart observations and documents are filtered by this cutoff. In review mode, source review can access the full stay, and session metadata includes its end-of-record replay ceiling. The replay clock is not an access boundary. Fixed mode enforces the launch boundary. All times are UTC.</p><p class="sub">Current boundary: <code class="exact-cutoff">${esc(route.cutoff)}</code></p><form id="cutoff-form"><label class="standalone-label">Chart cutoff in UTC<input id="cutoff-input" type="datetime-local" step="0.001" value="${esc((route.cutoff || "").replace(/Z$/, "").slice(0, 23))}" required ${config?.mode === "fixed" || route.session ? "disabled" : ""}></label><button type="submit" ${config?.mode === "fixed" || route.session ? "disabled" : ""}>Apply cutoff</button></form><div class="time-shortcuts"><button class="secondary" data-shift="-3600000" ${config?.mode === "fixed" || route.session ? "disabled" : ""}>−1 hour</button><button class="secondary" data-shift="3600000" ${config?.mode === "fixed" || route.session ? "disabled" : ""}>+1 hour</button></div><p class="sub">Event time and information availability are recorded separately.</p></dialog><dialog id="nav-dialog" class="utility-dialog mobile-menu" aria-label="All chart sections"><header><h2>Chart sections</h2><button class="icon-button" data-dismiss aria-label="Close sections">${icon("close")}</button></header><div class="reading-commands"><button class="secondary" data-picker ${route.session ? "disabled" : ""}>Choose patient</button><button class="secondary" data-time ${config?.mode === "fixed" || route.session ? "disabled" : ""}>Chart cutoff</button><button class="secondary" data-section="search">Search chart</button></div><nav aria-label="All sections">${sections.map((s) => sectionButton(s)).join("")}<button class="nav-item" data-section="search">${icon("search")}Chart search</button></nav></dialog><dialog id="window-dialog" class="utility-dialog" aria-labelledby="window-dialog-title"><header><h2 id="window-dialog-title">View another period</h2><button class="icon-button" data-dismiss aria-label="Close review period">${icon("close")}</button></header><p>Move the viewing window within the information already available. The chart cutoff stays ${esc(chart ? fmt(chart.cutoff) : "—")} UTC.</p><form id="window-form"><label class="standalone-label">Window ends at (UTC)<input id="window-end-input" type="datetime-local" step="0.001" value="${esc(chart ? windowEnd().replace(/Z$/, "").slice(0, 23) : "")}" max="${esc(chart?.cutoff?.replace(/Z$/, "").slice(0, 23) || "")}" required></label><button type="submit">View period</button></form></dialog>`;
}
function focusDetail() {
  document.getElementById("close-detail")?.focus({ preventScroll: true });
  const match = app.querySelector(".record-drawer .record-text mark");
  if (match) match.scrollIntoView({ block: "center" });
}
function restoreView() {
  const slider = document.getElementById("tv-time-cursor");
  if (slider && history.state?.timeCursor != null) {
    slider.value = history.state.timeCursor;
    slider.dispatchEvent(new Event("input", { bubbles: true }));
  }
  app.querySelectorAll("details").forEach((el, i) => {
    if (
      history.state?.disclosures?.[i] ||
      (el.id && history.state?.disclosureIds?.includes(el.id))
    )
      el.open = true;
  });
  // Restore the source cell's pane before reopening its inspector. A MAR
  // rerender otherwise starts at the newest/rightmost time and can leave the
  // giving offscreen, where the popover cannot reopen to receive link focus.
  app
    .querySelectorAll(".table-scroll, .tv-matrix-viewport, .tg-viewport, .rx-viewport")
    .forEach((el, i) => {
      const p = history.state?.tables?.[i];
      if (p) {
        el.scrollLeft = p[0];
        el.scrollTop = p[1];
      }
    });
  app.querySelectorAll(".tg-inspect[id]").forEach((el) => {
    if (history.state?.disclosureIds?.includes(el.id)) {
      el.dispatchEvent(new CustomEvent("tg-restore", {
        bubbles: true, detail: { pinned: history.state?.pinnedInspectorId === el.id },
      }));
    }
  });
}
function render() {
  const oldFocus = document.activeElement?.id;
  disposeInspectors();
  app.innerHTML = renderShell();
  placePatientIdentity();
  bind();
  sessionUI.bind(app);
  if (chart && !loading && !error) {
    bindTimeViews(app, context());
    bindPatientViews(app, context());
    bindDocumentViews(app, context());
    bindReviewWorkspace(app, context());
    bindReviewTray(app, context());
    app
      .querySelectorAll("[data-rw-pin]")
      .forEach((el, i) => (el.id ||= "rw-pin-" + i));
  }
  updateReadingSpace();
  if (!loading) restoreView();
  const drawer = document.getElementById("record-dialog");
  if (drawer) {
    matchMedia("(max-width:1199px)").matches
      ? drawer.showModal()
      : drawer.show();
    updateReadingSpace();
  }
  if (ui.picker) document.getElementById("patient-dialog").showModal();
  if (ui.time) document.getElementById("time-dialog").showModal();
  if (ui.nav) document.getElementById("nav-dialog").showModal();
  if (oldFocus === "chart-search-input")
    document.getElementById(oldFocus)?.focus();
}
function closeDetail() {
  if (history.state?.returnTo) history.back();
  else navigate({ record: "", table: "" });
}
function bind() {
  app
    .querySelectorAll("[data-section]")
    .forEach((el) =>
      el.addEventListener("click", () => switchSection(el.dataset.section)),
    );
  app.onclick = (e) => {
      const a = e.target.closest("a[data-route]");
      if (!a || !app.contains(a)) return;
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      rememberScroll();
      history.replaceState(
        {
          ...history.state,
          focusRecord: a.dataset.record || "",
          focusOccurrence: [...app.querySelectorAll("[data-record]")]
            .filter((el) => el.dataset.record === a.dataset.record)
            .indexOf(a),
        },
        "",
        location.href,
      );
      history.pushState(
        {
          ...history.state,
          scroll: window.scrollY,
          returnTo: a.hasAttribute("data-record") ? location.hash : null,
          returnFocus: a.dataset.record || "",
        },
        "",
        a.getAttribute("href"),
      );
      route = readRoute();
      render();
      if (route.record) focusDetail();
      else {
        window.scrollTo(0, 0);
        document.getElementById("page-heading")?.focus({ preventScroll: true });
      }
    };
  app.querySelectorAll("[data-picker]").forEach((el) =>
    el.addEventListener("click", () => {
      document.getElementById("nav-dialog")?.close();
      ui.picker = true;
      document.getElementById("patient-dialog").showModal();
    }),
  );
  app.querySelectorAll("[data-time]").forEach((el) =>
    el.addEventListener("click", () => {
      document.getElementById("nav-dialog")?.close();
      ui.time = true;
      document.getElementById("time-dialog").showModal();
    }),
  );
  app.querySelectorAll("[data-more]").forEach((el) =>
    el.addEventListener("click", () => {
      ui.nav = true;
      document.getElementById("nav-dialog").showModal();
    }),
  );
  app.querySelectorAll("[data-dismiss]").forEach((el) =>
    el.addEventListener("click", () => {
      el.closest("dialog").close();
      ui = { picker: false, time: false, nav: false };
    }),
  );
  app
    .querySelectorAll("[data-close]")
    .forEach((el) => el.addEventListener("click", closeDetail));
  app.querySelectorAll(".utility-dialog").forEach((el) =>
    el.addEventListener("close", () => {
      ui = { picker: false, time: false, nav: false };
    }),
  );
  document.getElementById("record-dialog")?.addEventListener("cancel", (e) => {
    e.preventDefault();
    closeDetail();
  });
  document.getElementById("patient-select")?.addEventListener("change", (e) => {
    sectionMemory.clear();
    navigate(
      {
        ...resetSelection(),
        windowEnd: "",
        patient: e.target.value,
        cutoff: config.mode === "fixed" ? config.fixedCutoff : "",
      },
      { load: true },
    );
  });
  document.getElementById("cutoff-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const value = document.getElementById("cutoff-input").value;
    if (value) {
      sectionMemory.clear();
      navigate(
        {
          cutoff:
            stamp(value + "Z") === stamp(route.cutoff)
              ? route.cutoff
              : value + "Z",
          record: "",
          table: "",
          selected: "",
          version: "",
          compare: "",
        },
        { load: true },
      );
    }
  });
  app.querySelectorAll("[data-shift]").forEach((el) =>
    el.addEventListener("click", () => {
      sectionMemory.clear();
      navigate(
        {
          cutoff: shiftCutoff(Number(el.dataset.shift)),
          record: "",
          table: "",
          selected: "",
          version: "",
          compare: "",
        },
        { load: true },
      );
    }),
  );
  document.getElementById("filters")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    navigate({
      q: f.get("q") || "",
      type: f.has("type") ? f.get("type") : route.type,
      record: "",
      table: "",
      page: "",
    });
  });
  app
    .querySelectorAll('select[name="range"]')
    .forEach((el) =>
      el.addEventListener("change", (e) =>
        navigate(
          { range: e.target.value, record: "", table: "", anchor: "" },
          { focus: "time-window-select", preserveScroll: true },
        ),
      ),
    );
  app
    .querySelectorAll('select[name="type"]')
    .forEach((el) =>
      el.addEventListener("change", (e) =>
        navigate({ type: e.target.value, record: "", table: "", page: "" }),
      ),
    );
  app
    .querySelectorAll("[data-clear]")
    .forEach((el) =>
      el.addEventListener("click", () =>
        navigate({ q: "", type: "", page: "" }),
      ),
    );
  app
    .querySelectorAll("[data-retry]")
    .forEach((el) => el.addEventListener("click", () => loadChart()));
  app
    .querySelectorAll("[data-open-section]")
    .forEach((el) => el.addEventListener("click", openSourceSection));
  app
    .querySelectorAll("[data-pin-current]")
    .forEach((el) =>
      el.addEventListener("click", () => togglePin(route.table, route.record)),
    );
  app.querySelectorAll("[data-window-shift]").forEach((el) =>
    el.addEventListener("click", () => {
      const next = route.section === "timegrid" ? shiftGridWindow(chart, route, Number(el.dataset.windowShift)) : shiftWindow(
        chart,
        { range: route.range, windowEnd: route.windowEnd },
        Number(el.dataset.windowShift),
        route.section === "timegrid" ? GRID_SPANS : undefined,
      );
      navigate(
        {
          windowEnd: route.section === "timegrid" ? next.end : next.atCutoff ? "" : next.end,
          record: "",
          table: "",
          anchor: "",
          reviewPage: "",
        },
        { focus: next.atCutoff ? "window-jump" : el.id, preserveScroll: true },
      );
    }),
  );
  app
    .querySelectorAll("[data-window-latest]")
    .forEach((el) =>
      el.addEventListener("click", () =>
        navigate(
          { windowEnd: "", anchor: "", reviewPage: "" },
          { focus: "window-jump", preserveScroll: true },
        ),
      ),
    );
  app
    .querySelectorAll("[data-window-jump]")
    .forEach((el) =>
      el.addEventListener("click", () =>
        document.getElementById("window-dialog").showModal(),
      ),
    );
  document
    .getElementById("window-form")
    ?.addEventListener("submit", (event) => {
      event.preventDefault();
      const input = document.getElementById("window-end-input");
      const entered = new Date(input.value + "Z").toISOString();
      const end = stamp(entered) === stamp(windowEnd()) ? windowEnd() : entered;
      if (compareTimes(end, chart.cutoff) === 1) {
        input.setCustomValidity(
          "The viewing window cannot end after the chart cutoff.",
        );
        input.reportValidity();
        return;
      }
      navigate(
        { windowEnd: end, anchor: "", reviewPage: "" },
        { focus: "window-jump" },
      );
    });
  document
    .getElementById("window-end-input")
    ?.addEventListener("input", (e) => e.target.setCustomValidity(""));
  app.querySelectorAll("[data-reading]").forEach((el) =>
    el.addEventListener("click", () => {
      reading = !reading;
      render();
      document
        .getElementById(reading ? "reading-controls" : "page-heading")
        ?.focus();
    }),
  );
  document
    .getElementById("chart-search-form")
    ?.addEventListener("submit", (e) => {
      e.preventDefault();
      navigate(
        { q: new FormData(e.target).get("q") || "", page: "" },
        { focus: "chart-search-input" },
      );
    });
  app
    .querySelectorAll("[data-search-type]")
    .forEach((el) =>
      el.addEventListener("click", () =>
        navigate({ type: el.dataset.searchType, page: "" }),
      ),
    );
  app
    .querySelectorAll("[data-search-page]")
    .forEach((el) =>
      el.addEventListener("click", () =>
        navigate({ page: el.dataset.searchPage }),
      ),
    );
}
function sourceDestinationBanner() {
  const table = {
    vitals: "chart_events",
    labs: "lab_results",
    medicines: "medication_administrations",
    fluids: "fluid_io",
  }[route.section];
  const row = route.anchor && resolveRef(table, route.anchor);
  return row
    ? `<div class="source-destination" role="status">Selected ${esc(tableLabel(table).toLowerCase())} · ${esc(titleOf(row))} · ${esc(fmt(row.event_time))} UTC ${link(table, row, "Open exact source")}</div>`
    : "";
}
function revealNativeSource(row, sourceTable) {
  const candidates = () =>
    [...app.querySelectorAll("[data-record]")].filter(
      (el) =>
        el.dataset.record === row.row_id && !el.closest(".source-destination"),
    );
  let target =
    candidates().find((el) => el.checkVisibility()) || candidates()[0];
  if (!target) {
    const position = availableSourceRows(chart, sourceTable).findIndex(
      (r) => r.row_id === row.row_id,
    );
    if (position >= 0) {
      navigate(
        { page: String(Math.floor(position / 100) + 1) },
        { replace: true, preserveScroll: true },
      );
      target = app.querySelector(
        `#tv-all-records [data-record="${CSS.escape(row.row_id)}"]`,
      );
    }
  }
  if (!target) return;
  let ancestor = target.parentElement;
  while (ancestor && ancestor !== app) {
    if (ancestor.tagName === "DETAILS") ancestor.open = true;
    if (ancestor.classList.contains("tg-inspect")) {
      ancestor.dispatchEvent(new CustomEvent("tg-restore", { bubbles: true }));
    }
    ancestor = ancestor.parentElement;
  }
  target.classList.add("revealed-source");
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "center", inline: "center" });
}
function openSourceSection() {
  const row = selectedRecord(),
    sourceTable = route.table;
  if (!row) return;
  const section = destinations[sourceTable];
  const destination =
    section === "notes" ? noteDestination(chart, row.row_id) : null;
  const end =
    compareTimes(row.event_time, windowStart()) === -1
      ? row.event_time
      : compareTimes(row.event_time, windowEnd()) === 1
        ? row.event_time
        : windowEnd();
  navigate({
    ...resetSelection(),
    section,
    selected:
      destination?.selected ||
      (section === "notes"
        ? row.row_id
        : section === "micro"
          ? row.specimen_id || "report:" + row.row_id
          : section === "imaging"
            ? "report:" + row.row_id
            : ""),
    version: destination?.version || (section === "micro" ? row.row_id : ""),
    ...(["vitals", "labs", "medicines", "fluids"].includes(section)
      ? { anchor: row.row_id, windowEnd: end }
      : {}),
  });
  if (["vitals", "labs", "medicines", "fluids"].includes(section)) {
    revealNativeSource(row, sourceTable);
  }
}
function updateReadingSpace() {
  const shell = app.querySelector(".chart-shell");
  if (!shell) return;
  const font = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const height = window.visualViewport?.height || innerHeight;
  const constrained = height / font < 26 || (innerWidth < 600 && font > 22);
  shell.classList.toggle("space-constrained", constrained);
  const stickyHeight = Math.max(
    0,
    ...[...shell.querySelectorAll(".chart-header,.reading-context")].map(
      (el) =>
        getComputedStyle(el).display === "none"
          ? 0
          : el.getBoundingClientRect().height,
    ),
  );
  shell.style.setProperty("--authored-sticky-top", `${stickyHeight + 6}px`);
  const reader = document.getElementById("record-dialog");
  reader?.classList.toggle("scrolling-reader", constrained);
  if (reader?.open && constrained) {
    const headerHeight =
      reader.querySelector(".drawer-header")?.getBoundingClientRect().height ||
      0;
    const contextHeight =
      reader.querySelector(".drawer-patient")?.getBoundingClientRect().height ||
      0;
    reader.style.setProperty("--reader-title-height", headerHeight + "px");
    reader.style.setProperty("--reader-context-height", contextHeight + "px");
  }
}
window.addEventListener("resize", updateReadingSpace);
window.visualViewport?.addEventListener("resize", updateReadingSpace);
const textSizeObserver = new ResizeObserver(updateReadingSpace);
textSizeObserver.observe(document.documentElement);
async function getJSON(url, signal) {
  const res = await fetch(url, {
    cache: "no-store",
    signal,
    headers: { Accept: "application/json" },
  });
  if (!res.ok) {
    if (res.status === 403)
      throw Error(
        "The requested cutoff exceeds the server’s fixed viewing boundary.",
      );
    if (res.status === 404)
      throw Error("The patient is unavailable at this cutoff.");
    throw Error("The chart service rejected this request or is unavailable.");
  }
  return res.json();
}
async function loadChart({ restore = 0 } = {}) {
  if (!route.session) sessionUI.detach();
  controller?.abort();
  controller = new AbortController();
  const signal = controller.signal,
    version = ++request;
  let nextChart = null;
  loading = true;
  error = "";
  chart = null;
  index = null;
  pins = [];
  patients = [];
  render();
  try {
    if (!config) config = await getJSON("/api/config", signal);
    const requestedCutoff = route.cutoff || config.fixedCutoff || "";
    if (requestedCutoff && !Number.isFinite(stamp(requestedCutoff)))
      throw Error("Invalid cutoff. Enter a complete UTC date and time.");
    if (config.sessionsAvailable) await sessionUI.listing();
    if (version !== request) return;
    if (route.session) await sessionUI.attach(route.session);
    if (version !== request) return;
    const listCutoff = route.session ? sessionUI.session.clock : requestedCutoff;
    const listing = await getJSON(
      "/api/patients" +
        (listCutoff ? "?cutoff=" + encodeURIComponent(listCutoff) : ""),
      signal,
    );
    if (version !== request) return;
    patients = listing.patients;
    if (route.session) {
      nextChart = await getJSON(
        "/api/session/chart?id=" + encodeURIComponent(route.session),
        signal,
      );
    } else {
      route.patient ||= patients[0]?.stay_id || "";
      if (route.patient)
        nextChart = await getJSON(
          "/api/chart?patient=" +
            encodeURIComponent(route.patient) +
            (requestedCutoff
              ? "&cutoff=" + encodeURIComponent(requestedCutoff)
              : ""),
          signal,
        );
    }
    if (version !== request) return;
    chart = nextChart;
    if (route.session && chart?.authored)
      sessionUI.setBundle({
        ...chart.authored,
        session: chart.session,
        disclaimer: chart.disclaimer,
      });
    if (chart) {
      route.patient = chart.patient.stay_id;
      route.cutoff = chart.cutoff;
      index = buildChartIndex(chart);
    }
    history.replaceState(history.state, "", routeURL());
    loading = false;
    render();
    window.scrollTo(0, restore);
    if (route.record) focusDetail();
    document.getElementById("announcer").textContent = chart
      ? `Chart available for ${chart.patient.identity?.name}, cutoff ${fmt(chart.cutoff)} UTC`
      : "No available patient";
  } catch (e) {
    if (e.name === "AbortError" || version !== request) return;
    loading = false;
    error = e.message;
    sessionUI.error = e.message;
    render();
  }
}

window.addEventListener("popstate", (e) => {
  const old = route;
  route = readRoute();
  ui = { picker: false, time: false, nav: false };
  if (
    old.session !== route.session ||
    old.patient !== route.patient ||
    old.cutoff !== route.cutoff
  ) {
    sectionMemory.clear();
    loadChart({ restore: e.state?.scroll || 0 });
  } else {
    render();
    window.scrollTo(0, e.state?.scroll || 0);
    if (route.record) focusDetail();
    // Back from an allergy version returns to its history link in the drawer.
    if (!route.record || route.table === "allergies" && old.table === "allergies") {
      restoreControlFocus({
        record: history.state?.focusRecord,
        occurrence: history.state?.focusOccurrence,
        id: history.state?.focusId,
      });
      if (route.record && route.table === "allergies" &&
          document.activeElement?.closest(".source-history")) {
        document.activeElement.scrollIntoView({ block: "center", inline: "nearest" });
      }
    }
  }
});
window.addEventListener("keydown", (e) => {
  const editing = ["INPUT", "TEXTAREA", "SELECT"].includes(
    document.activeElement?.tagName,
  );
  if (
    (e.key === "/" && !editing) ||
    ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k")
  ) {
    e.preventDefault();
    switchSection("search");
  }
  if (e.key === "Escape" && route.record) {
    e.preventDefault();
    closeDetail();
  }
});
loadChart();
matchMedia("(max-width:1199px)").addEventListener("change", (event) => {
  const drawer = document.getElementById("record-dialog");
  if (!drawer?.open) return;
  drawer.close();
  if (event.matches) {
    drawer.setAttribute("aria-modal", "true");
    drawer.showModal();
  } else {
    drawer.removeAttribute("aria-modal");
    drawer.show();
  }
});

document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  document.getElementById("main")?.focus();
});

matchMedia("(max-width:700px)").addEventListener("change", () => {
  if (!chart || loading || error || (route.view && route.view !== "auto"))
    return;
  if (!["timegrid", "medicationchart", "vitals", "labs", "medicines", "fluids", "results"].includes(route.section))
    return;
  const focused = document.activeElement,
    record = focused?.dataset?.record,
    id = focused?.id,
    occurrence = record
      ? [...app.querySelectorAll('[data-record="' + CSS.escape(record) + '"]')]
          .indexOf(focused)
      : -1;
  rememberScroll();
  render();
  restoreControlFocus({ record, occurrence, id });
});
