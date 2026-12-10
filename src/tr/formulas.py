"""Normative formulas. The spec is docs/FORMULAS.md; this module implements it.

Every function is pure: no I/O, no clock, no randomness. Undefined values are
returned as ``None`` and must never be treated as zero by callers.
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import List, Optional, Sequence

TRADING_DAYS = 252
EULER_GAMMA = 0.5772156649015329
RSI_WARMUP = 20  # [DEFAULT] extra bars before RSI is used for signals (FORMULAS 2.2)
SLIPPAGE = 0.0005  # [DEFAULT] 5 bps per side (FORMULAS 4.1)

_NORMAL = NormalDist()

Series = List[Optional[float]]


# ---------------------------------------------------------------- indicators

def sma(values: Sequence[float], n: int) -> Series:
    """Simple moving average (FORMULAS 2.1). Defined from index n-1."""
    if n < 1:
        raise ValueError("n must be >= 1")
    out: Series = [None] * len(values)
    for t in range(n - 1, len(values)):
        out[t] = math.fsum(values[t - n + 1 : t + 1]) / n
    return out


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0.0:
        return 50.0 if avg_gain == 0.0 else 100.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def rsi_wilder(closes: Sequence[float], n: int) -> Series:
    """RSI with Wilder smoothing (FORMULAS 2.2). Defined from index n.

    Use ``rsi_signal_ready(t, n)`` to know whether a value may drive a signal.
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    out: Series = [None] * len(closes)
    if len(closes) <= n:
        return out
    changes = [closes[i] - closes[i - 1] for i in range(1, n + 1)]
    avg_gain = math.fsum(max(d, 0.0) for d in changes) / n
    avg_loss = math.fsum(max(-d, 0.0) for d in changes) / n
    out[n] = _rsi_value(avg_gain, avg_loss)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (n - 1) + max(d, 0.0)) / n
        avg_loss = (avg_loss * (n - 1) + max(-d, 0.0)) / n
        out[i] = _rsi_value(avg_gain, avg_loss)
    return out


def rsi_signal_ready(t: int, n: int) -> bool:
    """True when the RSI at index t is past its warm-up (FORMULAS 2.2 step 5)."""
    return t >= n + RSI_WARMUP


def realized_vol(closes: Sequence[float], n: int) -> Series:
    """Annualized realized volatility of log returns (FORMULAS 2.3). Defined from index n."""
    if n < 2:
        raise ValueError("n must be >= 2")
    out: Series = [None] * len(closes)
    log_returns = [None] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    for t in range(n, len(closes)):
        window = log_returns[t - n + 1 : t + 1]
        out[t] = sample_std(window) * math.sqrt(TRADING_DAYS)
    return out


def momentum_return(closes: Sequence[float], t: int, lookback: int = 252, skip: int = 21) -> Optional[float]:
    """S2 ranking return c[t-skip] / c[t-lookback] - 1 (FORMULAS 2.4)."""
    if t - lookback < 0 or t >= len(closes):
        return None
    return closes[t - skip] / closes[t - lookback] - 1.0


# ---------------------------------------------------------------- statistics

def mean(xs: Sequence[float]) -> float:
    return math.fsum(xs) / len(xs)


def sample_std(xs: Sequence[float]) -> float:
    """Sample standard deviation (divides by n-1)."""
    if len(xs) < 2:
        raise ValueError("need at least 2 values")
    m = mean(xs)
    return math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def central_moment(xs: Sequence[float], k: int) -> float:
    m = mean(xs)
    return math.fsum((x - m) ** k for x in xs) / len(xs)


def skew_kurtosis(xs: Sequence[float]) -> tuple[float, float]:
    """Skew g3 and (non-excess) kurtosis g4 (FORMULAS 6.1)."""
    m2 = central_moment(xs, 2)
    if m2 == 0.0:
        raise ValueError("zero variance")
    return central_moment(xs, 3) / m2 ** 1.5, central_moment(xs, 4) / m2 ** 2


# ---------------------------------------------------------------- performance

def daily_returns(equity: Sequence[float]) -> List[float]:
    """Simple daily returns of an equity series (FORMULAS 5.1)."""
    return [equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))]


