# Daily operation (how one run behaves)

This is the reference for `src/tr/pipeline.py`. Stage 4 wraps it in GitHub Actions.

## One run, in order

1. **Read saved state** and note its version. Nothing is set up yet? Stop with a clear alert.
2. **Which session?** `expected` is the last session whose close has passed; the message is for
   the session after it (`exec_session`). Everything is keyed by `exec_session`.
3. **Compute, once per completed session** (skipped if already done, so reruns are harmless):
   fetch data with retries, run the data gate (with the second source for big jumps), then for
   every strategy with a ledger (practice, active, paused and retired ones alike):
   - catch up any sessions it missed (these are no-fill days),
   - fill yesterday's orders only if the recommendation for that session reached **everyone
     before the open**; otherwise a no-fill day (stale orders dropped),
   - update its status (roster), and decide for the next open.
   A strategy whose data failed the gate sits out the day; the others carry on. If no ticker
   has data on a trading day, or nothing is usable, the run stops with a **data problem**:
   users get "don't act today", the owner is alerted, and no ledger moves.
4. **Save everything in one all-or-nothing commit** (ledgers, strategy memory, statuses,
   the recommendation, the dashboard artifact, a fingerprint of the run).
5. **Deliver** if the next open is within 24 hours: to every recipient on every channel they
   use that has not already been sent this message. Each attempt is recorded **before** it is
   made and again with its result. After a crash or an ambiguous timeout the resend is tagged
   **REPEAT**.
6. **Heartbeat** to the external alarm service.

## Message kinds

`nothing`, `changes`, `data_problem`, `late` (sent after the open: skip today), `kill_switch`,
`stand_down` (the kill switch was set after the message went out). A resend carries `repeat`.

## Heartbeat statuses

`fully_delivered` and `market_closed` are healthy. `partially_delivered` and `failed` alert the
owner. A weekend or holiday run is `market_closed`; a Saturday run still processes Friday.

## What a clean failure, an ambiguous failure and a rejected key do

| Outcome | Behaviour |
|---|---|
| Network error | Retried 3 times, waiting 1 then 2 seconds, then recorded as failed; retried next run, not tagged |
| Timeout after sending | Recorded as unknown; not retried at once; the next resend is tagged REPEAT |
| Rejected credentials | No retry; the owner is alerted immediately |
| Another run committed meanwhile | This run stops (superseded) instead of overwriting |

## Kill switch

One flag in saved state, set only by the owner's Telegram id (`/kill`, `/resume`). It is
checked right before every send, so it overrides queued and retried messages. Recommendations
are replaced by a `kill_switch` message (or a `stand_down` if the recommendation already went
out). Shadow tracking and the heartbeat continue.

## Saved state files

`roster.json`, `ledgers/<S>.json`, `strategies/<S>.json`, `processed.json`,
`recommendations/<date>.json`, `deliveries.jsonl`, `runs.jsonl`, `dashboard.json`,
`prev_closes.json` (for the history-drift check), `tainted.json`, `kill_switch.json`.

## Forced reruns

A rerun of a completed date does nothing. `force=True` needs a written reason, resends the
stored recommendation tagged REPEAT, and logs the reason. Recomputing a completed date is not
offered in phase 1 (it would mean restoring an earlier saved version by hand).
