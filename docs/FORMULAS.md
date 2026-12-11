# Formulas appendix (normative)

This document is the single source of truth for every number the system computes.
Code in `src/tr/formulas.py` implements it, and `tests/test_formulas.py` checks each
formula against the hand-worked examples below. If code and this document disagree,
the document wins and the code is a bug.

Markers: **[DEFAULT]** = a chosen value the owner may challenge. **verify** = depends on
an external fact to confirm.

---

## 1. Conventions

- **Bar.** One US regular trading session for one ticker: open, high, low, close, volume.
- **Index.** Bars are indexed `0, 1, 2, ...` in session order. `t` is the bar being decided on.
- **Availability.** A bar's data is available at its session close (actual close time,
  including half-days). A decision at `t` may use bars `0..t` only.
- **Execution.** A decision at the close of `t` executes at the **open of the next regular
  session after `t`** on the exchange calendar (the same calendar object as the data gate).
  Half-days change only closing time, never which session is "next".
- **Undefined values.** When a formula lacks enough data it returns *undefined* (`None` in
  code). An undefined input to a rule means **no entry** (and, for the regime filter,
  risk-off). It never means zero.
- **Price series.** The ledger, stops, fills and share counts use the **raw** close
  (split-adjusted, not dividend-adjusted; **verify** for the provider in the stage 0 spike).
  Indicators and signals use the **total-return index**, built forward from raw closes and
  dividends: `TR[0] = close[0]`, `TR[i] = TR[i-1] x (close[i] + dividend on day i) / close[i-1]`.
  Each value uses only data known on its own day, so it never leaks the future. Every
  indicator here (SMA comparisons, RSI, volatility, momentum) is unchanged by rescaling the
  series, so this equals a dividend-adjusted series built as of any day. Example: closes
  `100, 101, 99` with a $1 dividend on day 3 give `TR = 100, 101, 100`.
  A provider's backward-adjusted series is **never** used for signals: a later dividend
  rewrites its earlier values (a tested leak class).
- **Annualization.** 252 trading days per year.
- **Floating point.** Sums use exact summation (`math.fsum`). Tests compare to 1e-9 relative
  unless stated.

---

## 2. Indicators

### 2.1 Simple moving average, `SMA(n)`

`SMA_n(t) = (c[t-n+1] + ... + c[t]) / n`, defined from `t = n-1`.

Example (n = 3), closes `[1, 2, 3, 4, 5]` gives `[-, -, 2, 3, 4]`.

### 2.2 RSI with Wilder smoothing, `RSI(n)`

1. Change `d[i] = c[i] - c[i-1]`, gain `g[i] = max(d[i], 0)`, loss `l[i] = max(-d[i], 0)`.
2. Seed at `i = n`: `AG = mean(g[1..n])`, `AL = mean(l[1..n])`.
3. For `i > n`: `AG = (AG*(n-1) + g[i]) / n`, `AL = (AL*(n-1) + l[i]) / n`.
4. `RSI = 100 - 100 / (1 + AG/AL)`. If `AL = 0`: 100 when `AG > 0`, 50 when both are 0.
5. **Warm-up [DEFAULT]:** for signals, RSI at `T` is computed by applying steps 1 to 4 to the
   **last `n + 20 + 1` values** ending at `T` (23 values for n = 2). This is exact,
   reproducible and cheap; the seed's influence after 20 bars is below one millionth for n = 2.

Example (n = 2), closes `[10, 11, 10.5, 11.5, 11]`:

| i | change | AG | AL | RSI |
|---|---|---|---|---|
| 2 | -0.5 | (1 + 0)/2 = 0.5 | (0 + 0.5)/2 = 0.25 | 100 - 100/3 = 66.667 |
| 3 | +1 | (0.5 + 1)/2 = 0.75 | (0.25 + 0)/2 = 0.125 | 100 - 100/7 = 85.714 |
| 4 | -0.5 | (0.75 + 0)/2 = 0.375 | (0.125 + 0.5)/2 = 0.3125 | 100 - 100/2.2 = 54.545 |

### 2.3 Realized volatility, `VOL(n)`

Log returns `r[i] = ln(c[i] / c[i-1])`. At `t`, take the last `n` log returns
`r[t-n+1..t]`, compute the sample standard deviation (divide by `n-1`), multiply by
`sqrt(252)`. Defined from `t = n`. The regime filter uses n = 20 on SPY.

