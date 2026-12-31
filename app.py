#!/usr/bin/env python3
"""AI Daily: the 15 stories worth reading today, per tab (AI, startups, business).

For each tab in sources.json: pulls its feeds, merges duplicate coverage of the
same story, and ranks by source quality + cross-coverage + Hacker News traction
+ recency. Serves or builds a small dashboard. Standard library only.

    python3 app.py                     local preview: serve the dashboard and open it
    python3 app.py --check             print source health and today's 15 in the terminal
    python3 app.py --build --out X     write a self-contained static page (what CI deploys)
"""
import argparse
import concurrent.futures as cf
import gzip
import html
import json
import re
import sys
import threading
import time
import urllib.request
import math
import webbrowser
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
SOURCES_FILE = ROOT / "sources.json"
CACHE_FILE = ROOT / "cache.json"
INDEX_FILE = ROOT / "index.html"
STATIC_FILE = ROOT / "digest.html"

TOP_N = 15
CACHE_TTL = 20 * 60          # seconds before the server refetches on its own
MIN_REFRESH_GAP = 60         # a manual refresh is ignored if the data is newer than this
HALF_LIFE_H = 24             # a story loses half its score every 24 hours
WINDOWS_H = (30, 48, 72, 120, 240)  # widen the time window on slow news days
DEFAULT_CAP = 2              # stories per source before the over-cap penalty kicks in
SIM_THRESHOLD = 0.25         # TF-IDF cosine above which two items are merged as one story
SIM_THRESHOLD_BARE = 0.33    # stricter when an item has no summary (headline-only evidence)
SIM_NEAR_DUP = 0.2           # looser: not merged, but only one of the pair makes the list
OVER_CAP_PENALTY = 0.6       # each story past a source's cap is scored at 0.6x, 0.36x, ...
MIN_ARTICLES = 8             # --build refuses to deploy unless some tab has at least this many
WATCH_BOOST = 1.6            # score multiplier for stories naming a tab's watchlist company
HN_MIN_POINTS = 100          # Hacker News-only stories need this many points
MAX_BYTES = 6 * 1024 * 1024
TIMEOUT = 12
USER_AGENT = "Mozilla/5.0 (compatible; ai-daily-dashboard/1.0)"

# Used only for general-tech feeds (Techmeme, Hacker News) to keep AI stories.
AI_CASED = re.compile(r"\b(AI|A\.I\.|AGI|LLMs?|GPT|RAG|MCP|GPUs?|TPUs?|xAI)\b")
AI_LOOSE = re.compile(
    r"\b(openai|anthropic|claude|gemini|deepmind|mistral|llama|nvidia|chatgpt|copilot|grok|"
    r"deepseek|qwen|perplexity|hugging ?face|machine learning|deep learning|neural net\w*|"
    r"language models?|diffusion model\w*|chatbots?|superintelligence|fine-?tun\w+|"
    r"open-?weights?|agentic|ai agents?|coding agents?|codex|sora|midjourney|stable diffusion|"
    r"transformers?|inference|embeddings?|prompt\w*|artificial intelligence)\b",
    re.I,
)

# Keeps startup and funding stories from general feeds (Techmeme, Hacker News, Axios...).
STARTUP = re.compile(
    r"\b(startups?|start-ups?|raises?|raised|funding|fundraise\w*|seed round|pre-seed|"
    r"series [a-h]\b|valuation|valued at|unicorns?|venture|VCs?|acquires?|acquired|acquisition|"
    r"IPOs?|founders?|co-?founders?|Y Combinator|YC|accelerator|angel investors?|Launch HN)\b", re.I)

# Keeps India stories from feeds that cover a wider region.
INDIA = re.compile(
    r"\b(India|Indian|India's|Bengaluru|Bangalore|Mumbai|Delhi|Gurugram|Gurgaon|Hyderabad|Chennai|"
    r"Pune|Noida|rupees?|crore|lakh|SEBI|RBI)\b|₹|\bRs\.? ?\d")

STOPWORDS = set(
    "the a an and or of to in on for with from by at as is are was be its it this that how why "
    "what new says say said will can not you your has have had after over into out up about more "
    "than now just but their they his her who all one two get gets may could would ai".split()
)

# Recaps, listicles and link-blog filler: still eligible, but at half score.
LOW_SIGNAL = re.compile(
    r"^(quoting |sponsored|podcast:)|year in review|retrospective|our favorite|"
    r"biggest announcements|latest ai news we announced|best of 20\d\d|resolutions|"
    r"year[- ]ender|year that was|look back at|predictions for|that defined 20\d\d|"
    r"gift guide|% off", re.I)


