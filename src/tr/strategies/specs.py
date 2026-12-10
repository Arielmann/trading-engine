"""The three phase 1 strategies (spec B4, FORMULAS 3).

Parameters are fixed documented defaults. Changing any of them, or the code, creates a new
strategy version (a new trial). Strategies keep small private memory between sessions (for
example the re-entry lock), so a strategy object is used for one run only.
"""
from __future__ import annotations

import datetime as dt
import inspect
from typing import Dict, List, Optional

from .. import formulas as f
from ..data.calendar import Calendar
from ..harness.ledger import Order, SleeveState
from ..harness.trial_log import strategy_version_hash
from ..harness.view import View
from .regime import Regime

CASH_PROXY = "SHV"
SLEEVE_WEIGHTS = {"S1": 0.40, "S2": 0.40, "S3": 0.20}  # [DEFAULT]


def _risky_held(state: SleeveState) -> List[str]:
    return sorted(t for t in state.positions if t != CASH_PROXY)


class TrendFollower:
    """S1: hold each ETF while its close is above its 200-day average."""

    FAMILY = "S1"
    UNIVERSE = ("SPY", "QQQ", "IWM", "EFA")
    PARAMS = {"sma": 200, "slot": 0.25, "stop": 0.10}

    def __init__(self, cal: Optional[Calendar] = None):
        self._locked: Dict[str, bool] = {}
        self._seen_stop: Dict[str, dt.date] = {}

    def snapshot(self) -> Dict:
        return {"locked": dict(self._locked), "seen_stop": {t: d.isoformat() for t, d in self._seen_stop.items()}}

    def restore(self, snap: Dict) -> None:
        self._locked = dict(snap["locked"])
        self._seen_stop = {t: dt.date.fromisoformat(d) for t, d in snap["seen_stop"].items()}

    def decide(self, view: View, state: SleeveState) -> List[Order]:
        p = self.PARAMS
        orders = []
        for t in self.UNIVERSE:
            if not view.has_today(t):
                continue
            sma = view.sma_last(t, p["sma"])
            if sma is None:
                continue
            above = view.tr_last(t) > sma
            stop_day = state.last_stop_out.get(t)
            if stop_day is not None and self._seen_stop.get(t) != stop_day:
                self._seen_stop[t] = stop_day
                self._locked[t] = True
            if self._locked.get(t) and not above:
                self._locked[t] = False  # a close at or below the average: the next cross is fresh
            held = t in state.positions
            if held and not above:
                orders.append(Order("sell", t, reason="signal"))
            elif not held and above and not self._locked.get(t):
                orders.append(Order("buy", t, p["slot"], stop_pct=p["stop"]))
        return orders


def is_month_end(cal: Calendar, d: dt.date) -> bool:
    return cal.next_session(d).month != d.month


class MonthlyWinners:
    """S2: at each month end, hold the top 3 by 12-month return (skipping the last month),
    each only if above its 200-day average; empty slots stay in the cash proxy."""

    FAMILY = "S2"
    UNIVERSE = ("EFA", "GLD", "IWM", "QQQ", "SPY", "TLT")
    PARAMS = {"lookback": 252, "skip": 21, "top": 3, "sma": 200, "slot": 1 / 3, "stop": 0.10}

    def __init__(self, cal: Calendar):
        self.cal = cal
        self.regime = Regime()

    def snapshot(self) -> Dict:
        return {"risk_on": self.regime.risk_on}

    def restore(self, snap: Dict) -> None:
        self.regime.risk_on = snap["risk_on"]

    def ranking(self, view: View) -> List[str]:
        p = self.PARAMS
        scored = []
        for t in self.UNIVERSE:
            w = view.tr_window(t, p["lookback"] + 1) if view.has_today(t) else None
            if w is None:
                continue
            scored.append((-(w[-1 - p["skip"]] / w[0] - 1.0), t))  # c[t-21] / c[t-252] - 1
        return [t for _, t in sorted(scored)]

    def decide(self, view: View, state: SleeveState) -> List[Order]:
        p = self.PARAMS
        held = _risky_held(state)
        if not self.regime.update(view):
            return [Order("sell", t, reason="regime") for t in held]
        if not is_month_end(self.cal, view.as_of):
            return []
        desired = set()
        for t in self.ranking(view)[: p["top"]]:
            sma = view.sma_last(t, p["sma"])
            stopped = state.last_stop_out.get(t)
            if sma is not None and view.tr_last(t) > sma and (stopped is None or stopped < view.as_of):
                desired.add(t)
        orders = [Order("sell", t, reason="signal") for t in held if t not in desired]
        orders += [Order("buy", t, p["slot"], stop_pct=p["stop"]) for t in sorted(desired - set(held))]
        return orders


