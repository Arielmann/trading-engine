"""Synthetic market generator tests, and whole-system checks on realistic data (FORMULAS 12)."""
import datetime as dt
import os
import unittest

from datakit import CAL
from tr import synthetic as syn
from tr.data import gate as data_gate
from tr.data.series import data_hash
from tr.harness import gate
from tr.harness.backtest import buy_and_hold, run
from tr.harness.leaks import find_leaks
from tr.strategies import specs as S

SLOW = os.environ.get("RUN_SLOW") == "1"


def span(h):
    return h["SPY"].bars[0].date, h["SPY"].bars[-1].date


class Generator(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(data_hash(syn.generate(3)), data_hash(syn.generate(3)))
        self.assertNotEqual(data_hash(syn.generate(3)), data_hash(syn.generate(4)))

    def test_realism_properties(self):
        for seed in range(3):
            rep = syn.realism_report(syn.generate(seed))
            with self.subTest(seed=seed, report=rep):
                self.assertGreater(rep["squared_return_autocorrelation"], 0.05)  # volatility clusters
                self.assertGreater(rep["excess_kurtosis"], 1.0)                   # fat tails
                self.assertGreater(rep["spy_qqq_correlation"], 0.6)               # correlated tickers
                self.assertGreater(rep["mean_overnight_gap"], 0.001)              # overnight gaps
                self.assertGreater(rep["spy_max_drawdown"], 0.25)                 # includes a crash
                self.assertAlmostEqual(rep["spy_dividends_per_year"], 4, delta=0.3)
                self.assertAlmostEqual(rep["shv_dividends_per_year"], 12, delta=0.3)

    def test_null_has_no_volatility_clustering(self):
        rep = syn.realism_report(syn.generate(5, scenario="null"))
        self.assertLess(abs(rep["squared_return_autocorrelation"]), 0.05)
        self.assertGreater(rep["excess_kurtosis"], 0.5)

    def test_split_is_recorded(self):
        self.assertEqual(list(syn.generate(0)["IWM"].splits.values()), [2.0])

    def test_generated_data_passes_the_data_gate(self):
        h = syn.generate(2)
        now = CAL.close_utc(span(h)[1]) + dt.timedelta(hours=6)
        rep = data_gate.check(h, CAL, now)
        self.assertEqual(rep.blocked, [], {t: r.problems for t, r in rep.tickers.items()})


class WholeSystemOnRealisticData(unittest.TestCase):
    def test_no_leaks(self):
        h = syn.generate(1)
        start, end = span(h)
        probes = [CAL.sessions(start, end)[i] for i in (400, 900, 1500)]
        for fam in ("S1", "S2", "S3"):
            with self.subTest(fam):
                self.assertEqual(find_leaks(lambda _h, fam=fam: S.make(fam, CAL), h, CAL, start, end, probes), [])

    def test_backtest_does_not_apply_splits_twice(self):
        h = syn.generate(0)
        start, end = span(h)
        res = buy_and_hold("IWM", h, CAL, start, end, 10_000.0)
        split_day = next(iter(h["IWM"].splits))
        i = res.dates.index(split_day)
        self.assertLess(abs(res.equity[i] / res.equity[i - 1] - 1), 0.15)  # no doubling on the split

    def test_strategies_never_pass_on_no_edge_markets(self):
        seeds = range(1000) if SLOW else range(8)
        passes = 0
        for seed in seeds:
            h = syn.generate(seed, years=6, scenario="null")
            start, end = span(h)
            spy = buy_and_hold("SPY", h, CAL, start, end, 20_000.0)
            cash = buy_and_hold("SHV", h, CAL, start, end, 20_000.0)
            for fam in ("S1", "S2", "S3"):
                r = run(S.make(fam, CAL), h, CAL, start, end, 20_000.0)
                r2 = run(S.make(fam, CAL), h, CAL, start, end, 20_000.0, slippage_bps=10)
                passes += gate.evaluate(r, r2, spy, cash, 21, 0.30).passed
        n = len(seeds) * 3
        if SLOW:
            from stats_helpers import upper_bound
            self.assertLess(upper_bound(passes, n), 0.05, f"{passes} of {n}")
        else:
            self.assertEqual(passes, 0, f"{passes} of {n} strategy runs passed on no-edge data")
