"""Data gate tests (spec B3, FORMULAS 8)."""
import dataclasses
import datetime as dt
import unittest

from datakit import CAL, RUN_AT, clean
from tr.data import gate
from tr.data.model import Bar, History

D = dt.date


def replace_bar(h, d, **kw):
    h.bars = [dataclasses.replace(b, **kw) if b.date == d else b for b in h.bars]
    return h


class PrimaryChecks(unittest.TestCase):
    def test_clean_data_passes(self):
        rep = gate.check({"SPY": clean(), "QQQ": clean("QQQ")}, CAL, RUN_AT)
        self.assertEqual(rep.expected_session, D(2026, 3, 2))
        self.assertEqual(rep.usable, ["QQQ", "SPY"])

    def test_stale_data_fails(self):
        rep = gate.check({"SPY": clean(), "QQQ": clean("QQQ", end=D(2026, 2, 27))}, CAL, RUN_AT)
        self.assertEqual(rep.usable, ["SPY"])  # one bad ticker does not block the others
        self.assertIn("Latest data is for 2026-02-27", rep.tickers["QQQ"].problems[0])

    def test_missing_day_fails(self):
        h = clean()
        h.bars = [b for b in h.bars if b.date != D(2026, 2, 10)]
        rep = gate.check({"SPY": h}, CAL, RUN_AT)
        self.assertIn("Missing trading days: 2026-02-10", rep.tickers["SPY"].problems[0])

    def test_bar_on_closed_day_fails(self):
        h = clean()
        h.bars.append(Bar(D(2026, 2, 16), 100, 101, 99, 100, 1))  # Presidents' Day
        h.bars.sort(key=lambda b: b.date)
        rep = gate.check({"SPY": h}, CAL, RUN_AT)
        self.assertIn("market was closed: 2026-02-16", " ".join(rep.tickers["SPY"].problems))

    def test_outage_is_not_a_holiday(self):
        rep = gate.check({"SPY": clean(end=D(2026, 2, 27)), "QQQ": clean("QQQ", end=D(2026, 2, 27))}, CAL, RUN_AT)
        self.assertEqual(rep.usable, [])
        self.assertIn("unscheduled closure or a provider outage", rep.global_problems[0])

    def test_impossible_prices_fail(self):
        h = replace_bar(clean(), D(2026, 2, 5), low=200.0)
        rep = gate.check({"SPY": h}, CAL, RUN_AT)
        self.assertIn("Impossible prices", rep.tickers["SPY"].problems[0])

    def test_big_jump_needs_confirmation(self):
        h = clean()
        h.bars = [dataclasses.replace(b, open=b.open * 0.8, high=b.high * 0.8, low=b.low * 0.8, close=b.close * 0.8)
                  if b.date >= D(2026, 2, 20) else b for b in h.bars]
        rep = gate.check({"SPY": h}, CAL, RUN_AT)
        self.assertEqual(rep.tickers["SPY"].status, gate.NEEDS_CONFIRMATION)
        self.assertEqual(rep.tickers["SPY"].jumps, [D(2026, 2, 20)])
        self.assertEqual(rep.usable, [])

    def test_history_drift(self):
        h = clean()
        old = {b.date: b.close for b in h.bars}
        changed = replace_bar(clean(), D(2026, 1, 15), close=old[D(2026, 1, 15)] * 1.01,
                              high=old[D(2026, 1, 15)] * 1.02)
        rep = gate.check({"SPY": changed}, CAL, RUN_AT, previous_closes={"SPY": old})
        self.assertIn("Past prices changed", rep.tickers["SPY"].problems[0])

    def test_split_explains_drift(self):
        old = {b.date: b.close for b in clean().bars}
        h = clean()
        split_day = D(2026, 2, 2)
        h.bars = [dataclasses.replace(b, open=b.open / 2, high=b.high / 2, low=b.low / 2, close=b.close / 2)
                  if b.date < split_day else b for b in h.bars]
        h.bars = [dataclasses.replace(b, open=b.open / 2, high=b.high / 2, low=b.low / 2, close=b.close / 2)
                  if b.date >= split_day else b for b in h.bars]  # provider restates all to new share basis
        h.splits[split_day] = 2.0
        # all history halves; only dates before the split are explained by the split rule
        rep = gate.check({"SPY": h}, CAL, RUN_AT, previous_closes={"SPY": {d: c for d, c in old.items() if d < split_day}})
        self.assertEqual(rep.tickers["SPY"].status, gate.OK)


class SecondSource(unittest.TestCase):
    def jumped(self):
        h = clean()
        h.bars = [dataclasses.replace(b, open=b.open * 0.8, high=b.high * 0.8, low=b.low * 0.8, close=b.close * 0.8)
                  if b.date >= D(2026, 2, 20) else b for b in h.bars]
        return h

    def test_agreeing_source_confirms(self):
        h = self.jumped()
        rep = gate.check({"SPY": h}, CAL, RUN_AT)
        rep = gate.confirm_with_second_source(rep, {"SPY": h}, lambda t, s, e: self.jumped())
        self.assertEqual(rep.usable, ["SPY"])

    def test_disagreeing_source_blocks(self):
        h = self.jumped()
        rep = gate.check({"SPY": h}, CAL, RUN_AT)
        rep = gate.confirm_with_second_source(rep, {"SPY": h}, lambda t, s, e: clean())
        self.assertIn("disagree about large moves", rep.tickers["SPY"].problems[0])
        self.assertEqual(rep.usable, [])

    def test_unreachable_source_blocks_jump(self):
        def down(t, s, e):
            raise TimeoutError("60 seconds")
        h = self.jumped()
        rep = gate.confirm_with_second_source(gate.check({"SPY": h}, CAL, RUN_AT), {"SPY": h}, down)
        self.assertIn("second data source was unreachable (TimeoutError)", rep.tickers["SPY"].problems[0])

    def test_new_dividend_cross_check(self):
        h = clean()
        h.dividends[D(2026, 2, 20)] = 1.50
        agree = clean(); agree.dividends[D(2026, 2, 20)] = 1.50
        differ = clean(); differ.dividends[D(2026, 2, 20)] = 1.80
        rep = gate.confirm_with_second_source(gate.check({"SPY": h}, CAL, RUN_AT), {"SPY": h}, lambda *a: agree)
        self.assertEqual(rep.usable, ["SPY"])
        rep = gate.confirm_with_second_source(gate.check({"SPY": h}, CAL, RUN_AT), {"SPY": h}, lambda *a: differ)
        self.assertIn("disagree about the dividend", rep.tickers["SPY"].problems[0])

    def test_unreachable_source_leaves_dividend_unconfirmed_but_usable(self):
        def down(*a):
            raise ConnectionError()
        h = clean()
        h.dividends[D(2026, 2, 20)] = 1.50
        rep = gate.confirm_with_second_source(gate.check({"SPY": h}, CAL, RUN_AT), {"SPY": h}, down)
        self.assertEqual(rep.usable, ["SPY"])
        self.assertEqual(rep.tickers["SPY"].unconfirmed_dividends, [D(2026, 2, 20)])


class ProviderAdjusted(unittest.TestCase):
    def test_missing_dividend_is_detected(self):
        from tr.data.series import total_return_index
        h = clean()
        h.dividends[D(2026, 2, 20)] = 2.0
        ours = total_return_index(h)
        self.assertEqual(gate.check_against_provider_adjusted(h, ours), [])
        without = clean()
        self.assertEqual(gate.check_against_provider_adjusted(h, total_return_index(without)), [D(2026, 2, 20)])