def excess_returns(strategy: Sequence[float], cash: Sequence[float]) -> List[float]:
    if len(strategy) != len(cash):
        raise ValueError("series must have equal length")
    return [s - c for s, c in zip(strategy, cash)]


def per_period_sharpe(excess: Sequence[float]) -> Optional[float]:
    """Daily (not annualized) Sharpe of excess returns; None if undefined."""
    if len(excess) < 2:
        return None
    sd = sample_std(excess)
    if sd == 0.0:
        return None
    return mean(excess) / sd


def annualized_sharpe(excess: Sequence[float]) -> Optional[float]:
    """Annualized excess Sharpe (FORMULAS 5.2); None means the gate fails."""
    sr = per_period_sharpe(excess)
    return None if sr is None else sr * math.sqrt(TRADING_DAYS)


def max_drawdown(equity: Sequence[float]) -> float:
    """Maximum drawdown as a fraction, e.g. 0.25 for 25% (FORMULAS 5.3)."""
    peak = -math.inf
    worst = 0.0
    for e in equity:
        peak = max(peak, e)
        worst = max(worst, 1.0 - e / peak)
    return worst


def contributions(start: dict, end: dict, scale_to: Optional[float] = None) -> dict:
    """Per-strategy contribution over a period (FORMULAS 5.4).

    ``start`` and ``end`` map strategy name to sleeve equity. Returns dollars, points
    (fraction of starting portfolio value) and, if ``scale_to`` is given, dollars scaled
    to that portfolio size. Deliberately has no "share of total gain".
    """
    if set(start) != set(end):
        raise ValueError("start and end must cover the same strategies")
    total_start = math.fsum(start.values())
    if total_start <= 0:
        raise ValueError("portfolio value must be positive")
    out = {"by_strategy": {}, "total_dollars": 0.0, "total_points": 0.0}
    for name in sorted(start):
        dollars = end[name] - start[name]
        points = dollars / total_start
        row = {"dollars": dollars, "points": points}
        if scale_to is not None:
            row["scaled_dollars"] = points * scale_to
        out["by_strategy"][name] = row
    out["total_dollars"] = math.fsum(r["dollars"] for r in out["by_strategy"].values())
    out["total_points"] = out["total_dollars"] / total_start
    if scale_to is not None:
        out["total_scaled_dollars"] = out["total_points"] * scale_to
    return out


MIN_TRADES_TO_JUDGE = 20  # [DEFAULT] FORMULAS 5.5


def trade_pnl(entry_fill: float, exit_fill: float, shares: int,
              dividends: float = 0.0, commissions: float = 0.0) -> float:
    """Result of one closed trade in dollars (FORMULAS 5.5)."""
    return (exit_fill - entry_fill) * shares + dividends - commissions


def trade_stats(pnls: Sequence[float]) -> dict:
    """Summary of closed-trade results (FORMULAS 5.5). Undefined values are None."""
    n = len(pnls)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_win = math.fsum(wins)
    gross_loss = math.fsum(losses)
    total = math.fsum(pnls)
    avg_win = gross_win / len(wins) if wins else None
    avg_loss = gross_loss / len(losses) if losses else None
    best = max(pnls) if pnls else None
    top3 = math.fsum(sorted(wins, reverse=True)[:3])
    return {
        "trades": n,
        "win_rate": len(wins) / n if n else None,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "payoff_ratio": avg_win / abs(avg_loss) if avg_win is not None and avg_loss is not None else None,
        "profit_factor": gross_win / abs(gross_loss) if losses else None,
        "expectancy": total / n if n else None,
        "total": total,
        "largest_win": max(wins) if wins else None,
        "largest_loss": min(losses) if losses else None,
        "total_without_best": total - best if best is not None else None,
        "top3_share_of_gross_profit": top3 / gross_win if gross_win > 0 else None,
        "too_few_to_judge": n < MIN_TRADES_TO_JUDGE,
    }


def rolling_returns(equity: Sequence[float], k: int) -> List[float]:
    """k-session returns E[i] / E[i-k] - 1 (FORMULAS 7)."""
    return [equity[i] / equity[i - k] - 1.0 for i in range(k, len(equity))]


