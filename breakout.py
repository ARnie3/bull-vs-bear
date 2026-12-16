"""
Nightly trend scanner + live scorecard (v2, simplified).

v1 (tight-base breakouts, buy-stop entry) lost to random picks in testing and is kept
in archive/. v2 keeps only what held up: liquid, strongly trending stocks, bought at
the next open. The live scorecard (picks vs random picks from the same pool) is the test.

Usage
  python breakout.py scan     --data DIR [--out report] [--top 10]   # tonight's watchlist
  python breakout.py score    --data DIR [--out report]              # update the scorecard
  python breakout.py backtest --data DIR [--start 2024-12-16]        # quick picks-vs-random check

Data: folder of per-ticker daily files (Stooq bulk format or date,open,high,low,close,volume),
or one long parquet/CSV with a symbol column. Prices should be split-adjusted.
Everything a pick uses is known at the close of day t; the trade starts at the open of t+1.
"""
import argparse, glob, os, sys, json
import numpy as np
import pandas as pd

# ---------------------------------------------------------------- parameters
P = dict(
    min_price=5.0,        # $
    min_dollar_vol=10e6,  # 20-day average $ volume
    min_adr=0.03,         # 20-day average daily range (high/low - 1)
    max_adr=0.10,         # skip lottery tickets: a 1-ADR stop wider than 10% is no plan for a part-timer
    rs_min=0.90,          # 3-month return percentile vs liquid universe
    prior_move=0.30,      # close at least 30% above 63-day low
    top=10,               # picks per night
    cost=0.001,           # per side, fees + slippage
    partial_day=3,        # sell half at the close of day 3 after entry
    max_hold=120,
)

# ---------------------------------------------------------------- loading
SYMBOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "symbols", "nasdaqtraded.txt")

def excluded_symbols(path=SYMBOLS):
    """Funds and troubled listings from Nasdaq's public directory (nasdaqtrader.com/dynamic/symdir/
    nasdaqtraded.txt): ETFs/ETNs (Stooq files some leveraged/inverse funds as stocks), test issues,
    and Nasdaq stocks flagged deficient/delinquent/bankrupt. Symbols not in the file are kept."""
    if not os.path.exists(path):
        print(f"warning: {path} missing, ETFs filed as stocks will not be removed", file=sys.stderr)
        return set()
    d = pd.read_csv(path, sep="|", dtype=str, keep_default_na=False).iloc[:-1]  # last row = timestamp
    bad = ((d["ETF"] == "Y") | (d["Test Issue"] == "Y")
           | ~d["Financial Status"].isin(["", "N"])
           | d["Security Name"].str.contains(r"\bETN\b|Exchange[- ]Traded", case=False, regex=True))
    return set(d.loc[bad, "Symbol"].str.replace(".", "-", regex=False).str.upper())

def _norm_cols(df):
    df.columns = [c.strip().strip("<>").lower() for c in df.columns]
    return df.rename(columns={"vol": "volume", "ticker": "symbol"})

def load(path, start=None, tail=None):
    """Return dict of wide float32 frames: open, high, low, close, volume."""
    frames = {k: {} for k in ("open", "high", "low", "close", "volume")}
    skip = excluded_symbols()
    cutoff = pd.Timestamp(start) - pd.Timedelta(days=450) if start else None

    def add(sym, df):
        if sym in skip:
            return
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
        # never liquid -> can never be picked or enter the RS ranking; drop to save memory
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
                if "_" in sym or ("-" in sym and sym.rsplit("-", 1)[-1] in ("WS", "W", "U", "R", "RT")):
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
    H, L, C, V = (D[k] for k in ("high", "low", "close", "volume"))
    F = {}
    F["sma10"] = C.rolling(10).mean()
    F["sma20"] = C.rolling(20).mean()
    F["sma50"] = C.rolling(50).mean()
    F["adr20"] = (H / L - 1).rolling(20).mean()
    F["dv20"] = (C * V).rolling(20).mean()
    F["ret63"] = C / C.shift(63) - 1
    F["liquid"] = (C >= p["min_price"]) & (F["dv20"] >= p["min_dollar_vol"])
    F["pool"] = (F["liquid"] & (F["adr20"] >= p["min_adr"]) & (F["adr20"] <= p["max_adr"])).fillna(False)  # what random picks draw from
    F["rs"] = F["ret63"].where(F["liquid"]).rank(axis=1, pct=True)
    F["prior"] = C / L.rolling(63).min() - 1
    F["trend"] = (C > F["sma20"]) & (F["sma10"] > F["sma20"]) & (F["sma20"] > F["sma50"])
    return F

