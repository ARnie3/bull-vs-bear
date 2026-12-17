"""Latest stock price per ticker, from Finnhub's free /quote endpoint (key in FINNHUB_API_KEY).
Recorded at every run so the chart can draw a thin price line next to the sentiment candles.
Free plan: 60 calls/minute, and no price history, so the price line starts from the day we began
recording. Check Finnhub's terms (and exchange display licensing) before showing prices on a paid product."""
import json
from .common import get, setting

API = "https://finnhub.io/api/v1/quote?symbol={}&token={}"


def fetch(tickers, log=print):
    key = setting("FINNHUB_API_KEY")
    if not key:
        log("FINNHUB_API_KEY not set: skipping prices")
        return {}
    out, fails = {}, 0
    for i, t in enumerate(tickers):
        try:
            q = json.loads(get(API.format(t.replace("-", "."), key), min_gap=1.05))
            if q.get("c"):
                out[t] = round(float(q["c"]), 2)
        except Exception:
            fails += 1
            if fails > 25:
                log("  prices: too many failures, stopping")
                break
        if i % 100 == 99:
            log(f"  prices: {i + 1}/{len(tickers)}")
    log(f"prices: {len(out)} tickers")
    return out
