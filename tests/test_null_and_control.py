"""The gate's no-edge tests and planted-edge positive control (spec B13, FORMULAS 12).

Series cover about 16 years, like the real backtest window. Default runs are sized to stay
fast; set RUN_SLOW=1 for the full acceptance version (1,000 series each), to run once
before stage 4 sign-off.
"""
import datetime as dt
import math
import os
import random
import unittest

from datakit import CAL
from stats_helpers import upper_bound
from tr.harness.backtest import Result
from tr.harness import gate

SLOW = os.environ.get("RUN_SLOW") == "1"
N = 1000 if SLOW else 60
DATES = CAL.sessions(dt.date(2008, 1, 2), dt.date(2023, 12, 29))
CASH = Result(list(DATES), [10_000.0] * len(DATES), [], 0, {})
INDEX_MU = 0.0003  # daily: about 0.5 annual Sharpe at 1% daily volatility


def t_draw(rng, nu=5.0):
    z = rng.gauss(0.0, 1.0)
    return z / math.sqrt(rng.gammavariate(nu / 2, 2.0) / nu) * math.sqrt((nu - 2) / nu)


def series(rng, mu, sigma=0.010):
    eq = [10_000.0]
    for _ in DATES[1:]:
        eq.append(eq[-1] * (1 + mu + sigma * t_draw(rng)))
    return Result(list(DATES), eq, [], 40, {})


def pass_count(n, mu_candidate, seed):
    rng = random.Random(seed)
    passed = 0
    for _ in range(n):
        spy = series(rng, INDEX_MU)
        cand = series(rng, mu_candidate)
        costly = Result(cand.dates, [e * (1 - 0.00002) ** i for i, e in enumerate(cand.equity)], [], 40, {})
        passed += gate.evaluate(cand, costly, spy, CASH, 21, 0.30).passed
    return passed


class NullAndControl(unittest.TestCase):
    def test_no_edge_does_not_pass(self):
        """Random fat-tailed returns with zero expected excess return."""
        k = pass_count(N, 0.0, seed=31)
        if SLOW:
            self.assertLess(upper_bound(k, N), 0.05, f"{k} of {N} passed")
        else:
            self.assertLess(k / N, 0.05, f"{k} of {N} passed")

    def test_index_lookalike_rarely_passes(self):
        """Known limitation (FORMULAS 12): a strategy exactly as good as the index passes about
        7% of the time, by beating it in-sample by luck. This guards against it getting worse."""
        k = pass_count(N, INDEX_MU, seed=21)
        self.assertLess(k / N, 0.12, f"{k} of {N} passed")

    def test_planted_edge_usually_passes(self):
        """A clear edge (about 1.5 annual Sharpe against the index's 0.5) must be recognized."""
        k = pass_count(N, 0.00095, seed=32)
        self.assertGreaterEqual(k / N, 0.80, f"only {k} of {N} passed")

    def test_upper_bound_helper(self):
        self.assertAlmostEqual(upper_bound(0, 1000), 1 - 0.05 ** (1 / 1000), delta=1e-6)
        self.assertGreater(upper_bound(3, 100), 0.03)
