"""Reddit opinion: bullish/bearish tone of r/wallstreetbets comments per ticker, from Tradestie's free API
(tradestie.com/api/v1/apps/reddit; no key). Reddit closed new official API keys in 2026, so we use this.
It covers the ~50 most-discussed tickers a day. We add up the last few trading days, weighting each
day's tone by its comment count, so one quiet day doesn't swing the bar."""
import datetime as dt, json
from .common import get, cached_json

API = "https://tradestie.com/api/v1/apps/reddit"


def _day(d):
    def pull():
        rows = json.loads(get(f"{API}?date={d}", min_gap=1.0))
        return rows if isinstance(rows, list) else []
    # past days don't change; today's list fills in during the day
    return cached_json(f"tradestie/{d}.json", pull, max_age_hours=6 if d == dt.date.today().isoformat() else 24 * 365)


def fetch(days=3, log=print, end=None):
    """{ticker: dict(comments, score, days)} summed over the last `days` days with data (up to `end`, default today)."""
    out, got, d = {}, 0, end or dt.date.today()
    for _ in range(days + 6):  # walk back past weekends/holidays
        if got >= days:
            break
        try:
            rows = _day(d.isoformat())
        except Exception as e:
            log(f"  tradestie {d}: failed ({e})"); rows = []
        d -= dt.timedelta(days=1)
        if not rows:
            continue
        got += 1
        for r in rows:
            t, n, s = (r.get("ticker") or "").upper(), int(r.get("no_of_comments") or 0), float(r.get("sentiment_score") or 0)
            if not t or n <= 0:
                continue
            o = out.setdefault(t, dict(comments=0, _w=0.0, days=0))
            o["comments"] += n
            o["_w"] += n * s
            o["days"] += 1
    for o in out.values():
        o["score"] = round(o.pop("_w") / o["comments"], 3)
    if not end:
        log(f"  WallStreetBets opinion: {len(out)} tickers over {got} days")
    return out
