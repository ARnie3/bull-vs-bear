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
    # "raises fresh concerns": "fresh" is filler in finance headlines; concerns and share offerings read negative
    "concerns": -1.6, "concern": -1.4, "concerned": -1.4, "fresh": 0.0,
}
_sia = None
# phrases a word counter gets backwards: "raises concerns" isn't "raises" (good), a share offering dilutes holders
PHRASES = [(re.compile(r"\braises? (fresh |new |more |serious )?(concerns?|questions|doubts|alarm|fears)", re.I), "sparks concerns"),
           (re.compile(r"\b(share|stock|equity|atm) (sale|offering)s?\b", re.I), "dilution")]


def tone(text):
    """Word-based tone of a headline or post, -1..1, after fixing the phrases above."""
    for rx, sub in PHRASES:
        text = rx.sub(sub, text)
    return _analyzer().polarity_scores(text)["compound"]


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
        h["score"] = round(tone(h["title"]), 2)
    pos = [h for h in hs if h["score"] >= 0.2]
    neg = [h for h in hs if h["score"] <= -0.2]
    return dict(n=len(hs), pos=len(pos), neg=len(neg),
                avg=round(sum(h["score"] for h in hs) / len(hs), 3),
                top_pos=sorted(pos, key=lambda h: -h["score"])[:12],  # the build keeps the ones that name the company
                top_neg=sorted(neg, key=lambda h: h["score"])[:12])


NAME_SKIP = {"inc", "corp", "corporation", "co", "company", "ltd", "plc", "holdings", "hldgs", "group", "the", "class", "sa", "nv", "ag", "se"}
GENERIC = {"advanced", "space", "clear", "general", "american", "united", "first", "international", "applied", "strategy",
           "global", "national", "digital", "energy", "new", "home", "bank", "health", "public", "southern", "western", "eastern"}
ALIASES = {"GOOGL": ["Google"], "GOOG": ["Google"], "META": ["Facebook", "Meta"], "BRK.B": ["Berkshire"], "BRK-B": ["Berkshire"]}


def about(ticker, name):
    """Test for headlines that are about this company: its ticker in capitals, or its name ("Nvidia", "Micron")."""
    words = [w.strip(".,") for w in re.findall(r"[A-Za-z][A-Za-z'&.-]*", name or "") if w.lower().strip(".,") not in NAME_SKIP]
    words = [w[:-4] if w.lower().endswith(".com") else w for w in words]
    names = list(ALIASES.get(ticker, []))
    if words:
        names.append(" ".join(words[:2]) if (words[0].lower() in GENERIC or len(words[0]) < 4) and len(words) > 1 else words[0])
    rx_t = re.compile(r"(?<![A-Za-z])\$?" + re.escape(ticker) + r"(?![A-Za-z])")  # case-sensitive: "UP" the stock, not "up"
    rx_n = [re.compile(r"\b" + re.escape(n) + r"\b", re.I) for n in names if len(n) >= 3]
    return lambda title: bool(rx_t.search(title) or any(r.search(title) for r in rx_n))


def fetch(tickers, days=7, log=print, names=None):
    """{ticker: dict(n, pos, neg, avg, top_pos, top_neg)} from headlines in the last `days` days.
    With names ({ticker: company name}), only headlines that name the company count: a ticker's feed
    also carries general market stories ("3 reasons to claim Social Security at 62" under NVDA)."""
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    today = dt.date.today().isoformat()
    out = {}
    for n, t in enumerate(tickers, 1):
        try:
            hs = [h for h in headlines(t) if not h["date"] or h["date"] >= since]
            if names is not None:
                rel = about(t, names.get(t) or t)
                hs = [h for h in hs if rel(h["title"])]
        except Exception as e:
            log(f"  {t}: news failed ({e})"); continue
        if hs:
            out[t] = dict(summarize(hs), n_day=sum(h["date"] == today for h in hs))  # n_day: the chart's daily volume
        if n % 50 == 0:
            log(f"  news: {n}/{len(tickers)} tickers")
    return out
