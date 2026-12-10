"""The hidden test period (spec B6 rule 3).

Development runs never receive holdout data: histories are physically cut before it.
Each strategy family gets one look; the result is coarse (pass, fail or inconclusive,
plus a Sharpe bucket), never the series.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from .. import formulas as f
from ..data.calendar import Calendar
from ..data.model import History
from .backtest import Result
from .trial_log import TrialLog

MIN_HOLDOUT_CHANGES = 3
PASS, FAIL, INCONCLUSIVE = "pass", "fail", "inconclusive"


def holdout_start_from(last_session: dt.date, cal: Calendar, months: int = 12) -> dt.date:
    """First session on or after the date `months` before the last completed session."""
    y, m = divmod(last_session.month - 1 - months, 12)
    target = dt.date(last_session.year + y, m + 1, min(last_session.day, 28))
    return target if cal.is_session(target) else cal.next_session(target)


def development_histories(histories: Dict[str, History], holdout_start: dt.date) -> Dict[str, History]:
    cut = holdout_start - dt.timedelta(days=1)
    return {t: h.up_to(cut) for t, h in histories.items()}


def sharpe_bucket(sharpe: Optional[float]) -> str:
    if sharpe is None:
        return "undefined"
    if sharpe < 0:
        return "below 0"
    if sharpe < 0.5:
        return "0 to 0.5"
    if sharpe < 1.0:
        return "0.5 to 1"
    return "above 1"


@dataclass(frozen=True)
class HoldoutVerdict:
    status: str
    sharpe_bucket: str


def _segment(result: Result, start: dt.date):
    idx = next(i for i, d in enumerate(result.dates) if d >= start)
    return result.dates[idx:], result.equity[max(idx - 1, 0):]


def evaluate(family: str, version: str, log: TrialLog, holdout_start: dt.date,
             run_strategy: Callable[[], Result], run_cash: Callable[[], Result],
             drawdown_limit: float) -> HoldoutVerdict:
    """One look per family. The use is recorded before the run (write-ahead)."""
    log.mark_holdout_use(family, version)
    res, cash = run_strategy(), run_cash()
    _, eq = _segment(res, holdout_start)
    _, cash_eq = _segment(cash, holdout_start)
    changes = sum(1 for d in res.change_dates if d >= holdout_start)
    excess = f.excess_returns(f.daily_returns(eq), f.daily_returns(cash_eq))
    sharpe = f.annualized_sharpe(excess)
    if changes < MIN_HOLDOUT_CHANGES:
        status = INCONCLUSIVE
    elif f.max_drawdown(eq) > drawdown_limit or sharpe is None or sharpe <= 0:
        status = FAIL
    else:
        status = PASS
    return HoldoutVerdict(status, sharpe_bucket(sharpe))
