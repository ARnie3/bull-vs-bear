"""
Nightly breakout scanner + kill-test backtest (prototype).

Usage
  python breakout.py scan     --data DIR_OR_PARQUET [--out report_dir]
  python breakout.py backtest --data DIR_OR_PARQUET [--start 2012-01-01] [--out results_dir]

Data: a folder of per-ticker daily CSV/TXT files (Stooq bulk format or plain
date,open,high,low,close,volume), or one long parquet/CSV with a symbol column.
Prices should be split-adjusted.

Everything a signal uses on day t is known at the close of day t. The trade is
taken on day t+1, only if price trades above the pivot.
"""
import argparse, os, sys, json, math
import numpy as np
import pandas as pd

# ---------------------------------------------------------------- parameters
P = dict(
    min_price=5.0,        # $
    min_dollar_vol=10e6,  # 20-day average $ volume
    min_adr=0.03,         # 20-day average daily range (high/low - 1)
    rs_min=0.90,          # 3-month return percentile vs liquid universe
    prior_move=0.30,      # close at least 30% above 63-day low
    base_len=10,          # days in the consolidation
    tight_mult=2.5,       # consolidation range <= tight_mult * ADR
    near_pivot=0.95,      # close within 5% of the pivot
    max_gap_adr=1.0,      # skip if the open gaps > 1 ADR above the pivot
    cost=0.001,           # per side, fees + slippage
    partial_day=3,        # sell half at the close of day 3 after entry
    max_hold=120,
)

# ---------------------------------------------------------------- loading
def _norm_cols(df):
    df.columns = [c.strip().strip("<>").lower() for c in df.columns]
    ren = {"vol": "volume", "ticker": "symbol"}
    return df.rename(columns=ren)

def load(path, start=None, tail=None):
    """Return dict of wide float32 frames: open, high, low, close, volume."""
    frames = {k: {} for k in ("open", "high", "low", "close", "volume")}
    cutoff = pd.Timestamp(start) - pd.Timedelta(days=450) if start else None

    def add(sym, df):
        df = _norm_cols(df)
        if "date" not in df or len(df) < 60:
            return
        d = df["date"].astype(str)
        df["date"] = pd.to_datetime(d, format="%Y%m%d" if d.str.len().iloc[0] == 8 else None, errors="coerce")
        df = df.dropna(subset=["date"]).drop_duplicates("date").set_index("date").sort_index()
        if cutoff is not None:
            df = df[df.index >= cutoff]
        if tail:
            df = df.iloc[-tail:]
        if len(df) < 60:
            return
        # drop bad prints: non-positive prices, high < low, close/open outside the bar
        ok = ((df[["open", "high", "low", "close"]] > 0).all(axis=1) & (df["high"] >= df["low"])
              & df["close"].between(df["low"], df["high"]) & df["open"].between(df["low"], df["high"]))
        df = df[ok]
        if len(df) < 60:
            return
        # never liquid -> can never be a setup or enter the RS ranking; drop to save memory
        dv = (df["close"] * df["volume"]).rolling(20).mean()
        if not ((df["close"] >= P["min_price"]) & (dv >= P["min_dollar_vol"])).any():
            return
        for k in frames:
            frames[k][sym] = df[k].astype("float32")

    if os.path.isfile(path):
        long = pd.read_parquet(path) if path.endswith(".parquet") else pd.read_csv(path)
        long = _norm_cols(long)
        if "adj_close" in long:  # scale OHLC to adjusted
            f = long["adj_close"] / long["close"]
            for k in ("open", "high", "low", "close"):
                long[k] = long[k] * f
        for sym, g in long.groupby("symbol"):
            add(str(sym), g.drop(columns=["symbol"]))
    else:
        for root, dirs, files in os.walk(path):
            # stocks only: skip Stooq's ETF folders (leveraged ETFs would pollute the scan)
            dirs[:] = [x for x in dirs if "etf" not in x.lower()]
            for fn in files:
                if not fn.lower().endswith((".csv", ".txt")):
                    continue
                sym = fn.rsplit(".", 1)[0].upper().replace(".US", "")
                # common stock only: Stooq marks preferreds with "_", and warrants/units/rights
                # with -WS/-U/-R (share classes like BRK-B are kept)
                if "_" in sym or sym.rsplit("-", 1)[-1] in ("WS", "W", "U", "R", "RT") and "-" in sym:
                    continue
                try:
                    add(sym, pd.read_csv(os.path.join(root, fn)))
                except Exception:
                    pass
    if not frames["close"]:
        sys.exit("No price files loaded from " + path)
    out = {k: pd.DataFrame(v).sort_index() for k, v in frames.items()}
    if tail:  # keep the last `tail` market days; drops long-dead tickers
        keep = out["close"].iloc[-tail:].notna().any()
        out = {k: v.iloc[-tail:].loc[:, keep] for k, v in out.items()}
    print(f"loaded {out['close'].shape[1]} symbols, {out['close'].shape[0]} days "
          f"({out['close'].index[0].date()} .. {out['close'].index[-1].date()})", file=sys.stderr)
    return out

