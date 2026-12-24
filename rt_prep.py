"""Before the bell: what happened overnight and what is coming today.

The part that is the same for everybody is built by the background jobs and kept in the shared cache, so opening the page never waits.
Each person's own stocks are added per request and are never written into the shared part."""
import datetime as dt
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import requests

import rt_functions as F

F.FAST_OK.add("prep")

NY = ZoneInfo("America/New_York")
MARKETS = [("ES=F", "S&P futures"), ("NQ=F", "Nasdaq futures"), ("RTY=F", "Small-cap futures"), ("^TNX", "10-year yield"), ("DX-Y.NYB", "Dollar"),
           ("CL=F", "Oil"), ("GC=F", "Gold"), ("BTC-USD", "Bitcoin"), ("^VIX", "VIX fear gauge")]
UNIVERSE, MIN_CAP, MIN_PRICE, MIN_MOVE, TOP = 1500, 2e9, 5.0, 2.0, 8
SHARED, HALTS = ("prepshared",), ("prephalts",)


# ------------------------------------------------------------------ the clock
def _now():
    f = getattr(F, "prep_now", None)  # the tests and the preview set the time here
    return f() if f else F.et_now()


def _next_day(d):
    d += dt.timedelta(days=1)
    while not F._trading_day(d):
        d += dt.timedelta(days=1)
    return d


def _prev_day(d):
    d -= dt.timedelta(days=1)
    while not F._trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def _at(d, h, m=0):
    return dt.datetime(d.year, d.month, d.day, h, m, tzinfo=NY)


def _close(d):
    return 13 if d.isoformat() in F.PAPER_EARLY else 16


def clock(now):
    """phase: night (before 4 am, or after the late session), pre, open, post, off (weekend or holiday).
    day: the trading day the page is about. mode: which early move may be shown (pre, gap, post or none)."""
    d, hm = now.date(), (now.hour, now.minute)
    if not F._trading_day(d):
        phase, day, mode = "off", _next_day(d), None
    elif hm < (4, 0):
        phase, day, mode = "night", d, None
    elif hm < (9, 30):
        phase, day, mode = "pre", d, "pre"
    elif hm < (_close(d), 0):
        phase, day, mode = "open", d, "gap"
    else:
        phase = "post" if hm < ((17, 0) if _close(d) == 13 else (20, 0)) else "night"
        day, mode = _next_day(d), "post"
    until = _at(d, _close(d)) if phase == "open" else _at(day, 9, 30)
    return {"phase": phase, "day": day.isoformat(), "today": d.isoformat(), "mode": mode, "until": int(until.timestamp()),
            "early": day.isoformat() in F.PAPER_EARLY, "key": f"{d.isoformat()} {phase} {day.isoformat()}"}


def interval(now):
    """How old the shared part may get, in seconds."""
    hm = (now.hour, now.minute)
    if F._trading_day(now.date()):
        if (4, 0) <= hm < (9, 45):
            return 55
        if (4, 0) <= hm < (20, 0):
            return 290
    return 1790


# ------------------------------------------------------------------ quotes and movers
def early_move(q, mode, now):
    """One Yahoo quote as {p: price, c: the move in %, since, tot, ts}, or None when it has nothing from today for this time of day.
    before the open: the pre-market move. During the day: c is the opening gap, since is the move from the open. After the close: after hours."""
    d = now.date()

    def today(key, from_h, from_m=0):
        ts = F.num(q.get(key))
        return int(ts) if ts and _at(d, from_h, from_m).timestamp() <= ts < _at(d, 23, 59).timestamp() + 60 else None

    if mode in ("pre", "post"):
        ts = today(f"{mode}MarketTime", 4 if mode == "pre" else _close(d))
        p, c = F.num(q.get(f"{mode}MarketPrice")), F.num(q.get(f"{mode}MarketChangePercent"))
        return {"p": p, "c": c, "ts": ts} if ts and p and p > 0 and c is not None else None
    if mode == "gap":
        ts = today("regularMarketTime", 9, 30)
        p, o, prev = (F.num(q.get(k_)) for k_ in ("regularMarketPrice", "regularMarketOpen", "regularMarketPreviousClose"))
        if not (ts and p and o and prev and p > 0 and o > 0 and prev > 0):
            return None
        return {"p": p, "c": (o / prev - 1) * 100, "since": (p / o - 1) * 100, "tot": (p / prev - 1) * 100, "ts": ts}
    return None