def percentile(values: Sequence[float], p: float) -> Optional[float]:
    """Nearest-rank percentile: the value at sorted index int(p x (n-1)) (FORMULAS 7)."""
    if not values:
        return None
    return sorted(values)[int(p * (len(values) - 1))]


# ---------------------------------------------------------------- PSR / DSR

def probabilistic_sharpe(sr: float, sr_star: float, t_obs: int, g3: float, g4: float) -> Optional[float]:
    """PSR (FORMULAS 6.2). All Sharpe values per period."""
    if t_obs < 2:
        return None
    denom_sq = 1.0 - g3 * sr + (g4 - 1.0) / 4.0 * sr * sr
    if denom_sq <= 0.0:
        return None
    z = (sr - sr_star) * math.sqrt(t_obs - 1) / math.sqrt(denom_sq)
    return _NORMAL.cdf(z)


def expected_max_sharpe(n_trials: int, variance: float) -> float:
    """SR* benchmark for the best of n_trials with no edge (FORMULAS 6.3)."""
    if n_trials <= 1:
        return 0.0
    a = _NORMAL.inv_cdf(1.0 - 1.0 / n_trials)
    b = _NORMAL.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(variance) * ((1.0 - EULER_GAMMA) * a + EULER_GAMMA * b)


def sharpe_variance_default(t_obs: int, observed: Optional[Sequence[float]] = None) -> float:
    """V per FORMULAS 6.3: 1/T unless 5+ real trial Sharpes exist; never below 1/T."""
    floor = 1.0 / t_obs
    if observed is None or len(observed) < 5:
        return floor
    sd = sample_std(observed)
    return max(sd * sd, floor)


def deflated_sharpe(excess: Sequence[float], n_trials: int,
                    trial_sharpes: Optional[Sequence[float]] = None) -> Optional[float]:
    """DSR = PSR(SR*) for a daily excess-return series (FORMULAS 6.3)."""
    sr = per_period_sharpe(excess)
    if sr is None:
        return None
    t_obs = len(excess)
    g3, g4 = skew_kurtosis(excess)
    variance = sharpe_variance_default(t_obs, trial_sharpes)
    return probabilistic_sharpe(sr, expected_max_sharpe(n_trials, variance), t_obs, g3, g4)


# ---------------------------------------------------------------- execution

def buy_price(raw_open: float, slippage: float = SLIPPAGE) -> float:
    return raw_open * (1.0 + slippage)


def sell_price(raw_open: float, slippage: float = SLIPPAGE) -> float:
    return raw_open * (1.0 - slippage)


def whole_shares(target_value: float, price: float) -> int:
    """floor(target / price); residual cash stays as cash (FORMULAS 4.1)."""
    if price <= 0:
        raise ValueError("price must be positive")
    return int(math.floor(target_value / price))


def stop_level(entry_fill: float, stop_pct: float) -> float:
    return entry_fill * (1.0 - stop_pct)


def stop_fill(level: float, session_open: float, session_low: float,
              slippage: float = SLIPPAGE) -> Optional[float]:
    """Fill price if the stop triggers this session, else None (FORMULAS 4.6)."""
    if session_low > level:
        return None
    return min(level, session_open) * (1.0 - slippage)


def holding_stats(holds: Sequence[int], first: Optional[str] = None, last: Optional[str] = None) -> dict:
    """How long closed trades were held, in trading sessions (FORMULAS 5.7).

    holds[i] = number of sessions from entry to exit, both included. The typical range is
    the 25th to 75th percentile (nearest rank), so half of all trades fall inside it.
    first/last name the tested period so the explanation can say where the numbers came from.
    """
    n = len(holds)
    if n == 0:
        return {"trades": 0, "too_few_to_judge": True}
    return {
        "trades": n,
        "p25": percentile(holds, 0.25),
        "median": percentile(holds, 0.5),
        "p75": percentile(holds, 0.75),
        "shortest": min(holds),
        "longest": max(holds),
        "first": first,
        "last": last,
        "too_few_to_judge": n < MIN_TRADES_TO_JUDGE,
    }
