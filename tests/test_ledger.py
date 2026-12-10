"""Sleeve ledger tests (FORMULAS 4)."""
import datetime as dt
import unittest

from tr.data.model import Bar
from tr.harness.ledger import Order, SleeveLedger

D1, D2, D3, D4 = (dt.date(2026, 3, d) for d in (2, 3, 4, 5))


def bar(d, o, h=None, l=None, c=None):
    c = o if c is None else c
    return Bar(d, o, h if h is not None else max(o, c) + 1, l if l is not None else min(o, c) - 1, c, 1)


def shv(d):
    return bar(d, 100.0, 100.0, 100.0, 100.0)


class Ledger(unittest.TestCase):
    def setUp(self):
        self.L = SleeveLedger("S1", 20_000.0)
        self.L.process_session(D1, {"SHV": shv(D1), "SPY": bar(D1, 500.0)}, {}, {}, D2)  # parks all in SHV
        self.L.queue([Order("buy", "SPY", 5_000.0, stop_pct=0.10)])
        self.L.process_session(D2, {"SHV": shv(D2), "SPY": bar(D2, 500.0, l=440.0)}, {}, {}, D3)
        self.spy = self.L.positions["SPY"]

    def test_first_session_parks_cash_in_cash_proxy(self):
        L = SleeveLedger("x", 20_000.0)
        L.process_session(D1, {"SHV": shv(D1)}, {}, {}, D2)
        self.assertEqual(L.positions["SHV"].shares, 199)  # floor(20000 / 100.05)
        self.assertEqual(L.trades, [])  # parking is never a trade

    def test_worked_example_s1(self):  # FORMULAS 4.2
        self.assertEqual(self.spy.shares, 9)
        self.assertAlmostEqual(self.spy.entry_price, 500.25, delta=1e-9)
        self.assertAlmostEqual(self.spy.stop_level, 450.225, delta=1e-9)
        self.assertEqual(self.spy.stop_active_from, D3)

    def test_stop_not_active_on_entry_day(self):
        self.assertIn("SPY", self.L.positions)  # D2 low 440 was below the level, but too early

    def test_intraday_stop(self):
        self.L.process_session(D3, {"SHV": shv(D3), "SPY": bar(D3, 480.0, l=440.0)}, {}, {}, D4)
        t = self.L.trades[-1]
        self.assertEqual((t.reason, t.ticker), ("stop", "SPY"))
        self.assertAlmostEqual(t.exit_price, 450.225 * 0.9995, delta=1e-9)
        self.assertEqual(self.L.last_stop_out["SPY"], D3)

    def test_gap_stop_fills_at_open(self):
        self.L.process_session(D3, {"SHV": shv(D3), "SPY": bar(D3, 430.0, l=420.0)}, {}, {}, D4)
        self.assertAlmostEqual(self.L.trades[-1].exit_price, 430.0 * 0.9995, delta=1e-9)

    def test_dividend_and_trade_result(self):
        cash = self.L.cash
        self.L.process_session(D3, {"SHV": shv(D3), "SPY": bar(D3, 510.0)}, {"SPY": 2.0}, {}, D4)
        self.assertAlmostEqual(self.L.cash - cash, 18.0, delta=1e-9)
        self.L.queue([Order("sell", "SPY", reason="signal")])
        self.L.process_session(D4, {"SHV": shv(D4), "SPY": bar(D4, 520.0)}, {}, {}, None)
        t = self.L.trades[-1]
        self.assertAlmostEqual(t.pnl, (520.0 * 0.9995 - 500.25) * 9 + 18.0, delta=1e-9)

    def test_split(self):
        self.L.process_session(D3, {"SHV": shv(D3), "SPY": bar(D3, 255.0)}, {}, {"SPY": 2.0}, D4)
        p = self.L.positions["SPY"]
        self.assertEqual(p.shares, 18)
        self.assertAlmostEqual(p.entry_price, 250.125, delta=1e-9)
        self.assertAlmostEqual(p.stop_level, 225.1125, delta=1e-9)

    def test_missing_open_defers(self):
        self.L.queue([Order("sell", "SPY")])
        self.L.process_session(D3, {"SHV": shv(D3), "SPY": None}, {}, {}, D4)
        self.assertIn("SPY", self.L.positions)
        self.assertIn("sell deferred", self.L.flags[-1])
        self.assertEqual(len(self.L.pending), 1)

    def test_held_position_is_not_resized(self):
        self.L.queue([Order("buy", "SPY", 9_000.0, stop_pct=0.10)])
        self.L.process_session(D3, {"SHV": shv(D3), "SPY": bar(D3, 500.0)}, {}, {}, D4)
        self.assertEqual(self.L.positions["SPY"].shares, 9)

    def test_valuation(self):
        p = self.L.positions
        self.assertAlmostEqual(self.L.equity[-1], self.L.cash + p["SPY"].shares * 500.0 + p["SHV"].shares * 100.0,
                               delta=1e-9)

    def test_buy_on_last_session_has_no_active_stop(self):
        L = SleeveLedger("x", 10_000.0)
        L.queue([Order("buy", "SPY", 5_000.0, stop_pct=0.10)])
        L.process_session(D1, {"SHV": shv(D1), "SPY": bar(D1, 500.0, l=300.0)}, {}, {}, None)
        self.assertIn("SPY", L.positions)  # bought at the end of the run; the stop never fires that day

    def test_commission(self):
        L = SleeveLedger("x", 1_000.0, commission=1.0)
        L.process_session(D1, {"SHV": shv(D1)}, {}, {}, D2)
        self.assertAlmostEqual(L.cash, 1_000.0 - 9 * 100.05 - 1.0, delta=1e-9)
