"""What happened next: how a setup worked out in the past, and which stocks show it today.

The numbers are worked out at night by this same file run as a small program of its own
(python rt_setups.py build), so its memory goes back to the system when it is done. That program
only needs numpy and sqlite; the site itself is not loaded into it."""
import datetime as dt
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import threading
import time

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as windows

if __name__ == "rt_setups":          # loaded by the site; the nightly program and the tests use the rules without it
    import rt_functions as F

VERSION = 2            # raise it when a rule changes, so the file is made again
HORIZONS = (1, 5, 20, 60)
PAUSE = 10             # trading days before the same stock can count again
START = 270            # first day that counts: by then the 52-week and 200-day rules can work, so every number covers the same days
MIN_PRICE = 3.0
MIN_DAY = 20           # stocks needed on a day before it can serve as the comparison
MIN_CASES, MIN_DAYS, MIN_BLOCKS = 100, 30, 6
MIN_GAP = {1: 0.3, 5: 0.3, 20: 1.0, 60: 2.0}   # points of average change. Over weeks the missing losers favor drops and jumpy stocks, so more is asked there
MAX_DAYS = 2520        # never more than ten years, to keep the memory small

# code: (group, short name, "After ...", exact rule)
SETUPS = {
    "GAPUP": (0, "Gap up", "a gap up of 4% or more", "The stock opened at least 4% above the close of the day before."),
    "GAPDOWN": (0, "Gap down", "a gap down of 4% or more", "The stock opened at least 4% below the close of the day before."),
    "DROP": (0, "10% drop", "a drop of 10% or more in 5 days", "The close was 10% or more below the close 5 trading days earlier."),
    "RUN": (0, "15% run", "a run of 15% or more in 5 days", "The close was 15% or more above the close 5 trading days earlier."),
    "VOLUME": (0, "Heavy volume", "an up day on 3 times the usual volume", "The stock closed up and traded at least 3 times its average number of shares of the 50 days before."),
    "HIGH": (1, "52-week high", "a new 52-week high", "The stock closed above every close of the past 52 weeks, after at least 20 trading days without doing that."),
    "LOW": (1, "52-week low", "a new 52-week low", "The stock closed below every close of the past 52 weeks, after at least 20 trading days without doing that."),
    "OVERSOLD": (1, "Oversold", "the RSI fell below 30", "The 14-day RSI (a 0 to 100 score of recent gains against losses) fell below 30."),
    "OVERBOUGHT": (1, "Overbought", "the RSI rose above 70", "The 14-day RSI (a 0 to 100 score of recent gains against losses) rose above 70."),
    "GOLDEN": (2, "Golden cross", "a golden cross", "The average close of the last 50 days crossed above the average of the last 200 days."),
    "DEATH": (2, "Death cross", "a death cross", "The average close of the last 50 days crossed below the average of the last 200 days."),
    "DIP": (2, "Dip in an uptrend", "the first dip in an uptrend", "The stock closed below its 20-day average for the first time in 20 days, while above a 200-day average that is rising."),
    "STREAK": (2, "5 down days", "5 down days in a row", "The stock closed lower than the day before, 5 days in a row."),
    "SQUEEZE": (3, "Tight range breakout", "a breakout from a tight range",
                "Within the last 5 days the 20-day price range was the tightest in 6 months, and now the stock closed above that range."),
    "INSIDE": (3, "Inside week", "an inside week", "This week's high and low both stayed inside last week's. It is judged at the close of the week's last day."),
}
GROUPS = ("Jumps", "New highs and lows", "Trend", "Quiet before a move")
# funds that can be in the price store (only company shares are counted)
FUNDS = ("SPY QQQ DIA IWM TLT GLD SLV USO UNG HYG LQD EEM EFA VNQ SMH XBI ARKK KRE XHB XLK XLF XLE XLV XLY XLP XLI XLU XLB XLRE XLC "
         "VOO VTI IVV VT VEA VWO VUG VTV SCHD SCHG JEPI JEPQ TQQQ SQQQ SOXL SOXS SPXL SPXS UPRO TSLL NVDL UVXY VXX SOXX IBIT FBTC BITO "
         "IEF SHY SGOV BIL AGG BND IAU GDX GDXJ XOP ITB IYR IJH IJR MDY RSP QQQM VYM VIG DVY ARKG FXI KWEB EWJ EWZ INDA MSTY TSLY NVDY CONY").split()


