"""NSE paperwork: filings, surveillance flags, price bands, results dates, IPO lock-ins, draft prospectuses."""
import csv
import html
import io
import json
import os
import re
from datetime import date, datetime, timedelta

from web import A, N, get, get_json

TAGS = [  # first match wins; anything else is routine paperwork and stays hidden
    ("Call transcript", r"transcript"), ("Results", r"financial result|unaudited|audited .*result|quarterly result"),
    ("Order win", r"bagging|receiving of order|awarding of order|letter of award|\bLOA\b|work order|purchase order|order(s)? (win|worth|received|from)|receipt of order|awarded"),
    ("Fund raising", r"fund rais|preferential|qualified institution|\bQIP\b|rights issue|raising of fund|warrants"),
    ("Deal", r"acqui|amalgam|merger|demerger|slump sale|divest|joint venture|scheme of arrangement"),
    ("Insider or stake", r"insider|regulation 29|regulation 31|\bSAST\b|pledge|substantial acquisition|open offer|buy ?back"),
    ("Credit rating", r"credit rating|rating"), ("Presentation", r"investor presentation"),
    ("Dividend, bonus, split", r"dividend|bonus|stock split|sub-?division"),
    ("Capacity or product", r"capacity|commence|commercial production|new product|launch|USFDA|approval from|patent"),
    ("Management change", r"resignation|appointment|change in (director|management|auditor)|cessation"),
    ("Trouble", r"default|insolvency|fraud|penalt|show cause|search (and|&) seizure|raid|fire |strike|litigation")]
TAGS = [(n, re.compile(p, re.I)) for n, p in TAGS]


ROUTINE = re.compile(r"trading window|monitoring agency|newspaper|loss of share|duplicate share|certificate under|regulation 74|investor complaint|reg(ulation)?\.? ?(7|29|31)\(|schedule of (analyst|investor)|audio recording|grievance", re.I)


def tag(desc, text):
    if ROUTINE.search(desc) or ROUTINE.search(text[:260]):
        return None
    for n, p in TAGS:
        if p.search(desc):
            return n
    for n, p in TAGS[:9]:
        if p.search(text[:260]):
            return n
    return None


def filings(path, today, keep=120):
    """{symbol: [[date time, tag, headline, link], ...]} newest first."""
    book = {"done": [], "by": {}}
    if os.path.exists(path):
        with open(path) as fh:
            book = json.load(fh)
    book["by"] = {s: [r for r in v if not ROUTINE.search(r[2])] for s, v in book["by"].items()}
    seen = {(s, r[0], r[3]) for s, v in book["by"].items() for r in v}
    fails = 0
    for back in range(keep, -1, -1):
        d = today - timedelta(days=back)
        k = d.isoformat()
        if k in book["done"] and back > 2 or (d.weekday() == 6 and back > 2):
            continue
        n = 0
        for idx in ("equities", "sme"):
            x = get_json(f"{N}/api/corporate-announcements?index={idx}&from_date={d:%d-%m-%Y}&to_date={d:%d-%m-%Y}", N + "/companies-listing/corporate-filings-announcements")
            if x is None:
                fails += 1
                continue
            for q in x if isinstance(x, list) else x.get("data", []):
                s, desc, text = q.get("symbol"), str(q.get("desc") or ""), re.sub(r"\s+", " ", str(q.get("attchmntText") or "")).strip()
                t = tag(desc, text)
                try:
                    at = datetime.strptime(q.get("an_dt") or "", "%d-%b-%Y %H:%M:%S").strftime("%Y-%m-%d %H:%M")
                except ValueError:
                    continue
                link = (q.get("attchmntFile") or "").replace(A + "/corporate/", "~")
                if not (s and t) or (s, at, link) in seen:
                    continue
                seen.add((s, at, link))
                head = re.sub(r"^.{0,90}?has informed the Exchange (about|regarding|that)?\s*", "", text, flags=re.I)[:170] or desc
                book["by"].setdefault(s, []).append([at, t, head, link])
                n += 1
        if fails > 8:
            print("::warning::NSE filings are not loading; keeping what we have")
            break
        if n or d.weekday() > 4:
            book["done"] = sorted(set(book["done"]) | {k})[-200:]
    floor = (today - timedelta(days=keep)).isoformat()
    book["by"] = {s: sorted((r for r in v if r[0] >= floor), reverse=True)[:40] for s, v in book["by"].items()}
    book["by"] = {s: v for s, v in book["by"].items() if v}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(book, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"filings: {sum(map(len, book['by'].values()))} that matter, for {len(book['by'])} companies")
    return book["by"]


