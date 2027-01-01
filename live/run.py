"""Runs the live engine on GitHub Actions and publishes a fresh picture every minute.

  run.py day    from 9:05 IST until the close, or until a newer run takes over
  run.py rules  outside market hours: picks up alert rules sent to the Telegram bot
  run.py once   one look at the market right now, any time of a trading day

Everything goes to the `live` branch as a single commit, so the repo does not grow:
  s/20261230-1524.json   the last 12 minutes, one file each. New names are never held back by GitHub's cache
  now.json               the newest of them
  info.json              what the filters need to know about each stock, once a day
  rules.json             your own alert rules, see rules.py
  news.json, n/          headlines and filings, see news.py
  today.json             today's alerts so far, so the next run carries on

Prices come from Yahoo. With the secrets UPSTOX_TOKEN and LIVE_PASSCODE they come from Upstox, and every file except
info.json (which holds nothing live) is locked with the passcode: same names, ending in .bin
"""
import calendar
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

import engine as E
import measure
import news as NW
import rules as R

WORK, STATE = "/tmp/live", "/tmp/live_state"
PASS, TOKEN = (os.environ.get(k, "").strip() for k in ("LIVE_PASSCODE", "UPSTOX_TOKEN"))
LOCK = None
if len(PASS) >= 12:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    LOCK = AESGCM(hashlib.pbkdf2_hmac("sha256", PASS.encode(), b"aryal-live-1", 600000))
MAX_RUN = 5.6 * 3600            # GitHub stops a job after 6 hours
HAND = 5.2 * 3600               # by then the next run is started, and it takes over
START, END = 9 * 60 + 5, 15 * 60 + 36
CFG = {"preset": "off", "min_price": 0.0, "min_cr": 1.0, "up_levels": "5, 7, 10, 15", "down_levels": "5, 7, 10, 15",
       "near_on": True, "fast_pct": 3.0, "vol_x": 3.0, "gap_pct": 3.0, "sme": False, "plan": "standard"}


TG_KEEP = {**E.DEFAULTS, **E.PRESETS["balanced"], "preset": "balanced"}


