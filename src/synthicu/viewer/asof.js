/* synthicu viewer: the record as it stood at time T. Synthetic data. Clinically unreviewed.

   A line-for-line port of synthicu.record.view (make_view, StayView.table, StayView.pending,
   StayView.series).

   - a row is visible at T if available_time <= T (a missing available_time is never visible);
   - a visible row is superseded at T if another visible row names it in supersedes_row_id;
     `current` holds only rows not superseded at T, `visible` holds every visible version;
   - columns in futureMask are set to null where they fall after T;
   - rows whose status is in `invalid` stay in `current` but table() drops them unless
     includeInvalid is true.

   Times are numbers on one axis (payload.unit_ms milliseconds per unit, 0 = payload.base_ms). */
(function (root) {
  "use strict";

  function isNull(x) {
    return x === null || x === undefined;
  }

  /* A column is an array with one value per row, or {k: value} when every row holds the same value. */
  function decodeTable(enc) {
    var names = Object.keys(enc.cols);
    var rows = new Array(enc.n);
    for (var i = 0; i < enc.n; i++) {
      var r = {};
      for (var j = 0; j < names.length; j++) {
        var col = enc.cols[names[j]];
        r[names[j]] = Array.isArray(col) ? col[i] : col.k;
      }
      rows[i] = r;
    }
    return rows;
  }

  function decode(payload) {
    var tables = {};
    for (var i = 0; i < payload.table_order.length; i++) {
      var name = payload.table_order[i];
      tables[name] = decodeTable(payload.tables[name]);
    }
    return {
      tables: tables,
      order: payload.table_order.slice(),
      futureMask: payload.future_mask || {},
      invalid: (payload.invalid_statuses || []).slice(),
      baseMs: payload.base_ms,
      unitMs: payload.unit_ms
    };
  }

  function at(rows, maskCols, T, name) {
    var vis = [];
    var i, r;
    for (i = 0; i < rows.length; i++) {
      r = rows[i];
      if (!isNull(r.available_time) && r.available_time <= T) vis.push(r);
    }
    var superseding = new Set();
    for (i = 0; i < vis.length; i++) {
      if (!isNull(vis[i].supersedes_row_id)) superseding.add(vis[i].supersedes_row_id);
    }
    var visible = new Array(vis.length);
    var current = [];
    var superseded = new Set();
    for (i = 0; i < vis.length; i++) {
      r = vis[i];
      // Same rules as record/view.py: a future cancellation must not show through the order
      // status, and a running infusion's total dose, or a running bag additive's dose, must not reveal its masked end time.
      if (name === "orders" && r.status === "cancelled" && !isNull(r.cancelled_time) && r.cancelled_time > T) {
        r = Object.assign({}, r, { status: "final" });
      }
      if (name === "medication_administrations" && !isNull(r.end_time) && r.end_time > T && (!isNull(r.rate) || r.route === "iv_additive")) {
        r = Object.assign({}, r, { dose: null });
      }
      if (name === "prescriptions" && !isNull(r.stop_time) && r.stop_time > T) {
        r = Object.assign({}, r, { stop_reason: null });
      }
      if (maskCols.length) {
        var copy = null;
        for (var c = 0; c < maskCols.length; c++) {
          var v = r[maskCols[c]];
          if (!isNull(v) && v > T) {
            if (copy === null) copy = Object.assign({}, r);
            copy[maskCols[c]] = null;
          }
        }
        if (copy !== null) r = copy;
      }
      visible[i] = r;
      if (!isNull(r.row_id) && superseding.has(r.row_id)) superseded.add(r.row_id);
      else current.push(r);
    }
    return { current: current, visible: visible, superseded: superseded };
  }

  function makeView(store, T) {
    var current = {};
    var visible = {};
    var superseded = {};
    for (var i = 0; i < store.order.length; i++) {
      var name = store.order[i];
      var res = at(store.tables[name], store.futureMask[name] || [], T, name);
      current[name] = res.current;
      visible[name] = res.visible;
      superseded[name] = res.superseded;
    }
    return { T: T, current: current, visible: visible, superseded: superseded, invalid: store.invalid };
  }

  function isInvalid(view, row) {
    return view.invalid.indexOf(row.status) >= 0;
  }

  function table(view, name, includeInvalid) {
    var rows = view.current[name];
    if (includeInvalid) return rows;
    return rows.filter(function (r) {
      return !isInvalid(view, r);
    });
  }

  function pending(view) {
    // valid current orders only, as StayView.pending reads them through table()
    return table(view, "orders").filter(function (r) {
      return isNull(r.result_time) && isNull(r.cancelled_time);
    });
  }

  function cmpNullLast(a, b) {
    var an = isNull(a);
    var bn = isNull(b);
    if (an || bn) return an === bn ? 0 : an ? 1 : -1;
    return a < b ? -1 : a > b ? 1 : 0;
  }

  function byEventTime(a, b) {
    return (
      cmpNullLast(a.event_time, b.event_time) ||
      cmpNullLast(a.available_time, b.available_time) ||
      cmpNullLast(a.row_id, b.row_id)
    );
  }

  function series(view, tableName, itemKey, includeInvalid) {
    return table(view, tableName, includeInvalid)
      .filter(function (r) {
        return r.item_key === itemKey;
      })
      .sort(byEventTime);
  }

  /* series() for every item_key of a table at once: {item_key: rows ordered by event_time}. */
  function seriesByItem(view, tableName, includeInvalid) {
    var out = {};
    var rows = table(view, tableName, includeInvalid);
    for (var i = 0; i < rows.length; i++) {
      var k = rows[i].item_key;
      if (isNull(k)) continue;
      if (!Object.prototype.hasOwnProperty.call(out, k)) out[k] = [];
      out[k].push(rows[i]);
    }
    for (var key in out) {
      if (Object.prototype.hasOwnProperty.call(out, key)) out[key].sort(byEventTime);
    }
    return out;
  }

  var api = {
    decode: decode,
    makeView: makeView,
    table: table,
    pending: pending,
    series: series,
    seriesByItem: seriesByItem,
    byEventTime: byEventTime,
    isInvalid: isInvalid
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.SynthAsof = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
