"""The record as it stood at time T.

Rules:
- check filing and actual event clocks before resolving visible replacements;
- a visible row is superseded at T if another visible row names it in supersedes_row_id;
  `current` holds only rows not superseded at T, `visible` holds every visible version;
- datetime columns listed in schema.FUTURE_MASK are set to NaT where they fall after T
  (so a visible order does not reveal its future result time, and a running infusion
  does not reveal when it will stop);
- rows with status entered_in_error or cancelled are kept in `current` but dropped by
  `table()` unless include_invalid=True.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from synthicu import schema
from synthicu.record.store import StayRecord


@dataclass
class StayView:
    stay_id: str
    as_of: pd.Timestamp
    current: dict[str, pd.DataFrame]
    visible: dict[str, pd.DataFrame]

    def prewarm(self) -> None:
        """Build every current and history table before an episode exposes this view."""
        for name in schema.VISIBLE_TABLES:
            self.current[name]
            self.visible[name]

    def table(self, name: str, include_invalid: bool = False) -> pd.DataFrame:
        df = self.current[name]
        if include_invalid:
            return df
        return df[~df["status"].isin(schema.INVALID_STATUSES)].reset_index(drop=True)

    def series(self, item_key: str, include_invalid: bool = False) -> pd.DataFrame:
        """Rows for one item from chart_events or lab_results, ordered by event_time."""
        from synthicu.items import item

        df = self.table(item(item_key).table, include_invalid=include_invalid)
        out = df[df["item_key"] == item_key]
        return out.sort_values(["event_time", "available_time", "row_id"]).reset_index(drop=True)

    def pending(self) -> pd.DataFrame:
        """Valid current orders placed by T with no result and no cancellation by T. An order whose current version is
        marked entered in error is not pending, with no exception:
        the orders are read through `table()`, as every other reader of the record reads them. Supersession, the
        masking of future times and of a future cancellation's status come first (`_at`), so a voided replacement does
        not bring back the order it supersedes. Before, `current` was read with its invalid rows."""
        orders = self.table("orders")
        mask = orders["result_time"].isna() & orders["cancelled_time"].isna()
        return orders[mask].reset_index(drop=True)

    @property
    def admit_time(self) -> pd.Timestamp:
        adm = self.current["admissions"]
        return pd.Timestamp(adm["admit_time"].iloc[0]) if not adm.empty else pd.NaT


def project(df: pd.DataFrame, table: str | None, as_of: pd.Timestamp) -> pd.DataFrame:
    """Apply the schema's as-of rules to history before resolving replacement links."""
    return project_rows(df, table, as_of.to_datetime64())


def _clock(column: pd.Series):
    """A time column to compare with T. A hand-made chart can hold an empty one as None, which has no date type."""
    return (column if column.dtype.kind == "M" else pd.to_datetime(column)).to_numpy()


def project_rows(df: pd.DataFrame, table: str | None, t) -> pd.DataFrame:
    """Project at a scalar UTC clock, or one datetime64 per input row for a batch of cuts."""
    keep = df["available_time"].to_numpy() <= t
    starts = schema.ACTUAL_STARTS.get(table, ()) if table else ("start_time",)
    for field in ("event_time", *starts):
        if field in df:
            keep &= ~(_clock(df[field]) > t)
    vis = df[keep].copy()
    if t.ndim:
        t = t[keep]
    clocks = schema.FUTURE_MASK.get(table, ()) if table else (
        c for c in vis.select_dtypes(include=["datetime", "datetimetz"]) if c not in ("event_time", "available_time")
    )
    for clock in clocks:
        times = _clock(vis[clock])
        late = times > t
        rule = schema.DEPENDENCIES.get(table, {}).get(clock)
        if rule:
            hidden = ~(times <= t) if rule.get("require_time") else late
            if hidden.any():
                field = rule["field"]
                if "match" in rule:
                    hidden = hidden & (vis[field] == rule["match"])
                vis.loc[hidden, field] = rule.get("replacement", pd.NA)
        if late.any():
            vis.loc[late, clock] = pd.NaT
    return vis


def _at(df: pd.DataFrame, table: str, as_of: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    vis = project(df, table, as_of)
    superseding = set(vis["supersedes_row_id"].dropna().tolist())
    vis["superseded"] = vis["row_id"].isin(superseding)
    cur = vis[~vis["superseded"]].drop(columns="superseded")
    return cur.reset_index(drop=True), vis.reset_index(drop=True)


class _Lazy(dict):
    """The tables of a view, each built by `_at` the first time it is read and then kept.

    A note or a tool reads a few of the 18 tables, and building all of them for every view was most of
    the generation time. The rows are exactly those that `_at` gives; only when they
    are built changes. Iteration, keys, items, values, len, `in` and get behave as on a dict."""

    def __init__(self, stay, t, pairs, which):
        super().__init__()
        self._stay, self._t, self._pairs, self._which = stay, t, pairs, which

    def _load(self, name):
        if name not in self._pairs:
            self._pairs[name] = _at(self._stay.tables[name], name, self._t)
        return self._pairs[name][self._which]

    def __getitem__(self, name):
        if not dict.__contains__(self, name):
            dict.__setitem__(self, name, self._load(name))
        return dict.__getitem__(self, name)

    def _fill(self):
        for name in schema.VISIBLE_TABLES:
            self[name]

    def __iter__(self):
        self._fill(); return dict.__iter__(self)

    def keys(self):
        self._fill(); return dict.keys(self)

    def items(self):
        self._fill(); return dict.items(self)

    def values(self):
        self._fill(); return dict.values(self)

    def __len__(self):
        return len(schema.VISIBLE_TABLES)

    def __contains__(self, name):
        return name in schema.VISIBLE_TABLES

    def get(self, name, default=None):
        return self[name] if name in schema.VISIBLE_TABLES else default


def make_view(stay: StayRecord, as_of: object) -> StayView:
    t = pd.Timestamp(as_of)
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    pairs: dict = {}
    current, visible = _Lazy(stay, t, pairs, 0), _Lazy(stay, t, pairs, 1)
    return StayView(stay_id=stay.stay_id, as_of=t, current=current, visible=visible)
