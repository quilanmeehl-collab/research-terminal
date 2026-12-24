"""Trade journal: price bars around one trade, for its picture. Only the symbol and dates ever leave: nothing about the person."""
import datetime as dt, time
import rt_functions as F
import rt_journal_core as C

CONT = {"NQ": "NQ", "MNQ": "NQ", "ES": "ES", "MES": "ES", "YM": "YM", "MYM": "YM", "RTY": "RTY", "M2K": "RTY", "CL": "CL", "MCL": "CL", "QM": "CL",
        "GC": "GC", "MGC": "GC", "SI": "SI", "SIL": "SI", "HG": "HG", "NG": "NG", "ZB": "ZB", "ZN": "ZN", "ZF": "ZF", "ZT": "ZT",
        "6E": "6E", "M6E": "6E", "6B": "6B", "6J": "6J", "6A": "6A", "BTC": "BTC", "MBT": "BTC", "ETH": "ETH", "MET": "ETH"}
INDEX = {"SPX": "^GSPC", "SPXW": "^GSPC", "NDX": "^NDX", "NDXP": "^NDX", "RUT": "^RUT", "RUTW": "^RUT", "VIX": "^VIX", "VIXW": "^VIX", "XSP": "^XSP"}
STEPS = ["1m", "5m", "15m", "1h", "1d"]
SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}
# days fetched before the entry and after the exit, and how far back Yahoo goes
PAD = {"1m": (3, 1, 28), "5m": (4, 3, 58), "15m": (6, 4, 58), "1h": (12, 6, 700), "1d": (75, 35, 100000)}


def yahoo_symbol(t):
    if t["kind"] == "fut":
        return CONT[t["root"]] + "=F" if t["root"] in CONT else None
    if t["kind"] == "opt" and t["under"].startswith("/"):  # an option on a future
        return CONT[t["under"][1:]] + "=F" if t["under"][1:] in CONT else None
    s = (t["under"] if t["kind"] == "opt" else t["sym"]).replace(".", "-").replace(" ", "-")
    if t["kind"] == "opt":
        s = INDEX.get(s, s)
    return s if F.TICKER_RE.fullmatch(s) else None


def pick_step(t, now):
    if t["date_only"]:
        return "1d"
    age = (now - t["entry_ts"]) / 86400
    held = (t["exit_ts"] or now) - t["entry_ts"]
    step = "1m" if age <= 6 and held < 3600 else "5m" if age <= 58 else "1h" if age <= 700 else "1d"
    while step != "1d" and held / SECONDS[step] > 330:  # too long for one picture at this step
        step = STEPS[STEPS.index(step) + 1]
        if step == "15m" and age > 58:
            step = "1h"
    return step


def fetch(sym, step, start, end):
    def load():
        h = F.yft(sym).history(interval=step, start=start, end=end)
        if h is None or len(h) == 0:
            return []
        out = []
        for i, o, hi, lo, c in zip(h.index, h["Open"], h["High"], h["Low"], h["Close"]):
            if any(x != x for x in (o, hi, lo, c)):
                continue
            when = int(dt.datetime(i.year, i.month, i.day, tzinfo=dt.timezone.utc).timestamp()) if step == "1d" else int(i.timestamp())
            out.append([when, round(float(o), 6), round(float(hi), 6), round(float(lo), 6), round(float(c), 6)])
        return out[-8000:]
    fresh = end >= dt.date.today().isoformat()
    return F.cached(("journalbars", sym, step, start, end), 120 if fresh else 86400, load)


def reach(t, rows, step):
    """About how many dollars the price went against this trade, and for it, while all of it was on. Only bars that lie wholly inside that
    time count, so a quick trade says nothing rather than something wrong."""
    opened = max(x[5] for x in t["fills"] if x[1] == t["dir"])
    closed = min((x[5] for x in t["fills"] if x[1] != t["dir"]), default=time.time())
    if step == "1d":
        a, b = (int(dt.datetime.combine(C.ny(x).date(), dt.time(), dt.timezone.utc).timestamp()) for x in (opened, closed))
        inside = [r for r in rows if a < r[0] < b]
    else:
        inside = [r for r in rows if r[0] >= opened and r[0] + SECONDS[step] <= closed]
    if len(inside) < 3:
        return {}
    ends = [t["entry"]] + ([t["exit"]] if t["exit"] is not None else [])
    low, high, size = min(ends + [r[3] for r in inside]), max(ends + [r[2] for r in inside]), t["mult"] * t["qty"]
    worst, best = (t["entry"] - low, high - t["entry"]) if t["dir"] > 0 else (high - t["entry"], t["entry"] - low)
    return {"down": round(worst * size), "up": round(best * size)}


def bars(t):
    sym = yahoo_symbol(t)
    empty = {"step": None, "bars": [], "sym": sym, "note": "There are no free price bars for this symbol."}
    if not sym:
        return empty
    now = time.time()
    step = pick_step(t, now)
    before, after, back = PAD[step]
    first = C.ny(t["entry_ts"]).date()
    last = C.ny(t["exit_ts"] if t["exit_ts"] else now).date()
    today = C.ny(now).date()
    start = max(first - dt.timedelta(days=before), today - dt.timedelta(days=back))
    end = min(last + dt.timedelta(days=after), today + dt.timedelta(days=1))
    if start >= end:
        return {**empty, "step": step, "note": "Price bars do not reach back that far."}
    try:
        rows = fetch(sym, step, start.isoformat(), end.isoformat())
    except Exception:
        return {**empty, "step": step, "note": "Price bars could not be loaded just now."}
    if not rows:
        return {**empty, "step": step, "note": "No price bars were found for those days."}
    if step == "1d":
        a, b = (int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) for d in (first, last))
    else:
        a, b = t["entry_ts"] - SECONDS[step] + 1, t["exit_ts"] or now
    i = next((k for k, r in enumerate(rows) if r[0] >= a), len(rows))
    j = next((k for k, r in enumerate(rows) if r[0] > b), len(rows))
    shown = rows[max(0, i - 40):j + 20][:400]
    note = ""
    if t["kind"] == "opt":
        note = "The stock's price, not the option's"
    else:
        during = rows[i:max(j, i + 1)]
        if during:
            lo, hi = min(r[3] for r in during), max(r[2] for r in during)
            if not lo - abs(lo) * 0.005 <= t["entry"] <= hi + abs(hi) * 0.005:
                note = "Prices of another contract month" if t["kind"] == "fut" else "Your price is outside the prices of those days. Check the price and date."
    far = reach(t, rows, step) if not note and not t.get("legs") else {}
    return {"step": step, "bars": shown, "sym": sym, "note": note, **far}