def rsi_signal(window: List[float], n: int = 2) -> float:
    """RSI used for signals: FORMULAS 2.2 applied to the last n + 20 + 1 values."""
    return f.rsi_wilder(window, n)[-1]


class DipBuyer:
    """S3: buy a short dip (RSI(2) below 10) in an ETF that is above its 200-day average;
    sell after the first close above the 5-day average, or after 5 closes."""

    FAMILY = "S3"
    UNIVERSE = ("IWM", "QQQ", "SPY")
    PARAMS = {"rsi_n": 2, "rsi_below": 10.0, "sma": 200, "exit_sma": 5, "max_closes": 5,
              "size": 1 / 3, "stop": 0.05}

    def __init__(self, cal: Optional[Calendar] = None):
        self.regime = Regime()

    def snapshot(self) -> Dict:
        return {"risk_on": self.regime.risk_on}

    def restore(self, snap: Dict) -> None:
        self.regime.risk_on = snap["risk_on"]

    def decide(self, view: View, state: SleeveState) -> List[Order]:
        p = self.PARAMS
        held = _risky_held(state)
        if not self.regime.update(view):
            return [Order("sell", t, reason="regime") for t in held]
        orders = []
        for t in held:
            if not view.has_today(t):
                continue
            exit_sma = view.sma_last(t, p["exit_sma"])
            if exit_sma is not None and view.tr_last(t) > exit_sma:
                orders.append(Order("sell", t, reason="signal"))
            elif view.sessions_since(t, state.positions[t].entry_session) >= p["max_closes"]:
                orders.append(Order("sell", t, reason="time"))
        for t in self.UNIVERSE:
            if t in held or not view.has_today(t):
                continue
            window = view.tr_window(t, p["rsi_n"] + f.RSI_WARMUP + 1)
            sma = view.sma_last(t, p["sma"])
            stopped = state.last_stop_out.get(t)
            if window is None or sma is None or (stopped is not None and stopped >= view.as_of):
                continue
            if rsi_signal(window, p["rsi_n"]) < p["rsi_below"] and view.tr_last(t) > sma:
                orders.append(Order("buy", t, p["size"], stop_pct=p["stop"]))
        return orders


STRATEGIES = {"S1": TrendFollower, "S2": MonthlyWinners, "S3": DipBuyer}


def make(family: str, cal: Calendar, snapshot: Optional[Dict] = None):
    strat = STRATEGIES[family](cal)
    if snapshot is not None:
        strat.restore(snapshot)
    return strat


def warm_up(strategy, histories, sessions: List[dt.date]) -> None:
    """Builds a strategy's memory (regime state) by running it over earlier sessions on an
    empty sleeve, ignoring its orders. Used when a family starts live (FORMULAS 4.7)."""
    from ..harness.view import Prepared
    prep = Prepared(histories)
    empty = SleeveState(0.0, 0.0, {}, {})
    for d in sessions:
        strategy.decide(prep.view(d), empty)


def version(family: str, config_values: Dict) -> str:
    """Version hash: the family's own code and the shared helpers it uses, its parameters,
    and the settings the backtest reads (slippage, commission, paper capital)."""
    from . import regime
    cls = STRATEGIES[family]
    source = "\n".join([inspect.getsource(cls), inspect.getsource(regime), inspect.getsource(_risky_held),
                         inspect.getsource(is_month_end), inspect.getsource(rsi_signal)])
    return strategy_version_hash(source, {"family": family, **STRATEGIES[family].PARAMS,
                                          "weight": SLEEVE_WEIGHTS[family]}, config_values)


def sleeves_blocked_by(blocked_tickers: List[str]) -> List[str]:
    """Sleeves that cannot run today because a ticker they need failed the data gate.
    The cash proxy and SPY (used by the regime filter) are needed by the sleeves that use them."""
    blocked = set(blocked_tickers)
    out = []
    for fam, cls in STRATEGIES.items():
        needs = set(cls.UNIVERSE) | {CASH_PROXY}
        if fam in ("S2", "S3"):
            needs.add("SPY")
        if needs & blocked:
            out.append(fam)
    return out
