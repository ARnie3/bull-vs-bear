"""Retail buzz: Reddit mention counts from ApeWisdom's free API (no key needed).
ApeWisdom counts mentions across r/wallstreetbets, r/stocks, r/investing and others,
now vs 24 hours ago. It measures attention, not whether the chatter is positive."""
import html, json
from .common import get, cached_json

API = "https://apewisdom.io/api/v1.0/filter/all-stocks/page/{}"


def fetch():
    def pull():
        out, page, pages = [], 1, 1
        while page <= pages:
            d = json.loads(get(API.format(page), min_gap=1.0))
            pages = int(d.get("pages", 1))
            out += d["results"]
            page += 1
        return out
    rows = cached_json("apewisdom/all-stocks.json", pull, max_age_hours=6)
    res = {}
    for r in rows:
        t = str(r["ticker"]).upper()
        res[t] = dict(name=html.unescape(r.get("name") or t), rank=int(r["rank"]),
                      mentions=int(r.get("mentions") or 0), mentions_24h_ago=int(r.get("mentions_24h_ago") or 0),
                      upvotes=int(r.get("upvotes") or 0),
                      rank_24h_ago=int(r["rank_24h_ago"]) if r.get("rank_24h_ago") not in (None, "") else None)
    return res
