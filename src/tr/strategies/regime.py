"""Market-conditions (regime) filter for S2 and S3 (FORMULAS 3.3)."""
from __future__ import annotations

from .. import formulas as f
from ..harness.view import View

SMA_DAYS = 200
VOL_DAYS = 20
RISK_OFF_VOL = 0.30   # [DEFAULT]
RISK_ON_VOL = 0.25


class Regime:
    """Starts risk-off. Turns off when SPY < SMA200 or vol > 30%; on only when SPY > SMA200
    and vol < 25%; otherwise keeps its state. Missing or undefined data means risk-off."""

    def __init__(self, ticker: str = "SPY"):
        self.ticker = ticker
        self.risk_on = False

    def update(self, view: View) -> bool:
        t = self.ticker
        if not view.has_today(t):
            self.risk_on = False
            return False
        sma = view.sma_last(t, SMA_DAYS)
        window = view.tr_window(t, VOL_DAYS + 1)
        if sma is None or window is None:
            self.risk_on = False
            return False
        close = view.tr_last(t)
        vol = f.realized_vol(window, VOL_DAYS)[-1]
        if close < sma or vol > RISK_OFF_VOL:
            self.risk_on = False
        elif close > sma and vol < RISK_ON_VOL:
            self.risk_on = True
        return self.risk_on
