"""Made-up prices for testing the page offline."""
import json
import os
from datetime import date, timedelta

import numpy as np
import pandas as pd

from web import ROOT

R = np.random.default_rng(7)


def make():
    uni = json.load(open(os.path.join(ROOT, "data", "universe.json")))
    nl = json.load(open(os.path.join(ROOT, "data", "nse_lists.json")))
    book = json.load(open(os.path.join(ROOT, "data", "ipos_seed.json")))["ipos"]
    ipo = {r["sym"]: r["list"] for r in book if r.get("sym") and r["list"] < "2026-12-20"}
    syms = sorted(set(list(uni)[::4]) | {s for v in nl["segments"].values() for s in v[:60] if s in uni} | set(ipo))
    days = pd.bdate_range(end="2026-12-29", periods=1240)
    n, m = len(days), len(syms)
    mk = R.normal(.0004, .008, n)[:, None]
    vol = R.uniform(.012, .03, m)
    slow = np.repeat(R.normal(0, .003, (n // 60 + 1, m)), 60, 0)[:n]
    r = mk * R.uniform(.5, 1.4, m) + slow + R.normal(0, 1, (n, m)) * vol
    r += (R.random((n, m)) < .004) * R.uniform(.05, .15, (n, m))
    c = np.exp(np.cumsum(r, 0)) * R.uniform(40, 1500, m)
    o = c / np.exp(r * R.uniform(.2, 1, (n, m)))
    h = np.maximum(o, c) * (1 + np.abs(R.normal(0, .006, (n, m))))
    l = np.minimum(o, c) * (1 - np.abs(R.normal(0, .006, (n, m))))
    v = R.lognormal(12.5, .5, (n, m)) * R.lognormal(0, 1, m) * (1 + 18 * np.abs(r))
    px = {k: pd.DataFrame(a, days, syms) for k, a in zip(("Open", "High", "Low", "Close", "Volume"), (o, h, l, c, v))}
    for s, d in ipo.items():
        for k in px:
            px[k].loc[:pd.Timestamp(d) - pd.Timedelta(days=1), s] = np.nan
    stocks = {s: {"n": uni.get(s, s.title()), "l": ipo.get(s), "b": "M", "y": s + ".NS"} for s in syms}
    for r_ in book:
        if r_.get("sym") in stocks:
            stocks[r_["sym"]].update(n=r_["name"], b="S" if r_["type"] == "S" else "M")
    dd = pd.bdate_range(end="2026-12-29", periods=3600)
    f = lambda a, b: pd.Series(a * np.exp(np.cumsum(R.normal(.0003, b, len(dd)))), dd)
    return stocks, nl["industries"], nl["segments"], px, {"Nifty 50": f(6000, .01), "S&P 500": f(2000, .01), "Rupees per dollar": f(60, .003), "Crude oil (Brent, $)": f(60, .015), "Gold ($)": f(1200, .008), "Dollar index": f(90, .004)}


def paper(stocks):
    s = list(stocks)
    fil = {q: [[f"2026-12-{28 - i % 9:02d} 18:{i % 60:02d}", t, "Sample headline for testing only", "~x.pdf"] for i, t in enumerate(("Results", "Order win", "Call transcript", "Call transcript", "Credit rating"))] for q in s[::2]}
    return fil, {"d": "2026-12-29", "by": {**{q: {"ESM": "1"} for q in s[3::40]}, **{q: {"Short-term ASM": "1"} for q in s[5::50]}}}, {q: (date(2026, 12, 30) + timedelta(days=i % 20)).isoformat() for i, q in enumerate(s[::12])}


def fund(stocks):
    out = {}
    for s in stocks:
        g = lambda a, b, d=1: round(float(R.uniform(a, b)), d)
        q = [[d, g(100, 900), g(10, 90), g(5, 60), g(1, 20)] for d in ("2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")]
        out[s] = {"mc": round(float(R.lognormal(7.5, 1.4))), "pe": g(8, 90), "pb": g(1, 12), "roe": g(2, 35), "roce": g(3, 40), "de": g(0, 2), "opm": g(3, 35), "npm": g(1, 22), "dy": g(0, 3), "sh": 1e8, "about": "Sample text.", "q": q, "y": [["2025-03-31", 3000, 400, 200, 12], ["2026-03-31", 3600, 520, 270, 15]],
                  "b": [["2026-03-31", 1200, 300, 150, 2500, 600]], "c": [["2026-03-31", 310, -120, 190]], "sg": round((q[4][1] / q[0][1] - 1) * 100, 1), "pg": round((q[4][3] / q[0][3] - 1) * 100, 1), "qe": "2026-09-30", "at": "2026-12-29"}
    return out
