"""Free data, no keys: NSE stock lists (main board + SME), NSE index lists, Yahoo daily prices."""
import io
import json
import os
import time

import pandas as pd
import yfinance as yf

from web import A, ROOT, get

DATA = os.path.join(ROOT, "data")
KEYS = ("Open", "High", "Low", "Close", "Volume")
SEG = {"Large cap": "ind_nifty100list.csv", "Mid cap": "ind_niftymidcap150list.csv", "Small cap": "ind_niftysmallcap250list.csv", "Micro cap": "ind_niftymicrocap250_list.csv"}
MACRO = {"Nifty 50": "^NSEI", "Nifty 500": "^CRSLDX", "Nifty Bank": "^NSEBANK", "S&P 500": "^GSPC", "Crude oil (Brent, $)": "BZ=F",
         "Rupees per dollar": "INR=X", "US 10-year yield (%)": "^TNX", "Dollar index": "DX-Y.NYB", "Gold ($)": "GC=F", "India VIX": "^INDIAVIX"}
SPLITS = {}          # {symbol: [[date, shares now per old share], ...]}, bonus issues included


def saved(name, value=None):
    """Fresh copies go to state/ (kept between runs); data/ holds the starting copies."""
    p = os.path.join(ROOT, "state", name)
    if value is None and not os.path.exists(p):
        p = os.path.join(DATA, name)
    if value is not None:
        with open(p, "w") as fh:
            json.dump(value, fh, indent=0, sort_keys=True)
        return value
    if os.path.exists(p):
        with open(p) as fh:
            return json.load(fh)
    return {}


def table(text):
    d = pd.read_csv(io.StringIO(text), skipinitialspace=True)
    d.columns = [c.strip().upper().replace("_", " ") for c in d.columns]
    return d.apply(lambda s: s if pd.api.types.is_numeric_dtype(s) else s.astype(str).str.strip())


def universe():
    """{symbol: {n: name, l: listing date, b: M main board / S SME, y: Yahoo ticker}}"""
    out = {}
    for url, board in ((f"{A}/content/equities/EQUITY_L.csv", "M"), (f"{A}/emerge/corporates/content/SME_EQUITY_L.csv", "S")):
        t = get(url)
        if not t:
            print("::warning::list did not load:", url)
            continue
        d = table(t)
        nm = next(c for c in d.columns if "NAME" in c)
        dt = next((c for c in d.columns if "LISTING" in c), None)
        if board == "M":
            d = d[d["SERIES"].isin(["EQ", "BE", "BZ"])]
        when = pd.to_datetime(d[dt], format="mixed", dayfirst=True, errors="coerce") if dt else [pd.NaT] * len(d)
        n0 = len(out)
        for s, n, w in zip(d["SYMBOL"], d[nm], when):
            if isinstance(s, str) and s not in out:
                out[s] = {"n": str(n), "l": w.strftime("%Y-%m-%d") if w == w else None, "b": board, "y": s + (".NS" if board == "M" else "-SM.NS")}
        print(f"{'Main board' if board == 'M' else 'SME'}: {len(out) - n0} stocks")
    if len(out) > 1000:
        return saved("stocks_list.json", out)
    return saved("stocks_list.json") or {s: {"n": n, "l": None, "b": "M", "y": s + ".NS"} for s, n in saved("universe.json").items()}


def index_lists():
    ind, seg = {}, {}
    for f in ("ind_niftytotalmarket_list.csv", "ind_nifty500list.csv", *SEG.values()):
        t = get("https://niftyindices.com/IndexConstituent/" + f)
        if not t or "Symbol" not in t[:300]:
            continue
        d = table(t)
        ind.update({s: i for s, i in zip(d["SYMBOL"], d["INDUSTRY"])})
        for k, v in SEG.items():
            if v == f:
                seg[k] = list(d["SYMBOL"])
    old = saved("nse_lists.json")
    if len(ind) > 500 and len(seg) == 4:
        saved("nse_lists.json", {"industries": ind, "segments": seg})
        return ind, seg
    return ind or old.get("industries", {}), seg if len(seg) == 4 else old.get("segments", {})


