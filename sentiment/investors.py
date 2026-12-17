"""Famous investors: what well-known fund managers and members of Congress bought and sold.

1) Fund managers, from their quarterly SEC Form 13F filings (free, official). A 13F lists a fund's US
   stock holdings on the last day of a quarter and is filed up to 45 days later, so it is old news
   by design: it shows what they did, not what they're doing today. We compare the latest two filings.
   Filings name stocks by CUSIP code; OpenFIGI (free, no key) turns those into tickers.
2) Members of Congress, from STOCK Act disclosures via Bargo's free API (rolling 3 months).
   Bargo's terms: show a clickable credit to Bargo, don't republish the raw records, and don't build a
   product competing with their data offerings (check before turning this into a paid feature).

Shown on the page; not counted in the bull/bear score."""
import datetime as dt, json, os, re, time, urllib.request
import xml.etree.ElementTree as ET
from .common import get, cached_json, sec_user_agent, CACHE
from .sec_insiders import GAP

PARSER_VERSION = 1

# (SEC CIK, person, fund). Checked 2026-12-16: each filed a 13F for the quarter ending 2026-09-30.
# Left out: Warren Buffett (died 2026-12-01; Berkshire stays, now run by Greg Abel), Michael Burry
# (Scion deregistered Nov 2025, no more 13Fs), Howard Marks/Oaktree (now filed inside Brookfield).
FUNDS = [
    (1067983, "Greg Abel", "Berkshire Hathaway"),
    (2026053, "Bill Ackman", "Pershing Square"),
    (1697748, "Cathie Wood", "ARK Invest"),
    (1536411, "Stanley Druckenmiller", "Duquesne Family Office"),
    (1656456, "David Tepper", "Appaloosa"),
    (1061768, "Seth Klarman", "Baupost Group"),
    (921669, "Carl Icahn", "Icahn Enterprises"),
    (1040273, "Dan Loeb", "Third Point"),
    (1489933, "David Einhorn", "Greenlight (DME Capital)"),
    (1167483, "Chase Coleman", "Tiger Global"),
    (1135730, "Philippe Laffont", "Coatue"),
    (1029160, "George Soros", "Soros Fund Management"),
    (1709323, "Li Lu", "Himalaya Capital"),
    (1569205, "Terry Smith", "Fundsmith"),
    (1549575, "Mohnish Pabrai", "Dalal Street"),
]
BARGO = "https://www.bargo.ai/free-apis/congress"
CHANGE = 0.10  # a position counts as added/trimmed when shares move 10%+


