"""Turn raw signals into simple bullish % bars. Deliberately rough rules of thumb, not a model.
Each component gives 0-100 (% bullish), or None when there is nothing to go on.
The overall bar is the average of the components that have something to say."""
import math


def insider_pct(s):
    """Insiders buy for one reason (they think it's going up) but sell for many (taxes, houses,
    planned sales). So each buyer counts 2, each seller counts 0.5. Shrunk toward 50% when few trades."""
    if not s or (not s["buyers"] and not s["sellers"]):
        return None
    bull, bear = 2.0 * len(s["buyers"]), 0.5 * len(s["sellers"])
    return round(100 * (bull + 1) / (bull + bear + 2))


def buzz_pct(b):
    """Reddit attention vs yesterday. Rising chatter reads bullish, fading reads bearish.
    Doubling mentions gives about 74%; halving about 26%."""
    if not b:
        return None
    ratio = (b["mentions"] + 5) / (b["mentions_24h_ago"] + 5)
    return round(50 + 40 * math.tanh(math.log(ratio)))


def news_pct(n):
    """Share of clearly positive vs clearly negative headlines this week, shrunk toward 50% when few."""
    if not n or (n["pos"] + n["neg"]) == 0:
        return None if not n else 50
    return round(100 * (n["pos"] + 1) / (n["pos"] + n["neg"] + 2))


def analyst_pct(a):
    """Wall Street's average stance: strong buy counts 100, buy 80, hold 50, sell 20, strong sell 0.
    (Analysts lean positive in general, so 70% is roughly 'normal'.)"""
    if not a:
        return None
    pts = 100 * a["strong_buy"] + 80 * a["buy"] + 50 * a["hold"] + 20 * a["sell"]
    return round(pts / a["total"])


def short_pct(f):
    """Shorting vs this stock's own normal: share of volume sold short over the last 5 trading days
    vs the 20 before. Each extra percentage point of shorting moves the bar 1 point bearish, within 25-75%
    (short volume is noisy, so this bar never shouts)."""
    if not f:
        return None
    return round(max(25, min(75, 50 - f["change_pp"])))


def stakes_pct(k):
    """Investors crossing 5% (SEC 13D/13G, 6 months): a new activist (13D) counts +3, a new passive
    5% holder +2, a holder adding +1, trimming -1, dropping below 5% -1 (often just a passive fund
    rebalancing). Each point moves 8%."""
    if not k:
        return None
    net = 3 * k["new_13d"] + 2 * k["new_13g"] + k["up"] - k["down"] - k["exits"]
    if not any(k[x] for x in ("new_13d", "new_13g", "up", "down", "exits")):
        return None
    return round(max(15, min(85, 50 + 8 * net)))


def bluesky_pct(b):
    """Share of positive vs negative $TICKER posts on Bluesky (3 days). Needs 5+ posts; shrunk hard
    toward 50% because word-scoring social posts is rough (sarcasm, slang)."""
    if not b or b["n"] < 5:
        return None
    return round(100 * (b["pos"] + 2) / (b["pos"] + b["neg"] + 4))


def reddit_pct(r):
    """Reddit opinion: average tone of r/wallstreetbets comments over 3 days (Tradestie), from about -0.3
    (gloomy) to +0.3 (upbeat). A tone of +0.1 gives about 69%, -0.1 about 31%. Needs 10+ comments.
    Tickers WallStreetBets isn't talking about fall back to rising/fading chatter (buzz_pct)."""
    if not r:
        return None
    o = r.get("opinion")
    if o and o["comments"] >= 10:
        return round(max(15, min(85, 50 + 50 * math.tanh(4 * o["score"]))))
    return buzz_pct(r.get("buzz"))


COMPONENTS = {
    "news": ("News", news_pct),
    "analysts": ("Analysts", analyst_pct),
    "insiders": ("Insiders", insider_pct),
    "stakes": ("Big investors", stakes_pct),
    "reddit": ("Reddit", reddit_pct),
    "bluesky": ("Bluesky", bluesky_pct),
    "short": ("Short sellers", short_pct),
}


def score(raw):
    """raw: {component_key: data_or_None} -> {component_key: pct_or_None, 'overall': pct_or_None}"""
    out = {k: fn(raw.get(k)) for k, (_, fn) in COMPONENTS.items()}
    vals = [v for v in out.values() if v is not None]
    out["overall"] = round(sum(vals) / len(vals)) if vals else None
    out["attention"] = buzz_pct(raw.get("buzz"))  # rising/fading Reddit chatter, used by the flags only
    return out