def by_day(d):
    ix = pd.to_datetime(d.index)
    if ix.tz is not None:
        ix = ix.tz_convert("Asia/Kolkata").tz_localize(None)
    d = d.copy()
    d.index = ix.normalize()
    return d.groupby(level=0).last().sort_index()


def pull(tick, period, chunk):
    """tick = {yahoo ticker: symbol}. Split-adjusted, not dividend-adjusted, like most charting sites."""
    parts = {k: [] for k in KEYS}
    t = list(tick)
    for i in range(0, len(t), chunk):
        d = None
        for a in range(3):
            try:
                d = yf.download(t[i:i + chunk], period=period, interval="1d", auto_adjust=False, group_by="column", threads=True, progress=False, actions=True)
                break
            except Exception as e:
                print("retry", repr(e)[:120])
                time.sleep(6 * (a + 1))
        if d is None or d.empty:
            continue
        for k in KEYS:
            z = by_day(d[k])
            z.columns = [tick[c] for c in z.columns]
            parts[k].append(z.dropna(axis=1, how="all"))
        if "Stock Splits" in d.columns.get_level_values(0):
            z = d["Stock Splits"]
            for col in z.columns:
                q = z[col][z[col].fillna(0) > 0]
                if len(q):
                    SPLITS[tick[col]] = [[f"{i:%Y-%m-%d}", float(v)] for i, v in q.items()]
        time.sleep(1)
    return {k: (pd.concat(v, axis=1) if v else pd.DataFrame()) for k, v in parts.items()}


def prices(stocks, period="5y"):
    tick = {v["y"]: s for s, v in stocks.items()}
    px = pull(tick, period, 120)
    for a in range(2):
        have = set(px["Close"].columns)
        miss = {y: s for y, s in tick.items() if s not in have}
        print(f"prices: {len(have)} of {len(tick)} stocks")
        if len(miss) < .04 * len(tick) or not miss:
            break
        time.sleep(40)
        more = pull(miss, period, 60)
        px = {k: pd.concat([px[k], more[k]], axis=1) if len(more[k]) else px[k] for k in px}
    px = {k: v.loc[:, ~v.columns.duplicated()].sort_index() for k, v in px.items()}
    c = px["Close"]
    ok = c.index[(c.notna().sum(axis=1) > .4 * c.iloc[-60:].notna().sum(axis=1).median() * .3) & (c.index.dayofweek < 7)]
    cols = [s for s in c.columns if all(s in px[k].columns for k in KEYS)]
    px = {k: v.reindex(index=ok, columns=cols) for k, v in px.items()}
    # one stray bad tick (zero or missing low) should not break a chart
    px["Low"] = px["Low"].where(px["Low"] > 0)
    hole = px["Close"].isna() | px["Low"].isna()
    return {k: v.mask(hole) for k, v in px.items()}


COL = {"Open": "OPEN PRICE", "High": "HIGH PRICE", "Low": "LOW PRICE", "Close": "CLOSE PRICE", "Volume": "TTL TRD QNTY"}
SERIES = ["EQ", "BE", "BZ", "SM", "ST", "SZ"]


def nse_day(d):
    """NSE's official file for one session, or None (holiday, not out yet)."""
    t = get(f"{A}/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv")
    if not t or "CLOSE_PRICE" not in t[:400]:
        return None
    b = table(t)
    if pd.to_datetime(b["DATE1"].iloc[0], format="%d-%b-%Y") != d:        # NSE repeats the last file on holidays
        return None
    b = b[b["SERIES"].isin(SERIES)].drop_duplicates("SYMBOL").set_index("SYMBOL")
    return b[list(COL.values())].apply(pd.to_numeric, errors="coerce")


