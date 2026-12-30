"""Telegram messages for your own list.   alerts.py live | eod | test
Your list arrives as a GitHub secret (MY_ALERTS), so it is never visible in this public repo. Nothing from it is printed."""
import html
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import requests

from web import ROOT, A, N, get, get_json

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(IST)
TOKEN, CHAT = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
SITE = "https://{}.github.io/{}/".format(*os.environ.get("GITHUB_REPOSITORY", "chhatrasalaryal/aryal-screener").split("/"))
SENT = os.path.join(ROOT, "sent.json")


def send(lines, title):
    for i in range(0, len(lines), 20):
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage", timeout=30, json={"chat_id": CHAT, "parse_mode": "HTML", "disable_web_page_preview": True, "text": f"<b>{title}</b>\n" + "\n".join(lines[i:i + 20])})
        if not r.ok:
            raise SystemExit(f"Telegram refused the message (code {r.status_code}). Check the bot token and chat ID.")


def link(s):
    return f'<a href="{SITE}#/stock/{requests.utils.quote(s)}">{html.escape(s)}</a>'


def once(key, days=1):
    book = json.load(open(SENT)) if os.path.exists(SENT) else {}
    floor = (NOW - timedelta(days=12)).strftime("%Y-%m-%d")
    book = {k: v for k, v in book.items() if v >= floor}
    if key in book and book[key] > (NOW - timedelta(days=days)).strftime("%Y-%m-%d"):
        return False
    book[key] = NOW.strftime("%Y-%m-%d")
    json.dump(book, open(SENT, "w"))
    return True


def live(cfg):
    import pandas as pd
    import yfinance as yf
    from nse import tag
    on, out = set(cfg.get("types", [])), []
    watch = cfg.get("watch", [])[:60]
    if watch and on & {"filings"}:
        for idx in ("equities", "sme"):
            for q in get_json(f"{N}/api/corporate-announcements?index={idx}&from_date={NOW:%d-%m-%Y}&to_date={NOW:%d-%m-%Y}", N + "/companies-listing/corporate-filings-announcements") or []:
                if not isinstance(q, dict) or q.get("symbol") not in watch:
                    continue
                t = tag(str(q.get("desc")), str(q.get("attchmntText")))
                if t and once(f"f{q['symbol']}{q.get('an_dt')}{t}", 5):
                    out.append(f'📄 {link(q["symbol"])} {t}: {html.escape(str(q.get("attchmntText"))[:180])} <a href="{html.escape(q.get("attchmntFile") or "")}">open</a>')
    m = NOW.hour * 60 + NOW.minute
    if watch and NOW.weekday() < 5 and 555 <= m <= 960:
        base = f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY')}/gh-pages/state/"
        load = lambda f: json.loads(get(base + f) or "{}")
        lst, bands = load("stocks_list.json"), load("bands.json")
        tick = {(lst.get(s) or {}).get("y", s + ".NS"): s for s in watch}
        d = yf.download(list(tick), period="2y", interval="1d", auto_adjust=False, group_by="ticker", threads=True, progress=False)
        for y, s in tick.items():
            try:
                z = d[y].dropna(subset=["Close"])
            except KeyError:
                continue
            if len(z) < 25 or pd.Timestamp(z.index[-1]).date() != NOW.date():
                continue
            c, p, o, h, l = float(z["Close"].iloc[-1]), float(z["Close"].iloc[-2]), float(z["Open"].iloc[-1]), float(z["High"].iloc[-1]), float(z["Low"].iloc[-1])
            old, chg, b = z.iloc[:-1], (c / p - 1) * 100, bands.get(s)
            say = lambda k, icon, text: k in on and once(f"{k}{s}{NOW:%Y%m%d}") and out.append(f"{icon} {link(s)} {text} · ₹{c:,.2f} ({chg:+.1f}%)")
            if b and chg >= b - .15:
                say("uc", "🟢", f"at its {b}% upper circuit")
            if b and chg <= -b + .15:
                say("lc", "🔴", f"at its {b}% lower circuit")
            if chg >= 11:
                say("surge", "🚀", "up 11% or more")
            if chg <= -7:
                say("crash", "⚠️", "down 7% or more")
            if o >= p * 1.06:
                say("gap", "🌅", f"opened {(o / p - 1) * 100:.1f}% higher")
            for n in (9, 21):
                e = old["Close"].ewm(span=n, adjust=False).mean()
                if (old["Close"].iloc[-3:] > e.iloc[-3:]).all() and e.iloc[-1] > e.iloc[-4] and l <= e.iloc[-1] * 1.003:
                    say(f"ema{n}", "〰️", f"came back to its {n}-day average")
            if len(old) >= 200 and h > old["High"].iloc[-252:].max():
                say("hi52", "📈", "crossed its 52-week high")
            if 15 <= len(old) < 450 and h > old["High"].max() and z["Volume"].iloc[-1] > old["Volume"].iloc[-20:].mean():
                say("plh", "🆕", "crossed its post-listing high on strong volume")
    if out:
        send(out, "Aryal Screener")
    print(len(out), "messages")



