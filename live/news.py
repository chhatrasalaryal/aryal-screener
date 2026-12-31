"""News for the stocks that are moving: headlines from Google News and important company filings from NSE.

  n/SYMBOL.json   the latest of both for one stock, read by its chart page
  news.json       the newest line for each stock with an alert today, shown under the alert

Two ways to headlines: the news sites' own market feeds, matched against every company name every few minutes, and a
search for one stock at a time. Searches go first for stocks with an alert, then slowly for the other stocks that really trade.
Only the headline, the source, the time and the link are kept. Nothing here is a price, so these files stay open."""
import html
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from collections import Counter
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import engine as E

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
GENERIC = re.compile(r"\b(limited|ltd|private|pvt|the|company|co)\b\.?|\(.*?\)", re.I)
COMMON = {"national", "indian", "bharat", "gujarat", "punjab", "united", "international", "global", "general", "standard", "premier",
          "universal", "modern", "capital", "future", "action", "eastern", "western", "southern", "northern", "central", "steel", "power", "energy"}
# quote pages, robot-written ratio notes and target lists are not news
SPAM = re.compile(r"share price\s*(:|$|live|today|target|-|&)|stock price|stock quote|price, news|heatmap|market cap\b|& chart|technical analysis|what the data shows|"
                  r"live updates|multibagger|intrinsic value|profit and loss|balance sheet|yearly results|valuation shifts|falls? \w+day, |slips? \w+day, |rises? \w+day, |gains? \w+day, |(under|out)performs? (market|competitors)", re.I)
SKIP = re.compile(r"facebook|instagram|youtube|linkedin|reddit|tradingview|howl|marketbeat|simply wall|investing\.com|stockanalysis|nseindia|bseindia|screener", re.I)
KNOWN = re.compile(r"economic times|moneycontrol|mint|business standard|business today|cnbc|ndtv|businessline|business line|hindu|financial express|reuters|bloomberg|"
                   r"times of india|zee business|pti|ians|\bani\b|india today|indian express|hindustan times|scanx|trade brains|upstox|angel one|equitymaster|outlook|fortune india|the week|"
                   r"et (now|auto|pharma|telecom|retail|energy|infra|bfsi)|inc42|entrackr|yourstory|forbes india|goodreturns|dalal street|capital market", re.I)
