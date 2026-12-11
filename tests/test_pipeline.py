"""The daily run: happy paths, outages, delivery trouble, crashes, kill switch (spec B9)."""
import datetime as dt
import json
import unittest

from pipekit import OWNER_ID, CAL, CrashHere, CrashyStore, Rig
from tr import killswitch, pipeline
from tr.state import StateStore

D = dt.date
TUE = D(2022, 3, 8)   # first run: processes Monday 7 March, recommends for Tuesday's open


class Basics(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.bootstrap()

    def tearDown(self):
        self.rig.tmp.cleanup()

    def test_first_run_computes_delivers_and_publishes(self):
        res = self.rig.run(TUE)
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        self.assertTrue(res.computed)
        self.assertEqual(res.exec_session, TUE)
        self.assertEqual(len(self.rig.sent), 3)  # owner on telegram and email, partner on telegram
        self.assertTrue(all(k in ("nothing", "changes") for k in self.rig.kinds()))
        self.assertEqual(self.rig.heartbeats[-1][0], pipeline.FULLY_DELIVERED)
        dash = self.rig.store.read("dashboard.json")
        self.assertEqual((dash["data_as_of"], dash["run_status"]), ("2022-03-07", "delivered"))
        self.assertEqual(dash["expires"], dash["recommendation"]["expires"])
        self.assertEqual(self.rig.store.read("processed.json")["last_session"], "2022-03-07")

    def test_rerunning_the_same_morning_sends_nothing_new(self):
        self.rig.run(TUE)
        before = len(self.rig.sent)
        again = self.rig.run(TUE, hour=6)
        self.assertFalse(again.computed)
        self.assertEqual(len(self.rig.sent), before)
        self.assertEqual(again.status, pipeline.FULLY_DELIVERED)

    def test_run_records_a_fingerprint(self):
        self.rig.run(TUE)
        rec = [r for r in self.rig.store.read_lines("runs.jsonl") if r["event"] == "computed"][0]
        self.assertEqual(len(rec["data_hash"]), 64)
        self.assertEqual(sorted(rec["strategies"]), ["S1", "S2", "S3"])
        self.assertIn("config", rec)

    def test_weekend_is_computed_but_sent_on_monday(self):
        results = self.rig.advance(TUE, D(2022, 3, 21))
        by_date = {TUE + dt.timedelta(days=i): r for i, r in enumerate(results)}
        sat, sun, mon = by_date[D(2022, 3, 19)], by_date[D(2022, 3, 20)], by_date[D(2022, 3, 21)]
        self.assertEqual((sat.status, sun.status), (pipeline.MARKET_CLOSED, pipeline.MARKET_CLOSED))
        self.assertTrue(sat.computed)                       # Friday's data is processed on Saturday
        self.assertFalse(sun.computed)
        self.assertEqual(mon.status, pipeline.FULLY_DELIVERED)
        self.assertEqual(mon.exec_session, D(2022, 3, 21))
        sent_days = {p["exec_session"] for _, _, p in self.rig.sent}
        self.assertNotIn("2022-03-19", sent_days)
        self.assertNotIn("2022-03-20", sent_days)

    def test_ledgers_move_forward_every_session(self):
        self.rig.advance(TUE, D(2022, 3, 18))
        from tr.harness.ledger import SleeveLedger
        L = SleeveLedger.from_dict(self.rig.store.read("ledgers/S1.json"))
        self.assertEqual(L.dates[0], D(2022, 3, 7))
        self.assertEqual(L.dates[-1], D(2022, 3, 17))
        self.assertEqual(len(L.dates), len(CAL.sessions(D(2022, 3, 7), D(2022, 3, 17))))

    def test_not_set_up(self):
        empty = Rig()
        res = empty.run(TUE)
        self.assertEqual(res.status, pipeline.FAILED_RUN)
        self.assertIn("Nothing is set up", empty.alerts[-1])
        empty.tmp.cleanup()


class DataProblems(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.bootstrap()
        self.rig.run(TUE)

    def tearDown(self):
        self.rig.tmp.cleanup()

    def test_an_outage_is_a_data_problem_not_a_holiday(self):
        self.rig.visible_until = D(2022, 3, 7)  # Tuesday's bar never arrives
        before = self.rig.store.read("processed.json")
        res = self.rig.run(D(2022, 3, 9))
        self.assertEqual(res.status, pipeline.FAILED_RUN)
        self.assertEqual(res.kind, "data_problem")
        self.assertEqual(self.rig.store.read("processed.json"), before)  # nothing advanced
        self.assertIn("data_problem", self.rig.kinds())                  # users told not to act
        self.assertTrue(any("Data problem" in a for a in self.rig.alerts))
        self.assertEqual(self.rig.heartbeats[-1][0], pipeline.FAILED_RUN)
        self.assertEqual(self.rig.store.read("dashboard.json")["run_status"], "data_problem")

    def test_recovery_catches_up_and_counts_no_fill_days(self):
        self.rig.visible_until = D(2022, 3, 7)
        self.rig.run(D(2022, 3, 9))
        self.rig.visible_until = None
        res = self.rig.run(D(2022, 3, 10))
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        from tr.harness.ledger import SleeveLedger
        L = SleeveLedger.from_dict(self.rig.store.read("ledgers/S1.json"))
        self.assertEqual(L.dates[-3:], [D(2022, 3, 7), D(2022, 3, 8), D(2022, 3, 9)])
        for fam in ("S1", "S2", "S3"):
            self.assertEqual(self.rig.roster().get(fam).no_fill_days, 2, fam)  # Tuesday and Wednesday

    def test_a_big_jump_with_an_unreachable_second_source_blocks_only_what_needs_it(self):
        rig = Rig()
        rig.bootstrap()
        rig.second_down = True
        tlt = rig.primary["TLT"]
        import dataclasses
        tlt.bars = [dataclasses.replace(b, open=b.open * .7, high=b.high * .7, low=b.low * .7, close=b.close * .7)
                    if b.date >= D(2022, 3, 7) else b for b in tlt.bars]
        res = rig.run(TUE)
        rec = rig.rec(TUE)
        self.assertEqual(rec["sat_out"], ["S2"])          # TLT is only in S2's universe
        self.assertTrue(any("TLT" in p for p in rec["problems"]))
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        rig.tmp.cleanup()

    def test_history_rewrites_taint_earlier_recommendations(self):
        self.rig.advance(D(2022, 3, 9), D(2022, 3, 11))
        import dataclasses
        tlt = self.rig.primary["TLT"]
        tlt.bars = [dataclasses.replace(b, close=b.close * 1.05, high=b.high * 1.06)
                    if b.date == D(2022, 3, 2) else b for b in tlt.bars]
        self.rig.run(D(2022, 3, 12))   # a Saturday, but it processes Friday's data
        tainted = self.rig.store.read("tainted.json")["exec_sessions"]
        self.assertIn("2022-03-08", tainted)
        self.assertIn("2022-03-11", tainted)
        self.assertEqual(self.rig.rec(D(2022, 3, 14))["sat_out"], ["S2"])


class DeliveryTrouble(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.bootstrap()

    def tearDown(self):
        self.rig.tmp.cleanup()

    def test_partial_delivery_then_recovery(self):
        self.rig.down = {("Partner", "telegram")}
        res = self.rig.run(TUE)
        self.assertEqual(res.status, pipeline.PARTIALLY_DELIVERED)
        self.assertEqual(res.unreached, ["Partner"])
        self.assertTrue(any("missing Partner" in a for a in self.rig.alerts))
        self.assertEqual(self.rig.sleeps, [1, 2])  # backed off between the three attempts
        self.rig.down.clear()
        res = self.rig.run(TUE, hour=10)
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        partner = [p for n, c, p in self.rig.sent if n == "Partner"]
        self.assertFalse(partner[-1]["repeat"])   # the earlier attempt cleanly failed

    def test_network_blips_are_retried(self):
        self.rig.fail[("Owner", "telegram")] = ["net", "net"]
        res = self.rig.run(TUE)
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        self.assertEqual(self.rig.sleeps, [1, 2])

    def test_rejected_credentials_alert_immediately_without_retrying(self):
        self.rig.fail[("Partner", "telegram")] = ["auth"]
        res = self.rig.run(TUE)
        self.assertEqual(self.rig.sleeps, [])
        self.assertTrue(any("rejected our credentials" in a for a in self.rig.alerts))
        self.assertEqual(res.status, pipeline.PARTIALLY_DELIVERED)

    def test_an_ambiguous_timeout_is_resent_tagged_repeat(self):
        self.rig.fail[("Owner", "telegram")] = ["ambiguous"]
        first = self.rig.run(TUE)
        self.assertEqual(first.status, pipeline.FULLY_DELIVERED)  # the owner's email got through
        self.assertEqual([p["repeat"] for n, c, p in self.rig.sent], [False, False])
        self.rig.run(TUE, hour=10)
        repeats = [(n, c, p["repeat"]) for n, c, p in self.rig.sent]
        self.assertIn(("Owner", "telegram", True), repeats)

    def test_a_late_run_says_so(self):
        res = self.rig.run(D(2022, 3, 9), hour=16)  # after Wednesday's open
        self.assertTrue(all(k == "late" for k in self.rig.kinds()))
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)

    def test_a_message_that_missed_the_open_makes_a_no_fill_day(self):
        self.rig.down = {("Partner", "telegram")}
        self.rig.run(TUE)                      # the partner is not reached before Tuesday's open
        self.rig.down.clear()
        self.rig.run(D(2022, 3, 9))            # processes Tuesday
        for fam in ("S1", "S2", "S3"):
            self.assertEqual(self.rig.roster().get(fam).no_fill_days, 1, fam)

    def test_forced_rerun_needs_a_reason_and_resends_as_repeat(self):
        self.rig.run(TUE)
        bad = self.rig.run(TUE, hour=6, force=True)
        self.assertEqual(bad.status, pipeline.FAILED_RUN)
        n = len(self.rig.sent)
        self.rig.run(TUE, hour=6, force=True, reason="Partner changed phones")
        self.assertEqual(len(self.rig.sent), n + 3)
        self.assertTrue(all(p["repeat"] for _, _, p in self.rig.sent[n:]))
        log = self.rig.store.read_lines("runs.jsonl")
        self.assertEqual(log[-1]["reason"], "Partner changed phones")


class KillSwitch(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.bootstrap()

    def tearDown(self):
        self.rig.tmp.cleanup()

    def test_only_the_owner_can_flip_it(self):
        now = self.rig.at(TUE)
        with self.assertRaises(killswitch.NotOwner):
            killswitch.set_switch(self.rig.store, True, "999", OWNER_ID, now)
        self.assertFalse(killswitch.is_on(self.rig.store))
        self.assertIs(killswitch.parse_command("/kill"), True)
        self.assertIs(killswitch.parse_command("/resume@mybot"), False)
        self.assertIsNone(killswitch.parse_command("hello"))

    def test_switch_replaces_the_recommendation_but_tracking_continues(self):
        killswitch.set_switch(self.rig.store, True, OWNER_ID, OWNER_ID, self.rig.at(TUE))
        res = self.rig.run(TUE)
        self.assertTrue(all(k == "kill_switch" for k in self.rig.kinds()))
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        self.assertEqual(self.rig.store.read("processed.json")["last_session"], "2022-03-07")  # shadow tracking ran
        killswitch.set_switch(self.rig.store, False, OWNER_ID, OWNER_ID, self.rig.at(D(2022, 3, 9)))
        self.rig.run(D(2022, 3, 9))
        self.assertTrue(set(self.rig.kinds()[3:]) <= {"nothing", "changes"})

    def test_switch_set_after_delivery_sends_one_stand_down(self):
        self.rig.run(TUE)
        killswitch.set_switch(self.rig.store, True, OWNER_ID, OWNER_ID, self.rig.at(TUE, 4))
        self.rig.run(TUE, hour=5)
        self.assertEqual(self.rig.kinds()[3:], ["stand_down"] * 3)
        self.rig.run(TUE, hour=6)
        self.assertEqual(len(self.rig.sent), 6)  # not repeated

    def test_switch_overrides_a_retry_in_the_same_run(self):
        self.rig.down = {("Partner", "telegram")}
        self.rig.run(TUE)
        killswitch.set_switch(self.rig.store, True, OWNER_ID, OWNER_ID, self.rig.at(TUE, 4))
        self.rig.down.clear()
        self.rig.run(TUE, hour=5)
        partner = [p["kind"] for n, c, p in self.rig.sent if n == "Partner"]
        self.assertEqual(partner, ["kill_switch"])  # the held-back trade message never went out


class Crashes(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.bootstrap()

    def tearDown(self):
        self.rig.tmp.cleanup()

    def test_crash_while_fetching_leaves_state_untouched_and_a_rerun_matches_a_clean_run(self):
        before = self.rig.store.version()
        self.rig.fetch_crash_after = 3
        with self.assertRaises(CrashHere):
            self.rig.run(TUE)
        self.assertEqual(self.rig.store.version(), before)
        self.rig.fetch_crash_after = None
        self.rig.run(TUE)
        clean = Rig()
        clean.bootstrap()
        clean.run(TUE)
        self.assertEqual(self.rig.rec(TUE), clean.rec(TUE))
        clean.tmp.cleanup()

    def test_crash_after_saving_before_sending_sends_once_afterwards(self):
        self.rig.fail[("Owner", "telegram")] = ["crash"]
        with self.assertRaises(CrashHere):
            self.rig.run(TUE)
        self.assertEqual(self.rig.sent, [])
        self.assertIsNotNone(self.rig.rec(TUE))              # state was saved before sending
        res = self.rig.run(TUE, hour=4)
        self.assertEqual(res.status, pipeline.FULLY_DELIVERED)
        self.assertFalse(res.computed)                       # not recomputed
        flags = {(n, c): p["repeat"] for n, c, p in self.rig.sent}
        self.assertTrue(flags[("Owner", "telegram")])        # may have arrived before the crash: tagged
        self.assertFalse(flags[("Owner", "email")])

    def test_crash_between_sending_and_recording_resends_tagged_repeat(self):
        self.rig.store.crash_when = lambda w, a: any(
            r.get("status") == "sent" and r.get("recipient") == "Owner" and r.get("channel") == "telegram"
            for r in a.get("deliveries.jsonl", []))
        with self.assertRaises(CrashHere):
            self.rig.run(TUE)
        self.assertEqual(len(self.rig.sent), 1)              # it really was delivered once
        self.rig.run(TUE, hour=4)
        owner_tg = [p["repeat"] for n, c, p in self.rig.sent if (n, c) == ("Owner", "telegram")]
        self.assertEqual(owner_tg, [False, True])            # the second copy is marked a repeat

    def test_overlapping_run_is_superseded_and_sends_nothing(self):
        other = StateStore(self.rig.store.root)
        original = self.rig.fetch

        def meddling_fetch(*a, **k):
            if not getattr(self, "_done", False):
                self._done = True
                other.commit(other.version(), writes={"other.json": {"x": 1}})
            return original(*a, **k)
        self.rig.ctx.fetch = meddling_fetch
        res = self.rig.run(TUE)
        self.assertEqual(res.status, "superseded")
        self.assertEqual(self.rig.sent, [])
        self.rig.ctx.fetch = original
        self.assertEqual(self.rig.run(TUE, hour=4).status, pipeline.FULLY_DELIVERED)


class Helpers(unittest.TestCase):
    def test_taint_affected(self):
        recs = [{"exec_session": "2026-03-03", "decided_on": "2026-03-02"},
                {"exec_session": "2026-03-10", "decided_on": "2026-03-09"}]
        self.assertEqual(pipeline.taint_affected(recs, {"TLT": D(2026, 3, 5)}), ["2026-03-10"])
        self.assertEqual(pipeline.taint_affected(recs, {}), [])


class LimitPrice(unittest.TestCase):
    def test_one_percent_either_side_of_the_close(self):
        from tr.pipeline import limit_price
        self.assertEqual(limit_price("buy", 500.0), 505.0)
        self.assertEqual(limit_price("sell", 89.0), 88.11)
