"""Signal series tests (FORMULAS 1)."""
import datetime as dt
import unittest

from datakit import clean
from tr.data.model import Bar, History
from tr.data.series import backward_adjusted, data_hash, total_return_index

D = dt.date


def three_day():
    bars = [Bar(D(2026, 3, 2), 100, 100, 100, 100, 1), Bar(D(2026, 3, 3), 101, 101, 101, 101, 1),
            Bar(D(2026, 3, 4), 99, 99, 99, 99, 1)]
    return History("X", bars, dividends={D(2026, 3, 4): 1.0})


class TotalReturn(unittest.TestCase):
    def test_hand_example(self):
        self.assertEqual(total_return_index(three_day()), [100.0, 101.0, 100.0])

    def test_point_in_time(self):
        full = clean()
        full.dividends[D(2026, 2, 20)] = 1.0
        cut = D(2026, 2, 10)
        early = total_return_index(full.up_to(cut))
        self.assertEqual(total_return_index(full)[:len(early)], early)  # later data changes nothing

    def test_backward_adjustment_is_a_leak(self):
        full = clean()
        full.dividends[D(2026, 2, 20)] = 1.0
        cut = D(2026, 2, 10)
        early = backward_adjusted(full.up_to(cut))
        self.assertNotEqual(backward_adjusted(full)[:len(early)], early)  # a later dividend rewrote the past


class Fingerprint(unittest.TestCase):
    def test_hash_is_stable_and_sensitive(self):
        a, b = {"SPY": clean()}, {"SPY": clean()}
        self.assertEqual(data_hash(a), data_hash(b))
        b["SPY"].dividends[D(2026, 2, 20)] = 0.01
        self.assertNotEqual(data_hash(a), data_hash(b))
