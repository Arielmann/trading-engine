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

REGULAR_DAY = dt.timedelta(hours=6, minutes=30)  # 09:30-16:00 New York, used if the close time is missing
PRE_MARKET = dt.timedelta(hours=5, minutes=30)  # US pre-market opens 04:00 New York, the main market 09:30
LRI, RLI, PDI = "⁦", "⁧", "⁩"  # direction isolates

TEXT: Dict[str, Dict[str, str]] = {
    "en": {
        "head_practice": "Practice day, no real money",
        "head_live": "Trading day",
        "when": "Trade today between {start} and {end} Israel time. Not after that.",
        "limit_buy": "pay at most ${p}", "limit_sell": "accept at least ${p}",
        "buy": "BUY {n} {t}", "sell": "SELL {n} {t}",
        "stop": "Sell it if it falls {p}% below your price.",
        "changes_foot": "Numbers are estimates. Tap Done after you trade.",
        "hold": "Usually held {span}.",
        "how": ("How we know: we replayed this strategy on real prices from {first} to {last}. "
                "It made {n} trades. Half of them were held between {lo} and {hi}. "
                "The shortest was {short}, the longest {long}."),
        "too_few": "Not enough past trades yet to say how long this is usually held.",
        "unit_d": "{a}-{b} trading days", "unit_w": "{a}-{b} weeks", "unit_m": "{a}-{b} months",
        "one_d": "{a} trading days", "one_w": "{a} weeks", "one_m": "{a} months",
        "nothing": "No trades today. Keep what you hold.",
        "data_problem": "Don't act today. Our data had a problem and we are checking it.",
        "late": "This message came late. Don't trade on it. Tomorrow's message will be normal.",
        "kill_switch": "Paused. Don't trade today.",
        "stand_down": "Ignore the earlier message today. Do nothing.",
        "repeat": "Repeat of a message you may already have received.",
        "remind": "⏰ Late: SELL {n} {t} (was due {day})",
    },
    "he": {
        "head_practice": "יום תרגול, בלי כסף אמיתי",
        "head_live": "יום מסחר",
        "when": "לבצע היום בין {start} ל־{end} שעון ישראל. לא אחרי זה.",
        "limit_buy": "לשלם לכל היותר ${p}", "limit_sell": "לקבל לפחות ${p}",
        "buy": "קנייה: {n} {t}", "sell": "מכירה: {n} {t}",
        "stop": "למכור אם הוא יורד {p}% מתחת למחיר שלך.",
        "changes_foot": "המספרים הם הערכה. אחרי הביצוע לוחצים על בוצע.",
        "hold": "בדרך כלל מוחזק {span}.",
        "how": ("איך אנחנו יודעים: הרצנו את האסטרטגיה הזו על מחירים אמיתיים מ־{first} עד {last}. "
                "היו {n} עסקאות. חצי מהן הוחזקו בין {lo} ל־{hi}. "
                "הקצרה ביותר {short}, הארוכה ביותר {long}."),
        "too_few": "עדיין אין מספיק עסקאות עבר כדי לדעת כמה זמן בדרך כלל מחזיקים.",
        "unit_d": "{a}-{b} ימי מסחר", "unit_w": "{a}-{b} שבועות", "unit_m": "{a}-{b} חודשים",
        "one_d": "{a} ימי מסחר", "one_w": "{a} שבועות", "one_m": "{a} חודשים",
        "nothing": "אין פעולות היום. ממשיכים להחזיק את מה שיש.",
        "data_problem": "לא לפעול היום. הייתה בעיה בנתונים ואנחנו בודקים.",
        "late": "ההודעה הגיעה באיחור. לא לפעול לפיה. ההודעה של מחר תהיה רגילה.",
        "kill_switch": "מושהה. לא לסחור היום.",
        "stand_down": "להתעלם מההודעה הקודמת של היום. לא לעשות כלום.",
        "repeat": "חזרה על הודעה שאולי כבר קיבלת.",
        "remind": "⏰ באיחור: מכירה {n} {t} (היה צריך ב{day})",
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


def _unit(sessions: int) -> tuple:
    if sessions <= 10:
        return "d", 1
    if sessions <= 63:
        return "w", 5
    return "m", 21


def _len(sessions: int, lang: str) -> str:
    u, div = _unit(sessions)
    return TEXT[lang]["one_" + u].format(a=_ltr(str(max(1, round(sessions / div))), lang))


def hold_span(stats: Dict[str, Any], lang: str) -> str:
    """Typical holding range in the largest sensible unit, e.g. '3-12 weeks'."""
    u, div = _unit(stats["p75"])
    lo, hi = max(1, round(stats["p25"] / div)), max(1, round(stats["p75"] / div))
    if lo == hi:
        return TEXT[lang]["one_" + u].format(a=_ltr(str(hi), lang))
    return TEXT[lang]["unit_" + u].format(a=_ltr(str(lo), lang), b=_ltr(str(hi), lang))


def hold_hint(stats: Dict[str, Any] | None, lang: str) -> str | None:
    """The short line for the message, or None when there is not enough history to back it."""
    if not stats or stats.get("too_few_to_judge", True):
        return None
    return TEXT[lang]["hold"].format(span=hold_span(stats, lang))


def how_we_know(stats: Dict[str, Any] | None, lang: str) -> str:
    """The plain explanation behind the hint (dashboard "How do we know?")."""
    t = TEXT[lang]
    if not stats or stats.get("too_few_to_judge", True):
        return t["too_few"]
    return t["how"].format(first=_ltr(str(stats["first"]), lang), last=_ltr(str(stats["last"]), lang),
                           n=_ltr(str(stats["trades"]), lang), lo=_len(stats["p25"], lang), hi=_len(stats["p75"], lang),
                           short=_len(stats["shortest"], lang), long=_len(stats["longest"], lang))


def render(payload: Dict[str, Any], language: str = "en", tz: str = "Asia/Jerusalem") -> Message:
    t = TEXT[language]
    kind = payload["kind"]
    rec = payload.get("recommendation") or {}
    session = dt.date.fromisoformat(payload["exec_session"])
    head = t["head_live"] if rec.get("mode") == "live" else t["head_practice"]
    lines: List[str] = [f"{head} - {_day(session, language)}"]
    if payload.get("repeat"):
        lines.append(t["repeat"])
    if kind in ("changes", "nothing"):  # never on stop days: those say do nothing
        for r in payload.get("reminders", []):
            lines.append(t["remind"].format(n=_ltr(str(r["shares"]), language), t=_ltr(r["ticker"], language),
                                            day=_day(dt.date.fromisoformat(r["sell_since"]), language)))
    if kind == "changes":
        opens = dt.datetime.fromisoformat(rec["expires"]).astimezone(ZoneInfo(tz))
        ends = (dt.datetime.fromisoformat(rec["valid_until"]) if rec.get("valid_until")
                else dt.datetime.fromisoformat(rec["expires"]) + REGULAR_DAY).astimezone(ZoneInfo(tz))
        lines.append(t["when"].format(start=_ltr((opens - PRE_MARKET).strftime("%H:%M"), language),
                                       end=_ltr(ends.strftime("%H:%M"), language)))
        stops, owner = {}, {}
        for ln in rec.get("lines", []):
            if ln["side"] == "buy":
                owner.setdefault(ln["ticker"], ln.get("strategy"))
            if ln["side"] == "buy" and ln.get("stop_pct"):
                stops[ln["ticker"]] = round(ln["stop_pct"] * 100) if ln["stop_pct"] < 1 else round(ln["stop_pct"])
        for n in rec.get("net", []):
            row = t[n["side"]].format(n=_ltr(str(n["est_shares"]), language), t=_ltr(n["ticker"], language))
            name = NAMES[language].get(n["ticker"])
            if name:
                row += f" ({name})"
            if n.get("limit"):
                row += ", " + t["limit_" + n["side"]].format(p=_ltr(f"{n['limit']:,.2f}", language))
            if n["side"] == "buy" and n["ticker"] in stops:
                row += ". " + t["stop"].format(p=_ltr(str(stops[n["ticker"]]), language))
            if n["side"] == "buy":
                hint = hold_hint(rec.get("hold", {}).get(owner.get(n["ticker"])), language)
                if hint:
                    row += " " + hint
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


# ------------------------------------------------------------ Telegram answer buttons

BUTTONS = {"en": {"done": "✅ Done", "skipped": "Skipped", "different": "Different…", "open": "Open the app"},
           "he": {"done": "✅ בוצע", "skipped": "דילגתי", "different": "אחרת…", "open": "פתח את האפליקציה"}}


def telegram_buttons(payload: Dict[str, Any], language: str = "en", app_url: str | None = None) -> Dict[str, Any] | None:
    """Inline keyboard: one row per trade, so you can answer without opening the app.

    Done and Skipped answer at once (callback_data "a|<status>|<line id>", at most 64 bytes, a
    Telegram limit). Different opens the app at that trade, because it needs numbers typed in.
    Only trade messages get buttons; messages that say do nothing get none.
    """
    if payload.get("kind") != "changes":
        return None
    b = BUTTONS[language]
    rec = payload["recommendation"]
    rows = []
    for ln in rec.get("lines", []):
        lid = f"{payload['exec_session']}:{ln['strategy']}:{ln['side']}:{ln['ticker']}"
        label = f"{'BUY' if ln['side'] == 'buy' else 'SELL'} {ln['ticker']}"
        row = [{"text": f"{label}: {b['done']}", "callback_data": f"a|done|{lid}"},
               {"text": b["skipped"], "callback_data": f"a|skipped|{lid}"}]
        if app_url:
            row.append({"text": b["different"], "url": f"{app_url}#{lid}"})
        for btn in row:
            if "callback_data" in btn:
                assert len(btn["callback_data"].encode()) <= 64, btn
        rows.append(row)
    if app_url:
        rows.append([{"text": b["open"], "url": app_url}])
    return {"inline_keyboard": rows}