def gap_word(gap, tot):
    """What became of a morning gap, in plain words."""
    if tot * gap <= 0:
        return "gap gone"
    if abs(tot) < abs(gap) * 0.6:
        return "fading"
    if abs(tot) > abs(gap) * 1.25:
        return "growing"
    return "holding"


_TAIL = re.compile(r"(,?\s+(Inc|Incorporated|Corp|Corporation|Company|Co|Ltd|Limited|plc|PLC|N\.V|S\.A|AG|SE|Holdings?|Group)\.?|"
                   r"\s+(\(Class [A-C]\)|Class [A-C].*|Common St.*|American Deposit.*|\(The\)|\(new\)))$")


def clean_name(n):
    n = str(n or "").strip()
    for _ in range(4):
        m = _TAIL.sub("", n).strip(" ,&")
        if m == n or not m:
            break
        n = m
    return n[:48]


def read_quotes(raw, mode, now):
    """{ticker: early move plus name, company value and whether it is a company} from Yahoo's answer."""
    out = {}
    for s, q in (raw or {}).items():
        m = early_move(q, mode, now)
        if m:
            m.update(n=clean_name(q.get("shortName") or q.get("longName")), cap=F.num(q.get("marketCap")), eq=q.get("quoteType") == "EQUITY")
            out[s] = m
    return out


def movers(Q):
    big = [(s, q) for s, q in Q.items() if q["eq"] and (q["cap"] or 0) > MIN_CAP and q["p"] > MIN_PRICE and abs(q["c"]) >= MIN_MOVE]
    up = sorted((x for x in big if x[1]["c"] > 0), key=lambda x: -x[1]["c"])[:TOP]
    down = sorted((x for x in big if x[1]["c"] < 0), key=lambda x: x[1]["c"])[:TOP]
    return {"up": [_mover(s, q) for s, q in up], "down": [_mover(s, q) for s, q in down]}


def _mover(s, q):
    r = {"t": s, "n": q["n"], "p": round(q["p"], 2), "c": round(q["c"], 2)}
    if "since" in q:
        r.update(since=round(q["since"], 2), word=gap_word(q["c"], q["tot"]))
    return r


def universe(deep):
    """About 1,500 of the biggest US companies, biggest first. Only the background jobs build the list; a page reads what they saved."""
    h = F._peek(("prepuni",))
    if h and (not deep or time.time() - h[0] < 6 * 3600):
        return h[1]
    names = []
    if deep:
        try:
            names = [r[0] for r in sorted(F.screen_base(), key=lambda r: -(r[2] or 0))[:UNIVERSE]]
        except Exception as e:
            F.loop_log("prep universe", e)
    if not names:
        try:
            L = F.heat_lists()
            names = list(dict.fromkeys(list(L["sp"]) + list(L["ndx"])))
        except Exception as e:
            F.loop_log("prep universe", e)
    if deep and names:
        F._cache_put(("prepuni",), names)
    return names


# ------------------------------------------------------------------ why a stock moves (background only)
def _et_text(ts, now):
    d = dt.datetime.fromtimestamp(ts, NY)
    day = "" if d.date() == now.date() else f"{d:%b} {d.day}, "
    return f"{day}{d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'} ET"


def earn_reason(t, rows, mode, now):
    """A report that explains a move now: today's, or for the morning also last night's (or the weekend's). rows as F.earn_rows gives them."""
    today = now.date()
    first = today if mode == "post" else _prev_day(today)
    for d_, hour, est, act, _sur in sorted(rows or [], reverse=True):
        try:
            d = dt.date.fromisoformat(d_)
        except (TypeError, ValueError):
            continue
        if not first <= d <= today or (d == today and hour > now.hour) or (d == first and d != today and hour < 13):
            continue
        if d == today:
            when = "this morning" if hour < 13 else "after today's close"
        else:
            when = "last night" if d == today - dt.timedelta(days=1) else f"on {d:%A}"
        nums = ""
        if act is not None and est is not None:
            nums = f": ${act:,.2f} a share, ${est:,.2f} expected".replace("$-", "-$")
        return {"k": "earn", "text": f"Reported earnings {when}{nums}", "src": "Yahoo Finance earnings dates", "when": f"{d:%b} {d.day}"}
    return None


