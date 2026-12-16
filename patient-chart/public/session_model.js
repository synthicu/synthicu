/** Authored content is intent/documentation only; never source physiology. */
export const KINDS = {
  note: "Note",
  diagnostic_order: "Diagnostic order",
  medication_order: "Medication order",
};
export const DISCLAIMER = "Synthetic data. Clinically unreviewed.";
// Match Python's len(str): code points, not UTF-16 units or grapheme clusters.
// Do not normalize text: combining marks and supplementary characters survive.
export const RECOVERY_JSON_LIMIT = 2000000;
export function codePointLength(value) {
  let length = 0;
  for (const ignored of String(value ?? "")) length++;
  return length;
}
export function textLimitIssue(value, limit, label = "Text") {
  const length = codePointLength(value);
  return length > limit
    ? `${label} contains ${length.toLocaleString("en-GB")} Unicode code points; the limit is ${limit.toLocaleString("en-GB")}. Remove at least ${(length - limit).toLocaleString("en-GB")} before saving. The full text is retained in the editor.`
    : "";
}
export function contentIssues(kind, content, labels = {}) {
  return Object.keys(blankContent(kind)).filter(key => key !== "plannedTime")
    .map(key => textLimitIssue(content[key], key === "text" ? 100000 : key === "instructions" ? 4000 : key === "dose" ? 32 : 160,
      labels[key] || (key === "text" ? "Note text" : key[0].toUpperCase() + key.slice(1))))
    .filter(Boolean);
}
export function blankContent(kind) {
  if (kind === "note")
    return {
      title: "",
      noteType: "progress",
      text: "",
      authorRole: "local_user",
    };
  if (kind === "diagnostic_order")
    return {
      name: "",
      category: "laboratory",
      specimen: "",
      priority: "unspecified",
      plannedTime: null,
      instructions: "",
    };
  if (kind === "medication_order")
    return {
      name: "",
      dose: null,
      doseUnit: "",
      route: "",
      frequency: "",
      plannedTime: null,
      duration: "",
      instructions: "",
    };
  throw Error("Unsupported authored record type.");
}
export function titleFor(record) {
  return (
    record?.content?.title ||
    record?.content?.name ||
    KINDS[record?.kind] ||
    "Authored record"
  );
}
export function contentFromFields(kind, fields) {
  const result = blankContent(kind);
  for (const key of Object.keys(result)) {
    const value = String(fields[key] ?? "");
    result[key] =
      key === "dose"
        ? value.trim() || null
        : key === "plannedTime"
          ? value
            ? /Z$|[+-]\d\d:\d\d$/.test(value)
              ? value
              : value + "Z"
            : null
          : value;
  }
  return result;
}
export function signIssues(kind, content, clock) {
  const issues = contentIssues(kind, content);
  if (kind === "note" && !content.text?.trim())
    issues.push("Enter note text before signing.");
  if (kind !== "note" && !content.name?.trim())
    issues.push("Enter the requested test or medication name.");
  if (kind === "medication_order" && content.dose != null) {
    if (
      String(content.dose).length > 32 ||
      !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(String(content.dose)) ||
      !Number.isFinite(Number(content.dose))
    )
      issues.push(
        "Dose must use a finite decimal number, or be left unspecified.",
      );
    if (!content.doseUnit?.trim())
      issues.push("Supply the unit for the recorded dose.");
  }
  if (content.plannedTime) {
    const time = Date.parse(content.plannedTime);
    if (!Number.isFinite(time)) issues.push("Enter a valid planned UTC time.");
    else if (time < Date.parse(clock))
      issues.push("Planned time cannot precede the current session clock.");
  }
  return issues;
}
export const recoveryKey = (sessionId, recordId) =>
  `patient-chart.authored-recovery.v1:${sessionId}:${recordId}`;
export function readRecovery(storage, sessionId, recordId) {
  try {
    const value = JSON.parse(
      storage.getItem(recoveryKey(sessionId, recordId)) || "null",
    );
    if (
      !value ||
      value.sessionId !== sessionId ||
      value.recordId !== recordId ||
      !Object.hasOwn(KINDS, value.kind) ||
      !value.content ||
      typeof value.content !== "object" ||
      Array.isArray(value.content)
    )
      return null;
    if (
      Object.keys(value.content).some(
        (key) => !Object.hasOwn(blankContent(value.kind), key),
      )
    )
      return null;
    // Recovery may contain the maximum note twice: editor content and the exact
    // pending save envelope. Allow JSON escaping and UTF-16 surrogate pairs.
    if (JSON.stringify(value).length > RECOVERY_JSON_LIMIT) return null;
    if (value.pendingBody) {
      const p = value.pendingBody,
        allowed = [
          "id",
          "action",
          "recordId",
          "recordRevision",
          "expectedRevision",
          "content",
          "requestId",
        ];
      if (
        typeof p !== "object" ||
        Array.isArray(p) ||
        p.id !== sessionId ||
        p.recordId !== recordId ||
        p.action !== "save" ||
        Object.keys(p).some((k) => !allowed.includes(k)) ||
        !Number.isInteger(p.recordRevision) ||
        p.recordRevision < 0 ||
        !Number.isInteger(p.expectedRevision) ||
        p.expectedRevision < 0 ||
        typeof p.requestId !== "string" ||
        !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(p.requestId) ||
        JSON.stringify(p.content) !== JSON.stringify(value.content)
      )
        value.pendingBody = null;
    }
    return value;
  } catch {
    return null;
  }
}
export function recordLineage(records, record) {
  const links = [];
  for (const [key, label] of [
    ["parentId", "Addendum to"],
    ["replacesId", "Replacement for"],
    ["replacedBy", "Replaced by"],
  ]) {
    if (record?.[key]) {
      const target = records.find(
        (r) => r.id === record[key] && r.sessionId === record.sessionId,
      );
      links.push({
        id: record[key],
        label,
        title: target ? titleFor(target) : "Related record unavailable",
      });
    }
  }
  if (record?.kind === "note") {
    for (const child of records)
      if (child.parentId === record.id && child.sessionId === record.sessionId)
        links.push({id: child.id, label: child.state === "draft" ? "Draft addendum" : "Addendum", title: titleFor(child)});
  }
  return links;
}
