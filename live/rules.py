"""Your own alert rules, made on the live page and sent to the Telegram bot with one tap.

A rule is a short text, the same on the page and here:   c>5;v>2;q;n=Strong and busy
  letter > or < number   at least / at most, see FIELDS. > and then < on the same letter is one condition: between
  a, b, U, q             above the 50-day / 200-day average, at the upper circuit, skip penny, illiquid and weak stocks
  s=TCS+M&M              only these stocks
  i=Banks - Regional     only this sector
  k=2                    at least 2 of the number conditions are enough
  n=                     its name
  x=1a2b3c4d             replaces the rule with this id
The list lives in rules.json on the `live` branch, locked like the prices. Only the owner's own chat can change it."""
import base64
import html
import json
import math
import re

import engine as E
import measure

FIELDS = {
    "c": "Change today", "O": "Change since the open", "f": "Move in the last 10 minutes", "g": "Opening gap", "d": "Below today's high",
    "C": "Room to the upper circuit", "K": "Change yesterday", "w": "Above yesterday's high",
    "W": "Change in 1 week", "M": "Change in 1 month", "N": "Change in 2 months", "Q": "Change in 3 months", "H": "Change in 6 months", "Y": "Change in 1 year",
    "R": "Biggest rise within 3 months",
    "h": "Below 52-week high", "L": "Above 52-week low", "z": "Above 20-day high", "y": "Above 50-day high",
    "e": "From its 9-day average", "E": "From its 21-day average", "A": "From its 50-day average", "B": "From its 200-day average",
    "r": "RS rating", "F": "RSI (14 days)",
    "v": "Volume", "j": "Volume for this time of day", "V": "Volume yesterday", "Z": "Volume in the last 5 days", "t": "Traded today", "u": "Traded on a usual day",
    "i": "Price range of the last 10 days", "T": "Price range of the last 20 days", "G": "Usual daily range",
    "p": "Price", "m": "Market value", "S": "Return on equity", "P": "P/E ratio", "o": "Profit growth", "J": "Sales growth", "X": "Debt to equity", "D": "Months since listing"}
COMPANY = {"m": "mc", "r": "rs", "u": "turn", "S": "roe", "P": "pe", "o": "pg", "J": "sg", "X": "de"}
FLAGS = {"a": "above its 50-day average", "b": "above its 200-day average", "U": "at its upper circuit", "q": "no penny, illiquid or weak stocks"}
MOST, PER_DAY = 25, 60
KEEP = {**E.DEFAULTS, **E.PRESETS["balanced"], "preset": "balanced"}


def rule_id(code):
    """The same small hash as on the page (FNV-1a)."""
    h = 2166136261
    for b in code.encode():
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return f"{h:08x}"


def parse(code):
    """The rule as a dict, or None when it does not make sense."""
    r = {"cs": [], "fl": set(), "s": [], "n": "", "x": "", "i": "", "k": 0}
    if not code or len(code) > 500:
        return None
    for part in code.split(";"):
        m = re.fullmatch(r"([a-zA-Z])([<>])(-?\d{1,8}(?:\.\d{1,3})?)", part)
        if m and m[1] in FIELDS:
            last = r["cs"][-1] if r["cs"] else None
            if last and last[:2] == (m[1], ">") and m[2] == "<":
                r["cs"][-1] = (m[1], "~", last[2], float(m[3]))
            else:
                r["cs"].append((m[1], m[2], float(m[3])))
        elif part in FLAGS:
            r["fl"].add(part)
        elif re.fullmatch(r"s=[A-Z0-9&+-]{1,300}", part):
            r["s"] = [x for x in part[2:].split("+") if x][:30]
        elif re.fullmatch(r"i=[^;]{1,60}", part):
            r["i"] = part[2:]
        elif re.fullmatch(r"k=\d{1,2}", part):
            r["k"] = int(part[2:])
        elif part.startswith("n="):
            r["n"] = part[2:42]
        elif re.fullmatch(r"x=[0-9a-f]{8}", part):
            r["x"] = part[2:]
        else:
            return None
    if len(r["cs"]) > 12 or not (r["cs"] or r["fl"] - {"q"}):
        return None
    return r