# ---------------------------------------------------------------- fetching

_http_cache, _http_lock = {}, threading.Lock()


def http_get(url):
    """One download per URL per build: several tabs share feeds such as Techmeme."""
    with _http_lock:
        slot = _http_cache.setdefault(url, {"lock": threading.Lock()})
    with slot["lock"]:
        if "body" not in slot:
            slot["body"] = _download(url)  # a failure is not cached, so the next tab retries
        return slot["body"]


def _download(url):
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("only http(s) sources are allowed")
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, "
                  "application/json, text/xml, */*",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return maybe_gunzip(resp.read(MAX_BYTES))


def maybe_gunzip(body):
    """Some servers (DeepMind's, intermittently) send gzip even though we never asked for it."""
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


def clean_text(s, limit=None):
    s = html.unescape(s or "")
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*The post .{0,200}? appeared first on .{0,80}$", "", s)
    s = re.sub(r"\s*(Continue reading|Read more|Read the full (story|article))\W*$", "", s, flags=re.I)
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",;:.-–— ") + "…"
    return s


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def parse_feed(xml_bytes):
    """Parse RSS 2.0 / Atom / RDF into [{title, url, ts, summary}]."""
    root = ET.fromstring(xml_bytes)
    out = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        f = {}
        for c in el:
            name = _local(c.tag)
            if name == "link":
                href = c.get("href")
                if href:
                    if c.get("rel", "alternate") == "alternate" or "link" not in f:
                        f["link"] = href.strip()
                elif c.text and c.text.strip():
                    f.setdefault("link", c.text.strip())
            elif name in ("title", "description", "summary", "encoded", "content",
                          "pubdate", "published", "updated", "date"):
                text = "".join(c.itertext())
                if text.strip():
                    f.setdefault(name, text)
        ts = parse_date(f.get("pubdate") or f.get("published") or f.get("date") or f.get("updated"))
        title = clean_text(f.get("title"))
        link = f.get("link", "")
        if not (ts and title and link.startswith(("http://", "https://"))):
            continue
        raw_summary = f.get("description") or f.get("summary") or f.get("encoded") or f.get("content") or ""
        out.append({"title": title, "url": link, "ts": ts,
                    "summary": clean_text(raw_summary[:20000], 210), "_raw": raw_summary[:20000]})
    return out


def fetch_rss(src):
    items = parse_feed(http_get(src["url"]))
    for it in items:
        it.pop("_raw", None)
    return items


def fetch_techmeme(src):
    """Techmeme items link to techmeme.com; the real article is the first link in the body."""
    items = parse_feed(http_get(src["url"]))
    for it in items:
        raw = html.unescape(it.pop("_raw", ""))
        m = re.search(r'href="(https?://[^"]+)"', raw, re.I)
        if m and "techmeme.com" not in urlsplit(m.group(1)).netloc:
            it["url"] = m.group(1)
        # "Headline (Author / Publication)" -> "Headline"
        it["title"] = re.sub(r"\s*\([^()]{3,80}\)\s*$", "", it["title"])
        # The body is "Author / Publication: Headline — extra context"; keep only the extra.
        full = clean_text(raw)
        at = full.find(it["title"])
        rest = full[at + len(it["title"]):].lstrip(" \u2014\u2013-:.") if at >= 0 else ""
        it["summary"] = clean_text(rest, 210) if len(rest) >= 30 else ""
    return items


def fetch_hn(src):
    data = json.loads(http_get(src["url"]))
    out = []
    for h in data.get("hits", []):
        title, ts = clean_text(h.get("title")), h.get("created_at_i")
        if not (title and ts):
            continue
        discussion = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
        url = h.get("url") or discussion
        if not url.startswith(("http://", "https://")):
            url = discussion
        out.append({"title": title, "url": url, "ts": float(ts), "summary": "",
                    "points": int(h.get("points") or 0), "discussion": discussion})
    return out


def fetch_hf_papers(src):
    data = json.loads(http_get(src["url"]))
    out = []
    for row in data:
        paper = row.get("paper") or {}
        pid, title = paper.get("id"), clean_text(row.get("title") or paper.get("title"))
        ts = parse_date(row.get("publishedAt") or paper.get("publishedAt"))
        if not (pid and title and ts):
            continue
        upvotes = int(paper.get("upvotes") or 0)
        out.append({"title": title, "url": f"https://huggingface.co/papers/{pid}", "ts": ts,
                    "summary": clean_text(row.get("summary") or paper.get("summary"), 210),
                    "upvotes": upvotes, "weight_bonus": min(1.5, upvotes / 80)})
    return out