def flags(old, today):
    """{symbol: {"ESM": stage, "Long-term ASM": stage, ...}} from NSE's surveillance file."""
    for back in range(8):
        d = today - timedelta(days=back)
        if d.weekday() > 4:
            continue
        t = get(f"{A}/content/cm/REG1_IND{d:%d%m%y}.csv")
        if not t or "GSM" not in t[:400]:
            continue
        r = list(csv.reader(io.StringIO(t), skipinitialspace=True))
        find = lambda *w: next((i for i, c in enumerate(r[0]) if all(z in c.lower() for z in w)), None)
        cols = [(find("long term asm"), "Long-term ASM"), (find("short term asm"), "Short-term ASM"), (find("gsm"), "GSM"), (find("esm"), "ESM"), (find("insolvency"), "Insolvency"), (find("default"), "Default"), (find("total pledge"), "High pledge")]
        by = {}
        for q in r[1:]:
            if len(q) < 20:
                continue
            f = {n: q[i].strip() for i, n in cols if i is not None and i < len(q) and q[i].strip() not in ("", "100", "NA")}
            if f:
                by[q[1].strip()] = f
        if len(by) > 50:
            print(f"surveillance: {len(by)} flagged, {sum('ESM' in v for v in by.values())} in ESM, sample {[(s, v['ESM']) for s, v in by.items() if 'ESM' in v][:4]}")
            return {"d": d.isoformat(), "by": by}
    print("::warning::surveillance file did not load")
    return old or {"d": None, "by": {}}


def bands(old, today):
    for back in range(8):
        d = today - timedelta(days=back)
        t = get(f"{A}/content/equities/sec_list_{d:%d%m%Y}.csv") if d.weekday() < 5 else None
        if t and "Band" in t[:200]:
            out = {}
            for q in list(csv.reader(io.StringIO(t), skipinitialspace=True))[1:]:
                m = re.match(r"\d+", q[3]) if len(q) > 3 else None
                if m:
                    out[q[0].strip()] = int(m[0])
            return out
    return old or {}


def events(today):
    """{symbol: next results date}"""
    x = get_json(f"{N}/api/event-calendar?index=equities&from_date={today:%d-%m-%Y}&to_date={today + timedelta(days=45):%d-%m-%Y}", N + "/companies-listing/corporate-filings-event-calendar")
    out = {}
    for q in x or []:
        try:
            d = datetime.strptime(q["date"], "%d-%b-%Y").strftime("%Y-%m-%d")
        except (KeyError, ValueError):
            continue
        if "result" in (str(q.get("purpose")) + str(q.get("bm_desc"))).lower() and d >= today.isoformat():
            out[q["symbol"]] = min(d, out.get(q["symbol"], "9"))
    return out


