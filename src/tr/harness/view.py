"""Point-in-time view: the only way a strategy sees data (spec B6 rule 2).

A view at session T exposes bars up to and including T. It keeps a cut index into
precomputed arrays and only ever returns values at or before the cut. (Python cannot
truly hide the underlying arrays; the leak detector catches any strategy that reaches
past the cut.)
"""
from __future__ import annotations

import bisect
import datetime as dt
import math
from typing import Dict, List, Optional

from ..data.model import History
from ..data.series import total_return_index


class Prepared:
    """Per-ticker arrays computed once. The total-return index is causal, so cutting it is safe."""

    def __init__(self, histories: Dict[str, History]):
        self.dates = {t: h.dates for t, h in histories.items()}
        self.raw = {t: h.closes() for t, h in histories.items()}
        self.tr = {t: total_return_index(h) for t, h in histories.items()}

    def view(self, as_of: dt.date) -> "View":
        return View(self, as_of)


class View:
    def __init__(self, prep: Prepared, as_of: dt.date):
        self.as_of = as_of
        self._p = prep
        self._n = {t: bisect.bisect_right(ds, as_of) for t, ds in prep.dates.items()}

    def tickers(self) -> List[str]:
        return sorted(t for t, n in self._n.items() if n)

    def length(self, ticker: str) -> int:
        return self._n.get(ticker, 0)

    def has_today(self, ticker: str) -> bool:
        n = self.length(ticker)
        return n > 0 and self._p.dates[ticker][n - 1] == self.as_of

    def tr(self, ticker: str) -> List[float]:
        """Whole total-return series up to today (a copy). Prefer the window helpers."""
        return self._p.tr[ticker][: self.length(ticker)]

    def tr_window(self, ticker: str, k: int) -> Optional[List[float]]:
        """The last k total-return values ending today, or None if there are fewer."""
        n = self.length(ticker)
        return self._p.tr[ticker][n - k: n] if n >= k else None

    def tr_last(self, ticker: str) -> float:
        return self._p.tr[ticker][self.length(ticker) - 1]

    def raw_close(self, ticker: str) -> float:
        return self._p.raw[ticker][self.length(ticker) - 1]

    def sma_last(self, ticker: str, n: int) -> Optional[float]:
        w = self.tr_window(ticker, n)
        return math.fsum(w) / n if w is not None else None

    def sessions_since(self, ticker: str, start: dt.date) -> int:
        """Number of bars dated from `start` up to today, inclusive."""
        n = self.length(ticker)
        return n - bisect.bisect_left(self._p.dates[ticker], start, 0, n)