FETCHERS = {"rss": fetch_rss, "techmeme": fetch_techmeme, "hn": fetch_hn, "hf_papers": fetch_hf_papers}


def is_ai(text):
    return bool(AI_CASED.search(text) or AI_LOOSE.search(text))


FILTERS = {"ai": is_ai,
           "startup": lambda text: bool(STARTUP.search(text)),
           "india": lambda text: bool(INDIA.search(text))}


def fetch_source(src):
    """Returns (items, status). Never raises: a dead feed must not break the digest."""
    status = {"name": src["name"], "tag": src.get("tag", ""), "ok": True, "count": 0, "error": ""}
    wanted = src.get("filter") or []
    checks = [FILTERS[f] for f in ([wanted] if isinstance(wanted, str) else wanted)]
    try:
        items = FETCHERS[src.get("type", "rss")](src)
    except Exception as e:  # noqa: BLE001 - report any failure per source
        status.update(ok=False, error=f"{type(e).__name__}: {e}"[:160])
        return [], status
    now = time.time()
    out, seen = [], set()
    for it in items:
        if it["url"] in seen or len(it["title"]) < 12:
            continue
        text = it["title"] + " " + it.get("summary", "")
        if not all(check(text) for check in checks):
            continue
        seen.add(it["url"])
        it["ts"] = min(it["ts"], now)
        it["source"] = src["name"]
        it["tag"] = src.get("tag", "")
        it["weight"] = float(src.get("weight", 1.0)) + it.pop("weight_bonus", 0)
        it["cap"] = int(src.get("cap", DEFAULT_CAP))
        if _same(it["summary"], it["title"]):
            it["summary"] = ""
        out.append(it)
    status["count"] = len(out)
    return out, status


def _same(a, b):
    norm = lambda s: re.sub(r"\W+", "", s.lower())  # noqa: E731
    a, b = norm(a), norm(b)
    return bool(a) and (a == b or a.startswith(b) and len(a) - len(b) < 12)


# ---------------------------------------------------------------- ranking