def match(row, f, keys):
    """Same rules as the website's own filters (docs/app.js, passes())."""
    for k in f.get("scr", []):
        if k in keys and not row["m"] >> keys.index(k) & 1:
            return False
    if f.get("b") and row["b"] != f["b"] or f.get("g") and row["g"] not in f["g"] or f.get("clean") and row["f"]:
        return False
    for k, (lo, hi) in f.get("r", {}).items():
        v = row.get(k)
        if v is None or (lo is not None and v < lo) or (hi is not None and v > hi):
            return False
    return True


def eod(cfg):
    base = os.path.join(ROOT, "docs", "data")
    st, meta = json.load(open(os.path.join(base, "stocks.json"))), json.load(open(os.path.join(base, "meta.json")))
    mark = os.path.join(ROOT, "state", "eod_sent.txt")
    if st["as"] != NOW.strftime("%Y-%m-%d") or os.path.exists(mark) and open(mark).read() == st["as"]:
        print("Nothing new since the last closing message.")
        return
    rows, keys = {r[st["k"].index("s")]: dict(zip(st["k"], r)) for r in st["r"]}, [s["k"] for s in meta["screens"]]
    out = []
    for s in cfg.get("hold", [])[:60]:
        try:
            c = json.load(open(os.path.join(base, "c", s + ".json")))["d"]["c"]
        except OSError:
            continue
        for n in cfg.get("lines", []):
            e, k, ab = c[0], 2 / (n + 1), []
            for v in c:
                e += k * (v - e)
                ab.append(v < e)
            if len(ab) > 3 and ab[-1] and ab[-2] and not ab[-3]:
                out.append(f"👀 {link(s)} closed below its {n}-day average 2 days in a row · ₹{c[-1]:,.2f}. Take a look.")
    for sv in cfg.get("saved", []):
        f = sv["f"]
        now = [s for s, r in rows.items() if match(r, f, keys)]
        fresh = [s for s in now if not match({**rows[s], "m": rows[s]["o"]}, f, keys)] if f.get("scr") else []
        if fresh:
            out.append(f"🔎 New on <b>{html.escape(sv['n'])}</b>: " + ", ".join(map(link, fresh[:25])))
    if cfg.get("mood", True):
        two = {"GG": "both green: breakouts", "RR": "both red: fewer, smaller trades", "MX": "mixed: wait"}.get(meta["two"], "")
        out.insert(0, f"Mood {meta['mood']['v']}/100 · last two weeks {two}")
    send(out, f"After the close, {NOW:%d %b}")
    open(mark, "w").write(st["as"])
    print(len(out), "lines sent")


if __name__ == "__main__":
    mode = sys.argv[1]
    if not (TOKEN and CHAT):
        print("Telegram is not connected yet.")
    elif mode == "test":
        send(["Connected. Your alerts will arrive here."], "Aryal Screener")
    else:
        conf = json.loads(os.environ.get("MY_ALERTS") or "{}")
        live(conf) if mode == "live" else eod(conf)