def _filing_reason(t, now):
    """An 8-K (a company's notice of something important) filed today, only if this server already looked the company up."""
    rows = F._saved_value(("sectickers",))
    cik = next((r[0] for r in rows or [] if r[1] == t), None)
    h = F._peek(("secrecent", int(cik))) if cik else None
    today = now.date().isoformat()
    for f in (h[1] if h else []):
        if str(f.get("form", "")).startswith("8-K") and f.get("date") == today:
            return {"k": "sec", "text": f"Filed with the SEC today: {F.filing_what(f)}", "src": "SEC filing (8-K)", "when": "today",
                    "url": F.filing_url(cik, f.get("acc"), f.get("doc"))}
    return None


_GENERIC = {"american", "united", "first", "general", "national", "the", "new", "global", "international", "us", "u.s", "applied", "advanced"}
_COMMON = {"ALL", "NOW", "CEO", "ETF", "USA", "IPO", "FDA", "ARE", "FOR", "NEW", "ONE", "BIG", "CAN", "SEE", "KEY", "OUT"}


def names_company(title, t, name):
    """Does the headline name this company, by ticker or by the start of its name?"""
    if re.search(rf"(\$|\(|NYSE: ?|NASDAQ: ?){re.escape(t)}(?![A-Za-z0-9])", title):
        return True
    if len(t) >= 3 and t not in _COMMON and re.search(rf"(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])", title):
        return True
    words = re.findall(r"[A-Za-z0-9&.'\-]+", re.sub(r"\.com\b", "", name or ""))
    if not words:
        return False
    key = " ".join(words[:2]) if words[0].lower() in _GENERIC and len(words) > 1 else words[0]
    key = key.rstrip(".'")
    # capital letters count: "Target" the shop, not a "price target"
    return len(key) >= 3 and re.search(rf"(?<![A-Za-z0-9])({re.escape(key)}|{re.escape(key.upper())}|{re.escape(key.title())})(?![A-Za-z0-9])", title) is not None


def news_reason(t, name, raw, now):
    """The newest headline that names the company and is less than 20 hours old."""
    best = None
    for x in F.parse_news(raw, t, 10):
        ts = F.news_time(x["when"])
        if ts and -600 <= now.timestamp() - ts < 20 * 3600 and names_company(x["title"], t, name) and (not best or ts > best[0]):
            best = (ts, x)
    if not best:
        return None
    ts, x = best
    url = x["url"] if str(x["url"]).startswith("https://") else ""
    return {"k": "news", "text": x["title"][:220], "src": x["pub"] or "Yahoo Finance", "when": _et_text(ts, now), "url": url}


def why(t, name, mode, now):
    """The first of: an earnings report, a filing today, a fresh headline, or an honest nothing."""
    def look():
        try:
            rows = F.cached(("erndates", t), 6 * 3600, lambda: F.earn_rows(t), disk=True, swr=3 * 86400)
        except Exception:
            rows = []
        hit = earn_reason(t, rows, mode, now) or _filing_reason(t, now)
        if hit:
            return hit
        hit = news_reason(t, name, F.cached(("news", t), 300, lambda: F.yft(t).news or []), now)
        return hit or {"k": "none", "text": "No news found"}
    try:
        return F.cached(("prepwhy", t, now.date().isoformat(), mode), 840, look)
    except Exception as e:
        F.loop_log(f"prep why {t}", e)
        return {"k": "wait", "text": "Could not check the news just now"}


# ------------------------------------------------------------------ calendar and earnings
def _as_nobody(f):
    """Run f as a visitor who is not signed in, so nothing of one person can get into what everybody sees."""
    u = getattr(F.S, "USER", None)
    if u is None:
        return f()
    tok = u.set(None)
    try:
        return f()
    finally:
        u.reset(tok)


def session_group(tm):
    return {"Before open": "bmo", "After close": "amc"}.get(tm, "tbd")