def tokens(text):
    text = text.lower().replace("\u2019", "'").replace("'s", "")
    out = []
    for w in re.findall(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*", text):
        if len(w) > 2 and w not in STOPWORDS:
            if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
                w = w[:-1]  # crude plural folding: "agents" == "agent"
            out.append(w)
    return out


def vectorize(items):
    """Attach a unit TF-IDF vector to each item; headline words count double."""
    counts = []
    df = Counter()
    for it in items:
        c = Counter()
        for t in tokens(it["title"]):
            c[t] += 2
        for t in tokens(it.get("summary", "")):
            c[t] += 1
        counts.append(c)
        df.update(c.keys())
    n = len(items)
    for it, c in zip(items, counts):
        v = {t: (1 + math.log(k)) * math.log(1 + n / df[t]) for t, k in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        it["_vec"] = {t: x / norm for t, x in v.items()}


def cosine(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(t, 0.0) for t, x in a.items())


def url_key(url):
    p = urlsplit(url)
    host = p.netloc.lower().removeprefix("www.")
    query = urlencode([(k, v) for k, v in parse_qsl(p.query)
                       if not k.lower().startswith("utm_") and k.lower() not in ("ref", "source")])
    return host + p.path.rstrip("/") + ("?" + query if query else "")


def same_story(a, b):
    if a["source"] == b["source"] or abs(a["ts"] - b["ts"]) >= 72 * 3600:
        return False
    need = SIM_THRESHOLD if a.get("summary") and b.get("summary") else SIM_THRESHOLD_BARE
    return cosine(a["_vec"], b["_vec"]) >= need


def near_duplicate(s1, s2):
    def close(a, b):
        if a["source"] == b["source"] or abs(a["ts"] - b["ts"]) >= 72 * 3600:
            return False
        need = SIM_NEAR_DUP if a.get("summary") and b.get("summary") else SIM_THRESHOLD_BARE
        return cosine(a["_vec"], b["_vec"]) >= need
    return any(close(a, b) for a in s1["_members"] for b in s2["_members"])


def cluster(items):
    """Group items that are the same story: same URL, or similar wording from another source."""
    clusters, by_url = [], {}
    for it in sorted(items, key=lambda i: (-i["weight"], -i["ts"])):
        c = by_url.get(url_key(it["url"]))
        if c is None:
            for cand in clusters:
                if any(same_story(it, m) for m in cand):
                    c = cand
                    break
        if c is None:
            c = []
            clusters.append(c)
        c.append(it)
        by_url.setdefault(url_key(it["url"]), c)
    return clusters


def watch_matcher(names):
    """Returns f(text) -> the watchlist name mentioned in text, or ''."""
    if not names:
        return None
    canon = {n.lower(): n for n in names}
    rx = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")\b",
                    re.I)

    def match(text):
        m = rx.search(text)
        return canon[m.group(1).lower()] if m else ""
    return match


def score_cluster(c, now, watch=None):
    lead = c[0]  # highest-weight source that covered the story
    others = []
    for m in c[1:]:
        if m["source"] != lead["source"] and m["source"] not in others:
            others.append(m["source"])
    points = max((m.get("points", 0) for m in c), default=0)
    discussion = next((m["discussion"] for m in c if m.get("discussion")), "")
    summary = lead["summary"] or next((m["summary"] for m in c if m["summary"]), "")
    age_h = max(0.0, (now - lead["ts"]) / 3600)
    base = lead["weight"] + 1.5 * min(3, len(others)) + min(2.5, points / 200)
    if LOW_SIGNAL.search(lead["title"]):
        base *= 0.5
    watched = watch(" | ".join(m["title"] for m in c)) if watch else ""
    if watched:
        base *= WATCH_BOOST
    return {
        "title": lead["title"], "url": lead["url"], "source": lead["source"], "tag": lead["tag"],
        "host": urlsplit(lead["url"]).netloc.lower().removeprefix("www."),
        "ts": lead["ts"], "summary": summary, "also": others, "points": points,
        "discussion": discussion, "upvotes": lead.get("upvotes", 0), "watch": watched,
        "score": round(base * 0.5 ** (age_h / HALF_LIFE_H), 3),
        "_age_h": age_h, "_cap": lead["cap"], "_members": c,
    }


def rank(items, now=None, n=TOP_N, watch=None):
    """Pure function: raw items -> (top stories, window_hours)."""
    now = now or time.time()
    vectorize(items)  # word rarity is measured over everything fetched, old items included
    recent = [i for i in items if now - i["ts"] <= WINDOWS_H[-1] * 3600]
    stories = [score_cluster(c, now, watch) for c in cluster(recent)]
    # A story that only Hacker News carries needs real traction to qualify.
    stories = [s for s in stories
               if not (s["source"] == "Hacker News" and not s["also"] and s["points"] < HN_MIN_POINTS)]
    stories.sort(key=lambda s: -s["score"])

    window = WINDOWS_H[-1]
    for window in WINDOWS_H:
        pool = [s for s in stories if s["_age_h"] <= window]
        if len(pool) >= n:
            break

    # Greedy pick with a soft per-source cap: an outlet can exceed its cap only when
    # its extra single-source stories still beat everything else after a steep discount.
    picked, per_source, pool = [], {}, list(pool)
    while pool and len(picked) < n:
        def adjusted(s):
            if s["also"]:
                return s["score"]  # corroborated by another outlet: never discounted
            over = per_source.get(s["source"], 0) - s["_cap"] + 1
            return s["score"] * (OVER_CAP_PENALTY ** over if over > 0 else 1.0)
        best = max(pool, key=adjusted)
        pool.remove(best)
        if any(near_duplicate(best, p) for p in picked):
            continue  # probably the same story told differently; keep the higher-ranked one
        picked.append(best)
        per_source[best["source"]] = per_source.get(best["source"], 0) + 1

    out = []
    for i, s in enumerate(picked, 1):
        out.append({"rank": i, **{k: v for k, v in s.items() if not k.startswith("_")}})
    return out, window


def load_tabs():
    return json.loads(SOURCES_FILE.read_text())["tabs"]


def build_tab(tab, fetched):
    """fetched: [(items, status)] for this tab's sources, in order."""
    drop = re.compile(tab["exclude"], re.I) if tab.get("exclude") else None
    items, statuses = [], []
    for got, status in fetched:
        items.extend(i for i in got if not (drop and drop.search(i["title"])))
        statuses.append(status)
    articles, window = rank(items, watch=watch_matcher(tab.get("watchlist")))
    return {"id": tab["id"], "name": tab["name"], "window_hours": window, "candidates": len(items),
            "articles": articles, "sources": statuses}


def build_digest():
    tabs = load_tabs()
    _http_cache.clear()
    jobs = [(t, src) for t, tab in enumerate(tabs) for src in tab["sources"]]
    with cf.ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda job: fetch_source(job[1]), jobs))
    per_tab = [[] for _ in tabs]
    for (t, _), res in zip(jobs, results):
        per_tab[t].append(res)
    return {"generated_at": time.time(), "tabs": [build_tab(tab, f) for tab, f in zip(tabs, per_tab)]}


