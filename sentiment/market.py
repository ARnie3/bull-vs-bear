"""Market mood: the backdrop for every single-stock bar. Free, official, no keys:
S&P 500 and VIX daily history from Cboe, US inflation (CPI) from the Bureau of Labor Statistics,
and market-wide headlines from Yahoo Finance scored like the stock news.
Experienced traders tend to avoid news/hype-driven trades when this backdrop is poor."""
import csv, io, json, statistics
from .common import get, cached_json
from . import news

CBOE = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{}_History.csv"
BLS = "https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0"  # CPI, all items, not seasonally adjusted
MARKET_FEED = "%5EGSPC,SPY,%5EDJI,QQQ"


def _closes(name):
    def pull():
        rows = list(csv.reader(io.StringIO(get(CBOE.format(name), min_gap=0.5).decode())))
        head, body = rows[0], rows[1:]
        i = head.index("CLOSE") if "CLOSE" in head else len(head) - 1
        return [[r[0], float(r[i])] for r in body[-400:] if len(r) > i and r[i]]
    return cached_json(f"market/{name}.json", pull, max_age_hours=6)


def _cpi():
    def pull():
        d = json.loads(get(BLS, min_gap=0.5))
        return [dict(year=int(x["year"]), month=x["period"], value=float(x["value"]))
                for x in d["Results"]["series"][0]["data"]
                if x["period"].startswith("M") and x["period"] != "M13" and x["value"].replace(".", "").isdigit()]  # "-" = not published
    return cached_json("market/cpi.json", pull, max_age_hours=24)


def _iso(d):  # Cboe dates are MM/DD/YYYY
    m, dd, y = d.split("/")
    return f"{y}-{m}-{dd}"


def fetch(log=print):
    out = {}
    try:
        spx = _closes("SPX")
        px = [c for _, c in spx]
        out["spx"] = dict(date=_iso(spx[-1][0]), close=round(px[-1], 2), sma50=round(sum(px[-50:]) / 50, 2),
                          sma200=round(sum(px[-200:]) / 200, 2), month_pct=round(100 * (px[-1] / px[-22] - 1), 1))
    except Exception as e:
        log(f"  S&P 500 failed ({e})")
    try:
        vix = _closes("VIX")
        out["vix"] = dict(date=_iso(vix[-1][0]), close=round(vix[-1][1], 1),
                          year_median=round(statistics.median(c for _, c in vix[-252:]), 1))
    except Exception as e:
        log(f"  VIX failed ({e})")
    try:
        cpi = _cpi()  # newest first
        now = cpi[0]
        ago = next(x for x in cpi if x["year"] == now["year"] - 1 and x["month"] == now["month"])
        out["inflation"] = dict(month=f"{now['year']}-{now['month'][1:]}", yoy=round(100 * (now["value"] / ago["value"] - 1), 1))
    except Exception as e:
        log(f"  inflation failed ({e})")
    try:
        n = news.fetch([MARKET_FEED], days=3, log=log).get(MARKET_FEED)
        if n:
            out["news"] = dict(n, top_pos=n["top_pos"][:2], top_neg=n["top_neg"][:2])
    except Exception as e:
        log(f"  market news failed ({e})")
    log("  market: " + ", ".join(f"{k}" for k in out))
    return out
