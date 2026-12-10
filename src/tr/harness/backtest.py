"""Backtester: runs one strategy over sessions with the sleeve ledger (spec B6).

At each session: the ledger executes yesterday's orders at today's open, values the sleeve
at today's close, then the strategy decides using a view up to today. Orders execute at
the next session's open.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Protocol

from ..data.calendar import Calendar
from ..data.model import Bar, History
from .ledger import ClosedTrade, Order, SleeveLedger, SleeveState
from .view import Prepared, View


class Strategy(Protocol):
    def decide(self, view: View, state: SleeveState) -> List[Order]:
        """Return sells and buys. Buy `target_value` is a fraction of equity; see weight()."""


@dataclass
class Result:
    dates: List[dt.date]
    equity: List[float]
    trades: List[ClosedTrade]
    position_changes: int
    decisions: Dict[dt.date, List[Order]]
    change_dates: List[dt.date] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)


class Runner:
    """Steps a strategy and its sleeve ledger one session at a time (backtests and the live run)."""

    def __init__(self, strategy, histories: Dict[str, History], capital: float = 0.0,
                 slippage_bps: float = 5.0, commission: float = 0.0, cash_proxy: str = "SHV",
                 ledger: Optional[SleeveLedger] = None):
        self.strategy = strategy
        self.histories = histories
        self.prep = Prepared(histories)
        self.bars = {t: {b.date: b for b in h.bars} for t, h in histories.items()}
        self.ledger = ledger or SleeveLedger("sleeve", capital, cash_proxy, slippage_bps, commission)
        self.decisions: Dict[dt.date, List[Order]] = {}

    def step(self, d: dt.date, next_session: Optional[dt.date], apply_splits: bool = False,
             fill_orders: bool = True) -> List[Order]:
        """Backtests use split-adjusted history, so splits are NOT applied again (apply_splits
        False). The live ledger holds fills from before a split, so it applies them."""
        bars = {t: by.get(d) for t, by in self.bars.items()}
        divs = {t: h.dividends[d] for t, h in self.histories.items() if d in h.dividends}
        splits = {t: h.splits[d] for t, h in self.histories.items() if d in h.splits} if apply_splits else {}
        self.ledger.process_session(d, bars, divs, splits, next_session, fill_orders)
        state = self.ledger.state()
        orders = self.strategy.decide(self.prep.view(d), state)
        # buy target values are fractions of equity at today's close
        fixed = [Order(o.side, o.ticker, o.target_value * state.equity, o.stop_pct, o.reason)
                 if o.side == "buy" else o for o in orders]
        self.decisions[d] = fixed
        self.ledger.queue(fixed)
        return fixed


def run(strategy: Strategy, histories: Dict[str, History], cal: Calendar, start: dt.date,
        end: dt.date, capital: float, slippage_bps: float = 5.0, commission: float = 0.0,
        cash_proxy: str = "SHV") -> Result:
    runner = Runner(strategy, histories, capital, slippage_bps, commission, cash_proxy)
    sessions = cal.sessions(start, end)
    for i, d in enumerate(sessions):
        runner.step(d, sessions[i + 1] if i + 1 < len(sessions) else None)
    L = runner.ledger
    return Result(L.dates, L.equity, L.trades, L.position_changes, runner.decisions, L.change_dates, L.flags)


def buy_and_hold(ticker: str, histories: Dict[str, History], cal: Calendar, start: dt.date,
                 end: dt.date, capital: float, slippage_bps: float = 5.0) -> Result:
    """Benchmark and cash-proxy series with the same ledger rules (dividends as cash)."""

    class Hold:
        def decide(self, view: View, state: SleeveState) -> List[Order]:
            if ticker not in state.positions and view.has_today(ticker):
                return [Order("buy", ticker, 1.0)]
            return []

    return run(Hold(), histories, cal, start, end, capital, slippage_bps, cash_proxy=ticker)