def calendar_part(clk, names):
    """Data releases and closures of the day, the next few big ones, and who reports."""
    ev, missing, _ = F.cal_events(5)
    day, today = clk["day"], clk["today"]
    plain = lambda e: {k_: v for k_, v in e.items() if k_ != "me"}
    rank = {s: i for i, s in enumerate(F.BIG_EARN)}
    size = {s: i for i, s in enumerate(names)}
    groups = []
    # after the close, tonight's reports still matter; before it, only the day's own
    wanted = [(today, "amc")] if clk["mode"] == "post" and today != day else []
    wanted += [(day, "bmo"), (day, "amc"), (day, "tbd")]
    for d, g in wanted:
        rows = [e for e in ev if e["k"] == "Earnings" and e["d"] == d and session_group(e.get("tm")) == g]
        rows.sort(key=lambda e: (size.get(e["t"], 9999), rank.get(e["t"], 99), e["t"]))
        groups.append({"d": d, "g": g, "rows": [{"t": e["t"], "n": clean_name(e.get("n"))} for e in rows]})
    return {"ev": [plain(e) for e in ev if e["d"] == day and e["k"] != "Earnings"],
            "later": [{"d": e["d"], "w": e["s"] if e["k"] == "Auction" else e["w"]} for e in ev
                      if e["d"] > day and (e["i"] == 3 and e["k"] != "Earnings" or e["k"] in ("Closed", "Early"))][:3],
            "earn": groups, "missing": missing}


# ------------------------------------------------------------------ markets
def markets_part():
    px = F.closes([t for t, _ in MARKETS], "1y")
    out = []
    for t, n in MARKETS:
        if t not in px:
            continue
        s = px[t].dropna()
        if not len(s):
            continue
        chg = F.num(F.moved(px, t)) if len(s) > 1 else None
        if chg is not None and t == "^TNX":  # a yield moves in points, a percent of a percent only confuses
            chg = float(s.iloc[-1] - s.iloc[-2])
        out.append({"t": t, "n": n, "v": round(float(s.iloc[-1]), 3), "c": None if chg is None else round(chg, 3)})
    return out


def since_close(clk, now):
    """How far S&P futures moved since stocks last closed, in %, or None. Both prices come from the same 5-minute bars."""
    if clk["phase"] in ("pre", "open") or clk["day"] == clk["today"]:
        return None
    try:
        bars = sys.modules["rt_plan"].get_bars("ES=F", "5m")
        d = now.date() if clk["phase"] != "off" else _prev_day(now.date())
        shut = _at(d, _close(d))
        at = [b for b in bars if shut - dt.timedelta(hours=1) <= b[0] < shut]
        return (bars[-1][4] / at[-1][4] - 1) * 100 if at and bars[-1][0] >= shut else None
    except Exception as e:
        F.loop_log("prep since the close", e)
        return None


# ------------------------------------------------------------------ the shared part
def carry(before, clk):
    """The saved copy, when its prices still count: it is from the same time of the day, or from the late session and now it is night."""
    if not before:
        return None
    today, phase, day = before["key"].split()
    late = clk["mode"] == "post" and phase in ("post", "night") and (today, day) == (clk["today"], clk["day"])
    return before if late or before["key"] == clk["key"] else None


def build(deep, now=None, before=None):
    """Everything that is the same for everybody. deep (the background jobs): also look up why the movers move."""
    now = now or _now()
    clk = clock(now)
    same = carry(before, clk)
    names = universe(deep)
    Q, asked, state = {}, [], "closed"
    if clk["mode"]:
        raw = {} if deep and F.yahoo_resting() else F.yahoo_quotes(names, full=True)
        if raw:
            Q, asked, state = read_quotes(raw, clk["mode"], now), names, "ok"
        elif same and same["state"] in ("ok", "old"):
            Q, asked, state = same["q"], same["asked"], "old"
        else:
            state = "down"
    mv = movers(Q)
    rows = mv["up"] + mv["down"]
    known = dict(same["why"]) if same else {}
    if deep:
        found = F.pmap(lambda r: (r["t"], why(r["t"], r["n"], clk["mode"], now)), rows, 4)
        known.update({t: w for t, w in found if w["k"] != "wait" or t not in known})
    try:
        cal = calendar_part(clk, names)
    except Exception as e:
        F.loop_log("prep calendar", e)
        cal = {"ev": [], "later": [], "earn": [], "missing": ["the calendar"]}
    try:
        mk = markets_part()
    except Exception as e:
        F.loop_log("prep markets", e)
        mk = same["mk"] if same else []
    es = next((m for m in mk if m["t"] == "ES=F"), None)
    if es:
        es["since"] = since_close(clk, now)
    at = same["at"] if state == "old" else int(now.timestamp())
    return {"key": clk["key"], "at": at, "deep": deep, "q": Q, "asked": asked, "state": state, "movers": mv, "why": known, "mk": mk, **cal}


