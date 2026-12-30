"""Every ready-made screen, as a list of plain checks. A stock is on a screen when all its checks pass.

Almost everything is worked out for every stock on every past day at once, so replay() can measure how each
screen really did. Frames are wide: rows = sessions, columns = symbols.
"""
import numpy as np
import pandas as pd


def ema(c, n):
    return c.ewm(span=n, adjust=False, min_periods=n).mean()


class Ctx:
    """Prices plus the averages and ratings that the screens share."""

    def __init__(self, px, listed, small_ok):
        self.O, self.H, self.L, self.C, self.V = (px[k].astype("float32") for k in ("Open", "High", "Low", "Close", "Volume"))
        C, H, L, V = self.C, self.H, self.L, self.V
        self.age = C.notna().cumsum()                                   # sessions since the first price we have
        first = C.notna().idxmax()
        start = C.index[0]
        # "New" = first price is well after our history starts, or the exchange's listing date says so
        self.new = pd.Series({s: bool(first[s] > start + pd.Timedelta(days=20)) and
                              (s not in listed or abs((pd.Timestamp(listed[s]) - first[s]).days) <= 12) for s in C.columns})
        self.newage = self.age.where(np.broadcast_to(self.new.reindex(C.columns).values.astype(bool), self.age.shape), 99999)
        self.ma50, self.ma150, self.ma200 = (C.rolling(n, min_periods=n).mean() for n in (50, 150, 200))
        self.e9, self.e10, self.e20, self.e21, self.e50, self.e200 = (ema(C, n) for n in (9, 10, 20, 21, 50, 200))
        self.vavg = V.rolling(20, min_periods=10).mean().shift(1)
        self.vr = V / self.vavg
        self.turn = (C * V).rolling(20, min_periods=5).median() / 1e7    # Rs crore on a typical day
        self.liquid = (self.turn >= 1) & (C >= 10)
        self.hi52 = H.rolling(252, min_periods=20).max()
        self.lo52 = L.rolling(252, min_periods=20).min()
        self.prevhi = H.shift(1).rolling(252, min_periods=60).max()
        self.off = C / self.hi52 - 1
        base = C.bfill().iloc[0]                                        # young stocks: measure from their first price
        q = [(C / C.shift(n).fillna(base)) for n in (63, 126, 189, 252)]
        raw = (0.4 * q[0] + 0.2 * q[1] + 0.2 * q[2] + 0.2 * q[3]).where((self.age >= 21) & self.liquid)
        self.rs = (raw.rank(axis=1, pct=True) * 98 + 1).round()
        self.small_ok = pd.DataFrame(np.repeat(small_ok.reindex(C.index).fillna(False).values[:, None], C.shape[1], 1), C.index, C.columns)


def btw(d, a, b):
    return (d >= a) & (d <= b)


def within(m, n):
    """True if m was true on any of the last n sessions."""
    return m.astype("float32").rolling(n, min_periods=1).max() > 0


def bounce_count(x, line):
    """How often a stock touched this average, held it and then rose 5%+ within 10 sessions (last 6 months)."""
    touch = (x.L <= line * 1.005) & (x.C >= line) & (line > line.shift(3))
    touch &= ~within(touch.shift(1).fillna(False).astype(bool), 4)
    up = x.H[::-1].rolling(10, min_periods=1).max()[::-1].shift(-1) >= line * 1.05
    return (touch & up).astype("float32").shift(10).rolling(126, min_periods=1).sum()


def kiss(x, line, n):
    held = (x.C.shift(1) > line.shift(1)) & (x.C.shift(2) > line.shift(2)) & (x.C.shift(3) > line.shift(3))
    near = within((x.L <= line * 1.01) & (x.C >= line * 0.995), 2)
    return [("Strong: RS 80 or more", x.rs >= 80), (f"{n}-day average is rising", line > line.shift(5)),
            ("Closed above it for the last 3 sessions", held), ("Touched the line in the last 2 sessions", near),
            ("Still closing above the line", x.C >= line), ("Bounced 5%+ from it 3+ times in 6 months", bounce_count(x, line) >= 3)]


