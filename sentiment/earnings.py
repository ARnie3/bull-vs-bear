"""Earnings dates and results from Finnhub's free earnings calendar (one request covers every stock).
Used only for flags: results can flip the mood overnight, so the page warns before and after them."""
import datetime as dt
import json

from .analysts import api_key
from .common import cached_json, get

API = "https://finnhub.io/api/v1/calendar/earnings?from={}&to={}&token={}"
BACK, AHEAD = 4, 14  # days of calendar to look at around today


def fetch(today, log=print):
    """{ticker: dict(date, days, hour, eps_est, eps_act, rev_est, rev_act)} for each stock's report nearest to today:
    days < 0 means it already reported. today: the New York trading day, 'YYYY-MM-DD'."""
    key = api_key()
    if not key:
        log("FINNHUB_API_KEY not set: skipping earnings dates")
        return {}
    t = dt.date.fromisoformat(today)
    a, b = (t - dt.timedelta(days=BACK)).isoformat(), (t + dt.timedelta(days=AHEAD)).isoformat()
    try:
        cal = cached_json(f"earnings/{today}.json", lambda: json.loads(get(API.format(a, b, key))), max_age_hours=6)
    except Exception as e:
        log(f"earnings calendar failed ({str(e).replace(key, '***')[:120]})")
        return {}
    out = {}
    for x in cal.get("earningsCalendar") or []:
        if not x.get("symbol") or not x.get("date"):
            continue
        tk, days = x["symbol"].replace(".", "-"), (dt.date.fromisoformat(x["date"]) - t).days
        e = dict(date=x["date"], days=days, hour=x.get("hour") or "", eps_est=x.get("epsEstimate"),
                 eps_act=x.get("epsActual"), rev_est=x.get("revenueEstimate"), rev_act=x.get("revenueActual"))
        if tk not in out or abs(days) < abs(out[tk]["days"]):
            out[tk] = e
    log(f"earnings: {sum(e['days'] >= 0 for e in out.values())} upcoming, {sum(e['days'] < 0 for e in out.values())} just reported")
    return out
