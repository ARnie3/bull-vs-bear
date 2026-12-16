"""Nightly build: collect signals, score them, write a static site.

  .venv\\Scripts\\python -m sentiment.build              # top 300 Reddit tickers + tickers.txt
  .venv\\Scripts\\python -m sentiment.build --top 50     # quicker run

Output: site/index.html (open it directly, or host the folder for free on GitHub/Cloudflare Pages)
and history/<date>.json (a daily snapshot, for checking later whether the bars meant anything).
"""
import argparse, datetime as dt, json, os, re, sys
import pandas as pd
from . import apewisdom, sec_insiders, sec_stakes, news, analysts, finra, bluesky, reddit, market
from .score import score, flags, COMPONENTS, market_mood, MARKET_PARTS
from .common import ROOT, setting

FUNDS_FILE = os.path.join(ROOT, "data", "symbols", "nasdaqtraded.txt")
WATCH_FILE = os.path.join(ROOT, "sentiment", "tickers.txt")
# Reddit words that collide with real tickers; ApeWisdom counts them as mentions
NOT_TICKERS = {"CSV", "FCF", "DD", "CEO", "CFO", "EPS", "ATH", "IPO", "USA", "AI", "EV", "IT", "ONE", "ALL",
               "NOW", "OPEN", "BIG", "GO", "ARE", "FOR", "ON", "OR", "SO", "AT", "BE", "CAN", "NEW", "LOVE",
               "RUN", "PLAY", "REAL", "TRUE", "TV", "PM", "AM", "UK", "EU", "IRS", "SEC", "FED", "GDP", "CPI",
               "YOLO", "MOON", "HOLD", "BUY", "SELL", "PUT", "CALL", "RH", "OP", "IMO", "LOL", "API", "ROI"}


def funds():
    """ETFs/ETNs from Nasdaq's symbol directory: no insiders, and not what users are asking about."""
    if not os.path.exists(FUNDS_FILE):
        return set()
    d = pd.read_csv(FUNDS_FILE, sep="|", dtype=str, keep_default_na=False).iloc[:-1]
    return set(d.loc[d["ETF"] == "Y", "Symbol"].str.replace(".", "-", regex=False).str.upper())


def watchlist():
    if not os.path.exists(WATCH_FILE):
        return []
    with open(WATCH_FILE, encoding="utf-8") as f:
        return [l.split("#")[0].strip().upper() for l in f if l.split("#")[0].strip()]