def define(x):
    O, H, L, C, V = x.O, x.H, x.L, x.C, x.V
    liq = ("Trades Rs 1 crore+ on a typical day", x.liquid)
    S = {}

    def add(key, group, name, what, why, checks, event=False):
        S[key] = {"group": group, "name": name, "what": what, "why": why, "event": event, "checks": checks + ([] if key == "new_3m" else [liq])}

    # ---------------------------------------------------------------- Trend
    add("stage2", "Trend", "Stage 2 uptrend", "All seven trend checks pass together", "Tells you the stock is healthy. One check can pass by luck; seven rarely do.", [
        ("Price above its 150 and 200-day averages", (C > x.ma150) & (C > x.ma200)), ("150-day above 200-day", x.ma150 > x.ma200),
        ("200-day rising for a month", x.ma200 > x.ma200.shift(21)), ("50-day above 150 and 200-day", (x.ma50 > x.ma150) & (x.ma50 > x.ma200)),
        ("Price above its 50-day", C > x.ma50), ("30%+ above its yearly low", C >= x.lo52 * 1.3), ("Within 25% of its yearly high", x.off >= -.25)])
    add("ema_stack", "Trend", "Averages in order", "Price > 10 > 20 > 50 > 200 EMA, RS 90+", "Short and long-term buyers agree, so the move tends to be smoother.", [
        ("Price above the 10 EMA", C > x.e10), ("10 above 20 EMA", x.e10 > x.e20), ("20 above 50 EMA", x.e20 > x.e50), ("50 above 200 EMA", x.e50 > x.e200), ("RS 90 or more", x.rs >= 90)])
    add("rs_leaders", "Trend", "Strength leaders", "RS 90+ and within 10% of the yearly high", "Most useful on bad days: these are the stocks refusing to fall.", [
        ("RS 90 or more", x.rs >= 90), ("Within 10% of its yearly high", x.off >= -.10)])
    cross = (x.e10 > x.e20) & (x.e10.shift(1) <= x.e20.shift(1))
    add("ema_cross", "Trend", "10 crosses 20 EMA", "Fresh cross in the last 5 sessions, near the high", "An early sign that a resting leader is moving again.", [
        ("10 EMA crossed above the 20 EMA in 5 sessions", within(cross, 5) & (x.e10 > x.e20)), ("Within 5% of its yearly high", x.off >= -.05)], True)
    r_hi, r_lo = H.rolling(126).max(), L.rolling(126).min()
    add("early_up", "Trend", "Early uptrend", "A long decline that has stopped", "You are early, so there is less proof. RS only has to be 50+.", [
        ("150-day fell or went flat over the past year", x.ma150.shift(20) <= x.ma150.shift(200) * 1.02), ("150-day has stopped falling", x.ma150 >= x.ma150.shift(20) * .995),
        ("Price above its 150-day", C > x.ma150), ("In the top quarter of its 6-month range", C >= r_lo + .75 * (r_hi - r_lo)), ("RS 50 or more", x.rs >= 50)])
    # ---------------------------------------------------------------- Breakouts
    add("near_high", "Breakouts", "Near the 52-week high", "Within 5% of the yearly high, RS 90+", "Almost everyone who bought this year is in profit, so few are waiting to get out.", [
        ("Within 5% of its yearly high", x.off >= -.05), ("Not above it yet", C <= x.prevhi), ("RS 90 or more", x.rs >= 90)])
    add("high_vol", "Breakouts", "52-week high on volume", "Closed above the yearly high on 1.5x volume", "Heavy volume means a lot of money agrees with the move.", [
        ("Closed above its previous yearly high", C > x.prevhi), ("Volume 1.5x normal or more", x.vr >= 1.5)], True)
    add("vol_surge", "Breakouts", "Volume surge in a leader", "2x volume on an up day, RS 90+", "Volume can speak before price. Open the filings and see what happened.", [
        ("Volume 2x normal or more", x.vr >= 2), ("Closed up on the day", C > C.shift(1)), ("RS 90 or more", x.rs >= 90)], True)
    ath = H.shift(1).expanding(min_periods=252).max()                     # highest price in our 5 years before today
    old = (ath == ath.shift(251)) & ath.notna()
    first_over = (C > ath) & old
    my = pd.DataFrame(False, C.index, C.columns)
    for k in range(5):                                                    # first close above it within 5 sessions, still above
        my |= first_over.shift(k, fill_value=False) & (C > ath.shift(k))
    add("multi_year", "Breakouts", "Multi-year breakout", "First close above a high that stood for a year or more", "People stuck at the old high have finally been able to sell. That wall is mostly gone.", [
        ("Broke a 1-year+ old high within 5 sessions, and still above it", my), ("Volume 1.5x normal on one of those days", within(x.vr >= 1.5, 5))], True)
    hc = C.shift(1).rolling(750, min_periods=252).max()
    add("strict", "Breakouts", "Strict breakout", "3-year closing high, 2x volume, healthy small caps", "Often empty, on purpose. A good filter can say: nothing today.", [
        ("Highest close in 3 years", C > hc), ("The old high stood for a year or more", hc == hc.shift(251)), ("Volume 2x normal or more", x.vr >= 2),
        ("Trades Rs 5 crore+ on a typical day", x.turn >= 5), ("Small caps are above their 200-day average", x.small_ok)], True)
    plh = H.shift(1).expanding(min_periods=15).max()
    add("post_list", "Breakouts", "Post-listing high", "Listed within 2 years, at or through its listing-era high", "Above this line everyone who bought after listing is in profit.", [
        ("Listed within about 2 years", x.newage <= 504), ("That high stood 15+ sessions", plh == plh.shift(14)),
        ("Within 3% below it, or just above on 1.5x volume", ((C <= plh) & (C >= plh * .97)) | ((C > plh) & (x.vr >= 1.5)))])
    pivot = H.shift(5).rolling(55, min_periods=30).max()
    add("pivot", "Breakouts", "Strong, just under the pivot", "RS 90+ and within 5% below the top of its base", "Ready to move. Check the results date: it can jump either way.", [
        ("RS 90 or more", x.rs >= 90), ("Within 5% below the top of its base", (C <= pivot) & (C >= pivot * .95)), ("Above its 50-day average", C > x.ma50)])
    S["drift"] = {"group": "Breakouts", "name": "Results drift", "what": "Sales up 15%+, profit up 20%+, and the results-day jump held",
                  "why": "Big funds need weeks to buy, so price can keep drifting after good results.", "event": False, "checks": None}
    lvl = H.shift(1).rolling(50, min_periods=50).max()
    rt = pd.DataFrame(False, C.index, C.columns)
    for k in range(4, 26):
        lk = lvl.shift(k)
        rt |= (C.shift(k) > lk) & (C.shift(k + 1) <= lk) & (H.rolling(k).max() >= lk * 1.05) & (C >= lk * .985) & (C <= lk * 1.03)
    add("retest", "Breakouts", "Breakout retest", "Broke out, rose 5%+, now back at the same level", "A second chance with a clear line to judge by. If it doesn't hold, the breakout failed.", [
        ("Broke a 50-day high 4 to 25 sessions ago, rose 5%+ and is back at that level", rt), ("Above its 50-day average", C > x.ma50), ("RS 70 or more", x.rs >= 70)])
    # ---------------------------------------------------------------- Bases
    r15 = H.rolling(15).max() / L.rolling(15).min() - 1
    add("tight", "Bases", "Tight base", "15 sessions inside a 12% range, near the high", "It has come a long way, and still nobody is in a hurry to sell.", [
        ("15 sessions inside a 12% range", r15 <= .12), ("Within 10% of its yearly high", x.off >= -.10), ("RS 70 or more", x.rs >= 70)])
    h2, l2 = H.rolling(20).max(), L.rolling(20).min()
    r2, r1 = h2 / l2 - 1, (h2 / l2 - 1).shift(20)
    v2 = V.rolling(20).mean()
    add("vcp", "Bases", "VCP (swings getting smaller)", "Second half of the base is quieter in price and volume", "Like a spring being pressed: sellers are running out.", [
        ("Second half moves 30%+ less than the first", r2 <= .7 * r1), ("First half swung 12% or more", r1 >= .12), ("Volume is drying up", v2 < v2.shift(20)),
        ("Last 10 sessions inside 10%", H.rolling(10).max() / L.rolling(10).min() - 1 <= .10), ("Within 15% of its yearly high", x.off >= -.15), ("Above its 150-day average", C > x.ma150), ("RS 70 or more", x.rs >= 70)])
    S["cup"] = {"group": "Bases", "name": "Cup with handle", "what": "12-50% dip, a rounded recovery, then a small drift", "why": "The handle shakes out the last impatient holders. Watch the cup's right edge.", "event": False, "checks": None}
    S["ihs"] = {"group": "Bases", "name": "Inverse head and shoulders", "what": "Three lows, the middle one deepest", "why": "Sellers tried once more and couldn't make a new low. Watch the neckline.", "event": False, "checks": None}
    pk = H.expanding(min_periods=252).max()
    bt, bb = H.shift(5).rolling(240, min_periods=240).max(), L.rolling(245, min_periods=240).min()
    tests = ((H >= bt * .97) & ~within((H >= bt * .97).shift(1, fill_value=False), 10)).astype("float32").rolling(240, min_periods=60).sum()
    add("box", "Bases", "Box after a fall", "Fell 30%+, went sideways a year, now at the top", "Everyone has forgotten it. The scanner hasn't.", [
        ("Box top is 30%+ below its old peak", bt <= pk * .7), ("About a year inside one range (60% or less)", bt / bb - 1 <= .6), ("Tested the top at least twice", tests >= 2),
        ("Within 4% of the top, or just above it on volume", ((C >= bt * .96) & (C <= bt)) | ((C > bt) & (C <= bt * 1.08) & (x.vr >= 1.5)))])
    fh = H.where(x.newage <= 252).expanding(min_periods=1).max()
    add("ipo_base", "Bases", "First base after listing", "Resting 9+ sessions, 8-35% under its first high", "A new stock's first proper rest.", [
        ("Listed within a year", x.newage <= 252), ("No new high for 9+ sessions", fh == fh.shift(8)), ("Rest is 8 to 35% deep", btw(L.rolling(9).min() / fh - 1, -.35, -.08)),
        ("Back within 20% of that high", C >= fh * .8)])
    # ---------------------------------------------------------------- New listings
    add("new_3m", "New listings", "Listed in the last 3 months", "Every new listing we have prices for", "Most people stop looking after listing day.", [("Listed within about 3 months", x.newage <= 63)])
    tp = (H + L + C) / 3
    av = ((tp * V).cumsum() / V.cumsum()).where(x.newage <= 504)
    x.avwap = av
    add("avwap_x", "New listings", "Crossed average cost", "Moved above its listing AVWAP in 2 sessions", "The average buyer since listing has just moved into profit.", [
        ("Listed within about 2 years", btw(x.newage, 8, 504)), ("Crossed above the AVWAP in 2 sessions", within((C > av) & (C.shift(1) <= av.shift(1)), 2) & (C > av))], True)
    add("avwap_k", "New listings", "Kissed average cost and lifted", "Touched its listing AVWAP, held, and turned up", "Price came back to the average cost and buyers were ready.", [
        ("Listed within about 2 years", btw(x.newage, 8, 504)), ("Touched the AVWAP in 3 sessions", within(L <= av * 1.01, 3)), ("Never closed below it in 5 sessions", ~within(C < av, 5)), ("Closed up on the day", C > C.shift(1))])
    # ---------------------------------------------------------------- Pullbacks
    add("kiss9", "Pullbacks", "Kiss of the 9 EMA", "A leader back at its 9-day line, with a record of bouncing", "You are not guessing whether it respects this line.", kiss(x, x.e9, 9))
    add("kiss21", "Pullbacks", "Kiss of the 21 EMA", "Same idea on the slower line", "Deeper pullback, seen less often.", kiss(x, x.e21, 21))
    green = C > O
    imp = pd.DataFrame(False, C.index, C.columns)
    zone = pd.DataFrame(np.nan, C.index, C.columns, dtype="float32")
    for n in (1, 2, 3, 4):
        allg = green.astype("float32").rolling(n).sum() == n
        st = O.shift(n - 1)
        hit = allg & (C / st >= 1.10)
        for k in range(3, 26):
            z = st.shift(k)
            m = hit.shift(k, fill_value=False) & (L <= z * 1.04) & (C >= z * .97) & (C <= z * 1.06) & (L.rolling(k).min() >= z * .95)
            zone = zone.where(~m | zone.notna(), z)
            imp |= m
    x.zone = zone
    add("impulse", "Pullbacks", "Impulse pullback", "Jumped 10%+ in 1-4 green candles, now back where it began", "Be most careful here: most of these never reach the top of the jump again.", [
        ("10%+ jump within 25 sessions, now back at its start", imp), ("RS 80 or more", x.rs >= 80), ("Trades Rs 20 crore+ on a typical day", x.turn >= 20)])
    r3 = (C / C.shift(63) - 1).where(x.liquid).rank(axis=1, pct=True)
    add("dip", "Pullbacks", "Leader that just dipped", "Top 10% of the last 3 months, down 5%+ in 3 sessions", "Everyone likes a leader until it falls for three days.", [
        ("In the top 10% for 3-month return", r3.shift(3) >= .9), ("Down 5%+ in 3 sessions", C / C.shift(3) - 1 <= -.05), ("Still above its 50-day average", C > x.ma50),
        ("Trades Rs 5 crore+ on a typical day", x.turn >= 5), ("Small caps are above their 200-day average", x.small_ok)], True)
    for s in S.values():
        if s["checks"]:
            m = None
            for _, c in s["checks"]:
                m = c.astype(bool) if m is None else m & c.astype(bool)
            s["mask"] = m
    return S


