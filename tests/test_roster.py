"""Roster lifecycle and monitoring tests (spec B7, FORMULAS 7)."""
import datetime as dt
import unittest

from tr import roster as R
from tr.roster import Expected, Roster, RosterError

D0 = dt.date(2026, 4, 1)
LIMIT = 0.30


def day(i):
    return D0 + dt.timedelta(days=i)


def expected(mdd=0.20, p5=-0.08, holdout=None):
    return Expected(mdd, p5, holdout)


def validating(mdd=0.20, p5=-0.08, status="pass", holdout=None):
    r = Roster()
    r.add_candidate("S1", "v1", expected(mdd, p5, holdout), D0)
    r.start_validating("S1", True, status, 1000.0, D0)
    return r


def feed(r, equities, start=1, **kw):
    events = []
    for i, e in enumerate(equities, start=start):
        events += r.observe("S1", day(i), e, LIMIT, **kw)
    return events


def calm(n, start=1000.0, step=0.5):
    return [start + step * (i + 1) for i in range(n)]


class Entering(unittest.TestCase):
    def test_gate_and_holdout_decide_validation(self):
        r = Roster()
        r.add_candidate("S1", "v1", expected(), D0)
        self.assertIsNone(r.start_validating("S1", False, "pass", 1000.0, D0))
        self.assertIsNone(r.start_validating("S1", True, "fail", 1000.0, D0))
        self.assertEqual(r.get("S1").state, R.CANDIDATE)
        self.assertEqual(r.start_validating("S1", True, "inconclusive", 1000.0, D0)["to"], R.VALIDATING)
        self.assertTrue(r.get("S1").inconclusive)

    def test_expected_from_backtest(self):
        eq = [100.0, 120.0, 90.0, 130.0] + [130.0 + i for i in range(30)]
        e = Expected.from_backtest(eq)
        self.assertAlmostEqual(e.backtest_mdd, 0.25, delta=1e-12)
        self.assertIsNotNone(e.rolling20_p5)
        self.assertFalse(Expected(0.31, -0.1).eligible(0.30))
        self.assertFalse(Expected(0.2, -0.1, holdout_mdd=0.35).eligible(0.30))


class Promotion(unittest.TestCase):
    def test_promoted_after_sixty_calm_sessions(self):
        r = validating()
        ev = feed(r, calm(59))
        self.assertEqual(ev, [])
        ev = feed(r, [calm(60)[-1]], start=60)
        self.assertEqual([e["to"] for e in ev], [R.ACTIVE])

    def test_inconclusive_needs_longer_and_more_changes(self):
        r = validating(status="inconclusive")
        self.assertEqual(feed(r, calm(60), position_changes=12), [])
        ev = feed(r, calm(126)[60:], start=61, position_changes=9)
        self.assertEqual(ev, [])  # enough sessions, too few position changes
        ev = feed(r, [calm(127)[-1]], start=127, position_changes=10)
        self.assertEqual([e["to"] for e in ev], [R.ACTIVE])

    def test_no_fill_days_block_promotion_until_reviewed(self):
        r = validating()
        for i, e in enumerate(calm(60), start=1):
            r.observe("S1", day(i), e, LIMIT, no_fill=i <= 4)
        self.assertEqual(r.get("S1").state, R.VALIDATING)
        self.assertEqual(r.get("S1").no_fill_days, 4)
        r.mark_reviewed("S1")
        ev = r.observe("S1", day(61), 1031.0, LIMIT)
        self.assertEqual([e["to"] for e in ev], [R.ACTIVE])

    def test_a_threshold_day_resets_the_count_but_yellow_does_not(self):
        r = validating(mdd=0.20, p5=-0.5)
        feed(r, calm(30))
        peak = r.get("S1").peak
        r.observe("S1", day(31), peak * 0.84, LIMIT)  # 16% drop: yellow (75% of 20% = 15%), not a breach
        self.assertTrue(r.get("S1").yellow)
        self.assertEqual(r.get("S1").in_range_streak, 31)
        r.observe("S1", day(32), peak * 0.79, LIMIT)  # 21% drop: a breach day
        self.assertEqual(r.get("S1").in_range_streak, 0)


