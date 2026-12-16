/** Stateless search over the current, already server-filtered chart DTO.
 *
 * This module does not fetch, persist, or reconstruct records. History is never
 * included. Excerpts remain plain source text; the rendering caller must escape
 * them as text, including when adding match highlights.
 */
import { decodeCell, dictionaryLabel, dictionaryEntry, itemMetadata, tableForRow, recordTitle, compareKeys } from './dictionary.js';
export const SEARCH_QUERY_LIMIT = 512;
export const SEARCH_PAGE_LIMIT = 100;
const MAX_QUERY_TERMS = 24;
const EXCERPT_LENGTH = 240;

const tableTitles = {
  patients: 'Patient record', admissions: 'Admission', discharges: 'Discharge',
  chart_events: 'Observation', lab_results: 'Laboratory result', orders: 'Order',
  micro_results: 'Microbiology result', imaging_reports: 'Imaging report',
  prescriptions: 'Prescription', prescription_holds: 'Prescription hold', dose_omissions: 'Missed dose',
  medication_administrations: 'Medication administration', fluid_io: 'Fluid record',
  procedures: 'Procedure', conditions: 'Recorded condition', notes: 'Note',
};
const titleFields = ['item_key', 'drug_key', 'order_key', 'procedure_key',
  'condition_key', 'allergy_key', 'note_type', 'modality', 'category', 'specimen_type'];
const preferredTextFields = ['text', 'value_text', 'comment'];
const human = value => String(value).replaceAll('_', ' ').replace(/\b\w/g, letter => letter.toUpperCase());
const empty = () => ({ hits: [], total: 0, facets: [] });

// Clinical/display fields are searched; row/stay identifiers, source status and
// audit timestamps are not a substitute for clinical content. Underscores and
// punctuation delimit words. Text terms of three or more characters match token prefixes; shorter and numeric terms
// match whole numeric tokens. Thus `na` finds `na_mmol_l`, never `final`.
const nonClinicalFields = new Set(['row_id','stay_id','patient_id','status','supersedes_row_id','event_time','available_time','superseded']);
export function clinicalTokens(value) {
  return String(value ?? '').normalize('NFKC').toLowerCase().match(/[\p{L}\p{N}]+(?:\.[\p{N}]+)?/gu) || [];
}
const tokenMatches=(word,term)=>term.length<=2||/^\d/.test(term)?word===term:word.startsWith(term);
export function clinicalSearchFields(row, dictionary = null, table = tableForRow(row)) {
  const fields=Object.entries(row || {}).filter(([key,value])=>!nonClinicalFields.has(key) && !key.endsWith('_time') &&
    (typeof value==='string'||typeof value==='number'&&Number.isFinite(value)));
  for (const [field,value] of [...fields]) {
    const decoded=decodeCell(dictionary,table,field,value,row);
    if(decoded!==null && decoded!==String(value))fields.push([`${field}_display`,decoded]);
    if(['unit','dose_unit','rate_unit'].includes(field)) {
      const name=dictionaryEntry(dictionary,'units',value)?.name;
      if(typeof name==='string')fields.push([`${field}_name`,name]);
    }
  }
  const entry=itemMetadata(dictionary,row,table);
  if(typeof entry?.name==='string')fields.push(['display_name',entry.name]);
  if(typeof entry?.category==='string')fields.push(['display_category',dictionaryLabel(dictionary,'item_categories',entry.category)]);
  return fields;
}
export function matchesClinicalQuery(row, query, dictionary = null, table = tableForRow(row)) {
  if(query===''||query===null||query===undefined)return true;
  if(typeof query!=='string'||query.length>SEARCH_QUERY_LIMIT)return false;
  const terms=[...new Set(clinicalTokens(query))];
  if(!terms.length||terms.length>MAX_QUERY_TERMS)return false;
  const words=clinicalSearchFields(row,dictionary,table).flatMap(([,value])=>clinicalTokens(value));
  return terms.every(term=>words.some(word=>tokenMatches(word,term)));
}
function countMatches(value, terms) {
  const words=clinicalTokens(value);
  return terms.reduce((count,term)=>count+(words.some(word=>tokenMatches(word,term))?1:0),0);
}