Example (n = 3), closes `[100, 110, 99, 108.9]`: returns `ln 1.1, ln 0.9, ln 1.1`
= `0.0953102, -0.1053605, 0.0953102`; mean `0.0284200`; sample variance `0.0134229`;
std `0.1158571`; annualized `1.8392` (183.9%).

### 2.4 Momentum return (S2 ranking)

`MOM(t) = c[t-21] / c[t-252] - 1`, adjusted closes. Defined when `t >= 252`.
This skips the most recent month (21 sessions) and looks back about one year (252 sessions).

Example: if `c[t-252] = 80` and `c[t-21] = 100`, `MOM = 0.25`.

---

## 3. Strategy timing (dated examples)

Dates below use March 2026; no US holidays fall in these weeks.

### 3.1 S2 month-end

- January 2026 ends on a Saturday, so the last trading day is **Friday 30 January**.
- Ranking uses bars up to the close of 30 January.
- Fills happen at the open of **Monday 2 February**.
- Each of the 3 slots is 1/3 of sleeve equity valued at the 30 January close. A top-3
  ETF below its own 200-day SMA leaves its slot in SHV; the 4th-ranked ETF does **not**
  replace it.
- Ties in `MOM` are broken alphabetically by ticker.

### 3.2 S3 day counting

- **Monday 2 March** close: RSI(2) < 10 and close > SMA(200). Entry signal.
- **Tuesday 3 March** open: fill. This is **day 0**.
- The disaster stop activates from **Wednesday 4 March** (the session after the fill).
- Closes counted after the fill: Tue 3 (1), Wed 4 (2), Thu 5 (3), Fri 6 (4), Mon 9 (5).
- **Normal exit:** the first close above SMA(5) triggers an exit at the next open. For
  example, a Wednesday 4 March close above SMA(5) exits at the Thursday 5 March open.
- **Time exit:** if no normal exit happened, exit at the open of **Tuesday 10 March**
  (the open after the 5th close).

### 3.0 Strategy rules in one place

- **S1:** for each of SPY, QQQ, IWM, EFA: hold while the close is **above** its 200-day
  average (a close equal to or below it is an exit). Each holds a quarter of sleeve equity,
  measured at the entry decision.
- **S2:** see 3.1. Each of the top 3 needs a close above its own 200-day average.
- **S3:** see 3.2. Entry needs RSI(2) below 10 and a close above the 200-day average.
- All indicators use the total-return index (section 1).
- **Blocked sleeves:** if the data gate blocks a ticker, every sleeve that needs it sits the
  day out: its universe, the cash proxy SHV, and SPY for S2 and S3 (the regime filter).

### 3.3 Regime filter (S2 and S3)

A state machine evaluated at each close, taking effect at the next open:

- **Starts risk-off.** Undefined indicators (warm-up) keep it risk-off.
- **Turns risk-off** when `SPY close < SMA200(SPY)` **or** `VOL20(SPY) > 30%` (both on SPY's
  total-return index; volatility from its last 21 values).
- **Turns risk-on** only when `SPY close > SMA200(SPY)` **and** `VOL20(SPY) < 25%`.
- Otherwise it keeps its previous state (this gap between 25% and 30% stops flip-flopping).
- On turning risk-off, S2 and S3 liquidate to SHV at the next open. S2 re-enters only at its
  next month-end rebalance; S3 re-enters on its next RSI trigger.

### 3.4 Same-day precedence

When several exits apply to one position on the same session: **stop**, then **regime**,
then **normal exit**. All produce one exit; only the recorded reason differs.

---

## 4. Ledger accounting

### 4.1 Fills

- **Buy price** = raw open x (1 + 0.0005). **Sell price** = raw open x (1 - 0.0005).
  [DEFAULT] 5 bps slippage per side; commission from config (default 0).
- **Order within a session:** dividends and splits are applied before the open, then
  stops, then sells, then buys.
- **Whole shares.** `shares = floor(target_value / buy_price)`. Leftover cash below one
  share stays as cash earning 0.
- **Targets** apply to the sleeve's **current equity**, valued at the decision bar's close.
- **Parking:** opening capital is invested in the cash proxy (SHV) at the first session's
  open. On any session with trades, buys are funded first from cash, then by selling SHV
  shares, and leftover cash of at least one SHV share is parked back in SHV. Holdings that
  stay selected are never resized.