def nse_history(px, stocks, today):
    """Yahoo has almost no history for SME stocks and some recent listings. Build it from NSE's daily files (about 13 months)."""
    floor = f"{today - pd.Timedelta(days=400):%Y-%m-%d}"
    want = [s for s in px["Close"].columns if stocks[s]["b"] == "S" or (stocks[s].get("l") or "") >= floor]
    book = saved("nse_history.json") or {"days": [], "r": {}}
    got = 0
    for d in pd.bdate_range(floor, today):
        k = f"{d:%Y-%m-%d}"
        if k in book["days"]:
            continue
        b = nse_day(d)
        if b is None:
            if (today - d).days > 4:
                book["days"].append(k)
            continue
        for s in b.index.intersection(want):
            book["r"].setdefault(s, {})[k] = [None if v != v else float(v) for v in b.loc[s]]
        book["days"].append(k)
        got += 1
    book["days"] = [k for k in book["days"] if k >= floor]
    book["r"] = {s: {k: v for k, v in r.items() if k >= floor} for s, r in book["r"].items() if s in stocks}
    saved("nse_history.json", book)
    new = {k: {} for k in COL}
    split = 0
    for s in want:
        r = {k: v for k, v in book["r"].get(s, {}).items() if k >= (stocks[s].get("l") or "") and None not in v[:4]}
        if len(r) < 3 or px["Close"][s].reindex(pd.to_datetime(list(r))).notna().sum() > .7 * len(r):
            continue
        z = pd.DataFrame.from_dict(r, orient="index", columns=list(COL)).sort_index()
        z.index = pd.to_datetime(z.index)
        # these files are not adjusted. Daily limits are 20% at most, so a bigger drop after listing is a split or bonus.
        q = (z["Close"] / z["Close"].shift(1)).iloc[1:]
        for d, v in q[q < .74].items():
            f = min((1 / 10, 1 / 5, 1 / 4, 1 / 3, 2 / 5, 1 / 2, 3 / 5, 2 / 3), key=lambda c: abs(v / c - 1))
            old = z.index < d
            z.loc[old, ["Open", "High", "Low", "Close"]] *= f
            z.loc[old, "Volume"] /= f
            SPLITS.setdefault(s, []).append([f"{d:%Y-%m-%d}", 1 / f])
            split += 1
        for k in COL:
            new[k][s] = z[k]
    n = len(new["Close"])
    if n:
        for k in COL:
            f = pd.DataFrame(new[k]).reindex(px[k].index)
            px[k] = px[k].drop(columns=list(new[k])).join(f)[px[k].columns]
    print(f"NSE files read: {got}. History rebuilt for {n} stocks, {split} splits or bonuses found")
    return px


def fill_from_nse(px, today):
    """Yahoo can be late with the newest session. NSE's own daily file fills the gaps for the last few sessions."""
    usual = px["Close"].iloc[-40:-6].notna().sum(axis=1).median()
    for back in range(8, -1, -1):
        d = today - pd.Timedelta(days=back)
        if d.dayofweek > 4:
            continue
        have = px["Close"].loc[d].notna().sum() if d in px["Close"].index else 0
        if have >= .985 * usual:
            continue
        b = nse_day(d)
        if b is None:
            print(f"{d:%d %b}: {have} of about {usual:.0f} stocks; no NSE file")
            continue
        for k, c in COL.items():
            f = px[k]
            if d not in f.index:
                f = f.reindex(f.index.append(pd.DatetimeIndex([d])).sort_values())
            v = pd.to_numeric(b[c], errors="coerce").reindex(f.columns)
            f.loc[d] = f.loc[d].where(f.loc[d].notna(), v)
            px[k] = f
        print(f"{d:%d %b}: {have} stocks from Yahoo, {px['Close'].loc[d].notna().sum()} after NSE's file")
    c = px["Close"]
    while len(c) > 300 and c.iloc[-1].notna().sum() < .85 * usual:                # never build on half a day
        print(f"::warning::{c.index[-1]:%d %b} is only partly loaded, so it is left out for now")
        px = {k: v.iloc[:-1] for k, v in px.items()}
        c = px["Close"]
    return px


def macro():
    out = {}
    for n, t in MACRO.items():
        try:
            d = yf.download(t, period="15y" if n in ("Nifty 50", "S&P 500") else "5y", interval="1d", auto_adjust=False, progress=False)
            c = d["Close"]
            c = by_day((c.iloc[:, 0] if isinstance(c, pd.DataFrame) else c).to_frame()).iloc[:, 0].dropna()
            if len(c) > 200:
                out[n] = c
        except Exception as e:
            print("macro", n, repr(e)[:100])
    return out
