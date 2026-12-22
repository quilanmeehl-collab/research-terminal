"""Game plan: one page per stock with the levels and the expected move for today or this week.

The sums are small functions that take plain data and give numbers back, so they can be checked by hand.
A daily row is [date "2026-12-22", open, high, low, close]. A bar is [time (aware, New York), open, high, low, close, volume]."""
import datetime as dt
import math
from zoneinfo import ZoneInfo

import rt_functions as F

ET, UTC = ZoneInfo("America/New_York"), ZoneInfo("UTC")
NEAR = 0.0012          # levels closer than this (0.12%) become one line
MOST = 11
INDEX_NAMES = {"SPX": "^GSPC", "NDX": "^NDX", "RUT": "^RUT", "VIX": "^VIX", "DJI": "^DJI"}
FUT_OPTIONS = {"NQ=F": "^NDX", "MNQ=F": "^NDX", "ES=F": "^SPX", "MES=F": "^SPX"}
# dollars per 1.00 of price, one contract: (value, micro contract, its value)
POINTS = {"NQ": (20, "MNQ", 2), "MNQ": (2, "", 0), "ES": (50, "MES", 5), "MES": (5, "", 0), "YM": (5, "MYM", 0.5), "MYM": (0.5, "", 0),
          "RTY": (50, "M2K", 5), "M2K": (5, "", 0), "CL": (1000, "MCL", 100), "MCL": (100, "", 0), "GC": (100, "MGC", 10), "MGC": (10, "", 0),
          "SI": (5000, "", 0), "NG": (10000, "", 0)}


# ------------------------------------------------------------------ days and sessions
def kind_of(t):
    if t.endswith("=F"):
        return "future"
    if t.endswith("-USD") or t.endswith("=X"):
        return "crypto"       # trades round the clock: a day is a calendar day
    return "index" if t.startswith("^") else "stock"


def close_time(day, kind):
    if kind == "future":
        return dt.time(17, 0)
    return dt.time(13, 0) if day.isoformat() in F.PAPER_EARLY else dt.time(16, 0)


def step_day(day, by):
    """The next (by=1) or the previous (by=-1) day stocks trade."""
    day += dt.timedelta(days=by)
    while not F._trading_day(day):
        day += dt.timedelta(days=by)
    return day


def session_days(now, kind):
    """(the day being planned, the last finished day). After the close the plan is for the next day."""
    if kind == "crypto":
        d = now.astimezone(UTC).date()
        return d, d - dt.timedelta(days=1)
    today = now.date()
    plan = today if F._trading_day(today) and now.time() < close_time(today, kind) else step_day(today, 1)
    return plan, step_day(plan, -1)


def bar_day(t, kind):
    """The trading day a bar belongs to. A futures day starts at 6 pm the evening before."""
    if kind == "future":
        return (t + dt.timedelta(hours=6)).date()
    return t.astimezone(UTC).date() if kind == "crypto" else t.date()


def today_stats(bars, plan, now, kind):
    """What the planned day has shown so far. Anything that does not exist yet is left out."""
    day = [b for b in bars if bar_day(b[0], kind) == plan]
    out = {}
    if not day:
        return out
    hi = lambda x: max(b[2] for b in x)
    lo = lambda x: min(b[3] for b in x)
    if kind == "crypto":
        reg = whole = day
        out["open"] = day[0][1]
    else:
        opening = dt.datetime.combine(plan, dt.time(9, 30), tzinfo=ET)
        shut = dt.datetime.combine(plan, close_time(plan, "stock"), tzinfo=ET)
        before = [b for b in day if b[0] < opening]
        reg = [b for b in day if opening <= b[0] < shut]
        if before:
            out["pre_hi"], out["pre_lo"] = hi(before), lo(before)
        if reg:
            out["open"] = reg[0][1]
            first = [b for b in reg if b[0] < opening + dt.timedelta(minutes=15)]
            if first and now >= opening + dt.timedelta(minutes=15):
                out["or_hi"], out["or_lo"] = hi(first), lo(first)
        whole = day if kind == "future" else reg
    if whole:
        out["hi"], out["lo"] = hi(whole), lo(whole)
        vol = sum(b[5] for b in whole)
        if vol > 0:
            out["vwap"] = sum((b[2] + b[3] + b[4]) / 3 * b[5] for b in whole) / vol
    return out