- A missing or invalid open price defers that trade with a flag. No other price is used.

### 4.2 Worked example: S1

S1 sleeve equity at the decision close is $20,000 (40% of $50,000). SPY's slot target is a
quarter: $5,000. SPY opens at $500.00, so the buy price is $500.25.
`floor(5000 / 500.25) = 9` shares, costing $4,502.25. The remaining $497.75 stays as cash
in the sleeve.

### 4.3 Worked example: S2

S2 sleeve equity at the 30 January close is $21,000. Each slot targets $7,000. Ranking puts
QQQ, GLD and SPY on top; GLD is below its SMA(200), so its slot buys SHV instead.

### 4.4 Worked example: S3

S3 sleeve equity is $10,000, so each new position targets one third: $3,333.33. Up to 3
positions at once, one per ticker. An idle third holds SHV.

### 4.5 Dividends and splits

- **Dividend:** on the ex-date, before the open, cash += shares held at the previous close
  x dividend per share.
- **Split** with ratio `k` (2-for-1 means k = 2): shares x k, entry price / k, stop level / k,
  before the open on the effective date.

### 4.6 Disaster stops

- **Level** = entry fill price x (1 - stop%). [DEFAULT] S1 10%, S2 10%, S3 5%.
- **Active** from the session after the fill session. Applies to risky holdings only (never SHV).
- **Trigger:** the session's low is at or below the level.
- **Fill:** `min(level, open) x (1 - 0.0005)`. A gap below the level fills at the open.
- **Log** the gap: `(level - fill) / level`.
- **Re-entry lock:** after a stop-out the sleeve cannot re-enter that ticker until its next
  fresh signal. S1: the first close above SMA(200) after at least one close below it.
  S2: the next month-end rebalance. S3: the next RSI trigger.

### 4.7 No-fill days, saving, and starting a strategy live

- **No-fill day:** a session on which the previous evening's recommendation was not delivered
  on time. The ledger drops that day's pending orders as stale (nothing is bought or sold
  at the open), but still applies splits and dividends, still checks stops, and still values
  the sleeve. The strategy then decides as usual from that day's close, and those orders
  fill at the next open if delivery is on time. Stale signals are never traded late.
- **Saving:** a sleeve ledger and its strategy's memory (regime state, re-entry locks) are saved
  as plain JSON and restored exactly. A run saved and resumed at any session gives results
  identical to one that never stopped (tested for all three strategies).
- **Starting live:** a strategy's memory is built by running it over earlier sessions on an
  empty sleeve and ignoring its orders, so the regime filter does not start blind.
- **Live splits:** the live ledger applies split events to fills recorded before the split
  (backtests do not, section 10).

---


### 4.8 Suggested limit price and trading window (messages only)

The practice ledger still fills at the official open (4.x). The message adds, per trade:
buy limit = round(last close × 1.01, 2): "pay at most"; sell limit = round(last close × 0.99, 2):
"accept at least". Buy share counts are floor(target value / buy limit), so the order is
affordable even at the limit. Window: from US pre-market open (main open − 5h30, i.e. 04:00
New York) to that session's close (early closes respected). After the close the trade is
expired: not to be placed; it stays on the to-do list until answered. The difference between
the user's real price and the open is measured by the journal's execution gap (5.6).

## 5. Performance metrics

### 5.1 Daily returns

`r[i] = E[i] / E[i-1] - 1` for an equity series `E` (valued at each close).

### 5.2 Excess Sharpe

`x[i] = r_strategy[i] - r_cash[i]`, where `r_cash` is SHV's ledger-style daily return
(including its dividends). `Sharpe = mean(x) / std(x) x sqrt(252)`, sample std (n-1).
**Undefined** when there are fewer than 2 observations or the std is 0. The gate treats
undefined as a fail.

Example: `x = [0.01, 0.02, 0.03]` gives mean 0.02, std 0.01, Sharpe `2 x sqrt(252) = 31.749`.

### 5.3 Maximum drawdown

`peak[i] = max(E[0..i])`, `dd[i] = 1 - E[i] / peak[i]`, `MDD = max(dd)`.

Example: `E = [100, 120, 90, 130, 65]` gives peaks `100, 120, 120, 130, 130` and drawdowns
`0, 0, 0.25, 0, 0.5`, so `MDD = 0.5` (50%).