def telegram(e):
    """With the secrets TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID the strongest alerts also go to Telegram:
    upper circuits and stocks up 10% or more, after the page's Balanced filter."""
    tok, chat = (os.environ.get(k, "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))
    if not (tok and chat):
        return False
    e.secret.update(tg_token=tok, tg_chat=chat)
    by = {s.sym: s for s in e.stocks.values()}

    def wants(a):
        up = re.match(r"Up (\d+(?:\.\d+)?)%", a["text"]) if a["kind"] == "move" else None
        return a["sym"] in by and (a["kind"] == "uc" or bool(up) and float(up[1]) >= 10 and by[a["sym"]].at != "U") and not E.verdict(by[a["sym"]], TG_KEEP, e.ready)
    e.tg_wants = wants
    return True


def git(*a, ok=False):
    r = subprocess.run(["git", "-C", WORK, *a], capture_output=True, text=True)
    if r.returncode and not ok:
        raise RuntimeError(f"git {a[0]} failed: {r.stderr[-300:].replace(os.environ.get('GITHUB_TOKEN') or chr(0), '***')}")
    return r


def hub(path, body=None):
    q = urllib.request.Request(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
                               json.dumps(body).encode() if body else None,
                               {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(q, timeout=20) as r:
        return json.loads(r.read() or b"{}")


def next_run():
    """Starts a fresh run. GitHub's own schedule is too unreliable to count on for this."""
    try:
        hub("actions/workflows/live.yml/dispatches", {"ref": "main", "inputs": {"mode": "day", "source": "upstox" if TOKEN else "yahoo"}})
        print(E.now().strftime("%H:%M"), "Started the next run.")
        return True
    except Exception as x:
        print("could not start the next run:", type(x).__name__, x)
        return False


def spare():
    """True for a scheduled run when an older one is already waiting for the market or publishing prices."""
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule":
        return False
    try:
        me = int(os.environ["GITHUB_RUN_ID"])
        if not any(r["id"] < me for r in hub("actions/workflows/live.yml/runs?status=in_progress&per_page=20")["workflow_runs"]):
            return False
        if minute() < START + 20:
            return True
        at = hub("commits/live")["commit"]["committer"]["date"]
        return time.time() - calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ")) < 360
    except Exception as x:
        print("could not look for other runs:", type(x).__name__, x)
        return False


def minute():
    t = E.now()
    return t.hour * 60 + t.minute


class Branch:
    def __init__(self):
        shutil.rmtree(WORK, ignore_errors=True)
        os.makedirs(WORK)
        git("init", "-qb", "live")
        git("config", "user.name", "github-actions[bot]")
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        git("remote", "add", "origin", f"https://x-access-token:{os.environ['GITHUB_TOKEN']}@github.com/{os.environ['GITHUB_REPOSITORY']}.git")
        self.mine = None
        self.ok = False                 # did the last push arrive?

    def load(self):
        if git("fetch", "-q", "--depth", "1", "origin", "live", ok=True).returncode == 0:
            git("reset", "-q", "--hard", "FETCH_HEAD")
            return git("rev-parse", "HEAD").stdout.strip()

    def push(self):
        """False when a newer run has taken over."""
        self.ok = False
        git("add", "-A")
        tree = git("write-tree").stdout.strip()
        sha = git("commit-tree", tree, "-m", f"Live {E.now():%d %b %Y, %H:%M} IST").stdout.strip()
        lease = ["--force"] if not self.mine else [f"--force-with-lease=live:{self.mine}"]
        for i in range(3):
            r = git("push", "-q", *lease, "origin", f"{sha}:refs/heads/live", ok=True)
            if r.returncode == 0:
                self.mine, self.ok = sha, True
                return True
            if "stale info" in r.stderr:
                return False
            time.sleep(3)
        print("push did not go through, trying again next minute")
        return True


def write(name, obj, lock=True):
    p = os.path.join(WORK, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    if LOCK and lock:
        iv = os.urandom(12)
        p, raw = p[:-5] + ".bin", iv + LOCK.encrypt(iv, gzip.compress(raw, 6), None)
    with open(p, "wb") as f:
        f.write(raw)


def read(name):
    """Whatever the last run left, locked or not. None when it is missing or the passcode has changed."""
    p = os.path.join(WORK, name)
    try:
        if LOCK and os.path.exists(p[:-5] + ".bin"):
            with open(p[:-5] + ".bin", "rb") as f:
                raw = f.read()
            return json.loads(gzip.decompress(LOCK.decrypt(raw[:12], raw[12:], None)))
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def tidy():
    """Keep 12 minutes, and nothing of the other kind: open files must not stay once a passcode is set."""
    kind, other = (".bin", ".json") if LOCK else (".json", ".bin")
    slots = os.path.join(WORK, "s")
    for n in os.listdir(slots):
        if not n.endswith(kind):
            os.remove(os.path.join(slots, n))
    for old in sorted(os.listdir(slots))[:-12]:
        os.remove(os.path.join(slots, old))
    for n in ("now", "today"):
        if os.path.exists(os.path.join(WORK, n + other)):
            os.remove(os.path.join(WORK, n + other))


def picture(e):
    with e.lock:
        t = time.time()
        live = [s for s in e.stocks.values() if s.live]
        ages = sorted(t - s.t for s in live)
        return {
            "t": int(t), "day": e.day, "clock": e.clock().strftime("%H:%M"), "age": round(ages[len(ages) // 2]) if ages else None,
            "lag": round(getattr(e.source, "lag", 0) or 0), "problem": e.problem, "notice": e.notice, "src": getattr(e.source, "label", ""),
            "k": ["s", "chp", "lp", "up", "dn", "at", "cr", "vx", "gp", "dh", "mv"],
            "r": [[s.sym, round(s.chp, 2), s.lp, s.up, s.dn, s.at, round(s.cr, 2), round(s.vol / s.avgvol, 2) if s.avgvol else 0,
                   *(None if x is None else round(x, 2) for x in (s.gap, s.offday, s.move10))] for s in live],
            "fk": ["id", "time", "kind", "tone", "s", "text", "lp", "chp", "late"],
            "f": [[a["id"], a["time"], a["kind"], 1 if a["tone"] == "up" else 0, a["sym"], a["text"], a["lp"], a["chp"], 1 if a["late"] else 0] for a in e.feed]}


def info(e):
    keys = ["turn", "dead", "mc", "roe", "de", "sg", "fin", "fl", "off", "x50", "x200", "rs", "g", "n", "pe", "pg", "ld"]
    z = [k for k in measure.KEYS]
    return {"day": e.day, "as": e.as_of, "k": ["series", "band"] + keys + ["z" + k for k in z],
            "r": {s.sym: [s.series, s.band] + [s.q.get(k) for k in keys] + [(s.q.get("z") or {}).get(k) for k in z] for s in e.stocks.values()}}


def publish(e, b, first, desk=None):
    p = picture(e)
    if not p["r"]:
        return True
    write(f"s/{E.now():%Y%m%d-%H%M}.json", p)
    write("now.json", p)
    if first:
        write("info.json", info(e), lock=False)
    e.save_day()
    write("today.json", e.store.load("today.json", {}))
    if desk:
        try:
            desk.save()
        except Exception as x:              # news must never hold prices back
            print("news:", type(x).__name__, x)
    tidy()
    return b.push()


def prepare(e):
    """The stock list, last night's numbers and the circuit bands."""
    for i in range(3):
        try:
            e.load_reference()
            break
        except Exception as x:
            print("stock list:", type(x).__name__, x)
            time.sleep(5)
    if not e.stocks:                    # Fyers' public list did not load: use the screener's own
        ref = e.download_screener()
        e.stocks = {f"NSE:{s}-EQ": E.Stock(f"NSE:{s}-EQ", s) for s in ref["listed"] if s in ref["s"]}
        E.apply_reference(e.stocks, ref)
        e.ready = True
    e.as_of = (e.store.load("reference.json", None) or {}).get("as")
    print(e.notes, len(e.stocks), "stocks")


def my_bot():
    tok, chat = (os.environ.get(k, "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))
    if not (tok and chat):
        return None
    bot = R.Bot(tok, chat, read("rules.json"))
    bot.name()
    return bot


def collect():
    """Between market days: store new rules within a day, before Telegram forgets them."""
    if E.now().weekday() < 5 and 8 * 60 + 40 <= minute() < 15 * 60 + 45:
        print("The live run does this during market hours.")
        return
    b = Branch()
    b.mine = b.load()
    bot = my_bot()
    if not bot or not b.mine:
        print("Telegram is not connected yet." if not bot else "No live branch yet.")
        return
    bot.poll()
    if bot.changed:
        write("rules.json", bot.book)
        b.push()
        if not b.ok:
            raise SystemExit("The rules did not save. The next run tries again.")
    bot.stored()
    print(len(bot.book["rules"]), "rules")


def main(mode):
    began = time.time()
    if mode == "rules":
        return collect()
    if mode == "day":
        if E.now().weekday() > 4 or minute() >= END:
            print("Outside market hours.")
            return
        if spare():
            print("Another run is already on it.")
            return
        waited = minute() < START
        while minute() < START:
            time.sleep(20)
            if time.time() - began > HAND and next_run():
                return
        if waited and time.time() - began > 1800 and next_run():   # a fresh run has the whole day ahead of it
            return
    b = Branch()
    b.load()
    shutil.rmtree(STATE, ignore_errors=True)
    store = E.Store(STATE)
    store.save("today.json", read("today.json") or {})
    e = E.Engine(store)
    e.cfg.update(CFG)
    e.ema_all = True
    if e.feed:
        h, m = e.feed[-1]["time"].split(":")
        e.resumed = minute() - int(h) * 60 - int(m) < 15
    prepare(e)
    e.source = E.Yahoo()
    if TOKEN and LOCK:
        e.source = E.Upstox(TOKEN)
    elif TOKEN:
        e.notice = "Upstox is ready but not in use: the passcode is missing or shorter than 12 characters."
    print("Prices from", e.source.label, "| locked" if LOCK else "| open")
    tg = mode == "day" and telegram(e)
    print("Telegram:", "on" if tg else "off")
    if mode == "once":
        e.is_open = lambda t=None: True
        end = time.time() + 240
        while time.time() < end and any(not s.asked for s in e.stocks.values()):
            e.step()
            time.sleep(0.5)
        for _ in range(60):
            if e.ath_todo:
                e.ath_step()
                time.sleep(0.5)
        print(len(e.feed), "alerts,", sum(s.live for s in e.stocks.values()), "stocks with a price today. From", e.source.label, "|", e.problem, e.notice)
        desk = NW.Desk(e, write, read)
        desk.filings()
        for _ in range(12):
            time.sleep(min(desk.step(), 3))
        print("news:", desk.found, "of", len(desk.asked), "stocks with headlines,", len(desk.files), "with filings")
        publish(e, b, True, desk)
        return
    for fn, wait in ((e.tick, 0.25), (e.ath_step, 1.5)):
        threading.Thread(target=e.loop, args=(fn, wait), daemon=True).start()
    if tg:
        threading.Thread(target=e.loop, args=(e.tg_flush, 5), daemon=True).start()
    bot = my_bot() if tg else None
    desk = None
    try:
        desk = NW.Desk(e, write, read)
        desk.run()
    except Exception as x:                  # news is an extra: prices go on without it
        print("news is off:", type(x).__name__, x)
    first, handed = True, 0
    while minute() < END and time.time() - began < MAX_RUN:
        time.sleep(60 - time.time() % 60 + 1)
        if time.time() - began > HAND and time.time() - handed > 600 and minute() < END - 10:
            handed = time.time()
            next_run()
        if minute() < 9 * 60 + 15:
            continue
        got = any(s.live for s in e.stocks.values())
        if not got and minute() > 9 * 60 + 40:
            print("No trades today: a holiday.")
            return
        if got and tg and "tg|hello" not in e.fired:      # once a day, so silence never leaves you guessing
            e.fired["tg|hello"] = time.time()
            e.tg_send(f"<b>Aryal Live is running</b>\nPrices from {e.source.label}. You get a message when a stock is up 10% or more, or hits its upper circuit.")
        if got:
            if bot:
                try:
                    bot.poll()
                    if bot.changed:
                        write("rules.json", bot.book)
                    R.ring(e, bot.book, e.tg_send)
                except Exception as x:
                    print("rules:", type(x).__name__)
            if not publish(e, b, first, desk):
                print("A newer run has taken over.")
                return
            if bot and b.ok:
                bot.stored()
            if first or minute() % 15 == 0:
                print(E.now().strftime("%H:%M"), len(e.feed), "alerts", "|", e.source.label, "|", e.problem, e.notice, e.tg_error, "| news", f"{desk.found} of {len(desk.asked)}, filings {len(desk.files)}" if desk else "off")
            first = False


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "day")