def fill_daily(daily, bars, last_day, kind):
    """When the daily history is a day behind, build the missing last day from the short bars."""
    if not bars or any(r[0] >= last_day.isoformat() for r in daily):
        return daily
    day = [b for b in bars if bar_day(b[0], kind) == last_day]
    if kind in ("stock", "index"):
        day = [b for b in day if dt.time(9, 30) <= b[0].time() < close_time(last_day, kind)]
    if not day:
        return daily
    return daily + [[last_day.isoformat(), day[0][1], max(b[2] for b in day), min(b[3] for b in day), day[-1][4]]]


def day_word(last_day, today):
    n = (today - last_day).days
    return "Today's" if n == 0 else "Yesterday's" if n == 1 else f"{last_day:%A}'s"


def week_of(iso):
    return dt.date.fromisoformat(iso).isocalendar()[:2]


# ------------------------------------------------------------------ levels
def lv(k, name, v, why, grp="price"):
    return {"k": k, "name": name, "v": float(v), "why": why, "grp": grp}


def day_levels(done, stats, today, plan, kind):
    """done = finished daily rows, oldest first."""
    out = []
    if done:
        r = done[-1]
        last = dt.date.fromisoformat(r[0])
        w = day_word(last, today)
        said = {"Today's": "today", "Yesterday's": "yesterday"}.get(w, "on " + w[:-2])
        out += [lv("yh", f"{w} high", r[2], f"Highest price {said}"), lv("yl", f"{w} low", r[3], f"Lowest price {said}"),
                lv("yc", f"{w} close", r[4], f"Where it closed {said}")]
    if "pre_hi" in stats:
        if kind == "future":
            out += [lv("onh", "Overnight high", stats["pre_hi"], "Highest between 6 pm and 9:30 am New York"),
                    lv("onl", "Overnight low", stats["pre_lo"], "Lowest between 6 pm and 9:30 am New York")]
        elif kind == "stock":
            out += [lv("pmh", "Pre-market high", stats["pre_hi"], "Highest before the 9:30 open"),
                    lv("pml", "Pre-market low", stats["pre_lo"], "Lowest before the 9:30 open")]
    when = "today" if plan == today else f"{plan:%A}"
    if "open" in stats:
        out.append(lv("open", "Today's open", stats["open"], f"Where {when} started"))
    if "or_hi" in stats:
        out += [lv("orh", "First 15 min high", stats["or_hi"], "Highest in the first 15 minutes"),
                lv("orl", "First 15 min low", stats["or_lo"], "Lowest in the first 15 minutes")]
    if "vwap" in stats:
        out.append(lv("vwap", "VWAP", stats["vwap"], "Average price paid today, weighted by volume"))
    return out


def averages(done, spans=(20, 50, 200)):
    c = [r[4] for r in done]
    return {n: sum(c[-n:]) / n for n in spans if len(c) >= n}