### 5.4 Strategy contribution

Sleeves are separate ledgers, so contributions add up exactly. For a period from session
`a` to session `b`:

- **Dollar contribution** of strategy `y`: `C_y = E_y(b) - E_y(a)` (sleeve equity, including
  its cash and dividends; sleeves never receive outside money).
- **Portfolio change:** `C = sum of C_y` over all sleeves.
- **Points contribution:** `P_y = C_y / V(a)`, where `V(a)` is total portfolio value at `a`.
  The points add up to the portfolio's return over the period.
- **Practice-mode scaling:** to show "if your portfolio were R", multiply `P_y` by `R`
  (`real_capital`).
- **Never** report `C_y / C` ("share of total gain"): it is meaningless when some strategies
  gain and others lose, or when `C` is near zero.

Example: the portfolio is worth $50,000 at the start of the month. S1 adds $400, S2 loses
$150, S3 adds $50. Total `+$300` (`+0.6%`). Points: S1 `+0.8`, S2 `-0.3`, S3 `+0.1`.
Scaled to $20,000: S1 `+$160`, S2 `-$60`, S3 `+$20`, total `+$120`.

### 5.5 Per-trade results

- **A trade** is one position in one sleeve, from its entry fill to its full exit. Holdings
  of the cash proxy SHV are not trades. An ETF that stays in S2's top 3 at a rebalance is
  kept as is (not resized), so its trade continues.
- **Trade result:** `PnL = (exit fill - entry fill) x shares + dividends received while held
  - commissions`. **Return** `= PnL / (entry fill x shares)`. A split adjusts shares and
  prices as in 4.5, so results are unaffected.
- **Exit reason:** one of `signal`, `stop`, `regime`, `time` (precedence as in 3.4).
- Over the closed trades of a period (`n` trades):
  - **Win rate** = trades with `PnL > 0`, divided by `n`. A trade with `PnL = 0` is not a win.
  - **Average win** = mean PnL of winning trades; **average loss** = mean PnL of losing
    trades (negative). Undefined when there are none.
  - **Payoff ratio** = average win / |average loss|.
  - **Profit factor** = sum of wins / |sum of losses|. Undefined when there are no losses.
  - **Expectancy** = mean PnL per trade.
  - **Top-trade dependence:** total PnL without the single best trade; and the share of
    gross profit (sum of wins) that came from the top 3 trades.
  - **Too few to judge:** flag when `n < 20` [DEFAULT].

Example: PnL of 10 trades `[-50, -40, -30, -60, -20, -50, 300, 120, -40, 80]`.
Wins 3 of 10 (30%). Average win `500/3 = 166.67`; average loss `-290/7 = -41.43`.
Payoff ratio `4.02`. Profit factor `500/290 = 1.72`. Expectancy `+21`. Total `+210`;
without the best trade (`300`) it is `-90`. Top 3 trades make `500/500 = 100%` of gross
profit. Too few to judge (10 < 20).

### 5.6 Trade journal (real trades)

Real trades are recorded in the journal (spec B10b). These results are for the users only:
**no strategy, gate or monitoring computation reads them.**

- **Entry:** ticker, side (buy or sell), timestamp, shares, price per share, fees, strategy
  (S1, S2, S3 or `own`). If the user enters a total amount instead of a price,
  `price = total / shares`.
- **Done tap:** ticker, side, shares, strategy and the trade time (the market open the order
  was meant for) are copied from the recommendation; the tap time is stored separately. The
  user may enter a price or a total amount. If neither is entered, the official open is used
  and the entry is marked **estimated** until edited. "Done, but different" overrides shares.
- **Lots:** buys open lots per (strategy, ticker). Sells close lots first-in, first-out.
  Buy fees are added to the lot's cost; sell fees are subtracted from the proceeds.
  Selling more shares than open in that (strategy, ticker) is rejected.
- **Realized result** of a sell: `proceeds - fees - cost of the lots it closed`.
- **Unrealized result** of an open lot: `shares x latest close - lot cost`.
- **Strategy real result:** sum of its realized and unrealized results.
- **Portfolio effect:** a result divided by `real_capital`, in percentage points.
- **Follow rate:** recommendations marked Done / (Done + Skipped).
- **Execution gap** for a followed trade, versus the practice ledger's simulated fill
  (positive means the real price was worse):
  buy `(real - practice) / practice`; sell `(practice - real) / practice`.

