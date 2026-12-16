# Salvage & alternatives (written 2026-12-16, before any real-data result)

Ground rule: everything below is **pre-registered now, before seeing real results**.
If the main test is KILLED, a variant only counts if it was on this list *and* it passes
on a held-out period it was never tuned on (develop 2012–2018, judge once on 2019–latest).
Trying variants until one passes is the exact cherry-picking criterion 6 exists to stop.

## 1. Review notes on the current test (fixed / still open)
Fixed today:
- **One position per stock.** A stock in a base flags a setup day after day, so the old engine
  could open a new trade in the same name every day while one was still open. That inflated
  criterion 4 (trades/week) and stacked correlated trades. Now: no new entry while held.
- **Loader memory.** Symbols that are never liquid are dropped at load (they can't be setups
  or enter the RS ranking, so results are unchanged). ETF folders are skipped (leveraged ETFs
  are not "stocks" and would dominate the momentum screen). `scan` loads only the last 300 days.
- The test no longer hard-codes `/tmp`. It also checks that no stock is ever held twice at once.

Added (diagnostics only, reported under `diagnostics` in results.json; kill criteria unchanged):
- Bad-bar cleaning at load (non-positive prices, high < low, open/close outside the bar).
- **Strong-trend, no-base peer group:** stocks passing every scan filter (liquid, ADR ≥ 3%,
  top-10% RS, 30%+ off the 63-day low, uptrend) except the tight base. Tested with both
  next-open and breakout entries. This is the strictest test of whether the base adds value.
- Random and momentum baselines re-run with the **same breakout (buy-stop) entry** as the strategy.
- Strategy at **0.25% per side** costs.
- 95% CI on avg R from a **week-block bootstrap** (same-week trades are correlated).
How to read them: a real edge should beat the strong-trend no-base group under *both* entry
types, stay > 0 at 0.25% costs, and have a CI lower bound above 0.

Still open (noted, not changed — changing these would move the goalposts):
- Baselines enter at the **next open**, while the strategy enters on a **buy-stop above the pivot**.
  So criteria 2–3 compare entry mechanics as well as stock selection. If the strategy fails
  2–3 narrowly, the fair re-check is baselines using a buy-stop at their own 10-day high.
  That is a cleaner test, not a looser one, so it is pre-registered here.
- Portfolio tie-break sorts same-day entries by R (worst first). It's conservative but it uses
  the outcome. Only the CAGR/drawdown lines are affected, not the kill criteria.
- A missing bar mid-series ends a trade at the previous close. This is rare on Stooq.

## 2. Strategy variants worth one pre-registered shot each
Each is a known, published idea, not something made up after seeing data:
| Variant | Why it might help | Cost |
|---|---|---|
| **Market regime filter**: only trade when SPY (or % of stocks > SMA50) is in an uptrend | Breakouts fail in bad tapes. Usually the biggest single improvement | 3 lines |
| **Volume confirmation**: breakout-day volume ≥ 1.5× 50-day average, entry **at the close** | Can't be checked intraday with EOD data, so entry moves to the close | small |
| **Skip earnings within the next 5 days** | Gap risk blows through a 1-ADR stop | needs an earnings calendar |
| **Wider/structural stop** (below base low) with smaller size | 1-ADR stops on 3%+ ADR names get shaken out | 1 line |

Test them as a family: report all four, and count a "pass" only if it holds on the 2019+ holdout.

## 3. Data / tech stack
The code (pandas/numpy, one file) is fine for this scale. The weak link is **data**, not the stack.
- **Stooq (free):** fine for a kill test, but delisted stocks are mostly missing. A *pass* means little.
- **Survivorship-free options for the re-test:** Norgate Data (built for exactly this, includes
  delisted US stocks, paid subscription), Sharadar SEP via Nasdaq Data Link, and Polygon/Massive
  flat files. Check current prices yourself; they change.
- **Speed:** the 27-setting grid runs `simulate` 27× in pure Python. If it's too slow on the full
  universe, `numba` on `simulate` is a ~10-line change. Don't switch to a framework
  (vectorbt/zipline/backtrader). That would add learning time without adding information.

## 4. Product-level salvage (if the edge test fails)
A failed edge test kills "pay us for our picks." It doesn't automatically kill every product here:
- **Sell the workflow, not the alpha:** the scorecard plus alerts on the *user's own* watchlist
  ("tell me when my stock breaks its pivot"). The value is automation and discipline, so it
  needs no edge claim. Competition: TradingView alerts, Finviz, Deepvue, MarketSurge. That market is
  crowded, so this needs its own quick demand test (same week-4/week-8 thresholds).
- **Licence-light publishing:** post tickers and pivot/stop levels only, and link or embed
  TradingView charts instead of rendering price charts yourself. That cuts how much exchange data
  you redistribute. Confirm with the data vendor before charging.
- The audience test is cheap, so it could run *in parallel* with the backtest, but only with
  the public scorecard from day one, and only if the backtest isn't already KILLED.

## Order of operations
1. Run the main backtest as written → record verdict in this file, unedited.
2. If KILLED narrowly on 2–3 only: run the buy-stop baseline re-check (§1).
3. If KILLED otherwise: run §2 variants on 2012–2018, then judge once on 2019+.
4. Any pass → re-test on survivorship-free data before posting anything.

## Result log
**2026-12-16, Stooq US stocks, 2024-12-16 → 2026-12-15 (window chosen by user), 4,104 symbols loaded: KILLED.**
- Strategy: 885 trades, avg −0.126R, win 36%, PF 0.75, longest losing streak 21. Week-bootstrap 95% CI [−0.236, −0.012].
- Criteria: 1 FAIL, 2 FAIL (random liquid −0.006R), 3 FAIL (momentum-only −0.082R), 4 PASS (8.5/wk),
  5 FAIL (−0.203R without best year), 6 FAIL (0 of 27 settings > +0.1R; all 27 negative).
- Diagnostics: strong-trend/no-base −0.120R (buy-stop entry) / +0.068R (next-open entry);
  at 0.25% costs −0.173R; portfolio CAGR −34.7%, max DD −58.1%.
- Data has **no delisted stocks**, which flatters the result, so the true number is likely worse.
- Note: buy-stop entries underperformed next-open entries in every peer group (by 0.06–0.19R).