def week_levels(rows, plan, last):
    """rows = daily rows up to and including the planned day (its row is today's, still moving)."""
    iso = plan.isoformat()
    done = [r for r in rows if r[0] < iso]
    out = []
    this = plan.isocalendar()[:2]
    prior = [r for r in done if week_of(r[0]) < this]
    if prior:
        wk = [r for r in prior if week_of(r[0]) == week_of(prior[-1][0])]
        out += [lv("wh", "Last week's high", max(r[2] for r in wk), "Highest price last week"),
                lv("wl", "Last week's low", min(r[3] for r in wk), "Lowest price last week"),
                lv("wc", "Last week's close", wk[-1][4], "Where last week ended")]
    now_wk = [r for r in rows if week_of(r[0]) == this and r[0] <= iso]
    if now_wk:
        out.append(lv("wo", "This week's open", now_wk[0][1], "Where this week started"))
    month = [r for r in rows if r[0][:7] == iso[:7] and r[0] <= iso]
    if month:
        out += [lv("mh", "This month's high", max(r[2] for r in month), "Highest price this month"),
                lv("ml", "This month's low", min(r[3] for r in month), "Lowest price this month")]
    for n, v in averages(done).items():
        out.append(lv(f"a{n}", f"{n}-day average", v, f"Average close of the last {n} days", "average"))
    year = [r for r in rows if r[0] <= iso][-253:]
    if year and last:
        top, bot = max(r[2] for r in year), min(r[3] for r in year)
        if (top / last - 1) <= 0.10:
            out.append(lv("yrh", "52-week high", top, "Highest price in a year"))
        if (1 - bot / last) <= 0.10:
            out.append(lv("yrl", "52-week low", bot, "Lowest price in a year"))
    return out


def walls(by, price):
    """Call wall: most call gamma at or above the price. Put wall: most put gamma at or below (the same rule as the GEX page).
    by = {strike: [call gamma, put gamma (negative)]}."""
    near = {k: v for k, v in by.items() if 0.88 * price <= k <= 1.12 * price}
    above = {k: v for k, v in near.items() if k >= price and v[0] > 0}
    below = {k: v for k, v in near.items() if k <= price and v[1] < 0}
    return (max(above, key=lambda k: above[k][0]) if above else None, min(below, key=lambda k: below[k][1]) if below else None)


def option_levels(call, put, flip, shift=0.0):
    extra = " Converted from index options, so approximate." if shift else ""
    out = []
    if call:
        out.append(lv("cw", "Call wall", call + shift, "A large call option position. Price can stall here." + extra, "options"))
    if put:
        out.append(lv("pw", "Put wall", put + shift, "A large put option position. Price can find support here." + extra, "options"))
    if flip:
        out.append(lv("flip", "Gamma flip", flip + shift, "Options dealers tend to calm moves above it and add to them below." + extra, "options"))
    return out


# which name leads when two levels become one line, and which stay when there are too many
RANK = ["yh", "yl", "wh", "wl", "cw", "pw", "yc", "wc", "pmh", "pml", "onh", "onl", "a200", "yrh", "yrl", "vwap", "a50", "flip", "open", "wo",
        "orh", "orl", "a20", "mh", "ml"]


def rank(k):
    return RANK.index(k) if k in RANK else len(RANK)


def merge_levels(levels, last, near=NEAR):
    """Levels closer than 0.12% become one line carrying both names. Highest first."""
    groups = []
    for x in sorted(levels, key=lambda x: -x["v"]):
        if groups and abs(groups[-1][0]["v"] - x["v"]) < near * last:
            groups[-1].append(x)
        else:
            groups.append([x])
    out = []
    for g in groups:
        g = sorted(g, key=lambda x: rank(x["k"]))
        head = dict(g[0])
        head["names"] = [x["name"] for x in g]
        head["keys"] = [x["k"] for x in g]
        head["name"] = " + ".join(head["names"][:2]) + (f" + {len(g) - 2} more" if len(g) > 2 else "")
        head["why"] = head["why"].rstrip(".") if len(g) == 1 else "Several levels sit here: " + ", ".join(n for n in head["names"])
        head["dist"] = (head["v"] / last - 1) * 100
        out.append(head)
    return out


def pick_levels(levels, last, most=MOST):
    """At most `most`, always with the nearest three above and three below the price."""
    if len(levels) <= most:
        return levels
    above = sorted((x for x in levels if x["v"] >= last), key=lambda x: x["v"] - last)[:3]
    below = sorted((x for x in levels if x["v"] < last), key=lambda x: last - x["v"])[:3]
    keep = above + below
    rest = sorted((x for x in levels if x not in keep), key=lambda x: (min(rank(k) for k in x["keys"]), abs(x["v"] - last)))
    keep += rest[:most - len(keep)]
    return sorted(keep, key=lambda x: -x["v"])


