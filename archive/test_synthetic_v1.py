"""Smoke test + lookahead check on synthetic prices (no real data)."""
import os, sys, subprocess, shutil, tempfile
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
import breakout_v1_killtest as B

rng = np.random.default_rng(1)
tmp = tempfile.gettempdir()
root = os.path.join(tmp, "synth")
shutil.rmtree(root, ignore_errors=True); os.makedirs(root)
dates = pd.bdate_range("2014-01-01", "2020-12-31")
for i in range(300):
    drift = rng.normal(0.0004, 0.001)
    vol = rng.uniform(0.015, 0.05)
    r = rng.normal(drift, vol, len(dates))
    # inject momentum bursts followed by tight bases on some names
    for s in rng.integers(100, len(dates) - 80, 3):
        r[s:s + 30] += 0.012; r[s + 30:s + 42] *= 0.25
    c = 20 * np.exp(np.cumsum(r))
    o = c * np.exp(rng.normal(0, vol / 3, len(c)))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, vol / 2, len(c))))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, vol / 2, len(c))))
    v = rng.integers(5e5, 5e6, len(c))
    pd.DataFrame(dict(date=dates.strftime("%Y-%m-%d"), open=o, high=h, low=l, close=c, volume=v)
                 ).to_csv(f"{root}/S{i:03d}.csv", index=False)

# lookahead: setups computed on truncated data must equal those on full data
D = B.load(root); F = B.features(D); m_full = B.setups(D, F)
cut = dates[1000]
Dt = {k: v.loc[:cut] for k, v in D.items()}
m_cut = B.setups(Dt, B.features(Dt))
assert m_cut.equals(m_full.loc[:cut]), "LOOKAHEAD: setups change when future data is added"
print("lookahead check passed;", int(m_full.to_numpy().sum()), "setup-days found")

# one position per stock: no trade may open while the same symbol is still held
r, c = np.nonzero(m_full.to_numpy())
T = B.simulate(D, F, r, c)
for _, g in T.sort_values("entry_i").groupby("j"):
    assert (g["entry_i"].to_numpy()[1:] > g["exit_i"].to_numpy()[:-1]).all(), "overlapping trades in one stock"
print("no-overlap check passed;", len(T), "trades")

here = os.path.dirname(os.path.abspath(__file__))
for cmd in (["backtest", "--data", root, "--start", "2015-06-01", "--out", os.path.join(tmp, "synth_bt")],
            ["scan", "--data", root, "--out", os.path.join(tmp, "synth_scan")]):
    subprocess.run([sys.executable, f"{here}/breakout_v1_killtest.py", *cmd], check=True)
print("smoke test passed")
