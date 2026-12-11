"""Why each strategy trades: the four plain reasons behind the "Why?" card (spec A3a).

Every strategy must have all four reasons in every language, in plain words. The numbers in
the text (200 days, 10%, top 3, 5 days) must match the strategy's parameters; tests check that.
"""
from __future__ import annotations

from typing import Dict

KEYS = ("name", "why_buy", "when_sell", "why_works", "when_struggles")

RATIONALE: Dict[str, Dict[str, Dict[str, str]]] = {
    "S1": {
        "en": {
            "name": "Trend follower",
            "why_buy": "Its price rose above its average of the last 200 days. That usually means a long rise has started.",
            "when_sell": "The app watches the price for you. When it falls back below that average, your message will say SELL. Also at once if it drops 10% below what you paid.",
            "why_works": "Markets tend to keep moving the same way for months. We ride the long rises and step aside in long falls.",
            "when_struggles": "Choppy markets that go up and down without direction. Expect several small losses in a row.",
        },
        "he": {
            "name": "עוקב מגמה",
            "why_buy": "המחיר עלה מעל הממוצע שלו ב־200 הימים האחרונים. בדרך כלל זה סימן שהתחילה עלייה ארוכה.",
            "when_sell": "האפליקציה עוקבת אחרי המחיר בשבילך. כשהוא יורד חזרה מתחת לממוצע הזה, בהודעה יופיע מכירה. וגם מיד אם הוא יורד 10% מתחת למה ששילמת.",
            "why_works": "שווקים נוטים להמשיך באותו כיוון במשך חודשים. אנחנו עולים על העליות הארוכות וזזים הצידה בירידות הארוכות.",
            "when_struggles": "שווקים הפכפכים שעולים ויורדים בלי כיוון. צפויים כמה הפסדים קטנים ברצף.",
        },
    },
    "S2": {
        "en": {
            "name": "Monthly winners",
            "why_buy": "It was one of the 3 best performers of our 6 funds over the past year, and its price is still rising.",
            "when_sell": "Once a month the app checks for you whether it is still in the top 3. If not, your message will say SELL. Also at once if it drops 10% below what you paid.",
            "why_works": "Investments that did well over the past year tend to keep doing well for a while longer.",
            "when_struggles": "Sudden turns, when last year's leaders fall hard all at once.",
        },
        "he": {
            "name": "מנצחי החודש",
            "why_buy": "היא הייתה אחת מ־3 הקרנות הטובות מתוך 6 הקרנות שלנו בשנה האחרונה, והמחיר שלה עדיין עולה.",
            "when_sell": "פעם בחודש האפליקציה בודקת בשבילך אם היא עדיין ב־3 הטובות. אם לא, בהודעה יופיע מכירה. וגם מיד אם היא יורדת 10% מתחת למה ששילמת.",
            "why_works": "השקעות שהצליחו בשנה האחרונה נוטות להמשיך להצליח עוד זמן מה.",
            "when_struggles": "תפניות פתאומיות, כשהמובילות של השנה שעברה נופלות חזק בבת אחת.",
        },
    },
    "S3": {
        "en": {
            "name": "Dip buyer",
            "why_buy": "A fund that is rising over the long run had an unusually sharp drop in the last few days.",
            "when_sell": "The app watches it for you. Your message will say SELL as soon as the price bounces back, or after 5 trading days at most. Also at once if it drops 5% below what you paid.",
            "why_works": "Short sharp drops in a healthy market often bounce back within days.",
            "when_struggles": "When a small drop is the start of a real crash. The 5% safety rule limits the damage.",
        },
        "he": {
            "name": "קונה ירידות",
            "why_buy": "קרן שעולה לאורך זמן ירדה ירידה חדה במיוחד בימים האחרונים.",
            "when_sell": "האפליקציה עוקבת בשבילך. בהודעה יופיע מכירה ברגע שהמחיר מתאושש, או לכל המאוחר אחרי 5 ימי מסחר. וגם מיד אם היא יורדת 5% מתחת למה ששילמת.",
            "why_works": "ירידות קצרות וחדות בשוק בריא חוזרות פעמים רבות תוך כמה ימים.",
            "when_struggles": "כשירידה קטנה היא תחילתה של קריסה אמיתית. כלל הביטחון של 5% מגביל את הנזק.",
        },
    },
}


def why(family: str, lang: str = "en") -> Dict[str, str]:
    return RATIONALE[family][lang]
