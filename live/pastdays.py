"""Every rule condition, worked out for each of the last 40 market days, so a rule can be tested on the live page.

Runs after the nightly data update and publishes one file, past.bin, to the `tests` branch. The file is gzip:
  4 bytes   length of the header
  header    JSON: days, stocks, letters, and what each number was multiplied by
  numbers   int16, letter by letter, day by day, stock by stock. -32768 = not known
  prices    float32: closing prices, then ₹ crore traded that day, then ₹ crore on a usual day
"""
import array
import gzip
import json
import statistics
import struct
import sys
import tempfile
import urllib.request
import zipfile

import engine as E
import measure

DAYS = 40
TODAY = "cOgdv"                 # from the day's own candle
LETTERS = TODAY + "hr" + measure.WITH_TODAY + measure.FIXED + "F" + "U"
HUNDRED = "vVZ"                 # the rest is kept to one decimal
NONE = -32768


def day(d, i):
    """{letter: value} at the close of candle i, knowing only what was known then."""
    o, h, l, c, v = (d[k] for k in "ohlcv")
    if not c[i] or not c[i - 1] or i < 21:
        return None
    a = max(0, i - 300)
    past = [x[a:i] for x in (h, l, c, v)]
    z = measure.numbers(*past)
    chp = (c[i] / c[i - 1] - 1) * 100
    usual = sum(x or 0 for x in v[i - 20:i]) / 20
    r = {k: measure.live(k, z, chp) for k in measure.WITH_TODAY + measure.FIXED + "F"}
    hi = max(x or 0 for x in h[max(0, i - 252):i])
    r.update(c=chp, O=(c[i] / o[i] - 1) * 100 if o[i] else None, g=(o[i] / c[i - 1] - 1) * 100 if o[i] else None,
             d=max(0, (1 - c[i] / h[i]) * 100) if h[i] else None, v=(v[i] or 0) / usual if usual else None, h=(1 - c[i] / hi) * 100 if hi else None)
    turn = statistics.median((x or 0) * (y or 0) / 1e7 for x, y in zip(c[i - 20:i], v[i - 20:i]))
    at = lambda n: c[max(0, i - n)] or c[i]
    r["raw"] = .4 * c[i] / at(63) + .2 * c[i] / at(126) + .2 * c[i] / at(189) + .2 * c[i] / at(252) if turn >= 1 and c[i] >= 10 else None
    r["U"] = 0
    return r, c[i], c[i] * (v[i] or 0) / 1e7, turn


def build(z):
    names = {n.split("/", 1)[1]: n for n in z.namelist() if "/" in n}
    get = lambda n: json.loads(z.read(names[n]))
    bands, book = get("state/bands.json"), {}
    for n in names:
        if n.startswith("data/c/") and n.endswith(".json"):
            try:
                d = get(n)["d"]
            except (KeyError, ValueError, TypeError):
                continue
            if d.get("c") and len(d["c"]) > 30:
                book[n[7:-5]] = d
    seen = {}
    for d in book.values():
        for t in d["t"][-DAYS - 5:]:
            seen[t] = seen.get(t, 0) + 1
    days = [t for t in sorted(seen) if seen[t] > len(book) * .5][-DAYS:]
    rows = {}
    for s, d in book.items():
        where = {t: i for i, t in enumerate(d["t"])}
        got = [day(d, where[t]) if t in where and where[t] else None for t in days]
        known = [x for x in got if x]
        if known and max(x[3] for x in known) >= .5:
            band = bands.get(s)
            for x in known:             # closed at the day's high, and as far up as the circuit allows
                x[0]["U"] = int(bool(band) and x[0]["c"] >= band - .35 and (x[0]["d"] or 0) < .01)
            rows[s] = got
    syms = sorted(rows)
    for i in range(len(days)):          # strength rating: each stock's place among all of them that day
        order = sorted((rows[s][i][0]["raw"], s) for s in syms if rows[s][i] and rows[s][i][0]["raw"])
        for p, (_, s) in enumerate(order, 1):
            rows[s][i][0]["r"] = round(p / len(order) * 98 + 1)
    out = array.array("h")
    for k in LETTERS:
        m = 100 if k in HUNDRED else 10
        for i in range(len(days)):
            for s in syms:
                x = rows[s][i][0].get(k) if rows[s][i] else None
                out.append(NONE if x is None else max(-32767, min(32767, round(x * m))))
    price = array.array("f")
    for j in (1, 2, 3):
        for i in range(len(days)):
            price.extend(rows[s][i][j] if rows[s][i] else float("nan") for s in syms)
    head = json.dumps({"days": days, "s": syms, "k": LETTERS, "hundred": HUNDRED}, separators=(",", ":")).encode()
    head += b" " * (-(len(head) + 4) % 4)
    pad = b"\0" * (-len(out) * 2 % 4)
    return struct.pack("<I", len(head)) + head + out.tobytes() + pad + price.tobytes(), days, syms


def main(target, source=None):
    with tempfile.TemporaryFile() as f:
        if not source:
            with urllib.request.urlopen(urllib.request.Request(E.SCREENER, headers={"User-Agent": E.UA}), timeout=90) as r:
                while part := r.read(1 << 18):
                    f.write(part)
        raw, days, syms = build(zipfile.ZipFile(source or f))
    with open(target, "wb") as f:
        f.write(gzip.compress(raw, 9, mtime=0))
    print(len(syms), "stocks,", len(days), "days,", days[0], "to", days[-1])


if __name__ == "__main__":
    main(*sys.argv[1:3])