def setups(D, F, p=P):
    """Liquid, volatile enough to move, top-decile 3-month strength, well off its low, uptrend."""
    m = F["pool"] & (F["rs"] >= p["rs_min"]) & (F["prior"] >= p["prior_move"]) & F["trend"]
    return m.fillna(False)

def watchlist(D, F, m, t, top=P["top"]):
    """Picks for day t (strongest RS first) and an equal-size random draw from the same pool."""
    cols = np.flatnonzero(m.iloc[t].to_numpy())
    rs = F["rs"].iloc[t].to_numpy()
    picks = cols[np.argsort(-rs[cols])][:top]
    pool = np.setdiff1d(np.flatnonzero(F["pool"].iloc[t].to_numpy()), picks)
    rng = np.random.default_rng(int(D["close"].index[t].strftime("%Y%m%d")))  # reproducible per night
    rand = rng.choice(pool, size=min(top, len(pool)), replace=False) if len(pool) else np.array([], int)
    return picks, rand

# ---------------------------------------------------------------- trade engine
def simulate(D, F, sig_rows, sig_cols, p=P):
    """Buy at the open after day t. Stop 1 ADR below entry; sell half at the close of day 3
    and move the stop to breakeven; exit the rest at the next open after a close < SMA10.
    One position per stock: a repeat pick while it's still held is ignored."""
    O, H, L, C = (D[k].to_numpy() for k in ("open", "high", "low", "close"))
    S10, ADR = F["sma10"].to_numpy(), F["adr20"].to_numpy()
    n, c = O.shape[0], p["cost"]
    out, busy = [], {}
    rows, cols = np.asarray(sig_rows, int), np.asarray(sig_cols, int)
    order = np.lexsort((cols, rows))
    for t, j in zip(rows[order], cols[order]):
        e = t + 1
        if e >= n or np.isnan(O[e, j]) or np.isnan(ADR[t, j]) or e <= busy.get(j, -1):
            continue
        raw = O[e, j]
        entry, stop0 = raw * (1 + c), raw * (1 - ADR[t, j])
        risk = entry - stop0 * (1 - c)
        stop, half_done, legs, exit_day, still_open = stop0, False, [], None, False
        if L[e, j] <= stop:  # conservative: stopped on entry day
            legs.append((1.0, stop)); exit_day = e
        d = e + 1
        while exit_day is None:
            rem = 1.0 - 0.5 * half_done
            if d >= n or np.isnan(O[d, j]):  # no more data: mark at last close
                legs.append((rem, C[d - 1, j])); exit_day = d - 1; still_open = d >= n; break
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
                else:  # exit signal on the last bar: fill at tomorrow's open, not known yet
                    legs.append((0.5, C[d, j])); exit_day = d; still_open = True
                break
            if d - e >= p["max_hold"]:
                legs.append((rem, C[d, j])); exit_day = d; break
            d += 1
        busy[j] = exit_day
        px = sum(w * x for w, x in legs) / sum(w for w, _ in legs) * (1 - c)
        out.append((t, j, e, exit_day, entry, stop0, px, (px - entry) / risk, px / entry - 1, still_open))
    T = pd.DataFrame(out, columns=["t", "j", "entry_i", "exit_i", "entry", "stop", "exit",
                                   "R", "ret", "open"])
    if len(T):
        idx, names = D["close"].index, D["close"].columns
        T["date"] = idx[T["entry_i"].to_numpy()]
        T["symbol"] = names[T["j"].to_numpy()]
        T["days"] = T["exit_i"] - T["entry_i"]
    return T

def stats(T):
    if len(T) == 0:
        return dict(n=0)
    R = T["R"]
    return dict(n=len(T), win_rate=round((R > 0).mean(), 3), avg_R=round(R.mean(), 3),
                avg_ret_pct=round(100 * T["ret"].mean(), 2), avg_days=round(T["days"].mean(), 1))