# ---------------------------------------------------------------- flags
# Plain-English call-outs for when the bars agree or pull against each other.
# kind: "bull", "bear" or "mixed" (only colours the chip). Rules of thumb, not predictions.
def flags(raw, s):
    out = []
    ins, buzz, ana = raw.get("insiders") or {}, raw.get("buzz"), raw.get("analysts")
    n_buy = len(ins.get("buyers", []))
    # for agreement checks, insider selling alone doesn't count (most of it is routine/planned)
    # short volume and Bluesky are left out too: both are noisy (short has its own flag)
    loud = bool(buzz) and buzz["mentions"] >= 20  # buzz flags need real chatter, not 9 mentions up from 1
    comps = [s[k] for k in COMPONENTS if s.get(k) is not None and k not in ("short", "bluesky")
             and not (k == "insiders" and not n_buy)]

    if n_buy and (s.get("attention") is None or s["attention"] < 50):
        out.append(dict(kind="bull", label="Quiet accumulation",
                        why="Insiders are buying while Reddit is quiet or cooling."))
    if loud and s["attention"] >= 70 and (
            (ins and not n_buy and len(ins.get("sellers", [])) >= 2) or
            (ana and ana.get("buys_3m_ago") is not None and ana["strong_buy"] + ana["buy"] < ana["buys_3m_ago"])):
        out.append(dict(kind="bear", label="Hype warning",
                        why="Reddit buzz is surging while insiders sell or analysts pull back."))
    if n_buy and s.get("news") is not None and s["news"] <= 40:
        out.append(dict(kind="bull", label="Bad news, insiders buying",
                        why="Headlines are negative, but insiders are buying with their own money."))
    st = raw.get("stakes")
    if st and st["new_13d"]:
        who = next((f["investor"] for f in st["filings"] if f["kind"] == "13D" and not f["amendment"]), "An investor")
        out.append(dict(kind="bull", label="Activist stake", why=f"{who} took a 5%+ stake and may push for changes."))
    elif st and not (st["new_13g"] or st["up"]) and (
            st["exits"] >= 2 or any(f["kind"] == "13D" and f["pct"] < 5 for f in st["filings"])):
        out.append(dict(kind="bear", label="Big holders exiting",
                        why="An activist, or two or more 5%+ holders, cut below 5% recently."))
    sh = raw.get("short")
    if sh and sh["recent_pct"] >= 55 and sh["change_pp"] >= 3 and loud and s["attention"] >= 65:
        out.append(dict(kind="mixed", label="Squeeze watch",
                        why=f"Shorting is up to {sh['recent_pct']:.0f}% of volume while Reddit buzz is rising."))
    if ana and ana.get("buys_3m_ago") is not None:
        d = ana["strong_buy"] + ana["buy"] - ana["buys_3m_ago"]
        if d >= 3:
            out.append(dict(kind="bull", label="Analysts upgrading", why=f"{d} more buy ratings than 3 months ago."))
        elif d <= -3:
            out.append(dict(kind="bear", label="Analysts cutting", why=f"{-d} fewer buy ratings than 3 months ago."))
    if len(comps) >= 3:
        if min(comps) >= 65:
            out.append(dict(kind="bull", label="All signals bullish", why="Every bar with data points the same way."))
        elif max(comps) <= 35:
            out.append(dict(kind="bear", label="All signals bearish", why="Every bar with data points the same way."))
        elif max(comps) >= 70 and min(comps) <= 30:
            out.append(dict(kind="mixed", label="Mixed signals", why="Some bars are strongly bullish and others strongly bearish."))
    return out


# ---------------------------------------------------------------- market mood
# The backdrop. Rough rules: a falling market, high fear, sticky inflation or gloomy market news
# all make single-stock news/hype trades riskier.
def market_mood(m):
    parts = {}
    s = m.get("spx")
    if s:  # +10% above the 200-day average ~80, 10% below ~20; under the 50-day costs another 10
        p = 50 + 300 * (s["close"] / s["sma200"] - 1) + (5 if s["close"] >= s["sma50"] else -10)
        parts["trend"] = round(max(15, min(85, p)))
    v = m.get("vix")
    if v:  # VIX 19 (about its long-run norm) = 50; each point higher costs 2.5
        parts["fear"] = round(max(15, min(85, 50 - 2.5 * (v["close"] - 19))))
    i = m.get("inflation")
    if i:  # 2.5% = 50; each point above costs 15
        parts["inflation"] = round(max(15, min(85, 50 - 15 * (i["yoy"] - 2.5))))
    if m.get("news"):
        parts["news"] = news_pct(m["news"])
    vals = [x for x in parts.values() if x is not None]
    overall = round(sum(vals) / len(vals)) if vals else None
    if overall is None:
        label, note = "Not enough data", ""
    elif overall >= 60:
        label, note = "Healthy", "Calm, rising market. This is the backdrop where stock-specific signals tend to matter most."
    elif overall >= 45:
        label, note = "Mixed", "No clear tailwind. Treat single-stock news and hype with some care."
    elif overall >= 35:
        label, note = "Cautious", "Shaky conditions. Many experienced traders avoid news- and hype-driven trades until the market steadies."
    else:
        label, note = "Stressed", "Fear is high. Many experienced traders sit out news- and hype-driven trades in conditions like this."
    return dict(parts=parts, overall=overall, label=label, note=note)


MARKET_PARTS = {"trend": "S&P 500 trend", "fear": "Fear (VIX)", "inflation": "Inflation", "news": "Market news"}
