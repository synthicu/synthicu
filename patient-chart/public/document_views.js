import { availableSourceRows } from "./review_model.js";
import { matchesClinicalQuery } from "./review_search.js";
import { medicationWindowRows, medicationValue, isNoGrowth } from "./chart_helpers.js";
import { displayCode, displayMedication, displayUnit, dictionaryLabel, compareKeys, tableForRow } from "./dictionary.js";
/* Read-only document workspaces. Inputs must already be filtered by the server. */
const TABLE_LABELS = {
  patients: "Patient record",
  admissions: "Admission",
  discharges: "Discharge",
  chart_events: "Observation",
  lab_results: "Laboratory",
  orders: "Order",
  micro_results: "Microbiology",
  imaging_reports: "Imaging",
  medication_administrations: "Administration",
  fluid_io: "Fluid volume",
  procedures: "Procedure",
  conditions: "Recorded condition",
  notes: "Note",
};
const safe = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (character) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" })[
        character
      ],
  );
const h = (name, attributes, body = "") =>
  "<" +
  name +
  Object.entries(attributes || {})
    .filter(
      ([, value]) => value !== false && value !== null && value !== undefined,
    )
    .map(
      ([key, value]) =>
        " " + key + (value === true ? "" : '="' + safe(value) + '"'),
    )
    .join("") +
  ">" +
  body +
  "</" +
  name +
  ">";
const div = (className, body, attributes = {}) =>
  h("div", { class: className, ...attributes }, body);
const button = (body, attributes = {}) =>
  h("button", { type: "button", ...attributes }, body);
const numeric = (value) => typeof value === "number" && Number.isFinite(value);
const code = (c,table,column,value,row={}) => displayCode(c.chart.dictionary,table,column,value,row,c.human);
const status = (c,row) => code(c,tableForRow(row),"status",row.status,row);
const excerpt = (value, length = 110) => {
  const text = String(value || "")
    .replace(/\s+/g, " ")
    .trim();
  return text.length > length ? text.slice(0, length) + "…" : text;
};
const queryMatches = (row,query,c) => matchesClinicalQuery(row,query,c?.chart.dictionary);
const chronological = (a, b, c) =>
  c.stamp(a.available_time) - c.stamp(b.available_time) ||
  c.stamp(a.event_time) - c.stamp(b.event_time) ||
  String(a.row_id).localeCompare(String(b.row_id));
const readableTime = (value, c, short = false) =>
  value
    ? h("time", { datetime: value, title: value }, c.esc(c.fmt(value, short)))
    : h("span", { class: "doc-missing" }, "Not supplied");

function sourceTimes(row, c) {
  return div(
    "doc-time-pair",
    div("", h("span", {}, "Event") + readableTime(row.event_time, c)) +
      div("", h("span", {}, "Available") + readableTime(row.available_time, c)),
  );
}
function sourceAction(table, row, c) {
  return div(
    "doc-source-action",
    c.link(table, row, "Source record") +
      h("span", {}, "Exact timestamps and every supplied field"),
  );
}
function option(value, label, current) {
  return h("option", { value, selected: value === current }, safe(label));
}
function selectControl(name, label, choices, current = "") {
  return h(
    "label",
    { class: "doc-select-label" },
    h("span", {}, safe(label)) +
      h(
        "select",
        { name, "aria-label": label },
        choices.map(([value, text]) => option(value, text, current)).join(""),
      ),
  );
}
function filters(c, options) {
  const search = h(
    "label",
    { class: "doc-search" },
    h("span", { class: "sr-only" }, safe(options.searchLabel)) +
      '<input type="search" name="doc_query" value="' +
      safe(c.route.q) +
      '" placeholder="' +
      safe(options.searchLabel) +
      '" aria-label="' +
      safe(options.searchLabel) +
      '">' +
      h(
        "button",
        {
          type: "submit",
          class: "doc-search-submit",
          "aria-label": "Apply search",
        },
        '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"></circle><path d="m12.5 12.5 4 4"></path></svg>',
      ),
  );
  const choices = options.types
    ? selectControl(
        "doc_type",
        options.typeLabel || "Type",
        [
          ["", options.allTypes || "All types"],
          ...options.types.map((value) => [value, options.table ? code(c,options.table,options.typeField,value) : value==='report' ? 'Report' : value==='request' ? 'Request' : c.human(value)]),
        ],
        c.route.type,
      )
    : "";
  const groups = options.groups
    ? selectControl(
        "doc_group",
        "Author role",
        [
          ["", "All roles"],
          ...options.groups.map((value) => [value, code(c,"notes","author_role",value)]),
        ],
        c.route.group,
      )
    : "";
  const sort = options.sort
    ? selectControl(
        "doc_sort",
        "Order by",
        [
          ["available", "Availability time"],
          ["event", "Event time"],
        ],
        c.route.sort === "event" ? "event" : "available",
      )
    : "";
  const clear =
    c.route.q || c.route.type || (options.groups && c.route.group)
      ? button("Clear", { class: "doc-clear", "data-doc-clear": true })
      : "";
  return h(
    "form",
    { class: "doc-filters", "data-doc-filters": true },
    search + choices + groups + sort + clear,
  );
}
function readerHeading(title, subtitle, tools, c) {
  return div(
    "doc-reader-heading",
    div(
      "",
      h("h3", { tabindex: "-1", "data-doc-heading": true }, c.esc(title)) +
        (subtitle ? h("p", {}, subtitle) : ""),
    ) + div("doc-reader-tools", tools || ""),
  );
}
function backToIndex(label = "Back to list") {
  return button("← " + safe(label), {
    class: "doc-back",
    "data-doc-back": true,
  });
}
function workbench(kind, index, reader, selected) {
  return div("documents-workbench " + kind + "-workbench", index + reader, {
    "data-document-workbench": kind,
    "data-selection": selected ? "true" : "false",
  });
}
function indexPanel(title, count, rows, hint = "") {
  return h(
    "section",
    { class: "doc-index", "aria-label": title },
    div(
      "doc-index-heading",
      h("h3", {}, safe(title)) + h("span", { class: "doc-count" }, safe(count)),
    ) +
      (hint ? h("p", { class: "doc-index-hint" }, safe(hint)) : "") +
      div("doc-index-scroll table-scroll", rows, {
        "data-doc-list": true,
        tabindex: "0",
      }),
  );
}
function emptyReader(c, title, text) {
  return h(
    "section",
    { class: "doc-reader doc-reader-empty" },
    c.empty(title, text),
  );
}
function unavailableDocumentReader(c, label, backLabel) {
  return h(
    "section",
    { class: "doc-reader", "aria-label": label + " reader" },
    backToIndex(backLabel) +
      readerHeading("Requested record unavailable", "", "", c) +
      c.empty(
        "This record cannot be opened in the current view",
        "The requested record or report stage is unavailable or is excluded by the current filters. No other record has been substituted.",
      ),
  );
}
function noteRows(c) {
  return c
    .data("notes")
    .filter(
      (row) =>
        (!c.route.type || row.note_type === c.route.type) &&
        (!c.route.group || row.author_role === c.route.group) &&
        queryMatches(row, c.route.q,c),
    )
    .sort((a, b) => chronological(b, a, c));
}
function noteVersions(row, c) {
  const available = c.chart.history?.notes || [];
  const byId = new Map(available.map((version) => [version.row_id, version]));
  const ids = new Set();
  const versions = [];
  let version = row;
  while (version && !ids.has(version.row_id)) {
    ids.add(version.row_id);
    versions.push(version);
    version = byId.get(version.supersedes_row_id);
  }
  return versions.sort((a, b) => chronological(a, b, c));
}

