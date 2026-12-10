"""Strategy lifecycle and monitoring (spec B7, FORMULAS 7). Pure logic, no I/O.

States: candidate, validating, active, paused, retired. Every transition is recorded with
its date and reason. The roster never reads the trade journal.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from . import formulas as f

CANDIDATE, VALIDATING, ACTIVE, PAUSED, RETIRED = "candidate", "validating", "active", "paused", "retired"

PROMOTE_SESSIONS = 60                 # [DEFAULT] consecutive in-range sessions
PROMOTE_SESSIONS_INCONCLUSIVE = 126   # about 6 months when the hidden-period look was inconclusive
PROMOTE_CHANGES_INCONCLUSIVE = 10
PAUSE_DAYS = 5
YELLOW = 0.75
PERCENTILE_START = 20
MAX_NO_FILL_DAYS = 3

STATUS_WORDS = {  # plain-language statuses for the Strategies screen (spec A3a)
    "too_early": "Too early to tell",
    "working": "Working as expected",
    "rougher": "Rougher than usual, still normal",
    "paused": "Paused, not behaving as expected",
    "retired": "Retired",
    "candidate": "Being tested",
}


class RosterError(ValueError):
    pass


@dataclass
class Expected:
    """What the backtest said to expect (FORMULAS 7)."""
    backtest_mdd: float
    rolling20_p5: float
    holdout_mdd: Optional[float] = None

    @staticmethod
    def from_backtest(equity: List[float], holdout_equity: Optional[List[float]] = None) -> "Expected":
        return Expected(f.max_drawdown(equity), f.percentile(f.rolling_returns(equity, 20), 0.05),
                        f.max_drawdown(holdout_equity) if holdout_equity else None)

    def eligible(self, drawdown_limit: float) -> bool:
        return self.backtest_mdd <= drawdown_limit and (self.holdout_mdd is None or self.holdout_mdd <= drawdown_limit)


@dataclass
class Record:
    family: str
    state: str
    version: str
    expected: Expected
    inconclusive: bool = False
    sessions: int = 0
    peak: float = 0.0
    curve: List[float] = field(default_factory=list)
    drawdown: float = 0.0
    yellow: bool = False
    in_range_streak: int = 0
    pause_streak: int = 0
    percentile_streak: int = 0
    no_fill_days: int = 0
    reviewed: bool = False
    history: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def back_in_range(self) -> bool:
        return self.pause_streak == 0 and self.percentile_streak == 0


class Roster:
    def __init__(self, records: Optional[Dict[str, Record]] = None):
        self.records: Dict[str, Record] = records or {}

    # ------------------------------------------------------------ saving
    def to_dict(self) -> Dict[str, Any]:
        return {fam: asdict(r) for fam, r in sorted(self.records.items())}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Roster":
        out = {}
        for fam, r in d.items():
            r = dict(r)
            r["expected"] = Expected(**r["expected"])
            out[fam] = Record(**r)
        return cls(out)

    # ------------------------------------------------------------ helpers
    def _move(self, r: Record, to: str, date: dt.date, reason: str, config_version: Optional[int] = None) -> Dict:
        event = {"date": date.isoformat(), "family": r.family, "from": r.state, "to": to, "reason": reason,
                 "config_version": config_version}
        r.history.append(event)
        r.state = to
        return event

    def get(self, family: str) -> Record:
        if family not in self.records:
            raise RosterError(f"Unknown strategy {family}")
        return self.records[family]

    def members(self) -> List[str]:
        """Strategies whose holdings form the practice portfolio."""
        return sorted(fam for fam, r in self.records.items() if r.state in (VALIDATING, ACTIVE))

    # ------------------------------------------------------------ entering the roster
    def add_candidate(self, family: str, version: str, expected: Expected, date: dt.date) -> None:
        r = Record(family, CANDIDATE, version, expected)
        r.history.append({"date": date.isoformat(), "family": family, "from": None, "to": CANDIDATE,
                          "reason": "added", "config_version": None})
        self.records[family] = r

    def start_validating(self, family: str, gate_passed: bool, holdout_status: str, start_equity: float,
                         date: dt.date, config_version: Optional[int] = None) -> Optional[Dict]:
        r = self.get(family)
        if r.state != CANDIDATE:
            raise RosterError(f"{family} is {r.state}, not a candidate")
        if not gate_passed:
            return None
        if holdout_status not in ("pass", "inconclusive"):
            return None
        r.inconclusive = holdout_status == "inconclusive"
        r.peak, r.curve, r.sessions = start_equity, [start_equity], 0
        reason = "gate passed; hidden period " + holdout_status
        return self._move(r, VALIDATING, date, reason, config_version)

    # ------------------------------------------------------------ each session
    def observe(self, family: str, date: dt.date, equity: float, drawdown_limit: float,
                no_fill: bool = False, position_changes: int = 0,
                config_version: Optional[int] = None) -> List[Dict]:
        """Update one strategy with the session's result. Returns the transitions that happened."""
        r = self.get(family)
        if r.state in (CANDIDATE, RETIRED):
            return []
        r.sessions += 1
        r.curve.append(equity)
        r.peak = max(r.peak, equity)
        r.drawdown = 1.0 - equity / r.peak
        if no_fill:
            r.no_fill_days += 1
        events: List[Dict] = []

        if not r.expected.eligible(drawdown_limit) or r.drawdown > drawdown_limit:
            why = ("fails the current drawdown limit on its backtest or hidden-period record"
                   if not r.expected.eligible(drawdown_limit)
                   else f"live drop of {r.drawdown:.0%} exceeds the {drawdown_limit:.0%} limit")
            events.append(self._move(r, RETIRED, date, why, config_version))
            return events

        mdd = max(r.expected.backtest_mdd, 1e-9)
        breach = r.drawdown >= mdd
        r.yellow = r.drawdown >= YELLOW * mdd
        pct_breach = (r.sessions >= PERCENTILE_START and len(r.curve) > 20
                      and r.curve[-1] / r.curve[-21] - 1.0 < r.expected.rolling20_p5)
        r.pause_streak = r.pause_streak + 1 if breach else 0
        r.percentile_streak = r.percentile_streak + 1 if pct_breach else 0
        hit = breach or pct_breach
        r.in_range_streak = 0 if hit else r.in_range_streak + 1

        if r.state in (VALIDATING, ACTIVE) and (r.pause_streak >= PAUSE_DAYS or r.percentile_streak >= PAUSE_DAYS):
            why = (f"live drop reached its backtest worst ({mdd:.0%}) for {PAUSE_DAYS} days in a row"
                   if r.pause_streak >= PAUSE_DAYS else
                   f"20-session returns were below the backtest's worst 5% for {PAUSE_DAYS} days in a row")
            events.append(self._move(r, PAUSED, date, why, config_version))
            return events

        if r.state == VALIDATING:
            need = PROMOTE_SESSIONS_INCONCLUSIVE if r.inconclusive else PROMOTE_SESSIONS
            changes_ok = (not r.inconclusive) or position_changes >= PROMOTE_CHANGES_INCONCLUSIVE
            fills_ok = r.no_fill_days <= MAX_NO_FILL_DAYS or r.reviewed
            if r.in_range_streak >= need and changes_ok and fills_ok:
                events.append(self._move(r, ACTIVE, date,
                                         f"{r.in_range_streak} consecutive in-range sessions", config_version))
        return events

    # ------------------------------------------------------------ owner actions
    def confirm_resume(self, family: str, date: dt.date, equity: float, drawdown_limit: float,
                       config_version: Optional[int] = None) -> Dict:
        r = self.get(family)
        if r.state != PAUSED:
            raise RosterError(f"{family} is not paused")
        if not r.back_in_range:
            raise RosterError(f"{family} is not back in its expected range yet")
        if not r.expected.eligible(drawdown_limit):
            raise RosterError(f"{family} no longer meets the drawdown limit")
        r.peak = equity  # the live peak restarts, so a recovered strategy is not paused again at once
        r.drawdown, r.in_range_streak = 0.0, 0
        return self._move(r, ACTIVE, date, "owner confirmed resume", config_version)

    def mark_reviewed(self, family: str) -> None:
        """Owner has reviewed a run of no-fill days, so promotion may continue."""
        self.get(family).reviewed = True

    def apply_limit(self, drawdown_limit: float, date: dt.date, config_version: Optional[int] = None) -> List[Dict]:
        """Tightening the drawdown limit retires every strategy that no longer qualifies."""
        out = []
        for r in self.records.values():
            if r.state not in (RETIRED,) and not r.expected.eligible(drawdown_limit):
                out.append(self._move(r, RETIRED, date, f"drawdown limit tightened to {drawdown_limit:.0%}",
                                      config_version))
        return out

    def reinstate(self, family: str, drawdown_limit: float, date: dt.date,
                  config_version: Optional[int] = None) -> Optional[Dict]:
        """After a loosening: a retired strategy that qualifies again goes back to candidate.
        It must pass its checks again before returning to validation."""
        r = self.get(family)
        if r.state != RETIRED or not r.expected.eligible(drawdown_limit):
            return None
        r.sessions, r.curve, r.peak, r.drawdown = 0, [], 0.0, 0.0
        r.pause_streak = r.percentile_streak = r.in_range_streak = r.no_fill_days = 0
        r.reviewed = False
        return self._move(r, CANDIDATE, date, "rule loosened and stored record qualifies", config_version)

    # ------------------------------------------------------------ display
    def display_status(self, family: str) -> str:
        r = self.get(family)
        if r.state == RETIRED:
            return "retired"
        if r.state == PAUSED:
            return "paused"
        if r.state == CANDIDATE:
            return "candidate"
        if r.sessions < PERCENTILE_START:
            return "too_early"
        return "rougher" if r.yellow else "working"
