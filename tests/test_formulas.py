"""Golden fixtures for docs/FORMULAS.md. Expected values are worked by hand in the doc."""
import math
import unittest

from tr import formulas as f

TOL = 1e-9


class Indicators(unittest.TestCase):
    def test_sma_example(self):  # FORMULAS 2.1
        self.assertEqual(f.sma([1, 2, 3, 4, 5], 3), [None, None, 2.0, 3.0, 4.0])

    def test_sma_rejects_bad_window(self):
        with self.assertRaises(ValueError):
            f.sma([1, 2], 0)

    def test_rsi_wilder_example(self):  # FORMULAS 2.2 table
        out = f.rsi_wilder([10, 11, 10.5, 11.5, 11], 2)
        self.assertEqual(out[:2], [None, None])
        self.assertAlmostEqual(out[2], 100 - 100 / 3, delta=TOL)
        self.assertAlmostEqual(out[3], 100 - 100 / 7, delta=TOL)
        self.assertAlmostEqual(out[4], 100 - 100 / 2.2, delta=TOL)

    def test_rsi_flat_and_rising(self):
        self.assertEqual(f.rsi_wilder([5, 5, 5, 5], 2)[2:], [50.0, 50.0])
        self.assertEqual(f.rsi_wilder([1, 2, 3, 4], 2)[2:], [100.0, 100.0])

    def test_rsi_warmup(self):
        self.assertFalse(f.rsi_signal_ready(21, 2))
        self.assertTrue(f.rsi_signal_ready(22, 2))

    def test_realized_vol_example(self):  # FORMULAS 2.3
        r = [math.log(1.1), math.log(0.9), math.log(1.1)]
        m = sum(r) / 3
        expected = math.sqrt(sum((x - m) ** 2 for x in r) / 2) * math.sqrt(252)
        out = f.realized_vol([100, 110, 99, 108.9], 3)
        self.assertEqual(out[:3], [None, None, None])
        self.assertAlmostEqual(out[3], expected, delta=TOL)
        self.assertAlmostEqual(out[3], 1.8392, delta=1e-4)

    def test_momentum_example(self):  # FORMULAS 2.4
        closes = [80.0] + [90.0] * 230 + [100.0] + [110.0] * 21
        t = len(closes) - 1  # t = 252
        self.assertEqual(t, 252)
        self.assertAlmostEqual(f.momentum_return(closes, t), 0.25, delta=TOL)
        self.assertIsNone(f.momentum_return(closes, 251))


class Performance(unittest.TestCase):
    def test_excess_sharpe_example(self):  # FORMULAS 5.2
        self.assertAlmostEqual(f.annualized_sharpe([0.01, 0.02, 0.03]), 2 * math.sqrt(252), delta=1e-9)

    def test_sharpe_undefined_cases(self):
        self.assertIsNone(f.annualized_sharpe([0.01]))
        self.assertIsNone(f.annualized_sharpe([0.0, 0.0, 0.0]))  # zero volatility

    def test_max_drawdown_example(self):  # FORMULAS 5.3
        self.assertAlmostEqual(f.max_drawdown([100, 120, 90, 130, 65]), 0.5, delta=TOL)
        self.assertEqual(f.max_drawdown([1, 2, 3]), 0.0)

    def test_daily_and_excess_returns(self):
        self.assertEqual(f.daily_returns([100, 110, 99]), [0.10000000000000009, -0.09999999999999998])
        with self.assertRaises(ValueError):
            f.excess_returns([0.1], [0.1, 0.2])


    def test_contribution_example(self):  # FORMULAS 5.4
        start = {"S1": 20000.0, "S2": 20000.0, "S3": 10000.0}
        end = {"S1": 20400.0, "S2": 19850.0, "S3": 10050.0}
        c = f.contributions(start, end, scale_to=20000.0)
        by = c["by_strategy"]
        self.assertAlmostEqual(c["total_dollars"], 300.0, delta=1e-9)
        self.assertAlmostEqual(c["total_points"], 0.006, delta=1e-12)
        self.assertAlmostEqual(by["S1"]["points"], 0.008, delta=1e-12)
        self.assertAlmostEqual(by["S2"]["points"], -0.003, delta=1e-12)
        self.assertAlmostEqual(by["S3"]["points"], 0.001, delta=1e-12)
        self.assertAlmostEqual(by["S1"]["scaled_dollars"], 160.0, delta=1e-9)
        self.assertAlmostEqual(by["S2"]["scaled_dollars"], -60.0, delta=1e-9)
        self.assertAlmostEqual(c["total_scaled_dollars"], 120.0, delta=1e-9)
        self.assertNotIn("share", str(c))  # no share-of-total-gain field

    def test_contribution_points_add_up(self):
        start = {"A": 1000.0, "B": 3000.0}
        end = {"A": 900.0, "B": 3150.0}
        c = f.contributions(start, end)
        total = sum(r["points"] for r in c["by_strategy"].values())
        self.assertAlmostEqual(total, c["total_points"], delta=1e-12)

    def test_contribution_rejects_mismatch(self):
        with self.assertRaises(ValueError):
            f.contributions({"A": 1.0}, {"B": 1.0})


    def test_trade_stats_example(self):  # FORMULAS 5.5
        st = f.trade_stats([-50, -40, -30, -60, -20, -50, 300, 120, -40, 80])
        self.assertEqual(st["trades"], 10)
        self.assertAlmostEqual(st["win_rate"], 0.3, delta=TOL)
        self.assertAlmostEqual(st["avg_win"], 500 / 3, delta=1e-9)
        self.assertAlmostEqual(st["avg_loss"], -290 / 7, delta=1e-9)
        self.assertAlmostEqual(st["payoff_ratio"], (500 / 3) / (290 / 7), delta=1e-9)
        self.assertAlmostEqual(st["payoff_ratio"], 4.02, delta=0.01)
        self.assertAlmostEqual(st["profit_factor"], 500 / 290, delta=1e-9)
        self.assertAlmostEqual(st["expectancy"], 21.0, delta=1e-9)
        self.assertAlmostEqual(st["total_without_best"], -90.0, delta=1e-9)
        self.assertAlmostEqual(st["top3_share_of_gross_profit"], 1.0, delta=TOL)
        self.assertTrue(st["too_few_to_judge"])

    def test_trade_stats_edge_cases(self):
        st = f.trade_stats([])
        self.assertIsNone(st["win_rate"])
        self.assertIsNone(st["expectancy"])
        only_wins = f.trade_stats([10.0, 20.0])
        self.assertIsNone(only_wins["profit_factor"])
        self.assertIsNone(only_wins["payoff_ratio"])
        self.assertEqual(f.trade_stats([0.0, 5.0])["win_rate"], 0.5)  # zero is not a win

    def test_trade_pnl(self):
        self.assertAlmostEqual(f.trade_pnl(100.0, 110.0, 10, dividends=5.0, commissions=1.0), 104.0, delta=TOL)


