"""Big money, part 2: investors crossing 5% ownership, from SEC Schedule 13D / 13G filings (free, official).
13D = the investor may try to influence the company (activists, strategic buyers); 13G = passive holder
(index funds, asset managers). Amendments (/A) update the stake; dropping below 5% means they mostly left.
Structured XML since Dec 2024. Filings listed under a company can be ones it filed about *other*
companies (Boeing's stake in Archer shows up under Boeing), so we keep only filings whose subject is this company."""
import datetime as dt, json, os, re
import xml.etree.ElementTree as ET
from .common import get, cached_json, sec_user_agent, CACHE
from .sec_insiders import ticker_map, GAP

PARSER_VERSION = 1


def _strip_ns(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _first(root, *paths):
    for p in paths:
        v = root.findtext(p)
        if v and v.strip():
            return v.strip()
    return ""


def _parse(xml_bytes):
    root = _strip_ns(ET.fromstring(xml_bytes))
    issuer = _first(root, ".//issuerInfo/issuerCIK", ".//issuerInfo/issuerCik")
    names, pcts = [], []
    for rp in root.findall(".//reportingPersonInfo") + root.findall(".//coverPageHeaderReportingPersonDetails"):
        n = _first(rp, "reportingPersonName")
        p = _first(rp, "percentOfClass", "classPercent")
        if n:
            names.append(n)
        try:
            pcts.append(float(re.sub(r"[^0-9.]", "", p)))
        except ValueError:
            pass
    event = _first(root, ".//dateOfEvent", ".//eventDateRequiresFilingThisStatement")
    return dict(v=PARSER_VERSION, issuer_cik=int(issuer) if issuer.isdigit() else None,
                investor=names[0] if names else "", pct=max(pcts) if pcts else None, event=event)


def _clean(name):
    name = re.sub(r"\s*/[A-Z]{2}/?\s*$", "", name).strip()  # "PRIMECAP MANAGEMENT CO/CA/" -> "...CO"
    return name.title() if name.isupper() else name


def fetch(tickers, days=180, log=print):
    """{ticker: dict(filings=[...newest first], new_13d, new_13g, up, down, exits)}."""
    ua = sec_user_agent()
    tmap = ticker_map()
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = {}
    for n, tk in enumerate(tickers, 1):
        if tk not in tmap:
            continue
        cik = tmap[tk][0]
        try:
            d = cached_json(f"sec/submissions/{cik}.json",
                            lambda: json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", ua, GAP)),
                            max_age_hours=20)
        except Exception as e:
            log(f"  {tk}: submissions failed ({e})"); continue
        r = d["filings"]["recent"]
        rows = []
        for i, form in enumerate(r["form"]):
            if not form.startswith("SCHEDULE 13") or r["filingDate"][i] < since:
                continue
            acc = r["accessionNumber"][i]
            fn = os.path.join(CACHE, "sec", "13dg", acc + ".json")
            p = None
            if os.path.exists(fn):
                with open(fn, encoding="utf-8") as f:
                    p = json.load(f)
                if p.get("v") != PARSER_VERSION:
                    p = None
            if p is None:
                url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/primary_doc.xml"
                try:
                    p = _parse(get(url, ua, GAP))
                except Exception as e:
                    log(f"  {tk}: {acc} skipped ({e})"); continue
                os.makedirs(os.path.dirname(fn), exist_ok=True)
                with open(fn, "w", encoding="utf-8") as f:
                    json.dump(p, f)
            if p.get("issuer_cik") != cik or p.get("pct") is None:
                continue  # a filing this company made about someone else
            rows.append(dict(date=r["filingDate"][i], kind="13D" if "13D" in form else "13G",
                             amendment=form.endswith("/A"), investor=_clean(p["investor"]), pct=p["pct"]))
        if not rows:
            out[tk] = dict(filings=[], new_13d=0, new_13g=0, up=0, down=0, exits=0)
            continue
        rows.sort(key=lambda x: x["date"])
        inv = {}
        for x in rows:  # per investor: first and latest stake in the window
            v = inv.setdefault(x["investor"], dict(first=x["pct"], fresh=set()))
            x["change"] = round(x["pct"] - v.get("last", x["pct"]), 2) if "last" in v else None
            v["last"] = x["pct"]
            if not x["amendment"]:
                v["fresh"].add(x["kind"])
        rows.reverse()
        cnt = dict(new_13d=0, new_13g=0, up=0, down=0, exits=0)
        for v in inv.values():
            if v["last"] < 5:
                cnt["exits"] += 1
            elif "13D" in v["fresh"]:
                cnt["new_13d"] += 1
            elif "13G" in v["fresh"]:
                cnt["new_13g"] += 1
            elif v["last"] >= v["first"] + 0.5:
                cnt["up"] += 1
            elif v["last"] <= v["first"] - 0.5:
                cnt["down"] += 1
        out[tk] = dict(filings=rows[:6], **cnt)
        if n % 50 == 0:
            log(f"  stakes: {n}/{len(tickers)} tickers")
    return out
