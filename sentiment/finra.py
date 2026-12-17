"""Short selling: FINRA's free daily short-sale volume files (no key).
Each trading day FINRA publishes, per stock, how many shares traded were short sales.
Much of that is routine market-maker activity, so the *level* says little on its own;
what matters is whether a stock is being shorted more than its own normal lately."""
import datetime as dt, os, urllib.error
from .common import get, CACHE

URL = "https://cdn.finra.org/equity/regsho/daily/CNMSshvol{}.txt"


def _day(d):
    """{symbol: (short_volume, total_volume)} for one trading day, or None if no file (holiday/not out yet)."""
    fn = os.path.join(CACHE, "finra", d + ".txt")
    if not os.path.exists(fn):
        try:
            body = get(URL.format(d), min_gap=0.3).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return None
            raise
        os.makedirs(os.path.dirname(fn), exist_ok=True)
        with open(fn, "w", encoding="utf-8") as f:
            f.write(body)
    out = {}
    with open(fn, encoding="utf-8") as f:
        next(f, None)
        for line in f:
            p = line.split("|")
            if len(p) >= 5 and p[0].isdigit():
                try:
                    out[p[1].replace(".", "-")] = (float(p[2]), float(p[4]))
                except ValueError:
                    pass
    return out


def fetch(tickers, recent=5, base=20, log=print):
    """{ticker: dict(recent_pct, base_pct, change_pp, days)}: short share of volume over the last
    `recent` trading days vs the `base` days before that."""
    days, d = [], dt.date.today()
    tries = 0
    while len(days) < recent + base and tries < 60:
        if d.weekday() < 5:
            data = _day(d.strftime("%Y%m%d"))
            if data:
                days.append(data)
        d -= dt.timedelta(days=1); tries += 1
    if len(days) < recent + 5:
        log("FINRA: not enough daily files, skipping short volume")
        return {}
    out = {}
    for t in tickers:
        def ratio(chunk):
            s = sum(x[t][0] for x in chunk if t in x); v = sum(x[t][1] for x in chunk if t in x)
            return (100 * s / v) if v > 0 else None
        r, b = ratio(days[:recent]), ratio(days[recent:])
        if r is None or b is None:
            continue
        out[t] = dict(recent_pct=round(r, 1), base_pct=round(b, 1), change_pp=round(r - b, 1),
                      vol=int(days[0][t][1]) if t in days[0] else None)
    log(f"FINRA: {len(days)} trading days, {len(out)} tickers")
    return out
