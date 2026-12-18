"""Public scorecard: do the bars mean anything?

Every evening's snapshot (history/<date>.json) holds the page's rankings. We take its 10 most bullish and
10 most bearish stocks (score.pick: 3+ main sources, 2+ agreeing, none against; like the page). Some days
have fewer than 10 clear bears, and then the list is shorter. We buy them at the NEXT trading day's close (someone
reading the page that evening couldn't have bought earlier), and check the price 5 and 20 trading days
later. The yardstick is every stock we cover, bought the same way. Prices are the last quote we recorded
each New York day (the evening run, after the close). Equal-weighted, no costs: a rough, honest check.
Kept simple on purpose: if the bullish picks don't beat the bearish ones, this shows it."""
import datetime as dt
import glob
import json
import os

from . import score, series

TOP = 10
HORIZONS = (5, 20)                  # trading days: about 1 week, about 4 weeks
START = "2026-12-18"                # first evening under the current rules (analysts re-centred, no chatter)
MIN_STOCKS = 100                    # a day counts as a trading day once this many stocks have a price
# NYSE holidays, only for the "first result on ..." estimate
HOLIDAYS = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
            "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}


def picks(snap):
    """(bulls, bears, everyone) tickers from one snapshot, ranked like the page."""
    got = [(r["ticker"], score.pick(r["scores"], r.get("insiders"))) for r in snap["rows"]]
    bulls = sorted((x for x in got if x[1] and x[1][0] == "bull"), key=lambda x: -x[1][1])
    bears = sorted((x for x in got if x[1] and x[1][0] == "bear"), key=lambda x: x[1][1])
    everyone = [r["ticker"] for r in snap["rows"] if r["scores"].get("overall") is not None]
    return [t for t, _ in bulls[:TOP]], [t for t, _ in bears[:TOP]], everyone


def closes():
    """{ticker: {ny_day: last recorded price that day}}"""
    out = {}
    for p in glob.glob(os.path.join(series.DIR, "*.json")):
        with open(p, encoding="utf-8") as f:
            r = json.load(f)["r"]
        d = {}
        for x in sorted(r, key=lambda x: x[0]):
            if len(x) > 8 and x[8] is not None:
                d[series.ny_day(x[0])] = x[8]
        if d:
            out[os.path.basename(p)[:-5]] = d
    return out


def _next_days(day, n):
    """The n-th trading day after `day` (estimate: weekdays minus NYSE holidays)."""
    d = dt.date.fromisoformat(day)
    while n:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in HOLIDAYS:
            n -= 1
    return d.isoformat()


def build(root):
    snaps = sorted(p for p in glob.glob(os.path.join(root, "history", "*.json"))
                   if os.path.basename(p)[:-5] >= START)
    px = closes()
    count = {}
    for d in px.values():
        for day in d:
            count[day] = count.get(day, 0) + 1
    tdays = sorted(day for day, n in count.items() if n >= MIN_STOCKS)

    def ret(tickers, a, b):
        r = [100 * (px[t][b] / px[t][a] - 1) for t in tickers if t in px and a in px[t] and b in px[t] and px[t][a]]
        return (sum(r) / len(r), len(r)) if r else (None, 0)

    res = {h: [] for h in HORIZONS}
    latest = None
    for p in snaps:
        day = os.path.basename(p)[:-5]
        with open(p, encoding="utf-8") as f:
            snap = json.load(f)
        bulls, bears, everyone = picks(snap)
        latest = dict(day=day, bulls=bulls, bears=bears)
        after = [d for d in tdays if d > day]
        if not after:
            continue
        entry = after[0]
        for h in HORIZONS:
            if len(after) > h:
                ex = after[h]
                b, nb = ret(bulls, entry, ex); s, ns = ret(bears, entry, ex); a, na = ret(everyone, entry, ex)
                if b is not None and s is not None and a is not None:
                    res[h].append(dict(day=day, bull=round(b, 2), bear=round(s, 2), all=round(a, 2), n=(nb, ns, na)))

    out = dict(start=START, top=TOP, days=len(snaps), latest=latest, horizons=[])
    first = _next_days(START, 1)
    for h in HORIZONS:
        r = res[h]
        row = dict(h=h, n=len(r), first=_next_days(first, h))
        if r:
            avg = lambda k: round(sum(x[k] for x in r) / len(r), 2)
            row.update(bull=avg("bull"), bear=avg("bear"), all=avg("all"),
                       wins=sum(x["bull"] > x["bear"] for x in r), last=r[-1]["day"])
        out["horizons"].append(row)
    return out


if __name__ == "__main__":
    print(json.dumps(build(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), indent=1))
