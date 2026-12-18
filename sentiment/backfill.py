"""Rebuild past days for the News, Social and Overall charts, so new charts aren't empty.

Each past trading day is scored with the same rules as the live bars, using sources that keep history:
  News     Finnhub company news (free plan keeps a year): that day's 20 latest headlines from the past week
  Social   r/wallstreetbets tone (Tradestie keeps every day) + Bluesky posts from the 3 days before
  Analysts Finnhub's monthly rating counts, as they stood that month
  Insiders SEC Form 4 open-market trades in the 90 days before
  Overall  average of the above plus that day's short-selling bar (already rebuilt from FINRA)
Big-investor stakes (13D/13G) are left out of rebuilt days. Results land in cache/backfill/<T>.json;
`merge` writes them into series/ (the chart history on the `data` branch).

  .venv\\Scripts\\python -m sentiment.backfill news     # Finnhub headlines (slow: ~1 request/second)
  .venv\\Scripts\\python -m sentiment.backfill rest     # Reddit, Bluesky, analysts, insiders
  .venv\\Scripts\\python -m sentiment.backfill merge    # write into series/
"""
import glob, datetime as dt, json, os, sys, time
from . import finra, news, reddit, bluesky, sec_insiders, analysts, series
from .common import CACHE, cached_json, get, sec_user_agent
from .score import news_pct, social_pct, analyst_points, analyst_recentre, insider_pct

DAYS = 31
FIRST_LIVE = "2026-12-16"  # first evening snapshot (its list of Bluesky names is reused)
REBUILD_UNTIL = "2026-12-17"  # first day with real overall readings; days before it are rebuilt
OUT = os.path.join(CACHE, "backfill")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def trading_days():
    out, d = [], dt.date.fromisoformat(REBUILD_UNTIL) - dt.timedelta(days=1)
    while len(out) < DAYS:
        if d.weekday() < 5 and finra._day(d.strftime("%Y%m%d")):
            out.append(d)
        d -= dt.timedelta(days=1)
    return sorted(out)


def tickers():
    return sorted(f[:-5] for f in os.listdir(series.DIR) if f.endswith(".json"))


def _save(kind, t, data):
    os.makedirs(os.path.join(OUT, kind), exist_ok=True)
    with open(os.path.join(OUT, kind, f"{t}.json"), "w", encoding="utf-8") as f:
        json.dump(data, f)


def _quiet():
    """Stay off Finnhub while the hosted job uses the same key (runs at 13:00/16:00/19:00 and 22:30 UTC)."""
    while True:
        now = dt.datetime.now(dt.timezone.utc)
        m = now.hour * 60 + now.minute
        busy = any(a <= m < b for a, b in ((13 * 60 - 2, 13 * 60 + 25), (16 * 60 - 2, 16 * 60 + 25),
                                           (19 * 60 - 2, 19 * 60 + 25), (22 * 60 + 28, 23 * 60 + 50)))
        if not busy:
            return
        time.sleep(60)


# ---------------------------------------------------------------- news
def _finnhub(t, a, b, key):
    url = f"https://finnhub.io/api/v1/company-news?symbol={t.replace('-', '.')}&from={a}&to={b}&token={key}"
    def pull():
        _quiet()
        return [dict(title=x.get("headline", ""), date=dt.datetime.fromtimestamp(x["datetime"], dt.timezone.utc).date().isoformat(),
                     link=x.get("url", "")) for x in json.loads(get(url, min_gap=1.1)) if x.get("headline")]
    return cached_json(f"news_hist/{t}_{a}_{b}.json", pull)


def run_news(days):
    key = analysts.api_key()
    start, end = days[0] - dt.timedelta(days=7), days[-1]
    ts = tickers()
    names = {}  # company names from the saved snapshots, newest last, so only headlines naming the company count
    for f in sorted(glob.glob(os.path.join(os.path.dirname(CACHE), "history", "*.json"))):
        names.update({r["ticker"]: r["name"] for r in json.load(open(f, encoding="utf-8"))["rows"]})
    for n, t in enumerate(ts, 1):
        rel = news.about(t, names.get(t) or t)
        hs, seen, cur = [], set(), end
        try:
            while cur >= start:
                a = max(start, cur - dt.timedelta(days=9))
                got = _finnhub(t, a.isoformat(), cur.isoformat(), key)
                for h in got:
                    if h["title"] not in seen:
                        seen.add(h["title"]); hs.append(h)
                if len(got) >= 240:  # capped: the request only reached back to its oldest headline
                    oldest = dt.date.fromisoformat(min(h["date"] for h in got))
                    cur = min(oldest, cur) - dt.timedelta(days=1)
                else:
                    cur = a - dt.timedelta(days=1)
        except Exception as e:
            log(f"{t}: news failed ({str(e).replace(key or '-', '***')[:120]})")
        out = {}
        for d in days:
            lo = (d - dt.timedelta(days=7)).isoformat()
            win = sorted((h for h in hs if lo <= h["date"] <= d.isoformat() and rel(h["title"])), key=lambda h: h["date"], reverse=True)[:20]
            if win:
                x = news.summarize([dict(h) for h in win])
                n_day = sum(h["date"] == d.isoformat() and rel(h["title"]) for h in hs)  # the chart's daily volume
                out[d.isoformat()] = [news_pct(x), n_day]
        _save("news", t, out)
        if n % 25 == 0:
            log(f"news {n}/{len(ts)}")