def refresh(deep=True):
    h = F._peek(SHARED)
    val = _as_nobody(lambda: build(deep, before=h[1] if h else None))
    now_ = F._peek(SHARED)
    if not deep and now_ and now_ is not h and now_[1]["key"] == val["key"] and now_[1]["deep"]:
        return now_[1]  # the background jobs saved a fuller one meanwhile
    F._cache_put(SHARED, val)
    return val


def shared(clk, now):
    """The saved copy. Only when there is none for this time of day is it built while the visitor waits."""
    h = F._peek(SHARED)
    if h and h[1]["key"] == clk["key"]:
        if time.time() - h[0] > 2 * interval(now) + 60:  # the background jobs have stopped keeping up
            F._bg(SHARED, lambda: refresh(False))
            F._note_old()
        return h[1]
    with F._klock(SHARED):
        h = F._peek(SHARED)
        if h and h[1]["key"] == clk["key"]:
            return h[1]
        return refresh(False)


# ------------------------------------------------------------------ trading halts (Nasdaq's free feed)
HALT_URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
HALT_PAGE = "https://www.nasdaqtrader.com/trader.aspx?id=TradeHalts"
HALT_MAX = 1_500_000
HALT_CODES = {"T1": "News pending", "T2": "News is out", "T3": "News out, restart time set", "T5": "Paused after a fast move",
              "T6": "Unusual activity", "T7": "Paused after a fast move, quotes only", "T8": "Fund paused", "T12": "Exchange asked for more information",
              "H4": "Listing rules not met", "H9": "Filings not up to date", "H10": "Stopped by the SEC", "H11": "Regulators have a concern",
              "LUDP": "Paused after a fast move", "LUDS": "Paused after a fast move", "M": "Trading pause", "MWC0": "Market-wide stop",
              "MWC1": "Market-wide stop", "MWC2": "Market-wide stop", "MWC3": "Market-wide stop", "IPO1": "New listing, not trading yet"}
_HLOCK = threading.Lock()


def _halts_get():
    f = getattr(F, "prep_halts_get", None)  # the tests and the preview put a sample here
    if f:
        return f()
    t0, body = time.time(), b""
    with requests.get(HALT_URL, headers=F.UA, timeout=12, stream=True) as r:
        r.raise_for_status()
        for part in r.iter_content(65536):
            body += part
            if len(body) > HALT_MAX or time.time() - t0 > 25:
                raise ValueError("The halt feed is too large or too slow")
    return body


def parse_halts(raw):
    """The feed as a list of dicts, every value as the plain text Nasdaq gave. Raises ValueError when it is not the feed."""
    if len(raw) > HALT_MAX:
        raise ValueError("The halt feed is too large")
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw or b"\x00" in raw:  # no entity tricks, and no other encoding that could hide one
        raise ValueError("The halt feed has something it should not")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise ValueError(f"The halt feed could not be read: {e}") from None
    local = lambda tag: str(tag).rsplit("}", 1)[-1]
    if local(root.tag) != "rss":
        raise ValueError("That is not the halt feed")
    out = []
    for it in root.iter():
        if local(it.tag) != "item":
            continue
        v = {local(c.tag): (c.text or "").strip()[:80] for c in it}
        if not v.get("IssueSymbol"):
            continue
        out.append({"t": v["IssueSymbol"][:12], "n": v.get("IssueName", ""), "m": v.get("Market", ""), "code": v.get("ReasonCode", "")[:8],
                    "d": v.get("HaltDate", ""), "tm": v.get("HaltTime", ""), "rd": v.get("ResumptionDate", ""),
                    "rq": v.get("ResumptionQuoteTime", ""), "rt": v.get("ResumptionTradeTime", "")})
        if len(out) >= 2000:
            break
    return out


def halts_refresh():
    """Ask Nasdaq, but never more than once a minute for the whole site, whether the last try worked or not."""
    with _HLOCK:
        F.DATA.mkdir(parents=True, exist_ok=True)
        with open(F.DATA / "prep_halts.lock", "a+") as fh:
            try:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX)
            except ImportError:
                pass
            fh.seek(0)
            last = F.num(fh.read().strip()) or 0
            if time.time() - last < 60:
                return False
            fh.seek(0)
            fh.truncate()
            fh.write(f"{time.time():.3f}")
            fh.flush()
        try:
            F._cache_put(HALTS, parse_halts(_halts_get()))
        except Exception as e:
            F.loop_log("prep halts", e)
            return False
        return True


