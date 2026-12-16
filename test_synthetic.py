"""Smoke test + lookahead check on synthetic prices (no real data)."""
import os, sys, subprocess, shutil, tempfile
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
import breakout as B

rng = np.random.default_rng(1)
tmp = tempfile.gettempdir()
root, rep = os.path.join(tmp, "synth"), os.path.join(tmp, "synth_report")
shutil.rmtree(root, ignore_errors=True); shutil.rmtree(rep, ignore_errors=True); os.makedirs(root)
dates = pd.bdate_range("2014-01-01", "2020-12-31")
for i in range(300):
    vol = rng.uniform(0.015, 0.05)
    r = rng.normal(rng.normal(0.0004, 0.001), vol, len(dates))
    for s in rng.integers(100, len(dates) - 80, 3):  # momentum bursts
        r[s:s + 30] += 0.012
    c = 20 * np.exp(np.cumsum(r))
    o = c * np.exp(rng.normal(0, vol / 3, len(c)))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, vol / 2, len(c))))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, vol / 2, len(c))))
    v = rng.integers(5e5, 5e6, len(c))
    pd.DataFrame(dict(date=dates.strftime("%Y-%m-%d"), open=o, high=h, low=l, close=c, volume=v)
                 ).to_csv(f"{root}/S{i:03d}.csv", index=False)

# lookahead: picks computed on truncated data must equal those on full data
D = B.load(root); F = B.features(D); m_full = B.setups(D, F)
cut = dates[1000]
Dt = {k: v.loc[:cut] for k, v in D.items()}
Ft = B.features(Dt); m_cut = B.setups(Dt, Ft)
assert m_cut.equals(m_full.loc[:cut]), "LOOKAHEAD: setups change when future data is added"
t = len(Dt["close"]) - 1
assert all((a == b).all() for a, b in zip(B.watchlist(Dt, Ft, m_cut, t), B.watchlist(D, F, m_full, t))), \
    "LOOKAHEAD: watchlist changes when future data is added"
print("lookahead check passed;", int(m_full.to_numpy().sum()), "qualifying stock-days")

# one position per stock
r, c = np.nonzero(m_full.to_numpy())
T = B.simulate(D, F, r, c)
for _, g in T.sort_values("entry_i").groupby("j"):
    assert (g["entry_i"].to_numpy()[1:] > g["exit_i"].to_numpy()[:-1]).all(), "overlapping trades in one stock"
print("no-overlap check passed;", len(T), "trades")

# scorecard: write past watchlists for 30 nights, then score them
os.makedirs(rep)
for t in range(len(D["close"]) - 60, len(D["close"]) - 30):
    picks, rand = B.watchlist(D, F, m_full, t)
    day = D["close"].index[t].date()
    for name, cols in (("watchlist", picks), ("random", rand)):
        pd.DataFrame(dict(symbol=D["close"].columns[cols])).to_csv(f"{rep}/{name}_{day}.csv", index=False)

here = os.path.dirname(os.path.abspath(__file__))
for cmd in (["score", "--data", root, "--out", rep],
            ["scan", "--data", root, "--out", rep],
            ["backtest", "--data", root, "--start", "2019-01-01"]):
    subprocess.run([sys.executable, f"{here}/breakout.py", *cmd], check=True)
assert os.path.exists(f"{rep}/scorecard.html") and os.path.exists(f"{rep}/index.html")
print("smoke test passed")
