"""Owner settings: loading, validation and change classification (spec B8).

Settings live in two TOML files, merged at load time:

- ``engine.toml`` in the public repo: nothing personal (costs, benchmark, calendar).
- ``private.toml`` in the private ops repo: risk limit, money, recipients, holdout date.

A key in the wrong file is an error, so personal values can never end up public.
Every problem is reported at once, in plain language.
"""
from __future__ import annotations

import datetime as dt
import difflib
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: pip install tomli
    import tomli as tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PUBLIC_KEYS = {"slippage_bps", "commission_per_trade", "benchmark", "action_frequency", "calendar_overrides"}
PRIVATE_KEYS = {"drawdown_limit", "paper_capital", "real_capital", "message_mode", "recipients",
                "holdout_start", "tax_rate"}
REQUIRED_PRIVATE = {"drawdown_limit", "paper_capital", "real_capital", "recipients"}
LANGUAGES = {"en", "he"}
CHANNELS = {"telegram", "email", "dashboard"}
ROLES = {"owner", "member"}


class ConfigError(ValueError):
    def __init__(self, problems: List[str]):
        self.problems = problems
        super().__init__("Settings problems:\n- " + "\n- ".join(problems))


@dataclass(frozen=True)
class Recipient:
    name: str
    role: str
    language: str
    channels: Tuple[str, ...]
    telegram_chat_id: Optional[str] = None
    email: Optional[str] = None


@dataclass(frozen=True)
class CalendarOverride:
    date: dt.date
    reason: str


@dataclass(frozen=True)
class Config:
    drawdown_limit: float
    paper_capital: float
    real_capital: float
    recipients: Tuple[Recipient, ...]
    message_mode: str = "practice"
    holdout_start: Optional[dt.date] = None
    tax_rate: Optional[float] = None
    slippage_bps: float = 5.0
    commission_per_trade: float = 0.0
    benchmark: str = "SPY"
    action_frequency: str = "daily"
    calendar_overrides: Tuple[CalendarOverride, ...] = field(default_factory=tuple)

    @property
    def owner(self) -> Recipient:
        return next(r for r in self.recipients if r.role == "owner")


# ---------------------------------------------------------------- loading

def load(engine_path: Path, private_path: Path) -> Config:
    with open(engine_path, "rb") as fh:
        public = tomllib.load(fh)
    with open(private_path, "rb") as fh:
        private = tomllib.load(fh)
    return validate(public, private)


def _unknown(key: str, allowed: set) -> str:
    guess = difflib.get_close_matches(key, sorted(PUBLIC_KEYS | PRIVATE_KEYS), n=1)
    hint = f" Did you mean '{guess[0]}'?" if guess else ""
    return f"'{key}' is not a known setting, so it would have no effect.{hint}"