def _stamp(day, tm):
    try:
        return dt.datetime.strptime(f"{day} {tm.split('.')[0]}", "%m/%d/%Y %H:%M:%S").replace(tzinfo=NY)
    except ValueError:
        return None


def halts_view(rows, now, mine=()):
    """Still halted first, then newest first. A stock counts as trading again only once the time Nasdaq gives has passed."""
    out = []
    for r in rows:
        began = _stamp(r["d"], r["tm"] or "00:00:00")
        back = _stamp(r["rd"] or r["d"], r["rt"]) if r["rt"] else None
        on = not (back and back <= now)
        out.append((on, began.timestamp() if began else 0, {**r, "on": on, "why": HALT_CODES.get(r["code"].upper(), ""),
                    "today": bool(began and began.date() == now.date()), "me": r["t"] in mine}))
    out.sort(key=lambda x: (not x[0], -x[1]))
    return {"rows": [x[2] for x in out[:12]], "more": max(0, len(out) - 12), "url": HALT_PAGE}


def halts_part(now, mine):
    h = F._peek(HALTS)
    if not h or time.time() - h[0] > 90:
        if h:
            F._bg(HALTS, halts_refresh)
        else:
            halts_refresh()
            h = F._peek(HALTS)
    if not h:
        return {"rows": [], "more": 0, "url": HALT_PAGE, "down": True}
    if time.time() - h[0] > (900 if interval(now) < 1000 else 2 * 3600):  # too old to say who is halted right now
        return {"rows": [], "more": 0, "url": HALT_PAGE, "down": True}
    return {**halts_view(h[1], now, mine), "asof": _et_text(h[0] + (now.timestamp() - time.time()), now)}


# ------------------------------------------------------------------ each person's own stocks
def my_names():
    return [x for x in F.wl_all() if re.fullmatch(r"[A-Z][A-Z0-9\-]{0,6}", x) and not x.endswith("-USD")][:80]  # stocks and funds only


def mine_part(S_, clk, now, names):
    if not clk["mode"] or not names:
        return []
    Q = {t: S_["q"][t] for t in names if t in S_["q"]}
    asked = set(S_["asked"])
    miss = tuple(sorted(t for t in names if t not in asked))
    if miss:
        try:
            Q.update(read_quotes(F.cached(("prepq", clk["key"], miss), 55, lambda: F.yahoo_quotes(miss, full=True)), clk["mode"], now))
        except Exception as e:
            F.loop_log("prep my stocks", e)
    out = []
    for t, q in sorted(Q.items(), key=lambda x: -abs(x[1]["c"]))[:12]:
        r = _mover(t, q)
        w = S_["why"].get(t)
        if not w:
            h = F._peek(("prepwhy", t, clk["today"], clk["mode"]))
            w = h[1] if h else None
        if w and w["k"] not in ("none", "wait"):
            r["why"] = w
        out.append(r)
    return out


def my_reports(groups, names):
    """Add the person's own companies to who reports, from dates this server already has. No requests."""
    for g in groups:
        have = {r["t"] for r in g["rows"]}
        for t in names:
            if t not in have and F._saved_value(("earn", t)) == g["d"]:
                hours = [r[1] for r in (F._saved_value(("erndates", t)) or []) if len(r) > 1 and r[1] is not None][:6]
                s = "tbd" if not hours else "amc" if sum(h >= 13 for h in hours) * 2 >= len(hours) else "bmo"
                if s == g["g"]:
                    g["rows"].append({"t": t, "n": clean_name(F._heat_name(t))})
    for g in groups:
        for r in g["rows"]:
            r["me"] = r["t"] in names
        g["rows"].sort(key=lambda r: not r["me"])  # yours first, otherwise the order stays
        g["more"] = max(0, len(g["rows"]) - 10)
        del g["rows"][10:]
    return [g for g in groups if g["rows"]]


# ------------------------------------------------------------------ words
def _day_word(d, today):
    d = dt.date.fromisoformat(d)
    n = (d - dt.date.fromisoformat(today)).days
    return "today" if n == 0 else "tomorrow" if n == 1 else f"on {d:%A}"


def _clock_word(tm):
    return f"{tm} ET".replace(":00 ", " ")


