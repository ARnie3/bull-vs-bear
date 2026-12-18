"""Chart history: every run appends one reading per stock, so the page can draw sentiment as candles.

Stored as one small file per stock in series/<TICKER>.json (the nightly job keeps series/ on the
repo's `data` branch, so it survives between runs and stays out of the main code history):
  "r": readings  [unix_time, overall, news, social, short, news_vol, social_vol, short_vol, price]
  "e": events    [date, kind, text]   (insider buys, activist stakes, analyst waves, famous funds, Congress)
A day's candle = that day's readings (open = first, close = last, high/low = extremes); the page does
the grouping. Short selling only updates once a day, so it's recorded on the full evening run only.

  .venv\\Scripts\\python -m sentiment.series backfill   # rebuild ~3 months of short-selling history from FINRA
"""
import datetime as dt, json, os, sys, time
from .common import ROOT

DIR = os.path.join(ROOT, "series")
KEEP_EVENTS_DAYS = 400


def _load(t):
    p = os.path.join(DIR, f"{t}.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {"r": [], "e": []}


def _save(t, d):
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, f"{t}.json"), "w", encoding="utf-8") as f:
        json.dump(d, f, separators=(",", ":"))


def _money(v):
    return f"${v / 1e6:.1f}M" if v >= 1e6 else f"${v / 1e3:.0f}K"


def events(r, today):
    """Dated, one-line events for the Overall chart's markers, from a full run's record of one stock."""
    out = []
    for b in ((r.get("insiders") or {}).get("buyers") or []):
        if b.get("last"):
            who = b["owner"] + (f" ({b['title']})" if b.get("title") else "")
            out.append([b["last"], "insider", f"Insider buy: {who}, {_money(b['value'])} in 90 days"])
    for f in ((r.get("stakes") or {}).get("filings") or []):
        if f.get("kind") == "13D" and not f.get("amendment") and f.get("date"):
            out.append([f["date"], "activist", f"New activist stake: {f['investor']}, {f['pct']}%"])
    a = r.get("analysts")
    if a and a.get("buys_3m_ago") is not None:
        d = a["strong_buy"] + a["buy"] - a["buys_3m_ago"]
        if abs(d) >= 3:
            out.append([today[:8] + "01", "analysts",
                        f"Analysts {'upgrading' if d > 0 else 'cutting'}: {abs(d)} {'more' if d > 0 else 'fewer'} buy ratings than 3 months ago"])
    for m in r.get("pros") or []:
        if m["act"] in ("new", "sold") and m.get("filed"):
            out.append([m["filed"], "fund", f"{m['person']}: {'new position' if m['act'] == 'new' else 'sold all'}"
                                           f" (quarter to {m['period']})"])
    for name, m in ((r.get("congress") or {}).get("members") or {}).items():
        what = " and ".join(x for x in (f"{m['buy']} buy" + "s" * (m["buy"] > 1) if m["buy"] else "",
                                        f"{m['sell']} sale" + "s" * (m["sell"] > 1) if m["sell"] else "") if x)
        if m.get("last") and what:
            out.append([m["last"], "congress", f"Congress: {name}, {what}"])
    return out


NY = None


def ny_day(ts):
    """The New York trading date of a unix time; candles are grouped by this day on the page too."""
    global NY
    if NY is None:
        from zoneinfo import ZoneInfo
        NY = ZoneInfo("America/New_York")
    return dt.datetime.fromtimestamp(ts, NY).date().isoformat()


def prev_close(t, day):
    """What each of the stock's candles opens at today: the last reading before New York date `day`,
    per chart ({"overall": 53, "news": 50, ...}), plus "_day", the date of that reading."""
    p = os.path.join(DIR, f"{t}.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        rs = sorted(json.load(f).get("r", []), key=lambda x: x[0])  # rebuilt past days are appended out of order
    out = {}
    for x in rs:
        d = ny_day(x[0])
        if d >= day:
            break
        for k, i in (("overall", 1), ("news", 2), ("social", 3), ("short", 4)):
            if x[i] is not None:
                out[k], out["_day"] = x[i], d
    return out


def record(rows, prices, full, short_vol=None, log=print):
    """Append this run's reading for every stock (and, on the full run, its events)."""
    now = int(time.time())
    today = dt.date.today().isoformat()
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_EVENTS_DAYS)).isoformat()
    for r in rows:
        t, s = r["ticker"], r["scores"]
        rd, bs, nw = r.get("reddit") or {}, r.get("bluesky") or {}, r.get("news") or {}
        d = _load(t)
        d["r"].append([now, s.get("overall"), s.get("news"), s.get("social"),
                       s.get("short") if full else None,
                       nw.get("n_day", nw.get("n")), (rd.get("comments") or 0) + (bs.get("n") or 0) or None,
                       (short_vol or {}).get(t) if full else None, prices.get(t)])
        if full:
            seen = {(e[0], e[2]) for e in d["e"]}
            d["e"] += [e for e in events(r, today) if (e[0], e[2]) not in seen]
            d["e"] = sorted(e for e in d["e"] if e[0] >= cutoff)
        _save(t, d)
    log(f"series: recorded {len(rows)} stocks")


def export(site, tickers):
    """Copy each covered stock's history into the published site (site/series/<T>.json)."""
    out = os.path.join(site, "series")
    os.makedirs(out, exist_ok=True)
    n = 0
    for t in tickers:
        p = os.path.join(DIR, f"{t}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f, open(os.path.join(out, f"{t}.json"), "w", encoding="utf-8") as g:
                g.write(f.read()); n += 1
    return n


def backfill_short(tickers, days=65, log=print):
    """Short-selling bar for each of the last `days` trading days, from FINRA's archived daily files,
    computed exactly like the live bar (last 5 trading days vs the 20 before). Skips days already recorded."""
    from . import finra
    from .score import short_pct
    files, d, tries = [], dt.date.today(), 0
    while len(files) < days + 25 and tries < 200:
        if d.weekday() < 5:
            data = finra._day(d.strftime("%Y%m%d"))
            if data:
                files.append((d, data))
        d -= dt.timedelta(days=1); tries += 1
    log(f"backfill: {len(files)} FINRA days")
    for t in tickers:
        sd = _load(t)
        have = {dt.datetime.fromtimestamp(x[0], dt.timezone.utc).date() for x in sd["r"] if x[4] is not None}
        added = 0
        for i in range(min(days, len(files) - 25)):
            day, data = files[i]
            if day in have or t not in data:
                continue
            def ratio(chunk):
                s = sum(x[t][0] for _, x in chunk if t in x); v = sum(x[t][1] for _, x in chunk if t in x)
                return 100 * s / v if v > 0 else None
            r, b = ratio(files[i:i + 5]), ratio(files[i + 5:i + 25])
            if r is None or b is None:
                continue
            ts = int(dt.datetime(day.year, day.month, day.day, 22, 30, tzinfo=dt.timezone.utc).timestamp())
            sd["r"].append([ts, None, None, None, short_pct({"change_pp": round(r - b, 1)}),
                            None, None, int(data[t][1]), None])
            added += 1
        if added:
            sd["r"].sort(key=lambda x: x[0])
            _save(t, sd)


if __name__ == "__main__" and sys.argv[1:] == ["backfill"]:
    from . import sp500
    from .build import watchlist
    names = sorted(set(sp500.load() + watchlist() + [f[:-5] for f in os.listdir(DIR) if f.endswith(".json")]
                       if os.path.isdir(DIR) else sp500.load() + watchlist()))
    backfill_short(names)
    print(f"backfilled short selling for up to {len(names)} stocks")