# ------------------------------------------------------------------ how far it goes
def days_left(plan):
    """Trading days from the planned day to the end of its week, both counted."""
    n, d = 0, plan
    while d.weekday() < 5:
        n += 1 if F._trading_day(d) else 0
        d += dt.timedelta(days=1)
    return max(n, 1)


def atm_iv(rows, price, today):
    """Average implied volatility of the call and the put nearest to the price, in the nearest expiry at least a day away.
    rows as F.opt_chain gives them: [expiry, days, 'C'|'P', strike, oi, volume, iv, last]. Returns (iv, expiry) or (None, None)."""
    later = sorted({r[0] for r in rows if (dt.date.fromisoformat(r[0]) - today).days >= 1})
    for exp in later[:2]:
        ch = [r for r in rows if r[0] == exp and r[3]]
        for k in sorted({r[3] for r in ch}, key=lambda k: abs(k - price))[:3]:
            ivs = {r[2]: r[6] for r in ch if r[3] == k and 0.03 < r[6] < 5}  # Yahoo leaves near-zero junk when a quote is missing
            if "C" in ivs and "P" in ivs:
                return (ivs["C"] + ivs["P"]) / 2, exp
    return None, None


def implied_move(price, iv, days, per_year=252):
    """One standard deviation: price x volatility x square root of the share of a year."""
    return price * iv * math.sqrt(days / per_year)


def atr(done, n=14):
    """Average true range: a day's high to low, stretched to include yesterday's close when it gapped."""
    if len(done) < n + 1:
        return None
    tr = [max(r[2], p[4]) - min(r[3], p[4]) for p, r in zip(done[-n - 1:-1], done[-n:])]
    return sum(tr) / n


def history_check(done, days, pct, window=252):
    """In how many of the last `window` stretches of `days` days was the close-to-close move bigger than pct?"""
    c = [r[4] for r in done]
    moves = [abs(c[i] / c[i - days] - 1) * 100 for i in range(days, len(c)) if c[i - days]][-window:]
    if len(moves) < 60:
        return None
    big = sum(1 for m in moves if m > pct)
    return {"n": len(moves), "bigger": big, "share": big / len(moves) * 100}


# ------------------------------------------------------------------ the sentence
def price_text(v, dp=2):
    s = f"{v:,.{dp}f}"
    return s[:-dp - 1] if dp and s.endswith("." + "0" * dp) else s


def level_words(x):
    """'yesterday's high', 'the put wall', 'Friday's low'. A merged line goes by its leading name, to keep the sentence short."""
    def one(n):
        if n.startswith(("Call", "Put", "Gamma", "Pre-", "Overnight", "First", "20-", "50-", "200-", "52-")):
            return "the " + (n[0].lower() + n[1:])
        if n.startswith(("Yesterday", "Today", "This", "Last")):
            return n[0].lower() + n[1:]
        return n
    return one(x["names"][0])


def spans_words(ns):
    s = [str(n) for n in ns]
    return (", ".join(s[:-1]) + " and " + s[-1] if len(s) > 1 else s[0]) + "-day average" + ("s" if len(s) > 1 else "")