def clean(code):
    return ";".join(p for p in code.split(";") if not p.startswith("x="))


def show(k, v):
    v = f"{v:g}" if abs(v) < 1e5 else f"{v:.0f}"
    return f"₹{v} Cr" if k in "tum" else f"₹{v}" if k == "p" else v if k in "rFXP" else f"{v} months" if k == "D" else v + ("x normal" if k in "vjVZ" else "%")


def describe(r):
    nums = [f"{FIELDS[k]} {show(k, v[0])} to {show(k, v[1])}" if op == "~" else f"{FIELDS[k]} {show(k, v[0])} or {'more' if op == '>' else 'less'}" for k, op, *v in r["cs"]]
    if 0 < r["k"] < len(nums):
        nums = [f"At least {r['k']} of these: " + ", ".join(nums)]
    out = nums + [FLAGS[f] for f in "abUq" if f in r["fl"]]
    if r["s"]:
        out.append("only " + ", ".join(r["s"]))
    if r["i"]:
        out.append("sector " + r["i"])
    t = "; ".join(out)
    return t[:1].upper() + t[1:]


def value(s, k):
    q = s.q or {}
    if k in COMPANY:
        return q.get(COMPANY[k])
    if k == "h":
        return None if q.get("off") is None else -measure.adj(q["off"], s.chp)
    if k == "D":
        return None if not q.get("ld") else (E.now().date() - E.datetime.strptime(q["ld"], "%Y-%m-%d").date()).days / 30.44
    if k in "vj":
        now = E.now()
        return s.vol / s.avgvol / (measure.pace(now.hour * 60 + now.minute) if k == "j" else 1) if s.avgvol else None
    if k in measure.KEYS + "F" and k not in "ud":
        return measure.live(k, q.get("z") or {}, s.chp)
    return {"c": lambda: s.chp, "f": lambda: s.move10, "g": lambda: s.gap, "t": lambda: s.cr, "p": lambda: s.lp, "d": lambda: s.offday,
            "O": lambda: None if not s.op else (s.lp / s.op - 1) * 100, "C": lambda: (s.up / s.lp - 1) * 100 if s.up and s.lp else None}[k]()


def match(s, r, ready=True):
    if r["s"] and s.sym not in r["s"] or r["i"] and (s.q or {}).get("g") != r["i"]:
        return False
    need, met = min(r["k"] or 99, len(r["cs"])), 0
    for k, op, *v in r["cs"]:
        x = value(s, k)
        met += x is not None and math.isfinite(x) and (op == "<" or x >= v[0] - 1e-9) and (op == ">" or x <= v[-1] + 1e-9)
    if met < need:
        return False
    for f, k in (("a", "x50"), ("b", "x200")):
        if f in r["fl"]:
            x = (s.q or {}).get(k)
            if x is None or (1 + x / 100) * (1 + s.chp / 100) <= 1:
                return False
    if "U" in r["fl"] and s.at != "U":
        return False
    return not ("q" in r["fl"] and not r["s"] and E.verdict(s, KEEP, ready))


