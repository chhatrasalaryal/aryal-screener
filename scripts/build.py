"""Build everything the site shows.   python scripts/build.py [--sample]"""
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import fund
import groups
import screens
from web import ROOT

SAMPLE = "--sample" in sys.argv
OUT = os.path.join(ROOT, "docs", "data")
STATE = os.path.join(ROOT, "state")          # carried from run to run on the gh-pages branch
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(IST)
T0 = time.time()


def say(*a):
    print(f"[{time.time() - T0:5.0f}s]", *a, flush=True)


def clean(v):
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if v != v or abs(v) == np.inf else float(v)
    return v


def save(name, v):
    p = os.path.join(OUT, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(clean(v), fh, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def state(name, v=None):
    p = os.path.join(STATE, name)
    if v is not None:
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(clean(v), fh, separators=(",", ":"), ensure_ascii=False)
        return v
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def soft(name, fn, fallback):
    try:
        v = fn()
        return fallback if v is None else v
    except Exception as e:
        print(f"::warning::{name} failed: {e!r}")
        return fallback


def pct(s, d=0):
    return round(float(s) * 100, d) if s == s else None


def two_weeks(C):
    """Weekly count of new one-year closing highs minus lows, and each day's colour pair of finished weeks."""
    w = C.resample("W-FRI").last()
    w = w[C.notna().any(axis=1).resample("W-FRI").max().fillna(False).astype(bool)]
    hi = (w >= w.rolling(52, min_periods=52).max()).sum(axis=1)
    lo = (w <= w.rolling(52, min_periods=52).min()).sum(axis=1)
    net = (hi - lo).iloc[52:]
    last = C.index[-1]
    open_week = net.index[-1] > last                 # the current week is still forming
    done = net[:-1] if open_week else net
    col = {}
    for d in C.index:
        z = done[done.index <= d].iloc[-2:]
        col[d] = None if len(z) < 2 else "GG" if (z > 0).all() else "RR" if (z <= 0).all() else "MX"
    rows = [[f"{d:%Y-%m-%d}", int(hi[d]), int(lo[d]), int(net[d])] for d in net.index[-104:]]
    return {"weeks": rows, "forming": bool(open_week), "two": col[last]}, pd.Series(col)


def line(s, n=520, step=1, d=2):
    s = s.dropna().iloc[-n:]
    s = s.iloc[::-1].iloc[::step].iloc[::-1]
    return [[f"{i:%Y-%m-%d}", round(float(v), d)] for i, v in s.items()]


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(STATE, exist_ok=True)
    today = NOW.date()
    if SAMPLE:
        import sample
        stocks, ind, seg, px, mac = sample.make()
        splits = {}
    else:
        import fetch
        stocks = fetch.universe()
        ind, seg = fetch.index_lists()
        say("downloading prices for", len(stocks), "stocks")
        px, mac = fetch.prices(stocks), fetch.macro()
        if px["Close"].index[-1].date() == today and NOW.hour * 60 + NOW.minute < 15 * 60 + 45:
            px = {k: v.iloc[:-1] for k, v in px.items()}       # today's bar isn't finished
        px = fetch.fill_from_nse(px, pd.Timestamp(today))
        px = soft('history of new listings', lambda: fetch.nse_history(px, stocks, pd.Timestamp(today)), px)
        splits = fetch.SPLITS
        if px["Close"].iloc[-1].notna().sum() < 800 or (today - px["Close"].index[-1].date()).days > 6:
            raise SystemExit("Prices look incomplete, so the site keeps its last good copy.")
    C = px["Close"]
    last = C.index[-1]
    mac = {k: v[v.index <= last] for k, v in mac.items()}
    say("prices up to", last.date(), C.shape)

    # ------------------------------------------------------------ paperwork
    ipo_path = os.path.join(OUT, "ipos.json")
    if not os.path.exists(ipo_path):
        shutil.copy(os.path.join(ROOT, "data", "ipos_seed.json"), ipo_path)
    filed, flg, band, ev, draft = {}, state("flags.json") or {"d": None, "by": {}}, state("bands.json") or {}, {}, state("drafts.json") or []
    if SAMPLE:
        filed, flg, ev = sample.paper(stocks)
    else:
        import ipos
        import nse
        soft("IPO list", lambda: ipos.update(today.isoformat()), None)
        filed = soft("filings", lambda: nse.filings(os.path.join(STATE, "filings.json"), today), (state("filings.json") or {}).get("by", {}))
        flg = state("flags.json", soft("flags", lambda: nse.flags(flg, today), flg))
        band = state("bands.json", soft("bands", lambda: nse.bands(band, today), band))
        ev = soft("results dates", lambda: nse.events(today), {})
        draft = state("drafts.json", soft("drafts", lambda: nse.drafts(draft), draft))
    with open(ipo_path, encoding="utf-8") as fh:
        ipo_book = json.load(fh)
    say("paperwork done")
    listed = {s: v["l"] for s, v in stocks.items() if v.get("l")}
    listed.update({r["sym"]: r["list"] for r in ipo_book["ipos"] if r.get("sym") and r.get("list")})

    # ------------------------------------------------------------ market
    small = [s for s in seg.get("Small cap", []) if s in C.columns] or list(C.columns)
    def eq(cols):
        return (1 + C[cols].pct_change(fill_method=None).clip(-.25, .25).mean(axis=1).fillna(0)).cumprod() * 100
    segs = {k: eq([s for s in v if s in C.columns]) for k, v in seg.items() if sum(s in C.columns for s in v) > 20}
    sm = eq(small)
    small_ok = sm > sm.rolling(200, min_periods=150).mean()
    x = screens.Ctx(px, listed, small_ok)
    S = screens.define(x)
    say("screens worked out")
    weeks, bars = two_weeks(C.where(x.liquid))
    results = {}
    for s, v in filed.items():                             # follow-up papers come days later; the news day is the first one
        ds = sorted(r[0][:10] for r in v if r[1] == "Results")
        if ds:
            wk = f"{pd.Timestamp(ds[-1]) - pd.Timedelta(days=10):%Y-%m-%d}"
            results[s] = next(d for d in ds if d >= wk)
    turn = x.turn.iloc[-1].fillna(0)
    order = [s for s in turn.sort_values(ascending=False).index if s in stocks]
    F = sample.fund(stocks) if SAMPLE else fund.refresh(os.path.join(STATE, "fund.json"), stocks, order, results, budget=int(os.environ.get("FUND_SECONDS", "900")))
    say("company numbers done")

    cache = json.load(open(os.path.join(ROOT, "data", "industry_cache.json")))
    sect = groups.merge({s: (F.get(s, {}).get("ind") or cache.get(s) or ind.get(s) or "Not classified") for s in C.columns})

    liq = x.liquid.iloc[-1]
    L = [s for s in C.columns if liq[s]]
    def share(cond):
        return round(float(cond[L].iloc[-1].mean() * 100), 1)
    d1 = C.pct_change(fill_method=None)
    up_trend = (C > x.ma50) & (x.ma50 > x.ma150) & (x.ma150 > x.ma200)
    ma20 = C.rolling(20).mean()
    parts = {"Above 20-day average": C > ma20, "Above 50-day average": C > x.ma50, "Above 200-day average": C > x.ma200, "Rose today": d1 > 0, "In a proper uptrend": up_trend}
    mood_hist = sum((p.where(x.liquid)).astype("float32").mean(axis=1) for p in parts.values()) / len(parts) * 100
    hi_today = ((C >= x.prevhi) & x.liquid).iloc[-1]
    lo_today = ((C <= x.L.shift(1).rolling(252, min_periods=60).min()) & x.liquid).iloc[-1]
    say("market mood", round(float(mood_hist.iloc[-1])))

    # ------------------------------------------------------------ latest-day-only screens
    member = {k: set(s["mask"].columns[s["mask"].iloc[-1].values]) for k, s in S.items() if "mask" in s}
    before = {k: set(s["mask"].columns[s["mask"].iloc[-2].values]) for k, s in S.items() if "mask" in s}
    level, extra = {}, {}
    for k in ("cup", "ihs", "drift"):
        member[k], before[k] = set(), set()
    H_, L_, C_, V_ = (px[k] for k in ("High", "Low", "Close", "Volume"))
    rs = x.rs.iloc[-1]
    for s in L:
        z = C_[s].notna().values
        h, l, c, v = (q[s].values[z][-250:] for q in (H_, L_, C_, V_))
        if len(c) < 60:
            continue
        if rs[s] >= 70:
            r = screens.cup(h, l, c, v)
            if r:
                member["cup"].add(s)
                level[s] = ["Cup edge", r[1]]
                extra.setdefault(s, {})["cup"] = [[f"Cup {r[0]} sessions long, {r[2] * 100:.0f}% deep", True], [f"Handle of {r[3]} sessions, shallow", True], ["Within 5% of the cup's right edge", True]]
        r = screens.ihs(h[-170:], l[-170:], c[-170:])
        if r:
            member["ihs"].add(s)
            level.setdefault(s, ["Neckline", r[0]])
            extra.setdefault(s, {})["ihs"] = [["Three lows: " + ", ".join(f"{q:,.0f}" for q in r[1]), True], ["Middle low is the deepest", True], [f"Near the neckline at {r[0]:,.1f}", True]]
        f = F.get(s, {})
        rd = results.get(s)
        if rd and f.get("sg") is not None and f.get("pg") is not None:
            days = C_.index[C_.index >= rd]
            if 0 < len(days) <= 45:
                i = C_.index.get_loc(days[0])
                got = max(((d1[s].iloc[j], j) for j in range(i, min(i + 2, len(C_))) if d1[s].iloc[j] == d1[s].iloc[j]), default=(0, i))
                ch = [[f"Sales up 15%+ on last year ({f['sg']:+.0f}%)", f["sg"] >= 15], [f"Profit up 20%+ on last year ({f['pg']:+.0f}%)", f["pg"] >= 20],
                      [f"Jumped 5%+ when results came out ({got[0] * 100:+.1f}%)", got[0] >= .05], ["Still holding that day's close", bool(C_[s].iloc[-1] >= C_[s].iloc[got[1]] * .98)]]
                if all(q[1] for q in ch):
                    member["drift"].add(s)
                extra.setdefault(s, {})["drift"] = ch
    say({k: len(v) for k, v in member.items()})
    proof = screens.replay(x, S, bars)
    say("replayed the past")

    # ------------------------------------------------------------ rows
    keys = list(S)
    bit = lambda s, m: sum(1 << i for i, k in enumerate(keys) if s in m[k])
    ret = {n: C / C.shift(k) - 1 for n, k in (("w1", 5), ("m1", 21), ("m3", 63), ("m6", 126), ("y1", 252))}
    adr = ((x.H / x.L - 1).rolling(20, min_periods=5).mean() * 100).iloc[-1]
    since_hi = {}
    rows = []
    hv = x.H
    vol20 = px["Volume"].rolling(20, min_periods=5).mean().iloc[-1]
    hi60 = hv.shift(5).rolling(55, min_periods=20).max().iloc[-1]
    for s in C.columns:
        c = C[s].iloc[-1]
        if c != c:
            continue
        f = F.get(s, {})
        hh = hv[s].iloc[-252:].values
        bl = len(hh) - 1 - int(np.nanargmax(hh)) if np.isfinite(hh).any() else None
        so = f.get("sh")
        mc = f.get("mc") or None
        lv = level.get(s) or (["Base top", float(hi60[s])] if hi60[s] == hi60[s] else None)
        if s in member["impulse"]:
            lv = ["Jump began", float(x.zone[s].iloc[-1])]
        na = int(x.newage[s].iloc[-1]) if s in C else 99999
        ld = None
        if na <= 504:
            p0 = C[s].dropna()
            ld = pct(c / p0.iloc[0] - 1)
        rows.append({"s": s, "n": stocks[s]["n"], "g": sect[s], "b": stocks[s]["b"], "c": round(float(c), 2), "d1": pct(d1[s].iloc[-1], 1), **{k: pct(v[s].iloc[-1], 0) for k, v in ret.items()},
                     "rs": None if rs[s] != rs[s] else int(rs[s]), "off": pct(x.off[s].iloc[-1], 1), "up": pct(c / x.lo52[s].iloc[-1] - 1), "vr": round(float(x.vr[s].iloc[-1]), 1) if x.vr[s].iloc[-1] < 1e4 else None,
                     "t": round(float(turn[s]), 1), "a": round(float(adr[s]), 1) if adr[s] == adr[s] else None, "bl": bl, "x9": pct(c / x.e9[s].iloc[-1] - 1, 1), "x21": pct(c / x.e21[s].iloc[-1] - 1, 1), "x50": pct(c / x.ma50[s].iloc[-1] - 1, 1), "x200": pct(c / x.ma200[s].iloc[-1] - 1, 1),
                     "mc": mc, "pe": f.get("pe"), "roce": f.get("roce"), "roe": f.get("roe"), "de": f.get("de"), "opm": f.get("opm"), "sg": f.get("sg"), "pg": f.get("pg"),
                     "m": bit(s, member), "o": bit(s, before), "lv": [lv[0], round(lv[1], 1)] if lv else None, "r": ev.get(s), "f": "ESM" if "ESM" in flg["by"].get(s, {}) else ", ".join(flg["by"].get(s, {})) or None,
                     "na": na if na <= 504 else None, "ld": ld, "liq": bool(liq[s])})
    head = list(rows[0])
    save("stocks.json", {"as": f"{last:%Y-%m-%d}", "k": head, "r": [[r[k] for k in head] for r in rows]})
    R = {r["s"]: r for r in rows}

    # ------------------------------------------------------------ sectors
    by = {}
    for s in L:
        by.setdefault(sect[s], []).append(s)
    uni = {n: ret[n][L].iloc[-1].clip(upper=2).mean() for n in ("w1", "m1", "m3")}
    secs = []
    for g, z in by.items():
        if len(z) < 4 or g == "Not classified":
            continue
        e = {n: ret[n][z].iloc[-1].clip(upper=2).mean() for n in ("w1", "m1", "m3")}
        old = {n: (C[z].iloc[-6] / C[z].iloc[-6 - k] - 1).clip(upper=2).mean() - (C[L].iloc[-6] / C[L].iloc[-6 - k] - 1).clip(upper=2).mean() for n, k in (("m1", 21), ("m3", 63))}
        X, Y = e["m3"] - uni["m3"], e["m1"] - uni["m1"]
        secs.append({"g": g, "n": len(z), "d1": pct(d1[z].iloc[-1].mean(), 1), "w1": pct(e["w1"], 1), "m1": pct(e["m1"], 1), "m3": pct(e["m3"], 1), "x": pct(X, 1), "y": pct(Y, 1), "px": pct(old["m3"], 1), "py": pct(old["m1"], 1),
                     "a50": pct((C[z].iloc[-1] > x.ma50[z].iloc[-1]).mean()), "rs": int(np.nanmedian(rs[z])), "q": ("Leading" if Y > 0 else "Weakening") if X > 0 else ("Improving" if Y > 0 else "Lagging"),
                     "top": [s for s in sorted(z, key=lambda s: -(rs[s] if rs[s] == rs[s] else 0))[:4]]})
    secs.sort(key=lambda r: -(r["x"] + r["y"]))

    # ------------------------------------------------------------ outlook
    nif = mac.get("Nifty 50")
    look = {"weeks": weeks, "lines": []}
    if nif is not None:
        look["speed"] = line((nif / nif.shift(378) - 1) * 100, 3500, 5, 1)
        n5 = nif.reindex(C.index).ffill()
        look["small"] = line(sm / n5 / (sm / n5).dropna().iloc[0] * 100, 1250, 3, 1)
        sp = mac.get("S&P 500")
        if sp is not None and "Rupees per dollar" in mac:
            inr = mac["Rupees per dollar"]
            r = nif / inr.reindex(nif.index).ffill() / sp.reindex(nif.index).ffill()
            r = r.dropna()
            look["world"] = line(r / r.iloc[0] * 100, 1250, 3, 1)
    sme = [s for s in C.columns if stocks[s]["b"] == "S"]
    if len(sme) > 40:
        look["sme"] = line(eq(sme), 750, 2, 1)
    below = ((C < x.ma200) & x.ma200.notna() & x.liquid).sum(axis=1) / (x.ma200.notna() & x.liquid).sum(axis=1) * 100
    look["below200"] = line(below, 900, 3, 1)
    look["mood"] = line(mood_hist, 260, 1, 1)
    look["macro"] = [{"n": k, "v": round(float(v.iloc[-1]), 2), "d": f"{v.index[-1]:%d %b}", "m1": pct(v.iloc[-1] / v.iloc[-22] - 1, 1), "m6": pct(v.iloc[-1] / v.iloc[-127] - 1, 1), "l": line(v, 252, 3)} for k, v in mac.items() if k not in ("S&P 500",)]
    look["segs"] = [{"n": k, "off": pct(v.iloc[-1] / v.iloc[-252:].max() - 1, 1), "m1": pct(v.iloc[-1] / v.iloc[-22] - 1, 1), "m3": pct(v.iloc[-1] / v.iloc[-64] - 1, 1), "a200": pct(np.mean([bool(C[s].iloc[-1] > x.ma200[s].iloc[-1]) for s in seg[k] if s in C.columns]))} for k, v in segs.items()]

    # ------------------------------------------------------------ ESM and lock-ins
    est = [s for s in R if R[s]["mc"] and R[s]["mc"] < 1000]
    esm = {"d": flg["d"], "in": [], "enter": [], "exit": []}
    since = state("esm_since.json") or {}
    now_in = {s for s, f in flg["by"].items() if "ESM" in f}
    since = {s: since.get(s, f"{today}") for s in now_in}
    state("esm_since.json", since)
    var = {}
    for s in est:
        o = {}
        for n, k in (("3", 63), ("6", 126), ("12", 252)):
            q = C[s].iloc[-k:].dropna()
            if len(q) > k * .8:
                o[n] = ((px["High"][s].iloc[-k:].max() / px["Low"][s].iloc[-k:].min() - 1) * 100, (q.iloc[-1] / q.iloc[0] - 1) * 100)
        var[s] = o
    lim = {}
    for n in ("3", "6", "12"):
        a = np.array([v[n] for v in var.values() if n in v])
        if len(a) > 50:
            lim[n] = a.mean(axis=0) + a.std(axis=0)
    floor = {"3": 75, "6": 100, "12": 150}
    for s in now_in:
        r = R.get(s)
        m = r["m1"] if r else None
        esm["in"].append({"s": s, "st": flg["by"][s]["ESM"], "since": since[s], "m1": m})
    for s, v in var.items():
        if s in now_in or not v.get("3") or v["3"][1] <= 0:
            continue
        hit = [f"{n}-month range {v[n][0]:.0f}%" for n in v if n in lim and v[n][0] > max(floor[n], lim[n][0])]
        if hit:
            esm["enter"].append({"s": s, "why": ", ".join(hit), "mc": R[s]["mc"]})
    esm["enter"].sort(key=lambda r: -var[r["s"]]["3"][0])
    esm["enter"] = esm["enter"][:120]
    save("esm.json", esm)
    adj = {}                                               # later splits and bonuses, to compare IPO prices fairly
    for r in ipo_book["ipos"]:
        f_ = float(np.prod([v for d, v in splits.get(r.get("sym"), []) if d > (r.get("list") or "9")] or [1]))
        if f_ > 0 and f_ != 1:
            adj[r["sym"]] = round(f_, 4)
    say("IPOs with a later split or bonus:", adj)
    save("ipo_adj.json", adj)
    stats = {s: {"sf": adj.get(s, 1), "av": float(vol20[s]) if vol20[s] == vol20[s] else None, "so": F.get(s, {}).get("sh")} for s in C.columns}
    import nse as _n
    sizes = state("issue_sizes.json") or {}
    if not SAMPLE:
        sizes = state("issue_sizes.json", soft("issue sizes", lambda: _n.issue_shares(ipo_book, sizes, today), sizes))
    save("lockins.json", soft("lock-ins", lambda: _n.lockins(ipo_book, px, stats, today, sizes), {"next": [], "past": []}))
    save("drafts.json", draft)

    # ------------------------------------------------------------ one file per company
    peers = {}
    for g, z in by.items():
        peers[g] = sorted(z, key=lambda s: -(R[s]["mc"] or 0))
    dd = C.index
    wk = {k: getattr(px[k].resample("W-FRI"), a)() for k, a in (("Open", "first"), ("High", "max"), ("Low", "min"), ("Close", "last"), ("Volume", "sum"))}
    checks_on = {k: [(lab, m.iloc[-1]) for lab, m in s["checks"]] for k, s in S.items() if s["checks"]}
    folder = os.path.join(OUT, "c")
    shutil.rmtree(folder, ignore_errors=True)
    def ohlc(src, s, n):
        z = src["Close"][s].notna().values
        ix = src["Close"].index[z][-n:]
        rnd = lambda a: [float(f"{q:.6g}") if q == q else None for q in a]
        return {"t": [int(f"{i:%Y%m%d}") for i in ix], **{k[0].lower(): rnd(src[k][s].values[z][-n:]) if k != "Volume" else [int(q) if q == q else 0 for q in src[k][s].values[z][-n:]] for k in ("Open", "High", "Low", "Close", "Volume")}}
    for s in R:
        f = {k: v for k, v in F.get(s, {}).items() if k not in ("sh", "at", "mc")}
        g = sect[s]
        near = [p for p in peers.get(g, []) if p != s]
        if R[s]["mc"]:
            near.sort(key=lambda p: abs(np.log((R[p]["mc"] or 1) / R[s]["mc"])))
        save(f"c/{s}.json", {"s": s, "d": ohlc(px, s, 380), "w": ohlc(wk, s, 262), "f": f, "at": F.get(s, {}).get("at"), "p": near[:6], "n": filed.get(s, [])[:30], "fl": flg["by"].get(s), "bd": band.get(s),
                             "ck": {k: "".join("1" if bool(m.get(s, False)) else "0" for _, m in v) for k, v in checks_on.items()}, "ex": extra.get(s)})
    say("company files written")

    meta = {"built": NOW.strftime("%d %b %Y, %I:%M %p IST"), "as": f"{last:%Y-%m-%d}", "sample": SAMPLE,
            "n": {"all": len(R), "main": sum(r["b"] == "M" for r in rows), "sme": sum(r["b"] == "S" for r in rows), "liq": len(L), "fund": sum(1 for r in rows if r["mc"])},
            "mood": {"v": round(float(mood_hist.iloc[-1])), "prev": round(float(mood_hist.iloc[-2])), "parts": [[k, share(p)] for k, p in parts.items()], "up": int((d1[L].iloc[-1] > 0).sum()), "down": int((d1[L].iloc[-1] < 0).sum()), "hi": [s for s in L if hi_today[s]], "lo": [s for s in L if lo_today[s]]},
            "two": weeks["two"], "last2": [w for w in weeks["weeks"][:-1 if weeks["forming"] else None]][-2:],
            "screens": [{"k": k, "g": s["group"], "n": s["name"], "w": s["what"], "y": s["why"], "c": [c[0] for c in s["checks"]] if s["checks"] else None, "p": proof.get(k), "x": len(member[k]), "d": len(member[k]) - len(before[k]) if k not in ("cup", "ihs", "drift") else None} for k, s in S.items()],
            "sectors": secs, "alerts": None}
    save("meta.json", meta)
    save("outlook.json", look)
    save("filings_new.json", sorted(([s, *r] for s, v in filed.items() for r in v if r[0] >= f"{today - timedelta(days=3)}"), key=lambda r: r[1], reverse=True)[:400])
    say("done:", len(R), "stocks")


if __name__ == "__main__":
    main()