def add_months(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    for day in range(d.day, 27, -1):
        try:
            return date(y, m, day)
        except ValueError:
            pass
    return date(y, m, min(d.day, 28))


UNIT = {"cr": 1e7, "mi": 1e6, "la": 1e5, "bi": 1e9}


def read_size(text, price):
    """(shares in the whole issue, shares given to anchors) from NSE's sentence about the issue. Either can be None."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))
    num = lambda s: float(s.replace(",", "").rstrip("."))
    anchor, total = None, 0
    m = re.search(r"anchor[^()]{0,60}?(\d[\d,]{4,})", text, re.I)
    if m:
        anchor = int(num(m[1]))
    main = re.sub(r"\([^()]*anchor[^()]*\)", " ", text, flags=re.I)
    for m in re.finditer(r"(?:Rs\.?|INR|₹)\s*(\d[\d,.]*)\s*(crore|cr\b|million|mn\b|lakh|lac|billion)|(\d[\d,]{4,})\s*(?:fully paid[- ]up )?(?:equity )?shares", main, re.I):
        if m[1] and price:
            total += num(m[1]) * UNIT.get(m[2].lower()[:2], 1e6) / price
        elif m[3]:
            total += num(m[3])
    if not (price and 3e7 <= total * price <= 6e11):
        total = None
    if anchor and total and anchor > .5 * total:
        anchor = None
    return int(total) if total else None, anchor


def issue_shares(book, known, today, most=70):
    """{symbol: [issue shares, anchor shares]} from NSE's issue page, for IPOs whose anchor dates are still near."""
    n = 0
    known = {s: v for s, v in known.items() if isinstance(v, list)}
    for r in book.get("ipos", []):
        s = r.get("sym")
        if not s or r["type"] == "I" or s in known or r["close"] < (today - timedelta(days=95)).isoformat() or r["close"] >= today.isoformat() or n >= most:
            continue
        n += 1
        x = get_json(f"{N}/api/ipo-detail?symbol={s}&series={'SME' if r['type'] == 'S' else 'EQ'}", N + "/market-data/all-upcoming-issues-ipo")
        info = ((x or {}).get("issueInfo") or {}).get("dataList") or []
        got = read_size(" ".join(str(q.get("value")) for q in info if re.search(r"issue size", str(q.get("title")), re.I)), r.get("hi"))
        if any(got):
            known[s] = list(got)
    print(f"issue sizes: looked up {n}, know {len(known)}, {sum(1 for v in known.values() if v[1])} with the exact anchor count")
    return known


def lockins(book, px, stats, today, sizes=None):
    """Dates follow SEBI's rules from the allotment date. Share counts are only an upper estimate for anchors."""
    c = px["Close"]
    up, past = [], []
    for r in book.get("ipos", []):
        s = r.get("sym")
        if r["type"] == "I" or not s or s not in c.columns:
            continue
        al = date.fromisoformat(r["allot"]) if r.get("allot") else None
        if not al:
            al = date.fromisoformat(r["close"]) + timedelta(days=1)
            while al.weekday() > 4:
                al += timedelta(days=1)
        whole, anchor = (sizes or {}).get(s) or (None, None)
        shares = whole or (r["size"] * 1e7 / r["hi"] if r.get("size") and r.get("hi") else None)
        f = stats.get(s, {}).get("sf") or 1
        half = (anchor / 2 if anchor else shares * .15 if shares else 0) * f
        plan = [("Anchor, first half", al + timedelta(days=30), half), ("Anchor, second half", al + timedelta(days=90), half),
                ("Pre-IPO holders", add_months(al, 6 if r["type"] == "M" else 12), None)]
        if r["type"] == "M":
            plan.append(("Promoters' 20%", add_months(al, 18), None))
        p = c[s].dropna()
        for who, d, part in plan:
            k = {"s": s, "n": r["name"], "who": who, "d": d.isoformat(), "ip": round(r["hi"] / f, 2) if r.get("hi") else None, "t": r["type"]}
            n = part or None
            vol = stats.get(s, {}).get("av")
            if n:
                k["sh"], k["x"] = round(n), bool(anchor)
                if vol:
                    k["dv"] = round(n / vol, 1)
                so = stats.get(s, {}).get("so")
                if so:
                    k["pct"] = round(n / so * 100, 1)
            if d >= today:
                if d <= today + timedelta(days=75):
                    up.append(k)
            else:
                after = p[p.index >= d.isoformat()]
                before = p[p.index < d.isoformat()]
                if len(after) and len(before):
                    k["d1"] = round((after.iloc[0] / before.iloc[-1] - 1) * 100, 1)
                    if len(after) > 5:
                        k["w1"] = round((after.iloc[5] / before.iloc[-1] - 1) * 100, 1)
                    past.append(k)
    return {"next": sorted(up, key=lambda k: k["d"]), "past": sorted(past, key=lambda k: k["d"], reverse=True)[:250]}


def drafts(old):
    """Draft prospectuses filed with SEBI."""
    t = get("https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=10")
    out = []
    for m in re.finditer(r"<tr[^>]*>\s*<td>\s*([A-Z][a-z]{2} \d{1,2}, \d{4})\s*</td>\s*<td>.*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", t or "", re.S):
        nm = re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", "", m[3]))).strip()
        out.append({"d": datetime.strptime(m[1], "%b %d, %Y").strftime("%Y-%m-%d"), "n": nm[:110], "u": m[2]})
    print(f"draft prospectuses: {len(out)} on SEBI's first page")
    seen, res = set(), []
    for r in out + (old or []):
        if r["u"] not in seen and r["u"].startswith("https://www.sebi.gov.in/"):
            seen.add(r["u"])
            res.append(r)
    return sorted(res, key=lambda r: r["d"], reverse=True)[:150]
