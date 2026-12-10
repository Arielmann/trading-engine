"""Leak detector: truncation equivalence (spec B6 rule 2).

For each probe date T, the data after T is replaced by random but valid data (prices
rescaled, fake dividends added). A strategy's decisions up to T must not change. Any path
from future data to a past decision changes them: future shifts, centered windows,
full-sample statistics, and back-adjusted prices (a later dividend rewrites the past).

Timestamp misalignment (a bar dated T that really holds T+1 data) is a data problem, not
a strategy one. It is covered by the data gate and the stage 0 contract fixtures.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import random
from dataclasses import dataclass
from typing import Callable, Dict, List

from ..data.calendar import Calendar
from ..data.model import History
from .backtest import Strategy, run


@dataclass(frozen=True)
class Leak:
    probe: dt.date
    first_difference: dt.date


def perturb_after(histories: Dict[str, History], t: dt.date, seed: int = 0) -> Dict[str, History]:
    rng = random.Random(seed)
    out = {}
    for name, h in histories.items():
        bars, divs = [], {d: v for d, v in h.dividends.items() if d <= t}
        for b in h.bars:
            if b.date <= t:
                bars.append(b)
                continue
            k = rng.uniform(0.5, 1.5)
            bars.append(dataclasses.replace(b, open=b.open * k, high=b.high * k * 1.01,
                                            low=b.low * k * 0.99, close=b.close * k))
            if rng.random() < 0.05:
                divs[b.date] = round(b.close * k * 0.02, 4)
        out[name] = History(name, bars, divs, {d: v for d, v in h.splits.items() if d <= t})
    return out


def find_leaks(make_strategy: Callable[[Dict[str, History]], Strategy], histories: Dict[str, History],
               cal: Calendar, start: dt.date, end: dt.date, probes: List[dt.date],
               capital: float = 100_000.0) -> List[Leak]:
    """``make_strategy(histories)`` builds a fresh strategy. Honest strategies ignore the
    argument; it exists so a strategy that smuggles in data is caught too."""
    base = run(make_strategy(histories), histories, cal, start, end, capital).decisions
    leaks = []
    for i, t in enumerate(probes):
        alt_hist = perturb_after(histories, t, seed=i + 1)
        alt = run(make_strategy(alt_hist), alt_hist, cal, start, end, capital).decisions
        for d in sorted(base):
            if d > t:
                break
            if base[d] != alt.get(d):
                leaks.append(Leak(t, d))
                break
    return leaks
