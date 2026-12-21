"""Nightly build: collect signals, score them, write a static site.

  .venv\\Scripts\\python -m sentiment.build              # top 300 Reddit tickers + S&P 500 + tickers.txt
  .venv\\Scripts\\python -m sentiment.build --top 50     # quicker run

Output: site/index.html (open it directly, or host the folder for free on GitHub/Cloudflare Pages)
and history/<date>.json (a daily snapshot, for checking later whether the bars meant anything).
"""
import argparse, shutil, datetime as dt, json, os, re, sys, time
import pandas as pd
from . import listings, apewisdom, sec_insiders, sec_stakes, news, analysts, finra, bluesky, reddit, market, sp500, investors, prices, series
from . import scorecard, earnings
from .score import score, flags, pick, COMPONENTS, market_mood, MARKET_PARTS

# 2026-12-18: analysts re-centred on their usual optimism; chatter volume no longer counted as social tone.
# Day-over-day changes across that date would be the rule change, not the market, so they're hidden once.
RULES_CHANGED, RULES_TOUCHED = "2026-12-18", ("analysts", "social", "news")
from .common import ROOT, setting

FUNDS_FILE = os.path.join(ROOT, "data", "symbols", "nasdaqtraded.txt")
WATCH_FILE = os.path.join(ROOT, "sentiment", "tickers.txt")
# Reddit words that collide with real tickers; ApeWisdom counts them as mentions
NOT_TICKERS = {"CSV", "FCF", "DD", "CEO", "CFO", "EPS", "ATH", "IPO", "USA", "AI", "EV", "IT", "ONE", "ALL",
               "NOW", "OPEN", "BIG", "GO", "ARE", "FOR", "ON", "OR", "SO", "AT", "BE", "CAN", "NEW", "LOVE",
               "RUN", "PLAY", "REAL", "TRUE", "TV", "PM", "AM", "UK", "EU", "IRS", "SEC", "FED", "GDP", "CPI",
               "YOLO", "MOON", "HOLD", "BUY", "SELL", "PUT", "CALL", "RH", "OP", "IMO", "LOL", "API", "ROI"}



KEEP_CAPS = {"AT&T", "AMD", "IBM", "NV", "SA", "AG", "SE", "PLC", "LLC", "LP", "ETF", "REIT", "USA", "US", "II", "III", "3M", "CVS", "HP", "PG&E", "UPS", "NXP", "ASML", "TJX", "KLA", "EOG", "AES", "CSX", "DTE", "PPG", "PPL", "RTX", "SBA", "ADT", "AMC", "GE", "MSCI", "CME", "ICE", "BNY", "CBRE", "WEC", "NRG", "LKQ", "CF", "FMC", "MGM", "PTC", "NI", "IDEXX", "PNC", "D.R."}

SPELLED = {"JPMORGAN": "JPMorgan", "PAYPAL": "PayPal", "EBAY": "eBay", "GODADDY": "GoDaddy", "MERCADOLIBRE": "MercadoLibre", "FEDEX": "FedEx", "AUTOZONE": "AutoZone", "CROWDSTRIKE": "CrowdStrike", "DOORDASH": "DoorDash", "BLACKROCK": "BlackRock", "WALMART": "Walmart", "EXXON": "Exxon", "MCDONALDS": "McDonald's", "AMAZON.COM": "Amazon.com"}


