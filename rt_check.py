"""A nightly look at the site's own numbers, for the owner.

After the close it asks the site for well-known stocks the way a member would and compares: the day's move with the one Yahoo itself reports,
market value, yield and ratios with what is possible, the next earnings date, the news and release dates, the option chain, the price store,
and whether the pages open at all. It also runs once after an update. What looks off goes to STATS and to the owner's phone (RT_ALERT_TOPIC).
It only reads, and it takes its time so that members never wait for it."""
import datetime as dt
import json
import math
import time

import rt_functions as F

COMPANIES = ("NVDA", "AAPL", "MSFT", "GOOGL", "META", "TSLA", "BRK-B", "JPM", "KO", "O", "XOM", "TSM", "NVO", "BABA", "TSCO.L")
FUNDS = ("SPY", "QQQ")
OTHER = ("^GSPC", "NQ=F", "ES=F", "BTC-USD")
REPORTING = ("NVDA", "AAPL", "MSFT", "GOOGL", "META", "TSLA", "JPM", "KO", "XOM")      # US companies that report every three months
PAYS = {"KO": 4, "O": 12, "MSFT": 4, "JPM": 4}                                          # payments a year
PAGES = (("mkt", ""), ("map", ""), ("breadth", ""), ("uvol", ""), ("sqz", ""), ("cal", ""), ("cot", ""), ("ycrv", ""), ("fed", ""), ("tsy", ""), ("energy", ""), ("fx", ""), ("ipo", ""), ("ibuy", ""), ("wire", ""), ("divcal", ""),
         ("des", "NVDA"), ("fa", "NVDA"), ("dcf", "NVDA"), ("rv", "NVDA"), ("ee", "NVDA"), ("ern", "NVDA"), ("n", "NVDA"), ("cf", "NVDA"), ("ins", "NVDA"), ("hds", "NVDA"), ("div", "KO"),
         ("omon", "SPY"), ("gex", "SPY"), ("flow", "NVDA"), ("vol", "NVDA"), ("plan", "NQ=F"), ("reach", "NQ=F"), ("habits", "NQ=F"), ("prep", ""))
AFTER = dt.time(17, 40)      # New York: the late trades are in, the price store has started
KEEP = 14                    # days of results
PAUSE = 1.0                  # seconds between two stocks


def file():
    return F.DATA / "selfcheck.json"


