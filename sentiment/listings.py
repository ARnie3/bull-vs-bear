"""Which tickers are really trading today, and on which exchange.

Source: Nasdaq's public symbol directory (every security traded on a US exchange, refreshed daily):
https://www.nasdaqtrader.com/dynamic/symdir/nasdaqtraded.txt

Used to (1) drop stale or misread tickers from the Reddit chatter lists (RE is now EG, OG and BBBY are
delisted, ...) and (2) give TradingView an exchange-qualified symbol so it quotes the right company.
"""
import json
import os

from .common import CACHE, cached_json, get

URL = "https://www.nasdaqtrader.com/dynamic/symdir/nasdaqtraded.txt"
# listing exchange code -> TradingView exchange prefix
TV = {"Q": "NASDAQ", "N": "NYSE", "A": "AMEX", "P": "AMEX", "Z": "CBOE"}


def _parse(text):
    out = {}
    for line in text.splitlines()[1:]:
        f = line.split("|")
        if len(f) < 9 or f[0] != "Y" or f[7] == "Y":  # not traded / test issue / footer line
            continue
        ex = TV.get(f[3])
        if ex:
            out[f[1].replace(".", "-").upper()] = ex  # BRK.B -> BRK-B, the form used everywhere else here
    return out


def load(log=print):
    """{ticker: TradingView exchange} for every active US-listed security; {} if it can't be fetched
    (callers then skip the check rather than drop everything)."""
    try:
        return cached_json("listings.json", lambda: _parse(get(URL).decode("utf-8", "replace")), max_age_hours=20)
    except Exception as e:  # keep yesterday's copy if today's download fails
        path = os.path.join(CACHE, "listings.json")
        if os.path.exists(path):
            log(f"listings: download failed ({e}); using the saved copy")
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        log(f"listings: download failed ({e}); ticker check skipped")
        return {}
