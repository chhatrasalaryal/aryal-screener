"""The numbers that alert rules can check. One letter each, the same in rules.py and on the live page.

numbers()  from a stock's finished daily candles: once a night, and for every past day in pastdays.py
live()     brings them up to this minute, with today's change
"""
import math

MOVES = {"W": 5, "M": 21, "N": 42, "Q": 63, "H": 126, "Y": 252}        # change over so many trading days
WITH_TODAY = "WMNQHYLzyeEABw"   # percent away from a fixed price, so today's change counts too
FIXED = "RiTZVKG"               # finished days only
KEYS = WITH_TODAY + FIXED + "ud"   # u, d: average rise and fall, for RSI
PACE = ((0, 0), (15, .09), (30, .15), (60, .24), (120, .37), (180, .47), (240, .57), (300, .70), (345, .85), (375, 1))


def numbers(h, l, c, v):
    """Lists, oldest first, without today. Missing values are left out of the answer."""
    n, out = len(c), {}
    if n < 2 or None in c or not all(c):
        return out
    last = c[-1]
    pct = lambda base: round((last / base - 1) * 100, 2) if base else None
    hi, lo = [a or b for a, b in zip(h, c)], [a or b for a, b in zip(l, c)]
    for k, d in MOVES.items():
        if n >= d:
            out[k] = pct(c[-d])
    if n >= 200:
        out["L"] = pct(min(lo[-252:]))
    out["w"] = pct(hi[-1])
    for k, d in (("z", 20), ("y", 50)):
        if n >= d:
            out[k] = pct(max(hi[-d:]))
    for k, d in (("e", 9), ("E", 21)):
        if n >= d * 3:
            e, a = c[0], 2 / (d + 1)
            for x in c:
                e += a * (x - e)
            out[k] = pct(e)
    for k, d in (("A", 50), ("B", 200)):
        if n >= d:
            out[k] = pct(sum(c[-d:]) / d)
    if n >= 21:                         # the biggest rise from a low to a later high within three months
        low, top = lo[-min(63, n)], 0.0
        for a, b in zip(hi[-63:], lo[-63:]):
            top = max(top, a / low - 1)
            low = min(low, b)
        out["R"] = round(top * 100, 1)
    for k, d in (("i", 10), ("T", 20)):
        if n >= d:
            out[k] = round((max(hi[-d:]) / min(lo[-d:]) - 1) * 100, 1)
    if n >= 20:
        out["G"] = round(sum(a / b - 1 for a, b in zip(hi[-20:], lo[-20:])) * 5, 2)
        usual = sum(x or 0 for x in v[-20:]) / 20
        if usual:
            out["V"] = round((v[-1] or 0) / usual, 2)
        before = sum(x or 0 for x in v[-55:-5]) / len(v[-55:-5])
        if before:
            out["Z"] = round(sum(x or 0 for x in v[-5:]) / 5 / before, 2)
    out["K"] = pct(c[-2])
    if n >= 30:
        u = d = 0.0
        for i in range(1, n):
            x, a = c[i] - c[i - 1], 1 / min(i, 14)
            u += a * (max(x, 0) - u)
            d += a * (max(-x, 0) - d)
        out["u"], out["d"] = round(u / last * 100, 4), round(d / last * 100, 4)
    return {k: x for k, x in out.items() if x is not None and math.isfinite(x)}


def adj(x, chp):
    return ((1 + x / 100) * (1 + chp / 100) - 1) * 100


def live(k, z, chp):
    """The value of letter k now, from numbers() and today's change. None when it is not known."""
    if k == "F":
        if z.get("u") is None or z.get("d") is None:
            return None
        u, d = z["u"] * 13 + max(chp, 0), z["d"] * 13 + max(-chp, 0)
        return 100 * u / (u + d) if u + d else 50.0
    x = z.get(k)
    return None if x is None else adj(x, chp) if k in WITH_TODAY else x


def pace(minute):
    """The share of a normal day's volume that is usually done by this minute of the day. A rough guide."""
    m = minute - 555
    if m >= 375:
        return 1.0
    for (a, x), (b, y) in zip(PACE, PACE[1:]):
        if m <= b:
            return max(x + (y - x) * (m - a) / (b - a), .03)
    return 1.0
