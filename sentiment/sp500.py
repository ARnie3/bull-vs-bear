"""The S&P 500 list (the ~500 largest US companies), always covered by the nightly build.
Refreshes sentiment/sp500.txt from Wikipedia's 'List of S&P 500 companies' (via the Wikipedia API):
    .venv\\Scripts\\python -m sentiment.sp500
Members change a few times a year, so running this now and then is enough."""
import json, os, re, urllib.request

FILE = os.path.join(os.path.dirname(__file__), "sp500.txt")
API = ("https://en.wikipedia.org/w/api.php?action=parse&page=List_of_S%26P_500_companies"
       "&prop=wikitext&format=json&formatversion=2")
SYM = re.compile(r"\{\{\s*(?:NyseSymbol|NasdaqSymbol|nyse|nasdaq|CboeSymbol)\s*\|\s*([A-Z.\-]+)", re.I)


def load():
    if not os.path.exists(FILE):
        return []
    with open(FILE, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]


def refresh():
    req = urllib.request.Request(API, headers={"User-Agent": "BullVsBear/0.1 (sentiment site build)"})
    w = json.loads(urllib.request.urlopen(req, timeout=60).read())["parse"]["wikitext"]
    table = w[w.index("{|"):w.index("|}")]  # first table = current members
    syms = [m.group(1).upper().replace(".", "-") for r in table.split("\n|-")[1:] if (m := SYM.search(r))]
    if len(syms) < 450:
        raise SystemExit(f"only found {len(syms)} symbols; Wikipedia's table format may have changed")
    with open(FILE, "w", encoding="utf-8") as f:
        f.write("# S&P 500 members (the ~500 largest US companies), from Wikipedia's 'List of S&P 500 companies'.\n"
                "# Refresh now and then: python -m sentiment.sp500\n" + "\n".join(syms) + "\n")
    print(f"wrote {len(syms)} tickers to {FILE}")


if __name__ == "__main__":
    refresh()
