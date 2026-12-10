"""Trade journal computations (FORMULAS 5.6). For the users only.

The harness, gate, strategies, roster and monitoring must never import this module;
tests/test_isolation.py enforces that.
"""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Entry:
    ticker: str
    side: str  # "buy" or "sell"
    timestamp: str  # ISO 8601, sortable
    shares: int
    price: float
    fees: float = 0.0
    strategy: str = "own"
    estimated: bool = False  # price not entered by the user (official open used)
    recorded_at: Optional[str] = None  # when the user tapped Done
    source: Optional[str] = None  # recommendation id, or None for manual entries

    @staticmethod
    def from_total(ticker, side, timestamp, shares, total, fees=0.0, strategy="own"):
        if shares <= 0:
            raise ValueError("shares must be positive")
        return Entry(ticker, side, timestamp, shares, total / shares, fees, strategy)


@dataclass(frozen=True)
class Recommendation:
    """What a Done tap needs from the recommendation it answers."""
    rec_id: str
    ticker: str
    side: str
    shares: int
    strategy: str
    execution_open: str  # ISO 8601 time of the market open the order was meant for


def record_done(rec: "Recommendation", tapped_at: str, official_open: Optional[float] = None,
                price: Optional[float] = None, total: Optional[float] = None,
                shares: Optional[int] = None, fees: float = 0.0) -> "Entry":
    """Build a journal entry from a Done tap (FORMULAS 5.6, spec A3b).

    Everything comes from the recommendation. The user may give a price or a total
    amount; otherwise the official open is used and the entry is marked estimated.
    ``shares`` overrides the recommended count ("Done, but different").
    """
    parse_time(rec.execution_open)
    parse_time(tapped_at)
    n = shares if shares is not None else rec.shares
    if n <= 0:
        raise JournalError("shares must be positive")
    if price is not None and total is not None:
        raise JournalError("give a price or a total amount, not both")
    if price is not None:
        p, estimated = price, False
    elif total is not None:
        p, estimated = total / n, False
    elif official_open is not None:
        p, estimated = official_open, True
    else:
        raise JournalError("no price yet: the official open is not available")
    return Entry(rec.ticker, rec.side, rec.execution_open, n, p, fees, rec.strategy,
                 estimated=estimated, recorded_at=tapped_at, source=rec.rec_id)


class JournalError(ValueError):
    """A plain-language problem with the user's journal."""


@dataclass
class Lot:
    shares: int
    cost_per_share: float  # includes the buy fee spread over the lot


@dataclass(frozen=True)
class Realized:
    strategy: str
    ticker: str
    timestamp: str
    shares: int
    pnl: float
    cost: float


def parse_time(ts: str) -> dt.datetime:
    """Parse an ISO 8601 timestamp that must carry a time zone."""
    try:
        t = dt.datetime.fromisoformat(ts[:-1] + "+00:00" if ts.endswith("Z") else ts)
    except ValueError:
        raise JournalError(f"'{ts}' is not a valid date and time") from None
    if t.tzinfo is None:
        raise JournalError(f"'{ts}' has no time zone (add e.g. +02:00 or Z)")
    return t


def replay(entries: Iterable[Entry]) -> Tuple[Dict[Tuple[str, str], List[Lot]], List[Realized]]:
    """Replay entries in time order with FIFO lots per (strategy, ticker).

    Times are compared as real moments, so mixed time zones order correctly. Entries at
    exactly the same moment keep the order in which they were given.
    """
    books: Dict[Tuple[str, str], deque] = defaultdict(deque)
    realized: List[Realized] = []
    indexed = [(parse_time(e.timestamp), i, e) for i, e in enumerate(entries)]
    for _, _, e in sorted(indexed, key=lambda x: (x[0], x[1])):
        if e.shares <= 0 or e.price <= 0:
            raise JournalError(f"{e.ticker} on {e.timestamp}: shares and price must be positive")
        key = (e.strategy, e.ticker)
        if e.side == "buy":
            books[key].append(Lot(e.shares, (e.shares * e.price + e.fees) / e.shares))
        elif e.side == "sell":
            held = sum(l.shares for l in books[key])
            if e.shares > held:
                raise JournalError(
                    f"Selling {e.shares} {e.ticker} for {e.strategy} on {e.timestamp}, "
                    f"but only {held} are recorded as bought")
            remaining, cost = e.shares, 0.0
            while remaining:
                lot = books[key][0]
                take = min(remaining, lot.shares)
                cost += take * lot.cost_per_share
                lot.shares -= take
                remaining -= take
                if lot.shares == 0:
                    books[key].popleft()
            pnl = e.shares * e.price - e.fees - cost
            realized.append(Realized(e.strategy, e.ticker, e.timestamp, e.shares, pnl, cost))
        else:
            raise JournalError(f"Unknown side '{e.side}'")
    return {k: list(v) for k, v in books.items() if v}, realized


def unrealized(open_lots: Dict[Tuple[str, str], List[Lot]], latest_close: Dict[str, float]) -> Dict[Tuple[str, str], float]:
    out = {}
    for (strategy, ticker), lots in open_lots.items():
        out[(strategy, ticker)] = math.fsum(l.shares * (latest_close[ticker] - l.cost_per_share) for l in lots)
    return out


def strategy_results(realized: List[Realized], unrealized_by_key: Dict[Tuple[str, str], float]) -> Dict[str, float]:
    totals: Dict[str, List[float]] = defaultdict(list)
    for r in realized:
        totals[r.strategy].append(r.pnl)
    for (strategy, _), v in unrealized_by_key.items():
        totals[strategy].append(v)
    return {k: math.fsum(v) for k, v in totals.items()}


def portfolio_points(result: float, real_capital: float) -> float:
    if real_capital <= 0:
        raise ValueError("real_capital must be positive")
    return result / real_capital


def follow_rate(done: int, skipped: int) -> Optional[float]:
    total = done + skipped
    return done / total if total else None


def execution_gap(side: str, real_price: float, practice_price: float) -> float:
    """Positive means the real price was worse than the practice ledger's."""
    if side == "buy":
        return (real_price - practice_price) / practice_price
    if side == "sell":
        return (practice_price - real_price) / practice_price
    raise ValueError("side must be buy or sell")
