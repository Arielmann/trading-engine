"""Promotion gate tests (spec B6, FORMULAS 11)."""
import datetime as dt
import random
import unittest

from datakit import CAL
from tr import formulas as f
from tr.harness.backtest import Result
from tr.harness import gate

DATES = CAL.sessions(dt.date(2015, 1, 2), dt.date(2024, 12, 31))
N = len(DATES)


def noise(seed=7):
    rng = random.Random(seed)
    z = [rng.gauss(0, 1) for _ in range(N - 1)]
    m = sum(z) / len(z)
    sd = (sum((x - m) ** 2 for x in z) / (len(z) - 1)) ** 0.5
    return [(x - m) / sd for x in z]


Z = noise()


def result(mu, sigma, changes=40, z=Z):
    eq = [10_000.0]
    for x in z:
        eq.append(eq[-1] * (1 + mu + sigma * x))
    return Result(list(DATES), eq, [], changes, {})


CASH = Result(list(DATES), [10_000.0] * N, [], 0, {})  # flat cash: excess return = return
SPY = result(0.0004, 0.010)


class Gate(unittest.TestCase):
    def test_strong_strategy_passes(self):
        good = result(0.0008, 0.010)
        v = gate.evaluate(good, result(0.00075, 0.010), SPY, CASH, 21, 0.60)
        self.assertTrue(v.passed, v.failures())

    def test_drawdown_limit(self):
        good = result(0.0008, 0.010)
        v = gate.evaluate(good, good, SPY, CASH, 21, 0.05)
        self.assertFalse(v.passed)
        self.assertTrue(any("largest drop" in x for x in v.failures()))

    def test_too_few_changes(self):
        good = result(0.0008, 0.010, changes=10)
        v = gate.evaluate(good, good, SPY, CASH, 21, 0.60)
        self.assertEqual([c.name for c in v.criteria if not c.passed], ["changes"])

    def test_ninety_percent_branch_needs_much_smaller_drop(self):
        calm = result(0.95 * 0.0004 * 0.5, 0.005)   # Sharpe 95% of SPY's, about half the drop
        wild = result(0.95 * 0.0004, 0.010)         # Sharpe 95% of SPY's, similar drop
        sr = lambda r: f.annualized_sharpe(f.daily_returns(r.equity))
        self.assertAlmostEqual(sr(calm) / sr(SPY), 0.95, delta=0.01)
        self.assertLessEqual(f.max_drawdown(calm.equity), 0.7 * f.max_drawdown(SPY.equity))
        ret = lambda v: next(c for c in v.criteria if c.name == "return")
        self.assertTrue(ret(gate.evaluate(calm, calm, SPY, CASH, 2, 0.6)).passed)
        self.assertFalse(ret(gate.evaluate(wild, wild, SPY, CASH, 2, 0.6)).passed)

    def test_negative_index_sharpe_has_no_ninety_percent_branch(self):
        bad_spy = result(-0.0004, 0.010)
        worse = result(-0.0004 * 0.5 * 1.05, 0.005)  # 105% of a negative Sharpe = lower
        ret = next(c for c in gate.evaluate(worse, worse, bad_spy, CASH, 2, 0.6).criteria if c.name == "return")
        self.assertFalse(ret.passed)

    def test_double_costs_reported_separately(self):
        good = result(0.0008, 0.010)
        weak = result(0.0001, 0.010)
        v = gate.evaluate(good, weak, SPY, CASH, 21, 0.60)
        self.assertEqual([c.name for c in v.criteria if not c.passed], ["At double costs: return"])

    def test_more_trials_raise_the_luck_bar(self):
        modest = result(0.0005, 0.010)
        luck = lambda n: next(c for c in gate.evaluate(modest, modest, SPY, CASH, n, 0.6).criteria if c.name == "luck")
        self.assertTrue(luck(2).passed)
        self.assertFalse(luck(5000).passed)

    def test_flat_strategy_is_undefined_and_fails(self):
        flat = Result(list(DATES), [10_000.0] * N, [], 40, {})
        v = gate.evaluate(flat, flat, SPY, CASH, 21, 0.6)
        self.assertFalse(v.passed)
        self.assertTrue(any("undefined" in x for x in v.failures()))

    def test_mismatched_dates_rejected(self):
        short = Result(list(DATES[:-1]), SPY.equity[:-1], [], 40, {})
        with self.assertRaises(ValueError):
            gate.evaluate(short, short, SPY, CASH, 21, 0.6)
