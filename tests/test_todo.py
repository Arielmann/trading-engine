import unittest

from tr import todo
from tr.todo import Answer, build, holdings, line_id, waiting

OPEN = "2026-12-11T14:30:00+00:00"


def rec(day, lines):
    return {"kind": "changes", "exec_session": day, "expires": f"{day}T14:30:00+00:00",
            "lines": [dict(strategy=s, side=side, ticker=t, est_shares=n) for s, side, t, n in lines]}


BUY = rec("2026-12-01", [("S1", "buy", "QQQ", 12), ("S2", "buy", "GLD", 5)])
SELL = rec("2026-12-09", [("S1", "sell", "QQQ", 12), ("S2", "sell", "GLD", 5)])
OPENS = {("2026-12-01", "QQQ"): 500.0, ("2026-12-01", "GLD"): 200.0,
         ("2026-12-09", "QQQ"): 520.0, ("2026-12-09", "GLD"): 190.0}


def ans(day, s, side, t, status, at="2026-12-10T08:00:00+02:00", **kw):
    return Answer(line_id(day, s, side, t), status, at, **kw)


class Todo(unittest.TestCase):
    def test_unanswered_items_wait_with_no_time_limit(self):
        items, entries = build([BUY], [], OPENS)
        self.assertEqual(len(waiting(items)), 2)
        self.assertEqual(entries, [])

    def test_done_records_the_trade_at_the_open_price(self):
        items, entries = build([BUY], [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE)], OPENS)
        self.assertEqual(len(waiting(items)), 1)
        self.assertEqual((entries[0].shares, entries[0].price, entries[0].estimated), (12, 500.0, True))
        self.assertEqual(holdings(entries), {("S1", "QQQ"): 12})

    def test_sell_of_something_you_skipped_needs_nothing(self):
        a = [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE), ans("2026-12-01", "S2", "buy", "GLD", todo.SKIPPED)]
        items, _ = build([BUY, SELL], a, OPENS)
        gld = [i for i in items if i.ticker == "GLD" and i.side == "sell"][0]
        self.assertEqual(gld.status, todo.NOT_HELD)
        self.assertEqual([i.ticker for i in waiting(items)], ["QQQ"])

    def test_sell_is_capped_at_what_you_really_bought(self):
        a = [ans("2026-12-01", "S1", "buy", "QQQ", todo.DIFFERENT, shares=7, price=501.0)]
        items, _ = build([BUY, SELL], a, OPENS)
        q = [i for i in items if i.ticker == "QQQ" and i.side == "sell"][0]
        self.assertEqual((q.shares, q.recommended, q.note), (7, 12, "you_hold_fewer"))

    def test_answer_days_later_and_change_it_later(self):
        a = [ans("2026-12-01", "S1", "buy", "QQQ", todo.SKIPPED, at="2026-12-02T09:00:00+02:00"),
             ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE, at="2026-12-08T21:00:00+02:00", price=498.0)]
        items, entries = build([BUY], a, OPENS)
        self.assertEqual(entries[0].price, 498.0)
        self.assertFalse(entries[0].estimated)
        self.assertEqual(entries[0].timestamp, "2026-12-01T14:30:00+00:00")  # the trade day, not the tap day

    def test_full_round_trip_leaves_nothing_held(self):
        a = [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE), ans("2026-12-09", "S1", "sell", "QQQ", todo.DONE)]
        _, entries = build([BUY, SELL], a, OPENS)
        self.assertEqual(holdings(entries), {})

    def test_no_price_yet_keeps_it_on_the_list(self):
        items, entries = build([BUY], [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE)], {})
        self.assertIn("QQQ", [i.ticker for i in waiting(items)])
        self.assertEqual(entries, [])

    def test_item_expires_at_the_close_but_stays_on_the_list(self):
        r = dict(BUY, valid_until="2026-12-01T21:00:00+00:00")
        items, _ = build([r], [], OPENS)
        self.assertFalse(items[0].expired("2026-12-01T22:59:00+02:00"))
        self.assertTrue(items[0].expired("2026-12-01T23:01:00+02:00"))
        self.assertEqual(len(waiting(items)), 2)

    def test_days_without_trades_add_nothing(self):
        items, _ = build([{"kind": "nothing", "exec_session": "2026-12-02"}], [], OPENS)
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()


class Positions(unittest.TestCase):
    SESS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08",
            "2026-12-09", "2026-12-10", "2026-12-11"]

    def run_(self, answers, today):
        items, entries = build([BUY, SELL], answers, OPENS)
        return todo.my_positions(items, entries, self.SESS, today)

    def test_before_the_sell_you_just_keep(self):
        items, entries = build([BUY], [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE)], OPENS)
        [p] = todo.my_positions(items, entries, self.SESS, "2026-12-04")
        self.assertEqual((p.ticker, p.shares, p.status, p.sessions_held), ("QQQ", 12, todo.KEEP, 4))
        self.assertEqual(todo.reminders([p]), [])

    def test_sell_day_says_sell_now(self):
        [p] = self.run_([ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE)], "2026-12-09")
        self.assertEqual(p.status, todo.SELL_NOW)

    def test_unanswered_sell_becomes_a_daily_reminder(self):
        [p] = self.run_([ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE)], "2026-12-11")
        self.assertEqual((p.status, p.sell_since), (todo.OVERDUE, "2026-12-09"))
        self.assertEqual(todo.reminders([p]), [p])

    def test_skipping_a_sell_still_reminds_you(self):
        a = [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE), ans("2026-12-09", "S1", "sell", "QQQ", todo.SKIPPED)]
        [p] = self.run_(a, "2026-12-11")
        self.assertEqual(p.status, todo.OVERDUE)

    def test_selling_ends_the_reminders(self):
        a = [ans("2026-12-01", "S1", "buy", "QQQ", todo.DONE), ans("2026-12-09", "S1", "sell", "QQQ", todo.DONE)]
        self.assertEqual(self.run_(a, "2026-12-11"), [])
