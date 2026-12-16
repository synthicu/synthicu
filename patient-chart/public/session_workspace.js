import {
  KINDS,
  blankContent,
  contentFromFields,
  signIssues,
  titleFor,
  recoveryKey,
  readRecovery,
  recordLineage,
  contentIssues,
  textLimitIssue,
  RECOVERY_JSON_LIMIT,
} from "./session_model.js";
import { compareTimes } from "./review_model.js";
const samePlannedTime = (a, b) => {
  // HTML datetime-local may omit zero seconds; compare the supported six
  // fractional digits exactly, without Date.parse's millisecond truncation.
  const seconds = (value) => typeof value === "string"
    ? value.replace(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})Z$/, "$1:00Z") : value;
  return compareTimes(seconds(a), seconds(b)) === 0;
};
const sameContent = (a, b) => a != null && b != null &&
  Object.keys(a).length === Object.keys(b).length &&
  Object.keys(a).every((key) => Object.hasOwn(b, key) && a[key] === b[key]);

const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" })[
        c
      ],
  );
const fmt = (v) =>
  v
    ? new Intl.DateTimeFormat("en-GB", {
        timeZone: "UTC",
        dateStyle: "medium",
        timeStyle: "medium",
      }).format(new Date(v)) + " UTC"
    : "Not recorded";
const uid = () => crypto.randomUUID();
const recoveryStorage = () => {
  try {
    return globalThis.localStorage;
  } catch {
    return null;
  }
};
const removeRecovery = (key) => {
  try {
    recoveryStorage()?.removeItem(key);
  } catch {
    /* Durable save is authoritative even when browser storage is disabled. */
  }
};
// Native controls edit whole UTC seconds. Their display is not the stored value.
const invalidPlannedTime = (value) => value != null && value !== "" &&
  (typeof value !== "string" || !Number.isFinite(Date.parse(value)));
const datetime = (v) => v && !invalidPlannedTime(v)
  ? new Date(v).toISOString().slice(0, 19) : "";
const LABELS = {
  title: "Title",
  noteType: "Note type",
  text: "Note text",
  authorRole: "Authored role",
  name: "Requested item",
  category: "Category",
  specimen: "Specimen description",
  priority: "Recorded priority",
  plannedTime: "Planned time (UTC)",
  instructions: "Instructions",
  dose: "Dose",
  doseUnit: "Dose unit",
  route: "Route",
  frequency: "Frequency as written",
  duration: "Duration as written",
};