def sentence(levels, last, avgs, dp=2):
    over = [n for n, v in sorted(avgs.items()) if last >= v]
    under = [n for n, v in sorted(avgs.items()) if last < v]
    parts = []
    if over and under:
        parts.append(f"Above its {spans_words(over)}, below its {spans_words(under)}.")
    elif over or under:
        parts.append(f"{'Above' if over else 'Below'} its {spans_words(over or under)}.")
    at = min((x for x in levels if abs(x["v"] - last) < NEAR * last), key=lambda x: abs(x["v"] - last), default=None)
    if at and parts:
        parts[-1] = parts[-1][:-1] + f", and right at {level_words(at)}."
    elif at:
        parts.append(f"The price is right at {level_words(at)}.")
    up = min((x for x in levels if x["v"] > last and x is not at), key=lambda x: x["v"], default=None)
    dn = max((x for x in levels if x["v"] <= last and x is not at), key=lambda x: x["v"], default=None)
    say = lambda x: f"{level_words(x)} at {price_text(x['v'], dp)}"
    if up and dn:
        parts.append(f"The next level up is {say(up)}, the next one down is {say(dn)}.")
    elif up:
        parts.append(f"The next level up is {say(up)}. No level on this page is below the price.")
    elif dn:
        parts.append(f"The next level down is {say(dn)}. No level on this page is above the price.")
    return " ".join(parts)


# ------------------------------------------------------------------ coming up
def event_window(now, plan, span):
    """(first date, last date, date of which only the morning counts)."""
    today = now.date()
    if span == "WEEK":
        fri = today + dt.timedelta(days=4 - today.weekday())
        if today.weekday() > 4 or (today.weekday() == 4 and now.hour >= 12):
            fri += dt.timedelta(days=7)
        return today.isoformat(), fri.isoformat(), None
    after = step_day(max(plan, today), 1)
    return today.isoformat(), after.isoformat(), after.isoformat()


def morning(e):
    tm = e.get("tm") or ""
    return tm == "Before open" or tm.endswith("AM") or e.get("k") == "Closed"


def pick_events(ev, t, kind, now, plan, span):
    first, last, half = event_window(now, plan, span)
    out = []
    for e in ev:
        if not first <= e["d"] <= last or (e["d"] == half and not morning(e)):
            continue
        k = e["k"]
        if k == "Earnings" or (k == "Auction" and e.get("i", 1) < 2) or (kind == "crypto" and k in ("Closed", "Early", "Options")):
            continue
        out.append({a: e[a] for a in ("d", "tm", "ts", "w", "k", "i", "x", "go") if a in e})
    return out


# ------------------------------------------------------------------ fetching (every outside request through F.cached)
def get_daily(t):
    df = F.daily(t)[0]
    rows = []
    for d, o, h, l, c in zip(df.index, df["open"], df["high"], df["low"], df["close"]):
        c = F.num(c)
        if c:
            rows.append([d.date().isoformat(), F.num(o) or c, F.num(h) or c, F.num(l) or c, c])
    return rows


def get_bars(t, interval):
    def load():
        df = F.yft(t).history(period="5d" if interval == "5m" else "1mo", interval=interval, prepost=True, auto_adjust=False)
        rows = []
        for ts, o, h, l, c, v in zip(df.index, df["Open"], df["High"], df["Low"], df["Close"], df["Volume"]):
            o, h, l, c = F.num(o), F.num(h), F.num(l), F.num(c)
            if None not in (o, h, l, c):
                rows.append([int(ts.timestamp()), o, h, l, c, F.num(v) or 0])
        if not rows:
            raise ValueError(f"No intraday prices for {t} right now.")
        return rows
    rows = F.cached(("planbars", t, interval), 45, load)
    return [[dt.datetime.fromtimestamp(r[0], ET)] + r[1:] for r in rows]


def get_options(sym):
    rows = F.opt_chain(sym)
    spot = F.opt_spot(sym)
    _, by, flip, _, _ = F.gex_calc(rows, spot)
    return rows, spot, by, flip


def get_earnings(t, today):
    d = F.earnings_date(t)
    if not d or d < today.isoformat():
        return None
    days = (dt.date.fromisoformat(d) - today).days
    return {"d": d, "days": days, "tm": F.earn_session(t) if days <= 14 else ""}