def futures_sentence(mk, clk, now):
    es = next((m for m in mk if m["t"] == "ES=F"), None)
    if not es or es["c"] is None:
        return "Futures prices are missing right now."
    c, hm, wd = es["c"], (now.hour, now.minute), now.weekday()
    size = f"{'up' if c > 0 else 'down'} {abs(c):.1f}%" if abs(c) >= 0.05 else "unchanged"
    open_ = not (wd == 5 or (wd == 4 and hm >= (17, 0)) or (wd == 6 and hm < (18, 0)))
    if clk["phase"] == "off" and not open_:
        return f"Futures are closed. S&P 500 futures finished their last day {size}."
    if clk["phase"] == "open":
        return f"S&P 500 futures are {size} on the day."
    if clk["day"] != clk["today"]:  # the evening: today's move is over, what counts is what happened after the close
        s = es.get("since")
        if s is None:
            return f"S&P 500 futures are {size} on the day." if clk["phase"] != "off" else f"S&P 500 futures are {size}."
        since = "Since the close" if clk["phase"] != "off" else f"Since the close on {_prev_day(now.date()):%A}"
        return f"{since}, S&P 500 futures {'have barely moved' if abs(s) < 0.05 else 'are ' + ('up' if s > 0 else 'down') + f' {abs(s):.1f}%'}."
    if abs(c) < 0.15:
        return f"Futures are about flat: S&P 500 futures are {size}."
    return f"Futures point {'higher' if c > 0 else 'lower'}: S&P 500 futures are {size}."


def reports_words(groups, clk):
    """How many well-known companies report, in the day's words."""
    day, today = clk["day"], clk["today"]
    count = lambda d, g=None: sum(len(x["rows"]) + x.get("more", 0) for x in groups if x["d"] == d and (not g or x["g"] == g))
    co = lambda n: f"{n} well-known {'company reports' if n == 1 else 'companies report'}"
    out = []
    if clk["mode"] == "post" and day != today and count(today, "amc"):
        out.append(f"{co(count(today, 'amc'))} after today's close")
    n, early = count(day), count(day, "bmo")
    word = _day_word(day, today)
    if n:
        text = f"{co(n)} {word}" if not out else f"{n} more {word}"
        if early and early < n:
            text += f", {early} before the open"
        elif early:
            text += " before the open" if out else ", before the open"
        out.append(text)
    return " and ".join(out) if out else f"no well-known company reports {word}"


def release_words(ev, clk, now, again=False):
    """again: the day was just named in the same sentence."""
    big = [e for e in ev if e["k"] in ("Data", "Fed", "Auction")]
    if not any(e["i"] >= 2 for e in big):
        return "nothing major is on the data calendar" + ("" if again else f" {_day_word(clk['day'], clk['today'])}")
    e = sorted(big, key=lambda e: (-e["i"], e.get("ts") or 0))[0]
    past = bool(e.get("ts") and e["ts"] <= now.timestamp())
    at = f" at {_clock_word(e['tm'])}" if e.get("tm") else ""
    if e["k"] == "Fed":
        return f"the Fed {'announced' if past else 'announces'} its rate decision{at}"
    name = e.get("s") or e["w"]
    if e["k"] == "Auction":
        return f"the main event is a {name}{at}"
    if not (name[:3] in ("CPI", "PCE", "PPI", "GDP")):
        name = name[0].lower() + name[1:]
    if name == "jobs report":
        name = "the jobs report"
    return f"the main release, {name}, came out{at}" if past else f"the main release is {name}{at}"


def sentences(mk, groups, ev, clk, now):
    reports = reports_words(groups, clk)
    second = f"{reports}, and {release_words(ev, clk, now, _day_word(clk['day'], clk['today']) in reports)}."
    return [futures_sentence(mk, clk, now), second[0].upper() + second[1:]]


def context_line(clk, now):
    day = dt.date.fromisoformat(clk["day"])
    long = f"{day:%A}, {day:%B} {day.day}"
    if clk["phase"] == "off":
        name = F._holiday_name(now.date()) if now.date().isoformat() in F.PAPER_HOLIDAYS else ""
        why_ = f"Markets are closed today for {name}." if name else "Markets are closed for the weekend."
        return f"{why_} Getting ready for {long}."
    if clk["phase"] == "post":
        return f"The market has closed. Getting ready for {long}."
    if clk["phase"] == "night" and clk["day"] != clk["today"]:
        return f"Getting ready for {long}."
    if clk["early"]:
        return f"{long}. Stock trading ends early today, at 1 PM ET."
    return long + "."


