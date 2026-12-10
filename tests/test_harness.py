"""Backtester, view, leak detector, holdout and trial log tests (spec B6)."""
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from datakit import CAL, universe
from tr.data.series import backward_adjusted
from tr.harness import holdout as ho
from tr.harness.backtest import buy_and_hold, run
from tr.harness.leaks import find_leaks
from tr.harness.ledger import Order
from tr.harness.trial_log import TrialLog, TrialLogError, strategy_version_hash
from tr.harness.view import Prepared

START, END = dt.date(2025, 1, 2), dt.date(2026, 3, 2)
PROBES = [dt.date(2025, 6, 2), dt.date(2025, 10, 1), dt.date(2026, 1, 5)]


class SmaCross:
    """Honest toy strategy: hold SPY when above its 20-day average."""

    def __init__(self, _histories=None):
        pass

    def decide(self, view, state):
        sma = view.sma_last("SPY", 20)
        if sma is None or not view.has_today("SPY"):
            return []
        above = view.tr("SPY")[-1] > sma
        held = "SPY" in state.positions
        if above and not held:
            return [Order("buy", "SPY", 0.5, stop_pct=0.10)]
        if not above and held:
            return [Order("sell", "SPY")]
        return []


class Cheat(SmaCross):
    """Base for deliberately leaking strategies: they smuggle in the full histories."""

    def __init__(self, histories):
        self.h = histories

    def idx(self, view):
        return view.length("SPY") - 1

    def decide(self, view, state):
        signal = self.signal(view)
        if signal is None:
            return []
        held = "SPY" in state.positions
        if signal and not held:
            return [Order("buy", "SPY", 0.5)]
        if not signal and held:
            return [Order("sell", "SPY")]
        return []


class FutureShift(Cheat):
    def signal(self, view):
        c = self.h["SPY"].closes()
        i = self.idx(view)
        return c[i + 1] > c[i] if i + 1 < len(c) else None


class CenteredWindow(Cheat):
    def signal(self, view):
        c = self.h["SPY"].closes()
        i = self.idx(view)
        if i < 5 or i + 5 >= len(c):
            return None
        return c[i] > sum(c[i - 5:i + 6]) / 11


class FullSampleMean(Cheat):
    def signal(self, view):
        c = self.h["SPY"].closes()
        return c[self.idx(view)] > sum(c) / len(c)


class BackAdjusted(Cheat):
    def signal(self, view):
        adj = backward_adjusted(self.h["SPY"])
        i = self.idx(view)
        return adj[i] * 100 % 2 > 1  # any use of the level exposes the rewrite


