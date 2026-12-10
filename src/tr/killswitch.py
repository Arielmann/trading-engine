"""Kill switch (spec B7). One flag in saved state, set by the owner only.

The flag is checked when a run starts computing and again right before every send, so it
overrides queued and retried messages. Shadow tracking and the alarm continue.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from .state import StaleState, StateStore

FILE = "kill_switch.json"


class NotOwner(PermissionError):
    pass


def is_on(store: StateStore) -> bool:
    return bool(store.read(FILE, {"on": False}).get("on"))


def parse_command(text: str) -> Optional[bool]:
    """'/kill' turns it on and '/resume' turns it off. Anything else is not a command."""
    word = text.strip().split()[0].lower().split("@")[0] if text.strip() else ""
    return {"/kill": True, "/resume": False}.get(word)


def set_switch(store: StateStore, on: bool, sender_id: str, owner_id: str, now: dt.datetime,
               retries: int = 3) -> int:
    """Only the owner's Telegram id may flip it. Retries if another run committed meanwhile."""
    if str(sender_id) != str(owner_id):
        raise NotOwner("Only the owner can change the kill switch.")
    for _ in range(retries):
        try:
            return store.commit(store.version(), writes={FILE: {"on": on, "by": str(sender_id),
                                                                 "at": now.isoformat()}},
                                appends={"killswitch_log.jsonl": [{"on": on, "at": now.isoformat()}]})
        except StaleState:
            continue
    raise StaleState("Could not change the kill switch: the state kept changing. Try again.")
