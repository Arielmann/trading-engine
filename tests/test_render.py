import unittest

from tr.render import GLOSSARY, NAMES, TEXT, render

JARGON = ["sharpe", "drawdown", "sma", "rsi", "momentum", "volatility", "regime", "sleeve", "slippage",
          "דראודאון", "מומנטום", "תנודתיות", "שארפ"]
def has_word(text, word):
    import re
    return re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text.lower()) is not None


KINDS = ["changes", "nothing", "data_problem", "late", "kill_switch", "stand_down"]
REC = {"mode": "practice", "expires": "2026-12-11T14:30:00+00:00",
       "lines": [{"side": "buy", "ticker": "QQQ", "stop_pct": 0.1}, {"side": "sell", "ticker": "TLT", "stop_pct": None}],
       "net": [{"side": "buy", "ticker": "QQQ", "est_shares": 12, "limit": 512.40},
               {"side": "sell", "ticker": "TLT", "est_shares": 8, "limit": 88.11}],
       "valid_until": "2026-12-11T21:00:00+00:00"}


def payload(kind, repeat=False, rec=REC):
    return {"kind": kind, "exec_session": "2026-12-11", "repeat": repeat, "recommendation": rec}


class Render(unittest.TestCase):
    def test_every_kind_in_both_languages_is_short_and_plain(self):
        for lang in ("en", "he"):
            for kind in KINDS:
                m = render(payload(kind, True), lang)
                self.assertLessEqual(len(m.lines), 6, (lang, kind))
                for word in JARGON:
                    self.assertFalse(has_word(m.text, word), (lang, kind, word))

    def test_changes_message_lists_each_trade_once_with_the_stop(self):
        m = render(payload("changes"), "en")
        self.assertIn("BUY 12 QQQ (US tech stocks fund), pay at most $512.40. Sell it if it falls 10% below your price.", m.text)
        self.assertIn("SELL 8 TLT (long-term US government bonds fund), accept at least $88.11", m.text)
        self.assertIn("Trade today between 11:00 and 23:00 Israel time. Not after that.", m.text)

    def test_summer_time_and_early_close(self):
        rec = dict(REC, expires="2026-07-10T13:30:00+00:00", valid_until="2026-07-10T20:00:00+00:00")
        m = render(dict(payload("changes", rec=rec), exec_session="2026-07-10"), "en")
        self.assertIn("between 11:00 and 23:00 Israel time", m.text)
        rec = dict(REC, valid_until="2026-11-27T18:00:00+00:00", expires="2026-11-27T14:30:00+00:00")
        self.assertIn("and 20:00 Israel time", render(payload("changes", rec=rec), "en").text)  # half day

    def test_repeat_is_marked_on_the_second_line(self):
        self.assertIn("Repeat", render(payload("nothing", True), "en").lines[1])
        self.assertNotIn("Repeat", render(payload("nothing", False), "en").text)

    def test_live_mode_header_differs_from_practice(self):
        live = render(payload("nothing", rec=dict(REC, mode="live")), "en")
        self.assertIn(TEXT["en"]["head_live"], live.lines[0])
        self.assertIn(TEXT["en"]["head_practice"], render(payload("nothing"), "en").lines[0])

    def test_hebrew_keeps_tickers_and_numbers_left_to_right(self):
        m = render(payload("changes"), "he")
        self.assertIn("⁦QQQ⁩", m.text)
        self.assertIn("⁦12⁩", m.text)
        for ln in m.lines:  # every line is its own right-to-left paragraph
            self.assertIn("⁧" + ln, m.text)

    def test_email_subject_has_no_control_characters(self):
        for kind in KINDS:
            subj = render(payload(kind), "he").subject
            self.assertFalse(any(c in subj for c in "⁦⁧⁩"))

    def test_non_trade_messages_tell_you_to_do_nothing_or_not_act(self):
        for kind in ["data_problem", "late", "kill_switch", "stand_down"]:
            body = render(payload(kind), "en").lines[1].lower()
            self.assertTrue("don't" in body or "do nothing" in body, kind)

    def test_no_trade_is_ever_dropped_from_a_long_message(self):
        tickers = ["QQQ", "SPY", "IWM", "EFA", "TLT", "GLD"]
        net = [{"side": "buy", "ticker": t, "est_shares": 3} for t in tickers]
        m = render(payload("changes", rec=dict(REC, net=net, lines=[])), "en")
        for t in tickers:
            self.assertIn(t, m.text)

    def test_every_fund_has_a_plain_name_and_every_term_a_glossary_entry(self):
        for lang in ("en", "he"):
            for t in ["QQQ", "SPY", "IWM", "EFA", "TLT", "GLD", "SHV"]:
                self.assertIn(t, NAMES[lang])
        self.assertEqual(set(GLOSSARY["en"]), set(GLOSSARY["he"]))
        self.assertTrue({"fund", "stop", "open", "practice", "estimate"} <= set(GLOSSARY["en"]))

    def test_both_languages_have_the_same_keys(self):
        self.assertEqual(set(TEXT["en"]), set(TEXT["he"]))