# ---------------------------------------------------------------- commands
def cmd_scan(a):
    D = load(a.data, tail=300)
    F = features(D)
    m = setups(D, F)
    t = len(D["close"]) - 1
    day = D["close"].index[t]
    picks, rand = watchlist(D, F, m, t, a.top)

    def rows(cols):
        out = []
        for j in cols:
            c, adr = float(D["close"].iat[t, j]), float(F["adr20"].iat[t, j])
            out.append(dict(symbol=D["close"].columns[j], close=round(c, 2),
                            stop_ref=round(c * (1 - adr), 2), adr_pct=round(100 * adr, 1),
                            rs=round(float(F["rs"].iat[t, j]), 3),
                            ret_3m_pct=round(100 * float(F["ret63"].iat[t, j]), 1)))
        return pd.DataFrame(out, columns=["symbol", "close", "stop_ref", "adr_pct", "rs", "ret_3m_pct"])

    R = rows(picks)
    os.makedirs(a.out, exist_ok=True)
    R.to_csv(os.path.join(a.out, f"watchlist_{day.date()}.csv"), index=False)
    rows(rand).to_csv(os.path.join(a.out, f"random_{day.date()}.csv"), index=False)
    _charts(D, F, R, t, a.out)
    _html(R, day, a.out, int(m.iloc[t].sum()))
    print(f"{day.date()}: {int(m.iloc[t].sum())} stocks qualify, top {len(R)} written to {a.out}")
    print(R.to_string(index=False) if len(R) else "(none)")

def cmd_score(a):
    files = sorted(glob.glob(os.path.join(a.out, "watchlist_*.csv")) + glob.glob(os.path.join(a.out, "random_*.csv")))
    if not files:
        sys.exit(f"No watchlist_*.csv files in {a.out}; run scan first")
    lists = []
    for f in files:
        kind, day = os.path.basename(f)[:-4].split("_", 1)
        df = pd.read_csv(f)
        if len(df):
            lists.append(pd.DataFrame(dict(kind="pick" if kind == "watchlist" else "random",
                                           signal_date=pd.Timestamp(day), symbol=df["symbol"].astype(str))))
    L = pd.concat(lists, ignore_index=True)
    D = load(a.data, start=str(L["signal_date"].min().date()))
    F = features(D)
    idx, names = D["close"].index, D["close"].columns
    L = L[L["signal_date"].isin(idx) & L["symbol"].isin(names)]
    parts = []
    for kind, g in L.groupby("kind"):
        T = simulate(D, F, idx.get_indexer(g["signal_date"]), names.get_indexer(g["symbol"]))
        parts.append(T.assign(kind=kind))
    S = pd.concat(parts, ignore_index=True)
    S["status"] = np.where(S["open"], "open", "closed")
    S["signal_date"] = idx[S["t"].to_numpy()].date
    S["entry_date"] = S["date"].dt.date
    S["exit_date"] = idx[S["exit_i"].to_numpy()].date
    S = S[["kind", "signal_date", "symbol", "entry_date", "entry", "stop", "exit_date", "exit",
           "R", "ret", "days", "status"]].sort_values(["signal_date", "kind", "symbol"])
    S.to_csv(os.path.join(a.out, "scorecard.csv"), index=False)
    closed = S[S["status"] == "closed"]
    summ = {k: stats(closed[closed["kind"] == k]) for k in ("pick", "random")}
    summ["open_trades"] = int((S["status"] == "open").sum())
    _score_html(S, summ, a.out)
    print(json.dumps(summ, indent=2))

def cmd_backtest(a):
    """Quick check: the nightly top-N picks vs the same number of random pool stocks."""
    D = load(a.data, a.start)
    F = features(D)
    m = setups(D, F)
    start_i = D["close"].index.searchsorted(pd.Timestamp(a.start))
    pr, pc, rr, rc = [], [], [], []
    for t in range(start_i, len(D["close"]) - 1):
        picks, rand = watchlist(D, F, m, t, a.top)
        pr += [t] * len(picks); pc += list(picks); rr += [t] * len(rand); rc += list(rand)
    Tp, Tr = simulate(D, F, pr, pc), simulate(D, F, rr, rc)
    weeks = max(1, (D["close"].index[-1] - D["close"].index[start_i]).days / 7)
    by = lambda T: T.groupby(T["date"].dt.year)["R"].mean().round(3).to_dict()
    res = dict(picks=stats(Tp), random=stats(Tr), pick_trades_per_week=round(len(Tp) / weeks, 1),
               picks_by_year=by(Tp), random_by_year=by(Tr))
    print(json.dumps(res, indent=2, default=str))