# ---------------------------------------------------------------- features
def features(D, p=P):
    O, H, L, C, V = (D[k] for k in ("open", "high", "low", "close", "volume"))
    F = {}
    F["sma10"] = C.rolling(10).mean()
    F["sma20"] = C.rolling(20).mean()
    F["sma50"] = C.rolling(50).mean()
    dr = H / L - 1
    F["adr20"] = dr.rolling(20).mean()
    F["adr5"] = dr.rolling(5).mean()
    F["dv20"] = (C * V).rolling(20).mean()
    F["ret63"] = C / C.shift(63) - 1
    F["liquid"] = (C >= p["min_price"]) & (F["dv20"] >= p["min_dollar_vol"])
    F["rs"] = F["ret63"].where(F["liquid"]).rank(axis=1, pct=True)
    F["prior"] = C / L.rolling(63).min() - 1
    F["pivot"] = H.rolling(p["base_len"]).max()
    F["base_low"] = L.rolling(p["base_len"]).min()
    F["range"] = F["pivot"] / F["base_low"] - 1
    F["trend"] = (C > F["sma20"]) & (F["sma10"] > F["sma20"]) & (F["sma20"] > F["sma50"])
    return F

def setups(D, F, p=P, rs_min=None, prior=None, tight=None):
    rs_min = p["rs_min"] if rs_min is None else rs_min
    prior = p["prior_move"] if prior is None else prior
    tight = p["tight_mult"] if tight is None else tight
    C = D["close"]
    m = (F["liquid"] & (F["adr20"] >= p["min_adr"]) & (F["rs"] >= rs_min)
         & (F["prior"] >= prior) & F["trend"]
         & (F["range"] <= tight * F["adr20"]) & (F["adr5"] <= F["adr20"])
         & (C >= p["near_pivot"] * F["pivot"]))
    return m.fillna(False)

