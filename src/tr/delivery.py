"""Sending messages: retries, and how to tell failures apart (spec B9).

Delivery is at-least-once. A clean failure is retried; an ambiguous one (the request may
have arrived) is never retried immediately, and a later resend is tagged REPEAT.
"""
from __future__ import annotations

import time
from typing import Callable

SENT, FAILED, UNKNOWN, AUTH = "sent", "failed", "unknown", "auth"
RETRIES = 3


class AuthError(Exception):
    """Credentials were rejected. Retrying cannot help; the owner is alerted at once."""


class AmbiguousDelivery(Exception):
    """The send timed out after the request left: the message may or may not have arrived."""


def send_with_retry(send: Callable[[], None], retries: int = RETRIES,
                    sleep: Callable[[float], None] = time.sleep) -> str:
    """Runs ``send`` and returns sent, failed, unknown or auth. Backs off 1, 2, 4 seconds."""
    for attempt in range(retries):
        try:
            send()
            return SENT
        except AuthError:
            return AUTH
        except AmbiguousDelivery:
            return UNKNOWN
        except Exception:  # noqa: BLE001 - any other error is treated as a clean network failure
            if attempt < retries - 1:
                sleep(2 ** attempt)
    return FAILED


def fetch_with_retry(fetch: Callable, ticker, start, end, retries: int = RETRIES,
                     sleep: Callable[[float], None] = time.sleep):
    """Data fetch with the same backoff. Returns None after the last failure."""
    for attempt in range(retries):
        try:
            return fetch(ticker, start, end)
        except Exception:  # noqa: BLE001
            if attempt < retries - 1:
                sleep(2 ** attempt)
    return None
