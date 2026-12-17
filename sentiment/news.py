"""News tone: recent headlines per ticker from Yahoo Finance's public RSS feed (no key),
scored positive/negative with VADER plus a small finance word list.
(GDELT was the first choice but refused requests from this machine; worth retrying from the hosted job.)"""
import email.utils, datetime as dt, json, re, xml.etree.ElementTree as ET
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
from .common import get, cached_json

FEED = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={}&region=US&lang=en-US"

# Words VADER doesn't know in a market sense. Scale: about -4 (very negative) to +4 (very positive).
FINANCE = {
    "upgrade": 2.0, "upgrades": 2.0, "upgraded": 2.0, "downgrade": -2.0, "downgrades": -2.0, "downgraded": -2.0,
    "beat": 1.5, "beats": 1.5, "tops": 1.2, "topped": 1.2, "miss": -1.5, "misses": -1.5, "missed": -1.5,
    "surge": 2.0, "surges": 2.0, "soar": 2.2, "soars": 2.2, "jumps": 1.6, "rally": 1.6, "rallies": 1.6,
    "rebound": 1.3, "outperform": 1.5, "bullish": 2.0, "record": 1.0, "buyback": 1.2, "raises": 1.0,
    "plunge": -2.4, "plunges": -2.4, "tumble": -2.0, "tumbles": -2.0, "sinks": -1.8, "slump": -1.8,
    "crash": -2.6, "selloff": -2.0, "sell-off": -2.0, "wipeout": -2.6, "bearish": -2.0, "underperform": -1.5,
    "layoffs": -1.6, "lawsuit": -1.5, "probe": -1.3, "recall": -1.4, "bankruptcy": -3.0, "dilution": -1.5,
    "cuts": -1.0, "warns": -1.6, "halted": -1.5, "fraud": -3.0, "short": -0.5,
}
_sia = None


def _analyzer():
    global _sia
    if _sia is None:
        _sia = SentimentIntensityAnalyzer()
        _sia.lexicon.update(FINANCE)
    return _sia


def headlines(ticker):
    def pull():
        root = ET.fromstring(get(FEED.format(ticker), min_gap=0.5))
        out = []
        for it in root.findall(".//item"):
            title = re.sub(r"\s+", " ", it.findtext("title") or "").strip()
            try:
                when = email.utils.parsedate_to_datetime(it.findtext("pubDate")).date().isoformat()
            except Exception:
                when = ""
            if title:
                out.append(dict(title=title, date=when, link=it.findtext("link") or ""))
        return out
    return cached_json(f"news/{ticker}.json", pull, max_age_hours=6)


def summarize(hs):
    """Score a list of headlines {title, date, link} -> dict(n, pos, neg, avg, top_pos, top_neg)."""
    sia = _analyzer()
    for h in hs:
        h["score"] = round(sia.polarity_scores(h["title"])["compound"], 2)
    pos = [h for h in hs if h["score"] >= 0.2]
    neg = [h for h in hs if h["score"] <= -0.2]
    return dict(n=len(hs), pos=len(pos), neg=len(neg),
                avg=round(sum(h["score"] for h in hs) / len(hs), 3),
                top_pos=sorted(pos, key=lambda h: -h["score"])[:2],
                top_neg=sorted(neg, key=lambda h: h["score"])[:2])


def fetch(tickers, days=7, log=print):
    """{ticker: dict(n, pos, neg, avg, top_pos, top_neg)} from headlines in the last `days` days."""
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = {}
    for n, t in enumerate(tickers, 1):
        try:
            hs = [h for h in headlines(t) if not h["date"] or h["date"] >= since]
        except Exception as e:
            log(f"  {t}: news failed ({e})"); continue
        if hs:
            out[t] = summarize(hs)
        if n % 50 == 0:
            log(f"  news: {n}/{len(tickers)} tickers")
    return out