# ---------------------------------------------------------------- trade engine
def simulate(D, F, sig_rows, sig_cols, entry_mode="pivot", p=P):
    """sig_rows/cols: integer positions of setup day t. Returns DataFrame of trades."""
    O, H, L, C = (D[k].to_numpy() for k in ("open", "high", "low", "close"))
    S10 = F["sma10"].to_numpy()
    PIV = F["pivot"].to_numpy()
    ADR = F["adr20"].to_numpy()
    n = O.shape[0]
    c = p["cost"]
    out = []
    busy = {}  # symbol -> exit index of its open trade: one position per stock at a time
    order = np.lexsort((np.asarray(sig_cols), np.asarray(sig_rows)))
    for t, j in zip(np.asarray(sig_rows)[order], np.asarray(sig_cols)[order]):
        e = t + 1
        if e >= n or np.isnan(O[e, j]) or np.isnan(ADR[t, j]):
            continue
        if e <= busy.get(j, -1):
            continue  # already holding this stock
        adr = ADR[t, j]
        if entry_mode == "pivot":
            piv = PIV[t, j]
            if not H[e, j] > piv:
                continue  # never triggered
            if O[e, j] > piv * (1 + p["max_gap_adr"] * adr):
                continue  # gapped too far, skip the chase
            raw = max(O[e, j], piv)
        else:  # baseline: buy next open
            raw = O[e, j]
        entry = raw * (1 + c)
        stop0 = raw * (1 - adr)
        risk = entry - stop0 * (1 - c)
        stop, half_done, legs = stop0, False, []
        exit_day = None
        if L[e, j] <= stop:  # conservative: stopped on entry day
            legs.append((1.0, stop)); exit_day = e
        d = e + 1
        while exit_day is None:
            if d >= n or np.isnan(O[d, j]):
                legs.append((1.0 - 0.5 * half_done, C[d - 1, j])); exit_day = d - 1; break
            rem = 1.0 - 0.5 * half_done
            if O[d, j] <= stop:
                legs.append((rem, O[d, j])); exit_day = d; break
            if L[d, j] <= stop:
                legs.append((rem, stop)); exit_day = d; break
            if not half_done and d - e >= p["partial_day"]:
                legs.append((0.5, C[d, j])); half_done = True
                stop = max(stop, raw)  # breakeven on the rest
            elif half_done and C[d, j] < S10[d, j]:
                if d + 1 < n and not np.isnan(O[d + 1, j]):
                    legs.append((0.5, O[d + 1, j])); exit_day = d + 1
                else:
                    legs.append((0.5, C[d, j])); exit_day = d
                break
            if d - e >= p["max_hold"]:
                legs.append((rem, C[d, j])); exit_day = d; break
            d += 1
        busy[j] = exit_day
        px = sum(w * x for w, x in legs) / sum(w for w, _ in legs) * (1 - c)
        out.append((t, j, e, exit_day, entry, stop0, px, (px - entry) / risk, px / entry - 1))
    T = pd.DataFrame(out, columns=["t", "j", "entry_i", "exit_i", "entry", "stop", "exit",
                                   "R", "ret"])
    if len(T):
        idx, cols = D["close"].index, D["close"].columns
        T["date"] = idx[T["entry_i"].to_numpy()]
        T["symbol"] = cols[T["j"].to_numpy()]
        T["days"] = T["exit_i"] - T["entry_i"]
    return T

def stats(T):
    if len(T) == 0:
        return dict(n=0)
    R = T["R"]
    wins, losses = R[R > 0], R[R <= 0]
    streak = cur = 0
    for r in R.to_numpy():
        cur = cur + 1 if r <= 0 else 0
        streak = max(streak, cur)
    return dict(
        n=len(T), win_rate=round((R > 0).mean(), 3), avg_R=round(R.mean(), 3),
        median_R=round(R.median(), 3), avg_win_R=round(wins.mean(), 2) if len(wins) else 0,
        avg_loss_R=round(losses.mean(), 2) if len(losses) else 0,
        profit_factor=round(wins.sum() / -losses.sum(), 2) if losses.sum() < 0 else float("inf"),
        avg_ret_pct=round(100 * T["ret"].mean(), 2), longest_losing_streak=streak,
        avg_days=round(T["days"].mean(), 1),
    )

# ---------------------------------------------------------------- portfolio
def portfolio(T, D, risk_per_trade=0.005, max_open=10):
    """Equal-risk sizing in date order, capped open positions. Returns equity series."""
    if not len(T):
        return pd.Series(dtype=float)
    idx = D["close"].index
    T = T.sort_values(["entry_i", "R"], ascending=[True, True]).reset_index(drop=True)
    pnl = np.zeros(len(idx))
    open_until = []
    for _, r in T.iterrows():
        open_until = [x for x in open_until if x >= r.entry_i]
        if len(open_until) >= max_open:
            continue
        open_until.append(r.exit_i)
        pnl[int(r.exit_i)] += risk_per_trade * r.R
    eq = pd.Series(np.cumprod(1 + pnl), index=idx)  # compounding on closed trades
    return eq