# ------------------------------------------------------------------ the rules (numpy only)
def weeknum(day):
    """Number of the Monday-to-Friday week; day = days since 1970-01-01, which was a Thursday."""
    return (day + 3) // 7


def rsi(c, n=14):
    """The usual RSI (Wilder): the first value averages the first 14 changes, then each day is smoothed in."""
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    d = np.diff(c)
    up, dn = np.maximum(d, 0).tolist(), np.maximum(-d, 0).tolist()
    u, w = sum(up[:n]) / n, sum(dn[:n]) / n
    for i in range(n, len(c)):
        if i > n:
            u, w = (u * (n - 1) + up[i - 1]) / n, (w * (n - 1) + dn[i - 1]) / n
        out[i] = 100.0 if w == 0 and u > 0 else 50.0 if w == 0 else 100 - 100 / (1 + u / w)
    return out


def mean_n(x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        s = np.concatenate(([0.0], np.cumsum(x)))
        out[n - 1:] = (s[n:] - s[:-n]) / n
    return out


def before(x, n):
    """For each day: how many of the n days before it were True (all False where there are not n days yet)."""
    s = np.concatenate(([0], np.cumsum(x)))
    out = np.zeros(len(x), int)
    out[n:] = s[n:-1] - s[:-n - 1]
    return out


def signals(idx, o, h, l, c, v, week):
    """Which days show each setup, using only that day and the days before it.
    idx: place of each of this stock's days in the market calendar. week: (week number per market day, is it the week's last day)."""
    n = len(c)
    S = {k: np.zeros(n, bool) for k in SETUPS}
    if n < 6:
        return S
    step = np.zeros(n, bool)                      # the day before is really the trading day before
    step[1:] = np.diff(idx) == 1
    prev = np.concatenate(([np.nan], c[:-1]))
    S["GAPUP"] = step & (o / prev - 1 >= 0.04 - 1e-6)
    S["GAPDOWN"] = step & (o / prev - 1 <= -0.04 + 1e-6)

    span5, move5 = np.zeros(n, bool), np.zeros(n)
    span5[5:] = idx[5:] - idx[:-5] == 5
    move5[5:] = c[5:] / c[:-5] - 1
    S["DROP"] = span5 & (move5 <= -0.10 + 1e-6)
    S["RUN"] = span5 & (move5 >= 0.15 - 1e-6)
    S["STREAK"] = span5 & (before(step & (c < prev), 4) == 4) & step & (c < prev)

    if n > 50:
        avg = np.full(n, np.inf)
        avg[50:] = mean_n(v, 50)[49:-1]
        S["VOLUME"] = step & (c > prev) & (v >= 3 * avg * (1 - 1e-6))

    if n > 251:
        w = windows(c[:-1], 251)                  # w[k] = the 251 closes before day k + 251
        for code, new_ in (("HIGH", c[251:] > w.max(1)), ("LOW", c[251:] < w.min(1))):
            new = np.zeros(n, bool)
            new[251:] = new_
            S[code] = new & (before(new, 20) == 0)
            S[code][:271] = False

    r = rsi(c)
    for i in range(29, n):
        S["OVERSOLD"][i] = r[i] < 30 and r[i - 1] >= 30
        S["OVERBOUGHT"][i] = r[i] > 70 and r[i - 1] <= 70

    ma20, ma50, ma200 = mean_n(c, 20), mean_n(c, 50), mean_n(c, 200)
    if n > 200:
        d = ma50 - ma200
        above, under = d > c * 1e-9, d < -c * 1e-9      # a hair of rounding is not a cross
        for code, now_ in (("GOLDEN", above), ("DEATH", under)):
            S[code][200:] = now_[200:] & ~now_[199:-1]
    if n > 219:
        below = c < ma20 * (1 - 1e-9)
        m = np.zeros(n, bool)
        m[219:] = (c[219:] > ma200[219:]) & (ma200[219:] > ma200[199:-20] * (1 + 1e-9))
        S["DIP"] = below & (before(below, 20) == 0) & m

    if n > 145:
        top, rng = np.full(n, np.nan), np.full(n, np.nan)
        top[19:] = windows(h, 20).max(1)
        rng[19:] = (top[19:] - windows(l, 20).min(1)) / c[19:]
        tight = np.zeros(n, bool)
        tight[144:] = rng[144:] <= windows(rng[19:], 126).min(1) * (1 + 1e-9)
        for k in range(1, 6):
            S["SQUEEZE"][k:] |= tight[:-k] & (c[k:] > top[:-k] * (1 + 1e-9))

    wk, last = week[0][idx], week[1][idx]
    first = np.flatnonzero(np.concatenate(([True], wk[1:] != wk[:-1])))
    if len(first) > 1:
        size = np.diff(np.concatenate((first, [n])))
        hi, lo = np.maximum.reduceat(h, first), np.minimum.reduceat(l, first)
        full = size >= np.bincount(week[0] - week[0][0])[wk[first] - week[0][0]]   # no day of that week is missing
        end = first + size - 1
        ok = (wk[first][1:] - wk[first][:-1] == 1) & full[1:] & full[:-1] & (hi[1:] <= hi[:-1]) & (lo[1:] >= lo[:-1]) & last[end][1:]
        S["INSIDE"][end[1:][ok]] = True
    return S


def pause(days):
    """Keep a signal, then skip the same stock for the next PAUSE trading days."""
    out, last = [], -10 ** 9
    for k in days:
        if k - last > PAUSE:
            out.append(k)
            last = k
    return out


def clean_stock(o, h, l, c, v):
    """Which of one stock's calendar days can be used: days with prices and volume, from the last jump that looks like a split
    that was never worked into the older prices."""
    good = np.flatnonzero((o > 0) & (c > 0) & (v > 0))
    if len(good) > 1:
        x = c[good].astype(float)
        jump = np.flatnonzero((x[1:] / x[:-1] > 2.5) | (x[1:] / x[:-1] < 0.35))
        if len(jump):
            good = good[jump[-1] + 1:]
    return good


# ------------------------------------------------------------------ the numbers
def load(db, skip=()):
    """The store as one table of stocks by market days for each of open, high, low, close and volume (float32).
    Market days are the days SPY has a price."""
    con = sqlite3.connect(db, timeout=30)
    try:
        con.execute("BEGIN")          # one picture of the store, also if it is being written to
        day_sql = "CAST(julianday(d) - 2440587.5 AS INTEGER)"
        cal = np.array([r[0] for r in con.execute(f"SELECT {day_sql} FROM bars WHERE t='SPY' AND c>0 ORDER BY d")], np.int32)[-MAX_DAYS:]
        if len(cal) < 70:
            raise ValueError("Not enough S&P 500 (SPY) prices in the store yet.")
        skip = set(skip) | set(FUNDS)
        names = [r[0] for r in con.execute("SELECT DISTINCT t FROM bars ORDER BY t")
                 if r[0] == "SPY" or not (r[0] in skip or any(x in r[0] for x in "^=") or r[0].endswith(("-USD", ".NYB")))]
        row = {t: i for i, t in enumerate(names)}
        M = {k: np.full((len(names), len(cal)), np.nan, np.float32) for k in "ohlcv"}
        cur = con.execute(f"SELECT t, {day_sql}, ifnull(o,0), ifnull(h,0), ifnull(l,0), ifnull(c,0), ifnull(v,0) FROM bars")
        first = int(cal[0])
        place = np.full(int(cal[-1]) - first + 1, -1, np.int32)
        place[cal - first] = np.arange(len(cal))
        while True:
            chunk = cur.fetchmany(20000)
            if not chunk:
                break
            chunk = [r for r in chunk if r[0] in row and r[1] is not None and 0 <= r[1] - first < len(place)]
            if not chunk:
                continue
            cols = list(zip(*chunk))
            i = np.array([row[t] for t in cols[0]], np.int32)
            k = place[np.array(cols[1], np.int32) - first]
            on = k >= 0
            for key, vals in zip("ohlcv", cols[2:]):
                M[key][i[on], k[on]] = np.array(vals, np.float32)[on]
    finally:
        con.close()
    return names, cal, M


def week_info(cal, holidays=()):
    wk = weeknum(cal.astype(np.int64))
    last = np.concatenate((wk[1:] != wk[:-1], [True]))
    d, off = dt.date(1970, 1, 1) + dt.timedelta(int(cal[-1])), set(holidays)    # the newest day: the exchange calendar says if more days follow
    d += dt.timedelta(1)
    while d.weekday() >= 5 or d.isoformat() in off:
        d += dt.timedelta(1)
    last[-1] = weeknum((d - dt.date(1970, 1, 1)).days) != wk[-1]
    return wk, last


def pc(x):
    """A share or a change as a percentage with two decimals, or None."""
    return None if x is None or not np.isfinite(x) else round(float(x) * 100, 2)


def describe(r, days, spy):
    """Plain numbers for a set of cases: r = their price changes, days = the signal day of each, spy = the S&P 500 change from that day."""
    if not len(r):
        return {"n": 0, "days": 0}
    q = np.percentile(r, [10, 25, 50, 75, 90])
    return {"n": int(len(r)), "days": int(len(np.unique(days))), "up": pc(np.mean(r > 0)), "p10": pc(q[0]), "p25": pc(q[1]), "med": pc(q[2]),
            "p75": pc(q[3]), "p90": pc(q[4]), "avg": pc(np.mean(r, dtype=np.float64)), "beat": pc(np.mean(r > spy[days]))}


def judge(r, days, day_avg, horizon):
    """Signals bunch up on the same days, so compare day by day: the average of a day's cases against the average of all stocks on that day.
    Cases days apart still share most of their following days, so the standard error is also worked out over blocks of days
    as long as the horizon, and the larger of the two is used."""
    ok = np.isfinite(day_avg[days])
    r, days = r[ok], days[ok]
    u, inv = np.unique(days, return_inverse=True)
    out = {"v": "few", "diff": None, "se": None}
    if not len(u):
        return out
    d = np.bincount(inv, r.astype(np.float64)) / np.bincount(inv) - day_avg[u]
    mean, m = float(d.mean()), len(d)
    out["diff"] = pc(mean)
    block = np.unique(u // max(horizon, 10), return_inverse=True)[1]
    g = int(block.max()) + 1
    if m < 2 or g < 2:
        return out
    plain = float(d.std(ddof=1)) / m ** 0.5
    sums = np.bincount(block, d - mean)
    se = max(plain, (g / (g - 1) * float((sums ** 2).sum())) ** 0.5 / m)
    out["se"] = pc(se)
    if len(r) >= MIN_CASES and m >= MIN_DAYS and g >= MIN_BLOCKS:
        out["v"] = "same" if abs(mean) * 100 < MIN_GAP.get(horizon, 0.3) or abs(mean) <= 2 * se else "better" if mean > 0 else "worse"
    return out


def compute(names, cal, M, shares=None, holidays=(), start=START, min_day=MIN_DAY):
    """Everything the page shows, as plain lists and numbers."""
    D = len(cal)
    spy_i = names.index("SPY")
    O, C = M["o"], M["c"]
    spy_o, spy_c = O[spy_i].copy(), C[spy_i].copy()
    stocks = [i for i in range(len(names)) if i != spy_i]
    week = week_info(cal, holidays)
    elig = np.zeros(C.shape, bool)                  # stock-days that count, for signals and for the ordinary day alike
    hits = {code: [] for code in SETUPS}            # (stock row, day)
    size = {}
    for i in stocks:
        o, h, l, c, v = (M[k][i] for k in "ohlcv")
        idx = clean_stock(o, h, l, c, v)
        gone = np.ones(D, bool)
        gone[idx] = False
        O[i, gone] = np.nan
        C[i, gone] = np.nan
        if not len(idx):
            continue
        o, h, l, c, v = (x[idx].astype(np.float64) for x in (o, h, l, c, v))
        h = np.where(h > 0, h, np.maximum(o, c))
        l = np.where(l > 0, l, np.minimum(o, c))
        usable = (c >= MIN_PRICE) & (idx >= start)
        elig[i, idx[usable]] = True
        sig = signals(idx, o, h, l, c, v, week)
        for code, flag in sig.items():
            hits[code] += [(i, k) for k in pause(idx[flag & usable].tolist())]
        t = names[i]
        sh = (shares or {}).get(t)
        size[i] = (1, sh * c[-1]) if sh else (0, float(np.mean(c[-50:] * v[-50:])))    # company value if known, else money traded
    del M["h"], M["l"], M["v"]
    hits = {code: (np.array([a for a, _ in x], np.int32), np.array([b for _, b in x], np.int32)) for code, x in hits.items()}

    def forward(j):
        """Change from the next day's open to the close j days after the signal day, for every stock and day."""
        R, spy = np.full(C.shape, np.nan, np.float32), np.full(D, np.nan, np.float32)
        if j < D:
            R[:, :D - j] = C[:, j:] / O[:, 1:D - j + 1] - 1
            spy[:D - j] = spy_c[j:] / spy_o[1:D - j + 1] - 1
        return R, spy

    out = {code: {"h": {}, "path": []} for code in SETUPS}
    ordinary = {"h": {}, "path": []}
    stock = {i: {"o": {}, "s": {}} for i in stocks if elig[i].any()}
    kept = {}                                       # changes of each case at 1, 5, 20, 60 days, for the lists
    dates = [(dt.date(1970, 1, 1) + dt.timedelta(int(x))).isoformat() for x in cal]
    years = np.array([int(d[:4]) for d in dates])
    yearly = {}
    for j in range(1, max(HORIZONS) + 1):
        R, spy = forward(j)
        have = elig & np.isfinite(R) & np.isfinite(spy)
        base = R[have]
        ordinary["path"].append([pc(x) for x in np.percentile(base, [25, 50, 75])] if len(base) else None)
        if j in HORIZONS:
            count = have.sum(0)
            with np.errstate(invalid="ignore", divide="ignore"):
                day_avg = np.where(have, R, 0).sum(0, dtype=np.float64) / count
                day_up = (have & (R > 0)).sum(0) / count
            day_avg[count < min_day] = np.nan
            day_up[count < min_day] = np.nan
            ordinary["h"][str(j)] = describe(base, np.nonzero(have)[1], spy)
            if j in (5, 20):
                for y in np.unique(years):
                    m = have[:, years == y]
                    x = R[:, years == y][m]
                    yearly[(int(y), j)] = pc(np.mean(x > 0)) if len(x) else None
            for i in stock:
                x = R[i][have[i]]
                stock[i]["o"][str(j)] = [int(len(x)), int((x > 0).sum())]
        for code, (si, k) in hits.items():
            r = R[si, k]
            ok = np.isfinite(r) & np.isfinite(spy[k])
            r, days, rows = r[ok], k[ok], si[ok]
            out[code]["path"].append([pc(x) for x in np.percentile(r, [25, 50, 75])] if len(r) else None)
            if j not in HORIZONS:
                continue
            kept[(code, j)] = R[si, k].copy()
            st = describe(r, days, spy)
            if len(r):
                same = day_up[days]
                st["same"] = pc(np.mean(same[np.isfinite(same)])) if np.isfinite(same).any() else None
                st.update(judge(r, days, day_avg, j))
            else:
                st["v"] = "few"
            out[code]["h"][str(j)] = st
        del R, have, base

    last_close = np.full(len(names), np.nan)
    for i in stocks:
        x = C[i][np.isfinite(C[i])]
        if len(x):
            last_close[i] = x[-1]

    def since(i, k):
        return None if k >= D - 1 else pc(last_close[i] / O[i, k + 1] - 1)

    for code, (si, k) in hits.items():
        y = years[k] if len(k) else np.array([], int)
        out[code]["years"] = []
        for yr in np.unique(years[start:]) if D > start else []:
            m = y == yr
            line = [int(yr), int(m.sum())]
            for j in (5, 20):
                x = kept[(code, j)][m]
                x = x[np.isfinite(x)]
                line += [int(len(x)), pc(np.mean(x > 0)) if len(x) else None, yearly.get((int(yr), j))]
            out[code]["years"].append(line)
        order = sorted(range(len(k)), key=lambda n: (-k[n], -size[si[n]][0], -size[si[n]][1]))
        out[code]["new"] = [[names[si[n]], dates[k[n]], pc(kept[(code, 5)][n]), pc(kept[(code, 20)][n]), since(si[n], k[n])] for n in order[:40]]
        now = [n for n in order if k[n] == D - 1]
        out[code]["nowN"] = len(now)
        mine = {}
        for n in range(len(k)):
            mine.setdefault(int(si[n]), []).append(n)
        out[code]["now"] = []
        for n in now[:40]:
            x = kept[(code, 5)][mine[int(si[n])]]
            x = x[np.isfinite(x)]
            out[code]["now"].append([names[si[n]], int(len(x)), int((x > 0).sum())])
        for i, ns in mine.items():
            rec = {"n": len(ns), "h": {}}
            for j in HORIZONS:
                x = kept[(code, j)][ns]
                x = x[np.isfinite(x)]
                rec["h"][str(j)] = [int(len(x)), int((x > 0).sum()), pc(np.median(x)) if len(x) else None]
            if len(ns) <= 10:
                rec["c"] = [[dates[k[n]], pc(kept[(code, 5)][n]), pc(kept[(code, 20)][n]), since(i, k[n])] for n in ns[::-1]]
            stock[i]["s"][code] = rec

    return {"ver": VERSION, "day": dates[-1], "from": dates[min(start, D - 1)], "stocks": len(stock), "ord": ordinary, "s": out,
            # one small text per stock: the page only opens the one it needs, and the rest costs little memory
            "st": {names[i]: json.dumps(v, separators=(",", ":"), allow_nan=False) for i, v in stock.items()}}


def peak_mb():
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmHWM"):
                return round(int(line.split()[1]) / 1024)
    except OSError:
        pass
    return None


def remember(path, day, names):
    """Which stocks were in the list each night, kept as what came and went, so later numbers can count the ones that drop out too."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        d = {"from": day, "names": sorted(names), "days": {}}
    have, new = set(d["names"]), set(names)
    if have != new and day > d["from"]:
        d["days"][day] = [sorted(new - have), sorted(have - new)]
        d["names"] = sorted(new)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def build(job):
    """One whole run: read the store, work out every number, write the file in one piece. Only one run at a time."""
    out = pathlib.Path(job["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    lock = open(out.with_suffix(".lock"), "a")
    try:
        import fcntl
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"busy": True}
    except ImportError:
        pass
    t0 = time.time()
    names, cal, M = load(job["db"], job.get("skip", ()))
    data = compute(names, cal, M, job.get("shares"), job.get("holidays", ()))
    remember(out.with_name("setups_names.json"), data["day"], data["st"])
    data.update(stamp=job.get("stamp", ""), built=dt.datetime.now().isoformat(timespec="seconds"))
    tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    os.replace(tmp, out)
    return {"stocks": data["stocks"], "days": len(cal), "seconds": round(time.time() - t0, 1), "peak_mb": peak_mb(), "kb": out.stat().st_size // 1024}


# ------------------------------------------------------------------ in the site
_RUN = {"busy": False, "tried": 0.0, "checked": 0.0}
_FILE = {"key": None, "data": None}


def path():
    return F.DATA / "setups.json"


def stamp():
    """When the price store was last updated, or ''."""
    if not F.STORE_DB.exists():
        return ""
    try:
        c = sqlite3.connect(F.STORE_DB, timeout=5)
        try:
            return (c.execute("SELECT v FROM meta WHERE k='last_run'").fetchone() or [""])[0]
        finally:
            c.close()
    except Exception:
        return ""


def data():
    """The night's numbers, read again only when the file changed."""
    try:
        s = path().stat()
    except OSError:
        return None
    key = (str(path()), s.st_mtime_ns, s.st_size)
    if _FILE["key"] != key:
        try:
            d = json.loads(path().read_text(encoding="utf-8"))
        except Exception:
            return None
        _FILE.update(key=key, data=d)
    return _FILE["data"] if _FILE["data"].get("ver") == VERSION else None


def running():
    if _RUN["busy"]:
        return True
    try:
        import fcntl
        with open(path().with_suffix(".lock"), "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except ImportError:
        return False
    except OSError:
        return True


def start(wait=False):
    """Work the numbers out in a process of its own; a thread waits for it."""
    if _RUN["busy"]:
        return False
    _RUN.update(busy=True, tried=time.time())
    values = {t: m["sh"] for t, m in F.heat_meta_read().items() if m.get("sh")}
    job = {"db": str(F.STORE_DB), "out": str(path()), "stamp": stamp(), "shares": values, "holidays": sorted(F.PAPER_HOLIDAYS),
           "skip": [x for v in F.MKT_GROUPS.values() for x in v] + list(F.WL_DEFAULT) + [e for e, _ in F.ROT_ETFS]}

    def go():
        try:
            r = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve()), "build"], input=json.dumps(job), capture_output=True, text=True, timeout=1200)
            if r.returncode:
                F.loop_log("setups", RuntimeError((r.stderr or "failed")[-600:]))
            else:
                print("setups:", r.stdout.strip(), flush=True)
        except Exception as e:
            F.loop_log("setups", e)
        finally:
            _RUN["busy"] = False
    th = threading.Thread(target=go, daemon=True)
    th.start()
    if wait:
        th.join()
    return True


