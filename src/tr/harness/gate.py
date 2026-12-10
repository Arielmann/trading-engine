"""Promotion gate (spec B6, FORMULAS 11). Thresholds are frozen: changing any of them is a
new spec version and a full re-run, never a settings change."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from .. import formulas as f
from .backtest import Result

MIN_CHANGES = 15
SHARPE_RATIO_OF_SPY = 0.90
DRAWDOWN_RATIO_OF_SPY = 0.70
MIN_DSR = 0.90


@dataclass(frozen=True)
class Criterion:
    name: str
    passed: bool
    detail: str


@dataclass
class GateVerdict:
    criteria: List[Criterion] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.criteria) and all(c.passed for c in self.criteria)

    def failures(self) -> List[str]:
        return [c.detail for c in self.criteria if not c.passed]


def _excess(res: Result, cash: Result) -> List[float]:
    if res.dates != cash.dates:
        raise ValueError("strategy and cash series must cover the same sessions")
    return f.excess_returns(f.daily_returns(res.equity), f.daily_returns(cash.equity))


def _fmt(x: Optional[float]) -> str:
    return "undefined" if x is None else f"{x:.2f}"


def _risk_and_return(name: str, res: Result, spy: Result, cash: Result, limit: float) -> List[Criterion]:
    mdd = f.max_drawdown(res.equity)
    spy_mdd = f.max_drawdown(spy.equity)
    sr = f.annualized_sharpe(_excess(res, cash))
    spy_sr = f.annualized_sharpe(_excess(spy, cash))
    out = [Criterion(f"{name}drawdown", mdd <= limit,
                     f"{name}largest drop {mdd:.1%} against a limit of {limit:.0%}")]
    if sr is None:
        ok, why = False, "Sharpe is undefined (no variation in excess returns)"
    elif spy_sr is None or sr >= spy_sr:
        ok, why = True, f"Sharpe {_fmt(sr)} is at least the index's {_fmt(spy_sr)}"
    elif spy_sr > 0 and sr >= SHARPE_RATIO_OF_SPY * spy_sr and mdd <= DRAWDOWN_RATIO_OF_SPY * spy_mdd:
        ok, why = True, (f"Sharpe {_fmt(sr)} is at least 90% of the index's {_fmt(spy_sr)} with a largest "
                         f"drop of {mdd:.1%}, at most 70% of the index's {spy_mdd:.1%}")
    else:
        ok, why = False, f"Sharpe {_fmt(sr)} falls short of the index's {_fmt(spy_sr)}"
    out.append(Criterion(f"{name}return", ok, f"{name}{why}"))
    return out


def evaluate(res: Result, res_double_costs: Result, spy: Result, cash: Result, n_trials: int,
             drawdown_limit: float, trial_sharpes: Optional[Sequence[float]] = None) -> GateVerdict:
    """All on pre-holdout data. The hidden-period check is separate (holdout.evaluate)."""
    v = GateVerdict()
    v.criteria += _risk_and_return("", res, spy, cash, drawdown_limit)
    v.criteria.append(Criterion("changes", res.position_changes >= MIN_CHANGES,
                                f"{res.position_changes} position changes (at least {MIN_CHANGES} needed)"))
    v.criteria += _risk_and_return("At double costs: ", res_double_costs, spy, cash, drawdown_limit)
    dsr = f.deflated_sharpe(_excess(res, cash), n_trials, trial_sharpes)
    v.criteria.append(Criterion("luck", dsr is not None and dsr >= MIN_DSR,
                                f"Chance this is skill rather than luck across {n_trials} trials: "
                                f"{'undefined' if dsr is None else f'{dsr:.0%}'} (at least 90% needed)"))
    return v
