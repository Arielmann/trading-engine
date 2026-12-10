"""Tests for FORMULAS 5.6 (trade journal)."""
import unittest

from tr import journal as j


class Journal(unittest.TestCase):
    def test_worked_example(self):
        buy = j.Entry("SPY", "buy", "2026-03-03T16:31+02:00", 10, 500.0, fees=1.0, strategy="S1")
        sell = j.Entry("SPY", "sell", "2026-04-01T16:35+03:00", 10, 520.0, fees=1.0, strategy="S1")
        open_lots, realized = j.replay([sell, buy])  # order of input does not matter
        self.assertEqual(open_lots, {})
        self.assertAlmostEqual(realized[0].pnl, 198.0, delta=1e-9)
        self.assertAlmostEqual(realized[0].pnl / realized[0].cost, 198 / 5001, delta=1e-12)
        self.assertAlmostEqual(j.portfolio_points(realized[0].pnl, 20000.0), 0.0099, delta=1e-12)
        self.assertAlmostEqual(j.execution_gap("buy", 500.0, 500.25), -0.25 / 500.25, delta=1e-12)

    def test_fifo_partial_and_unrealized(self):
        entries = [
            j.Entry("QQQ", "buy", "2026-01-01T16:30+02:00", 5, 100.0, strategy="S2"),
            j.Entry("QQQ", "buy", "2026-01-02T16:30+02:00", 5, 110.0, strategy="S2"),
            j.Entry("QQQ", "sell", "2026-01-03T16:30+02:00", 7, 120.0, strategy="S2"),
        ]
        open_lots, realized = j.replay(entries)
        # first 5 at 100, then 2 at 110: cost 720, proceeds 840
        self.assertAlmostEqual(realized[0].pnl, 120.0, delta=1e-9)
        lots = open_lots[("S2", "QQQ")]
        self.assertEqual([l.shares for l in lots], [3])
        un = j.unrealized(open_lots, {"QQQ": 115.0})
        self.assertAlmostEqual(un[("S2", "QQQ")], 15.0, delta=1e-9)
        self.assertAlmostEqual(j.strategy_results(realized, un)["S2"], 135.0, delta=1e-9)

    def test_lots_are_separate_per_strategy(self):
        entries = [
            j.Entry("SPY", "buy", "2026-01-01T16:30+02:00", 5, 100.0, strategy="S1"),
            j.Entry("SPY", "sell", "2026-01-02T16:30+02:00", 5, 100.0, strategy="S3"),
        ]
        with self.assertRaises(j.JournalError) as ctx:
            j.replay(entries)
        self.assertIn("only 0 are recorded", str(ctx.exception))

    def test_oversell_is_rejected_plainly(self):
        entries = [
            j.Entry("SPY", "buy", "2026-01-01T16:30+02:00", 3, 100.0, strategy="S1"),
            j.Entry("SPY", "sell", "2026-01-02T16:30+02:00", 4, 100.0, strategy="S1"),
        ]
        with self.assertRaises(j.JournalError):
            j.replay(entries)

    def test_total_amount_entry(self):
        e = j.Entry.from_total("SPY", "buy", "2026-01-01T16:30+02:00", 4, 2000.0)
        self.assertAlmostEqual(e.price, 500.0, delta=1e-12)

    def test_done_tap_without_price_is_estimated(self):
        rec = j.Recommendation("2026-03-03-S1-SPY", "SPY", "buy", 9, "S1", "2026-03-03T16:30+02:00")
        e = j.record_done(rec, tapped_at="2026-03-03T08:12+02:00", official_open=500.0)
        self.assertEqual((e.ticker, e.side, e.shares, e.strategy), ("SPY", "buy", 9, "S1"))
        self.assertEqual(e.timestamp, "2026-03-03T16:30+02:00")  # trade time = the open
        self.assertEqual(e.recorded_at, "2026-03-03T08:12+02:00")  # tap time kept separately
        self.assertTrue(e.estimated)
        self.assertEqual(e.source, "2026-03-03-S1-SPY")

    def test_done_tap_with_total_and_different_shares(self):
        rec = j.Recommendation("r1", "SPY", "buy", 9, "S1", "2026-03-03T16:30+02:00")
        e = j.record_done(rec, tapped_at="2026-03-03T08:00+02:00", total=4006.0, shares=8)
        self.assertFalse(e.estimated)
        self.assertEqual(e.shares, 8)
        self.assertAlmostEqual(e.price, 500.75, delta=1e-12)
        with self.assertRaises(j.JournalError):
            j.record_done(rec, tapped_at="2026-03-03T08:00+02:00", price=500.0, total=4000.0)
        with self.assertRaises(j.JournalError):
            j.record_done(rec, tapped_at="2026-03-03T08:00+02:00")  # no price and no official open yet

    def test_mixed_time_zones_order_correctly(self):
        # 08:00+02:00 is 06:00 UTC, so the UTC buy at 07:00 comes AFTER it.
        entries = [
            j.Entry("SPY", "buy", "2026-01-05T07:00Z", 1, 200.0, strategy="S1"),
            j.Entry("SPY", "buy", "2026-01-05T08:00+02:00", 1, 100.0, strategy="S1"),
            j.Entry("SPY", "sell", "2026-01-06T07:00Z", 1, 150.0, strategy="S1"),
        ]
        _, realized = j.replay(entries)
        self.assertAlmostEqual(realized[0].pnl, 50.0, delta=1e-9)  # sold the $100 lot first

    def test_missing_time_zone_is_rejected(self):
        with self.assertRaises(j.JournalError) as ctx:
            j.replay([j.Entry("SPY", "buy", "2026-01-05T08:00", 1, 100.0)])
        self.assertIn("no time zone", str(ctx.exception))

    def test_follow_rate_and_sell_gap(self):
        self.assertAlmostEqual(j.follow_rate(3, 1), 0.75, delta=1e-12)
        self.assertIsNone(j.follow_rate(0, 0))
        self.assertAlmostEqual(j.execution_gap("sell", 99.0, 100.0), 0.01, delta=1e-12)
