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


COMPONENTS = {
    "news": ("News headlines (7 days)", news_pct),
    "analysts": ("Analyst ratings", analyst_pct),
    "insiders": ("Insider trades (90 days)", insider_pct),
    "buzz": ("Reddit buzz (24h)", buzz_pct),
}


def score(raw):
    """raw: {component_key: data_or_None} -> {component_key: pct_or_None, 'overall': pct_or_None}"""
    out = {k: fn(raw.get(k)) for k, (_, fn) in COMPONENTS.items()}
    vals = [v for v in out.values() if v is not None]
    out["overall"] = round(sum(vals) / len(vals)) if vals else None
    return out


# ---------------------------------------------------------------- flags
# Plain-English call-outs for when the bars agree or pull against each other.
# kind: "bull", "bear" or "mixed" (only colours the chip). Rules of thumb, not predictions.
def flags(raw, s):
    out = []
    ins, buzz, ana = raw.get("insiders") or {}, raw.get("buzz"), raw.get("analysts")
    n_buy = len(ins.get("buyers", []))
    # for agreement checks, insider selling alone doesn't count (most of it is routine/planned)
    comps = [s[k] for k in COMPONENTS if s.get(k) is not None and not (k == "insiders" and not n_buy)]

    if n_buy and (s.get("buzz") is None or s["buzz"] < 50):
        out.append(dict(kind="bull", label="Quiet accumulation",
                        why="Insiders are buying while Reddit is quiet or cooling."))
    if s.get("buzz") is not None and s["buzz"] >= 70 and (
            (ins and not n_buy and len(ins.get("sellers", [])) >= 2) or
            (ana and ana.get("buys_3m_ago") is not None and ana["strong_buy"] + ana["buy"] < ana["buys_3m_ago"])):
        out.append(dict(kind="bear", label="Hype warning",
                        why="Reddit buzz is surging while insiders sell or analysts pull back."))
    if n_buy and s.get("news") is not None and s["news"] <= 40:
        out.append(dict(kind="bull", label="Bad news, insiders buying",
                        why="Headlines are negative, but insiders are buying with their own money."))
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
            out.append(dict(kind="mixed", label="Mixed signals", why="The bars strongly disagree; read the details."))
    return out
