/* synthicu viewer page. Synthetic data. Clinician-designed.
   Every row the page shows comes from SynthAsof.makeView at the slider time (asof.js), so the page
   shows the record exactly as an agent would see it at that time. Codified answers are precomputed
   in Python for every slider hour. */
(function () {
  "use strict";
  var A = globalThis.SynthAsof;
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var UNIT = {
    "10*6/L": "×10⁶/L",  // fluid cell counts
    "mm[Hg]": "mmHg", Cel: "°C", "10*9/L": "×10⁹/L", "{score}": "", "1": "", "[pH]": "",
    "{INR}": "", "{ratio}": "", "cm[H2O]": "cmH₂O", "umol/L": "µmol/L", "ug/kg/min": "µg/kg/min",
    "ug/kg/h": "µg/kg/h", "ug/min": "µg/min", "U/min": "units/min", "U/h": "units/h", U: "units",
    unit: "unit", "/min": "/min"
  };
  var SOURCE = { ED: "the emergency department", ward: "a ward", theatre: "theatre" };
  var DEVICE_LEVEL = { room_air: 0, nasal_cannula: 1, face_mask: 1, venturi: 2, tracheostomy_mask: 2, hfnc: 3, cpap: 3, niv: 4, invasive_ventilation: 5 };
  var DEVICE_SHORT = { room_air: "Air", nasal_cannula: "NC", face_mask: "Mask", venturi: "Venturi", tracheostomy_mask: "Trach mask", hfnc: "HFNC", cpap: "CPAP", niv: "NIV", invasive_ventilation: "IMV" };
  var STAGES = [["gram", "Gram stain"], ["identification", "Identification"], ["susceptibility", "Susceptibilities"], ["final", "Final report"]];
  var SIR = { S: "sensitive", I: "intermediate", R: "resistant" };
  var REASON = {
    definition_disagreement: "Published definitions disagree.",
    missing_data_rule: "The answer depends on how missing data are handled.",
    baseline_choice: "The answer depends on the baseline chosen.",
    weight_choice: "The answer depends on which weight is used.",
    judgement_input: "The definition needs clinical judgement.",
    threshold_margin: "A value lies within its analytic variation of a threshold.",
    late_entry: "The answer changes when late entries for the window arrive."
  };
  var ACRONYM = {
    sofa: "SOFA", sofa2: "SOFA-2", kdigo: "KDIGO", pf: "P/F", sf: "S/F", news2: "NEWS2", map: "MAP", gcs: "GCS",
    fio2: "FiO2", spo2: "SpO2", pao2: "PaO2", paco2: "PaCO2", rrt: "RRT", crrt: "CRRT", ards: "ARDS", dka: "DKA",
    hco3: "HCO3", uo: "urine output", ne: "NE", nee: "noradrenaline-equivalent", cns: "CNS", cvs: "cardiovascular",
    "24h": "24 h", "6h": "6 h", "12h": "12 h", "48h": "48 h", aki: "AKI", bmi: "BMI", hr: "HR", rr: "RR"
  };

  var state = { i: 0, invalid: false, win: "stay", oracle: false };
  var openSet = new Set();
  var P = null, S = null, D = null, HOUR = 60, V = null, CE = {}, LR = {}, OV = null, raf = 0, lastW = 0;

  function isNull(x) { return x === null || x === undefined; }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" }[c];
    });
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function pretty(key) {
    if (isNull(key)) return "";
    var s = String(key).replace(/_/g, " ");
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  function unit(u) { return isNull(u) ? "" : Object.prototype.hasOwnProperty.call(UNIT, u) ? UNIT[u] : u; }
  function item(key) { return D.items[key] || { name: pretty(key), unit: "", decimals: null, category: "" }; }
  function drugName(k) { return D.drugs[k] ? D.drugs[k].name : pretty(k); }
  function num(v, dec) {
    if (isNull(v) || typeof v !== "number" || !isFinite(v)) return "";
    if (isNull(dec)) {
      var a = Math.abs(v);
      dec = Number.isInteger(v) ? 0 : a >= 100 ? 0 : a >= 10 ? 1 : 2;
    }
    var s = v.toFixed(dec);
    return s.charAt(0) === "-" ? "−" + s.slice(1) : s;
  }

  /* ---------------------------------------------------------------- time */
  function abs(t) { return P.base_ms + t * P.unit_ms; }
  function dt(t) { return new Date(abs(t)); }
  function clock(t) { var d = dt(t); return pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()); }
  function dayLabel(t) { var d = dt(t); return d.getUTCDate() + " " + MON[d.getUTCMonth()]; }
  function full(t) { return dayLabel(t) + " " + dt(t).getUTCFullYear() + " " + clock(t); }
  function when(t) { return isNull(t) ? "" : dayLabel(t) + " " + clock(t); }
  function hours(a, b) { return ((b - a) * P.unit_ms) / 36e5; }
  function dur(h) {
    if (h < 1) return Math.round(h * 60) + " min";
    if (h < 72) return (Math.round(h * 10) / 10).toString().replace(/\.0$/, "") + " h";
    var d = Math.floor(h / 24);
    return d + " d " + Math.round(h - d * 24) + " h";
  }
  function now() { return P.hours[state.i]; }
  function parseIso(s) {
    var m = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(?:\.\d+)?)?(Z|[+-]00:?00)?$/.exec(s);
    if (!m) return null;
    var ms = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
    return (ms - P.base_ms) / P.unit_ms;
  }

  /* ---------------------------------------------------------------- view helpers */
  function tab(name) { return A.table(V, name, state.invalid); }
  function bad(r) { return A.isInvalid(V, r); }
  function latest(rows) {
    for (var i = rows.length - 1; i >= 0; i--) {
      var r = rows[i];
      if (!bad(r) && (!isNull(r.value_num) || !isNull(r.value_text))) return r;
    }
    return null;
  }
  function ce(key) { return CE[key] || []; }
  function lr(key) { return LR[key] || []; }
  function domain() {
    var t = now();
    if (state.win === "day") return [t - 24 * HOUR, t];
    return [P.admit, P.hours[P.hours.length - 1]];
  }
  function ORA() { return !!(OV && state.oracle); }
  function oTags(row) { return ORA() && OV.tags ? OV.tags(row) : ""; }

  /* ---------------------------------------------------------------- charts */
  function r1(v) { return Math.round(v * 10) / 10; }
  function frame(w, h, dom, yr, m) {
    m = Object.assign({ l: 36, r: 8, t: 6, b: 18 }, m || {});
    var pw = Math.max(10, w - m.l - m.r), ph = Math.max(6, h - m.t - m.b);
    var sx = pw / (dom[1] - dom[0] || 1), sy = ph / (yr[1] - yr[0] || 1);
    return {
      w: w, h: h, m: m, pw: pw, ph: ph, dom: dom, yr: yr,
      X: function (x) { return m.l + (x - dom[0]) * sx; },
      Y: function (y) { return m.t + ph - (y - yr[0]) * sy; }
    };
  }
  function niceStep(span, n) {
    var raw = span / Math.max(1, n);
    var mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var norm = raw / mag;
    return (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
  }
  function yTicks(yr, n) {
    var st = niceStep(yr[1] - yr[0] || 1, n), out = [];
    for (var v = Math.ceil(yr[0] / st - 1e-9) * st; v <= yr[1] + 1e-9; v += st) out.push(Math.round(v / st) * st);
    return { ticks: out, step: st };
  }
  function tickLabel(v, st) {
    if (st >= 1) return num(Math.round(v), 0);
    return num(v, Math.min(3, Math.ceil(-Math.log10(st) - 1e-9)));
  }
  function autoRange(vals, o) {
    var lo = Infinity, hi = -Infinity, i;
    for (i = 0; i < vals.length; i++) { if (vals[i] < lo) lo = vals[i]; if (vals[i] > hi) hi = vals[i]; }
    var inc = o.incl || [];
    for (i = 0; i < inc.length; i++) { if (inc[i] < lo) lo = inc[i]; if (inc[i] > hi) hi = inc[i]; }
    if (!isFinite(lo)) { lo = o.empty ? o.empty[0] : 0; hi = o.empty ? o.empty[1] : 1; }
    var span = Math.max(hi - lo, o.minSpan || 1), mid = (lo + hi) / 2;
    lo = Math.min(lo, mid - span / 2);
    hi = Math.max(hi, mid + span / 2);
    lo -= span * 0.08;
    hi += span * 0.08;
    if (!isNull(o.floor)) lo = Math.max(lo, o.floor);
    if (!isNull(o.ceil)) hi = Math.min(hi, o.ceil);
    return [lo, hi];
  }
  function xTicks(dom, w) {
    var spanH = hours(dom[0], dom[1]);
    var target = w < 420 ? 4 : 6, steps = [1, 2, 3, 6, 12, 24, 48, 72, 168, 336], step = 336;
    for (var k = 0; k < steps.length; k++) if (spanH / steps[k] <= target) { step = steps[k]; break; }
    var stepMs = step * 36e5, a0 = abs(dom[0]), a1 = abs(dom[1]), out = [];
    for (var a = Math.ceil(a0 / stepMs) * stepMs; a <= a1 + 1e-6; a += stepMs) {
      var d = new Date(a), t = (a - P.base_ms) / P.unit_ms;
      var midnight = d.getUTCHours() === 0 && d.getUTCMinutes() === 0;
      out.push({ t: t, label: step >= 24 || midnight ? d.getUTCDate() + " " + MON[d.getUTCMonth()] : pad(d.getUTCHours()) + ":00" });
    }
    return out;
  }
  function svgOpen(f, label, cls) {
    return '<svg class="chart ' + (cls || "") + '" width="' + f.w + '" height="' + f.h + '" viewBox="0 0 ' + f.w + " " + f.h +
      '" role="img" aria-label="' + esc(label) + '"><rect class="plot" x="' + f.m.l + '" y="' + f.m.t + '" width="' + r1(f.pw) + '" height="' + r1(f.ph) + '"/>';
  }
  function svgFuture(f, t) {
    if (t >= f.dom[1]) return "";
    var x0 = r1(f.X(Math.max(t, f.dom[0]))), x1 = r1(f.X(f.dom[1]));
    var s = '<rect class="future" x="' + x0 + '" y="' + f.m.t + '" width="' + r1(x1 - x0) + '" height="' + r1(f.ph) + '"/>';
    if (x1 - x0 > 84 && f.ph > 24) s += '<text x="' + r1(x1 - 4) + '" y="' + (f.m.t + 12) + '" text-anchor="end">not yet known</text>';
    return s;
  }
  function svgGrid(f, n) {
    var yt = yTicks(f.yr, n), s = "";
    for (var i = 0; i < yt.ticks.length; i++) {
      var y = r1(f.Y(yt.ticks[i]));
      s += '<line class="grid" x1="' + f.m.l + '" x2="' + r1(f.m.l + f.pw) + '" y1="' + y + '" y2="' + y + '"/>';
      s += '<text x="' + (f.m.l - 4) + '" y="' + (y + 3.5) + '" text-anchor="end">' + tickLabel(yt.ticks[i], yt.step) + "</text>";
    }
    return s;
  }
  function svgX(f) {
    var ticks = xTicks(f.dom, f.w), s = "", y = f.m.t + f.ph;
    for (var i = 0; i < ticks.length; i++) {
      var x = r1(f.X(ticks[i].t));
      s += '<line class="grid" x1="' + x + '" x2="' + x + '" y1="' + y + '" y2="' + (y + 4) + '"/>';
      var anchor = x < f.m.l + 16 ? "start" : x > f.m.l + f.pw - 16 ? "end" : "middle";
      s += '<text x="' + x + '" y="' + (y + 14) + '" text-anchor="' + anchor + '">' + ticks[i].label + "</text>";
    }
    return s;
  }
  function svgNow(f, t) {
    if (t < f.dom[0] || t > f.dom[1]) return "";
    var x = r1(f.X(t));
    return '<line class="now" x1="' + x + '" x2="' + x + '" y1="' + (f.m.t - 2) + '" y2="' + r1(f.m.t + f.ph) + '"/>';
  }
  function svgRef(f, v) {
    if (v < f.yr[0] || v > f.yr[1]) return "";
    var y = r1(f.Y(v));
    return '<line class="ref" x1="' + f.m.l + '" x2="' + r1(f.m.l + f.pw) + '" y1="' + y + '" y2="' + y + '"/>';
  }
  function linePath(f, pts, maxGap) {
    var d = "", prev = null;
    for (var i = 0; i < pts.length; i++) {
      var x = r1(f.X(pts[i][0])), y = r1(f.Y(pts[i][1]));
      d += (prev === null || pts[i][0] - prev > maxGap ? "M" : "L") + x + " " + y;
      prev = pts[i][0];
    }
    return d;
  }
  function stepPath(f, pts, tEnd) {
    var d = "";
    for (var i = 0; i < pts.length; i++) {
      var x = r1(f.X(pts[i][0])), y = r1(f.Y(pts[i][1]));
      d += (i ? "H" + x + "V" + y : "M" + x + " " + y);
    }
    if (pts.length) d += "H" + r1(f.X(tEnd));
    return d;
  }
  /* The time at which the patient left, or now while the patient is here. */
  function here() { var d = tab("discharges")[0]; return d ? Math.min(now(), d.event_time) : now(); }
  function inDom(f, t) { return t >= f.dom[0] && t <= f.dom[1]; }
  function cross(x, y) { return "M" + (x - 3) + " " + (y - 3) + "L" + (x + 3) + " " + (y + 3) + "M" + (x - 3) + " " + (y + 3) + "L" + (x + 3) + " " + (y - 3); }

  /* series: {pts: [[t, v, row]], kind: line|hollow|step, maxGap} ; o.bad: [[t, v, row]] */
  function timeChart(o) {
    var f = frame(o.w, o.h, o.dom, o.yr, o.margin);
    var s = svgOpen(f, o.label, o.cls) + svgFuture(f, o.t) + svgGrid(f, o.h < 90 ? 3 : 4);
    (o.refs || []).forEach(function (v) { s += svgRef(f, v); });
    (o.series || []).forEach(function (se) {
      var pts = se.pts.filter(function (p) { return inDom(f, p[0]); });
      if (se.kind === "step") {
        var prior = se.pts.filter(function (p) { return p[0] < f.dom[0]; });
        if (prior.length) pts.unshift([f.dom[0], prior[prior.length - 1][1]]);
        if (pts.length) s += '<path class="step" d="' + stepPath(f, pts, Math.min(o.t, here(), f.dom[1])) + '"/>';
        return;
      }
      if (se.kind === "hollow") {
        pts.forEach(function (p) { s += '<circle class="dot2" cx="' + r1(f.X(p[0])) + '" cy="' + r1(f.Y(p[1])) + '" r="2.4"/>'; });
        return;
      }
      if (pts.length > 1) s += '<path class="ln" d="' + linePath(f, pts, se.maxGap || 3 * HOUR) + '"/>';
      if (pts.length <= 60) pts.forEach(function (p) { s += '<circle class="pt" cx="' + r1(f.X(p[0])) + '" cy="' + r1(f.Y(p[1])) + '" r="1.9"/>'; });
      if (pts.length) {
        var lp = pts[pts.length - 1];
        s += '<circle class="last" cx="' + r1(f.X(lp[0])) + '" cy="' + r1(f.Y(lp[1])) + '" r="3.4"/>';
      }
    });
    (o.bad || []).forEach(function (p) {
      if (inDom(f, p[0])) s += '<path class="bad" d="' + cross(r1(f.X(p[0])), r1(f.Y(Math.max(f.yr[0], Math.min(f.yr[1], p[1]))))) + '"/>';
    });
    if (ORA() && OV.chartExtras) s += OV.chartExtras(f, o);
    s += svgNow(f, o.t) + svgX(f);
    return s + "</svg>";
  }
  function pts(rows) {
    var out = [];
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (!bad(r) && !isNull(r.value_num) && !isNull(r.event_time)) out.push([r.event_time, r.value_num, r]);
    }
    return out;
  }
  function badPts(rows) {
    var out = [];
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (bad(r) && !isNull(r.value_num)) out.push([r.event_time, r.value_num, r]);
    }
    return out;
  }
  function vals(seriesList, dom) {
    var out = [];
    seriesList.forEach(function (p) { if (p[0] >= dom[0] && p[0] <= dom[1]) out.push(p[1]); });
    return out;
  }
  function spark(rows, w, h, lo, hi) {
    var p = pts(rows), t = now(), dom = [P.admit, Math.max(t, P.admit + HOUR)];
    var s = '<svg class="chart spark" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + " " + h + '" aria-hidden="true">';
    if (!p.length) return s + "</svg>";
    var yr = autoRange(p.map(function (q) { return q[1]; }), { minSpan: 1e-9 });
    if (yr[1] - yr[0] < 1e-6) yr = [yr[0] - 1, yr[1] + 1];
    var f = frame(w, h, dom, yr, { l: 2, r: 4, t: 4, b: 4 });
    if (!isNull(lo) && !isNull(hi)) {
      var y0 = Math.max(f.m.t, f.Y(Math.min(hi, yr[1]))), y1 = Math.min(f.m.t + f.ph, f.Y(Math.max(lo, yr[0])));
      if (y1 > y0) s += '<rect class="band" x="' + f.m.l + '" y="' + r1(y0) + '" width="' + r1(f.pw) + '" height="' + r1(y1 - y0) + '"/>';
    }
    if (p.length > 1) s += '<path class="ln" d="' + linePath(f, p, 1e12) + '"/>';
    var lp = p[p.length - 1];
    s += '<circle class="last" cx="' + r1(f.X(lp[0])) + '" cy="' + r1(f.Y(lp[1])) + '" r="2.6"/>';
    return s + "</svg>";
  }

  /* ---------------------------------------------------------------- sections */
  function body(id) { return document.querySelector("#" + id + " .body"); }
  function setHtml(el, html) { if (el) el.innerHTML = html; }
  function width() {
    var el = document.getElementById("app");
    return Math.max(260, Math.min(728, el.clientWidth - 32));
  }
  function tag(text, cls) { return '<span class="tag ' + (cls || "info") + '">' + esc(text) + "</span>"; }
  function lateTag(r) {
    if (isNull(r.available_time) || isNull(r.event_time)) return "";
    var h = hours(r.event_time, r.available_time);
    return h > 1 ? tag("charted " + dur(h) + " after the event", "warn") : "";
  }
  function statusTags(r, table) {
    var s = "";
    if (bad(r)) s += tag(r.status === "cancelled" ? "Cancelled" : "Entered in error", "bad");
    if (r.status === "amended" || r.status === "corrected") {
      var prev = null;
      if (!isNull(r.supersedes_row_id)) {
        var vis = V.visible[table];
        for (var i = 0; i < vis.length; i++) if (vis[i].row_id === r.supersedes_row_id) { prev = vis[i]; break; }
      }
      var was = prev ? (isNull(prev.value_num) ? prev.value_text : num(prev.value_num, item(prev.item_key).decimals)) : null;
      s += tag((r.status === "amended" ? "Amended" : "Corrected") + (was ? ", was " + was : ""), "warn");
    } else if (r.status === "preliminary") s += tag("Preliminary", "info");
    if (!isNull(r.comment) && /haemoly|hemoly/i.test(r.comment)) s += tag("Haemolysed", "warn");
    return s;
  }
  function commentText(r) {
    if (isNull(r.comment) || r.comment === "") return "";
    if (/haemoly|hemoly/i.test(r.comment) && r.comment.length < 14) return "";
    return '<span class="sub">' + esc(r.comment) + "</span>";
  }
  function valueOf(r) {
    if (!r) return "";
    if (!isNull(r.value_num)) return num(r.value_num, item(r.item_key).decimals);
    return isNull(r.value_text) ? "" : pretty(r.value_text);
  }

  function renderHeader(t) {
    var pat = tab("patients")[0], adm = tab("admissions")[0], dis = tab("discharges")[0];
    var h = "<h1>Stay " + esc(P.stay_id) + "</h1>";
    if (pat) {
      var who = [pretty(pat.sex), isNull(pat.age_years) ? null : pat.age_years + " years"].filter(Boolean).join(", ");
      h += '<p class="who">' + esc(who) + "</p>";
    } else h += '<p class="who muted">Patient details not yet visible</p>';
    if (adm) {
      h += '<p class="adm">Admitted from ' + esc(SOURCE[adm.admit_source] || pretty(adm.admit_source) || "an unknown source") +
        " on " + esc(full(adm.admit_time)) + "</p>";
    }
    if (dis) {
      h += '<p class="status-pill">' + (dis.discharge_status === "died" ? "Died " : "Discharged alive ") + esc(full(dis.event_time)) + "</p>";
    }
    var facts = [];
    var we = latest(ce("weight_estimated")), wm = latest(ce("weight_measured"));
    var wt = [];
    if (we) wt.push(num(we.value_num, 1) + " kg estimated (" + when(we.event_time) + ")");
    if (wm) wt.push(num(wm.value_num, 1) + " kg measured (" + when(wm.event_time) + ")");
    facts.push(["Weight", wt.length ? esc(wt.join("; ")) : '<span class="muted">Not charted yet</span>']);
    if (pat) {
      if (!isNull(pat.height_cm)) facts.push(["Height", num(pat.height_cm, 0) + " cm"]);
      var com = isNull(pat.comorbidities) || pat.comorbidities === "" ? [] : pat.comorbidities.split(";");
      facts.push(["Comorbidities", com.length ? esc(com.map(function (k) { return D.conditions[k] || pretty(k); }).join(", ")) : "None recorded"]);
      facts.push([
        "Premorbid creatinine",
        isNull(pat.premorbid_creatinine_umol_l)
          ? "Not recorded"
          : num(pat.premorbid_creatinine_umol_l, 0) + " µmol/L" + (isNull(pat.premorbid_creatinine_date) ? "" : " on " + esc(full(pat.premorbid_creatinine_date).slice(0, -6)))
      ]);
    }
    var conds = tab("conditions").slice().sort(A.byEventTime).map(function (c) {
      var s = esc(D.conditions[c.condition_key] || pretty(c.condition_key));
      var meta = [c.verification, c.clinical_status === "resolved" ? "resolved" : null].filter(Boolean).join(", ");
      return s + (meta ? ' <span class="muted">(' + esc(meta) + ")</span>" : "") + oTags(c) + (bad(c) ? tag("Entered in error", "bad") : "");
    });
    facts.push(["Conditions", conds.length ? conds.join("<br>") : '<span class="muted">None charted yet</span>']);
    var procs = tab("procedures").slice().sort(A.byEventTime).map(function (p) {
      var name = esc(D.procedures[p.procedure_key] || pretty(p.procedure_key));
      if (!isNull(p.laterality)) name += " (" + esc(p.laterality) + ")";  // the side charted with the row
      if (isNull(p.end_time)) return name + ' <span class="muted">since ' + esc(when(p.start_time)) + "</span>";
      if (p.end_time === p.start_time || p.procedure_key === "intubation" || p.procedure_key === "extubation") return name + ' <span class="muted">' + esc(when(p.start_time)) + "</span>";
      return name + ' <span class="muted">' + esc(when(p.start_time)) + " to " + esc(when(p.end_time)) + "</span>";
    });
    facts.push(["Procedures", procs.length ? procs.join("<br>") : '<span class="muted">None charted yet</span>']);
    h += '<dl class="facts">' + facts.map(function (f) { return "<div><dt>" + f[0] + "</dt><dd>" + f[1] + "</dd></div>"; }).join("") + "</dl>";
    setHtml(document.getElementById("stay"), h);
  }

  function vitalBlock(o, W) {
    var all = [];
    o.series.forEach(function (se) { all = all.concat(se.pts); });
    var dom = domain();
    var chart;
    if (!all.length && !(o.bad || []).length) {
      chart = '<p class="nodata">No values charted by this time.</p>';
    } else {
      var yr = autoRange(vals(all, dom), o.range);
      chart = timeChart({ w: W, h: 104, dom: dom, t: now(), yr: yr, series: o.series, bad: o.bad, refs: o.refs, label: o.name + " chart", cls: o.cls, keys: o.keys });
    }
    var head = '<div class="vhead"><span class="vname">' + esc(o.name) + (o.sub ? "<small>" + esc(o.sub) + "</small>" : "") + "</span>" +
      '<span class="vval">' + (o.value || '<span class="muted">none yet</span>') + "</span></div>";
    return '<div class="vital ' + o.cls + '">' + head + '<div class="vmeta">' + (o.meta || "") + "</div>" + chart + "</div>";
  }
  function latestMeta(r) {
    if (!r) return "";
    var age = hours(r.event_time, now());
    var s = "at " + esc(when(r.event_time)) + (age >= 1.5 ? ", " + dur(age) + " before the as-of time" : "");
    return s + lateTag(r) + oTags(r) + (isNull(r.comment) || r.comment === "" ? "" : '<span class="sub">' + esc(r.comment) + "</span>");
  }
  function renderVitals(W) {
    var out = [];
    function simple(key, name, cls, refs, range, dec, maxGapH, extraSeries) {
      var rows = ce(key), r = latest(rows), u = unit(item(key).unit);
      var series = [{ pts: pts(rows), kind: "line", maxGap: (maxGapH || 3) * HOUR }].concat(extraSeries || []);
      out.push(vitalBlock({
        name: name, cls: cls, series: series, bad: badPts(rows), refs: refs, range: range, keys: [key],
        value: r ? "<b>" + num(r.value_num, dec) + '</b><span class="u">' + esc(u) + "</span>" : "",
        meta: latestMeta(r)
      }, W));
    }
    simple("hr", "Heart rate", "c-hr", [], { minSpan: 30, floor: 0 }, 0);
    // mean arterial pressure: arterial line as a line, non-invasive as open circles
    var art = ce("map_art"), nib = ce("map_nibp");
    var la = latest(art), ln = latest(nib), lm = la && (!ln || la.event_time >= ln.event_time) ? la : ln;
    var value = "", sub = "";
    if (lm) {
      var isArt = lm === la, sb = latest(ce(isArt ? "sbp_art" : "sbp_nibp").filter(function (x) { return x.event_time === lm.event_time; }));
      var db = latest(ce(isArt ? "dbp_art" : "dbp_nibp").filter(function (x) { return x.event_time === lm.event_time; }));
      value = (sb && db ? '<span class="bp">' + num(sb.value_num, 0) + "/" + num(db.value_num, 0) + "</span>" : "") + "<b>" + num(lm.value_num, 0) + '</b><span class="u">mmHg</span>';
      sub = isArt ? "arterial line" : "non-invasive";
    }
    out.push(vitalBlock({
      name: "Mean arterial pressure", sub: sub, cls: "c-map", keys: ["map_art", "map_nibp"],
      series: [{ pts: pts(art), kind: "line" }, { pts: pts(nib), kind: "hollow" }],
      bad: badPts(art).concat(badPts(nib)), refs: [65], range: { minSpan: 30, incl: [65], floor: 0 },
      value: value, meta: latestMeta(lm) + (nib.length && art.length ? '<span class="sub">Line: arterial. Circles: non-invasive.</span>' : "")
    }, W));
    simple("spo2", "SpO2", "c-spo2", [92], { minSpan: 10, incl: [92], ceil: 100.5 }, 0);
    var rt = ce("rr_total");
    simple("rr", "Respiratory rate", "c-rr", [], { minSpan: 12, floor: 0 }, 0, 3, rt.length ? [{ pts: pts(rt), kind: "hollow" }] : []);
    simple("temp", "Temperature", "c-temp", [36, 38], { minSpan: 2, incl: [36, 38] }, 1, 9);
    // neurology at a glance
    var kv = [];
    var g = latest(ce("gcs_total"));
    if (g) kv.push(["GCS", isNull(g.value_text) ? num(g.value_num, 0) : g.value_text, g]);
    var rass = latest(ce("rass"));
    if (rass) kv.push(["RASS", (rass.value_num > 0 ? "+" : "") + num(rass.value_num, 0), rass]);
    var cam = latest(ce("cam_icu"));
    if (cam) kv.push(["CAM-ICU", pretty(cam.value_text), cam]);
    var neuro = kv.length
      ? "<h3>Neurology</h3>" + '<div class="kvs">' + kv.map(function (k) {
        return '<div class="kv"><span class="k">' + k[0] + '</span><span class="v">' + esc(k[1]) + '</span><span class="t">' + esc(when(k[2].event_time)) + "</span></div>";
      }).join("") + "</div>"
      : "";
    var shaded = domain()[1] > now();
    var legend = '<p class="legend">' + (shaded ? "<i></i>Shaded: after the as-of time, not yet known. " : "") + '<i class="ln-key"></i>As-of time.' +
      (state.invalid ? " Crosses: entered in error." : "") + "</p>";
    setHtml(body("vitals"), out.join("") + legend + neuro);
  }

  function renderResp(W) {
    var t = now(), dom = domain();
    var dev = ce("o2_device").filter(function (r) { return !bad(r) && !isNull(r.value_text); });
    var prone = ce("prone").filter(function (r) { return !bad(r); });
    var s = "";
    if (!dev.length && !ce("fio2").length) {
      setHtml(body("resp"), '<p class="empty">No respiratory support charted yet.</p>');
      return;
    }
    // device band
    var f = frame(W, 40, dom, [0, 1], { l: 36, r: 8, t: 2, b: 10 });
    var band = svgOpen(f, "Oxygen device over time", "c-resp") + svgFuture(f, t);
    if (!dev.length) band += '<text x="' + (f.m.l + 6) + '" y="17">No oxygen device charted</text>';
    for (var i = 0; i < dev.length; i++) {
      var a = Math.max(dev[i].event_time, dom[0]);
      var b = Math.min(i + 1 < dev.length ? dev[i + 1].event_time : t, here(), dom[1]);
      if (b <= a) continue;
      var x0 = r1(f.X(a)), x1 = r1(f.X(b)), lv = DEVICE_LEVEL[dev[i].value_text];
      lv = isNull(lv) ? 2 : lv;
      band += '<rect class="dev lv' + lv + '" x="' + x0 + '" y="2" width="' + Math.max(0.8, r1(x1 - x0)) + '" height="22"/>';
      var lab = DEVICE_SHORT[dev[i].value_text] || pretty(dev[i].value_text);
      if (x1 - x0 > lab.length * 6.5 + 6) band += '<text class="devt' + (lv >= 4 ? " on-dark" : "") + '" x="' + r1((x0 + x1) / 2) + '" y="17" text-anchor="middle">' + esc(lab) + "</text>";
    }
    var pOn = null;
    for (var j = 0; j <= prone.length; j++) {
      var pr = prone[j], isOn = pr && String(pr.value_text).toLowerCase() === "on";
      if (pOn === null && isOn) pOn = pr.event_time;
      else if (pOn !== null && (!pr || !isOn)) {
        var e = pr ? pr.event_time : t, pa = Math.max(pOn, dom[0]), pb = Math.min(e, dom[1]);
        if (pb > pa) band += '<rect class="prone" x="' + r1(f.X(pa)) + '" y="27" width="' + r1(f.X(pb) - f.X(pa)) + '" height="4"/>';
        pOn = null;
      }
    }
    band += svgNow(f, t) + "</svg>";
    s += band;
    var curDev = dev.length ? dev[dev.length - 1] : null;
    var fio = ce("fio2"), peep = ce("peep"), cpap = ce("cpap");
    s += timeChart({ w: W, h: 86, dom: dom, t: t, yr: [0.21, 1.0], series: [{ pts: pts(fio), kind: "step" }], bad: badPts(fio), label: "FiO2 over time", cls: "c-resp", keys: ["fio2"] });
    var pe = pts(peep).concat(pts(cpap)).sort(function (x, y) { return x[0] - y[0]; });
    if (pe.length) {
      var yr = autoRange(pe.map(function (p) { return p[1]; }), { minSpan: 10, floor: 0, incl: [0] });
      s += timeChart({ w: W, h: 72, dom: dom, t: t, yr: yr, series: [{ pts: pe, kind: "step" }], label: "PEEP or CPAP over time", cls: "c-ink", keys: ["peep", "cpap"] });
    }
    s += '<p class="legend">Band: oxygen device, darker for more support' + (prone.length ? "; black bar: prone" : "") + ". Middle: FiO2 (0.21 to 1.0)." + (pe.length ? " Bottom: PEEP or CPAP, cmH₂O." : "") + "</p>";
    // current settings
    var since = curDev ? curDev.event_time : -Infinity;
    var keys = [["o2_device", "Device"], ["fio2", "FiO2"], ["o2_flow", "Oxygen flow"], ["hfnc_flow", "HFNC flow"], ["peep", "PEEP"], ["cpap", "CPAP"],
      ["vent_mode", "Mode"], ["vt_set", "Set tidal volume"], ["rr_set", "Set rate"], ["rr_total", "Total rate"], ["prone", "Prone"]];
    var kv = [];
    keys.forEach(function (k) {
      var r = latest(ce(k[0]));
      if (!r) return;
      var v = k[0] === "o2_device" ? D.devices[r.value_text] || pretty(r.value_text) : valueOf(r);
      var u = isNull(r.value_num) ? "" : unit(item(k[0]).unit);
      var stale = k[0] !== "o2_device" && r.event_time < since;
      kv.push('<div class="kv' + (stale ? " stale" : "") + '"><span class="k">' + k[1] + '</span><span class="v">' + esc(v) + (u ? '<span class="u">' + esc(u) + "</span>" : "") +
        '</span><span class="t">' + esc(when(r.event_time)) + (stale ? ", before the device change" : "") + "</span>" + oTags(r) + "</div>");
    });
    s += "<h3>Latest settings</h3>" + '<div class="kvs">' + kv.join("") + "</div>";
    setHtml(body("resp"), s);
  }

  function infusionRuns(drug) {
    var rows = tab("medication_administrations").filter(function (r) { return r.drug_key === drug && !isNull(r.rate) && !bad(r); });
    return rows.sort(function (a, b) { return a.start_time - b.start_time; });
  }
  /* Total rate of the segments running at x: start <= x < end. A visible segment with no end
     time is still running at T (the view hides future end times). */
  function rateAt(segs, x) {
    var tot = 0;
    for (var i = 0; i < segs.length; i++) {
      var e = isNull(segs[i].end_time) ? Infinity : segs[i].end_time;
      if (segs[i].start_time <= x && x < e) tot += segs[i].rate;
    }
    return tot;
  }
  function stepFromSegs(segs, t) {
    var cuts = [];
    segs.forEach(function (s) { cuts.push(s.start_time); if (!isNull(s.end_time)) cuts.push(s.end_time); });
    cuts = Array.from(new Set(cuts)).filter(function (c) { return c <= t; }).sort(function (a, b) { return a - b; });
    var out = [];
    for (var i = 0; i < cuts.length; i++) {
      var r = rateAt(segs, cuts[i]);
      if (!out.length || out[out.length - 1][1] !== r) out.push([cuts[i], r]);
    }
    return out;
  }
  /* The segment that ended last (only called when none is running). */
  function lastEnd(segs) {
    var best = null;
    segs.forEach(function (s) { if (!isNull(s.end_time) && (!best || s.end_time >= best.end)) best = { end: s.end_time, row: s }; });
    return best || { end: segs[segs.length - 1].start_time, row: segs[segs.length - 1] };
  }
  function runStart(segs, cur) {
    var st = cur.start_time;
    for (var i = segs.length - 1; i >= 0; i--) {
      var e = segs[i].end_time;
      if (!isNull(e) && e === st && segs[i].start_time < st) st = segs[i].start_time;
    }
    return st;
  }
  function renderDrugs(W) {
    var t = now(), dom = domain(), s = "";
    var na = infusionRuns("noradrenaline");
    var running = na.filter(function (r) { return r.start_time <= t && isNull(r.end_time); });
    var cur = running.length ? running[running.length - 1] : null;
    var nunit = cur ? cur.rate_unit : na.length ? na[na.length - 1].rate_unit : "ug/kg/min";
    var steps = stepFromSegs(na.filter(function (r) { return r.rate_unit === nunit; }), t);
    var peak = steps.reduce(function (m, p) { return Math.max(m, p[1]); }, 0);
    var value = cur ? "<b>" + num(rateAt(na, t), 2) + '</b><span class="u">' + esc(unit(nunit)) + "</span>" : "";
    var meta = "";
    if (cur) meta = "running since " + esc(when(runStart(na, cur))) + (isNull(cur.weight_used_kg) ? "" : ", per-kg rate uses " + num(cur.weight_used_kg, 1) + " kg") + oTags(cur);
    else if (na.length) {
      var gap = lastEnd(na);
      if (t - gap.end <= 2 * HOUR) {
        value = '<span class="muted">no running segment</span>';
        meta = "last segment, " + num(gap.row.rate, 2) + " " + esc(unit(gap.row.rate_unit)) + ", ended " + esc(when(gap.end)) + "; no later segment charted by this time";
      } else meta = "stopped at " + esc(when(gap.end)) + ", highest so far " + num(peak, 2) + " " + esc(unit(nunit));
    } else meta = "not given so far";
    var chart = "";
    if (na.length) {
      var yr = [0, Math.max(0.1, peak * 1.15)];
      var f = frame(W, 96, dom, yr);
      chart = svgOpen(f, "Noradrenaline rate over time", "c-drug") + svgFuture(f, t) + svgGrid(f, 3);
      var stp = steps.filter(function (p) { return p[0] <= dom[1]; });
      var prior = stp.filter(function (p) { return p[0] < dom[0]; });
      stp = stp.filter(function (p) { return p[0] >= dom[0]; });
      if (prior.length) stp.unshift([dom[0], prior[prior.length - 1][1]]);
      if (stp.length) {
        var end = Math.min(t, dom[1]), d = stepPath(f, stp, end);
        chart += '<path class="area" d="' + d + "V" + r1(f.Y(0)) + "H" + r1(f.X(stp[0][0])) + 'Z"/><path class="step" d="' + d + '"/>';
      }
      if (ORA() && OV.chartExtras) chart += OV.chartExtras(f, { keys: ["noradrenaline"], t: t });
      chart += svgNow(f, t) + svgX(f) + "</svg>";
    }
    s += '<div class="vital c-drug"><div class="vhead"><span class="vname">Noradrenaline</span><span class="vval">' + (value || '<span class="muted">not running</span>') + "</span></div>" +
      '<div class="vmeta">' + meta + "</div>" + chart + "</div>";
    // other infusions
    var meds = tab("medication_administrations");
    var infusions = {};
    meds.forEach(function (r) { if (!isNull(r.rate) && r.drug_key !== "noradrenaline") (infusions[r.drug_key] = infusions[r.drug_key] || []).push(r); });
    var lines = [];
    Object.keys(infusions).sort(function (a, b) {
      var va = D.vasoactive.indexOf(a) >= 0 ? 0 : 1, vb = D.vasoactive.indexOf(b) >= 0 ? 0 : 1;
      return va - vb || drugName(a).localeCompare(drugName(b));
    }).forEach(function (k) {
      var segs = infusions[k].slice().sort(function (a, b) { return a.start_time - b.start_time; });
      var good = segs.filter(function (r) { return !bad(r); });
      var run = good.filter(function (r) { return r.start_time <= t && isNull(r.end_time); });
      var c = run.length ? run[run.length - 1] : null;
      var val = c ? num(rateAt(good, t), null) + " " + unit(c.rate_unit) : "not running";
      var sub = "";
      if (c) sub = "since " + when(runStart(good, c)) + (isNull(c.weight_used_kg) ? "" : ", " + num(c.weight_used_kg, 1) + " kg used");
      else if (good.length) {
        var g = lastEnd(good);
        if (t - g.end <= 2 * HOUR) { val = "no running segment"; sub = "last segment " + num(g.row.rate, null) + " " + unit(g.row.rate_unit) + " ended " + when(g.end) + "; no later segment charted by this time"; }
        else sub = "stopped " + when(g.end);
      }
      var badges = segs.filter(bad).map(function (r) { return tag("Entered in error: " + num(r.rate, null) + " " + unit(r.rate_unit), "bad"); }).join("");
      lines.push("<li><b>" + esc(drugName(k)) + "</b> " + esc(val) + '<span class="sub">' + esc(sub) + "</span>" + badges + (c ? oTags(c) : "") + "</li>");
    });
    s += "<h3>Other infusions</h3>" + (lines.length ? '<ul class="list">' + lines.join("") + "</ul>" : '<p class="empty">None so far.</p>');
    // intermittent doses in the last 24 h
    var doses = meds.filter(function (r) { return isNull(r.rate) && !isNull(r.start_time) && r.start_time > t - 24 * HOUR; });
    var byDrug = {};
    doses.forEach(function (r) { (byDrug[r.drug_key] = byDrug[r.drug_key] || []).push(r); });
    var dl = Object.keys(byDrug).sort(function (a, b) { return drugName(a).localeCompare(drugName(b)); }).map(function (k) {
      var rs = byDrug[k].sort(function (a, b) { return a.start_time - b.start_time; });
      return "<li><b>" + esc(drugName(k)) + '</b><span class="sub">' + rs.map(function (r) {
        var dose = isNull(r.dose) ? "" : num(r.dose, null) + " " + unit(r.dose_unit) + " ";
        return (bad(r) ? "<s>" : "") + esc(dose + "at " + when(r.start_time)) + (bad(r) ? "</s>" : "") + lateTag(r);
      }).join("; ") + "</span>" + rs.map(oTags).join("") + "</li>";
    });
    s += "<h3>Doses in the last 24 hours</h3>" + (dl.length ? '<ul class="list">' + dl.join("") + "</ul>" : '<p class="empty">None.</p>');
    setHtml(body("drugs"), s);
  }

  function renderLabs() {
    var cats = [["chemistry", "Chemistry"], ["haematology", "Haematology"], ["coagulation", "Coagulation"], ["poc", "Point of care"], ["other", "Other"]];
    var known = { chemistry: 1, haematology: 1, coagulation: 1, poc: 1, gas: 1 };
    function catOf(k) {
      var it = D.items[k];
      return it && known[it.category] ? it.category : "other";  // items added later, or not in the dictionary
    }
    var present = Object.keys(LR);
    var order = Object.keys(D.items).filter(function (k) { return present.indexOf(k) >= 0; })
      .concat(present.filter(function (k) { return !D.items[k]; }).sort());
    var s = "", any = false;
    cats.forEach(function (c) {
      var keys = order.filter(function (k) { return catOf(k) === c[0] && lr(k).length; });
      if (!keys.length) return;
      any = true;
      s += "<h3>" + c[1] + "</h3>";
      keys.forEach(function (k) {
        var rows = lr(k), it = item(k), shown = null;
        for (var q = rows.length - 1; q >= 0 && !shown; q--) if (!bad(rows[q])) shown = rows[q];
        shown = shown || rows[rows.length - 1];
        var flag = shown && !isNull(shown.abnormal_flag) && shown.abnormal_flag !== "" ? shown.abnormal_flag : "";
        var v = shown ? valueOf(shown) : "";
        var prev = "";
        if (shown && isNull(shown.value_num) && (isNull(shown.value_text) || shown.value_text === "")) {
          v = "not reported";
          var lv = latest(rows);
          if (lv) prev = '<span class="sub">Last reported value ' + esc(valueOf(lv)) + " " + esc(unit(it.unit)) + ", drawn " + esc(when(lv.event_time)) + "</span>";
        }
        var meta = shown ? "drawn " + esc(when(shown.event_time)) + ", resulted " + esc(when(shown.available_time)) : "";
        var tags = shown ? statusTags(shown, "lab_results") + oTags(shown) : "";
        var others = rows.filter(function (x) { return bad(x); }).length;
        if (others && state.invalid) tags += tag(others + " entered in error", "bad");
        tags += prev;
        s += '<div class="lab"><span class="nm">' + esc(it.name) + "</span>" + spark(rows, 76, 24, shown ? shown.ref_low : null, shown ? shown.ref_high : null) +
          '<span class="val' + (flag ? " flag-" + esc(flag) : "") + '">' + esc(v) + (flag ? " " + esc(flag) : "") + '<span class="u">' + esc(isNull(shown && shown.value_num) ? "" : unit(it.unit)) + "</span></span>" +
          '<span class="meta">' + meta + " " + tags + (shown ? commentText(shown) : "") + "</span></div>";
      });
    });
    setHtml(body("labs"), any ? '<p class="lede">Latest value of each test, with every result so far in the small chart. The band is the reference range.</p>' + s : '<p class="empty">No laboratory results yet.</p>');
  }

  function gasesAt() {
    var bySpec = {};
    Object.keys(LR).forEach(function (k) {
      if (item(k).category !== "gas") return;
      LR[k].forEach(function (r) {
        if (bad(r)) return;
        var g = bySpec[r.specimen_id] || (bySpec[r.specimen_id] = { id: r.specimen_id, t: r.event_time, avail: r.available_time, v: {} });
        g.t = Math.min(g.t, r.event_time);
        g.avail = Math.max(g.avail, r.available_time);
        g.v[k] = r;
      });
    });
    return Object.keys(bySpec).map(function (k) { return bySpec[k]; }).sort(function (a, b) { return a.t - b.t || (a.id < b.id ? -1 : 1); });
  }
  function renderGases(W) {
    var gases = gasesAt();
    if (!gases.length) { setHtml(body("gases"), '<p class="empty">No blood gases yet.</p>'); return; }
    var g = gases[gases.length - 1], s = "";
    var type = g.v.gas_sample_type ? pretty(g.v.gas_sample_type.value_text) : "Sample type not recorded";
    var fio = latest(ce("fio2").filter(function (r) { return r.event_time <= g.t && r.event_time >= g.t - HOUR; }));
    s += '<p class="gas-head"><b>' + esc(type) + "</b> gas drawn " + esc(when(g.t)) + ", resulted " + esc(when(g.avail)) +
      (fio ? ". FiO2 " + num(fio.value_num, 2) + " charted at " + esc(clock(fio.event_time)) : ". No FiO2 charted in the hour before") + ".</p>";
    var keys = ["gas_ph", "gas_pao2", "gas_paco2", "gas_hco3", "gas_be", "gas_lactate", "gas_sao2", "gas_k", "gas_na", "gas_glucose", "gas_hb"];
    s += '<div class="kvs four">' + keys.filter(function (k) { return g.v[k]; }).map(function (k) {
      var r = g.v[k], fl = !isNull(r.abnormal_flag) && r.abnormal_flag !== "" ? r.abnormal_flag : "";
      var label = item(k).name.replace(" (gas)", "");
      return '<div class="kv"><span class="k">' + esc(label) + '</span><span class="v' + (fl ? " flag-" + esc(fl) : "") + '">' + esc(valueOf(r)) + (fl ? " " + esc(fl) : "") +
        '<span class="u">' + esc(unit(item(k).unit)) + "</span></span>" + statusTags(r, "lab_results") + oTags(r) + "</div>";
    }).join("") + "</div>";
    var lac = lr("gas_lactate");
    if (lac.length) {
      var dom = domain(), lp = pts(lac);
      s += "<h3>Lactate, mmol/L</h3>" + timeChart({ w: W, h: 84, dom: dom, t: now(), yr: autoRange(vals(lp, dom), { minSpan: 2, floor: 0, incl: [2] }), series: [{ pts: lp, kind: "line", maxGap: 24 * HOUR }], refs: [2], label: "Lactate over time", cls: "c-map", keys: ["gas_lactate"] });
    }
    var recent = gases.slice(-8).reverse();
    s += "<h3>Recent gases</h3>" + '<table class="grid"><thead><tr><th>Drawn</th><th>pH</th><th>PaO2</th><th>PaCO2</th><th>HCO3</th><th>Lactate</th></tr></thead><tbody>' +
      recent.map(function (x) {
        var c = function (k) {
          var r = x.v[k];
          if (!r) return "<td></td>";
          var fl = !isNull(r.abnormal_flag) && r.abnormal_flag !== "" ? r.abnormal_flag : "";
          return '<td class="' + (fl ? "flag-" + esc(fl) : "") + '">' + esc(valueOf(r)) + (ORA() && OV.isMess && OV.isMess(r.row_id) ? oTags(r) : "") + "</td>";
        };
        var tp = x.v.gas_sample_type && !isNull(x.v.gas_sample_type.value_text) ? String(x.v.gas_sample_type.value_text).toLowerCase() : "type not recorded";
        return "<tr><td>" + esc(clock(x.t)) + "<small>" + esc(dayLabel(x.t) + ", " + tp) + "</small></td>" + c("gas_ph") + c("gas_pao2") + c("gas_paco2") + c("gas_hco3") + c("gas_lactate") + "</tr>";
      }).join("") + "</tbody></table>" + '<p class="lede">PaO2 and PaCO2 in kPa; bicarbonate and lactate in mmol/L.</p>';
    setHtml(body("gases"), s);
  }

  function renderFluids(W) {
    var t = now(), dom = domain();
    var rows = tab("fluid_io").filter(function (r) { return !bad(r) && !isNull(r.volume_ml) && r.event_time <= t; }).sort(A.byEventTime);
    if (!rows.length) { setHtml(body("fluids"), '<p class="empty">No fluid entries yet.</p>'); return; }
    function sums(from) {
      var o = { in: 0, out: 0, cat: {} };
      rows.forEach(function (r) {
        if (r.event_time <= from) return;
        o[r.direction === "in" ? "in" : "out"] += r.volume_ml;
        var key = r.direction + ":" + r.category;
        o.cat[key] = (o.cat[key] || 0) + r.volume_ml;
      });
      return o;
    }
    var day = sums(t - 24 * HOUR), stay = sums(-Infinity);
    var sign = function (v) { return (v > 0 ? "+" : "") + num(Math.round(v), 0); };
    var s = '<table class="fb"><thead><tr><th>Window</th><th>In, mL</th><th>Out, mL</th><th>Net, mL</th></tr></thead><tbody>' +
      "<tr><td>Last 24 h</td><td>" + num(Math.round(day.in), 0) + "</td><td>" + num(Math.round(day.out), 0) + '</td><td class="net">' + sign(day.in - day.out) + "</td></tr>" +
      "<tr><td>Since admission</td><td>" + num(Math.round(stay.in), 0) + "</td><td>" + num(Math.round(stay.out), 0) + '</td><td class="net">' + sign(stay.in - stay.out) + "</td></tr></tbody></table>";
    var cats = Object.keys(day.cat).sort();
    if (cats.length) {
      s += '<p class="lede">Last 24 h by type: ' + cats.map(function (k) {
        var p = k.split(":");
        return esc(pretty(p[1]) + (p[0] === "in" ? " in " : " out ") + num(Math.round(day.cat[k]), 0) + " mL");
      }).join(", ") + ". Entries count when their period ends inside the window.</p>";
    }
    var cum = 0, cp = [[P.admit, 0]];
    rows.forEach(function (r) { cum += r.direction === "in" ? r.volume_ml : -r.volume_ml; cp.push([r.event_time, cum]); });
    var yr = autoRange(vals(cp, dom), { minSpan: 1000, incl: [0] });
    var f = frame(W, 96, dom, yr);
    var c = svgOpen(f, "Cumulative fluid balance", "c-fin") + svgFuture(f, t) + svgGrid(f, 3);
    var y0 = r1(f.Y(0));
    c += '<line class="zero" x1="' + f.m.l + '" x2="' + r1(f.m.l + f.pw) + '" y1="' + y0 + '" y2="' + y0 + '"/>';
    var cpd = cp.filter(function (p) { return p[0] >= dom[0] && p[0] <= dom[1]; });
    var prior = cp.filter(function (p) { return p[0] < dom[0]; });
    if (prior.length) cpd.unshift([dom[0], prior[prior.length - 1][1]]);
    if (cpd.length) c += '<path class="step" d="' + stepPath(f, cpd, Math.min(t, dom[1])) + '"/>';
    c += svgNow(f, t) + svgX(f) + "</svg>";
    s += "<h3>Cumulative balance since admission, mL</h3>" + c;
    var uo = rows.filter(function (r) { return r.direction === "out" && r.category === "urine"; });
    if (uo.length) {
      var uv = uo.filter(function (r) { return r.event_time >= dom[0]; }).map(function (r) { return r.volume_ml; });
      var uf = frame(W, 84, dom, [0, Math.max(100, Math.max.apply(null, uv.concat([0])) * 1.1)]);
      var u = svgOpen(uf, "Hourly urine output", "c-fout") + svgFuture(uf, t) + svgGrid(uf, 3);
      uo.forEach(function (r) {
        var a = isNull(r.period_start) ? r.event_time - HOUR : r.period_start;
        if (r.event_time < dom[0] || a > dom[1]) return;
        var x0 = uf.X(Math.max(a, dom[0])), x1 = uf.X(Math.min(r.event_time, dom[1]));
        var y = uf.Y(Math.min(r.volume_ml, uf.yr[1]));
        u += '<rect class="bar" x="' + r1(x0 + 0.4) + '" y="' + r1(y) + '" width="' + Math.max(0.6, r1(x1 - x0 - 0.8)) + '" height="' + r1(uf.Y(0) - y) + '"/>';
      });
      if (ORA() && OV.chartExtras) u += OV.chartExtras(uf, { keys: ["urine"], t: t, fluidRows: uo });
      u += svgNow(uf, t) + svgX(uf) + "</svg>";
      var lastU = uo[uo.length - 1];
      s += "<h3>Urine output, mL per period</h3>" + u + '<p class="lede">Latest: ' + num(lastU.volume_ml, 0) + " mL for the period ending " + esc(when(lastU.event_time)) + lateTag(lastU) + statusTags(lastU, "fluid_io") + oTags(lastU) + ".</p>";
    }
    setHtml(body("fluids"), s);
  }

  function renderMicro() {
    var t = now(), specs = {}, order = [];
    function get(id) {
      if (!specs[id]) { specs[id] = { id: id, order: null, rows: [] }; order.push(id); }
      return specs[id];
    }
    tab("orders").forEach(function (o) { if (o.order_type === "micro") get(isNull(o.specimen_id) ? o.row_id : o.specimen_id).order = o; });
    tab("micro_results").forEach(function (r) { get(isNull(r.specimen_id) ? r.row_id : r.specimen_id).rows.push(r); });
    if (!order.length) { setHtml(body("micro"), '<p class="empty">No microbiology samples yet.</p>'); return; }
    var pend = new Set(A.pending(V).map(function (o) { return o.row_id; }));
    var list = order.map(function (id) { return specs[id]; }).sort(function (a, b) {
      var ta = a.order ? a.order.event_time : a.rows[0].event_time, tb = b.order ? b.order.event_time : b.rows[0].event_time;
      return tb - ta;
    });
    var s = list.map(function (sp) {
      var o = sp.order, rows = sp.rows.slice().sort(function (a, b) { return a.available_time - b.available_time; });
      var type = rows.length && !isNull(rows[0].specimen_type) ? rows[0].specimen_type : o ? o.order_key : "specimen";
      var collected = o && !isNull(o.collect_time) ? o.collect_time : rows.length ? rows[0].event_time : null;
      var head = "<b>" + esc(D.specimens[type] || pretty(type)) + "</b> " + (collected !== null ? "collected " + esc(when(collected)) : "ordered " + esc(when(o.event_time)) + ", not yet collected");
      var done = {};
      rows.forEach(function (r) { if (!bad(r)) done[r.stage] = r; });
      var isPending = o && pend.has(o.row_id);
      // reported stages are filled; while the order is pending the others are awaited (dashed),
      // without guessing which of them will come
      var chips = STAGES.map(function (st) {
        var cls = done[st[0]] ? "done" : isPending ? "awaited" : "";
        return '<li class="' + cls + '">' + st[1] + "</li>";
      }).join("");
      var lines = rows.map(function (r) {
        var bits = [];
        if (!isNull(r.organism_key)) bits.push(D.organisms[r.organism_key] || pretty(r.organism_key));
        if (!isNull(r.value_text) && r.value_text !== "") bits.push(r.value_text);
        if (!isNull(r.susceptibilities) && r.susceptibilities !== "") {
          bits.push(r.susceptibilities.split(";").filter(Boolean).map(function (x) {
            var p = x.split(":");
            return drugName(p[0]) + " " + (SIR[p[1]] || p[1] || "");
          }).join(", "));
        }
        var stage = (STAGES.filter(function (st) { return st[0] === r.stage; })[0] || [r.stage, pretty(r.stage)])[1];
        return "<li>" + (bad(r) ? "<s>" : "") + "<b>" + esc(stage) + ":</b> " + esc(bits.join(". ") || "reported") + (bad(r) ? "</s>" : "") +
          '<span class="sub">reported ' + esc(when(r.available_time)) + (r.status === "preliminary" ? ", preliminary" : "") + "</span>" + statusTags(r, "micro_results").replace(tag("Preliminary", "info"), "") + oTags(r) + "</li>";
      }).join("");
      var foot = isPending ? '<p class="lede">Pending: further reports awaited, ordered ' + esc(when(o.event_time)) + ".</p>" : o && !isNull(o.cancelled_time) ? '<p class="lede">Cancelled ' + esc(when(o.cancelled_time)) + ".</p>" : "";
      return '<div class="spec"><p class="spec-head">' + head + '</p><ol class="stages" aria-label="Report stages">' + chips + "</ol>" + (lines ? '<ul class="list">' + lines + "</ul>" : '<p class="empty">No report yet.</p>') + foot + "</div>";
    }).join("");
    setHtml(body("micro"), s);
  }

  // The name of an imaging key comes from the dictionary of the page. A key that it does not hold is a
  // chest film only when it starts with cxr: before, every key with "chest" in it read "Chest X-ray",
  // also a CT of the chest.
  function imagingName(key) {
    if (D.imaging && Object.prototype.hasOwnProperty.call(D.imaging, key)) return D.imaging[key];
    return /^cxr/i.test(String(key)) ? "Chest X-ray" : pretty(key);
  }
  function orderName(o) {
    if (o.order_type === "micro") return D.specimens[o.order_key] || pretty(o.order_key);
    if (D.items[o.order_key]) return D.items[o.order_key].name;
    if (o.order_type === "imaging") return imagingName(o.order_key);
    return pretty(o.order_key);
  }
  var ORDER_TYPE = { lab: "Laboratory", gas: "Blood gas", micro: "Microbiology", imaging: "Imaging" };
  function renderPending() {
    var t = now();
    var p = A.pending(V).slice().sort(function (a, b) { return a.event_time - b.event_time || (a.row_id < b.row_id ? -1 : 1); });
    // one entry per sample: laboratory tests on the same specimen are listed together
    var groups = [], byKey = {};
    p.forEach(function (o) {
      var key = !isNull(o.specimen_id) && o.order_type === "lab" ? "lab|" + o.specimen_id : "row|" + o.row_id;
      if (!byKey[key]) { byKey[key] = []; groups.push(byKey[key]); }
      byKey[key].push(o);
    });
    var s = p.length
      ? '<p class="lede">' + p.length + (p.length === 1 ? " order" : " orders") + " pending.</p>" + '<ul class="list">' + groups.map(function (g) {
        var o = g[0];
        var col = isNull(o.collect_time) ? "not yet collected" : "collected " + when(o.collect_time);
        var waited = hours(o.event_time, t);
        var title = g.length > 1 ? esc(ORDER_TYPE[o.order_type] || pretty(o.order_type)) + " sample, " + g.length + " tests" : esc(orderName(o)) + ' <span class="muted">' + esc(ORDER_TYPE[o.order_type] || pretty(o.order_type)) + "</span>";
        var names = g.length > 1 ? '<span class="sub">' + esc(g.map(orderName).join(", ")) + "</span>" : "";
        return "<li><b>" + title + "</b>" + names + '<span class="sub">ordered ' + esc(when(o.event_time)) + ", " + esc(col) + (waited >= 0.5 ? ", waiting " + esc(dur(waited)) : "") + "</span>" +
          g.map(function (x) { return (bad(x) ? tag(pretty(x.status), "bad") : "") + oTags(x); }).join("") + "</li>";
      }).join("") + "</ul>"
      : '<p class="empty">Nothing pending at this time.</p>';
    if (state.invalid) {
      var canc = V.current.orders.filter(function (o) { return !isNull(o.cancelled_time); });
      if (canc.length) s += "<h3>Cancelled</h3>" + '<ul class="list">' + canc.map(function (o) {
        return "<li><s>" + esc(orderName(o)) + '</s><span class="sub">ordered ' + esc(when(o.event_time)) + ", cancelled " + esc(when(o.cancelled_time)) + "</span></li>";
      }).join("") + "</ul>";
    }
    setHtml(body("pending"), '<p class="lede">Orders placed by this time with no result and no cancellation by this time.</p>' + s);
  }

  function renderNotes() {
    var items = [];
    tab("notes").forEach(function (n) {
      items.push({ id: "n:" + n.row_id, row: n, at: n.available_time, title: (D.note_types[n.note_type] || pretty(n.note_type)) + (n.author_role ? ", " + pretty(n.author_role).toLowerCase() : ""),
        sub: "describes " + when(n.event_time) + ", signed " + when(n.available_time), text: n.text || "" });
    });
    tab("imaging_reports").forEach(function (r) {
      var mod = isNull(r.modality) ? "Imaging" : imagingName(r.modality);
      var fnd = isNull(r.coded_findings) || r.coded_findings === "" ? "" : r.coded_findings.split(";").filter(Boolean).map(pretty).join(", ");
      items.push({ id: "i:" + r.row_id, row: r, at: r.available_time, title: mod + " report", sub: "performed " + when(r.event_time) + ", reported " + when(r.available_time), text: r.text || "", findings: fnd });
    });
    items.sort(function (a, b) { return b.at - a.at || (a.id < b.id ? 1 : -1); });
    if (!items.length) { setHtml(body("notes"), '<p class="empty">No notes or reports yet.</p>'); return; }
    var s = items.map(function (it) {
      var preview = it.text.replace(/\s+/g, " ").slice(0, 90);
      return '<details class="note" data-key="' + esc(it.id) + '"' + (openSet.has(it.id) ? " open" : "") + "><summary><b>" + esc(it.title) + "</b>" + (bad(it.row) ? tag("Entered in error", "bad") : "") + oTags(it.row) +
        '<span class="sub">' + esc(it.sub) + "</span>" + '<span class="sub">' + esc(preview) + (it.text.length > 90 ? "…" : "") + "</span></summary>" +
        '<p class="note-text">' + esc(it.text) + "</p>" + (it.findings ? '<p class="findings">Coded findings: ' + esc(it.findings) + "</p>" : "") + "</details>";
    }).join("");
    setHtml(body("notes"), '<p class="lede">Newest first. Tap a note to read it.</p>' + s);
  }

  function prettyAnswerName(n) {
    var words = String(n).split("_").map(function (w) { return Object.prototype.hasOwnProperty.call(ACRONYM, w.toLowerCase()) ? ACRONYM[w.toLowerCase()] : w; });
    var s = words.join(" ");
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  function fmtVal(v, depth) {
    depth = depth || 0;
    if (isNull(v)) return "not computable";
    if (typeof v === "boolean") return v ? "yes" : "no";
    if (typeof v === "number") return num(v, null);
    if (typeof v === "string") {
      var t = parseIso(v);
      return t === null ? v : full(t);
    }
    if (Array.isArray(v)) return v.length ? v.map(function (x) { return fmtVal(x, depth + 1); }).join(", ") : "none";
    if (typeof v === "object") {
      if (depth > 2) return JSON.stringify(v);
      return Object.keys(v).map(function (k) { return k + ": " + fmtVal(v[k], depth + 1); }).join("; ");
    }
    return String(v);
  }
  /* Answers are stored with shared parts (build.py _Interner): {"$ref": i} stands for parts[i]. */
  var partCache = {};
  function resolveRef(parts, x) {
    if (Array.isArray(x)) return x.map(function (v) { return resolveRef(parts, v); });
    if (x && typeof x === "object") {
      var ks = Object.keys(x);
      if (ks.length === 1 && ks[0] === "$ref") {
        var i = x.$ref;
        if (!Object.prototype.hasOwnProperty.call(partCache, i)) partCache[i] = resolveRef(parts, parts[i]);
        return partCache[i];
      }
      var o = {};
      ks.forEach(function (k) { o[k] = resolveRef(parts, x[k]); });
      return o;
    }
    return x;
  }
  /* Component keys as words, keeping clinical abbreviations: pao2_kpa -> "PaO2 kPa". */
  var KEYWORD = { pao2: "PaO2", paco2: "PaCO2", fio2: "FiO2", spo2: "SpO2", sao2: "SaO2", pf: "P/F", sf: "S/F", kpa: "kPa", mmhg: "mmHg", gcs: "GCS", map: "MAP",
    hr: "HR", sbp: "SBP", rr: "RR", uo: "urine output", ml: "mL", kg: "kg", h: "h", id: "id", ug: "µg", min: "min", d5: "D5", rrt: "RRT", crrt: "CRRT", na: "Na", k: "K",
    cl: "Cl", hco3: "HCO3", sofa2: "SOFA-2", sofa: "SOFA", kdigo: "KDIGO", cv: "CV", cns: "CNS", ne: "NE", sd: "SD", "24h": "24 h", "6h": "6 h", "12h": "12 h", "48h": "48 h" };
  function keyLabel(k) {
    var w = String(k).split("_").map(function (x) { var l = x.toLowerCase(); return Object.prototype.hasOwnProperty.call(KEYWORD, l) ? KEYWORD[l] : x; });
    var s = w.join(" ");
    return /^[a-z]/.test(s) ? s.charAt(0).toUpperCase() + s.slice(1) : s;
  }
  /* Nested key and value lists for answer components; scalars inline, objects as indented lists. */
  function tree(v, depth) {
    if (isNull(v) || typeof v !== "object") return esc(fmtVal(v));
    if (depth > 6) return esc(JSON.stringify(v));
    if (Array.isArray(v)) {
      if (!v.length) return "none";
      if (v.every(function (x) { return isNull(x) || typeof x !== "object"; })) return esc(v.map(function (x) { return fmtVal(x); }).join(", "));
      return '<ol class="tree">' + v.map(function (x) { return "<li>" + tree(x, depth + 1) + "</li>"; }).join("") + "</ol>";
    }
    var ks = Object.keys(v);
    if (!ks.length) return "none";
    return '<dl class="tree">' + ks.map(function (k) {
      var x = v[k], nested = x && typeof x === "object" && !(Array.isArray(x) && x.every(function (y) { return isNull(y) || typeof y !== "object"; }));
      return nested ? '<div class="nest"><dt>' + esc(keyLabel(k)) + "</dt><dd>" + tree(x, depth + 1) + "</dd></div>"
        : "<div><dt>" + esc(keyLabel(k)) + "</dt><dd>" + tree(x, depth + 1) + "</dd></div>";
    }).join("") + "</dl>";
  }
  function renderAnswers() {
    var a = P.answers;
    if (a && a.error === "not computed for this file") {
      document.getElementById("answers").hidden = document.querySelector('a[href="#answers"]').hidden = true;
      return;
    }
    if (!a || !a.available) {
      setHtml(body("answers"), '<p class="empty">Codified answers are not available in this file.' + (a && a.error ? '</p><p class="lede">' + esc(a.error) : "") + "</p>");
      return;
    }
    if (!a.specs.length) { setHtml(body("answers"), '<p class="empty">The answer registry is empty.</p>'); return; }
    var k = state.i;
    while (k > 0 && P.hours[k - 1] >= here()) k--;
    var s = '<p class="lede">Computed by the answers engine from the record as it stood at ' + (k < state.i ? esc(when(P.hours[k])) + ", when the patient had just left" : "this hour") + '. A codified answer is the same under every reasonable rule. A boundary answer lists the alternatives the published rules allow.</p>';
    a.specs.forEach(function (sp) {
      var idx = (a.grid[sp.key] || [])[k];
      var key = "a:" + sp.key;
      if (isNull(idx) || idx < 0) {
        s += '<div class="ans"><div class="ans-head"><span class="ans-name">' + esc(prettyAnswerName(sp.name)) + '</span><span class="badge na">Not available</span></div>' +
          '<p class="ans-val na">not available</p>' + (a.errors[sp.key] ? '<details class="more" data-key="' + esc(key) + '"' + (openSet.has(key) ? " open" : "") + "><summary>Why</summary><p class=\"lede\">" + esc(a.errors[sp.key]) + "</p></details>" : "") + "</div>";
        return;
      }
      var x = resolveRef(a.parts, { $ref: idx });
      var badge = x.codified ? '<span class="badge codified">Codified</span>' : '<span class="badge boundary">Boundary</span>';
      var h = '<div class="ans"><div class="ans-head"><span class="ans-name">' + esc(prettyAnswerName(sp.name)) + "</span>" + badge + "</div>";
      h += '<p class="ans-val' + (isNull(x.value) ? " na" : "") + '">' + esc(fmtVal(x.value)) + "</p>";
      if (!x.codified) {
        h += '<p class="why">' + x.reasons.map(function (r) { return esc(REASON[r] || pretty(r)); }).join(" ") + "</p>";
        h += '<ul class="alts">' + x.alternatives.map(function (alt) {
          return '<li><span class="rule">' + esc(alt.rule) + ":</span> " + esc(fmtVal(alt.value)) + (alt.reason ? ' <span class="muted">(' + esc(pretty(alt.reason).toLowerCase()) + ")</span>" : "") + "</li>";
        }).join("") + "</ul>";
      }
      if (x.note) h += '<p class="lede">' + esc(x.note) + "</p>";
      var comp = x.components && typeof x.components === "object" ? Object.keys(x.components) : [];
      var marg = x.margin && typeof x.margin === "object" ? Object.keys(x.margin) : [];
      if (comp.length || marg.length || sp.answer_type || !isNull(sp.tolerance)) {
        var meta = { "registry key": sp.key };
        if (sp.answer_type) meta["answer type"] = sp.answer_type;
        if (!isNull(sp.tolerance)) meta.tolerance = sp.tolerance;
        if (!isNull(sp.release)) meta.release = sp.release;
        h += '<details class="more" data-key="' + esc(key) + '"' + (openSet.has(key) ? " open" : "") + "><summary>Details</summary>" +
          (comp.length ? "<h4>Components</h4>" + tree(x.components, 0) : "") + (marg.length ? "<h4>Margins</h4>" + tree(x.margin, 0) : "") +
          "<h4>Registry</h4>" + tree(meta, 0) + "</details>";
      }
      s += h + "</div>";
    });
    setHtml(body("answers"), s);
  }

  /* ---------------------------------------------------------------- time bar and loop */
  function renderTime() {
    var t = now(), last = P.hours.length - 1;
    document.getElementById("asof-time").textContent = full(t);
    var h = hours(P.admit, t);
    document.getElementById("asof-rel").textContent = dur(Math.max(0, h)) + " after admission" + (state.i === last ? ", the last note" : "");
    var sl = document.getElementById("slider");
    if (+sl.value !== state.i) sl.value = state.i;
    sl.setAttribute("aria-valuetext", full(t));
    Array.prototype.forEach.call(document.querySelectorAll(".step"), function (b) {
      var d = +b.getAttribute("data-step");
      b.disabled = d < 0 ? state.i <= 0 : state.i >= last;
    });
  }
  function render() {
    raf = 0;
    var t = now(), W = width();
    lastW = W;
    V = A.makeView(S, t);
    CE = A.seriesByItem(V, "chart_events", state.invalid);
    LR = A.seriesByItem(V, "lab_results", state.invalid);
    renderTime();
    var parts = [
      function () { renderHeader(t); }, function () { renderVitals(W); }, function () { renderResp(W); }, function () { renderDrugs(W); },
      renderLabs, function () { renderGases(W); }, function () { renderFluids(W); }, renderMicro, renderPending, renderNotes, renderAnswers
    ];
    var ids = ["stay", "vitals", "resp", "drugs", "labs", "gases", "fluids", "micro", "pending", "notes", "answers"];
    var timing = {};
    parts.forEach(function (fn, k) {
      var t0 = performance.now();
      try { fn(); } catch (e) {
        var el = ids[k] === "stay" ? document.getElementById("stay") : body(ids[k]);
        setHtml(el, '<p class="err">This section could not be drawn: ' + esc(e && e.message ? e.message : e) + "</p>");
        if (globalThis.console) console.error(e);
      }
      timing[ids[k]] = performance.now() - t0;
    });
    api.timing = timing;
    var op = document.getElementById("oracle");
    if (ORA() && OV.panel) {
      op.hidden = false;
      try { op.innerHTML = OV.panel({ t: t, W: W }); } catch (e) { op.innerHTML = '<p class="err">' + esc(e.message) + "</p>"; }
    } else if (op) { op.hidden = true; op.innerHTML = ""; }
    document.documentElement.setAttribute("data-rendered", String(state.i));
  }
  function schedule() { if (!raf) raf = requestAnimationFrame(render); }
  function go(i) {
    var n = Math.max(0, Math.min(P.hours.length - 1, i));
    if (n === state.i) return;
    state.i = n;
    schedule();
  }

  function startIndex() {
    var m = /(?:^#|&)t=([^&]+)/.exec(location.hash || "");
    if (m) {
      var t = parseIso(decodeURIComponent(m[1]));
      if (t !== null) {
        var k = 0;
        for (var i = 0; i < P.hours.length; i++) if (P.hours[i] <= t) k = i;
        return k;
      }
    }
    return P.hours.length - 1;
  }

  function init() {
    P = JSON.parse(document.getElementById("synthicu-data").textContent);
    S = A.decode(P);
    D = P.dict;
    HOUR = 36e5 / P.unit_ms;
    state.i = startIndex();
    var sl = document.getElementById("slider");
    sl.max = String(P.hours.length - 1);
    sl.value = String(state.i);
    sl.addEventListener("input", function () { go(+sl.value); });
    Array.prototype.forEach.call(document.querySelectorAll(".step"), function (b) {
      b.addEventListener("click", function () { go(state.i + +b.getAttribute("data-step")); });
    });
    document.getElementById("opt-invalid").addEventListener("change", function (e) { state.invalid = e.target.checked; schedule(); });
    Array.prototype.forEach.call(document.querySelectorAll('input[name="window"]'), function (r) {
      r.addEventListener("change", function () { if (r.checked) { state.win = r.value; schedule(); } });
    });
    document.addEventListener("toggle", function (e) {
      var k = e.target && e.target.getAttribute && e.target.getAttribute("data-key");
      if (!k) return;
      if (e.target.open) openSet.add(k); else openSet.delete(k);
    }, true);
    var rt = 0;
    window.addEventListener("resize", function () {
      clearTimeout(rt);
      rt = setTimeout(function () { if (width() !== lastW) schedule(); }, 120);
    });
    if (OV && OV.init) OV.init(api);
    render();
  }

  var api = {
    registerOverlay: function (h) { OV = h; },
    setOracle: function (on) { state.oracle = !!on; schedule(); },
    go: go,
    state: state,
    get payload() { return P; },
    get view() { return V; },
    util: {
      esc: esc, frame: frame, svgOpen: svgOpen, svgGrid: svgGrid, svgX: svgX, svgNow: svgNow, svgFuture: svgFuture, linePath: linePath,
      r1: r1, num: num, when: when, full: full, clock: clock, pretty: pretty, tag: tag, hours: hours, dur: dur,
      domain: domain, now: now, HOUR: function () { return HOUR; }, item: item
    }
  };
  globalThis.SynthApp = api;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else setTimeout(init, 0);
})();