# ---------------------------------------------------------------- output
def _charts(D, F, R, t, out):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    for _, r in R.iterrows():
        j = D["close"].columns.get_loc(r.symbol)
        s = slice(max(0, t - 89), t + 1)
        o, h, l, c = (D[k].iloc[s, j].to_numpy() for k in ("open", "high", "low", "close"))
        fig, ax = plt.subplots(figsize=(6, 3), dpi=110)
        x = np.arange(len(c))
        col = np.where(c >= o, "#2a9d8f", "#e76f51")
        ax.vlines(x, l, h, color=col, lw=0.8)
        ax.vlines(x, np.minimum(o, c), np.maximum(o, c), color=col, lw=3)
        for k, cc in (("sma10", "#264653"), ("sma20", "#e9c46a"), ("sma50", "#8d99ae")):
            ax.plot(x, F[k].iloc[s, j].to_numpy(), lw=0.9, color=cc, label=k.upper())
        ax.axhline(r.stop_ref, color="#e63946", ls=":", lw=1, label=f"stop ~{r.stop_ref}")
        ax.set_title(f"{r.symbol}  3m {r.ret_3m_pct:+}%  ADR {r.adr_pct}%", fontsize=9)
        ax.legend(fontsize=6, loc="upper left"); ax.tick_params(labelsize=6)
        fig.tight_layout(); fig.savefig(os.path.join(out, f"{r.symbol}.png")); plt.close(fig)

STYLE = """<style>body{font-family:system-ui;max-width:720px;margin:auto;padding:16px}.c img{width:100%}
.c{border-bottom:1px solid #ddd;padding:8px 0}small{color:#666}table{border-collapse:collapse;font-size:13px}
td,th{padding:3px 8px;border-bottom:1px solid #eee;text-align:right}</style>"""

def _html(R, day, out, n_qual):
    cards = "".join(
        f'<div class="c"><img src="{r.symbol}.png"><p><b>{r.symbol}</b> close {r.close} · '
        f'up {r.ret_3m_pct}% in 3 months · stop ~{r.stop_ref} ({r.adr_pct}% below)</p></div>'
        for _, r in R.iterrows())
    sc = '<p><a href="scorecard.html">Scorecard: every past pick vs random picks</a></p>' \
        if os.path.exists(os.path.join(out, "scorecard.html")) else ""
    html = f"""<!doctype html><meta charset="utf-8"><title>Trend watchlist {day.date()}</title>{STYLE}
<h2>Trend watchlist · {day.date()}</h2>
<p>{n_qual} liquid US stocks are in a strong uptrend tonight; these are the {len(R)} strongest.
Plan: buy at tomorrow's open, stop about one day's range below, sell half after 3 days,
exit the rest on a close below the 10-day average.</p>{sc}
{cards or '<p>No stocks qualify tonight.</p>'}
<small>Screen results for education only. Not investment advice.</small>"""
    open(os.path.join(out, "index.html"), "w", encoding="utf-8").write(html)

def _score_html(S, summ, out):
    def line(k):
        s = summ[k]
        return (f"<tr><th>{'Our picks' if k == 'pick' else 'Random picks'}</th><td>{s.get('n', 0)}</td>"
                f"<td>{100 * s.get('win_rate', 0):.0f}%</td><td>{s.get('avg_R', 0):+.2f}R</td>"
                f"<td>{s.get('avg_ret_pct', 0):+.2f}%</td></tr>")
    recent = S.sort_values("signal_date", ascending=False).head(100)
    rows = "".join(f"<tr><td>{r.signal_date}</td><td>{r.kind}</td><td>{r.symbol}</td><td>{r.entry:.2f}</td>"
                   f"<td>{r.exit:.2f}</td><td>{r.R:+.2f}</td><td>{r.status}</td></tr>" for r in recent.itertuples())
    html = f"""<!doctype html><meta charset="utf-8"><title>Scorecard</title>{STYLE}
<h2>Scorecard</h2>
<p>Every pick we've posted, traded by the same simple rules, next to the same number of
random stocks from the same liquid pool. If our picks don't beat random, the list isn't helping.</p>
<table><tr><th></th><th>Closed trades</th><th>Win rate</th><th>Avg R</th><th>Avg return</th></tr>
{line('pick')}{line('random')}</table><p>{summ['open_trades']} trades still open.</p>
<h3>Latest</h3><table><tr><th>Signal</th><th>Type</th><th>Symbol</th><th>Entry</th><th>Exit / last</th>
<th>R</th><th>Status</th></tr>{rows}</table>
<small>Screen results for education only. Not investment advice.</small>"""
    open(os.path.join(out, "scorecard.html"), "w", encoding="utf-8").write(html)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "score", "backtest"):
        s = sp.add_parser(name); s.add_argument("--data", required=True)
        s.add_argument("--out", default="report"); s.add_argument("--top", type=int, default=P["top"])
        if name == "backtest":
            s.add_argument("--start", default="2024-12-16")
    a = ap.parse_args()
    dict(scan=cmd_scan, score=cmd_score, backtest=cmd_backtest)[a.cmd](a)