# -------------------------------------------------------------------- shapes read one stock at a time (latest day only)
def cup(h, l, c, v):
    """Right edge of a cup with handle, or None. Arrays are the latest ~250 sessions."""
    n = len(c)
    if n < 60:
        return None
    best = None
    for hl in range(4, 21):                                 # handle length
        r = n - hl - 1
        for w in range(30, min(180, r), 5):
            a = r - w
            seg = h[max(0, a - 5):a + 6]
            left = seg.max()
            edge = h[max(a + 10, r - 4):r + 1].max()
            low = l[a:r + 1].min()
            depth = 1 - low / left
            if not .12 <= depth <= .5 or edge < left * .92 or edge > left * 1.08:
                continue
            li = a + int(l[a:r + 1].argmin())
            if not .25 <= (li - a) / w <= .75:
                continue
            if (c[a:r + 1] < low + (left - low) / 3).mean() < .2:    # spent time at the bottom, not a V
                continue
            hd = 1 - l[r + 1:].min() / edge
            if not .02 <= hd <= .12 or hd > depth / 2 or l[r + 1:].min() < low + (edge - low) / 2:
                continue
            if c[-1] < edge * .95 or c[-1] > edge * 1.05 or edge < h.max() * .85:
                continue
            best = max(best or (0, 0, 0, 0), (w, float(edge), float(depth), hl))
    return best


