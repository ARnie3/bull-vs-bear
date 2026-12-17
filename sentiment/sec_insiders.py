"""Big money, part 1: company insiders trading their own stock, from SEC Form 4 filings (free, official).
Insiders must file within 2 business days of a trade. Only open-market trades count:
code P = bought on the market with their own money, code S = sold on the market.
Grants, option exercises and tax withholding are ignored. Sales an insider flagged as made under a
pre-set 10b5-1 trading plan (Form 4 checkbox since 2023) are kept apart: they were scheduled months
ahead, so they say little about what the insider thinks today."""
import json, os, datetime as dt
import xml.etree.ElementTree as ET
from .common import get, cached_json, sec_user_agent, CACHE

GAP = 0.12  # SEC allows max 10 requests/second
PARSER_VERSION = 2  # bump to re-parse cached filings when _parse learns something new


def ticker_map():
    ua = sec_user_agent()
    d = cached_json("sec/company_tickers.json",
                    lambda: json.loads(get("https://www.sec.gov/files/company_tickers.json", ua, GAP)),
                    max_age_hours=24 * 7)
    return {v["ticker"].upper().replace(".", "-"): (int(v["cik_str"]), v["title"]) for v in d.values()}


def _form4_list(cik, since, ua):
    d = cached_json(f"sec/submissions/{cik}.json",
                    lambda: json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", ua, GAP)),
                    max_age_hours=20)
    r = d["filings"]["recent"]
    return [(r["accessionNumber"][i], r["primaryDocument"][i], r["filingDate"][i])
            for i, f in enumerate(r["form"]) if f == "4" and r["filingDate"][i] >= since]


def _num(node, path):
    try:
        return float(node.find(path).text)
    except (AttributeError, TypeError, ValueError):
        return 0.0


def _parse(xml_bytes):
    root = ET.fromstring(xml_bytes)
    owner = (root.findtext("reportingOwner/reportingOwnerId/rptOwnerName") or "").strip()
    rel = root.find("reportingOwner/reportingOwnerRelationship")
    title = ""
    if rel is not None:
        title = (rel.findtext("officerTitle") or "").strip() or \
            ("Director" if (rel.findtext("isDirector") or "").strip() in ("1", "true") else
             "10% owner" if (rel.findtext("isTenPercentOwner") or "").strip() in ("1", "true") else "")
    planned = (root.findtext("aff10b5One") or "").strip().lower() in ("1", "true")
    trades = []
    for t in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = (t.findtext("transactionCoding/transactionCode") or "").strip()
        if code not in ("P", "S"):
            continue
        sh = _num(t, "transactionAmounts/transactionShares/value")
        px = _num(t, "transactionAmounts/transactionPricePerShare/value")
        trades.append(dict(code=code, date=(t.findtext("transactionDate/value") or "")[:10],
                           shares=sh, value=round(sh * px, 2)))
    return dict(v=PARSER_VERSION, owner=owner, title=title, planned=planned, trades=trades)


def fetch(tickers, days=90, log=print, as_of=None):
    """Return {ticker: summary} for tickers known to the SEC. Filings are cached forever (they never change)."""
    ua = sec_user_agent()
    tmap = ticker_map()
    since = ((as_of or dt.date.today()) - dt.timedelta(days=days)).isoformat()
    until = (as_of or dt.date.today()).isoformat()
    out = {}
    for n, tk in enumerate(tickers, 1):
        if tk not in tmap:
            continue
        cik, title = tmap[tk]
        try:
            filings = _form4_list(cik, since, ua)
        except Exception as e:
            log(f"  {tk}: submissions failed ({e})"); continue
        buys, sells, planned = {}, {}, {}
        for acc, doc, fdate in filings:
            fn = os.path.join(CACHE, "sec", "form4", acc + ".json")
            p = None
            if os.path.exists(fn):
                with open(fn, encoding="utf-8") as f:
                    p = json.load(f)
                if p.get("v") != PARSER_VERSION:
                    p = None
            if p is None:
                url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc.split('/')[-1]}"
                try:
                    p = _parse(get(url, ua, GAP))
                except Exception as e:
                    log(f"  {tk}: {acc} skipped ({e})"); continue
                os.makedirs(os.path.dirname(fn), exist_ok=True)
                with open(fn, "w", encoding="utf-8") as f:
                    json.dump(p, f)
            for tr in p["trades"]:
                if tr["date"] < since or tr["date"] > until:
                    continue
                book = buys if tr["code"] == "P" else (planned if p.get("planned") else sells)
                b = book.setdefault(p["owner"], dict(owner=p["owner"], title=p["title"], value=0.0, last=""))
                b["value"] += tr["value"]; b["last"] = max(b["last"], tr["date"])
        out[tk] = dict(company=title, buyers=sorted(buys.values(), key=lambda x: -x["value"]),
                       sellers=sorted(sells.values(), key=lambda x: -x["value"]),
                       planned_sellers=sorted(planned.values(), key=lambda x: -x["value"]),
                       planned_value=round(sum(s["value"] for s in planned.values())),
                       buy_value=round(sum(b["value"] for b in buys.values())),
                       sell_value=round(sum(s["value"] for s in sells.values())))
        if n % 25 == 0:
            log(f"  insiders: {n}/{len(tickers)} tickers")
    return out