def index_gap(bars, spot, now):
    """How far the future trades above its index, both taken at the same moment: now while stocks trade, else at the last stock close."""
    if not bars:
        return None
    if F._trading_day(now.date()) and dt.time(9, 30) <= now.time() < close_time(now.date(), "stock"):
        return bars[-1][4] - spot
    d = now.date() if F._trading_day(now.date()) and now.time() >= dt.time(9, 30) else step_day(now.date(), -1)
    shut = dt.datetime.combine(d, close_time(d, "stock"), tzinfo=ET)
    at = [b for b in bars if shut - dt.timedelta(hours=2) <= b[0] < shut]
    return at[-1][4] - spot if at else None


def chart_bars(bars, span, kind):
    """The last 2 days for Day, the last 10 for Week (stocks: regular hours). Times are New York wall clock written as if UTC."""
    if span == "WEEK" and kind in ("stock", "index"):
        bars = [b for b in bars if dt.time(9, 30) <= b[0].time() < close_time(b[0].date(), kind)]
    keep = set(sorted({bar_day(b[0], kind) for b in bars})[-(2 if span == "DAY" else 10):])
    return [[int(b[0].timestamp() + b[0].utcoffset().total_seconds())] + [round(x, 4) for x in b[1:5]] for b in bars if bar_day(b[0], kind) in keep]


