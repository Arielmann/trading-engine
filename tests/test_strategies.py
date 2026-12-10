"""Strategy and regime filter tests (spec B4, FORMULAS 3)."""
import datetime as dt
import unittest

from datakit import CAL, big_universe, from_closes
from tr import formulas as f
from tr.harness.backtest import run
from tr.harness.leaks import find_leaks
from tr.harness.ledger import Position, SleeveState
from tr.harness.view import Prepared
from tr.strategies import specs as S
from tr.strategies.regime import Regime


def steady(n, start=100.0, step=0.1, wiggle=0.003):
    """Rising prices with tiny alternating moves (low volatility)."""
    return [start + step * i + (wiggle * start if i % 2 else 0.0) for i in range(n)]


def view_at(hist, i):
    prep = Prepared(hist)
    return prep.view(next(iter(hist.values())).bars[i].date)


def state(positions=None, stops=None, equity=10_000.0):
    return SleeveState(equity, 0.0, positions or {}, stops or {})


def pos(t, entry):
    return Position(t, 10, 100.0, entry)


class RegimeFilter(unittest.TestCase):
    def test_starts_off_and_needs_history(self):
        h = {"SPY": from_closes("SPY", steady(150))}
        self.assertFalse(Regime().update(view_at(h, 149)))

    def test_turns_on_in_calm_uptrend_and_off_below_average(self):
        closes = steady(230)
        closes += [closes[-1] * (0.97 ** k) for k in range(1, 15)]  # slide below the average
        h = {"SPY": from_closes("SPY", closes)}
        prep = Prepared(h)
        r = Regime()
        states = [r.update(prep.view(b.date)) for b in h["SPY"].bars]
        self.assertTrue(states[229])
        self.assertFalse(states[-1])

    def test_hysteresis_band_keeps_state(self):
        base = steady(230)
        level = base[-1]
        band = [level * (1.017 if k % 2 else 1.0) for k in range(25)]  # ~27% volatility, above average
        h = {"SPY": from_closes("SPY", base + band)}
        prep = Prepared(h)
        on, off = Regime(), Regime()
        for b in h["SPY"].bars[:230]:
            on.update(prep.view(b.date))
        self.assertTrue(on.risk_on)
        for b in h["SPY"].bars[230:]:
            on.update(prep.view(b.date))
        last = prep.view(h["SPY"].bars[-1].date)
        vol = f.realized_vol(last.tr_window("SPY", 21), 20)[-1]
        self.assertTrue(0.25 < vol < 0.30, vol)
        self.assertTrue(on.update(last))      # was on, stays on
        self.assertFalse(off.update(last))    # fresh filter starts off, stays off


class TrendFollower(unittest.TestCase):
    def setUp(self):
        self.h = {t: from_closes(t, steady(260)) for t in S.TrendFollower.UNIVERSE}

    def test_buys_each_slot_above_average(self):
        orders = S.TrendFollower().decide(view_at(self.h, 210), state())
        self.assertEqual(sorted(o.ticker for o in orders), sorted(S.TrendFollower.UNIVERSE))
        self.assertTrue(all(o.side == "buy" and o.target_value == 0.25 and o.stop_pct == 0.10 for o in orders))

    def test_no_signal_during_warm_up(self):
        self.assertEqual(S.TrendFollower().decide(view_at(self.h, 150), state()), [])

    def test_sells_below_average(self):
        closes = steady(230) + [80.0] * 5
        h = {"SPY": from_closes("SPY", closes)}
        orders = S.TrendFollower().decide(view_at(h, 232), state({"SPY": pos("SPY", h["SPY"].bars[100].date)}))
        self.assertEqual([(o.side, o.ticker, o.reason) for o in orders], [("sell", "SPY", "signal")])

    def test_re_entry_lock_after_stop(self):
        closes = steady(230) + [130.0, 80.0, 140.0]  # above, below, above
        h = {"SPY": from_closes("SPY", closes)}
        prep = Prepared(h)
        s1 = S.TrendFollower()
        stop_day = h["SPY"].bars[229].date
        st = state(stops={"SPY": stop_day})
        self.assertEqual(s1.decide(prep.view(h["SPY"].bars[229].date), st), [])   # stopped, still above
        self.assertEqual(s1.decide(prep.view(h["SPY"].bars[230].date), st), [])   # above, still locked
        self.assertEqual(s1.decide(prep.view(h["SPY"].bars[231].date), st), [])   # below: lock released
        buys = s1.decide(prep.view(h["SPY"].bars[232].date), st)                    # fresh cross
        self.assertEqual([o.ticker for o in buys], ["SPY"])


