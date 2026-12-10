"""Practice portfolio assembly (spec B4, B5). Pure logic.

The practice portfolio is the combined holdings of strategies whose state is validating or
active. Strategies that are paused or retired keep running their own ledgers (shadow) but are
left out here. The cash proxy SHV is parking, so it appears in holdings but never as a trade.
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

from . import formulas as f

CASH_PROXY = "SHV"
POSITION_CAP = 0.35  # [DEFAULT] per risky ticker, across sleeves, applied at entry


def combine(positions_by_family: Dict[str, Dict[str, int]], members: List[str]) -> Dict[str, int]:
    """Total shares per ticker over the member strategies."""
    out: Dict[str, int] = {}
    for fam in members:
        for t, n in positions_by_family.get(fam, {}).items():
            out[t] = out.get(t, 0) + n
    return {t: n for t, n in sorted(out.items()) if n}


def net_orders(previous: Dict[str, int], new: Dict[str, int], include_cash_proxy: bool = False) -> List[Tuple[str, str, int]]:
    """What changed between two combined holdings, as (side, ticker, shares).
    Parking in the cash proxy is not a trade and is left out unless asked for."""
    out = []
    for t in sorted(set(previous) | set(new)):
        if t == CASH_PROXY and not include_cash_proxy:
            continue
        delta = new.get(t, 0) - previous.get(t, 0)
        if delta > 0:
            out.append(("buy", t, delta))
        elif delta < 0:
            out.append(("sell", t, -delta))
    return out


def trim_entry(existing_value: float, entry_shares: int, price: float, account_value: float,
               cap: float = POSITION_CAP) -> Tuple[int, int]:
    """Shares accepted and shares trimmed when a new entry would push a ticker over the cap."""
    room = max(0.0, cap * account_value - existing_value)
    accepted = min(entry_shares, int(math.floor(room / price)))
    return accepted, entry_shares - accepted


def max_ticker_exposure(slot_fractions: List[float]) -> float:
    """Largest share of the account one ticker can ever reach: the biggest slot of any strategy,
    reached only if that strategy came to hold the whole account (FORMULAS 7.1)."""
    return max(slot_fractions)


def cap_violations(holdings: Dict[str, int], prices: Dict[str, float], account_value: float,
                   cap: float = POSITION_CAP) -> List[str]:
    return sorted(t for t, n in holdings.items()
                  if t != CASH_PROXY and n * prices[t] > cap * account_value + 1e-9)


def strategy_contributions(start_equity: Dict[str, float], end_equity: Dict[str, float], scale_to: float = None) -> Dict:
    """Per-strategy contribution over a period (FORMULAS 5.4), for the Strategies screen."""
    return f.contributions(start_equity, end_equity, scale_to)