def _strip_ns(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _holdings(cik, acc, ua):
    """{cusip: [name, shares, value_usd]} for one 13F, stock positions only (no options). Cached forever."""
    def fetch():
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
        items = json.loads(get(f"{base}/index.json", ua, GAP))["directory"]["item"]
        xml = [i["name"] for i in items if i["name"].lower().endswith(".xml") and i["name"] != "primary_doc.xml"]
        if not xml:
            return {"v": PARSER_VERSION, "h": {}}
        root = _strip_ns(ET.fromstring(get(f"{base}/{xml[0]}", ua, GAP)))
        h = {}
        for row in root.iter("infoTable"):
            if (row.findtext("putCall") or "").strip():
                continue
            if (row.findtext("shrsOrPrnAmt/sshPrnamtType") or "SH").strip() != "SH":
                continue
            cusip = (row.findtext("cusip") or "").strip().upper()
            try:
                sh = float(row.findtext("shrsOrPrnAmt/sshPrnamt") or 0)
                val = float(row.findtext("value") or 0)
            except ValueError:
                continue
            e = h.setdefault(cusip, [(row.findtext("nameOfIssuer") or "").strip(), 0.0, 0.0])
            e[1] += sh; e[2] += val
        return {"v": PARSER_VERSION, "h": h}
    d = cached_json(f"sec/13f/{acc}.json", fetch)
    if d.get("v") != PARSER_VERSION:
        os.remove(os.path.join(CACHE, "sec", "13f", f"{acc}.json"))
        d = cached_json(f"sec/13f/{acc}.json", fetch)
    return d["h"]


def _figi(cusips, log):
    """CUSIP -> ticker via OpenFIGI (no key: 25 requests/min, 10 codes each). Cached forever."""
    path = os.path.join(CACHE, "figi.json")
    known = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    todo = [c for c in cusips if c not in known]
    for i in range(0, len(todo), 10):
        chunk = todo[i:i + 10]
        body = json.dumps([{"idType": "ID_CUSIP", "idValue": c, "exchCode": "US"} for c in chunk]).encode()
        for attempt in range(4):
            try:
                req = urllib.request.Request("https://api.openfigi.com/v3/mapping", body,
                                             {"Content-Type": "application/json", "User-Agent": "SentimentBar/0.1"})
                res = json.loads(urllib.request.urlopen(req, timeout=60).read())
                break
            except Exception as e:
                if attempt == 3:
                    log(f"  openfigi failed: {e}"); res = None
                time.sleep(15)
        if res is None:
            break
        for c, r in zip(chunk, res):
            d = (r.get("data") or [{}])[0]
            known[c] = (d.get("ticker") or "").replace("/", "-").upper()
        time.sleep(2.5)
        if (i // 10) % 20 == 19:
            log(f"  openfigi: {i + 10}/{len(todo)}")
            json.dump(known, open(path, "w", encoding="utf-8"))
    os.makedirs(CACHE, exist_ok=True)
    json.dump(known, open(path, "w", encoding="utf-8"))
    return known


def _filings(cik, ua):
    d = cached_json(f"sec/submissions/{cik}.json",
                    lambda: json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", ua, GAP)),
                    max_age_hours=20)
    r = d["filings"]["recent"]
    out, seen = [], set()
    for i, form in enumerate(r["form"]):  # newest first; one original 13F per quarter
        if form == "13F-HR" and r["reportDate"][i] not in seen:
            seen.add(r["reportDate"][i])
            out.append((r["accessionNumber"][i], r["reportDate"][i], r["filingDate"][i]))
    return out[:2]


def funds(log=print):
    ua = sec_user_agent()
    raw = []
    for cik, person, fund in FUNDS:
        try:
            f = _filings(cik, ua)
            if len(f) < 2:
                continue
            raw.append((person, fund, f[0], _holdings(cik, f[0][0], ua), _holdings(cik, f[1][0], ua)))
        except Exception as e:
            log(f"  13f {fund}: failed ({e})")
    tick = _figi(sorted({c for *_, now, prev in raw for c in list(now) + list(prev)}), log)

    out = []
    for person, fund, (acc, period, filed), now, prev in raw:
        def by_ticker(h):
            t = {}
            for c, (name, sh, val) in h.items():
                k = tick.get(c) or ""
                if k:
                    e = t.setdefault(k, [name, 0.0, 0.0]); e[1] += sh; e[2] += val
            return t
        now_t, prev_t = by_ticker(now), by_ticker(prev)
        total = sum(v for _, _, v in now_t.values()) or 1
        # a few filers still report value in $1000s: a typical position then "costs" under $1 a share
        per_share = sorted(v / sh for _, sh, v in now_t.values() if sh)
        if per_share and per_share[len(per_share) // 2] < 1:
            total *= 1000
        moves = []
        for k, (name, sh, val) in now_t.items():
            p = prev_t.get(k)
            if not p or p[1] <= 0:
                moves.append({"t": k, "name": name, "act": "new", "w": val / total})
            elif sh >= p[1] * (1 + CHANGE):
                moves.append({"t": k, "name": name, "act": "added", "w": val / total, "chg": sh / p[1] - 1})
            elif sh <= p[1] * (1 - CHANGE):
                moves.append({"t": k, "name": name, "act": "trimmed", "w": val / total, "chg": sh / p[1] - 1})
        ptotal = sum(v for _, _, v in prev_t.values()) or 1
        for k, (name, sh, val) in prev_t.items():
            if k not in now_t:
                moves.append({"t": k, "name": name, "act": "sold", "w": val / ptotal})
        top = sorted(now_t.items(), key=lambda kv: -kv[1][2])[:5]
        out.append({"person": person, "fund": fund, "period": period, "filed": filed, "value": total,
                    "count": len(now_t), "top": [{"t": k, "name": n, "w": v / total} for k, (n, _, v) in top],
                    "moves": sorted(moves, key=lambda m: -m["w"])})
    return out


def congress(days=30, log=print):
    """Recent STOCK Act trades by members of Congress, by ticker (Bargo free API).
    Without a key Bargo allows 100 rows a day, so each night we take the newest 100 trades and keep a
    rolling store in cache/ (the nightly job keeps cache/ between runs)."""
    path = os.path.join(CACHE, "congress", "store.json")
    store = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    try:
        new = json.loads(get(f"{BARGO}/v1/trades?limit=100", min_gap=1.0, retries=1)).get("trades", [])
        for r in new:
            k = "|".join(str(r.get(f, "")) for f in ("member", "ticker", "type", "transaction_date", "amount_range"))
            store[k] = {f: r.get(f) for f in ("member", "chamber", "state", "ticker", "type", "amount_range",
                                              "transaction_date", "disclosure_date")}
    except Exception as e:
        log(f"  congress: no new trades today ({e})")
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    store = {k: r for k, r in store.items() if (r.get("transaction_date") or "") >= since}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(store, open(path, "w", encoding="utf-8"))

    out = {}
    for r in store.values():
        t = (r.get("ticker") or "").upper().replace(".", "-")
        kind = {"purchase": "buy", "sale": "sell"}.get((r.get("type") or "").split("_")[0])
        if not t or not kind:
            continue
        e = out.setdefault(t, {"buy": 0, "sell": 0, "members": {}})
        e[kind] += 1
        m = e["members"].setdefault(r.get("member") or "?", {"buy": 0, "sell": 0, "chamber": r.get("chamber", ""),
                                                            "last": ""})
        m[kind] += 1
        m["last"] = max(m["last"], r.get("transaction_date") or "")
    return out


if __name__ == "__main__":
    f = funds()
    for x in f:
        print(f"{x['person']:22} {x['period']} {x['count']:4} holdings  ${x['value']/1e9:6.1f}B  "
              + ", ".join(f"{m['act']} {m['t']} {m['w']:.1%}" for m in x["moves"][:4]))
    c = congress()
    print(len(c), "tickers with Congress trades;", sorted(c.items(), key=lambda kv: -(kv[1]['buy'] + kv[1]['sell']))[:3])
