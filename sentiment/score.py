"""Turn raw signals into simple bullish % bars. Deliberately rough rules of thumb, not a model.
Each component gives 0-100 (% bullish), or None when there is nothing to go on.
The overall bar is the average of the components that have something to say."""
import datetime as dt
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


ANALYST_NORMAL = 75  # Wall Street rarely says sell: the typical stock scores about 75 points (median 74, Dec 2026)


def analyst_points(a):
    """Wall Street's average stance in points: strong buy 100, buy 80, hold 50, sell 20, strong sell 0."""
    if not a:
        return None
    return round((100 * a["strong_buy"] + 80 * a["buy"] + 50 * a["hold"] + 20 * a["sell"]) / a["total"])


def analyst_recentre(pts):
    """Measure analysts against their own normal, so a typical stock reads 50% instead of a free bullish 75%.
    Above normal, each point counts double (75 -> 50%, 87 -> 74%, 100 -> 100%); below, it scales down to 0."""
    if pts is None:
        return None
    v = 50 + (pts - ANALYST_NORMAL) * 50 / (100 - ANALYST_NORMAL) if pts >= ANALYST_NORMAL else pts * 50 / ANALYST_NORMAL
    return round(max(0, min(100, v)))


def analyst_pct(a):
    """Analysts vs their usual optimism (see analyst_recentre)."""
    return analyst_recentre(analyst_points(a))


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
    No fallback to rising/fading chatter: more talk isn't more bullish (it spikes in a panic too).
    Chatter is still shown, and used by the flags, as attention."""
    if not r:
        return None
    o = r.get("opinion")
    if o and o["comments"] >= 10:
        return round(max(15, min(85, 50 + 50 * math.tanh(4 * o["score"]))))
    return None


def social_pct(x):
    """Social media tone: WallStreetBets comments and Bluesky posts, averaged (chatter volume isn't tone)."""
    if not x:
        return None
    vals = [v for v in (reddit_pct(x.get("reddit")), bluesky_pct(x.get("bluesky"))) if v is not None]
    return round(sum(vals) / len(vals)) if vals else None


COMPONENTS = {
    "news": ("News", news_pct),
    "analysts": ("Analysts", analyst_pct),
    "insiders": ("Insiders", insider_pct),
    "stakes": ("Big investors", stakes_pct),
    "social": ("Social media", social_pct),
    "short": ("Short-sale volume", short_pct),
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
    # short volume is left out too: it's noisy and has its own flag (squeeze watch)
    loud = bool(buzz) and buzz["mentions"] >= 20  # buzz flags need real chatter, not 9 mentions up from 1
    comps = [(k, s[k]) for k in COMPONENTS if s.get(k) is not None and k != "short"
             and not (k == "insiders" and not n_buy)]
    listed = lambda: ", ".join(f"{COMPONENTS[k][0].lower()} {v}%" for k, v in comps)

    if n_buy and (s.get("attention") is None or s["attention"] < 50):
        out.append(dict(kind="bull", label="Insiders buying quietly",
                        why="Insiders are buying while Reddit is quiet or cooling."))
    n_sell = len((ins or {}).get("sellers", []))
    buys_now = ana and ana.get("buys_3m_ago") is not None and ana["strong_buy"] + ana["buy"]
    selling = bool(ins) and not n_buy and n_sell >= 2
    cutting = bool(buys_now is not False and buys_now is not None and buys_now < ana["buys_3m_ago"])
    if loud and s["attention"] >= 70 and (selling or cutting):
        m, m0 = buzz["mentions"], buzz["mentions_24h_ago"]
        why = [f"Reddit buzz is high ({m} mentions in the last day" + (f", {'up' if m > m0 else 'down'} from {m0})" if m0 and m0 != m else ")")]
        if selling:
            why.append(f"{n_sell} insiders sold shares on the open market")
        if cutting:
            why.append(f"analysts' buy ratings fell from {ana['buys_3m_ago']} to {buys_now} in 3 months")
        out.append(dict(kind="bear", label="Hype warning", why=" while ".join(why[:1] + [" and ".join(why[1:])]) + "."))
    if n_buy and s.get("news") is not None and s["news"] <= 40:
        out.append(dict(kind="bull", label="Bad news, insiders buying",
                        why="Headlines are negative, but insiders are buying with their own money."))
    st = raw.get("stakes")
    if st and st["new_13d"]:
        who = next((f["investor"] for f in st["filings"] if f["kind"] == "13D" and not f["amendment"]), "An investor")
        out.append(dict(kind="bull", label="Big investor moving in", why=f"{who} took a 5%+ stake and may push for changes."))
    sh = raw.get("short")
    if sh and sh["recent_pct"] >= 55 and sh["change_pp"] >= 3 and loud and s["attention"] >= 65:
        out.append(dict(kind="mixed", label="Squeeze watch",
                        why=f"Shorting is up to {sh['recent_pct']:.0f}% of volume while Reddit buzz is rising."))
    out += earnings_flags(raw.get("earnings"), s, loud)
    # "everything" = every source with a reading, except short-sale volume (noisy, has its own flag)
    # and insider selling (mostly routine); each must be 65%+ bullish (or 35% or less for bearish)
    if len(comps) >= 3:
        if min(v for _, v in comps) >= 65:
            out.append(dict(kind="bull", label="Everything bullish",
                            why=f"Every main source is 65%+ bullish: {listed()}. Short-sale volume isn't counted."))
        elif max(v for _, v in comps) <= 35:
            out.append(dict(kind="bear", label="Everything bearish",
                            why=f"Every main source is 35% or less bullish: {listed()}. Short-sale volume isn't counted."))
    return out


WHEN = {"bmo": " before the open", "amc": " after the close"}


def _day(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d:%a}, {d:%b} {d.day}"


def _vs(act, est, money=False):
    f = (lambda v: f"${v / 1e9:.1f}B" if v >= 1e9 else f"${v / 1e6:.0f}M") if money else (lambda v: f"${v:.2f}")
    word = "beat" if act > est * 1.02 else "miss" if act < est * 0.98 else "in line"
    return f"{f(act)}{'' if money else ' a share'} vs {f(est)} expected ({'a ' if word != 'in line' else ''}{word})"


def earnings_flags(e, s, loud):
    """Before results: 'Earnings coming up', or 'Earnings hype' when the mood is already very bullish or Reddit is loud.
    After: 'Earnings just out' for 3 days, with how results compared with forecasts."""
    if not e:
        return []
    when = _day(e["date"]) + WHEN.get(e["hour"], "")
    reported = e["days"] < 0 or (e["days"] == 0 and e["hour"] == "bmo" and e["eps_act"] is not None)
    if not reported and e["days"] <= 7:
        o = s.get("overall")
        if (o is not None and o >= 65) or (loud and (s.get("attention") or 0) >= 70):
            mood = f"the mood is already bullish ({o}%)" if o is not None and o >= 65 else "Reddit is buzzing about it"
            return [dict(kind="bear", label="Earnings hype", why=f"New quarterly results are due {when}, and {mood}. "
                         "When hopes run high, even good results can send a stock down.")]
        return [dict(kind="mixed", label="Earnings coming up", why=f"New quarterly results are due {when}. "
                     "Prices often jump or drop on results, and the mood can flip overnight.")]
    if reported and e["days"] >= -3:
        res = []
        if e["eps_act"] is not None and e["eps_est"]:
            res.append("profit was " + _vs(e["eps_act"], e["eps_est"]))
        if e["rev_act"] and e["rev_est"]:
            res.append("sales were " + _vs(e["rev_act"], e["rev_est"], money=True))
        return [dict(kind="mixed", label="Earnings just out", why=f"New quarterly results came out {when}" + (": " + " and ".join(res) if res else "")
                     + ". News and social readings may still be catching up.")]
    return []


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
        label, note = "Healthy", "Calm, rising market. Stock-specific signals usually matter most in a market like this."
    elif overall >= 45:
        label, note = "Mixed", "No clear direction. Treat single-stock news and hype with care."
    elif overall >= 35:
        label, note = "Cautious", "Shaky conditions. Many experienced traders avoid news- and hype-driven trades until the market steadies."
    else:
        label, note = "Stressed", "Fear is high. Many experienced traders sit out news- and hype-driven trades in conditions like this."
    return dict(parts=parts, overall=overall, label=label, note=note)


MARKET_PARTS = {"trend": "S&P 500 trend", "fear": "Fear (VIX)", "inflation": "Inflation", "news": "Market news"}


# ---------------------------------------------------------------- picks
# Who makes the "most bullish / most bearish" lists (page and scorecard). A pick needs several sources
# agreeing, so one extreme reading can't carry it. Short-sale volume (noisy, hovers near 50) and
# insider selling (mostly routine) don't count here.
PICK_SOURCES = ("news", "analysts", "insiders", "stakes", "social")


def pick(scores, insiders=None):
    """('bull' | 'bear', average of the counted sources) or None.
    Needs 3+ counted sources, 2+ leaning the same way (55%+ or 45% and below), none leaning against."""
    ins = insiders or {}
    v = [scores[k] for k in PICK_SOURCES if scores.get(k) is not None
         and not (k == "insiders" and not (ins.get("n_buyers") or ins.get("buyers")))]
    if len(v) < 3:
        return None
    up, down = sum(x >= 55 for x in v), sum(x <= 45 for x in v)
    if up >= 2 and not down:
        return "bull", round(sum(v) / len(v))
    if down >= 2 and not up:
        return "bear", round(sum(v) / len(v))
    return None
