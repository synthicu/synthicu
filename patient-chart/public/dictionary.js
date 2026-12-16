/** Display-only metadata over a server-filtered, snapshot-pinned dictionary.
 * Values returned here are plain text. Callers must escape them when rendering.
 * No lookup creates patient rows, relationships, defaults or clinical rules.
 */
const own = (object, key) => object != null && Object.hasOwn(object, key);
const finite = value => typeof value === "number" && Number.isFinite(value);
export const realDictionary = dictionary => dictionary?.status === "loaded" &&
  dictionary?.format === "visible-v1" && dictionary?.version === "1";
const rawOnly = dictionary => dictionary?.format === "visible-v1";
const displayText = (value, limit, empty = false) => typeof value === "string" &&
  (empty || value.length > 0) && [...value].length <= limit && value === value.trim() &&
  !/[\p{Cc}\p{Cs}\u2028\u2029]/u.test(value);
const reference = value => typeof value === "string" && [...value].length <= 256 && !/[\u0000-\u001f\p{Cs}]/u.test(value);
function validEntry(section, entry) {
  if (!entry || typeof entry !== "object" || Array.isArray(entry) || !displayText(entry.name, 80) ||
    !Number.isInteger(entry.display_order) || entry.display_order < 0 || entry.display_order > 1000000 ||
    (own(entry, "description") && !displayText(entry.description, 400))) return false;
  if (section === "units" && !displayText(entry.display, 16, true)) return false;
  if (section === "routes" && !displayText(entry.abbreviation, 16)) return false;
  if (section === "items" && (!displayText(entry.display_unit, 16, true) ||
    !["unit", "table", "category"].every(field => reference(entry[field])) ||
    !(entry.decimals === null || Number.isInteger(entry.decimals) && entry.decimals >= 0 && entry.decimals <= 20) ||
    own(entry, "value_text_vocabulary") && !reference(entry.value_text_vocabulary))) return false;
  if (section === "coded_columns") {
    if (own(entry, "vocabulary") === own(entry, "vocabulary_per_item")) return false;
    for (const field of ["vocabulary", "vocabulary_per_item", "pair_vocabulary"])
      if (own(entry, field) && !reference(entry[field])) return false;
    if (own(entry, "vocabulary_per_item") && entry.vocabulary_per_item !== "value_text_vocabulary") return false;
    for (const field of ["list_separator", "pair_separator"])
      if (own(entry, field) && (!reference(entry[field]) || [...entry[field]].length < 1 || [...entry[field]].length > 8)) return false;
    if (own(entry, "pair_separator") !== own(entry, "pair_vocabulary") || own(entry, "pair_separator") && !own(entry, "list_separator")) return false;
  }
  return true;
}
/** A fixed notice, never a quotation of invalid source metadata. */
export function dictionaryNotice(dictionary) {
  if (dictionary?.status === "absent" || !dictionary) return "";
  if (dictionary.status === "unsupported") return "Dictionary version unsupported · showing raw source keys.";
  const warnings = new Set(dictionary.warnings || []);
  if (realDictionary(dictionary)) {
    const groups = [["items", dictionary.items], ["coded_columns", dictionary.coded_columns], ...Object.entries(dictionary.sections || {})];
    if (groups.some(([section, values]) => Object.values(values || {}).some(entry => !validEntry(section, entry)))) warnings.add("invalid_entries");
  }
  if (warnings.has("invalid_entries") || warnings.has("unsupported_vocabulary"))
    return "Some dictionary entries are invalid or unsupported. Raw source keys are shown for those entries; valid labels remain in use. Dictionary labels describe source codes.";
  if (warnings.has("invalid_file_metadata"))
    return "Dictionary file information is invalid. Valid entry labels remain in use. Dictionary labels describe source codes.";
  return "Dictionary labels describe source codes.";
}
export function vocabulary(dictionary, section) {
  if (section === "items") return dictionary?.status === "loaded" ? dictionary.items || {} : {};
  return realDictionary(dictionary) && own(dictionary.sections, section) ? dictionary.sections[section] : {};
}
export function dictionaryEntry(dictionary, section, key) {
  if (key == null) return null;
  const values = vocabulary(dictionary, section);
  const entry = own(values, key) && values[key] && typeof values[key] === "object" ? values[key] : null;
  return entry && (!realDictionary(dictionary) || validEntry(section, entry)) ? entry : null;
}
export function dictionaryLabel(dictionary, section, key, fallback = String) {
  if (key == null) return null;
  const entry = dictionaryEntry(dictionary, section, key);
  if (displayText(entry?.name, 80)) return entry.name;
  if (entry) return String(key);
  return rawOnly(dictionary) ? String(key) : fallback(key);
}
export function codedColumn(dictionary, table, column) {
  const key = `${table}.${column}`;
  const entry = realDictionary(dictionary) && own(dictionary.coded_columns, key) ? dictionary.coded_columns[key] : null;
  return validEntry("coded_columns", entry) ? entry : null;
}
export function tableForRow(row) {
  for (const [field, table] of [
    ["item_key", own(row, "ref_low") ? "lab_results" : "chart_events"],
    ["allergy_key", "allergies"], ["replaces_row_id", "prescriptions"], ["omission_code", "dose_omissions"],
    ["prescription_id", own(row, "drug_key") ? "medication_administrations" : "prescription_holds"],
    ["drug_key", "medication_administrations"], ["order_key", "orders"],
    ["procedure_key", "procedures"], ["condition_key", "conditions"],
    ["note_type", "notes"], ["modality", "imaging_reports"],
    ["specimen_type", "micro_results"], ["volume_ml", "fluid_io"],
    ["discharge_status", "discharges"], ["admit_source", "admissions"],
    ["patient_id", "patients"], ["sex", "patients"],
  ]) if (own(row, field)) return table;
  return "";
}
export function itemMetadata(dictionary, row, table = tableForRow(row)) {
  const entry = dictionaryEntry(dictionary, "items", row?.item_key);
  return entry && (!realDictionary(dictionary) || entry.table === table) ? entry : null;
}
function unitText(dictionary, key) {
  if (key == null) return null;
  const entry = dictionaryEntry(dictionary, "units", key);
  return typeof entry?.display === "string" ? entry.display : String(key);
}
/** Null remains null; blank remains blank except a mapped empty scalar key. */
export function decodeCell(dictionary, table, column, value, row = {}) {
  if (value == null) return null;
  const rule = codedColumn(dictionary, table, column);
  if (!rule) return String(value);
  let section = rule.vocabulary;
  if (rule.vocabulary_per_item) {
    const metadata = itemMetadata(dictionary, row, table);
    section = metadata && own(metadata, rule.vocabulary_per_item) ? metadata[rule.vocabulary_per_item] : null;
    if (!section) return String(value); // Literal result text is not a code.
  }
  const one = (key, source = section) => {
    if(source === "items" && dictionaryEntry(dictionary,source,key)?.table !== table) return key;
    return source === "units" ? unitText(dictionary, key) : dictionaryLabel(dictionary, source, key);
  };
  const pair = token => {
    if (!rule.pair_separator) return one(token);
    const split = token.indexOf(rule.pair_separator);
    if (split < 0) return token;
    const left = token.slice(0, split), right = token.slice(split + rule.pair_separator.length);
    // Malformed/free-text pairs retain their literal text rather than guessing.
    if (!left || !right || right.includes(rule.pair_separator)) return token;
    return `${one(left)}${rule.pair_separator} ${one(right, rule.pair_vocabulary)}`;
  };
  if (rule.list_separator) {
    if (value === "") return "";
    return String(value).split(rule.list_separator).map(pair).join(`${rule.list_separator} `);
  }
  return pair(String(value));
}
export function displayCode(dictionary, table, column, value, row = {}, fallback = String) {
  if (value == null) return null;
  if (codedColumn(dictionary, table, column) || rawOnly(dictionary)) return decodeCell(dictionary, table, column, value, row);
  if (column === "item_key") return dictionaryLabel(dictionary, "items", value, fallback);
  if (["status","route","unit","dose_unit","rate_unit"].includes(column)) return String(value);
  return fallback(value);
}
export function displayUnit(dictionary, row, field = "unit", table = tableForRow(row)) {
  const raw = row?.[field];
  if (raw == null) return null;
  const metadata = field === "unit" ? itemMetadata(dictionary, row, table) : null;
  if (metadata && raw === metadata.unit && typeof metadata.display_unit === "string") return metadata.display_unit;
  return unitText(dictionary, raw);
}
export function formatItemNumber(dictionary, row, value, fallback = String, table = tableForRow(row)) {
  const decimals = itemMetadata(dictionary, row, table)?.decimals;
  if (!finite(value) || !Number.isInteger(decimals) || decimals < 0 || decimals > 20) return fallback(value);
  // Metadata requests minimum decimal places, never permission to round a
  // supplied value. Preserve scientific notation and every existing digit.
  const literal = String(value);
  if (/[eE]/.test(literal)) return literal;
  const places = literal.includes(".") ? literal.length - literal.indexOf(".") - 1 : 0;
  return places >= decimals ? literal : literal + (places ? "" : ".") + "0".repeat(decimals - places);
}
export function displayObservation(dictionary, row, {table = tableForRow(row), number = String, missing = "Not documented"} = {}) {
  if (finite(row?.value_num)) {
    const value = formatItemNumber(dictionary, row, row.value_num, number, table);
    const unit = displayUnit(dictionary, row, "unit", table);
    return `${value}${unit === null || unit === "" ? "" : ` ${unit}`}`;
  }
  return row?.value_text == null ? missing : decodeCell(dictionary, table, "value_text", row.value_text, row);
}
export function displayMedication(dictionary, row, number = String) {
  for (const field of ["rate", "dose"]) if (finite(row?.[field])) {
    const unit = displayUnit(dictionary, row, `${field}_unit`, "medication_administrations");
    return `${number(row[field])}${unit === null ? ` · ${field === "rate" ? "Rate" : "Dose"} unit not supplied` : unit === "" ? "" : ` ${unit}`}`;
  }
  return "Dose and rate not recorded";
}
const titleFields = {patients:"patient_id",admissions:"admit_source",discharges:"discharge_status",
  chart_events:"item_key",lab_results:"item_key",orders:"order_key",micro_results:"specimen_type",
  imaging_reports:"modality",prescriptions:"drug_key",prescription_holds:"reason",dose_omissions:"omission_code",allergies:"allergy_key",medication_administrations:"drug_key",fluid_io:"category",
  procedures:"procedure_key",conditions:"condition_key",notes:"note_type"};
