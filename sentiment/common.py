"""Shared HTTP helpers: polite rate limiting and an on-disk cache."""
import json, os, time, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache")
_last = {}


def setting(name):
    """Read a setting from the environment, else from a NAME=value line in the git-ignored .env file."""
    v = os.environ.get(name, "").strip()
    env = os.path.join(ROOT, ".env")
    if not v and os.path.exists(env):
        with open(env, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(name + "="):
                    v = line.split("=", 1)[1].strip().strip('"').strip("'")
    return v


def sec_user_agent():
    """SEC requires 'AppName contact@email' on every request. Set it once yourself:
    PowerShell:  [Environment]::SetEnvironmentVariable("SEC_USER_AGENT", "SentimentBar you@example.com", "User")
    (then restart the terminal/app so it's picked up)."""
    ua = setting("SEC_USER_AGENT")
    if "@" not in ua:
        raise SystemExit("SEC_USER_AGENT is not set (needs 'AppName email'). See sentiment/common.py.")
    return ua


def get(url, ua="SentimentBar/0.1", min_gap=0.0, retries=3):
    """GET with a per-host minimum gap between requests and simple retry on 429/5xx."""
    host = url.split("/")[2]
    for attempt in range(retries):
        wait = _last.get(host, 0) + min_gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 ** attempt * 2)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2 ** attempt * 2)
                continue
            raise


def cached_json(name, fetch, max_age_hours=None):
    """Return JSON from cache/<name>, refetching via fetch() if missing or older than max_age_hours."""
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and (max_age_hours is None or
                                 time.time() - os.path.getmtime(path) < max_age_hours * 3600):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    data = fetch()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return data