FEEDS = [("The Economic Times", "https://economictimes.indiatimes.com/markets/stocks/news/rssfeeds/2146843.cms"),
         ("The Economic Times", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
         ("The Economic Times", "https://economictimes.indiatimes.com/markets/stocks/earnings/rssfeeds/2146846.cms"),
         ("Mint", "https://www.livemint.com/rss/markets"), ("Mint", "https://www.livemint.com/rss/companies"),
         ("CNBC TV18", "https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml"),
         ("BusinessLine", "https://www.thehindubusinessline.com/markets/stock-markets/feeder/default.rss"),
         ("BusinessLine", "https://www.thehindubusinessline.com/companies/feeder/default.rss"),
         ("NDTV Profit", "https://feeds.feedburner.com/ndtvprofit-latest")]
NSE_FILE = re.compile(r"https://nsearchives\.nseindia\.(com|in)/")
KEEP_DAYS, STRONG = 7, {"uc", "lc", "move", "fast", "gap", "queue", "open"}


def short(name):
    return re.sub(r"\s+", " ", GENERIC.sub(" ", name or "")).strip(" .,&-")


SHARED = set()     # first words that several companies use, such as Hindustan or Adani: never enough on their own


def about(title, name, sym):
    """Is this headline really about this company? Search engines are generous."""
    t, n = title.lower(), short(name).lower()
    if n.startswith("bank of"):          # State Bank of India is not Bank of India
        t = re.sub(r"\b(state|reserve|union|central) bank of india\b", "", t)
    words = n.split()
    if not words:
        return False
    has = lambda x: re.search(rf"(?<!\w){re.escape(x)}(?!\w)", t) is not None
    if has(n) or len(words) > 2 and " ".join(words[:2]) not in ("bank of", "state bank") and has(" ".join(words[:2])):
        return True
    if len(sym) >= 3 and re.search(rf"\b{re.escape(sym)}\b", title):
        return True
    return len(words[0]) >= 6 and words[0] not in COMMON and words[0] not in SHARED and re.search(rf"\b{re.escape(words[0])}\b", t) is not None


def best(rows):
    """Newest first, one of each, and small sites only when nobody else wrote about it."""
    seen, out = set(), []
    for x in sorted(rows, reverse=True):
        k = re.sub(r"\W+", "", x[2].lower())[:40]
        if k not in seen:
            seen.add(k)
            out.append(x)
    good = [x for x in out if KNOWN.search(x[1])]
    return (good or out[:3])[:6]


def parse(xml, name, sym, now, label=""):
    """RSS -> [[time, source, headline, link]]. Without a name every fresh headline comes back."""
    out, seen = [], set()
    for it in ET.fromstring(xml).iter("item"):
        src = next((x.text or "" for x in it if x.tag.lower().endswith("source")), "").strip() or label
        title = re.sub(r"\s+", " ", html.unescape(it.findtext("title") or "")).strip()
        if src and title.endswith(" - " + src):
            title = title[:-len(src) - 3]
        url = it.findtext("link") or ""
        if "bing.com/" in url:              # Bing wraps the real address
            url = (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("url") or [""])[0]
        try:
            at = parsedate_to_datetime(it.findtext("pubDate"))
            if "bing.com/" in (it.findtext("link") or ""):      # Bing says GMT but writes its own California time
                at = at.replace(tzinfo=ZoneInfo("America/Los_Angeles"))
            at = min(at.astimezone(E.IST), now)
        except (TypeError, ValueError):
            continue
        key = re.sub(r"\W+", "", title.lower())[:60]
        if not url.startswith("https://") or key in seen or short(title).lower() == short(name).lower() or SPAM.search(title) or SKIP.search(src) or sum(c > "\u024f" and c.isalpha() for c in title) > 5 or now - at > timedelta(days=KEEP_DAYS) or name and not about(title, name, sym):
            continue
        seen.add(key)
        out.append([at.strftime("%Y-%m-%d %H:%M"), src, title[:180], url])
    return best(out) if name else out


class Desk:
    def __init__(self, engine, write, read):
        self.e, self.write, self.read = engine, write, read
        self.heads, self.files, self.asked = {}, {}, {}
        self.dirty, self.lock = set(), threading.Lock()
        self.rest = self.next_filing = 0.0
        self.found = self.tries = 0
        self.closed, self.bad, self.seen = {}, {}, set()
        firsts = [(short(s.q.get("n") or "").lower().split() or [""])[0] for s in engine.stocks.values()]
        SHARED.update(w for w, n in Counter(firsts).items() if n > 1)
        old, by = read("news.json") or {}, self.names()
        self.top = {k: r for k, r in old.get("top", {}).items() if old.get("day") == engine.day and k in by
                    and (r[4] or about(r[2], by[k].q.get("n") or by[k].name or k, k))}
        self.dirty |= set(old.get("top", {})) & set(by)      # recheck their files too

    # ---- headlines
    def names(self):
        return {s.sym: s for s in self.e.stocks.values()}

    def pick(self, t):
        """The next stock to look up, and how long to wait afterwards."""
        by = self.names()
        strong, other = [], []
        for a in reversed(self.e.feed):
            (strong if a["kind"] in STRONG else other).append(a["sym"])
        for sym in dict.fromkeys(strong + other):
            s = by.get(sym)
            if s and (s.q.get("turn") or 0) >= 1 and t - self.asked.get(sym, 0) > 2400:
                return s, 6
        rest = [s for s in by.values() if (s.q.get("turn") or 0) >= 1 and t - self.asked.get(s.sym, 0) > 4 * 3600]
        return (max(rest, key=lambda s: s.q["turn"]), 20) if rest else (None, 20)

    def look_up(self, s):
        """Google first. When it says "too often", Bing takes over for a while."""
        name, now = s.q.get("n") or s.name or s.sym, self.e.clock()
        ask = f'"{short(name)}" share'
        for i, (label, url) in enumerate((
                ("google", "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": ask + " when:7d", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})),
                ("bing", "https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": ask, "format": "rss", "cc": "in", "setlang": "en-in", "qft": 'interval="8"'})))):
            if time.time() < self.closed.get(label, 0):
                continue
            self.tries += 1
            try:
                code, raw = E.fetch(url)
                got = parse(raw, name, s.sym, now) if code == 200 else []
            except Exception as x:          # one bad reply says nothing about the next
                code, got = type(x).__name__, []
            if code != 200:
                self.bad[label] = self.bad.get(label, 0) + 1
                if code in (403, 429, 503) or self.bad[label] % 5 == 0:
                    self.closed[label] = time.time() + 600
                    print("news:", label, "answered", code)
            if got:
                return got
        if all(time.time() < self.closed.get(x, 0) for x in ("google", "bing")):
            raise RuntimeError("both searches are resting")
        return []

    def step(self):
        """One stock. Returns the pause before the next."""
        t = time.time()
        if t < self.rest:
            return 20
        s, wait = self.pick(t)
        if not s:
            return wait
        self.asked[s.sym] = t
        try:
            got = self.look_up(s)
        except Exception as x:
            print("news:", type(x).__name__, str(x)[:80])
            self.rest = t + 300
            self.asked.pop(s.sym, None)
            return 20
        self.found += bool(got)
        with self.lock:
            self.heads[s.sym] = best(got + self.heads.get(s.sym, []))
            self.dirty.add(s.sym)
        return wait

    # ---- the news sites' feeds
    def feeds(self):
        now, fresh = self.e.clock(), []
        for label, url in FEEDS:
            try:
                code, raw = E.fetch(url)
                if code == 200:
                    fresh += [x for x in parse(raw, "", "", now, label) if x[3] not in self.seen]
            except Exception as x:
                print("news:", label, type(x).__name__)
        self.seen |= {x[3] for x in fresh}
        for s in [s for s in self.e.stocks.values() if (s.q.get("turn") or 0) >= 0.5]:
            hit = [x for x in fresh if about(x[2], s.q.get("n") or s.name or s.sym, s.sym)]
            if hit:
                with self.lock:
                    self.heads[s.sym] = best(hit + self.heads.get(s.sym, []))
                    self.dirty.add(s.sym)
        return 180

    # ---- company filings
    def filings(self):
        from nse import ROUTINE, tag
        from web import N, get_json
        now = self.e.clock()
        first = not self.files
        for back in range(4 if first else 1):
            d = now - timedelta(days=back)
            for idx in ("equities", "sme"):
                x = get_json(f"{N}/api/corporate-announcements?index={idx}&from_date={d:%d-%m-%Y}&to_date={d:%d-%m-%Y}", N + "/companies-listing/corporate-filings-announcements")
                for q in (x if isinstance(x, list) else (x or {}).get("data", [])):
                    sym, desc, text = q.get("symbol"), str(q.get("desc") or ""), re.sub(r"\s+", " ", str(q.get("attchmntText") or "")).strip()
                    kind, link = tag(desc, text), q.get("attchmntFile") or ""
                    try:
                        at = datetime.strptime(q.get("an_dt") or "", "%d-%b-%Y %H:%M:%S").strftime("%Y-%m-%d %H:%M")
                    except ValueError:
                        continue
                    if not (sym and kind) or not NSE_FILE.match(link):
                        continue
                    head = re.sub(r"^.{0,90}?has informed the Exchange (about|regarding|that)?\s*", "", text, flags=re.I)[:170] or desc
                    row = [at, kind, head, link]
                    with self.lock:
                        rows = self.files.setdefault(sym, [])
                        if not any(r[0] == at and r[3] == link for r in rows):
                            rows.append(row)
                            rows.sort(reverse=True)
                            del rows[8:]
                            self.dirty.add(sym)

    def run(self):
        def loop(fn, wait):
            while True:
                try:
                    pause = fn() or wait
                except Exception as x:
                    print("news:", type(x).__name__, str(x)[:80])
                    pause = wait
                time.sleep(pause)
        threading.Thread(target=loop, args=(self.step, 5), daemon=True).start()
        threading.Thread(target=loop, args=(self.filings, 240), daemon=True).start()
        threading.Thread(target=loop, args=(self.feeds, 180), daemon=True).start()

    # ---- what the pages read
    def save(self):
        with self.lock:
            todo, self.dirty = self.dirty, set()
            for sym in todo:
                old = self.read(f"n/{sym}.json") or {}
                s = self.names().get(sym)
                old["h"] = [x for x in old.get("h", []) if s and about(x[2], s.q.get("n") or s.name or sym, sym)]
                self.write(f"n/{sym}.json", {"t": int(self.asked.get(sym) or old.get("t") or 0), "h": best(self.heads.get(sym, []) + old.get("h", [])),
                                             "f": self.files.get(sym) or old.get("f", [])}, lock=False)
            floor = (self.e.clock() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
            for sym in {a["sym"] for a in self.e.feed}:
                rows = [r + [0] for r in self.heads.get(sym, [])[:1]] + [r + [1] for r in self.files.get(sym, [])[:1]]
                rows = [r for r in rows if r[0] >= floor]
                if rows:
                    self.top[sym] = max(rows)
            self.write("news.json", {"day": self.e.day, "t": int(time.time()), "top": self.top}, lock=False)
