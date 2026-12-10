"""Synthetic markets for tests (spec B13, FORMULAS 12). Never used in production.

Deterministic for a given seed. Scenarios:

- ``mixed``: realistic. Volatility clustering (GARCH), fat tails (Student t), overnight gaps,
  a crash followed by a sharp V-shaped rebound, a sideways stretch, quarterly dividends
  (monthly for the cash proxy), one 2-for-1 split, correlated tickers.
- ``null``: no exploitable pattern. Independent fat-tailed returns with constant volatility
  and the same drift for every risky ticker. No strategy should beat holding the index here.

The gate's positive control (a planted edge it must recognize) works on return series
directly, in tests/test_null_and_control.py, so it does not depend on any one strategy.
"""
from __future__ import annotations

import datetime as dt
import math
import random
from typing import Dict, List

from .data.calendar import Calendar
from .data.model import Bar, History

TICKERS = {  # name: (start price, beta to market, own volatility, yearly drift, dividend yield)
    "SPY": (100.0, 1.00, 0.002, 0.00, 0.015),
    "QQQ": (80.0, 1.20, 0.004, 0.01, 0.006),
    "IWM": (60.0, 1.10, 0.006, -0.01, 0.012),
    "EFA": (70.0, 0.85, 0.005, -0.02, 0.028),
    "TLT": (90.0, -0.30, 0.007, -0.04, 0.030),
    "GLD": (150.0, 0.10, 0.009, 0.00, 0.000),
}
CASH = ("SHV", 110.0, 0.040)  # name, start price, yearly yield


def _t(rng: random.Random, nu: float = 5.0) -> float:
    """Student t draw scaled to unit variance."""
    z = rng.gauss(0.0, 1.0)
    chi2 = rng.gammavariate(nu / 2.0, 2.0)
    return z / math.sqrt(chi2 / nu) * math.sqrt((nu - 2.0) / nu)


def _market(rng: random.Random, n: int, scenario: str) -> List[float]:
    if scenario == "null":
        return [0.0003 + 0.010 * _t(rng) for _ in range(n)]
    omega, alpha, beta, mu = 0.000002, 0.08, 0.90, 0.0004
    var = omega / (1 - alpha - beta)
    crash = int(n * 0.40)
    sideways = int(n * 0.70)
    out, prev = [], 0.0
    for i in range(n):
        var = omega + alpha * prev * prev + beta * var
        r = mu + math.sqrt(var) * _t(rng)
        if crash <= i < crash + 25:
            r += -0.012
            var = max(var, 0.0006)
        elif crash + 25 <= i < crash + 65:
            r += 0.008
        elif sideways <= i < sideways + 120:
            r -= mu
        out.append(r)
        prev = r - mu
    return out


def generate(seed: int = 0, start: dt.date = dt.date(2015, 1, 2), years: int = 8,
             scenario: str = "mixed", cal: Calendar | None = None) -> Dict[str, History]:
    if scenario not in ("mixed", "null"):
        raise ValueError(f"unknown scenario {scenario!r}")
    cal = cal or Calendar()
    rng = random.Random(seed)
    sessions = cal.sessions(start, dt.date(start.year + years, start.month, 1))
    n = len(sessions)
    market = _market(rng, n, scenario)
    out: Dict[str, History] = {}

    for name, (p0, beta, own, drift, yld) in TICKERS.items():
        if scenario == "null":
            beta, own, drift = 1.0, 0.004, 0.0
        rets = []
        for i in range(n):
            idio = own * _t(rng)
            rets.append(beta * market[i] + drift / 252 + idio)
        out[name] = _build(name, sessions, p0, rets, yld, quarterly=True, rng=rng)

    name, p0, yld = CASH
    rets = [0.04 / 252 - yld / 252 + 0.0002 * rng.gauss(0.0, 1.0) for _ in range(n)]
    out[name] = _build(name, sessions, p0, rets, yld, quarterly=False, rng=rng)

    if scenario == "mixed":  # a 2-for-1 split, already reflected in the split-adjusted history
        out["IWM"].splits[sessions[int(n * 0.55)]] = 2.0
    return out


def _build(name: str, sessions: List[dt.date], p0: float, rets: List[float], yld: float,
           quarterly: bool, rng: random.Random) -> History:
    bars, dividends = [], {}
    prev_close = p0
    paid_months = set()
    for d, r in zip(sessions, rets):
        div = 0.0
        key = (d.year, d.month)
        pays = (d.month % 3 == 0 and d.day >= 15) if quarterly else (d.day >= 1)
        if yld and pays and key not in paid_months:
            paid_months.add(key)
            div = round(prev_close * yld / (4 if quarterly else 12), 4)
            dividends[d] = div
        growth = math.exp(r)
        close = prev_close * growth - div          # total return is exp(r); price drops by the dividend
        overnight = 0.4 * (growth - 1.0) + 0.002 * rng.gauss(0.0, 1.0) * abs(r) / 0.01
        open_ = max((prev_close - div) * (1.0 + overnight), 0.01)
        wick = abs(r) * 0.5 + 0.002
        high = max(open_, close) * (1.0 + wick * rng.random())
        low = min(open_, close) * (1.0 - wick * rng.random())
        bars.append(Bar(d, round(open_, 6), round(high, 6), round(low, 6), round(close, 6), 1_000_000))
        prev_close = close
    return History(name, bars, dividends)


# ---------------------------------------------------------------- realism report

def realism_report(histories: Dict[str, History]) -> Dict[str, float]:
    """Numeric checks that the data has the features tests rely on (FORMULAS 12)."""
    from .data.series import total_return_index
    from . import formulas as f

    def rets(t):
        tr = total_return_index(histories[t])
        return [tr[i] / tr[i - 1] - 1 for i in range(1, len(tr))]

    spy = rets("SPY")
    sq = [x * x for x in spy]
    m = sum(sq) / len(sq)
    acf1 = sum((sq[i] - m) * (sq[i - 1] - m) for i in range(1, len(sq))) / sum((x - m) ** 2 for x in sq)
    _, kurt = f.skew_kurtosis(spy)
    qqq = rets("QQQ")
    ms, mq = sum(spy) / len(spy), sum(qqq) / len(qqq)
    cov = sum((a - ms) * (b - mq) for a, b in zip(spy, qqq))
    corr = cov / math.sqrt(sum((a - ms) ** 2 for a in spy) * sum((b - mq) ** 2 for b in qqq))
    bars = histories["SPY"].bars
    gaps = [abs(bars[i].open / (bars[i - 1].close - histories["SPY"].dividends.get(bars[i].date, 0)) - 1)
            for i in range(1, len(bars))]
    return {
        "squared_return_autocorrelation": acf1,
        "excess_kurtosis": kurt - 3.0,
        "spy_qqq_correlation": corr,
        "mean_overnight_gap": sum(gaps) / len(gaps),
        "spy_max_drawdown": f.max_drawdown(total_return_index(histories["SPY"])),
        "spy_dividends_per_year": len(histories["SPY"].dividends) / (len(bars) / 252),
        "shv_dividends_per_year": len(histories["SHV"].dividends) / (len(bars) / 252),
    }