# ---------------------------------------------------------------- social, analysts, insiders
def run_rest(days):
    ts = tickers()
    hist = json.load(open(os.path.join(os.path.dirname(CACHE), "history", f"{FIRST_LIVE}.json"), encoding="utf-8"))
    sky_names = {r["ticker"] for r in hist["rows"] if r.get("bluesky")}
    rdt = {d: reddit.fetch(days=3, end=d) for d in days}
    log(f"reddit: {len(days)} days; bluesky for {len(sky_names)} stocks")
    tmap, ua = sec_insiders.ticker_map(), sec_user_agent()
    since_all = (days[0] - dt.timedelta(days=90)).isoformat()
    for n, t in enumerate(ts, 1):
        # analysts: monthly rows from the cached Finnhub reply
        p = os.path.join(CACHE, "analysts", f"{t}.json")
        arows = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
        arows = sorted((r for r in arows if isinstance(r, dict) and r.get("period")), key=lambda r: r["period"])
        # insiders: every open-market trade since 90 days before the first rebuilt day
        trades = []
        if tmap.get(t) and ua:
            cik = tmap[t][0]
            try:
                for acc, doc, fdate in sec_insiders._form4_list(cik, since_all, ua):
                    fn = os.path.join(CACHE, "sec", "form4", acc + ".json")
                    f4 = json.load(open(fn, encoding="utf-8")) if os.path.exists(fn) else None
                    if not f4 or f4.get("v") != sec_insiders.PARSER_VERSION:
                        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc.split('/')[-1]}"
                        try:
                            f4 = sec_insiders._parse(get(url, ua, sec_insiders.GAP))
                        except Exception:
                            continue
                        os.makedirs(os.path.dirname(fn), exist_ok=True)
                        json.dump(f4, open(fn, "w", encoding="utf-8"))
                    trades += [(f4["owner"], tr["code"], f4.get("planned"), tr["date"]) for tr in f4["trades"]]
            except Exception as e:
                log(f"{t}: insiders failed ({e})"); trades = None
        out = {}
        for d in days:
            ds = d.isoformat()
            # social
            sky = None
            if t in sky_names:
                try:
                    sky = bluesky.summarize(t, bluesky.search_window(t, (d - dt.timedelta(days=3)).isoformat(),
                                                                     (d + dt.timedelta(days=1)).isoformat()),
                                            (d - dt.timedelta(days=3)).isoformat())
                except Exception as e:
                    log(f"{t} {ds}: bluesky failed ({e})")
            op = rdt[d].get(t)
            soc = social_pct(dict(reddit=dict(opinion=op, buzz=None), bluesky=sky))
            svol = ((op or {}).get("comments") or 0) + ((sky or {}).get("n") or 0) or None
            # analysts as they stood that month
            ana = None
            past = [r for r in arows if r["period"] <= ds]
            if past:
                r = past[-1]
                c = {k: int(r.get(k) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
                if sum(c.values()):
                    # raw points; merge re-centres them
                    ana = analyst_points(dict(strong_buy=c["strongBuy"], buy=c["buy"], hold=c["hold"], sell=c["sell"],
                                           strong_sell=c["strongSell"], total=sum(c.values())))
            # insiders over the 90 days before (planned 10b5-1 sales not counted, like the live bar)
            ins = None
            if trades is not None and tmap.get(t):
                lo = (d - dt.timedelta(days=90)).isoformat()
                win = [x for x in trades if lo <= x[3] <= ds]
                ins = insider_pct(dict(buyers={x[0] for x in win if x[1] == "P"},
                                       sellers={x[0] for x in win if x[1] == "S" and not x[2]}))
            out[ds] = [soc, svol, ana, ins]
        _save("rest", t, out)
        if n % 25 == 0:
            log(f"rest {n}/{len(ts)}")


# ---------------------------------------------------------------- merge into the chart history
def merge(days):
    n_files = n_days = 0
    for t in tickers():
        def rd(kind):
            p = os.path.join(OUT, kind, f"{t}.json")
            return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
        nw, rs = rd("news"), rd("rest")
        if not nw and not rs:
            continue
        sd = series._load(t)
        by_day = {}
        for x in sd["r"]:
            by_day.setdefault(dt.datetime.fromtimestamp(x[0], dt.timezone.utc).date().isoformat(), []).append(x)
        changed = False
        for d in days:
            ds = d.isoformat()
            rows = by_day.get(ds, [])
            if ds >= REBUILD_UNTIL:
                continue  # real readings are never overwritten; rebuilt days before launch are redone
            news_v, news_n = (nw.get(ds) or [None, None])
            soc, svol, ana, ins = (rs.get(ds) or [None, None, None, None])
            ana = analyst_recentre(ana)  # stored as raw points (same as the old analyst %)
            short = next((x[4] for x in rows if x[4] is not None), None)
            vals = [v for v in (news_v, soc, ana, ins, short) if v is not None]
            if not vals:
                continue
            overall = round(sum(vals) / len(vals))
            if rows:
                x = rows[0]
                x[1], x[2], x[3], x[5], x[6] = overall, news_v, soc, news_n, svol
            else:
                ts = int(dt.datetime(d.year, d.month, d.day, 22, 30, tzinfo=dt.timezone.utc).timestamp())
                sd["r"].append([ts, overall, news_v, soc, None, news_n, svol, None, None])
            changed = True; n_days += 1
        if changed:
            sd["r"].sort(key=lambda x: x[0])
            series._save(t, sd); n_files += 1
    log(f"merge: {n_days} stock-days into {n_files} files")


if __name__ == "__main__":
    days = trading_days()
    log(f"rebuilding {days[0]} .. {days[-1]} ({len(days)} trading days)")
    {"news": run_news, "rest": run_rest, "merge": merge}[sys.argv[1]](days)
