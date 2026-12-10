"""Saving and resuming mid-run must change nothing (spec B9): ledger and strategy memory."""
import datetime as dt
import json
import unittest

from datakit import CAL, big_universe
from tr.harness.backtest import Runner
from tr.harness.ledger import SleeveLedger
from tr.strategies import specs as S

START, END = dt.date(2023, 1, 3), dt.date(2026, 3, 2)


def sessions():
    return CAL.sessions(START, END)


def run_split(fam, h, cut, apply_splits=False, no_fill_days=()):
    """Run to `cut`, save everything through JSON, restore into fresh objects, finish."""
    ss = sessions()
    a = Runner(S.make(fam, CAL), h, 20_000.0)
    for i, d in enumerate(ss[:cut]):
        a.step(d, ss[i + 1], apply_splits, fill_orders=d not in no_fill_days)
    saved_ledger = json.loads(json.dumps(a.ledger.to_dict()))
    saved_strategy = json.loads(json.dumps(a.strategy.snapshot()))
    b = Runner(S.make(fam, CAL, saved_strategy), h, ledger=SleeveLedger.from_dict(saved_ledger))
    for i, d in enumerate(ss[cut:], start=cut):
        b.step(d, ss[i + 1] if i + 1 < len(ss) else None, apply_splits, fill_orders=d not in no_fill_days)
    return b


def run_whole(fam, h, apply_splits=False, no_fill_days=()):
    ss = sessions()
    r = Runner(S.make(fam, CAL), h, 20_000.0)
    for i, d in enumerate(ss):
        r.step(d, ss[i + 1] if i + 1 < len(ss) else None, apply_splits, fill_orders=d not in no_fill_days)
    return r


class Resume(unittest.TestCase):
    def test_saved_and_restored_runs_are_identical(self):
        h = big_universe()
        for fam in ("S1", "S2", "S3"):
            for cut in (300, 450, 600):
                with self.subTest(fam=fam, cut=cut):
                    whole, split = run_whole(fam, h).ledger, run_split(fam, h, cut).ledger
                    self.assertEqual(whole.equity, split.equity)
                    self.assertEqual(whole.to_dict()["trades"], split.to_dict()["trades"])
                    self.assertEqual(whole.last_stop_out, split.last_stop_out)

    def test_ledger_roundtrip_is_exact(self):
        L = run_whole("S2", big_universe()).ledger
        self.assertEqual(SleeveLedger.from_dict(json.loads(json.dumps(L.to_dict()))).to_dict(), L.to_dict())

    def test_no_fill_days_drop_stale_orders_and_resume_identically(self):
        h = big_universe()
        ss = sessions()
        base_run = run_whole("S3", h)
        base = base_run.ledger
        busy = [d for i, d in enumerate(ss[1:], start=1) if i > 300 and base_run.decisions[ss[i - 1]]]
        skip = set(busy[:3])  # days that would have filled orders
        with_gaps = run_whole("S3", h, no_fill_days=skip).ledger
        self.assertTrue(any("no-fill day" in f for f in with_gaps.flags))
        self.assertNotEqual(base.equity, with_gaps.equity)  # skipped fills change the path
        self.assertEqual(with_gaps.equity, run_split("S3", h, 450, no_fill_days=skip).ledger.equity)

    def test_warm_up_builds_regime_memory(self):
        h = big_universe()
        ss = sessions()
        fresh = S.make("S2", CAL)
        self.assertFalse(fresh.regime.risk_on)
        S.warm_up(fresh, h, ss[:500])
        replayed = Runner(S.make("S2", CAL), h, 20_000.0)
        for i, d in enumerate(ss[:500]):
            replayed.step(d, ss[i + 1])
        self.assertEqual(fresh.regime.risk_on, replayed.strategy.regime.risk_on)
