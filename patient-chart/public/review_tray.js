/* Session-only source references. The caller owns cutoff-filtered resolution and pin state. */
import { dictionaryLabel, displayCode } from "./dictionary.js";
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (character) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" })[
        character
      ],
  );
const labels = {
  patients: "Patient record",
  admissions: "Admission",
  discharges: "Discharge",
  chart_events: "Observation",
  lab_results: "Laboratory",
  orders: "Request",
  micro_results: "Microbiology",
  imaging_reports: "Imaging",
  medication_administrations: "Administration",
  prescriptions: "Prescription",
  prescription_holds: "Prescription hold",
  dose_omissions: "Missed dose",
  fluid_io: "Fluid record",
  procedures: "Procedure",
  conditions: "Recorded condition",
  allergies: "Allergy",
  notes: "Note",
};
const key = (ref) => JSON.stringify([ref.table, ref.rowId]);
function boundedPins(pins) {
  const seen = new Set();
  return (Array.isArray(pins) ? pins : [])
    .filter((ref) => {
      if (
        !ref ||
        !Object.hasOwn(labels, ref.table) ||
        typeof ref.rowId !== "string" ||
        !ref.rowId
      )
        return false;
      const token = key(ref);
      if (seen.has(token)) return false;
      seen.add(token);
      return true;
    })
    .slice(0, 6);
}

export function selectedReviewRefs(pins, selection) {
  const available = boundedPins(pins);
  if (!selection) return available.slice(0, 2);
  let requested;
  try {
    requested = JSON.parse(selection);
  } catch {
    return [];
  }
  if (!Array.isArray(requested)) return [];
  const byKey = new Map(available.map((ref) => [key(ref), ref]));
  const seen = new Set();
  return requested
    .filter(
      (pair) =>
        Array.isArray(pair) &&
        pair.length === 2 &&
        pair.every((value) => typeof value === "string"),
    )
    .map((pair) => byKey.get(JSON.stringify(pair)))
    .filter((ref) => {
      if (!ref || seen.has(key(ref))) return false;
      seen.add(key(ref));
      return true;
    })
    .slice(0, 3);
}

const time = (value, c) =>
  value
    ? '<time datetime="' +
      esc(value) +
      '" title="' +
      esc(value) +
      '">' +
      esc(c.fmt(value)) +
      " UTC</time>"
    : "<span>Not supplied</span>";
const title = (row, table, c) => (c.titleOf ? c.titleOf(row,table) : labels[table]);
const tableLabel=(table,c)=>dictionaryLabel(c.chart.dictionary,"tables",table,key=>labels[key] || key);

