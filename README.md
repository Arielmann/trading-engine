# trading-research (engine)

Phase 1 engine for the daily recommendation system. Paper only. See the spec (v2.2) for scope.

## Status

**Stage 2 complete: the daily run.** `src/tr/pipeline.py` (read `docs/OPERATIONS.md`): bootstrap,
compute once per session, commit, deliver with write-ahead records and REPEAT tags, heartbeat
statuses, data-problem handling, catch-up and no-fill days. `src/tr/killswitch.py` is the
owner-only kill switch and `src/tr/delivery.py` the retry rules. `tests/test_pipeline.py` runs a
fake world (market, messengers, alarm) through outages, partial delivery, crashes at every
step, overlapping runs and the kill switch. Four deliberate breakages of the pipeline were each
caught by the tests.

**Stage 2, part 1: the strategy lifecycle and saved state.**

- `src/tr/roster.py`: candidate, validating, active, paused and retired states, the pause and
  promotion counters, owner actions (resume, reviewed), and plain-language statuses.
- `src/tr/portfolio.py`: the practice portfolio (combined holdings, net orders, position cap).
- `src/tr/state.py`: all-or-nothing saved state with a commit lock, so two overlapping runs
  can never both write and a crash leaves the old state intact.
- Ledgers and strategies can be saved and restored exactly; resumed runs match uninterrupted
  runs (`tests/test_resume.py`).

Next: stage 3 (messages, dashboard, journal screens, explanations, Hebrew and English).

**Stage 1 complete** (all 6 steps):

- **Step 6: synthetic markets and calibration.** `src/tr/synthetic.py` generates realistic and
  no-edge markets for tests. The gate is calibrated with no-edge and planted-edge tests
  (results in docs/FORMULAS.md section 12).

- **Step 5: strategies and gate.** `src/tr/strategies/`: S1 trend follower, S2 monthly winners,
  S3 dip buyer, the regime filter, per-family version hashes, and which sleeves a data problem
  blocks. `src/tr/harness/gate.py`: the promotion gate with plain-language reasons.

- **Step 4: harness.** `src/tr/harness/`: sleeve ledger (fills, cash parking, dividends,
  splits, stops), point-in-time view, backtester, leak detector, one-look hidden test period,
  hash-chained trial log and strategy version hashing.

- **Step 3: data layer.** `src/tr/data/`: exchange calendar (NYSE rules, 2007 onward),
  price model, total-return signal series, data fingerprint, the data gate with second-source
  confirmation, and the yfinance adapter (untested until stage 0). `scripts/stage0_spike.py`
  checks the calendar and price conventions against real data.

- **Step 2: settings.** `src/tr/config.py` loads and checks the two settings files
  (`config/engine.example.toml` public, `config/private.example.toml` private), reports every
  problem at once in plain language, and classifies each change (immediate, confirm,
  7-day cooldown, new strategy version, frozen). Tests: `tests/test_config.py`.
- **Step 1: formulas appendix** (including strategy contribution 5.4, per-trade results 5.5 and the trade journal 5.6), done and awaiting owner review.

- `docs/FORMULAS.md` is the normative definition of every number the system computes.
- `src/tr/formulas.py` implements it (pure functions, standard library only).
- `tests/test_formulas.py` checks each formula against the hand-worked examples in the doc.
- `src/tr/journal.py` computes results of real trades for the users; `tests/test_isolation.py` fails if any evaluation module imports it.


## Run the tests

```
PYTHONPATH=src:tests python3 -m unittest discover -s tests
```

Requires Python 3.11 or newer (settings use the built-in TOML reader). No other dependencies yet.

The full acceptance versions of the no-edge and planted-edge tests (1,000 series each) take
several minutes:

```
RUN_SLOW=1 PYTHONPATH=src:tests python3 -m unittest tests.test_null_and_control tests.test_synthetic
```