class MonthlyWinners(unittest.TestCase):
    def build(self, overrides=None):
        rates = {"EFA": 0.02, "GLD": 0.10, "IWM": 0.04, "QQQ": 0.08, "SPY": 0.06, "TLT": 0.06}
        h = {t: from_closes(t, steady(300, step=r)) for t, r in rates.items()}
        for t, closes in (overrides or {}).items():
            h[t] = from_closes(t, closes)
        return h

    def month_end_index(self, h):
        bars = h["SPY"].bars
        return max(i for i in range(270, 299) if S.is_month_end(CAL, bars[i].date))

    def test_rebalances_only_at_month_end(self):
        h = self.build()
        i = self.month_end_index(h)
        s2 = S.MonthlyWinners(CAL)
        prep = Prepared(h)
        for b in h["SPY"].bars[:i]:
            orders = s2.decide(prep.view(b.date), state())  # regime must see every session
            if b.date >= h["SPY"].bars[253].date:  # momentum needs 253 sessions
                self.assertEqual(bool(orders), S.is_month_end(CAL, b.date), b.date)
        orders = s2.decide(prep.view(h["SPY"].bars[i].date), state())
        # GLD fastest; QQQ next; SPY and TLT tie and SPY wins alphabetically... after "QQQ"
        self.assertEqual(sorted(o.ticker for o in orders), ["GLD", "QQQ", "SPY"])
        self.assertTrue(all(o.target_value == 1 / 3 for o in orders))

    def test_ranking_ties_are_alphabetical(self):
        h = self.build()
        ranking = S.MonthlyWinners(CAL).ranking(view_at(h, self.month_end_index(h)))
        self.assertEqual(ranking[:4], ["GLD", "QQQ", "SPY", "TLT"])

    def test_top_member_below_average_leaves_slot_empty(self):
        h = self.build()
        i = self.month_end_index(h)
        gld = steady(300, step=0.10)
        gld[i - 5:] = [50.0] * (300 - (i - 5))  # crashes in the skipped month: still ranked, but below average
        h = self.build({"GLD": gld})
        s2 = S.MonthlyWinners(CAL)
        prep = Prepared(h)
        for b in h["SPY"].bars[200:i + 1]:
            orders = s2.decide(prep.view(b.date), state())
        self.assertEqual(sorted(o.ticker for o in orders), ["QQQ", "SPY"])  # TLT does not replace GLD

    def test_regime_off_liquidates(self):
        h = self.build()
        orders = S.MonthlyWinners(CAL).decide(view_at(h, 150), state({"QQQ": pos("QQQ", h["SPY"].bars[1].date)}))
        self.assertEqual([(o.ticker, o.reason) for o in orders], [("QQQ", "regime")])