export function noteDestination(chart, rowId) {
  if (!rowId) return null;
  const current = chart?.tables?.notes || [];
  const direct = current.find((row) => row.row_id === rowId);
  if (direct) return { selected: direct.row_id, version: rowId };
  const byId = new Map(
    (chart?.history?.notes || []).map((row) => [row.row_id, row]),
  );
  const owners = current.filter((row) => {
    const visited = new Set();
    let version = row;
    while (version && !visited.has(version.row_id)) {
      if (version.row_id === rowId) return true;
      visited.add(version.row_id);
      version = byId.get(version.supersedes_row_id);
    }
    return false;
  });
  return owners.length === 1
    ? { selected: owners[0].row_id, version: rowId }
    : null;
}
/** Bounded Myers comparison. Spans always concatenate to the original source text. */
export function recordedTextDiff(before, after) {
  before = String(before ?? "");
  after = String(after ?? "");
  const unchanged = (status) => ({
    status,
    changes: 0,
    before: [{ text: before, change: 0 }],
    after: [{ text: after, change: 0 }],
  });
  if (before === after) return unchanged("identical");
  if (before.length + after.length > 200000) return unchanged("limited");
  const a = before.match(/\s+|[^\s]+/gu) || [],
    b = after.match(/\s+|[^\s]+/gu) || [];
  if (a.length + b.length > 24000) return unchanged("limited");
  let prefix = 0,
    suffix = 0;
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix])
    prefix++;
  while (
    suffix < a.length - prefix &&
    suffix < b.length - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  )
    suffix++;
  const left = a.slice(prefix, a.length - suffix),
    right = b.slice(prefix, b.length - suffix);
  const trace = [],
    frontier = new Map([[1, 0]]);
  let work = 0,
    found = false;
  for (
    let distance = 0;
    distance <= left.length + right.length && distance <= 600;
    distance++
  ) {
    trace.push(new Map(frontier));
    for (let diagonal = -distance; diagonal <= distance; diagonal += 2) {
      if (++work > 1000000) return unchanged("limited");
      const down = frontier.get(diagonal + 1) ?? -Infinity,
        across = frontier.get(diagonal - 1) ?? -Infinity;
      let x =
        diagonal === -distance || (diagonal !== distance && across < down)
          ? down
          : across + 1;
      let y = x - diagonal;
      while (x < left.length && y < right.length && left[x] === right[y]) {
        x++;
        y++;
        if (++work > 1000000) return unchanged("limited");
      }
      frontier.set(diagonal, x);
      if (x >= left.length && y >= right.length) {
        found = true;
        break;
      }
    }
    if (found) break;
  }
  if (!found) return unchanged("limited");
  const reverse = [];
  let x = left.length,
    y = right.length;
  for (let distance = trace.length - 1; distance >= 0; distance--) {
    const previous = trace[distance],
      diagonal = x - y;
    const previousDiagonal =
      diagonal === -distance ||
      (diagonal !== distance &&
        (previous.get(diagonal - 1) ?? -Infinity) <
          (previous.get(diagonal + 1) ?? -Infinity))
        ? diagonal + 1
        : diagonal - 1;
    const previousX = previous.get(previousDiagonal) ?? 0,
      previousY = previousX - previousDiagonal;
    while (x > previousX && y > previousY) {
      reverse.push({ kind: "same", text: left[--x] });
      y--;
    }
    if (!distance) break;
    if (x === previousX) reverse.push({ kind: "add", text: right[--y] });
    else reverse.push({ kind: "remove", text: left[--x] });
  }
  const operations = [
    { kind: "same", text: a.slice(0, prefix).join("") },
    ...reverse.reverse(),
    { kind: "same", text: suffix ? a.slice(a.length - suffix).join("") : "" },
  ];
  const result = { status: "compared", changes: 0, before: [], after: [] };
  let inChange = false;
  function append(side, text, change) {
    const last = result[side].at(-1);
    if (last?.change === change) last.text += text;
    else result[side].push({ text, change });
  }
  for (const operation of operations) {
    if (!operation.text) continue;
    if (operation.kind === "same") {
      inChange = false;
      append("before", operation.text, 0);
      append("after", operation.text, 0);
    } else {
      if (!inChange) result.changes++;
      inChange = true;
      append(
        operation.kind === "remove" ? "before" : "after",
        operation.text,
        result.changes,
      );
    }
  }
  return result;
}

