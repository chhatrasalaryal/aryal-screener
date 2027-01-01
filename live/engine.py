"""The live price and alert engine behind docs/live. run.py drives it on GitHub Actions.
The same engine can run on a PC, where it also serves its own page. It only reads prices. It never places orders."""
import gzip, hashlib, html, json, os, random, re, statistics, sys, tempfile, threading, time, traceback, zipfile
import http.cookiejar, urllib.error, urllib.parse, urllib.request, webbrowser
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import measure

HERE = os.path.dirname(os.path.abspath(__file__))
IST = timezone(timedelta(hours=5, minutes=30))
PORT = 8765
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
API = "https://api-t1.fyers.in/api/v3"
QUOTES = "https://api-t1.fyers.in/data/quotes"
MASTER = "https://public.fyers.in/sym_details/NSE_CM_sym_master.json"
DEPTH = "https://api-t1.fyers.in/data/depth"
# last night's prices, averages and circuit bands, from your own Aryal Screener
SCREENER = f"https://codeload.github.com/{os.environ.get('GITHUB_REPOSITORY') or 'chhatrasalaryal/aryal-screener'}/zip/refs/heads/gh-pages"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"

# Fyers limits from 16 Oct 2026. Standard: 50 symbols/request, 50 requests/min,
# 5,000/day. Prime: 1,000 symbols, 500/min, 5,00,000/day. We stay below them so
# the swing agent, which shares the same login, still has room.
PLANS = {
    "standard": {"batch": 50, "per_min": 38, "per_day": 4000, "gap": 1.0},
    "prime": {"batch": 1000, "per_min": 60, "per_day": 60000, "gap": 1.0},
    # Upstox allows 500 stocks a request, 500 requests a minute and 2,000 in 30 minutes
    "upstox": {"batch": 500, "per_min": 36, "per_day": 20000, "gap": 1.5},
    # free prices from Yahoo: no login, no published limit, so stay gentle
    "free": {"batch": 200, "per_min": 15, "per_day": 7000, "gap": 3.8},
}

DEFAULTS = {
    "plan": "standard",
    "up_on": True, "up_levels": "10, 15", "down_on": True, "down_levels": "7, 10",
    "uc_on": True, "lc_on": True, "open_on": True, "near_on": False, "near_pct": 1.0,
    "fast_on": True, "fast_pct": 5.0, "fast_min": 10,
    "vol_on": True, "vol_x": 5.0, "burst_on": True, "queue_on": True, "gap_on": True, "gap_pct": 6.0,
    "hi52_on": True, "ath_on": True, "plh_on": True, "ema9_on": True, "ema21_on": True,
    "scope": "all", "min_cr": 1.0, "sme": False,
    # quality filter, see PRESETS
    "preset": "balanced", "f_turn": 3.0, "min_price": 30.0, "f_mc": 500.0, "f_dead": True, "f_surv": True,
    "f_sasm": False, "f_t2t": True, "f_band": True, "f_weak": "two",
}
# Strict follows the swing rules in use elsewhere: above Rs 30 and Rs 3,000 Cr market value
PRESETS = {
    "off": {},
    "light": {"f_turn": 1.0, "min_price": 20.0, "f_mc": 0.0, "f_dead": True, "f_surv": True, "f_sasm": False, "f_t2t": True, "f_band": False, "f_weak": "off"},
    "balanced": {"f_turn": 3.0, "min_price": 30.0, "f_mc": 500.0, "f_dead": True, "f_surv": True, "f_sasm": False, "f_t2t": True, "f_band": True, "f_weak": "two"},
    "strict": {"f_turn": 10.0, "min_price": 30.0, "f_mc": 3000.0, "f_dead": True, "f_surv": True, "f_sasm": True, "f_t2t": True, "f_band": True, "f_weak": "one"},
}
CHOICES = {"plan": ("standard", "prime"), "scope": ("all", "watch"), "preset": ("off", "light", "balanced", "strict", "custom"), "f_weak": ("off", "two", "one")}
LIMITS = {"near_pct": (0.1, 5), "fast_pct": (0.5, 20), "fast_min": (2, 60), "vol_x": (1.1, 100),
          "gap_pct": (0.5, 20), "min_price": (0, 1e6), "min_cr": (0, 1e5),
          "f_turn": (0, 1e5), "f_mc": (0, 1e7)}


def now():
    return datetime.now(IST)


def num(x, d=0.0):
    try:
        return float(str(x).replace(",", "").strip())
    except (TypeError, ValueError):
        return d


def levels(text):
    """'10, 15' -> [10.0, 15.0]"""
    out = {round(num(p), 2) for p in re.split(r"[,\s]+", str(text)) if 0 < num(p) <= 100}
    return sorted(out)


def fmt(x):
    return f"{x:g}"