def saved():
    try:
        d = json.loads(file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


class Book:
    """Collects the answers: fine, off (with a sentence) or not possible to look at."""
    def __init__(self):
        self.fine, self.off, self.blind = 0, [], []

    def say(self, good, words):
        if good:
            self.fine += 1
        else:
            self.off.append(words)

    def look(self, what, f):
        """One check. A source that does not answer is not a wrong number, it is counted by itself."""
        try:
            f()
        except Exception as e:
            self.blind.append(f"{what}: {type(e).__name__} {str(e)[:120]}")


def real(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def pc(x):
    return "nothing" if not real(x) else f"{x:+.2f}%"


# ------------------------------------------------------------------ the checks
def moves(book, names):
    """The price and the day's move in the header, against Yahoo's own fields, and the chart's one-day change against the header."""
    said = F.yahoo_quotes(list(names))
    if not said:
        book.blind.append("prices: Yahoo did not answer the comparison")
        return
    for t in names:
        def one(t=t):
            if t not in said or not real(said[t][1]):
                raise ValueError("not in Yahoo's answer")
            q, (px, chg, _) = F.quote(t), said[t]
            moving = t.endswith(("=F", "-USD")) or F.market_open()
            room = .4 if moving else .06                              # what trades moves between two questions
            book.say(real(q.get("last")) and abs(q["last"] / px - 1) < (.006 if moving else .002), f"{t}: the header shows a price of {q.get('last')}, Yahoo says {px:g}.")
            book.say(real(q.get("chg")) and abs(q["chg"] - chg) <= room, f"{t}: the header says {pc(q.get('chg'))} for the day, Yahoo says {pc(chg)}.")
            g = F.FUNCS["gp"]["fn"](t=t, period="1D")
            if "chg" in g:
                book.say(real(g["chg"]) and abs(g["chg"] - chg) <= room + .05, f"{t}: the one-day chart says {pc(g.get('chg'))}, Yahoo says {pc(chg)}.")
        book.look(f"{t} price", one)
        time.sleep(PAUSE)


def company(book, t):
    """Numbers that cannot be, whatever the company."""
    m = F.metrics(t)
    if not real(m.get("price")):
        raise ValueError("no price")
    bank = str(m.get("sector") or "").startswith("Financial")
    book.say(real(m.get("mcap")) and m["mcap"] > 1e9, f"{t}: market value {m.get('mcap')}.")
    book.say(not m.get("fx_bad"), f"{t}: {m.get('fx_bad')}")
    if m.get("ev") is not None and not bank:
        book.say(m["ev"] > 0, f"{t}: enterprise value below zero.")
    for key, name, low, high in (("dy", "dividend yield", 0, 15), ("pe", "price to earnings", 1, 1500), ("fpe", "expected price to earnings", 1, 800), ("ps", "price to sales", .02, 150),
                                 ("nm", "net margin", -300, 100), ("gm", "gross margin", -100, 100)):
        v = m.get(key)
        if real(v) and not (bank and key == "ps"):
            book.say(low <= v <= high, f"{t}: {name} {v:.2f}, which cannot be right.")
    if real(m.get("fcf")) and real(m.get("mcap")) and m["mcap"] > 0 and not bank:
        y = m["fcf"] / m["mcap"] * 100
        book.say(abs(y) < 40, f"{t}: free cash flow is {y:.0f}% of the market value, which cannot be right.")


def earnings(book):
    today, none = F.et_now().date(), []
    for t in REPORTING:
        d = F.earnings_date(t)
        days = (dt.date.fromisoformat(d) - today).days if d else None
        if days is None or not -7 <= days <= 125:
            none.append(t)
    book.say(len(none) <= 3, f"No next earnings date within four months for {', '.join(none)}.")


def dividends(book):
    for t, a_year in PAYS.items():
        def one(t=t, a_year=a_year):
            s = F.div_summary(t, F.div_data(t))
            book.say(bool(s) and s["freq"] == a_year and real(s.get("yield")) and 0 < s["yield"] < 15,
                     f"{t}: dividend shows as {s['freq'] if s else 'none'} payments a year and a yield of {s.get('yield') if s else None}.")
        book.look(f"{t} dividend", one)


def dates(book):
    today = F.et_now().date()
    soon = lambda ds, days: any(0 <= (dt.date.fromisoformat(d) - today).days <= days for d in ds)
    book.look("Fed dates", lambda: book.say(soon(F.fomc_dates(), 75), "No Fed meeting in the next 75 days in the calendar."))
    book.say(soon([x[0] for x in F.bls_official() if x[1].startswith(("CPI", "Jobs"))], 45) or today.year < 2027, "No inflation or jobs report in the next 45 days in the calendar. The table for the next year is missing.")


def options(book):
    if not hasattr(F, "opt_load"):
        return
    c, q = F.opt_load("SPY"), F.quote("SPY")
    n = len({r[0] for r in c["rows"]})
    book.say(n >= 5, f"SPY options: only {n} expiration dates.")
    book.say(real(c.get("spot")) and real(q.get("last")) and abs(c["spot"] / q["last"] - 1) < .03, f"SPY options: counted at a price of {c.get('spot')}, the header says {q.get('last')}.")
    age = (time.time() - c["at"]) / 86400 if c.get("at") else 99
    book.say(age < 4.5, f"SPY options: the chain is {age:.0f} days old.")


def store(book):
    """The nightly prices every screen works from."""
    c = F._store_conn()
    try:
        days = c.execute("SELECT d, COUNT(*) FROM bars WHERE d>=? GROUP BY d ORDER BY d DESC", ((F.et_now().date() - dt.timedelta(days=14)).isoformat(),)).fetchall()
    finally:
        c.close()
    most = max((n for _, n in days), default=0)
    last = next((d for d, n in days if n >= most * .6), "nothing")
    now = F.et_now()
    want = now.date()
    if not (F._trading_day(want) and now.time() >= dt.time(20, 0)):
        want -= dt.timedelta(days=1)
    while not F._trading_day(want):
        want -= dt.timedelta(days=1)
    book.say(last != "nothing" and last >= want.isoformat(), f"The price store ends with {last}, it should have {want}.")


def pages(book):
    for name, t in PAGES:
        if name not in F.FUNCS:
            continue

        def one(name=name, t=t):
            d = F.FUNCS[name]["fn"](**({"t": t} if t else {}))
            book.say(bool(d.get("blocks")), f"{name.upper()} {t}".strip() + ": the page came back empty.")
        book.look(f"{name.upper()} {t}".strip(), one)
        time.sleep(PAUSE / 2)


def run(why="night"):
    """Everything once. Saves the result and tells the owner when something is off."""
    t0, book = time.time(), Book()
    book.look("prices", lambda: moves(book, COMPANIES + FUNDS + OTHER))
    for t in COMPANIES:
        book.look(f"{t} company", lambda t=t: company(book, t))
        time.sleep(PAUSE)
    for what, f in (("earnings dates", earnings), ("dividends", dividends), ("dates", dates), ("options", options), ("price store", store), ("pages", pages)):
        book.look(what, lambda f=f: f(book))
    asked = book.fine + len(book.off) + len(book.blind)
    if len(book.blind) > asked * .4:
        book.off.append(f"{len(book.blind)} of {asked} checks got no answer. A source is down, or the server cannot reach it.")
    res = {"at": F.et_now().isoformat(timespec="minutes"), "day": F.et_now().date().isoformat(), "version": F.app_version(), "why": why, "fine": book.fine, "off": book.off[:40], "blind": book.blind[:40],
           "blind_n": len(book.blind), "secs": round(time.time() - t0)}
    old = saved()
    F.wjson(file(), {**res, "before": ([{k: old[k] for k in ("at", "version", "fine", "blind_n") if k in old} | {"off_n": len(old.get("off", []))}] if old.get("at") else []) + old.get("before", [])[:KEEP - 1]})
    if book.off:
        F.owner_push("Some numbers look off", f"{len(book.off)} of {asked} checks: " + " ".join(book.off[:3]) + (" More on STATS." if len(book.off) > 3 else ""))
    return res


# ------------------------------------------------------------------ when, and where it shows
def due(now, old, up_for):
    """'night' once on every trading day after the close, 'update' once after the site got a new version, otherwise ''."""
    if old.get("version") != F.app_version():
        return "update" if up_for > 600 else ""
    return "night" if F._trading_day(now.date()) and now.time() >= AFTER and (old.get("day") != now.date().isoformat() or dt.datetime.fromisoformat(old["at"]).time() < AFTER) else ""


_UP = time.time()


def job():
    """Once a minute from the background process: is it time?"""
    why = due(F.et_now(), saved(), time.time() - _UP)
    if why and F.hosted():
        F.bg_job("selfcheck", lambda: run(why), 3000)


def stats_block():
    """For the owner's page."""
    d = saved()
    if not d.get("at"):
        return {"type": "text", "title": "Nightly check of the numbers", "text": "It has not run yet. It runs after the close on every trading day, and once after an update."}
    a = dt.datetime.fromisoformat(d["at"])
    lines = [f"{a:%A, %b} {a.day}, {a.hour % 12 or 12}:{a:%M} {'am' if a.hour < 12 else 'pm'} New York, version {d['version']}: {d['fine']} fine, {len(d['off'])} off, {d['blind_n']} without an answer."]
    lines += ["", *("Off: " + x for x in d["off"])] if d["off"] else []
    lines += ["", *("No answer: " + x for x in d["blind"][:12])] if d["blind"] else []
    past = [f"{x['at'][5:10]}: {x.get('off_n', 0)} off, {x.get('blind_n', 0)} without an answer" for x in d.get("before", [])[:7]]
    return {"type": "text", "title": "Nightly check of the numbers", "text": "\n".join(lines + (["", "Before: " + "; ".join(past)] if past else []))}


F.JOBS[:] = [j for j in F.JOBS if j[0] != "selfcheck"] + [("selfcheck", job)]
