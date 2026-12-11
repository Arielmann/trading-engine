"""The daily run (spec B9). Data in, recommendation out, with every failure handled calmly.

Order of operations: read state, compute (idempotent), commit state, then send and record
each delivery. Nothing is sent before the state is saved, and a crash at any point leaves
a state the next run can continue from. This module never renders text: it produces
structured recommendations; stage 3 turns them into messages.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import killswitch, portfolio
from .config import Config, Recipient
from .data import gate as data_gate
from .data.calendar import Calendar
from .data.model import History
from .data.series import data_hash
from .delivery import AUTH, FAILED, SENT, UNKNOWN, fetch_with_retry, send_with_retry
from .harness.backtest import Runner
from .harness.ledger import SleeveLedger
from .roster import (ACTIVE, CANDIDATE, PAUSED, RETIRED, VALIDATING, Expected, Roster)
from .state import StaleState, StateStore
from .strategies import specs as S

# heartbeat statuses (spec B9)
FULLY_DELIVERED, PARTIALLY_DELIVERED, MARKET_CLOSED, FAILED_RUN = (
    "fully_delivered", "partially_delivered", "market_closed", "failed")
HEALTHY = {FULLY_DELIVERED, MARKET_CLOSED}

DUE_WITHIN = dt.timedelta(hours=24)
HISTORY_DAYS = 1100
WARM_UP_SESSIONS = 400
CHANNELS = ("telegram", "email")
NEEDED = sorted({S.CASH_PROXY, "SPY"} | {t for cls in S.STRATEGIES.values() for t in cls.UNIVERSE})


class NotSetUp(RuntimeError):
    pass


@dataclass
class FamilyStart:
    version: str
    expected: Expected
    gate_passed: bool
    holdout_status: str


@dataclass
class Context:
    cfg: Config
    cal: Calendar
    store: StateStore
    fetch: Callable[[str, dt.date, dt.date], History]
    fetch_second: Callable[[str, dt.date, dt.date], History]
    send: Callable[[Recipient, str, Dict[str, Any]], None]
    heartbeat: Callable[[str, str], None]
    alert: Callable[[str], None]
    sleep: Callable[[float], None] = time.sleep
    code_commit: str = field(default_factory=lambda: os.environ.get("GIT_COMMIT", "unknown"))


@dataclass
class RunResult:
    status: str
    exec_session: Optional[dt.date] = None
    kind: Optional[str] = None
    computed: bool = False
    reached: List[str] = field(default_factory=list)
    unreached: List[str] = field(default_factory=list)
    alerts: List[str] = field(default_factory=list)


def config_fingerprint(cfg: Config) -> str:
    keys = (cfg.drawdown_limit, cfg.paper_capital, cfg.slippage_bps, cfg.commission_per_trade,
            cfg.message_mode, [(o.date.isoformat(), o.reason) for o in cfg.calendar_overrides])
    return hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()[:12]


def _cfg_values(cfg: Config) -> Dict[str, Any]:
    return {"slippage_bps": cfg.slippage_bps, "commission_per_trade": cfg.commission_per_trade,
            "paper_capital": cfg.paper_capital}


# ---------------------------------------------------------------- setting up

def bootstrap(store: StateStore, cfg: Config, cal: Calendar, histories: Dict[str, History],
              starts: Dict[str, FamilyStart], start_session: dt.date) -> int:
    """Create ledgers and the roster for strategies that passed their checks.

    Run once, in CI, on real data. Strategies that did not pass are simply left out.
    """
    roster = Roster()
    writes: Dict[str, Any] = {}
    sessions_before = [d for d in cal.sessions(start_session - dt.timedelta(days=700), start_session)
                       if d < start_session][-WARM_UP_SESSIONS:]
    for fam, st in starts.items():
        roster.add_candidate(fam, st.version, st.expected, start_session)
        capital = cfg.paper_capital * S.SLEEVE_WEIGHTS[fam]
        ev = roster.start_validating(fam, st.gate_passed, st.holdout_status, capital, start_session,
                                     config_version=None)
        if ev is None:
            continue
        strat = S.make(fam, cal)
        S.warm_up(strat, histories, sessions_before)
        ledger = SleeveLedger(fam, capital, S.CASH_PROXY, cfg.slippage_bps, cfg.commission_per_trade)
        writes[f"ledgers/{fam}.json"] = ledger.to_dict()
        writes[f"strategies/{fam}.json"] = strat.snapshot()
    writes["roster.json"] = roster.to_dict()
    writes["processed.json"] = {"last_session": cal.previous_session(start_session).isoformat()}
    return store.commit(store.version(), writes=writes,
                        appends={"runs.jsonl": [{"event": "bootstrap", "start": start_session.isoformat(),
                                                 "families": sorted(writes.keys())}]})


# ---------------------------------------------------------------- helpers

def _delivery_key(rec: Dict[str, Any]) -> Tuple[str, str, str]:
    return rec["recipient"], rec["channel"], rec["kind"]


def reached_recipients(deliveries: List[Dict[str, Any]], exec_session: dt.date,
                       before: Optional[dt.datetime] = None, kinds: Optional[set] = None) -> set:
    out = set()
    for d in deliveries:
        if d["exec_session"] != exec_session.isoformat() or d["status"] != SENT:
            continue
        if kinds is not None and d["kind"] not in kinds:
            continue
        if before is not None and dt.datetime.fromisoformat(d["at"]) >= before:
            continue
        out.add(d["recipient"])
    return out


def on_time(deliveries: List[Dict[str, Any]], exec_session: dt.date, cal: Calendar,
            recipients: List[Recipient]) -> bool:
    """Was the recommendation for this session received by everyone before the open?"""
    got = reached_recipients(deliveries, exec_session, before=cal.open_utc(exec_session),
                             kinds={"changes", "nothing"})
    return {r.name for r in recipients} <= got


LIMIT_PCT = 0.01  # suggested limit: pay at most 1% above, or accept at least 1% below, the last close


def limit_price(side: str, close: float) -> float:
    """Suggested limit for a pre-market or daytime order (FORMULAS 4.8)."""
    return round(close * (1 + LIMIT_PCT) if side == "buy" else close * (1 - LIMIT_PCT), 2)


def _est_shares(target_value: float, close: float, slip_bps: float) -> int:
    return int(math.floor(target_value / (close * (1 + slip_bps / 10_000))))


def build_recommendation(ctx: Context, exec_session: dt.date, decided_on: dt.date, roster: Roster,
                         ledgers: Dict[str, SleeveLedger], sat_out: List[str], problems: List[str],
                         events: List[Dict], data_fingerprint: str) -> Dict[str, Any]:
    members = [m for m in roster.members()]
    lines: List[Dict[str, Any]] = []
    net: Dict[str, int] = {}
    holdings: Dict[str, Dict[str, int]] = {}
    for fam in members:
        L = ledgers[fam]
        holdings[fam] = {t: p.shares for t, p in L.positions.items()}
        if fam in sat_out:
            continue
        for o in L.pending:
            if o.ticker == S.CASH_PROXY:
                continue
            close = L.last_close.get(o.ticker)
            if o.side == "buy" and close:
                limit = limit_price("buy", close)
                shares = int(math.floor(o.target_value / limit))  # affordable even at the limit
                if shares:
                    lines.append({"strategy": fam, "side": "buy", "ticker": o.ticker, "est_shares": shares,
                                  "stop_pct": o.stop_pct, "reason": o.reason, "limit": limit})
                    net[o.ticker] = net.get(o.ticker, 0) + shares
            elif o.side == "sell" and o.ticker in L.positions:
                shares = L.positions[o.ticker].shares
                close = L.last_close.get(o.ticker)
                lines.append({"strategy": fam, "side": "sell", "ticker": o.ticker, "est_shares": shares,
                              "stop_pct": None, "reason": o.reason,
                              "limit": limit_price("sell", close) if close else None})
                net[o.ticker] = net.get(o.ticker, 0) - shares
    limits = {(ln["side"], ln["ticker"]): ln.get("limit") for ln in lines}
    net_lines = []
    for t, n in sorted(net.items()):
        if n:
            side = "buy" if n > 0 else "sell"
            net_lines.append({"side": side, "ticker": t, "est_shares": abs(n), "limit": limits.get((side, t))})
    kind = "changes" if lines else "nothing"
    return {
        "exec_session": exec_session.isoformat(), "decided_on": decided_on.isoformat(),
        "kind": kind, "mode": ctx.cfg.message_mode, "lines": lines, "net": net_lines,
        "holdings": holdings, "sat_out": sat_out, "problems": problems,
        "status": {f: roster.display_status(f) for f in sorted(roster.records)},
        "events": events, "data_hash": data_fingerprint,
        "expires": ctx.cal.open_utc(exec_session).isoformat(),
        "valid_until": ctx.cal.close_utc(exec_session).isoformat(),
    }


def taint_affected(store_records: List[Dict[str, Any]], drifted: Dict[str, dt.date]) -> List[str]:
    """Execution sessions whose recommendation was built on data that later changed (spec B3)."""
    if not drifted:
        return []
    earliest = min(drifted.values())
    return sorted(r["exec_session"] for r in store_records
                  if dt.date.fromisoformat(r["decided_on"]) >= earliest)


# ---------------------------------------------------------------- the run

def run_daily(ctx: Context, now_utc: dt.datetime, force: bool = False, reason: str = "") -> RunResult:
    """One scheduled run. Never raises for expected problems; reports them instead."""
    result = RunResult(FAILED_RUN)
    try:
        return _run(ctx, now_utc, force, reason, result)
    except StaleState as exc:
        result.status = "superseded"
        result.alerts.append(str(exc))
        return result  # another run is active: it reports for itself
    except Exception as exc:  # noqa: BLE001
        msg = f"The daily run failed unexpectedly: {type(exc).__name__}: {exc}"
        result.alerts.append(msg)
        ctx.alert(msg)
        ctx.heartbeat(FAILED_RUN, msg)
        result.status = FAILED_RUN
        return result


def _run(ctx: Context, now: dt.datetime, force: bool, reason: str, result: RunResult) -> RunResult:
    cfg, cal, store = ctx.cfg, ctx.cal, ctx.store
    if force and not reason.strip():
        raise ValueError("A forced rerun needs a written reason.")
    version = store.version()
    roster_data = store.read("roster.json")
    if not roster_data:
        raise NotSetUp("Nothing is set up yet: run the bootstrap first.")
    roster = Roster.from_dict(roster_data)
    expected = cal.last_completed_session(now)
    exec_session = cal.next_session(expected)
    result.exec_session = exec_session
    processed = dt.date.fromisoformat(store.read("processed.json")["last_session"])
    deliveries = store.read_lines("deliveries.jsonl")

    # ---- compute (once per completed session) ----
    computed_now = False
    if processed < expected:
        outcome = _compute(ctx, now, expected, exec_session, roster, deliveries, version)
        if outcome is None:  # a data problem: nothing was committed except the problem record
            return _handle_data_problem(ctx, now, expected, exec_session, result)
        version = outcome
        computed_now = True
    result.computed = computed_now

    rec = store.read(f"recommendations/{exec_session.isoformat()}.json")
    if rec is None:  # compute skipped earlier for a data problem on this session
        return _handle_data_problem(ctx, now, expected, exec_session, result)
    result.kind = rec["kind"]

    # ---- deliver ----
    due = cal.open_utc(exec_session) - now <= DUE_WITHIN
    if not due:
        ctx.heartbeat(MARKET_CLOSED, f"No message due: the next session ({exec_session}) opens in more than 24 hours.")
        result.status = MARKET_CLOSED
        return result
    return _deliver(ctx, now, exec_session, rec, version, result, force, reason)


def _compute(ctx: Context, now: dt.datetime, expected: dt.date, exec_session: dt.date, roster: Roster,
             deliveries: List[Dict[str, Any]], version: int) -> Optional[int]:
    cfg, cal, store = ctx.cfg, ctx.cal, ctx.store
    start = expected - dt.timedelta(days=HISTORY_DAYS)
    histories: Dict[str, History] = {}
    for t in NEEDED:
        h = fetch_with_retry(ctx.fetch, t, start, expected, sleep=ctx.sleep)
        if h is not None:
            histories[t] = h
    prev_closes = store.read("prev_closes.json", {})
    prev_splits = store.read("prev_splits.json", {})
    to_date = lambda m: {t: {dt.date.fromisoformat(d): v for d, v in x.items()} for t, x in m.items()}
    report = data_gate.check({t: histories.get(t, History(t, [])) for t in NEEDED}, cal, now,
                             to_date(prev_closes), to_date(prev_splits))
    report = data_gate.confirm_with_second_source(report, histories, ctx.fetch_second) if histories else report
    problems = list(report.global_problems) + [f"{t}: {p}" for t, r in report.tickers.items() for p in r.problems]
    drifted = {t: min(r.drift_dates) for t, r in report.tickers.items() if r.drift_dates}
    if report.global_problems or (not report.usable):
        store.commit(version, appends={"runs.jsonl": [{
            "event": "data_problem", "expected": expected.isoformat(), "exec_session": exec_session.isoformat(),
            "problems": problems, "at": now.isoformat()}]},
            writes={"last_problem.json": {"exec_session": exec_session.isoformat(), "problems": problems}})
        return None

    blocked_sleeves = set(S.sleeves_blocked_by(report.blocked))
    ledgers, strategies, events = {}, {}, []
    for fam in sorted(roster.records):
        r = roster.records[fam]
        raw = store.read(f"ledgers/{fam}.json")
        if raw is None:
            continue
        ledgers[fam] = SleeveLedger.from_dict(raw)
        strategies[fam] = S.make(fam, cal, store.read(f"strategies/{fam}.json"))
    for fam, L in ledgers.items():
        if fam in blocked_sleeves:
            continue
        runner = Runner(strategies[fam], histories, ledger=L)
        last = L.dates[-1] if L.dates else None
        todo = cal.sessions(last + dt.timedelta(days=1), expected) if last else [expected]
        for d in todo:
            nxt = cal.next_session(d)
            is_expected = d == expected
            first_ever = last is None
            fill = first_ever or (is_expected and on_time(deliveries, d, cal, cfg.recipients))
            no_fill = not fill
            runner.step(d, nxt, apply_splits=True, fill_orders=fill)
            events += roster.observe(fam, d, L.equity[-1], cfg.drawdown_limit, no_fill=no_fill,
                                     position_changes=L.position_changes,
                                     config_version=None)
        strategies[fam] = runner.strategy

    sat_out = sorted(f for f in blocked_sleeves if f in ledgers)
    h_hash = data_hash(histories)
    rec = build_recommendation(ctx, exec_session, expected, roster, ledgers, sat_out, problems, events, h_hash)
    prior = store.read_lines("recommendations_index.jsonl")
    tainted = taint_affected(prior, drifted)
    writes = {f"ledgers/{f}.json": L.to_dict() for f, L in ledgers.items()}
    writes.update({f"strategies/{f}.json": s.snapshot() for f, s in strategies.items()})
    writes["roster.json"] = roster.to_dict()
    writes["processed.json"] = {"last_session": expected.isoformat()}
    writes[f"recommendations/{exec_session.isoformat()}.json"] = rec
    writes["prev_closes.json"] = {t: {b.date.isoformat(): b.close for b in h.bars} for t, h in histories.items()}
    writes["prev_splits.json"] = {t: {d.isoformat(): k for d, k in h.splits.items()} for t, h in histories.items()}
    writes["dashboard.json"] = {"recommendation": rec, "data_as_of": expected.isoformat(),
                                "generated_at": now.isoformat(), "expires": rec["expires"],
                                "run_status": "computed"}
    if tainted:
        writes["tainted.json"] = {"exec_sessions": sorted(set(tainted) | set(store.read("tainted.json", {}).get("exec_sessions", [])))}
    fingerprint = {
        "event": "computed", "expected": expected.isoformat(), "exec_session": exec_session.isoformat(),
        "at": now.isoformat(), "data_hash": h_hash, "config": config_fingerprint(cfg),
        "strategies": {f: roster.records[f].version for f in sorted(ledgers)}, "code_commit": ctx.code_commit,
        "calendar_overrides": len(cfg.calendar_overrides)}
    return store.commit(version, writes=writes, appends={
        "runs.jsonl": [fingerprint],
        "recommendations_index.jsonl": [{"exec_session": exec_session.isoformat(), "decided_on": expected.isoformat()}]})


def _handle_data_problem(ctx: Context, now: dt.datetime, expected: dt.date, exec_session: dt.date,
                         result: RunResult) -> RunResult:
    problems = ctx.store.read("last_problem.json", {}).get("problems", ["No details recorded."])
    text = f"Data problem for {expected}; users were told not to act today. " + " | ".join(problems[:3])
    ctx.alert(text)
    result.alerts.append(text)
    rec = {"exec_session": exec_session.isoformat(), "decided_on": expected.isoformat(), "kind": "data_problem",
           "mode": ctx.cfg.message_mode, "lines": [], "net": [], "problems": problems,
           "expires": ctx.cal.open_utc(exec_session).isoformat()}
    due = ctx.cal.open_utc(exec_session) - now <= DUE_WITHIN
    if due:
        _send_all(ctx, now, exec_session, rec, ctx.store.version(), result, "data_problem", False)
    _set_dashboard(ctx, now, "data_problem")
    ctx.heartbeat(FAILED_RUN, text)
    result.status, result.kind = FAILED_RUN, "data_problem"
    return result


def _unresolved(records: List[Dict[str, Any]], recipient: str, channel: str, kind: str) -> bool:
    """True if an earlier attempt may have arrived: it was sent, ended unknown, or never finished
    (a crash after the write-ahead record). A clean failure does not count."""
    last = None
    for d in records:
        if d["recipient"] == recipient and d["channel"] == channel and d["kind"] == kind:
            last = d["status"]
    return last in (SENT, UNKNOWN, "attempting")


def _set_dashboard(ctx: Context, now: dt.datetime, run_status: str) -> None:
    """The dashboard reads one artifact: recommendation, data timestamp and run status together."""
    store = ctx.store
    dash = store.read("dashboard.json", {})
    dash.update({"run_status": run_status, "status_at": now.isoformat()})
    store.commit(store.version(), writes={"dashboard.json": dash})


def _targets(cfg: Config) -> List[Tuple[Recipient, str]]:
    return [(r, ch) for r in cfg.recipients for ch in r.channels if ch in CHANNELS]


def _deliver(ctx: Context, now: dt.datetime, exec_session: dt.date, rec: Dict[str, Any], version: int,
             result: RunResult, force: bool, reason: str) -> RunResult:
    kind = rec["kind"]
    _send_all(ctx, now, exec_session, rec, version, result, kind, force)
    if force:
        ctx.store.commit(ctx.store.version(), appends={"runs.jsonl": [{
            "event": "forced_rerun", "exec_session": exec_session.isoformat(), "reason": reason,
            "at": now.isoformat()}]})
    names = {r.name for r in ctx.cfg.recipients}
    reached = reached_recipients(ctx.store.read_lines("deliveries.jsonl"), exec_session)
    result.reached, result.unreached = sorted(reached & names), sorted(names - reached)
    _set_dashboard(ctx, now, "delivered" if not result.unreached else "partially_delivered")
    if not result.unreached:
        result.status = FULLY_DELIVERED
        ctx.heartbeat(FULLY_DELIVERED, f"Everyone was reached for {exec_session}.")
    else:
        result.status = PARTIALLY_DELIVERED if result.reached else FAILED_RUN
        msg = f"Not everyone was reached for {exec_session}: missing {', '.join(result.unreached)}."
        result.alerts.append(msg)
        ctx.alert(msg)
        ctx.heartbeat(result.status, msg)
    return result


def _send_all(ctx: Context, now: dt.datetime, exec_session: dt.date, rec: Dict[str, Any], version: int,
              result: RunResult, base_kind: str, force: bool) -> None:
    """Send to every recipient and channel that has not been reached, one record per attempt."""
    store, cal = ctx.store, ctx.cal
    for recipient, channel in _targets(ctx.cfg):
        records = [d for d in store.read_lines("deliveries.jsonl") if d["exec_session"] == exec_session.isoformat()]
        mine = [d for d in records if d["recipient"] == recipient.name]
        kind = base_kind
        if killswitch.is_on(store):  # checked right before every send
            kind = "stand_down" if any(d["status"] == SENT and d["kind"] in ("changes", "nothing") for d in mine) \
                else "kill_switch"
        elif now >= cal.open_utc(exec_session) and base_kind in ("changes", "nothing"):
            kind = "late"
        if any(d["status"] == SENT and d["channel"] == channel and d["kind"] == kind for d in mine) and not force:
            continue
        if kind == "late" and any(d["status"] == SENT for d in mine) and not force:
            continue  # they were told in time on another channel; a late copy would only confuse
        repeat = _unresolved(records, recipient.name, channel, kind)
        payload = {"kind": kind, "exec_session": exec_session.isoformat(), "repeat": repeat, "recommendation": rec}
        stamp = lambda status: {"exec_session": exec_session.isoformat(), "recipient": recipient.name,
                                "channel": channel, "kind": kind, "status": status, "repeat": repeat,
                                "at": now.isoformat()}
        # write-ahead: a crash after sending leaves an "attempting" record, so the retry is tagged REPEAT
        store.commit(store.version(), appends={"deliveries.jsonl": [stamp("attempting")]})
        status = send_with_retry(lambda: ctx.send(recipient, channel, payload), sleep=ctx.sleep)
        store.commit(store.version(), appends={"deliveries.jsonl": [stamp(status)]})
        if status == AUTH:
            msg = f"{channel} rejected our credentials for {recipient.name}. Fix the key and rerun."
            result.alerts.append(msg)
            ctx.alert(msg)
