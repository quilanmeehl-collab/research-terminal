"""How far it goes: the chance that a move gets to the next prices, counted in the stock's own past.

A move starts when the price closes back by the turn size from the best price of the move before, and it ends the same way.
The turn size is a share of a normal day (high to low, average of the 20 days before), so calm and wild times can be compared.
How far the finished moves went gives the levels: half of them got this far, one in five that far.

Tried out before it was built, on open five-minute prices of the Nasdaq 100, S&P 500, gold and oil from 2012 to 2020, with the sizes
and the amount of history this page uses and only what was known at the time: see LONG_TEST. The same candles with the direction of each
one decided by a coin get as far as the real ones, so the levels say how far and not which way. That is said on the page too.

The sums are small functions that take plain lists and give numbers back. A daily row is [date "2026-12-22", open, high, low, close]."""
import base64
import datetime as dt
import re

import numpy as np

import rt_functions as F
import rt_plan as P

# key, words, share of a normal day, Yahoo's interval and how much of it there is, minutes in one candle
SIZES = [("Small", "a fifth of a normal day", .2, "5m", "60d", 5), ("Medium", "half a normal day", .5, "60m", "730d", 60),
         ("Big", "one normal day", 1.0, "60m", "730d", 60), ("Long", "three normal days", 3.0, "1d", "25y", 1440)]
CHANCES = (80, 50, 20, 10, 5)
LEAST = 40             # finished moves needed before a level means anything
FEW = 10               # moves that got at least this far, needed for a chance from here
LONG_TEST = {"n": 139908, "said": [80, 50, 20, 10, 5], "came": [79.7, 49.9, 20.2, 10.3, 5.3]}
VIEWS = ("Moves", "Stop and target")


# ------------------------------------------------------------------ the sums
def day_sizes(rows, n=20):
    """{date: average high to low of the n days before it}. The last entry, "", is for a day that has no row yet."""
    out, rng = {}, [r[2] - r[3] for r in rows]
    for i in range(n, len(rows) + 1):
        out[rows[i][0] if i < len(rows) else ""] = sum(rng[i - n:i]) / n
    return out


def sizes_for(days, table):
    """The normal day behind every candle. A day without a row of its own (a holiday, today) takes the next one there is."""
    keys = sorted(k for k in table if k)
    if not keys and "" not in table:
        return np.full(len(days), np.nan)
    at = np.searchsorted(keys, days) if keys else np.zeros(len(days), int)
    vals = np.array([table[k] for k in keys] + [table.get("", np.nan)])
    out = vals[at]
    if keys:
        out[np.asarray(days) < keys[0]] = np.nan
    return out


def moves(h, l, c, size):
    """Finished moves [(start, end, direction, price at the start, turn size, how far it got in turn sizes)] and the one still going:
    (start, direction, price, turn size, best price) or None. A turn needs a close, getting somewhere only a touch."""
    h, l, c, size = (np.asarray(x, float).tolist() for x in (h, l, c, size))
    done, d, s, c0, z, best = [], 0, 0, 0.0, 0.0, 0.0
    hi = lo = c[0] if c else 0.0
    for i in range(1, len(c)):
        x = c[i]
        if d == 0:
            hi, lo = max(hi, h[i]), min(lo, l[i])
            d = 1 if x >= lo + size[i] else -1 if x <= hi - size[i] else 0
            if not d:
                continue
        elif d == 1:
            if h[i] > best:
                best = h[i]
            if x > best - z:
                continue
            done.append((s, i, 1, c0, z, (best - c0) / z))
            d = -1
        else:
            if l[i] < best:
                best = l[i]
            if x < best + z:
                continue
            done.append((s, i, -1, c0, z, (c0 - best) / z))
            d = 1
        s, c0, z, best = i, x, size[i], x
    return done, ((s, d, c0, z, best) if d else None)


def share(past, x):
    """How many of 100 past moves got at least this far."""
    return float((np.asarray(past) >= x - 1e-9).mean() * 100) if len(past) else 0.0


def quantiles(past):
    return [float(q) for q in np.quantile(past, [1 - p / 100 for p in CHANCES])]


def same_side(done, d, both):
    """Long moves up go further than long moves down, so there each direction is counted for itself when there are enough of both."""
    own = [m[5] for m in done if m[2] == d]
    return own if both and min(len(own), len(done) - len(own)) >= LEAST else [m[5] for m in done]