export function recordTitle(dictionary, row, table = tableForRow(row), fallback = String) {
  const field = titleFields[table], value = row?.[field];
  if (value == null) return "Record";
  if (codedColumn(dictionary, table, field)) return decodeCell(dictionary, table, field, value, row);
  if (field === "item_key") {
    if (realDictionary(dictionary) && !itemMetadata(dictionary, row, table)) return String(value);
    return dictionaryLabel(dictionary, "items", value, fallback);
  }
  return rawOnly(dictionary) ? String(value) : fallback(value);
}
export function compareKeys(dictionary, section, a, b) {
  const order = key => {
    const value = dictionaryEntry(dictionary, section, key)?.display_order;
    return finite(value) ? value : Infinity;
  };
  const difference = order(a) - order(b);
  return (Number.isNaN(difference) ? 0 : difference) || String(a ?? "").localeCompare(String(b ?? ""));
}
export function compareColumnKeys(dictionary, table, column, a, b) {
  const section = codedColumn(dictionary, table, column)?.vocabulary;
  return compareKeys(dictionary, section, a, b);
}
export function fieldLabel(dictionary, table, column, fallback = String) {
  const name = codedColumn(dictionary, table, column)?.name;
  return typeof name === "string" && name.trim() ? name : (rawOnly(dictionary) ? String(column) : fallback(column));
}
export function categoryForItem(dictionary, row, fallback, table = tableForRow(row)) {
  const metadata = itemMetadata(dictionary, row, table);
  if (!rawOnly(dictionary)) return {key: fallback, label: fallback};
  const key = metadata?.category, entry = dictionaryEntry(dictionary, "item_categories", key);
  if (key && entry?.table === table) return {key, label: dictionaryLabel(dictionary,"item_categories",key)};
  return {key:"unmapped",label:"Other recorded items"};
}
