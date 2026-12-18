# Current focus: Bull vs Bear sentiment app (`sentiment/`)
Free static site with one bullish/bearish bar per ticker, blending news headline tone (Yahoo Finance
RSS scored with VADER + finance word list), analyst ratings (Finnhub, key in FINNHUB_API_KEY), Reddit
buzz (ApeWisdom API), FINRA daily short-sale volume, and insider open-market trades (SEC Form 4;
sales under pre-set 10b5-1 plans shown but not counted). Flags in `score.flags()` call out agreement/divergence.
Live: https://arnie3.github.io/bull-vs-bear/ (repo ARnie3/bull-vs-bear, nightly GitHub Actions 22:30 UTC weekdays;
secrets SEC_USER_AGENT, FINNHUB_API_KEY). Local keys go in git-ignored `.env`. gh CLI here needs GH_CONFIG_DIR=.gh GDELT news API returned 429 from this machine on 2026-12-16; retry from the hosted job. Tone: friendly and clear for ordinary investors, not meme-y.
Keep it light on analysis: rough, explainable rules in `sentiment/score.py`.
Since 2026-12-18: analysts are re-centred on their usual optimism (75 points = 50%), and Reddit chatter
volume no longer counts as social tone, and News counts only headlines that name the company (`news.about`). Public scorecard (`sentiment/scorecard.py`, on the page): each
evening's 10 most bullish/bearish picks vs all covered stocks, 1 and 4 weeks later, from recorded prices.
```
.venv\Scripts\python -m sentiment.build [--top 300]   # writes site/index.html + history/<date>.json
```
- SEC needs a contact header: the owner sets env var `SEC_USER_AGENT` ("AppName email") themselves.
  Without it the build skips insider data.
- `sentiment/tickers.txt` = always-covered tickers. `cache/` = API cache (SEC filings cached forever).
- Use official/free APIs; don't scrape sites whose terms forbid it (X, StockTwits, TipRanks, Finviz).

---

# Trend Scanner (v2) — nightly watchlist + live scorecard

## What this is
A nightly end-of-day stock scanner meant to surface opportunities for ordinary part-time investors.
After the US close it lists the 10 strongest liquid US stocks in a clear uptrend
(CSV + phone-friendly HTML with charts), plus a live scorecard of every past pick vs random picks.

Approach (owner's decision, 2026-12-16): **keep it simple, no heavy data analysis.** Markets change,
precision isn't the goal. The live public scorecard is the test, not more backtesting.
Don't add analysis layers, grids or statistics unless the owner asks.

History: v1 (tight-base breakouts, buy-stop entry) was killed: on 2024-12 → 2026-12 data it lost
to random picks (−0.13R vs ≈0R). It's kept in `archive/`; results are in `SALVAGE.md`.

## Files
- `breakout.py` — `scan` (tonight's list), `score` (update scorecard), `backtest` (quick picks-vs-random check)
- `test_synthetic.py` — smoke test + lookahead check on fake data
- `archive/` — killed v1 scanner and its test
- `SALVAGE.md` — v1 review notes and kill-test result
- `data/daily/us/` — Stooq US daily bulk files (`d_us_txt.zip`, unzipped)

## Setup
```
python -m venv .venv            # system Python (C:\Python311) isn't writable
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python test_synthetic.py   # sanity check, ~30 s
```

## Data
Stooq's free bulk file (stooq.com → database → US daily ASCII). Stooq blocks scripted downloads,
so the owner downloads it manually. The file has **no delisted stocks**. The loader skips ETF folders,
preferreds (`_`), warrants/units/rights (`-WS/-U/-R`), never-liquid names and bad bars.

## Nightly routine
```
.venv\Scripts\python breakout.py scan  --data data/daily/us --out report   # writes watchlist_<date>.csv, random_<date>.csv, index.html, charts
.venv\Scripts\python breakout.py score --data data/daily/us --out report   # scorecard.csv + scorecard.html from all past lists
```
Keep every `watchlist_*.csv` / `random_*.csv` in `report/`: they are the scorecard's record.

## Pick rules (defaults in `P` at top of breakout.py)
- Pool: price ≥ $5, 20-day avg $ volume ≥ $10M, 20-day ADR 3–10%
- Excluded via `data/symbols/nasdaqtraded.txt` (Nasdaq's public symbol directory; re-download
  occasionally from nasdaqtrader.com/dynamic/symdir/nasdaqtraded.txt): ETFs/ETNs (Stooq files some
  leveraged/inverse funds as stocks), test issues, Nasdaq names flagged deficient/delinquent/bankrupt
- Strong: 3-month return in top 10% of liquid stocks; close ≥ 30% above 63-day low
- Trend: close > SMA20, SMA10 > SMA20 > SMA50
- Top 10 by 3-month strength. Random comparison: 10 other stocks from the pool, seeded by date

## Trade rules (scorecard + backtest)
- Buy at next open; stop = entry − 1 ADR (stopped on entry day if low hits it)
- Sell half at close of day 3, stop to breakeven; exit rest at next open after a close < SMA10
- Max hold 120 days; costs 0.1% per side; one position per stock at a time

## Audience test (unchanged)
Post nightly watchlist free (newsletter + X/Reddit) with the public scorecard.
- Week 4: < 100 subscribers or < 30% open rate → kill
- Week 8: < 300 subscribers → kill
- Week 8: offer €9/mo alerts pre-order; < 10 pre-orders → kill
If the scorecard shows picks persistently not beating random, say so publicly. That's the point of it.

## Must-keep
- Publishing exchange-derived data commercially needs a data display licence — sort before charging
- Output is screen results, not advice; keep "education only, not investment advice" on everything
