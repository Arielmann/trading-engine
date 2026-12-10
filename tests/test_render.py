import unittest

from tr.render import GLOSSARY, NAMES, TEXT, render

JARGON = ["sharpe", "drawdown", "sma", "rsi", "momentum", "volatility", "regime", "sleeve", "slippage",
          "דראודאון", "מומנטום", "תנודתיות", "שארפ"]
KINDS = ["changes", "nothing", "data_problem", "late", "kill_switch", "stand_down"]
REC = {"mode": "practice", "expires": "2026-12-11T14:30:00+00:00",
       "lines": [{"side": "buy", "ticker": "QQQ", "stop_pct": 0.1}, {"side": "sell", "ticker": "TLT", "stop_pct": None}],
       "net": [{"side": "buy", "ticker": "QQQ", "est_shares": 12}, {"side": "sell", "ticker": "TLT", "est_shares": 8}]}


def payload(kind, repeat=False, rec=REC):
    return {"kind": kind, "exec_session": "2026-12-11", "repeat": repeat, "recommendation": rec}


class Render(unittest.TestCase):
    def test_every_kind_in_both_languages_is_short_and_plain(self):
        for lang in ("en", "he"):
            for kind in KINDS:
                m = render(payload(kind, True), lang)
                self.assertLessEqual(len(m.lines), 6, (lang, kind))
                low = m.text.lower()
                for word in JARGON:
                    self.assertNotIn(word, low, (lang, kind, word))

    def test_changes_message_lists_each_trade_once_with_the_stop(self):
        m = render(payload("changes"), "en")
        self.assertIn("BUY 12 QQQ (US tech stocks fund). Sell it if it falls 10% below your price.", m.text)
        self.assertIn("SELL 8 TLT (long-term US government bonds fund)", m.text)
        self.assertIn("16:30 Israel time", m.text)  # 14:30 UTC in winter

    def test_summer_time_shows_the_local_open(self):
        rec = dict(REC, expires="2026-07-10T13:30:00+00:00")
        m = render(dict(payload("changes", rec=rec), exec_session="2026-07-10"), "en")
        self.assertIn("16:30 Israel time", m.text)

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
