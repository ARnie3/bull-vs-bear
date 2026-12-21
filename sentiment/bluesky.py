"""Bluesky chatter: recent public posts mentioning $TICKER, from Bluesky's open API (no account or key).
Each post is scored with the same word-based scorer as the news headlines. Bot-like posts are dropped:
ones listing many tickers at once, "market news"-style feeds, and exact repeats."""
import datetime as dt, json, re, urllib.parse
from .common import get, cached_json
from .news import _analyzer, tone

API = "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?"
CASHTAG = re.compile(r"\$[A-Za-z]{1,5}\b")
BOTTY = re.compile(r"^(market news|stock alert|breaking|news:|unusual options|top gainers|top losers|\W*\$[A-Z]+ \d)", re.I)
# automated AI "sentiment summary" accounts ("🔴 $GME: Investors are largely bearish ... [73% confidence]"):
# not a person's view, and their "bearish, though some see positive signs" wording fools the word scorer
SUMMARY = re.compile(r"\[\d+% confidence\]|stocks summary|^\W*\$[A-Z]{1,5}: investors are", re.I)


def _search(ticker):
    def pull():
        q = urllib.parse.urlencode(dict(q=f"${ticker}", limit=100, sort="latest", lang="en"))
        d = json.loads(get(API + q, min_gap=0.25))
        return [dict(text=p["record"].get("text", ""), at=p.get("indexedAt", "")[:10],
                     likes=int(p.get("likeCount") or 0), author=p.get("author", {}).get("handle", ""))
                for p in d.get("posts", [])]
    return cached_json(f"bluesky/{ticker}.json", pull, max_age_hours=6)


def search_window(ticker, since, until):
    """Latest 100 posts mentioning $TICKER between two ISO dates (past windows never change: cached forever)."""
    def pull():
        q = urllib.parse.urlencode(dict(q=f"${ticker}", limit=100, sort="latest", lang="en",
                                        since=f"{since}T00:00:00Z", until=f"{until}T00:00:00Z"))
        d = json.loads(get(API + q, min_gap=0.25))
        return [dict(text=p["record"].get("text", ""), at=p.get("indexedAt", "")[:10],
                     likes=int(p.get("likeCount") or 0), author=p.get("author", {}).get("handle", ""))
                for p in d.get("posts", [])]
    return cached_json(f"bluesky_hist/{ticker}_{until}.json", pull)


def summarize(t, posts, since):
    """Human-looking posts from `since` on -> dict(n, pos, neg, authors, top_pos, top_neg), or None."""
    sia = _analyzer()
    tag = re.compile(r"\$" + re.escape(t) + r"\b", re.I)  # search ignores "$": "$KO" also finds "ko-fi"
    seen, keep, per_author = set(), [], {}
    for p in posts:
        text = re.sub(r"\s+", " ", p["text"]).strip()
        text = re.sub(r"[\s\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]*\blink\s*$", "", text, flags=re.I)  # leftover link-card marker (one flat class: no runaway backtracking)
        if (p["at"] < since or not tag.search(text) or len(CASHTAG.findall(text)) > 3 or BOTTY.search(text)
                or SUMMARY.search(text) or text[:80].lower() in seen or per_author.get(p["author"], 0) >= 2):
            continue
        seen.add(text[:80].lower()); per_author[p["author"]] = per_author.get(p["author"], 0) + 1
        keep.append(dict(p, text=text[:220], score=round(tone(text), 2)))
    if not keep:
        return None
    pos = [p for p in keep if p["score"] >= 0.25]
    neg = [p for p in keep if p["score"] <= -0.25]
    strip = lambda ps: [dict(text=p["text"], score=p["score"]) for p in ps]
    return dict(n=len(keep), pos=len(pos), neg=len(neg), authors=len(per_author),
                top_pos=strip(sorted(pos, key=lambda p: (-p["likes"], -p["score"]))[:1]),
                top_neg=strip(sorted(neg, key=lambda p: (-p["likes"], p["score"]))[:1]))


def fetch(tickers, days=3, log=print):
    """{ticker: dict(n, pos, neg, authors, top_pos, top_neg)} from human-looking posts in the last `days` days."""
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = {}
    for n, t in enumerate(tickers, 1):
        try:
            posts = _search(t)
        except Exception as e:
            log(f"  {t}: bluesky failed ({e})"); continue
        x = summarize(t, posts, since)
        if x:
            out[t] = x
        if n % 50 == 0:
            log(f"  bluesky: {n}/{len(tickers)} tickers")
    return out