# ---------------------------------------------------------------- commands
def cmd_backtest(a):
    D = load(a.data, a.start)
    F = features(D)
    start_i = D["close"].index.searchsorted(pd.Timestamp(a.start))
    rng = np.random.default_rng(7)
    os.makedirs(a.out, exist_ok=True)

    def run(mask, mode="pivot"):
        r, c = np.nonzero(mask.to_numpy())
        keep = r >= start_i
        return simulate(D, F, r[keep], c[keep], mode)

    m = setups(D, F)
    T = run(m)
    res = {"strategy": stats(T)}

    # baselines: same days, same exits, no setup
    base_ok = (F["liquid"] & (F["adr20"] >= P["min_adr"])).fillna(False).to_numpy()
    mom_ok = (F["liquid"] & (F["adr20"] >= P["min_adr"]) & (F["rs"] >= P["rs_min"]) & F["trend"]).fillna(False).to_numpy()
    def baseline(ok, k=3):
        rows, cols = [], []
        for t in T["t"].unique():
            cand = np.flatnonzero(ok[t])
            if len(cand):
                pick = rng.choice(cand, size=min(k, len(cand)), replace=False)
                rows += [t] * len(pick); cols += list(pick)
        return simulate(D, F, np.array(rows), np.array(cols), "open")
    res["baseline_random_liquid"] = stats(baseline(base_ok))
    res["baseline_momentum_only"] = stats(baseline(mom_ok))

    # diagnostics (reported only; the kill criteria below are unchanged)
    diag = {}
    # (a) same entry trigger for the baselines: random liquid stocks bought on a break of
    #     their own 10-day high, so criteria 2-3 aren't just comparing entry mechanics
    def baseline_pivot(ok, k=20):
        rows, cols = [], []
        for t in T["t"].unique():
            cand = np.flatnonzero(ok[t])
            if len(cand):
                pick = rng.choice(cand, size=min(k, len(cand)), replace=False)
                rows += [t] * len(pick); cols += list(pick)
        return simulate(D, F, np.array(rows), np.array(cols), "pivot")
    diag["baseline_random_liquid_pivot_entry"] = stats(baseline_pivot(base_ok))
    diag["baseline_momentum_only_pivot_entry"] = stats(baseline_pivot(mom_ok))
    # (a2) strictest peer group: passes every scan filter (liquid, ADR, top-10% RS, 30%+ prior
    #      move, uptrend) except the tight base. If the strategy can't beat this, the base adds nothing.
    strong_ok = (F["liquid"] & (F["adr20"] >= P["min_adr"]) & (F["rs"] >= P["rs_min"])
                 & (F["prior"] >= P["prior_move"]) & F["trend"]).fillna(False).to_numpy() & ~m.to_numpy()
    diag["baseline_strong_trend_no_base_open_entry"] = stats(baseline(strong_ok))
    diag["baseline_strong_trend_no_base_pivot_entry"] = stats(baseline_pivot(strong_ok))
    # (b) costs at 0.25% per side (breakout buy-stops in 3%+ ADR names often slip more than 0.1%)
    r_, c_ = np.nonzero(m.to_numpy()); keep_ = r_ >= start_i
    diag["strategy_cost_0.25pct"] = stats(simulate(D, F, r_[keep_], c_[keep_], "pivot", dict(P, cost=0.0025)))
    # (c) trades cluster in time; bootstrap avg R by resampling whole weeks
    if len(T) > 1:
        wk = T["date"].dt.to_period("W")
        g = T.groupby(wk)["R"].agg(["sum", "count"]).to_numpy()
        bs = rng.integers(0, len(g), (2000, len(g)))
        means = g[bs, 0].sum(1) / g[bs, 1].sum(1)
        diag["avg_R_95ci_week_bootstrap"] = [round(float(x), 3) for x in np.percentile(means, [2.5, 97.5])]
        diag["n_weeks_with_trades"] = int(len(g))
    res["diagnostics"] = diag

    # signals per week that actually triggered
    weeks = max(1, (D["close"].index[-1] - D["close"].index[start_i]).days / 7)
    res["triggered_per_week"] = round(len(T) / weeks, 2)
    res["setups_per_night_median"] = float(m.iloc[start_i:].sum(axis=1).median())

    # by year + drop-best-year
    if len(T):
        T["year"] = T["date"].dt.year
        by = T.groupby("year")["R"].agg(["count", "mean"]).round(3)
        res["by_year"] = {int(k): dict(n=int(v["count"]), avg_R=float(v["mean"])) for k, v in by.iterrows()}
        best = by["mean"].idxmax()
        res["avg_R_without_best_year"] = round(T[T["year"] != best]["R"].mean(), 3)
        res["share_of_total_R_from_top_10pct_trades"] = round(
            T["R"].nlargest(max(1, len(T) // 10)).sum() / T["R"].sum(), 2) if T["R"].sum() > 0 else None

    # parameter sensitivity (stops us cherry-picking one lucky setting)
    grid = []
    for rs in (0.85, 0.90, 0.95):
        for pr in (0.2, 0.3, 0.5):
            for ti in (2.0, 2.5, 3.0):
                g = stats(run(setups(D, F, rs_min=rs, prior=pr, tight=ti)))
                grid.append(dict(rs=rs, prior=pr, tight=ti, n=g.get("n", 0), avg_R=g.get("avg_R")))
    res["grid"] = grid
    res["grid_share_avg_R_above_0.1"] = round(np.mean([(g["avg_R"] or -9) > 0.1 for g in grid]), 2)

    eq = portfolio(T, D)
    if len(eq):
        eq = eq.iloc[start_i:]
        yrs = (eq.index[-1] - eq.index[0]).days / 365.25
        dd = eq / eq.cummax() - 1
        under = (dd < 0).astype(int)
        longest_uw = int(under.groupby((under == 0).cumsum()).sum().max())
        res["portfolio"] = dict(cagr_pct=round(100 * (eq.iloc[-1] ** (1 / yrs) - 1), 1),
                                max_drawdown_pct=round(100 * dd.min(), 1),
                                longest_underwater_days=longest_uw)
        eq.to_csv(os.path.join(a.out, "equity.csv"))

    # pre-registered kill criteria
    s, b, mo = res["strategy"], res["baseline_random_liquid"], res["baseline_momentum_only"]
    k = {
        "1_expectancy_above_0.1R_after_costs": s.get("avg_R", -9) > 0.1,
        "2_beats_random_baseline_by_0.15R": s.get("avg_R", -9) - b.get("avg_R", 0) > 0.15,
        "3_beats_momentum_only_baseline": s.get("avg_R", -9) > mo.get("avg_R", 0),
        "4_at_least_2_triggered_trades_per_week": res["triggered_per_week"] >= 2,
        "5_still_positive_without_best_year": res.get("avg_R_without_best_year", -9) > 0,
        "6_most_parameter_settings_work": res["grid_share_avg_R_above_0.1"] >= 0.6,
    }
    res["kill_criteria"] = {kk: ("PASS" if v else "FAIL") for kk, v in k.items()}
    res["verdict"] = "SURVIVES (on this data)" if all(k.values()) else "KILLED"
    T.to_csv(os.path.join(a.out, "trades.csv"), index=False)
    with open(os.path.join(a.out, "results.json"), "w") as f:
        json.dump(res, f, indent=2, default=str)
    print(json.dumps({x: res[x] for x in res if x not in ("grid", "by_year")}, indent=2, default=str))

def cmd_scan(a):
    # ~1.5 years is plenty for 63-day features; loading full history wastes GBs of RAM
    D = load(a.data, tail=300)
    F = features(D)
    m = setups(D, F)
    t = len(D["close"]) - 1
    day = D["close"].index[t]
    cols = np.flatnonzero(m.iloc[t].to_numpy())
    rows = []
    for j in cols:
        sym = D["close"].columns[j]
        piv, adr = F["pivot"].iat[t, j], F["adr20"].iat[t, j]
        rows.append(dict(symbol=sym, close=round(float(D["close"].iat[t, j]), 2),
                         pivot=round(float(piv), 2), stop=round(float(piv * (1 - adr)), 2),
                         adr_pct=round(100 * float(adr), 1), rs=round(float(F["rs"].iat[t, j]), 3),
                         base_range_pct=round(100 * float(F["range"].iat[t, j]), 1),
                         dist_to_pivot_pct=round(100 * float(piv / D["close"].iat[t, j] - 1), 1)))
    R = pd.DataFrame(rows)
    if len(R):
        R["score"] = R["rs"] - R["base_range_pct"] / R["adr_pct"] / 10
        R = R.sort_values("score", ascending=False).head(a.top).drop(columns="score")
    os.makedirs(a.out, exist_ok=True)
    R.to_csv(os.path.join(a.out, f"watchlist_{day.date()}.csv"), index=False)
    _charts(D, F, R, t, a.out)
    _html(R, day, a.out)
    print(f"{day.date()}: {len(cols)} setups, top {len(R)} written to {a.out}")
    print(R.to_string(index=False) if len(R) else "(none)")

def _charts(D, F, R, t, out):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    for _, r in R.iterrows():
        j = D["close"].columns.get_loc(r.symbol)
        s = slice(max(0, t - 89), t + 1)
        o, h, l, c = (D[k].iloc[s, j].to_numpy() for k in ("open", "high", "low", "close"))
        fig, ax = plt.subplots(figsize=(6, 3), dpi=110)
        x = np.arange(len(c))
        up = c >= o
        ax.vlines(x, l, h, color=np.where(up, "#2a9d8f", "#e76f51"), lw=0.8)
        ax.vlines(x, np.minimum(o, c), np.maximum(o, c), color=np.where(up, "#2a9d8f", "#e76f51"), lw=3)
        for k, col in (("sma10", "#264653"), ("sma20", "#e9c46a"), ("sma50", "#8d99ae")):
            ax.plot(x, F[k].iloc[s, j].to_numpy(), lw=0.9, color=col, label=k.upper())
        ax.axhline(r.pivot, color="#1d3557", ls="--", lw=1, label=f"pivot {r.pivot}")
        ax.axhline(r.stop, color="#e63946", ls=":", lw=1, label=f"stop {r.stop}")
        ax.set_title(f"{r.symbol}  ADR {r.adr_pct}%  RS {r.rs:.2f}", fontsize=9)
        ax.legend(fontsize=6, loc="upper left"); ax.tick_params(labelsize=6)
        fig.tight_layout(); fig.savefig(os.path.join(out, f"{r.symbol}.png")); plt.close(fig)

def _html(R, day, out):
    cards = "".join(
        f'<div class="c"><img src="{r.symbol}.png"><p><b>{r.symbol}</b> close {r.close} · '
        f'pivot {r.pivot} ({r.dist_to_pivot_pct}% away) · stop {r.stop} · ADR {r.adr_pct}%</p></div>'
        for _, r in R.iterrows())
    html = f"""<!doctype html><meta charset="utf-8"><title>Breakout watchlist {day.date()}</title>
<style>body{{font-family:system-ui;max-width:720px;margin:auto;padding:16px}}.c img{{width:100%}}
.c{{border-bottom:1px solid #ddd;padding:8px 0}}small{{color:#666}}</style>
<h2>Breakout watchlist · {day.date()}</h2>
<p>{len(R)} stocks in tight bases near their pivot. Alert fires if price trades above the pivot.</p>
{cards or '<p>No setups tonight.</p>'}
<small>Screen results for education only. Not investment advice.</small>"""
    open(os.path.join(out, "index.html"), "w").write(html)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("backtest"); b.add_argument("--data", required=True)
    b.add_argument("--start", default="2012-01-01"); b.add_argument("--out", default="results")
    s = sp.add_parser("scan"); s.add_argument("--data", required=True)
    s.add_argument("--out", default="report"); s.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    cmd_backtest(a) if a.cmd == "backtest" else cmd_scan(a)