def ihs(h, l, c):
    """(neckline, three lows) of an inverse head and shoulders, or None."""
    n = len(c)
    if n < 60:
        return None
    piv = [i for i in range(5, n - 3) if l[i] == l[i - 5:i + 4].min()]
    piv = [i for k, i in enumerate(piv) if k == 0 or i - piv[k - 1] > 3][-8:]
    for z in range(len(piv) - 1, 1, -1):
        for y in range(z - 1, 0, -1):
            for x in range(y - 1, -1, -1):
                a, b, d = piv[x], piv[y], piv[z]
                if not (8 <= b - a <= 70 and 8 <= d - b <= 70 and n - d <= 40):
                    continue
                if not (l[b] < l[a] * .97 and l[b] < l[d] * .97 and abs(l[a] / l[d] - 1) <= .12):
                    continue
                neck = max(h[a:b + 1].max(), h[b:d + 1].max())
                if min(h[a:b + 1].max(), h[b:d + 1].max()) < neck * .92 or h[max(0, a - 60):a + 1].max() < neck * 1.12:
                    continue
                if neck * .97 <= c[-1] <= neck * 1.05:
                    return float(neck), [float(l[a]), float(l[b]), float(l[d])]
    return None


# -------------------------------------------------------------------- does it work?
def replay(x, S, bars, hold=20):
    """Buy at the next open after a stock first appears, sell at the close 20 sessions later. Compared with the
    average liquid stock over the same days, and split by the colour of the last two finished weeks."""
    C, O = x.C, x.O
    fwd = (C.shift(-hold) / O.shift(-1) - 1).where(x.liquid)
    fwd = fwd.clip(upper=3)
    bench = fwd.mean(axis=1)
    start = max(260, len(C) - 760)
    out = {}
    for k, s in S.items():
        m = s.get("mask")
        if m is None or k == "new_3m":
            continue
        on = m & ~within(m.shift(1, fill_value=False), 10)
        on = on.iloc[start:len(C) - hold - 1]
        if s["event"] or True:
            f = fwd.reindex(on.index).where(on)
        r = f.stack().dropna()
        if len(r) < 30:
            out[k] = {"n": int(len(r))}
            continue
        d = r.index.get_level_values(0)
        ex = r.values - bench.reindex(d).values
        col = bars.reindex(d).values
        rec = {"n": int(len(r)), "win": round(float((r > 0).mean() * 100)), "avg": round(float(r.mean() * 100), 1), "med": round(float(r.median() * 100), 1), "ex": round(float(np.nanmean(ex) * 100), 1)}
        for lab in ("GG", "RR", "MX"):
            z = r.values[col == lab]
            if len(z) >= 30:
                rec[lab] = {"n": int(len(z)), "win": round(float((z > 0).mean() * 100)), "avg": round(float(z.mean() * 100), 1)}
        out[k] = rec
    return out
