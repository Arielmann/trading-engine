"""Small helpers to build clean synthetic histories for tests."""
import datetime as dt

from tr.data.calendar import Calendar
from tr.data.model import Bar, History

CAL = Calendar()
RUN_AT = dt.datetime(2026, 3, 3, 3, 0, tzinfo=dt.timezone.utc)  # processes Monday 2 March 2026


def clean(ticker="SPY", start=dt.date(2026, 1, 2), end=dt.date(2026, 3, 2), base=100.0, step=0.1):
    bars = []
    for i, d in enumerate(CAL.sessions(start, end)):
        c = base + i * step
        bars.append(Bar(d, c - 0.05, c + 0.5, c - 0.5, c, 1_000_000))
    return History(ticker, bars)


def wavy(ticker, start=dt.date(2025, 1, 2), end=dt.date(2026, 3, 2), base=100.0, amp=8.0,
         period=40, drift=0.02):
    """Deterministic up-and-down prices so simple strategies trade."""
    import math
    bars = []
    for i, d in enumerate(CAL.sessions(start, end)):
        c = base + drift * i + amp * math.sin(2 * math.pi * i / period)
        o = c - 0.3 * math.cos(i)
        bars.append(Bar(d, o, max(o, c) + 0.6, min(o, c) - 0.6, c, 1_000_000))
    return History(ticker, bars)


def universe(start=dt.date(2025, 1, 2), end=dt.date(2026, 3, 2)):
    return {"SPY": wavy("SPY", start, end), "QQQ": wavy("QQQ", start, end, base=50, amp=5, period=33),
            "SHV": wavy("SHV", start, end, base=110, amp=0.0, drift=0.004)}


def from_closes(ticker, closes, start=dt.date(2025, 1, 2)):
    """A history whose session i has close closes[i] (open = previous close)."""
    sessions = []
    d = start
    while len(sessions) < len(closes):
        if CAL.is_session(d):
            sessions.append(d)
        d += dt.timedelta(days=1)
    bars, prev = [], closes[0]
    for d, c in zip(sessions, closes):
        o = prev
        bars.append(Bar(d, o, max(o, c) * 1.001, min(o, c) * 0.999, c, 1_000_000))
        prev = c
    return History(ticker, bars)


def big_universe(start=dt.date(2023, 1, 3), end=dt.date(2026, 3, 2)):
    specs = {"SPY": (100, 6, 50, 0.05), "QQQ": (80, 7, 37, 0.06), "IWM": (60, 5, 29, 0.02),
             "EFA": (70, 3, 61, 0.03), "TLT": (90, 4, 45, -0.01), "GLD": (150, 6, 53, 0.08)}
    out = {t: wavy(t, start, end, base=b, amp=a, period=p, drift=dr) for t, (b, a, p, dr) in specs.items()}
    out["SHV"] = wavy("SHV", start, end, base=110, amp=0.0, drift=0.004)
    return out
