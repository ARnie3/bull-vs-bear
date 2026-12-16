"""Analyst ratings: Wall Street buy/hold/sell counts per ticker from Finnhub's free API.
Needs a free key from finnhub.io (free plan: 60 requests/minute), read from the FINNHUB_API_KEY
environment variable, or from a FINNHUB_API_KEY=... line in the project's .env file (git-ignored)."""
import json, os
from .common import get, cached_json, setting

API = "https://finnhub.io/api/v1/stock/recommendation?symbol={}&token={}"


def api_key():
    return setting("FINNHUB_API_KEY")


def fetch(tickers, log=print):
    """{ticker: dict(period, strong_buy, buy, hold, sell, strong_sell, total, buys_3m_ago)}."""
    key = api_key()
    if not key:
        log("FINNHUB_API_KEY not set: skipping analyst ratings (see sentiment/analysts.py)")
        return {}
    out = {}
    for n, t in enumerate(tickers, 1):
        try:
            rows = cached_json(f"analysts/{t}.json",
                               lambda: json.loads(get(API.format(t.replace("-", "."), key), min_gap=1.1)),
                               max_age_hours=20)
        except Exception as e:
            log(f"  {t}: analysts failed ({str(e).replace(key, '***')})"); continue
        if not isinstance(rows, list) or not rows:
            continue
        rows = sorted(rows, key=lambda r: r.get("period", ""), reverse=True)
        r = rows[0]
        c = {k: int(r.get(k) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
        total = sum(c.values())
        if total == 0:
            continue
        old = rows[3] if len(rows) > 3 else None
        out[t] = dict(period=r.get("period", "")[:7], strong_buy=c["strongBuy"], buy=c["buy"], hold=c["hold"],
                      sell=c["sell"], strong_sell=c["strongSell"], total=total,
                      buys_3m_ago=(int(old.get("strongBuy") or 0) + int(old.get("buy") or 0)) if old else None)
        if n % 50 == 0:
            log(f"  analysts: {n}/{len(tickers)} tickers")
    return out