Example: buy 10 SPY at $500 with a $1 fee (cost $5,001); sell 10 at $520 with a $1 fee
(proceeds $5,199). Realized `+$198`, which is `+3.96%` of cost and `+0.99` points of a
$20,000 portfolio. The practice ledger bought at $500.25, so the real buy's gap is
`(500 - 500.25) / 500.25 = -0.05%` (slightly better than assumed).

---


### 5.7 Holding time (shown to the user as "Usually held …")

For each closed trade, hold = number of trading sessions from entry to exit, both included.
Typical range = 25th to 75th percentile of hold (nearest rank, as in section 7), so half of all
trades fall inside it. Shown in trading days when the 75th percentile is at most 10 sessions,
in weeks (÷5) up to 63 sessions, otherwise in months (÷21), rounded, at least 1.
Not shown while the strategy has fewer than 20 closed trades ("too few to judge").
Source: the strategy's backtest on real prices over the development period; the
"How do we know?" text names that period, the trade count, the range, the shortest and the longest.

## 6. Probabilistic and Deflated Sharpe

All Sharpe values here are **per period** (daily, not annualized). `T` = number of daily
excess returns.

### 6.1 Moments

`m_k = mean((x - mean(x))^k)`. Skew `g3 = m3 / m2^1.5`. Kurtosis `g4 = m4 / m2^2`
(not excess: a normal distribution gives 3).

### 6.2 Probabilistic Sharpe Ratio (PSR)

`PSR(SR*) = Phi( (SR - SR*) x sqrt(T - 1) / sqrt(1 - g3 x SR + (g4 - 1)/4 x SR^2) )`,
where `Phi` is the standard normal CDF. Undefined if the value under the square root is
not positive.

### 6.3 Deflated Sharpe Ratio (DSR)

The benchmark `SR*` is the Sharpe one would expect from the best of `N` trials with no
edge:

`SR* = sqrt(V) x ( (1 - gamma) x Phi^-1(1 - 1/N) + gamma x Phi^-1(1 - 1/(N x e)) )`

with `gamma = 0.5772156649` (Euler-Mascheroni) and `e` Euler's number. `SR* = 0` when `N <= 1`.

`DSR = PSR(SR*)`. The gate requires `DSR >= 0.9`.

- `N` = the trial counter (seeded at **[DEFAULT] 20**), including the trial being evaluated.
- `V` = variance of per-period Sharpe estimates across trials. **[DEFAULT]:** with fewer
  than 5 logged trials that have real results, use `V = 1/T` (the variance of a Sharpe
  estimate when there is no edge). With 5 or more, use the observed sample variance, but
  never less than `1/T`.
- **verify:** before stage 4 sign-off, check the implementation against the published
  numerical example in Bailey and Lopez de Prado (2014), "The Deflated Sharpe Ratio". The
  current tests check the formula's arithmetic, not the paper's example.

Example (arithmetic check): `N = 20`, `V = 1/2500`:
`Phi^-1(0.95) = 1.644854`, `Phi^-1(1 - 1/(20e)) = Phi^-1(0.981606) = 2.088` (approx),
`SR* = 0.02 x (0.422784 x 1.644854 + 0.577216 x 2.088) = 0.0380` per day (about 0.60
annualized). A strategy needs a daily Sharpe clearly above this to pass.

---

## 7. Monitoring counters

- **Live drawdown** uses the sleeve's own equity, from its live peak since activation.
- **Yellow** when live drawdown >= 75% of the backtest MDD. Informational, no counter.
- **Pause counter** +1 on each session where live drawdown >= 100% of the backtest MDD;
  reset to 0 on any session below. Pause when it reaches **5**.
- **Return-percentile test** (from live session 20): rolling 20-session return below the
  5th percentile of the backtest's rolling 20-session returns. Same 5-session counter rule.
- **Promotion counter** +1 on each in-range session; reset to 0 on any session that hits a
  pause threshold (yellow does not reset it). Promote at **60**.

### 7.1 Strategy lifecycle details

- **Expected range** comes from the backtest: its largest drop, and the 5th percentile of its
  20-session returns, where a 20-session return is `E[i] / E[i-20] - 1` and the percentile is
  the nearest-rank value at sorted index `int(0.05 x (n-1))`.