def usable(d):
    return bool(d) and any(len(t["articles"]) >= MIN_ARTICLES for t in d.get("tabs", []))


# ---------------------------------------------------------------- cache + server

_lock = threading.Lock()
_digest = None


def get_digest(force=False):
    global _digest
    with _lock:
        if _digest is None and CACHE_FILE.exists():
            try:
                _digest = json.loads(CACHE_FILE.read_text())
            except (ValueError, OSError):
                _digest = None
            if _digest is not None and "tabs" not in _digest:
                _digest = None  # cache written by an older version
        age = time.time() - _digest["generated_at"] if _digest else float("inf")
        if age > CACHE_TTL or (force and age > MIN_REFRESH_GAP):
            fresh = build_digest()
            if usable(fresh) or _digest is None:  # keep old data if everything failed
                _digest = fresh
                try:
                    CACHE_FILE.write_text(json.dumps(_digest))
                except OSError:
                    pass
        return _digest


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.path in ("/", "/index.html"):
            self._send(200, INDEX_FILE.read_bytes(), "text/html; charset=utf-8")
        elif parts.path == "/api/digest":
            force = dict(parse_qsl(parts.query)).get("refresh") == "1"
            try:
                body = json.dumps(get_digest(force)).encode()
                self._send(200, body, "application/json")
            except Exception as e:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *_):
        pass


def serve(port, open_browser):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=get_digest, daemon=True).start()  # warm the cache
    print(f"AI Daily running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


# ---------------------------------------------------------------- cli

def ago(ts):
    h = (time.time() - ts) / 3600
    return f"{int(h * 60)}m" if h < 1 else f"{int(h)}h" if h < 48 else f"{int(h / 24)}d"


def print_digest(d):
    for t in d["tabs"]:
        up = sum(s["ok"] for s in t["sources"])
        print(f"\n=== {t['name']}: {up}/{len(t['sources'])} sources up, "
              f"{t['candidates']} candidates, window {t['window_hours']}h")
        for s in t["sources"]:
            if not s["ok"]:
                print(f"  FAIL {s['name']:<22} {s['error']}")
            elif not s["count"]:
                print(f"  EMPTY {s['name']}")
        for a in t["articles"]:
            extra = f"  +{len(a['also'])} more" if a["also"] else ""
            hn = f"  HN {a['points']}" if a["points"] else ""
            watch = f"  *{a['watch']}" if a["watch"] else ""
            print(f"{a['rank']:>2}. {a['title']}")
            print(f"    {a['source']} · {ago(a['ts'])}{extra}{hn}{watch}  [{a['score']}]  {a['url']}")


def build_static(d, out):
    sources = [s for t in d["tabs"] for s in t["sources"]]
    if not usable(d) or sum(s["ok"] for s in sources) * 2 < len(sources):
        sys.exit("too few sources or stories came back; refusing to overwrite the site")
    payload = json.dumps(d).replace("<", "\\u003c")  # safe to inline in a <script>
    page = INDEX_FILE.read_text()
    marker = "/*__DIGEST__*/null"
    if marker not in page:
        sys.exit("index.html is missing the /*__DIGEST__*/null marker")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page.replace(marker, payload))
    print(f"wrote {out}")


def main():
    ap = argparse.ArgumentParser(description="AI Daily: 15 stories worth reading today, per tab.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    ap.add_argument("--check", action="store_true", help="print source health and the list, then exit")
    ap.add_argument("--build", action="store_true", help="write a self-contained static page, then exit")
    ap.add_argument("--out", type=Path, default=STATIC_FILE, help="where --build writes (default digest.html)")
    args = ap.parse_args()
    if args.check or args.build:
        d = build_digest()
        if args.check:
            print_digest(d)
        if args.build:
            build_static(d, args.out)
        return
    serve(args.port, not args.no_open)


if __name__ == "__main__":
    main()