class DipBuyer(unittest.TestCase):
    def build(self, tail):
        closes = steady(230) + tail
        return {t: from_closes(t, closes) for t in S.DipBuyer.UNIVERSE}

    def warm(self, h, upto):
        s3 = S.DipBuyer()
        prep = Prepared(h)
        for b in h["SPY"].bars[200:upto]:
            s3.regime.update(prep.view(b.date))
        return s3, prep

    def test_buys_a_sharp_dip_above_the_average(self):
        top = steady(230)[-1]
        h = self.build([top * 0.99, top * 0.98, top * 0.97])
        s3, prep = self.warm(h, 232)
        orders = s3.decide(prep.view(h["SPY"].bars[232].date), state())
        self.assertEqual(sorted(o.ticker for o in orders), ["IWM", "QQQ", "SPY"])
        self.assertTrue(all(o.target_value == 1 / 3 and o.stop_pct == 0.05 for o in orders))

    def test_rsi_window_matches_formula(self):
        h = self.build([])
        w = view_at(h, 229).tr_window("SPY", 23)
        self.assertEqual(S.rsi_signal(w), f.rsi_wilder(w, 2)[-1])

    def test_exit_above_five_day_average(self):
        top = steady(230)[-1]
        h = self.build([top * 0.97, top * 1.02])
        s3, prep = self.warm(h, 231)
        entry = h["SPY"].bars[230].date
        orders = s3.decide(prep.view(h["SPY"].bars[231].date), state({"SPY": pos("SPY", entry)}))
        self.assertIn(("sell", "SPY", "signal"), [(o.side, o.ticker, o.reason) for o in orders])

    def test_time_exit_after_five_closes(self):
        top = steady(230)[-1]
        h = self.build([top * (0.995 ** k) for k in range(1, 7)])  # keeps slipping: never above the 5-day average
        s3, prep = self.warm(h, 235)
        entry = h["SPY"].bars[231].date  # day 0
        st = state({"SPY": pos("SPY", entry)})
        self.assertNotIn("SPY", [o.ticker for o in s3.decide(prep.view(h["SPY"].bars[234].date), st) if o.side == "sell"])
        orders = s3.decide(prep.view(h["SPY"].bars[235].date), st)  # 5th close since the fill
        self.assertIn(("sell", "SPY", "time"), [(o.side, o.ticker, o.reason) for o in orders])

    def test_no_entry_on_stop_day(self):
        top = steady(230)[-1]
        h = self.build([top * 0.99, top * 0.98, top * 0.97])
        s3, prep = self.warm(h, 232)
        d = h["SPY"].bars[232].date
        orders = s3.decide(prep.view(d), state(stops={"SPY": d}))
        self.assertNotIn("SPY", [o.ticker for o in orders])


class WholeRuns(unittest.TestCase):
    START, END = dt.date(2023, 1, 3), dt.date(2026, 3, 2)
    PROBES = [dt.date(2024, 3, 1), dt.date(2025, 1, 31), dt.date(2025, 9, 30)]

    def test_no_leaks_in_any_strategy(self):
        h = big_universe()
        for fam in ("S1", "S2", "S3"):
            with self.subTest(fam):
                leaks = find_leaks(lambda _h, fam=fam: S.make(fam, CAL), h, CAL, self.START, self.END, self.PROBES)
                self.assertEqual(leaks, [])

    def test_full_runs_trade_and_follow_rules(self):
        h = big_universe()
        for fam in ("S1", "S2", "S3"):
            with self.subTest(fam):
                res = run(S.make(fam, CAL), h, CAL, self.START, self.END, 20_000.0)
                self.assertGreater(res.position_changes, 0)
                self.assertTrue(all(e > 0 for e in res.equity))
                self.assertTrue(all(t.ticker in S.STRATEGIES[fam].UNIVERSE for t in res.trades))


class Housekeeping(unittest.TestCase):
    def test_versions(self):
        cfg = {"slippage_bps": 5.0, "commission_per_trade": 0.0, "paper_capital": 50_000.0}
        v1 = S.version("S1", cfg)
        self.assertEqual(v1, S.version("S1", cfg))
        self.assertNotEqual(v1, S.version("S2", cfg))
        self.assertNotEqual(v1, S.version("S1", {**cfg, "slippage_bps": 8.0}))

    def test_sleeves_blocked_by_data_problems(self):
        self.assertEqual(S.sleeves_blocked_by(["TLT"]), ["S2"])
        self.assertEqual(S.sleeves_blocked_by(["IWM"]), ["S1", "S2", "S3"])
        self.assertEqual(S.sleeves_blocked_by(["SHV"]), ["S1", "S2", "S3"])
        self.assertEqual(S.sleeves_blocked_by([]), [])

    def test_sleeve_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(S.SLEEVE_WEIGHTS.values()), 1.0)