def previous(today, days=7):
    """Overall readings from the snapshot closest to `days` ago (or the oldest earlier one if newer)."""
    hist = os.path.join(ROOT, "history")
    dates = sorted(f[:-5] for f in os.listdir(hist) if f.endswith(".json") and f[:-5] < today) \
        if os.path.isdir(hist) else []
    if not dates:
        return None, {}
    target = (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()
    older = [d for d in dates if d <= target]
    day = older[-1] if older else dates[0]
    with open(os.path.join(hist, day + ".json"), encoding="utf-8") as f:
        snap = json.load(f)
    return day, {r["ticker"]: r["scores"].get("overall") for r in snap.get("rows", [])}


def _link(x):
    x = _pick(x, "title", "link", "score")
    if x and x.get("link"):
        x["link"] = re.sub(r"[?&]\.?tsrc=rss$", "", x["link"])
    return x


def _pick(d, *keys):
    return {k: d[k] for k in keys if k in d} if d else None


def slim(r):
    """What the page actually shows; the full record stays in history/<date>.json."""
    n, bs, st, i = r["news"], r["bluesky"], r["stakes"], r["insiders"]
    return dict(
        ticker=r["ticker"], name=r["name"], scores={k: v for k, v in r["scores"].items() if k != "attention"},
        change=r["change"], flags=r["flags"], reddit=r["reddit"],
        buzz=_pick(r["buzz"], "mentions", "mentions_24h_ago", "rank"),
        news=n and dict(n=n["n"], pos=n["pos"], neg=n["neg"],
                        top_pos=[_link(x) for x in n.get("top_pos", [])[:1]],
                        top_neg=[_link(x) for x in n.get("top_neg", [])[:1]]),
        bluesky=bs and dict(n=bs["n"], authors=bs["authors"], pos=bs["pos"], neg=bs["neg"],
                            top_pos=[dict(x, text=x["text"][:140]) for x in bs["top_pos"][:1]],
                            top_neg=[dict(x, text=x["text"][:140]) for x in bs["top_neg"][:1]]),
        analysts=_pick(r["analysts"], "strong_buy", "buy", "hold", "sell", "strong_sell", "buys_3m_ago"),
        short=_pick(r["short"], "recent_pct", "base_pct", "change_pp"),
        stakes=st and st["filings"] and dict(filings=[_pick(f, "investor", "kind", "amendment", "pct", "change", "date")
                                                      for f in st["filings"][:4]]),
        insiders=i and dict(buyers=[_pick(b, "owner", "title", "value") for b in i["buyers"][:3]],
                            n_buyers=i["n_buyers"], n_sellers=i["n_sellers"], sell_value=i["sell_value"],
                            n_planned=i["n_planned"], planned_value=i["planned_value"], buy_value=i["buy_value"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=300, help="how many of Reddit's most-mentioned tickers to cover")
    ap.add_argument("--days", type=int, default=90, help="insider-trade lookback")
    a = ap.parse_args()
    log = lambda m: print(m, file=sys.stderr, flush=True)

    log("reddit buzz (ApeWisdom)...")
    buzz = apewisdom.fetch()
    skip = funds()
    ranked = [t for t, _ in sorted(buzz.items(), key=lambda kv: kv[1]["rank"]) if t not in skip and t not in NOT_TICKERS]
    universe = list(dict.fromkeys(ranked[:a.top] + watchlist()))
    log(f"universe: {len(universe)} tickers")

    if "@" in setting("SEC_USER_AGENT"):
        log("insider trades (SEC Form 4)... first run is slow, later runs use the cache")
        ins = sec_insiders.fetch(universe, days=a.days, log=log)
        log("big investor stakes (SEC 13D/13G)...")
        stakes = sec_stakes.fetch(universe, log=log)
    else:
        stakes = {}
        log("SEC_USER_AGENT not set: skipping insider trades (see sentiment/common.py)")
        ins = {}

    log("news headlines (Yahoo Finance RSS)...")
    nws = news.fetch(universe, log=log)

    log("market mood (Cboe, BLS, market headlines)...")
    mkt = market.fetch(log=log)

    log("WallStreetBets opinion (Tradestie)...")
    rdt = reddit.fetch(log=log)

    log("Bluesky posts...")
    sky = bluesky.fetch(universe, log=log)

    log("short volume (FINRA)...")
    shorts = finra.fetch(universe, log=log)

    log("analyst ratings (Finnhub)...")
    ana = analysts.fetch(universe, log=log)

    today = dt.date.today().isoformat()
    prev_day, prev = previous(today)
    rows = []
    for t in universe:
        raw = dict(insiders=ins.get(t), buzz=buzz.get(t), social=dict(reddit=dict(opinion=rdt.get(t), buzz=buzz.get(t)), bluesky=sky.get(t)), news=nws.get(t), analysts=ana.get(t), short=shorts.get(t), stakes=stakes.get(t), bluesky=sky.get(t))
        if all(v is None for v in raw.values()):
            continue
        s = score(raw)
        p = prev.get(t)
        change = s["overall"] - p if (p is not None and s["overall"] is not None) else None
        name = (raw["insiders"] or {}).get("company") or (raw["buzz"] or {}).get("name") or t
        name = re.sub(r"\s*/[A-Z]{2,3}/?\s*$", "", name).strip()  # SEC tags like "/MO/"
        rows.append(dict(ticker=t, name=name, scores=s, change=change, flags=flags(raw, s), buzz=raw["buzz"], reddit=rdt.get(t), news=raw["news"], analysts=raw["analysts"], short=raw["short"], stakes=raw["stakes"], bluesky=raw["bluesky"],
                         insiders=raw["insiders"] and dict(
                             buy_value=raw["insiders"]["buy_value"], sell_value=raw["insiders"]["sell_value"],
                             buyers=raw["insiders"]["buyers"][:5], sellers=raw["insiders"]["sellers"][:5],
                             n_buyers=len(raw["insiders"]["buyers"]), n_sellers=len(raw["insiders"]["sellers"]),
                             n_planned=len(raw["insiders"].get("planned_sellers", [])),
                             planned_value=raw["insiders"].get("planned_value", 0))))
    data = dict(market=dict(mkt, mood=market_mood(mkt), part_names=MARKET_PARTS), date=today, prev_date=prev_day, components={k: v[0] for k, v in COMPONENTS.items()}, rows=rows)

    os.makedirs(os.path.join(ROOT, "history"), exist_ok=True)
    with open(os.path.join(ROOT, "history", f"{today}.json"), "w", encoding="utf-8") as f:
        json.dump(data, f)
    site = os.path.join(ROOT, "site")
    os.makedirs(site, exist_ok=True)
    with open(os.path.join(ROOT, "sentiment", "template.html"), encoding="utf-8") as f:
        page = f.read().replace("/*DATA*/null", json.dumps(dict(data, rows=[slim(r) for r in rows]),
                                                            separators=(",", ":")).replace("</", "<\\/"))
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    log(f"wrote site/index.html with {len(rows)} tickers")


if __name__ == "__main__":
    main()
