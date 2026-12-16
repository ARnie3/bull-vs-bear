"""Bluesky chatter: recent public posts mentioning $TICKER, from Bluesky's open API (no account or key).
Each post is scored with the same word-based scorer as the news headlines. Bot-like posts are dropped:
ones listing many tickers at once, "market news"-style feeds, and exact repeats."""
import datetime as dt, json, re, urllib.parse
from .common import get, cached_json
from .news import _analyzer

API = "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?"
CASHTAG = re.compile(r"\$[A-Za-z]{1,5}\b")
BOTTY = re.compile(r"^(market news|stock alert|breaking|news:|unusual options|top gainers|top losers|\W*\$[A-Z]+ \d)", re.I)


def _search(ticker):
    def pull():
        q = urllib.parse.urlencode(dict(q=f"${ticker}", limit=100, sort="latest", lang="en"))
        d = json.loads(get(API + q, min_gap=0.25))
        return [dict(text=p["record"].get("text", ""), at=p.get("indexedAt", "")[:10],
                     likes=int(p.get("likeCount") or 0), author=p.get("author", {}).get("handle", ""))
                for p in d.get("posts", [])]
    return cached_json(f"bluesky/{ticker}.json", pull, max_age_hours=6)


def fetch(tickers, days=3, log=print):
    """{ticker: dict(n, pos, neg, authors, top_pos, top_neg)} from human-looking posts in the last `days` days."""
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    sia, out = _analyzer(), {}
    for n, t in enumerate(tickers, 1):
        try:
            posts = _search(t)
        except Exception as e:
            log(f"  {t}: bluesky failed ({e})"); continue
        tag = re.compile(r"\$" + re.escape(t) + r"\b", re.I)  # search ignores "$": "$KO" also finds "ko-fi"
        seen, keep, per_author = set(), [], {}
        for p in posts:
            text = re.sub(r"\s+", " ", p["text"]).strip()
            if (p["at"] < since or not tag.search(text) or len(CASHTAG.findall(text)) > 3 or BOTTY.search(text)
                    or text[:80].lower() in seen or per_author.get(p["author"], 0) >= 2):
                continue
            seen.add(text[:80].lower()); per_author[p["author"]] = per_author.get(p["author"], 0) + 1
            p = dict(p, text=text[:220], score=round(sia.polarity_scores(text)["compound"], 2))
            keep.append(p)
        if not keep:
            continue
        pos = [p for p in keep if p["score"] >= 0.25]
        neg = [p for p in keep if p["score"] <= -0.25]
        strip = lambda ps: [dict(text=p["text"], score=p["score"]) for p in ps]
        out[t] = dict(n=len(keep), pos=len(pos), neg=len(neg), authors=len(per_author),
                      top_pos=strip(sorted(pos, key=lambda p: (-p["likes"], -p["score"]))[:1]),
                      top_neg=strip(sorted(neg, key=lambda p: (-p["likes"], p["score"]))[:1]))
        if n % 50 == 0:
            log(f"  bluesky: {n}/{len(tickers)} tickers")
    return out