# ------------------------------------------------------------------ the page
@F.fn("prep", "Before the bell: pre-market movers and why, last night's earnings, today's data and trading halts", "PREP", ticker=False)
def prep(t="", a="", **kw):
    now = _now()
    clk = clock(now)
    S_ = shared(clk, now)
    try:
        names = my_names()
    except Exception as e:
        F.loop_log("prep my list", e)
        names = []
    groups = my_reports([{**g, "rows": [dict(r) for r in g["rows"]]} for g in S_["earn"]], names)
    mv = {side: [{**r, "why": S_["why"].get(r["t"]), "me": r["t"] in names} for r in S_["movers"][side]] for side in ("up", "down")}
    try:
        halts = halts_part(now, set(names))
    except Exception as e:
        F.loop_log("prep halts", e)
        halts = {"rows": [], "more": 0, "url": HALT_PAGE, "down": True}
    day = dt.date.fromisoformat(clk["day"])
    gap_days = (day - dt.date.fromisoformat(clk["today"])).days
    b = {"type": "x", "x": "prep", "phase": clk["phase"], "mode": clk["mode"], "until": clk["until"], "skew": int(round((now.timestamp() - time.time()) / 60.0) * 60),
         "line": sentences(S_["mk"], groups, S_["ev"], clk, now), "context": context_line(clk, now),
         "day": clk["day"], "day_word": "Today" if not gap_days else "Tomorrow" if gap_days == 1 else f"{day:%A}",
         "day_long": f"{day:%a}, {day:%b} {day.day}", "at": _et_text(S_["at"], now), "state": S_["state"],
         "mk": S_["mk"], "movers": mv, "mine": mine_part(S_, clk, now, names),
         "ev": S_["ev"], "later": [{**e, "when": f"{dt.date.fromisoformat(e['d']):%a}, {dt.date.fromisoformat(e['d']):%b} {int(e['d'][8:])}"} for e in S_["later"]],
         "earn": [{**g, "label": _earn_label(g, clk)} for g in groups], "missing": S_["missing"], "halts": halts}
    box = F.S.ASOF.get() if hasattr(F.S, "ASOF") else None
    if box is not None:
        box.pop("t", None)  # the page shows its own times; the header's "price is the last close" would be wrong here
    src = ("Prices and movers: Yahoo Finance. Why a stock moves: Yahoo Finance headlines and earnings dates, SEC EDGAR filings. Calendar: BLS, "
           "federalreserve.gov, U.S. Treasury, NYSE" + (", and FRED, Federal Reserve Bank of St. Louis (this product uses the FRED API but is not "
           "endorsed or certified by the Federal Reserve Bank of St. Louis)" if F.fred_key() else "") + ". Halts: Nasdaq Trader.")
    return {"title": "PREP", "sub": "", "blocks": [b], "source": src}


def _earn_label(g, clk):
    when = {"bmo": "before the open", "amc": "after the close", "tbd": "time not set"}[g["g"]]
    if g["d"] == clk["today"] and g["d"] != clk["day"]:
        return f"Tonight, {when}"
    text = when[0].upper() + when[1:]
    return text


# ------------------------------------------------------------------ background
_JOB = {"busy": False, "at": 0.0, "key": ""}


def _start(name, f):
    threading.Thread(target=f, daemon=True, name=name).start()


def job():
    """Called about once a minute by the jobs process."""
    now = _now()
    clk = clock(now)
    if F._trading_day(now.date()) and 4 <= now.hour < 20:  # halts change by the minute; at night the main run is enough
        _start("prep halts", halts_refresh)
    h = F._peek(SHARED)
    wait = min(interval(now), 170) if h and h[1]["key"] == clk["key"] and h[1]["state"] in ("down", "old") else interval(now)  # ask again soon, not after half an hour
    fresh = clk["key"] == _JOB["key"] and time.time() - _JOB["at"] < wait and not (h and not h[1]["deep"])  # a page's quick copy has no reasons yet
    if _JOB["busy"] or fresh:
        return
    _JOB.update(busy=True, at=time.time(), key=clk["key"])

    def go():
        try:
            refresh(True)
            halts_refresh()
        except Exception as e:
            F._note_limit(e)
            F.loop_log("prep build", e)
        finally:
            _JOB["busy"] = False
    _start("prep build", go)


F.JOBS[:] = [j for j in F.JOBS if j[0] != "prep"] + [("prep", job)]
