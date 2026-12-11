"""Your to-do list and your real holdings (spec A3b, owner's request 2026-12-11).

The system keeps its own practice portfolio, which assumes every recommendation was followed.
You may not follow all of them, so the app also keeps YOUR holdings, built only from your answers.

- Every recommended trade stays on the to-do list until you answer it: Done, Done differently,
  or Skipped. Nothing expires, so you can answer days later, and change an answer later too
  (the newest answer counts).
- A sell for something you don't hold (because you skipped the buy) is answered for you:
  "Nothing to do". A sell for less than recommended is shown with your real number.
- Answers never reach the strategies or their evaluation (tests/test_isolation.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from tr.journal import Entry, JournalError, Recommendation, record_done, replay

DONE, DIFFERENT, SKIPPED, NOT_HELD = "done", "different", "skipped", "not_held"


def line_id(exec_session: str, strategy: str, side: str, ticker: str) -> str:
    return f"{exec_session}:{strategy}:{side}:{ticker}"


@dataclass(frozen=True)
class Answer:
    line: str  # line_id
    status: str  # done, different, skipped
    answered_at: str  # ISO 8601 with time zone; the newest answer for a line counts
    shares: Optional[int] = None  # for "different"
    price: Optional[float] = None
    total: Optional[float] = None


@dataclass
class Item:
    line: str
    exec_session: str
    strategy: str
    side: str
    ticker: str
    shares: int  # what we suggest now: for a sell, never more than you hold
    recommended: int
    status: Optional[str]  # None = waiting for your answer
    note: Optional[str] = None  # "you_hold_fewer"
    valid_until: Optional[str] = None  # after this the trade should not be placed any more

    def expired(self, now: str) -> bool:
        """Too late to place it. Still waits for an answer: Done (if you did it in time) or Skipped."""
        from tr.journal import parse_time
        return self.valid_until is not None and parse_time(now) > parse_time(self.valid_until)


def _items(recs: Iterable[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    out = []
    for rec in recs:
        if rec.get("kind") != "changes":
            continue
        for ln in rec.get("lines", []):
            out.append((rec, ln))
    return out


def build(recs: Iterable[Dict[str, Any]], answers: Iterable[Answer],
          official_opens: Dict[Tuple[str, str], float]) -> Tuple[List[Item], List[Entry]]:
    """Return every item (oldest first) and the journal entries your answers imply.

    official_opens[(exec_session, ticker)] is the opening price, used when you give none.
    Items are worked through in time order, so a sell sees what you really held at that point.
    """
    latest: Dict[str, Answer] = {}
    for a in sorted(answers, key=lambda a: a.answered_at):
        latest[a.line] = a
    pairs = sorted(_items(recs), key=lambda p: (p[0]["exec_session"], p[1]["side"] != "sell"))
    items: List[Item] = []
    entries: List[Entry] = []
    for rec, ln in pairs:
        sess, strat, side, tkr = rec["exec_session"], ln["strategy"], ln["side"], ln["ticker"]
        lid = line_id(sess, strat, side, tkr)
        n = ln["est_shares"]
        item = Item(lid, sess, strat, side, tkr, n, n, None, valid_until=rec.get("valid_until"))
        if side == "sell":
            books, _ = replay(entries)
            held = sum(l.shares for l in books.get((strat, tkr), []))
            if held == 0:
                item.shares, item.status = 0, NOT_HELD
                items.append(item)
                continue
            if held < n:
                item.shares, item.note = held, "you_hold_fewer"
        a = latest.get(lid)
        if a is not None:
            item.status = a.status
            if a.status in (DONE, DIFFERENT):
                r = Recommendation(lid, tkr, side, item.shares, strat, rec["expires"])
                try:
                    entries.append(record_done(r, a.answered_at, official_opens.get((sess, tkr)),
                                               a.price, a.total, a.shares if a.status == DIFFERENT else None))
                except JournalError:
                    item.status = None  # no price known yet: stays on the list
        items.append(item)
    return items, entries


def waiting(items: List[Item]) -> List[Item]:
    """The to-do list: unanswered items, newest first."""
    return sorted((i for i in items if i.status is None), key=lambda i: i.exec_session, reverse=True)


def holdings(entries: List[Entry]) -> Dict[Tuple[str, str], int]:
    books, _ = replay(entries)
    return {k: sum(l.shares for l in lots) for k, lots in books.items()}


# ------------------------------------------------------------ your positions and reminders

KEEP, SELL_NOW, OVERDUE = "keep", "sell_now", "overdue"


@dataclass
class Position:
    strategy: str
    ticker: str
    shares: int
    bought_on: str  # the trade day of the first buy still held
    sessions_held: int
    status: str  # keep / sell_now / overdue
    sell_since: Optional[str] = None  # trade day the sell was first recommended


def my_positions(items: List[Item], entries: List[Entry], sessions: List[str], today: str) -> List[Position]:
    """Everything you really hold, with what to do about it.

    keep      the system still holds it too: nothing to do; the next message will say when to sell.
    sell_now  a sell for it is waiting for your answer, recommended for today or the next session.
    overdue   a sell was recommended on an earlier day and you have not sold (or you answered
              Skipped): you are holding something the system already left. Reminded every day.
    sessions is the trading calendar (ISO dates), used to count how long you have held.
    """
    held = holdings(entries)
    first_buy: Dict[Tuple[str, str], str] = {}
    for e in sorted(entries, key=lambda e: e.timestamp):
        k = (e.strategy, e.ticker)
        if e.side == "buy" and k not in first_buy:
            first_buy[k] = e.timestamp[:10]
        if e.side == "sell" and k not in held:
            first_buy.pop(k, None)
    open_sells: Dict[Tuple[str, str], str] = {}
    for i in items:
        if i.side == "sell" and i.status in (None, SKIPPED):
            open_sells.setdefault((i.strategy, i.ticker), i.exec_session)
        if i.side == "sell" and i.status in (DONE, DIFFERENT):
            open_sells.pop((i.strategy, i.ticker), None)
    out = []
    for (strat, tkr), n in sorted(held.items()):
        bought = first_buy.get((strat, tkr), today)
        count = sum(1 for s in sessions if bought <= s <= today)
        since = open_sells.get((strat, tkr))
        status = KEEP if since is None else (SELL_NOW if since >= today else OVERDUE)
        out.append(Position(strat, tkr, n, bought, count, status, since))
    return out


def reminders(positions: List[Position]) -> List[Position]:
    """Positions to mention at the top of every message until you act: overdue sells first."""
    return sorted((p for p in positions if p.status == OVERDUE), key=lambda p: p.sell_since or "")
