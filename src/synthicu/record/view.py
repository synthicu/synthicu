"""The record as it stood at time T.

Rules:
- a row is visible at T if available_time <= T;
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


def _at(df: pd.DataFrame, table: str, as_of: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    vis = df[df["available_time"] <= as_of].copy()
    superseding = set(vis["supersedes_row_id"].dropna().tolist())
    vis["superseded"] = vis["row_id"].isin(superseding)
    if table == "orders":
        # A cancellation that has not happened by T must not show through the status.
        future_cancel = (vis["cancelled_time"] > as_of) & (vis["status"] == "cancelled")
        vis.loc[future_cancel, "status"] = "final"
    if table == "medication_administrations":
        # On a running infusion the total dose would reveal the masked end time. So would the dose of
        # a bag's additive, which is cut to the share that ran when the bag stops early; its end time is masked
        # with the other future columns.
        running = (vis["end_time"] > as_of) & (vis["rate"].notna() | (vis["route"] == "iv_additive"))
        vis.loc[running, "dose"] = float("nan")
    if table == "prescriptions":
        vis.loc[vis["stop_time"] > as_of, "stop_reason"] = pd.NA
    for col in schema.FUTURE_MASK.get(table, []):
        vis.loc[vis[col] > as_of, col] = pd.NaT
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
