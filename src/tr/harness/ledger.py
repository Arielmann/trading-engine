"""Sleeve ledger (FORMULAS 4). One ledger per strategy sleeve.

Session order: corporate actions, gap stops, scheduled sells, buys (funded by selling the
cash proxy if needed), parking leftover cash in the cash proxy, intraday stops, valuation.
Holdings of the cash proxy are parking, never trades (FORMULAS 5.5).
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..data.model import Bar


@dataclass
class Position:
    ticker: str
    shares: int
    entry_price: float
    entry_session: dt.date
    stop_level: Optional[float] = None
    stop_active_from: Optional[dt.date] = None
    dividends: float = 0.0
    entry_commission: float = 0.0


@dataclass(frozen=True)
class ClosedTrade:
    ticker: str
    entry_session: dt.date
    exit_session: dt.date
    shares: int
    entry_price: float
    exit_price: float
    dividends: float
    commissions: float
    reason: str

    @property
    def pnl(self) -> float:
        return (self.exit_price - self.entry_price) * self.shares + self.dividends - self.commissions


@dataclass(frozen=True)
class Order:
    side: str                      # "buy" or "sell"
    ticker: str
    target_value: float = 0.0      # buys: dollars, fixed at the decision close
    stop_pct: Optional[float] = None
    reason: str = "signal"         # sells: signal, regime, time


@dataclass
class SleeveState:
    """What a strategy may see about its own sleeve."""
    equity: float
    cash: float
    positions: Dict[str, Position]
    last_stop_out: Dict[str, dt.date]


class SleeveLedger:
    def __init__(self, name: str, capital: float, cash_proxy: str = "SHV",
                 slippage_bps: float = 5.0, commission: float = 0.0):
        self.name = name
        self.cash = float(capital)
        self.cash_proxy = cash_proxy
        self.slip = slippage_bps / 10_000
        self.commission = commission
        self.positions: Dict[str, Position] = {}
        self.trades: List[ClosedTrade] = []
        self.pending: List[Order] = []
        self.flags: List[str] = []
        self.equity: List[float] = []
        self.dates: List[dt.date] = []
        self.last_stop_out: Dict[str, dt.date] = {}
        self.last_close: Dict[str, float] = {}
        self.position_changes = 0
        self.change_dates: List[dt.date] = []
        self._started = False

    # ------------------------------------------------------------ helpers
    def _buy_px(self, bar: Bar) -> float:
        return bar.open * (1 + self.slip)

    def _sell_px(self, price: float) -> float:
        return price * (1 - self.slip)

    def _exit(self, d: dt.date, ticker: str, price: float, reason: str) -> None:
        p = self.positions.pop(ticker)
        self.cash += p.shares * price - self.commission
        if ticker != self.cash_proxy:
            self.trades.append(ClosedTrade(ticker, p.entry_session, d, p.shares, p.entry_price, price,
                                           p.dividends, p.entry_commission + self.commission, reason))
            self.position_changes += 1
            self.change_dates.append(d)
            if reason == "stop":
                self.last_stop_out[ticker] = d

    def _buy(self, d: dt.date, ticker: str, bar: Bar, value: float, stop_pct: Optional[float],
             next_session: Optional[dt.date]) -> bool:
        px = self._buy_px(bar)
        shares = int(math.floor(min(value, self.cash - self.commission) / px))
        if shares <= 0:
            return False
        self.cash -= shares * px + self.commission
        pos = self.positions.get(ticker)
        if pos:  # only the cash proxy is ever topped up
            total = pos.shares + shares
            pos.entry_price = (pos.entry_price * pos.shares + px * shares) / total
            pos.shares = total
        else:
            level = px * (1 - stop_pct) if stop_pct else None
            active_from = (next_session or dt.date.max) if level else None  # never on the entry day
            self.positions[ticker] = Position(ticker, shares, px, d, level, active_from,
                                              entry_commission=self.commission)
            if ticker != self.cash_proxy:
                self.position_changes += 1
                self.change_dates.append(d)
        return True

    # ------------------------------------------------------------ public
    def queue(self, orders: List[Order]) -> None:
        self.pending.extend(orders)

    def state(self) -> SleeveState:
        return SleeveState(self.equity[-1] if self.equity else self.cash, self.cash,
                           dict(self.positions), dict(self.last_stop_out))

    # ------------------------------------------------------------ saving
    def to_dict(self) -> Dict[str, Any]:
        iso = lambda x: None if x is None else x.isoformat()
        return {
            "name": self.name, "cash": self.cash, "cash_proxy": self.cash_proxy, "slip": self.slip,
            "commission": self.commission, "started": self._started,
            "positions": {t: {"ticker": p.ticker, "shares": p.shares, "entry_price": p.entry_price,
                              "entry_session": iso(p.entry_session), "stop_level": p.stop_level,
                              "stop_active_from": iso(p.stop_active_from), "dividends": p.dividends,
                              "entry_commission": p.entry_commission} for t, p in self.positions.items()},
            "trades": [{"ticker": t.ticker, "entry_session": iso(t.entry_session), "exit_session": iso(t.exit_session),
                        "shares": t.shares, "entry_price": t.entry_price, "exit_price": t.exit_price,
                        "dividends": t.dividends, "commissions": t.commissions, "reason": t.reason}
                       for t in self.trades],
            "pending": [{"side": o.side, "ticker": o.ticker, "target_value": o.target_value,
                         "stop_pct": o.stop_pct, "reason": o.reason} for o in self.pending],
            "flags": list(self.flags), "equity": list(self.equity), "dates": [iso(d) for d in self.dates],
            "last_stop_out": {t: iso(d) for t, d in self.last_stop_out.items()},
            "last_close": dict(self.last_close), "position_changes": self.position_changes,
            "change_dates": [iso(d) for d in self.change_dates],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "SleeveLedger":
        day = lambda x: None if x is None else dt.date.fromisoformat(x)
        L = cls(d["name"], 0.0, d["cash_proxy"], d["slip"] * 10_000, d["commission"])
        L.cash, L._started = d["cash"], d["started"]
        L.positions = {t: Position(p["ticker"], p["shares"], p["entry_price"], day(p["entry_session"]),
                                   p["stop_level"], day(p["stop_active_from"]), p["dividends"],
                                   p["entry_commission"]) for t, p in d["positions"].items()}
        L.trades = [ClosedTrade(t["ticker"], day(t["entry_session"]), day(t["exit_session"]), t["shares"],
                                t["entry_price"], t["exit_price"], t["dividends"], t["commissions"], t["reason"])
                    for t in d["trades"]]
        L.pending = [Order(o["side"], o["ticker"], o["target_value"], o["stop_pct"], o["reason"]) for o in d["pending"]]
        L.flags, L.equity = list(d["flags"]), list(d["equity"])
        L.dates = [day(x) for x in d["dates"]]
        L.last_stop_out = {t: day(x) for t, x in d["last_stop_out"].items()}
        L.last_close = dict(d["last_close"])
        L.position_changes = d["position_changes"]
        L.change_dates = [day(x) for x in d["change_dates"]]
        return L

    def process_session(self, d: dt.date, bars: Dict[str, Optional[Bar]], dividends: Dict[str, float],
                        splits: Dict[str, float], next_session: Optional[dt.date],
                        fill_orders: bool = True) -> None:
        """``fill_orders=False`` marks a no-fill day: yesterday's orders are dropped (stale),
        while corporate actions, stops and valuation still happen (FORMULAS 4.7)."""
        if not fill_orders:
            if self.pending:
                self.flags.append(f"{d}: no-fill day, {len(self.pending)} stale order(s) dropped")
            self.pending = []
        traded = not self._started
        self._started = True
        # 1. corporate actions, before the open
        for t, p in self.positions.items():
            if t in splits:
                k = splits[t]
                p.shares = int(round(p.shares * k))
                p.entry_price /= k
                if p.stop_level is not None:
                    p.stop_level /= k
            if t in dividends:
                amount = p.shares * dividends[t]
                self.cash += amount
                p.dividends += amount
        # 2. gap stops at the open
        for t in list(self.positions):
            p = self.positions[t]
            bar = bars.get(t)
            if bar and p.stop_level is not None and d >= p.stop_active_from and bar.open <= p.stop_level:
                self._exit(d, t, self._sell_px(bar.open), "stop")
                traded = True
        # 3. scheduled sells
        deferred: List[Order] = []
        for o in [o for o in self.pending if o.side == "sell"]:
            if o.ticker not in self.positions:
                continue
            bar = bars.get(o.ticker)
            if not bar or bar.open <= 0:
                deferred.append(o)
                self.flags.append(f"{d}: no valid open for {o.ticker}, sell deferred")
                continue
            self._exit(d, o.ticker, self._sell_px(bar.open), o.reason)
            traded = True
        # 4. buys, funded by selling the cash proxy if needed
        buys = [o for o in self.pending if o.side == "buy"]
        need = math.fsum(o.target_value for o in buys if bars.get(o.ticker)
                         and (o.ticker not in self.positions or o.ticker == self.cash_proxy))
        proxy_bar = bars.get(self.cash_proxy)
        if need > self.cash and self.cash_proxy in self.positions and proxy_bar:
            p = self.positions[self.cash_proxy]
            px = self._sell_px(proxy_bar.open)
            sell = min(p.shares, int(math.ceil((need - self.cash) / px)))
            if sell:
                p.shares -= sell
                self.cash += sell * px - self.commission
                if p.shares == 0:
                    del self.positions[self.cash_proxy]
        for o in buys:
            bar = bars.get(o.ticker)
            if not bar or bar.open <= 0:
                deferred.append(o)
                self.flags.append(f"{d}: no valid open for {o.ticker}, buy deferred")
                continue
            if o.ticker in self.positions and o.ticker != self.cash_proxy:
                continue  # held positions are never resized
            if self._buy(d, o.ticker, bar, o.target_value, o.stop_pct, next_session):
                traded = True
        self.pending = deferred
        # 5. park leftover cash in the cash proxy on trading sessions
        if traded and proxy_bar and self.cash > self._buy_px(proxy_bar) + self.commission:
            self._buy(d, self.cash_proxy, proxy_bar, self.cash, None, next_session)
        # 6. intraday stops (positions bought today are not yet active)
        for t in list(self.positions):
            p = self.positions[t]
            bar = bars.get(t)
            if bar and p.stop_level is not None and d >= p.stop_active_from and bar.low <= p.stop_level:
                self._exit(d, t, self._sell_px(min(p.stop_level, bar.open)), "stop")
        # 7. valuation at the close
        for t, bar in bars.items():
            if bar:
                self.last_close[t] = bar.close
        value = self.cash
        for t, p in self.positions.items():
            if t not in self.last_close:
                raise RuntimeError(f"no price ever seen for held {t}")
            value += p.shares * self.last_close[t]
        self.dates.append(d)
        self.equity.append(value)
