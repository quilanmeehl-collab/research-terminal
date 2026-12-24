"""Day habits: how the days of a stock usually go between the 9:30 open and the 4:00 close, counted in its own past.

Does a gap close the same day, what is still likely at this time of the day, which end of the first hour gets passed, what happens at
yesterday's high and low, for futures also at the night's, and how big days with big news are. Every answer is "so many of 100 past days".

Tried out before it was built, on 2,580 days each of the Nasdaq 100 and the S&P 500 from 2010 to 2020: the numbers hold from one half of the
years to the other, and the same hours with the direction of each one decided by a coin give nearly the same numbers (LONG_TEST). So the
habits say how far prices get in a day and when, not which way. The page says that too and shows the coin next to the real count.

An hour table is an array of days by 7 for each of open, high, low and close: 9:30, 10:30 ... 3:30, the last one is half an hour.
A daily row is [date "2026-12-22", open, high, low, close]."""
import datetime as dt

import numpy as np
import requests

import rt_functions as F
import rt_plan as P
import rt_reach as R

HOURS = ("9:30", "10:30", "11:30", "12:30", "1:30", "2:30", "3:30")
SIZES = ((.1, .25, "Small"), (.25, .5, "Medium"), (.5, 1, "Big"), (1, 99, "Very big"))      # a gap, in normal days
THIRDS = ("bottom", "middle", "top")
LEAST = 30             # days needed before "of 100" means anything
FUND = {"NQ=F": "QQQ", "MNQ=F": "QQQ", "ES=F": "SPY", "MES=F": "SPY", "YM=F": "DIA", "MYM=F": "DIA", "RTY=F": "IWM", "M2K=F": "IWM"}
FUND_WORDS = {"QQQ": "the Nasdaq 100", "SPY": "the S&P 500", "DIA": "the Dow", "IWM": "the Russell 2000"}
INDEX = {"^NDX": "QQQ", "^IXIC": "QQQ", "^GSPC": "SPY", "^SPX": "SPY", "^DJI": "DIA", "^RUT": "IWM"}
# the long test: medium gaps closed, only one end of the first hour passed, high or low in after the first hour. Real days and the coin
LONG_TEST = {"days": 5160, "gap": [56, 53], "one": [71, 72], "ends": [75, 76]}


# ------------------------------------------------------------------ the sums
def pct_(x):
    return round(float(np.mean(x)) * 100) if len(x) else None