def _number(raw: Dict[str, Any], key: str, lo: float, hi: float, problems: List[str],
            default: Optional[float] = None, percent_hint: bool = False) -> Optional[float]:
    if key not in raw:
        return default
    v = raw[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        problems.append(f"'{key}' must be a number, got {v!r}.")
        return default
    if not lo <= v <= hi:
        msg = f"'{key}' is {v}, outside the allowed range {lo} to {hi}."
        if percent_hint and 1 < v <= 100:
            msg += f" It looks like a percent: write {v / 100:g} for {v:g}%."
        elif percent_hint and v < lo and v * 10 <= hi:
            msg += f" Did you mean {v * 10:g}?"
        problems.append(msg)
        return default
    return float(v)


def _date(v: Any, what: str, problems: List[str]) -> Optional[dt.date]:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        try:
            return dt.date.fromisoformat(v)
        except ValueError:
            pass
    problems.append(f"{what} must be a date like 2026-03-02, got {v!r}.")
    return None


def _recipients(raw: Any, problems: List[str]) -> Tuple[Recipient, ...]:
    if not isinstance(raw, list) or not raw:
        problems.append("'recipients' must list at least one person.")
        return ()
    out = []
    for i, r in enumerate(raw, start=1):
        label = f"Recipient {i} ({r.get('name', 'no name')})" if isinstance(r, dict) else f"Recipient {i}"
        if not isinstance(r, dict):
            problems.append(f"{label} must be a table of settings.")
            continue
        extra = set(r) - {"name", "role", "language", "channels", "telegram_chat_id", "email"}
        for k in sorted(extra):
            problems.append(f"{label}: '{k}' is not a known recipient setting.")
        name = r.get("name")
        if not isinstance(name, str) or not name.strip():
            problems.append(f"{label}: 'name' is required.")
        role = r.get("role", "member")
        if role not in ROLES:
            problems.append(f"{label}: 'role' must be 'owner' or 'member', got {role!r}.")
        lang = r.get("language", "en")
        if lang not in LANGUAGES:
            problems.append(f"{label}: 'language' must be 'en' or 'he', got {lang!r}.")
        channels = r.get("channels", [])
        if not isinstance(channels, list) or not channels or not set(channels) <= CHANNELS:
            problems.append(f"{label}: 'channels' must be a non-empty list from telegram, email, dashboard.")
            channels = [c for c in channels if c in CHANNELS] if isinstance(channels, list) else []
        chat = r.get("telegram_chat_id")
        email = r.get("email")
        if "telegram" in channels and not (isinstance(chat, (str, int)) and str(chat).strip()):
            problems.append(f"{label}: uses telegram, so 'telegram_chat_id' is required.")
        if "email" in channels and not (isinstance(email, str) and "@" in email):
            problems.append(f"{label}: uses email, so a valid 'email' address is required.")
        out.append(Recipient(str(name), str(role), str(lang), tuple(channels),
                             str(chat) if chat is not None else None, email))
    owners = [r for r in out if r.role == "owner"]
    if len(owners) != 1:
        problems.append(f"Exactly one recipient must have role 'owner' (found {len(owners)}).")
    elif "email" not in owners[0].channels:
        problems.append("The owner must have 'email' in channels, so alerts have a second route.")
    return tuple(out)


def validate(public: Dict[str, Any], private: Dict[str, Any]) -> Config:
    problems: List[str] = []
    for k in sorted(public):
        if k in PRIVATE_KEYS:
            problems.append(f"'{k}' is personal and must be in private.toml, not the public engine.toml.")
        elif k not in PUBLIC_KEYS:
            problems.append(_unknown(k, PUBLIC_KEYS))
    for k in sorted(private):
        if k in PUBLIC_KEYS:
            problems.append(f"'{k}' belongs in the public engine.toml, not private.toml.")
        elif k not in PRIVATE_KEYS:
            problems.append(_unknown(k, PRIVATE_KEYS))
    for k in sorted(REQUIRED_PRIVATE - set(private)):
        problems.append(f"'{k}' is required in private.toml.")

    drawdown = _number(private, "drawdown_limit", 0.05, 0.60, problems, percent_hint=True)
    paper = _number(private, "paper_capital", 1_000, 10_000_000, problems)
    real = _number(private, "real_capital", 100, 10_000_000, problems)
    tax = _number(private, "tax_rate", 0.0, 0.60, problems, percent_hint=True)
    slippage = _number(public, "slippage_bps", 0, 100, problems, default=5.0)
    commission = _number(public, "commission_per_trade", 0, 100, problems, default=0.0)

    mode = private.get("message_mode", "practice")
    if mode not in {"practice", "live"}:
        problems.append(f"'message_mode' must be 'practice' or 'live', got {mode!r}.")
    benchmark = public.get("benchmark", "SPY")
    if benchmark != "SPY":
        problems.append(f"'benchmark' must be 'SPY' in phase 1, got {benchmark!r}.")
    freq = public.get("action_frequency", "daily")
    if freq != "daily":
        problems.append(f"'action_frequency' must be 'daily' in phase 1, got {freq!r}.")

    holdout = None
    if "holdout_start" in private:
        holdout = _date(private["holdout_start"], "'holdout_start'", problems)

    overrides = []
    raw_over = public.get("calendar_overrides", [])
    if not isinstance(raw_over, list):
        problems.append("'calendar_overrides' must be a list.")
        raw_over = []
    for i, o in enumerate(raw_over, start=1):
        if not isinstance(o, dict) or "date" not in o or not str(o.get("reason", "")).strip():
            problems.append(f"Calendar override {i} needs a 'date' and a 'reason'.")
            continue
        d = _date(o["date"], f"Calendar override {i} 'date'", problems)
        if d:
            overrides.append(CalendarOverride(d, str(o["reason"])))

    recipients = _recipients(private.get("recipients"), problems) if "recipients" in private else ()

    if problems:
        raise ConfigError(problems)
    return Config(drawdown, paper, real, recipients, mode, holdout, tax, slippage, commission,
                  benchmark, freq, tuple(overrides))


# ---------------------------------------------------------------- change rules

IMMEDIATE = "immediate"            # applies at the next run
CONFIRM = "confirm"                # applies after the owner confirms (typo guard)
COOLDOWN = "cooldown"              # needs a written reason, 7-day wait, then confirmation
NEW_VERSION = "new_version"        # changes simulated behaviour: new strategy versions and trials
FREEZE_COMMAND = "freeze_command"  # only the one-time CI command may set it
FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class Change:
    setting: str
    kind: str
    detail: str


def classify_changes(old: Config, new: Config) -> List[Change]:
    """What each changed setting requires before it takes effect (spec B8)."""
    out: List[Change] = []

    def changed(name: str) -> bool:
        return getattr(old, name) != getattr(new, name)

    if changed("drawdown_limit"):
        if new.drawdown_limit < old.drawdown_limit:
            out.append(Change("drawdown_limit", CONFIRM,
                              f"Tightening from {old.drawdown_limit:.0%} to {new.drawdown_limit:.0%}: "
                              "confirm after seeing which strategies would retire."))
        else:
            out.append(Change("drawdown_limit", COOLDOWN,
                              f"Loosening from {old.drawdown_limit:.0%} to {new.drawdown_limit:.0%}: "
                              "needs a written reason, a 7-day wait, then confirmation."))
    for name in ("paper_capital", "slippage_bps", "commission_per_trade"):
        if changed(name):
            out.append(Change(name, NEW_VERSION,
                              "Changes how the practice portfolio is simulated: strategies get new "
                              "versions and new trials."))
    if changed("message_mode"):
        kind = CONFIRM if new.message_mode == "live" else IMMEDIATE
        out.append(Change("message_mode", kind, f"Switching to {new.message_mode} mode."))
    if changed("holdout_start"):
        if old.holdout_start is None:
            out.append(Change("holdout_start", FREEZE_COMMAND,
                              "Only the one-time freeze command on real data may set this."))
        else:
            out.append(Change("holdout_start", FORBIDDEN,
                              "The hidden test period is frozen and can never move."))
    if changed("benchmark") or changed("action_frequency"):
        out.append(Change("benchmark/action_frequency", FORBIDDEN, "Fixed in phase 1."))
    for name in ("real_capital", "recipients", "tax_rate", "calendar_overrides"):
        if changed(name):
            out.append(Change(name, IMMEDIATE, "Applies at the next run."))
    return out