class DeflatedSharpe(unittest.TestCase):
    def test_expected_max_sharpe_example(self):  # FORMULAS 6.3 arithmetic check
        sr_star = f.expected_max_sharpe(20, 1 / 2500)
        self.assertAlmostEqual(sr_star, 0.0380, delta=1e-4)
        self.assertAlmostEqual(sr_star * math.sqrt(252), 0.60, delta=0.01)

    def test_single_trial_has_zero_benchmark(self):
        self.assertEqual(f.expected_max_sharpe(1, 0.01), 0.0)

    def test_psr_matches_hand_assembly(self):
        sr, sr_star, t_obs, g3, g4 = 0.05, 0.02, 1000, -0.5, 6.0
        z = (sr - sr_star) * math.sqrt(t_obs - 1) / math.sqrt(1 - g3 * sr + (g4 - 1) / 4 * sr * sr)
        expected = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        self.assertAlmostEqual(f.probabilistic_sharpe(sr, sr_star, t_obs, g3, g4), expected, delta=TOL)

    def test_psr_is_half_at_benchmark(self):
        self.assertAlmostEqual(f.probabilistic_sharpe(0.03, 0.03, 500, 0.0, 3.0), 0.5, delta=TOL)

    def test_normal_moments(self):
        g3, g4 = f.skew_kurtosis([-1.0, 1.0, -1.0, 1.0])
        self.assertAlmostEqual(g3, 0.0, delta=TOL)
        self.assertAlmostEqual(g4, 1.0, delta=TOL)  # two-point distribution has kurtosis 1

    def test_variance_default(self):
        self.assertEqual(f.sharpe_variance_default(2500), 1 / 2500)
        self.assertEqual(f.sharpe_variance_default(2500, [0.03] * 4), 1 / 2500)
        self.assertEqual(f.sharpe_variance_default(2500, [0.03] * 5), 1 / 2500)  # zero spread -> floor
        self.assertAlmostEqual(f.sharpe_variance_default(100, [0.0, 0.2, 0.0, 0.2, 0.0]), 0.012, delta=TOL)

    def test_more_trials_lower_dsr(self):
        excess = [0.01 if i % 2 else -0.0094 for i in range(1000)]  # small edge, daily SR ~0.03
        few, many = f.deflated_sharpe(excess, 2), f.deflated_sharpe(excess, 200)
        self.assertGreater(few, 0.5)
        self.assertLess(many, 0.1)
        self.assertGreater(few, many)

    def test_dsr_undefined_on_flat_series(self):
        self.assertIsNone(f.deflated_sharpe([0.0] * 50, 20))


class Execution(unittest.TestCase):
    def test_s1_worked_example(self):  # FORMULAS 4.2
        price = f.buy_price(500.0)
        self.assertAlmostEqual(price, 500.25, delta=TOL)
        shares = f.whole_shares(5000.0, price)
        self.assertEqual(shares, 9)
        self.assertAlmostEqual(5000.0 - shares * price, 497.75, delta=1e-6)

    def test_sell_price(self):
        self.assertAlmostEqual(f.sell_price(100.0), 99.95, delta=TOL)

    def test_stop_intraday_touch(self):  # FORMULAS 4.6
        level = f.stop_level(100.0, 0.10)
        self.assertAlmostEqual(level, 90.0, delta=TOL)
        self.assertAlmostEqual(f.stop_fill(level, session_open=95.0, session_low=89.0), 90.0 * 0.9995, delta=TOL)

    def test_stop_gap_down_fills_at_open(self):
        self.assertAlmostEqual(f.stop_fill(90.0, session_open=85.0, session_low=82.0), 85.0 * 0.9995, delta=TOL)

    def test_stop_not_triggered(self):
        self.assertIsNone(f.stop_fill(90.0, session_open=95.0, session_low=90.01))


if __name__ == "__main__":
    unittest.main()
