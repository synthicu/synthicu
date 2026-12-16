import { formatItemNumber, tableForRow, displayCode, displayUnit } from "./dictionary.js";
export const isNumber = (value) =>
  typeof value === "number" && Number.isFinite(value);
export const stamp = (value) => (value ? new Date(value).getTime() : NaN);
export function human(value) {
  return String(value ?? "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}
export function hourlyRows(rows, start, end) {
  return rows.filter(
    (r) =>
      stamp(r.event_time) >= stamp(start) && stamp(r.event_time) <= stamp(end),
  );
}
// Reuse the exact-microsecond accounting projection in every GUI surface.
export { documentedFluidBalance } from "./review_model.js";
import { documentedFluidBalance } from "./review_model.js";
export function fluidBalance(rows, start, end) {
  return documentedFluidBalance(rows, { start, end });
}
export function referenceRange(row, number = String) {
  const low = isNumber(row.ref_low), high = isNumber(row.ref_high);
  if (low && high) return `${number(row.ref_low)}–${number(row.ref_high)}`;
  if (low) return `≥ ${number(row.ref_low)}`;
  if (high) return `≤ ${number(row.ref_high)}`;
  return "Reference not supplied";
}
/** Item decimals are a display minimum only, for observation reference bounds. */
export function itemReferenceRange(dictionary, row, number = String) {
  const table = tableForRow(row);
  return referenceRange(row, value => ["chart_events", "lab_results"].includes(table)
    ? formatItemNumber(dictionary, row, value, number, table) : number(value));
}
export function observationCountLabel(distinct, stored) {
  return `${distinct} distinct observation${distinct === 1 ? "" : "s"} · ${stored} stored record${stored === 1 ? "" : "s"}`;
}
/** Shared exact-source candidate presentation; callers supply escaped links.
 * All raw records in an exact numeric group stay reachable, even when one dot
 * represents them. No text here describes a candidate as the current state. */
export function observationCandidateMarkup(c, table, selection, { extra = () => "" } = {}) {
  const { groups, ambiguous } = selection;
  if (!groups.length) return '<span class="sub">No recorded observation.</span>';
  const notice = ambiguous ? "Ambiguous same-event observations · no precedence established" :
    groups.length > 1 ? "Multiple recorded observations · no candidate selected" : "Recorded observation";
  return `<div class="observation-candidates ${ambiguous ? "is-ambiguous" : ""}" data-observation-ambiguous="${ambiguous}"><strong class="candidate-notice">${c.esc(notice)}</strong>${groups.map(({ row, records }) => `<div class="observation-candidate" data-candidate-id="${c.esc(row.row_id)}"><strong data-candidate-value data-rw-nearest-value>${c.esc(c.valueOf(row))}</strong><span data-rw-nearest-times>Event ${c.esc(c.fmt(row.event_time))} UTC · Available ${c.esc(c.fmt(row.available_time))} UTC</span><span class="sub">${c.esc(displayCode(c.chart.dictionary,table,"status",row.status,row,c.human) ?? "Status not supplied")}${row.source != null ? " · " + c.esc(displayCode(c.chart.dictionary,table,"source",row.source,row,c.human)) : ""}</span>${isNumber(row.ref_low) || isNumber(row.ref_high) ? `<small data-rw-nearest-range>Source reference ${c.esc(itemReferenceRange(c.chart.dictionary,row,c.number))} ${c.esc(displayUnit(c.chart.dictionary,row) ?? "")}</small>` : ""}${row.abnormal_flag ? `<small>Source flag ${c.esc(displayCode(c.chart.dictionary,table,"abnormal_flag",row.abnormal_flag,row,c.human))}</small>` : ""}<div class="candidate-sources">${records.map(record => c.link(table,record,`Open source · ${record.row_id}`)).join(" ")}${extra(row)}</div>${records.length > 1 ? `<small>1 distinct observation · ${records.length} stored records</small>` : ""}</div>`).join("")}</div>`;
}
export function observationLabel(key, metadata = {}) {
  if (typeof metadata.name === "string" && metadata.name.trim()) return metadata.name;
  const fallback = { map: "Mean arterial pressure", map_mmhg: "Mean arterial pressure",
    map_art: "Mean arterial pressure · arterial", map_nibp: "Mean arterial pressure · non-invasive",
    mean_arterial_pressure: "Mean arterial pressure", vent_mode: "Ventilator mode",
    ventilator_mode: "Ventilator mode", oxygen_device: "Oxygen device", peep: "PEEP",
    fio2: "FiO₂", spo2: "SpO₂", o2_device:"Oxygen device", o2_flow:"Oxygen flow", hfnc_flow:"High-flow nasal oxygen flow",
    rr_set:"Set respiratory rate", rr_total:"Total respiratory rate", vt_set:"Set tidal volume", prone:"Prone position",
    tidal_volume: "Tidal volume", minute_ventilation: "Minute ventilation" };
  const normalized = String(key).toLowerCase();
  return Object.hasOwn(fallback, normalized) ? fallback[normalized] : human(key);
}
// Intervals indicate a source-recorded span, never proof of administration or
// ongoing treatment. A masked/absent end remains explicitly unknown.
export function medicationWindowRows(rows, start, end) {
  const a=stamp(start), b=stamp(end);
  if(!Number.isFinite(a)||!Number.isFinite(b)||a>b)return [];
  return rows.filter(row=>{
    const event=stamp(row.event_time), from=stamp(row.start_time), to=stamp(row.end_time);
    const interval=isNumber(row.rate) || (Number.isFinite(from)&&Number.isFinite(to)&&to>from);
    if(!interval)return event>=a&&event<=b;
    const left=Number.isFinite(from)?from:event;
    return Number.isFinite(left)&&left<=b&&(!Number.isFinite(to)||to>a);
  });
}
export function medicationValue(row, number = String) {
  if(isNumber(row.rate)) return `${number(row.rate)} ${row.rate_unit || "Rate unit not supplied"}`;
  if(isNumber(row.dose)) return `${number(row.dose)} ${row.dose_unit || "Dose unit not supplied"}`;
  return "Dose and rate not recorded";
}
// A procedure's charted side ("left" or "right"), shown after its name; nothing for a row with no side.
export function procedureSide(row) {
  return row?.laterality === "left" ? "Left" : row?.laterality === "right" ? "Right" : "";
}
export const isNoGrowth = value => String(value || "").trim().toLowerCase().replaceAll(" ","_") === "no_growth";
export function observationGroup(key, metadata = {}) {
  const category=String(metadata.category || "").toLowerCase().replaceAll("_"," ");
  const categoryGroups={cardiovascular:"Cardiovascular",hemodynamics:"Cardiovascular",haemodynamics:"Cardiovascular",respiratory:"Respiratory",ventilation:"Respiratory",neurology:"Neurology",neurological:"Neurology",renal:"Renal & body measurements",temperature:"Temperature & metabolism",metabolism:"Temperature & metabolism"};
  if(categoryGroups[category])return categoryGroups[category];
  if(["o2_device","o2_flow","hfnc_flow","rr_set","rr_total","vt_set","prone"].includes(String(key).toLowerCase()))return "Respiratory";
  if(String(key).toLowerCase()==="cam_icu")return "Neurology";
  const k = [key,metadata.name].filter(Boolean).join(" ").toLowerCase();
  if (
    /heart|(^hr\b)|pulse|(^map\b)|(^map_)|pressure|bp_|_bp|(^sbp\b)|(^dbp\b)|lactate/.test(
      k,
    )
  )
    return "Cardiovascular";
  if (/resp|spo2|fio2|peep|vent|pao2|paco2|oxygen|tidal|(^rr$)/.test(k))
    return "Respiratory";
  if (/gcs|rass|pupil|sedation|conscious/.test(k)) return "Neurology";
  if (/urine|renal|creatinine|weight/.test(k))
    return "Renal & body measurements";
  if (/temp|glucose/.test(k)) return "Temperature & metabolism";
  return "Other recorded observations";
}
// The chart's on-screen name is one setting: <meta name="chart-brand"> in index.html.
// Nothing else names the chart, so a study build changes that one line (and the static
// <title>). It is never read from the address.
export const CHART_BRAND_META = "chart-brand";
export function chartBrand(doc) {
  const meta = doc?.querySelector?.(`meta[name="${CHART_BRAND_META}"]`);
  const value = String(meta?.getAttribute?.("content") ?? "").trim();
  return value || String(doc?.title ?? "").trim();
}
const escapeBrand = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
export function brandMark(brand) {
  return (String(brand ?? "").match(/[\p{L}\p{N}]/u)?.[0] ?? "").toUpperCase();
}
// Sidebar brand, header brand and page title all come from the same value.
export function brandChrome(brand) {
  const name = String(brand ?? "").trim();
  return {
    title: name,
    sidebar: `<span class="brand-mark" aria-hidden="true">${escapeBrand(brandMark(name))}</span><span>${escapeBrand(name)}</span>`,
    header: `<span class="chart-brand">${escapeBrand(name)}</span>`,
  };
}
// The shipped brand shows the server's disclaimer in the header bar.
// A study build that renames the chart shows no disclaimer on screen; the server's /api/config reply still carries it.
export const SHIPPED_CHART_BRAND = "SynthICU";
export function headerDisclaimer(brand, disclaimer) {
  const text = String(disclaimer ?? "").trim();
  return String(brand ?? "").trim() === SHIPPED_CHART_BRAND && text
    ? `<span class="chart-disclaimer">${escapeBrand(text)}</span>`
    : "";
}
