"""Portfolio assembly tests (spec B4, B5)."""
import unittest

from tr import portfolio as P
from tr.strategies import specs as S


class Portfolio(unittest.TestCase):
    def test_combine_only_members(self):
        by = {"S1": {"SPY": 9, "SHV": 100}, "S2": {"SPY": 5, "GLD": 7}, "S3": {"QQQ": 3}}
        self.assertEqual(P.combine(by, ["S1", "S2"]), {"GLD": 7, "SHV": 100, "SPY": 14})
        self.assertEqual(P.combine(by, []), {})

    def test_net_orders_ignore_cash_parking(self):
        prev = {"SPY": 10, "SHV": 100}
        new = {"SPY": 4, "QQQ": 6, "SHV": 150}
        self.assertEqual(P.net_orders(prev, new), [("buy", "QQQ", 6), ("sell", "SPY", 6)])
        self.assertIn(("buy", "SHV", 50), P.net_orders(prev, new, include_cash_proxy=True))

    def test_same_ticker_in_two_sleeves_nets_out(self):
        # S1 sells 10 SPY while S3 buys 10 SPY: no net order, though both ledgers book trades.
        self.assertEqual(P.net_orders({"SPY": 10}, {"SPY": 10}), [])

    def test_trim_entry(self):
        self.assertEqual(P.trim_entry(0.0, 100, 100.0, 50_000.0), (100, 0))      # $10k of $17.5k room
        self.assertEqual(P.trim_entry(10_000.0, 100, 100.0, 50_000.0), (75, 25))  # room for 75 shares
        self.assertEqual(P.trim_entry(20_000.0, 10, 100.0, 50_000.0), (0, 10))    # already over the cap

    def test_cap_violations_exempt_the_cash_proxy(self):
        prices = {"SPY": 100.0, "SHV": 100.0}
        self.assertEqual(P.cap_violations({"SPY": 200, "SHV": 900}, prices, 50_000.0), ["SPY"])
        self.assertEqual(P.cap_violations({"SPY": 100, "SHV": 900}, prices, 50_000.0), [])

    def test_default_strategies_can_never_reach_the_cap(self):
        """The biggest slot any strategy holds is a third of its sleeve, so no ticker can exceed
        a third of the account even if one strategy came to hold all of it (FORMULAS 7.1)."""
        slots = [S.TrendFollower.PARAMS["slot"], S.MonthlyWinners.PARAMS["slot"], S.DipBuyer.PARAMS["size"]]
        self.assertAlmostEqual(P.max_ticker_exposure(slots), 1 / 3, delta=1e-12)
        self.assertLess(P.max_ticker_exposure(slots), P.POSITION_CAP)

    def test_contributions_pass_through(self):
        c = P.strategy_contributions({"S1": 100.0, "S2": 100.0}, {"S1": 110.0, "S2": 95.0})
        self.assertAlmostEqual(c["total_points"], 0.025, delta=1e-12)
