"""Company numbers from Yahoo, refreshed a slice at a time so the free source is not overloaded.
Rs crore throughout. Kept in docs/data/fund.json between runs."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import logging

import yfinance as yf

logging.getLogger("yfinance").setLevel(logging.CRITICAL)

CR = 1e7


def pick(df, *names):
    for n in names:
        if df is not None and n in df.index:
            return df.loc[n]
    return None


def table(df, spec, k, div=CR):
    """[[period, a, b, ...], ...] oldest first; missing numbers stay None."""
    if df is None or not len(df.columns):
        return []
    cols = sorted(df.columns)[-k:]
    out = []
    for c in cols:
        r = [str(c)[:10]]
        for names in spec:
            s = pick(df, *names)
            v = s.get(c) if s is not None else None
            r.append(round(float(v) / (1 if names[0].endswith("EPS") else div), 2) if v is not None and v == v else None)
        if any(x is not None for x in r[1:]):
            out.append(r)
    return out


INC = [("Total Revenue", "Operating Revenue"), ("EBITDA", "Normalized EBITDA"), ("Net Income Common Stockholders", "Net Income"), ("Diluted EPS", "Basic EPS")]
BAL = [("Stockholders Equity", "Common Stock Equity"), ("Total Debt",), ("Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"), ("Total Assets",), ("Current Liabilities",)]
CF = [("Operating Cash Flow",), ("Capital Expenditure",), ("Free Cash Flow",)]


def one(ticker):
    t = yf.Ticker(ticker)
    i = t.info or {}
    if not i.get("marketCap") and not i.get("longBusinessSummary"):
        return None
    g = lambda k, m=1, d=2: round(i[k] * m, d) if isinstance(i.get(k), (int, float)) and i[k] == i[k] and abs(i[k]) < 1e15 else None
    out = {"mc": g("marketCap", 1 / CR, 0), "pe": g("trailingPE", 1, 1), "pb": g("priceToBook", 1, 1), "roe": g("returnOnEquity", 100, 1), "de": g("debtToEquity", .01), "opm": g("operatingMargins", 100, 1),
           "npm": g("profitMargins", 100, 1), "dy": g("dividendYield"), "ins": g("heldPercentInsiders", 100, 1), "inst": g("heldPercentInstitutions", 100, 1), "sh": g("sharesOutstanding", 1, 0),
           "ind": i.get("industry") or "", "about": (i.get("longBusinessSummary") or "")[:900], "web": i.get("website") or ""}
    out["q"] = table(t.quarterly_income_stmt, INC, 6)
    out["y"] = table(t.income_stmt, INC, 5)
    inc = t.income_stmt
    bs = t.balance_sheet
    out["b"] = table(bs, BAL, 4)
    out["c"] = table(t.cashflow, CF, 4)
    e = pick(inc, "EBIT", "Operating Income")
    a, l = pick(bs, "Total Assets"), pick(bs, "Current Liabilities")
    if e is not None and a is not None and l is not None:
        k = max(a.index)
        if k in e.index and k in l.index and a[k] - l[k] > 0 and e[k] == e[k]:
            out["roce"] = round(float(e[k] / (a[k] - l[k]) * 100), 1)
    q = out["q"]
    if q:
        last = q[-1]
        yr = next((r for r in q if 350 <= (date.fromisoformat(last[0]) - date.fromisoformat(r[0])).days <= 380), None)
        if yr:
            gr = lambda j: round((last[j] / yr[j] - 1) * 100, 1) if last[j] is not None and yr[j] and yr[j] > 0 else None
            out["sg"], out["pg"], out["qe"] = gr(1), gr(3), last[0]
    return out


def forget_login():
    """Yahoo sometimes stops accepting its own session key; dropping it makes yfinance ask for a new one."""
    try:
        from yfinance.data import YfData
        d = YfData()
        d._crumb = d._cookie = None
    except Exception as e:
        print("could not reset the Yahoo session:", repr(e)[:80])


def refresh(path, stocks, order, results, budget=900, workers=3):
    """order = symbols by importance; results = {symbol: date of its latest results filing}."""
    book = {}
    if os.path.exists(path):
        with open(path) as fh:
            book = json.load(fh)
    book = {s: b for s, b in book.items() if b.get("mc") or b.get("about")}
    today = date.today().isoformat()

    def due(s):
        b = book.get(s)
        if not b:
            return (0, "")
        fresh_results = results.get(s, "") > b["at"] or (results.get(s, "") >= b["at"][:8] + "01" and b.get("qe", "9") < results.get(s, "")[:5] and b["at"] < today)
        return (1 if fresh_results else 2, b["at"])

    todo = sorted((s for s in order if book.get(s, {}).get("at", "") < today), key=lambda s: (due(s)[0], due(s)[1] if due(s)[0] else "", ))
    end, done, bad, wait, pauses, empty = time.time() + budget, 0, 0, 0, 0, 0

    def job(s):
        nonlocal done, bad, wait, pauses, empty
        while time.time() < min(wait, end):
            time.sleep(3)
        if time.time() > end or bad > 60 or pauses > 9:
            return
        try:
            r = one(stocks[s]["y"])
            bad = 0
        except Exception as e:
            if "Rate" in type(e).__name__ or "Too Many" in str(e):       # Yahoo asks for a break: everyone waits
                if time.time() > wait:
                    wait, pauses = time.time() + 90, pauses + 1
                return
            bad += 1
            if bad in (1, 10, 60):
                print("company numbers:", s, repr(e)[:120])
            time.sleep(1.5)
            return
        if r:
            empty = 0
            r["at"] = today
            book[s] = r
            done += 1
        else:                       # an empty answer is usually Yahoo refusing, not a missing company
            empty += 1
            if empty >= 12 and time.time() > wait:
                empty, wait, pauses = 0, time.time() + 60, pauses + 1
                forget_login()

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(job, todo))
    print(f"company numbers: {done} refreshed, {sum(1 for b in book.values() if b.get('mc'))} on file of {len(order)}")
    with open(path, "w") as fh:
        json.dump(book, fh, separators=(",", ":"))
    return book