- **Eligibility:** the backtest's largest drop, and the hidden-period drop if there was one,
  must be at most the drawdown limit. It is re-checked before any move to Active and whenever
  the limit changes. Failing it, or a live drop above the limit, means **Retired**, which takes
  precedence over Paused.
- **Promotion** to Active needs the counter at 60 (126 when the hidden period was
  inconclusive, which also needs at least 10 live position changes), eligibility, and at
  most 3 no-fill days unless the owner marked them reviewed.
- **Resuming** a paused strategy needs it back in range (both streaks at 0), the owner's
  confirmation, and eligibility. The live peak then restarts at the current value, so a
  recovered strategy is not paused again at once.
- **Retired to candidate** only after a loosened limit and an eligible stored record; it must
  then pass its checks again.
- **Position cap:** no ticker can exceed a third of the account. The largest slot any strategy
  uses is 1/3 of its sleeve, and a ticker reaches the most only if one strategy came to hold
  the whole account, so it stays below the 35% cap with the default slots. The cap and its
  trimming rule remain as a safety net, and a test proves the bound.
- **Practice portfolio:** the combined holdings of strategies that are validating or active.
  Parking in SHV is not a trade. A strategy that is paused or retired keeps its own ledger
  running (shadow) but leaves the portfolio; when it returns, the portfolio mirrors its
  holdings again and buys them at the next open.

---

## 8. Data checks (the data gate)

All run before any strategy sees data. Each ticker gets its own verdict, so one bad ticker
blocks only the sleeves that use it.

### 8.1 Completeness
- The **expected session** is the last session whose close is at or before the run time.
- Each ticker's last bar must be that session (otherwise: stale).
- Every calendar session from the ticker's first bar to the expected session must have a bar
  (otherwise: missing days). Bars on closed days are an error.
- If **no** ticker has a bar for the expected session, the whole run stops: possible
  unscheduled closure or outage. A missing day is never treated as a holiday; the owner adds
  a calendar override if the market really closed.

### 8.2 Price sanity and jumps
- Prices must be positive, volume non-negative, and `low <= open, close <= high`.
- A daily close move above **[DEFAULT] 15%** with no recorded split needs the second
  source. Sources agree when closes differ by at most 0.5%. Disagreement, or the second
  source being unreachable (60-second timeout), blocks the ticker for the day.

### 8.3 History drift
Past closes from the previous run may change by at most **0.01%**, except by the ratio of
splits recorded since then (dates before a new 2-for-1 split are expected to halve). Any
other change blocks the ticker and marks earlier results built on that data as tainted.

### 8.4 Dividends
Dividends with an ex-date in the last 31 days are cross-checked with the second source
(agreement within 1%). Disagreement blocks the ticker. If the second source is unreachable
the ticker stays usable and the dividend is flagged unconfirmed, to be re-checked next run.

### 8.5 Provider adjusted-close check
Where the provider also supplies an adjusted close, the daily return of our total-return
index and of the provider's series must agree within 0.1%. A mismatch usually means a
missing or wrong dividend record. Used in the stage 0 spike and the first real run.

### 8.6 Fingerprint
Each run stores a SHA-256 hash of every bar, dividend and split it used.

---

## 9. Exchange calendar

Built from NYSE rules for 2007 onward, because no calendar library is available offline.
**verify**: the stage 0 spike compares it with real trading days.

- **Regular session** 09:30 to 16:00 New York time; **early close** at 13:00 on: July 3
  when it falls Monday to Thursday, the day after Thanksgiving, and December 24 when it falls
  Monday to Thursday.
- **Holidays:** New Year's Day (a Sunday moves to Monday; a Saturday is not moved), Martin
  Luther King Jr. Day (3rd Monday of January), Presidents' Day (3rd Monday of February), Good
  Friday, Memorial Day (last Monday of May), Juneteenth (from 2022), Independence Day,
  Labor Day (1st Monday of September), Thanksgiving (4th Thursday of November), Christmas.
  Other holidays falling on Saturday move to Friday, and on Sunday to Monday.
- **Known unscheduled closures:** 2 Jan 2007, 29 and 30 Oct 2012, 5 Dec 2018, 9 Jan 2025.
  The owner's overrides add to these.
- Times are converted with the official New York time zone, so daylight-saving changes are
  handled (e.g. the open is 14:30 UTC on 2 March 2026 and 13:30 UTC on 9 March 2026).

---

## 10. Harness

