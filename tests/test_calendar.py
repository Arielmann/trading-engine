"""Exchange calendar tests (FORMULAS 9). Expected dates come from the published rules."""
import datetime as dt
import unittest

from tr.data.calendar import Calendar, CalendarError, easter, early_closes, holidays

D = dt.date
UTC = dt.timezone.utc


class Rules(unittest.TestCase):
    def test_2026_holidays(self):
        self.assertEqual(sorted(holidays(2026)), [
            D(2026, 1, 1), D(2026, 1, 19), D(2026, 2, 16), D(2026, 4, 3), D(2026, 5, 25),
            D(2026, 6, 19), D(2026, 7, 3), D(2026, 9, 7), D(2026, 11, 26), D(2026, 12, 25)])

    def test_observed_rules(self):
        self.assertNotIn(D(2021, 12, 31), holidays(2021))   # Saturday New Year is not moved
        self.assertNotIn(D(2022, 1, 1), holidays(2022))
        self.assertIn(D(2022, 6, 20), holidays(2022))       # Juneteenth on Sunday -> Monday
        self.assertIn(D(2022, 12, 26), holidays(2022))      # Christmas on Sunday -> Monday
        self.assertIn(D(2023, 1, 2), holidays(2023))        # New Year on Sunday -> Monday
        self.assertFalse(any(d.month == 6 and d.day in (18, 19, 20) for d in holidays(2021)))  # before 2022

    def test_easter(self):
        self.assertEqual(easter(2024), D(2024, 3, 31))
        self.assertEqual(easter(2025), D(2025, 4, 20))
        self.assertEqual(easter(2026), D(2026, 4, 5))

    def test_early_closes(self):
        self.assertEqual(sorted(early_closes(2025)), [D(2025, 7, 3), D(2025, 11, 28), D(2025, 12, 24)])
        self.assertNotIn(D(2026, 7, 3), early_closes(2026))  # July 3 2026 is a full holiday


class Sessions(unittest.TestCase):
    cal = Calendar()

    def test_special_closures(self):
        for d in (D(2012, 10, 29), D(2012, 10, 30), D(2018, 12, 5), D(2025, 1, 9)):
            self.assertFalse(self.cal.is_session(d), d)

    def test_owner_override(self):
        cal = Calendar({D(2026, 3, 4): "Unexpected closure"})
        self.assertFalse(cal.is_session(D(2026, 3, 4)))
        self.assertEqual(cal.closed_reason(D(2026, 3, 4)), "Unexpected closure")

    def test_next_and_previous_session(self):
        self.assertEqual(self.cal.next_session(D(2026, 4, 2)), D(2026, 4, 6))   # skips Good Friday
        self.assertEqual(self.cal.previous_session(D(2026, 4, 6)), D(2026, 4, 2))

    def test_open_and_close_across_daylight_saving(self):
        self.assertEqual(self.cal.open_utc(D(2026, 3, 2)), dt.datetime(2026, 3, 2, 14, 30, tzinfo=UTC))
        self.assertEqual(self.cal.open_utc(D(2026, 3, 9)), dt.datetime(2026, 3, 9, 13, 30, tzinfo=UTC))
        self.assertEqual(self.cal.close_utc(D(2025, 11, 28)), dt.datetime(2025, 11, 28, 18, 0, tzinfo=UTC))

    def test_last_completed_session(self):
        at = lambda *a: dt.datetime(*a, tzinfo=UTC)
        self.assertEqual(self.cal.last_completed_session(at(2026, 3, 3, 3, 0)), D(2026, 3, 2))
        self.assertEqual(self.cal.last_completed_session(at(2026, 3, 2, 20, 0)), D(2026, 2, 27))
        self.assertEqual(self.cal.last_completed_session(at(2026, 4, 4, 3, 0)), D(2026, 4, 2))  # Good Friday

    def test_closed_day_has_no_open(self):
        with self.assertRaises(CalendarError):
            self.cal.open_utc(D(2026, 4, 3))

    def test_range_limits(self):
        with self.assertRaises(CalendarError):
            self.cal.is_session(D(2006, 6, 1))
        with self.assertRaises(CalendarError):
            self.cal.last_completed_session(dt.datetime(2026, 3, 3, 3, 0))  # no time zone
