"""Prices that free sources throw away, kept once a day so that they grow into a history of our own.

Five-minute prices of the main futures and funds, and of a few stocks (F.FIVE): Yahoo only has the last 60 days of them. The stocks are also
asked for every ten minutes while the market is open. And what options cost near the close: the move the
options price in until the end of the week and the volatility for about 30 days. Yahoo has no past option prices at all. The page Weekly moves
(rt_week.py) is made from the newest of them. With half a year of it the site can say whether options are cheap or dear for this very stock, and
count futures nights to the minute.

Only the background process writes here (data/keep.sqlite), it asks slowly and stops when Yahoo wants a rest. About 60 MB a year."""
import datetime as dt
import sqlite3
import time

import rt_functions as F

BARS = ("NQ=F", "ES=F", "YM=F", "RTY=F", "GC=F", "CL=F", "SPY", "QQQ", "IWM", "DIA", "BTC-USD")
OPTIONS = ("SPY", "QQQ", "IWM", "NVDA", "TSLA", "AAPL", "AMZN", "MSFT", "META", "GOOGL", "AMD", "AVGO", "PLTR", "NFLX", "COIN", "MSTR", "HOOD", "SOFI", "SMCI", "MU", "INTC", "ORCL", "TSM", "BABA", "ASTS",
           "RKLB", "ARM", "CRM", "UBER", "DIS", "BA", "JPM", "XOM", "F", "GME", "SMH", "GLD", "TLT", "XLF", "XLE")
PAUSE = 4.0                                      # seconds between two requests
_DONE = {"bars": "", "options": "", "first": ""}


def con():
    c = sqlite3.connect(F.DATA / "keep.sqlite", timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS bars5 (t TEXT, ts INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL, PRIMARY KEY (t, ts)) WITHOUT ROWID")
    c.execute("CREATE TABLE IF NOT EXISTS moves (t TEXT, d TEXT, spot REAL, week TEXT, week_sd REAL, month TEXT, month_iv REAL, at TEXT, PRIMARY KEY (t, d)) WITHOUT ROWID")
    c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return c


def meta(c, k, v=None):
    if v is None:
        r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else ""
    c.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, v))


# ------------------------------------------------------------------ five-minute prices
def keep_bars(names=None, now=None, live=False):
    """The last 60 days the first time, after that everything since the last visit. A bar that is still being made is left for the next visit.
    live: the market is open. Only today is asked for once today was started, and the evening reads the last days again."""
    now, got = now or time.time(), {}
    c, wait = con(), 60 if live else 1200
    today = lambda ts: dt.datetime.fromtimestamp(ts, F.et_now().tzinfo).date()
    try:
        for t in names or dict.fromkeys(BARS + F.FIVE):
            if F.yahoo_resting():
                break
            last = c.execute("SELECT MAX(ts) FROM bars5 WHERE t=?", (t,)).fetchone()[0] or 0
            days = (now - last) / 86400
            df = None
            for p in (("1d",) if live and today(last) == today(now) else ("5d",) if days < 4 else ("1mo",) if days < 25 else ("60d", "1mo")):
                try:
                    df = F.yft(t).history(period=p, interval="5m", prepost=True, auto_adjust=False)
                except Exception as e:
                    if F._note_limit(e):
                        break
                    F.loop_log(f"keep bars {t}", e)
                if df is not None and len(df):
                    break
            if df is not None and len(df):
                df = df.dropna(subset=["Open", "High", "Low", "Close"])
                rows = [(t, int(x.timestamp()), float(o), float(h), float(lo), float(cl), float(v or 0)) for x, o, h, lo, cl, v in
                        zip(df.index, df["Open"], df["High"], df["Low"], df["Close"], df["Volume"]) if lo > 0 and x.timestamp() + 300 < now - wait]
                before = c.total_changes
                c.executemany("INSERT OR REPLACE INTO bars5 VALUES (?,?,?,?,?,?,?)", rows)
                c.commit()
                got[t] = c.total_changes - before
            time.sleep(PAUSE)
        meta(c, "bars_at", dt.datetime.now().isoformat(timespec="seconds"))
        c.commit()
    finally:
        c.close()
    return got


def bars5(t, since=0, until=2 ** 40):
    """[(time, open, high, low, close, volume)] from our own store, oldest first. Empty when there is none."""
    if not (F.DATA / "keep.sqlite").exists():
        return []
    c = con()
    try:
        return c.execute("SELECT ts, o, h, l, c, v FROM bars5 WHERE t=? AND ts>=? AND ts<=? ORDER BY ts", (t, since, until)).fetchall()
    finally:
        c.close()