class Bot:
    """Reads what the owner sends to the bot. Nothing is marked as read until the list is safely stored."""

    def __init__(self, token, chat, book):
        self.url, self.chat = f"https://api.telegram.org/bot{token}/", str(chat)
        self.book = book if isinstance(book, dict) and isinstance(book.get("rules"), list) else {"rules": []}
        self.offset, self.replies, self.changed = 0, [], False

    def call(self, method, data):
        try:                                # never let an error show the address: it holds the token
            code, raw = E.fetch(self.url + method, data)
            return json.loads(raw).get("result") if code == 200 else None
        except Exception:
            return None

    def say(self, text):
        self.replies.append(text)

    def name(self):
        if not self.book.get("bot"):
            me = self.call("getMe", {}) or {}
            if me.get("username"):
                self.book["bot"], self.changed = me["username"], True

    def poll(self):
        for u in self.call("getUpdates", {"offset": self.offset, "timeout": 0, "allowed_updates": ["message"]}) or []:
            self.offset = max(self.offset, u["update_id"] + 1)
            m = u.get("message") or {}
            if str((m.get("chat") or {}).get("id")) == self.chat and isinstance(m.get("text"), str):
                self.hear(m["text"].strip())

    def hear(self, t):
        rules = self.book["rules"]
        p = re.fullmatch(r"/start r([\w-]{4,80})", t)
        if p:
            try:
                return self.add(base64.urlsafe_b64decode(p[1] + "=" * (-len(p[1]) % 4)).decode())
            except ValueError:
                return self.say("That rule did not arrive in one piece. Send it again from the page.")
        if t.startswith("/rule "):
            return self.add(t[6:].strip())
        p = re.fullmatch(r"/start x([0-9a-f]{8})|/del_([0-9a-f]{8})", t)
        if p:
            i = p[1] or p[2]
            left = [r for r in rules if r["id"] != i]
            self.say("Rule removed." if len(left) < len(rules) else "That rule is not on the list any more.")
            self.changed |= len(left) < len(rules)
            self.book["rules"] = left
        elif t == "/rules":
            self.say("\n\n".join(f"<b>{html.escape(self.title(r['c']))}</b>\n{html.escape(describe(parse(r['c'])))}\nRemove: /del_{r['id']}" for r in rules) or "You have no rules yet. Make one on the live page, under Alert rules.")

    @staticmethod
    def title(code):
        return parse(code)["n"] or "My rule"

    def add(self, code):
        r = parse(code)
        if not r:
            return self.say("I could not read that rule. Send it again from the page.")
        code = clean(code)
        i = rule_id(code)
        rules = [x for x in self.book["rules"] if x["id"] not in (i, r["x"])]
        if len(rules) >= MOST:
            return self.say(f"You already have {MOST} rules. Remove one first: /rules")
        rules.append({"id": i, "c": code})
        self.book["rules"], self.changed = rules, True
        self.say(f"✅ <b>{html.escape(self.title(code))}</b> is on.\n{html.escape(describe(r))}\n\nYou get a message when a stock meets this, once per stock per day. All your rules: /rules")

    def stored(self):
        """The list is saved: tell Telegram we have read these, then answer."""
        if self.offset:
            self.call("getUpdates", {"offset": self.offset, "timeout": 0, "limit": 1, "allowed_updates": ["message"]})
        self.changed = False
        out, self.replies = self.replies, []
        for t in out:
            self.call("sendMessage", {"chat_id": self.chat, "text": t, "parse_mode": "HTML", "disable_web_page_preview": True})


def ring(e, book, send):
    """Every stock that meets a rule, once a day each. Returns how many messages went out."""
    n = 0
    with e.lock:
        live = [s for s in e.stocks.values() if s.live]
    for x in book["rules"]:
        r = parse(x["c"])
        if not r:
            continue
        pre = f"rule|{x['id']}|"
        before = sum(k.startswith(pre) for k in e.fired)
        if before >= PER_DAY:
            continue
        hits = sorted((s for s in live if pre + s.sym not in e.fired and match(s, r, e.ready)), key=lambda s: -abs(s.chp))
        if not hits:
            continue
        t = E.time.time()
        for s in hits[:PER_DAY - before]:
            e.fired[pre + s.sym] = t
        lines = [f"<b>{E.tv_link(s.sym)}</b> ₹{E.fmt(s.lp)} ({s.chp:+.1f}%)" + (f", {s.vol / s.avgvol:.1f}x volume" if s.avgvol else "") for s in hits[:20]]
        if len(hits) > 20:
            lines.append(f"and {len(hits) - 20} more")
        if before + len(hits) >= PER_DAY:
            lines.append(f"\nThis rule has found {before + len(hits)} stocks today, so it stays quiet until tomorrow. Make it stricter to get fewer.")
        send(f"🔔 <b>{html.escape(r['n'] or 'My rule')}</b>\n" + "\n".join(lines))
        n += 1
    return n