def due():
    """The store has newer prices than the file and is not being written right now."""
    new = stamp()
    if not new or F._STORE["busy"]:
        return False
    d = data()
    return d is None or d.get("stamp") != new


def job():
    if _RUN["busy"] or time.time() - _RUN["checked"] < 300:
        return
    _RUN["checked"] = time.time()
    if time.time() - _RUN["tried"] > 2 * 3600 and due():   # after a failed run, not again for two hours
        start()


# ------------------------------------------------------------------ the page
def verdict(st, h):
    v = st.get("v")
    days = f"{h} day" + ("s" if h > 1 else "")
    if v == "same":
        return "About the same as any other day."
    if v == "better":
        return f"A bit better than an ordinary day: {st['diff']:+.1f} points after {days}."
    if v == "worse":
        return f"Worse than an ordinary day: {st['diff']:+.1f} points after {days}."
    return "Too few cases to say."


def setup(t="", a="", **kw):
    ar = F.args(a)
    owner = F.is_owner()
    note, set_a = "", None
    if ar[:1] == ["BUILD"]:
        if not owner:
            raise ValueError("Only the site owner can start this.")
        if not F.STORE_DB.exists():
            note = "There are no stored prices yet. The price store has to fill first."
        else:
            note = "Started. It takes a few minutes. Refresh to see the result." if start() else "It is already running."
        ar, set_a = [], ""
    d = data()
    st = d["st"] if d else {}
    code, stock = "GAPUP", (t or "").upper().strip()
    if ar:
        if ar[0] in SETUPS:
            code, stock = ar[0], ar[1] if len(ar) > 1 else stock
        elif len(ar) == 1 and (ar[0] in st or not d):
            stock = ar[0]
        else:
            note = f"There is no setup called {ar[0][:20]}. Showing the gap up instead."
            stock = ar[1] if len(ar) > 1 else stock
    if stock:
        stock = F.T(stock).replace(".", "-")
    g, name, after, rule = SETUPS[code]
    block = {"type": "x", "x": "setup", "code": code, "name": name, "after": after, "rule": rule, "note": note, "stock": stock, "owner": owner,
             "groups": [{"name": gn, "items": [[k, v[1]] for k, v in SETUPS.items() if v[0] == i]} for i, gn in enumerate(GROUPS)]}
    if not d:
        block.update(state="wait", running=running() if owner else False)
    else:
        s = d["s"][code]
        block.update(state="ok", day=d["day"], since=d["from"], stocks=d["stocks"], h={}, path=s["path"], opath=d["ord"]["path"],
                     years=s["years"], new=s["new"], now=s["now"], nowN=s["nowN"])
        for h in HORIZONS:
            x = s["h"][str(h)]
            block["h"][str(h)] = {"set": x, "ord": d["ord"]["h"][str(h)], "verdict": verdict(x, h)}
        if stock:
            raw = st.get(stock)
            if raw is None:
                block["one"] = None
            else:
                v = json.loads(raw)
                block["one"] = {"o": v["o"], **(v["s"].get(code) or {"n": 0, "h": {}, "c": []})}
    out = {"title": "What happened next", "sub": "", "blocks": [block],
           "source": "Source: the site's own store of daily prices (Yahoo Finance), updated after each trading day." +
                     (f" Last day counted: {dt.date.fromisoformat(d['day']).strftime('%B %-d, %Y') if os.name != 'nt' else d['day']}." if d else "")}
    if set_a is not None:
        out["set_a"] = set_a
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        print(json.dumps(build(json.load(sys.stdin))))
elif __name__ == "rt_setups":
    F.fn("setup", "What happened next: pick a setup and see how the following days went, across years of prices", "SETUP · SETUP GAPUP · SETUP GAPUP NVDA",
         ticker=False)(setup)
    F.FAST_OK.add("setup")
    F.JOBS[:] = [x for x in F.JOBS if x[0] != "setups"] + [("setups", job)]   # the reload button loads this file again