def nice_name(n):
    """SEC filer names come in capitals ("MICRON TECHNOLOGY INC"); show them like the others ("Micron Technology Inc")."""
    if not n or n != n.upper() or not re.search(r"[A-Z]{3}", n):
        return n
    n = n.replace("AMAZON COM", "AMAZON.COM")
    def word(w):
        core = w.strip(",.()")
        if core in KEEP_CAPS:
            return w
        if core in SPELLED:
            return w.replace(core, SPELLED[core])
        return "-".join(p[:1] + p[1:].lower() for p in w.split("-"))  # T-MOBILE -> T-Mobile
    return " ".join(word(w) for w in n.split())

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
    return day, {r["ticker"]: r["scores"] for r in snap.get("rows", [])}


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
        ticker=r["ticker"], ex=r.get("ex"), name=r["name"], scores={k: v for k, v in r["scores"].items() if k != "attention"},
        change=r["change"], moved=r.get("moved") or None, flags=r["flags"], reddit=r["reddit"], pick=pick(r["scores"], i),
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
                            n_planned=i["n_planned"], planned_value=i["planned_value"], buy_value=i["buy_value"]),
        pros=[_pick(m, "person", "act", "w") for m in r["pros"][:4]],
        congress=r["congress"] and dict(buy=r["congress"]["buy"], sell=r["congress"]["sell"],
                                        members=len(r["congress"]["members"])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=300, help="how many of Reddit's most-mentioned tickers to cover")
    ap.add_argument("--fast", action="store_true",
                    help="daytime run: refresh only the fast sources (news, social, prices), reuse the evening's slow data")
    ap.add_argument("--no-sp500", action="store_true", help="skip the always-covered S&P 500 list (quicker test runs)")
    ap.add_argument("--days", type=int, default=90, help="insider-trade lookback")
    a = ap.parse_args()
    log = lambda m: print(m, file=sys.stderr, flush=True)

    log("reddit buzz (ApeWisdom)...")
    buzz = apewisdom.fetch()
    skip = funds()
    # only tickers that are trading on a US exchange today: the chatter lists keep stale and misread ones
    # (RE is now EG, OG and BBBY were delisted, ...)
    lst = listings.load(log)
    live = lambda t: not lst or t in lst
    ranked = [t for t, _ in sorted(buzz.items(), key=lambda kv: kv[1]["rank"])
              if t not in skip and t not in NOT_TICKERS and live(t)]
    universe = [t for t in dict.fromkeys(ranked[:a.top] + watchlist() + ([] if a.no_sp500 else sp500.load())) if live(t)]
    log(f"universe: {len(universe)} tickers")

    slow_file = os.path.join(ROOT, "cache", "slow.json")
    if a.fast:
        try:
            with open(slow_file, encoding="utf-8") as f:
                slow = json.load(f)
        except FileNotFoundError:
            log("fast run: no saved evening data yet, slow sources left empty")
            slow = {}
        ins, stakes, pros = slow.get("ins", {}), slow.get("stakes", {}), slow.get("pros", [])
    elif "@" in setting("SEC_USER_AGENT"):
        log("insider trades (SEC Form 4)... first run is slow, later runs use the cache")
        ins = sec_insiders.fetch(universe, days=a.days, log=log)
        log("big investor stakes (SEC 13D/13G)...")
        stakes = sec_stakes.fetch(universe, log=log)
        log("famous investors (SEC 13F)...")
        pros = investors.funds(log=log)
    else:
        stakes, pros = {}, []
        log("SEC_USER_AGENT not set: skipping insider trades (see sentiment/common.py)")
        ins = {}

    log("news headlines (Yahoo Finance RSS)...")
    names = {t: nice_name((ins.get(t) or {}).get("company") or (buzz.get(t) or {}).get("name") or t) for t in universe}
    nws = news.fetch(universe, log=log, names=names)

    log("market mood (Cboe, BLS, market headlines)...")
    mkt = market.fetch(log=log)

    log("WallStreetBets opinion (Tradestie)...")
    rdt = reddit.fetch(log=log)

    log("Bluesky posts...")
    sky = bluesky.fetch(universe, log=log)

    if a.fast:
        shorts, ana, cong = slow.get("shorts", {}), slow.get("ana", {}), slow.get("cong", {})
    else:
        log("short volume (FINRA)...")
        shorts = finra.fetch(universe, log=log)

        log("analyst ratings (Finnhub)...")
        ana = analysts.fetch(universe, log=log)

        log("Congress trades (Bargo)...")
        cong = investors.congress(log=log)
        os.makedirs(os.path.dirname(slow_file), exist_ok=True)
        with open(slow_file, "w", encoding="utf-8") as f:
            json.dump(dict(ins=ins, stakes=stakes, pros=pros, shorts=shorts, ana=ana, cong=cong), f)

    log("earnings dates (Finnhub)...")
    earn = earnings.fetch(series.ny_day(time.time()), log=log)

    log("prices (Finnhub)...")
    px = prices.fetch(universe, log=log)
    pro_moves = {}  # ticker -> what famous investors did last quarter
    for f in pros:
        for m in f["moves"]:
            if m["w"] >= 0.005:
                pro_moves.setdefault(m["t"], []).append(dict(person=f["person"], act=m["act"], w=round(m["w"], 4),
                                                             filed=f["filed"], period=f["period"]))

    # the trading day in New York (a late manual run still belongs to that day), and the readings to compare against:
    # each chart's previous close (what today's candle opens at), or the previous evening snapshot for the rest
    today = series.ny_day(time.time())
    prev_day, prev = previous(today, days=1)
    close_days = {}
    rows = []
    for t in universe:
        raw = dict(insiders=ins.get(t), buzz=buzz.get(t), social=dict(reddit=dict(opinion=rdt.get(t), buzz=buzz.get(t)), bluesky=sky.get(t)), news=nws.get(t), analysts=ana.get(t), short=shorts.get(t), stakes=stakes.get(t), bluesky=sky.get(t), earnings=earn.get(t))
        if all(v is None for v in raw.values()):
            continue
        s = score(raw)
        pc = series.prev_close(t, today)
        if pc:
            close_days[pc["_day"]] = close_days.get(pc["_day"], 0) + 1
        ps = {**(prev.get(t) or {}), **{k: v for k, v in pc.items() if k != "_day"}}
        p = ps.get("overall")
        # per-source moves since the same snapshot, only where both readings exist and it moved
        moved = {k: s[k] - ps[k] for k in COMPONENTS if s.get(k) is not None and ps.get(k) is not None and s[k] != ps[k]}
        change = s["overall"] - p if (p is not None and s["overall"] is not None) else None
        if prev_day and prev_day < RULES_CHANGED:  # the baseline was scored by the old rules: no fake moves
            change = None; moved = {k: v for k, v in moved.items() if k not in RULES_TOUCHED}
        name = names[t]
        nw = raw["news"]
        if nw:  # show only headlines that name the company (a ticker's feed also carries general market stories)
            rel = news.about(t, name)
            nw = dict(nw, top_pos=[h for h in nw["top_pos"] if rel(h["title"])][:2], top_neg=[h for h in nw["top_neg"] if rel(h["title"])][:2])
        name = re.sub(r"\s*/[A-Z]{2,3}/?\s*$", "", name).strip()  # SEC tags like "/MO/"
        rows.append(dict(ticker=t, ex=lst.get(t), name=name, scores=s, change=change, moved=moved, flags=flags(raw, s), buzz=raw["buzz"], reddit=rdt.get(t), news=nw, analysts=raw["analysts"], short=raw["short"], stakes=raw["stakes"], bluesky=raw["bluesky"],
                         pros=sorted(pro_moves.get(t, []), key=lambda m: -m["w"]), congress=cong.get(t),
                         insiders=raw["insiders"] and dict(
                             buy_value=raw["insiders"]["buy_value"], sell_value=raw["insiders"]["sell_value"],
                             buyers=raw["insiders"]["buyers"][:5], sellers=raw["insiders"]["sellers"][:5],
                             n_buyers=len(raw["insiders"]["buyers"]), n_sellers=len(raw["insiders"]["sellers"]),
                             n_planned=len(raw["insiders"].get("planned_sellers", [])),
                             planned_value=raw["insiders"].get("planned_value", 0))))
    if close_days:
        prev_day = max(close_days, key=close_days.get)
    spot = [dict(person=f["person"], fund=f["fund"], period=f["period"], filed=f["filed"], value=f["value"],
                 count=f["count"], moves=[_pick(m, "t", "name", "act", "w") for m in f["moves"] if m["w"] >= 0.005][:6])
            for f in pros if any(m["w"] >= 0.005 for m in f["moves"])]
    data = dict(market=dict(mkt, mood=market_mood(mkt), part_names=MARKET_PARTS), date=today, built=int(time.time()),
                pros=spot, pro_day=dt.date.today().toordinal() % len(spot) if spot else 0, prev_date=prev_day, components={k: v[0] for k, v in COMPONENTS.items()}, rows=rows)

    if not a.fast:  # the daily snapshot is the evening reading
        os.makedirs(os.path.join(ROOT, "history"), exist_ok=True)
        with open(os.path.join(ROOT, "history", f"{today}.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
    series.record(rows, px, full=not a.fast, short_vol={t: v.get("vol") for t, v in shorts.items()}, log=log)
    try:  # the public scorecard: how past evenings' bullish/bearish picks did (after today's prices are in)
        data["scorecard"] = scorecard.build(ROOT)
        log(f"scorecard: {data['scorecard']['days']} evenings tracked")
    except Exception as e:
        log(f"scorecard failed: {e}")
    site = os.path.join(ROOT, "site")
    os.makedirs(site, exist_ok=True)
    log(f"chart files: {series.export(site, [r['ticker'] for r in rows])}")
    shutil.copy(os.path.join(ROOT, "sentiment", "vendor", "lightweight-charts.js"), site)  # TradingView, Apache-2.0
    shutil.copytree(os.path.join(ROOT, "sentiment", "assets", "tug"), os.path.join(site, "tug"), dirs_exist_ok=True)  # tug-of-war art
    shutil.copytree(os.path.join(ROOT, "sentiment", "assets", "brand"), site, dirs_exist_ok=True)  # logo, icons, share image
    with open(os.path.join(ROOT, "sentiment", "template.html"), encoding="utf-8") as f:
        page = f.read().replace("/*DATA*/null", json.dumps(dict(data, rows=[slim(r) for r in rows]),
                                                            separators=(",", ":")).replace("</", "<\\/"))
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    log(f"wrote site/index.html with {len(rows)} tickers")


if __name__ == "__main__":
    main()
