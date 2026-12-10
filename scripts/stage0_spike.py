"""Stage 0 spike: run once on a GitHub runner (or any machine with internet).

It answers the questions the offline build could not:
1. Does yfinance work from here, for every ticker we need?
2. Does our hand-built exchange calendar match real trading days exactly (2007 onward)?
3. Is yfinance's `Close` split-adjusted but not dividend-adjusted, as assumed?
4. It saves real-format sample data under fixtures/ for contract tests.

Usage:  pip install yfinance  &&  PYTHONPATH=src python3 scripts/stage0_spike.py
Exit code 0 means every check passed.
"""
import datetime as dt
import json
import pathlib
import sys

from tr.data.calendar import Calendar
from tr.data.gate import check_against_provider_adjusted
from tr.data.model import Bar, History

TICKERS = ["SPY", "QQQ", "IWM", "EFA", "TLT", "GLD", "SHV"]
START = dt.date(2007, 1, 3)
FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures"


def main() -> int:
    try:
        import yfinance
    except ImportError:
        print("Install yfinance first: pip install yfinance")
        return 2
    cal = Calendar()
    end = dt.date.today() - dt.timedelta(days=1)
    failures = 0
    FIXTURES.mkdir(exist_ok=True)
    for t in TICKERS:
        print(f"\n== {t}")
        try:
            df = yfinance.Ticker(t).history(start=START.isoformat(), end=dt.date.today().isoformat(),
                                            auto_adjust=False, actions=True, timeout=60, raise_errors=True)
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL download: {exc!r}")
            failures += 1
            continue
        dates = [ts.date() for ts in df.index]
        first = dates[0]
        expected = cal.sessions(first, min(end, dates[-1]))
        missing = sorted(set(expected) - set(dates))
        extra = sorted(set(dates) - set(expected))
        print(f"rows {len(df)} from {first} to {dates[-1]}")
        print(f"calendar: {len(missing)} expected days missing, {len(extra)} unexpected days present")
        for d in (missing + extra)[:10]:
            print(f"   {d}  {cal.closed_reason(d) or 'session per our calendar'}")
        if missing or extra:
            failures += 1
        bars = [Bar(ts.date(), float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"]),
                    float(r["Volume"])) for ts, r in df.iterrows()]
        divs = {ts.date(): float(v) for ts, v in df["Dividends"].items() if v}
        h = History(t, bars, divs)
        mismatches = check_against_provider_adjusted(h, [float(x) for x in df["Adj Close"]], tolerance=0.002)
        print(f"dividend convention: {len(mismatches)} days where our total return and Yahoo's adjusted close disagree by more than 0.2%")
        for d in mismatches[:5]:
            print(f"   {d}")
        if len(mismatches) > 5:
            failures += 1
        tail = df.tail(60).reset_index()
        tail["Date"] = tail["Date"].astype(str)
        (FIXTURES / f"{t}.json").write_text(json.dumps(tail.to_dict(orient="records"), indent=1, default=str))
    print("\nALL CHECKS PASSED" if not failures else f"\n{failures} CHECK(S) FAILED: paste this output back to Claude")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