def held_up(done, both=False):
    """Every move against levels made only from the moves that had ended before it: how many were tried, how many of 100 got there."""
    hit = []
    for i in range(LEAST, len(done)):
        hit.append(done[i][5] >= np.array(quantiles(same_side(done[:i], done[i][2], both))) - 1e-9)
    return (len(hit), [round(float(v) * 100, 1) for v in np.mean(hit, axis=0)]) if hit else (0, [])


def going_on(done):
    """The chance to add one more turn size: from the start, and for moves that had already gone further than four in five do."""
    x = np.array([m[5] for m in done])
    far = float(np.quantile(x, .8))
    late = x >= far
    return {"start": share(x, 1), "far": float((x[late] >= far + 1).mean() * 100), "n": int(late.sum())}


def coin(h, l, c, size, times=8, seed=11):
    """The same candles, each one turned upside down or not by a coin. What is left is how much it moves, without any direction."""
    h, l, c = (np.asarray(x, float) for x in (h, l, c))
    was = np.r_[c[0], c[:-1]]
    up, down, step, rng, out = h - was, l - was, c - was, np.random.default_rng(seed), []
    for _ in range(times):
        flip = rng.random(len(c)) < .5
        c2 = c[0] + np.cumsum(np.where(flip, -step, step))
        w2 = np.r_[c[0], c2[:-1]]
        out += [m[5] for m in moves(w2 + np.where(flip, -down, up), w2 + np.where(flip, -up, down), c2, size)[0]]
    return out


def new_best(h, l, c, done):
    """After a pullback: the chance to pass the best price of the move before it turns, as a line a + b * room, where room is 1 at the
    best price and 0 at the turn. Learned from every candle of the finished moves."""
    room, hit = [], []
    for s, e, d, c0, z, far in done:
        if e - s < 2:
            continue
        x = np.asarray(h[s:e] if d > 0 else l[s:e], float).copy()
        x[0] = c0
        best = np.maximum.accumulate(x) if d > 0 else np.minimum.accumulate(x)
        room.append((np.asarray(c[s:e], float) - (best - d * z)) * d / z)
        hit.append((best - c0) * d / z < far - 1e-9)
    if not room or sum(map(len, room)) < 400:
        return .1, .88                       # what the long test gave
    r, y = np.concatenate(room), np.concatenate(hit).astype(float)
    b, a = np.polyfit(r, y, 1)
    return float(a), float(b)


def first_touch(h, l, c, stop, target, d, step=1, wait=6000):
    """From the close of every step-th candle: is the target touched before the stop? Counts [target, stop, neither yet] and the usual
    number of candles. Both inside one candle counts as the stop, nobody can tell which came first."""
    h, l, c = (np.asarray(x, float) for x in (h, l, c))
    n = len(c)
    at = np.arange(0, n - 1, step)
    good, bad, took = 0, 0, []
    up, down = (c + target, c - stop) if d > 0 else (c + stop, c - target)
    for k in range(1, min(wait, n)):
        at = at[at + k < n]
        if not len(at):
            break
        a, b = h[at + k] >= up[at], l[at + k] <= down[at]
        win, lose = (a, b) if d > 0 else (b, a)
        g, s = int((win & ~lose).sum()), int(lose.sum())
        good, bad = good + g, bad + s
        if g + s:
            took.append((k, g + s))
            at = at[~(win | lose)]
    left = len(np.arange(0, n - 1, step)) - good - bad
    mid = 0
    if took:
        ks, ns = np.array(took).T
        mid = int(ks[np.searchsorted(np.cumsum(ns), ns.sum() / 2)])
    return [good, bad, left], mid