# ------------------------------------------------------------------ what options price in
def move_of(t, now):
    """(price, end of the week, the move priced in until then, the expiration about 30 days out, its volatility in %), None where there is nothing to read."""
    alive = [e for e in sorted(F.yft(t).options or []) if F.opt_close(e) > now]
    if not alive:
        raise ValueError("no expirations")
    today = now.date()
    week = next((e for e in F.opt_weeks(alive) if (dt.date.fromisoformat(e) - today).days >= 2), None)  # on Thursday already the week after
    month = min(alive, key=lambda e: abs((dt.date.fromisoformat(e) - today).days - 30))
    spot, out = F.opt_spot(t), []
    for e in (week, month):
        rows = F.opt_rows(t, e)[0] if e else []
        out.append(F.opt_sd(rows, spot, e) if rows and F.opt_quoted(rows, spot) else None)
        time.sleep(PAUSE / 2)
    return spot, week, out[0], month, out[1] / spot / F.opt_years(month, now) ** .5 * 100 if out[1] else None


def keep_moves(names=OPTIONS, now=None):
    now, done = now or F.et_now(), 0
    day, since = now.date().isoformat(), (now - dt.timedelta(minutes=55)).strftime("%H:%M")
    c = con()
    try:
        have = {r[0] for r in c.execute("SELECT t FROM moves WHERE d=? AND at>=?", (day, since))}  # stopped halfway: go on where it stopped
        for t in names:
            if t in have:
                continue
            if F.yahoo_resting() or not F.market_open():
                break
            try:
                spot, week, sd, month, iv = move_of(t, F.et_now())
                if sd or iv:
                    c.execute("INSERT OR REPLACE INTO moves VALUES (?,?,?,?,?,?,?,?)", (t, day, spot, week, sd, month, iv, F.et_now().strftime("%H:%M")))
                    c.commit()
                    done += 1
            except Exception as e:
                if F._note_limit(e):
                    break
                F.loop_log(f"keep options {t}", e)
        meta(c, "moves_at", dt.datetime.now().isoformat(timespec="seconds"))
        c.commit()
    finally:
        c.close()
    return done


def moves(t, days=400):
    """[(day, price, end of that week, move priced in until then, volatility for about 30 days in %)] from our own store, oldest first."""
    if not (F.DATA / "keep.sqlite").exists():
        return []
    c = con()
    try:
        return c.execute("SELECT d, spot, week, week_sd, month_iv FROM moves WHERE t=? AND d>=? ORDER BY d", (t, (dt.date.today() - dt.timedelta(days=days)).isoformat())).fetchall()
    finally:
        c.close()


def newest():
    """[(ticker, day, time, price, end of the week, move priced in until then)] of the last day that was kept."""
    if not (F.DATA / "keep.sqlite").exists():
        return []
    c = con()
    try:
        return c.execute("SELECT t, d, at, spot, week, week_sd FROM moves WHERE d=(SELECT MAX(d) FROM moves) AND week_sd>0 AND week>''").fetchall()
    finally:
        c.close()


# ------------------------------------------------------------------ when
def what_now(now):
    """'options' in the last 50 minutes before the close (the quotes are best then), 'bars' in the evening after the futures closed. 'first': there
    is nothing yet, so the first round does not wait for the afternoon."""
    d = now.date()
    if not F._trading_day(d):
        return ""
    end = 13 if d.isoformat() in F.PAPER_EARLY else 16
    left = end * 60 - (now.hour * 60 + now.minute)
    if 3 < left <= 50:
        return "options"
    if left > 50 and (now.hour, now.minute) >= (9, 50) and not newest():
        return "first"
    return "bars" if (now.hour, now.minute) >= (18, 25) and now.hour < 23 else ""


def is_live(now):
    """From five minutes after the open until a quarter past the close."""
    end = 13 if now.date().isoformat() in F.PAPER_EARLY else 16
    return F._trading_day(now.date()) and 9 * 60 + 35 <= now.hour * 60 + now.minute <= end * 60 + 15


def job():
    """Once a minute from the background process."""
    if not F.hosted():
        return
    now = F.et_now()
    if is_live(now) and not F.yahoo_resting():
        F.bg_job("keep today", lambda: keep_bars(F.FIVE, live=True), 600)
    todo, day = what_now(now), now.date().isoformat()
    if not todo or _DONE[todo] == day:
        return

    def go():
        if todo == "bars":
            keep_bars()
        else:
            keep_moves()
            import rt_week
            rt_week.make()
        _DONE[todo] = day
    F.bg_job("keep " + todo, go, 900)


F.JOBS[:] = [j for j in F.JOBS if j[0] != "keep"] + [("keep", job)]