function excerpt(value, terms) {
  if (value.length <= EXCERPT_LENGTH) return value;
  const lower = value.toLowerCase();
  const positions = terms.map(term => lower.indexOf(term)).filter(position => position >= 0);
  const first = positions.length ? Math.min(...positions) : 0;
  const start = Math.max(0, first - 65);
  const end = Math.min(value.length, start + EXCERPT_LENGTH);
  return (start ? '…' : '') + value.slice(start, end) + (end < value.length ? '…' : '');
}

function timestamp(value) {
  const parsed = typeof value === 'string' ? Date.parse(value) : NaN;
  return Number.isFinite(parsed) ? parsed : -Infinity;
}

function boundedInteger(value, fallback, maximum) {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.max(0, Math.min(maximum, Math.floor(value))) : fallback;
}

/**
 * Case-insensitive token-prefix search over clinical/display fields; every term must match. Numeric tokens match exactly.
 * Facets count matches before the optional table filter; total is the filtered
 * count before pagination. At most 100 hits are returned. Empty, overlong and
 * overly complex queries return no results instead of silently broadening them.
 */
export function searchChart(chart, query, { table = '', limit = 100, offset = 0 } = {}) {
  if (typeof query !== 'string' || query.length > SEARCH_QUERY_LIMIT) return empty();
  const normalized = query.trim().toLowerCase();
  if (!normalized) return empty();
  const terms = [...new Set(clinicalTokens(normalized))];
  if (!terms.length || terms.length > MAX_QUERY_TERMS) return empty();
  if (!chart?.tables || typeof chart.tables !== 'object' || Array.isArray(chart.tables)) return empty();
  const results = [];
  const counts = new Map();
  for (const [name, rows] of Object.entries(chart.tables)) {
    if (!Array.isArray(rows)) continue;
    for (const row of rows) {
      if (!row || typeof row !== 'object' || Array.isArray(row)) continue;
      const fields = clinicalSearchFields(row,chart.dictionary,name);
      if (!matchesClinicalQuery(row,query,chart.dictionary,name)) continue;
      counts.set(name, (counts.get(name) || 0) + 1);
      if (table && name !== table) continue;
      // Prefer the field containing the most query tokens. Source prose wins
      // ties, so note/report results open around meaningful matching text.
      const ranked = fields.map(([field, value], index) => ({ field, value: String(value), index,
        matches: countMatches(String(value), terms), preference: preferredTextFields.indexOf(field) }));
      ranked.sort((a, b) => b.matches - a.matches ||
        (a.preference < 0 ? 99 : a.preference) - (b.preference < 0 ? 99 : b.preference) || a.index - b.index);
      const match = ranked[0];
      const sourceTitle = titleFields.map(field => row[field]).find(value => typeof value === 'string' && value.trim());
      results.push({ table: name, row, title: sourceTitle ? recordTitle(chart.dictionary,row,name,human) : dictionaryLabel(chart.dictionary,'tables',name,key=>tableTitles[key] || human(key)),
        excerpt: excerpt(match.value, terms), matchedField: match.field });
    }
  }
  results.sort((a, b) => timestamp(b.row.available_time) - timestamp(a.row.available_time) ||
    timestamp(b.row.event_time) - timestamp(a.row.event_time) ||
    a.table.localeCompare(b.table) || String(a.row.row_id || '').localeCompare(String(b.row.row_id || '')));
  const start = boundedInteger(offset, 0, Number.MAX_SAFE_INTEGER);
  const size = boundedInteger(limit, SEARCH_PAGE_LIMIT, SEARCH_PAGE_LIMIT);
  return { hits: results.slice(start, start + size), total: results.length,
    facets: [...counts].map(([name, count]) => ({ table: name, count })).sort((a, b) => compareKeys(chart.dictionary,'tables',a.table,b.table)) };
}