class Backtest(unittest.TestCase):
    def test_buy_and_hold_accounting(self):
        h = universe()
        res = buy_and_hold("SPY", h, CAL, START, END, 10_000.0)
        sessions = CAL.sessions(START, END)
        first_open = h["SPY"].bars[0].open * 1.0005  # opening cash is invested at the first open
        shares = int(10_000.0 // first_open)
        self.assertAlmostEqual(res.equity[-1], 10_000.0 - shares * first_open + shares * h["SPY"].bars[-1].close,
                               delta=1e-6)
        self.assertEqual(res.dates, sessions)

    def test_orders_execute_next_open(self):
        res = run(SmaCross(), universe(), CAL, START, END, 10_000.0)
        decided = {d for d, orders in res.decisions.items() for o in orders if o.side == "buy"}
        for t in res.trades:
            self.assertIn(CAL.previous_session(t.entry_session), decided)

    def test_view_never_shows_the_future(self):
        prep = Prepared(universe())
        v = prep.view(dt.date(2025, 6, 2))
        self.assertEqual(v.length("SPY"), len(CAL.sessions(START, dt.date(2025, 6, 2))))
        self.assertTrue(v.has_today("SPY"))
        self.assertEqual(prep.view(dt.date(2024, 12, 31)).length("SPY"), 0)


class LeakDetector(unittest.TestCase):
    def test_honest_strategy_passes(self):
        self.assertEqual(find_leaks(SmaCross, universe(), CAL, START, END, PROBES), [])

    def test_each_leak_class_is_caught(self):
        for cls in (FutureShift, CenteredWindow, FullSampleMean, BackAdjusted):
            with self.subTest(cls.__name__):
                self.assertTrue(find_leaks(cls, universe(), CAL, START, END, PROBES), cls.__name__)


class Holdout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = TrialLog(Path(self.tmp.name) / "trials.jsonl")
        self.h = universe()
        self.hs = dt.date(2025, 9, 2)

    def tearDown(self):
        self.tmp.cleanup()

    def evaluate(self, family="S1", strat=SmaCross):
        return ho.evaluate(family, "v1", self.log, self.hs,
                           lambda: run(strat(), self.h, CAL, START, END, 10_000.0),
                           lambda: buy_and_hold("SHV", self.h, CAL, START, END, 10_000.0), 0.30)

    def test_development_data_excludes_holdout(self):
        dev = ho.development_histories(self.h, self.hs)
        self.assertTrue(all(b.date < self.hs for hist in dev.values() for b in hist.bars))

    def test_holdout_start_from(self):
        self.assertEqual(ho.holdout_start_from(dt.date(2026, 3, 2), CAL), dt.date(2025, 3, 3))

    def test_one_look_per_family(self):
        v = self.evaluate()
        self.assertIn(v.status, (ho.PASS, ho.FAIL, ho.INCONCLUSIVE))
        with self.assertRaises(TrialLogError):
            self.evaluate()
        self.evaluate("S2")  # another family still has its look

    def test_too_few_changes_is_inconclusive(self):
        class Idle(SmaCross):
            def decide(self, view, state):
                return []
        self.assertEqual(self.evaluate(strat=Idle).status, ho.INCONCLUSIVE)

    def test_buckets(self):
        self.assertEqual([ho.sharpe_bucket(x) for x in (None, -0.1, 0.2, 0.7, 1.4)],
                         ["undefined", "below 0", "0 to 0.5", "0.5 to 1", "above 1"])


class TrialLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "trials.jsonl"
        self.log = TrialLog(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_ahead_and_count(self):
        self.assertEqual(self.log.trial_count(), 20)
        seq = self.log.register_trial("S1", "abc", {"commit": "123"})
        self.assertEqual(self.log.trial_count(), 21)
        self.log.record_verdict(seq, {"gate": "fail"})
        with self.assertRaises(TrialLogError):
            self.log.record_verdict(99, {"gate": "pass"})  # no such trial

    def test_tampering_is_detected(self):
        self.log.register_trial("S1", "abc", {})
        self.log.register_trial("S1", "def", {})
        lines = self.path.read_text().splitlines()
        rec = json.loads(lines[0]); rec["payload"]["version"] = "zzz"
        lines[0] = json.dumps(rec, sort_keys=True)
        self.path.write_text("\n".join(lines) + "\n")
        with self.assertRaises(TrialLogError):
            self.log.verify()
        self.path.write_text(self.path.read_text().splitlines()[1] + "\n")  # truncation
        with self.assertRaises(TrialLogError):
            self.log.verify()

    def test_verdict_counts_only_in_ci(self):
        seq = self.log.register_trial("S1", "abc", {})
        local = self.log.record_verdict(seq, {"gate": "pass"})
        self.assertFalse(self.log.verdict_counts(local))
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            ci = self.log.record_verdict(seq, {"gate": "pass"})
        self.assertTrue(self.log.verdict_counts(ci))

    def test_freeze_rules(self):
        with self.assertRaises(TrialLogError):
            self.log.freeze_holdout_start(dt.date(2025, 3, 3), "yfinance")  # not in CI
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            with self.assertRaises(TrialLogError):
                self.log.freeze_holdout_start(dt.date(2025, 3, 3), "synthetic")
            self.log.freeze_holdout_start(dt.date(2025, 3, 3), "yfinance")
            with self.assertRaises(TrialLogError):
                self.log.freeze_holdout_start(dt.date(2025, 4, 1), "yfinance")
        self.assertEqual(self.log.frozen_holdout_start(), dt.date(2025, 3, 3))

    def test_new_version_after_holdout_needs_reason(self):
        self.log.register_trial("S1", "v1", {})
        self.log.mark_holdout_use("S1", "v1")
        with self.assertRaises(TrialLogError):
            self.log.register_trial("S1", "v2", {})
        self.log.register_trial("S1", "v2", {}, reason="Fixed a dividend bug found in the first real run")


class VersionHash(unittest.TestCase):
    BASE = "def f(x):\n    return x + 1\n"

    def test_cosmetic_changes_do_not_count(self):
        cosmetic = '"""Module doc."""\n# a comment\ndef f( x ):\n    """Doc."""\n    return  x+1\n'
        self.assertEqual(strategy_version_hash(self.BASE, {}, {}), strategy_version_hash(cosmetic, {}, {}))

    def test_logic_params_and_config_count(self):
        h = strategy_version_hash(self.BASE, {"n": 200}, {"slippage_bps": 5})
        self.assertNotEqual(h, strategy_version_hash("def f(x):\n    return x + 2\n", {"n": 200}, {"slippage_bps": 5}))
        self.assertNotEqual(h, strategy_version_hash(self.BASE, {"n": 150}, {"slippage_bps": 5}))
        self.assertNotEqual(h, strategy_version_hash(self.BASE, {"n": 200}, {"slippage_bps": 8}))