def hour_table(ts, px, skip=""):
    """Full days only (a short day has other hours): {"days": [...], "o", "h", "l", "c"}. skip: a day that is not over yet."""
    by = {}
    for x, p in zip(ts, px):
        a = dt.datetime.fromtimestamp(int(x), P.ET)
        m = a.hour * 60 + a.minute - 570
        if 0 <= m < 390:
            by.setdefault(a.date().isoformat(), {}).setdefault(m // 60, []).append(p)
    days = sorted(d for d, v in by.items() if len(v) == 7 and d != skip)
    tab = np.array([[[v[k][0][0], max(p[1] for p in v[k]), min(p[2] for p in v[k]), v[k][-1][3]] for k in range(7)] for v in (by[d] for d in days)], float).reshape(-1, 7, 4)
    return {"days": days, "o": tab[:, :, 0], "h": tab[:, :, 1], "l": tab[:, :, 2], "c": tab[:, :, 3]}


def coin(tab, seed):
    """The same days, every hour turned upside down or not by a coin. What is left is how much it moves, without any direction."""
    o, h, l, c = (tab[k] for k in "ohlc")
    was = np.c_[o[:, 0], c[:, :-1]]
    up, down, step = h - was, l - was, c - was
    flip = np.random.default_rng(seed).random(h.shape) < .5
    c2 = o[:, :1] + np.cumsum(np.where(flip, -step, step), 1)
    w2 = np.c_[o[:, 0], c2[:, :-1]]
    return {"days": tab["days"], "o": np.c_[o[:, 0], c2[:, :-1]], "h": w2 + np.where(flip, -down, up), "l": w2 + np.where(flip, -up, down), "c": c2}


def gaps(rows, n=20):
    """{day: (gap in normal days, closed the same day, the close before)}. A normal day is the average high to low of the n days before."""
    rng, out = np.cumsum([0] + [r[2] - r[3] for r in rows]), {}
    for i in range(n, len(rows)):
        z = float(rng[i] - rng[i - n]) / n
        d, o, h, l, _ = rows[i]
        was = rows[i - 1][4]
        if z > 0 and was > 0:
            g = (o - was) / z
            out[d] = (g, l <= was if g > 0 else h >= was, was)
    return out


def size_of(g):
    """Which of SIZES a gap is, or None when there is none to speak of."""
    return next((i for i, (a, b, _) in enumerate(SIZES) if a <= abs(g) < b), None)


def gap_counts(gp, days=None):
    """[{"up": [days, closed], "down": [...]} for every size]."""
    out = [{"up": [0, 0], "down": [0, 0]} for _ in SIZES]
    for d in days if days is not None else gp:
        if d in gp:
            g, shut, _ = gp[d]
            i = size_of(g)
            if i is not None:
                r = out[i]["up" if g > 0 else "down"]
                r[0] += 1
                r[1] += bool(shut)
    return out


def gap_hours(tab, gp, sizes):
    """For gaps of these sizes, both ways: the hour in which each one closed (0 to 6), 9 for the ones that stayed open."""
    out = []
    for i, d in enumerate(tab["days"]):
        if d in gp and size_of(gp[d][0]) in sizes:
            g, _, was = gp[d]
            hit = tab["l"][i] <= was if g > 0 else tab["h"][i] >= was
            out.append(int(hit.argmax()) if hit.any() else 9)
    return np.array(out, int)


def first_hour(tab):
    """[one end passed later, both, neither] of 100 days, and what followed when one end was passed first:
    [days, closed beyond it, passed the other end too] for the top and for the bottom."""
    h, l, c = tab["h"], tab["l"], tab["c"]
    up, dn = h[:, 1:] > h[:, :1], l[:, 1:] < l[:, :1]
    u, d = up.any(1), dn.any(1)
    fu, fd = np.where(u, up.argmax(1), 9), np.where(d, dn.argmax(1), 9)
    a, b = fu < fd, fd < fu                                   # both within the same hour: nobody can tell which came first
    return {"share": [pct_(u ^ d), pct_(u & d), pct_(~u & ~d)], "top": [int(a.sum()), pct_(c[a, -1] > h[a, 0]), pct_(d[a])],
            "bottom": [int(b.sum()), pct_(c[b, -1] < l[b, 0]), pct_(u[b])]}


def later_out(tab, k):
    """Of the days still inside the first hour's range after k full hours, how many left it later."""
    h, l = tab["h"], tab["l"]
    inside = (h[:, 1:k].max(1) <= h[:, 0]) & (l[:, 1:k].min(1) >= l[:, 0]) if k > 1 else np.ones(len(h), bool)
    out = (h[:, k:].max(1) > h[:, 0]) | (l[:, k:].min(1) < l[:, 0])
    return [int(inside.sum()), pct_(out[inside])]


def ends(tab):
    """In which hour the high and the low of the day were made, and on how many days one of the two was in after each hour."""
    hi, lo = tab["h"].argmax(1), tab["l"].argmin(1)
    return {"made": [round(float((np.mean(hi == k) + np.mean(lo == k)) * 50)) for k in range(7)], "in": [pct_((hi <= k) | (lo <= k)) for k in range(7)]}


def still(tab, k):
    """After k full hours, for a price in the bottom, middle and top third of the day's range so far: [days, a new high came later, a new low]."""
    h, l, c = tab["h"], tab["l"], tab["c"]
    top, bot = h[:, :k].max(1), l[:, :k].min(1)
    x = third(c[:, k - 1], bot, top)
    nh, nl = h[:, k:].max(1) > top, l[:, k:].min(1) < bot
    return [[int((x == i).sum()), pct_(nh[x == i]), pct_(nl[x == i])] for i in range(3)]


def third(price, low, high):
    """0, 1 or 2: the bottom, middle or top third of a range."""
    x = np.clip(np.floor((price - low) / np.maximum(high - low, 1e-9) * 3), 0, 2)
    return x.astype(int) if isinstance(price, np.ndarray) else int(x)


def yesterday(rows):
    """For days that opened inside, above and below the range of the day before: [days, touched its high, its low, both, neither] of 100."""
    out = {"inside": [], "above": [], "below": []}
    for a, b in zip(rows, rows[1:]):
        o, h, l = b[1:4]
        out["above" if o > a[2] else "below" if o < a[3] else "inside"].append((l <= a[2] <= h, l <= a[3] <= h))
    res = {}
    for k, v in out.items():
        x = np.array(v, bool).reshape(-1, 2)
        res[k] = [len(x), pct_(x[:, 0]), pct_(x[:, 1]), pct_(x.all(1)), pct_(~x.any(1))]
    return res


def nights(ts, px):
    """Futures: did the price go above the high or below the low of the night (6 pm to 9 am) between 9 am and 4 pm?
    [days, above, below, both, neither] of 100 for a price in the bottom, middle and top third of the night's range at 9 am, and for all days."""
    by = {}
    for x, p in zip(ts, px):
        a = dt.datetime.fromtimestamp(int(x), P.ET)
        if a.hour >= 18 or a.hour < 9:
            by.setdefault((a + dt.timedelta(hours=6)).date(), ([], []))[0].append(p)
        elif a.hour < 16:
            by.setdefault(a.date(), ([], []))[1].append(p)
    rows = []
    for d, (n, s) in sorted(by.items()):
        if len(n) >= 13 and len(s) >= 7:
            hi, lo = max(p[1] for p in n), min(p[2] for p in n)
            rows.append((third(n[-1][3], lo, hi), max(p[1] for p in s) > hi, min(p[2] for p in s) < lo))
    x = np.array(rows, int).reshape(-1, 3)
    one = lambda q: [int(q.sum()), pct_(x[q, 1]), pct_(x[q, 2]), pct_((x[q, 1] & x[q, 2])), pct_((x[q, 1] | x[q, 2]) == 0)]
    return [one(x[:, 0] == i) for i in range(3)] + [one(np.ones(len(x), bool))]


def news_days(rows, dates, n=20, most=24):
    """[{name, days, times a normal day, how many closed up, high to low in %}] for the last days with each kind of news."""
    at, out = {r[0]: i for i, r in enumerate(rows)}, []
    for name, ds in dates.items():
        idx = [at[d] for d in sorted(ds) if d in at and at[d] >= n][-most:]
        if len(idx) < 8:
            continue
        size = [(rows[i][2] - rows[i][3]) / (sum(r[2] - r[3] for r in rows[i - n:i]) / n) for i in idx]
        out.append({"name": name, "n": len(idx), "times": round(float(np.mean(size)), 2), "up": sum(rows[i][4] > rows[i - 1][4] for i in idx),
                    "pct": round(float(np.mean([(rows[i][2] - rows[i][3]) / rows[i - 1][4] for i in idx])) * 100, 2)})
    return out


# ------------------------------------------------------------------ prices and dates
def past_releases(number):
    """The days one report came out, from FRED (needs the free key). It fails loudly, so that the last good list is kept."""
    def load():
        r = requests.get("https://api.stlouisfed.org/fred/release/dates", timeout=20, params={"release_id": number, "api_key": F.fred_key(), "file_type": "json", "sort_order": "desc", "limit": 120})
        if r.status_code != 200:
            raise RuntimeError(f"FRED answered {r.status_code}")              # never the address, it has the key in it
        days = sorted({x["date"] for x in r.json()["release_dates"]})
        if len(days) < 24:
            raise RuntimeError("FRED sent too few dates")
        return days
    return F.cached(("relpast", number), 86400, load, disk=True, swr=7 * 86400)


def news_dates():
    """{name: days} for inflation numbers, the jobs report and Fed decisions, past and coming. A source that does not answer is left out."""
    soon, out = {"C": [], "E": []}, {}
    for item in F.BLS_2027.replace("\n", "").split("|"):
        d, k = item.split()
        if k in soon:
            soon[k].append(d)
    for name, get in (("Inflation (CPI)", lambda: past_releases(10) + soon["C"]), ("Jobs report", lambda: past_releases(50) + soon["E"]), ("Fed decision", F.fomc_dates)):
        if name != "Fed decision" and not F.fred_key():
            continue
        try:
            out[name] = sorted(set(get()))
        except Exception as e:
            F.loop_log("habits news dates", RuntimeError(f"{name}: {type(e).__name__}"))
    return out


def history(t, now):
    """Everything counted from the past of one stock or fund. The same for the whole day."""
    today = now.date().isoformat()
    done = now.time() >= dt.time(16, 20)

    def load():
        ts, px = R.get_candles(t, R.SIZES[3])
        rows = [[d, *map(float, p)] for d, p in zip(R.day_names(ts, "stock", "1d"), px)]
        rows = [r for r in rows if r[0] < today or (done and r[0] == today)]
        ts, px = R.get_candles(t, R.SIZES[1])
        tab = hour_table(ts, px, "" if done else today)
        if len(rows) < 120 or len(tab["days"]) < 60:
            raise ValueError(f"{t} does not have enough price history for this yet.")
        gp = gaps(rows)
        days = [d for d in tab["days"] if d in gp]
        coins = [coin(tab, s) for s in range(8)]
        idx = {d: i for i, d in enumerate(tab["days"])}

        def coin_gap(i, way):
            """The same gaps of the last two years, with a coin deciding each hour."""
            got = []
            for d in days:
                g, _, was = gp[d]
                if size_of(g) == i and (g > 0) == (way == "up"):
                    got += [bool(c["l"][idx[d]].min() <= was if g > 0 else c["h"][idx[d]].max() >= was) for c in coins]
            return pct_(got)
        late = []
        for i in range(len(SIZES)):
            hr = gap_hours(tab, gp, {i})
            late.append([[int((hr >= k).sum()), pct_(hr[hr >= k] < 9)] for k in range(7)])
        shut = gap_hours(tab, gp, {0, 1, 2, 3})
        shut = shut[shut < 9]
        news = news_days(rows, news_dates())
        fh, en = first_hour(tab), ends(tab)
        return {"days": len(tab["days"]), "since": tab["days"][0], "all": len(rows), "from": rows[0][0], "normal": sum(r[2] - r[3] for r in rows[-20:]) / 20 / rows[-1][4] * 100,
                "last": rows[-2:], "gap": gap_counts(gp), "gap2": gap_counts(gp, days), "gapcoin": [{w: coin_gap(i, w) for w in ("up", "down")} for i in range(len(SIZES))], "late": late,
                "early": [pct_(shut <= k) for k in range(7)], "first": fh, "firstcoin": round(float(np.mean([first_hour(c)["share"][0] for c in coins]))), "out": [None] + [later_out(tab, k) for k in range(1, 7)],
                "ends": en, "endscoin": round(float(np.mean([ends(c)["in"][0] for c in coins]))), "still": [None] + [still(tab, k) for k in range(1, 7)], "yest": yesterday(rows), "news": news}
    return F.cached(("habits", t, today, done), 6 * 3600, load)


def night_history(t, now):
    def load():
        n = nights(*R.get_candles(t, R.SIZES[1]))
        if n[3][0] < 60:
            raise ValueError("Too few nights")
        return n
    return F.cached(("habitnight", t, now.date().isoformat()), 6 * 3600, load)


# ------------------------------------------------------------------ today
def day_now(now, kind):
    """(the day this page is about, "before" the open, while it is "open", or "after")."""
    d, tm = now.date(), now.time()
    if kind == "future" and tm >= dt.time(18, 0) and F._trading_day(d + dt.timedelta(days=1)):
        return d + dt.timedelta(days=1), "before"
    if F._trading_day(d):
        if tm < dt.time(9, 30):
            if kind == "future" or tm >= dt.time(4, 0):
                return d, "before"
        else:
            return d, "open" if tm < P.close_time(d, "stock") else "after"
    return P.step_day(d, -1), "after"


def today_part(bars, day, phase, daily, kind):
    """What the day has shown so far, from five-minute bars. Anything that does not exist yet is left out."""
    at = lambda d, h, m: dt.datetime.combine(d, dt.time(h, m), tzinfo=P.ET)
    was = P.step_day(day, -1)
    cut = lambda d: [b for b in bars if at(d, 9, 30) <= b[0] < dt.datetime.combine(d, P.close_time(d, "stock"), tzinfo=P.ET)]
    hi, lo = lambda x: max(b[2] for b in x), lambda x: min(b[3] for b in x)
    out, reg, old = {"was": was}, cut(day), cut(was)
    row = next((r for r in daily if r[0] == was.isoformat()), None) if kind != "future" else None
    if row:
        out["y"] = {"hi": row[2], "lo": row[3], "c": row[4]}
    elif old:
        out["y"] = {"hi": hi(old), "lo": lo(old), "c": old[-1][4]}
    if kind == "future":
        night = [b for b in bars if at(day, 0, 0) - dt.timedelta(hours=6) <= b[0] < at(day, 9, 0)]
        if night:
            out["night"] = {"hi": hi(night), "lo": lo(night), "at9": third(night[-1][4], lo(night), hi(night)) if phase != "before" or night[-1][0] >= at(day, 8, 40) else None}
            seen = [b for b in bars if at(day, 9, 0) <= b[0] < at(day, 16, 0)]
            for k, hit in (("above", lambda b: b[2] > out["night"]["hi"]), ("below", lambda b: b[3] < out["night"]["lo"])):
                b = next((b for b in seen if hit(b)), None)
                out["night"][k] = b[0] if b else None
    if phase == "before":
        early = [b for b in bars if b[0] >= (at(day, 0, 0) - dt.timedelta(hours=6) if kind == "future" else at(day, 4, 0))]
        if early:
            out["last"], out["at"] = early[-1][4], early[-1][0]
        return out
    if not reg:
        return out
    a, b = max(reg, key=lambda x: x[2]), min(reg, key=lambda x: x[3])
    out.update(open=reg[0][1], last=reg[-1][4], at=reg[-1][0], hi=a[2], lo=b[3], hi_at=a[0], lo_at=b[0])
    first, rest = [x for x in reg if x[0] < at(day, 10, 30)], [x for x in reg if x[0] >= at(day, 10, 30)]
    if rest or reg[-1][0] >= at(day, 10, 25):
        f = out["first"] = {"hi": hi(first), "lo": lo(first)} if first else None
        if f:
            f["up"] = next((x[0] for x in rest if x[2] > f["hi"]), None)
            f["dn"] = next((x[0] for x in rest if x[3] < f["lo"]), None)
    if "y" in out:
        y, touch = out["y"], lambda v: next((x[0] for x in reg if x[3] <= v <= x[2]), None)
        y["hi_at"], y["lo_at"] = touch(y["hi"]), touch(y["lo"])
        g = out["open"] - y["c"]
        out["shut"] = next((x[0] for x in reg if (x[3] <= y["c"] if g > 0 else x[2] >= y["c"])), None)
    return out


# ------------------------------------------------------------------ in words
def clock(a):
    return f"{a.hour % 12 or 12}:{a:%M} {'am' if a.hour < 12 else 'pm'}"


def of(v):
    return "none" if v == 0 else "nearly all" if v is not None and v >= 100 else f"{v} of 100"


def month(iso):
    return f"{dt.date.fromisoformat(iso):%B %Y}"


def cards(name, kind, hist, now, day, phase, T, night=None, fund=""):
    """The page as data: a sentence on top and cards with a sentence, rows of [name, share, small print, marked] and a last line."""
    pts = kind == "future"
    px = lambda v: f"{v:,.2f}" if v < 1000 or not pts else f"{v:,.0f}" if v >= 5000 else f"{v:,.1f}"
    far = lambda v: (f"{v:,.0f} points" if v >= 10 else f"{v:,.1f} points") if pts else f"${v:,.2f}"
    said = "today" if day == now.date() else f"{day:%A}"
    its = "today's" if day == now.date() else f"{day:%A}'s"
    ago = (now.date() - T["was"]).days
    was = "today" if ago == 0 else "yesterday" if ago == 1 and (phase != "after" or day == now.date()) else f"{T['was']:%A}"
    Was = was[0].upper() + was[1:]
    k = 0
    if phase == "open":
        k = min(6, int((now - dt.datetime.combine(day, dt.time(9, 30), tzinfo=P.ET)).total_seconds() // 3600))
    y, out = T.get("y"), []
    here = T.get("open") if phase != "before" else T.get("last")
    z = hist["normal"] / 100 * (y["c"] if y else T.get("last") or 0)
    top = ""

    # the gap
    c = {"k": "gap", "h": "The gap", "rows": [], "say": "", "foot": ""}
    g = (here - y["c"]) if here is not None and y else None
    i = size_of(g / z) if g is not None and z else None
    way = "down" if g is not None and g < 0 else "up"
    if g is not None and i is None:
        c["say"] = f"{'It stands' if phase == 'before' else 'It opened'} about where {was} ended ({px(y['c'])}), so there is no gap to speak of."
    elif g is not None:
        n, shut = hist["gap"][i][way]
        size, often = SIZES[i][2].lower(), of(round(shut / n * 100)) if n >= LEAST else None
        by = f"{far(abs(g))} ({abs(g) / y['c'] * 100:.1f}%)"
        if phase == "before":
            c["say"] = f"It stands {by} {'above' if g > 0 else 'below'} where {was} ended ({px(y['c'])}). If it opens there, that is a {size} gap" + (f", and those closed the same day on {often} days." if often else ".")
        elif T.get("shut"):
            c["say"] = f"It opened {by} {way} and was back where {was} ended ({px(y['c'])}) at {clock(T['shut'])}." + (f" That happens on {often} days with a {size} gap {way}." if often else "")
        elif phase == "after":
            c["say"] = f"It opened {by} {way} and never got back to where {was} ended ({px(y['c'])})." + (f" A {size} gap {way} closes on {often} days." if often else "")
        else:
            m, p = hist["late"][i][k]
            c["say"] = f"It opened {by} {way} and has not been back where {was} ended ({px(y['c'])})." + (
                f" A {size} gap that is still open {'after ' + ('an hour' if k == 1 else f'{k} hours') if k else 'at first'} closed later on {of(p)} days." if m >= LEAST else f" A {size} gap {way} closes on {often} days." if often else "")
    c["title"] = f"Gaps {way} that closed the same day" if i is not None else "Gaps that closed the same day"
    for j, (a, b, nm) in enumerate(SIZES):
        r = hist["gap"][j]
        n, shut = r[way] if i is not None else [r["up"][0] + r["down"][0], r["up"][1] + r["down"][1]]
        if n >= LEAST:
            c["rows"].append([nm, round(shut / n * 100), (f"{far(a * z).split()[0]} to {far(b * z)}" if b < 9 else f"over {far(a * z)}") if z else "", j == i])
    if hist["early"][0] is not None:
        c["foot"] = f"When a gap closes, it is mostly early: {hist['early'][0]} of 100 in the first hour, {hist['early'][1]} by 11:30."
    out.append(c)

    # what is left of the day
    c = {"k": "ends", "h": "The high and the low of the day", "say": "", "rows": [], "cols": [[h_, v] for h_, v in zip(HOURS, hist["ends"]["made"])], "now": k if phase == "open" else None,
         "title": "The hour in which they are made", "foot": f"On {of(hist['ends']['in'][0])} days one of the two is already in after the first hour."}
    if phase != "before" and "hi" in T:
        c["say"] = f"{'So far the' if phase == 'open' else 'The'} high came at {clock(T['hi_at'])} ({px(T['hi'])}), the low at {clock(T['lo_at'])} ({px(T['lo'])})."
    if phase == "open" and k and "hi" in T:
        spot = third(T["last"], T["lo"], T["hi"])
        n, nh, nl = hist["still"][k][spot]
        c["left"] = {"title": f"What came after {HOURS[k]} pm" if k > 2 else f"What came after {HOURS[k]} am", "rows": [[f"Price in the {THIRDS[q]} third", *hist["still"][k][q][1:], q == spot] for q in (2, 1, 0) if hist["still"][k][q][0] >= LEAST]}
        if n >= LEAST:
            top = f"It is past {HOURS[k]} and {name} is in the {THIRDS[spot]} third of {its} range. From there a new high came later on {of(nh)} days, a new low on {of(nl)}."
    out.append(c)

    # the first hour
    f, fh = T.get("first"), hist["first"]
    c = {"k": "first", "h": "The first hour", "title": "What the rest of the day did", "foot": "",
         "rows": [["Passed one end only", fh["share"][0], "", False], ["Passed both ends", fh["share"][1], "", False], ["Stayed inside", fh["share"][2], "", False]], "say": "From 9:30 to 10:30 it makes a high and a low. Later the price mostly passes just one of them."}
    if f:
        c["say"] = f"It went from {px(f['lo'])} to {px(f['hi'])}. "
        a, b = f["up"], f["dn"]
        if a and b and phase != "open":
            c["say"] += f"Both ends were passed, the {'top' if a < b else 'bottom'} first." if a != b else "Both ends were passed."
            c["rows"][1][3] = True
        elif a or b:
            n, close, other = fh["top" if a and (not b or a < b) else "bottom"]
            side, back = ("top", "bottom") if a and (not b or a < b) else ("bottom", "top")
            c["say"] += f"The {side} was passed {'first, ' if b and a else ''}at {clock(min(x for x in (a, b) if x))}."
            if n >= LEAST and not (a and b):
                c["say"] += f" After that the day closed {'above' if side == 'top' else 'below'} it on {of(close)} days, and passed the {back} too on {of(other)}."
            c["rows"][1 if a and b else 0][3] = True
        else:
            m, p = hist["out"][k] if k else (0, None)
            c["say"] += "Neither end has been passed yet." if phase == "open" else "Neither end was passed."
            if phase == "open" and m >= LEAST:
                c["say"] += f" At this time of the day that still happens on {of(p)} days."
            elif phase != "open":
                c["rows"][2][3] = True
    out.append(c)

    # yesterday's high and low
    c = {"k": "yest", "h": f"{Was}'s high and low", "rows": [], "say": "", "foot": ""}
    where = None if here is None or not y else "above" if here > y["hi"] else "below" if here < y["lo"] else "inside"
    n, a, b, both, none = hist["yest"][where or "inside"]
    if y:
        c["say"] = f"{Was} went from {px(y['lo'])} to {px(y['hi'])}" + (" between 9:30 and 4:00" if pts else "") + (f", and {said} {'would open' if phase == 'before' else 'opened'} {where} {'that range' if where == 'inside' else 'it'}." if where else ".")
    c["title"] = {"above": "What days that opened above it did", "below": "What days that opened below it did"}.get(where, "What days that opened inside it did")
    done = lambda x: f"at {clock(x)}" if x else ""
    ya, yb = (y or {}).get("hi_at"), (y or {}).get("lo_at")
    if n >= LEAST:
        gone = phase == "after" and not ya and not yb
        if where in ("above", "below"):
            near, far_, x1, x2 = (a, b, ya, yb) if where == "above" else (b, a, yb, ya)
            c["rows"] = [[f"Came back to the {'high' if where == 'above' else 'low'}", near, done(x1), bool(x1)], [f"Went on to the {'low' if where == 'above' else 'high'}", far_, done(x2), bool(x2)], ["Never came back", none, "", gone]]
        else:
            c["rows"] = [["Touched the high", a, done(ya), bool(ya)], ["Touched the low", b, done(yb), bool(yb)], ["Touched both", both, "", bool(ya and yb)], ["Touched neither", none, "", gone]]
    out.append(c)

    # the night
    if night and T.get("night"):
        nt = T["night"]
        s = nt.get("at9")
        n, a, b, both, none = night[s] if s is not None and night[s][0] >= LEAST else night[3]
        c = {"k": "night", "h": "The night, 6 pm to 9 am", "foot": "", "title": "Between 9 am and 4 pm" + (f", on days that stood in its {THIRDS[s]} third at 9 am" if s is not None and night[s][0] >= LEAST else ""),
             "say": f"It went from {px(nt['lo'])} to {px(nt['hi'])}" + (" so far." if phase == "before" and now.time() < dt.time(9, 0) or phase == "before" and now.time() >= dt.time(18, 0) else "."),
             "rows": [["Went above the high", a, done(nt["above"]), bool(nt["above"])], ["Went below the low", b, done(nt["below"]), bool(nt["below"])], ["Did both", both, "", bool(nt["above"] and nt["below"])],
                      ["Did neither", none, "", bool(phase == "after" and not nt["above"] and not nt["below"])]]}
        out.insert(2, c)

    # days with news
    if hist["news"]:
        nxt, rows = news_dates(), []
        for r in hist["news"]:
            d = next((x for x in nxt.get(r["name"], []) if x >= now.date().isoformat()), None)
            when = "" if not d else "today" if d == now.date().isoformat() else f"next {dt.date.fromisoformat(d):%b} {int(d[8:])}"
            rows.append([r["name"], r["times"], f"up on {r['up']} of {r['n']}" + (f", {when}" if when else ""), when == "today"])
        c = {"k": "news", "h": "Days with big news", "title": "High to low, in normal days", "say": "How big the day is when these numbers come out. A normal day is 1.0.", "rows": rows, "times": True,
             "foot": f"Counted on the last {hist['news'][0]['n']} days of each. Up or down is close to a coin flip."}
        out.append(c)

    if not top:
        if phase == "before":
            top = f"{name} has not opened yet. " + ("There is no price before the open yet." if g is None else f"Right now it stands where {was} ended." if i is None else
                                                    f"Right now it stands {far(abs(g))} ({abs(g) / y['c'] * 100:.1f}%) {'above' if g > 0 else 'below'} where {was} ended.")
        elif phase == "open" and not k:
            top = f"The first hour is still running. On {of(hist['ends']['in'][0])} days {name} makes the high or the low of the day in it."
        elif phase == "after" and "hi" in T:
            top = f"{'Today' if day == now.date() else f'{day:%A}'} is over. {name} made its high at {clock(T['hi_at'])} and its low at {clock(T['lo_at'])}."
        else:
            top = f"This is how the days of {name} usually go."
    gc = hist["gapcoin"][i if i is not None else 1][way]
    n2, s2 = hist["gap2"][i if i is not None else 1][way]
    edge = [["High or low in after the first hour", hist["ends"]["in"][0], hist["endscoin"]], ["Only one end of the first hour passed", hist["first"]["share"][0], hist["firstcoin"]]]
    if n2 >= LEAST and gc is not None:
        edge.insert(0, [f"{SIZES[i if i is not None else 1][2]} gap {way} closed", round(s2 / n2 * 100), gc])
    short = P.close_time(day, "stock") == dt.time(13, 0)
    return {"top": top, "cards": out, "edge": edge, "phase": phase, "short": f"The market closes at 1:00 pm on {day:%A}, so the late hours are missing." if short and phase != "after" else "",
            "count": f"Gaps and the range of the day before: {hist['all']:,} days since {month(hist['from'])}. Hours: the last {hist['days']} full days, since {month(hist['since'])}." + (
                f" Counted on {fund}, the fund that follows {FUND_WORDS[fund]}, because free prices of {name} at 9:30 only go back 60 days. The prices above are {name}'s own." if fund else ""),
            "long": LONG_TEST, "at": f"{clock(T['at'])}" if T.get("at") else ""}


@F.fn("habits", "Day habits: does a gap close, what is still likely at this time of the day, the first hour, yesterday's high and low, counted in this stock's own past", "NQ HABITS · NVDA HABITS")
def habits(t="", a="", **kw):
    t = F.T(t)
    t = P.INDEX_NAMES.get(t, t)
    notes = []
    if t in INDEX:
        notes = [f"An index has no real opening price, so this is {INDEX[t]}, the fund that follows {FUND_WORDS[INDEX[t]]}."]
        t = INDEX[t]
    kind = P.kind_of(t)
    if kind == "crypto" or (kind == "future" and t not in FUND):
        raise ValueError(f"This page counts days from the 9:30 open to the 4:00 close, and {t.replace('=F', '').replace('-USD', '')} trades around the clock. Try a stock, a fund, or NQ, ES, YM and RTY.")
    now, fund = F.et_now(), FUND.get(t, "")
    F.ahead(("planbars", t), lambda: P.get_bars(t, "5m"))
    hist = history(fund or t, now)
    day, phase = day_now(now, kind)
    try:
        bars = P.get_bars(t, "5m")
    except Exception:
        bars = []
        notes.append("Today's prices did not load, so this shows only how past days went.")
    T = today_part(bars, day, phase, hist["last"], kind)
    night = None
    if fund:
        try:
            night = night_history(t, now)
        except Exception as e:
            F.loop_log("habits night", e)
    name = t.replace("=F", "")
    return {"title": f"{name} day habits", "sub": "", "ctx": t, "notes": notes, "blocks": [{"type": "x", "x": "habits", "t": t, **cards(name, kind, hist, now, day, phase, T, night, fund)}],
            "source": "Prices from Yahoo (free, can be delayed). The shares are our own count of past days. For learning, not advice."}


F.FAST_OK.add("habits")