# ------------------------------------------------------------------ the page
def build(t, span, now):
    kind = kind_of(t)
    plan, last_day = session_days(now, kind)
    today = plan if kind == "crypto" else now.date()
    opt_sym = FUT_OPTIONS.get(t) if kind == "future" else None if kind == "crypto" else F.OPT_ALIAS.get(t, t)

    def safe(job):
        try:
            return job(), None
        except Exception as e:
            return None, e
    jobs = [lambda: get_daily(t), lambda: get_bars(t, "5m" if span == "DAY" else "30m"),
            (lambda: get_options(opt_sym)) if opt_sym else (lambda: None),
            lambda: F.cal_events(8),
            (lambda: get_earnings(t, now.date())) if kind == "stock" else (lambda: None)]
    (daily, e_daily), (bars, _), (opts, e_opts), (cal, e_cal), (earn, _) = F.pmap(safe, jobs, 5)
    if e_daily is not None:
        raise e_daily
    missing = []
    bars = bars or []
    daily = fill_daily(daily, bars, last_day, kind)
    iso = plan.isoformat()
    done = [r for r in daily if r[0] < iso]
    if len(done) < 2:
        raise ValueError(f"{t} does not have enough price history for a plan yet.")
    if bars:
        last, at = bars[-1][4], min(now, bars[-1][0] + dt.timedelta(minutes=5 if span == "DAY" else 30))  # a bar is named after its start
    else:
        missing.append("Intraday prices did not load, so today's levels and the chart are left out.")
        at = None
        try:
            last = F.cached(("planlast", t), 45, lambda: F.last_price(t))
        except Exception:
            last = daily[-1][4]
    dp = 4 if last < 2 else 2

    stats = today_stats(bars, plan, now, kind)
    if span == "DAY":
        levels = day_levels(done, stats, today, plan, kind)
    else:
        rows = [r for r in daily if r[0] <= iso]
        if "open" in stats and not any(r[0] == iso for r in rows):
            rows.append([iso, stats["open"], stats["hi"] if "hi" in stats else stats["open"], stats["lo"] if "lo" in stats else stats["open"], last])
        levels = week_levels(rows, plan, last)

    iv = exp = None
    approx = False
    if opts:
        rows_o, spot, by, flip = opts
        shift = 0.0
        if kind == "future":
            shift = index_gap(bars, spot, now)
            approx = True
        if shift is not None:
            call, put = walls(by, last - shift)
            if flip and abs(flip / (last - shift) - 1) > 0.12:
                flip = None
            levels += option_levels(call, put, flip, shift)
            iv, exp = atm_iv(rows_o, last - shift, now.date())
        else:
            missing.append("Option levels need today's futures prices, which did not load.")
    elif opt_sym:
        if "No listed options" in str(e_opts):
            missing.append("No listed options, so there are no option levels and no priced range.")
        else:
            missing.append("Options data did not load, so option levels and the priced range are left out.")
    elif kind != "crypto":
        missing.append("No options data for this one, so there are no option levels and no priced range.")
    else:
        missing.append("No options data here, so there are no option levels and no priced range.")

    levels = pick_levels(merge_levels(levels, last), last)
    for x in levels:
        x["v"], x["dist"] = round(x["v"], dp), round(x["dist"], 2)

    move = None
    if iv:
        n = 1 if span == "DAY" else days_left(plan)
        base = done[-1][4] if span == "DAY" else last
        size = implied_move(base, iv, n)
        move = {"pct": size / base * 100, "size": size, "lo": base - size, "hi": base + size, "base": base, "days": n, "exp": exp, "approx": approx,
                "from": f"{day_word(dt.date.fromisoformat(done[-1][0]), today).lower()} close" if span == "DAY" else "the price now"}
        if span == "DAY":
            move["from"] = move["from"] if move["from"].split("'")[0] in ("today", "yesterday") else move["from"].capitalize()
    hist = history_check(done, move["days"] if move else 1, move["pct"]) if move else None
    usual = atr(done)
    rng = None
    if usual:
        rng = {"v": usual, "pct": usual / last * 100, "used": None}
        if span == "DAY" and "hi" in stats:
            rng["used"] = (stats["hi"] - stats["lo"]) / usual * 100
            rng["today"] = stats["hi"] - stats["lo"]

    events, cal_end = [], event_window(now, plan, span)[1]
    if cal:
        events = pick_events(cal[0], t, kind, now, plan, span)
        if cal[1]:
            missing.append("The calendar could not load: " + ", ".join(cal[1]) + ".")
    else:
        missing.append("The calendar did not load.")
    if earn:
        first, end, half = event_window(now, plan, span)
        d = dt.date.fromisoformat(earn["d"])
        earn["soon"] = bool(first <= earn["d"] <= end and not (earn["d"] == half and earn["tm"] == "After close"))
        earn["label"] = f"{d:%a, %b} {d.day}"

    root = t[:-2] if kind == "future" else ""
    point = None
    if root in POINTS:
        mult, micro, mm = POINTS[root]
        point = {"root": root, "mult": mult, "micro": micro, "micro_mult": mm}

    return {"type": "x", "x": "plan", "t": t, "span": span, "kind": kind, "last": last, "dp": dp,
            "asof": f"{at:%a %b} {at.day}, {at.hour % 12 or 12}:{at:%M} {'am' if at.hour < 12 else 'pm'} New York" if at else "",
            "for": "" if plan == today else f"{plan:%A, %b} {plan.day}", "cal_end": cal_end, "today": now.date().isoformat(),
            "pre": bool(kind == "stock" and plan == today and dt.time(4) <= now.time() < dt.time(9, 30)),
            "sentence": sentence(levels, last, averages(done), dp), "levels": levels, "move": move, "atr": rng, "hist": hist,
            "events": events, "earn": earn, "point": point, "bars": chart_bars(bars, span, kind), "missing": missing}


@F.fn("plan", "Game plan: key levels, the move options are pricing and what is coming up, for today or this week", "NVDA PLAN [DAY WEEK]")
def plan(t="", a="", span="", **kw):
    t = F.T(t)
    t = INDEX_NAMES.get(t, t)
    words = F.args(a)
    asked = str(span or "").upper() or next((w for w in words if w in ("DAY", "WEEK")), "")
    block = build(t, "WEEK" if asked == "WEEK" else "DAY", F.et_now())
    block["asked"] = bool(asked)
    return {"title": f"{t} game plan", "sub": "", "ctx": t, "blocks": [block],
            "source": "Prices and option chains from Yahoo (free, can be delayed). Walls, flip and ranges are our own calculation. "
                      "Calendar from the Fed, FRED, BLS, the US Treasury and Yahoo. For learning, not advice."}


F.FAST_OK.add("plan")
