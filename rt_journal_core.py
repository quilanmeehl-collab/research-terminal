"""Trade journal: storage, fills into trades, the person's rules and the numbers."""
import contextlib, datetime as dt, json, math, sqlite3, threading, time, pathlib
from zoneinfo import ZoneInfo
import rt_functions as F
import rt_journal_read as R

NY = ZoneInfo("America/New_York")
MAX_FILLS, MAX_ACCOUNTS, MAX_NOTE, MIN_GROUP = 20_000, 20, 1000, 20
EPS = 1e-7
SETUPS = ["Breakout", "Pullback", "Reversal", "Trend", "Range"]
MISTAKES = ["Moved the stop", "Too big", "Chased", "No plan", "Cut the winner early", "Let the loser run", "Revenge trade", "No stop"]
GRADES = ["A+", "A", "B", "C"]
FEELINGS = ["Calm", "Confident", "Unsure", "Nervous", "FOMO", "Frustrated", "Bored", "Tired"]
PLANS = {"plan": "The plan", "call": "My discretion", "impulse": "Impulse"}  # how the trade was decided
MAX_STORY = 4000  # letters in "why" and in "what I learned"
MAX_FILE = 40 * 1024 * 1024
STORY = ("plan", "feel", "why", "note", "target", "down", "up", "link")  # what a person writes about a trade, next to setup, grade, mistakes, stop and risk
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
TODS = ["First 30 min", "Morning", "Midday", "Afternoon", "Last hour", "Evening", "Overnight", "Time unknown"]
DTES = ["Same day", "1 to 7 days", "8 to 30 days", "Over 30 days"]
CPS = ["Calls bought", "Puts bought", "Calls written", "Puts written", "Spreads"]
ENDS = ["Sold", "Bought back", "Expired worthless", "Assigned or exercised"]
# files where one row is a whole trade, or typed by hand: their closing half is never "a sale with no purchase"
PAIRED = {"manual", "mapped_trades", "paper", "tradovate_perf", "ninja_trades", "topstep_trades", "mt4", "mt5_positions"}
HELD = ["Under 1 min", "1 to 5 min", "5 to 15 min", "15 to 60 min", "1 to 4 hours", "Over 4 hours", "Held overnight", "Time unknown"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, tz TEXT, fees TEXT, paper INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS imports(id INTEGER PRIMARY KEY AUTOINCREMENT, account INTEGER, ts REAL, format TEXT, name TEXT, added INTEGER, repeats INTEGER, skipped INTEGER, undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS fills(id INTEGER PRIMARY KEY AUTOINCREMENT, account INTEGER, import INTEGER, fp TEXT, bid TEXT, ts REAL, wall TEXT, zone TEXT, date_only INTEGER,
  sym TEXT, root TEXT, kind TEXT, label TEXT, expiry TEXT, mult REAL, side INTEGER, qty REAL, price REAL, fee REAL, oc TEXT, grp TEXT DEFAULT '', fmt TEXT, added REAL, how TEXT);
CREATE INDEX IF NOT EXISTS fills_acc ON fills(account, sym);
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, account INTEGER, data TEXT);
CREATE INDEX IF NOT EXISTS trades_acc ON trades(account);
CREATE TABLE IF NOT EXISTS tags(key TEXT PRIMARY KEY, account INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, params TEXT, start REAL, stop REAL);
CREATE TABLE IF NOT EXISTS notes(day TEXT PRIMARY KEY, text TEXT);
"""


def path():
    return F.udir() / "journal.db"


def _open(target):
    con = sqlite3.connect(target, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=15000")
    return con


def _setup(con):
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO kv VALUES('schema','1')")


@contextlib.contextmanager
def reading():
    """A look. Someone who never saved anything gets an empty journal in memory, not a file."""
    p = path()
    if p.exists():
        con = _open(p)
    else:
        con = _open(":memory:")
        _setup(con)
    try:
        yield con
    finally:
        con.close()


@contextlib.contextmanager
def writing():
    with F.ulock("journal"):
        con = _open(path())
        try:
            _setup(con)
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
        finally:
            con.close()


def kv(con, key, default=None):
    r = con.execute("SELECT v FROM kv WHERE key=?", (key,)).fetchone()
    return default if r is None else json.loads(r["v"])


def kv_set(con, key, v):
    con.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (key, json.dumps(v)))


# ------------------------------------------------------------------ fills into trades
def stamp(wall, zone, tz, date_only):
    n = dt.datetime.fromisoformat(wall)
    if date_only:  # noon in New York, so the date never slides to the day before
        return n.replace(hour=12, tzinfo=NY).timestamp()
    if zone and zone.lstrip("-").isdigit():
        zone = int(zone)
    return R.epoch(n, zone or None, tz)


def _closing(f):
    return f["oc"] == "C" or not f["side"] or (f["oc"] is None and f["side"] < 0)


def day_order(fills):
    """With dates only the file cannot say what came first inside a day, so: what closes a position carried in from before,
    then everything that opens, then everything else that closes. Same-day round trips come out as one trade with the exact total."""
    out, pos, i = [], 0.0, 0
    while i < len(fills):
        j = i + 1
        if fills[i]["date_only"]:
            while j < len(fills) and fills[j]["date_only"] and fills[j]["wall"][:10] == fills[i]["wall"][:10]:
                j += 1
        day = fills[i:j]
        if j - i > 1:
            first, late, carried = [], [], abs(pos)
            for f in day:
                if _closing(f) and carried > EPS and (not f["side"] or f["side"] * pos < 0):
                    first.append(f)
                    carried -= f["qty"]
                else:
                    late.append(f)
            day = first + sorted(late, key=_closing)
        for f in day:
            side, q = f["side"] or (-1 if pos > 0 else 1 if pos < 0 else 0), f["qty"]
            if _closing(f) and f["fmt"] not in PAIRED:
                q = min(q, abs(pos)) if side * pos < 0 else 0
            pos = round(pos + side * q, 8)
        out += day
        i = j
    return out


def build(fills, fees, points, splits=(), unmatched=None):
    """Flat to flat, one account and symbol at a time. fills are dicts already in time order.
    A closing row with nothing to close (the file starts after the purchase) is put aside in `unmatched`, never made a trade."""
    trades, cur, pos = [], None, 0.0
    for f in day_order(fills):
        side, qty, price = f["side"], f["qty"], f["price"]
        for day, sym, ratio in splits:
            if f["sym"] == sym and f["wall"][:10] < day:
                qty, price = qty * ratio, price / ratio
        closing = not side or (f["oc"] == "C" and f["fmt"] not in PAIRED)
        if not side:  # expired or assigned without saying which way: closes whatever is open
            side = -1 if pos > 0 else 1
        fee, known = f["fee"], True
        if fee is None:
            rate = fees.get(f["root"], fees.get("*"))
            if f["how"]:  # expiring costs nothing
                fee = 0.0
            elif rate is None:
                fee, known = 0.0, False
            else:
                fee = rate * qty
        left = qty
        if closing:
            left = min(qty, abs(pos)) if side * pos < 0 else 0.0
            if qty - left > EPS and unmatched is not None:
                unmatched.append(f)
        while left > EPS:
            if abs(pos) < EPS:
                cur = {"id": f["id"], "account_id": f["account"], "sym": f["sym"], "symbol": f["label"], "root": f["root"], "kind": f["kind"], "expiry": f["expiry"],
                       "dir": side, "mult": points.get(f["root"]) if f["kind"] == "fut" and points.get(f["root"]) else f["mult"] or 1, "in_q": 0.0, "in_v": 0.0,
                       "out_q": 0.0, "out_v": 0.0, "max": 0.0, "fees": 0.0, "fees_known": True, "date_only": False, "entry_ts": f["ts"], "exit_ts": None,
                       "how": None, "fills": [], "added": f["added"]}
                trades.append(cur)
                pos = 0.0
            if side == cur["dir"]:
                part = left
                cur["in_q"] += part
                cur["in_v"] += part * price
            else:
                part = min(left, abs(pos))
                cur["out_q"] += part
                cur["out_v"] += part * price
                cur["how"] = f["how"] or cur["how"]
            pos += side * part
            left -= part
            cur["max"] = max(cur["max"], abs(pos))
            cur["fees"] += fee * part / qty
            cur["fees_known"] &= known
            cur["date_only"] |= bool(f["date_only"])
            cur["fills"].append([f["id"], side, round(part, 8), price, round(fee * part / qty, 6), f["ts"], f["date_only"], known])
            if abs(pos) < EPS:
                pos, cur["exit_ts"] = 0.0, f["ts"]
    for t in trades:
        entry = t["in_v"] / t["in_q"]
        out = t["out_v"] / t["out_q"] if t["out_q"] else None
        points_ = None if out is None else (out - entry) * t["dir"]
        gross = 0.0 if out is None else points_ * t["out_q"] * t["mult"]  # for an open trade: what has been taken off so far
        t.update(entry=entry, exit=out if t["exit_ts"] is not None else None, open=t["exit_ts"] is None, qty=round(t["max"], 8), points=points_,
                 gross=round(gross, 6), fees=round(t["fees"], 6), net=round(gross - t["fees"], 6), left=round(t["in_q"] - t["out_q"], 8),
                 side="long" if t["dir"] > 0 else "short")
        for k in ("in_q", "in_v", "out_q", "out_v", "max"):
            del t[k]
    return trades


def grouped(rows):
    """Fills of one account in time order, by contract."""
    rows.sort(key=lambda f: (f["ts"], f["id"]))
    groups = {}
    for f in rows:
        groups.setdefault((f["sym"], f["grp"]), []).append(f)
    return groups.values()


def rebuild(con, account):
    acc = con.execute("SELECT * FROM accounts WHERE id=?", (account,)).fetchone()
    con.execute("DELETE FROM trades WHERE account=?", (account,))
    if acc is None:
        return 0
    fees, points = json.loads(acc["fees"] or "{}"), kv(con, "point_values", {})
    splits = kv(con, "paper_splits", []) if acc["paper"] else []
    n, unmatched = 0, []
    for g in grouped([dict(r) for r in con.execute("SELECT * FROM fills WHERE account=?", (account,))]):
        for t in build(g, fees, points, splits, unmatched):
            con.execute("INSERT OR REPLACE INTO trades VALUES(?,?,?)", (t["id"], account, json.dumps(t, separators=(",", ":"))))
            n += 1
    counts = kv(con, "unmatched", {})
    counts[str(account)] = len(unmatched)
    kv_set(con, "unmatched", counts)
    return n


def rebuild_all(con):
    for r in con.execute("SELECT id FROM accounts").fetchall():
        rebuild(con, r["id"])


# ------------------------------------------------------------------ what the site fills in by itself
def ny(ts):
    return dt.datetime.fromtimestamp(ts, NY)


def trade_day(t, kind):
    """Futures after 6 pm New York belong to the next trading day, the way brokers and prop firms count."""
    d = t.date()
    if kind == "fut" and t.hour >= 18:
        d += dt.timedelta(days=1)
    if kind == "fut":
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
    return d


def time_of_day(t):
    m = t.hour * 60 + t.minute
    for lo, hi, name in ((570, 600, TODS[0]), (600, 690, TODS[1]), (690, 840, TODS[2]), (840, 900, TODS[3]), (900, 960, TODS[4]), (960, 1200, TODS[5])):
        if lo <= m < hi:
            return name
    return TODS[6]


def session(t):
    m = t.hour * 60 + t.minute
    return "Asia" if m >= 1080 or m < 180 else "London" if m < 570 else "New York"


def held_bucket(t):
    if t["day_in"] != t["day"]:
        return HELD[6]
    if t["date_only"] or t["held_min"] is None:
        return HELD[7]
    m = t["held_min"]
    return HELD[0] if m < 1 else HELD[1] if m < 5 else HELD[2] if m < 15 else HELD[3] if m < 60 else HELD[4] if m <= 240 else HELD[5]


def news_file():
    return pathlib.Path(F.DATA) / "journal_news.json"


def news_book():
    """What we know about big news days. Returns a function: day -> {known, events}."""
    try:
        fed = set(F.fomc_dates())
    except Exception:
        fed = set()
    fed_lo, fed_hi = (min(fed)[:4] + "-01-01", max(fed)) if fed else ("9", "0")
    short = {"CPI": "CPI", "PPI": "PPI", "Jobs": "Jobs report"}
    days = {}
    official = F.bls_official()
    for d, name, *_ in official:
        k = short.get(name.split()[0])
        if k:
            days.setdefault(d, set()).add(k)
    lo, hi = (official[0][0][:4] + "-01-01", official[-1][0][:4] + "-12-31") if official else ("9", "0")
    try:
        saved = json.loads(news_file().read_text(encoding="utf-8"))
    except Exception:
        saved = {"from": "9", "to": "0", "days": {}}
    for d, names in saved.get("days", {}).items():
        days.setdefault(d, set()).update(names)

    def look(day):
        ev = sorted(days.get(day, set())) + (["Fed decision"] if day in fed else [])
        bls_known = lo <= day <= hi or saved.get("from", "9") <= day <= saved.get("to", "0")
        return {"known": bool(bls_known and fed_lo <= day <= fed_hi), "events": ev}
    span = f"CPI, PPI and jobs report dates are known from {lo} to {hi}" + (f" and from {saved['from']} to {saved['to']}" if saved.get("days") else "") + \
        (f". Fed decision days are known from {fed_lo} to {fed_hi}." if fed else ". Fed decision days could not be loaded.") + " Other days show as unknown."
    look.note = span
    return look


# ------------------------------------------------------------------ rules
RULES = {
    "max_trades": ("Most trades in a day", "Counts per account. The trade after the limit is the broken one."),
    "max_loss": ("Most loss in a day", "Closed trades of that day, per account, after fees."),
    "stop_after_losses": ("Stop after losses in a row", "Any trade opened after that many losses in a row on the same day."),
    "max_size": ("Biggest size", "By symbol (NQ, MNQ, ...) or for all futures, stocks or options."),
    "hours": ("Only trade between two times", "New York time the trade was opened."),
    "cooloff": ("Wait after a loss", "No new trade within this many minutes of a losing one."),
    "news": ("Big news days", "CPI, PPI, jobs report or Fed decision days."),
    "setups": ("Only listed setups", "A trade with no setup yet is not checked."),
    "min_grade": ("Smallest grade allowed", "A trade with no grade yet is not checked."),
    "stop_required": ("Always a stop", "Broken when you mark the mistake No stop. A trade with no stop or risk written is not checked."),
    "max_risk": ("Most at risk on an option", "Premium paid for bought options. Written ones are checked when a stop or risk is written."),
    "min_dte": ("No options this close to expiry", "Days to expiry when the option trade was opened."),
}


def _money(x):
    return f"${abs(x):,.2f}".replace(".00", "")


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def kept_text(kind, p, t, day_before, worst_run, last):
    """What the facts were when a rule was kept. None = the rule had nothing to say about this trade."""
    if kind == "max_trades":
        return f"This was the {_ordinal(t['nth'])} of the day."
    if kind == "max_loss":
        return "The day was " + ("flat" if abs(day_before) < 0.005 else f"{'up' if day_before > 0 else 'down'} {_money(day_before)}") + " when this opened."
    if kind == "stop_after_losses":
        return f"Longest run of losses that day before this: {worst_run}."
    if kind == "max_size":
        group = {"fut": "futures", "opt": "options", "stk": "stocks"}[t["kind"]]
        return f"Size was {t['qty']:g} {t['root']}." if p["sizes"].get(t["root"], p["sizes"].get(group)) is not None else None
    if kind == "hours":
        return f"Opened at {_ampm(t['hm'])}."
    if kind == "cooloff":
        gap = None if last is None or last["net"] >= 0 else (t["entry_ts"] - last["exit_ts"]) / 60
        return "No loss just before." if gap is None or gap >= 1440 else f"Opened {gap:.0f} minutes after a loss."
    if kind == "news":
        return f"Size {t['qty']:g} on a news day ({', '.join(t['news']['events'])})." if t["news"]["events"] else "No big news that day."
    if kind == "setups":
        return f"Setup was {t['setup']}."
    if kind == "min_grade":
        return f"Grade was {t['grade']}."
    if kind == "stop_required":
        return "A stop or risk is written."
    if kind == "max_risk":
        return f"{_money(t['premium'] if t['premium'] is not None else t['risk_dollars'])} at risk."
    return None if t["dte"] is None else f"{t['dte']} days to expiry."


def _clock(hm):
    h, m = int(hm[:2]), hm[3:]
    return f"{h % 12 or 12}:{m}"


def _ampm(hm):
    return f"{_clock(hm)} {'am' if int(hm[:2]) < 12 else 'pm'}"


def rule_label(kind, p=None):
    """The rule as a sentence people would say."""
    if p is None:
        return {"max_trades": "A most number of trades a day", "max_loss": "A most loss in a day", "stop_after_losses": "Stop after some losses in a row",
                "max_size": "A biggest size", "hours": "Only trade between two times", "cooloff": "Wait after a loss", "news": "Care on big news days",
                "setups": "Only my listed setups", "min_grade": "A smallest grade", "stop_required": "Always have a stop",
                "max_risk": "A most at risk on one option", "min_dte": "No options close to expiry"}[kind]
    s = lambda n, w: f"{n:g} {w}{'' if n == 1 else 's'}"
    if kind == "max_trades":
        return f"At most {s(p['n'], 'trade')} a day"
    if kind == "max_loss":
        return f"Lose at most {_money(p['dollars'])} in a day"
    if kind == "stop_after_losses":
        return f"Stop after {p['n']} loss{'' if p['n'] == 1 else 'es'} in a row"
    if kind == "max_size":
        return "Size at most " + ", ".join(f"{v:g} {'in ' + k if k in ('futures', 'options', 'stocks') else k}" for k, v in p["sizes"].items())
    if kind == "hours":
        return f"Only trade between {_clock(p['from'])} and {_clock(p['to'])}"
    if kind == "cooloff":
        return f"Wait {s(p['minutes'], 'minute')} after a loss"
    if kind == "news":
        return "No trades on big news days" if p["mode"] == "none" else f"Size at most {p['max']:g} on big news days"
    if kind == "setups":
        return "Only these setups: " + ", ".join(p["list"])
    if kind == "min_grade":
        return f"Grade {p['grade']} or better"
    if kind == "stop_required":
        return "Always have a stop"
    if kind == "max_risk":
        return f"At most {_money(p['dollars'])} at risk on one option"
    return f"No options with under {s(p['days'], 'day')} to expiry"


def judge(trades, versions):
    """Give every trade its verdict from facts only. trades are decorated; versions are rows of the rules table."""
    by_kind = {}
    for v in versions:
        by_kind.setdefault(v["kind"], []).append(v)
    accounts = {}
    for t in trades:
        accounts.setdefault(t["account_id"], []).append(t)
    for mine in accounts.values():
        mine.sort(key=lambda t: (t["entry_ts"], t["id"]))
        closed = sorted((t for t in mine if not t["open"]), key=lambda t: (t["exit_ts"], t["id"]))
        day_total, day_run, after, i = {}, {}, {}, 0
        for c in closed:  # where each day stood after each closing
            total = day_total.get(c["day"], 0.0)
            after[c["id"]] = (total, total + c["net"])
            day_total[c["day"]] = total + c["net"]
        day_total, last = {}, None
        for t in mine:
            while i < len(closed) and closed[i]["exit_ts"] <= t["entry_ts"] and closed[i]["id"] != t["id"]:
                c = closed[i]
                day_total[c["day"]] = day_total.get(c["day"], 0.0) + c["net"]
                day_run[c["day"]] = day_run.get(c["day"], 0) + 1 if c["net"] < 0 else 0
                day_run[("worst", c["day"])] = max(day_run.get(("worst", c["day"]), 0), day_run[c["day"]])
                last = c
                i += 1
            d = t["day_in"]
            same = last if last is not None and last["day"] == d else None
            t["since_last_min"] = None if same is None or t["date_only"] or same["date_only"] else round((t["entry_ts"] - same["exit_ts"]) / 60, 1)
            t["last_lost"] = None if same is None or t["date_only"] else same["net"] < 0
            broke, unsure, on, seen = [], [], 0, []
            for kind in RULES:
                vs, v = by_kind.get(kind, ()), None
                for x in vs:
                    if x["start"] <= t["entry_ts"] and (x["stop"] is None or t["entry_ts"] < x["stop"]):
                        v = x
                if v is None:
                    continue
                if kind in ("max_risk", "min_dte") and t["kind"] != "opt":
                    continue
                on += 1
                p, say, skip, why = v["p"], None, None, None
                order_unknown = "the file has dates but no times" if t["date_only"] else None
                if kind == "max_trades":
                    if t["nth"] > p["n"]:
                        say = f"Trade {t['nth']} of the day, the limit was {p['n']}."
                elif kind == "max_loss":
                    before, a = day_total.get(d, 0.0), after.get(t["id"])
                    if order_unknown:
                        skip = order_unknown
                    elif before <= -p["dollars"]:
                        say = f"Opened with the day already down {_money(before)}, the limit was {_money(p['dollars'])}."
                    elif a and a[0] > -p["dollars"] - 1e-9 and a[1] < -p["dollars"] - 1e-9:
                        say = f"This trade took the day to {_money(a[1])} down, past the {_money(p['dollars'])} limit."
                elif kind == "stop_after_losses":
                    if order_unknown:
                        skip = order_unknown
                    elif day_run.get(("worst", d), 0) >= p["n"]:
                        say = f"Opened after {p['n']} losses in a row that day."
                elif kind == "max_size":
                    group = {"fut": "futures", "opt": "options", "stk": "stocks"}[t["kind"]]
                    cap = p["sizes"].get(t["root"], p["sizes"].get(group))
                    if cap is not None and t["qty"] > cap + EPS:
                        say = f"Size {t['qty']:g} {t['root']}, the limit was {cap:g}."
                elif kind == "hours":
                    hm, a, b = t["hm"], p["from"], p["to"]
                    if order_unknown:
                        skip = order_unknown
                    elif not (a <= hm <= b if a <= b else (hm >= a or hm <= b)):
                        say = f"Opened at {_ampm(hm)}, outside {_clock(a)} to {_clock(b)}."
                elif kind == "cooloff":
                    if order_unknown or (last is not None and last["date_only"] and last["day"] == d):
                        skip = order_unknown or "a trade before it has no time of day"
                    elif last is not None and last["net"] < 0 and not last["date_only"] and t["entry_ts"] - last["exit_ts"] < p["minutes"] * 60:
                        say = f"Opened {(t['entry_ts'] - last['exit_ts']) / 60:.1f} minutes after a loss, the wait was {p['minutes']:g}."
                elif kind == "news":
                    ev = t["news"]["events"]
                    if ev and p["mode"] == "none":
                        say = f"Traded on a news day ({', '.join(ev)})."
                    elif ev and t["qty"] > p["max"] + EPS:
                        say = f"Size {t['qty']:g} on a news day ({', '.join(ev)}), the limit was {p['max']:g}."
                    elif not ev and not t["news"]["known"]:
                        skip = "news dates for that day are not known"
                elif kind == "setups":
                    if not t["setup"]:
                        skip = "no setup chosen"
                    elif t["setup"] not in p["list"]:
                        say = f"Setup {t['setup']} is not on the list."
                elif kind == "min_grade":
                    if not t["grade"]:
                        skip = "no grade given"
                    elif GRADES.index(t["grade"]) > GRADES.index(p["grade"]):
                        say = f"Grade {t['grade']}, the smallest allowed was {p['grade']}."
                elif kind == "max_risk":
                    at_risk = t["premium"] if t["premium"] is not None else t["risk_dollars"]
                    if at_risk is None:
                        skip = "a written option needs a stop or risk on it"
                    elif at_risk > p["dollars"] + 0.005:
                        say = f"{_money(at_risk)} at risk, the limit was {_money(p['dollars'])}."
                elif kind == "min_dte":
                    if t["dte"] is not None and t["dte"] < p["days"]:
                        say = f"{t['dte']} days to expiry, the smallest allowed was {p['days']}."
                elif kind == "stop_required":
                    if "No stop" in t["mistakes"]:
                        say = "You marked this trade as having no stop."
                    elif t["stop"] is None and t["risk"] is None:
                        skip, why = "no stop", "No stop written down."
                why = why or (skip and f"Not checked: {skip}.")
                line = say or (why if skip else kept_text(kind, p, t, day_total.get(d, 0.0), day_run.get(("worst", d), 0), last))
                if line:
                    seen.append((kind, p, "broke" if say else "unchecked" if skip else "kept", line))
                if say:
                    broke.append({"rule": kind, "name": short_name(kind, p, [t]), "text": say, "explain": (t["explain"] or {}).get(kind, "")})
                elif skip:
                    unsure.append({"rule": kind, "text": why})
            t["broken"], t["unchecked"], t["_checks"] = broke, unsure, seen
            t["verdict"] = "broke" if broke else "unchecked" if unsure else "clean" if on else "none"


# ------------------------------------------------------------------ option legs opened together
def option_name(under, middle, exp, opened):
    d = dt.date.fromisoformat(exp)
    year = "" if exp[:4] == opened[:4] else f" {d.year}"
    return f"{under} {middle}, {d:%b} {d.day}{year}"


def ended(legs, direction):
    hows = [x["how"] for x in legs]
    if "asg" in hows:
        return ENDS[3]
    if all(h == "exp" or (x["exit"] is not None and x["exit"] < 1e-9) for h, x in zip(hows, legs)):
        return ENDS[2]
    return ENDS[0] if direction > 0 else ENDS[1]


def leg_parts(t):
    under, exp, strike, cp = t["sym"].split()
    return under, exp, float(strike), cp


def spread_name(legs, opened):
    p = [leg_parts(x) for x in legs]
    under, exps = p[0][0], sorted({x[1] for x in p})
    ks = sorted({x[2] for x in p})
    strikes = "/".join(f"{k:g}" for k in ks)
    cps, dirs, n = {x[3] for x in p}, {x["dir"] for x in legs}, len(legs)
    what = f"{n}-leg option trade"
    if n == 2 and len(cps) == 1:
        word = "call" if "C" in cps else "put"
        what = f"${strikes} {word} " + ("spread" if len(exps) == 1 else "calendar" if len(ks) == 1 else "diagonal")
    elif n == 2 and len(exps) == 1:
        what = f"${strikes} " + (("straddle" if len(ks) == 1 else "strangle") if len(dirs) == 1 else "call and put combo")
    elif n == 4 and len(exps) == 1 and len(cps) == 1 and len(ks) == 3 and sorted((x[2], leg["dir"]) for x, leg in zip(p, legs)) in (
            [(ks[0], w), (ks[1], -w), (ks[1], -w), (ks[2], w)] for w in (1, -1)):  # the middle one twice, the other way round
        what = f"${strikes} {'call' if 'C' in cps else 'put'} butterfly"
    elif n == 4 and len(exps) == 1:
        by = {(x[3], leg["dir"]): x[2] for x, leg in zip(p, legs)}
        if len(by) == 4:  # one bought and one written of each kind
            what = f"${'/'.join(f'{x[2]:g}' for x in sorted(p, key=lambda x: (x[2], x[3] == 'C')))} iron " + \
                ("butterfly" if by[("C", -1)] == by[("P", -1)] else "condor")
    return option_name(under, what, exps[0], opened)


def combine(legs):
    """One trade out of its legs: the money is the sum, it stays open until the last leg is gone."""
    legs = sorted(legs, key=lambda t: (leg_parts(t)[2], t["id"]))
    head = min(legs, key=lambda t: t["id"])
    opened = trade_day(ny(min(t["entry_ts"] for t in legs)), "opt").isoformat()
    qty = max(t["qty"] for t in legs)
    paid = sum(t["dir"] * t["entry"] * t["qty"] for t in legs) / qty
    way = 1 if paid >= 0 else -1
    open_ = any(t["open"] for t in legs)
    worth = None if open_ else sum(t["dir"] * t["exit"] * t["qty"] for t in legs) / qty
    under = leg_parts(head)[0]
    out = {"id": head["id"], "key": head["key"], "account_id": head["account_id"], "kind": "opt", "root": under, "mult": head["mult"], "qty": qty,
           "sym": " + ".join(sorted(f"{t['sym']} {t['dir']}" for t in legs)), "symbol": spread_name(legs, opened), "expiry": head["expiry"],
           "dir": way, "side": "long" if way > 0 else "short", "entry": abs(paid), "exit": None if open_ else worth * way,
           "points": None if open_ else (worth - paid), "open": open_, "entry_ts": min(t["entry_ts"] for t in legs),
           "exit_ts": None if open_ else max(t["exit_ts"] for t in legs), "date_only": any(t["date_only"] for t in legs),
           "fees_known": all(t["fees_known"] for t in legs), "added": min(t["added"] for t in legs), "how": None,
           "fills": sorted((x for t in legs for x in t["fills"]), key=lambda x: (x[5], x[0])), "legs": legs, "_tags": head["_tags"]}
    for k in ("gross", "fees", "net"):
        out[k] = round(sum(t[k] for t in legs), 6)
    return out


def join_legs(trades, split, joins, typed, nets=None):
    """Legs opened within 60 seconds (same day when there are no times), 2 to 4 of them, same size, at least one of the
    other side or the other kind. The person can split a group again or join legs by hand.
    typed: where fills that were written down by hand come from. Without a time two of those stay two trades: they were written down as two.
    nets: {number: name} of legs that were written down together as one spread with one price. They always are one trade."""
    opts = [t for t in trades if t["kind"] == "opt"]
    if len(opts) < 2:
        return trades
    used, groups = set(), []
    by_key = {t["key"]: t for t in opts if t["key"]}
    for keys in joins:
        g = [by_key[k] for k in keys if k in by_key and by_key[k]["id"] not in used]
        if len(g) > 1:
            groups.append(g)
            used.update(t["id"] for t in g)
    once = {}
    for t in opts:
        if nets and t["id"] in nets and t["id"] not in used:
            once.setdefault(nets[t["id"]], []).append(t)
    for g in once.values():
        if len(g) > 1:
            groups.append(g)
            used.update(t["id"] for t in g)
    one = {id(g) for g in once.values()}
    split = set(split)
    near = {}
    for t in sorted(opts, key=lambda t: (t["entry_ts"], t["id"])):
        if t["id"] in used or t["key"] in split or (t["date_only"] and typed.get(t["id"]) == "manual"):
            continue
        k = (t["account_id"], t["sym"].split()[0], round(t["qty"], 6), t["date_only"], ny(t["entry_ts"]).date() if t["date_only"] else None)
        runs = near.setdefault(k, [])
        if runs and t["entry_ts"] - runs[-1][0]["entry_ts"] <= (86400 if t["date_only"] else 60):
            runs[-1].append(t)
        else:
            runs.append([t])
    for runs in near.values():
        for g in runs:
            if 2 <= len(g) <= 4 and (len({t["dir"] for t in g}) > 1 or len({t["sym"].split()[3] for t in g}) > 1):
                groups.append(g)
                used.update(t["id"] for t in g)
    if not groups:
        return trades
    return [t for t in trades if t["id"] not in used] + [dict(combine(g), one_price=id(g) in one) for g in groups]


# ------------------------------------------------------------------ everything about every trade
_HELD = threading.local()  # the trades this request has loaded


def let_go():
    """A trade knows its copies on other accounts and they know it: a circle that Python only cleans up much later. With thousands of
    trades that adds up quickly, so every request takes its own apart when it is done."""
    for trades in getattr(_HELD, "lists", None) or []:
        for t in trades:
            for x in t.get("legs") or []:
                x.clear()
            t.clear()
    _HELD.lists = []


def load(con, news=None):
    """All trades of this person with tags, the automatic facts and verdicts, oldest first."""
    news = news or news_book()
    accounts = {r["id"]: r["name"] for r in con.execute("SELECT id,name FROM accounts")}
    tags = {r["key"]: json.loads(r["data"]) for r in con.execute("SELECT key,data FROM tags")}
    fps = {r["id"]: f"{r['account']}:{r['fp']}" for r in con.execute("SELECT id,account,fp FROM fills")} if tags else {}
    typed, nets = {}, {}
    for r in con.execute("SELECT id,fmt,grp FROM fills WHERE fmt IN ('manual','mapped_trades')"):
        typed[r["id"]] = r["fmt"]
        if (r["grp"] or "").startswith("net-"):
            nets[r["id"]] = r["grp"].split("-")[1]
    trades = [json.loads(r["data"]) for r in con.execute("SELECT data FROM trades")]
    openers = {t["id"] for t in trades}
    today = ny(time.time()).date().isoformat()
    for t in trades:
        g = tags.get(fps.get(t["id"]))
        if g is None and tags:  # an earlier fill came in later: the words stay with the fills they were put on
            g = next((tags[fps[x[0]]] for x in t["fills"] if x[0] not in openers and fps.get(x[0]) in tags), None)
        t["_tags"] = g
        t["key"] = fps.get(t["id"])
    trades = join_legs(trades, kv(con, "leg_split", []), kv(con, "leg_joins", []), typed, nets)
    for t in trades:
        g = t.pop("_tags", None) or next((x["_tags"] for x in t.get("legs") or [] if x.get("_tags")), None) or {}
        t["setup"], t["grade"], t["mistakes"] = g.get("setup"), g.get("grade"), g.get("mistakes") or []
        t["stop"], t["risk"], t["note"], t["explain"] = g.get("stop"), g.get("risk"), g.get("note", ""), g.get("explain")
        t["changed_later"] = g.get("late") or []
        t["plan"], t["feel"], t["why"], t["link"] = g.get("plan"), g.get("feel") or [], g.get("why") or "", g.get("link")
        t["target"], t["down"], t["up"] = g.get("target"), g.get("down"), g.get("up")
        kinds = {typed.get(x[0]) for x in t["fills"]}
        t["manual"] = kinds == {"manual"}
        t["account"] = accounts.get(t["account_id"], "?")
        a = ny(t["entry_ts"])
        b = ny(t["exit_ts"]) if t["exit_ts"] is not None else None
        t["day_in"] = trade_day(a, t["kind"]).isoformat()
        t["day"] = trade_day(b, t["kind"]).isoformat() if b else t["day_in"]
        dated = not t["date_only"]
        t["entry_time"] = a.strftime("%Y-%m-%d %H:%M") if dated else a.strftime("%Y-%m-%d")
        t["exit_time"] = (b.strftime("%Y-%m-%d %H:%M") if dated else b.strftime("%Y-%m-%d")) if b else None
        t["weekday"] = WEEKDAYS[dt.date.fromisoformat(t["day_in"]).weekday()]
        t["hm"] = a.strftime("%H:%M") if dated else None
        t["time_of_day"] = time_of_day(a) if dated else TODS[7]
        t["session"] = session(a) if dated and t["kind"] == "fut" else None
        t["held_min"] = round((t["exit_ts"] - t["entry_ts"]) / 60, 1) if b and dated else None
        if t["held_min"] == 0 and None not in kinds:  # written down with one time only: how long it lasted is not known
            t["held_min"] = None
        t["news"] = news(t["day_in"])
        t["expired_open"] = bool(t["open"] and t["kind"] == "opt" and t["expiry"] and t["expiry"] < today)
        t["under"] = t["exp"] = t["strike"] = t["cp"] = t["dte"] = t["premium"] = t["ended"] = None
        if t["kind"] == "opt":
            legs = t.get("legs") or [t]
            parts = [x["sym"].split() for x in legs]
            t["under"], t["exp"] = parts[0][0], min(p[1] for p in parts)
            t["expiry"] = t["exp"]
            t["dte"] = max(0, (dt.date.fromisoformat(t["exp"]) - dt.date.fromisoformat(t["day_in"])).days)
            if not t.get("legs"):
                t["strike"], t["cp"] = float(parts[0][2]), "call" if parts[0][3] == "C" else "put"
                t["symbol"] = option_name(t["under"], f"${parts[0][2]} {t['cp']}", t["exp"], t["day_in"])
            paid = sum(x["dir"] * x["entry"] * x["mult"] * x["qty"] for x in legs)
            t["premium"] = round(paid, 2) if paid > 0 else None
            if not t["open"]:
                t["ended"] = ended(legs, t["dir"])
        risk = t["risk"]
        if risk is None and t["stop"] is not None and (not t.get("legs") or t.get("one_price")):
            gap = (t["entry"] - t["stop"]) * t["dir"]
            risk = gap * t["mult"] * t["qty"] if gap > 0 else None  # a stop moved past the entry says nothing about the risk
        if risk is None:
            risk = t["premium"]  # a bought option can lose what was paid for it
        t["risk_dollars"] = None if risk is None else round(risk, 2)
        t["r"] = round(t["net"] / risk, 2) if risk and not t["open"] else None
    trades.sort(key=lambda t: (t["entry_ts"], t["id"]))
    count = {}
    for t in trades:
        k = (t["account_id"], t["day_in"])
        count[k] = t["nth"] = count.get(k, 0) + 1
    judge(trades, [dict(r, p=json.loads(r["params"])) for r in con.execute("SELECT * FROM rules ORDER BY id")])
    link(trades, kv(con, "link_copies", True))
    _HELD.lists = (getattr(_HELD, "lists", None) or []) + [trades]
    return trades


def link(trades, on=True):
    """The same symbol and side opened within 60 seconds on different accounts is one decision."""
    heads = {}
    for t in trades:
        k = (t["sym"], t["dir"])
        group = None
        if on and not t["date_only"]:
            for g in reversed(heads.get(k, [])[-6:]):
                if t["entry_ts"] - g[0]["entry_ts"] <= 60 and all(x["account_id"] != t["account_id"] for x in g):
                    group = g
                    break
        if group is None:
            group = []
            heads.setdefault(k, []).append(group)
        group.append(t)
        t["_g"] = group


def leg_label(x):
    under, exp, strike, cp = leg_parts(x)
    return option_name(under, f"${strike:g} {'call' if cp == 'C' else 'put'}", exp, ny(x["entry_ts"]).date().isoformat())


def dte_bucket(d):
    return DTES[0] if d <= 0 else DTES[1] if d <= 7 else DTES[2] if d <= 30 else DTES[3]


def cp_bucket(t):
    if t.get("legs"):
        return CPS[4]
    return CPS[(0 if t["cp"] == "call" else 1) + (0 if t["dir"] > 0 else 2)]


def shown(t, brief=False):
    """A trade as the page gets it. brief: for lists, where the first words of what was written are enough."""
    out = {k: t[k] for k in ("id", "account_id", "account", "symbol", "root", "kind", "mult", "side", "qty", "entry", "exit", "entry_time", "exit_time", "day", "open",
                             "gross", "fees", "net", "points", "held_min", "fees_known", "date_only", "expired_open", "weekday", "time_of_day", "session",
                             "news", "nth", "since_last_min", "last_lost", "r", "risk_dollars", "setup", "grade", "mistakes", "stop", "risk", "note",
                             "changed_later", "verdict", "broken", "unchecked", "under", "exp", "strike", "cp", "dte", "ended", "manual") + STORY}
    if brief:
        out["why"], out["note"] = out["why"][:200], out["note"][:200]
    for k in ("gross", "fees", "net"):
        out[k] = round(out[k], 2)
    for k in ("entry", "exit", "points"):
        out[k] = None if out[k] is None else round(out[k], 7)
    out["fills_n"] = len(t["fills"])
    out["one_price"] = bool(t.get("one_price"))  # a spread written down with one price: its legs have no price of their own
    out["legs"] = None
    if t.get("legs"):
        out["legs"] = [{"id": x["id"], "symbol": leg_label(x), "side": x["side"], "qty": x["qty"], "strike": leg_parts(x)[2],
                        "cp": "call" if leg_parts(x)[3] == "C" else "put", "exp": leg_parts(x)[1], "entry": round(x["entry"], 7),
                        "exit": None if x["exit"] is None else round(x["exit"], 7), "open": x["open"], "net": round(x["net"], 2),
                        "ended": None if x["open"] else ended([x], x["dir"])} for x in t["legs"]]
    out["copies"] = [x["id"] for x in t["_g"] if x is not t]
    out["all_net"] = round(sum(x["net"] for x in t["_g"]), 2)
    out["n_accounts"] = len(t["_g"])
    return out


def keep(trades, f):
    """The filters shared by every list and number."""
    acc = {int(x) for x in f.get("accounts") or [] if str(x).isdigit()}
    sym = str(f.get("symbol") or "").upper()
    lo, hi = str(f.get("from") or ""), str(f.get("to") or "")
    out = []
    for t in trades:
        if acc and t["account_id"] not in acc:
            continue
        if (lo and t["day"] < lo) or (hi and t["day"] > hi):
            continue
        if sym and sym not in (t["root"], t["sym"].upper(), t["symbol"].upper()):
            continue
        if f.get("kind") and t["kind"] != f["kind"]:
            continue
        if f.get("dte") and (t["dte"] is None or dte_bucket(t["dte"]) != f["dte"]):
            continue
        if f.get("side") and t["side"] != f["side"]:
            continue
        if f.get("setup") is not None and (t["setup"] or "") != f["setup"]:
            continue
        if f.get("grade") and t["grade"] != f["grade"]:
            continue
        if f.get("clean") and t["verdict"] != f["clean"]:
            continue
        if f.get("news"):
            n = "yes" if t["news"]["events"] else "no" if t["news"]["known"] else "unknown"
            if n != f["news"]:
                continue
        if f.get("mistake") and f["mistake"] not in t["mistakes"]:
            continue
        if f.get("plan") and t["plan"] != f["plan"]:
            continue
        if f.get("feel") and f["feel"] not in t["feel"]:
            continue
        out.append(t)
    return out


# ------------------------------------------------------------------ numbers
def units(trades):
    """Closed trades as decisions: copies added up, counted once."""
    groups = {}
    for t in trades:
        if not t["open"]:
            groups.setdefault(id(t["_g"]), []).append(t)
    out = []
    for g in groups.values():
        first = g[0]
        risk = sum(t["risk_dollars"] for t in g if t["r"] is not None)
        u = {"net": sum(t["net"] for t in g), "gross": sum(t["gross"] for t in g), "fees": sum(t["fees"] for t in g), "exit_ts": max(t["exit_ts"] for t in g),
             "r": sum(t["net"] for t in g if t["r"] is not None) / risk if risk else None, "first": first, "members": g,
             "fees_unknown": sum(not t["fees_known"] for t in g), "day": max(t["day"] for t in g),
             "setup": next((t["setup"] for t in g if t["setup"]), None), "grade": next((t["grade"] for t in g if t["grade"]), None),
             "plan": next((t["plan"] for t in g if t["plan"]), None), "feel": sorted({m for t in g for m in t["feel"]}),
             "down": next((t["down"] for t in g if t["down"] is not None), None), "up": next((t["up"] for t in g if t["up"] is not None), None),
             "mistakes": sorted({m for t in g for m in t["mistakes"]}), "broke": {b["rule"] for t in g for b in t["broken"]},
             "verdict": next((v for v in ("broke", "unchecked", "clean", "none") if any(t["verdict"] == v for t in g)))}
        out.append(u)
    out.sort(key=lambda u: (u["exit_ts"], u["first"]["id"]))
    return out


def per_day(us):
    days = {}
    for u in us:
        for t in u["members"]:
            days[t["day"]] = days.get(t["day"], 0.0) + t["net"]
    return days


def summary(us):
    n = len(us)
    wins = [u["net"] for u in us if u["net"] > 0.005]
    losses = [u["net"] for u in us if u["net"] < -0.005]
    net = sum(u["net"] for u in us)
    peak = run = dd = 0.0
    ws = ls = w = l = 0
    for u in us:
        run += u["net"]
        peak = max(peak, run)
        dd = max(dd, peak - run)
        w = w + 1 if u["net"] > 0.005 else 0
        l = l + 1 if u["net"] < -0.005 else 0
        ws, ls = max(ws, w), max(ls, l)
    days = per_day(us)
    rs = [u["r"] for u in us if u["r"] is not None]
    r2 = lambda x: None if x is None else round(x, 2)
    pick = lambda fn: (lambda d: {"day": d, "net": r2(days[d])})(fn(days, key=days.get)) if days else None
    return {"trades": n, "net": r2(net), "gross": r2(sum(u["gross"] for u in us)), "fees": r2(sum(u["fees"] for u in us)), "wins": len(wins), "losses": len(losses),
            "win_rate": r2(100 * len(wins) / n) if n else None, "avg_win": r2(sum(wins) / len(wins)) if wins else None,
            "avg_loss": r2(sum(losses) / len(losses)) if losses else None, "profit_factor": r2(sum(wins) / -sum(losses)) if losses else None,
            "avg": r2(net / n) if n else None, "avg_r": r2(sum(rs) / len(rs)) if rs else None, "r_n": len(rs), "max_drawdown": r2(dd),
            "win_streak": ws, "loss_streak": ls, "best_day": pick(max), "worst_day": pick(min), "days": len(days),
            "fees_unknown": sum(u["fees_unknown"] for u in us), "too_few": n < MIN_GROUP,
            "clean_net": r2(sum(u["net"] for u in us if not u["broke"])), "broke_n": sum(bool(u["broke"]) for u in us),
            "broke_net": r2(sum(u["net"] for u in us if u["broke"])),
            "no_time": r2(sum(u["first"]["date_only"] for u in us) / n) if n else 0}


def _group(name, us):
    s = summary(us)
    return {"name": name, **{k: s[k] for k in ("trades", "net", "win_rate", "avg", "avg_r", "profit_factor", "too_few")}}


NOT_SAID = "Not written down"


def sat(us):
    """How far trades were down at their worst point before they ended, from what was written down."""
    at = lambda g: round(sum(g) / len(g), 2) if g else None
    won, lost = (sorted(u["down"] for u in us if u["down"] is not None and side(u["net"])) for side in (lambda n: n > 0.005, lambda n: n < -0.005))
    return {"won_n": len(won), "won": at(won), "lost_n": len(lost), "lost": at(lost), "nine": won[math.ceil(len(won) * 0.9) - 1] if len(won) >= MIN_GROUP else None}


def splits(us, trades):
    def by(key, order=None):
        g = {}
        for u in us:
            for k in key(u):
                g.setdefault(k, []).append(u)
        names = sorted(g, key=lambda k: order.index(k) if order and k in order else 99) if order else sorted(g, key=lambda k: -len(g[k]))
        return [_group(k, g[k]) for k in names]
    newsname = lambda t: "News day" if t["news"]["events"] else "No big news" if t["news"]["known"] else "Unknown"
    out = {
        "weekday": by(lambda u: [u["first"]["weekday"]], WEEKDAYS),
        "time_of_day": by(lambda u: [u["first"]["time_of_day"]], TODS),
        "setup": by(lambda u: [u["setup"] or "No setup"]),
        "grade": by(lambda u: [u["grade"] or "No grade"], GRADES + ["No grade"]),
        "symbol": by(lambda u: [u["first"]["root"]]),
        "side": by(lambda u: [u["first"]["side"]], ["long", "short"]),
        "held": by(lambda u: [held_bucket(u["first"])], HELD),
        "nth": by(lambda u: [str(u["first"]["nth"]) if u["first"]["nth"] < 5 else "5th or later"], ["1", "2", "3", "4", "5th or later"]),
        "news": by(lambda u: [newsname(u["first"])]),
        "after_loss": by(lambda u: ["Time unknown" if u["first"]["date_only"] else "After a loss" if u["first"]["last_lost"] else
                                    "After a win" if u["first"]["last_lost"] is False else "First of the day"]),
        "dte": by(lambda u: [dte_bucket(u["first"]["dte"])] if u["first"]["kind"] == "opt" else [], DTES),
        "cp": by(lambda u: [cp_bucket(u["first"])] if u["first"]["kind"] == "opt" else [], CPS),
        "ended": by(lambda u: [u["first"]["ended"]] if u["first"]["kind"] == "opt" else [], ENDS),
        "rules": by(lambda u: [{"clean": "Clean", "broke": "Broke a rule", "unchecked": "Not fully checked", "none": "No rules on"}[u["verdict"]]]),
        "broken_rule": by(lambda u: [RULES[r][0] for r in u["broke"]]),
        "mistake": by(lambda u: u["mistakes"] or ["No mistake marked"]),
        "feel": by(lambda u: u["feel"] or [NOT_SAID]),
        "plan": by(lambda u: [PLANS.get(u["plan"], NOT_SAID)], [*PLANS.values(), NOT_SAID]),
    }
    accounts = {}
    for t in trades:
        accounts.setdefault(t["account"], []).append(t)
    out["account"] = [_group(k, units_alone(v)) for k, v in accounts.items()]
    return out


def units_alone(trades):
    """One account on its own: every trade is one."""
    keep_ = [t["_g"] for t in trades]
    for t in trades:
        t["_g"] = [t]
    try:
        return units(trades)
    finally:
        for t, g in zip(trades, keep_):
            t["_g"] = g


TOD_WORDS = {"First 30 min": "in the first 30 minutes", "Morning": "in the late morning", "Midday": "around midday", "Afternoon": "in the afternoon",
             "Last hour": "in the last hour", "Evening": "in the evening", "Overnight": "opened overnight"}


def broke_words(rule, us):
    """What was done, said as the thing and not as the rule's title."""
    p = next((c[1] for u in us[-1:] for t in u["members"] for c in t["_checks"] if c[0] == rule and c[2] == "broke"), {})
    if rule == "max_trades":
        return f"Trades past your limit of {p['n']} a day"
    if rule == "hours":
        times = [t["hm"] for u in us for t in u["members"] if t["hm"]]
        if times and min(times) > p["to"]:
            return f"Trades after {_clock(p['to'])}"
        if times and max(times) < p["from"]:
            return f"Trades before {_clock(p['from'])}"
        return f"Trades outside {_clock(p['from'])} to {_clock(p['to'])}"
    if rule == "stop_after_losses":
        return f"Trades taken after {p['n']} losses in a row"
    if rule == "max_risk":
        return f"Options with more than {_money(p['dollars'])} at risk"
    return {"max_loss": "Trades past your loss limit for the day", "max_size": "Trades bigger than your size limit",
            "cooloff": "Trades taken too soon after a loss", "news": "Trades against your news day rule", "setups": "Trades outside your listed setups",
            "min_grade": "Trades below your smallest grade", "stop_required": "Trades with no stop", "min_dte": "Options bought or written too close to expiry"}[rule]


def standouts(us):
    """At most three plain sentences, biggest money first, only from groups of 20 decisions or more."""
    if len(us) < MIN_GROUP:
        return []
    sizes = sorted(abs(u["net"]) for u in us)
    floor = 3 * sizes[len(sizes) // 2]
    total = lambda g: sum(u["net"] for u in g)
    whole = lambda x: f"${abs(x):,.0f}"
    lost = lambda g: f"lost {whole(total(g))} over {len(g)} trades."
    found = []

    def rest(g, words):
        """The other trades, said beside the group when there are enough of them to mean something."""
        ids = {u["first"]["id"] for u in g}
        other = [u for u in us if u["first"]["id"] not in ids]
        if len(other) < MIN_GROUP:
            return ""
        return f" {words} {'made' if total(other) >= 0 else 'lost'} {whole(total(other))}."

    def add(g, text, value):
        if MIN_GROUP <= len(g) < len(us) and abs(value) >= max(floor, 1):
            found.append((abs(value), text, {u["first"]["id"] for u in g}))

    def group(key):
        g = {}
        for u in us:
            for k in key(u):
                g.setdefault(k, []).append(u)
        return g
    timed = [u for u in us if u["first"]["hm"] and "04:00" <= u["first"]["hm"] < "18:00"]
    cuts = []
    for cut in ("10:00", "10:30", "11:00", "11:30", "12:00", "13:00", "14:00", "15:00"):
        after = [u for u in timed if u["first"]["hm"] >= cut]
        before = [u for u in timed if u["first"]["hm"] < cut]
        if len(after) >= MIN_GROUP and len(before) >= MIN_GROUP and total(after) < 0:
            cuts.append((total(after), cut, after, before))
    if cuts:
        value, cut, after, before = min(cuts, key=lambda c: (c[0], c[1]))
        b = total(before)
        add(after, f"Trades after {_clock(cut)} lost {whole(value)} over {len(after)} trades. Before that you {'made' if b >= 0 else 'lost'} {whole(b)}.", value)
    for rule, g in group(lambda u: u["broke"]).items():
        if total(g) < 0:
            add(g, f"{broke_words(rule, g)} {lost(g)}{rest(g, 'The others')}", total(g))
    for name, g in group(lambda u: u["mistakes"]).items():
        if total(g) < 0:
            add(g, f"Trades marked {name} {lost(g)}{rest(g, 'The others')}", total(g))
    for name, g in group(lambda u: u["feel"]).items():
        if total(g) < 0:
            add(g, f"Trades where you wrote {name} {lost(g)}{rest(g, 'The others')}", total(g))
    for name, g in group(lambda u: [u["plan"]] if u["plan"] in ("call", "impulse") else []).items():
        if total(g) < 0:
            add(g, f"{'Trades taken on impulse' if name == 'impulse' else 'Trades taken at your own discretion'} {lost(g)}{rest(g, 'The others')}", total(g))
    for name, g in group(lambda u: [u["setup"]] if u["setup"] else []).items():
        add(g, f"{name} trades {'made' if total(g) >= 0 else 'lost'} {whole(total(g))} over {len(g)} trades.{rest(g, 'The others')}", total(g))
    days = {"Mon": "Mondays", "Tue": "Tuesdays", "Wed": "Wednesdays", "Thu": "Thursdays", "Fri": "Fridays", "Sat": "Saturdays", "Sun": "Sundays"}
    for key, words in (
            (lambda u: [u["first"]["weekday"]], lambda k: f"Trades on {days[k]}"),
            (lambda u: [u["first"]["time_of_day"]] if u["first"]["hm"] else [], lambda k: f"Trades {TOD_WORDS[k]}"),
            (lambda u: [u["first"]["root"]], lambda k: f"{k} trades"),
            (lambda u: [u["first"]["side"]], lambda k: f"{k.title()} trades"),
            (lambda u: ["x"] if u["first"]["last_lost"] else [], lambda k: "Trades opened right after a loss"),
            (lambda u: ["x"] if u["first"]["nth"] >= 5 else [], lambda k: "The fifth trade of the day and later ones"),
            (lambda u: ["x"] if u["first"]["news"]["events"] else [], lambda k: "Trades on big news days")):
        for name, g in group(key).items():
            if total(g) < 0:
                add(g, f"{words(name)} {lost(g)}{rest(g, 'The others')}", total(g))
    options = [u for u in us if u["first"]["kind"] == "opt"]
    same = [u for u in options if u["first"]["dte"] == 0]
    longer = [u for u in options if u["first"]["dte"] > 0]
    if total(same) < 0:
        more = f" Longer ones {'made' if total(longer) >= 0 else 'lost'} {whole(total(longer))}." if len(longer) >= MIN_GROUP else ""
        add(same, f"Same-day options {lost(same)}{more}", total(same))
    for name, g in group(lambda u: [cp_bucket(u["first"])] if u["first"]["kind"] == "opt" else []).items():
        if total(g) < 0:
            add(g, f"{'Option spreads' if name == CPS[4] else name} {lost(g)}", total(g))
    for name, g in group(lambda u: [u["first"]["ended"]] if u["first"]["ended"] == ENDS[2] else []).items():
        add(g, f"Options that expired worthless {lost(g)}", total(g))
    out, used = [], []
    for _, text, ids in sorted(found, key=lambda x: -x[0]):
        if any(len(ids & s) > 0.8 * max(len(ids), len(s)) for s in used):
            continue  # the same trades told a second way
        out.append(text)
        used.append(ids)
        if len(out) == 3:
            break
    return out


def curve(us):
    total, clean, out = 0.0, 0.0, []
    kept = per_day([u for u in us if not u["broke"]])
    for d, v in sorted(per_day(us).items()):
        total += v
        clean += kept.get(d, 0.0)
        out.append({"day": d, "net": round(v, 2), "total": round(total, 2), "clean": round(clean, 2)})
    return out


def cost_name(kind, us):
    """A few words for what was done, from the rule as it stood on the latest of those trades."""
    p = next((c[1] for t in us[-1]["members"] for c in t["_checks"] if c[0] == kind and c[2] == "broke"), None)
    return short_name(kind, p, [t for u in us for t in u["members"]])


def short_name(kind, p, trades):
    """The same few words on a trade's tag and in the list of costs."""
    if kind == "max_trades":
        return f"More than {p['n']} trade{'' if p['n'] == 1 else 's'}"
    if kind == "hours":
        times = [t["hm"] for t in trades if t["hm"]]
        if times and min(times) > p["to"]:
            return f"After {_clock(p['to'])}"
        if times and max(times) < p["from"]:
            return f"Before {_clock(p['from'])}"
        return f"Outside {_clock(p['from'])} to {_clock(p['to'])}"
    if kind == "max_loss":
        return f"Past {_money(p['dollars'])} day loss"
    if kind == "stop_after_losses":
        return f"After {p['n']} losses in a row"
    return {"max_size": "Too big", "cooloff": "Too soon after a loss", "news": "News days", "setups": "Unlisted setup", "min_grade": "Low grade",
            "stop_required": "No stop", "max_risk": "Too much on one option", "min_dte": "Too close to expiry"}[kind]


def costs(us):
    groups = {}
    for u in us:
        for k in u["broke"]:
            groups.setdefault(("rule", k), []).append(u)
        for m in u["mistakes"]:
            groups.setdefault(("mistake", m), []).append(u)
    out = [{"name": cost_name(name, g) if kind == "rule" else name, "kind": kind, "trades": len(g), "net": round(sum(u["net"] for u in g), 2),
            "too_few": len(g) < MIN_GROUP} for (kind, name), g in groups.items()]
    ruled = {(c["name"], c["trades"], c["net"]) for c in out if c["kind"] == "rule"}  # "No stop" is a rule and a mistake: once
    out = [c for c in out if c["kind"] == "rule" or (c["name"], c["trades"], c["net"]) not in ruled]
    return sorted(out, key=lambda c: (c["net"], c["name"]))


TIME_ROWS = ["Before 9:30", "9:30", "10:00", "10:30", "11:30", "1:00", "3:00", "After 4:00", "Evening", "Overnight"]


def time_row(t):
    m = int(t["hm"][:2]) * 60 + int(t["hm"][3:])
    if t["kind"] == "fut" and (m >= 1080 or m < 240):
        return "Evening" if 1080 <= m < 1200 else "Overnight"
    for below, name in ((570, TIME_ROWS[0]), (600, "9:30"), (630, "10:00"), (690, "10:30"), (780, "11:30"), (900, "1:00"), (960, "3:00")):
        if m < below:
            return name
    return "After 4:00"


def grid(us):
    cols = WEEKDAYS[:5]
    timed = [u for u in us if not u["first"]["date_only"]]
    if us and len(timed) * 2 > len(us):
        by, rows, pick = "time", TIME_ROWS, lambda u: None if u["first"]["date_only"] else time_row(u["first"])
    elif us and sum(u["first"]["kind"] == "opt" for u in us) * 2 >= len(us):
        by, rows, pick = "dte", DTES, lambda u: dte_bucket(u["first"]["dte"]) if u["first"]["kind"] == "opt" else None
    else:
        return {"by": None, "rows": [], "cols": cols, "cells": []}
    cells = {}
    for u in us:
        row, day = pick(u), u["first"]["weekday"]
        if row and day in cols:
            c = cells.setdefault((row, day), [0, 0.0])
            c[0] += 1
            c[1] += u["net"]
    used = [r for r in rows if by == "dte" or any((r, d) in cells for d in cols)]
    return {"by": by, "rows": used, "cols": cols,
            "cells": [[{"n": cells[r, d][0], "net": round(cells[r, d][1], 2)} if (r, d) in cells else None for d in cols] for r in used]}


def checks(t, trades):
    """Every rule that was on for this trade, and what breaking it did in the same month."""
    out, month = [], None
    for kind, p, state, text in t.get("_checks", ()):
        cost = None
        if state == "broke":
            month = month if month is not None else [u for u in units(trades) if u["day"][:7] == t["day"][:7]]
            g = [u for u in month if kind in u["broke"]]
            if len(g) >= 3:
                cost = {"n": len(g), "net": round(sum(u["net"] for u in g), 2)}
        out.append({"rule": kind, "label": rule_label(kind, p), "state": state, "text": text, "explain": (t["explain"] or {}).get(kind, ""), "cost": cost})
    return out
