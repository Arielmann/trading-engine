"""Turn a structured recommendation payload into the message a person reads (spec A2, stage 3).

Rules the tests enforce: at most 6 lines, plain words (no trading jargon), the first line says
whether to act, tickers and numbers keep their left-to-right order inside Hebrew text.
Only plain text is produced, so there is nothing to escape for Telegram or email.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

LRI, RLI, PDI = "⁦", "⁧", "⁩"  # direction isolates

TEXT: Dict[str, Dict[str, str]] = {
    "en": {
        "head_practice": "Practice day, no real money",
        "head_live": "Trading day",
        "when": "Place before the open: {time} Israel time.",
        "buy": "BUY {n} {t}", "sell": "SELL {n} {t}",
        "stop": "Sell it if it falls {p}% below your price.",
        "changes_foot": "Numbers are estimates. Tap Done after you trade.",
        "nothing": "No trades today. Keep what you hold.",
        "data_problem": "Don't act today. Our data had a problem and we are checking it.",
        "late": "This message came late. Don't trade on it. Tomorrow's message will be normal.",
        "kill_switch": "Paused. Don't trade today.",
        "stand_down": "Ignore the earlier message today. Do nothing.",
        "repeat": "Repeat of a message you may already have received.",
    },
    "he": {
        "head_practice": "יום תרגול, בלי כסף אמיתי",
        "head_live": "יום מסחר",
        "when": "להזין לפני הפתיחה: {time} שעון ישראל.",
        "buy": "קנייה: {n} {t}", "sell": "מכירה: {n} {t}",
        "stop": "למכור אם הוא יורד {p}% מתחת למחיר שלך.",
        "changes_foot": "המספרים הם הערכה. אחרי הביצוע לוחצים על בוצע.",
        "nothing": "אין פעולות היום. ממשיכים להחזיק את מה שיש.",
        "data_problem": "לא לפעול היום. הייתה בעיה בנתונים ואנחנו בודקים.",
        "late": "ההודעה הגיעה באיחור. לא לפעול לפיה. ההודעה של מחר תהיה רגילה.",
        "kill_switch": "מושהה. לא לסחור היום.",
        "stand_down": "להתעלם מההודעה הקודמת של היום. לא לעשות כלום.",
        "repeat": "חזרה על הודעה שאולי כבר קיבלת.",
    },
}
# Plain names for every fund we can recommend; the glossary explains "fund" itself.
NAMES = {
    "en": {"QQQ": "US tech stocks fund", "SPY": "500 biggest US companies fund", "IWM": "small US companies fund",
           "EFA": "stocks outside the US fund", "TLT": "long-term US government bonds fund", "GLD": "gold fund",
           "SHV": "cash-like fund"},
    "he": {"QQQ": "קרן מניות טכנולוגיה אמריקאית", "SPY": "קרן 500 החברות הגדולות בארה״ב",
           "IWM": "קרן חברות קטנות בארה״ב", "EFA": "קרן מניות מחוץ לארה״ב",
           "TLT": "קרן אג״ח ממשלתי ארוך טווח בארה״ב", "GLD": "קרן זהב", "SHV": "קרן דמוית מזומן"},
}

# Every word the app uses that a non-trader would not know. The dashboard shows these behind the "?" button.
GLOSSARY = {
    "en": {
        "fund": "A fund holds many investments in one package. You buy it like a single share.",
        "stop": "A safety rule: if the price falls this far below what you paid, you sell, so a bad trade cannot grow.",
        "open": "The moment the US stock market starts trading each day: 16:30 Israel time.",
        "practice": "The system pretends to trade, so you can watch how it does without risking money.",
        "estimate": "The exact price is only known when the market opens, so shares and prices are close guesses.",
        "bond": "A loan to a government or company that pays interest. Usually calmer than stocks.",
    },
    "he": {
        "fund": "קרן מחזיקה הרבה השקעות בחבילה אחת. קונים אותה כמו מניה אחת.",
        "stop": "כלל ביטחון: אם המחיר יורד עד כאן מתחת למה ששילמת, מוכרים, כדי שעסקה גרועה לא תתגדל.",
        "open": "הרגע שבו שוק המניות האמריקאי מתחיל לסחור בכל יום: 16:30 שעון ישראל.",
        "practice": "המערכת מדמה מסחר, כדי שתוכלו לראות איך היא מצליחה בלי לסכן כסף.",
        "estimate": "המחיר המדויק ידוע רק בפתיחת השוק, ולכן הכמות והמחיר הם הערכה קרובה.",
        "bond": "הלוואה לממשלה או לחברה שמשלמת ריבית. בדרך כלל רגועה יותר ממניות.",
    },
}

DAYS = {"en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "he": ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]}
MONTHS = {"en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
          "he": ["ינו׳", "פבר׳", "מרץ", "אפר׳", "מאי", "יוני", "יולי", "אוג׳", "ספט׳", "אוק׳", "נוב׳", "דצמ׳"]}


@dataclass
class Message:
    subject: str
    text: str
    lines: List[str]


def _ltr(s: str, lang: str) -> str:
    """Keep tickers and numbers in reading order inside right-to-left text."""
    return f"{LRI}{s}{PDI}" if lang == "he" else s


def _day(d: dt.date, lang: str) -> str:
    return f"{DAYS[lang][d.weekday()]} {_ltr(f'{d.day} {MONTHS[lang][d.month - 1]}', lang)}"


def render(payload: Dict[str, Any], language: str = "en", tz: str = "Asia/Jerusalem") -> Message:
    t = TEXT[language]
    kind = payload["kind"]
    rec = payload.get("recommendation") or {}
    session = dt.date.fromisoformat(payload["exec_session"])
    head = t["head_live"] if rec.get("mode") == "live" else t["head_practice"]
    lines: List[str] = [f"{head} - {_day(session, language)}"]
    if payload.get("repeat"):
        lines.append(t["repeat"])
    if kind == "changes":
        opens = dt.datetime.fromisoformat(rec["expires"]).astimezone(ZoneInfo(tz))
        lines.append(t["when"].format(time=_ltr(opens.strftime("%H:%M"), language)))
        stops = {}
        for ln in rec.get("lines", []):
            if ln["side"] == "buy" and ln.get("stop_pct"):
                stops[ln["ticker"]] = round(ln["stop_pct"] * 100) if ln["stop_pct"] < 1 else round(ln["stop_pct"])
        for n in rec.get("net", []):
            row = t[n["side"]].format(n=_ltr(str(n["est_shares"]), language), t=_ltr(n["ticker"], language))
            name = NAMES[language].get(n["ticker"])
            if name:
                row += f" ({name})"
            if n["side"] == "buy" and n["ticker"] in stops:
                row += ". " + t["stop"].format(p=_ltr(str(stops[n["ticker"]]), language))
            lines.append(row)
        lines.append(t["changes_foot"])
    else:
        lines.append(t[kind])
    # never cut lines: a dropped trade is worse than a long message
    text = "\n".join(lines)
    if language == "he":
        text = "\n".join(RLI + ln + PDI for ln in lines)
    subject = lines[0] if kind == "changes" else f"{lines[0]} - {t[kind]}"
    return Message(subject=subject.replace(LRI, "").replace(PDI, "").replace(RLI, ""), text=text, lines=lines)