class Pausing(unittest.TestCase):
    def breach_days(self, r, n, start, peak):
        events = []
        for i in range(n):
            events += r.observe("S1", day(start + i), peak * 0.78, LIMIT)  # 22% drop, past a 20% expectation
        return events

    def test_paused_after_five_consecutive_breach_days(self):
        r = validating(mdd=0.20)
        feed(r, calm(30))
        peak = r.get("S1").peak
        self.assertEqual(self.breach_days(r, 4, 31, peak), [])
        ev = self.breach_days(r, 1, 35, peak)
        self.assertEqual([e["to"] for e in ev], [R.PAUSED])
        self.assertIn("backtest worst", ev[0]["reason"])

    def test_one_good_day_resets_the_streak(self):
        r = validating(mdd=0.20)
        feed(r, calm(30))
        peak = r.get("S1").peak
        self.breach_days(r, 4, 31, peak)
        r.observe("S1", day(35), peak * 0.95, LIMIT)
        self.assertEqual(r.get("S1").pause_streak, 0)
        self.assertEqual(self.breach_days(r, 4, 36, peak), [])

    def test_percentile_test_starts_at_session_twenty(self):
        r = validating(mdd=0.29, p5=-0.01)  # drawdown test out of reach; any 20-session loss over 1% trips
        feed(r, calm(5))
        events = feed(r, [1000.0 - 5 * i for i in range(1, 40)], start=6)
        paused = [e for e in events if e["to"] == R.PAUSED]
        self.assertEqual(len(paused), 1)
        self.assertIn("20-session returns", paused[0]["reason"])
        self.assertGreaterEqual(r.get("S1").sessions, 24)  # not before 20 sessions + 5 days

    def test_resume_needs_owner_and_recovery(self):
        r = validating(mdd=0.20)
        feed(r, calm(30))
        peak = r.get("S1").peak
        self.breach_days(r, 5, 31, peak)
        self.assertEqual(r.get("S1").state, R.PAUSED)
        with self.assertRaises(RosterError):
            r.confirm_resume("S1", day(40), peak * 0.78, LIMIT)  # still out of range
        r.observe("S1", day(40), peak * 0.95, LIMIT)  # back in range, shadow tracking continues
        self.assertEqual(r.get("S1").state, R.PAUSED)  # never resumes by itself
        ev = r.confirm_resume("S1", day(41), peak * 0.95, LIMIT)
        self.assertEqual(ev["to"], R.ACTIVE)
        self.assertEqual(r.get("S1").drawdown, 0.0)


class Retiring(unittest.TestCase):
    def test_live_drop_beyond_the_limit_retires_and_beats_pause(self):
        r = validating(mdd=0.20)
        feed(r, calm(30))
        peak = r.get("S1").peak
        ev = r.observe("S1", day(31), peak * 0.60, LIMIT)  # 40% drop: also a breach, but retirement wins
        self.assertEqual([e["to"] for e in ev], [R.RETIRED])

    def test_tightening_retires_and_loosening_reinstates_as_candidate(self):
        r = validating(mdd=0.25)
        ev = r.apply_limit(0.20, day(5))
        self.assertEqual([e["to"] for e in ev], [R.RETIRED])
        self.assertIsNone(r.reinstate("S1", 0.20, day(6)))          # still not eligible
        back = r.reinstate("S1", 0.30, day(7))
        self.assertEqual(back["to"], R.CANDIDATE)
        self.assertEqual(r.get("S1").sessions, 0)

    def test_retired_strategies_are_not_updated(self):
        r = validating(mdd=0.25)
        r.apply_limit(0.20, day(5))
        self.assertEqual(r.observe("S1", day(6), 500.0, 0.20), [])

    def test_paused_and_retired_leave_the_portfolio(self):
        r = Roster()
        for fam in ("S1", "S2", "S3"):
            r.add_candidate(fam, "v", expected(), D0)
            r.start_validating(fam, True, "pass", 1000.0, D0)
        self.assertEqual(r.members(), ["S1", "S2", "S3"])
        r.apply_limit(0.10, day(1))
        self.assertEqual(r.members(), [])


class Display(unittest.TestCase):
    def test_status_words(self):
        r = validating(mdd=0.20)
        self.assertEqual(r.display_status("S1"), "too_early")
        feed(r, calm(25))
        self.assertEqual(r.display_status("S1"), "working")
        peak = r.get("S1").peak
        r.observe("S1", day(30), peak * 0.84, LIMIT)
        self.assertEqual(r.display_status("S1"), "rougher")

    def test_roundtrip(self):
        r = validating(mdd=0.20)
        feed(r, calm(30))
        again = Roster.from_dict(__import__("json").loads(__import__("json").dumps(r.to_dict())))
        self.assertEqual(again.to_dict(), r.to_dict())
        self.assertEqual(again.get("S1").expected, r.get("S1").expected)

    def test_history_records_every_transition_with_reason(self):
        r = validating(mdd=0.25)
        r.apply_limit(0.20, day(5), config_version=4)
        last = r.get("S1").history[-1]
        self.assertEqual((last["from"], last["to"], last["config_version"]), (R.VALIDATING, R.RETIRED, 4))
        self.assertIn("tightened", last["reason"])