export function renderReviewTray(c) {
  const pins = boundedPins(c.pins);
  const resolved = pins.map((ref) => ({
    ...ref,
    row: c.resolveRef(ref.table, ref.rowId),
  }));
  const available = resolved.filter((ref) => ref.row);
  const selected = selectedReviewRefs(available, c.route.selected);
  const chosen = new Set(selected.map(key));
  const patient = c.chart?.patient;
  const context =
    '<div class="review-tray-context"><strong>' +
    esc(patient?.identity?.name || "Current patient") +
    "</strong>" +
    "<span>Encounter " +
    esc(patient?.stay_id || c.route.patient || "Not supplied") +
    "</span>" +
    "<span>Available by " +
    time(c.chart?.cutoff, c) +
    "</span></div>";
  if (!pins.length)
    return (
      '<section class="review-tray" aria-label="Source reading tray">' +
      context +
      '<div class="review-tray-empty"><h2 id="tray-empty-heading" tabindex="-1">Keep source records together</h2>' +
      "<p>Open a source record anywhere in this chart and add it to the reading tray. Compare up to three of six saved references.</p>" +
      '<p class="review-tray-limit">References last for this session and clear when the patient or cutoff changes, or the page reloads.</p></div></section>'
    );
  const controls =
    '<div class="review-tray-toolbar"><div><h2>Choose records to compare</h2><p>' +
    selected.length +
    " of 3 selected · " +
    pins.length +
    " of 6 references</p></div>" +
    '<button type="button" id="tray-clear" data-tray-clear>Clear tray</button></div>';
  const index =
    '<div class="review-tray-index" role="group" aria-label="Reading tray references">' +
    resolved
      .map((ref, index) => {
        const token = key(ref),
          picked = chosen.has(token);
        return (
          '<article class="review-tray-reference' +
          (picked ? " is-selected" : "") +
          '">' +
          '<label class="review-tray-select"><input type="checkbox" id="tray-select-' +
          index +
          '" data-tray-select="' +
          esc(token) +
          '" ' +
          (picked ? "checked " : "") +
          (!ref.row || (selected.length >= 3 && !picked) ? "disabled " : "") +
          'aria-label="Compare ' +
          esc(ref.row ? title(ref.row, ref.table, c) : "unavailable record") +
          '">' +
          "<span><small>" +
          esc(tableLabel(ref.table,c)) +
          "</small><strong>" +
          esc(ref.row ? title(ref.row, ref.table, c) : "Record unavailable") +
          "</strong>" +
          '<span class="review-tray-reference-time">' +
          (ref.row
            ? "Event " + time(ref.row.event_time, c)
            : "Unavailable at this patient and cutoff") +
          "</span></span></label>" +
          '<button type="button" class="review-tray-remove" id="tray-remove-' +
          index +
          '" data-tray-remove="' +
          esc(token) +
          '" ' +
          'aria-label="Remove ' +
          esc(ref.row ? title(ref.row, ref.table, c) : ref.rowId) +
          ' from reading tray">Remove</button></article>'
        );
      })
      .join("") +
    "</div>";
  const panels = selected.length
    ? '<div class="review-tray-comparison" data-tray-columns="' +
      selected.length +
      '">' +
      selected
        .map((ref) => {
          const row = ref.row;
          return (
            '<article class="review-tray-panel" data-tray-panel="' +
            esc(key(ref)) +
            '"><header>' +
            '<div><span class="review-tray-domain">' +
            esc(tableLabel(ref.table,c)) +
            "</span><h3>" +
            esc(title(row, ref.table, c)) +
            "</h3></div>" +
            c.link(ref.table, row, "Open source") +
            "</header>" +
            '<div class="review-tray-times"><div><b>Event</b>' +
            time(row.event_time, c) +
            "</div><div><b>Available</b>" +
            time(row.available_time, c) +
            '</div><span class="badge">' +
            esc(row.status || "Status not supplied") +
            "</span></div>" +
            '<div class="review-tray-content">' +
            c.clinicalRecord(row, ref.table) +
            "</div>" +
            '<details class="review-tray-fields"><summary>Source fields &amp; provenance</summary>' +
            c.recordFields(row) +
            "</details></article>"
          );
        })
        .join("") +
      "</div>"
    : '<div class="review-tray-empty"><h2>Select an available source record</h2>' +
      "<p>Choose up to three references above. Unavailable or unrecognised selections are not replaced with different records.</p></div>";
  return (
    '<section class="review-tray" aria-label="Source reading tray">' +
    context +
    controls +
    index +
    '<p class="review-tray-limit">Exact source records · No relationship between selected records is inferred. References clear on patient, cutoff or page reload.</p>' +
    panels +
    "</section>"
  );
}

export function bindReviewTray(root, c) {
  const available = boundedPins(c.pins).filter((ref) =>
    c.resolveRef(ref.table, ref.rowId),
  );
  const selected = selectedReviewRefs(available, c.route.selected);
  function parse(value) {
    try {
      return JSON.parse(value);
    } catch {
      return null;
    }
  }
  root.querySelectorAll("[data-tray-select]").forEach((control) =>
    control.addEventListener("change", () => {
      const pair = parse(control.dataset.traySelect);
      if (!pair) return;
      const token = JSON.stringify(pair);
      const remaining = selected
        .filter((ref) => key(ref) !== token)
        .map((ref) => [ref.table, ref.rowId]);
      if (control.checked && remaining.length < 3) remaining.push(pair);
      c.navigate(
        { selected: JSON.stringify(remaining), record: "", table: "" },
        { preserveScroll: true, focus: control.id },
      );
    }),
  );
  root.querySelectorAll("[data-tray-remove]").forEach((control) =>
    control.addEventListener("click", () => {
      const pair = parse(control.dataset.trayRemove);
      if (!pair) return;
      c.togglePin(pair[0], pair[1]);
      (
        root.querySelector("[data-tray-remove]") ||
        root.querySelector("#tray-empty-heading")
      )?.focus({ preventScroll: true });
    }),
  );
  root.querySelector("[data-tray-clear]")?.addEventListener("click", () => {
    c.clearPins();
    root.querySelector("#tray-empty-heading")?.focus({ preventScroll: true });
  });
}