function noteBody(row, c, spans = null, side = "") {
  return h(
    "article",
    { class: "doc-note-body" },
    row.text
      ? h(
          "div",
          { class: "doc-original-text" },
          highlightSource(row.text, c, spans, side),
        )
      : h("p", { class: "doc-missing" }, "No text supplied for this version."),
  );
}
function highlightSource(value, c, spans = null, side = "") {
  const text = String(value || "");
  const query = String(c.route.q || "");
  let position = 0;
  const ranges = (spans || [])
    .map((span) => {
      const range = {
        ...span,
        start: position,
        end: position + span.text.length,
      };
      position = range.end;
      return range;
    })
    .filter((span) => span.change);
  function sourceRange(start, end) {
    let html = "",
      cursor = start;
    for (const span of ranges.filter(
      (span) => span.end > start && span.start < end,
    )) {
      const from = Math.max(start, span.start),
        to = Math.min(end, span.end);
      html +=
        c.esc(text.slice(cursor, from)) +
        h(
          "mark",
          {
            class: "doc-diff-" + side,
            "data-doc-change": span.change,
            "data-doc-change-side": side,
            title:
              side === "before"
                ? "Removed from the next recorded version"
                : "Added in the selected recorded version",
          },
          c.esc(text.slice(from, to)),
        );
      cursor = to;
    }
    return html + c.esc(text.slice(cursor, end));
  }
  if (!query.trim()) return sourceRange(0, text.length);
  const metacharacters = "^$.*+?()[]{}|" + String.fromCharCode(92);
  const literal = [...query]
    .map((character) =>
      metacharacters.includes(character)
        ? String.fromCharCode(92) + character
        : character,
    )
    .join("");
  const expression = new RegExp(literal, "giu");
  let html = "",
    offset = 0;
  for (const match of text.matchAll(expression)) {
    html +=
      sourceRange(offset, match.index) +
      h(
        "mark",
        {
          class: "doc-query-match",
          tabindex: "-1",
          "data-doc-match": true,
        },
        sourceRange(match.index, match.index + match[0].length),
      );
    offset = match.index + match[0].length;
  }
  return html + sourceRange(offset, text.length);
}
function notesView(c) {
  const rows = noteRows(c);
  const requested = c.route.selected || c.route.version;
  const destination = requested ? noteDestination(c.chart, requested) : null;
  const selected = requested
    ? rows.find((row) => row.row_id === destination?.selected)
    : rows[0];
  const typeChoices = [
    ...new Set(
      c
        .data("notes")
        .map((row) => row.note_type)
        .filter(Boolean),
    ),
  ].sort((a,b)=>compareKeys(c.chart.dictionary,"note_types",a,b));
  const authorChoices = [
    ...new Set(
      c
        .data("notes")
        .map((row) => row.author_role)
        .filter(Boolean),
    ),
  ].sort((a,b)=>compareKeys(c.chart.dictionary,"author_roles",a,b));
  const controls = filters(c, {
    searchLabel: "Search available notes",
    table: "notes", typeField: "note_type",
    types: typeChoices,
    groups: authorChoices,
  });
  const list = rows
    .map((row) =>
      button(
        div(
          "doc-index-top",
          h("strong", {}, c.esc(code(c,"notes","note_type",row.note_type,row))) + c.badge(status(c,row)),
        ) +
          div(
            "doc-index-meta",
            h(
              "span",
              {},
              c.esc(code(c,"notes","author_role",row.author_role,row) ?? "Role unavailable"),
            ) + readableTime(row.event_time, c),
          ) +
          h("p", { class: "doc-index-excerpt" }, c.esc(excerpt(row.text))) +
          h(
            "span",
            { class: "doc-index-availability" },
            "Available " + readableTime(row.available_time, c),
          ),
        {
          class: "doc-index-row" + (row === selected ? " is-selected" : ""),
          "data-doc-select": row.row_id,
          "aria-current": row === selected ? "true" : null,
        },
      ),
    )
    .join("");
  const index = indexPanel(
    "Notes",
    rows.length,
    list ||
      c.empty(
        "No matching notes",
        "Search and filters cover only current versions available at this cutoff.",
      ),
    "Current recorded versions · newest available first",
  );
  const unavailable = () =>
    controls +
    workbench(
      "notes",
      index,
      h(
        "section",
        { class: "doc-reader", "aria-label": "Note reader" },
        backToIndex("Notes") +
          readerHeading("Requested note unavailable", "", "", c) +
          c.empty(
            "This note cannot be opened in the current view",
            "The requested note or version is unavailable, has no unique current chain, or is excluded by the current filters. No other note has been substituted.",
          ),
      ),
      true,
    );
  if (requested && !selected) return unavailable();
  if (!selected)
    return (
      controls +
      workbench(
        "notes",
        index,
        emptyReader(
          c,
          "Choose an available note",
          "No matching note is available.",
        ),
        false,
      )
    );
  const versions = noteVersions(selected, c);
  const shownId = c.route.version || destination?.version || selected.row_id;
  const shown = versions.find((version) => version.row_id === shownId);
  if (!shown) return unavailable();
  const previous = versions.find(
    (version) =>
      version.row_id === shown.supersedes_row_id &&
      version.row_id !== shown.row_id,
  );
  const noteIndex = rows.indexOf(selected);
  const moveButtons =
    button("← Previous", {
      class: "doc-step",
      "data-doc-step": "-1",
      disabled: noteIndex === 0,
    }) +
    h(
      "span",
      { class: "doc-reader-position" },
      noteIndex + 1 + " of " + rows.length,
    ) +
    button("Next →", {
      class: "doc-step",
      "data-doc-step": "1",
      disabled: noteIndex === rows.length - 1,
    });
  const versionControl = h(
    "label",
    { class: "doc-version-select" },
    h("span", {}, "Recorded version") +
      h(
        "select",
        { "data-doc-version": true, "aria-label": "Available note version" },
        versions
          .map((version) =>
            option(
              version.row_id,
              c.fmt(version.available_time) +
                " UTC · " +
                status(c,version) +
                (version.row_id === selected.row_id
                  ? " · current at cutoff"
                  : ""),
              shown.row_id,
            ),
          )
          .join(""),
      ),
  );
  const compareControl = button(
    c.route.compare === "1" ? "Single version" : "Compare previous",
    {
      class: "doc-compare-button",
      "data-doc-compare": true,
      disabled: !previous,
      "aria-pressed": c.route.compare === "1" ? "true" : "false",
    },
  );
  const diff =
    c.route.compare === "1" && previous
      ? recordedTextDiff(previous.text, shown.text)
      : null;
  const diffTools = diff
    ? div(
        "doc-diff-toolbar",
        div(
          "doc-diff-legend",
          h("span", { class: "doc-diff-before" }, "Removed") +
            h("span", { class: "doc-diff-after" }, "Added") +
            h(
              "span",
              { "data-doc-change-status": true, "aria-live": "polite" },
              diff.status === "limited"
                ? "Highlighting limit reached; complete recorded texts remain below."
                : diff.status === "identical"
                  ? "Recorded texts are identical."
                  : diff.changes +
                    " recorded text change" +
                    (diff.changes === 1 ? "" : "s"),
            ),
        ) +
          div(
            "doc-diff-actions",
            button("← Previous change", {
              "data-doc-change-step": "-1",
              disabled: !diff.changes,
            }) +
              button("Next change →", {
                "data-doc-change-step": "1",
                disabled: !diff.changes,
              }),
          ),
      )
    : "";
  const comparison =
    c.route.compare === "1" && previous
      ? diffTools +
        div(
          "doc-version-comparison",
          h(
            "section",
            {},
            div(
              "doc-version-title",
              h("strong", {}, "Previous recorded version") +
                readableTime(previous.available_time, c) +
                c.badge(status(c,previous)),
            ) + noteBody(previous, c, diff.before, "before"),
          ) +
            h(
              "section",
              {},
              div(
                "doc-version-title",
                h("strong", {}, "Selected recorded version") +
                  readableTime(shown.available_time, c) +
                  c.badge(status(c,shown)),
              ) + noteBody(shown, c, diff.after, "after"),
            ),
        )
      : noteBody(shown, c);
  const matchTools = c.route.q
    ? div(
        "doc-match-bar",
        h(
          "span",
          { "data-doc-match-status": true, "aria-live": "polite" },
          "Matches in recorded text",
        ) +
          div(
            "",
            button("↑ Previous match", { "data-doc-match-step": "-1" }) +
              button("Next match ↓", { "data-doc-match-step": "1" }),
          ),
        { "data-doc-match-controls": true },
      )
    : "";
  const reader = h(
    "section",
    { class: "doc-reader", "aria-label": "Note reader" },
    backToIndex("Notes") +
      readerHeading(
        code(c,"notes","note_type",shown.note_type,shown),
        c.esc(code(c,"notes","author_role",shown.author_role,shown) ?? "Author role unavailable") +
          " · " +
          c.badge(status(c,shown)),
        moveButtons + c.link("notes", shown, "Source"),
        c,
      ) +
      sourceTimes(shown, c) +
      div("doc-version-toolbar", versionControl + compareControl) +
      (shown.row_id !== selected.row_id
        ? div(
            "doc-record-notice",
            "An earlier recorded version is selected. The source text is shown without reconstruction.",
          )
        : "") +
      matchTools +
      comparison +
      sourceAction("notes", shown, c) +
      h(
        "p",
        { class: "doc-footnote" },
        "Arrow keys move through the note index. The signed names are in the note text; the structured field holds only the role. Event time is not a signing time.",
      ),
  );
  return controls + workbench("notes", index, reader, Boolean(requested));
}
function microGroups(c) {
  const groups = new Map();
  function group(key) {
    if (!groups.has(key))
      groups.set(key, { key, specimen: null, reports: [], orders: [] });
    return groups.get(key);
  }
  for (const row of c.data("micro_results")) {
    const entry = group(row.specimen_id || "report:" + row.row_id);
    entry.specimen = row.specimen_id || null;
    entry.reports.push(row);
  }
  for (const row of c
    .data("orders")
    .filter((order) => order.order_type === "micro")) {
    const entry = group(row.specimen_id || "order:" + row.row_id);
    entry.specimen = row.specimen_id || null;
    entry.orders.push(row);
  }
  return [...groups.values()]
    .map((entry) => ({
      ...entry,
      reports: entry.reports.sort((a, b) => chronological(a, b, c)),
      latest: Math.max(
        ...entry.reports
          .concat(entry.orders)
          .map((row) => c.stamp(row.available_time)),
      ),
    }))
    .filter(
      (entry) =>
        (!c.route.type ||
          entry.reports.some((row) => row.specimen_type === c.route.type)) &&
        (!c.route.q ||
          entry.reports
            .concat(entry.orders)
            .some((row) => queryMatches(row, c.route.q,c))),
    )
    .sort((a, b) => b.latest - a.latest || a.key.localeCompare(b.key));
}
function medicineContext(c, selected, chosen) {
  const start=chosen?.event_time || selected.orders[0]?.collect_time || selected.orders[0]?.event_time;
  const end=chosen?.available_time || selected.orders[0]?.available_time || start;
  const rows = medicationWindowRows(c.data("medication_administrations"),start,end)
    .sort((a, b) => chronological(b, a, c));
  return h(
    "aside",
    {
      class: "doc-medicine-context",
      "aria-label": "Medicines in the selected report interval",
    },
    div(
      "doc-index-heading",
      h("h3", {}, "Medicines") + h("span", { class: "doc-count" }, rows.length),
    ) +
      h(
        "p",
        { class: "doc-context-caption" },
        `Recorded intervals from collection/event ${c.fmt(start)} through report availability ${c.fmt(end)} UTC. Source knowledge remains at the chart cutoff.`,
      ) +
      div(
        "doc-context-scroll",
        rows
          .map((row) =>
            h(
              "article",
              { class: "doc-medicine-row" },
              c.link("medication_administrations", row, code(c,"medication_administrations","drug_key",row.drug_key,row)) +
                c.badge(status(c,row)) +
                h(
                  "p",
                  {},
                  c.esc(
                    displayMedication(c.chart.dictionary,row,c.number),
                  ) +
                    " · " +
                    c.esc(code(c,"medication_administrations","route",row.route,row) ?? "Route not supplied"),
                ) +
                (numeric(row.rate) && numeric(row.dose)
                  ? h("p", {}, "Recorded dose " + c.esc(c.number(row.dose) + " " + (displayUnit(c.chart.dictionary,row,"dose_unit") ?? "Dose unit not supplied")))
                  : "") +
                h("small", {}, "Start " + readableTime(row.start_time, c)) +
                h(
                  "small",
                  {},
                  "Available " + readableTime(row.available_time, c),
                ),
            ),
          )
          .join("") ||
          c.empty(
            "No administration records",
            "No recorded administration interval overlaps this selected collection-to-report interval. This does not establish absence of treatment.",
          ),
      ) +
      h(
        "p",
        { class: "doc-footnote" },
        "Only recorded intervals overlapping this selected report interval are shown, including carry-in. Unknown ends do not prove ongoing treatment. Drug classes are not inferred. Co-display does not establish a medicine–organism relationship or a prescription.",
      ),
  );
}
function selectedMicroGroup(c, groups) {
  if (c.route.selected)
    return groups.find((entry) => entry.key === c.route.selected);
  if (c.route.version)
    return groups.find((entry) =>
      entry.reports.some((row) => row.row_id === c.route.version),
    );
  return groups[0];
}
function microView(c) {
  const groups = microGroups(c);
  const selected = selectedMicroGroup(c, groups);
  const types = [
    ...new Set(
      c
        .data("micro_results")
        .map((row) => row.specimen_type)
        .filter(Boolean),
    ),
  ].sort((a,b)=>compareKeys(c.chart.dictionary,"specimens",a,b));
  const controls = filters(c, {
    table: "micro_results", typeField: "specimen_type",
    searchLabel: "Search specimens or reports",
    types,
    typeLabel: "Specimen",
  });
  const list = groups
    .map((entry) => {
      const latest = entry.reports.at(-1);
      const title = latest?.specimen_type
        ? code(c,"micro_results","specimen_type",latest.specimen_type,latest)
        : code(c,"orders","order_key",entry.orders[0]?.order_key) ?? "Unlinked report";
      return button(
        div(
          "doc-index-top",
          h("strong", {}, c.esc(title)) +
            c.badge(
              latest ? status(c,latest) : "Request recorded",
              latest ? "" : "amber",
            ),
        ) +
          h(
            "span",
            { class: "doc-specimen-id" },
            c.esc(entry.specimen || "Specimen ID unavailable"),
          ) +
          div(
            "doc-index-meta",
            h("span", {}, entry.reports.length + " available report stages") +
              readableTime(
                latest?.available_time || entry.orders[0]?.available_time,
                c,
              ),
          ),
        {
          class: "doc-index-row" + (entry === selected ? " is-selected" : ""),
          "data-doc-select": entry.key,
          "aria-current": entry === selected ? "true" : null,
        },
      );
    })
    .join("");
  const index = indexPanel(
    "Specimens & requests",
    groups.length,
    list || c.empty("No matching specimens"),
    "Latest available activity first",
  );
  const unavailable = () =>
    controls +
    workbench(
      "micro",
      index,
      unavailableDocumentReader(c, "Specimen", "Specimens"),
      true,
    );
  if ((c.route.selected || c.route.version) && !selected) return unavailable();
  if (!selected)
    return (
      controls +
      workbench(
        "micro",
        index,
        emptyReader(
          c,
          "No specimen selected",
          "Available specimen reports and requests appear here.",
        ),
        false,
      )
    );
  const chosen = c.route.version
    ? selected.reports.find((row) => row.row_id === c.route.version)
    : selected.reports.at(-1);
  if (c.route.version && !chosen) return unavailable();
  const stageList = selected.reports.length
    ? div(
        "doc-stage-list",
        selected.reports
          .map((row, index) =>
            button(
              h("span", { class: "doc-stage-marker" }, index + 1) +
                div(
                  "",
                  h("strong", {}, c.esc(code(c,"micro_results","stage",row.stage,row) ?? "Report")) +
                    (row.organism_key
                      ? h("span", {}, c.esc((isNoGrowth(row.organism_key) ? "Result: " : "")+code(c,"micro_results","organism_key",row.organism_key,row)))
                      : "") +
                    h(
                      "span",
                      {},
                      readableTime(row.available_time, c) +
                        " · " +
                        c.badge(status(c,row)),
                    ),
                ),
              {
                class: "doc-stage" + (row === chosen ? " is-selected" : ""),
                "data-doc-report": row.row_id,
                "aria-current": row === chosen ? "true" : null,
              },
            ),
          )
          .join(""),
      )
    : "";
  const report = chosen
    ? div(
        "doc-micro-report",
        div(
          "doc-report-label",
          h("h4", {}, c.esc(code(c,"micro_results","stage",chosen.stage,chosen) ?? "Available report")) +
            c.badge(status(c,chosen)),
        ) +
          sourceTimes(chosen, c) +
          (chosen.value_text
            ? h("div", { class: "doc-original-text" }, c.esc(chosen.value_text))
            : "") +
          (chosen.organism_key
            ? div(
                "doc-organism",
                h("span", {}, isNoGrowth(chosen.organism_key) ? "Recorded result" : "Recorded organism") +
                  h("strong", {}, c.esc(code(c,"micro_results","organism_key",chosen.organism_key,chosen))),
              )
            : "") +
          (chosen.susceptibilities != null
            ? h(
                "section",
                { class: "doc-susceptibility" },
                h("h4", {}, "Recorded susceptibility detail") +
                  c.table(
                    ["Recorded susceptibility", "Raw source pair"],
                    chosen.susceptibilities.split(";").map(entry =>
                      '<tr><th scope="row">'+c.esc(code(c,"micro_results","susceptibilities",entry,chosen))+'</th><td>'+c.esc(entry === "" ? '\"\" (empty string)' : entry)+'</td></tr>'),
                    "Susceptibilities for selected organism and report",
                  ) +
                  h(
                    "p",
                    { class: "doc-footnote" },
                    "Names decode supplied keys; raw pairs remain inspectable. No treatment interpretation is added.",
                  ),
              )
            : h(
                "p",
                { class: "doc-missing" },
                "No susceptibility detail is supplied in this report stage.",
              )) +
          (chosen.comment
            ? div(
                "doc-source-comment",
                h("h4", {}, "Source comment") +
                  h("p", { class: "doc-original-text" }, c.esc(chosen.comment)),
              )
            : "") +
          sourceAction("micro_results", chosen, c),
      )
    : c.empty(
        "No report available at this cutoff",
        "A recorded request does not establish a positive or negative result.",
      );
  const requests = selected.orders.length
    ? div(
        "doc-linked-requests",
        h(
          "h4",
          {},
          selected.specimen
            ? "Explicitly linked source requests"
            : "Recorded request",
        ) +
          selected.orders
            .map((order) =>
              div(
                "doc-request-row",
                c.link("orders", order, code(c,"orders","order_key",order.order_key,order)) +
                  c.badge(status(c,order)) +
                  h(
                    "small",
                    {},
                    "Requested " +
                      readableTime(order.event_time, c) +
                      " · Collection " +
                      readableTime(order.collect_time, c),
                  ),
              ),
            )
            .join(""),
      )
    : h(
        "p",
        { class: "doc-missing" },
        "No request with this specimen identifier is supplied.",
      );
  const title = chosen?.specimen_type
    ? code(c,"micro_results","specimen_type",chosen.specimen_type,chosen)
    : code(c,"orders","order_key",selected.orders[0]?.order_key) ?? "Specimen report";
  const reader = h(
    "section",
    { class: "doc-reader", "aria-label": "Specimen reader" },
    backToIndex("Specimens") +
      readerHeading(
        title,
        "Specimen " + c.esc(selected.specimen || "identifier unavailable"),
        "",
        c,
      ) +
      requests +
      h(
        "h4",
        { class: "doc-subheading" },
        "Available stages · earliest to latest",
      ) +
      stageList +
      report,
  );
  return (
    controls +
    workbench(
      "micro",
      index,
      div("doc-micro-workspace", reader + medicineContext(c,selected,chosen)),
      Boolean(c.route.selected || c.route.version),
    )
  );
}
function imagingRows(c) {
  return [
    ...c
      .data("imaging_reports")
      .map((row) => ({
        kind: "report",
        table: "imaging_reports",
        row,
        key: "report:" + row.row_id,
      })),
    ...c
      .data("orders")
      .filter((row) => row.order_type === "imaging")
      .map((row) => ({
        kind: "request",
        table: "orders",
        row,
        key: "order:" + row.row_id,
      })),
  ]
    .filter(
      (entry) =>
        (!c.route.type || c.route.type === entry.kind) &&
        queryMatches(entry.row, c.route.q,c),
    )
    .sort((a, b) => chronological(b.row, a.row, c));
}
function imagingView(c) {
  const rows = imagingRows(c);
  const selected = c.route.selected
    ? rows.find((entry) => entry.key === c.route.selected)
    : rows[0];
  const controls = filters(c, {
    searchLabel: "Search imaging requests and reports",
    types: [...(c.data("imaging_reports").length ? ["report"] : []),...(c.data("orders").some(row=>row.order_type==='imaging') ? ["request"] : [])],
    allTypes: "Reports & requests",
  });
  const list = rows
    .map((entry) =>
      button(
        div(
          "doc-index-top",
          h("strong", {}, c.esc(c.titleOf(entry.row))) +
            c.badge(status(c,entry.row)),
        ) +
          div(
            "doc-index-meta",
            h(
              "span",
              { class: "doc-kind" },
              entry.kind === "report" ? "Report" : "Request",
            ) + readableTime(entry.row.event_time, c),
          ) +
          (entry.kind === "report"
            ? h(
                "p",
                { class: "doc-index-excerpt" },
                c.esc(excerpt(entry.row.text)),
              )
            : "") +
          h(
            "span",
            { class: "doc-index-availability" },
            "Available " + readableTime(entry.row.available_time, c),
          ),
        {
          class: "doc-index-row" + (entry === selected ? " is-selected" : ""),
          "data-doc-select": entry.key,
          "aria-current": entry === selected ? "true" : null,
        },
      ),
    )
    .join("");
  const index = indexPanel(
    "Imaging",
    rows.length,
    list || c.empty("No matching imaging records"),
    "Requests and reports remain separate source records",
  );
  if (c.route.selected && !selected)
    return (
      controls +
      workbench(
        "imaging",
        index,
        unavailableDocumentReader(c, "Imaging", "Imaging"),
        true,
      )
    );
  if (!selected)
    return (
      controls +
      workbench(
        "imaging",
        index,
        emptyReader(
          c,
          "Choose an imaging record",
          "Only reports available at the cutoff can be read.",
        ),
        false,
      )
    );
  const row = selected.row;
  const content =
    selected.kind === "report"
      ? h(
          "article",
          { class: "doc-imaging-body" },
          h("h4", {}, "Source report") +
            h(
              "div",
              { class: "doc-original-text" },
              c.esc(row.text || "No report text supplied."),
            ) +
            (row.coded_findings
              ? div(
                  "doc-coded-findings",
                  h("h4", {}, "Source coded findings") +
                    h(
                      "ul",
                      {},
                      row.coded_findings
                        .split(";")
                        .filter(Boolean)
                        .map((key) => h("li", {}, c.esc(code(c,"imaging_reports","coded_findings",key,row))))
                        .join(""),
                    ),
                )
              : ""),
        )
      : div(
          "doc-imaging-body",
          h("h4", {}, "Recorded request") +
            h(
              "dl",
              { class: "doc-request-details" },
              h(
                "div",
                {},
                h("dt", {}, "Request") +
                  h("dd", {}, c.esc(code(c,"orders","order_key",row.order_key,row))),
              ) +
                h(
                  "div",
                  {},
                  h("dt", {}, "Source collection time") +
                    h("dd", {}, readableTime(row.collect_time, c)),
                ) +
                h(
                  "div",
                  {},
                  h("dt", {}, "Source result time") +
                    h("dd", {}, readableTime(row.result_time, c)),
                ) +
                h(
                  "div",
                  {},
                  h("dt", {}, "Cancellation time") +
                    h("dd", {}, readableTime(row.cancelled_time, c)),
                ),
            ) +
            h(
              "p",
              { class: "doc-missing" },
              "A request does not establish that imaging was performed or that a report exists.",
            ),
        );
  const linkedId = selected.kind === "report" ? c.chart.joins?.imaging?.[row.row_id]?.order_row_id : null;
  const linkedOrder = linkedId ? c.data("orders").find(order=>order.row_id===linkedId) : null;
  const linkedReport = selected.kind === "request" ? c.data("imaging_reports").filter(report=>c.chart.joins?.imaging?.[report.row_id]?.order_row_id===row.row_id) : [];
  const relationship = linkedOrder ? div("doc-linked-requests",h("h4",{},"Validated source request")+c.link("orders",linkedOrder)) : linkedReport.length ? div("doc-linked-requests",h("h4",{},"Validated available source reports")+linkedReport.map(report=>c.link("imaging_reports",report)).join(" · ")) : "";
  const reader = h(
    "section",
    { class: "doc-reader", "aria-label": "Imaging reader" },
    backToIndex("Imaging") +
      readerHeading(
        c.titleOf(row),
        (selected.kind === "report" ? "Report" : "Request") +
          " · " +
          c.badge(status(c,row)),
        "",
        c,
      ) +
      sourceTimes(row, c) +
      relationship + content +
      div(
        "doc-record-notice",
        relationship ? "This relationship was validated from exact source collection and report availability times. No nearest-time match or authored-order link is inferred." : "No unique eligible source request/report relationship was validated. No matching relationship is inferred.",
      ) +
      sourceAction(selected.table, row, c),
  );
  return (
    controls + workbench("imaging", index, reader, Boolean(c.route.selected))
  );
}
function timelineRows(c) {
  const entries = Object.keys(TABLE_LABELS)
    .flatMap((table) => {
      const rows = availableSourceRows(c.chart,table);
      return rows.map((row) => ({ table, row }));
    })
    .filter(
      (entry) =>
        (!c.route.type || entry.table === c.route.type) &&
        queryMatches(entry.row, c.route.q,c),
    );
  const field = c.route.sort === "event" ? "event_time" : "available_time";
  return entries.sort(
    (a, b) =>
      c.stamp(b.row[field]) - c.stamp(a.row[field]) ||
      chronological(b.row, a.row, c) ||
      a.table.localeCompare(b.table),
  );
}
function lifecycleLabel(c,table,row) {
  const labels={order_cancelled:"Order cancellation",condition_resolved:"Condition resolved",error_correction:"Error correction",record_replacement:"Source replacement"};
  return (c.chart.lifecycle || []).filter(event=>event.table===table&&event.row_id===row.row_id).map(event=>h("span",{class:"doc-lifecycle"},c.esc(labels[event.kind] || "Recorded lifecycle change")+" · "+readableTime(event.at,c))).join("");
}
function timelineView(c) {
  const rows = timelineRows(c);
  const perPage = 60;
  const totalPages = Math.max(1, Math.ceil(rows.length / perPage));
  const page = Math.min(
    totalPages,
    Math.max(1, Number.parseInt(c.route.page, 10) || 1),
  );
  const shown = rows.slice((page - 1) * perPage, page * perPage);
  const field = c.route.sort === "event" ? "event_time" : "available_time";
  const groups = new Map();
  for (const entry of shown) {
    const day = String(entry.row[field]).slice(0, 10);
    if (!groups.has(day)) groups.set(day, []);
    groups.get(day).push(entry);
  }
  const filtersMarkup = h(
    "form",
    { class: "doc-filters", "data-doc-filters": true },
    h(
      "label",
      { class: "doc-search" },
      h("span", { class: "sr-only" }, "Search timeline") +
        '<input type="search" name="doc_query" aria-label="Search timeline" placeholder="Search available records" value="' +
        safe(c.route.q) +
        '">' +
        h("button", { type: "submit", class: "doc-search-submit" }, "Find"),
    ) +
      selectControl(
        "doc_type",
        "Record type",
        [
          ["", "All record types"],
          ...Object.entries(TABLE_LABELS).filter(([key])=>availableSourceRows(c.chart,key).length).sort(([a],[b])=>compareKeys(c.chart.dictionary,"tables",a,b)).map(([key, value]) => [key, dictionaryLabel(c.chart.dictionary,"tables",key,()=>value)]),
        ],
        c.route.type,
      ) +
      selectControl(
        "doc_sort",
        "Order by",
        [
          ["available", "Availability time"],
          ["event", "Event time"],
        ],
        field === "event_time" ? "event" : "available",
      ) +
      (c.route.q || c.route.type
        ? button("Clear", { class: "doc-clear", "data-doc-clear": true })
        : ""),
  );
  const content = [...groups]
    .map(([day, entries]) =>
      h(
        "section",
        { class: "doc-timeline-day" },
        h(
          "h3",
          {},
          c.esc(day) + h("span", {}, entries.length + " records shown"),
        ) +
          h(
            "ol",
            {},
            entries
              .map(({ table, row }) =>
                h(
                  "li",
                  { class: "doc-timeline-row" },
                  div(
                    "doc-timeline-clock",
                    readableTime(row[field], c, true) + h("small", {}, "UTC"),
                  ) +
                    div(
                      "doc-timeline-entry",
                      div(
                        "doc-timeline-top",
                        h(
                          "span",
                          { class: "doc-kind" },
                          c.esc(dictionaryLabel(c.chart.dictionary,"tables",table,key=>TABLE_LABELS[key] || key)),
                        ) +
                          c.link(table, row, c.titleOf(row)) +
                          c.badge(status(c,row)) +
                          lifecycleLabel(c,table,row) +
                          (row.superseded
                            ? h(
                                "span",
                                { class: "doc-version-tag" },
                                "Superseded at cutoff",
                              )
                            : ""),
                      ) +
                        (row.text || row.value_text
                          ? h(
                              "p",
                              { class: "doc-timeline-excerpt" },
                              c.esc(excerpt(row.text || (["chart_events","lab_results"].includes(table) ? code(c,table,"value_text",row.value_text,row) : row.value_text), 150)),
                            )
                          : numeric(row.value_num)
                            ? h(
                                "p",
                                { class: "doc-timeline-value" },
                                c.esc(c.valueOf(row)),
                              )
                            : "") +
                        sourceTimes(row, c),
                    ),
                ),
              )
              .join(""),
          ),
      ),
    )
    .join("");
  const pagination =
    totalPages > 1
      ? div(
          "doc-pagination",
          button("← Newer page", {
            "data-doc-page": page - 1,
            disabled: page === 1,
          }) +
            h(
              "span",
              {},
              "Page " +
                page +
                " of " +
                totalPages +
                " · " +
                rows.length +
                " available records",
            ) +
            button("Older page →", {
              "data-doc-page": page + 1,
              disabled: page === totalPages,
            }),
        )
      : "";
  return (
    filtersMarkup +
    div(
      "doc-timeline-toolbar",
      h(
        "p",
        {},
        "Newest first by " +
          (field === "event_time" ? "event time" : "information availability") +
          ". Both timestamps remain visible.",
      ) + h("span", { class: "doc-count" }, rows.length + " records"),
    ) +
    (content || c.empty("No matching timeline records")) +
    pagination
  );
}