if __name__ == "__main__":
    unittest.main()


class HoldHint(unittest.TestCase):

    def stats(self, holds):
        from tr.formulas import holding_stats
        return holding_stats(holds, "2007-04", "2025-11")

    def test_measured_range_appears_in_the_message(self):
        st = self.stats([15, 20, 30, 40, 45, 50, 60, 55] * 3)  # 24 trades
        rec = dict(REC, hold={"trend": st}, lines=[dict(REC["lines"][0], strategy="trend")])
        m = render(payload("changes", rec=rec), "en")
        self.assertIn("Usually held 4-10 weeks.", m.text)

    def test_no_hint_without_enough_trades(self):
        rec = dict(REC, hold={"trend": self.stats([20] * 5)}, lines=[dict(REC["lines"][0], strategy="trend")])
        self.assertNotIn("Usually held", render(payload("changes", rec=rec), "en").text)
        from tr.render import how_we_know
        self.assertIn("Not enough past trades", how_we_know(self.stats([20] * 5), "en"))

    def test_units_follow_the_length(self):
        from tr.render import hold_span
        self.assertEqual(hold_span(self.stats([2, 3, 4, 5] * 6), "en"), "2-4 trading days")
        self.assertEqual(hold_span(self.stats([60, 100, 150, 200] * 6), "en"), "3-7 months")

    def test_explanation_names_the_period_and_the_count(self):
        from tr.render import how_we_know
        text = how_we_know(self.stats([15, 20, 30, 40, 45, 50, 60, 55] * 3), "en")
        self.assertIn("from 2007-04 to 2025-11", text)
        self.assertIn("24 trades", text)
        self.assertIn("Half of them were held between", text)
        he = how_we_know(self.stats([15, 20, 30, 40] * 6), "he")
        self.assertIn("⁦24⁩", he)


class Reminders(unittest.TestCase):
    R = [{"ticker": "GLD", "shares": 5, "sell_since": "2026-12-09"}]

    def test_reminder_repeats_on_normal_days(self):
        for kind in ("nothing", "changes"):
            p = dict(payload(kind), reminders=self.R)
            self.assertIn("\u23f0 Late: SELL 5 GLD (was due Wed 9 Dec)", render(p, "en").text)

    def test_no_reminder_on_days_we_say_do_nothing(self):
        for kind in ("data_problem", "kill_switch", "stand_down", "late"):
            self.assertNotIn("\u23f0", render(dict(payload(kind), reminders=self.R), "en").text)


class TelegramButtons(unittest.TestCase):
    REC2 = dict(REC, lines=[{"strategy": "S1", "side": "buy", "ticker": "QQQ", "stop_pct": 0.1},
                            {"strategy": "S2", "side": "sell", "ticker": "TLT", "stop_pct": None}])

    def test_one_row_per_trade_with_done_and_skipped(self):
        from tr.render import telegram_buttons
        kb = telegram_buttons(payload("changes", rec=self.REC2), "en", "https://app.example")
        rows = kb["inline_keyboard"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][0]["callback_data"], "a|done|2026-12-11:S1:buy:QQQ")
        self.assertEqual(rows[1][1]["callback_data"], "a|skipped|2026-12-11:S2:sell:TLT")
        self.assertEqual(rows[0][2]["url"], "https://app.example#2026-12-11:S1:buy:QQQ")

    def test_line_ids_match_the_to_do_list(self):
        from tr.render import telegram_buttons
        from tr.todo import line_id
        kb = telegram_buttons(payload("changes", rec=self.REC2), "he")
        self.assertEqual(kb["inline_keyboard"][0][0]["callback_data"].split("|", 2)[2],
                         line_id("2026-12-11", "S1", "buy", "QQQ"))

    def test_no_buttons_when_there_is_nothing_to_do(self):
        from tr.render import telegram_buttons
        for kind in ("nothing", "data_problem", "late", "kill_switch", "stand_down"):
            self.assertIsNone(telegram_buttons(payload(kind), "en"))
