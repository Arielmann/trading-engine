import unittest

from tr.rationale import KEYS, RATIONALE
from tr.strategies import specs
from test_render import JARGON, has_word


class Rationale(unittest.TestCase):
    def test_every_strategy_has_all_reasons_in_both_languages(self):
        families = {c.FAMILY for c in vars(specs).values() if isinstance(c, type) and hasattr(c, "FAMILY")}
        self.assertEqual(set(RATIONALE), families)
        for fam, langs in RATIONALE.items():
            for lang in ("en", "he"):
                self.assertEqual(set(langs[lang]), set(KEYS), (fam, lang))
                for k, v in langs[lang].items():
                    self.assertTrue(v.strip(), (fam, lang, k))
                    for w in JARGON:
                        self.assertFalse(has_word(v, w), (fam, lang, k, w))

    def test_numbers_in_the_text_match_each_language(self):
        import re
        for fam, langs in RATIONALE.items():
            for k in KEYS:
                en = re.findall(r"\d+", langs["en"][k])
                he = re.findall(r"\d+", langs["he"][k])
                self.assertEqual(sorted(en), sorted(he), (fam, k))

    def test_the_app_does_the_checking_not_you(self):
        for fam in RATIONALE:
            self.assertIn("SELL", RATIONALE[fam]["en"]["when_sell"], fam)
            self.assertIn("for you", RATIONALE[fam]["en"]["when_sell"], fam)
            self.assertIn("בשבילך", RATIONALE[fam]["he"]["when_sell"], fam)
            self.assertNotIn("We check", RATIONALE[fam]["en"]["when_sell"], fam)

    def test_numbers_match_the_strategy_settings(self):
        """If a strategy setting changes, this fails until the explanation is updated too."""
        P1, P2, P3 = specs.TrendFollower.PARAMS, specs.MonthlyWinners.PARAMS, specs.DipBuyer.PARAMS
        R = {f: RATIONALE[f]["en"] for f in RATIONALE}
        self.assertIn(f"last {P1['sma']} days", R["S1"]["why_buy"])
        self.assertIn(f"{round(P1['stop'] * 100)}% below", R["S1"]["when_sell"])
        self.assertIn(f"{P2['top']} best", R["S2"]["why_buy"])
        self.assertIn(f"top {P2['top']}", R["S2"]["when_sell"])
        self.assertIn(f"{round(P2['stop'] * 100)}% below", R["S2"]["when_sell"])
        self.assertIn(f"{P3['max_closes']} trading days", R["S3"]["when_sell"])
        self.assertIn(f"{round(P3['stop'] * 100)}% below", R["S3"]["when_sell"])
        self.assertIn(f"{round(P3['stop'] * 100)}% safety", R["S3"]["when_struggles"])


if __name__ == "__main__":
    unittest.main()