export class SessionWorkspace {
  constructor(hooks) {
    this.hooks = hooks;
    this.bundle = null;
    this.sessions = [];
    this.error = "";
    this.notice = "";
    this.busy = false;
    this.edit = null;
    this.pending = null;
    this.serial = Promise.resolve();
    this.polling = false;
    this.lastPoll = 0;
    this.attached = "";
    this.selectionGeneration = 0;
    this.memoryRecovery = new Map();
    this.unstoredRecovery = new Set();
    this.timer = setInterval(() => this.poll(), 1000);
    window.addEventListener("pagehide", () => this.pauseOnExit());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.pauseOnExit();
      else this.poll(true);
    });
    window.addEventListener("beforeunload", (event) => {
      if (
        (this.edit?.dirty && this.edit.storageFailed) ||
        this.unstoredRecovery.size
      ) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
  }
  get session() {
    return this.bundle?.session || null;
  }
  get records() {
    return this.bundle?.records || [];
  }
  config() {
    return this.hooks.config() || {};
  }
  route() {
    return this.hooks.context().route;
  }
  async json(url, options = {}) {
    let response;
    try {
      response = await fetch(url, { cache: "no-store", ...options });
    } catch {
      throw Error(
        "The local server could not be reached. Keep this page open to preserve unsaved text and retry when the server is available.",
      );
    }
    const body = await response
      .json()
      .catch(() => ({ error: "The server returned an unreadable response." }));
    if (!response.ok) {
      const error = Error(
        body.error || "The operation could not be completed.",
      );
      error.code = body.code;
      error.status = response.status;
      throw error;
    }
    return body;
  }
  async listing() {
    const result = await this.json("/api/sessions");
    this.sessions = result.sessions;
    return result;
  }
  setBundle(bundle) {
    if (
      this.bundle?.session.id === bundle.session.id &&
      this.bundle.session.revision > bundle.session.revision
    )
      return;
    if (this.bundle?.session.id !== bundle.session.id) {
      this.olderEvents = [];
      this.olderBefore = null;
      this.eventsComplete = false;
    }
    this.bundle = bundle;
    this.attached = bundle.session.id;
    const edit = this.edit;
    if (edit?.review) {
      const record = bundle.records.find((r) => r.id === edit.id);
      if (edit.sessionId !== bundle.session.id || !record ||
          record.state !== "draft" || record.revision !== edit.review.recordRevision) {
        edit.review = false;
        if (edit.sessionId === bundle.session.id && record && !edit.dirty)
          this.beginEdit(edit.id);
        this.notice = "The saved draft changed. Review the current version again before signing.";
      }
    }
  }
  detach() {
    this.selectionGeneration++;
    this.stashDraft();
    clearTimeout(this.autosave);
    this.edit = null;
    this.bundle = null;
    this.attached = "";
    this.error = "";
    this.olderEvents = [];
    this.olderBefore = null;
    this.eventsComplete = false;
  }
  async earlierEvents() {
    const id = this.session?.id,
      before = this.olderBefore || this.bundle?.nextBeforeRevision;
    if (!id || !before) return;
    try {
      const page = await this.json(
        "/api/session/events?id=" +
          encodeURIComponent(id) +
          "&beforeRevision=" +
          before,
      );
      if (this.session?.id !== id) return;
      this.olderEvents = [...(this.olderEvents || []), ...page.events];
      this.olderBefore = page.nextBeforeRevision;
      this.eventsComplete = !page.eventsTruncated;
      this.hooks.render();
    } catch (error) {
      this.displayError(error);
    }
  }
  async attach(id) {
    if (this.attached === id && this.bundle) return this.bundle;
    const generation = ++this.selectionGeneration;
    this.stashDraft();
    this.edit = null;
    this.error = "";
    const bundle = await this.json("/api/session?id=" + encodeURIComponent(id));
    if (generation !== this.selectionGeneration || this.route().session !== id)
      throw Object.assign(Error("Session selection changed."), {
        name: "AbortError",
      });
    if (bundle.session.sourceState === "stored")
      throw Object.assign(
        Error(
          "This session belongs to an older immutable source snapshot. Open Sessions to explicitly reopen the stored snapshot, or create a fresh session on the current source.",
        ),
        { code: "source_mismatch" },
      );
    // A URL is a read, not consent to restore an archived session.
    if (bundle.session.archived) {
      this.setBundle(bundle);
      return bundle;
    }
    const reopened = await this.post("/api/session/action", {
      id,
      action: "reopen",
      expectedRevision: bundle.session.revision,
    });
    if (generation !== this.selectionGeneration || this.route().session !== id)
      throw Object.assign(Error("Session selection changed."), {
        name: "AbortError",
      });
    this.setBundle(reopened);
    return reopened;
  }
  async post(endpoint, body, { retry = false } = {}) {
    const requestBody = retry
      ? body
      : { ...body, requestId: body.requestId || uid() };
    const pending = { endpoint, body: requestBody };
    this.pending = pending;
    try {
      const send = () =>
        this.json(endpoint, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Chart-CSRF": this.config().csrfToken || "",
          },
          body: JSON.stringify(requestBody),
        });
      let result;
      try {
        result = await send();
      } catch (error) {
        if (error.code !== "csrf_required") throw error;
        // Server restarts rotate the ephemeral token. The rejected write has
        // not executed; retry its exact idempotency key with the fresh token.
        Object.assign(this.config(), await this.json("/api/config"));
        result = await send();
      }
      if (this.pending === pending) this.pending = null;
      return result;
    } catch (error) {
      if (
        this.pending === pending &&
        error.status &&
        error.status < 500 &&
        error.status !== 408
      )
        this.pending = null;
      throw error;
    }
  }
  enqueue(operation) {
    const task = this.serial.then(operation, operation);
    this.serial = task.catch(() => {});
    return task;
  }
  async refresh() {
    if (!this.session) return;
    const id = this.session.id,
      generation = this.selectionGeneration,
      previousClock = this.session.clock;
    const bundle = await this.json("/api/session?id=" + encodeURIComponent(id));
    if (this.session?.id === id && generation === this.selectionGeneration) {
      this.setBundle(bundle);
      if (this.session.clock !== previousClock)
        await this.hooks.changed({ clock: true, records: true });
    }
  }
  displayError(error) {
    this.error = error.message;
    this.hooks.render();
  }
  async action(action, extra = {}) {
    const id = this.session?.id,
      generation = this.selectionGeneration;
    if (action === "reset" && this.edit?.dirty && !(await this.saveDraft()))
      return;
    return this.enqueue(async () => {
      if (
        !id ||
        this.session?.id !== id ||
        this.selectionGeneration !== generation
      )
        return;
      this.busy = true;
      this.error = "";
      try {
        const result = await this.post("/api/session/action", {
          id,
          action,
          expectedRevision: this.session.revision,
          ...extra,
        });
        if (this.session?.id !== id || this.selectionGeneration !== generation)
          return;
        this.setBundle(result);
        if (action === "reset") {
          this.edit = null;
          await this.listing();
          this.hooks.navigateSession(result.session.id);
        } else if (action === "archive") {
          this.edit = null;
          await this.listing();
          this.hooks.navigateSession("", "sessions");
        } else await this.hooks.changed({ clock: true });
      } catch (error) {
        await this.refresh().catch(() => {});
        this.error = ["stale_revision", "stale_record"].includes(error.code)
          ? "Another tab changed this session. The current state has been loaded; review it and repeat your action."
          : error.message;
      } finally {
        this.busy = false;
        this.hooks.render();
      }
    });
  }
  async openSession(id, allowStoredSnapshot = false) {
    const recoveringOriginal = allowStoredSnapshot && this.edit?.sessionId === id;
    if (recoveringOriginal) {
      this.stashDraft();
      clearTimeout(this.autosave);
    }
    else if (this.edit?.dirty && !(await this.saveDraft())) return;
    const generation = ++this.selectionGeneration;
    this.busy = true;
    this.error = "";
    try {
      let bundle;
      if (allowStoredSnapshot) {
        await this.listing();
        const summary = this.sessions.find((s) => s.id === id);
        if (!summary) throw Error("Saved session not found. Refresh the list.");
        bundle = { session: summary };
      } else
        bundle = await this.json("/api/session?id=" + encodeURIComponent(id));
      if (generation !== this.selectionGeneration) return;
      const result = await this.post("/api/session/action", {
        id,
        action: "reopen",
        expectedRevision: bundle.session.revision,
        allowStoredSnapshot,
      });
      if (generation !== this.selectionGeneration) return;
      this.setBundle(result);
      this.edit = null;
      this.hooks.navigateSession(id, "workflow");
    } catch (error) {
      this.displayError(error);
    } finally {
      this.busy = false;
      this.hooks.render();
    }
  }
  async leave() {
    if (this.edit?.dirty && !(await this.saveDraft())) return;
    if (this.session && !this.session.paused) await this.action("pause");
    this.edit = null;
    this.bundle = null;
    this.attached = "";
    this.hooks.navigateSession("", "review");
  }
  async create(fields) {
    if (this.edit?.dirty && !(await this.saveDraft())) return;
    const generation = ++this.selectionGeneration;
    this.busy = true;
    this.error = "";
    this.hooks.render();
    try {
      const body = {
        patient: fields.patient,
        label: fields.label,
        sourceFingerprint: this.config().sourceFingerprint,
      };
      if (fields.startTime) body.startTime = fields.startTime + "Z";
      const bundle = await this.post("/api/sessions", body);
      if (generation !== this.selectionGeneration) return;
      this.setBundle(bundle);
      this.edit = null;
      await this.listing();
      if (generation === this.selectionGeneration)
        this.hooks.navigateSession(bundle.session.id, "workflow");
    } catch (error) {
      this.displayError(error);
    } finally {
      this.busy = false;
      this.hooks.render();
    }
  }
  async createRecord(kind, action = "create", record = null) {
    if (!this.session || this.session.archived || this.creatingRecord) return;
    this.creatingRecord = true;
    try {
      const id = this.session.id,
        generation = this.selectionGeneration;
      if (this.edit?.dirty && !(await this.saveDraft())) return;
      if (this.session?.id !== id || this.selectionGeneration !== generation)
        return;
      if (!this.session.paused) await this.action("pause");
      return await this.enqueue(async () => {
        if (this.session?.id !== id || this.selectionGeneration !== generation)
          return;
        this.busy = true;
        this.error = "";
        try {
          const before = new Set(this.records.map((r) => r.id));
          const body = {
            id,
            action,
            expectedRevision: this.session.revision,
          };
          if (record) {
            body.recordId = record.id;
            body.recordRevision = record.revision;
          } else {
            body.kind = kind;
            body.content = blankContent(kind);
          }
          const result = await this.post("/api/session/record", body);
          if (
            this.session?.id !== body.id ||
            this.selectionGeneration !== generation
          )
            return;
          this.setBundle(result);
          const next = this.records.find((r) => !before.has(r.id));
          if (!next)
            throw Error(
              "The server did not return the new draft. Refresh the workflow queue before retrying.",
            );
          this.beginEdit(next.id);
          this.hooks.openWorkflow();
        } catch (error) {
          await this.refresh().catch(() => {});
          this.error = error.message;
        } finally {
          this.busy = false;
          this.hooks.render();
        }
      });
    } finally {
      this.creatingRecord = false;
    }
  }
  beginEdit(id) {
    this.stashDraft();
    clearTimeout(this.autosave);
    const record = this.records.find((r) => r.id === id);
    if (!record) return;
    const key = recoveryKey(this.session.id, id);
    const recovered =
      this.memoryRecovery.get(key) ||
      readRecovery(recoveryStorage(), this.session.id, id);
    this.edit = {
      id,
      sessionId: this.session.id,
      kind: record.kind,
      baseRevision: record.revision,
      content: structuredClone(record.content),
      dirty: false,
      status: "Saved on this device",
      review: false,
      conflict: false,
      storageFailed: false,
      composing: false,
      plannedInvalid: false,
    };
    if (recovered && record.state === "draft") {
      this.edit.content = recovered.content;
      this.edit.dirty = true;
      this.edit.recovered = true;
      this.edit.conflict = recovered.baseRevision !== record.revision;
      this.edit.status = "Recovered unsaved text — review before saving";
      this.edit.pendingBody = recovered.pendingBody || null;
    } else if (record.state !== "draft")
      this.clearRecovery(recoveryKey(this.session.id, id));
    this.error = "";
  }
  stashDraft() {
    const edit = this.edit;
    if (!edit?.dirty) return;
    const key = recoveryKey(edit.sessionId, edit.id);
    const value = {
      sessionId: edit.sessionId,
      recordId: edit.id,
      kind: edit.kind,
      baseRevision: edit.baseRevision,
      content: structuredClone(edit.content),
      pendingBody: edit.pendingBody || null,
    };
    this.memoryRecovery.set(key, value);
    try {
      const serialized = JSON.stringify(value);
      // Never write an envelope that readRecovery would silently discard.
      if (serialized.length > RECOVERY_JSON_LIMIT) throw Error("Recovery envelope too large");
      recoveryStorage().setItem(key, serialized);
      this.unstoredRecovery.delete(key);
      edit.storageFailed = false;
    } catch {
      this.unstoredRecovery.add(key);
      edit.storageFailed = true;
      edit.status = [this.draftIssues(edit).join(" "),
        "Local recovery unavailable. Keep this page open until saved."].filter(Boolean).join(" ");
    }
  }
  clearRecovery(key) {
    this.memoryRecovery.delete(key);
    this.unstoredRecovery.delete(key);
    removeRecovery(key);
  }
  updateSaveStatus() {
    const element = document.getElementById("authored-save-state");
    if (element) {
      element.textContent = this.edit?.status || "";
      element.dataset.state = this.edit?.dirty ? "unsaved" : "saved";
    }
    const saved = this.records.find((r) => r.id === this.edit?.id);
    if (saved && document.querySelectorAll) {
      for (const card of document.querySelectorAll(".authored-card"))
        if (card.dataset.authoredSelect === saved.id) {
          const title = card.querySelector("strong");
          if (title) title.textContent = titleFor(saved);
        }
      const heading = document.querySelector(".authored-editor-header h2");
      if (heading) heading.textContent = titleFor(saved);
      const revision = document.querySelector(".authored-editor-header p");
      if (revision)
        revision.textContent = `${KINDS[saved.kind]} · ${this.session.patient} · revision ${saved.revision}`;
    }
  }
  draftIssues(edit = this.edit) {
    if (!edit) return [];
    return [...contentIssues(edit.kind, edit.content, LABELS),
      ...(edit.plannedInvalid || invalidPlannedTime(edit.content.plannedTime)
        ? ["Complete or clear the planned UTC time. Intentional changes use whole seconds."] : [])];
  }
  scheduleAutosave() {
    clearTimeout(this.autosave);
    if (this.edit?.dirty && !this.edit.composing && !this.edit.conflict &&
        !this.edit.recovered && !this.draftIssues().length)
      this.autosave = setTimeout(() => this.saveDraft(), 700);
  }
  input(form, { clearPlannedTime = false } = {}) {
    if (!this.edit) return;
    const values = Object.fromEntries(new FormData(form));
    const content = contentFromFields(this.edit.kind, values);
    const planned = form.querySelector?.('[name="plannedTime"]');
    if (planned) {
      this.edit.plannedInvalid = !clearPlannedTime &&
        (planned.validity.badInput || planned.validity.stepMismatch);
      // Compare with this control's last actual display, which can differ by
      // engine. An unrelated input/blur must never replace retained precision.
      if (clearPlannedTime) {
        content.plannedTime = null;
        this.edit.plannedControlValue = "";
      } else if (planned.value === this.edit.plannedControlValue || this.edit.plannedInvalid)
        content.plannedTime = this.edit.content.plannedTime;
      else this.edit.plannedControlValue = planned.value;
    }
    // A delayed change/blur can arrive after autosave (notably on Firefox
    // reload). Do not invent unsaved work or discard an exact retry receipt
    // when the normalized form contains the same values as the editor.
    if (content.plannedTime && this.edit.content.plannedTime &&
        samePlannedTime(content.plannedTime, this.edit.content.plannedTime))
      content.plannedTime = this.edit.content.plannedTime;
    if (Object.keys(content).every((key) => content[key] === this.edit.content[key]) && !this.edit.plannedInvalid) {
      this.scheduleAutosave();
      return;
    }
    this.edit.content = content;
    this.edit.dirty = true;
    this.edit.review = false;
    this.edit.status = this.draftIssues().length
      ? "Not saved. " + this.draftIssues().join(" ") : "Unsaved changes";
    this.edit.pendingBody = null;
    this.stashDraft();
    this.updateSaveStatus();
    this.scheduleAutosave();
  }
  async saveDraft({ overwrite = false } = {}) {
    const intendedEdit = this.edit;
    clearTimeout(this.autosave);
    return this.enqueue(async () => {
      const edit = intendedEdit;
      if (this.edit !== edit) return false;
      if (edit?.composing || this.draftIssues(edit).length) {
        edit.status = edit.composing ? "Finish text composition before saving."
          : "Not saved. " + this.draftIssues(edit).join(" ");
        this.stashDraft();
        this.updateSaveStatus();
        return false;
      }
      if (!edit?.dirty) return true;
      if (edit.sessionId !== this.session?.id) return false;
      if (edit.conflict && !overwrite) {
        edit.status =
          "Conflict: review the server version before keeping your recovered text.";
        this.updateSaveStatus();
        return false;
      }
      const record = this.records.find((r) => r.id === edit.id);
      if (!record || record.state !== "draft") {
        edit.status =
          "This record is no longer an editable draft. Unsaved text is retained locally.";
        edit.conflict = true;
        this.updateSaveStatus();
        return false;
      }
      const captured = structuredClone(edit.content),
        id = edit.id,
        sessionId = edit.sessionId;
      edit.status = "Saving…";
      this.updateSaveStatus();
      const body = edit.pendingBody || {
        id: sessionId,
        action: "save",
        recordId: id,
        recordRevision: overwrite ? record.revision : edit.baseRevision,
        expectedRevision: this.session.revision,
        content: captured,
        requestId: uid(),
      };
      edit.pendingBody = body;
      this.stashDraft();
      try {
        const result = await this.post("/api/session/record", body, {
          retry: true,
        });
        if (this.session?.id !== sessionId) return false;
        this.setBundle(result);
        const saved = this.records.find((r) => r.id === id);
        if (this.edit !== edit) return true;
        edit.baseRevision = saved.revision;
        edit.pendingBody = null;
        edit.conflict = false;
        edit.recovered = false;
        edit.dirty = JSON.stringify(edit.content) !== JSON.stringify(captured);
        // The server canonicalizes planned timestamps. Accept only an
        // equivalent representation in a clean acknowledgement; leave changed
        // text/revisions to the stale-review guard and retain newer local edits.
        if (!edit.dirty && saved.content.plannedTime && edit.content.plannedTime &&
            samePlannedTime(saved.content.plannedTime, edit.content.plannedTime))
          edit.content.plannedTime = saved.content.plannedTime;
        edit.status = this.draftIssues(edit).length
          ? "Not saved. " + this.draftIssues(edit).join(" ")
          : edit.dirty ? "Unsaved newer changes" : "Saved on this device";
        this.clearRecovery(recoveryKey(sessionId, id));
        if (edit.dirty) {
          this.stashDraft();
          this.scheduleAutosave();
        }
        this.updateSaveStatus();
        return true;
      } catch (error) {
        if (this.edit !== edit) return false;
        if (["stale_revision", "stale_record"].includes(error.code)) {
          await this.refresh().catch(() => {});
          const current = this.records.find((r) => r.id === id);
          edit.conflict = !current || current.revision !== edit.baseRevision;
          edit.pendingBody = null;
          edit.status = edit.conflict
            ? "Conflict: another tab changed this draft. Your text is retained."
            : "Session changed in another tab. Your text is retained; retry Save.";
        } else {
          edit.status =
            "Save failed — text retained on this device. Retry Save.";
          if (error.status && error.status < 500) edit.pendingBody = null;
        }
        this.stashDraft();
        this.updateSaveStatus();
        this.error = error.message;
        const area = document.getElementById("authored-error");
        if (area) {
          area.textContent = this.error;
          area.hidden = false;
        }
        return false;
      }
    });
  }
  async reviewDraft() {
    const edit = this.edit;
    if (!edit || !(await this.saveDraft())) {
      this.hooks.render();
      return;
    }
    if (this.edit !== edit || edit.sessionId !== this.session?.id) return;
    const record = this.records.find((r) => r.id === edit.id);
    if (edit.dirty) {
      this.error = "Newer edits are not yet saved. Save them before reviewing.";
      this.hooks.render();
      return;
    }
    if (!record || record.state !== "draft" ||
        record.revision !== edit.baseRevision || !sameContent(record.content, edit.content)) {
      this.beginEdit(edit.id);
      this.notice = "The saved draft changed. Review the current version again before signing.";
      this.hooks.render();
      return;
    }
    // Pin exactly what this review renders. A refreshed bundle must never
    // silently substitute another tab's record revision for this consent.
    edit.review = { recordRevision: record.revision, content: structuredClone(edit.content) };
    this.hooks.render();
    document.getElementById("authored-review-title")?.focus();
  }
  async recordAction(action, extra = {}) {
    const intendedSession = this.session?.id,
      intendedRecord = this.edit?.id,
      reviewed = this.edit?.review,
      generation = this.selectionGeneration;
    if (this.transitioning) return;
    this.transitioning = true;
    try {
      return await this.enqueue(async () => {
        if (
          this.session?.id !== intendedSession ||
          this.edit?.id !== intendedRecord ||
          this.selectionGeneration !== generation
        )
          return;
        const record = this.records.find((r) => r.id === intendedRecord);
        if (!record) return;
        if (action === "sign" && (!reviewed || this.edit.review !== reviewed ||
            this.edit.dirty || record.state !== "draft" ||
            record.revision !== reviewed.recordRevision ||
            this.edit.baseRevision !== reviewed.recordRevision ||
            !sameContent(this.edit.content, reviewed.content) ||
            !sameContent(record.content, reviewed.content))) {
          this.edit.review = false;
          this.error = "Review the current saved draft before signing.";
          this.hooks.render();
          return;
        }
        const sessionId = this.session.id;
        this.busy = true;
        this.error = "";
        try {
          const result = await this.post("/api/session/record", {
            id: sessionId,
            action,
            recordId: record.id,
            recordRevision: action === "sign" ? reviewed.recordRevision : record.revision,
            expectedRevision: this.session.revision,
            ...extra,
          });
          if (
            this.session?.id !== sessionId ||
            this.selectionGeneration !== generation
          )
            return;
          this.setBundle(result);
          this.clearRecovery(recoveryKey(this.session.id, record.id));
          this.beginEdit(record.id);
          this.notice =
            action === "sign"
              ? "Signed and stored. Source physiology is unchanged."
              : "Order cancelled; original content and history retained.";
          await this.hooks.changed({ records: true });
        } catch (error) {
          await this.refresh().catch(() => {});
          this.error = ["stale_revision", "stale_record"].includes(error.code)
            ? "A newer session or record revision exists. Review the current record before retrying."
            : error.message;
        } finally {
          this.busy = false;
          this.hooks.render();
        }
      });
    } finally {
      this.transitioning = false;
    }
  }
  async retryPending() {
    const pending = this.pending,
      generation = this.selectionGeneration,
      sessionId = this.session?.id;
    if (!pending) return;
    if (pending.body.id && pending.body.id !== sessionId) {
      this.error =
        "Reopen the original session before retrying this operation.";
      this.hooks.render();
      return;
    }
    return this.enqueue(async () => {
      if (
        this.selectionGeneration !== generation ||
        this.session?.id !== sessionId
      )
        return;
      this.busy = true;
      try {
        const result = await this.post(pending.endpoint, pending.body, {
          retry: true,
        });
        if (
          this.selectionGeneration !== generation ||
          this.session?.id !== sessionId
        )
          return;
        this.setBundle(result);
        await this.refresh();
        if (this.selectionGeneration !== generation || this.session?.id !== result.session.id) return;
        this.error = "";
        this.notice = "The earlier operation is confirmed. The current saved state is shown.";
        if (this.edit) this.beginEdit(this.edit.id);
        if (pending.endpoint === "/api/sessions") {
          await this.listing();
          if (this.selectionGeneration === generation)
            this.hooks.navigateSession(result.session.id, "workflow");
        } else await this.hooks.changed({ clock: true, records: true });
      } catch (error) {
        if (this.selectionGeneration === generation) this.error = error.message;
      } finally {
        this.busy = false;
        this.hooks.render();
      }
    });
  }
  async poll(force = false) {
    if (
      !this.session ||
      this.session.archived ||
      this.busy ||
      this.pending ||
      this.polling ||
      document.hidden ||
      this.route().session !== this.session.id ||
      (!force &&
        Date.now() - this.lastPoll < (this.session.paused ? 2500 : 900))
    )
      return;
    // Editing never silently replaces input or advances its clinical timestamp.
    if (this.edit?.dirty || document.activeElement?.closest("#authored-form"))
      return;
    this.lastPoll = Date.now();
    this.polling = true;
    const previous = this.session,
      generation = this.selectionGeneration;
    try {
      let result;
      if (!previous.paused) {
        result = await this.enqueue(() =>
          this.post("/api/session/action", {
            id: previous.id,
            action: "tick",
            expectedRevision: this.session.revision,
          }),
        );
      } else
        result = await this.json(
          "/api/session?id=" + encodeURIComponent(previous.id),
        );
      if (
        this.selectionGeneration !== generation ||
        this.session?.id !== previous.id ||
        this.route().session !== previous.id
      )
        return;
      if (result.session.revision !== previous.revision) {
        this.setBundle(result);
        if (this.edit) {
          const record = this.records.find((r) => r.id === this.edit.id);
          if (record?.revision !== this.edit.baseRevision && !this.edit.dirty)
            this.beginEdit(this.edit.id);
        }
        await this.hooks.changed({
          clock: result.session.clock !== previous.clock,
          records: true,
        });
      }
    } catch (error) {
      if (
        this.selectionGeneration !== generation ||
        this.session?.id !== previous.id ||
        this.route().session !== previous.id
      )
        return;
      if (["stale_revision", "stale_record"].includes(error.code)) {
        await this.refresh().catch(() => {});
        if (
          this.selectionGeneration !== generation ||
          this.session?.id !== previous.id ||
          this.route().session !== previous.id
        )
          return;
        this.notice = "Session state refreshed after another tab changed it.";
        await this.hooks.changed({ clock: true });
      } else {
        this.error = error.message;
        this.hooks.render();
      }
    } finally {
      this.polling = false;
    }
  }
  pauseOnExit() {
    this.stashDraft();
    const s = this.session;
    if (!s || s.paused) return;
    fetch("/api/session/action", {
      method: "POST",
      keepalive: true,
      headers: {
        "Content-Type": "application/json",
        "X-Chart-CSRF": this.config().csrfToken || "",
      },
      body: JSON.stringify({
        id: s.id,
        action: "pause",
        expectedRevision: s.revision,
        requestId: uid(),
      }),
    }).catch(() => {});
  }
  banner() {
    const s = this.session;
    if (!s || this.route().session !== s.id) return "";
    return `<section class="session-ribbon" aria-label="Active local session"><div><span class="session-tag">LOCAL SESSION · ${s.paused ? "PAUSED" : "PLAYING"}</span><strong>${esc(s.label)}</strong><small>${esc(s.patient)} · ${esc(s.sourceState === "stored" ? "Original stored snapshot" : "Bound source snapshot")}</small></div><div class="session-clock"><span>Replay clock</span><b>${esc(fmt(s.clock))}</b><small>Chart availability cutoff · revision ${s.revision}</small></div><div class="session-playback"><button data-session-action="${s.paused ? "resume" : "pause"}" ${this.busy || s.archived ? "disabled" : ""}>${s.paused ? "Resume" : "Pause"}</button><label>Speed<select data-session-speed aria-label="Replay speed" ${this.busy || s.archived ? "disabled" : ""}>${[1, 5, 30, 60].map((n) => `<option value="${n}" ${s.speed === n ? "selected" : ""}>${n}×</option>`).join("")}</select></label><button class="secondary" data-session-action="step" data-seconds="300" ${this.busy || s.archived ? "disabled" : ""}>+5 min</button><button class="secondary" data-session-action="next" ${this.busy || s.archived ? "disabled" : ""}>Next event</button><button class="text-button" data-section="sessions">Sessions</button></div></section>`;
  }
  errors() {
    return `<p id="authored-error" class="session-error" role="alert" ${this.error ? "" : "hidden"}>${esc(this.error)}</p>${this.pending && this.error ? '<button class="secondary" data-retry-operation>Retry same operation</button>' : ""}${this.notice ? `<p class="session-notice" role="status">${esc(this.notice)}</p>` : ""}`;
  }
  renderSessions(context) {
    const people = context.patients || [];
    return `<section class="sessions-page"><div class="page-heading"><div><h1 id="page-heading" tabindex="-1">Local sessions</h1><p>Durable authored work over an immutable source snapshot.</p></div><button class="secondary" data-session-refresh>Refresh sessions</button></div>${this.errors()}<div class="session-create-grid"><section class="session-card"><h2>Create a paused session</h2><p>Choose a stay and optional start. Blank starts at the first permitted admission. The replay ceiling belongs to that stay and includes late-available results. In review mode, the replay clock is a workflow aid: full source review and the end-of-record ceiling remain accessible.</p><form id="session-create-form"><label>Patient / stay<select name="patient" required>${people.map((p) => `<option value="${esc(p.stay_id)}" ${p.stay_id === context.route.patient ? "selected" : ""}>${esc(p.identity?.name)} · ${esc(p.stay_id)}</option>`).join("")}</select></label><label>Session name<input name="label" data-code-point-limit="120" value="Chart review" required></label><label>Start time (UTC, optional)<input name="startTime" type="datetime-local" step="1"></label><button type="submit" ${this.busy || !people.length ? "disabled" : ""}>Create session</button></form><p class="session-footnote">No physiology changes. Notes and orders are separate authored records. Signed orders do not administer medication or produce results.</p></section><section class="session-card"><h2>Current workspace</h2>${this.session ? `<h3>${esc(this.session.label)}</h3><p>${esc(this.session.patient)} · ${esc(fmt(this.session.clock))}</p><div class="session-button-row"><button class="secondary" data-section="workflow">Open workflow</button><button class="text-button" data-session-leave>Return to full source review</button></div><form id="session-reset-form"><h3>Start a fresh session</h3><p>Preserves this session and its complete authored history. An earlier start creates a new session; it never rewinds signed work.</p><label>New start (UTC, optional)<input name="startTime" type="datetime-local" step="1"></label><button type="submit" class="secondary" ${this.busy ? "disabled" : ""}>Create fresh session</button></form>` : "<p>Source review is open. Create or reopen a session to author notes and orders.</p>"}<p class="session-footnote">Drafts and signed records survive server restarts. Reopening always pauses replay.</p></section></div><section class="session-list" aria-label="Saved sessions"><h2>Saved on this device</h2>${this.sessions.map((s) => `<article class="session-saved"><div><h3>${esc(s.label)}</h3><p>${esc(s.patient)} · ${esc(fmt(s.clock))}</p><small>${s.archived ? "Archived" : "Available"} · ${esc(s.sourceState || "Bound snapshot")} · ${esc(s.id)}</small></div><div class="session-button-row"><button data-open-session="${esc(s.id)}" ${this.busy || s.available === false ? "disabled" : ""}>Reopen paused${s.archived ? " (archived)" : ""}</button>${s.sourceState === "stored" ? `<button class="secondary" data-stored-session="${esc(s.id)}">Use original stored snapshot</button>` : ""}</div></article>`).join("") || "<p>No saved sessions yet.</p>"}</section></section>`;
  }
  recordCard(record) {
    return `<button class="authored-card" data-authored-select="${esc(record.id)}"><span class="authored-kind">${esc(KINDS[record.kind])} · ${esc(record.state)}</span><strong>${esc(titleFor(record))}</strong><small>${record.parentId ? "Linked addendum · " : record.replacesId ? "Linked replacement · " : ""}${esc(fmt(record.signedTime || record.updatedTime))}</small></button>`;
  }
  sourcePanel(kind) {
    if (!this.session || this.route().session !== this.session.id)
      return `<div class="authored-entry-inline"><button class="text-button" data-section="sessions">Author in a local session</button><span>Source records are read-only.</span></div>`;
    const list = this.records.filter((r) => r.kind === kind);
    return `<section class="authored-source-panel"><header><div><span class="session-tag">AUTHORED IN THIS SESSION</span><h2>${kind === "note" ? "Authored notes" : kind === "diagnostic_order" ? "Authored diagnostic orders" : "Authored medication orders"}</h2></div><button data-create-record="${kind}" ${this.session.archived ? "disabled" : ""}>${kind === "note" ? "Write note" : "Record order intent"}</button></header><p>${kind === "note" ? "Drafts and signed notes remain distinct from imported documentation." : "Intent only. No automatic execution, administration or link to prerecorded results."}</p><div class="authored-source-records">${
      list
        .slice()
        .reverse()
        .map((r) => this.recordCard(r))
        .join("") || "<p>No authored records of this type.</p>"
    }</div></section>`;
  }
  renderWorkflow() {
    if (!this.session || this.route().session !== this.session.id)
      return `<h1 id="page-heading" tabindex="-1">Session workflow</h1><p>Create or reopen a local session to record authored work.</p><button data-section="sessions">Open sessions</button>`;
    const drafts = this.records.filter((r) => r.state === "draft"),
      signed = this.records.filter((r) => r.state !== "draft");
    return `<div class="page-heading"><div><h1 id="page-heading" tabindex="-1">Session workflow</h1><p>${esc(this.session.label)} · ${esc(this.session.patient)} · Authored records, separate from imported care.</p></div></div>${this.errors()}<div class="authored-actions">${Object.entries(
      KINDS,
    )
      .map(
        ([kind, label]) =>
          `<button data-create-record="${kind}" ${this.busy || this.session.archived ? "disabled" : ""}>New ${label.toLowerCase()}</button>`,
      )
      .join(
        "",
      )}<button class="text-button" data-session-action="archive" ${this.session.archived || this.busy ? "disabled" : ""}>Archive session</button></div><div class="authored-workspace"><aside class="authored-index" aria-label="Workflow queue"><h2>Drafts to review <span>${drafts.length}</span></h2>${drafts.map((r) => this.recordCard(r)).join("") || "<p>No pending drafts.</p>"}<h2>Signed record history <span>${signed.length}</span></h2>${
      signed
        .slice()
        .reverse()
        .map((r) => this.recordCard(r))
        .join("") || "<p>No signed authored records.</p>"
    }</aside><section class="authored-editor" aria-label="Authored record workspace">${this.renderEditor()}</section></div><details class="session-audit"><summary>Session transition history</summary><p>Clinical timestamps follow replay; audit timestamps use real UTC.</p><ol>${[
      ...new Map(
        [...(this.olderEvents || []), ...(this.bundle.events || [])].map(
          (e) => [e.id, e],
        ),
      ).values(),
    ]
      .sort((a, b) => b.revision - a.revision)
      .map(
        (e) =>
          `<li><strong>${esc(e.type)}</strong><span>Replay ${esc(fmt(e.clinicalTime))}</span><small>Audit ${esc(fmt(e.auditTime))} · revision ${e.revision}</small></li>`,
      )
      .join(
        "",
      )}</ol>${this.bundle.eventsTruncated && !this.eventsComplete ? '<button class="secondary" data-earlier-events>Load earlier transitions</button>' : ""}<p class="sub">${this.bundle.eventCount || 0} stored transitions. Older pages are loaded on request.</p></details>`;
  }
  field(
    name,
    value,
    { type = "text", options = null, wide = false, required = false } = {},
  ) {
    const label = LABELS[name] || name;
    const input = options
      ? `<select name="${name}" id="authored-${name}">${options.map(([key, text]) => `<option value="${key}" ${value === key ? "selected" : ""}>${esc(text)}</option>`).join("")}</select>`
      : type === "textarea"
        ? `<textarea name="${name}" id="authored-${name}" rows="${name === "text" ? 15 : 4}" data-code-point-limit="${name === "text" ? 100000 : 4000}" ${required ? "required" : ""}>${esc(value)}</textarea>`
        : `<input name="${name}" id="authored-${name}" type="${type}" value="${esc(type === "datetime-local" ? datetime(value) : value)}" data-code-point-limit="${name === "dose" ? 32 : 160}" ${name === "dose" ? 'inputmode="decimal"' : ""} ${type === "datetime-local" ? 'step="1"' : ""} ${required ? "required" : ""}>`;
    const invalid = type === "datetime-local" && invalidPlannedTime(value);
    return `<label class="${wide ? "field-wide" : ""}" for="authored-${name}">${esc(label)}${input}${type === "datetime-local" ? `<small id="authored-planned-help">${invalid ? `Recovered planned time is invalid: ${esc(value)}. Enter a valid UTC time or explicitly clear it. Other recovered text is retained.` : `UTC, whole seconds for intentional edits. Leaving this field unchanged preserves the exact saved time${value ? `: ${esc(value)}` : "."}`}</small>` : ""}</label>${invalid ? '<button type="button" class="secondary" data-clear-invalid-planned>Clear invalid planned time</button>' : ""}`;
  }
  editorFields(kind, c) {
    if (kind === "note")
      return (
        this.field("title", c.title, { wide: true }) +
        this.field("noteType", c.noteType, {
          options: [
            ["progress", "Progress"],
            ["nursing", "Nursing"],
            ["handover", "Handover"],
            ["consult", "Consult"],
            ["other", "Other"],
          ],
        }) +
        this.field("authorRole", c.authorRole, {
          options: [
            ["local_user", "Local author (no claimed credentials)"],
            ["nurse", "Nurse role"],
            ["doctor", "Doctor role"],
          ],
        }) +
        this.field("text", c.text, { type: "textarea", wide: true })
      );
    if (kind === "diagnostic_order")
      return (
        this.field("name", c.name, { wide: true }) +
        this.field("category", c.category, {
          options: [
            ["laboratory", "Laboratory"],
            ["imaging", "Imaging"],
            ["microbiology", "Microbiology"],
            ["other", "Other"],
          ],
        }) +
        this.field("specimen", c.specimen) +
        this.field("priority", c.priority, {
          options: [
            ["unspecified", "Unspecified"],
            ["routine", "Routine"],
            ["urgent", "Urgent"],
          ],
        }) +
        this.field("plannedTime", c.plannedTime, { type: "datetime-local" }) +
        this.field("instructions", c.instructions, {
          type: "textarea",
          wide: true,
        })
      );
    return (
      this.field("name", c.name, { wide: true }) +
      this.field("dose", c.dose) +
      this.field("doseUnit", c.doseUnit) +
      this.field("route", c.route) +
      this.field("frequency", c.frequency) +
      this.field("plannedTime", c.plannedTime, { type: "datetime-local" }) +
      this.field("duration", c.duration) +
      this.field("instructions", c.instructions, {
        type: "textarea",
        wide: true,
      })
    );
  }
  renderEditor() {
    const r = this.records.find((record) => record.id === this.edit?.id);
    if (!r)
      return '<div class="authored-empty"><h2>Keep review and authored work together</h2><p>Select a draft, inspect a signed record, or create a note or order. Work is saved locally and linked to this session’s immutable source snapshot.</p><p>Imported physiology and source records remain unchanged.</p></div>';
    const edit = this.edit,
      draft = r.state === "draft" && !this.session.archived;
    const lineage = recordLineage(this.records, r)
      .map(
        (link) =>
          `<button class="text-button" data-authored-select="${esc(link.id)}">${esc(link.label)}: ${esc(link.title)}</button>`,
      )
      .join("");
    const header = `<header class="authored-editor-header"><span class="session-tag">AUTHORED · ${esc(r.state.toUpperCase())}</span><h2>${esc(titleFor(r))}</h2><p>${esc(KINDS[r.kind])} · ${esc(this.session.patient)} · revision ${r.revision}</p>${lineage}</header>`;
    if (draft && !edit.review) {
      const conflict = edit.conflict
        ? `<section class="draft-conflict"><h3>Another saved version exists</h3><p>Your unsaved text is retained. Compare it with the current saved version before choosing.</p><details><summary>Current saved text and fields</summary><pre>${esc(JSON.stringify(r.content, null, 2))}</pre></details><button type="button" class="secondary" data-use-server>Use saved version</button><button type="button" class="secondary" data-keep-recovery>Keep my text and save against current revision</button></section>`
        : "";
      return `${header}<p class="authored-save-state" id="authored-save-state" role="status" data-state="${edit.dirty ? "unsaved" : "saved"}">${esc(edit.status)}</p>${edit.recovered ? '<p class="session-notice">Unsaved text recovered from this device. Save explicitly after reviewing it.</p>' : ""}${conflict}<form id="authored-form" class="authored-form"><div class="authored-fields">${this.editorFields(r.kind, edit.content)}</div><p class="session-footnote">Text limits count Unicode code points, including each combining mark: note text 100,000; instructions 4,000; dose 32; other text fields 160. Over-limit text stays in the editor until corrected.</p><p class="session-footnote">${r.kind === "note" ? "Signing makes this text immutable; later corrections use a linked addendum." : "This records a plan only. Blank optional fields remain unspecified. No medication knowledge, recommendations or execution are supplied."}</p><div class="authored-form-actions"><button type="button" class="secondary" data-save-draft ${this.busy ? "disabled" : ""}>Save draft</button><button type="submit" ${this.busy ? "disabled" : ""}>Review before signing</button></div></form>`;
    }
    const content = draft ? (edit.review?.content || edit.content) : r.content,
      issues = draft ? signIssues(r.kind, content, this.session.clock) : [];
    const body = `<dl class="authored-summary">${Object.entries(content)
      .map(
        ([key, value]) =>
          `<div class="${["text", "instructions"].includes(key) ? "field-wide" : ""}"><dt>${esc(LABELS[key] || key)}</dt><dd class="record-text">${esc(value === null || value === "" ? "Unspecified" : key === "plannedTime" ? fmt(value) : value)}${key === "plannedTime" && value ? `<small>Exact UTC time: ${esc(value)}</small>` : ""}</dd></div>`,
      )
      .join("")}</dl>`;
    const meta = `<dl class="authored-provenance"><div><dt>Created at replay time</dt><dd>${esc(fmt(r.createdTime))}</dd></div><div><dt>Signed at replay time</dt><dd>${esc(fmt(r.signedTime))}</dd></div><div><dt>Real UTC audit update</dt><dd>${esc(fmt(r.updatedAt))}</dd></div></dl>`;
    if (draft)
      return `${header}<h3 id="authored-review-title" tabindex="-1">Review before signing</h3>${body}${issues.length ? `<ul class="session-error">${issues.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : ""}<p class="session-notice">Signing uses the current replay time, ${esc(fmt(this.session.clock))}. ${r.kind === "note" ? "The signed text will be immutable." : "This signs intent only; nothing is administered, performed or resulted."}</p><div class="session-button-row"><button class="secondary" data-back-to-edit>Back to edit</button><button data-sign-record ${issues.length || this.busy ? "disabled" : ""}>Sign ${esc(KINDS[r.kind].toLowerCase())}</button></div>`;
    return `${header}${body}${meta}${r.state === "cancelled" ? `<p class="session-notice">Cancelled at ${esc(fmt(r.cancelledTime))} · ${esc(r.cancelReason || "No reason recorded")}</p>` : ""}${r.state === "signed" && !this.session.archived ? `<div class="session-button-row">${r.kind === "note" ? "<button data-addendum>Write linked addendum</button>" : "<button data-replace-order>Create linked replacement</button>"}</div>${r.kind !== "note" ? '<form id="authored-cancel-form"><label>Cancellation reason<input name="reason" data-code-point-limit="1000" required></label><button class="secondary" type="submit">Cancel this order intent</button></form>' : ""}` : ""}<p class="session-footnote">Signed authored content is immutable. Full lineage and transitions are retained.</p>`;
  }
  timeline() {
    if (!this.session || this.route().session !== this.session.id) return "";
    return `<section class="authored-source-panel"><h2>Authored session timeline</h2><p>These records document local notes and order intent; they are not imported events or evidence of execution.</p>${
      this.records
        .filter((r) => r.state !== "draft")
        .slice()
        .reverse()
        .map((r) => this.recordCard(r))
        .join("") || "<p>No signed authored records.</p>"
    }</section>`;
  }
  bind(root) {
    // Native maxlength counts UTF-16 units and silently truncates emoji pastes.
    // Keep input intact and use the same code-point limits as the server.
    root.querySelectorAll("[data-code-point-limit]").forEach((field) => {
      const validate = () => field.setCustomValidity(textLimitIssue(field.value,
        Number(field.dataset.codePointLimit), LABELS[field.name] || "Text"));
      validate();
      field.addEventListener("input", validate);
    });
    root
      .querySelector("#session-create-form")
      ?.addEventListener("submit", (e) => {
        e.preventDefault();
        this.create(Object.fromEntries(new FormData(e.target)));
      });
    root
      .querySelector("#session-reset-form")
      ?.addEventListener("submit", (e) => {
        e.preventDefault();
        const time = new FormData(e.target).get("startTime");
        this.action("reset", time ? { startTime: time + "Z" } : {});
      });
    root
      .querySelector("[data-session-refresh]")
      ?.addEventListener("click", async () => {
        try {
          await this.listing();
          this.error = "";
        } catch (e) {
          this.error = e.message;
        }
        this.hooks.render();
      });
    root
      .querySelectorAll("[data-open-session]")
      .forEach((el) =>
        el.addEventListener("click", () =>
          this.openSession(el.dataset.openSession),
        ),
      );
    root
      .querySelectorAll("[data-stored-session]")
      .forEach((el) =>
        el.addEventListener("click", () =>
          this.openSession(el.dataset.storedSession, true),
        ),
      );
    root
      .querySelector("[data-session-leave]")
      ?.addEventListener("click", () => this.leave());
    root.querySelectorAll("[data-session-action]").forEach((el) =>
      el.addEventListener("click", () => {
        if (this.edit?.dirty && el.dataset.sessionAction !== "pause") {
          this.error =
            "Save or resolve your draft before changing replay time.";
          this.hooks.render();
          return;
        }
        this.action(
          el.dataset.sessionAction,
          el.dataset.seconds ? { seconds: Number(el.dataset.seconds) } : {},
        );
      }),
    );
    root
      .querySelector("[data-session-speed]")
      ?.addEventListener("change", (e) =>
        this.action("speed", { speed: Number(e.target.value) }),
      );
    root
      .querySelectorAll("[data-create-record]")
      .forEach((el) =>
        el.addEventListener("click", () =>
          this.createRecord(el.dataset.createRecord),
        ),
      );
    root.querySelectorAll("[data-authored-select]").forEach((el) =>
      el.addEventListener("click", async () => {
        if (this.edit?.dirty && !(await this.saveDraft())) return;
        if (!this.session.paused) await this.action("pause");
        this.beginEdit(el.dataset.authoredSelect);
        this.hooks.openWorkflow();
      }),
    );
    const form = root.querySelector("#authored-form");
    const planned = form?.querySelector('[name="plannedTime"]');
    if (planned && this.edit) {
      this.edit.plannedControlValue = planned.value;
      planned.setAttribute("aria-describedby", "authored-planned-help");
    }
    root.querySelector("[data-clear-invalid-planned]")?.addEventListener("click", () => {
      this.input(form, { clearPlannedTime: true });
      this.hooks.render();
      document.getElementById("authored-plannedTime")?.focus();
    });
    form?.addEventListener("compositionstart", () => {
      if (this.edit) this.edit.composing = true;
      clearTimeout(this.autosave);
    });
    form?.addEventListener("compositionend", () => {
      if (this.edit) this.edit.composing = false;
      this.input(form);
    });
    form?.addEventListener("input", (event) => {
      if (event.isComposing && this.edit) this.edit.composing = true;
      this.input(form);
    });
    form?.addEventListener("change", () => this.input(form));
    form?.addEventListener("submit", (e) => {
      e.preventDefault();
      this.reviewDraft();
    });
    root
      .querySelector("[data-save-draft]")
      ?.addEventListener("click", async () => {
        const edit = this.edit;
        await this.saveDraft();
        this.hooks.render();
        if (this.edit === edit)
          document.querySelector("[data-save-draft]")?.focus();
      });
    root.querySelector("[data-back-to-edit]")?.addEventListener("click", () => {
      this.edit.review = false;
      this.hooks.render();
    });
    root
      .querySelector("[data-sign-record]")
      ?.addEventListener("click", () => this.recordAction("sign"));
    root.querySelector("[data-addendum]")?.addEventListener("click", () =>
      this.createRecord(
        "note",
        "addendum",
        this.records.find((r) => r.id === this.edit.id),
      ),
    );
    root.querySelector("[data-replace-order]")?.addEventListener("click", () =>
      this.createRecord(
        null,
        "replace",
        this.records.find((r) => r.id === this.edit.id),
      ),
    );
    root
      .querySelector("#authored-cancel-form")
      ?.addEventListener("submit", (e) => {
        e.preventDefault();
        this.recordAction("cancel", {
          reason: new FormData(e.target).get("reason"),
        });
      });
    root.querySelector("[data-use-server]")?.addEventListener("click", () => {
      this.edit.dirty = false;
      this.clearRecovery(recoveryKey(this.session.id, this.edit.id));
      this.beginEdit(this.edit.id);
      this.hooks.render();
    });
    root
      .querySelector("[data-keep-recovery]")
      ?.addEventListener("click", async () => {
        this.edit.pendingBody = null;
        await this.saveDraft({ overwrite: true });
        this.hooks.render();
      });
    root
      .querySelector("[data-retry-operation]")
      ?.addEventListener("click", () => this.retryPending());
    root
      .querySelector("[data-earlier-events]")
      ?.addEventListener("click", () => this.earlierEvents());
  }
}