# ------------------------------------------------------------------ prices
def get_candles(t, size):
    """[time, open, high, low, close] as arrays. Kept packed: a year of hours is a short text instead of ten thousand small lists."""
    _, _, _, iv, period, _ = size

    def load():
        for p in (period, {"5m": "1mo", "60m": "2y", "1d": "max"}[iv]):      # Yahoo now and then refuses the longest span it has
            df = F.yft(t).history(period=p, interval=iv, prepost=False, auto_adjust=False)
            if len(df):
                break
        else:
            raise ValueError(f"No prices for {t} right now.")
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        df = df[df["Low"] > 0]
        if len(df) < 60:
            raise ValueError(f"{t} does not have enough price history for this yet.")
        ts = np.array([int(x.timestamp()) for x in df.index], dtype=np.int64)
        px = df[["Open", "High", "Low", "Close"]].to_numpy(dtype=np.float32)
        return {"n": len(ts), "t": base64.b64encode(ts.tobytes()).decode(), "p": base64.b64encode(px.tobytes()).decode()}
    d = F.cached(("reachpx", t, iv), 60 if iv == "5m" else 300 if iv == "60m" else 1800, load)
    ts = np.frombuffer(base64.b64decode(d["t"]), dtype=np.int64)
    return ts, np.frombuffer(base64.b64decode(d["p"]), dtype=np.float32).reshape(-1, 4).astype(float)


def day_names(ts, kind, iv):
    if iv == "1d":
        return [dt.datetime.fromtimestamp(int(x) + 43200, dt.timezone.utc).date().isoformat() for x in ts]
    return [P.bar_day(dt.datetime.fromtimestamp(int(x), P.ET), kind).isoformat() for x in ts]


def prepare(t, size, now):
    """Candles, the normal day behind each one, and whether the last candle is still being made."""
    kind, iv, mins = P.kind_of(t), size[3], size[5]
    ts, px = get_candles(t, size)
    days = day_names(ts, kind, iv)
    if iv == "1d":
        rows = [[d, *map(float, p)] for d, p in zip(days, px)]
    else:
        rows = P.get_daily(t)
        close = {r[0]: r[4] for r in rows}
        seen = [d for d in dict.fromkeys(days) if d in close][-6:-1]      # a split that only one of the two knows about would ruin every size
        last = {d: float(px[i][3]) for i, d in enumerate(days)}
        if any(abs(last[d] / close[d] - 1) > .25 for d in seen):
            raise ValueError(f"The prices of {t} do not fit together right now, most likely because of a stock split. Try again tomorrow.")
    normal = sizes_for(days, day_sizes(rows))
    ok = ~np.isnan(normal) & (normal > 0)
    if ok.sum() < 60:
        raise ValueError(f"{t} does not have enough price history for this yet.")
    ts, px, days, normal = ts[ok], px[ok], [d for d, k in zip(days, ok) if k], normal[ok]
    late = 16 if kind == "future" else 1
    if iv == "1d":
        making = bool(days[-1] >= now.date().isoformat() and (kind != "stock" or F.market_open()))
    else:
        making = now.timestamp() < int(ts[-1]) + (mins + late) * 60
    return kind, ts, px, days, normal, making


def when(ts, iv, now):
    a = dt.datetime.fromtimestamp(int(ts), P.ET)
    if iv == "1d":
        a = dt.datetime.fromtimestamp(int(ts) + 43200, dt.timezone.utc)
        return f"{a:%b} {a.day}" + ("" if a.year == now.year else f", {a.year}")
    tm = f"{a.hour % 12 or 12}:{a:%M} {'am' if a.hour < 12 else 'pm'}"
    return tm if a.date() == now.date() else f"{a:%a, %b} {a.day}, {tm}"


def lasting(bars, mins, per_day):
    """Trading time in words."""
    if mins == 1440:
        return "1 trading day" if round(bars) <= 1 else f"{round(bars)} trading days"
    m = bars * mins
    if m < 100:
        return f"{int(round(m / 5) * 5) or 5} minutes"
    if m < per_day * mins * 1.1:
        return f"{round(m / 60)} hours"
    d = m / (per_day * mins)
    return f"{d:.1f} trading days".replace(".0 ", " ")