export function renderDocumentView(section, context) {
  if (section === "notes") return notesView(context);
  if (section === "micro") return microView(context);
  if (section === "imaging") return imagingView(context);
  if (section === "timeline") return timelineView(context);
  return null;
}

export function bindDocumentViews(root, c) {
  const selectedNoteId =
    noteDestination(c.chart, c.route.selected || c.route.version)?.selected ||
    noteRows(c)[0]?.row_id ||
    "";
  const index = root.querySelector(".doc-index-scroll");
  if (index && history.state?.documentIndexScroll)
    index.scrollTop = history.state.documentIndexScroll;
  const reader = root.querySelector(".doc-reader");
  const changes = [
    ...new Set(
      [...root.querySelectorAll("[data-doc-change]")].map(
        (element) => element.dataset.docChange,
      ),
    ),
  ].sort((a, b) => Number(a) - Number(b));
  let changeIndex = -1;
  root.querySelectorAll("[data-doc-change-step]").forEach((control) =>
    control.addEventListener("click", () => {
      if (!changes.length) return;
      const direction = Number(control.dataset.docChangeStep);
      changeIndex =
        changeIndex < 0
          ? direction > 0
            ? 0
            : changes.length - 1
          : (changeIndex + direction + changes.length) % changes.length;
      const id = changes[changeIndex];
      const matching = [...root.querySelectorAll("[data-doc-change]")].filter(
        (element) => element.dataset.docChange === id,
      );
      root
        .querySelectorAll("[data-doc-change]")
        .forEach((element) =>
          element.classList.toggle(
            "is-active",
            element.dataset.docChange === id,
          ),
        );
      (
        matching.find((element) => element.dataset.docChangeSide === "after") ||
        matching[0]
      )?.scrollIntoView({ block: "center" });
      const status = root.querySelector("[data-doc-change-status]");
      if (status)
        status.textContent =
          "Change " +
          (changeIndex + 1) +
          " of " +
          changes.length +
          " · exact recorded text";
    }),
  );
  if (reader && history.state?.documentReaderScroll)
    reader.scrollTop = history.state.documentReaderScroll;
  const matches = [...root.querySelectorAll(".doc-reader [data-doc-match]")];
  const matchStatus = root.querySelector("[data-doc-match-status]");
  const matchBar = root.querySelector("[data-doc-match-controls]");
  let matchIndex = 0;
  function showMatch(index, scroll = true) {
    if (!matches.length) return;
    matchIndex = (index + matches.length) % matches.length;
    matches.forEach((match, i) =>
      match.classList.toggle("is-active", i === matchIndex),
    );
    if (matchStatus)
      matchStatus.textContent =
        "Match " +
        (matchIndex + 1) +
        " of " +
        matches.length +
        " in recorded text";
    if (scroll)
      matches[matchIndex].scrollIntoView({ block: "center", behavior: "auto" });
  }
  if (matchBar) {
    if (!matches.length) {
      if (matchStatus)
        matchStatus.textContent =
          "The filter matches note metadata; no match in this recorded text.";
      matchBar.querySelectorAll("button").forEach((control) => {
        control.disabled = true;
      });
    } else {
      showMatch(0, false);
      requestAnimationFrame(() => {
        if (
          reader?.isConnected &&
          reader.clientHeight &&
          !history.state?.documentReaderScroll
        )
          showMatch(0);
      });
    }
    if (reader)
      reader.style.setProperty(
        "--doc-reader-head",
        (reader.querySelector(".doc-reader-heading")?.offsetHeight || 64) +
          "px",
      );
  }
  root
    .querySelectorAll("[data-doc-match-step]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        showMatch(matchIndex + Number(control.dataset.docMatchStep)),
      ),
    );
  root.querySelectorAll(".doc-reader a.record-link").forEach((link) =>
    link.addEventListener(
      "click",
      () => {
        const scroll = root.querySelector(".doc-reader")?.scrollTop || 0;
        history.replaceState(
          { ...history.state, documentReaderScroll: scroll },
          "",
          location.href,
        );
      },
      { capture: true },
    ),
  );

  function move(change, focus = null, resetScroll = false) {
    const currentList = root.querySelector(".doc-index-scroll");
    const scroll = resetScroll
      ? 0
      : currentList?.clientHeight
        ? currentList.scrollTop
        : history.state?.documentIndexScroll || 0;
    history.replaceState(
      { ...history.state, documentIndexScroll: scroll },
      "",
      location.href,
    );
    c.navigate({ ...change, record: "", table: "" });
    history.replaceState(
      { ...history.state, documentIndexScroll: scroll },
      "",
      location.href,
    );
    const nextList = root.querySelector(".doc-index-scroll");
    if (nextList) nextList.scrollTop = scroll;
    if (focus) root.querySelector(focus)?.focus({ preventScroll: true });
  }
  root
    .querySelectorAll("[data-doc-select]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        move(
          { selected: control.dataset.docSelect, version: "", compare: "" },
          "[data-doc-heading]",
        ),
      ),
    );
  root
    .querySelectorAll("[data-doc-back]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        move({ selected: "", version: "", compare: "" }, "[data-doc-list]"),
      ),
    );
  root
    .querySelectorAll("[data-doc-version]")
    .forEach((control) =>
      control.addEventListener("change", () =>
        move(
          { selected: selectedNoteId, version: control.value, compare: "" },
          "[data-doc-version]",
        ),
      ),
    );
  root
    .querySelectorAll("[data-doc-report]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        move(
          {
            selected: selectedMicroGroup(c, microGroups(c))?.key || "",
            version: control.dataset.docReport,
          },
          ".doc-stage.is-selected",
        ),
      ),
    );
  root
    .querySelectorAll("[data-doc-compare]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        move(
          {
            selected: selectedNoteId,
            version:
              c.route.version ||
              (c.route.selected !== selectedNoteId ? c.route.selected : "") ||
              "",
            compare: c.route.compare === "1" ? "" : "1",
          },
          "[data-doc-compare]",
        ),
      ),
    );
  root.querySelectorAll("[data-doc-step]").forEach((control) =>
    control.addEventListener("click", () => {
      const rows = noteRows(c);
      const current = Math.max(
        0,
        rows.findIndex((row) => row.row_id === selectedNoteId),
      );
      const next = rows[current + Number(control.dataset.docStep)];
      if (next)
        move(
          { selected: next.row_id, version: "", compare: "" },
          "[data-doc-heading]",
        );
    }),
  );
  root.querySelectorAll("[data-doc-list]").forEach((list) =>
    list.addEventListener("keydown", (event) => {
      if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
      if (!event.target.closest("[data-doc-select]")) return;
      const controls = [...list.querySelectorAll("[data-doc-select]")];
      const current = controls.indexOf(
        event.target.closest("[data-doc-select]"),
      );
      const next = controls[current + (event.key === "ArrowDown" ? 1 : -1)];
      if (!next) return;
      event.preventDefault();
      move(
        { selected: next.dataset.docSelect, version: "", compare: "" },
        ".doc-index-row.is-selected",
      );
      root
        .querySelector(".doc-index-row.is-selected")
        ?.scrollIntoView({ block: "nearest" });
    }),
  );
  root.querySelectorAll("[data-doc-filters]").forEach((form) => {
    const apply = (event) => {
      event.preventDefault();
      const values = new FormData(form);
      move(
        {
          q: String(values.get("doc_query") || ""),
          type: String(values.get("doc_type") || ""),
          group: String(values.get("doc_group") || ""),
          sort: String(values.get("doc_sort") || ""),
          selected: "",
          version: "",
          compare: "",
          page: "",
        },
        null,
        true,
      );
    };
    form.addEventListener("submit", apply);
    form
      .querySelectorAll("select")
      .forEach((select) => select.addEventListener("change", apply));
  });
  root
    .querySelectorAll("[data-doc-clear]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        move(
          {
            q: "",
            type: "",
            group: "",
            selected: "",
            version: "",
            compare: "",
            page: "",
          },
          null,
          true,
        ),
      ),
    );
  root
    .querySelectorAll("[data-doc-page]")
    .forEach((control) =>
      control.addEventListener("click", () =>
        move({ page: control.dataset.docPage }, "#page-heading", true),
      ),
    );
}