# ---------------------------------------------------------------- web helpers
def fetch(url, data=None, headers=None, timeout=20):
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Store:
    """Small JSON files in data/, written safely."""

    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)

    def path(self, name):
        return os.path.join(self.folder, name)

    def load(self, name, default):
        try:
            with open(self.path(name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def save(self, name, obj):
        tmp = self.path(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, self.path(name))


# ---------------------------------------------------------------- price source
def tv_link(sym):
    """The name, opening its TradingView chart. TradingView writes M&M as M_M and BAJAJ-AUTO as BAJAJ_AUTO."""
    code = urllib.parse.quote("NSE:" + sym.replace("&", "_").replace("-", "_"), safe="")
    return f'<a href="https://www.tradingview.com/chart/?symbol={code}">{html.escape(sym)}</a>'


class RateLimited(Exception):
    pass


class LoginNeeded(Exception):
    pass


class Upstox:
    """Live exchange prices with a read-only Analytics Token, which lasts a year. It cannot place orders."""
    free, plan, label, lag = True, "upstox", "Upstox", None
    LIST = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

    def __init__(self, token):
        self.token, self.keys = token, None

    def load_keys(self):
        code, raw = fetch(self.LIST, timeout=60)
        if code != 200:
            raise RuntimeError(f"Upstox stock list did not download ({code})")
        # the same company can appear under two series: remember each
        self.keys = {f"NSE:{r['trading_symbol']}-{r.get('instrument_type')}": r["instrument_key"]
                     for r in json.loads(gzip.decompress(raw)) if r.get("segment") == "NSE_EQ" and r.get("trading_symbol")}

    def ask(self, keys):
        code, raw = fetch("https://api.upstox.com/v3/market-quote/quotes?" + urllib.parse.urlencode({"instrument_key": ",".join(keys)}),
                          headers={"Authorization": "Bearer " + self.token, "Accept": "application/json"})
        try:
            j = json.loads(raw)
        except ValueError:
            raise RuntimeError(f"Upstox sent an unreadable reply ({code})")
        if code == 429:
            raise RateLimited("Upstox is busy")
        if code == 401:
            raise LoginNeeded("token refused")
        return code, j

    def quotes(self, symbols):
        if self.keys is None:
            self.load_keys()
        back = {self.keys[s]: s for s in symbols if s in self.keys}
        for _ in range(6):
            if not back:
                return {}
            code, j = self.ask(list(back))
            if code == 200 and j.get("status") == "success":
                break
            err = (j.get("errors") or [{}])[0]
            bad = str(err.get("invalidValue") or err.get("invalid_value") or "")
            gone = [k for k in back if k in bad]
            if not gone or len(gone) == len(back):      # not about one stock
                raise RuntimeError(f"Upstox: {err.get('message') or code}")
            for k in gone:
                self.keys = {s: v for s, v in self.keys.items() if v != k}
                back.pop(k)
        else:
            raise RuntimeError("Upstox refused several stocks, trying again")
        out = {}
        for q in j["data"].values():
            s = back.get(q.get("instrument_token"))
            if not s:
                continue
            o, d = q.get("ohlc") or {}, q.get("depth") or {}
            best = lambda side: next((num(x.get("price")) for x in d.get(side) or [] if num(x.get("quantity")) > 0), 0)
            lp = num(q.get("last_price"))
            out[s] = {"lp": lp, "prev_close_price": num(q.get("prev_close_price")) or lp - num(q.get("net_change")),
                      "volume": num(q.get("volume")) or num(o.get("volume")), "open_price": num(o.get("open")), "high_price": num(o.get("high")),
                      "low_price": num(o.get("low")), "bid": best("buy"), "ask": best("sell"), "tt": num(q.get("last_trade_time")) / 1000,
                      "up": num(q.get("upper_circuit_limit")), "dn": num(q.get("lower_circuit_limit")), "sellq": num(q.get("total_sell_quantity"))}
        return out


class Yahoo:
    """Free NSE prices, no account needed. Same shape of answer as Fyers."""
    free, plan, label = True, "free", "Yahoo"

    def __init__(self):
        self.lag = None         # how old Yahoo's newest prices are, in seconds
        self.simple = False     # True: use the plain price list, when Yahoo gives no session
        self.fails = 0
        self.reset()

    def reset(self):
        self.web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.web.addheaders = [("User-Agent", UA), ("Accept", "*/*"), ("Accept-Language", "en-US,en;q=0.9")]
        self.crumb = None

    def get(self, url):
        try:
            with self.web.open(url, timeout=20) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def quotes(self, symbols):
        if not self.simple:
            try:
                out = self.full(symbols)
                self.fails = 0
                return out
            except (RateLimited, RuntimeError):
                self.fails += 1
                if self.fails < 3:
                    raise
                self.simple = True
        return self.plain(symbols)

    def plain(self, symbols):
        """20 stocks at a time, no session needed. No opening price, so no gap alerts."""
        back = {self.name(s): s for s in symbols}
        names, out, newest = list(back), {}, 0
        for i in range(0, len(names), 20):
            code, text = self.get("https://query1.finance.yahoo.com/v7/finance/spark?" + urllib.parse.urlencode(
                {"symbols": ",".join(names[i:i + 20]), "range": "1d", "interval": "1d"}))
            if code == 429:
                raise RateLimited("Yahoo is busy")
            if code != 200:
                continue
            for r in json.loads(text)["spark"]["result"] or []:
                m = ((r.get("response") or [{}])[0] or {}).get("meta") or {}
                g = lambda n: m.get("regularMarket" + n) or 0
                if r.get("symbol") in back:
                    newest = max(newest, g("Time"))
                    out[back[r["symbol"]]] = {"lp": g("Price"), "prev_close_price": m.get("previousClose") or m.get("chartPreviousClose") or 0,
                                              "volume": g("Volume"), "open_price": 0, "high_price": g("DayHigh"), "low_price": g("DayLow"),
                                              "bid": 0, "ask": 0, "tt": g("Time")}
            time.sleep(0.25)
        if newest:
            self.lag = max(0, time.time() - newest)
        return out

    @staticmethod
    def name(s):
        return s[4:].rsplit("-", 1)[0] + ("-SM" if s.endswith(("-SM", "-ST")) else "") + ".NS"

    def full(self, symbols):
        if not self.crumb:
            self.get("https://fc.yahoo.com")            # only sets the visitor cookie
            code, text = self.get("https://query1.finance.yahoo.com/v1/test/getcrumb")
            if code == 429:
                raise RateLimited("Yahoo is busy")
            if code != 200 or not text or "<" in text:
                raise RuntimeError(f"Yahoo did not open a session ({code})")
            self.crumb = text.strip()
        back = {self.name(s): s for s in symbols}
        code, text = self.get("https://query1.finance.yahoo.com/v7/finance/quote?" + urllib.parse.urlencode(
            {"symbols": ",".join(back), "crumb": self.crumb, "formatted": "false", "region": "IN", "lang": "en-IN"}))
        if code == 429:
            raise RateLimited("Yahoo is busy")
        if code in (401, 403):
            self.reset()
            raise RuntimeError("Yahoo ended the session, starting a new one")
        if code != 200:
            raise RuntimeError(f"Yahoo answered {code}")
        out, newest = {}, 0
        for q in json.loads(text)["quoteResponse"]["result"]:
            k = back.get(q.get("symbol"))
            if not k:
                continue
            g = lambda n: q.get("regularMarket" + n) or 0
            newest = max(newest, g("Time"))
            out[k] = {"lp": g("Price"), "prev_close_price": g("PreviousClose"), "volume": g("Volume"), "open_price": g("Open"),
                      "high_price": g("DayHigh"), "low_price": g("DayLow"), "bid": q.get("bid") or 0, "ask": q.get("ask") or 0, "tt": g("Time")}
        if newest:
            self.lag = max(0, time.time() - newest)
        return out


class Fyers:
    def __init__(self, app_id, token):
        self.auth = f"{app_id}:{token}"

    def quotes(self, symbols):
        code, raw = fetch(QUOTES, {"symbols": symbols}, {"Authorization": self.auth, "version": "3"})
        try:
            j = json.loads(raw)
        except ValueError:
            raise RuntimeError(f"Fyers sent an unreadable reply (HTTP {code})")
        if code == 429 or j.get("code") in (429, -429):
            raise RateLimited(j.get("message", "limit reached"))
        if code == 401 or j.get("code") in (-8, -15, -16, -17):
            raise LoginNeeded(j.get("message", "login expired"))
        if j.get("s") != "ok":
            raise RuntimeError(f"Fyers: {j.get('message') or code}")
        return {d["n"]: d["v"] for d in j.get("d", []) if d.get("s") == "ok" and isinstance(d.get("v"), dict)}


def sell_queue(self, symbol):
    """Total shares waiting to be sold."""
    code, raw = fetch(DEPTH + "?" + urllib.parse.urlencode({"symbol": symbol, "ohlcv_flag": 1}),
                     headers={"Authorization": self.auth, "version": "3"})
    j = json.loads(raw)
    if code == 429 or j.get("code") in (429, -429):
        raise RateLimited(j.get("message", "limit reached"))
    if j.get("s") != "ok":
        raise RuntimeError(f"Fyers: {j.get('message') or code}")
    return num((j.get("d", {}).get(symbol) or {}).get("totalsellqty"))


Fyers.sell_queue = sell_queue


def login_url(c):
    return API + "/generate-authcode?" + urllib.parse.urlencode(
        {"client_id": c["app_id"], "redirect_uri": c["redirect"], "response_type": "code", "state": "portal"})


def exchange_code(c, pasted):
    """Turn the address Fyers sends you back to into today's access token."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted.strip()).query)
    code = (q.get("auth_code") or [pasted.strip()])[0]
    h = hashlib.sha256(f"{c['app_id']}:{c['secret']}".encode()).hexdigest()
    _, raw = fetch(API + "/validate-authcode", {"grant_type": "authorization_code", "appIdHash": h, "code": code})
    j = json.loads(raw)
    if not j.get("access_token"):
        raise ValueError(j.get("message") or "Fyers did not accept that login")
    return j["access_token"]


# ---------------------------------------------------------------- reference data
class Stock:
    __slots__ = ("key", "sym", "name", "series", "band", "m_up", "m_lo", "m_pc", "avgvol", "avg10", "hi52", "hipl", "ath", "ema",
                 "last", "lt", "lv", "qpeak", "qask",
                 "lp", "pc", "chp", "op", "hi", "lo", "vol", "bid", "ask", "t", "asked", "hist", "live",
                 "up", "dn", "seen", "at", "q", "out")

    def __init__(self, key, sym, name="", series="EQ"):
        self.key, self.sym, self.name, self.series = key, sym, name, series
        self.band = None            # 5 / 10 / 20, 0 = no fixed circuit, None = unknown
        self.m_up = self.m_lo = self.m_pc = self.avgvol = self.avg10 = self.hi52 = self.hipl = self.ath = 0.0
        self.ema = {}               # {9: level} only when the stock is set up for a retest
        self.last = 0.0             # last close in the history
        self.lt = self.lv = self.qpeak = self.qask = 0.0
        self.lp = self.pc = self.chp = self.op = self.hi = self.lo = self.vol = self.bid = self.ask = 0.0
        self.t = self.asked = 0.0
        self.hist = deque(maxlen=400)
        self.live = False
        self.up = self.dn = 0.0     # today's circuit prices, 0 = none
        self.seen = False
        self.q = {}                 # what last night's data says about its quality
        self.out = ""               # why the quality filter removed it, "" = it stays
        self.at = ""                # "U" or "L" while sitting at a circuit

    @property
    def cr(self):
        return self.lp * self.vol / 1e7

    @property
    def gap(self):
        return (self.op / self.pc - 1) * 100 if self.op and self.pc else None

    @property
    def offday(self):
        """Percent below today's high."""
        return max(0.0, (1 - self.lp / self.hi) * 100) if self.hi else None

    @property
    def move10(self):
        """Percent since the oldest price of the last 10 minutes."""
        return (self.lp / self.hist[0][1] - 1) * 100 if len(self.hist) > 1 else None

    def set_circuits(self):
        """Use Fyers' own circuit prices when they belong to today, else work them out."""
        if self.band == 0:
            self.up = self.dn = 0.0
        elif self.m_up > 0 and self.m_pc > 0 and abs(self.m_pc / self.pc - 1) < 0.0005:
            self.up, self.dn = self.m_up, self.m_lo
        elif self.band:
            tick = 0.01 if self.pc < 250 else 0.05 if self.pc < 1000 else 0.1 if self.pc < 5000 else 0.5
            self.up = round(int(self.pc * (1 + self.band / 100) / tick + 1e-6) * tick, 2)
            lo = self.pc * (1 - self.band / 100) / tick
            self.dn = round((int(lo) + (lo - int(lo) > 1e-6)) * tick, 2)
        else:
            self.up = self.dn = 0.0


def parse_master(raw, sme):
    want = {"EQ", "BE", "BZ"} | ({"SM", "ST"} if sme else set())
    out = {}
    for key, d in json.loads(raw).items():
        series = str(d.get("exSeries") or key.rsplit("-", 1)[-1]).strip()
        if not key.startswith("NSE:") or series not in want or str(d.get("tradeStatus", 1)) == "0":
            continue
        if str(d.get("isin", "")).startswith("INF"):      # ETFs and fund units
            continue
        s = Stock(key, key[4:].rsplit("-", 1)[0], str(d.get("symDetails") or d.get("symbolDesc") or ""), series)
        s.m_up, s.m_lo, s.m_pc = num(d.get("upperPrice")), num(d.get("lowerPrice")), num(d.get("previousClose"))
        out[key] = s
    return out


def digest(d, listed, today):
    """Everything the alerts need from one stock's daily candles."""
    n = len(d["c"])
    while n and d["t"][n - 1] >= today:     # never count today's half-made candle
        n -= 1
    c, h, v = d["c"][:n], [x or 0 for x in d["h"][:n]], [x or 0 for x in d["v"][:n]]
    if n < 2 or not c[-1]:
        return None
    r = {"last": c[-1], "vol": sum(v[-20:]) / len(v[-20:]), "v10": sum(v[-10:]) / len(v[-10:])}
    k = min(20, n)
    low = [x or 0 for x in d["l"][:n]]
    # the middle day, so one freak day cannot make a sleepy stock look liquid
    r["turn"] = round(statistics.median((a or 0) * b / 1e7 for a, b in zip(c[-k:], v[-k:])), 3)
    r["dead"] = sum(1 for a, b, x in zip(h[-k:], low[-k:], v[-k:]) if not x or a == b)
    if n >= 200:
        r["hi52"] = max(h[-252:])
    elif listed:
        age = datetime.strptime(str(today), "%Y%m%d") - datetime.strptime(listed, "%Y-%m-%d")
        if n >= 10 and age.days < 420:
            r["hipl"] = max(h)
    for k in (9, 21):
        if n < k * 3 or None in c:
            continue
        e, line = c[0], []
        for x in c:
            e += 2 / (k + 1) * (x - e)
            line.append(e)
        if all(c[-i] > line[-i] for i in (1, 2, 3)) and line[-1] > line[-4]:
            r[f"e{k}"] = round(line[-1], 2)
    if None not in c:
        r["z"] = measure.numbers(h, low, c, v)
    return r


def read_screener(f, today):
    """The screener's published files, as one zip -> {symbol: digest}, bands, date of the data"""
    z = zipfile.ZipFile(f)
    names = {n.split("/", 1)[1]: n for n in z.namelist() if "/" in n}
    get = lambda n: json.loads(z.read(names[n]))
    listed, bands, out = get("state/stocks_list.json"), get("state/bands.json"), {}
    table = get("data/stocks.json")
    try:
        flags = get("state/flags.json").get("by", {})
    except KeyError:
        flags = {}
    info = {}
    for row in table["r"]:
        x = dict(zip(table["k"], row))
        info[x["s"]] = {"mc": x.get("mc"), "roe": x.get("roe"), "de": x.get("de"), "sg": x.get("sg"),
                        "off": x.get("off"), "x50": x.get("x50"), "x200": x.get("x200"), "rs": x.get("rs"), "g": x.get("g"), "n": x.get("n"),
                        "pe": x.get("pe"), "pg": x.get("pg"),
                        "fin": any(w in (x.get("g") or "") for w in FINANCE), "fl": list(flags.get(x["s"], {}))}
    for n in names:
        if n.startswith("data/c/") and n.endswith(".json"):
            sym = n[7:-5]
            try:
                d = digest(get(n)["d"], (listed.get(sym) or {}).get("l"), today)
            except (KeyError, ValueError, TypeError, IndexError):
                d = None
            if d:
                out[sym] = {**d, "ld": (listed.get(sym) or {}).get("l"), **info.get(sym, {"fl": list(flags.get(sym, {}))})}
    # a listed stock with no band row trades without a fixed circuit (F&O stocks)
    return {"v": 2, "as": table["as"], "bands": bands, "listed": list(listed), "s": out}


FINANCE = ("Bank", "Credit", "Financ", "Insur", "Capital Markets", "Asset Man", "Mortgage")
BIG = 20000     # Rs crore: a company this size is not called weak on last year's numbers


def warnings(q):
    """Signs of a weak business. Missing numbers never count against a stock."""
    if (q.get("mc") or 0) >= BIG:
        return []
    out = []
    if q.get("roe") is not None and q["roe"] < 0:
        out.append("making losses")
    if (q.get("de") or 0) > 2 and not q.get("fin"):
        out.append(f"debt {q['de']:.1f}x its equity")
    if q.get("sg") is not None and q["sg"] < -10:
        out.append(f"sales down {-q['sg']:.0f}%")
    return out


def verdict(s, c, ready):
    """Why the quality filter removes this stock: (group, detail), or None when it stays."""
    if c["preset"] == "off":
        return None
    q = s.q
    if ready and not q:
        return "No history", "no recent trading data"
    price = s.last or s.lp
    if q:
        if q["turn"] < c["f_turn"]:
            return "Thinly traded", f"trades ₹{q['turn']:.2f} Cr on a usual day"
        if c["f_dead"] and q["dead"] >= 2:
            return "Thinly traded", f"{q['dead']} of the last 20 days had no trades or a single price"
    if price and price < c["min_price"]:
        return "Low price", f"₹{fmt(price)}"
    flags = [f for f in q.get("fl", []) if c["f_sasm"] and f == "Short-term ASM" or c["f_surv"] and f != "Short-term ASM"]
    if flags:
        return "On a watch list", ", ".join(flags)
    if c["f_t2t"] and s.series in ("BE", "BZ", "ST"):
        return "Delivery only", f"{s.series} series, no same-day selling"
    if c["f_band"] and s.band and s.band <= 5:
        return "Tight circuit", f"{fmt(s.band)}% circuit, easy to get locked in"
    if q.get("mc") and q["mc"] < c["f_mc"]:
        return "Too small", f"market value ₹{q['mc']:,.0f} Cr"
    w = warnings(q)
    if c["f_weak"] != "off" and len(w) >= (2 if c["f_weak"] == "two" else 1):
        return "Weak business", ", ".join(w)
    return None


def apply_reference(stocks, ref):
    known = set(ref["listed"])
    for s in stocks.values():
        if s.sym in ref["bands"]:
            s.band = ref["bands"][s.sym]
        elif s.sym in known and ref["bands"]:
            s.band = 0
        d = ref["s"].get(s.sym)
        if d:
            s.q = {k: d.get(k) for k in ("turn", "dead", "mc", "roe", "de", "sg", "fin", "off", "x50", "x200", "rs", "g", "n", "pe", "pg", "ld")}
            s.q["z"] = d.get("z") or {}
            s.q["fl"] = d.get("fl") or []
            s.last, s.avgvol, s.avg10 = d["last"], d["vol"], d["v10"]
            s.hi52, s.hipl = d.get("hi52", 0.0), d.get("hipl", 0.0)
            s.ema = {k: d[f"e{k}"] for k in (9, 21) if f"e{k}" in d}


# ---------------------------------------------------------------- the engine
class Engine:
    def __init__(self, store, demo=False, clock=now):
        self.store, self.demo, self.clock = store, demo, clock
        self.lock = threading.RLock()
        saved = store.load("settings.json", {})
        if "preset" not in saved:       # saved by the first version, before the quality filter
            saved.pop("min_price", None)
        self.cfg = {**DEFAULTS, **saved}
        self.ready = False              # last night's data is in, so quality can be judged
        self.secret = store.load("secrets.json", {})
        self.mine = store.load("my_alerts.json", [])
        self.watch = store.load("watchlist.json", [])
        self.ath_book = store.load("ath.json", {})
        self.ath_todo = deque()
        self.ath_late = {}
        self.notice = ""                # stays on the page until fixed
        self.resumed = False            # carrying on from a run that ended minutes ago
        self.ema_all = False            # the web page shows these for the watchlist only
        self.depth_at = {}
        self.stocks, self.source = {}, None
        self.notes = {}                 # what loaded and what didn't
        self.problem = ""
        self.need_login = False
        self.free = Yahoo               # where prices come from without a Fyers login
        self.used_free = 0
        self.calls = deque()
        self.pause_until = 0.0
        self.tg_queue = deque()
        self.tg_wants = lambda a: True  # which alerts also go to Telegram
        self.tg_error = ""
        self.last_ok = 0.0
        self.stale = 0
        self.day = ""
        self.ref_day = ""
        self.new_day()

    # ---- day handling
    def new_day(self):
        d = self.clock().strftime("%Y-%m-%d")
        if d == self.day:
            return
        self.day = d
        saved = self.store.load("today.json", {})
        if saved.get("day") != d:
            saved = {}
        self.feed = saved.get("feed", [])
        self.fired = saved.get("fired", {})
        self.used = saved.get("used", 0)
        self.limit_hits = saved.get("limit_hits", 0)
        self.used_free = 0
        for s in self.stocks.values():
            s.live = s.seen = False
            s.at = ""
            s.lt = s.lv = s.qpeak = s.qask = 0.0
            s.hist.clear()

    def save_day(self):
        self.store.save("today.json", {"day": self.day, "feed": self.feed[-1500:], "fired": self.fired,
                                       "used": self.used, "limit_hits": self.limit_hits})

    def is_open(self, t=None):
        t = t or self.clock()
        return self.demo or (t.weekday() < 5 and 555 <= t.hour * 60 + t.minute < 930)

    # ---- quality filter
    def chosen(self, s):
        """Stocks you picked yourself are never removed."""
        return s.sym in self.watch or any(a["sym"] == s.sym for a in self.mine)

    def screen(self):
        for s in self.stocks.values():
            v = None if self.chosen(s) else verdict(s, self.cfg, self.ready)
            s.out = f"{v[0]}: {v[1]}" if v else ""

    def tally(self, cfg):
        groups = {}
        for s in self.stocks.values():
            v = None if self.chosen(s) else verdict(s, cfg, self.ready)
            if v:
                groups[v[0]] = groups.get(v[0], 0) + 1
        return {"total": len(self.stocks), "kept": len(self.stocks) - sum(groups.values()), "groups": groups, "ready": self.ready}

    def clean(self, b):
        """Check settings that came from the page."""
        new = dict(self.cfg)
        for k, d in DEFAULTS.items():
            if k not in b:
                continue
            if isinstance(d, bool):
                new[k] = bool(b[k])
            elif k in LIMITS:
                lo, hi = LIMITS[k]
                v = num(b[k], None)
                if v is None or not lo <= v <= hi:
                    raise ValueError(f"{b[k]!r} is outside {fmt(lo)} to {fmt(hi)}")
                new[k] = v
            elif k in CHOICES:
                if b[k] not in CHOICES[k]:
                    raise ValueError("Unknown choice")
                new[k] = b[k]
            else:
                if not levels(b[k]):
                    raise ValueError("Give at least one percent level, like 10")
                new[k] = ", ".join(fmt(x) for x in levels(b[k]))
        new.update(PRESETS.get(new["preset"], {}))
        return new

    @property
    def is_free(self):
        return getattr(self.source, "free", False)

    @property
    def plan(self):
        return self.source.plan if self.is_free else self.cfg["plan"]

    def count(self):
        if self.is_free:
            self.used_free += 1
        else:
            self.used += 1

    # ---- which stocks to ask for next
    def want(self, s):
        """Seconds we are happy to wait between two looks at this stock."""
        mine = s.sym in self.watch or any(a["sym"] == s.sym for a in self.mine)
        hot = mine or s.at or abs(s.chp) >= 6
        if not hot and s.live and s.up:
            hot = s.lp >= s.up * 0.98 or s.lp <= s.dn * 1.02
        if self.is_free:
            if self.plan == "upstox":
                return 6 if hot else 12
            # Yahoo gives 200 stocks at a time, so stocks that really trade go first and sleepy ones wait
            return 15 if hot else 30 if s.cr >= 1 or (s.q.get("turn") or 0) >= 1 else 240
        if self.plan == "prime":
            return 3 if hot else 8
        if hot:
            return 40
        if not s.live:
            return 600
        if abs(s.chp) >= 3 or s.cr >= 10:
            return 150
        return 300 if s.cr >= 1 else 900

    def next_batch(self, t):
        n = PLANS[self.plan]["batch"]
        due = sorted(((t - s.asked) / self.want(s), s.key) for s in self.stocks.values() if not s.out)
        return [k for score, k in reversed(due[-n:]) if score > 0.3]

    def may_call(self, t):
        p = PLANS[self.plan]
        while self.calls and self.calls[0] < t - 60:
            self.calls.popleft()
        used = self.used_free if self.is_free else self.used
        if t < self.pause_until or used >= p["per_day"] or len(self.calls) >= p["per_min"]:
            return False
        if self.calls and t - self.calls[-1] < p["gap"]:
            return False
        if any(not s.asked and not s.out for s in self.stocks.values()):
            return True                 # first look at the whole market goes at full speed
        c = self.clock()
        left = max(60, (930 - c.hour * 60 - c.minute) * 60)
        pace = left / max(1, p["per_day"] - used)
        if self.limit_hits and not self.is_free:
            pace = max(pace, 3) * 2
        return not self.calls or t - self.calls[-1] >= pace

    def step(self, t=None):
        """One look at the market. Returns True if a request was made."""
        t = t or time.time()
        if not self.source or not self.stocks or not self.may_call(t):
            return False
        q = self.next_queue(t)
        if q:
            return self.look_queue(q, t)
        keys = self.next_batch(t)
        if not keys:
            return False
        self.calls.append(t)
        self.count()
        for k in keys:
            self.stocks[k].asked = t
        got = self.ask(lambda: self.source.quotes(keys), t)
        if got is None:
            return True
        with self.lock:
            fresh = []
            for k, v in got.items():
                if k in self.stocks:
                    fresh += self.update(self.stocks[k], v, t)
            if fresh:
                self.publish(fresh)
        return True

    def ask(self, fn, t):
        """Make one Fyers request. None means it failed and self.problem says why."""
        try:
            got = fn()
        except RateLimited:
            if self.is_free:
                self.pause_until = t + 300
                self.problem = self.source.label + " asked us to slow down. Trying again in 5 minutes."
                return None
            self.limit_hits += 1
            # Fyers blocks the login for the day after more than 3 breaches: stop before that
            if self.limit_hits < 3:
                self.pause_until = t + 90
                self.problem = "Fyers said we asked too often. Slowing down."
            else:
                self.source = self.free()
                self.problem = "Too many Fyers requests today, so prices now come from Yahoo."
        except LoginNeeded:
            self.notice = f"{getattr(self.source, 'label', 'Fyers')} did not accept its token, so prices come from Yahoo."
            self.need_login, self.source = True, self.free()
            self.problem = "Your Fyers login ended, so prices now come from Yahoo."
        except Exception as e:
            self.pause_until = t + 10
            self.problem = f"Could not get prices: {e}"
        else:
            self.problem, self.last_ok = "", t
            return got
        return None

    # ---- sell orders waiting at lower circuit
    def next_queue(self, t):
        """Your watchlist first, then the most traded. A few stocks, every 3 minutes each."""
        if not self.cfg["queue_on"] or not hasattr(self.source, "sell_queue"):
            return None
        low = [s for s in self.stocks.values() if s.at == "L" and not s.out and (s.sym in self.watch or self.cfg["scope"] == "all" and s.cr >= self.cfg["min_cr"])]
        low.sort(key=lambda s: (s.sym not in self.watch, -s.cr))
        for s in low[:4 if self.plan == "standard" else 40]:
            if t - self.depth_at.get(s.key, 0) >= 180:
                return s
        return None

    def look_queue(self, s, t):
        self.calls.append(t)
        self.count()
        self.depth_at[s.key] = t
        n = self.ask(lambda: self.source.sell_queue(s.key), t)
        if n is not None and n > 0:
            s.qask, s.qpeak = n, max(n, s.qpeak)
            if n <= s.qpeak * 0.2:
                with self.lock:
                    a = self.make(s, t, "queue", "queue", f"Lower circuit sell queue down {(1 - n / s.qpeak) * 100:.0f}% from its peak", "up")
                    if a:
                        self.publish([a])
        return True

    # ---- all-time highs: looked up only for stocks already past their 52-week high
    def ath_step(self):
        if not self.ath_todo:
            return
        s = self.ath_todo.popleft()
        y = urllib.parse.quote(s.sym) + ".NS"
        code, raw = fetch(f"{YAHOO}{y}?range=max&interval=1mo")
        if code != 200:
            return
        r = json.loads(raw)["chart"]["result"][0]
        month = self.clock().strftime("%Y-%m")
        old = [h for ts, h in zip(r["timestamp"], r["indicators"]["quote"][0]["high"])
               if h and datetime.fromtimestamp(ts, IST).strftime("%Y-%m") != month]
        if not old:
            return
        with self.lock:
            s.ath = max(old + [s.hi52])
            self.ath_book[s.sym] = [s.ath, self.day]
            self.store.save("ath.json", self.ath_book)
            a = self.check_ath(s, time.time())
            if a:
                a["late"] = self.ath_late.get(s.key, False)
                self.publish([a])

    def check_ath(self, s, t):
        if self.cfg["ath_on"] and s.ath and s.hi > s.ath:
            return self.make(s, t, "high", "ath", f"All-time high, above ₹{fmt(round(s.ath, 2))}", "up")

    def make(self, s, t, kind, tag, text, tone, again=0, late=False):
        """One alert, or None if it already rang today."""
        k = f"{s.key}|{tag}"
        last = self.fired.get(k)
        if last and (not again or t - last < again):
            return None
        self.fired[k] = t
        return {"kind": kind, "tone": tone, "sym": s.sym, "text": text, "lp": s.lp, "chp": round(s.chp, 2),
                "time": self.clock().strftime("%H:%M"), "late": late}

    # ---- one stock
    def update(self, s, v, t):
        lp, pc, vol = num(v.get("lp")), num(v.get("prev_close_price")), num(v.get("volume"))
        if lp <= 0 or pc <= 0 or vol <= 0:
            return []
        tt = num(v.get("tt"))
        if tt and datetime.fromtimestamp(tt, IST).strftime("%Y-%m-%d") != self.day:
            self.stale += 1             # yesterday's price: holiday, or not traded yet today
            return []
        self.stale = 0
        s.lp, s.pc, s.vol = lp, pc, vol
        s.chp = (lp / pc - 1) * 100
        s.op, s.hi, s.lo = num(v.get("open_price")), num(v.get("high_price")) or lp, num(v.get("low_price")) or lp
        s.bid, s.ask = num(v.get("bid")), num(v.get("ask"))
        s.live, s.t = True, t
        if v.get("up"):                 # today's own limits, straight from the exchange feed
            s.m_up, s.m_lo, s.m_pc = v["up"], v.get("dn") or 0.0, pc
        s.qask = v.get("sellq") or 0.0
        s.set_circuits()
        out = self.check(s, t)
        s.hist.append((t, lp))
        while s.hist and s.hist[0][0] < t - self.cfg["fast_min"] * 60:
            s.hist.popleft()
        s.lt, s.lv = t, vol
        return out

    def check(self, s, t):
        c, out = self.cfg, []
        first, s.seen = not s.seen, True
        cl = self.clock()
        # things that happened before we were watching are listed, not rung
        late = first and not self.demo and not self.resumed and cl.hour * 60 + cl.minute >= 565

        def fire(kind, tag, text, tone, again=0):
            a = self.make(s, t, kind, tag, text, tone, again, late)
            if a:
                out.append(a)

        # your own price alerts skip the filters
        for a in list(self.mine):
            if a["sym"] == s.sym and ((a["op"] == ">=" and s.lp >= a["price"]) or (a["op"] == "<=" and s.lp <= a["price"])):
                self.mine.remove(a)
                self.store.save("my_alerts.json", self.mine)
                out.append({"kind": "mine", "tone": "up" if a["op"] == ">=" else "down", "sym": s.sym, "lp": s.lp,
                            "chp": round(s.chp, 2), "time": cl.strftime("%H:%M"), "late": False,
                            "text": f"Your alert: {'above' if a['op'] == '>=' else 'below'} ₹{fmt(a['price'])}"})

        was, s.at = s.at, ""
        if s.up and s.lp >= s.up - 0.001:
            s.at = "U"
        elif s.dn and s.lp <= s.dn + 0.001:
            s.at = "L"
        watched = s.sym in self.watch
        if not watched and (c["scope"] == "watch" or s.lp < c["min_price"] or s.cr < c["min_cr"]):
            return out

        hi, lo = (s.hi / s.pc - 1) * 100, (s.lo / s.pc - 1) * 100
        circuit = False
        if s.up and c["uc_on"]:
            if s.at == "U":
                circuit = True
                fire("uc", "uc", f"Upper circuit ₹{fmt(s.up)}" + (", no sellers" if s.bid > 0 and s.ask == 0 else ""), "up")
            elif s.hi >= s.up - 0.001:
                fire("uc", "uc", f"Touched upper circuit ₹{fmt(s.up)}, now off it", "up")
        if s.dn and c["lc_on"]:
            if s.at == "L":
                circuit = True
                fire("lc", "lc", f"Lower circuit ₹{fmt(s.dn)}" + (", no buyers" if s.ask > 0 and s.bid == 0 else ""), "down")
            elif s.lo <= s.dn + 0.001:
                fire("lc", "lc", f"Touched lower circuit ₹{fmt(s.dn)}, now off it", "down")
        if s.at == "L" and s.qask and c["queue_on"]:
            s.qpeak = max(s.qpeak, s.qask)
            if s.qask <= s.qpeak * 0.2:
                fire("queue", "queue", f"Lower circuit sell queue down {(1 - s.qask / s.qpeak) * 100:.0f}% from its peak", "up")
        if c["open_on"]:
            if was == "U" and not s.at and s.lp < s.up * 0.997:
                fire("open", "openU", "Upper circuit opened, sellers are back", "down", 900)
            if was == "L" and not s.at and s.lp > s.dn * 1.003:
                fire("open", "openL", "Lower circuit opened, buyers are back", "up", 900)
        if c["near_on"] and not s.at:
            if s.up and s.lp >= s.up * (1 - c["near_pct"] / 100):
                fire("near", "nearU", f"{(s.up / s.lp - 1) * 100:.1f}% below upper circuit ₹{fmt(s.up)}", "up")
            if s.dn and s.lp <= s.dn * (1 + c["near_pct"] / 100):
                fire("near", "nearL", f"{(1 - s.dn / s.lp) * 100:.1f}% above lower circuit ₹{fmt(s.dn)}", "down")

        for on, lv, best, sign, word, tone in (("up_on", "up_levels", hi, 1, "Up", "up"), ("down_on", "down_levels", -lo, -1, "Down", "down")):
            hit = [x for x in levels(c[lv]) if best >= x - 1e-9] if c[on] else []
            new = [x for x in hit if f"{s.key}|{word}{x}" not in self.fired]
            if new:                     # one alert for the highest level, not one for each
                for x in new[:-1]:
                    self.fired[f"{s.key}|{word}{x}"] = t
                x = new[-1]
                back = sign * s.chp < x
                fire("move", f"{word}{x}", f"{word} {fmt(x)}%+" + (f" (touched {best:.1f}%, now {s.chp:+.1f}%)" if back else ""), tone)

        if c["fast_on"] and not circuit:
            past = [(a, p) for a, p in s.hist if t - c["fast_min"] * 60 <= a < t]
            if past:
                for pick, word, tone in ((min, "Fast rise", "up"), (max, "Fast fall", "down")):
                    a, p = pick(past, key=lambda x: x[1])
                    m = (s.lp / p - 1) * 100
                    if (m if tone == "up" else -m) >= c["fast_pct"]:
                        fire("fast", word, f"{word}: {m:+.1f}% in {max(1, round((t - a) / 60))} min", tone, 1800)
        if c["vol_on"] and s.avgvol and s.vol >= s.avgvol * c["vol_x"]:
            fire("vol", "vol", f"Volume {s.vol / s.avgvol:.1f}x its 20-day average", "up" if s.chp >= 0 else "down")
        if c["gap_on"] and s.op:
            g = (s.op / s.pc - 1) * 100
            if abs(g) >= c["gap_pct"]:
                fire("gap", "gap", f"Opened with a {g:+.1f}% gap", "up" if g > 0 else "down")
        if c["burst_on"] and s.lv and s.avg10 and 0 < t - s.lt <= 90:
            dv = s.vol - s.lv
            if dv >= s.avg10 * 0.15 and dv * s.lp >= 3e6:
                fire("vol", "burst", f"Volume burst: ₹{dv * s.lp / 1e7:.1f} Cr in {round(t - s.lt)} sec, {dv / s.avg10 * 100:.0f}% of a normal day",
                     "up" if s.lp >= (s.hist[-1][1] if s.hist else s.lp) else "down", 1800)
        # a split or bonus today would make old levels wrong, so leave them out
        if s.last and abs(s.pc / s.last - 1) < 0.02:
            if s.hi52 and s.hi > s.hi52:
                if c["hi52_on"]:
                    fire("high", "hi52", f"New 52-week high, above ₹{fmt(s.hi52)}", "up")
                if c["ath_on"] and not s.ath:
                    seen = self.ath_book.get(s.sym)
                    if seen and seen[1] == self.day:
                        s.ath = seen[0]
                    elif s not in self.ath_todo and f"{s.key}|askath" not in self.fired:
                        self.fired[f"{s.key}|askath"] = t
                        self.ath_late[s.key] = late
                        self.ath_todo.append(s)
            a = self.check_ath(s, t)
            if a:
                a["late"] = late
                out.append(a)
            if c["plh_on"] and s.hipl and s.hi > s.hipl and s.vol > s.avgvol:
                fire("high", "plh", f"New listing crossed its high since listing, ₹{fmt(s.hipl)}, on strong volume", "up")
            if watched or self.ema_all: # across every stock this would be hundreds a day
                for k, e in s.ema.items():
                    if c[f"ema{k}_on"] and s.lo <= e * 1.003:
                        fire("ema", f"ema{k}", f"Came back to its rising {k}-day average, ₹{fmt(e)}", "up")
        return out

    def publish(self, items):
        for a in items:
            a["id"] = (self.feed[-1]["id"] + 1) if self.feed else 1
            self.feed.append(a)
            if self.tg_wants(a):
                self.tg_queue.append(a)
        self.save_day()

    # ---- telegram
    def tg_send(self, text):
        tok, chat = self.secret.get("tg_token"), self.secret.get("tg_chat")
        if not tok or not chat:
            return False
        try:
            code, raw = fetch(f"https://api.telegram.org/bot{tok}/sendMessage",
                             {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})
            self.tg_error = "" if code == 200 else f"Telegram refused the message: {json.loads(raw).get('description', code)}"
        except Exception as e:
            self.tg_error = f"Telegram could not be reached ({type(e).__name__})"   # never log the address: it holds the token
        return not self.tg_error

    def tg_flush(self):
        """Bundle what is waiting, so a busy open is a few messages and not a hundred."""
        items = []
        while self.tg_queue and len(items) < 200:
            items.append(self.tg_queue.popleft())
        if not items or not self.secret.get("tg_token"):
            return
        live, late = [a for a in items if not a["late"]], [a for a in items if a["late"]]
        for i in range(0, len(live), 20):
            self.tg_send("\n".join(
                f"{'🟢' if a['tone'] == 'up' else '🔴'} <b>{tv_link(a['sym'])}</b> ₹{fmt(a['lp'])} ({a['chp']:+.1f}%)\n{html.escape(a['text'])}"
                for a in live[i:i + 20]))
        if late:
            by = {}
            for a in late:
                if a["kind"] in ("uc", "lc", "move"):
                    by.setdefault({"uc": "Upper circuit", "lc": "Lower circuit"}.get(a["kind"], "Big moves"), []).append(a["sym"])
            for name, syms in by.items():
                syms = list(dict.fromkeys(syms))
                more = f" and {len(syms) - 60} more" if len(syms) > 60 else ""
                self.tg_send(f"<b>Before the portal started: {name}</b>\n{html.escape(', '.join(syms[:60]))}{more}")

    # ---- reference files
    def load_reference(self):
        log = {}
        with self.lock:
            sme = self.cfg["sme"]
        code, raw = fetch(MASTER, timeout=90)
        if code != 200:
            raise RuntimeError(f"Fyers stock list did not download (HTTP {code})")
        stocks = parse_master(raw, sme)
        if not stocks:
            raise RuntimeError("Fyers stock list came back empty")
        log["Stocks"] = f"{len(stocks):,} loaded"
        with self.lock:                 # prices can start now, history follows
            old = self.store.load("reference.json", None)
            if old and old.get("v") != 2:
                old = None
            if old:
                apply_reference(stocks, old)
            self.ready = bool(old)
            self.stocks, self.notes, self.ref_day = stocks, log, self.day
            self.screen()
            log["History"] = "downloading from Aryal Screener"
        ref = old if old and old.get("got") == self.day else None
        if not ref:
            try:
                ref = self.download_screener()
                ref["got"] = self.day
                self.store.save("reference.json", ref)
            except Exception as e:
                log["History"] = (f"new copy did not download, using the one from {old['as']}" if old else
                                  f"did not download ({type(e).__name__}), so the quality filter and volume, high and average alerts are off")
                self.screen()
                return
        with self.lock:
            apply_reference(stocks, ref)
            self.ready = True
            self.screen()
        n = sum(1 for s in stocks.values() if s.avgvol)
        log["History"] = f"{n:,} stocks up to {ref['as']}, from Aryal Screener"
        gap = (self.clock().date() - datetime.strptime(ref["as"], "%Y-%m-%d").date()).days
        if gap > 5:
            log["History"] += f". That is {gap} days old: check the screener's nightly update"

    def download_screener(self):
        req = urllib.request.Request(SCREENER, headers={"User-Agent": UA})
        with tempfile.TemporaryFile() as f:
            with urllib.request.urlopen(req, timeout=60) as r:
                while True:
                    part = r.read(1 << 18)
                    if not part:
                        break
                    f.write(part)
            return read_screener(f, int(self.day.replace("-", "")))

    # ---- background loops
    def connect(self):
        s = self.secret
        if s.get("token") and s.get("token_day") == self.clock().strftime("%Y-%m-%d") and self.limit_hits < 3:
            self.source, self.need_login = Fyers(s["app_id"], s["token"]), False
        else:
            self.source, self.need_login = self.free(), True

    def run(self):
        if self.demo:
            self.source, self.need_login = DemoMarket(self), False
        else:
            self.connect()
        threading.Thread(target=self.loop, args=(self.tick, 0.25), daemon=True).start()
        threading.Thread(target=self.loop, args=(self.tg_flush, 5), daemon=True).start()
        if not self.demo:
            threading.Thread(target=self.loop, args=(self.keep_reference, 60), daemon=True).start()
            threading.Thread(target=self.loop, args=(self.ath_step, 1.5), daemon=True).start()

    def loop(self, fn, wait):
        while True:
            try:
                fn()
            except Exception as e:
                self.problem = f"{type(e).__name__}: {e}"
                traceback.print_exc()
                time.sleep(5)
            time.sleep(wait)

    def keep_reference(self):
        t = self.clock()
        if not self.stocks or (self.ref_day != self.day and t.weekday() < 5 and t.hour * 60 + t.minute >= 525):
            self.load_reference()

    def tick(self):
        d = self.day
        with self.lock:
            self.new_day()
        t = self.clock()
        if not self.demo:
            if d != self.day:
                self.connect()
        # nothing but old prices for a while means a holiday: look only now and then
        if self.stale > 1500 and t.hour * 60 + t.minute > 565:
            self.pause_until, self.stale = time.time() + 900, 0
            self.problem = "No trades today yet. The market may be on holiday. Checking again in 15 minutes."
            return
        if self.is_open(t):
            self.step()

    # ---- what the page sees
    def state(self, since):
        with self.lock:
            t = time.time()
            p = PLANS[self.plan]
            live = [s for s in self.stocks.values() if s.live and not s.out]
            ages = sorted(t - s.t for s in live)
            return {
                "demo": self.demo, "open": self.is_open(), "clock": self.clock().strftime("%H:%M:%S"), "day": self.day,
                "need_login": self.need_login, "problem": self.problem, "tg_error": self.tg_error, "notes": self.notes,
                "used": self.used_free if self.is_free else self.used, "cap": p["per_day"],
                "source": "demo" if self.demo else "Yahoo" if self.is_free else "Fyers", "lag": getattr(self.source, "lag", None), "total": len(self.stocks),
                "kept": sum(1 for s in self.stocks.values() if not s.out), "presets": PRESETS,
                "age": round(ages[len(ages) // 2]) if ages else None,
                "cfg": self.cfg, "mine": self.mine, "watch": self.watch,
                "has": {"fyers": bool(self.secret.get("app_id") and self.secret.get("secret")),
                        "telegram": bool(self.secret.get("tg_token") and self.secret.get("tg_chat"))},
                "feed": [a for a in self.feed if a["id"] > since][-1500:],
                "stocks": [[s.sym, round(s.chp, 2), s.lp, s.up, s.dn, s.at, round(s.cr, 2),
                            round(s.vol / s.avgvol, 1) if s.avgvol else 0, s.name] for s in live],
            }

    # ---- what the page can change
    def post(self, path, b):
        if path == "/api/settings":
            new = self.clean(b)
            with self.lock:
                reload_list = new["sme"] != self.cfg["sme"]
                self.cfg = new
                self.store.save("settings.json", new)
                self.screen()
                if reload_list and not self.demo:
                    self.ref_day, self.stocks = "", {}
            return {"ok": True}
        if path == "/api/mine":
            sym, price = str(b.get("sym", "")).upper().strip().replace("NSE:", ""), num(b.get("price"))
            with self.lock:
                if not any(s.sym == sym for s in self.stocks.values()):
                    raise ValueError(f"{sym or 'That'} is not in the stock list. Use the NSE symbol, like TATAPOWER.")
                if price <= 0 or b.get("op") not in (">=", "<="):
                    raise ValueError("Enter a price above zero")
                self.mine.append({"id": int(time.time() * 1000), "sym": sym, "op": b["op"], "price": price})
                self.screen()
                self.store.save("my_alerts.json", self.mine)
            return {"ok": True}
        if path == "/api/preview":
            with self.lock:
                return self.tally(self.clean(b))
        if path == "/api/why":
            sym = str(b.get("sym", "")).upper().strip().replace("NSE:", "").replace("-EQ", "")
            with self.lock:
                hit = [s for s in self.stocks.values() if s.sym == sym]
                if not hit:
                    raise ValueError(f"{sym or 'That'} is not in the stock list")
                s = hit[0]
                q = s.q
                return {"sym": s.sym, "out": s.out, "chosen": self.chosen(s), "facts": [x for x in (
                    f"usual day ₹{q['turn']:,.1f} Cr" if q else "", f"market value ₹{q['mc']:,.0f} Cr" if q.get("mc") else "",
                    f"circuit {fmt(s.band)}%" if s.band else "no fixed circuit" if s.band == 0 else "", *q.get("fl", []), *warnings(q)) if x]}
        if path == "/api/watch":
            want = list(dict.fromkeys(x for x in re.split(r"[,\s]+", str(b.get("symbols", "")).upper().replace("NSE:", "").replace("-EQ", "")) if x))
            with self.lock:
                have = {s.sym for s in self.stocks.values()}
                bad = [x for x in want if x not in have] if have else []
                self.watch = [x for x in want if x not in bad][:100]
                self.store.save("watchlist.json", self.watch)
                self.screen()
            return {"ok": True, "unknown": bad, "saved": len(self.watch)}
        if path == "/api/mine/delete":
            with self.lock:
                self.mine = [a for a in self.mine if a["id"] != b.get("id")]
                self.store.save("my_alerts.json", self.mine)
            return {"ok": True}
        if path == "/api/keys":
            for k in ("app_id", "secret", "redirect", "tg_token", "tg_chat"):
                if str(b.get(k, "")).strip():
                    self.secret[k] = str(b[k]).strip()
            self.store.save("secrets.json", self.secret)
            return {"ok": True}
        if path == "/api/login-url":
            if not all(self.secret.get(k) for k in ("app_id", "secret", "redirect")):
                raise ValueError("Save your Fyers app ID, secret and redirect address first")
            return {"url": login_url(self.secret)}
        if path == "/api/login":
            self.secret["token"] = exchange_code(self.secret, str(b.get("pasted", "")))
            self.secret["token_day"] = self.clock().strftime("%Y-%m-%d")
            self.store.save("secrets.json", self.secret)
            self.problem = ""
            self.connect()
            return {"ok": True}
        if path == "/api/test":
            if not self.tg_send("Test from your market alerts portal. Telegram is working."):
                raise ValueError(self.tg_error or "Save your Telegram bot token and chat ID first")
            return {"ok": True}
        raise KeyError(path)


# ---------------------------------------------------------------- demo prices
class DemoMarket:
    """Made-up stocks that move fast, so every alert can be seen in a minute or two."""

    def __init__(self, engine, n=300, seed=None):
        self.r = random.Random(seed)
        self.e, self.p = engine, {}
        for i in range(n):
            s = Stock(f"NSE:DEMO{i + 1:03d}-EQ", f"DEMO{i + 1:03d}", "Made-up stock")
            pc = round(self.r.uniform(40, 2500), 1)
            s.band, s.avgvol, s.avg10 = self.r.choice([5, 10, 20, 20, 0]), 1e6, 1e6
            s.last, s.hi52 = pc, pc * self.r.uniform(1.02, 1.6)
            s.q = {"turn": 10 ** self.r.uniform(-1, 2.5), "dead": self.r.choice([0] * 9 + [4]), "mc": 10 ** self.r.uniform(2.2, 5), "roe": self.r.uniform(-8, 30),
                   "de": self.r.uniform(0, 3), "sg": self.r.uniform(-25, 40), "fin": False, "fl": self.r.choice([[]] * 11 + [["ESM"]])}
            engine.stocks[s.key] = s
            self.p[s.key] = {"pc": pc, "lp": pc, "hi": pc, "lo": pc, "vol": 2e5, "drift": self.r.gauss(0, .0012), "s": s}
        engine.cfg["plan"] = "prime"
        engine.watch = engine.watch or ["DEMO001", "DEMO002", "DEMO003"]
        engine.ready = True
        engine.screen()
        engine.notes = {"Stocks": f"{n} made-up stocks"}

    def quotes(self, keys):
        out = {}
        for k in keys:
            d = self.p[k]
            if self.r.random() < .002:
                d["drift"] = self.r.choice([-1, 1]) * .012
            s = d["s"]
            s.pc = d["pc"]
            s.set_circuits()
            lp = d["lp"] * (1 + d["drift"] + self.r.gauss(0, .002))
            lp = max(s.dn or d["pc"] * .7, min(s.up or d["pc"] * 1.3, round(lp, 2)))
            d["drift"] *= .99
            d.update(lp=lp, hi=max(d["hi"], lp), lo=min(d["lo"], lp), vol=d["vol"] + abs(self.r.gauss(0, 3e4)))
            out[k] = {"lp": lp, "prev_close_price": d["pc"], "volume": d["vol"], "open_price": d["pc"], "high_price": d["hi"],
                      "low_price": d["lo"], "bid": 0 if lp == s.dn else lp, "ask": 0 if lp == s.up else lp}
        return out


# ---------------------------------------------------------------- web server
def make_handler(engine, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, kind="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") not in hosts:
                return self.send(403, {"error": "local use only"})
            u = urllib.parse.urlparse(self.path)
            if u.path == "/":
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html")
            if u.path == "/api/state":
                q = urllib.parse.parse_qs(u.query)
                return self.send(200, engine.state(int(num((q.get("since") or [0])[0]))))
            self.send(404, {"error": "not found"})

        def do_POST(self):
            # the custom header stops other websites from posting here
            if self.headers.get("Host") not in hosts or self.headers.get("X-Portal") != "1":
                return self.send(403, {"error": "local use only"})
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 100000)
                self.send(200, engine.post(self.path, json.loads(self.rfile.read(n) or b"{}")))
            except KeyError:
                self.send(404, {"error": "not found"})
            except ValueError as e:
                self.send(400, {"error": str(e)})
            except Exception as e:
                self.send(500, {"error": f"{type(e).__name__}: could not finish that"})

    return H


def main():
    demo = "--demo" in sys.argv
    engine = Engine(Store(os.path.join(HERE, "data_demo" if demo else "data")), demo)
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(engine, PORT))
    except OSError:
        print("The portal is already running. Opening it.")
        webbrowser.open(f"http://localhost:{PORT}")
        return
    engine.run()
    print(f"\n  Market alerts portal{' (demo)' if demo else ''}: http://localhost:{PORT}\n  Keep this window open. Close it to stop.\n")
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://localhost:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