- **Loop:** at each session the ledger executes the previous session's orders at today's
  open and values the sleeve at today's close; then the strategy decides using a view that
  ends today. Buy sizes are fractions of equity at today's close.
- **Splits in backtests:** histories are split-adjusted, so past prices and fills are already
  in post-split units and the backtest does **not** apply split events. The live ledger,
  which holds fills recorded before a split, does apply them (section 4.5).
- **Leak detector:** for each probe date T, all data after T is replaced by random valid
  data (prices rescaled between 0.5x and 1.5x, fake dividends added). Every decision up to T
  must be identical. Tested classes: future shift, centered window, full-sample statistic,
  back-adjusted prices. Timestamp misalignment is a data problem, covered by the data gate
  and the stage 0 contract fixtures.
- **Hidden test period:** development runs get histories physically cut before
  `holdout_start`. Each strategy family gets one look; the use is recorded before the run.
  Result: `inconclusive` if fewer than 3 executed position changes in the period; else
  `fail` if drawdown exceeds the limit or excess Sharpe is not positive; else `pass`. Only a
  Sharpe bucket is reported: below 0, 0 to 0.5, 0.5 to 1, above 1.
- **Freezing `holdout_start`:** once, in CI, on real provider data: the first session on or
  after the date 12 months before the last completed session.
- **Trial log:** append-only, each record holding the hash of the previous one. Trials are
  registered before evaluation. `N = 20 + registered trials`. A verdict counts only if made
  in CI on an intact chain. A new version of a family whose hidden-period result was seen
  needs a written reason.
- **Version hash:** SHA-256 of the strategy code with comments, docstrings and formatting
  normalized away, plus its parameters and every setting the backtest reads.

---

## 11. Promotion gate

Thresholds are frozen; changing any is a new spec version with a full re-run. All on
pre-holdout data, with daily excess returns over SHV (section 5.2):

1. **Drawdown:** largest drop at most the drawdown limit (settings, default 30%).
2. **Return:** excess Sharpe at least SPY's; **or**, only when SPY's Sharpe is positive, at
   least 90% of SPY's with a largest drop at most 70% of SPY's. An undefined Sharpe fails.
3. **Activity:** at least 15 executed position changes.
4. **Costs:** criteria 1 and 2 still hold with double trading costs.
5. **Luck:** Deflated Sharpe probability at least 90% (section 6.3), using the trial log's count.

Each failed criterion is reported in plain words. A strategy enters validation only if the
gate passes and its hidden-period look (section 10) is `pass` or `inconclusive`.

---

## 12. Synthetic markets and the gate's calibration

### 12.1 Generator (tests only)
Deterministic per seed, on the real exchange calendar. The **realistic** scenario has
volatility clustering (GARCH(1,1)), fat tails (Student t, 5 degrees of freedom), overnight
gaps, a crash of about 25 sessions followed by a sharp rebound, a sideways stretch,
quarterly dividends (monthly for SHV), one 2-for-1 split, and correlated tickers. The
**no-edge** scenario has independent fat-tailed returns, constant volatility and equal drift.
Checked properties: autocorrelation of squared returns above 0.05, excess kurtosis above 1,
SPY/QQQ correlation above 0.6, average overnight gap above 0.1%, a largest SPY drop above 25%,
4 dividends a year (12 for SHV).

### 12.2 Gate calibration (16-year series, 21 trials, 30% drawdown limit)
Measured with 1,000 series each (`RUN_SLOW=1`):

| Candidate | Passes | Requirement |
|---|---|---|
| No edge (zero expected excess return) | 1 in 1,000 | under 5% at the 95% upper bound |
| Exactly as good as the index (about 0.5 Sharpe) | 57 in 1,000 | informational, guarded below 12% |
| Clear edge (about 1.5 Sharpe) | 906 in 1,000 | at least 80% |

Strategies S1 to S3 on 100 no-edge markets: 0 of 300 runs passed.

From smaller runs: a true edge of about **0.8 Sharpe passes roughly 40%** of the time and about
**1.2 Sharpe roughly 80%**. The gate is strict by design: a real strategy needs a clearly
better record than the index over the whole backtest to be trusted.

**Known limitation:** a strategy that is truly just as good as the index passes about 6% of
the time, by beating it in-sample by luck. The harm is small (it would behave like the
index), and the hidden test period and live monitoring are further checks.