def ends(t, kind, ts, days):
    """How many candles a normal day has."""
    n = {}
    for d in days:
        n[d] = n.get(d, 0) + 1
    v = sorted(n.values())
    return v[len(v) // 2]


# ------------------------------------------------------------------ the two answers
def turn_line(h, l, done, live):
    """[(candle, price, direction)]: the price a close has to pass for the move to be over, for every candle of these moves and of the one still going."""
    line = []
    for s, e, d, c0, z in [m[:5] for m in done] + [(live[0], len(h), live[1], live[2], live[3])]:
        x = np.asarray(h[s:e] if d > 0 else l[s:e], float).copy()
        x[0] = c0
        best = np.maximum.accumulate(x) if d > 0 else np.minimum.accumulate(x)
        line += [(s + i, float(v - d * z), d) for i, v in enumerate(best)]
    return line


def build_moves(t, size, now):
    key, words, k, iv, _, mins = size
    kind, ts, px, days, normal, making = prepare(t, size, now)
    dp = 4 if px[-1][3] < 2 else 2
    n = len(ts) - (1 if making else 0)           # a candle that is still being made can touch a price, but it cannot turn the move
    h, l, c, z = px[:, 1], px[:, 2], px[:, 3], normal * k
    done, live = moves(h[:n], l[:n], c[:n], z[:n])
    long_ = iv == "1d"
    if len(done) < LEAST or not live:
        raise ValueError(f"{t} made only {len(done)} moves of this size in the prices we can get, too few to count. Try a smaller size.")
    per_day, last = ends(t, kind, ts, days), float(c[-1])
    s, d, c0, z0, best = live
    if making:
        best = max(best, float(h[-1])) if d > 0 else min(best, float(l[-1]))
    turn, gone = best - d * z0, (best - c0) * d / z0
    past, other = same_side(done, d, long_), same_side(done, -d, long_)
    room = min(1.0, max(0.0, (last - turn) * d / z0))
    a, b = new_best(h[:n], l[:n], c[:n], done)
    again = min(1.0, max(0.0, a + b * room))
    here = share(past, gone)
    many = here / 100 * len(past) >= FEW
    levels = []
    for p, q in zip(CHANCES, quantiles(past)):
        got = q <= gone + 1e-9
        levels.append({"p": p, "v": round(c0 + d * z0 * q, dp), "got": got, "now": None if got or not many else round(again * share(past, q) / here * 100)})
    z1 = float(z[-1])
    after = [{"p": p, "v": round(turn - d * z1 * q, dp)} for p, q in zip(CHANCES[:4], quantiles(other))]
    tested, came = held_up(done, long_)
    fake = coin(h[:n], l[:n], c[:n], z[:n], 8 if n > 2500 else 24)
    real = [m[5] for m in done]
    far = float(np.quantile(real, .8))
    show = {"5m": 170, "60m": 220, "1d": 380}[iv]
    lo_ = max(0, len(ts) - show)
    line = turn_line(h, l, done[-60:], live)
    clock = (lambda x: int(x) + 43200 - (int(x) + 43200) % 86400) if long_ else (lambda x: int(x) + int(dt.datetime.fromtimestamp(int(x), P.ET).utcoffset().total_seconds()))
    recent = [{"at": when(ts[e_], iv, now), "d": d_, "by": round(f_ * z_, dp), "pct": round(f_ * z_ / c0_ * 100, 2), "took": lasting(e_ - s_, mins, per_day), "beat": round(100 - share(past if d_ == d else other, f_))}
              for s_, e_, d_, c0_, z_, f_ in reversed(done[-6:])]
    return {"t": t, "kind": kind, "size": key, "words": words, "dp": dp, "z": round(z1, dp), "zpct": round(z1 / last * 100, 2), "day": round(float(normal[-1]), dp),
            "iv": {"5m": "5-minute", "60m": "one-hour", "1d": "daily"}[iv], "last": round(last, dp), "at": when(ts[-1] + (0 if long_ else 60 * mins if not making else 0), iv, now), "making": making,
            "d": d, "since": when(ts[s] + (0 if long_ else 60 * mins), iv, now), "from": round(c0, dp), "best": round(best, dp), "gone": round(abs(best - c0), dp),
            "beat": round(100 - here), "turn": round(turn, dp), "under": bool((last - turn) * d < 0), "again": round(again * 100), "many": many,
            "levels": levels, "after": after, "n": len(done), "span": [days[0], days[-1]], "lasts": lasting(float(np.median([m[1] - m[0] for m in done])), mins, per_day),
            "tested": tested, "said": list(CHANCES), "came": came, "long": LONG_TEST, "more": going_on(done),
            "coin": {"far": round(share(fake, far)), "real": 20}, "own": bool(long_ and past is not real and len(past) != len(done)),
            "recent": recent, "bars": [[clock(ts[i])] + [round(float(v), dp) for v in px[i]] for i in range(lo_, len(ts))],
            "line": [[clock(ts[i]), round(v, dp), d_] for i, v, d_ in line if i >= lo_],
            "turns": [[clock(ts[m[0]]), m[2]] for m in done if m[0] >= lo_] + ([[clock(ts[s]), d]] if s >= lo_ else [])}


# ------------------------------------------------------------------ the same on the normal chart (the indicator Move lines of GP)
CHART = {"1D": SIZES[0], "5D": SIZES[1], "10Y": None, "MAX": None}      # every chart of daily candles shows the long moves
KEEP = {"5m": 900, "60m": 260, "1d": 1400}                               # candles handed over, more than the longest chart needs


def get_moves(t, size, now):
    return F.cached(("reach", t, size[0]), 60 if size[3] == "5m" else 300, lambda: build_moves(t, size, now))


def get_line(t, size, now):
    """The turn line and the turns of every candle a chart can show: times as seconds, or as dates for daily candles."""
    def load():
        _, ts, px, days, normal, making = prepare(t, size, now)
        n = len(ts) - (1 if making else 0)
        done, live = moves(px[:n, 1], px[:n, 2], px[:n, 3], normal[:n] * size[2])
        if not live:
            raise ValueError("no move yet")
        lo = max(0, len(ts) - KEEP[size[3]])
        at = (lambda i: days[i]) if size[3] == "1d" else (lambda i: int(ts[i]))
        line = [x for x in turn_line(px[:, 1], px[:, 2], [m for m in done if m[1] > lo], live) if x[0] >= lo]
        return {"at": [at(i) for i, _, _ in line], "v": [round(v, 4) for _, v, _ in line], "d": [d for _, _, d in line], "c": [round(float(px[i][3]), 4) for i, _, _ in line],
                "turns": [[at(m[0]), m[2]] for m in done if m[0] >= lo] + ([[at(live[0]), live[1]]] if live[0] >= lo else []), "start": at(max(live[0], lo))}
    return F.cached(("reachline", t, size[0]), 60 if size[3] == "5m" else 300, load)


def on_chart(t, period, x, close, ts=None, step=0):
    """What GP draws for its candles x (their names on the chart; ts and step: start and length in seconds, for candles within a day), and the sentence with it.
    The numbers are the ones of the page How far it goes."""
    size = CHART.get(period, SIZES[3])
    if not size:
        return None, "Move lines work on charts up to 5 years. Pick a shorter one to see them."
    t, now = P.INDEX_NAMES.get(t, t), F.et_now()
    try:
        b, ln = get_moves(t, size, now), get_line(t, size, now)
    except ValueError:
        return None, f"{t} does not have enough price history for the move lines on this chart."
    if ts is None:
        own, mine = np.array(ln["at"]), np.array(x)
        spot = lambda q: int(np.searchsorted(mine, q))                    # the candle of that day
    else:
        own, mine = np.array(ln["at"], dtype=np.int64), np.array(ts, dtype=np.int64)
        spot = lambda q: int(np.searchsorted(mine, q, "right")) - 1       # the candle it falls into
    see = mine if ts is None else mine + max(0, step - size[5] * 60)
    at = np.searchsorted(own, see, "right") - 1
    if (at < 0).all() or np.median([abs(ln["c"][k] / close[i] - 1) for i, k in enumerate(at) if k >= 0 and close[i]]) > .02:
        return None, f"The prices of {t} do not fit together right now, most likely because of a stock split. The move lines come back when they do."
    line, was = [], 0
    for i, k in enumerate(at):
        if k >= 0:
            line.append([x[i], ln["v"][k], 1 if was and was != ln["d"][k] else 0])
            was = ln["d"][k]
    turns = {}
    for q, d in ln["turns"]:
        k = spot(q)
        if 0 <= k < len(x) and q >= (x[0] if ts is None else ts[0]):
            turns[k] = d
    k0 = min(max(spot(ln["start"]), 0), len(x) - 1)
    lv = [{"v": q["v"], "now": q["now"]} for q in b["levels"] if not q["got"] and q["now"] is not None] if b["many"] else []
    nm, far = re.sub(r"=F$|^\^|-USD$", "", t), lambda v: f"{v:,.{b['dp']}f}"
    say = f"Move lines: {nm} has been going {'up' if b['d'] > 0 else 'down'} since {b['since']}, further than {b['beat']} of 100 past moves. "
    say += (f"The price is past the turn line now, a close there ends the move. " if b["under"] else
            f"Chance of {far(lv[0]['v'])} before it turns: {lv[0]['now'] or 'under 1'}%. " if lv else "Too few went this far to give a chance for more. ")
    return {"line": line, "turns": [[x[k], d] for k, d in sorted(turns.items())][-40:], "from": b["from"], "at": x[k0], "d": b["d"], "best": b["best"], "turn": b["turn"],
            "lv": lv[:4]}, say + "It says how far, not which way."


def nice(x):
    """A distance people would type: 63.7 becomes 65, 1.234 becomes 1.25."""
    if x <= 0:
        return 0
    step = 10 ** np.floor(np.log10(x)) / 20
    return float(round(np.round(x / step) * step, 6))


def build_stop(t, now, stop=None, target=None):
    size = SIZES[0]
    kind, ts, px, days, normal, making = prepare(t, size, now)
    n = len(ts) - (1 if making else 0)
    h, l, c, day, last = px[:n, 1], px[:n, 2], px[:n, 3], float(normal[-1]), float(px[-1][3])
    stop = stop or nice(day * .15)
    target = target or nice(stop * 2)
    if not (day * .02 <= stop <= day * 2 and day * .02 <= target <= day * 3):
        raise ValueError(f"Pick distances between {nice(day * .02):g} and {nice(day * 2):g} for {t}. A normal day is {nice(day):g} from low to high, and there are only about 60 days of five-minute prices to count in.")
    rows = []
    for x in dict.fromkeys([target, stop, nice(stop * 1.5), stop * 2, stop * 3]):
        if x > day * 3:
            continue
        r = {"target": round(x, 6), "need": round(stop / (stop + x) * 100, 1), "mine": x == target}
        for nm, d in (("up", 1), ("down", -1)):
            (good, bad, left), mid = first_touch(h, l, c, stop, x, d, 3)
            r[nm], r[nm + "_n"], r[nm + "_mid"] = (round(good / (good + bad) * 100, 1) if good + bad else None), good + bad, mid
            r["left"] = max(r.get("left", 0), round(left / max(1, good + bad + left) * 100))
        rows.append(r)
    root = t[:-2] if kind == "future" else ""
    point = P.POINTS.get(root)
    mine = rows[0]
    return {"t": t, "kind": kind, "last": round(last, 4 if last < 2 else 2), "dp": 4 if last < 2 else 2, "day": round(day, 4 if last < 2 else 2), "stop": stop, "target": target,
            "rows": sorted(rows, key=lambda r: r["target"]), "need": mine["need"], "up": mine["up"], "down": mine["down"], "n": mine["up_n"], "left": mine["left"],
            "lasts": lasting(max(1, (mine["up_mid"] + mine["down_mid"]) / 2), 5, ends(t, kind, ts, days)), "days": len(set(days)), "span": [days[0], days[-1]],
            "point": {"root": root, "mult": point[0], "micro": point[1], "micro_mult": point[2]} if point else None}


@F.fn("reach", "How far it usually goes: the chance of the next prices and of your target before your stop, counted in this stock's own past", "NVDA REACH [SMALL MEDIUM BIG LONG] · NQ REACH")
def reach(t="", a="", size="", view="", stop="", target="", **kw):
    t = F.T(t)
    t = P.INDEX_NAMES.get(t, t)
    words = F.args(a)
    asked = str(size or "").title() or next((w.title() for w in words if w.title() in [s[0] for s in SIZES]), "")
    z = next((s for s in SIZES if s[0] == asked), SIZES[0])
    now = F.et_now()
    st, tg = F.num(stop), F.num(target)
    if view == VIEWS[1] or "STOP" in words:
        if (st is not None and st <= 0) or (tg is not None and tg <= 0):
            raise ValueError("Type the distance from your entry to your stop and to your target, for example 60 and 120.")
        body = {"view": VIEWS[1], **F.cached(("reachst", t, st, tg), 300, lambda: build_stop(t, now, st, tg))}
    else:
        body = {"view": VIEWS[0], **get_moves(t, z, now)}
    return {"title": f"{t} how far it goes", "sub": "", "ctx": t, "blocks": [{"type": "x", "x": "reach", "sizes": [s[0] for s in SIZES], "asked": bool(asked), **body}],
            "source": "Prices from Yahoo (free, can be delayed). The levels and chances are our own count of this stock's past moves. For learning, not advice."}


F.FAST_OK.add("reach")
